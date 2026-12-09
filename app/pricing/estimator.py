"""Prédiction du prix à partir des caractéristiques saisies dans le formulaire d'annonce."""
import json
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .features import (
    YEAR_ORDER_MAX_AGE, age_band, canonical, clean_mileage, confidence, count_band, equipment_features, isotonic, norm,
    range_sides, resolve_model, support_count, to_frame,
)

MODEL_DIR = Path(__file__).resolve().parent / "model"
MODEL_FILES = {"main": "price_main.txt", "low": "price_low.txt", "high": "price_high.txt", "brand": "price_brand.txt"}

# Libellés affichés pour les caractéristiques non prises en compte par le modèle
FEATURE_LABELS = {"color": "couleur", "body_type": "carrosserie", "horsepower": "puissance (ch)"}


class EstimatorUnavailable(RuntimeError):
    pass


class UnknownBrand(ValueError):
    pass


@dataclass
class Estimate:
    price_mad: int
    low_mad: int
    high_mad: int
    confidence: str  # haute | moyenne | faible
    comparables: int  # annonces du même modèle dans les données d'entraînement (0 : estimé au niveau de la marque)
    ignored: list[str] = field(default_factory=list)


def _booster_class():
    """lightgbm s'il fonctionne ; sinon le même calcul en numpy (trees.py), au résultat identique.

    Sur Vercel, lightgbm s'installe mais sa bibliothèque native ne se charge pas (libgomp absent) : ce n'est
    pas une ImportError mais une OSError, d'où le « except Exception »."""
    try:
        import lightgbm
        return lambda text: lightgbm.Booster(model_str=text)
    except Exception:
        from .trees import TextModel
        return TextModel


@lru_cache(maxsize=1)
def _load():
    try:
        import pandas  # noqa: F401  nécessaire pour préparer les caractéristiques
    except ImportError as exc:
        raise EstimatorUnavailable("pandas n'est pas installé (pip install -r requirements.txt).") from exc
    meta_path = MODEL_DIR / "meta.json"
    paths = {name: MODEL_DIR / file for name, file in MODEL_FILES.items()}
    if not (meta_path.exists() and all(p.exists() for p in paths.values())):
        raise EstimatorUnavailable("Modèle absent : lancez « python -m app.pricing.train ».")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    booster = _booster_class()
    boosters = {name: booster(p.read_text(encoding="utf-8")) for name, p in paths.items()}
    known = {col: set(values) for col, values in meta["vocab"].items()}
    return meta, boosters, known


def _round(value: float) -> int:
    step = 1000 if value >= 100_000 else 500
    return int(round(value / step) * step)


def _prepare(car: dict, meta: dict, known: dict) -> dict:
    brand, _ = canonical(car.get("brand"), car.get("model"))
    if brand not in known["brand"]:
        # Le modèle donnerait le même prix générique quel que soit le véhicule
        raise UnknownBrand("Pas assez de données pour estimer ce véhicule : cette marque est absente de nos annonces.")
    return {
        **car,
        "brand": brand,
        "model": resolve_model(car.get("brand"), car.get("model"), known["model"]),
        "mileage_km": clean_mileage(car.get("mileage_km"), meta["market_year"] - car["year"]),
        "color": norm(car.get("color")),
        "body_type": norm(car.get("body_type")),
        "first_hand": None if car.get("first_hand") is None else float(bool(car["first_hand"])),
        "market_year": meta["market_year"],  # toujours au prix du marché le plus récent
        **equipment_features(car.get("equipment")),
    }


def _predict(booster, rows: list[dict], features: list[str], vocab: dict):
    return booster.predict(to_frame(rows, features, vocab), num_threads=1)


def _in_year_order(booster, rows: list[dict], features: list[str], vocab: dict, market_year: int) -> tuple[list, list]:
    """(prix en log, prix avant correction). À caractéristiques égales, une voiture plus récente n'est jamais moins
    chère : chaque voiture est estimée pour toutes les années, puis la suite est remise en ordre (coût nul sur la
    précision, écart typique sous 1 %)."""
    years = list(range(market_year - YEAR_ORDER_MAX_AGE, market_year + 1))
    grid = _predict(booster, [{**r, "year": y} for r in rows for y in years], features, vocab).reshape(len(rows), len(years))
    raw = _predict(booster, rows, features, vocab)
    points = [isotonic(values)[int(r["year"]) - years[0]] if years[0] <= r["year"] <= years[-1] else value
              for r, values, value in zip(rows, grid, raw)]
    return points, list(raw)


def estimate_many(cars: list[dict]) -> list[Estimate]:
    """car : brand, model, year, mileage_km, fuel, gearbox, fiscal_power, et en option horsepower, condition,
    first_hand, color, body_type, origin, equipment — avec les libellés du site."""
    meta, boosters, known = _load()
    rows = [_prepare(car, meta, known) for car in cars]
    features, vocab = meta["features"], meta["vocab"]
    known_ids = [i for i, r in enumerate(rows) if r["model"]]
    brand_ids = [i for i, r in enumerate(rows) if not r["model"]]

    results = [None] * len(rows)  # (prix, bas, haut) en log, fiabilité, annonces comparables
    if known_ids:
        known_rows = [rows[i] for i in known_ids]
        points, raw_points = _in_year_order(boosters["main"], known_rows, features, vocab, meta["market_year"])
        lows = _predict(boosters["low"], known_rows, features, vocab)
        highs = _predict(boosters["high"], known_rows, features, vocab)
        for i, r, point, raw, q_low, q_high in zip(known_ids, known_rows, points, raw_points, lows, highs):
            comparables = meta["model_counts"].get(r["model"], 0)
            scale = meta["range_scale"].get(count_band(comparables), meta["range_scale"]["tout"])
            side_low, side_high = range_sides(raw, q_low, q_high)
            low, high = point - scale * side_low, point + scale * side_high
            width = math.exp(high - point) - math.exp(low - point)
            support = support_count(meta["support"], r["model"], r.get("fuel"), r.get("gearbox"), r["year"])
            results[i] = (point, low, high, confidence(width, support), comparables)
    if brand_ids:
        brand_rows = [rows[i] for i in brand_ids]
        points, _ = _in_year_order(boosters["brand"], brand_rows, meta["brand_features"], vocab, meta["market_year"])
        for i, r, point in zip(brand_ids, brand_rows, points):
            band = meta["brand_bands"].get(age_band(meta["market_year"] - r["year"]), meta["brand_bands"]["tout"])
            results[i] = (point, point + min(band[0], 0), point + max(band[1], 0), "faible", 0)

    estimates = []
    for car, (point, low, high, level, comparables) in zip(cars, results):
        ignored = [label for feat, label in FEATURE_LABELS.items()
                   if car.get(feat) not in (None, "") and feat not in features]
        estimates.append(Estimate(price_mad=_round(math.exp(point)), low_mad=_round(math.exp(low)), high_mad=_round(math.exp(high)),
                                  confidence=level, comparables=comparables, ignored=ignored))
    return estimates


def estimate(car: dict) -> Estimate:
    return estimate_many([car])[0]


def model_info() -> dict:
    meta, _, _ = _load()
    return {k: meta[k] for k in ("trained_at", "source", "algorithm", "training_rows", "features", "metrics")}

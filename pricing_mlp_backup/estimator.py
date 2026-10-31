"""Prédiction du prix à partir des caractéristiques saisies dans le formulaire d'annonce."""
import json
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .features import confidence, norm, price_range, resolve_model, to_matrix

MODEL_DIR = Path(__file__).resolve().parent / "model"
MODEL_FILE = "price_mlp.joblib"

# Libellés affichés pour les caractéristiques non prises en compte par le modèle
FEATURE_LABELS = {"color": "couleur", "body_type": "carrosserie", "horsepower": "puissance (ch)"}


class EstimatorUnavailable(RuntimeError):
    pass


@dataclass
class Estimate:
    price_mad: int
    low_mad: int
    high_mad: int
    confidence: str  # haute | moyenne | faible
    comparables: int  # annonces du même modèle dans les données d'entraînement
    ignored: list[str] = field(default_factory=list)


@lru_cache(maxsize=1)
def _load():
    try:
        import joblib
        import sklearn  # noqa: F401  nécessaire pour relire le modèle
    except ImportError as exc:
        raise EstimatorUnavailable("scikit-learn n'est pas installé (pip install -r requirements.txt).") from exc
    meta_path, model_path = MODEL_DIR / "meta.json", MODEL_DIR / MODEL_FILE
    if not (meta_path.exists() and model_path.exists()):
        raise EstimatorUnavailable("Modèle absent : lancez « python -m app.pricing.train ».")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    known = {col: set(values) for col, values in meta["vocab"].items()}
    return meta, joblib.load(model_path), known


def _round(value: float) -> int:
    step = 1000 if value >= 100_000 else 500
    return int(round(value / step) * step)


def estimate(car: dict) -> Estimate:
    """car : brand, model, year, mileage_km, fuel, gearbox, fiscal_power, et en option horsepower,
    condition, first_hand, color, body_type — avec les libellés du site."""
    meta, mlp, known = _load()

    model = resolve_model(car.get("brand"), car.get("model"), known["model"])
    values = {
        **car,
        "brand": norm(car.get("brand")),
        "model": model,
        "color": norm(car.get("color")),
        "body_type": norm(car.get("body_type")),
        "first_hand": None if car.get("first_hand") is None else float(bool(car["first_hand"])),
    }
    mid = math.exp(mlp.predict(to_matrix([values], meta["features"], known))[0])
    comparables = meta["model_counts"].get(model, 0) if model else 0
    level = confidence(comparables, values["brand"] in known["brand"])
    low, high = (float(v) for v in price_range(mid, meta["residual_bands"][level]))

    ignored = [label for feat, label in FEATURE_LABELS.items()
               if car.get(feat) not in (None, "") and feat not in meta["features"]]
    return Estimate(price_mad=_round(mid), low_mad=_round(low), high_mad=_round(high),
                    confidence=level, comparables=comparables, ignored=ignored)


def model_info() -> dict:
    meta, _, _ = _load()
    return {k: meta[k] for k in ("trained_at", "source", "algorithm", "training_rows", "features", "metrics")}

"""Prédiction du prix à partir des caractéristiques saisies dans le formulaire d'annonce.

Régression linéaire sur le log du prix : log(prix) = constante + Σ coefficient × colonne,
puis prix = e^(résultat). Les coefficients sont dans model/linear_model.json (voir train.py).
"""
import json
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .features import confidence as confidence_level
from .features import design_matrix, norm, resolve_model

MODEL_FILE = Path(__file__).resolve().parent / "model" / "linear_model.json"

# Libellés affichés pour les caractéristiques non prises en compte par le modèle
FEATURE_LABELS = {"color": "couleur", "body_type": "carrosserie", "horsepower": "puissance (ch)"}
MIN_HALF_WIDTH = 0.03  # fourchette d'au moins ±3 %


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
        import numpy as np
    except ImportError as exc:
        raise EstimatorUnavailable("numpy n'est pas installé (pip install -r requirements.txt).") from exc
    if not MODEL_FILE.exists():
        raise EstimatorUnavailable("Modèle absent : lancez « python -m app.pricing.train ».")
    model = json.loads(MODEL_FILE.read_text(encoding="utf-8"))
    return model, np.array(model["weights"])


def _round(value: float) -> int:
    step = 1000 if value >= 100_000 else 500
    return int(round(value / step) * step)


def _number(value) -> float | None:
    return None if value is None or value == "" else float(value)


def estimate(car: dict) -> Estimate:
    """car : brand, model, year, mileage_km, fuel, gearbox, et en option fiscal_power, horsepower,
    condition, first_hand, city, color, body_type — avec les libellés du site."""
    model, weights = _load()

    model_name = resolve_model(car.get("brand"), car.get("model"), set(model["vocab"]["model"]))
    record = {
        "brand": norm(car.get("brand")),
        "model": model_name,
        "fuel": car.get("fuel") or None,
        "gearbox": car.get("gearbox") or None,
        "condition": car.get("condition") or None,
        "city": norm(car.get("city")) or None,
        "color": norm(car.get("color")) or None,
        "body_type": norm(car.get("body_type")) or None,
        "year": _number(car.get("year")),
        "mileage_km": _number(car.get("mileage_km")),
        "fiscal_power": _number(car.get("fiscal_power")),
        "horsepower": _number(car.get("horsepower")),
        "first_hand": None if car.get("first_hand") is None else float(bool(car["first_hand"])),
    }
    log_price = float(design_matrix([record], model)[0] @ weights)

    comparables = model["model_counts"].get(model_name, 0) if model_name else 0
    level = confidence_level(comparables, record["brand"] in model["vocab"]["brand"])
    low_offset, high_offset = model["intervals"][level]
    low_offset, high_offset = min(low_offset, -MIN_HALF_WIDTH), max(high_offset, MIN_HALF_WIDTH)

    ignored = [label for feat, label in FEATURE_LABELS.items()
               if car.get(feat) not in (None, "") and feat not in model["features"]]
    return Estimate(price_mad=_round(math.exp(log_price)), low_mad=_round(math.exp(log_price + low_offset)),
                    high_mad=_round(math.exp(log_price + high_offset)), confidence=level,
                    comparables=comparables, ignored=ignored)


def model_info() -> dict:
    model, _ = _load()
    return {k: model[k] for k in ("algorithm", "trained_at", "source", "training_rows", "features", "metrics")}

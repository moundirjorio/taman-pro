"""Entraînement du modèle d'estimation de prix : python -m app.pricing.train [chemin.csv]

Régression linéaire sur le logarithme du prix : chaque caractéristique multiplie le prix par un
facteur fixe (ex. boîte automatique ×1,12). Le modèle est une simple liste de coefficients.

Produit dans app/pricing/model/linear_model.json : coefficients, normalisation des colonnes,
vocabulaire des catégories, fourchettes, métriques et nombre d'annonces par modèle.
"""
import csv
import json
import random
import sys
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

from .features import (
    CATEGORICAL, CSV_CONDITIONS, CSV_FUELS, CSV_GEARBOXES, NUMERIC, OPTIONAL_CSV_COLUMNS,
    column_names, confidence, design_matrix, model_key, norm, parse_int, parse_mileage,
)

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CSV = BASE_DIR.parent.parent / "cars_dataframe(in).csv"
MODEL_DIR = BASE_DIR / "model"
MODEL_FILE = MODEL_DIR / "linear_model.json"

MIN_PRICE, MAX_PRICE = 5_000, 5_000_000
MIN_COUNT = {"model": 5, "city": 20}  # en dessous, la catégorie est traitée comme inconnue
LOW_Q, HIGH_Q = 0.15, 0.85  # fourchette affichée : 70 % des ventes y tombent
# Pénalité ridge testées : évite des coefficients extrêmes pour les modèles/villes rares et
# règle la redondance marque/modèle (sans elle, le système n'a pas de solution unique)
ALPHAS = [0.1, 0.3, 1, 3, 10, 30]
CHUNK = 4096


def read_rows(path: Path) -> list[dict]:
    """Lit le CSV ; certaines lignes sont entièrement entourées de guillemets (double encodage)."""
    with path.open(encoding="utf-8", newline="") as f:
        lines = f.read().splitlines()
    header = next(csv.reader([lines[0]]))
    rows = []
    for line in lines[1:]:
        fields = next(csv.reader([line]), [])
        if len(fields) == 1:
            fields = next(csv.reader([fields[0]]), [])
        if len(fields) == len(header):
            rows.append(dict(zip(header, fields)))
    return rows


def to_record(row: dict, optional: dict[str, str]) -> dict | None:
    price = parse_int(row.get("Price"))
    year = parse_int(row.get("Year"))
    fuel = CSV_FUELS.get(norm(row.get("Fuel")))
    if price is None or not MIN_PRICE <= price <= MAX_PRICE or year is None or not 1980 <= year <= date.today().year + 1 or fuel is None:
        return None
    owner = norm(row.get("First Owner"))
    record = {
        "brand": norm(row["Brand"]),
        "model": model_key(row["Brand"], row["Model"]),
        "fuel": fuel,
        "gearbox": CSV_GEARBOXES.get(norm(row.get("Gearbox"))),
        "condition": CSV_CONDITIONS.get(norm(row.get("Condition"))),
        "city": norm(row.get("Location")) or None,
        "year": year,
        "mileage_km": parse_mileage(row.get("Mileage", "")),
        "fiscal_power": parse_int(row.get("Fiscal Power")),
        "first_hand": 1.0 if owner == "yes" else 0.0 if owner == "no" else None,
        "price": price,
    }
    for column, feature in optional.items():
        value = row.get(column)
        record[feature] = parse_int(value) if feature in NUMERIC else (norm(value) or None)
    return record


def build_spec(records: list[dict], categorical: list[str], numeric: list[str]) -> dict:
    """Vocabulaire des catégories et moyenne / écart-type des colonnes numériques."""
    vocab = {}
    for col in categorical:
        counts = Counter(r[col] for r in records if r.get(col))
        vocab[col] = sorted(v for v, n in counts.items() if n >= MIN_COUNT.get(col, 1))
    scaling = {}
    for f in numeric:
        values = np.array([r[f] for r in records if r.get(f) is not None], dtype=float)
        mean = float(values.mean()) if len(values) else 0.0
        std = float(values.std()) if len(values) else 1.0
        scaling[f] = [mean, std or 1.0]
    return {"categorical": categorical, "numeric": numeric, "vocab": vocab, "scaling": scaling}


def normal_equations(records: list[dict], spec: dict) -> tuple[np.ndarray, np.ndarray]:
    """XᵀX et Xᵀy, calculés par blocs pour ne jamais garder toute la matrice en mémoire."""
    XtX = Xty = None
    for start in range(0, len(records), CHUNK):
        chunk = records[start:start + CHUNK]
        X = design_matrix(chunk, spec)
        y = np.log([r["price"] for r in chunk])
        XtX = X.T @ X if XtX is None else XtX + X.T @ X
        Xty = X.T @ y if Xty is None else Xty + X.T @ y
    return XtX, Xty


def solve(XtX: np.ndarray, Xty: np.ndarray, alpha: float) -> np.ndarray:
    """Moindres carrés pénalisés (ridge) : (XᵀX + αI) w = Xᵀy, constante non pénalisée."""
    penalty = np.full(len(Xty), alpha)
    penalty[0] = 0.0
    return np.linalg.solve(XtX + np.diag(penalty), Xty)


def predict_log(records: list[dict], spec: dict, weights: np.ndarray) -> np.ndarray:
    return np.concatenate([design_matrix(records[s:s + CHUNK], spec) @ weights
                           for s in range(0, len(records), CHUNK)])


def main(csv_path: Path = DEFAULT_CSV) -> None:
    rows = read_rows(csv_path)
    optional = {c: f for c, f in OPTIONAL_CSV_COLUMNS.items() if rows and c in rows[0]}
    records = [r for r in (to_record(row, optional) for row in rows) if r]
    # Les doublons exacts fausseraient l'évaluation (même annonce dans l'entraînement et le test)
    records = list({tuple(sorted((k, str(v)) for k, v in r.items())): r for r in records}.values())
    print(f"{len(rows)} lignes lues, {len(records)} annonces exploitables (prix renseigné, sans doublon)")

    categorical = [c for c in CATEGORICAL if c in records[0]]
    numeric = [c for c in NUMERIC if c in records[0]]

    random.Random(42).shuffle(records)
    split = int(len(records) * 0.85)
    train_r, valid_r = records[:split], records[split:]
    spec = build_spec(train_r, categorical, numeric)
    XtX, Xty = normal_equations(train_r, spec)
    y_va_price = np.array([r["price"] for r in valid_r])
    y_va = np.log(y_va_price)

    # Choix de la pénalité sur les 15 % d'annonces gardées de côté
    best = None
    for alpha in ALPHAS:
        weights = solve(XtX, Xty, alpha)
        pred = predict_log(valid_r, spec, weights)
        rmse = float(np.sqrt(np.mean((pred - y_va) ** 2)))
        print(f"  alpha={alpha:<5} erreur (log) {rmse:.4f}")
        if best is None or rmse < best[0]:
            best = (rmse, alpha, pred)
    _, alpha, pred_log = best

    # Fourchette : écarts réellement observés entre prix et estimation, par niveau de fiabilité
    # (un modèle inconnu se trompe beaucoup plus qu'une Logan vue 2 000 fois)
    train_counts = Counter(r["model"] for r in train_r)
    brands = set(spec["vocab"]["brand"])
    groups = np.array([
        confidence(train_counts.get(r["model"], 0) if r["model"] in spec["vocab"]["model"] else 0, r["brand"] in brands)
        for r in valid_r
    ])
    residuals = y_va - pred_log
    overall = [float(np.quantile(residuals, LOW_Q)), float(np.quantile(residuals, HIGH_Q))]
    intervals = {}
    for level in ("haute", "moyenne", "faible"):
        res = residuals[groups == level]
        intervals[level] = ([float(np.quantile(res, LOW_Q)), float(np.quantile(res, HIGH_Q))]
                            if len(res) >= 50 else overall)
    low = np.exp(pred_log + np.array([intervals[g][0] for g in groups]))
    high = np.exp(pred_log + np.array([intervals[g][1] for g in groups]))

    pred = np.exp(pred_log)
    ape = np.abs(pred - y_va_price) / y_va_price
    metrics = {
        "validation_rows": len(valid_r),
        "alpha": alpha,
        "mae_mad": round(float(np.mean(np.abs(pred - y_va_price)))),
        "median_abs_pct_error": round(float(np.median(ape)) * 100, 1),
        "mean_abs_pct_error": round(float(np.mean(ape)) * 100, 1),
        "within_10_pct": round(float(np.mean(ape <= 0.10)) * 100, 1),
        "within_20_pct": round(float(np.mean(ape <= 0.20)) * 100, 1),
        "interval_coverage_pct": round(float(np.mean((y_va_price >= low) & (y_va_price <= high))) * 100, 1),
        "r2_log": round(1 - float(np.sum((pred_log - y_va) ** 2) / np.sum((y_va - y_va.mean()) ** 2)), 3),
        "validation_rows_by_confidence": {g: int(np.sum(groups == g)) for g in ("haute", "moyenne", "faible")},
    }
    print("Validation :", json.dumps(metrics, ensure_ascii=False))

    # Modèle final réentraîné sur toutes les données avec la pénalité retenue
    spec = build_spec(records, categorical, numeric)
    weights = solve(*normal_equations(records, spec), alpha)
    names = column_names(spec)

    model = {
        "algorithm": "linear_regression_ridge_log_price",
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": csv_path.name,
        "training_rows": len(records),
        "features": categorical + numeric,
        **spec,
        "columns": names,
        "weights": [round(float(w), 6) for w in weights],
        "intervals": {k: [round(v, 4) for v in pair] for k, pair in intervals.items()},
        "model_counts": dict(Counter(r["model"] for r in records)),
        "metrics": metrics,
    }
    MODEL_DIR.mkdir(exist_ok=True)
    MODEL_FILE.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
    print(f"{len(weights)} coefficients enregistrés dans {MODEL_FILE}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CSV)

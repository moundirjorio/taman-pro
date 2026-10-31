"""Entraînement du modèle d'estimation de prix : python -m app.pricing.train [chemin.csv]

Produit dans app/pricing/model/ :
  price_mlp.joblib   réseau de neurones (MLP) avec son encodage des caractéristiques
  meta.json          vocabulaire des catégories, fourchettes, métriques, volumes par modèle
"""
import csv
import json
import random
import sys
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

import joblib
import numpy as np
from joblib import Parallel, delayed
from sklearn.compose import ColumnTransformer, TransformedTargetRegressor
from sklearn.impute import SimpleImputer
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .features import (
    CATEGORICAL, CSV_CONDITIONS, CSV_FUELS, CSV_GEARBOXES, NUMERIC, OPTIONAL_CSV_COLUMNS,
    confidence, model_key, norm, parse_int, parse_mileage, price_range, to_matrix,
)

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CSV = BASE_DIR.parent.parent / "scrap" / "cars_dataframe(in).csv"
MODEL_DIR = BASE_DIR / "model"
MODEL_FILE = "price_mlp.joblib"

MIN_PRICE, MAX_PRICE = 5_000, 5_000_000
MIN_COUNT = {"model": 5}  # en dessous, la catégorie est traitée comme inconnue
LOW_Q, HIGH_Q = 0.15, 0.85  # fourchette affichée : 70 % des ventes y tombent
MIN_BAND_ROWS = 30  # en dessous, un niveau de confiance prend la fourchette globale

# Deux couches cachées ; l'entraînement s'arrête quand l'erreur sur 10 % des annonces mises de côté
# ne baisse plus pendant 10 passes (early stopping). Régularisation forte (alpha) et apprentissage lent :
# sinon le réseau apprend par cœur les ~700 modèles de voiture en quelques passes.
MLP_PARAMS = {
    "hidden_layer_sizes": (256, 128), "alpha": 1e-1, "learning_rate_init": 3e-4, "batch_size": 256,
    "max_iter": 200, "early_stopping": True, "n_iter_no_change": 10, "random_state": 42,
}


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


def build_vocab(records: list[dict], categorical: list[str]) -> dict[str, list[str]]:
    vocab = {}
    for col in categorical:
        counts = Counter(r[col] for r in records if r.get(col))
        vocab[col] = sorted(v for v, n in counts.items() if n >= MIN_COUNT.get(col, 1))
    return vocab


def build_model(n_categorical: int, n_numeric: int):
    """Catégories en one-hot, nombres complétés (médiane + indicateur « manquant ») puis centrés-réduits,
    et log du prix centré-réduit lui aussi : le réseau apprend mal sur des valeurs d'échelles différentes."""
    numbers = make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler())
    columns = ColumnTransformer([
        ("categories", OneHotEncoder(handle_unknown="ignore"), list(range(n_categorical))),
        ("numbers", numbers, list(range(n_categorical, n_categorical + n_numeric))),
    ])
    network = TransformedTargetRegressor(regressor=MLPRegressor(**MLP_PARAMS), transformer=StandardScaler())
    return make_pipeline(columns, network)


def fit(records: list[dict], features: list[str], vocab: dict[str, list[str]], n_categorical: int):
    known = {col: set(values) for col, values in vocab.items()}
    X = to_matrix(records, features, known)
    y = np.log([r["price"] for r in records])
    return build_model(n_categorical, len(features) - n_categorical).fit(X, y)


def residual_bands(log_errors: np.ndarray, levels: list[str]) -> dict[str, list[float]]:
    """Quantiles des écarts log(prix réel) - log(prix estimé) par niveau de confiance : un modèle
    rare se trompe davantage, sa fourchette est donc plus large."""
    levels = np.array(levels)
    overall = np.quantile(log_errors, [LOW_Q, HIGH_Q])
    bands = {}
    for level in ("haute", "moyenne", "faible"):
        subset = log_errors[levels == level]
        q = np.quantile(subset, [LOW_Q, HIGH_Q]) if len(subset) >= MIN_BAND_ROWS else overall
        bands[level] = [round(float(v), 4) for v in q]
    return bands


def main(csv_path: Path = DEFAULT_CSV) -> None:
    rows = read_rows(csv_path)
    optional = {c: f for c, f in OPTIONAL_CSV_COLUMNS.items() if rows and c in rows[0]}
    records = [r for r in (to_record(row, optional) for row in rows) if r]
    # Les doublons exacts fausseraient l'évaluation (même annonce dans l'entraînement et le test)
    records = list({tuple(sorted((k, str(v)) for k, v in r.items())): r for r in records}.values())
    print(f"{len(rows)} lignes lues, {len(records)} annonces exploitables (prix renseigné, sans doublon)")

    categorical = [c for c in CATEGORICAL if c in records[0]]
    numeric = [c for c in NUMERIC if c in records[0]]
    features = categorical + numeric

    random.Random(42).shuffle(records)
    split = int(len(records) * 0.85)
    train_r, valid_r = records[:split], records[split:]
    train_vocab, vocab = build_vocab(train_r, categorical), build_vocab(records, categorical)

    # Modèle d'évaluation (85 % des annonces) et modèle final (toutes) entraînés en parallèle
    print("Entraînement du réseau de neurones…")
    valid_model, final_model = Parallel(n_jobs=2)(
        delayed(fit)(recs, features, voc, len(categorical)) for recs, voc in ((train_r, train_vocab), (records, vocab)))

    train_known = {col: set(values) for col, values in train_vocab.items()}
    y_va_price = np.array([r["price"] for r in valid_r])
    pred = np.exp(valid_model.predict(to_matrix(valid_r, features, train_known)))
    train_counts = Counter(r["model"] for r in train_r)
    levels = [confidence(train_counts.get(r["model"], 0), r["brand"] in train_known["brand"]) for r in valid_r]
    bands = residual_bands(np.log(y_va_price) - np.log(pred), levels)
    low, high = (np.array(v) for v in zip(*(price_range(p, bands[lv]) for p, lv in zip(pred, levels))))

    ape = np.abs(pred - y_va_price) / y_va_price
    y_va = np.log(y_va_price)
    metrics = {
        "validation_rows": len(valid_r),
        "mae_mad": round(float(np.mean(np.abs(pred - y_va_price)))),
        "median_abs_pct_error": round(float(np.median(ape)) * 100, 1),
        "mean_abs_pct_error": round(float(np.mean(ape)) * 100, 1),
        "within_10_pct": round(float(np.mean(ape <= 0.10)) * 100, 1),
        "within_20_pct": round(float(np.mean(ape <= 0.20)) * 100, 1),
        "interval_coverage_pct": round(float(np.mean((y_va_price >= low) & (y_va_price <= high))) * 100, 1),
        "r2_log": round(1 - float(np.sum((np.log(pred) - y_va) ** 2) / np.sum((y_va - y_va.mean()) ** 2)), 3),
    }
    print("Validation :", json.dumps(metrics, ensure_ascii=False))

    MODEL_DIR.mkdir(exist_ok=True)
    joblib.dump(final_model, MODEL_DIR / MODEL_FILE, compress=3)
    meta = {
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": csv_path.name,
        "algorithm": "MLP (réseau de neurones)",
        "params": {**MLP_PARAMS, "hidden_layer_sizes": list(MLP_PARAMS["hidden_layer_sizes"])},
        "epochs": int(final_model[-1].regressor_.n_iter_),
        "training_rows": len(records),
        "features": features,
        "categorical": categorical,
        "vocab": vocab,
        "residual_bands": bands,
        "model_counts": dict(Counter(r["model"] for r in records)),
        "metrics": metrics,
    }
    (MODEL_DIR / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    print(f"Modèle enregistré dans {MODEL_DIR}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CSV)

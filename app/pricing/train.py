"""Entraînement du modèle d'estimation de prix : python -m app.pricing.train [cars.csv] [marketplace.csv]

Lit les deux CSV de scrap/ :
  cars_dataframe(in).csv     ~64 000 annonces, marché 2024
  marketplace_listings.csv   annonces collectées par scrap/ en 2026 : le marché actuel
Produit dans app/pricing/model/ :
  price_xgb.json   modèle XGBoost (gradient boosting) qui prédit le log du prix
  meta.json        vocabulaire des catégories, fourchettes, métriques, volumes par modèle
"""
import csv
import json
import random
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import xgboost as xgb

from .features import (
    CATEGORICAL, CSV_CONDITIONS, CSV_FUELS, CSV_GEARBOXES, NUMERIC, OPTIONAL_CSV_COLUMNS,
    band_keys, compact, find_band, model_key, norm, parse_int, parse_mileage, price_range, to_frame,
)

BASE_DIR = Path(__file__).resolve().parent
SCRAP_DIR = BASE_DIR.parent.parent / "scrap"
DEFAULT_CSV = SCRAP_DIR / "cars_dataframe(in).csv"
DEFAULT_MARKETPLACE_CSV = SCRAP_DIR / "marketplace_listings.csv"
MODEL_DIR = BASE_DIR / "model"
MODEL_FILE = "price_xgb.json"

# cars_dataframe n'a pas de date de publication : ses voitures les plus récentes sont de 2024
CARS_DATAFRAME_MARKET_YEAR = 2024
MIN_PRICE, MAX_PRICE = 5_000, 5_000_000
MIN_COUNT = {"model": 5}  # en dessous, la catégorie est traitée comme inconnue
LOW_Q, HIGH_Q = 0.15, 0.85  # fourchette affichée : 70 % des ventes y tombent
MIN_BAND_ROWS = 30  # en dessous, un groupe prend la fourchette du groupe plus large

# Nettoyage : vérifications faites seulement pour les modèles assez présents pour avoir une norme
MIN_ROWS_FOR_CHECKS = 20
YEAR_MARGIN = 10  # ans au-delà des 5 % d'annonces les plus anciennes / récentes du modèle
MIN_PLAUSIBLE_KM = 1_000  # en dessous, sur une voiture de 2 ans ou plus : kilométrage saisi en milliers

# L'arrêt anticipé (early stopping) choisit le nombre d'arbres sur 10 % des annonces d'entraînement
XGB_PARAMS = {
    "learning_rate": 0.05, "max_depth": 8, "min_child_weight": 3, "subsample": 0.9, "colsample_bytree": 0.85,
    "tree_method": "hist", "enable_categorical": True, "max_cat_to_onehot": 8, "random_state": 42, "n_jobs": -1,
}
MAX_ROUNDS, EARLY_STOPPING = 5000, 150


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


def first_hand(value: str | None) -> float | None:
    owner = norm(value)
    return 1.0 if owner in ("yes", "oui") else 0.0 if owner in ("no", "non") else None


def valid(record: dict) -> bool:
    price, year = record["price"], record["year"]
    return (price is not None and MIN_PRICE <= price <= MAX_PRICE and record["fuel"] is not None
            and year is not None and 1980 <= year <= record["market_year"] + 1)


def from_cars_dataframe(row: dict, optional: dict[str, str]) -> dict | None:
    record = {
        "brand": norm(row["Brand"]),
        "model": model_key(row["Brand"], row["Model"]),
        "fuel": CSV_FUELS.get(norm(row.get("Fuel"))),
        "gearbox": CSV_GEARBOXES.get(norm(row.get("Gearbox"))),
        "condition": CSV_CONDITIONS.get(norm(row.get("Condition"))),
        "year": parse_int(row.get("Year")),
        "market_year": CARS_DATAFRAME_MARKET_YEAR,
        "mileage_km": parse_mileage(row.get("Mileage", "")),
        "fiscal_power": parse_int(row.get("Fiscal Power")),
        "first_hand": first_hand(row.get("First Owner")),
        "source": "cars_dataframe",
        "price": parse_int(row.get("Price")),
    }
    for column, feature in optional.items():
        value = row.get(column)
        record[feature] = parse_int(value) if feature in NUMERIC else (norm(value) or None)
    return record if valid(record) else None


def from_marketplace(row: dict) -> dict | None:
    if row.get("duplicate_of"):  # même voiture déjà collectée sur un autre site
        return None
    published = parse_int((row.get("published_at") or row.get("scraped_at") or "")[:4])
    record = {
        "brand": norm(row["brand"]),
        # « Autre » n'est pas un modèle : la voiture est estimée à partir de la marque
        "model": model_key(row["brand"], row["model"]) if compact(row["model"]) not in ("", "autre") else None,
        "fuel": CSV_FUELS.get(norm(row.get("fuel"))),
        "gearbox": CSV_GEARBOXES.get(norm(row.get("gearbox"))),
        "condition": CSV_CONDITIONS.get(norm(row.get("condition"))),
        "year": parse_int(row.get("year")),
        "market_year": int(published) if published else date.today().year,
        "mileage_km": parse_int(row.get("mileage_km")),
        "fiscal_power": parse_int(row.get("fiscal_power_cv")),
        "first_hand": first_hand(row.get("first_owner")),
        "source": "marketplace",
        "price": parse_int(row.get("price_mad")),
    }
    return record if valid(record) else None


def load(cars_csv: Path, marketplace_csv: Path) -> tuple[list[dict], dict[str, str]]:
    rows = read_rows(cars_csv)
    optional = {c: f for c, f in OPTIONAL_CSV_COLUMNS.items() if rows and c in rows[0]}
    records = [r for r in (from_cars_dataframe(row, optional) for row in rows) if r]
    if marketplace_csv.exists():
        with marketplace_csv.open(encoding="utf-8-sig", newline="") as f:
            records += [r for r in (from_marketplace(row) for row in csv.DictReader(f)) if r]
    return records, optional


def clean(records: list[dict]) -> list[dict]:
    """Retire les annonces incohérentes avec les autres annonces du même modèle : année très
    éloignée (« Tesla Model 3 de 1980 »), électrique pour un modèle qui ne l'est presque jamais,
    ou l'inverse. Un kilométrage sous 1 000 km sur une voiture de 2 ans ou plus est très
    probablement saisi en milliers : il devient inconnu plutôt que faux."""
    by_model = defaultdict(list)
    for r in records:
        if r["model"]:
            by_model[r["model"]].append(r)
    norms = {}
    for model, rows in by_model.items():
        if len(rows) >= MIN_ROWS_FOR_CHECKS:
            low, high = np.quantile([r["year"] for r in rows], [0.05, 0.95])
            electric = np.mean([r["fuel"] == "Électrique" for r in rows])
            norms[model] = (low - YEAR_MARGIN, high + YEAR_MARGIN, electric)

    kept = []
    for r in records:
        if r["model"] in norms:
            low, high, electric = norms[r["model"]]
            is_electric = r["fuel"] == "Électrique"
            if not low <= r["year"] <= high or (is_electric and electric < 0.1) or (not is_electric and electric > 0.9):
                continue
        if r["mileage_km"] is not None and r["mileage_km"] < MIN_PLAUSIBLE_KM and r["market_year"] - r["year"] >= 2:
            r["mileage_km"] = None
        kept.append(r)
    return kept


def build_vocab(records: list[dict], categorical: list[str]) -> dict[str, list[str]]:
    vocab = {}
    for col in categorical:
        counts = Counter(r[col] for r in records if r.get(col))
        vocab[col] = sorted(v for v, n in counts.items() if n >= MIN_COUNT.get(col, 1))
    return vocab


def fit(records: list[dict], features: list[str], vocab: dict[str, list[str]], rounds: int, stop: list[dict] = ()):
    """Avec `stop`, s'arrête quand l'erreur sur ces annonces ne baisse plus depuis 150 arbres."""
    y = np.log([r["price"] for r in records])
    if not stop:
        return xgb.XGBRegressor(n_estimators=rounds, **XGB_PARAMS).fit(to_frame(records, features, vocab), y)
    model = xgb.XGBRegressor(n_estimators=rounds, early_stopping_rounds=EARLY_STOPPING, **XGB_PARAMS)
    eval_set = [(to_frame(stop, features, vocab), np.log([r["price"] for r in stop]))]
    return model.fit(to_frame(records, features, vocab), y, eval_set=eval_set, verbose=False)


def residual_bands(log_errors: np.ndarray, keys: list[list[str]]) -> dict[str, list[float]]:
    """Quantiles des écarts log(prix réel) - log(prix estimé), par groupe de voitures comparables
    (nombre d'annonces du modèle, âge) : un modèle rare ou une voiture ancienne se trompe davantage,
    sa fourchette est donc plus large. Les groupes trop petits sont omis : l'estimation prend alors
    le groupe plus large (voir features.find_band)."""
    groups = defaultdict(list)
    for error, row_keys in zip(log_errors, keys):
        for key in row_keys:
            groups[key].append(error)
    return {key: [round(float(v), 4) for v in np.quantile(errors, [LOW_Q, HIGH_Q])]
            for key, errors in sorted(groups.items()) if len(errors) >= MIN_BAND_ROWS or key == "tout"}


def median_ape(actual: np.ndarray, pred: np.ndarray) -> float:
    return round(float(np.median(np.abs(pred - actual) / actual)) * 100, 1)


def main(cars_csv: Path = DEFAULT_CSV, marketplace_csv: Path = DEFAULT_MARKETPLACE_CSV) -> None:
    loaded, optional = load(cars_csv, marketplace_csv)
    records = clean(loaded)
    # Les doublons exacts fausseraient l'évaluation (même annonce dans l'entraînement et le test)
    records = list({tuple(sorted((k, str(v)) for k, v in r.items())): r for r in records}.values())
    sources = Counter(r["source"] for r in records)
    print(f"{len(loaded)} annonces avec prix, {len(loaded) - len(records)} retirées (incohérentes ou en double) : "
          + ", ".join(f"{n} {s}" for s, n in sources.items()))

    present = set(optional.values())
    features = [c for c in CATEGORICAL + NUMERIC if c not in OPTIONAL_CSV_COLUMNS.values() or c in present]
    categorical = [c for c in features if c in CATEGORICAL]

    random.Random(42).shuffle(records)
    split = int(len(records) * 0.85)
    train_r, valid_r = records[:split], records[split:]
    stop_split = int(len(train_r) * 0.9)
    train_vocab = build_vocab(train_r, categorical)

    print("Entraînement XGBoost (évaluation sur 15 % des annonces)…")
    valid_model = fit(train_r[:stop_split], features, train_vocab, MAX_ROUNDS, stop=train_r[stop_split:])
    rounds = valid_model.best_iteration + 1

    y_va_price = np.array([r["price"] for r in valid_r])
    pred = np.exp(valid_model.predict(to_frame(valid_r, features, train_vocab)))
    train_counts = Counter(r["model"] for r in train_r if r["model"])
    keys = [band_keys(train_counts.get(r["model"], 0), r["market_year"] - r["year"]) for r in valid_r]
    bands = residual_bands(np.log(y_va_price) - np.log(pred), keys)
    low, high = (np.array(v) for v in zip(*(
        price_range(p, find_band(bands, train_counts.get(r["model"], 0), r["market_year"] - r["year"]))
        for p, r in zip(pred, valid_r))))

    ape = np.abs(pred - y_va_price) / y_va_price
    y_va = np.log(y_va_price)
    by_source = np.array([r["source"] for r in valid_r])
    metrics = {
        "validation_rows": len(valid_r),
        "mae_mad": round(float(np.mean(np.abs(pred - y_va_price)))),
        "median_abs_pct_error": round(float(np.median(ape)) * 100, 1),
        "mean_abs_pct_error": round(float(np.mean(ape)) * 100, 1),
        "within_10_pct": round(float(np.mean(ape <= 0.10)) * 100, 1),
        "within_20_pct": round(float(np.mean(ape <= 0.20)) * 100, 1),
        "interval_coverage_pct": round(float(np.mean((y_va_price >= low) & (y_va_price <= high))) * 100, 1),
        "r2_log": round(1 - float(np.sum((np.log(pred) - y_va) ** 2) / np.sum((y_va - y_va.mean()) ** 2)), 3),
        "median_abs_pct_error_by_source": {
            s: median_ape(y_va_price[by_source == s], pred[by_source == s]) for s in sources},
    }
    print("Validation :", json.dumps(metrics, ensure_ascii=False))

    print(f"Entraînement du modèle final sur toutes les annonces ({rounds} arbres)…")
    vocab = build_vocab(records, categorical)
    final_model = fit(records, features, vocab, rounds)

    MODEL_DIR.mkdir(exist_ok=True)
    final_model.get_booster().save_model(MODEL_DIR / MODEL_FILE)
    meta = {
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": " + ".join(p.name for p in (cars_csv, marketplace_csv) if p.exists()),
        "algorithm": "XGBoost (gradient boosting)",
        "params": XGB_PARAMS,
        "rounds": rounds,
        "training_rows": len(records),
        "rows_by_source": dict(sources),
        "market_year": max(r["market_year"] for r in records),
        "features": features,
        "categorical": categorical,
        "vocab": vocab,
        "residual_bands": bands,
        "model_counts": dict(Counter(r["model"] for r in records if r["model"])),
        "metrics": metrics,
    }
    (MODEL_DIR / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    print(f"Modèle enregistré dans {MODEL_DIR}")


if __name__ == "__main__":
    main(*(Path(a) for a in sys.argv[1:3]))

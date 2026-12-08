"""Entraînement du modèle d'estimation de prix : python -m app.pricing.train [cars.csv] [marketplace.csv]

Lit les deux CSV de scrap/ :
  cars_dataframe(in).csv     ~64 000 annonces, marché 2024
  marketplace_listings.csv   annonces collectées par scrap/ en 2026 : le marché actuel
Produit dans app/pricing/model/ (modèles LightGBM qui prédisent le log du prix) :
  price_main.txt   prix des voitures dont le modèle est assez présent dans les données
  price_low.txt, price_high.txt   quantiles 15 et 85 : la forme de la fourchette
  price_brand.txt  sans le nom du modèle : voitures absentes ou trop rares dans les données
  meta.json        vocabulaire des catégories, fourchettes, métriques, volumes par modèle
"""
import csv
import json
import re
import sys
import zlib
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import lightgbm as lgb
import numpy as np

from .estimator import MODEL_FILES
from .features import (
    CATEGORICAL, CSV_CONDITIONS, CSV_FUELS, CSV_GEARBOXES, CSV_ORIGINS, MONOTONE, NUMERIC, OPTIONAL_CSV_COLUMNS, SELLER_OPTIONAL,
    age_band, canonical, clean_mileage, count_band, equipment_features, norm, parse_equipment, parse_int, parse_mileage,
    range_sides, support_key, to_frame,
)

BASE_DIR = Path(__file__).resolve().parent
SCRAP_DIR = BASE_DIR.parent.parent / "scrap"
DEFAULT_CSV = SCRAP_DIR / "cars_dataframe(in).csv"
DEFAULT_MARKETPLACE_CSV = SCRAP_DIR / "marketplace_listings.csv"
MODEL_DIR = BASE_DIR / "model"

# cars_dataframe n'a pas de date de publication : ses voitures les plus récentes sont de 2024
CARS_DATAFRAME_MARKET_YEAR = 2024
MIN_PRICE, MAX_PRICE = 5_000, 5_000_000
MIN_COUNT = {"model": 5, "brand": 5}  # en dessous, la catégorie est traitée comme inconnue
RANGE_COVERAGE = 0.70  # fourchette affichée : 70 % des prix réels y tombent, pour tous les types de voiture
LOW_Q, HIGH_Q = 0.15, 0.85
MIN_BAND_ROWS = 30  # en dessous, un groupe prend la fourchette de l'ensemble des annonces

# Nettoyage : vérifications faites seulement pour les modèles assez présents pour avoir une norme
MIN_ROWS_FOR_CHECKS = 20
YEAR_MARGIN = 10  # ans au-delà des 5 % d'annonces les plus anciennes / récentes du modèle
PLACEHOLDER_PRICE = re.compile(r"(\d)\1{4,}")  # 1111111, 99999…
MAX_PRICE_RATIO = 2.5  # au-delà de cet écart avec des voitures comparables : prix d'appel, mensualité, erreur…
MIN_CENTIME_RATIO, CENTIME_TOLERANCE = 3, 1.6  # 3 000 000 pour une 405 de 1989 : 30 000 MAD saisis en centimes
CHECK_FOLDS, CV_FOLDS = 4, 3

# Une annonce du marché actuel compte double : le site estime toujours au prix de 2026
MARKETPLACE_WEIGHT = 2.0
# Erreur de Huber étroite : les prix aberrants qui restent n'attirent pas le modèle vers eux
TREE_PARAMS = {
    "learning_rate": 0.05, "num_leaves": 63, "min_data_in_leaf": 8, "feature_fraction": 0.7, "bagging_fraction": 0.8,
    "bagging_freq": 1, "lambda_l2": 0, "cat_smooth": 5, "cat_l2": 5, "min_data_per_group": 100, "max_cat_threshold": 128,
    "max_cat_to_onehot": 8, "verbose": -1, "seed": 7,
}
MAIN_PARAMS = {**TREE_PARAMS, "objective": "huber", "alpha": 0.05}
QUANTILE_LEAF = 20
CHECK_PARAMS = {
    **TREE_PARAMS, "learning_rate": 0.1, "min_data_in_leaf": 5, "feature_fraction": 0.8, "cat_smooth": 10, "cat_l2": 10,
    "objective": "huber", "alpha": 0.3,
}
CHECK_ROUNDS = 250
MAX_ROUNDS, EARLY_STOPPING, QUANTILE_EARLY_STOPPING = 4000, 100, 60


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
    brand, model = canonical(row["Brand"], row["Model"])
    record = {
        "brand": brand,
        "model": model,
        "fuel": CSV_FUELS.get(norm(row.get("Fuel"))),
        "gearbox": CSV_GEARBOXES.get(norm(row.get("Gearbox"))),
        "condition": CSV_CONDITIONS.get(norm(row.get("Condition"))),
        "origin": CSV_ORIGINS.get(norm(row.get("Origin"))),
        "year": parse_int(row.get("Year")),
        "market_year": CARS_DATAFRAME_MARKET_YEAR,
        "mileage_km": parse_mileage(row.get("Mileage", "")),
        "fiscal_power": parse_int(row.get("Fiscal Power")),
        "first_hand": first_hand(row.get("First Owner")),
        "source": "cars_dataframe",
        "price": parse_int(row.get("Price")),
        **equipment_features(parse_equipment(row.get("Equipment"))),
    }
    for column, feature in optional.items():
        value = row.get(column)
        record[feature] = parse_int(value) if feature in NUMERIC else (norm(value) or None)
    return record if valid(record) else None


def from_marketplace(row: dict) -> dict | None:
    if row.get("duplicate_of"):  # même voiture déjà collectée sur un autre site
        return None
    published = parse_int((row.get("published_at") or row.get("scraped_at") or "")[:4])
    brand, model = canonical(row["brand"], row["model"])  # « Autre » n'est pas un modèle : estimée à partir de la marque
    record = {
        "brand": brand,
        "model": model,
        "fuel": CSV_FUELS.get(norm(row.get("fuel"))),
        "gearbox": CSV_GEARBOXES.get(norm(row.get("gearbox"))),
        "condition": CSV_CONDITIONS.get(norm(row.get("condition"))),
        "origin": CSV_ORIGINS.get(norm(row.get("origin"))),
        "year": parse_int(row.get("year")),
        "market_year": int(published) if published else date.today().year,
        "mileage_km": parse_int(row.get("mileage_km")),
        "fiscal_power": parse_int(row.get("fiscal_power_cv")),
        "first_hand": first_hand(row.get("first_owner")),
        "source": "marketplace",
        "price": parse_int(row.get("price_mad")),
        **equipment_features(parse_equipment(row.get("equipment"))),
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
    """Retire ce qui n'est pas une voiture exploitable et les annonces incohérentes avec les autres annonces du
    même modèle : année très éloignée (« Tesla Model 3 de 1980 »), électrique pour un modèle qui ne l'est presque
    jamais, ou l'inverse. Un kilométrage impossible devient inconnu plutôt que faux."""
    records = [r for r in records if r["brand"]]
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
        kept.append({**r, "mileage_km": clean_mileage(r["mileage_km"], r["market_year"] - r["year"])})
    return kept


SPEC = ("brand", "model", "year", "mileage_km", "fuel", "gearbox", "fiscal_power")


def dedupe(records: list[dict]) -> list[dict]:
    """Une même annonce publiée plusieurs fois (mêmes caractéristiques, même prix) ne compte qu'une fois."""
    return list({tuple(r[k] for k in (*SPEC, "price", "market_year")): r for r in records}.values())


def car_key(r: dict) -> str:
    """Même voiture : une annonce republiée ne doit jamais se retrouver à la fois en entraînement et en évaluation.
    cars_dataframe n'a que des tranches de kilométrage : le prix fait alors partie de la clé."""
    key = "|".join(str(r[k]) for k in SPEC)
    return key if r["source"] == "marketplace" else f"{key}|{r['price']}"


def fold_of(key: str, folds: int) -> int:
    return zlib.crc32(key.encode()) % folds


def feature_lists(optional: dict[str, str]) -> tuple[list[str], list[str]]:
    """(toutes les caractéristiques, sans le nom du modèle)"""
    present = set(optional.values())
    features = [c for c in CATEGORICAL + NUMERIC if c not in OPTIONAL_CSV_COLUMNS.values() or c in present]
    return features, [c for c in features if c != "model"]


def build_vocab(records: list[dict], features: list[str]) -> dict[str, list[str]]:
    vocab = {}
    for col in (c for c in CATEGORICAL if c in features):
        counts = Counter(r[col] for r in records if r.get(col))
        vocab[col] = sorted(v for v, n in counts.items() if n >= MIN_COUNT.get(col, 1))
    return vocab


def with_blanks(records: list[dict]) -> list[dict]:
    """Chaque annonce deux fois : complète, puis sans les champs facultatifs. Le modèle sait ainsi estimer aussi
    bien avec ces champs que lorsque le vendeur les laisse vides (sans cela, il perd 0,3 point dans ce second cas)."""
    blanks = dict.fromkeys(SELLER_OPTIONAL)
    return records + [{**r, **blanks} for r in records]


def fit(records: list[dict], features: list[str], vocab: dict, params: dict, rounds: int | None = None, stopping: int = EARLY_STOPPING):
    """Sans `rounds`, s'arrête quand l'erreur ne baisse plus sur 10 % des voitures mises de côté."""
    X = to_frame(records, features, vocab)
    y = np.log([r.get("train_price", r["price"]) for r in records])
    weight = np.array([MARKETPLACE_WEIGHT if r["source"] == "marketplace" else 1.0 for r in records])
    params = dict(params)
    if params["objective"] != "quantile":  # LightGBM ne l'accepte pas avec les quantiles
        params |= {"monotone_constraints": [MONOTONE.get(c, 0) for c in features], "monotone_constraints_method": "advanced"}
    categorical = [c for c in features if c in vocab]
    if rounds:
        return lgb.train(params, lgb.Dataset(X, y, weight=weight, categorical_feature=categorical), num_boost_round=rounds)
    stop = np.array([fold_of(f"stop{car_key(r)}", 10) == 0 for r in records])
    train_set = lgb.Dataset(X[~stop], y[~stop], weight=weight[~stop], categorical_feature=categorical)
    stop_set = lgb.Dataset(X[stop], y[stop], weight=weight[stop], reference=train_set)
    return lgb.train(params, train_set, num_boost_round=MAX_ROUNDS, valid_sets=[stop_set],
                     callbacks=[lgb.early_stopping(stopping, verbose=False)])


def quantile_params(q: float) -> dict:
    return {**TREE_PARAMS, "objective": "quantile", "alpha": q, "min_data_in_leaf": QUANTILE_LEAF}


def flag_bad_prices(records: list[dict], features: list[str]) -> list[dict]:
    """Compare chaque prix à ce qu'en dit un modèle entraîné sans cette annonce. Corrige les prix en centimes et
    écarte de l'entraînement ce qu'aucune voiture comparable ne confirme. Les annonces gardent leur prix d'origine
    pour l'évaluation : le score final reste mesuré sur les prix tels qu'ils ont été publiés."""
    base = [c for c in features if c not in SELLER_OPTIONAL]
    usable = [r for r in records if not PLACEHOLDER_PRICE.fullmatch(str(int(r["price"])))]
    folds = np.array([fold_of(car_key(r), CHECK_FOLDS) for r in usable])
    predicted = np.zeros(len(usable))
    for k in range(CHECK_FOLDS):
        train = [r for r, f in zip(usable, folds) if f != k]
        hold = [r for r, f in zip(usable, folds) if f == k]
        vocab = build_vocab(train, base)
        model = fit(train, base, vocab, CHECK_PARAMS, rounds=CHECK_ROUNDS)
        predicted[folds == k] = model.predict(to_frame(hold, base, vocab))
    counts = Counter(r["model"] for r in usable if r["model"])
    gaps = dict(zip(map(id, usable), np.log([r["price"] for r in usable]) - predicted))
    flagged = []
    for r in records:
        gap, train_price = gaps.get(id(r)), r["price"]
        if gap is None:  # valeur de remplissage
            bad = True
        else:
            if gap > np.log(MIN_CENTIME_RATIO) and abs(gap - np.log(100)) < np.log(CENTIME_TOLERANCE):
                train_price, gap = r["price"] / 100, gap - np.log(100)
            bad = abs(gap) > np.log(MAX_PRICE_RATIO) and counts.get(r["model"], 0) >= MIN_ROWS_FOR_CHECKS
        flagged.append({**r, "train_price": train_price, "bad": bad})
    return flagged


def scores(price: np.ndarray, predicted: np.ndarray) -> dict:
    error = np.abs(predicted - price) / price
    return {
        "rows": len(price),
        "median_abs_pct_error": round(float(np.median(error)) * 100, 1),
        "within_10_pct": round(float(np.mean(error <= 0.10)) * 100, 1),
        "within_20_pct": round(float(np.mean(error <= 0.20)) * 100, 1),
        "mae_mad": round(float(np.mean(np.abs(predicted - price)))),
    }


def range_scale_table(rows: list[dict]) -> dict[str, float]:
    """Facteur appliqué à la forme de la fourchette pour que 70 % des prix réels y tombent, par groupe de modèles
    (calibré sur les annonces 2026 hors entraînement)."""
    groups = defaultdict(list)
    for r in rows:
        y, point = np.log(r["price"]), r["point"]
        side_low, side_high = range_sides(point, r["q_low"], r["q_high"])
        score = (y - point) / side_high if y >= point else (point - y) / side_low
        groups[count_band(r["comparables"])].append(score)
        groups["tout"].append(score)
    return {k: round(float(np.quantile(v, RANGE_COVERAGE)), 4) for k, v in sorted(groups.items())
            if len(v) >= MIN_BAND_ROWS or k == "tout"}


def unique_cars(records: list[dict]) -> list[dict]:
    """Une annonce par voiture, pour que l'évaluation ne compte pas plusieurs fois une voiture republiée."""
    return list({car_key(r): r for r in records}.values())


def cross_validate(records: list[dict], features: list[str]) -> tuple[dict, dict, dict]:
    """Évaluation sur des voitures jamais vues (une voiture republiée reste du même côté). Renvoie le nombre d'arbres
    de chaque modèle, les facteurs de fourchette et les métriques."""
    folds = np.array([fold_of(car_key(r), CV_FOLDS) for r in records])
    rounds, evaluated = defaultdict(list), []
    blanks = dict.fromkeys(SELLER_OPTIONAL)
    for k in range(CV_FOLDS):
        print(f"  pli {k + 1}/{CV_FOLDS}…", flush=True)
        usable = [r for r, f in zip(records, folds) if f != k and not r["bad"]]
        vocab = build_vocab(usable, features)
        counts = Counter(r["model"] for r in usable if r["model"])
        train = with_blanks(usable)
        hold = unique_cars([r for r, f in zip(records, folds) if f == k])
        X_blank = to_frame([{**r, **blanks} for r in hold], features, vocab)
        X_filled = to_frame(hold, features, vocab)
        main = fit(train, features, vocab, MAIN_PARAMS)
        q_low = fit(train, features, vocab, quantile_params(LOW_Q), stopping=QUANTILE_EARLY_STOPPING)
        q_high = fit(train, features, vocab, quantile_params(HIGH_Q), stopping=QUANTILE_EARLY_STOPPING)
        for name, model in (("main", main), ("low", q_low), ("high", q_high)):
            rounds[name].append(model.best_iteration)
        for r, point, filled, low, high in zip(hold, main.predict(X_blank), main.predict(X_filled), q_low.predict(X_blank), q_high.predict(X_blank)):
            evaluated.append({"price": r["price"], "source": r["source"], "comparables": counts.get(r["model"], 0),
                              "point": point, "filled": filled, "q_low": low, "q_high": high})
    recent = [r for r in evaluated if r["source"] == "marketplace"]
    scale = range_scale_table(recent)
    price = np.array([r["price"] for r in recent])
    metrics = {
        "algorithm_note": "voitures jamais vues, prix tels que publiés",
        "market_2026_form_today": scores(price, np.exp([r["point"] for r in recent])),
        "market_2026_with_optional_fields": scores(price, np.exp([r["filled"] for r in recent])),
    }
    return {name: max(1, int(np.mean(v))) for name, v in rounds.items()}, scale, metrics


def brand_level(records: list[dict], features: list[str]) -> tuple[int, dict, dict]:
    """Modèle sans le nom du modèle, évalué sur des modèles entièrement cachés à l'entraînement : c'est ce qui arrive
    à une voiture absente des données, et ce qui donne l'honnête largeur de sa fourchette."""
    folds = np.array([fold_of(r["model"] or "", CV_FOLDS) if r["model"] else -1 for r in records])
    rounds, gaps = [], defaultdict(list)
    blanks = dict.fromkeys(SELLER_OPTIONAL)
    price, predicted = [], []
    for k in range(CV_FOLDS):
        print(f"  pli {k + 1}/{CV_FOLDS}…", flush=True)
        usable = [r for r, f in zip(records, folds) if f != k and not r["bad"]]
        vocab = build_vocab(usable, features)
        model = fit(with_blanks(usable), features, vocab, MAIN_PARAMS)
        rounds.append(model.best_iteration)
        hold = unique_cars([r for r, f in zip(records, folds) if f == k])
        points = model.predict(to_frame([{**r, **blanks} for r in hold], features, vocab))
        for r, point in zip(hold, points):
            if r["source"] == "marketplace":
                gap = np.log(r["price"]) - point
                gaps[age_band(r["market_year"] - r["year"])].append(gap)
                gaps["tout"].append(gap)
                price.append(r["price"])
                predicted.append(np.exp(point))
    bands = {k: [round(float(q), 4) for q in np.quantile(v, [LOW_Q, HIGH_Q])] for k, v in sorted(gaps.items())
             if len(v) >= MIN_BAND_ROWS or k == "tout"}
    return max(1, int(np.mean(rounds))), bands, scores(np.array(price), np.array(predicted))


def support_table(records: list[dict]) -> dict[str, dict[str, int]]:
    table = defaultdict(Counter)
    for r in records:
        if r["model"]:
            table[support_key(r["model"], r["fuel"], r["gearbox"])][str(int(r["year"]))] += 1
    return {k: dict(v) for k, v in table.items()}


def fit_pipeline(records: list[dict], optional: dict[str, str]) -> tuple[dict, dict]:
    """Toutes les étapes à partir des annonces chargées. Renvoie (modèles, méta-données)."""
    features, brand_features = feature_lists(optional)
    cleaned = dedupe(clean(records))
    sources = Counter(r["source"] for r in cleaned)
    print(f"{len(records)} annonces avec prix, {len(records) - len(cleaned)} retirées (incohérentes ou en double) : "
          + ", ".join(f"{n} {s}" for s, n in sources.items()), flush=True)

    print("Vérification des prix…", flush=True)
    flagged = flag_bad_prices(cleaned, features)
    print(f"  {sum(r['train_price'] != r['price'] for r in flagged)} prix en centimes corrigés, "
          f"{sum(r['bad'] for r in flagged)} prix écartés de l'entraînement", flush=True)

    print(f"Évaluation sur des voitures jamais vues ({CV_FOLDS} plis)…", flush=True)
    rounds, scale, metrics = cross_validate(flagged, features)
    print("Évaluation sur des modèles entièrement inconnus…", flush=True)
    rounds["brand"], brand_bands, metrics["unknown_models_2026"] = brand_level(flagged, brand_features)
    print("Validation :", json.dumps(metrics, ensure_ascii=False), flush=True)

    print(f"Entraînement final sur toutes les annonces ({rounds})…", flush=True)
    usable = [r for r in flagged if not r["bad"]]
    train = with_blanks(usable)
    vocab = build_vocab(usable, features)
    brand_vocab = {k: v for k, v in vocab.items() if k != "model"}
    models = {
        "main": fit(train, features, vocab, MAIN_PARAMS, rounds=rounds["main"]),
        "low": fit(train, features, vocab, quantile_params(LOW_Q), rounds=rounds["low"]),
        "high": fit(train, features, vocab, quantile_params(HIGH_Q), rounds=rounds["high"]),
        "brand": fit(train, brand_features, brand_vocab, MAIN_PARAMS, rounds=rounds["brand"]),
    }
    meta = {
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "algorithm": "LightGBM (gradient boosting)",
        "params": MAIN_PARAMS,
        "rounds": rounds,
        "training_rows": len(usable),
        "rows_by_source": dict(sources),
        "market_year": max(r["market_year"] for r in cleaned),
        "features": features,
        "brand_features": brand_features,
        "categorical": [c for c in features if c in vocab],
        "vocab": vocab,
        "range_scale": scale,
        "brand_bands": brand_bands,
        "model_counts": dict(Counter(r["model"] for r in usable if r["model"])),
        "support": support_table(usable),
        "metrics": metrics,
    }
    return models, meta


def save(models: dict, meta: dict, model_dir: Path) -> None:
    model_dir.mkdir(parents=True, exist_ok=True)
    for name, model in models.items():
        (model_dir / MODEL_FILES[name]).write_text(model.model_to_string(), encoding="utf-8")
    (model_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def main(cars_csv: Path = DEFAULT_CSV, marketplace_csv: Path = DEFAULT_MARKETPLACE_CSV) -> None:
    records, optional = load(cars_csv, marketplace_csv)
    models, meta = fit_pipeline(records, optional)
    meta["source"] = " + ".join(p.name for p in (cars_csv, marketplace_csv) if p.exists())
    save(models, meta, MODEL_DIR)
    print(f"Modèle enregistré dans {MODEL_DIR}")


if __name__ == "__main__":
    main(*(Path(a) for a in sys.argv[1:3]))

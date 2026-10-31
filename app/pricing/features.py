"""Normalisation des caractéristiques, partagée entre l'entraînement et la prédiction.

Les libellés des deux CSV (anglais dans cars_dataframe : « Petrol », « Manual »… ; français dans
marketplace_listings) sont convertis vers ceux du site (« Essence », « Manuelle »…) pour que le
modèle reçoive les mêmes valeurs dans les trois cas.
"""
import re
import unicodedata

import numpy as np
import pandas as pd

# Clés normalisées par norm() : « Électrique » -> « electrique », « Très bon » -> « tres bon »
CSV_FUELS = {
    "diesel": "Diesel", "petrol": "Essence", "essence": "Essence", "hybrid": "Hybride", "hybride": "Hybride",
    "hybride rechargeable": "Hybride", "electrique": "Électrique", "lpg": "GPL", "gpl": "GPL",
}
CSV_GEARBOXES = {
    "manual": "Manuelle", "manuelle": "Manuelle",
    "automatic": "Automatique", "automatique": "Automatique", "semi automatique": "Automatique",
}
CSV_CONDITIONS = {
    "new": "Neuf", "neuf": "Neuf", "excellent": "Excellent", "comme neuve": "Excellent",
    "very good": "Très bon", "tres bon": "Très bon", "good": "Bon", "bon": "Bon", "fair": "Correct",
    "correct": "Correct", "damaged": "Endommagé", "endommage": "Endommagé",
    "for parts": "Pour pièces", "pour pieces": "Pour pièces",
}

# Caractéristiques catégorielles et numériques, dans l'ordre attendu par le modèle.
# color, body_type et horsepower ne sont utilisées que si le CSV d'entraînement contient
# les colonnes correspondantes (voir OPTIONAL_CSV_COLUMNS) : la liste réelle est enregistrée
# avec le modèle dans meta.json.
# La ville n'en fait pas partie : à voiture égale, elle ne change le prix que de -2 à +4 %,
# et le modèle se trompait un peu plus avec elle (384 villes, la plupart avec peu d'annonces).
# market_year est l'année du marché de l'annonce (2024 ou 2026 selon le CSV) : le modèle apprend
# l'écart de prix entre les deux périodes et estime toujours au prix du marché le plus récent.
CATEGORICAL = ["brand", "model", "fuel", "gearbox", "condition", "color", "body_type"]
NUMERIC = ["year", "age", "market_year", "mileage_km", "fiscal_power", "horsepower", "first_hand"]
OPTIONAL_CSV_COLUMNS = {"Color": "color", "Body Type": "body_type", "Horsepower": "horsepower"}


def norm(value: str | None) -> str:
    """« Citroën C-Elysée » -> « citroen c elysee »"""
    if not value:
        return ""
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def compact(value: str | None) -> str:
    """Clé sans espaces, pour que « RAV4 » corresponde à « RAV 4 » et « i10 » à « i 10 »."""
    return norm(value).replace(" ", "")


def model_key(brand: str | None, model: str | None) -> str:
    return f"{compact(brand)}|{compact(model)}"


def resolve_model(brand: str | None, model: str | None, known: set[str]) -> str | None:
    """Retrouve le modèle dans le vocabulaire appris malgré les variantes d'écriture du site.

    ex. Mercedes « GLA » -> « Classe GLA », Opel « Crossland » -> « Crossland X ».
    """
    key = model_key(brand, model)
    if key in known:
        return key
    b, m = compact(brand), compact(model)
    if not m:
        return None
    for candidate in (f"{b}|classe{m}", f"{b}|serie{m}"):
        if candidate in known:
            return candidate
    prefixed = sorted(k for k in known if k.startswith(f"{b}|{m}"))
    return min(prefixed, key=len) if prefixed else None


def parse_int(value) -> float | None:
    """« 8 CV » -> 8, « Plus de 41 CV » -> 41, « 120 000 » -> 120000."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    digits = re.findall(r"\d+", str(value).replace(" ", "").replace(" ", "").replace("\xa0", ""))
    return float(digits[0]) if digits else None


def parse_mileage(value: str) -> float | None:
    """Tranche « 120 000 - 129 999 » -> milieu de la tranche (125 000)."""
    bounds = [parse_int(part) for part in str(value).split("-")]
    bounds = [b for b in bounds if b is not None]
    if not bounds:
        return None
    return sum(bounds) / len(bounds) if len(bounds) == 2 else bounds[0]


# Le CSV donne le kilométrage par tranches (« 0 - 4 999 ») : le plus bas appris est ~2 500 km.
# En dessous, le modèle extrapole hors de ce qu'il a appris (une Logan 2015 à 0 km estimée au triple de son prix).
MIN_MILEAGE_KM = 2_500


def to_frame(records: list[dict], features: list[str], vocab: dict[str, list[str]]) -> pd.DataFrame:
    """Une ligne par annonce, colonnes dans l'ordre de `features`, prête pour XGBoost.

    Catégorie hors vocabulaire -> manquante ; les catégories sont toujours déclarées dans l'ordre
    du vocabulaire, car XGBoost les repère par leur position. Âge = année du marché - année du
    modèle, kilométrage en log pour que 10 000 km pèsent plus sur une voiture récente.
    """
    df = pd.DataFrame([{col: r.get(col) for col in features} for r in records], columns=features)
    for col in features:
        if col in vocab:
            df[col] = pd.Categorical(df[col], categories=vocab[col])
        elif col != "age":
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
    if "age" in features:
        df["age"] = df["market_year"] - df["year"]
    if "mileage_km" in features:
        df["mileage_km"] = np.log1p(df["mileage_km"].clip(lower=MIN_MILEAGE_KM))
    return df


def confidence(comparables: int, brand_known: bool) -> str:
    """haute | moyenne | faible, selon le nombre d'annonces du même modèle dans les données."""
    if comparables >= 50:
        return "haute"
    if comparables >= 5 and brand_known:
        return "moyenne"
    return "faible"


# Groupes pour la largeur de la fourchette : nombre d'annonces du même modèle, puis âge de la voiture
COUNT_BOUNDS = (5, 10, 20, 50, 200)
AGE_BOUNDS = (10, 20)


def _bucket(value: float, bounds: tuple[int, ...]) -> str:
    """5 avec les bornes (5, 10, 20) -> « 5-9 » ; 25 -> « 20+ »."""
    edges = (0, *bounds)
    i = sum(value >= b for b in bounds)
    return f"{edges[i]}+" if i == len(bounds) else f"{edges[i]}-{edges[i + 1] - 1}"


def band_keys(comparables: int, age: float) -> list[str]:
    """Du groupe le plus précis au plus large : « 10-19 annonces|0-9 ans », « 10-19 annonces », « tout »."""
    count = f"{_bucket(comparables, COUNT_BOUNDS)} annonces"
    return [f"{count}|{_bucket(max(age, 0), AGE_BOUNDS)} ans", count, "tout"]


def find_band(bands: dict[str, list[float]], comparables: int, age: float) -> list[float]:
    return next(bands[k] for k in band_keys(comparables, age) if k in bands)


def price_range(mid, band: tuple[float, float]):
    """Fourchette autour du prix estimé, à partir des écarts (en log) entre prix réels et estimés
    observés en validation pour des voitures comparables : quantiles bas et haut."""
    low_q, high_q = band
    return mid * np.exp(np.minimum(low_q, 0)), mid * np.exp(np.maximum(high_q, 0))

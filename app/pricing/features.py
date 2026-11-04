"""Normalisation des caractéristiques, partagée entre l'entraînement et la prédiction.

Les libellés des deux CSV (anglais dans cars_dataframe : « Petrol », « Manual »… ; français dans
marketplace_listings) sont convertis vers ceux du site (« Essence », « Manuelle »…) pour que le
modèle reçoive les mêmes valeurs dans les trois cas.
"""
import ast
import math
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
CSV_ORIGINS = {
    "ww in morocco": "WW au Maroc", "ww au maroc": "WW au Maroc", "customs cleared car": "Dédouanée",
    "dedouanee": "Dédouanée", "imported new": "Importée neuve", "importee neuve": "Importée neuve",
    "car not yet customs cleared": "Non dédouanée", "non dedouanee": "Non dédouanée",
}
# Libellés d'équipement des CSV et du site -> indicateur utilisé par le modèle
CSV_EQUIPMENT = {
    "abs": "abs", "air conditioning": "ac", "climatisation": "ac", "airbags": "airbags",
    "alloy wheels": "alloy", "jantes aluminium": "alloy", "jantes": "alloy", "cd mp3 bluetooth": "audio",
    "rear camera": "camera", "camera de recul": "camera", "onboard computer": "computer", "ordinateur de bord": "computer",
    "cruise control": "cruise", "regulateur de vitesse": "cruise", "esp": "esp", "navigation system gps": "gps",
    "systeme de navigation gps": "gps", "navigation gps": "gps", "leather seats": "leather", "interieur cuir": "leather",
    "sieges cuir": "leather", "speed limiter": "limiter", "limiteur de vitesse": "limiter", "central locking": "lock",
    "fermeture centralisee": "lock", "verrouillage centralise a distance": "lock", "parking sensors": "sensors",
    "radar de recul": "sensors", "sunroof": "sunroof", "toit ouvrant": "sunroof",
    "electric windows": "windows", "vitres electriques": "windows",
}
EQUIPMENT_FEATURES = [f"eq_{name}" for name in sorted(set(CSV_EQUIPMENT.values()))]

# Certaines marques de cars_dataframe sont des codes numériques : le vrai nom se déduit de leurs modèles
# (73 : 595 -> Abarth, 75 : Haval H5, Florid -> Great Wall, 77 : Xenon, Super Ace -> Tata…)
BRAND_ALIASES = {
    "73": "abarth", "97": "mg", "75": "gwm", "96": "gwm", "haval": "gwm", "greatwall": "gwm", "111": "seres",
    "112": "leapmotor", "72": "lada", "74": "gaz", "76": "lifan", "llifan": "lifan", "77": "tata", "80": "changan",
}
# Ni « Autre » ni motos, quads et tracteurs : le modèle n'a rien à en apprendre
NOT_CARS = {
    "", "99", "autre", "autres", "yamaha", "quad", "polaris", "maseyferguson", "royalenfield", "voge", "qjmoto",
    "becane", "bellier",
}
NOT_CAR_MODELS = {"bmw|r1250gs"}
NO_MODEL = {"", "autre", "autres"}
# Une même voiture sous plusieurs noms. Les générations sont regroupées car l'année les distingue déjà, et parce
# que le site propose « Golf » : un vendeur qui le choisit pour une Golf 7 est ainsi estimé bien plus justement.
MODEL_ALIASES = {
    "renault|12": "renault|r12", "renault|14": "renault|r14", "renault|16": "renault|r16", "renault|19": "renault|r19",
    "renault|30": "renault|r30", "renault|megane2": "renault|megane", "renault|megane3": "renault|megane",
    "renault|megane4": "renault|megane", "renault|kangooexpress": "renault|kangoo", "renault|kangooze": "renault|kangoo",
    **{f"volkswagen|golf{generation}": "volkswagen|golf" for generation in range(1, 9)},
    "volkswagen|beetle": "volkswagen|coccinelle", "volkswagen|newbeetle": "volkswagen|coccinelle",
    "volkswagen|passatcc": "volkswagen|cc",
    "mercedesbenz|cla": "mercedesbenz|classecla", "mercedesbenz|gla": "mercedesbenz|classegla",
    "mercedesbenz|glb": "mercedesbenz|classeglb", "mercedesbenz|glc": "mercedesbenz|classeglc",
    "mercedesbenz|gle": "mercedesbenz|classegle", "mercedesbenz|glccoupe": "mercedesbenz|classeglccoupe",
    "mercedesbenz|glecoupe": "mercedesbenz|classeglecoupe",
    "landrover|velar": "landrover|rangerovervelar", "landrover|evoque": "landrover|rangeroverevoque",
    "opel|crosslandx": "opel|crossland", "opel|grandlandx": "opel|grandland", "opel|mokkax": "opel|mokka",
    "toyota|landcruiserprado": "toyota|prado", "toyota|landcruiser200": "toyota|landcruiser", "toyota|rav4hev": "toyota|rav4",
    "hyundai|ioniqhybrid": "hyundai|ioniq", "hyundai|atosprime": "hyundai|atos", "hyundai|tucsonxrt": "hyundai|tucson",
    "hyundai|tucsonhev": "hyundai|tucson", "ford|focuscmax": "ford|cmax", "byd|sealuphev": "byd|sealu",
    "dfsk|seres3": "seres|seres3", "citroen|ds": "ds|ds", "citroen|ds3": "ds|ds3", "citroen|ds4": "ds|ds4",
    "citroen|ds5": "ds|ds5", "citroen|ds7": "ds|ds7", "ds|3": "ds|ds3", "ds|4": "ds|ds4", "ds|5": "ds|ds5",
    "ds|7": "ds|ds7", "ds|ds7crossback": "ds|ds7", "mg|mghs": "mg|hs", "mg|hsphev": "mg|hs", "mg|zsev": "mg|zs",
    "gwm|poerdc": "gwm|poer", "gwm|havalh6hybrid": "gwm|havalh6", "gwm|jolion": "gwm|havaljolion",
}

# Caractéristiques catégorielles et numériques, dans l'ordre attendu par le modèle.
# color, body_type et horsepower ne sont utilisées que si le CSV d'entraînement contient
# les colonnes correspondantes (voir OPTIONAL_CSV_COLUMNS) : la liste réelle est enregistrée
# avec le modèle dans meta.json.
# La ville n'en fait pas partie : à voiture égale, elle ne change le prix que de -2 à +4 %,
# et le modèle se trompait un peu plus avec elle (384 villes, la plupart avec peu d'annonces).
# market_year est l'année du marché de l'annonce (2024 ou 2026 selon le CSV) : le modèle apprend
# l'écart de prix entre les deux périodes et estime toujours au prix du marché le plus récent.
CATEGORICAL = ["brand", "model", "fuel", "gearbox", "condition", "origin", "color", "body_type"]
NUMERIC = ["year", "age", "market_year", "mileage_km", "fiscal_power", "first_hand", "eq_count", *EQUIPMENT_FEATURES, "horsepower"]
OPTIONAL_CSV_COLUMNS = {"Color": "color", "Body Type": "body_type", "Horsepower": "horsepower"}
# Facultatifs pour le vendeur : l'entraînement voit chaque annonce avec et sans ces valeurs
SELLER_OPTIONAL = ["origin", "eq_count", *EQUIPMENT_FEATURES]
# Règles de bon sens imposées au modèle : plus de kilomètres ou plus d'âge ne rendent jamais une voiture plus
# chère, plus de puissance jamais moins chère. Coût mesuré sur la précision : négligeable. L'année elle-même
# reste libre : la contraindre à l'entraînement dégrade nettement la précision. Elle est remise en ordre au moment
# de l'estimation (voir estimator.py), sauf au-delà de cet âge : une voiture de collection peut valoir plus qu'une récente.
MONOTONE = {"mileage_km": -1, "age": -1, "fiscal_power": 1}
YEAR_ORDER_MAX_AGE = 25


def norm(value: str | None) -> str:
    """« Citroën C-Elysée » -> « citroen c elysee »"""
    if not value:
        return ""
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def compact(value: str | None) -> str:
    """Clé sans espaces, pour que « RAV4 » corresponde à « RAV 4 » et « i10 » à « i 10 »."""
    return norm(value).replace(" ", "")


def canonical(brand: str | None, model: str | None) -> tuple[str | None, str | None]:
    """(marque, clé du modèle), une fois réglés les noms multiples. Marque None : pas une voiture exploitable."""
    raw = compact(brand)
    b = BRAND_ALIASES.get(raw, raw)
    if b in NOT_CARS:
        return None, None
    m = compact(model)
    if m in NO_MODEL:
        return b, None
    if raw == "haval" and not m.startswith("haval"):  # le site a une marque Haval, les données la rangent chez GWM
        m = f"haval{m}"
    key = f"{b}|{m}"
    if key in NOT_CAR_MODELS:
        return None, None
    key = MODEL_ALIASES.get(key, key)
    return key.split("|")[0], key


# Finition écrite à la place du modèle : « C 220 d » -> Classe C, « 220 d » -> 220, « 320d » -> Série 3
MERCEDES_CLASS = re.compile(r"(?:classe)?(a|b|c|e|g|s|v|cla|cls|gla|glb|glc|gle|gls|glk|ml|clk|slk|sl)\d{2,3}[a-z]*")
MERCEDES_NUMBER = re.compile(r"(\d{3})[a-z]+")
BMW_SERIES = re.compile(r"(?:serie)?([1-8])\d{2}[a-z]*")


def _trim_candidates(brand: str, model: str) -> list[str]:
    if brand == "mercedesbenz":
        patterns = ((MERCEDES_CLASS, "classe"), (MERCEDES_NUMBER, ""))
    elif brand == "bmw":
        patterns = ((BMW_SERIES, "serie"),)
    else:
        return []
    return [f"{brand}|{prefix}{found[1]}" for pattern, prefix in patterns if (found := pattern.fullmatch(model))]


def resolve_model(brand: str | None, model: str | None, known: set[str]) -> str | None:
    """Retrouve le modèle dans le vocabulaire appris malgré les variantes d'écriture du site.

    ex. Mercedes « GLA » -> « Classe GLA », BMW « 3 » -> « Série 3 ». Un nom qui ne fait que commencer
    comme un modèle connu reste inconnu : BMW « X » n'est pas forcément un X1, ni BYD « Seal » un Seal U.
    """
    b, key = canonical(brand, model)
    if key is None:
        return None
    if key in known:
        return key
    m = key.split("|", 1)[1]
    for candidate in (f"{b}|classe{m}", f"{b}|serie{m}", *_trim_candidates(b, m)):
        if candidate in known:
            return candidate
    return None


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


def parse_equipment(value) -> list[str]:
    """Colonne des CSV : « ['Sunroof', 'ABS'] » (cars_dataframe) ou « Airbags; ABS » (marketplace)."""
    if not value or not isinstance(value, str):
        return []
    if not value.startswith("["):
        return value.split(";")
    try:
        return list(ast.literal_eval(value))
    except (SyntaxError, ValueError):
        return value.strip("[]").split(",")


def equipment_features(items: list[str] | None) -> dict[str, float | None]:
    """Indicateurs d'équipement. Liste vide : on ne sait pas (et non « la voiture n'a rien »)."""
    found = {f"eq_{CSV_EQUIPMENT[key]}" for key in map(norm, items or ()) if key in CSV_EQUIPMENT}
    if not found:
        return dict.fromkeys(["eq_count", *EQUIPMENT_FEATURES])
    return {"eq_count": float(len(found)), **{f: float(f in found) for f in EQUIPMENT_FEATURES}}


# Le CSV donne le kilométrage par tranches (« 0 - 4 999 ») : le plus bas appris est ~2 500 km.
# En dessous, le modèle extrapole hors de ce qu'il a appris (une Logan 2015 à 0 km estimée au triple de son prix).
MIN_MILEAGE_KM = 2_500
MIN_PLAUSIBLE_KM = 1_000  # en dessous, sur une voiture de 2 ans ou plus : kilométrage saisi en milliers
MAX_PLAUSIBLE_KM = 900_000  # 999 999 et autres valeurs de remplissage
MIN_KM_PER_YEAR = 500  # en dessous, sur une voiture de 3 ans ou plus : première tranche choisie par défaut


def clean_mileage(km: float | None, age: float) -> float | None:
    """Un kilométrage impossible devient inconnu plutôt que faux."""
    if km is None or math.isnan(km) or km >= MAX_PLAUSIBLE_KM:
        return None
    if (age >= 2 and km < MIN_PLAUSIBLE_KM) or (age >= 3 and km / (age + 1) < MIN_KM_PER_YEAR):
        return None
    return km


def to_frame(records: list[dict], features: list[str], vocab: dict[str, list[str]]) -> pd.DataFrame:
    """Une ligne par annonce, colonnes dans l'ordre de `features`, prête pour LightGBM.

    Catégorie hors vocabulaire -> manquante ; les catégories sont toujours déclarées dans l'ordre
    du vocabulaire. Âge = année du marché - année du modèle, kilométrage en log pour que
    10 000 km pèsent plus sur une voiture récente.
    """
    df = pd.DataFrame([{col: r.get(col) for col in features} for r in records], columns=features)
    for col in features:
        if col in vocab:
            df[col] = pd.Categorical(df[col], categories=vocab[col])
        elif col != "age":
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
    if "age" in features:
        df["age"] = (df["market_year"] - df["year"]).clip(lower=0)
    if "mileage_km" in features:
        df["mileage_km"] = np.log1p(df["mileage_km"].clip(lower=MIN_MILEAGE_KM))
    return df


def support_key(model: str, fuel: str | None, gearbox: str | None) -> str:
    return f"{model}|{fuel}|{gearbox}"


def support_count(table: dict[str, dict[str, int]], model: str, fuel: str | None, gearbox: str | None, year: float) -> int:
    """Annonces de la même voiture (modèle, carburant, boîte) à 2 ans près : les données ont-elles vu ce cas ?"""
    years = table.get(support_key(model, fuel, gearbox), {})
    return sum(years.get(str(int(y)), 0) for y in range(int(year) - 2, int(year) + 3))


# Validés sur des annonces hors entraînement : une estimation « haute » tombe à moins de 20 % du prix réel
# dans 9 cas sur 10, contre 8 sur 10 pour « moyenne » et 6 sur 10 pour « faible ».
HIGH_MAX_WIDTH, MEDIUM_MAX_WIDTH = 0.30, 0.60  # largeur de la fourchette, relative au prix estimé
HIGH_MIN_SUPPORT, MEDIUM_MIN_SUPPORT = 10, 3


def confidence(range_width: float, support: int) -> str:
    """haute | moyenne | faible, selon la largeur de la fourchette et les annonces comparables dans les données."""
    if range_width < HIGH_MAX_WIDTH and support >= HIGH_MIN_SUPPORT:
        return "haute"
    if range_width < MEDIUM_MAX_WIDTH and support >= MEDIUM_MIN_SUPPORT:
        return "moyenne"
    return "faible"


# Groupes pour calibrer la fourchette : nombre d'annonces du même modèle, ou âge de la voiture
COUNT_BOUNDS = (5, 10, 20, 50, 200)
AGE_BOUNDS = (10, 20)
MIN_RANGE_SIDE = 0.02  # jamais de fourchette réduite à un point, même si les quantiles se croisent


def _bucket(value: float, bounds: tuple[int, ...]) -> str:
    """5 avec les bornes (5, 10, 20) -> « 5-9 » ; 25 -> « 20+ »."""
    edges = (0, *bounds)
    i = sum(value >= b for b in bounds)
    return f"{edges[i]}+" if i == len(bounds) else f"{edges[i]}-{edges[i + 1] - 1}"


def count_band(comparables: int) -> str:
    return f"{_bucket(comparables, COUNT_BOUNDS)} annonces"


def age_band(age: float) -> str:
    return f"{_bucket(max(age, 0), AGE_BOUNDS)} ans"


def range_sides(point, q_low, q_high):
    """Écarts (en log) entre le prix estimé et les quantiles 15 et 85 : la forme de la fourchette."""
    return np.maximum(point - q_low, MIN_RANGE_SIDE), np.maximum(q_high - point, MIN_RANGE_SIDE)


def isotonic(values) -> np.ndarray:
    """La suite croissante la plus proche de `values` : deux valeurs qui s'inversent sont remplacées par leur moyenne."""
    blocks = []
    for value in values:
        total, size = float(value), 1
        while blocks and blocks[-1][0] / blocks[-1][1] > total / size:
            previous_total, previous_size = blocks.pop()
            total, size = total + previous_total, size + previous_size
        blocks.append((total, size))
    return np.concatenate([np.full(size, total / size) for total, size in blocks])

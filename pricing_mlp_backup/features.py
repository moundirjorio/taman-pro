"""Normalisation des caractéristiques, partagée entre l'entraînement et la prédiction.

Les libellés du CSV (anglais : « Petrol », « Manual »…) sont convertis vers ceux du site
(« Essence », « Manuelle »…) pour que le modèle reçoive les mêmes valeurs dans les deux cas.
"""
import math
import re
import unicodedata

import numpy as np

CSV_FUELS = {"diesel": "Diesel", "petrol": "Essence", "hybrid": "Hybride", "electrique": "Électrique", "lpg": "GPL"}
CSV_GEARBOXES = {"manual": "Manuelle", "automatic": "Automatique"}
CSV_CONDITIONS = {
    "new": "Neuf", "excellent": "Excellent", "very good": "Très bon", "good": "Bon",
    "fair": "Correct", "damaged": "Endommagé", "for parts": "Pour pièces",
}

# Caractéristiques catégorielles et numériques, dans l'ordre attendu par le modèle.
# color, body_type et horsepower ne sont utilisées que si le CSV d'entraînement contient
# les colonnes correspondantes (voir OPTIONAL_CSV_COLUMNS) : la liste réelle est enregistrée
# avec le modèle dans meta.json.
# La ville n'en fait pas partie : à voiture égale, elle ne change le prix que de -2 à +4 %,
# et le modèle se trompait un peu plus avec elle (384 villes, la plupart avec peu d'annonces).
CATEGORICAL = ["brand", "model", "fuel", "gearbox", "condition", "color", "body_type"]
NUMERIC = ["year", "mileage_km", "fiscal_power", "horsepower", "first_hand"]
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
    digits = re.findall(r"\d+", str(value).replace(" ", "").replace(" ", "").replace("\xa0", ""))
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


def to_matrix(records: list[dict], features: list[str], known: dict[str, set[str]]) -> np.ndarray:
    """Une ligne par annonce, colonnes dans l'ordre de `features`, prête pour le modèle.

    Catégorie hors vocabulaire -> « » (traitée comme inconnue), nombre manquant -> NaN (complété
    par le modèle), kilométrage en log pour que 10 000 km pèsent plus sur une voiture récente.
    """
    X = np.empty((len(records), len(features)), dtype=object)
    for i, r in enumerate(records):
        for j, col in enumerate(features):
            value = r.get(col)
            if col in known:
                X[i, j] = value if value in known[col] else ""
            elif value is None or value == "":
                X[i, j] = np.nan
            else:
                value = float(value)
                X[i, j] = math.log1p(max(value, MIN_MILEAGE_KM)) if col == "mileage_km" else value
    return X


def confidence(comparables: int, brand_known: bool) -> str:
    """haute | moyenne | faible, selon le nombre d'annonces du même modèle dans les données."""
    if comparables >= 50:
        return "haute"
    if comparables >= 5 and brand_known:
        return "moyenne"
    return "faible"


def price_range(mid, band: tuple[float, float]):
    """Fourchette autour du prix estimé, à partir des écarts (en log) entre prix réels et estimés
    observés en validation pour ce niveau de confiance : quantiles bas et haut."""
    low_q, high_q = band
    return mid * np.exp(np.minimum(low_q, 0)), mid * np.exp(np.maximum(high_q, 0))

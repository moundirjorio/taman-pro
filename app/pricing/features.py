"""Normalisation des caractéristiques, partagée entre l'entraînement et la prédiction.

Les libellés du CSV (anglais : « Petrol », « Manual »…) sont convertis vers ceux du site
(« Essence », « Manuelle »…) pour que le modèle reçoive les mêmes valeurs dans les deux cas.
"""
import re
import unicodedata

import numpy as np

CSV_FUELS = {"diesel": "Diesel", "petrol": "Essence", "hybrid": "Hybride", "electrique": "Électrique", "lpg": "GPL"}
CSV_GEARBOXES = {"manual": "Manuelle", "automatic": "Automatique"}
CSV_CONDITIONS = {
    "new": "Neuf", "excellent": "Excellent", "very good": "Très bon", "good": "Bon",
    "fair": "Correct", "damaged": "Endommagé", "for parts": "Pour pièces",
}

# Caractéristiques catégorielles et numériques.
# color, body_type et horsepower ne sont utilisées que si le CSV d'entraînement contient
# les colonnes correspondantes (voir OPTIONAL_CSV_COLUMNS) : la liste réelle est enregistrée
# avec le modèle dans linear_model.json.
CATEGORICAL = ["brand", "model", "fuel", "gearbox", "condition", "city", "color", "body_type"]
NUMERIC = ["year", "mileage_km", "fiscal_power", "horsepower", "first_hand"]
OPTIONAL_CSV_COLUMNS = {"Color": "color", "Body Type": "body_type", "Horsepower": "horsepower"}

# Termes au carré : la décote n'est pas la même chaque année ni à chaque tranche de kilométrage
SQUARED = {"year", "mileage_km"}
Z_CLIP = 4.0  # au-delà de 4 écarts-types, on ne laisse pas la régression extrapoler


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


def confidence(comparables: int, brand_known: bool) -> str:
    """haute : ≥ 50 annonces du modèle ; moyenne : ≥ 5 et marque connue ; sinon faible."""
    if comparables >= 50:
        return "haute"
    if comparables >= 5 and brand_known:
        return "moyenne"
    return "faible"


def column_names(spec: dict) -> list[str]:
    """Nom de chaque colonne de la matrice, dans l'ordre (sert à lire les coefficients)."""
    names = ["constante"]
    for f in spec["numeric"]:
        names += [f] + ([f"{f}²"] if f in SQUARED else []) + [f"{f} manquant"]
    for col in spec["categorical"]:
        names += [f"{col}={v}" for v in spec["vocab"][col]]
    return names


def design_matrix(records: list[dict], spec: dict) -> np.ndarray:
    """Transforme des annonces en matrice pour la régression linéaire.

    - numériques : centrés-réduits (moyenne / écart-type de l'entraînement), plus leur carré pour
      l'année et le kilométrage, plus une colonne « manquant » à 1 si la valeur n'est pas fournie
      (la valeur reste alors à 0, c'est-à-dire la moyenne) ;
    - catégorielles : une colonne 0/1 par valeur connue (one-hot). Une valeur inconnue laisse toutes
      les colonnes à 0 : seul le reste de la voiture compte.
    """
    index = {col: {v: i for i, v in enumerate(spec["vocab"][col])} for col in spec["categorical"]}
    n_numeric = sum(3 if f in SQUARED else 2 for f in spec["numeric"])
    offsets, width = {}, 1 + n_numeric
    for col in spec["categorical"]:
        offsets[col] = width
        width += len(spec["vocab"][col])

    X = np.zeros((len(records), width))
    X[:, 0] = 1.0
    for i, r in enumerate(records):
        j = 1
        for f in spec["numeric"]:
            step = 3 if f in SQUARED else 2
            value = r.get(f)
            if value is None:
                X[i, j + step - 1] = 1.0
            else:
                mean, std = spec["scaling"][f]
                z = min(max((float(value) - mean) / std, -Z_CLIP), Z_CLIP)
                X[i, j] = z
                if f in SQUARED:
                    X[i, j + 1] = z * z
            j += step
        for col in spec["categorical"]:
            k = index[col].get(r.get(col))
            if k is not None:
                X[i, offsets[col] + k] = 1.0
    return X

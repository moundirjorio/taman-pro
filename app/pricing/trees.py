"""Prédiction d'un modèle LightGBM (format texte) avec numpy seul, sans la bibliothèque native lightgbm.

Sur certains hébergeurs (Vercel), lightgbm s'installe mais sa bibliothèque native ne se charge pas
(libgomp absent). Les modèles enregistrés en texte décrivent chaque arbre en clair : on les parcourt ici
directement, avec les mêmes règles que LightGBM (valeurs manquantes, catégories), pour un résultat identique.
Tous les arbres sont parcourus ensemble : une estimation prend quelques dizaines de millisecondes.
"""
import json

import numpy as np

_ZERO = 1e-35  # kZeroThreshold de LightGBM
_CATEGORICAL, _DEFAULT_LEFT = 1, 2  # bits de decision_type ; bits 2-3 : type de valeur manquante (1 zéro, 2 NaN)


def _ints(text: str) -> list[int]:
    return [int(v) for v in text.split()] if text else []


def _floats(text: str) -> list[float]:
    return [float(v) for v in text.split()] if text else []


class TextModel:
    """Même usage que lightgbm.Booster.predict : un DataFrame (catégories pandas) en entrée, la somme des arbres en sortie."""

    def __init__(self, model_str: str):
        header, trees = {}, []
        current = None
        for line in model_str.splitlines():
            if line.startswith("pandas_categorical:"):  # dernière ligne : vocabulaire des colonnes catégorielles
                header["pandas_categorical"] = line.split(":", 1)[1]
            elif line.startswith("Tree="):
                current = {}
                trees.append(current)
            elif line.startswith("end of trees"):
                current = None  # la suite (importances, paramètres) n'est pas utile ici
            elif "=" in line:
                key, value = line.split("=", 1)
                if current is not None:
                    current[key] = value
                elif not trees:
                    header[key] = value
        self.feature_names = header["feature_names"].split()
        self.pandas_categorical = json.loads(header.get("pandas_categorical", "null") or "null")
        self._build(trees)

    def _build(self, trees: list[dict]) -> None:
        feat, thr, flags, left, right, cat_start, cat_len, leaves, bitset, roots = [], [], [], [], [], [], [], [], [], []
        for tree in trees:
            node_base, leaf_base = len(feat), len(leaves)
            values = _floats(tree.get("leaf_value", ""))
            leaves.extend(values)
            if int(tree["num_leaves"]) == 1:
                roots.append(-leaf_base - 1)  # arbre réduit à une feuille
                continue
            roots.append(node_base)
            bounds, words = _ints(tree.get("cat_boundaries", "")), _ints(tree.get("cat_threshold", ""))
            bit_base = len(bitset)
            bitset.extend(words)

            def child(c: int) -> int:
                return node_base + c if c >= 0 else -(leaf_base + (-c - 1)) - 1

            for f, t, d, l, r in zip(_ints(tree["split_feature"]), _floats(tree["threshold"]),
                                     _ints(tree["decision_type"]), _ints(tree["left_child"]), _ints(tree["right_child"])):
                feat.append(f)
                flags.append(d)
                left.append(child(l))
                right.append(child(r))
                if d & _CATEGORICAL:
                    k = int(t)
                    thr.append(0.0)
                    cat_start.append(bit_base + bounds[k])
                    cat_len.append(bounds[k + 1] - bounds[k])
                else:
                    thr.append(t)
                    cat_start.append(0)
                    cat_len.append(0)
        self.feat = np.array(feat, dtype=np.int64)
        self.thr = np.array(thr, dtype=np.float64)
        flags = np.array(flags, dtype=np.int64)
        self.is_cat = (flags & _CATEGORICAL).astype(bool)
        self.default_left = (flags & _DEFAULT_LEFT).astype(bool)
        self.missing = (flags >> 2) & 3
        self.left = np.array(left, dtype=np.int64)
        self.right = np.array(right, dtype=np.int64)
        self.cat_start = np.array(cat_start, dtype=np.int64)
        self.cat_len = np.array(cat_len, dtype=np.int64)
        self.bitset = np.array(bitset or [0], dtype=np.uint32)
        self.leaves = np.array(leaves, dtype=np.float64)
        self.roots = np.array(roots, dtype=np.int64)

    def _matrix(self, frame) -> np.ndarray:
        """Colonnes du modèle, catégories remplacées par leur rang dans le vocabulaire d'entraînement (NaN si inconnue)."""
        columns, categorical = [], iter(self.pandas_categorical or [])
        for name in self.feature_names:
            column = frame[name]
            if str(column.dtype) == "category":
                vocab = next(categorical)
                codes = {value: i for i, value in enumerate(vocab)}
                columns.append(np.array([codes.get(v, np.nan) if v == v and v is not None else np.nan
                                         for v in column.astype(object)], dtype=np.float64))
            else:
                columns.append(column.to_numpy(dtype=np.float64, na_value=np.nan))
        return np.column_stack(columns) if columns else np.empty((len(frame), 0))

    def predict(self, frame, **_) -> np.ndarray:
        x = self._matrix(frame)
        node = np.broadcast_to(self.roots, (len(x), len(self.roots))).copy()  # une ligne par voiture, une colonne par arbre
        while True:
            rows, cols = np.nonzero(node >= 0)
            if not len(rows):
                break
            at = node[rows, cols]
            value = x[rows, self.feat[at]]
            nan = np.isnan(value)
            # Seuil numérique : NaN vaut 0 sauf si le type manquant est NaN ; valeur manquante -> côté par défaut
            missing = self.missing[at]
            num = np.where(nan & (missing != 2), 0.0, value)
            is_missing = ((missing == 1) & (np.abs(num) <= _ZERO)) | ((missing == 2) & nan)
            with np.errstate(invalid="ignore"):
                go_left = np.where(is_missing, self.default_left[at], num <= self.thr[at])
            # Catégorie : à gauche si son rang est dans l'ensemble de bits du nœud ; NaN ou négatif -> à droite
            cat = self.is_cat[at]
            if cat.any():
                valid = cat & ~nan & (value >= 0)
                code = np.where(valid, value, 0).astype(np.int64)
                word, bit = code // 32, code % 32
                inside = valid & (word < self.cat_len[at])
                bits = self.bitset[np.where(inside, self.cat_start[at] + word, 0)]
                go_left = np.where(cat, inside & ((bits >> bit.astype(np.uint32)) & 1).astype(bool), go_left)
            node[rows, cols] = np.where(go_left, self.left[at], self.right[at])
        return self.leaves[-node - 1].sum(axis=1)

"""Règles de l'estimateur de prix : noms des voitures, logique des prix, fourchette. Sans base de données."""
import pytest

pytest.importorskip("lightgbm")

from app.pricing.estimator import UnknownBrand, estimate  # noqa: E402
from app.pricing.features import (  # noqa: E402
    canonical, clean_mileage, confidence, equipment_features, isotonic, parse_equipment, resolve_model,
)

CLIO = {"brand": "Renault", "model": "Clio", "year": 2018, "mileage_km": 110000, "fuel": "Diesel", "gearbox": "Manuelle",
        "fiscal_power": 6, "condition": "Très bon", "first_hand": False}
CARS = [
    CLIO,
    {**CLIO, "brand": "Dacia", "model": "Logan", "year": 2019},
    {**CLIO, "brand": "Peugeot", "model": "301", "year": 2022},
    {**CLIO, "brand": "Volkswagen", "model": "Golf", "gearbox": "Automatique", "fiscal_power": 8},
    {**CLIO, "brand": "Mercedes-Benz", "model": "Classe C", "gearbox": "Automatique", "fiscal_power": 8},
    {**CLIO, "brand": "BMW", "model": "X6", "year": 2020, "gearbox": "Automatique", "fiscal_power": 12},
    {**CLIO, "brand": "Dacia", "model": "Modele Inconnu", "year": 2020},
]


def test_names_are_unified():
    assert canonical("Volkswagen", "Golf 7") == ("volkswagen", "volkswagen|golf")
    assert canonical("Renault", "19") == ("renault", "renault|r19")
    assert canonical("Land Rover", "Evoque") == ("landrover", "landrover|rangeroverevoque")
    assert canonical("Citroën", "DS 5") == ("ds", "ds|ds5")
    assert canonical("73", "595") == ("abarth", "abarth|595")  # marque en code numérique
    assert canonical("Haval", "H6") == ("gwm", "gwm|havalh6")
    assert canonical("Dacia", "Autre") == ("dacia", None)
    assert canonical("Autre", "Logan") == (None, None)
    assert canonical("Yamaha", "T-Max") == (None, None)


def test_model_is_recognised_without_guessing():
    known = {"mercedesbenz|classec", "mercedesbenz|classegla", "mercedesbenz|220", "bmw|serie3", "bmw|x1", "byd|sealu"}
    assert resolve_model("Mercedes-Benz", "C 220 d", known) == "mercedesbenz|classec"
    assert resolve_model("Mercedes-Benz", "GLA", known) == "mercedesbenz|classegla"
    assert resolve_model("Mercedes-Benz", "220 d", known) == "mercedesbenz|220"
    assert resolve_model("BMW", "320d", known) == "bmw|serie3"
    assert resolve_model("BMW", "3", known) == "bmw|serie3"
    assert resolve_model("BMW", "X", known) is None
    assert resolve_model("BYD", "Seal", known) is None


def test_impossible_mileage_becomes_unknown():
    assert clean_mileage(90_000, 5) == 90_000
    assert clean_mileage(3_000, 1) == 3_000  # voiture récente : plausible
    assert clean_mileage(999_999, 5) is None
    assert clean_mileage(500, 5) is None  # saisi en milliers
    assert clean_mileage(2_500, 15) is None  # première tranche choisie par défaut
    assert clean_mileage(None, 5) is None


def test_equipment_from_csv_and_site():
    assert parse_equipment("Airbags; ABS") == ["Airbags", " ABS"]
    assert parse_equipment("['Sunroof', 'ABS']") == ["Sunroof", "ABS"]
    assert parse_equipment("") == []
    flags = equipment_features(["Toit ouvrant", " ABS"])
    assert flags["eq_count"] == 2 and flags["eq_sunroof"] == 1 and flags["eq_gps"] == 0
    assert equipment_features([])["eq_sunroof"] is None  # liste vide : on ne sait pas


def test_isotonic():
    assert list(isotonic([1, 2, 3])) == [1, 2, 3]
    assert list(isotonic([1, 3, 2, 4])) == [1, 2.5, 2.5, 4]
    assert list(isotonic([3, 2, 1])) == [2, 2, 2]


def test_confidence_needs_a_narrow_range_and_similar_cars():
    assert confidence(0.2, 50) == "haute"
    assert confidence(0.2, 5) == "moyenne"
    assert confidence(0.5, 50) == "moyenne"
    assert confidence(0.2, 1) == "faible"
    assert confidence(0.8, 50) == "faible"


def test_brand_absent_from_data_is_refused():
    for brand in ("Marque Inconnue", "Autre"):
        with pytest.raises(UnknownBrand):
            estimate({**CLIO, "brand": brand})


def test_haval_is_found_under_its_group():
    est = estimate({**CLIO, "brand": "Haval", "model": "H6", "fuel": "Essence", "gearbox": "Automatique", "fiscal_power": 8})
    assert est.price_mad > 0 and est.confidence == "faible"


def test_unknown_model_never_inherits_another_car():
    x = estimate({**CLIO, "brand": "BMW", "model": "X", "year": 2023, "gearbox": "Automatique", "fiscal_power": 8})
    assert x.confidence == "faible" and x.comparables == 0
    assert estimate({**CLIO, "model": "Modele Inconnu"}).comparables == 0


def test_same_car_same_price_whatever_the_name():
    golf = {**CLIO, "brand": "Volkswagen", "model": "Golf", "year": 2017, "gearbox": "Automatique", "fiscal_power": 8}
    assert estimate(golf) == estimate({**golf, "model": "Golf 7"})
    classe_c = {**golf, "brand": "Mercedes-Benz", "model": "Classe C"}
    assert estimate(classe_c) == estimate({**classe_c, "model": "C 220 d"})


@pytest.mark.parametrize("car", CARS, ids=lambda c: f"{c['brand']} {c['model']}")
def test_prices_follow_common_sense(car):
    def prices(field, values):
        return [estimate({**car, field: value}).price_mad for value in values]

    by_km = prices("mileage_km", [20_000, 50_000, 80_000, 120_000, 160_000, 200_000, 280_000])
    assert by_km == sorted(by_km, reverse=True)
    by_power = prices("fiscal_power", [5, 6, 7, 8, 10, 12, 15])
    assert by_power == sorted(by_power)
    by_year = prices("year", list(range(2008, 2026)))
    assert by_year == sorted(by_year)


def test_sparse_spec_no_longer_collapses_the_price():
    """Deux 301 à 8 CV bon marché dans les données ne doivent pas faire chuter toutes les 301 à 8 CV."""
    usual = {**CLIO, "brand": "Peugeot", "model": "301", "year": 2023, "mileage_km": 30_000}
    rare = estimate({**usual, "gearbox": "Automatique", "fiscal_power": 8})
    assert rare.price_mad >= estimate(usual).price_mad
    assert rare.confidence == "faible"


@pytest.mark.parametrize("car", CARS, ids=lambda c: f"{c['brand']} {c['model']}")
def test_range_surrounds_the_estimate(car):
    est = estimate(car)
    assert est.low_mad < est.price_mad < est.high_mad


def test_optional_fields_can_be_partial():
    blank = estimate(CLIO)
    assert estimate({**CLIO, "origin": None, "equipment": None}) == blank
    assert estimate({**CLIO, "equipment": []}) == blank
    assert estimate({**CLIO, "origin": "WW au Maroc"}).price_mad > 0
    assert estimate({**CLIO, "equipment": ["Climatisation"]}).price_mad > 0


def test_same_prices_without_native_lightgbm(monkeypatch):
    """Vercel : lightgbm ne se charge pas (libgomp absent) ; le calcul numpy de trees.py doit donner les mêmes prix."""
    import sys
    from app.pricing import estimator
    from app.pricing.trees import TextModel

    expected = [estimate(car) for car in CARS]
    monkeypatch.setitem(sys.modules, "lightgbm", None)  # import lightgbm -> échec, comme sur Vercel
    estimator._load.cache_clear()
    try:
        assert isinstance(estimator._load()[1]["main"], TextModel)
        assert [estimate(car) for car in CARS] == expected
    finally:
        estimator._load.cache_clear()

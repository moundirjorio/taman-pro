from app.saved_searches import match

from .conftest import LISTING, create_listing, csrf, register

CAR = {"brand": "Dacia", "model": "Duster", "title": "Dacia Duster 2020", "fuel": "Diesel", "gearbox": "Manuelle",
       "body_type": "SUV", "price_mad": 165_000, "year": 2020, "mileage_km": 76_000, "city": "Rabat"}


# --- Règles de correspondance --------------------------------------------------

def test_exact_and_similar_matches():
    assert match(CAR, {"brand": "Dacia", "price_max": 170_000}, "city", "Rabat") == ("exact", [])
    assert match(CAR, {"q": "duster"}, "all", None) == ("exact", [])

    level, gaps = match(CAR, {"brand": "Dacia", "price_max": 155_000}, "city", "Rabat")
    assert level == "similar" and "au-dessus de votre budget" in gaps[0]
    assert match(CAR, {"brand": "Dacia", "price_max": 140_000}, "city", "Rabat") == (None, [])  # +18 % : trop loin

    level, gaps = match(CAR, {"year_min": 2021}, "all", None)
    assert level == "similar" and "2020" in gaps[0]
    assert match(CAR, {"year_min": 2022}, "all", None)[0] is None


def test_no_tolerance_on_brand_fuel_or_words():
    assert match(CAR, {"brand": "Renault"}, "all", None)[0] is None
    assert match(CAR, {"fuel": "Essence"}, "all", None)[0] is None
    assert match(CAR, {"q": "logan"}, "all", None)[0] is None


def test_city_area_is_flexible():
    assert match(CAR, {"brand": "Dacia"}, "city", "Casablanca")[0] is None
    level, gaps = match(CAR, {"brand": "Dacia"}, "region", "Salé")  # Rabat et Salé : même région
    assert level == "similar" and "région de Salé" in gaps[0]
    assert match(CAR, {"brand": "Dacia"}, "region", "Casablanca")[0] is None
    assert match(CAR, {"brand": "Dacia"}, "all", "Casablanca") == ("exact", [])


def test_too_many_differences_is_not_similar():
    criteria = {"price_max": 155_000, "year_min": 2021, "km_max": 70_000}
    assert match(CAR, criteria, "all", None)[0] is None


# --- Parcours ------------------------------------------------------------------

def _save_alert(client, query: str, area: str = "region"):
    page = client.get(f"/alertes/recherche?{query}")
    assert page.status_code == 200, page.text
    params = dict(p.split("=") for p in query.split("&"))
    r = client.post("/alertes/recherche", data={"csrf_token": csrf(client), **params, "area": area},
                    follow_redirects=False)
    assert r.status_code == 303
    return page


def test_visitor_must_log_in_then_buyer_is_notified(client, other_client):
    r = other_client.get("/alertes/recherche?brand=Dacia&price_max=170000", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=/alertes/recherche")

    register(other_client)  # ville du profil : Rabat
    assert "Me prévenir" in other_client.get("/annonces/?brand=Dacia&price_max=170000").text
    page = _save_alert(other_client, "brand=Dacia&price_max=170000")
    assert "Rabat-Salé-Kénitra" in page.text  # zone par défaut : la région de la ville du profil
    assert "Dacia" in other_client.get("/alertes").text

    register(client)
    create_listing(client, photos=0)  # Dacia Duster, 165 000 MAD, Rabat
    create_listing(client, photos=0, brand="Renault", model="Clio")  # ne correspond pas

    assert 'class="alert-count" aria-hidden="true">1<' in other_client.get("/").text
    alerts = other_client.get("/alertes").text
    assert "Nouvelles voitures pour vos recherches" in alerts and "Correspond à votre recherche" in alerts
    assert "1 voiture trouvée" in alerts


def test_price_drop_makes_listing_match_once(client, other_client):
    register(client)
    listing_id = create_listing(client, photos=0, price_mad="200000")
    register(other_client)
    _save_alert(other_client, "brand=Dacia&price_max=170000", area="all")
    assert 'class="alert-count"' not in other_client.get("/").text

    for price in ("168000", "160000"):  # deux baisses : une seule alerte
        r = client.post(f"/annonces/{listing_id}/modifier",
                        data={"csrf_token": csrf(client), **LISTING, "price_mad": price}, follow_redirects=False)
        assert r.status_code == 303
    assert 'class="alert-count" aria-hidden="true">1<' in other_client.get("/").text


def test_owner_is_not_notified_and_search_management(client):
    register(client)
    _save_alert(client, "brand=Dacia", area="all")
    _save_alert(client, "brand=Dacia", area="all")  # même recherche : prolongée, pas en double
    create_listing(client, photos=0)
    page = client.get("/alertes").text
    assert "Nouvelles voitures pour vos recherches" not in page  # sa propre annonce
    assert "Mes recherches enregistrées <span class=\"muted\">(1)" in page

    search_id = page.split('action="/alertes/recherche/')[1].split("/")[0]
    r = client.post(f"/alertes/recherche/{search_id}/supprimer", data={"csrf_token": csrf(client)}, follow_redirects=False)
    assert r.status_code == 303
    assert "Aucune recherche enregistrée" in client.get("/alertes").text


def test_empty_search_cannot_be_saved(client):
    register(client)
    r = client.post("/alertes/recherche", data={"csrf_token": csrf(client), "area": "all"})
    assert "Choisissez au moins un critère" in r.text

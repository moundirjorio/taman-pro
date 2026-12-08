from datetime import datetime, timedelta
from functools import partial
from types import SimpleNamespace

from bson import ObjectId

from app.market import analysis, data
from app.market.refresh import refresh
from app.templating import fmt_mad

from .conftest import LISTING, create_listing, csrf, register

AS_OF = datetime(2026, 10, 31)


def fake_estimate(price=180_000):
    return lambda car: SimpleNamespace(price_mad=price, low_mad=int(price * 0.9), high_mad=int(price * 1.1))


def fake_many(price=180_000):
    one = fake_estimate(price)
    return lambda cars: [one(c) for c in cars]


def ad(i, price, days_ago=5, brand="Dacia", model="Duster", year=2020, km=70_000):
    return {"_id": f"test:{brand}{model}{i}-{days_ago}", "brand": brand, "model": model, "year": year,
            "mileage_km": km, "fuel": "Diesel", "gearbox": "Manuelle", "fiscal_power": None, "horsepower": None,
            "condition": None, "first_hand": None, "city": "Rabat", "price_mad": price,
            "prices": [{"price": price, "seen_at": AS_OF - timedelta(days=days_ago)}]}


def listing(price, **car):
    return {"_id": ObjectId(), "owner_id": ObjectId(), "title": "Dacia Duster 2020", "brand": "Dacia",
            "model": "Duster", "year": 2020, "mileage_km": 76_000, "price_mad": price, **car}


def duster_market(n=20, price=190_000, prev_price=None):
    ads = [ad(i, price + (i % 5) * 1000) for i in range(n)]
    if prev_price:
        ads += [ad(i, prev_price + (i % 5) * 1000, days_ago=40) for i in range(n)]
    return ads


# --- Analyse ---------------------------------------------------------------

def test_comparables_give_market_price_and_alert_when_off_market():
    market = analysis.build_market(duster_market(), AS_OF, fake_many())
    check, alert = analysis.check_listing(listing(165_000), market, fake_estimate(), AS_OF)
    assert check["method"] == "comparables" and check["comparables"] == 20
    assert check["fair_price"] == 192_000 and check["gap"] < -0.10
    assert alert

    check, alert = analysis.check_listing(listing(190_000), market, fake_estimate(), AS_OF)
    assert not alert and check["last_alert_gap"] is None


def test_model_fallback_but_never_brand_only():
    # 15 annonces de la même voiture mais d'années trop éloignées : pas de comparables, groupe « modèle » utilisable
    ads = [ad(i, 150_000, year=2014) for i in range(15)]
    market = analysis.build_market(ads, AS_OF, fake_many(150_000))
    check, _ = analysis.check_listing(listing(165_000), market, fake_estimate(180_000), AS_OF)
    assert check["method"] == "model" and check["fair_price"] == 180_000  # rapport 1,0

    # Seule la marque a assez d'annonces : pas de prix du marché
    ads = [ad(i, 150_000, model=f"Autre{i}") for i in range(20)]
    market = analysis.build_market(ads, AS_OF, fake_many(150_000))
    assert analysis.check_listing(listing(165_000), market, fake_estimate(), AS_OF) is None


def test_market_trend_is_measured_on_30_days():
    market = analysis.build_market(duster_market(price=180_000, prev_price=200_000), AS_OF, fake_many())
    check, _ = analysis.check_listing(listing(200_000), market, fake_estimate(), AS_OF)
    assert round(check["trend"], 2) == -0.10
    assert analysis.market_move(check) == check["trend"]
    assert check["trend_label"] == "Dacia Duster 2019–2021"


def test_cooldown_and_gap_growth():
    market = analysis.build_market(duster_market(), AS_OF, fake_many())
    first, alert = analysis.check_listing(listing(165_000), market, fake_estimate(), AS_OF)
    assert alert

    later = listing(165_000, market_check=first)
    _, alert = analysis.check_listing(later, market, fake_estimate(), AS_OF + timedelta(days=7))
    assert not alert  # moins de 14 jours
    _, alert = analysis.check_listing(later, market, fake_estimate(), AS_OF + timedelta(days=20))
    assert not alert  # 14 jours passés, mais l'écart n'a pas grandi

    worse = listing(150_000, market_check=first)
    _, alert = analysis.check_listing(worse, market, fake_estimate(), AS_OF + timedelta(days=20))
    assert alert  # l'écart a grandi de plus de 5 points


def test_csv_rows_are_cleaned():
    row = {"source": "avito", "ad_id": "1", "brand": "Dacia", "model": "Duster", "year": "2020",
           "mileage_km": "76000", "fuel": "Diesel", "gearbox": "Manuelle", "fiscal_power_cv": "6",
           "horsepower_ch": "", "condition": "Comme neuve", "first_owner": "Oui", "city": "Rabat",
           "price_mad": "165000", "duplicate_of": "", "scraped_at": "2026-10-29T10:00:00"}
    ad_ = data.ad_from_row(row)
    assert ad_["_id"] == "avito:1" and ad_["condition"] == "Excellent" and ad_["first_hand"] is True
    assert ad_["prices"] == [{"price": 165_000, "seen_at": datetime(2026, 10, 29, 10)}]
    assert data.ad_from_row({**row, "duplicate_of": "moteur:9"}) is None
    assert data.ad_from_row({**row, "price_mad": "1500"}) is None
    assert data.ad_from_row({**row, "price_mad": ""}) is None


# --- Parcours complet --------------------------------------------------------

def _refresh(client, ads, **kw):
    from app.database import get_db
    return client.portal.call(partial(refresh, get_db(), ads, as_of=AS_OF, now=AS_OF + timedelta(days=1),
                                      estimate=fake_estimate(), estimate_many=fake_many(), model_version="test", **kw))


def test_seller_gets_market_alert_and_can_adjust_or_keep(client):
    register(client)
    listing_id = create_listing(client, photos=0)  # Dacia Duster 2020, 76 000 km, 165 000 MAD

    report = _refresh(client, duster_market(), dry_run=True)
    assert len(report.alerts) == 1 and 'class="alert-count"' not in client.get("/").text  # simulation : rien d'écrit

    report = _refresh(client, duster_market())
    assert report.imported["new"] == 20 and len(report.alerts) == 1
    assert 'class="alert-count" aria-hidden="true">1<' in client.get("/").text

    page = client.get("/alertes").text
    assert "Conseils de prix pour vos annonces" in page and "en dessous" in page
    assert f"/annonces/{listing_id}/modifier?prix=192000" in page
    assert "Prix du marché" in client.get(f"/annonces/{listing_id}").text

    form = client.get(f"/annonces/{listing_id}/modifier?prix=192000").text
    assert "Prix suggéré d'après le marché" in form and 'value="192000"' in form

    # Même marché le lendemain : pas de deuxième alerte (14 jours)
    assert _refresh(client, duster_market()).alerts == []

    # « Garder mon prix »
    notif_id = page.split('action="/alertes/')[1].split("/garder")[0]
    r = client.post(f"/alertes/{notif_id}/garder", data={"csrf_token": csrf(client)}, follow_redirects=False)
    assert r.status_code == 303
    assert "Vous avez choisi de garder votre prix" in client.get("/alertes").text

    # Un autre utilisateur ne peut pas toucher à cette alerte
    client.post("/logout", data={"csrf_token": csrf(client)})
    register(client)
    r = client.post(f"/alertes/{notif_id}/garder", data={"csrf_token": csrf(client)})
    assert r.status_code == 404


def test_changing_price_resolves_market_alert(client):
    register(client)
    listing_id = create_listing(client, photos=0)
    _refresh(client, duster_market())

    r = client.post(f"/annonces/{listing_id}/modifier",
                    data={"csrf_token": csrf(client), **LISTING, "price_mad": "192000"}, follow_redirects=False)
    assert r.status_code == 303
    page = client.get("/alertes").text
    assert "Prix modifié depuis ce conseil" in page
    assert "Votre prix est dans le marché" in client.get(f"/annonces/{listing_id}").text
    assert fmt_mad(192_000) in page

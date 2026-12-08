"""Offres payantes : quota gratuit, abonnements Pro validés par un admin, essai, Boost, statistiques et admin."""
from datetime import timedelta

from app import billing

from .conftest import create_listing, csrf, register


def _db():
    from app.database import get_db
    return get_db()


def _call(client, coro_fn, *args):
    return client.portal.call(coro_fn, *args)


def _make_admin(client, email):
    async def go():
        await _db().users.update_one({"email": email}, {"$set": {"is_admin": True}})
    _call(client, go)


def _user(client, email):
    async def go():
        return await _db().users.find_one({"email": email})
    return _call(client, go)


def _pending(client):
    async def go():
        return await _db().orders.find({"status": "pending"}).to_list(length=50)
    return _call(client, go)


def _request_plan(client, plan="essentiel", **data):
    form = {"csrf_token": csrf(client, "/offres"), "business_name": "Garage Atlas", "method": "virement", **data}
    return client.post(f"/offres/{plan}", data=form, follow_redirects=False)


def _validate(admin_client, order_id, reference="VIR-001"):
    r = admin_client.post(f"/admin/demandes/{order_id}/valider",
                          data={"csrf_token": csrf(admin_client, "/admin"), "reference": reference},
                          follow_redirects=False)
    assert r.status_code == 303


def _set_status(client, listing_id, status):
    return client.post(f"/annonces/{listing_id}/statut", data={"csrf_token": csrf(client), "status": status},
                       follow_redirects=False)


def test_free_account_is_limited_to_three_listings(client):
    register(client)
    ids = [create_listing(client, photos=0) for _ in range(3)]

    r = client.post("/annonces/nouvelle", data={"csrf_token": csrf(client)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/compte/offre"
    assert "3 annonces en ligne" in client.get("/compte/offre").text
    assert client.get("/annonces/nouvelle", follow_redirects=False).status_code == 303

    assert _set_status(client, ids[0], "sold").status_code == 303
    create_listing(client, photos=0)  # une place s'est libérée
    r = _set_status(client, ids[0], "active")  # remise en ligne : de nouveau 4, refusée
    assert r.headers["location"] == "/compte/offre"


def test_subscription_is_activated_by_admin(client, other_client):
    garage = register(client)
    listing_id = create_listing(client, photos=0)
    assert client.get("/pro/statistiques", follow_redirects=False).headers["location"] == "/offres"

    assert _request_plan(client).status_code == 303
    assert "En attente de paiement" in client.get("/compte/offre").text
    assert _request_plan(client).status_code == 422  # une seule demande en attente

    admin = register(other_client)
    _make_admin(other_client, admin)
    page = other_client.get("/admin").text
    assert "Garage Atlas" in page and garage in page
    _validate(other_client, _pending(client)[0]["_id"])

    user = _user(client, garage)
    assert billing.plan_of(user).key == "essentiel" and user["plan_paid"] is True
    assert "✓ Garage vérifié" in client.get("/mes-annonces").text
    seen = other_client.get(f"/annonces/{listing_id}").text
    assert "Garage Atlas" in seen and "✓ Garage vérifié" in seen
    assert "✓ Garage vérifié" in other_client.get("/annonces/").text
    assert client.get("/pro/statistiques").status_code == 200
    for _ in range(3):
        create_listing(client, photos=0)  # 4 annonces : au-delà du quota gratuit

    other_client.get(f"/annonces/{listing_id}")
    assert "Pros payants" in other_client.get("/admin").text


def test_trial_once_without_payment(client, other_client):
    garage = register(client)
    r = _request_plan(client, method="", trial="on")
    assert r.status_code == 303
    order = _pending(client)[0]
    assert order["trial"] and order["amount_mad"] == 0

    _make_admin(other_client, register(other_client))
    _validate(other_client, order["_id"])
    user = _user(client, garage)
    assert user["trial_used"] and not user["plan_paid"]
    assert billing.plan_of(user).key == "essentiel"

    r = _request_plan(client, method="", trial="on")
    assert r.status_code == 422 and "essai gratuit" in r.text


def test_boost_puts_listing_first_until_it_expires(client, other_client):
    register(client)
    boosted = create_listing(client, photos=0, model="Logan")
    create_listing(client, photos=0, model="Sandero")  # plus récente : normalement en tête

    r = client.post(f"/annonces/{boosted}/booster", data={"csrf_token": csrf(client), "method": "cash"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert "Boost demandé" in client.get("/mes-annonces").text

    _make_admin(other_client, register(other_client))
    _validate(other_client, _pending(client)[0]["_id"])

    page = other_client.get("/annonces/").text
    assert page.index("Logan") < page.index("Sandero") and "En vedette" in page

    async def expire():
        past = billing.now() - timedelta(minutes=1)
        await _db().listings.update_one({"model": "Logan"}, {"$set": {"boosted_until": past}})
        await billing.expire_boosts(_db())
    _call(client, expire)
    page = other_client.get("/annonces/").text
    assert page.index("Sandero") < page.index("Logan")


def test_pro_plus_boosts_are_included(client, other_client):
    garage = register(client)
    listing_id = create_listing(client, photos=0)
    _request_plan(client, plan="plus", business_name="Auto Prestige")
    _make_admin(other_client, register(other_client))
    _validate(other_client, _pending(client)[0]["_id"])

    r = client.post(f"/annonces/{listing_id}/booster", data={"csrf_token": csrf(client)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/annonces/{listing_id}"
    assert not _pending(client)  # aucun paiement à valider
    assert "En vedette" in client.get(f"/annonces/{listing_id}").text
    assert billing.plan_of(_user(client, garage)).stock_report


def test_admin_can_stop_and_extend_and_pages_are_hidden(client, other_client):
    garage = register(client)
    listing_id = create_listing(client, photos=0)
    assert client.get("/admin").status_code == 404  # pas admin

    _request_plan(client)
    _make_admin(other_client, register(other_client))
    _validate(other_client, _pending(client)[0]["_id"])
    user = _user(client, garage)

    r = other_client.post(f"/admin/abonnes/{user['_id']}/prolonger", data={"csrf_token": csrf(other_client, "/admin")},
                          follow_redirects=False)
    assert r.status_code == 303
    assert _user(client, garage)["plan_until"] > user["plan_until"] + timedelta(days=29)

    other_client.post(f"/admin/abonnes/{user['_id']}/arreter", data={"csrf_token": csrf(other_client, "/admin")})
    assert billing.plan_of(_user(client, garage)).key == "free"
    assert "Garage vérifié" not in other_client.get(f"/annonces/{listing_id}").text


def test_client_can_cancel_and_admin_can_refuse(client, other_client):
    register(client)
    _request_plan(client)
    order = _pending(client)[0]
    client.post(f"/compte/offre/{order['_id']}/annuler", data={"csrf_token": csrf(client)})
    assert not _pending(client)

    _request_plan(client, plan="plus")
    _make_admin(other_client, register(other_client))
    other_client.post(f"/admin/demandes/{_pending(client)[0]['_id']}/refuser",
                      data={"csrf_token": csrf(other_client, "/admin")})
    assert not _pending(client)
    assert "Refusée" in client.get("/compte/offre").text


def test_offers_page_is_public(client):
    from app.templating import fmt_number
    page = client.get("/offres").text
    assert ">990<" in page and f">{fmt_number(1990)}<" in page and ">49<" in page


def test_health_check(client):
    assert client.get("/sante").json() == {"ok": True}

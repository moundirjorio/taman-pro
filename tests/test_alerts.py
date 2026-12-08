from app.templating import fmt_mad

from .conftest import LISTING, create_listing, csrf, register


def _edit_price(client, listing_id: str, price: str):
    r = client.post(f"/annonces/{listing_id}/modifier",
                    data={"csrf_token": csrf(client), **LISTING, "price_mad": price}, follow_redirects=False)
    assert r.status_code == 303, r.text


def _follow(client, listing_id: str):
    r = client.post(f"/annonces/{listing_id}/suivre", data={"csrf_token": csrf(client)}, follow_redirects=False)
    assert r.status_code == 303, r.text


def test_follower_is_notified_of_price_drop(client, other_client):
    register(client)
    listing_id = create_listing(client, photos=0)

    register(other_client)
    assert "Suivre le prix" in other_client.get(f"/annonces/{listing_id}").text
    _follow(other_client, listing_id)
    assert "Prix suivi" in other_client.get(f"/annonces/{listing_id}").text
    assert 'class="alert-count"' not in other_client.get("/").text

    _edit_price(client, listing_id, "150000")

    home = other_client.get("/").text
    assert 'class="alert-count" aria-hidden="true">1<' in home
    page = other_client.get("/alertes").text
    assert fmt_mad(165000) in page and fmt_mad(150000) in page and "Nouveau" in page
    assert "depuis votre suivi" in page

    # La page a été consultée : plus de compteur, la notification reste dans l'historique
    assert 'class="alert-count"' not in other_client.get("/").text
    page = other_client.get("/alertes").text
    assert fmt_mad(150000) in page and "Nouveau" not in page

    detail = other_client.get(f"/annonces/{listing_id}").text
    assert "Prix en baisse de" in detail and fmt_mad(165000) in detail  # affichage de la baisse (main)


def test_no_notification_without_price_change_or_after_unfollow(client, other_client):
    register(client)
    listing_id = create_listing(client, photos=0)
    register(other_client)
    _follow(other_client, listing_id)

    _edit_price(client, listing_id, LISTING["price_mad"])  # même prix : rien
    assert 'class="alert-count"' not in other_client.get("/").text

    _follow(other_client, listing_id)  # deuxième clic : ne plus suivre
    assert "Suivre le prix" in other_client.get(f"/annonces/{listing_id}").text
    _edit_price(client, listing_id, "170000")
    assert 'class="alert-count"' not in other_client.get("/").text
    assert "Vous ne suivez encore aucune annonce" in other_client.get("/alertes").text


def test_owner_cannot_follow_and_visitor_must_log_in(client, other_client):
    register(client)
    listing_id = create_listing(client, photos=0)
    assert "Suivre le prix" not in client.get(f"/annonces/{listing_id}").text
    r = client.post(f"/annonces/{listing_id}/suivre", data={"csrf_token": csrf(client)})
    assert r.status_code == 400

    assert "Se connecter pour suivre le prix" in other_client.get(f"/annonces/{listing_id}").text
    assert other_client.get("/alertes", follow_redirects=False).headers["location"].startswith("/login")

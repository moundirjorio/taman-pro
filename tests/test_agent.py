import asyncio
from functools import partial

from app.agent import send as agent
from app.agent.mailer import EmailNotConfigured, EmailSettings, load_settings

from .conftest import create_listing, csrf, register

SETTINGS = EmailSettings(address="tamanpro.alertes@gmail.com", password="x", site_url="http://site.test")


def _run(client, sent, **kw):
    from app.database import get_db
    return client.portal.call(partial(agent.run, get_db(), SETTINGS, sent.append, **kw))


def _opt_in(client, on=True):
    r = client.post("/compte/alertes-email", data={"csrf_token": csrf(client, "/compte"),
                                                   "email_alerts": "on" if on else "off"}, follow_redirects=False)
    assert r.status_code == 303


def _save_search(client, **criteria):
    r = client.post("/alertes/recherche", data={"csrf_token": csrf(client), **criteria, "area": "all"},
                    follow_redirects=False)
    assert r.status_code == 303


def test_buyer_gets_one_email_with_new_cars(client, other_client):
    buyer = register(other_client)
    _opt_in(other_client)
    _save_search(other_client, brand="Dacia")

    register(client)
    create_listing(client, photos=0)
    create_listing(client, photos=0, model="Logan")

    sent = []
    report = _run(client, sent)
    assert report.emails == 1 and report.alerts == 2
    message = sent[0]
    assert message["To"] == buyer
    assert message["Subject"] == "🚗 2 nouvelles voitures pour vos recherches"
    html = message.get_body(("html",)).get_content()
    assert "Dacia Duster 2020" in html and "http://site.test/annonces/" in html
    assert "http://site.test/alertes/desabonner/" in html and message["List-Unsubscribe"]

    # Déjà envoyées : rien au passage suivant
    assert _run(client, sent).emails == 0 and len(sent) == 1


def test_no_email_without_consent_but_sent_even_if_seen(client, other_client):
    register(other_client)
    _save_search(other_client, brand="Dacia")
    register(client)
    create_listing(client, photos=0)

    sent = []
    assert _run(client, sent).emails == 0  # pas d'accord pour les e-mails

    _opt_in(other_client)
    assert _run(client, sent).emails == 0  # alerte antérieure à l'accord : pas envoyée

    create_listing(client, photos=0, model="Logan")
    other_client.get("/alertes")  # vue sur le site : l'e-mail part quand même, une seule fois
    report = _run(client, sent)
    assert report.emails == 1 and report.alerts == 1
    assert _run(client, sent).emails == 0


def test_test_mode_and_dry_run_do_not_mark_alerts(client, other_client):
    register(other_client)
    _opt_in(other_client)
    _save_search(other_client, brand="Dacia")
    register(client)
    create_listing(client, photos=0)

    sent = []
    report = _run(client, sent, dry_run=True)
    assert report.emails == 0 and not sent and "Objet : 🚗 Une voiture pour votre recherche" in report.previews[0]

    _run(client, sent, test_to="moi@test.ma")
    assert sent[0]["To"] == "moi@test.ma"
    assert _run(client, sent).emails == 1  # toujours à envoyer au vrai destinataire


def test_unsubscribe_link_and_account_toggle(client, other_client):
    register(other_client)
    _opt_in(other_client)
    assert "✓ Activées" in other_client.get("/compte").text
    _save_search(other_client, brand="Dacia")
    register(client)
    create_listing(client, photos=0)

    sent = []
    _run(client, sent)
    link = sent[0]["List-Unsubscribe"].strip("<>").replace("http://site.test", "")
    r = client.get(link, follow_redirects=False)  # sans être connecté en tant que ce membre
    assert r.status_code == 303
    assert "Activer les alertes par e-mail" in other_client.get("/compte").text

    create_listing(client, photos=0, model="Logan")
    assert _run(client, sent).emails == 0


def test_email_sent_immediately_when_alert_created(client, other_client, monkeypatch):
    from app.agent import instant

    sent = []

    class FakeMailer:
        def __init__(self, settings):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def send(self, message):
            sent.append(message)

    monkeypatch.setenv("EMAIL_INSTANT", "1")
    monkeypatch.setattr(instant, "load_settings", lambda: SETTINGS)
    monkeypatch.setattr(instant, "Mailer", FakeMailer)
    monkeypatch.setattr(instant, "_log", lambda line: None)

    buyer = register(other_client)
    _opt_in(other_client)
    _save_search(other_client, brand="Dacia")
    register(client)
    create_listing(client, photos=0)  # l'e-mail part pendant la requête, sans attendre l'agent planifié

    async def wait():
        while instant._tasks:
            await asyncio.gather(*list(instant._tasks))

    client.portal.call(wait)
    assert len(sent) == 1 and sent[0]["To"] == buyer
    assert _run(client, []).emails == 0  # déjà marqué envoyé


def test_daily_limit(client, other_client, monkeypatch):
    register(other_client)
    _opt_in(other_client)
    _save_search(other_client, brand="Dacia")
    register(client)
    create_listing(client, photos=0)

    monkeypatch.setattr(agent, "DAILY_LIMIT", 0)
    sent = []
    report = _run(client, sent)
    assert report.emails == 0 and report.skipped_limit == 1


def test_settings_file(tmp_path, monkeypatch):
    for key in ("EMAIL_ADDRESS", "EMAIL_APP_PASSWORD", "SITE_URL", "EMAIL_TEST_TO"):
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / "email-credentials.env"
    path.write_text("EMAIL_ADDRESS=a@gmail.com\nEMAIL_APP_PASSWORD=abcd efgh ijkl mnop\nSITE_URL=https://taman.ma/\n",
                    encoding="utf-8")
    settings = load_settings(path)
    assert settings.password == "abcdefghijklmnop" and settings.site_url == "https://taman.ma"
    assert settings.smtp_host == "smtp.gmail.com" and settings.test_to is None

    path.write_text("EMAIL_ADDRESS=a@gmail.com\n", encoding="utf-8")
    try:
        load_settings(path)
        raise AssertionError("mot de passe manquant non détecté")
    except EmailNotConfigured:
        pass

"""Réglages et envoi des e-mails par SMTP (Gmail par défaut : gratuit, environ 500 e-mails par jour).

Réglages dans email-credentials.env à la racine du projet (jamais envoyé sur GitHub), ou en variables
d'environnement du même nom, qui ont priorité :

    EMAIL_ADDRESS=tamanpro.alertes@gmail.com
    EMAIL_APP_PASSWORD=abcd efgh ijkl mnop     (mot de passe d'application Google, pas celui du compte)
    EMAIL_FROM_NAME=Taman Pro
    SITE_URL=http://127.0.0.1:8010             (adresse du site dans les liens des e-mails)
    EMAIL_TEST_TO=                             (si rempli : tout part à cette adresse, rien n'est marqué envoyé)
    EMAIL_SMTP_HOST=smtp.gmail.com
    EMAIL_SMTP_PORT=465
"""
import os
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

from ..config import BASE_DIR

CREDENTIALS_FILE = BASE_DIR / "email-credentials.env"


class EmailNotConfigured(RuntimeError):
    pass


@dataclass
class EmailSettings:
    address: str
    password: str
    from_name: str = "Taman Pro"
    site_url: str = "http://127.0.0.1:8010"
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    test_to: str | None = None


def _read_env_file(path: Path) -> dict[str, str]:
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def load_settings(path: Path = CREDENTIALS_FILE) -> EmailSettings:
    file_values = _read_env_file(path)
    get = lambda key, default="": os.getenv(key) or file_values.get(key) or default  # noqa: E731
    address, password = get("EMAIL_ADDRESS"), get("EMAIL_APP_PASSWORD").replace(" ", "")
    if not address or not password:
        raise EmailNotConfigured(
            f"E-mail non configuré : remplissez EMAIL_ADDRESS et EMAIL_APP_PASSWORD dans {path.name} "
            "(modèle : email-credentials.example.env).")
    return EmailSettings(
        address=address, password=password, from_name=get("EMAIL_FROM_NAME", "Taman Pro"),
        site_url=get("SITE_URL", "http://127.0.0.1:8010").rstrip("/"),
        smtp_host=get("EMAIL_SMTP_HOST", "smtp.gmail.com"), smtp_port=int(get("EMAIL_SMTP_PORT", "465")),
        test_to=get("EMAIL_TEST_TO") or None,
    )


class Mailer:
    """Une connexion SMTP pour tout un lot d'e-mails : with Mailer(settings) as mailer: mailer.send(msg)
    La connexion n'est ouverte qu'au premier envoi : un passage sans e-mail ne se connecte pas à Gmail."""

    def __init__(self, settings: EmailSettings):
        self.settings = settings
        self._smtp: smtplib.SMTP | None = None

    def __enter__(self):
        return self

    def _connect(self) -> None:
        context = ssl.create_default_context()
        if self.settings.smtp_port == 465:
            self._smtp = smtplib.SMTP_SSL(self.settings.smtp_host, self.settings.smtp_port, context=context, timeout=30)
        else:
            self._smtp = smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=30)
            self._smtp.starttls(context=context)
        try:
            self._smtp.login(self.settings.address, self.settings.password)
        except smtplib.SMTPAuthenticationError as exc:
            self._smtp.close()
            self._smtp = None
            raise EmailNotConfigured(
                "Connexion refusée par le serveur e-mail. Pour Gmail, utilisez un mot de passe d'application "
                "(Compte Google → Sécurité → Validation en deux étapes → Mots de passe des applications), "
                "pas le mot de passe du compte.") from exc

    def send(self, message: EmailMessage) -> None:
        if self._smtp is None:
            self._connect()
        self._smtp.send_message(message)

    def __exit__(self, *exc):
        if self._smtp is not None:
            try:
                self._smtp.quit()
            except smtplib.SMTPException:
                pass

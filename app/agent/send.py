"""Agent d'alertes par e-mail. Le site l'appelle dès qu'une alerte est créée (instant.py) ; à la main :

    python -m app.agent.send                      # envoie les e-mails
    python -m app.agent.send --dry-run            # affiche ce qui serait envoyé, sans rien envoyer
    python -m app.agent.send --test-to moi@x.com  # envoie tout à cette adresse, sans rien marquer envoyé
    pythonw -m app.agent.send --log logs/agent-alertes.log   # sans fenêtre (tâche planifiée)

Pour chaque utilisateur ayant activé les alertes par e-mail : ses notifications pas encore envoyées et
créées après son inscription aux e-mails, groupées en un seul e-mail, même s'il les a déjà vues sur le site.
Au plus DAILY_LIMIT e-mails par jour (Gmail gratuit : environ 500).
"""
import argparse
import asyncio
import contextlib
import io
import secrets
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from typing import Callable

from ..templating import templates
from .mailer import EmailNotConfigured, EmailSettings, Mailer, load_settings

DAILY_LIMIT = 450
MAX_ALERTS_PER_EMAIL = 20


@dataclass
class Report:
    users: int = 0
    emails: int = 0
    alerts: int = 0
    skipped_limit: int = 0
    failed: list[str] = field(default_factory=list)
    previews: list[str] = field(default_factory=list)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def subject_for(notes: list[dict]) -> str:
    kinds = {n["kind"] for n in notes}
    if kinds == {"search_match"}:
        return (f"🚗 Une voiture pour votre recherche : {notes[0]['listing_title']}" if len(notes) == 1
                else f"🚗 {len(notes)} nouvelles voitures pour vos recherches")
    if kinds == {"market_price"} and len(notes) == 1:
        return f"📊 Conseil de prix pour votre annonce {notes[0]['listing_title']}"
    if kinds == {"price_change"} and len(notes) == 1:
        return f"🔔 Le prix de « {notes[0]['listing_title']} » a changé"
    return f"🔔 {len(notes)} nouvelles alertes Taman Pro"


def build_message(user: dict, notes: list[dict], settings: EmailSettings, to: str) -> EmailMessage:
    for n in notes:
        n["listing_id"] = str(n["listing_id"])
    context = {
        "first_name": (user.get("full_name") or "").split(" ")[0] or "et bienvenue",
        "found": [n for n in notes if n["kind"] == "search_match"],
        "price_changes": [n for n in notes if n["kind"] == "price_change"],
        "market": [n for n in notes if n["kind"] == "market_price"],
        "site_url": settings.site_url,
        "unsubscribe_url": f"{settings.site_url}/alertes/desabonner/{user['unsubscribe_token']}",
        "subject": subject_for(notes),
    }
    message = EmailMessage()
    message["Subject"] = context["subject"]
    message["From"] = formataddr((settings.from_name, settings.address))
    message["To"] = to
    message["Message-ID"] = make_msgid(domain=settings.address.split("@")[-1])
    message["List-Unsubscribe"] = f"<{context['unsubscribe_url']}>"
    message.set_content(templates.env.get_template("emails/alerts.txt").render(context))
    message.add_alternative(templates.env.get_template("emails/alerts.html").render(context), subtype="html")
    return message


async def run(db, settings: EmailSettings, send: Callable[[EmailMessage], None], *, dry_run: bool = False,
              test_to: str | None = None, now: datetime | None = None) -> Report:
    report, now = Report(), now or _now()
    test_to = test_to or settings.test_to
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    sent_today = await db.email_log.count_documents({"sent_at": {"$gte": day_start}})

    async for user in db.users.find({"email_alerts": True}):
        notes = await db.notifications.find({
            "user_id": user["_id"], "emailed_at": None,
            "created_at": {"$gte": user.get("email_opt_in_at") or now},
        }).sort("created_at", -1).to_list(length=MAX_ALERTS_PER_EMAIL)
        if not notes:
            continue
        report.users += 1
        if not user.get("unsubscribe_token"):
            user["unsubscribe_token"] = secrets.token_urlsafe(24)
            await db.users.update_one({"_id": user["_id"]}, {"$set": {"unsubscribe_token": user["unsubscribe_token"]}})
        if sent_today + report.emails >= DAILY_LIMIT:
            report.skipped_limit += 1
            continue

        message = build_message(user, notes, settings, to=test_to or user["email"])
        if dry_run:
            report.previews.append(f"À : {message['To']}\nObjet : {message['Subject']}\n\n"
                                   f"{message.get_body(('plain',)).get_content()}")
            continue
        try:
            await asyncio.to_thread(send, message)  # SMTP bloquant : hors de la boucle, le site reste fluide
        except EmailNotConfigured:  # mauvais mot de passe : inutile d'essayer les autres
            raise
        except Exception as exc:  # une adresse refusée ne doit pas bloquer les autres
            report.failed.append(f"{user['email']} : {exc}")
            continue
        report.emails += 1
        report.alerts += len(notes)
        await db.email_log.insert_one({"to": message["To"], "user_id": user["_id"], "sent_at": now,
                                       "notifications": [n["_id"] for n in notes], "test": bool(test_to)})
        if not test_to:  # en test, les vrais destinataires les recevront plus tard
            await db.notifications.update_many({"_id": {"$in": [n["_id"] for n in notes]}},
                                               {"$set": {"emailed_at": now}})
    # L'historique d'envoi ne sert qu'au plafond quotidien : inutile de le garder longtemps
    await db.email_log.delete_many({"sent_at": {"$lt": now - timedelta(days=30)}})
    return report


async def _main(dry_run: bool, test_to: str | None, quiet: bool = False) -> int:
    from ..database import close_mongo_connection, connect_to_mongo, get_db
    try:
        settings = load_settings()
    except EmailNotConfigured as exc:
        print(exc, file=sys.stderr)
        return 1
    await connect_to_mongo()
    try:
        if dry_run:
            report = await run(get_db(), settings, lambda m: None, dry_run=True, test_to=test_to)
        else:
            with Mailer(settings) as mailer:
                report = await run(get_db(), settings, mailer.send, test_to=test_to)
    except EmailNotConfigured as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        await close_mongo_connection()

    if quiet and not (report.users or report.failed):
        return 0  # passage sans rien à envoyer : rien à journaliser
    stamp = datetime.now().strftime("%d/%m/%Y %H:%M")
    for preview in report.previews:
        print("-" * 60 + "\n" + preview)
    mode = " (SIMULATION)" if dry_run else f" (TEST : tout envoyé à {test_to or settings.test_to})" if (test_to or settings.test_to) else ""
    print(f"[{stamp}] Agent d'alertes{mode} : {report.emails} e-mail(s) envoyé(s), {report.alerts} alerte(s), "
          f"{report.users} utilisateur(s) concerné(s)")
    if report.skipped_limit:
        print(f"  Plafond quotidien de {DAILY_LIMIT} e-mails atteint : {report.skipped_limit} reporté(s) à demain")
    for failure in report.failed:
        print(f"  Échec : {failure}", file=sys.stderr)
    return 1 if report.failed else 0


def main() -> int:
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Envoie par e-mail les nouvelles alertes des utilisateurs.")
    parser.add_argument("--dry-run", action="store_true", help="affiche les e-mails sans les envoyer")
    parser.add_argument("--test-to", help="envoie tout à cette adresse, sans marquer les alertes comme envoyées")
    parser.add_argument("--log", help="ajoute le compte rendu à ce fichier, seulement si quelque chose s'est passé")
    args = parser.parse_args()
    if not args.log:
        return asyncio.run(_main(args.dry_run, args.test_to))

    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        try:
            code = asyncio.run(_main(args.dry_run, args.test_to, quiet=True))
        except Exception as exc:  # pythonw n'a pas de console : l'erreur doit aller dans le journal
            stamp = datetime.now().strftime("%d/%m/%Y %H:%M")
            print(f"[{stamp}] Agent d'alertes : erreur {type(exc).__name__} : {exc}")
            code = 1
    lines = [line for line in output.getvalue().splitlines()
             if line.strip() and line not in ("Connected to MongoDB Atlas", "MongoDB connection closed")]
    if lines:
        log = Path(args.log)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())

"""Envoi immédiat des alertes par e-mail, depuis le site.

Dès qu'une action crée des alertes (nouvelle annonce, prix modifié, annonce remise en ligne), le site appelle
trigger() : l'agent tourne aussitôt en tâche de fond, sans ralentir la page. Un seul passage à la fois ; une
alerte créée pendant un passage en relance un juste après. Une vérification toutes les 15 minutes rattrape
le reste (conseils de prix du marché, créés hors du site, et envois échoués).

Désactivé avec EMAIL_INSTANT=0 (tests) ou si l'e-mail n'est pas configuré.
"""
import asyncio
import os
from datetime import datetime

from ..config import BASE_DIR
from ..database import get_db
from . import send as agent
from .mailer import EmailNotConfigured, Mailer, load_settings

FALLBACK_EVERY = 15 * 60
LOG_FILE = BASE_DIR / "logs" / "agent-alertes.log"

_lock = asyncio.Lock()
_pending = False
_tasks: set[asyncio.Task] = set()


def enabled() -> bool:
    return os.getenv("EMAIL_INSTANT", "1") != "0"


def _spawn(coro) -> None:
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)  # garde une référence jusqu'à la fin de la tâche
    task.add_done_callback(_tasks.discard)


def trigger() -> None:
    """À appeler après la création d'alertes : envoie les e-mails tout de suite, en tâche de fond."""
    global _pending
    if not enabled():
        return
    _pending = True
    if not _lock.locked():
        _spawn(_drain())


async def _drain() -> None:
    global _pending
    async with _lock:
        while _pending:
            _pending = False
            await _run_once()


def _log(line: str) -> None:
    stamp = datetime.now().strftime("%d/%m/%Y %H:%M")
    print(f"[{stamp}] {line}")
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"[{stamp}] {line}\n")
    except OSError:
        pass


async def _run_once() -> None:
    try:
        settings = load_settings()
    except EmailNotConfigured:
        return
    try:
        with Mailer(settings) as mailer:
            report = await agent.run(get_db(), settings, mailer.send)
    except Exception as exc:  # ne jamais faire tomber le site à cause de l'e-mail
        _log(f"Agent d'alertes : erreur {type(exc).__name__} : {exc}")
        return
    if report.users or report.failed:
        mode = f" (TEST : tout envoyé à {settings.test_to})" if settings.test_to else ""
        _log(f"Agent d'alertes{mode} : {report.emails} e-mail(s) envoyé(s), {report.alerts} alerte(s), "
             f"{report.users} utilisateur(s) concerné(s)")
        if report.skipped_limit:
            _log(f"  Plafond quotidien atteint : {report.skipped_limit} e-mail(s) reporté(s)")
        for failure in report.failed:
            _log(f"  Échec : {failure}")


async def _fallback_loop() -> None:
    while True:
        trigger()
        await asyncio.sleep(FALLBACK_EVERY)


def start() -> None:
    """Au démarrage du site : envoie ce qui attend, puis vérifie toutes les 15 minutes."""
    if enabled():
        _spawn(_fallback_loop())


async def stop() -> None:
    for task in list(_tasks):
        task.cancel()
    await asyncio.gather(*_tasks, return_exceptions=True)

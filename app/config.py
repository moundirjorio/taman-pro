import os
import secrets
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

BASE_DIR = Path(__file__).resolve().parent.parent

def _with_database(uri: str, name: str) -> str:
    """Ajoute le nom de base à l'URI Atlas, qu'elle se termine par « / », « /?appName=… » ou rien."""
    parts = urlsplit(uri)
    params = dict(parse_qsl(parts.query))
    params.setdefault("retryWrites", "true")
    params.setdefault("w", "majority")
    path = parts.path if parts.path.strip("/") else "/" + name
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(params), ""))


def _load_mongodb_url() -> str:
    url = os.getenv("MONGODB_URL")
    if url:
        # Sans nom de base dans l'URI, pymongo refuse de démarrer (« No default database defined »)
        return url if urlsplit(url).path.strip("/") else _with_database(url, "taman_pro")
    # Load from atlas-credentials.env
    creds_file = BASE_DIR / "atlas-credentials.env"
    if creds_file.exists():
        for line in creds_file.read_text().splitlines():
            line = line.strip()
            if line.startswith("MONGODB_URI="):
                line = line.split("=", 1)[1]
            # Accepte aussi une URI seule sur la ligne (sans « MONGODB_URI= »)
            uri = line.strip('"').strip("'")
            if uri.startswith(("mongodb://", "mongodb+srv://")):
                return _with_database(uri, "taman_pro")
    return "mongodb://localhost:27017/taman_pro"

MONGODB_URL = _load_mongodb_url()
DATABASE_URL = MONGODB_URL  # Kept for backwards compatibility if needed
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", BASE_DIR / "uploads"))

MAX_PHOTOS = 10
MAX_PHOTO_BYTES = 5 * 1024 * 1024
LISTINGS_PER_PAGE = 12
SESSION_MAX_AGE = 14 * 24 * 3600
# Mettre HTTPS_ONLY=1 en production (cookie de session envoyé uniquement en HTTPS)
HTTPS_ONLY = os.getenv("HTTPS_ONLY", "0") == "1"


def _load_secret_key() -> str:
    key = os.getenv("SECRET_KEY")
    if key:
        return key
    # En dev : clé générée une fois et conservée pour que les sessions survivent aux redémarrages
    key_file = BASE_DIR / ".secret_key"
    if key_file.exists():
        return key_file.read_text().strip()
    key = secrets.token_urlsafe(48)
    key_file.write_text(key)
    return key


SECRET_KEY = _load_secret_key()

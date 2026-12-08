import os
import re
import uuid

# Base isolée, configurée avant l'import de l'application.
# Jamais la base Atlas : MongoDB local, base jetable (surcharger avec TEST_MONGODB_URL)
os.environ["MONGODB_URL"] = os.getenv("TEST_MONGODB_URL", f"mongodb://localhost:27017/taman_test_{uuid.uuid4().hex[:8]}")
os.environ["SECRET_KEY"] = "test-secret"
os.environ["EMAIL_INSTANT"] = "0"  # jamais de vrai e-mail pendant les tests

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

LISTING = {
    "brand": "Dacia", "model": "Duster", "year": "2020", "mileage_km": "76000",
    "fuel": "Diesel", "gearbox": "Manuelle", "fiscal_power": "6", "price_mad": "165000",
    "condition": "Très bon", "body_type": "SUV", "color": "Blanc",
    "city": "Rabat", "title": "", "description": "Très bon état, entretien suivi, carnet à jour.",
}


def csrf(client: TestClient, path: str = "/") -> str:
    return CSRF_RE.search(client.get(path).text).group(1)


def register(client: TestClient, email: str | None = None) -> str:
    email = email or f"user-{uuid.uuid4().hex[:8]}@test.ma"
    r = client.post("/register", data={
        "csrf_token": csrf(client, "/register"), "full_name": "Test User", "email": email,
        "phone": "06 12 34 56 78", "city": "Rabat", "password": "motdepasse", "password_confirm": "motdepasse",
    }, follow_redirects=False)
    assert r.status_code == 303, r.text
    return email


def create_listing(client: TestClient, photos: int = 1, **overrides) -> str:
    files = [("photos", (f"p{i}.png", PNG, "image/png")) for i in range(photos)]
    r = client.post("/annonces/nouvelle", data={"csrf_token": csrf(client), **LISTING, **overrides},
                    files=files or None, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r.headers["location"].rsplit("/", 1)[1]


@pytest.fixture(scope="session", autouse=True)
def _drop_test_database():
    yield
    if os.getenv("TAMAN_TEST_MEMORY") == "1":
        return
    from pymongo import MongoClient
    with MongoClient(os.environ["MONGODB_URL"]) as mongo:
        mongo.drop_database(mongo.get_database().name)


@pytest.fixture(autouse=True)
def memory_backend(monkeypatch):
    """Opt-in isolated backend for development without a local MongoDB server.

    Keeps real routes and upload validation; replaces MongoDB and GridFS I/O only.
    """
    if os.getenv("TAMAN_TEST_MEMORY") != "1":
        return
    from mongomock.collection import BulkOperationBuilder
    from mongomock_motor import AsyncMongoMockClient
    from app import database, main, photos

    # pymongo ≥ 4.11 passe sort= aux UpdateOne de bulk_write ; mongomock 4.3 (dernière version) ne le connaît pas
    add_update = BulkOperationBuilder.add_update

    def add_update_without_sort(self, *args, sort=None, **kwargs):
        assert sort is None, "tri dans bulk_write non pris en charge par mongomock"
        return add_update(self, *args, **kwargs)

    monkeypatch.setattr(BulkOperationBuilder, "add_update", add_update_without_sort)

    async def connect():
        database.db.client = AsyncMongoMockClient()
        database.db.db = database.db.client.taman_test

    files = {}

    async def store(filename, data):
        files[filename] = (data, photos.CONTENT_TYPES[filename.rsplit('.', 1)[-1]])

    async def load(filename):
        return files.get(filename)

    async def delete(filename):
        files.pop(filename, None)

    monkeypatch.setattr(main, "connect_to_mongo", connect)
    monkeypatch.setattr(photos, "store_photo_bytes", store)
    monkeypatch.setattr(photos, "load_photo", load)
    monkeypatch.setattr(main, "load_photo", load)
    monkeypatch.setattr(photos, "delete_photo_file", delete)
    monkeypatch.setattr(main.listings, "delete_photo_file", delete)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def other_client(client):
    # Cookies séparés mais même boucle d'événements que `client` : la connexion Motor y est attachée
    c = TestClient(app)
    c.portal = client.portal
    yield c

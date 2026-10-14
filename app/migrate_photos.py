"""Envoie dans Atlas (GridFS) les photos restées dans le dossier uploads/ local.

À lancer sur la machine qui a créé les annonces : python -m app.migrate_photos
"""
from gridfs import GridFS
from pymongo import MongoClient

from .config import MONGODB_URL, UPLOAD_DIR
from .photos import CONTENT_TYPES


def main() -> None:
    db = MongoClient(MONGODB_URL).get_database()
    fs = GridFS(db, collection="photos")
    sent = missing = already = 0
    for listing in db.listings.find({}, {"photos": 1}):
        for photo in listing.get("photos", []):
            filename = photo["filename"]
            if fs.exists(filename=filename):
                already += 1
                continue
            path = UPLOAD_DIR / filename
            if not path.exists():
                missing += 1
                print(f"  introuvable ici : {filename} (annonce {listing['_id']})")
                continue
            content_type = CONTENT_TYPES.get(filename.rsplit(".", 1)[-1], "application/octet-stream")
            fs.put(path.read_bytes(), filename=filename, metadata={"content_type": content_type})
            sent += 1
    print(f"{sent} photo(s) envoyée(s), {already} déjà dans Atlas, {missing} introuvable(s) dans {UPLOAD_DIR}")


if __name__ == "__main__":
    main()

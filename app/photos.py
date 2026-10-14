from uuid import uuid4

from motor.motor_asyncio import AsyncIOMotorGridFSBucket
from starlette.datastructures import FormData, UploadFile

from .config import MAX_PHOTO_BYTES
from .database import get_db

CONTENT_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


def _bucket() -> AsyncIOMotorGridFSBucket:
    # Photos stockées dans MongoDB (GridFS) : visibles depuis toutes les machines qui utilisent la même base
    return AsyncIOMotorGridFSBucket(get_db(), bucket_name="photos")


def _detect_extension(head: bytes) -> str | None:
    # On se fie au contenu réel du fichier, pas à son nom ni au Content-Type envoyé
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def uploaded_photos(form: FormData) -> list[UploadFile]:
    # Un champ fichier laissé vide est envoyé avec un nom de fichier vide
    return [f for f in form.getlist("photos") if isinstance(f, UploadFile) and f.filename]


async def save_photo(upload: UploadFile) -> str:
    data = await upload.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise ValueError(f"« {upload.filename} » dépasse {MAX_PHOTO_BYTES // (1024 * 1024)} Mo.")
    ext = _detect_extension(data[:12])
    if ext is None:
        raise ValueError(f"« {upload.filename} » n'est pas une image JPEG, PNG ou WebP.")
    filename = f"{uuid4().hex}.{ext}"
    await store_photo_bytes(filename, data)
    return filename


async def store_photo_bytes(filename: str, data: bytes) -> None:
    content_type = CONTENT_TYPES[filename.rsplit(".", 1)[-1]]
    await _bucket().upload_from_stream(filename, data, metadata={"content_type": content_type})


async def load_photo(filename: str) -> tuple[bytes, str] | None:
    """Contenu et type MIME de la photo, ou None si elle n'existe pas."""
    doc = await get_db()["photos.files"].find_one({"filename": filename})
    if doc is None:
        return None
    stream = await _bucket().open_download_stream(doc["_id"])
    return await stream.read(), (doc.get("metadata") or {}).get("content_type", "application/octet-stream")


async def delete_photo_file(filename: str) -> None:
    bucket = _bucket()
    async for doc in get_db()["photos.files"].find({"filename": filename}, {"_id": 1}):
        await bucket.delete(doc["_id"])

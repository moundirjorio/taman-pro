from fastapi import Depends, HTTPException, Request
from bson import ObjectId

from .alerts import unread_count
from .database import get_db


class LoginRequired(Exception):
    def __init__(self, next_url: str):
        self.next_url = next_url


async def get_current_user(request: Request, db=Depends(get_db)) -> dict | None:
    user = None
    user_id = request.session.get("user_id")
    if user_id is not None:
        # Validate it's a proper ObjectId string (old sessions may have integer IDs)
        if not isinstance(user_id, str) or not ObjectId.is_valid(user_id):
            request.session.pop("user_id", None)
        else:
            user = await db["users"].find_one({"_id": ObjectId(user_id)})
            if user is None:
                request.session.pop("user_id", None)
    request.state.user = user
    request.state.unread_alerts = await unread_count(db, user["_id"]) if user else 0
    return user


async def require_user(request: Request, user: dict | None = Depends(get_current_user)) -> dict:
    if user is None:
        next_url = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        raise LoginRequired(next_url)
    return user


def object_id(value: str) -> ObjectId:
    """Convertit l'identifiant de l'URL ; un identifiant mal formé donne une 404 (et non une erreur 500)."""
    if not ObjectId.is_valid(value):
        raise HTTPException(status_code=404, detail="Cette annonce n'existe pas ou a été supprimée.")
    return ObjectId(value)


async def get_owned_listing(db, listing_id: str, user: dict) -> dict:
    listing = await db["listings"].find_one({"_id": object_id(listing_id)})
    if listing is None:
        raise HTTPException(status_code=404, detail="Annonce introuvable.")
    if listing["owner_id"] != user["_id"]:
        raise HTTPException(status_code=403, detail="Vous ne pouvez modifier que vos propres annonces.")
    return listing

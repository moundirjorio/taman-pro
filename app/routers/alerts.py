from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import alerts
from ..database import get_db
from ..deps import object_id, require_user
from ..security import check_csrf, safe_next_url
from ..templating import flash, render
from .listings import ListingWrapper

router = APIRouter()


@router.post("/annonces/{listing_id}/suivre")
async def toggle_watch(listing_id: str, request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    listing = await db.listings.find_one({"_id": object_id(listing_id)})
    if listing is None:
        raise HTTPException(status_code=404, detail="Cette annonce n'existe pas ou a été supprimée.")
    if listing["owner_id"] == user["_id"]:
        raise HTTPException(status_code=400, detail="Vous ne pouvez pas suivre votre propre annonce.")

    if await alerts.is_watching(db, user["_id"], listing["_id"]):
        await alerts.unwatch(db, user["_id"], listing["_id"])
        flash(request, "Vous ne suivez plus le prix de cette annonce.", "info")
    else:
        await alerts.watch(db, user["_id"], listing)
        flash(request, "Prix suivi : vous serez prévenu(e) s'il change.")
    return RedirectResponse(safe_next_url(form.get("next"), f"/annonces/{listing_id}"), status_code=303)


@router.get("/alertes")
async def alerts_page(request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    notifications = await db.notifications.find({"user_id": user["_id"]}).sort("created_at", -1).to_list(length=100)
    for n in notifications:
        n["id"] = str(n["_id"])
        n["listing_id"] = str(n["listing_id"])
    market = [n for n in notifications if n.get("kind") == "market_price"][:30]
    notifications = [n for n in notifications if n.get("kind") == "price_change"][:50]

    watches = await db.price_watches.find({"user_id": user["_id"]}).sort("created_at", -1).to_list(length=200)
    by_id = {w["listing_id"]: w for w in watches}
    listings = await db.listings.find({"_id": {"$in": list(by_id)}}).to_list(length=200)
    followed = []
    for raw in sorted(listings, key=lambda l: by_id[l["_id"]]["created_at"], reverse=True):
        item = ListingWrapper(raw)
        item.price_at_follow = by_id[raw["_id"]]["price_at_follow"]
        followed.append(item)

    # Afficher la page vaut lecture : les nouvelles notifications restent mises en avant cette fois-ci
    await db.notifications.update_many({"user_id": user["_id"], "read": False}, {"$set": {"read": True}})
    request.state.unread_alerts = 0
    return render(request, "account/alerts.html", notifications=notifications, followed=followed, market=market)


@router.post("/alertes/{notification_id}/garder")
async def keep_price(notification_id: str, request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    """« Garder mon prix » : le vendeur a vu le conseil et ne change rien."""
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    result = await db.notifications.update_one(
        {"_id": object_id(notification_id), "user_id": user["_id"], "kind": "market_price"},
        {"$set": {"resolved": "kept", "read": True}},
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Alerte introuvable.")
    flash(request, "C'est noté : vous gardez votre prix.", "info")
    return RedirectResponse("/alertes", status_code=303)

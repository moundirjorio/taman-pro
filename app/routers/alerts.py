from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from datetime import datetime, timezone

from .. import alerts, saved_searches
from ..database import get_db
from ..deps import object_id, require_user
from ..search import parse_filters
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
    found = [n for n in notifications if n.get("kind") == "search_match"][:30]
    notifications = [n for n in notifications if n.get("kind") == "price_change"][:50]

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    searches = await db.saved_searches.find({"user_id": user["_id"]}).sort("created_at", -1).to_list(length=50)
    for search in searches:
        search["id"] = str(search["_id"])
        search["active"] = search["expires_at"] > now
        search["days_left"] = max((search["expires_at"] - now).days, 0)
        params = {k: str(v) for k, v in search["criteria"].items()}
        params["city"] = (search.get("ref_city") or "") if search["area"] == "city" else ""
        search["url"] = "/annonces/?" + parse_filters(params).query_string() + "#annonces"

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
    return render(request, "account/alerts.html", notifications=notifications, followed=followed, market=market,
                  found=found, searches=searches)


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


@router.get("/alertes/recherche")
async def new_search_alert_page(request: Request, user: dict = Depends(require_user)):
    """« Me prévenir des nouvelles voitures comme celles-ci » : choix de la zone avant d'enregistrer."""
    filters = parse_filters(request.query_params)
    ref_city = filters.city or (user.get("city") if user.get("city") != "Autre" else None)
    default_area = "region" if ref_city and saved_searches.region_of(ref_city) else ("city" if ref_city else "all")
    labels = {area: saved_searches.describe(saved_searches.criteria_from(filters), area, ref_city)
              for area in saved_searches.AREAS}
    return render(request, "account/search_alert.html", filters=filters, ref_city=ref_city,
                  region=saved_searches.region_of(ref_city), default_area=default_area, labels=labels,
                  areas=saved_searches.AREAS)


@router.post("/alertes/recherche")
async def create_search_alert(request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    filters = parse_filters(form)
    back = "/annonces/?" + filters.query_string(page=1) + "#annonces"
    try:
        search, created = await saved_searches.save(db, user, filters, form.get("area", "region"))
    except ValueError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse("/alertes#recherches", status_code=303)
    flash(request, ("🔔 Alerte créée : nous vous prévenons dès qu'une voiture correspondante est publiée."
                    if created else "Cette recherche était déjà enregistrée : elle est prolongée de 30 jours."))
    return RedirectResponse(back, status_code=303)


async def _own_search(db, search_id: str, user: dict) -> dict:
    search = await db.saved_searches.find_one({"_id": object_id(search_id), "user_id": user["_id"]})
    if search is None:
        raise HTTPException(status_code=404, detail="Recherche introuvable.")
    return search


@router.post("/alertes/recherche/{search_id}/supprimer")
async def delete_search_alert(search_id: str, request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    search = await _own_search(db, search_id, user)
    await db.saved_searches.delete_one({"_id": search["_id"]})
    flash(request, "Recherche supprimée : vous ne recevrez plus d'alertes pour elle.", "info")
    return RedirectResponse("/alertes#recherches", status_code=303)


@router.post("/alertes/recherche/{search_id}/renouveler")
async def renew_search_alert(search_id: str, request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    search = await _own_search(db, search_id, user)
    await db.saved_searches.update_one({"_id": search["_id"]},
                                       {"$set": {"expires_at": datetime.now(timezone.utc) + saved_searches.LIFETIME}})
    flash(request, "Recherche prolongée de 30 jours.")
    return RedirectResponse("/alertes#recherches", status_code=303)

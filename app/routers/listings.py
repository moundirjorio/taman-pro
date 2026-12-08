import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from bson import ObjectId

from .. import alerts, billing, saved_searches
from ..agent import instant as instant_emails
from ..config import LISTINGS_PER_PAGE, MAX_PHOTOS
from ..database import get_db
from ..deps import get_current_user, get_owned_listing, object_id, require_user
from ..forms import form_values, validate_listing
from ..models import User
from ..photos import delete_photo_file, save_photo, uploaded_photos
from ..search import parse_filters, search_listings
from ..security import check_csrf
from ..templating import flash, render

router = APIRouter()

# Robots des moteurs de recherche et aperçus de liens (WhatsApp, Facebook…) : ne comptent pas comme des vues
BOT_RE = re.compile(
    r"bot|crawl|spider|slurp|preview|facebookexternalhit|whatsapp|telegram|discord|skype|"
    r"curl|wget|python-requests|httpx|headless",
    re.IGNORECASE,
)

class PhotoWrapper:
    def __init__(self, data):
        self.__dict__.update(data)
        self.id = data.get("position")  # valeur des cases « Supprimer » du formulaire de modification
        self.url = f"/uploads/{data.get('filename', '')}"

class OwnerWrapper:
    def __init__(self, data):
        self.__dict__.update(data)
        # Comptes créés avant l'ajout de created_at : date tirée de l'ObjectId
        self.created_at = data.get("created_at") or data["_id"].generation_time

class ListingWrapper:
    def __init__(self, data, owner: dict | None = None):
        self.__dict__.update(data)
        self.id = str(data.get("_id"))
        self.photos = [PhotoWrapper(p) for p in data.get("photos", [])]
        self.owner = OwnerWrapper(owner) if owner else None

    @property
    def cover(self):
        return self.photos[0] if self.photos else None

    @property
    def featured(self) -> bool:
        """Boost en cours : l'annonce est en tête des résultats, avec le badge « En vedette »."""
        until = getattr(self, "boosted_until", None)
        return bool(until and until > billing.now())

    @property
    def pro_badge(self) -> str | None:
        """Nom du garage si le vendeur a une offre Pro en cours (badge « Garage vérifié »)."""
        until = getattr(self, "pro_until", None)
        return (getattr(self, "pro_name", None) or "Garage") if until and until > billing.now() else None

    @property
    def price_drop_pct(self) -> int | None:
        """Baisse en % par rapport au prix d'avant, ou None si le prix n'a pas baissé."""
        previous = getattr(self, "previous_price_mad", None)
        if not previous or previous <= self.price_mad:
            return None
        return max(round((previous - self.price_mad) * 100 / previous), 1)


def price_drop_update(listing: dict, new_price: int) -> tuple[dict, dict]:
    """Champs à $set / $unset pour suivre une baisse de prix lors d'une modification.

    On garde le prix d'avant la première baisse : 100 000 -> 95 000 -> 90 000 affiche « 100 000, −10 % ».
    Si le prix remonte au niveau d'origine ou au-dessus, la baisse n'est plus affichée.
    """
    current = listing.get("price_mad")
    reference = max(listing.get("previous_price_mad") or 0, current or 0)
    if current and new_price < current:
        return {"previous_price_mad": reference, "price_dropped_at": utcnow()}, {}
    if new_price >= reference:
        return {}, {"previous_price_mad": "", "price_dropped_at": ""}
    return {}, {}

def _listing_values(listing: dict) -> dict[str, str]:
    return {
        "brand": listing.get("brand", ""),
        "model": listing.get("model", ""),
        "year": str(listing.get("year", "")),
        "mileage_km": str(listing.get("mileage_km", "")),
        "fuel": listing.get("fuel", ""),
        "gearbox": listing.get("gearbox", ""),
        "fiscal_power": str(listing.get("fiscal_power") or ""),
        "horsepower": str(listing.get("horsepower") or ""),
        "body_type": listing.get("body_type") or "",
        "color": listing.get("color") or "",
        "condition": listing.get("condition") or "",
        "first_hand": "on" if listing.get("first_hand") else "",
        "price_mad": str(listing.get("price_mad", "")),
        "city": listing.get("city", ""),
        "title": listing.get("title", ""),
        "description": listing.get("description", ""),
        "id": str(listing.get("_id")),
    }

def _form_page(request: Request, listing: dict | None, values: dict, errors: dict, status_code: int = 200):
    return render(request, "listings/form.html", status_code=status_code,
                  listing=ListingWrapper(listing) if listing else None, values=values, errors=errors)

async def _store_photos(listing_id: ObjectId, uploads, start: int = 0) -> list[str]:
    # Tous les fichiers sont validés avant d'écrire en base : une photo refusée n'en laisse aucune à moitié enregistrée.
    # Les positions suivent les photos existantes pour ne pas entrer en collision avec elles.
    saved: list[str] = []
    try:
        for upload in uploads:
            saved.append(await save_photo(upload))
    except ValueError:
        for filename in saved:
            await delete_photo_file(filename)
        raise
    if saved:
        photos = [{"filename": f, "position": start + i} for i, f in enumerate(saved)]
        await get_db().listings.update_one({"_id": listing_id}, {"$push": {"photos": {"$each": photos}}})
    return saved

@router.get("/")
async def home(request: Request, db = Depends(get_db), _: User | None = Depends(get_current_user)):
    filters = parse_filters(request.query_params)
    listings_raw, total = await search_listings(db, filters)
    listings = [ListingWrapper(l) for l in listings_raw]
    pages = max((total + LISTINGS_PER_PAGE - 1) // LISTINGS_PER_PAGE, 1)
    return render(request, "listings/index.html", listings=listings, total=total,
                  filters=filters, pages=pages)

async def _quota_error(request: Request, db, user: dict):
    """Redirection vers « Mon offre » si la limite d'annonces en ligne est atteinte, sinon None."""
    try:
        await billing.check_quota(db, user)
    except billing.BillingError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse("/compte/offre", status_code=303)
    return None

@router.get("/nouvelle")
async def new_listing_page(request: Request, db = Depends(get_db), user: User = Depends(require_user)):
    if (blocked := await _quota_error(request, db, user)):
        return blocked
    return _form_page(request, None, {"city": user["city"]}, {})

@router.post("/nouvelle")
async def create_listing(request: Request, db = Depends(get_db), user: User = Depends(require_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    if (blocked := await _quota_error(request, db, user)):
        return blocked
    data, errors = validate_listing(form)
    uploads = uploaded_photos(form)
    if len(uploads) > MAX_PHOTOS:
        errors["photos"] = f"{MAX_PHOTOS} photos maximum."
    if errors:
        return _form_page(request, None, form_values(form), errors, 422)

    listing_doc = {
        **data,
        "owner_id": ObjectId(user["_id"]),
        "status": "active",
        "views": 0,
        "photos": [],
        "created_at": utcnow(),
        "updated_at": utcnow(),
    }
    owner_plan = billing.plan_of(user)
    if owner_plan.pro:  # badge « Garage vérifié » sur la nouvelle annonce
        listing_doc.update(pro_until=user["plan_until"], pro_name=user.get("business_name") or user["full_name"])

    result = await db.listings.insert_one(listing_doc)
    listing_id = result.inserted_id

    try:
        await _store_photos(listing_id, uploads)
    except ValueError as exc:
        await db.listings.delete_one({"_id": listing_id})
        return _form_page(request, None, form_values(form), {"photos": str(exc)}, 422)

    await saved_searches.notify_matches(db, {**listing_doc, "_id": listing_id})
    instant_emails.trigger()
    flash(request, "Votre annonce est en ligne !")
    return RedirectResponse(f"/annonces/{str(listing_id)}", status_code=303)

@router.get("/{listing_id}")
async def listing_detail(listing_id: str, request: Request, db = Depends(get_db),
                         user: User | None = Depends(get_current_user)):
    listing = await db.listings.find_one({"_id": object_id(listing_id)})
    if listing is None:
        raise HTTPException(status_code=404, detail="Cette annonce n'existe pas ou a été supprimée.")

    is_owner = user is not None and user["_id"] == listing["owner_id"]
    viewed = request.session.get("viewed", [])
    is_bot = BOT_RE.search(request.headers.get("user-agent", "")) is not None
    if not is_owner and not is_bot and listing_id not in viewed:
        await db.listings.update_one({"_id": ObjectId(listing_id)}, {"$inc": {"views": 1}})
        await billing.record_view(db, listing["_id"])  # vues par jour, pour les statistiques Pro
        request.session["viewed"] = (viewed + [listing_id])[-100:]

    similar_cursor = db.listings.find({
        "status": "active",
        "brand": listing["brand"],
        "_id": {"$ne": ObjectId(listing_id)}
    }).sort("created_at", -1).limit(4)
    similar_raw = await similar_cursor.to_list(length=4)

    owner = await db.users.find_one({"_id": listing["owner_id"]})
    listing_obj = ListingWrapper(listing, owner)
    similar = [ListingWrapper(s) for s in similar_raw]
    watching = user is not None and not is_owner and await alerts.is_watching(db, user["_id"], listing["_id"])

    boost_pending = is_owner and await db.orders.find_one(
        {"listing_id": listing["_id"], "kind": "boost", "status": "pending"}) is not None
    return render(request, "listings/detail.html", listing=listing_obj, is_owner=is_owner, similar=similar,
                  watching=watching, boost_pending=boost_pending)

@router.get("/{listing_id}/modifier")
async def edit_listing_page(listing_id: str, request: Request, db = Depends(get_db),
                           user: User = Depends(require_user)):
    listing = await get_owned_listing(db, listing_id, user)
    values = _listing_values(listing)
    # Bouton « Ajuster à … » d'un conseil de prix : le prix suggéré est pré-rempli, rien n'est enregistré
    suggested = request.query_params.get("prix", "")
    if suggested.isdigit() and 5_000 <= int(suggested) <= 10_000_000:
        values["price_mad"] = suggested
    else:
        suggested = None
    return render(request, "listings/form.html", listing=ListingWrapper(listing), values=values, errors={},
                  suggested_price=int(suggested) if suggested else None)

@router.post("/{listing_id}/modifier")
async def update_listing(listing_id: str, request: Request, db = Depends(get_db),
                         user: User = Depends(require_user)):
    listing = await get_owned_listing(db, listing_id, user)

    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    data, errors = validate_listing(form)

    to_delete_ids = {int(v) for v in form.getlist("delete_photos") if isinstance(v, str) and v.isdigit()}
    uploads = uploaded_photos(form)

    current_photos = listing.get("photos", [])
    remaining_photos = [p for p in current_photos if p.get("position") not in to_delete_ids]

    if len(remaining_photos) + len(uploads) > MAX_PHOTOS:
        errors["photos"] = f"{MAX_PHOTOS} photos maximum au total."
    if errors:
        return _form_page(request, listing, form_values(form), errors, 422)

    try:
        await _store_photos(ObjectId(listing_id), uploads, start=len(current_photos))
    except ValueError as exc:
        return _form_page(request, listing, form_values(form), {"photos": str(exc)}, 422)

    drop_set, drop_unset = price_drop_update(listing, data["price_mad"])
    update_data = {**data, **drop_set, "updated_at": utcnow()}
    latest_listing = await db.listings.find_one({"_id": ObjectId(listing_id)})
    final_photos = [p for p in latest_listing.get("photos", []) if p.get("position") not in to_delete_ids]
    for i, p in enumerate(final_photos):
        p["position"] = i

    changes = {"$set": {**update_data, "photos": final_photos}}
    if drop_unset:
        changes["$unset"] = drop_unset
    await db.listings.update_one({"_id": ObjectId(listing_id)}, changes)
    await alerts.notify_price_change(db, {**listing, **data}, listing["price_mad"], data["price_mad"])
    # Une baisse de prix ou une correction peut faire entrer l'annonce dans une recherche enregistrée
    await saved_searches.notify_matches(db, {**listing, **data})
    instant_emails.trigger()

    for p in current_photos:
        if p.get("position") in to_delete_ids:
            await delete_photo_file(p["filename"])

    flash(request, "Annonce mise à jour.")
    return RedirectResponse(f"/annonces/{str(listing_id)}", status_code=303)

@router.post("/{listing_id}/statut")
async def change_status(listing_id: str, request: Request, db = Depends(get_db),
                        user: User = Depends(require_user)):
    listing = await get_owned_listing(db, listing_id, user)

    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    status = form.get("status")
    if status not in ("active", "sold"):
        raise HTTPException(status_code=400, detail="Statut invalide.")
    if status == "active" and listing.get("status") != "active":
        if (blocked := await _quota_error(request, db, user)):
            return blocked

    await db.listings.update_one({"_id": ObjectId(listing_id)}, {"$set": {"status": status}})
    if status == "active":
        await saved_searches.notify_matches(db, {**listing, "status": status})
        instant_emails.trigger()
    flash(request, "Annonce marquée comme vendue." if status == "sold" else "Annonce remise en ligne.")
    back = "/mes-annonces" if form.get("back") == "list" else f"/annonces/{listing_id}"
    return RedirectResponse(back, status_code=303)

@router.post("/{listing_id}/supprimer")
async def delete_listing(listing_id: str, request: Request, db = Depends(get_db),
                         user: User = Depends(require_user)):
    listing = await get_owned_listing(db, listing_id, user)

    form = await request.form()
    check_csrf(request, form.get("csrf_token"))

    filenames = [p["filename"] for p in listing.get("photos", [])]
    await db.listings.delete_one({"_id": ObjectId(listing_id)})

    for filename in filenames:
        await delete_photo_file(filename)

    flash(request, "Annonce supprimée.")
    return RedirectResponse("/mes-annonces", status_code=303)

def utcnow():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)

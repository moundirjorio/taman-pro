import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from bson import ObjectId

from .. import billing
from ..database import get_db
from ..deps import require_user
from ..forms import form_values, validate_password, validate_profile
from ..models import User
from ..security import check_csrf, hash_password, verify_password
from ..templating import flash, render
from .listings import ListingWrapper

router = APIRouter()

@router.get("/mes-annonces")
async def my_listings(request: Request, db = Depends(get_db), user: User = Depends(require_user)):
    # MongoDB query: find listings where owner_id matches current user
    listings_cursor = db.listings.find({"owner_id": ObjectId(user["_id"])}).sort("created_at", -1)
    listings = [ListingWrapper(l) for l in await listings_cursor.to_list(length=100)]

    stats = {
        "active": sum(1 for l in listings if l.status == "active"),
        "sold": sum(1 for l in listings if l.status == "sold"),
        "views": sum(getattr(l, "views", 0) for l in listings),
    }
    pending_boosts = set(await db.orders.distinct("listing_id", {"user_id": user["_id"], "kind": "boost",
                                                                 "status": "pending"}))
    return render(request, "account/my_listings.html", listings=listings, stats=stats, plan=billing.plan_of(user),
                  pending_boosts={str(i) for i in pending_boosts})

def _account_page(request: Request, user: User, status_code: int = 200, **ctx):
    ctx.setdefault("values", {"full_name": user["full_name"], "phone": user["phone"], "city": user["city"]})
    ctx.setdefault("errors", {})
    ctx.setdefault("pw_errors", {})
    return render(request, "account/account.html", status_code=status_code, plan=billing.plan_of(user), **ctx)

@router.get("/compte")
def account_page(request: Request, user: User = Depends(require_user)):
    return _account_page(request, user)

@router.post("/compte")
async def update_account(request: Request, db = Depends(get_db), user: User = Depends(require_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    data, errors = validate_profile(form)
    if errors:
        return _account_page(request, user, 422, values=form_values(form), errors=errors)

    await db.users.update_one(
        {"_id": ObjectId(user["_id"])},
        {"$set": {
            "full_name": data["full_name"],
            "phone": data["phone"],
            "city": data["city"]
        }}
    )
    flash(request, "Profil mis à jour.")
    return RedirectResponse("/compte", status_code=303)

@router.post("/compte/mot-de-passe")
async def change_password(request: Request, db = Depends(get_db), user: User = Depends(require_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    errors: dict[str, str] = {}
    if not verify_password(form.get("current_password") or "", user["password_hash"]):
        errors["current_password"] = "Mot de passe actuel incorrect."
    else:
        validate_password(form.get("new_password") or "", form.get("password_confirm") or "", errors, field="new_password")
    if errors:
        return _account_page(request, user, 422, pw_errors=errors)

    await db.users.update_one(
        {"_id": ObjectId(user["_id"])},
        {"$set": {"password_hash": hash_password(form.get("new_password"))}}
    )
    flash(request, "Mot de passe modifié.")
    return RedirectResponse("/compte", status_code=303)

@router.post("/compte/alertes-email")
async def email_alerts_preference(request: Request, db = Depends(get_db), user: User = Depends(require_user)):
    """Consentement aux alertes par e-mail : seules les alertes créées après l'activation sont envoyées."""
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    enabled = form.get("email_alerts") == "on"
    changes = {"email_alerts": enabled}
    if enabled and not user.get("email_alerts"):
        changes["email_opt_in_at"] = datetime.now(timezone.utc)
        if not user.get("unsubscribe_token"):
            changes["unsubscribe_token"] = secrets.token_urlsafe(24)
    await db.users.update_one({"_id": user["_id"]}, {"$set": changes})
    if enabled == bool(user.get("email_alerts")):
        pass  # rien n'a changé (ex. formulaire renvoyé deux fois) : pas de message trompeur
    elif enabled:
        flash(request, "🔔 Alertes par e-mail activées : vous recevrez vos prochaines alertes à " + user["email"] + ".")
    else:
        flash(request, "Vous ne recevrez plus d'alertes par e-mail.", "info")
    return RedirectResponse("/compte#alertes-email", status_code=303)


@router.get("/alertes/desabonner/{token}")
async def unsubscribe(token: str, request: Request, db = Depends(get_db)):
    """Lien de chaque e-mail : désinscription en un clic, sans connexion."""
    if len(token) >= 16:
        await db.users.update_one({"unsubscribe_token": token}, {"$set": {"email_alerts": False}})
    flash(request, "C'est fait : vous ne recevrez plus d'alertes par e-mail. Vous pouvez les réactiver dans « Mon compte ».", "info")
    return RedirectResponse("/", status_code=303)

"""Pages des offres payantes : offres, demande d'abonnement, « Mon offre », Boost, statistiques Pro et admin."""
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from .. import billing
from ..billing import PAYMENT_METHODS, PLANS, BillingError
from ..database import get_db
from ..deps import get_current_user, get_owned_listing, require_user
from ..security import check_csrf
from ..templating import flash, render

router = APIRouter()


def _oid(value: str) -> ObjectId:
    if not ObjectId.is_valid(value):
        raise HTTPException(status_code=404, detail="Page introuvable.")
    return ObjectId(value)


# ---------- Offres et abonnement ----------

@router.get("/offres")
async def offers(request: Request, user: dict | None = Depends(get_current_user)):
    return render(request, "billing/offers.html", plans=PLANS, current=billing.plan_of(user),
                  trial=bool(user) and billing.trial_available(user),
                  boost_price=billing.BOOST_PRICE, boost_days=billing.BOOST_DAYS)


def _plan_form(request: Request, user: dict, plan_key: str, values: dict, error: str | None = None,
               status_code: int = 200):
    return render(request, "billing/request.html", status_code=status_code, plan=PLANS[plan_key], values=values,
                  error=error, methods=PAYMENT_METHODS, payment_info=billing.payment_info(),
                  trial=plan_key == "essentiel" and billing.trial_available(user))


@router.get("/offres/{plan_key}")
async def plan_form(plan_key: str, request: Request, user: dict = Depends(require_user)):
    if plan_key not in billing.PAID_PLANS:
        raise HTTPException(status_code=404, detail="Cette offre n'existe pas.")
    trial = request.query_params.get("essai") == "1"
    return _plan_form(request, user, plan_key, {"business_name": user.get("business_name", ""), "method": "",
                                                "trial": trial})


@router.post("/offres/{plan_key}")
async def plan_request(plan_key: str, request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    if plan_key not in billing.PAID_PLANS:
        raise HTTPException(status_code=404, detail="Cette offre n'existe pas.")
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    values = {"business_name": form.get("business_name", ""), "method": form.get("method", ""),
              "trial": form.get("trial") == "on"}
    try:
        order = await billing.request_plan(db, user, plan_key, method=values["method"],
                                           business_name=values["business_name"], trial=values["trial"])
    except BillingError as exc:
        return _plan_form(request, user, plan_key, values, str(exc), 422)
    plan = PLANS[plan_key]
    flash(request, f"Demande d'essai gratuit de {plan.name} envoyée : notre équipe l'active rapidement."
          if order["trial"] else
          f"Demande {plan.name} envoyée. Votre offre s'active dès réception du paiement de {plan.price} MAD.")
    return RedirectResponse("/compte/offre", status_code=303)


@router.get("/compte/offre")
async def my_plan(request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    plan = billing.plan_of(user)
    orders = await db.orders.find({"user_id": user["_id"]}).sort("created_at", -1).to_list(length=30)
    boosted = await db.listings.find({"owner_id": user["_id"], "status": "active",
                                      "boosted_until": {"$gt": billing.now()}}).to_list(length=50)
    return render(request, "billing/my_plan.html", plan=plan, plans=PLANS, used=await billing.active_count(db, user["_id"]),
                  until=user.get("plan_until") if plan.pro else None, orders=orders, boosted=boosted,
                  methods=PAYMENT_METHODS, payment_info=billing.payment_info(),
                  trial=billing.trial_available(user), now=billing.now())


@router.post("/compte/offre/{order_id}/annuler")
async def cancel_order(order_id: str, request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    if await billing.cancel_own(db, user, _oid(order_id)):
        flash(request, "Demande annulée.")
    return RedirectResponse("/compte/offre", status_code=303)


# ---------- Boost ----------

def _boost_page(request: Request, listing: dict, user: dict, error: str | None = None, method: str = "",
                status_code: int = 200):
    from .listings import ListingWrapper
    plan = billing.plan_of(user)
    return render(request, "billing/boost.html", status_code=status_code, listing=ListingWrapper(listing),
                  plan=plan, error=error, method=method, methods=PAYMENT_METHODS, payment_info=billing.payment_info(),
                  price=billing.BOOST_PRICE, days=billing.BOOST_DAYS, now=billing.now())


@router.get("/annonces/{listing_id}/booster")
async def boost_form(listing_id: str, request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    listing = await get_owned_listing(db, listing_id, user)
    return _boost_page(request, listing, user)


@router.post("/annonces/{listing_id}/booster")
async def boost(listing_id: str, request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    listing = await get_owned_listing(db, listing_id, user)
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    method = form.get("method", "")
    try:
        order = await billing.request_boost(db, user, listing, method=method)
    except BillingError as exc:
        return _boost_page(request, listing, user, str(exc), method, 422)
    if order is None:
        flash(request, f"🚀 Annonce mise en avant pour {billing.BOOST_DAYS} jours (inclus dans Pro Plus).")
        return RedirectResponse(f"/annonces/{listing_id}", status_code=303)
    flash(request, f"Demande de Boost envoyée : l'annonce passe en tête de liste dès réception des "
                   f"{billing.BOOST_PRICE} MAD.")
    return RedirectResponse("/compte/offre", status_code=303)


# ---------- Statistiques Pro ----------

def _stock_report(listings: list[dict]) -> list[dict] | None:
    """Prix de chaque annonce face à l'estimation du modèle (Pro Plus). None si le modèle est indisponible."""
    from ..pricing.estimator import EstimatorUnavailable, estimate
    rows = []
    for listing in listings:
        try:
            guess = estimate(listing)
        except EstimatorUnavailable:
            return None
        except Exception:  # marque inconnue, données incomplètes
            guess = None
        verdict = None
        if guess:
            if listing["price_mad"] > guess.high_mad:
                verdict = ("high", "Au-dessus du marché")
            elif listing["price_mad"] < guess.low_mad:
                verdict = ("low", "Sous le marché")
            else:
                verdict = ("fair", "Dans le marché")
        rows.append({"listing": listing, "estimate": guess, "verdict": verdict,
                     "gap": round((listing["price_mad"] - guess.price_mad) * 100 / guess.price_mad) if guess else None})
    return rows


@router.get("/pro/statistiques")
async def pro_stats(request: Request, db=Depends(get_db), user: dict = Depends(require_user)):
    plan = billing.plan_of(user)
    if not plan.pro:
        flash(request, "Les statistiques de vues sont réservées aux comptes Pro.", "info")
        return RedirectResponse("/offres", status_code=303)
    listings = await db.listings.find({"owner_id": user["_id"]}).sort("created_at", -1).to_list(length=500)
    ids = [l["_id"] for l in listings]
    week, month = await billing.views_by_listing(db, ids, 7), await billing.views_by_listing(db, ids, 30)
    daily = await billing.daily_views(db, ids, 14)
    active = [l for l in listings if l["status"] == "active"]
    report = await run_in_threadpool(_stock_report, active) if plan.stock_report else None
    return render(request, "billing/stats.html", plan=plan, listings=listings, week=week, month=month,
                  daily=daily, peak=max([n for _, n in daily] + [1]), report=report,
                  totals={"views": sum(l.get("views", 0) for l in listings), "week": sum(week.values()),
                          "month": sum(month.values()), "active": len(active)},
                  now=billing.now())


# ---------- Admin ----------

async def require_admin(user: dict = Depends(require_user)) -> dict:
    if not billing.is_admin(user):
        raise HTTPException(status_code=404, detail="Page introuvable.")
    return user


async def _with_users(db, orders: list[dict]) -> list[dict]:
    users = {u["_id"]: u async for u in db.users.find({"_id": {"$in": list({o["user_id"] for o in orders})}})}
    return [{**o, "user": users.get(o["user_id"], {})} for o in orders]


@router.get("/admin")
async def admin_dashboard(request: Request, db=Depends(get_db), admin: dict = Depends(require_admin)):
    pending = await db.orders.find({"status": "pending"}).sort("created_at", 1).to_list(length=200)
    closed = await db.orders.find({"status": {"$ne": "pending"}}).sort("closed_at", -1).to_list(length=15)
    subscribers = await db.users.find({"plan": {"$in": list(billing.PAID_PLANS)}}).sort("plan_until", -1)\
        .to_list(length=200)
    return render(request, "billing/admin.html", kpis=await billing.kpis(db), goals=billing.GOALS,
                  pending=await _with_users(db, pending), closed=await _with_users(db, closed),
                  subscribers=subscribers, plans=PLANS, methods=PAYMENT_METHODS, now=billing.now())


@router.post("/admin/demandes/{order_id}/{action}")
async def admin_order(order_id: str, action: str, request: Request, db=Depends(get_db),
                      admin: dict = Depends(require_admin)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    try:
        if action == "valider":
            order = await billing.activate(db, _oid(order_id), admin, form.get("reference", ""))
            flash(request, f"Demande validée : active jusqu'au {order['active_until']:%d/%m/%Y}.")
        elif action == "refuser":
            await billing.refuse(db, _oid(order_id), admin)
            flash(request, "Demande refusée.")
        else:
            raise HTTPException(status_code=404, detail="Page introuvable.")
    except BillingError as exc:
        flash(request, str(exc), "error")
    return RedirectResponse("/admin", status_code=303)


@router.post("/admin/abonnes/{user_id}/{action}")
async def admin_subscriber(user_id: str, action: str, request: Request, db=Depends(get_db),
                           admin: dict = Depends(require_admin)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    member = await db.users.find_one({"_id": _oid(user_id)})
    if member is None or member.get("plan") not in billing.PAID_PLANS:
        raise HTTPException(status_code=404, detail="Abonné introuvable.")
    if action == "prolonger":
        until = await billing.extend_plan(db, member["_id"], member["plan"], billing.PERIOD_DAYS, paid=None)
        flash(request, f"Offre de {member.get('business_name') or member['full_name']} prolongée jusqu'au {until:%d/%m/%Y}.")
    elif action == "arreter":
        await billing.stop_plan(db, member["_id"])
        flash(request, f"Offre de {member.get('business_name') or member['full_name']} arrêtée.")
    else:
        raise HTTPException(status_code=404, detail="Page introuvable.")
    return RedirectResponse("/admin", status_code=303)

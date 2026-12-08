"""Offres payantes du plan Go-to-Market (section 7) : abonnements Pro et Boost « En tête de liste ».

Pas de paiement en ligne (Stripe n'accepte pas le Maroc, CMI demande une société) : le client choisit son offre
sur le site, règle par virement, CashPlus/Wafacash ou en espèces, puis un admin valide la demande dans /admin et
l'offre s'active. Un paiement en ligne n'aura qu'à appeler activate() une fois le paiement confirmé.

Gratuit pour les particuliers (3 annonces en ligne) ; les professionnels paient pour l'audience :
  Pro Essentiel  990 MAD/mois  : 15 annonces, badge « Garage vérifié », statistiques de vues
  Pro Plus     1 990 MAD/mois  : annonces illimitées, 5 annonces mises en avant en continu, rapport de prix du stock
  Boost            49 MAD      : l'annonce passe en tête des résultats pendant 7 jours
Un garage peut demander un mois d'essai gratuit de Pro Essentiel, une seule fois (validé par un admin).
"""
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from bson import ObjectId

PERIOD_DAYS = 30
TRIAL_DAYS = 30
BOOST_DAYS = 7
BOOST_PRICE = 49


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    price: int  # MAD par mois
    max_active: int | None  # annonces en ligne en même temps ; None : illimité
    pro: bool  # badge « Garage vérifié » et statistiques de vues
    stock_report: bool  # rapport de prix de tout le stock (modèle d'IA)
    included_boosts: int  # annonces mises en avant en même temps, sans payer de Boost
    audience: str
    features: tuple[str, ...]


PLANS = {
    "free": Plan("free", "Particulier", 0, 3, False, False, 0, "Particuliers", (
        "3 annonces en ligne", "Estimation IA gratuite", "Alertes de prix et de recherche par e-mail",
        "Boost à 49 MAD pour vendre plus vite")),
    "essentiel": Plan("essentiel", "Pro Essentiel", 990, 15, True, False, 0, "Garages, petits revendeurs", (
        "15 annonces en ligne", "Badge « Garage vérifié » et nom du garage", "Statistiques de vues par annonce",
        "1 mois d'essai gratuit")),
    "plus": Plan("plus", "Pro Plus", 1990, None, True, True, 5, "Revendeurs établis", (
        "Annonces illimitées", "5 annonces mises en avant en continu", "Rapport de prix de tout le stock",
        "Badge « Garage vérifié » et statistiques")),
}
PAID_PLANS = ("essentiel", "plus")

PAYMENT_METHODS = {
    "virement": "Virement bancaire",
    "cash": "CashPlus / Wafacash",
    "especes": "Espèces, lors d'un rendez-vous",
}
# Coordonnées de paiement affichées au client (RIB, numéro CashPlus…) : variable d'environnement TAMAN_PAYMENT_INFO
DEFAULT_PAYMENT_INFO = "Notre équipe vous appelle sous 24 h pour convenir du règlement."

# Objectifs de fin du mois 3 du plan de lancement (section 9)
GOALS = {"estimates": 1000, "listings": 300, "pros": 5, "users": 200}


class BillingError(ValueError):
    """Demande refusée, avec un message pour l'utilisateur."""


def now() -> datetime:
    # Heure UTC sans fuseau, comme MongoDB renvoie les dates
    return datetime.now(timezone.utc).replace(tzinfo=None)


def payment_info() -> str:
    return os.getenv("TAMAN_PAYMENT_INFO") or DEFAULT_PAYMENT_INFO


def plan_of(user: dict | None, at: datetime | None = None) -> Plan:
    """Offre en cours : une offre payante expirée redevient gratuite d'elle-même."""
    if not user:
        return PLANS["free"]
    key, until = user.get("plan"), user.get("plan_until")
    if key in PAID_PLANS and until and until > (at or now()):
        return PLANS[key]
    return PLANS["free"]


def is_admin(user: dict | None) -> bool:
    return bool(user and user.get("is_admin") is True)


def trial_available(user: dict) -> bool:
    return not user.get("trial_used") and plan_of(user).key == "free"


async def ensure_indexes(db) -> None:
    await db.orders.create_index([("status", 1), ("created_at", -1)])
    await db.orders.create_index([("user_id", 1), ("created_at", -1)])
    await db.listings.create_index("boosted_until", sparse=True)
    await db.listing_views.create_index([("listing_id", 1), ("day", 1)], unique=True)
    await db.events.create_index([("kind", 1), ("at", -1)])


# ---------- Quota d'annonces ----------

async def active_count(db, user_id) -> int:
    return await db.listings.count_documents({"owner_id": user_id, "status": "active"})


async def check_quota(db, user: dict) -> None:
    """Lève BillingError si l'utilisateur ne peut pas mettre une annonce de plus en ligne."""
    plan = plan_of(user)
    if plan.max_active is None:
        return
    if await active_count(db, user["_id"]) >= plan.max_active:
        if plan.pro:
            raise BillingError(f"Votre offre {plan.name} permet {plan.max_active} annonces en ligne. "
                               "Passez à Pro Plus pour des annonces illimitées, ou marquez une voiture vendue.")
        raise BillingError(f"Un compte particulier peut avoir {plan.max_active} annonces en ligne. "
                           "Marquez une voiture vendue, ou passez à un compte Pro pour en publier davantage.")


# ---------- Demandes (commandes) ----------

async def request_plan(db, user: dict, plan_key: str, *, method: str, business_name: str, trial: bool = False) -> dict:
    if plan_key not in PAID_PLANS:
        raise BillingError("Offre inconnue.")
    business_name = " ".join(business_name.split())[:80]
    if len(business_name) < 2:
        raise BillingError("Indiquez le nom de votre garage ou de votre société.")
    if trial:
        if plan_key != "essentiel" or not trial_available(user):
            raise BillingError("L'essai gratuit d'un mois est réservé à un premier abonnement Pro Essentiel.")
    elif method not in PAYMENT_METHODS:
        raise BillingError("Choisissez un moyen de paiement.")

    pending = await db.orders.find_one({"user_id": user["_id"], "kind": "plan", "status": "pending"})
    if pending:
        raise BillingError("Vous avez déjà une demande d'abonnement en attente : notre équipe la traite.")

    plan = PLANS[plan_key]
    order = {
        "user_id": user["_id"], "kind": "plan", "plan": plan_key, "trial": trial,
        "amount_mad": 0 if trial else plan.price, "days": TRIAL_DAYS if trial else PERIOD_DAYS,
        "method": None if trial else method, "business_name": business_name,
        "status": "pending", "created_at": now(),
    }
    order["_id"] = (await db.orders.insert_one(order)).inserted_id
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"business_name": business_name}})
    return order


async def request_boost(db, user: dict, listing: dict, *, method: str) -> dict | None:
    """Boost d'une annonce. Pro Plus : activé tout de suite dans la limite des mises en avant incluses (renvoie
    None) ; sinon une demande à 49 MAD, activée par un admin après paiement."""
    if listing["owner_id"] != user["_id"]:
        raise BillingError("Vous ne pouvez booster que vos propres annonces.")
    if listing.get("status") != "active":
        raise BillingError("Seule une annonce en ligne peut être boostée.")

    plan = plan_of(user)
    if plan.included_boosts:
        boosted = await db.listings.count_documents({"owner_id": user["_id"], "status": "active",
                                                     "boosted_until": {"$gt": now()}})
        already = (listing.get("boosted_until") or datetime.min) > now()
        if already or boosted < plan.included_boosts:
            await _extend_boost(db, listing["_id"], BOOST_DAYS)
            return None

    if method not in PAYMENT_METHODS:
        raise BillingError("Choisissez un moyen de paiement.")
    pending = await db.orders.find_one({"listing_id": listing["_id"], "kind": "boost", "status": "pending"})
    if pending:
        raise BillingError("Un Boost est déjà en attente de paiement pour cette annonce.")
    order = {
        "user_id": user["_id"], "kind": "boost", "listing_id": listing["_id"], "listing_title": listing.get("title"),
        "amount_mad": BOOST_PRICE, "days": BOOST_DAYS, "method": method, "status": "pending", "created_at": now(),
    }
    order["_id"] = (await db.orders.insert_one(order)).inserted_id
    return order


async def cancel_own(db, user: dict, order_id: ObjectId) -> bool:
    result = await db.orders.update_one({"_id": order_id, "user_id": user["_id"], "status": "pending"},
                                        {"$set": {"status": "cancelled", "closed_at": now(), "closed_by": "client"}})
    return result.modified_count == 1


# ---------- Activation (admin, ou paiement en ligne plus tard) ----------

async def _extend_boost(db, listing_id, days: int) -> datetime:
    listing = await db.listings.find_one({"_id": listing_id}, {"boosted_until": 1})
    start = max(now(), (listing or {}).get("boosted_until") or now())
    until = start + timedelta(days=days)
    await db.listings.update_one({"_id": listing_id}, {"$set": {"boosted_until": until}})
    return until


async def sync_listings(db, user: dict) -> None:
    """Recopie l'offre Pro sur les annonces, pour afficher le badge garage sans relire le vendeur à chaque carte."""
    if plan_of(user).pro:
        await db.listings.update_many({"owner_id": user["_id"]}, {"$set": {
            "pro_until": user["plan_until"], "pro_name": user.get("business_name") or user.get("full_name")}})
    else:
        await db.listings.update_many({"owner_id": user["_id"]}, {"$unset": {"pro_until": "", "pro_name": ""}})


async def extend_plan(db, user_id, plan_key: str, days: int, *, paid: bool | None, trial: bool = False) -> datetime:
    """paid : True pour une période payée, False pour un essai, None pour un geste de l'admin (inchangé)."""
    user = await db.users.find_one({"_id": user_id})
    current = plan_of(user)
    # Même offre : la période s'ajoute à la fin ; changement d'offre : la nouvelle commence aujourd'hui
    start = user["plan_until"] if current.key == plan_key else now()
    until = start + timedelta(days=days)
    changes = {"plan": plan_key, "plan_until": until}
    if paid is not None:
        changes["plan_paid"] = paid
    if trial:
        changes["trial_used"] = True
    await db.users.update_one({"_id": user_id}, {"$set": changes})
    await sync_listings(db, {**user, **changes})
    return until


async def activate(db, order_id: ObjectId, admin: dict, reference: str = "") -> dict:
    order = await db.orders.find_one({"_id": order_id})
    if order is None or order["status"] != "pending":
        raise BillingError("Cette demande n'est plus en attente.")
    if order["kind"] == "plan":
        trial = order.get("trial", False)
        until = await extend_plan(db, order["user_id"], order["plan"], order["days"], paid=not trial, trial=trial)
    else:
        listing = await db.listings.find_one({"_id": order["listing_id"]})
        if listing is None:
            raise BillingError("L'annonce de ce Boost a été supprimée : refusez la demande.")
        until = await _extend_boost(db, order["listing_id"], order["days"])
    changes = {"status": "paid", "closed_at": now(), "closed_by": admin["_id"], "active_until": until,
               "reference": reference.strip()[:80]}
    await db.orders.update_one({"_id": order_id}, {"$set": changes})
    return {**order, **changes}


async def refuse(db, order_id: ObjectId, admin: dict) -> bool:
    result = await db.orders.update_one({"_id": order_id, "status": "pending"},
                                        {"$set": {"status": "refused", "closed_at": now(), "closed_by": admin["_id"]}})
    return result.modified_count == 1


async def stop_plan(db, user_id) -> None:
    user = await db.users.find_one({"_id": user_id})
    await db.users.update_one({"_id": user_id}, {"$set": {"plan_until": now()}})
    await sync_listings(db, {**user, "plan_until": now()})


async def expire_boosts(db) -> None:
    """Les Boosts terminés quittent la tête de liste (appelé avant chaque recherche, au plus une fois par minute)."""
    await db.listings.update_many({"boosted_until": {"$lte": now()}}, {"$unset": {"boosted_until": ""}})


# ---------- Statistiques ----------

def _day(at: datetime) -> str:
    return at.strftime("%Y-%m-%d")


async def record_view(db, listing_id) -> None:
    await db.listing_views.update_one({"listing_id": listing_id, "day": _day(now())}, {"$inc": {"n": 1}},
                                      upsert=True)


async def record_event(db, kind: str) -> None:
    await db.events.insert_one({"kind": kind, "at": now()})


async def views_by_listing(db, listing_ids: list, days: int) -> dict:
    """Vues des `days` derniers jours, par annonce."""
    since = _day(now() - timedelta(days=days - 1))
    totals: dict = {}
    async for row in db.listing_views.find({"listing_id": {"$in": listing_ids}, "day": {"$gte": since}}):
        totals[row["listing_id"]] = totals.get(row["listing_id"], 0) + row["n"]
    return totals


async def daily_views(db, listing_ids: list, days: int = 14) -> list[tuple[str, int]]:
    start = now() - timedelta(days=days - 1)
    per_day = {_day(start + timedelta(days=i)): 0 for i in range(days)}
    async for row in db.listing_views.find({"listing_id": {"$in": listing_ids}, "day": {"$gte": _day(start)}}):
        if row["day"] in per_day:
            per_day[row["day"]] += row["n"]
    return list(per_day.items())


async def kpis(db) -> dict:
    at = now()
    month_start = at.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    week_ago = at - timedelta(days=7)
    subscribed = {"plan": {"$in": list(PAID_PLANS)}, "plan_until": {"$gt": at}}
    revenue = 0
    async for order in db.orders.find({"status": "paid", "closed_at": {"$gte": month_start}}, {"amount_mad": 1}):
        revenue += order.get("amount_mad", 0)
    return {
        "estimates": await db.events.count_documents({"kind": "estimate"}),
        "estimates_week": await db.events.count_documents({"kind": "estimate", "at": {"$gte": week_ago}}),
        "users": await db.users.count_documents({}),
        "users_week": await db.users.count_documents({"created_at": {"$gte": week_ago}}),
        "listings": await db.listings.count_documents({"status": "active"}),
        "listings_week": await db.listings.count_documents({"created_at": {"$gte": week_ago}}),
        "pros": await db.users.count_documents({**subscribed, "plan_paid": True}),
        "trials": await db.users.count_documents({**subscribed, "plan_paid": {"$ne": True}}),
        "revenue_month": revenue,
        "boosts_live": await db.listings.count_documents({"boosted_until": {"$gt": at}}),
        "pending": await db.orders.count_documents({"status": "pending"}),
    }

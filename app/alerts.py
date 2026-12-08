"""Alertes de prix.

- price_change : un acheteur suit une annonce et est prévenu quand le vendeur change son prix.
- market_price : le vendeur est prévenu quand le marché rend son prix trop haut ou trop bas
  (créées par python -m app.market.refresh, voir app/market/).

Collections :
- price_watches : {user_id, listing_id, price_at_follow, created_at}, une seule par (utilisateur, annonce)
- notifications : {user_id, listing_id, listing_title, kind, read, created_at, …}
  price_change : old_price, new_price
  market_price : price, fair_price, low, high, gap, trend, trend_label, segment_label, resolved (None | kept | adjusted)
L'annonce garde aussi son historique dans listings.price_history : [{price, until}].
"""
from datetime import datetime, timezone

from bson import ObjectId


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def ensure_indexes(db) -> None:
    await db.price_watches.create_index([("user_id", 1), ("listing_id", 1)], unique=True)
    await db.price_watches.create_index("listing_id")
    await db.notifications.create_index([("user_id", 1), ("read", 1), ("created_at", -1)])


async def is_watching(db, user_id: ObjectId, listing_id: ObjectId) -> bool:
    return await db.price_watches.find_one({"user_id": user_id, "listing_id": listing_id}) is not None


async def watch(db, user_id: ObjectId, listing: dict) -> None:
    await db.price_watches.update_one(
        {"user_id": user_id, "listing_id": listing["_id"]},
        {"$setOnInsert": {"price_at_follow": listing["price_mad"], "created_at": _now()}},
        upsert=True,
    )


async def unwatch(db, user_id: ObjectId, listing_id: ObjectId) -> None:
    await db.price_watches.delete_one({"user_id": user_id, "listing_id": listing_id})


async def notify_price_change(db, listing: dict, old_price: int, new_price: int) -> int:
    """Enregistre l'ancien prix dans l'historique et prévient chaque personne qui suit l'annonce.

    Les alertes « marché » encore ouvertes pour cette annonce sont considérées comme traitées.
    Renvoie le nombre de notifications créées.
    """
    if old_price == new_price:
        return 0
    now = _now()
    await db.notifications.update_many(
        {"listing_id": listing["_id"], "kind": "market_price", "resolved": None},
        {"$set": {"resolved": "adjusted"}},
    )
    await db.listings.update_one(
        {"_id": listing["_id"]},
        {"$push": {"price_history": {"price": old_price, "until": now}}},
    )
    watchers = await db.price_watches.find(
        {"listing_id": listing["_id"], "user_id": {"$ne": listing["owner_id"]}}
    ).to_list(length=None)
    if not watchers:
        return 0
    await db.notifications.insert_many([
        {
            "user_id": w["user_id"],
            "listing_id": listing["_id"],
            "listing_title": listing.get("title", ""),
            "kind": "price_change",
            "old_price": old_price,
            "new_price": new_price,
            "read": False,
            "created_at": now,
        }
        for w in watchers
    ])
    return len(watchers)


async def notify_market_price(db, listing: dict, check: dict, trend: float | None) -> None:
    """Prévient le vendeur que son prix s'écarte du marché (check : voir market.analysis.check_listing)."""
    await db.notifications.insert_one({
        "user_id": listing["owner_id"],
        "listing_id": listing["_id"],
        "listing_title": listing.get("title", ""),
        "kind": "market_price",
        "price": listing["price_mad"],
        "fair_price": check["fair_price"],
        "low": check["low"],
        "high": check["high"],
        "gap": check["gap"],
        "trend": trend,
        "trend_label": check["trend_label"] if trend is not None else None,
        "segment_label": check["segment_label"],
        "resolved": None,
        "read": False,
        "created_at": _now(),
    })


async def unread_count(db, user_id: ObjectId) -> int:
    return await db.notifications.count_documents({"user_id": user_id, "read": False})

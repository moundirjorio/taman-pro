"""Annonces du marché (scraper) et leur historique de prix daté, dans la collection market_ads.

Un document par annonce collectée : {_id: "avito:58677105", brand, model, year, …, price_mad,
first_seen, last_seen, prices: [{price, seen_at}]}. Chaque import ajoute une entrée à « prices »
quand une annonce déjà connue revient avec un autre prix : c'est ce qui permet de voir le marché bouger.

Les dates sont en UTC sans fuseau (naïves), comme MongoDB les renvoie.
"""
import csv
from datetime import datetime, timezone
from pathlib import Path

from pymongo import InsertOne, UpdateOne

from ..config import BASE_DIR
from ..pricing.features import norm

DEFAULT_CSV = BASE_DIR / "scrap" / "marketplace_listings.csv"
MIN_PRICE, MAX_PRICE = 10_000, 5_000_000  # en dehors : erreur de saisie ou prix symbolique
CONDITIONS = {"neuf": "Neuf", "comme neuve": "Excellent", "excellent": "Excellent", "tres bon": "Très bon",
              "bon": "Bon", "correct": "Correct", "endommage": "Endommagé", "pour pieces": "Pour pièces"}
CAR_FIELDS = ("brand", "model", "year", "mileage_km", "fuel", "gearbox", "fiscal_power", "horsepower",
              "condition", "first_hand", "city")


def _int(value) -> int | None:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return int(digits) if digits else None


def _date(value: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = (parsed - parsed.utcoffset()).replace(tzinfo=None)
    return parsed


def ad_from_row(row: dict) -> dict | None:
    """Une ligne du CSV du scraper -> annonce du marché, ou None si elle est inutilisable."""
    if (row.get("duplicate_of") or "").strip():
        return None  # même voiture déjà collectée sur un autre site
    price = _int(row.get("price_mad"))
    brand, model = (row.get("brand") or "").strip(), (row.get("model") or "").strip()
    seen_at = _date(row.get("scraped_at"))
    if price is None or not MIN_PRICE <= price <= MAX_PRICE or not brand or not model or seen_at is None:
        return None
    first_owner = (row.get("first_owner") or "").strip().lower()
    return {
        "_id": f"{row.get('source', '').strip()}:{row.get('ad_id', '').strip()}",
        "brand": brand,
        "model": model,
        "year": _int(row.get("year")),
        "mileage_km": _int(row.get("mileage_km")),
        "fuel": (row.get("fuel") or "").strip() or None,
        "gearbox": (row.get("gearbox") or "").strip() or None,
        "fiscal_power": _int(row.get("fiscal_power_cv")),
        "horsepower": _int(row.get("horsepower_ch")),
        "condition": CONDITIONS.get(norm(row.get("condition"))),
        "first_hand": {"oui": True, "non": False}.get(first_owner),
        "city": (row.get("city") or "").strip() or None,
        "price_mad": price,
        "prices": [{"price": price, "seen_at": seen_at}],
    }


def read_csv(path: Path = DEFAULT_CSV) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [ad for ad in map(ad_from_row, csv.DictReader(f)) if ad is not None]


async def import_ads(db, ads: list[dict]) -> dict[str, int]:
    """Ajoute les nouvelles annonces et l'évolution de prix des annonces déjà connues."""
    known = {d["_id"]: d async for d in db.market_ads.find({}, {"price_mad": 1, "last_seen": 1})}
    ops, counts = [], {"new": 0, "price_changed": 0}
    for ad in ads:
        seen = ad["prices"][-1]
        fields = {k: ad[k] for k in CAR_FIELDS} | {"price_mad": ad["price_mad"]}
        old = known.get(ad["_id"])
        if old is None:
            ops.append(InsertOne({"_id": ad["_id"], **fields, "first_seen": seen["seen_at"],
                                  "last_seen": seen["seen_at"], "prices": [seen]}))
            known[ad["_id"]] = {"price_mad": ad["price_mad"], "last_seen": seen["seen_at"]}
            counts["new"] += 1
        elif seen["seen_at"] > old["last_seen"]:
            update = {"$set": {**fields, "last_seen": seen["seen_at"]}}
            if ad["price_mad"] != old["price_mad"]:
                update["$push"] = {"prices": seen}
                counts["price_changed"] += 1
            ops.append(UpdateOne({"_id": ad["_id"]}, update))
    for start in range(0, len(ops), 1000):
        await db.market_ads.bulk_write(ops[start:start + 1000], ordered=False)
    return counts


async def load_ads(db, since: datetime) -> list[dict]:
    """Annonces vues depuis « since » (les plus anciennes ne servent plus aux calculs)."""
    return await db.market_ads.find({"last_seen": {"$gt": since}}).to_list(length=None)


def latest_seen(ads: list[dict]) -> datetime | None:
    return max((p["seen_at"] for ad in ads for p in ad["prices"]), default=None)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


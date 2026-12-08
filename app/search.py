import re
import time
from dataclasses import asdict, dataclass
from urllib.parse import urlencode

from . import billing
from .config import LISTINGS_PER_PAGE
from .constants import SORTS

# MongoDB Ordering Maps
ORDERINGS = {
    "recent": [("created_at", -1)],
    "price_asc": [("price_mad", 1), ("created_at", -1)],
    "price_desc": [("price_mad", -1), ("created_at", -1)],
    "km_asc": [("mileage_km", 1), ("created_at", -1)],
    "year_desc": [("year", -1), ("created_at", -1)],
}

@dataclass
class Filters:
    q: str = ""
    brand: str = ""
    city: str = ""
    fuel: str = ""
    gearbox: str = ""
    body_type: str = ""
    price_min: int | None = None
    price_max: int | None = None
    year_min: int | None = None
    year_max: int | None = None
    km_max: int | None = None
    sort: str = "recent"
    page: int = 1

    def params(self, exclude: tuple[str, ...] = (), **overrides) -> dict:
        values = {**asdict(self), **overrides}
        return {
            k: v for k, v in values.items()
            if k not in exclude and v not in ("", None) and not (k == "page" and v == 1)
        }

    def query_string(self, **overrides) -> str:
        return urlencode(self.params(**overrides))

    @property
    def active_count(self) -> int:
        fields = ("brand", "fuel", "gearbox", "body_type", "price_min", "price_max", "year_min", "year_max", "km_max")
        return sum(1 for f in fields if getattr(self, f) not in ("", None))

def _int(value: str | None) -> int | None:
    raw = (value or "").replace(" ", "").replace(" ", "")
    return int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 12 else None

def parse_filters(params) -> Filters:
    sort = params.get("sort", "recent")
    return Filters(
        q=(params.get("q") or "").strip()[:100],
        brand=(params.get("brand") or "").strip(),
        city=(params.get("city") or "").strip(),
        fuel=(params.get("fuel") or "").strip(),
        gearbox=(params.get("gearbox") or "").strip(),
        body_type=(params.get("body_type") or "").strip()[:40],
        price_min=_int(params.get("price_min")),
        price_max=_int(params.get("price_max")),
        year_min=_int(params.get("year_min")),
        year_max=_int(params.get("year_max")),
        km_max=_int(params.get("km_max")),
        sort=sort if sort in SORTS else "recent",
        page=max(_int(params.get("page")) or 1, 1),
    )

_boosts_checked = 0.0


async def search_listings(db, f: Filters, per_page: int = LISTINGS_PER_PAGE) -> tuple[list, int]:
    global _boosts_checked
    if time.monotonic() - _boosts_checked > 60:  # Boosts terminés : retirés de la tête de liste
        _boosts_checked = time.monotonic()
        await billing.expire_boosts(db)
    query = {"status": "active"}

    if f.q:
        # Case-insensitive search in multiple fields using $regex
        query["$and"] = [
            {"$or": [{field: {"$regex": re.escape(word), "$options": "i"}}
                     for field in ("title", "brand", "model")]}
            for word in f.q.split()
        ]
    if f.brand:
        query["brand"] = f.brand
    if f.city:
        query["city"] = f.city
    if f.fuel:
        query["fuel"] = f.fuel
    if f.gearbox:
        query["gearbox"] = f.gearbox
    if f.body_type:
        query["body_type"] = f.body_type

    # Range queries
    if f.price_min is not None or f.price_max is not None:
        query["price_mad"] = {}
        if f.price_min is not None: query["price_mad"]["$gte"] = f.price_min
        if f.price_max is not None: query["price_mad"]["$lte"] = f.price_max

    if f.year_min is not None or f.year_max is not None:
        query["year"] = {}
        if f.year_min is not None: query["year"]["$gte"] = f.year_min
        if f.year_max is not None: query["year"]["$lte"] = f.year_max

    if f.km_max is not None:
        query["mileage_km"] = {"$lte": f.km_max}

    total = await db.listings.count_documents(query)
    f.page = min(f.page, max(1, (total + per_page - 1) // per_page))

    cursor = db.listings.find(query)\
        .sort([("boosted_until", -1)] + ORDERINGS[f.sort])\
        .skip((f.page - 1) * per_page)\
        .limit(per_page)

    items = await cursor.to_list(length=per_page)
    return items, total

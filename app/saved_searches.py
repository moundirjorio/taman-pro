"""Recherches enregistrées : « Me prévenir des nouvelles voitures comme celles-ci ».

Un utilisateur enregistre les critères d'une recherche ; dès qu'une annonce publiée (ou modifiée)
y correspond, il reçoit une notification « search_match ».

Collection saved_searches : {user_id, criteria, area, ref_city, label, created_at, expires_at,
matches, last_match_at}. Les critères sont ceux du formulaire de recherche (app/search.py).

Correspondance :
- exacte : tous les critères sont respectés, dans la zone choisie ;
- proche : au plus 2 écarts raisonnables (prix ou kilométrage jusqu'à 10 % au-delà, année à 1 an
  près, autre ville de la même région) ; chaque écart est expliqué dans la notification.
Marque, carburant, boîte, carrosserie et mots recherchés ne tolèrent aucun écart.
"""
from datetime import datetime, timedelta, timezone

from bson import ObjectId

from .pricing.features import norm
from .search import Filters

LIFETIME = timedelta(days=30)
MAX_SEARCHES = 10
TOLERANCE = 0.10      # prix et kilométrage : jusqu'à 10 % au-delà = voiture « proche »
MAX_DIFFERENCES = 2   # au-delà, la voiture n'est plus « proche »

AREAS = {"city": "Ma ville uniquement", "region": "Ma région", "all": "Tout le Maroc"}
REGIONS = {
    "Casablanca-Settat": ["Casablanca", "Mohammedia", "El Jadida", "Settat", "Berrechid"],
    "Rabat-Salé-Kénitra": ["Rabat", "Salé", "Témara", "Kénitra", "Khémisset"],
    "Tanger-Tétouan": ["Tanger", "Tétouan", "Larache"],
    "Fès-Meknès": ["Fès", "Meknès", "Ifrane", "Taza"],
    "Marrakech-Safi": ["Marrakech", "Safi", "Essaouira"],
    "Oriental": ["Oujda", "Nador"],
    "Béni Mellal-Khénifra": ["Béni Mellal", "Khouribga"],
    "Souss-Massa": ["Agadir"],
    "Drâa-Tafilalet": ["Ouarzazate", "Errachidia"],
    "Sud": ["Guelmim", "Laâyoune", "Dakhla"],
}
_REGION_OF = {city: region for region, cities in REGIONS.items() for city in cities}
CRITERIA = ("q", "brand", "fuel", "gearbox", "body_type", "price_min", "price_max",
            "year_min", "year_max", "km_max")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _naive(dt: datetime) -> datetime:
    """MongoDB renvoie des dates sans fuseau (UTC)."""
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def region_of(city: str | None) -> str | None:
    return _REGION_OF.get(city or "")


def criteria_from(filters: Filters) -> dict:
    """Critères d'une recherche, sans la ville (gérée par la zone), le tri ni la page."""
    return {k: getattr(filters, k) for k in CRITERIA if getattr(filters, k) not in ("", None)}


def _fmt(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def describe(criteria: dict, area: str, ref_city: str | None) -> str:
    """« SUV Dacia diesel · 150 000 à 180 000 MAD · 2019 ou plus · Casablanca et sa région »"""
    head = " ".join(x for x in (criteria.get("body_type"), criteria.get("brand"), criteria.get("q"),
                                (criteria.get("fuel") or "").lower(), (criteria.get("gearbox") or "").lower()) if x)
    parts = [head or "Toutes les voitures"]
    lo, hi = criteria.get("price_min"), criteria.get("price_max")
    if lo and hi:
        parts.append(f"{_fmt(lo)} à {_fmt(hi)} MAD")
    elif hi:
        parts.append(f"jusqu'à {_fmt(hi)} MAD")
    elif lo:
        parts.append(f"à partir de {_fmt(lo)} MAD")
    ylo, yhi = criteria.get("year_min"), criteria.get("year_max")
    if ylo and yhi:
        parts.append(f"{ylo} à {yhi}")
    elif ylo:
        parts.append(f"{ylo} ou plus récent")
    elif yhi:
        parts.append(f"{yhi} ou plus ancien")
    if criteria.get("km_max"):
        parts.append(f"moins de {_fmt(criteria['km_max'])} km")
    if area == "all" or not ref_city:
        parts.append("tout le Maroc")
    elif area == "region" and region_of(ref_city):
        parts.append(f"{ref_city} et sa région")
    else:
        parts.append(ref_city)
    return " · ".join(parts)


def match(listing: dict, criteria: dict, area: str, ref_city: str | None) -> tuple[str | None, list[str]]:
    """("exact" | "similar" | None, écarts expliqués) pour une annonce et une recherche."""
    for field in ("brand", "fuel", "gearbox", "body_type"):
        if criteria.get(field) and listing.get(field) != criteria[field]:
            return None, []
    if criteria.get("q"):
        text = norm(" ".join(str(listing.get(f) or "") for f in ("brand", "model", "title")))
        if not all(norm(word) in text for word in criteria["q"].split()):
            return None, []

    gaps: list[str] = []
    price = listing.get("price_mad") or 0
    if criteria.get("price_max") and price > criteria["price_max"]:
        if price > criteria["price_max"] * (1 + TOLERANCE):
            return None, []
        gaps.append(f"{_fmt(price)} MAD, un peu au-dessus de votre budget ({_fmt(criteria['price_max'])} MAD)")
    if criteria.get("price_min") and price < criteria["price_min"]:
        if price < criteria["price_min"] * (1 - TOLERANCE):
            return None, []
        gaps.append(f"{_fmt(price)} MAD, un peu sous votre prix minimum ({_fmt(criteria['price_min'])} MAD)")

    year = listing.get("year")
    if criteria.get("year_min") and year and year < criteria["year_min"]:
        if year < criteria["year_min"] - 1:
            return None, []
        gaps.append(f"année {year} (vous cherchiez {criteria['year_min']} ou plus récent)")
    if criteria.get("year_max") and year and year > criteria["year_max"]:
        if year > criteria["year_max"] + 1:
            return None, []
        gaps.append(f"année {year} (vous cherchiez {criteria['year_max']} ou plus ancien)")

    km = listing.get("mileage_km")
    if criteria.get("km_max") and km and km > criteria["km_max"]:
        if km > criteria["km_max"] * (1 + TOLERANCE):
            return None, []
        gaps.append(f"{_fmt(km)} km (votre maximum : {_fmt(criteria['km_max'])} km)")

    city = listing.get("city")
    if ref_city and area != "all" and city != ref_city:
        if area == "region" and region_of(city) and region_of(city) == region_of(ref_city):
            gaps.append(f"à {city}, dans la région de {ref_city}")
        else:
            return None, []

    if len(gaps) > MAX_DIFFERENCES:
        return None, []
    return ("similar" if gaps else "exact"), gaps


async def ensure_indexes(db) -> None:
    await db.saved_searches.create_index([("user_id", 1), ("created_at", -1)])
    await db.saved_searches.create_index("expires_at")
    await db.notifications.create_index([("user_id", 1), ("listing_id", 1), ("kind", 1)])


async def save(db, user: dict, filters: Filters, area: str) -> tuple[dict, bool]:
    """Enregistre la recherche ; (recherche, créée ?). Une recherche identique déjà active est prolongée.

    ValueError si l'utilisateur a déjà MAX_SEARCHES recherches actives.
    """
    area = area if area in AREAS else "region"
    criteria = criteria_from(filters)
    if not criteria and not filters.city:
        raise ValueError("Choisissez au moins un critère (marque, budget, ville…) pour créer une alerte.")
    ref_city = filters.city or user.get("city") or None
    if ref_city == "Autre":
        ref_city = None
    now = _now()
    existing = await db.saved_searches.find_one({"user_id": user["_id"], "criteria": criteria,
                                                 "area": area, "ref_city": ref_city})
    if existing:
        await db.saved_searches.update_one({"_id": existing["_id"]}, {"$set": {"expires_at": now + LIFETIME}})
        return existing, False
    active = await db.saved_searches.count_documents({"user_id": user["_id"], "expires_at": {"$gt": _naive(now)}})
    if active >= MAX_SEARCHES:
        raise ValueError(f"Vous avez déjà {MAX_SEARCHES} recherches enregistrées : supprimez-en une pour en créer une autre.")
    doc = {"user_id": user["_id"], "criteria": criteria, "area": area, "ref_city": ref_city,
           "label": describe(criteria, area, ref_city), "created_at": now, "expires_at": now + LIFETIME,
           "matches": 0, "last_match_at": None}
    doc["_id"] = (await db.saved_searches.insert_one(doc)).inserted_id
    return doc, True


async def notify_matches(db, listing: dict) -> int:
    """Prévient les personnes dont une recherche enregistrée correspond à cette annonce.

    Une seule notification par personne et par annonce, même si plusieurs de ses recherches correspondent
    ou si l'annonce est modifiée ensuite. Renvoie le nombre de notifications créées.
    """
    if listing.get("status", "active") != "active":
        return 0
    now = _now()
    searches = await db.saved_searches.find(
        {"expires_at": {"$gt": _naive(now)}, "user_id": {"$ne": listing["owner_id"]}}
    ).to_list(length=None)
    best: dict[ObjectId, tuple] = {}  # utilisateur -> (recherche, niveau, écarts), la correspondance exacte d'abord
    for search in searches:
        level, gaps = match(listing, search["criteria"], search["area"], search.get("ref_city"))
        if level is None:
            continue
        current = best.get(search["user_id"])
        if current is None or (level == "exact" and current[1] != "exact"):
            best[search["user_id"]] = (search, level, gaps)

    created = 0
    for user_id, (search, level, gaps) in best.items():
        already = await db.notifications.find_one({"user_id": user_id, "listing_id": listing["_id"],
                                                   "kind": "search_match"})
        if already:
            continue
        await db.notifications.insert_one({
            "user_id": user_id,
            "listing_id": listing["_id"],
            "listing_title": listing.get("title", ""),
            "kind": "search_match",
            "price": listing.get("price_mad"),
            "city": listing.get("city"),
            "year": listing.get("year"),
            "mileage_km": listing.get("mileage_km"),
            "search_id": search["_id"],
            "search_label": search["label"],
            "match": level,
            "differences": gaps,
            "read": False,
            "created_at": now,
        })
        await db.saved_searches.update_one({"_id": search["_id"]},
                                           {"$inc": {"matches": 1}, "$set": {"last_match_at": now}})
        created += 1
    return created

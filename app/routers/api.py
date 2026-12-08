"""API JSON — base pour la future app mobile (React Native)."""
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from ..constants import BODY_TYPES, COLORS, CONDITIONS, EQUIPMENT, FUELS, GEARBOXES, MIN_YEAR, ORIGINS
from .. import billing
from ..database import get_db
from ..deps import object_id
from ..search import parse_filters, search_listings


router = APIRouter(prefix="/api", tags=["api"])


class ListingOut(BaseModel):
    id: str
    title: str
    brand: str
    model: str
    year: int
    mileage_km: int
    fuel: str
    gearbox: str
    fiscal_power: int | None
    horsepower: int | None
    body_type: str | None
    color: str | None
    condition: str | None
    first_hand: bool
    price_mad: int
    previous_price_mad: int | None  # prix avant baisse, si le vendeur l'a baissé
    city: str
    status: str
    created_at: datetime
    photos: list[str]
    url: str


class ListingDetailOut(ListingOut):
    description: str
    seller_name: str
    views: int


class ListingPage(BaseModel):
    total: int
    page: int
    items: list[ListingOut]


def _to_out(listing: dict, model=ListingOut, **extra):
    return model(
        id=str(listing["_id"]),
        title=listing.get("title", ""),
        brand=listing.get("brand", ""),
        model=listing.get("model", ""),
        year=listing.get("year", 0),
        mileage_km=listing.get("mileage_km", 0),
        fuel=listing.get("fuel", ""),
        gearbox=listing.get("gearbox", ""),
        fiscal_power=listing.get("fiscal_power"),
        horsepower=listing.get("horsepower"),
        body_type=listing.get("body_type"),
        color=listing.get("color"),
        condition=listing.get("condition"),
        first_hand=listing.get("first_hand", False),
        price_mad=listing.get("price_mad", 0),
        previous_price_mad=listing.get("previous_price_mad") if (listing.get("previous_price_mad") or 0) > listing.get("price_mad", 0) else None,
        city=listing.get("city", ""),
        status=listing.get("status", "active"),
        created_at=listing.get("created_at") or listing["_id"].generation_time,
        photos=[p["filename"] for p in listing.get("photos", [])],
        url=f"/annonces/{listing['_id']}",
        **extra,
    )


@router.get("/listings", response_model=ListingPage)
async def list_listings(request: Request, db=Depends(get_db)):
    """Mêmes filtres que la page d'accueil : q, brand, city, fuel, gearbox, price_min, price_max, year_min, year_max, km_max, sort, page."""
    filters = parse_filters(request.query_params)
    items, total = await search_listings(db, filters)
    return ListingPage(total=total, page=filters.page, items=[_to_out(l) for l in items])


@router.get("/listings/{listing_id}", response_model=ListingDetailOut)
async def get_listing(listing_id: str, db=Depends(get_db)):
    listing = await db["listings"].find_one({"_id": object_id(listing_id)})
    if listing is None:
        raise HTTPException(status_code=404, detail="Annonce introuvable.")

    # Fetch the owner for seller_name
    owner = await db["users"].find_one({"_id": listing.get("owner_id")})
    seller_name = owner["full_name"] if owner else "Inconnu"

    return _to_out(listing, ListingDetailOut, description=listing.get("description", ""),
                   seller_name=seller_name, views=listing.get("views", 0))


class EstimateIn(BaseModel):
    brand: str = Field(min_length=1, max_length=40)
    model: str = Field(min_length=1, max_length=60)
    year: int = Field(ge=MIN_YEAR, le=date.today().year + 1)
    mileage_km: int = Field(ge=0, le=1_500_000)
    fuel: Literal[tuple(FUELS)]
    gearbox: Literal[tuple(GEARBOXES)]
    # Obligatoire : le modèle n'a jamais vu d'annonce sans puissance fiscale et surestime alors le prix
    fiscal_power: int = Field(ge=1, le=60)
    horsepower: int | None = Field(default=None, ge=30, le=2000)
    condition: Literal[tuple(CONDITIONS)] | None = None
    body_type: Literal[tuple(BODY_TYPES)] | None = None
    color: Literal[tuple(COLORS)] | None = None
    first_hand: bool | None = None
    # Facultatifs : précisent l'estimation quand le vendeur les renseigne
    origin: Literal[tuple(ORIGINS)] | None = None
    equipment: list[Literal[tuple(EQUIPMENT)]] | None = None


class EstimateOut(BaseModel):
    price_mad: int
    low_mad: int
    high_mad: int
    confidence: Literal["haute", "moyenne", "faible"]
    comparables: int
    ignored: list[str]


@router.post("/estimate", response_model=EstimateOut)
async def estimate_price(car: EstimateIn, db=Depends(get_db)):
    """Estimation du prix du marché (MAD) à partir des caractéristiques du véhicule."""
    from ..pricing.estimator import EstimatorUnavailable, UnknownBrand, estimate
    try:
        result = await run_in_threadpool(estimate, car.model_dump())
    except EstimatorUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except UnknownBrand as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    await billing.record_event(db, "estimate")  # indicateur du plan de lancement : estimations réalisées
    return EstimateOut(**vars(result))

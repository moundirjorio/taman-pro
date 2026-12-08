"""Prix du marché par type de voiture et contrôle des annonces du site.

Principe : pour chaque annonce du marché, on compare son prix réel à l'estimation du modèle
(rapport prix / estimation). La médiane de ces rapports sur un type de voiture dit si le marché
paie aujourd'hui plus ou moins que ce que le modèle prévoit. Comparer des rapports plutôt que des
prix bruts évite qu'une semaine avec plus de voitures récentes passe pour une hausse du marché.

Prix du marché d'une annonce du site, par ordre de préférence :
1. au moins 5 annonces comparables sur 30 jours (même modèle, année ±1, kilométrage proche) :
   leur prix médian, et comme fourchette normale la moitié centrale de leurs prix ;
2. sinon : estimation du modèle × rapport de son type de voiture (modèle, jamais la marque seule :
   une marque mélange des voitures trop différentes), avec la fourchette du modèle.
Un modèle d'estimation se trompe toujours sur certaines voitures : les comparables, quand il y en
a assez, disent ce que le marché demande vraiment.

Évolution du marché = rapport des 30 derniers jours / rapport des 30 jours précédents − 1.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median, quantiles
from typing import Callable

from ..pricing.features import compact

WINDOW = timedelta(days=30)
MIN_ADS = 15            # en dessous, on passe au groupe plus large (modèle, puis marque)
MIN_COMPARABLES = 5     # annonces comparables nécessaires pour s'en servir directement
YEAR_SPAN = 1           # comparable : année ±1
MILEAGE_SPAN = (0.5, 1.6)  # comparable : entre la moitié et 1,6 fois le kilométrage (20 000 km minimum)
MARKET_MOVE = 0.05      # évolution du marché signalée à partir de 5 %
GAP_ALERT = 0.10        # alerte si le prix s'écarte de 10 % ou plus du prix du marché
COOLDOWN = timedelta(days=14)  # au plus une alerte par annonce tous les 14 jours
GAP_GROWTH = 0.05       # après une alerte, la suivante attend que l'écart grandisse de 5 points

Estimator = Callable[[dict], object]  # renvoie un objet avec price_mad, low_mad, high_mad (pricing.estimator.Estimate)


@dataclass
class Segment:
    level: str            # model_years | model | brand
    key: str
    label: str            # « Dacia Duster 2019–2021 »
    count: int            # annonces du marché sur les 30 derniers jours
    median_price: int
    ratio: float          # médiane de prix réel / estimation
    prev_count: int = 0
    prev_ratio: float | None = None

    @property
    def trend(self) -> float | None:
        return self.ratio / self.prev_ratio - 1 if self.prev_ratio else None


@dataclass
class Market:
    as_of: datetime
    segments: dict[str, Segment]
    recent: dict[str, list[tuple[int | None, int | None, int]]]  # clé modèle -> (année, km, prix) des 30 derniers jours


def segment_keys(brand: str | None, model: str | None, year: int | None) -> list[tuple[str, str]]:
    """Du plus précis au plus large : modèle + tranche de 3 ans, modèle, marque."""
    b, m = compact(brand), compact(model)
    keys = []
    if b and m and year:
        keys.append(("model_years", f"{b}|{m}|{year - year % 3}"))
    if b and m:
        keys.append(("model", f"{b}|{m}"))
    if b:
        keys.append(("brand", b))
    return keys


def segment_label(level: str, brand: str, model: str, year: int | None) -> str:
    if level == "brand":
        return brand
    if level == "model":
        return f"{brand} {model}"
    start = year - year % 3
    return f"{brand} {model} {start}–{start + 2}"


def _price_between(ad: dict, start: datetime, end: datetime) -> int | None:
    """Dernier prix observé pendant la période ]start, end]."""
    seen = [p for p in ad["prices"] if start < p["seen_at"] <= end]
    return seen[-1]["price"] if seen else None


def build_market(ads: list[dict], as_of: datetime, estimate_many: Callable[[list[dict]], list]) -> Market:
    """estimate_many : estimations de plusieurs voitures en un appel (None pour une voiture inestimable)."""
    windows = {"now": (as_of - WINDOW, as_of), "prev": (as_of - 2 * WINDOW, as_of - WINDOW)}
    groups: dict[str, dict] = {}
    recent: dict[str, list] = {}
    observed = []
    for ad in ads:
        prices = {name: _price_between(ad, *bounds) for name, bounds in windows.items()}
        if not any(prices.values()):
            continue
        if prices["now"] and compact(ad["model"]):
            recent.setdefault(_model_key(ad), []).append((ad.get("year"), ad.get("mileage_km"), prices["now"]))
        observed.append((ad, prices))

    guesses = estimate_many([ad for ad, _ in observed]) if observed else []
    for (ad, prices), guess in zip(observed, guesses):
        if guess is None or not guess.price_mad:
            continue
        for level, key in segment_keys(ad["brand"], ad["model"], ad.get("year")):
            g = groups.setdefault(key, {"level": level, "now": [], "prev": [],
                                        "label": segment_label(level, ad["brand"], ad["model"], ad.get("year"))})
            for name, price in prices.items():
                if price:
                    g[name].append((price, price / guess.price_mad))

    segments = {}
    for key, g in groups.items():
        if len(g["now"]) < MIN_ADS:
            continue
        prev = g["prev"] if len(g["prev"]) >= MIN_ADS else []
        segments[key] = Segment(
            level=g["level"], key=key, label=g["label"], count=len(g["now"]),
            median_price=int(median(p for p, _ in g["now"])), ratio=median(r for _, r in g["now"]),
            prev_count=len(prev), prev_ratio=median(r for _, r in prev) if prev else None,
        )
    return Market(as_of=as_of, segments=segments, recent=recent)


def _model_key(car: dict) -> str:
    return f"{compact(car.get('brand'))}|{compact(car.get('model'))}"


def comparables(listing: dict, market: Market) -> list[int]:
    """Prix des annonces du marché (30 derniers jours) comparables à cette voiture."""
    year, km = listing.get("year"), listing.get("mileage_km")
    if not year:
        return []
    km_low, km_high = (MILEAGE_SPAN[0] * km, MILEAGE_SPAN[1] * max(km, 20_000)) if km else (None, None)
    return [price for ad_year, ad_km, price in market.recent.get(_model_key(listing), [])
            if ad_year and abs(ad_year - year) <= YEAR_SPAN
            and (km_low is None or not ad_km or km_low <= ad_km <= km_high)]


def _round(value: float) -> int:
    step = 1000 if value >= 100_000 else 500
    return int(round(value / step) * step)


def check_listing(listing: dict, market: Market, estimate: Estimator,
                  now: datetime) -> tuple[dict, bool] | None:
    """Prix du marché d'une annonce du site et décision d'alerter son vendeur.

    Renvoie (market_check à enregistrer sur l'annonce, alerter ?) ou None sans données de marché fiables.
    """
    found = [market.segments[k] for _, k in segment_keys(listing.get("brand"), listing.get("model"), listing.get("year"))
             if k in market.segments]
    moving = next((s for s in found if s.trend is not None), None)
    similar = comparables(listing, market)

    if len(similar) >= MIN_COMPARABLES:
        q1, _, q3 = quantiles(similar, n=4)
        method, fair, low, high = "comparables", _round(median(similar)), _round(q1), _round(q3)
        label = found[0].label if found else f"{listing.get('brand')} {listing.get('model')}"
    else:
        segment = next((s for s in found if s.level != "brand"), None)
        guess = estimate(listing) if segment else None
        if guess is None or not guess.price_mad:
            return None
        method, label = "model", segment.label
        fair = _round(guess.price_mad * segment.ratio)
        low, high = _round(guess.low_mad * segment.ratio), _round(guess.high_mad * segment.ratio)

    price = listing["price_mad"]
    gap = price / fair - 1
    off_market = abs(gap) >= GAP_ALERT and not low <= price <= high

    previous = listing.get("market_check") or {}
    last_at, last_gap = previous.get("last_alert_at"), previous.get("last_alert_gap")
    alert = False
    if off_market:
        cooling_down = last_at is not None and now - last_at < COOLDOWN
        new_or_grown = (last_gap is None or (gap > 0) != (last_gap > 0)
                        or abs(gap) >= abs(last_gap) + GAP_GROWTH)
        alert = not cooling_down and new_or_grown

    check = {
        "fair_price": fair,
        "low": low,
        "high": high,
        "gap": round(gap, 4),
        "method": method,
        "comparables": len(similar),
        "segment_label": label,
        "trend": round(moving.trend, 4) if moving else None,
        "trend_label": moving.label if moving else None,
        "checked_at": now,
        "last_alert_at": now if alert else last_at,
        # Prix revenu dans le marché : la prochaine sortie sera une nouvelle alerte
        "last_alert_gap": round(gap, 4) if alert else (last_gap if off_market else None),
    }
    return check, alert


def market_move(check: dict) -> float | None:
    """Évolution du marché à mentionner dans l'alerte (seulement si elle dépasse 5 %)."""
    trend = check.get("trend")
    return trend if trend is not None and abs(trend) >= MARKET_MOVE else None

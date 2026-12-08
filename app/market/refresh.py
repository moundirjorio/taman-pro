"""Mise à jour du marché et alertes aux vendeurs. À lancer après chaque scrape :

    python -m app.market.refresh                  # CSV par défaut : scrap/marketplace_listings.csv
    python -m app.market.refresh autre.csv
    python -m app.market.refresh --dry-run        # affiche ce qui serait fait, sans rien écrire

Étapes : import du CSV dans market_ads (historique daté), prix du marché par type de voiture
(market_snapshots), contrôle de chaque annonce en ligne, alerte au vendeur si son prix s'écarte
d'au moins 10 % du marché (au plus une fois tous les 14 jours, voir analysis.py).
"""
import argparse
import asyncio
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from pymongo import UpdateOne

from .. import alerts
from ..pricing.estimator import EstimatorUnavailable, estimate as model_estimate
from . import analysis, data


@dataclass
class Report:
    as_of: datetime | None = None
    imported: dict = field(default_factory=dict)
    market_ads: int = 0
    segments: int = 0
    listings_checked: int = 0
    listings_without_data: int = 0
    alerts: list[dict] = field(default_factory=list)


def _safe_estimate(car: dict):
    try:
        return model_estimate(car)
    except EstimatorUnavailable:
        raise
    except Exception:  # marque inconnue, annonce mal formée : pas d'estimation pour cette voiture
        return None


def _estimate_batch(cars: list[dict]) -> list:
    """Estimations par paquets : une à une, le modèle est bien trop lent pour des milliers d'annonces.

    estimate_many échoue en bloc sur une seule voiture inestimable (marque inconnue, année absente) :
    elles sont écartées d'abord, et un paquet qui échoue quand même est refait voiture par voiture.
    """
    from ..pricing import estimator
    from ..pricing.features import canonical
    _, _, known = estimator._load()
    usable = [i for i, car in enumerate(cars)
              if car.get("year") and canonical(car.get("brand"), car.get("model"))[0] in known["brand"]]
    results = [None] * len(cars)
    for start in range(0, len(usable), 2000):
        ids = usable[start:start + 2000]
        try:
            batch = estimator.estimate_many([cars[i] for i in ids])
        except EstimatorUnavailable:
            raise
        except Exception:
            batch = [_safe_estimate(cars[i]) for i in ids]
        for i, guess in zip(ids, batch):
            results[i] = guess
    return results


async def _with_estimates(db, ads: list[dict], estimate_many, version: str, save: bool) -> None:
    """Ajoute à chaque annonce l'estimation du modèle (ad["estimate"]), calculée une seule fois par annonce
    et par version du modèle : le modèle prend ~30 ms par voiture, trop pour tout recalculer chaque semaine."""
    missing = [ad for ad in ads if (ad.get("estimate") or {}).get("version") != version]
    if not missing:
        return
    if len(missing) > 500:
        print(f"Estimation de {len(missing)} annonces du marché (environ {len(missing) * 0.03 / 60:.0f} min)…", flush=True)
    started, ops = time.monotonic(), []
    for start in range(0, len(missing), 2000):
        chunk = missing[start:start + 2000]
        for ad, guess in zip(chunk, estimate_many(chunk)):
            ad["estimate"] = ({"version": version, "price": guess.price_mad, "low": guess.low_mad, "high": guess.high_mad}
                              if guess and guess.price_mad else {"version": version, "price": None})
            ops.append(UpdateOne({"_id": ad["_id"]}, {"$set": {"estimate": ad["estimate"]}}))
        if len(missing) > 2000:
            print(f"  {min(start + 2000, len(missing))}/{len(missing)} ({time.monotonic() - started:.0f} s)", flush=True)
    if save:
        for start in range(0, len(ops), 1000):
            await db.market_ads.bulk_write(ops[start:start + 1000], ordered=False)


def _cached(ads: list[dict]) -> list:
    return [SimpleNamespace(price_mad=ad["estimate"]["price"], low_mad=ad["estimate"].get("low"),
                            high_mad=ad["estimate"].get("high")) if ad["estimate"]["price"] else None for ad in ads]


async def refresh(db, csv_ads: list[dict], *, as_of: datetime | None = None, now: datetime | None = None,
                  dry_run: bool = False, estimate=_safe_estimate, estimate_many=_estimate_batch,
                  model_version: str | None = None) -> Report:
    report = Report()
    now = now or data.utcnow()
    if model_version is None:
        from ..pricing.estimator import model_info
        model_version = str(model_info().get("trained_at"))

    if dry_run:
        ads = csv_ads
    else:
        await db.market_ads.create_index("last_seen")
        await db.market_snapshots.create_index([("as_of", -1), ("key", 1)])
        report.imported = await data.import_ads(db, csv_ads)
        newest = as_of or data.latest_seen(csv_ads) or now
        ads = await data.load_ads(db, since=newest - 2 * analysis.WINDOW)

    # Les fenêtres de 30 jours se terminent au dernier scrape, pas à aujourd'hui : sinon un scrape
    # vieux de trois semaines ferait croire que le marché s'est vidé.
    report.as_of = as_of or data.latest_seen(ads)
    if report.as_of is None:
        return report
    report.market_ads = len(ads)
    window_start = report.as_of - 2 * analysis.WINDOW
    in_window = [ad for ad in ads if any(window_start < p["seen_at"] <= report.as_of for p in ad["prices"])]
    await _with_estimates(db, in_window, estimate_many, model_version, save=not dry_run)
    market = analysis.build_market(in_window, report.as_of, _cached)
    segments = market.segments
    report.segments = len(segments)

    if not dry_run and segments:
        await db.market_snapshots.delete_many({"as_of": report.as_of})
        await db.market_snapshots.insert_many([
            {"as_of": report.as_of, "computed_at": now, **asdict(s), "trend": s.trend} for s in segments.values()
        ])

    listings = await db.listings.find({"status": "active"}).to_list(length=None)
    for listing in listings:
        result = analysis.check_listing(listing, market, estimate, now)
        if result is None:
            report.listings_without_data += 1
            continue
        check, alert = result
        report.listings_checked += 1
        if alert:
            move = analysis.market_move(check)
            report.alerts.append({"title": listing.get("title", ""), "price": listing["price_mad"],
                                  "fair_price": check["fair_price"], "gap": check["gap"], "trend": move,
                                  "method": check["method"], "comparables": check["comparables"]})
        if dry_run:
            continue
        await db.listings.update_one({"_id": listing["_id"]}, {"$set": {"market_check": check}})
        if alert:
            await alerts.notify_market_price(db, listing, check, analysis.market_move(check))
    return report


def _print(report: Report, dry_run: bool) -> None:
    pct = lambda x: f"{x * 100:+.0f} %"  # noqa: E731
    mad = lambda x: f"{x:,} MAD".replace(",", " ")  # noqa: E731
    print(("SIMULATION (rien n'est écrit)\n" if dry_run else "") +
          f"Marché au {report.as_of:%d/%m/%Y} : {report.market_ads} annonces, {report.segments} types de voitures"
          if report.as_of else "Aucune annonce de marché exploitable.")
    if report.imported:
        print(f"Import : {report.imported['new']} nouvelles annonces, {report.imported['price_changed']} prix modifiés")
    print(f"Annonces du site contrôlées : {report.listings_checked} "
          f"(sans données de marché suffisantes : {report.listings_without_data})")
    print(f"Alertes {'qui seraient ' if dry_run else ''}envoyées aux vendeurs : {len(report.alerts)}")
    for a in report.alerts[:20]:
        trend = f", marché {pct(a['trend'])} sur 30 j" if a["trend"] is not None else ""
        basis = f"{a['comparables']} annonces comparables" if a["method"] == "comparables" else "modèle corrigé"
        print(f"  - {a['title']} : {mad(a['price'])}, marché ≈ {mad(a['fair_price'])} ({pct(a['gap'])}, {basis}{trend})")


async def _main(csv_path: Path, as_of: datetime | None, dry_run: bool) -> int:
    from ..database import close_mongo_connection, connect_to_mongo, get_db
    try:
        csv_ads = data.read_csv(csv_path)
    except FileNotFoundError:
        print(f"Fichier introuvable : {csv_path}", file=sys.stderr)
        return 1
    await connect_to_mongo()
    try:
        report = await refresh(get_db(), csv_ads, as_of=as_of, dry_run=dry_run)
    except EstimatorUnavailable as exc:
        print(f"Estimation impossible : {exc}", file=sys.stderr)
        return 1
    finally:
        await close_mongo_connection()
    _print(report, dry_run)
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Met à jour le marché et alerte les vendeurs dont le prix s'en écarte.")
    parser.add_argument("csv", nargs="?", type=Path, default=data.DEFAULT_CSV, help="CSV du scraper")
    parser.add_argument("--as-of", type=datetime.fromisoformat, help="date de fin des calculs (AAAA-MM-JJ), défaut : dernier scrape")
    parser.add_argument("--dry-run", action="store_true", help="n'écrit rien en base, affiche seulement le résultat")
    args = parser.parse_args()
    return asyncio.run(_main(args.csv, args.as_of, args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())

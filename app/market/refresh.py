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
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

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
    except Exception:  # une annonce mal formée ne doit pas arrêter tout le calcul
        return None


async def refresh(db, csv_ads: list[dict], *, as_of: datetime | None = None, now: datetime | None = None,
                  dry_run: bool = False, estimate=_safe_estimate) -> Report:
    report = Report()
    now = now or data.utcnow()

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
    market = analysis.build_market(ads, report.as_of, estimate)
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

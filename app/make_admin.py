"""Donne (ou retire) l'accès à l'espace admin (/admin) à un membre inscrit, depuis ce PC uniquement :

    python -m app.make_admin moi@exemple.com            # devient admin
    python -m app.make_admin moi@exemple.com --retirer  # n'est plus admin
    python -m app.make_admin --liste                    # liste les admins
"""
import argparse
import asyncio
import sys


async def _main(email: str | None, remove: bool, show: bool) -> int:
    from .database import close_mongo_connection, connect_to_mongo, get_db
    await connect_to_mongo()
    try:
        db = get_db()
        if show:
            admins = await db.users.find({"is_admin": True}).to_list(length=100)
            print("\n".join(f"- {a.get('full_name')} <{a['email']}>" for a in admins) or "Aucun admin.")
            return 0
        user = await db.users.find_one({"email": email.strip().lower()})
        if user is None:
            print(f"Aucun membre inscrit avec l'adresse {email}.", file=sys.stderr)
            return 1
        await db.users.update_one({"_id": user["_id"]}, {"$set": {"is_admin": not remove}})
        print(f"{user.get('full_name')} <{user['email']}> " + ("n'est plus admin." if remove else "est admin : /admin"))
        return 0
    finally:
        await close_mongo_connection()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gère les admins de Taman Pro.")
    parser.add_argument("email", nargs="?", help="adresse e-mail du membre")
    parser.add_argument("--retirer", action="store_true", help="retire l'accès admin")
    parser.add_argument("--liste", action="store_true", help="liste les admins")
    args = parser.parse_args()
    if not args.email and not args.liste:
        parser.error("indiquez une adresse e-mail, ou --liste")
    return asyncio.run(_main(args.email, args.retirer, args.liste))


if __name__ == "__main__":
    raise SystemExit(main())

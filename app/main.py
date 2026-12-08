from contextlib import asynccontextmanager
from urllib.parse import quote

from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from .config import BASE_DIR, HTTPS_ONLY, SECRET_KEY, SESSION_MAX_AGE
from bson import ObjectId
from .database import connect_to_mongo, close_mongo_connection, get_db
from .alerts import ensure_indexes
from . import billing, saved_searches
from .agent import instant as instant_emails
from .deps import LoginRequired, get_current_user
from .photos import load_photo

from .routers import account, alerts, api, auth, listings
from .routers import billing as billing_pages
from .templating import flash, render


@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_to_mongo()
    await ensure_indexes(get_db())
    await saved_searches.ensure_indexes(get_db())
    await billing.ensure_indexes(get_db())
    instant_emails.start()  # e-mails d'alerte envoyés dès leur création
    yield
    await instant_emails.stop()
    await close_mongo_connection()


app = FastAPI(title="Taman Pro", lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    session_cookie="taman_session",
    max_age=SESSION_MAX_AGE,
    same_site="lax",
    https_only=HTTPS_ONLY,
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "app" / "static"), name="static")

app.include_router(auth.router)
app.include_router(alerts.router)
app.include_router(billing_pages.router)
app.include_router(listings.router, prefix="/annonces")
app.include_router(account.router)
app.include_router(api.router)


@app.get("/sante", include_in_schema=False)
async def health():
    """Contrôle de l'hébergeur : le site répond et la base aussi."""
    await get_db().command("ping")
    return {"ok": True}


@app.get("/estimation")
async def estimation_page(request: Request, user=Depends(get_current_user)):
    from datetime import date
    return render(request, "estimate.html", current_year=date.today().year)

@app.get("/uploads/{filename}")
async def photo(filename: str):
    found = await load_photo(filename)
    if found is None:
        return Response(status_code=404)
    data, content_type = found
    # Noms aléatoires jamais réutilisés : le navigateur peut garder la photo en cache
    return Response(data, media_type=content_type, headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/")
async def root_redirect(request: Request):
    # Le formulaire de recherche, le tri, les marques et la pagination pointent vers « /?… »
    query = request.url.query
    return RedirectResponse(url="/annonces/" + (f"?{query}" if query else ""))


@app.exception_handler(LoginRequired)
async def login_required_handler(request: Request, exc: LoginRequired):
    flash(request, "Connectez-vous pour continuer.", "info")
    return RedirectResponse(f"/login?next={quote(exc.next_url)}", status_code=303)


@app.exception_handler(StarletteHTTPException)
async def html_error_handler(request: Request, exc: StarletteHTTPException):
    if request.url.path.startswith("/api") or exc.status_code < 400:
        return await http_exception_handler(request, exc)
    if not hasattr(request.state, "user"):
        # Erreur levée avant les dépendances (ex. URL inconnue) : on charge l'utilisateur pour l'en-tête
        from .database import get_db
        db = get_db()
        user_id = request.session.get("user_id")
        if user_id is not None and db is not None and isinstance(user_id, str) and ObjectId.is_valid(user_id):
            request.state.user = await db["users"].find_one({"_id": ObjectId(user_id)})
        else:
            request.state.user = None
    messages = {404: "Page introuvable.", 403: "Accès refusé."}
    detail = exc.detail if isinstance(exc.detail, str) and exc.detail not in ("Not Found", "Forbidden") else messages.get(exc.status_code, "Une erreur est survenue.")
    return render(request, "error.html", status_code=exc.status_code, code=exc.status_code, detail=detail)

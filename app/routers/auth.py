from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from bson import ObjectId

from ..database import get_db
from ..deps import get_current_user
from ..forms import form_values, validate_registration
from ..models import User
from ..security import check_csrf, hash_password, safe_next_url, verify_password
from ..templating import flash, render

router = APIRouter()

def _reset_session(request: Request) -> None:
    # On garde les annonces déjà vues pour ne pas recompter une vue après connexion ou déconnexion
    viewed = request.session.get("viewed")
    request.session.clear()
    if viewed:
        request.session["viewed"] = viewed


def _log_in(request: Request, user: dict) -> None:
    # Nouvelle session à la connexion (protège contre la fixation de session)
    _reset_session(request)
    request.session["user_id"] = str(user["_id"])

@router.get("/register")
def register_page(request: Request, next: str = "/", user: User | None = Depends(get_current_user)):
    if user:
        return RedirectResponse("/", status_code=303)
    return render(request, "auth/register.html", values={}, errors={}, next=safe_next_url(next))

@router.post("/register")
async def register(request: Request, db = Depends(get_db), _: User | None = Depends(get_current_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    next_url = safe_next_url(form.get("next"))
    data, errors = validate_registration(form)

    if "email" not in errors and await db.users.find_one({"email": data["email"]}):
        errors["email"] = "Un compte existe déjà avec cet email."
    if errors:
        return render(request, "auth/register.html", status_code=422,
                      values=form_values(form), errors=errors, next=next_url)

    user_dict = {
        "full_name": data["full_name"],
        "email": data["email"],
        "phone": data["phone"],
        "city": data["city"],
        "password_hash": hash_password(data["password"]),
        "created_at": datetime.now(timezone.utc),
    }
    result = await db.users.insert_one(user_dict)
    user_dict["_id"] = result.inserted_id

    _log_in(request, user_dict)
    flash(request, f"Bienvenue sur Taman Pro, {user_dict['full_name'].split()[0]} !")
    return RedirectResponse(next_url, status_code=303)

@router.get("/login")
def login_page(request: Request, next: str = "/", user: User | None = Depends(get_current_user)):
    if user:
        return RedirectResponse("/", status_code=303)
    return render(request, "auth/login.html", values={}, error=None, next=safe_next_url(next))

@router.post("/login")
async def login(request: Request, db = Depends(get_db), _: User | None = Depends(get_current_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    next_url = safe_next_url(form.get("next"))
    email = (form.get("email") or "").strip().lower()
    password = form.get("password") or ""

    user = await db.users.find_one({"email": email})
    if user is None or not verify_password(password, user["password_hash"]):
        return render(request, "auth/login.html", status_code=401, values={"email": email},
                      error="Email ou mot de passe incorrect.", next=next_url)

    _log_in(request, user)
    flash(request, "Vous êtes connecté.")
    return RedirectResponse(next_url, status_code=303)

@router.post("/logout")
async def logout(request: Request):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    _reset_session(request)
    flash(request, "Vous êtes déconnecté.")
    return RedirectResponse("/", status_code=303)

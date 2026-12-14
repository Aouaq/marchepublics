from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import (
    clear_login_failures,
    client_ip,
    csrf_guard,
    find_user_by_email,
    login_allowed,
    register_login_failure,
    safe_next_url,
    verify_password,
)
from app.timeutils import utc_now
from app.web.common import flash, redirect, render

router = APIRouter()


@router.get("/login")
def login_page(request: Request, next: str = "/"):
    if request.session.get("user_id"):
        return redirect("/")
    return render(
        request,
        "login.html",
        next_url=safe_next_url(next),
        active_nav="",
    )


@router.post("/login")
async def login_submit(request: Request, form=Depends(csrf_guard), db: Session = Depends(get_db)):
    email = str(form.get("email", "")).strip().lower()
    password = str(form.get("password", ""))
    next_url = safe_next_url(str(form.get("next", "/")))
    ip = client_ip(request)

    if not login_allowed(ip):
        flash(
            request,
            "Trop de tentatives échouées. Réessayez dans quelques minutes.",
            "danger",
        )
        return render(request, "login.html", next_url=next_url, active_nav="", status_code=429)

    user = find_user_by_email(db, email) if email else None
    valid = False
    if user and user.is_active:
        valid = verify_password(password, user.password_hash)
    elif password:
        # Keep the timing similar for unknown accounts.
        verify_password(password, "pbkdf2_sha256$390000$invalidsalt$" + "0" * 64)

    if not user or not valid or not user.is_active:
        register_login_failure(ip)
        flash(request, "Adresse e-mail ou mot de passe incorrect.", "danger")
        return render(request, "login.html", next_url=next_url, active_nav="", status_code=401)

    clear_login_failures(ip)
    request.session.clear()
    request.session["user_id"] = user.id
    user.last_login_at = utc_now()
    db.commit()
    flash(request, f"Bienvenue, {user.email}.", "success")
    return redirect(next_url)


@router.post("/logout")
async def logout(request: Request, form=Depends(csrf_guard)):
    request.session.clear()
    return redirect("/login")

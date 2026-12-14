from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User

PBKDF2_ITERATIONS = 390_000
PBKDF2_PREFIX = "pbkdf2_sha256"

MAX_LOGIN_FAILURES = 8
LOGIN_WINDOW_SECONDS = 900

_failures: dict[str, deque[float]] = defaultdict(deque)
_failures_lock = threading.Lock()


class AuthRequired(Exception):
    def __init__(self, next_url: str = "/") -> None:
        self.next_url = next_url
        super().__init__("Authentification requise")


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("ascii"), PBKDF2_ITERATIONS
    )
    return f"{PBKDF2_PREFIX}${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        prefix, iterations, salt, expected = stored.split("$", 3)
        if prefix != PBKDF2_PREFIX:
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("ascii"), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


def get_csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


async def csrf_guard(request: Request):
    """Dependency validating the CSRF token of every POST form."""
    form = await request.form()
    expected = request.session.get("csrf")
    provided = form.get("csrf_token")
    if (
        not expected
        or not provided
        or not hmac.compare_digest(str(expected), str(provided))
    ):
        raise HTTPException(
            status_code=403,
            detail="Jeton de sécurité invalide ou expiré. Rechargez la page puis réessayez.",
        )
    return form


def require_user(request: Request, db: Session = Depends(get_db)) -> User:
    user_id = request.session.get("user_id")
    if not user_id:
        raise AuthRequired(next_url=str(request.url.path))
    user = db.get(User, int(user_id))
    if not user or not user.is_active:
        request.session.clear()
        raise AuthRequired(next_url="/")
    return user


def safe_next_url(value: str | None) -> str:
    if not value:
        return "/"
    value = value.strip()
    if not value.startswith("/") or value.startswith("//"):
        return "/"
    if "\r" in value or "\n" in value:
        return "/"
    return value


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def login_allowed(ip: str) -> bool:
    now = time.monotonic()
    with _failures_lock:
        attempts = _failures[ip]
        while attempts and now - attempts[0] > LOGIN_WINDOW_SECONDS:
            attempts.popleft()
        return len(attempts) < MAX_LOGIN_FAILURES


def register_login_failure(ip: str) -> None:
    with _failures_lock:
        _failures[ip].append(time.monotonic())


def clear_login_failures(ip: str) -> None:
    with _failures_lock:
        _failures.pop(ip, None)


def find_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email.strip().lower()))

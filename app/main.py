from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.middleware.sessions import SessionMiddleware

from app import __version__
from app.config import BASE_DIR, settings
from app.db import SessionLocal, init_db
from app.logging_conf import configure_logging
from app.services.scanner import recover_stale_scans
from app.services.scheduler import shutdown_scheduler, start_scheduler
from app.timeutils import local_now
from app.web import auth, emails, offers, rules, scans, settings as settings_web
from app.web.common import register_exception_handlers

logger = logging.getLogger(__name__)

SESSION_MAX_AGE = 14 * 24 * 3600


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging()
    settings.ensure_dirs()
    init_db()

    if settings.secret_key in {
        "dev-insecure-key-change-me",
        "change-this-to-a-long-random-string",
    }:
        logger.warning(
            "SECRET_KEY utilise une valeur d'exemple. Modifiez-la avant toute mise en ligne."
        )
    if settings.admin_password == "change-me":
        logger.warning(
            "ADMIN_PASSWORD utilise la valeur par défaut. Changez-la dans .env puis le mot de passe dans l'interface."
        )

    recovered = recover_stale_scans()
    if recovered:
        logger.warning("%s analyse(s) interrompue(s) marquée(s) en échec", recovered)

    start_scheduler()
    try:
        yield
    finally:
        shutdown_scheduler()


app = FastAPI(
    title=settings.app_name,
    version=__version__,
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="veille_session",
    max_age=SESSION_MAX_AGE,
    same_site="lax",
    https_only=settings.session_https_only,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "font-src 'self' https://cdn.jsdelivr.net data:; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "form-action 'self'; "
        "base-uri 'self'; "
        "frame-ancestors 'none'",
    )
    if request.url.path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "public, max-age=86400")
    elif response.headers.get("content-type", "").startswith("text/html"):
        response.headers.setdefault("Cache-Control", "no-store")
    if settings.session_https_only:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


app.mount("/static", StaticFiles(directory=str(BASE_DIR / "app" / "static")), name="static")

app.include_router(auth.router)
app.include_router(offers.router)
app.include_router(rules.router)
app.include_router(emails.router)
app.include_router(scans.router)
app.include_router(settings_web.router)

register_exception_handlers(app)


@app.get("/healthz", include_in_schema=False)
def healthz():
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001 - health check must never crash
        logger.error("Contrôle de santé en échec : %s", exc)
        return JSONResponse(
            status_code=503,
            content={"status": "error", "version": __version__},
        )
    return {
        "status": "ok",
        "version": __version__,
        "time": local_now().isoformat(),
    }

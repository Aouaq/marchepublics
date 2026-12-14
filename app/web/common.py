from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import settings
from app.security import AuthRequired, get_csrf_token
from app.templates import templates
from app.timeutils import local_now

logger = logging.getLogger(__name__)


def flash(request: Request, message: str, category: str = "success") -> None:
    messages = request.session.get("flashes", [])
    messages.append({"message": message, "category": category})
    request.session["flashes"] = messages[-5:]


def pop_flashes(request: Request) -> list[dict]:
    return request.session.pop("flashes", [])


def render(request: Request, template: str, *, status_code: int = 200, **context):
    context.setdefault("request", request)
    context.setdefault("csrf_token", get_csrf_token(request))
    context.setdefault("flashes", pop_flashes(request))
    context.setdefault("current_user", None)
    context.setdefault("active_nav", "")
    context.setdefault("now", local_now())
    return templates.TemplateResponse(
        request=request, name=template, context=context, status_code=status_code
    )


def render_partial(request: Request, template: str, **context):
    context.setdefault("request", request)
    context.setdefault("csrf_token", get_csrf_token(request))
    context.setdefault("now", local_now())
    return templates.TemplateResponse(request=request, name=template, context=context)


def is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request", "").lower() == "true"


def redirect(path: str, status_code: int = 303) -> RedirectResponse:
    return RedirectResponse(url=path, status_code=status_code)


def error_page(request: Request, status_code: int, message: str):
    return templates.TemplateResponse(
        request=request,
        name="error.html",
        context={
            "request": request,
            "status_code": status_code,
            "message": message,
            "app_name": settings.app_name,
        },
        status_code=status_code,
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AuthRequired)
    async def _auth_required(request: Request, exc: AuthRequired):
        login_url = "/login?next=" + quote(exc.next_url or "/")
        if is_htmx(request):
            return Response(status_code=401, headers={"HX-Redirect": login_url})
        return RedirectResponse(url=login_url, status_code=303)

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            return error_page(request, 404, "La page demandée n'existe pas.")
        if exc.status_code == 403:
            return error_page(request, 403, str(exc.detail or "Accès refusé."))
        if exc.status_code == 401:
            return RedirectResponse(url="/login", status_code=303)
        return error_page(request, exc.status_code, str(exc.detail or "Une erreur est survenue."))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        logger.warning("Validation de formulaire : %s", exc)
        return error_page(request, 400, "Les données envoyées sont invalides.")

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        logger.exception("Erreur non gérée sur %s", request.url.path)
        return error_page(request, 500, "Une erreur interne est survenue. Consultez les journaux.")

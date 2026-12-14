from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from app import __version__
from app.config import BASE_DIR, settings
from app.labels import (
    NOTIFICATION_KIND_LABELS,
    NOTIFICATION_STATUS_LABELS,
    PORTAL_STATUS_LABELS,
    RELEVANCE_BADGES,
    RELEVANCE_LABELS,
    SCAN_STATUS_BADGES,
    SCAN_STATUS_LABELS,
    SOURCE_LABELS,
    SOURCE_SHORT,
    STATUS_BADGES,
    STATUS_LABELS,
    TRIGGER_LABELS,
    notification_kind_label,
    portal_status_label,
    relevance_label,
    source_label,
    status_label,
)
from app.timeutils import days_until, format_local, format_local_date

TEMPLATE_DIR = BASE_DIR / "app" / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))


def _money(value: float | None, currency: str = "MAD") -> str:
    if value is None:
        return "—"
    formatted = f"{value:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted} {currency}"


def _nl2br(value: str | None) -> Markup:
    safe = escape(value or "")
    return Markup("<br>".join(safe.split("\n")))


def _deadline_hint(value: datetime | None) -> str:
    days = days_until(value)
    if days is None:
        return "Sans échéance"
    if days < 0:
        return "Échue"
    if days == 0:
        return "Aujourd'hui"
    if days == 1:
        return "Demain"
    return f"Dans {days} jours"


def _deadline_tone(value: datetime | None) -> str:
    days = days_until(value)
    if days is None:
        return "neutral"
    if days < 0:
        return "muted"
    if days <= 3:
        return "danger"
    if days <= 7:
        return "warning"
    return "ok"


def _duration(start: datetime | None, end: datetime | None) -> str:
    if not start or not end:
        return "—"
    seconds = max(0, int((end - start).total_seconds()))
    if seconds < 60:
        return f"{seconds} s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    return f"{hours} h {minutes % 60:02d}"


env = templates.env
env.filters.update(
    {
        "localdt": format_local,
        "localdate": format_local_date,
        "money": _money,
        "nl2br": _nl2br,
        "deadline_hint": _deadline_hint,
        "deadline_tone": _deadline_tone,
        "duration": _duration,
        "status_label": status_label,
        "source_label": source_label,
        "relevance_label": relevance_label,
        "portal_status_label": portal_status_label,
        "notification_kind_label": notification_kind_label,
    }
)
env.globals.update(
    {
        "app_name": settings.app_name,
        "app_version": __version__,
        "base_url": settings.app_base_url.rstrip("/"),
        "source_label": source_label,
        "status_label": status_label,
        "relevance_label": relevance_label,
        "portal_status_label": portal_status_label,
        "notification_kind_label": notification_kind_label,
        "SOURCE_LABELS": SOURCE_LABELS,
        "SOURCE_SHORT": SOURCE_SHORT,
        "STATUS_LABELS": STATUS_LABELS,
        "STATUS_BADGES": STATUS_BADGES,
        "RELEVANCE_LABELS": RELEVANCE_LABELS,
        "RELEVANCE_BADGES": RELEVANCE_BADGES,
        "PORTAL_STATUS_LABELS": PORTAL_STATUS_LABELS,
        "SCAN_STATUS_LABELS": SCAN_STATUS_LABELS,
        "SCAN_STATUS_BADGES": SCAN_STATUS_BADGES,
        "TRIGGER_LABELS": TRIGGER_LABELS,
        "NOTIFICATION_KIND_LABELS": NOTIFICATION_KIND_LABELS,
        "NOTIFICATION_STATUS_LABELS": NOTIFICATION_STATUS_LABELS,
    }
)

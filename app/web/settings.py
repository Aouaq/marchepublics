from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import User
from app.security import csrf_guard, hash_password, require_user, verify_password
from app.services import app_settings
from app.services.backup import backup_database, cleanup_old_data
from app.services.mailer import smtp_configured
from app.services.rescoring import rescore_offers
from app.services.scanner import is_scan_running
from app.services.scheduler import next_job_time, reload_jobs
from app.timeutils import tz
from app.web.common import flash, redirect, render

logger = logging.getLogger(__name__)
router = APIRouter()

SCAN_SETTING_DEFAULTS = {
    "lookback_days": 30,
    "scan_interval_hours": 2,
    "scan_start_hour": 8,
    "scan_end_hour": 23,
    "digest_hour": 8,
    "digest_minute": 30,
    "retention_days": 90,
    "backup_keep": 14,
}


def _int_field(form, key: str, default: int, minimum: int, maximum: int) -> tuple[int, str | None]:
    raw = str(form.get(key, "")).strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default, f"La valeur « {key} » doit être un nombre entier."
    if not minimum <= value <= maximum:
        return default, f"La valeur « {key} » doit être comprise entre {minimum} et {maximum}."
    return value, None


def _backup_files() -> list[dict]:
    directory = settings.data_dir / "backups"
    if not directory.exists():
        return []
    files = []
    for path in sorted(directory.glob("app-*.db"), key=lambda item: item.stat().st_mtime, reverse=True)[:14]:
        try:
            stat = path.stat()
            files.append(
                {
                    "name": path.name,
                    "size": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime, tz=tz()),
                }
            )
        except OSError:
            continue
    return files


def _page_context(request: Request, db: Session, user: User) -> dict:
    safe_url = make_url(settings.database_url).render_as_string(hide_password=True)
    return {
        "current_user": user,
        "active_nav": "settings",
        "page_title": "Paramètres",
        "values": app_settings.all_values(db),
        "scan_running": is_scan_running(),
        "next_scan": next_job_time("scan"),
        "next_digest": next_job_time("digest"),
        "scheduler_enabled": settings.enable_scheduler,
        "backup_files": _backup_files(),
        "database_url": safe_url,
        "data_dir": str(settings.data_dir),
        "timezone": settings.timezone,
        "portal_user_agent": settings.effective_portal_user_agent,
        "smtp_ready": smtp_configured(),
        "scan_on_startup": settings.scan_on_startup,
    }


@router.get("/settings")
def settings_page(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)
):
    return render(request, "settings/index.html", **_page_context(request, db, user))


@router.post("/settings/scan")
async def update_scan_settings(
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    errors: list[str] = []
    values: dict[str, str] = {}
    rules = {
        "lookback_days": (1, 365),
        "scan_interval_hours": (1, 12),
        "scan_start_hour": (0, 23),
        "scan_end_hour": (0, 23),
        "digest_hour": (0, 23),
        "digest_minute": (0, 59),
        "retention_days": (7, 3650),
        "backup_keep": (1, 365),
    }
    for key, (minimum, maximum) in rules.items():
        value, error = _int_field(
            form, key, SCAN_SETTING_DEFAULTS[key], minimum, maximum
        )
        values[key] = str(value)
        if error:
            errors.append(error)

    if int(values["scan_end_hour"]) < int(values["scan_start_hour"]):
        errors.append("L'heure de fin des analyses doit être postérieure à l'heure de début.")

    values["scan_enabled"] = "true" if form.get("scan_enabled") else "false"
    values["digest_enabled"] = "true" if form.get("digest_enabled") else "false"

    if errors:
        for error in errors:
            flash(request, error, "danger")
        return redirect("/settings")

    app_settings.update_values(db, values)
    db.commit()
    reload_jobs()
    flash(
        request,
        "Les paramètres d'analyse ont été enregistrés et la planification rechargée.",
        "success",
    )
    return redirect("/settings")


@router.post("/settings/password")
async def change_password(
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    current = str(form.get("current_password", ""))
    new = str(form.get("new_password", ""))
    confirmation = str(form.get("confirm_password", ""))

    if not verify_password(current, user.password_hash):
        flash(request, "Le mot de passe actuel est incorrect.", "danger")
        return redirect("/settings")
    if len(new) < 10:
        flash(request, "Le nouveau mot de passe doit contenir au moins 10 caractères.", "danger")
        return redirect("/settings")
    if new != confirmation:
        flash(request, "La confirmation ne correspond pas au nouveau mot de passe.", "danger")
        return redirect("/settings")

    user.password_hash = hash_password(new)
    db.commit()
    logger.info("Mot de passe administrateur modifié pour %s", user.email)
    flash(request, "Votre mot de passe a été modifié.", "success")
    return redirect("/settings")


@router.post("/settings/backup")
async def backup_now(
    request: Request,
    form=Depends(csrf_guard),
    user: User = Depends(require_user),
):
    try:
        path = backup_database()
        flash(request, f"Sauvegarde créée : {path.name}", "success")
    except Exception as exc:  # noqa: BLE001 - display the exact reason
        logger.exception("Sauvegarde manuelle impossible")
        flash(request, f"Sauvegarde impossible : {exc}", "danger")
    return redirect("/settings")


@router.post("/settings/cleanup")
async def cleanup_now(
    request: Request,
    form=Depends(csrf_guard),
    user: User = Depends(require_user),
):
    try:
        result = cleanup_old_data()
        flash(
            request,
            "Nettoyage terminé : "
            f"{result['notifications']} notification(s), {result['scans']} analyse(s), "
            f"{result['failure_files']} fichier(s) supprimé(s).",
            "success",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Nettoyage manuel impossible")
        flash(request, f"Nettoyage impossible : {exc}", "danger")
    return redirect("/settings")


@router.post("/settings/rescore")
async def rescore_now(
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    try:
        count = rescore_offers(db)
        flash(request, f"Les scores de {count} offre(s) ont été recalculés.", "success")
    except Exception as exc:  # noqa: BLE001
        logger.exception("Recalcul manuel des scores impossible")
        flash(request, f"Recalcul impossible : {exc}", "danger")
    return redirect("/settings")

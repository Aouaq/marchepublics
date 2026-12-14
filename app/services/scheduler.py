from __future__ import annotations

import logging
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.services import app_settings
from app.services.backup import backup_database, cleanup_old_data
from app.services.notifications import run_digest
from app.services.scanner import ScanBusyError, run_scan
from app.timeutils import local_now, tz

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None

JOB_SCAN = "scan"
JOB_DIGEST = "digest"
JOB_BACKUP = "backup"
JOB_CLEANUP = "cleanup"
JOB_STARTUP_SCAN = "startup_scan"


def get_scheduler() -> BackgroundScheduler | None:
    return _scheduler


def _safe_int(value: str, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def scan_hours(start_hour: int, end_hour: int, interval: int) -> list[int]:
    """Hours covered by the scan window, including the closing hour."""
    if end_hour <= start_hour:
        return [start_hour]
    hours = list(range(start_hour, end_hour + 1, max(1, interval)))
    if hours[-1] != end_hour:
        hours.append(end_hour)
    return hours


def _job_defaults() -> dict:
    return {
        "max_instances": 1,
        "coalesce": True,
        "misfire_grace_time": 3600,
        "replace_existing": True,
    }


def configure_jobs(scheduler: BackgroundScheduler, db: Session) -> None:
    scheduler.remove_all_jobs()

    scan_enabled = app_settings.get_bool(db, "scan_enabled", True)
    interval = _safe_int(app_settings.get_value(db, "scan_interval_hours", "2"), 2, 1, 12)
    start_hour = _safe_int(app_settings.get_value(db, "scan_start_hour", "8"), 8, 0, 23)
    end_hour = _safe_int(app_settings.get_value(db, "scan_end_hour", "23"), 23, 0, 23)
    if end_hour < start_hour:
        start_hour, end_hour = end_hour, start_hour

    if scan_enabled:
        hour_expression = ",".join(str(hour) for hour in scan_hours(start_hour, end_hour, interval))
        scheduler.add_job(
            _run_scan_job,
            CronTrigger(hour=hour_expression, minute=0, timezone=tz()),
            id=JOB_SCAN,
            name="Analyse des marchés publics",
            **_job_defaults(),
        )

    if app_settings.get_bool(db, "digest_enabled", True):
        digest_hour = _safe_int(app_settings.get_value(db, "digest_hour", "8"), 8, 0, 23)
        digest_minute = _safe_int(
            app_settings.get_value(db, "digest_minute", "30"), 30, 0, 59
        )
        scheduler.add_job(
            _run_digest_job,
            CronTrigger(
                hour=digest_hour, minute=digest_minute, timezone=tz()
            ),
            id=JOB_DIGEST,
            name="Digest quotidien",
            **_job_defaults(),
        )

    scheduler.add_job(
        _run_backup_job,
        CronTrigger(hour=2, minute=15, timezone=tz()),
        id=JOB_BACKUP,
        name="Sauvegarde de la base",
        **_job_defaults(),
    )
    scheduler.add_job(
        _run_cleanup_job,
        CronTrigger(hour=3, minute=15, timezone=tz()),
        id=JOB_CLEANUP,
        name="Nettoyage des anciennes données",
        **_job_defaults(),
    )

    logger.info(
        "Planification : scans %s entre %sh et %sh toutes les %sh ; digest %s",
        "activés" if scan_enabled else "désactivés",
        start_hour,
        end_hour,
        interval,
        "activé" if app_settings.get_bool(db, "digest_enabled", True) else "désactivé",
    )


def start_scheduler() -> None:
    global _scheduler
    if not settings.enable_scheduler:
        logger.info("Planificateur désactivé par configuration")
        return
    if _scheduler and _scheduler.running:
        return

    _scheduler = BackgroundScheduler(timezone=tz(), daemon=True)
    with SessionLocal() as db:
        configure_jobs(_scheduler, db)
    _scheduler.start()
    logger.info("Planificateur démarré")

    if settings.scan_on_startup:
        _scheduler.add_job(
            _run_scan_job,
            DateTrigger(run_date=local_now() + timedelta(seconds=10), timezone=tz()),
            id=JOB_STARTUP_SCAN,
            name="Analyse au démarrage",
            misfire_grace_time=300,
            replace_existing=True,
        )


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Planificateur arrêté")
    _scheduler = None


def reload_jobs() -> None:
    if _scheduler and _scheduler.running:
        with SessionLocal() as db:
            configure_jobs(_scheduler, db)
        logger.info("Planification rechargée après modification des paramètres")


def next_job_time(job_id: str) -> str:
    scheduler = get_scheduler()
    if not scheduler or not scheduler.running:
        return "Planificateur inactif"
    job = scheduler.get_job(job_id)
    if job is None or job.next_run_time is None:
        return "Non planifié"
    return job.next_run_time.astimezone(tz()).strftime("%d/%m/%Y à %H:%M")


def _run_scan_job() -> None:
    try:
        run_scan(trigger="scheduled")
    except ScanBusyError:
        logger.info("Analyse planifiée ignorée : une analyse est déjà en cours")
    except Exception:  # noqa: BLE001
        logger.exception("Analyse planifiée en échec")


def _run_digest_job() -> None:
    try:
        with SessionLocal() as db:
            summary = run_digest(db)
        logger.info(
            "Digest planifié : %s offres envoyées, %s destinataires ignorés, %s erreurs",
            summary.sent,
            summary.skipped,
            summary.errors,
        )
    except Exception:  # noqa: BLE001
        logger.exception("Digest planifié en échec")


def _run_backup_job() -> None:
    try:
        backup_database()
    except Exception:  # noqa: BLE001
        logger.exception("Sauvegarde planifiée en échec")


def _run_cleanup_job() -> None:
    try:
        cleanup_old_data()
    except Exception:  # noqa: BLE001
        logger.exception("Nettoyage planifié en échec")

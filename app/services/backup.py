from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path

from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.db import SessionLocal
from app.models import Notification, Scan
from app.services import app_settings
from app.timeutils import utc_now
from sqlalchemy import delete

logger = logging.getLogger(__name__)


def _sqlite_path() -> Path:
    url = make_url(settings.database_url)
    if not url.drivername.startswith("sqlite") or not url.database or url.database == ":memory:":
        raise RuntimeError("La sauvegarde intégrée ne prend en charge que SQLite.")
    path = Path(url.database)
    if not path.is_absolute():
        path = (BASE_DIR / path).resolve()
    return path


def backup_database() -> Path:
    settings.ensure_dirs()
    source_path = _sqlite_path()
    if not source_path.exists():
        raise FileNotFoundError(f"Base de données introuvable : {source_path}")

    backup_dir = settings.data_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    destination = backup_dir / f"app-{stamp}.db"

    source = sqlite3.connect(source_path)
    target = sqlite3.connect(destination)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()

    keep = 14
    try:
        with SessionLocal() as db:
            keep = max(1, app_settings.get_int(db, "backup_keep", 14))
    except Exception:  # noqa: BLE001 - keep the default
        pass

    backups = sorted(backup_dir.glob("app-*.db"), key=lambda item: item.stat().st_mtime, reverse=True)
    for old in backups[keep:]:
        try:
            old.unlink()
        except OSError:
            logger.warning("Impossible de supprimer l'ancienne sauvegarde %s", old)

    logger.info("Sauvegarde SQLite créée : %s", destination)
    return destination


def cleanup_old_data() -> dict[str, int]:
    with SessionLocal() as db:
        retention = max(7, app_settings.get_int(db, "retention_days", 90))
        cutoff = utc_now().replace(microsecond=0)
        from datetime import timedelta

        threshold = cutoff - timedelta(days=retention)
        notifications = db.execute(
            delete(Notification).where(Notification.created_at < threshold)
        ).rowcount or 0
        scans = db.execute(
            delete(Scan).where(Scan.finished_at.is_not(None), Scan.finished_at < threshold)
        ).rowcount or 0
        db.commit()

    failures = settings.data_dir / "failures"
    removed_files = 0
    if failures.exists():
        file_cutoff = time.time() - 30 * 86400
        for path in failures.glob("*.html"):
            try:
                if path.stat().st_mtime < file_cutoff:
                    path.unlink()
                    removed_files += 1
            except OSError:
                pass

    result = {
        "notifications": int(notifications),
        "scans": int(scans),
        "failure_files": removed_files,
    }
    logger.info("Nettoyage : %s", result)
    return result

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Setting
from app.seed import DEFAULT_SETTINGS


def _coerce_bool(value: str | bool | None, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on", "oui"}


def get_value(db: Session, key: str, default: str | None = None) -> str:
    row = db.get(Setting, key)
    if row is not None:
        return row.value
    if default is not None:
        return default
    return DEFAULT_SETTINGS.get(key, "")


def get_int(db: Session, key: str, default: int = 0) -> int:
    try:
        return int(get_value(db, key, str(default)))
    except (TypeError, ValueError):
        return default


def get_bool(db: Session, key: str, default: bool = False) -> bool:
    return _coerce_bool(get_value(db, key, "true" if default else "false"), default)


def all_values(db: Session) -> dict[str, str]:
    values = dict(DEFAULT_SETTINGS)
    for row in db.scalars(select(Setting)).all():
        values[row.key] = row.value
    return values


def update_values(db: Session, values: dict[str, str]) -> None:
    for key, value in values.items():
        row = db.get(Setting, key)
        if row:
            row.value = str(value)
        else:
            db.add(Setting(key=key, value=str(value)))

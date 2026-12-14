from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from app.config import settings


def tz() -> ZoneInfo:
    return ZoneInfo(settings.timezone)


def local_now() -> datetime:
    return datetime.now(tz())


def local_today() -> date:
    return local_now().date()


def utc_now() -> datetime:
    """Naive UTC timestamp, the format used in the database."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_utc_naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=tz())
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def from_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(tz())


def local_day_bounds(day: date) -> tuple[datetime, datetime]:
    """Return naive UTC bounds for a local calendar day."""
    start = datetime.combine(day, time.min, tzinfo=tz())
    end = start + timedelta(days=1)
    return (
        start.astimezone(timezone.utc).replace(tzinfo=None),
        end.astimezone(timezone.utc).replace(tzinfo=None),
    )


def local_naive(value: datetime | None) -> datetime | None:
    converted = from_utc(value)
    return converted.replace(tzinfo=None) if converted else None


def _strip_accents(value: str) -> str:
    value = value.replace("œ", "oe").replace("Œ", "OE").replace("æ", "ae").replace("Æ", "AE")
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


MONTHS = {
    "janvier": 1, "janv": 1, "jan": 1, "january": 1,
    "fevrier": 2, "fevr": 2, "fev": 2, "february": 2, "feb": 2,
    "mars": 3, "mar": 3, "march": 3,
    "avril": 4, "avr": 4, "apr": 4, "april": 4,
    "mai": 5, "may": 5,
    "juin": 6, "jun": 6, "june": 6,
    "juillet": 7, "juil": 7, "jul": 7, "july": 7,
    "aout": 8, "aou": 8, "aug": 8, "august": 8,
    "septembre": 9, "sept": 9, "sep": 9, "september": 9,
    "octobre": 10, "oct": 10, "october": 10,
    "novembre": 11, "nov": 11, "november": 11,
    "decembre": 12, "dec": 12, "december": 12,
}

_TIME = r"(?:\s*(?:à|a|,)?\s*(\d{1,2})\s*[:hH]\s*(\d{2}))?"
_DATE_DMY = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})" + _TIME, re.IGNORECASE)
_DATE_YMD = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})" + _TIME, re.IGNORECASE)
_DATE_TEXT = re.compile(r"(\d{1,2})\s+([A-Za-zÀ-ÿ.]+)\s+(\d{4})" + _TIME, re.IGNORECASE)


def _build(year: int, month: int, day: int, hour: int, minute: int) -> datetime | None:
    try:
        return datetime(year, month, day, hour, minute, tzinfo=tz())
    except ValueError:
        return None


def parse_portal_datetime(value: str | None) -> Optional[datetime]:
    """Parse the various dates exposed by marchespublics.gov.ma.

    Supported examples:
      * ``Mar 08 Dec 2026 16:08``
      * ``Jeu 30 Dec 2027 10:00``
      * ``08/12/2026 17:04``
      * ``16 déc. 2026 à 12:30``
      * ``2026-12-08 17:04``
    """
    if not value:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()

    match = _DATE_YMD.search(text)
    if match:
        year, month, day = (int(match.group(i)) for i in range(1, 4))
        hour = int(match.group(4) or 0)
        minute = int(match.group(5) or 0)
        return _build(year, month, day, hour, minute)

    match = _DATE_DMY.search(text)
    if match:
        day, month, year = (int(match.group(i)) for i in range(1, 4))
        hour = int(match.group(4) or 0)
        minute = int(match.group(5) or 0)
        return _build(year, month, day, hour, minute)

    match = _DATE_TEXT.search(text)
    if match:
        day = int(match.group(1))
        raw_month = match.group(2).rstrip(".").lower()
        month = MONTHS.get(_strip_accents(raw_month))
        if not month:
            return None
        year = int(match.group(3))
        hour = int(match.group(4) or 0)
        minute = int(match.group(5) or 0)
        return _build(year, month, day, hour, minute)

    return None


def parse_portal_date(value: str | None) -> Optional[date]:
    parsed = parse_portal_datetime(value)
    return parsed.date() if parsed else None


def parse_iso_date(value: str | None) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def format_local(value: datetime | None, fmt: str = "%d/%m/%Y %H:%M") -> str:
    converted = from_utc(value)
    return converted.strftime(fmt) if converted else "—"


def format_local_date(value: datetime | None) -> str:
    return format_local(value, "%d/%m/%Y")


def days_until(value: datetime | None) -> int | None:
    if value is None:
        return None
    deadline_local = from_utc(value)
    if deadline_local is None:
        return None
    delta = deadline_local.date() - local_today()
    return delta.days

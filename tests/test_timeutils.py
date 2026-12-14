from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.timeutils import (
    from_utc,
    local_day_bounds,
    parse_iso_date,
    parse_portal_date,
    parse_portal_datetime,
    to_utc_naive,
    tz,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mar 08 Dec 2026 16:08", datetime(2026, 12, 8, 16, 8)),
        ("Jeu 10 Dec 2026 14:17", datetime(2026, 12, 10, 14, 17)),
        ("08/12/2026 17:04", datetime(2026, 12, 8, 17, 4)),
        ("16 déc. 2026 à 12:30", datetime(2026, 12, 16, 12, 30)),
        ("2026-12-08 17:04", datetime(2026, 12, 8, 17, 4)),
        ("2026-12-08", datetime(2026, 12, 8, 0, 0)),
    ],
)
def test_parse_portal_datetime_formats(text: str, expected: datetime) -> None:
    parsed = parse_portal_datetime(text)
    assert parsed is not None
    assert parsed.replace(tzinfo=None) == expected
    assert parsed.tzinfo is not None


@pytest.mark.parametrize("text", ["", None, "pas une date", "31/02/2026", "2026-13-01"])
def test_parse_portal_datetime_invalid(text: str | None) -> None:
    assert parse_portal_datetime(text) is None


def test_parse_portal_date() -> None:
    assert parse_portal_date("08/12/2026 17:04") == date(2026, 12, 8)
    assert parse_portal_date("n/a") is None


def test_parse_iso_date() -> None:
    assert parse_iso_date("2026-12-08") == date(2026, 12, 8)
    assert parse_iso_date("08/12/2026") is None
    assert parse_iso_date(None) is None


def test_utc_roundtrip_preserves_instant() -> None:
    local = parse_portal_datetime("16 déc. 2026 à 12:30")
    assert local is not None
    stored = to_utc_naive(local)
    assert stored is not None
    assert stored.tzinfo is None
    assert stored == local.astimezone(timezone.utc).replace(tzinfo=None)

    restored = from_utc(stored)
    assert restored is not None
    assert restored == local
    assert restored.tzinfo == tz()


def test_local_day_bounds_are_utc_naive_and_ordered() -> None:
    start, end = local_day_bounds(date(2026, 12, 8))
    assert start.tzinfo is None
    assert end.tzinfo is None
    assert end > start
    assert (end - start).total_seconds() == 24 * 3600

    local_start = from_utc(start)
    assert local_start is not None
    assert local_start.date() == date(2026, 12, 8)
    assert (local_start.hour, local_start.minute, local_start.second) == (0, 0, 0)

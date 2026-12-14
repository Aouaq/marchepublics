from __future__ import annotations

from datetime import date

from app.services.scanner import _initial_backfill_complete, _publication_allowed
from app.timeutils import parse_portal_datetime, to_utc_naive


def test_initial_backfill_completes_only_for_the_full_window() -> None:
    assert _initial_backfill_complete(True, 30, 30, False, []) is True
    assert _initial_backfill_complete(True, 31, 30, False, []) is True

    # A small manual test window must not consume the production backfill.
    assert _initial_backfill_complete(True, 2, 30, False, []) is False
    assert _initial_backfill_complete(True, 30, 30, True, []) is False
    assert _initial_backfill_complete(True, 30, 30, False, ["erreur"]) is False
    assert _initial_backfill_complete(False, 30, 30, False, []) is False


def test_publication_allowed_uses_local_calendar_days() -> None:
    publication = to_utc_naive(parse_portal_datetime("08/12/2026 23:30"))
    assert publication is not None
    assert _publication_allowed(publication, date(2026, 12, 8), date(2026, 12, 8)) is True
    assert _publication_allowed(publication, date(2026, 12, 9), date(2026, 12, 10)) is False
    assert _publication_allowed(None, date(2026, 12, 8), date(2026, 12, 8)) is False

from __future__ import annotations

from app.services.scheduler import scan_hours


def test_scan_hours_cover_window_and_closing_hour() -> None:
    assert scan_hours(8, 23, 2) == [8, 10, 12, 14, 16, 18, 20, 22, 23]
    assert scan_hours(8, 22, 2) == [8, 10, 12, 14, 16, 18, 20, 22]
    assert scan_hours(8, 20, 3) == [8, 11, 14, 17, 20]
    assert scan_hours(8, 23, 6) == [8, 14, 20, 23]


def test_scan_hours_single_hour_window() -> None:
    assert scan_hours(9, 9, 2) == [9]
    assert scan_hours(9, 7, 2) == [9]

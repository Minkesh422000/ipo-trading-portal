"""
tests/test_tracking_window.py — Stop tracking IPOs that are finished or too old.

Rule: stop if ANY of  listed > 4 months ago | status "T3 Hit" | status "SL Hit".
Stopped IPOs are frozen: not scanned, not written back, not in Telegram.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

import ipo_alert
from ipo_alert import _months_before, load_ipo_list, stop_tracking_reason

TODAY = date(2026, 12, 1)


@pytest.mark.parametrize(
    "d,months,expected",
    [
        (date(2026, 12, 1), 4, date(2026, 8, 1)),
        (date(2026, 6, 30), 4, date(2026, 2, 28)),   # clamped to month end
        (date(2027, 2, 15), 4, date(2026, 10, 15)),  # crosses year
        (date(2026, 1, 31), 1, date(2025, 12, 31)),
    ],
)
def test_months_before(d: date, months: int, expected: date) -> None:
    assert _months_before(d, months) == expected


@pytest.mark.parametrize(
    "listing,status,reason",
    [
        (date(2026, 11, 4), "SL Hit", "SL Hit"),                       # young but stopped out
        (date(2026, 10, 1), "T3 Hit", "T3 Hit"),                       # young but done
        (date(2026, 7, 31), "In Trade", "listed > 4 months ago"),      # old, still open
        (date(2026, 8, 1), "In Trade", ""),                            # exactly 4 months → keep
        (date(2026, 9, 23), "Entry Pending", ""),
        (date(2026, 9, 23), "T1 Hit", ""),                             # T1/T2 still tracked
        (date(2026, 9, 23), "", ""),                                   # new row, no status yet
        (date(2026, 9, 23), " SL Hit ", "SL Hit"),                     # whitespace tolerant
    ],
)
def test_stop_tracking_reason(listing: date, status: str, reason: str) -> None:
    assert stop_tracking_reason(listing, status, TODAY) == reason


def test_load_ipo_list_skips_frozen_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _FixedDate(date):
        @classmethod
        def today(cls) -> date:  # type: ignore[override]
            return TODAY

    monkeypatch.setattr(ipo_alert, "date", _FixedDate)
    csv_file = tmp_path / "sheet.csv"
    csv_file.write_text(
        "nse_symbol,name,listing_date,capital_allocated,status\n"
        "CMPDI,CMPDI Ltd.,2026-04-20,10000,T3 Hit\n"         # old + T3   → frozen
        "DHOOTTRANS,Dhoot,2026-07-15,,In Trade\n"            # > 4 months → frozen
        "MKJEWELS,MK Sons,2026-11-04,,SL Hit\n"              # SL         → frozen
        "HEROMOTORS,Hero Motors Ltd.,2026-09-23,5000,Entry Pending\n"
        "SONA,Sonaselection,2026-09-24,,T1 Hit\n"
        "MAHACOAL,Mahanadi,2026-11-27,,Watching\n"
    )
    ipos, capital = load_ipo_list(str(csv_file))
    assert [i["nse_symbol"] for i in ipos] == ["HEROMOTORS", "SONA", "MAHACOAL"]
    assert capital == {"HEROMOTORS": 5000.0, "SONA": 0.0, "MAHACOAL": 0.0}

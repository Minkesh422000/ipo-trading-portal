"""
tests/test_ipo_feed.py — Offline tests for ipo_feed (recorded Chittorgarh fixtures).

Regression guard for BUG-008: Chittorgarh's `mainboard/0` URL silently returned
0 rows from ~Sep 2026, and nothing noticed for two months.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import requests

from ipo_feed import FeedHealth, get_recent_listings, years_in_window
from ipo_feed.chittorgarh import VARIANTS, ChittorgarhProvider, build_url, parse_row
from ipo_feed.health import assess
from ipo_feed.models import FetchResult, IpoListing

FIXTURES = Path(__file__).parent / "fixtures"
AS_OF = date(2026, 12, 1)
WINDOW = (date(2026, 9, 2), AS_OF)


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ipo_feed.chittorgarh.RETRY_BACKOFF_SECONDS", 0)


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


class _Resp:
    def __init__(self, payload: Any, status: int = 200) -> None:
        self._payload = payload
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def json(self) -> Any:
        return self._payload


class FakeSession:
    """Maps a URL-variant name ("mainboard/all", ...) to a fixture payload or exception."""

    def __init__(self, by_variant: dict[str, Any]) -> None:
        self.by_variant = by_variant
        self.calls: list[str] = []

    def get(self, url: str, headers: dict, timeout: int) -> _Resp:
        self.calls.append(url)
        for v in VARIANTS:
            if f"/{v.parameter_id}/{v.sub_parameter_id}?" in url:
                payload = self.by_variant.get(v.name, _load("chittorgarh_empty.json"))
                if isinstance(payload, Exception):
                    raise payload
                return _Resp(payload)
        raise AssertionError(f"unexpected URL {url}")


def _provider(by_variant: dict[str, Any]) -> ChittorgarhProvider:
    return ChittorgarhProvider(session=FakeSession(by_variant))  # type: ignore[arg-type]


# ── URL & parsing ──────────────────────────────────────────────────────────────

def test_primary_url_uses_calendar_year_and_all_sub_parameter() -> None:
    url = build_url(2026, VARIANTS[0])
    assert "/25/1/4/2026/2025-26/0/mainboard/all?search=&v=" in url


def test_parse_row_reads_current_field_names() -> None:
    row = _load("chittorgarh_mainboard_all.json")["reportTableData"][0]
    listing = parse_row(row)
    assert listing is not None
    assert listing.nse_symbol == "MAHACOAL"
    assert listing.listing_date == date(2026, 11, 27)
    assert listing.category == "Mainboard"


def test_parse_row_rejects_rows_without_name_or_date() -> None:
    assert parse_row({"Company": "X Ltd."}) is None
    assert parse_row({"~IL_IPO_Listing_date": "2026-11-27T00:00:00.000Z"}) is None


# ── Year selection (the wrong fiscal-year fix must never come back) ───────────

@pytest.mark.parametrize(
    "start,end,expected",
    [
        (date(2026, 9, 2), date(2026, 12, 1), [2026]),
        (date(2026, 11, 1), date(2027, 1, 15), [2026, 2027]),
        (date(2024, 6, 1), date(2026, 1, 1), [2024, 2025, 2026]),
        (date(2026, 5, 1), date(2026, 4, 1), []),
    ],
)
def test_years_in_window_is_calendar_years(start: date, end: date, expected: list[int]) -> None:
    assert years_in_window(start, end) == expected


# ── Service: happy path, filtering, fallback, health ──────────────────────────

def test_healthy_feed_returns_nse_mainboard_only() -> None:
    provider = _provider({"mainboard/all": _load("chittorgarh_mainboard_all.json")})
    feed = get_recent_listings(*WINDOW, providers=[provider])
    syms = [l.nse_symbol for l in feed.listings]
    assert feed.health is FeedHealth.OK
    assert syms == ["MANIKA", "HEROMOTORS", "JSIPL", "CRYSTALCP", "MAHACOAL"]  # oldest first, ties by symbol
    assert "" not in syms  # BSE-only row (no NSE symbol) dropped
    assert feed.newest is not None and feed.newest.nse_symbol == "MAHACOAL"


def test_legacy_url_breakage_is_reported_as_empty() -> None:
    """Exactly the Sep 2026 failure: every variant answers with zero rows."""
    feed = get_recent_listings(*WINDOW, providers=[_provider({})])
    assert feed.health is FeedHealth.EMPTY
    assert feed.listings == ()
    assert any("0 rows" in m for m in feed.messages)


def test_fallback_variant_filters_sme_and_flags_drift() -> None:
    provider = _provider({"all/all": _load("chittorgarh_all_all.json")})
    feed = get_recent_listings(*WINDOW, providers=[provider])
    syms = {l.nse_symbol for l in feed.listings}
    assert feed.health is FeedHealth.FALLBACK_USED
    assert syms == {"MANIKA", "JSIPL", "HEROMOTORS", "CRYSTALCP", "MAHACOAL"}
    assert "WATRANA" not in syms  # SME filtered locally


def test_network_failure_is_fetch_failed_not_exception() -> None:
    boom = requests.ConnectionError("down")
    provider = _provider({v.name: boom for v in VARIANTS})
    feed = get_recent_listings(*WINDOW, providers=[provider])
    assert feed.health is FeedHealth.FETCH_FAILED
    assert feed.listings == ()


def test_schema_change_is_detected() -> None:
    payload = {"reportTableData": [{"Firm": "A Ltd.", "When": "2026-11-27"}] * 4}
    feed = get_recent_listings(*WINDOW, providers=[_provider({"mainboard/all": payload})])
    assert feed.health is FeedHealth.SCHEMA_CHANGED


def test_stale_feed_is_detected() -> None:
    old = IpoListing(name="Old Ltd.", nse_symbol="OLD", listing_date=date(2026, 10, 1))
    fetch = FetchResult(source="t", year=2026, variant="v", is_primary_variant=True,
                        listings=(old,), raw_count=1)
    health, messages, newest = assess([fetch], [], [old], as_of=AS_OF)
    assert health is FeedHealth.STALE
    assert newest == old
    assert "61 days ago" in messages[0]


def test_dedup_across_providers_first_wins() -> None:
    a = _provider({"mainboard/all": _load("chittorgarh_mainboard_all.json")})
    b = _provider({"mainboard/all": _load("chittorgarh_mainboard_all.json")})
    feed = get_recent_listings(*WINDOW, providers=[a, b])
    syms = [l.nse_symbol for l in feed.listings]
    assert len(syms) == len(set(syms)) == 5


# ── ipo_alert integration helpers ─────────────────────────────────────────────

def test_ipo_alert_feed_messages() -> None:
    import ipo_alert

    ok = get_recent_listings(*WINDOW, providers=[_provider({"mainboard/all": _load("chittorgarh_mainboard_all.json")})])
    bad = get_recent_listings(*WINDOW, providers=[_provider({})])
    assert "✓" in ipo_alert.build_feed_status_line(ok)
    assert "MAHACOAL" in ipo_alert.build_feed_status_line(ok)
    assert "EMPTY" in ipo_alert.build_feed_status_line(bad)
    warning = ipo_alert.build_feed_warning(bad)
    assert warning.startswith("⚠️ <b>IPO feed problem: EMPTY</b>")
    assert len(warning) <= 4096

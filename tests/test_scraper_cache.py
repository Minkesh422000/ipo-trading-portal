"""
tests/test_scraper_cache.py — scraper.py facade cache policy.

  • past years cached forever • current year TTL • empty results never cached
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

import scraper

TODAY = date.today()
LISTING = {"name": "A Ltd.", "nse_symbol": "AAA", "listing_date": TODAY - timedelta(days=5)}


@pytest.fixture()
def conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE scrape_cache (year INTEGER PRIMARY KEY, payload TEXT, scraped_at TEXT)")
    return c


@pytest.fixture()
def calls(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    made: list[int] = []

    def fake_fetch(year: int, session: object = None) -> list[dict]:
        made.append(year)
        return [dict(LISTING)] if year == TODAY.year else []

    monkeypatch.setattr(scraper, "fetch_ipo_listings_for_year", fake_fetch)
    return made


def _age_cache(conn: sqlite3.Connection, year: int, hours: int) -> None:
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    ts = (now_utc - timedelta(hours=hours)).isoformat()
    conn.execute("UPDATE scrape_cache SET scraped_at = ? WHERE year = ?", (ts, year))


def test_current_year_uses_cache_within_ttl(conn: sqlite3.Connection, calls: list[int]) -> None:
    start = date(TODAY.year, 1, 1)
    scraper.fetch_ipo_listings(start, TODAY, conn)
    scraper.fetch_ipo_listings(start, TODAY, conn)
    assert calls == [TODAY.year]


def test_current_year_refetched_after_ttl(conn: sqlite3.Connection, calls: list[int]) -> None:
    start = date(TODAY.year, 1, 1)
    scraper.fetch_ipo_listings(start, TODAY, conn)
    _age_cache(conn, TODAY.year, hours=7)
    result = scraper.fetch_ipo_listings(start, TODAY, conn)
    assert calls == [TODAY.year, TODAY.year]
    assert [r["nse_symbol"] for r in result] == ["AAA"]


def test_empty_year_is_never_cached(conn: sqlite3.Connection, calls: list[int]) -> None:
    past = TODAY.year - 1
    scraper.fetch_ipo_listings(date(past, 1, 1), date(past, 12, 31), conn)
    scraper.fetch_ipo_listings(date(past, 1, 1), date(past, 12, 31), conn)
    assert calls == [past, past]
    assert conn.execute("SELECT COUNT(*) FROM scrape_cache").fetchone()[0] == 0


def test_past_year_cached_indefinitely(conn: sqlite3.Connection, calls: list[int]) -> None:
    past = TODAY.year - 1
    scraper.upsert_scrape_cache(conn, past, [dict(LISTING, listing_date=date(past, 6, 1))])
    _age_cache(conn, past, hours=24 * 400)
    result = scraper.fetch_ipo_listings(date(past, 1, 1), date(past, 12, 31), conn)
    assert calls == []
    assert result[0]["listing_date"] == date(past, 6, 1)

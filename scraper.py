"""
scraper.py — Backward-compatible facade over `ipo_feed`, with a DB cache.

Kept so existing callers (core/strategy_engine.py, core/claude_agent.py,
frontend/server.py, pages/3_Signals.py, pages/6_Backtester.py) keep working
unchanged. All fetching/parsing lives in ipo_feed — do not add Chittorgarh
URLs or parsing here. See docs/IPO_FEED_ARCHITECTURE.md.

Cache policy (scrape_cache table, keyed by calendar year):
  • past years    — cached indefinitely (history doesn't change)
  • current year  — refetched when older than CURRENT_YEAR_TTL
  • empty results — never cached (an empty reply usually means the source broke)
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import requests

try:
    from core.db import get_scrape_cache_entry, upsert_scrape_cache
except ImportError:
    from db import get_scrape_cache_entry, upsert_scrape_cache

from ipo_feed import FeedError, fetch_year
from ipo_feed.chittorgarh import ChittorgarhProvider, parse_listing_date

CURRENT_YEAR_TTL = timedelta(hours=6)

# Legacy name — pages/6_Backtester.py catches ScraperError
ScraperError = FeedError


def fetch_ipo_listings_for_year(year: int, session: Optional[requests.Session] = None) -> list[dict]:
    """All IPO listings for calendar `year` as legacy dicts. Raises ScraperError if every source fails."""
    providers = [ChittorgarhProvider(session=session)] if session else None
    result = fetch_year(year, providers)
    if result.errors and not result.fetches:
        raise ScraperError("; ".join(result.errors))
    return [l.to_dict() for l in result.listings]


def _cache_is_fresh(year: int, scraped_at: Optional[str], today: date) -> bool:
    if year < today.year:
        return True
    if not scraped_at:
        return False
    try:
        # scraped_at is stored as naive UTC (core/db.upsert_scrape_cache)
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        age = now_utc - datetime.fromisoformat(scraped_at.replace("Z", "")).replace(tzinfo=None)
    except ValueError:
        return False
    return age < CURRENT_YEAR_TTL


def _load_cached(conn: sqlite3.Connection, year: int, today: date) -> Optional[list[dict]]:
    entry = get_scrape_cache_entry(conn, year)
    if entry is None:
        return None
    payload, scraped_at = entry
    if not payload or not _cache_is_fresh(year, scraped_at, today):
        return None
    ipos = []
    for item in payload:
        item = dict(item)
        if isinstance(item.get("listing_date"), str):
            item["listing_date"] = parse_listing_date(item["listing_date"])
        ipos.append(item)
    return ipos


def fetch_ipo_listings(
    from_date: date,
    to_date: date,
    conn: sqlite3.Connection,
    force_refresh: bool = False,
) -> list[dict]:
    """IPO listings in [from_date, to_date], oldest first (calendar-year fetches, cached)."""
    today = date.today()
    session = requests.Session()
    all_ipos: list[dict] = []

    for year in range(from_date.year, to_date.year + 1):
        cached = None if force_refresh else _load_cached(conn, year, today)
        if cached is not None:
            ipos = cached
        else:
            ipos = fetch_ipo_listings_for_year(year, session)
            if ipos:
                upsert_scrape_cache(conn, year, ipos)
            else:
                print(f"[SCRAPER] WARNING: 0 listings for {year} — not caching")
        all_ipos.extend(ipos)

    filtered = [
        ipo for ipo in all_ipos
        if ipo.get("listing_date") and from_date <= ipo["listing_date"] <= to_date
    ]
    filtered.sort(key=lambda x: x["listing_date"])
    return filtered

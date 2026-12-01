"""
ipo_feed/service.py — Single source of truth for "which IPOs listed when".

All callers (ipo_alert.py, scraper.py shim → portal / Streamlit) go through
here. Year selection, merging, de-duplication, filtering and health checks
live in one place so a fix is never applied in one copy and missed in another.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from ipo_feed.base import FeedError, IpoProvider
from ipo_feed.chittorgarh import ChittorgarhProvider
from ipo_feed.health import FeedResult, assess
from ipo_feed.models import FetchResult, IpoListing


def default_providers() -> list[IpoProvider]:
    """Providers in priority order. Append a second source here for redundancy."""
    return [ChittorgarhProvider()]


def years_in_window(from_date: date, to_date: date) -> list[int]:
    """Calendar years covered by [from_date, to_date] — the API's `year` is calendar, not fiscal."""
    if to_date < from_date:
        return []
    return list(range(from_date.year, to_date.year + 1))


@dataclass(frozen=True)
class YearFetch:
    year: int
    listings: tuple[IpoListing, ...]
    fetches: tuple[FetchResult, ...]
    errors: tuple[str, ...]


def _dedup_key(listing: IpoListing) -> str:
    return listing.nse_symbol or f"{listing.name.lower()}|{listing.listing_date.isoformat()}"


def merge_listings(groups: list[tuple[IpoListing, ...]]) -> list[IpoListing]:
    """Merge listings from several providers/years; first occurrence of a symbol wins."""
    seen: dict[str, IpoListing] = {}
    for group in groups:
        for listing in group:
            seen.setdefault(_dedup_key(listing), listing)
    return sorted(seen.values(), key=lambda l: (l.listing_date, l.nse_symbol, l.name))


def fetch_year(year: int, providers: list[IpoProvider] | None = None) -> YearFetch:
    """Fetch one calendar year from every provider and merge. Never raises FeedError."""
    fetches: list[FetchResult] = []
    errors: list[str] = []
    for provider in providers or default_providers():
        try:
            fetches.append(provider.fetch_year(year))
        except FeedError as exc:
            errors.append(f"{provider.name} {year}: {exc}")
            print(f"[FEED] ERROR {provider.name} {year}: {exc}")
    listings = merge_listings([f.listings for f in fetches])
    return YearFetch(year, tuple(listings), tuple(fetches), tuple(errors))


def build_result(
    year_fetches: list[YearFetch],
    from_date: date,
    to_date: date,
    nse_mainboard_only: bool = True,
) -> FeedResult:
    """Combine per-year fetches into a filtered, health-checked FeedResult."""
    all_listings = merge_listings([y.listings for y in year_fetches])
    fetches = [f for y in year_fetches for f in y.fetches]
    errors = [e for y in year_fetches for e in y.errors]
    health, messages, newest = assess(fetches, errors, all_listings, as_of=to_date)

    in_window = [
        l for l in all_listings
        if from_date <= l.listing_date <= to_date and (l.is_nse_mainboard or not nse_mainboard_only)
    ]
    for msg in messages:
        print(f"[FEED] {health.value}: {msg}")
    return FeedResult(
        listings=tuple(in_window),
        health=health,
        messages=tuple(messages),
        newest=newest,
        sources=tuple(sorted({f.source for f in fetches})),
    )


def get_recent_listings(
    from_date: date,
    to_date: date,
    providers: list[IpoProvider] | None = None,
    nse_mainboard_only: bool = True,
) -> FeedResult:
    """IPOs listed in [from_date, to_date], oldest first, with a health verdict."""
    providers = providers or default_providers()
    year_fetches = [fetch_year(y, providers) for y in years_in_window(from_date, to_date)]
    return build_result(year_fetches, from_date, to_date, nse_mainboard_only)

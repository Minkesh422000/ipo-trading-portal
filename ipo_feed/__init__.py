"""
ipo_feed — IPO listing data, fetched from external sources with health checks.

Public API:
    get_recent_listings(from_date, to_date) -> FeedResult
    FeedResult.listings / .health / .messages / .newest
    FeedHealth, IpoListing, FeedError

Design notes and the "source changed again" runbook: docs/IPO_FEED_ARCHITECTURE.md
"""
from __future__ import annotations

from ipo_feed.base import FeedError, IpoProvider
from ipo_feed.health import FeedHealth, FeedResult
from ipo_feed.models import FetchResult, IpoListing
from ipo_feed.service import fetch_year, get_recent_listings, years_in_window

__all__ = [
    "FeedError",
    "FeedHealth",
    "FeedResult",
    "FetchResult",
    "IpoListing",
    "IpoProvider",
    "fetch_year",
    "get_recent_listings",
    "years_in_window",
]

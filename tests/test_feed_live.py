"""
tests/test_feed_live.py — LIVE smoke test against the real Chittorgarh API.

Skipped by default. Run with:  pytest -m live
Runs weekly in .github/workflows/feed_health.yml so a source-format change
fails CI (and emails the repo owner) instead of silently starving the sheet.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from ipo_feed import FeedHealth, get_recent_listings
from ipo_feed.chittorgarh import VARIANTS, ChittorgarhProvider

pytestmark = pytest.mark.live


def test_primary_endpoint_returns_current_listings() -> None:
    today = date.today()
    # Only the primary variant: if Chittorgarh changes the URL again, this fails
    # even though production would keep working via a fallback.
    provider = ChittorgarhProvider(variants=VARIANTS[:1])
    feed = get_recent_listings(today - timedelta(days=120), today, providers=[provider])
    assert feed.health is FeedHealth.OK, feed.messages
    assert len(feed.listings) > 0
    assert all(l.nse_symbol for l in feed.listings)


def test_full_feed_is_healthy() -> None:
    today = date.today()
    feed = get_recent_listings(today - timedelta(days=90), today)
    assert feed.health is FeedHealth.OK, feed.messages

"""
ipo_feed/base.py — Provider contract.

To add a new IPO data source, implement `IpoProvider` and append an instance to
`ipo_feed.service.default_providers()`. Nothing else needs to change.
"""
from __future__ import annotations

from typing import Protocol

from ipo_feed.models import FetchResult


class FeedError(Exception):
    """Raised when a provider cannot fetch data at all (network, HTTP, non-JSON)."""


class IpoProvider(Protocol):
    name: str

    def fetch_year(self, year: int) -> FetchResult:
        """Return every IPO listed in calendar `year`. Raise FeedError on transport failure."""
        ...

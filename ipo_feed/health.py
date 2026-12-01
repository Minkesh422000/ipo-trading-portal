"""
ipo_feed/health.py — Decide whether the IPO feed can be trusted.

The Sep–Dec 2026 outage happened because an empty API reply was treated as
"no new IPOs". Every fetch now produces an explicit verdict that callers must
surface (Telegram warning, EOD summary line, CI check).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum

from ipo_feed.models import FetchResult, IpoListing

# Longest real gap between mainboard listings in 2026 data was 21 days
# (5 Nov → 26 Nov). 30 days avoids false alarms while still catching outages.
STALE_AFTER_DAYS = 30

# Above this share of malformed rows we assume the response schema changed.
MAX_INVALID_RATIO = 0.5


class FeedHealth(str, Enum):
    # Ordered from most to least severe — the first problem found wins.
    FETCH_FAILED = "FETCH_FAILED"        # every provider raised (network / HTTP)
    EMPTY = "EMPTY"                      # providers answered but returned zero rows
    SCHEMA_CHANGED = "SCHEMA_CHANGED"    # rows came back but required fields are missing
    STALE = "STALE"                      # newest listing is suspiciously old
    FALLBACK_USED = "FALLBACK_USED"      # data OK, but only via a fallback endpoint
    OK = "OK"


_SEVERITY = list(FeedHealth)


@dataclass(frozen=True)
class FeedResult:
    listings: tuple[IpoListing, ...]
    health: FeedHealth
    messages: tuple[str, ...] = ()
    newest: IpoListing | None = None          # newest listing seen (before window filter)
    sources: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return self.health is FeedHealth.OK


def _worst(found: list[FeedHealth]) -> FeedHealth:
    return min(found, key=_SEVERITY.index) if found else FeedHealth.OK


def _schema_problems(fetches: list[FetchResult]) -> list[str]:
    problems = []
    for f in fetches:
        if f.raw_count and not f.symbol_field_present:
            problems.append(f"{f.source} {f.year}: no NSE-symbol field in any row")
        elif f.raw_count and f.invalid_count / f.raw_count > MAX_INVALID_RATIO:
            problems.append(
                f"{f.source} {f.year}: {f.invalid_count}/{f.raw_count} rows missing name/listing date"
            )
    return problems


def assess(
    fetches: list[FetchResult],
    errors: list[str],
    all_listings: list[IpoListing],
    as_of: date,
) -> tuple[FeedHealth, list[str], IpoListing | None]:
    """Return (worst health, human-readable messages, newest listing) for a fetch run."""
    found: list[FeedHealth] = []
    messages: list[str] = list(errors)

    if errors and not fetches:
        found.append(FeedHealth.FETCH_FAILED)

    if fetches and sum(f.raw_count for f in fetches) == 0:
        found.append(FeedHealth.EMPTY)
        tried = ", ".join(sorted({f"{f.source} {f.year}" for f in fetches}))
        messages.append(f"0 rows returned ({tried}) — source format may have changed")

    schema = _schema_problems(fetches)
    if schema:
        found.append(FeedHealth.SCHEMA_CHANGED)
        messages.extend(schema)

    past = [l for l in all_listings if l.listing_date <= as_of]
    newest = max(past, key=lambda l: l.listing_date) if past else None
    if newest and (as_of - newest.listing_date).days > STALE_AFTER_DAYS:
        found.append(FeedHealth.STALE)
        messages.append(
            f"newest listing is {newest.nse_symbol or newest.name} on {newest.listing_date} "
            f"({(as_of - newest.listing_date).days} days ago)"
        )

    fallbacks = [f for f in fetches if f.raw_count and not f.is_primary_variant]
    if fallbacks:
        found.append(FeedHealth.FALLBACK_USED)
        messages.extend(
            f"{f.source} {f.year}: primary endpoint returned nothing, used fallback '{f.variant}'"
            for f in fallbacks
        )

    return _worst(found), messages, newest

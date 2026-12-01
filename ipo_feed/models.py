"""
ipo_feed/models.py — Provider-neutral data types for IPO listings.

Every provider converts its raw response into `IpoListing` objects, so callers
never depend on a specific source's field names.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date


@dataclass(frozen=True)
class IpoListing:
    """One IPO that has listed (or is scheduled to list) on an exchange."""

    name: str
    nse_symbol: str
    listing_date: date
    listing_at: str = ""      # e.g. "BSE, NSE" | "NSE SME" | "BSE"
    category: str = ""        # e.g. "Mainboard" | "SME" ("" if source doesn't say)
    isin: str = ""
    bse_code: str = ""

    @property
    def is_sme(self) -> bool:
        return self.category.strip().lower() == "sme" or "SME" in self.listing_at.upper()

    @property
    def is_nse_mainboard(self) -> bool:
        """True for mainboard IPOs that trade on NSE (what the alert pipeline tracks)."""
        return bool(self.nse_symbol) and not self.is_sme

    def to_dict(self) -> dict:
        """Legacy dict shape used by scraper.py callers (listing_date stays a `date`)."""
        return asdict(self)


@dataclass(frozen=True)
class FetchResult:
    """What one provider returned for one calendar year."""

    source: str                              # provider name, e.g. "chittorgarh"
    year: int
    variant: str                             # which endpoint variant produced the rows
    is_primary_variant: bool                 # False ⇒ primary endpoint is broken/stale
    listings: tuple[IpoListing, ...] = ()
    raw_count: int = 0                       # rows in the response before validation
    invalid_count: int = 0                   # rows missing required fields
    symbol_field_present: bool = True        # at least one row carried an NSE-symbol key
    notes: tuple[str, ...] = field(default_factory=tuple)

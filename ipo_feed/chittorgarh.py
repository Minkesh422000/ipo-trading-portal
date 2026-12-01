"""
ipo_feed/chittorgarh.py — Chittorgarh "IPO listing" report (report id 25).

URL anatomy (from chittorgarh.com's own Next.js bundle):
    https://webnodejs.chittorgarh.com/cloud/report/data-read/
        {report_id}/{page}/{month}/{year}/{fy}/{sort}/{parameter_id}/{sub_parameter_id}
        ?search=&v={version}

    year  — CALENDAR year (year=2026 → listings Jan–Dec 2026). NOT fiscal.
    fy    — ignored by this report (verified identical rows for 2025-26 / 2026-27).
    parameter_id / sub_parameter_id — segment filters. Around late Sep 2026 the
            site changed sub_parameter_id from "0" to "all"; "mainboard/0" now
            returns zero rows. See docs/IPO_FEED_ARCHITECTURE.md.

Never build Chittorgarh URLs anywhere else in the codebase.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import requests

from ipo_feed.base import FeedError
from ipo_feed.models import FetchResult, IpoListing

# ── Endpoint config — update here (and in the doc) when Chittorgarh changes ───
BASE_URL = "https://webnodejs.chittorgarh.com/cloud/report/data-read"
REPORT_ID = 25
PAGE = 1
MONTH = 4            # ignored for yearly reports; any 1-12 works
SORT = "0"
API_VERSION = "03-03"
TIMEOUT_SECONDS = 20
RETRY_BACKOFF_SECONDS = 2.0

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Referer": "https://www.chittorgarh.com/",
    "Origin": "https://www.chittorgarh.com",
    "Accept": "application/json, text/plain, */*",
}

# Response field names (current name first, older aliases after)
F_NAME = ("Company",)
F_SYMBOL = ("NSE Symbol", "~nse_symbol")
F_LISTING_DATE = ("~IL_IPO_Listing_date", "Listing Date")
F_LISTING_AT = ("Listing At",)
F_CATEGORY = ("Issue Category",)
F_ISIN = ("ISIN", "~isin")
F_BSE_CODE = ("BSE Scrip Code", "~bse_script_code")


@dataclass(frozen=True)
class UrlVariant:
    name: str
    parameter_id: str
    sub_parameter_id: str
    mainboard_filter_locally: bool = False


# Tried in order until one returns rows. Only the first counts as "primary";
# using any other raises FeedHealth.FALLBACK_USED so we notice the drift.
VARIANTS: tuple[UrlVariant, ...] = (
    UrlVariant("mainboard/all", "mainboard", "all"),
    UrlVariant("all/all", "all", "all", mainboard_filter_locally=True),
    UrlVariant("mainboard/0 (legacy)", "mainboard", "0"),
)


def fy_string(year: int) -> str:
    """Financial-year label the URL expects, e.g. 2026 → '2025-26' (value is ignored by the API)."""
    return f"{year - 1}-{year % 100:02d}"


def build_url(year: int, variant: UrlVariant) -> str:
    return (
        f"{BASE_URL}/{REPORT_ID}/{PAGE}/{MONTH}/{year}/{fy_string(year)}/{SORT}"
        f"/{variant.parameter_id}/{variant.sub_parameter_id}?search=&v={API_VERSION}"
    )


def _first(row: dict, keys: tuple[str, ...]) -> str:
    for k in keys:
        v = row.get(k)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def parse_listing_date(raw: str) -> date | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(raw[:11].strip(), fmt).date()
        except ValueError:
            continue
    return None


def parse_row(row: dict) -> IpoListing | None:
    """Convert one raw row into an IpoListing, or None if required fields are missing."""
    name = _first(row, F_NAME)
    listing_date = parse_listing_date(_first(row, F_LISTING_DATE))
    if not name or not listing_date:
        return None
    return IpoListing(
        name=name,
        nse_symbol=_first(row, F_SYMBOL).upper(),
        listing_date=listing_date,
        listing_at=_first(row, F_LISTING_AT),
        category=_first(row, F_CATEGORY),
        isin=_first(row, F_ISIN),
        bse_code=_first(row, F_BSE_CODE),
    )


def extract_rows(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("reportTableData", "data", "report", "records"):
            rows = payload.get(key)
            if isinstance(rows, list):
                return rows
    return []


class ChittorgarhProvider:
    name = "chittorgarh"

    def __init__(
        self,
        session: requests.Session | None = None,
        variants: tuple[UrlVariant, ...] = VARIANTS,
    ) -> None:
        self._session = session or requests.Session()
        self._variants = variants

    # ── HTTP ──────────────────────────────────────────────────────────────────
    def _get_json(self, url: str) -> Any:
        """GET with one retry on timeout / connection error / 5xx."""
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                resp = self._session.get(url, headers=HEADERS, timeout=TIMEOUT_SECONDS)
                if resp.status_code >= 500:
                    raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
                resp.raise_for_status()
                return resp.json()
            except ValueError as exc:  # JSON decode error
                raise FeedError(f"Non-JSON response from {url}") from exc
            except (requests.Timeout, requests.ConnectionError, requests.HTTPError) as exc:
                last_exc = exc
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status is not None and status < 500:
                    break  # 4xx won't fix itself
                if attempt == 0:
                    time.sleep(RETRY_BACKOFF_SECONDS)
        raise FeedError(f"Failed to fetch {url}: {last_exc}") from last_exc

    # ── Parsing ───────────────────────────────────────────────────────────────
    def _to_result(self, year: int, idx: int, variant: UrlVariant, rows: list[dict]) -> FetchResult:
        listings = []
        invalid = 0
        for row in rows:
            parsed = parse_row(row) if isinstance(row, dict) else None
            if parsed is None:
                invalid += 1
                continue
            if variant.mainboard_filter_locally and parsed.is_sme:
                continue
            listings.append(parsed)
        symbol_present = any(isinstance(r, dict) and any(k in r for k in F_SYMBOL) for r in rows)
        return FetchResult(
            source=self.name,
            year=year,
            variant=variant.name,
            is_primary_variant=(idx == 0),
            listings=tuple(listings),
            raw_count=len(rows),
            invalid_count=invalid,
            symbol_field_present=symbol_present or not rows,
        )

    # ── Public ────────────────────────────────────────────────────────────────
    def fetch_year(self, year: int) -> FetchResult:
        """Try each URL variant in order; return the first that yields valid listings."""
        best_empty: FetchResult | None = None
        errors: list[str] = []
        for idx, variant in enumerate(self._variants):
            try:
                rows = extract_rows(self._get_json(build_url(year, variant)))
            except FeedError as exc:
                errors.append(f"{variant.name}: {exc}")
                continue
            result = self._to_result(year, idx, variant, rows)
            if result.listings:
                if idx > 0:
                    print(f"[CHITTORGARH] WARNING: primary variant empty for {year}; used '{variant.name}'")
                return result
            # Keep the most informative non-yielding response (rows present but unparsable > empty)
            if best_empty is None or result.raw_count > best_empty.raw_count:
                best_empty = result

        if best_empty is None:
            raise FeedError(f"chittorgarh {year}: every variant failed — " + "; ".join(errors))
        print(f"[CHITTORGARH] WARNING: 0 usable rows for {year} from any variant")
        return best_empty

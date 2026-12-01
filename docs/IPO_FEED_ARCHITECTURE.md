# IPO Feed Architecture

> Read this before touching anything that fetches IPO listings.
> Rule: **Chittorgarh URLs and response parsing live only in `ipo_feed/`.**

## 1. Purpose and data flow

The IPO feed answers one question: *which NSE mainboard IPOs listed between date A and date B?*
Everything downstream (the Google Sheet, Telegram alerts, the portal and the Streamlit pages) depends on that answer.

```
                       ┌──────────────────────── ipo_feed/ ────────────────────────┐
 Chittorgarh API ───►  │ chittorgarh.py        service.py            health.py      │
 (webnodejs…/25/…)     │ ChittorgarhProvider ─► get_recent_listings ─► assess()      │
 [future provider] ──► │  (URL variants,        (calendar years,      (OK / EMPTY /  │
                       │   schema checks,        merge + dedup,        STALE / …)    │
                       │   retry)                NSE-mainboard filter)               │
                       └───────────────┬─────────────────────────────┬──────────────┘
                                       │ FeedResult                  │
                     ┌─────────────────┴──────────┐        ┌─────────┴──────────────────┐
                     │ ipo_alert.py (GitHub cron) │        │ scraper.py (facade + cache) │
                     │ • ⚠️ Telegram if not OK     │        │ • core/strategy_engine.py   │
                     │ • append new rows to Sheet │        │ • frontend/server.py        │
                     │ • "📡 Feed:" line in EOD   │        │ • pages/3_Signals.py, 6_…   │
                     └────────────────────────────┘        └────────────────────────────┘
```

| File | Responsibility |
|---|---|
| `ipo_feed/models.py` | `IpoListing` (provider-neutral record), `FetchResult` (one provider × one year) |
| `ipo_feed/base.py` | `IpoProvider` protocol, `FeedError` |
| `ipo_feed/chittorgarh.py` | Endpoint config, URL variants, parsing, schema counters, retry |
| `ipo_feed/service.py` | Year selection, merge/dedup across providers, filtering, `FeedResult` |
| `ipo_feed/health.py` | Health verdict and human-readable messages |
| `scraper.py` | Backward-compatible dict API and DB cache (`scrape_cache`) for portal/Streamlit |
| `ipo_alert.py` | Consumer: warns on bad health, syncs the sheet, reports feed status daily |

## 2. Chittorgarh API contract

Report 25 ("IPO listing date / status"):

```
https://webnodejs.chittorgarh.com/cloud/report/data-read/
   {report_id}/{page}/{month}/{year}/{fy}/{sort}/{parameter_id}/{sub_parameter_id}?search=&v={version}
   e.g. …/25/1/4/2026/2025-26/0/mainboard/all?search=&v=03-03
```

| Segment | Meaning | Notes |
|---|---|---|
| `report_id` | `25` | listing report |
| `page` | `1` | one page holds the full year (~110 mainboard rows) |
| `month` | any `1-12` | ignored for yearly reports |
| `year` | **calendar year** | `2026` → listings Jan–Dec 2026. **Not fiscal.** `2027` in Dec 2026 → 0 rows |
| `fy` | e.g. `2025-26` | ignored (identical rows for `2025-26` and `2026-27`) |
| `sort` | `0` | default sort |
| `parameter_id` | `mainboard` \| `all` | segment filter |
| `sub_parameter_id` | `all` | **was `0` until ~Sep 2026; `0` now returns 0 rows** |
| `v` | e.g. `03-03` | cache-buster, value not enforced |

**URL variants**, tried in order (`ipo_feed/chittorgarh.py: VARIANTS`):

1. `mainboard/all`: primary.
2. `all/all`: includes SME, filtered locally (`Issue Category == "SME"` or `"SME"` in `Listing At`).
3. `mainboard/0`: legacy format, in case they revert.

**Required response fields**: rows are taken from `reportTableData`.

| Field | Required | Aliases |
|---|---|---|
| `Company` | yes | — |
| `~IL_IPO_Listing_date` | yes | `Listing Date` (`27-Nov-2026`) |
| `NSE Symbol` | key must exist in at least one row | `~nse_symbol` |
| `Listing At`, `Issue Category`, `ISIN`, `BSE Scrip Code` | no | `~isin`, `~bse_script_code` |

Rows with an empty NSE symbol (BSE-only listings) are dropped by the alert pipeline.

## 3. Health states

Every fetch returns a `FeedResult.health`. The most severe problem wins:

| State | Trigger | Effect |
|---|---|---|
| `FETCH_FAILED` | every provider raised (network, HTTP, non-JSON) after one retry | Telegram ⚠️, no rows added |
| `EMPTY` | providers answered but returned **0 rows** for the whole window | Telegram ⚠️ (the Sep 2026 failure mode) |
| `SCHEMA_CHANGED` | no NSE-symbol key in any row, or >50% of rows missing name/date | Telegram ⚠️ |
| `STALE` | newest listing older than **30 days** (longest real 2026 gap: 21 days) | Telegram ⚠️ |
| `FALLBACK_USED` | data OK, but only via a non-primary URL variant | Telegram ⚠️, rows still added |
| `OK` | none of the above | EOD summary shows `📡 Feed: ✓ newest MAHACOAL 27 Nov (chittorgarh)` |

The daily EOD summary always includes the `📡 Feed:` line, so a problem is visible every day, not only when an alert fires.

**Known edge case:** a window that covers only the first days of January can legitimately return `EMPTY`. The pipeline's 90-day window always includes the previous year, so this doesn't affect alerts.

## 4. Caching policy (`scraper.py` → `scrape_cache` table)

| Data | Policy | Why |
|---|---|---|
| Past calendar years | cached indefinitely | history doesn't change |
| Current calendar year | refetched after **6 h** (`CURRENT_YEAR_TTL`) | new listings appear weekly |
| Empty result | **never cached** | empty usually means the source broke; caching it froze the portal |

`force_refresh=True` (Backtester page) bypasses the cache. `ipo_alert.py` doesn't use the cache.

## 5. Runbook: "Chittorgarh changed again"

Symptoms: a Telegram `⚠️ IPO feed problem`, the `IPO Feed Health` workflow going red, or the EOD line showing a non-✓ state.

1. Open https://www.chittorgarh.com/report/ipo-listing-date-check-status-price-bse-nse/25/all/all/ (the current report page as of Dec 2026; the older `…/ipo-listing-day-gain-report-mainboard/25/` URL also still loads it).
2. View the page source and search for `"financialYear"`. The embedded JSON shows the values the site uses now: `currentYear`, `financialYear`, `parameter_id`, `sub_parameter_id`, and `"version"`.
3. If the URL shape changed, look in the site JS for `cloud/report/data-read/` to see the segment order.
4. Update the constants and/or `VARIANTS` in `ipo_feed/chittorgarh.py`. If field names changed, update the `F_*` tuples (keep old names as aliases).
5. Refresh fixtures if needed (`tests/fixtures/chittorgarh_*.json`), then run:
   ```bash
   pytest                       # offline
   pytest -m live               # real API
   ```
6. Update section 2 of this doc, then run `gh workflow run ipo_alerts.yml`. The 90-day window backfills any missed IPOs automatically.

## 6. Adding a second provider

1. Create `ipo_feed/<name>.py` with a class that has `name: str` and `fetch_year(year) -> FetchResult`. Raise `FeedError` on transport failure. Report `raw_count`, `invalid_count` and `is_primary_variant` honestly so health checks work.
2. Append it to `default_providers()` in `ipo_feed/service.py`. The earlier provider wins on duplicate symbols.
3. Add recorded fixtures and offline tests, plus a live test if the source is public.

Callers don't change.

## 7. Writing to the Google Sheet (`sheet_rows.py`)

- **Columns come from the header titles in row 1**, never fixed positions. `nse_symbol` is required, and `name`, `listing_date` and `status` are written only if their title exists. Titles are matched case- and space-insensitively (`NSE Symbol` = `nse_symbol`).
- **New rows start right after the last row with an `nse_symbol`**. A target cell that isn't empty aborts the write, so existing data is never overwritten.
- After writing, the sheet is **re-read to verify** each symbol is in the `nse_symbol` column. If not, the run sends a Telegram alert.
- Never use `ws.append_row()`, which caused BUG-009.

**One-time backfill.** Use Actions → *IPO Breakout WhatsApp Alerts* → Run workflow:
1. Run with `task=backfill-dry-run`, `days_back=90`, `start_row=0`, where 0 means the next free row. It prints every cell it would write.
2. Run with `task=backfill-apply` to write and verify.
3. Run with `task=scan` to calculate the statuses and prices for the new rows.

## 8. Incident history

**BUG-008 (Sep–Dec 2026): IPO sync silently stopped after MANIKA (listed 21 Sep 2026).**
Chittorgarh changed `sub_parameter_id` from `0` to `all`. The old URL returned `200 OK` with zero rows, the code treated that as "no new IPOs", and about 36 mainboard IPOs (HEROMOTORS … MAHACOAL) were never added.

A first attempted fix (`72c4602`) wrongly assumed `year` was fiscal and would have stayed broken. It has been reverted.

The fix introduced this `ipo_feed/` package, with health checks, fallback variants, a cache TTL and a weekly live CI check. Details are in `BUGLOG.md` under BUG-008.

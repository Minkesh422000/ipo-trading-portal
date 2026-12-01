# Bug & Fix Log — IPO Trading Portal

Running log of all bugs found and fixed. Newest first.

---

## 2026-05-05

### BUG-004 — Strategies page: form crashes on new strategy (no prior assignment)
**File:** `pages/5_Strategies.py` line 130
**Error:** `AttributeError` — `cap_val = existing.get("capital_alloc")` called when `existing = None`
**Root cause:** When creating a brand new strategy, no assignment record exists. `existing` is `None` but `.get()` was called on it without a None guard.
**Fix:** `cap_val = (existing.get("capital_alloc") if existing else None) or 1_000_000.0`

### BUG-005 — Strategies page: `st.session_state` writes inside `st.form` (Streamlit anti-pattern)
**File:** `pages/5_Strategies.py`
**Error:** "Missing Submit Button" warning + form not saving
**Root cause:** Writing to `st.session_state` directly inside a `st.form` block is not allowed in Streamlit. Widget values must be read from their return values, not via session state.
**Fix:** Rewrote the entire assignment form — widgets captured into a local `rows = []` list inside the loop. Values used directly in the `st.form_submit_button` handler. No session_state writes inside form.

### BUG-006 — `upsert_strategy_assignment` silently dropping `auto_execute` column
**File:** `core/db.py`
**Error:** Auto-execute toggle saved in UI but never persisted to DB
**Root cause:** The SQL `INSERT OR REPLACE` explicitly listed only 5 columns `(strategy_id, account_id, risk_pct, capital_alloc, is_active)` — `auto_execute` was passed in the dict but ignored by SQLite named params when column not listed.
**Fix:** Added `auto_execute` to the column list and VALUES clause.

---

## 2026-05-04 — IPO Swing Bot Implementation

### CHANGE-001 — Strategy: observation window changed to calendar-week based
**File:** `strategies/ipo_breakout.py`
**Before:** Fixed 10 trading bars (`lookback_bars=10`)
**After:** Calendar-week logic — listing week + next full week. e.g. listed Wednesday → obs ends following Friday. Implemented via `_obs_window_end(listing_date)`.

### CHANGE-002 — Strategy: 2WH/2WL now uses bar highs/lows (not closes)
**File:** `strategies/ipo_breakout.py`
**Before:** `two_week_high = max(b["close"] for b in obs_bars)`
**After:** `two_week_high = max(b["high"] for b in obs_bars)` / `two_week_low = min(b["low"] for b in obs_bars)`
**Reason:** Standard swing trading definition uses bar highs/lows, not closes.

### CHANGE-003 — Strategy: SL fixed to obs window low (not pre-signal low)
**File:** `strategies/ipo_breakout.py`
**Before:** `sl_price = min(b["low"] for b in bars[:signal_bar_idx + 1])` — kept expanding as signal moved forward
**After:** `sl_price = min(b["low"] for b in obs_bars)` — fixed to the 2-week observation window only

### CHANGE-004 — Strategy: entry changed from market order to LIMIT at 2WH
**File:** `strategies/ipo_breakout.py`
**Before:** `entry_price = bars[signal_bar_idx + 1]["open"]` — next day's open (market order)
**After:** `entry_price = two_week_high` — LIMIT order placed at the breakout level

### BUG-001 — Telegram: `send_bot_startup_alert` crashed without `pytz`
**File:** `core/notifier.py`
**Error:** `ModuleNotFoundError: No module named 'pytz'`
**Fix:** Added `pytz>=2024.1` to `requirements.txt`

### BUG-002 — `is_token_valid()` called with wrong arguments in scheduler
**File:** `core/scheduler.py`
**Error:** `TypeError: is_token_valid() takes 1 positional argument but 2 were given`
**Fix:** Corrected call signature — `KiteManager.is_token_valid(account_id)` not `(account_id, conn)`

### BUG-003 — DB: `get_active_signals` tuple unpacking error with SQLite named params
**File:** `core/db.py`
**Error:** SQLite `IN (?)` with tuple of status values
**Fix:** Used `placeholders = ",".join("?" for _ in active_statuses)` and unpacked tuple correctly with `(*active_statuses, account_id)`

---

### BUG-007 — Supabase: `auto_execute` column missing in cloud DB
**File:** `core/db.py` → `upsert_strategy_assignment()`
**Error:** `postgrest.exceptions.APIError` — column `auto_execute` does not exist in Supabase `strategy_assignments` table
**Root cause:** New columns were added via SQLite `ALTER TABLE` migrations locally, but Supabase schema must be updated manually via SQL Editor. The `_run_migrations()` function only applies to SQLite mode.
**Fix (code):** Added try/except fallback in `upsert_strategy_assignment` — retries without `auto_execute` if Supabase rejects the upsert.
**Fix (DB):** Run in Supabase SQL Editor:
```sql
ALTER TABLE strategy_assignments ADD COLUMN IF NOT EXISTS auto_execute INTEGER DEFAULT 0;
ALTER TABLE signals ADD COLUMN IF NOT EXISTS t1_hit_at TEXT;
ALTER TABLE signals ADD COLUMN IF NOT EXISTS t2_hit_at TEXT;
ALTER TABLE signals ADD COLUMN IF NOT EXISTS t3_hit_at TEXT;
ALTER TABLE signals ADD COLUMN IF NOT EXISTS sl_hit_at TEXT;
ALTER TABLE signals ADD COLUMN IF NOT EXISTS kite_order_id TEXT;
ALTER TABLE signals ADD COLUMN IF NOT EXISTS gtt_sl_id INTEGER;
ALTER TABLE signals ADD COLUMN IF NOT EXISTS gtt_t1_id INTEGER;
ALTER TABLE signals ADD COLUMN IF NOT EXISTS gtt_t2_id INTEGER;
```

---

### BUG-008 — IPO auto-sync silently stopped after MANIKA (21 Sep 2026)
**Files:** `scraper.py`, `ipo_alert.py` → replaced by the new `ipo_feed/` package
**Symptom:** No IPO listed after Manika Plastech (2026-09-21) was added to the sheet or alerted. Runs stayed green and logged "Found 0 recently listed NSE IPOs".
**Root cause:** Chittorgarh changed report 25's `sub_parameter_id` path segment from `0` to `all`. `…/mainboard/0` now returns HTTP 200 with **0 rows for every year**, and the code treated an empty reply as "no new IPOs". About 36 mainboard IPOs were missed (HEROMOTORS, JSIPL, SSRETAIL … CRYSTALCP, MAHACOAL).
**Wrong first fix (reverted):** `72c4602` assumed the `year` segment was fiscal and sent `year=2027` in Dec 2026, which also returns 0 rows. The `year` segment is the **calendar** year, and the `fy` segment is ignored.
**Contributing design flaws:** duplicated fetch/year logic in two files, no empty-response detection, a `scrape_cache` that never expired, and the URL parameters hard-coded in a string.
**Fix:**
- New `ipo_feed/` package is the single source of IPO listings (`get_recent_listings`), with calendar-year selection.
- Primary URL is `mainboard/all`. Ordered fallbacks are `all/all` (SME filtered locally) and legacy `mainboard/0`.
- Health verdict: `FETCH_FAILED / EMPTY / SCHEMA_CHANGED / STALE / FALLBACK_USED / OK`. Anything other than OK sends a Telegram ⚠️, and the EOD summary always shows a `📡 Feed:` line.
- `scraper.py` is now a thin facade. The current year's cache expires after 6 h, and empty results are never cached.
- Weekly live CI check: `.github/workflows/feed_health.yml` (`pytest -m live`).
- Tests: `tests/test_ipo_feed.py`, `tests/test_scraper_cache.py`, `tests/test_feed_live.py`.

**Backfill:** done 1 Dec 2026 with `task=backfill-apply`: 34 IPOs written to rows 75–108.
**Docs/runbook:** `docs/IPO_FEED_ARCHITECTURE.md`

---

### BUG-009 — Sheet sync: `append_row()` placed rows outside the `nse_symbol` column
**File:** `ipo_alert.py` → `sync_ipos_to_sheet()`
**Symptom:** The sync logged "+ HEROMOTORS …" on two consecutive runs. The scanner never saw the rows, and the second run added them all again.
**Root cause:** `ws.append_row()` lets Google guess the table position, so values were not placed under the column titles.
**Fix:** New `sheet_rows.py`.
- Columns are found by reading the **header titles in row 1**, and values are written only under `nse_symbol` / `name` / `listing_date` / `status`.
- Writes go to explicit A1 cells starting at the row after the last `nse_symbol`, and are refused if a target cell is not empty.
- The sheet is re-read to verify. If the symbols are missing, a Telegram alert is sent.

**One-time backfill:** `tools/backfill_sheet.py`, run via `ipo_alerts.yml` with `task=backfill-dry-run`, then `backfill-apply`.

---

### BUG-010 — OHLC: Yahoo returned 1 bar for recent IPOs from GitHub runners
**File:** `ipo_alert.py` → `fetch_all_ohlc()`
**Symptom:** 16 newly added IPOs showed `No Data`. The same query run locally returned full history.
**Fix:** `_fetch_bars_with_fallback()` checks the bar count against weekdays since listing. If it's too short, it retries with NSE `period=max`, then the `.BO` ticker. The log shows when a fallback was used.

---

### CHANGE-005 — Stop tracking finished or old IPOs (Dec 2026)
**File:** `ipo_alert.py` → `load_ipo_list()` / `stop_tracking_reason()`
**Rule:** An IPO is no longer tracked once **any** of these is true:
- it was listed more than 4 calendar months ago (`MAX_TRACKING_MONTHS`)
- its sheet status is `T3 Hit`
- its sheet status is `SL Hit`

**Effect:** The row is **frozen**. It keeps its final values in the sheet but is no longer scanned, written back, or included in Telegram alerts or the EOD summary.

The run that first detects T3/SL still writes the result and shows it once in that day's summary. Rows are never deleted. When first enabled (1 Dec 2026), 39 of 107 IPOs were frozen (15 T3 Hit, 9 SL Hit, 15 older than 4 months), leaving 68 tracked.

---

## Known Limitations / Future Work

| # | Item | Priority |
|---|------|----------|
| 1 | Kite token auto-refresh — currently requires manual re-login every morning via Streamlit UI | High |
| 2 | NSE holiday calendar hardcoded — needs update each year | Medium |
| 3 | T3 exit is a MARKET SELL (may get bad fill in illiquid IPOs) — consider LIMIT with buffer | Medium |
| 4 | No partial quantity management if SL GTT fires while T1/T2 GTTs also partially filled | Low |
| 5 | `DATA_SOURCE=yfinance` has 15-min lag — switch to `kite` for real-time signal accuracy | Low |

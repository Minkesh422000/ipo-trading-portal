"""
tools/backfill_sheet.py — One-time backfill of missed IPOs into the Google Sheet.

  1. Fetch NSE mainboard IPOs for the last N days from ipo_feed (must be healthy).
  2. Read the header titles in row 1 and map nse_symbol / name / listing_date /
     status to their columns. Values are written ONLY under those titles.
  3. Find cells the old append_row() misplaced (strict match — see
     sheet_rows.find_misplaced_rows) and clear them (rows are not deleted).
  4. Write every IPO missing from the nse_symbol column, one per row, starting
     at --start-row (refuses to overwrite any non-empty target cell).
  5. Re-read the sheet and verify.

Default is a DRY RUN that only prints the plan. Logs show public IPO symbols,
column titles and cell addresses only — never capital or P&L values.

Usage (needs the same env vars as ipo_alert.py):
    python tools/backfill_sheet.py --start-row 75                 # dry run
    python tools/backfill_sheet.py --start-row 75 --apply         # write
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ipo_alert import _require_env, open_worksheet
from ipo_feed import get_recent_listings
from sheet_rows import (
    NewIpo,
    SheetLayout,
    append_ipo_rows,
    clear_misplaced,
    col_letter,
    existing_symbols,
    find_misplaced_rows,
    last_symbol_row,
    occupied_target_cells,
    plan_new_rows,
)


def _fetch_ipos(days_back: int) -> list[NewIpo]:
    today = date.today()
    since = today - timedelta(days=days_back)
    feed = get_recent_listings(since, today)
    print(f"[BACKFILL] Feed {feed.health.value}: {len(feed.listings)} NSE mainboard IPOs listed {since} → {today}")
    if not feed.ok:
        for m in feed.messages:
            print(f"[ERROR] [BACKFILL] {m}")
        sys.exit("[BACKFILL] Feed unhealthy — refusing to backfill.")
    ordered = sorted(feed.listings, key=lambda l: (l.listing_date, l.nse_symbol))
    return [NewIpo(l.nse_symbol, l.name, l.listing_date) for l in ordered]


def _report_layout(all_values: list[list[str]], layout: SheetLayout) -> int:
    print(f"[BACKFILL] Header titles (row 1): {all_values[0]}")
    for field, idx in layout.write_columns().items():
        print(f"[BACKFILL]   {field:<13} → column {col_letter(idx + 1)} ('{all_values[0][idx]}')")
    last = last_symbol_row(all_values, layout)
    print(f"[BACKFILL] Last row with an nse_symbol: {last} → next free row {last + 1}")
    present = [r[layout.sym_col].strip().upper() for r in all_values[1:]
               if len(r) > layout.sym_col and r[layout.sym_col].strip()]
    dups = sorted({s for s in present if present.count(s) > 1})
    if dups:
        print(f"[WARN] [BACKFILL] Listed more than once in nse_symbol column (left as-is): {dups}")
    return last + 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days-back", type=int, default=90)
    parser.add_argument("--start-row", type=int, default=0, help="first sheet row to write (0 = auto)")
    parser.add_argument("--apply", action="store_true", help="write changes (default: dry run)")
    args = parser.parse_args()

    ipos = _fetch_ipos(args.days_back)
    ws = open_worksheet(_require_env("GSHEET_CSV_URL"))
    if ws is None:
        sys.exit(1)

    all_values = ws.get_all_values()
    layout = SheetLayout.from_values(all_values)
    auto_row = _report_layout(all_values, layout)
    start_row = args.start_row or auto_row
    if start_row != auto_row:
        print(f"[WARN] [BACKFILL] --start-row {start_row} differs from next free row {auto_row}")

    names = {i.nse_symbol: i.name for i in ipos}
    misplaced = find_misplaced_rows(all_values, layout, names)
    print(f"[BACKFILL] Misplaced entries to clear: {len(misplaced)}")
    for m in misplaced:
        cells = ", ".join(f"{col_letter(c)}{m.row_number}" for c in m.columns)
        print(f"  - {m.nse_symbol:<12} cells {cells}")

    # Plan against the sheet as it will look after clearing
    cleared = [list(r) for r in all_values]
    for m in misplaced:
        for c in m.columns:
            cleared[m.row_number - 1][c - 1] = ""
    plan = plan_new_rows(ipos, existing_symbols(all_values, layout), layout, start_row)
    print(f"[BACKFILL] IPOs to add: {len(plan)} (rows {start_row}–{start_row + len(plan) - 1})")
    for ipo, row, cells in plan:
        print(f"  + row {row}: {', '.join(f'{a1}={v}' for a1, v in cells.items())}")
    busy = occupied_target_cells(cleared, plan, layout)
    if busy:
        sys.exit(f"[BACKFILL] Target cells not empty, refusing to overwrite: {busy[:10]}")

    if not args.apply:
        print("[BACKFILL] DRY RUN — no changes made. Re-run with mode=apply to write.")
        return

    print(f"[BACKFILL] Cleared {clear_misplaced(ws, misplaced)} misplaced entr(ies).")
    added = append_ipo_rows(ws, ipos, start_row=start_row)  # re-reads + verifies; raises on mismatch
    print(f"[BACKFILL] Added {len(added)} IPO(s); verified in the nse_symbol column.")
    if find_misplaced_rows(ws.get_all_values(), layout, names):
        sys.exit("[BACKFILL] Misplaced entries still present — check the sheet.")
    print("[BACKFILL] Done.")


if __name__ == "__main__":
    main()

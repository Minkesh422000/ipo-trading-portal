"""
sheet_rows.py — Safe row placement for the IPO Google Sheet.

Why this exists (BUG-009, Dec 2026): `ws.append_row()` lets Google guess where
the "table" is. On this sheet it placed new rows outside the `nse_symbol`
column, so the sync re-added the same IPOs on every run and the scanner never
read them.

Rules enforced here:
  • Columns are found by reading the header titles in row 1 — values are written
    ONLY into the cells under a matching title, never by fixed position.
  • New rows go directly below the last row that has an nse_symbol (or at an
    explicit start row), and only into cells that are empty — never overwrite.
  • After writing, the sheet is re-read to verify every symbol is in place.

Pure functions take `all_values` (ws.get_all_values()) and are unit-tested;
gspread calls are confined to the bottom of the file.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable

APPENDED_STATUS = "Watching"

# Sheet fields this module writes, keyed by normalised header title
SYMBOL, NAME, LISTING_DATE, STATUS = "nse_symbol", "name", "listing_date", "status"
WRITTEN_FIELDS = (SYMBOL, NAME, LISTING_DATE, STATUS)


@dataclass(frozen=True)
class NewIpo:
    nse_symbol: str
    name: str
    listing_date: date


@dataclass(frozen=True)
class MisplacedRow:
    row_number: int               # 1-based sheet row
    nse_symbol: str
    columns: tuple[int, ...]      # 1-based columns holding the misplaced values


class SheetLayoutError(ValueError):
    pass


def normalise_title(title: str) -> str:
    """'NSE Symbol ' → 'nse_symbol', 'Listing-Date' → 'listing_date'."""
    return re.sub(r"[\s\-]+", "_", title.strip().lower())


def col_letter(col: int) -> str:
    """1-based column number → A1 letters (1 → A, 27 → AA)."""
    letters = ""
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


@dataclass(frozen=True)
class SheetLayout:
    columns: dict[str, int]       # normalised title → 0-based column index

    @classmethod
    def from_values(cls, all_values: list[list[str]]) -> "SheetLayout":
        header = all_values[0] if all_values else []
        columns: dict[str, int] = {}
        for idx, title in enumerate(header):
            key = normalise_title(title)
            if key and key not in columns:
                columns[key] = idx
        if SYMBOL not in columns:
            raise SheetLayoutError(f"no '{SYMBOL}' title in header row: {header}")
        return cls(columns=columns)

    @property
    def sym_col(self) -> int:
        return self.columns[SYMBOL]

    def write_columns(self) -> dict[str, int]:
        """Fields we write that actually have a title in the sheet."""
        return {f: self.columns[f] for f in WRITTEN_FIELDS if f in self.columns}


def _cell(row: list[str], idx: int) -> str:
    return row[idx].strip() if idx < len(row) else ""


def existing_symbols(all_values: list[list[str]], layout: SheetLayout) -> set[str]:
    return {_cell(r, layout.sym_col).upper() for r in all_values[1:] if _cell(r, layout.sym_col)}


def last_symbol_row(all_values: list[list[str]], layout: SheetLayout) -> int:
    """1-based row number of the last row with an nse_symbol (1 = header only)."""
    for i in range(len(all_values), 1, -1):
        if _cell(all_values[i - 1], layout.sym_col):
            return i
    return 1


def find_misplaced_rows(
    all_values: list[list[str]],
    layout: SheetLayout,
    names_by_symbol: dict[str, str],
) -> list[MisplacedRow]:
    """
    Blocks the old append_row() wrote in the wrong place. It always wrote the
    5-cell sequence  [SYMBOL, NAME, listing_date, "", "Watching"], so we look
    for exactly that sequence anywhere OUTSIDE the nse_symbol column — even in
    rows that also hold real data. Deliberately strict:
      • SYMBOL is a known feed symbol and NAME is exactly that IPO's name
      • the date cell is non-empty, the 4th cell empty, the 5th "Watching"
    Only those 4 cells are reported; anything a human typed will not match.
    """
    found: list[MisplacedRow] = []
    for row_number, row in enumerate(all_values[1:], start=2):
        for j in range(len(row)):
            if j == layout.sym_col:
                continue
            sym = _cell(row, j).upper()
            if sym not in names_by_symbol:
                continue
            if (
                _cell(row, j + 1) == names_by_symbol[sym]
                and _cell(row, j + 2)
                and not _cell(row, j + 3)
                and _cell(row, j + 4) == APPENDED_STATUS
            ):
                found.append(MisplacedRow(row_number, sym, (j + 1, j + 2, j + 3, j + 5)))
    return found


def plan_new_rows(
    ipos: Iterable[NewIpo],
    present: set[str],
    layout: SheetLayout,
    start_row: int,
) -> list[tuple[NewIpo, int, dict[str, str]]]:
    """
    [(ipo, sheet_row, {A1_cell: value})] for IPOs missing from the sheet,
    one row each from `start_row` down, values only under matching titles.
    """
    cols = layout.write_columns()
    plan: list[tuple[NewIpo, int, dict[str, str]]] = []
    seen = set(present)
    for ipo in ipos:
        if ipo.nse_symbol in seen:
            continue
        seen.add(ipo.nse_symbol)
        row = start_row + len(plan)
        values = {
            SYMBOL: ipo.nse_symbol,
            NAME: ipo.name,
            LISTING_DATE: ipo.listing_date.isoformat(),
            STATUS: APPENDED_STATUS,
        }
        cells = {f"{col_letter(idx + 1)}{row}": values[field] for field, idx in cols.items()}
        plan.append((ipo, row, cells))
    return plan


def occupied_target_cells(
    all_values: list[list[str]],
    plan: list[tuple[NewIpo, int, dict[str, str]]],
    layout: SheetLayout,
) -> list[str]:
    """Target cells that already contain something — we never overwrite."""
    busy = []
    for _, row, _cells in plan:
        existing = all_values[row - 1] if row - 1 < len(all_values) else []
        for idx in layout.write_columns().values():
            if _cell(existing, idx):
                busy.append(f"{col_letter(idx + 1)}{row}")
    return busy


def contiguous_ranges(row_numbers: Iterable[int]) -> list[tuple[int, int]]:
    """[5,6,7,10] → [(10,10),(5,7)] — bottom-up."""
    ranges: list[tuple[int, int]] = []
    for n in sorted(set(row_numbers)):
        if ranges and n == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], n)
        else:
            ranges.append((n, n))
    return list(reversed(ranges))


# ── gspread operations ────────────────────────────────────────────────────────

def clear_misplaced(ws: Any, misplaced: list[MisplacedRow]) -> int:
    """Clear ONLY the cells holding misplaced values (rows are not deleted/shifted)."""
    ranges = [f"{col_letter(c)}{m.row_number}" for m in misplaced for c in m.columns]
    if ranges:
        ws.batch_clear(ranges)
    return len(misplaced)


def append_ipo_rows(ws: Any, ipos: list[NewIpo], start_row: int | None = None) -> list[NewIpo]:
    """
    Write IPOs missing from the sheet into the titled columns, from `start_row`
    (default: the row after the last nse_symbol). Refuses to overwrite non-empty
    cells. Re-reads the sheet to verify. Returns the IPOs added.
    """
    all_values = ws.get_all_values()
    layout = SheetLayout.from_values(all_values)
    first_row = start_row or last_symbol_row(all_values, layout) + 1
    plan = plan_new_rows(ipos, existing_symbols(all_values, layout), layout, first_row)
    if not plan:
        return []

    busy = occupied_target_cells(all_values, plan, layout)
    if busy:
        raise RuntimeError(f"target cells not empty, refusing to overwrite: {busy[:10]}")

    last_row = plan[-1][1]
    if last_row > ws.row_count:
        ws.add_rows(last_row - ws.row_count)
    ws.batch_update(
        [{"range": a1, "values": [[v]]} for _, _, cells in plan for a1, v in cells.items()],
        value_input_option="USER_ENTERED",
    )

    after = ws.get_all_values()
    missing = {p[0].nse_symbol for p in plan} - existing_symbols(after, SheetLayout.from_values(after))
    if missing:
        raise RuntimeError(f"rows written but not found in nse_symbol column: {sorted(missing)}")
    return [p[0] for p in plan]

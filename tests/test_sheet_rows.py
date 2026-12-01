"""
tests/test_sheet_rows.py — Header-driven row placement and misplaced-row detection (BUG-009).
"""
from __future__ import annotations

from datetime import date

import pytest

from sheet_rows import (
    NewIpo,
    SheetLayout,
    SheetLayoutError,
    append_ipo_rows,
    col_letter,
    contiguous_ranges,
    existing_symbols,
    find_misplaced_rows,
    last_symbol_row,
    normalise_title,
    occupied_target_cells,
    plan_new_rows,
)

HEADER = ["nse_symbol", "name", "listing_date", "capital_allocated", "status", "entry_price"]
HERO = NewIpo("HEROMOTORS", "Hero Motors Ltd.", date(2026, 9, 23))
MAHA = NewIpo("MAHACOAL", "Mahanadi Coalfields Ltd.", date(2026, 11, 27))
NAMES = {HERO.nse_symbol: HERO.name, MAHA.nse_symbol: MAHA.name}


def _sheet() -> list[list[str]]:
    return [
        HEADER,
        ["MANIKA", "Manika Plastech Ltd.", "2026-09-21", "50000", "T3 Hit", "210"],
        # Misplaced by append_row(): shifted 6 columns right
        ["", "", "", "", "", "", "HEROMOTORS", "Hero Motors Ltd.", "2026-09-23", "", "Watching"],
        ["", "", "", "", "", "", "HEROMOTORS", "Hero Motors Ltd.", "2026-09-23", "", "Watching"],
        # A human note that merely mentions a symbol — must NOT be touched
        ["", "", "", "", "", "", "HEROMOTORS", "check later", "", "", "Watching"],
        # User row with a different name — must NOT be touched
        ["", "", "", "", "", "", "MAHACOAL", "Mahanadi Coal", "2026-11-27", "", "Watching"],
        # Misplaced block sitting NEXT TO a real row (columns S.. beside A–F data)
        ["KISSHT", "Kissht Ltd.", "2026-05-01", "", "T3 Hit", "99",
         "MAHACOAL", "Mahanadi Coalfields Ltd.", "2026-11-27", "", "Watching"],
    ]


def test_titles_are_normalised() -> None:
    assert normalise_title(" NSE Symbol ") == "nse_symbol"
    assert normalise_title("Listing-Date") == "listing_date"
    assert col_letter(1) == "A" and col_letter(18) == "R" and col_letter(27) == "AA"


def test_layout_reads_columns_from_titles() -> None:
    layout = SheetLayout.from_values([["Name", "NSE Symbol", "Status", "Listing Date", "qty"]])
    assert layout.write_columns() == {"nse_symbol": 1, "name": 0, "listing_date": 3, "status": 2}


def test_layout_requires_symbol_title() -> None:
    with pytest.raises(SheetLayoutError):
        SheetLayout.from_values([["name", "listing_date"]])


def test_existing_symbols_and_last_symbol_row() -> None:
    values = _sheet()
    layout = SheetLayout.from_values(values)
    assert existing_symbols(values, layout) == {"MANIKA", "KISSHT"}
    assert last_symbol_row(values, layout) == 7


def test_find_misplaced_rows_is_strict() -> None:
    values = _sheet()
    found = find_misplaced_rows(values, SheetLayout.from_values(values), NAMES)
    assert [(m.row_number, m.nse_symbol, m.columns) for m in found] == [
        (3, "HEROMOTORS", (7, 8, 9, 11)),
        (4, "HEROMOTORS", (7, 8, 9, 11)),
        (7, "MAHACOAL", (7, 8, 9, 11)),   # found beside real data; KISSHT row data untouched
    ]


def test_correctly_placed_row_is_not_misplaced() -> None:
    values = [HEADER, ["HEROMOTORS", "Hero Motors Ltd.", "2026-09-23", "", "Watching", ""]]
    assert find_misplaced_rows(values, SheetLayout.from_values(values), NAMES) == []


def test_plan_writes_only_under_matching_titles_from_start_row() -> None:
    # Titles in a different order, plus columns we must not touch
    layout = SheetLayout.from_values([["Name", "qty", "NSE Symbol", "Listing Date", "Status"]])
    plan = plan_new_rows([HERO, HERO, MAHA], {"MAHACOAL"}, layout, start_row=75)
    assert len(plan) == 1
    ipo, row, cells = plan[0]
    assert (ipo, row) == (HERO, 75)
    assert cells == {
        "C75": "HEROMOTORS",
        "A75": "Hero Motors Ltd.",
        "D75": "2026-09-23",
        "E75": "Watching",
    }  # column B ('qty') untouched


def test_missing_optional_title_is_skipped_not_guessed() -> None:
    layout = SheetLayout.from_values([["nse_symbol", "name"]])
    _, _, cells = plan_new_rows([HERO], set(), layout, start_row=10)[0]
    assert cells == {"A10": "HEROMOTORS", "B10": "Hero Motors Ltd."}


def test_occupied_target_cells_blocks_overwrite() -> None:
    values = [HEADER, ["X", "", "", "", "", ""], ["", "", "", "", "keep me", ""]]
    layout = SheetLayout.from_values(values)
    plan = plan_new_rows([HERO], set(), layout, start_row=3)
    assert occupied_target_cells(values, plan, layout) == ["E3"]


def test_contiguous_ranges_bottom_up() -> None:
    assert contiguous_ranges([5, 6, 7, 10, 3]) == [(10, 10), (5, 7), (3, 3)]


class FakeWorksheet:
    def __init__(self, values: list[list[str]], row_count: int = 1000, shift: int = 0) -> None:
        self.values = [list(r) for r in values]
        self.row_count = row_count
        self.shift = shift      # simulate Google placing values in the wrong column

    def get_all_values(self) -> list[list[str]]:
        return [list(r) for r in self.values]

    def add_rows(self, n: int) -> None:
        self.row_count += n

    def batch_update(self, data: list[dict], value_input_option: str) -> None:
        for item in data:
            a1 = item["range"]
            letters = "".join(ch for ch in a1 if ch.isalpha())
            row = int(a1[len(letters):])
            col = sum((ord(c) - 64) * 26 ** i for i, c in enumerate(reversed(letters))) + self.shift
            while len(self.values) < row:
                self.values.append([])
            r = self.values[row - 1]
            r.extend([""] * (col - len(r)))
            r[col - 1] = item["values"][0][0]


def test_append_writes_from_start_row_under_titles_and_verifies() -> None:
    sheet = [HEADER] + [[f"S{i}", "n", "2026-01-01", "", "Watching", ""] for i in range(73)]
    ws = FakeWorksheet(sheet, row_count=74)
    added = append_ipo_rows(ws, [HERO, MAHA], start_row=75)
    assert added == [HERO, MAHA]
    assert ws.row_count == 76
    assert ws.values[74][:5] == ["HEROMOTORS", "Hero Motors Ltd.", "2026-09-23", "", "Watching"]
    assert ws.values[75][0] == "MAHACOAL"


def test_append_defaults_to_row_after_last_symbol() -> None:
    ws = FakeWorksheet([HEADER, ["MANIKA", "Manika Plastech Ltd."]])
    append_ipo_rows(ws, [HERO])
    assert ws.values[2][0] == "HEROMOTORS"


def test_append_refuses_to_overwrite() -> None:
    ws = FakeWorksheet([HEADER, ["MANIKA"], ["", "someone's note"]])
    with pytest.raises(RuntimeError, match="not empty"):
        append_ipo_rows(ws, [HERO], start_row=3)


def test_append_raises_if_values_land_in_wrong_column() -> None:
    ws = FakeWorksheet([HEADER], shift=3)
    with pytest.raises(RuntimeError, match="HEROMOTORS"):
        append_ipo_rows(ws, [HERO])

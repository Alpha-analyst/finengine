"""Read a workbook twice: once for formulas, once for the values Excel last saved."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter

from ..source import SourceRef
from .documents import ReadError


@dataclass
class Cell:
    sheet: str
    row: int
    col: int
    formula: str | None                # "=A1+B1" or None for a typed value
    value: object                      # Decimal | str | bool | None (as last saved)
    number_format: str = "General"

    @property
    def addr(self) -> str:
        return f"{self.sheet}!{get_column_letter(self.col)}{self.row}"

    @property
    def is_number(self) -> bool:
        return isinstance(self.value, Decimal)


@dataclass
class Workbook:
    name: str
    sheets: list[str]
    cells: dict[tuple[str, int, int], Cell] = field(default_factory=dict)
    dims: dict[str, tuple[int, int]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)

    def get(self, sheet: str, row: int, col: int) -> Cell | None:
        return self.cells.get((sheet, row, col))

    def row_cells(self, sheet: str, row: int) -> list[Cell]:
        return [c for c in (self.get(sheet, row, k) for k in range(1, self.dims[sheet][1] + 1)) if c]

    def label(self, sheet: str, row: int, before_col: int | None = None) -> str:
        """First text cell in the row."""
        for c in self.row_cells(sheet, row):
            if before_col and c.col >= before_col:
                break
            if isinstance(c.value, str) and c.value.strip() and not c.value.startswith("#"):
                return c.value.strip()
        return ""

    def ref(self, cell: Cell) -> SourceRef:
        shown = cell.formula or str(cell.value)
        return SourceRef(self.name, cell=cell.addr,
                         snippet=f"{self.label(cell.sheet, cell.row, cell.col)}: {shown}".strip(": "))


def _dec(v):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        # repr(float) is the shortest text that round-trips, i.e. what the person typed.
        return Decimal(repr(v))
    return v


def read_workbook(path: str | Path, name: str | None = None) -> Workbook:
    try:
        f = openpyxl.load_workbook(path, data_only=False)
        v = openpyxl.load_workbook(path, data_only=True)
    except Exception as exc:
        raise ReadError("This workbook could not be opened. Save it as .xlsx and try again.") from exc
    wb = Workbook(name or Path(path).name, [ws.title for ws in f.worksheets])
    for dn_name, dn in f.defined_names.items():
        wb.names[dn_name.upper()] = dn.attr_text
    for ws in f.worksheets:
        vs = v[ws.title]
        wb.dims[ws.title] = (ws.max_row, ws.max_column)
        for row in ws.iter_rows():
            for c in row:
                if c.value is None:
                    continue
                raw = c.value
                if hasattr(raw, "text"):            # array formula object
                    raw = raw.text if str(raw.text).startswith("=") else f"={raw.text}"
                is_f = isinstance(raw, str) and raw.startswith("=")
                value = _dec(vs.cell(c.row, c.column).value) if is_f else _dec(raw)
                wb.cells[(ws.title, c.row, c.column)] = Cell(
                    ws.title, c.row, c.column, raw if is_f else None, value, c.number_format)
    return wb

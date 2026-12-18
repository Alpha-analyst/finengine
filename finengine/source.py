"""Where a number or a sentence came from."""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class SourceRef:
    file: str
    page: int | None = None            # 1-based PDF page (position in the file, not the printed folio)
    cell: str | None = None            # e.g. "DCF!C14"
    line: int | None = None            # 1-based line or paragraph for text files
    bbox: tuple[float, float, float, float] | None = None  # PDF points, origin top-left
    snippet: str = ""

    @property
    def where(self) -> str:
        if self.cell:
            return f"cell {self.cell}"
        if self.page:
            return f"page {self.page}"
        if self.line:
            return f"line {self.line}"
        return self.file

    def to_dict(self) -> dict:
        d = asdict(self)
        d["where"] = self.where
        return d

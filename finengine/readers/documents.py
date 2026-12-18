"""Read PDF, Word, Markdown and text files into lines that know their page and position."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from ..source import SourceRef


class ReadError(ValueError):
    """The file cannot be read. The message is safe to show to a user."""


@dataclass
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass
class Line:
    text: str
    number: int                        # running line number in the document
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    words: list[Word] = field(default_factory=list)


@dataclass
class Document:
    name: str
    kind: str                          # pdf | docx | text
    lines: list[Line]
    page_count: int = 0
    pages_without_text: list[int] = field(default_factory=list)
    repairs: list[str] = field(default_factory=list)   # what the reader had to fix, in plain words

    def page_lines(self) -> dict[int, list[Line]]:
        out: dict[int, list[Line]] = {}
        for ln in self.lines:
            out.setdefault(ln.page or 1, []).append(ln)
        return out

    def ref(self, line: Line, bbox=None, snippet: str | None = None) -> SourceRef:
        return SourceRef(
            file=self.name, page=line.page if self.kind == "pdf" else None,
            line=None if self.kind == "pdf" else line.number,
            bbox=bbox or line.bbox, snippet=(snippet or line.text).strip()[:400])


def _group_words(words: list[Word]) -> list[list[Word]]:
    """Group words into visual rows. PDF text order is unreliable in tables, geometry is not."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: ((w.y0 + w.y1) / 2, w.x0)):
        mid = (w.y0 + w.y1) / 2
        if rows:
            last = rows[-1]
            anchor = sum((x.y0 + x.y1) / 2 for x in last) / len(last)
            height = min(w.y1 - w.y0, last[0].y1 - last[0].y0)
            if abs(mid - anchor) <= height * 0.45:
                last.append(w)
                continue
        rows.append([w])
    return [sorted(r, key=lambda w: w.x0) for r in rows]


_NUMISH = re.compile(r"^[(\-−]?[\d,.]*[^\d\s,.()\-−A-Za-z%][\d,.]*\)?$")
_FRAG_HEAD = re.compile(r"^[(\-−]?\d{1,3},$")
_FRAG_TAIL = re.compile(r"^\d{2,3}(?:,|(?:,\d{2,3})*(?:\.\d+)?\)?)$")


def digit_repairs(words: list[str]) -> dict[str, str]:
    """Some PDFs carry fonts whose digits come out as a run of ten other characters (in the TCS FY2025
    report, U+03EC..U+03F5, so every 4 reads 'ϰ'). Map such a run back to 0-9.

    Accepted only when it is certain: the odd characters found inside numbers span exactly ten
    consecutive code points (so the lowest is 0), and decoding turns year-like tokens into real years.
    Otherwise nothing is changed. Returns {glyph: digit}.
    """
    from collections import Counter
    numeric_like = re.compile(r"^[(\-−₹`]?[\w,.()%\-−]*\d[\w,.()%\-−]*$")
    no_ascii_letters = re.compile(r"^[^\sA-Za-z]{2,}$")
    odd: Counter = Counter()
    for w in words:
        if numeric_like.match(w) or no_ascii_letters.match(w):
            odd.update(ch for ch in w if ord(ch) > 0x2FF and not ch.isdigit())
    glyphs = sorted((c for c, n in odd.items() if n >= 5), key=ord)
    # look for a cluster of glyphs within a ten-code-point window that reaches both ends of it
    for g in glyphs:
        window = [c for c in glyphs if 0 <= ord(c) - ord(g) <= 9]
        if len(window) < 6 or ord(window[-1]) - ord(g) != 9:
            continue
        m = {chr(ord(g) + k): str(k) for k in range(10)}
        decoded = [y for y in ("".join(m.get(c, c) for c in w).rstrip(",.):") for w in words
                               if len(w) in (4, 5) and any(c in m for c in w)) if y[:2] == "20"]
        if len(decoded) >= 5 and sum(bool(re.fullmatch(r"20[0-3]\d", y)) for y in decoded) / len(decoded) >= 0.9:
            return {c: d for c, d in m.items() if odd[c]}
    return {}


def _merge_number_fragments(row: list[Word]) -> list[Word]:
    """'1,' '59,' '629' printed with spaces inside one number become '1,59,629'."""
    out: list[Word] = []
    for w in row:
        if out and _FRAG_HEAD.match(out[-1].text) or (out and re.fullmatch(r"[(\-−]?\d{1,3}(?:,\d{2,3})*,", out[-1].text)):
            prev = out[-1]
            gap = w.x0 - prev.x1
            if 0 <= gap < 6 and _FRAG_TAIL.match(w.text):
                out[-1] = Word(prev.text + w.text, prev.x0, min(prev.y0, w.y0), w.x1, max(prev.y1, w.y1))
                continue
        out.append(w)
    return out


def _split_columns(words: list[Word], page_width: float) -> list[list[Word]]:
    """Split a page into two text columns when a clean gutter runs down the middle.

    Only prose pages are split: a financial table also has vertical gaps, so a page
    with many numeric words on its right half is left whole.
    """
    if len(words) < 120:
        return [words]
    best = None
    for pct in range(44, 57):
        x = page_width * pct / 100
        crossing = sum(1 for w in words if w.x0 < x < w.x1)
        if best is None or crossing < best[0]:
            best = (crossing, x)
    crossing, x = best
    left = [w for w in words if w.x1 <= x]
    right = [w for w in words if w.x0 >= x]
    numeric = sum(1 for w in right if any(c.isdigit() for c in w.text))
    if crossing > len(words) * 0.01 or min(len(left), len(right)) < 50 or numeric > len(right) * 0.3:
        return [words]
    spanning = [w for w in words if w.x0 < x < w.x1]
    return [left + spanning, right]


def read_pdf(path: Path, name: str | None = None) -> Document:
    try:
        pdf = pymupdf.open(path)
    except Exception as exc:
        raise ReadError("This PDF could not be opened. It may be damaged.") from exc
    with pdf:
        if pdf.needs_pass:
            raise ReadError("This PDF is password protected. Remove the password and upload it again.")
        if pdf.page_count == 0:
            raise ReadError("This PDF has no pages.")
        lines: list[Line] = []
        empty: list[int] = []
        n = 0
        pages = [[Word(w[4], w[0], w[1], w[2], w[3]) for w in page.get_text("words")] for page in pdf]
        fix = digit_repairs([w.text for ws in pages for w in ws])
        repairs = (["Part of this PDF uses a font that stores digits as other characters ("
                    + ", ".join(f"'{g}' for {d}" for g, d in sorted(fix.items(), key=lambda x: x[1]))
                    + "). FinAudit converted them back. Check a few figures against the printed report."] if fix else [])
        for pno, (page, words) in enumerate(zip(pdf, pages, strict=True), start=1):
            if fix:
                for w in words:
                    if any(g in w.text for g in fix) and any(c.isdigit() or c in fix for c in w.text[:3]):
                        for g, d in fix.items():
                            w.text = w.text.replace(g, d)
            if not words:
                empty.append(pno)
                continue
            for column in _split_columns(words, page.rect.width):
                for row in _group_words(column):
                    row = _merge_number_fragments(row)
                    n += 1
                    lines.append(Line(
                        " ".join(w.text for w in row), n, pno,
                        (min(w.x0 for w in row), min(w.y0 for w in row),
                         max(w.x1 for w in row), max(w.y1 for w in row)), row))
        doc = Document(name or Path(path).name, "pdf", lines, pdf.page_count, empty, repairs)
    if not lines:
        raise ReadError("This PDF contains only scanned images, so there is no text to check. "
                        "Run it through OCR first, then upload the searchable copy.")
    return doc


def read_docx(path: Path, name: str | None = None) -> Document:
    import docx
    try:
        d = docx.Document(str(path))
    except Exception as exc:
        raise ReadError("This Word file could not be opened.") from exc
    texts: list[str] = []
    for block in d.iter_inner_content():
        if hasattr(block, "rows"):
            for row in block.rows:
                texts.append(" | ".join(c.text.strip() for c in row.cells))
        elif block.text.strip():
            texts.append(block.text.strip())
    return Document(name or Path(path).name, "docx",
                    [Line(t, i) for i, t in enumerate(texts, start=1)])


def read_text(path: Path, name: str | None = None) -> Document:
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    return Document(name or Path(path).name, "text",
                    [Line(t, i) for i, t in enumerate(text.splitlines(), start=1) if t.strip()])


def read_document(path: str | Path, name: str | None = None) -> Document:
    path = Path(path)
    suffix = Path(name or path.name).suffix.lower()
    if suffix == ".pdf":
        return read_pdf(path, name)
    if suffix == ".docx":
        return read_docx(path, name)
    if suffix in {".txt", ".md"}:
        return read_text(path, name)
    raise ReadError(f"{suffix or 'This file type'} is not supported. Use PDF, DOCX, MD or TXT.")


def render_page(path: str | Path, page: int, zoom: float = 2.0) -> tuple[bytes, float, float]:
    """PNG of one page plus its size in points, so highlights can be placed over it."""
    with pymupdf.open(path) as pdf:
        if not 1 <= page <= pdf.page_count:
            raise ReadError(f"Page {page} does not exist.")
        p = pdf[page - 1]
        return (p.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png"),
                p.rect.width, p.rect.height)

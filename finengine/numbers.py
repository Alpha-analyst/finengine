"""Parse numbers the way Indian filings and analysts write them.

Handles lakh/crore grouping (1,23,456.78), bracketed negatives, rupee signs and
scale words. Every result is a Decimal; floats are never created.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

SCALES: dict[str, Decimal] = {
    "unit": Decimal(1),
    "thousand": Decimal(10) ** 3,
    "lakh": Decimal(10) ** 5,
    "million": Decimal(10) ** 6,
    "crore": Decimal(10) ** 7,
    "billion": Decimal(10) ** 9,
    "lakh crore": Decimal(10) ** 12,
    "trillion": Decimal(10) ** 12,
}

_SCALE_WORDS = [
    (r"lakhs?\s+(?:crores?|cr\.?)", "lakh crore"),
    (r"trillions?|trn|tn", "trillion"),
    (r"billions?|bn", "billion"),
    (r"crores?|crs?\.?", "crore"),
    (r"millions?|mn|mln", "million"),
    (r"lakhs?|lacs?|lks?", "lakh"),
    (r"thousands?|'000s?|000s", "thousand"),
]
SCALE_RE = "(?:" + "|".join(p for p, _ in _SCALE_WORDS) + ")"
CURRENCY_RE = r"(?:₹|`|Rs\.?|INR)"
NUM_RE = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"

_CELL_RE = re.compile(
    rf"^\s*(?P<open>\()?\s*{CURRENCY_RE}?\s*(?P<sign>[-−–])?\s*(?P<num>{NUM_RE})\s*(?P<pct>%)?\s*(?P<close>\))?\s*(?P<pct2>%)?\s*[*#^]*$"
)
NIL_TOKENS = {"-", "–", "—", "nil", "−", "--"}


def scale_name(word: str) -> str | None:
    w = re.sub(r"\s+", " ", word.strip().lower())
    for pat, name in _SCALE_WORDS:
        if re.fullmatch(pat, w):
            return name
    return None


def to_decimal(text: str) -> Decimal:
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError(f"not a number: {text!r}") from exc


@dataclass(frozen=True)
class CellNumber:
    value: Decimal
    raw: str
    is_percent: bool = False
    is_nil: bool = False

    @property
    def decimals(self) -> int:
        return decimals_of(self.raw)


def parse_cell(text: str) -> CellNumber | None:
    """Parse one table cell. Returns None when the text is not purely a number."""
    t = text.strip()
    if t.lower() in NIL_TOKENS:
        return CellNumber(Decimal(0), text, is_nil=True)
    m = _CELL_RE.match(t)
    if not m or bool(m["open"]) != bool(m["close"]):
        return None
    v = to_decimal(m["num"])
    if m["open"] or m["sign"]:
        v = -v
    return CellNumber(v, text, is_percent=bool(m["pct"] or m["pct2"]))


def decimals_of(raw: str) -> int:
    m = re.search(r"\d\.(\d+)", raw)
    return len(m.group(1)) if m else 0


def rounding_half_step(raw: str) -> Decimal:
    """Half of the last written digit: '4,850' -> 0.5, '14.2' -> 0.05."""
    return Decimal(5) * Decimal(10) ** (-decimals_of(raw) - 1)


def trailing_zero_half_step(raw: str) -> Decimal:
    """Half of the last non-zero digit: '4,850' -> 5. Covers honest rounding to tens or hundreds."""
    if decimals_of(raw):
        return rounding_half_step(raw)
    digits = re.sub(r"\D", "", raw)
    zeros = len(digits) - len(digits.rstrip("0"))
    return Decimal(5) * Decimal(10) ** (zeros - 1)


def group_indian(value: Decimal, places: int = 2) -> str:
    """Format with Indian digit grouping: 1234567.5 -> 12,34,567.50."""
    q = value.quantize(Decimal(1).scaleb(-places))
    sign = "-" if q < 0 else ""
    whole, _, frac = format(abs(q), "f").partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return f"{sign}{whole}" + (f".{frac}" if frac else "")


def fmt_crore(rupees: Decimal, places: int = 2) -> str:
    s = group_indian(abs(rupees) / SCALES["crore"], places)
    return f"{'−' if rupees < 0 else ''}₹{s} crore"

"""Recalculate Excel formulas in Decimal.

Covers what valuation models normally use. A formula outside that set raises
`Unsupported`, and callers report it as not checked rather than guessing.
"""
from __future__ import annotations

import re
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext

from openpyxl.formula import Tokenizer
from openpyxl.utils import column_index_from_string, get_column_letter

from .calc import CTX
from .readers.excel import Workbook


class Unsupported(Exception):
    """The formula uses something this evaluator does not implement."""


class ExcelError(Exception):
    """The formula evaluates to an Excel error such as #DIV/0!."""


_REF = re.compile(r"^(?:(?P<sheet>'(?:[^']|'')+'|[^'!\[\]]+)!)?\$?(?P<c1>[A-Z]{1,3})\$?(?P<r1>\d+)"
                  r"(?::\$?(?P<c2>[A-Z]{1,3})\$?(?P<r2>\d+))?$", re.I)
_PREC = {"=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "&": 2, "+": 3, "-": 3, "*": 4, "/": 4, "^": 5}


def parse_ref(text: str, sheet: str) -> tuple[str, int, int, int, int]:
    m = _REF.match(text.strip())
    if not m:
        raise Unsupported(f"reference {text}")
    s = m["sheet"]
    s = s.strip("'").replace("''", "'") if s else sheet
    r1, c1 = int(m["r1"]), column_index_from_string(m["c1"].upper())
    r2 = int(m["r2"]) if m["r2"] else r1
    c2 = column_index_from_string(m["c2"].upper()) if m["c2"] else c1
    return s, min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def refs_in(formula: str, sheet: str) -> list[tuple[str, int, int, int, int]]:
    out = []
    for t in Tokenizer(formula).items:
        if t.type == "OPERAND" and t.subtype == "RANGE":
            try:
                out.append(parse_ref(t.value, sheet))
            except Unsupported:
                continue
    return out


def relative_pattern(formula: str, row: int, col: int) -> str:
    """Rewrite references as offsets, so copied-across formulas compare equal."""
    out = []
    for t in Tokenizer(formula).items:
        if t.type == "OPERAND" and t.subtype == "RANGE":
            def sub(m):
                c = column_index_from_string(m[2].upper())
                r = int(m[4])
                cs = f"C{c}" if m[1] else f"C[{c - col}]"
                rs = f"R{r}" if m[3] else f"R[{r - row}]"
                return rs + cs
            head, bang, tail = t.value.rpartition("!")
            out.append(head + bang + re.sub(r"(\$?)([A-Z]{1,3})(\$?)(\d+)", sub, tail, flags=re.I))
        elif t.type != "WHITE-SPACE":
            out.append(t.value)
    return "".join(out)


class Evaluator:
    def __init__(self, wb: Workbook, overrides: dict[tuple[str, int, int], Decimal] | None = None):
        self.wb = wb
        self.memo: dict[tuple[str, int, int], object] = {}
        self.stack: set[tuple[str, int, int]] = set()
        self.overrides = overrides or {}

    # public ---------------------------------------------------------------
    def cell(self, sheet: str, row: int, col: int):
        key = (sheet, row, col)
        if key in self.overrides:
            return self.overrides[key]
        if key in self.memo:
            return self.memo[key]
        if sheet not in self.wb.dims:
            raise ExcelError("#REF!")
        c = self.wb.cells.get(key)
        if c is None:
            return None
        if not c.formula:
            if isinstance(c.value, str) and c.value.startswith("#"):
                raise ExcelError(c.value)
            return c.value
        if key in self.stack:
            raise Unsupported("circular reference")
        if len(self.stack) > 400:
            raise Unsupported("formula chain is too deep")
        self.stack.add(key)
        try:
            with localcontext(CTX):
                val = self.formula(c.formula, sheet)
            if isinstance(val, list):
                flat = [v for r in val for v in r]
                if len(flat) != 1:
                    raise Unsupported("array result")
                val = flat[0]
        finally:
            self.stack.discard(key)
        val = Decimal(0) if val is None else val
        self.memo[key] = val
        return val

    def formula(self, text: str, sheet: str):
        toks = [t for t in Tokenizer(text).items if t.type != "WHITE-SPACE"]
        p = _Parser(toks, self, sheet)
        val = p.expr(0)
        if p.i != len(toks):
            raise Unsupported("syntax")
        return val

    def range(self, text: str, sheet: str):
        name = self.wb.names.get(text.upper())
        if name:
            text = name
        if "#REF!" in text:
            raise ExcelError("#REF!")
        s, r1, c1, r2, c2 = parse_ref(text, sheet)
        if (r1, c1) == (r2, c2):
            return self.cell(s, r1, c1)
        if (r2 - r1 + 1) * (c2 - c1 + 1) > 20000:
            raise Unsupported("range is too large")
        return [[self.cell(s, r, c) for c in range(c1, c2 + 1)] for r in range(r1, r2 + 1)]


def _num(v) -> Decimal:
    if isinstance(v, list):
        raise Unsupported("array arithmetic")
    if v is None or v == "":
        return Decimal(0)
    if isinstance(v, bool):
        return Decimal(int(v))
    if isinstance(v, Decimal):
        return v
    raise ExcelError("#VALUE!")


def _flat(args) -> list[Decimal]:
    out = []
    for a in args:
        if isinstance(a, list):
            out += [v for r in a for v in r if isinstance(v, Decimal)]
        elif a is not None:
            out.append(_num(a))
    return out


class _Parser:
    def __init__(self, toks, ev: Evaluator, sheet: str):
        self.t, self.i, self.ev, self.sheet = toks, 0, ev, sheet

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def expr(self, minp: int):
        left = self.unary()
        while (t := self.peek()) is not None:
            if t.type == "OPERATOR-POSTFIX":
                self.i += 1
                left = _num(left) / 100
                continue
            if t.type != "OPERATOR-INFIX":
                break
            p = _PREC.get(t.value)
            if p is None:
                raise Unsupported(f"operator {t.value}")
            if p < minp:
                break
            self.i += 1
            left = _apply(t.value, left, self.expr(p + 1))
        return left

    def unary(self):
        t = self.peek()
        if t is None:
            raise Unsupported("syntax")
        if t.type == "OPERATOR-PREFIX":
            self.i += 1
            # Excel binds unary minus tighter than ^, so -2^2 is 4.
            v = _num(self.unary())
            return -v if t.value == "-" else v
        return self.atom()

    def atom(self):
        t = self.t[self.i]
        self.i += 1
        if t.type == "OPERAND":
            if t.subtype == "NUMBER":
                return Decimal(t.value)
            if t.subtype == "TEXT":
                return t.value[1:-1].replace('""', '"')
            if t.subtype == "LOGICAL":
                return t.value.upper() == "TRUE"
            if t.subtype == "ERROR":
                raise ExcelError(t.value)
            return self.ev.range(t.value, self.sheet)
        if t.type == "PAREN" and t.subtype == "OPEN":
            v = self.expr(0)
            self.close("PAREN")
            return v
        if t.type == "FUNC" and t.subtype == "OPEN":
            return self.func(t.value[:-1].upper().replace("_XLFN.", ""))
        raise Unsupported(t.value)

    def close(self, kind):
        t = self.peek()
        if t is None or t.type != kind or t.subtype != "CLOSE":
            raise Unsupported("syntax")
        self.i += 1

    def skip_arg(self):
        depth = 0
        while (t := self.peek()) is not None:
            if t.subtype == "OPEN":
                depth += 1
            elif t.subtype == "CLOSE":
                if depth == 0:
                    return
                depth -= 1
            elif t.type == "SEP" and depth == 0:
                return
            self.i += 1

    def lazy(self):
        """Evaluate one argument, or capture its Excel error for IFERROR."""
        start = self.i
        try:
            return self.expr(0), None
        except ExcelError as e:
            self.i = start
            self.skip_arg()
            return None, e

    def sep(self) -> bool:
        t = self.peek()
        if t is not None and t.type == "SEP":
            self.i += 1
            return True
        return False

    def func(self, name: str):
        if name == "IF":
            cond = self.expr(0)
            branch = 0 if cond not in (False, None, Decimal(0)) else 1
            k = 0
            result = False
            while self.sep():
                if k == branch:
                    result = self.expr(0)
                else:
                    self.skip_arg()
                k += 1
            self.close("FUNC")
            return result
        if name == "IFERROR":
            v, err = self.lazy()
            if not self.sep():
                raise Unsupported("syntax")
            if err:
                v = self.expr(0)
            else:
                self.skip_arg()
            self.close("FUNC")
            return v
        args = []
        t = self.peek()
        if not (t is not None and t.type == "FUNC" and t.subtype == "CLOSE"):
            args.append(self.expr(0))
            while self.sep():
                args.append(self.expr(0))
        self.close("FUNC")
        return _call(name, args)


def _apply(op, a, b):
    if op == "&":
        return f"{'' if a is None else a}{'' if b is None else b}"
    if op in ("=", "<>") and (isinstance(a, str) or isinstance(b, str)):
        same = str(a or "").lower() == str(b or "").lower()
        return same if op == "=" else not same
    x, y = _num(a), _num(b)
    if op == "+":
        return x + y
    if op == "-":
        return x - y
    if op == "*":
        return x * y
    if op == "/":
        if y == 0:
            raise ExcelError("#DIV/0!")
        return x / y
    if op == "^":
        return _pow(x, y)
    return {"=": x == y, "<>": x != y, "<": x < y, ">": x > y, "<=": x <= y, ">=": x >= y}[op]


def _pow(x: Decimal, y: Decimal) -> Decimal:
    if x == 0 and y <= 0 or x < 0 and y != y.to_integral_value():
        raise ExcelError("#NUM!")
    if abs(y) > 10000:
        raise Unsupported("exponent is too large")
    return x ** y


def npv(rate: Decimal, flows: list[Decimal]) -> Decimal:
    with localcontext(CTX):
        return sum((f / (1 + rate) ** (i + 1) for i, f in enumerate(flows)), Decimal(0))


def irr(flows: list[Decimal]) -> Decimal:
    """Bisection, so the answer does not depend on a starting guess."""
    with localcontext(CTX):
        def f(r):
            return sum((cf / (1 + r) ** i for i, cf in enumerate(flows)), Decimal(0))
        lo, hi = Decimal("-0.99"), Decimal(10)
        if f(lo) * f(hi) > 0:
            raise ExcelError("#NUM!")
        for _ in range(110):
            mid = (lo + hi) / 2
            if f(lo) * f(mid) <= 0:
                hi = mid
            else:
                lo = mid
        return (lo + hi) / 2


def _round(x: Decimal, n: Decimal, mode) -> Decimal:
    return x.quantize(Decimal(1).scaleb(-int(n)), mode)


def _call(name: str, a: list):
    if name == "SUM":
        return sum(_flat(a), Decimal(0))
    if name in ("AVERAGE", "MIN", "MAX", "COUNT", "MEDIAN", "PRODUCT"):
        v = _flat(a)
        if name == "COUNT":
            return Decimal(len(v))
        if not v:
            if name == "AVERAGE":
                raise ExcelError("#DIV/0!")
            return Decimal(0)
        if name == "AVERAGE":
            return sum(v, Decimal(0)) / len(v)
        if name == "MEDIAN":
            v.sort()
            k = len(v) // 2
            return v[k] if len(v) % 2 else (v[k - 1] + v[k]) / 2
        if name == "PRODUCT":
            out = Decimal(1)
            for x in v:
                out *= x
            return out
        return min(v) if name == "MIN" else max(v)
    if name == "SUMPRODUCT":
        arrs = [[_num(v) if not isinstance(v, str) else Decimal(0) for r in x for v in r]
                if isinstance(x, list) else [_num(x)] for x in a]
        if len({len(x) for x in arrs}) != 1:
            raise ExcelError("#VALUE!")
        total = Decimal(0)
        for tup in zip(*arrs, strict=True):
            p = Decimal(1)
            for x in tup:
                p *= x
            total += p
        return total
    if name == "NPV":
        return npv(_num(a[0]), _flat(a[1:]))
    if name == "IRR":
        return irr(_flat(a[:1]))
    if name == "ABS":
        return abs(_num(a[0]))
    if name == "SQRT":
        x = _num(a[0])
        if x < 0:
            raise ExcelError("#NUM!")
        return x.sqrt()
    if name == "POWER":
        return _pow(_num(a[0]), _num(a[1]))
    if name in ("ROUND", "ROUNDUP", "ROUNDDOWN"):
        x, n = _num(a[0]), _num(a[1]) if len(a) > 1 else Decimal(0)
        if name == "ROUND":
            return _round(x, n, ROUND_HALF_UP)
        up = (name == "ROUNDUP") == (x >= 0)
        return _round(x, n, ROUND_CEILING if up else ROUND_FLOOR)
    if name == "INT":
        return _num(a[0]).to_integral_value(ROUND_FLOOR)
    if name == "AND":
        return all(_num(x) != 0 for x in a)
    if name == "OR":
        return any(_num(x) != 0 for x in a)
    if name == "NOT":
        return _num(a[0]) == 0
    raise Unsupported(f"function {name}")


def col(c: int) -> str:
    return get_column_letter(c)

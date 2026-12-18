"""Exact calculations that remember their own working.

`Calc` records the formula, each named input with its source, and the result, so a
reader can repeat the sum by hand. Division by zero raises instead of returning a
made-up number.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext

from .source import SourceRef

CTX = Context(prec=40, rounding=ROUND_HALF_UP)


@dataclass
class CalcInput:
    name: str
    value: Decimal
    display: str
    source: SourceRef | None = None

    def to_dict(self) -> dict:
        return {"name": self.name, "value": str(self.value), "display": self.display,
                "source": self.source.to_dict() if self.source else None}


@dataclass
class Calc:
    formula: str                       # in words: "(FY2025 - FY2024) / FY2024"
    inputs: list[CalcInput]
    result: Decimal
    display: str
    steps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"formula": self.formula, "inputs": [i.to_dict() for i in self.inputs],
                "result": str(self.result), "display": self.display, "steps": self.steps}


def growth(new: Decimal, old: Decimal) -> Decimal:
    """Fractional growth. Undefined when the base is zero or negative."""
    if old <= 0:
        raise ValueError("growth is not meaningful from a zero or negative base")
    with localcontext(CTX):
        return (new - old) / old


def cagr(end: Decimal, start: Decimal, years: int) -> Decimal:
    if start <= 0 or end <= 0 or years <= 0:
        raise ValueError("CAGR needs positive start, end and years")
    with localcontext(CTX):
        return (end / start) ** (Decimal(1) / Decimal(years)) - 1


def ratio(num: Decimal, den: Decimal) -> Decimal:
    if den == 0:
        raise ValueError("ratio has a zero denominator")
    with localcontext(CTX):
        return num / den


def pct(frac: Decimal, places: int = 2) -> str:
    return f"{(frac * 100).quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)}%"


def rnd(v: Decimal, places: int = 2) -> Decimal:
    return v.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)

"""Domain-specific calculation errors.

We never let a calculation silently produce a wrong number. Missing inputs, out-of-
range values, and numerical problems each raise a distinct, catchable error that
carries the offending entity and a human-readable detail, so the validation engine
and the API can turn them into structured findings.
"""

from __future__ import annotations

from typing import Optional


class CalculationError(Exception):
    """Base class for all calculation failures."""

    code = "calc_error"

    def __init__(self, detail: str, *, entity: Optional[str] = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.entity = entity

    def as_dict(self) -> dict:
        return {"code": self.code, "detail": self.detail, "entity": self.entity}


class MissingDataError(CalculationError):
    """A required input (mass flow, temperature, cp, composition…) is absent."""

    code = "missing_data"


class PhysicalRangeError(CalculationError):
    """A value is outside a physically meaningful range (negative flow, etc.)."""

    code = "physical_range"


class NumericalError(CalculationError):
    """A numerical problem: zero denominator, non-finite value, non-convergence."""

    code = "numerical"


__all__ = [
    "CalculationError",
    "MissingDataError",
    "PhysicalRangeError",
    "NumericalError",
]

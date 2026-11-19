"""Stream-level deterministic calculations: composition and component flows."""

from __future__ import annotations

import math

from ..domain.models import Stream
from .errors import MissingDataError, NumericalError, PhysicalRangeError

COMPOSITION_SUM_TOL = 1e-6


def normalize_composition(
    composition: dict[str, float], *, warn_tol: float = 1e-3
) -> tuple[dict[str, float], float]:
    """Normalize mass fractions to sum to 1.

    Returns ``(normalized, original_sum)``. Raises on empty composition, negative
    fractions, or a zero/near-zero sum. ``original_sum`` lets callers warn when the
    input was far from normalized (``abs(original_sum - 1) > warn_tol``).
    """
    if not composition:
        raise MissingDataError("composition is empty")
    for comp_id, frac in composition.items():
        if not math.isfinite(frac):
            raise NumericalError(f"non-finite mass fraction for {comp_id!r}")
        if frac < 0:
            raise PhysicalRangeError(
                f"negative mass fraction {frac} for component {comp_id!r}"
            )
    total = sum(composition.values())
    if total <= COMPOSITION_SUM_TOL:
        raise PhysicalRangeError(f"composition sums to {total}, cannot normalize")
    return {k: v / total for k, v in composition.items()}, total


def total_mass_flow_kg_s(stream: Stream) -> float:
    """Total mass flow of a stream in kg/s. Raises if absent or non-positive-invalid."""
    if stream.mass_flow is None:
        raise MissingDataError("stream has no mass flow", entity=stream.id)
    value = stream.mass_flow.to("kg/s")
    if not math.isfinite(value):
        raise NumericalError("mass flow is not finite", entity=stream.id)
    if value < 0:
        raise PhysicalRangeError(f"negative mass flow {value} kg/s", entity=stream.id)
    return value


def component_mass_flows_kg_s(stream: Stream) -> dict[str, float]:
    """Per-component mass flow in kg/s, using normalized composition.

    Requires both a mass flow and a non-empty composition on the stream.
    """
    total = total_mass_flow_kg_s(stream)
    normalized, _ = normalize_composition(stream.composition)
    return {comp_id: total * frac for comp_id, frac in normalized.items()}


__all__ = [
    "COMPOSITION_SUM_TOL",
    "normalize_composition",
    "total_mass_flow_kg_s",
    "component_mass_flows_kg_s",
]

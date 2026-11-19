"""Dimensional analysis for ProcessForge.

A single shared :mod:`pint` registry is used across the whole application. Mixing
quantities from different registries raises in pint, so everything funnels through
``UREG`` here. All unit handling fails *loudly* with :class:`UnitError` — we never
silently drop or guess a unit.
"""

from __future__ import annotations

import pint

__all__ = [
    "UREG",
    "Quantity",
    "UnitError",
    "REFERENCE_UNITS",
    "parse_unit",
    "quantity",
    "convert",
    "dimensionality_of",
    "same_dimension",
    "assert_dimension",
]

# One registry for the whole process. `cache_folder` is left default; pint ships its
# own unit definitions so this works fully offline.
UREG = pint.UnitRegistry()
Quantity = UREG.Quantity


class UnitError(ValueError):
    """Raised when a unit is unknown or dimensionally incompatible."""


# Canonical reference units keyed by physical quantity. We compare *dimensionality*
# against these rather than parsing dimensionality strings, which is more robust
# across pint versions.
REFERENCE_UNITS: dict[str, str] = {
    "mass_flow": "kg/s",
    "mass": "kg",
    "temperature": "K",
    "pressure": "Pa",
    "power": "W",
    "energy": "J",
    "specific_heat": "J/(kg*K)",
    "molar_mass": "kg/kmol",
    "volumetric_flow": "m^3/s",
    "dimensionless": "",
}


def parse_unit(unit: str) -> pint.Unit:
    """Parse a unit string, raising :class:`UnitError` if pint cannot."""
    try:
        return UREG.Unit(unit)
    except Exception as exc:  # pint raises several distinct exception types
        raise UnitError(f"unknown or invalid unit {unit!r}: {exc}") from exc


def quantity(value: float, unit: str) -> pint.Quantity:
    """Build a pint quantity from a magnitude and unit string."""
    return Quantity(value, parse_unit(unit))


def convert(value: float, from_unit: str, to_unit: str) -> float:
    """Convert ``value`` from one unit to another, returning the magnitude.

    Raises :class:`UnitError` if the units are unknown or incompatible.
    """
    try:
        return quantity(value, from_unit).to(parse_unit(to_unit)).magnitude
    except pint.DimensionalityError as exc:
        raise UnitError(
            f"cannot convert {from_unit!r} to {to_unit!r}: incompatible dimensions"
        ) from exc


def dimensionality_of(unit: str):
    """Return the pint dimensionality container for a unit string."""
    return parse_unit(unit).dimensionality


def same_dimension(unit: str, reference: str) -> bool:
    """True if ``unit`` has the same dimensionality as ``reference``."""
    return dimensionality_of(unit) == dimensionality_of(reference)


def assert_dimension(unit: str, quantity_kind: str) -> None:
    """Assert that ``unit`` matches a named quantity in :data:`REFERENCE_UNITS`.

    ``quantity_kind`` is e.g. ``"mass_flow"`` or ``"temperature"``. Raises
    :class:`UnitError` on mismatch so callers get an actionable message.
    """
    if quantity_kind not in REFERENCE_UNITS:
        raise UnitError(f"unknown quantity kind {quantity_kind!r}")
    reference = REFERENCE_UNITS[quantity_kind]
    if not same_dimension(unit, reference):
        raise UnitError(
            f"unit {unit!r} is not a valid {quantity_kind} "
            f"(expected dimensions of {reference or 'dimensionless'!r})"
        )

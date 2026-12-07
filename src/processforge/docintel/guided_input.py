"""Guided engineering input: typed field schemas, unit validation, provenance.

When a coordinated change needs engineering information that is not in any imported
document (a standby pump's motor rating, a cable reference, a line size), the
platform must let the engineer supply it *explicitly* — never invent it. This
module defines:

* A reusable catalogue of typed :class:`FieldSpec` definitions (motor, electrical,
  line, valve), each with a label, unit, dimension and validation rules.
* :func:`requirements_for_change_set` — which fields a given change set needs,
  derived from the operations and the change set's own ``missing_inputs`` so the
  mechanism is reusable rather than hard-coded to one demo.
* :func:`validate_inputs` — validate and normalise submitted values (unit
  conversion for clean SI dimensions only), and classify every field as
  user-provided or an engineer-approved assumption. It never fills in a value: a
  required field left blank stays *missing*, keeping the proposal incomplete.

The six provenance/role distinctions the UI must keep separate are:
required, optional, user-provided, approved-assumption, unknown, and
unsupported-calculation (a value that would need an engineering calculation this
platform does not perform — reported, never guessed).
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from .model import ValueStatus


# --------------------------------------------------------------------------- units
# Only clean, linear SI dimensions are converted. Nominal pipe size (6" vs DN150)
# is NOT a linear conversion and is validated as a formatted string, never
# silently converted — doing otherwise would be an unsupported engineering claim.
_UNIT_FACTORS: dict[str, dict[str, float]] = {
    "power": {"kw": 1.0, "w": 0.001, "mw": 1000.0, "hp": 0.745699872},  # -> kW
    "voltage": {"v": 1.0, "kv": 1000.0},                                 # -> V
}
_CANON_UNIT = {"power": "kW", "voltage": "V"}


class UnitError(ValueError):
    """Raised when a quantity's unit cannot be understood for its dimension."""


def convert_quantity(value: float, unit: str, dimension: str) -> tuple[float, str]:
    """Convert ``value`` in ``unit`` to the canonical unit of ``dimension``.

    Supports only the dimensions in :data:`_UNIT_FACTORS` (power, voltage), which
    are exact linear SI scalings. Unknown dimension or unit raises :class:`UnitError`.
    """
    factors = _UNIT_FACTORS.get(dimension)
    if factors is None:
        raise UnitError(f"no unit conversion is defined for dimension {dimension!r}")
    key = unit.strip().casefold()
    if key not in factors:
        raise UnitError(f"unit {unit!r} is not valid for {dimension} "
                        f"(expected one of: {', '.join(sorted(factors))})")
    return round(value * factors[key], 9), _CANON_UNIT[dimension]


# --------------------------------------------------------------------------- schema
class FieldType(str, Enum):
    STRING = "string"
    NUMBER = "number"      # a dimensioned quantity (needs a unit when dimension set)
    TAG = "tag"            # an engineering identifier (validated shape, never invented)
    ENUM = "enum"
    BOOL = "bool"


class Requirement(str, Enum):
    REQUIRED = "required"   # needed for the operation to be a complete design
    OPTIONAL = "optional"   # enriches the proposal when supplied


class FieldSpec(BaseModel):
    """A typed, unit-aware input field the engineer may supply."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    field_type: FieldType
    requirement: Requirement = Requirement.OPTIONAL
    unit: str = ""            # canonical unit shown in the UI (e.g. "kW", "V")
    dimension: str = ""       # "power" | "voltage" | "" (no conversion)
    choices: list[str] = Field(default_factory=list)   # for ENUM
    pattern: str = ""         # regex a STRING/TAG value must match (full match)
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    help: str = ""
    # Which engineering record this populates, so the planner can route it.
    target: str = ""          # "motor" | "cable" | "standby_pump" | "line" | ...
    unsupported: bool = False  # supplying this would require a calc we do not perform


# Reusable field catalogue (keyed by field name). Not standby-pump specific.
_TAG_PATTERN = r"[A-Za-z]{1,6}-?\d{1,5}[A-Za-z]?"

FIELD_CATALOG: dict[str, FieldSpec] = {
    "motor_tag": FieldSpec(
        name="motor_tag", label="Motor tag", field_type=FieldType.TAG,
        requirement=Requirement.OPTIONAL, pattern=_TAG_PATTERN, target="motor",
        help="Identifier of the driver motor (e.g. M-101B). Required to add a motor-list entry."),
    "motor_power": FieldSpec(
        name="motor_power", label="Motor power rating", field_type=FieldType.NUMBER,
        requirement=Requirement.OPTIONAL, unit="kW", dimension="power",
        min_value=0.0, max_value=100000.0, target="motor",
        help="Rated shaft power. Enter a value and unit (kW, W, MW, hp)."),
    "motor_voltage": FieldSpec(
        name="motor_voltage", label="Motor voltage", field_type=FieldType.NUMBER,
        requirement=Requirement.OPTIONAL, unit="V", dimension="voltage",
        min_value=0.0, max_value=100000.0, target="motor",
        help="Supply voltage (V or kV)."),
    "motor_speed": FieldSpec(
        name="motor_speed", label="Motor speed", field_type=FieldType.NUMBER,
        requirement=Requirement.OPTIONAL, unit="rpm", dimension="",
        min_value=0.0, max_value=100000.0, target="motor",
        help="Rated speed in rpm."),
    "cable_ref": FieldSpec(
        name="cable_ref", label="Electrical cable reference", field_type=FieldType.TAG,
        requirement=Requirement.OPTIONAL, pattern=r"[A-Za-z0-9][A-Za-z0-9\-/.]{0,31}",
        target="cable",
        help="Cable schedule reference feeding the motor."),
    "suction_line_ref": FieldSpec(
        name="suction_line_ref", label="Suction line reference", field_type=FieldType.STRING,
        requirement=Requirement.OPTIONAL, pattern=r'[0-9A-Za-z"\-/.]{1,32}', target="line",
        help='Line number for the standby suction connection (e.g. 6"-CS-1002).'),
    "discharge_line_ref": FieldSpec(
        name="discharge_line_ref", label="Discharge line reference", field_type=FieldType.STRING,
        requirement=Requirement.OPTIONAL, pattern=r'[0-9A-Za-z"\-/.]{1,32}', target="line",
        help='Line number for the standby discharge connection.'),
    "pipe_size": FieldSpec(
        name="pipe_size", label="Pipe size (nominal)", field_type=FieldType.STRING,
        requirement=Requirement.OPTIONAL, pattern=r'(\d{1,3}")|(DN\d{2,4})|(\d{2,4}\s?mm)',
        target="line",
        help='Nominal size as 6", DN150 or 150 mm. Not converted between systems.'),
    "isolation_valve": FieldSpec(
        name="isolation_valve", label="Isolation valve arrangement", field_type=FieldType.STRING,
        requirement=Requirement.OPTIONAL, pattern=r".{1,120}", target="valve",
        help="Describe the isolation valves for the standby (free text, recorded verbatim)."),
    "check_valve": FieldSpec(
        name="check_valve", label="Check (non-return) valve required", field_type=FieldType.BOOL,
        requirement=Requirement.OPTIONAL, target="valve",
        help="Whether a non-return valve is required on the standby discharge."),
    "npsh_margin": FieldSpec(
        name="npsh_margin", label="NPSH / hydraulic verification", field_type=FieldType.STRING,
        requirement=Requirement.OPTIONAL, target="hydraulics", unsupported=True,
        help="Parallel-operation hydraulic/NPSH verification is not calculated by this "
             "platform; record the result of an external check here if available."),
    "connection_notes": FieldSpec(
        name="connection_notes", label="Connection notes", field_type=FieldType.STRING,
        requirement=Requirement.OPTIONAL, pattern=r".{0,500}", target="line",
        help="Any additional connection requirements, recorded verbatim."),
}


class RequirementSet(BaseModel):
    """The fields a specific change set asks the engineer to consider supplying."""

    model_config = ConfigDict(extra="forbid")

    operation: str
    subject: str = ""
    fields: list[FieldSpec] = Field(default_factory=list)


# Map a change set's missing-input phrasing / operation kinds to catalogue fields.
# Keyword → field names it unlocks. Deterministic and additive.
_MISSING_KEYWORDS: list[tuple[str, list[str]]] = [
    ("motor", ["motor_tag", "motor_power", "motor_voltage", "motor_speed"]),
    ("cable", ["cable_ref"]),
    ("electrical", ["cable_ref"]),
    ("line size", ["pipe_size"]),
    ("line sizes", ["pipe_size"]),
    ("suction", ["suction_line_ref"]),
    ("discharge", ["discharge_line_ref"]),
    ("tie-in", ["suction_line_ref", "discharge_line_ref", "connection_notes"]),
    ("isolation valve", ["isolation_valve"]),
    ("check (non-return) valve", ["check_valve"]),
    ("check valve", ["check_valve"]),
    ("npsh", ["npsh_margin"]),
    ("hydraulic", ["npsh_margin"]),
]


def requirements_for_change_set(change_set) -> RequirementSet:
    """Assemble the guided-input requirement set for a change set.

    Reusable: the fields are chosen from the catalogue by matching the change set's
    own ``missing_inputs`` text (and the presence of a standby-pump operation), not
    by hard-coding one workflow. Order is stable and de-duplicated.
    """
    names: list[str] = []
    subject = ""
    text = " \n ".join(change_set.missing_inputs).casefold()
    for keyword, fields in _MISSING_KEYWORDS:
        if keyword in text:
            names.extend(fields)
    # A standby-pump plan always offers the motor/electrical set even if the
    # phrasing changes, so the engineer can authorise a motor-list entry.
    if any(op.kind == "dxf_duplicate_block" for op in change_set.operations):
        names = ["motor_tag", "motor_power", "motor_voltage", "motor_speed",
                 "cable_ref", "suction_line_ref", "discharge_line_ref", "pipe_size",
                 "isolation_valve", "check_valve", "npsh_margin", "connection_notes"]
        if len(change_set.affected_entities) >= 2:
            subject = change_set.affected_entities[1]

    seen: set[str] = set()
    fields: list[FieldSpec] = []
    for n in names:
        if n in seen or n not in FIELD_CATALOG:
            continue
        seen.add(n)
        fields.append(FIELD_CATALOG[n])
    return RequirementSet(operation=change_set.title or "change", subject=subject, fields=fields)


# --------------------------------------------------------------------------- validate
class FieldValue(BaseModel):
    """One validated, provenance-stamped engineering input."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str = ""
    raw: Any = None
    value: Any = None          # normalised value (canonical unit for dimensioned numbers)
    unit: str = ""
    status: ValueStatus = ValueStatus.USER_PROVIDED
    valid: bool = True
    error: str = ""
    unsupported: bool = False


class GuidedInputResult(BaseModel):
    """Outcome of validating a set of guided inputs against a requirement set."""

    model_config = ConfigDict(extra="forbid")

    operation: str
    values: list[FieldValue] = Field(default_factory=list)
    unknown_fields: list[str] = Field(default_factory=list)
    invalid: list[str] = Field(default_factory=list)       # field names that failed validation
    missing_required: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when nothing submitted was invalid or unknown (missing-required is allowed)."""
        return not self.invalid and not self.unknown_fields

    def by_name(self) -> dict[str, FieldValue]:
        return {v.name: v for v in self.values if v.valid}

    def by_target(self) -> dict[str, list[FieldValue]]:
        out: dict[str, list[FieldValue]] = {}
        for v in self.values:
            if not v.valid:
                continue
            spec = FIELD_CATALOG.get(v.name)
            out.setdefault(spec.target if spec else "", []).append(v)
        return out


def _coerce_number(raw: Any) -> float:
    if isinstance(raw, bool):
        raise ValueError("expected a number, got a boolean")
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    m = re.match(r"^[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s)
    if not m:
        raise ValueError(f"{raw!r} is not a number")
    return float(m.group(0))


def _validate_one(spec: FieldSpec, raw: Any, unit: str, approved: bool) -> FieldValue:
    status = ValueStatus.APPROVED_ASSUMPTION if approved else ValueStatus.USER_PROVIDED
    fv = FieldValue(name=spec.name, label=spec.label, raw=raw, unit=spec.unit,
                    status=status, unsupported=spec.unsupported)
    try:
        if spec.field_type is FieldType.NUMBER:
            num = _coerce_number(raw)
            if spec.dimension:
                use_unit = (unit or spec.unit)
                num, canon = convert_quantity(num, use_unit, spec.dimension)
                fv.unit = canon
            if spec.min_value is not None and num < spec.min_value:
                raise ValueError(f"{num} is below the minimum {spec.min_value}")
            if spec.max_value is not None and num > spec.max_value:
                raise ValueError(f"{num} is above the maximum {spec.max_value}")
            fv.value = num
        elif spec.field_type is FieldType.BOOL:
            if isinstance(raw, bool):
                fv.value = raw
            else:
                s = str(raw).strip().casefold()
                if s in ("true", "yes", "y", "1", "required"):
                    fv.value = True
                elif s in ("false", "no", "n", "0", "not required"):
                    fv.value = False
                else:
                    raise ValueError(f"{raw!r} is not a yes/no value")
        elif spec.field_type is FieldType.ENUM:
            s = str(raw).strip()
            if s not in spec.choices:
                raise ValueError(f"{s!r} is not one of {spec.choices}")
            fv.value = s
        else:  # STRING or TAG
            s = str(raw).strip()
            if not s:
                raise ValueError("value is empty")
            if spec.pattern and not re.fullmatch(spec.pattern, s):
                raise ValueError(f"{s!r} does not match the expected format")
            fv.value = s
    except (ValueError, UnitError) as exc:
        fv.valid = False
        fv.error = str(exc)
    return fv


def validate_inputs(
    req_set: RequirementSet,
    submitted: dict[str, Any],
    *,
    units: Optional[dict[str, str]] = None,
    approved_assumptions: Optional[list[str]] = None,
) -> GuidedInputResult:
    """Validate ``submitted`` values against ``req_set``.

    ``units`` optionally gives the unit the engineer typed per numeric field.
    ``approved_assumptions`` lists the field names the engineer has explicitly
    marked as approved assumptions (stamped :data:`ValueStatus.APPROVED_ASSUMPTION`);
    everything else valid is :data:`ValueStatus.USER_PROVIDED`. Never invents a value.
    """
    units = units or {}
    approved = set(approved_assumptions or [])
    specs = {f.name: f for f in req_set.fields}
    result = GuidedInputResult(operation=req_set.operation)

    for name, raw in submitted.items():
        spec = specs.get(name) or FIELD_CATALOG.get(name)
        if spec is None:
            result.unknown_fields.append(name)
            result.errors.append(f"unknown field {name!r}")
            continue
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue  # treated as not supplied; never an invalid value
        fv = _validate_one(spec, raw, units.get(name, ""), name in approved)
        result.values.append(fv)
        if not fv.valid:
            result.invalid.append(name)
            result.errors.append(f"{spec.label}: {fv.error}")

    supplied_ok = {v.name for v in result.values if v.valid}
    for f in req_set.fields:
        if f.requirement is Requirement.REQUIRED and f.name not in supplied_ok:
            result.missing_required.append(f.name)
    return result


__all__ = [
    "UnitError",
    "convert_quantity",
    "FieldType",
    "Requirement",
    "FieldSpec",
    "FIELD_CATALOG",
    "RequirementSet",
    "requirements_for_change_set",
    "FieldValue",
    "GuidedInputResult",
    "validate_inputs",
]

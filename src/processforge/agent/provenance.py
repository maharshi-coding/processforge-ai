"""Engineering input provenance.

Classifies the **source** of every material parameter a proposal would write, so the
agent cannot silently slip invented values into the engineering model. The
classification is deterministic; the deterministic calc/validation engines stay
authoritative. Sources:

* ``USER_PROVIDED``      — the value matches a quantity in the user's request.
* ``DERIVED_VERIFIED``   — an outlet value whose conservation balance closes.
* ``DERIVED_UNVERIFIED`` — an outlet value whose balance does **not** close.
* ``ASSUMPTION``         — a value the user explicitly approved.
* ``UNKNOWN``            — a missing/absent value.
* ``UNSUPPORTED_AI``     — present, with no legitimate source → flagged, and stripped
                           on apply unless the user approves it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional

from ..calc.balances import energy_balance_around, mass_balance_around
from ..calc.errors import CalculationError
from ..domain.models import Project, Stream
from ..domain.units import REFERENCE_UNITS, UnitError, convert, same_dimension


class Provenance(str, Enum):
    USER_PROVIDED = "user_provided"
    DERIVED_VERIFIED = "derived_verified"
    DERIVED_UNVERIFIED = "derived_unverified"
    ASSUMPTION = "assumption"
    UNKNOWN = "unknown"
    UNSUPPORTED_AI = "unsupported_ai"


# Quantity kinds we track for user-value matching, with their canonical units.
_KINDS = [
    ("mass_flow", "kg/s"),
    ("temperature", "K"),
    ("pressure", "Pa"),
    ("cp", "J/(kg*K)"),
]
# Properties a deterministic tool can legitimately derive for an OUTLET stream.
_DERIVABLE = {"mass_flow", "temperature"}
_ENERGY_REL_TOL = 1e-3

# number followed by a unit token (handles kg/s, degC, kJ/(kg*K), kPa, Pa, …).
_NUM_UNIT = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*([A-Za-z°][A-Za-z0-9°]*(?:/\([^)]*\)|/[A-Za-z0-9^*]+)?)"
)


@dataclass
class ProvItem:
    entity: str
    entity_kind: str  # "stream" | "equipment"
    property: str
    value: str
    provenance: Provenance
    justification: str

    @property
    def flagged(self) -> bool:
        return self.provenance == Provenance.UNSUPPORTED_AI

    def key(self) -> tuple[str, str]:
        return (self.entity, self.property)

    def as_dict(self) -> dict:
        return {
            "entity": self.entity, "entity_kind": self.entity_kind,
            "property": self.property, "value": self.value,
            "provenance": self.provenance.value, "justification": self.justification,
        }


@dataclass
class ProvenanceReport:
    items: list[ProvItem] = field(default_factory=list)

    def unsupported(self) -> list[ProvItem]:
        return [i for i in self.items if i.flagged]

    def counts(self) -> dict[str, int]:
        out = {p.value: 0 for p in Provenance}
        for i in self.items:
            out[i.provenance.value] += 1
        return out

    def to_list(self) -> list[dict]:
        return [i.as_dict() for i in self.items]


def _canon(value: float, unit: str) -> Optional[tuple[str, float]]:
    """Map a (value, unit) to (kind, canonical magnitude) for a tracked kind, else None."""
    for kind, ref in _KINDS:
        try:
            if same_dimension(unit, ref):
                return (kind, convert(value, unit, ref))
        except UnitError:
            continue
    return None


def extract_user_quantities(request: str) -> list[tuple[str, float]]:
    """Dimensioned numeric quantities stated in the user's request."""
    out: list[tuple[str, float]] = []
    for num, unit in _NUM_UNIT.findall(request or ""):
        try:
            c = _canon(float(num), unit.strip())
        except Exception:
            c = None
        if c is not None:
            out.append(c)
    return out


def _matches_user(value: float, unit: str, user_quants: list[tuple[str, float]]) -> bool:
    c = _canon(value, unit)
    if c is None:
        return False
    kind, mag = c
    return any(k == kind and math.isclose(mag, m, rel_tol=1e-6, abs_tol=1e-9)
              for k, m in user_quants)


def _derived_outlet(project: Project, stream: Stream, prop: str) -> tuple[Provenance, str]:
    node = stream.source
    try:
        if prop == "mass_flow":
            r = mass_balance_around(project, node)
        else:
            r = energy_balance_around(project, node, rel_tol=_ENERGY_REL_TOL)
    except CalculationError as exc:
        return Provenance.DERIVED_UNVERIFIED, f"outlet {prop} of {node}; could not verify ({exc})"
    if r.balanced:
        return (Provenance.DERIVED_VERIFIED,
                f"outlet {prop}; conservation balance around {node} closes (residual {r.residual:.3g})")
    return (Provenance.DERIVED_UNVERIFIED,
            f"outlet {prop}; balance around {node} does NOT close (residual {r.residual:.3g})")


def _component_named(comp_id: str, request: str) -> bool:
    return re.search(rf"\b{re.escape(comp_id)}\b", request or "", re.IGNORECASE) is not None


def analyze_provenance(
    project: Project,
    request: str,
    *,
    approved: Iterable[tuple[str, str]] = (),
) -> ProvenanceReport:
    """Classify the source of every material parameter currently in ``project``."""
    approved_set = {tuple(a) for a in approved}
    user_q = extract_user_quantities(request)
    eq_ids = {e.id for e in project.equipment}
    report = ProvenanceReport()

    for s in project.streams:
        props = [("mass_flow", s.mass_flow), ("temperature", s.temperature),
                 ("pressure", s.pressure), ("cp", s.cp)]
        for name, uv in props:
            if uv is None:
                if name in ("mass_flow", "temperature"):
                    report.items.append(ProvItem(
                        s.id, "stream", name, "—", Provenance.UNKNOWN,
                        "no value provided (missing input)"))
                continue
            value_repr = f"{uv.value:g} {uv.unit}".strip()
            key = (s.id, name)
            if key in approved_set:
                prov, why = Provenance.ASSUMPTION, "user-approved assumption"
            elif _matches_user(uv.value, uv.unit, user_q):
                prov, why = Provenance.USER_PROVIDED, "matches a value in the request"
            elif name in _DERIVABLE and s.source in eq_ids:
                prov, why = _derived_outlet(project, s, name)
            else:
                prov, why = (Provenance.UNSUPPORTED_AI,
                             f"{name} not in the request and not a verified derivation")
            report.items.append(ProvItem(s.id, "stream", name, value_repr, prov, why))

        if s.composition:
            key = (s.id, "composition")
            comp_repr = ", ".join(f"{k}={v:g}" for k, v in sorted(s.composition.items()))
            if key in approved_set:
                prov, why = Provenance.ASSUMPTION, "user-approved assumption"
            elif all(_component_named(c, request) for c in s.composition):
                prov, why = Provenance.USER_PROVIDED, "components named in the request"
            else:
                missing = [c for c in s.composition if not _component_named(c, request)]
                prov, why = (Provenance.UNSUPPORTED_AI,
                             f"component(s) {missing} not named in the request")
            report.items.append(ProvItem(s.id, "stream", "composition", comp_repr, prov, why))

    return report


def strip_unsupported(
    project: Project,
    report: ProvenanceReport,
    *,
    approved: Iterable[tuple[str, str]] = (),
) -> list[dict]:
    """Remove flagged (unsupported) parameters from ``project`` so they never persist.

    ``approved`` keys are kept (recorded as user assumptions). Returns what was stripped.
    """
    approved_set = {tuple(a) for a in approved}
    stripped: list[dict] = []
    for item in report.unsupported():
        if item.key() in approved_set:
            continue
        if item.entity_kind != "stream":
            continue
        s = project.stream_by_id(item.entity)
        if s is None:
            continue
        if item.property == "composition":
            s.composition = {}
        elif item.property in ("mass_flow", "temperature", "pressure", "cp"):
            setattr(s, item.property, None)
        else:
            continue
        stripped.append({"entity": item.entity, "property": item.property, "value": item.value})
    return stripped


__all__ = [
    "Provenance", "ProvItem", "ProvenanceReport",
    "analyze_provenance", "strip_unsupported", "extract_user_quantities",
]

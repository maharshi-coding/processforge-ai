"""Engineering input provenance.

Classifies the **source** of every material parameter a proposal would write, so the
agent cannot silently slip invented values into the engineering model. The
classification is deterministic; the deterministic calc/validation engines stay
authoritative. Sources:

* ``USER_PROVIDED``      — the value matches a quantity in the user's request.
* ``DERIVED_VERIFIED``   — an outlet value whose conservation balance closes **and**
                           whose inputs are themselves authorized.
* ``DERIVED_UNVERIFIED`` — an outlet value whose balance does not close, cannot be
                           evaluated, or rests on unauthorized (fabricated) inputs.
* ``ASSUMPTION``         — a value the user explicitly approved.
* ``UNKNOWN``            — a missing/absent value.
* ``UNSUPPORTED_AI``     — present, with no legitimate source.

Both ``UNSUPPORTED_AI`` and ``DERIVED_UNVERIFIED`` values are *stripped* on apply
unless the user explicitly approves them: neither is evidence-backed engineering
data. A conservation balance that closes over fabricated inputs is only
mathematically consistent — it does **not** authorize those inputs, so it cannot
promote a derived value to ``DERIVED_VERIFIED``.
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
from ..domain.units import UnitError, convert, same_dimension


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
_SCALAR_PROPS = ("mass_flow", "temperature", "pressure", "cp")
_ENERGY_REL_TOL = 1e-3

# A derived value may only count as VERIFIED when every value feeding its balance is
# itself trustworthy: supplied by the user, approved by the engineer, or already a
# verified derivation. Mathematical closure alone is NOT in this set.
_AUTHORIZED_INPUT = frozenset(
    {Provenance.USER_PROVIDED, Provenance.ASSUMPTION, Provenance.DERIVED_VERIFIED}
)
# Values that never persist unless explicitly approved (not evidence-backed).
_STRIPPABLE = frozenset({Provenance.UNSUPPORTED_AI, Provenance.DERIVED_UNVERIFIED})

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
        """True when the value is not evidence-backed (removed on apply unless approved)."""
        return self.provenance in _STRIPPABLE

    def key(self) -> tuple[str, str]:
        return (self.entity, self.property)

    def as_dict(self) -> dict:
        return {
            "entity": self.entity, "entity_kind": self.entity_kind,
            "property": self.property, "value": self.value,
            "provenance": self.provenance.value, "justification": self.justification,
            "flagged": self.flagged,
        }


@dataclass
class ProvenanceReport:
    items: list[ProvItem] = field(default_factory=list)

    def unsupported(self) -> list[ProvItem]:
        """Values with no source at all (a strict subset of :meth:`strippable`)."""
        return [i for i in self.items if i.provenance == Provenance.UNSUPPORTED_AI]

    def strippable(self) -> list[ProvItem]:
        """Values that must not persist unless explicitly approved."""
        return [i for i in self.items if i.provenance in _STRIPPABLE]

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


def _balance_input_keys(
    project: Project, node: str, stream: Stream, prop: str
) -> list[tuple[str, str]]:
    """The ``(stream_id, property)`` values a balance for ``stream.prop`` consumes.

    For a mass balance this is every other connected stream's mass flow. For a
    sensible-heat energy balance it is every other connected stream's mass flow,
    temperature and cp, plus the derived stream's own mass flow and cp (the outlet
    temperature is the unknown being solved for).
    """
    connected = [*project.inlets(node), *project.outlets(node)]
    others = [s for s in connected if s.id != stream.id]
    if prop == "mass_flow":
        return [(o.id, "mass_flow") for o in others]
    keys: list[tuple[str, str]] = []
    for o in others:
        keys += [(o.id, "mass_flow"), (o.id, "temperature"), (o.id, "cp")]
    keys += [(stream.id, "mass_flow"), (stream.id, "cp")]
    return keys


def _derived_outlet(
    project: Project,
    stream: Stream,
    prop: str,
    classified: dict[tuple[str, str], Provenance],
) -> tuple[Provenance, str]:
    """Classify an outlet derivation.

    A derivation is ``DERIVED_VERIFIED`` only when BOTH (a) the conservation balance
    closes and (b) every value feeding that balance is itself authorized. A balance
    that closes over fabricated inputs is mathematically consistent but not
    evidence-backed, so it stays ``DERIVED_UNVERIFIED``.
    """
    node = stream.source
    input_keys = _balance_input_keys(project, node, stream, prop)
    unauthorized = [k for k in input_keys if classified.get(k) not in _AUTHORIZED_INPUT]
    try:
        if prop == "mass_flow":
            r = mass_balance_around(project, node)
        else:
            r = energy_balance_around(project, node, rel_tol=_ENERGY_REL_TOL)
    except CalculationError as exc:
        return Provenance.DERIVED_UNVERIFIED, f"outlet {prop} of {node}; could not verify ({exc})"
    if not r.balanced:
        return (Provenance.DERIVED_UNVERIFIED,
                f"outlet {prop}; balance around {node} does NOT close (residual {r.residual:.3g})")
    if unauthorized:
        pretty = ", ".join(f"{sid}.{p}" for sid, p in unauthorized)
        return (Provenance.DERIVED_UNVERIFIED,
                f"outlet {prop}; balance around {node} closes but rests on "
                f"unauthorized input(s): {pretty}")
    return (Provenance.DERIVED_VERIFIED,
            f"outlet {prop}; conservation balance around {node} closes "
            f"(residual {r.residual:.3g}) from authorized inputs")


def _component_named(comp_id: str, request: str) -> bool:
    return re.search(rf"\b{re.escape(comp_id)}\b", request or "", re.IGNORECASE) is not None


def analyze_provenance(
    project: Project,
    request: str,
    *,
    approved: Iterable[tuple[str, str]] = (),
) -> ProvenanceReport:
    """Classify the source of every material parameter currently in ``project``.

    Classification runs in dependency order so a derivation can check that the values
    feeding its balance are themselves authorized: directly-classifiable scalars
    first, then outlet mass-flow derivations, then outlet temperature derivations
    (which may depend on the outlet mass flow).
    """
    approved_set = {tuple(a) for a in approved}
    user_q = extract_user_quantities(request)
    eq_ids = {e.id for e in project.equipment}
    classified: dict[tuple[str, str], Provenance] = {}
    items: dict[tuple[str, str], ProvItem] = {}

    def _value_repr(uv) -> str:
        return f"{uv.value:g} {uv.unit}".strip()

    def _direct(sid: str, prop: str, uv) -> tuple[Provenance, str]:
        if (sid, prop) in approved_set:
            return Provenance.ASSUMPTION, "user-approved assumption"
        if _matches_user(uv.value, uv.unit, user_q):
            return Provenance.USER_PROVIDED, "matches a value in the request"
        return (Provenance.UNSUPPORTED_AI,
                f"{prop} not in the request and not a verified derivation")

    def _record(sid: str, prop: str, value_repr: str, prov: Provenance, why: str) -> None:
        classified[(sid, prop)] = prov
        items[(sid, prop)] = ProvItem(sid, "stream", prop, value_repr, prov, why)

    # Pass 1: unknowns + every directly-classifiable scalar. An outlet's derivable
    # mass_flow/temperature are deferred to passes 2/3.
    for s in project.streams:
        is_outlet = s.source in eq_ids
        for prop in _SCALAR_PROPS:
            uv = getattr(s, prop)
            if uv is None:
                if prop in ("mass_flow", "temperature"):
                    _record(s.id, prop, "—", Provenance.UNKNOWN, "no value provided (missing input)")
                continue
            if is_outlet and prop in _DERIVABLE:
                continue
            prov, why = _direct(s.id, prop, uv)
            _record(s.id, prop, _value_repr(uv), prov, why)

    def _classify_outlet(prop: str) -> None:
        for s in project.streams:
            if s.source not in eq_ids:
                continue
            uv = getattr(s, prop)
            if uv is None:
                continue
            if (s.id, prop) in approved_set:
                prov, why = Provenance.ASSUMPTION, "user-approved assumption"
            elif _matches_user(uv.value, uv.unit, user_q):
                prov, why = Provenance.USER_PROVIDED, "matches a value in the request"
            else:
                prov, why = _derived_outlet(project, s, prop, classified)
            _record(s.id, prop, _value_repr(uv), prov, why)

    _classify_outlet("mass_flow")     # Pass 2
    _classify_outlet("temperature")   # Pass 3 (may depend on the outlet mass flow)

    # Composition.
    for s in project.streams:
        if not s.composition:
            continue
        comp_repr = ", ".join(f"{k}={v:g}" for k, v in sorted(s.composition.items()))
        if (s.id, "composition") in approved_set:
            prov, why = Provenance.ASSUMPTION, "user-approved assumption"
        elif all(_component_named(c, request) for c in s.composition):
            prov, why = Provenance.USER_PROVIDED, "components named in the request"
        else:
            missing = [c for c in s.composition if not _component_named(c, request)]
            prov, why = (Provenance.UNSUPPORTED_AI,
                         f"component(s) {missing} not named in the request")
        _record(s.id, "composition", comp_repr, prov, why)

    # Emit in a stable order: stream order, then property order.
    order = {p: i for i, p in enumerate((*_SCALAR_PROPS, "composition"))}
    stream_index = {s.id: i for i, s in enumerate(project.streams)}
    report = ProvenanceReport()
    for key in sorted(items, key=lambda k: (stream_index.get(k[0], 1 << 30), order.get(k[1], 99))):
        report.items.append(items[key])
    return report


def strip_unsupported(
    project: Project,
    report: ProvenanceReport,
    *,
    approved: Iterable[tuple[str, str]] = (),
) -> list[dict]:
    """Remove non-evidence-backed parameters from ``project`` so they never persist.

    Both ``UNSUPPORTED_AI`` (no source) and ``DERIVED_UNVERIFIED`` (a derivation that
    does not close, cannot be evaluated, or rests on fabricated inputs) are removed
    unless the user explicitly approved them. ``DERIVED_VERIFIED`` values — genuine
    derivations from authorized inputs — are preserved. Returns what was stripped.
    """
    approved_set = {tuple(a) for a in approved}
    stripped: list[dict] = []
    for item in report.strippable():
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
        stripped.append({
            "entity": item.entity, "property": item.property,
            "value": item.value, "provenance": item.provenance.value,
            "justification": item.justification,
        })
    return stripped


__all__ = [
    "Provenance", "ProvItem", "ProvenanceReport",
    "analyze_provenance", "strip_unsupported", "extract_user_quantities",
]

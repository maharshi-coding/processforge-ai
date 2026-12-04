"""Conservation-law calculations: mass balance and sensible-heat energy balance.

Every result carries:
  * a numeric residual and a *relative* residual,
  * a ``balanced`` verdict against explicit tolerances,
  * an ``assumptions`` list (what we had to assume), and
  * an ``inputs`` list of the stream/param ids that produced the number (provenance).

The functions raise :class:`~processforge.calc.errors.CalculationError` subclasses
when inputs are missing or unphysical rather than returning a misleading number.
"""

from __future__ import annotations

import math

from pydantic import BaseModel, Field

from ..domain.models import EquipmentKind, Project, Stream
from .errors import MissingDataError, NumericalError, UnsupportedConfigurationError
from .streams import normalize_composition, total_mass_flow_kg_s

# Default engineering tolerances. Relative tolerance is the primary gate; the
# absolute floor stops tiny flows from tripping the relative test.
DEFAULT_REL_TOL = 1e-6
DEFAULT_ABS_TOL = 1e-9
DEFAULT_T_REF_K = 298.15  # 25 degC reference for sensible-heat enthalpy


class ComponentResidual(BaseModel):
    component: str
    mass_in: float
    mass_out: float
    residual: float
    relative_residual: float


class MassBalanceResult(BaseModel):
    node: str
    basis: str = "kg/s"
    total_in: float
    total_out: float
    residual: float
    relative_residual: float
    balanced: bool
    rel_tol: float
    abs_tol: float
    components: list[ComponentResidual] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list)


class EnergyBalanceResult(BaseModel):
    node: str
    basis: str = "W"
    enthalpy_in: float
    enthalpy_out: float
    duty: float
    residual: float
    relative_residual: float
    balanced: bool
    rel_tol: float
    reference_temperature_k: float
    assumptions: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list)


def _relative(residual: float, scale: float) -> float:
    if scale <= 0:
        return 0.0 if abs(residual) == 0 else math.inf
    return abs(residual) / scale


def mass_balance_around(
    project: Project,
    eq_id: str,
    *,
    rel_tol: float = DEFAULT_REL_TOL,
    abs_tol: float = DEFAULT_ABS_TOL,
) -> MassBalanceResult:
    """Overall (and, where possible, per-component) mass balance around a node."""
    if project.equipment_by_id(eq_id) is None:
        raise MissingDataError(f"no equipment with id {eq_id!r}", entity=eq_id)

    inlets = project.inlets(eq_id)
    outlets = project.outlets(eq_id)
    if not inlets and not outlets:
        raise MissingDataError("node has no connected streams", entity=eq_id)

    assumptions: list[str] = []
    inputs: list[str] = [s.id for s in (*inlets, *outlets)]

    total_in = sum(total_mass_flow_kg_s(s) for s in inlets)
    total_out = sum(total_mass_flow_kg_s(s) for s in outlets)
    residual = total_in - total_out
    scale = max(total_in, total_out, abs_tol)
    rel = _relative(residual, scale)
    balanced = abs(residual) <= abs_tol or rel <= rel_tol

    components = _component_residuals(inlets, outlets, rel_tol, abs_tol, assumptions)

    return MassBalanceResult(
        node=eq_id,
        total_in=total_in,
        total_out=total_out,
        residual=residual,
        relative_residual=rel,
        balanced=balanced,
        rel_tol=rel_tol,
        abs_tol=abs_tol,
        components=components,
        assumptions=assumptions,
        inputs=inputs,
    )


def _component_residuals(
    inlets: list[Stream],
    outlets: list[Stream],
    rel_tol: float,
    abs_tol: float,
    assumptions: list[str],
) -> list[ComponentResidual]:
    connected = [*inlets, *outlets]
    # Per-component balance is only meaningful if every connected stream declares a
    # composition. Otherwise we would be assuming zeros, which could mask an error.
    if any(not s.composition for s in connected):
        if any(s.composition for s in connected):
            assumptions.append(
                "per-component balance skipped: at least one connected stream "
                "has no composition"
            )
        return []

    comp_ids: set[str] = set()
    for s in connected:
        comp_ids.update(s.composition)

    results: list[ComponentResidual] = []
    for comp_id in sorted(comp_ids):
        m_in = _component_flow(inlets, comp_id)
        m_out = _component_flow(outlets, comp_id)
        res = m_in - m_out
        scale = max(m_in, m_out, abs_tol)
        results.append(
            ComponentResidual(
                component=comp_id,
                mass_in=m_in,
                mass_out=m_out,
                residual=res,
                relative_residual=_relative(res, scale),
            )
        )
    return results


def _component_flow(streams: list[Stream], comp_id: str) -> float:
    total = 0.0
    for s in streams:
        normalized, _ = normalize_composition(s.composition)
        total += total_mass_flow_kg_s(s) * normalized.get(comp_id, 0.0)
    return total


def _resolve_cp_j_per_kg_k(project: Project, stream: Stream, assumptions: list[str]) -> float:
    """Resolve a stream specific heat in J/(kg·K).

    Preference order: explicit stream cp → component-mass-weighted average from
    component cp values → error. Each path records an assumption.
    """
    if stream.cp is not None:
        return stream.cp.to("J/(kg*K)")

    if stream.composition and all(
        (c := project.component_by_id(cid)) is not None and c.cp is not None
        for cid in stream.composition
    ):
        normalized, _ = normalize_composition(stream.composition)
        cp = 0.0
        for cid, frac in normalized.items():
            comp = project.component_by_id(cid)
            assert comp is not None and comp.cp is not None  # guarded above
            cp += frac * comp.cp.to("J/(kg*K)")
        assumptions.append(
            f"cp for stream {stream.id!r} taken as mass-weighted component average"
        )
        return cp

    raise MissingDataError(
        "no specific heat (cp) available on stream or its components",
        entity=stream.id,
    )


def _enthalpy_flow_w(project: Project, stream: Stream, t_ref_k: float, assumptions: list[str]) -> float:
    """Sensible-heat enthalpy flow (W) relative to the reference temperature."""
    if stream.temperature is None:
        raise MissingDataError("stream has no temperature", entity=stream.id)
    m = total_mass_flow_kg_s(stream)
    t_k = stream.temperature.to("K")
    cp = _resolve_cp_j_per_kg_k(project, stream, assumptions)
    return m * cp * (t_k - t_ref_k)


def energy_balance_around(
    project: Project,
    eq_id: str,
    *,
    rel_tol: float = DEFAULT_REL_TOL,
    t_ref_k: float = DEFAULT_T_REF_K,
) -> EnergyBalanceResult:
    """Sensible-heat energy balance: H_in + duty - H_out.

    ``duty`` (W) is read from the equipment ``duty`` parameter if present (positive =
    heat added to the process stream). Work-adding devices can carry a ``power``
    parameter, which is summed into the duty. This is a deliberately simple
    sensible-heat model; latent heat, reaction enthalpy, and pressure-enthalpy
    effects are out of scope for V1 and recorded as assumptions.
    """
    eq = project.equipment_by_id(eq_id)
    if eq is None:
        raise MissingDataError(f"no equipment with id {eq_id!r}", entity=eq_id)

    inlets = project.inlets(eq_id)
    outlets = project.outlets(eq_id)
    if not inlets or not outlets:
        raise MissingDataError(
            "energy balance needs at least one inlet and one outlet", entity=eq_id
        )

    assumptions: list[str] = [
        "sensible-heat only (no latent heat, reaction, or pressure-enthalpy terms)",
        f"reference temperature = {t_ref_k} K",
    ]
    inputs: list[str] = [s.id for s in (*inlets, *outlets)]

    h_in = sum(_enthalpy_flow_w(project, s, t_ref_k, assumptions) for s in inlets)
    h_out = sum(_enthalpy_flow_w(project, s, t_ref_k, assumptions) for s in outlets)

    duty = 0.0
    for pname in ("duty", "power"):
        if pname in eq.params:
            duty += eq.params[pname].to("W")
            inputs.append(f"{eq_id}.{pname}")

    residual = (h_in + duty) - h_out
    if not math.isfinite(residual):
        raise NumericalError("energy balance produced a non-finite value", entity=eq_id)
    scale = max(abs(h_in), abs(h_out), abs(duty), 1.0)
    rel = _relative(residual, scale)
    balanced = rel <= rel_tol

    return EnergyBalanceResult(
        node=eq_id,
        enthalpy_in=h_in,
        enthalpy_out=h_out,
        duty=duty,
        residual=residual,
        relative_residual=rel,
        balanced=balanced,
        rel_tol=rel_tol,
        reference_temperature_k=t_ref_k,
        assumptions=assumptions,
        inputs=inputs,
    )


class OutletSolution(BaseModel):
    """Deterministically solved state of a node's single outlet stream.

    All quantities are SI (``kg/s``, ``K``, ``W``, ``J/(kg·K)``). ``equations`` and
    ``assumptions`` record exactly how the numbers were obtained so the result is
    auditable and never a black box.
    """

    node: str
    outlet_stream: str
    outlet_mass_flow_kg_s: float
    outlet_temperature_k: float
    outlet_temperature_degc: float
    outlet_cp_j_per_kg_k: float
    outlet_cp_assumed: bool
    duty_w: float
    equations: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list)


# Equipment kinds whose single-outlet *adiabatic* sensible-heat energy balance is the
# governing equation for the outlet. These are the only kinds the solver will solve with
# no driving term. A single outlet is NOT sufficient evidence that this equation applies.
SOLVER_ADIABATIC_KINDS = frozenset({EquipmentKind.MIXER, EquipmentKind.TANK})


def sensible_heat_outlet_supported(eq) -> bool:
    """Whether :func:`solve_outlet_state` is a valid model for ``eq``'s outlet.

    True for adiabatic mixing (mixer/tank) and for a heat exchanger that carries a
    specified heat duty/power (then the energy balance has a driving term and is
    determinate). False for pressure/work devices (pump, compressor, valve), reaction or
    phase devices (reactor, separator), and a duty-less heat exchanger — their outlet
    state depends on inputs the sensible-heat engine does not model.
    """
    if eq.kind in SOLVER_ADIABATIC_KINDS:
        return True
    if eq.kind is EquipmentKind.HEAT_EXCHANGER:
        return "duty" in eq.params or "power" in eq.params
    return False


def unsupported_outlet_reason(eq) -> str:
    """Human-readable reason the sensible-heat solver does not cover ``eq`` (single-outlet)."""
    k = eq.kind
    if k in (EquipmentKind.REACTOR, EquipmentKind.SEPARATOR):
        return (f"{k.value} involves reaction or phase behaviour the sensible-heat solver "
                "does not model")
    if k is EquipmentKind.HEAT_EXCHANGER:
        return ("heat_exchanger outlet temperature needs a specified heat duty; none is "
                "given, so the sensible-heat solver cannot determine it (refusing rather "
                "than assuming an adiabatic pass-through)")
    if k in (EquipmentKind.PUMP, EquipmentKind.COMPRESSOR, EquipmentKind.VALVE):
        return (f"{k.value} outlet state depends on shaft work / pressure-enthalpy effects "
                "the sensible-heat solver does not model")
    return f"{k.value} is not covered by the sensible-heat solver"


def solve_outlet_state(
    project: Project,
    eq_id: str,
    *,
    t_ref_k: float = DEFAULT_T_REF_K,
) -> OutletSolution:
    """Solve the single unknown outlet of a node from conservation laws.

    This is a deterministic **solver** (it computes the unknowns), unlike
    :func:`mass_balance_around` / :func:`energy_balance_around`, which only *verify* an
    already-populated flowsheet. It is the authority on the arithmetic so the language
    model never has to do it.

    Method (steady state, no reaction / phase change / shaft work):

    * overall mass balance (single outlet):  ``m_out = Σ m_in``
    * sensible-heat energy balance:          ``m_out·cp_out·(T_out − T_ref)
                                               = Σ m_i·cp_i·(T_i − T_ref) + duty``
      solved for ``T_out``. ``duty`` (W) is read from the equipment ``duty``/``power``
      parameters (0 for an adiabatic node).

    Assumptions: steady state; sensible heat only; the outlet ``cp`` is the inlet
    mass-flow-weighted mean unless the outlet already declares one. These are recorded
    on the result.

    Raises :class:`MissingDataError` rather than inventing anything when the node does
    not have exactly one outlet, has no inlet, or any inlet is missing a mass flow,
    temperature, or resolvable ``cp``; raises :class:`NumericalError` on a non-finite
    or non-physical (``m_out·cp_out ≤ 0``) result.
    """
    eq = project.equipment_by_id(eq_id)
    if eq is None:
        raise MissingDataError(f"no equipment with id {eq_id!r}", entity=eq_id)

    inlets = project.inlets(eq_id)
    outlets = project.outlets(eq_id)
    if not inlets:
        raise MissingDataError("solver needs at least one inlet stream", entity=eq_id)
    if len(outlets) != 1:
        raise MissingDataError(
            f"solver needs exactly one outlet stream, found {len(outlets)}", entity=eq_id
        )
    outlet = outlets[0]

    # Governing-equation guard: a single outlet is not sufficient evidence that the
    # adiabatic sensible-heat balance applies. Refuse pressure/work devices, reaction or
    # phase devices, and a duty-less heat exchanger rather than return a misleading
    # adiabatic pass-through. This protects the model-invoked tool AND the automatic pass.
    if not sensible_heat_outlet_supported(eq):
        raise UnsupportedConfigurationError(unsupported_outlet_reason(eq), entity=eq_id)

    assumptions: list[str] = [
        "steady state; sensible heat only (no latent heat, reaction, or pressure-enthalpy terms)",
        f"reference temperature = {t_ref_k} K",
    ]
    inputs: list[str] = [s.id for s in inlets] + [outlet.id]

    # Every inlet must be fully specified; _resolve/_enthalpy raise MissingDataError
    # (propagated) if not — we never fabricate a missing inlet value.
    m_out = sum(total_mass_flow_kg_s(s) for s in inlets)
    sum_m_cp = 0.0   # Σ m_i·cp_i  (W/K)
    h_in = 0.0       # Σ m_i·cp_i·(T_i − T_ref)  (W)
    for s in inlets:
        m_i = total_mass_flow_kg_s(s)
        cp_i = _resolve_cp_j_per_kg_k(project, s, assumptions)
        if s.temperature is None:
            raise MissingDataError("inlet has no temperature", entity=s.id)
        t_i = s.temperature.to("K")
        sum_m_cp += m_i * cp_i
        h_in += m_i * cp_i * (t_i - t_ref_k)

    if outlet.cp is not None:
        cp_out = outlet.cp.to("J/(kg*K)")
        outlet_cp_assumed = False
    else:
        if sum_m_cp <= 0:
            raise NumericalError("cannot infer outlet cp from inlets", entity=eq_id)
        cp_out = sum_m_cp / m_out  # inlet mass-flow-weighted mean cp
        outlet_cp_assumed = True
        assumptions.append(
            f"outlet cp taken as inlet mass-flow-weighted mean = {cp_out:.6g} J/(kg*K)"
        )

    duty = 0.0
    for pname in ("duty", "power"):
        if pname in eq.params:
            duty += eq.params[pname].to("W")
            inputs.append(f"{eq_id}.{pname}")

    denom = m_out * cp_out
    if not math.isfinite(denom) or denom <= 0:
        raise NumericalError(
            "outlet mass flow × cp must be finite and positive to solve temperature",
            entity=eq_id,
        )
    t_out_k = t_ref_k + (h_in + duty) / denom
    if not math.isfinite(t_out_k):
        raise NumericalError("solved outlet temperature is not finite", entity=eq_id)

    return OutletSolution(
        node=eq_id,
        outlet_stream=outlet.id,
        outlet_mass_flow_kg_s=m_out,
        outlet_temperature_k=t_out_k,
        outlet_temperature_degc=t_out_k - 273.15,
        outlet_cp_j_per_kg_k=cp_out,
        outlet_cp_assumed=outlet_cp_assumed,
        duty_w=duty,
        equations=[
            "overall mass balance (1 outlet): m_out = sum(m_in)",
            "energy balance: m_out*cp_out*(T_out - T_ref) = sum(m_i*cp_i*(T_i - T_ref)) + duty",
            "=> T_out = T_ref + (sum(m_i*cp_i*(T_i - T_ref)) + duty) / (m_out*cp_out)",
        ],
        assumptions=assumptions,
        inputs=inputs,
    )


__all__ = [
    "DEFAULT_REL_TOL",
    "DEFAULT_ABS_TOL",
    "DEFAULT_T_REF_K",
    "ComponentResidual",
    "MassBalanceResult",
    "EnergyBalanceResult",
    "OutletSolution",
    "SOLVER_ADIABATIC_KINDS",
    "mass_balance_around",
    "energy_balance_around",
    "solve_outlet_state",
    "sensible_heat_outlet_supported",
    "unsupported_outlet_reason",
]

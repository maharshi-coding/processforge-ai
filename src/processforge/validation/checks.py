"""Engineering-check completeness assessment.

The validation *rules* decide whether a value is wrong; this module decides whether a
check could run at all. For every equipment node it records a :class:`CheckRecord`
for the mass balance and (where applicable) the energy balance: executed-and-passed,
executed-and-failed, or skipped with the specific missing inputs named.

Required vs optional:

* **Mass balance** is required for any node with connected streams — conservation of
  mass is fundamental to a material flowsheet. A connected stream without a mass flow
  makes the node's mass check a *required* skip (the project is INCOMPLETE).
* **Energy balance** is required only once the design declares a thermal state (any
  connected stream has a temperature). An isothermal / preliminary design that has not
  specified temperatures leaves the energy check *optional*, so it is not forced to be
  INCOMPLETE — but once some temperatures are declared, a missing one is a required
  skip, not a silent omission.

The same deterministic ``calc`` functions the rules use are reused here, so the
completeness verdict and the findings never disagree.
"""

from __future__ import annotations

from typing import Optional

from ..calc.balances import energy_balance_around, mass_balance_around
from ..calc.errors import CalculationError
from ..calc.streams import normalize_composition
from ..domain.models import Equipment, Project, Stream
from .findings import CheckRecord, CheckStatus
from .rules import ValidationConfig


def _cp_resolvable(project: Project, stream: Stream) -> bool:
    """True if a specific heat can be resolved for the energy balance.

    Mirrors ``balances._resolve_cp_j_per_kg_k``: an explicit stream cp, or every
    component in the composition carrying a cp.
    """
    if stream.cp is not None:
        return True
    if not stream.composition:
        return False
    try:
        normalize_composition(stream.composition)
    except CalculationError:
        return False
    return all(
        (c := project.component_by_id(cid)) is not None and c.cp is not None
        for cid in stream.composition
    )


def _mass_check(project: Project, eq: Equipment, connected: list[Stream],
                config: ValidationConfig) -> CheckRecord:
    title = f"Mass balance around {eq.id}"
    base = dict(check="mass_balance", title=title, entity=eq.id, entity_kind="equipment")
    missing = [f"{s.id}.mass_flow" for s in connected if s.mass_flow is None]
    if missing:
        return CheckRecord(
            **base, status=CheckStatus.SKIPPED, required=True, missing_inputs=missing,
            detail="conservation of mass needs a mass flow on every connected stream",
        )
    try:
        mb = mass_balance_around(project, eq.id,
                                 rel_tol=config.mass_rel_tol, abs_tol=config.mass_abs_tol)
    except CalculationError as exc:
        return CheckRecord(**base, status=CheckStatus.FAILED, required=True,
                           detail=f"could not evaluate: {exc.detail}")
    if mb.balanced:
        return CheckRecord(**base, status=CheckStatus.PASSED, required=True,
                           detail="mass in = mass out within tolerance")
    return CheckRecord(
        **base, status=CheckStatus.FAILED, required=True,
        detail=(f"in {mb.total_in:.6g} kg/s vs out {mb.total_out:.6g} kg/s "
                f"(residual {mb.residual:.3g}, {mb.relative_residual:.2%})"),
    )


def _energy_check(project: Project, eq: Equipment, inlets: list[Stream],
                  outlets: list[Stream], connected: list[Stream],
                  config: ValidationConfig) -> Optional[CheckRecord]:
    title = f"Energy balance around {eq.id}"
    base = dict(check="energy_balance", title=title, entity=eq.id, entity_kind="equipment")
    required = any(s.temperature is not None for s in connected)

    if not inlets or not outlets:
        # Single-sided topology: the energy balance is not applicable. Only surface it
        # when a thermal state has been declared (otherwise it is pure noise).
        if not required:
            return None
        return CheckRecord(**base, status=CheckStatus.SKIPPED, required=True,
                           detail="energy balance needs at least one inlet and one outlet")

    missing: list[str] = []
    for s in connected:
        if s.mass_flow is None:
            missing.append(f"{s.id}.mass_flow")
        if s.temperature is None:
            missing.append(f"{s.id}.temperature")
        if not _cp_resolvable(project, s):
            missing.append(f"{s.id}.cp")
    if missing:
        reason = ("sensible-heat energy balance needs mass flow, temperature and cp on "
                  "every connected stream")
        if not required:
            reason += " (optional: no temperatures declared yet)"
        return CheckRecord(**base, status=CheckStatus.SKIPPED, required=required,
                           missing_inputs=sorted(set(missing)), detail=reason)

    try:
        eb = energy_balance_around(project, eq.id,
                                   rel_tol=config.energy_rel_tol, t_ref_k=config.energy_t_ref_k)
    except CalculationError as exc:
        return CheckRecord(**base, status=CheckStatus.SKIPPED, required=required,
                           detail=f"could not evaluate: {exc.detail}")
    if eb.balanced:
        return CheckRecord(**base, status=CheckStatus.PASSED, required=required,
                           detail="sensible-heat balance closes within tolerance")
    return CheckRecord(
        **base, status=CheckStatus.FAILED, required=required,
        detail=(f"residual {eb.residual:.3g} W ({eb.relative_residual:.2%}); "
                "add a duty, correct temperatures/cp, or confirm a non-sensible-heat effect"),
    )


def assess_checks(project: Project, config: Optional[ValidationConfig] = None) -> list[CheckRecord]:
    """Record the executable state of every balance check in the project."""
    config = config or ValidationConfig()
    records: list[CheckRecord] = []
    for eq in project.equipment:
        inlets = project.inlets(eq.id)
        outlets = project.outlets(eq.id)
        connected = inlets + outlets
        if not connected:
            continue  # no streams; topology (port cardinality) rule handles this
        records.append(_mass_check(project, eq, connected, config))
        energy = _energy_check(project, eq, inlets, outlets, connected, config)
        if energy is not None:
            records.append(energy)
    return records


__all__ = ["assess_checks"]

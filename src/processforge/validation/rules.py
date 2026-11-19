"""Individual validation rules.

Each rule is a pure function ``(project, config) -> list[Finding]``. Rules never
mutate the project. They are intentionally small and independently testable.
"""

from __future__ import annotations

from collections import Counter

from pydantic import BaseModel

from ..calc.balances import (
    DEFAULT_ABS_TOL,
    DEFAULT_REL_TOL,
    DEFAULT_T_REF_K,
    energy_balance_around,
    mass_balance_around,
)
from ..calc.errors import CalculationError, MissingDataError
from ..domain.models import Project
from .findings import Finding, Severity


class ValidationConfig(BaseModel):
    mass_rel_tol: float = DEFAULT_REL_TOL
    mass_abs_tol: float = DEFAULT_ABS_TOL
    energy_rel_tol: float = 1e-3  # looser: sensible-heat-only model is assumption-laden
    energy_t_ref_k: float = DEFAULT_T_REF_K
    run_energy: bool = True
    composition_warn_tol: float = 1e-3


def rule_duplicate_ids(project: Project, config: ValidationConfig) -> list[Finding]:
    out: list[Finding] = []
    for kind, items in (
        ("equipment", project.equipment),
        ("stream", project.streams),
        ("component", project.components),
    ):
        dupes = [i for i, n in Counter(x.id for x in items).items() if n > 1]
        for dup in dupes:
            out.append(
                Finding(
                    rule="duplicate_ids",
                    severity=Severity.ERROR,
                    title=f"Duplicate {kind} id",
                    explanation=f"More than one {kind} uses id {dup!r}; ids must be unique.",
                    entity=dup,
                    entity_kind=kind,
                    values={"id": dup},
                    expected="each id appears once",
                    reference="ProcessForge graph integrity",
                    suggestion=f"Rename one of the {kind} items so ids are unique.",
                )
            )
    return out


def rule_dangling_connections(project: Project, config: ValidationConfig) -> list[Finding]:
    out: list[Finding] = []
    for s in project.streams:
        for role, ref in (("source", s.source), ("target", s.target)):
            if ref is not None and project.equipment_by_id(ref) is None:
                out.append(
                    Finding(
                        rule="dangling_connection",
                        severity=Severity.ERROR,
                        title="Stream references missing equipment",
                        explanation=f"Stream {s.id!r} {role} points to {ref!r}, which does not exist.",
                        entity=s.id,
                        entity_kind="stream",
                        values={role: ref},
                        expected="source/target reference an existing equipment id (or null)",
                        reference="ProcessForge graph integrity",
                        suggestion=f"Fix the {role} of {s.id!r} or add the missing equipment.",
                    )
                )
    return out


def rule_port_cardinality(project: Project, config: ValidationConfig) -> list[Finding]:
    out: list[Finding] = []
    for eq in project.equipment:
        spec = eq.port_spec()
        n_in = len(project.inlets(eq.id))
        n_out = len(project.outlets(eq.id))
        problems = []
        if n_in < spec.min_in:
            problems.append(f"needs >= {spec.min_in} inlet(s), has {n_in}")
        if spec.max_in is not None and n_in > spec.max_in:
            problems.append(f"allows <= {spec.max_in} inlet(s), has {n_in}")
        if n_out < spec.min_out:
            problems.append(f"needs >= {spec.min_out} outlet(s), has {n_out}")
        if spec.max_out is not None and n_out > spec.max_out:
            problems.append(f"allows <= {spec.max_out} outlet(s), has {n_out}")
        for msg in problems:
            out.append(
                Finding(
                    rule="port_cardinality",
                    severity=Severity.ERROR,
                    title=f"{eq.kind.value} connectivity invalid",
                    explanation=f"Equipment {eq.id!r} ({eq.kind.value}) {msg}.",
                    entity=eq.id,
                    entity_kind="equipment",
                    values={"inlets": n_in, "outlets": n_out},
                    expected=f"{spec.min_in}..{spec.max_in} in, {spec.min_out}..{spec.max_out} out",
                    reference="ProcessForge topology rules",
                    suggestion="Connect or remove streams so the port counts are valid.",
                )
            )
    return out


def rule_composition(project: Project, config: ValidationConfig) -> list[Finding]:
    out: list[Finding] = []
    known = {c.id for c in project.components}
    for s in project.streams:
        if not s.composition:
            continue
        for cid, frac in s.composition.items():
            if frac < 0:
                out.append(
                    Finding(
                        rule="composition_negative",
                        severity=Severity.ERROR,
                        title="Negative mass fraction",
                        explanation=f"Stream {s.id!r} has mass fraction {frac} for {cid!r}.",
                        entity=s.id,
                        entity_kind="stream",
                        values={"component": cid, "fraction": frac},
                        expected="0 <= mass fraction <= 1",
                        reference="mass fraction definition",
                        suggestion="Correct the composition entry.",
                    )
                )
            if known and cid not in known:
                out.append(
                    Finding(
                        rule="composition_unknown_component",
                        severity=Severity.WARNING,
                        title="Unknown component in composition",
                        explanation=f"Stream {s.id!r} references component {cid!r} not defined in the project.",
                        entity=s.id,
                        entity_kind="stream",
                        values={"component": cid},
                        expected="composition components are declared in project.components",
                        reference="ProcessForge component registry",
                        suggestion=f"Add component {cid!r} to the project or fix the id.",
                    )
                )
        total = sum(s.composition.values())
        if abs(total - 1.0) > config.composition_warn_tol:
            out.append(
                Finding(
                    rule="composition_sum",
                    severity=Severity.WARNING,
                    title="Composition does not sum to 1",
                    explanation=f"Stream {s.id!r} mass fractions sum to {total:.6g}; they will be normalized for calculations.",
                    entity=s.id,
                    entity_kind="stream",
                    values={"sum": total},
                    expected="sum of mass fractions = 1",
                    reference="mass fraction definition",
                    suggestion="Adjust fractions to sum to 1, or confirm normalization is intended.",
                )
            )
    return out


def rule_stream_values(project: Project, config: ValidationConfig) -> list[Finding]:
    out: list[Finding] = []
    for s in project.streams:
        if s.mass_flow is None:
            out.append(
                Finding(
                    rule="missing_mass_flow",
                    severity=Severity.WARNING,
                    title="Stream missing mass flow",
                    explanation=f"Stream {s.id!r} has no mass flow; mass/energy balances that use it cannot be evaluated.",
                    entity=s.id,
                    entity_kind="stream",
                    values={},
                    expected="every material stream has a mass flow",
                    reference="ProcessForge balance prerequisites",
                    suggestion="Set a mass flow for the stream.",
                )
            )
    return out


def rule_mass_balance(project: Project, config: ValidationConfig) -> list[Finding]:
    out: list[Finding] = []
    for eq in project.equipment:
        try:
            mb = mass_balance_around(
                project, eq.id, rel_tol=config.mass_rel_tol, abs_tol=config.mass_abs_tol
            )
        except MissingDataError as e:
            if "no connected streams" in e.detail:
                continue  # handled by port cardinality
            out.append(
                Finding(
                    rule="mass_balance_incomplete",
                    severity=Severity.WARNING,
                    title="Mass balance not evaluated",
                    explanation=f"Around {eq.id!r}: {e.detail}.",
                    entity=e.entity or eq.id,
                    entity_kind="equipment",
                    values={},
                    expected="all connected streams have mass flow",
                    reference="ProcessForge mass balance",
                    suggestion="Provide the missing stream data, then re-check.",
                )
            )
            continue
        except CalculationError as e:
            out.append(
                Finding(
                    rule="mass_balance_error",
                    severity=Severity.ERROR,
                    title="Mass balance calculation error",
                    explanation=f"Around {eq.id!r}: {e.detail}.",
                    entity=e.entity or eq.id,
                    entity_kind="equipment",
                    values={},
                    reference="ProcessForge mass balance",
                    suggestion="Correct the offending input.",
                )
            )
            continue

        if not mb.balanced:
            out.append(
                Finding(
                    rule="mass_balance_unbalanced",
                    severity=Severity.ERROR,
                    title="Mass balance does not close",
                    explanation=(
                        f"Around {eq.id!r}, mass in = {mb.total_in:.6g} kg/s, "
                        f"out = {mb.total_out:.6g} kg/s "
                        f"(residual {mb.residual:.3g} kg/s, {mb.relative_residual:.2%})."
                    ),
                    entity=eq.id,
                    entity_kind="equipment",
                    values={"in": mb.total_in, "out": mb.total_out, "residual": mb.residual},
                    expected=f"|in - out| / max(in,out) <= {config.mass_rel_tol}",
                    reference="conservation of mass",
                    suggestion="Reconcile inlet and outlet flows.",
                )
            )
        for cr in mb.components:
            if cr.relative_residual > config.mass_rel_tol and abs(cr.residual) > config.mass_abs_tol:
                out.append(
                    Finding(
                        rule="component_balance_unbalanced",
                        severity=Severity.ERROR,
                        title=f"Component '{cr.component}' balance does not close",
                        explanation=(
                            f"Around {eq.id!r}, component {cr.component!r}: in = {cr.mass_in:.6g}, "
                            f"out = {cr.mass_out:.6g} kg/s (residual {cr.residual:.3g})."
                        ),
                        entity=eq.id,
                        entity_kind="equipment",
                        values={"component": cr.component, "in": cr.mass_in, "out": cr.mass_out},
                        expected="component mass conserved unless reaction/separation accounts for it",
                        reference="conservation of mass (per component)",
                        suggestion="Check compositions and flows, or model the reaction/separation.",
                    )
                )
    return out


def rule_energy_balance(project: Project, config: ValidationConfig) -> list[Finding]:
    out: list[Finding] = []
    if not config.run_energy:
        return out
    for eq in project.equipment:
        try:
            eb = energy_balance_around(
                project, eq.id, rel_tol=config.energy_rel_tol, t_ref_k=config.energy_t_ref_k
            )
        except MissingDataError:
            continue  # energy balance is optional; silently skip incomplete nodes
        except CalculationError as e:
            out.append(
                Finding(
                    rule="energy_balance_error",
                    severity=Severity.WARNING,
                    title="Energy balance calculation error",
                    explanation=f"Around {eq.id!r}: {e.detail}.",
                    entity=e.entity or eq.id,
                    entity_kind="equipment",
                    reference="ProcessForge energy balance",
                    suggestion="Check temperatures, cp values, and duty.",
                )
            )
            continue

        if not eb.balanced:
            out.append(
                Finding(
                    rule="energy_balance_unbalanced",
                    severity=Severity.WARNING,
                    title="Sensible-heat energy balance does not close",
                    explanation=(
                        f"Around {eq.id!r}: H_in = {eb.enthalpy_in:.4g} W, duty = {eb.duty:.4g} W, "
                        f"H_out = {eb.enthalpy_out:.4g} W (residual {eb.residual:.3g} W, "
                        f"{eb.relative_residual:.2%})."
                    ),
                    entity=eq.id,
                    entity_kind="equipment",
                    values={
                        "enthalpy_in": eb.enthalpy_in,
                        "duty": eb.duty,
                        "enthalpy_out": eb.enthalpy_out,
                        "residual": eb.residual,
                    },
                    expected=f"|residual| / scale <= {config.energy_rel_tol} (sensible-heat model)",
                    reference="sensible-heat energy balance (assumptions attached)",
                    suggestion="Add a duty, correct temperatures/cp, or confirm a non-sensible-heat effect.",
                )
            )
    return out


def rule_layout(project: Project, config: ValidationConfig) -> list[Finding]:
    out: list[Finding] = []
    seen: dict[tuple[float, float], list[str]] = {}
    for eq in project.equipment:
        seen.setdefault((eq.position.x, eq.position.y), []).append(eq.id)
    for coord, ids in seen.items():
        if len(ids) > 1:
            out.append(
                Finding(
                    rule="layout_overlap",
                    severity=Severity.INFO,
                    title="Equipment share the same position",
                    explanation=f"{len(ids)} equipment are placed at {coord}: {', '.join(ids)}.",
                    entity=ids[0],
                    entity_kind="equipment",
                    values={"ids": ids, "position": list(coord)},
                    expected="each equipment has a distinct layout position",
                    reference="flowsheet layout",
                    suggestion="Drag the items apart in the flowsheet, or set positions.",
                )
            )
    return out


def rule_requirements(project: Project, config: ValidationConfig) -> list[Finding]:
    if project.requirements:
        return []
    return [
        Finding(
            rule="no_requirements",
            severity=Severity.INFO,
            title="No design requirements recorded",
            explanation="The project has no stated design requirements to trace against.",
            entity=project.id,
            entity_kind="project",
            expected="design intent captured as requirements",
            reference="engineering provenance",
            suggestion="Record the design basis/requirements for traceability.",
        )
    ]


ALL_RULES = [
    rule_duplicate_ids,
    rule_dangling_connections,
    rule_port_cardinality,
    rule_composition,
    rule_stream_values,
    rule_mass_balance,
    rule_energy_balance,
    rule_layout,
    rule_requirements,
]

__all__ = ["ValidationConfig", "ALL_RULES"] + [r.__name__ for r in ALL_RULES]

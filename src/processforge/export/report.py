"""Assemble the engineering evidence that every export renders from.

``build_report`` runs the deterministic validation engine and attempts a mass and
energy balance around each equipment node, recording *why* a balance could not be
computed (missing data) instead of silently omitting it. The result is a single
immutable bundle shared by the CSV/SVG/PDF renderers so every artifact tells the
same story.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from .. import __version__
from ..calc.balances import (
    EnergyBalanceResult,
    MassBalanceResult,
    energy_balance_around,
    mass_balance_around,
)
from ..calc.errors import CalculationError
from ..domain.models import Project, utcnow
from ..validation.engine import validate_project
from ..validation.findings import ValidationReport

# Mirrors docs/LIMITATIONS.md. Stated on every report so a reviewer is never misled
# about what the automated checks did and did not cover.
UNSUPPORTED_CALCULATIONS: list[str] = [
    "Rigorous thermodynamics (VLE, equation-of-state property estimation, activity "
    "models). Specific heats are stated inputs, not predicted.",
    "Reaction kinetics, equilibrium conversion, and reactor sizing.",
    "Latent heat / phase change, and pressure-enthalpy effects in the energy balance.",
    "Heat-exchanger utility side and rating (modelled single-sided via a duty term).",
    "Hydraulics / pressure drop, and pump/compressor power from first principles.",
    "Dynamic or transient behaviour (all balances are steady-state).",
]

SAFETY_NOTICE = (
    "DRAFT — NOT INDEPENDENTLY VERIFIED. This report is generated from a "
    "ProcessForge project for human review. It is not a certified HAZOP, a "
    "validated relief-system calculation, or a construction-ready design. A passing "
    "validation run does not establish the correctness of a plant. A qualified "
    "engineer must review every value, assumption, and finding before use."
)

# Energy balances legitimately run looser than mass balances (sensible-heat model,
# stated cp inputs). Matches the validation engine and the UI/demo defaults.
_MASS_REL_TOL = 1e-6
_ENERGY_REL_TOL = 1e-3


@dataclass
class NodeBalance:
    """Mass/energy balance outcome around one equipment node (or why it was skipped)."""

    node: str
    name: str
    kind: str
    mass: Optional[MassBalanceResult] = None
    mass_skipped: Optional[str] = None
    energy: Optional[EnergyBalanceResult] = None
    energy_skipped: Optional[str] = None


@dataclass
class ReportBundle:
    project: Project
    validation: ValidationReport
    balances: list[NodeBalance] = field(default_factory=list)
    generated_at: datetime = field(default_factory=utcnow)
    tool_version: str = __version__
    unsupported: list[str] = field(default_factory=lambda: list(UNSUPPORTED_CALCULATIONS))
    safety_notice: str = SAFETY_NOTICE

    def assumptions(self) -> list[str]:
        """Project-level assumptions plus every distinct balance assumption, in order."""
        seen: set[str] = set()
        ordered: list[str] = []
        for a in self.project.assumptions:
            if a not in seen:
                seen.add(a)
                ordered.append(a)
        for nb in self.balances:
            for res in (nb.mass, nb.energy):
                if res is None:
                    continue
                for a in res.assumptions:
                    if a not in seen:
                        seen.add(a)
                        ordered.append(a)
        return ordered


def build_report(project: Project) -> ReportBundle:
    """Run validation and per-node balances, capturing missing-data reasons."""
    validation = validate_project(project)
    balances: list[NodeBalance] = []
    for eq in project.equipment:
        nb = NodeBalance(node=eq.id, name=eq.name or eq.id, kind=eq.kind.value)
        try:
            nb.mass = mass_balance_around(project, eq.id, rel_tol=_MASS_REL_TOL)
        except CalculationError as exc:
            nb.mass_skipped = str(exc)
        try:
            nb.energy = energy_balance_around(project, eq.id, rel_tol=_ENERGY_REL_TOL)
        except CalculationError as exc:
            nb.energy_skipped = str(exc)
        balances.append(nb)
    return ReportBundle(project=project, validation=validation, balances=balances)


__all__ = [
    "ReportBundle",
    "NodeBalance",
    "build_report",
    "UNSUPPORTED_CALCULATIONS",
    "SAFETY_NOTICE",
]

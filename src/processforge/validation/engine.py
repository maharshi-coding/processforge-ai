"""Validation engine: run all rules and assemble a sorted report."""

from __future__ import annotations

from typing import Optional

from ..domain.models import Project
from .checks import assess_checks
from .findings import ValidationReport
from .rules import ALL_RULES, ValidationConfig


def validate_project(
    project: Project, config: Optional[ValidationConfig] = None
) -> ValidationReport:
    """Run every validation rule and return a report sorted by severity.

    The report carries both the findings (what is wrong) and a per-check completeness
    record (which checks actually executed), so a caller can tell a verified project
    from one whose required checks could not run. It is tied to ``project.revision`` so
    downstream code can detect when a report has gone stale after an edit (see
    ``processforge.persistence``).
    """
    config = config or ValidationConfig()
    findings = []
    for rule in ALL_RULES:
        findings.extend(rule(project, config))
    findings.sort(key=lambda f: (f.sort_key, f.rule, f.entity or ""))
    return ValidationReport(
        project_id=project.id,
        project_revision=project.revision,
        findings=findings,
        checks=assess_checks(project, config),
    )


__all__ = ["validate_project", "ValidationConfig"]

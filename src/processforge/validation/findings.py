"""Structured validation findings.

A finding is self-contained evidence: severity, the affected entity, what was
expected, the actual values, where the check comes from, and what to do next. The
deterministic engine — not the AI — produces these, and they are the authority on
every supported check.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, computed_field

from ..domain.models import utcnow


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


_SEVERITY_ORDER = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}


class CheckStatus(str, Enum):
    """Whether a single engineering check actually ran, and its verdict."""

    PASSED = "passed"    # executed; the check holds
    FAILED = "failed"    # executed; a violation was detected
    SKIPPED = "skipped"  # could not execute (see ``missing_inputs``)


class Completeness(str, Enum):
    """Project-level distinction between verified, unverified, and failed."""

    VALIDATED = "validated"    # every required check executed and passed
    INCOMPLETE = "incomplete"  # a required check could not execute (missing inputs)
    FAILED = "failed"          # an executed check detected a violation


class CheckRecord(BaseModel):
    """One engineering check and what became of it.

    ``required`` marks a check the declared scope demands for VALIDATED status; an
    optional check that is skipped never makes a project INCOMPLETE. For a skipped
    check, ``missing_inputs`` names the specific data that is absent.
    """

    check: str
    title: str
    entity: Optional[str] = None
    entity_kind: Optional[str] = None
    status: CheckStatus
    required: bool
    missing_inputs: list[str] = Field(default_factory=list)
    detail: str = ""


class Finding(BaseModel):
    rule: str
    severity: Severity
    title: str
    explanation: str
    entity: Optional[str] = None
    entity_kind: Optional[str] = None  # "stream" | "equipment" | "component" | "project"
    values: dict = Field(default_factory=dict)
    expected: str = ""
    reference: str = ""
    suggestion: str = ""

    @property
    def sort_key(self) -> int:
        return _SEVERITY_ORDER[self.severity]


class ValidationReport(BaseModel):
    project_id: str
    project_revision: int
    generated_at: datetime = Field(default_factory=utcnow)
    findings: list[Finding] = Field(default_factory=list)
    # Per-check execution record (which checks ran, passed, failed, or were skipped).
    checks: list[CheckRecord] = Field(default_factory=list)

    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == Severity.ERROR]

    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == Severity.WARNING]

    def ok(self) -> bool:
        """True if there are no error-level findings (warnings/info allowed).

        ``ok()`` answers "did any executed check fail"; it is **not** a completeness
        verdict — a project can be ``ok()`` yet ``INCOMPLETE``. Use
        :attr:`completeness` to tell successful verification from missing verification.
        """
        return not self.errors()

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in Severity}
        for f in self.findings:
            out[f.severity.value] += 1
        return out

    def required_skipped(self) -> list[CheckRecord]:
        return [c for c in self.checks
                if c.required and c.status == CheckStatus.SKIPPED]

    def failed_checks(self) -> list[CheckRecord]:
        return [c for c in self.checks if c.status == CheckStatus.FAILED]

    def check_counts(self) -> dict[str, int]:
        out = {"passed": 0, "failed": 0, "skipped_required": 0, "skipped_optional": 0}
        for c in self.checks:
            if c.status == CheckStatus.PASSED:
                out["passed"] += 1
            elif c.status == CheckStatus.FAILED:
                out["failed"] += 1
            elif c.required:
                out["skipped_required"] += 1
            else:
                out["skipped_optional"] += 1
        return out

    @computed_field  # serialized, so the UI/PDF see it without recomputing
    @property
    def completeness(self) -> Completeness:
        """VALIDATED / INCOMPLETE / FAILED.

        FAILED wins over INCOMPLETE: a detected violation is reported even if other
        checks could not run. A project with no required check that actually passed is
        INCOMPLETE, never VALIDATED — missing verification is never success.
        """
        if self.errors() or self.failed_checks():
            return Completeness.FAILED
        if self.required_skipped():
            return Completeness.INCOMPLETE
        if any(c.required and c.status == CheckStatus.PASSED for c in self.checks):
            return Completeness.VALIDATED
        return Completeness.INCOMPLETE

    @computed_field
    @property
    def completeness_reason(self) -> str:
        comp = self.completeness
        if comp == Completeness.FAILED:
            return "one or more executed checks detected a violation"
        if comp == Completeness.INCOMPLETE:
            skipped = self.required_skipped()
            if not skipped:
                return "no required engineering check could run yet; nothing has been verified"
            parts = [f"{c.title} (missing {', '.join(c.missing_inputs) or 'inputs'})"
                     for c in skipped]
            return "required check(s) could not run: " + "; ".join(parts)
        return "all required checks executed and passed"


__all__ = [
    "Severity", "Finding", "ValidationReport",
    "CheckStatus", "Completeness", "CheckRecord",
]

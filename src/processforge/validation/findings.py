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

from pydantic import BaseModel, Field

from ..domain.models import utcnow


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


_SEVERITY_ORDER = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}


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

    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == Severity.ERROR]

    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == Severity.WARNING]

    def ok(self) -> bool:
        """True if there are no error-level findings (warnings/info allowed)."""
        return not self.errors()

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in Severity}
        for f in self.findings:
            out[f.severity.value] += 1
        return out


__all__ = ["Severity", "Finding", "ValidationReport"]

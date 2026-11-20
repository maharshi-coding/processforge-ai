"""Deterministic validation engine — the authority on supported checks."""

from .checks import assess_checks
from .engine import ValidationConfig, validate_project
from .findings import (
    CheckRecord,
    CheckStatus,
    Completeness,
    Finding,
    Severity,
    ValidationReport,
)

__all__ = [
    "ValidationConfig",
    "validate_project",
    "assess_checks",
    "Finding",
    "Severity",
    "ValidationReport",
    "CheckRecord",
    "CheckStatus",
    "Completeness",
]

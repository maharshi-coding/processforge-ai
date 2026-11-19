"""Deterministic validation engine — the authority on supported checks."""

from .engine import ValidationConfig, validate_project
from .findings import Finding, Severity, ValidationReport

__all__ = [
    "ValidationConfig",
    "validate_project",
    "Finding",
    "Severity",
    "ValidationReport",
]

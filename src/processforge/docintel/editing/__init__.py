"""Structured engineering-document editing (DXF, XLSX) and coordinated change sets.

Edits operate on the *structured* document (real DXF entities, real spreadsheet
rows), never on a rendered image, and they are written to a new output file by
default so the original source is preserved. Each edit returns a structured,
reviewable summary (a redline) before anything is applied.
"""

from __future__ import annotations

from .dxf_edit import (
    DrawingEditError,
    DrawingEditResult,
    DrawingOperation,
    duplicate_block_reference,
)

__all__ = [
    "DrawingEditError",
    "DrawingEditResult",
    "DrawingOperation",
    "duplicate_block_reference",
]

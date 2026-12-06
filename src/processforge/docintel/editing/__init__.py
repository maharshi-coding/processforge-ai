"""Structured engineering-document editing (DXF, XLSX) and coordinated change sets.

Edits operate on the *structured* document (real DXF entities, real spreadsheet
rows), never on a rendered image, and they are written to a new output file by
default so the original source is preserved. Each edit returns a structured,
reviewable summary (a redline) before anything is applied. Coordinated multi-
document changes are assembled into a :class:`ChangeSet` and applied atomically.
"""

from __future__ import annotations

from .changeset import (
    ChangeApplyResult,
    ChangeOperation,
    ChangeSet,
    ChangeSetError,
    Precondition,
    apply_change_set,
    check_preconditions,
    plan_add_standby_pump,
)
from .dxf_edit import (
    DrawingEditError,
    DrawingEditResult,
    DrawingOperation,
    delete_entity,
    duplicate_block_reference,
    move_entity,
    set_block_attribute,
)
from .xlsx_edit import RegisterEditError, RegisterEditResult, append_register_row

__all__ = [
    # DXF
    "DrawingEditError",
    "DrawingEditResult",
    "DrawingOperation",
    "duplicate_block_reference",
    "set_block_attribute",
    "move_entity",
    "delete_entity",
    # XLSX
    "RegisterEditError",
    "RegisterEditResult",
    "append_register_row",
    # change sets
    "ChangeSetError",
    "Precondition",
    "ChangeOperation",
    "ChangeSet",
    "ChangeApplyResult",
    "apply_change_set",
    "check_preconditions",
    "plan_add_standby_pump",
]

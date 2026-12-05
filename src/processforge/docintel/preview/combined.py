"""Combined change-set preview: drawings + registers + the engineering context.

Bundles the DXF visual redline and the XLSX cell diff with the change set's
affected entities, stated assumptions, missing information, and the exact output
files that will be written — the complete, faithful "what will actually change"
view for the approval interface.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..importers.base import ImportLimits
from .dxf_preview import DrawingPreview, preview_drawing_change
from .xlsx_preview import RegisterPreview, preview_register_change


class ChangeSetPreview(BaseModel):
    change_set_id: str = ""
    title: str = ""
    affected_entities: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    drawings: list[DrawingPreview] = Field(default_factory=list)
    registers: list[RegisterPreview] = Field(default_factory=list)


def preview_change_set(workspace, change_set, *, limits: ImportLimits | None = None) -> ChangeSetPreview:
    """Compute the full visual + structured preview of a pending change set."""
    return ChangeSetPreview(
        change_set_id=change_set.id,
        title=change_set.title,
        affected_entities=list(change_set.affected_entities),
        assumptions=list(change_set.assumptions),
        missing_inputs=list(change_set.missing_inputs),
        outputs=[o.output_relpath for o in change_set.operations],
        drawings=preview_drawing_change(workspace, change_set, limits=limits),
        registers=preview_register_change(workspace, change_set, limits=limits),
    )


__all__ = ["ChangeSetPreview", "preview_change_set"]

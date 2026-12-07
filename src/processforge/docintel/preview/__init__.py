"""Visual change previews for engineering documents (DXF redline, XLSX diff).

All previews are computed by replaying the pending change set's operations on
throwaway copies — never the source documents — so they show the real pending
modifications, not a description of them.
"""

from __future__ import annotations

from .combined import ChangeSetPreview, preview_change_set
from .dxf_preview import DrawingChange, DrawingPreview, preview_drawing_change, render_dxf_svg
from .xlsx_preview import AddedRow, CellChange, RegisterPreview, preview_register_change

__all__ = [
    "ChangeSetPreview",
    "preview_change_set",
    "DrawingChange",
    "DrawingPreview",
    "render_dxf_svg",
    "preview_drawing_change",
    "AddedRow",
    "CellChange",
    "RegisterPreview",
    "preview_register_change",
]

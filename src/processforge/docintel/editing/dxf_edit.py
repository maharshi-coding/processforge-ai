"""DXF editing: structured, non-destructive drawing modifications.

Edits read a DXF, modify real entities (block references, attributes), and write
the result to a **separate** output file inside the workspace — the source
drawing is never overwritten by default. Each edit produces a
:class:`DrawingEditResult` redline that lists exactly what changed (added handles,
tags, positions) so an engineer can review it before it is accepted.

V1 operation: :func:`duplicate_block_reference`, which replicates an existing
equipment symbol (same block, same layer, copied attributes) at an offset and
assigns a new tag — the core move for "add a standby pump alongside the duty
pump". Drawing geometry/topology of the surrounding lines is preserved untouched;
connecting the new symbol into the process topology is deliberately left to a
human/later milestone rather than guessed.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from ..importers.base import (
    DocumentImportError,
    ImportLimits,
    check_size,
    require_module,
    resolve_in_workspace,
)
from ..importers.dxf_importer import _TAG_ATTR_KEYS


class DrawingEditError(Exception):
    """Raised when a drawing edit cannot be performed safely."""


class DrawingOperation(BaseModel):
    op: str
    source_tag: str = ""
    source_handle: str = ""
    new_tag: str = ""
    block: str = ""
    source_position: tuple[float, float] | None = None
    new_position: tuple[float, float] | None = None
    new_handle: str = ""
    layer: str = ""
    detail: str = ""


class DrawingEditResult(BaseModel):
    source_relpath: str
    output_relpath: str
    operations: list[DrawingOperation] = Field(default_factory=list)
    added_handles: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _find_insert_by_tag(msp, tag: str):
    target = tag.strip().casefold()
    for ins in msp.query("INSERT"):
        for att in ins.attribs:
            if att.dxf.tag.upper() in _TAG_ATTR_KEYS and att.dxf.text.strip().casefold() == target:
                return ins
    return None


def _tag_attr_key(insert, default: str = "TAG") -> str:
    for att in insert.attribs:
        if att.dxf.tag.upper() in _TAG_ATTR_KEYS:
            return att.dxf.tag
    return default


def duplicate_block_reference(
    workspace,
    source_relpath: str,
    output_relpath: str,
    *,
    new_tag: str,
    source_tag: str | None = None,
    source_handle: str | None = None,
    offset: tuple[float, float] = (0.0, 10.0),
    overwrite: bool = False,
    limits: ImportLimits | None = None,
) -> DrawingEditResult:
    """Duplicate an existing block reference under ``new_tag`` at an offset.

    Writes the modified drawing to ``output_relpath`` (must differ from the
    source unless ``overwrite=True``). Returns a redline of what changed.
    """
    limits = limits or ImportLimits()
    src_path: Path = resolve_in_workspace(workspace, source_relpath)
    check_size(src_path, limits)

    try:
        out_path: Path = workspace.resolve(output_relpath)
    except Exception as exc:  # WorkspaceError
        raise DrawingEditError(str(exc)) from exc
    if out_path.resolve() == src_path.resolve() and not overwrite:
        raise DrawingEditError("output path equals the source; refusing to overwrite the "
                               "original drawing (pass overwrite=True to allow)")
    if out_path.exists() and not overwrite:
        raise DrawingEditError(f"output {output_relpath!r} already exists (pass overwrite=True)")
    if not new_tag or not new_tag.strip():
        raise DrawingEditError("new_tag must be a non-empty tag")

    require_module("ezdxf")
    import ezdxf
    from ezdxf.lldxf.const import DXFError

    try:
        doc = ezdxf.readfile(str(src_path))
    except (DXFError, OSError) as exc:
        raise DrawingEditError(f"could not read DXF {source_relpath!r}: {exc}") from exc
    msp = doc.modelspace()

    # Locate the source symbol.
    src_insert = None
    if source_handle:
        ent = doc.entitydb.get(source_handle)
        if ent is None or ent.dxftype() != "INSERT":
            raise DrawingEditError(f"no block reference with handle {source_handle!r}")
        src_insert = ent
    elif source_tag:
        src_insert = _find_insert_by_tag(msp, source_tag)
        if src_insert is None:
            raise DrawingEditError(f"no block reference with tag {source_tag!r}")
    else:
        raise DrawingEditError("provide source_tag or source_handle")

    # Refuse to collide with an existing tag in the drawing.
    if _find_insert_by_tag(msp, new_tag) is not None:
        raise DrawingEditError(f"tag {new_tag!r} already exists in the drawing")

    block_name = src_insert.dxf.name
    layer = src_insert.dxf.layer
    sx, sy = float(src_insert.dxf.insert.x), float(src_insert.dxf.insert.y)
    nx, ny = sx + offset[0], sy + offset[1]

    values = {att.dxf.tag: att.dxf.text for att in src_insert.attribs}
    tag_key = _tag_attr_key(src_insert)
    values[tag_key] = new_tag

    new_ref = msp.add_blockref(block_name, (nx, ny), dxfattribs={"layer": layer})
    new_ref.add_auto_attribs(values)
    new_handle = new_ref.dxf.handle

    warnings = ["the duplicated symbol is placed but not connected into the drawing "
                "topology; process connections for the new item need engineer review"]
    src_tag_val = ""
    for att in src_insert.attribs:
        if att.dxf.tag == tag_key:
            src_tag_val = att.dxf.text
            break

    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc.saveas(str(out_path))
    except OSError as exc:
        raise DrawingEditError(f"could not write output DXF {output_relpath!r}: {exc}") from exc

    op = DrawingOperation(
        op="duplicate_block",
        source_tag=src_tag_val,
        source_handle=src_insert.dxf.handle,
        new_tag=new_tag,
        block=block_name,
        source_position=(sx, sy),
        new_position=(nx, ny),
        new_handle=new_handle,
        layer=layer,
        detail=f"duplicated {block_name!r} as {new_tag!r} at offset {offset}",
    )
    return DrawingEditResult(
        source_relpath=source_relpath,
        output_relpath=output_relpath,
        operations=[op],
        added_handles=[new_handle],
        warnings=warnings,
    )


__all__ = [
    "DrawingEditError",
    "DrawingEditResult",
    "DrawingOperation",
    "duplicate_block_reference",
]

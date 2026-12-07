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


def _open_for_edit(workspace, source_relpath: str, output_relpath: str,
                   overwrite: bool, limits: ImportLimits | None):
    """Resolve paths, enforce non-destructive output, and read the DXF for editing."""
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

    require_module("ezdxf")
    import ezdxf
    from ezdxf.lldxf.const import DXFError

    try:
        doc = ezdxf.readfile(str(src_path))
    except (DXFError, OSError) as exc:
        raise DrawingEditError(f"could not read DXF {source_relpath!r}: {exc}") from exc
    return doc, doc.modelspace(), out_path


def _save(doc, out_path: Path, output_relpath: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc.saveas(str(out_path))
    except OSError as exc:
        raise DrawingEditError(f"could not write output DXF {output_relpath!r}: {exc}") from exc


def _locate(doc, msp, handle, tag):
    if handle:
        ent = doc.entitydb.get(handle)
        if ent is None or ent.dxftype() != "INSERT":
            raise DrawingEditError(f"no block reference with handle {handle!r}")
        return ent
    if tag:
        ins = _find_insert_by_tag(msp, tag)
        if ins is None:
            raise DrawingEditError(f"no block reference with tag {tag!r}")
        return ins
    raise DrawingEditError("provide source_tag or source_handle")


def set_block_attribute(
    workspace, source_relpath: str, output_relpath: str, *,
    attribute: str, value: str,
    source_handle: str | None = None, source_tag: str | None = None,
    overwrite: bool = False, limits: ImportLimits | None = None,
) -> DrawingEditResult:
    """Modify one attribute (e.g. the TAG) of a block reference; write to a new file."""
    doc, msp, out_path = _open_for_edit(workspace, source_relpath, output_relpath, overwrite, limits)
    ins = _locate(doc, msp, source_handle, source_tag)
    target = None
    for att in ins.attribs:
        if att.dxf.tag.casefold() == attribute.casefold():
            target = att
            break
    if target is None:
        raise DrawingEditError(f"block reference has no attribute {attribute!r}")
    old = target.dxf.text
    target.dxf.text = value
    new_tag = value if attribute.upper() in _TAG_ATTR_KEYS else ""
    _save(doc, out_path, output_relpath)
    op = DrawingOperation(op="modify_attribute", source_handle=ins.dxf.handle,
                          new_tag=new_tag, block=ins.dxf.name, layer=ins.dxf.layer,
                          new_handle=ins.dxf.handle,
                          detail=f"{attribute} {old!r} → {value!r}")
    return DrawingEditResult(source_relpath=source_relpath, output_relpath=output_relpath,
                             operations=[op], warnings=[])


def rename_block_tag(
    workspace, source_relpath: str, output_relpath: str, *,
    new_tag: str, source_handle: str | None = None, source_tag: str | None = None,
    overwrite: bool = False, limits: ImportLimits | None = None,
) -> DrawingEditResult:
    """Rename a block reference's tag attribute (whatever its key is) to ``new_tag``.

    Locates the block by handle or current tag, refuses a collision with an
    existing tag, and sets the tag attribute to the new value. Writes a new file.
    """
    if not new_tag or not new_tag.strip():
        raise DrawingEditError("new_tag must be a non-empty tag")
    doc, msp, out_path = _open_for_edit(workspace, source_relpath, output_relpath, overwrite, limits)
    ins = _locate(doc, msp, source_handle, source_tag)
    if _find_insert_by_tag(msp, new_tag) is not None:
        raise DrawingEditError(f"tag {new_tag!r} already exists in the drawing")
    key = _tag_attr_key(ins)
    old = ""
    for att in ins.attribs:
        if att.dxf.tag == key:
            old = att.dxf.text
            att.dxf.text = new_tag
            break
    else:
        raise DrawingEditError("block reference has no tag attribute to rename")
    _save(doc, out_path, output_relpath)
    op = DrawingOperation(op="modify_attribute", source_handle=ins.dxf.handle,
                          source_tag=old, new_tag=new_tag, block=ins.dxf.name,
                          layer=ins.dxf.layer, new_handle=ins.dxf.handle,
                          detail=f"tag {old!r} → {new_tag!r}")
    return DrawingEditResult(source_relpath=source_relpath, output_relpath=output_relpath,
                             operations=[op], warnings=[])


def move_entity(
    workspace, source_relpath: str, output_relpath: str, *,
    handle: str, dx: float, dy: float,
    overwrite: bool = False, limits: ImportLimits | None = None,
) -> DrawingEditResult:
    """Translate an entity by (dx, dy); write to a new file."""
    doc, msp, out_path = _open_for_edit(workspace, source_relpath, output_relpath, overwrite, limits)
    ent = doc.entitydb.get(handle)
    if ent is None:
        raise DrawingEditError(f"no entity with handle {handle!r}")
    try:
        ent.translate(dx, dy, 0)
    except (AttributeError, TypeError) as exc:
        raise DrawingEditError(f"entity {ent.dxftype()} (handle {handle}) cannot be moved: {exc}") from exc
    _save(doc, out_path, output_relpath)
    op = DrawingOperation(op="move", source_handle=handle, new_handle=handle,
                          detail=f"moved {ent.dxftype()} by ({dx}, {dy})")
    return DrawingEditResult(source_relpath=source_relpath, output_relpath=output_relpath,
                             operations=[op], warnings=[])


def delete_entity(
    workspace, source_relpath: str, output_relpath: str, *,
    handle: str, overwrite: bool = False, limits: ImportLimits | None = None,
) -> DrawingEditResult:
    """Remove an entity by handle; write to a new file."""
    doc, msp, out_path = _open_for_edit(workspace, source_relpath, output_relpath, overwrite, limits)
    ent = doc.entitydb.get(handle)
    if ent is None:
        raise DrawingEditError(f"no entity with handle {handle!r}")
    dxftype = ent.dxftype()
    msp.delete_entity(ent)
    _save(doc, out_path, output_relpath)
    op = DrawingOperation(op="remove", source_handle=handle,
                          detail=f"removed {dxftype} (handle {handle})")
    return DrawingEditResult(source_relpath=source_relpath, output_relpath=output_relpath,
                             operations=[op], warnings=[])


__all__ = [
    "DrawingEditError",
    "DrawingEditResult",
    "DrawingOperation",
    "duplicate_block_reference",
    "set_block_attribute",
    "rename_block_tag",
    "move_entity",
    "delete_entity",
]

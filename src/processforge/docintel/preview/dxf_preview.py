"""DXF visual preview and redline (structured SVG, not raster).

Renders a drawing to SVG with ezdxf's native vector backend (no rasterization),
and builds a three-view preview of a pending change set:

* **original** — the current drawing;
* **proposed** — the drawing after the change set's DXF operations;
* **changes** — the proposed drawing with the added entities highlighted.

The proposed drawing is produced by actually replaying the change set's DXF
operations on a throwaway copy (never the source), so the preview shows the real
pending geometry, not a description of it. Highlight colour is a visualization
annotation, disclosed as such; per-entity SVG↔DXF-handle linking is not provided
by the renderer, which is reported rather than faked.
"""

from __future__ import annotations

import shutil
import tempfile
from collections import OrderedDict
from pathlib import Path

from pydantic import BaseModel, Field

from ...security.paths import Workspace
from ..importers.base import ImportLimits, check_size, require_module, resolve_in_workspace
from ..importers.dxf_importer import _TAG_ATTR_KEYS
from ..editing.dxf_edit import duplicate_block_reference

_HIGHLIGHT_ACI = 1  # red (AutoCAD Color Index) for added entities in the changes view


class DrawingChange(BaseModel):
    op: str
    new_tag: str = ""
    block: str = ""
    new_handle: str = ""
    new_position: tuple[float, float] | None = None
    detail: str = ""


class DrawingPreview(BaseModel):
    source_relpath: str
    original_svg: str
    proposed_svg: str
    changes_svg: str
    added: list[DrawingChange] = Field(default_factory=list)
    removed: list[DrawingChange] = Field(default_factory=list)
    modified: list[DrawingChange] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _svg_from_doc(doc) -> str:
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.layout import Page
    from ezdxf.addons.drawing.svg import SVGBackend

    ctx = RenderContext(doc)
    backend = SVGBackend()
    Frontend(ctx, backend).draw_layout(doc.modelspace())
    return backend.get_string(Page(0, 0))  # Page(0,0) autodetects extents


def _read(path: Path):
    import ezdxf
    from ezdxf.lldxf.const import DXFError

    try:
        return ezdxf.readfile(str(path))
    except (DXFError, OSError) as exc:
        from ..importers.base import DocumentImportError
        raise DocumentImportError(f"could not read DXF {path.name!r}: {exc}") from exc


def render_dxf_svg(workspace, relpath: str, *, limits: ImportLimits | None = None) -> str:
    """Render a DXF file in the workspace to an SVG string."""
    limits = limits or ImportLimits()
    path = resolve_in_workspace(workspace, relpath)
    check_size(path, limits)
    require_module("ezdxf")
    return _svg_from_doc(_read(path))


def _svg_highlighted(path: Path, handles: list[str]) -> str:
    doc = _read(path)
    wanted = set(handles)
    for h in wanted:
        ent = doc.entitydb.get(h)
        if ent is None:
            continue
        try:
            ent.dxf.color = _HIGHLIGHT_ACI
            for att in getattr(ent, "attribs", []) or []:
                att.dxf.color = _HIGHLIGHT_ACI
        except Exception:  # noqa: BLE001 - highlighting is best-effort cosmetics
            continue
    return _svg_from_doc(doc)


_DXF_OP_KINDS = {"dxf_duplicate_block", "dxf_set_attribute", "dxf_move", "dxf_delete",
                 "dxf_rename_tag"}


def _entity_signature(ent) -> str:
    """A value signature for change detection (type, layer, geometry, attributes)."""
    t = ent.dxftype()
    parts: list = [t, str(ent.dxf.get("layer", ""))]
    try:
        if t == "INSERT":
            ip = ent.dxf.insert
            parts += [ent.dxf.name, round(ip.x, 6), round(ip.y, 6)]
            parts.append(tuple(sorted((a.dxf.tag, a.dxf.text) for a in ent.attribs)))
        elif t == "LINE":
            s, e = ent.dxf.start, ent.dxf.end
            parts += [round(s.x, 6), round(s.y, 6), round(e.x, 6), round(e.y, 6)]
        elif t in ("TEXT", "MTEXT"):
            ip = ent.dxf.insert
            parts += [round(ip.x, 6), round(ip.y, 6), ent.text if t == "MTEXT" else ent.dxf.text]
        elif t == "CIRCLE":
            c = ent.dxf.center
            parts += [round(c.x, 6), round(c.y, 6), round(ent.dxf.radius, 6)]
        elif t == "LWPOLYLINE":
            parts.append(tuple((round(p[0], 6), round(p[1], 6)) for p in ent.get_points()))
    except Exception:  # noqa: BLE001 - signature is best-effort
        parts.append("?")
    return str(parts)


def _handle_index(doc) -> dict[str, object]:
    return {ent.dxf.handle: ent for ent in doc.modelspace()}


def _insert_tag(ent) -> str:
    if ent.dxftype() != "INSERT":
        return ""
    for a in ent.attribs:
        if a.dxf.tag.upper() in _TAG_ATTR_KEYS and str(a.dxf.text).strip():
            return str(a.dxf.text).strip()
    return ""


def _describe(ent, op: str) -> DrawingChange:
    t = ent.dxftype()
    pos = None
    if t == "INSERT":
        ip = ent.dxf.insert
        pos = (float(ip.x), float(ip.y))
        return DrawingChange(op=op, new_tag=_insert_tag(ent), block=ent.dxf.name,
                             new_handle=ent.dxf.handle, new_position=pos,
                             detail=f"{t} {ent.dxf.name}")
    return DrawingChange(op=op, new_handle=ent.dxf.handle, detail=t)


def _apply_op(tmp, op, cur_name: str, out_name: str):
    if op.kind == "dxf_duplicate_block":
        return duplicate_block_reference(
            tmp, cur_name, out_name, new_tag=op.params["new_tag"],
            source_tag=op.params.get("source_tag"), source_handle=op.params.get("source_handle"),
            offset=tuple(op.params.get("offset", (0.0, 10.0))), overwrite=True)
    if op.kind == "dxf_set_attribute":
        from ..editing.dxf_edit import set_block_attribute
        return set_block_attribute(
            tmp, cur_name, out_name, attribute=op.params["attribute"], value=op.params["value"],
            source_handle=op.params.get("handle"), source_tag=op.params.get("tag"), overwrite=True)
    if op.kind == "dxf_move":
        from ..editing.dxf_edit import move_entity
        return move_entity(tmp, cur_name, out_name, handle=op.params["handle"],
                           dx=op.params["dx"], dy=op.params["dy"], overwrite=True)
    if op.kind == "dxf_delete":
        from ..editing.dxf_edit import delete_entity
        return delete_entity(tmp, cur_name, out_name, handle=op.params["handle"], overwrite=True)
    if op.kind == "dxf_rename_tag":
        from ..editing.dxf_edit import rename_block_tag
        return rename_block_tag(
            tmp, cur_name, out_name, new_tag=op.params["new_tag"],
            source_handle=op.params.get("handle"), source_tag=op.params.get("tag"), overwrite=True)
    raise ValueError(f"unsupported drawing op {op.kind!r}")


def preview_drawing_change(workspace, change_set, *, limits: ImportLimits | None = None
                           ) -> list[DrawingPreview]:
    """Build original/proposed/changes SVG previews with added/removed/modified redlines."""
    limits = limits or ImportLimits()
    require_module("ezdxf")
    dxf_ops = [o for o in change_set.operations if o.kind in _DXF_OP_KINDS]
    if not dxf_ops:
        return []

    by_source: "OrderedDict[str, list]" = OrderedDict()
    for o in dxf_ops:
        by_source.setdefault(o.source_relpath, []).append(o)

    previews: list[DrawingPreview] = []
    for source, ops in by_source.items():
        src_path = resolve_in_workspace(workspace, source)
        check_size(src_path, limits)
        tmp = Workspace(Path(tempfile.mkdtemp(prefix="pf_dxfprev_")))
        base = Path(source).name
        try:
            shutil.copyfile(src_path, tmp.root / base)
            orig_doc = _read(tmp.root / base)
            orig_sigs = {h: _entity_signature(e) for h, e in _handle_index(orig_doc).items()}
            orig_ents = _handle_index(orig_doc)

            cur = base
            for i, op in enumerate(ops):
                out = f"_proposed_{i}{Path(base).suffix}"
                _apply_op(tmp, op, cur, out)
                cur = out

            prop_doc = _read(tmp.root / cur)
            prop_ents = _handle_index(prop_doc)
            prop_sigs = {h: _entity_signature(e) for h, e in prop_ents.items()}

            added = [_describe(prop_ents[h], "add") for h in prop_ents if h not in orig_sigs]
            removed = [_describe(orig_ents[h], "remove") for h in orig_ents if h not in prop_sigs]
            modified = [_describe(prop_ents[h], "modify")
                        for h in prop_ents if h in orig_sigs and prop_sigs[h] != orig_sigs[h]]

            highlight = [c.new_handle for c in added] + [c.new_handle for c in modified]
            previews.append(DrawingPreview(
                source_relpath=source,
                original_svg=_svg_from_doc(orig_doc),
                proposed_svg=_svg_from_doc(prop_doc),
                changes_svg=_svg_highlighted(tmp.root / cur, highlight),
                added=added, removed=removed, modified=modified,
                warnings=[
                    "the Changes view highlights added and modified entities in red; the "
                    "colour is a visualization annotation, not CAD data",
                    "removed entities are listed (they are absent from the proposed drawing); "
                    "per-entity SVG-to-DXF-handle linking is not provided by the renderer",
                ]))
        finally:
            shutil.rmtree(tmp.root, ignore_errors=True)
    return previews


__all__ = ["DrawingChange", "DrawingPreview", "render_dxf_svg", "preview_drawing_change"]

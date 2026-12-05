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


def preview_drawing_change(workspace, change_set, *, limits: ImportLimits | None = None
                           ) -> list[DrawingPreview]:
    """Build original/proposed/changes SVG previews for the change set's DXF ops."""
    limits = limits or ImportLimits()
    require_module("ezdxf")
    dxf_ops = [o for o in change_set.operations if o.kind == "dxf_duplicate_block"]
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
            original_svg = _svg_from_doc(_read(tmp.root / base))
            cur = base
            added: list[DrawingChange] = []
            for i, op in enumerate(ops):
                out = f"_proposed_{i}{Path(base).suffix}"
                res = duplicate_block_reference(
                    tmp, cur, out,
                    new_tag=op.params["new_tag"],
                    source_tag=op.params.get("source_tag"),
                    source_handle=op.params.get("source_handle"),
                    offset=tuple(op.params.get("offset", (0.0, 10.0))),
                    overwrite=True)
                for dop in res.operations:
                    added.append(DrawingChange(
                        op=dop.op, new_tag=dop.new_tag, block=dop.block,
                        new_handle=dop.new_handle, new_position=dop.new_position,
                        detail=dop.detail))
                cur = out
            proposed_svg = _svg_from_doc(_read(tmp.root / cur))
            changes_svg = _svg_highlighted(tmp.root / cur, [c.new_handle for c in added])
            previews.append(DrawingPreview(
                source_relpath=source,
                original_svg=original_svg,
                proposed_svg=proposed_svg,
                changes_svg=changes_svg,
                added=added,
                warnings=[
                    "the Changes view highlights added entities in red; the colour is a "
                    "visualization annotation, not CAD data",
                    "per-entity SVG-to-DXF-handle linking is not provided by the renderer; "
                    "added entities are listed with their handles and tags instead",
                    "current drawing edits only add entities, so removed/modified entity "
                    "detection is not applicable to this change set",
                ]))
        finally:
            shutil.rmtree(tmp.root, ignore_errors=True)
    return previews


__all__ = ["DrawingChange", "DrawingPreview", "render_dxf_svg", "preview_drawing_change"]

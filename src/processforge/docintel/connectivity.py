"""Deterministic engineering-connectivity recovery from DXF drawings.

Recovers a structured connectivity model — equipment, line/pipe segments, the
connections between them, and junctions/branches — from the real DXF entities
(block references for equipment, LINE/LWPOLYLINE for pipework), keeping every DXF
handle for provenance.

Connectivity is established by an explicit, documented convention, **not** by
visual proximity:

* An equipment block reference has a connection point at its insertion point.
* A line end that coincides with an equipment insertion point within ``tol`` is a
  **verified** connection.
* A line end within the wider ``review_band`` of exactly one equipment is a
  **candidate** connection (``verified=False``) that requires engineer review; a
  line end near two or more equipment is reported **ambiguous**, never resolved.
* A point where three or more line ends meet is a junction/branch.

We would rather report a connection as unknown than assert one that is only
visually close. Flow direction (inlet vs outlet) is **not** inferred here —
geometry alone does not determine it.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from .importers.base import ImportLimits, check_size, require_module, resolve_in_workspace
from .importers.dxf_importer import _TAG_ATTR_KEYS, _block_name_type
from .tags import looks_like_line_number

DEFAULT_TOL = 1e-6          # coincidence tolerance (drawing units)
DEFAULT_REVIEW_BAND = 0.75  # within this (beyond tol) → candidate connection, review


class EquipmentNode(BaseModel):
    tag: str = ""
    handle: str = ""
    block: str = ""
    x: float = 0.0
    y: float = 0.0


class LineSegment(BaseModel):
    handle: str = ""
    layer: str = ""
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    tag: str = ""
    tag_verified: bool = False


class Connection(BaseModel):
    line_handle: str
    end: str                      # "start" | "end"
    x: float
    y: float
    equipment_tag: str = ""
    equipment_handle: str = ""
    # ``verified`` means geometric endpoint coincidence only (the line end sits on
    # the equipment's insertion point within tol). It is necessary but NOT
    # sufficient for an engineering-confirmed physical connection: that would need
    # source conventions, flow direction and tie-in detail this platform does not
    # assert from geometry, so ``engineering_confirmed`` is never set True here.
    verified: bool = False
    engineering_confirmed: bool = False
    basis: str = ""               # why the connection is classified as it is
    distance: float = 0.0
    status: str = "connected"     # "connected" | "candidate" | "ambiguous" | "free"
    reason: str = ""


class Junction(BaseModel):
    x: float
    y: float
    degree: int
    line_handles: list[str] = Field(default_factory=list)


class ConnectivityModel(BaseModel):
    source_relpath: str
    equipment: list[EquipmentNode] = Field(default_factory=list)
    lines: list[LineSegment] = Field(default_factory=list)
    connections: list[Connection] = Field(default_factory=list)
    junctions: list[Junction] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def equipment_by_tag(self, tag: str) -> Optional[EquipmentNode]:
        key = tag.casefold()
        return next((e for e in self.equipment if e.tag.casefold() == key), None)

    def connections_for(self, tag: str) -> list[Connection]:
        key = tag.casefold()
        return [c for c in self.connections if c.equipment_tag.casefold() == key]

    def lines_for(self, tag: str) -> list[LineSegment]:
        handles = {c.line_handle for c in self.connections_for(tag)}
        return [ln for ln in self.lines if ln.handle in handles]

    def verified_connections(self) -> list[Connection]:
        """Geometric endpoint-coincidence connections (not engineering-confirmed)."""
        return [c for c in self.connections if c.verified]

    def engineering_confirmed_connections(self) -> list[Connection]:
        """Connections asserted as engineering-confirmed — none from geometry alone."""
        return [c for c in self.connections if c.engineering_confirmed]


def _dist(ax: float, ay: float, bx: float, by: float) -> float:
    return math.hypot(ax - bx, ay - by)


def _point_on_segment(px: float, py: float, s: LineSegment, tol: float) -> bool:
    # Distance from point to the segment; True if within tol.
    vx, vy = s.x2 - s.x1, s.y2 - s.y1
    wx, wy = px - s.x1, py - s.y1
    seg2 = vx * vx + vy * vy
    if seg2 <= tol * tol:
        return _dist(px, py, s.x1, s.y1) <= tol
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / seg2))
    cx, cy = s.x1 + t * vx, s.y1 + t * vy
    return _dist(px, py, cx, cy) <= tol


def recover_connectivity(
    workspace,
    relpath: str,
    *,
    tol: float = DEFAULT_TOL,
    review_band: float = DEFAULT_REVIEW_BAND,
    limits: ImportLimits | None = None,
) -> ConnectivityModel:
    """Recover a connectivity model from a DXF drawing in the workspace."""
    limits = limits or ImportLimits()
    path: Path = resolve_in_workspace(workspace, relpath)
    check_size(path, limits)
    require_module("ezdxf")
    import ezdxf
    from ezdxf.lldxf.const import DXFError

    try:
        doc = ezdxf.readfile(str(path))
    except (DXFError, OSError) as exc:
        from .importers.base import DocumentImportError
        raise DocumentImportError(f"could not read DXF {relpath!r}: {exc}") from exc
    msp = doc.modelspace()

    model = ConnectivityModel(source_relpath=relpath)

    # Equipment: block references that are equipment/instrument symbols with a tag.
    for ins in msp.query("INSERT"):
        block = ins.dxf.name
        attribs = {a.dxf.tag: a.dxf.text for a in ins.attribs}
        tag = ""
        for k, v in attribs.items():
            if k.upper() in _TAG_ATTR_KEYS and str(v).strip():
                tag = str(v).strip()
                break
        if not tag and _block_name_type(block) is None:
            continue  # title block / legend — not an equipment node
        try:
            x, y = float(ins.dxf.insert.x), float(ins.dxf.insert.y)
        except Exception:  # noqa: BLE001
            x, y = 0.0, 0.0
        model.equipment.append(EquipmentNode(tag=tag, handle=ins.dxf.handle, block=block, x=x, y=y))

    # Line/pipe segments: LINE directly; LWPOLYLINE exploded into segments.
    def add_seg(handle, layer, x1, y1, x2, y2):
        if len(model.lines) >= limits.max_entities:
            return
        model.lines.append(LineSegment(handle=handle, layer=layer,
                                       x1=float(x1), y1=float(y1), x2=float(x2), y2=float(y2)))

    for ln in msp.query("LINE"):
        s, e = ln.dxf.start, ln.dxf.end
        add_seg(ln.dxf.handle, ln.dxf.layer, s.x, s.y, e.x, e.y)
    for pl in msp.query("LWPOLYLINE"):
        pts = [(p[0], p[1]) for p in pl.get_points()]
        for i in range(len(pts) - 1):
            add_seg(pl.dxf.handle, pl.dxf.layer, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])

    # Associate line-number texts with a segment they lie on.
    texts: list[tuple[str, float, float]] = []
    for t in msp.query("TEXT"):
        texts.append((str(t.dxf.text or "").strip(), float(t.dxf.insert.x), float(t.dxf.insert.y)))
    for mt in msp.query("MTEXT"):
        texts.append((str(mt.text or "").strip(), float(mt.dxf.insert.x), float(mt.dxf.insert.y)))
    for content, tx, ty in texts:
        if not looks_like_line_number(content):
            continue
        for seg in model.lines:
            if _point_on_segment(tx, ty, seg, tol):
                if not seg.tag:
                    seg.tag, seg.tag_verified = content.upper(), True
                break
        else:
            # text is a line number but not on any segment — record, do not force-link
            model.warnings.append(f"line number {content!r} is not on any line segment; "
                                  "left unassociated (engineer review)")

    # Connections: classify each line end against equipment insertion points.
    def classify_end(handle, end_name, px, py):
        exact = [(e, 0.0) for e in model.equipment if _dist(px, py, e.x, e.y) <= tol]
        if exact:
            e = exact[0][0]
            return Connection(line_handle=handle, end=end_name, x=px, y=py,
                              equipment_tag=e.tag, equipment_handle=e.handle,
                              verified=True, engineering_confirmed=False,
                              basis="geometric endpoint coincidence",
                              distance=0.0, status="connected",
                              reason="line end coincides with equipment insertion point")
        near = sorted(((e, _dist(px, py, e.x, e.y)) for e in model.equipment
                       if _dist(px, py, e.x, e.y) <= review_band), key=lambda t: t[1])
        if len(near) >= 2:
            return Connection(line_handle=handle, end=end_name, x=px, y=py,
                              verified=False, distance=round(near[0][1], 4), status="ambiguous",
                              reason=f"line end is near {len(near)} equipment; connection unresolved")
        if len(near) == 1:
            e, d = near[0]
            return Connection(line_handle=handle, end=end_name, x=px, y=py,
                              equipment_tag=e.tag, equipment_handle=e.handle,
                              verified=False, distance=round(d, 4), status="candidate",
                              reason="line end is within the review band of equipment; needs confirmation")
        return Connection(line_handle=handle, end=end_name, x=px, y=py,
                          verified=False, distance=0.0, status="free",
                          reason="line end is not at any equipment (free end / tie-in)")

    for seg in model.lines:
        model.connections.append(classify_end(seg.handle, "start", seg.x1, seg.y1))
        model.connections.append(classify_end(seg.handle, "end", seg.x2, seg.y2))

    # Junctions: points where >= 3 line ends coincide.
    ends: list[tuple[float, float, str]] = []
    for seg in model.lines:
        ends.append((seg.x1, seg.y1, seg.handle))
        ends.append((seg.x2, seg.y2, seg.handle))
    used = [False] * len(ends)
    for i in range(len(ends)):
        if used[i]:
            continue
        group = [i]
        for j in range(i + 1, len(ends)):
            if not used[j] and _dist(ends[i][0], ends[i][1], ends[j][0], ends[j][1]) <= tol:
                group.append(j)
        if len(group) >= 3:
            for k in group:
                used[k] = True
            model.junctions.append(Junction(
                x=ends[i][0], y=ends[i][1], degree=len(group),
                line_handles=sorted({ends[k][2] for k in group})))

    ambiguous = [c for c in model.connections if c.status == "ambiguous"]
    candidates = [c for c in model.connections if c.status == "candidate"]
    if ambiguous:
        model.warnings.append(f"{len(ambiguous)} line end(s) are ambiguous (near multiple "
                              "equipment); reported as unknown for engineer review")
    if candidates:
        model.warnings.append(f"{len(candidates)} line end(s) are candidate connections "
                              "(within the review band but not coincident); need confirmation")
    if model.verified_connections():
        model.warnings.append(
            "'verified' connections reflect geometric endpoint coincidence only; engineering "
            "confirmation of a physical connection (source conventions, flow direction, tie-in "
            "detail) is not asserted from geometry and remains an engineering review item")
    return model


__all__ = [
    "EquipmentNode", "LineSegment", "Connection", "Junction", "ConnectivityModel",
    "recover_connectivity", "DEFAULT_TOL", "DEFAULT_REVIEW_BAND",
]

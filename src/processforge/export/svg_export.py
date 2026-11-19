"""Self-contained SVG flowsheet export.

A deterministic layered layout: equipment is placed by its depth in the process
graph (longest path from any feed), feeds sit one column to the left of what they
enter, and products one column to the right of what produces them. Streams with no
declared mass flow are drawn dashed, matching the live UI. The output is a single
standalone ``<svg>`` document — valid on its own and embeddable in the PDF/HTML.
"""

from __future__ import annotations

from typing import Optional
from xml.sax.saxutils import escape

from ..domain.models import Project, Stream, UnitValue

# Geometry (px). Columns are wide enough to carry an arrow label between nodes.
_COL_W = 210
_ROW_H = 96
_MARGIN = 28
_TITLE_H = 64
_EQ_W, _EQ_H = 128, 56
_MK_W, _MK_H = 104, 36
_FOOTER_H = 34


def _depths(project: Project) -> dict[str, int]:
    """Longest-path depth of each equipment over internal (eq→eq) streams."""
    depth = {e.id: 0 for e in project.equipment}
    internal = [
        s for s in project.streams
        if s.source in depth and s.target in depth
    ]
    # Relaxation; bounded by node count so cycles (recycle loops) terminate.
    for _ in range(len(depth) + 1):
        changed = False
        for s in internal:
            nd = depth[s.source] + 1
            if nd > depth[s.target]:
                depth[s.target] = nd
                changed = True
        if not changed:
            break
    return depth


def _flow_label(uv: Optional[UnitValue]) -> str:
    if uv is None:
        return ""
    v = uv.value
    num = f"{v:g}"
    return f"{num} {uv.unit}".strip()


def flowsheet_svg(project: Project, *, width_hint: int = 0) -> str:
    depth = _depths(project)

    # --- node records -----------------------------------------------------
    nodes: dict[str, dict] = {}
    for e in project.equipment:
        nodes[e.id] = {
            "kind": "equipment",
            "label": e.name or e.id,
            "sub": e.kind.value,
            "col": depth[e.id] + 1,
            "w": _EQ_W,
            "h": _EQ_H,
        }

    edges: list[dict] = []
    for i, s in enumerate(project.streams):
        # Resolve start/end drawable nodes, creating feed/product markers.
        if s.source is None:
            start = f"__feed_{i}"
            tcol = (depth.get(s.target, -1) + 1) if s.target in depth else 1
            nodes[start] = {"kind": "feed", "label": s.name or s.id, "sub": "feed",
                            "col": max(tcol - 1, 0), "w": _MK_W, "h": _MK_H}
        else:
            start = s.source
        if s.target is None:
            end = f"__prod_{i}"
            scol = (depth.get(s.source, -1) + 1) if s.source in depth else 0
            nodes[end] = {"kind": "product", "label": s.name or s.id, "sub": "product",
                          "col": scol + 1, "w": _MK_W, "h": _MK_H}
        else:
            end = s.target
        if start in nodes and end in nodes:
            edges.append({"start": start, "end": end, "stream": s})

    if not nodes:
        return _empty_svg(project)

    # --- normalize columns, assign rows ----------------------------------
    min_col = min(n["col"] for n in nodes.values())
    for n in nodes.values():
        n["col"] -= min_col

    by_col: dict[int, list[str]] = {}
    for nid, n in nodes.items():
        by_col.setdefault(n["col"], []).append(nid)
    type_order = {"feed": 0, "equipment": 1, "product": 2}
    for col, ids in by_col.items():
        ids.sort(key=lambda nid: (type_order[nodes[nid]["kind"]], nodes[nid]["label"], nid))
        for row, nid in enumerate(ids):
            nodes[nid]["row"] = row

    max_col = max(n["col"] for n in nodes.values())
    max_rows = max(len(ids) for ids in by_col.values())

    for n in nodes.values():
        n["x"] = _MARGIN + n["col"] * _COL_W
        n["y"] = _MARGIN + _TITLE_H + n["row"] * _ROW_H
        n["cx"] = n["x"] + n["w"] / 2
        n["cy"] = n["y"] + n["h"] / 2

    width = max(_MARGIN * 2 + (max_col + 1) * _COL_W, width_hint, 420)
    height = _MARGIN * 2 + _TITLE_H + max_rows * _ROW_H + _FOOTER_H

    # --- render -----------------------------------------------------------
    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" font-family="Helvetica, Arial, sans-serif">'
    )
    parts.append(_DEFS)
    parts.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>')
    title = escape(f"{project.name}")
    parts.append(
        f'<text x="{_MARGIN}" y="34" font-size="20" font-weight="700" fill="#0f172a">{title}</text>'
    )
    parts.append(
        f'<text x="{_MARGIN}" y="52" font-size="12" fill="#64748b">'
        f'Flowsheet · revision {project.revision} · {len(project.equipment)} equipment, '
        f'{len(project.streams)} streams</text>'
    )

    # Edges first (under nodes).
    for e in edges:
        parts.append(_render_edge(nodes[e["start"]], nodes[e["end"]], e["stream"]))
    # Nodes.
    for nid, n in nodes.items():
        parts.append(_render_node(n))

    # Legend + draft footer.
    ly = height - _FOOTER_H + 12
    parts.append(
        f'<line x1="{_MARGIN}" y1="{ly}" x2="{_MARGIN + 26}" y2="{ly}" '
        f'class="edge" marker-end="url(#arrow)"/>'
        f'<text x="{_MARGIN + 34}" y="{ly + 4}" font-size="11" fill="#475569">has mass flow</text>'
        f'<line x1="{_MARGIN + 150}" y1="{ly}" x2="{_MARGIN + 176}" y2="{ly}" '
        f'class="edge noflow" marker-end="url(#arrow)"/>'
        f'<text x="{_MARGIN + 184}" y="{ly + 4}" font-size="11" fill="#475569">no flow data</text>'
        f'<text x="{width - _MARGIN}" y="{ly + 4}" font-size="10" fill="#94a3b8" '
        f'text-anchor="end">ProcessForge AI — draft for review</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


_DEFS = (
    '<defs>'
    '<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
    'markerHeight="7" orient="auto-start-reverse">'
    '<path d="M0,0 L10,5 L0,10 z" fill="#475569"/></marker>'
    '<style>'
    '.edge{stroke:#475569;stroke-width:1.6;fill:none;}'
    '.edge.noflow{stroke-dasharray:5 4;stroke:#94a3b8;}'
    '.equipment{fill:#eef2ff;stroke:#4f46e5;stroke-width:1.6;}'
    '.feed{fill:#ecfdf5;stroke:#059669;stroke-width:1.4;}'
    '.product{fill:#fff7ed;stroke:#ea580c;stroke-width:1.4;}'
    '</style>'
    '</defs>'
)


def _render_node(n: dict) -> str:
    label = escape(n["label"])
    sub = escape(n["sub"])
    rx = 10 if n["kind"] == "equipment" else 16
    cls = n["kind"]
    tx = n["cx"]
    return (
        f'<g>'
        f'<rect x="{n["x"]:.1f}" y="{n["y"]:.1f}" width="{n["w"]}" height="{n["h"]}" '
        f'rx="{rx}" class="{cls}"/>'
        f'<text x="{tx:.1f}" y="{n["cy"] - 2:.1f}" text-anchor="middle" font-size="13" '
        f'font-weight="600" fill="#0f172a">{label}</text>'
        f'<text x="{tx:.1f}" y="{n["cy"] + 13:.1f}" text-anchor="middle" font-size="10" '
        f'fill="#64748b">{sub}</text>'
        f'</g>'
    )


def _render_edge(src: dict, dst: dict, stream: Stream) -> str:
    x1 = src["x"] + src["w"]
    y1 = src["cy"]
    x2 = dst["x"]
    y2 = dst["cy"]
    cls = "edge" if stream.mass_flow is not None else "edge noflow"
    mx = (x1 + x2) / 2
    my = (y1 + y2) / 2
    name = escape(stream.name or stream.id)
    flow = escape(_flow_label(stream.mass_flow))
    label = f"{name}  {flow}".strip()
    # When nodes are on the same row, lift the label above the straight line.
    label_y = my - 6 if abs(y1 - y2) < 1 else my - 4
    return (
        f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
        f'class="{cls}" marker-end="url(#arrow)"/>'
        f'<text x="{mx:.1f}" y="{label_y:.1f}" text-anchor="middle" font-size="10.5" '
        f'fill="#334155">{label}</text>'
    )


def _empty_svg(project: Project) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 120" width="420" '
        'height="120" font-family="Helvetica, Arial, sans-serif">'
        '<rect width="420" height="120" fill="#ffffff"/>'
        f'<text x="24" y="40" font-size="18" font-weight="700" fill="#0f172a">'
        f'{escape(project.name)}</text>'
        '<text x="24" y="70" font-size="13" fill="#64748b">'
        'No equipment or streams to draw yet.</text>'
        '</svg>'
    )


__all__ = ["flowsheet_svg"]

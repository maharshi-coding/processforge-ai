"""CSV exporters for streams and equipment.

Units are never dropped: each physical quantity is written as an explicit
``*_value`` / ``*_unit`` column pair so a spreadsheet import stays dimensionally
unambiguous. Composition and equipment parameters are serialized compactly but
losslessly.
"""

from __future__ import annotations

import csv
import io
from typing import Optional

from ..domain.models import Project, UnitValue


def _val(uv: Optional[UnitValue]) -> str:
    return "" if uv is None else repr(uv.value)


def _unit(uv: Optional[UnitValue]) -> str:
    return "" if uv is None else uv.unit


def _composition(comp: dict[str, float]) -> str:
    # "water:0.667;ethanol:0.333" — stable, sorted, re-parseable.
    return ";".join(f"{k}:{comp[k]!r}" for k in sorted(comp))


def _params(params: dict[str, UnitValue]) -> str:
    return ";".join(f"{k}={params[k].value!r} {params[k].unit}".rstrip() for k in sorted(params))


STREAM_COLUMNS = [
    "id",
    "name",
    "source",
    "target",
    "mass_flow_value",
    "mass_flow_unit",
    "temperature_value",
    "temperature_unit",
    "pressure_value",
    "pressure_unit",
    "cp_value",
    "cp_unit",
    "composition",
]

EQUIPMENT_COLUMNS = [
    "id",
    "name",
    "kind",
    "position_x",
    "position_y",
    "params",
]


def streams_csv(project: Project) -> str:
    """One row per material stream. ``source``/``target`` empty means feed/product."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(STREAM_COLUMNS)
    for s in project.streams:
        w.writerow(
            [
                s.id,
                s.name,
                s.source or "",
                s.target or "",
                _val(s.mass_flow),
                _unit(s.mass_flow),
                _val(s.temperature),
                _unit(s.temperature),
                _val(s.pressure),
                _unit(s.pressure),
                _val(s.cp),
                _unit(s.cp),
                _composition(s.composition),
            ]
        )
    return buf.getvalue()


def equipment_csv(project: Project) -> str:
    """One row per equipment item, with its topology kind and parameters."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(EQUIPMENT_COLUMNS)
    for e in project.equipment:
        w.writerow(
            [
                e.id,
                e.name,
                e.kind.value,
                repr(e.position.x),
                repr(e.position.y),
                _params(e.params),
            ]
        )
    return buf.getvalue()


__all__ = ["streams_csv", "equipment_csv", "STREAM_COLUMNS", "EQUIPMENT_COLUMNS"]

"""Register-classification heuristics shared by the XLSX and CSV importers.

Given a header row, decide which engineering register it is (equipment list, line
list, instrument index, ...), which column holds the row identifier, and — for an
equipment list — refine a row's type from its Type/Service column. The helpers are
generic over the column-key type (a spreadsheet column letter or a CSV column
index), so both importers share one source of truth.
"""

from __future__ import annotations

from typing import Any

from ..model import EntityType

# Register kind → (default entity type, header keywords that identify the kind).
REGISTERS: list[tuple[str, EntityType, set[str]]] = [
    ("line_list", EntityType.PIPELINE, {"line", "line no", "line number", "pipe", "from", "to"}),
    ("instrument_index", EntityType.INSTRUMENT, {"instrument", "loop", "loop no", "measured"}),
    ("motor_list", EntityType.MOTOR, {"motor", "kw", "hp", "rpm", "driven"}),
    ("cable_list", EntityType.CABLE, {"cable", "cores", "conductor", "feeder"}),
    ("valve_list", EntityType.VALVE, {"valve", "valve tag", "actuator"}),
    ("equipment_list", EntityType.EQUIPMENT, {"equipment", "tag", "service", "item"}),
]

TAG_HEADER_KEYWORDS = [
    "tag no", "tag number", "tag", "line no", "line number", "line",
    "instrument", "motor no", "motor", "cable no", "cable", "valve tag",
    "valve no", "item no", "item", "equipment no", "equipment", "number", "no",
]

TYPE_KEYWORDS: list[tuple[str, EntityType]] = [
    ("pump", EntityType.PUMP),
    ("tank", EntityType.TANK),
    ("vessel", EntityType.VESSEL),
    ("drum", EntityType.VESSEL),
    ("column", EntityType.VESSEL),
    ("exchanger", EntityType.HEAT_EXCHANGER),
    ("cooler", EntityType.HEAT_EXCHANGER),
    ("heater", EntityType.HEAT_EXCHANGER),
    ("compressor", EntityType.COMPRESSOR),
    ("valve", EntityType.VALVE),
    ("motor", EntityType.MOTOR),
]


def norm(v: Any) -> str:
    return str(v).strip().casefold() if v is not None else ""


def classify_register(headers: list[str]) -> tuple[str, EntityType]:
    hset = {norm(h) for h in headers if norm(h)}
    joined = " ".join(hset)
    best_kind, best_type, best_score = "unknown", EntityType.UNKNOWN, 0
    for kind, etype, keywords in REGISTERS:
        score = sum(1 for kw in keywords if kw in hset or kw in joined)
        if score > best_score:
            best_kind, best_type, best_score = kind, etype, score
    return best_kind, best_type


def find_tag_column(headers: dict) -> Any | None:
    """Return the column key whose header best matches a tag/identifier."""
    norm_map = {col: norm(h) for col, h in headers.items()}
    for kw in TAG_HEADER_KEYWORDS:
        for col, h in norm_map.items():
            if h == kw:
                return col
    for kw in TAG_HEADER_KEYWORDS:
        for col, h in norm_map.items():
            if kw in h:
                return col
    return None


def refine_type(default_type: EntityType, headers: dict, row: dict) -> EntityType:
    if default_type is not EntityType.EQUIPMENT:
        return default_type
    for col, h in headers.items():
        if "type" in norm(h) or "service" in norm(h):
            val = norm(row.get(col))
            for kw, etype in TYPE_KEYWORDS:
                if kw in val:
                    return etype
    return default_type


__all__ = ["REGISTERS", "TAG_HEADER_KEYWORDS", "TYPE_KEYWORDS",
           "norm", "classify_register", "find_tag_column", "refine_type"]

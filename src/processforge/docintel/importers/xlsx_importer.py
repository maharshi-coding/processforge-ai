"""XLSX engineering-register importer (openpyxl).

Reads engineering registers — equipment lists, line lists, instrument indexes,
motor and cable lists — into :class:`EngineeringEntity` records with per-row cell
provenance. The workbook is opened **read-only and macro-free**: cell values and
formula expressions are extracted, embedded code is never executed.

Each sheet is classified by its header row into a register kind, which sets the
default entity type for its rows. A row's tag is read verbatim from the detected
tag/identifier column; rows with no usable identifier are kept but flagged
ambiguous. Values that are spreadsheet formulas are recorded as the formula
expression (not a computed number) and flagged, because openpyxl does not compute
formulas and treating an uncomputed formula as a verified value would be wrong.
"""

from __future__ import annotations

from pathlib import Path

from ..model import (
    DocumentKind,
    EngineeringEntity,
    EntityType,
    SourceDocument,
    SourceRef,
    ValueStatus,
)
from .base import (
    DocumentImportError,
    ImportLimits,
    ImportResult,
    check_size,
    require_module,
    resolve_in_workspace,
    sha256_of,
)

# Register kind → (default entity type, header keywords that identify the kind).
# Ordered: the first kind whose keywords score highest wins.
_REGISTERS: list[tuple[str, EntityType, set[str]]] = [
    ("line_list", EntityType.PIPELINE, {"line", "line no", "line number", "pipe", "from", "to"}),
    ("instrument_index", EntityType.INSTRUMENT, {"instrument", "loop", "loop no", "measured"}),
    ("motor_list", EntityType.MOTOR, {"motor", "kw", "hp", "rpm", "driven"}),
    ("cable_list", EntityType.CABLE, {"cable", "cores", "conductor", "feeder"}),
    ("valve_list", EntityType.VALVE, {"valve", "valve tag", "actuator"}),
    ("equipment_list", EntityType.EQUIPMENT, {"equipment", "tag", "service", "item"}),
]

# Keywords for the column that holds the row identifier, best match first.
_TAG_HEADER_KEYWORDS = [
    "tag no", "tag number", "tag", "line no", "line number", "line",
    "instrument", "motor no", "motor", "cable no", "cable", "valve tag",
    "valve no", "item no", "item", "equipment no", "equipment", "number", "no",
]

# Row "type" column values → a refined entity type (equipment lists only).
_TYPE_KEYWORDS: list[tuple[str, EntityType]] = [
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


def _norm(v: object) -> str:
    return str(v).strip().casefold() if v is not None else ""


def _classify_register(headers: list[str]) -> tuple[str, EntityType]:
    hset = {_norm(h) for h in headers if _norm(h)}
    joined = " ".join(hset)
    best_kind, best_type, best_score = "unknown", EntityType.UNKNOWN, 0
    for kind, etype, keywords in _REGISTERS:
        score = sum(1 for kw in keywords if kw in hset or kw in joined)
        if score > best_score:
            best_kind, best_type, best_score = kind, etype, score
    return best_kind, best_type


def _find_tag_column(headers: dict[str, str]) -> str | None:
    """Return the column letter whose header best matches a tag/identifier."""
    norm = {col: _norm(h) for col, h in headers.items()}
    for kw in _TAG_HEADER_KEYWORDS:
        for col, h in norm.items():
            if h == kw:
                return col
    for kw in _TAG_HEADER_KEYWORDS:
        for col, h in norm.items():
            if kw in h:
                return col
    return None


def _refine_type(default_type: EntityType, headers: dict[str, str],
                 row: dict[str, object]) -> EntityType:
    if default_type is not EntityType.EQUIPMENT:
        return default_type
    for col, h in headers.items():
        if "type" in _norm(h) or "service" in _norm(h):
            val = _norm(row.get(col))
            for kw, etype in _TYPE_KEYWORDS:
                if kw in val:
                    return etype
    return default_type


def import_xlsx(
    workspace,
    relpath: str,
    *,
    limits: ImportLimits | None = None,
    document_id: str | None = None,
) -> ImportResult:
    """Import engineering registers from an XLSX workbook."""
    limits = limits or ImportLimits()
    path: Path = resolve_in_workspace(workspace, relpath)
    size = check_size(path, limits)
    digest = sha256_of(path)

    require_module("openpyxl")
    import openpyxl

    try:
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=False, keep_vba=False)
    except Exception as exc:  # noqa: BLE001 - openpyxl raises a variety of errors
        raise DocumentImportError(f"could not read XLSX {relpath!r}: {exc}") from exc

    warnings: list[str] = []
    kwargs = {"kind": DocumentKind.XLSX, "filename": path.name, "relpath": relpath,
              "sha256": digest, "size_bytes": size,
              "metadata": {"sheets": list(wb.sheetnames)}}
    if document_id is not None:
        kwargs["id"] = document_id
    document = SourceDocument(**kwargs)
    doc_id = document.id
    result = ImportResult(document=document, warnings=warnings)

    sheet_info: dict[str, dict] = {}
    cells_seen = 0
    formula_cells = 0
    truncated = False

    try:
        for ws in wb.worksheets:
            headers: dict[str, str] = {}
            header_row_idx: int | None = None
            rows_emitted = 0

            for r_idx, row in enumerate(ws.iter_rows(), start=1):
                if truncated:
                    break
                cells = [c for c in row if c.value is not None]
                cells_seen += len(row)
                if cells_seen > limits.max_cells:
                    truncated = True
                    break

                if header_row_idx is None:
                    # First row with >=2 non-empty text cells is the header.
                    text_cells = [c for c in cells if isinstance(c.value, str) and c.value.strip()]
                    if len(text_cells) >= 2:
                        header_row_idx = r_idx
                        for c in text_cells:
                            headers[c.column_letter] = c.value.strip()
                    continue

                if not cells:
                    continue  # blank separator row

                row_values: dict[str, object] = {}
                for c in row:
                    if c.value is None:
                        continue
                    val = c.value
                    if isinstance(val, str) and val.startswith("="):
                        formula_cells += 1
                        row_values[c.column_letter] = val  # keep the expression, uncomputed
                    else:
                        row_values[c.column_letter] = val

                if ws.title not in sheet_info:
                    kind, default_type = _classify_register(list(headers.values()))
                    tag_col = _find_tag_column(headers)
                    sheet_info[ws.title] = {"kind": kind, "type": default_type,
                                            "tag_col": tag_col, "header_row": header_row_idx,
                                            "headers": dict(headers)}
                info = sheet_info[ws.title]
                tag_col = info["tag_col"]

                tag_raw = row_values.get(tag_col) if tag_col else None
                tag = str(tag_raw).strip() if tag_raw is not None else ""
                is_formula_tag = isinstance(tag_raw, str) and tag_raw.startswith("=")
                attributes = {headers.get(col, col): v for col, v in row_values.items()}
                etype = _refine_type(info["type"], info["headers"], row_values)

                ambiguous = (not tag) or is_formula_tag
                tag_cell = f"{tag_col}{r_idx}" if tag_col else ""
                entity = EngineeringEntity(
                    entity_type=etype,
                    tag="" if is_formula_tag else tag,
                    attributes=attributes,
                    sources=[SourceRef(
                        document_id=doc_id,
                        location=f"{ws.title}!{r_idx}",
                        method="xlsx_row",
                        confidence=0.9 if tag and not is_formula_tag else 0.3,
                        detail=f"register={info['kind']}; tag_cell={tag_cell or 'none'}",
                    )],
                    status=ValueStatus.UNKNOWN if ambiguous else ValueStatus.EXPLICIT,
                    ambiguous=ambiguous,
                    notes=("tag column is a formula; value uncomputed" if is_formula_tag
                           else "" if tag else "no identifier column value in this row"),
                )
                if len(result.entities) < limits.max_entities:
                    result.entities.append(entity)
                    rows_emitted += 1
                else:
                    truncated = True
                    break

            if header_row_idx is None:
                warnings.append(f"sheet {ws.title!r}: no header row found; skipped")
            else:
                info = sheet_info.get(ws.title, {})
                if info.get("kind") in (None, "unknown"):
                    warnings.append(f"sheet {ws.title!r}: register kind not recognised from "
                                    "headers; rows typed as unknown")
                if info.get("tag_col") is None:
                    warnings.append(f"sheet {ws.title!r}: no identifier column detected; "
                                    "rows flagged ambiguous")
    finally:
        wb.close()

    document.metadata["registers"] = {
        name: {"kind": i["kind"], "entity_type": i["type"].value if hasattr(i["type"], "value") else i["type"],
               "header_row": i["header_row"], "tag_column": i["tag_col"]}
        for name, i in sheet_info.items()
    }
    document.unsupported.append(
        "only cell values and formula expressions are extracted; charts, images, "
        "merged-cell layout and conditional formatting are not represented"
    )
    if path.suffix.lower() == ".xlsm":
        document.unsupported.append("macros were not loaded or executed")
    if formula_cells:
        warnings.append(f"{formula_cells} formula cell(s) read as expressions "
                        "(uncomputed; openpyxl does not evaluate formulas)")
    if truncated:
        warnings.append(f"cell/entity limit reached ({limits.max_cells} cells / "
                        f"{limits.max_entities} entities); extraction truncated")

    ambiguous_n = sum(1 for e in result.entities if e.ambiguous)
    if ambiguous_n:
        warnings.append(f"{ambiguous_n} register row(s) had no usable identifier; flagged ambiguous")

    return result


__all__ = ["import_xlsx"]

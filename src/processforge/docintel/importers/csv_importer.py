"""CSV engineering-register importer (standard library).

Imports a single-table CSV register (equipment list, line list, ...) using the
same register-classification heuristics as the XLSX importer. Each data row becomes
an entity with row-level provenance. Values are read verbatim; nothing is invented,
and a row with no identifier is flagged ambiguous rather than guessed.
"""

from __future__ import annotations

import csv as _csv
import io
from pathlib import Path

from ..model import (
    DocumentKind,
    EngineeringEntity,
    SourceDocument,
    SourceRef,
    ValueStatus,
)
from .base import ImportLimits, ImportResult, check_size, resolve_in_workspace, sha256_of
from .registers import classify_register, find_tag_column, refine_type


def import_csv(
    workspace,
    relpath: str,
    *,
    limits: ImportLimits | None = None,
    document_id: str | None = None,
) -> ImportResult:
    """Import an engineering register from a CSV file."""
    limits = limits or ImportLimits()
    path: Path = resolve_in_workspace(workspace, relpath)
    size = check_size(path, limits)
    digest = sha256_of(path)

    text = path.read_text(encoding="utf-8-sig", errors="replace")
    rows = list(_csv.reader(io.StringIO(text)))

    kwargs = {"kind": DocumentKind.CSV, "filename": path.name, "relpath": relpath,
              "sha256": digest, "size_bytes": size, "metadata": {"rows": len(rows)}}
    if document_id is not None:
        kwargs["id"] = document_id
    document = SourceDocument(**kwargs)
    result = ImportResult(document=document, warnings=[])

    # Header = first row with >= 2 non-empty text cells.
    header_row = None
    headers: dict[int, str] = {}
    for r_idx, row in enumerate(rows, start=1):
        nonempty = [c for c in row if str(c).strip()]
        if len(nonempty) >= 2:
            header_row = r_idx
            headers = {i: str(c).strip() for i, c in enumerate(row) if str(c).strip()}
            break
    if header_row is None:
        result.warnings.append("no header row found; nothing imported")
        document.unsupported.append("file had no recognisable header row")
        return result

    kind, default_type = classify_register(list(headers.values()))
    tag_col = find_tag_column(headers)

    cells_seen = 0
    for r_idx in range(header_row + 1, len(rows) + 1):
        row = rows[r_idx - 1]
        cells_seen += len(row)
        if cells_seen > limits.max_cells or len(result.entities) >= limits.max_entities:
            result.warnings.append("cell/entity limit reached; extraction truncated")
            break
        row_values = {i: v for i, v in enumerate(row) if str(v).strip() != ""}
        if not row_values:
            continue
        attributes = {headers.get(i, f"col{i + 1}"): v for i, v in row_values.items()}
        tag = str(row_values.get(tag_col, "")).strip() if tag_col is not None else ""
        etype = refine_type(default_type, headers, row_values)
        ambiguous = not tag
        result.entities.append(EngineeringEntity(
            entity_type=etype, tag=tag, attributes=attributes,
            sources=[SourceRef(document_id=document.id, location=f"row {r_idx}",
                               method="csv_row", confidence=0.9 if tag else 0.3,
                               detail=f"register={kind}; tag_cell=row{r_idx}")],
            status=ValueStatus.EXPLICIT if tag else ValueStatus.UNKNOWN,
            ambiguous=ambiguous,
            notes="" if tag else "no identifier column value in this row"))

    document.metadata["register"] = {"kind": kind, "entity_type": default_type.value,
                                     "header_row": header_row}
    document.unsupported.append("a CSV holds one flat table; cell formatting, formulas "
                                "and multiple sheets are not represented")
    ambiguous_n = sum(1 for e in result.entities if e.ambiguous)
    if ambiguous_n:
        result.warnings.append(f"{ambiguous_n} row(s) had no usable identifier; flagged ambiguous")
    if kind == "unknown":
        result.warnings.append("register kind not recognised from headers; rows typed as unknown")
    return result


__all__ = ["import_csv"]

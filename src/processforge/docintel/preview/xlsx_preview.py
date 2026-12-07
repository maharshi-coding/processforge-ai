"""XLSX register difference preview (original vs proposed).

Builds the proposed workbook by actually replaying the change set's register
operations on a throwaway copy (never the source), then diffs it against the
original cell-by-cell: added rows, modified cells, deleted values — per worksheet.
The source workbook is never modified and formulas/formatting are preserved (the
diff reads values and formula expressions; it does not strip them).
"""

from __future__ import annotations

import shutil
import tempfile
from collections import OrderedDict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ...security.paths import Workspace
from ..importers.base import ImportLimits, check_size, require_module, resolve_in_workspace
from ..editing.xlsx_edit import append_register_row, append_register_rows, set_cells

_XLSX_OP_KINDS = {"xlsx_append_row", "xlsx_append_rows", "xlsx_set_cells"}


def _apply_xlsx_op(tmp, op, cur_name: str, out_name: str):
    if op.kind == "xlsx_append_row":
        return append_register_row(tmp, cur_name, out_name, op.params["sheet"],
                                   op.params["values"], overwrite=True)
    if op.kind == "xlsx_append_rows":
        return append_register_rows(tmp, cur_name, out_name, op.params["rows"], overwrite=True)
    if op.kind == "xlsx_set_cells":
        return set_cells(tmp, cur_name, out_name, op.params["cells"], overwrite=True)
    raise ValueError(f"unsupported register op {op.kind!r}")


class CellChange(BaseModel):
    sheet: str
    cell: str
    header: str = ""
    original: Any = None
    proposed: Any = None


class AddedRow(BaseModel):
    sheet: str
    row: int
    cells: dict = Field(default_factory=dict)  # header -> value


class RegisterPreview(BaseModel):
    source_relpath: str
    sheets: list[str] = Field(default_factory=list)
    added_rows: list[AddedRow] = Field(default_factory=list)
    modified_cells: list[CellChange] = Field(default_factory=list)
    deleted_cells: list[CellChange] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _jsonable(v: Any) -> Any:
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return str(v)


def _grid(path: Path) -> dict:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=False)
    out: dict = {}
    try:
        for ws in wb.worksheets:
            cells: dict[tuple[int, str], Any] = {}
            headers: dict[str, str] = {}
            header_row: int | None = None
            for r_idx, row in enumerate(ws.iter_rows(), start=1):
                for c in row:
                    if c.value is not None:
                        cells[(r_idx, c.column_letter)] = _jsonable(c.value)
                if header_row is None:
                    text = [c for c in row if isinstance(c.value, str) and c.value.strip()]
                    if len(text) >= 2:
                        header_row = r_idx
                        headers = {c.column_letter: c.value.strip() for c in text}
            out[ws.title] = {
                "cells": cells, "headers": headers, "header_row": header_row,
                "max_row": max((r for (r, _) in cells), default=0),
            }
    finally:
        wb.close()
    return out


def _diff(source: str, orig: dict, prop: dict) -> RegisterPreview:
    added: list[AddedRow] = []
    modified: list[CellChange] = []
    deleted: list[CellChange] = []
    for sheet, pg in prop.items():
        og = orig.get(sheet, {"cells": {}, "headers": {}, "max_row": 0})
        headers = pg["headers"] or og.get("headers", {})
        omax = og.get("max_row", 0)
        rows: dict[int, dict[str, Any]] = {}
        for (r, col), v in pg["cells"].items():
            rows.setdefault(r, {})[col] = v
        for r in sorted(rows):
            if r > omax:
                added.append(AddedRow(sheet=sheet, row=r,
                                      cells={headers.get(col, col): val for col, val in rows[r].items()}))
        for key, v in pg["cells"].items():
            if key in og["cells"] and og["cells"][key] != v:
                r, col = key
                modified.append(CellChange(sheet=sheet, cell=f"{col}{r}", header=headers.get(col, col),
                                           original=og["cells"][key], proposed=v))
        for key, v in og["cells"].items():
            if key not in pg["cells"]:
                r, col = key
                deleted.append(CellChange(sheet=sheet, cell=f"{col}{r}", header=headers.get(col, col),
                                          original=v))
    return RegisterPreview(
        source_relpath=source, sheets=list(prop.keys()),
        added_rows=added, modified_cells=modified, deleted_cells=deleted,
        warnings=["formula cells are shown as their expression (openpyxl does not evaluate "
                  "formulas); charts/images are not part of the cell diff"])


def preview_register_change(workspace, change_set, *, limits: ImportLimits | None = None
                            ) -> list[RegisterPreview]:
    """Build an original-vs-proposed cell diff for the change set's register ops."""
    limits = limits or ImportLimits()
    require_module("openpyxl")
    xlsx_ops = [o for o in change_set.operations if o.kind in _XLSX_OP_KINDS]
    if not xlsx_ops:
        return []

    by_source: "OrderedDict[str, list]" = OrderedDict()
    for o in xlsx_ops:
        by_source.setdefault(o.source_relpath, []).append(o)

    previews: list[RegisterPreview] = []
    for source, ops in by_source.items():
        src_path = resolve_in_workspace(workspace, source)
        check_size(src_path, limits)
        tmp = Workspace(Path(tempfile.mkdtemp(prefix="pf_xlsxprev_")))
        base = Path(source).name
        try:
            shutil.copyfile(src_path, tmp.root / base)
            cur = base
            for i, op in enumerate(ops):
                out = f"_proposed_{i}{Path(base).suffix}"
                _apply_xlsx_op(tmp, op, cur, out)
                cur = out
            previews.append(_diff(source, _grid(tmp.root / base), _grid(tmp.root / cur)))
        finally:
            shutil.rmtree(tmp.root, ignore_errors=True)
    return previews


__all__ = ["CellChange", "AddedRow", "RegisterPreview", "preview_register_change"]

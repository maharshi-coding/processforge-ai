"""XLSX register editing: structured, non-destructive row insertion.

Appends a row to an engineering register (equipment list, motor list, ...) by
loading the real workbook — preserving existing sheets, cell styles, number
formats and formulas — and writing the result to a **separate** output file so the
source register is never overwritten by default.

Values are placed only into columns that already exist (matched by header text);
a provided field with no matching column is reported as unmapped rather than
silently dropped or used to mangle the sheet structure. Missing fields are left
blank — the editor never invents a value.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from ..importers.base import ImportLimits, check_size, require_module, resolve_in_workspace


class RegisterEditError(Exception):
    """Raised when a register edit cannot be performed safely."""


class RegisterEditResult(BaseModel):
    source_relpath: str
    output_relpath: str
    sheet: str
    new_row: int
    written: dict = Field(default_factory=dict)      # header -> value actually written
    unmapped: list[str] = Field(default_factory=list)  # provided headers with no column
    warnings: list[str] = Field(default_factory=list)


def _find_headers(ws, scan_rows: int = 15) -> tuple[int | None, dict[int, str]]:
    """Return (header_row_index, {column_index: header_text})."""
    for r_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=scan_rows), start=1):
        text_cells = [c for c in row if isinstance(c.value, str) and c.value.strip()]
        if len(text_cells) >= 2:
            return r_idx, {c.column: c.value.strip() for c in text_cells}
    return None, {}


def append_register_row(
    workspace,
    source_relpath: str,
    output_relpath: str,
    sheet_name: str,
    values: dict,
    *,
    overwrite: bool = False,
    limits: ImportLimits | None = None,
) -> RegisterEditResult:
    """Append ``values`` as a new row to ``sheet_name`` and write to a new file."""
    limits = limits or ImportLimits()
    src_path: Path = resolve_in_workspace(workspace, source_relpath)
    check_size(src_path, limits)

    try:
        out_path: Path = workspace.resolve(output_relpath)
    except Exception as exc:
        raise RegisterEditError(str(exc)) from exc
    if out_path.resolve() == src_path.resolve() and not overwrite:
        raise RegisterEditError("output path equals the source; refusing to overwrite the "
                                "original register (pass overwrite=True to allow)")
    if out_path.exists() and not overwrite:
        raise RegisterEditError(f"output {output_relpath!r} already exists (pass overwrite=True)")

    require_module("openpyxl")
    import openpyxl

    try:
        wb = openpyxl.load_workbook(str(src_path))  # not read_only: preserves styles/formulas
    except Exception as exc:  # noqa: BLE001
        raise RegisterEditError(f"could not read XLSX {source_relpath!r}: {exc}") from exc

    if sheet_name not in wb.sheetnames:
        wb.close()
        raise RegisterEditError(f"sheet {sheet_name!r} not found; sheets: {wb.sheetnames}")

    ws = wb[sheet_name]
    header_row, headers = _find_headers(ws)
    if header_row is None:
        wb.close()
        raise RegisterEditError(f"sheet {sheet_name!r} has no header row to map columns to")

    norm = {text.strip().casefold(): col for col, text in headers.items()}
    new_row = ws.max_row + 1
    written: dict = {}
    unmapped: list[str] = []
    for header, val in values.items():
        col = norm.get(str(header).strip().casefold())
        if col is None:
            unmapped.append(str(header))
            continue
        ws.cell(row=new_row, column=col, value=val)
        written[str(header)] = val

    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        wb.save(str(out_path))
    finally:
        wb.close()

    warnings = ["openpyxl preserves cell values, styles, number formats and formulas; "
                "charts, images and some drawing objects may not survive the round-trip"]
    if unmapped:
        warnings.append(f"no column matched for: {', '.join(unmapped)} (not written)")

    return RegisterEditResult(
        source_relpath=source_relpath, output_relpath=output_relpath,
        sheet=sheet_name, new_row=new_row, written=written,
        unmapped=unmapped, warnings=warnings)


__all__ = ["RegisterEditError", "RegisterEditResult", "append_register_row"]

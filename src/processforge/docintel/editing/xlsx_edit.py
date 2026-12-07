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


def append_register_rows(
    workspace,
    source_relpath: str,
    output_relpath: str,
    rows: list[dict],
    *,
    overwrite: bool = False,
    limits: ImportLimits | None = None,
) -> RegisterEditResult:
    """Append several rows (possibly to different sheets) to one workbook, once.

    ``rows`` is a list of ``{"sheet": name, "values": {header: value}}``. The
    workbook is loaded once and saved once, so multiple rows that belong in the
    same file (an equipment row *and* a motor row in a multi-sheet register) are
    applied as a single atomic output — never two ops racing on the same file.
    Every sheet must exist; a provided header with no column is reported, not
    invented. Returns a result summarising the first row (for redline display),
    with per-row detail in ``warnings``.
    """
    limits = limits or ImportLimits()
    src_path: Path = resolve_in_workspace(workspace, source_relpath)
    check_size(src_path, limits)
    if not rows:
        raise RegisterEditError("no rows to append")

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
        wb = openpyxl.load_workbook(str(src_path))
    except Exception as exc:  # noqa: BLE001
        raise RegisterEditError(f"could not read XLSX {source_relpath!r}: {exc}") from exc

    first_sheet = ""
    first_row_idx = 0
    first_written: dict = {}
    all_unmapped: list[str] = []
    detail: list[str] = []
    try:
        for i, row in enumerate(rows):
            sheet_name = row["sheet"]
            values = row["values"]
            if sheet_name not in wb.sheetnames:
                raise RegisterEditError(f"sheet {sheet_name!r} not found; sheets: {wb.sheetnames}")
            ws = wb[sheet_name]
            header_row, headers = _find_headers(ws)
            if header_row is None:
                raise RegisterEditError(f"sheet {sheet_name!r} has no header row to map columns to")
            norm = {text.strip().casefold(): col for col, text in headers.items()}
            new_row = ws.max_row + 1
            written: dict = {}
            for header, val in values.items():
                col = norm.get(str(header).strip().casefold())
                if col is None:
                    all_unmapped.append(f"{sheet_name}:{header}")
                    continue
                ws.cell(row=new_row, column=col, value=val)
                written[str(header)] = val
            detail.append(f"{sheet_name} row {new_row}: {written}")
            if i == 0:
                first_sheet, first_row_idx, first_written = sheet_name, new_row, written
        out_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(str(out_path))
    finally:
        wb.close()

    warnings = ["openpyxl preserves cell values, styles, number formats and formulas; "
                "charts, images and some drawing objects may not survive the round-trip"]
    warnings.extend(detail)
    if all_unmapped:
        warnings.append(f"no column matched for: {', '.join(all_unmapped)} (not written)")

    return RegisterEditResult(
        source_relpath=source_relpath, output_relpath=output_relpath,
        sheet=first_sheet, new_row=first_row_idx, written=first_written,
        unmapped=all_unmapped, warnings=warnings)


def set_cells(
    workspace,
    source_relpath: str,
    output_relpath: str,
    cells: list[dict],
    *,
    overwrite: bool = False,
    limits: ImportLimits | None = None,
) -> RegisterEditResult:
    """Replace specific existing cells (for rename propagation); write a new file.

    ``cells`` is a list of ``{"sheet", "row", "header", "value", "expect"}``. The
    column is resolved by header text on the sheet's header row. Each edit is
    applied only when the cell's current value matches ``expect`` (when given) — a
    guard so a stale coordinate never overwrites an unrelated value. A non-matching
    or unresolved cell is reported in ``warnings`` and skipped, never guessed.
    """
    limits = limits or ImportLimits()
    src_path: Path = resolve_in_workspace(workspace, source_relpath)
    check_size(src_path, limits)
    if not cells:
        raise RegisterEditError("no cells to set")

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
        wb = openpyxl.load_workbook(str(src_path))
    except Exception as exc:  # noqa: BLE001
        raise RegisterEditError(f"could not read XLSX {source_relpath!r}: {exc}") from exc

    written: dict = {}
    warnings: list[str] = ["openpyxl preserves cell values, styles, number formats and "
                           "formulas; some drawing objects may not survive the round-trip"]
    first_sheet = ""
    first_row = 0
    try:
        for c in cells:
            sheet_name = c["sheet"]
            row = int(c["row"])
            header = str(c["header"])
            value = c["value"]
            expect = c.get("expect")
            if sheet_name not in wb.sheetnames:
                warnings.append(f"sheet {sheet_name!r} not found; skipped")
                continue
            ws = wb[sheet_name]
            _hr, headers = _find_headers(ws)
            norm = {text.strip().casefold(): col for col, text in headers.items()}
            col = norm.get(header.strip().casefold())
            if col is None:
                warnings.append(f"{sheet_name}: no column {header!r}; skipped")
                continue
            cell = ws.cell(row=row, column=col)
            if expect is not None and str(cell.value).strip() != str(expect).strip():
                warnings.append(f"{sheet_name}!{row}/{header}: current value "
                                f"{cell.value!r} != expected {expect!r}; skipped (stale)")
                continue
            cell.value = value
            written[f"{sheet_name}!{row}/{header}"] = value
            if not first_sheet:
                first_sheet, first_row = sheet_name, row
        out_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(str(out_path))
    finally:
        wb.close()

    if not written:
        raise RegisterEditError("no cells were written (all skipped); "
                                f"details: {'; '.join(warnings[1:]) or 'none'}")
    return RegisterEditResult(
        source_relpath=source_relpath, output_relpath=output_relpath,
        sheet=first_sheet, new_row=first_row, written=written,
        unmapped=[], warnings=warnings)


__all__ = ["RegisterEditError", "RegisterEditResult",
           "append_register_row", "append_register_rows", "set_cells"]

"""Propagation integrity audit: exact-tag matching, duplicates, ambiguity, stale
sources, missing registers, conflicting properties, and formula/row preservation."""

from __future__ import annotations

import pytest

from processforge.docintel.dependencies import find_dependents
from processforge.docintel.editing.changeset import (
    ChangeSetError,
    apply_change_set,
    plan_rename_equipment,
)
from processforge.docintel.editing.xlsx_edit import append_register_row
from processforge.docintel.importers import import_document
from processforge.docintel.link import build_linked_model
from processforge.docintel.samples import build_sample_pid, build_sample_registers


def _tag(result, t):
    return next((e for e in result.entities if e.tag.casefold() == t.casefold()), None)


def _linked(workspace, *relpaths):
    return build_linked_model("demo", [import_document(workspace, r) for r in relpaths])[0]


# ------------------------------------------------- exact-tag matching only
def test_reference_that_only_contains_tag_is_not_touched(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    # A motor whose Driven Equipment is "P-101AB" merely *contains* P-101A.
    append_register_row(workspace, "regs.xlsx", "regs.xlsx", "Motors",
                        {"Motor No": "M-900", "Driven Equipment": "P-101AB", "RPM": 1500},
                        overwrite=True)
    model = _linked(workspace, "unit.dxf", "regs.xlsx")
    dep = find_dependents(model, "P-101A")
    # No reference record should point at the "P-101AB" cell.
    assert all(r.current_value != "P-101AB" for r in dep.records)

    cs = plan_rename_equipment(workspace, model, old_tag="P-101A", new_tag="P-201A")
    apply_change_set(workspace, cs)
    xlsx = import_document(workspace, "proposed/regs_rev.xlsx")
    m900 = _tag(xlsx, "M-900")
    assert "P-101AB" in {str(v).strip() for v in m900.attributes.values()}  # untouched


# ------------------------------------------------- duplicate identifiers
def test_duplicate_identifier_blocks_rename(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")
    append_register_row(workspace, "regs.xlsx", "regs.xlsx", "Equipment",
                        {"Tag No": "P-101A", "Description": "Dup", "Type": "Pump"}, overwrite=True)
    build_sample_pid(workspace.root / "unit.dxf")
    model = _linked(workspace, "unit.dxf", "regs.xlsx")
    dep = find_dependents(model, "P-101A")
    assert any("duplicate identifier" in c.reason for c in dep.conflicts)
    with pytest.raises(ChangeSetError):
        plan_rename_equipment(workspace, model, old_tag="P-101A", new_tag="P-201A")


# ------------------------------------------------- missing register (DXF only)
def test_rename_with_drawing_only(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    model = _linked(workspace, "unit.dxf")
    cs = plan_rename_equipment(workspace, model, old_tag="P-101A", new_tag="P-201A")
    assert [o.kind for o in cs.operations] == ["dxf_rename_tag"]
    res = apply_change_set(workspace, cs)
    assert res.applied_ok
    assert _tag(import_document(workspace, "proposed/unit_rev.dxf"), "P-201A") is not None


# ------------------------------------------------- stale source
def test_rename_refuses_stale_source(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    model = _linked(workspace, "unit.dxf", "regs.xlsx")
    cs = plan_rename_equipment(workspace, model, old_tag="P-101A", new_tag="P-201A")
    with (workspace.root / "regs.xlsx").open("ab") as fh:
        fh.write(b"\x00")
    res = apply_change_set(workspace, cs)
    assert res.applied_ok is False and res.stale is True
    assert not (workspace.root / "proposed" / "unit_rev.dxf").exists()  # nothing written


# ------------------------------------------------- formula / unrelated preservation
def test_rename_preserves_formulas_and_unrelated_rows(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")   # Motors M-101A has Rating kW = "=15*1"
    model = _linked(workspace, "unit.dxf", "regs.xlsx")
    cs = plan_rename_equipment(workspace, model, old_tag="P-101A", new_tag="P-201A")
    apply_change_set(workspace, cs)

    import openpyxl
    wb = openpyxl.load_workbook(str(workspace.root / "proposed" / "regs_rev.xlsx"))
    try:
        motors = wb["Motors"]
        # The Driven Equipment reference followed the rename...
        assert any(c.value == "P-201A" for row in motors.iter_rows() for c in row)
        # ...but the formula cell survived the round-trip unchanged.
        assert any(str(c.value) == "=15*1" for row in motors.iter_rows() for c in row)
        # V-201's line-list row is untouched.
        lines = wb["Lines"]
        assert any(c.value == "V-201" for row in lines.iter_rows() for c in row)
    finally:
        wb.close()

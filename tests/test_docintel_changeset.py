"""XLSX register editing + the coordinated standby-pump change-set demonstration."""

from __future__ import annotations

import pytest

from processforge.docintel.consistency import run_consistency_checks
from processforge.docintel.editing import (
    RegisterEditError,
    append_register_row,
    apply_change_set,
    plan_add_standby_pump,
)
from processforge.docintel.editing.changeset import ChangeSetError
from processforge.docintel.importers import import_document
from processforge.docintel.link import build_linked_model
from processforge.docintel.model import EntityType

from processforge.docintel.samples import build_sample_pid, build_sample_registers


def _tag(result, tag):
    return next((e for e in result.entities if e.tag.casefold() == tag.casefold()), None)


def _linked(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    model, _ = build_linked_model("demo", [
        import_document(workspace, "unit.dxf"),
        import_document(workspace, "regs.xlsx"),
    ])
    return model


# --------------------------------------------------------------- xlsx row append
def test_append_register_row_preserves_source(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")
    res = append_register_row(workspace, "regs.xlsx", "proposed/regs_rev.xlsx", "Equipment",
                              {"Tag No": "P-101B", "Description": "Standby Pump",
                               "Type": "Pump", "Service": "Crude feed"})
    assert res.new_row == 4 and res.written["Tag No"] == "P-101B"

    edited = import_document(workspace, "proposed/regs_rev.xlsx")
    assert _tag(edited, "P-101B") is not None
    original = import_document(workspace, "regs.xlsx")
    assert _tag(original, "P-101B") is None


def test_append_unmapped_header_reported(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")
    res = append_register_row(workspace, "regs.xlsx", "proposed/r.xlsx", "Equipment",
                              {"Tag No": "P-9", "Nonexistent Column": "x"})
    assert "Nonexistent Column" in res.unmapped


def test_append_refuse_overwrite_source(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")
    with pytest.raises(RegisterEditError):
        append_register_row(workspace, "regs.xlsx", "regs.xlsx", "Equipment", {"Tag No": "P-9"})


def test_append_missing_sheet(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")
    with pytest.raises(RegisterEditError):
        append_register_row(workspace, "regs.xlsx", "proposed/r.xlsx", "NoSuchSheet",
                            {"Tag No": "P-9"})


# ------------------------------------------------------- standby-pump change set
def test_plan_add_standby_pump_reports_missing_data(workspace):
    model = _linked(workspace)
    cs = plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf")

    kinds = [op.kind for op in cs.operations]
    assert kinds == ["dxf_duplicate_block", "xlsx_append_row"]
    assert set(cs.affected_entities) == {"P-101A", "P-101B"}
    assert len(cs.preconditions) == 2
    # The motor and cable gaps are reported, never invented.
    joined = " ".join(cs.missing_inputs).lower()
    assert "motor" in joined and "cable" in joined
    assert any("standby" in a.lower() for a in cs.assumptions)


def test_standby_pump_apply_end_to_end(workspace):
    model = _linked(workspace)
    cs = plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf")
    res = apply_change_set(workspace, cs)

    assert res.applied_ok is True
    assert res.outputs == ["proposed/unit_rev.dxf", "proposed/regs_rev.xlsx"]
    assert len(res.redlines) == 2

    # Re-open the exported artifacts independently and verify real content.
    edited_dxf = import_document(workspace, "proposed/unit_rev.dxf")
    assert _tag(edited_dxf, "P-101A") is not None
    p101b = _tag(edited_dxf, "P-101B")
    assert p101b is not None and p101b.entity_type == EntityType.PUMP

    edited_xlsx = import_document(workspace, "proposed/regs_rev.xlsx")
    reg_b = _tag(edited_xlsx, "P-101B")
    assert reg_b is not None and reg_b.entity_type == EntityType.PUMP  # Type col inherited

    # Original source documents are untouched.
    assert _tag(import_document(workspace, "unit.dxf"), "P-101B") is None
    assert _tag(import_document(workspace, "regs.xlsx"), "P-101B") is None


def test_standby_pump_apply_refuses_stale(workspace):
    model = _linked(workspace)
    cs = plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf")
    # A document changes after the change set was planned/reviewed.
    with (workspace.root / "regs.xlsx").open("ab") as fh:
        fh.write(b"\x00")
    res = apply_change_set(workspace, cs)

    assert res.applied_ok is False and res.stale is True
    assert not (workspace.root / "proposed" / "unit_rev.dxf").exists()  # nothing written


def test_consistency_after_standby_surfaces_missing_motor(workspace):
    model = _linked(workspace)
    cs = plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf")
    apply_change_set(workspace, cs)

    model2, links2 = build_linked_model("rev", [
        import_document(workspace, "proposed/unit_rev.dxf"),
        import_document(workspace, "proposed/regs_rev.xlsx"),
    ])
    report = run_consistency_checks(model2, links2.unresolved)

    # P-101B is now consistent across drawing and register (no cross-ref finding)...
    eq_findings = [f for f in report.findings if f.check == "equipment_drawing_vs_register"]
    assert all("P-101B" not in f.title for f in eq_findings)
    # ...but it has no motor record, which the engine surfaces.
    motor_findings = [f for f in report.findings if f.check == "rotating_equipment_motor"]
    assert any("P-101B" in f.title for f in motor_findings)


def test_plan_requires_known_duty_pump(workspace):
    model = _linked(workspace)
    with pytest.raises(ChangeSetError):
        plan_add_standby_pump(workspace, model, source_pump_tag="P-999",
                              new_tag="P-998", drawing_relpath="unit.dxf")

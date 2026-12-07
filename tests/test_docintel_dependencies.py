"""Cross-document dependency discovery, rename propagation, and conflict detection."""

from __future__ import annotations

import pytest

from processforge.docintel.consistency import run_consistency_checks
from processforge.docintel.dependencies import ChangeType, find_dependents
from processforge.docintel.editing.changeset import (
    ChangeSetError,
    apply_change_set,
    plan_rename_equipment,
)
from processforge.docintel.importers import import_document
from processforge.docintel.link import build_linked_model
from processforge.docintel.samples import (
    build_sample_equipment_csv,
    build_sample_pid,
    build_sample_registers,
)
from processforge.validation.findings import CheckStatus, Completeness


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


# ----------------------------------------------------------------- dependency engine
def test_find_dependents_direct_and_reference(workspace):
    model = _linked(workspace)
    dep = find_dependents(model, "P-101A", ChangeType.RENAME)

    # Direct: the drawing block and the equipment-register identifier cell.
    direct = [r for r in dep.records if r.dependency == "direct"]
    assert any(r.kind == "dxf" and r.handle for r in direct)
    assert any(r.kind == "xlsx" and r.sheet == "Equipment" for r in direct)
    # Reference: the motor row (Driven Equipment = P-101A) and a line (To = P-101A).
    refs = {r.column_header.casefold() for r in dep.records if r.dependency == "reference"}
    assert "driven equipment" in refs
    assert "to" in refs
    assert len(dep.documents) >= 1


def test_find_dependents_unknown_tag(workspace):
    model = _linked(workspace)
    dep = find_dependents(model, "P-999")
    assert dep.records == [] and any("not a known entity" in n for n in dep.notes)


# ----------------------------------------------------------------- rename propagation
def test_rename_propagates_only_matching_references(workspace):
    model = _linked(workspace)
    cs = plan_rename_equipment(workspace, model, old_tag="P-101A", new_tag="P-201A")
    res = apply_change_set(workspace, cs)
    assert res.applied_ok, res.message

    dxf = import_document(workspace, "proposed/unit_rev.dxf")
    assert _tag(dxf, "P-201A") is not None and _tag(dxf, "P-101A") is None
    assert _tag(dxf, "V-201") is not None            # unrelated equipment untouched

    xlsx = import_document(workspace, "proposed/regs_rev.xlsx")
    assert _tag(xlsx, "P-201A") is not None and _tag(xlsx, "P-101A") is None
    # The motor's Driven Equipment reference followed the rename...
    motor = _tag(xlsx, "M-101A")
    assert motor is not None
    assert "P-201A" in {str(v).strip() for v in motor.attributes.values()}
    # ...and V-201's own rows are unchanged.
    assert _tag(xlsx, "V-201") is not None

    # Originals preserved.
    assert _tag(import_document(workspace, "unit.dxf"), "P-101A") is not None
    assert _tag(import_document(workspace, "regs.xlsx"), "P-101A") is not None


def test_rename_preview_shows_modified_records(workspace):
    from processforge.docintel.preview import preview_change_set

    model = _linked(workspace)
    cs = plan_rename_equipment(workspace, model, old_tag="P-101A", new_tag="P-201A")
    pv = preview_change_set(workspace, cs)

    # Register diff shows the identifier/reference cells changing to the new tag.
    reg = pv.registers[0]
    changed = {(c.sheet, str(c.proposed)) for c in reg.modified_cells}
    assert ("Equipment", "P-201A") in changed
    assert any(sheet == "Motors" and val == "P-201A" for sheet, val in changed)
    # Drawing redline records the tag block as modified (not added/removed).
    assert pv.drawings and pv.drawings[0].modified


def test_rename_refuses_existing_target(workspace):
    model = _linked(workspace)
    with pytest.raises(ChangeSetError):
        plan_rename_equipment(workspace, model, old_tag="P-101A", new_tag="V-201")


def test_rename_unknown_tag_refused(workspace):
    model = _linked(workspace)
    with pytest.raises(ChangeSetError):
        plan_rename_equipment(workspace, model, old_tag="P-999", new_tag="P-201A")


# ----------------------------------------------------------------- conflict detection
def test_conflicting_register_values_reported_not_resolved(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")          # P-101A Service "Crude feed"
    build_sample_equipment_csv(workspace.root / "eq.csv", service="Naphtha feed")
    model, links = build_linked_model("demo", [
        import_document(workspace, "regs.xlsx"),
        import_document(workspace, "eq.csv"),
    ])
    report = run_consistency_checks(model, links.unresolved)

    conflicts = [f for f in report.findings if f.check == "conflicting_attribute_value"]
    assert any("service" in f.title.casefold() and "P-101A" in f.title for f in conflicts)
    rec = next(c for c in report.checks if c.check == "conflicting_attribute_value")
    assert rec.status == CheckStatus.FAILED
    assert report.completeness == Completeness.FAILED       # a conflict is not "validated"


def test_no_conflict_when_registers_agree(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")
    build_sample_equipment_csv(workspace.root / "eq.csv")         # same Service
    model, links = build_linked_model("demo", [
        import_document(workspace, "regs.xlsx"),
        import_document(workspace, "eq.csv"),
    ])
    report = run_consistency_checks(model, links.unresolved)
    rec = next(c for c in report.checks if c.check == "conflicting_attribute_value")
    assert rec.status == CheckStatus.PASSED

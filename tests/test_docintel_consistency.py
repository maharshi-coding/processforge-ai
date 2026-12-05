"""Tests for the deterministic cross-document consistency engine."""

from __future__ import annotations

from processforge.docintel.consistency import run_consistency_checks
from processforge.docintel.importers import import_document
from processforge.docintel.link import build_linked_model
from processforge.docintel.model import (
    DocumentKind,
    EngineeringEntity,
    EngineeringModel,
    EntityType,
    Relationship,
    SourceDocument,
    SourceRef,
)
from processforge.validation.findings import CheckStatus, Completeness, Severity

from processforge.docintel.samples import build_sample_pid, build_sample_registers


# -- small constructors for targeted scenarios ---------------------------------
def _doc(kind: DocumentKind, doc_id: str) -> SourceDocument:
    return SourceDocument(id=doc_id, kind=kind, filename=f"{doc_id}", relpath=f"{doc_id}",
                          sha256="0" * 64, size_bytes=1)


def _drawing_ref(doc_id: str) -> SourceRef:
    return SourceRef(document_id=doc_id, location="handle:1", method="dxf_block_reference")


def _register_ref(doc_id: str, kind: str, row: str = "S!2") -> SourceRef:
    return SourceRef(document_id=doc_id, location=row, method="xlsx_row",
                     detail=f"register={kind}; tag_cell=A2")


def _finding_checks(report) -> set[str]:
    return {f.check for f in report.findings}


# -- clean fixture -------------------------------------------------------------
def test_clean_fixture_equipment_and_lines_pass_instruments_incomplete(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    model, links = build_linked_model("demo", [
        import_document(workspace, "unit.dxf"),
        import_document(workspace, "regs.xlsx"),
    ])
    report = run_consistency_checks(model, links.unresolved)

    # Equipment and lines are present in both drawing and register → no findings.
    assert "equipment_drawing_vs_register" not in _finding_checks(report)
    assert "line_drawing_vs_linelist" not in _finding_checks(report)

    by_check = {c.check: c for c in report.checks}
    assert by_check["equipment_drawing_vs_register"].status == CheckStatus.PASSED
    assert by_check["line_drawing_vs_linelist"].status == CheckStatus.PASSED
    # No instrument index in the fixture → the instrument check cannot run.
    assert by_check["instrument_drawing_vs_index"].status == CheckStatus.SKIPPED
    # A required cross-check could not run → INCOMPLETE, never VALIDATED.
    assert report.completeness == Completeness.INCOMPLETE
    # Motor drives the pump → rotating-equipment check passes.
    assert by_check["rotating_equipment_motor"].status == CheckStatus.PASSED
    # No cable list → cable check skipped, not failed.
    assert by_check["motor_cable"].status == CheckStatus.SKIPPED


# -- equipment drawn-vs-registered --------------------------------------------
def test_equipment_missing_from_register_and_drawing():
    model = EngineeringModel(name="x")
    model.add_document(_doc(DocumentKind.DXF, "D"))
    model.add_document(_doc(DocumentKind.XLSX, "R"))
    # consistent
    model.add_entity(EngineeringEntity(entity_type=EntityType.PUMP, tag="P-1",
                                       sources=[_drawing_ref("D"), _register_ref("R", "equipment_list")]))
    # drawn only
    model.add_entity(EngineeringEntity(entity_type=EntityType.PUMP, tag="P-2",
                                       sources=[_drawing_ref("D")]))
    # registered only
    model.add_entity(EngineeringEntity(entity_type=EntityType.VESSEL, tag="V-9",
                                       sources=[_register_ref("R", "equipment_list")]))
    report = run_consistency_checks(model)

    titles = " | ".join(f.title for f in report.findings)
    assert "P-2 appears in a drawing but not the equipment list" in titles
    assert "V-9 is in the equipment list but not drawn" in titles
    by_check = {c.check: c for c in report.checks}
    assert by_check["equipment_drawing_vs_register"].status == CheckStatus.FAILED
    assert report.completeness == Completeness.FAILED


def test_equipment_check_skipped_without_register():
    model = EngineeringModel(name="x")
    model.add_document(_doc(DocumentKind.DXF, "D"))
    model.add_entity(EngineeringEntity(entity_type=EntityType.PUMP, tag="P-1",
                                       sources=[_drawing_ref("D")]))
    report = run_consistency_checks(model)
    rec = next(c for c in report.checks if c.check == "equipment_drawing_vs_register")
    assert rec.status == CheckStatus.SKIPPED
    assert any("equipment list" in m for m in rec.missing_inputs)


# -- duplicates ----------------------------------------------------------------
def test_duplicate_identifier_in_one_register():
    model = EngineeringModel(name="x")
    model.add_document(_doc(DocumentKind.XLSX, "R"))
    model.add_entity(EngineeringEntity(
        entity_type=EntityType.PUMP, tag="P-1",
        sources=[_register_ref("R", "equipment_list", "Equipment!2"),
                 _register_ref("R", "equipment_list", "Equipment!5")]))
    report = run_consistency_checks(model)
    assert "duplicate_identifier" in _finding_checks(report)
    assert any(f.severity == Severity.ERROR for f in report.findings)


# -- dangling references -------------------------------------------------------
def test_dangling_reference_is_error():
    model = EngineeringModel(name="x")
    report = run_consistency_checks(model, unresolved=[
        {"entity": "M-1", "value": "P-999", "column": "driven equipment",
         "rel_type": "drives", "reason": "references 'P-999', not a known entity"}])
    assert "reference_to_unknown_entity" in _finding_checks(report)
    assert report.completeness == Completeness.FAILED


# -- rotating equipment / motor ------------------------------------------------
def test_pump_missing_motor_flagged_when_motors_tracked():
    model = EngineeringModel(name="x")
    model.add_entity(EngineeringEntity(entity_type=EntityType.PUMP, tag="P-1"))
    model.add_entity(EngineeringEntity(entity_type=EntityType.MOTOR, tag="M-2"))  # unrelated motor
    report = run_consistency_checks(model)
    assert "rotating_equipment_motor" in _finding_checks(report)


def test_pump_with_motor_passes():
    model = EngineeringModel(name="x")
    pump = EngineeringEntity(entity_type=EntityType.PUMP, tag="P-1")
    motor = EngineeringEntity(entity_type=EntityType.MOTOR, tag="M-1")
    model.add_entity(pump)
    model.add_entity(motor)
    model.add_relationship(Relationship(rel_type="drives", source_entity=motor.id,
                                        target_entity=pump.id, verified=True))
    report = run_consistency_checks(model)
    rec = next(c for c in report.checks if c.check == "rotating_equipment_motor")
    assert rec.status == CheckStatus.PASSED


def test_motor_check_skipped_when_no_motors_tracked():
    model = EngineeringModel(name="x")
    model.add_entity(EngineeringEntity(entity_type=EntityType.PUMP, tag="P-1"))
    report = run_consistency_checks(model)
    rec = next(c for c in report.checks if c.check == "rotating_equipment_motor")
    assert rec.status == CheckStatus.SKIPPED


# -- motor / cable -------------------------------------------------------------
def test_motor_missing_cable_when_cable_list_present():
    model = EngineeringModel(name="x")
    model.add_document(_doc(DocumentKind.XLSX, "C"))
    model.add_entity(EngineeringEntity(entity_type=EntityType.MOTOR, tag="M-1"))
    # a cable that does NOT reference M-1
    model.add_entity(EngineeringEntity(
        entity_type=EntityType.CABLE, tag="C-1",
        attributes={"by_document": {"C": {"Feeder": "M-2"}}},
        sources=[_register_ref("C", "cable_list")]))
    report = run_consistency_checks(model)
    assert "motor_cable" in _finding_checks(report)


def test_motor_with_cable_passes():
    model = EngineeringModel(name="x")
    model.add_document(_doc(DocumentKind.XLSX, "C"))
    model.add_entity(EngineeringEntity(entity_type=EntityType.MOTOR, tag="M-1"))
    model.add_entity(EngineeringEntity(
        entity_type=EntityType.CABLE, tag="C-1",
        attributes={"by_document": {"C": {"Feeder": "M-1"}}},
        sources=[_register_ref("C", "cable_list")]))
    report = run_consistency_checks(model)
    rec = next(c for c in report.checks if c.check == "motor_cable")
    assert rec.status == CheckStatus.PASSED


def test_report_json_roundtrip_has_completeness():
    model = EngineeringModel(name="x")
    report = run_consistency_checks(model)
    raw = report.model_dump()
    assert "completeness" in raw  # computed field is serialized for the UI

"""Import regression tests for the document-intelligence layer.

Round-trips synthetic DXF and XLSX fixtures through the real importers and asserts
the structured result: entity types, verbatim tags, source provenance (DXF handles
and spreadsheet cells), honest ambiguity flags, formula handling, and the
workspace/limit safety boundaries.
"""

from __future__ import annotations

import pytest

from processforge.docintel import DocumentKind, EngineeringModel, EntityType, SourceDocument
from processforge.docintel.importers import (
    DocumentImportError,
    ImportLimits,
    import_document,
    import_dxf,
    import_xlsx,
    supported_extensions,
)
from processforge.docintel.tags import classify_tag

from processforge.docintel.samples import build_sample_pid, build_sample_registers


def _by_tag(result, tag):
    return next((e for e in result.entities if e.tag.casefold() == tag.casefold()), None)


# --------------------------------------------------------------------------- DXF
def test_dxf_import_core_entities(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    result = import_document(workspace, "unit.dxf")

    assert result.document.kind == DocumentKind.DXF
    assert result.document.size_bytes > 0
    assert len(result.document.sha256) == 64

    pump = _by_tag(result, "P-101A")
    assert pump is not None and pump.entity_type == EntityType.PUMP
    assert pump.ambiguous is False
    assert pump.sources[0].method == "dxf_block_reference"
    assert pump.sources[0].location.startswith("handle:")

    # Block name "VESSEL" must win over the ambiguous bare "V-" prefix.
    vessel = _by_tag(result, "V-201")
    assert vessel is not None and vessel.entity_type == EntityType.VESSEL
    assert vessel.ambiguous is False

    instr = _by_tag(result, "FT-100")
    assert instr is not None and instr.entity_type == EntityType.INSTRUMENT

    line = _by_tag(result, '6"-CS-1001')
    assert line is not None and line.entity_type == EntityType.PIPELINE
    assert line.sources[0].method == "dxf_text"


def test_dxf_revision_and_titleblock_not_invented(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    result = import_document(workspace, "unit.dxf")

    # Revision read from the title block attribute.
    assert result.document.revision == "A"
    # The title block itself is not turned into an equipment entity.
    tags = {e.tag for e in result.entities}
    assert all(not t.upper().startswith("TITLE") for t in tags)
    # Raw geometry is counted, not interpreted.
    counts = result.document.metadata["entity_type_counts"]
    assert counts.get("LINE", 0) >= 1
    assert counts.get("INSERT", 0) >= 4
    assert any("geometry" in u for u in result.document.unsupported)


def test_dxf_tags_are_verbatim(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    result = import_dxf(workspace, "unit.dxf")
    # Tags are read exactly as drawn (no normalisation beyond strip/upper for lines).
    assert _by_tag(result, "P-101A").tag == "P-101A"
    assert _by_tag(result, "FT-100").tag == "FT-100"


# -------------------------------------------------------------------------- XLSX
def test_xlsx_registers(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")
    result = import_document(workspace, "regs.xlsx")

    assert result.document.kind == DocumentKind.XLSX

    pump = _by_tag(result, "P-101A")
    assert pump is not None and pump.entity_type == EntityType.PUMP  # refined by Type column
    assert pump.sources[0].method == "xlsx_row"
    assert pump.sources[0].location.startswith("Equipment!")

    vessel = _by_tag(result, "V-201")
    assert vessel is not None and vessel.entity_type == EntityType.VESSEL

    motor = _by_tag(result, "M-101A")
    assert motor is not None and motor.entity_type == EntityType.MOTOR

    line = _by_tag(result, '6"-CS-1001')
    assert line is not None and line.entity_type == EntityType.PIPELINE

    regs = result.document.metadata["registers"]
    assert regs["Equipment"]["kind"] == "equipment_list"
    assert regs["Motors"]["kind"] == "motor_list"
    assert regs["Lines"]["kind"] == "line_list"


def test_xlsx_formula_not_treated_as_value(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")
    result = import_xlsx(workspace, "regs.xlsx")
    # The Rating kW cell is a formula; it must be preserved as an expression and
    # surfaced as a warning rather than silently shown as a computed number.
    motor = _by_tag(result, "M-101A")
    assert motor.attributes["Rating kW"] == "=15*1"
    assert any("formula" in w.lower() for w in result.warnings)


# ----------------------------------------------------------------- dispatch/safety
def test_dispatch_rejects_unsupported_extension(workspace):
    (workspace.root / "notes.txt").write_text("hello", encoding="utf-8")
    with pytest.raises(DocumentImportError):
        import_document(workspace, "notes.txt")
    assert ".dxf" in supported_extensions() and ".xlsx" in supported_extensions()


def test_import_rejects_path_traversal(workspace):
    with pytest.raises(DocumentImportError):
        import_document(workspace, "../escape.dxf")
    with pytest.raises(DocumentImportError):
        import_document(workspace, "C:/Windows/system32/x.dxf")


def test_import_missing_file(workspace):
    with pytest.raises(DocumentImportError):
        import_document(workspace, "nope.dxf")


def test_import_size_limit(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")
    with pytest.raises(DocumentImportError):
        import_xlsx(workspace, "regs.xlsx", limits=ImportLimits(max_bytes=10))


# -------------------------------------------------------------------- tag classifier
@pytest.mark.parametrize(
    "tag,expected,confident",
    [
        ("FT-100", EntityType.INSTRUMENT, True),
        ("PIT-101", EntityType.INSTRUMENT, True),
        ('6"-CS-1001', EntityType.PIPELINE, True),
        ("P-101", EntityType.PUMP, True),
        ("TK-200", EntityType.TANK, True),
        ("V-201", EntityType.EQUIPMENT, False),   # ambiguous prefix, not confident
        ("", EntityType.UNKNOWN, False),
        ("random text", EntityType.UNKNOWN, False),
    ],
)
def test_classify_tag(tag, expected, confident):
    guess = classify_tag(tag)
    assert guess.entity_type == expected
    assert guess.is_confident == confident


# --------------------------------------------------------------- engineering model
def test_engineering_model_lookups(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    result = import_dxf(workspace, "unit.dxf")

    model = EngineeringModel(name="demo")
    model.add_document(result.document)
    for e in result.entities:
        model.add_entity(e)

    assert len(model.entities_by_type(EntityType.PUMP)) == 1
    assert model.entities_by_tag("p-101a")  # case-insensitive
    assert isinstance(model.documents[0], SourceDocument)

    with pytest.raises(ValueError):
        model.add_document(result.document)  # duplicate id


def test_engineering_model_json_roundtrip(workspace):
    build_sample_registers(workspace.root / "regs.xlsx")
    result = import_xlsx(workspace, "regs.xlsx")
    model = EngineeringModel(name="rt")
    model.add_document(result.document)
    for e in result.entities:
        model.add_entity(e)

    raw = model.model_dump_json()
    back = EngineeringModel.model_validate_json(raw)
    assert back.model_dump() == model.model_dump()

"""Tests for cross-document linking and the deterministic query layer."""

from __future__ import annotations

from processforge.docintel import EngineeringModel, EntityType
from processforge.docintel.importers import import_document
from processforge.docintel.link import (
    build_linked_model,
    build_model,
    canonicalize,
    infer_relationships,
)
from processforge.docintel.model import EngineeringEntity, SourceRef
from processforge.docintel.query import ModelQuery

from processforge.docintel.samples import build_sample_pid, build_sample_registers


def _linked(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    results = [import_document(workspace, "unit.dxf"),
               import_document(workspace, "regs.xlsx")]
    return build_linked_model("demo", results)


# ------------------------------------------------------------- canonicalization
def test_canonical_entity_merges_sources_across_documents(workspace):
    model, _ = _linked(workspace)
    q = ModelQuery(model)

    # P-101A is one object seen in both the drawing and the equipment register.
    pumps = q.by_tag("P-101A")
    assert len(pumps) == 1
    pump = pumps[0]
    assert pump.entity_type == EntityType.PUMP
    docs = q.documents_referencing("P-101A")
    kinds = {d.kind.value for d in docs}
    assert kinds == {"dxf", "xlsx"}  # referenced in both
    assert len(pump.sources) >= 2


def test_find_equipment_and_instruments(workspace):
    model, _ = _linked(workspace)
    q = ModelQuery(model)
    eq_tags = {e.tag for e in q.equipment()}
    assert {"P-101A", "V-201"} <= eq_tags
    assert any(i.tag == "FT-100" for i in q.instruments())
    assert any(ln.tag == '6"-CS-1001' for ln in q.lines())


# ------------------------------------------------------------------ relationships
def test_motor_drives_equipment(workspace):
    model, links = _linked(workspace)
    q = ModelQuery(model)
    driven = q.drives("M-101A")
    assert [e.tag for e in driven] == ["P-101A"]
    assert [m.tag for m in q.driven_by("P-101A")] == ["M-101A"]
    assert any(r.rel_type == "drives" and r.verified for r in links.relationships)


def test_line_connections(workspace):
    model, _ = _linked(workspace)
    q = ModelQuery(model)
    connected = {e.tag for e in q.connected_to('6"-CS-1001')}
    assert {"V-201", "P-101A"} <= connected


def test_source_locations_are_clickable(workspace):
    model, _ = _linked(workspace)
    q = ModelQuery(model)
    refs = q.source_locations("P-101A")
    methods = {r["method"] for r in refs}
    assert "dxf_block_reference" in methods
    assert "xlsx_row" in methods
    assert any(r["location"].startswith("handle:") for r in refs)


# ----------------------------------------------------------- dangling references
def test_dangling_reference_not_turned_into_fake_link():
    model = EngineeringModel(name="x")
    motor = EngineeringEntity(entity_type=EntityType.MOTOR, tag="M-9",
                              attributes={"by_document": {"d1": {"Driven Equipment": "P-999"}}},
                              sources=[SourceRef(document_id="d1", location="Motors!2")])
    model.add_entity(motor)
    links = infer_relationships(model)
    assert links.relationships == []
    assert len(links.unresolved) == 1
    assert links.unresolved[0]["value"] == "P-999"


def test_type_conflict_flags_ambiguous():
    raw = EngineeringModel(name="x")
    raw.add_entity(EngineeringEntity(entity_type=EntityType.PUMP, tag="X-1",
                                     sources=[SourceRef(document_id="a")]))
    raw.add_entity(EngineeringEntity(entity_type=EntityType.VESSEL, tag="X-1",
                                     sources=[SourceRef(document_id="b")]))
    model = canonicalize(raw)
    canon = [e for e in model.entities if e.tag == "X-1"]
    assert len(canon) == 1
    assert canon[0].ambiguous is True
    assert "conflicting types" in canon[0].notes


def test_tagless_entities_are_not_merged():
    raw = EngineeringModel(name="x")
    raw.add_entity(EngineeringEntity(entity_type=EntityType.UNKNOWN, tag="", ambiguous=True,
                                     sources=[SourceRef(document_id="a", location="handle:1")]))
    raw.add_entity(EngineeringEntity(entity_type=EntityType.UNKNOWN, tag="", ambiguous=True,
                                     sources=[SourceRef(document_id="a", location="handle:2")]))
    model = canonicalize(raw)
    assert len([e for e in model.entities if not e.tag]) == 2  # kept separate


def test_build_model_preserves_all_observations(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    results = [import_document(workspace, "unit.dxf"),
               import_document(workspace, "regs.xlsx")]
    raw = build_model("demo", results)
    # Raw model holds every per-document observation (P-101A appears twice).
    p_obs = [e for e in raw.entities if e.tag == "P-101A"]
    assert len(p_obs) == 2

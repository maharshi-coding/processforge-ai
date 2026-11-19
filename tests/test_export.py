from __future__ import annotations

from xml.dom.minidom import parseString

import pytest

from processforge.demo import build_demo_project
from processforge.domain.models import new_project
from processforge.export import (
    ProjectImportError,
    build_report,
    equipment_csv,
    export_project_json,
    flowsheet_svg,
    import_project_json,
    streams_csv,
    summary_pdf_bytes,
)
from processforge.export.report import UNSUPPORTED_CALCULATIONS


@pytest.fixture
def demo():
    return build_demo_project()


# -- CSV ---------------------------------------------------------------------
def test_streams_csv_has_units_and_rows(demo):
    text = streams_csv(demo)
    lines = text.strip().splitlines()
    header = lines[0].split(",")
    assert "mass_flow_value" in header and "mass_flow_unit" in header
    assert len(lines) == 1 + len(demo.streams)
    assert "kg/s" in text  # units preserved


def test_equipment_csv_lists_each_item(demo):
    text = equipment_csv(demo)
    lines = text.strip().splitlines()
    assert lines[0].startswith("id,name,kind")
    assert len(lines) == 1 + len(demo.equipment)
    assert "mixer" in text


# -- SVG ---------------------------------------------------------------------
def test_flowsheet_svg_is_well_formed_and_labelled(demo):
    svg = flowsheet_svg(demo)
    parseString(svg)  # raises on malformed XML
    assert svg.startswith("<svg")
    assert ".equipment{" in svg and ".feed{" in svg  # styles present + class names match
    assert "draft for review" in svg
    assert "Blend mixer" in svg


def test_flowsheet_svg_empty_project():
    svg = flowsheet_svg(new_project("empty"))
    parseString(svg)
    assert "No equipment" in svg


# -- PDF ---------------------------------------------------------------------
def test_summary_pdf_is_a_pdf(demo):
    pdf = summary_pdf_bytes(demo)
    assert pdf[:5] == b"%PDF-"
    assert len(pdf) > 1000


# -- report bundle -----------------------------------------------------------
def test_build_report_contains_validation_and_balances(demo):
    bundle = build_report(demo)
    assert bundle.validation.project_id == demo.id
    assert any(nb.mass is not None for nb in bundle.balances)
    # the demo mixer closes both balances
    mixer = next(nb for nb in bundle.balances if nb.node == "M1")
    assert mixer.mass.balanced
    assert mixer.energy is not None and mixer.energy.balanced
    assert bundle.unsupported == UNSUPPORTED_CALCULATIONS
    assert bundle.assumptions()  # at least the energy-balance assumptions


def test_build_report_records_skip_reason():
    # A node with no streams cannot be balanced; the reason must be captured, not hidden.
    from processforge.agent.tools import EngineeringTools
    from processforge.ai.provider import ToolCall

    p = new_project("lonely")
    EngineeringTools(p).execute(ToolCall("add_equipment", {"id": "T1", "kind": "tank"}))
    bundle = build_report(p)
    nb = next(nb for nb in bundle.balances if nb.node == "T1")
    assert nb.mass is None and nb.mass_skipped


# -- JSON import/export ------------------------------------------------------
def test_json_roundtrip_new_id(demo):
    text = export_project_json(demo)
    restored = import_project_json(text, assign_new_id=True)
    assert restored.id != demo.id
    assert len(restored.equipment) == len(demo.equipment)
    assert len(restored.streams) == len(demo.streams)


def test_json_roundtrip_preserves_id_by_default(demo):
    restored = import_project_json(export_project_json(demo))
    assert restored.id == demo.id


@pytest.mark.parametrize("bad,needle", [
    ("{not json", "not valid JSON"),
    ('{"x":1}', "missing required field 'name'"),
    ('{"name":"x","streams":[{"id":"s","mass_flow":{"value":1,"unit":"meter"}}]}', "failed validation"),
    ('{"name":"x","schema_version":999}', "newer than supported"),
])
def test_import_rejects_bad_payloads(bad, needle):
    with pytest.raises(ProjectImportError) as exc:
        import_project_json(bad)
    assert needle in str(exc.value)

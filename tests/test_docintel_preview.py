"""Tests for the DXF visual redline and XLSX cell-diff previews."""

from __future__ import annotations

from processforge.docintel.editing.changeset import plan_add_standby_pump
from processforge.docintel.importers import import_document
from processforge.docintel.link import build_linked_model
from processforge.docintel.preview import (
    preview_change_set,
    preview_drawing_change,
    preview_register_change,
    render_dxf_svg,
)
from processforge.docintel.samples import build_sample_pid, build_sample_registers


def _cs(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    model, _ = build_linked_model("demo", [
        import_document(workspace, "unit.dxf"),
        import_document(workspace, "regs.xlsx"),
    ])
    return plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                                 new_tag="P-101B", drawing_relpath="unit.dxf")


def _tag(result, tag):
    return next((e for e in result.entities if e.tag.casefold() == tag.casefold()), None)


def test_render_dxf_svg(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    svg = render_dxf_svg(workspace, "unit.dxf")
    assert "<svg" in svg[:300] and len(svg) > 500


def test_drawing_preview_three_views(workspace):
    cs = _cs(workspace)
    previews = preview_drawing_change(workspace, cs)
    assert len(previews) == 1
    p = previews[0]
    for svg in (p.original_svg, p.proposed_svg, p.changes_svg):
        assert "<svg" in svg[:300]
    # Proposed drawing has the added standby pump; original does not.
    assert len(p.added) == 1
    add = p.added[0]
    assert add.new_tag == "P-101B" and add.block == "CENTRIFUGAL_PUMP"
    assert add.new_handle and add.new_position == (10.0, 20.0)
    # Adding an entity makes the proposed SVG at least as large as the original.
    assert len(p.proposed_svg) >= len(p.original_svg)


def test_register_preview_added_row(workspace):
    cs = _cs(workspace)
    previews = preview_register_change(workspace, cs)
    assert len(previews) == 1
    r = previews[0]
    assert "Equipment" in r.sheets
    assert len(r.added_rows) == 1
    row = r.added_rows[0]
    assert row.sheet == "Equipment"
    assert any(str(v) == "P-101B" for v in row.cells.values())
    # Append-only: nothing modified or deleted.
    assert r.modified_cells == [] and r.deleted_cells == []


def test_combined_preview_and_source_preserved(workspace):
    cs = _cs(workspace)
    pv = preview_change_set(workspace, cs)
    assert pv.affected_entities == ["P-101A", "P-101B"]
    assert pv.outputs == ["proposed/unit_rev.dxf", "proposed/regs_rev.xlsx"]
    joined = " ".join(pv.missing_inputs).lower()
    assert "motor" in joined and "cable" in joined
    assert len(pv.drawings) == 1 and len(pv.registers) == 1

    # Previewing must not touch the source documents.
    assert _tag(import_document(workspace, "unit.dxf"), "P-101B") is None
    assert _tag(import_document(workspace, "regs.xlsx"), "P-101B") is None
    assert not (workspace.root / "proposed").exists()  # preview wrote nothing into the workspace

"""Tests for structured DXF editing (non-destructive duplicate-block)."""

from __future__ import annotations

import pytest

from processforge.docintel.editing import DrawingEditError, duplicate_block_reference
from processforge.docintel.importers import import_document
from processforge.docintel.model import EntityType

from processforge.docintel.samples import build_sample_pid


def _tag(result, tag):
    return next((e for e in result.entities if e.tag.casefold() == tag.casefold()), None)


def test_duplicate_pump_creates_standby_and_preserves_source(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    res = duplicate_block_reference(
        workspace, "unit.dxf", "proposed/unit_rev.dxf",
        source_tag="P-101A", new_tag="P-101B", offset=(0.0, 10.0))

    assert res.operations[0].new_tag == "P-101B"
    assert res.operations[0].block == "CENTRIFUGAL_PUMP"
    assert res.operations[0].new_position == (10.0, 20.0)  # source (10,10) + offset
    assert res.added_handles and res.operations[0].new_handle in res.added_handles

    # The edited drawing has both the duty and the standby pump.
    edited = import_document(workspace, "proposed/unit_rev.dxf")
    p101a, p101b = _tag(edited, "P-101A"), _tag(edited, "P-101B")
    assert p101a is not None and p101b is not None
    assert p101b.entity_type == EntityType.PUMP
    assert p101b.attributes["block"] == "CENTRIFUGAL_PUMP"
    assert p101b.attributes["x"] == 10.0 and p101b.attributes["y"] == 20.0

    # The original source drawing is untouched (no P-101B).
    original = import_document(workspace, "unit.dxf")
    assert _tag(original, "P-101A") is not None
    assert _tag(original, "P-101B") is None


def test_duplicate_by_handle(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    imported = import_document(workspace, "unit.dxf")
    pump = _tag(imported, "P-101A")
    handle = pump.sources[0].location.split(":", 1)[1]

    res = duplicate_block_reference(
        workspace, "unit.dxf", "proposed/byhandle.dxf",
        source_handle=handle, new_tag="P-101C")
    assert res.operations[0].new_tag == "P-101C"
    edited = import_document(workspace, "proposed/byhandle.dxf")
    assert _tag(edited, "P-101C") is not None


def test_refuse_overwrite_source(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    with pytest.raises(DrawingEditError):
        duplicate_block_reference(workspace, "unit.dxf", "unit.dxf",
                                  source_tag="P-101A", new_tag="P-101B")


def test_refuse_existing_output(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    (workspace.root / "out.dxf").write_text("x", encoding="utf-8")
    with pytest.raises(DrawingEditError):
        duplicate_block_reference(workspace, "unit.dxf", "out.dxf",
                                  source_tag="P-101A", new_tag="P-101B")


def test_refuse_duplicate_existing_tag(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    with pytest.raises(DrawingEditError):
        duplicate_block_reference(workspace, "unit.dxf", "proposed/x.dxf",
                                  source_tag="P-101A", new_tag="P-101A")


def test_source_tag_not_found(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    with pytest.raises(DrawingEditError):
        duplicate_block_reference(workspace, "unit.dxf", "proposed/x.dxf",
                                  source_tag="P-999", new_tag="P-998")

"""Tests for advanced DXF edits (modify / move / remove) and redline classification."""

from __future__ import annotations

import pytest

from processforge.docintel.editing import (
    DrawingEditError,
    delete_entity,
    move_entity,
    set_block_attribute,
)
from processforge.docintel.editing.changeset import ChangeOperation, ChangeSet
from processforge.docintel.importers import import_document
from processforge.docintel.preview import preview_drawing_change
from processforge.docintel.samples import build_sample_connected_pid


def _tag(result, tag):
    return next((e for e in result.entities if e.tag.casefold() == tag.casefold()), None)


def _handle(workspace, relpath, tag):
    e = _tag(import_document(workspace, relpath), tag)
    return e.sources[0].location.split(":", 1)[1]


# ---------------------------------------------------------------- edit operations
def test_modify_attribute_renames_tag(workspace):
    build_sample_connected_pid(workspace.root / "c.dxf")
    set_block_attribute(workspace, "c.dxf", "proposed/m.dxf",
                        attribute="TAG", value="FT-101", source_tag="FT-100")
    edited = import_document(workspace, "proposed/m.dxf")
    assert _tag(edited, "FT-101") is not None
    assert _tag(edited, "FT-100") is None
    assert _tag(import_document(workspace, "c.dxf"), "FT-100") is not None  # original intact


def test_move_entity(workspace):
    build_sample_connected_pid(workspace.root / "c.dxf")
    h = _handle(workspace, "c.dxf", "P-101A")
    move_entity(workspace, "c.dxf", "proposed/mv.dxf", handle=h, dx=0, dy=5)
    moved = _tag(import_document(workspace, "proposed/mv.dxf"), "P-101A")
    assert moved.attributes["x"] == 10.0 and moved.attributes["y"] == 15.0


def test_delete_entity(workspace):
    build_sample_connected_pid(workspace.root / "c.dxf")
    h = _handle(workspace, "c.dxf", "FT-100")
    delete_entity(workspace, "c.dxf", "proposed/del.dxf", handle=h)
    assert _tag(import_document(workspace, "proposed/del.dxf"), "FT-100") is None
    assert _tag(import_document(workspace, "c.dxf"), "FT-100") is not None  # original intact


def test_edit_refusals(workspace):
    build_sample_connected_pid(workspace.root / "c.dxf")
    with pytest.raises(DrawingEditError):   # overwrite source
        move_entity(workspace, "c.dxf", "c.dxf", handle="1", dx=1, dy=1)
    with pytest.raises(DrawingEditError):   # unknown handle
        delete_entity(workspace, "c.dxf", "proposed/x.dxf", handle="DEADBEEF")
    with pytest.raises(DrawingEditError):   # unknown attribute
        set_block_attribute(workspace, "c.dxf", "proposed/y.dxf",
                            attribute="NONEXISTENT", value="z", source_tag="P-101A")


# ------------------------------------------------------------- redline classification
def _preview_for(workspace, kind, params):
    cs = ChangeSet(operations=[ChangeOperation(
        kind=kind, source_relpath="c.dxf", output_relpath="proposed/p.dxf", params=params)])
    return preview_drawing_change(workspace, cs)[0]


def test_redline_classifies_added(workspace):
    build_sample_connected_pid(workspace.root / "c.dxf")
    p = _preview_for(workspace, "dxf_duplicate_block",
                     {"source_tag": "P-101A", "new_tag": "P-101B", "offset": [0, 10]})
    assert any(c.new_tag == "P-101B" for c in p.added)
    assert p.removed == [] and p.modified == []


def test_redline_classifies_modified(workspace):
    build_sample_connected_pid(workspace.root / "c.dxf")
    p = _preview_for(workspace, "dxf_set_attribute",
                     {"tag": "FT-100", "attribute": "TAG", "value": "FT-101"})
    assert p.modified and p.added == [] and p.removed == []


def test_redline_classifies_removed(workspace):
    build_sample_connected_pid(workspace.root / "c.dxf")
    h = _handle(workspace, "c.dxf", "FT-100")
    p = _preview_for(workspace, "dxf_delete", {"handle": h})
    assert p.removed and p.added == []
    assert any("<svg" in s[:300] for s in (p.original_svg, p.proposed_svg, p.changes_svg))

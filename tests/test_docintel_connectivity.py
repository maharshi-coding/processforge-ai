"""Deterministic connectivity-recovery tests: connected / disconnected / branch /
ambiguous drawing configurations."""

from __future__ import annotations

from processforge.docintel.connectivity import recover_connectivity
from processforge.docintel.samples import build_sample_connected_pid


def _make_dxf(path, pumps, lines):
    """Write a DXF with pump block references and plain LINE segments."""
    import ezdxf

    doc = ezdxf.new("R2010")
    blk = doc.blocks.new("CENTRIFUGAL_PUMP")
    blk.add_circle((0, 0), radius=1.0)
    blk.add_attdef(tag="TAG", insert=(0, 1.5), dxfattribs={"height": 0.4})
    msp = doc.modelspace()
    for tag, (x, y) in pumps:
        ref = msp.add_blockref("CENTRIFUGAL_PUMP", (x, y))
        ref.add_auto_attribs({"TAG": tag})
    for (x1, y1), (x2, y2) in lines:
        msp.add_line((x1, y1), (x2, y2))
    doc.saveas(str(path))
    return path


def test_connected_pump_has_two_verified_connections(workspace):
    build_sample_connected_pid(workspace.root / "c.dxf")
    m = recover_connectivity(workspace, "c.dxf")

    verified = [c for c in m.connections_for("P-101A") if c.verified]
    assert len(verified) == 2  # suction + discharge, both coincident
    # The discharge line carries a verified line number.
    tagged = [ln for ln in m.lines if ln.tag == '6"-CS-1001']
    assert tagged and tagged[0].tag_verified
    # V-201 is connected by the discharge line.
    assert any(c.verified for c in m.connections_for("V-201"))
    # Every verified connection is exact.
    assert all(c.distance == 0.0 for c in verified)


def test_disconnected_line_is_free(workspace):
    _make_dxf(workspace.root / "d.dxf", pumps=[("P-1", (10, 10))],
              lines=[((50, 50), (60, 60))])
    m = recover_connectivity(workspace, "d.dxf")
    assert m.connections_for("P-1") == []
    assert all(c.status == "free" for c in m.connections)
    assert not m.junctions


def test_branch_is_detected_as_junction(workspace):
    _make_dxf(workspace.root / "b.dxf", pumps=[],
              lines=[((5, 5), (5, 10)), ((5, 5), (10, 5)), ((5, 5), (0, 5))])
    m = recover_connectivity(workspace, "b.dxf")
    assert len(m.junctions) == 1
    j = m.junctions[0]
    assert j.degree == 3 and (j.x, j.y) == (5.0, 5.0)


def test_candidate_connection_is_not_verified(workspace):
    # Line end 0.3 units from the pump insert: within the review band, not exact.
    _make_dxf(workspace.root / "cand.dxf", pumps=[("P-1", (10, 10))],
              lines=[((10.3, 10), (20, 10))])
    m = recover_connectivity(workspace, "cand.dxf")
    cands = [c for c in m.connections if c.status == "candidate"]
    assert cands and cands[0].equipment_tag == "P-1"
    assert cands[0].verified is False
    assert any("candidate" in w for w in m.warnings)


def test_ambiguous_connection_near_two_equipment(workspace):
    _make_dxf(workspace.root / "amb.dxf",
              pumps=[("P-1", (10, 10)), ("P-2", (10.4, 10))],
              lines=[((10.2, 10), (20, 10))])
    m = recover_connectivity(workspace, "amb.dxf")
    amb = [c for c in m.connections if c.status == "ambiguous"]
    assert amb and amb[0].verified is False
    assert any("ambiguous" in w for w in m.warnings)

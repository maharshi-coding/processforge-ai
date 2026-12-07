"""Tests for the standby-pump connection proposal (incomplete, review-gated)."""

from __future__ import annotations

from processforge.docintel.connection_proposal import propose_standby_connections
from processforge.docintel.connectivity import recover_connectivity
from processforge.docintel.samples import build_sample_connected_pid


def _make_dxf(path, pumps, lines):
    import ezdxf

    doc = ezdxf.new("R2010")
    blk = doc.blocks.new("CENTRIFUGAL_PUMP")
    blk.add_circle((0, 0), radius=1.0)
    blk.add_attdef(tag="TAG", insert=(0, 1.5), dxfattribs={"height": 0.4})
    msp = doc.modelspace()
    for tag, (x, y) in pumps:
        msp.add_blockref("CENTRIFUGAL_PUMP", (x, y)).add_auto_attribs({"TAG": tag})
    for (x1, y1), (x2, y2) in lines:
        msp.add_line((x1, y1), (x2, y2))
    doc.saveas(str(path))
    return path


def test_proposes_suction_and_discharge_incomplete(workspace):
    build_sample_connected_pid(workspace.root / "c.dxf")
    conn = recover_connectivity(workspace, "c.dxf")
    prop = propose_standby_connections(conn, duty_tag="P-101A", standby_tag="P-101B")

    assert prop.complete is False  # a tie-in design is never auto-completed
    roles = {c.role for c in prop.proposed_connections}
    assert roles == {"suction", "discharge"}
    assert all(c.status == "proposed_unverified" for c in prop.proposed_connections)
    # The discharge connection references the numbered discharge line to V-201.
    disc = next(c for c in prop.proposed_connections if c.role == "discharge")
    assert disc.line_tag == '6"-CS-1001' and disc.to_equipment == "V-201"
    # Missing engineering information is reported, never invented.
    joined = " ".join(prop.missing_inputs).lower()
    for term in ("tie-in", "isolation valve", "check", "line size", "hydraulic"):
        assert term in joined
    # Roles are flagged as assumptions requiring confirmation.
    assert any("assumed" in a.lower() for a in prop.assumptions)


def test_insufficient_connectivity_blocks_connection_proposal(workspace):
    # Pump with a line that does not reach it → no verified connections.
    _make_dxf(workspace.root / "d.dxf", pumps=[("P-101A", (10, 10))],
              lines=[((50, 50), (60, 60))])
    conn = recover_connectivity(workspace, "d.dxf")
    prop = propose_standby_connections(conn, duty_tag="P-101A", standby_tag="P-101B")

    assert prop.complete is False
    assert prop.proposed_connections == []
    assert "insufficient connectivity" in prop.reason.lower()


def test_missing_duty_pump(workspace):
    _make_dxf(workspace.root / "e.dxf", pumps=[("P-200", (0, 0))], lines=[])
    conn = recover_connectivity(workspace, "e.dxf")
    prop = propose_standby_connections(conn, duty_tag="P-101A", standby_tag="P-101B")
    assert prop.complete is False and "not found" in prop.reason.lower()
    assert prop.proposed_connections == []

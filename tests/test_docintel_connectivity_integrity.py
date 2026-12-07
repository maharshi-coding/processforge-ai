"""Connectivity integrity: geometric coincidence is not an engineering connection,
and approving a document edit never fabricates a verified physical connection."""

from __future__ import annotations

from processforge.docintel.connection_proposal import propose_standby_connections
from processforge.docintel.connectivity import recover_connectivity
from processforge.docintel.editing.changeset import apply_change_set, plan_add_standby_pump
from processforge.docintel.importers import import_document
from processforge.docintel.link import build_linked_model
from processforge.docintel.samples import build_sample_connected_pid, build_sample_registers


def _connected(workspace):
    build_sample_connected_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    model, _ = build_linked_model("demo", [
        import_document(workspace, "unit.dxf"),
        import_document(workspace, "regs.xlsx"),
    ])
    return model


def test_geometric_coincidence_is_not_engineering_confirmed(workspace):
    build_sample_connected_pid(workspace.root / "unit.dxf")
    conn = recover_connectivity(workspace, "unit.dxf")
    verified = conn.verified_connections()
    assert verified, "the connected sample should have geometric coincidences"
    # Geometric, yes; engineering-confirmed, never (not asserted from geometry).
    assert all(c.verified and not c.engineering_confirmed for c in verified)
    assert conn.engineering_confirmed_connections() == []
    assert any("geometric endpoint coincidence" in w for w in conn.warnings)


def test_proposed_connection_stays_unverified_and_incomplete(workspace):
    build_sample_connected_pid(workspace.root / "unit.dxf")
    conn = recover_connectivity(workspace, "unit.dxf")
    prop = propose_standby_connections(conn, duty_tag="P-101A", standby_tag="P-101B")
    assert prop.complete is False
    assert prop.proposed_connections
    assert all(pc.status == "proposed_unverified" for pc in prop.proposed_connections)


def test_approval_does_not_fabricate_a_connection(workspace):
    model = _connected(workspace)
    cs = plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf")
    res = apply_change_set(workspace, cs)
    assert res.applied_ok

    # The standby symbol is placed but no pipe is drawn to it: recovering
    # connectivity on the *approved* output shows P-101B with no connection at all,
    # proving approval did not silently create a verified engineering connection.
    conn = recover_connectivity(workspace, "proposed/unit_rev.dxf")
    assert conn.equipment_by_tag("P-101B") is not None
    assert conn.connections_for("P-101B") == []
    assert conn.engineering_confirmed_connections() == []

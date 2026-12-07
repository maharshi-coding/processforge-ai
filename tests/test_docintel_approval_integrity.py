"""Approval / recompute integrity: atomic rollback on a failed multi-document write,
and the guarantee that an incomplete design is never labelled engineering-verified."""

from __future__ import annotations

from processforge.docintel.editing.changeset import (
    ChangeOperation,
    ChangeSet,
    apply_change_set,
    plan_add_standby_pump,
)
from processforge.docintel.importers import import_document
from processforge.docintel.link import build_linked_model
from processforge.docintel.preview import preview_change_set
from processforge.docintel.samples import build_sample_connected_pid, build_sample_registers


def _linked(workspace):
    build_sample_connected_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    return build_linked_model("demo", [
        import_document(workspace, "unit.dxf"),
        import_document(workspace, "regs.xlsx")])[0]


def test_failed_multidoc_write_rolls_back(workspace):
    """If a later operation fails while staging, nothing is written at all."""
    build_sample_connected_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    cs = ChangeSet(
        title="two-op set with a failing second op",
        operations=[
            ChangeOperation(kind="dxf_duplicate_block", source_relpath="unit.dxf",
                            output_relpath="proposed/unit_rev.dxf",
                            params={"source_tag": "P-101A", "new_tag": "P-101B", "offset": [0, 10]}),
            ChangeOperation(kind="xlsx_append_row", source_relpath="regs.xlsx",
                            output_relpath="proposed/regs_rev.xlsx",
                            params={"sheet": "NoSuchSheet", "values": {"Tag No": "P-101B"}}),
        ],
        preconditions=[])
    res = apply_change_set(workspace, cs)
    assert res.applied_ok is False
    # The first op's output must NOT survive the aborted set.
    assert not (workspace.root / "proposed" / "unit_rev.dxf").exists()
    assert not (workspace.root / "proposed" / "regs_rev.xlsx").exists()
    # Originals intact.
    assert import_document(workspace, "unit.dxf") is not None


def test_incomplete_proposal_never_labeled_verified(workspace):
    model = _linked(workspace)
    cs = plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf")
    assert cs.missing_inputs                                   # still incomplete
    pv = preview_change_set(workspace, cs)
    assert pv.connections and all(c.complete is False for c in pv.connections)
    assert all(pc.status == "proposed_unverified"
               for c in pv.connections for pc in c.proposed_connections)
    # No value written into a new row is ever marked verified/explicit.
    for rec in cs.generated_records:
        for f in rec["fields"]:
            assert f["status"] in {"user_provided", "approved_assumption",
                                   "proposed_copy", "derived", "unknown"}
            assert f["status"] not in {"verified", "explicit"}

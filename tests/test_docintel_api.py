"""HTTP API tests for the document-intelligence endpoints (deterministic).

Covers the doc-project lifecycle, queries, and the server-managed proposal flow:
a proposal is created and stored server-side, previewed, and applied **by id** —
the operations and preconditions never round-trip through the client, so a tampered
payload cannot bypass approval. Apply is gated, atomic, and stale-guarded.
"""

from __future__ import annotations

import base64
from pathlib import Path

from processforge.docintel.samples import build_sample_pid, build_sample_registers


def _b64(path: Path) -> str:
    return base64.b64encode(Path(path).read_bytes()).decode("ascii")


def _project_with_docs(client, tmp_path):
    pid = client.post("/api/doc-projects", json={"name": "Unit 100"}).json()["id"]
    dxf = build_sample_pid(tmp_path / "unit.dxf")
    xlsx = build_sample_registers(tmp_path / "regs.xlsx")
    for fn, src in (("unit.dxf", dxf), ("regs.xlsx", xlsx)):
        r = client.post(f"/api/doc-projects/{pid}/documents",
                        json={"filename": fn, "content_base64": _b64(src)})
        assert r.status_code == 200, r.text
    return pid


def test_create_upload_and_overview(client, tmp_path):
    pid = _project_with_docs(client, tmp_path)
    listing = client.get("/api/doc-projects").json()["doc_projects"]
    assert any(p["id"] == pid for p in listing)
    ov = client.get(f"/api/doc-projects/{pid}").json()
    assert {d["kind"] for d in ov["documents"]} == {"dxf", "xlsx"}
    assert ov["counts"]["equipment"] >= 2
    assert ov["consistency"]["completeness"] in {"validated", "incomplete", "failed"}


def test_entities_and_consistency_endpoints(client, tmp_path):
    pid = _project_with_docs(client, tmp_path)
    ents = client.get(f"/api/doc-projects/{pid}/entities", params={"tag": "P-101A"}).json()
    assert ents["entities"] and ents["entities"][0]["type"] == "pump"
    methods = {s["method"] for s in ents["entities"][0]["sources"]}
    assert "dxf_block_reference" in methods and "xlsx_row" in methods
    cons = client.get(f"/api/doc-projects/{pid}/consistency").json()
    assert "completeness" in cons and "checks" in cons


def test_add_document_rejects_bad_input(client, tmp_path):
    pid = client.post("/api/doc-projects", json={"name": "x"}).json()["id"]
    assert client.post(f"/api/doc-projects/{pid}/documents",
                       json={"filename": "notes.txt", "content_base64": "aGVsbG8="}).status_code == 400
    assert client.post(f"/api/doc-projects/{pid}/documents",
                       json={"filename": "unit.dxf", "content_base64": "not*base64"}).status_code == 400


def test_unknown_doc_project_is_400(client):
    assert client.get("/api/doc-projects/nope").status_code == 400


def test_agent_plan_endpoint_serializes(client, tmp_path):
    pid = _project_with_docs(client, tmp_path)
    r = client.post(f"/api/doc-projects/{pid}/agent/plan",
                    json={"request": "Add a standby pump P-101B next to P-101A."})
    assert r.status_code == 200
    body = r.json()
    assert "change_set" in body and "consistency" in body and "proposal_id" in body


# -- server-managed proposal flow ---------------------------------------------
def test_proposal_create_preview_apply(client, tmp_path, settings):
    pid = _project_with_docs(client, tmp_path)

    prop = client.post(f"/api/doc-projects/{pid}/proposals",
                       json={"source_pump_tag": "P-101A", "new_tag": "P-101B"}).json()
    proposal_id = prop["proposal_id"]
    assert proposal_id
    joined = " ".join(prop["missing_inputs"]).lower()
    assert "motor" in joined and "cable" in joined

    # Preview: real drawing SVGs + register diff for the stored proposal.
    pv = client.get(f"/api/doc-projects/{pid}/proposals/{proposal_id}/preview").json()
    assert len(pv["drawings"]) == 1 and "<svg" in pv["drawings"][0]["proposed_svg"][:300]
    assert pv["drawings"][0]["added"][0]["new_tag"] == "P-101B"
    assert pv["registers"][0]["added_rows"][0]["sheet"] == "Equipment"

    # Gate: no confirm → refused.
    refused = client.post(f"/api/doc-projects/{pid}/proposals/{proposal_id}/apply",
                          json={"confirm": False}).json()
    assert refused["applied_ok"] is False and refused["approved"] is False

    # Confirmed → applied atomically; outputs written under the doc-project dir.
    applied = client.post(f"/api/doc-projects/{pid}/proposals/{proposal_id}/apply",
                          json={"confirm": True}).json()
    assert applied["applied_ok"] is True
    assert applied["outputs"] == ["proposed/unit_rev.dxf", "proposed/regs_rev.xlsx"]
    docdir = settings.workspace_root / "docprojects" / pid
    assert (docdir / "proposed" / "unit_rev.dxf").exists()

    # Proposal is consumed: a replay of the same approval is rejected.
    replay = client.post(f"/api/doc-projects/{pid}/proposals/{proposal_id}/apply",
                         json={"confirm": True})
    assert replay.status_code == 400


def test_apply_rejects_stale_source(client, tmp_path, settings):
    pid = _project_with_docs(client, tmp_path)
    proposal_id = client.post(f"/api/doc-projects/{pid}/proposals",
                              json={"source_pump_tag": "P-101A", "new_tag": "P-101B"}).json()["proposal_id"]

    # A reviewed source document changes after the proposal was created.
    docdir = settings.workspace_root / "docprojects" / pid
    with (docdir / "regs.xlsx").open("ab") as fh:
        fh.write(b"\x00")

    res = client.post(f"/api/doc-projects/{pid}/proposals/{proposal_id}/apply",
                      json={"confirm": True}).json()
    assert res["applied_ok"] is False and res["stale"] is True
    assert not (docdir / "proposed" / "unit_rev.dxf").exists()  # nothing written


# -- guided missing-information workflow --------------------------------------
def test_requirements_endpoint_lists_fields(client, tmp_path):
    pid = _project_with_docs(client, tmp_path)
    proposal_id = client.post(f"/api/doc-projects/{pid}/proposals",
                              json={"source_pump_tag": "P-101A", "new_tag": "P-101B"}).json()["proposal_id"]
    req = client.get(f"/api/doc-projects/{pid}/proposals/{proposal_id}/requirements").json()
    names = {f["name"] for f in req["fields"]}
    assert {"motor_tag", "motor_power", "cable_ref", "pipe_size"} <= names
    assert req["subject"] == "P-101B"


def test_recompute_mints_new_proposal_and_invalidates_old(client, tmp_path, settings):
    pid = _project_with_docs(client, tmp_path)
    old = client.post(f"/api/doc-projects/{pid}/proposals",
                      json={"source_pump_tag": "P-101A", "new_tag": "P-101B"}).json()["proposal_id"]

    rc = client.post(f"/api/doc-projects/{pid}/proposals/{old}/recompute",
                     json={"inputs": {"motor_tag": "M-101B", "motor_power": "15", "motor_speed": "2950"},
                           "units": {"motor_power": "kW"}}).json()
    assert rc["ok"] is True and rc["recomputed"] is True
    new = rc["proposal_id"]
    assert new != old and rc["superseded_proposal_id"] == old
    assert "motor record" not in " ".join(rc["missing_inputs"]).lower()
    assert any(p["name"] == "motor_tag" for p in rc["provided_inputs"])

    # The old proposal is no longer applicable; the new one applies with the motor row.
    assert client.post(f"/api/doc-projects/{pid}/proposals/{old}/apply",
                       json={"confirm": True}).status_code == 400
    applied = client.post(f"/api/doc-projects/{pid}/proposals/{new}/apply",
                          json={"confirm": True}).json()
    assert applied["applied_ok"] is True


def test_recompute_motor_row_provenance_and_inherit(client, tmp_path):
    pid = _project_with_docs(client, tmp_path)
    old = client.post(f"/api/doc-projects/{pid}/proposals",
                      json={"source_pump_tag": "P-101A", "new_tag": "P-101B"}).json()["proposal_id"]
    # Supply only the tag + power; explicitly approve inheriting the duty RPM.
    rc = client.post(f"/api/doc-projects/{pid}/proposals/{old}/recompute",
                     json={"inputs": {"motor_tag": "M-101B", "motor_power": "15"},
                           "units": {"motor_power": "kW"}, "inherit": ["motor_speed"]}).json()
    assert rc["ok"] is True
    motor = next(g for g in rc["generated_records"] if g["record"] == "motor")
    byh = {f["header"].strip().casefold(): f for f in motor["fields"]}
    assert byh["motor no"]["status"] == "user_provided"
    assert byh["driven equipment"]["status"] == "derived"
    assert byh["rating kw"]["status"] == "user_provided"
    assert byh["rpm"]["status"] == "approved_assumption" and "duty motor M-101A" in byh["rpm"]["source"]
    # Without the inherit flag, the same field would be unknown (not invented).
    old2 = client.post(f"/api/doc-projects/{pid}/proposals",
                       json={"source_pump_tag": "P-101A", "new_tag": "P-101C"}).json()["proposal_id"]
    rc2 = client.post(f"/api/doc-projects/{pid}/proposals/{old2}/recompute",
                      json={"inputs": {"motor_tag": "M-101C", "motor_power": "15"},
                            "units": {"motor_power": "kW"}}).json()
    motor2 = next(g for g in rc2["generated_records"] if g["record"] == "motor")
    rpm2 = next(f for f in motor2["fields"] if f["header"].strip().casefold() == "rpm")
    assert rpm2["status"] == "unknown" and not rpm2["value"]


def test_standby_proposal_exposes_equipment_field_provenance(client, tmp_path):
    pid = _project_with_docs(client, tmp_path)
    prop = client.post(f"/api/doc-projects/{pid}/proposals",
                       json={"source_pump_tag": "P-101A", "new_tag": "P-101B"}).json()
    eq = next(g for g in prop["generated_records"] if g["record"] == "equipment")
    statuses = {f["header"].strip().casefold(): f["status"] for f in eq["fields"]}
    assert statuses["tag no"] == "user_provided"
    assert statuses["type"] == "proposed_copy" and statuses["service"] == "proposed_copy"


def test_recompute_invalid_input_keeps_proposal(client, tmp_path):
    pid = _project_with_docs(client, tmp_path)
    old = client.post(f"/api/doc-projects/{pid}/proposals",
                      json={"source_pump_tag": "P-101A", "new_tag": "P-101B"}).json()["proposal_id"]
    rc = client.post(f"/api/doc-projects/{pid}/proposals/{old}/recompute",
                     json={"inputs": {"motor_power": "-5"}, "units": {"motor_power": "kW"}}).json()
    assert rc["ok"] is False and rc["recomputed"] is False
    # The original proposal is untouched and still previewable.
    assert client.get(f"/api/doc-projects/{pid}/proposals/{old}/preview").status_code == 200


# -- rename propagation + dependency discovery --------------------------------
def test_rename_proposal_apply(client, tmp_path, settings):
    pid = _project_with_docs(client, tmp_path)
    prop = client.post(f"/api/doc-projects/{pid}/rename",
                       json={"old_tag": "P-101A", "new_tag": "P-201A"}).json()
    proposal_id = prop["proposal_id"]
    pv = client.get(f"/api/doc-projects/{pid}/proposals/{proposal_id}/preview").json()
    assert any(c["proposed"] == "P-201A" for c in pv["registers"][0]["modified_cells"])

    applied = client.post(f"/api/doc-projects/{pid}/proposals/{proposal_id}/apply",
                          json={"confirm": True}).json()
    assert applied["applied_ok"] is True
    docdir = settings.workspace_root / "docprojects" / pid
    assert (docdir / "proposed" / "unit_rev.dxf").exists()


def test_rename_rejects_existing_target(client, tmp_path):
    pid = _project_with_docs(client, tmp_path)
    assert client.post(f"/api/doc-projects/{pid}/rename",
                       json={"old_tag": "P-101A", "new_tag": "V-201"}).status_code == 400


def test_dependents_endpoint(client, tmp_path):
    pid = _project_with_docs(client, tmp_path)
    dep = client.get(f"/api/doc-projects/{pid}/dependents", params={"tag": "P-101A"}).json()
    kinds = {r["dependency"] for r in dep["records"]}
    assert "direct" in kinds and "reference" in kinds
    assert dep["affected_document_files"]


def test_tampered_payload_cannot_apply(client, tmp_path):
    """The old change-set apply path is gone; apply is only by server-held id."""
    pid = _project_with_docs(client, tmp_path)
    # No endpoint accepts client-supplied operations (the route no longer exists).
    assert client.post(f"/api/doc-projects/{pid}/agent/apply",
                       json={"change_set": {"operations": []}, "confirm": True}).status_code in (404, 405)
    # An unknown/forged proposal id is rejected.
    assert client.post(f"/api/doc-projects/{pid}/proposals/forged/apply",
                       json={"confirm": True}).status_code == 400

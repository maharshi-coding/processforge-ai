"""HTTP API tests for the document-intelligence endpoints (deterministic)."""

from __future__ import annotations

import base64
from pathlib import Path

from processforge.docintel.agent import DocumentSession
from processforge.docintel.editing.changeset import plan_add_standby_pump
from processforge.docintel.samples import build_sample_pid, build_sample_registers
from processforge.security.paths import Workspace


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
    r = client.post(f"/api/doc-projects/{pid}/documents",
                    json={"filename": "notes.txt", "content_base64": "aGVsbG8="})
    assert r.status_code == 400  # unsupported type
    r2 = client.post(f"/api/doc-projects/{pid}/documents",
                     json={"filename": "unit.dxf", "content_base64": "not*base64"})
    assert r2.status_code == 400  # invalid base64


def test_unknown_doc_project_is_400(client):
    assert client.get("/api/doc-projects/nope").status_code == 400


def test_agent_plan_endpoint_serializes(client, tmp_path):
    pid = _project_with_docs(client, tmp_path)
    # With the offline planner (no model in tests) the endpoint still returns a
    # well-formed response; it simply proposes no change set.
    r = client.post(f"/api/doc-projects/{pid}/agent/plan",
                    json={"request": "Add a standby pump P-101B next to P-101A."})
    assert r.status_code == 200
    body = r.json()
    assert "change_set" in body and "consistency" in body and "executed" in body


def test_agent_apply_endpoint_gated_and_atomic(client, settings, tmp_path):
    pid = _project_with_docs(client, tmp_path)

    # Build the change set deterministically (as a live model's plan would return it).
    docdir = settings.workspace_root / "docprojects" / pid
    ws = Workspace(docdir)
    session = DocumentSession.from_documents(ws, ["unit.dxf", "regs.xlsx"])
    cs = plan_add_standby_pump(ws, session.model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf")
    payload = cs.model_dump(mode="json")

    # Gate: no confirm → refused.
    refused = client.post(f"/api/doc-projects/{pid}/agent/apply",
                          json={"change_set": payload, "confirm": False}).json()
    assert refused["applied_ok"] is False and refused["approved"] is False

    # Confirmed → applied atomically; outputs written under the doc-project dir.
    applied = client.post(f"/api/doc-projects/{pid}/agent/apply",
                          json={"change_set": payload, "confirm": True}).json()
    assert applied["approved"] is True and applied["applied_ok"] is True
    assert applied["outputs"] == ["proposed/unit_rev.dxf", "proposed/regs_rev.xlsx"]
    assert (docdir / "proposed" / "unit_rev.dxf").exists()
    assert (docdir / "proposed" / "regs_rev.xlsx").exists()

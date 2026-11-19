from __future__ import annotations

from processforge.demo import build_demo_project
from processforge.export import export_project_json


def _seed(service):
    p = build_demo_project()
    service.store.save(p)
    return p.id


def test_export_endpoints_content_types(client, service):
    pid = _seed(service)
    cases = [
        ("streams.csv", "text/csv", "attachment"),
        ("equipment.csv", "text/csv", "attachment"),
        ("flowsheet.svg", "image/svg+xml", "inline"),
        ("report.pdf", "application/pdf", "attachment"),
        ("project.json", "application/json", "attachment"),
    ]
    for name, ctype, disp in cases:
        r = client.get(f"/api/projects/{pid}/export/{name}")
        assert r.status_code == 200, name
        assert ctype in r.headers["content-type"], name
        assert disp in r.headers.get("content-disposition", ""), name
        assert len(r.content) > 0, name
    # the PDF really is a PDF
    assert client.get(f"/api/projects/{pid}/export/report.pdf").content[:5] == b"%PDF-"


def test_import_endpoint_creates_new_project(client, service):
    pid = _seed(service)
    text = export_project_json(service.load(pid))
    r = client.post("/api/projects/import", json={"content": text})
    assert r.status_code == 200
    new_id = r.json()["id"]
    assert new_id != pid
    # it is now a real saved project
    ids = [row["id"] for row in client.get("/api/projects").json()["projects"]]
    assert new_id in ids


def test_import_endpoint_rejects_bad_json(client):
    r = client.post("/api/projects/import", json={"content": "{not json"})
    assert r.status_code == 400
    assert "not valid JSON" in r.json()["detail"]


def test_export_missing_project_is_400(client):
    assert client.get("/api/projects/does-not-exist/export/streams.csv").status_code == 400

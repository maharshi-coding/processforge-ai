def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_status(client):
    r = client.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert "active_provider" in body
    assert "preflight_ok" in body


def test_project_crud_and_validation(client):
    pid = client.post("/api/projects", json={"name": "API test"}).json()["id"]

    client.post(f"/api/projects/{pid}/equipment", json={"kind": "mixer", "id": "M1"})
    client.post(f"/api/projects/{pid}/streams",
                json={"source": None, "target": "M1", "mass_flow": {"value": 1, "unit": "kg/s"}})
    client.post(f"/api/projects/{pid}/streams",
                json={"source": None, "target": "M1", "mass_flow": {"value": 2, "unit": "kg/s"}})
    client.post(f"/api/projects/{pid}/streams",
                json={"source": "M1", "target": None, "mass_flow": {"value": 3, "unit": "kg/s"}})

    report = client.post(f"/api/projects/{pid}/validate").json()
    counts = {f["severity"]: 0 for f in report["findings"]}
    for f in report["findings"]:
        counts[f["severity"]] += 1
    assert counts.get("error", 0) == 0  # 3 == 1+2 balances

    mb = client.get(f"/api/projects/{pid}/mass-balance/M1").json()
    assert mb["balanced"] is True


def test_bad_equipment_kind_returns_400(client):
    pid = client.post("/api/projects", json={"name": "bad"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/equipment", json={"kind": "warp_core"})
    assert r.status_code == 400
    assert "warp_core" in r.json()["detail"]


def test_agent_plan_and_apply(client):
    pid = client.post("/api/projects", json={"name": "agent api"}).json()["id"]
    plan = client.post(f"/api/projects/{pid}/agent/plan",
                       json={"request": "Create a feed tank, pump and product tank, connect them and validate."}).json()
    assert len(plan["proposals"]) > 0
    # original project still empty before apply
    before = client.get(f"/api/projects/{pid}").json()["project"]
    assert len(before["equipment"]) == 0

    applied = client.post(f"/api/projects/{pid}/agent/apply",
                          json={"proposals": plan["proposals"],
                                "base_revision": plan["base_revision"]}).json()
    assert applied["ok"] in (True, False)  # applied without server error
    after = client.get(f"/api/projects/{pid}").json()["project"]
    assert len(after["equipment"]) == 3

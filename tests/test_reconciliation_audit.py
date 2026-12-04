"""Adversarial safety audit of the deterministic reconciliation feature.

These are *deterministic* adversarial tests (a scripted provider yields fixed tool-call
batches, exactly as the model would) — no LLM inference is consumed. They exercise the
reconciliation/apply pipeline under abnormal conditions: partial approval, a stale
revision, fabricated inlets, missing inputs, a user outlet that conflicts with the
energy balance, the audit trail, apply integrity, and unsupported configurations.

The goal is to establish that reconciliation stays trustworthy under abnormal
conditions, not merely that it produces correct answers for ideal mixing examples.
"""
from __future__ import annotations

import pytest

from processforge.agent import AgentConfig, Orchestrator, Proposal
from processforge.ai.provider import ModelProvider, ProviderResponse, ToolCall
from processforge.domain.models import (
    Equipment, EquipmentKind, Stream, UnitValue, new_project,
)


class _Scripted(ModelProvider):
    """Yields fixed tool-call batches, then a final text turn. (Provider is unused by
    ``apply``, so an empty-batch instance also serves as an apply-only driver.)"""

    name = "scripted"

    def __init__(self, batches):
        self.batches = list(batches)

    def availability(self):
        return True, "fake"

    def generate(self, messages, tools=None, *, temperature=0.0, max_tokens=None):
        calls = self.batches.pop(0) if self.batches else []
        return ProviderResponse(provider=self.name, model="scripted-1",
                                text="" if calls else "done", tool_calls=calls)


_MIX_REQ = ("Mix F1 2 kg/s at 20 degC cp 4.18 kJ/(kg*K) and F2 1 kg/s at 80 degC "
            "cp 4.18 kJ/(kg*K) in mixer M1; set the outlet P1.")


def _feed(sid, m, t, cp, target="M1"):
    return ToolCall("add_stream", {"id": sid, "source": None, "target": target,
                                   "mass_flow": {"value": m, "unit": "kg/s"},
                                   "temperature": {"value": t, "unit": "degC"},
                                   "cp": {"value": cp, "unit": "kJ/(kg*K)"}})


def _mixer_unknown_outlet():
    return [ToolCall("add_equipment", {"id": "M1", "kind": "mixer"}),
            _feed("F1", 2, 20, 4.18), _feed("F2", 1, 80, 4.18),
            ToolCall("add_stream", {"id": "P1", "source": "M1", "target": None})]


def _wrong_outlet_batch():
    # model builds the flowsheet and sets P1 temperature WRONG (50 C) directly, no solver
    return [ToolCall("add_equipment", {"id": "M1", "kind": "mixer"}),
            _feed("F1", 2, 20, 4.18), _feed("F2", 1, 80, 4.18),
            ToolCall("add_stream", {"id": "P1", "source": "M1", "target": None,
                                    "mass_flow": {"value": 3, "unit": "kg/s"},
                                    "temperature": {"value": 50, "unit": "degC"},
                                    "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}})]


# === Scenario 1 — partial engineer approval =================================
def test_partial_approval_solver_cannot_persist_without_its_inputs():
    """Reconciliation injects a solve_energy_balance proposal. If the engineer approves
    ONLY that solve and drops the stream-creation proposals, the solver has no inlets to
    work from: apply fails atomically and persists nothing — the deterministic result
    cannot slip in without the inputs it depends on."""
    plan = Orchestrator(_Scripted([_mixer_unknown_outlet()])).plan(_MIX_REQ, new_project("p1"))
    solve_only = [pr for pr in plan.proposals if pr.tool == "solve_energy_balance"]
    assert solve_only, "reconciliation should have injected a solve_energy_balance proposal"

    target = new_project("p1-apply")  # a fresh project without M1 / the inlets
    out = Orchestrator(_Scripted([])).apply(target, solve_only, request=_MIX_REQ)
    assert out["applied_ok"] is False
    assert out["persisted"] is False
    assert out["failed"]
    assert not target.streams  # nothing was written


# === Scenario 2 — stale project revision ====================================
def test_stale_revision_rejected_and_nothing_persisted(store):
    p = new_project("s2")
    store.save(p)
    reviewed = p.revision
    p.touch()               # an inlet is edited after the engineer reviewed the plan
    store.save(p)
    out = Orchestrator(_Scripted([])).apply(
        p, [Proposal("add_equipment", {"id": "M1", "kind": "mixer"})],
        store=store, request="x", base_revision=reviewed)
    assert out["stale"] is True
    assert out["applied_ok"] is False and out["persisted"] is False
    assert store.load(p.id).equipment_by_id("M1") is None  # never applied to the changed project


# === Scenario 3 — fabricated inlet values ===================================
def test_fabricated_inlet_not_legitimized_by_reconciliation():
    """The model invents F2's temperature. Reconciliation may compute an outlet from it,
    but the record must flag that it rests on an unauthorized input, and the provenance
    gate must strip both the fabricated inlet and the derived outlet on apply."""
    req = "Mix F1 2 kg/s at 20 degC cp 4.18 kJ/(kg*K) and F2 1 kg/s cp 4.18 kJ/(kg*K) in M1."
    batch = [ToolCall("add_equipment", {"id": "M1", "kind": "mixer"}),
             _feed("F1", 2, 20, 4.18),
             _feed("F2", 1, 80, 4.18),   # F2 temperature 80 was NOT in the request -> invented
             ToolCall("add_stream", {"id": "P1", "source": "M1", "target": None})]
    res = Orchestrator(_Scripted([batch])).plan(req, new_project("s3"))

    rec = res.reconciliations[0]
    assert rec["status"] == "corrected"
    assert rec["will_persist"] is False  # honest: it will not survive the provenance gate
    assert rec["solved_provenance"]["temperature"] == "derived_unverified"
    assert "note" in rec
    prov = {(i["entity"], i["property"]): i for i in res.provenance}
    assert prov[("F2", "temperature")]["provenance"] == "unsupported_ai"
    assert prov[("P1", "temperature")]["flagged"] is True

    # end to end on a fresh project: the fabricated inlet temp and the outlet derived
    # from it are both stripped; the honestly-derived outlet mass flow survives.
    out = Orchestrator(_Scripted([])).apply(new_project("s3-apply"), res.proposals, request=req)
    stripped = {(s["entity"], s["property"]) for s in out["stripped"]}
    assert ("F2", "temperature") in stripped
    assert ("P1", "temperature") in stripped


# === Scenario 4 — missing required information ==============================
def test_missing_inlet_cp_reported_unsupported_not_invented():
    batch = [ToolCall("add_equipment", {"id": "M1", "kind": "mixer"}),
             ToolCall("add_stream", {"id": "F1", "source": None, "target": "M1",
                                     "mass_flow": {"value": 2, "unit": "kg/s"},
                                     "temperature": {"value": 20, "unit": "degC"}}),  # no cp
             _feed("F2", 1, 80, 4.18),
             ToolCall("add_stream", {"id": "P1", "source": "M1", "target": None})]
    res = Orchestrator(_Scripted([batch])).plan(_MIX_REQ, new_project("s4"))
    assert res.reconciliations and res.reconciliations[0]["status"] == "unsupported"
    assert res.preview_project.stream_by_id("P1").temperature is None  # nothing invented
    assert res.preview_project.stream_by_id("P1").mass_flow is None
    assert not any(pr.tool == "solve_energy_balance" for pr in res.proposals)


# === Scenario 5 — user-provided outlet conflicts with the energy balance =====
def test_user_outlet_conflict_preserved_and_flagged_not_overwritten():
    req = ("Mix F1 2 kg/s at 20 degC cp 4.18 kJ/(kg*K) and F2 1 kg/s at 80 degC "
           "cp 4.18 kJ/(kg*K) in M1; the outlet P1 temperature is 50 degC.")
    batch = [ToolCall("add_equipment", {"id": "M1", "kind": "mixer"}),
             _feed("F1", 2, 20, 4.18), _feed("F2", 1, 80, 4.18),
             ToolCall("add_stream", {"id": "P1", "source": "M1", "target": None,
                                     "mass_flow": {"value": 3, "unit": "kg/s"},
                                     "temperature": {"value": 50, "unit": "degC"},
                                     "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}})]
    res = Orchestrator(_Scripted([batch])).plan(req, new_project("s5"))
    # the user's 50 C is preserved, not silently overwritten with the adiabatic 40 C
    assert res.preview_project.stream_by_id("P1").temperature.to("degC") == pytest.approx(50.0)
    assert res.reconciliations == []  # a user value is authoritative — never reconciled
    prov = {(i["entity"], i["property"]): i for i in res.provenance}
    assert prov[("P1", "temperature")]["provenance"] == "user_provided"
    # the conflict is surfaced deterministically: the energy balance does not close
    assert res.preview_validation["completeness"] == "failed"


# === Scenario 6 — approval and audit trail ==================================
def test_correction_identified_as_deterministic_system_calculation():
    res = Orchestrator(_Scripted([_wrong_outlet_batch()])).plan(_MIX_REQ, new_project("s6"))
    rec = res.reconciliations[0]
    assert rec["status"] == "corrected"
    assert rec["will_persist"] is True
    assert rec["solved_provenance"]["temperature"] == "derived_verified"
    # the raw model value is preserved alongside the solver's authoritative value
    assert rec["model_values"]["temperature"]["value"] == 50.0
    assert rec["solver_values"]["temperature"]["unit"] == "K"
    # the record proves it is a deterministic solver calculation, not an LLM result
    assert rec["solver"]["equations"]
    assert any(p.tool == "solve_energy_balance" for p in res.proposals)


# === Scenario 7 — apply integrity ===========================================
def test_apply_is_atomic_on_failure_nothing_persisted(store):
    p = new_project("s7-fail")
    store.save(p)
    proposals = [
        Proposal("add_equipment", {"id": "M1", "kind": "mixer"}),
        Proposal("set_stream", {"id": "GHOST", "mass_flow": {"value": 1, "unit": "kg/s"}}),  # fails
        Proposal("add_equipment", {"id": "T1", "kind": "tank"}),
    ]
    out = Orchestrator(_Scripted([])).apply(p, proposals, store=store, request="x")
    assert out["applied_ok"] is False
    assert out["persisted"] is False
    assert out["failed"] and out["failed"][0]["tool"] == "set_stream"
    assert "could not be applied" in out["message"]
    # neither the earlier nor the later proposal leaked through — fully atomic
    assert p.equipment_by_id("M1") is None and p.equipment_by_id("T1") is None
    reloaded = store.load(p.id)
    assert reloaded.revision == 0 and not reloaded.equipment


def test_apply_success_reports_applied_ok_and_persists(store):
    p = new_project("s7-ok")
    store.save(p)
    out = Orchestrator(_Scripted([])).apply(
        p, [Proposal("add_equipment", {"id": "M1", "kind": "mixer"})],
        store=store, request="x")
    assert out["applied_ok"] is True
    assert out["persisted"] is True
    assert store.load(p.id).equipment_by_id("M1") is not None


# === Scenario 8 — unsupported engineering configurations ====================
def test_reactor_outlet_reported_unsupported_not_manufactured():
    batch = [ToolCall("add_equipment", {"id": "R1", "kind": "reactor"}),
             _feed("F1", 3, 25, 4.0, target="R1"),
             ToolCall("add_stream", {"id": "P1", "source": "R1", "target": None})]
    res = Orchestrator(_Scripted([batch])).plan("React F1 in reactor R1; set outlet P1.",
                                                new_project("s8-reactor"))
    rec = [r for r in res.reconciliations if r["node"] == "R1"]
    assert rec and rec[0]["status"] == "unsupported"
    assert "reaction" in rec[0]["reason"]
    # the sensible-heat solver did NOT manufacture a reactor outlet
    assert res.preview_project.stream_by_id("P1").temperature is None
    assert res.preview_project.stream_by_id("P1").mass_flow is None
    assert not any(p.tool == "solve_energy_balance" for p in res.proposals)
    assert res.preview_validation["completeness"] != "validated"


def test_multi_outlet_splitter_reported_unsupported():
    batch = [ToolCall("add_equipment", {"id": "S1", "kind": "splitter"}),
             _feed("F1", 3, 25, 4.0, target="S1"),
             ToolCall("add_stream", {"id": "P1", "source": "S1", "target": None}),
             ToolCall("add_stream", {"id": "P2", "source": "S1", "target": None})]
    res = Orchestrator(_Scripted([batch])).plan("Split F1 in S1 into P1 and P2.",
                                                new_project("s8-split"))
    rec = [r for r in res.reconciliations if r["node"] == "S1"]
    assert rec and rec[0]["status"] == "unsupported"
    assert "outlets" in rec[0]["reason"]
    assert not any(p.tool == "solve_energy_balance" for p in res.proposals)


def test_reconcile_disabled_reports_no_reconciliations():
    # Guard: the benchmark/raw-model path (reconciliation off) is unaffected by the audit.
    cfg = AgentConfig(deterministic_reconcile=False)
    res = Orchestrator(_Scripted([_wrong_outlet_batch()]), cfg).plan(_MIX_REQ, new_project("s8d"))
    assert res.reconciliations == []
    assert res.preview_validation["completeness"] == "failed"  # raw 50 C left untouched


# === HTTP end-to-end: atomic apply + revision guard over the real API ========
def test_http_apply_atomic_and_revision_guard(client):
    proj = client.post("/api/projects", json={"name": "http-atomic"}).json()
    pid, rev = proj["id"], proj["revision"]

    # a proposal set whose middle operation fails -> atomic abort, nothing persisted
    bad = [{"tool": "add_equipment", "arguments": {"id": "M1", "kind": "mixer"}},
           {"tool": "set_stream", "arguments": {"id": "GHOST", "mass_flow": {"value": 1, "unit": "kg/s"}}}]
    r = client.post(f"/api/projects/{pid}/agent/apply",
                    json={"proposals": bad, "request": "x", "base_revision": rev}).json()
    assert r["applied_ok"] is False and r["persisted"] is False and r["stale"] is False
    assert r["failed"]
    got = client.get(f"/api/projects/{pid}").json()["project"]
    assert got["equipment"] == [] and got["revision"] == rev  # truly nothing applied

    # stale base_revision -> rejected
    r2 = client.post(f"/api/projects/{pid}/agent/apply",
                     json={"proposals": [{"tool": "add_equipment", "arguments": {"id": "M2", "kind": "tank"}}],
                           "request": "x", "base_revision": rev - 1}).json()
    assert r2["stale"] is True and r2["applied_ok"] is False

    # a clean set at the right revision applies and persists
    r3 = client.post(f"/api/projects/{pid}/agent/apply",
                     json={"proposals": [{"tool": "add_equipment", "arguments": {"id": "M3", "kind": "tank"}}],
                           "request": "x", "base_revision": rev}).json()
    assert r3["applied_ok"] is True and r3["persisted"] is True
    got2 = client.get(f"/api/projects/{pid}").json()["project"]
    assert any(e["id"] == "M3" for e in got2["equipment"])


def test_agent_apply_requires_base_revision(client):
    """The reviewed revision is mandatory for approval-based application: an apply
    request that omits base_revision is rejected, so the stale-proposal guard cannot be
    bypassed by leaving it out (reproduced bypass: it used to apply with stale=False)."""
    pid = client.post("/api/projects", json={"name": "req-rev"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/agent/apply",
                    json={"proposals": [{"tool": "add_equipment", "arguments": {"id": "M1", "kind": "mixer"}}],
                          "request": "x"})  # base_revision omitted
    assert r.status_code == 422  # mandatory field — request refused before any apply
    got = client.get(f"/api/projects/{pid}").json()["project"]
    assert got["equipment"] == []  # nothing applied


def test_service_agent_apply_rejects_missing_base_revision(service):
    """Defense in depth: even a direct (non-HTTP) service caller cannot bypass the guard."""
    from processforge.api.service import ServiceError
    pid = service.create_project("svc-rev").id
    with pytest.raises(ServiceError):
        service.agent_apply(pid, [{"tool": "add_equipment", "arguments": {"id": "M1", "kind": "mixer"}}],
                            request="x", base_revision=None)


# === Equipment-specific solver correctness (allowlist audit) ================
def _work_device(kind, eid):
    return [ToolCall("add_equipment", {"id": eid, "kind": kind}),
            ToolCall("add_stream", {"id": "F1", "source": None, "target": eid,
                                    "mass_flow": {"value": 2.0, "unit": "kg/s"},
                                    "temperature": {"value": 20.0, "unit": "degC"},
                                    "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}}),
            ToolCall("add_stream", {"id": "P1", "source": eid, "target": None})]


@pytest.mark.parametrize("kind,eid,fragment", [
    ("pump", "PU1", "shaft work"),
    ("compressor", "CO1", "shaft work"),
    ("valve", "VA1", "shaft work"),
    ("heat_exchanger", "HX1", "heat duty"),
])
def test_work_and_duty_devices_not_auto_solved(kind, eid, fragment):
    """A single outlet is not sufficient evidence that the adiabatic mixing equation
    applies. Pressure/work devices and a duty-less heat exchanger must be reported
    unsupported, never solved to an adiabatic pass-through (T_out == T_in)."""
    res = Orchestrator(_Scripted([_work_device(kind, eid)])).plan(
        f"Pass F1 through {kind} {eid}; set outlet P1.", new_project("solver-kind"))
    rec = [r for r in res.reconciliations if r["node"] == eid]
    assert rec and rec[0]["status"] == "unsupported"
    assert fragment in rec[0]["reason"]
    assert res.preview_project.stream_by_id("P1").temperature is None  # nothing manufactured
    assert not any(p.tool == "solve_energy_balance" for p in res.proposals)
    assert res.preview_validation["completeness"] != "validated"


def test_heat_exchanger_with_duty_is_auto_solved():
    """With a specified heat duty the energy balance IS determinate, so the heat
    exchanger outlet may be solved — the duty is the input the adiabatic case lacked."""
    p = new_project("hx-duty")
    p.add_equipment(Equipment(id="HX1", kind=EquipmentKind.HEAT_EXCHANGER,
                              params={"duty": UnitValue(value=8360.0, unit="W")}))
    p.add_stream(Stream(id="F1", source=None, target="HX1",
                        mass_flow=UnitValue(value=2.0, unit="kg/s"),
                        temperature=UnitValue(value=20.0, unit="degC"),
                        cp=UnitValue(value=4180.0, unit="J/(kg*K)")))
    p.add_stream(Stream(id="P1", source="HX1", target=None))  # unknown outlet
    res = Orchestrator(_Scripted([])).plan("Heat F1 in HX1 with its duty; set P1.", p)
    rec = [r for r in res.reconciliations if r["node"] == "HX1"]
    assert rec and rec[0]["status"] == "corrected"
    p1 = res.preview_project.stream_by_id("P1")
    assert p1.temperature is not None
    # duty 8360 W over m*cp = 2*4180 = 8360 W/K -> +1.0 K -> 21 degC
    assert p1.temperature.to("degC") == pytest.approx(21.0)
    assert any(pr.tool == "solve_energy_balance" for pr in res.proposals)

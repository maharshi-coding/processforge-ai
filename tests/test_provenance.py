from __future__ import annotations

from processforge.agent.orchestrator import Orchestrator, Proposal
from processforge.agent.provenance import (
    Provenance,
    analyze_provenance,
    extract_user_quantities,
    strip_unsupported,
)
from processforge.agent.tools import EngineeringTools
from processforge.ai.offline_planner import OfflineRuleBasedPlanner
from processforge.ai.provider import ToolCall
from processforge.domain.models import new_project

REQUEST = ("mixer M1; F1 2 kg/s at 20 degC cp 4.18 kJ/(kg*K); "
           "F2 1 kg/s at 80 degC cp 4.18 kJ/(kg*K); outlet P1.")


def _mix(outlet_temp=40.0, pressure=False, composition=None):
    p = new_project("mix")
    t = EngineeringTools(p)
    t.execute(ToolCall("add_equipment", {"id": "M1", "kind": "mixer"}))
    streams = [
        {"id": "F1", "source": None, "target": "M1", "mass_flow": {"value": 2, "unit": "kg/s"},
         "temperature": {"value": 20, "unit": "degC"}, "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}},
        {"id": "F2", "source": None, "target": "M1", "mass_flow": {"value": 1, "unit": "kg/s"},
         "temperature": {"value": 80, "unit": "degC"}, "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}},
        {"id": "P1", "source": "M1", "target": None, "mass_flow": {"value": 3, "unit": "kg/s"},
         "temperature": {"value": outlet_temp, "unit": "degC"}, "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}},
    ]
    for s in streams:
        if pressure:
            s["pressure"] = {"value": 101325, "unit": "Pa"}
        if composition:
            s["composition"] = composition
        r = t.execute(ToolCall("add_stream", s))
        assert r.ok, r.error
    return p


def _prov(report, entity, prop):
    return next(i for i in report.items if i.entity == entity and i.property == prop).provenance


def test_user_provided_values():
    r = analyze_provenance(_mix(), REQUEST)
    assert _prov(r, "F1", "mass_flow") == Provenance.USER_PROVIDED
    assert _prov(r, "F1", "temperature") == Provenance.USER_PROVIDED
    assert _prov(r, "F1", "cp") == Provenance.USER_PROVIDED


def test_invented_pressure_flagged():
    r = analyze_provenance(_mix(pressure=True), REQUEST)
    assert _prov(r, "F1", "pressure") == Provenance.UNSUPPORTED_AI
    assert any(i.property == "pressure" for i in r.unsupported())


def test_invented_composition_flagged():
    r = analyze_provenance(_mix(composition={"water": 1}), REQUEST)
    assert _prov(r, "F1", "composition") == Provenance.UNSUPPORTED_AI


def test_named_composition_is_user_provided():
    r = analyze_provenance(_mix(composition={"water": 1}), REQUEST + " The liquid is water.")
    assert _prov(r, "F1", "composition") == Provenance.USER_PROVIDED


def test_missing_input_is_unknown():
    p = new_project("m")
    t = EngineeringTools(p)
    t.execute(ToolCall("add_equipment", {"id": "M1", "kind": "mixer"}))
    t.execute(ToolCall("add_stream", {"id": "F1", "source": None, "target": "M1"}))
    r = analyze_provenance(p, "mixer M1 with a feed F1")
    assert _prov(r, "F1", "mass_flow") == Provenance.UNKNOWN
    assert _prov(r, "F1", "temperature") == Provenance.UNKNOWN


def test_verified_derivation_preserved():
    r = analyze_provenance(_mix(outlet_temp=40.0), REQUEST)
    assert _prov(r, "P1", "mass_flow") == Provenance.DERIVED_VERIFIED
    assert _prov(r, "P1", "temperature") == Provenance.DERIVED_VERIFIED


def test_unverified_derivation_flagged_not_invented():
    r = analyze_provenance(_mix(outlet_temp=50.0), REQUEST)  # wrong outlet T
    assert _prov(r, "P1", "temperature") == Provenance.DERIVED_UNVERIFIED


def test_strip_removes_only_unsupported():
    p = _mix(pressure=True, composition={"water": 1})
    r = analyze_provenance(p, REQUEST)
    stripped = {(s["entity"], s["property"]) for s in strip_unsupported(p, r)}
    assert ("F1", "pressure") in stripped and ("F1", "composition") in stripped
    assert p.stream_by_id("F1").pressure is None          # invented pressure removed
    assert p.stream_by_id("F1").composition == {}          # invented composition removed
    assert p.stream_by_id("F1").mass_flow is not None       # user value kept
    assert p.stream_by_id("P1").temperature is not None     # verified derivation kept


def test_approved_assumption_is_kept():
    p = _mix(pressure=True)
    r = analyze_provenance(p, REQUEST, approved=[("F1", "pressure")])
    assert _prov(r, "F1", "pressure") == Provenance.ASSUMPTION
    stripped = strip_unsupported(p, r, approved=[("F1", "pressure")])
    assert not any(s["entity"] == "F1" and s["property"] == "pressure" for s in stripped)
    assert p.stream_by_id("F1").pressure is not None


def test_extract_user_quantities():
    kinds = {k for k, _ in extract_user_quantities(
        "F1 2 kg/s at 20 degC cp 4.18 kJ/(kg*K), 101.325 kPa")}
    assert {"mass_flow", "temperature", "cp", "pressure"} <= kinds


def test_apply_gate_strips_invented_values():
    p = new_project("apply")
    proposals = [
        Proposal("add_equipment", {"id": "M1", "kind": "mixer"}),
        Proposal("add_stream", {"id": "F1", "source": None, "target": "M1",
                                "mass_flow": {"value": 2, "unit": "kg/s"},
                                "temperature": {"value": 20, "unit": "degC"},
                                "cp": {"value": 4.18, "unit": "kJ/(kg*K)"},
                                "pressure": {"value": 101325, "unit": "Pa"},
                                "composition": {"water": 1}}),
        Proposal("add_stream", {"id": "F2", "source": None, "target": "M1",
                                "mass_flow": {"value": 1, "unit": "kg/s"},
                                "temperature": {"value": 80, "unit": "degC"},
                                "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}}),
        Proposal("add_stream", {"id": "P1", "source": "M1", "target": None,
                                "mass_flow": {"value": 3, "unit": "kg/s"},
                                "temperature": {"value": 40, "unit": "degC"},
                                "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}}),
    ]
    out = Orchestrator(OfflineRuleBasedPlanner()).apply(p, proposals, request=REQUEST)
    stripped = {(s["entity"], s["property"]) for s in out["stripped"]}
    assert ("F1", "pressure") in stripped and ("F1", "composition") in stripped
    assert p.stream_by_id("F1").pressure is None        # invented pressure never persisted
    assert p.stream_by_id("F1").mass_flow is not None     # user value kept
    assert p.stream_by_id("P1").temperature is not None   # verified derivation kept

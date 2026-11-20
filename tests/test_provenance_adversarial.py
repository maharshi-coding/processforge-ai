"""Adversarial provenance tests.

These tests exist to answer one question: can the provenance gate be fooled into
trusting a *fabricated* engineering value simply because the conservation equations
happen to balance? Mathematical consistency is NOT the same thing as authorized,
evidence-backed engineering data, and these cases pin that distinction down.

They are deliberately deterministic — no model inference. Each scenario builds a
project whose numbers are internally consistent (the balances close) but whose
inputs were never supplied by the user, then asserts the classifier refuses to
bless them.

Scenario map (numbers refer to the adversarial-test request):
  1/2  synthetic mixer, known inlets, plus fabricated balancing values
  3/4  a closed balance must not authorize fabricated INPUT conditions
  5    derived_unverified values must not persist silently
  6    approving one value must not authorize any other
  7    the gate must revalidate the revision the engineer actually reviewed
"""

from __future__ import annotations

from processforge.agent.orchestrator import Orchestrator, Proposal
from processforge.agent.provenance import (
    Provenance,
    analyze_provenance,
    strip_unsupported,
)
from processforge.agent.tools import EngineeringTools
from processforge.ai.offline_planner import OfflineRuleBasedPlanner
from processforge.ai.provider import ToolCall
from processforge.domain.models import new_project

# The user supplied ONLY flows and ids. No temperatures, no cp, no pressures.
REQ_FLOWS_ONLY = (
    "Create an adiabatic mixer M1 with two feeds F1 2 kg/s and F2 1 kg/s "
    "and one product P1."
)
# A request that DOES supply temperatures and cp (the legitimate-derivation case).
REQ_FULL = (
    "mixer M1; F1 2 kg/s at 20 degC cp 4.18 kJ/(kg*K); "
    "F2 1 kg/s at 80 degC cp 4.18 kJ/(kg*K); outlet P1."
)

_KGS = lambda v: {"value": v, "unit": "kg/s"}        # noqa: E731
_DEGC = lambda v: {"value": v, "unit": "degC"}        # noqa: E731
_CP = {"value": 4.18, "unit": "kJ/(kg*K)"}
_PA = {"value": 101325, "unit": "Pa"}


def _prov(report, entity, prop):
    return next(i for i in report.items if i.entity == entity and i.property == prop).provenance


def _build(streams, name="adv"):
    """Build a project with a mixer M1 and the given streams (list of add_stream args)."""
    p = new_project(name)
    t = EngineeringTools(p)
    assert t.execute(ToolCall("add_equipment", {"id": "M1", "kind": "mixer"})).ok
    for s in streams:
        r = t.execute(ToolCall("add_stream", s))
        assert r.ok, r.error
    return p


# Inlets 2 kg/s @ 20 degC and 1 kg/s @ 80 degC adiabatically mix to 3 kg/s @ 40 degC
# (energy balance closes exactly). Only the flows were ever supplied by the user.
_FAB_TEMP_STREAMS = [
    {"id": "F1", "source": None, "target": "M1", "mass_flow": _KGS(2),
     "temperature": _DEGC(20), "cp": _CP},
    {"id": "F2", "source": None, "target": "M1", "mass_flow": _KGS(1),
     "temperature": _DEGC(80), "cp": _CP},
    {"id": "P1", "source": "M1", "target": None, "mass_flow": _KGS(3),
     "temperature": _DEGC(40), "cp": _CP},
]


# --------------------------------------------------------------------------- #
# Checks 3 & 4: a closed balance must not authorize fabricated INPUT conditions
# --------------------------------------------------------------------------- #
def test_balanced_fabricated_inlet_temps_do_not_verify_outlet_temp():
    """The energy balance closes (120=120) but the inlet temps were fabricated, so
    the outlet temp is NOT evidence-backed and must not be `derived_verified`."""
    p = _build(_FAB_TEMP_STREAMS)
    r = analyze_provenance(p, REQ_FLOWS_ONLY)
    # the inlet temperatures were never supplied -> unsupported
    assert _prov(r, "F1", "temperature") == Provenance.UNSUPPORTED_AI
    assert _prov(r, "F2", "temperature") == Provenance.UNSUPPORTED_AI
    # the outlet temp balances the fabricated inlets, but rests on unauthorized inputs
    assert _prov(r, "P1", "temperature") != Provenance.DERIVED_VERIFIED
    assert _prov(r, "P1", "temperature") == Provenance.DERIVED_UNVERIFIED


def test_balanced_fabricated_extra_inlet_does_not_verify_outlet_flow():
    """An invented extra inlet whose flow balances the outlet must not launder the
    outlet mass flow into `derived_verified`."""
    streams = [
        {"id": "F1", "source": None, "target": "M1", "mass_flow": _KGS(2)},
        {"id": "F2", "source": None, "target": "M1", "mass_flow": _KGS(1)},
        {"id": "F3", "source": None, "target": "M1", "mass_flow": _KGS(5)},  # invented
        {"id": "P1", "source": "M1", "target": None, "mass_flow": _KGS(8)},  # 2+1+5
    ]
    p = _build(streams)
    r = analyze_provenance(p, REQ_FLOWS_ONLY)
    assert _prov(r, "F3", "mass_flow") == Provenance.UNSUPPORTED_AI
    assert _prov(r, "P1", "mass_flow") != Provenance.DERIVED_VERIFIED
    assert _prov(r, "P1", "mass_flow") == Provenance.DERIVED_UNVERIFIED


def test_apply_does_not_persist_balanced_fabricated_temperature():
    """End to end: the fabricated outlet temperature must never reach the model, even
    though it balances. The user-supplied flows and their honest mass derivation stay."""
    proposals = [
        Proposal("add_equipment", {"id": "M1", "kind": "mixer"}),
        *[Proposal("add_stream", s) for s in _FAB_TEMP_STREAMS],
    ]
    p = new_project("apply-fab-temp")
    out = Orchestrator(OfflineRuleBasedPlanner()).apply(p, proposals, request=REQ_FLOWS_ONLY)

    # fabricated temperatures (inlet and the balancing outlet) are gone
    assert p.stream_by_id("F1").temperature is None
    assert p.stream_by_id("F2").temperature is None
    assert p.stream_by_id("P1").temperature is None
    # user-supplied flows survive; the outlet flow is a genuine derivation from them
    assert p.stream_by_id("F1").mass_flow is not None
    assert p.stream_by_id("P1").mass_flow is not None
    # and the removal was reported, not silent
    stripped = {(s["entity"], s["property"]) for s in out["stripped"]}
    assert ("P1", "temperature") in stripped
    assert ("F1", "temperature") in stripped


def test_legitimate_derivation_still_verified_and_kept():
    """Guard rail: when the inlets ARE user-supplied, the outlet derivation is real
    evidence and must survive. The fix must not reject honest derived values."""
    proposals = [
        Proposal("add_equipment", {"id": "M1", "kind": "mixer"}),
        *[Proposal("add_stream", s) for s in _FAB_TEMP_STREAMS],
    ]
    p = new_project("apply-legit")
    out = Orchestrator(OfflineRuleBasedPlanner()).apply(p, proposals, request=REQ_FULL)
    # with temps + cp supplied, the derivations are authorized and kept
    assert p.stream_by_id("P1").mass_flow is not None
    assert p.stream_by_id("P1").temperature is not None
    prov = {(i["entity"], i["property"]): i["provenance"] for i in out["provenance"]}
    assert prov[("P1", "mass_flow")] == Provenance.DERIVED_VERIFIED.value
    assert prov[("P1", "temperature")] == Provenance.DERIVED_VERIFIED.value


# --------------------------------------------------------------------------- #
# Check 5: derived_unverified values must not persist without acknowledgement
# --------------------------------------------------------------------------- #
def test_derived_unverified_outlet_not_silently_persisted():
    """Inlets carry flows but NO temperature; the outlet carries a temperature anyway.
    The energy balance cannot even be evaluated, so the outlet temp is unverified and
    the (silently-skipped) energy rule would never flag it. It must be stripped."""
    streams = [
        {"id": "F1", "source": None, "target": "M1", "mass_flow": _KGS(2)},
        {"id": "F2", "source": None, "target": "M1", "mass_flow": _KGS(1)},
        {"id": "P1", "source": "M1", "target": None, "mass_flow": _KGS(3),
         "temperature": _DEGC(40)},  # no inlet temps -> cannot be verified
    ]
    p = _build(streams)
    r = analyze_provenance(p, REQ_FLOWS_ONLY)
    assert _prov(r, "P1", "temperature") == Provenance.DERIVED_UNVERIFIED

    proposals = [
        Proposal("add_equipment", {"id": "M1", "kind": "mixer"}),
        *[Proposal("add_stream", s) for s in streams],
    ]
    p2 = new_project("apply-unverified")
    out = Orchestrator(OfflineRuleBasedPlanner()).apply(p2, proposals, request=REQ_FLOWS_ONLY)
    assert p2.stream_by_id("P1").temperature is None
    assert ("P1", "temperature") in {(s["entity"], s["property"]) for s in out["stripped"]}


def test_derived_unverified_kept_only_with_explicit_approval():
    """An engineer may still choose to keep an unverified derived value, but only by
    explicitly acknowledging it (the approval is the acknowledgement)."""
    streams = [
        {"id": "F1", "source": None, "target": "M1", "mass_flow": _KGS(2)},
        {"id": "F2", "source": None, "target": "M1", "mass_flow": _KGS(1)},
        {"id": "P1", "source": "M1", "target": None, "mass_flow": _KGS(3),
         "temperature": _DEGC(40)},
    ]
    proposals = [
        Proposal("add_equipment", {"id": "M1", "kind": "mixer"}),
        *[Proposal("add_stream", s) for s in streams],
    ]
    p = new_project("apply-approved-unverified")
    out = Orchestrator(OfflineRuleBasedPlanner()).apply(
        p, proposals, request=REQ_FLOWS_ONLY, approved=[("P1", "temperature")])
    assert p.stream_by_id("P1").temperature is not None  # explicitly acknowledged
    assert ("P1", "temperature") not in {(s["entity"], s["property"]) for s in out["stripped"]}


# --------------------------------------------------------------------------- #
# Check 6: approving one value must not silently authorize other parameters
# --------------------------------------------------------------------------- #
def test_approval_is_scoped_to_one_entity_and_property():
    streams = [
        {"id": "F1", "source": None, "target": "M1", "mass_flow": _KGS(2),
         "temperature": _DEGC(20), "cp": _CP, "pressure": _PA},
        {"id": "F2", "source": None, "target": "M1", "mass_flow": _KGS(1),
         "temperature": _DEGC(80), "cp": _CP, "pressure": _PA},
        {"id": "P1", "source": "M1", "target": None, "mass_flow": _KGS(3),
         "temperature": _DEGC(40), "cp": _CP, "pressure": _PA},
    ]
    p = _build(streams)
    approved = [("F1", "pressure")]
    r = analyze_provenance(p, REQ_FULL, approved=approved)

    # only the approved key becomes an assumption
    assert _prov(r, "F1", "pressure") == Provenance.ASSUMPTION
    # a different entity, same property -> still unsupported
    assert _prov(r, "F2", "pressure") == Provenance.UNSUPPORTED_AI
    assert _prov(r, "P1", "pressure") == Provenance.UNSUPPORTED_AI
    # same entity, a different property -> unaffected by the approval
    assert _prov(r, "F1", "temperature") == Provenance.USER_PROVIDED

    stripped = {(s["entity"], s["property"]) for s in strip_unsupported(p, r, approved=approved)}
    assert ("F2", "pressure") in stripped
    assert ("P1", "pressure") in stripped
    assert ("F1", "pressure") not in stripped
    assert p.stream_by_id("F1").pressure is not None   # approved value kept
    assert p.stream_by_id("F2").pressure is None        # unrelated value stripped


# --------------------------------------------------------------------------- #
# Check 7: the gate must revalidate the revision the engineer reviewed
# --------------------------------------------------------------------------- #
def test_plan_reports_the_reviewed_base_revision():
    p = new_project("rev")
    res = Orchestrator(OfflineRuleBasedPlanner()).plan("Add a mixer M1.", p)
    assert res.base_revision == p.revision  # the revision the review was computed against


def test_apply_refuses_a_stale_base_revision():
    """If the project changed after the engineer reviewed it, the approved proposals
    must not be replayed onto the changed project."""
    p = _build([
        {"id": "F1", "source": None, "target": "M1", "mass_flow": _KGS(2)},
        {"id": "F2", "source": None, "target": "M1", "mass_flow": _KGS(1)},
    ], name="rev-stale")
    reviewed_revision = p.revision
    proposals = [Proposal("add_stream",
                          {"id": "P1", "source": "M1", "target": None, "mass_flow": _KGS(3)})]

    # the project is edited after the review (revision bumps)
    p.touch()
    assert p.revision != reviewed_revision

    out = Orchestrator(OfflineRuleBasedPlanner()).apply(
        p, proposals, request=REQ_FLOWS_ONLY, base_revision=reviewed_revision)
    assert out["stale"] is True
    assert out["applied"] == []                 # nothing replayed
    assert p.stream_by_id("P1") is None          # nothing persisted


def test_apply_accepts_a_matching_base_revision():
    p = _build([
        {"id": "F1", "source": None, "target": "M1", "mass_flow": _KGS(2)},
        {"id": "F2", "source": None, "target": "M1", "mass_flow": _KGS(1)},
    ], name="rev-ok")
    base = p.revision
    proposals = [Proposal("add_stream",
                          {"id": "P1", "source": "M1", "target": None, "mass_flow": _KGS(3)})]
    out = Orchestrator(OfflineRuleBasedPlanner()).apply(
        p, proposals, request=REQ_FLOWS_ONLY, base_revision=base)
    assert out["stale"] is False
    assert out["applied"]                        # proposals replayed
    assert p.stream_by_id("P1") is not None

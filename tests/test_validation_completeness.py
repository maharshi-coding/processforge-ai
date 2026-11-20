"""Validation completeness: VALIDATED / INCOMPLETE / FAILED.

The objective these tests pin down: ProcessForge must never confuse *missing*
verification with *successful* verification. A project whose required engineering
checks could not run is INCOMPLETE — not a clean pass — even when it has zero errors
and zero warnings.

Deterministic; no model inference.
"""

from __future__ import annotations

import base64
import re
import zlib

import pytest

from processforge.agent.orchestrator import Orchestrator, Proposal
from processforge.ai.offline_planner import OfflineRuleBasedPlanner
from processforge.domain.models import Equipment, EquipmentKind, Project, Stream, UnitValue
from processforge.validation import CheckStatus, Completeness, validate_project

_CP = UnitValue(value=4.18, unit="kJ/(kg*K)")


def _kgs(v):
    return UnitValue(value=v, unit="kg/s")


def _degc(v):
    return UnitValue(value=v, unit="degC")


def _mixer(p1_temp=40.0, p1_flow=3.0, f1_temp=20.0, f2_temp=80.0, cp=True):
    """Adiabatic mixer M1: F1 2 kg/s @20, F2 1 kg/s @80 -> P1 p1_flow @p1_temp."""
    p = Project(name="mix")
    p.add_equipment(Equipment(id="M1", kind=EquipmentKind.MIXER))

    def mk(sid, src, tgt, flow, temp):
        s = Stream(id=sid, source=src, target=tgt)
        if flow is not None:
            s.mass_flow = _kgs(flow)
        if temp is not None:
            s.temperature = _degc(temp)
        if cp:
            s.cp = _CP
        return s

    p.add_stream(mk("F1", None, "M1", 2.0, f1_temp))
    p.add_stream(mk("F2", None, "M1", 1.0, f2_temp))
    p.add_stream(mk("P1", "M1", None, p1_flow, p1_temp))
    return p


def _check(report, check, entity):
    return next(c for c in report.checks if c.check == check and c.entity == entity)


# --------------------------------------------------------------------------- #
# The three states
# --------------------------------------------------------------------------- #
def test_complete_project_is_validated():
    r = validate_project(_mixer())
    assert r.completeness == Completeness.VALIDATED
    assert r.ok()
    assert _check(r, "mass_balance", "M1").status == CheckStatus.PASSED
    assert _check(r, "energy_balance", "M1").status == CheckStatus.PASSED


def test_incomplete_energy_is_not_a_clean_pass():
    """The outlet temperature is missing: the energy balance cannot run. Previously
    this reported 0 errors / 0 warnings and looked validated — the silent skip."""
    r = validate_project(_mixer(p1_temp=None))
    # the symptom of the old bug — still 0/0 — must remain true...
    assert r.counts()["error"] == 0
    assert r.counts()["warning"] == 0
    assert r.ok()
    # ...but it is NOT a validated design any more.
    assert r.completeness == Completeness.INCOMPLETE
    eb = _check(r, "energy_balance", "M1")
    assert eb.status == CheckStatus.SKIPPED and eb.required
    assert "P1.temperature" in eb.missing_inputs
    assert "P1.temperature" in r.completeness_reason


def test_invalid_mass_is_failed():
    r = validate_project(_mixer(p1_flow=5.0))  # 2 + 1 != 5
    assert r.completeness == Completeness.FAILED
    assert not r.ok()
    assert _check(r, "mass_balance", "M1").status == CheckStatus.FAILED


# --------------------------------------------------------------------------- #
# Preserve truly optional checks (don't make preliminary designs INCOMPLETE/FAILED)
# --------------------------------------------------------------------------- #
def test_isothermal_mass_only_design_is_validated():
    """Flows only, no temperatures declared: the energy balance is optional, so the
    design is VALIDATED on mass alone, not INCOMPLETE."""
    r = validate_project(_mixer(p1_temp=None, f1_temp=None, f2_temp=None, cp=False))
    assert r.completeness == Completeness.VALIDATED
    eb = _check(r, "energy_balance", "M1")
    assert eb.status == CheckStatus.SKIPPED and not eb.required  # optional, not required
    assert r.check_counts()["skipped_required"] == 0


def test_partial_temperatures_make_energy_a_required_skip():
    """Once SOME temperatures are declared, a missing one is a required skip."""
    r = validate_project(_mixer(f2_temp=None))  # F2 has no temperature
    assert r.completeness == Completeness.INCOMPLETE
    eb = _check(r, "energy_balance", "M1")
    assert eb.required and eb.status == CheckStatus.SKIPPED
    assert "F2.temperature" in eb.missing_inputs


# --------------------------------------------------------------------------- #
# Missing mass flow and empty projects
# --------------------------------------------------------------------------- #
def test_missing_mass_flow_is_incomplete_not_validated():
    p = Project(name="noflow")
    p.add_equipment(Equipment(id="T1", kind=EquipmentKind.TANK))
    p.add_stream(Stream(id="F1", source=None, target="T1"))
    p.add_stream(Stream(id="P1", source="T1", target=None))
    r = validate_project(p)
    assert r.ok()  # no errors (preserved behavior)
    assert r.completeness == Completeness.INCOMPLETE
    mb = _check(r, "mass_balance", "T1")
    assert mb.required and mb.status == CheckStatus.SKIPPED
    assert set(mb.missing_inputs) == {"F1.mass_flow", "P1.mass_flow"}


def test_empty_project_is_incomplete_not_validated():
    r = validate_project(Project(name="empty"))
    assert r.completeness == Completeness.INCOMPLETE  # nothing verified, not a pass
    assert "nothing has been verified" in r.completeness_reason


def test_supplying_the_missing_input_reaches_validated():
    """Close the loop: an INCOMPLETE project becomes VALIDATED once the missing input
    is supplied (and the design balances)."""
    incomplete = _mixer(p1_temp=None)
    assert validate_project(incomplete).completeness == Completeness.INCOMPLETE
    incomplete.stream_by_id("P1").temperature = _degc(40.0)
    assert validate_project(incomplete).completeness == Completeness.VALIDATED


# --------------------------------------------------------------------------- #
# Completeness and the provenance gate (49e9285) compose correctly
# --------------------------------------------------------------------------- #
def test_provenance_strip_then_completeness_is_honest():
    """Fabricated thermal data is stripped by the provenance gate; what remains is an
    honest mass-only design, reported VALIDATED — not a pass that trusts invented
    temperatures, and not a silent incomplete."""
    req = "mixer M1 with feeds F1 2 kg/s and F2 1 kg/s and product P1"
    proposals = [
        Proposal("add_equipment", {"id": "M1", "kind": "mixer"}),
        Proposal("add_stream", {"id": "F1", "source": None, "target": "M1",
                                "mass_flow": {"value": 2, "unit": "kg/s"},
                                "temperature": {"value": 20, "unit": "degC"},
                                "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}}),
        Proposal("add_stream", {"id": "F2", "source": None, "target": "M1",
                                "mass_flow": {"value": 1, "unit": "kg/s"},
                                "temperature": {"value": 80, "unit": "degC"},
                                "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}}),
        Proposal("add_stream", {"id": "P1", "source": "M1", "target": None,
                                "mass_flow": {"value": 3, "unit": "kg/s"},
                                "temperature": {"value": 40, "unit": "degC"},
                                "cp": {"value": 4.18, "unit": "kJ/(kg*K)"}}),
    ]
    p = Project(name="compose")
    out = Orchestrator(OfflineRuleBasedPlanner()).apply(p, proposals, request=req)
    # provenance protection preserved: the fabricated outlet temperature did not persist
    assert p.stream_by_id("P1").temperature is None
    assert ("P1", "temperature") in {(s["entity"], s["property"]) for s in out["stripped"]}
    # and the remaining mass-only design reports an honest completeness
    assert out["completeness"] == Completeness.VALIDATED.value


# --------------------------------------------------------------------------- #
# The PDF engineering report shows completeness (decode ASCII85 + Flate streams)
# --------------------------------------------------------------------------- #
def _pdf_text(pdf: bytes) -> str:
    out: list[str] = []
    for m in re.finditer(rb"stream[\r\n]+(.*?)[\r\n]*endstream", pdf, re.DOTALL):
        data = m.group(1)
        if b"~>" in data:
            data = data.split(b"~>")[0] + b"~>"
        try:
            data = base64.a85decode(data, adobe=True)
        except Exception:
            pass
        try:
            data = zlib.decompress(data)
        except Exception:
            continue
        out.append(data.decode("latin1", "ignore"))
    blob = "\n".join(out)
    return "".join(lit[1:-1] for lit in re.findall(r"\((?:\\.|[^\\()])*\)", blob))


def test_pdf_report_shows_incomplete_and_names_missing_input():
    pytest.importorskip("reportlab")
    from processforge.export.pdf_export import summary_pdf_bytes

    text = _pdf_text(summary_pdf_bytes(_mixer(p1_temp=None)))
    assert "Validation completeness" in text
    assert "INCOMPLETE" in text
    assert "P1.temperature" in text  # the specific missing input is named in the report


def test_pdf_report_shows_validated_for_complete_project():
    pytest.importorskip("reportlab")
    from processforge.export.pdf_export import summary_pdf_bytes

    assert "VALIDATED" in _pdf_text(summary_pdf_bytes(_mixer()))

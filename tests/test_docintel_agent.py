"""Document-intelligence agent tests (deterministic, scripted provider).

Exercises the bounded tool-calling loop, the propose-not-apply discipline, the
approval gate, and read-only queries — without a live model, using a scripted
provider that emits a fixed sequence of tool calls.
"""

from __future__ import annotations

import pytest

from processforge.ai.provider import ModelProvider, ProviderResponse, ToolCall
from processforge.docintel.agent import DocumentAgent, DocumentSession, DocumentTools
from processforge.docintel.importers import import_document
from processforge.docintel.model import EntityType
from processforge.docintel.samples import build_sample_pid, build_sample_registers


class _Scripted(ModelProvider):
    """A provider that replays a fixed list of (text, tool_calls) turns."""

    name = "scripted"

    def __init__(self, turns, *, model="scripted-1", raise_exc=None):
        self.turns = list(turns)
        self.model = model
        self.raise_exc = raise_exc

    def availability(self):
        return True, "scripted"

    def generate(self, messages, tools=None, *, temperature=0.0, max_tokens=None):
        if self.raise_exc is not None:
            raise self.raise_exc
        if self.turns:
            text, calls = self.turns.pop(0)
            return ProviderResponse(provider=self.name, model=self.model, text=text,
                                    tool_calls=calls, raw={}, is_language_model=True)
        return ProviderResponse(provider=self.name, model=self.model, text="done", tool_calls=[])


def _session(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    return DocumentSession.from_documents(workspace, ["unit.dxf", "regs.xlsx"], name="demo")


def _tag(result, tag):
    return next((e for e in result.entities if e.tag.casefold() == tag.casefold()), None)


# -- read-only tools -----------------------------------------------------------
def test_tools_answer_queries(workspace):
    session = _session(workspace)
    tools = DocumentTools(session)

    docs = tools.execute(ToolCall("list_documents", {})).data["documents"]
    assert {d["kind"] for d in docs} == {"dxf", "xlsx"}

    ent = tools.execute(ToolCall("find_entity", {"tag": "P-101A"})).data
    assert ent["found"] and ent["type"] == "pump"
    assert set(ent["documents"]) >= {"unit.dxf", "regs.xlsx"}

    cons = tools.execute(ToolCall("run_consistency_checks", {})).data
    assert cons["completeness"] in {"validated", "incomplete", "failed"}


# -- plan / propose ------------------------------------------------------------
def test_agent_proposes_standby_pump(workspace):
    session = _session(workspace)
    agent = DocumentAgent(_Scripted([
        ("", [ToolCall("find_equipment", {})]),
        ("", [ToolCall("propose_add_standby_pump",
                       {"source_pump_tag": "P-101A", "new_tag": "P-101B"})]),
        ("Proposed standby pump P-101B; motor and cable info are missing.", []),
    ]))
    res = agent.plan("Add a standby pump P-101B next to P-101A.", session)

    assert res.change_set is not None
    assert [o.kind for o in res.change_set.operations] == ["dxf_duplicate_block", "xlsx_append_row"]
    assert set(res.change_set.affected_entities) == {"P-101A", "P-101B"}
    joined = " ".join(res.missing_inputs).lower()
    assert "motor" in joined and "cable" in joined
    # The propose tool is a write; the read tool is not.
    kinds = {e.tool: e.write for e in res.executed}
    assert kinds["find_equipment"] is False and kinds["propose_add_standby_pump"] is True
    # Proposal only — nothing applied yet.
    assert session.pending is res.change_set


def test_agent_apply_requires_confirm_then_applies(workspace):
    session = _session(workspace)
    agent = DocumentAgent(_Scripted([
        ("", [ToolCall("propose_add_standby_pump",
                       {"source_pump_tag": "P-101A", "new_tag": "P-101B"})]),
        ("done", []),
    ]))
    res = agent.plan("Add standby P-101B.", session)

    # Without confirmation the gate refuses.
    refused = agent.apply(session, res.change_set)
    assert refused["applied_ok"] is False and refused["approved"] is False

    # With confirmation it applies atomically.
    applied = agent.apply(session, res.change_set, confirm=True)
    assert applied["approved"] is True and applied["applied_ok"] is True
    assert applied["outputs"] == ["proposed/unit_rev.dxf", "proposed/regs_rev.xlsx"]

    edited = import_document(workspace, "proposed/regs_rev.xlsx")
    assert _tag(edited, "P-101B").entity_type == EntityType.PUMP
    assert _tag(import_document(workspace, "regs.xlsx"), "P-101B") is None  # original untouched


def test_agent_propose_unknown_pump_is_reported_not_applied(workspace):
    session = _session(workspace)
    agent = DocumentAgent(_Scripted([
        ("", [ToolCall("propose_add_standby_pump",
                       {"source_pump_tag": "P-999", "new_tag": "P-998"})]),
        ("done", []),
    ]))
    res = agent.plan("Add standby for P-999.", session)
    assert res.change_set is None and session.pending is None
    propose = next(e for e in res.executed if e.tool == "propose_add_standby_pump")
    assert propose.ok is False and propose.error


def test_agent_survives_provider_error(workspace):
    session = _session(workspace)
    agent = DocumentAgent(_Scripted([], raise_exc=RuntimeError("model server down")))
    res = agent.plan("Add standby P-101B.", session)
    assert res.provider_error is not None
    assert res.change_set is None  # nothing proposed, no crash


def test_agent_does_not_invent_missing_motor(workspace):
    session = _session(workspace)
    agent = DocumentAgent(_Scripted([
        ("", [ToolCall("propose_add_standby_pump",
                       {"source_pump_tag": "P-101A", "new_tag": "P-101B"})]),
        ("done", []),
    ]))
    res = agent.plan("Add standby P-101B.", session)
    # The motor record is reported as missing, never fabricated into an operation.
    assert any("motor" in m.lower() for m in res.missing_inputs)
    assert all(op.kind != "xlsx_append_row" or "Motor" not in op.params.get("sheet", "")
               for op in res.change_set.operations)

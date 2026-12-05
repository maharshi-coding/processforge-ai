"""Bounded document-intelligence agent with a human approval gate.

``plan()`` runs the provider against the document tools over a
:class:`DocumentSession`. Read-only tools answer questions; the propose tool
assembles a :class:`ChangeSet` into the session — **nothing on disk changes**. The
caller reviews the proposed change set (operations, assumptions, missing inputs)
and the consistency report, then calls ``apply()`` with ``confirm=True`` to apply
it. Apply is atomic and refuses a change set whose reviewed source documents have
since changed (stale), reusing :func:`apply_change_set`.

The loop is bounded (max steps / tool calls) and every step is traced, mirroring
the process-engineering orchestrator. The language model coordinates; the
deterministic tools are the authority and never fabricate engineering data.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional

from ...agent.orchestrator import ExecutedCall
from ...ai.provider import ChatMessage, ModelProvider
from ..consistency import run_consistency_checks
from ..editing.changeset import ChangeSet, apply_change_set
from .session import DocumentSession
from .tools import DocumentTools

SYSTEM_PROMPT = (
    "You are ProcessForge's document-intelligence engineering agent. You work over "
    "imported engineering documents (P&ID drawings and registers) through the "
    "provided tools; the user is NOT available for follow-up questions, so carry out "
    "the request by calling tools, never by asking a question. "
    "Use read-only tools (list_documents, find_equipment, find_entity, find_lines, "
    "get_entity_relationships, run_consistency_checks) to understand the project, and "
    "the propose tool (propose_add_standby_pump) to prepare a change. A proposal "
    "changes no document — it is prepared for an engineer to approve and apply. "
    "Never invent engineering data (motor ratings, cable sizes, specifications): the "
    "tools report missing information; leave it reported, do not fill it in. Use the "
    "exact tags given in the request. When the task is complete, stop calling tools "
    "and give a one-sentence summary of what you proposed and what is missing."
)


@dataclass
class DocAgentConfig:
    max_steps: int = 6
    max_tool_calls: int = 16
    temperature: float = 0.0
    max_tokens: int = 768


@dataclass
class DocumentAgentResult:
    provider: str
    model: str
    is_language_model: bool
    final_text: str
    steps: int
    executed: list[ExecutedCall]
    trace: list[dict]
    change_set: Optional[ChangeSet]       # the proposal (not applied)
    consistency: dict
    missing_inputs: list[str] = field(default_factory=list)
    provider_error: Optional[str] = None


class DocumentAgent:
    def __init__(self, provider: ModelProvider, config: Optional[DocAgentConfig] = None) -> None:
        self.provider = provider
        self.config = config or DocAgentConfig()

    def plan(self, request: str, session: DocumentSession) -> DocumentAgentResult:
        tools = DocumentTools(session)
        specs = tools.specs()
        defs = tools.defs()

        messages = [ChatMessage("system", SYSTEM_PROMPT), ChatMessage("user", request)]
        executed: list[ExecutedCall] = []
        trace: list[dict] = []
        total_calls = 0
        steps = 0
        final_text = ""
        provider_error: Optional[str] = None
        model = getattr(self.provider, "model", self.provider.name)
        is_lm = True

        for step in range(self.config.max_steps):
            steps += 1
            try:
                resp = self.provider.generate(
                    messages, specs,
                    temperature=self.config.temperature,
                    max_tokens=self.config.max_tokens,
                )
            except Exception as exc:  # provider/model-server failure mid-plan
                provider_error = f"{type(exc).__name__}: {exc}"
                trace.append({"step": step, "provider_error": provider_error})
                break
            model = resp.model or model
            is_lm = resp.is_language_model
            trace.append({
                "step": step, "text": resp.text,
                "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in resp.tool_calls],
            })
            final_text = resp.text
            if not resp.tool_calls:
                break

            raw_tc = (resp.raw.get("message") or {}).get("tool_calls") if resp.raw else None
            messages.append(ChatMessage("assistant", resp.text or "", tool_calls=raw_tc))
            for call in resp.tool_calls:
                if total_calls >= self.config.max_tool_calls:
                    trace.append({"bound": "max_tool_calls reached"})
                    break
                total_calls += 1
                tdef = defs.get(call.name)
                result = tools.execute(call)
                executed.append(ExecutedCall(
                    tool=call.name, arguments=call.arguments, ok=result.ok,
                    write=bool(tdef and tdef.write), data=result.data, error=result.error))
                payload = result.data if result.ok else {"error": result.error}
                messages.append(ChatMessage("tool", json.dumps(payload)[:2000], name=call.name))

        report = run_consistency_checks(session.model, session.links.unresolved)
        consistency = {
            "completeness": report.completeness.value,
            "counts": report.counts(),
            "findings": [{"check": f.check, "severity": f.severity.value, "title": f.title}
                         for f in report.findings],
        }
        return DocumentAgentResult(
            provider=self.provider.name, model=model, is_language_model=is_lm,
            final_text=final_text, steps=steps, executed=executed, trace=trace,
            change_set=session.pending, consistency=consistency,
            missing_inputs=list(session.pending.missing_inputs) if session.pending else [],
            provider_error=provider_error)

    def apply(self, session: DocumentSession, change_set: ChangeSet, *, confirm: bool = False) -> dict:
        """Apply an approved change set. Requires explicit ``confirm=True`` (the gate)."""
        if not confirm:
            return {"applied_ok": False, "approved": False,
                    "message": "engineer approval required: call apply with confirm=True"}
        result = apply_change_set(session.workspace, change_set)
        return {"approved": True, **result.model_dump()}


__all__ = ["DocumentAgent", "DocAgentConfig", "DocumentAgentResult", "SYSTEM_PROMPT"]

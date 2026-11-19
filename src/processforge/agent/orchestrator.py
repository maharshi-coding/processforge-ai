"""Bounded agent orchestrator with a human approval gate.

``plan()`` runs the provider against the engineering tools on an **ephemeral copy**
of the project. Read-only tools execute; write tools execute on the copy *and* are
recorded as proposals. Nothing is persisted. The caller reviews the proposals and
the preview validation, then calls ``apply()`` to replay the approved writes on the
real project.

The loop is bounded (max steps and max tool calls) so a misbehaving model cannot run
away, and every step is captured in a trace for auditability.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional

from ..ai.provider import ChatMessage, ModelProvider, ToolCall
from ..domain.models import Project
from ..persistence.store import ProjectStore
from ..validation.engine import validate_project
from .tools import EngineeringTools

SYSTEM_PROMPT = (
    "You are ProcessForge's engineering assistant. You modify a process engineering "
    "project ONLY by calling the provided tools — never answer with free-form design "
    "advice alone. Prefer read-only tools (get_project, list_equipment, run_validation, "
    "run_mass_balance) to understand state. Use write tools (add_equipment, add_stream, "
    "set_stream) to make changes; these are proposals a human engineer must approve. "
    "Never invent stream data you were not given. When finished, stop calling tools and "
    "give a short summary of what you proposed."
)


@dataclass
class ExecutedCall:
    tool: str
    arguments: dict
    ok: bool
    write: bool
    data: dict = field(default_factory=dict)
    error: Optional[str] = None


@dataclass
class Proposal:
    tool: str
    arguments: dict


@dataclass
class AgentConfig:
    max_steps: int = 8
    max_tool_calls: int = 32
    temperature: float = 0.0


@dataclass
class AgentResult:
    provider: str
    model: str
    is_language_model: bool
    final_text: str
    steps: int
    executed: list[ExecutedCall]
    proposals: list[Proposal]
    preview_project: Project
    preview_validation: dict
    trace: list[dict]


class Orchestrator:
    def __init__(self, provider: ModelProvider, config: Optional[AgentConfig] = None) -> None:
        self.provider = provider
        self.config = config or AgentConfig()

    def plan(self, request: str, project: Project) -> AgentResult:
        preview = project.model_copy(deep=True)
        tools = EngineeringTools(preview)
        specs = tools.specs()
        defs = tools.defs()

        messages = [ChatMessage("system", SYSTEM_PROMPT), ChatMessage("user", request)]
        executed: list[ExecutedCall] = []
        proposals: list[Proposal] = []
        trace: list[dict] = []
        total_calls = 0
        steps = 0
        final_text = ""
        model = getattr(self.provider, "model", self.provider.name)
        is_lm = True

        for step in range(self.config.max_steps):
            steps += 1
            resp = self.provider.generate(messages, specs, temperature=self.config.temperature)
            model = resp.model or model
            is_lm = resp.is_language_model
            trace.append({
                "step": step,
                "text": resp.text,
                "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in resp.tool_calls],
            })
            final_text = resp.text
            if not resp.tool_calls:
                break

            messages.append(ChatMessage("assistant", resp.text or ""))
            for call in resp.tool_calls:
                if total_calls >= self.config.max_tool_calls:
                    trace.append({"bound": "max_tool_calls reached"})
                    break
                total_calls += 1
                tdef = defs.get(call.name)
                result = tools.execute(call)
                executed.append(ExecutedCall(
                    tool=call.name, arguments=call.arguments, ok=result.ok,
                    write=bool(tdef and tdef.write), data=result.data, error=result.error,
                ))
                if tdef and tdef.write and result.ok:
                    proposals.append(Proposal(tool=call.name, arguments=call.arguments))
                payload = result.data if result.ok else {"error": result.error}
                messages.append(ChatMessage("tool", json.dumps(payload)[:2000], name=call.name))

        preview_validation = validate_project(preview)
        return AgentResult(
            provider=self.provider.name,
            model=model,
            is_language_model=is_lm,
            final_text=final_text,
            steps=steps,
            executed=executed,
            proposals=proposals,
            preview_project=preview,
            preview_validation={
                "counts": preview_validation.counts(),
                "ok": preview_validation.ok(),
                "findings": [f.model_dump() for f in preview_validation.findings],
            },
            trace=trace,
        )

    def apply(
        self,
        project: Project,
        proposals: list[Proposal],
        store: Optional[ProjectStore] = None,
    ) -> dict:
        """Replay approved write proposals on the real project, then validate/persist."""
        tools = EngineeringTools(project)
        applied = []
        for p in proposals:
            result = tools.execute(ToolCall(p.tool, p.arguments))
            applied.append({"tool": p.tool, "arguments": p.arguments,
                            "ok": result.ok, "data": result.data, "error": result.error})
        report = validate_project(project)
        if store is not None:
            store.save(project)
            store.record_validation(report)
        return {
            "applied": applied,
            "ok": report.ok(),
            "counts": report.counts(),
            "findings": [f.model_dump() for f in report.findings],
            "revision": project.revision,
        }


__all__ = [
    "Orchestrator",
    "AgentConfig",
    "AgentResult",
    "ExecutedCall",
    "Proposal",
    "SYSTEM_PROMPT",
]

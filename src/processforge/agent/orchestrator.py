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
from .provenance import analyze_provenance, strip_unsupported
from .tools import EngineeringTools

SYSTEM_PROMPT = (
    "You are ProcessForge's autonomous engineering agent operating a process "
    "flowsheet. The user is NOT available to answer follow-up questions, so you MUST "
    "carry out the request by calling the provided tools — never reply with a "
    "clarifying question or with prose when a tool can do the job. "
    "Use exactly the ids, values, and units given in the request: when the user "
    "names an id like 'M1', pass it as the tool's 'id' argument. "
    "Prefer read-only tools (get_project, list_equipment, run_validation, "
    "run_mass_balance) to understand state, and write tools (add_equipment, "
    "add_stream, set_stream) to make changes; writes become proposals a human "
    "engineer must approve. Never invent stream data — flows, temperatures, "
    "pressures, or compositions — that you were not given; leave unknown fields out. "
    "To fill in an UNKNOWN outlet mass flow or temperature of a node, do NOT calculate "
    "it yourself: create the outlet stream first, then call solve_energy_balance with "
    "the node's equipment id — it computes and sets the outlet from the inlets "
    "deterministically. "
    "For add_equipment only 'kind' is required. For a plant feed, pass null for "
    "'source'; for a plant product, pass null for 'target' — use JSON null, never the "
    "string \"null\". When the task is complete, stop calling tools and give a "
    "one-sentence summary of what you proposed."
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
    # Per-turn generation cap. Bounds a small local model so it emits a short tool
    # call instead of running past its context window.
    max_tokens: int = 768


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
    # Source classification for every material parameter the proposals would write.
    provenance: list[dict] = field(default_factory=list)
    # Project revision the review (proposals + provenance) was computed against. The
    # apply gate uses it to refuse replaying an approved review onto a changed project.
    base_revision: int = 0
    # Set when the provider call raised (e.g. the model server erroring mid-plan). The
    # plan stops gracefully and returns what it had rather than crashing the request.
    provider_error: Optional[str] = None


class Orchestrator:
    def __init__(self, provider: ModelProvider, config: Optional[AgentConfig] = None) -> None:
        self.provider = provider
        self.config = config or AgentConfig()

    def plan(self, request: str, project: Project) -> AgentResult:
        base_revision = project.revision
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
        provider_error: Optional[str] = None
        model = getattr(self.provider, "model", self.provider.name)
        is_lm = True

        for step in range(self.config.max_steps):
            steps += 1
            try:
                resp = self.provider.generate(
                    messages,
                    specs,
                    temperature=self.config.temperature,
                    max_tokens=self.config.max_tokens,
                )
            except Exception as exc:  # provider/model-server failure mid-plan
                # Fail safe: record it and stop with whatever was already proposed,
                # instead of crashing the whole request. Nothing has been persisted
                # (plan() is ephemeral), so a partial review is still safe to show.
                provider_error = f"{type(exc).__name__}: {exc}"
                trace.append({"step": step, "provider_error": provider_error})
                break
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

            # Preserve the assistant's tool calls in the transcript so the model can
            # see what it already did; without this some models re-issue the same call
            # in a loop. The raw wire-format tool_calls ride along on resp.raw.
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
                    write=bool(tdef and tdef.write), data=result.data, error=result.error,
                ))
                if tdef and tdef.write and result.ok:
                    proposals.append(Proposal(tool=call.name, arguments=call.arguments))
                payload = result.data if result.ok else {"error": result.error}
                messages.append(ChatMessage("tool", json.dumps(payload)[:2000], name=call.name))

        preview_validation = validate_project(preview)
        provenance = analyze_provenance(preview, request)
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
                "completeness": preview_validation.completeness.value,
                "completeness_reason": preview_validation.completeness_reason,
                "checks": [c.model_dump() for c in preview_validation.checks],
                "findings": [f.model_dump() for f in preview_validation.findings],
            },
            trace=trace,
            provenance=provenance.to_list(),
            base_revision=base_revision,
            provider_error=provider_error,
        )

    def apply(
        self,
        project: Project,
        proposals: list[Proposal],
        store: Optional[ProjectStore] = None,
        *,
        request: str = "",
        approved: Optional[list] = None,
        base_revision: Optional[int] = None,
    ) -> dict:
        """Replay approved write proposals, strip unsupported (AI-invented) values that
        the user did not approve, then validate/persist.

        ``request`` is the user's original instruction (used to classify provenance).
        ``approved`` lists ``(entity, property)`` pairs the user explicitly accepted as
        assumptions, which are kept. Flagged values not in ``approved`` are removed so
        they never enter the persisted engineering model.

        ``base_revision`` is the project revision the engineer reviewed (from
        ``plan``). If the live project has moved on, the review is stale: nothing is
        replayed or persisted, and the caller is told to re-plan against the current
        project. This stops an approved review from being applied to a different
        project state than the one that was actually inspected.
        """
        approved = approved or []
        if base_revision is not None and project.revision != base_revision:
            return {
                "applied": [],
                "stale": True,
                "expected_revision": base_revision,
                "actual_revision": project.revision,
                "provenance": [],
                "stripped": [],
                "ok": None,
                "counts": {},
                "findings": [],
                "revision": project.revision,
                "message": (
                    "Project changed since this plan was reviewed "
                    f"(reviewed revision {base_revision}, current {project.revision}). "
                    "Re-run the plan and review the proposals against the current project."
                ),
            }
        tools = EngineeringTools(project)
        applied = []
        for p in proposals:
            result = tools.execute(ToolCall(p.tool, p.arguments))
            applied.append({"tool": p.tool, "arguments": p.arguments,
                            "ok": result.ok, "data": result.data, "error": result.error})

        # Provenance gate: classify, then drop flagged values the user did not approve.
        prov = analyze_provenance(project, request, approved=approved)
        stripped = strip_unsupported(project, prov, approved=approved)
        if stripped:
            project.touch()

        report = validate_project(project)
        if store is not None:
            store.save(project)
            store.record_validation(report)
        return {
            "applied": applied,
            "stale": False,
            "provenance": prov.to_list(),
            "stripped": stripped,
            "ok": report.ok(),
            "counts": report.counts(),
            "completeness": report.completeness.value,
            "completeness_reason": report.completeness_reason,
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

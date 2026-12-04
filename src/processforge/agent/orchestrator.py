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
from ..domain.models import EquipmentKind, Project
from ..persistence.store import ProjectStore
from ..validation.engine import validate_project
from .provenance import Provenance, analyze_provenance, strip_unsupported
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
    # After the model finishes, deterministically solve any solvable outlet whose value
    # the model left unknown or set to a value that fails verification, so the scientific
    # engine — not the model's arithmetic — is the authority. Bounded (one deterministic
    # pass, no extra model inference) and transparent (recorded in ``reconciliations``;
    # the raw model trace is untouched). Set False to observe the raw-model path.
    deterministic_reconcile: bool = True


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
    # Deterministic solver reconciliations applied after the model's turn: for each
    # solvable node whose outlet the model left unknown or set to an unverified value,
    # a record of what the model had and what the deterministic solver computed instead
    # (or a transparent "unsupported" note when no deterministic tool covers it).
    reconciliations: list[dict] = field(default_factory=list)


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

        reconciliations: list[dict] = []
        if self.config.deterministic_reconcile:
            reconciliations = self._reconcile_outlets(preview, request, proposals)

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
            reconciliations=reconciliations,
        )

    # Values the engineer or user owns; never overridden by the deterministic solver.
    _AUTHORITATIVE_PROV = frozenset({Provenance.USER_PROVIDED, Provenance.ASSUMPTION})
    # Values the deterministic solver may replace: left unknown, or a model guess that
    # did not pass verification. A DERIVED_VERIFIED value already closes, so it is left.
    _RECONCILABLE_PROV = frozenset(
        {Provenance.UNKNOWN, Provenance.UNSUPPORTED_AI, Provenance.DERIVED_UNVERIFIED}
    )
    # Equipment kinds whose single-outlet sensible-heat energy balance the deterministic
    # engine actually models, so the reconciliation pass may auto-solve them. Kinds that
    # involve reaction or phase behaviour (reactor, separator) or multiple outlets
    # (splitter, separator) are deliberately excluded: the pass reports them as
    # ``"unsupported"`` rather than manufacture a physically meaningless outlet. This is
    # a safety guard on an existing capability, not a new engineering model.
    _SOLVABLE_KINDS = frozenset(
        {EquipmentKind.MIXER, EquipmentKind.TANK, EquipmentKind.HEAT_EXCHANGER,
         EquipmentKind.PUMP, EquipmentKind.VALVE, EquipmentKind.COMPRESSOR}
    )

    def _reconcile_outlets(
        self, preview: Project, request: str, proposals: list[Proposal]
    ) -> list[dict]:
        """Deterministically fix solvable outlets the model left unknown or set wrong.

        For a node the deterministic sensible-heat solver can handle — a single outlet on
        an equipment kind whose energy balance the engine actually models
        (:data:`_SOLVABLE_KINDS`) — reconcile an outlet mass flow / temperature that is
        unknown or failed verification (and that the user/engineer did not provide) by
        invoking ``solve_energy_balance`` for the authoritative value, and inject a
        ``solve_energy_balance`` proposal so apply persists it. The model's original
        value and the raw trace are untouched.

        Nodes the solver cannot handle — multiple outlets, or kinds involving reaction or
        phase behaviour the sensible-heat engine does not model (reactor, separator,
        splitter) — are reported ``"unsupported"`` rather than auto-solved, so the pass
        never manufactures a physically meaningless outlet for an unsupported
        configuration.

        This is a single, bounded, deterministic pass — no extra model inference — so it
        cannot loop or run away.
        """
        def _uv(uv) -> Optional[dict]:
            return uv.model_dump() if uv is not None else None

        prov = analyze_provenance(preview, request)
        status = {(i.entity, i.property): i.provenance for i in prov.items}
        tools = EngineeringTools(preview)
        records: list[dict] = []

        def _unresolved(outlets) -> list[str]:
            # Outlet mass flow / temperature a reviewer would expect resolved: unknown or
            # unverified, and not pinned by the user/engineer.
            return [f"{o.id}.{p}" for o in outlets for p in ("mass_flow", "temperature")
                    if status.get((o.id, p)) in self._RECONCILABLE_PROV]

        for eq in list(preview.equipment):
            outlets = preview.outlets(eq.id)
            if not outlets:
                continue

            # Guard: only auto-solve configurations the sensible-heat single-outlet
            # solver is a valid model for. Everything else is reported, never guessed.
            if eq.kind not in self._SOLVABLE_KINDS or len(outlets) != 1:
                unresolved = _unresolved(outlets)
                if unresolved:
                    if len(outlets) != 1:
                        reason = (f"node has {len(outlets)} outlets; the deterministic "
                                  "solver handles exactly one outlet (single-outlet "
                                  "sensible-heat energy balance)")
                    else:
                        reason = (f"{eq.kind.value} is not covered by the sensible-heat "
                                  "solver — it involves reaction or phase behaviour the "
                                  "deterministic engine does not model")
                    records.append({
                        "node": eq.id, "kind": eq.kind.value, "status": "unsupported",
                        "outlets": [o.id for o in outlets],
                        "reconcilable_properties": unresolved, "reason": reason,
                    })
                continue

            outlet = outlets[0]
            mass_prov = status.get((outlet.id, "mass_flow"))
            temp_prov = status.get((outlet.id, "temperature"))
            # Respect anything the user/engineer fixed on the outlet.
            if mass_prov in self._AUTHORITATIVE_PROV or temp_prov in self._AUTHORITATIVE_PROV:
                continue
            reconcilable = [p for p, pr in (("mass_flow", mass_prov), ("temperature", temp_prov))
                            if pr in self._RECONCILABLE_PROV]
            if not reconcilable:
                continue  # outlet already known and verified — nothing to do

            before = {"mass_flow": _uv(outlet.mass_flow), "temperature": _uv(outlet.temperature)}
            result = tools.execute(ToolCall("solve_energy_balance", {"equipment_id": eq.id}))
            if not result.ok:
                records.append({
                    "node": eq.id, "kind": eq.kind.value, "outlet": outlet.id,
                    "status": "unsupported", "reconcilable_properties": reconcilable,
                    "reason": result.error, "model_values": before,
                })
                continue

            updated = preview.stream_by_id(outlet.id)
            after = {"mass_flow": _uv(updated.mass_flow), "temperature": _uv(updated.temperature)}
            records.append({
                "node": eq.id, "kind": eq.kind.value, "outlet": outlet.id,
                "status": "corrected", "reconciled_properties": reconcilable,
                "model_values": before, "solver_values": after,
                "solver": result.data,
            })
            # Make the deterministic solve part of the approved proposal set so apply()
            # persists the authoritative value rather than the model's flagged one.
            if not any(p.tool == "solve_energy_balance"
                       and (p.arguments or {}).get("equipment_id") == eq.id for p in proposals):
                proposals.append(Proposal("solve_energy_balance", {"equipment_id": eq.id}))

        # Honest audit trail: a solved outlet is only truly "corrected" if it rests on
        # authorized inputs. If it was solved from a fabricated / unauthorized input the
        # provenance gate strips it on apply — annotate the record so a reviewer is not
        # misled into thinking the value will persist. (One extra deterministic pass.)
        if any(r["status"] == "corrected" for r in records):
            post = {(i.entity, i.property): i.provenance
                    for i in analyze_provenance(preview, request).items}
            for r in records:
                if r["status"] != "corrected":
                    continue
                solved = {p: post.get((r["outlet"], p)) for p in r["reconciled_properties"]}
                r["solved_provenance"] = {p: (v.value if v else None) for p, v in solved.items()}
                r["will_persist"] = all(
                    v == Provenance.DERIVED_VERIFIED for v in solved.values())
                if not r["will_persist"]:
                    r["note"] = ("solved value rests on an unauthorized/fabricated input; "
                                 "the provenance gate strips it on apply unless that input "
                                 "is approved")
        return records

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

        Apply is **atomic**: the proposals are first replayed on a disposable copy, and
        only if *every* one succeeds are they committed to the real project and
        persisted. A single failing proposal commits nothing — so a partial failure can
        never leave a partially-applied project that is then presented as fully
        accepted. The result always carries ``applied_ok`` (did every proposal apply)
        and ``persisted`` (was it saved) so a caller cannot mistake a partial failure
        for success.
        """
        approved = approved or []
        if base_revision is not None and project.revision != base_revision:
            return {
                "applied": [],
                "applied_ok": False,
                "persisted": False,
                "stale": True,
                "failed": [],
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

        # Phase 1 — replay on a disposable copy. All-or-nothing: a single failing
        # proposal must not leave the real project partially applied or persisted.
        trial = project.model_copy(deep=True)
        trial_tools = EngineeringTools(trial)
        trial_runs = []
        for p in proposals:
            r = trial_tools.execute(ToolCall(p.tool, p.arguments))
            trial_runs.append({"tool": p.tool, "arguments": p.arguments,
                               "ok": r.ok, "data": r.data, "error": r.error})
        failed = [a for a in trial_runs if not a["ok"]]
        if failed:
            first = failed[0]
            return {
                "applied": trial_runs,
                "applied_ok": False,
                "persisted": False,
                "stale": False,
                "failed": failed,
                "provenance": [],
                "stripped": [],
                "ok": None,
                "counts": {},
                "findings": [],
                "revision": project.revision,
                "message": (
                    f"{len(failed)} of {len(proposals)} approved operation(s) could not be "
                    "applied; nothing was changed or persisted. Re-plan and review against "
                    f"the current project. First failure: {first['tool']} — "
                    f"{first['error'] or 'unknown error'}"
                ),
            }

        # Phase 2 — every proposal succeeded on the trial, so commit to the real project.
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
            "applied_ok": True,
            "persisted": store is not None,
            "stale": False,
            "failed": [],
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

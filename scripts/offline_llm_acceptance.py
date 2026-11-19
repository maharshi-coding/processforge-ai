"""End-to-end offline acceptance test driven by the REAL local LLM.

Proves Priority-2 behaviour: with strict offline mode active (outbound network
blocked at the application boundary), a local Ollama model — not the rule-based
fallback — interprets engineering instructions, builds and modifies a flowsheet,
its changes go through the human approval gate, the deterministic validator stays
authoritative, and the project survives a restart while still offline. No cloud AI
request is permitted.

Skips cleanly (exit 0) if no local model is installed. Run:

    .venv/bin/python scripts/offline_llm_acceptance.py
"""

from __future__ import annotations

import socket
import sys
import tempfile
from pathlib import Path

from processforge.ai.ollama_provider import OllamaProvider
from processforge.api.service import ProcessForgeService
from processforge.calc.balances import mass_balance_around
from processforge.config import Settings
from processforge.persistence.store import ProjectStore
from processforge.security.offline import OfflineViolation, StrictOfflineGuard, host_is_local
from processforge.security.paths import Workspace

OLLAMA_HOST = "http://127.0.0.1:11434"

BLEND_REQUEST = (
    "Blend two water feeds in a mixer. Complete ALL of these steps with the tools, "
    "do not stop early: "
    "(1) add a mixer with id M1; "
    "(2) add a feed stream id F1 into M1 with mass flow 2 kg/s; "
    "(3) add a feed stream id F2 into M1 with mass flow 1 kg/s; "
    "(4) add a product stream id P1 out of M1 with mass flow 3 kg/s; "
    "(5) run the validation."
)

PRODUCT_FOLLOWUP = "Add a product stream id P1 out of M1 with mass flow 3 kg/s."


def _apply(svc, pid, proposals):
    return svc.agent_apply(pid, [{"tool": p.tool, "arguments": p.arguments} for p in proposals])


def main() -> int:
    # Availability is checked before enabling the guard; it only touches loopback.
    prov = OllamaProvider(host=OLLAMA_HOST)
    ok, detail = prov.availability()
    if not ok:
        print(f"SKIP: no local model available — {detail}")
        print("      Install Ollama and run: ollama pull qwen2.5:3b")
        return 0
    model = prov.model

    tmp = Path(tempfile.mkdtemp(prefix="pf-llm-offline-"))
    settings = Settings(home=tmp, strict_offline=True, ollama_host=OLLAMA_HOST, model=model)
    guard = StrictOfflineGuard(allowed_hosts={"127.0.0.1"})  # loopback only (local model)
    guard.enable()
    try:
        print(f"[0] strict offline ON · local model={model} · workspace={settings.workspace_root}")

        try:
            socket.getaddrinfo("api.openai.com", 443)
            print("    !! outbound cloud NOT blocked — FAIL")
            return 1
        except OfflineViolation as exc:
            print(f"[1] cloud DNS blocked: {exc}")

        svc = ProcessForgeService(store=ProjectStore(Workspace(settings.workspace_root)), settings=settings)
        proj = svc.create_project("Offline LLM blend unit")
        print(f"[2] created project {proj.id}")

        # --- build via the real local LLM ---------------------------------
        plan = svc.agent_plan(proj.id, BLEND_REQUEST)
        assert plan.provider == "ollama", f"expected the local LLM, got {plan.provider!r}"
        assert plan.is_language_model, "expected a language model, not the planner"
        print(f"[3] LOCAL LLM planned {len(plan.proposals)} action(s) "
              f"(provider={plan.provider}, model={plan.model}, is_language_model={plan.is_language_model})")
        for pr in plan.proposals:
            print(f"      - {pr.tool} {pr.arguments}")

        out = _apply(svc, proj.id, plan.proposals)
        print(f"[4] human-approved & applied -> revision {out['revision']}, findings {out['counts']}")

        built = svc.load(proj.id)
        # Small models sometimes stop a multi-part instruction early. If the product
        # stream was omitted, ask for it specifically — exactly how an engineer would
        # iterate with the assistant. The LLM is still doing the work.
        if not built.products():
            print("[4b] product stream missing — follow-up request to the local LLM")
            pf = svc.agent_plan(proj.id, PRODUCT_FOLLOWUP)
            _apply(svc, proj.id, pf.proposals)
            built = svc.load(proj.id)
        print(f"    equipment={[(e.id, e.kind.value) for e in built.equipment]}")
        print(f"    streams={[(s.id, s.source, s.target, s.mass_flow.value if s.mass_flow else None) for s in built.streams]}")
        assert built.equipment, "LLM produced no equipment"
        assert built.feeds(), "LLM produced no feed stream"
        print(f"    feeds={len(built.feeds())} products={len(built.products())}")

        node = built.equipment[0].id
        mb = mass_balance_around(built, node)
        print(f"[5] deterministic mass balance @ {node}: in={mb.total_in} out={mb.total_out} "
              f"kg/s -> balanced={mb.balanced}")

        # --- modify via the real local LLM --------------------------------
        feed = built.feeds()[0]
        plan2 = svc.agent_plan(proj.id, f"Set the temperature of stream {feed.id} to 25 degC using set_stream.")
        _apply(svc, proj.id, plan2.proposals)
        after = svc.load(proj.id)
        fs = after.stream_by_id(feed.id)
        t_k = fs.temperature.to("K") if fs and fs.temperature else None
        print(f"[6] LLM set {feed.id} temperature -> {t_k} K (target 298.15 K)")
        assert t_k is not None and abs(t_k - 298.15) < 1.0, "LLM failed to set the temperature"

        # --- deterministic engine detects an error; LLM explains it -------
        # Force a known imbalance so the authoritative engine must flag it.
        after = svc.load(proj.id)
        if after.products():
            svc.set_stream(proj.id, after.products()[0].id, {"mass_flow": {"value": 9.0, "unit": "kg/s"}})
        else:
            svc.add_stream(proj.id, {"id": "P_err", "source": node, "target": None,
                                     "mass_flow": {"value": 9.0, "unit": "kg/s"}})
        report = svc.validate(proj.id)  # the authority
        mass_errs = [
            f for f in report.findings
            if f.severity.value == "error" and ("mass_balance" in f.rule or "component_balance" in f.rule)
        ]
        print(f"[7] after a deliberate imbalance, deterministic validation = {report.counts()} "
              f"(mass-balance errors: {len(mass_errs)})")
        assert mass_errs, "deterministic engine should flag the mass imbalance"
        plan3 = svc.agent_plan(
            proj.id,
            f"Run run_validation and run_mass_balance around {node}, then explain in one "
            "or two sentences any problem you find. Do not change anything.",
        )
        print(f"[8] LLM explanation (non-authoritative prose):\n      {(plan3.final_text or '').strip()[:300]}")

        # --- restart while still offline ----------------------------------
        expected = svc.load(proj.id)
        exp_eq, exp_s = len(expected.equipment), len(expected.streams)
        svc2 = ProcessForgeService(store=ProjectStore(Workspace(settings.workspace_root)), settings=settings)
        rl = svc2.load(proj.id)
        print(f"[9] restarted offline; reloaded equipment={len(rl.equipment)} streams={len(rl.streams)} rev={rl.revision}")
        assert len(rl.equipment) == exp_eq and len(rl.streams) == exp_s

        # --- prove no cloud AI request escaped ----------------------------
        non_local = [h for h in guard.blocked if not host_is_local(h)]
        print(f"[10] blocked non-local attempts: {sorted(set(non_local))}")
        assert "api.openai.com" in guard.blocked, "cloud probe was not recorded as blocked"
        assert all(not host_is_local(h) for h in guard.blocked), "a loopback call was wrongly blocked"
        print("OFFLINE LLM ACCEPTANCE: PASS (real local model, no cloud egress)")
        return 0
    finally:
        guard.disable()


if __name__ == "__main__":
    sys.exit(main())

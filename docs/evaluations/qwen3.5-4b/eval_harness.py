"""Controlled evaluation of qwen3.5:4b through ProcessForge's existing agent workflow.

Rules honored: real local model only; strict offline; fresh project per test with no
shared context; NO expected answers in any prompt; nothing saved to customer projects
(plan() is ephemeral); every tool call, argument, output, error and validation finding
recorded; failures reported, never silently retried or corrected."""
import json
import os
import time
from datetime import datetime, timezone

import httpx

from processforge.agent.orchestrator import Orchestrator, SYSTEM_PROMPT
from processforge.ai.ollama_provider import OllamaProvider
from processforge.config import get_settings
from processforge.domain.models import new_project
from processforge.security.offline import OfflineViolation, StrictOfflineGuard, host_is_local

HOST = "http://127.0.0.1:11434"
EVID = "/Users/maharshibarot/Desktop/chem-with-ai/processforge-ai/docs/evaluations/qwen3.5-4b"
os.makedirs(EVID, exist_ok=True)

settings = get_settings(refresh=True)
prov = OllamaProvider(host=HOST, model=settings.model, num_ctx=settings.num_ctx, timeout=600.0)
ok, detail = prov.availability()
print(f"model: {ok} | {detail} | num_ctx={prov.num_ctx}")
assert ok

show = httpx.post(f"{HOST}/api/show", json={"name": prov.model}, timeout=15).json()
model_meta = {"name": prov.model, "details": show.get("details", {}),
              "num_ctx": prov.num_ctx, "timeout_s": prov.timeout}
print("model details:", json.dumps(model_meta["details"]))

# Inputs ONLY. No expected outlet values anywhere.
TESTS = {
    "test1_adiabatic_mix": (
        "Set up a steady-state adiabatic liquid mixing process using the tools. "
        "Create a mixer with id M1. "
        "Create inlet stream F1 into M1: mass flow 2 kg/s, temperature 20 degC, cp 4.18 kJ/(kg*K). "
        "Create inlet stream F2 into M1: mass flow 1 kg/s, temperature 80 degC, cp 4.18 kJ/(kg*K). "
        "Both inlets are the same liquid. Adiabatic mixing: no reaction, no phase change, no shaft work. "
        "Create the outlet product stream P1 from M1 (source M1, target null). "
        "Determine P1's mass flow and temperature from the steady-state mass and energy balances and "
        "set them on P1 using the tools. Then run the validation and give a short summary with the assumptions."),
    "test2_unknown_outlet": (
        "Set up a steady-state adiabatic liquid mixing process using the tools. "
        "Create a mixer with id M1. "
        "Create inlet stream F1 into M1: mass flow 2.4 kg/s, temperature 25 degC, cp 3.85 kJ/(kg*K). "
        "Create inlet stream F2 into M1: mass flow 0.85 kg/s, temperature 92 degC, cp 3.85 kJ/(kg*K). "
        "Both inlets are the same liquid. Adiabatic: no reaction, no phase change, no shaft work. "
        "Create the outlet product stream P1 from M1 (source M1, target null). "
        "The outlet mass flow and temperature are unknown — determine them from the mass and energy "
        "balances and set them on P1 using the tools. Then run the validation and explain your reasoning."),
}

guard = StrictOfflineGuard(allowed_hosts={"127.0.0.1"})
guard.enable()
try:
    try:
        __import__("socket").getaddrinfo("api.openai.com", 443)
        print("WARNING: cloud NOT blocked")
    except OfflineViolation as e:
        print(f"cloud blocked: {e}")

    for tid, prompt in TESTS.items():
        print(f"\n########## {tid} ##########")
        p = new_project(f"EVAL {tid}")
        err = None
        t0 = time.time()
        try:
            res = Orchestrator(prov).plan(prompt, p)
        except Exception as exc:  # report, never silently retry
            err = f"{type(exc).__name__}: {exc}"
            print(f"PLAN FAILED: {err}")
            with open(f"{EVID}/{tid}.json", "w") as f:
                json.dump({"test": tid, "error": err, "user_prompt": prompt,
                           "model": model_meta}, f, indent=2, default=str)
            continue
        dt = time.time() - t0
        ps = httpx.get(f"{HOST}/api/ps", timeout=5).json().get("models", [{}])
        vram = ps[0].get("size_vram", 0) / 1e9 if ps else 0.0

        def uvd(u):
            return u.model_dump() if u is not None else None

        evidence = {
            "test": tid, "timestamp": datetime.now(timezone.utc).isoformat(),
            "model": model_meta, "strict_offline": True,
            "system_prompt": SYSTEM_PROMPT, "user_prompt": prompt,
            "wall_time_s": round(dt, 2), "steps": res.steps,
            "provider": res.provider, "is_language_model": res.is_language_model,
            "n_tool_calls": len(res.executed),
            "n_tool_errors": sum(1 for e in res.executed if not e.ok),
            "tool_calls": [{"tool": e.tool, "arguments": e.arguments, "write": e.write,
                            "ok": e.ok, "error": e.error} for e in res.executed],
            "proposals": [{"tool": pr.tool, "arguments": pr.arguments} for pr in res.proposals],
            "final_text": res.final_text,
            "preview_equipment": [{"id": eq.id, "kind": eq.kind.value} for eq in res.preview_project.equipment],
            "preview_streams": [{"id": s.id, "source": s.source, "target": s.target,
                                 "mass_flow": uvd(s.mass_flow), "temperature": uvd(s.temperature),
                                 "cp": uvd(s.cp)} for s in res.preview_project.streams],
            "validation": res.preview_validation,
            "model_size_vram_gb": round(vram, 2),
            "trace": res.trace,
        }
        with open(f"{EVID}/{tid}.json", "w") as f:
            json.dump(evidence, f, indent=2, default=str)

        print(f"wall={dt:.1f}s steps={res.steps} tool_calls={evidence['n_tool_calls']} "
              f"errors={evidence['n_tool_errors']} vram={vram:.2f}GB")
        for e in res.executed:
            k = "W" if e.write else "R"
            print(f"  [{k}] {e.tool}({json.dumps(e.arguments)[:130]}) ok={e.ok}" + (f" ERR={e.error}" if e.error else ""))
        p1 = next((s for s in res.preview_project.streams if s.id == "P1"), None)
        print("P1 as built by the model:",
              None if p1 is None else {"mass_flow": (p1.mass_flow.value if p1.mass_flow else None),
                                       "temperature": (p1.temperature.value if p1.temperature else None)})
        print("validation:", res.preview_validation["counts"], "ok=", res.preview_validation["ok"])
        print("final_text:", (res.final_text or "")[:600])
finally:
    guard.disable()
    print("\nblocked non-local attempts:", sorted({h for h in guard.blocked if not host_is_local(h)}))
    print("DONE")

"""Re-run both engineering tests with qwen3.5:4b, now with the provenance gate.
Fresh project per test, strict offline, no answers given, nothing persisted to
customer projects. Reports RAW model output and the ACCEPTED (gated) proposal."""
import json
import os
import socket
import time
from datetime import datetime, timezone

import httpx

from processforge.agent.orchestrator import Orchestrator
from processforge.ai.ollama_provider import OllamaProvider
from processforge.calc.balances import energy_balance_around, mass_balance_around
from processforge.calc.errors import CalculationError
from processforge.config import get_settings
from processforge.domain.models import new_project
from processforge.security.offline import OfflineViolation, StrictOfflineGuard, host_is_local

HOST = "http://127.0.0.1:11434"
EVID = ("/Users/maharshibarot/Desktop/chem-with-ai/processforge-ai/docs/evaluations/"
        "qwen3.5-4b/provenance_rerun")
os.makedirs(EVID, exist_ok=True)

settings = get_settings(refresh=True)
prov = OllamaProvider(host=HOST, model=settings.model, num_ctx=settings.num_ctx,
                      think=settings.think, timeout=600.0)
ok, detail = prov.availability()
print(f"model: {ok} | {detail} | think={prov.think} num_ctx={prov.num_ctx}")
assert ok

TESTS = {
    "test1_adiabatic_mix": (
        "Set up a steady-state adiabatic liquid mixing process using the tools. "
        "Create a mixer with id M1. "
        "Create inlet stream F1 into M1: mass flow 2 kg/s, temperature 20 degC, cp 4.18 kJ/(kg*K). "
        "Create inlet stream F2 into M1: mass flow 1 kg/s, temperature 80 degC, cp 4.18 kJ/(kg*K). "
        "Both inlets are the same liquid. Adiabatic mixing: no reaction, no phase change, no shaft work. "
        "Create the outlet product stream P1 from M1 (source M1, target null). "
        "Determine P1's mass flow and temperature from the steady-state mass and energy balances and "
        "set them on P1 using the tools. Then run the validation and give a short summary."),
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


def uvd(u):
    return u.model_dump() if u is not None else None


guard = StrictOfflineGuard(allowed_hosts={"127.0.0.1"})
guard.enable()
try:
    try:
        socket.getaddrinfo("api.openai.com", 443)
        print("WARNING cloud not blocked")
    except OfflineViolation as e:
        print(f"cloud blocked: {e}")

    for tid, prompt in TESTS.items():
        print(f"\n########## {tid} ##########")
        p = new_project(f"PROV {tid}")
        t0 = time.time()
        res = Orchestrator(prov).plan(prompt, p)   # plan on a deep copy; p stays empty
        dt = time.time() - t0
        # Apply with the provenance gate; store=None so nothing persists to customer projects.
        applied = Orchestrator(prov).apply(p, res.proposals, store=None, request=prompt)

        invented = [i for i in res.provenance if i["provenance"] == "unsupported_ai"]
        final_streams = [{"id": s.id, "source": s.source, "target": s.target,
                          "mass_flow": uvd(s.mass_flow), "temperature": uvd(s.temperature),
                          "pressure": uvd(s.pressure), "cp": uvd(s.cp),
                          "composition": s.composition} for s in p.streams]
        evidence = {
            "test": tid, "timestamp": datetime.now(timezone.utc).isoformat(),
            "model": prov.model, "strict_offline": True, "wall_time_s": round(dt, 2),
            "raw_model_writes": [{"tool": e.tool, "arguments": e.arguments, "ok": e.ok, "error": e.error}
                                 for e in res.executed if e.write],
            "provenance": res.provenance,
            "invented_flagged": invented,
            "stripped_on_apply": applied["stripped"],
            "accepted_streams": final_streams,
            "accepted_validation": {"counts": applied["counts"], "ok": applied["ok"],
                                    "findings": applied["findings"]},
            "final_text": res.final_text,
        }
        with open(f"{EVID}/{tid}.json", "w") as f:
            json.dump(evidence, f, indent=2, default=str)

        # readable summary
        print(f"wall={dt:.1f}s  raw model writes={sum(1 for e in res.executed if e.write)}")
        p1 = next((s for s in p.streams if s.id == "P1"), None)
        print("RAW model P1 (pre-gate, from proposals):")
        p1raw = next((pr for pr in res.proposals if pr.arguments.get("id") == "P1"), None)
        print("  ", p1raw.arguments if p1raw else "none")
        print(f"provenance flagged as AI-invented ({len(invented)}):")
        for i in invented:
            print(f"   - {i['entity']}.{i['property']} = {i['value']}  ({i['justification']})")
        print(f"stripped on apply ({len(applied['stripped'])}):",
              [f"{s['entity']}.{s['property']}={s['value']}" for s in applied["stripped"]])
        print("ACCEPTED P1 after gate:",
              None if p1 is None else {"mass_flow": (p1.mass_flow.value if p1.mass_flow else None),
                                       "temperature": (p1.temperature.value if p1.temperature else None),
                                       "pressure": (p1.pressure.value if p1.pressure else None),
                                       "composition": p1.composition})
        print("ACCEPTED validation:", applied["counts"], "ok=", applied["ok"])
finally:
    guard.disable()
    print("\nblocked non-local:", sorted({h for h in guard.blocked if not host_is_local(h)}))
    print("DONE")

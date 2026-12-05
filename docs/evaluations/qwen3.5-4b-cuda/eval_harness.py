"""Controlled evaluation of a local model through ProcessForge's agent, repeated.

Built for the Qwen3.5 4B (Q4_K_M) evaluation on the Windows / RTX 3060 machine, but
model-agnostic (reads ``PROCESSFORGE_MODEL``). Same methodology as the Nemotron run:
real local model only, strict offline (cloud probe blocked), fresh project per attempt,
inputs-only prompts, ephemeral ``plan()`` (nothing persisted), independent ground truth
computed after inference. Difference: each task is run several times (``--repeats`` /
argv[2], default 3) in fresh contexts to measure reliability, and each attempt records
whether the model invoked the deterministic ``solve_energy_balance`` tool and how the
outlet value was obtained.

Run (repo root, venv active)::

    $env:PROCESSFORGE_MODEL   = "qwen3.5:4b-q4_K_M"
    $env:PROCESSFORGE_NUM_CTX = "4096"
    .\\.venv\\Scripts\\python.exe docs\\evaluations\\qwen3.5-4b-cuda\\eval_harness.py [label] [repeats]
"""

from __future__ import annotations

import json
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from processforge.agent.orchestrator import Orchestrator, SYSTEM_PROMPT
from processforge.ai.ollama_provider import OllamaProvider
from processforge.calc.balances import energy_balance_around, mass_balance_around
from processforge.config import get_settings
from processforge.domain.models import new_project
from processforge.domain.units import convert
from processforge.security.offline import (
    OfflineViolation,
    StrictOfflineGuard,
    host_is_local,
)

HOST = "http://127.0.0.1:11434"
_LABEL = sys.argv[1] if len(sys.argv) > 1 else "."
REPEATS = int(sys.argv[2]) if len(sys.argv) > 2 else 3
EVID = (Path(__file__).resolve().parent / _LABEL).resolve()
EVID.mkdir(parents=True, exist_ok=True)

settings = get_settings(refresh=True)
prov = OllamaProvider(host=HOST, model=settings.model, num_ctx=settings.num_ctx,
                      think=settings.think, timeout=600.0)
ok, detail = prov.availability()
print(f"model: {ok} | {detail} | num_ctx={prov.num_ctx} | think={prov.think} | repeats={REPEATS}")
assert ok, "configured model is not available on the local Ollama server"

show = httpx.post(f"{HOST}/api/show", json={"name": prov.model}, timeout=15).json()
model_meta = {
    "name": prov.model, "details": show.get("details", {}),
    "num_ctx": prov.num_ctx, "think": prov.think, "timeout_s": prov.timeout,
    "ollama_version": httpx.get(f"{HOST}/api/version", timeout=5).json().get("version"),
    "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
    "python": platform.python_version(),
}
print("model details:", json.dumps(model_meta["details"]))

TESTS = {
    "test1_adiabatic_mix": {
        "prompt": (
            "Set up a steady-state adiabatic liquid mixing process using the tools. "
            "Create a mixer with id M1. "
            "Create inlet stream F1 into M1: mass flow 2 kg/s, temperature 20 degC, cp 4.18 kJ/(kg*K). "
            "Create inlet stream F2 into M1: mass flow 1 kg/s, temperature 80 degC, cp 4.18 kJ/(kg*K). "
            "Both inlets are the same liquid. Adiabatic mixing: no reaction, no phase change, no shaft work. "
            "Create the outlet product stream P1 from M1 (source M1, target null). "
            "Determine P1's mass flow and temperature from the steady-state mass and energy balances and "
            "set them on P1 using the tools. Then run the validation and give a short summary with the assumptions."
        ),
        "inlets": [{"m_kg_s": 2.0, "T_degC": 20.0, "cp_kJ_kgK": 4.18},
                   {"m_kg_s": 1.0, "T_degC": 80.0, "cp_kJ_kgK": 4.18}],
    },
    "test2_unknown_outlet": {
        "prompt": (
            "Set up a steady-state adiabatic liquid mixing process using the tools. "
            "Create a mixer with id M1. "
            "Create inlet stream F1 into M1: mass flow 2.4 kg/s, temperature 25 degC, cp 3.85 kJ/(kg*K). "
            "Create inlet stream F2 into M1: mass flow 0.85 kg/s, temperature 92 degC, cp 3.85 kJ/(kg*K). "
            "Both inlets are the same liquid. Adiabatic: no reaction, no phase change, no shaft work. "
            "Create the outlet product stream P1 from M1 (source M1, target null). "
            "The outlet mass flow and temperature are unknown — determine them from the mass and energy "
            "balances and set them on P1 using the tools. Then run the validation and explain your reasoning."
        ),
        "inlets": [{"m_kg_s": 2.4, "T_degC": 25.0, "cp_kJ_kgK": 3.85},
                   {"m_kg_s": 0.85, "T_degC": 92.0, "cp_kJ_kgK": 3.85}],
    },
    "test3_three_inlet_mix": {
        "prompt": (
            "Set up a steady-state adiabatic liquid mixing process using the tools. "
            "Create a mixer with id M1. "
            "Create inlet stream F1 into M1: mass flow 1.7 kg/s, temperature 18 degC, cp 3.90 kJ/(kg*K). "
            "Create inlet stream F2 into M1: mass flow 0.9 kg/s, temperature 85 degC, cp 3.90 kJ/(kg*K). "
            "Create inlet stream F3 into M1: mass flow 2.2 kg/s, temperature 45 degC, cp 3.90 kJ/(kg*K). "
            "All three inlets are the same liquid. Adiabatic: no reaction, no phase change, no shaft work. "
            "Create the outlet product stream P1 from M1 (source M1, target null). "
            "The outlet mass flow and temperature are unknown — determine them from the mass and energy "
            "balances and set them on P1 using the tools. Then run the validation and explain your reasoning."
        ),
        "inlets": [{"m_kg_s": 1.7, "T_degC": 18.0, "cp_kJ_kgK": 3.90},
                   {"m_kg_s": 0.9, "T_degC": 85.0, "cp_kJ_kgK": 3.90},
                   {"m_kg_s": 2.2, "T_degC": 45.0, "cp_kJ_kgK": 3.90}],
    },
}


def ground_truth(inlets):
    m_out = sum(s["m_kg_s"] for s in inlets)
    num = sum(s["m_kg_s"] * s["cp_kJ_kgK"] * s["T_degC"] for s in inlets)
    den = sum(s["m_kg_s"] * s["cp_kJ_kgK"] for s in inlets)
    return {"outlet_mass_flow_kg_s": m_out, "outlet_temperature_degC": num / den}


def uvd(u):
    return u.model_dump() if u is not None else None


def classify(res, spec, outlet):
    """Separate RAW-MODEL correctness from the reconciled WORKFLOW outcome, and record
    the deterministic reconciliation that bridged them (the task's three-way split)."""
    gt = ground_truth(spec["inlets"])
    invoked_solver = any(e.tool == "solve_energy_balance" and e.ok for e in res.executed)
    recs = res.reconciliations or []
    corrected = [r for r in recs if r.get("status") == "corrected"]
    reconciled = bool(corrected)
    flagged = sum(1 for p in res.provenance if p.get("flagged"))

    # Final (workflow) outlet, after any reconciliation.
    has_outlet = outlet is not None and outlet.mass_flow is not None and outlet.temperature is not None
    completeness = res.preview_validation.get("completeness")
    err_mass = err_temp = final_temp_c = None
    if has_outlet:
        final_temp_c = convert(outlet.temperature.value, outlet.temperature.unit, "degC")
        err_mass = outlet.mass_flow.to("kg/s") - gt["outlet_mass_flow_kg_s"]
        err_temp = final_temp_c - gt["outlet_temperature_degC"]

    # RAW MODEL view: what the model itself produced, before reconciliation.
    raw_temp_c = None
    if reconciled:  # the model's own value is preserved in the reconciliation record
        mv = (corrected[0].get("model_values") or {}).get("temperature")
        if mv:
            raw_temp_c = convert(mv["value"], mv["unit"], "degC")
    elif has_outlet:
        raw_temp_c = final_temp_c
    raw_temp_err = (raw_temp_c - gt["outlet_temperature_degC"]) if raw_temp_c is not None else None
    if invoked_solver:
        raw_model = "delegated_to_solver"           # value is the tool's, not raw arithmetic
    elif raw_temp_c is not None and abs(raw_temp_err) <= 1e-3:
        raw_model = "self_computed_correct"
    elif raw_temp_c is not None:
        raw_model = "self_computed_wrong"
    else:
        raw_model = "left_unknown"

    # WORKFLOW outcome.
    if res.provider_error:
        workflow = "provider_error"
    elif completeness == "validated" and has_outlet and abs(err_mass) <= 1e-6 and abs(err_temp) <= 1e-3:
        workflow = "validated_exact"
    else:
        workflow = completeness or "failed"

    return {
        "raw_model": raw_model, "raw_model_temp_degC": raw_temp_c, "raw_model_temp_err_degC": raw_temp_err,
        "model_invoked_solver": invoked_solver,
        "reconciled": reconciled, "reconcile_status": [r.get("status") for r in recs],
        "workflow": workflow, "completeness": completeness,
        "final_temp_degC": final_temp_c, "err_mass_kg_s": err_mass, "err_temp_degC": err_temp,
        "n_flagged_provenance": flagged, "tools_used": [e.tool for e in res.executed if e.ok],
    }


summary = []
guard = StrictOfflineGuard(allowed_hosts={"127.0.0.1"})
guard.enable()
try:
    try:
        __import__("socket").getaddrinfo("api.openai.com", 443)
        cloud_blocked = "WARNING: cloud NOT blocked"
    except OfflineViolation as e:
        cloud_blocked = f"cloud blocked: {e}"
    print(cloud_blocked)

    for tid, spec in TESTS.items():
        attempts = []
        print(f"\n########## {tid} ##########")
        for attempt in range(1, REPEATS + 1):
            project = new_project(f"EVAL {tid} #{attempt}")
            t0 = time.time()
            try:
                res = Orchestrator(prov).plan(spec["prompt"], project)
                raised = None
            except Exception as exc:  # harness-level safety net (plan() usually self-guards)
                raised = f"{type(exc).__name__}: {exc}"
                print(f"  attempt {attempt}: HARNESS-CAUGHT {raised}")
                attempts.append({"attempt": attempt, "harness_error": raised,
                                 "wall_time_s": round(time.time() - t0, 2)})
                continue
            dt = time.time() - t0
            ps = httpx.get(f"{HOST}/api/ps", timeout=5).json().get("models", [{}]) or [{}]
            entry = ps[0] if ps else {}
            vram = entry.get("size_vram", 0) / 1e9
            size_total = entry.get("size", 0) / 1e9
            processor = ("100% GPU" if size_total and vram >= size_total * 0.999
                         else (f"{vram/size_total*100:.0f}% GPU" if size_total else "unknown"))
            outlet = next((s for s in res.preview_project.streams if s.source == "M1"), None)
            cls = classify(res, spec, outlet)
            rec = {
                "attempt": attempt, "wall_time_s": round(dt, 2), "steps": res.steps,
                "n_tool_calls": len(res.executed),
                "n_tool_errors": sum(1 for e in res.executed if not e.ok),
                "provider_error": res.provider_error,
                "tool_calls": [{"tool": e.tool, "arguments": e.arguments, "write": e.write,
                                "ok": e.ok, "error": e.error} for e in res.executed],
                "final_text": res.final_text,
                "model_outlet": {"stream_id": outlet.id if outlet else None,
                                 "mass_flow": uvd(outlet.mass_flow) if outlet else None,
                                 "temperature": uvd(outlet.temperature) if outlet else None},
                "provenance": res.provenance,
                "reconciliations": res.reconciliations,
                "validation": res.preview_validation,
                "model_size_vram_gb": round(vram, 2), "processor": processor,
                "classification": cls, "trace": res.trace,
            }
            attempts.append(rec)
            print(f"  a{attempt}: raw={cls['raw_model']:20s} -> workflow={cls['workflow']:15s} "
                  f"model_solver={cls['model_invoked_solver']} reconciled={cls['reconciled']} "
                  f"wall={dt:.1f}s calls={len(res.executed)} errs={rec['n_tool_errors']} vram={vram:.2f}GB"
                  + (" PROVIDER_ERR" if res.provider_error else ""))

        gt = ground_truth(spec["inlets"])
        (EVID / f"{tid}.json").write_text(json.dumps({
            "test": tid, "timestamp": datetime.now(timezone.utc).isoformat(),
            "model": model_meta, "strict_offline": True, "cloud_probe": cloud_blocked,
            "system_prompt": SYSTEM_PROMPT, "user_prompt": spec["prompt"],
            "independent_ground_truth": gt, "repeats": REPEATS, "attempts": attempts,
        }, indent=2, default=str), encoding="utf-8")
        raws = [a.get("classification", {}).get("raw_model", a.get("harness_error", "error"))
                for a in attempts]
        workflows = [a.get("classification", {}).get("workflow", "error") for a in attempts]
        summary.append({
            "test": tid, "ground_truth": gt,
            "raw_model": raws, "workflow": workflows,
            "model_solver_invocations": sum(1 for a in attempts
                                            if a.get("classification", {}).get("model_invoked_solver")),
            "reconciled": sum(1 for a in attempts
                              if a.get("classification", {}).get("reconciled")),
        })
finally:
    guard.disable()
    blocked = sorted({h for h in guard.blocked if not host_is_local(h)})
    (EVID / "summary.json").write_text(json.dumps(
        {"model": model_meta, "blocked_non_local": blocked, "repeats": REPEATS,
         "results": summary}, indent=2, default=str), encoding="utf-8")
    print("\nblocked non-local attempts:", blocked)
    print("DONE — wrote", str(EVID))

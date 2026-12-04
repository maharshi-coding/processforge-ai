"""Controlled evaluation of nemotron-3-nano:4b-q4_K_M through ProcessForge's agent.

Mirrors the methodology of ``docs/evaluations/qwen3.5-4b/eval_harness.py`` so the two
models are measured the same way:

* real local model only (Ollama), **strict offline** (cloud probe blocked + recorded);
* a fresh project per test, **no shared context**;
* **no expected answers** in any prompt — the model is given inputs only;
* ``Orchestrator.plan()`` is ephemeral — nothing is approved or persisted;
* every tool call, argument, output, error, the final text, the provenance
  classification, and the preview validation are recorded verbatim;
* the independent ground truth is computed **after** inference, by this harness, and is
  never shown to the model.

Run (from the repo root, with the venv active)::

    $env:PROCESSFORGE_MODEL   = "nemotron-3-nano:4b-q4_K_M"
    $env:PROCESSFORGE_NUM_CTX = "4096"
    .\\.venv\\Scripts\\python.exe -I docs\\evaluations\\nemotron-3-nano-4b\\eval_harness.py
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
from processforge.security.offline import (
    OfflineViolation,
    StrictOfflineGuard,
    host_is_local,
)

HOST = "http://127.0.0.1:11434"
# Optional run label (argv[1]) → write this run's evidence into its own subfolder so
# successive runs (raw / after a fix / with a new tool) are all preserved side by side.
_LABEL = sys.argv[1] if len(sys.argv) > 1 else "."
EVID = (Path(__file__).resolve().parent / _LABEL).resolve()
EVID.mkdir(parents=True, exist_ok=True)

settings = get_settings(refresh=True)
prov = OllamaProvider(
    host=HOST, model=settings.model, num_ctx=settings.num_ctx,
    think=settings.think, timeout=600.0,
)
ok, detail = prov.availability()
print(f"model: {ok} | {detail} | num_ctx={prov.num_ctx} | think={prov.think}")
assert ok, "configured model is not available on the local Ollama server"

show = httpx.post(f"{HOST}/api/show", json={"name": prov.model}, timeout=15).json()
model_meta = {
    "name": prov.model,
    "details": show.get("details", {}),
    "num_ctx": prov.num_ctx,
    "think": prov.think,
    "timeout_s": prov.timeout,
    "ollama_version": httpx.get(f"{HOST}/api/version", timeout=5).json().get("version"),
    "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
    "python": platform.python_version(),
}
print("model details:", json.dumps(model_meta["details"]))


# ---------------------------------------------------------------------------
# Inputs ONLY. No expected outlet values anywhere in these prompts.
# ---------------------------------------------------------------------------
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
        # inputs used ONLY for the post-hoc independent ground truth (never shown to the model)
        "inlets": [
            {"m_kg_s": 2.0, "T_degC": 20.0, "cp_kJ_kgK": 4.18},
            {"m_kg_s": 1.0, "T_degC": 80.0, "cp_kJ_kgK": 4.18},
        ],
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
        "inlets": [
            {"m_kg_s": 2.4, "T_degC": 25.0, "cp_kJ_kgK": 3.85},
            {"m_kg_s": 0.85, "T_degC": 92.0, "cp_kJ_kgK": 3.85},
        ],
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
        "inlets": [
            {"m_kg_s": 1.7, "T_degC": 18.0, "cp_kJ_kgK": 3.90},
            {"m_kg_s": 0.9, "T_degC": 85.0, "cp_kJ_kgK": 3.90},
            {"m_kg_s": 2.2, "T_degC": 45.0, "cp_kJ_kgK": 3.90},
        ],
    },
}


def ground_truth(inlets: list[dict]) -> dict:
    """Independent closed-form solution (computed by the harness, not the model).

    Adiabatic, steady state, no reaction/phase-change/shaft-work, sensible heat only:
      - overall mass balance:   m_out = Σ m_i
      - energy balance:         m_out·cp_out·(T_out) = Σ m_i·cp_i·T_i   (Tref cancels)
    With a common cp this reduces to the mass-weighted mean temperature.
    """
    m_out = sum(s["m_kg_s"] for s in inlets)
    num = sum(s["m_kg_s"] * s["cp_kJ_kgK"] * s["T_degC"] for s in inlets)
    den = sum(s["m_kg_s"] * s["cp_kJ_kgK"] for s in inlets)
    t_out = num / den
    return {"outlet_mass_flow_kg_s": m_out, "outlet_temperature_degC": t_out}


def uvd(u):
    return u.model_dump() if u is not None else None


summary_rows = []

guard = StrictOfflineGuard(allowed_hosts={"127.0.0.1"})
guard.enable()
try:
    # Prove the cloud is actually blocked (recorded as evidence).
    try:
        __import__("socket").getaddrinfo("api.openai.com", 443)
        cloud_blocked = "WARNING: cloud NOT blocked"
    except OfflineViolation as e:
        cloud_blocked = f"cloud blocked: {e}"
    print(cloud_blocked)

    for tid, spec in TESTS.items():
        prompt = spec["prompt"]
        print(f"\n########## {tid} ##########")
        project = new_project(f"EVAL {tid}")
        t0 = time.time()
        try:
            res = Orchestrator(prov).plan(prompt, project)
        except Exception as exc:  # report, never silently retry
            err = f"{type(exc).__name__}: {exc}"
            print(f"PLAN FAILED: {err}")
            (EVID / f"{tid}.json").write_text(
                json.dumps({"test": tid, "error": err, "user_prompt": prompt,
                            "model": model_meta}, indent=2, default=str),
                encoding="utf-8",
            )
            summary_rows.append({"test": tid, "error": err})
            continue
        dt = time.time() - t0

        ps = httpx.get(f"{HOST}/api/ps", timeout=5).json().get("models", [{}]) or [{}]
        entry = ps[0] if ps else {}
        vram = entry.get("size_vram", 0) / 1e9
        size_total = entry.get("size", 0) / 1e9
        processor = (
            "100% GPU" if size_total and vram >= size_total * 0.999
            else (f"{vram/size_total*100:.0f}% GPU" if size_total else "unknown")
        )

        # --- what the model actually built (the single outlet of M1) ---
        outlet = next((s for s in res.preview_project.streams if s.source == "M1"), None)
        model_outlet = {
            "stream_id": outlet.id if outlet else None,
            "mass_flow": uvd(outlet.mass_flow) if outlet else None,
            "temperature": uvd(outlet.temperature) if outlet else None,
        }

        # --- independent deterministic verification (separate from the model) ---
        gt = ground_truth(spec["inlets"])
        det = {}
        try:
            mb = mass_balance_around(res.preview_project, "M1")
            det["mass_balance"] = {"total_in": mb.total_in, "total_out": mb.total_out,
                                   "residual": mb.residual, "balanced": mb.balanced}
        except Exception as exc:  # noqa: BLE001
            det["mass_balance"] = {"error": f"{type(exc).__name__}: {exc}"}
        try:
            eb = energy_balance_around(res.preview_project, "M1", rel_tol=1e-3)
            det["energy_balance"] = {"enthalpy_in": eb.enthalpy_in, "enthalpy_out": eb.enthalpy_out,
                                     "residual": eb.residual, "relative_residual": eb.relative_residual,
                                     "balanced": eb.balanced}
        except Exception as exc:  # noqa: BLE001
            det["energy_balance"] = {"error": f"{type(exc).__name__}: {exc}"}

        # error vs independent ground truth (post-hoc only)
        err_mass = err_temp = None
        if model_outlet["mass_flow"] is not None:
            err_mass = model_outlet["mass_flow"]["value"] - gt["outlet_mass_flow_kg_s"]
        if model_outlet["temperature"] is not None:
            # compare in degC regardless of the unit the model used
            from processforge.domain.units import convert
            t_model_c = convert(model_outlet["temperature"]["value"],
                                model_outlet["temperature"]["unit"], "degC")
            err_temp = t_model_c - gt["outlet_temperature_degC"]

        evidence = {
            "test": tid,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model": model_meta,
            "strict_offline": True,
            "cloud_probe": cloud_blocked,
            "system_prompt": SYSTEM_PROMPT,
            "user_prompt": prompt,
            "wall_time_s": round(dt, 2),
            "steps": res.steps,
            "provider": res.provider,
            "is_language_model": res.is_language_model,
            "provider_error": res.provider_error,
            "n_tool_calls": len(res.executed),
            "n_tool_errors": sum(1 for e in res.executed if not e.ok),
            "tool_calls": [{"tool": e.tool, "arguments": e.arguments, "write": e.write,
                            "ok": e.ok, "error": e.error} for e in res.executed],
            "proposals": [{"tool": pr.tool, "arguments": pr.arguments} for pr in res.proposals],
            "final_text": res.final_text,
            "preview_equipment": [{"id": eq.id, "kind": eq.kind.value}
                                  for eq in res.preview_project.equipment],
            "preview_streams": [{"id": s.id, "source": s.source, "target": s.target,
                                 "mass_flow": uvd(s.mass_flow), "temperature": uvd(s.temperature),
                                 "cp": uvd(s.cp)} for s in res.preview_project.streams],
            "model_outlet": model_outlet,
            "provenance": res.provenance,
            "validation": res.preview_validation,
            "model_size_vram_gb": round(vram, 2),
            "processor": processor,
            # computed AFTER inference, by the harness, never shown to the model:
            "independent_ground_truth": gt,
            "deterministic_verification": det,
            "error_vs_ground_truth": {
                "mass_flow_kg_s": err_mass, "temperature_degC": err_temp,
            },
            "trace": res.trace,
        }
        (EVID / f"{tid}.json").write_text(
            json.dumps(evidence, indent=2, default=str), encoding="utf-8")

        print(f"wall={dt:.1f}s steps={res.steps} tool_calls={evidence['n_tool_calls']} "
              f"errors={evidence['n_tool_errors']} vram={vram:.2f}GB processor={processor}")
        for e in res.executed:
            k = "W" if e.write else "R"
            print(f"  [{k}] {e.tool}({json.dumps(e.arguments)[:120]}) ok={e.ok}"
                  + (f" ERR={e.error}" if e.error else ""))
        print(f"  model outlet : {model_outlet['mass_flow']} / {model_outlet['temperature']}")
        print(f"  ground truth : {gt['outlet_mass_flow_kg_s']} kg/s / "
              f"{gt['outlet_temperature_degC']:.4f} degC")
        print(f"  error        : mass={err_mass} temp={err_temp}")
        print(f"  validation   : {res.preview_validation['counts']} "
              f"completeness={res.preview_validation['completeness']}")
        print(f"  final_text   : {(res.final_text or '')[:300]}")

        summary_rows.append({
            "test": tid, "wall_time_s": round(dt, 2), "steps": res.steps,
            "n_tool_calls": evidence["n_tool_calls"], "n_tool_errors": evidence["n_tool_errors"],
            "vram_gb": round(vram, 2), "processor": processor,
            "model_mass": (model_outlet["mass_flow"] or {}).get("value"),
            "model_temp": model_outlet["temperature"],
            "gt_mass": gt["outlet_mass_flow_kg_s"], "gt_temp_degC": round(gt["outlet_temperature_degC"], 4),
            "err_mass": err_mass, "err_temp_degC": err_temp,
            "completeness": res.preview_validation["completeness"],
            "n_flagged_provenance": sum(1 for p in res.provenance if p.get("flagged")),
        })
finally:
    guard.disable()
    blocked = sorted({h for h in guard.blocked if not host_is_local(h)})
    print("\nblocked non-local attempts:", blocked)
    (EVID / "summary.json").write_text(
        json.dumps({"model": model_meta, "blocked_non_local": blocked,
                    "results": summary_rows}, indent=2, default=str),
        encoding="utf-8")
    print("DONE — wrote summary.json and per-test evidence to", str(EVID))

"""Live Qwen HTTP verification against the running ProcessForge FastAPI server.

Drives the ACTUAL server (qwen3.5:4b-q4_K_M on the RTX 3060) over HTTP for two fresh
temporary projects — a supported adiabatic mixer and an unsupported reactor — captures
the raw tool calls, reconciliations, provenance, validation completeness, timing and the
raw HTTP responses, and then DELETES both projects (benchmark projects are never applied
or persisted). Stdlib only (urllib) so it needs no extra dependency.

Run with the project venv python while the server is up on 127.0.0.1:8765.
"""
from __future__ import annotations

import json
import pathlib
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8765"
HERE = pathlib.Path(__file__).resolve().parent


def _req(method, path, body=None, timeout=180):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode() or "{}")


def wait_health(tries=60):
    for _ in range(tries):
        try:
            s, _b = _req("GET", "/api/health", timeout=3)
            if s == 200:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def summarize(label, req_text, plan, wall_s):
    trace_calls = [tc for step in plan.get("trace", []) for tc in step.get("tool_calls", [])]
    prov = {f'{i["entity"]}.{i["property"]}': i["provenance"] for i in plan.get("provenance", [])}
    pv = plan.get("preview_validation", {})
    return {
        "label": label,
        "request": req_text,
        "wall_seconds": round(wall_s, 2),
        "model": plan.get("model"),
        "provider": plan.get("provider"),
        "provider_error": plan.get("provider_error"),
        "final_text": plan.get("final_text"),
        "executed_tool_calls": [{"tool": e["tool"], "ok": e["ok"], "error": e["error"]}
                                for e in plan.get("executed", [])],
        "raw_model_tool_calls": trace_calls,
        "proposals": [p["tool"] for p in plan.get("proposals", [])],
        "reconciliations": plan.get("reconciliations", []),
        "provenance": prov,
        "completeness": pv.get("completeness"),
        "completeness_reason": pv.get("completeness_reason"),
        "validation_counts": pv.get("counts"),
    }


MIXER_REQ = (
    "In mixer M1, mix two inlet streams and determine the outlet. "
    "F1 is 2 kg/s at 20 degC with cp 4.18 kJ/(kg*K). "
    "F2 is 1 kg/s at 80 degC with cp 4.18 kJ/(kg*K). "
    "Add the single outlet stream P1 (a plant product); its mass flow and temperature "
    "are unknown. Steady state, adiabatic, no reaction, no phase change, no shaft work."
)
REACTOR_REQ = (
    "In reactor R1, feed F1 is 3 kg/s at 25 degC with cp 4.0 kJ/(kg*K) and undergoes an "
    "exothermic reaction that releases heat. Add the single product stream P1 (a plant "
    "product) and determine its outlet temperature from the reaction."
)


def plan_project(name, request_text):
    _s, proj = _req("POST", "/api/projects", {"name": name})
    pid = proj["id"]
    t0 = time.perf_counter()
    status, plan = _req("POST", f"/api/projects/{pid}/agent/plan", {"request": request_text})
    wall = time.perf_counter() - t0
    # NOTE: we deliberately do NOT call agent/apply — benchmark projects are never persisted.
    (HERE / f"{name}.raw.json").write_text(
        json.dumps({"http_status": status, "response": plan}, indent=2), encoding="utf-8")
    summary = summarize(name, request_text, plan, wall)
    _req("DELETE", f"/api/projects/{pid}")  # clean up the temporary project
    return summary


def main():
    if not wait_health():
        raise SystemExit("server did not become healthy on 127.0.0.1:8765")
    _s, st = _req("GET", "/api/status")
    print("active model:", st.get("active_model"), "| provider:", st.get("active_provider"),
          "| is_lm:", st.get("is_language_model"), "| strict_offline:", st.get("strict_offline"))

    results = [plan_project("live_mixer_supported", MIXER_REQ),
               plan_project("live_reactor_unsupported", REACTOR_REQ)]
    (HERE / "summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

    for r in results:
        print("\n" + "=" * 72 + f"\n{r['label']}  ({r['wall_seconds']}s, model={r['model']})\n" + "=" * 72)
        print("raw model tool calls :", [c["name"] for c in r["raw_model_tool_calls"]])
        print("executed (ok)        :", [(e["tool"], e["ok"]) for e in r["executed_tool_calls"]])
        print("proposals            :", r["proposals"])
        print("completeness         :", r["completeness"], "|", r["completeness_reason"])
        print("reconciliations      :")
        for rec in r["reconciliations"]:
            print("   ", {k: rec[k] for k in rec if k in
                          ("node", "kind", "status", "reason", "will_persist",
                           "reconciled_properties", "solver_values")})
        print("outlet provenance    :", {k: v for k, v in r["provenance"].items()
                                         if k.startswith("P1.")})


if __name__ == "__main__":
    main()

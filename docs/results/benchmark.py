"""Benchmark the local LLM agent: latency, tool-call reliability, task accuracy.

Deterministic (temperature 0). Each task runs the real Orchestrator.plan() against a
fresh or prebuilt project and is scored by an objective predicate on the resulting
flowsheet — never by trusting the model's prose.
"""
from __future__ import annotations
import json, time, statistics
import httpx
from processforge.ai.ollama_provider import OllamaProvider
from processforge.agent.orchestrator import Orchestrator
from processforge.agent.tools import EngineeringTools
from processforge.ai.provider import ToolCall
from processforge.domain.models import new_project
from processforge.calc.balances import mass_balance_around

HOST = "http://127.0.0.1:11434"
MODEL = "qwen2.5:3b"


def prebuilt_two_equipment():
    p = new_project("Prebuilt")
    t = EngineeringTools(p)
    t.execute(ToolCall("add_equipment", {"id": "P1", "kind": "pump", "name": "Pump"}))
    t.execute(ToolCall("add_equipment", {"id": "T1", "kind": "tank", "name": "Tank"}))
    return p


def prebuilt_stream():
    p = new_project("Prebuilt Stream")
    t = EngineeringTools(p)
    t.execute(ToolCall("add_equipment", {"id": "HX1", "kind": "heat_exchanger"}))
    t.execute(ToolCall("add_stream", {"id": "F1", "source": None, "target": "HX1",
                                       "mass_flow": {"value": 5, "unit": "kg/s"}}))
    t.execute(ToolCall("add_stream", {"id": "P1", "source": "HX1", "target": None,
                                       "mass_flow": {"value": 5, "unit": "kg/s"}}))
    return p


def pred_single(res):
    eq = res.preview_project.equipment
    return len(eq) == 1 and eq[0].kind.value == "pump"

def pred_blend(res):
    p = res.preview_project
    if len(p.equipment) != 1 or len(p.streams) != 3:
        return False
    feeds = [s for s in p.streams if s.source is None]
    prods = [s for s in p.streams if s.target is None]
    if len(feeds) != 2 or len(prods) != 1:
        return False
    try:
        mb = mass_balance_around(p, "M1")
        return mb.balanced
    except Exception:
        return False

def pred_set_temp(res):
    s = res.preview_project.stream_by_id("F1")
    if s is None or s.temperature is None:
        return False
    return abs(s.temperature.to("K") - 298.15) < 1.0  # 25 degC

def pred_readonly(res):
    # Should inspect (read) and not propose any writes.
    read_tools = {"get_project", "list_equipment", "run_validation", "run_mass_balance"}
    used_read = any(e.tool in read_tools for e in res.executed)
    return used_read and len(res.proposals) == 0


TASKS = [
    ("single_equipment", lambda: new_project("t1"),
     "Add a pump with id P1 named Feed Pump.", pred_single),
    ("blend_two_feeds", lambda: new_project("t2"),
     "Blend two water feeds in a mixer. Do exactly: (1) add a mixer with id M1; "
     "(2) add a feed stream id F1 into M1 with mass flow 2 kg/s; "
     "(3) add a feed stream id F2 into M1 with mass flow 1 kg/s; "
     "(4) add a product stream id P1 out of M1 with mass flow 3 kg/s; "
     "(5) run validation.", pred_blend),
    ("set_temperature", prebuilt_stream,
     "Set the temperature of stream F1 to 25 degC using set_stream.", pred_set_temp),
    ("inspect_readonly", prebuilt_two_equipment,
     "How many equipment are in the project and what are they? Use the tools to check; do not change anything.",
     pred_readonly),
]


def raw_tokens_per_s():
    payload = {"model": MODEL, "messages": [{"role": "user", "content": "Reply with: ok"}],
               "stream": False, "options": {"temperature": 0, "num_predict": 64}}
    d = httpx.post(f"{HOST}/api/chat", json=payload, timeout=60).json()
    ec, ed = d.get("eval_count", 0), d.get("eval_duration", 1) / 1e9
    return ec / ed if ed else 0.0


def main():
    prov = OllamaProvider(host=HOST, model=MODEL)
    ok, detail = prov.availability()
    assert ok, detail
    # warm the model
    prov.generate([__import__("processforge.ai.provider", fromlist=["ChatMessage"]).ChatMessage("user", "ok")],
                  max_tokens=8)

    rows = []
    all_calls = 0
    all_ok = 0
    for name, make, request, pred in TASKS:
        project = make()
        t0 = time.time()
        res = Orchestrator(prov).plan(request, project)
        dt = time.time() - t0
        n_calls = len(res.executed)
        n_ok = sum(1 for e in res.executed if e.ok)
        all_calls += n_calls
        all_ok += n_ok
        success = bool(pred(res))
        rows.append({"task": name, "wall_s": round(dt, 2), "steps": res.steps,
                     "tool_calls": n_calls, "tool_ok": n_ok,
                     "task_success": success})
        print(f"{name:18s} wall={dt:5.1f}s steps={res.steps} "
              f"tool_calls={n_calls} ok={n_ok} -> success={success}")

    tps = raw_tokens_per_s()
    ps = httpx.get(f"{HOST}/api/ps", timeout=5).json().get("models", [{}])
    vram = ps[0].get("size_vram", 0) / 1e9 if ps else 0

    summary = {
        "model": MODEL, "host": HOST,
        "tasks": rows,
        "task_success_rate": round(sum(r["task_success"] for r in rows) / len(rows), 3),
        "tool_call_success_rate": round(all_ok / all_calls, 3) if all_calls else None,
        "mean_wall_s": round(statistics.mean(r["wall_s"] for r in rows), 2),
        "tokens_per_s_generation": round(tps, 1),
        "model_resident_gb": round(vram, 2),
    }
    print("\nSUMMARY:", json.dumps(summary, indent=2))
    with open("/private/tmp/claude-501/-Users-maharshibarot--claude-spares-spare-LPJprA/"
              "672dd512-b13d-427c-bee7-f1f923bf057f/scratchpad/benchmark_result.json", "w") as f:
        json.dump(summary, f, indent=2)


if __name__ == "__main__":
    main()

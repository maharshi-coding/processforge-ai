"""Live document-intelligence agent verification with real local Qwen.

Builds a synthetic project in a temp workspace, then drives the DocumentAgent with
the real `qwen3.5:4b-q4_K_M` model on Ollama to plan "add a standby pump P-101B
alongside P-101A". Captures the raw tool-call trace, the proposed change set, the
reported missing information, the consistency report, and wall time. The benchmark
is **plan only** — the change set is NOT applied/persisted (apply is a separate,
confirmed, engineer-approved step).

Usage::

    .\\.venv\\Scripts\\python.exe docs\\evaluations\\qwen3.5-4b-cuda\\doc_agent_live\\run_doc_agent.py
"""

from __future__ import annotations

import dataclasses
import json
import time
import tempfile
from pathlib import Path

from processforge.ai.ollama_provider import OllamaProvider
from processforge.docintel.agent import DocAgentConfig, DocumentAgent, DocumentSession
from processforge.docintel.samples import build_sample_pid, build_sample_registers
from processforge.security.paths import Workspace

HERE = Path(__file__).resolve().parent
REQUEST = (
    "Add a standby pump P-101B alongside the existing duty pump P-101A. "
    "Replicate the appropriate drawing symbol and equipment-register entry, check "
    "whether the necessary electrical information is available, and show the complete "
    "proposed changes before applying them. Do not apply anything."
)


def main() -> int:
    provider = OllamaProvider(model="qwen3.5:4b-q4_K_M", num_ctx=4096, think=False, timeout=240.0)
    ok, detail = provider.availability()
    print(f"provider: {detail}")
    if not ok:
        print("Ollama/model not available; aborting live run.")
        return 2

    ws_dir = Path(tempfile.mkdtemp(prefix="pf_docagent_"))
    ws = Workspace(ws_dir)
    build_sample_pid(ws.root / "unit.dxf")
    build_sample_registers(ws.root / "regs.xlsx")
    session = DocumentSession.from_documents(ws, ["unit.dxf", "regs.xlsx"], name="live")

    agent = DocumentAgent(provider, DocAgentConfig(max_steps=6, max_tool_calls=16))
    t0 = time.perf_counter()
    res = agent.plan(REQUEST, session)
    wall = time.perf_counter() - t0

    cs = res.change_set
    record = {
        "request": REQUEST,
        "provider": res.provider,
        "model": res.model,
        "is_language_model": res.is_language_model,
        "wall_seconds": round(wall, 2),
        "steps": res.steps,
        "provider_error": res.provider_error,
        "final_text": res.final_text,
        "executed": [
            {"tool": e.tool, "ok": e.ok, "write": e.write, "error": e.error}
            for e in res.executed
        ],
        "trace": res.trace,
        "change_set": cs.model_dump(mode="json") if cs is not None else None,
        "missing_inputs": res.missing_inputs,
        "consistency": res.consistency,
        "applied": False,
        "note": "plan only; the change set was NOT applied or persisted",
    }
    (HERE / "doc_agent_live.raw.json").write_text(json.dumps(record, indent=2), encoding="utf-8")

    print(f"\nmodel={res.model} is_language_model={res.is_language_model} "
          f"steps={res.steps} wall={wall:.1f}s")
    print("tool calls:", ", ".join(f"{e.tool}{'' if e.ok else '!'}" for e in res.executed) or "(none)")
    if cs is not None:
        print("proposed operations:", [o.kind for o in cs.operations])
        print("affected entities:", cs.affected_entities)
        for a in cs.assumptions:
            print("  assumption:", a)
        for m in cs.missing_inputs:
            print("  MISSING (not invented):", m)
    else:
        print("no change set proposed")
    print("consistency completeness:", res.consistency.get("completeness"))
    print(f"\nraw saved: {HERE / 'doc_agent_live.raw.json'}")
    print(f"temp workspace (not committed): {ws.root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

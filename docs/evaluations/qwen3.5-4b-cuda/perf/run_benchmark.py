"""Document-intelligence performance benchmark (RTX 3060, local).

Measures the real timing of each pipeline stage on synthetic fixtures (median of
N repetitions), captures Python peak memory for the deterministic pipeline, and —
if Ollama is reachable — one live Qwen document-agent plan latency plus a GPU VRAM
snapshot. Writes results to perf.raw.json and prints a summary.

Usage::

    .\\.venv\\Scripts\\python.exe docs\\evaluations\\qwen3.5-4b-cuda\\perf\\run_benchmark.py
"""

from __future__ import annotations

import json
import shutil
import statistics
import subprocess
import tempfile
import time
import tracemalloc
from pathlib import Path

from processforge.docintel.connectivity import recover_connectivity
from processforge.docintel.consistency import run_consistency_checks
from processforge.docintel.editing.changeset import apply_change_set, plan_add_standby_pump
from processforge.docintel.importers import import_document
from processforge.docintel.link import build_linked_model
from processforge.docintel.preview import preview_change_set, render_dxf_svg
from processforge.docintel.samples import (
    build_sample_connected_pid,
    build_sample_equipment_csv,
    build_sample_registers,
    build_sample_tag_pdf,
)
from processforge.security.paths import Workspace

HERE = Path(__file__).resolve().parent


def timed(fn, reps=7):
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    return {"median_ms": round(statistics.median(ts) * 1000, 2),
            "min_ms": round(min(ts) * 1000, 2), "reps": reps}


def _nvidia_smi():
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu",
             "--format=csv,noheader"], capture_output=True, text=True, timeout=10)
        return out.stdout.strip()
    except Exception as exc:  # noqa: BLE001
        return f"nvidia-smi unavailable: {exc}"


def _ollama_ps():
    try:
        out = subprocess.run(["ollama", "ps"], capture_output=True, text=True, timeout=10)
        return out.stdout.strip()
    except Exception as exc:  # noqa: BLE001
        return f"ollama ps unavailable: {exc}"


def main() -> int:
    ws = Workspace(Path(tempfile.mkdtemp(prefix="pf_perf_")))
    build_sample_connected_pid(ws.root / "c.dxf")
    build_sample_registers(ws.root / "regs.xlsx")
    build_sample_equipment_csv(ws.root / "eq.csv")
    build_sample_tag_pdf(ws.root / "doc.pdf")

    results: dict = {}
    tracemalloc.start()

    results["dxf_import"] = timed(lambda: import_document(ws, "c.dxf"))
    results["xlsx_import"] = timed(lambda: import_document(ws, "regs.xlsx"))
    results["csv_import"] = timed(lambda: import_document(ws, "eq.csv"))
    results["pdf_import"] = timed(lambda: import_document(ws, "doc.pdf"))

    dxf_res = import_document(ws, "c.dxf")
    xlsx_res = import_document(ws, "regs.xlsx")
    results["link_relationships"] = timed(lambda: build_linked_model("b", [dxf_res, xlsx_res]))

    model, links = build_linked_model("b", [dxf_res, xlsx_res])
    results["consistency"] = timed(lambda: run_consistency_checks(model, links.unresolved))
    results["connectivity_recovery"] = timed(lambda: recover_connectivity(ws, "c.dxf"))
    results["dxf_to_svg"] = timed(lambda: render_dxf_svg(ws, "c.dxf"))
    results["change_planning"] = timed(
        lambda: plan_add_standby_pump(ws, model, source_pump_tag="P-101A",
                                      new_tag="P-101B", drawing_relpath="c.dxf"))

    cs = plan_add_standby_pump(ws, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="c.dxf")
    results["visual_diff_preview"] = timed(lambda: preview_change_set(ws, cs), reps=5)

    # Proposal application: fresh copy per rep (apply writes outputs).
    def _apply_once():
        aws = Workspace(Path(tempfile.mkdtemp(prefix="pf_apply_")))
        for f in ("c.dxf", "regs.xlsx"):
            shutil.copyfile(ws.root / f, aws.root / f)
        acs = plan_add_standby_pump(aws, build_linked_model("a", [
            import_document(aws, "c.dxf"), import_document(aws, "regs.xlsx")])[0],
            source_pump_tag="P-101A", new_tag="P-101B", drawing_relpath="c.dxf")
        apply_change_set(aws, acs)
        shutil.rmtree(aws.root, ignore_errors=True)
    results["apply_change_set"] = timed(_apply_once, reps=3)

    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    results["python_peak_mib"] = round(peak / (1024 * 1024), 1)

    # Live Qwen latency (optional).
    qwen: dict = {"available": False}
    try:
        from processforge.ai.ollama_provider import OllamaProvider
        from processforge.docintel.agent import DocumentAgent, DocumentSession
        provider = OllamaProvider(model="qwen3.5:4b-q4_K_M", num_ctx=4096, think=False, timeout=240.0)
        ok, detail = provider.availability()
        qwen["detail"] = detail
        if ok:
            session = DocumentSession.from_documents(ws, ["c.dxf", "regs.xlsx"], name="perf")
            t0 = time.perf_counter()
            res = DocumentAgent(provider).plan(
                "Add a standby pump P-101B alongside P-101A. Do not apply.", session)
            qwen = {"available": True, "model": res.model, "wall_seconds": round(time.perf_counter() - t0, 2),
                    "steps": res.steps, "proposed": res.change_set is not None, "detail": detail}
    except Exception as exc:  # noqa: BLE001
        qwen = {"available": False, "error": str(exc)}

    record = {"deterministic_ms": results, "qwen": qwen,
              "gpu": _nvidia_smi(), "ollama_ps": _ollama_ps()}
    (HERE / "perf.raw.json").write_text(json.dumps(record, indent=2), encoding="utf-8")

    print("Deterministic pipeline (median ms):")
    for k, v in results.items():
        if isinstance(v, dict):
            print(f"  {k:24} {v['median_ms']:>8} ms")
        else:
            print(f"  {k:24} {v}")
    print(f"\nQwen: {qwen}")
    print(f"GPU: {record['gpu']}")
    print(f"\nraw saved: {HERE / 'perf.raw.json'}")
    shutil.rmtree(ws.root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

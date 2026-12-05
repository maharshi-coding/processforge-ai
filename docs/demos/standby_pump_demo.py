"""Standby-pump demonstration (deterministic, offline).

Builds a small synthetic engineering project (a P&ID DXF + equipment/motor/line
registers), then runs the document-intelligence workflow end to end:

    import  ->  link/canonicalize  ->  consistency (before)
            ->  plan "add standby pump P-101B alongside P-101A"
            ->  apply the change set atomically
            ->  re-open the exported DXF + XLSX and re-check consistency (after)

No language model is used here: every step is deterministic. The AI agent would
plan the same change set and present it for approval; this script shows the tools
and artifacts the agent coordinates.

Usage (from the repo root, with the venv Python)::

    .\\.venv\\Scripts\\python.exe docs\\demos\\standby_pump_demo.py [OUTPUT_DIR]

If OUTPUT_DIR is omitted a temporary directory is created and printed.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from processforge.docintel.consistency import run_consistency_checks
from processforge.docintel.editing import apply_change_set, plan_add_standby_pump
from processforge.docintel.importers import import_document
from processforge.docintel.link import build_linked_model
from processforge.docintel.samples import build_sample_pid, build_sample_registers
from processforge.security.paths import Workspace


def _print_report(title, report) -> None:
    print(f"  {title}: completeness={report.completeness.value}")
    for c in report.checks:
        print(f"    - [{c.status.value:7}] {c.title}")
    for f in report.findings:
        print(f"    ! ({f.severity.value}) {f.title}")


def main(argv: list[str]) -> int:
    out_dir = Path(argv[1]) if len(argv) > 1 else Path(tempfile.mkdtemp(prefix="processforge_standby_"))
    ws = Workspace(out_dir)
    print(f"workspace: {ws.root}\n")

    build_sample_pid(ws.root / "unit.dxf")
    build_sample_registers(ws.root / "regs.xlsx")

    model, links = build_linked_model("demo", [
        import_document(ws, "unit.dxf"),
        import_document(ws, "regs.xlsx"),
    ])
    print(f"imported {len(model.documents)} documents, {len(model.entities)} entities, "
          f"{len(model.relationships)} relationships")
    print("consistency BEFORE:")
    _print_report("before", run_consistency_checks(model, links.unresolved))

    print("\nplanning: add standby pump P-101B alongside P-101A ...")
    cs = plan_add_standby_pump(ws, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf")
    print(f"  change set: {cs.title}")
    for op in cs.operations:
        print(f"    op: {op.kind} -> {op.output_relpath} :: {op.description}")
    for a in cs.assumptions:
        print(f"    assumption: {a}")
    for m in cs.missing_inputs:
        print(f"    MISSING (not invented): {m}")

    print("\napplying change set ...")
    res = apply_change_set(ws, cs)
    print(f"  applied_ok={res.applied_ok} stale={res.stale} outputs={res.outputs}")
    if not res.applied_ok:
        print(f"  message: {res.message}")
        return 1

    model2, links2 = build_linked_model("rev", [
        import_document(ws, "proposed/unit_rev.dxf"),
        import_document(ws, "proposed/regs_rev.xlsx"),
    ])
    print("\nconsistency AFTER (on the exported, re-opened artifacts):")
    _print_report("after", run_consistency_checks(model2, links2.unresolved))

    print(f"\nartifacts written under: {ws.root}")
    print("  original (untouched): unit.dxf, regs.xlsx")
    print("  proposed revisions:   proposed/unit_rev.dxf, proposed/regs_rev.xlsx")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

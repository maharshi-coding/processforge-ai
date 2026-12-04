"""ProcessForge command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional
from urllib.parse import urlparse

from .config import get_settings
from .demo import build_demo_project
from .diagnostics import preflight
from .security.offline import StrictOfflineGuard


def _maybe_offline_guard(settings) -> Optional[StrictOfflineGuard]:
    if not settings.strict_offline:
        return None
    allowed = set()
    host = urlparse(settings.ollama_host).hostname
    if host:
        allowed.add(host)
    guard = StrictOfflineGuard(allowed_hosts=allowed)
    guard.enable()
    return guard


def _print(obj: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, indent=2, default=str))


def cmd_preflight(args) -> int:
    settings = get_settings(refresh=True)
    report = preflight(settings)
    if args.json:
        _print(report, True)
    else:
        print(f"ProcessForge preflight — {'READY' if report['ok'] else 'NOT READY'}")
        print(f"  workspace : {report['workspace_root']}")
        print(f"  strict offline: {report['strict_offline']}  allow cloud: {report['allow_cloud']}")
        for c in report["checks"]:
            flag = "ok " if c["ok"] else "FAIL"
            req = "required" if c["required"] else "optional"
            print(f"  [{flag}] ({req}) {c['name']}: {c['detail']}")
    return 0 if report["ok"] else 1


def cmd_status(args) -> int:
    from .api.service import ProcessForgeService

    guard = _maybe_offline_guard(get_settings(refresh=True))
    try:
        status = ProcessForgeService().status()
    finally:
        if guard:
            guard.disable()
    if args.json:
        _print(status, True)
    else:
        print(f"Active provider : {status['active_provider']} ({status['active_model']})")
        print(f"Language model  : {status['is_language_model']}")
        print(f"Detail          : {status['provider_detail']}")
        print(f"Strict offline  : {status['strict_offline']}  | preflight ok: {status['preflight_ok']}")
    return 0


def cmd_demo(args) -> int:
    from .validation.engine import validate_project
    from .calc.balances import mass_balance_around, energy_balance_around

    project = build_demo_project()
    report = validate_project(project)
    mb = mass_balance_around(project, "M1")
    eb = energy_balance_around(project, "M1", rel_tol=1e-3)

    if args.save:
        from .api.service import ProcessForgeService

        ProcessForgeService().store.save(project)

    if args.json:
        _print({
            "project": project.model_dump(mode="json"),
            "validation": report.model_dump(mode="json"),
            "mass_balance": mb.model_dump(),
            "energy_balance": eb.model_dump(),
        }, True)
    else:
        print(f"Demo project: {project.name} (id {project.id})")
        print(f"  equipment={len(project.equipment)} streams={len(project.streams)}")
        print(f"  mass balance @ M1 : in={mb.total_in} out={mb.total_out} kg/s -> balanced={mb.balanced}")
        print(f"  energy balance @ M1: in={eb.enthalpy_in:.1f}W out={eb.enthalpy_out:.1f}W -> balanced={eb.balanced}")
        print(f"  validation: {report.counts()}  ok={report.ok()}")
        for f in report.findings:
            print(f"    [{f.severity.value}] {f.rule}: {f.title}")
        if args.save:
            print("  saved to workspace.")
    return 0 if report.ok() else 2


def cmd_projects(args) -> int:
    from .api.service import ProcessForgeService

    rows = ProcessForgeService().list_projects()
    if args.json:
        _print({"projects": rows}, True)
    else:
        if not rows:
            print("(no projects)")
        for r in rows:
            print(f"  {r['id']}  rev {r['revision']:>3}  {r['name']}")
    return 0


def cmd_validate(args) -> int:
    from .api.service import ProcessForgeService, ServiceError

    try:
        report = ProcessForgeService().validate(args.project_id)
    except ServiceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        _print(report.model_dump(mode="json"), True)
    else:
        print(f"Validation of {args.project_id}: {report.counts()}  ok={report.ok()}")
        for f in report.findings:
            print(f"  [{f.severity.value}] {f.entity}: {f.title} — {f.explanation}")
    return 0 if report.ok() else 2


def cmd_setup(args) -> int:
    """Guided first-run: check hardware, Ollama, the model, and offline readiness."""
    import platform
    import shutil
    import subprocess

    from .ai.ollama_provider import OllamaProvider

    settings = get_settings(refresh=True)
    print("ProcessForge AI — first-run setup\n")
    print(f"  platform : {platform.system()} {platform.machine()} · Python {platform.python_version()}")
    print(f"  workspace: {settings.workspace_root}")
    print(f"  model    : {settings.model}  (host {settings.ollama_host})")

    ollama = shutil.which("ollama")
    print(f"  ollama   : {'found at ' + ollama if ollama else 'NOT installed'}")
    if not ollama:
        print("    → Install a local model runtime: https://ollama.com")
        print("      macOS: brew install ollama   then:  ollama serve")

    prov = OllamaProvider(host=settings.ollama_host, model=settings.model)
    ok, detail = prov.availability()
    print(f"  local AI : {detail}")
    if ollama and not ok and "not pulled" in detail and not settings.strict_offline:
        if args.pull:
            print(f"    pulling {settings.model} (first time downloads ~2 GB)…")
            try:
                subprocess.run([ollama, "pull", settings.model], check=False)
            except OSError as exc:
                print(f"    pull failed: {exc}")
            ok, detail = prov.availability()
            print(f"    after pull: {detail}")
        else:
            print(f"    → run:  ollama pull {settings.model}   (or re-run: processforge setup --pull)")
    elif ollama and not ok and "not reachable" in detail:
        print("    → start the model server:  ollama serve   (then re-run setup)")

    report = preflight(settings)
    print(f"\n  offline readiness: {'READY' if report['ok'] else 'NOT READY'}")
    for c in report["checks"]:
        flag = "ok  " if c["ok"] else ("FAIL" if c["required"] else "warn")
        print(f"    [{flag}] {c['name']}: {c['detail']}")

    print("\nNext steps:")
    print("  1. Start the workspace:   processforge serve")
    print("  2. Open in your browser:  http://127.0.0.1:8765")
    print("  3. (Optional) strict offline:  PROCESSFORGE_STRICT_OFFLINE=1 processforge serve")
    if not args.json:
        return 0 if report["ok"] else 1
    _print({"ready": report["ok"], "ollama": bool(ollama), "local_ai_ok": ok,
            "detail": detail, "model": settings.model}, True)
    return 0 if report["ok"] else 1


def cmd_export(args) -> int:
    from .api.service import ProcessForgeService, ServiceError

    svc = ProcessForgeService()
    binary = args.format == "pdf"
    try:
        if args.format == "streams-csv":
            data = svc.export_streams_csv(args.project_id)
        elif args.format == "equipment-csv":
            data = svc.export_equipment_csv(args.project_id)
        elif args.format == "svg":
            data = svc.export_flowsheet_svg(args.project_id)
        elif args.format == "json":
            data = svc.export_json(args.project_id)
        else:  # pdf
            data = svc.export_report_pdf(args.project_id)
    except ServiceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.out:
        if binary:
            with open(args.out, "wb") as fh:
                fh.write(data)
        else:
            # UTF-8 + no newline translation: engineering exports can contain non-ASCII
            # (degree signs, Greek symbols) and the platform default on Windows (cp1252)
            # would raise or corrupt them. newline="" keeps the CLI file byte-identical
            # to the HTTP/browser download, which sends the string unchanged.
            with open(args.out, "w", encoding="utf-8", newline="") as fh:
                fh.write(data)
        print(f"wrote {args.format} -> {args.out}")
    elif binary:
        print("error: --out is required for pdf output", file=sys.stderr)
        return 1
    else:
        sys.stdout.write(data)
    return 0


def cmd_import(args) -> int:
    from .api.service import ProcessForgeService, ServiceError

    try:
        text = open(args.file, encoding="utf-8").read()
    except OSError as exc:
        print(f"error: cannot read {args.file}: {exc}", file=sys.stderr)
        return 1
    try:
        project = ProcessForgeService().import_json(text)
    except ServiceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"imported '{project.name}' as {project.id} "
          f"(equipment={len(project.equipment)}, streams={len(project.streams)})")
    return 0


def cmd_serve(args) -> int:
    import uvicorn

    from .api.app import create_app

    settings = get_settings(refresh=True)
    host = args.host or settings.server_host
    port = args.port or settings.server_port
    guard = _maybe_offline_guard(settings)
    mode = "STRICT OFFLINE" if guard else "online-capable"
    print(f"ProcessForge AI serving on http://{host}:{port}  [{mode}]")
    print("  (bound to loopback; press Ctrl+C to stop)")
    try:
        uvicorn.run(create_app(), host=host, port=port, log_level="info")
    finally:
        if guard:
            guard.disable()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="processforge", description="ProcessForge AI")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_json(p):
        p.add_argument("--json", action="store_true", help="emit JSON")

    p = sub.add_parser("setup", help="guided first-run check (hardware, model, readiness)")
    p.add_argument("--pull", action="store_true", help="pull the configured model if missing")
    add_json(p)
    p.set_defaults(func=cmd_setup)

    p = sub.add_parser("preflight", help="offline readiness check")
    add_json(p)
    p.set_defaults(func=cmd_preflight)

    p = sub.add_parser("status", help="show active AI provider and offline status")
    add_json(p)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("demo", help="build + validate the bundled demo project")
    p.add_argument("--save", action="store_true", help="save the demo into the workspace")
    add_json(p)
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("projects", help="list saved projects")
    add_json(p)
    p.set_defaults(func=cmd_projects)

    p = sub.add_parser("validate", help="validate a saved project by id")
    p.add_argument("project_id")
    add_json(p)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("export", help="export a project as csv/svg/pdf/json")
    p.add_argument("project_id")
    p.add_argument("--format", required=True,
                   choices=["streams-csv", "equipment-csv", "svg", "pdf", "json"])
    p.add_argument("--out", default=None, help="output file (stdout for text formats if omitted)")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("import", help="import a project from a JSON file")
    p.add_argument("file", help="path to a project JSON file")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("serve", help="run the local web app (loopback)")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    p.set_defaults(func=cmd_serve)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

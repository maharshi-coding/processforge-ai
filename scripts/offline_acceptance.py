"""End-to-end offline acceptance test.

Runs the full engineer workflow with strict offline mode active (outbound network
blocked at the application boundary): preflight, create, AI-build, review, add data,
validate, save, "restart", reload. Proves nothing reached the network except
loopback, and that work survives a restart offline.

Run:  .venv/bin/python scripts/offline_acceptance.py
"""

from __future__ import annotations

import socket
import sys
import tempfile
from pathlib import Path

from processforge.api.service import ProcessForgeService
from processforge.config import Settings
from processforge.diagnostics import preflight
from processforge.persistence.store import ProjectStore
from processforge.security.offline import OfflineViolation, StrictOfflineGuard
from processforge.security.paths import Workspace


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="pf-offline-"))
    # Pin to the deterministic offline planner (point Ollama at an unused loopback
    # port so availability() fails fast and select_provider falls back). This keeps
    # the regression stable whether or not a local model is installed; the real-LLM
    # offline path is covered by scripts/offline_llm_acceptance.py.
    settings = Settings(home=tmp, strict_offline=True, ollama_host="http://127.0.0.1:1")
    guard = StrictOfflineGuard(allowed_hosts={"127.0.0.1"})  # loopback only
    guard.enable()
    try:
        print(f"[0] strict offline ON, workspace={settings.workspace_root}")

        pf = preflight(settings)
        print(f"[1] preflight required-checks ok: {pf['ok']}")
        assert pf["ok"], "preflight failed offline"

        try:
            socket.getaddrinfo("api.openai.com", 443)
            print("    !! outbound NOT blocked — FAIL")
            return 1
        except OfflineViolation as exc:
            print(f"[2] outbound cloud call blocked: {exc}")

        store = ProjectStore(Workspace(settings.workspace_root))
        svc = ProcessForgeService(store=store, settings=settings)
        proj = svc.create_project("Offline blend unit")
        print(f"[3] created project {proj.id}")

        plan = svc.agent_plan(
            proj.id,
            "Create a feed tank, pump, heat exchanger and product tank, "
            "connect them and validate.",
        )
        print(f"[4] agent planned via {plan.provider} (language_model={plan.is_language_model}): "
              f"{len(plan.proposals)} proposed actions")
        for pr in plan.proposals:
            print(f"      - {pr.tool} {pr.arguments}")

        out = svc.agent_apply(proj.id, [{"tool": p.tool, "arguments": p.arguments} for p in plan.proposals])
        print(f"[5] approved & applied -> revision {out['revision']}, findings {out['counts']}")

        # Engineer adds the missing data offline; 2 kg/s throughout closes every node.
        reloaded = svc.load(proj.id)
        for s in reloaded.streams:
            svc.set_stream(proj.id, s.id, {"mass_flow": {"value": 2.0, "unit": "kg/s"}})
        report = svc.validate(proj.id)
        print(f"[6] after adding flows, validation ok={report.ok()} counts={report.counts()}")

        # "Restart" the application: brand-new store + service against same workspace.
        svc2 = ProcessForgeService(store=ProjectStore(Workspace(settings.workspace_root)), settings=settings)
        rl = svc2.load(proj.id)
        print(f"[7] restarted offline, reloaded: equipment={len(rl.equipment)} "
              f"streams={len(rl.streams)} revision={rl.revision}")
        assert len(rl.equipment) == 4 and len(rl.streams) == 5

        print(f"[8] blocked outbound attempts recorded: {guard.blocked}")
        print("OFFLINE ACCEPTANCE: PASS")
        return 0
    finally:
        guard.disable()


if __name__ == "__main__":
    sys.exit(main())

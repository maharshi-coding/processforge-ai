"""Offline readiness / preflight diagnostics.

Run before disconnecting from the network to confirm everything needed for offline
work is present. Required checks (dependencies, writable workspace) gate overall
readiness; AI checks are optional because ProcessForge runs without a model.
"""

from __future__ import annotations

import importlib
from dataclasses import asdict, dataclass
from typing import Optional

from .ai.ollama_provider import OllamaProvider
from .config import Settings, get_settings


@dataclass
class Check:
    name: str
    ok: bool
    required: bool
    detail: str


def preflight(settings: Optional[Settings] = None) -> dict:
    settings = settings or get_settings()
    checks: list[Check] = []

    # Required: core dependencies import.
    for mod in ("pydantic", "pint", "numpy", "fastapi", "httpx"):
        try:
            importlib.import_module(mod)
            checks.append(Check(f"dependency:{mod}", True, True, "import ok"))
        except Exception as exc:  # pragma: no cover - environment dependent
            checks.append(Check(f"dependency:{mod}", False, True, f"import failed: {exc}"))

    # Required: workspace writable.
    try:
        root = settings.workspace_root
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(Check("workspace_writable", True, True, f"{root} writable"))
    except Exception as exc:
        checks.append(Check("workspace_writable", False, True, f"{settings.workspace_root}: {exc}"))

    # Optional: local AI runtime + model.
    ok, detail = OllamaProvider(host=settings.ollama_host, model=settings.model).availability()
    checks.append(Check("ai_local_model", ok, False, detail))
    if not ok:
        checks.append(Check(
            "ai_fallback", True, False,
            "Offline rule-based planner available (deterministic; not a language model)",
        ))

    required_ok = all(c.ok for c in checks if c.required)
    return {
        "ok": required_ok,
        "strict_offline": settings.strict_offline,
        "allow_cloud": settings.allow_cloud,
        "ollama_host": settings.ollama_host,
        "model": settings.model,
        "workspace_root": str(settings.workspace_root),
        "checks": [asdict(c) for c in checks],
    }


__all__ = ["preflight", "Check"]

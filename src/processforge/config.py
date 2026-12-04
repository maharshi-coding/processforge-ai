"""Runtime settings, resolved from environment with safe local-first defaults.

No secret is ever hardcoded. Cloud providers are disabled unless explicitly turned
on. Strict offline mode defaults to *off* but, when on, fails closed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _default_home() -> Path:
    return Path(os.environ.get("PROCESSFORGE_HOME", Path.home() / ".processforge"))


@dataclass
class Settings:
    home: Path = field(default_factory=_default_home)
    strict_offline: bool = field(default_factory=lambda: _env_bool("PROCESSFORGE_STRICT_OFFLINE", False))
    allow_cloud: bool = field(default_factory=lambda: _env_bool("PROCESSFORGE_ALLOW_CLOUD", False))
    ollama_host: str = field(default_factory=lambda: os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"))
    # Default model. qwen3.5:4b-q4_K_M was the most reliable agentic tool-caller in the
    # Windows/RTX 3060 evaluation (docs/evaluations/qwen3.5-4b-cuda): it drove the agent
    # with zero tool errors and used the deterministic solver, where nemotron-3-nano:4b
    # did not. Override with PROCESSFORGE_MODEL to evaluate another model (e.g. Nemotron).
    # OllamaProvider resolves a sibling tag of the same base if this exact tag is absent.
    model: str = field(default_factory=lambda: os.environ.get("PROCESSFORGE_MODEL", "qwen3.5:4b-q4_K_M"))
    # Local context window. Modest by default so a 4B model fits an 8 GB Mac without
    # a large KV-cache; override with PROCESSFORGE_NUM_CTX.
    num_ctx: int = field(default_factory=lambda: int(os.environ.get("PROCESSFORGE_NUM_CTX", "8192")))
    # Reasoning-model thinking. Off by default: the agent needs tool calls, and a
    # reasoning model left thinking burns the generation budget before it emits one.
    think: bool = field(default_factory=lambda: _env_bool("PROCESSFORGE_THINK", False))
    server_host: str = field(default_factory=lambda: os.environ.get("PROCESSFORGE_HOST", "127.0.0.1"))
    server_port: int = field(default_factory=lambda: int(os.environ.get("PROCESSFORGE_PORT", "8765")))

    @property
    def workspace_root(self) -> Path:
        return self.home / "workspaces"


_settings: Settings | None = None


def get_settings(refresh: bool = False) -> Settings:
    global _settings
    if _settings is None or refresh:
        _settings = Settings()
    return _settings


__all__ = ["Settings", "get_settings"]

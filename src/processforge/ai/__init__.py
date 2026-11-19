"""Provider-independent AI engine and provider selection."""

from __future__ import annotations

from typing import Optional

from ..config import Settings, get_settings
from .offline_planner import OfflineRuleBasedPlanner, extract_equipment
from .ollama_provider import OllamaProvider
from .provider import (
    ChatMessage,
    ModelProvider,
    ProviderRegistry,
    ProviderResponse,
    ToolCall,
    ToolSpec,
)


def build_registry(settings: Optional[Settings] = None) -> ProviderRegistry:
    settings = settings or get_settings()
    reg = ProviderRegistry()
    reg.register(OllamaProvider(host=settings.ollama_host, model=settings.model,
                                num_ctx=settings.num_ctx, think=settings.think))
    reg.register(OfflineRuleBasedPlanner())
    return reg


def select_provider(settings: Optional[Settings] = None) -> tuple[ModelProvider, str]:
    """Pick the best available provider.

    Prefers a real local model (Ollama) when reachable; otherwise falls back to the
    deterministic offline planner. Cloud providers are never selected automatically.
    """
    settings = settings or get_settings()
    ollama = OllamaProvider(host=settings.ollama_host, model=settings.model,
                            num_ctx=settings.num_ctx, think=settings.think)
    ok, detail = ollama.availability()
    if ok:
        return ollama, detail
    planner = OfflineRuleBasedPlanner()
    return planner, f"{detail}. Falling back to offline rule-based planner."


__all__ = [
    "ChatMessage",
    "ToolSpec",
    "ToolCall",
    "ProviderResponse",
    "ModelProvider",
    "ProviderRegistry",
    "OllamaProvider",
    "OfflineRuleBasedPlanner",
    "extract_equipment",
    "build_registry",
    "select_provider",
]

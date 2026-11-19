"""Provider-independent AI engine.

A provider turns a conversation (plus a set of tool specs) into either text or a
list of tool calls. ProcessForge never depends on a specific vendor: the agent talks
only to this interface. Concrete providers: local Ollama, any OpenAI-compatible
endpoint (future), and an offline rule-based planner for when no model is present.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ChatMessage:
    role: str  # "system" | "user" | "assistant" | "tool"
    content: str
    name: Optional[str] = None  # tool name for role == "tool"
    tool_calls: Optional[list] = None  # assistant's own tool calls (provider wire format)


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict  # JSON Schema object

    def to_openai(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class ToolCall:
    name: str
    arguments: dict


@dataclass
class ProviderResponse:
    provider: str
    model: str
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: dict = field(default_factory=dict)
    # True for providers that are not language models (e.g. the rule-based planner).
    is_language_model: bool = True


class ModelProvider(ABC):
    name: str = "provider"

    @abstractmethod
    def availability(self) -> tuple[bool, str]:
        """Return ``(ok, detail)`` describing whether the provider can be used now."""

    @abstractmethod
    def generate(
        self,
        messages: list[ChatMessage],
        tools: Optional[list[ToolSpec]] = None,
        *,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,
    ) -> ProviderResponse:
        """Generate the next turn.

        ``max_tokens`` bounds the response length. It matters for small local
        models, which can otherwise run away generating thousands of tokens instead
        of a short tool call; the orchestrator always sets it.
        """
        ...


class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, ModelProvider] = {}

    def register(self, provider: ModelProvider) -> None:
        self._providers[provider.name] = provider

    def get(self, name: str) -> ModelProvider:
        if name not in self._providers:
            raise KeyError(f"no AI provider named {name!r}")
        return self._providers[name]

    def names(self) -> list[str]:
        return list(self._providers)

    def available(self) -> dict[str, tuple[bool, str]]:
        return {n: p.availability() for n, p in self._providers.items()}


__all__ = [
    "ChatMessage",
    "ToolSpec",
    "ToolCall",
    "ProviderResponse",
    "ModelProvider",
    "ProviderRegistry",
]

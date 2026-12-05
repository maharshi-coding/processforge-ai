"""Local inference via Ollama (http://127.0.0.1:11434 by default).

This adapter is real and talks the Ollama ``/api/chat`` tool-calling protocol. It is
only exercised when an Ollama server and a tool-capable model are actually present;
ProcessForge works without it via the offline planner. We keep timeouts short so a
missing server degrades quickly and clearly rather than hanging.
"""

from __future__ import annotations

import json
from typing import Optional

import httpx

from .provider import ChatMessage, ModelProvider, ProviderResponse, ToolCall, ToolSpec


def _normalize_ws(value):
    """Strip surrounding whitespace from string values in parsed tool arguments.

    Some Ollama chat templates return tool-call string argument values with leading
    or trailing whitespace. Observed with the ``nemotron_h`` family (Nemotron Nano):
    after the first turn, every string argument arrives prefixed with a newline — e.g.
    ``{"kind": " \\ntank"}`` instead of ``{"kind": "tank"}`` — which makes an otherwise
    valid enum/id value fail to match and sends the agent into a retry loop.

    No ProcessForge tool argument ever carries meaningful leading/trailing whitespace
    (ids, equipment kinds, unit strings, stream references, names), so normalizing it
    at the provider boundary is a safe, model-agnostic robustness measure. It touches
    only surrounding whitespace on strings; numbers, booleans, null, and the internal
    content of a string are left exactly as the model produced them, so no engineering
    *value* is altered. This mirrors the existing ``_norm_ref`` null-string coercion in
    the tools layer.
    """
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return {k: _normalize_ws(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize_ws(v) for v in value]
    return value


class OllamaProvider(ModelProvider):
    name = "ollama"

    def __init__(self, host: str = "http://127.0.0.1:11434", model: str = "qwen3.5:4b-q4_K_M",
                 timeout: float = 240.0, num_ctx: Optional[int] = None,
                 think: Optional[bool] = False) -> None:
        self.host = host.rstrip("/")
        self.model = model
        # A larger local model on constrained hardware (e.g. an 8 GB Mac that swaps)
        # can be slow to load and generate, so the default timeout is generous.
        self.timeout = timeout
        # Explicit context window. Capping it keeps the KV-cache allocation modest on
        # small machines instead of using a model's (often very large) default.
        self.num_ctx = num_ctx
        # Reasoning ("thinking") control. Reasoning models (e.g. Qwen3.5) otherwise
        # spend the whole generation budget on hidden thinking and never emit a tool
        # call. Sending ``think=false`` makes them act through tools directly, which is
        # what the agent needs. ``None`` omits the field (model default).
        self.think = think

    def availability(self) -> tuple[bool, str]:
        try:
            resp = httpx.get(f"{self.host}/api/tags", timeout=2.0)
            resp.raise_for_status()
        except Exception as exc:  # connection refused, timeout, DNS, offline guard…
            return False, f"Ollama not reachable at {self.host}: {exc}"
        tags = resp.json().get("models", [])
        names = [m.get("name") for m in tags if m.get("name")]
        if self.model in names:
            return True, f"Ollama ready at {self.host}, model {self.model!r} available"
        # Ollama requires the exact tag at generate() time. If the requested base name
        # (e.g. "qwen2.5:3b-instruct") isn't an exact tag but a sibling tag of the same
        # base ("qwen2.5:3b") is installed, resolve to it so inference actually runs
        # rather than 404-ing on a tag that only "loosely" matched.
        base = self.model.split(":")[0]
        siblings = sorted(n for n in names if str(n).split(":")[0] == base)
        if siblings:
            resolved = siblings[0]
            if resolved != self.model:
                requested = self.model
                self.model = resolved
                return True, (
                    f"Ollama ready at {self.host}; requested {requested!r} not pulled, "
                    f"using installed {resolved!r}"
                )
            return True, f"Ollama ready at {self.host}, model {resolved!r} available"
        return (
            False,
            f"Ollama reachable but model {self.model!r} not pulled. "
            f"Run: ollama pull {self.model}",
        )

    def _to_wire(self, messages: list[ChatMessage]) -> list[dict]:
        out = []
        for m in messages:
            d: dict = {"role": m.role, "content": m.content}
            if m.name:
                d["tool_name"] = m.name
            if m.tool_calls:
                # Keep the assistant's own tool calls in the transcript so the model
                # sees what it already did instead of repeating it.
                d["tool_calls"] = m.tool_calls
            out.append(d)
        return out

    def generate(
        self,
        messages: list[ChatMessage],
        tools: Optional[list[ToolSpec]] = None,
        *,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,
    ) -> ProviderResponse:
        options: dict = {"temperature": temperature}
        if max_tokens is not None:
            # Ollama's generation cap. Without it a small model can run past the
            # context window instead of emitting a short tool call.
            options["num_predict"] = max_tokens
        if self.num_ctx is not None:
            options["num_ctx"] = self.num_ctx
        payload: dict = {
            "model": self.model,
            "messages": self._to_wire(messages),
            "stream": False,
            "options": options,
        }
        if self.think is not None:
            payload["think"] = self.think
        if tools:
            payload["tools"] = [t.to_openai() for t in tools]
        resp = httpx.post(f"{self.host}/api/chat", json=payload, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        message = data.get("message", {})
        tool_calls = []
        for tc in message.get("tool_calls", []) or []:
            fn = tc.get("function", {})
            args = fn.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"_raw": args}
            # Normalize whitespace-padded argument values (see _normalize_ws): keeps the
            # agent robust to templates like nemotron_h without altering any value.
            args = _normalize_ws(args or {})
            tool_calls.append(ToolCall(name=(fn.get("name") or "").strip(), arguments=args))
        return ProviderResponse(
            provider=self.name,
            model=self.model,
            text=message.get("content", "") or "",
            tool_calls=tool_calls,
            raw=data,
            is_language_model=True,
        )


__all__ = ["OllamaProvider"]

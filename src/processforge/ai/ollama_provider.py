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


class OllamaProvider(ModelProvider):
    name = "ollama"

    def __init__(self, host: str = "http://127.0.0.1:11434", model: str = "qwen2.5:3b",
                 timeout: float = 120.0) -> None:
        self.host = host.rstrip("/")
        self.model = model
        self.timeout = timeout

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
        payload: dict = {
            "model": self.model,
            "messages": self._to_wire(messages),
            "stream": False,
            "options": options,
        }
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
            tool_calls.append(ToolCall(name=fn.get("name", ""), arguments=args or {}))
        return ProviderResponse(
            provider=self.name,
            model=self.model,
            text=message.get("content", "") or "",
            tool_calls=tool_calls,
            raw=data,
            is_language_model=True,
        )


__all__ = ["OllamaProvider"]

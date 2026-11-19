"""Regression tests for the Ollama provider adapter (no server needed).

These pin the request options we depend on — the generation cap (`num_predict`),
the context window (`num_ctx`), tool forwarding — and the tool-call parsing of the
Ollama `/api/chat` response, so a model swap can't silently break compatibility.
"""
from __future__ import annotations

import httpx

from processforge.ai.ollama_provider import OllamaProvider
from processforge.ai.provider import ChatMessage, ToolSpec


class _FakeResp:
    def __init__(self, data):
        self._d = data
        self.status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


def _patch_post(monkeypatch, captured, message):
    def fake_post(url, json=None, timeout=None):
        captured["url"] = url
        captured["payload"] = json
        captured["timeout"] = timeout
        return _FakeResp({"message": message})
    monkeypatch.setattr(httpx, "post", fake_post)


def test_generate_sets_num_ctx_num_predict_and_tools(monkeypatch):
    captured = {}
    _patch_post(monkeypatch, captured, {"content": "ok", "tool_calls": []})
    prov = OllamaProvider(model="qwen3.5:4b", num_ctx=4096, timeout=240.0)
    resp = prov.generate(
        [ChatMessage("user", "hi")],
        tools=[ToolSpec("t", "d", {"type": "object", "properties": {}})],
        max_tokens=256,
    )
    opts = captured["payload"]["options"]
    assert opts["num_ctx"] == 4096
    assert opts["num_predict"] == 256
    assert captured["payload"]["model"] == "qwen3.5:4b"
    assert captured["payload"]["tools"], "tool specs must be forwarded"
    assert captured["timeout"] == 240.0
    assert resp.is_language_model and resp.text == "ok"


def test_generate_omits_num_ctx_when_unset(monkeypatch):
    captured = {}
    _patch_post(monkeypatch, captured, {"content": "", "tool_calls": []})
    OllamaProvider(model="m", num_ctx=None).generate([ChatMessage("user", "x")], max_tokens=64)
    assert "num_ctx" not in captured["payload"]["options"]


def test_generate_sends_think_false_for_reasoning_models(monkeypatch):
    # Regression: Qwen3.5 (a reasoning model) spends the whole generation budget on
    # hidden thinking and emits no tool call unless think is disabled.
    captured = {}
    _patch_post(monkeypatch, captured, {"content": "", "tool_calls": []})
    OllamaProvider(model="qwen3.5:4b", think=False).generate([ChatMessage("user", "x")], max_tokens=64)
    assert captured["payload"]["think"] is False


def test_generate_omits_think_when_none(monkeypatch):
    captured = {}
    _patch_post(monkeypatch, captured, {"content": "", "tool_calls": []})
    OllamaProvider(model="m", think=None).generate([ChatMessage("user", "x")], max_tokens=64)
    assert "think" not in captured["payload"]


def test_generate_parses_tool_calls(monkeypatch):
    captured = {}
    _patch_post(monkeypatch, captured, {
        "content": "",
        "tool_calls": [
            {"function": {"name": "add_equipment", "arguments": {"kind": "mixer", "id": "M1"}}},
            # arguments can arrive as a JSON string too
            {"function": {"name": "run_validation", "arguments": "{}"}},
        ],
    })
    resp = OllamaProvider(model="m").generate([ChatMessage("user", "build")], max_tokens=128)
    assert [c.name for c in resp.tool_calls] == ["add_equipment", "run_validation"]
    assert resp.tool_calls[0].arguments == {"kind": "mixer", "id": "M1"}
    assert resp.tool_calls[1].arguments == {}

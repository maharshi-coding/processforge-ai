"""Offline rule-based planner — a deterministic fallback, NOT a language model.

When no local model is installed, ProcessForge can still drive the engineering
agent tools from a constrained set of natural-language intents (create equipment,
connect them in series, validate). This keeps the end-to-end workflow usable and
fully testable offline.

It is deliberately honest about its nature: every response is tagged
``is_language_model=False`` and its text says it is the rule-based planner. It only
recognises a small, documented grammar and says so when it cannot parse a request —
it never guesses engineering values.
"""

from __future__ import annotations

from typing import Optional

from .provider import ChatMessage, ModelProvider, ProviderResponse, ToolCall, ToolSpec

# Multiword phrases first so "feed tank" is not also matched as a bare "tank".
_PHRASES: list[tuple[str, str, str]] = [
    ("feed tank", "tank", "Feed Tank"),
    ("product tank", "tank", "Product Tank"),
    ("storage tank", "tank", "Storage Tank"),
    ("heat exchanger", "heat_exchanger", "Heat Exchanger"),
    ("exchanger", "heat_exchanger", "Heat Exchanger"),
    ("compressor", "compressor", "Compressor"),
    ("separator", "separator", "Separator"),
    ("reactor", "reactor", "Reactor"),
    ("splitter", "splitter", "Splitter"),
    ("mixer", "mixer", "Mixer"),
    ("pump", "pump", "Pump"),
    ("valve", "valve", "Valve"),
    ("tank", "tank", "Tank"),
]

_CONNECT_WORDS = ("connect", "link", "in series", "flowsheet", "pipe them")
_VALIDATE_WORDS = ("validate", "check", "verify", "balance")


def extract_equipment(text: str) -> list[tuple[str, str]]:
    """Return ordered ``(kind, name)`` pairs recognised in ``text``."""
    work = text.lower()
    found: list[tuple[int, str, str]] = []
    for phrase, kind, name in _PHRASES:
        start = 0
        while True:
            idx = work.find(phrase, start)
            if idx == -1:
                break
            found.append((idx, kind, name))
            # blank the matched span so shorter phrases don't re-match it
            work = work[:idx] + (" " * len(phrase)) + work[idx + len(phrase):]
            start = idx + len(phrase)
    found.sort(key=lambda t: t[0])
    return [(kind, name) for _, kind, name in found]


class OfflineRuleBasedPlanner(ModelProvider):
    name = "offline-rule-based"
    MODEL_TAG = "rule-based-planner-v1"

    def availability(self) -> tuple[bool, str]:
        return True, "Offline rule-based planner (deterministic; not a language model)"

    def generate(
        self,
        messages: list[ChatMessage],
        tools: Optional[list[ToolSpec]] = None,
        *,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,  # accepted for interface parity; not a token model
    ) -> ProviderResponse:
        tool_names = {t.name for t in (tools or [])}

        # If we've already planned once (an assistant turn exists), we're done.
        if any(m.role == "assistant" for m in messages):
            return ProviderResponse(
                provider=self.name, model=self.MODEL_TAG, is_language_model=False,
                text="Offline planner finished: all proposed actions have been drafted.",
            )

        user_text = next(
            (m.content for m in reversed(messages) if m.role == "user"), ""
        )
        equipment = extract_equipment(user_text)
        lower = user_text.lower()
        want_connect = any(w in lower for w in _CONNECT_WORDS)
        want_validate = any(w in lower for w in _VALIDATE_WORDS)

        calls: list[ToolCall] = []
        ids: list[str] = []
        name_counts: dict[str, int] = {}
        for i, (kind, base_name) in enumerate(equipment, start=1):
            eq_id = f"E{i}"
            ids.append(eq_id)
            name_counts[base_name] = name_counts.get(base_name, 0) + 1
            name = base_name if name_counts[base_name] == 1 else f"{base_name} {name_counts[base_name]}"
            if "add_equipment" in tool_names:
                calls.append(ToolCall("add_equipment", {"id": eq_id, "kind": kind, "name": name}))

        if want_connect and len(ids) >= 1 and "add_stream" in tool_names:
            # feed -> E1 -> ... -> En -> product. Streams carry no invented data;
            # the validation engine will flag the missing mass flows for the engineer.
            calls.append(ToolCall("add_stream", {"id": "S0", "source": None, "target": ids[0],
                                                 "name": "Feed"}))
            for a, b in zip(ids, ids[1:]):
                calls.append(ToolCall("add_stream", {"id": f"S_{a}_{b}", "source": a, "target": b}))
            calls.append(ToolCall("add_stream", {"id": "S_out", "source": ids[-1], "target": None,
                                                 "name": "Product"}))

        if want_validate and "run_validation" in tool_names:
            calls.append(ToolCall("run_validation", {}))

        if not calls:
            return ProviderResponse(
                provider=self.name, model=self.MODEL_TAG, is_language_model=False,
                text=(
                    "Offline rule-based planner: I could not map this request to a known "
                    "action. I understand creating equipment (tank, pump, heat exchanger, "
                    "mixer, splitter, valve, reactor, separator, compressor), connecting "
                    "them in series, and running validation. Install a local model for "
                    "free-form requests."
                ),
            )

        summary = (
            f"Offline rule-based planner proposed {len(calls)} action(s): "
            f"{len(ids)} equipment"
            + (", connect in series" if want_connect else "")
            + (", run validation" if want_validate else "")
            + ". (This is a deterministic planner, not an AI model.)"
        )
        return ProviderResponse(
            provider=self.name, model=self.MODEL_TAG, is_language_model=False,
            text=summary, tool_calls=calls,
        )


__all__ = ["OfflineRuleBasedPlanner", "extract_equipment"]

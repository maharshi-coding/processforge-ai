# Local AI engine

ProcessForge's AI assistant runs on a **local** model by default and never requires
cloud credentials. This document describes how the integration works and the design
choices that make a small (3B) quantized model reliable at tool calling.

## Provider abstraction

The agent talks only to a vendor-neutral interface, `ModelProvider`
([`ai/provider.py`](../src/processforge/ai/provider.py)):

```
availability() -> (ok, detail)
generate(messages, tools, *, temperature, max_tokens) -> ProviderResponse
```

Concrete providers:

- **`OllamaProvider`** ([`ai/ollama_provider.py`](../src/processforge/ai/ollama_provider.py)) —
  a real client for Ollama's `/api/chat` tool-calling protocol. Default host
  `http://127.0.0.1:11434`, default model `qwen3.5:4b`.
- **`OfflineRuleBasedPlanner`** ([`ai/offline_planner.py`](../src/processforge/ai/offline_planner.py)) —
  a deterministic fallback that is **not** a language model. Every response is tagged
  `is_language_model=False` and says so. It recognises a small, documented grammar and
  never invents engineering values.

`select_provider()` prefers a reachable local model and otherwise falls back to the
offline planner. **A cloud provider is never selected automatically** — cloud is only
reachable when explicitly configured and `PROCESSFORGE_ALLOW_CLOUD=1`.

## What makes small-model tool-calling reliable

Three things, all in the code (not just prompt tweaks):

1. **Bounded generation.** `AgentConfig.max_tokens` (default 768) becomes Ollama's
   `num_predict`. Without it, a 3B model occasionally runs past its context window
   generating prose instead of a short tool call (observed: one turn emitting 2400+
   tokens and timing out). This is also the project's *bounded agent execution*
   principle — see [`agent/orchestrator.py`](../src/processforge/agent/orchestrator.py).
2. **An autonomous, directive system prompt.** The model is told the user is not
   available to answer questions and that it must act through tools. With a softer
   prompt the model tends to reply with a clarifying *question* instead of calling a
   tool.
3. **Reference coercion in the tool layer.** Small models sometimes emit the JSON
   **string** `"null"` for a plant feed/product instead of a real `null`. `add_stream`
   and `set_stream` coerce `"null"`/`"none"`/`""` references to `None` (an equipment id
   is never legitimately one of those), so a feed isn't misread as a dangling edge.

A fourth robustness detail: `availability()` resolves a requested model base name to
an actually-installed tag (e.g. `qwen2.5:3b-instruct` → the installed `qwen2.5:3b`),
so inference doesn't 404 on a tag that only "loosely" matched.

## The agent loop (bounded, approval-gated)

`Orchestrator.plan(request, project)`:

1. Deep-copies the project into an **ephemeral preview**.
2. Runs the provider over the engineering tools. Read-only tools execute; write tools
   execute **on the copy** and are recorded as `Proposal`s. Nothing is persisted.
3. Is bounded by `max_steps` (8) and `max_tool_calls` (32); every step is traced.
4. Returns the proposals plus the **preview validation** so a human sees the effect
   before approving.

`Orchestrator.apply(project, proposals, store)` replays the approved writes on the
real project, re-validates, and persists. This is the human approval gate: the model
proposes, a person approves, and only then is anything written.

## The deterministic engine stays authoritative

The model may *call* `run_validation` / `run_mass_balance`, but the numbers and the
pass/fail verdict always come from the deterministic engines
([`calc/`](../src/processforge/calc), [`validation/`](../src/processforge/validation)).
The model's prose can be wrong even when its tool calls are right — in testing a
summary once said "no findings" when the authoritative validation reported one. The
UI and audit records show the deterministic result, never the model's claim.

## Configuration

| Env var | Default | Meaning |
|---|---|---|
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | local model server |
| `PROCESSFORGE_MODEL` | `qwen3.5:4b` | model tag to use |
| `PROCESSFORGE_NUM_CTX` | `8192` | context window (capped for small machines) |
| `PROCESSFORGE_THINK` | `0` | `1` lets a reasoning model think (off by default; thinking burns the tool-call budget) |
| `PROCESSFORGE_ALLOW_CLOUD` | `0` | must be `1` before any cloud provider is usable |
| `PROCESSFORGE_STRICT_OFFLINE` | `0` | `1` fails closed on non-local network |

Reasoning models (e.g. Qwen3.5) must run with thinking **off** in the agent, or they
spend the whole generation budget reasoning and never emit a tool call — the provider
sends `think: false` by default.

Benchmarks for the earlier `qwen2.5:3b`: [`MODEL_BENCHMARKS.md`](MODEL_BENCHMARKS.md).
Qwen3.5 4B vs Qwen2.5 3B: [`evaluations/qwen3.5-4b/MODEL_COMPARISON.md`](evaluations/qwen3.5-4b/MODEL_COMPARISON.md).
Offline end-to-end with the real model: `scripts/offline_llm_acceptance.py` (see [`OFFLINE.md`](OFFLINE.md)).

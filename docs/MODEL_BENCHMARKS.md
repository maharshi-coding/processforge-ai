# Local LLM benchmarks

> **Note:** these are the `qwen2.5:3b` measurements (the previous default), preserved
> unchanged for comparison. The current default is `qwen3.5:4b`; the controlled
> head-to-head is in
> [`evaluations/qwen3.5-4b/MODEL_COMPARISON.md`](evaluations/qwen3.5-4b/MODEL_COMPARISON.md).

Real measurements from the local AI agent running on this machine. Reproduce with
the committed harness:

```bash
.venv/bin/python docs/results/benchmark.py   # requires Ollama + qwen2.5:3b
```

Raw output is committed at [`docs/results/llm_benchmark.json`](results/llm_benchmark.json).

## Environment

| | |
|---|---|
| Machine | Apple M2, 8 GB unified memory, 8 GPU cores, macOS 27.0.1 (arm64) |
| Runtime | Ollama 0.40.16 (llama.cpp backend, Metal) |
| Model | `qwen2.5:3b` — Qwen2.5 3.1B, Q4_K_M quantization, 4096 context |
| Model size on disk | 1.93 GB |
| Model resident (size_vram) | 2.16 GB |
| Decode speed (short generation, warm) | ~72 tok/s |
| Sustained decode (long generation, context filling) | ~20–26 tok/s (from server timing logs) |

The 3B Q4 model was chosen deliberately: on 8 GB unified memory a 7B Q4 model
(~4.7 GB) leaves too little headroom for the OS and the app, while `qwen2.5:3b`
supports Ollama native tool-calling and stays resident in ~2.2 GB.

## Agent task benchmark

Deterministic (temperature 0), one run per task. Each task is scored by an
**objective predicate on the resulting flowsheet**, never by trusting the model's
prose. "Tool calls" counts tool invocations the model made; "ok" counts those the
engineering tool layer accepted.

| Task | Wall time | Gen. calls | Tool calls | Tool ok | Task success |
|---|---:|---:|---:|---:|:--:|
| `single_equipment` — add a named pump | 1.7 s | 2 | 1 | 1 | ✅ |
| `blend_two_feeds` — mixer + 2 feeds + product + validate | 11.1 s | 2 | 5 | 5 | ✅ |
| `set_temperature` — edit a stream's temperature to 25 °C | 1.7 s | 2 | 1 | 1 | ✅ |
| `inspect_readonly` — answer a question, make no changes | 1.8 s | 2 | 1 | 1 | ✅ |

| Aggregate | Value |
|---|---|
| Task success rate | **4/4 = 1.00** |
| Tool-call success rate | **8/8 = 1.00** |
| Mean wall time / task | 4.05 s |

For `blend_two_feeds`, the predicate recomputes the mass balance around `M1`
(2 + 1 = 3 kg/s) with the deterministic engine and requires `balanced == True`; for
`inspect_readonly` it requires a read-only tool was used and **zero** write proposals
were produced (the agent must not mutate state for a question).

## What made small-model tool-calling reliable

Two changes were required and are now in the code, not just this benchmark:

1. **Bounded generation (`num_predict` / `AgentConfig.max_tokens = 768`).** Without a
   cap, qwen2.5:3b occasionally ran past its 4096-token context generating prose
   instead of a tool call (observed: a single turn producing 2400+ tokens and timing
   out). The cap is also the project's "bounded agent execution" principle in action.
2. **An autonomous, directive system prompt.** The model must be told the user is not
   available to answer questions and that it must act via tools. With the original
   softer prompt it replied with a clarifying question instead of calling a tool.

A third robustness fix lives in the tool layer: small models sometimes emit the JSON
**string** `"null"` for a plant feed/product instead of a real `null`. `add_stream`
and `set_stream` coerce `"null"`/`"none"`/`""` references to `None` (an equipment id
is never legitimately one of those), so a feed is not misread as a dangling edge.

## Honest limitations of this benchmark

- **Single machine, single model, single run per task, temperature 0.** These are
  functional-correctness and latency measurements, not a statistical study.
- **The tasks were authored during development.** They demonstrate the integration
  works; they are not a held-out generalization benchmark. Treat the 100% rates as
  "these representative tasks pass reproducibly," not "the model is reliable on
  arbitrary engineering requests."
- **The model's prose can be wrong even when the tools are right.** In one run the
  model's summary said "no findings" when the authoritative validation reported one
  info-level finding. This is expected and is exactly why the deterministic
  validation engine — not the LLM — is the authority on every supported check.
- No cloud model was benchmarked for comparison (no credentials configured, and the
  product does not require cloud inference).

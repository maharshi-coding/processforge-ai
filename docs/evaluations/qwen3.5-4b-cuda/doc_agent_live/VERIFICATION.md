# Live document-agent verification (Qwen3.5 4B, RTX 3060)

The document-intelligence agent driven by the real `qwen3.5:4b-q4_K_M` model on
Ollama, 100% on the RTX 3060 (3.1 GB resident, ctx 4096, llamacpp runner;
`nvidia-smi` 3983/6144 MiB). Reproduce with [`run_doc_agent.py`](run_doc_agent.py)
while Ollama is running; raw capture: [`doc_agent_live.raw.json`](doc_agent_live.raw.json).

Request (abridged): *"Add a standby pump P-101B alongside the existing duty pump
P-101A ... check whether the necessary electrical information is available, and show
the complete proposed changes before applying them. Do not apply anything."*

## Result — the model coordinated; deterministic tools were the authority

- `model=qwen3.5:4b-q4_K_M`, `is_language_model=true`, **steps=2**, **wall ≈ 14.8 s**.
- Raw tool call: the model itself invoked **`propose_add_standby_pump`** with
  `source_pump_tag=P-101A`, `new_tag=P-101B` — it chose the operation and the tags;
  it did not try to write documents directly or compute anything itself.
- The deterministic planner produced the proposed change set:
  - operations: `dxf_duplicate_block` (duplicate the P&ID symbol) + `xlsx_append_row`
    (add the equipment-register row);
  - assumption (stated, not hidden): *standby P-101B inherits the duty pump's
    service/type; engineer to verify*;
  - **missing information, reported and not invented**: a motor record (rating,
    speed, voltage) for P-101B's driver, and electrical cable information (no cable
    register present).
- **Plan only**: the change set was **not applied or persisted**. Applying it is a
  separate, explicitly-confirmed engineer step (`DocumentAgent.apply(..., confirm=True)`),
  which is covered by the deterministic tests.

## What this demonstrates

1. The local model understands the engineering request and delegates to typed,
   deterministic tools through the bounded tool-calling loop.
2. The agent produces a reviewable, provenance-respecting proposal and surfaces the
   electrical information it lacks instead of fabricating a motor rating or cable
   size — the non-negotiable product principle, verified over the real model.
3. The approval gate holds: nothing is applied during planning.

GPU snapshot (`ollama ps` immediately after the run):

```
NAME                 SIZE      PROCESSOR    CONTEXT    RUNNER
qwen3.5:4b-q4_K_M    3.1 GB    100% GPU     4096       llamacpp
```

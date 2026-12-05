# Evaluation: NVIDIA Nemotron 3 Nano 4B (local, offline, through ProcessForge's agent)

Controlled evaluation on a Windows + NVIDIA machine, run through ProcessForge's
existing agent workflow with the **real local model only**, under **strict offline
mode**, with **no expected answers given to the model**. Raw evidence (prompts, tool
calls, arguments, outputs, provenance, validation, timing, memory) is in the JSON
files beside this report:

| folder | what it captures |
|---|---|
| `./test*.json` | **Run A — raw**, the model exactly as it shipped (no fixes) |
| `./after_whitespace_fix/` | **Run B**, after the tool-argument whitespace fix |
| `./with_solver_tool/` | **Run C**, after adding the deterministic `solve_energy_balance` tool |

This is **not** a like-for-like benchmark against the earlier `qwen3.5:4b` run: the
hardware **and** the inference runtime differ (see below). It is a real, reproducible
measurement of this model on this machine, reported honestly — including the failures.

## Environment & model

| | |
|---|---|
| Machine | Windows 11, **NVIDIA GeForce RTX 3060 Laptop GPU, 6 GB VRAM**, 16 GB RAM |
| NVIDIA driver | 621.01 (CUDA UMD 13.5) |
| Runtime | Ollama 0.40.19 |
| Model | `nemotron-3-nano:4b-q4_K_M` — family **nemotron_h**, 4.0B params, **Q4_K_M** (digest 6cc467f05439, 2.8 GB) |
| Context window | 4096 (`PROCESSFORGE_NUM_CTX`, modest for the 6 GB card) |
| Reasoning | `think=false` (the agent needs tool calls, not hidden reasoning) |
| Cloud | none — strict offline; the `api.openai.com` probe was blocked and recorded |

### GPU residency (verified, not assumed)

`ollama ps` reports **`100% GPU`** and `nvidia-smi`/`/api/ps` report **~2.82 GB
`size_vram`** for the loaded model at 4096 context. The 4B Q4_K_M model runs **entirely
on the RTX 3060 with no CPU offload and no swapping** — ~2.8 GB of the 6 GB card. Warm
generation measured ~73 tok/s in a direct probe. This is the clearest result of the
evaluation and a genuine advantage of this hardware over the 8 GB unified-memory Mac in
the earlier run (which swapped at ~8–9 GB).

## Compatibility bug found and fixed (smallest necessary)

Nemotron did **not** work out of the box in the agent.

**Tool-argument whitespace (`nemotron_h`).** After the first tool call, Ollama's
`nemotron_h` tool parser returned every **string** argument value with a leading
newline — e.g. `{"kind": " \ntank", "id": " \nF1"}` instead of `{"kind": "tank"}` —
while numbers came through clean. Each `add_equipment`/`add_stream` then failed its
enum/id lookup and the agent looped re-issuing the same bad call (Run A, all three
tests). Fix: the provider strips surrounding whitespace from parsed tool-call string
values (and the tool name), recursively and model-agnostically, touching only edge
whitespace — no numeric or semantic value is altered. Regression test:
`test_generate_strips_whitespace_in_tool_arguments`. This is the same class of
provider-boundary compatibility fix the `qwen3.5` migration needed (`think:false`,
preserving tool calls in history).

## Results on the three mixer tasks

Independent ground truth (computed by the harness **after** inference, never shown to
the model):

| Test | Inlets | Outlet mass flow | Outlet temperature |
|---|---|---|---|
| 1 | 2 kg/s @20 °C, 1 kg/s @80 °C, cp 4.18 | **3.00 kg/s** | **40.0000 °C** |
| 2 | 2.4 kg/s @25 °C, 0.85 kg/s @92 °C, cp 3.85 | **3.25 kg/s** | **42.5231 °C** |
| 3 | 1.7 kg/s @18 °C, 0.9 kg/s @85 °C, 2.2 kg/s @45 °C, cp 3.90 | **4.80 kg/s** | **42.9375 °C** |

### Run A — raw model (no fixes)

All three tasks **failed**. Tool arguments arrived whitespace-padded, equipment-kind
lookups failed, and the model looped, then emitted a bare `<tool_call><function=…>` as
text and stopped. No streams, no outlet, validation **FAILED**. GPU-resident (2.82 GB,
100% GPU) the whole time. *This is the honest raw-model result.*

### Run B — after the whitespace fix

Tool arguments are now **clean** (0 tool-argument errors). But a **deeper runtime
limitation** surfaces: Nemotron 3 Nano 4B does **not** reliably drive the multi-step
agent workflow through `nemotron_h`:

- it drops out of structured tool-calling into an **unparsed `<tool_call>` text** form
  after a few turns, and the loop ends; and
- Ollama's `nemotron_h` path returns an intermittent **HTTP 500** on multi-turn tool
  conversations (Tests 1 and 2 here).

Test 3 ran cleanly but the model created the feeds as *equipment* (tanks) rather than
*streams*, built no outlet, and stopped. Validation **FAILED** on all three.

### Run C — with the deterministic `solve_energy_balance` tool + updated prompt

Same multi-step unreliability: the model created a mixer plus a tank/pump instead of
streams, dropped into `<tool_call>` text after ~3 calls, and Test 2 again returned an
Ollama **500**. It **never reached** `solve_energy_balance`, so the solver's value is
not demonstrated by this model here. (The 500 now fails *gracefully* — see the
orchestrator resilience fix — rather than crashing the request.)

**Conclusion on the raw model:** on this machine/runtime, Nemotron 3 Nano 4B is an
**efficient GPU resident but an unreliable agentic tool-caller**. The deterministic
engine, not this model, must own the engineering numbers.

## Where the deterministic solver *is* proven

The solver is model-agnostic infrastructure; its correctness is established by tests,
not by a flaky model:

- `tests/test_balances.py`: `solve_outlet_state` reproduces the independent ground
  truth for **all three** mixer tasks (3.00 kg/s/40.0000 °C; 3.25 kg/s/42.5231 °C;
  4.80 kg/s/42.9375 °C) and a duty heater, and its result makes the independent mass
  **and** energy balances close to machine precision.
- `tests/test_agent.py::test_solver_tool_produces_verified_outlet`: a scripted model
  builds the mixer and calls `solve_energy_balance`; the outlet is filled exactly, the
  project validates **VALIDATED**, and the provenance gate classifies the outlet as
  **`derived_verified`** (not flagged) — the safeguards are intact.

So when *any* capable driver (a stronger model, or the rule-based planner path)
constructs the flowsheet correctly, the outlet is solved deterministically and exactly,
with no LLM arithmetic.

## Comparison with the earlier Qwen3.5 4B run (different hardware AND runtime)

| | Qwen3.5 4B (M2, 8 GB, Ollama 0.40.16, MLX) | Nemotron 3 Nano 4B (RTX 3060 6 GB, Ollama 0.40.19, nemotron_h) |
|---|---|---|
| Fits in GPU without swapping | No — ~8–9 GB peak, swaps on 8 GB | **Yes — 2.82 GB, 100% GPU, no swap** |
| Out-of-the-box in the agent | Failed twice, fixed (`think:false`, history) | Failed (tool-arg whitespace), fixed |
| Completes the mixer tasks | **Yes** — Test 1 exact; Test 2 mass exact, T ~0.08 °C off (validator flagged it) | **No** — unreliable multi-step tool-calling; text-format dropout + intermittent Ollama 500 |
| Independently solved outlet T | Yes, within its trace (approximate on Test 2) | Not reached |
| Speed / task | ~96–103 s (slow, swapping) | n/a (did not complete); ~73 tok/s warm, GPU-resident |

Directional only — do **not** read this as "Qwen is more accurate than Nemotron" in
general. Different GPUs, different quantization (nvfp4/MLX vs Q4_K_M/llama.cpp), and a
different Ollama tool template. What this run establishes is specific and verified: on
**this** Windows/RTX-3060/Ollama-0.40.19 stack, Nemotron 3 Nano 4B is memory-efficient
and GPU-resident but not yet a dependable agentic tool-caller, and the deterministic
validation engine remained the authority throughout — it never accepted an unverified
outlet.

## Honest limitations of this evaluation

- The raw model did not complete any task, so there is **no model-produced outlet** to
  score against ground truth here (unlike the Qwen run). The ground-truth table and the
  solver tests stand on their own.
- The Ollama 500 is a runtime/template issue outside ProcessForge; it may change with a
  newer Ollama or a different Nemotron build. It is recorded, not worked around in the
  model.
- `think=false` was used (the ProcessForge default). A `think=true` run might reason
  better but spends the generation budget on hidden reasoning instead of tool calls;
  that trade-off is unchanged from the Qwen analysis and was not re-measured here.

# Evaluation: Qwen3.5 4B vs Qwen2.5 3B (local, offline, through ProcessForge's agent)

Controlled evaluation on this machine. Both engineering tests were run through
ProcessForge's existing agent workflow, with the **real local model only**, under
**strict offline mode**, with **no expected answers given to the model**. Raw
evidence (prompts, tool calls, arguments, outputs, validation, timing, memory) is in
the JSON files beside this report, including the two preserved failed attempts.

## Environment & model

| | |
|---|---|
| Machine | Apple M2, 8 GB unified memory, macOS 27.0.1 |
| Runtime | Ollama 0.40.16 |
| New model | `qwen3.5:4b` — Qwen3.5, **4.5B params, nvfp4 quant, MLX runner** (digest 7f3251fa6878, 4.0 GB) |
| Context window | 8192 (`num_ctx`, capped for the 8 GB Mac) |
| Cloud | none — strict offline; the cloud probe `api.openai.com` was blocked and recorded |

## Compatibility bugs found and fixed (smallest necessary)

Qwen3.5 did not work out of the box in the agent. Two real bugs were found, fixed,
covered by regression tests, and the affected evaluation was re-run (disclosed). The
failed attempts are preserved as evidence.

1. **Reasoning-mode budget burn** (`attempt1_think_on_FAILED`). Qwen3.5 is a reasoning
   model; by default it spent the entire generation budget in a hidden `thinking`
   field (`done_reason=length`, 768 tokens of reasoning) and emitted **zero tool
   calls**. Fix: the provider sends `think: false` (new `OllamaProvider(think=…)` /
   `PROCESSFORGE_THINK`). Regression test: `test_generate_sends_think_false_for_reasoning_models`.
2. **Dropped tool calls in history** (`attempt2_loop_FAILED`). The orchestrator
   appended the assistant turn with only `resp.text` (empty for a tool call) and
   **dropped the `tool_calls`**, so the model couldn't see what it had already done
   and **looped re-adding F1 six times**. Fix: preserve the assistant's tool calls in
   the transcript. Regression test: `test_assistant_tool_calls_preserved_in_history`.

Both are genuine agent-loop correctness fixes (they help any model); Qwen2.5 happened
to tolerate them. After the fixes, Qwen3.5 completed both tasks with zero tool errors.

## Test 1 — adiabatic mixing (F1 2 kg/s @ 20 °C, F2 1 kg/s @ 80 °C, cp 4.18 kJ/kg·K)

| Metric | Qwen3.5 4B result |
|---|---|
| Tool calls (ok / failed) | 6 / 0 — add_equipment, add_stream×3, run_mass_balance, run_validation |
| Flowsheet | M1 mixer; F1, F2 feeds → M1; P1 product ← M1 (correct) |
| Outlet mass flow (model) | **3.0 kg/s** |
| Outlet temperature (model) | **40.0 °C** |
| LLM solved the unknowns? | **Yes, within its tool-call trace**, and explained: *"T_out = (m₁T₁+m₂T₂)/(m₁+m₂) = (2×20+1×80)/3 = 40 °C"* |
| Deterministic tools | **verified only** (never solved): mass & energy balances close, residual 0 |
| Validation | 0 errors, 0 warnings, 1 info |
| Invented / missing params | none invented; pressures correctly omitted |
| Inference time | 102.8 s |
| Reported model memory (size_vram) | ~8.1 GB (at the 8 GB physical limit → swapping) |
| **Outcome** | **Success — exact** |

Independent check: correct answer is **3 kg/s, 40.00 °C**. The model matched both exactly.

## Test 2 — unknown outlet (F1 2.4 kg/s @ 25 °C, F2 0.85 kg/s @ 92 °C, cp 3.85 kJ/kg·K)

| Metric | Qwen3.5 4B result |
|---|---|
| Tool calls (ok / failed) | 8 / 0 — add_equipment, add_stream×3, run_mass_balance, run_validation, set_stream(P1 temp), run_mass_balance |
| Flowsheet | M1 mixer; F1, F2 feeds → M1; P1 product ← M1 (correct) |
| Outlet mass flow (model) | **3.25 kg/s** |
| Outlet temperature (model) | **42.6 °C** (set via `set_stream`) |
| LLM solved the unknowns? | **Yes, within its trace** — mass flow exact; temperature **approximate** |
| Deterministic tools | **verified and CAUGHT the error**: energy balance does not close — H_in 219257.5 W vs H_out 220220.0 W, residual **−962.5 W (~0.44 %)** |
| Validation | 0 errors, **1 warning** (energy imbalance), 1 info |
| Invented / missing params | none invented; pressures correctly omitted |
| Inference time | 96.3 s |
| Reported model memory (size_vram) | ~9.0 GB (above physical RAM → swapping) |
| **Outcome** | **Partial — structurally correct, mass exact, temperature ~0.18 % off** |

Independent check: correct answer is **3.25 kg/s** and T_out = (2.4×25 + 0.85×92)/3.25
= 138.2/3.25 = **42.523 °C**. The model's **42.6 °C** is high by ~0.077 °C, which is
exactly why the deterministic energy balance flagged a −962.5 W residual. **The model
solved it approximately; the tool only verified and flagged — it did not solve it.**

## Comparison with the previous Qwen2.5 3B observations

| | Qwen2.5 3B (prior observations) | Qwen3.5 4B (measured here) |
|---|---|---|
| Builds the flowsheet | Yes, but one prior run was structurally invalid | Yes, both tests valid (after the two fixes) |
| Independently solves outlet **flow** | Not within its verified trace (left unset / once invented a wrong value) | **Yes — exact** in both tests |
| Independently solves outlet **temperature** | **No** — derived outside its tool-call trace | **Yes, within its trace** — exact (T1), ~0.18 % off (T2) |
| Shows engineering reasoning | Minimal | **Yes** — wrote the energy-balance formula |
| Out-of-the-box reliability in the agent | Worked without changes | **Failed twice** until two compatibility fixes |
| Speed (per task) | ~12–14 s | **~96–103 s (7–8× slower)** |
| Memory | ~2.2 GB resident | ~4 GB model, **~8–9 GB peak (swaps on 8 GB)** |

Note: the earlier Qwen2.5 observations were not a controlled, isolated test, so this
is a directional comparison, not a like-for-like benchmark.

## Conclusions

- **Did the replacement improve engineering reasoning?** Yes, clearly. Qwen3.5 4B
  independently determined and set the outlet flow and temperature inside its own
  tool-call trace and explained the energy balance — something Qwen2.5 3B did not do.
  Test 1 was exact; Test 2 was structurally correct with a small (~0.08 °C) arithmetic
  error in the temperature.
- **Reliability:** worse out of the box (two hard failures), then reliable after the
  fixes. The fixes are now in the code with regression tests.
- **Performance:** worse on this hardware — 7–8× slower and memory-saturating (swaps
  on 8 GB). On a 16 GB+ machine the latency would drop substantially.
- **What it still can't do perfectly:** exact arithmetic. Its 42.6 °C vs the exact
  42.523 °C shows the deterministic validator remains essential as the authority — it
  caught the error the model could not.
- **No cloud:** both tests ran strict-offline; the only blocked network attempt was
  the `api.openai.com` probe. No external AI service was used.

### Recommendation

**Keep Qwen3.5 4B as the default only if ~100 s/task latency and heavy memory use are
acceptable on the target hardware.** On this 8 GB Mac it reasons noticeably better but
is slow and swaps; on 16 GB+ it would likely be the better choice outright. Either
way, the deterministic validation engine stays the authority — it flagged Qwen3.5's
temperature error, which is the whole point of ProcessForge's design. A practical
setup is Qwen3.5 4B for quality on capable hardware, with the lighter model available
for fast, low-memory machines (both run through the same provider abstraction).

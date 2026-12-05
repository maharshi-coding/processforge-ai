# Evaluation: Qwen3.5 4B (Q4_K_M) on Windows / RTX 3060, vs Nemotron 3 Nano 4B

Controlled evaluation of `qwen3.5:4b-q4_K_M` through ProcessForge's existing agent, on
the **same** Windows / NVIDIA RTX 3060 machine as the Nemotron run, with the **real
local model only**, **strict offline** (cloud probe blocked and recorded), **no expected
answers** in any prompt, and `plan()` **ephemeral** (nothing approved or persisted).
Each of the three adiabatic-mixer tasks was run **3 independent times in fresh
contexts**. Raw per-attempt evidence (prompts, every tool call and argument, outputs,
provenance, validation, timing, VRAM) is in the JSON files beside this report;
`eval_harness.py` reproduces it.

## Environment & model

| | |
|---|---|
| Machine | Windows 11, **NVIDIA GeForce RTX 3060 Laptop GPU, 6 GB VRAM**, 16 GB RAM (identical to the Nemotron run) |
| NVIDIA driver / Ollama | 621.01 (CUDA UMD 13.5) / **0.40.19** |
| Model | `qwen3.5:4b-q4_K_M` — family **qwen35**, **4.2B** params, **Q4_K_M**, llama.cpp runner (digest d8b0f5e9760c, 3.3 GB) |
| Context window | 4096 (`PROCESSFORGE_NUM_CTX`) · reasoning `think=false` |
| Nemotron | **not deleted** — still installed for re-testing |

### GPU residency (verified)

`ollama ps` → **`100% GPU`**; `/api/ps` `size_vram` ≈ **3.14 GB**; `nvidia-smi` ≈ 4.2 GB
used / 1.8 GB free at ~92% util during generation. The 4.2B Q4_K_M model runs **entirely
on the RTX 3060 with no CPU offload and no swapping**. Warm throughput ≈ 72 tok/s;
per-task wall time ≈ **13.5–15.3 s**.

## What Qwen did (3 attempts per task; `temperature=0`, so attempts were consistent)

Independent ground truth (computed by the harness **after** inference): T1 3.00 kg/s /
**40.0000 °C**; T2 3.25 kg/s / **42.5231 °C**; T3 4.80 kg/s / **42.9375 °C**.

| Task | Outcome (×3) | Used `solve_energy_balance`? | Outlet set | vs ground truth | Validation |
|---|---|---|---|---|---|
| **1** | self-computed, wrong — **safeguard caught it** | **No** | 3.00 kg/s, **50.0 °C** | mass exact; **T +10 °C** | **FAILED** — energy residual −1.25e5 W (40%); 4 provenance values flagged |
| **2** | **solver, exact** | **Yes** | 3.25 kg/s, 42.5231 °C | exact (±7e-15 °C) | **VALIDATED** |
| **3** | **solver, exact** | **Yes** | 4.80 kg/s, 42.9375 °C | exact | **VALIDATED** |

**Zero tool errors across all 9 runs.** Qwen built a valid flowsheet (mixer + inlet
streams + product stream) every time, left unknowns unset until it filled them, ran
validation every time, and invented no pressures or compositions.

### The three kinds of "success", kept separate (Phase 4)

- **Deterministic-tool success (Tests 2 & 3, 6/9 attempts):** Qwen recognized the
  solver, called `solve_energy_balance(M1)`, and the **engine** produced the exact
  outlet. This is the intended path — the number is the tool's, not the model's.
- **Raw-LLM arithmetic, wrong (Test 1, 3/3 attempts):** Qwen did **not** call the
  solver; it computed the outlet itself and set **50 °C** — a plain mean of 20 and 80
  instead of the mass-weighted mean (40 °C). This is **not** counted as model accuracy.
- **Safeguard behavior (Test 1):** the deterministic validator flagged the energy
  imbalance (40% residual → completeness **FAILED**) and the provenance gate flagged the
  invented values; on apply they would be **stripped**. The wrong number cannot silently
  enter an approved project. Qwen did **not** self-correct after seeing the warning.

So Qwen is a reliable *tool-caller* but not a reliable *calculator*: when it reached for
the deterministic solver it was exact; when it did the arithmetic itself it erred, and
the safeguards — not the model — kept the result honest. No compatibility fix was needed
(the agent already had the nemotron whitespace fix, `think=false`, tool-call history
preservation, and the solver); Qwen worked on it out of the box.

## Head-to-head on the same RTX 3060 (Phase 7)

| Metric | **Qwen3.5 4B Q4_K_M** | **Nemotron 3 Nano 4B Q4_K_M** |
|---|---|---|
| 1. Full-task success (VALIDATED) | **6/9** (T2, T3) | **0/9** |
| — valid flowsheet built | **9/9** | 0/9 |
| 2. Correct engineering tool calls | **all** (0 errors in 9 runs) | first call only, then malformed/looped |
| 3. Invalid tool calls | **0** | many (whitespace-mangled args, then unparsed text) |
| 4. Invoked the deterministic solver | **6/9** (T2, T3) | **0/9** (never reached it) |
| 5. Invented engineering parameters | T1 outlet temp (50 °C) — **caught & would be stripped** | none reached (never built streams) |
| 6. Validation | VALIDATED 6/9, FAILED 3/9 (safeguard caught T1) | FAILED 9/9 |
| 7. Recovery from a calc error | No self-correction on T1 (safeguard caught it) | n/a |
| 8. Avg time / task | **~14 s** | incomplete (5–9 s to failure) |
| 9. VRAM (`size_vram`) | 3.14 GB | 2.82 GB |
| — total VRAM (nvidia-smi) | ~4.2 GB / 6 | ~3.2 GB / 6 |
| 10. System RAM | model in VRAM; host fine | same |
| 11. CPU offloading | **none** (100% GPU) | **none** (100% GPU) |
| 12. Failures / retries / timeouts | **0** | text-format dropout + intermittent Ollama 500 |

### Hardware vs model

The hardware is **identical** (same RTX 3060, same Ollama 0.40.19, both models fully
GPU-resident with no CPU offload). Nemotron even uses slightly *less* VRAM. So the gap
is **entirely a model difference**, not a hardware one: Qwen3.5 4B reliably performs
multi-step agentic tool-calling and uses the deterministic solver; Nemotron 3 Nano 4B,
through Ollama's `nemotron_h` path, does not.

## Recommendation

**Make `qwen3.5:4b-q4_K_M` the default** for ProcessForge on this Windows/RTX 3060
environment — it is the only one of the two that reliably drives the agent and the
deterministic solver, and it fits entirely in GPU. Done: the config default now points
to it. Model selection stays fully configurable via `PROCESSFORGE_MODEL`, so Nemotron
(still installed) can be re-tested at any time — e.g. after a newer Ollama/Nemotron
build improves `nemotron_h` tool-calling.

The evaluation also reconfirms the core design: even the stronger model made a raw
arithmetic error (Test 1), and the deterministic validation + provenance engine — not
the model — remained the authority that caught it.

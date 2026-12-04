# Making the deterministic solver the authority (Qwen Test 1 fix)

Follow-up to [`MODEL_COMPARISON.md`](MODEL_COMPARISON.md). The baseline Qwen run on the
RTX 3060 validated **6/9** attempts; Test 1 failed all three. This change raises the
workflow to **9/9 validated** *without changing the model or its raw behavior*, by making
the deterministic engine — not the model's arithmetic — the authority for supported
calculations. Evidence: [`with_reconciliation/`](with_reconciliation) (reconciliation
on, the new default) vs the baseline `test*.json` in this folder (reconciliation did not
yet exist, so those are the raw-model result).

## 1. Root cause of the Test 1 failure (it was not weak math)

From `../test1_adiabatic_mix.json`, attempt 1, verbatim:

- The model built M1, F1, F2 and set **`P1.temperature = 50 °C` directly inside
  `add_stream`** — it never called `solve_energy_balance`. 50 °C is a plain mean of 20
  and 80; the mass-weighted (correct) value is 40 °C. → a **tool-selection** failure.
- Its own final summary then said: *"the outlet temperature should be (2×20 + 1×80)/3 =
  40 °C … P1's temperature was incorrectly set to 50 °C instead of the calculated 40 °C."*
  It **diagnosed the error correctly but issued no corrective tool call**. → a
  **validation-driven-recovery** gap.

So the model's *reasoning* reached 40 °C; its *execution* set 50 °C and never recovered.
The existing safeguards already did their job — the deterministic validator flagged the
energy balance (−1.25e5 W, 40%; completeness **FAILED**) and the provenance gate marked
the 50 °C `derived_unverified` (it would be stripped on apply) and the invented pressure
`unsupported_ai`. The wrong value could never persist. But the workflow failed *safe*
instead of producing the correct answer.

## 2. The fix — a bounded deterministic reconciliation pass

`Orchestrator.plan`, after the model's turn, runs one deterministic pass
(`AgentConfig.deterministic_reconcile`, default on). For each node with exactly one
outlet whose outlet mass flow / temperature the model left **unknown** or set to a value
that **failed verification** — and that the **user did not provide** — it:

1. invokes the deterministic `solve_energy_balance` tool to compute the authoritative
   outlet value and set it on the preview;
2. injects a `solve_energy_balance` proposal so `apply()` persists the deterministic
   value, not the model's flagged one;
3. records the model's original value and the solver's value in
   `AgentResult.reconciliations` (surfaced in the API); the raw model trace is untouched.

Nodes no deterministic tool can solve are reported `"unsupported"`, never silently
guessed. It is a single pass with **no extra model inference**, so it cannot loop. This
is a workflow-level protection — not "tell the model to calculate more carefully."

## 3. Before / after (3 attempts per task, qwen3.5:4b-q4_K_M, RTX 3060)

| Task | Raw model (unchanged) | Reconciled? | Workflow result | Outlet (final) |
|---|---|---|---|---|
| 1 | **self-computed 50 °C — wrong** (3/3) | **yes 3/3** | **VALIDATED (3/3)** | 40.0000 °C (`derived_verified`) |
| 2 | delegated to solver (3/3) | no (not needed) | VALIDATED (3/3) | 42.5231 °C |
| 3 | delegated to solver (3/3) | no (not needed) | VALIDATED (3/3) | 42.9375 °C |

- **Raw-model vs workflow (kept separate):** raw-model success is still 6/9 (Test 1 the
  model self-computes wrong every time); the deterministic workflow success is **9/9**.
  The reconciliation did **not** alter the model's raw output — Test 1's 50 °C is still
  recorded as the model's value; the authoritative 40 °C comes from the solver.
- **Reconciliation fired only where needed:** Test 1 (3/3), never on Tests 2/3 where the
  model already used the solver (no double-solving, no duplicate proposal).
- **Provenance / safeguards:** every final outlet is `derived_verified` and unflagged;
  user-provided outlet values are never overridden; an outlet derived from a fabricated
  inlet stays `derived_unverified` and is stripped on apply (regression-tested); failed /
  unsupported cases keep completeness FAILED / INCOMPLETE; the engineer approval gate is
  unchanged.
- **0 tool execution errors** across all 9 runs.

## 4. Performance (Phase 5)

| | Baseline (raw) | With reconciliation |
|---|---|---|
| Per-task wall time | ~13.5–15.3 s | ~13.2–20.9 s (median ~14 s) |
| Extra model calls from reconciliation | — | **0** |
| VRAM / processor | 3.14 GB / 100% GPU | 3.14 GB / 100% GPU |

The reconciliation adds a deterministic solve + provenance pass (sub-millisecond to a
few ms), **no model inference**. The wall-time spread is model inference variance (some
attempts emitted 6 tool calls, some 8), not reconciliation overhead. Net: reliability
improved 6/9 → 9/9 with no measurable latency cost and no change to GPU footprint. Qwen
stays the active model; inference stays fully local on the RTX 3060.

## 5. Regression tests added (`tests/test_agent.py`)

Correct deterministic solver selection and correction of a wrong outlet temperature
(50 → 40, VALIDATED, original preserved, proposal injected, `derived_verified`); filling
an unknown outlet; transparent `"unsupported"` reporting when an inlet lacks a
temperature (nothing invented, INCOMPLETE); respecting a user-provided outlet value;
preservation of the provenance safeguard on a fabricated inlet; no-op when the model
already used the solver; and the `deterministic_reconcile=False` path preserving the raw
model result for benchmarking.

## 6. Remaining limitations

- Reconciliation covers single-outlet, sensible-heat-solvable nodes (the same scope as
  `solve_energy_balance`): mixers and single-stream heaters/coolers with a duty. Nodes
  needing VLE, reaction, multi-outlet splits, or multi-side exchangers are reported
  `"unsupported"`, not solved — by design (no new thermodynamics added here).
- It does not make the *model* prefer the solver; it makes the *system* reliable
  regardless. The raw model still self-computes on Test 1-style phrasing; that is
  reported honestly rather than hidden.
- When inlet heat capacities differ, the solver's outlet cp is a documented
  mass-flow-weighted-mean assumption; if it does not match a user value it is flagged and
  requires engineer approval (the safeguard, working as intended).

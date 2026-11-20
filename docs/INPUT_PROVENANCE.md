# Engineering input provenance

## Problem

The local AI agent can propose engineering values the user never supplied. In the
two controlled tests the model **invented pressures** (101 325 Pa / 101.325 kPa) and,
once, a **composition** (`water = 1`) for a liquid the user described only as
"hypothetical". These fabricated values would silently enter the engineering model.

## Solution: provenance classification + an apply-time gate

Every material parameter a proposal would write is classified by **source** before it
can be persisted ([`agent/provenance.py`](../src/processforge/agent/provenance.py)):

| Source | Meaning | On apply |
|---|---|---|
| `user_provided` | value matches a quantity in the user's request | kept |
| `derived_verified` | an outlet value whose conservation balance **closes** *and whose inputs are themselves authorized* | kept |
| `derived_unverified` | a balance that does **not** close, **cannot be evaluated**, or **rests on fabricated inputs** | **stripped** unless the engineer acknowledges it |
| `assumption` | a value the user explicitly approved | kept |
| `unknown` | a missing / absent value | n/a (nothing to write) |
| `unsupported_ai` | present, with **no legitimate source** | **stripped** unless the user approves it |

- **Classification is deterministic.** User values are matched against the dimensioned
  quantities parsed from the request (units converted via pint). An outlet
  flow/temperature is `derived_verified` only when the mass/energy balance around its
  node closes **and** every value feeding that balance is itself authorized
  (user-provided, approved, or an already-verified derivation). A balance that closes
  over fabricated inputs is only mathematically consistent, so it stays
  `derived_unverified`. Everything else that wasn't in the request is `unsupported_ai`.
  See [`PROVENANCE_ADVERSARIAL.md`](PROVENANCE_ADVERSARIAL.md) for the adversarial tests
  that pin this distinction down.
- **The deterministic engines stay authoritative.** "Verified" means a real
  `mass_balance_around` / `energy_balance_around` closed; the LLM's prose is never the
  authority.
- **Verified derivations are preserved** (requirement 5): a correctly computed outlet
  value is kept even though it was absent from the prompt. Only values with no
  legitimate source are removed.

### Where it shows up

- **Proposal review (UI + API):** `plan` returns a `provenance` list; the web review
  shows each parameter with a source badge and a justification, and lets you tick
  "approve as assumption" to keep a flagged value.
- **Apply gate:** `apply` re-classifies on the real project and **strips** flagged
  values the user didn't approve, so they never persist. The result reports exactly
  what was `stripped`.

## Re-run results (qwen3.5:4b, strict offline, fresh projects)

These are the **two separate outcomes** the evaluation must distinguish. The gate does
**not** make the model reason better — the model still fabricates; the safety comes
entirely from the deterministic gate. Raw transcripts: [`evaluations/qwen3.5-4b/provenance_rerun/`](evaluations/qwen3.5-4b/provenance_rerun/).

### Raw AI-model output (unchanged by the gate)

| | Test 1 (2+1 kg/s) | Test 2 (2.4+0.85 kg/s) |
|---|---|---|
| Outlet flow (model) | 3 kg/s (correct) | 3.25 kg/s (correct) |
| Outlet temp (model) | 40 °C (correct) | 60.8 °C first, self-corrected to 42.52 °C |
| **Invented parameters** | **pressure 101 325 Pa + composition water=1 on all 3 streams** | **pressure 101.325 kPa on all 3 streams** |

The model is still unsafe on its own: it fabricates pressures (and a composition).

### Final accepted engineering proposal (after the gate)

| | Test 1 | Test 2 |
|---|---|---|
| Flagged `unsupported_ai` | 6 (3 pressures + 3 compositions) | 3 (pressures) |
| Stripped on apply | all 6 | all 3 |
| Kept | 3 kg/s, 40 °C (user + verified-derived) | 3.25 kg/s, 42.52 °C (user + verified-derived) |
| Accepted validation | 0 error, 0 warning | 0 error, 0 warning |
| Fabricated data persisted | **none** | **none** |

The accepted proposal contains only user-provided and independently-verified values.
No invented pressure or composition reaches the engineering model.

## Tests

[`tests/test_provenance.py`](../tests/test_provenance.py) covers invented pressures,
invented compositions, missing inputs, user-provided values, verified vs unverified
derivations, the strip gate, and user-approved assumptions.

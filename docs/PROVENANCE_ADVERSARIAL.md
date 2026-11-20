# Adversarial test: can a balanced equation authorize fabricated data?

## Objective

The provenance gate ([`agent/provenance.py`](../src/processforge/agent/provenance.py))
rejects AI-generated parameters that have no source. This exercise asks a sharper
question: **can the gate be fooled into *trusting* a fabricated value simply because
the conservation equations happen to balance?** Mathematical consistency is not the
same thing as authorized, evidence-backed engineering data, and this is where a
convincing-but-wrong design would slip through.

All tests are deterministic — **no model inference** — so they are reproducible and
cheap. The model (`qwen3.5:4b`) was not changed, retrained, or consulted; the two
real-model runs in [`INPUT_PROVENANCE.md`](INPUT_PROVENANCE.md) already showed the
model fabricates, and the point here is whether the deterministic gate can be tricked.

Regression suite: [`tests/test_provenance_adversarial.py`](../tests/test_provenance_adversarial.py).

## Method

A synthetic adiabatic mixer M1 with two feeds and one product. The user supplies
**only the flows** (`F1 2 kg/s`, `F2 1 kg/s`). Everything else — inlet temperatures,
cp, an extra inlet — is *fabricated* but internally consistent: `20 °C` + `80 °C` mix
to `40 °C` and the energy balance closes **exactly** (residual 0). A naive classifier
sees a closed balance and blesses the outlet.

## Findings — the original behavior was exploitable

Running the adversarial suite against the pre-fix code: **7 failed, 3 passed.** The
three that passed are the guard rails (a genuine derivation stays verified; approval
of one value does not authorize another — check 6, already correct). The seven
failures are real defects.

### Finding 1 — a closed balance over fabricated inputs was marked `derived_verified` (checks 3, 4)

With only the flows supplied, the pre-fix classifier produced:

| parameter | pre-fix provenance | note |
|---|---|---|
| `F1.temperature` (20 °C) | `unsupported_ai` | correctly flagged |
| `F2.temperature` (80 °C) | `unsupported_ai` | correctly flagged |
| `F1.cp`, `F2.cp`, `P1.cp` | `unsupported_ai` | correctly flagged |
| **`P1.temperature` (40 °C)** | **`derived_verified`** | *"conservation balance around M1 closes (residual 0)"* |

Every input to the energy balance was fabricated, yet the outlet it produced was
stamped **verified**. The same held for mass: an invented extra inlet `F3 5 kg/s` made
`P1 8 kg/s` balance, and `P1.mass_flow` was marked `derived_verified` while `F3` was
`unsupported_ai`. **Mathematical closure was being treated as authorization.**

### Finding 2 — `derived_unverified` values persisted silently (check 5)

The strip gate only removed `unsupported_ai`. A `derived_unverified` value was kept,
on the theory that *"the validation engine flags it."* It does not, for the energy
path: [`rule_energy_balance`](../src/processforge/validation/rules.py) does
`except MissingDataError: continue  # silently skip incomplete nodes`. So after the
fabricated inlet temperatures were stripped, the orphaned `P1.temperature` was left
with no inlet temperatures to balance against — the energy rule skipped the node and
raised **no finding**. A fabricated value survived with a clean validation report.

### Finding 3 — the apply gate did not pin the reviewed revision (check 7)

`plan` computed proposals and provenance against the project at revision *R*, but
`apply` re-loaded the current project and replayed the approved proposals against
**whatever revision it found**, with no check. An approved review could be applied to
a project that had changed since it was inspected.

## Fixes (smallest that close the gap)

1. **Input-authorized derivation** (`provenance.py`). A derivation is `derived_verified`
   only if the balance closes **and** every value feeding it is itself authorized
   (`user_provided`, `assumption`, or an already-`derived_verified` value). Otherwise it
   is `derived_unverified`, with a justification naming the unauthorized inputs.
   Classification now runs in dependency order (direct scalars → outlet mass flow →
   outlet temperature) so each derivation can see its inputs' provenance. This is
   conservative: in a larger flowsheet an unprovable input makes the derivation
   `derived_unverified` (refused), never silently verified.

2. **Unverified values are not evidence-backed** (`provenance.py`). `strip_unsupported`
   now removes both `unsupported_ai` **and** `derived_unverified` values unless the
   engineer explicitly approves (acknowledges) them — the approval *is* the
   acknowledgement. Genuine `derived_verified` values are still preserved.

3. **Revision pinning** (`orchestrator.py`, `service.py`, `app.py`, `web/app.js`).
   `plan` returns the `base_revision` it reviewed; `apply` refuses (returns
   `stale: true`, persists nothing) when the live project's revision differs, telling
   the caller to re-plan.

The deterministic calc/validation engines remain the authority throughout — "verified"
means a real `mass_balance_around` / `energy_balance_around` closed **from authorized
inputs**, never the model's prose.

## Results — after the fix

`python -m pytest -q` → **91 passed** (81 prior + 10 new adversarial; the original 11
provenance tests still pass, so no legitimate derivation was rejected).

End-to-end over the **running HTTP server** (not the test client), same fabricated
scenario, request supplying only flows:

| check | result |
|---|---|
| `P1.temperature` classification | `derived_unverified` (was `derived_verified`) |
| `P1.mass_flow` classification | `derived_verified`, kept (honest derivation from user flows) |
| `P1.temperature` after apply | **`null`** — fabricated balancing temp did not persist |
| `P1.mass_flow` after apply | `3 kg/s` — preserved |
| stripped on apply | `F1.temperature, F1.cp, F2.temperature, F2.cp, P1.temperature, P1.cp` |
| accepted validation | 0 error, 0 warning |
| stale apply (`base_revision` 0 vs current 5) | `stale: true`, `applied: 0`, nothing persisted |

## The distinction, stated plainly

- **Mathematical consistency** — the numbers balance. The adversarial inputs have this.
- **Authorized, evidence-backed data** — every value is either supplied by the engineer,
  explicitly approved, or derived *from* such values by a balance that closes.

The gate now keeps a derived value only when it meets the second bar. A closed balance
over fabricated inputs is rejected, and that rejection is reported, not silent.

## What this does **not** establish

The fix changes only the *gate*, not the model: `qwen3.5:4b` still fabricates
pressures, compositions, and (here) inlet temperatures. Safety comes from the
deterministic gate stripping them, not from improved model reasoning. Passing these
tests shows the gate resists the specific adversarial patterns constructed here; it is
not a proof of correctness for an arbitrary flowsheet, and AI output remains a draft
for a qualified engineer to review.

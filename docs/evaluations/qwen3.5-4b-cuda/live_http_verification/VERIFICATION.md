# Live Qwen HTTP verification (RTX 3060)

Two fresh temporary projects driven through the **running FastAPI server** with the real
`qwen3.5:4b-q4_K_M` model, 100% on the RTX 3060 (3.1 GB resident, `nvidia-smi` 4160/6144
MiB, context 4096, llamacpp runner). Neither project was applied or persisted — each was
planned, captured, and deleted. Raw HTTP responses: [`live_mixer_supported.raw.json`](live_mixer_supported.raw.json),
[`live_reactor_unsupported.raw.json`](live_reactor_unsupported.raw.json); machine summary:
[`summary.json`](summary.json). Reproduce with [`run_live_http.py`](run_live_http.py)
while the server is up.

Run against the audited code (solver-level governing-equation guard + mandatory
`base_revision`). `active_model=qwen3.5:4b-q4_K_M`, `provider=ollama`, `is_language_model=true`.

## 1. Supported adiabatic mixer — reaches a validated, reviewable proposal
Request: two inlets (F1 2 kg/s @ 20 °C, F2 1 kg/s @ 80 °C, cp 4.18 kJ/kg·K), unknown
single outlet P1. Wall time **13.1 s**.

- Raw model tool calls: `add_equipment, add_stream×3, solve_energy_balance, set_stream, run_validation` — **the model itself delegated to the deterministic solver**; every call `ok`.
- Proposals (engineer-reviewable, not applied): `add_equipment, add_stream×3, solve_energy_balance, set_stream`.
- Completeness: **validated** — all required checks executed and passed.
- Outlet provenance: `P1.mass_flow = derived_verified`, `P1.temperature = derived_verified`.
- Reconciliations: none needed (the model used the solver), so no double-solve.

The mixer produces a correctly validated, human-reviewable proposal with an
evidence-backed derived outlet.

## 2. Unsupported reactor — no fabricated solver result
Request: reactor R1, feed F1 3 kg/s @ 25 °C, exothermic reaction; determine the outlet.
Wall time **10.3 s**.

- Raw model tool calls: `add_equipment, add_stream×2, solve_energy_balance, run_mass_balance`.
- **`solve_energy_balance` executed `ok=false`** — the deterministic solver *refused* the
  reactor (`reactor involves reaction or phase behaviour the sensible-heat solver does not
  model`). The model-invoked tool could not manufacture a reactor outlet.
- Proposals: `add_equipment, add_stream×2` only — **no `solve_energy_balance` proposal**,
  so no deterministic outlet is proposed for persistence.
- Reconciliation: R1 reported **`unsupported`** (same reason) — the automatic pass refused too.
- Completeness: **failed**; `P1.temperature = derived_unverified` (flagged, stripped on
  apply unless explicitly approved); invented `P1.pressure = unsupported_ai`.

The reactor receives **no fabricated solver result**: the solver refused it over the real
model+HTTP path, nothing verified was proposed, and the project is reported FAILED rather
than a false VALIDATED.

## Note / limitation
ProcessForge does not model reaction enthalpy (out of scope). The safeguard ensures the
*deterministic solver* never fabricates a reactor outlet and the project is not falsely
validated; it does not compute the true reacted outlet temperature. Determining that
requires reaction thermodynamics the engine deliberately does not include.

# Test results

All results below were produced by actually running the suite on this machine
(macOS, Apple Silicon, Python 3.12.16). Reproduce with:

```bash
.venv/bin/pytest -q --cov=processforge --cov-report=term-missing
```

## Latest run

```
42 passed, 1 warning in 0.57s
TOTAL coverage: 79%  (1483 statements, 307 missed)
```

The one warning is Starlette noting that its `TestClient` prefers `httpx2`; it does
not affect results.

## Coverage by area (highlights)

| Module | Coverage | Note |
|---|---|---|
| `validation/engine.py`, `findings.py` | 100% | |
| `agent/orchestrator.py` | 100% | plan/apply, bounds, approval gate |
| `domain/models.py` | 97% | |
| `domain/units.py` | 97% | |
| `calc/balances.py` | 89% | mass/energy, provenance |
| `api/app.py` | 94% | endpoints via TestClient |
| `ai/offline_planner.py` | 98% | |
| `ai/ollama_provider.py` | 38% | **not** exercised — no Ollama on this host |
| `cli.py` | 0% | exercised manually (see below), not in pytest |

## Test categories

| Category | File | What it checks |
|---|---|---|
| Units / dimensions | `test_units.py` | conversions, invalid units, dimension guards |
| Domain model | `test_domain.py` | wrong-dimension rejection, dup ids, graph helpers |
| Mass/energy balance | `test_balances.py` | closing & non-closing balances, component balance, duty, missing-cp error, composition normalization |
| Validation engine | `test_validation.py` | clean demo, structural errors, mass imbalance, warning-vs-error severity |
| Persistence | `test_persistence.py` | save/load round-trip, revision history, **staleness/change-impact** |
| Agent | `test_agent.py` | offline plan→apply, approval gate, **prompt-injection resistance**, step & tool-call bounds |
| Security | `test_security.py` | path jail, symlink escape, **strict-offline network block**, offline model unavailability |
| API | `test_api.py` | health/status, CRUD, validation, mass balance, agent plan/apply, 400 on bad input |

## Manually executed (outside pytest)

- `processforge demo` → mass balance 3.0=3.0 balanced; energy balance 63200 W in=out
  balanced; validation `{'error':0,'warning':0,'info':0}`.
- `processforge preflight` → READY (required checks pass; Ollama optional/absent).
- `scripts/offline_acceptance.py` → PASS (see `OFFLINE.md`).
- Static UI + API served via ASGI: `GET /`, `/app.js`, `/styles.css` → 200; agent
  plan/apply through the HTTP layer builds a 4-equipment flowsheet.

## Blocked / untested (stated honestly)

- **Live local LLM** (Ollama tool-calling): the adapter is implemented but not run —
  no Ollama/model on this host. Marked low-coverage above.
- **Browser E2E** (Playwright): not run here; the live preview server was held by a
  macOS first-run approval. UI verified via served assets + ASGI API instead.
- **Cross-platform** (Windows/Linux): only macOS/Apple-Silicon exercised.
- **Energy-balance generality**: only the sensible-heat model is implemented and
  tested; latent heat / reactions are out of scope for V1.

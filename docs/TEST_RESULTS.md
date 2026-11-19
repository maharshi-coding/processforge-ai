# Test results

All results below were produced by actually running the suite on this machine
(macOS 27.0.1, Apple M2, 8 GB, Python 3.12.16). Reproduce with:

```bash
.venv/bin/pytest -q --cov=processforge --cov-report=term-missing
```

## Latest run

```
64 passed, 1 warning in ~18s
TOTAL coverage: 86%  (2014 statements, 277 missed)
```

The one warning is Starlette noting that its `TestClient` prefers `httpx2`; it does
not affect results.

## Coverage by area (highlights)

| Module | Coverage | Note |
|---|---|---|
| `agent/orchestrator.py` | 100% | plan/apply, bounds, approval gate, generation cap |
| `validation/engine.py`, `findings.py` | 100% | |
| `export/csv_export.py` | 100% | |
| `export/report.py` | 98% | bundle, balances, skip reasons |
| `export/jsonio.py` | 97% | round-trip + import error paths |
| `export/svg_export.py` | 95% | layered layout, well-formed XML |
| `domain/models.py`, `domain/units.py` | 97% | |
| `api/app.py` | 96% | endpoints via TestClient (incl. export/import) |
| `api/service.py` | 95% | |
| `export/pdf_export.py` | 79% | PDF bytes verified; some table-style branches unhit |
| `ai/ollama_provider.py` | 77% | HTTP paths exercised live (not in pytest), not mocked |
| `cli.py` | 48% | demo/export/import covered in pytest; serve/setup run manually |

## Test categories

| Category | File | What it checks |
|---|---|---|
| Units / dimensions | `test_units.py` | conversions, invalid units, dimension guards |
| Domain model | `test_domain.py` | wrong-dimension rejection, dup ids, graph helpers |
| Mass/energy balance | `test_balances.py` | closing & non-closing balances, duty, missing-cp error |
| Validation engine | `test_validation.py` | clean demo, structural errors, severity levels |
| Persistence | `test_persistence.py` | save/load round-trip, revision history, **staleness** |
| Agent | `test_agent.py` | offline plan→apply, approval gate, **prompt-injection resistance**, step & tool-call bounds, **generation-bound plumbing**, **`"null"`-ref coercion** |
| Security | `test_security.py` | path jail, symlink escape, **strict-offline network block** |
| API | `test_api.py` | health/status, CRUD, validation, mass balance, agent, 400s |
| Export API | `test_api_export.py` | CSV/SVG/PDF/JSON content types + disposition, import, 400s |
| Export core | `test_export.py` | CSV units, well-formed SVG, `%PDF`, report bundle, JSON round-trip, import rejects bad payloads |
| CLI | `test_cli.py` | demo→export→import round-trip, pdf-needs-`--out`, unknown-project error |

## Manually executed (outside pytest, actually run)

- `processforge demo` → mass balance 3.0=3.0 balanced; energy 63200 W in=out balanced;
  validation `{'error':0,'warning':0,'info':0}`.
- `processforge setup` and `scripts/install.sh` → READY; all preflight checks pass,
  local model `qwen2.5:3b` detected.
- **Local LLM benchmark** (`docs/results/benchmark.py`) → 4/4 tasks, 100% tool-call
  success, mean 4.05 s/task. See [`MODEL_BENCHMARKS.md`](MODEL_BENCHMARKS.md).
- **Offline acceptance** (planner) → PASS; **offline acceptance (real LLM)**
  (`scripts/offline_llm_acceptance.py`) → PASS. See [`OFFLINE.md`](OFFLINE.md).
- **Web UI, end-to-end in the built-in browser**: created/opened a project, rendered
  the flowsheet, ran the AI assistant against the **real local model**, reviewed and
  **approved** a proposed change (project → rev 5), ran validation (2 errors rendered),
  checked the Status view, and rendered the server-side SVG export. A low-contrast SVG
  bug found during this pass was fixed and re-verified.

## Blocked / not done (stated honestly)

- **Playwright / CI browser automation**: not added. The UI was verified interactively
  in the built-in browser, not by an automated browser test in CI.
- **Cross-platform**: only macOS / Apple Silicon exercised (no Windows/Linux run here).
- **Cloud model comparison**: none run (no credentials; product does not need cloud).
- **Energy-balance generality**: only the sensible-heat model is implemented/tested;
  latent heat and reactions are out of scope for V1.

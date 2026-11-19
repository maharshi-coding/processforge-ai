# Scientific scope & known gaps (V1 alpha)

Being explicit about what ProcessForge does **not** do is part of making it
trustworthy. None of the below is hidden behind a convincing UI.

## Scientific scope

**Supported (deterministic, tested):**
- Unit conversion & dimensional consistency (pint-backed).
- Composition normalization with range checks.
- Overall and per-component **mass balance** around a node.
- **Sensible-heat energy balance** (`m·cp·ΔT`) with explicit, attached assumptions
  and a configurable reference temperature; optional equipment duty/power term.
- Graph/topology validation (ports, dangling edges, duplicate ids).

**Not supported in V1 (do not rely on these):**
- Rigorous thermodynamics: no VLE, no equation-of-state property estimation, no
  activity models. cp values are user/stated inputs, not predicted.
- Reaction kinetics, equilibrium conversion, or reactor sizing.
- Latent heat, phase change, pressure–enthalpy effects in the energy balance.
- Heat-exchanger rating/utility side (modelled single-sided with a duty parameter).
- Pressure-drop / hydraulics, pumps/compressor power from first principles.
- Dynamic / transient simulation.

## Product gaps (implemented vs planned)

| Area | V1 status |
|---|---|
| Native project format (JSON `.pfproj`) + revision history | ✅ implemented |
| JSON import (validated, migrated) / export | ✅ implemented + tested |
| CSV equipment/stream export | ✅ implemented + tested |
| SVG flowsheet export | ✅ implemented + tested (rendered in-browser) |
| PDF engineering summary report | ✅ implemented + tested (reportlab, BSD) |
| Local LLM tool-calling (Ollama) | ✅ implemented **and benchmarked** on this machine (`qwen2.5:3b`) — see `MODEL_BENCHMARKS.md` |
| Offline rule-based planner | ✅ implemented, tested |
| Web UI (end-to-end in a real browser) | ✅ verified in the built-in browser pane (build/plan/approve/validate/export) |
| Guided first-run (`processforge setup`, `scripts/install.sh`) | ✅ implemented + tested |
| DEXPI / simulator adapters | ⛔ out of scope (would require spec validation; no fabricated compliance) |
| Flowsheet drag-to-reposition (persisted layout) | ⛔ planned; V1 auto-lays-out and supports selection/inspection |
| Multi-user auth, audit log hardening | ⛔ future (single trusted local user assumed) |
| Content-addressed inference caching, model routing | ⛔ future (hooks exist via provider abstraction) |
| Playwright/CI browser automation | ⛔ not added; UI verified interactively in the built-in browser, not in CI |

## Safety stance

AI-generated content is always a **draft for human review**. ProcessForge never
represents AI output — including any future hazard register — as a certified HAZOP,
validated relief-system calculation, or construction-ready design. A passing test
suite does not establish the correctness of a plant. Qualified engineers must review
every result.

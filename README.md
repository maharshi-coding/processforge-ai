# ProcessForge AI

**Private engineering intelligence. Local AI. No mandatory cloud. Transparent
calculations. Secure offline productivity.**

ProcessForge AI is an offline-first workspace for chemical and process engineering.
It pairs a **deterministic** scientific core (unit-safe calculations and a
validation engine that is the authority on correctness) with an **optional, local**
AI assistant that proposes changes to your project through typed tools — changes you
review and approve before anything is written.

> **Status: V1 alpha.** This is working software with a tested deterministic core,
> a provider-independent AI engine, a strict offline mode, and a usable local web
> UI. It is **not** a validated industrial simulator and makes **no** safety
> certification claims. See [Scope & limitations](#scope--limitations).

This is original software (Apache-2.0). It does **not** fork, vendor, or derive from
any other engineering codebase — see [`docs/PROVENANCE.md`](docs/PROVENANCE.md).

---

## Why

Cloud AI "engineering copilots" send your flowsheets and design data to a third
party and bill per token. ProcessForge inverts that:

- **Deterministic first.** Mass balances, unit conversions, and consistency checks
  run in verifiable Python — never delegated to a language model.
- **AI is optional and local.** The assistant talks to a local runtime (Ollama or
  any OpenAI-compatible endpoint). No API key is required to run the product.
- **Offline by design.** A strict offline mode fails *closed*: it blocks outbound
  network calls at the application boundary so your data stays on the machine.

## Architecture (modular monolith)

```
src/processforge/
  domain/        typed models (Project, Equipment, Stream) + pint unit system
  calc/          deterministic engines: composition, mass balance, energy balance
  validation/    structured findings engine (the authority on supported checks)
  persistence/   JSON project format + SQLite index, schema versioning/migration
  ai/            provider-independent engine: Ollama / OpenAI-compatible / offline
  agent/         bounded tool-calling orchestrator (read-only default, approval gate)
  export/        CSV / SVG flowsheet / PDF report / validated JSON import-export
  security/      strict-offline network guard, workspace path jail
  api/           FastAPI local service (binds to loopback)
  cli.py         command-line entry point
web/             dependency-free local UI (no CDN, works offline)
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full design and trust
boundaries.

## Install

**One command** (creates the venv, installs, starts a local model server if you
have one, pulls a small model, and runs the readiness check — no sudo):

```bash
./scripts/install.sh
```

Or manually (Python 3.11+, 3.12 recommended; uses [`uv`](https://docs.astral.sh/uv/),
but `pip`/`venv` works too):

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

Then run the guided first-run check (hardware, local model, offline readiness):

```bash
.venv/bin/processforge setup
```

## Run

Start the local app (binds to 127.0.0.1 only) and open `http://127.0.0.1:8765`:

```bash
.venv/bin/processforge serve
```

Build the bundled demo project from the CLI, run calculations and validation:

```bash
.venv/bin/processforge demo
```

Export a project (also available as buttons in the web UI) or import one:

```bash
.venv/bin/processforge export <project_id> --format pdf --out report.pdf
.venv/bin/processforge export <project_id> --format streams-csv
.venv/bin/processforge import project.json
```

Formats: `streams-csv`, `equipment-csv`, `svg` (flowsheet), `pdf` (full engineering
summary), `json`. Every report states its assumptions, units, validation findings,
revision, timestamp, and the calculations ProcessForge does **not** perform.

## Offline & strict mode

Once dependencies (and, if you want AI, a local model) are installed, all supported
functions work with the network disabled. Strict offline mode additionally blocks
application-initiated outbound connections to anything other than approved local
endpoints. Application-level blocking is **defense in depth, not a security
boundary** — pair it with host firewall/sandbox rules for confidential data. See
[`docs/SECURITY.md`](docs/SECURITY.md) and [`docs/OFFLINE.md`](docs/OFFLINE.md).

## Local AI

ProcessForge needs **no** cloud credentials. To enable the AI assistant, install a
local runtime and pull a small tool-capable model, e.g.:

```bash
# install Ollama from https://ollama.com, then:
ollama pull qwen3.5:4b-q4_K_M
```

`qwen3.5:4b-q4_K_M` is the default. On a Windows / NVIDIA RTX 3060 (6 GB) it drove the
agent through all three mixer tasks with zero tool errors and used the deterministic
`solve_energy_balance` tool, fully GPU-resident — markedly more reliable than
`nemotron-3-nano:4b` on the same machine. See
[`docs/evaluations/qwen3.5-4b-cuda/MODEL_COMPARISON.md`](docs/evaluations/qwen3.5-4b-cuda/MODEL_COMPARISON.md)
and [`docs/evaluations/nemotron-3-nano-4b/MODEL_COMPARISON.md`](docs/evaluations/nemotron-3-nano-4b/MODEL_COMPARISON.md).
The earlier macOS/MLX `qwen3.5:4b` run (a reasoning model) is kept for reference: it
independently solved the outlet mass flow and temperature of two mixing problems
within its own tool-call trace — better engineering reasoning than the earlier
`qwen2.5:3b` — but it is slower (~100 s/task) and memory-heavy on an 8 GB Mac, and the
deterministic validator still caught a small arithmetic error it made. Full head-to-head
results and the raw transcripts are in
[`docs/evaluations/qwen3.5-4b/MODEL_COMPARISON.md`](docs/evaluations/qwen3.5-4b/MODEL_COMPARISON.md);
the earlier `qwen2.5:3b` numbers are in [`docs/MODEL_BENCHMARKS.md`](docs/MODEL_BENCHMARKS.md),
and [`docs/LOCAL_AI.md`](docs/LOCAL_AI.md) explains the integration. On a lighter machine,
set `PROCESSFORGE_MODEL` to a smaller model — every AI operation goes through the same
provider abstraction.

Model weights are **not** bundled and each has its own license — review it before
commercial use ([`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)). When no model
is available, a **labeled, rule-based offline planner** drives the same engineering
tools so the end-to-end workflow still runs deterministically. The planner is **not**
an LLM and is clearly identified as such in every response and audit record.

## Scope & limitations

- Supported calculations: unit conversion, composition normalization, overall and
  per-component **mass balance**, and a simple sensible-heat **energy balance** with
  explicit assumptions. These are intentionally transparent, not a rigorous
  thermodynamic package.
- No rigorous VLE/thermo property estimation, no reaction kinetics, no rating of
  heat-exchanger utility sides (modelled single-sided with a duty parameter in V1).
- AI output is always a **draft for human review**. A passing test suite does not
  establish the correctness of a plant.

## Tests

```bash
.venv/bin/pytest
```

Test categories, coverage, and actual results are in
[`docs/TEST_RESULTS.md`](docs/TEST_RESULTS.md).

## License

Apache-2.0 (see [`LICENSE`](LICENSE)). You own your project data; nothing is
transmitted off-machine by default.

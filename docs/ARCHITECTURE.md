# Architecture

ProcessForge AI is a **modular monolith**: one installable Python package with
clearly separated modules, plus a dependency-free web UI. One process, easy to
install offline, easy to debug. No microservices in V1.

## Layered design

```
          ┌────────────────────────────────────────────┐
  web/    │  dependency-free SPA (no CDN, no build step) │
          └───────────────┬────────────────────────────┘
                          │ HTTP (loopback)
          ┌───────────────▼────────────────────────────┐
  api/    │  FastAPI app  ·  ProcessForgeService facade  │
          └───────────────┬────────────────────────────┘
          ┌───────────────▼───────────┐  ┌──────────────┐
  agent/  │ Orchestrator (bounded,     │  │  ai/         │
          │ approval-gated) + tools    │◄─┤  providers   │
          └───────────────┬───────────┘  │ ollama /      │
          ┌───────────────▼───────────┐  │ offline       │
  valid.  │ validation engine (rules)  │  │ planner       │
          └───────────────┬───────────┘  └──────────────┘
          ┌───────────────▼───────────┐  ┌──────────────┐
  calc/   │ deterministic calculations │  │ security/    │
          └───────────────┬───────────┘  │ offline guard │
          ┌───────────────▼───────────┐  │ path jail     │
  domain/ │ typed models + pint units  │  └──────────────┘
          └───────────────┬───────────┘
          ┌───────────────▼───────────┐
  persist.│ JSON project + SQLite index│
          └────────────────────────────┘
```

## Trust boundaries

1. **User ↔ API.** Only loopback by default. The API performs no destructive or
   outbound action implicitly; AI writes require an explicit `agent/apply`.
2. **Agent ↔ project.** The agent reaches the project **only** through typed tools
   (`agent/tools.py`). Write tools are gated: `plan()` runs on an ephemeral copy and
   records writes as proposals; `apply()` replays approved proposals. There is no
   arbitrary file/shell tool.
3. **Tools ↔ filesystem.** All project file access goes through `security.Workspace`,
   a path jail that rejects absolute paths, `..`, and symlink escapes.
4. **App ↔ network.** `security.StrictOfflineGuard` blocks non-loopback sockets and
   DNS when strict offline is on (defense in depth — see `SECURITY.md`).

## Key design decisions

- **Deterministic authority.** The validation engine, not the AI, decides whether a
  supported check passes. The AI can only *propose*; conservation laws are computed
  in `calc/`.
- **Provider independence.** `ai/provider.py` is the only AI contract. Ollama,
  OpenAI-compatible endpoints (future), and the offline planner are interchangeable.
  No cloud SDK is a dependency.
- **Provenance.** Every balance result carries its inputs, assumptions, and
  tolerances. Validation findings carry severity, expected condition, values, a
  reference, and a suggested action.
- **Change-impact / staleness.** `persistence` records the revision a validation ran
  at; editing the project bumps the revision and the UI/API flag the last validation
  as stale.
- **Web UI without a toolchain.** V1 ships a vanilla HTML/CSS/JS UI so it works fully
  offline with no CDN and no `npm install`. A richer framework UI is possible later
  without touching the scientific core (clean API boundary). `node`/React were
  considered but rejected for V1 for offline robustness — this is a deliberate
  trade-off, not a limitation of the core.

## Request lifecycle (AI build)

1. UI `POST /agent/plan {request}` → `Orchestrator.plan` runs the provider over tool
   specs on a **copy**; reads execute, writes become proposals; preview validation
   computed.
2. UI shows proposals + preview findings. Engineer approves.
3. UI `POST /agent/apply {proposals}` → `Orchestrator.apply` replays writes on the
   real project, validates, and persists via the store.

# Offline operation

ProcessForge is offline-first. After dependencies (and, optionally, a local model)
are installed, every supported function works with no internet connection.

## Modes

- **Online-capable (default).** Local-first, but the app *may* reach an explicitly
  configured local model endpoint. No cloud provider is used unless you set
  `PROCESSFORGE_ALLOW_CLOUD=1` and configure one (not implemented in V1).
- **Strict offline** (`PROCESSFORGE_STRICT_OFFLINE=1`). Fail-closed. The app blocks
  any application-initiated connection that is not loopback/allowed-local, disables
  cloud fallback, and records blocked attempts.

```bash
PROCESSFORGE_STRICT_OFFLINE=1 .venv/bin/processforge serve
```

## Preflight (run before you disconnect)

```bash
.venv/bin/processforge preflight
```

Required checks (gate readiness): core dependencies import, workspace is writable.
Optional checks: a local model runtime + model is present. If no model is found, the
deterministic **offline rule-based planner** is used instead (it is not a language
model and says so).

## What works offline

- Project create / open / save / revision history (local JSON + SQLite)
- Unit-safe deterministic calculations (mass & sensible-heat energy balance)
- The validation engine and all its findings
- The AI assistant via a local model, or the offline rule-based planner
- The web UI (no CDN; all assets served locally)

## What needs connectivity (and says so)

- Pulling a new model (`ollama pull …`) — one-time, online.
- Any future cloud-escalation feature (off by default).

## Acceptance tests (reproducible)

There are two. Both enable strict offline mode, allow loopback only, and prove no
cloud request is possible.

### 1) Deterministic planner — `scripts/offline_acceptance.py`

Pinned to the offline rule-based planner so it is stable regardless of whether a model
is installed. Latest run on this machine:

```
[0] strict offline ON
[2] outbound cloud call blocked: strict offline: DNS lookup for 'api.openai.com' blocked
[4] agent planned via offline-rule-based (language_model=False): 9 proposed actions
[5] approved & applied -> revision 9, findings {'error': 0, 'warning': 9, 'info': 2}
[6] after adding flows, validation ok=True counts={'error': 0, 'warning': 0, 'info': 2}
[7] restarted offline, reloaded: equipment=4 streams=5 revision=14
OFFLINE ACCEPTANCE: PASS
```

### 2) Real local LLM — `scripts/offline_llm_acceptance.py`

Drives the **real** Ollama model (`qwen2.5:3b`) under strict offline. Latest run on an
Apple M2 (8 GB) — the local model, not the fallback:

```
[1] cloud DNS blocked: strict offline: DNS lookup for 'api.openai.com' blocked
[3] LOCAL LLM planned 4 action(s) (provider=ollama, model=qwen2.5:3b, is_language_model=True)
[4] human-approved & applied -> revision 4, findings {'error': 0, 'warning': 0, 'info': 1}
[5] deterministic mass balance @ M1: in=3.0 out=3.0 kg/s -> balanced=True
[6] LLM set F1 temperature -> 298.15 K (target 298.15 K)
[7] after a deliberate imbalance, deterministic validation = {'error': 1, ...} (mass-balance errors: 1)
[8] LLM explanation: "...in-flow of 3 kg/s and out-flow of 9 kg/s resulting in a residual
    of -6 kg/s... violating the principle of conservation."
[9] restarted offline; reloaded equipment=1 streams=3
[10] blocked non-local attempts: ['api.openai.com']
OFFLINE LLM ACCEPTANCE: PASS (real local model, no cloud egress)
```

It skips cleanly if no local model is installed. Run them:

```bash
.venv/bin/python scripts/offline_acceptance.py
.venv/bin/python scripts/offline_llm_acceptance.py
```

## Limits of the network block (be honest about this)

The strict-offline guard patches this process's own sockets. It is **application-level
defense in depth, not OS isolation**: it stops *this app* from making a non-local
connection and records the attempt, but it does not sandbox other processes and a
determined process could bypass it. For confidential data, combine it with host
firewall / sandbox rules. See [`SECURITY.md`](SECURITY.md).

## Hardware notes (measured, not invented)

- Model: `qwen2.5:3b` (Q4_K_M), **2.16 GB resident**, ~20–72 tok/s on an Apple M2
  (8 GB). 8 GB unified memory comfortably holds a 3B Q4 model; a 7B Q4 (~4.7 GB) is
  tight on 8 GB and is not the default.
- The deterministic core and UI are light and run on CPU with no model at all.
- Local LLM latency/VRAM depend on the model and hardware you choose — see
  [`MODEL_BENCHMARKS.md`](MODEL_BENCHMARKS.md) for the full measured numbers and the
  committed harness to reproduce them on your own machine.

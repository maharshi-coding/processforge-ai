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

## Acceptance test (reproducible)

`scripts/offline_acceptance.py` runs the full workflow with strict offline on. Latest
run on this machine (CPU-only, no Ollama installed):

```
[0] strict offline ON
[1] preflight required-checks ok: True
[2] outbound cloud call blocked: strict offline: DNS lookup for 'api.openai.com' blocked
[3] created project
[4] agent planned via offline-rule-based (language_model=False): 9 proposed actions
[5] approved & applied -> revision 9, findings {'error': 0, 'warning': 9, 'info': 2}
[6] after adding flows, validation ok=True counts={'error': 0, 'warning': 0, 'info': 2}
[7] restarted offline, reloaded: equipment=4 streams=5 revision=14
[8] blocked outbound attempts recorded: ['api.openai.com']
OFFLINE ACCEPTANCE: PASS
```

Run it yourself:

```bash
.venv/bin/python scripts/offline_acceptance.py
```

## Hardware notes (honest)

- Tested CPU-only on Apple Silicon. The deterministic core and UI are light.
- Local LLM latency/VRAM depend entirely on the model you choose and your hardware;
  ProcessForge does not change a model's resource needs. A ~3B quantized model is a
  reasonable starting point for ~6 GB VRAM, but **benchmark on your own hardware** —
  we do not ship fabricated latency/energy numbers.

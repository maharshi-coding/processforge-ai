#!/usr/bin/env bash
# ProcessForge AI — one-command local install & first-run setup.
#
# Private and local by default: this installs a Python environment, (optionally)
# starts a local model server you already have, pulls a small model, and runs the
# readiness check. It never requires sudo and never installs system software
# silently — if a local model runtime is missing it only tells you how to get it.
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
MODEL="${PROCESSFORGE_MODEL:-qwen2.5:3b}"
echo "ProcessForge AI installer — $ROOT"
echo

# 1) Python environment ------------------------------------------------------
if command -v uv >/dev/null 2>&1; then
  if [ ! -d .venv ]; then
    echo "• creating virtual environment with uv"
    uv venv --python 3.12 .venv 2>/dev/null || uv venv .venv
  fi
  echo "• installing ProcessForge (editable) with uv"
  uv pip install --python .venv/bin/python -e ".[dev]"
else
  echo "• uv not found; falling back to python3 -m venv + pip"
  [ -d .venv ] || python3 -m venv .venv
  ./.venv/bin/python -m pip install --upgrade pip >/dev/null
  ./.venv/bin/python -m pip install -e ".[dev]"
fi

# 2) Local model runtime (optional but recommended) --------------------------
if command -v ollama >/dev/null 2>&1; then
  echo "• ollama found: $(command -v ollama)"
  if ! curl -fsS -m 2 http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
    echo "  starting 'ollama serve' in the background (log: /tmp/processforge-ollama.log)"
    nohup ollama serve >/tmp/processforge-ollama.log 2>&1 &
    for _ in $(seq 1 10); do
      curl -fsS -m 2 http://127.0.0.1:11434/api/version >/dev/null 2>&1 && break
      sleep 1
    done
  fi
  if ollama list 2>/dev/null | grep -q "${MODEL%%:*}"; then
    echo "  model present: $MODEL"
  else
    echo "  pulling model $MODEL (first time downloads ~2 GB)…"
    ollama pull "$MODEL" || echo "  (pull failed — retry later with: ollama pull $MODEL)"
  fi
else
  echo "• ollama NOT installed — ProcessForge will run with its offline rule-based planner."
  echo "  To enable the local LLM, install from https://ollama.com"
  echo "  (macOS: brew install ollama), then re-run this script."
fi

# 3) First-run readiness check ----------------------------------------------
echo
./.venv/bin/processforge setup || true

cat <<EOF

Install complete.
  Start the workspace:        .venv/bin/processforge serve
  Then open in your browser:  http://127.0.0.1:8765
  Strict offline mode:        PROCESSFORGE_STRICT_OFFLINE=1 .venv/bin/processforge serve
EOF

# Performance benchmark — RTX 3060 Laptop GPU (6 GB), Qwen3.5 4B Q4_K_M

Measured with [`run_benchmark.py`](run_benchmark.py) on the synthetic connected
project (DXF P&ID + XLSX/CSV registers + PDF). Deterministic timings are the median
of 7 repetitions (5 for preview, 3 for apply). Raw: [`perf.raw.json`](perf.raw.json).

## Deterministic pipeline (median)

| Stage | Median |
|-------|-------:|
| CSV import | 1.9 ms |
| PDF import (text + tags) | 9.8 ms |
| XLSX import | 16.8 ms |
| DXF import (entities) | 42.3 ms |
| Relationship construction (link) | 0.9 ms |
| Consistency checking | 0.2 ms |
| Connectivity recovery | 49.0 ms |
| DXF → SVG render | 80.5 ms |
| Change planning (standby pump) | 51.3 ms |
| Visual diff preview (3 SVGs + register diff + connectivity) | 480.3 ms |
| Proposal application (2-file atomic) | 260.0 ms |

Python peak memory for the whole deterministic pipeline: **19.6 MiB**.

## Local AI inference

| Metric | Value |
|--------|------|
| Qwen document-agent plan (wall) | **16.87 s** |
| Agent steps | 4 |
| Proposed a change set | yes |
| Model | qwen3.5:4b-q4_K_M |

GPU during inference (`nvidia-smi`): **RTX 3060 Laptop, 4147 / 6144 MiB used, 92% utilization** — the model runs fully on the GPU (confirmed previously by `ollama ps`: 100% GPU, ctx 4096).

## Bottleneck analysis

- **The deterministic pipeline is not a bottleneck.** Every stage is sub-second;
  imports, linking and consistency are tens of milliseconds or less, and memory use
  is ~20 MiB. The slowest deterministic step, the visual diff preview (~480 ms),
  runs only on explicit review and does real work: it replays the change set on a
  throwaway copy, renders three SVGs, diffs the register, and recovers connectivity.
- **The dominant latency is local model inference (~17 s)**, inherent to a 4B model
  on a 6 GB GPU at ctx 4096. Per the project constraints we do **not** change or
  fine-tune the model, and the context window is already small, so there is no
  deterministic-side optimization that would move this number.

Per "optimize only measured problems", **no optimization was applied**: nothing in
the deterministic pipeline is slow enough to warrant the risk, and the AI latency is
a model/hardware property, not a code defect. Headroom remains on the GPU
(≈2 GB free), so the current ctx/model fit comfortably.

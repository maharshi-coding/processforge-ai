# Third-Party Notices

ProcessForge AI is original software (see `LICENSE`, Apache-2.0). It depends on the
following third-party components. This file records their licenses so that
redistribution obligations can be met. **This is an engineering record, not legal
advice** — verify terms before commercial distribution.

## Runtime dependencies (all permissive: MIT / BSD)

| Package  | Purpose                        | License        |
|----------|--------------------------------|----------------|
| pydantic | Typed engineering data models  | MIT            |
| pint     | Units & dimensional analysis   | BSD-3-Clause   |
| numpy    | Numerical computation          | BSD-3-Clause   |
| fastapi  | Local HTTP API                 | MIT            |
| uvicorn  | ASGI server (local, loopback)  | BSD-3-Clause   |
| httpx    | HTTP client (Ollama adapter)   | BSD-3-Clause   |
| reportlab| PDF engineering reports        | BSD-3-Clause   |

## Optional document-ingest dependencies (the `ingest` extra)

Installed only when the document-intelligence features are used (DXF/XLSX/PDF
import, connectivity recovery, visual redlines). All permissive:

| Package  | Purpose                                  | License        |
|----------|------------------------------------------|----------------|
| ezdxf    | DXF read/write + SVG vector rendering    | MIT            |
| openpyxl | XLSX register read/write (et-xmlfile MIT)| MIT            |
| pypdf    | Machine-readable PDF text extraction     | BSD-3-Clause   |

No AGPL- or GPL-licensed runtime dependency is used. This is a deliberate choice so
the product can be commercialized under a permissive license of your choosing.

## Development-only dependencies

| Package     | Purpose          | License |
|-------------|------------------|---------|
| pytest      | Test runner      | MIT     |
| pytest-cov  | Coverage report  | MIT     |

## Optional local model runtimes (NOT bundled, NOT a dependency)

ProcessForge talks to local inference runtimes over a network/loopback API if you
choose to install them. They are **not** redistributed with this project:

- **Ollama** — MIT-licensed application; install separately (https://ollama.com).
- **Open-weight models** (e.g. Qwen family) — each has its **own** license and
  **its own** commercial-use terms. ProcessForge does not bundle any model weights.
  You must review the license of any model you download (some restrict commercial
  redistribution). ProcessForge records which model produced a given AI proposal so
  provenance is auditable.

## Provenance of this source code

This repository was created with `git init` in an empty directory. It does **not**
contain, vendor, translate, or adapt source code, tests, documentation, templates,
or assets from the ChemE-as-Code project (AGPL-3.0) or any other project. See
`docs/PROVENANCE.md` for the independence audit.

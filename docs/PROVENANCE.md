# Repository provenance & independence

ProcessForge AI is an original, independent implementation. It takes **inspiration**
from the general problem space of AI-assisted process engineering, but contains no
third-party engineering-application source code.

## What we verify

- **Created fresh.** This repository was initialised with `git init` in an empty
  directory. It is not a clone or fork of ChemE-as-Code or any other application.
- **No upstream code.** No source files, tests, documentation, templates, schemas,
  or assets were copied, translated, vendored, or adapted from ChemE-as-Code (which
  is AGPL-3.0) or any other project. The directory structure, module boundaries,
  APIs, data model, calculation code, and UI are original.
- **No upstream git history.** This repo's history contains only commits authored
  here.

## Licensing posture

- ProcessForge's own code: **Apache-2.0** (`LICENSE`). Permissive, so you may
  commercialise it under terms of your choosing.
- Runtime dependencies are **MIT/BSD only** — no AGPL/GPL — by deliberate choice.
  See `THIRD_PARTY_NOTICES.md`.
- **Model weights are not bundled** and each carries its own license. Some open-weight
  models restrict commercial redistribution — review the license of any model you
  deploy. ProcessForge records which model produced each AI proposal.

## Honest caveats

- A clean git history **does not by itself prove** legal independence. Before any
  commercial release, commission a dependency- and IP-review and confirm the license
  of every model and dataset you ship or rely on.
- "ProcessForge AI" is a **provisional working name**. Check trademark/name
  availability before public release.
- We make **no** claim of industrial certification, functional-safety compliance, or
  validated simulator parity. Those require separate, qualified engineering
  assessment.

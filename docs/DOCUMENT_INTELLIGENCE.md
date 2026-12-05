# ProcessForge Document Intelligence

The `processforge.docintel` package adds a **cross-document engineering layer** on
top of the process-simulation core: import engineering documents, represent what
they contain as a typed, provenance-tagged knowledge model, answer engineering
questions deterministically, check consistency between documents, and make safe,
reviewable, atomically-applied edits to drawings and registers.

This layer is deliberately **separate** from the process-simulation
`processforge.domain.Project` graph. A P&ID tag or a line-list row is not a
mass-balance node, and conflating them would lose source provenance. The language
model plans and explains over this model; **deterministic tools** read, relate,
check, and edit; and nothing is applied without passing the integrity gates below.

## Pipeline

```
import  ->  link / canonicalize  ->  query + consistency  ->  edit  ->  change set  ->  atomic apply
```

1. **Import** (`docintel.importers`) — `import_document(workspace, relpath)` routes
   by extension to a format adapter and returns an `ImportResult`: a
   `SourceDocument` (with sha-256, size, metadata, disclosed unsupported features)
   plus provenance-tagged `EngineeringEntity` records and warnings.
2. **Link** (`docintel.link`) — `build_linked_model` aggregates several imports,
   `canonicalize` merges same-tag observations into one entity (keeping every
   source and each document's attributes), and `infer_relationships` links
   entities from reference columns.
3. **Query** (`docintel.query.ModelQuery`) — deterministic answers: find
   equipment/instruments/lines, documents referencing a tag, clickable source
   locations, and relationship traversal (`connected_to`, `drives`, `driven_by`).
4. **Consistency** (`docintel.consistency`) — deterministic cross-document checks
   (see below).
5. **Edit** (`docintel.editing`) — structured DXF/XLSX edits written to **new**
   files, each returning a reviewable redline.
6. **Change set** (`docintel.editing.changeset`) — tie multi-document edits to the
   reviewed source hashes and apply them atomically.

## Supported file formats

| Format | Read | Edit | Library | Notes |
|--------|------|------|---------|-------|
| DXF    | yes  | yes (duplicate block / attributes) | ezdxf (MIT) | entity handles preserved as provenance |
| XLSX   | yes  | yes (append register row) | openpyxl (MIT) | styles/formulas preserved; charts/images may not round-trip |
| XLSM   | yes (values/formulas) | — | openpyxl | **macros are never loaded or executed** |
| CSV    | yes (one register table) | — | stdlib | classified like an XLSX register |
| PDF    | yes (machine-readable text tags, with page refs) | — | pypdf (BSD-3) | **no diagram understanding**; scanned/graphical pages reported, not read |

These are installed via the optional extra: `pip install -e ".[ingest]"`.

### Not supported (yet), stated honestly

- **DWG** — not supported natively. Convert to DXF with an external tool first.
  ProcessForge does not claim native DWG editing.
- **PDF diagrams / scanned PDFs** — only machine-readable *text* is extracted; a
  PDF's graphical P&ID content is not interpreted, and pages with no extractable
  text are reported as unsupported rather than read.
- **Drawing topology** — raw geometry (lines, polylines) is counted, not yet
  interpreted as process connections. A duplicated symbol is placed but **not**
  auto-connected; connections are flagged for engineer review.

## Integrity discipline (non-negotiable)

- **Identity is never invented.** An unrecognised drawing symbol is flagged
  `ambiguous`, not given a guessed tag; a title block is skipped, not turned into
  equipment. Tag classification (`docintel.tags`) is advisory and never overrides
  an explicit document field.
- **Formulas are not values.** A spreadsheet formula is preserved as an
  expression and flagged — never presented as a computed number (openpyxl does not
  evaluate formulas).
- **Values vs. derivations are kept apart.** Importers emit only `EXPLICIT`
  (verbatim) or `UNKNOWN`; `DERIVED`/`ASSUMED` are reserved for later deterministic
  steps.
- **Missing data is reported, not fabricated.** The standby-pump planner reports a
  missing motor record and missing cable information rather than inventing a
  rating or a cable size.
- **Honest completeness.** A consistency check whose required document is absent is
  `SKIPPED` (with the missing input named) and makes the report `INCOMPLETE`, never
  `VALIDATED`. `FAILED` wins over `INCOMPLETE`. (Reuses the mass/energy validator's
  `CheckStatus` / `Completeness` / `Severity`.)
- **Untrusted input.** Imports resolve through the `Workspace` path jail (no
  absolute paths, no `..`, no symlink escape), enforce a file-size cap and
  entity/cell limits, and never execute embedded code.

## Consistency checks

| Check | Finds |
|-------|-------|
| `equipment_drawing_vs_register` | equipment drawn but not registered, or registered but not drawn |
| `line_drawing_vs_linelist` | lines drawn but not in the line list, or vice versa |
| `instrument_drawing_vs_index` | instruments drawn but not indexed, or vice versa |
| `duplicate_identifier` | the same tag in multiple rows of one register |
| `conflicting_entity_type` | the same tag typed differently across documents |
| `reference_to_unknown_entity` | a From/To/Driven-Equipment reference to a non-existent tag |
| `rotating_equipment_motor` | a pump/compressor with no motor record (when motors are tracked) |
| `motor_cable` | a motor with no cable record (when a cable list is present) |

## Change sets and atomic apply

A `ChangeSet` records the operations, the entities/documents it affects, its
engineering assumptions, and the information it is missing. Each operation is tied
to the reviewed source documents by **content hash** (`Precondition`).

`apply_change_set` uses a **staged two-phase commit**: every operation is written
to a `.staging` file first; only if all stage successfully are they atomically
moved into place (existing targets are backed up). A failure part-way is rolled
back, so a partially applied document set is never reported as applied. A change
set reviewed against a now-changed document is **refused as stale** before anything
is written. Original source documents are never overwritten — outputs are new
revision files.

## Run the standby-pump demonstration (Windows PowerShell)

```powershell
# from the repo root, after installing the ingest extra
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"   # includes ingest libs
.\.venv\Scripts\python.exe docs\demos\standby_pump_demo.py
```

The script builds a synthetic project (`unit.dxf` + `regs.xlsx`), plans "add
standby pump P-101B alongside P-101A", applies the change set, re-opens the
exported DXF/XLSX, and re-runs consistency — showing that P-101B is now
drawn-and-registered while its missing motor record is surfaced (not invented).

Run the tests for this layer:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_docintel_*.py -q
```

## Current limitations

- No DWG, PDF, or CSV import yet; no drawing-topology interpretation.
- Edits cover duplicate-block (DXF) and append-row (XLSX); broader operations
  (symbol libraries, redline SVG previews, register cell edits) are future work.
- Import formats are DXF and XLSX; DWG/PDF/CSV are not implemented.

## Visual change review

Before approval, a pending change set is previewed faithfully by **replaying its
operations on throwaway copies** (never the source): a DXF redline with three
views — original, proposed, and changes (added entities highlighted) rendered to
SVG with ezdxf's vector backend — and an XLSX **cell diff** (added rows, modified
cells, deleted values) against the original. The preview shows the real pending
modifications, not the model's description. Highlight colour is disclosed as a
visualization annotation, and per-entity SVG↔handle linking is reported as not
provided rather than faked (`docintel.preview`).

## API & web workspace

A *doc-project* is a workspace directory holding the uploaded documents; the model
is rebuilt from disk per request. **Approval integrity:** a proposed change set is
stored server-side under a server-generated `proposal_id`; the client only ever
receives the id and applies **by id**. The operations and content-hash
preconditions never round-trip through the browser, so a tampered payload cannot
bypass approval. Apply loads the authoritative server copy, re-verifies the source
hashes (stale → reject), applies atomically, and consumes the proposal (no replay).

Endpoints (under `/api/doc-projects`): create / list, `POST .../documents` (base64
upload), `GET .../{id}` (overview + counts + consistency), `.../entities`,
`.../consistency`, `POST .../agent/plan` and `POST .../proposals` (both return a
stored `proposal_id`), `GET .../proposals/{id}/preview`, and
`POST .../proposals/{id}/apply` (gated on `confirm`, atomic, stale-guarded,
single-use).

In the browser (`processforge serve` → http://127.0.0.1:8765 → **Documents**):
create a project, upload DXF/XLSX/CSV/PDF, review documents/consistency, propose a
change (a deterministic standby-pump action or the local AI), review the drawing
redline + register diff + missing information, and approve-and-apply. Uploads are
size-capped and macro-free, written through the workspace jail.

## AI agent

`processforge.docintel.agent` wires these deterministic tools to the local model
(reusing the process-engineering agent's provider and tool abstractions). A
`DocumentAgent` plans over a `DocumentSession` through read-only query tools and a
`propose_add_standby_pump` tool that assembles a change set **as a proposal** —
nothing on disk changes during planning. `DocumentAgent.apply(session, change_set,
confirm=True)` is the approval gate; without `confirm` it refuses, and apply stays
atomic and stale-guarded.

Verified live with `qwen3.5:4b-q4_K_M` on the RTX 3060: the model chose and called
`propose_add_standby_pump`, the planner produced the DXF + register operations and
reported the missing motor/cable information (not invented), plan only — see
[docs/evaluations/qwen3.5-4b-cuda/doc_agent_live/VERIFICATION.md](evaluations/qwen3.5-4b-cuda/doc_agent_live/VERIFICATION.md).

```powershell
# live agent run (requires Ollama running with the model)
.\.venv\Scripts\python.exe docs\evaluations\qwen3.5-4b-cuda\doc_agent_live\run_doc_agent.py
```

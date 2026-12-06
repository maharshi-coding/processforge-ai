"""Coordinated engineering change sets across linked documents.

A :class:`ChangeSet` describes a change that touches several documents (add a
pump → a P&ID edit *and* an equipment-register row), the entities and documents
it affects, the engineering assumptions it makes, and the information it is
*missing* (and refuses to invent). Each operation is tied to the reviewed source
documents by content hash (:class:`Precondition`); applying a change set that was
reviewed against a now-changed document is refused as stale.

:func:`apply_change_set` applies the operations with a staged, two-phase commit:
every operation is written to a staging file first, and only if all succeed are
they atomically moved into place (backing up any existing target). A failure
part-way is rolled back, so a partially applied document set is never presented as
successfully applied. Original source documents are never overwritten — outputs
are new revision files.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field

from ..importers.base import sha256_of
from ..model import EngineeringModel, new_id
from ..query import ModelQuery

_TAG_HEADERS = {"tag no", "tag number", "tag", "equipment no", "equipment",
                "item no", "item", "number", "no"}


class ChangeSetError(Exception):
    """Raised when a change set cannot be planned or applied."""


class Precondition(BaseModel):
    relpath: str
    sha256: str


class ChangeOperation(BaseModel):
    kind: str                     # "dxf_duplicate_block" | "xlsx_append_row"
    source_relpath: str
    output_relpath: str
    params: dict = Field(default_factory=dict)
    description: str = ""


class ChangeSet(BaseModel):
    id: str = Field(default_factory=lambda: new_id("cs"))
    title: str = ""
    requested_change: str = ""
    operations: list[ChangeOperation] = Field(default_factory=list)
    preconditions: list[Precondition] = Field(default_factory=list)
    affected_documents: list[str] = Field(default_factory=list)
    affected_entities: list[str] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ChangeApplyResult(BaseModel):
    applied_ok: bool
    stale: bool = False
    outputs: list[str] = Field(default_factory=list)
    backups: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    redlines: list[dict] = Field(default_factory=list)
    message: str = ""


# --------------------------------------------------------------------------- apply
def _run_operation(workspace, op: ChangeOperation, out_relpath: str):
    if op.kind == "dxf_duplicate_block":
        from .dxf_edit import duplicate_block_reference
        return duplicate_block_reference(
            workspace, op.source_relpath, out_relpath,
            new_tag=op.params["new_tag"],
            source_tag=op.params.get("source_tag"),
            source_handle=op.params.get("source_handle"),
            offset=tuple(op.params.get("offset", (0.0, 10.0))),
            overwrite=True)
    if op.kind == "dxf_set_attribute":
        from .dxf_edit import set_block_attribute
        return set_block_attribute(
            workspace, op.source_relpath, out_relpath,
            attribute=op.params["attribute"], value=op.params["value"],
            source_handle=op.params.get("handle"), source_tag=op.params.get("tag"),
            overwrite=True)
    if op.kind == "dxf_move":
        from .dxf_edit import move_entity
        return move_entity(
            workspace, op.source_relpath, out_relpath,
            handle=op.params["handle"], dx=op.params["dx"], dy=op.params["dy"],
            overwrite=True)
    if op.kind == "dxf_delete":
        from .dxf_edit import delete_entity
        return delete_entity(
            workspace, op.source_relpath, out_relpath,
            handle=op.params["handle"], overwrite=True)
    if op.kind == "xlsx_append_row":
        from .xlsx_edit import append_register_row
        return append_register_row(
            workspace, op.source_relpath, out_relpath,
            op.params["sheet"], op.params["values"], overwrite=True)
    raise ChangeSetError(f"unknown operation kind {op.kind!r}")


def check_preconditions(workspace, cs: ChangeSet) -> list[str]:
    """Return the relpaths whose current hash no longer matches the reviewed one."""
    stale: list[str] = []
    for pc in cs.preconditions:
        try:
            path = workspace.resolve(pc.relpath)
            current = sha256_of(path) if path.exists() else None
        except Exception:  # noqa: BLE001
            current = None
        if current != pc.sha256:
            stale.append(pc.relpath)
    return stale


def apply_change_set(workspace, cs: ChangeSet) -> ChangeApplyResult:
    """Apply a change set atomically (stage → commit) with rollback.

    Refuses if any reviewed source document changed since the change set was
    planned (stale). Writes each output via a staging file and atomically moves
    them into place only if every operation staged successfully.
    """
    stale = check_preconditions(workspace, cs)
    if stale:
        return ChangeApplyResult(
            applied_ok=False, stale=True,
            message=f"reviewed document(s) changed since planning: {', '.join(stale)}; "
                    "re-review before applying")

    staged: list[tuple[ChangeOperation, Path, Path]] = []  # (op, staging, final)
    redlines: list[dict] = []

    # Phase 1 — stage every operation to a .staging file.
    try:
        for op in cs.operations:
            final = workspace.resolve(op.output_relpath)
            staging = final.with_name(final.name + ".staging")
            staging.parent.mkdir(parents=True, exist_ok=True)
            if staging.exists():
                staging.unlink()
            result = _run_operation(workspace, op, _rel(workspace, staging))
            redlines.append(result.model_dump())
            staged.append((op, staging, final))
    except Exception as exc:  # noqa: BLE001 - any edit failure aborts the whole set
        for _, staging, _final in staged:
            _safe_unlink(staging)
        return ChangeApplyResult(
            applied_ok=False, failed=[op.output_relpath],
            message=f"staging failed, nothing applied: {exc}")

    # Phase 2 — commit: back up existing targets, move staging into place.
    committed: list[tuple[Path, Path | None]] = []  # (final, backup or None)
    outputs: list[str] = []
    backups: list[str] = []
    try:
        for _op, staging, final in staged:
            backup = None
            if final.exists():
                backup = final.with_name(final.name + ".bak")
                if backup.exists():
                    backup.unlink()
                os.replace(final, backup)
            os.replace(staging, final)
            committed.append((final, backup))
            outputs.append(_rel(workspace, final))
            if backup is not None:
                backups.append(_rel(workspace, backup))
    except Exception as exc:  # noqa: BLE001 - roll back the commit
        for final, backup in committed:
            _safe_unlink(final)
            if backup is not None and backup.exists():
                os.replace(backup, final)
        for _op, staging, _final in staged:
            _safe_unlink(staging)
        return ChangeApplyResult(
            applied_ok=False, failed=outputs,
            message=f"commit failed and was rolled back: {exc}")

    return ChangeApplyResult(
        applied_ok=True, outputs=outputs, backups=backups,
        redlines=redlines, message=f"applied {len(outputs)} document edit(s)")


def _rel(workspace, path: Path) -> str:
    return str(path.resolve().relative_to(workspace.root.resolve())).replace(os.sep, "/")


def _safe_unlink(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


# ----------------------------------------------------------------- standby-pump plan
def _default_output(relpath: str) -> str:
    p = Path(relpath)
    return f"proposed/{p.stem}_rev{p.suffix}"


def _register_kind(source) -> str | None:
    if source.method != "xlsx_row":
        return None
    head = source.detail.split(";", 1)[0].strip()
    return head.split("=", 1)[1].strip() if head.startswith("register=") else None


def _find_tag_header(keys) -> str | None:
    norm = {k: str(k).strip().casefold() for k in keys}
    for k, c in norm.items():
        if c in _TAG_HEADERS:
            return k
    for k, c in norm.items():
        if "tag" in c:
            return k
    return None


def plan_add_standby_pump(
    workspace,
    model: EngineeringModel,
    *,
    source_pump_tag: str,
    new_tag: str,
    drawing_relpath: str,
    equipment_sheet: str = "Equipment",
    offset: tuple[float, float] = (0.0, 10.0),
) -> ChangeSet:
    """Plan a change set that adds a standby pump next to an existing duty pump.

    Deterministic: locates the duty pump in the linked model, duplicates its
    drawing symbol and its equipment-register row (inheriting service/type as a
    stated assumption), and records what cannot be supplied without authorised
    data — a motor record and electrical cable information — as missing inputs
    rather than inventing them.
    """
    q = ModelQuery(model)
    pump = q.canonical(source_pump_tag)
    if pump is None:
        raise ChangeSetError(f"duty pump {source_pump_tag!r} not found in the model")

    # Find the equipment register document the duty pump is listed in.
    equip_doc = None
    for s in pump.sources:
        if _register_kind(s) == "equipment_list":
            equip_doc = model.document_by_id(s.document_id)
            break
    if equip_doc is None:
        raise ChangeSetError(f"{source_pump_tag!r} is not in an equipment register; "
                             "cannot plan a register update")

    duty_row = dict((pump.attributes.get("by_document") or {}).get(equip_doc.id, {}))
    tag_header = _find_tag_header(duty_row.keys())
    if tag_header is None:
        raise ChangeSetError("could not find the identifier column in the equipment register")

    new_row = dict(duty_row)
    new_row[tag_header] = new_tag
    assumptions = [f"standby pump {new_tag} inherits duty pump {source_pump_tag}'s "
                   "service and type from the equipment register; engineer to verify"]
    for k in list(new_row.keys()):
        if "desc" in str(k).strip().casefold() and isinstance(new_row[k], str):
            new_row[k] = f"{new_row[k]} (standby)"

    drawing_out = _default_output(drawing_relpath)
    register_out = _default_output(equip_doc.relpath)

    ops = [
        ChangeOperation(
            kind="dxf_duplicate_block", source_relpath=drawing_relpath,
            output_relpath=drawing_out,
            params={"source_tag": source_pump_tag, "new_tag": new_tag, "offset": list(offset)},
            description=f"duplicate {source_pump_tag} as standby {new_tag} on the P&ID"),
        ChangeOperation(
            kind="xlsx_append_row", source_relpath=equip_doc.relpath,
            output_relpath=register_out,
            params={"sheet": equipment_sheet, "values": new_row},
            description=f"add {new_tag} to the {equipment_sheet} register"),
    ]

    # Missing information — reported, never fabricated.
    missing: list[str] = []
    motors = q.driven_by(source_pump_tag)
    motor_note = (f" (duty pump is driven by {motors[0].tag})" if motors else "")
    missing.append(f"motor record (rating, speed, voltage) for the driver of {new_tag}"
                   f"{motor_note}; not provided and not invented")
    if "cable_list" not in {_register_kind(s) for e in model.entities for s in e.sources}:
        missing.append(f"electrical cable information for {new_tag}'s motor "
                       "(no cable register is present)")

    # Connectivity-aware proposal: enrich the change set with what connecting the
    # standby into the process requires. Advisory only — connections are never drawn
    # as a finished tie-in, and if connectivity cannot be recovered it is reported.
    try:
        from ..connection_proposal import propose_standby_connections
        from ..connectivity import recover_connectivity
        conn = recover_connectivity(workspace, drawing_relpath)
        cprop = propose_standby_connections(conn, duty_tag=source_pump_tag, standby_tag=new_tag)
        missing.extend(cprop.missing_inputs)
        assumptions.extend(cprop.assumptions)
    except Exception:  # noqa: BLE001 - connectivity enrichment must never break planning
        pass

    preconditions = [
        Precondition(relpath=drawing_relpath,
                     sha256=sha256_of(workspace.resolve(drawing_relpath))),
        Precondition(relpath=equip_doc.relpath,
                     sha256=sha256_of(workspace.resolve(equip_doc.relpath))),
    ]

    return ChangeSet(
        title=f"Add standby pump {new_tag}",
        requested_change=f"Add standby pump {new_tag} alongside {source_pump_tag}",
        operations=ops,
        preconditions=preconditions,
        affected_documents=[drawing_relpath, equip_doc.relpath, drawing_out, register_out],
        affected_entities=[source_pump_tag, new_tag],
        missing_inputs=missing,
        assumptions=assumptions,
    )


__all__ = [
    "ChangeSetError",
    "Precondition",
    "ChangeOperation",
    "ChangeSet",
    "ChangeApplyResult",
    "apply_change_set",
    "check_preconditions",
    "plan_add_standby_pump",
]

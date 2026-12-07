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
    # Engineer-supplied inputs folded into this (recomputed) change set, each with
    # its provenance (user-provided vs approved-assumption). Empty on a plain plan.
    provided_inputs: list[dict] = Field(default_factory=list)
    supersedes: str = ""      # proposal id this change set recomputes/replaces
    # Per-field provenance of every attribute written into a NEW register row, so a
    # reviewer sees the source of each value. Each entry: {record, tag, sheet,
    # document, fields:[{header, value, status, source}]}. The ``status`` vocabulary:
    #   user_provided | approved_assumption | proposed_copy | derived | unknown
    # (proposed_copy = copied from a source record, pending engineer review; never a
    # verified fact). Nothing is written as a verified value unless it is explicit.
    generated_records: list[dict] = Field(default_factory=list)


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
    if op.kind == "dxf_rename_tag":
        from .dxf_edit import rename_block_tag
        return rename_block_tag(
            workspace, op.source_relpath, out_relpath,
            new_tag=op.params["new_tag"], source_handle=op.params.get("handle"),
            source_tag=op.params.get("tag"), overwrite=True)
    if op.kind == "xlsx_append_row":
        from .xlsx_edit import append_register_row
        return append_register_row(
            workspace, op.source_relpath, out_relpath,
            op.params["sheet"], op.params["values"], overwrite=True)
    if op.kind == "xlsx_append_rows":
        from .xlsx_edit import append_register_rows
        return append_register_rows(
            workspace, op.source_relpath, out_relpath,
            op.params["rows"], overwrite=True)
    if op.kind == "xlsx_set_cells":
        from .xlsx_edit import set_cells
        return set_cells(
            workspace, op.source_relpath, out_relpath,
            op.params["cells"], overwrite=True)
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
    provided=None,
    inherit=None,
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

    # Field-level provenance for the NEW equipment row: the tag is user-specified;
    # every other column is copied from the duty pump and flagged as a proposed copy
    # requiring review (never a verified fact).
    equip_fields = []
    for header, value in new_row.items():
        if header == tag_header:
            equip_fields.append({"header": str(header), "value": new_tag,
                                 "status": "user_provided", "source": "engineer (requested tag)"})
        else:
            equip_fields.append({"header": str(header), "value": value,
                                 "status": "proposed_copy",
                                 "source": f"copied from duty pump {source_pump_tag} — review"})
    generated_records = [{"record": "equipment", "tag": new_tag, "sheet": equipment_sheet,
                          "document": equip_doc.relpath, "fields": equip_fields}]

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

    affected_entities = [source_pump_tag, new_tag]
    affected_documents = [drawing_relpath, equip_doc.relpath, drawing_out, register_out]
    precondition_relpaths = [drawing_relpath, equip_doc.relpath]
    provided_dump: list[dict] = []

    # Fold in engineer-supplied inputs (guided workflow). Only ever *removes* a gap
    # the engineer has now provided and records provenance; never invents a value.
    if provided is not None and getattr(provided, "values", None):
        fold = _fold_guided_inputs(
            model, q, source_pump_tag=source_pump_tag, new_tag=new_tag,
            equip_doc=equip_doc, equip_sheet=equipment_sheet, equip_row=new_row,
            equip_output=register_out, ops=ops, missing=missing,
            assumptions=assumptions, provided=provided, inherit=inherit)
        ops = fold["ops"]
        missing = fold["missing"]
        assumptions = fold["assumptions"]
        provided_dump = fold["provided_inputs"]
        generated_records.extend(fold.get("generated_records", []))
        for tag in fold["extra_entities"]:
            if tag not in affected_entities:
                affected_entities.append(tag)
        for d in fold["extra_documents"]:
            if d not in affected_documents:
                affected_documents.append(d)
        for r in fold["extra_preconditions"]:
            if r not in precondition_relpaths:
                precondition_relpaths.append(r)

    preconditions = [
        Precondition(relpath=r, sha256=sha256_of(workspace.resolve(r)))
        for r in precondition_relpaths
    ]

    return ChangeSet(
        title=f"Add standby pump {new_tag}",
        requested_change=f"Add standby pump {new_tag} alongside {source_pump_tag}",
        operations=ops,
        preconditions=preconditions,
        affected_documents=affected_documents,
        affected_entities=affected_entities,
        missing_inputs=missing,
        assumptions=assumptions,
        provided_inputs=provided_dump,
        generated_records=generated_records,
    )


# ---------------------------------------------------------- guided-input fold-in
def _header_for(row: dict, predicate) -> str | None:
    """First header in ``row`` whose (header, value) satisfies ``predicate``."""
    for header, value in row.items():
        if predicate(str(header).strip().casefold(), value):
            return header
    return None


def _motor_register_source(model: EngineeringModel, motor_ent):
    """Return (document, sheet) for the motor's motor-list row, or (None, None)."""
    for s in motor_ent.sources:
        head = s.detail.split(";", 1)[0].strip()
        kind = head.split("=", 1)[1].strip() if head.startswith("register=") else None
        if kind == "motor_list":
            doc = model.document_by_id(s.document_id)
            sheet = s.location.split("!", 1)[0] if "!" in s.location else ""
            if doc is not None and sheet:
                return doc, sheet
    return None, None


def _satisfied(line_lower: str, has) -> bool:
    """Whether an engineer-supplied value satisfies this missing-input line."""
    if "motor record" in line_lower:
        return has("motor_tag")
    if "electrical cable" in line_lower or "cable information" in line_lower:
        return has("cable_ref")
    if "tie-in" in line_lower:
        return (has("suction_line_ref") and has("discharge_line_ref")) or has("connection_notes")
    if "isolation valve" in line_lower:
        return has("isolation_valve")
    if "check (non-return) valve" in line_lower or "check valve" in line_lower:
        return has("check_valve")
    if "line size" in line_lower:
        return has("pipe_size")
    if "npsh" in line_lower or "hydraulic" in line_lower:
        return has("npsh_margin")
    return False


# Guided field name -> (header predicate, human label) for the motor row.
_MOTOR_FIELD_HEADER = {
    "motor_power": (lambda h: "rating" in h or "kw" in h or "power" in h, "power"),
    "motor_speed": (lambda h: "rpm" in h or "speed" in h, "speed"),
    "motor_voltage": (lambda h: "volt" in h or h == "v", "voltage"),
}


def _fold_guided_inputs(model, q, *, source_pump_tag, new_tag, equip_doc, equip_sheet,
                        equip_row, equip_output, ops, missing, assumptions, provided, inherit=None):
    """Fold validated guided inputs into a standby-pump plan. Pure/deterministic.

    Builds the standby motor row WITHOUT silently copying the duty motor's design
    attributes: only the tag (user-provided), the driven equipment (deterministically
    derived from the standby link), values the engineer supplied, and values the
    engineer explicitly chose to inherit as approved assumptions are written. Every
    other technical attribute is left blank (unknown). Field-level provenance for the
    written row is returned in ``generated_records``.
    """
    vals = {v.name: v for v in provided.values if v.valid}
    has = lambda name: name in vals  # noqa: E731
    inherit = set(inherit or [])
    provided_dump = [v.model_dump(mode="json") for v in provided.values if v.valid]
    assumptions = list(assumptions)
    ops = list(ops)
    extra_entities: list[str] = []
    extra_documents: list[str] = []
    extra_preconditions: list[str] = []
    generated_records: list[dict] = []

    # --- authorised motor-list entry -------------------------------------
    motor_added = False
    if has("motor_tag"):
        motor_tag = str(vals["motor_tag"].value)
        motors = q.driven_by(source_pump_tag)
        duty_motor = motors[0] if motors else None
        motor_doc, motor_sheet = (_motor_register_source(model, duty_motor)
                                  if duty_motor is not None else (None, None))
        if motor_doc is not None:
            duty_full = dict((duty_motor.attributes.get("by_document") or {}).get(motor_doc.id, {}))
            if duty_full:
                duty_cell = next((s.location for s in duty_motor.sources
                                  if s.document_id == motor_doc.id), motor_sheet)
                duty_src = f"duty motor {duty_motor.tag} ({duty_cell})"
                tag_h = _header_for(duty_full,
                                    lambda h, v: str(v).strip().casefold() == (duty_motor.tag or "").casefold())
                drv_h = _header_for(duty_full,
                                    lambda h, v: str(v).strip().casefold() == source_pump_tag.casefold())

                # Build the new row from scratch — no silent inheritance.
                motor_row: dict = {}
                fields: list[dict] = []
                # Which guided field (if any) maps to each header.
                supplied_h: dict[str, str] = {}
                for fname, (pred, _label) in _MOTOR_FIELD_HEADER.items():
                    h = _header_for(duty_full, lambda hh, v, p=pred: p(hh))
                    if h:
                        supplied_h[h] = fname

                for header in duty_full:
                    hl = str(header).strip().casefold()
                    if tag_h and header == tag_h:
                        motor_row[header] = motor_tag
                        fields.append({"header": str(header), "value": motor_tag,
                                       "status": "user_provided", "source": "engineer (motor tag)"})
                    elif drv_h and header == drv_h:
                        motor_row[header] = new_tag
                        fields.append({"header": str(header), "value": new_tag, "status": "derived",
                                       "source": f"driven by {new_tag} (standby of {source_pump_tag})"})
                    elif header in supplied_h and has(supplied_h[header]):
                        fv = vals[supplied_h[header]]
                        motor_row[header] = fv.value
                        fields.append({"header": str(header), "value": fv.value,
                                       "status": fv.status.value, "source": "engineer (supplied)"})
                    elif supplied_h.get(header) in inherit and str(duty_full[header]).strip():
                        motor_row[header] = duty_full[header]
                        fields.append({"header": str(header), "value": duty_full[header],
                                       "status": "approved_assumption",
                                       "source": f"inherited from {duty_src} (engineer-approved)"})
                    else:
                        # Left unknown: not supplied, not approved for inheritance.
                        fields.append({"header": str(header), "value": "", "status": "unknown",
                                       "source": f"{duty_src} has {duty_full[header]!r}"
                                                 if str(duty_full[header]).strip() else ""})

                if motor_doc.relpath == equip_doc.relpath:
                    # Same workbook: combine the equipment and motor rows into one
                    # atomic output op (never two ops racing on the same file).
                    for i, op in enumerate(ops):
                        if op.kind == "xlsx_append_row" and op.source_relpath == equip_doc.relpath:
                            ops[i] = ChangeOperation(
                                kind="xlsx_append_rows", source_relpath=equip_doc.relpath,
                                output_relpath=op.output_relpath,
                                params={"rows": [
                                    {"sheet": equip_sheet, "values": equip_row},
                                    {"sheet": motor_sheet, "values": motor_row}]},
                                description=f"add {new_tag} to {equip_sheet} and its motor "
                                            f"{motor_tag} to {motor_sheet}")
                            break
                    motor_added = True
                else:  # separate motor register file
                    motor_out = _default_output(motor_doc.relpath)
                    ops.append(ChangeOperation(
                        kind="xlsx_append_row", source_relpath=motor_doc.relpath,
                        output_relpath=motor_out, params={"sheet": motor_sheet, "values": motor_row},
                        description=f"add motor {motor_tag} (drives {new_tag}) to {motor_sheet}"))
                    extra_documents.extend([motor_doc.relpath, motor_out])
                    extra_preconditions.append(motor_doc.relpath)
                    motor_added = True
                extra_entities.append(motor_tag)
                generated_records.append({"record": "motor", "tag": motor_tag, "sheet": motor_sheet,
                                          "document": motor_doc.relpath, "fields": fields})
        if motor_added:
            unknown = [f["header"] for f in generated_records[-1]["fields"]
                       if f["status"] == "unknown"]
            note = (f" its {', '.join(unknown)} were not supplied and are left unknown "
                    "(not inherited)") if unknown else ""
            assumptions.append(f"motor {motor_tag} for {new_tag}: tag user-provided, driven "
                               f"equipment derived;{note}")
        else:
            assumptions.append(f"motor {motor_tag} was supplied but no motor register row could be "
                               "located to record it in; add a motor register to persist it")

    if has("cable_ref") and "cable_list" not in {
            (s.detail.split(';', 1)[0].split('=', 1)[1].strip()
             if s.detail.split(';', 1)[0].startswith('register=') else '')
            for e in model.entities for s in e.sources}:
        assumptions.append(f"cable reference {vals['cable_ref'].value} was supplied but no cable "
                           "register is present to record it in; add a cable register to persist it")

    if has("npsh_margin"):
        assumptions.append("NPSH / parallel-hydraulic result was entered by the engineer from an "
                           "external check; this platform does not calculate or verify it")

    # Record line/valve provenance for supplied connection details.
    for name in ("suction_line_ref", "discharge_line_ref", "pipe_size",
                 "isolation_valve", "check_valve"):
        if has(name):
            fv = vals[name]
            prov = "approved assumption" if fv.status.value == "approved_assumption" else "user-provided"
            assumptions.append(f"{fv.label.lower()}: {fv.value} ({prov}); recorded on the proposal, "
                               "tie-in geometry still requires engineering review")

    # Drop the gaps the engineer has now satisfied.
    kept = [m for m in missing if not _satisfied(m.casefold(), has)]

    return {"ops": ops, "missing": kept, "assumptions": assumptions,
            "provided_inputs": provided_dump, "extra_entities": extra_entities,
            "extra_documents": extra_documents, "extra_preconditions": extra_preconditions,
            "generated_records": generated_records}


# ------------------------------------------------------------ rename propagation
def plan_rename_equipment(
    workspace,
    model: EngineeringModel,
    *,
    old_tag: str,
    new_tag: str,
    title: str | None = None,
) -> ChangeSet:
    """Plan a change set that renames a confirmed equipment tag across documents.

    Uses the deterministic dependency engine to find every record that depends on
    ``old_tag`` — the entity's own identifier cells/blocks and every *confirmed*
    reference to it (a motor's driven-equipment, a line's from/to) — and proposes
    updating exactly those, and no others. A reference that merely contains the tag,
    or a target this platform cannot structurally edit (free drawing text, a PDF
    mention), is reported as a warning for manual handling, never silently changed.
    Nothing is invented; a rename adds no engineering values.
    """
    q = ModelQuery(model)
    subject = q.canonical(old_tag)
    if subject is None:
        raise ChangeSetError(f"{old_tag!r} is not a known entity in this project")
    if not new_tag or not new_tag.strip():
        raise ChangeSetError("new_tag is required")
    if old_tag.casefold() == new_tag.casefold():
        raise ChangeSetError("the new tag is the same as the old tag")
    if q.canonical(new_tag) is not None:
        raise ChangeSetError(f"{new_tag!r} already exists; choose a tag that is not in use")

    from ..dependencies import ChangeType, EngineeringDependencies
    dep = EngineeringDependencies(model).find_dependents(old_tag, ChangeType.RENAME)
    if dep.conflicts:
        raise ChangeSetError("; ".join(c.reason for c in dep.conflicts))

    docs_meta = {d.id: d for d in model.documents}
    dxf_docs: dict[str, object] = {}
    xlsx_cells: dict[str, list[dict]] = {}
    for r in dep.editable_records():
        doc = docs_meta.get(r.document_id)
        if doc is None:
            continue
        if r.kind == "dxf" and r.handle:
            dxf_docs.setdefault(doc.relpath, r)
        elif r.kind == "xlsx" and r.sheet and r.row and r.column_header:
            xlsx_cells.setdefault(doc.relpath, []).append(
                {"sheet": r.sheet, "row": r.row, "header": r.column_header,
                 "value": new_tag, "expect": r.current_value})

    ops: list[ChangeOperation] = []
    affected_documents: list[str] = []
    precondition_relpaths: list[str] = []
    for relpath, _rec in dxf_docs.items():
        out = _default_output(relpath)
        ops.append(ChangeOperation(
            kind="dxf_rename_tag", source_relpath=relpath, output_relpath=out,
            params={"tag": old_tag, "new_tag": new_tag},
            description=f"rename {old_tag} → {new_tag} on {relpath}"))
        affected_documents += [relpath, out]
        precondition_relpaths.append(relpath)
    for relpath, cells in xlsx_cells.items():
        out = _default_output(relpath)
        ops.append(ChangeOperation(
            kind="xlsx_set_cells", source_relpath=relpath, output_relpath=out,
            params={"cells": cells},
            description=f"update {len(cells)} reference(s) to {old_tag} → {new_tag} in {relpath}"))
        affected_documents += [relpath, out]
        precondition_relpaths.append(relpath)

    if not ops:
        raise ChangeSetError(
            f"no structurally editable records reference {old_tag}; nothing to propagate "
            f"(dependents found: {len(dep.records)})")

    preconditions = [Precondition(relpath=r, sha256=sha256_of(workspace.resolve(r)))
                     for r in precondition_relpaths]
    assumptions = [f"only records whose value exactly matches {old_tag} are updated to {new_tag}; "
                   "unrelated references are left untouched"]
    return ChangeSet(
        title=title or f"Rename {old_tag} → {new_tag}",
        requested_change=f"Rename equipment {old_tag} to {new_tag} across linked documents",
        operations=ops,
        preconditions=preconditions,
        affected_documents=affected_documents,
        affected_entities=[old_tag, new_tag],
        missing_inputs=[],           # a rename invents nothing
        assumptions=assumptions,
        warnings=list(dep.notes),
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
    "plan_rename_equipment",
]

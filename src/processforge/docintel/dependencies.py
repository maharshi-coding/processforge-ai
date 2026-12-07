"""Cross-document dependency engine (deterministic).

Given a linked :class:`EngineeringModel`, determine which engineering deliverables
depend on a particular entity, so that a change to that entity (add / rename /
metadata update) can be propagated to exactly the right records — and no others.

The rules are explicit and deterministic; the language model is never asked which
documents are affected. Two kinds of dependency are recognised:

* **Direct observations** — the entity is itself recorded in a document (a drawing
  block attribute, a register identifier cell). Renaming the entity changes these.
* **Confirmed references** — another entity references this one by its *exact*
  tag through a known reference column (a motor's "Driven Equipment", a line's
  "From"/"To"). Renaming the entity must update these reference cells too.

A reference is only acted on when the tag match is exact (case-insensitive). A
value that merely *contains* the tag, or matches more than one entity, is reported
as a conflict for engineer review rather than edited — "do not propagate values
into unrelated documents".
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

from .model import EngineeringEntity, EngineeringModel
from .query import ModelQuery

# Reference columns that point at another entity's tag (header, normalised).
_REFERENCE_HEADERS = {"driven equipment", "driven_equipment", "driven", "from", "to"}


class ChangeType(str, Enum):
    ADD = "add"
    RENAME = "rename"
    METADATA = "metadata"
    REMOVE = "remove"


class AffectedRecord(BaseModel):
    """One record in one document that depends on the subject entity."""

    document_id: str
    filename: str = ""
    relpath: str = ""
    role: str = ""            # drawing | equipment_list | motor_list | cable_list | line_list | ...
    kind: str = ""            # document kind (dxf/xlsx/csv/pdf)
    dependency: str = ""      # "direct" | "reference"
    location: str = ""        # "Sheet!row" | "handle:1F3" | "page 2"
    sheet: str = ""           # xlsx/csv sheet (when applicable)
    row: int | None = None    # xlsx/csv 1-based row (when applicable)
    column_header: str = ""   # the reference/identifier column holding the value
    handle: str = ""          # dxf entity handle (when applicable)
    current_value: str = ""   # the value that a rename would change
    editable: bool = False    # whether this platform can structurally edit it
    reason: str = ""


class DependencyConflict(BaseModel):
    document_id: str
    filename: str = ""
    location: str = ""
    value: str = ""
    reason: str = ""


class DependencyResult(BaseModel):
    tag: str
    change_type: str
    records: list[AffectedRecord] = Field(default_factory=list)
    conflicts: list[DependencyConflict] = Field(default_factory=list)
    documents: list[str] = Field(default_factory=list)   # distinct affected document ids
    notes: list[str] = Field(default_factory=list)

    def editable_records(self) -> list[AffectedRecord]:
        return [r for r in self.records if r.editable]


def _role_of(detail: str, method: str) -> str:
    if method.startswith("dxf"):
        return "drawing"
    head = detail.split(";", 1)[0].strip()
    if head.startswith("register="):
        return head.split("=", 1)[1].strip()
    return "register" if method in ("xlsx_row", "csv_row") else "other"


def _header_with_value(bucket: dict, value: str) -> str:
    """The first header in ``bucket`` whose value equals ``value`` (case-insensitive)."""
    key = str(value).strip().casefold()
    for header, val in bucket.items():
        if str(val).strip().casefold() == key:
            return str(header)
    return ""


def _split_location(location: str) -> tuple[str, int | None]:
    if "!" in location:
        sheet, _, rhs = location.partition("!")
        try:
            return sheet, int("".join(ch for ch in rhs if ch.isdigit()) or "0") or None
        except ValueError:
            return sheet, None
    return "", None


class EngineeringDependencies:
    """Deterministic dependency discovery over a linked model."""

    def __init__(self, model: EngineeringModel) -> None:
        self.model = model
        self.q = ModelQuery(model)
        self._docs = {d.id: d for d in model.documents}

    def _record_for_source(self, entity: EngineeringEntity, source, *, dependency: str,
                           column_header: str = "", current_value: str = "") -> AffectedRecord:
        doc = self._docs.get(source.document_id)
        sheet, row = _split_location(source.location)
        handle = ""
        if source.location.startswith("handle:"):
            handle = source.location.split("handle:", 1)[1]
        role = _role_of(source.detail, source.method)
        # We can structurally edit a drawing *block attribute* and a register cell.
        # Free DXF text and PDF mentions are reported but not auto-edited.
        editable = (source.method == "dxf_block_reference"
                    or (source.method == "xlsx_row" and sheet != "" and row is not None))
        return AffectedRecord(
            document_id=source.document_id,
            filename=doc.filename if doc else "",
            relpath=doc.relpath if doc else "",
            role=role, kind=doc.kind.value if doc else "",
            dependency=dependency, location=source.location,
            sheet=sheet, row=row, column_header=column_header, handle=handle,
            current_value=current_value or (entity.tag if dependency == "direct" else ""),
            editable=editable,
            reason=("the entity is recorded here" if dependency == "direct"
                    else f"references {entity.tag} via {column_header or 'a reference column'}"),
        )

    def find_dependents(self, tag: str, change_type: ChangeType = ChangeType.RENAME
                        ) -> DependencyResult:
        """Find every document record that depends on ``tag``."""
        result = DependencyResult(tag=tag, change_type=change_type.value)
        matches = self.q.by_tag(tag)
        if not matches:
            result.notes.append(f"{tag} is not a known entity in this project")
            return result
        if len(matches) > 1:
            result.conflicts.append(DependencyConflict(
                document_id="", value=tag,
                reason=f"{tag} resolves to {len(matches)} distinct entities; resolve the "
                       "ambiguity before propagating a change"))

        subject = matches[0]
        docs: set[str] = set()
        subj_by_doc = subject.attributes.get("by_document") or {}

        # Duplicate identifier: the same tag in more than one row of one register
        # is ambiguous — flag it so a rename refuses rather than renaming both.
        rows_per_sheet: dict[tuple[str, str], int] = {}
        for s in subject.sources:
            if s.method == "xlsx_row":
                sheet, _ = _split_location(s.location)
                k = (s.document_id, sheet)
                rows_per_sheet[k] = rows_per_sheet.get(k, 0) + 1
        for (doc_id, sheet), n in rows_per_sheet.items():
            if n > 1:
                doc = self._docs.get(doc_id)
                result.conflicts.append(DependencyConflict(
                    document_id=doc_id, filename=doc.filename if doc else "",
                    location=sheet, value=tag,
                    reason=f"{tag} appears in {n} rows of {sheet!r} (duplicate identifier); "
                           "resolve the duplicate before propagating a change"))

        # 1) Direct observations of the subject.
        for s in subject.sources:
            col = ""
            bucket = subj_by_doc.get(s.document_id)
            if isinstance(bucket, dict):
                col = _header_with_value(bucket, subject.tag)
            rec = self._record_for_source(subject, s, dependency="direct",
                                          column_header=col, current_value=subject.tag)
            # An xlsx identifier cell is only editable if we located its column.
            if s.method == "xlsx_row" and not col:
                rec.editable = False
            result.records.append(rec)
            docs.add(s.document_id)

        # 2) Confirmed references from other entities (exact tag match).
        key = tag.casefold()
        for ent in self.model.entities:
            if ent.id == subject.id:
                continue
            by_doc = ent.attributes.get("by_document")
            buckets = (by_doc.items() if isinstance(by_doc, dict)
                       else [(ent.sources[0].document_id if ent.sources else "", ent.attributes)])
            for doc_id, bucket in buckets:
                if not isinstance(bucket, dict):
                    continue
                for header, value in bucket.items():
                    h = str(header).strip().casefold()
                    if h not in _REFERENCE_HEADERS:
                        continue
                    sval = str(value).strip()
                    if sval.casefold() != key:
                        continue
                    # Find the source in this document to get the precise location.
                    src = next((s for s in ent.sources if s.document_id == doc_id), None)
                    if src is None:
                        continue
                    rec = self._record_for_source(ent, src, dependency="reference",
                                                  column_header=str(header), current_value=sval)
                    result.records.append(rec)
                    docs.add(doc_id)

        result.documents = sorted(docs)
        if change_type is ChangeType.RENAME:
            non_editable = [r for r in result.records if not r.editable]
            for r in non_editable:
                result.notes.append(f"{r.role or r.kind} record at {r.location} references {tag} "
                                    "but cannot be structurally edited by this platform; "
                                    "update it manually")
        return result


def find_dependents(model: EngineeringModel, tag: str,
                    change_type: ChangeType = ChangeType.RENAME) -> DependencyResult:
    """Convenience wrapper: dependency discovery for ``tag``."""
    return EngineeringDependencies(model).find_dependents(tag, change_type)


__all__ = [
    "ChangeType",
    "AffectedRecord",
    "DependencyConflict",
    "DependencyResult",
    "EngineeringDependencies",
    "find_dependents",
]

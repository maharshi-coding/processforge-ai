"""Deterministic cross-document consistency checks.

Given a linked :class:`EngineeringModel`, this engine finds inconsistencies
*between* documents — a tag drawn but not registered, a duplicate identifier, a
reference to something that does not exist, the same tag typed differently in two
documents, rotating equipment with no motor record. Every check is deterministic;
the AI never decides whether a project is consistent.

The engine follows the same honesty discipline as the mass/energy validator:

* A check that cannot run because the needed document is absent is recorded as
  SKIPPED with the missing input named — never silently "passed". A required
  cross-reference check that is skipped makes the report INCOMPLETE, not VALIDATED.
* Findings state only what the documents show. The engine never fabricates a
  missing motor rating, cable size, or specification; it reports the gap.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, computed_field

from ..domain.models import new_id, utcnow
from ..validation.findings import CheckStatus, Completeness, Severity
from .model import EngineeringEntity, EngineeringModel, SourceRef
from .query import EQUIPMENT_TYPES
from .model import EntityType


# Free-text columns excluded from the attribute-conflict check (wording naturally
# varies and is not a controlled engineering value).
_CONFLICT_SKIP_HEADERS = frozenset({
    "description", "desc", "remark", "remarks", "note", "notes", "comment", "comments",
})


class ConsistencyFinding(BaseModel):
    """One cross-document inconsistency, with evidence and a recommended action."""

    id: str = Field(default_factory=lambda: new_id("cf"))
    check: str
    severity: Severity
    title: str
    explanation: str
    entities: list[str] = Field(default_factory=list)    # tags (or ids) involved
    documents: list[str] = Field(default_factory=list)   # document ids
    evidence: dict = Field(default_factory=dict)
    rule: str = ""
    recommendation: str = ""


class ConsistencyCheckRecord(BaseModel):
    check: str
    title: str
    status: CheckStatus
    required: bool = False
    missing_inputs: list[str] = Field(default_factory=list)
    detail: str = ""


class ConsistencyReport(BaseModel):
    model_name: str
    generated_at: datetime = Field(default_factory=utcnow)
    findings: list[ConsistencyFinding] = Field(default_factory=list)
    checks: list[ConsistencyCheckRecord] = Field(default_factory=list)

    def errors(self) -> list[ConsistencyFinding]:
        return [f for f in self.findings if f.severity == Severity.ERROR]

    def required_skipped(self) -> list[ConsistencyCheckRecord]:
        return [c for c in self.checks if c.required and c.status == CheckStatus.SKIPPED]

    def failed_checks(self) -> list[ConsistencyCheckRecord]:
        return [c for c in self.checks if c.status == CheckStatus.FAILED]

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in Severity}
        for f in self.findings:
            out[f.severity.value] += 1
        return out

    @computed_field
    @property
    def completeness(self) -> Completeness:
        if self.errors() or self.failed_checks():
            return Completeness.FAILED
        if self.required_skipped():
            return Completeness.INCOMPLETE
        if any(c.required and c.status == CheckStatus.PASSED for c in self.checks):
            return Completeness.VALIDATED
        return Completeness.INCOMPLETE


# -- source-role classification ------------------------------------------------
def _role_of(source: SourceRef) -> str:
    """Classify a source reference into a document role for cross-checking."""
    if source.method.startswith("dxf"):
        return "drawing"
    if source.method in ("xlsx_row", "csv_row"):
        head = source.detail.split(";", 1)[0].strip()
        if head.startswith("register="):
            return head.split("=", 1)[1].strip()
        return "register"
    return "other"


def _entity_roles(entity: EngineeringEntity) -> dict[str, set[str]]:
    """role → set of document ids the entity is seen in under that role."""
    roles: dict[str, set[str]] = {}
    for s in entity.sources:
        roles.setdefault(_role_of(s), set()).add(s.document_id)
    return roles


def _rows_per_document(entity: EngineeringEntity) -> dict[str, set[str]]:
    """document id → set of distinct register row locations for this entity."""
    rows: dict[str, set[str]] = {}
    for s in entity.sources:
        if s.method == "xlsx_row":
            rows.setdefault(s.document_id, set()).add(s.location)
    return rows


class ConsistencyEngine:
    def __init__(self, model: EngineeringModel) -> None:
        self.model = model
        self.report = ConsistencyReport(model_name=model.name)
        # Roles present anywhere in the project (which document kinds we have).
        self.available: set[str] = set()
        for e in model.entities:
            self.available.update(_entity_roles(e).keys())

    # -- helpers -----------------------------------------------------------
    def _add(self, finding: ConsistencyFinding) -> None:
        self.report.findings.append(finding)

    def _record(self, check: str, title: str, status: CheckStatus, *,
                required: bool = False, missing: list[str] | None = None,
                detail: str = "") -> None:
        self.report.checks.append(ConsistencyCheckRecord(
            check=check, title=title, status=status, required=required,
            missing_inputs=missing or [], detail=detail))

    def _cross_reference(self, check: str, title: str, types: frozenset,
                         register_role: str, kind_label: str) -> None:
        """Generic 'drawn vs registered' check for a family of entity types."""
        if "drawing" not in self.available or register_role not in self.available:
            missing = []
            if "drawing" not in self.available:
                missing.append("a drawing (DXF)")
            if register_role not in self.available:
                missing.append(f"a {kind_label}")
            self._record(check, title, CheckStatus.SKIPPED, required=True, missing=missing,
                         detail="needed document(s) not imported")
            return

        found_issue = False
        for e in self.model.entities:
            if e.entity_type not in types:
                continue
            roles = _entity_roles(e)
            in_drawing = "drawing" in roles
            in_register = register_role in roles
            if in_drawing and not in_register:
                found_issue = True
                self._add(ConsistencyFinding(
                    check=check, severity=Severity.WARNING,
                    title=f"{e.tag} appears in a drawing but not the {kind_label}",
                    explanation=f"{e.tag} is drawn on a P&ID but has no entry in the {kind_label}.",
                    entities=[e.tag], documents=sorted(roles.get("drawing", set())),
                    rule=f"every {kind_label.rstrip('s')} item should appear in both the drawing and the {kind_label}",
                    recommendation=f"add {e.tag} to the {kind_label}, or remove it from the drawing"))
            elif in_register and not in_drawing:
                found_issue = True
                self._add(ConsistencyFinding(
                    check=check, severity=Severity.WARNING,
                    title=f"{e.tag} is in the {kind_label} but not drawn",
                    explanation=f"{e.tag} is listed in the {kind_label} but does not appear in any drawing.",
                    entities=[e.tag], documents=sorted(roles.get(register_role, set())),
                    rule=f"every {kind_label} entry should appear in a drawing",
                    recommendation=f"add {e.tag} to the P&ID, or remove it from the {kind_label}"))
        self._record(check, title,
                     CheckStatus.FAILED if found_issue else CheckStatus.PASSED, required=True)

    # -- individual checks -------------------------------------------------
    def check_equipment_vs_register(self) -> None:
        self._cross_reference("equipment_drawing_vs_register",
                              "Equipment: drawing ↔ equipment list",
                              EQUIPMENT_TYPES, "equipment_list", "equipment list")

    def check_lines_vs_linelist(self) -> None:
        self._cross_reference("line_drawing_vs_linelist",
                              "Lines: drawing ↔ line list",
                              frozenset({EntityType.PIPELINE}), "line_list", "line list")

    def check_instruments_vs_index(self) -> None:
        self._cross_reference("instrument_drawing_vs_index",
                              "Instruments: drawing ↔ instrument index",
                              frozenset({EntityType.INSTRUMENT}), "instrument_index", "instrument index")

    def check_duplicate_identifiers(self) -> None:
        found = False
        for e in self.model.entities:
            if not e.tag:
                continue
            for doc_id, rows in _rows_per_document(e).items():
                if len(rows) > 1:
                    found = True
                    self._add(ConsistencyFinding(
                        check="duplicate_identifier", severity=Severity.ERROR,
                        title=f"duplicate identifier {e.tag} in one register",
                        explanation=f"{e.tag} appears in {len(rows)} rows of the same register.",
                        entities=[e.tag], documents=[doc_id],
                        evidence={"rows": sorted(rows)},
                        rule="an identifier must be unique within a register",
                        recommendation=f"resolve the duplicate rows for {e.tag}"))
        self._record("duplicate_identifier", "Duplicate identifiers within a register",
                     CheckStatus.FAILED if found else CheckStatus.PASSED)

    def check_conflicting_types(self) -> None:
        found = False
        for e in self.model.entities:
            if e.ambiguous and "conflicting types" in (e.notes or ""):
                found = True
                self._add(ConsistencyFinding(
                    check="conflicting_entity_type", severity=Severity.ERROR,
                    title=f"{e.tag} has conflicting types across documents",
                    explanation=e.notes,
                    entities=[e.tag],
                    documents=sorted({s.document_id for s in e.sources}),
                    rule="an entity must have one consistent type across documents",
                    recommendation=f"reconcile the type of {e.tag} across its documents"))
        self._record("conflicting_entity_type", "Conflicting entity types across documents",
                     CheckStatus.FAILED if found else CheckStatus.PASSED)

    def check_dangling_references(self, unresolved: list[dict]) -> None:
        for u in unresolved:
            self._add(ConsistencyFinding(
                check="reference_to_unknown_entity", severity=Severity.ERROR,
                title=f"{u.get('entity')} references unknown {u.get('value')}",
                explanation=u.get("reason", "reference target not found"),
                entities=[str(u.get("entity")), str(u.get("value"))],
                evidence={"column": u.get("column"), "rel_type": u.get("rel_type")},
                rule="a referenced tag must exist as a known entity",
                recommendation=f"add {u.get('value')} or correct the reference"))
        self._record("reference_to_unknown_entity", "References resolve to known entities",
                     CheckStatus.FAILED if unresolved else CheckStatus.PASSED)

    def check_rotating_equipment_motor(self) -> None:
        """Rotating equipment (pumps/compressors) should have a motor record.

        Conditional: only runs when motors are being tracked at all (a motor list
        or any motor entity). Otherwise we cannot tell whether the rule applies, so
        the check is SKIPPED rather than asserted.
        """
        motors = [e for e in self.model.entities if e.entity_type == EntityType.MOTOR]
        rotating = [e for e in self.model.entities
                    if e.entity_type in (EntityType.PUMP, EntityType.COMPRESSOR)]
        if not motors and "motor_list" not in self.available:
            self._record("rotating_equipment_motor", "Rotating equipment has a motor record",
                         CheckStatus.SKIPPED, missing=["a motor list / any motor record"],
                         detail="motors are not tracked in this project")
            return
        # Map equipment id -> whether a motor drives it.
        driven_ids = {r.target_entity for r in self.model.relationships if r.rel_type == "drives"}
        found = False
        for eq in rotating:
            if eq.id not in driven_ids:
                found = True
                self._add(ConsistencyFinding(
                    check="rotating_equipment_motor", severity=Severity.WARNING,
                    title=f"{eq.tag} has no associated motor record",
                    explanation=f"{eq.tag} is rotating equipment but no motor is recorded as driving it.",
                    entities=[eq.tag],
                    rule="motor-driven equipment should have a motor record (where project rules require a driver)",
                    recommendation=f"add the motor driving {eq.tag}, or confirm it needs none"))
        self._record("rotating_equipment_motor", "Rotating equipment has a motor record",
                     CheckStatus.FAILED if found else CheckStatus.PASSED)

    def check_conflicting_attributes(self) -> None:
        """The same entity must not carry conflicting values across documents.

        For each entity recorded in two or more documents, compare the values of
        each shared column (by normalised header). A column with two or more
        distinct non-blank, non-formula values is a genuine cross-document conflict
        — reported for engineer resolution, never resolved automatically. Free-text
        columns (description/remarks/notes) are excluded to avoid false positives.
        """
        found = False
        for e in self.model.entities:
            by_doc = e.attributes.get("by_document")
            if not isinstance(by_doc, dict) or len(by_doc) < 2:
                continue
            per_header: dict[str, dict[str, str]] = {}
            for doc_id, bucket in by_doc.items():
                if not isinstance(bucket, dict):
                    continue
                for header, value in bucket.items():
                    h = str(header).strip().casefold()
                    if h in _CONFLICT_SKIP_HEADERS or not h:
                        continue
                    sval = str(value).strip()
                    if not sval or sval.startswith("="):
                        continue  # blank or uncomputed formula: not a comparable value
                    per_header.setdefault(h, {})[doc_id] = sval
            for h, docvals in per_header.items():
                if len(docvals) < 2:
                    continue
                distinct = {v.casefold(): v for v in docvals.values()}
                if len(distinct) > 1:
                    found = True
                    self._add(ConsistencyFinding(
                        check="conflicting_attribute_value", severity=Severity.ERROR,
                        title=f"{e.tag or e.id}: conflicting '{h}' across documents",
                        explanation=(f"{e.tag or 'this entity'} has different values for "
                                     f"'{h}' in different documents: "
                                     + ", ".join(sorted(distinct.values()))),
                        entities=[e.tag] if e.tag else [e.id],
                        documents=sorted(docvals.keys()),
                        evidence={"header": h, "values_by_document": docvals},
                        rule="an entity's attribute must agree across the documents that record it",
                        recommendation=(f"reconcile '{h}' for {e.tag or 'this entity'} across its "
                                        "documents; the platform will not choose a value")))
        self._record("conflicting_attribute_value",
                     "Entity attributes agree across documents",
                     CheckStatus.FAILED if found else CheckStatus.PASSED)

    def check_motor_cable(self) -> None:
        """Motors should have cable information — only when a cable list exists."""
        if "cable_list" not in self.available:
            self._record("motor_cable", "Motors have cable records", CheckStatus.SKIPPED,
                         missing=["a cable list"], detail="cables are not tracked in this project")
            return
        cables = [e for e in self.model.entities if e.entity_type == EntityType.CABLE]
        # A cable "covers" a motor if it references the motor tag anywhere in its attributes.
        covered: set[str] = set()
        motor_tags = {e.tag.casefold() for e in self.model.entities
                      if e.entity_type == EntityType.MOTOR and e.tag}
        for c in cables:
            for bucket in (c.attributes.get("by_document") or {}).values():
                for v in (bucket.values() if isinstance(bucket, dict) else []):
                    if str(v).strip().casefold() in motor_tags:
                        covered.add(str(v).strip().casefold())
        found = False
        for m in (e for e in self.model.entities if e.entity_type == EntityType.MOTOR and e.tag):
            if m.tag.casefold() not in covered:
                found = True
                self._add(ConsistencyFinding(
                    check="motor_cable", severity=Severity.WARNING,
                    title=f"{m.tag} has no cable record",
                    explanation=f"a cable list is present but {m.tag} has no associated cable entry.",
                    entities=[m.tag],
                    rule="a motor should have a cable record where the project tracks cables",
                    recommendation=f"add a cable entry feeding {m.tag} (do not assume a size/rating)"))
        self._record("motor_cable", "Motors have cable records",
                     CheckStatus.FAILED if found else CheckStatus.PASSED)

    def run(self, unresolved: list[dict] | None = None) -> ConsistencyReport:
        self.check_equipment_vs_register()
        self.check_lines_vs_linelist()
        self.check_instruments_vs_index()
        self.check_duplicate_identifiers()
        self.check_conflicting_types()
        self.check_conflicting_attributes()
        self.check_dangling_references(unresolved or [])
        self.check_rotating_equipment_motor()
        self.check_motor_cable()
        return self.report


def run_consistency_checks(model: EngineeringModel,
                           unresolved: list[dict] | None = None) -> ConsistencyReport:
    """Run all cross-document consistency checks and return the report."""
    return ConsistencyEngine(model).run(unresolved=unresolved)


__all__ = [
    "ConsistencyFinding",
    "ConsistencyCheckRecord",
    "ConsistencyReport",
    "ConsistencyEngine",
    "run_consistency_checks",
]

"""Typed engineering knowledge model (Pydantic v2).

This is the cross-document layer: the structured representation of what was found
*inside* imported engineering documents (drawings, registers, indexes) and how
those facts relate. It is deliberately separate from the process-simulation
:class:`processforge.domain.models.Project` — a P&ID tag or a line-list row is not
a mass-balance node, and conflating them would lose source provenance.

Every fact carries a :class:`SourceRef` back to the document, location, and method
it came from, plus a confidence. Entity *identity* is never invented: when an
importer cannot confidently resolve what a drawing entity is, it records the raw
text and marks the entity ``ambiguous=True`` rather than guessing a tag or type.
Relationships default to ``verified=False`` (inferred) until a deterministic check
establishes them.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..domain.models import new_id, utcnow


class DocumentKind(str, Enum):
    DXF = "dxf"
    XLSX = "xlsx"
    CSV = "csv"
    PDF = "pdf"
    PROJECT_JSON = "project_json"
    UNKNOWN = "unknown"


class ValueStatus(str, Enum):
    """How a fact's value was obtained — mirrors the agent provenance discipline.

    An importer only ever produces ``EXPLICIT`` (read verbatim) or ``UNKNOWN``
    (absent). ``DERIVED`` and ``ASSUMED`` are reserved for later deterministic
    linking/solving steps so that computed or assumed values can never be confused
    with values that were actually present in a source document.
    """

    EXPLICIT = "explicit"    # read verbatim from a document
    DERIVED = "derived"      # computed deterministically from explicit facts
    ASSUMED = "assumed"      # a documented engineering assumption
    USER_PROVIDED = "user_provided"            # supplied by the engineer via a guided form
    APPROVED_ASSUMPTION = "approved_assumption"  # a guided value the engineer approved as an assumption
    UNKNOWN = "unknown"      # absent / not determinable


class EntityType(str, Enum):
    EQUIPMENT = "equipment"      # generic / unresolved equipment
    PUMP = "pump"
    VESSEL = "vessel"
    TANK = "tank"
    HEAT_EXCHANGER = "heat_exchanger"
    COMPRESSOR = "compressor"
    PIPELINE = "pipeline"        # a process line / line-list entry
    VALVE = "valve"
    INSTRUMENT = "instrument"
    MOTOR = "motor"
    CABLE = "cable"
    STREAM = "stream"
    DOCUMENT = "document"
    REVISION = "revision"
    SPECIFICATION = "specification"
    UNKNOWN = "unknown"          # identity could not be resolved


class SourceRef(BaseModel):
    """Where a fact came from: which document, where inside it, and how.

    ``location`` is a human- and machine-usable pointer into the document — a DXF
    entity handle, an ``A1``-style cell address prefixed with the sheet name, or a
    page reference. ``confidence`` is 0..1; verbatim reads are 1.0, heuristic
    classifications are lower and must say why in ``detail``.
    """

    model_config = ConfigDict(extra="forbid")

    document_id: str
    location: str = ""        # e.g. "handle:1F3", "Equipment!B4", "page 2"
    method: str = ""          # e.g. "dxf_block_attribute", "xlsx_cell", "pdf_text"
    confidence: float = 1.0   # 0..1
    detail: str = ""


class SourceDocument(BaseModel):
    """An imported engineering document and its integrity/provenance metadata."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("doc"))
    kind: DocumentKind
    filename: str
    relpath: str              # path relative to the workspace root
    sha256: str
    size_bytes: int
    imported_at: datetime = Field(default_factory=utcnow)
    revision: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Honest disclosure: document features the importer could not represent.
    unsupported: list[str] = Field(default_factory=list)


class EngineeringEntity(BaseModel):
    """A single engineering object recognised in one or more documents.

    ``tag`` is the engineering identifier (e.g. ``P-101A``) when one is explicitly
    present; it is left empty when unknown. ``ambiguous=True`` means the importer
    found an object but could not confidently establish its identity or type — a
    signal the UI and consistency engine must surface, never silently resolve.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("ent"))
    entity_type: EntityType
    tag: str = ""
    name: str = ""
    attributes: dict[str, Any] = Field(default_factory=dict)
    sources: list[SourceRef] = Field(default_factory=list)
    status: ValueStatus = ValueStatus.EXPLICIT
    ambiguous: bool = False
    notes: str = ""


class Relationship(BaseModel):
    """A typed relationship between two entities.

    ``verified`` distinguishes a relationship established deterministically (e.g.
    both endpoints resolved to the same explicit tag) from one that is merely
    inferred or proximity-based. Defaults to ``False`` so uncertain associations
    are never presented as fact.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("rel"))
    rel_type: str             # "appears_in" | "listed_in" | "driven_by" | "connected_to" | ...
    source_entity: str        # entity id
    target_entity: str        # entity id
    sources: list[SourceRef] = Field(default_factory=list)
    verified: bool = False
    detail: str = ""


class EngineeringModel(BaseModel):
    """The cross-document engineering knowledge model for one project.

    JSON-serializable (like :class:`Project`) so it persists without a database
    schema. Lookups are linear and simple by design; a relational index can back
    this later if project sizes demand it (see docs), but the typed schema here is
    the authority either way.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("em"))
    name: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    documents: list[SourceDocument] = Field(default_factory=list)
    entities: list[EngineeringEntity] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)

    # -- lookups -----------------------------------------------------------
    def document_by_id(self, doc_id: str) -> Optional[SourceDocument]:
        return next((d for d in self.documents if d.id == doc_id), None)

    def entity_by_id(self, ent_id: str) -> Optional[EngineeringEntity]:
        return next((e for e in self.entities if e.id == ent_id), None)

    def entities_by_type(self, entity_type: EntityType) -> list[EngineeringEntity]:
        return [e for e in self.entities if e.entity_type == entity_type]

    def entities_by_tag(self, tag: str, *, casefold: bool = True) -> list[EngineeringEntity]:
        """All entities whose tag matches ``tag`` (case-insensitive by default)."""
        if casefold:
            key = tag.casefold()
            return [e for e in self.entities if e.tag and e.tag.casefold() == key]
        return [e for e in self.entities if e.tag == tag]

    def relationships_for(self, ent_id: str) -> list[Relationship]:
        return [r for r in self.relationships
                if r.source_entity == ent_id or r.target_entity == ent_id]

    # -- mutation ----------------------------------------------------------
    def add_document(self, doc: SourceDocument) -> SourceDocument:
        if self.document_by_id(doc.id) is not None:
            raise ValueError(f"duplicate document id {doc.id!r}")
        self.documents.append(doc)
        return doc

    def add_entity(self, entity: EngineeringEntity) -> EngineeringEntity:
        if self.entity_by_id(entity.id) is not None:
            raise ValueError(f"duplicate entity id {entity.id!r}")
        self.entities.append(entity)
        return entity

    def add_relationship(self, rel: Relationship) -> Relationship:
        self.relationships.append(rel)
        return rel


__all__ = [
    "DocumentKind",
    "ValueStatus",
    "EntityType",
    "SourceRef",
    "SourceDocument",
    "EngineeringEntity",
    "Relationship",
    "EngineeringModel",
]

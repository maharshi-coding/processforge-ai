"""Deterministic queries over an :class:`EngineeringModel`.

This is the "document intelligence" answer layer: it responds to engineering
questions ("find all pumps", "which documents reference P-101A?", "what connects
to V-201?") from the structured model and its source references — never from an
LLM's recollection. When the model cannot establish an answer, the query returns
empty results (and callers must report the uncertainty) rather than guessing.

Every entity result keeps its source references, so callers can render clickable
"go to document / handle / cell" links.
"""

from __future__ import annotations

from typing import Optional

from .model import (
    EngineeringEntity,
    EngineeringModel,
    EntityType,
    Relationship,
    SourceDocument,
)

# Entity types that count as "equipment" for the purpose of a find-equipment query.
EQUIPMENT_TYPES = frozenset({
    EntityType.EQUIPMENT,
    EntityType.PUMP,
    EntityType.VESSEL,
    EntityType.TANK,
    EntityType.HEAT_EXCHANGER,
    EntityType.COMPRESSOR,
})


class ModelQuery:
    def __init__(self, model: EngineeringModel) -> None:
        self.model = model
        self._by_tag: dict[str, list[EngineeringEntity]] = {}
        self._docs: dict[str, SourceDocument] = {d.id: d for d in model.documents}
        for e in model.entities:
            if e.tag:
                self._by_tag.setdefault(e.tag.casefold(), []).append(e)

    # -- entity lookups ----------------------------------------------------
    def by_tag(self, tag: str) -> list[EngineeringEntity]:
        return list(self._by_tag.get(tag.casefold(), []))

    def canonical(self, tag: str) -> Optional[EngineeringEntity]:
        hits = self.by_tag(tag)
        return hits[0] if hits else None

    def by_type(self, etype: EntityType) -> list[EngineeringEntity]:
        return [e for e in self.model.entities if e.entity_type == etype]

    def equipment(self) -> list[EngineeringEntity]:
        return [e for e in self.model.entities if e.entity_type in EQUIPMENT_TYPES]

    def instruments(self) -> list[EngineeringEntity]:
        return self.by_type(EntityType.INSTRUMENT)

    def lines(self) -> list[EngineeringEntity]:
        return self.by_type(EntityType.PIPELINE)

    def motors(self) -> list[EngineeringEntity]:
        return self.by_type(EntityType.MOTOR)

    # -- document references -----------------------------------------------
    def documents_for_entity(self, entity: EngineeringEntity) -> list[SourceDocument]:
        seen: dict[str, SourceDocument] = {}
        for s in entity.sources:
            doc = self._docs.get(s.document_id)
            if doc is not None:
                seen[doc.id] = doc
        return list(seen.values())

    def documents_referencing(self, tag: str) -> list[SourceDocument]:
        """All documents whose content references ``tag`` (any observation)."""
        out: dict[str, SourceDocument] = {}
        for e in self.by_tag(tag):
            for doc in self.documents_for_entity(e):
                out[doc.id] = doc
        return list(out.values())

    def source_locations(self, tag: str) -> list[dict]:
        """Clickable references for a tag: document, location, method, confidence."""
        refs: list[dict] = []
        for e in self.by_tag(tag):
            for s in e.sources:
                doc = self._docs.get(s.document_id)
                refs.append({
                    "document_id": s.document_id,
                    "filename": doc.filename if doc else None,
                    "kind": doc.kind.value if doc else None,
                    "location": s.location,
                    "method": s.method,
                    "confidence": s.confidence,
                })
        return refs

    # -- relationships -----------------------------------------------------
    def related(self, tag: str, rel_type: Optional[str] = None
                ) -> list[tuple[Relationship, EngineeringEntity]]:
        """(relationship, other-entity) pairs touching ``tag``'s entity."""
        ent = self.canonical(tag)
        if ent is None:
            return []
        out: list[tuple[Relationship, EngineeringEntity]] = []
        for r in self.model.relationships:
            if rel_type is not None and r.rel_type != rel_type:
                continue
            if r.source_entity == ent.id:
                other = self.model.entity_by_id(r.target_entity)
            elif r.target_entity == ent.id:
                other = self.model.entity_by_id(r.source_entity)
            else:
                continue
            if other is not None:
                out.append((r, other))
        return out

    def connected_to(self, tag: str) -> list[EngineeringEntity]:
        return [other for _, other in self.related(tag, rel_type="connected_to")]

    def drives(self, motor_tag: str) -> list[EngineeringEntity]:
        """Equipment a motor drives (via the 'drives' relationship)."""
        ent = self.canonical(motor_tag)
        if ent is None:
            return []
        return [self.model.entity_by_id(r.target_entity)
                for r in self.model.relationships
                if r.rel_type == "drives" and r.source_entity == ent.id
                and self.model.entity_by_id(r.target_entity) is not None]

    def driven_by(self, equipment_tag: str) -> list[EngineeringEntity]:
        """Motors that drive this equipment."""
        ent = self.canonical(equipment_tag)
        if ent is None:
            return []
        return [self.model.entity_by_id(r.source_entity)
                for r in self.model.relationships
                if r.rel_type == "drives" and r.target_entity == ent.id
                and self.model.entity_by_id(r.source_entity) is not None]


__all__ = ["ModelQuery", "EQUIPMENT_TYPES"]

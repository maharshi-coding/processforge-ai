"""Cross-document linking: aggregate, canonicalize, and relate.

Importers emit one *observation* per document — "P-101A appears in this drawing",
"P-101A is a row in this register". Linking turns those observations into a single
engineering picture:

* :func:`build_model` aggregates several :class:`ImportResult` objects into one
  raw :class:`EngineeringModel` (every observation preserved).
* :func:`canonicalize` merges observations that share an explicit tag into one
  canonical entity, keeping **every** source reference and each document's
  attributes (namespaced, never clobbered). Entities with no tag are carried
  through individually — identity is never invented. A genuine type conflict
  across documents (e.g. the same tag called a pump in one and a vessel in
  another) is surfaced by flagging the canonical entity ambiguous.
* :func:`infer_relationships` reads reference columns (a motor's "Driven
  Equipment", a line's "From"/"To") and links canonical entities. A relationship
  is ``verified`` only when the referenced tag resolves to exactly one canonical
  entity; dangling references are returned for the consistency engine, not turned
  into fake links.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .importers.base import ImportResult
from .model import (
    EngineeringEntity,
    EngineeringModel,
    EntityType,
    Relationship,
    SourceRef,
    ValueStatus,
)

# Reference columns (case-insensitive header → relationship). For "drives" the
# entity holding the column is the source (a motor drives the referenced
# equipment); for "connected_to" the port name is carried in the detail.
_REFERENCE_COLUMNS: dict[str, tuple[str, str]] = {
    "driven equipment": ("drives", ""),
    "driven_equipment": ("drives", ""),
    "driven": ("drives", ""),
    "from": ("connected_to", "from"),
    "to": ("connected_to", "to"),
}

# When merging observations, a confident non-generic type beats a generic/unknown
# one. EQUIPMENT and UNKNOWN are "generic".
_GENERIC = {EntityType.EQUIPMENT, EntityType.UNKNOWN}


def build_model(name: str, results: Iterable[ImportResult]) -> EngineeringModel:
    """Aggregate import results into one raw (un-canonicalized) model."""
    model = EngineeringModel(name=name)
    for r in results:
        model.add_document(r.document)
        for e in r.entities:
            model.add_entity(e)
    return model


def _merge_types(types: list[EntityType]) -> tuple[EntityType, bool, str]:
    """Pick a canonical type from observed types; detect genuine conflicts."""
    specific = [t for t in types if t not in _GENERIC]
    distinct = set(specific)
    if len(distinct) > 1:
        names = ", ".join(sorted(t.value for t in distinct))
        return next(iter(distinct)), True, f"conflicting types across documents: {names}"
    if distinct:
        return next(iter(distinct)), False, ""
    # No specific type anywhere: fall back to EQUIPMENT if seen, else UNKNOWN.
    if EntityType.EQUIPMENT in types:
        return EntityType.EQUIPMENT, False, ""
    return EntityType.UNKNOWN, True, ""


def canonicalize(raw: EngineeringModel, *, name: str | None = None) -> EngineeringModel:
    """Merge same-tag observations into canonical entities (provenance kept)."""
    model = EngineeringModel(name=name if name is not None else raw.name)
    for doc in raw.documents:
        model.add_document(doc)

    groups: dict[str, list[EngineeringEntity]] = {}
    passthrough: list[EngineeringEntity] = []
    for e in raw.entities:
        if e.tag and not e.ambiguous:
            groups.setdefault(e.tag.casefold(), []).append(e)
        else:
            passthrough.append(e)

    for key, members in groups.items():
        etype, conflict, conflict_note = _merge_types([m.entity_type for m in members])
        sources: list[SourceRef] = []
        by_document: dict[str, dict] = {}
        names = [m.name for m in members if m.name]
        for m in members:
            sources.extend(m.sources)
            for s in m.sources:
                bucket = by_document.setdefault(s.document_id, {})
                bucket.update(m.attributes)
        canonical = EngineeringEntity(
            entity_type=etype,
            tag=members[0].tag,                       # verbatim, from the first observation
            name=names[0] if names else "",
            attributes={"by_document": by_document},
            sources=sources,
            status=ValueStatus.EXPLICIT,
            ambiguous=conflict,
            notes=conflict_note,
        )
        model.add_entity(canonical)

    for e in passthrough:
        model.add_entity(e)
    return model


def _iter_reference_cells(entity: EngineeringEntity):
    """Yield (header_lower, value) for every attribute across all observations."""
    by_doc = entity.attributes.get("by_document")
    sources = [by_doc.values()] if isinstance(by_doc, dict) else []
    if not sources:
        sources = [[entity.attributes]]
    for bucket_group in sources:
        for bucket in bucket_group:
            if not isinstance(bucket, dict):
                continue
            for k, v in bucket.items():
                yield str(k).strip().casefold(), v


@dataclass
class LinkResult:
    relationships: list[Relationship] = field(default_factory=list)
    unresolved: list[dict] = field(default_factory=list)  # dangling references


def infer_relationships(model: EngineeringModel) -> LinkResult:
    """Infer typed relationships between canonical entities from reference columns.

    Mutates ``model`` by appending the verified relationships, and returns them
    alongside any unresolved (dangling) references for the consistency engine.
    """
    # Build a tag → canonical entity index (canonical entities have unique tags).
    by_tag: dict[str, EngineeringEntity] = {}
    for e in model.entities:
        if e.tag:
            by_tag.setdefault(e.tag.casefold(), e)

    out = LinkResult()
    for e in model.entities:
        for header, value in _iter_reference_cells(e):
            spec = _REFERENCE_COLUMNS.get(header)
            if spec is None:
                continue
            ref_tag = str(value).strip()
            if not ref_tag or (isinstance(value, str) and value.startswith("=")):
                continue
            rel_type, detail = spec
            target = by_tag.get(ref_tag.casefold())
            if target is None:
                out.unresolved.append({
                    "entity": e.tag or e.id, "entity_id": e.id,
                    "column": header, "value": ref_tag, "rel_type": rel_type,
                    "reason": f"references {ref_tag!r}, which is not a known entity",
                })
                continue
            if target.id == e.id:
                continue
            rel = Relationship(
                rel_type=rel_type,
                source_entity=e.id,
                target_entity=target.id,
                sources=list(e.sources[:1]),
                verified=True,
                detail=f"{detail}:{ref_tag}" if detail else ref_tag,
            )
            model.add_relationship(rel)
            out.relationships.append(rel)
    return out


def build_linked_model(name: str, results: Iterable[ImportResult]) -> tuple[EngineeringModel, LinkResult]:
    """Convenience: aggregate → canonicalize → infer relationships, in one call."""
    raw = build_model(name, results)
    model = canonicalize(raw)
    links = infer_relationships(model)
    return model, links


__all__ = [
    "build_model",
    "canonicalize",
    "infer_relationships",
    "build_linked_model",
    "LinkResult",
]

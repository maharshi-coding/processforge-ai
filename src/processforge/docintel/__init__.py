"""ProcessForge document intelligence.

The cross-document engineering layer: import engineering documents (DXF drawings,
XLSX registers, ...), represent what they contain as a typed, provenance-tagged
:class:`EngineeringModel`, and reason over them deterministically (lookups,
cross-document consistency checks). This layer is separate from the process-
simulation :mod:`processforge.domain` graph by design.

The AI agent plans and explains over this model; it never becomes the authority
for what a document contains. Importers read verbatim and flag ambiguity; they do
not invent engineering identities.
"""

from __future__ import annotations

from .model import (
    DocumentKind,
    EngineeringEntity,
    EngineeringModel,
    EntityType,
    Relationship,
    SourceDocument,
    SourceRef,
    ValueStatus,
)

__all__ = [
    "DocumentKind",
    "EntityType",
    "ValueStatus",
    "SourceRef",
    "SourceDocument",
    "EngineeringEntity",
    "Relationship",
    "EngineeringModel",
]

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

from .consistency import (
    ConsistencyFinding,
    ConsistencyReport,
    run_consistency_checks,
)
from .link import (
    build_linked_model,
    build_model,
    canonicalize,
    infer_relationships,
)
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
from .query import ModelQuery

__all__ = [
    "DocumentKind",
    "EntityType",
    "ValueStatus",
    "SourceRef",
    "SourceDocument",
    "EngineeringEntity",
    "Relationship",
    "EngineeringModel",
    "build_model",
    "canonicalize",
    "infer_relationships",
    "build_linked_model",
    "ModelQuery",
    "run_consistency_checks",
    "ConsistencyReport",
    "ConsistencyFinding",
]

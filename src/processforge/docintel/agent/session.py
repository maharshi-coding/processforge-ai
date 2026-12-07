"""A document-intelligence agent session.

Holds the workspace, the linked :class:`EngineeringModel` built from the imported
documents, the unresolved references found during linking, and the change set the
agent is assembling for engineer approval. The session is the shared state the
document tools read and the propose tools write a *proposal* into — nothing on disk
is changed until an approved change set is applied.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ...security.paths import Workspace
from ..editing.changeset import ChangeSet
from ..importers import import_document
from ..link import LinkResult, build_linked_model
from ..model import EngineeringModel


@dataclass
class DocumentSession:
    workspace: Workspace
    model: EngineeringModel
    links: LinkResult
    document_relpaths: list[str] = field(default_factory=list)
    pending: Optional[ChangeSet] = None

    @classmethod
    def from_documents(cls, workspace: Workspace, relpaths: list[str],
                       *, name: str = "session") -> "DocumentSession":
        """Import ``relpaths`` inside ``workspace`` and build the linked model."""
        results = [import_document(workspace, r) for r in relpaths]
        model, links = build_linked_model(name, results)
        return cls(workspace=workspace, model=model, links=links,
                   document_relpaths=list(relpaths))


__all__ = ["DocumentSession"]

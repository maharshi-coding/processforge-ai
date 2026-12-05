"""Document-intelligence service facade for the HTTP API.

A "doc project" is a workspace directory under ``<workspace_root>/docprojects/<id>``
holding the uploaded engineering documents. The service is deliberately stateless
between requests: the linked :class:`EngineeringModel` is rebuilt from the files on
disk each call, and the agent's proposed :class:`ChangeSet` round-trips through the
client (carrying its own content-hash preconditions), exactly like the process
agent's proposals. Apply is gated and atomic.

Raises :class:`ServiceError` (mapped to HTTP 400) for anything the caller did wrong.
"""

from __future__ import annotations

import base64
import binascii
import json
from pathlib import Path
from typing import Optional

from ..ai import select_provider
from ..config import Settings, get_settings
from ..docintel.agent import DocumentAgent, DocumentSession
from ..docintel.consistency import run_consistency_checks
from ..docintel.editing.changeset import ChangeSet, apply_change_set
from ..docintel.importers import (
    DocumentImportError,
    ImportLimits,
    import_document,
    supported_extensions,
)
from ..docintel.link import build_linked_model
from ..docintel.model import EntityType, new_id
from ..docintel.query import ModelQuery
from ..security.paths import Workspace, WorkspaceError
from .service import ServiceError

_META = "meta.json"
_PROPOSED = "proposed"
_MAX_DECODED = ImportLimits().max_bytes


def _serialize_doc_agent(result) -> dict:
    from dataclasses import asdict

    cs = result.change_set
    return {
        "provider": result.provider,
        "model": result.model,
        "is_language_model": result.is_language_model,
        "final_text": result.final_text,
        "steps": result.steps,
        "executed": [asdict(e) for e in result.executed],
        "trace": result.trace,
        "change_set": cs.model_dump(mode="json") if cs is not None else None,
        "missing_inputs": result.missing_inputs,
        "consistency": result.consistency,
        "provider_error": result.provider_error,
    }


class DocumentService:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self._root = self.settings.workspace_root / "docprojects"
        self._root.mkdir(parents=True, exist_ok=True)

    # -- doc-project lifecycle --------------------------------------------
    def _project_ws(self, pid: str) -> Workspace:
        safe = Path(pid).name
        if safe != pid or not pid:
            raise ServiceError(f"invalid doc-project id {pid!r}")
        return Workspace(self._root / safe)

    def _meta_path(self, pid: str) -> Path:
        return self._project_ws(pid).root / _META

    def create(self, name: str) -> dict:
        if not name or not name.strip():
            raise ServiceError("doc-project name is required")
        pid = new_id("docp")
        ws = self._project_ws(pid)
        meta = {"id": pid, "name": name.strip()}
        (ws.root / _META).write_text(json.dumps(meta), encoding="utf-8")
        return meta

    def list(self) -> list[dict]:
        out: list[dict] = []
        for child in sorted(self._root.glob("*/" + _META)):
            try:
                out.append(json.loads(child.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        return out

    def _require(self, pid: str) -> dict:
        path = self._meta_path(pid)
        if not path.exists():
            raise ServiceError(f"no doc-project {pid!r}")
        return json.loads(path.read_text(encoding="utf-8"))

    def _document_relpaths(self, pid: str) -> list[str]:
        ws = self._project_ws(pid)
        exts = set(supported_extensions())
        # Only top-level source documents; exclude applied outputs under proposed/.
        return sorted(p.name for p in ws.root.iterdir()
                      if p.is_file() and p.suffix.lower() in exts and p.name != _META)

    def _session(self, pid: str) -> DocumentSession:
        self._require(pid)
        ws = self._project_ws(pid)
        relpaths = self._document_relpaths(pid)
        results = [import_document(ws, r) for r in relpaths]
        model, links = build_linked_model(pid, results)
        return DocumentSession(workspace=ws, model=model, links=links,
                               document_relpaths=relpaths)

    # -- documents ---------------------------------------------------------
    def add_document(self, pid: str, filename: str, content_base64: str) -> dict:
        self._require(pid)
        name = Path(filename or "").name
        if not name or name == _META:
            raise ServiceError("a valid filename is required")
        if Path(name).suffix.lower() not in set(supported_extensions()):
            raise ServiceError(f"unsupported file type; supported: {supported_extensions()}")
        try:
            data = base64.b64decode(content_base64 or "", validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ServiceError(f"content_base64 is not valid base64: {exc}") from exc
        if not data:
            raise ServiceError("empty file")
        if len(data) > _MAX_DECODED:
            raise ServiceError(f"file is {len(data)} bytes, over the {_MAX_DECODED}-byte limit")

        ws = self._project_ws(pid)
        try:
            path = ws.resolve(name)
        except WorkspaceError as exc:
            raise ServiceError(str(exc)) from exc
        path.write_bytes(data)
        try:
            result = import_document(ws, name)
        except DocumentImportError as exc:
            path.unlink(missing_ok=True)  # don't keep a file we can't parse
            raise ServiceError(str(exc)) from exc
        return {
            "filename": name,
            "kind": result.document.kind.value,
            "entities": len(result.entities),
            "warnings": result.warnings,
            "unsupported": result.document.unsupported,
        }

    # -- read ---------------------------------------------------------------
    def overview(self, pid: str) -> dict:
        meta = self._require(pid)
        session = self._session(pid)
        q = ModelQuery(session.model)
        report = run_consistency_checks(session.model, session.links.unresolved)
        return {
            "id": meta["id"], "name": meta["name"],
            "documents": [
                {"id": d.id, "kind": d.kind.value, "filename": d.filename,
                 "revision": d.revision, "unsupported": d.unsupported}
                for d in session.model.documents],
            "counts": {
                "entities": len(session.model.entities),
                "relationships": len(session.model.relationships),
                "equipment": len(q.equipment()),
                "instruments": len(q.instruments()),
                "lines": len(q.lines()),
            },
            "consistency": {
                "completeness": report.completeness.value,
                "counts": report.counts(),
                "findings": [{"check": f.check, "severity": f.severity.value,
                              "title": f.title, "entities": f.entities}
                             for f in report.findings],
            },
        }

    def entities(self, pid: str, *, entity_type: Optional[str] = None,
                 tag: Optional[str] = None) -> dict:
        session = self._session(pid)
        q = ModelQuery(session.model)
        if tag:
            ents = q.by_tag(tag)
        elif entity_type:
            try:
                ents = q.by_type(EntityType(entity_type))
            except ValueError as exc:
                raise ServiceError(f"unknown entity type {entity_type!r}") from exc
        else:
            ents = session.model.entities
        docs = {d.id: d.filename for d in session.model.documents}
        return {"entities": [
            {"tag": e.tag, "type": e.entity_type.value, "ambiguous": e.ambiguous,
             "sources": [{"document": docs.get(s.document_id), "location": s.location,
                          "method": s.method} for s in e.sources]}
            for e in ents]}

    def consistency(self, pid: str) -> dict:
        session = self._session(pid)
        report = run_consistency_checks(session.model, session.links.unresolved)
        return report.model_dump(mode="json")

    # -- agent --------------------------------------------------------------
    def agent_plan(self, pid: str, request: str) -> dict:
        if not request or not request.strip():
            raise ServiceError("agent request is required")
        session = self._session(pid)
        provider, _ = select_provider(self.settings)
        result = DocumentAgent(provider).plan(request.strip(), session)
        return _serialize_doc_agent(result)

    def agent_apply(self, pid: str, change_set: dict, confirm: bool) -> dict:
        self._require(pid)
        if not confirm:
            return {"applied_ok": False, "approved": False,
                    "message": "engineer approval required: set confirm=true to apply"}
        try:
            cs = ChangeSet.model_validate(change_set)
        except Exception as exc:  # noqa: BLE001 - pydantic validation error
            raise ServiceError(f"invalid change_set: {exc}") from exc
        ws = self._project_ws(pid)
        result = apply_change_set(ws, cs)
        return {"approved": True, **result.model_dump()}


__all__ = ["DocumentService", "_serialize_doc_agent"]

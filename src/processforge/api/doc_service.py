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
from ..docintel.dependencies import ChangeType, EngineeringDependencies
from ..docintel.editing.changeset import (
    ChangeSet,
    ChangeSetError,
    apply_change_set,
    plan_add_standby_pump,
    plan_rename_equipment,
)
from ..docintel.guided_input import requirements_for_change_set, validate_inputs
from ..docintel.importers import (
    DocumentImportError,
    ImportLimits,
    import_document,
    supported_extensions,
)
from ..docintel.link import build_linked_model
from ..docintel.model import EntityType, new_id
from ..docintel.preview import preview_change_set
from ..docintel.query import ModelQuery
from ..security.paths import Workspace, WorkspaceError
from .service import ServiceError

_META = "meta.json"
_PROPOSED = "proposed"
_PROPOSALS = ".proposals"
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

    # -- proposal store (server-managed, tamper-evident) -------------------
    def _proposals_dir(self, pid: str) -> Path:
        d = self._project_ws(pid).root / _PROPOSALS
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _store_proposal(self, pid: str, cs: ChangeSet) -> str:
        proposal_id = new_id("prop")
        (self._proposals_dir(pid) / f"{proposal_id}.json").write_text(
            cs.model_dump_json(), encoding="utf-8")
        return proposal_id

    def _load_proposal(self, pid: str, proposal_id: str) -> ChangeSet:
        safe = Path(proposal_id).name
        if safe != proposal_id or not proposal_id:
            raise ServiceError(f"invalid proposal id {proposal_id!r}")
        path = self._proposals_dir(pid) / f"{safe}.json"
        if not path.exists():
            raise ServiceError(f"no proposal {proposal_id!r} for this doc-project")
        return ChangeSet.model_validate_json(path.read_text(encoding="utf-8"))

    def _drawing_relpath_for(self, session: DocumentSession, tag: str) -> Optional[str]:
        ent = ModelQuery(session.model).canonical(tag)
        if ent is None:
            return None
        for s in ent.sources:
            if s.method.startswith("dxf"):
                doc = session.model.document_by_id(s.document_id)
                if doc:
                    return doc.relpath
        return None

    def _invalidate_proposal(self, pid: str, proposal_id: str) -> None:
        (self._proposals_dir(pid) / f"{Path(proposal_id).name}.json").unlink(missing_ok=True)

    def _requirements_payload(self, cs: ChangeSet) -> dict:
        req = requirements_for_change_set(cs)
        return {"operation": req.operation, "subject": req.subject,
                "fields": [f.model_dump(mode="json") for f in req.fields]}

    def _proposal_response(self, pid: str, cs: ChangeSet) -> dict:
        proposal_id = self._store_proposal(pid, cs)
        return {
            "proposal_id": proposal_id,
            "supersedes": cs.supersedes,
            "change_set": cs.model_dump(mode="json"),
            "affected_entities": cs.affected_entities,
            "affected_documents": cs.affected_documents,
            "assumptions": cs.assumptions,
            "missing_inputs": cs.missing_inputs,
            "provided_inputs": cs.provided_inputs,
            "generated_records": cs.generated_records,
            "requirements": self._requirements_payload(cs),
            "outputs": [o.output_relpath for o in cs.operations],
            "note": "proposal only — review the preview, then apply by proposal_id with confirm",
        }

    # -- deterministic quick action ---------------------------------------
    def create_standby_proposal(self, pid: str, source_pump_tag: str, new_tag: str) -> dict:
        if not source_pump_tag or not new_tag:
            raise ServiceError("source_pump_tag and new_tag are required")
        session = self._session(pid)
        drawing = self._drawing_relpath_for(session, source_pump_tag)
        if not drawing:
            raise ServiceError(f"could not locate a drawing containing {source_pump_tag!r}")
        try:
            cs = plan_add_standby_pump(session.workspace, session.model,
                                       source_pump_tag=source_pump_tag, new_tag=new_tag,
                                       drawing_relpath=drawing)
        except ChangeSetError as exc:
            raise ServiceError(str(exc)) from exc
        return self._proposal_response(pid, cs)

    def create_rename_proposal(self, pid: str, old_tag: str, new_tag: str) -> dict:
        if not old_tag or not new_tag:
            raise ServiceError("old_tag and new_tag are required")
        session = self._session(pid)
        try:
            cs = plan_rename_equipment(session.workspace, session.model,
                                       old_tag=old_tag, new_tag=new_tag)
        except ChangeSetError as exc:
            raise ServiceError(str(exc)) from exc
        return self._proposal_response(pid, cs)

    # -- cross-document dependencies --------------------------------------
    def dependents(self, pid: str, tag: str, change_type: str = "rename") -> dict:
        if not tag:
            raise ServiceError("tag is required")
        session = self._session(pid)
        try:
            ct = ChangeType(change_type)
        except ValueError as exc:
            raise ServiceError(f"unknown change_type {change_type!r}") from exc
        dep = EngineeringDependencies(session.model).find_dependents(tag, ct)
        docs = {d.id: d for d in session.model.documents}
        payload = dep.model_dump(mode="json")
        # Attach filenames for the affected-documents panel.
        payload["affected_document_files"] = [
            {"document_id": did, "filename": docs[did].filename if did in docs else did,
             "kind": docs[did].kind.value if did in docs else ""}
            for did in dep.documents]
        return payload

    # -- guided missing-information workflow ------------------------------
    def requirements(self, pid: str, proposal_id: str) -> dict:
        cs = self._load_proposal(pid, proposal_id)
        return {"proposal_id": proposal_id, **self._requirements_payload(cs)}

    def recompute_proposal(self, pid: str, proposal_id: str, *, inputs: dict,
                           units: Optional[dict] = None,
                           approved_assumptions: Optional[list] = None,
                           inherit: Optional[list] = None) -> dict:
        """Validate engineer-supplied inputs and recompute the proposal under a new id.

        On any invalid or unknown value, nothing is changed: the errors are returned
        and the original proposal stays applicable. On success a new proposal is
        stored, the old one is invalidated (so a stale approval cannot be replayed),
        and the rebuilt proposal — with provenance and a refreshed consistency
        snapshot — is returned for review.
        """
        cs_old = self._load_proposal(pid, proposal_id)
        dup = next((o for o in cs_old.operations if o.kind == "dxf_duplicate_block"), None)
        if dup is None:
            raise ServiceError("guided recompute applies to standby-pump proposals only")
        source_pump = dup.params.get("source_tag") or (
            cs_old.affected_entities[0] if cs_old.affected_entities else "")
        new_tag = dup.params.get("new_tag") or (
            cs_old.affected_entities[1] if len(cs_old.affected_entities) > 1 else "")
        drawing = dup.source_relpath

        session = self._session(pid)
        req = requirements_for_change_set(cs_old)
        guided = validate_inputs(req, inputs or {}, units=units or {},
                                 approved_assumptions=approved_assumptions or [])
        if not guided.ok:
            # Validation failed — do not touch the existing proposal.
            return {"ok": False, "proposal_id": proposal_id, "recomputed": False,
                    "guided": guided.model_dump(mode="json"),
                    "requirements": self._requirements_payload(cs_old),
                    "message": "validation failed; the existing proposal is unchanged"}

        try:
            cs_new = plan_add_standby_pump(
                session.workspace, session.model, source_pump_tag=source_pump,
                new_tag=new_tag, drawing_relpath=drawing, provided=guided,
                inherit=inherit or [])
        except ChangeSetError as exc:
            raise ServiceError(str(exc)) from exc
        cs_new.supersedes = proposal_id
        self._invalidate_proposal(pid, proposal_id)   # old proposal no longer applicable
        report = run_consistency_checks(session.model, session.links.unresolved)
        out = self._proposal_response(pid, cs_new)
        out.update({
            "ok": True, "recomputed": True, "superseded_proposal_id": proposal_id,
            "guided": guided.model_dump(mode="json"),
            "consistency": {"completeness": report.completeness.value,
                            "counts": report.counts()},
        })
        return out

    # -- agent --------------------------------------------------------------
    def agent_plan(self, pid: str, request: str) -> dict:
        if not request or not request.strip():
            raise ServiceError("agent request is required")
        session = self._session(pid)
        provider, _ = select_provider(self.settings)
        result = DocumentAgent(provider).plan(request.strip(), session)
        out = _serialize_doc_agent(result)
        # Store the model's proposal server-side; the client only ever gets an id to
        # apply. The reviewed operations and preconditions never round-trip through the
        # client, so a tampered payload cannot bypass approval.
        out["proposal_id"] = (self._store_proposal(pid, result.change_set)
                              if result.change_set is not None else None)
        return out

    # -- preview & apply (by server-managed proposal id) ------------------
    def preview_proposal(self, pid: str, proposal_id: str) -> dict:
        cs = self._load_proposal(pid, proposal_id)
        preview = preview_change_set(self._project_ws(pid), cs)
        return preview.model_dump(mode="json")

    def apply_proposal(self, pid: str, proposal_id: str, confirm: bool) -> dict:
        cs = self._load_proposal(pid, proposal_id)  # authoritative server-side copy
        if not confirm:
            return {"applied_ok": False, "approved": False, "proposal_id": proposal_id,
                    "message": "engineer approval required: set confirm=true to apply"}
        result = apply_change_set(self._project_ws(pid), cs)
        payload = {"approved": True, "proposal_id": proposal_id, **result.model_dump()}
        if result.applied_ok:
            # Consume the proposal so the same approval cannot be replayed.
            (self._proposals_dir(pid) / f"{Path(proposal_id).name}.json").unlink(missing_ok=True)
        return payload


__all__ = ["DocumentService", "_serialize_doc_agent"]

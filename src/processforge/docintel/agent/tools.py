"""Document-aware typed tools the agent may call.

Read-only tools answer questions from the structured model (deterministically,
with source references). "Propose" tools do **not** touch any document: they
assemble a :class:`ChangeSet` into the session as a proposal for engineer
approval. The language model coordinates (which pump, what new tag); the
deterministic planner builds the operations and reports what it cannot supply.

Tools reuse the existing agent tool abstractions (:class:`ToolDef`,
:class:`ToolResult`, :class:`ToolError`) and the provider's :class:`ToolSpec` /
:class:`ToolCall`, so this agent speaks the same tool-calling protocol as the
process-engineering agent.
"""

from __future__ import annotations

from ...agent.tools import ToolDef, ToolError, ToolResult
from ...ai.provider import ToolCall, ToolSpec
from ..consistency import run_consistency_checks
from ..editing.changeset import ChangeSetError, plan_add_standby_pump
from ..query import ModelQuery
from .session import DocumentSession


class DocumentTools:
    def __init__(self, session: DocumentSession) -> None:
        self.session = session
        self.q = ModelQuery(session.model)
        self._defs: dict[str, ToolDef] = {d.name: d for d in self._build_defs()}

    # -- public API --------------------------------------------------------
    def specs(self) -> list[ToolSpec]:
        return [ToolSpec(d.name, d.description, d.parameters) for d in self._defs.values()]

    def defs(self) -> dict[str, ToolDef]:
        return self._defs

    def execute(self, call: ToolCall) -> ToolResult:
        tdef = self._defs.get(call.name)
        if tdef is None:
            return ToolResult(ok=False, error=f"unknown tool {call.name!r}")
        try:
            return ToolResult(ok=True, data=tdef.handler(call.arguments or {}))
        except (ToolError, ChangeSetError, ValueError, KeyError, TypeError) as exc:
            return ToolResult(ok=False, error=str(exc))

    # -- helpers -----------------------------------------------------------
    def _doc_name(self, doc_id: str) -> str | None:
        doc = self.session.model.document_by_id(doc_id)
        return doc.filename if doc else None

    def _entity_payload(self, entity) -> dict:
        return {
            "tag": entity.tag,
            "type": entity.entity_type.value,
            "ambiguous": entity.ambiguous,
            "documents": [d.filename for d in self.q.documents_for_entity(entity)],
            "sources": [{"document": self._doc_name(s.document_id), "location": s.location,
                         "method": s.method} for s in entity.sources],
        }

    def _drawing_relpath_for(self, tag: str) -> str | None:
        ent = self.q.canonical(tag)
        if ent is None:
            return None
        for s in ent.sources:
            if s.method.startswith("dxf"):
                doc = self.session.model.document_by_id(s.document_id)
                if doc:
                    return doc.relpath
        return None

    # -- read-only handlers ------------------------------------------------
    def _list_documents(self, args: dict) -> dict:
        return {"documents": [
            {"id": d.id, "kind": d.kind.value, "filename": d.filename,
             "relpath": d.relpath, "revision": d.revision,
             "entities": sum(1 for e in self.session.model.entities
                             if any(s.document_id == d.id for s in e.sources)),
             "unsupported": d.unsupported}
            for d in self.session.model.documents]}

    def _find_equipment(self, args: dict) -> dict:
        return {"equipment": [{"tag": e.tag, "type": e.entity_type.value}
                              for e in self.q.equipment()]}

    def _find_instruments(self, args: dict) -> dict:
        return {"instruments": [{"tag": e.tag} for e in self.q.instruments()]}

    def _find_lines(self, args: dict) -> dict:
        return {"lines": [{"tag": e.tag} for e in self.q.lines()]}

    def _find_entity(self, args: dict) -> dict:
        tag = args.get("tag")
        if not tag:
            raise ToolError("find_entity requires 'tag'")
        ent = self.q.canonical(tag)
        if ent is None:
            return {"found": False, "tag": tag}
        return {"found": True, **self._entity_payload(ent)}

    def _get_entity_relationships(self, args: dict) -> dict:
        tag = args.get("tag")
        if not tag:
            raise ToolError("get_entity_relationships requires 'tag'")
        related = self.q.related(tag)
        return {"tag": tag, "relationships": [
            {"rel_type": r.rel_type, "other": other.tag or other.id,
             "verified": r.verified, "detail": r.detail}
            for r, other in related]}

    def _run_consistency_checks(self, args: dict) -> dict:
        report = run_consistency_checks(self.session.model, self.session.links.unresolved)
        return {
            "completeness": report.completeness.value,
            "counts": report.counts(),
            "checks": [{"check": c.check, "status": c.status.value, "required": c.required,
                        "missing_inputs": c.missing_inputs} for c in report.checks],
            "findings": [{"check": f.check, "severity": f.severity.value, "title": f.title,
                          "entities": f.entities} for f in report.findings],
        }

    # -- propose handler (assembles a change set; applies nothing) ---------
    def _propose_add_standby_pump(self, args: dict) -> dict:
        src = args.get("source_pump_tag")
        new = args.get("new_tag")
        if not src or not new:
            raise ToolError("propose_add_standby_pump requires 'source_pump_tag' and 'new_tag'")
        drawing = args.get("drawing_relpath") or self._drawing_relpath_for(src)
        if not drawing:
            raise ToolError(f"could not locate a drawing containing {src!r}; "
                            "pass 'drawing_relpath' explicitly")
        cs = plan_add_standby_pump(self.session.workspace, self.session.model,
                                   source_pump_tag=src, new_tag=new, drawing_relpath=drawing)
        self.session.pending = cs
        return {
            "change_set_id": cs.id, "title": cs.title,
            "operations": [{"kind": o.kind, "output": o.output_relpath,
                            "description": o.description} for o in cs.operations],
            "affected_entities": cs.affected_entities,
            "assumptions": cs.assumptions,
            "missing_inputs": cs.missing_inputs,
            "note": "proposal only — requires engineer approval before it is applied",
        }

    def _preview_change_set(self, args: dict) -> dict:
        cs = self.session.pending
        if cs is None:
            return {"pending": False}
        return {"pending": True, "change_set_id": cs.id, "title": cs.title,
                "operations": [o.kind for o in cs.operations],
                "missing_inputs": cs.missing_inputs}

    # -- definitions -------------------------------------------------------
    def _build_defs(self) -> list[ToolDef]:
        obj = {"type": "object", "properties": {}}
        tag_arg = {"type": "object", "properties": {"tag": {"type": "string"}}, "required": ["tag"]}
        return [
            ToolDef("list_documents", "List imported engineering documents and their kinds.",
                    obj, False, self._list_documents),
            ToolDef("find_equipment", "List all equipment tags and types in the project.",
                    obj, False, self._find_equipment),
            ToolDef("find_instruments", "List all instrument tags.", obj, False, self._find_instruments),
            ToolDef("find_lines", "List all process line (pipeline) tags.", obj, False, self._find_lines),
            ToolDef("find_entity", "Look up one entity by tag; returns its type, documents and sources.",
                    tag_arg, False, self._find_entity),
            ToolDef("get_entity_relationships", "List relationships (connections, drivers) for a tag.",
                    tag_arg, False, self._get_entity_relationships),
            ToolDef("run_consistency_checks",
                    "Run the deterministic cross-document consistency checks and return findings.",
                    obj, False, self._run_consistency_checks),
            ToolDef(
                "propose_add_standby_pump",
                "Propose adding a standby pump alongside an existing duty pump: duplicates "
                "the pump's drawing symbol and equipment-register row and reports any "
                "missing motor/cable information. This is a PROPOSAL for engineer approval; "
                "it changes no document. Give the existing duty pump tag and the new tag.",
                {"type": "object",
                 "properties": {"source_pump_tag": {"type": "string"},
                                "new_tag": {"type": "string"},
                                "drawing_relpath": {"type": "string"}},
                 "required": ["source_pump_tag", "new_tag"]},
                True, self._propose_add_standby_pump),
            ToolDef("preview_change_set", "Show the currently proposed change set, if any.",
                    obj, False, self._preview_change_set),
        ]


__all__ = ["DocumentTools"]

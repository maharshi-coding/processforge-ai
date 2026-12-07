"""FastAPI local service.

Binds to loopback by default (see ``cli.py``). Serves the dependency-free web UI
from ``web/`` and a JSON API under ``/api``. The API never performs destructive or
outbound actions implicitly — agent writes require an explicit apply call.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Optional

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from .. import __version__
from ..agent.orchestrator import AgentResult
from .doc_service import DocumentService
from .service import ProcessForgeService, ServiceError


class CreateProjectReq(BaseModel):
    name: str
    description: str = ""


class AgentPlanReq(BaseModel):
    request: str


class AgentApplyReq(BaseModel):
    proposals: list[dict]
    request: str = ""
    approved: list = []  # [[entity, property], ...] the user accepts as assumptions
    # The project revision the engineer reviewed (from the plan response). REQUIRED: the
    # stale-proposal guard cannot be bypassed by omitting it, so an approved plan can
    # never be applied blind to a project that changed after review.
    base_revision: int


class ImportProjectReq(BaseModel):
    content: str


class DocProjectReq(BaseModel):
    name: str


class AddDocumentReq(BaseModel):
    filename: str
    content_base64: str


class DocAgentPlanReq(BaseModel):
    request: str


class StandbyProposalReq(BaseModel):
    source_pump_tag: str
    new_tag: str


class RenameProposalReq(BaseModel):
    old_tag: str
    new_tag: str


class RecomputeReq(BaseModel):
    inputs: dict = {}
    units: dict = {}
    approved_assumptions: list = []
    inherit: list = []


class ProposalApplyReq(BaseModel):
    confirm: bool = False


def _serialize_agent(result: AgentResult) -> dict:
    return {
        "provider": result.provider,
        "model": result.model,
        "is_language_model": result.is_language_model,
        "final_text": result.final_text,
        "steps": result.steps,
        "executed": [asdict(e) for e in result.executed],
        "proposals": [asdict(p) for p in result.proposals],
        "preview_project": result.preview_project.model_dump(mode="json"),
        "preview_validation": result.preview_validation,
        "provenance": result.provenance,
        "base_revision": result.base_revision,
        "provider_error": result.provider_error,
        "reconciliations": result.reconciliations,
        "trace": result.trace,
    }


def _web_dir() -> Optional[Path]:
    candidate = Path(__file__).resolve().parents[3] / "web"
    return candidate if candidate.is_dir() else None


def create_app(service: Optional[ProcessForgeService] = None) -> FastAPI:
    service = service or ProcessForgeService()
    app = FastAPI(title="ProcessForge AI", version=__version__)

    def _guard(fn):
        try:
            return fn()
        except ServiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/api/status")
    def status() -> dict:
        return service.status()

    @app.get("/api/projects")
    def list_projects() -> dict:
        return {"projects": service.list_projects()}

    @app.post("/api/projects")
    def create_project(req: CreateProjectReq) -> dict:
        project = _guard(lambda: service.create_project(req.name, req.description))
        return project.model_dump(mode="json")

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str) -> dict:
        project = _guard(lambda: service.load(project_id))
        return {
            "project": project.model_dump(mode="json"),
            "validation_status": service.validation_status(project_id),
        }

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str) -> dict:
        service.delete(project_id)
        return {"deleted": project_id}

    @app.post("/api/projects/{project_id}/equipment")
    def add_equipment(project_id: str, payload: dict = Body(...)) -> dict:
        project = _guard(lambda: service.add_equipment(project_id, payload))
        return project.model_dump(mode="json")

    @app.post("/api/projects/{project_id}/streams")
    def add_stream(project_id: str, payload: dict = Body(...)) -> dict:
        project = _guard(lambda: service.add_stream(project_id, payload))
        return project.model_dump(mode="json")

    @app.patch("/api/projects/{project_id}/streams/{stream_id}")
    def set_stream(project_id: str, stream_id: str, payload: dict = Body(...)) -> dict:
        project = _guard(lambda: service.set_stream(project_id, stream_id, payload))
        return project.model_dump(mode="json")

    @app.post("/api/projects/{project_id}/validate")
    def validate(project_id: str) -> dict:
        report = _guard(lambda: service.validate(project_id))
        return report.model_dump(mode="json")

    @app.get("/api/projects/{project_id}/mass-balance/{equipment_id}")
    def mass_balance(project_id: str, equipment_id: str) -> dict:
        return _guard(lambda: service.mass_balance(project_id, equipment_id))

    def _download(body, media_type: str, filename: str, *, inline: bool = False) -> Response:
        disp = "inline" if inline else "attachment"
        return Response(
            content=body,
            media_type=media_type,
            headers={"Content-Disposition": f'{disp}; filename="{filename}"'},
        )

    @app.get("/api/projects/{project_id}/export/streams.csv")
    def export_streams(project_id: str) -> Response:
        text = _guard(lambda: service.export_streams_csv(project_id))
        return _download(text, "text/csv", f"{project_id}-streams.csv")

    @app.get("/api/projects/{project_id}/export/equipment.csv")
    def export_equipment(project_id: str) -> Response:
        text = _guard(lambda: service.export_equipment_csv(project_id))
        return _download(text, "text/csv", f"{project_id}-equipment.csv")

    @app.get("/api/projects/{project_id}/export/flowsheet.svg")
    def export_svg(project_id: str) -> Response:
        svg = _guard(lambda: service.export_flowsheet_svg(project_id))
        # Inline so the UI can embed it; still downloadable via the browser.
        return _download(svg, "image/svg+xml", f"{project_id}-flowsheet.svg", inline=True)

    @app.get("/api/projects/{project_id}/export/report.pdf")
    def export_pdf(project_id: str) -> Response:
        pdf = _guard(lambda: service.export_report_pdf(project_id))
        return _download(pdf, "application/pdf", f"{project_id}-report.pdf")

    @app.get("/api/projects/{project_id}/export/project.json")
    def export_json(project_id: str) -> Response:
        text = _guard(lambda: service.export_json(project_id))
        return _download(text, "application/json", f"{project_id}.pfproj.json")

    @app.post("/api/projects/import")
    def import_project(req: ImportProjectReq) -> dict:
        project = _guard(lambda: service.import_json(req.content))
        return project.model_dump(mode="json")

    @app.post("/api/projects/{project_id}/agent/plan")
    def agent_plan(project_id: str, req: AgentPlanReq) -> dict:
        result = _guard(lambda: service.agent_plan(project_id, req.request))
        return _serialize_agent(result)

    @app.post("/api/projects/{project_id}/agent/apply")
    def agent_apply(project_id: str, req: AgentApplyReq) -> dict:
        return _guard(lambda: service.agent_apply(
            project_id, req.proposals, request=req.request, approved=req.approved,
            base_revision=req.base_revision))

    # -- document intelligence -------------------------------------------
    doc_service = DocumentService(settings=service.settings)

    @app.get("/api/doc-projects")
    def list_doc_projects() -> dict:
        return {"doc_projects": doc_service.list()}

    @app.post("/api/doc-projects")
    def create_doc_project(req: DocProjectReq) -> dict:
        return _guard(lambda: doc_service.create(req.name))

    @app.get("/api/doc-projects/{pid}")
    def doc_overview(pid: str) -> dict:
        return _guard(lambda: doc_service.overview(pid))

    @app.post("/api/doc-projects/{pid}/documents")
    def add_document(pid: str, req: AddDocumentReq) -> dict:
        return _guard(lambda: doc_service.add_document(pid, req.filename, req.content_base64))

    @app.get("/api/doc-projects/{pid}/entities")
    def doc_entities(pid: str, type: Optional[str] = None, tag: Optional[str] = None) -> dict:
        return _guard(lambda: doc_service.entities(pid, entity_type=type, tag=tag))

    @app.get("/api/doc-projects/{pid}/consistency")
    def doc_consistency(pid: str) -> dict:
        return _guard(lambda: doc_service.consistency(pid))

    @app.post("/api/doc-projects/{pid}/agent/plan")
    def doc_agent_plan(pid: str, req: DocAgentPlanReq) -> dict:
        return _guard(lambda: doc_service.agent_plan(pid, req.request))

    @app.post("/api/doc-projects/{pid}/proposals")
    def create_standby_proposal(pid: str, req: StandbyProposalReq) -> dict:
        return _guard(lambda: doc_service.create_standby_proposal(
            pid, req.source_pump_tag, req.new_tag))

    @app.post("/api/doc-projects/{pid}/rename")
    def create_rename_proposal(pid: str, req: RenameProposalReq) -> dict:
        return _guard(lambda: doc_service.create_rename_proposal(pid, req.old_tag, req.new_tag))

    @app.get("/api/doc-projects/{pid}/dependents")
    def doc_dependents(pid: str, tag: str, change_type: str = "rename") -> dict:
        return _guard(lambda: doc_service.dependents(pid, tag, change_type))

    @app.get("/api/doc-projects/{pid}/proposals/{proposal_id}/requirements")
    def proposal_requirements(pid: str, proposal_id: str) -> dict:
        return _guard(lambda: doc_service.requirements(pid, proposal_id))

    @app.post("/api/doc-projects/{pid}/proposals/{proposal_id}/recompute")
    def recompute_proposal(pid: str, proposal_id: str, req: RecomputeReq) -> dict:
        return _guard(lambda: doc_service.recompute_proposal(
            pid, proposal_id, inputs=req.inputs, units=req.units,
            approved_assumptions=req.approved_assumptions, inherit=req.inherit))

    @app.get("/api/doc-projects/{pid}/proposals/{proposal_id}/preview")
    def preview_proposal(pid: str, proposal_id: str) -> dict:
        return _guard(lambda: doc_service.preview_proposal(pid, proposal_id))

    @app.post("/api/doc-projects/{pid}/proposals/{proposal_id}/apply")
    def apply_proposal(pid: str, proposal_id: str, req: ProposalApplyReq) -> dict:
        return _guard(lambda: doc_service.apply_proposal(pid, proposal_id, req.confirm))

    # Static UI (served last so /api/* routes win).
    web = _web_dir()
    if web is not None:
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=str(web), html=True), name="web")
    else:  # pragma: no cover
        @app.get("/", response_class=HTMLResponse)
        def root() -> str:
            return "<h1>ProcessForge AI</h1><p>Web UI assets not found; API is at /api.</p>"

    return app


__all__ = ["create_app"]

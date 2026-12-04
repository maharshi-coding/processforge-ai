"""Application service facade shared by the CLI and the HTTP API.

Keeps all orchestration in one place: load/save projects, run tools with error
handling, validate, and drive the agent. Raises :class:`ServiceError` with a clear
message for anything the caller did wrong (mapped to HTTP 400 by the API).
"""

from __future__ import annotations

from typing import Optional

from ..agent.orchestrator import AgentResult, Orchestrator, Proposal
from ..ai import select_provider
from ..ai.provider import ToolCall
from ..config import Settings, get_settings
from ..diagnostics import preflight
from ..domain.models import Project, new_project
from ..export import (
    ProjectImportError,
    equipment_csv,
    export_project_json,
    flowsheet_svg,
    import_project_json,
    streams_csv,
    summary_pdf_bytes,
)
from ..persistence.store import ProjectStore
from ..security.paths import Workspace
from ..validation.engine import validate_project
from ..validation.findings import ValidationReport
from ..agent.tools import EngineeringTools


class ServiceError(Exception):
    pass


class ProcessForgeService:
    def __init__(self, store: Optional[ProjectStore] = None, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self.store = store or ProjectStore(Workspace(self.settings.workspace_root))

    # -- status ------------------------------------------------------------
    def status(self) -> dict:
        provider, detail = select_provider(self.settings)
        pf = preflight(self.settings)
        return {
            "strict_offline": self.settings.strict_offline,
            "allow_cloud": self.settings.allow_cloud,
            "active_provider": provider.name,
            "active_model": getattr(provider, "model", getattr(provider, "MODEL_TAG", provider.name)),
            "provider_detail": detail,
            "is_language_model": provider.name != "offline-rule-based",
            "preflight_ok": pf["ok"],
            "checks": pf["checks"],
        }

    # -- projects ----------------------------------------------------------
    def create_project(self, name: str, description: str = "") -> Project:
        if not name or not name.strip():
            raise ServiceError("project name is required")
        project = new_project(name.strip(), description)
        self.store.save(project)
        return project

    def list_projects(self) -> list[dict]:
        return self.store.list_projects()

    def load(self, project_id: str) -> Project:
        try:
            return self.store.load(project_id)
        except FileNotFoundError as exc:
            raise ServiceError(str(exc)) from exc

    def delete(self, project_id: str) -> None:
        self.store.delete(project_id)

    # -- editing (via tools for consistent validation) ---------------------
    def _mutate(self, project_id: str, tool: str, args: dict) -> Project:
        project = self.load(project_id)
        tools = EngineeringTools(project)
        result = tools.execute(ToolCall(tool, args))
        if not result.ok:
            raise ServiceError(result.error or f"{tool} failed")
        self.store.save(project)
        return project

    def add_equipment(self, project_id: str, payload: dict) -> Project:
        return self._mutate(project_id, "add_equipment", payload)

    def add_stream(self, project_id: str, payload: dict) -> Project:
        return self._mutate(project_id, "add_stream", payload)

    def set_stream(self, project_id: str, stream_id: str, payload: dict) -> Project:
        return self._mutate(project_id, "set_stream", {**payload, "id": stream_id})

    # -- analysis ----------------------------------------------------------
    def validate(self, project_id: str) -> ValidationReport:
        project = self.load(project_id)
        report = validate_project(project)
        self.store.record_validation(report)
        return report

    def validation_status(self, project_id: str) -> dict:
        return self.store.validation_status(self.load(project_id))

    def mass_balance(self, project_id: str, equipment_id: str) -> dict:
        project = self.load(project_id)
        tools = EngineeringTools(project)
        result = tools.execute(ToolCall("run_mass_balance", {"equipment_id": equipment_id}))
        if not result.ok:
            raise ServiceError(result.error or "mass balance failed")
        return result.data

    # -- export / import ---------------------------------------------------
    def export_streams_csv(self, project_id: str) -> str:
        return streams_csv(self.load(project_id))

    def export_equipment_csv(self, project_id: str) -> str:
        return equipment_csv(self.load(project_id))

    def export_flowsheet_svg(self, project_id: str) -> str:
        return flowsheet_svg(self.load(project_id))

    def export_report_pdf(self, project_id: str) -> bytes:
        return summary_pdf_bytes(self.load(project_id))

    def export_json(self, project_id: str) -> str:
        return export_project_json(self.load(project_id))

    def import_json(self, text: str) -> Project:
        """Import a project from JSON under a fresh id, then persist it."""
        try:
            project = import_project_json(text, assign_new_id=True)
        except ProjectImportError as exc:
            raise ServiceError(str(exc)) from exc
        self.store.save(project)
        return project

    # -- agent -------------------------------------------------------------
    def agent_plan(self, project_id: str, request: str) -> AgentResult:
        if not request or not request.strip():
            raise ServiceError("agent request is required")
        project = self.load(project_id)
        provider, _ = select_provider(self.settings)
        return Orchestrator(provider).plan(request.strip(), project)

    def agent_apply(self, project_id: str, proposals: list[dict], request: str = "",
                    approved: Optional[list] = None,
                    base_revision: Optional[int] = None) -> dict:
        # Approval-based application requires the reviewed revision so the stale-proposal
        # guard always runs. The HTTP model makes it mandatory; this defends any other
        # caller from bypassing the guard by omitting it.
        if base_revision is None:
            raise ServiceError(
                "base_revision is required to apply a reviewed plan; re-run the plan to "
                "obtain the reviewed revision, then apply against it")
        project = self.load(project_id)
        provider, _ = select_provider(self.settings)
        parsed = [Proposal(tool=p["tool"], arguments=p.get("arguments", {})) for p in proposals]
        return Orchestrator(provider).apply(
            project, parsed, store=self.store, request=request,
            approved=approved or [], base_revision=base_revision)


__all__ = ["ProcessForgeService", "ServiceError"]

"""Validated JSON import/export for whole projects.

Export is the canonical project JSON (the same shape the store persists). Import is
deliberately strict: it parses, runs schema migrations, and validates against the
typed domain model, raising :class:`ProjectImportError` with a readable message for
each failure mode instead of letting a malformed file through.
"""

from __future__ import annotations

import json

from pydantic import ValidationError

from ..domain.models import Project, new_id
from ..persistence.migrations import SchemaError, migrate


class ProjectImportError(Exception):
    """A JSON payload could not be imported as a valid project."""


def export_project_json(project: Project) -> str:
    return project.model_dump_json(indent=2)


def import_project_json(text: str, *, assign_new_id: bool = False) -> Project:
    """Parse, migrate, and validate ``text`` into a :class:`Project`.

    ``assign_new_id`` gives the imported project a fresh id so importing never
    silently overwrites an existing project with the same id.
    """
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProjectImportError(f"not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ProjectImportError("expected a JSON object describing a project")
    if "name" not in raw:
        raise ProjectImportError("missing required field 'name'")
    try:
        raw = migrate(raw)
    except SchemaError as exc:
        raise ProjectImportError(str(exc)) from exc
    try:
        project = Project.model_validate(raw)
    except ValidationError as exc:
        # Surface the first few problems compactly rather than a wall of text.
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:5]
        )
        raise ProjectImportError(f"project failed validation: {problems}") from exc
    if assign_new_id:
        project.id = new_id("proj")
    return project


__all__ = ["export_project_json", "import_project_json", "ProjectImportError"]

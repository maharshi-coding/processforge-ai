"""Local project persistence: JSON project files + a SQLite index.

Layout under the workspace root::

    <root>/
      index.db                       SQLite index + validation staleness table
      <project_id>/
        project.pfproj               current project (pretty JSON)
        revisions/rev-000001.json    immutable per-revision snapshots (history)

Projects are the user's data and are never transmitted off-machine by this layer.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from ..domain.models import Project
from ..security.paths import Workspace
from ..validation.findings import ValidationReport
from .migrations import migrate

PROJECT_FILE = "project.pfproj"


class ProjectStore:
    def __init__(self, workspace: Workspace) -> None:
        self.ws = workspace
        self.db_path = self.ws.root / "index.db"
        self._init_db()

    # -- sqlite ------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS projects ("
                " id TEXT PRIMARY KEY, name TEXT, revision INTEGER,"
                " updated_at TEXT, path TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS validations ("
                " project_id TEXT PRIMARY KEY, revision INTEGER, ok INTEGER,"
                " errors INTEGER, warnings INTEGER, generated_at TEXT,"
                " completeness TEXT)"
            )
            # Older index predating the completeness column: add it idempotently.
            cols = {r[1] for r in conn.execute("PRAGMA table_info(validations)")}
            if "completeness" not in cols:
                conn.execute("ALTER TABLE validations ADD COLUMN completeness TEXT")

    # -- paths -------------------------------------------------------------
    def _dir(self, project_id: str) -> Path:
        return self.ws.resolve(project_id)

    def path_for(self, project_id: str) -> Path:
        return self._dir(project_id) / PROJECT_FILE

    def exists(self, project_id: str) -> bool:
        return self.path_for(project_id).exists()

    # -- save / load -------------------------------------------------------
    def save(self, project: Project) -> Path:
        pdir = self._dir(project.id)
        pdir.mkdir(parents=True, exist_ok=True)
        path = pdir / PROJECT_FILE
        payload = project.model_dump_json(indent=2)
        # UTF-8 explicitly: project data may contain non-ASCII engineering text
        # (Greek symbols, degree signs, accents). The platform default on Windows is
        # cp1252, which raises UnicodeEncodeError on those characters.
        path.write_text(payload, encoding="utf-8")

        revdir = pdir / "revisions"
        revdir.mkdir(exist_ok=True)
        (revdir / f"rev-{project.revision:06d}.json").write_text(
            project.model_dump_json(), encoding="utf-8")

        with self._connect() as conn:
            conn.execute(
                "INSERT INTO projects (id, name, revision, updated_at, path) "
                "VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "name=excluded.name, revision=excluded.revision, "
                "updated_at=excluded.updated_at, path=excluded.path",
                (project.id, project.name, project.revision,
                 project.updated_at.isoformat(), str(path)),
            )
        return path

    def load(self, project_id: str) -> Project:
        path = self.path_for(project_id)
        if not path.exists():
            raise FileNotFoundError(f"no project {project_id!r} in workspace")
        raw = migrate(json.loads(path.read_text(encoding="utf-8")))
        return Project.model_validate(raw)

    def list_projects(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, revision, updated_at FROM projects ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def delete(self, project_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
            conn.execute("DELETE FROM validations WHERE project_id=?", (project_id,))

    # -- history -----------------------------------------------------------
    def history(self, project_id: str) -> list[int]:
        revdir = self._dir(project_id) / "revisions"
        if not revdir.exists():
            return []
        out = []
        for f in sorted(revdir.glob("rev-*.json")):
            try:
                out.append(int(f.stem.split("-")[1]))
            except (IndexError, ValueError):
                continue
        return out

    def load_revision(self, project_id: str, revision: int) -> Project:
        f = self._dir(project_id) / "revisions" / f"rev-{revision:06d}.json"
        if not f.exists():
            raise FileNotFoundError(f"no revision {revision} for {project_id!r}")
        return Project.model_validate(migrate(json.loads(f.read_text(encoding="utf-8"))))

    # -- validation staleness ---------------------------------------------
    def record_validation(self, report: ValidationReport) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO validations "
                "(project_id, revision, ok, errors, warnings, generated_at, completeness) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET "
                "revision=excluded.revision, ok=excluded.ok, errors=excluded.errors, "
                "warnings=excluded.warnings, generated_at=excluded.generated_at, "
                "completeness=excluded.completeness",
                (
                    report.project_id,
                    report.project_revision,
                    int(report.ok()),
                    len(report.errors()),
                    len(report.warnings()),
                    report.generated_at.isoformat(),
                    report.completeness.value,
                ),
            )

    def validation_status(self, project: Project) -> dict:
        """Report whether the last stored validation is stale for ``project``.

        Stale means the project has been edited (higher revision) since it was last
        validated — a core change-impact signal.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM validations WHERE project_id=?", (project.id,)
            ).fetchone()
        if row is None:
            return {"validated": False, "stale": True, "last_revision": None,
                    "current_revision": project.revision}
        return {
            "validated": True,
            "stale": project.revision > row["revision"],
            "last_revision": row["revision"],
            "current_revision": project.revision,
            "ok": bool(row["ok"]),
            "errors": row["errors"],
            "warnings": row["warnings"],
            "completeness": row["completeness"],
        }


__all__ = ["ProjectStore", "PROJECT_FILE"]

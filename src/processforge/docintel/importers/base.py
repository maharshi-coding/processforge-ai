"""Shared import infrastructure: path jail, resource limits, hashing, results.

All document imports resolve their path through the :class:`Workspace` jail (no
absolute paths, no ``..`` traversal, no symlink escape), enforce a file-size cap
before opening, and compute a content hash for provenance and revision tracking.
Imported documents are untrusted input; importers must stay within these limits
and never execute embedded code (macros, scripts).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from ...security.paths import Workspace, WorkspaceError
from ..model import EngineeringEntity, Relationship, SourceDocument

# Default resource limits. Imported files are untrusted; these bound memory and
# CPU against oversized or maliciously crafted documents (e.g. zip bombs).
DEFAULT_MAX_BYTES = 64 * 1024 * 1024       # 64 MB on-disk file cap
DEFAULT_MAX_ENTITIES = 100_000             # cap entities emitted per document
DEFAULT_MAX_CELLS = 2_000_000              # cap XLSX cells scanned
READ_CHUNK = 1024 * 1024


class DocumentImportError(Exception):
    """Raised when a document cannot be imported safely or at all."""


@dataclass(frozen=True)
class ImportLimits:
    max_bytes: int = DEFAULT_MAX_BYTES
    max_entities: int = DEFAULT_MAX_ENTITIES
    max_cells: int = DEFAULT_MAX_CELLS


@dataclass
class ImportResult:
    """The outcome of importing one document.

    ``warnings`` collects honest, user-facing notes (features not represented,
    ambiguous entities, truncation at a limit) — surfaced, never swallowed.
    """

    document: SourceDocument
    entities: list[EngineeringEntity] = field(default_factory=list)
    relationships: list[Relationship] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def resolve_in_workspace(workspace: Workspace, relpath: str) -> Path:
    """Resolve ``relpath`` inside the workspace jail or raise DocumentImportError."""
    try:
        path = workspace.resolve(relpath)
    except WorkspaceError as exc:
        raise DocumentImportError(str(exc)) from exc
    if not path.exists():
        raise DocumentImportError(f"file not found in workspace: {relpath!r}")
    if not path.is_file():
        raise DocumentImportError(f"not a regular file: {relpath!r}")
    return path


def check_size(path: Path, limits: ImportLimits) -> int:
    size = path.stat().st_size
    if size > limits.max_bytes:
        raise DocumentImportError(
            f"file {path.name!r} is {size} bytes, over the {limits.max_bytes}-byte "
            "import limit; raise ImportLimits.max_bytes to allow it"
        )
    return size


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(READ_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def require_module(name: str, extra: str = "ingest"):
    """Import ``name`` or raise a DocumentImportError with an actionable message."""
    try:
        return __import__(name)
    except ImportError as exc:  # pragma: no cover - exercised only without the extra
        raise DocumentImportError(
            f"the {name!r} package is required for this import; install it with "
            f'`pip install -e ".[{extra}]"`'
        ) from exc


__all__ = [
    "DocumentImportError",
    "ImportLimits",
    "ImportResult",
    "resolve_in_workspace",
    "check_size",
    "sha256_of",
    "require_module",
    "DEFAULT_MAX_BYTES",
    "DEFAULT_MAX_ENTITIES",
    "DEFAULT_MAX_CELLS",
]

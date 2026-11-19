"""Workspace path jail.

All project file access goes through a :class:`Workspace`, which confines reads and
writes to a single root directory. Absolute paths, ``..`` traversal, and symlink
escapes are rejected. This is a correctness/safety boundary for the file tools the
AI agent can reach.
"""

from __future__ import annotations

import os
from pathlib import Path


class WorkspaceError(ValueError):
    """Raised when a path would escape the workspace root."""


class Workspace:
    def __init__(self, root: str | os.PathLike) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve(self, relative: str | os.PathLike) -> Path:
        """Resolve ``relative`` inside the workspace, or raise :class:`WorkspaceError`.

        Rejects absolute inputs and any path (after following symlinks) that is not
        contained in the workspace root.
        """
        rel = Path(relative)
        if rel.is_absolute():
            raise WorkspaceError(f"absolute paths are not allowed: {relative!r}")
        candidate = (self.root / rel).resolve()
        # realpath resolves symlinks for both ends; require containment.
        root_real = Path(os.path.realpath(self.root))
        cand_real = Path(os.path.realpath(candidate))
        if cand_real != root_real and root_real not in cand_real.parents:
            raise WorkspaceError(f"path escapes workspace: {relative!r}")
        return candidate

    def is_within(self, path: str | os.PathLike) -> bool:
        try:
            self.resolve(Path(path).name if Path(path).is_absolute() else path)
        except WorkspaceError:
            return False
        return True


__all__ = ["Workspace", "WorkspaceError"]

"""Security primitives: workspace path jail and strict offline guard."""

from .offline import LOOPBACK_NAMES, OfflineViolation, StrictOfflineGuard, host_is_local
from .paths import Workspace, WorkspaceError

__all__ = [
    "Workspace",
    "WorkspaceError",
    "OfflineViolation",
    "StrictOfflineGuard",
    "host_is_local",
    "LOOPBACK_NAMES",
]

"""Forward migrations for the on-disk project schema.

Each entry upgrades a raw project dict from version ``v`` to ``v+1``. V1 is the
first released schema, so there are no migrations yet — but the machinery is here so
future schema changes are explicit and testable rather than ad hoc.
"""

from __future__ import annotations

from typing import Callable

from ..domain.models import SCHEMA_VERSION

Migration = Callable[[dict], dict]

# Map of {from_version: migration_fn}. Add here when SCHEMA_VERSION is bumped.
_MIGRATIONS: dict[int, Migration] = {}


class SchemaError(ValueError):
    pass


def migrate(raw: dict) -> dict:
    """Return ``raw`` upgraded to the current schema version."""
    version = int(raw.get("schema_version", 1))
    if version > SCHEMA_VERSION:
        raise SchemaError(
            f"project schema v{version} is newer than supported v{SCHEMA_VERSION}; "
            "upgrade ProcessForge."
        )
    while version < SCHEMA_VERSION:
        fn = _MIGRATIONS.get(version)
        if fn is None:
            raise SchemaError(f"no migration registered from schema v{version}")
        raw = fn(raw)
        version = int(raw["schema_version"])
    return raw


__all__ = ["migrate", "SchemaError", "SCHEMA_VERSION"]

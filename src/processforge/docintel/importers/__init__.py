"""Document import adapters.

Each adapter turns one engineering document format into a structured
:class:`ImportResult` (a :class:`SourceDocument` plus provenance-tagged entities).
Adapters resolve paths through the workspace jail and enforce resource limits;
unsupported formats and unsafe paths raise :class:`DocumentImportError`.
"""

from __future__ import annotations

from pathlib import Path

from .base import (
    DocumentImportError,
    ImportLimits,
    ImportResult,
    sha256_of,
)
from .csv_importer import import_csv
from .dxf_importer import import_dxf
from .pdf_importer import import_pdf
from .xlsx_importer import import_xlsx

# Extension → importer. XLSM is routed to the XLSX importer (macros never loaded).
_DISPATCH = {
    ".dxf": import_dxf,
    ".xlsx": import_xlsx,
    ".xlsm": import_xlsx,
    ".csv": import_csv,
    ".pdf": import_pdf,
}


def supported_extensions() -> list[str]:
    return sorted(_DISPATCH)


def import_document(
    workspace,
    relpath: str,
    *,
    limits: ImportLimits | None = None,
    document_id: str | None = None,
) -> ImportResult:
    """Import ``relpath`` using the adapter for its extension.

    Raises :class:`DocumentImportError` for an unsupported extension, an unsafe
    path, a missing file, or an over-limit / unreadable document.
    """
    ext = Path(relpath).suffix.lower()
    importer = _DISPATCH.get(ext)
    if importer is None:
        raise DocumentImportError(
            f"unsupported document type {ext!r}; supported: {supported_extensions()}"
        )
    return importer(workspace, relpath, limits=limits, document_id=document_id)


__all__ = [
    "import_document",
    "import_dxf",
    "import_xlsx",
    "import_csv",
    "import_pdf",
    "supported_extensions",
    "DocumentImportError",
    "ImportLimits",
    "ImportResult",
    "sha256_of",
]

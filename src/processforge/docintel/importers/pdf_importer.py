"""PDF importer — machine-readable text only (pypdf).

Extracts text from a machine-readable PDF and recognises engineering tags
(equipment, instruments, lines) in it, each with a source-page reference. Pages
with no extractable text (scanned or purely graphical) are reported as
unsupported, not silently skipped. This importer makes **no** claim to understand
P&ID diagrams graphically — it only reads text tags — and that limitation is
disclosed on every imported PDF.
"""

from __future__ import annotations

import re
from pathlib import Path

from ..model import (
    DocumentKind,
    EngineeringEntity,
    EntityType,
    SourceDocument,
    SourceRef,
    ValueStatus,
)
from ..tags import classify_tag
from .base import (
    DocumentImportError,
    ImportLimits,
    ImportResult,
    check_size,
    require_module,
    resolve_in_workspace,
    sha256_of,
)

# Candidate tag tokens: letters/digits with dashes, dots and inch-marks (for line
# numbers like 6"-CS-1001). Whitespace and most punctuation separate tokens.
_TOKEN_RE = re.compile(r'[A-Za-z0-9"\-\.]{3,}')


def import_pdf(
    workspace,
    relpath: str,
    *,
    limits: ImportLimits | None = None,
    document_id: str | None = None,
) -> ImportResult:
    """Import engineering tags from a machine-readable PDF's text."""
    limits = limits or ImportLimits()
    path: Path = resolve_in_workspace(workspace, relpath)
    size = check_size(path, limits)
    digest = sha256_of(path)

    require_module("pypdf")
    import pypdf

    try:
        reader = pypdf.PdfReader(str(path))
        page_count = len(reader.pages)
    except Exception as exc:  # noqa: BLE001 - pypdf raises various read errors
        raise DocumentImportError(f"could not read PDF {relpath!r}: {exc}") from exc

    kwargs = {"kind": DocumentKind.PDF, "filename": path.name, "relpath": relpath,
              "sha256": digest, "size_bytes": size, "metadata": {"pages": page_count}}
    if document_id is not None:
        kwargs["id"] = document_id
    document = SourceDocument(**kwargs)
    result = ImportResult(document=document, warnings=[])

    merged: dict[tuple[str, str], EngineeringEntity] = {}
    empty_pages: list[int] = []

    for page_no in range(1, page_count + 1):
        try:
            text = reader.pages[page_no - 1].extract_text() or ""
        except Exception:  # noqa: BLE001 - a bad page should not abort the whole import
            text = ""
        if not text.strip():
            empty_pages.append(page_no)
            continue
        seen: set[tuple[str, str]] = set()
        for raw in _TOKEN_RE.findall(text):
            tok = raw.strip(".").strip()
            if len(tok) < 3:
                continue
            guess = classify_tag(tok)
            if not guess.is_confident or guess.entity_type is EntityType.UNKNOWN:
                continue
            key = (guess.entity_type.value, tok.casefold())
            if key in seen:
                continue
            seen.add(key)
            src = SourceRef(document_id=document.id, location=f"page {page_no}",
                            method="pdf_text", confidence=round(guess.confidence * 0.9, 2),
                            detail=guess.reason)
            if key in merged:
                merged[key].sources.append(src)
                continue
            if len(result.entities) >= limits.max_entities:
                result.warnings.append("entity limit reached; extraction truncated")
                break
            ent = EngineeringEntity(entity_type=guess.entity_type, tag=tok, sources=[src],
                                    status=ValueStatus.EXPLICIT, ambiguous=False,
                                    notes="recognised in PDF text")
            merged[key] = ent
            result.entities.append(ent)

    document.metadata["empty_pages"] = empty_pages
    document.unsupported.append(
        "only machine-readable text is extracted; graphical P&ID content is NOT "
        "interpreted (no diagram understanding)")
    if empty_pages:
        document.unsupported.append(
            f"pages with no extractable text (scanned/graphical), not imported: {empty_pages}")
        result.warnings.append(f"{len(empty_pages)} page(s) had no extractable text; "
                               "scanned or graphical content is not supported")
    if not result.entities and not empty_pages:
        result.warnings.append("no engineering tags recognised in the PDF text")
    return result


__all__ = ["import_pdf"]

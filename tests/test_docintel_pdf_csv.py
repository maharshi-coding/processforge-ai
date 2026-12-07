"""Import tests for CSV registers and machine-readable PDFs."""

from __future__ import annotations

import pytest

from processforge.docintel.consistency import run_consistency_checks
from processforge.docintel.importers import (
    DocumentImportError,
    import_csv,
    import_document,
    import_pdf,
    supported_extensions,
)
from processforge.docintel.link import build_linked_model
from processforge.docintel.model import DocumentKind, EntityType
from processforge.docintel.samples import (
    build_sample_equipment_csv,
    build_sample_pid,
    build_sample_tag_pdf,
)
from processforge.validation.findings import CheckStatus


def _tag(result, tag):
    return next((e for e in result.entities if e.tag.casefold() == tag.casefold()), None)


def test_supported_extensions_include_csv_pdf():
    exts = supported_extensions()
    assert ".csv" in exts and ".pdf" in exts


# ----------------------------------------------------------------------- CSV
def test_csv_register_import(workspace):
    build_sample_equipment_csv(workspace.root / "eq.csv")
    result = import_document(workspace, "eq.csv")
    assert result.document.kind == DocumentKind.CSV
    assert _tag(result, "P-101A").entity_type == EntityType.PUMP
    assert _tag(result, "V-201").entity_type == EntityType.VESSEL
    assert result.document.metadata["register"]["kind"] == "equipment_list"
    assert _tag(result, "P-101A").sources[0].method == "csv_row"


def test_csv_participates_in_consistency(workspace):
    # A DXF drawing + a CSV equipment list must let the equipment cross-check run.
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_equipment_csv(workspace.root / "eq.csv")
    model, links = build_linked_model("demo", [
        import_document(workspace, "unit.dxf"),
        import_document(workspace, "eq.csv"),
    ])
    report = run_consistency_checks(model, links.unresolved)
    rec = next(c for c in report.checks if c.check == "equipment_drawing_vs_register")
    assert rec.status == CheckStatus.PASSED  # ran (not skipped) and found P-101A/V-201 consistent


# ----------------------------------------------------------------------- PDF
def test_pdf_text_extraction_with_page_refs(workspace):
    build_sample_tag_pdf(workspace.root / "doc.pdf")
    result = import_document(workspace, "doc.pdf")
    assert result.document.kind == DocumentKind.PDF
    assert _tag(result, "P-101A").entity_type == EntityType.PUMP
    assert _tag(result, "FT-100").entity_type == EntityType.INSTRUMENT
    assert _tag(result, '6"-CS-1001').entity_type == EntityType.PIPELINE
    assert _tag(result, "P-101A").sources[0].location == "page 1"
    assert _tag(result, "P-101A").sources[0].method == "pdf_text"


def test_pdf_reports_empty_pages_and_no_diagram_claim(workspace):
    build_sample_tag_pdf(workspace.root / "doc.pdf")
    result = import_pdf(workspace, "doc.pdf")
    # Page 2 is blank → reported as unsupported/empty, not silently dropped.
    assert result.document.metadata["empty_pages"] == [2]
    assert any("no extractable text" in w for w in result.warnings)
    # The graphical-understanding limitation is always disclosed.
    assert any("not interpreted" in u.lower() for u in result.document.unsupported)


def test_pdf_and_csv_reject_bad_paths(workspace):
    with pytest.raises(DocumentImportError):
        import_pdf(workspace, "../escape.pdf")
    with pytest.raises(DocumentImportError):
        import_csv(workspace, "missing.csv")

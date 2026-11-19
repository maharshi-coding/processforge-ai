"""Engineering export subsystem.

Deterministic renderers that turn a :class:`~processforge.domain.models.Project`
into shareable artifacts: CSV (streams/equipment), SVG (flowsheet), PDF (a full
engineering summary) and validated JSON import/export.

Every generated report is explicit about units, assumptions, validation findings,
timestamps, the project revision, and the calculations ProcessForge does *not*
perform. Reports are drafts for human review, never certified engineering output.
"""

from __future__ import annotations

from .csv_export import equipment_csv, streams_csv
from .jsonio import ProjectImportError, export_project_json, import_project_json
from .pdf_export import summary_pdf, summary_pdf_bytes
from .report import ReportBundle, build_report
from .svg_export import flowsheet_svg

__all__ = [
    "streams_csv",
    "equipment_csv",
    "flowsheet_svg",
    "summary_pdf",
    "summary_pdf_bytes",
    "export_project_json",
    "import_project_json",
    "ProjectImportError",
    "ReportBundle",
    "build_report",
]

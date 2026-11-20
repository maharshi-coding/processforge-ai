"""PDF engineering summary report (reportlab, BSD-licensed).

The report is a review artifact, not a certificate. Every page footer carries the
project revision and a draft notice, and the body states the assumptions, the units,
the validation findings (the authority on supported checks), and — explicitly — the
calculations ProcessForge does not perform.
"""

from __future__ import annotations

import io
from typing import Optional

from ..domain.models import Project, UnitValue
from .report import ReportBundle, build_report


def _fmt(uv: Optional[UnitValue]) -> str:
    if uv is None:
        return "—"
    return f"{uv.value:g} {uv.unit}".strip()


def _composition(comp: dict[str, float]) -> str:
    if not comp:
        return "—"
    return ", ".join(f"{k}={comp[k]:g}" for k in sorted(comp))


def summary_pdf_bytes(project: Project, bundle: Optional[ReportBundle] = None) -> bytes:
    # Imported lazily so the rest of the export package works even if reportlab is
    # somehow absent; it is a declared dependency, so this normally always succeeds.
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import (
            Paragraph,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise RuntimeError(
            "PDF export requires 'reportlab' (pip install reportlab)"
        ) from exc

    bundle = bundle or build_report(project)
    buf = io.BytesIO()

    styles = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=styles["Normal"], fontSize=8, leading=10)
    cell = ParagraphStyle("cell", parent=body, fontSize=7.5, leading=9)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontSize=12, spaceBefore=10, spaceAfter=4)
    small = ParagraphStyle("small", parent=body, fontSize=7, textColor=colors.HexColor("#555555"))
    draft = ParagraphStyle("draft", parent=body, fontSize=8, textColor=colors.HexColor("#b45309"))

    def _footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#94a3b8"))
        canvas.drawString(
            15 * mm, 8 * mm,
            f"ProcessForge AI v{bundle.tool_version}  ·  {project.name}  ·  "
            f"revision {project.revision}  ·  DRAFT — not independently verified",
        )
        canvas.drawRightString(
            landscape(A4)[0] - 15 * mm, 8 * mm, f"page {doc.page}",
        )
        canvas.restoreState()

    doc = SimpleDocTemplate(
        buf, pagesize=landscape(A4),
        leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
        title=f"ProcessForge report — {project.name}",
    )
    story: list = []

    # --- header -----------------------------------------------------------
    story.append(Paragraph(f"ProcessForge Engineering Summary — {project.name}", styles["Title"]))
    gen = bundle.generated_at.strftime("%Y-%m-%d %H:%M UTC")
    story.append(Paragraph(
        f"Project id <b>{project.id}</b> · revision <b>{project.revision}</b> · "
        f"generated <b>{gen}</b> · {len(project.equipment)} equipment, "
        f"{len(project.streams)} streams, {len(project.components)} components", small))
    story.append(Spacer(1, 4))
    story.append(Paragraph("<b>" + bundle.safety_notice + "</b>", draft))
    if project.description:
        story.append(Spacer(1, 4))
        story.append(Paragraph(project.description, body))

    # --- equipment --------------------------------------------------------
    story.append(Paragraph("Equipment", h2))
    if project.equipment:
        data = [["ID", "Name", "Kind", "Parameters"]]
        for e in project.equipment:
            params = ", ".join(f"{k}={_fmt(v)}" for k, v in sorted(e.params.items())) or "—"
            data.append([e.id, e.name or "—", e.kind.value, Paragraph(params, cell)])
        t = Table(data, colWidths=[70, 150, 90, 380], repeatRows=1)
        t.setStyle(_table_style(colors))
        story.append(t)
    else:
        story.append(Paragraph("No equipment.", body))

    # --- streams ----------------------------------------------------------
    story.append(Paragraph("Streams", h2))
    if project.streams:
        data = [["ID", "Name", "From", "To", "Mass flow", "Temp.", "Pressure", "cp", "Composition"]]
        for s in project.streams:
            data.append([
                s.id, Paragraph(s.name or "—", cell),
                s.source or "(feed)", s.target or "(product)",
                _fmt(s.mass_flow), _fmt(s.temperature), _fmt(s.pressure), _fmt(s.cp),
                Paragraph(_composition(s.composition), cell),
            ])
        t = Table(data, colWidths=[55, 95, 55, 60, 80, 70, 80, 80, 115], repeatRows=1)
        t.setStyle(_table_style(colors))
        story.append(t)
    else:
        story.append(Paragraph("No streams.", body))

    # --- balances ---------------------------------------------------------
    story.append(Paragraph("Conservation balances (per node)", h2))
    any_balance = False
    for nb in bundle.balances:
        lines = [f"<b>{nb.name}</b> ({nb.kind}, id {nb.node})"]
        if nb.mass is not None:
            any_balance = True
            m = nb.mass
            verdict = "BALANCED" if m.balanced else "NOT BALANCED"
            lines.append(
                f"Mass: in {m.total_in:g} / out {m.total_out:g} kg/s · residual "
                f"{m.residual:.3g} (rel {m.relative_residual:.2e}) → <b>{verdict}</b>")
        elif nb.mass_skipped:
            lines.append(f"Mass: not computed — {nb.mass_skipped}")
        if nb.energy is not None:
            any_balance = True
            en = nb.energy
            verdict = "BALANCED" if en.balanced else "NOT BALANCED"
            lines.append(
                f"Energy: in {en.enthalpy_in:.4g} / out {en.enthalpy_out:.4g} W "
                f"(duty {en.duty:g} W) · residual {en.residual:.3g} "
                f"(rel {en.relative_residual:.2e}) → <b>{verdict}</b>")
        elif nb.energy_skipped:
            lines.append(f"Energy: not computed — {nb.energy_skipped}")
        story.append(Paragraph("<br/>".join(lines), body))
        story.append(Spacer(1, 3))
    if not any_balance:
        story.append(Paragraph("No balances could be computed (insufficient connected data).", body))

    # --- validation completeness -----------------------------------------
    v = bundle.validation
    comp = v.completeness.value.upper()
    comp_color = {"VALIDATED": "#15803d", "INCOMPLETE": "#b45309",
                  "FAILED": "#b91c1c"}.get(comp, "#555555")
    cc = v.check_counts()
    story.append(Paragraph("Validation completeness", h2))
    story.append(Paragraph(
        f'<b><font color="{comp_color}">{comp}</font></b> — {v.completeness_reason}', body))
    story.append(Paragraph(
        f"Checks: {cc['passed']} passed, {cc['failed']} failed, "
        f"{cc['skipped_required']} required skipped, {cc['skipped_optional']} optional skipped. "
        "INCOMPLETE means a required engineering check could not run — it is not a passing "
        "result, and it is distinct from a design with no violations.", small))
    for c in v.required_skipped():
        miss = ", ".join(c.missing_inputs) or "required inputs"
        story.append(Paragraph(f"• {c.title}: not evaluated — missing {miss}", body))
    story.append(Spacer(1, 4))

    # --- validation findings ---------------------------------------------
    counts = v.counts()
    story.append(Paragraph(
        f"Validation findings — {counts['error']} error(s), {counts['warning']} warning(s), "
        f"{counts['info']} info", h2))
    story.append(Paragraph(
        "The deterministic validation engine is the authority on every supported "
        "check. A clean run does not certify the design.", small))
    if bundle.validation.findings:
        data = [["Severity", "Entity", "Finding", "Explanation", "Suggested action"]]
        for f in bundle.validation.findings:
            data.append([
                f.severity.value.upper(),
                f.entity or "—",
                Paragraph(f.title, cell),
                Paragraph(f.explanation, cell),
                Paragraph(f.suggestion or "—", cell),
            ])
        t = Table(data, colWidths=[55, 80, 150, 270, 135], repeatRows=1)
        t.setStyle(_findings_style(colors, bundle.validation.findings))
        story.append(t)
    else:
        story.append(Paragraph("No findings.", body))

    # --- assumptions & scope ---------------------------------------------
    story.append(Paragraph("Assumptions", h2))
    assumptions = bundle.assumptions()
    if assumptions:
        for a in assumptions:
            story.append(Paragraph(f"• {a}", body))
    else:
        story.append(Paragraph("No explicit assumptions recorded.", body))

    story.append(Paragraph("Calculations NOT performed (out of scope)", h2))
    for u in bundle.unsupported:
        story.append(Paragraph(f"• {u}", body))

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def _table_style(colors):
    from reportlab.platypus import TableStyle

    return TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f5f9")]),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ])


def _findings_style(colors, findings):
    style = _table_style(colors)
    sev_color = {
        "error": colors.HexColor("#fee2e2"),
        "warning": colors.HexColor("#fef9c3"),
        "info": colors.HexColor("#e0f2fe"),
    }
    for i, f in enumerate(findings, start=1):
        c = sev_color.get(f.severity.value)
        if c is not None:
            style.add("BACKGROUND", (0, i), (0, i), c)
    return style


def summary_pdf(project: Project, path, bundle: Optional[ReportBundle] = None) -> str:
    data = summary_pdf_bytes(project, bundle=bundle)
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


__all__ = ["summary_pdf", "summary_pdf_bytes"]

"""Synthetic example-project generators (original, reproducible).

These build a tiny, self-contained engineering project — a P&ID-style DXF and a
matching set of registers (equipment / motor / line) — used by the tests and the
standby-pump demo. Everything is generated programmatically so nothing proprietary
is ever vendored. Requires the ``ingest`` extra (ezdxf, openpyxl); the imports are
lazy so importing this module without it is harmless.

The sample intentionally contains a duty pump ``P-101A``, a vessel ``V-201``, an
instrument ``FT-100``, a line ``6"-CS-1001``, a title block carrying a revision,
and some uninterpreted geometry.
"""

from __future__ import annotations

from pathlib import Path


def build_sample_pid(path: str | Path) -> Path:
    """Write a small synthetic P&ID DXF to ``path`` and return it."""
    import ezdxf

    doc = ezdxf.new("R2010")
    for layer in ("EQUIPMENT", "PIPING", "INSTRUMENTS", "TITLE"):
        if layer not in doc.layers:
            doc.layers.add(layer)

    pump = doc.blocks.new(name="CENTRIFUGAL_PUMP")
    pump.add_circle((0, 0), radius=1.0)
    pump.add_attdef(tag="TAG", insert=(0, 1.5), dxfattribs={"height": 0.4})

    vessel = doc.blocks.new(name="VESSEL")
    vessel.add_lwpolyline([(0, 0), (2, 0), (2, 4), (0, 4), (0, 0)])
    vessel.add_attdef(tag="TAG", insert=(0, 4.5), dxfattribs={"height": 0.4})

    bubble = doc.blocks.new(name="INSTRUMENT_BUBBLE")
    bubble.add_circle((0, 0), radius=0.6)
    bubble.add_attdef(tag="TAG", insert=(0, 0.8), dxfattribs={"height": 0.3})

    title = doc.blocks.new(name="TITLE_BLOCK")
    title.add_lwpolyline([(0, 0), (10, 0), (10, 3), (0, 3), (0, 0)])
    title.add_attdef(tag="REV", insert=(1, 1), dxfattribs={"height": 0.3})

    msp = doc.modelspace()

    def place(block: str, point: tuple[float, float], values: dict[str, str], layer: str):
        ref = msp.add_blockref(block, point, dxfattribs={"layer": layer})
        ref.add_auto_attribs(values)
        return ref

    place("CENTRIFUGAL_PUMP", (10, 10), {"TAG": "P-101A"}, "EQUIPMENT")
    place("VESSEL", (30, 20), {"TAG": "V-201"}, "EQUIPMENT")
    place("INSTRUMENT_BUBBLE", (12, 14), {"TAG": "FT-100"}, "INSTRUMENTS")
    place("TITLE_BLOCK", (0, 0), {"REV": "A"}, "TITLE")

    msp.add_text('6"-CS-1001', dxfattribs={"layer": "PIPING", "height": 0.5}).set_placement((15, 10))
    msp.add_line((11, 10), (29, 20), dxfattribs={"layer": "PIPING"})

    path = Path(path)
    doc.saveas(str(path))
    return path


def build_sample_registers(path: str | Path) -> Path:
    """Write a synthetic multi-sheet engineering register XLSX to ``path``."""
    import openpyxl

    wb = openpyxl.Workbook()

    eq = wb.active
    eq.title = "Equipment"
    eq.append(["Tag No", "Description", "Type", "Service"])
    eq.append(["P-101A", "Crude Feed Pump", "Pump", "Crude feed"])
    eq.append(["V-201", "Surge Drum", "Vessel", "Feed surge"])

    mot = wb.create_sheet("Motors")
    mot.append(["Motor No", "Driven Equipment", "Rating kW", "RPM"])
    mot.append(["M-101A", "P-101A", "=15*1", 2950])  # formula cell in Rating kW

    lines = wb.create_sheet("Lines")
    lines.append(["Line No", "From", "To", "Size"])
    lines.append(['6"-CS-1001', "V-201", "P-101A", '6"'])

    path = Path(path)
    wb.save(str(path))
    return path


def build_sample_connected_pid(path: str | Path) -> Path:
    """A P&ID with real connectivity: P-101A on a suction and a discharge line.

    The duty pump P-101A (insert at (10,10)) has a suction line from a plant feed
    and a discharge line to vessel V-201 (insert at (30,20)); both line ends
    coincide exactly with the insertion points, so connectivity recovery verifies
    them. The discharge line carries the line number 6"-CS-1001.
    """
    import ezdxf

    doc = ezdxf.new("R2010")
    for layer in ("EQUIPMENT", "PIPING", "INSTRUMENTS", "TITLE"):
        if layer not in doc.layers:
            doc.layers.add(layer)

    pump = doc.blocks.new(name="CENTRIFUGAL_PUMP")
    pump.add_circle((0, 0), radius=1.0)
    pump.add_attdef(tag="TAG", insert=(0, 1.5), dxfattribs={"height": 0.4})
    vessel = doc.blocks.new(name="VESSEL")
    vessel.add_lwpolyline([(0, 0), (2, 0), (2, 4), (0, 4), (0, 0)])
    vessel.add_attdef(tag="TAG", insert=(0, 4.5), dxfattribs={"height": 0.4})
    bubble = doc.blocks.new(name="INSTRUMENT_BUBBLE")
    bubble.add_circle((0, 0), radius=0.6)
    bubble.add_attdef(tag="TAG", insert=(0, 0.8), dxfattribs={"height": 0.3})
    title = doc.blocks.new(name="TITLE_BLOCK")
    title.add_lwpolyline([(0, 0), (10, 0), (10, 3), (0, 3), (0, 0)])
    title.add_attdef(tag="REV", insert=(1, 1), dxfattribs={"height": 0.3})

    msp = doc.modelspace()

    def place(block, point, values, layer):
        ref = msp.add_blockref(block, point, dxfattribs={"layer": layer})
        ref.add_auto_attribs(values)
        return ref

    place("CENTRIFUGAL_PUMP", (10, 10), {"TAG": "P-101A"}, "EQUIPMENT")
    place("VESSEL", (30, 20), {"TAG": "V-201"}, "EQUIPMENT")
    place("INSTRUMENT_BUBBLE", (12, 14), {"TAG": "FT-100"}, "INSTRUMENTS")
    place("TITLE_BLOCK", (0, 0), {"REV": "A"}, "TITLE")

    # Suction line (plant feed -> P-101A) and discharge line (P-101A -> V-201).
    msp.add_line((2, 10), (10, 10), dxfattribs={"layer": "PIPING"})
    msp.add_line((10, 10), (30, 20), dxfattribs={"layer": "PIPING"})
    # Line number placed on the discharge segment (at its midpoint (20,15)).
    msp.add_text('6"-CS-1001', dxfattribs={"layer": "PIPING", "height": 0.5}).set_placement((20, 15))

    path = Path(path)
    doc.saveas(str(path))
    return path


def build_sample_equipment_csv(path: str | Path, *, service: str = "Crude feed") -> Path:
    """Write a synthetic equipment-list CSV to ``path``.

    ``service`` sets P-101A's Service value. Passing a value that differs from the
    XLSX register (``"Crude feed"``) creates a deliberate cross-document conflict
    for the conflict-detection demonstration.
    """
    import csv

    rows = [
        ["Tag No", "Description", "Type", "Service"],
        ["P-101A", "Crude Feed Pump", "Pump", service],
        ["V-201", "Surge Drum", "Vessel", "Feed surge"],
    ]
    p = Path(path)
    with p.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(rows)
    return p


def build_sample_tag_pdf(path: str | Path) -> Path:
    """Write a synthetic machine-readable PDF (page 1 has tags, page 2 is blank)."""
    from reportlab.pdfgen import canvas

    p = Path(path)
    c = canvas.Canvas(str(p))
    c.setFont("Helvetica", 12)
    c.drawString(72, 760, "Equipment and Instrument List")
    c.drawString(72, 740, "P-101A  Crude Feed Pump")
    c.drawString(72, 720, "FT-100  Flow Transmitter")
    c.drawString(72, 700, 'Line 6"-CS-1001  from V-201 to P-101A')
    c.showPage()   # finalize page 1 (with text)
    c.showPage()   # a second page with no text (exercises the scanned/empty path)
    c.save()
    return p


__all__ = [
    "build_sample_pid",
    "build_sample_connected_pid",
    "build_sample_registers",
    "build_sample_equipment_csv",
    "build_sample_tag_pdf",
]

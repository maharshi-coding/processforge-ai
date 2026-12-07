"""DXF drawing importer (ezdxf).

Extracts the structured content of a DXF drawing — layers, block definitions,
block references (INSERTs) and their attributes, and TEXT/MTEXT annotations — and
turns the parts we can confidently interpret into :class:`EngineeringEntity`
records with full source provenance (the original DXF entity *handle* is kept as
the location, so edits later can target the exact entity).

Interpretation rules (V1, deliberately conservative):

* An INSERT carrying a tag-like attribute (TAG/TAGNO/NUMBER/...) becomes an
  entity; its tag is read verbatim (EXPLICIT) and its type comes from the block
  name when that indicates one, otherwise from the advisory tag classifier.
* An INSERT whose block name indicates an equipment/instrument type but has no
  tag attribute becomes an entity with an empty tag and ``ambiguous=True`` — we
  record that something is there without inventing its identity.
* TEXT/MTEXT that is exactly a line-number token becomes a PIPELINE entity
  (lines are conventionally annotated as text).
* Raw geometry (LINE, LWPOLYLINE, CIRCLE, ...) and unrecognised INSERTs are
  **not** turned into entities; they are counted in the document metadata and the
  importer notes that drawing topology is not yet interpreted as connections.
"""

from __future__ import annotations

from pathlib import Path

from ..model import (
    DocumentKind,
    EngineeringEntity,
    EntityType,
    SourceDocument,
    SourceRef,
    ValueStatus,
)
from ..tags import classify_tag, looks_like_line_number
from .base import (
    ImportLimits,
    ImportResult,
    check_size,
    require_module,
    sha256_of,
)

# Attribute tags (case-insensitive) that commonly hold an equipment/instrument tag.
_TAG_ATTR_KEYS = {"TAG", "TAGNO", "TAGNUM", "TAGNUMBER", "NUMBER", "NO",
                  "EQUIP", "EQUIPMENT", "ITEM", "ITEMNO", "INSTR", "INSTRUMENT"}
_REV_ATTR_KEYS = {"REV", "REVISION", "REVNO"}

# Substrings in a block name that indicate an equipment/instrument type.
_BLOCK_NAME_HINTS: list[tuple[str, EntityType]] = [
    ("CENTRIFUGAL", EntityType.PUMP),
    ("PUMP", EntityType.PUMP),
    ("EXCHANGER", EntityType.HEAT_EXCHANGER),
    ("HTEXCH", EntityType.HEAT_EXCHANGER),
    ("COOLER", EntityType.HEAT_EXCHANGER),
    ("HEATER", EntityType.HEAT_EXCHANGER),
    ("VESSEL", EntityType.VESSEL),
    ("DRUM", EntityType.VESSEL),
    ("COLUMN", EntityType.VESSEL),
    ("TANK", EntityType.TANK),
    ("COMPRESSOR", EntityType.COMPRESSOR),
    ("MOTOR", EntityType.MOTOR),
    ("VALVE", EntityType.VALVE),
    ("INSTRUMENT", EntityType.INSTRUMENT),
    ("INSTR", EntityType.INSTRUMENT),
]


def _block_name_type(block_name: str) -> EntityType | None:
    up = (block_name or "").upper()
    for needle, etype in _BLOCK_NAME_HINTS:
        if needle in up:
            return etype
    return None


def _resolve_type(tag: str, block_name: str) -> tuple[EntityType, bool, str]:
    """Decide (entity_type, ambiguous, reason) from a block name and/or tag."""
    bt = _block_name_type(block_name)
    if bt is not None:
        return bt, False, f"block name {block_name!r} indicates {bt.value}"
    if tag:
        guess = classify_tag(tag)
        if guess.is_confident:
            return guess.entity_type, False, guess.reason
        return (guess.entity_type if guess.entity_type is not EntityType.UNKNOWN
                else EntityType.EQUIPMENT), True, guess.reason
    return EntityType.UNKNOWN, True, "no block-name hint and no tag"


def import_dxf(
    workspace,
    relpath: str,
    *,
    limits: ImportLimits | None = None,
    document_id: str | None = None,
) -> ImportResult:
    """Import a DXF drawing from ``relpath`` inside ``workspace``."""
    from .base import resolve_in_workspace

    limits = limits or ImportLimits()
    path: Path = resolve_in_workspace(workspace, relpath)
    size = check_size(path, limits)
    digest = sha256_of(path)

    require_module("ezdxf")
    import ezdxf
    from ezdxf.lldxf.const import DXFError

    try:
        drawing = ezdxf.readfile(str(path))
    except (DXFError, OSError) as exc:
        from .base import DocumentImportError
        raise DocumentImportError(f"could not read DXF {relpath!r}: {exc}") from exc

    msp = drawing.modelspace()

    layers = sorted(layer.dxf.name for layer in drawing.layers)
    block_defs = sorted(b.name for b in drawing.blocks if not b.name.startswith("*"))

    type_counts: dict[str, int] = {}
    warnings: list[str] = []
    revision: str | None = None

    kwargs = {"kind": DocumentKind.DXF, "filename": path.name, "relpath": relpath,
              "sha256": digest, "size_bytes": size,
              "metadata": {"dxfversion": drawing.dxfversion,
                           "acad_release": drawing.acad_release,
                           "layers": layers, "block_definitions": block_defs}}
    if document_id is not None:
        kwargs["id"] = document_id
    document = SourceDocument(**kwargs)
    doc_id = document.id

    # Merge entities that share a confident (type, tag) so one object found via
    # several DXF entities becomes one record with several source references.
    merged: dict[tuple[str, str], EngineeringEntity] = {}
    result = ImportResult(document=document, warnings=warnings)

    def emit(entity: EngineeringEntity) -> None:
        if len(result.entities) >= limits.max_entities:
            return
        key = (entity.entity_type.value, entity.tag.casefold())
        if entity.tag and not entity.ambiguous and key in merged:
            merged[key].sources.extend(entity.sources)
            return
        if entity.tag and not entity.ambiguous:
            merged[key] = entity
        result.entities.append(entity)

    for e in msp:
        dxftype = e.dxftype()
        type_counts[dxftype] = type_counts.get(dxftype, 0) + 1

        if dxftype == "INSERT":
            handle = e.dxf.handle
            block_name = e.dxf.name
            try:
                ix, iy = float(e.dxf.insert.x), float(e.dxf.insert.y)
            except Exception:  # noqa: BLE001 - defensive against odd insert specs
                ix, iy = 0.0, 0.0
            attribs = {}
            for att in e.attribs:
                attribs[att.dxf.tag] = att.dxf.text
                if att.dxf.tag.upper() in _REV_ATTR_KEYS and att.dxf.text.strip():
                    revision = att.dxf.text.strip()

            tag = ""
            for k, v in attribs.items():
                if k.upper() in _TAG_ATTR_KEYS and str(v).strip():
                    tag = str(v).strip()
                    break

            etype = _block_name_type(block_name)
            if tag == "" and etype is None:
                # An unrecognised symbol (title block, border, legend). Do not
                # fabricate an entity; it is counted in type_counts only.
                continue

            resolved_type, ambiguous, reason = _resolve_type(tag, block_name)
            src = SourceRef(
                document_id=doc_id,
                location=f"handle:{handle}",
                method="dxf_block_reference",
                confidence=1.0 if tag else 0.5,
                detail=f"block={block_name!r}; {reason}",
            )
            attrs = {"block": block_name, "layer": e.dxf.layer, "x": ix, "y": iy}
            if attribs:
                attrs["dxf_attributes"] = attribs
            emit(EngineeringEntity(
                entity_type=resolved_type,
                tag=tag,
                attributes=attrs,
                sources=[src],
                status=ValueStatus.EXPLICIT if tag else ValueStatus.UNKNOWN,
                ambiguous=ambiguous,
                notes="" if tag else "symbol present but no tag attribute found",
            ))

        elif dxftype in ("TEXT", "MTEXT"):
            content = (e.text if dxftype == "MTEXT" else e.dxf.text) or ""
            token = content.strip()
            if looks_like_line_number(token):
                try:
                    tx, ty = float(e.dxf.insert.x), float(e.dxf.insert.y)
                except Exception:  # noqa: BLE001
                    tx, ty = 0.0, 0.0
                emit(EngineeringEntity(
                    entity_type=EntityType.PIPELINE,
                    tag=token.upper(),
                    attributes={"layer": e.dxf.layer, "x": tx, "y": ty, "raw_text": content},
                    sources=[SourceRef(
                        document_id=doc_id,
                        location=f"handle:{e.dxf.handle}",
                        method="dxf_text",
                        confidence=0.8,
                        detail="line-number token in drawing text",
                    )],
                    status=ValueStatus.EXPLICIT,
                ))

    document.revision = revision
    document.metadata["entity_type_counts"] = type_counts
    document.unsupported.append(
        "raw geometry (LINE/LWPOLYLINE/CIRCLE/…) is recorded as counts only; "
        "drawing topology is not yet interpreted as process connections"
    )

    ambiguous_n = sum(1 for e in result.entities if e.ambiguous)
    if ambiguous_n:
        warnings.append(f"{ambiguous_n} drawing symbol(s) had no resolvable tag; "
                        "flagged ambiguous rather than guessed")
    if len(result.entities) >= limits.max_entities:
        warnings.append(f"entity limit {limits.max_entities} reached; extraction truncated")

    return result


__all__ = ["import_dxf"]

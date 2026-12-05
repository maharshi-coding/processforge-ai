"""Conservative engineering-tag recognition (hints only).

This module recognises *shapes* of common engineering identifiers so the importer
can offer a suggested classification. It is deliberately conservative and
**advisory**: a suggestion never overrides a type that a document states
explicitly (e.g. an equipment-list "Type" column), and anything it cannot match
with reasonable confidence is reported as :data:`EntityType.UNKNOWN` with the
entity flagged ambiguous. We would rather under-classify than invent an identity.

The heuristics encode widely used conventions (ISA-5.1 instrument tags, common
process-equipment prefixes). They are documented and unit-tested; they are not a
claim of conformance to any particular company's tagging standard.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .model import EntityType

# ISA-5.1 first-letter "measured/initiating variable" set (the subset in common
# use). An instrument tag's first letter is one of these; following letters are
# function/modifier letters. We only use the first letter to decide "is this an
# instrument tag", never to assert what it measures.
_ISA_FIRST_LETTERS = set("ABCDEFGHIKLMNOPQRSTVWXYZ") - set("J")

# Instrument tag: 2–4 uppercase letters, optional dash, 2–5 digits, optional
# trailing loop/suffix letter.  Examples: FT-100, PIT-101, LIC-200A, TE1001.
_INSTRUMENT_RE = re.compile(r"^(?P<letters>[A-Z]{2,4})-?(?P<num>\d{2,5})(?P<suffix>[A-Z])?$")

# Process-equipment prefixes that are unambiguous enough to suggest a type.
# Deliberately omits bare "V" (vessel vs valve), "T" (tank vs temperature) and
# "M" (motor vs mixer) and other ambiguous single letters — those are left to a
# human or an explicit document field. "P" (pump) and "E" (exchanger) are kept as
# near-universal single-letter conventions.
_EQUIP_PREFIX: dict[str, EntityType] = {
    "P": EntityType.PUMP,
    "PU": EntityType.PUMP,
    "TK": EntityType.TANK,
    "E": EntityType.HEAT_EXCHANGER,
    "HX": EntityType.HEAT_EXCHANGER,
    "MTR": EntityType.MOTOR,
}

# Equipment tag: 1–3 letters, dash, 2–5 digits, optional trailing letter(s).
# Examples: P-101, P-101A, TK-200, HX-10.
_EQUIP_RE = re.compile(r"^(?P<prefix>[A-Z]{1,3})-(?P<num>\d{2,5})(?P<suffix>[A-Z]{0,2})$")

# Line number: a nominal size, a service/spec code, and a sequence number,
# separated by dashes. Examples: 6"-CS-1001, 150-P-1001-A1, 2"-PW-0007.
_LINE_RE = re.compile(
    r"""^\s*
        (?P<size>\d{1,3}(?:\.\d+)?"?|DN\d{2,4})   # 6", 2.5", 150, DN80
        -
        (?P<service>[A-Z]{1,4})                   # service/material code
        -
        (?P<seq>\d{3,5})                          # sequence number
        (?:-(?P<extra>[A-Z0-9]{1,6}))?            # optional spec/insulation tail
        \s*$""",
    re.VERBOSE,
)


@dataclass(frozen=True)
class TagGuess:
    """A suggested classification for a tag string."""

    entity_type: EntityType
    confidence: float   # 0..1
    reason: str

    @property
    def is_confident(self) -> bool:
        return self.entity_type is not EntityType.UNKNOWN and self.confidence >= 0.6


def looks_like_instrument(tag: str) -> bool:
    m = _INSTRUMENT_RE.match(tag.strip())
    return bool(m) and m.group("letters")[0] in _ISA_FIRST_LETTERS


def looks_like_line_number(tag: str) -> bool:
    return bool(_LINE_RE.match(tag.strip()))


def classify_tag(tag: str) -> TagGuess:
    """Suggest an :class:`EntityType` for a raw tag string.

    Returns a :class:`TagGuess`; callers decide whether to trust it (see
    :attr:`TagGuess.is_confident`). Ambiguous or unrecognised tags return
    ``UNKNOWN`` with a reason, never a guess.
    """
    t = (tag or "").strip()
    if not t:
        return TagGuess(EntityType.UNKNOWN, 0.0, "empty tag")

    up = t.upper()

    # Line numbers are the most structurally distinctive — check first.
    if looks_like_line_number(up):
        return TagGuess(EntityType.PIPELINE, 0.8, "matches line-number pattern size-service-seq")

    # A *known* equipment prefix with dash+number is strong evidence and is checked
    # before the instrument shape, because some equipment prefixes (TK, HX, MTR)
    # also match the generic ISA letter+number shape.
    m = _EQUIP_RE.match(up)
    if m and m.group("prefix") in _EQUIP_PREFIX:
        etype = _EQUIP_PREFIX[m.group("prefix")]
        return TagGuess(etype, 0.7, f"equipment prefix {m.group('prefix')!r} → {etype.value}")

    # Instrument tags: ISA-style letters + number.
    if looks_like_instrument(up):
        return TagGuess(EntityType.INSTRUMENT, 0.75,
                        "matches ISA instrument tag (variable letters + loop number)")

    # Equipment-shaped tag with an unrecognised prefix: ambiguous, not confident.
    if m:
        return TagGuess(EntityType.EQUIPMENT, 0.4,
                        f"equipment-shaped tag but prefix {m.group('prefix')!r} is ambiguous")

    return TagGuess(EntityType.UNKNOWN, 0.0, "no known tag pattern matched")


__all__ = ["TagGuess", "classify_tag", "looks_like_instrument", "looks_like_line_number"]

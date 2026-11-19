"""Typed engineering domain models (Pydantic v2).

These are the ground truth for a ProcessForge project: components, material
streams, equipment, and the directed process graph that connects them. Everything
is JSON-serializable so projects persist without a database schema migration for
the graph itself.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .units import UnitError, assert_dimension, parse_unit

SCHEMA_VERSION = 1
"""Project schema version. Bump when the on-disk project shape changes; add a
migration in ``processforge.persistence.migrations``."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


class UnitValue(BaseModel):
    """A physical quantity: a magnitude plus a unit string.

    The unit is validated at construction time (it must parse in the shared pint
    registry). Dimensional checks against an expected quantity kind are done by the
    owning field via :meth:`require`.
    """

    model_config = ConfigDict(extra="forbid")

    value: float
    unit: str = ""

    @field_validator("unit")
    @classmethod
    def _unit_parses(cls, v: str) -> str:
        parse_unit(v)  # raises UnitError if unknown
        return v

    def require(self, quantity_kind: str) -> "UnitValue":
        """Raise :class:`UnitError` unless this value matches ``quantity_kind``."""
        assert_dimension(self.unit, quantity_kind)
        return self

    def to(self, unit: str) -> float:
        from .units import convert

        return convert(self.value, self.unit, unit)


class EquipmentKind(str, Enum):
    PUMP = "pump"
    TANK = "tank"
    HEAT_EXCHANGER = "heat_exchanger"
    MIXER = "mixer"
    SPLITTER = "splitter"
    VALVE = "valve"
    REACTOR = "reactor"
    SEPARATOR = "separator"
    COMPRESSOR = "compressor"


@dataclass(frozen=True)
class PortSpec:
    """Allowed inlet/outlet connection counts for an equipment kind.

    ``max_in``/``max_out`` of ``None`` means unbounded.
    """

    min_in: int
    max_in: Optional[int]
    min_out: int
    max_out: Optional[int]


# Topology rules. These are intentionally conservative, explicit, and documented.
# A heat exchanger is modelled single-sided (process stream in/out, duty as a
# parameter) in V1 — the second (utility) side is future work; see docs.
PORT_RULES: dict[EquipmentKind, PortSpec] = {
    EquipmentKind.PUMP: PortSpec(1, 1, 1, 1),
    EquipmentKind.VALVE: PortSpec(1, 1, 1, 1),
    EquipmentKind.COMPRESSOR: PortSpec(1, 1, 1, 1),
    EquipmentKind.HEAT_EXCHANGER: PortSpec(1, 1, 1, 1),
    EquipmentKind.TANK: PortSpec(1, None, 1, None),
    EquipmentKind.MIXER: PortSpec(2, None, 1, 1),
    EquipmentKind.SPLITTER: PortSpec(1, 1, 2, None),
    EquipmentKind.REACTOR: PortSpec(1, None, 1, None),
    EquipmentKind.SEPARATOR: PortSpec(1, 1, 2, None),
}


class Position(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x: float = 0.0
    y: float = 0.0


class Component(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str = ""
    molar_mass: Optional[UnitValue] = None  # expected: kg/kmol
    cp: Optional[UnitValue] = None  # specific heat, expected: J/(kg*K)

    @model_validator(mode="after")
    def _check_dims(self) -> "Component":
        if self.molar_mass is not None:
            self.molar_mass.require("molar_mass")
        if self.cp is not None:
            self.cp.require("specific_heat")
        return self


class Equipment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str = ""
    kind: EquipmentKind
    position: Position = Field(default_factory=Position)
    params: dict[str, UnitValue] = Field(default_factory=dict)

    def port_spec(self) -> PortSpec:
        return PORT_RULES[self.kind]


class Stream(BaseModel):
    """A material stream: an edge in the process graph.

    ``source``/``target`` reference equipment ids. ``source is None`` marks a plant
    feed; ``target is None`` marks a plant product. ``composition`` maps component
    id to mass fraction (0..1).
    """

    model_config = ConfigDict(extra="forbid")
    id: str
    name: str = ""
    source: Optional[str] = None
    target: Optional[str] = None
    mass_flow: Optional[UnitValue] = None  # expected: kg/s (any mass/time)
    temperature: Optional[UnitValue] = None  # expected: K (or degC/degF)
    pressure: Optional[UnitValue] = None  # expected: Pa
    cp: Optional[UnitValue] = None  # stream specific heat, expected: J/(kg*K)
    composition: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_dims(self) -> "Stream":
        if self.mass_flow is not None:
            self.mass_flow.require("mass_flow")
        if self.temperature is not None:
            self.temperature.require("temperature")
        if self.pressure is not None:
            self.pressure.require("pressure")
        if self.cp is not None:
            self.cp.require("specific_heat")
        return self


class Project(BaseModel):
    """A complete engineering project — the unit of persistence and versioning."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("proj"))
    name: str
    schema_version: int = SCHEMA_VERSION
    description: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    revision: int = 0
    components: list[Component] = Field(default_factory=list)
    equipment: list[Equipment] = Field(default_factory=list)
    streams: list[Stream] = Field(default_factory=list)
    requirements: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)

    # -- lookups -----------------------------------------------------------
    def equipment_by_id(self, eq_id: str) -> Optional[Equipment]:
        return next((e for e in self.equipment if e.id == eq_id), None)

    def stream_by_id(self, s_id: str) -> Optional[Stream]:
        return next((s for s in self.streams if s.id == s_id), None)

    def component_by_id(self, c_id: str) -> Optional[Component]:
        return next((c for c in self.components if c.id == c_id), None)

    def inlets(self, eq_id: str) -> list[Stream]:
        return [s for s in self.streams if s.target == eq_id]

    def outlets(self, eq_id: str) -> list[Stream]:
        return [s for s in self.streams if s.source == eq_id]

    def feeds(self) -> list[Stream]:
        return [s for s in self.streams if s.source is None]

    def products(self) -> list[Stream]:
        return [s for s in self.streams if s.target is None]

    # -- mutation ----------------------------------------------------------
    def touch(self) -> None:
        """Record a revision bump after a change."""
        self.revision += 1
        self.updated_at = utcnow()

    def add_equipment(self, eq: Equipment) -> Equipment:
        if self.equipment_by_id(eq.id) is not None:
            raise ValueError(f"duplicate equipment id {eq.id!r}")
        self.equipment.append(eq)
        self.touch()
        return eq

    def add_stream(self, stream: Stream) -> Stream:
        if self.stream_by_id(stream.id) is not None:
            raise ValueError(f"duplicate stream id {stream.id!r}")
        self.streams.append(stream)
        self.touch()
        return stream


def new_project(name: str, description: str = "") -> Project:
    return Project(name=name, description=description)


__all__ = [
    "SCHEMA_VERSION",
    "UnitValue",
    "EquipmentKind",
    "PortSpec",
    "PORT_RULES",
    "Position",
    "Component",
    "Equipment",
    "Stream",
    "Project",
    "new_project",
    "new_id",
    "utcnow",
    "UnitError",
]

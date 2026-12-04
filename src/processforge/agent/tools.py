"""Engineering tools the agent may call.

Tools are explicitly tagged read-only or write. The orchestrator executes read-only
tools freely but turns writes into *proposals* that a human approves before they
touch the persisted project. Handlers validate their inputs and raise
:class:`ToolError` on bad arguments rather than corrupting the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from ..ai.provider import ToolCall, ToolSpec
from ..calc.balances import mass_balance_around, solve_outlet_state
from ..calc.errors import CalculationError
from ..domain.models import (
    Equipment,
    EquipmentKind,
    Position,
    Project,
    Stream,
    UnitValue,
    new_id,
)
from ..validation.engine import validate_project


class ToolError(Exception):
    pass


@dataclass
class ToolResult:
    ok: bool
    data: dict = field(default_factory=dict)
    error: Optional[str] = None


@dataclass
class ToolDef:
    name: str
    description: str
    parameters: dict
    write: bool
    handler: Callable[[dict], dict]


def _unit(d: Optional[dict]) -> Optional[UnitValue]:
    if d is None:
        return None
    return UnitValue(**d)


# Small local models sometimes emit the JSON string "null" (or "none"/"") instead of
# a real null for a plant feed/product. An equipment id is never legitimately one of
# these, so coercing them to None is safe and makes the agent robust to that quirk.
_NULL_STRINGS = {"null", "none", "nil", ""}


def _norm_ref(value):
    if isinstance(value, str) and value.strip().lower() in _NULL_STRINGS:
        return None
    return value


_UNITVALUE_SCHEMA = {
    "type": "object",
    "properties": {"value": {"type": "number"}, "unit": {"type": "string"}},
    "required": ["value", "unit"],
}


class EngineeringTools:
    def __init__(self, project: Project) -> None:
        self.project = project
        self._defs: dict[str, ToolDef] = {d.name: d for d in self._build_defs()}

    # -- public API --------------------------------------------------------
    def specs(self) -> list[ToolSpec]:
        return [ToolSpec(d.name, d.description, d.parameters) for d in self._defs.values()]

    def defs(self) -> dict[str, ToolDef]:
        return self._defs

    def execute(self, call: ToolCall) -> ToolResult:
        tdef = self._defs.get(call.name)
        if tdef is None:
            return ToolResult(ok=False, error=f"unknown tool {call.name!r}")
        try:
            return ToolResult(ok=True, data=tdef.handler(call.arguments or {}))
        except (ToolError, CalculationError, ValueError, KeyError, TypeError) as exc:
            detail = getattr(exc, "detail", None) or str(exc)
            return ToolResult(ok=False, error=detail)

    # -- handlers ----------------------------------------------------------
    def _get_project(self, args: dict) -> dict:
        p = self.project
        return {
            "id": p.id,
            "name": p.name,
            "revision": p.revision,
            "counts": {
                "equipment": len(p.equipment),
                "streams": len(p.streams),
                "components": len(p.components),
            },
            "equipment": [{"id": e.id, "kind": e.kind.value, "name": e.name} for e in p.equipment],
            "streams": [
                {"id": s.id, "source": s.source, "target": s.target,
                 "has_mass_flow": s.mass_flow is not None}
                for s in p.streams
            ],
        }

    def _list_equipment(self, args: dict) -> dict:
        return {"equipment": [
            {"id": e.id, "kind": e.kind.value, "name": e.name,
             "inlets": [s.id for s in self.project.inlets(e.id)],
             "outlets": [s.id for s in self.project.outlets(e.id)]}
            for e in self.project.equipment
        ]}

    def _add_equipment(self, args: dict) -> dict:
        if "kind" not in args:
            raise ToolError("add_equipment requires 'kind'")
        try:
            kind = EquipmentKind(args["kind"])
        except ValueError:
            raise ToolError(
                f"unknown equipment kind {args['kind']!r}; "
                f"valid: {[k.value for k in EquipmentKind]}"
            )
        pos = Position(**args["position"]) if args.get("position") else Position()
        eq = Equipment(id=args.get("id") or new_id("E"), kind=kind,
                       name=args.get("name", ""), position=pos)
        self.project.add_equipment(eq)
        return {"id": eq.id, "kind": eq.kind.value, "name": eq.name}

    def _add_stream(self, args: dict) -> dict:
        stream = Stream(
            id=args.get("id") or new_id("S"),
            name=args.get("name", ""),
            source=_norm_ref(args.get("source")),
            target=_norm_ref(args.get("target")),
            mass_flow=_unit(args.get("mass_flow")),
            temperature=_unit(args.get("temperature")),
            pressure=_unit(args.get("pressure")),
            cp=_unit(args.get("cp")),
            composition=args.get("composition") or {},
        )
        self.project.add_stream(stream)
        return {"id": stream.id, "source": stream.source, "target": stream.target}

    def _set_stream(self, args: dict) -> dict:
        sid = args.get("id")
        stream = self.project.stream_by_id(sid) if sid else None
        if stream is None:
            raise ToolError(f"no stream with id {sid!r}")
        data = stream.model_dump()
        for field_name in ("name", "source", "target", "composition"):
            if field_name in args:
                value = args[field_name]
                if field_name in ("source", "target"):
                    value = _norm_ref(value)
                data[field_name] = value
        for field_name in ("mass_flow", "temperature", "pressure", "cp"):
            if field_name in args:
                data[field_name] = args[field_name]  # dict {value, unit} or None
        updated = Stream.model_validate(data)  # re-runs dimension validators
        idx = self.project.streams.index(stream)
        self.project.streams[idx] = updated
        self.project.touch()
        return {"id": updated.id, "updated": True}

    def _run_mass_balance(self, args: dict) -> dict:
        eq_id = args.get("equipment_id")
        if not eq_id:
            raise ToolError("run_mass_balance requires 'equipment_id'")
        return mass_balance_around(self.project, eq_id).model_dump()

    def _solve_energy_balance(self, args: dict) -> dict:
        """Deterministically solve and SET the node's single unknown outlet state.

        The arithmetic lives in the calc engine, not the model: it computes the outlet
        mass flow (mass balance) and temperature (sensible-heat energy balance) from the
        fully-specified inlets and writes them onto the outlet stream, so the agent
        never has to do the calculation. The written values re-run the stream dimension
        validators and are classified by the provenance gate as a verified derivation.
        """
        eq_id = args.get("equipment_id")
        if not eq_id:
            raise ToolError("solve_energy_balance requires 'equipment_id'")
        sol = solve_outlet_state(self.project, eq_id)
        outlet = self.project.stream_by_id(sol.outlet_stream)
        if outlet is None:  # pragma: no cover - solver already guaranteed it exists
            raise ToolError(f"outlet stream {sol.outlet_stream!r} vanished")
        data = outlet.model_dump()
        data["mass_flow"] = {"value": sol.outlet_mass_flow_kg_s, "unit": "kg/s"}
        data["temperature"] = {"value": sol.outlet_temperature_k, "unit": "K"}
        if data.get("cp") is None:
            data["cp"] = {"value": sol.outlet_cp_j_per_kg_k, "unit": "J/(kg*K)"}
        updated = Stream.model_validate(data)  # re-runs dimension validators
        idx = self.project.streams.index(outlet)
        self.project.streams[idx] = updated
        self.project.touch()
        return sol.model_dump()

    def _run_validation(self, args: dict) -> dict:
        report = validate_project(self.project)
        return {
            "counts": report.counts(),
            "ok": report.ok(),
            "findings": [f.model_dump() for f in report.findings],
        }

    # -- definitions -------------------------------------------------------
    def _build_defs(self) -> list[ToolDef]:
        kinds = [k.value for k in EquipmentKind]
        return [
            ToolDef("get_project", "Return a summary of the current project graph.",
                    {"type": "object", "properties": {}}, False, self._get_project),
            ToolDef("list_equipment", "List equipment with their inlet/outlet streams.",
                    {"type": "object", "properties": {}}, False, self._list_equipment),
            ToolDef(
                "add_equipment", "Add one equipment item to the flowsheet.",
                {"type": "object",
                 "properties": {
                     "id": {"type": "string"},
                     "kind": {"type": "string", "enum": kinds},
                     "name": {"type": "string"},
                     "position": {"type": "object",
                                  "properties": {"x": {"type": "number"}, "y": {"type": "number"}}},
                 },
                 "required": ["kind"]},
                True, self._add_equipment,
            ),
            ToolDef(
                "add_stream", "Add a material stream (edge). source/target are equipment "
                "ids, or null for a plant feed/product.",
                {"type": "object",
                 "properties": {
                     "id": {"type": "string"},
                     "name": {"type": "string"},
                     "source": {"type": ["string", "null"]},
                     "target": {"type": ["string", "null"]},
                     "mass_flow": _UNITVALUE_SCHEMA,
                     "temperature": _UNITVALUE_SCHEMA,
                     "pressure": _UNITVALUE_SCHEMA,
                     "cp": _UNITVALUE_SCHEMA,
                     "composition": {"type": "object", "additionalProperties": {"type": "number"}},
                 }},
                True, self._add_stream,
            ),
            ToolDef(
                "set_stream", "Update fields of an existing stream by id.",
                {"type": "object",
                 "properties": {
                     "id": {"type": "string"},
                     "name": {"type": "string"},
                     "source": {"type": ["string", "null"]},
                     "target": {"type": ["string", "null"]},
                     "mass_flow": _UNITVALUE_SCHEMA,
                     "temperature": _UNITVALUE_SCHEMA,
                     "pressure": _UNITVALUE_SCHEMA,
                     "cp": _UNITVALUE_SCHEMA,
                     "composition": {"type": "object", "additionalProperties": {"type": "number"}},
                 },
                 "required": ["id"]},
                True, self._set_stream,
            ),
            ToolDef(
                "run_mass_balance", "Run a mass balance around one equipment id.",
                {"type": "object",
                 "properties": {"equipment_id": {"type": "string"}},
                 "required": ["equipment_id"]},
                False, self._run_mass_balance,
            ),
            ToolDef(
                "solve_energy_balance",
                "Deterministically compute a node's unknown outlet mass flow and "
                "temperature from its fully-specified inlets (overall mass balance + "
                "sensible-heat energy balance) and set them on the outlet stream. Use "
                "this instead of calculating the outlet yourself. Requires the node to "
                "have exactly one outlet stream and every inlet to have mass flow, "
                "temperature and cp.",
                {"type": "object",
                 "properties": {"equipment_id": {"type": "string"}},
                 "required": ["equipment_id"]},
                True, self._solve_energy_balance,
            ),
            ToolDef("run_validation", "Run the deterministic validation engine on the project.",
                    {"type": "object", "properties": {}}, False, self._run_validation),
        ]


__all__ = ["EngineeringTools", "ToolDef", "ToolResult", "ToolError"]

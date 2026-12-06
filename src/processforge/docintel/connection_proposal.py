"""Standby-pump connection proposal (deliberately incomplete, review-gated).

Given a recovered :class:`ConnectivityModel`, propose how a new standby pump would
connect to the same services as the duty pump — **without** inventing the design.
It identifies the duty pump's recovered connections, proposes that the standby tie
into the same suction/discharge services, and reports every piece of engineering
information it cannot supply (tie-in location, isolation valves, check valve, line
sizes, hydraulics). The result is always an *incomplete* proposal
(``complete=False``): it requires engineering review and never presents a finished
tie-in design. Suction/discharge roles are assumed from layout and flagged.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from .connectivity import ConnectivityModel


class ProposedConnection(BaseModel):
    role: str                       # "suction" | "discharge" | "unknown" (assumed)
    role_basis: str = ""
    line_tag: str = ""
    line_handle: str = ""
    to_equipment: str = ""          # the other equipment the duty line reaches, if any
    status: str = "proposed_unverified"
    note: str = ""


class ConnectionProposal(BaseModel):
    duty_pump: str
    standby_pump: str
    complete: bool = False          # always False: a tie-in design is never auto-completed
    proposed_connections: list[ProposedConnection] = Field(default_factory=list)
    affected_lines: list[str] = Field(default_factory=list)
    affected_instruments: list[str] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    reason: str = ""


# Engineering information a parallel-pump tie-in needs, which is never invented.
_TIE_IN_MISSING = [
    "tie-in point/location for the standby suction and discharge connections",
    "isolation valve arrangement for the standby pump",
    "check (non-return) valve requirement on the standby discharge",
    "line sizes for the new standby connections",
    "hydraulic / NPSH verification for parallel operation",
]


def propose_standby_connections(
    connectivity: ConnectivityModel, *, duty_tag: str, standby_tag: str
) -> ConnectionProposal:
    """Propose standby connections mirroring the duty pump's recovered services."""
    duty = connectivity.equipment_by_tag(duty_tag)
    if duty is None:
        return ConnectionProposal(
            duty_pump=duty_tag, standby_pump=standby_tag, complete=False,
            reason=f"duty pump {duty_tag!r} was not found in the drawing",
            missing_inputs=[f"a drawing containing {duty_tag} with recoverable connections"])

    duty_conns = [c for c in connectivity.connections_for(duty_tag) if c.verified]
    if not duty_conns:
        return ConnectionProposal(
            duty_pump=duty_tag, standby_pump=standby_tag, complete=False,
            reason=("the duty pump has no verified connections in the drawing; "
                    "insufficient connectivity to propose standby connections"),
            missing_inputs=[f"{duty_tag}'s suction and discharge connections could not be "
                            "recovered from the drawing — provide them or a clearer drawing"])

    by_handle = {ln.handle: ln for ln in connectivity.lines}
    proposed: list[ProposedConnection] = []
    affected_lines: list[str] = []
    assumptions: list[str] = []

    for c in duty_conns:
        line = by_handle.get(c.line_handle)
        if line is None:
            continue
        others = [x for x in connectivity.connections
                  if x.line_handle == line.handle and x.end != c.end]
        other = others[0] if others else None
        to_equipment = ""
        if other is not None and other.status == "free":
            role, basis = "suction", "the line's far end is a free/header tie-in (assumed suction)"
        elif other is not None and other.verified and other.equipment_tag:
            role, basis = "discharge", (f"the line's far end connects to {other.equipment_tag} "
                                        "(assumed discharge)")
            to_equipment = other.equipment_tag
        else:
            role, basis = "unknown", "the line's far end role could not be determined"
        assumptions.append(f"{line.tag or line.handle}: {basis}")
        proposed.append(ProposedConnection(
            role=role, role_basis=basis, line_tag=line.tag, line_handle=line.handle,
            to_equipment=to_equipment, status="proposed_unverified",
            note=(f"propose tying {standby_tag} into the same service as {duty_tag}; "
                  "tie-in point and isolation/check valves require engineering review")))
        affected_lines.append(line.tag or line.handle)

    assumptions.append(f"suction/discharge roles for {standby_tag} are assumed from the duty "
                       "pump's layout and must be confirmed by an engineer")
    return ConnectionProposal(
        duty_pump=duty_tag, standby_pump=standby_tag, complete=False,
        proposed_connections=proposed, affected_lines=affected_lines,
        missing_inputs=list(_TIE_IN_MISSING), assumptions=assumptions,
        reason="connections proposed as an incomplete redline; engineering review required")


__all__ = ["ProposedConnection", "ConnectionProposal", "propose_standby_connections"]

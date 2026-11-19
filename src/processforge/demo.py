"""A small, hand-verifiable demo flowsheet (synthetic data, original).

Two feed streams blend in a mixer to one product. The numbers are chosen so the
overall mass balance, every component balance, and the sensible-heat energy balance
all close exactly — the outlet temperature and cp are derived from the inlets so the
balances are consistent by construction, not by coincidence.
"""

from __future__ import annotations

from .domain.models import (
    Component,
    Equipment,
    EquipmentKind,
    Position,
    Project,
    Stream,
    UnitValue,
)

# Inlet basis (synthetic): a cool water feed and a warm water/ethanol feed.
_M1, _CP1, _T1 = 2.0, 4180.0, 20.0  # kg/s, J/(kg K), degC
_M2, _CP2, _T2 = 1.0, 3000.0, 60.0
_TREF = 25.0


def build_demo_project() -> Project:
    m = _M1 + _M2
    cp_out = (_M1 * _CP1 + _M2 * _CP2) / m  # mass-weighted outlet cp
    h_in = _M1 * _CP1 * (_T1 - _TREF) + _M2 * _CP2 * (_T2 - _TREF)  # W (deltaT: degC==K)
    t_out = _TREF + h_in / (m * cp_out)  # outlet temp that closes the energy balance

    # Outlet composition from component mass balance.
    w_out = (_M1 * 1.0 + _M2 * 0.5) / m
    e_out = (_M2 * 0.5) / m

    project = Project(
        id="proj-demo-blend",
        name="Demo: two-feed blend",
        description="Synthetic blending example with closing mass & energy balances.",
        requirements=["Blend feed F1 and F2 into a single product stream."],
        assumptions=["Adiabatic mixer (no heat loss).", "Constant cp per stream."],
        components=[
            Component(id="W", name="Water", cp=UnitValue(value=4180, unit="J/(kg*K)")),
            Component(id="E", name="Ethanol", cp=UnitValue(value=2440, unit="J/(kg*K)")),
        ],
    )
    project.add_equipment(
        Equipment(id="M1", kind=EquipmentKind.MIXER, name="Blend mixer",
                  position=Position(x=240, y=160))
    )
    project.add_stream(Stream(
        id="F1", name="Cool water feed", source=None, target="M1",
        mass_flow=UnitValue(value=_M1, unit="kg/s"),
        temperature=UnitValue(value=_T1, unit="degC"),
        cp=UnitValue(value=_CP1, unit="J/(kg*K)"), composition={"W": 1.0},
    ))
    project.add_stream(Stream(
        id="F2", name="Warm blend feed", source=None, target="M1",
        mass_flow=UnitValue(value=_M2, unit="kg/s"),
        temperature=UnitValue(value=_T2, unit="degC"),
        cp=UnitValue(value=_CP2, unit="J/(kg*K)"), composition={"W": 0.5, "E": 0.5},
    ))
    project.add_stream(Stream(
        id="P1", name="Product", source="M1", target=None,
        mass_flow=UnitValue(value=m, unit="kg/s"),
        temperature=UnitValue(value=t_out, unit="degC"),
        cp=UnitValue(value=cp_out, unit="J/(kg*K)"),
        composition={"W": w_out, "E": e_out},
    ))
    return project


__all__ = ["build_demo_project"]

import pytest

from processforge.calc import (
    MissingDataError,
    energy_balance_around,
    mass_balance_around,
    normalize_composition,
)
from processforge.calc.balances import solve_outlet_state
from processforge.calc.errors import UnsupportedConfigurationError
from processforge.calc.streams import PhysicalRangeError
from processforge.domain.models import (
    Equipment,
    EquipmentKind,
    Stream,
    UnitValue,
    new_project,
)


def _mixer(flows, comps=None, temps=None, cps=None):
    """flows: list of inlet kg/s, last entry is outlet kg/s."""
    p = new_project("mb")
    p.add_equipment(Equipment(id="M1", kind=EquipmentKind.MIXER))
    comps = comps or [None] * len(flows)
    temps = temps or [None] * len(flows)
    cps = cps or [None] * len(flows)
    for i, m in enumerate(flows[:-1]):
        p.add_stream(Stream(id=f"F{i}", source=None, target="M1",
                            mass_flow=UnitValue(value=m, unit="kg/s"),
                            temperature=UnitValue(value=temps[i], unit="degC") if temps[i] is not None else None,
                            cp=UnitValue(value=cps[i], unit="J/(kg*K)") if cps[i] is not None else None,
                            composition=comps[i] or {}))
    p.add_stream(Stream(id="P", source="M1", target=None,
                        mass_flow=UnitValue(value=flows[-1], unit="kg/s"),
                        temperature=UnitValue(value=temps[-1], unit="degC") if temps[-1] is not None else None,
                        cp=UnitValue(value=cps[-1], unit="J/(kg*K)") if cps[-1] is not None else None,
                        composition=comps[-1] or {}))
    return p


def test_mass_balance_closes():
    mb = mass_balance_around(_mixer([1.0, 2.0, 3.0]), "M1")
    assert mb.total_in == pytest.approx(3.0)
    assert mb.total_out == pytest.approx(3.0)
    assert mb.balanced


def test_mass_balance_detects_imbalance():
    mb = mass_balance_around(_mixer([1.0, 2.0, 2.5]), "M1")
    assert not mb.balanced
    assert mb.residual == pytest.approx(0.5)


def test_component_balance_detects_error():
    # W: in = 1.0, out = 2.0 -> imbalance; E: in 1.0 out 0 -> imbalance
    p = _mixer([1.0, 1.0, 2.0], comps=[{"W": 1.0}, {"E": 1.0}, {"W": 1.0}])
    mb = mass_balance_around(p, "M1")
    assert mb.balanced  # overall mass closes (2 == 2)
    offending = {c.component for c in mb.components if c.relative_residual > 1e-6}
    assert offending == {"W", "E"}


def test_energy_balance_adiabatic_mix():
    # 1 kg/s @20C + 2 kg/s @80C, cp 4180 -> 3 kg/s @60C closes exactly
    p = _mixer([1.0, 2.0, 3.0], temps=[20, 80, 60], cps=[4180, 4180, 4180])
    eb = energy_balance_around(p, "M1")
    assert eb.enthalpy_in == pytest.approx(eb.enthalpy_out)
    assert eb.balanced


def test_energy_balance_with_duty():
    p = new_project("hx")
    hx = Equipment(id="HX", kind=EquipmentKind.HEAT_EXCHANGER,
                   params={"duty": UnitValue(value=41800, unit="W")})
    p.add_equipment(hx)
    p.add_stream(Stream(id="in", source=None, target="HX", mass_flow=UnitValue(value=1, unit="kg/s"),
                        temperature=UnitValue(value=20, unit="degC"), cp=UnitValue(value=4180, unit="J/(kg*K)")))
    p.add_stream(Stream(id="out", source="HX", target=None, mass_flow=UnitValue(value=1, unit="kg/s"),
                        temperature=UnitValue(value=30, unit="degC"), cp=UnitValue(value=4180, unit="J/(kg*K)")))
    eb = energy_balance_around(p, "HX")
    assert eb.duty == pytest.approx(41800)
    assert eb.residual == pytest.approx(0.0, abs=1e-6)
    assert eb.balanced


def test_energy_balance_missing_cp_raises():
    p = _mixer([1.0, 1.0, 2.0], temps=[20, 40, 30])  # no cp anywhere
    with pytest.raises(MissingDataError):
        energy_balance_around(p, "M1")


def test_normalize_composition():
    norm, total = normalize_composition({"A": 1, "B": 3})
    assert total == pytest.approx(4)
    assert norm["A"] == pytest.approx(0.25)
    with pytest.raises(PhysicalRangeError):
        normalize_composition({"A": -1, "B": 1})
    with pytest.raises(Exception):
        normalize_composition({})


def test_balance_missing_flow_raises():
    p = new_project("x")
    p.add_equipment(Equipment(id="M1", kind=EquipmentKind.MIXER))
    p.add_stream(Stream(id="F1", source=None, target="M1"))  # no mass flow
    p.add_stream(Stream(id="P1", source="M1", target=None, mass_flow=UnitValue(value=1, unit="kg/s")))
    with pytest.raises(MissingDataError):
        mass_balance_around(p, "M1")


# --- deterministic outlet solver -------------------------------------------

def _unknown_outlet_mixer(inlets, outlet_cp=None):
    """inlets: list of (mass_kg_s, T_degC, cp_kJ_kgK); outlet P1 is left unknown."""
    p = new_project("solve")
    p.add_equipment(Equipment(id="M1", kind=EquipmentKind.MIXER))
    for i, (m, t, cp) in enumerate(inlets):
        p.add_stream(Stream(id=f"F{i}", source=None, target="M1",
                            mass_flow=UnitValue(value=m, unit="kg/s"),
                            temperature=UnitValue(value=t, unit="degC"),
                            cp=UnitValue(value=cp, unit="kJ/(kg*K)")))
    p.add_stream(Stream(id="P1", source="M1", target=None,
                        cp=UnitValue(value=outlet_cp, unit="kJ/(kg*K)") if outlet_cp else None))
    return p


def test_solver_two_inlet_mixer_exact():
    sol = solve_outlet_state(_unknown_outlet_mixer([(2.0, 20, 4.18), (1.0, 80, 4.18)]), "M1")
    assert sol.outlet_mass_flow_kg_s == pytest.approx(3.0)
    assert sol.outlet_temperature_degc == pytest.approx(40.0)
    assert sol.outlet_cp_assumed is True          # inferred from inlets (uniform)
    assert sol.duty_w == pytest.approx(0.0)
    assert sol.equations and sol.inputs


def test_solver_matches_test2_ground_truth():
    sol = solve_outlet_state(_unknown_outlet_mixer([(2.4, 25, 3.85), (0.85, 92, 3.85)]), "M1")
    assert sol.outlet_mass_flow_kg_s == pytest.approx(3.25)
    assert sol.outlet_temperature_degc == pytest.approx(42.5231, abs=1e-3)


def test_solver_three_inlet_ground_truth():
    sol = solve_outlet_state(
        _unknown_outlet_mixer([(1.7, 18, 3.90), (0.9, 85, 3.90), (2.2, 45, 3.90)]), "M1")
    assert sol.outlet_mass_flow_kg_s == pytest.approx(4.8)
    assert sol.outlet_temperature_degc == pytest.approx(42.9375, abs=1e-3)


def test_solver_result_closes_the_independent_balances():
    # Writing the solved outlet back must make the independent mass AND energy balances
    # close to machine precision — the solver and the verifier agree.
    p = _unknown_outlet_mixer([(2.0, 20, 4.18), (1.0, 80, 4.18)])
    sol = solve_outlet_state(p, "M1")
    out = p.stream_by_id("P1")
    out.mass_flow = UnitValue(value=sol.outlet_mass_flow_kg_s, unit="kg/s")
    out.temperature = UnitValue(value=sol.outlet_temperature_k, unit="K")
    out.cp = UnitValue(value=sol.outlet_cp_j_per_kg_k, unit="J/(kg*K)")
    assert mass_balance_around(p, "M1").balanced
    eb = energy_balance_around(p, "M1", rel_tol=1e-9)
    assert eb.balanced
    assert eb.residual == pytest.approx(0.0, abs=1e-6)


def test_solver_with_duty_heater():
    p = new_project("hx")
    p.add_equipment(Equipment(id="HX", kind=EquipmentKind.HEAT_EXCHANGER,
                              params={"duty": UnitValue(value=41800, unit="W")}))
    p.add_stream(Stream(id="in", source=None, target="HX", mass_flow=UnitValue(value=1, unit="kg/s"),
                        temperature=UnitValue(value=20, unit="degC"), cp=UnitValue(value=4180, unit="J/(kg*K)")))
    p.add_stream(Stream(id="out", source="HX", target=None))  # unknown
    sol = solve_outlet_state(p, "HX")
    assert sol.outlet_mass_flow_kg_s == pytest.approx(1.0)
    assert sol.duty_w == pytest.approx(41800)
    assert sol.outlet_temperature_degc == pytest.approx(30.0)  # 41800/(1*4180)=10 K rise


def test_solver_uses_explicit_outlet_cp_when_present():
    sol = solve_outlet_state(
        _unknown_outlet_mixer([(2.0, 20, 4.18), (1.0, 80, 4.18)], outlet_cp=4.18), "M1")
    assert sol.outlet_cp_assumed is False
    assert sol.outlet_temperature_degc == pytest.approx(40.0)


def test_solver_missing_inlet_temperature_raises():
    p = new_project("s")
    p.add_equipment(Equipment(id="M1", kind=EquipmentKind.MIXER))
    p.add_stream(Stream(id="F0", source=None, target="M1", mass_flow=UnitValue(value=1, unit="kg/s"),
                        cp=UnitValue(value=4180, unit="J/(kg*K)")))  # no temperature
    p.add_stream(Stream(id="F1", source=None, target="M1", mass_flow=UnitValue(value=1, unit="kg/s"),
                        temperature=UnitValue(value=50, unit="degC"), cp=UnitValue(value=4180, unit="J/(kg*K)")))
    p.add_stream(Stream(id="P1", source="M1", target=None))
    with pytest.raises(MissingDataError):
        solve_outlet_state(p, "M1")


def test_solver_requires_exactly_one_outlet():
    p = new_project("s")
    p.add_equipment(Equipment(id="S1", kind=EquipmentKind.SPLITTER))
    p.add_stream(Stream(id="in", source=None, target="S1", mass_flow=UnitValue(value=2, unit="kg/s"),
                        temperature=UnitValue(value=20, unit="degC"), cp=UnitValue(value=4180, unit="J/(kg*K)")))
    p.add_stream(Stream(id="o1", source="S1", target=None))
    p.add_stream(Stream(id="o2", source="S1", target=None))
    with pytest.raises(MissingDataError):
        solve_outlet_state(p, "S1")


def _one_in_one_out(kind, params=None):
    p = new_project("u")
    p.add_equipment(Equipment(id="E1", kind=EquipmentKind(kind), params=params or {}))
    p.add_stream(Stream(id="in", source=None, target="E1", mass_flow=UnitValue(value=2, unit="kg/s"),
                        temperature=UnitValue(value=20, unit="degC"), cp=UnitValue(value=4180, unit="J/(kg*K)")))
    p.add_stream(Stream(id="out", source="E1", target=None))  # unknown outlet
    return p


@pytest.mark.parametrize("kind", ["reactor", "pump", "compressor", "valve"])
def test_solver_refuses_unsupported_kinds(kind):
    # A single outlet with fully-specified inlets is NOT sufficient: the sensible-heat
    # solver must refuse work/pressure/reaction devices rather than return an adiabatic
    # pass-through. This guards the model-invoked tool, not just the automatic pass.
    with pytest.raises(UnsupportedConfigurationError):
        solve_outlet_state(_one_in_one_out(kind), "E1")


def test_solver_refuses_heat_exchanger_without_duty():
    # A heat exchanger's outlet temperature is undetermined without a specified duty;
    # the solver must refuse rather than assume an adiabatic (no-transfer) exchanger.
    with pytest.raises(UnsupportedConfigurationError):
        solve_outlet_state(_one_in_one_out("heat_exchanger"), "E1")


def test_solver_allows_heat_exchanger_with_duty():
    # With a duty the balance is determinate, so the heat exchanger may be solved.
    p = _one_in_one_out("heat_exchanger", params={"duty": UnitValue(value=8360, unit="W")})
    sol = solve_outlet_state(p, "E1")
    assert sol.outlet_temperature_degc == pytest.approx(21.0)  # 8360/(2*4180)=1 K rise

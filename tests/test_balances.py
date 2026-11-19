import pytest

from processforge.calc import (
    MissingDataError,
    energy_balance_around,
    mass_balance_around,
    normalize_composition,
)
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

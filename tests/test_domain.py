import pytest
from pydantic import ValidationError

from processforge.domain.models import (
    Equipment,
    EquipmentKind,
    Stream,
    UnitValue,
    new_project,
)


def test_stream_rejects_wrong_dimension():
    # mass_flow given a temperature unit must fail at construction. Pydantic wraps
    # the underlying UnitError in a ValidationError, but the message is preserved.
    with pytest.raises(ValidationError, match="not a valid mass_flow"):
        Stream(id="S1", mass_flow=UnitValue(value=1.0, unit="K"))


def test_duplicate_equipment_id_rejected():
    p = new_project("p")
    p.add_equipment(Equipment(id="E1", kind=EquipmentKind.PUMP))
    with pytest.raises(ValueError):
        p.add_equipment(Equipment(id="E1", kind=EquipmentKind.TANK))


def test_graph_helpers():
    p = new_project("p")
    p.add_equipment(Equipment(id="M1", kind=EquipmentKind.MIXER))
    p.add_stream(Stream(id="F1", source=None, target="M1"))
    p.add_stream(Stream(id="F2", source=None, target="M1"))
    p.add_stream(Stream(id="P1", source="M1", target=None))
    assert {s.id for s in p.inlets("M1")} == {"F1", "F2"}
    assert [s.id for s in p.outlets("M1")] == ["P1"]
    assert {s.id for s in p.feeds()} == {"F1", "F2"}
    assert [s.id for s in p.products()] == ["P1"]


def test_touch_bumps_revision():
    p = new_project("p")
    r0 = p.revision
    p.add_equipment(Equipment(id="E1", kind=EquipmentKind.PUMP))
    assert p.revision == r0 + 1

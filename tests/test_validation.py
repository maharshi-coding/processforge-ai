from processforge.demo import build_demo_project
from processforge.domain.models import (
    Equipment,
    EquipmentKind,
    Project,
    Stream,
    UnitValue,
)
from processforge.validation import Severity, validate_project


def test_demo_project_is_clean():
    report = validate_project(build_demo_project())
    assert report.ok()
    assert report.counts()["error"] == 0


def test_detects_structural_errors():
    p = Project(
        name="broken",
        equipment=[
            Equipment(id="M1", kind=EquipmentKind.MIXER),
            Equipment(id="M1", kind=EquipmentKind.TANK),  # duplicate id
        ],
        streams=[
            Stream(id="S1", source="M1", target="GHOST"),  # dangling target
        ],
    )
    rules = {f.rule for f in validate_project(p).findings}
    assert "duplicate_ids" in rules
    assert "dangling_connection" in rules
    assert "port_cardinality" in rules  # mixer needs >= 2 inlets


def test_detects_mass_imbalance():
    p = Project(name="imb")
    p.add_equipment(Equipment(id="M1", kind=EquipmentKind.MIXER))
    p.add_stream(Stream(id="F1", source=None, target="M1", mass_flow=UnitValue(value=1, unit="kg/s")))
    p.add_stream(Stream(id="F2", source=None, target="M1", mass_flow=UnitValue(value=1, unit="kg/s")))
    p.add_stream(Stream(id="P1", source="M1", target=None, mass_flow=UnitValue(value=3, unit="kg/s")))
    report = validate_project(p)
    assert any(f.rule == "mass_balance_unbalanced" and f.severity == Severity.ERROR for f in report.findings)
    assert not report.ok()


def test_missing_mass_flow_is_warning_not_error():
    p = Project(name="warn")
    p.add_equipment(Equipment(id="T1", kind=EquipmentKind.TANK))
    p.add_stream(Stream(id="F1", source=None, target="T1"))
    p.add_stream(Stream(id="P1", source="T1", target=None))
    report = validate_project(p)
    assert report.ok()  # no errors
    assert any(f.rule == "missing_mass_flow" for f in report.findings)

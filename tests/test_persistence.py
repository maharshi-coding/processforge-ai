from processforge.demo import build_demo_project
from processforge.domain.models import Component, Equipment, EquipmentKind, new_project
from processforge.validation import validate_project


def test_save_load_roundtrip(store):
    proj = build_demo_project()
    store.save(proj)
    loaded = store.load(proj.id)
    assert loaded.model_dump() == proj.model_dump()


def test_save_load_roundtrip_non_ascii(store):
    # Regression: on Windows the platform default encoding is cp1252, so the previous
    # unqualified write_text/read_text raised UnicodeEncodeError (or round-tripped
    # lossily) on common engineering text. Project files must be UTF-8 and lossless.
    proj = new_project("ΔT blend µ-unit",            # Greek delta + micro sign
                       description="outlet 42.9 °C — adiabatic")  # degree + em dash
    proj.components.append(Component(id="H₂O", name="wåter"))     # subscript + accent
    proj.assumptions.append("cp ≈ 4.18 kJ/(kg·K)")               # approx + middle dot
    store.save(proj)
    loaded = store.load(proj.id)
    assert loaded.model_dump() == proj.model_dump()
    raw = store.path_for(proj.id).read_bytes()
    assert "ΔT blend µ-unit" in raw.decode("utf-8")  # on-disk file is UTF-8


def test_revision_history(store):
    proj = build_demo_project()
    store.save(proj)
    proj.add_equipment(Equipment(id="P2", kind=EquipmentKind.PUMP))
    store.save(proj)
    hist = store.history(proj.id)
    assert len(hist) >= 2
    assert max(hist) == proj.revision


def test_list_projects(store):
    proj = build_demo_project()
    store.save(proj)
    rows = store.list_projects()
    assert any(r["id"] == proj.id for r in rows)


def test_validation_staleness(store):
    proj = build_demo_project()
    store.save(proj)
    report = validate_project(proj)
    store.record_validation(report)
    assert store.validation_status(proj)["stale"] is False

    proj.add_equipment(Equipment(id="P2", kind=EquipmentKind.PUMP))
    store.save(proj)
    status = store.validation_status(proj)
    assert status["stale"] is True
    assert status["current_revision"] > status["last_revision"]

from processforge.demo import build_demo_project
from processforge.domain.models import Equipment, EquipmentKind
from processforge.validation import validate_project


def test_save_load_roundtrip(store):
    proj = build_demo_project()
    store.save(proj)
    loaded = store.load(proj.id)
    assert loaded.model_dump() == proj.model_dump()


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

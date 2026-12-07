"""Guided engineering input: schema, unit validation, provenance, and fold-in."""

from __future__ import annotations

import pytest

from processforge.docintel.editing.changeset import apply_change_set, plan_add_standby_pump
from processforge.docintel.guided_input import (
    FIELD_CATALOG,
    Requirement,
    UnitError,
    ValueStatus,
    convert_quantity,
    requirements_for_change_set,
    validate_inputs,
)
from processforge.docintel.importers import import_document
from processforge.docintel.link import build_linked_model
from processforge.docintel.samples import build_sample_pid, build_sample_registers


def _tag(result, tag):
    return next((e for e in result.entities if e.tag.casefold() == tag.casefold()), None)


def _linked(workspace):
    build_sample_pid(workspace.root / "unit.dxf")
    build_sample_registers(workspace.root / "regs.xlsx")
    model, _ = build_linked_model("demo", [
        import_document(workspace, "unit.dxf"),
        import_document(workspace, "regs.xlsx"),
    ])
    return model


# ------------------------------------------------------------------- unit conversion
def test_convert_power_and_voltage():
    assert convert_quantity(15.0, "kW", "power") == (15.0, "kW")
    assert convert_quantity(15000.0, "W", "power")[0] == pytest.approx(15.0)
    assert convert_quantity(20.0, "hp", "power")[0] == pytest.approx(14.914, abs=1e-3)
    assert convert_quantity(11.0, "kV", "voltage") == (11000.0, "V")


def test_convert_rejects_unknown_unit_and_dimension():
    with pytest.raises(UnitError):
        convert_quantity(1.0, "psi", "power")
    with pytest.raises(UnitError):
        convert_quantity(1.0, "kW", "flow")


# --------------------------------------------------------------------- field validation
def test_number_unit_normalised_and_range_enforced():
    req = requirements_for_change_set(_standby_cs_marker())
    res = validate_inputs(req, {"motor_power": "15"}, units={"motor_power": "kW"})
    assert res.ok
    fv = res.by_name()["motor_power"]
    assert fv.value == 15.0 and fv.unit == "kW"
    assert fv.status is ValueStatus.USER_PROVIDED

    bad = validate_inputs(req, {"motor_power": "-5"}, units={"motor_power": "kW"})
    assert not bad.ok and "motor_power" in bad.invalid


def test_tag_pattern_and_unknown_field():
    req = requirements_for_change_set(_standby_cs_marker())
    res = validate_inputs(req, {"motor_tag": "M-101B", "bogus": "x"})
    assert res.by_name()["motor_tag"].value == "M-101B"
    assert "bogus" in res.unknown_fields and not res.ok


def test_approved_assumption_provenance_and_blank_skipped():
    req = requirements_for_change_set(_standby_cs_marker())
    res = validate_inputs(
        req,
        {"motor_voltage": "0.4", "pipe_size": "", "isolation_valve": "2 x gate valve"},
        units={"motor_voltage": "kV"},
        approved_assumptions=["isolation_valve"],
    )
    by = res.by_name()
    assert by["motor_voltage"].value == pytest.approx(400.0)   # 0.4 kV -> 400 V
    assert by["isolation_valve"].status is ValueStatus.APPROVED_ASSUMPTION
    assert "pipe_size" not in by  # blank treated as not supplied, not invalid
    assert res.ok


def test_npsh_field_is_marked_unsupported():
    assert FIELD_CATALOG["npsh_margin"].unsupported is True


def test_missing_required_is_reported_not_invented():
    """A required field left blank is reported missing (keeps the proposal
    incomplete) but is never an invalid submission and is never auto-filled."""
    from processforge.docintel.guided_input import (
        FieldSpec, FieldType, Requirement, RequirementSet,
    )
    req = RequirementSet(operation="demo", fields=[
        FieldSpec(name="motor_tag", label="Motor tag", field_type=FieldType.TAG,
                  requirement=Requirement.REQUIRED, pattern=r"[A-Za-z]{1,6}-?\d{1,5}[A-Za-z]?"),
        FieldSpec(name="motor_speed", label="Speed", field_type=FieldType.NUMBER,
                  requirement=Requirement.OPTIONAL, dimension=""),
    ])
    res = validate_inputs(req, {"motor_speed": "2950"})
    assert res.ok                       # nothing invalid was submitted
    assert res.missing_required == ["motor_tag"]   # the gap is reported, not filled
    assert "motor_tag" not in res.by_name()


def _standby_cs_marker():
    """A minimal object exposing the attributes requirements_for_change_set reads."""
    from processforge.docintel.editing.changeset import ChangeOperation, ChangeSet
    return ChangeSet(
        title="Add standby pump P-101B",
        operations=[ChangeOperation(kind="dxf_duplicate_block", source_relpath="u.dxf",
                                    output_relpath="o.dxf")],
        affected_entities=["P-101A", "P-101B"],
        missing_inputs=["motor record for P-101B", "electrical cable information"],
    )


def test_requirements_offer_motor_and_line_fields():
    req = requirements_for_change_set(_standby_cs_marker())
    names = {f.name for f in req.fields}
    assert {"motor_tag", "motor_power", "cable_ref", "suction_line_ref",
            "pipe_size", "check_valve"} <= names
    assert req.subject == "P-101B"


# --------------------------------------------------------------------- planner fold-in
def test_fold_in_adds_motor_row_and_drops_motor_gap(workspace):
    model = _linked(workspace)
    req = requirements_for_change_set(plan_add_standby_pump(
        workspace, model, source_pump_tag="P-101A", new_tag="P-101B",
        drawing_relpath="unit.dxf"))
    guided = validate_inputs(
        req, {"motor_tag": "M-101B", "motor_power": "15", "motor_speed": "2950"},
        units={"motor_power": "kW"})

    cs = plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf", provided=guided)

    kinds = [op.kind for op in cs.operations]
    assert "xlsx_append_rows" in kinds           # equipment + motor combined into one file op
    assert "M-101B" in cs.affected_entities
    joined = " ".join(cs.missing_inputs).lower()
    assert "motor record" not in joined          # the motor gap is now satisfied
    assert cs.provided_inputs and any(p["name"] == "motor_tag" for p in cs.provided_inputs)

    res = apply_change_set(workspace, cs)
    assert res.applied_ok

    edited = import_document(workspace, "proposed/regs_rev.xlsx")
    assert _tag(edited, "M-101B") is not None     # the motor row really landed
    assert _tag(edited, "P-101B") is not None     # equipment row still there
    # Original register untouched.
    assert _tag(import_document(workspace, "regs.xlsx"), "M-101B") is None


def _motor_row_from(cs):
    """The motor row dict written by the standby plan's register op, if any."""
    for op in cs.operations:
        if op.kind == "xlsx_append_rows":
            for r in op.params["rows"]:
                if r["sheet"] == "Motors":
                    return r["values"]
        if op.kind == "xlsx_append_row" and op.params.get("sheet") == "Motors":
            return op.params["values"]
    return None


def test_unsupplied_motor_specs_are_not_inherited(workspace):
    """INTEGRITY: supplying only the motor tag + power must NOT silently copy the
    duty motor's RPM/voltage into the standby motor row as if they were facts."""
    model = _linked(workspace)
    req = requirements_for_change_set(plan_add_standby_pump(
        workspace, model, source_pump_tag="P-101A", new_tag="P-101B",
        drawing_relpath="unit.dxf"))
    guided = validate_inputs(req, {"motor_tag": "M-101B", "motor_power": "15"},
                             units={"motor_power": "kW"})
    cs = plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf", provided=guided)

    row = _motor_row_from(cs)
    assert row is not None
    # Tag (user) and driven-equipment (derived) are written; supplied power too.
    assert any("P-101B" == str(v) for v in row.values())      # driven equipment
    assert any(str(v) in ("15", "15.0") for v in row.values())  # supplied rating
    # The duty motor's RPM (2950) must NOT appear — it was not supplied.
    assert "2950" not in {str(v).strip() for v in row.values()}

    # Field-level provenance records RPM as unknown, not a verified value.
    gen = [g for g in cs.generated_records if g.get("record") == "motor"]
    assert gen, "a motor record's field provenance should be present"
    fields = {f["header"].strip().casefold(): f for f in gen[0]["fields"]}
    assert fields["rpm"]["status"] == "unknown" and not fields["rpm"]["value"]
    # The driven-equipment is a deterministic derivation, the tag is user-provided.
    assert fields["driven equipment"]["status"] == "derived"
    assert fields["motor no"]["status"] == "user_provided"


def test_inherited_spec_is_an_approved_assumption_with_source(workspace):
    """An engineer may explicitly approve inheriting a duty-motor spec; it is then an
    approved assumption carrying its source, never a silently verified value."""
    model = _linked(workspace)
    req = requirements_for_change_set(plan_add_standby_pump(
        workspace, model, source_pump_tag="P-101A", new_tag="P-101B",
        drawing_relpath="unit.dxf"))
    guided = validate_inputs(req, {"motor_tag": "M-101B"})
    cs = plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf",
                               provided=guided, inherit=["motor_speed"])
    row = _motor_row_from(cs)
    assert "2950" in {str(v).strip() for v in row.values()}   # the duty RPM, now inherited
    gen = next(g for g in cs.generated_records if g["record"] == "motor")
    rpm = next(f for f in gen["fields"] if f["header"].strip().casefold() == "rpm")
    assert rpm["status"] == "approved_assumption"
    assert "duty motor M-101A" in rpm["source"]


def test_no_input_path_is_unchanged(workspace):
    """Without guided input the plan stays exactly the two-op form (no invention)."""
    model = _linked(workspace)
    cs = plan_add_standby_pump(workspace, model, source_pump_tag="P-101A",
                               new_tag="P-101B", drawing_relpath="unit.dxf")
    assert [op.kind for op in cs.operations] == ["dxf_duplicate_block", "xlsx_append_row"]
    assert not cs.provided_inputs
    assert any("motor" in m.lower() for m in cs.missing_inputs)

import math

import pytest
from pydantic import ValidationError

from processforge.domain.models import UnitValue
from processforge.domain.units import UnitError, assert_dimension, convert, same_dimension


def test_temperature_conversion():
    assert convert(25, "degC", "K") == pytest.approx(298.15)
    assert convert(32, "degF", "degC") == pytest.approx(0.0, abs=1e-9)


def test_mass_flow_conversion():
    assert convert(1, "t/hour", "kg/s") == pytest.approx(1000 / 3600)
    assert convert(3600, "kg/hour", "kg/s") == pytest.approx(1.0)


def test_unknown_unit_raises():
    with pytest.raises(UnitError):
        convert(1, "frobnicate", "kg/s")


def test_incompatible_conversion_raises():
    with pytest.raises(UnitError):
        convert(1, "kg", "second")


def test_same_dimension():
    assert same_dimension("kg/s", "t/hour")
    assert not same_dimension("kg/s", "K")


def test_assert_dimension():
    assert_dimension("kg/s", "mass_flow")  # no raise
    with pytest.raises(UnitError):
        assert_dimension("K", "mass_flow")


def test_unitvalue_validates_unit():
    uv = UnitValue(value=2.0, unit="kg/s")
    assert uv.to("t/hour") == pytest.approx(7.2)
    # invalid unit on a model field surfaces as a pydantic ValidationError
    with pytest.raises(ValidationError):
        UnitValue(value=1.0, unit="not-a-unit")


def test_unitvalue_require_dimension():
    with pytest.raises(UnitError):
        UnitValue(value=1.0, unit="kg").require("mass_flow")
    assert math.isfinite(UnitValue(value=1.0, unit="kg/s").require("mass_flow").value)

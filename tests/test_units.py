"""单位检测与换算测试：核心红线——缺失/非公制一律未知，不猜毫米。"""

import pytest

from cad_calc.core.errors import CadCalcError
from cad_calc.core.models import LengthUnit
from cad_calc.core.units import (
    detect_unit,
    parse_explicit_unit,
    resolve_unit,
    to_meters,
    to_sq_meters,
)


def test_detect_mm():
    assert detect_unit(4) == (LengthUnit.MM, "header_insunits", [])


def test_detect_cm():
    assert detect_unit(5) == (LengthUnit.CM, "header_insunits", [])


def test_detect_m():
    assert detect_unit(6) == (LengthUnit.M, "header_insunits", [])


def test_detect_missing():
    unit, source, warns = detect_unit(None)
    assert unit is None
    assert source == "unknown"
    assert any("$INSUNITS" in w for w in warns)


def test_detect_imperial_feet():
    unit, source, warns = detect_unit(2)
    assert unit is None and source == "unknown"
    assert any("英尺" in w for w in warns)


def test_detect_unitless_zero():
    unit, _, warns = detect_unit(0)
    assert unit is None
    assert any("无单位" in w for w in warns)


def test_explicit_overrides_detection():
    unit, source, warns = resolve_unit("cm", (LengthUnit.MM, "header_insunits", []))
    assert unit is LengthUnit.CM
    assert source == "explicit_param"
    assert any("不一致" in w for w in warns)  # 显式 cm 与检测 mm 冲突必须留痕


def test_explicit_matches_detection_no_noise():
    unit, source, warns = resolve_unit("mm", (LengthUnit.MM, "header_insunits", []))
    assert (unit, source, warns) == (LengthUnit.MM, "explicit_param", [])


def test_invalid_explicit_unit_rejected():
    with pytest.raises(CadCalcError) as ei:
        parse_explicit_unit("km")
    assert ei.value.code == "INVALID_ARGUMENT"


def test_to_meters():
    assert to_meters(1000, LengthUnit.MM) == pytest.approx(1.0)
    assert to_meters(100, LengthUnit.CM) == pytest.approx(1.0)
    assert to_meters(1, LengthUnit.M) == pytest.approx(1.0)


def test_to_sq_meters():
    assert to_sq_meters(1_000_000, LengthUnit.MM) == pytest.approx(1.0)
    assert to_sq_meters(10_000, LengthUnit.CM) == pytest.approx(1.0)
    assert to_sq_meters(1, LengthUnit.M) == pytest.approx(1.0)

"""规则配置校验测试：未知字段 / 未知检查器 / 参数类型错 / 必填缺失 / target 显式性。"""

import pytest

from cad_calc.core.errors import CadCalcError, ErrorCode
from cad_calc.rules.loader import load_ruleset, validate_and_build


def _base_rule(**kw):
    rule = {
        "rule_id": "GEO-001", "name": "t", "target": {"layers": ["A"]},
        "checks": ["polyline_closed"], "params": {}, "severity": "error",
        "enabled": True,
    }
    rule.update(kw)
    return rule


def _ruleset(rules):
    return {"rule_set_version": "test-1", "rules": rules}


def test_builtin_ruleset_loads():
    ruleset, params, ch, path = load_ruleset()
    assert ruleset.rule_set_version == "builtin-1.0.0"
    assert len(ruleset.rules) >= 2
    assert len(ch) == 64 and path.endswith("builtin.yaml")


def test_unknown_field_rejected():
    with pytest.raises(CadCalcError) as ei:
        validate_and_build(_ruleset([_base_rule(unknown_field=1)]), "x")
    assert ei.value.code == ErrorCode.RULESET_INVALID


def test_unknown_checker_rejected():
    with pytest.raises(CadCalcError) as ei:
        validate_and_build(_ruleset([_base_rule(checks=["magic_wand"])]), "x")
    assert "magic_wand" in ei.value.message


def test_bad_param_type_rejected():
    with pytest.raises(CadCalcError) as ei:
        validate_and_build(_ruleset([{
            "rule_id": "GEO-002", "name": "t", "target": {"layers": ["A"]},
            "checks": ["polygon_validity"], "params": {"tolerance": "fast"},
            "severity": "error", "enabled": True,
        }]), "x")
    assert ei.value.code == ErrorCode.RULESET_INVALID


def test_duplicate_rule_id_rejected():
    with pytest.raises(CadCalcError) as ei:
        validate_and_build(_ruleset([_base_rule(), _base_rule()]), "x")
    assert "重复" in ei.value.message


def test_empty_checks_rejected():
    with pytest.raises(CadCalcError):
        validate_and_build(_ruleset([_base_rule(checks=[])]), "x")


def test_param_override_merges_and_validates():
    ruleset, params, ch = validate_and_build(
        _ruleset([{
            "rule_id": "GEO-002", "name": "t", "target": {"layers": ["A"]},
            "checks": ["polygon_validity"], "params": {"tolerance": 0.01},
            "severity": "error", "enabled": True,
        }]),
        "x", param_overrides={"GEO-002": {"tolerance": 0.5, "holes_mode": "auto"}})
    assert params["GEO-002"] == {"tolerance": 0.5, "holes_mode": "auto"}
    with pytest.raises(CadCalcError):
        validate_and_build(
            _ruleset([{
                "rule_id": "GEO-002", "name": "t", "target": {"layers": ["A"]},
                "checks": ["polygon_validity"], "params": {},
                "severity": "error", "enabled": True}]),
            "x", param_overrides={"GEO-002": {"tolerance": "huge"}})


def test_missing_ruleset_file_rejected():
    with pytest.raises(CadCalcError) as ei:
        load_ruleset("Z:/no/such/rules.yaml")
    assert ei.value.code == ErrorCode.FILE_NOT_FOUND

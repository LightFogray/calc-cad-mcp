"""GEO-003 / GEO-004 规则测试：五场景 + 决策点语义（STRtree/去重/上限/单位拒绝）。"""

import ezdxf
import pytest

from cad_calc.adapters import load_drawing
from cad_calc.core.errors import CadCalcError
from cad_calc.rules import run_checks
from cad_calc.rules.loader import validate_and_build


def _scene(tmp_path, lines, name="geo3.dxf", insunits=4):
    """lines: [(layer, (x1,y1), (x2,y2))]；insunits=None → R12（单位未知场景）。"""
    version = "R2018" if insunits is not None else "R12"
    doc = ezdxf.new(version, setup=True)
    if insunits is not None:
        doc.header["$INSUNITS"] = insunits
    msp = doc.modelspace()
    for layer in {item[0] for item in lines}:
        doc.layers.add(layer)
    for layer, a, b in lines:
        msp.add_line(a, b, dxfattribs={"layer": layer})
    p = tmp_path / name
    doc.saveas(p)
    return p


def _run(snap, rules=None, **params):
    ruleset = rules or [{
        "rule_id": "GEO-003", "name": "重叠线", "target": {"entity_types": ["LINE"]},
        "checks": ["overlapping_segments"], "params": params,
        "severity": "error",
    }]
    rs, ps, ch = validate_and_build({"rule_set_version": "t", "rules": ruleset}, "i")
    return run_checks(snap, rs, ps, ch, "i")


def _msgs(rep, rule_id="GEO-003"):
    return [i for i in rep.issues if i.rule_id == rule_id]


# ── GEO-003 五场景 ──────────────────────────────────


def test_exact_duplicate_same_direction(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("A", (0, 0), (100, 0))])
    rep = _run(load_drawing(p))
    hits = _msgs(rep)
    assert len(hits) == 1 and "同向" in hits[0].message and "完全重合" in hits[0].message
    assert "↔" in hits[0].message  # 成对 handle


def test_exact_duplicate_reversed_direction(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("A", (100, 0), (0, 0))])
    rep = _run(load_drawing(p))
    hits = _msgs(rep)
    assert len(hits) == 1 and "反向" in hits[0].message


def test_partial_overlap_off_by_default(tmp_path):
    """默认只检完全重合：部分重叠不报。"""
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("A", (50, 0), (150, 0))])
    rep = _run(load_drawing(p))
    assert _msgs(rep) == []


def test_partial_overlap_enabled_by_ratio(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("A", (50, 0), (150, 0))])
    rep = _run(load_drawing(p), min_overlap_ratio=0.3)  # 重叠 50/100=0.5 ≥ 0.3
    hits = _msgs(rep)
    assert len(hits) == 1 and "部分重叠" in hits[0].message
    assert "50" in hits[0].actual


def test_partial_overlap_below_threshold_not_reported(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("A", (90, 0), (150, 0))])
    rep = _run(load_drawing(p), min_overlap_ratio=0.3)  # 重叠 10% < 30%
    assert _msgs(rep) == []


def test_collinear_no_overlap_not_reported(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("A", (150, 0), (250, 0))])
    rep = _run(load_drawing(p), min_overlap_ratio=0.1)
    assert _msgs(rep) == []


def test_endpoint_touching_not_reported(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("A", (100, 0), (200, 0))])
    rep = _run(load_drawing(p), min_overlap_ratio=0.1)
    assert _msgs(rep) == []


def test_cross_layer_not_compared_by_default(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("B", (0, 0), (100, 0))])
    rep = _run(load_drawing(p))
    assert _msgs(rep) == []


def test_cross_layer_when_explicitly_enabled(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("B", (0, 0), (100, 0))])
    rep = _run(load_drawing(p), same_layer_only=False)
    hits = _msgs(rep)
    assert len(hits) == 1


def test_zero_length_lines_skipped_with_info(tmp_path):
    p = _scene(tmp_path, [("A", (5, 5), (5, 5)), ("A", (0, 0), (100, 0))])
    rep = _run(load_drawing(p))
    assert not any("重合" in i.message for i in _msgs(rep))
    assert any("零长度线" in i.message for i in rep.issues)


def test_max_pairs_truncation_marked(tmp_path):
    lines = [("A", (i * 10, 0), (i * 10 + 5, 0)) for i in range(10)]
    lines += lines[:]  # 每条都重合 → 10 对
    p = _scene(tmp_path, lines)
    rep = _run(load_drawing(p), max_pairs=3)
    dup = [i for i in _msgs(rep) if "重合" in i.message]
    trunc = [i for i in rep.issues if "pairs_truncated" in i.message]
    assert len(dup) == 3
    assert len(trunc) == 1 and "pairs_truncated=true" in trunc[0].message


def test_unit_unknown_refuses_rule(tmp_path):
    """单位未知 → 整条规则 disabled(unit_unknown)，不出任何重合结论。"""
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("A", (0, 0), (100, 0))],
               name="r12g3.dxf", insunits=None)
    snap = load_drawing(p)
    rep = _run(snap)
    assert _msgs(rep) == []
    assert rep.disabled_rules and rep.disabled_rules[0].reason == "unit_unknown"


def test_tolerance_downgrades_to_warning(tmp_path):
    """容差>0 时匹配为"容差内判定"，降为 warning 并注明。"""
    p = _scene(tmp_path, [("A", (0, 0), (100, 0)), ("A", (0.02, 0), (100.02, 0))])
    rep = _run(load_drawing(p), coord_tolerance=0.05)
    hits = _msgs(rep)
    assert len(hits) == 1
    assert hits[0].severity.value == "warning" and "容差内判定" in hits[0].message


def test_strtree_scale_smoke(tmp_path):
    """同层分桶 + 预筛在较大数据量下可用（8000 条线，仅个别重合）。"""
    lines = [("A", (i * 3, 0), (i * 3 + 2, 0)) for i in range(4000)]
    lines.append(("A", (0, 0), (2, 0)))  # 与第 0 条重合
    p = _scene(tmp_path, lines)
    rep = _run(load_drawing(p))
    assert len([i for i in _msgs(rep) if "重合" in i.message]) == 1


def test_bad_params_rejected(tmp_path):
    with pytest.raises(CadCalcError):
        validate_and_build({"rule_set_version": "t", "rules": [{
            "rule_id": "GEO-003", "name": "x", "target": {"entity_types": ["LINE"]},
            "checks": ["overlapping_segments"],
            "params": {"min_overlap_ratio": 1.5}, "severity": "error"}]}, "i")


# ── GEO-004 ─────────────────────────────────────────


def _geo004_rules(threshold=None, enabled=True):
    params = {} if threshold is None else {"threshold": threshold}
    return [{
        "rule_id": "GEO-004", "name": "碎线",
        "target": {"layers": ["A"], "entity_types": ["LINE"]},
        "checks": ["short_fragments"], "params": params,
        "severity": "warning", "enabled": enabled,
    }]


def test_geo004_disabled_by_default_recorded(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (0.3, 0))])
    rep = _run(load_drawing(p), rules=_geo004_rules(threshold=None, enabled=False))
    assert _msgs(rep, "GEO-004") == []
    assert rep.disabled_rules[0].reason == "disabled_by_config"
    # 与"检查通过"区分：summary 明确记录 disabled
    assert rep.rule_set.disabled_count == 1


def test_geo004_enabled_without_threshold_errors(tmp_path):
    with pytest.raises(CadCalcError) as ei:
        validate_and_build({"rule_set_version": "t",
                            "rules": _geo004_rules(threshold=None, enabled=True)}, "i")
    assert ei.value.code == "RULESET_INVALID" and "threshold" in ei.value.message


def test_geo004_hit_outputs_details(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (0.3, 0)), ("A", (10, 10), (110, 10))])
    rep = _run(load_drawing(p), rules=_geo004_rules(threshold=0.5))
    hits = _msgs(rep, "GEO-004")
    assert len(hits) == 1
    i = hits[0]
    assert "0.3" in i.actual and "0.5" in i.expected
    assert i.position is not None  # 中点定位
    assert "端点" in i.message


def test_geo004_unit_unknown_refuses(tmp_path):
    p = _scene(tmp_path, [("A", (0, 0), (0.3, 0))], name="r12g4.dxf", insunits=None)
    rep = _run(load_drawing(p), rules=_geo004_rules(threshold=0.5))
    assert _msgs(rep, "GEO-004") == []
    assert rep.disabled_rules[0].reason == "unit_unknown"

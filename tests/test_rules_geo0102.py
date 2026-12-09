"""GEO-001 / GEO-002 规则测试：命中 / 不命中 / 边界；变异夹具检出；绑定字段完备。"""

from pathlib import Path

from cad_calc.adapters import load_drawing
from cad_calc.rules import run_checks
from cad_calc.rules.loader import validate_and_build

GOLDEN = Path(__file__).parent / "fixtures" / "golden"


def _ruleset(layers=("G-边界", "G-弧形"), **geo002_params):
    return {
        "rule_set_version": "test-geo-1",
        "rules": [
            {"rule_id": "GEO-001", "name": "闭合", "target": {"layers": list(layers)},
             "checks": ["polyline_closed"], "params": {}, "severity": "error"},
            {"rule_id": "GEO-002", "name": "有效", "target": {"layers": list(layers)},
             "checks": ["polygon_validity"], "params": geo002_params or {"tolerance": 0.01},
             "severity": "error"},
        ],
    }


def _run(snap, ruleset_def):
    rs, params, ch = validate_and_build(ruleset_def, "inline")
    return run_checks(snap, rs, params, ch, "inline")


def _by_rule(report, rule_id):
    return [i for i in report.issues if i.rule_id == rule_id]


# ── GEO-001 ──────────────────────────────────────────


def test_geo001_hit_on_open_polyline():
    rep = _run(load_drawing(GOLDEN / "g_open.dxf"), _ruleset())
    hits = _by_rule(rep, "GEO-001")
    assert len(hits) == 1
    i = hits[0]
    assert i.severity.value == "error"
    assert i.expected == "closed=true" and i.actual == "closed=false"
    assert i.handle and i.position is not None  # 首顶点定位
    assert "not_closed" in i.message


def test_geo001_miss_on_closed():
    rep = _run(load_drawing(GOLDEN / "g_rect.dxf"), _ruleset())
    assert _by_rule(rep, "GEO-001") == []


def test_geo001_applies_to_arc_polyline():
    """含弧闭合多段线（g_arcpoly 半圆）不报未闭合。"""
    rep = _run(load_drawing(GOLDEN / "g_arcpoly.dxf"), _ruleset())
    assert _by_rule(rep, "GEO-001") == []


def test_geo001_reuses_phase2_predicate():
    from cad_calc.geometry import is_closed_polyline as canonical
    from cad_calc.rules.checkers import is_closed_polyline as imported
    assert imported is canonical


# ── GEO-002 ──────────────────────────────────────────


def test_geo002_self_intersect_hit():
    rep = _run(load_drawing(GOLDEN / "g_bowtie.dxf"), _ruleset())
    hits = _by_rule(rep, "GEO-002")
    assert len(hits) == 1
    assert "self_intersecting" in (hits[0].actual or "")
    assert "面积不可用" in hits[0].message


def test_geo002_duplicate_points_hit():
    rep = _run(load_drawing(GOLDEN / "g_duppts.dxf"), _ruleset())
    assert "duplicate_points" in (_by_rule(rep, "GEO-002")[0].actual or "")


def test_geo002_not_closed_not_double_reported():
    """未闭合影 GEO-001 报告；GEO-002 不重复报（职责分离）。"""
    rep = _run(load_drawing(GOLDEN / "g_open.dxf"), _ruleset())
    assert _by_rule(rep, "GEO-001") and _by_rule(rep, "GEO-002") == []


def test_geo002_candidate_holes_force_warning():
    rep = _run(load_drawing(GOLDEN / "g_hole.dxf"), _ruleset())
    hits = _by_rule(rep, "GEO-002")
    assert len(hits) == 1
    assert hits[0].severity.value == "warning"  # 强制 warning，覆盖规则 error
    assert "候选内环" in hits[0].message and "可能偏大" in hits[0].message
    assert hits[0].position is None  # 全局发现：明确 None，不伪造


def test_geo002_holes_mode_auto_no_candidate_warning():
    rep = _run(load_drawing(GOLDEN / "g_hole.dxf"),
               _ruleset(holes_mode="auto", tolerance=0.01))
    assert _by_rule(rep, "GEO-002") == []  # auto 扣除后无候选警告


def test_geo002_clean_miss():
    rep = _run(load_drawing(GOLDEN / "g_rect.dxf"), _ruleset())
    assert rep.issues == []


# ── 绑定字段完备性 + 截断/单位拒绝 ────────────────────


def test_issue_binding_fields_complete():
    rep = _run(load_drawing(GOLDEN / "g_open.dxf"), _ruleset())
    i = rep.issues[0]
    snap = load_drawing(GOLDEN / "g_open.dxf")
    assert i.drawing_hash == snap.geometry_hash  # 内容级绑定
    assert i.scope["xrefs_included"] is False
    assert i.truncated is False
    assert i.snapshot_version == snap.schema_version
    assert i.effective_params["rule_params"] == {}
    assert i.fixture_version is None  # 普通快照为 None，不伪造


def test_unit_unknown_disables_unit_requiring_rule(tmp_path):
    """单位未知 + requires_unit 检查器 → disabled_rules(unit_unknown)，不是通过。"""
    import ezdxf
    doc = ezdxf.new("R12")
    doc.modelspace().add_line((0, 0), (10, 0))
    p = tmp_path / "r12.dxf"
    doc.saveas(p)
    snap = load_drawing(p)
    rs_def = {
        "rule_set_version": "t",
        "rules": [{"rule_id": "GEO-004", "name": "碎线",
                   "target": {"layers": ["A"]},
                   "checks": ["short_fragments"], "params": {"threshold": 0.5},
                   "severity": "warning"}],
    }
    # short_fragments 已注册（Step 3）：单位未知 → disabled_rules(unit_unknown)
    rep = _run(snap, rs_def)
    assert rep.disabled_rules and rep.disabled_rules[0].reason == "unit_unknown"
    assert rep.issues == []  # 未检查 ≠ 检查通过


def test_disabled_rule_recorded_not_passed():
    rs = _ruleset()
    rs["rules"][0]["enabled"] = False
    rep = _run(load_drawing(GOLDEN / "g_open.dxf"), rs)
    assert _by_rule(rep, "GEO-001") == []
    assert rep.disabled_rules and rep.disabled_rules[0].rule_id == "GEO-001"
    assert rep.disabled_rules[0].reason == "disabled_by_config"
    assert rep.rule_set.disabled_count == 1


def test_rules_do_not_modify_snapshot():
    """规则执行只读：源文件字节与 mtime 不变。"""
    p = GOLDEN / "g_open.dxf"
    before = p.read_bytes()
    mtime = p.stat().st_mtime_ns
    _run(load_drawing(p), _ruleset())
    assert p.read_bytes() == before and p.stat().st_mtime_ns == mtime

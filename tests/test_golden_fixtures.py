"""黄金夹具验证：解析期望值（tests/fixtures/expected/*.json，独立公式产物）
vs 读取路径（dxf_adapter + geometry 引擎）。

独立性约定：
- 期望 JSON 由 scripts/gen_golden_fixtures.py 用脚本内手写公式生成，不 import cad_calc；
- 本测试的 mm→m 换算因子也是本地常量（1e-3 / 1e-6），不调用被测代码的换算函数。
阈值：exact 桶 rel ≤ 1e-9；arc 桶 rel ≤ 1e-4 且 |Δ| ≤ 自报理论上界；周长（解析式）≤1e-12。
"""

import json
import math
from pathlib import Path

import pytest

from cad_calc.adapters import load_drawing
from cad_calc.geometry import compute_line_stats, compute_polygons
from cad_calc.geometry.blocks import count_block_references

GOLDEN = Path(__file__).parent / "fixtures" / "golden"
EXPECTED = Path(__file__).parent / "fixtures" / "expected"

REL_EXACT = 1e-9
REL_ARC = 1e-4
REL_PERIM = 1e-12


def _expected(name: str) -> dict:
    return json.loads((EXPECTED / f"{name}.json").read_text(encoding="utf-8"))


def _snap(name: str):
    return load_drawing(GOLDEN / f"{name}.dxf")


def _check_polygon(expected_shape: dict, item) -> None:
    assert item.status.value == expected_shape["status"], (
        f"{expected_shape['name']}: 期望 {expected_shape['status']}，"
        f"实际 {item.status.value}（defects={item.defects}）"
    )
    want_approx = bool(expected_shape.get("approx", False))
    assert item.approx is want_approx
    exp_area = expected_shape.get("area_mm2")
    if exp_area is None:
        assert item.area_m2 is None
    else:
        exact_m2 = exp_area * 1e-6  # 本地换算常量，独立于被测代码
        rel = abs(item.area_m2 - exact_m2) / exact_m2
        if want_approx:
            assert rel <= REL_ARC, f"{expected_shape['name']} arc 桶 rel={rel:.3e}"
            assert abs(item.area_m2 - exact_m2) <= \
                item.approx_area_error_bound_m2 + 1e-15, "误差超自报理论上界"
            assert item.approx_tolerance is not None and item.approx_segments >= 8
        else:
            assert rel <= REL_EXACT, f"{expected_shape['name']} exact 桶 rel={rel:.3e}"
    exp_perim = expected_shape.get("perimeter_mm")
    if exp_perim is not None:
        assert item.perimeter_m == pytest.approx(exp_perim * 1e-3, rel=REL_PERIM)
    if "centroid_mm" in expected_shape:
        cx, cy = expected_shape["centroid_mm"]
        assert (item.centroid.x, item.centroid.y) == \
            pytest.approx((cx * 1e-3, cy * 1e-3), rel=1e-9)
    if "duplicate_index" in expected_shape:
        assert expected_shape["duplicate_index"] in item.duplicate_point_indices


def _polygon_items(name: str, **kw):
    exp = _expected(name)
    result = compute_polygons(_snap(name), **kw)
    return exp, result


# ── 逐夹具验证（含真实 CAD 序列化产物） ──────────────────────


@pytest.mark.parametrize("name", [
    "g_rect", "g_lshape", "g_circle", "g_arcpoly", "g_open", "g_bowtie", "g_duppts",
])
def test_golden_polygon_shape(name):
    exp, result = _polygon_items(name, tolerance=0.01)
    assert result.unit.value == "mm"
    items = [i for i in result.items if i.kind == "polygon"]
    assert len(items) == len(exp["shapes"])
    for shape_exp, item in zip(exp["shapes"], items):
        _check_polygon(shape_exp, item)


def test_golden_fixture_generation_mode_recorded():
    """夹具的生成后端与 CAD 序列化标志必须如实记录在 expected JSON。"""
    for p in EXPECTED.glob("g_*.json"):
        gen = json.loads(p.read_text(encoding="utf-8"))["generator"]
        assert gen["backend"] in ("com", "ezdxf")
        assert isinstance(gen["cad_serialized"], bool)
        if not gen["cad_serialized"]:
            assert "未经真实 CAD 序列化验证" in gen["note"]


def test_golden_hole_both_modes():
    exp, none_result = _polygon_items("g_hole", holes_mode="none")
    assert none_result.summary["candidate_holes_detected"] == \
        exp["extra"]["holes_mode_none"]["candidate_holes"]
    outer = max(none_result.items, key=lambda i: i.area_m2)
    assert outer.area_m2 == pytest.approx(
        exp["extra"]["holes_mode_none"]["outer_area_mm2"] * 1e-6, rel=REL_EXACT)
    assert any("候选内环" in w for w in none_result.warnings)

    _, auto_result = _polygon_items("g_hole", holes_mode="auto")
    a = exp["extra"]["holes_mode_auto"]
    outer_a = max(auto_result.items, key=lambda i: i.area_m2)
    assert outer_a.area_m2 == pytest.approx(a["outer_net_mm2"] * 1e-6, rel=REL_EXACT)
    assert auto_result.summary["holes_deducted"] == a["holes_deducted"]
    assert outer_a.holes[0]["area_m2"] == pytest.approx(a["hole_area_mm2"] * 1e-6,
                                                        rel=REL_EXACT)


def test_golden_attrblocks():
    exp = _expected("g_attrblocks")["extra"]
    result = count_block_references(_snap("g_attrblocks"),
                                    attribute_key=exp["attribute_key"])
    item = next(i for i in result.items if i.block_name == "阀门")
    assert item.reference_count == exp["reference_count"]
    assert len(item.empty_attribute_handles) == exp["empty_count"]
    assert len(item.missing_attribute_handles) == exp["missing_count"]
    assert {k: len(v) for k, v in item.duplicate_keys.items()} == \
        exp["duplicate_keys"]


def test_golden_chinese():
    exp = _expected("g_chinese")["extra"]
    snap = _snap("g_chinese")
    names = {layer.name for layer in snap.layers}
    assert set(exp["layers_must_contain"]) <= names
    texts = {e.entity_type: e.geometry.text for e in snap.entities
             if e.entity_type in ("TEXT", "MTEXT")}
    assert texts["TEXT"] == exp["text_content"]
    assert texts["MTEXT"] == exp["mtext_content"]
    result = compute_polygons(snap)
    wall = max(result.items, key=lambda i: i.area_m2)
    assert wall.area_m2 == pytest.approx(exp["wall_area_mm2"] * 1e-6, rel=REL_EXACT)


def test_golden_overbudget_full_read():
    exp = _expected("g_overbudget")["extra"]
    snap = _snap("g_overbudget")
    assert snap.truncated is False
    assert snap.entity_count_by_type.get("LINE") == exp["line_count"]
    result = compute_line_stats(snap)
    assert result.items[0].segment_count == exp["line_count"]
    assert result.items[0].total_length_m == pytest.approx(
        exp["total_length_mm"] * 1e-3, rel=REL_EXACT)


def test_golden_circle_exact_formula_independence():
    """圆的独立公式复算（π 由 math 提供，与引擎实现无关）。"""
    exp = _expected("g_circle")["shapes"][0]
    item = compute_polygons(_snap("g_circle")).items[0]
    assert item.area_m2 == pytest.approx(math.pi * 0.15 ** 2, rel=1e-12)
    assert item.perimeter_m == pytest.approx(2 * math.pi * 0.15, rel=1e-12)
    assert exp["area_mm2"] == pytest.approx(math.pi * 150.0 ** 2, rel=1e-15)

"""含弧夹具离散精度敏感性测试（三档容差 + 上限行为）。

g_arcpoly 半圆（解析面积 πr²/2，r=200mm）在 sagitta 容差 1.0 / 0.1 / 0.01 mm
三档（不触发段数上限）下的表现：
- 误差随容差单调下降（近似 √tol 缩放规律）；
- 每档 |误差| ≤ 该档自报理论误差上界（自洽，不谎报）；
- 最细档满足 arc 桶阈值 1e-4；最粗档**允许**超阈值——这正是容差参数存在的意义，
  敏感性测试如实记录，绝不为过门禁而放宽容差；
- 离散段数随容差减小而增加；exact 桶结果与容差无关（对照）；
- 极小容差触发 720 段上限时：如实回报"实际达到的容差"而非谎报请求值（专项）。
"""

import math
from pathlib import Path

import pytest

from cad_calc.adapters import load_drawing
from cad_calc.geometry import compute_polygons
from cad_calc.geometry.pure import MAX_SEGMENTS_PER_ARC

GOLDEN = Path(__file__).parent / "fixtures" / "golden"
GRADES = [1.0, 0.1, 0.01]  # mm（图纸单位），三档均不触发段数上限
EXACT_AREA_M2 = math.pi * 0.2 ** 2 / 2  # r=200mm → m²（本测试独立公式）


@pytest.fixture(scope="module")
def snap():
    return load_drawing(GOLDEN / "g_arcpoly.dxf")


@pytest.mark.parametrize("tol", GRADES, ids=[f"tol={g}" for g in GRADES])
def test_each_grade_within_own_theoretical_bound(snap, tol):
    item = compute_polygons(snap, tolerance=tol).items[0]
    assert item.approx is True
    assert item.approx_tolerance == pytest.approx(tol)  # 未触顶：回报请求值
    err = abs(item.area_m2 - EXACT_AREA_M2)
    assert err <= item.approx_area_error_bound_m2 + 1e-15, \
        f"tol={tol}: 实测误差 {err:.3e} 超自报上界 {item.approx_area_error_bound_m2:.3e}"


def test_error_decreases_monotonically_with_tolerance(snap):
    results = [compute_polygons(snap, tolerance=t).items[0] for t in GRADES]
    errs = [abs(i.area_m2 - EXACT_AREA_M2) for i in results]
    segs = [i.approx_segments for i in results]
    # 误差：粗→细 单调下降（√tol 规律，每十倍约 3.16 倍）
    assert errs[0] > errs[1] > errs[2], f"误差未随容差单调下降：{errs}"
    assert errs[0] / errs[1] >= 2.0 and errs[1] / errs[2] >= 2.0, \
        f"误差下降不显著（期望 √tol 量级缩放）：{errs}"
    # 段数：粗→细 单调增加
    assert segs[0] < segs[1] < segs[2], f"段数未随容差减小而增加：{segs}"


def test_finest_grade_meets_arc_threshold(snap):
    item = compute_polygons(snap, tolerance=0.01).items[0]
    rel = abs(item.area_m2 - EXACT_AREA_M2) / EXACT_AREA_M2
    assert rel <= 1e-4  # 最细档必须进入 arc 桶阈值


def test_coarsest_grade_honestly_exceeds_threshold(snap):
    """粗容差下误差如实超出 1e-4——记录容差的代价，禁止为门禁放宽阈值。"""
    item = compute_polygons(snap, tolerance=1.0).items[0]
    rel = abs(item.area_m2 - EXACT_AREA_M2) / EXACT_AREA_M2
    assert rel > 1e-4, f"tol=1.0mm 下 rel={rel:.3e}，预期应超出 arc 桶阈值"


def test_segment_cap_reports_achieved_tolerance_not_requested(snap):
    """极小容差触发段数上限：回报实际达到的容差（≥请求值），不谎报。"""
    item = compute_polygons(snap, tolerance=1e-5).items[0]
    assert item.approx_segments == MAX_SEGMENTS_PER_ARC
    assert item.approx_tolerance > 1e-5  # 实际达到值，非请求值
    # 即使触顶，误差仍不得超过按实际段数计算的理论上界
    err = abs(item.area_m2 - EXACT_AREA_M2)
    assert err <= item.approx_area_error_bound_m2 + 1e-15


def test_exact_bucket_invariant_under_tolerance():
    """对照：exact 桶（矩形）面积与容差参数无关。"""
    snap = load_drawing(GOLDEN / "g_rect.dxf")
    areas = {round(compute_polygons(snap, tolerance=t).items[0].area_m2, 15)
             for t in GRADES}
    assert areas == {0.02}


def test_perimeter_analytic_invariant_under_tolerance(snap):
    """周长为解析式，不随离散容差变化（任何档位都精确）。"""
    perims = {compute_polygons(snap, tolerance=t).items[0].perimeter_m for t in GRADES}
    assert len(perims) == 1
    assert perims.pop() == pytest.approx((math.pi * 200 + 400) / 1000, rel=1e-12)

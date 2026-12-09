"""compute_polygons 解析解测试：每个用例都有闭式期望值，禁止"不为 None"式断言。

图纸单位 mm（INSUNITS=4）→ 输出面积 m²、周长 m。
"""

import math

import pytest

from cad_calc.adapters import load_drawing
from cad_calc.core.errors import CadCalcError
from cad_calc.geometry import compute_polygons


def _snap(dxf_factory, setup):
    return load_drawing(dxf_factory(setup=setup))


def _add_closed_rect(msp, pts, layer="边界", close=True, bulges=None):
    if bulges:
        data = [(x, y, b) for (x, y), b in zip(pts, bulges)]
        return msp.add_lwpolyline(data, format="xyb", close=close,
                                  dxfattribs={"layer": layer})
    return msp.add_lwpolyline(pts, close=close, dxfattribs={"layer": layer})


# ── 精确层：纯直线多边形（L3，承诺 1e-9） ───────────────────


def test_rectangle_exact(dxf_factory):
    def setup(doc):
        _add_closed_rect(doc.modelspace(),
                         [(0, 0), (100, 0), (100, 50), (0, 50)])
    r = compute_polygons(_snap(dxf_factory, setup))
    assert r.unit.value == "mm"
    it = r.items[0]
    assert it.status.value == "valid"
    assert it.approx is False
    assert it.area_m2 == pytest.approx(0.005, rel=1e-12)
    assert it.perimeter_m == pytest.approx(0.3, rel=1e-12)
    assert (it.centroid.x, it.centroid.y) == pytest.approx((0.05, 0.025), abs=1e-12)
    assert it.is_valid is True and it.is_simple is True


def test_l_shape_exact(dxf_factory):
    """L 形：外 2000×2000 − 缺口 1000×1000 = 3 m²；质心 (5/6, 5/6) m。"""

    def setup(doc):
        _add_closed_rect(doc.modelspace(), [
            (0, 0), (2000, 0), (2000, 1000), (1000, 1000), (1000, 2000), (0, 2000)
        ])

    r = compute_polygons(_snap(dxf_factory, setup))
    it = r.items[0]
    assert it.area_m2 == pytest.approx(3.0, rel=1e-12)
    assert it.perimeter_m == pytest.approx(8.0, rel=1e-12)
    assert (it.centroid.x, it.centroid.y) == pytest.approx((5 / 6, 5 / 6), rel=1e-9)


def test_circle_analytic_exact(dxf_factory):
    """圆：解析式 πr²/2πr，精确层（approx=false）。"""

    def setup(doc):
        doc.modelspace().add_circle((200, 200), 30)

    r = compute_polygons(_snap(dxf_factory, setup))
    it = r.items[0]
    assert it.entity_type == "CIRCLE" and it.status.value == "valid"
    assert it.approx is False
    assert it.area_m2 == pytest.approx(math.pi * 0.03 ** 2, rel=1e-15)
    assert it.perimeter_m == pytest.approx(2 * math.pi * 0.03, rel=1e-15)
    assert (it.centroid.x, it.centroid.y) == pytest.approx((0.2, 0.2), abs=1e-15)


# ── 缺陷状态：独立状态码 ─────────────────────────────


def test_not_closed_no_area(dxf_factory):
    def setup(doc):
        _add_closed_rect(doc.modelspace(), [(0, 0), (100, 0), (100, 50)], close=False)

    r = compute_polygons(_snap(dxf_factory, setup))
    it = r.items[0]
    assert it.status.value == "not_closed"
    assert it.area_m2 is None and it.perimeter_m is None and it.centroid is None
    assert "not_closed" in it.defects


def test_bowtie_self_intersecting(dxf_factory):
    """蝴蝶结：自交 → 面积 None，周长仍为解析式线段和。"""

    def setup(doc):
        _add_closed_rect(doc.modelspace(), [(0, 0), (1000, 0), (0, 500), (1000, 500)])

    r = compute_polygons(_snap(dxf_factory, setup))
    it = r.items[0]
    assert it.status.value == "self_intersecting"
    assert it.area_m2 is None and it.centroid is None
    expected = 2 * 1000 + 2 * math.hypot(1000, 500)  # 四条边全计（含闭合回边）
    assert it.perimeter_m == pytest.approx(expected / 1000, rel=1e-12)
    assert it.is_simple is False and it.is_valid is False
    assert it.self_intersection_reason


def test_duplicate_points_status(dxf_factory):
    def setup(doc):
        _add_closed_rect(doc.modelspace(),
                         [(0, 0), (1000, 0), (1000, 0), (1000, 500), (0, 500)])

    r = compute_polygons(_snap(dxf_factory, setup))
    it = r.items[0]
    assert it.status.value == "duplicate_points"
    assert it.area_m2 is None
    assert it.duplicate_point_indices == [1]


def test_single_vertex_degenerate(dxf_factory):
    def setup(doc):
        _add_closed_rect(doc.modelspace(), [(5, 5)])

    r = compute_polygons(_snap(dxf_factory, setup))
    assert r.items[0].status.value == "degenerate_single_vertex"


def test_two_vertices_degenerate(dxf_factory):
    def setup(doc):
        _add_closed_rect(doc.modelspace(), [(0, 0), (100, 0)])

    r = compute_polygons(_snap(dxf_factory, setup))
    assert r.items[0].status.value == "degenerate_two_vertices"


def test_collinear_zero_area_degenerate(dxf_factory):
    def setup(doc):
        _add_closed_rect(doc.modelspace(), [(0, 0), (100, 0), (200, 0)])

    r = compute_polygons(_snap(dxf_factory, setup))
    assert r.items[0].status.value == "degenerate"
    assert "zero_area" in r.items[0].defects


# ── 含弧：近似层（approx + 容差 + 理论上界） ───────────────


def test_semicircle_area_within_theoretical_bound(dxf_factory):
    """半圆（bulge=1，直径 1000mm）：精确面积 πr²/2；离散误差 ≤ 理论上界。"""

    def setup(doc):
        _add_closed_rect(doc.modelspace(), [(0, 0), (1000, 0)], bulges=[1.0, 0.0])

    tol = 0.01  # mm（sagitta）
    r = compute_polygons(_snap(dxf_factory, setup), tolerance=tol)
    it = r.items[0]
    exact = math.pi * 500 ** 2 / 2 / 1e6  # m²
    assert it.status.value == "valid"
    assert it.approx is True
    assert it.approx_tolerance == pytest.approx(tol)
    assert it.approx_segments is not None and it.approx_segments > 8
    err_abs = abs(it.area_m2 - exact)
    # 误差不得超过自报的理论上界（不允许谎报容差）
    assert err_abs <= it.approx_area_error_bound_m2 + 1e-15
    # 且在含弧阈值内（1e-4 相对）
    assert err_abs / exact <= 1e-4
    # 周长解析式：弧 πr + 直径 1000，浮点级
    assert it.perimeter_m == pytest.approx((math.pi * 500 + 1000) / 1000, rel=1e-12)


def test_quarter_bulge_ccw(dxf_factory):
    """bulge≈0.4142（90°弧，CCW）：闭式解 = 三角形 125000 + 弓形 125000(π/2−1)/2 mm²。"""

    def setup(doc):
        _add_closed_rect(doc.modelspace(),
                         [(0, 0), (500, 0), (500, 500)],
                         bulges=[0.4142135623730951, 0.0, 0.0])

    r = compute_polygons(_snap(dxf_factory, setup), tolerance=0.01)
    it = r.items[0]
    exact_mm2 = 125000.0 + 125000.0 * (math.pi / 2 - 1) / 2
    assert it.status.value == "valid" and it.approx is True
    assert it.area_m2 == pytest.approx(exact_mm2 / 1e6, rel=1e-4)
    assert abs(it.area_m2 - exact_mm2 / 1e6) <= it.approx_area_error_bound_m2 + 1e-15


def test_negative_bulge_cw_mirror(dxf_factory):
    """bulge=−1（CW 半圆）：镜像不改变面积。"""

    def setup(doc):
        _add_closed_rect(doc.modelspace(), [(0, 0), (1000, 0)], bulges=[-1.0, 0.0])

    r = compute_polygons(_snap(dxf_factory, setup), tolerance=0.01)
    it = r.items[0]
    exact = math.pi * 500 ** 2 / 2 / 1e6
    assert it.status.value == "valid"
    assert abs(it.area_m2 - exact) / exact <= 1e-4


def test_arc_entity_must_fall_into_approx_bucket(dxf_factory):
    """决策点 3：含弧实体必须落入含弧桶（approx=true）——禁止改桶通过测试。"""

    def setup(doc):
        _add_closed_rect(doc.modelspace(), [(0, 0), (1000, 0)], bulges=[1.0, 0.0])

    r = compute_polygons(_snap(dxf_factory, setup), tolerance=0.01)
    assert r.items[0].approx is True


# ── 孔洞（决策点 2） ─────────────────────────────────


def test_holes_none_mode_warns_candidates(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        _add_closed_rect(msp, [(0, 0), (100, 0), (100, 100), (0, 100)])
        _add_closed_rect(msp, [(25, 25), (75, 25), (75, 75), (25, 75)])

    r = compute_polygons(_snap(dxf_factory, setup), holes_mode="none")
    outer = max(r.items, key=lambda i: i.area_m2)
    assert outer.area_m2 == pytest.approx(0.01, rel=1e-12)  # 未扣除
    assert r.summary["candidate_holes_detected"] == 1
    assert r.summary["holes_deducted"] == 0
    assert any("候选内环" in w for w in r.warnings)


def test_holes_auto_mode_deducts(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        _add_closed_rect(msp, [(0, 0), (100, 0), (100, 100), (0, 100)])
        _add_closed_rect(msp, [(25, 25), (75, 25), (75, 75), (25, 75)])

    r = compute_polygons(_snap(dxf_factory, setup), holes_mode="auto")
    outer = max(r.items, key=lambda i: i.area_m2)
    inner = min(r.items, key=lambda i: i.area_m2)
    assert outer.area_m2 == pytest.approx(0.01 - 0.0025, rel=1e-12)  # 0.0075
    assert inner.area_m2 == pytest.approx(0.0025, rel=1e-12)  # 内环自身面积不变
    assert len(outer.holes) == 1
    assert outer.holes[0]["area_m2"] == pytest.approx(0.0025, rel=1e-12)
    assert r.summary["holes_mode"] == "auto"
    assert r.summary["holes_deducted"] == 1
    assert r.effective_params.holes_mode == "auto"


def test_holes_auto_is_winding_independent(dxf_factory):
    """内外判定不依赖顶点顺序：内环逆时针/顺时针两种绕向结果一致。"""

    def setup_cw(doc):
        msp = doc.modelspace()
        _add_closed_rect(msp, [(0, 0), (100, 0), (100, 100), (0, 100)])
        _add_closed_rect(msp, [(25, 25), (25, 75), (75, 75), (75, 25)])  # 顺时针

    def setup_ccw(doc):
        msp = doc.modelspace()
        _add_closed_rect(msp, [(0, 0), (100, 0), (100, 100), (0, 100)])
        _add_closed_rect(msp, [(25, 25), (75, 25), (75, 75), (25, 75)])  # 逆时针

    r_cw = compute_polygons(_snap(dxf_factory, setup_cw), holes_mode="auto")
    r_ccw = compute_polygons(_snap(dxf_factory, setup_ccw), holes_mode="auto")
    outer_cw = max(r_cw.items, key=lambda i: i.area_m2)
    outer_ccw = max(r_ccw.items, key=lambda i: i.area_m2)
    assert outer_cw.area_m2 == pytest.approx(outer_ccw.area_m2, rel=1e-12)


# ── 过滤与守卫 ──────────────────────────────────────


def test_layer_filter_casefold(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        _add_closed_rect(msp, [(0, 0), (10, 0), (10, 10), (0, 10)], layer="A区")
        _add_closed_rect(msp, [(0, 0), (20, 0), (20, 20), (0, 20)], layer="B区")

    r = compute_polygons(_snap(dxf_factory, setup), layer="a区")
    assert len(r.items) == 1 and r.items[0].layer == "A区"


def test_unit_unknown_rejected(dxf_factory):
    def setup(doc):
        pl = doc.modelspace().add_polyline2d([(0, 0), (10, 0), (10, 10), (0, 10)])
        pl.close(True)

    snap = load_drawing(dxf_factory(name="r12p.dxf", dxfversion="R12",
                                    insunits=None, setup=setup))
    with pytest.raises(CadCalcError) as ei:
        compute_polygons(snap)
    assert ei.value.code == "UNIT_UNKNOWN"


def test_unit_explicit_overrides(dxf_factory):
    def setup(doc):
        _add_closed_rect(doc.modelspace(), [(0, 0), (100, 0), (100, 100), (0, 100)])

    r = compute_polygons(_snap(dxf_factory, setup), unit="cm")
    assert r.unit.value == "cm"
    assert r.items[0].area_m2 == pytest.approx(1.0, rel=1e-12)  # 100cm×100cm


def test_effective_params_snapshot(dxf_factory):
    """决策点 6：结果必须携带生效参数快照。"""

    def setup(doc):
        _add_closed_rect(doc.modelspace(), [(0, 0), (10, 0), (10, 10), (0, 10)])

    r = compute_polygons(_snap(dxf_factory, setup), tolerance=0.02, holes_mode="none")
    ep = r.effective_params
    assert ep.unit == "mm" and ep.mode == "polygons"
    assert ep.tolerance == 0.02 and ep.holes_mode == "none"
    assert ep.truncated is False and ep.scope_partial is False


def test_3d_polyline_goes_to_errors_not_crash(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        pl = msp.add_polyline3d([(0, 0, 0), (100, 0, 10), (100, 100, 0)])
        pl.close(True)

    r = compute_polygons(_snap(dxf_factory, setup))
    assert r.errors and r.errors[0].code == "UNSUPPORTED_3D"
    assert not r.items

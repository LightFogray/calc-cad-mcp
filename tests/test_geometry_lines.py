"""compute_line_stats 测试：解析式长度精确断言、分组、min_len_filter、闭合排除口径。"""

import math

import pytest

from cad_calc.adapters import load_drawing
from cad_calc.core.errors import CadCalcError
from cad_calc.geometry import compute_line_stats


def _snap(dxf_factory, setup):
    return load_drawing(dxf_factory(setup=setup))


def _populate(doc):
    msp = doc.modelspace()
    doc.layers.add("管线", color=1)
    doc.layers.add("杂项", color=2)
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "管线"})       # 100mm
    msp.add_line((0, 0), (30, 40), dxfattribs={"layer": "管线"})       # 50mm
    msp.add_arc((0, 0), 20, 0, 90, dxfattribs={"layer": "杂项"})       # 10π mm
    msp.add_lwpolyline([(0, 0, 1.0), (1000, 0)], format="xyb",
                       dxfattribs={"layer": "管线"})                   # 开口含弧：500π mm
    msp.add_lwpolyline([(0, 0), (200, 0), (200, 100)],
                       close=True, dxfattribs={"layer": "管线"})       # 闭合：默认排除
    return doc


def test_lengths_analytic_exact(dxf_factory):
    r = compute_line_stats(_snap(dxf_factory, _populate))
    g = {i.group_key["layer"]: i for i in r.items}
    assert g["管线"].total_length_m == pytest.approx((100 + 50 + 500 * math.pi) / 1000,
                                                     rel=1e-12)
    assert g["管线"].segment_count == 3
    assert g["杂项"].total_length_m == pytest.approx(20 * math.pi / 2 / 1000, rel=1e-12)
    assert all(i.exact is True for i in r.items)  # 全解析式，无离散


def test_closed_polylines_excluded_by_default(dxf_factory):
    r = compute_line_stats(_snap(dxf_factory, _populate))
    g = {i.group_key["layer"]: i for i in r.items}
    assert g["管线"].excluded_closed_count == 1
    assert r.summary["excluded_closed_polylines"] == 1
    assert g["管线"].segment_count == 3  # 闭合那条没进长度


def test_closed_polylines_included_when_enabled(dxf_factory):
    r = compute_line_stats(_snap(dxf_factory, _populate), include_closed_polylines=True)
    g = {i.group_key["layer"]: i for i in r.items}
    assert g["管线"].segment_count == 4
    # 闭合三角形周长 200+100+hypot(200,100)
    tri = 200 + 100 + math.hypot(200, 100)
    assert g["管线"].total_length_m == pytest.approx(
        (100 + 50 + 500 * math.pi + tri) / 1000, rel=1e-12)


def test_min_len_filter_drawing_units(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "A"})
        msp.add_line((0, 0), (0.3, 0), dxfattribs={"layer": "A"})  # 0.3mm 碎线

    r = compute_line_stats(_snap(dxf_factory, setup), min_len_filter=0.5)
    g = r.items[0]
    assert g.segment_count == 1
    assert g.min_len_filtered_count == 1
    assert g.total_length_m == pytest.approx(0.1, rel=1e-12)  # 只剩 100mm
    assert r.summary["min_len_filtered_total"] == 1
    # 决策点 5：阈值单位回显（图纸原始单位，不换算）
    assert r.summary["threshold_unit"] == "drawing_units(mm)"
    assert r.effective_params.threshold_unit == "drawing_units(mm)"
    assert r.effective_params.min_len_filter == 0.5


def test_min_len_filter_requires_known_unit(dxf_factory):
    def setup(doc):
        doc.modelspace().add_line((0, 0), (100, 0))

    snap = load_drawing(dxf_factory(name="r12l.dxf", dxfversion="R12",
                                    insunits=None, setup=setup))
    with pytest.raises(CadCalcError) as ei:
        compute_line_stats(snap, min_len_filter=0.5)
    assert ei.value.code == "UNIT_UNKNOWN"


def test_unit_unknown_rejected(dxf_factory):
    snap = load_drawing(dxf_factory(
        name="r12l2.dxf", dxfversion="R12", insunits=None,
        setup=lambda doc: doc.modelspace().add_line((0, 0), (1, 1))))
    with pytest.raises(CadCalcError) as ei:
        compute_line_stats(snap)
    assert ei.value.code == "UNIT_UNKNOWN"


def test_group_by_linetype_and_color(dxf_factory):
    r = compute_line_stats(_snap(dxf_factory, _populate), group_by="color")
    keys = {i.group_key["color"] for i in r.items}
    assert keys == {"256"}  # 实体颜色为 BYLAYER(256)，按实体色分组如实呈现
    r2 = compute_line_stats(_snap(dxf_factory, _populate), group_by="linetype")
    assert all(i.exact for i in r2.items)


def test_bad_group_by_rejected(dxf_factory):
    with pytest.raises(ValueError):
        compute_line_stats(_snap(dxf_factory, _populate), group_by="style")


def test_shared_closed_predicate_single_implementation():
    """决策点 4：闭合判定与 compute_polygons 共用同一函数。"""
    from cad_calc.geometry import is_closed_polyline
    from cad_calc.geometry.polygons import is_closed_polyline as impl

    assert is_closed_polyline is impl

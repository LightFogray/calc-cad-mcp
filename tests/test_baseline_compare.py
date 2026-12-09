"""基准比对逻辑测试：用手工闭式值（非调用 compute 生成）验证比对、分桶与判定。"""

import math
import sys
from pathlib import Path

import ezdxf
import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from compare_baseline import run_compare  # noqa: E402

from cad_calc.adapters import load_drawing  # noqa: E402


def _make_drawing(tmp_path):
    """矩形 100×50 + 半圆（bulge=1, D=1000）+ 线 100 + 弧 r=20 90°。单位 mm。"""

    def setup(doc):
        msp = doc.modelspace()
        msp.add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)],
                           close=True, dxfattribs={"layer": "A"})
        msp.add_lwpolyline([(0, 0, 1.0), (1000, 0, 0.0)], format="xyb",
                           close=True, dxfattribs={"layer": "A"})
        msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "B"})
        msp.add_arc((300, 300), 20, 0, 90)

    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    setup(doc)
    p = tmp_path / "bench.dxf"
    doc.saveas(p)
    return p


def _handles(dxf_path):
    snap = load_drawing(dxf_path)
    out = {}
    for r in snap.entities:
        out.setdefault(r.entity_type, []).append(r.handle)
    return out, snap


def _baseline_rows(handles, *, rect_area=0.005, semi_area=None, line_len=0.1,
                   arc_len=None):
    semi = semi_area if semi_area is not None else math.pi * 0.5 ** 2 / 2
    arc = arc_len if arc_len is not None else 20 * math.pi / 2 / 1000
    return [
        {"handle": handles["LWPOLYLINE"][0], "entity_type": "LWPOLYLINE",
         "metric": "area", "value": rect_area, "unit": "m"},
        {"handle": handles["LWPOLYLINE"][1], "entity_type": "LWPOLYLINE",
         "metric": "area", "value": semi, "unit": "m"},
        {"handle": handles["LINE"][0], "entity_type": "LINE",
         "metric": "length", "value": line_len, "unit": "m"},
        {"handle": handles["ARC"][0], "entity_type": "ARC",
         "metric": "length", "value": arc, "unit": "m"},
    ]


def test_compare_all_pass_with_analytic_baseline(tmp_path):
    p = _make_drawing(tmp_path)
    handles, _ = _handles(p)
    report = run_compare(_baseline_rows(handles), p, tolerance=0.01)
    by = {(r.handle, r.metric): r for r in report.rows}
    assert report.passed is True
    # 分桶断言：矩形面积 exact；半圆面积 arc；ARC 长度 arc（含弧实体禁入 exact 桶）
    assert by[(handles["LWPOLYLINE"][0], "area")].bucket == "exact"
    assert by[(handles["LWPOLYLINE"][1], "area")].bucket == "arc"
    assert by[(handles["ARC"][0], "length")].bucket == "arc"
    assert by[(handles["LINE"][0], "length")].bucket == "exact"
    # 含弧行成组字段齐全
    semi_row = by[(handles["LWPOLYLINE"][1], "area")]
    assert semi_row.sagitta_tolerance == pytest.approx(0.01)
    assert semi_row.segments >= 8
    assert semi_row.theoretical_bound > 0
    assert semi_row.rel_err <= 1e-4
    # 精确层真的精确
    assert by[(handles["LINE"][0], "length")].rel_err <= 1e-12


def test_compare_fails_on_wrong_baseline(tmp_path):
    p = _make_drawing(tmp_path)
    handles, _ = _handles(p)
    report = run_compare(_baseline_rows(handles, rect_area=0.006), p)
    assert report.passed is False
    row = next(r for r in report.rows if r.metric == "area" and r.bucket == "exact")
    assert row.status == "fail"


def test_arc_within_threshold_but_unexplainable_flagged(tmp_path):
    """误差在 1e-4 内但超过自报理论上界 → unexplained_error（不允许谎报容差）。"""
    p = _make_drawing(tmp_path)
    handles, _ = _handles(p)
    exact_semi = math.pi * 0.5 ** 2 / 2
    # 抬高 ~2e-4 相对误差：在 1e-4 之外会直接 fail；这里构造"过阈值但超上界"的夹缝：
    # 用极小容差（上界极小）+ 1e-4 内的扰动
    report = run_compare(
        _baseline_rows(handles, semi_area=exact_semi * (1 + 5e-5)),
        p, tolerance=1e-6,  # 上界 ~1e-10 m²，5e-5 相对扰动≈2e-8 m² 必然超上界
    )
    semi_row = next(r for r in report.rows
                    if r.metric == "area" and r.bucket == "arc")
    assert semi_row.rel_err <= 1e-4  # 在含弧阈值内
    assert semi_row.status == "unexplained_error"
    assert report.passed is False


def test_missing_handle_reported(tmp_path):
    p = _make_drawing(tmp_path)
    rows = _baseline_rows({"LWPOLYLINE": ["DEAD", "BEEF"], "LINE": ["0"], "ARC": ["0"]})
    report = run_compare(rows, p)
    assert report.passed is False
    assert set(report.missing_handles) >= {"DEAD", "BEEF"}


def test_unit_column_converts(tmp_path):
    """baseline 以 mm 记录时自动换算（COM 模式产出为图纸单位）。"""
    p = _make_drawing(tmp_path)
    handles, _ = _handles(p)
    rows = _baseline_rows(handles)
    for r in rows:
        r["unit"] = "mm"
        r["value"] = r["value"] * (1e6 if r["metric"] == "area" else 1e3)
    report = run_compare(rows, p)
    assert report.passed is True

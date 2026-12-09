"""变异注入（作用域/口径）：候选内环、截断、闭合线排除计数。"""

import ezdxf

from cad_calc.adapters import load_drawing
from cad_calc.geometry import compute_line_stats, compute_polygons
from cad_calc.geometry.polygons import is_closed_polyline
from cad_calc.tools._envelope import run_tool
from cad_calc.tools.compute import _compute_geometry


def _scene(tmp_path, name, setup):
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    setup(doc.modelspace())
    p = tmp_path / f"{name}.dxf"
    doc.saveas(p)
    return str(p)


def test_mutate_add_inner_ring_triggers_candidate_warning(tmp_path):
    """注入：在外环内部加一个小环 → holes_mode=none 必须警告候选内环。"""

    def setup(msp):
        msp.add_lwpolyline([(0, 0), (200, 0), (200, 200), (0, 200)],
                           close=True, dxfattribs={"layer": "G"})
        msp.add_lwpolyline([(50, 50), (150, 50), (150, 150), (50, 150)],
                           close=True, dxfattribs={"layer": "G"})  # 注入

    path = _scene(tmp_path, "inner", setup)
    r = compute_polygons(load_drawing(path), holes_mode="none")
    assert r.summary["candidate_holes_detected"] == 1
    assert any("候选内环" in w and "可能偏大" in w for w in r.warnings)
    outer = max(r.items, key=lambda i: i.area_m2)
    assert outer.area_m2 == 0.04  # 未扣除


def test_mutate_truncation_top_level_and_partial(tmp_path):
    def setup(msp):
        for i in range(60):
            msp.add_line((i * 10, 0), (i * 10 + 50, 0), dxfattribs={"layer": "G"})

    path = _scene(tmp_path, "many", setup)
    import os
    old = os.environ.get("CAD_CALC_MAX_ENTITIES")
    os.environ["CAD_CALC_MAX_ENTITIES"] = "10"
    try:
        resp = run_tool(_compute_geometry, path, mode="length")
    finally:
        if old is None:
            os.environ.pop("CAD_CALC_MAX_ENTITIES", None)
        else:
            os.environ["CAD_CALC_MAX_ENTITIES"] = old
    assert resp["ok"] is True
    assert resp["truncated"] is True            # 信封顶层
    assert resp["data"]["scope"]["partial"] is True
    assert all(i["partial"] is True for i in resp["data"]["items"])  # 聚合带 partial
    assert any("截断" in w for w in resp["warnings"])


def test_mutate_closed_polyline_exclusion_counted(tmp_path):
    """注入：加两条闭合多段线 → line_stats 排除计数 = 2，且与 polygons 共用判定。"""

    def setup(msp):
        msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "G"})
        msp.add_lwpolyline([(0, 0), (50, 0), (50, 30)],
                           close=True, dxfattribs={"layer": "G"})  # 注入 ×1
        msp.add_lwpolyline([(100, 100), (150, 100), (150, 130)],
                           close=True, dxfattribs={"layer": "G"})  # 注入 ×2
        msp.add_lwpolyline([(200, 0), (260, 0), (260, 40)],
                           close=False, dxfattribs={"layer": "G"})  # 开口：应计入

    path = _scene(tmp_path, "closed", setup)
    snap = load_drawing(path)
    r = compute_line_stats(snap)
    assert r.summary["excluded_closed_polylines"] == 2
    assert r.items[0].segment_count == 2  # LINE + 开口多段线
    assert r.items[0].excluded_closed_count == 2
    # 共用判定：对每个多段线实体，两条路径对"闭合"的回答一致
    from cad_calc.geometry import is_closed_polyline as shared_pred
    for rec in snap.entities:
        if rec.entity_type == "LWPOLYLINE":
            assert (shared_pred(rec) is not None)
            assert bool(shared_pred(rec)) == bool(rec.closed)
    assert is_closed_polyline is shared_pred

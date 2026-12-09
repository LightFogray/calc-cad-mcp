"""Step 3 专项：截断传播、中断、xref 作用域在计算结果上的表现（P0-1 硬约束回归）。"""

from cad_calc.adapters import load_drawing
from cad_calc.geometry import compute_line_stats, compute_polygons
from conftest import populate_basic


def _lines(doc):
    msp = doc.modelspace()
    doc.layers.add("A", color=1)
    for i in range(8):
        msp.add_line((i * 100, 0), (i * 100 + 50, 0), dxfattribs={"layer": "A"})


def test_truncated_compute_marks_partial_everywhere(dxf_factory, monkeypatch):
    monkeypatch.setenv("CAD_CALC_MAX_ENTITIES", "7")  # 6 被内置箭头块占用 → 读到 1 条后截断
    snap = load_drawing(dxf_factory(setup=_lines))
    assert snap.truncated is True

    r = compute_line_stats(snap)
    assert r.scope.truncated is True
    assert r.scope.partial is True
    assert r.effective_params.truncated is True
    assert r.effective_params.scope_partial is True
    assert r.items, "部分小计仍应输出（已读取部分）"
    assert all(i.partial is True for i in r.items)  # 无标记的聚合根本构造不出来
    assert any("截断" in w for w in r.warnings)


def test_truncated_polygon_items_remain_per_entity_valid(dxf_factory, monkeypatch):
    """截断快照上：单实体面积仍有效；但不产生任何全称总量结论。"""

    def setup(doc):
        msp = doc.modelspace()
        msp.add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)],
                           close=True, dxfattribs={"layer": "A"})
        msp.add_lwpolyline([(1000, 0), (1100, 0), (1100, 50), (1000, 50)],
                           close=True, dxfattribs={"layer": "A"})

    monkeypatch.setenv("CAD_CALC_MAX_ENTITIES", "7")  # 6 被内置箭头块占用 → 读 1 个后截断
    snap = load_drawing(dxf_factory(setup=setup))
    r = compute_polygons(snap)
    assert r.scope.partial is True
    assert len(r.items) == 1  # 读到的那个仍然完整有效
    assert r.items[0].status.value == "valid"  # 单实体结论不受截断影响
    # summary 里只有小计口径，不得出现全称总量字段
    assert "total_area_m2" not in r.summary


def test_xref_scope_declared_in_compute(dxf_factory):
    def setup(doc):
        _lines(doc)
        doc.blocks.new("XR_底图", dxfattribs={"flags": 4, "xref_path": "base.dwg"})

    snap = load_drawing(dxf_factory(setup=setup))
    r = compute_line_stats(snap)
    assert r.scope.xrefs_included is False
    assert r.scope.xrefs_seen == ["XR_底图"]
    assert r.scope.partial is True
    assert "外部参照" in r.scope.note
    assert all(i.partial is True for i in r.items)


def test_interrupted_marks_partial(dxf_factory):
    calls = {"n": 0}

    def stop() -> bool:
        calls["n"] += 1
        return calls["n"] > 2  # 处理 2 个后中断

    snap = load_drawing(dxf_factory(setup=_lines))
    r = compute_line_stats(snap, should_stop=stop)
    assert r.interrupted is True
    assert r.scope.partial is True
    assert r.effective_params.interrupted is True
    assert any("中断" in w for w in r.warnings)
    assert "部分小计" in r.scope.note


def test_compute_on_populate_basic_smoke(dxf_factory):
    """Phase 1 标准场景上的计算冒烟：不炸、口径齐全。"""
    snap = load_drawing(dxf_factory(setup=populate_basic))
    poly = compute_polygons(snap, tolerance=0.01)
    lines = compute_line_stats(snap)
    assert poly.effective_params.unit == "mm"
    assert lines.effective_params.mode == "lines"
    assert poly.drawing_hash == snap.geometry_hash  # 内容级绑定
    assert lines.file_hash == snap.drawing_hash  # 辅助溯源仍在

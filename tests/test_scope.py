"""P0-1 / P1-1 / P1-3 回归测试：截断传播、CalcScope 强制、绑定哈希语义。"""

import pytest
from pydantic import ValidationError

from cad_calc.adapters import load_drawing
from cad_calc.core.models import (
    BlockCountItem,
    CalcResult,
    CalcScope,
    EffectiveParams,
    HashMode,
    LengthUnit,
    LineStatsItem,
    PolygonCalcItem,
    PolylineStatus,
)
from cad_calc.core.scope import build_calc_scope
from cad_calc.core.summary import build_inspect_summary
from conftest import populate_basic


def _result(**scope_kw):
    kw = dict(
        drawing_hash="a" * 64,
        unit=LengthUnit.MM,
        unit_source="explicit_param",
        mode="lines",
        scope=CalcScope(**scope_kw),
        effective_params=EffectiveParams(unit="mm", unit_source="explicit_param",
                                         mode="lines"),
    )
    return kw


# ── P0-1：截断状态传播 ──────────────────────────────


def test_truncated_flag_from_budget(dxf_factory, monkeypatch):
    monkeypatch.setenv("CAD_CALC_MAX_ENTITies".upper(), "3")  # 防拼写笔误的显式大写
    snap = load_drawing(dxf_factory(setup=populate_basic))
    assert snap.truncated is True
    assert any("截断" in w for w in snap.warnings)


def test_not_truncated_by_default(dxf_factory):
    snap = load_drawing(dxf_factory(setup=populate_basic))
    assert snap.truncated is False


def test_inspect_summary_carries_scope_and_bound_hash(dxf_factory):
    data = build_inspect_summary(load_drawing(dxf_factory(setup=populate_basic)))
    assert data["truncated"] is False
    assert data["scope"]["xrefs_included"] is False
    assert data["scope"]["partial"] is False
    assert data["bound_hash_mode"] == "geometry"
    assert data["bound_hash"] == data["geometry_hash"]


# ── P0-1：模型层硬约束（校验器） ────────────────────


def test_calcresult_rejects_unflagged_partial_aggregate():
    with pytest.raises(ValidationError, match="partial=True"):
        CalcResult(
            **_result(partial=True, truncated=True),
            items=[LineStatsItem(group_key={"layer": "A"},
                                 total_length_m=1.0, segment_count=1)],
        )


def test_calcresult_rejects_unflagged_partial_block_count():
    with pytest.raises(ValidationError, match="partial=True"):
        CalcResult(
            **_result(partial=True),
            items=[BlockCountItem(block_name="阀门", reference_count=3)],
        )


def test_calcresult_accepts_flagged_partial_aggregates():
    r = CalcResult(
        **_result(partial=True, truncated=True),
        items=[
            LineStatsItem(group_key={"layer": "A"}, total_length_m=1.0,
                          segment_count=1, partial=True),
            BlockCountItem(block_name="阀门", reference_count=3, partial=True),
        ],
    )
    assert all(i.partial for i in r.items if hasattr(i, "partial"))


def test_polygon_per_entity_items_exempt_from_partial_flag():
    """单实体结果（面积条目）不受影响——不完整快照上单个闭合多边形的面积仍然有效。"""
    r = CalcResult(
        **_result(partial=True, truncated=True),
        items=[PolygonCalcItem(handle="AB", layer="A", status=PolylineStatus.VALID,
                               area_m2=1.0, perimeter_m=4.0)],
    )
    assert r.items[0].status is PolylineStatus.VALID


def test_calcresult_scope_is_required():
    with pytest.raises(ValidationError):
        CalcResult(drawing_hash="a" * 64, unit=LengthUnit.MM,
                   unit_source="explicit_param", mode="lines")


# ── P1-1：xref 作用域声明 ───────────────────────────


def test_scope_partial_on_unexpanded_xref(dxf_factory):
    def setup(doc):
        populate_basic(doc)
        doc.blocks.new("XR_底图", dxfattribs={"flags": 4, "xref_path": "base.dwg"})

    snap = load_drawing(dxf_factory(setup=setup))
    scope = build_calc_scope(snap)
    assert scope.partial is True
    assert scope.xrefs_seen == ["XR_底图"]
    assert scope.truncated is False
    assert scope.xrefs_included is False
    assert "外部参照" in scope.note


def test_scope_partial_on_truncation(dxf_factory, monkeypatch):
    monkeypatch.setenv("CAD_CALC_MAX_ENTITIES", "3")
    snap = load_drawing(dxf_factory(setup=populate_basic))
    scope = build_calc_scope(snap)
    assert scope.truncated is True and scope.partial is True


def test_scope_model_space_only_semantics(dxf_factory):
    snap = load_drawing(dxf_factory(setup=populate_basic))
    assert build_calc_scope(snap, space="model").model_space_only is True
    assert build_calc_scope(snap, space="both").model_space_only is False


# ── P1-3：绑定哈希语义 ──────────────────────────────


def test_bound_hash_prefers_geometry(dxf_factory):
    snap = load_drawing(dxf_factory(setup=populate_basic))
    h, mode = snap.bound_hash()
    assert h == snap.geometry_hash
    assert mode is HashMode.GEOMETRY


def test_bound_hash_falls_back_to_file_hash(dxf_factory):
    snap = load_drawing(dxf_factory(setup=populate_basic))
    stripped = snap.model_copy(update={"geometry_hash": None})
    h, mode = stripped.bound_hash()
    assert h == stripped.drawing_hash
    assert mode is HashMode.FILE_CONTENT

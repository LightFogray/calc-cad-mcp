"""geometry/polygons.py — compute_polygons：确定性多边形面积/周长/质心（纯函数）。

- 输入 DrawingSnapshot，不读文件、不访问 COM、无副作用；
- 面积仅对 VALID 状态输出；未闭合（not_closed）绝不连接首尾；
- 长度/圆面积为解析式（exact）；含弧多边形面积离散近似（approx + 容差 + 理论上界）；
- holes_mode：none（默认，仅检测候选并警告）| auto（奇偶嵌套规则扣除，输出每个孔扣除量）。
"""

from __future__ import annotations

import math
from typing import Callable

from shapely.geometry import LineString, Polygon
from shapely.validation import explain_validity

from ..core.models import (
    DrawingSnapshot,
    EffectiveParams,
    LengthUnit,
    Point3,
    PolygonCalcItem,
    PolylineGeom,
    PolylineStatus,
)
from ..core.units import to_meters, to_sq_meters
from . import pure
from ._common import (
    Batch,
    Timed,
    assemble_result,
    layer_matches,
    normalize_layers,
    resolve_compute_unit,
)

ProgressCb = Callable[[int, int], None]
StopCheck = Callable[[], bool]

_POLYLINE_TYPES = {"LWPOLYLINE", "POLYLINE"}


def is_closed_polyline(rec) -> bool | None:
    """闭合判定唯一实现：polygons 与 lines 共用，禁止两套判定（决策点 4）。"""
    if rec.entity_type not in _POLYLINE_TYPES:
        return None
    return bool(rec.closed)


def _poly_arrays(geom: PolylineGeom):
    pts = [(v.point.x, v.point.y) for v in geom.vertices]
    bulges = [v.bulge for v in geom.vertices]
    return pts, bulges


def _bbox_diag(pts) -> float:
    if not pts:
        return 0.0
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return math.hypot(max(xs) - min(xs), max(ys) - min(ys))


def _duplicate_indices(pts, closed: bool, eps: float) -> list[int]:
    n = len(pts)
    out: list[int] = []
    last = n if closed else n - 1
    for i in range(last):
        j = (i + 1) % n
        if math.hypot(pts[j][0] - pts[i][0], pts[j][1] - pts[i][1]) <= eps:
            out.append(i)
    return out


def _discretize_all(pts, bulges, closed: bool, tolerance: float):
    """含弧多段线 → 离散折线点。返回 (折线点, 弧段数, 实际容差列表, 误差上界[图纸²])。"""
    n = len(pts)
    out = [pts[0]]
    seg_count = 0
    achieved: list[float] = []
    error_bound = 0.0
    last = n if closed else n - 1
    for i in range(last):
        j = (i + 1) % n
        b = bulges[i]
        if b == 0.0:
            out.append(pts[j])
            continue
        arc_pts, nseg, tol_actual = pure.discretize_arc(
            pts[i][0], pts[i][1], pts[j][0], pts[j][1], b, tolerance
        )
        seg_count += nseg
        achieved.append(tol_actual)
        out.extend(arc_pts)
        p = pure.arc_params(pts[i][0], pts[i][1], pts[j][0], pts[j][1], b)
        error_bound += pure.circular_segment_area_sum(p.radius, abs(p.sweep), nseg)
    return out, seg_count, max(achieved) if achieved else tolerance, error_bound


def _one_polygon(rec, tolerance: float) -> tuple[PolygonCalcItem, object | None]:
    """单个多边形实体的确定性计算。返回 (item, shapely多边形[仅 VALID 且面积>0])。"""
    geom = rec.geometry
    assert isinstance(geom, PolylineGeom)
    pts, bulges = _poly_arrays(geom)
    n = len(pts)
    closed = bool(rec.closed)
    diag = _bbox_diag(pts)
    eps = 1e-9 * max(1.0, diag)
    defects: list[str] = []
    item_kwargs = dict(
        handle=rec.handle,
        layer=rec.layer,
        entity_type=rec.entity_type,
        closed=closed,
        warnings=list(rec.warnings),
    )

    def _finish(status, *, area=None, perimeter=None, centroid=None,
                is_valid=None, is_simple=None, reason=None, dup=None,
                approx=False, approx_tol=None, approx_seg=None, bound=None):
        return PolygonCalcItem(
            status=status,
            area_m2=area,
            perimeter_m=perimeter,
            centroid=centroid,
            is_valid=is_valid,
            is_simple=is_simple,
            self_intersection_reason=reason,
            defects=defects,
            duplicate_point_indices=dup or [],
            approx=approx,
            approx_tolerance=approx_tol,
            approx_segments=approx_seg,
            approx_area_error_bound_m2=bound,
            **item_kwargs,
        ), None

    # 1) 未闭合：绝不连接首尾，面积/周长/质心一律 None
    if not closed:
        defects.append("not_closed")
        dup = _duplicate_indices(pts, False, eps)
        if dup:
            defects.append("duplicate_points")
        return _finish(PolylineStatus.NOT_CLOSED, dup=dup,
                       is_valid=None, is_simple=None)

    # 2/3) 单点 / 两点退化（两点含弧不退化——弧+弦构成合法图形，如半圆）
    if n == 0:
        defects.append("no_vertices")
        return _finish(PolylineStatus.DEGENERATE)
    if n == 1:
        defects.append("single_vertex")
        return _finish(PolylineStatus.DEGENERATE_SINGLE_VERTEX)
    if n == 2 and not geom.has_arcs:
        defects.append("two_vertices")
        return _finish(PolylineStatus.DEGENERATE_TWO_VERTICES)

    # 4) 重复点（含闭合回绕 last==first）
    dup = _duplicate_indices(pts, True, eps)
    if dup:
        defects.append("duplicate_points")
        perimeter = pure.polyline_length(pts, bulges, True)
        return _finish(
            PolylineStatus.DUPLICATE_POINTS,
            perimeter=perimeter,
            is_valid=False, is_simple=False, reason="存在重复顶点（相邻坐标重合）",
            dup=dup,
        )

    # 5) 离散化（仅含弧时）与 shapely 判定；退化（零面积）优先于自交归类
    approx = geom.has_arcs
    if approx:
        ring_pts, seg_count, tol_actual, bound_du2 = _discretize_all(pts, bulges, True, tolerance)
    else:
        ring_pts, seg_count, tol_actual, bound_du2 = pts, 0, None, 0.0

    ring = LineString(ring_pts + [ring_pts[0]])
    is_simple = bool(ring.is_simple)
    poly = Polygon(ring_pts)
    is_valid = bool(poly.is_valid)
    perimeter = pure.polyline_length(pts, bulges, True)  # 解析式，含弧精确
    area_du2 = float(poly.area)

    def _approx_fields():
        if not approx:
            return dict(approx=False)
        return dict(
            approx=True,
            approx_tolerance=tol_actual,
            approx_segments=seg_count,
            approx_area_error_bound_m2=bound_du2,  # 图纸单位²，出口统一换算
        )

    eps_area = 1e-12 * max(1.0, diag * diag)

    if not is_simple or not is_valid:
        # 非简单环：鞋带面积可能正负抵消（蝴蝶结两瓣互消），不能据其判零面积。
        # 用 buffer(0) 清理后的"实际覆盖面积"区分：≈0 → 共线塌缩退化；>0 → 真自交。
        try:
            cleaned_area = float(poly.buffer(0).area)
        except Exception:
            cleaned_area = abs(area_du2)
        if cleaned_area <= eps_area:
            defects.append("zero_area")
            if not is_simple:
                defects.append("self_intersecting")  # 共线回折边同时触发，如实列出
            return _finish(PolylineStatus.DEGENERATE,
                           perimeter=perimeter, is_valid=is_valid, is_simple=is_simple)
        defects.append("self_intersecting")
        reason = explain_validity(poly) or "边界自交"
        item = PolygonCalcItem(
            status=PolylineStatus.SELF_INTERSECTING,
            area_m2=None, perimeter_m=perimeter, centroid=None,
            is_valid=is_valid, is_simple=is_simple,
            self_intersection_reason=reason,
            defects=defects,
            **_approx_fields(),
            **item_kwargs,
        )
        return item, None

    if area_du2 <= eps_area:
        defects.append("zero_area")
        return _finish(PolylineStatus.DEGENERATE,
                       perimeter=perimeter, is_valid=is_valid, is_simple=is_simple)

    c = poly.centroid
    item = PolygonCalcItem(
        status=PolylineStatus.VALID,
        area_m2=area_du2,
        perimeter_m=perimeter,
        centroid=Point3(x=c.x, y=c.y, z=0.0),
        is_valid=is_valid,
        is_simple=is_simple,
        defects=defects,
        **_approx_fields(),
        **item_kwargs,
    )
    return item, poly


def _one_circle(rec) -> PolygonCalcItem:
    g = rec.geometry
    r = float(g.radius)
    return PolygonCalcItem(
        handle=rec.handle,
        layer=rec.layer,
        entity_type="CIRCLE",
        status=PolylineStatus.VALID,
        closed=True,
        area_m2=pure.circle_area(r),  # 出口换算 m²
        perimeter_m=pure.circle_perimeter(r),
        centroid=Point3(x=g.center.x, y=g.center.y, z=0.0),
        is_valid=True,
        is_simple=True,
        approx=False,  # 解析式，精确层
        warnings=list(rec.warnings),
    )


def _detect_holes(items, polys, holes_mode: str):
    """嵌套包含检测（纯几何 within，不依赖顶点顺序/线段方向——决策点 2）。

    返回 (候选内环 handle 列表, 扣除说明列表)。items 为 PolygonCalcItem 列表，
    polys 为 handle→shape 映射；depth 奇偶决定孔/岛，扣除量按"有效贡献"递归计算。
    """
    handles = [it.handle for it in items]
    parent_of: dict[str, str | None] = {h: None for h in handles}
    # 直接父容器 = 包含自己的最小面积多边形
    for a in handles:
        for b in handles:
            if a == b:
                continue
            try:
                if polys[b].within(polys[a]):
                    if parent_of[b] is None or polys[a].area < polys[parent_of[b]].area:
                        parent_of[b] = a
            except Exception:
                continue

    def depth(h: str, guard: set[str] = frozenset()) -> int:
        p = parent_of.get(h)
        if p is None or p in guard:
            return 0
        return 1 + depth(p, guard | {h})

    def effective(h: str, guard: set[str] = frozenset()) -> float:
        """奇偶规则有效贡献：本面积 − Σ(直接子孔的有效贡献)。"""
        area = polys[h].area
        for c, p in parent_of.items():
            if p == h and c not in guard:
                area -= effective(c, guard | {h})
        return max(area, 0.0)

    candidates = [h for h in handles if depth(h) >= 1]
    deductions: list[dict] = []
    candidate_pairs = [(parent_of[h], h) for h in candidates if parent_of.get(h)]
    if holes_mode == "auto":
        by_handle = {it.handle: it for it in items}
        for h in candidates:
            parent = parent_of[h]
            if parent is None or parent not in by_handle:
                continue
            if depth(h) % 2 == 1:  # 奇数深度 = 孔
                gross = polys[h].area
                net = effective(h)
                deductions.append({
                    "handle": h,
                    "parent_handle": parent,
                    "gross_area_m2": gross,  # 出口统一换算
                    "deducted_area_m2": net,
                    "depth": depth(h),
                })
        # 应用扣除（对父项面积做减法，逐孔记录）
        for d in deductions:
            parent_item = by_handle[d["parent_handle"]]
            parent_item.area_m2 = float(parent_item.area_m2) - float(d["deducted_area_m2"])
            parent_item.holes.append({
                "handle": d["handle"],
                "area_m2": float(d["deducted_area_m2"]),
            })
    return candidate_pairs, deductions


def evaluate_polygon(rec, tolerance: float = 0.01):
    """公开的单实体多边形判定（GEO-001/002 复用，与 compute_polygons 同一实现）。"""
    return _one_polygon(rec, tolerance)


def detect_holes(items, polys, holes_mode: str):
    """公开的候选内环检测（GEO-002 复用）。

    返回 (候选内环 (外环handle, 内环handle) 列表, auto 模式扣除明细)。
    """
    return _detect_holes(items, polys, holes_mode)


def compute_polygons(
    snapshot: DrawingSnapshot,
    layer: str | list[str] | None = None,
    unit: str | LengthUnit | None = None,
    tolerance: float = 0.01,
    holes_mode: str = "none",
    progress_cb: ProgressCb | None = None,
    should_stop: StopCheck | None = None,
) -> "CalcResult":  # noqa: F821 - 前向引用 core.models.CalcResult
    """闭合多边形面积/周长/质心（确定性，纯函数）。

    - tolerance：sagitta 容差，图纸原始单位（仅影响含弧多边形面积的离散精度）；
    - 周长恒为解析式（含弧精确，不受 tolerance 影响）；
    - 面积/质心仅 status=valid 输出；not_closed/self_intersecting/duplicate_points/
      degenerate_* 各自独立状态码。
    """
    if holes_mode not in ("none", "auto"):
        raise ValueError("holes_mode 仅接受 none/auto")
    if tolerance <= 0:
        raise ValueError("tolerance 必须为正数（图纸原始单位）")

    u, u_source = resolve_compute_unit(snapshot, unit, required=True)
    assert u is not None
    wanted = normalize_layers(layer)

    with Timed() as t:
        candidates = [
            r for r in snapshot.entities
            if r.entity_type in ("LWPOLYLINE", "POLYLINE", "CIRCLE")
            and layer_matches(r.layer, wanted)
        ]
        batch = Batch(len(candidates), progress_cb, should_stop)
        items: list[PolygonCalcItem] = []
        polys: dict[str, object] = {}
        for rec in candidates:
            if not batch.step(rec.handle):
                break
            try:
                if rec.entity_type == "CIRCLE":
                    item = _one_circle(rec)
                    items.append(item)
                else:
                    geom = rec.geometry
                    if geom is None:
                        batch.fail(rec.handle, "NO_GEOMETRY", "实体无几何数据，跳过")
                        continue
                    if getattr(geom, "mode", "2d") == "3d":
                        batch.fail(rec.handle, "UNSUPPORTED_3D",
                                   "3D POLYLINE 不支持平面面积计算")
                        continue
                    item, poly = _one_polygon(rec, tolerance)
                    items.append(item)
                    if poly is not None and poly.area > 0:
                        polys[rec.handle] = poly
            except Exception as exc:
                batch.fail(rec.handle, "CALC_FAILED", f"{type(exc).__name__}: {exc}")

        # 孔洞（仅对 valid 且面积>0 的多边形做纯几何包含判定）
        candidate_pairs, deductions = _detect_holes(items, polys, holes_mode)
        candidate_count = len(candidate_pairs)

        # 出口一次性单位换算（面积→m²、周长/质心坐标→m、误差上界→m²）
        for it in items:
            if it.area_m2 is not None:
                it.area_m2 = to_sq_meters(it.area_m2, u)
            if it.perimeter_m is not None:
                it.perimeter_m = to_meters(it.perimeter_m, u)
            if it.centroid is not None:
                it.centroid = Point3(x=to_meters(it.centroid.x, u),
                                     y=to_meters(it.centroid.y, u), z=0.0)
            if it.approx_area_error_bound_m2 is not None:
                it.approx_area_error_bound_m2 = to_sq_meters(it.approx_area_error_bound_m2, u)
            for h in it.holes:
                h["area_m2"] = to_sq_meters(h["area_m2"], u)

        space = "paper" if snapshot.entities and all(
            r.paper_space for r in snapshot.entities
        ) else ("both" if any(r.paper_space for r in snapshot.entities) else "model")

        warnings: list[str] = []
        if holes_mode == "none" and candidate_count:
            warnings.append(
                f"检测到 {candidate_count} 个候选内环（孔）：holes_mode=none 未扣除，"
                "面积合计可能偏大；如需扣除请显式传 holes_mode=auto。"
            )
        summary = {
            "holes_mode": holes_mode,
            "candidate_holes_detected": candidate_count,
            "holes_deducted": len(deductions),
            "valid_count": sum(1 for i in items if i.status is PolylineStatus.VALID),
            "defect_count": sum(1 for i in items if i.status is not PolylineStatus.VALID),
        }
        params = EffectiveParams(
            unit=u.value, unit_source=u_source, mode="polygons",
            layer=wanted, holes_mode=holes_mode,  # type: ignore[arg-type]
            tolerance=tolerance,
        )
        result = assemble_result(
            snapshot=snapshot, mode="polygons", unit=u, unit_source=u_source,
            space=space, items=items, batch=batch,
            duration_ms=getattr(t, "ms", 0.0), params=params,
            extra_warnings=warnings,
        )
        result.summary = summary  # type: ignore[assignment]
        return result

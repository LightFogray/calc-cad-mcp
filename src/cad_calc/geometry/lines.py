"""geometry/lines.py — compute_line_stats：确定性线长统计（纯函数，解析式精确）。

口径（决策点 4）：
- 默认覆盖 LINE / ARC / 未闭合多段线；闭合多段线默认排除（面积口径，周长从
  compute_polygons 获取），include_closed_polylines=True 时计入；
- 长度全部解析式（含弧多段线的弧段为 r·|θ|），无离散近似 → LineStatsItem.exact=True；
- min_len_filter 单位 = 图纸原始单位，不做任何单位换算（决策点 5）；被过滤条数按组回显；
- 闭合判定与 compute_polygons 共用 is_closed_polyline（唯一实现）。
"""

from __future__ import annotations

import math
from typing import Callable

from ..core.models import (
    ArcGeom,
    CircleGeom,
    DrawingSnapshot,
    EffectiveParams,
    LineGeom,
    LineStatsItem,
    PolylineGeom,
)
from ..core.units import to_meters
from . import pure
from ._common import (
    Batch,
    Timed,
    assemble_result,
    layer_matches,
    normalize_layers,
    resolve_compute_unit,
)
from .polygons import is_closed_polyline

ProgressCb = Callable[[int, int], None]
StopCheck = Callable[[], bool]

GROUP_BYS = ("layer", "linetype", "color")


def entity_length_drawing_units(rec) -> float | None:
    """单实体长度（图纸原始单位，解析式精确）。compute 与基准比对共用此唯一实现。"""
    g = rec.geometry
    if g is None:
        return None
    if isinstance(g, LineGeom):
        return math.hypot(g.end.x - g.start.x, g.end.y - g.start.y)
    if isinstance(g, ArcGeom):
        return pure.arc_entity_length(
            g.center.x, g.center.y, g.radius, g.start_angle_deg, g.end_angle_deg
        )
    if isinstance(g, CircleGeom):
        return pure.circle_perimeter(g.radius)
    if isinstance(g, PolylineGeom):
        pts = [(v.point.x, v.point.y) for v in g.vertices]
        bulges = [v.bulge for v in g.vertices]
        return pure.polyline_length(pts, bulges, bool(g.closed))
    return None


def _group_value(rec, group_by: str) -> str:
    if group_by == "layer":
        return rec.layer
    if group_by == "linetype":
        return rec.linetype if rec.linetype not in (None, "BYLAYER") else "(bylayer/none)"
    if group_by == "color":
        c = rec.color
        return str(c) if c is not None else "(none)"
    return rec.layer


def compute_line_stats(
    snapshot: DrawingSnapshot,
    group_by: str = "layer",
    min_len_filter: float | None = None,
    include_closed_polylines: bool = False,
    unit: str | None = None,
    layer: str | list[str] | None = None,
    progress_cb: ProgressCb | None = None,
    should_stop: StopCheck | None = None,
):
    """按组聚合线长（确定性，纯函数）。

    min_len_filter：极短碎线阈值，图纸原始单位（不做单位换算）；
    图纸单位未知时本函数在单位守卫处即拒绝（UNIT_UNKNOWN）。
    """
    if group_by not in GROUP_BYS:
        raise ValueError(f"group_by 仅接受 {GROUP_BYS}，收到 {group_by!r}")
    if min_len_filter is not None and min_len_filter < 0:
        raise ValueError("min_len_filter 必须为非负数（图纸原始单位）")

    u, u_source = resolve_compute_unit(snapshot, unit, required=True)
    wanted = normalize_layers(layer)
    threshold_unit = f"drawing_units({u.value})"

    with Timed() as t:
        excluded_closed_total = 0
        groups: dict[tuple, dict] = {}
        candidates = [
            r for r in snapshot.entities
            if r.entity_type in ("LINE", "ARC", "LWPOLYLINE", "POLYLINE")
            and layer_matches(r.layer, wanted)
        ]
        batch = Batch(len(candidates), progress_cb, should_stop)
        for rec in candidates:
            if not batch.step(rec.handle):
                break
            closed = is_closed_polyline(rec)
            if closed and not include_closed_polylines:
                excluded_closed_total += 1
                gkey = _group_value(rec, group_by)
                groups.setdefault((gkey,), {"len": 0.0, "n": 0, "filt": 0, "excl": 0})
                groups[(gkey,)]["excl"] += 1
                continue
            try:
                length = entity_length_drawing_units(rec)
            except Exception as exc:
                batch.fail(rec.handle, "CALC_FAILED", f"{type(exc).__name__}: {exc}")
                continue
            if length is None:
                batch.fail(rec.handle, "NO_GEOMETRY", f"{rec.entity_type} 无可计算几何")
                continue
            gkey = _group_value(rec, group_by)
            g = groups.setdefault((gkey,), {"len": 0.0, "n": 0, "filt": 0, "excl": 0})
            if min_len_filter is not None and length < min_len_filter:
                g["filt"] += 1
                continue
            g["len"] += length
            g["n"] += 1

        partial = bool(snapshot.truncated) or bool(snapshot.external_refs)
        items = [
            LineStatsItem(
                group_key={group_by: k[0]},
                total_length_m=to_meters(v["len"], u),
                segment_count=v["n"],
                min_len_filtered_count=v["filt"],
                excluded_closed_count=v["excl"],
                exact=True,
                partial=partial,
            )
            for k, v in sorted(groups.items(), key=lambda kv: kv[0][0])
        ]
        space = "paper" if snapshot.entities and all(
            r.paper_space for r in snapshot.entities
        ) else ("both" if any(r.paper_space for r in snapshot.entities) else "model")
        summary = {
            "excluded_closed_polylines": excluded_closed_total,
            "include_closed_polylines": include_closed_polylines,
            "min_len_filter": min_len_filter,
            "min_len_filtered_total": sum(v["filt"] for v in groups.values()),
            "threshold_unit": threshold_unit,
            "group_by": group_by,
        }
        params = EffectiveParams(
            unit=u.value, unit_source=u_source, mode="lines", layer=wanted,
            include_closed_polylines=include_closed_polylines,
            min_len_filter=min_len_filter, threshold_unit=threshold_unit,
            group_by=group_by,
        )
        result = assemble_result(
            snapshot=snapshot, mode="lines", unit=u, unit_source=u_source,
            space=space, items=items, batch=batch,
            duration_ms=getattr(t, "ms", 0.0), params=params,
        )
        result.summary = summary  # type: ignore[assignment]
        return result

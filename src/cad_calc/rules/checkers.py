"""rules/checkers.py — 检查器注册表与实现（GEO/DAT；NUM-001 见 num001.py）。

约定：
- 检查器签名 fn(snapshot, target, params, ctx) -> list[IssueDraft]；
- 单实体异常在检查器内部捕获 → rule_execution_error 草稿（不中断整批）；
- 参数模型 extra="ignore"：params 为规则级合并字典，各检查器只认自己的键
  （已知键类型错误/必填缺失仍会被 loader 拦截）；
- 严禁修改快照、严禁写图纸、严禁展开块内几何与 xref（除非检查器显式声明）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, model_validator

from ..core.models import (
    DrawingSnapshot,
    InsertGeom,
    PolylineGeom,
    PolylineStatus,
    Severity,
)
from ..geometry import detect_holes, evaluate_polygon, is_closed_polyline
from .schema import IssueDraft, RuleTarget


class _Params(BaseModel):
    """参数模型基类：忽略无关键（规则级合并字典），只校验自己的键。"""

    model_config = ConfigDict(extra="ignore")


@dataclass(frozen=True)
class CheckerSpec:
    name: str
    fn: Callable[..., list[IssueDraft]]
    params_model: type[BaseModel]
    requires_explicit_target: bool = False
    requires_unit: bool = False
    #: 运行期必填参数（缺失 → disabled_rules 记 missing_param，不硬错）
    runtime_required_params: tuple[str, ...] = ()
    validate_even_disabled: bool = False


@dataclass
class RunContext:
    """engine 构造的运行上下文（只读快照 + 绑定信息）。"""

    snapshot: DrawingSnapshot
    bound_hash: str
    bound_mode: str
    file_hash: str | None
    scope: dict[str, Any]
    truncated: bool
    unit: Any = None  # LengthUnit | None
    unit_source: str = "unknown"
    fixture_version: str | None = None

    def filter(self, target: RuleTarget):
        """按 target 过滤快照实体（大小写不敏感；块内与 xref 一律不展开）。"""
        layers = ({name.casefold() for name in target.layers}
                  if target.layers else None)
        types = ({t.upper() for t in target.entity_types}
                 if target.entity_types else None)
        blocks = ({b.casefold() for b in target.block_names}
                  if target.block_names else None)
        for rec in self.snapshot.entities:
            if target.spaces == "model" and rec.paper_space:
                continue
            if target.spaces == "paper" and not rec.paper_space:
                continue
            if layers is not None and rec.layer.casefold() not in layers:
                continue
            if types is not None and rec.entity_type not in types:
                continue
            if blocks is not None:
                if rec.entity_type != "INSERT" or not isinstance(rec.geometry, InsertGeom):
                    continue
                if rec.geometry.name.casefold() not in blocks:
                    continue
            if target.attributes is not None:
                if rec.entity_type != "INSERT":
                    continue
                if not all(rec.attributes.get(t) == v
                           for t, v in target.attributes.items()):
                    continue
            yield rec


def _first_vertex(rec):
    g = rec.geometry
    if isinstance(g, PolylineGeom) and g.vertices:
        p = g.vertices[0].point
        return p.x, p.y
    return None, None


def _execution_error(rec, exc) -> IssueDraft:
    return IssueDraft(
        handle=getattr(rec, "handle", None),
        layer=getattr(rec, "layer", None),
        entity_type=getattr(rec, "entity_type", None),
        message=f"rule_execution_error：{type(exc).__name__}: {exc}",
        severity=Severity.ERROR,
    )


# ───────────────────── GEO-001 多段线闭合 ─────────────────────


class PolylineClosedParams(_Params):
    pass


def check_polyline_closed(snapshot, target, params, ctx) -> list[IssueDraft]:
    """未闭合 → not_closed issue；复用唯一闭合判定，绝不连接首尾。含弧同样适用。"""
    out: list[IssueDraft] = []
    for rec in ctx.filter(target):
        try:
            if rec.entity_type not in ("LWPOLYLINE", "POLYLINE"):
                continue
            if is_closed_polyline(rec) is False:
                x, y = _first_vertex(rec)
                out.append(IssueDraft(
                    handle=rec.handle, layer=rec.layer,
                    entity_type=rec.entity_type,
                    position_x=x, position_y=y,
                    expected="closed=true", actual="closed=false",
                    message="多段线未闭合（status=not_closed）：不自动连接首尾，"
                            "面积不可用于统计",
                ))
        except Exception as exc:  # 单实体异常不中断整批
            out.append(_execution_error(rec, exc))
    return out


# ───────────────── GEO-002 闭合边界几何有效 ─────────────────


class PolygonValidityParams(_Params):
    tolerance: float = 0.01          # sagitta 容差，图纸原始单位
    holes_mode: str = "none"         # none | auto


def check_polygon_validity(snapshot, target, params, ctx) -> list[IssueDraft]:
    """自交/退化/重复点/无效环 → 按独立状态码逐缺陷出 Issue（复用 Phase 2 判定）。

    holes_mode=none 且存在候选内环 → 强制 warning（面积可能偏大，不得静默）。
    """
    p = PolygonValidityParams.model_validate(params or {})
    if p.holes_mode not in ("none", "auto"):
        raise ValueError(f"holes_mode 仅接受 none/auto，收到 {p.holes_mode!r}")
    out: list[IssueDraft] = []
    valid_items, polys = [], {}
    for rec in ctx.filter(target):
        try:
            if rec.entity_type not in ("LWPOLYLINE", "POLYLINE"):
                continue
            item, poly = evaluate_polygon(rec, p.tolerance)
            if item.status is PolylineStatus.NOT_CLOSED:
                # 未闭合是 GEO-001 的职责，GEO-002 只管"闭合边界"的几何有效性
                continue
            if item.status is not PolylineStatus.VALID:
                x, y = _first_vertex(rec)
                reason = item.self_intersection_reason or ""
                out.append(IssueDraft(
                    handle=rec.handle, layer=rec.layer,
                    entity_type=rec.entity_type,
                    position_x=x, position_y=y,
                    expected="status=valid", actual=f"status={item.status.value}",
                    message=f"闭合边界几何无效：{item.status.value}"
                            f"（defects={','.join(item.defects) or '-'}）{reason}；"
                            "面积不可用（自交不输出可信面积）",
                ))
            else:
                valid_items.append(item)
                if poly is not None and poly.area > 0:
                    polys[rec.handle] = poly
        except Exception as exc:
            out.append(_execution_error(rec, exc))

    try:
        candidate_pairs, _ = detect_holes(valid_items, polys, p.holes_mode)
    except Exception as exc:
        out.append(IssueDraft(message=f"rule_execution_error：候选内环检测失败：{exc}",
                              severity=Severity.ERROR))
        candidate_pairs = []
    if p.holes_mode == "none" and candidate_pairs:
        pairs_txt = "; ".join(f"外{a}←内{b}" for a, b in candidate_pairs[:20])
        more = "" if len(candidate_pairs) <= 20 else f"…（共 {len(candidate_pairs)} 对）"
        out.append(IssueDraft(
            message=f"检测到 {len(candidate_pairs)} 个候选内环（孔）："
                    f"holes_mode=none 未扣除，面积合计可能偏大；{pairs_txt}{more}",
            severity=Severity.WARNING,  # 强制 warning，不受规则 severity 影响
            expected="holes_mode 记录", actual=f"holes_mode=none, candidates={len(candidate_pairs)}",
        ))
    return out


# ───────────────── GEO-003 重复/重叠线段（v1 仅 LINE） ─────────────────


class OverlappingSegmentsParams(_Params):
    """决策点 1（Phase 3）：

    - v1 默认只检"完全重合（含正反向）"；部分重叠须显式给 min_overlap_ratio
      或 overlap_abs_len 才开启；
    - 共线不重叠、端点相接不报；零长度线不参与本规则；
    - same_layer_only 默认 true（跨图层比较需显式开启）；
    - 容差为图纸原始单位；单位未知时整条规则拒绝执行（disabled_rules/unit_unknown）；
    - max_pairs 超限显式标记（pairs_truncated），不静默截断。
    """

    coord_tolerance: float = 0.0
    same_layer_only: bool = True
    min_overlap_ratio: float | None = None   # (0,1]，相对两线较短者的比例
    overlap_abs_len: float | None = None     # >0，图纸原始单位
    max_pairs: int = 1000

    @model_validator(mode="after")
    def _validate(self):
        if self.coord_tolerance < 0:
            raise ValueError("coord_tolerance 必须 ≥ 0")
        if self.min_overlap_ratio is not None and not (
                0 < self.min_overlap_ratio <= 1):
            raise ValueError("min_overlap_ratio 必须在 (0,1]")
        if self.overlap_abs_len is not None and self.overlap_abs_len <= 0:
            raise ValueError("overlap_abs_len 必须 > 0")
        if self.max_pairs < 1:
            raise ValueError("max_pairs 必须 ≥ 1")
        return self

    @property
    def partial_enabled(self) -> bool:
        return (self.min_overlap_ratio is not None
                or self.overlap_abs_len is not None)


def _line_ends(rec):
    g = rec.geometry
    return ((g.start.x, g.start.y), (g.end.x, g.end.y))


def _close(a, b, tol: float) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def check_overlapping_segments(snapshot, target, params, ctx) -> list[IssueDraft]:
    """STRtree + 同图层分桶 + 包围盒预筛（禁止 O(n²)）；输出成对 handle（A-B 去重）。"""
    from shapely import STRtree
    from shapely.geometry import LineString

    p = OverlappingSegmentsParams.model_validate(params or {})
    tol = p.coord_tolerance
    out: list[IssueDraft] = []
    lines: list = []
    zero_len = 0
    for rec in ctx.filter(target):
        try:
            if rec.entity_type != "LINE" or rec.geometry is None:
                continue
            a, b = _line_ends(rec)
            import math
            if math.hypot(b[0] - a[0], b[1] - a[1]) <= max(tol, 0.0):
                zero_len += 1  # 零长度线不在本规则重复报（GEO-004 域）
                continue
            lines.append((rec, a, b))
        except Exception as exc:
            out.append(_execution_error(rec, exc))
    if zero_len:
        out.append(IssueDraft(
            message=f"GEO-003 备注：{zero_len} 条零长度线未参与重复检测"
                    "（属 GEO-004 处理域）",
            severity=Severity.INFO))

    buckets: dict[str, list] = {}
    for item in lines:
        key = item[0].layer if p.same_layer_only else "*"
        buckets.setdefault(key, []).append(item)

    emitted = 0
    truncated_pairs = False
    borderline_note = (f"（coord_tolerance={tol}>0，匹配为容差内判定，降为 warning）"
                       if tol > 0 else "")
    for layer, items in buckets.items():
        if len(items) < 2:
            continue
        geoms = [LineString([a, b]) for _, a, b in items]
        tree = STRtree(geoms)  # 包围盒预筛
        for i, (rec_a, a1, a2) in enumerate(items):
            for j in tree.query(geoms[i]):
                j = int(j)
                if j <= i:  # A-B 去重：只报 i<j
                    continue
                rec_b, b1, b2 = items[j]
                draft = _classify_pair(rec_a, a1, a2, rec_b, b1, b2, p, layer,
                                       borderline_note)
                if draft is None:
                    continue
                if emitted >= p.max_pairs:
                    truncated_pairs = True
                    continue
                out.append(draft)
                emitted += 1
    if truncated_pairs:
        out.append(IssueDraft(
            message=f"pairs_truncated=true：重叠线对已达 max_pairs={p.max_pairs}，"
                    f"仅报告前 {emitted} 对，未报告的对数量未知（不静默截断）",
            severity=Severity.WARNING))
    return out


def _classify_pair(rec_a, a1, a2, rec_b, b1, b2, p: OverlappingSegmentsParams,
                   layer: str, borderline_note: str) -> IssueDraft | None:
    tol = p.coord_tolerance
    fwd = _close(a1, b1, tol) and _close(a2, b2, tol)
    rev = _close(a1, b2, tol) and _close(a2, b1, tol)
    if fwd or rev:
        sev = Severity.WARNING if tol > 0 else None  # 容差内判定 → 降级 warning
        return IssueDraft(
            handle=rec_a.handle, layer=layer, entity_type="LINE",
            position_x=a1[0], position_y=a1[1],
            expected="线段唯一（无重合）",
            actual=f"与句柄 {rec_b.handle} 完全重合（{'反向' if rev else '同向'}）",
            message=f"重复线段：{rec_a.handle} ↔ {rec_b.handle} 完全重合"
                    f"（{'反向' if rev else '同向'}，图层 {layer}）{borderline_note}",
            severity=sev)
    if not p.partial_enabled:
        return None
    # 部分重叠：共线判定（叉积）+ 参数投影
    import math
    dx1, dy1 = a2[0] - a1[0], a2[1] - a1[1]
    dx2, dy2 = b2[0] - b1[0], b2[1] - b1[1]
    len_a = math.hypot(dx1, dy1)
    cross = dx1 * dy2 - dy1 * dx2
    # 相对叉积容差：与容差/线长同量级，超限视为不共线
    cross_tol = max(tol, 1e-12) * max(1.0, len_a)
    if abs(cross) > cross_tol:
        return None  # 不共线
    # b1/b2 在 a 方向上的投影参数
    def proj(pt):
        return ((pt[0] - a1[0]) * dx1 + (pt[1] - a1[1]) * dy1) / (len_a * len_a)
    s, e = proj(b1), proj(b2)
    lo, hi = min(s, e), max(s, e)
    overlap = max(0.0, min(hi, 1.0) - max(lo, 0.0)) * len_a
    len_b = math.hypot(dx2, dy2)
    thr = 0.0
    if p.overlap_abs_len is not None:
        thr = p.overlap_abs_len
    if p.min_overlap_ratio is not None:
        thr = max(thr, p.min_overlap_ratio * min(len_a, len_b))
    if overlap <= max(tol, 1e-12):
        return None  # 共线不重叠 / 仅端点相接 → 不报
    if overlap < thr:
        return None
    o1 = (a1[0] + max(lo, 0.0) * dx1, a1[1] + max(lo, 0.0) * dy1)
    o2 = (a1[0] + min(hi, 1.0) * dx1, a1[1] + min(hi, 1.0) * dy1)
    borderline = thr > 0 and abs(overlap - thr) <= max(tol, 1e-12)
    return IssueDraft(
        handle=rec_a.handle, layer=layer, entity_type="LINE",
        position_x=o1[0], position_y=o1[1],
        expected="线段唯一（无重叠）",
        actual=f"与 {rec_b.handle} 部分重叠 {overlap:.6g}（阈值 {thr:.6g}）",
        message=f"重叠线段：{rec_a.handle} ↔ {rec_b.handle} 部分重叠长度 "
                f"{overlap:.6g}（重叠段 {tuple(round(c, 6) for c in o1)}→"
                f"{tuple(round(c, 6) for c in o2)}，图层 {layer}）"
                + ("（接近阈值，无法可靠判定，降为 warning）" if borderline
                   else borderline_note),
        severity=Severity.WARNING if (borderline or tol > 0) else None)


# ───────────────── GEO-004 异常短碎线 ─────────────────


class ShortFragmentsParams(_Params):
    """threshold 必填：enabled=true 而缺它 → loader 在执行前报错（绝不默认阈值）。
    阈值为图纸原始单位；单位未知 → 规则拒绝执行。"""

    threshold: float

    @model_validator(mode="after")
    def _validate(self):
        if self.threshold <= 0:
            raise ValueError("threshold 必须 > 0（图纸原始单位）")
        return self


def check_short_fragments(snapshot, target, params, ctx) -> list[IssueDraft]:
    from ..geometry import entity_length_drawing_units
    from ..geometry.polygons import is_closed_polyline
    p = ShortFragmentsParams.model_validate(params or {})
    out: list[IssueDraft] = []
    for rec in ctx.filter(target):
        try:
            closed = is_closed_polyline(rec)
            if closed is True:
                continue  # 闭合多段线是边界域，不按碎线报
            length = entity_length_drawing_units(rec)
            if length is None or length >= p.threshold:
                continue
            g = rec.geometry
            if g is None:
                continue
            if rec.entity_type == "LINE":
                a, b = (g.start.x, g.start.y), (g.end.x, g.end.y)
            else:
                vs = g.vertices
                a = (vs[0].point.x, vs[0].point.y)
                b = (vs[-1].point.x, vs[-1].point.y)
            out.append(IssueDraft(
                handle=rec.handle, layer=rec.layer, entity_type=rec.entity_type,
                position_x=(a[0] + b[0]) / 2, position_y=(a[1] + b[1]) / 2,
                expected=f"length ≥ {p.threshold}（图纸原始单位）",
                actual=f"length = {length:.6g}",
                message=f"异常短碎线：长度 {length:.6g} < 阈值 {p.threshold}，"
                        f"端点 {tuple(round(c, 6) for c in a)}→"
                        f"{tuple(round(c, 6) for c in b)}"))
        except Exception as exc:
            out.append(_execution_error(rec, exc))
    return out


# ───────────────── DAT-001 不得位于 0 层 ─────────────────


class NotOnLayer0Params(_Params):
    pass


def check_not_on_layer0(snapshot, target, params, ctx) -> list[IssueDraft]:
    """target 必须显式（loader 强制）；只扫模型空间实体——块定义内部对象不在此报，
    其归属问题由"引用该块的 INSERT"所在层体现，两者不得混淆。"""
    out: list[IssueDraft] = []
    for rec in ctx.filter(target):
        try:
            if rec.paper_space:
                continue  # 图纸空间对象按布局单独治理，不与模型空间混报
            if rec.layer == "0":
                g = rec.geometry
                px, py = None, None
                if rec.entity_type == "INSERT" and isinstance(g, InsertGeom):
                    px, py = g.insert_point.x, g.insert_point.y
                elif isinstance(g, PolylineGeom) and g.vertices:
                    px, py = g.vertices[0].point.x, g.vertices[0].point.y
                out.append(IssueDraft(
                    handle=rec.handle, layer=rec.layer,
                    entity_type=rec.entity_type, position_x=px, position_y=py,
                    expected="位于指定业务图层（非 0 层）", actual="layer=0",
                    message=f"{rec.entity_type} 对象位于 0 层"
                            f"（模型空间，句柄 {rec.handle}）"))
        except Exception as exc:
            out.append(_execution_error(rec, exc))
    return out


# ───────────────── DAT-002 属性块必填字段非空 ─────────────────


def _mask_value(v: str) -> str:
    """脱敏：保留首尾各 1 字符 + 长度提示；空/单字符不泄露内容。"""
    if not v:
        return "(空)"
    if len(v) == 1:
        return "***(len=1)"
    return f"{v[0]}***{v[-1]}(len={len(v)})"


class AttribRequiredParams(_Params):
    required_fields: list[str]          # 必填字段（ATTDEF tag）
    sensitive: bool = False             # 规则级强制脱敏，优先于调用方 mask_value=false
    mask_value: bool = False            # 调用方显式脱敏开关

    @model_validator(mode="after")
    def _validate(self):
        if not self.required_fields:
            raise ValueError("required_fields 不能为空")
        dup = {f for f in self.required_fields if self.required_fields.count(f) > 1}
        if dup:
            raise ValueError(f"required_fields 重复：{sorted(dup)}")
        return self


def check_attrib_required(snapshot, target, params, ctx) -> list[IssueDraft]:
    """三档分别定义：空字符串 / 仅空白 / 属性缺失（tag 不在 ATTRIB 中）。

    与 attribute_key 无关——指定主键时本规则照常执行（不得依赖"未指定主键"才运行）。
    sensitive=true 强制脱敏并标 masked_by_rule；空值/空白判定在脱敏前完成。
    """
    p = AttribRequiredParams.model_validate(params or {})
    out: list[IssueDraft] = []
    for rec in ctx.filter(target):
        try:
            if rec.entity_type != "INSERT":
                continue
            for field in p.required_fields:
                raw = rec.attributes.get(field)
                if raw is None:
                    kind, shown = "属性缺失", "(无 ATTRIB)"
                elif raw == "":
                    kind, shown = "空字符串", "(空)"
                elif raw.strip() == "":
                    kind, shown = "仅空白", f"(空白 {len(raw)} 字符)"
                else:
                    continue  # 合法值不报
                forced = p.sensitive  # 规则级强制（优先于 mask_value=false）
                if forced or p.mask_value:
                    shown = _mask_value(raw) if raw else shown
                out.append(IssueDraft(
                    handle=rec.handle, layer=rec.layer, entity_type="INSERT",
                    expected=f"{field} 非空",
                    actual=f"{field}={shown}（{kind}）",
                    message=f"属性块「{rec.geometry.name}」句柄 {rec.handle}："
                            f"必填字段 {field} {kind}（值={shown}）",
                    masked_by_rule=forced))
        except Exception as exc:
            out.append(_execution_error(rec, exc))
    return out


# ───────────────── DAT-003 主键不得重复 ─────────────────


class AttribKeyUniqueParams(_Params):
    key_field: str

    @model_validator(mode="after")
    def _validate(self):
        if not self.key_field.strip():
            raise ValueError("key_field 不能为空")
        return self


def check_attrib_key_unique(snapshot, target, params, ctx) -> list[IssueDraft]:
    """空主键/纯空白主键不进入重复统计（归 DAT-002）；每个重复值输出全部关联 handle。"""
    p = AttribKeyUniqueParams.model_validate(params or {})
    seen: dict[str, list[str]] = {}
    handles_by_rec: dict[str, str] = {}
    for rec in ctx.filter(target):
        try:
            if rec.entity_type != "INSERT":
                continue
            val = rec.attributes.get(p.key_field)
            if val is None or val.strip() == "":
                continue  # 空/缺失主键 → DAT-002 域
            seen.setdefault(val, []).append(rec.handle)
            handles_by_rec[rec.handle] = rec.geometry.name
        except Exception as exc:
            out_ = _execution_error(rec, exc)
            return [out_]
    out: list[IssueDraft] = []
    for val, handles in sorted(seen.items()):
        if len(handles) < 2:
            continue
        out.append(IssueDraft(
            layer=None, entity_type="INSERT",
            expected=f"{p.key_field} 唯一",
            actual=f"{p.key_field}={val} × {len(handles)}",
            message=f"主键重复：{p.key_field}={val} 出现 {len(handles)} 次，"
                    f"关联句柄 {', '.join(handles)}"))
    return out


def _num001_mod():
    """延迟导入 num001 模块（避免与 checkers 的相互依赖）。"""
    from . import num001
    return num001


REGISTRY: dict[str, CheckerSpec] = {
    "polyline_closed": CheckerSpec(
        name="polyline_closed", fn=check_polyline_closed,
        params_model=PolylineClosedParams,
    ),
    "polygon_validity": CheckerSpec(
        name="polygon_validity", fn=check_polygon_validity,
        params_model=PolygonValidityParams,
    ),
    "overlapping_segments": CheckerSpec(
        name="overlapping_segments", fn=check_overlapping_segments,
        params_model=OverlappingSegmentsParams, requires_unit=True,
    ),
    "short_fragments": CheckerSpec(
        name="short_fragments", fn=check_short_fragments,
        params_model=ShortFragmentsParams, requires_unit=True,
    ),
    "not_on_layer0": CheckerSpec(
        name="not_on_layer0", fn=check_not_on_layer0,
        params_model=NotOnLayer0Params, requires_explicit_target=True,
    ),
    "attrib_required": CheckerSpec(
        name="attrib_required", fn=check_attrib_required,
        params_model=AttribRequiredParams,
    ),
    "attrib_key_unique": CheckerSpec(
        name="attrib_key_unique", fn=check_attrib_key_unique,
        params_model=AttribKeyUniqueParams,
    ),
    "manifest_area_compare": CheckerSpec(
        name="manifest_area_compare",
        fn=_num001_mod().check_manifest_area,
        params_model=_num001_mod().ManifestAreaParams,
        runtime_required_params=("manifest_path",),
    ),
}

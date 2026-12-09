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

from pydantic import BaseModel, ConfigDict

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


REGISTRY: dict[str, CheckerSpec] = {
    "polyline_closed": CheckerSpec(
        name="polyline_closed", fn=check_polyline_closed,
        params_model=PolylineClosedParams,
    ),
    "polygon_validity": CheckerSpec(
        name="polygon_validity", fn=check_polygon_validity,
        params_model=PolygonValidityParams,
    ),
}

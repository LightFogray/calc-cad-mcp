"""cad_calc/core/scope.py — 计算作用域构造（P0-1 / P1-1）。

从快照与过滤器推导 CalcScope：任何聚合结果（面积/长度/数量）必须携带。
partial=True 的两种来源：
1. 读取被实体预算截断（snapshot.truncated）；
2. 存在未展开的外部参照（统计范围系统性偏小，用户无从察觉 → 必须显式声明）。
"""

from __future__ import annotations

from .models import CalcScope, DrawingSnapshot

_XREF_NOTE = (
    "外部参照内几何未计入（xrefs_included=false），总量系统性偏小；"
    "如需完整统计，请先在 CAD 中绑定/拆离并合并参照后另存为 DXF 重算。"
)
_TRUNCATED_NOTE = (
    "读取被实体预算截断（CAD_CALC_MAX_ENTITIES），统计基于不完整实体集，"
    "禁止作为全称总量使用；请调大预算后重读。"
)


def build_calc_scope(
    snapshot: DrawingSnapshot,
    space: str = "model",
) -> CalcScope:
    """space 取本次计算实际覆盖的空间（model/paper/both）。"""
    xrefs_seen = [x.name or (x.path or "?") for x in snapshot.external_refs]
    truncated = bool(snapshot.truncated)
    partial = truncated or bool(xrefs_seen)
    notes: list[str] = []
    if truncated:
        notes.append(_TRUNCATED_NOTE)
    if xrefs_seen:
        notes.append(_XREF_NOTE)
    return CalcScope(
        model_space_only=(space == "model"),
        xrefs_included=False,  # Phase 1/2 均不展开参照；展开能力落地前固定 False
        xrefs_seen=xrefs_seen,
        partial=partial,
        truncated=truncated,
        note=" ".join(notes),
    )

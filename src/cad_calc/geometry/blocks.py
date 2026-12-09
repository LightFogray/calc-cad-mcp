"""geometry/blocks.py — count_block_references：确定性块引用统计（纯函数）。

- 实例数 = INSERT 数 × 阵列因子（column_count×row_count）；
- 嵌套展开：块定义内部的 INSERT 递归计入（深度上限 max_depth，默认 8，循环保护）；
- 属性空值分两档：ATTRIB 值为空串（empty）vs 块定义有 ATTDEF 但实例缺属性（missing）；
- attribute_key 指定主键时输出重复值清单（值 → 句柄列表，空值重复会标注）；
- 计数不涉及长度量纲：unit 可为 None（effective_params 如实回显）。
"""

from __future__ import annotations

from typing import Callable

from ..core.models import (
    BlockCountItem,
    BlockDefinition,
    DrawingSnapshot,
    EffectiveParams,
    InsertGeom,
    LengthUnit,
)
from ._common import (
    Batch,
    Timed,
    assemble_result,
    resolve_compute_unit,
)

ProgressCb = Callable[[int, int], None]
StopCheck = Callable[[], bool]


def _instance_factor(geom: InsertGeom) -> int:
    return max(1, geom.column_count) * max(1, geom.row_count)


def _array_insert_entities(block_def: BlockDefinition) -> dict[str, int]:
    """块定义内部各块的实例数（内部 INSERT × 阵列因子）。"""
    out: dict[str, int] = {}
    for e in block_def.entities:
        if e.entity_type == "INSERT" and isinstance(e.geometry, InsertGeom):
            out[e.geometry.name] = out.get(e.geometry.name, 0) + _instance_factor(e.geometry)
    return out


def count_block_references(
    snapshot: DrawingSnapshot,
    block_name: str | list[str] | None = None,
    attribute_key: str | None = None,
    expand_nested: bool = True,
    max_depth: int = 8,
    unit: str | LengthUnit | None = None,
    progress_cb: ProgressCb | None = None,
    should_stop: StopCheck | None = None,
):
    """统计块引用数量与属性质量（确定性，纯函数）。"""
    if max_depth < 1:
        raise ValueError("max_depth 必须 ≥ 1")
    # 计数不涉及量纲：单位未知不阻断（回显 None）；提供显式单位则留痕
    u, u_source = resolve_compute_unit(snapshot, unit, required=False)
    names = [block_name] if isinstance(block_name, str) else (
        [n for n in block_name or [] if n] or None
    )

    with Timed() as t:
        # 注意：names 过滤只作用于"报告哪些块"，计数图必须覆盖全部 INSERT
        #（目标块可能只存在于其他块的嵌套中）
        inserts = [
            r for r in snapshot.entities
            if r.entity_type == "INSERT" and isinstance(r.geometry, InsertGeom)
        ]
        block_defs = {b.name: b for b in snapshot.block_definitions}

        direct: dict[str, int] = {}
        per_name_inserts: dict[str, list] = {}
        batch = Batch(len(inserts), progress_cb, should_stop)
        for rec in inserts:
            if not batch.step(rec.handle):
                break
            try:
                name = rec.geometry.name
                direct[name] = direct.get(name, 0) + _instance_factor(rec.geometry)
                per_name_inserts.setdefault(name, []).append(rec)
            except Exception as exc:
                batch.fail(rec.handle, "CALC_FAILED", f"{type(exc).__name__}: {exc}")

        inside: dict[str, dict[str, int]] = {
            b.name: _array_insert_entities(b) for b in snapshot.block_definitions
        }

        # 嵌套展开：自模型空间直接引用向下传播（即使 names 过滤，也需全图计算）
        warnings: list[str] = []
        over_depth: set[str] = set()
        cycles: set[frozenset] = set()

        acc: dict[str, int] = dict(direct)  # 各块总实例数（含嵌套贡献）

        def spread(name: str, amount: int, depth: int, path: frozenset) -> None:
            """把 name 的 amount 个实例向其内部子块传播计数。"""
            if depth > max_depth:
                over_depth.add(name)
                return
            for child, cnt in inside.get(name, {}).items():
                child_amount = amount * cnt
                acc[child] = acc.get(child, 0) + child_amount
                if child in path:  # 循环引用：计一层后停止递归
                    key = frozenset({name, child})
                    if key not in cycles:
                        cycles.add(key)
                        warnings.append(
                            f"检测到块循环引用（{name} ↔ {child}），循环部分未计入。"
                        )
                    continue
                spread(child, child_amount, depth + 1, path | {name})

        if expand_nested:
            for root_name, root_cnt in list(direct.items()):
                spread(root_name, root_cnt, 1, frozenset({root_name}))

        items: list[BlockCountItem] = []
        scope_partial = bool(snapshot.truncated) or bool(snapshot.external_refs)
        universe: set[str] = set(acc) | set(direct)
        for parent, children in inside.items():
            if children:
                universe.add(parent)
                universe.update(children)  # 仅存在于块定义内的块也要列出（计数如实为直接引用数）
        if names is not None:
            wanted_cf = {n.casefold() for n in names}
            universe = {n for n in universe if n.casefold() in wanted_cf}
        for name in sorted(universe):
            recs = per_name_inserts.get(name, [])
            total = acc.get(name, 0) if expand_nested else direct.get(name, 0)
            nested = total - direct.get(name, 0)
            expected_tags = list(getattr(block_defs.get(name), "attribute_tags", []) or [])

            empty_handles: list[str] = []
            missing_handles: list[str] = []
            duplicate_keys: dict[str, list[str]] = {}
            if attribute_key:
                seen_values: dict[str, list[str]] = {}
                for rec in recs:
                    val = rec.attributes.get(attribute_key)
                    if val is None:
                        continue  # 缺属性走 missing，不参与主键重复
                    if val == "":
                        empty_handles.append(rec.handle)
                    seen_values.setdefault(val, []).append(rec.handle)
                duplicate_keys = {v: hs for v, hs in seen_values.items() if len(hs) > 1}
            else:
                for rec in recs:
                    vals = rec.attributes
                    empty_handles.extend(
                        rec.handle for tag, v in vals.items() if v == ""
                    )
                    if expected_tags and any(tag not in vals for tag in expected_tags):
                        missing_handles.append(rec.handle)

            item_warnings: list[str] = []
            if name in over_depth:
                item_warnings.append(
                    f"嵌套深度超过 max_depth={max_depth}，深层的 {name} 实例未完全展开。"
                )
                warnings.append(f"块 {name} 嵌套深度超过上限，计数可能偏小。")
            items.append(BlockCountItem(
                block_name=name,
                reference_count=total,
                nested_instance_count=nested,
                partial=scope_partial,
                empty_attribute_handles=empty_handles,
                missing_attribute_handles=missing_handles,
                duplicate_keys=duplicate_keys,
                warnings=item_warnings,
            ))

        space = "paper" if snapshot.entities and all(
            r.paper_space for r in snapshot.entities
        ) else ("both" if any(r.paper_space for r in snapshot.entities) else "model")
        summary = {
            "expand_nested": expand_nested,
            "max_depth": max_depth,
            "block_names_reported": len(items),
            "over_depth_blocks": sorted(over_depth),
        }
        params = EffectiveParams(
            unit=(u.value if u else None), unit_source=u_source, mode="blocks",
            block_name=names, attribute_key=attribute_key,
            expand_nested=expand_nested, max_depth=max_depth,
        )
        result = assemble_result(
            snapshot=snapshot, mode="blocks", unit=u, unit_source=u_source,
            space=space, items=items, batch=batch,
            duration_ms=getattr(t, "ms", 0.0), params=params,
            extra_warnings=warnings,
        )
        result.summary = summary  # type: ignore[assignment]
        return result

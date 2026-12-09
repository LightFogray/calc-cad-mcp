"""geometry/_common.py — 计算服务公共件：单位守卫、scope、CalcResult 装配、批量执行。"""

from __future__ import annotations

import time
from typing import Any, Callable, Iterable, Optional

from ..core.errors import unit_unknown_error
from ..core.models import (
    CalcError,
    CalcResult,
    CalcScope,
    DrawingSnapshot,
    EffectiveParams,
    LengthUnit,
)
from ..core.scope import build_calc_scope
from ..core.units import resolve_unit

ProgressCb = Callable[[int, int], None]
StopCheck = Callable[[], bool]


def resolve_compute_unit(
    snapshot: DrawingSnapshot, explicit: str | LengthUnit | None, *, required: bool = True
) -> tuple[Optional[LengthUnit], str]:
    """计算入口单位守卫：显式参数 > 快照检测；required=True 且结果为 None → UNIT_UNKNOWN。"""
    unit, source, _ = resolve_unit(
        explicit, (snapshot.unit, snapshot.unit_source, [])
    )
    if unit is None and required:
        raise unit_unknown_error(
            context={"source_path": snapshot.source_path,
                     "unit_source": snapshot.unit_source}
        )
    return unit, source or "unknown"


class Batch:
    """批量执行上下文：进度回调、可中断、单项失败收集（不中断整批）。"""

    def __init__(self, total: int, progress_cb: ProgressCb | None = None,
                 should_stop: StopCheck | None = None, every: int = 500) -> None:
        self.total = total
        self.progress_cb = progress_cb
        self.should_stop = should_stop
        self.every = max(1, every)
        self.done = 0
        self.errors: list[CalcError] = []
        self.interrupted = False

    def step(self, handle: str | None = None) -> bool:
        """处理下一个实体前调用；返回 False 表示应停止（用户中断）。"""
        if self.should_stop is not None and self.should_stop():
            self.interrupted = True
            return False
        self.done += 1
        if self.progress_cb is not None and self.done % self.every == 0:
            try:
                self.progress_cb(self.done, self.total)
            except Exception:
                pass  # 进度回调失败不影响计算
        del handle
        return True

    def fail(self, handle: str | None, code: str, message: str) -> None:
        self.errors.append(CalcError(handle=handle, code=code, message=message))


def assemble_result(
    *,
    snapshot: DrawingSnapshot,
    mode: str,
    unit: LengthUnit | None,
    unit_source: str,
    space: str,
    items: list[Any],
    batch: Batch,
    duration_ms: float,
    params: EffectiveParams,
    extra_warnings: list[str] | None = None,
) -> CalcResult:
    """统一装配 CalcResult：bound_hash 绑定、scope、中断/截断的 partial 语义。"""
    scope: CalcScope = build_calc_scope(snapshot, space=space)
    warnings = list(extra_warnings or [])
    if snapshot.truncated:
        warnings.append(
            "快照被实体预算截断：本结果为已读取部分的小计（scope.partial=true），"
            "禁止作为全称总量使用。"
        )
    if batch.interrupted:
        scope = scope.model_copy(
            update={
                "partial": True,
                "note": (scope.note + " " if scope.note else "")
                        + f"计算被中断：已完成 {batch.done}/{batch.total}，结果为部分小计，"
                          "禁止作为全称总量使用。",
            }
        )
        params = params.model_copy(update={"interrupted": True})
        warnings.append(f"计算被用户中断：已完成 {batch.done}/{batch.total}。")
        # 中断同样属于"不完整作用域"：集中给聚合条目打 partial，通过校验器硬约束
        for it in items:
            if hasattr(it, "partial"):
                it.partial = True
    if batch.errors:
        warnings.append(f"{len(batch.errors)} 个对象计算失败（见 errors 列表），未计入统计。")
    bound, bound_mode = snapshot.bound_hash()
    return CalcResult(
        drawing_hash=bound,
        unit=unit,
        unit_source=unit_source,
        mode=mode,  # type: ignore[arg-type]
        scope=scope,
        effective_params=params.model_copy(
            update={"truncated": snapshot.truncated, "scope_partial": scope.partial}
        ),
        items=items,
        errors=batch.errors,
        warnings=warnings,
        duration_ms=round(duration_ms, 2),
        file_hash=snapshot.drawing_hash if snapshot.hash_mode.value == "file_content" else None,
        hash_mode=bound_mode,
        interrupted=batch.interrupted,
    )


def normalize_layers(layer: str | Iterable[str] | None) -> list[str] | None:
    if layer is None:
        return None
    if isinstance(layer, str):
        return [layer] if layer.strip() else None
    return [name for name in layer if name and name.strip()] or None


def layer_matches(rec_layer: str, wanted: list[str] | None) -> bool:
    if wanted is None:
        return True
    return rec_layer.casefold() in {w.casefold() for w in wanted}


class Timed:
    def __enter__(self) -> "Timed":
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *exc) -> None:
        self.ms = (time.perf_counter() - self.t0) * 1000.0

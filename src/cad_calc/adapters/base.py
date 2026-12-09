"""cad_calc/adapters/base.py — 适配器抽象基类与注册表。

load_drawing 的 auto 策略：
- .dxf → DxfFileAdapter（离线，无需 AutoCAD）；
- .dwg → 一律结构化拒绝（UNSUPPORTED_FORMAT + 两条转换指引），除非 backend 显式
  指定 com（Phase 5 前同样报 BACKEND_UNAVAILABLE）；
- 其他扩展名 → UNSUPPORTED_FORMAT。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ..core.errors import (
    BACKEND_PLACEHOLDER,
    CadCalcError,
    ErrorCode,
    invalid_argument_error,
    unsupported_format_error,
)
from ..core.models import DrawingSnapshot, EntityFilter
from ..core.paths import normalize_input_file


class DrawingAdapter(ABC):
    """图纸读取适配器抽象。只读：任何实现不得修改源文档、不得触发重生成、不得保存。"""

    backend_name: str = ""

    @abstractmethod
    def read(
        self,
        path: Path,
        unit: str | None = None,
        filters: EntityFilter | None = None,
    ) -> DrawingSnapshot:
        """读取图纸，返回与后端无关的 DrawingSnapshot。"""


def load_drawing(
    path_or_context: Path | str,
    backend: str = "auto",
    unit: str | None = None,
    filters: EntityFilter | None = None,
) -> DrawingSnapshot:
    """统一入口：规范化路径 → 解析后端 → 适配器读取。"""
    if path_or_context is None or str(path_or_context).strip() == "":
        raise invalid_argument_error("必须提供图纸路径。")

    p = normalize_input_file(path_or_context)
    suffix = p.suffix.lower()

    if backend not in ("auto", "dxf", "com"):
        raise invalid_argument_error(
            f"无效的 backend 参数：{backend!r}（仅接受 auto/dxf/com）。"
        )

    if backend == "auto":
        if suffix == ".dxf":
            backend = "dxf"
        elif suffix == ".dwg":
            raise unsupported_format_error(str(p))
        else:
            raise CadCalcError(
                ErrorCode.UNSUPPORTED_FORMAT,
                f"无法从扩展名 {suffix!r} 判断图纸格式（auto 后端仅支持 .dxf）。",
                remediation="确认文件为 DXF；DWG 请先转换为 DXF。",
                context={"path": str(p)},
            )

    if backend == "com":
        # Phase 5 之前明确拒绝；Phase 5 落地后仍受 CAD_CALC_COM_ENABLED 开关约束。
        raise CadCalcError(
            ErrorCode.BACKEND_UNAVAILABLE,
            "COM 在线后端将于 Phase 5 提供，当前不可用。",
            remediation=BACKEND_PLACEHOLDER,
            context={"path": str(p)},
        )

    # backend == "dxf"
    if suffix == ".dwg":
        raise unsupported_format_error(str(p))
    from .dxf_adapter import DxfFileAdapter

    return DxfFileAdapter().read(p, unit=unit, filters=filters)

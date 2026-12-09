"""cad_calc/tools/diagnose.py — MCP 工具 diagnose_context（薄封装，只读）。"""

from __future__ import annotations

from typing import Any

from ..tray.diagnose_service import diagnose
from ._envelope import run_tool

DETERMINISTIC_NOTE = (
    "本工具为只读诊断：坐标/上下文均由图纸原始数据确定性计算，"
    "不得由模型估算或改写数值；hints 仅为基于证据的可能性提示，"
    "不构成『已定位偏移原因』的结论。"
)


def _diagnose_impl(path: str | None, handle: str | None, backend: str,
                   max_block_depth: int):
    result = diagnose(path, handle=handle, backend=backend,
                      max_block_depth=max_block_depth)
    drawing_hash = result.pop("drawing_hash", None)
    truncated = bool(result.pop("truncated_read", False))
    return result, drawing_hash, result.get("warnings", []), truncated


def register(mcp) -> None:
    @mcp.tool()
    def diagnose_context(
        path: str | None = None,
        handle: str | None = None,
        backend: str = "auto",
        max_block_depth: int = 5,
    ) -> dict[str, Any]:
        """只读诊断坐标与上下文（定位"给了句柄仍画偏"的问题）：
        返回 document(INSUNITS/MEASUREMENT/LTSCALE/哈希)、space(model|paper|视口)、
        entity(代理/xref/块内)、geometry_wcs(统一 WCS，含 OCS extrusion 原值与镜像标记)、
        transform_chain(嵌套块逐层变换，超深截断显式标记)、hints(仅基于证据)。
        未知字段为 null 并进 warnings，不猜测。绝不修改图纸。
        """ + DETERMINISTIC_NOTE
        return run_tool(_diagnose_impl, path, handle, backend, max_block_depth)

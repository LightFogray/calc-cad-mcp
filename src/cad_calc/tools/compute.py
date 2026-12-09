"""cad_calc/tools/compute.py — MCP 工具：compute_geometry / count_blocks（薄封装）。

命名固定（spec 清单），不新增其他工具。仅做：参数校验 → 调用几何引擎（纯函数）→
注册 report_id → ToolResponse 序列化。
"""

from __future__ import annotations

from typing import Any

from ..adapters.base import load_drawing
from ..core.errors import invalid_argument_error
from ..core.registry import default_registry
from ..geometry import compute_line_stats, compute_polygons
from ..geometry.blocks import count_block_references
from ._envelope import run_tool

DETERMINISTIC_NOTE = (
    "本工具结果为确定性计算（解析式/离散几何），不得由模型另行估算或改写数值；"
    "含弧面积带 approx 标记与容差，必须原样转述。"
)

_DEFAULT_LIMIT = 1000


def _compute_geometry(
    path: str,
    layer: list[str] | None = None,
    mode: str = "polygons",
    unit: str | None = None,
    tolerance: float = 0.01,
    backend: str = "auto",
    holes_mode: str = "none",
    include_closed_polylines: bool = False,
    min_len_filter: float | None = None,
    group_by: str = "layer",
    limit: int = _DEFAULT_LIMIT,
) -> tuple[dict[str, Any], str, list[str], bool]:
    mode_norm = {"area": "polygons", "length": "lines"}.get(mode, mode)
    if mode_norm not in ("polygons", "lines"):
        raise invalid_argument_error(
            f"无效 mode：{mode!r}（polygons/area 或 lines/length）。"
        )
    if holes_mode not in ("none", "auto"):
        raise invalid_argument_error("holes_mode 仅接受 none/auto。")
    if limit < 1:
        raise invalid_argument_error("limit 必须 ≥ 1。")
    snapshot = load_drawing(path, backend=backend, unit=unit)
    try:
        if mode_norm == "polygons":
            result = compute_polygons(
                snapshot, layer=layer, tolerance=tolerance, holes_mode=holes_mode
            )
        else:
            result = compute_line_stats(
                snapshot, group_by=group_by, min_len_filter=min_len_filter,
                include_closed_polylines=include_closed_polylines, layer=layer,
            )
    except ValueError as exc:
        raise invalid_argument_error(f"计算参数无效：{exc}") from exc
    report_id = default_registry().put(result, kind="calc")
    items_truncated = len(result.items) > limit
    warnings = list(result.warnings)
    if items_truncated:
        warnings.append(
            f"结果条目共 {len(result.items)} 条，超过 limit={limit}，仅返回前 {limit} 条"
            "（聚合值基于全部已读实体计算，不受此截断影响）。"
        )
    data = result.model_dump(mode="json")
    data["report_id"] = report_id
    data["items_truncated"] = items_truncated
    data["items_returned"] = min(len(result.items), limit)
    data["items"] = data["items"][:limit]
    return data, snapshot.drawing_hash, warnings, snapshot.truncated


def _count_blocks(
    path: str,
    block_name: list[str] | None = None,
    attribute_key: str | None = None,
    backend: str = "auto",
    expand_nested: bool = True,
) -> tuple[dict[str, Any], str, list[str], bool]:
    snapshot = load_drawing(path, backend=backend)
    try:
        result = count_block_references(
            snapshot, block_name=block_name, attribute_key=attribute_key,
            expand_nested=expand_nested,
        )
    except ValueError as exc:
        raise invalid_argument_error(f"计算参数无效：{exc}") from exc
    report_id = default_registry().put(result, kind="calc")
    data = result.model_dump(mode="json")
    data["report_id"] = report_id
    return data, snapshot.drawing_hash, result.warnings, snapshot.truncated


def register(mcp) -> None:
    """注册到 FastMCP/MCPServer（由 mcp_server.build_server 调用）。"""

    @mcp.tool()
    def compute_geometry(
        path: str,
        layer: list[str] | None = None,
        mode: str = "polygons",
        unit: str | None = None,
        tolerance: float = 0.01,
        backend: str = "auto",
        holes_mode: str = "none",
        include_closed_polylines: bool = False,
        min_len_filter: float | None = None,
        group_by: str = "layer",
        limit: int = _DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """几何计算（只读）：mode=polygons/area 求闭合多边形面积(m²)/周长(m)/质心/状态；
        mode=lines/length 按组统计线长。
        未闭合多段线返回 not_closed 且 area=null（绝不自动连接首尾）；
        含弧面积为离散近似（approx=true + sagitta 容差 + 理论误差上界）；
        单位未知时必须显式传 unit（mm/cm/m），否则报 UNIT_UNKNOWN；
        min_len_filter 单位为图纸原始单位，不做任何换算；
        截断/外部参照未展开时 scope.partial=true，聚合为部分小计。
        """ + DETERMINISTIC_NOTE
        return run_tool(
            _compute_geometry, path,
            layer=layer, mode=mode, unit=unit, tolerance=tolerance,
            backend=backend, holes_mode=holes_mode,
            include_closed_polylines=include_closed_polylines,
            min_len_filter=min_len_filter, group_by=group_by, limit=limit,
        )

    @mcp.tool()
    def count_blocks(
        path: str,
        block_name: list[str] | None = None,
        attribute_key: str | None = None,
        backend: str = "auto",
        expand_nested: bool = True,
    ) -> dict[str, Any]:
        """块引用统计（只读）：按块名统计实例数（INSERT×阵列因子，含嵌套展开，
        深度上限 8）；输出属性空值/缺属性句柄清单与指定主键(attribute_key)的重复清单。
        计数不涉及长度单位，图纸单位未知也可用。
        """ + DETERMINISTIC_NOTE
        return run_tool(
            _count_blocks, path,
            block_name=block_name, attribute_key=attribute_key,
            backend=backend, expand_nested=expand_nested,
        )

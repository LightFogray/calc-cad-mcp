"""cad_calc/tools/inspect.py — MCP 工具：inspect_drawing / extract_entities（薄封装）。

仅做：参数校验 → 调用适配器/汇总服务 → ToolResponse 序列化。业务逻辑在
adapters 与 core 中，可脱离 MCP 由 CLI / pytest 直接调用。
"""

from __future__ import annotations

from typing import Any

from ..adapters.base import load_drawing
from ..core.errors import invalid_argument_error
from ..core.models import EntityFilter
from ..core.summary import build_inspect_summary
from ._envelope import run_tool

#: 所有工具描述中的强制声明（spec 要求）
DETERMINISTIC_NOTE = (
    "本工具结果为确定性计算（读取图纸原始数据），不得由模型另行估算或改写数值。"
)

_DEFAULT_LIMIT = 500


def _inspect_drawing(
    path: str, backend: str = "auto"
) -> tuple[dict[str, Any], str, list[str], bool]:
    snapshot = load_drawing(path, backend=backend)
    data = build_inspect_summary(snapshot)
    return data, snapshot.drawing_hash, snapshot.warnings, snapshot.truncated


def _split_types(entity_type: list[str] | None) -> list[str] | None:
    if entity_type is None:
        return None
    return [t.strip().upper() for t in entity_type if t.strip()]


def _extract_entities(
    path: str,
    layer: list[str] | None = None,
    entity_type: list[str] | None = None,
    block_name: list[str] | None = None,
    backend: str = "auto",
    space: str = "model",
    has_attributes: bool | None = None,
    limit: int = _DEFAULT_LIMIT,
) -> tuple[dict[str, Any], str, list[str], bool]:
    if space not in ("model", "paper", "both"):
        raise invalid_argument_error(f"无效的 space 参数：{space!r}（仅接受 model/paper/both）。")
    if limit < 1:
        raise invalid_argument_error("limit 必须 ≥ 1。")
    names = [block_name] if isinstance(block_name, str) else block_name
    filt = EntityFilter(
        layers=layer,
        entity_types=_split_types(entity_type),
        block_names=names,
        has_attributes=has_attributes,
        space=space,  # type: ignore[arg-type]
    )
    snapshot = load_drawing(path, backend=backend, filters=filt)
    ents = snapshot.entities
    read_truncated = bool(snapshot.truncated)  # 读取层截断（实体预算）
    limit_truncated = len(ents) > limit  # 返回层截断（条数上限）
    truncated = read_truncated or limit_truncated
    returned = ents[:limit]
    warnings = list(snapshot.warnings)
    if limit_truncated:
        warnings.append(
            f"过滤结果共 {len(ents)} 条，超过 limit={limit}，仅返回前 {limit} 条；"
            "请用更精确的过滤条件或调大 limit。"
        )
    data = {
        "entity_count": len(ents),
        "returned": len(returned),
        "truncated": truncated,
        "read_truncated": read_truncated,
        "limit_truncated": limit_truncated,
        "unit": snapshot.unit.value if snapshot.unit else None,
        "unit_source": snapshot.unit_source,
        "filters": filt.model_dump(mode="json"),
        "entities": [e.model_dump(mode="json") for e in returned],
    }
    return data, snapshot.drawing_hash, warnings, truncated


def register(mcp) -> None:
    """把工具注册到 FastMCP 实例上（由 mcp_server.build_server 调用）。"""

    @mcp.tool()
    def inspect_drawing(path: str, backend: str = "auto") -> dict[str, Any]:
        """检查图纸（只读）：返回 drawing_hash/geometry_hash、单位及其来源、图层清单、
        按类型统计的实体数、块定义与外部参照、警告列表。
        DWG 输入会返回结构化错误 UNSUPPORTED_FORMAT 与两条转换指引。
        """ + DETERMINISTIC_NOTE
        return run_tool(_inspect_drawing, path, backend)

    @mcp.tool()
    def extract_entities(
        path: str,
        layer: list[str] | None = None,
        entity_type: list[str] | None = None,
        block_name: list[str] | None = None,
        backend: str = "auto",
        space: str = "model",
        has_attributes: bool | None = None,
        limit: int = _DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """按条件提取实体明细（只读）：支持按图层/实体类型/块名/是否含属性过滤，
        space=model|paper|both（默认 model）。返回逐实体记录（句柄、图层、几何、属性、警告）。
        """ + DETERMINISTIC_NOTE
        return run_tool(
            _extract_entities,
            path,
            layer=layer,
            entity_type=entity_type,
            block_name=block_name,
            backend=backend,
            space=space,
            has_attributes=has_attributes,
            limit=limit,
        )

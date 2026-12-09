"""cad_calc/core/summary.py — inspect 汇总构造（CLI 与 MCP 工具共用，不含 MCP 概念）。"""

from __future__ import annotations

from typing import Any

from .models import DrawingSnapshot
from .scope import build_calc_scope


def build_inspect_summary(snapshot: DrawingSnapshot) -> dict[str, Any]:
    """从快照构造人/机两用的概览字典（含哈希、单位、图层、实体统计、块、外部参照、警告）。"""
    bound, bound_mode = snapshot.bound_hash()
    return {
        "source_path": snapshot.source_path,
        "source_type": snapshot.source_type.value,
        "schema_version": snapshot.schema_version,
        "drawing_hash": snapshot.drawing_hash,
        "hash_mode": snapshot.hash_mode.value,
        "geometry_hash": snapshot.geometry_hash,
        # 内容级绑定哈希（Issue/报告绑定键）与文件哈希并列，供反查快照
        "bound_hash": bound,
        "bound_hash_mode": bound_mode.value,
        "truncated": snapshot.truncated,
        "scope": build_calc_scope(snapshot).model_dump(mode="json"),
        "unit": snapshot.unit.value if snapshot.unit else None,
        "unit_source": snapshot.unit_source,
        "layer_count": len(snapshot.layers),
        "layers": [
            {
                "name": layer.name,
                "color": layer.color,
                "linetype": layer.linetype,
                "frozen": layer.frozen,
                "off": layer.off,
                "locked": layer.locked,
            }
            for layer in snapshot.layers
        ],
        "entity_total": len(snapshot.entities),
        "entity_count_by_type": dict(sorted(snapshot.entity_count_by_type.items())),
        "block_definitions": [
            {
                "name": b.name,
                "entity_count": len(b.entities),
                "attribute_tags": b.attribute_tags,
                "is_xref": b.is_xref,
            }
            for b in snapshot.block_definitions
        ],
        "external_refs": [x.model_dump(mode="json") for x in snapshot.external_refs],
        "layouts": snapshot.layouts,
        "read_at": snapshot.read_at.isoformat(timespec="milliseconds"),
        "reader_version": snapshot.reader_version,
        "warnings": snapshot.warnings,
    }

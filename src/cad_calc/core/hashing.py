"""cad_calc/core/hashing.py — 文件哈希与几何哈希双轨。

- drawing_hash（FILE_CONTENT 模式）：文件字节 SHA-256，把问题清单绑定到"这一版文件"。
- geometry_hash：按 handle 排序、浮点 %.9g 规范化后的实体数据 SHA-256。
  用途：(1) 同一图形重新保存后文件哈希变化、几何哈希不变，diff 据此判断"几何未变"；
        (2) COM 模式无文件时退化为 drawing_hash（hash_mode=GEOMETRY）。

几何哈希刻意排除：颜色/线型/ATTRIB 值/文字内容/图层名（这些差异由 diff 按字段
逐一比对，归入 attribute_changed），仅纳入"画出来是什么形状"的信息。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .models import DrawingSnapshot, EntityRecord

#: 几何哈希中排除的几何字段（内容属"属性"而非"形状"）
_GEOM_EXCLUDE_KEYS = {"text", "style_name"}


def file_sha256(path: Path | str) -> str:
    p = Path(path)
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _canonical_value(value: Any) -> Any:
    """递归规范化：浮点 → %.9g 字符串（消除浮点噪声），其余原样。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return f"{value:.9g}"
    if isinstance(value, int):
        return value
    if isinstance(value, dict):
        return {k: _canonical_value(v) for k, v in value.items() if k not in _GEOM_EXCLUDE_KEYS}
    if isinstance(value, (list, tuple)):
        return [_canonical_value(v) for v in value]
    return value


def _canonical_entity(entity: EntityRecord) -> str:
    geom: dict[str, Any] = {}
    if entity.geometry is not None:
        geom = _canonical_value(entity.geometry.model_dump())
    closed = "" if entity.closed is None else str(entity.closed)
    return "|".join(
        [
            entity.handle,
            entity.entity_type,
            closed,
            json.dumps(geom, ensure_ascii=False, separators=(",", ":")),
        ]
    )


def snapshot_geometry_hash(snapshot: DrawingSnapshot) -> str:
    """规范化实体数据哈希：模型/图纸空间实体 + 块定义内部实体，均按 handle 排序。"""
    lines: list[str] = []
    for e in sorted(snapshot.entities, key=lambda r: r.handle):
        lines.append(_canonical_entity(e))
    for b in sorted(snapshot.block_definitions, key=lambda r: r.name):
        prefix = f"block\x00{b.name}\x00{b.base_point.x:.9g},{b.base_point.y:.9g},{b.base_point.z:.9g}"
        lines.append(prefix)
        for e in sorted(b.entities, key=lambda r: r.handle):
            lines.append(_canonical_entity(e))
    payload = "\n".join(lines).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()

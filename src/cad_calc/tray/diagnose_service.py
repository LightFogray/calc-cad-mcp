"""tray/diagnose_service.py — diagnose_context 业务逻辑（只读坐标/上下文诊断）。

复用（禁止重复实现）：
- adapters.load_drawing：文件校验、drawing_hash、单位检测与警告、实体/块读取；
- core.models：EntityRecord（含 transform 字段）等；
- geometry 既有判定（闭合等，供 hints 引用）。

本服务新增：OCS→WCS、块变换链、空间/视口/代理/文档头变量诊断。
只读承诺：不调用任何修改/保存/regen 接口（tests 断言）；对图纸文件零写入。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..adapters.base import load_drawing
from ..core.errors import CadCalcError, ErrorCode, invalid_argument_error
from ..core.models import EntityFilter, EntityRecord, InsertGeom, PolylineGeom
from . import ocs

#: OCS 实体（坐标按 OCS+elevation 存储）；LINE 等为 WCS 实体
_OCS_TYPES = {"LWPOLYLINE", "POLYLINE", "CIRCLE", "ARC", "TEXT", "MTEXT"}
_PROXY_TYPES = {"ACAD_PROXY_ENTITY"}


def _try(ns, key, default=None):
    try:
        v = getattr(ns, key)
    except Exception:
        return default
    return default if v is None else v


def _f(ns, key, default):
    try:
        return float(_try(ns, key, default))
    except (TypeError, ValueError):
        return float(default)


def _tuple3(v) -> tuple[float, float, float] | None:
    if v is None:
        return None
    try:
        return (float(v[0]), float(v[1]), float(v[2]))
    except (TypeError, ValueError, IndexError):
        return None


def _open_raw(path: Path):
    from ezdxf import recover
    try:
        doc, _auditor = recover.readfile(str(path))
        return doc
    except Exception as exc:
        raise CadCalcError(
            ErrorCode.PARSE_FAILED,
            f"诊断需要二次读取原始属性，解析失败：{exc}",
        ) from exc


def _raw_entity(doc, handle: str):
    db = getattr(doc, "entitydb", None)
    if db is None:
        return None
    try:
        return db.get(handle) if hasattr(db, "get") else None
    except Exception:
        return None


def _find_record(snapshot, handle: str):
    for rec in snapshot.entities:
        if rec.handle == handle:
            return rec, None
    for blk in snapshot.block_definitions:
        for rec in blk.entities:
            if rec.handle == handle:
                return rec, blk
    return None, None


def _inserts_by_block(snapshot):
    """block_name → [(位置标记, EntityRecord)]；位置为 "MODEL" 或父块名。"""
    out: dict[str, list[tuple[str, EntityRecord]]] = {}
    for rec in snapshot.entities:
        if rec.entity_type == "INSERT" and isinstance(rec.geometry, InsertGeom):
            out.setdefault(rec.geometry.name, []).append(("MODEL", rec))
    for blk in snapshot.block_definitions:
        for rec in blk.entities:
            if rec.entity_type == "INSERT" and isinstance(rec.geometry, InsertGeom):
                out.setdefault(rec.geometry.name, []).append((blk.name, rec))
    return out


def _chain_entry(rec: EntityRecord, parent: str) -> dict:
    g = rec.geometry
    assert isinstance(g, InsertGeom)
    return {
        "block_name": g.name,
        "insert_point": (g.insert_point.x, g.insert_point.y, g.insert_point.z),
        "rotation": g.rotation_deg,
        "xscale": g.scale.x,
        "yscale": g.scale.y,
        "zscale": g.scale.z,
        "mirror_flag": (g.scale.x < 0 or g.scale.y < 0 or g.scale.z < 0),
        "parent": parent,
    }


def _build_chain(snapshot, block_name: str, max_depth: int):
    """模型空间→目标块 的第一条插入链（外层→内层）。

    返回 (chain, truncated, multiple_placements)。
    """
    inserts = _inserts_by_block(snapshot)
    truncated = {"hit": False}

    def dfs(bname: str, depth: int, visited: frozenset):
        if depth > max_depth:
            truncated["hit"] = True
            return []
        out = []
        for parent, rec in inserts.get(bname, []):
            if parent == "MODEL":
                out.append([("MODEL", rec)])
                continue
            if parent in visited or parent == bname:  # 循环引用保护
                continue
            for sub in dfs(parent, depth + 1, visited | {bname}):
                out.append(sub + [(parent, rec)])
        return out

    chains = dfs(block_name, 1, frozenset())
    if chains:
        chain = [_chain_entry(rec, parent) for parent, rec in chains[0]]
        return chain, truncated["hit"], len(chains) > 1
    if truncated["hit"]:
        # 深度超限：返回可达的局部链（外→内），truncated 标记由调用方显式呈现
        partial: list[dict] = []
        b: str | None = block_name
        depth = 1
        while b and depth <= max_depth:
            entries = inserts.get(b, [])
            if not entries:
                break
            parent, rec = entries[0]
            partial.append(_chain_entry(rec, parent))
            if parent == "MODEL":
                break
            b = parent
            depth += 1
        return list(reversed(partial)), True, False
    return [], False, False


def _viewport_for(kind: str, layout_name: str | None, doc) -> dict | None:
    vp: dict[str, Any] = {}
    if kind == "model":
        try:
            ctr = doc.header.get("$VIEWCTR", None)
        except Exception:
            ctr = None
        v = _tuple3(ctr) if ctr is not None else None
        if v is not None:
            vp["view_center"] = (v[0], v[1])
            try:
                vp["view_height"] = float(doc.header.get("$VIEWSIZE", None))
            except (TypeError, ValueError):
                vp["view_height"] = None
        # custom_scale / annotation_scale 为编辑器运行态，文件层不可知 → null（不猜测）
    elif kind == "paper" and layout_name:
        try:
            layout = doc.layouts.get(layout_name)
            for e in layout:
                if e.dxftype() == "VIEWPORT":
                    ctr = _tuple3(_try(e.dxf, "view_center"))
                    if ctr is not None:
                        vp["view_center"] = (ctr[0], ctr[1])
                    vp["view_height"] = _try(e.dxf, "view_height")
                    vp["custom_scale"] = _try(e.dxf, "custom_scale")
                    break
        except Exception:
            return None
    return vp or None


def _geometry_wcs(rec: EntityRecord, raw, chain: list[dict]) -> dict:
    etype = rec.entity_type
    extrusion = _tuple3(_try(raw.dxf, "extrusion")) if raw is not None else None
    elevation = _f(raw.dxf, "elevation", 0.0) if raw is not None else 0.0
    g = rec.geometry
    pts_wcs: list[tuple[float, float, float]] = []
    insert_point = None

    def to_wcs(x: float, y: float) -> tuple[float, float, float]:
        if etype in _OCS_TYPES and extrusion is not None:
            p = ocs.ocs_to_wcs((x, y, elevation), extrusion)
        else:
            p = (x, y, elevation if etype in _OCS_TYPES else 0.0)
        return ocs.apply_chain(p, chain) if chain else p

    if isinstance(g, PolylineGeom):
        pts_wcs = [to_wcs(v.point.x, v.point.y) for v in g.vertices]
    elif etype in ("CIRCLE", "ARC") and g is not None:
        insert_point = to_wcs(g.center.x, g.center.y)
    elif etype == "INSERT" and isinstance(g, InsertGeom):
        insert_point = (g.insert_point.x, g.insert_point.y, g.insert_point.z)
        if chain:
            insert_point = ocs.apply_chain(insert_point, chain)
    elif etype in ("TEXT", "MTEXT") and g is not None:
        insert_point = to_wcs(g.insert_point.x, g.insert_point.y)
    elif etype == "LINE" and g is not None:
        pts_wcs = [(g.start.x, g.start.y, g.start.z), (g.end.x, g.end.y, g.end.z)]
        if chain:
            pts_wcs = [ocs.apply_chain(p, chain) for p in pts_wcs]

    return {
        "coordinate_system": "WCS",
        "points": pts_wcs or None,
        "insert_point": insert_point,
        "elevation_z": elevation if etype in _OCS_TYPES else None,
        "ocs_extrusion": extrusion,  # 组码 210 原值，不做修饰
        "is_ocs_flipped": ocs.is_ocs_flipped(extrusion),
        "note": None if etype in _OCS_TYPES or etype in ("LINE", "INSERT")
        else "该实体类型的坐标系约定未内置，坐标按原值返回",
    }


def diagnose(path: str | None, handle: str | None = None,
             backend: str = "auto", max_block_depth: int = 5) -> dict[str, Any]:
    """主入口：返回 {document, space, entity, geometry_wcs, transform_chain, hints, warnings}。"""
    if path is None or not str(path).strip():
        if handle:
            raise CadCalcError(
                ErrorCode.BACKEND_UNAVAILABLE,
                "仅凭 handle 定位对象需要 COM 后端（读取当前活动文档），"
                "该后端将于 Phase 5 提供。",
                remediation="DXF 诊断请同时提供 path 与 handle；或等待 Phase 5 的 COM 后端。",
            )
        raise invalid_argument_error("path 与 handle 至少提供其一（DXF 诊断必须提供 path）。")
    if max_block_depth < 1:
        raise invalid_argument_error("max_block_depth 必须 ≥ 1。")

    # 复用现有读取：哈希/单位/警告/实体（space=both 以覆盖图纸空间对象）
    snapshot = load_drawing(path, backend=backend,
                            filters=EntityFilter(space="both"))
    p = Path(snapshot.source_path or path)
    raw_doc = _open_raw(p)

    warnings: list[str] = list(snapshot.warnings)

    def _hdr(key):
        try:
            return raw_doc.header.get(key, None)
        except Exception:
            return None

    insunits_raw = _hdr("$INSUNITS")
    measurement = _hdr("$MEASUREMENT")
    ltscale = _hdr("$LTSCALE")

    document = {
        "file_path": str(p),
        "drawing_hash": snapshot.drawing_hash,
        "insunits": insunits_raw,
        "measurement": measurement,
        "ltscale": ltscale,
        "active_document_title": p.stem,  # DXF 文件场景：无活动文档概念，取文件名
        "is_xref_owner": False,  # 直接诊断主文档；句柄属 xref 时见 entity.is_in_xref
    }
    if snapshot.unit is None:
        warnings.append("INSUNITS 未知/非公制：单位原样返回，不做猜测；"
                        "调用方假设单位可能与图纸不一致（见 hints）。")

    entity_section: dict[str, Any] | None = None
    space_section: dict[str, Any] | None = None
    geometry_section: dict[str, Any] | None = None
    chain_section: list[dict] = []
    hints: list[str] = []

    if handle:
        rec, containing_block = _find_record(snapshot, handle)
        raw = _raw_entity(raw_doc, handle)
        if rec is None:
            warnings.append(f"句柄 {handle} 未在主文档（含块定义）中找到。")
            entity_section = None
        else:
            is_in_xref = bool(containing_block and containing_block.is_xref)
            entity_section = {
                "handle": rec.handle,
                "dxftype": rec.entity_type,
                "layer": rec.layer,
                "owner_document": (containing_block.name if is_in_xref
                                   else str(p)),
                "is_proxy_entity": rec.entity_type in _PROXY_TYPES,
                "is_in_xref": is_in_xref,
                "is_in_block_definition": containing_block is not None,
            }

            kind = "paper" if rec.paper_space else "model"
            layout_name = None
            if rec.paper_space:
                try:
                    for lay in raw_doc.layouts:
                        if lay.name.lower() == "model":
                            continue
                        if any(getattr(e.dxf, "handle", "") == handle for e in lay):
                            layout_name = lay.name
                            break
                except Exception:
                    pass
                if layout_name is None:
                    warnings.append("图纸空间对象无法确定所属布局名。")
            else:
                layout_name = "Model"
            vp = _viewport_for(kind, layout_name, raw_doc)
            if vp is None or any(v is None for k, v in vp.items()
                                 if k in ("view_center",)):
                warnings.append("视口参数部分未知（文件层不可得，未知字段为 null）。")
            space_section = {"kind": kind, "layout_name": layout_name,
                             "viewport": vp}

            chain: list[dict] = []
            chain_truncated = False
            multiple = False
            if containing_block is not None:
                chain, chain_truncated, multiple = _build_chain(
                    snapshot, containing_block.name, max_block_depth)
                if multiple:
                    warnings.append(
                        f"块 {containing_block.name} 被多处引用：模型空间位置取决于具体 "
                        "INSERT，以下变换链取第一条。")
                if chain_truncated:
                    warnings.append(
                        f"块嵌套深度超过 max_block_depth={max_block_depth}，"
                        "变换链被截断（truncated=true），WCS 坐标不完整。")
            chain_section = chain
            geometry_section = _geometry_wcs(rec, raw, chain)

            # hints：仅基于证据
            if kind == "paper":
                hints.append("对象位于图纸空间，其坐标不可直接用于模型空间绘制")
            if is_in_xref:
                hints.append("对象位于外部参照内，句柄不属于当前文档")
            if entity_section["is_proxy_entity"]:
                hints.append("代理实体（第三方应用，如天正），几何可能不可读")
            if ocs.is_ocs_flipped(geometry_section.get("ocs_extrusion")):
                hints.append("OCS extrusion 为 (0,0,-1) 型（Z 负向），存在镜像，"
                             "需变换到 WCS")
            if containing_block is not None and not chain:
                hints.append("对象位于块定义内，但未发现任何 INSERT 引用链"
                             "（可能仅存在于定义中）")
            for t in chain:
                if abs(float(t.get("rotation") or 0.0)) > 1e-9:
                    hints.append(f"块参照 {t['block_name']} 旋转 "
                                 f"{t['rotation']}°，局部坐标需经变换链换算")
                    break
            for t in chain:
                sc = (t.get("xscale"), t.get("yscale"), t.get("zscale"))
                if t.get("mirror_flag"):
                    hints.append(f"块参照 {t['block_name']} 存在负缩放"
                                 f"（{sc}），含镜像变换")
                    break
                if any(abs(float(s or 1.0) - 1.0) > 1e-9 for s in sc):
                    hints.append(f"块参照 {t['block_name']} 缩放 {sc}，"
                                 "局部尺寸需乘以缩放")
                    break
            if snapshot.unit is None:
                hints.append("INSUNITS 与调用方假设单位不一致的风险存在"
                             "（图纸单位未知，未做猜测）")
            if chain_truncated:
                hints.append("变换链被 max_block_depth 截断，深层数据未诊断")
    else:
        space_section = None
        warnings.append("未提供 handle：仅返回文档级诊断（entity/geometry/chain 为 null）。")

    return {
        "document": document,
        "space": space_section,
        "entity": entity_section,
        "geometry_wcs": geometry_section,
        "transform_chain": chain_section,
        "hints": hints,
        "warnings": warnings,
        "chain_truncated": any("max_block_depth" in w for w in warnings),
        "drawing_hash": snapshot.drawing_hash,
        "truncated_read": snapshot.truncated,
    }

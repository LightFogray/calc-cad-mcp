"""cad_calc/adapters/dxf_adapter.py — DxfFileAdapter：基于 ezdxf 的离线 DXF 读取。

- 使用 ezdxf 的 recover 模式读取（可容忍轻微损坏；审计结果计入 warnings）；
- 支持实体：LINE / CIRCLE / ARC / POINT / LWPOLYLINE / POLYLINE / INSERT / TEXT /
  MTEXT / DIMENSION；其余类型登记但 geometry=None + 逐实体 warning（不静默丢弃）；
- 圆弧以原始参数（bulge / 角度）保存，不做预离散；离散发生在 Phase 2 计算期；
- 外部参照仅登记不展开，并产生快照级 warning；
- 明确限制：ezdxf 不是 DWG 转换器（由 load_drawing 在入口处拒绝 DWG）。
"""

from __future__ import annotations

import itertools
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import ezdxf
from ezdxf import recover

from .. import __version__
from ..core.errors import CadCalcError, ErrorCode
from ..core.hashing import file_sha256, snapshot_geometry_hash
from ..core.jsonlog import emit
from ..core.models import (
    ArcGeom,
    BlockDefinition,
    CircleGeom,
    DimensionGeom,
    DrawingSnapshot,
    EntityFilter,
    EntityRecord,
    ExternalRef,
    Geometry,
    HashMode,
    InsertGeom,
    LayerInfo,
    LineGeom,
    MTextGeom,
    Point3,
    PointGeom,
    PolylineGeom,
    PolylineVertex,
    SourceType,
    TextGeom,
    Transform,
)
from ..core.units import detect_unit, resolve_unit
from .base import DrawingAdapter

#: 支持几何建模的实体类型
_SUPPORTED_TYPES = {
    "LINE", "CIRCLE", "ARC", "POINT",
    "LWPOLYLINE", "POLYLINE",
    "INSERT", "TEXT", "MTEXT", "DIMENSION",
}

#: DIMENSION dimtype 低 3 位 → 类型名
_DIM_TYPES = {
    0: "linear", 1: "aligned", 2: "angular", 3: "diameter",
    4: "radius", 5: "angular3p", 6: "ordinate",
}

_NOHANDLE_SEQ = itertools.count(1)

try:  # ezdxf 文本工具：展开 %%d 等转义 / 去除 MTEXT 格式码
    from ezdxf.tools.text import plain_mtext, plain_text
except Exception:  # pragma: no cover - 极旧版本 ezdxf 的降级路径
    plain_mtext = None
    plain_text = None


def _plain_t(s: str) -> str:
    return plain_text(s) if (plain_text and s) else (s or "")


def _plain_mt(s: str) -> str:
    return plain_mtext(s) if (plain_mtext and s) else (s or "")


def _max_entities() -> int:
    try:
        return int(os.environ.get("CAD_CALC_MAX_ENTITIES", "200000"))
    except ValueError:
        return 200_000


class _Budget:
    """实体数预算：超出即截断并置 exceeded 标志（写入 warnings，绝不静默）。"""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0
        self.exceeded = False

    def spend(self, n: int = 1) -> bool:
        if self.exceeded or self.used + n > self.limit:
            self.exceeded = True
            return False
        self.used += n
        return True


# ───────────────────────── DXF 取值小工具 ─────────────────────────


def _try(ns, key: str, default=None):
    try:
        v = getattr(ns, key)
    except Exception:
        return default
    return default if v is None else v


def _f(ns, key: str, default: float) -> float:
    v = _try(ns, key, default)
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def _i(ns, key: str, default: int) -> int:
    v = _try(ns, key, default)
    try:
        return int(v)
    except (TypeError, ValueError):
        return int(default)


def _pt(v) -> Point3:
    try:
        return Point3(x=float(v[0]), y=float(v[1]), z=float(v[2]) if len(v) > 2 else 0.0)
    except (TypeError, ValueError, IndexError):
        # Vec3 或普通对象属性兜底
        return Point3(x=float(getattr(v, "x", 0.0)), y=float(getattr(v, "y", 0.0)),
                      z=float(getattr(v, "z", 0.0)))


def _std_extrusion(ns) -> Point3 | None:
    """OCS 法向；标准 (0,0,1) 返回 None，非标准返回向量（调用方记 warning）。"""
    v = _try(ns, "extrusion")
    if v is None:
        return None
    try:
        vx, vy, vz = float(v[0]), float(v[1]), float(v[2])
    except (TypeError, ValueError, IndexError):
        return None
    if abs(vx) < 1e-12 and abs(vy) < 1e-12 and abs(vz - 1.0) < 1e-9:
        return None
    return Point3(x=vx, y=vy, z=vz)


def _flag_value(obj, name: str) -> bool:
    """读取布尔标志；兼容属性（如 Block.is_layout_block）与方法（如 Layer.is_frozen()）两态。"""
    v = getattr(obj, name, None)
    if v is None:
        return False
    if callable(v):
        try:
            return bool(v())
        except Exception:
            return False
    return bool(v)


# ───────────────────────── 实体转换 ─────────────────────────


def _convert_entity(e, etype: str, handle: str, paper: bool, warns: list[str]) -> EntityRecord:
    dxf = e.dxf
    layer = _try(dxf, "layer") or "0"
    color = _try(dxf, "color")
    linetype = _try(dxf, "linetype")
    kwargs = {
        "handle": handle,
        "entity_type": etype,
        "layer": str(layer),
        "color": int(color) if isinstance(color, (int, float)) else None,
        "linetype": str(linetype) if linetype is not None else None,
        "paper_space": paper,
    }
    closed: bool | None = None

    if etype == "LINE":
        geom: Geometry | None = LineGeom(start=_pt(dxf.start), end=_pt(dxf.end))

    elif etype == "CIRCLE":
        geom = CircleGeom(center=_pt(dxf.center), radius=_f(dxf, "radius", 0.0))

    elif etype == "ARC":
        extr = _std_extrusion(dxf)
        if extr is not None:
            warns.append(f"ARC {handle} 的 OCS 法向非 (0,0,1)，弧平面不在 WCS，几何参数按原值保存。")
        geom = ArcGeom(
            center=_pt(dxf.center),
            radius=_f(dxf, "radius", 0.0),
            start_angle_deg=_f(dxf, "start_angle", 0.0),
            end_angle_deg=_f(dxf, "end_angle", 0.0),
            extrusion=extr,
        )

    elif etype == "POINT":
        geom = PointGeom(location=_pt(dxf.location))

    elif etype == "LWPOLYLINE":
        elev = _f(dxf, "elevation", 0.0)
        try:
            pts = e.get_points("xyb")
        except Exception:
            pts = []
        verts = [
            PolylineVertex(point=Point3(x=float(x), y=float(y), z=elev), bulge=float(b or 0.0))
            for x, y, b in pts
        ]
        is_closed = bool(getattr(e, "closed", False))
        geom = PolylineGeom(
            vertices=verts,
            closed=is_closed,
            has_arcs=any(abs(v.bulge) > 1e-12 for v in verts),
        )
        closed = is_closed
        extr = _std_extrusion(dxf)
        if extr is not None:
            warns.append(f"LWPOLYLINE {handle} 的 OCS 法向非 (0,0,1)，坐标按原值保存。")

    elif etype == "POLYLINE":
        verts: list[PolylineVertex] = []
        for v in getattr(e, "vertices", []) or []:
            loc = _pt(v.dxf.location)
            verts.append(PolylineVertex(point=loc, bulge=_f(v.dxf, "bulge", 0.0)))
        # is_closed 在 ezdxf 1.4.x 为属性（更早版本为方法）；标志位兜底：bit1=闭合，bit8=3D
        raw_closed = getattr(e, "is_closed", False)
        if callable(raw_closed):
            raw_closed = raw_closed()
        flags = _i(dxf, "flags", 0)
        is_closed = bool(raw_closed) or bool(flags & 1)
        is_3d = bool(getattr(e, "is_3d_polyline", False)) or bool(flags & 8)
        geom = PolylineGeom(
            vertices=verts,
            closed=is_closed,
            has_arcs=any(abs(v.bulge) > 1e-12 for v in verts),
            mode="3d" if is_3d else "2d",
        )
        closed = is_closed

    elif etype == "INSERT":
        ig = InsertGeom(
            name=str(_try(dxf, "name", "")),
            insert_point=_pt(dxf.insert),
            rotation_deg=_f(dxf, "rotation", 0.0),
            scale=Point3(
                x=_f(dxf, "xscale", 1.0), y=_f(dxf, "yscale", 1.0), z=_f(dxf, "zscale", 1.0)
            ),
            column_count=max(1, _i(dxf, "column_count", 1)),
            row_count=max(1, _i(dxf, "row_count", 1)),
            column_spacing=_f(dxf, "column_spacing", 0.0),
            row_spacing=_f(dxf, "row_spacing", 0.0),
        )
        attributes: dict[str, str] = {}
        for a in getattr(e, "attribs", None) or []:
            tag = _try(a.dxf, "tag")
            if tag is not None:
                # 空串保留（DAT-002 空值检测依据）；缺失键 = 未提供该属性
                attributes[str(tag)] = str(_try(a.dxf, "text", "") or "")
        return EntityRecord(
            geometry=ig,
            closed=None,
            attributes=attributes,
            transform=Transform(
                insert_point=ig.insert_point, rotation_deg=ig.rotation_deg, scale=ig.scale
            ),
            **kwargs,
        )

    elif etype == "TEXT":
        geom = TextGeom(
            insert_point=_pt(dxf.insert),
            height=_f(dxf, "height", 0.0),
            rotation_deg=_f(dxf, "rotation", 0.0),
            text=_plain_t(str(_try(dxf, "text", "") or "")),
            style_name=_try(dxf, "style"),
        )

    elif etype == "MTEXT":
        geom = MTextGeom(
            insert_point=_pt(dxf.insert),
            height=_f(dxf, "char_height", 0.0),
            rotation_deg=_f(dxf, "rotation", 0.0),
            text=_plain_mt(str(getattr(e, "text", "") or "")),
            style_name=_try(dxf, "style"),
        )

    elif etype == "DIMENSION":
        pts: list[Point3] = []
        for key in ("defpoint", "defpoint2", "defpoint3", "defpoint4", "defpoint5"):
            v = _try(dxf, key)
            if v is not None:
                pts.append(_pt(v))
        meas = _try(dxf, "measurement")
        override = _try(dxf, "text")
        geom = DimensionGeom(
            dim_type=_DIM_TYPES.get(_i(dxf, "dimtype", 0) & 7, "unknown"),
            defpoints=pts,
            measurement=float(meas) if isinstance(meas, (int, float)) else None,
            text_override=str(override) if override not in (None, "", "<>") else None,
        )

    else:
        geom = None

    return EntityRecord(geometry=geom, closed=closed, **kwargs)


def _safe_convert(e, paper: bool, sink_warns: list[str]) -> EntityRecord:
    etype = str(e.dxftype()).upper()
    handle = ""
    try:
        handle = str(e.dxf.handle)
    except Exception:
        pass
    if not handle:
        handle = f"NOHANDLE-{next(_NOHANDLE_SEQ)}"
    warns: list[str] = []
    try:
        rec = _convert_entity(e, etype, handle, paper, warns)
    except Exception as exc:
        rec = EntityRecord(
            handle=handle,
            entity_type=etype,
            layer="0",
            geometry=None,
            paper_space=paper,
            warnings=[f"实体转换失败（{type(exc).__name__}: {exc}），仅登记。"],
        )
    else:
        if etype not in _SUPPORTED_TYPES:
            warns.append(f"实体类型 {etype} 暂不支持几何建模，仅登记计数。")
    rec.warnings.extend(warns)
    sink_warns.extend(f"{etype} {handle}: {w}" if not w.startswith(etype) else w for w in warns)
    return rec


def _match(rec: EntityRecord, filt: EntityFilter) -> bool:
    if filt.entity_types is not None:
        if rec.entity_type not in {t.upper() for t in filt.entity_types}:
            return False
    if filt.layers is not None:
        wanted = {name.casefold() for name in filt.layers}
        if rec.layer.casefold() not in wanted:
            return False
    if filt.block_names is not None:
        wanted = {b.casefold() for b in filt.block_names}
        if rec.entity_type != "INSERT":
            return False
        name = rec.geometry.name if rec.geometry is not None else ""
        if str(name).casefold() not in wanted:
            return False
    if filt.has_attributes is not None:
        has = bool(rec.attributes)
        if has is not filt.has_attributes:
            return False
    return True


# ───────────────────────── 适配器主体 ─────────────────────────


class DxfFileAdapter(DrawingAdapter):
    backend_name = "dxf"

    def read(
        self,
        path: Path,
        unit: str | None = None,
        filters: EntityFilter | None = None,
    ) -> DrawingSnapshot:
        t0 = time.perf_counter()
        p = Path(path)
        file_hash = file_sha256(p)
        try:
            doc, auditor = recover.readfile(str(p))
        except Exception as exc:
            raise CadCalcError(
                ErrorCode.PARSE_FAILED,
                f"无法解析 DXF 文件：{exc}",
                remediation="确认文件为有效 DXF（文本格式）；DWG 请先转换为 DXF。",
                context={"path": str(p)},
            ) from exc

        warnings: list[str] = []
        try:
            if auditor is not None and (auditor.errors or auditor.fixes):
                warnings.append(
                    f"DXF 审计：{len(auditor.errors)} 处错误、{len(auditor.fixes)} 处自动修复"
                    "（recover 模式，损坏实体可能被丢弃）。"
                )
        except Exception:
            pass
        if str(doc.dxfversion) < "AC1021":  # 早于 R2007：非 Unicode 编码
            rel = getattr(doc, "acad_release", doc.dxfversion)
            warnings.append(
                f"旧版 DXF（{rel}）依赖代码页编码，中文文字可能异常，请人工抽查。"
            )

        detected = detect_unit(doc.header.get("$INSUNITS", None))
        final_unit, unit_source, unit_warns = resolve_unit(unit, detected)
        warnings.extend(unit_warns)

        filt = filters or EntityFilter()
        budget = _Budget(_max_entities())

        layers = self._read_layers(doc, warnings)
        blocks, xrefs = self._read_blocks(doc, budget, warnings)
        entities, layouts = self._read_spaces(doc, filt, budget, warnings)

        if budget.exceeded:
            warnings.append(
                f"实体数超过 CAD_CALC_MAX_ENTITIES={budget.limit}，读取结果已截断；"
                "可调大该环境变量后重读。"
            )
        if xrefs:
            warnings.append(
                f"检测到 {len(xrefs)} 个外部参照：仅登记、未展开，结果只基于主图。"
            )

        counts: dict[str, int] = {}
        for rec in entities:
            counts[rec.entity_type] = counts.get(rec.entity_type, 0) + 1

        snap = DrawingSnapshot(
            source_path=str(p),
            source_type=SourceType.DXF,
            drawing_hash=file_hash,
            hash_mode=HashMode.FILE_CONTENT,
            unit=final_unit,
            unit_source=unit_source,
            layers=layers,
            entities=entities,
            block_definitions=blocks,
            external_refs=xrefs,
            entity_count_by_type=counts,
            layouts=layouts,
            truncated=budget.exceeded,
            read_at=datetime.now(timezone.utc),
            reader_version=f"cad-calc/{__version__}; ezdxf/{ezdxf.__version__}",
            warnings=warnings,
        )
        snap.geometry_hash = snapshot_geometry_hash(snap)

        emit(
            "drawing.read",
            backend="dxf",
            path=str(p),
            drawing_hash=file_hash,
            geometry_hash=snap.geometry_hash,
            unit=(final_unit.value if final_unit else None),
            unit_source=unit_source,
            entities=len(entities),
            blocks=len(blocks),
            layers=len(layers),
            warnings=len(warnings),
            duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            reader_version=snap.reader_version,
        )
        return snap

    # ───────────────── 子读取器 ─────────────────

    def _read_layers(self, doc, warnings: list[str]) -> list[LayerInfo]:
        out: list[LayerInfo] = []
        try:
            layer_iter = list(doc.layers)
        except Exception:
            warnings.append("图层表读取失败。")
            return out
        for lyr in layer_iter:
            try:
                out.append(
                    LayerInfo(
                        name=str(_try(lyr.dxf, "name", "?")),
                        color=_i(lyr.dxf, "color", 7),
                        linetype=_try(lyr.dxf, "linetype"),
                        frozen=_flag_value(lyr, "is_frozen"),
                        off=_flag_value(lyr, "is_off"),
                        locked=_flag_value(lyr, "is_locked"),
                        plottable=True if _try(lyr.dxf, "plot") is None
                        else bool(_try(lyr.dxf, "plot")),
                    )
                )
            except Exception:
                warnings.append(f"图层 {_try(lyr.dxf, 'name', '?')} 信息读取不完整。")
        return out

    def _read_blocks(self, doc, budget: _Budget, warnings: list[str]):
        blocks: list[BlockDefinition] = []
        xrefs: list[ExternalRef] = []
        try:
            blk_iter = list(doc.blocks)
        except Exception:
            warnings.append("块定义表读取失败。")
            return blocks, xrefs
        for bl in blk_iter:
            # doc.blocks 迭代 BlockLayout；BLOCK 实体（含 base_point/flags/xref_path）在 .block
            be = getattr(bl, "block", None)
            if be is None:
                continue
            if _flag_value(be, "is_layout_block"):
                continue
            ents: list[EntityRecord] = []
            tags: list[str] = []
            inner_warns: list[str] = []
            try:
                members = list(bl)
            except Exception:
                members = []
                inner_warns.append(f"块 {bl.name} 内部实体枚举失败。")
            if not budget.spend(1 + len(members)):
                warnings.append(f"读取块 {bl.name} 时超出实体预算，该块内容被截断。")
                members = []
            for e in members:
                etype = str(e.dxftype()).upper()
                if etype == "ATTDEF":
                    tag = _try(e.dxf, "tag")
                    if tag is not None:
                        tags.append(str(tag))
                    continue  # ATTDEF 记录于 attribute_tags，不算几何实体
                rec = _safe_convert(e, False, inner_warns)
                rec.block_name = str(bl.name)
                ents.append(rec)
            is_xref = _flag_value(be, "is_xref")
            handle = _try(be.dxf, "handle")
            blocks.append(
                BlockDefinition(
                    name=str(bl.name),
                    handle=str(handle) if handle else None,
                    base_point=_pt(_try(be.dxf, "base_point", (0.0, 0.0, 0.0))),
                    entities=ents,
                    attribute_tags=tags,
                    is_xref=is_xref,
                    warnings=inner_warns,
                )
            )
            if is_xref:
                xrefs.append(
                    ExternalRef(
                        name=str(bl.name),
                        path=_try(be.dxf, "xref_path"),
                        note="外部参照仅登记，未展开几何。",
                    )
                )
        return blocks, xrefs

    def _read_spaces(self, doc, filt: EntityFilter, budget: _Budget, warnings: list[str]):
        entities: list[EntityRecord] = []
        sink: list[str] = []
        spaces: list[tuple[object, bool]] = []
        layouts: list[str] = []
        try:
            names = list(doc.layouts.names())
        except Exception:
            names = ["Model"]
            warnings.append("布局表读取失败，仅读取模型空间。")
        layouts = list(names)
        if filt.space in ("model", "both"):
            spaces.append((doc.modelspace(), False))
        if filt.space in ("paper", "both"):
            for name in names:
                if str(name).lower() == "model":
                    continue
                try:
                    spaces.append((doc.layouts.get(name), True))
                except Exception:
                    warnings.append(f"布局 {name} 读取失败。")
        for space, is_paper in spaces:
            try:
                iterator = list(space)
            except Exception:
                warnings.append("某空间实体枚举失败。")
                continue
            for e in iterator:
                if not budget.spend():
                    break
                rec = _safe_convert(e, is_paper, sink)
                if _match(rec, filt):
                    entities.append(rec)
        # sink 中的逐实体 warning 数量可能很大，压缩为计数 + 保留前 20 条
        if sink:
            head = "; ".join(sink[:20])
            warnings.append(f"逐实体警告 {len(sink)} 条（前 20 条）：{head}")
        return entities, layouts

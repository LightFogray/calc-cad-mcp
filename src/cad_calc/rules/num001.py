"""rules/num001.py — NUM-001：计算面积与外部清单比对（CSV/XLSX）。

硬性要求（Phase 3 决策点 5）：
- 单位必须显式：图纸单位（快照或参数）与清单单位（manifest_unit）均不可缺；
- CSV 默认 utf-8-sig，失败提示 gbk；delimiter 可配；
- XLSX 缺省取第一个 sheet 并回显实际名称；header_row 可配；
  合并单元格/多级表头直接报错，不猜测；
- 数值解析失败行单独输出行号与原文，不静默跳过、不当 0；
- 行数超过 max_rows → 拒绝比对（不截断）；
- handle 与业务主键二选一；业务主键重复（清单侧或图内侧）→ 拒绝并列出；
- 未闭合/自交/无效边界 → 前置问题单独输出，不参与数值差值；
- truncated=true → 拒绝全称总面积比对（结构化拒绝）；
- 每条数值结论携带：计算面积、清单面积、差值、相对误差、holes_mode、
  drawing_hash（engine 注入）、清单文件哈希（extra_params）。
"""

from __future__ import annotations

import csv
from pathlib import Path

from pydantic import BaseModel, ConfigDict, model_validator

from ..core.hashing import file_sha256
from ..core.models import InsertGeom, LengthUnit, PolylineStatus, Severity
from ..core.units import to_sq_meters
from ..geometry import compute_polygons
from .schema import IssueDraft


class ManifestAreaParams(BaseModel):
    model_config = ConfigDict(extra="ignore")

    manifest_path: str
    id_type: str = "handle"            # handle | attribute
    attribute_tag: str | None = None   # id_type=attribute 时必填
    col_id: str = "handle"
    col_layer: str | None = None
    col_area: str = "area"
    manifest_unit: str = "mm"          # mm|cm|m，显式
    unit: str | None = None            # 图纸单位显式覆盖（快照未知时必须给）
    rel_tol: float = 0.02
    abs_tol: float = 0.01              # m²
    holes_mode: str = "none"           # none | auto
    tolerance: float = 0.01            # 含弧离散容差（图纸单位）
    csv_encoding: str = "utf-8-sig"
    csv_delimiter: str = ","
    xlsx_sheet: str | None = None
    header_row: int = 1
    max_rows: int = 10000

    @model_validator(mode="after")
    def _validate(self):
        if self.id_type not in ("handle", "attribute"):
            raise ValueError("id_type 仅接受 handle/attribute")
        if self.id_type == "attribute" and not (self.attribute_tag or "").strip():
            raise ValueError("id_type=attribute 时必须提供 attribute_tag")
        if self.manifest_unit not in ("mm", "cm", "m"):
            raise ValueError("manifest_unit 必须显式为 mm/cm/m")
        if self.rel_tol < 0 or self.abs_tol < 0:
            raise ValueError("容差必须 ≥ 0")
        if self.holes_mode not in ("none", "auto"):
            raise ValueError("holes_mode 仅接受 none/auto")
        if self.header_row < 1:
            raise ValueError("header_row 必须 ≥ 1")
        if self.max_rows < 1:
            raise ValueError("max_rows 必须 ≥ 1")
        return self


def _refusal(message: str, **extra) -> IssueDraft:
    return IssueDraft(message=message, severity=Severity.ERROR,
                      extra_params=extra or {"refused": True})


def _read_manifest(p: ManifestAreaParams):
    """返回 (rows, sheet_name, warnings) 或抛 ValueError（带明确原因）。"""
    path = Path(p.manifest_path)
    if not path.is_file():
        raise ValueError(f"清单文件不存在：{path}")
    rows: list[dict] = []
    warnings: list[str] = []
    sheet_name = None
    if path.suffix.lower() == ".csv":
        text = None

        try:
            text = path.read_text(encoding=p.csv_encoding)
        except UnicodeDecodeError:
            try:
                text = path.read_text(encoding="gbk")
            except UnicodeDecodeError as exc:
                raise ValueError(
                    f"CSV 解码失败（已尝试 {p.csv_encoding} 与 gbk）：{exc}"
                ) from exc
            warnings.append(f"CSV 以 {p.csv_encoding} 解码失败，改用 gbk 成功。")
        reader = csv.DictReader(text.splitlines(), delimiter=p.csv_delimiter)
        if reader.fieldnames is None:
            raise ValueError("CSV 无表头行")
        header = [h.strip() for h in reader.fieldnames]
        for idx, raw in enumerate(reader, start=2):  # 1 是表头
            rows.append({"_row": idx,
                         **{k.strip(): v for k, v in raw.items()}})
        return rows, None, warnings, header
    elif path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        from openpyxl.cell.cell import MergedCell
        # 常规模式（非 read_only）：MergedCell 检测需要真实单元格对象；
        # 清单体量受 max_rows 约束，性能可接受
        wb = load_workbook(path, data_only=True)
        try:
            if p.xlsx_sheet is not None:
                if p.xlsx_sheet not in wb.sheetnames:
                    raise ValueError(
                        f"XLSX 中不存在 sheet：{p.xlsx_sheet}"
                        f"（可用：{wb.sheetnames}）")
                ws = wb[p.xlsx_sheet]
            else:
                ws = wb.worksheets[0]
            sheet_name = ws.title
            it = ws.iter_rows()
            hr = p.header_row
            header = None
            row_cursor = 0
            for r in it:
                row_cursor += 1
                if row_cursor == hr:
                    if any(isinstance(c, MergedCell) for c in r):
                        raise ValueError(
                            f"表头行（第 {hr} 行）存在合并单元格："
                            "多级表头不支持，请提供规整单行表头")
                    header = [("" if c.value is None else str(c.value).strip())
                              for c in r]
                    break
            if header is None:
                raise ValueError(f"header_row={hr} 超出 sheet 行数")
            for r in it:
                row_cursor += 1
                vals = [("" if c.value is None else str(c.value))
                        for c in r]
                rows.append({"_row": row_cursor,
                             **dict(zip(header, vals))})
        finally:
            wb.close()
        return rows, sheet_name, warnings, header
    raise ValueError(f"不支持的清单格式：{path.suffix}（仅 csv/xlsx）")


def check_manifest_area(snapshot, target, params, ctx) -> list[IssueDraft]:
    p = ManifestAreaParams.model_validate(params or {})
    out: list[IssueDraft] = []

    # 0) 结构化拒绝：截断快照禁止全称总面积比对
    if ctx.truncated:
        return [_refusal(
            "NUM-001 拒绝执行：快照被截断（truncated=true），"
            "全称总面积比对不可信；请调大 CAD_CALC_MAX_ENTITIES 后重读。",
            refused="truncated")]

    # 1) 单位必须显式（图纸侧 + 清单侧）
    drawing_unit = p.unit or (ctx.unit.value if ctx.unit else None)
    if drawing_unit is None:
        return [_refusal(
            "NUM-001 拒绝执行：图纸单位未知且未显式提供 unit 参数（不猜测）。",
            refused="unit_unknown")]

    try:
        rows, sheet_name, read_warnings, header = _read_manifest(p)
    except ValueError as exc:
        return [_refusal(f"NUM-001 清单读取失败：{exc}", refused="manifest_error")]
    out.append(IssueDraft(
        message=f"NUM-001 备注：清单 {p.manifest_path}"
                + (f"（sheet={sheet_name}）" if sheet_name else "")
                + f"，表头 {header}，数据 {len(rows)} 行",
        severity=Severity.INFO,
        extra_params={"manifest_file_hash": file_sha256(p.manifest_path),
                      "manifest_sheet": sheet_name}))
    for w in read_warnings:
        out.append(IssueDraft(message=f"NUM-001 备注：{w}", severity=Severity.INFO))
    if len(rows) > p.max_rows:
        return [_refusal(
            f"NUM-001 拒绝执行：清单 {len(rows)} 行超过 max_rows={p.max_rows}"
            "（拒绝比对而非截断）。", refused="rows_exceeded")]

    # 2) 列映射检查
    for col in [p.col_id, p.col_area] + ([p.col_layer] if p.col_layer else []):
        if col not in header:
            out.append(_refusal(
                f"NUM-001 拒绝执行：列映射缺失——清单无列「{col}」（表头：{header}）",
                refused="column_missing"))
            return out

    # 3) 数值解析（失败行单独输出行号+原文）
    parsed: list[dict] = []
    for r in rows:
        raw_area = (r.get(p.col_area) or "").strip()
        try:
            parsed.append({"row": r["_row"], "id": (r.get(p.col_id) or "").strip(),
                           "layer": (r.get(p.col_layer) or "").strip() or None,
                           "area": float(raw_area)})
        except ValueError:
            out.append(IssueDraft(
                layer=None,
                expected=f"{p.col_area} 为数值",
                actual=f"原文 {raw_area!r}",
                message=f"清单第 {r['_row']} 行面积解析失败：{raw_area!r}"
                        f"（id={r.get(p.col_id)!r}）——单独列出，不当作 0",
                severity=Severity.ERROR))
    if not parsed:
        out.append(_refusal("NUM-001：清单无可解析数据行。", refused="no_data"))
        return out

    # 4) 主键唯一性（清单侧 + 图内侧）
    from collections import Counter
    dup_manifest = {v: c for v, c in Counter(r["id"] for r in parsed).items() if c > 1}
    if dup_manifest:
        out.append(_refusal(
            "NUM-001 拒绝执行：清单主键重复 "
            + "；".join(f"{k}×{v}" for k, v in sorted(dup_manifest.items())),
            refused="manifest_key_duplicate"))
        return out

    id_by_handle: dict[str, str] = {}
    if p.id_type == "attribute":
        value_to_handles: dict[str, list[str]] = {}
        for rec in snapshot.entities:
            if rec.entity_type == "INSERT" and isinstance(rec.geometry, InsertGeom):
                val = (rec.attributes.get(p.attribute_tag) or "").strip()
                if val:
                    value_to_handles.setdefault(val, []).append(rec.handle)
                    id_by_handle[rec.handle] = val
        dup_drawing = {v: hs for v, hs in value_to_handles.items() if len(hs) > 1}
        if dup_drawing:
            out.append(_refusal(
                "NUM-001 拒绝执行：图纸侧业务主键重复 "
                + "；".join(f"{v}→{hs}" for v, hs in sorted(dup_drawing.items())),
                refused="drawing_key_duplicate"))
            return out

    # 5) 面积计算（复用 Phase 2 引擎，含 holes_mode/tolerance）
    calc = compute_polygons(snapshot, layer=None, tolerance=p.tolerance,
                            holes_mode=p.holes_mode)
    items = {i.handle: i for i in calc.items if i.kind == "polygon"}

    # 图纸侧 id → handle
    if p.id_type == "handle":
        handle_to_id = {h: h for h in items}
    else:
        # 业务编号在（可能带属性的）INSERT 上，面积对象是多段线/圆：
        # 约定面积对象的 handle 即清单 id（attribute 模式下列表 id 需能映射到对象句柄）
        handle_to_id = dict(id_by_handle)
    manifest_ids = {r["id"] for r in parsed}
    calc_ids = set(handle_to_id.values())

    # 6) 缺项/多项
    missing_in_manifest = sorted(calc_ids - manifest_ids)
    extra_in_manifest = sorted(manifest_ids - calc_ids)
    if missing_in_manifest:
        out.append(IssueDraft(
            expected="清单覆盖全部计算对象", actual=f"缺 {len(missing_in_manifest)} 项",
            message=f"清单缺项（图纸有、清单无）：{missing_in_manifest[:20]}"
                    + ("…" if len(missing_in_manifest) > 20 else ""),
            severity=Severity.WARNING))
    if extra_in_manifest:
        out.append(IssueDraft(
            expected="清单 id 均能对应图纸对象",
            actual=f"多 {len(extra_in_manifest)} 项",
            message=f"清单多余项（清单有、图纸无）：{extra_in_manifest[:20]}"
                    + ("…" if len(extra_in_manifest) > 20 else ""),
            severity=Severity.WARNING))

    # 7) 逐对象比对
    stat = {"matched": 0, "passed": 0, "exceeded": 0, "pre": 0}
    for r in parsed:
        if r["id"] not in calc_ids:
            continue
        handle = r["id"] if p.id_type == "handle" else \
            next(h for h, i in handle_to_id.items() if i == r["id"])
        item = items.get(handle)
        if item is None:
            continue
        stat["matched"] += 1
        if item.status is not PolylineStatus.VALID:
            stat["pre"] += 1
            out.append(IssueDraft(
                handle=handle, layer=item.layer, entity_type=item.entity_type,
                expected="闭合且几何有效（方可参与面积比对）",
                actual=f"status={item.status.value}",
                message=f"前置问题：对象 {handle} 状态 {item.status.value}"
                        "（未闭合/自交/退化），不参与数值差值判定",
                severity=Severity.WARNING))
            continue
        manifest_m2 = to_sq_meters(r["area"], LengthUnit(p.manifest_unit))
        diff = item.area_m2 - manifest_m2
        rel = abs(diff) / manifest_m2 if manifest_m2 else float("inf")
        ok = rel <= p.rel_tol or abs(diff) <= p.abs_tol
        if ok:
            stat["passed"] += 1
            continue
        stat["exceeded"] += 1
        out.append(IssueDraft(
            handle=handle, layer=item.layer, entity_type=item.entity_type,
            position_x=item.centroid.x if item.centroid else None,
            position_y=item.centroid.y if item.centroid else None,
            expected=f"清单面积 {manifest_m2:.6g} m²（±rel {p.rel_tol} 或 |Δ|≤{p.abs_tol}）",
            actual=f"计算面积 {item.area_m2:.6g} m²",
            message=f"面积超差：计算 {item.area_m2:.9g} m² vs 清单 {manifest_m2:.9g} m²"
                    f"（差 {diff:+.6g}，相对 {rel:.4%}；holes_mode={p.holes_mode}；"
                    f"清单={p.manifest_path}）",
            extra_params={
                "manifest_file_hash": file_sha256(p.manifest_path),
                "calc_area_m2": item.area_m2,
                "manifest_area_m2": manifest_m2,
                "diff_m2": diff,
                "rel_err": rel,
                "holes_mode": p.holes_mode,
            }))
    out.append(IssueDraft(
        message=f"NUM-001 比对完成：匹配 {stat['matched']}，通过 {stat['passed']}，"
                f"超差 {stat['exceeded']}，前置问题 {stat['pre']}；"
                f"holes_mode={p.holes_mode}，清单单位 {p.manifest_unit}，"
                f"图纸单位 {drawing_unit}",
        severity=Severity.INFO,
        extra_params={"stats": stat, "holes_mode": p.holes_mode}))
    return out

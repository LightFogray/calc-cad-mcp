"""reporting/compute_export.py — CalcResult 的 xlsx / markdown 导出。

Excel 结构（决策点 6：effective_params 与 scope 必须写入报告）：
- Sheet「Params」：生效参数快照 + 作用域 + 绑定哈希 + 摘要；
- Sheet「Items」：逐条结果（按 mode 自动展平，含句柄/坐标/状态/近似标记）；
- Sheet「Errors」：单项失败清单（存在时）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl import Workbook

from ..core.models import CalcResult


def _flatten(item: dict, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in item.items():
        key = f"{prefix}{k}"
        if k == "centroid" and isinstance(v, dict):
            out["centroid_x_m"] = v.get("x")
            out["centroid_y_m"] = v.get("y")
        elif isinstance(v, dict):
            out.update(_flatten(v, prefix=f"{key}."))
        elif isinstance(v, list):
            out[key] = "; ".join(
                json_short(x) for x in v
            ) if not all(isinstance(x, (int, float)) for x in v) else str(v)
        else:
            out[key] = v
    return out


def json_short(v: Any) -> str:
    if isinstance(v, dict):
        inner = ",".join(f"{k}={json_short(x)}" for k, x in v.items())
        return f"{{{inner}}}"
    return str(v)


def _cell(v: Any) -> Any:
    """openpyxl 单元格安全值：列表/字典转字符串。"""
    if isinstance(v, (list, dict)):
        return json_short(v) if isinstance(v, dict) else "; ".join(json_short(x) for x in v)
    return v


def export_compute_xlsx(result: CalcResult, out: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Params"
    rows: list[tuple[str, Any]] = [
        ("drawing_hash（内容级绑定）", result.drawing_hash),
        ("file_hash（辅助溯源）", result.file_hash),
        ("hash_mode", result.hash_mode.value if result.hash_mode else None),
        ("mode", result.mode),
        ("unit", result.unit.value if result.unit else None),
        ("unit_source", result.unit_source),
        ("interrupted", result.interrupted),
        ("duration_ms", result.duration_ms),
    ]
    rows += [(f"scope.{k}", v) for k, v in result.scope.model_dump().items()]
    rows += [(f"effective_params.{k}", v)
             for k, v in result.effective_params.model_dump().items()]
    rows += [(f"summary.{k}", v) for k, v in result.summary.items()]
    for i, (k, v) in enumerate(rows, start=1):
        ws.cell(row=i, column=1, value=k)
        ws.cell(row=i, column=2, value=_cell(v))

    ws2 = wb.create_sheet("Items")
    flat_items = [_flatten(it.model_dump(mode="json")) for it in result.items]
    headers: list[str] = []
    for row in flat_items:
        for k in row:
            if k not in headers:
                headers.append(k)
    for c, h in enumerate(headers, start=1):
        ws2.cell(row=1, column=c, value=h)
    for r, row in enumerate(flat_items, start=2):
        for c, h in enumerate(headers, start=1):
            ws2.cell(row=r, column=c, value=_cell(row.get(h)))

    if result.errors:
        ws3 = wb.create_sheet("Errors")
        ws3.cell(row=1, column=1, value="handle")
        ws3.cell(row=1, column=2, value="code")
        ws3.cell(row=1, column=3, value="message")
        for r, e in enumerate(result.errors, start=2):
            ws3.cell(row=r, column=1, value=e.handle)
            ws3.cell(row=r, column=2, value=e.code)
            ws3.cell(row=r, column=3, value=e.message)

    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


_MD = """# 计算结果（{mode}）

- drawing_hash：`{hash}`
- 单位：{unit}（{unit_source}）
- 作用域：model_space_only={model_space_only} / xrefs_included={xrefs_included}
  / partial={partial} / truncated={truncated}
- 生效参数：{params}
- 条目：{n} 项；失败：{errors} 项；耗时 {ms} ms
{partial_note}
## 明细

{table}
"""


def export_compute_markdown(result: CalcResult, out: Path, source: str = "") -> Path:
    ep = result.effective_params.model_dump()
    partial_note = ""
    if result.scope.partial:
        partial_note = ("\n> ⚠️ 作用域不完整（partial）：以下为已读取部分的小计，"
                        "禁止当作全称总量使用。" + (f" {result.scope.note}" if result.scope.note else ""))
    lines = ["| handle/组 | 关键结果 | 状态/标记 |",
             "|---|---|---|"]
    for it in result.items:
        d = it.model_dump(mode="json")
        if d["kind"] == "polygon":
            key = d.get("handle", "")
            val = f"area={d.get('area_m2')} m² / perim={d.get('perimeter_m')} m"
            mark = f"{d.get('status')}" + (" / approx" if d.get("approx") else "")
        elif d["kind"] == "line_stats":
            key = str(d.get("group_key"))
            val = f"L={d.get('total_length_m')} m / n={d.get('segment_count')}"
            mark = ("partial" if d.get("partial") else "exact")
        else:
            key = d.get("block_name", "")
            val = f"refs={d.get('reference_count')} / nested={d.get('nested_instance_count')}"
            mark = "partial" if d.get("partial") else "ok"
        lines.append(f"| {key} | {val} | {mark} |")
    text = _MD.format(
        mode=result.mode,
        hash=result.drawing_hash,
        unit=(result.unit.value if result.unit else "None"),
        unit_source=result.unit_source,
        model_space_only=result.scope.model_space_only,
        xrefs_included=result.scope.xrefs_included,
        partial=result.scope.partial,
        truncated=result.scope.truncated,
        params=", ".join(f"{k}={v}" for k, v in ep.items() if v not in (None, False, "")),
        n=len(result.items),
        errors=len(result.errors),
        ms=result.duration_ms,
        partial_note=partial_note,
        table="\n".join(lines),
    )
    if source:
        text = f"- 图纸：`{source}`\n" + text
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out

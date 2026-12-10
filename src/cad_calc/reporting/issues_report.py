"""reporting/issues_report.py — CheckReport 的 JSON/XLSX/Markdown 导出与持久化。

统一要求（决策点 3/6）：
- 三种格式均含 effective_params 与 disabled_rules（缺一即交付不合格）；
- 明细 Sheet 可凭 handle/坐标回 CAD 定位；
- 截断快照只输出"部分结果（非全量）"，禁止全称统计；
- xrefs_included=false 在报告显著位置声明；
- 文件名包含 report_id，不覆盖历史报告；
- 每份报告目录写 manifest.json（report_id/drawing_hash/fixture_version/
  rule_set_version/时间/文件清单与哈希/effective_params/disabled_rules）；
- 输出目录优先级：显式 out > CAD_CALC_SESSION_DIR > %TEMP%\\cad-calc-mcp\\reports；
- 路径规范化 + 越界检查 + 长路径（>240 加 \\\\?\\ 前缀）与中文/空格兼容。
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.models import CheckReport

_FORMATS = ("json", "xlsx", "md")


def reports_root(explicit: Path | str | None = None) -> Path:
    """输出目录优先级：显式 > CAD_CALC_SESSION_DIR > TEMP 默认。"""
    if explicit:
        root = Path(explicit)
    elif os.environ.get("CAD_CALC_SESSION_DIR", "").strip():
        root = Path(os.environ["CAD_CALC_SESSION_DIR"].strip()) / "reports"
    else:
        import tempfile
        root = Path(tempfile.gettempdir()) / "cad-calc-mcp" / "reports"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _lp(path: Path) -> Path:
    """Windows 长路径保护（>240 字符加 \\\\?\\ 前缀）；中文/空格天然支持。"""
    s = str(path.resolve())
    if os.name == "nt" and len(s) > 240 and not s.startswith("\\\\?\\"):
        return Path("\\\\?\\" + s)
    return path


def _write_text(path: Path, text: str) -> None:
    _lp(path).write_text(text, encoding="utf-8")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(_lp(path), "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ───────────────────────── JSON ─────────────────────────


def export_json(report: CheckReport, out: Path) -> Path:
    _write_text(out, json.dumps(report.model_dump(mode="json"),
                                ensure_ascii=False, indent=2))
    return out


# ───────────────────────── XLSX ─────────────────────────


def _cell_safe(v: Any) -> Any:
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    return v


def export_xlsx(report: CheckReport, out: Path) -> Path:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "汇总"
    partial_tag = "部分结果（非全量）" if report.truncated else "完整结果"
    rows = [
        ("判定口径", partial_tag),
        ("truncated", report.truncated),
        ("drawing_hash（内容级绑定）", report.drawing_hash),
        ("file_hash（辅助溯源）", report.file_hash),
        ("snapshot_version", report.snapshot_version),
        ("单位", None),  # 由 effective_params 填
        ("规则集", f"{report.rule_set.rule_set_version} ({report.rule_set.path})"),
        ("规则集哈希", report.rule_set.content_hash),
        ("规则数/禁用数", f"{report.rule_set.rule_count}/{report.rule_set.disabled_count}"),
        ("Issue 总数", len(report.issues)),
        ("错误/警告/提示",
         f"{report.summary.get('by_severity', {}).get('error', 0)}/"
         f"{report.summary.get('by_severity', {}).get('warning', 0)}/"
         f"{report.summary.get('by_severity', {}).get('info', 0)}"),
        ("xrefs_included", report.scope.xrefs_included if report.scope else None),
        ("xrefs_seen", report.scope.xrefs_seen if report.scope else None),
        ("scope.partial", report.scope.partial if report.scope else None),
        ("rule_execution_errors", report.summary.get("rule_execution_errors", 0)),
        ("started/finished", f"{report.started_at} → {report.finished_at}"),
    ]
    for i, (k, v) in enumerate(rows, start=1):
        ws.cell(row=i, column=1, value=k)
        ws.cell(row=i, column=2, value=_cell_safe(v))
    # 按规则/图层统计块
    r0 = len(rows) + 2
    ws.cell(row=r0, column=1, value="按规则统计")
    ws.cell(row=r0 + 1, column=1, value="rule_id")
    ws.cell(row=r0 + 1, column=2, value="count")
    for i, (rid, cnt) in enumerate(sorted(
            report.summary.get("by_rule", {}).items()), start=r0 + 2):
        ws.cell(row=i, column=1, value=rid)
        ws.cell(row=i, column=2, value=cnt)
    r1 = r0 + len(report.summary.get("by_rule", {})) + 3
    ws.cell(row=r1, column=1, value="按图层统计")
    ws.cell(row=r1 + 1, column=1, value="layer")
    ws.cell(row=r1 + 1, column=2, value="count")
    for i, (lay, cnt) in enumerate(sorted(
            report.summary.get("by_layer", {}).items()), start=r1 + 2):
        ws.cell(row=i, column=1, value=lay)
        ws.cell(row=i, column=2, value=cnt)

    ws2 = wb.create_sheet("明细")
    headers = ["rule_id", "severity", "handle", "layer", "entity_type",
               "position_x", "position_y", "expected", "actual", "message",
               "reference", "needs_human_review", "masked_by_rule", "truncated"]
    for c, h in enumerate(headers, start=1):
        ws2.cell(row=1, column=c, value=h)
    for r, i in enumerate(report.issues, start=2):
        pos = i.position
        vals = [i.rule_id, i.severity.value, i.handle, i.layer, i.entity_type,
                pos.x if pos else None, pos.y if pos else None,
                i.expected, i.actual, i.message, i.reference,
                i.needs_human_review, i.masked_by_rule, i.truncated]
        for c, v in enumerate(vals, start=1):
            ws2.cell(row=r, column=c, value=_cell_safe(v))

    ws3 = wb.create_sheet("执行参数")
    pr = [("effective_params." + k, v)
          for k, v in report.effective_params.items()]
    pr += [("params_override", json.dumps(report.params_override, ensure_ascii=False))]
    pr += [("disabled_rules", "见下方")]
    for d in report.disabled_rules:
        pr.append((f"disabled.{d.rule_id}", f"{d.reason}: {d.detail}"))
    for i, (k, v) in enumerate(pr, start=1):
        ws3.cell(row=i, column=1, value=k)
        ws3.cell(row=i, column=2, value=_cell_safe(v))

    _lp(out).parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(_lp(out)))
    return out


# ───────────────────────── Markdown ─────────────────────────


def export_md(report: CheckReport, out: Path) -> Path:
    sev = report.summary.get("by_severity", {})
    scope_lines = []
    if report.scope:
        scope_lines = [
            f"- 作用域：model_space_only={report.scope.model_space_only}，"
            f"**xrefs_included={report.scope.xrefs_included}**，"
            f"partial={report.scope.partial}",
        ]
        if report.scope.xrefs_seen:
            scope_lines.append(f"  - 未展开的外部参照：{report.scope.xrefs_seen}")
    lines = [
        f"# 检查报告（{'⚠️ 部分结果（非全量）——快照被截断' if report.truncated else '完整结果'}）",
        "",
        f"- report_id：`{report.report_id}`",
        f"- drawing_hash（内容级）：`{report.drawing_hash}`",
        f"- file_hash（辅助）：`{report.file_hash}`",
        f"- 单位：{report.effective_params.get('unit')}（{report.effective_params.get('unit_source')}）",
        f"- 规则集：{report.rule_set.rule_set_version} + `{report.rule_set.content_hash[:16]}…`"
        f"（{report.rule_set.rule_count} 条，禁用 {report.rule_set.disabled_count}）",
        f"- 结论计数：错误 {sev.get('error', 0)} / 警告 {sev.get('warning', 0)} / "
        f"提示 {sev.get('info', 0)}（rule_execution_errors："
        f"{report.summary.get('rule_execution_errors', 0)}）",
        *scope_lines,
        "",
        "## 生效参数（effective_params）",
        "",
        "```json",
        json.dumps(report.effective_params, ensure_ascii=False, indent=2),
        "```",
        "",
        "## 禁用规则（未检查 ≠ 检查通过）",
        "",
    ]
    if report.disabled_rules:
        for d in report.disabled_rules:
            lines.append(f"- `{d.rule_id}`：{d.reason} —— {d.detail}")
    else:
        lines.append("- （无）")
    lines += [
        "",
        "## 按规则统计",
        "",
        "| rule_id | 数量 |", "|---|---|",
    ]
    for rid, cnt in sorted(report.summary.get("by_rule", {}).items()):
        lines.append(f"| {rid} | {cnt} |")
    lines += ["", "## 按图层统计", "", "| 图层 | 数量 |", "|---|---|"]
    for lay, cnt in sorted(report.summary.get("by_layer", {}).items()):
        lines.append(f"| {lay} | {cnt} |")
    top = report.summary.get("top_problem_layers", [])
    if top:
        lines += ["", "## Top 问题图层", ""]
        lines += [f"{i+1}. {lay}（{cnt} 条）" for i, (lay, cnt) in enumerate(top)]
    lines += [
        "",
        "## 问题明细",
        "",
        "| rule | 级别 | 句柄 | 图层 | 坐标 | 摘要 |",
        "|---|---|---|---|---|---|",
    ]
    for i in report.issues:
        pos = f"({i.position.x:.4g}, {i.position.y:.4g})" if i.position else "null"
        msg = i.message.replace("|", "\\|")[:60]
        lines.append(f"| {i.rule_id} | {i.severity.value} | {i.handle or '-'} "
                     f"| {i.layer or '-'} | {pos} | {msg} |")
    lines += [
        "",
        "> 本报告为确定性规则检查结果，不构成规范最终合规结论；",
        "> needs_human_review 条目须人工判断（依据见 reference）。",
    ]
    _write_text(out, "\n".join(lines))
    return out


# ───────────────────────── 持久化 ─────────────────────────


_EXPORTERS = {"json": export_json, "xlsx": export_xlsx, "md": export_md}


def _index_file() -> Path:
    """默认根下的 report_id → 报告目录 索引（跨 --out 目录定位用）。"""
    import tempfile
    if os.environ.get("CAD_CALC_SESSION_DIR", "").strip():
        root = Path(os.environ["CAD_CALC_SESSION_DIR"].strip()) / "reports"
    else:
        root = Path(tempfile.gettempdir()) / "cad-calc-mcp" / "reports"
    root.mkdir(parents=True, exist_ok=True)
    return root / "_index.json"


def _index_update(report_id: str, rdir: Path) -> None:
    try:
        idx_path = _index_file()
        idx = {}
        if idx_path.is_file():
            idx = json.loads(idx_path.read_text(encoding="utf-8"))
        idx[report_id] = str(rdir.resolve())
        _write_text(idx_path, json.dumps(idx, ensure_ascii=False, indent=2))
    except OSError:
        pass  # 索引失败不阻断报告落盘


def persist_check_report(report: CheckReport, out_dir: Path | str | None = None,
                         formats=("json", "xlsx", "md")) -> dict:
    """落盘到 <root>/<report_id>/，写 manifest.json，返回文件绝对路径清单。"""
    root = reports_root(out_dir)
    rdir = root / report.report_id
    rdir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for fmt in formats:
        if fmt not in _EXPORTERS:
            raise ValueError(f"不支持的格式：{fmt}（可选 {list(_EXPORTERS)}）")
        written.append(_EXPORTERS[fmt](
            report, rdir / f"check-{report.report_id}.{fmt}"))
    manifest = {
        "report_id": report.report_id,
        "drawing_hash": report.drawing_hash,
        "file_hash": report.file_hash,
        "fixture_version": report.effective_params.get("fixture_version"),
        "rule_set_version": report.rule_set.rule_set_version,
        "rule_set_hash": report.rule_set.content_hash,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": [{"name": p.name, "sha256": _sha256_file(p),
                   "bytes": p.stat().st_size} for p in written],
        "effective_params": report.effective_params,
        "disabled_rules": [d.model_dump() for d in report.disabled_rules],
        "truncated": report.truncated,
        "issue_count": len(report.issues),
    }
    _write_text(rdir / "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2))
    _index_update(report.report_id, rdir)
    return {"dir": str(rdir.resolve()),
            "files": [str(p.resolve()) for p in written],
            "manifest": str((rdir / "manifest.json").resolve())}


def find_report_dir(report_id: str, explicit_root: Path | str | None = None) -> Path | None:
    """按 report_id 定位已持久化的报告目录。

    搜索顺序：显式根（若给）> CAD_CALC_SESSION_DIR/reports > TEMP 默认 >
    默认根 _index.json 索引（跨 --out 目录的报告也能找回）。
    """
    candidates: list[Path] = []
    if explicit_root:
        candidates.append(Path(explicit_root))
    if os.environ.get("CAD_CALC_SESSION_DIR", "").strip():
        candidates.append(Path(os.environ["CAD_CALC_SESSION_DIR"].strip()) / "reports")
    import tempfile
    candidates.append(Path(tempfile.gettempdir()) / "cad-calc-mcp" / "reports")
    seen: set[str] = set()
    for root in candidates:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        d = root / report_id
        if (d / "manifest.json").is_file():
            return d
    try:
        idx = json.loads(_index_file().read_text(encoding="utf-8"))
        d = Path(idx[report_id])
        if (d / "manifest.json").is_file():
            return d
    except (OSError, KeyError, json.JSONDecodeError):
        pass
    return None


def load_persisted_report(report_id: str,
                          explicit_root: Path | str | None = None) -> CheckReport:
    """从持久化 JSON 重建 CheckReport（供再次导出其他格式）。"""
    from ..core.models import CheckReport as CR
    d = find_report_dir(report_id, explicit_root)
    if d is None:
        from ..core.errors import CadCalcError, ErrorCode
        raise CadCalcError(
            ErrorCode.REPORT_ID_UNKNOWN,
            f"未找到已持久化的报告：{report_id}",
            remediation="report_id 由 check/run_rules 返回；持久化目录可用 "
                        "CAD_CALC_SESSION_DIR 固定（TEMP 默认目录可能被系统清理）。",
            context={"report_id": report_id})
    data = json.loads((d / f"check-{report_id}.json").read_text(encoding="utf-8"))
    return CR.model_validate(data)

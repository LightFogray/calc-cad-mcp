"""cad_calc/cli.py — 命令行入口：cadcalc inspect|extract|serve。

与 MCP 工具共用同一批服务模块，便于 CI 与批量运行。
错误输出：JSON 结构化（stderr）+ 退出码 2；绝不打印裸异常堆栈给用户。
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import List, Optional

import typer

from .adapters.base import load_drawing
from .core.errors import CadCalcError
from .core.models import DrawingSnapshot, EntityFilter, EntityRecord
from .core.summary import build_inspect_summary

app = typer.Typer(
    add_completion=False,
    help="cadcalc — 只读 CAD 图纸计算与检查（确定性计算，禁止估算改数）。",
)


def _force_utf8_stdout() -> None:
    """Windows 控制台默认可能是 GBK，强制 UTF-8 防中文输出乱码/报错。"""
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def _fail(exc: CadCalcError) -> None:
    payload = {"ok": False, "error": exc.to_tool_error().model_dump(mode="json")}
    typer.echo(json.dumps(payload, ensure_ascii=False), err=True)
    raise typer.Exit(code=2)


def _echo_json(data) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2, default=str))


# ───────────────────────────── inspect ─────────────────────────────


def _print_inspect_text(summary: dict) -> None:
    unit = summary.get("unit")
    unit_text = f"{unit}（来源: {summary.get('unit_source')}）" if unit else \
        "未知 —— 计算前必须显式提供 --unit（本服务不猜测单位）"
    typer.echo(f"图纸      : {summary.get('source_path')} ({summary.get('source_type')})")
    typer.echo(f"drawing_hash : {summary.get('drawing_hash')} [{summary.get('hash_mode')}]")
    typer.echo(f"geometry_hash: {summary.get('geometry_hash')}")
    typer.echo(f"单位      : {unit_text}")
    typer.echo(f"图层      : {summary.get('layer_count')} 个")
    typer.echo(f"实体      : 共 {summary.get('entity_total')} 个")
    for etype, count in (summary.get("entity_count_by_type") or {}).items():
        typer.echo(f"    {etype:<12} {count}")
    blocks = summary.get("block_definitions") or []
    if blocks:
        typer.echo(f"块定义    : {len(blocks)} 个")
        for b in blocks[:10]:
            tags = ",".join(b.get("attribute_tags") or []) or "-"
            typer.echo(f"    {b.get('name'):<20} 实体 {b.get('entity_count')} 个; 属性标签: {tags}")
    xrefs = summary.get("external_refs") or []
    if xrefs:
        typer.echo(f"外部参照  : {len(xrefs)} 个（未展开，结果仅基于主图）")
    warns = summary.get("warnings") or []
    typer.echo(f"读取器    : {summary.get('reader_version')}   时间: {summary.get('read_at')}")
    if summary.get("truncated"):
        typer.echo("!! 截断    : 实体读取被预算截断，本快照不完整——统计结论必须标记 partial，"
                   "禁止作为全称总量使用")
    typer.echo(f"警告 ({len(warns)}):")
    for w in warns:
        typer.echo(f"  - {w}")


@app.command("inspect")
def inspect_cmd(
    path: str = typer.Argument(..., help="DXF 文件路径"),
    backend: str = typer.Option("auto", "--backend", help="auto / dxf（com 为 Phase 5）"),
    unit: Optional[str] = typer.Option(None, "--unit", help="mm|cm|m；单位未知时必须显式提供"),
    json_out: bool = typer.Option(False, "--json", help="输出完整 JSON（机器可读）"),
) -> None:
    """读取图纸概览：哈希、单位、图层、实体统计、块、外部参照、警告。"""
    try:
        snapshot = load_drawing(path, backend=backend, unit=unit)
    except CadCalcError as exc:
        _fail(exc)
    summary = build_inspect_summary(snapshot)
    if json_out:
        _echo_json(summary)
    else:
        _print_inspect_text(summary)


# ───────────────────────────── extract ─────────────────────────────

_CSV_HEADER = [
    "handle", "entity_type", "layer", "closed", "geometry_kind",
    "color", "linetype", "paper_space", "attributes", "geometry", "warnings",
]


def _entity_row(rec: dict) -> list:
    geom = rec.get("geometry") or {}
    return [
        rec.get("handle"),
        rec.get("entity_type"),
        rec.get("layer"),
        "" if rec.get("closed") is None else rec.get("closed"),
        geom.get("kind", ""),
        rec.get("color"),
        rec.get("linetype"),
        rec.get("paper_space"),
        json.dumps(rec.get("attributes") or {}, ensure_ascii=False),
        json.dumps(geom, ensure_ascii=False),
        "; ".join(rec.get("warnings") or []),
    ]


def _write_csv(entities: List[dict], out: Optional[Path]) -> None:
    if out is not None:
        with open(out, "w", newline="", encoding="utf-8-sig") as f:  # BOM 便于 Excel 中文
            w = csv.writer(f)
            w.writerow(_CSV_HEADER)
            for rec in entities:
                w.writerow(_entity_row(rec))
        typer.echo(f"已写出 CSV：{out}", err=True)
    else:
        w = csv.writer(sys.stdout)
        w.writerow(_CSV_HEADER)
        for rec in entities:
            w.writerow(_entity_row(rec))


@app.command("extract")
def extract_cmd(
    path: str = typer.Argument(..., help="DXF 文件路径"),
    layer: Optional[List[str]] = typer.Option(None, "--layer", "-l", help="图层名（可多次）"),
    entity_type: Optional[List[str]] = typer.Option(
        None, "--type", "-t", help="实体类型（可多次，如 LWPOLYLINE）"),
    block_name: Optional[List[str]] = typer.Option(None, "--block", help="块名（可多次）"),
    has_attributes: Optional[bool] = typer.Option(
        None, "--has-attributes/--no-attributes", help="仅 INSERT：是否含属性"),
    space: str = typer.Option("model", "--space", help="model / paper / both"),
    backend: str = typer.Option("auto", "--backend"),
    unit: Optional[str] = typer.Option(None, "--unit", help="mm|cm|m"),
    limit: int = typer.Option(500, "--limit", help="最多返回条数"),
    fmt: str = typer.Option("json", "--format", help="json / csv"),
    out: Optional[Path] = typer.Option(None, "--out", help="输出文件（默认打印到 stdout）"),
) -> None:
    """按条件提取实体明细（只读），JSON 或 CSV。"""
    if fmt not in ("json", "csv"):
        _fail(CadCalcError("INVALID_ARGUMENT", f"无效 --format：{fmt}（仅 json/csv）"))
    filt = EntityFilter(
        layers=layer,
        entity_types=[t.strip().upper() for t in entity_type or []] or None,
        block_names=block_name,
        has_attributes=has_attributes,
        space=space,  # type: ignore[arg-type]
    )
    try:
        snapshot: DrawingSnapshot = load_drawing(path, backend=backend, unit=unit, filters=filt)
    except CadCalcError as exc:
        _fail(exc)
    ents: List[EntityRecord] = snapshot.entities
    read_truncated = bool(snapshot.truncated)
    limit_truncated = len(ents) > limit
    truncated = read_truncated or limit_truncated
    returned = ents[:limit]
    if fmt == "csv":
        _write_csv([r.model_dump(mode="json") for r in returned], out)
        if truncated:
            typer.echo(
                f"警告：过滤结果共 {len(ents)} 条，超过 limit={limit}，仅写出前 {limit} 条。",
                err=True,
            )
        return
    data = {
        "drawing_hash": snapshot.drawing_hash,
        "geometry_hash": snapshot.geometry_hash,
        "unit": snapshot.unit.value if snapshot.unit else None,
        "unit_source": snapshot.unit_source,
        "entity_count": len(ents),
        "returned": len(returned),
        "truncated": truncated,
        "read_truncated": read_truncated,
        "limit_truncated": limit_truncated,
        "entities": [r.model_dump(mode="json") for r in returned],
        "warnings": snapshot.warnings,
    }
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        typer.echo(f"已写出 JSON：{out}", err=True)
    else:
        _echo_json(data)


# ───────────────────────────── compute ─────────────────────────────


@app.command("compute")
def compute_cmd(
    path: str = typer.Argument(..., help="DXF 文件路径"),
    mode: str = typer.Option("area", "--mode", help="area|polygons / length|lines / blocks"),
    layer: Optional[List[str]] = typer.Option(None, "--layer", "-l"),
    unit: Optional[str] = typer.Option(None, "--unit", help="mm|cm|m；图纸单位未知时必须提供"),
    group_by: str = typer.Option("layer", "--group-by", help="layer|linetype|color"),
    min_len: Optional[float] = typer.Option(
        None, "--min-len", help="碎线阈值（图纸原始单位，不做任何单位换算）"),
    tolerance: float = typer.Option(0.01, "--tolerance", help="sagitta 容差（图纸单位）"),
    holes_mode: str = typer.Option("none", "--holes-mode", help="none|auto"),
    include_closed: bool = typer.Option(False, "--include-closed-polylines"),
    block: Optional[List[str]] = typer.Option(None, "--block", help="块名（可多次）"),
    attribute_key: Optional[str] = typer.Option(None, "--attribute-key"),
    expand_nested: bool = typer.Option(True, "--expand-nested/--no-expand-nested"),
    fmt: str = typer.Option("json", "--format", help="json | xlsx | md"),
    out: Optional[Path] = typer.Option(None, "--out", help="输出文件（xlsx/md 必填）"),
    progress: bool = typer.Option(False, "--progress", help="进度输出到 stderr"),
) -> None:
    """确定性几何计算：面积/线长/块统计（含 scope 与 effective_params）。"""
    from .core.registry import default_registry
    from .geometry import compute_line_stats, compute_polygons
    from .geometry.blocks import count_block_references
    from .reporting.compute_export import export_compute_markdown, export_compute_xlsx

    if fmt not in ("json", "xlsx", "md"):
        _fail(CadCalcError("INVALID_ARGUMENT", f"无效 --format：{fmt}（json/xlsx/md）"))
    if fmt in ("xlsx", "md") and out is None:
        _fail(CadCalcError("INVALID_ARGUMENT", f"--format {fmt} 需要 --out 指定输出文件。"))
    try:
        snapshot = load_drawing(path, unit=unit)
        cb = None
        if progress:
            def cb(done: int, total: int) -> None:
                typer.echo(f"… {done}/{total}", err=True)
        mode_norm = {"area": "polygons", "length": "lines"}.get(mode, mode)
        if mode_norm == "polygons":
            result = compute_polygons(snapshot, layer=layer, tolerance=tolerance,
                                      holes_mode=holes_mode, progress_cb=cb)
        elif mode_norm == "lines":
            result = compute_line_stats(snapshot, group_by=group_by,
                                        min_len_filter=min_len,
                                        include_closed_polylines=include_closed,
                                        layer=layer, progress_cb=cb)
        elif mode == "blocks":
            result = count_block_references(snapshot, block_name=block,
                                            attribute_key=attribute_key,
                                            expand_nested=expand_nested, progress_cb=cb)
        else:
            _fail(CadCalcError(
                "INVALID_ARGUMENT",
                f"无效 --mode：{mode}（area/length/blocks）。",
            ))
    except CadCalcError as exc:
        _fail(exc)
    except ValueError as exc:
        _fail(CadCalcError("INVALID_ARGUMENT", f"计算参数无效：{exc}"))
    report_id = default_registry().put(result, kind="calc")
    if fmt == "xlsx":
        export_compute_xlsx(result, out)
        typer.echo(f"已写出 xlsx：{out}（report_id={report_id}）", err=True)
        return
    if fmt == "md":
        export_compute_markdown(result, out, source=path)
        typer.echo(f"已写出 md：{out}（report_id={report_id}）", err=True)
        return
    payload = result.model_dump(mode="json")
    payload["report_id"] = report_id
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        typer.echo(f"已写出 JSON：{out}（report_id={report_id}）", err=True)
    else:
        _echo_json(payload)


# ───────────────────────── rules / check / report ─────────────────────────


@app.command("rules")
def rules_group():
    """规则集管理（子命令：validate）。"""
    typer.echo("用法：cadcalc rules validate <rule_set.yaml|builtin>")


@app.command("validate")
def rules_validate(rule_set: str = typer.Argument("builtin",
                                                  help="规则集路径或 builtin")):
    """校验规则集（结构/检查器/参数），不执行检查。"""
    from .rules import load_ruleset
    target = None if rule_set == "builtin" else rule_set
    try:
        ruleset, _params, ch, path = load_ruleset(target)
    except CadCalcError as exc:
        _fail(exc)
    _echo_json({
        "ok": True,
        "rule_set_version": ruleset.rule_set_version,
        "content_hash": ch,
        "path": path,
        "rules": [{"rule_id": r.rule_id, "enabled": r.enabled,
                   "checks": r.checks, "severity": r.severity.value}
                  for r in ruleset.rules],
    })


@app.command("check")
def check_cmd(
    path: str = typer.Argument(..., help="DXF 文件路径"),
    rules: str = typer.Option("builtin", "--rules", help="规则集路径或 builtin"),
    out: Optional[Path] = typer.Option(None, "--out", help="报告输出目录（默认 TEMP，见 README）"),
    params: Optional[str] = typer.Option(
        None, "--params", help='参数覆盖 JSON，如 \'{"NUM-001": {"manifest_path": "m.csv"}}\''),
    unit: Optional[str] = typer.Option(None, "--unit"),
):
    """执行规则检查并持久化报告（json/xlsx/md + manifest.json）。"""
    import json as _json

    from .reporting.issues_report import persist_check_report
    from .rules import load_ruleset, run_checks
    try:
        overrides = _json.loads(params) if params else None
    except json.JSONDecodeError as exc:
        _fail(CadCalcError("INVALID_ARGUMENT", f"--params 不是合法 JSON：{exc}"))
    try:
        ruleset, validated, ch, rs_path = load_ruleset(
            None if rules == "builtin" else rules, overrides)
        snapshot = load_drawing(path, unit=unit)
        report = run_checks(snapshot, ruleset, validated, ch, rs_path,
                            params_override=overrides)
    except CadCalcError as exc:
        _fail(exc)
    from .core.registry import default_registry
    default_registry().put(report, kind="check")
    persisted = persist_check_report(report, out_dir=out)
    _echo_json({
        "ok": True,
        "report_id": report.report_id,
        "drawing_hash": report.drawing_hash,
        "truncated": report.truncated,
        "issue_count": len(report.issues),
        "by_severity": report.summary.get("by_severity", {}),
        "disabled_rules": [d.model_dump() for d in report.disabled_rules],
        "report_dir": persisted["dir"],
        "report_files": persisted["files"],
        "manifest": persisted["manifest"],
    })


@app.command("report")
def report_cmd(
    report_id: str = typer.Argument(..., help="check 返回的 report_id"),
    formats: str = typer.Option("json,xlsx,md", "--formats"),
    out: Optional[Path] = typer.Option(None, "--out", help="导出目录（默认原报告目录）"),
):
    """按 report_id 重导出报告（文件名含 report_id，不覆盖历史报告）。"""
    from .reporting.issues_report import load_persisted_report, persist_check_report
    fmts = [f.strip() for f in formats.split(",") if f.strip()]
    try:
        rep = load_persisted_report(report_id, out)
        persisted = persist_check_report(rep, out_dir=out, formats=fmts)
    except CadCalcError as exc:
        _fail(exc)
    _echo_json({
        "ok": True, "report_id": report_id, "formats": fmts,
        "files": persisted["files"], "manifest": persisted["manifest"],
    })


# ───────────────────────────── serve ─────────────────────────────


@app.command("serve")
def serve_cmd() -> None:
    """启动 MCP 服务（stdio 传输）。等价于 cadcalc-mcp / python -m cad_calc.mcp_server。"""
    from .mcp_server import main as serve_main

    serve_main()


def main() -> None:
    _force_utf8_stdout()
    app()


if __name__ == "__main__":
    main()

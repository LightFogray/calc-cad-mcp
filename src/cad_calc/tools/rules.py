"""cad_calc/tools/rules.py — MCP 工具 run_rules / export_report（薄封装）。

顶层必须包含 status、drawing_hash、truncated、scope、rule_set_version、
issue_count、report_id（经 ToolResponse 扩展字段透传）。
"""

from __future__ import annotations

from typing import Any

from ..adapters.base import load_drawing
from ..core.errors import CadCalcError, ErrorCode
from ..core.registry import default_registry
from ..reporting.issues_report import (
    _EXPORTERS,
    load_persisted_report,
    persist_check_report,
)
from ..rules import load_ruleset, run_checks
from ._envelope import run_tool

DETERMINISTIC_NOTE = (
    "本工具结果为确定性规则检查；禁止输出『AI 判断/大致合规/可能通过』类语义结论；"
    "规范无法量化的条目以 needs_human_review 标注，须人工判断。"
)


def _run_rules_impl(path: str, rule_set: str | None = None,
                    params: dict[str, dict] | None = None,
                    backend: str = "auto"):
    ruleset, validated, content_hash, rs_path = load_ruleset(rule_set, params)
    snapshot = load_drawing(path, backend=backend)
    report = run_checks(snapshot, ruleset, validated, content_hash, rs_path,
                        params_override=params)
    default_registry().put(report, kind="check")
    persisted = persist_check_report(report)
    data = {
        "rule_set_version": ruleset.rule_set_version,
        "rule_set_hash": content_hash[:16],
        "rule_set_path": rs_path,
        "issue_count": len(report.issues),
        "by_severity": report.summary.get("by_severity", {}),
        "disabled_rules": [d.model_dump() for d in report.disabled_rules],
        "effective_params": report.effective_params,
        "summary": {k: v for k, v in report.summary.items()},
        "issues": [i.model_dump(mode="json") for i in report.issues],
        "report_dir": persisted["dir"],
        "report_files": persisted["files"],
        "manifest": persisted["manifest"],
    }
    extras = {
        "status": "completed",
        "scope": report.scope.model_dump(mode="json") if report.scope else None,
        "rule_set_version": ruleset.rule_set_version,
        "issue_count": len(report.issues),
        "report_id": report.report_id,
    }
    return data, snapshot.drawing_hash, list(snapshot.warnings), \
        snapshot.truncated, extras


def _export_report_impl(report_id: str, out_dir: str | None = None,
                        formats: list[str] | None = None):
    fmts = list(formats or ["json", "xlsx", "md"])
    for f in fmts:
        if f not in _EXPORTERS:
            raise CadCalcError(ErrorCode.INVALID_ARGUMENT,
                               f"不支持的格式：{f}（可选 json/xlsx/md）")
    report = load_persisted_report(report_id, out_dir)
    persisted = persist_check_report(report, out_dir=out_dir, formats=fmts)
    data = {
        "report_id": report_id,
        "formats": fmts,
        "files": persisted["files"],
        "manifest": persisted["manifest"],
        "issue_count": len(report.issues),
        "truncated": report.truncated,
    }
    extras = {"status": "exported", "issue_count": len(report.issues),
              "report_id": report_id}
    return data, report.drawing_hash, [], report.truncated, extras


def register(mcp) -> None:
    @mcp.tool()
    def run_rules(path: str, rule_set: str | None = None,
                  params: dict[str, dict] | None = None,
                  backend: str = "auto") -> dict[str, Any]:
        """规则检查（只读）：加载 YAML/JSON 规则集执行确定性检查。
        返回顶层 status/drawing_hash/truncated/scope/rule_set_version/issue_count/report_id；
        报告绝对路径在 data.report_files 与 manifest。规则集校验失败返回结构化
        RULESET_INVALID；单位未知规则进 disabled_rules(unit_unknown)，不冒充通过。
        """ + DETERMINISTIC_NOTE
        return run_tool(_run_rules_impl, path, rule_set, params, backend)

    @mcp.tool()
    def export_report(report_id: str, out_dir: str | None = None,
                      formats: list[str] | None = None) -> dict[str, Any]:
        """导出已持久化的检查报告为 json/xlsx/md（文件名含 report_id，不覆盖历史）。
        默认输出到持久化根目录（--out/CAD_CALC_SESSION_DIR/TEMP 优先级），
        MCP 返回与 CLI stdout 均给出绝对路径。""" + DETERMINISTIC_NOTE
        return run_tool(_export_report_impl, report_id, out_dir, formats)

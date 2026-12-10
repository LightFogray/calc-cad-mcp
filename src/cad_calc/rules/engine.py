"""rules/engine.py — 规则执行引擎：run_checks(snapshot, ...) → CheckReport。

硬性约定：
- 只读：不修改快照、不写图纸、不展开块内几何与 xref；
- 单检查器崩溃 → rule_execution_error Issue（error），不中断其余规则；
- 每条 Issue 强制携带：rule_id/severity/handle/layer/position/expected/actual/
  message/drawing_hash/snapshot_version + scope/truncated/effective_params/
  fixture_version（绑定字段由 engine 统一注入）；
- 无法定位的 position 明确 None，不伪造；
- disabled_rules 记录未执行规则及原因（disabled_by_config/missing_param/unit_unknown），
  与"检查通过"严格区分；
- 禁止输出"AI 判断/大致合规/可能通过"类语义结论。
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from typing import Any

from ..core.models import (
    CalcScope,
    CheckReport,
    DisabledRuleInfo,
    DrawingSnapshot,
    Issue,
    Point3,
    RuleSetInfo,
    Severity,
)
from ..core.scope import build_calc_scope
from .checkers import REGISTRY, RunContext
from .schema import RuleSetDef


def _issue_from_draft(draft, rule, ctx: RunContext, rule_params: dict) -> Issue:
    position = None
    if draft.position_x is not None and draft.position_y is not None:
        position = Point3(x=draft.position_x, y=draft.position_y, z=0.0)
    return Issue(
        rule_id=rule.rule_id,
        severity=draft.severity or rule.severity,
        handle=draft.handle,
        layer=draft.layer,
        entity_type=draft.entity_type,
        position=position,
        expected=draft.expected,
        actual=draft.actual,
        message=draft.message,
        reference=rule.reference,
        needs_human_review=draft.needs_human_review,
        drawing_hash=ctx.bound_hash,
        snapshot_version=ctx.snapshot.schema_version,
        file_hash=ctx.file_hash,
        hash_mode=None,  # 值见 effective_params.hash_mode；模型字段保留辅助语义
        effective_params={
            "hash_mode": ctx.bound_mode,
            "unit": ctx.unit.value if ctx.unit else None,
            "unit_source": ctx.unit_source,
            "truncated": ctx.truncated,
            "scope_partial": ctx.scope.get("partial", False),
            "rule_params": rule_params,
            "checker_extra": dict(draft.extra_params or {}),
        },
        scope=dict(ctx.scope),
        truncated=ctx.truncated,
        fixture_version=ctx.fixture_version,
        masked_by_rule=draft.masked_by_rule,
    )


def run_checks(
    snapshot: DrawingSnapshot,
    ruleset: RuleSetDef,
    validated_params: dict[str, dict],
    content_hash: str,
    rule_set_path: str,
    params_override: dict[str, dict] | None = None,
    fixture_version: str | None = None,
) -> CheckReport:
    """执行规则集（快照只读）。参数须已经 loader 校验。"""
    t0 = time.perf_counter()
    started = datetime.now(timezone.utc)
    bound, bound_mode = snapshot.bound_hash()
    scope: CalcScope = build_calc_scope(snapshot)
    ctx = RunContext(
        snapshot=snapshot, bound_hash=bound, bound_mode=bound_mode.value,
        file_hash=(snapshot.drawing_hash
                   if snapshot.hash_mode.value == "file_content" else None),
        scope=scope.model_dump(mode="json"), truncated=snapshot.truncated,
        unit=snapshot.unit, unit_source=snapshot.unit_source,
        fixture_version=fixture_version,
    )

    issues: list[Issue] = []
    disabled: list[DisabledRuleInfo] = []

    for rule in ruleset.rules:
        rule_params = validated_params.get(rule.rule_id, {})
        if not rule.enabled:
            disabled.append(DisabledRuleInfo(
                rule_id=rule.rule_id, reason="disabled_by_config",
                detail="规则集配置 enabled=false"))
            continue
        # 运行期必填参数（如 NUM-001 的 manifest_path）：缺失 → 未检查（非通过）
        missing_runtime = [
            k for spec_name in rule.checks
            for k in REGISTRY[spec_name].runtime_required_params
            if rule_params.get(k) in (None, "")
        ]
        if missing_runtime:
            disabled.append(DisabledRuleInfo(
                rule_id=rule.rule_id, reason="missing_param",
                detail=f"缺少运行期参数：{', '.join(sorted(set(missing_runtime)))}"))
            continue
        # 需要单位口径的检查器：单位未知 → 拒绝执行该规则（不默认猜测）
        if ctx.unit is None and any(
            REGISTRY[c].requires_unit for c in rule.checks
        ):
            disabled.append(DisabledRuleInfo(
                rule_id=rule.rule_id, reason="unit_unknown",
                detail="图纸单位未知（$INSUNITS 缺失/非公制）且未显式提供，"
                       "拒绝按猜测单位执行"))
            continue

        drafts = []
        try:
            for checker_name in rule.checks:
                spec = REGISTRY[checker_name]
                drafts.extend(spec.fn(snapshot, rule.target, rule_params, ctx))
        except Exception as exc:  # 检查器整体崩溃兜底
            drafts.append(_issue_draft_crash(str(exc), rule))
        for d in drafts:
            issues.append(_issue_from_draft(d, rule, ctx, rule_params))

    finished = datetime.now(timezone.utc)
    summary = _build_summary(issues)
    report = CheckReport(
        report_id=f"chk-{uuid.uuid4().hex[:12]}",
        drawing_hash=bound,
        snapshot_version=snapshot.schema_version,
        rule_set=RuleSetInfo(
            path=rule_set_path, content_hash=content_hash,
            rule_count=len(ruleset.rules),
            disabled_count=sum(1 for r in ruleset.rules if not r.enabled),
            rule_set_version=ruleset.rule_set_version,
        ),
        issues=issues,
        summary=summary,
        params_override=dict(params_override or {}),
        started_at=started, finished_at=finished,
        file_hash=ctx.file_hash, hash_mode=None,
        truncated=snapshot.truncated,
        scope=scope,
        effective_params={
            "unit": ctx.unit.value if ctx.unit else None,
            "unit_source": ctx.unit_source,
            "hash_mode": bound_mode.value,
            "truncated": snapshot.truncated,
            "scope_partial": scope.partial,
            "fixture_version": fixture_version,
            "params_override": dict(params_override or {}),
        },
        disabled_rules=disabled,
    )
    report.summary["duration_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
    return report


def _issue_draft_crash(exc_text: str, rule):
    from .schema import IssueDraft
    return IssueDraft(
        message=f"rule_execution_error：规则 {rule.rule_id} 执行崩溃：{exc_text}",
        severity=Severity.ERROR,
    )


def _build_summary(issues: list[Issue]) -> dict[str, Any]:
    by_sev: dict[str, int] = {}
    by_rule: dict[str, int] = {}
    by_layer: dict[str, int] = {}
    exec_errors = 0
    for i in issues:
        by_sev[i.severity.value] = by_sev.get(i.severity.value, 0) + 1
        by_rule[i.rule_id] = by_rule.get(i.rule_id, 0) + 1
        layer = i.layer or "(全局/无图层)"
        by_layer[layer] = by_layer.get(layer, 0) + 1
        if i.message.startswith("rule_execution_error"):
            exec_errors += 1
    top_layers = sorted(by_layer.items(), key=lambda kv: -kv[1])[:5]
    return {
        "total": len(issues),
        "by_severity": by_sev,
        "by_rule": by_rule,
        "by_layer": by_layer,
        "top_problem_layers": top_layers,
        "rule_execution_errors": exec_errors,
    }

"""rules/loader.py — YAML/JSON 规则集装载与校验（执行前拦截一切配置错误）。

校验失败一律抛 CadCalcError(RULESET_INVALID)，绝不带病执行：
- 未知字段（pydantic extra=forbid）；
- 未知检查器（不在 REGISTRY）；
- 参数类型错误（按检查器参数模型实例化）；
- enabled 规则缺少必填参数（如 GEO-004 缺 threshold → 报错，绝不默认阈值）；
- requires_explicit_target 的检查器 target 全空。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

from ..core.errors import CadCalcError, ErrorCode
from .schema import RuleSetDef

BUILTIN_PATH = Path(__file__).resolve().parents[3] / "rulesets" / "builtin.yaml"


def _ruleset_invalid(detail: str) -> CadCalcError:
    return CadCalcError(
        ErrorCode.RULESET_INVALID,
        f"规则集校验失败：{detail}",
        remediation="修正规则配置后重试；字段与检查器名单见 rules/schema.py 与 checkers.py。",
    )


def _parse(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise _ruleset_invalid(f"YAML 解析错误：{exc}") from exc
    elif path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise _ruleset_invalid(f"JSON 解析错误：{exc}") from exc
    else:
        raise _ruleset_invalid(f"不支持的规则集格式：{path.suffix}（仅 yaml/yml/json）")
    if not isinstance(data, dict):
        raise _ruleset_invalid("规则集根节点必须是映射/对象")
    return data


def validate_and_build(data: dict, source_path: str,
                       param_overrides: dict[str, dict] | None = None):
    """结构校验 + 检查器/参数校验 → (RuleSetDef, 逐规则已实例化参数 dict, 内容哈希)。"""
    from .checkers import REGISTRY

    try:
        ruleset = RuleSetDef.model_validate(data)
    except Exception as exc:
        raise _ruleset_invalid(str(exc)) from exc

    raw = json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    content_hash = hashlib.sha256(raw).hexdigest()
    overrides = param_overrides or {}

    validated_params: dict[str, dict] = {}
    seen_ids: set[str] = set()
    for rule in ruleset.rules:
        if rule.rule_id in seen_ids:
            raise _ruleset_invalid(f"rule_id 重复：{rule.rule_id}")
        seen_ids.add(rule.rule_id)

        merged = dict(rule.params)
        if rule.rule_id in overrides:
            merged.update(overrides[rule.rule_id] or {})

        for checker_name in rule.checks:
            spec = REGISTRY.get(checker_name)
            if spec is None:
                raise _ruleset_invalid(
                    f"规则 {rule.rule_id} 引用未知检查器：{checker_name}"
                    f"（可用：{sorted(REGISTRY)}）"
                )
            if spec.requires_explicit_target and not rule.target.is_explicit():
                raise _ruleset_invalid(
                    f"规则 {rule.rule_id} 的检查器 {checker_name} 要求 target 显式配置"
                    "（不得默认扫描全部实体）"
                )
            # 参数校验：enabled 规则必填参数缺失在此报错（不默认、不放行）
            try:
                if rule.enabled or spec.validate_even_disabled:
                    spec.params_model.model_validate(merged)
            except Exception as exc:
                if rule.enabled:
                    raise _ruleset_invalid(
                        f"规则 {rule.rule_id} 参数无效或缺失：{exc}"
                    ) from exc
        validated_params[rule.rule_id] = merged
    return ruleset, validated_params, content_hash


def load_ruleset(path: str | Path | None = None,
                 param_overrides: dict[str, dict] | None = None):
    """装载规则集：None → 内置 rulesets/builtin.yaml。返回 (ruleset, params, hash, path)。"""
    p = Path(path).expanduser() if path is not None else BUILTIN_PATH
    if not p.is_file():
        raise CadCalcError(
            ErrorCode.FILE_NOT_FOUND,
            f"规则集文件不存在：{p}",
            remediation="检查路径，或使用 None 调用内置规则集。",
            context={"path": str(p)},
        )
    ruleset, validated, content_hash = validate_and_build(_parse(p), str(p),
                                                          param_overrides)
    return ruleset, validated, content_hash, str(p)

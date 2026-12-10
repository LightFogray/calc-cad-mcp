"""rules/schema.py — 规则/规则集 pydantic 模型（extra=forbid：未知字段执行前拦截）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..core.models import Severity


class RuleTarget(BaseModel):
    """目标过滤：layers / entity_types / block_names / attributes / spaces。

    DAT-001 等检查器可要求 target 必须显式非空（requires_explicit_target）。
    """

    model_config = ConfigDict(extra="forbid")

    layers: list[str] | None = None
    entity_types: list[str] | None = None
    block_names: list[str] | None = None
    #: 属性条件：tag → 期望值（精确匹配，None 值不允许）
    attributes: dict[str, str] | None = None
    spaces: Literal["model", "paper", "both"] = "model"

    def is_explicit(self) -> bool:
        return bool(self.layers or self.entity_types or self.block_names
                    or self.attributes)


class RuleDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    target: RuleTarget = Field(default_factory=RuleTarget)
    checks: list[str] = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    severity: Severity = Severity.WARNING
    enabled: bool = True
    reference: str | None = None
    output_fields: list[str] = Field(default_factory=list)


class RuleSetDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_set_version: str = Field(min_length=1)
    rules: list[RuleDef] = Field(min_length=1)


class IssueDraft(BaseModel):
    """检查器产出的原始发现；engine 负责补全绑定字段（哈希/scope/effective_params）。"""

    handle: str | None = None
    layer: str | None = None
    entity_type: str | None = None
    position_x: float | None = None
    position_y: float | None = None
    expected: str | None = None
    actual: str | None = None
    message: str
    masked_by_rule: bool = False
    #: 需人工判断（规范无法量化）——engine 会强制 needs_human_review=True
    needs_human_review: bool = False
    #: 覆盖规则默认严重度（如 GEO-002 候选内环强制 warning）；None=用规则配置
    severity: Severity | None = None
    #: 检查器附加参数（如 NUM-001 的清单哈希），engine 并入 effective_params.checker_extra
    extra_params: dict[str, Any] = Field(default_factory=dict)

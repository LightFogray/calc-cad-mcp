"""cad_calc/tools/_envelope.py — 工具统一信封：异常→结构化错误，绝不抛裸异常文本。

实现函数约定：返回 (data, drawing_hash, warnings, truncated) 四元组，
或追加第五个 extras dict（run_rules/export_report 透传顶层字段：
status/scope/rule_set_version/issue_count/report_id）。
P0-1：truncated 必须出现在信封顶层。
"""

from __future__ import annotations

from typing import Any, Callable

from ..core.errors import CadCalcError
from ..core.models import ToolResponse

_EXTRA_KEYS = ("status", "scope", "rule_set_version", "issue_count", "report_id")


def run_tool(
    fn: Callable[..., Any],
    /,
    *args: Any,
    **kwargs: Any,
) -> dict[str, Any]:
    try:
        result = fn(*args, **kwargs)
        if len(result) == 5:
            data, drawing_hash, warnings, truncated, extras = result
        else:
            data, drawing_hash, warnings, truncated = result
            extras = {}
        return ToolResponse(
            ok=True,
            data=data,
            drawing_hash=drawing_hash,
            truncated=truncated,
            warnings=warnings,
            **{k: v for k, v in (extras or {}).items() if k in _EXTRA_KEYS},
        ).model_dump(mode="json")
    except CadCalcError as exc:
        return ToolResponse(ok=False, error=exc.to_tool_error()).model_dump(mode="json")
    except Exception as exc:  # 兜底：仍结构化，避免裸异常文本泄漏给模型
        return ToolResponse(
            ok=False,
            error={
                "code": "INTERNAL_ERROR",
                "message": f"{type(exc).__name__}: {exc}",
                "remediation": "这是未预期的内部错误，请把复现步骤反馈给维护者。",
            },
        ).model_dump(mode="json")

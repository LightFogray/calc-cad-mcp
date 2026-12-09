"""cad_calc/core/errors.py — 结构化错误：错误码 + 消息 + 修复指引，绝不抛裸异常文本。"""

from __future__ import annotations

from typing import Any

from .models import ErrorCode, ToolError

#: DWG 拒绝时的固定修复指引（两条路径，符合 spec 要求）
DWG_REMEDIATION = (
    "ezdxf 不是 DWG 转换器，无法解析 DWG。两条路径任选其一："
    "(a) 在 AutoCAD 中打开该文件，另存为/导出为 DXF 后重试（后续也可用 Phase 5 的 COM 后端直接读取活动文档）；"
    "(b) 用外部转换器（如 ODA File Converter）转换为 DXF，并记录转换器版本以便追溯。"
)

UNIT_REMEDIATION = (
    "图纸单位未知（$INSUNITS 缺失或非公制）。"
    "请在工具参数中显式提供 unit=mm|cm|m（需自行确认真实单位），或修正 DXF 头变量 $INSUNITS。"
    "本服务不默认猜测单位。"
)

BACKEND_PLACEHOLDER = (
    "Phase 5 将通过 pywin32 COM 读取 AutoCAD 当前活动文档（只读快照，句柄与 DXF handle 同构）。"
    "当前阶段请使用 DXF 后端：在 AutoCAD 中将图纸另存为 DXF 后重试。"
)


class CadCalcError(Exception):
    """内部统一异常：工具层捕获后转为 ToolResponse.error，CLI 层转为 JSON 错误输出。"""

    def __init__(
        self,
        code: ErrorCode | str,
        message: str,
        remediation: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = str(getattr(code, "value", code))
        self.message = message
        self.remediation = remediation
        self.context = context or {}

    def to_tool_error(self) -> ToolError:
        return ToolError(
            code=self.code,
            message=self.message,
            remediation=self.remediation,
            context=self.context,
        )


def unsupported_format_error(path: str) -> CadCalcError:
    return CadCalcError(
        ErrorCode.UNSUPPORTED_FORMAT,
        f"不支持的输入格式：{path}",
        remediation=DWG_REMEDIATION,
        context={"path": str(path)},
    )


def unit_unknown_error(context: dict[str, Any] | None = None) -> CadCalcError:
    return CadCalcError(
        ErrorCode.UNIT_UNKNOWN,
        "单位未知，无法执行计算。",
        remediation=UNIT_REMEDIATION,
        context=context,
    )


def file_not_found_error(path: str) -> CadCalcError:
    return CadCalcError(
        ErrorCode.FILE_NOT_FOUND,
        f"文件不存在或不是常规文件：{path}",
        remediation="检查路径是否正确（含中文与空格时建议加引号）。",
        context={"path": str(path)},
    )


def invalid_argument_error(message: str, context: dict[str, Any] | None = None) -> CadCalcError:
    return CadCalcError(ErrorCode.INVALID_ARGUMENT, message, context=context)

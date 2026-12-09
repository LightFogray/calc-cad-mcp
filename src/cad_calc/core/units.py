"""cad_calc/core/units.py — 单位检测与换算。

硬性规则：
- 仅支持 mm/cm/m（$INSUNITS 4/5/6）；
- 缺失、无单位(0)、英制或其他单位 → 单位"未知"（None）+ warning；
- 显式参数可以覆盖检测结果，但 unit_source 必须留痕为 explicit_param；
- 严禁默认猜测为毫米。
"""

from __future__ import annotations

from typing import Optional, Tuple, Union

from .errors import UNIT_REMEDIATION, CadCalcError, ErrorCode, invalid_argument_error
from .models import LengthUnit

#: $INSUNITS 头变量 → 支持的单位
INSUNITS_SUPPORTED: dict[int, LengthUnit] = {
    4: LengthUnit.MM,
    5: LengthUnit.CM,
    6: LengthUnit.M,
}

#: 常见 $INSUNITS 值名称（用于 warning 文案；未列出者显示数值）
INSUNITS_NAMES: dict[int, str] = {
    0: "无单位",
    1: "英寸",
    2: "英尺",
    3: "英里",
    7: "公里",
    8: "微英寸",
    9: "密耳",
    10: "码",
    13: "微米",
    14: "分米",
    15: "十米",
    18: "百米",
}

#: 长度 → 米 的换算系数；面积 = 系数的平方
LENGTH_TO_M: dict[LengthUnit, float] = {
    LengthUnit.MM: 1e-3,
    LengthUnit.CM: 1e-2,
    LengthUnit.M: 1.0,
}

UnitTriple = Tuple[Optional[LengthUnit], str, list[str]]


def detect_unit(insunits_value: Optional[int]) -> UnitTriple:
    """从 $INSUNITS 头变量检测单位。

    返回 (unit, unit_source, warnings)。检测不到时 unit=None、source="unknown"，
    并给出 warning——绝不猜测。
    """
    if insunits_value is None:
        return (
            None,
            "unknown",
            ["$INSUNITS 头变量缺失，无法确定图纸单位；计算前必须显式提供 unit 参数。"],
        )
    unit = INSUNITS_SUPPORTED.get(int(insunits_value))
    if unit is not None:
        return unit, "header_insunits", []
    name = INSUNITS_NAMES.get(int(insunits_value), f"值={insunits_value}")
    return (
        None,
        "unknown",
        [
            f"$INSUNITS={insunits_value}（{name}），本服务仅支持 mm/cm/m；"
            "计算前必须显式提供 unit 参数（请自行确认真实单位）。"
        ],
    )


def parse_explicit_unit(value: Union[str, LengthUnit, None]) -> Optional[LengthUnit]:
    """解析显式单位参数；非法取值直接报 INVALID_ARGUMENT（结构化错误）。"""
    if value is None:
        return None
    if isinstance(value, LengthUnit):
        return value
    try:
        return LengthUnit(str(value).strip().lower())
    except ValueError:
        raise invalid_argument_error(
            f"无效的 unit 参数：{value!r}（仅接受 mm/cm/m）。"
        ) from None


def resolve_unit(
    explicit: Union[str, LengthUnit, None],
    detected: Tuple[Optional[LengthUnit], str, list[str]],
) -> UnitTriple:
    """合并显式参数与检测结果：显式参数优先，并留痕 unit_source=explicit_param。

    detected 为 detect_unit() 的返回值（unit, source, warnings）。
    """
    det_unit, det_source, det_warnings = detected
    exp = parse_explicit_unit(explicit)
    if exp is not None:
        note = []
        if det_unit is not None and det_unit != exp:
            note.append(
                f"显式单位 {exp.value} 与图纸 $INSUNITS 检测结果 {det_unit.value} 不一致，"
                "已按显式参数执行（unit_source=explicit_param）。"
            )
        return exp, "explicit_param", note
    return det_unit, det_source, det_warnings


def to_meters(value: float, unit: LengthUnit) -> float:
    """长度（图纸单位）→ 米。"""
    return float(value) * LENGTH_TO_M[unit]


def to_sq_meters(value: float, unit: LengthUnit) -> float:
    """面积（图纸单位²）→ 平方米。"""
    k = LENGTH_TO_M[unit]
    return float(value) * k * k


def require_unit(unit: Optional[LengthUnit]) -> LengthUnit:
    """计算入口的守卫：单位未知即报 UNIT_UNKNOWN，禁止继续。"""
    if unit is None:
        raise CadCalcError(
            ErrorCode.UNIT_UNKNOWN,
            "单位未知，无法执行计算。",
            remediation=UNIT_REMEDIATION,
        )
    return unit

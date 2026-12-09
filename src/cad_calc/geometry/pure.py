"""geometry/pure.py — 纯数学核心（无 shapely、无 IO）：bulge→圆弧、解析式长度/面积、离散化。

精度分层（决策点 3）：
- L1 长度（LINE/ARC/含弧多段线）：解析式，浮点级精确；
- L2 圆面积/周长：解析式 πr² / 2πr；
- L4 含弧多边形面积：sagitta 容差驱动的弦线离散（approx=true），理论误差上界可精确计算
  （圆弓面积 = r²(Δ−sinΔ)/2，对全部弧段求和）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence

#: 单个弧段的离散段数上限（防止容差过小导致爆炸）；触顶时回写实际达到的容差
MAX_SEGMENTS_PER_ARC = 720


@dataclass(frozen=True)
class ArcParams:
    """由 (p1, p2, bulge) 确定的圆弧（DXF 语义）。"""

    center: tuple[float, float]
    radius: float
    start_angle: float  # 弧度，p1 相对圆心
    end_angle: float  # 弧度，p2 相对圆心
    sweep: float  # 带符号扫过角（弧度）；bulge>0 为 CCW
    bulge: float


def arc_params(x1: float, y1: float, x2: float, y2: float, bulge: float) -> ArcParams:
    """bulge → 圆弧几何参数。bulge = tan(θ/4)，θ 为包含角。

    圆心位于弦中垂线上：b>0（CCW）在弦行进方向左侧，b<0 在右侧；
    |θ|>π（优弧）时 cos(θ/2)<0，圆心自动翻转到另一侧。
    """
    if bulge == 0.0:
        raise ValueError("bulge=0 是直线段，不是圆弧")
    theta_signed = 4.0 * math.atan(bulge)  # ∈ (−2π, 2π) \ {0}
    abs_theta = abs(theta_signed)
    dx, dy = x2 - x1, y2 - y1
    chord = math.hypot(dx, dy)
    if chord == 0.0:
        raise ValueError("弧段两端点重合（零弦长）")
    radius = chord / (2.0 * math.sin(abs_theta / 2.0))
    mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    # 弦行进方向的左法向单位向量
    nx, ny = -dy / chord, dx / chord
    apothem = radius * math.cos(abs_theta / 2.0)  # |θ|>π 时为负 → 圆心自动换侧
    sign = 1.0 if bulge > 0 else -1.0
    cx = mx + apothem * nx * sign
    cy = my + apothem * ny * sign
    a1 = math.atan2(y1 - cy, x1 - cx)
    a2 = math.atan2(y2 - cy, x2 - cx)
    return ArcParams(
        center=(cx, cy),
        radius=radius,
        start_angle=a1,
        end_angle=a2,
        sweep=theta_signed,
        bulge=bulge,
    )


def arc_length(x1: float, y1: float, x2: float, y2: float, bulge: float) -> float:
    """弧长（解析式，精确）：r·|θ|。"""
    p = arc_params(x1, y1, x2, y2, bulge)
    return p.radius * abs(p.sweep)


def polyline_length(points: Sequence[tuple[float, float]],
                     bulges: Sequence[float],
                     closed: bool) -> float:
    """多段线总长（解析式）：直线段欧氏距离 + 弧段 r·|θ|。含弧亦精确（L1 层）。"""
    n = len(points)
    if n < 2:
        return 0.0
    total = 0.0
    last = n if closed else n - 1
    for i in range(last):
        j = (i + 1) % n
        b = bulges[i] if i < len(bulges) else 0.0
        x1, y1 = points[i]
        x2, y2 = points[j]
        if b == 0.0:
            total += math.hypot(x2 - x1, y2 - y1)
        else:
            total += arc_length(x1, y1, x2, y2, b)
    return total


def max_step_angle(radius: float, tolerance: float) -> float:
    """sagitta ≤ tolerance 允许的最大步距角 Δ：s = r(1−cos(Δ/2)) ≤ tol → Δ ≤ 2·acos(1−tol/r)。"""
    if radius <= 0:
        return math.pi
    ratio = 1.0 - tolerance / radius
    ratio = max(-1.0, min(1.0, ratio))
    return max(2.0 * math.acos(ratio), 1e-6)


def discretize_arc(x1: float, y1: float, x2: float, y2: float, bulge: float,
                   tolerance: float) -> tuple[list[tuple[float, float]], int, float]:
    """把一段圆弧离散为折线点。

    返回 (内部点+p2 的列表, 离散段数, 实际达到的 sagitta 容差)。
    p1 由调用方保留；段数上限 MAX_SEGMENTS_PER_ARC，触顶时如实返回实际容差（不谎报）。
    """
    p = arc_params(x1, y1, x2, y2, bulge)
    abs_sweep = abs(p.sweep)
    step = max_step_angle(p.radius, tolerance)
    n = max(1, math.ceil(abs_sweep / step))
    capped = False
    if n > MAX_SEGMENTS_PER_ARC:
        n = MAX_SEGMENTS_PER_ARC
        capped = True
    delta = abs_sweep / n
    achieved = p.radius * (1.0 - math.cos(delta / 2.0))
    if capped:
        achieved = min(achieved, p.radius * 2.0)
    pts: list[tuple[float, float]] = []
    direction = 1.0 if p.sweep > 0 else -1.0
    for i in range(1, n + 1):
        ang = p.start_angle + direction * delta * i
        pts.append((p.center[0] + p.radius * math.cos(ang),
                    p.center[1] + p.radius * math.sin(ang)))
    return pts, n, (achieved if capped else tolerance)


def circular_segment_area_sum(radius: float, sweep_abs: float, n_segments: int) -> float:
    """离散面积误差的理论上界（图纸单位²）：Σ r²(Δᵢ−sinΔᵢ)/2，等分时 = n·r²(Δ−sinΔ)/2。

    这是"弦线与弧之间弓形面积"的精确总和，作为面积误差上界写入结果。
    """
    delta = sweep_abs / n_segments
    return n_segments * radius * radius * (delta - math.sin(delta)) / 2.0


def circle_area(radius: float) -> float:
    return math.pi * radius * radius


def circle_perimeter(radius: float) -> float:
    return 2.0 * math.pi * radius


def arc_entity_length(center_x: float, center_y: float, radius: float,
                      start_deg: float, end_deg: float) -> float:
    """ARC 实体弧长（DXF 角度恒为 CCW，从 start 到 end，可跨越 0°）：r·Δθ。"""
    delta = (end_deg - start_deg) % 360.0
    return radius * math.radians(delta)


def dedupe_consecutive(points: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for p in points:
        if out and math.isclose(p[0], out[-1][0], abs_tol=1e-12) and \
                math.isclose(p[1], out[-1][1], abs_tol=1e-12):
            continue
        out.append(p)
    return out

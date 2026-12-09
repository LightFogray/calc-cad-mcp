"""tray/ocs.py — OCS→WCS 变换（自实现 DXF 任意轴算法，禁止省略 extrusion）。

DXF Arbitrary Axis Algorithm（与 ezdxf.math.OCS 逐向量对齐验证，见单测）：
    N = normalize(extrusion)
    若 |Nx| < 1/64 且 |Ny| < 1/64：Ax = (0,1,0) × N    （N 近 ±Z 时避免退化）
    否则：                            Ax = (0,0,1) × N
    Ay = N × Ax
    WCS = [Ax Ay N] · OCS_point
extrusion=(0,0,-1) ⇒ Ax=(-1,0,0), Ay=(0,1,0)：镜像（行列式 −1）。
"""

from __future__ import annotations

import math
from typing import Sequence

Vec3 = tuple[float, float, float]

_FLIP_EPS = 1e-12


def _normalize(n: Sequence[float]) -> Vec3:
    L = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2])
    if L < _FLIP_EPS:
        return (0.0, 0.0, 1.0)
    return (n[0] / L, n[1] / L, n[2] / L)


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def arbitrary_axes(extrusion: Sequence[float]) -> tuple[Vec3, Vec3, Vec3]:
    """返回 (Ax, Ay, Az=N)：OCS 基在 WCS 中的方向。"""
    nx, ny, nz = _normalize(extrusion)
    ref = (0.0, 1.0, 0.0) if (abs(nx) < 1 / 64 and abs(ny) < 1 / 64) else (0.0, 0.0, 1.0)
    ax = _normalize(_cross(ref, (nx, ny, nz)))
    ay = _cross((nx, ny, nz), ax)
    return ax, ay, (nx, ny, nz)


def ocs_to_wcs(point: Sequence[float], extrusion: Sequence[float]) -> Vec3:
    """OCS 点（x, y, elevation）→ WCS 点。extrusion 默认 (0,0,1) 时恒等。"""
    e = _normalize(extrusion)
    if abs(e[0]) < _FLIP_EPS and abs(e[1]) < _FLIP_EPS and abs(e[2] - 1.0) < 1e-9:
        return (float(point[0]), float(point[1]), float(point[2]))
    ax, ay, az = arbitrary_axes(extrusion)
    px, py, pz = float(point[0]), float(point[1]), float(point[2])
    return (ax[0] * px + ay[0] * py + az[0] * pz,
            ax[1] * px + ay[1] * py + az[1] * pz,
            ax[2] * px + ay[2] * py + az[2] * pz)


def is_ocs_flipped(extrusion: Sequence[float] | None) -> bool:
    """extrusion 的 Z 分量为负 ⇒ OCS 存在镜像（如 (0,0,-1)）。"""
    if extrusion is None:
        return False
    e = _normalize(extrusion)
    return e[2] < -_FLIP_EPS


def transform_insert(point: Sequence[float], insert_point: Sequence[float],
                     rotation_deg: float, xscale: float, yscale: float) -> Vec3:
    """INSERT 变换：p' = insert + R(rotation)·diag(xs, ys)·p（镜像由负缩放表达）。"""
    th = math.radians(rotation_deg)
    c, s = math.cos(th), math.sin(th)
    x = xscale * float(point[0])
    y = yscale * float(point[1])
    z = float(point[2])
    return (insert_point[0] + c * x - s * y,
            insert_point[1] + s * x + c * y,
            insert_point[2] + z)


def apply_chain(point: Sequence[float], chain: list[dict]) -> Vec3:
    """沿变换链把块内坐标换算到模型空间。

    chain 为【外层→内层】顺序；数学上先应用内层变换，故按倒序逐层应用。
    """
    p = (float(point[0]), float(point[1]), float(point[2]))
    for t in reversed(chain):
        p = transform_insert(
            p,
            insert_point=(t.get("insert_point") or (0.0, 0.0, 0.0)),
            rotation_deg=float(t.get("rotation") or 0.0),
            xscale=float(t.get("xscale") or 1.0),
            yscale=float(t.get("yscale") or 1.0),
        )
    return p

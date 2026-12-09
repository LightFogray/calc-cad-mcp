"""cad_calc/core/paths.py — 路径规范化与越界检查。

原则：
- 输入文件：规范化 + 存在性检查；
- 输出目录：必须显式指定（绝不默认写当前目录之外的隐式位置）；
- 可通过 CAD_CALC_ALLOWED_OUTPUT_ROOTS（分号分隔）限定输出根目录，越界即
  PATH_OUT_OF_BOUNDS。
"""

from __future__ import annotations

import os
from pathlib import Path

from .errors import CadCalcError, ErrorCode, file_not_found_error


def normalize(path: Path | str) -> Path:
    return Path(path).expanduser().resolve()


def normalize_input_file(path: Path | str) -> Path:
    p = normalize(path)
    if not p.exists() or not p.is_file():
        raise file_not_found_error(str(path))
    return p


def _allowed_roots() -> list[Path]:
    raw = os.environ.get("CAD_CALC_ALLOWED_OUTPUT_ROOTS", "").strip()
    if not raw:
        return []
    return [normalize(part) for part in raw.split(";") if part.strip()]


def ensure_output_dir(path: Path | str) -> Path:
    """输出目录必须显式提供；允许创建（含父目录），创建失败报结构化错误。"""
    if path is None or str(path).strip() == "":
        raise CadCalcError(
            ErrorCode.INVALID_ARGUMENT,
            "输出目录必须显式指定。",
            remediation="通过 --out / out_dir 参数提供输出目录。",
        )
    p = normalize(path)
    roots = _allowed_roots()
    if roots and not any(p == r or r in p.parents for r in roots):
        raise CadCalcError(
            ErrorCode.PATH_OUT_OF_BOUNDS,
            f"输出目录越界：{p} 不在允许的根目录内。",
            remediation="将输出目录移入允许范围，或调整 CAD_CALC_ALLOWED_OUTPUT_ROOTS。",
            context={"path": str(p), "allowed_roots": [str(r) for r in roots]},
        )
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CadCalcError(
            ErrorCode.INVALID_ARGUMENT,
            f"无法创建输出目录 {p}：{exc}",
        ) from exc
    return p


def resolve_output_file(out_dir: Path | str, filename: str) -> Path:
    """在显式输出目录内拼接输出文件，并做同样的越界检查。"""
    d = ensure_output_dir(out_dir)
    p = normalize(d / filename)
    roots = _allowed_roots()
    if roots and not any(p == r or r in p.parents for r in roots):
        raise CadCalcError(
            ErrorCode.PATH_OUT_OF_BOUNDS,
            f"输出文件路径越界：{p}",
            context={"path": str(p)},
        )
    return p

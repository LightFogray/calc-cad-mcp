"""cad_calc/core/registry.py — report_id 注册表。

MCP 工具是多轮对话式的：run_rules 产出 CheckReport 后，export_report / propose_fix
需要凭 report_id 取回。内存为主；设置 CAD_CALC_SESSION_DIR 后同时落盘 JSON，
进程重启仍可找回（CLI 与 MCP 共用）。
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .errors import CadCalcError, ErrorCode


class ReportRegistry:
    def __init__(self, persist_dir: Path | str | None = None) -> None:
        self._store: dict[str, dict[str, Any]] = {}
        self._persist_dir = Path(persist_dir) if persist_dir else None

    def put(self, obj: BaseModel, kind: str) -> str:
        report_id = f"rpt-{uuid.uuid4().hex[:12]}"
        payload: dict[str, Any] = {
            "report_id": report_id,
            "kind": kind,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "data": obj.model_dump(mode="json"),
        }
        self._store[report_id] = payload
        if self._persist_dir is not None:
            try:
                self._persist_dir.mkdir(parents=True, exist_ok=True)
                (self._persist_dir / f"{report_id}.json").write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError:
                pass  # 持久化失败不影响内存注册表；报告里以 warning 呈现
        return report_id

    def get(self, report_id: str) -> dict[str, Any]:
        if report_id in self._store:
            return self._store[report_id]
        if self._persist_dir is not None:
            f = self._persist_dir / f"{report_id}.json"
            if f.is_file():
                try:
                    payload = json.loads(f.read_text(encoding="utf-8"))
                    self._store[report_id] = payload
                    return payload
                except (OSError, json.JSONDecodeError):
                    pass
        raise CadCalcError(
            ErrorCode.REPORT_ID_UNKNOWN,
            f"未知的 report_id：{report_id!r}",
            remediation="report_id 由计算/检查工具返回，且仅在当前会话（或持久化目录）内有效。",
            context={"report_id": report_id},
        )

    def __len__(self) -> int:
        return len(self._store)


_default: ReportRegistry | None = None


def default_registry() -> ReportRegistry:
    """进程级单例；持久化目录取 CAD_CALC_SESSION_DIR（未设置则仅内存）。"""
    global _default
    if _default is None:
        d = os.environ.get("CAD_CALC_SESSION_DIR", "").strip()
        _default = ReportRegistry(persist_dir=d or None)
    return _default

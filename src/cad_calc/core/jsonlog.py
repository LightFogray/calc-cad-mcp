"""cad_calc/core/jsonlog.py — 结构化日志（JSON 行）。

规则：
- 绝不写 stdout（MCP stdio 协议通道会被污染）；CLI 的人类可读输出与日志互不干扰；
- 默认落到 %TEMP%\\cad-calc-mcp\\logs\\cadcalc-YYYYMMDD.jsonl；
  可用 CAD_CALC_LOG_FILE（优先）或 CAD_CALC_LOG_DIR 覆盖；
- 日志失败绝不影响业务（静默吞掉 IO 错误）。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_sink: Path | None = None
_sink_resolved = False


def _resolve_sink() -> Path | None:
    global _sink, _sink_resolved
    if _sink_resolved:
        return _sink
    _sink_resolved = True
    explicit_file = os.environ.get("CAD_CALC_LOG_FILE", "").strip()
    if explicit_file:
        _sink = Path(explicit_file).expanduser()
    else:
        d = os.environ.get("CAD_CALC_LOG_DIR", "").strip()
        if d:
            base = Path(d).expanduser()
        else:
            base = Path(tempfile.gettempdir()) / "cad-calc-mcp" / "logs"
        stamp = datetime.now().strftime("%Y%m%d")
        _sink = base / f"cadcalc-{stamp}.jsonl"
    try:
        _sink.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        _sink = None
    return _sink


def emit(event: str, **fields: Any) -> None:
    """追加一条 JSON 行日志。任何 IO 失败都被吞掉，绝不影响业务。"""
    sink = _resolve_sink()
    if sink is None:
        return
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "event": event,
        "pid": os.getpid(),
        "python": sys.version.split()[0],
    }
    record.update(fields)
    try:
        line = json.dumps(record, ensure_ascii=False, default=str)
        with open(sink, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        return

"""scripts/baseline_autocad.py — 用 AutoCAD 原生查询建立数值基准（COM，只读）。

两种模式（README 有完整步骤）：
1. COM 模式（本机装有 AutoCAD + pywin32）：
   python scripts/baseline_autocad.py 图纸.dxf --out baseline.csv
   通过 COM 读取实体原生属性（LWPolyline/Polyline/Circle.Area、Line.Length、
   Arc.ArcLength、Circle.Circumference），按句柄导出 CSV。
   全程只读：ReadOnly 打开、绝不保存、结束 Close(False)。
2. 降级模式（无 AutoCAD / 无 pywin32）：结构化提示后退出码 3，
   按 scripts/baseline_template.csv 人工在 CAD 中查询后填表，
   列结构与 COM 模式完全一致，比对脚本不区分来源。

CSV 列：drawing_hash,handle,entity_type,metric,value,unit,mode,collected_at,acad_version,note
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from cad_calc.core.hashing import file_sha256  # noqa: E402

FIELDS = ["drawing_hash", "handle", "entity_type", "metric", "value",
          "unit", "mode", "collected_at", "acad_version", "note"]

# COM EntityName → (我们的类型, 可取指标)
COM_MAP = {
    "IAcadLWPolyline": ("LWPOLYLINE", ("area",)),
    "IAcadPolyline": ("POLYLINE", ("area",)),
    "IAcadCircle": ("CIRCLE", ("area", "length")),  # length=Circumference
    "IAcadLine": ("LINE", ("length",)),
    "IAcadArc": ("ARC", ("length",)),
}


def _try_attr(entity, name: str):
    try:
        return getattr(entity, name)
    except Exception:
        return None


def collect_document(doc, drawing_hash: str, rows: list[dict]) -> None:
    app = doc.Application
    acad_version = str(getattr(app, "Version", "unknown"))
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for entity in doc.ModelSpace:
        com_name = str(getattr(entity, "EntityName", ""))
        handle = str(getattr(entity, "Handle", ""))
        if com_name not in COM_MAP:
            continue
        etype, metrics = COM_MAP[com_name]
        base = {"drawing_hash": drawing_hash, "handle": handle,
                "entity_type": etype, "unit": "drawing_units", "mode": "com",
                "collected_at": stamp, "acad_version": acad_version, "note": ""}
        for metric in metrics:
            if metric == "area":
                value = _try_attr(entity, "Area")
                if value is None:
                    continue
                rows.append({**base, "metric": "area", "value": float(value)})
            elif metric == "length":
                if etype == "CIRCLE":
                    value = _try_attr(entity, "Circumference")
                elif etype == "ARC":
                    value = _try_attr(entity, "ArcLength")
                else:
                    value = _try_attr(entity, "Length")
                if value is None:
                    rows.append({**base, "metric": "length", "value": "",
                                 "note": f"COM 未提供 {etype} 长度属性"})
                    continue
                rows.append({**base, "metric": "length", "value": float(value)})


def run(paths: list[Path], out: Path) -> int:
    try:
        import pythoncom
        import win32com.client  # noqa: F401
    except ImportError:
        print(json.dumps({
            "ok": False, "code": "COM_UNAVAILABLE",
            "message": "未安装 pywin32，无法使用 COM 模式。",
            "remediation": "降级为人工录入：复制 scripts/baseline_template.csv，"
                           "在 AutoCAD 中用 AREA/LIST/MEASUREGEOM 查询后填表，"
                           "再运行 scripts/compare_baseline.py 比对。",
        }, ensure_ascii=False))
        return 3

    pythoncom.CoInitialize()
    rows: list[dict] = []
    try:
        app = win32com.client.Dispatch("AutoCAD.Application")
        was_visible = bool(getattr(app, "Visible", False))
        for p in paths:
            drawing_hash = file_sha256(p)
            doc = app.Documents.Open(str(p), True)  # ReadOnly=True：绝不修改图纸
            try:
                collect_document(doc, drawing_hash, rows)
            finally:
                doc.Close(False)  # 不保存
        if not was_visible:
            try:
                app.Quit()
            except Exception:
                pass
    except Exception as exc:
        print(json.dumps({
            "ok": False, "code": "COM_ERROR",
            "message": f"COM 操作失败：{exc}",
            "remediation": "确认 AutoCAD 已安装且可启动；或改用人工录入模式。",
        }, ensure_ascii=False))
        return 3
    finally:
        pythoncom.CoUninitialize()

    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(json.dumps({"ok": True, "rows": len(rows), "out": str(out)},
                     ensure_ascii=False))
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="AutoCAD 原生查询基准采集（只读）")
    ap.add_argument("dxf", nargs="+", type=Path, help="DXF 文件（可多个）")
    ap.add_argument("--out", type=Path, default=Path("baseline.csv"))
    args = ap.parse_args()
    raise SystemExit(run(args.dxf, args.out))


if __name__ == "__main__":
    main()

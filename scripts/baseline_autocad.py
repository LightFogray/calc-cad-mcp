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

# COM ObjectName（DXF 类名）→ (我们的类型, 可取指标)
# 注意：早绑定枚举 ModelSpace 得到的是基接口 IAcadEntity，派生属性（Area 等）
# 必须经 _oleobj_ 动态重包装后才能取到（AutoCAD 2025 类型库实测）。
COM_MAP = {
    "AcDbPolyline": ("LWPOLYLINE", ("area",)),
    "AcDb2dPolyline": ("POLYLINE", ("area",)),
    "AcDbCircle": ("CIRCLE", ("area", "length")),  # length=Circumference
    "AcDbLine": ("LINE", ("length",)),
    "AcDbArc": ("ARC", ("length",)),
}


def _dyn(entity):
    """早绑定实体 → 动态绑定（暴露派生属性）。"""
    import win32com.client
    try:
        return win32com.client.Dispatch(entity._oleobj_)
    except Exception:
        return entity


def _try_attr(entity, name: str):
    try:
        return getattr(entity, name)
    except Exception:
        return None


def _first_attr(entity, *names):
    """按候选名依次取属性，返回首个非 None 值（兼容大小写差异）。"""
    for n in names:
        v = _try_attr(entity, n)
        if v is not None:
            return v
    return None


def collect_document(doc, drawing_hash: str, rows: list[dict]) -> None:
    app = doc.Application
    acad_version = str(getattr(app, "Version", "unknown"))
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for entity in doc.ModelSpace:
        e = _dyn(entity)
        com_name = str(getattr(e, "ObjectName", "") or "")
        handle = str(getattr(e, "Handle", ""))
        if com_name not in COM_MAP:
            continue
        etype, metrics = COM_MAP[com_name]
        base = {"drawing_hash": drawing_hash, "handle": handle,
                "entity_type": etype, "unit": "drawing_units", "mode": "com",
                "collected_at": stamp, "acad_version": acad_version, "note": ""}
        for metric in metrics:
            if metric == "area":
                value = _first_attr(e, "Area", "area")
                if value is None:
                    continue
                rows.append({**base, "metric": "area", "value": float(value)})
            elif metric == "length":
                if etype == "CIRCLE":
                    value = _first_attr(e, "Circumference", "circumference")
                elif etype == "ARC":
                    value = _first_attr(e, "ArcLength", "arclength")
                else:
                    value = _first_attr(e, "Length", "length")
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
        try:  # 早绑定（2025 类型库属性名大小写敏感）
            app = win32com.client.gencache.EnsureDispatch("AutoCAD.Application")
        except Exception:
            app = win32com.client.Dispatch("AutoCAD.Application")
        import time
        deadline = time.monotonic() + 60.0  # 等待就绪（RPC_E_CALL_REJECTED 防护）
        while time.monotonic() < deadline:
            try:
                if app.GetAcadState().IsQuiescent:
                    break
            except Exception:
                pass
            time.sleep(1.0)
        was_visible = bool(getattr(app, "Visible", False))

        busy = {-2147418111, -2147417846}  # RPC_E_CALL_REJECTED / RETRYLATER

        def open_readonly(path: Path, attempts: int = 20):
            import time

            import pythoncom
            for i in range(attempts):
                try:
                    return app.Documents.Open(str(path.resolve()), True)
                except pythoncom.com_error as exc:
                    hr = getattr(exc, "hresult", None) or (exc.args[0] if exc.args else None)
                    if isinstance(hr, int) and hr in busy and i < attempts - 1:
                        time.sleep(1.0 + i * 0.5)
                        continue
                    raise
            raise RuntimeError("unreachable")

        for p in paths:
            drawing_hash = file_sha256(p)
            doc = open_readonly(p)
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

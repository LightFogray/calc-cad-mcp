"""scripts/gen_golden_fixtures.py — 黄金图纸生成器 + 解析期望值。

硬约束落实：
1. 本脚本【不 import cad_calc】——期望值全部由脚本内手写解析公式计算，
   与被测工具无代码耦合；写入 tests/fixtures/expected/<name>.json。
2. 写/读路径分离：
   - 生成 backend=com：COM 在 AutoCAD 中绘制 → 存 DWG → 另存 DXF（真实 CAD 序列化）；
   - 生成 backend=ezdxf（无 AutoCAD 时降级）：JSON 标注 cad_serialized=false 与
     "未经真实 CAD 序列化验证"，该批夹具不得用于三方对照判定（只用于解析解对照）。
3. 读取验证一律走 cad_calc.adapters（ezdxf recover + dxf_adapter），不复用本脚本代码。

用法：
  python scripts/gen_golden_fixtures.py --backend auto --out-dxf tests/fixtures/golden
  （auto：优先 COM，失败自动降级 ezdxf 并在 stdout/stderr 明示）
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import ezdxf

# ───────────────────────── 夹具几何规格 + 独立解析期望 ─────────────────────────
# 期望值公式与几何参数写在一起，但全部是显式数学表达式（运行时计算），
# 不引用任何被测代码。面积/长度单位 = mm（图纸单位），验证侧自行换算。

SPECS = [
    {
        "name": "g_rect",
        "layers": [("G-边界", 7)],
        "entities": [
            {"t": "lwpoly", "layer": "G-边界", "closed": True,
             "pts": [(0, 0), (200, 0), (200, 100), (0, 100)]},
        ],
        "expected_shapes": [
            {"name": "rect", "kind": "polygon", "status": "valid", "approx": False,
             "area_mm2": 200.0 * 100.0, "perimeter_mm": 2.0 * (200.0 + 100.0),
             "centroid_mm": [100.0, 50.0], "locator": {"layer": "G-边界", "nth": 0}},
        ],
    },
    {
        "name": "g_lshape",
        "layers": [("G-边界", 7)],
        "entities": [
            {"t": "lwpoly", "layer": "G-边界", "closed": True,
             "pts": [(0, 0), (300, 0), (300, 150), (150, 150), (150, 300), (0, 300)]},
        ],
        "expected_shapes": [
            # 大矩形 300×300 − 缺口 150×150；周长 = 各边之和
            {"name": "lshape", "kind": "polygon", "status": "valid", "approx": False,
             "area_mm2": 300.0 * 300.0 - 150.0 * 150.0,
             "perimeter_mm": 300.0 + 150.0 + 150.0 + 150.0 + 150.0 + 300.0,
             "centroid_mm": [
                 (300.0 * 300.0 * 150.0 - 150.0 * 150.0 * 225.0)
                 / (300.0 * 300.0 - 150.0 * 150.0),
                 (300.0 * 300.0 * 150.0 - 150.0 * 150.0 * 225.0)
                 / (300.0 * 300.0 - 150.0 * 150.0),
             ],
             "locator": {"layer": "G-边界", "nth": 0}},
        ],
    },
    {
        "name": "g_hole",
        "layers": [("G-边界", 7)],
        "entities": [
            {"t": "lwpoly", "layer": "G-边界", "closed": True,
             "pts": [(0, 0), (200, 0), (200, 200), (0, 200)]},
            {"t": "lwpoly", "layer": "G-边界", "closed": True,
             "pts": [(50, 50), (150, 50), (150, 150), (50, 150)]},
        ],
        "expected_shapes": [
            {"name": "outer", "kind": "polygon", "status": "valid", "approx": False,
             "area_mm2": 200.0 * 200.0, "perimeter_mm": 4.0 * 200.0,
             "locator": {"layer": "G-边界", "nth": 0}},
            {"name": "inner", "kind": "polygon", "status": "valid", "approx": False,
             "area_mm2": 100.0 * 100.0, "perimeter_mm": 4.0 * 100.0,
             "locator": {"layer": "G-边界", "nth": 1}},
        ],
        "expected_extra": {
            "holes_mode_none": {"candidate_holes": 1, "outer_area_mm2": 200.0 * 200.0},
            "holes_mode_auto": {"outer_net_mm2": 200.0 * 200.0 - 100.0 * 100.0,
                                 "holes_deducted": 1, "hole_area_mm2": 100.0 * 100.0},
        },
    },
    {
        "name": "g_circle",
        "layers": [("G-边界", 7)],
        "entities": [
            {"t": "circle", "layer": "G-边界", "center": (100, 100), "radius": 150.0},
        ],
        "expected_shapes": [
            {"name": "circle", "kind": "polygon", "status": "valid", "approx": False,
             "entity_type": "CIRCLE",
             "area_mm2": math.pi * 150.0 ** 2,
             "perimeter_mm": 2.0 * math.pi * 150.0,
             "centroid_mm": [100.0, 100.0], "locator": {"layer": "G-边界", "nth": 0}},
        ],
    },
    {
        "name": "g_arcpoly",
        "layers": [("G-弧形", 4)],
        "entities": [
            {"t": "lwpoly", "layer": "G-弧形", "closed": True,
             "pts": [(0, 0), (400, 0)], "bulges": [1.0, 0.0]},
        ],
        "expected_shapes": [
            # 半圆：直径 400，r=200。面积=πr²/2；周长=弧 πr + 直径。
            {"name": "semicircle", "kind": "polygon", "status": "valid", "approx": True,
             "area_mm2": math.pi * 200.0 ** 2 / 2.0,
             "perimeter_mm": math.pi * 200.0 + 400.0,
             "locator": {"layer": "G-弧形", "nth": 0}},
        ],
    },
    {
        "name": "g_open",
        "layers": [("G-边界", 7)],
        "entities": [
            {"t": "lwpoly", "layer": "G-边界", "closed": False,
             "pts": [(0, 0), (200, 0), (200, 100)]},
        ],
        "expected_shapes": [
            {"name": "open_poly", "kind": "polygon", "status": "not_closed",
             "area_mm2": None, "perimeter_mm": None,
             "locator": {"layer": "G-边界", "nth": 0}},
        ],
    },
    {
        "name": "g_bowtie",
        "layers": [("G-边界", 7)],
        "entities": [
            {"t": "lwpoly", "layer": "G-边界", "closed": True,
             "pts": [(0, 0), (400, 0), (0, 200), (400, 200)]},
        ],
        "expected_shapes": [
            {"name": "bowtie", "kind": "polygon", "status": "self_intersecting",
             "area_mm2": None,
             "perimeter_mm": 2.0 * 400.0 + 2.0 * math.hypot(400.0, 200.0),
             "locator": {"layer": "G-边界", "nth": 0}},
        ],
    },
    {
        "name": "g_duppts",
        "layers": [("G-边界", 7)],
        "entities": [
            {"t": "lwpoly", "layer": "G-边界", "closed": True,
             "pts": [(0, 0), (300, 0), (300, 0), (300, 150), (0, 150)]},
        ],
        "expected_shapes": [
            {"name": "dup", "kind": "polygon", "status": "duplicate_points",
             "area_mm2": None, "duplicate_index": 1,
             "locator": {"layer": "G-边界", "nth": 0}},
        ],
    },
    {
        "name": "g_attrblocks",
        "layers": [("G-设备", 3)],
        "block": {
            "name": "阀门",
            "attdefs": [{"tag": "编号", "value": "V-0000"}, {"tag": "口径", "value": "DN100"}],
            "circle": {"center": (0, 0), "radius": 50.0},
        },
        "inserts": [
            {"at": (0, 0), "attribs": {"编号": "A-001", "口径": "DN100"}},
            {"at": (500, 0), "attribs": {"编号": "A-001", "口径": "DN150"}},   # 重复主键
            {"at": (1000, 0), "attribs": {"编号": "", "口径": "DN100"}},       # 空编号
            {"at": (1500, 0), "attribs": {"编号": "A-002"}},                   # 缺口径
        ],
        "expected_extra": {
            "reference_count": 4,
            "attribute_key": "编号",
            "duplicate_keys": {"A-001": 2},
            "empty_count": 1,
            "missing_count": 1,
        },
    },
    {
        "name": "g_chinese",
        "layers": [("建筑-墙体", 1), ("注释", 3)],
        "entities": [
            {"t": "lwpoly", "layer": "建筑-墙体", "closed": True,
             "pts": [(0, 0), (6000, 0), (6000, 3000), (0, 3000)]},
            {"t": "text", "layer": "注释", "at": (0, -500), "height": 200.0,
             "text": "一层平面图 1:100"},
            {"t": "mtext", "layer": "注释", "at": (6500, 3000), "height": 150.0,
             "text": "设计说明：\\P1. 尺寸单位为毫米。\\P2. 标高单位为米。"},
        ],
        "expected_extra": {
            "layers_must_contain": ["建筑-墙体", "注释"],
            "text_content": "一层平面图 1:100",
            "mtext_content": "设计说明：\n1. 尺寸单位为毫米。\n2. 标高单位为米。",
            "wall_area_mm2": 6000.0 * 3000.0,
        },
    },
    {
        "name": "g_overbudget",
        "layers": [("G-网格", 8)],
        "entities": [
            {"t": "line", "layer": "G-网格",
             "start": (float(i * 10), 0.0), "end": (float(i * 10 + 50), 0.0)}
            for i in range(300)
        ],
        "expected_extra": {
            "line_count": 300,
            "line_length_mm": 50.0,
            "total_length_mm": 300.0 * 50.0,
        },
    },
]

UNIT_MM = 4


# ───────────────────────── ezdxf 后端 ─────────────────────────


def _render_ezdxf(spec, out_dxf: Path) -> None:
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = UNIT_MM
    msp = doc.modelspace()
    for name, color in spec.get("layers", []):
        doc.layers.add(name, color=color)
    blk = spec.get("block")
    if blk:
        b = doc.blocks.new(blk["name"])
        for ad in blk["attdefs"]:
            b.add_attdef(ad["tag"], insert=(0, 0), text=ad["value"])
        c = blk["circle"]
        b.add_circle(c["center"], c["radius"])
    for e in spec.get("entities", []):
        if e["t"] == "lwpoly":
            if "bulges" in e:
                data = [(x, y, b) for (x, y), b in zip(e["pts"], e["bulges"])]
                msp.add_lwpolyline(data, format="xyb", close=e["closed"],
                                   dxfattribs={"layer": e["layer"]})
            else:
                msp.add_lwpolyline(e["pts"], close=e["closed"],
                                   dxfattribs={"layer": e["layer"]})
        elif e["t"] == "circle":
            msp.add_circle(e["center"], e["radius"], dxfattribs={"layer": e["layer"]})
        elif e["t"] == "line":
            msp.add_line(e["start"], e["end"], dxfattribs={"layer": e["layer"]})
        elif e["t"] == "text":
            t = msp.add_text(e["text"], height=e["height"],
                             dxfattribs={"layer": e["layer"]})
            t.set_placement(e["at"])
        elif e["t"] == "mtext":
            msp.add_mtext(e["text"], dxfattribs={
                "layer": e["layer"], "char_height": e["height"],
                "insert": e["at"]})
    for ins in spec.get("inserts", []):
        ref = msp.add_blockref(spec["block"]["name"], ins["at"],
                               dxfattribs={"layer": spec["layers"][0][0]})
        for tag, val in ins["attribs"].items():
            ref.add_attrib(tag, val)
    doc.saveas(out_dxf)


# ───────────────────────── COM 后端（真实 CAD 序列化） ─────────────────────────


def _render_com(spec, out_dwg: Path, out_dxf: Path, app) -> None:
    import pythoncom
    from win32com.client import VARIANT

    def pt(x, y, z=0.0):
        return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(x), float(y), float(z)])

    def dbl(seq):
        return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8,
                       [float(v) for v in seq])

    doc = app.Documents.Add()
    try:
        doc.SetVariable("INSUNITS", UNIT_MM)
        doc.SetVariable("MEASUREMENT", 1)
        msp = doc.ModelSpace
        for name, color in spec.get("layers", []):
            layer = doc.Layers.Add(name)
            layer.color = int(color)
        blk_spec = spec.get("block")
        if blk_spec:
            b = doc.Blocks.Add(pt(0, 0), blk_spec["name"])
            c = blk_spec["circle"]
            b.AddCircle(pt(*c["center"]), float(c["radius"]))
            for ad in blk_spec["attdefs"]:
                # Mode=8(acAttributeModePreset) 静默填值，避免交互提示
                b.AddAttribute(20.0, 8, ad["tag"], pt(0, 0), ad["tag"], ad["value"])
        for e in spec.get("entities", []):
            if e["t"] == "lwpoly":
                flat = [c for p in e["pts"] for c in p[:2]]
                pl = msp.AddLightWeightPolyline(dbl(flat))
                for i, b_ in enumerate(e.get("bulges", []) or []):
                    if b_:
                        pl.SetBulge(i, float(b_))
                if e["closed"]:
                    pl.Closed = True
                pl.Layer = e["layer"]
            elif e["t"] == "circle":
                obj = msp.AddCircle(pt(*e["center"]), float(e["radius"]))
                obj.Layer = e["layer"]
            elif e["t"] == "line":
                obj = msp.AddLine(pt(*e["start"]), pt(*e["end"]))
                obj.Layer = e["layer"]
            elif e["t"] == "text":
                t = msp.AddText(e["text"], pt(*e["at"]), float(e["height"]))
                t.Layer = e["layer"]
            elif e["t"] == "mtext":
                m = msp.AddMText(pt(*e["at"]), 4000.0,
                                 e["text"].replace("\\P", "\\P"))
                m.Layer = e["layer"]
                m.Height = float(e["height"])
        for ins in spec.get("inserts", []):
            ref = msp.InsertBlock(pt(*ins["at"]), blk_spec["name"], 1.0, 1.0, 1.0, 0.0)
            ref.Layer = spec["layers"][0][0]
            want = {t.upper(): v for t, v in ins["attribs"].items()}
            for attrib in ref.GetAttributes():
                tag = str(attrib.TagString).upper()
                if tag in want:
                    attrib.TextString = want[tag]  # COM 属性值属性名是 TextString
                else:
                    attrib.Delete()  # 该实例不提供此属性 → missing 检测场景
        doc.SaveAs(str(out_dwg))
        try:
            from win32com.client import constants
            dxf_format = int(constants.ac2018_dxf)
        except Exception:
            dxf_format = 64  # ac2018_dxf 的经典枚举值（constants 不可用时的兜底）
        doc.SaveAs(str(out_dxf), dxf_format)
    finally:
        doc.Close(False)


# ───────────────────────── 期望 JSON ─────────────────────────


def _expected_payload(spec, backend: str, acad_version: str | None) -> dict:
    cad_serialized = backend == "com"
    payload = {
        "fixture": spec["name"],
        "unit": "mm",
        "insunits": UNIT_MM,
        "generator": {
            "backend": backend,
            "cad_serialized": cad_serialized,
            "ezdxf_version": ezdxf.__version__ if backend == "ezdxf" else None,
            "acad_version": acad_version,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "note": "" if cad_serialized else
                    "未经真实 CAD 序列化验证（ezdxf 降级生成）；"
                    "本夹具可用于解析解对照，不得用于三方对照判定。",
        },
        "shapes": spec.get("expected_shapes", []),
        "extra": spec.get("expected_extra", {}),
    }
    return payload


def _dispatch_acad():
    """优先早绑定（2025 类型库把 AddBlock 改名 Add、Color 改为 color，早绑定才能用）。"""
    import win32com.client
    try:
        return win32com.client.gencache.EnsureDispatch("AutoCAD.Application")
    except Exception:
        return win32com.client.Dispatch("AutoCAD.Application")


_BUSY_HRESULTS = {-2147418111, -2147417846}  # RPC_E_CALL_REJECTED / RETRYLATER


def _wait_quiescent(app, timeout_s: float = 60.0) -> None:
    import time
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if app.GetAcadState().IsQuiescent:
                return
        except Exception:
            pass
        time.sleep(1.0)


def _render_com_retry(spec, out_dwg: Path, out_dxf: Path, app, attempts: int = 15) -> None:
    """COM 忙碌（RPC_E_CALL_REJECTED 等）时重试；重试前清掉半成品文档。"""
    import time

    import pythoncom
    for i in range(attempts):
        try:
            _render_com(spec, out_dwg, out_dxf, app)
            return
        except pythoncom.com_error as exc:
            hresult = getattr(exc, "hresult", None) or (exc.args[0] if exc.args else None)
            if isinstance(hresult, int) and hresult in _BUSY_HRESULTS and i < attempts - 1:
                time.sleep(1.0 + i * 0.5)
                try:
                    for d in list(app.Documents):
                        d.Close(False)
                except Exception:
                    pass
                continue
            raise


def main() -> int:
    ap = argparse.ArgumentParser(description="黄金图纸生成 + 解析期望值")
    ap.add_argument("--backend", choices=["auto", "com", "ezdxf"], default="auto")
    ap.add_argument("--out-dxf", type=Path, default=Path("tests/fixtures/golden"))
    ap.add_argument("--out-expected", type=Path, default=Path("tests/fixtures/expected"))
    ap.add_argument("--dwg-dir", type=Path, default=None,
                    help="COM 模式同时保存 DWG 的目录（默认不单独存）")
    args = ap.parse_args()

    backend = args.backend
    app = None
    acad_version = None
    if backend in ("auto", "com"):
        try:
            import win32com.client  # noqa: F401
            app = _dispatch_acad()
            acad_version = str(getattr(app, "Version", "unknown"))
            backend = "com"  # 连接成功：auto 升格为 com（此前漏掉导致整批被误降级）
            print(f"[gen] COM 后端就绪：AutoCAD {acad_version}，等待就绪…", file=sys.stderr)
            _wait_quiescent(app)
        except Exception as exc:
            if backend == "com":
                print(f"[gen] 指定 COM 但不可用：{exc}", file=sys.stderr)
                return 3
            print(f"[gen] COM 不可用（{exc}），降级 ezdxf 生成 —— "
                  f"将标注『未经真实 CAD 序列化验证』", file=sys.stderr)
            backend = "ezdxf"
    if backend not in ("com", "ezdxf"):
        backend = "ezdxf"

    args.out_dxf.mkdir(parents=True, exist_ok=True)
    args.out_expected.mkdir(parents=True, exist_ok=True)
    dwg_dir = args.dwg_dir
    if dwg_dir is not None:
        dwg_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for spec in SPECS:
        out_dxf = (args.out_dxf / f"{spec['name']}.dxf").resolve()
        try:
            if backend == "com":
                out_dwg = ((dwg_dir / f"{spec['name']}.dwg") if dwg_dir
                           else out_dxf.with_suffix(".dwg")).resolve()
                _render_com_retry(spec, out_dwg, out_dxf, app)
            else:
                _render_ezdxf(spec, out_dxf)
        except Exception as exc:
            print(f"[gen] 夹具 {spec['name']} 以 {backend} 生成失败：{exc}",
                  file=sys.stderr)
            # 单夹具失败：整体降级为 ezdxf 重来，保证结果一致可信
            if backend == "com":
                print(f"[gen] 整体降级 ezdxf（{spec['name']} 失败）", file=sys.stderr)
                backend = "ezdxf"
                _render_ezdxf(spec, out_dxf)
            else:
                raise
        payload = _expected_payload(spec, backend, acad_version)
        (args.out_expected / f"{spec['name']}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        results.append({"fixture": spec["name"], "backend": backend,
                        "dxf": str(out_dxf)})

    if app is not None:
        try:
            if not bool(getattr(app, "Visible", False)):
                app.Quit()
        except Exception:
            pass

    summary = {
        "backend": backend,
        "cad_serialized": backend == "com",
        "fixtures": results,
        "note": "" if backend == "com" else
                "未经真实 CAD 序列化验证（ezdxf 降级）；不得用于三方对照判定",
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

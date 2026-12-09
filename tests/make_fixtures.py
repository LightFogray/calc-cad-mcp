"""tests/make_fixtures.py — 生成《真实图纸验收清单》对应的合成 DXF 夹具。

用法：
    python tests/make_fixtures.py [输出目录]   # 默认 tests/fixtures

夹具与 docs/acceptance-checklist.md 一一对应（合成版，真实图纸到位后补充对照）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import ezdxf


def _new(version="R2018", insunits=4):
    doc = ezdxf.new(version, setup=True)
    if insunits is not None:
        doc.header["$INSUNITS"] = insunits
    return doc


def basic_types() -> ezdxf.Document:
    """全类型：LINE/CIRCLE/ARC/POINT/LWPOLYLINE(直/弧)/POLYLINE/INSERT/TEXT/MTEXT/DIMENSION/HATCH。"""
    doc = _new()
    msp = doc.modelspace()
    doc.layers.add("几何", color=7)
    msp.add_line((0, 0), (1000, 0), dxfattribs={"layer": "几何"})
    msp.add_lwpolyline([(0, 0), (1000, 0), (1000, 500), (0, 500)],
                       close=True, dxfattribs={"layer": "几何"})
    msp.add_lwpolyline([(0, 0, 0.4142), (500, 0, 0), (500, 300, 0)],
                       format="xyb", dxfattribs={"layer": "几何"})
    msp.add_circle((2000, 500), 200, dxfattribs={"layer": "几何"})
    msp.add_arc((2500, 500), 150, 0, 135, dxfattribs={"layer": "几何"})
    msp.add_point((10, 10))
    t = msp.add_text("single line text", height=25)
    t.set_placement((0, -100))
    msp.add_mtext("multi line\\Ptext sample", dxfattribs={"char_height": 30, "insert": (0, -200)})
    pl = msp.add_polyline2d([(3000, 0), (3500, 0), (3500, 300)])
    pl.close(True)
    blk = doc.blocks.new("SYM")
    blk.add_circle((0, 0), 50)
    msp.add_blockref("SYM", (4000, 400), dxfattribs={"rotation": 30})
    dim = msp.add_linear_dim(base=(0, -300), p1=(0, 0), p2=(1000, 0))
    dim.render()
    msp.add_hatch()
    return doc


def chinese_content() -> ezdxf.Document:
    """中文图层 / 中文文字 / 中文块名与属性。"""
    doc = _new()
    msp = doc.modelspace()
    for name, color in (("建筑-墙体", 1), ("建筑-门窗", 2), ("注释", 3)):
        doc.layers.add(name, color=color)
    msp.add_lwpolyline([(0, 0), (6000, 0), (6000, 3000), (0, 3000)],
                       close=True, dxfattribs={"layer": "建筑-墙体"})
    t = msp.add_text("一层平面图 1:100", height=200, dxfattribs={"layer": "注释"})
    t.set_placement((0, -500))
    msp.add_mtext("设计说明：\\P1. 尺寸单位为毫米。\\P2. 标高单位为米。",
                  dxfattribs={"char_height": 150, "insert": (7000, 3000), "layer": "注释"})
    blk = doc.blocks.new("门")
    blk.add_attdef("编号", insert=(0, 0), text="M-0000")
    blk.add_attdef("宽度", insert=(0, 100), text="900")
    blk.add_line((0, 0), (900, 0))
    ins = msp.add_blockref("门", (1000, 0), dxfattribs={"layer": "建筑-门窗"})
    ins.add_attrib("编号", "M-1021")
    ins.add_attrib("宽度", "1000")
    return doc


def attribute_blocks() -> ezdxf.Document:
    """属性块：空值、重复主键（DAT-002/003 场景）。"""
    doc = _new()
    msp = doc.modelspace()
    blk = doc.blocks.new("阀门")
    blk.add_attdef("编号", insert=(0, 0), text="V-0000")
    blk.add_attdef("口径", insert=(0, 50), text="DN100")
    blk.add_circle((0, 0), 100)
    positions = [(0, 0, "V-001", "DN100"), (500, 0, "V-001", "DN150"),  # 重复编号
                 (1000, 0, "", "DN100"),                                # 空编号
                 (1500, 0, "V-002", "DN100")]
    for x, y, code, bore in positions:
        ins = msp.add_blockref("阀门", (x, y))
        ins.add_attrib("编号", code)
        ins.add_attrib("口径", bore)
    return doc


def arcs_polyline() -> ezdxf.Document:
    """圆弧多段线（不同 bulge），供 Phase 2 面积离散误差验收。"""
    doc = _new()
    msp = doc.modelspace()
    doc.layers.add("弧段", color=4)
    # 半圆（bulge=1）、1/4 圆（0.4142）、浅弧（0.2）
    msp.add_lwpolyline([(0, 0, 1.0), (1000, 0, 0)], format="xyb", close=True,
                       dxfattribs={"layer": "弧段"})
    msp.add_lwpolyline([(2000, 0, 0.4142), (2500, 0, 0), (2500, 500, 0)],
                       format="xyb", close=True, dxfattribs={"layer": "弧段"})
    msp.add_lwpolyline([(4000, 0, 0.2), (4800, 0, -0.2), (4800, 400, 0)],
                       format="xyb", close=True, dxfattribs={"layer": "弧段"})
    return doc


def open_and_degenerate() -> ezdxf.Document:
    """未闭合边界 / 自交（蝴蝶结）/ 重复点 / 退化（两点重合）——GEO-001/002 场景。"""
    doc = _new()
    msp = doc.modelspace()
    doc.layers.add("边界", color=5)
    msp.add_lwpolyline([(0, 0), (1000, 0), (1000, 500)],
                       dxfattribs={"layer": "边界"})  # 未闭合
    msp.add_lwpolyline([(2000, 0), (3000, 0), (2000, 500), (3000, 500)],
                       close=True, dxfattribs={"layer": "边界"})  # 自交
    msp.add_lwpolyline([(4000, 0), (4800, 0), (4800, 0), (4800, 400), (4000, 400)],
                       close=True, dxfattribs={"layer": "边界"})  # 重复点
    msp.add_lwpolyline([(6000, 0), (6000, 0)],
                       close=True, dxfattribs={"layer": "边界"})  # 退化
    return doc


def imperial_feet() -> ezdxf.Document:
    """$INSUNITS=2（英尺）→ 单位未知 + 警告。"""
    doc = _new(insunits=2)
    doc.modelspace().add_line((0, 0), (10, 0))
    return doc


def legacy_r12() -> ezdxf.Document:
    """R12 旧版：无 $INSUNITS、POLYLINE、ASCII 文本。"""
    doc = _new(version="R12", insunits=None)
    msp = doc.modelspace()
    pl = msp.add_polyline2d([(0, 0), (100, 0), (100, 50)])
    pl.close(True)
    t = msp.add_text("R12 LEGACY TEXT", height=5)
    t.set_placement((0, -10))
    return doc


def large_drawing() -> ezdxf.Document:
    """超大图纸：3000 条线（100×30 网格），单位 m。"""
    doc = _new(insunits=6)
    msp = doc.modelspace()
    for i in range(100):
        for j in range(30):
            msp.add_line((i * 5.0, j * 5.0), (i * 5.0 + 3.0, j * 5.0 + 3.0))
    return doc


FIXTURES = {
    "basic_types.dxf": basic_types,
    "chinese_content.dxf": chinese_content,
    "attribute_blocks.dxf": attribute_blocks,
    "arcs_polyline.dxf": arcs_polyline,
    "open_and_degenerate.dxf": open_and_degenerate,
    "imperial_feet.dxf": imperial_feet,
    "legacy_r12.dxf": legacy_r12,
    "large_drawing.dxf": large_drawing,
}


def main(out_dir: str | Path | None = None) -> Path:
    out = Path(out_dir) if out_dir else Path(__file__).parent / "fixtures"
    out.mkdir(parents=True, exist_ok=True)
    for name, builder in FIXTURES.items():
        doc = builder()
        doc.saveas(out / name)
        print(f"wrote {out / name}")
    return out


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)

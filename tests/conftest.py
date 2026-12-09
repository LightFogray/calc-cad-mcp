"""pytest 共享夹具：合成 DXF 工厂（不依赖真实工程图，CI 可跑）。"""

from __future__ import annotations

import ezdxf
import pytest


@pytest.fixture
def dxf_factory(tmp_path):
    """生成合成 DXF。insunits=None 表示不写 $INSUNITS（仅 R12 能真正缺失）。"""

    def _make(name="t.dxf", dxfversion="R2018", insunits=4, setup=None):
        doc = ezdxf.new(dxfversion, setup=True)
        if insunits is not None:
            doc.header["$INSUNITS"] = insunits
        if setup is not None:
            setup(doc)
        p = tmp_path / name
        doc.saveas(p)
        return p

    return _make


def populate_basic(doc: "ezdxf.Document") -> None:
    """构造覆盖全部必支持实体类型 + 一个不支持类型（HATCH）的场景。"""
    msp = doc.modelspace()
    doc.layers.add("墙线", color=1)
    doc.layers.add("门窗", color=2)
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "墙线"})
    msp.add_lwpolyline([(0, 0), (100, 0), (100, 50)],
                       close=True, dxfattribs={"layer": "墙线"})
    msp.add_lwpolyline([(0, 0, 0.5), (50, 0, 0), (50, 30, 0)],
                       format="xyb", dxfattribs={"layer": "墙线"})
    msp.add_circle((200, 200), 30, dxfattribs={"layer": "门窗"})
    msp.add_arc((300, 300), 20, 0, 90)
    msp.add_point((5, 5))
    t = msp.add_text("中文标注", height=2.5)
    t.set_placement((10, 10))
    msp.add_mtext(r"多行文字\P第二行", dxfattribs={"char_height": 3, "insert": (20, 20)})
    blk = doc.blocks.new("阀门")
    blk.add_attdef("编号", insert=(0, 0), text="V-000")
    blk.add_line((0, 0), (5, 5))
    ins_empty = msp.add_blockref("阀门", (400, 400))
    ins_empty.add_attrib("编号", "")  # 空属性：DAT-002 场景
    ins_val = msp.add_blockref("阀门", (500, 500))
    ins_val.add_attrib("编号", "V-001")
    dim = msp.add_linear_dim(base=(0, -10), p1=(0, 0), p2=(100, 0))
    dim.render()
    msp.add_hatch()  # 暂不支持类型：应登记 + warning
    legacy = msp.add_polyline2d([(0, 0), (10, 0), (10, 10)])
    legacy.close(True)
    # 图纸空间实体（默认 space=model 不应出现）
    paper_names = [n for n in doc.layouts.names() if n.lower() != "model"]
    if paper_names:
        doc.layouts.get(paper_names[0]).add_line((0, 0), (1, 1))

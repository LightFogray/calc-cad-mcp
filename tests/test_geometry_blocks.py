"""count_block_references 测试：计数、阵列因子、嵌套展开、空值/缺属性/主键重复。"""

import pytest

from cad_calc.adapters import load_drawing
from cad_calc.geometry.blocks import count_block_references


def _populate(doc):
    """4 个阀门 INSERT：V-001、V-001（重复）、空编号、V-002。"""
    msp = doc.modelspace()
    blk = doc.blocks.new("阀门")
    blk.add_attdef("编号", insert=(0, 0), text="V-0000")
    blk.add_attdef("口径", insert=(0, 50), text="DN100")
    blk.add_circle((0, 0), 100)
    for x, code in ((0, "V-001"), (500, "V-001"), (1000, ""), (1500, "V-002")):
        ins = msp.add_blockref("阀门", (x, 0))
        ins.add_attrib("编号", code)
        ins.add_attrib("口径", "DN100")
    # 缺属性的实例：只给编号，不给口径
    ins5 = msp.add_blockref("阀门", (2000, 0))
    ins5.add_attrib("编号", "V-003")
    return doc


def _snap(dxf_factory, setup):
    return load_drawing(dxf_factory(setup=setup))


def test_basic_count_and_duplicates(dxf_factory):
    r = count_block_references(_snap(dxf_factory, _populate))
    item = next(i for i in r.items if i.block_name == "阀门")
    assert item.reference_count == 5
    assert item.nested_instance_count == 0
    # 空编号的句柄入空值清单
    assert len(item.empty_attribute_handles) == 1
    # 主键重复：V-001 ×2
    r2 = count_block_references(_snap(dxf_factory, _populate), attribute_key="编号")
    item2 = next(i for i in r2.items if i.block_name == "阀门")
    assert item2.duplicate_keys.get("V-001") and len(item2.duplicate_keys["V-001"]) == 2
    assert item2.duplicate_keys.get("V-002") is None


def test_missing_attribute_detected(dxf_factory):
    r = count_block_references(_snap(dxf_factory, _populate))
    item = next(i for i in r.items if i.block_name == "阀门")
    assert len(item.missing_attribute_handles) == 1  # V-003 缺"口径"


def test_array_insert_multiplied(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        blk = doc.blocks.new("SYM")
        blk.add_circle((0, 0), 10)
        msp.add_blockref("SYM", (0, 0),
                         dxfattribs={"column_count": 3, "row_count": 2})  # 3×2 阵列

    r = count_block_references(_snap(dxf_factory, setup))
    item = next(i for i in r.items if i.block_name == "SYM")
    assert item.reference_count == 6
    assert item.nested_instance_count == 0


def test_nested_expansion(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        valve = doc.blocks.new("阀门")
        valve.add_circle((0, 0), 10)
        room = doc.blocks.new("房间")
        room.add_blockref("阀门", (0, 0))
        room.add_blockref("阀门", (100, 0))
        msp.add_blockref("房间", (0, 0))
        msp.add_blockref("房间", (1000, 0))
        msp.add_blockref("房间", (2000, 0))

    r = count_block_references(_snap(dxf_factory, setup))
    by_name = {i.block_name: i for i in r.items}
    assert by_name["房间"].reference_count == 3
    assert by_name["阀门"].reference_count == 6  # 3 房间 × 2 阀门
    assert by_name["阀门"].nested_instance_count == 6


def test_nested_expansion_disabled(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        valve = doc.blocks.new("阀门")
        valve.add_circle((0, 0), 10)
        room = doc.blocks.new("房间")
        room.add_blockref("阀门", (0, 0))
        msp.add_blockref("房间", (0, 0))

    r = count_block_references(_snap(dxf_factory, setup), expand_nested=False)
    by_name = {i.block_name: i for i in r.items}
    assert by_name["阀门"].reference_count == 0  # 不展开时模型空间无直接引用
    assert r.summary["expand_nested"] is False


def test_block_name_filter_matches_nested_only_target(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        valve = doc.blocks.new("阀门")
        valve.add_circle((0, 0), 10)
        room = doc.blocks.new("房间")
        room.add_blockref("阀门", (0, 0))
        msp.add_blockref("房间", (0, 0))

    r = count_block_references(_snap(dxf_factory, setup), block_name="阀门")
    assert {i.block_name for i in r.items} == {"阀门"}
    assert next(i for i in r.items).reference_count == 1


def test_blocks_work_without_unit(dxf_factory):
    """计数不涉及量纲：单位未知也能数（unit=None 如实回显）。"""
    snap = load_drawing(dxf_factory(name="r12b.dxf", dxfversion="R12",
                                    insunits=None, setup=_populate))
    r = count_block_references(snap)
    assert r.unit is None
    assert r.effective_params.unit is None
    item = next(i for i in r.items if i.block_name == "阀门")
    assert item.reference_count == 5


def test_effective_params_echo(dxf_factory):
    r = count_block_references(_snap(dxf_factory, _populate),
                               attribute_key="编号", expand_nested=True)
    ep = r.effective_params
    assert ep.mode == "blocks" and ep.attribute_key == "编号"
    assert ep.expand_nested is True and ep.max_depth == 8


def test_bad_params_rejected(dxf_factory):
    with pytest.raises(ValueError):
        count_block_references(_snap(dxf_factory, _populate), max_depth=0)

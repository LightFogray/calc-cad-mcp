"""变异注入（属性缺陷）：重复块编号 / 空属性 / 缺属性 的检出。"""

import ezdxf

from cad_calc.adapters import load_drawing
from cad_calc.geometry.blocks import count_block_references


def _base_doc():
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    blk = doc.blocks.new("阀门")
    blk.add_attdef("编号", insert=(0, 0), text="V-0000")
    blk.add_attdef("口径", insert=(0, 50), text="DN100")
    blk.add_circle((0, 0), 50)
    return doc


def _build(tmp_path, name, inserts):
    doc = _base_doc()
    for at, attribs in inserts:
        ref = doc.modelspace().add_blockref("阀门", at)
        for tag, val in attribs.items():
            ref.add_attrib(tag, val)
    p = tmp_path / f"{name}.dxf"
    doc.saveas(p)
    return load_drawing(p)


def test_mutate_duplicate_block_number(tmp_path):
    snap = _build(tmp_path, "dupnum", [
        ((0, 0), {"编号": "A-001", "口径": "DN100"}),
        ((500, 0), {"编号": "A-001", "口径": "DN150"}),  # 注入：重复编号
        ((1000, 0), {"编号": "A-002", "口径": "DN100"}),
    ])
    item = count_block_references(snap, attribute_key="编号").items[0]
    assert item.duplicate_keys == {"A-001": item.duplicate_keys["A-001"]}
    assert len(item.duplicate_keys["A-001"]) == 2


def test_mutate_empty_attribute(tmp_path):
    snap = _build(tmp_path, "emptyattr", [
        ((0, 0), {"编号": "A-001", "口径": "DN100"}),
        ((500, 0), {"编号": "", "口径": "DN100"}),  # 注入：空编号
    ])
    item = count_block_references(snp := snap, attribute_key="编号").items[0]
    assert len(item.empty_attribute_handles) == 1
    del snp


def test_mutate_missing_attribute(tmp_path):
    snap = _build(tmp_path, "missattr", [
        ((0, 0), {"编号": "A-001", "口径": "DN100"}),
        ((500, 0), {"编号": "A-002"}),  # 注入：缺"口径"
    ])
    item = count_block_references(snap, attribute_key="编号").items[0]
    assert len(item.missing_attribute_handles) == 1


def test_clean_graph_has_no_defects(tmp_path):
    """对照：未注入缺陷时不报空值/缺属性/重复。"""
    snap = _build(tmp_path, "clean", [
        ((0, 0), {"编号": "A-001", "口径": "DN100"}),
        ((500, 0), {"编号": "A-002", "口径": "DN150"}),
    ])
    item = count_block_references(snap, attribute_key="编号").items[0]
    assert item.empty_attribute_handles == []
    assert item.missing_attribute_handles == []
    assert item.duplicate_keys == {}

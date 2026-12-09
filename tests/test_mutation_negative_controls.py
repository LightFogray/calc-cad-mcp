"""变异注入的负向验证（阴性对照）：未注入缺陷的正确图形不得被误报。

与 test_mutation_*.py 的正向检出互补——证明检测器没有"见什么都报"。
"""

import ezdxf
import pytest

from cad_calc.adapters import load_drawing
from cad_calc.geometry import compute_line_stats, compute_polygons
from cad_calc.geometry.blocks import count_block_references
from cad_calc.geometry.polygons import is_closed_polyline


def _snap(tmp_path, name, setup):
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    setup(doc.modelspace())
    p = tmp_path / f"{name}.dxf"
    doc.saveas(p)
    return load_drawing(p)


def test_negative_clean_rect_no_defects_no_warnings(tmp_path):
    """对照 1：干净矩形 → valid、defects 空、快照零警告。"""
    snap = _snap(tmp_path, "neg_rect", lambda msp: msp.add_lwpolyline(
        [(0, 0), (200, 0), (200, 100), (0, 100)], close=True))
    item = compute_polygons(snap).items[0]
    assert item.status.value == "valid"
    assert item.defects == []
    assert item.is_valid is True and item.is_simple is True
    assert snap.warnings == []


def test_negative_small_circle_still_valid(tmp_path):
    """对照 2：极小但合法的圆（r=0.5mm）→ valid，不得误判退化。"""
    snap = _snap(tmp_path, "neg_circle", lambda msp: msp.add_circle((0, 0), 0.5))
    import math
    item = compute_polygons(snap).items[0]
    assert item.status.value == "valid"
    assert item.area_m2 == pytest.approx(math.pi * 0.0005 ** 2, rel=1e-12)
    assert item.defects == []


def test_negative_open_polyline_normal_in_line_stats(tmp_path):
    """对照 3：开口多段线在线统计里是正常对象，不是缺陷也不是"被排除的闭合线"。"""
    snap = _snap(tmp_path, "neg_open", lambda msp: msp.add_lwpolyline(
        [(0, 0), (100, 0), (100, 50)], close=False))
    r = compute_line_stats(snap)
    assert r.items[0].segment_count == 1
    assert r.items[0].excluded_closed_count == 0
    assert r.summary["excluded_closed_polylines"] == 0
    assert r.errors == []
    for rec in snap.entities:
        assert is_closed_polyline(rec) is False  # 判定为开口，而非报错


def test_negative_min_len_disabled_filters_nothing(tmp_path):
    """对照 4：不启用 min_len_filter 时任何线都不被过滤。"""
    snap = _snap(tmp_path, "neg_minlen", lambda msp: (
        msp.add_line((0, 0), (100, 0)),
        msp.add_line((0, 0), (0.3, 0))))  # 0.3mm 碎线
    r = compute_line_stats(snap)
    assert r.items[0].segment_count == 2
    assert r.items[0].min_len_filtered_count == 0
    assert r.effective_params.min_len_filter is None


def test_negative_clean_block_attrs_no_findings(tmp_path):
    """对照 5：属性齐全且主键唯一的块 → 空值/缺属性/重复全部为空。"""

    def setup_doc(doc):
        blk = doc.blocks.new("阀")
        blk.add_attdef("编号", insert=(0, 0), text="V-0")
        blk.add_circle((0, 0), 10)
        for i, code in enumerate(("V-1", "V-2")):
            ref = doc.modelspace().add_blockref("阀", (i * 100, 0))
            ref.add_attrib("编号", code)

    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    setup_doc(doc)
    p = tmp_path / "neg_attr.dxf"
    doc.saveas(p)
    item = count_block_references(load_drawing(p), attribute_key="编号").items[0]
    assert item.empty_attribute_handles == []
    assert item.missing_attribute_handles == []
    assert item.duplicate_keys == {}
    assert item.reference_count == 2


def test_negative_matching_explicit_unit_no_mismatch_warning(tmp_path):
    """对照 6：显式单位与 $INSUNITS 一致 → 不得出现"不一致"警告。"""
    snap = _snap(tmp_path, "neg_unit", lambda msp: msp.add_line((0, 0), (1, 1)))
    s2 = load_drawing(str(snap.source_path), unit="mm")
    assert s2.unit_source == "explicit_param"
    assert not any("不一致" in w for w in s2.warnings)

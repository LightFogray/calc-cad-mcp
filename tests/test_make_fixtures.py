"""make_fixtures 生成器测试：产物存在且可被适配器读取。"""

import make_fixtures
from cad_calc.adapters import load_drawing


def test_all_fixtures_generated_and_readable(tmp_path):
    out = make_fixtures.main(tmp_path)
    names = set(make_fixtures.FIXTURES)
    assert {p.name for p in out.glob("*.dxf")} == names

    snap = load_drawing(out / "attribute_blocks.dxf")
    inserts = [e for e in snap.entities if e.entity_type == "INSERT"]
    assert len(inserts) == 4
    codes = [e.attributes.get("编号") for e in inserts]
    assert "" in codes and codes.count("V-001") == 2  # 空值 + 重复主键场景就位

    snap_cn = load_drawing(out / "chinese_content.dxf")
    assert any(e.entity_type == "TEXT" and e.geometry.text == "一层平面图 1:100"
               for e in snap_cn.entities)
    assert any(b.name == "门" and b.attribute_tags == ["编号", "宽度"]
               for b in snap_cn.block_definitions)

    snap_open = load_drawing(out / "open_and_degenerate.dxf")
    closed_flags = {e.closed for e in snap_open.entities if e.entity_type == "LWPOLYLINE"}
    assert False in closed_flags and True in closed_flags

    snap_r12 = load_drawing(out / "legacy_r12.dxf")
    assert snap_r12.unit is None
    assert any("$INSUNITS" in w for w in snap_r12.warnings)

    snap_big = load_drawing(out / "large_drawing.dxf")
    assert snap_big.entity_count_by_type.get("LINE") == 3000

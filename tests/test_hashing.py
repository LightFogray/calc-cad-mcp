"""哈希测试：文件哈希绑定字节，几何哈希跨重存稳定、对几何修改敏感、对纯属性变化不敏感。"""

import ezdxf

from cad_calc.adapters import load_drawing
from cad_calc.core.hashing import file_sha256, snapshot_geometry_hash


def _scene(save_to):
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "A"})
    msp.add_circle((50, 50), 25, dxfattribs={"layer": "A"})
    doc.saveas(save_to)
    return save_to


def test_file_hash_stable(tmp_path):
    p = _scene(tmp_path / "a.dxf")
    assert file_sha256(p) == file_sha256(p)


def test_geometry_hash_stable_across_resave(tmp_path):
    """同一文档两次另存：文件字节可能不同（时间戳等），几何哈希必须一致。"""
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    doc.modelspace().add_line((0, 0), (100, 0), dxfattribs={"layer": "A"})
    f1 = tmp_path / "v1.dxf"
    f2 = tmp_path / "v2.dxf"
    doc.saveas(f1)
    doc.saveas(f2)
    s1, s2 = load_drawing(f1), load_drawing(f2)
    assert s1.geometry_hash == s2.geometry_hash


def test_geometry_hash_sensitive_to_geometry(tmp_path):
    f1 = _scene(tmp_path / "same1.dxf")
    f2 = _scene(tmp_path / "same2.dxf")
    assert load_drawing(f1).geometry_hash == load_drawing(f2).geometry_hash
    # 改动几何（移动端点）→ 哈希必须变化
    doc = ezdxf.readfile(f1)
    doc.modelspace().query("LINE").first.dxf.end = (200, 0)
    f3 = tmp_path / "changed.dxf"
    doc.saveas(f3)
    assert load_drawing(f1).geometry_hash != load_drawing(f3).geometry_hash


def test_geometry_hash_ignores_pure_attributes(tmp_path):
    """颜色变化属 attribute_changed 范畴，几何哈希刻意不敏感（设计决策的回归测试）。"""
    f1 = _scene(tmp_path / "c1.dxf")
    doc = ezdxf.readfile(f1)
    doc.modelspace().query("LINE").first.dxf.color = 5
    f2 = tmp_path / "c2.dxf"
    doc.saveas(f2)
    assert load_drawing(f1).geometry_hash == load_drawing(f2).geometry_hash
    assert load_drawing(f1).drawing_hash != load_drawing(f2).drawing_hash


def test_snapshot_hash_consistency(tmp_path):
    f = _scene(tmp_path / "x.dxf")
    s = load_drawing(f)
    assert s.drawing_hash == file_sha256(f)
    assert s.geometry_hash == snapshot_geometry_hash(s)

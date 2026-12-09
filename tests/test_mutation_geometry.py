"""变异注入（几何缺陷）：对已知正确的图注入缺陷，断言读取+计算路径能检出。

注入方式：ezdxf 直接改图（变异器），验证一律走 load_drawing（读取路径），
与生成/变异代码零共享 —— 保证"读路径独立检出"而非"写入者自知"。
"""

import ezdxf
import pytest

from cad_calc.adapters import load_drawing
from cad_calc.geometry import compute_polygons

RECT = [(0, 0), (200, 0), (200, 100), (0, 100)]


def _good(doc):
    doc.modelspace().add_lwpolyline(RECT, close=True, dxfattribs={"layer": "G"})


def _mutated(tmp_path, name, mutate):
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    _good(doc)
    mutate(doc)
    p = tmp_path / f"{name}.dxf"
    doc.saveas(p)
    return load_drawing(p)


def _first_status(snap):
    r = compute_polygons(snap, tolerance=0.01)
    return r.items[0].status.value, r.items[0].area_m2, r.items[0]


def test_mutate_break_closure(tmp_path):
    def mutate(doc):
        pl = doc.modelspace().query("LWPOLYLINE").first
        pl.closed = False  # 打断闭合
    status, area, _ = _first_status(_mutated(tmp_path, "break", mutate))
    assert status == "not_closed"
    assert area is None


def test_mutate_make_self_intersect(tmp_path):
    def mutate(doc):
        pl = doc.modelspace().query("LWPOLYLINE").first
        pts = list(pl.get_points("xy"))
        pts[2], pts[3] = pts[3], pts[2]  # 交换后两顶点 → 边交叉成蝴蝶结
        pl.set_points(pts, format="xy")
    status, area, item = _first_status(_mutated(tmp_path, "bowtie", mutate))
    assert status == "self_intersecting"
    assert area is None
    assert item.self_intersection_reason


def test_mutate_duplicate_vertex(tmp_path):
    def mutate(doc):
        pl = doc.modelspace().query("LWPOLYLINE").first
        pts = list(pl.get_points("xy"))
        pts.insert(2, pts[1])  # 制造重复点
        pl.set_points(pts, format="xy")
    status, area, item = _first_status(_mutated(tmp_path, "dup", mutate))
    assert status == "duplicate_points"
    assert area is None
    assert 1 in item.duplicate_point_indices


def test_explicit_unit_override_semantics_and_consequence(tmp_path):
    """【改名+限定能力边界】显式单位覆盖的语义与后果（原名：单位错配）。

    能力边界（勿夸大）：
    - 本用例验证的是"显式覆盖单位时的留痕与数值后果"，
      不是"自动识别错误单位"的能力；
    - 可检出：显式参数与 $INSUNITS 检测值冲突（发警告+unit_source=explicit_param）；
    - 不可检出：单位"一致地错"（如图纸画错比例、$INSUNITS 本身写错）——
      此时无任何信号，只能靠人工核对，见 known-limitations 第 34 条。
    """
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    _good(doc)
    p = tmp_path / "unitmm.dxf"
    doc.saveas(p)
    snap = load_drawing(p, unit="cm")
    assert snap.unit.value == "cm"
    assert snap.unit_source == "explicit_param"
    assert any("不一致" in w for w in snap.warnings)
    # 后果：200×100 图纸单位被当作 cm → 2m × 1m = 2 m²（数值放大 100 倍）
    r = compute_polygons(snap)
    assert r.items[0].area_m2 == pytest.approx(2.0, rel=1e-12)
    assert r.effective_params.unit == "cm"


def test_mutate_imperial_header_flagged(tmp_path):
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 2  # 英尺
    _good(doc)
    p = tmp_path / "imperial.dxf"
    doc.saveas(p)
    snap = load_drawing(p)
    assert snap.unit is None
    assert any("英尺" in w for w in snap.warnings)
    with pytest.raises(Exception) as ei:
        compute_polygons(snap)
    from cad_calc.core.errors import CadCalcError
    assert isinstance(ei.value, CadCalcError)
    assert ei.value.code == "UNIT_UNKNOWN"


def test_mutate_arc_enters_approx_bucket(tmp_path):
    """注入弧段后必须落入含弧桶（approx=true），纯直线时必须不在。"""
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0, 0.6), (400, 0, 0.0), (400, 300, 0.0)],
                       format="xyb", close=True, dxfattribs={"layer": "G"})
    p = tmp_path / "arc.dxf"
    doc.saveas(p)
    item = compute_polygons(load_drawing(p), tolerance=0.01).items[0]
    assert item.approx is True and item.approx_segments >= 8
    # 同几何去掉 bulge → exact 桶（证明分桶由几何决定，不是常量）
    doc2 = ezdxf.new("R2018", setup=True)
    doc2.header["$INSUNITS"] = 4
    doc2.modelspace().add_lwpolyline([(0, 0), (400, 0), (400, 300)],
                                     close=True, dxfattribs={"layer": "G"})
    p2 = tmp_path / "pure.dxf"
    doc2.saveas(p2)
    item2 = compute_polygons(load_drawing(p2), tolerance=0.01).items[0]
    assert item2.approx is False

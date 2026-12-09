"""A0 · diagnose_context 测试：期望值全部独立解析计算（不用被测工具生成）。

覆盖：OCS 数学（对照 ezdxf 独立实现）、旋转/镜像/嵌套/截断、extrusion 镜像、
图纸空间、代理实体、只读承诺、单位未知原样返回、字段完备性、负向元验证。
"""

import math

import ezdxf
import pytest
from ezdxf.document import Drawing

from cad_calc.adapters import load_drawing
from cad_calc.core.errors import CadCalcError, ErrorCode
from cad_calc.tray import ocs
from cad_calc.tray.diagnose_service import diagnose

# ────────────────── OCS 数学单测 ──────────────────


@pytest.mark.parametrize("normal", [
    (0, 0, 1), (0, 0, -1), (0.5, 0.5, 0.7071067811865476),
    (1, 0, 0), (0, 1, 0), (0.01, 0.01, 1), (3, 4, 5), (-2, 7, 1),
])
def test_ocs_axes_match_ezdxf_oracle(normal):
    """独立参照：ezdxf.math.OCS 的任意轴实现（第三方实现，非本工具输出）。"""
    from ezdxf.math import OCS
    o = OCS(normal)
    ax, ay, az = ocs.arbitrary_axes(normal)
    assert all(abs(a - b) < 1e-9 for a, b in zip(ax, o.ux))
    assert all(abs(a - b) < 1e-9 for a, b in zip(ay, o.uy))


def test_ocs_identity_for_default_extrusion():
    assert ocs.ocs_to_wcs((10, 20, 3), (0, 0, 1)) == (10.0, 20.0, 3.0)


def test_ocs_mirror_z_negative():
    """extrusion=(0,0,-1)：(x,y,z) → (−x, y, −z)，行列式 −1（镜像）。"""
    assert ocs.ocs_to_wcs((10, 20, 3), (0, 0, -1)) == (-10.0, 20.0, -3.0)
    assert ocs.is_ocs_flipped((0, 0, -1)) is True
    assert ocs.is_ocs_flipped((0, 0, 1)) is False
    assert ocs.is_ocs_flipped(None) is False


def test_insert_transform_rotation_scale_mirror():
    p = ocs.transform_insert((10, 0, 0), (100, 200, 0), 30.0, 1.0, 1.0)
    assert (round(p[0], 9), round(p[1], 9)) == (
        round(100 + 10 * math.cos(math.radians(30)), 9),
        round(200 + 10 * math.sin(math.radians(30)), 9))
    m = ocs.transform_insert((30, 10, 0), (500, 500, 0), 0.0, -2.0, 2.0)
    assert m == (440.0, 520.0, 0.0)


def test_apply_chain_order_outer_to_inner():
    """链表为外→内；数学上先内后外：p_world = T1(T2(T3(p)))。"""
    chain = [
        {"block_name": "L1", "insert_point": (1000, 1000, 0), "rotation": 0,
         "xscale": 1, "yscale": 1},
        {"block_name": "L2", "insert_point": (10, 0, 0), "rotation": 90,
         "xscale": 1, "yscale": 1},
    ]
    # p=(0,1,0) --T2: 插入(10,0)+R90·(0,1)=(10-1? R90(0,1)=(-1,0)→(9,0)
    p = ocs.apply_chain((0, 1, 0), chain)
    assert (round(p[0], 9), round(p[1], 9)) == (1009.0, 1000.0)


# ────────────────── 夹具 ──────────────────────────


def _build(tmp_path, name="diag.dxf"):
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()

    blk = doc.blocks.new("ROT30")
    blk.add_line((10, 0), (50, 0))
    msp.add_blockref("ROT30", (100, 200), dxfattribs={"rotation": 30})
    h_rot = [e for e in blk if e.dxftype() == "LINE"][0].dxf.handle

    mblk = doc.blocks.new("MIR")
    mblk.add_circle((30, 10), 5)
    msp.add_blockref("MIR", (500, 500), dxfattribs={"xscale": -2, "yscale": 2})
    h_mir = [e for e in mblk if e.dxftype() == "CIRCLE"][0].dxf.handle

    flip = msp.add_circle((80, 60), 20, dxfattribs={"extrusion": (0, 0, -1)})

    psp = doc.layouts.get("Layout1")
    psp.add_line((0, 0), (100, 100))
    h_paper = [e for e in psp if e.dxftype() == "LINE"][0].dxf.handle

    b4 = doc.blocks.new("L4")
    b4.add_line((1, 1), (2, 2))
    b3 = doc.blocks.new("L3")
    b3.add_blockref("L4", (10, 10))
    b2 = doc.blocks.new("L2")
    b2.add_blockref("L3", (20, 20))
    b1 = doc.blocks.new("L1")
    b1.add_blockref("L2", (30, 30))
    msp.add_blockref("L1", (1000, 1000))
    h_deep = [e for e in b4 if e.dxftype() == "LINE"][0].dxf.handle

    msp.new_entity("ACAD_PROXY_ENTITY", dxfattribs={"layer": "0"})
    h_proxy = [e for e in msp if e.dxftype() == "ACAD_PROXY_ENTITY"][0].dxf.handle

    p = tmp_path / name
    doc.saveas(p)
    return p, {"rot": h_rot, "mir": h_mir, "flip": flip.dxf.handle,
               "paper": h_paper, "deep": h_deep, "proxy": h_proxy}


@pytest.fixture(scope="module")
def diag(tmp_path_factory):
    p, handles = _build(tmp_path_factory.mktemp("diag"))
    return p, handles


# ────────────────── 六个规定场景 ──────────────────


def test_rotated_block_line_wcs_matches_analytic(diag):
    p, h = diag
    r = diagnose(str(p), handle=h["rot"])
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    exp = [(100 + 10 * c, 200 + 10 * s), (100 + 50 * c, 200 + 50 * s)]
    got = r["geometry_wcs"]["points"]
    assert len(got) == 2
    for g, e in zip(got, exp):
        assert (g[0], g[1]) == pytest.approx(e, abs=1e-9)
    assert r["geometry_wcs"]["coordinate_system"] == "WCS"
    assert any("旋转 30" in x for x in r["hints"])


def test_mirror_block_chain_and_wcs(diag):
    p, h = diag
    r = diagnose(str(p), handle=h["mir"])
    t = r["transform_chain"][0]
    assert t["block_name"] == "MIR" and t["parent"] == "MODEL"
    assert t["xscale"] == -2.0 and t["yscale"] == 2.0
    assert t["mirror_flag"] is True
    assert r["geometry_wcs"]["insert_point"] == pytest.approx((440.0, 520.0, 0.0))
    assert any("负缩放" in x or "镜像" in x for x in r["hints"])


def test_flipped_extrusion_circle(diag):
    p, h = diag
    r = diagnose(str(p), handle=h["flip"])
    gw = r["geometry_wcs"]
    assert gw["ocs_extrusion"] == (0.0, 0.0, -1.0)  # 组码 210 原值
    assert gw["is_ocs_flipped"] is True
    assert gw["insert_point"] == pytest.approx((-80.0, 60.0, 0.0))  # OCS→WCS 镜像
    assert any("镜像" in x and "WCS" in x for x in r["hints"])


def test_paper_space_entity(diag):
    p, h = diag
    r = diagnose(str(p), handle=h["paper"])
    assert r["space"]["kind"] == "paper"
    assert r["space"]["layout_name"] == "Layout1"
    assert any("图纸空间" in x for x in r["hints"])


def test_nested_chain_truncation(diag):
    p, h = diag
    r3 = diagnose(str(p), handle=h["deep"], max_block_depth=3)
    assert r3["chain_truncated"] is True
    assert len(r3["transform_chain"]) == 3  # 局部链可达 3 层
    r5 = diagnose(str(p), handle=h["deep"], max_block_depth=5)
    assert r5["chain_truncated"] is False
    assert [t["block_name"] for t in r5["transform_chain"]] == ["L1", "L2", "L3", "L4"]
    assert r5["transform_chain"][0]["parent"] == "MODEL"


def test_proxy_entity(diag):
    p, h = diag
    r = diagnose(str(p), handle=h["proxy"])
    assert r["entity"]["is_proxy_entity"] is True
    assert any("代理实体" in x for x in r["hints"])


# ────────────────── 硬性约束 ──────────────────────────


def test_diagnose_is_read_only(diag, monkeypatch):
    p, _ = diag
    before = p.read_bytes()
    mtime = p.stat().st_mtime_ns
    sibs = {q.name for q in p.parent.iterdir()}

    def bomb(name):
        def f(*a, **k):
            raise AssertionError(f"只读违规：Drawing.{name} 被调用")
        return f

    for attr in ("save", "saveas", "write"):
        monkeypatch.setattr(Drawing, attr, bomb(attr), raising=False)
    diagnose(str(p), handle=None)
    diagnose(str(p), handle=_build_handles_only(p))
    assert p.read_bytes() == before
    assert p.stat().st_mtime_ns == mtime
    assert {q.name for q in p.parent.iterdir()} == sibs


def _build_handles_only(p):
    from cad_calc.core.models import EntityFilter
    snap = load_drawing(p, filters=EntityFilter(space="both"))
    return snap.entities[0].handle


def test_sections_and_null_policy(diag):
    p, h = diag
    r = diagnose(str(p), handle=None)
    for key in ("document", "space", "entity", "geometry_wcs",
                "transform_chain", "hints"):
        assert key in r
    assert r["entity"] is None and r["transform_chain"] == []
    assert any("未提供 handle" in w for w in r["warnings"])  # 未知即 null+警告


def test_unknown_handle_reported(diag):
    p, _ = diag
    r = diagnose(str(p), handle="DEADBEEF")
    assert r["entity"] is None
    assert any("未在主文档" in w for w in r["warnings"])


def test_unit_unknown_returned_as_is(tmp_path):
    doc = ezdxf.new("R12")
    doc.modelspace().add_line((0, 0), (1, 1))
    p = tmp_path / "r12.dxf"
    doc.saveas(p)
    r = diagnose(str(p))
    assert r["document"]["insunits"] is None  # 原样 null，不猜测
    assert any("不做猜测" in w for w in r["warnings"])


def test_handle_without_path_requires_com_backend():
    with pytest.raises(CadCalcError) as ei:
        diagnose(None, handle="80")
    assert ei.value.code == ErrorCode.BACKEND_UNAVAILABLE


def test_wcs_math_independent_of_chain_length(diag):
    """镜像 + 旋转复合：解析期望独立计算（不调用被测变换函数）。"""
    import ezdxf as _ez
    doc = _ez.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    blk = doc.blocks.new("CMP")
    blk.add_line((10, 0), (20, 0))
    doc.modelspace().add_blockref("CMP", (100, 100), dxfattribs={
        "rotation": 90, "xscale": -1, "yscale": 2})
    p = diag[0].parent / "cmp.dxf"
    doc.saveas(p)
    hh = [e for e in blk if e.dxftype() == "LINE"][0].dxf.handle
    r = diagnose(str(p), handle=hh)
    # 期望：p' = (100,100) + R90·(xs·x, ys·y)；R90(x,y)=(−y,x)
    #   (10,0)→(−10,0)→R90→(0,−10) → (100, 90)；(20,0)→(0,−20) → (100, 80)
    got = r["geometry_wcs"]["points"]
    assert (got[0][0], got[0][1]) == pytest.approx((100.0, 90.0), abs=1e-9)
    assert (got[1][0], got[1][1]) == pytest.approx((100.0, 80.0), abs=1e-9)


# ────────────────── 负向元验证 ──────────────────────


def test_negative_verification_ocs_transform_is_load_bearing(diag, monkeypatch):
    """改坏 ocs_to_wcs（恒等变换）后，镜像诊断结果必然改变——证明测试链依赖该实现。"""
    p, h = diag
    good = diagnose(str(p), handle=h["flip"])["geometry_wcs"]["insert_point"]
    monkeypatch.setattr(ocs, "ocs_to_wcs", lambda pt, ext: tuple(pt))
    from cad_calc.tray import diagnose_service as svc
    monkeypatch.setattr(svc.ocs, "ocs_to_wcs", lambda pt, ext: tuple(pt))
    bad = svc.diagnose(str(p), handle=h["flip"])["geometry_wcs"]["insert_point"]
    assert good == pytest.approx((-80.0, 60.0, 0.0))
    assert bad == pytest.approx((80.0, 60.0, 0.0))  # 去掉 extrusion 变换 → 错误结果
    assert good != bad

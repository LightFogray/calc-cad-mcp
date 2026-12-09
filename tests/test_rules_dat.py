"""DAT-001/002/003 规则测试：双路径（attribute_key 与主键）、脱敏、三档空值。"""

import ezdxf
import pytest

from cad_calc.adapters import load_drawing
from cad_calc.core.errors import CadCalcError
from cad_calc.rules import run_checks
from cad_calc.rules.loader import validate_and_build


def _attrs_scene(tmp_path, name="dat.dxf"):
    """块 阀门（编号/口径 ATTDEF）；4 个 INSERT：正常 / 空串 / 纯空白 / 缺字段。"""
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    doc.layers.add("设备层")
    blk = doc.blocks.new("阀门")
    blk.add_attdef("编号", insert=(0, 0), text="V-000")
    blk.add_attdef("口径", insert=(0, 50), text="DN100")
    spec = [
        ((0, 0), {"编号": "V-001", "口径": "DN100"}, "设备层"),   # 正常
        ((500, 0), {"编号": "", "口径": "DN150"}, "0"),           # 空串 + 0 层
        ((1000, 0), {"编号": "   ", "口径": "DN100"}, "设备层"),  # 纯空白
        ((1500, 0), {"编号": "V-002"}, "设备层"),                 # 缺口径
        ((2000, 0), {"编号": "V-001", "口径": "DN100"}, "设备层"), # 重复主键
    ]
    for at, attribs, layer in spec:
        ins = msp.add_blockref("阀门", at)
        ins.dxf.layer = layer
        for tag, val in attribs.items():
            ins.add_attrib(tag, val)
    p = tmp_path / name
    doc.saveas(p)
    return p


def _run(snap, rules):
    rs, ps, ch = validate_and_build({"rule_set_version": "t", "rules": rules}, "i")
    return run_checks(snap, rs, ps, ch, "i")


def _dat002(required, **kw):
    params = {"required_fields": required}
    params.update(kw)
    return [{"rule_id": "DAT-002", "name": "必填", "target": {"entity_types": ["INSERT"]},
             "checks": ["attrib_required"], "params": params, "severity": "error"}]


def _dat003(key="编号"):
    return [{"rule_id": "DAT-003", "name": "唯一", "target": {"entity_types": ["INSERT"]},
             "checks": ["attrib_key_unique"], "params": {"key_field": key},
             "severity": "error"}]


# ── DAT-002：三档空值 + 双路径 ──────────────────────


def test_dat002_three_empty_kinds(tmp_path):
    rep = _run(load_drawing(_attrs_scene(tmp_path)), _dat002(["编号", "口径"]))
    hits = [i for i in rep.issues if i.rule_id == "DAT-002"]
    kinds = {i.actual.split("（")[-1].rstrip("）") for i in hits}
    assert kinds == {"仅空白", "空字符串", "属性缺失"}
    for i in hits:
        assert i.handle and i.entity_type == "INSERT"
        assert "阀门" in i.message  # 输出块名


def test_dat002_runs_regardless_of_attribute_key(tmp_path):
    """指定 attribute_key（DAT-003 同时启用）时 DAT-002 照常执行。"""
    rules = _dat002(["编号"]) + _dat003()
    rep = _run(load_drawing(_attrs_scene(tmp_path)), rules)
    assert any(i.rule_id == "DAT-002" for i in rep.issues)


def test_dat002_clean_miss(tmp_path):
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    blk = doc.blocks.new("V")
    blk.add_attdef("编号", insert=(0, 0), text="-")
    ins = doc.modelspace().add_blockref("V", (0, 0))
    ins.add_attrib("编号", "OK-1")
    p = tmp_path / "clean.dxf"
    doc.saveas(p)
    rep = _run(load_drawing(p), _dat002(["编号"]))
    assert [i for i in rep.issues if i.rule_id == "DAT-002"] == []


def test_dat002_mask_value_shows_first_last(tmp_path):
    rep = _run(load_drawing(_attrs_scene(tmp_path)),
               _dat002(["编号"], mask_value=True))
    hits = [i for i in rep.issues if i.rule_id == "DAT-002"]
    masked = [i for i in hits if "***" in i.actual]
    assert masked  # 非空值若被 mask；空值显示 (空)
    assert all("V-001" not in i.actual for i in hits)  # 原值不外泄
    assert all(i.masked_by_rule is False for i in hits)  # 调用方主动


def test_dat002_sensitive_forces_masking(tmp_path):
    """sensitive=true 强制脱敏，优先于 mask_value=false；标 masked_by_rule。"""
    rep = _run(load_drawing(_attrs_scene(tmp_path)),
               _dat002(["编号"], sensitive=True, mask_value=False))
    hits = [i for i in rep.issues if i.rule_id == "DAT-002"]
    assert hits
    for i in hits:
        assert i.masked_by_rule is True
        assert "V-001" not in i.actual and "V-002" not in i.actual
    # 判定不受脱敏影响：三档分类仍在
    kinds = sorted(i.actual.split("（")[-1].rstrip("）") for i in hits)
    assert "空字符串" in kinds


def test_dat002_required_fields_validation():
    with pytest.raises(CadCalcError):
        validate_and_build({"rule_set_version": "t",
                            "rules": _dat002([])}, "i")
    with pytest.raises(CadCalcError):
        validate_and_build({"rule_set_version": "t",
                            "rules": _dat002(["a", "a"])}, "i")


# ── DAT-003：主键重复 ───────────────────────────────


def test_dat003_lists_all_handles_per_value(tmp_path):
    rep = _run(load_drawing(_attrs_scene(tmp_path)), _dat003())
    hits = [i for i in rep.issues if i.rule_id == "DAT-003"]
    assert len(hits) == 1
    i = hits[0]
    assert "V-001" in i.actual and "× 2" in i.actual
    assert i.message.count(",") == 1  # 两个 handle 都列出
    assert i.handle is None and i.position is None  # 值级发现：明确 null


def test_dat003_empty_keys_not_counted_as_duplicates(tmp_path):
    """空串/纯空白主键不进重复统计（归 DAT-002）。"""
    rep = _run(load_drawing(_attrs_scene(tmp_path)), _dat003())
    vals = [i.actual for i in rep.issues if i.rule_id == "DAT-003"]
    assert all("(空)" not in v and "空白" not in v for v in vals)


def test_dat003_clean_miss(tmp_path):
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    blk = doc.blocks.new("V")
    blk.add_attdef("编号", insert=(0, 0), text="-")
    for x, code in ((0, "A-1"), (100, "A-2")):
        ins = doc.modelspace().add_blockref("V", (x, 0))
        ins.add_attrib("编号", code)
    p = tmp_path / "uniq.dxf"
    doc.saveas(p)
    rep = _run(load_drawing(p), _dat003())
    assert [i for i in rep.issues if i.rule_id == "DAT-003"] == []


def test_dat003_empty_key_field_rejected():
    with pytest.raises(CadCalcError):
        validate_and_build({"rule_set_version": "t",
                            "rules": _dat003(key="  ")}, "i")


# ── DAT-001：0 层 + target 显式 ─────────────────────


def test_dat001_flags_layer0_model_entities(tmp_path):
    rules = [{"rule_id": "DAT-001", "name": "0层",
              "target": {"entity_types": ["INSERT"]},
              "checks": ["not_on_layer0"], "params": {},
              "severity": "warning"}]
    rep = _run(load_drawing(_attrs_scene(tmp_path)), rules)
    hits = [i for i in rep.issues if i.rule_id == "DAT-001"]
    assert len(hits) == 1 and hits[0].layer == "0"
    assert hits[0].severity.value == "warning"
    assert hits[0].position is not None  # INSERT 插入点定位


def test_dat001_block_internal_not_flagged(tmp_path):
    """块定义内部对象在 0 层不报（只查模型空间引用）。"""
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    blk = doc.blocks.new("B0")
    blk.add_line((0, 0), (10, 10))  # 块内对象在 0 层（默认）
    ins = doc.modelspace().add_blockref("B0", (100, 100))
    ins.dxf.layer = "业务层"
    p = tmp_path / "blk0.dxf"
    doc.saveas(p)
    rules = [{"rule_id": "DAT-001", "name": "0层",
              "target": {"entity_types": ["LINE", "INSERT"]},
              "checks": ["not_on_layer0"], "params": {}, "severity": "warning"}]
    rep = _run(load_drawing(p), rules)
    hits = [i for i in rep.issues if i.rule_id == "DAT-001"]
    assert hits == []  # 模型空间 LINE 无、引用在业务层、块内不扫


def test_dat001_requires_explicit_target():
    with pytest.raises(CadCalcError) as ei:
        validate_and_build({"rule_set_version": "t", "rules": [{
            "rule_id": "DAT-001", "name": "0层", "target": {},
            "checks": ["not_on_layer0"], "params": {}, "severity": "warning"}]}, "i")
    assert "显式" in ei.value.message

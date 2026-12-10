"""NUM-001 测试：单位缺失/截断拒绝/未闭合前置/缺项/重复/解析失败/hole 模式回显等。"""

import csv

import ezdxf
import pytest
from openpyxl import Workbook

from cad_calc.adapters import load_drawing
from cad_calc.core.errors import CadCalcError
from cad_calc.rules import run_checks
from cad_calc.rules.loader import validate_and_build


def _drawing(tmp_path, name="n1.dxf", insunits=4, extra_open=False):
    r12 = insunits is None
    doc = ezdxf.new("R12" if r12 else "R2018", setup=True)
    if insunits is not None:
        doc.header["$INSUNITS"] = insunits
    msp = doc.modelspace()
    if r12:
        pl1 = msp.add_polyline2d([(0, 0), (1000, 0), (1000, 500), (0, 500)])
        pl1.close(True)
        h1 = pl1.dxf.handle
        pl2 = msp.add_polyline2d([(5000, 0), (6000, 0), (6000, 500), (5500, 500)])
        pl2.close(True)
        h2 = pl2.dxf.handle
    else:
        h1 = msp.add_lwpolyline([(0, 0), (1000, 0), (1000, 500), (0, 500)],
                                close=True).dxf.handle  # 0.5 m²
        h2 = msp.add_lwpolyline([(5000, 0), (6000, 0), (6000, 500), (5500, 500)],
                                close=True).dxf.handle  # ~0.375 m²
    if extra_open:
        msp.add_lwpolyline([(9000, 0), (9500, 0), (9500, 300)])  # 未闭合
    p = tmp_path / name
    doc.saveas(p)
    return p, h1, h2


def _manifest(tmp_path, rows, name="m.csv", encoding="utf-8-sig", delimiter=","):
    p = tmp_path / name
    with open(p, "w", encoding=encoding, newline="") as f:
        w = csv.writer(f, delimiter=delimiter)
        w.writerow(["handle", "area"])
        w.writerows(rows)
    return p


def _rules(manifest_path, **kw):
    params = {"manifest_path": str(manifest_path), "id_type": "handle",
              "col_id": "handle", "col_area": "area", "manifest_unit": "mm",
              "rel_tol": 0.02, "abs_tol": 0.001, "holes_mode": "none"}
    params.update(kw)
    return [{"rule_id": "NUM-001", "name": "清单比对",
             "target": {"entity_types": ["LWPOLYLINE", "POLYLINE", "CIRCLE"]},
             "checks": ["manifest_area_compare"], "params": params,
             "severity": "error"}]


def _run(snap, rules):
    rs, ps, ch = validate_and_build({"rule_set_version": "t", "rules": rules}, "i")
    return run_checks(snap, rs, ps, ch, "i")


def _num(rep):
    return [i for i in rep.issues if i.rule_id == "NUM-001"]


def test_pass_and_exceeded_and_missing(tmp_path):
    p, h1, h2 = _drawing(tmp_path)
    mp = _manifest(tmp_path, [
        (h1, 500000.0),   # 0.5 m² ✓
        (h2, 1000000.0),  # 清单 1.0 m² vs 计算 0.375 → 差 0.625 > abs 0.001 → 超差
        ("ZZZZ", 123.0),  # 多余项
    ])
    rep = _run(load_drawing(p), _rules(mp))
    msgs = [i.message for i in _num(rep)]
    assert any(i.severity.value == "error" and "面积超差" in i.message for i in _num(rep))
    exceeded = next(i for i in _num(rep) if "面积超差" in i.message)
    assert "0.375" in exceeded.message and "1" in exceeded.message
    assert any("清单多余项" in m and "ZZZZ" in m for m in msgs)
    # extra_params：差值/相对误差/holes_mode/清单哈希
    extra = exceeded.effective_params["checker_extra"]
    assert extra["holes_mode"] == "none"
    assert extra["diff_m2"] == pytest.approx(0.375 - 1.0)
    assert extra["manifest_area_m2"] == pytest.approx(1.0)
    assert len(extra["manifest_file_hash"]) == 64
    assert any("匹配 2" in m for m in msgs)


def test_unit_missing_refuses(tmp_path):
    p, h1, _ = _drawing(tmp_path, name="r12n.dxf", insunits=None)
    mp = _manifest(tmp_path, [(h1, 500000.0)])
    rep = _run(load_drawing(p), _rules(mp))
    assert any("拒绝执行" in i.message and "单位未知" in i.message for i in _num(rep))
    assert not any("面积超差" in i.message for i in _num(rep))


def test_truncated_refuses_total_compare(tmp_path, monkeypatch):
    p, h1, h2 = _drawing(tmp_path)
    mp = _manifest(tmp_path, [(h1, 500000.0), (h2, 375000.0)])
    monkeypatch.setenv("CAD_CALC_MAX_ENTITIES", "5")
    snap = load_drawing(p)
    assert snap.truncated is True
    rep = _run(snap, _rules(mp))
    assert any("truncated=true" in i.message and "拒绝" in i.message for i in _num(rep))
    assert not any("面积超差" in i.message or "通过" in i.message for i in _num(rep))


def test_not_closed_is_pre_issue_not_numeric(tmp_path):
    p, h1, h2 = _drawing(tmp_path, extra_open=True)
    snap = load_drawing(p)
    open_h = next(e.handle for e in snap.entities
                  if e.entity_type == "LWPOLYLINE" and e.closed is False)
    mp = _manifest(tmp_path, [(h1, 500000.0), (open_h, 999.0)])
    rep = _run(snap, _rules(mp))
    pre = [i for i in _num(rep) if i.message.startswith("前置问题")]
    assert len(pre) == 1 and "not_closed" in pre[0].actual
    assert not any(i.handle == open_h and "面积超差" in i.message for i in _num(rep))


def test_manifest_duplicate_id_refuses(tmp_path):
    p, h1, h2 = _drawing(tmp_path)
    mp = _manifest(tmp_path, [(h1, 500000.0), (h1, 500000.0)])
    rep = _run(load_drawing(p), _rules(mp))
    assert any("清单主键重复" in i.message and "拒绝" in i.message for i in _num(rep))


def test_parse_failure_rows_listed(tmp_path):
    p, h1, h2 = _drawing(tmp_path)
    mp = _manifest(tmp_path, [(h1, 500000.0), (h2, "N/A")])
    rep = _run(load_drawing(p), _rules(mp))
    hits = [i for i in _num(rep) if "解析失败" in i.message]
    assert len(hits) == 1
    assert "N/A" in hits[0].message and "第 3 行" in hits[0].message  # 行号+原文


def test_holes_mode_echoed_in_conclusion(tmp_path):
    p, h1, _ = _drawing(tmp_path)
    mp = _manifest(tmp_path, [(h1, 500000.0)])
    rep = _run(load_drawing(p), _rules(mp, holes_mode="auto"))
    assert any("holes_mode=auto" in i.message for i in _num(rep))


def test_csv_gbk_fallback(tmp_path):
    p, h1, _ = _drawing(tmp_path)
    # 中文表头：utf-8-sig 解码 GBK 字节必然失败 → 触发 gbk 回退
    mp = tmp_path / "gbk.csv"
    with open(mp, "w", encoding="gbk", newline="") as f:
        w = csv.writer(f)
        w.writerow(["handle", "面积"])
        w.writerow([h1, 500000.0])
    rep = _run(load_drawing(p), _rules(mp, col_area="面积"))
    assert any("改用 gbk" in i.message for i in _num(rep))
    assert any("匹配 1，通过 1" in i.message for i in _num(rep))


def test_xlsx_first_sheet_echoed(tmp_path):
    p, h1, h2 = _drawing(tmp_path)
    xlsx = tmp_path / "m.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "面积表"
    ws.append(["handle", "area"])
    ws.append([h1, 500000.0])
    wb.save(xlsx)
    rep = _run(load_drawing(p), _rules(xlsx))
    assert any("sheet=面积表" in i.message for i in _num(rep))
    assert any("匹配 1，通过 1" in i.message for i in _num(rep))


def test_xlsx_merged_header_rejected(tmp_path):
    p, h1, _ = _drawing(tmp_path)
    xlsx = tmp_path / "bad.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["handle", "area"])
    ws.merge_cells("A1:B1")  # 合并表头
    wb.save(xlsx)
    rep = _run(load_drawing(p), _rules(xlsx))
    assert any("合并单元格" in i.message and "清单读取失败" in i.message
               for i in _num(rep))


def test_max_rows_refusal(tmp_path):
    p, h1, _ = _drawing(tmp_path)
    rows = [(f"ID{i}", 1.0) for i in range(10)]
    mp = _manifest(tmp_path, rows)
    rep = _run(load_drawing(p), _rules(mp, max_rows=5))
    assert any("max_rows=5" in i.message and "拒绝" in i.message for i in _num(rep))


def test_missing_manifest_param_disables_rule(tmp_path):
    p, h1, _ = _drawing(tmp_path)
    rules = _rules("", )  # manifest_path 空 → runtime required 缺失
    rep = _run(load_drawing(p), rules)
    assert rep.disabled_rules and rep.disabled_rules[0].reason == "missing_param"
    assert _num(rep) == []


def test_manifest_missing_unit_rejected_at_load():
    with pytest.raises(CadCalcError):
        validate_and_build({"rule_set_version": "t",
                            "rules": _rules("x.csv", manifest_unit="dm")}, "i")

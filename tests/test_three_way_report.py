"""三方对照报告逻辑测试（用入库的黄金夹具 + 真实 CAD 基准）。"""

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from three_way_report import _load_baseline, build_rows  # noqa: E402

GOLDEN = Path(__file__).parent / "fixtures" / "golden"
EXPECTED = Path(__file__).parent / "fixtures" / "expected"
BASELINE = Path(__file__).parent / "fixtures" / "golden_baseline.csv"


def test_three_way_all_comparable_rows_pass():
    rows, meta = build_rows(GOLDEN, EXPECTED, _load_baseline(BASELINE))
    assert meta["fixtures"] >= 11
    fails = [r for r in rows if r.verdict == "FAIL"]
    assert not fails, [(r.fixture, r.shape, r.note) for r in fails]
    # 真实 CAD 基准在库：可比行都带 CAD 值且 cad_status=ok
    comparable = [r for r in rows if r.verdict == "PASS"]
    assert len(comparable) >= 7
    assert all(r.cad is not None and r.cad_status == "ok" for r in comparable)
    # 版本绑定：每行携带 drawing_hash
    assert all(r.drawing_hash and len(r.drawing_hash) == 64 for r in rows)
    # exact 桶工具 vs 解析 达机器精度级
    for r in comparable:
        if r.bucket == "exact":
            assert r.rel_tool_ana <= 1e-9


def test_semantic_refusal_excluded_from_numeric_gate():
    """semantic_refusal 不参与数值精度门禁：留痕但不计 PASS/FAIL。"""
    rows, _ = build_rows(GOLDEN, EXPECTED, _load_baseline(BASELINE))
    refusals = [r for r in rows if r.verdict == "semantic_refusal"]
    assert len(refusals) == 3  # not_closed / self_intersecting / duplicate_points
    # CAD 对缺陷图形仍给值（开口按闭合、蝴蝶结按两瓣和）——语义差异必须留痕
    assert all(r.cad is not None for r in refusals)
    assert all("期望状态" in r.note for r in refusals)
    # 门禁集合只含 PASS/FAIL
    assert {r.verdict for r in rows} <= {"PASS", "FAIL", "semantic_refusal"}


def test_arc_row_carries_discretization_params():
    """arc 桶行必须携带离散参数三元组：sagitta 容差 / 段数 / 理论上界。"""
    rows, _ = build_rows(GOLDEN, EXPECTED, _load_baseline(BASELINE))
    arc = [r for r in rows if r.bucket == "arc"]
    assert len(arc) == 1 and arc[0].fixture == "g_arcpoly"
    r = arc[0]
    assert r.sagitta == 0.01 and r.segments and r.segments > 8
    assert r.bound_m2 and r.bound_m2 > 0
    assert 0 < r.rel_tool_ana <= 1e-4  # 离散近似，禁入 exact 桶
    for r2 in rows:  # exact 行不带离散参数
        if r2.bucket == "exact":
            assert r2.sagitta is None and r2.segments is None


def test_no_baseline_file_marks_no_cad_sample():
    rows, _ = build_rows(GOLDEN, EXPECTED, baseline={}, baseline_present=False)
    comparable = [r for r in rows if r.verdict == "PASS"]
    assert comparable
    assert all(r.cad is None and r.cad_status == "NO_CAD_SAMPLE" for r in comparable)


def test_stale_baseline_separated_from_no_sample():
    """BASELINE_STALE 与 NO_CAD_SAMPLE 分离：基准在库但夹具哈希不匹配。"""
    bogus = {("0" * 64, "FF", "area"): 1.0}  # 哈希与任何夹具都不匹配
    rows, _ = build_rows(GOLDEN, EXPECTED, baseline=bogus, baseline_present=True)
    comparable = [r for r in rows if r.verdict == "PASS"]
    assert comparable
    assert all(r.cad_status == "BASELINE_STALE" for r in comparable)
    assert all(r.cad is None for r in comparable)


def test_golden_fixtures_are_real_cad_serialized():
    """当前入库批次全部经真实 AutoCAD 序列化（重生成降级时此测试会提醒更新状态）。"""
    import json
    for jf in EXPECTED.glob("g_*.json"):
        gen = json.loads(jf.read_text(encoding="utf-8"))["generator"]
        assert gen["cad_serialized"] is True, f"{jf.name} 不是真实 CAD 序列化产物"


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
    # 真实 CAD 基准在库：可比行都带 CAD 值
    comparable = [r for r in rows if r.verdict == "PASS"]
    assert len(comparable) >= 7
    assert all(r.cad is not None for r in comparable)
    # exact 桶工具 vs 解析 达机器精度级
    for r in comparable:
        if r.bucket == "exact":
            assert r.rel_tool_ana <= 1e-9


def test_three_way_refuses_are_documented_not_passed():
    rows, _ = build_rows(GOLDEN, EXPECTED, _load_baseline(BASELINE))
    refuses = [r for r in rows if r.verdict == "tool_refuses_by_design"]
    assert len(refuses) == 3  # not_closed / self_intersecting / duplicate_points
    # CAD 对缺陷图形仍给值（开口按闭合、蝴蝶结按两瓣和）——语义差异必须留痕
    assert all(r.cad is not None for r in refuses)
    assert all("期望状态" in r.note for r in refuses)


def test_three_way_without_baseline_marks_no_cad_sample():
    rows, _ = build_rows(GOLDEN, EXPECTED, baseline={})
    comparable = [r for r in rows if r.verdict == "PASS"]
    assert comparable and all(r.cad is None for r in comparable)  # 不冒充有 CAD 值


def test_arc_bucket_row_discretized_not_exact():
    rows, _ = build_rows(GOLDEN, EXPECTED, _load_baseline(BASELINE))
    arc_rows = [r for r in rows if r.bucket == "arc"]
    assert len(arc_rows) == 1 and arc_rows[0].fixture == "g_arcpoly"
    assert 0 < arc_rows[0].rel_tool_ana <= 1e-4  # 离散近似，禁入 exact 桶


def test_golden_fixtures_are_real_cad_serialized():
    """当前入库批次全部经真实 AutoCAD 序列化（重生成降级时此测试会提醒更新状态）。"""
    import json
    for jf in EXPECTED.glob("g_*.json"):
        gen = json.loads(jf.read_text(encoding="utf-8"))["generator"]
        assert gen["cad_serialized"] is True, f"{jf.name} 不是真实 CAD 序列化产物"

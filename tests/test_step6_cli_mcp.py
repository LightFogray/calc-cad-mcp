"""Step 6 测试：compute CLI（json/xlsx/md）与 MCP 工具（compute_geometry/count_blocks）。"""

import asyncio
import json

from openpyxl import load_workbook
from typer.testing import CliRunner

from cad_calc.cli import app
from cad_calc.mcp_server import build_server
from cad_calc.tools._envelope import run_tool
from cad_calc.tools.compute import _compute_geometry, _count_blocks
from conftest import populate_basic

runner = CliRunner()


def _combined(result):
    return result.output + getattr(result, "stderr", "")


# ── CLI ─────────────────────────────────────────────


def test_cli_compute_area_json(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        msp.add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)],
                           close=True, dxfattribs={"layer": "A"})
    p = dxf_factory(setup=setup)
    r = runner.invoke(app, ["compute", str(p), "--mode", "area"])
    assert r.exit_code == 0, _combined(r)
    data = json.loads(r.output)
    assert data["mode"] == "polygons"
    assert data["items"][0]["area_m2"] == 0.005
    assert data["report_id"].startswith("rpt-")
    assert data["scope"]["partial"] is False
    assert data["effective_params"]["tolerance"] == 0.01


def test_cli_compute_length_min_len(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        msp.add_line((0, 0), (100, 0))
        msp.add_line((0, 0), (0.3, 0))
    p = dxf_factory(setup=setup)
    r = runner.invoke(app, ["compute", str(p), "--mode", "length", "--min-len", "0.5"])
    assert r.exit_code == 0, _combined(r)
    data = json.loads(r.output)
    assert data["summary"]["min_len_filtered_total"] == 1
    assert data["summary"]["threshold_unit"] == "drawing_units(mm)"


def test_cli_compute_blocks(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    r = runner.invoke(app, ["compute", str(p), "--mode", "blocks",
                            "--attribute-key", "编号"])
    assert r.exit_code == 0, _combined(r)
    data = json.loads(r.output)
    valve = next(i for i in data["items"] if i["block_name"] == "阀门")
    assert valve["reference_count"] == 2
    assert len(valve["empty_attribute_handles"]) == 1


def test_cli_compute_xlsx_has_params_scope_items(dxf_factory, tmp_path):
    def setup(doc):
        msp = doc.modelspace()
        msp.add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)],
                           close=True, dxfattribs={"layer": "A"})
    p = dxf_factory(setup=setup)
    out = tmp_path / "r.xlsx"
    r = runner.invoke(app, ["compute", str(p), "--mode", "area",
                            "--format", "xlsx", "--out", str(out)])
    assert r.exit_code == 0, _combined(r)
    wb = load_workbook(out)
    assert set(wb.sheetnames) >= {"Params", "Items"}
    params = {row[0]: row[1] for row in wb["Params"].iter_rows(values_only=True)}
    assert params["effective_params.tolerance"] == 0.01  # 决策点 6：参数入 Excel
    assert params["scope.partial"] is False
    items_rows = list(wb["Items"].iter_rows(values_only=True))
    header = list(items_rows[0])
    assert "area_m2" in header and "status" in header


def test_cli_compute_md_partial_note(dxf_factory, tmp_path):
    def setup(doc):
        msp = doc.modelspace()
        msp.add_line((0, 0), (100, 0))
        doc.blocks.new("XR_A", dxfattribs={"flags": 4, "xref_path": "a.dwg"})
    p = dxf_factory(setup=setup)
    out = tmp_path / "r.md"
    r = runner.invoke(app, ["compute", str(p), "--mode", "length",
                            "--format", "md", "--out", str(out)])
    assert r.exit_code == 0, _combined(r)
    text = out.read_text(encoding="utf-8")
    assert "partial" in text  # 不完整作用域必须在 Markdown 里显著标注
    assert "禁止当作全称总量" in text


def test_cli_compute_requires_out_for_xlsx(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    r = runner.invoke(app, ["compute", str(p), "--format", "xlsx"])
    assert r.exit_code == 2


def test_cli_compute_unit_unknown_rejected(dxf_factory):
    def setup(doc):
        pl = doc.modelspace().add_polyline2d([(0, 0), (10, 0), (10, 10), (0, 10)])
        pl.close(True)
    p = dxf_factory(name="r12c.dxf", dxfversion="R12", insunits=None, setup=setup)
    r = runner.invoke(app, ["compute", str(p), "--mode", "area"])
    assert r.exit_code == 2
    assert "UNIT_UNKNOWN" in _combined(r)


# ── MCP ─────────────────────────────────────────────


def test_mcp_compute_tools_registered():
    mcp = build_server()
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    # A0 起 tools 面新增只读诊断工具；本断言锁定"既有工具必须注册"，
    # 新工具须显式加入期望集（防止悄悄加绘图/修改类工具）
    expected = {"inspect_drawing", "extract_entities",
                "compute_geometry", "count_blocks", "diagnose_context",
                "run_rules", "export_report"}
    assert expected <= names and names <= expected


def test_mcp_compute_geometry_envelope(dxf_factory):
    def setup(doc):
        msp = doc.modelspace()
        msp.add_lwpolyline([(0, 0), (1000, 0, 1.0)], format="xyb", close=True)
    p = dxf_factory(setup=setup)
    resp = run_tool(_compute_geometry, str(p), mode="area", tolerance=0.01)
    assert resp["ok"] is True
    assert "truncated" in resp and resp["truncated"] is False
    item = resp["data"]["items"][0]
    assert item["approx"] is True and item["approx_tolerance"] == 0.01
    assert resp["data"]["report_id"].startswith("rpt-")
    assert resp["data"]["scope"]["xrefs_included"] is False


def test_mcp_compute_geometry_invalid_mode(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    resp = run_tool(_compute_geometry, str(p), mode="volume")
    assert resp["ok"] is False
    assert resp["error"]["code"] == "INVALID_ARGUMENT"


def test_mcp_count_blocks_envelope(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    resp = run_tool(_count_blocks, str(p), attribute_key="编号")
    assert resp["ok"] is True
    valve = next(i for i in resp["data"]["items"] if i["block_name"] == "阀门")
    assert valve["reference_count"] == 2
    assert len(valve["empty_attribute_handles"]) == 1

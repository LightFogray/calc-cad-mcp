"""MCP 工具层测试：注册名、信封结构、截断标志、DWG 结构化错误。"""

import asyncio

from cad_calc.mcp_server import build_server
from cad_calc.tools._envelope import run_tool
from cad_calc.tools.inspect import _extract_entities, _inspect_drawing
from conftest import populate_basic


def test_tools_registered_with_fixed_names():
    mcp = build_server()
    tools = asyncio.run(mcp.list_tools())
    names = {t.name for t in tools}
    assert {"inspect_drawing", "extract_entities"} <= names


def test_inspect_impl_returns_summary_and_hash(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    data, drawing_hash, warnings, truncated = _inspect_drawing(str(p))
    assert data["drawing_hash"] == drawing_hash
    assert len(drawing_hash) == 64
    assert data["unit"] == "mm"
    assert truncated is False
    assert data["truncated"] is False
    assert data["scope"]["xrefs_included"] is False


def test_extract_impl_truncation_flag(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    data, h, warnings, truncated = _extract_entities(str(p), limit=2)
    assert data["entity_count"] == 13
    assert data["returned"] == 2
    assert data["truncated"] is True
    assert data["limit_truncated"] is True
    assert data["read_truncated"] is False
    assert truncated is True
    assert any("limit" in w for w in warnings)


def test_extract_impl_invalid_space_rejected(dxf_factory):
    import pytest

    from cad_calc.core.errors import CadCalcError

    p = dxf_factory(setup=populate_basic)
    with pytest.raises(CadCalcError) as ei:
        _extract_entities(str(p), space="mars")
    assert ei.value.code == "INVALID_ARGUMENT"


def test_envelope_converts_error_to_structured(tmp_path):
    bad = tmp_path / "x.dwg"
    bad.write_bytes(b"AC1024")
    resp = run_tool(_inspect_drawing, str(bad))
    assert resp["ok"] is False
    assert resp["error"]["code"] == "UNSUPPORTED_FORMAT"
    assert "ODA" in resp["error"]["remediation"]
    assert resp["drawing_hash"] is None


def test_envelope_success_shape(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    resp = run_tool(_inspect_drawing, str(p))
    assert resp["ok"] is True
    assert resp["data"]["drawing_hash"] == resp["drawing_hash"]
    assert isinstance(resp["warnings"], list)
    # P0-1：truncated 必须在信封顶层
    assert "truncated" in resp and resp["truncated"] is False


def test_envelope_truncated_top_level_on_budget(dxf_factory, monkeypatch):
    monkeypatch.setenv("CAD_CALC_MAX_ENTITIES", "3")
    p = dxf_factory(setup=populate_basic)
    resp = run_tool(_inspect_drawing, str(p))
    assert resp["ok"] is True
    assert resp["truncated"] is True          # 顶层可见
    assert resp["data"]["truncated"] is True  # 汇总内同样可见

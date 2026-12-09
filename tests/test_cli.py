"""CLI 测试：inspect / extract 的 JSON、CSV、错误退出码。"""

import csv
import json

from typer.testing import CliRunner

from cad_calc.cli import app
from conftest import populate_basic

runner = CliRunner()


def _combined(result):
    return result.output + getattr(result, "stderr", "")


def test_inspect_json(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    r = runner.invoke(app, ["inspect", str(p), "--json"])
    assert r.exit_code == 0, _combined(r)
    data = json.loads(r.output)
    assert len(data["drawing_hash"]) == 64
    assert data["unit"] == "mm" and data["unit_source"] == "header_insunits"
    assert data["entity_count_by_type"]["LWPOLYLINE"] == 2
    assert any(layer["name"] == "墙线" for layer in data["layers"])


def test_inspect_text(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    r = runner.invoke(app, ["inspect", str(p)])
    assert r.exit_code == 0, _combined(r)
    assert "drawing_hash" in r.output
    assert "mm" in r.output
    assert "阀门" in r.output


def test_extract_json_layer_filter(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    r = runner.invoke(app, ["extract", str(p), "--layer", "墙线"])
    assert r.exit_code == 0, _combined(r)
    data = json.loads(r.output)
    assert data["entity_count"] == 3
    assert all(e["layer"] == "墙线" for e in data["entities"])
    assert data["drawing_hash"]


def test_extract_csv_to_file(dxf_factory, tmp_path):
    p = dxf_factory(setup=populate_basic)
    out = tmp_path / "ents.csv"
    r = runner.invoke(app, ["extract", str(p), "--format", "csv", "--out", str(out)])
    assert r.exit_code == 0, _combined(r)
    with open(out, encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    assert rows[0][0] == "handle"
    assert len(rows) == 1 + 13  # 头 + 13 个模型空间实体
    layers = {row[2] for row in rows[1:]}
    assert "墙线" in layers


def test_extract_json_out_file(dxf_factory, tmp_path):
    p = dxf_factory(setup=populate_basic)
    out = tmp_path / "ents.json"
    r = runner.invoke(app, ["extract", str(p), "--out", str(out)])
    assert r.exit_code == 0, _combined(r)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["returned"] == data["entity_count"] == 13


def test_dwg_error_exit_code_and_json(tmp_path):
    bad = tmp_path / "x.dwg"
    bad.write_bytes(b"AC1024")
    r = runner.invoke(app, ["inspect", str(bad)])
    assert r.exit_code == 2
    text = _combined(r)
    assert "UNSUPPORTED_FORMAT" in text


def test_missing_file_exit_code():
    r = runner.invoke(app, ["inspect", "Z:/nope/none.dxf"])
    assert r.exit_code == 2
    assert "FILE_NOT_FOUND" in _combined(r)


def test_help_works():
    r = runner.invoke(app, ["--help"])
    assert r.exit_code == 0

"""Step 6 测试：三格式报告（effective_params/disabled_rules 必含）、持久化/manifest、
CLI（validate/check/report）、MCP（run_rules/export_report 顶层字段）。"""

import json

from openpyxl import load_workbook
from typer.testing import CliRunner

from cad_calc.adapters import load_drawing
from cad_calc.cli import app
from cad_calc.mcp_server import build_server
from cad_calc.rules import run_checks
from cad_calc.rules.loader import validate_and_build
from cad_calc.tools._envelope import run_tool
from cad_calc.tools.rules import _export_report_impl, _run_rules_impl
from conftest import populate_basic

runner = CliRunner()


def _combined(tmp_path):
    import ezdxf
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    populate_basic(doc)
    p = tmp_path / "chk.dxf"
    doc.saveas(p)
    data = {
        "rule_set_version": "test-8",
        "rules": [
            {"rule_id": "GEO-001", "name": "闭合", "target": {"layers": ["墙线"]},
             "checks": ["polyline_closed"], "params": {}, "severity": "error"},
            {"rule_id": "GEO-002", "name": "有效", "target": {"layers": ["墙线"]},
             "checks": ["polygon_validity"], "params": {}, "severity": "error"},
            {"rule_id": "GEO-003", "name": "重叠", "target": {"entity_types": ["LINE"]},
             "checks": ["overlapping_segments"], "params": {}, "severity": "error"},
            {"rule_id": "GEO-004", "name": "碎线", "target": {"layers": ["墙线"]},
             "checks": ["short_fragments"], "params": {}, "severity": "warning",
             "enabled": False},
            {"rule_id": "DAT-001", "name": "0层", "target": {"entity_types": ["INSERT"]},
             "checks": ["not_on_layer0"], "params": {}, "severity": "warning"},
            {"rule_id": "DAT-002", "name": "必填",
             "target": {"entity_types": ["INSERT"]},
             "checks": ["attrib_required"],
             "params": {"required_fields": ["编号"]}, "severity": "error"},
            {"rule_id": "DAT-003", "name": "唯一", "target": {"entity_types": ["INSERT"]},
             "checks": ["attrib_key_unique"], "params": {"key_field": "编号"},
             "severity": "error"},
        ],
    }
    return p, data


def _make_report(tmp_path):
    p, data = _combined(tmp_path)
    rs, ps, ch = validate_and_build(data, "inline")
    return run_checks(load_drawing(p), rs, ps, ch, "inline")


# ── 三格式内容要求 ───────────────────────────────────


def test_all_three_formats_carry_required_blocks(tmp_path):
    from cad_calc.reporting.issues_report import (
        export_json,
        export_md,
        export_xlsx,
    )
    rep = _make_report(tmp_path)
    j = export_json(rep, tmp_path / "r.json")
    x = export_xlsx(rep, tmp_path / "r.xlsx")
    m = export_md(rep, tmp_path / "r.md")
    assert all(f.is_file() for f in (j, x, m))
    jd = json.loads(j.read_text(encoding="utf-8"))
    assert jd["effective_params"] and "disabled_rules" in jd
    assert jd["scope"]["xrefs_included"] is False
    text = m.read_text(encoding="utf-8")
    assert "effective_params" in text and "禁用规则" in text
    assert "xrefs_included" in text
    wb = load_workbook(x)
    assert {"汇总", "明细", "执行参数"} <= set(wb.sheetnames)
    params_kv = {r[0]: r[1] for r in wb["执行参数"].iter_rows(values_only=True)}
    assert any(k.startswith("effective_params.") for k in params_kv)
    assert params_kv.get("disabled_rules") == "见下方"
    assert any(k.startswith("disabled.GEO-004") for k in params_kv)


def test_detail_sheet_locates_by_handle_and_coords(tmp_path):
    from cad_calc.reporting.issues_report import export_xlsx
    rep = _make_report(tmp_path)
    export_xlsx(rep, tmp_path / "r.xlsx")
    rows = list(load_workbook(tmp_path / "r.xlsx")["明细"].iter_rows(values_only=True))
    header = list(rows[0])
    assert "handle" in header and "position_x" in header and "position_y" in header
    with_handle = [r for r in rows[1:] if r[header.index("handle")]]
    assert with_handle  # 可回 CAD 定位


def test_truncated_report_says_partial(tmp_path, monkeypatch):
    from cad_calc.reporting.issues_report import export_md
    p, data = _combined(tmp_path)
    monkeypatch.setenv("CAD_CALC_MAX_ENTITIES", "7")
    rs, ps, ch = validate_and_build(data, "inline")
    rep = run_checks(load_drawing(p), rs, ps, ch, "inline")
    assert rep.truncated is True
    text = export_md(rep, tmp_path / "t.md").read_text(encoding="utf-8")
    assert "部分结果（非全量）" in text


def test_persist_manifest_and_no_overwrite(tmp_path):
    from cad_calc.reporting.issues_report import persist_check_report
    rep = _make_report(tmp_path)
    out = persist_check_report(rep, out_dir=tmp_path / "reports")
    m = json.loads(open(out["manifest"], encoding="utf-8").read())
    assert m["report_id"] == rep.report_id
    assert m["drawing_hash"] == rep.drawing_hash
    assert m["rule_set_version"] == "test-8"
    assert len(m["files"]) == 3 and all(f["sha256"] for f in m["files"])
    assert m["effective_params"] and "disabled_rules" in m
    # 历史报告不覆盖：第二个 report_id 独立目录
    rep2 = _make_report(tmp_path)
    out2 = persist_check_report(rep2, out_dir=tmp_path / "reports")
    assert out2["dir"] != out["dir"]


def test_report_reload_and_reexport(tmp_path):
    from cad_calc.reporting.issues_report import (
        load_persisted_report,
        persist_check_report,
    )
    rep = _make_report(tmp_path)
    persist_check_report(rep, out_dir=tmp_path / "r")
    loaded = load_persisted_report(rep.report_id, tmp_path / "r")
    assert loaded.report_id == rep.report_id
    assert len(loaded.issues) == len(rep.issues)


# ── CLI ──────────────────────────────────────────────


def test_cli_rules_validate_builtin():
    r = runner.invoke(app, ["rules", "validate", "builtin"])
    if r.exit_code != 0:  # 兼容 typer 子命令分组
        r = runner.invoke(app, ["validate", "builtin"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.output)
    assert data["ok"] is True and data["rule_set_version"] == "builtin-1.0.0"
    assert len(data["rules"]) == 8


def test_cli_rules_validate_bad_file(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("rule_set_version: x\nrules:\n  - rule_id: X\n"
                   "name: n\nchecks: [nope]\n", encoding="utf-8")
    r = runner.invoke(app, ["validate", str(bad)])
    assert r.exit_code == 2
    assert "RULESET_INVALID" in r.output + getattr(r, "stderr", "")


def test_cli_check_and_report(tmp_path):
    p, _ = _combined(tmp_path)
    out = tmp_path / "rep"
    r = runner.invoke(app, ["check", str(p), "--rules", "builtin",
                            "--out", str(out)])
    assert r.exit_code == 0, r.output + getattr(r, "stderr", "")
    data = json.loads(r.output)
    rid = data["report_id"]
    assert data["truncated"] is False and "issue_count" in data
    assert data["report_dir"].startswith(str(out.resolve()))
    assert (out / rid / "manifest.json").is_file()
    r2 = runner.invoke(app, ["report", rid, "--formats", "md",
                             "--out", str(tmp_path / "again")])
    assert r2.exit_code == 0, r2.output
    files = json.loads(r2.output)["files"]
    assert files and files[0].endswith(".md")


# ── MCP ──────────────────────────────────────────────


def test_mcp_rules_tools_registered():
    import asyncio
    mcp = build_server()
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {"run_rules", "export_report"} <= names


def test_run_rules_envelope_top_fields(tmp_path):
    p, _ = _combined(tmp_path)
    resp = run_tool(_run_rules_impl, str(p))
    for key in ("status", "drawing_hash", "truncated", "scope",
                "rule_set_version", "issue_count", "report_id"):
        assert key in resp, f"顶层缺 {key}"
    assert resp["status"] == "completed"
    assert resp["scope"]["xrefs_included"] is False
    assert resp["data"]["report_files"]  # 绝对路径
    assert all(f.lower().startswith(("d:\\", "c:\\", "/")) or ":" in f
               for f in resp["data"]["report_files"])


def test_export_report_envelope(tmp_path):
    p, _ = _combined(tmp_path)
    resp = run_tool(_run_rules_impl, str(p))
    rid = resp["report_id"]
    resp2 = run_tool(_export_report_impl, rid, None, ["md"])
    assert resp2["ok"] is True and resp2["report_id"] == rid
    assert resp2["data"]["files"][0].endswith(".md")


def test_run_rules_ruleset_invalid_structured(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("rule_set_version: x\nrules: []\n", encoding="utf-8")
    resp = run_tool(_run_rules_impl, str(_combined(tmp_path)[0]), str(bad))
    assert resp["ok"] is False
    assert resp["error"]["code"] == "RULESET_INVALID"

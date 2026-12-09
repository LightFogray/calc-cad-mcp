"""P2：把"默认只读"从文档承诺变成可验证断言。

读取全程：源文件字节与 mtime 不变、不调用任何保存/写接口、图纸所在目录无新增文件。
"""

from ezdxf.document import Drawing

from cad_calc.adapters import load_drawing
from conftest import populate_basic


def _bomb(name: str):
    def _f(*args, **kwargs):
        raise AssertionError(f"只读违规：ezdxf.Drawing.{name} 在读取过程中被调用")

    return _f


def test_adapter_never_writes_or_saves(dxf_factory, monkeypatch):
    p = dxf_factory(setup=populate_basic)
    before_bytes = p.read_bytes()
    before_mtime = p.stat().st_mtime_ns
    siblings_before = {q.name for q in p.parent.iterdir()}

    for attr in ("save", "saveas", "write"):
        monkeypatch.setattr(Drawing, attr, _bomb(attr), raising=False)

    snap = load_drawing(p)  # 任一保存接口被调用都会在此炸出

    assert snap.entity_count_by_type, "读取确实发生了"
    assert p.read_bytes() == before_bytes
    assert p.stat().st_mtime_ns == before_mtime
    assert {q.name for q in p.parent.iterdir()} == siblings_before


def test_cli_extract_leaves_source_untouched(dxf_factory, monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from cad_calc.cli import app

    p = dxf_factory(setup=populate_basic)
    before_bytes = p.read_bytes()
    runner = CliRunner()
    r = runner.invoke(app, ["extract", str(p), "--out", str(tmp_path / "o.json")])
    assert r.exit_code == 0
    assert p.read_bytes() == before_bytes

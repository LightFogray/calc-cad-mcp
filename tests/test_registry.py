"""report_id 注册表与路径检查测试。"""


import pytest

from cad_calc.core.errors import CadCalcError
from cad_calc.core.models import CalcResult, CalcScope, EffectiveParams, LengthUnit
from cad_calc.core.paths import ensure_output_dir, normalize_input_file
from cad_calc.core.registry import ReportRegistry


def _sample_result() -> CalcResult:
    return CalcResult(
        drawing_hash="a" * 64, unit=LengthUnit.MM, unit_source="explicit_param",
        mode="polygons", scope=CalcScope(),
        effective_params=EffectiveParams(unit="mm", unit_source="explicit_param",
                                         mode="polygons"),
    )


def test_put_get_roundtrip():
    reg = ReportRegistry()
    rid = reg.put(_sample_result(), kind="calc")
    payload = reg.get(rid)
    assert payload["report_id"] == rid
    assert payload["kind"] == "calc"
    assert payload["data"]["mode"] == "polygons"


def test_unknown_report_id():
    reg = ReportRegistry()
    with pytest.raises(CadCalcError) as ei:
        reg.get("rpt-nope")
    assert ei.value.code == "REPORT_ID_UNKNOWN"


def test_persistence_across_instances(tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_CALC_SESSION_DIR", str(tmp_path))
    reg1 = ReportRegistry(persist_dir=tmp_path)
    rid = reg1.put(_sample_result(), kind="calc")
    assert (tmp_path / f"{rid}.json").is_file()
    reg2 = ReportRegistry(persist_dir=tmp_path)  # 新实例（模拟进程重启）
    assert reg2.get(rid)["data"]["mode"] == "polygons"


def test_normalize_input_missing_raises():
    with pytest.raises(CadCalcError) as ei:
        normalize_input_file("Z:/definitely/not/here.dxf")
    assert ei.value.code == "FILE_NOT_FOUND"


def test_output_dir_created(tmp_path):
    target = tmp_path / "new" / "deep"
    p = ensure_output_dir(target)
    assert p.is_dir()


def test_output_dir_out_of_bounds(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setenv("CAD_CALC_ALLOWED_OUTPUT_ROOTS", str(allowed))
    with pytest.raises(CadCalcError) as ei:
        ensure_output_dir(tmp_path / "elsewhere")
    assert ei.value.code == "PATH_OUT_OF_BOUNDS"
    # 允许根目录内应通过
    assert ensure_output_dir(allowed / "reports").is_dir()

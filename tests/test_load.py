"""load_drawing 注册表测试：DWG 拒绝、后端选择、损坏文件、错误码。"""

import pytest

from cad_calc.adapters import load_drawing
from cad_calc.core.errors import CadCalcError


def _touch(tmp_path, name, content=b"AC1024 fake dwg bytes"):
    p = tmp_path / name
    p.write_bytes(content)
    return p


def test_dwg_rejected_with_remediation(tmp_path):
    p = _touch(tmp_path, "drawing.dwg")
    with pytest.raises(CadCalcError) as ei:
        load_drawing(p)
    assert ei.value.code == "UNSUPPORTED_FORMAT"
    assert "ODA" in (ei.value.remediation or "")
    assert "COM" in (ei.value.remediation or "") or "DXF" in (ei.value.remediation or "")


def test_dwg_rejected_even_with_explicit_dxf_backend(tmp_path):
    p = _touch(tmp_path, "drawing.dwg")
    with pytest.raises(CadCalcError) as ei:
        load_drawing(p, backend="dxf")
    assert ei.value.code == "UNSUPPORTED_FORMAT"


def test_unknown_extension_rejected(tmp_path):
    p = _touch(tmp_path, "file.xyz", b"whatever")
    with pytest.raises(CadCalcError) as ei:
        load_drawing(p)
    assert ei.value.code == "UNSUPPORTED_FORMAT"


def test_com_backend_unavailable_until_phase5(tmp_path):
    p = _touch(tmp_path, "a.dxf", b"placeholder")  # 后端检查先于解析
    with pytest.raises(CadCalcError) as ei:
        load_drawing(p, backend="com")
    assert ei.value.code == "BACKEND_UNAVAILABLE"


def test_invalid_backend_name(tmp_path):
    p = _touch(tmp_path, "a.dxf", b"x")
    with pytest.raises(CadCalcError) as ei:
        load_drawing(p, backend="pdf")
    assert ei.value.code == "INVALID_ARGUMENT"


def test_file_not_found():
    with pytest.raises(CadCalcError) as ei:
        load_drawing("Z:/no/such/file.dxf")
    assert ei.value.code == "FILE_NOT_FOUND"


def test_corrupt_dxf_parse_failed(tmp_path):
    p = tmp_path / "corrupt.dxf"
    p.write_text("this is definitely not a dxf file", encoding="ascii")
    with pytest.raises(CadCalcError) as ei:
        load_drawing(p)
    assert ei.value.code == "PARSE_FAILED"

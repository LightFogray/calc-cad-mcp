"""数据模型测试：序列化 round-trip、判别联合、spec 要求的 Issue 字段完备性。"""

import pytest
from pydantic import BaseModel

from cad_calc.core.models import (
    SCHEMA_VERSION,
    DimensionGeom,
    EntityRecord,
    Geometry,
    InsertGeom,
    Issue,
    LineGeom,
    MTextGeom,
    Point3,
    PolylineGeom,
    PolylineVertex,
    Severity,
    TextGeom,
    ToolResponse,
    Transform,
)


class Wrapper(BaseModel):
    g: Geometry


ALL_GEOMS = [
    LineGeom(start=Point3(x=0, y=0), end=Point3(x=1, y=1)),
    PolylineGeom(
        vertices=[PolylineVertex(point=Point3(x=0, y=0), bulge=0.5)],
        closed=True,
        has_arcs=True,
    ),
    InsertGeom(name="阀门", insert_point=Point3(x=400, y=400), rotation_deg=15.0),
    TextGeom(insert_point=Point3(x=1, y=1), height=2.5, text="中文"),
    MTextGeom(insert_point=Point3(x=1, y=1), height=3.0, text="a\nb"),
    DimensionGeom(dim_type="linear", defpoints=[Point3(x=0, y=0)], measurement=None),
]


@pytest.mark.parametrize("geom", ALL_GEOMS, ids=lambda g: g.kind)
def test_geometry_roundtrip(geom):
    dumped = geom.model_dump(mode="json")
    assert Wrapper(g=dumped).g == geom


def test_text_vs_mtext_discriminator():
    w1 = Wrapper(g=TextGeom(insert_point=Point3(x=0, y=0), height=1).model_dump())
    w2 = Wrapper(g=MTextGeom(insert_point=Point3(x=0, y=0), height=1).model_dump())
    assert type(w1.g) is TextGeom and type(w2.g) is MTextGeom


SPEC_ISSUE_FIELDS = {
    "rule_id", "severity", "handle", "layer", "entity_type", "position",
    "expected", "actual", "message", "drawing_hash", "snapshot_version",
}


def test_issue_has_all_required_fields():
    issue = Issue(
        rule_id="GEO-001", severity=Severity.ERROR, message="未闭合",
        drawing_hash="a" * 64, snapshot_version=SCHEMA_VERSION,
    )
    assert SPEC_ISSUE_FIELDS <= set(issue.model_dump().keys())


def test_transform_defaults():
    t = Transform(insert_point=Point3(x=1, y=2))
    assert (t.scale.x, t.scale.y, t.scale.z) == (1.0, 1.0, 1.0)
    assert t.rotation_deg == 0.0


def test_entity_record_defaults():
    rec = EntityRecord(handle="AB", entity_type="LINE", layer="0")
    assert rec.geometry is None
    assert rec.attributes == {}
    assert rec.warnings == []
    assert rec.block_name is None
    assert rec.paper_space is False


def test_tool_response_envelope():
    ok = ToolResponse(ok=True, data={"a": 1}, drawing_hash="h", warnings=["w"])
    assert ok.model_dump(mode="json")["data"] == {"a": 1}
    err = ToolResponse.model_validate(
        {"ok": False, "error": {"code": "UNIT_UNKNOWN", "message": "x"}}
    )
    assert err.error is not None and err.error.code == "UNIT_UNKNOWN"

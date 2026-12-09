"""DxfFileAdapter 测试：全实体类型、中文、块属性、外部参照、过滤、单位、布局块过滤。"""

from cad_calc.adapters import load_drawing
from cad_calc.core.models import EntityFilter
from conftest import populate_basic


def _load(path, **kw):
    return load_drawing(path, **kw)


def test_unit_detected_mm(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    snap = _load(p)
    assert snap.unit is not None and snap.unit.value == "mm"
    assert snap.unit_source == "header_insunits"


def test_unit_explicit_override_wins(dxf_factory):
    p = dxf_factory(setup=populate_basic)
    snap = _load(p, unit="cm")
    assert snap.unit.value == "cm" and snap.unit_source == "explicit_param"
    assert any("不一致" in w for w in snap.warnings)


def test_unit_missing_on_r12_is_unknown_not_guess(dxf_factory):
    p = dxf_factory(name="r12.dxf", dxfversion="R12", insunits=None,
                    setup=lambda doc: doc.modelspace().add_line((0, 0), (1, 1)))
    snap = _load(p)
    assert snap.unit is None
    assert snap.unit_source == "unknown"
    assert any("$INSUNITS" in w for w in snap.warnings)


def test_imperial_unit_is_unknown_with_warning(dxf_factory):
    p = dxf_factory(insunits=2, setup=populate_basic)
    snap = _load(p)
    assert snap.unit is None
    assert any("英尺" in w for w in snap.warnings)


def test_line_geometry(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    line = [e for e in snap.entities if e.entity_type == "LINE"][0]
    assert line.geometry.kind == "line"
    assert (line.geometry.start.x, line.geometry.start.y) == (0.0, 0.0)
    assert (line.geometry.end.x, line.geometry.end.y) == (100.0, 0.0)
    assert line.layer == "墙线"


def test_circle_and_arc(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    circle = [e for e in snap.entities if e.entity_type == "CIRCLE"][0]
    arc = [e for e in snap.entities if e.entity_type == "ARC"][0]
    assert circle.geometry.radius == 30.0 and circle.geometry.center.x == 200.0
    assert (arc.geometry.start_angle_deg, arc.geometry.end_angle_deg) == (0.0, 90.0)
    assert arc.geometry.extrusion is None  # 标准 WCS


def test_lwpolyline_closed_open_and_bulge(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    pls = [e for e in snap.entities if e.entity_type == "LWPOLYLINE"]
    closed = [e for e in pls if e.closed][0]
    arced = [e for e in pls if e.geometry.has_arcs][0]
    assert closed.closed is True and len(closed.geometry.vertices) == 3
    assert arced.closed is False
    assert arced.geometry.vertices[0].bulge == 0.5
    assert all(v.bulge == 0.0 for v in arced.geometry.vertices[1:])


def test_legacy_polyline_2d(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    poly = [e for e in snap.entities if e.entity_type == "POLYLINE"][0]
    assert poly.closed is True
    assert len(poly.geometry.vertices) == 3
    assert poly.geometry.mode == "2d"


def test_point_geometry(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    pt = [e for e in snap.entities if e.entity_type == "POINT"][0]
    assert pt.geometry.kind == "point"
    assert (pt.geometry.location.x, pt.geometry.location.y) == (5.0, 5.0)


def test_text_chinese(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    text = [e for e in snap.entities if e.entity_type == "TEXT"][0]
    assert text.geometry.text == "中文标注"
    assert text.geometry.height == 2.5


def test_mtext_newline_extracted(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    mtext = [e for e in snap.entities if e.entity_type == "MTEXT"][0]
    assert mtext.geometry.text == "多行文字\n第二行"


def test_insert_attributes_empty_preserved(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    inserts = [e for e in snap.entities if e.entity_type == "INSERT"]
    by_attribs = {tuple(sorted(e.attributes.items())) for e in inserts}
    assert (("编号", ""),) in by_attribs       # 空串保留：DAT-002 检测依据
    assert (("编号", "V-001"),) in by_attribs
    for e in inserts:
        assert e.geometry.name == "阀门"
        assert e.transform is not None
        assert e.transform.insert_point.x == e.geometry.insert_point.x


def test_dimension_defpoints(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    dim = [e for e in snap.entities if e.entity_type == "DIMENSION"][0]
    assert dim.geometry.dim_type == "linear"
    assert len(dim.geometry.defpoints) >= 2


def test_unsupported_type_registered_with_warning(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    hatch = [e for e in snap.entities if e.entity_type == "HATCH"]
    assert hatch, "不支持类型不得被静默丢弃"
    assert hatch[0].geometry is None
    assert any("HATCH" in w for w in hatch[0].warnings)


def test_block_definition_with_attdef_tags(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    bd = {b.name: b for b in snap.block_definitions}["阀门"]
    assert bd.attribute_tags == ["编号"]
    assert len(bd.entities) == 1  # ATTDEF 不算几何实体
    assert (bd.base_point.x, bd.base_point.y) == (0.0, 0.0)


def test_layout_blocks_excluded_from_block_defs(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    names = {b.name for b in snap.block_definitions}
    assert "*Model_Space" not in names
    assert "*Paper_Space" not in names


def test_xref_registered_not_expanded(dxf_factory):
    def setup(doc):
        populate_basic(doc)
        doc.blocks.new("XR_TEST", dxfattribs={"flags": 4, "xref_path": "ext.dwg"})

    snap = _load(dxf_factory(setup=setup))
    xr = [b for b in snap.block_definitions if b.is_xref]
    assert len(xr) == 1 and xr[0].name == "XR_TEST"
    assert snap.external_refs and snap.external_refs[0].path == "ext.dwg"
    assert any("外部参照" in w for w in snap.warnings)


def test_filter_by_layer_casefold(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic),
                 filters=EntityFilter(layers=["墙线"]))
    assert snap.entities and all(e.layer == "墙线" for e in snap.entities)


def test_filter_by_entity_type(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic),
                 filters=EntityFilter(entity_types=["circle"]))
    assert snap.entities and all(e.entity_type == "CIRCLE" for e in snap.entities)


def test_filter_by_block_name(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic),
                 filters=EntityFilter(block_names=["阀门"]))
    assert len(snap.entities) == 2
    assert all(e.entity_type == "INSERT" for e in snap.entities)


def test_filter_has_attributes(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic),
                 filters=EntityFilter(has_attributes=True))
    assert {e.geometry.name for e in snap.entities} == {"阀门"}


def test_paper_space_filter(dxf_factory):
    model_only = _load(dxf_factory(setup=populate_basic))
    assert all(not e.paper_space for e in model_only.entities)
    paper = _load(dxf_factory(setup=populate_basic),
                  filters=EntityFilter(space="paper"))
    assert paper.entities and all(e.paper_space for e in paper.entities)
    both = _load(dxf_factory(setup=populate_basic),
                 filters=EntityFilter(space="both"))
    assert len(both.entities) == len(model_only.entities) + len(paper.entities)


def test_entity_count_by_type_matches(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    assert snap.entity_count_by_type["LWPOLYLINE"] == 2
    assert snap.entity_count_by_type["INSERT"] == 2
    total = sum(snap.entity_count_by_type.values())
    assert total == len(snap.entities)


def test_layers_listed_with_chinese_name(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    names = {layer.name for layer in snap.layers}
    assert {"墙线", "门窗", "0"} <= names


def test_reader_version_and_hashes_present(dxf_factory):
    snap = _load(dxf_factory(setup=populate_basic))
    assert snap.reader_version.startswith("cad-calc/")
    assert "ezdxf/" in snap.reader_version
    assert len(snap.drawing_hash) == 64 and len(snap.geometry_hash) == 64
    assert snap.schema_version == "1.0"

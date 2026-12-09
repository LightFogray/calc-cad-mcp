"""cad_calc/core/models.py — 统一数据模型（pydantic v2）。

约定：
- 坐标与几何参数一律为"图纸原始单位"的浮点数；单位换算（长度→m、面积→m²）发生在
  计算与报告层，且必须保留来源单位（unit / unit_source）。
- 任何无法确定的信息进入 warnings，不得静默丢弃。
- drawing_hash 用于把问题清单/计算结果绑定到具体版本的图纸，报告中必须出现。
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field

#: 快照结构版本号；Issue.snapshot_version 引用此值，用于把问题绑定到快照结构版本。
SCHEMA_VERSION = "1.0"


# ───────────────────────────── 枚举 ─────────────────────────────


class SourceType(str, Enum):
    DXF = "dxf"
    COM = "com"


class LengthUnit(str, Enum):
    MM = "mm"
    CM = "cm"
    M = "m"


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class PolylineStatus(str, Enum):
    """多边形计算状态。area/perimeter 仅在 VALID 时给出，其余状态不得返回看似正常的面积。"""

    VALID = "valid"
    OPEN = "open"  # 未闭合：严禁首尾相连后计算面积
    SELF_INTERSECTING = "self_intersecting"
    DUPLICATE_POINTS = "duplicate_points"
    DEGENERATE = "degenerate"  # 零面积/零周长等退化


class HashMode(str, Enum):
    """drawing_hash 的语义来源。"""

    FILE_CONTENT = "file_content"  # DxfFileAdapter：文件字节 SHA-256
    GEOMETRY = "geometry"  # ComAdapter：无文件句柄时退化为几何哈希（必须显式标注）


# ───────────────── 几何：可序列化标签联合（存原始参数，离散在计算期） ─────────────────


class Point3(BaseModel):
    x: float
    y: float
    z: float = 0.0


class PointGeom(BaseModel):
    kind: Literal["point"] = "point"
    location: Point3


class LineGeom(BaseModel):
    kind: Literal["line"] = "line"
    start: Point3
    end: Point3


class CircleGeom(BaseModel):
    kind: Literal["circle"] = "circle"
    center: Point3
    radius: float


class ArcGeom(BaseModel):
    kind: Literal["arc"] = "arc"
    center: Point3
    radius: float
    start_angle_deg: float
    end_angle_deg: float
    #: OCS 法向；非 (0,0,1) 时弧所在平面不在 WCS，读取器必须记 warning
    extrusion: Point3 | None = None


class PolylineVertex(BaseModel):
    point: Point3
    #: 圆弧段凸度（DXF bulge）。非零表示与下一点之间为圆弧；保留原始参数，计算期才离散。
    bulge: float = 0.0


class PolylineGeom(BaseModel):
    #: LWPOLYLINE 与旧式 POLYLINE 统一映射到此结构
    kind: Literal["polyline"] = "polyline"
    vertices: list[PolylineVertex] = Field(default_factory=list)
    closed: bool = False
    #: 任一顶点 bulge≠0（读取期预计算）。涉及面积计算时结果必须标注"离散近似"+容差。
    has_arcs: bool = False
    mode: Literal["2d", "3d"] = "2d"


class InsertGeom(BaseModel):
    kind: Literal["insert"] = "insert"
    name: str  # 块名
    insert_point: Point3
    rotation_deg: float = 0.0
    scale: Point3 = Field(default_factory=lambda: Point3(x=1.0, y=1.0, z=1.0))
    #: 矩形阵列插入：实际实例数 = column_count * row_count（统计口径必须展开）
    column_count: int = 1
    row_count: int = 1
    column_spacing: float = 0.0
    row_spacing: float = 0.0


class TextGeom(BaseModel):
    kind: Literal["text"] = "text"  # DXF TEXT（单行）
    insert_point: Point3
    height: float
    rotation_deg: float = 0.0
    #: 展开格式转义（%%d 等）后的纯文本
    text: str = ""
    style_name: str | None = None


class MTextGeom(BaseModel):
    kind: Literal["mtext"] = "mtext"  # DXF MTEXT（多行）
    insert_point: Point3
    height: float
    rotation_deg: float = 0.0
    #: 去除格式码后的近似纯文本；复杂排版（分栏/上下标/字段）为近似提取
    text: str = ""
    style_name: str | None = None


class DimensionGeom(BaseModel):
    kind: Literal["dimension"] = "dimension"
    dim_type: str
    defpoints: list[Point3] = Field(default_factory=list)
    #: DXF 自带测量值（原始单位）；无法确定时为 None，不得猜测
    measurement: float | None = None
    text_override: str | None = None


Geometry = Annotated[
    Union[
        PointGeom,
        LineGeom,
        CircleGeom,
        ArcGeom,
        PolylineGeom,
        InsertGeom,
        TextGeom,
        MTextGeom,
        DimensionGeom,
    ],
    Field(discriminator="kind"),
]


# ───────────────────────── 实体 / 图层 / 块 ─────────────────────────


class Transform(BaseModel):
    """INSERT 实体的插入变换（与 InsertGeom 冗余存放，供消费者免类型分派过滤）。

    普通模型空间实体为 None；Phase 2 引入虚拟展开实体后同样复用此字段。
    """

    insert_point: Point3
    rotation_deg: float = 0.0
    scale: Point3 = Field(default_factory=lambda: Point3(x=1.0, y=1.0, z=1.0))


class EntityRecord(BaseModel):
    handle: str
    entity_type: str  # 规范大写 DXF 名：LWPOLYLINE / LINE / INSERT / …
    layer: str
    #: ACI 颜色号：256=BYLAYER，0=BYBLOCK；无法确定=None
    color: int | None = None
    linetype: str | None = None
    #: 统一几何结构；暂不支持几何建模的类型（HATCH/SPLINE/…）为 None + 逐实体 warning
    geometry: Geometry | None = None
    #: 多段线类实体的闭合标志；其余类型 None
    closed: bool | None = None
    #: INSERT：ATTRIB tag→值（空串保留，供 DAT-002 空值检测；缺失键=未提供，可对照块定义 ATTDEF）
    attributes: dict[str, str] = Field(default_factory=dict)
    #: 实体位于某块定义内时填块名；模型/图纸空间实体为 None
    block_name: str | None = None
    paper_space: bool = False
    transform: Transform | None = None
    warnings: list[str] = Field(default_factory=list)


class LayerInfo(BaseModel):
    name: str
    color: int | None = None
    linetype: str | None = None
    frozen: bool = False
    off: bool = False
    locked: bool = False
    plottable: bool = True


class BlockDefinition(BaseModel):
    name: str
    handle: str | None = None
    base_point: Point3 = Field(default_factory=Point3)
    #: 块内部实体（块坐标系，未做插入变换）
    entities: list[EntityRecord] = Field(default_factory=list)
    #: ATTDEF tag 清单；DAT-002"必填字段非空"的期望来源
    attribute_tags: list[str] = Field(default_factory=list)
    is_xref: bool = False
    warnings: list[str] = Field(default_factory=list)


class ExternalRef(BaseModel):
    name: str | None = None
    path: str | None = None
    #: Phase 1 仅登记不展开；warning 会同步标注"外部参照未展开，结果仅基于主图"
    note: str | None = None


# ───────────────────────────── 快照 ─────────────────────────────


class EntityFilter(BaseModel):
    layers: list[str] | None = None
    entity_types: list[str] | None = None
    block_names: list[str] | None = None
    has_attributes: bool | None = None
    space: Literal["model", "paper", "both"] = "model"


class DrawingSnapshot(BaseModel):
    schema_version: str = SCHEMA_VERSION
    source_path: str | None = None
    source_type: SourceType
    drawing_hash: str
    hash_mode: HashMode
    #: 规范化实体数据哈希（跨重存稳定；diff 与 COM 模式复用）
    geometry_hash: str | None = None
    #: None=未知 → 任何计算前必须显式提供 unit；严禁默认猜测为毫米
    unit: LengthUnit | None = None
    unit_source: Literal["header_insunits", "explicit_param", "unknown"] = "unknown"
    layers: list[LayerInfo] = Field(default_factory=list)
    #: 模型/图纸空间实体（按 EntityFilter.space 过滤后的集合；
    #: entity_count_by_type 统计口径与之一致）
    entities: list[EntityRecord] = Field(default_factory=list)
    block_definitions: list[BlockDefinition] = Field(default_factory=list)
    external_refs: list[ExternalRef] = Field(default_factory=list)
    entity_count_by_type: dict[str, int] = Field(default_factory=dict)
    layouts: list[str] = Field(default_factory=list)
    read_at: datetime
    #: 如 "cad-calc/0.1.0; ezdxf/1.4.x"
    reader_version: str = ""
    warnings: list[str] = Field(default_factory=list)


# ───────────────────── 问题 / 计算结果 / 报告 ─────────────────────


class Issue(BaseModel):
    """规则检查结论。spec 硬性要求：rule_id/severity/handle/layer/position/expected/
    actual/message/drawing_hash 字段必须齐备（无对应值时为 None，但字段必须存在）。"""

    rule_id: str
    severity: Severity
    handle: str | None = None  # 清单行无对应实体时为 None，message 中说明
    layer: str | None = None
    entity_type: str | None = None
    position: Point3 | None = None  # 定位点（质心或代表点），用于回 CAD 定位
    expected: str | None = None
    actual: str | None = None
    message: str
    reference: str | None = None  # 规范出处（可空）
    #: 规范无法量化时必须为 True，结论只能是"需人工判断 + 依据出处"
    needs_human_review: bool = False
    drawing_hash: str
    snapshot_version: str


class PolygonCalcItem(BaseModel):
    kind: Literal["polygon"] = "polygon"
    handle: str
    layer: str
    status: PolylineStatus
    area_m2: float | None = None  # 仅 status=VALID 时非 None
    perimeter_m: float | None = None
    centroid: Point3 | None = None
    duplicate_point_indices: list[int] = Field(default_factory=list)
    discretized: bool = False  # 含圆弧离散近似
    discretization_tolerance: float | None = None  # 图纸原始单位
    warnings: list[str] = Field(default_factory=list)


class LineStatsItem(BaseModel):
    kind: Literal["line_stats"] = "line_stats"
    group_key: dict[str, Any]  # {"layer":…, "linetype":…, "color":…}
    total_length_m: float
    segment_count: int


class BlockCountItem(BaseModel):
    kind: Literal["block_count"] = "block_count"
    block_name: str
    reference_count: int  # 阵列插入按展开实例数计
    empty_attribute_handles: list[str] = Field(default_factory=list)
    duplicate_keys: dict[str, list[str]] = Field(default_factory=list)  # 主键值 → 句柄列表
    warnings: list[str] = Field(default_factory=list)


class CalcError(BaseModel):
    """批处理中单项失败记录；单次失败不得中断整批。"""

    handle: str | None = None
    code: str
    message: str


class CalcResult(BaseModel):
    drawing_hash: str
    unit: LengthUnit  # 计算一旦发生，单位必须确定
    unit_source: str
    mode: Literal["polygons", "lines", "blocks", "texts", "distance"]
    items: list[Union[PolygonCalcItem, LineStatsItem, BlockCountItem]] = Field(
        default_factory=list
    )
    errors: list[CalcError] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    duration_ms: float = 0.0


class RuleSetInfo(BaseModel):
    path: str
    content_hash: str
    rule_count: int
    disabled_count: int


class CheckReport(BaseModel):
    report_id: str  # 供 export_report / propose_fix 引用
    drawing_hash: str
    snapshot_version: str
    rule_set: RuleSetInfo
    issues: list[Issue] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)  # 按 severity/rule/layer 计数
    params_override: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime
    finished_at: datetime


class DiffChange(BaseModel):
    change_type: Literal[
        "added", "removed", "moved", "attribute_changed", "geometry_changed"
    ]
    handle_before: str | None = None
    handle_after: str | None = None
    layer: str | None = None
    entity_type: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)  # 位移量/指纹/变化字段
    match_method: Literal["exact_handle", "geometry_fingerprint"] | None = None
    confidence_note: str | None = None  # 指纹降级匹配时必须注明置信度说明


class DiffReport(BaseModel):
    drawing_hash_before: str
    drawing_hash_after: str
    geometry_hash_before: str | None = None
    geometry_hash_after: str | None = None
    move_threshold_m: float
    changes: list[DiffChange] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# ───────────────────── 错误码 / MCP 工具信封 ─────────────────────


class ErrorCode(str, Enum):
    UNIT_UNKNOWN = "UNIT_UNKNOWN"  # 单位未知且未显式提供——禁止默认猜测
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"  # DWG 等不支持的输入格式
    FILE_NOT_FOUND = "FILE_NOT_FOUND"
    PATH_OUT_OF_BOUNDS = "PATH_OUT_OF_BOUNDS"  # 输出路径越界
    PARSE_FAILED = "PARSE_FAILED"
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    RULESET_INVALID = "RULESET_INVALID"
    BACKEND_UNAVAILABLE = "BACKEND_UNAVAILABLE"  # 如离线环境请求 com 后端
    REPORT_ID_UNKNOWN = "REPORT_ID_UNKNOWN"


class ToolError(BaseModel):
    code: str  # ErrorCode 值
    message: str
    #: 结构化修复指引，如 DWG 的两条转换路径
    remediation: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)


class ToolResponse(BaseModel):
    """所有 MCP 工具的统一返回信封：ok + data + drawing_hash + warnings，或结构化 error。"""

    ok: bool
    data: dict[str, Any] | None = None
    error: ToolError | None = None
    drawing_hash: str | None = None
    warnings: list[str] = Field(default_factory=list)

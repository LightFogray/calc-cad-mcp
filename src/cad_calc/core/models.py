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

from pydantic import BaseModel, Field, model_validator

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
    """多边形计算状态（每个缺陷独立状态码，不混为一种"无效"）。

    area/centroid 仅在 VALID 时给出；perimeter 对闭合且非退化的状态可给出（解析式，含弧亦精确）。
    多缺陷并存时按优先级取主状态，全部缺陷列于 PolygonCalcItem.defects。
    优先级：NOT_CLOSED > DEGENERATE_SINGLE_VERTEX > DEGENERATE_TWO_VERTICES（无弧）
    > DUPLICATE_POINTS > SELF_INTERSECTING / DEGENERATE(零面积) > VALID。
    非简单环用 buffer(0) 覆盖面积区分：≈0 归 DEGENERATE（共线塌缩，鞋带面积不可信），
    >0 归 SELF_INTERSECTING（蝴蝶结两瓣鞋带面积会正负互消，同样不可信）。
    """

    VALID = "valid"
    NOT_CLOSED = "not_closed"  # 未闭合：严禁首尾相连后计算面积
    SELF_INTERSECTING = "self_intersecting"
    DUPLICATE_POINTS = "duplicate_points"
    DEGENERATE_SINGLE_VERTEX = "degenerate_single_vertex"
    DEGENERATE_TWO_VERTICES = "degenerate_two_vertices"
    DEGENERATE = "degenerate"  # 其他退化：共线零面积等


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
    #: 读取被实体预算（CAD_CALC_MAX_ENTITIES）截断 → 快照不完整；
    #: 所有基于本快照的聚合结论必须携带 partial 标记，禁止全称总量结论
    truncated: bool = False
    read_at: datetime
    #: 如 "cad-calc/0.1.0; ezdxf/1.4.x"
    reader_version: str = ""
    warnings: list[str] = Field(default_factory=list)

    def bound_hash(self) -> tuple[str, HashMode]:
        """内容级绑定哈希（Issue/CheckReport/CalcResult 绑定用）。

        绑定语义（P1-3）：
        - 优先 geometry_hash（内容级：同一几何重存文件后不变，问题清单跨版本仍有效）；
        - 无 geometry_hash 时退化为 drawing_hash（COM 快照的 drawing_hash 本身
          即"文档名 + 实体指纹集合"的几何哈希，见 known-limitations 第 19 条）；
        - 文件字节哈希仅作辅助溯源字段（file_hash），不作为结论绑定键。
        """
        if self.geometry_hash:
            return self.geometry_hash, HashMode.GEOMETRY
        return self.drawing_hash, self.hash_mode


# ───────────────────── 问题 / 计算结果 / 报告 ─────────────────────


class Issue(BaseModel):
    """规则检查结论。spec 硬性要求：rule_id/severity/handle/layer/position/expected/
    actual/message/drawing_hash 字段必须齐备（无对应值时为 None，但字段必须存在）。

    绑定语义（P1-3）：drawing_hash = 快照的 bound_hash()（内容级，见 DrawingSnapshot.bound_hash），
    file_hash 为辅助溯源字段。报告中凭 drawing_hash + hash_mode + read_at 可反查唯一快照。
    """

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
    #: 辅助溯源：来源文件字节哈希（DXF 后端）；COM 快照为 None
    file_hash: str | None = None
    hash_mode: HashMode | None = None
    #: 计算时生效参数快照（决策点 6）：NUM-001 结论必须能回溯 holes_mode 与 truncated
    effective_params: dict[str, Any] | None = None
    #: 检查时作用域快照（P1-1）；截断状态随行携带（P0-1）
    scope: dict[str, Any] | None = None
    truncated: bool = False
    #: 夹具版本（黄金夹具场景预留；普通 DXF 快照为 None）
    fixture_version: str | None = None
    #: DAT-002 sensitive 规则强制脱敏标记（保留首尾各 1 字符）
    masked_by_rule: bool = False


class PolygonCalcItem(BaseModel):
    kind: Literal["polygon"] = "polygon"
    handle: str
    layer: str
    entity_type: str = "LWPOLYLINE"  # CIRCLE 走解析式（exact）
    status: PolylineStatus
    area_m2: float | None = None  # 仅 status=VALID 时非 None
    perimeter_m: float | None = None  # 闭合且非退化状态给出（解析式，含弧精确）
    centroid: Point3 | None = None  # 仅 VALID
    closed: bool | None = None
    is_valid: bool | None = None  # shapely 有效性；未构造多边形时 None
    is_simple: bool | None = None  # 边界是否自交
    self_intersection_reason: str | None = None
    defects: list[str] = Field(default_factory=list)  # 全部缺陷（不止主状态）
    duplicate_point_indices: list[int] = Field(default_factory=list)
    #: 近似标记（决策点 3）：approx=false 为解析式/纯直线（精确层），true 为含弧离散
    approx: bool = False
    approx_tolerance: float | None = None  # sagitta 容差，图纸原始单位
    approx_segments: int | None = None  # 含弧边界离散段数
    approx_area_error_bound_m2: float | None = None  # 理论误差上界（圆弓面积和）
    #: holes_mode=auto 时实际扣除的孔：[{handle, area_m2}]
    holes: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class LineStatsItem(BaseModel):
    kind: Literal["line_stats"] = "line_stats"
    group_key: dict[str, Any]  # {"layer":…, "linetype":…, "color":…}
    total_length_m: float
    segment_count: int
    #: min_len_filter 过滤掉的条数（按组，绝不静默）
    min_len_filtered_count: int = 0
    #: 因 include_closed_polylines=False 被排除的闭合多段线数（按组）
    excluded_closed_count: int = 0
    #: 长度全部为解析式计算（LINE/ARC/含弧多段线均精确），无离散近似
    exact: bool = True
    #: 快照不完整（截断/xref 未展开）时必须为 True——此总量不是全称结论
    partial: bool = False


class BlockCountItem(BaseModel):
    kind: Literal["block_count"] = "block_count"
    block_name: str
    reference_count: int  # INSERT 数 × 阵列因子，含嵌套展开
    #: 嵌套块定义内部 INSERT 贡献的实例数（展开部分）
    nested_instance_count: int = 0
    #: 同上：不完整快照上的计数必须显式标注 partial
    partial: bool = False
    #: ATTRIB 存在但值为空串的句柄
    empty_attribute_handles: list[str] = Field(default_factory=list)
    #: 块定义有 ATTDEF 但实例缺失该属性的句柄
    missing_attribute_handles: list[str] = Field(default_factory=list)
    duplicate_keys: dict[str, list[str]] = Field(default_factory=list)  # 主键值 → 句柄列表
    warnings: list[str] = Field(default_factory=list)


class CalcScope(BaseModel):
    """计算结果的作用域声明（P0-1 / P1-1）。

    任何聚合结果（面积/长度/数量）必须携带本结构。partial=True 时：
    - 报告禁止输出"总面积/总长度/总数"这类全称结论，只能输出"部分统计（非全量）"；
    - 聚合条目自身也必须置 partial=True（CalcResult 校验器强制）。
    """

    model_space_only: bool = True
    xrefs_included: bool = False
    xrefs_seen: list[str] = Field(default_factory=list)
    #: 不完整来源：读取截断 或 存在未展开的外部参照
    partial: bool = False
    truncated: bool = False
    note: str = ""


class CalcError(BaseModel):
    """批处理中单项失败记录；单次失败不得中断整批。"""

    handle: str | None = None
    code: str
    message: str


class EffectiveParams(BaseModel):
    """计算时生效参数快照（决策点 6，强制）。

    所有计算结果（CalcResult）必须携带；Phase 3 起 Issue 亦必须携带（dict 形式），
    NUM-001 结论必须能回溯比对时的 holes_mode 与 truncated 状态。
    """

    unit: str | None = None  # LengthUnit 值；blocks 模式允许 None（计数不涉长度）
    unit_source: str = "unknown"
    mode: str = ""
    layer: list[str] | None = None
    holes_mode: Literal["none", "auto"] = "none"
    tolerance: float | None = None  # sagitta 容差，图纸原始单位
    include_closed_polylines: bool = False
    min_len_filter: float | None = None  # 图纸原始单位，不做任何单位换算
    threshold_unit: str | None = None  # 回显 min_len_filter 的单位语义
    group_by: str | None = None
    block_name: list[str] | None = None
    attribute_key: str | None = None
    expand_nested: bool = True
    max_depth: int | None = None
    truncated: bool = False
    scope_partial: bool = False
    interrupted: bool = False


class CalcResult(BaseModel):
    """drawing_hash 为内容级绑定哈希（snapshot.bound_hash()）；file_hash 辅助溯源。"""

    drawing_hash: str
    unit: LengthUnit | None  # 面积/长度/距离模式必填（校验器强制）；blocks/texts 可 None
    unit_source: str
    mode: Literal["polygons", "lines", "blocks", "texts", "distance"]
    #: 作用域声明（必填）：不完整快照上的聚合结论由本结构 + 校验器强制标记
    scope: CalcScope
    #: 生效参数快照（必填，决策点 6）
    effective_params: EffectiveParams
    items: list[Union[PolygonCalcItem, LineStatsItem, BlockCountItem]] = Field(
        default_factory=list
    )
    #: 计算口径摘要（小计、排除数、阈值回显、孔洞信息等；聚合口径说明放这里）
    summary: dict[str, Any] = Field(default_factory=dict)
    errors: list[CalcError] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    duration_ms: float = 0.0
    file_hash: str | None = None
    hash_mode: HashMode | None = None
    interrupted: bool = False

    @model_validator(mode="after")
    def _partial_aggregates_must_be_flagged(self) -> "CalcResult":
        """P0-1 强制：不完整作用域上的聚合条目必须 partial=True，否则拒绝构造。

        这把"截断污染下游结论"从编码约定升级为类型层面的硬约束——
        引擎忘记标记就直接构造失败，测试无法通过。
        """
        if self.scope.partial or self.scope.truncated:
            for item in self.items:
                if isinstance(item, (LineStatsItem, BlockCountItem)) and not item.partial:
                    raise ValueError(
                        f"不完整作用域（partial={self.scope.partial}, "
                        f"truncated={self.scope.truncated}）上的聚合条目必须置 "
                        f"partial=True（handle/组：{getattr(item, 'group_key', None) or getattr(item, 'block_name', None)}）；"
                        "禁止输出无标记的全称总量结论。"
                    )
        return self

    @model_validator(mode="after")
    def _unit_required_for_metric_modes(self) -> "CalcResult":
        """面积/长度/距离涉及量纲，单位未知即拒绝（不得默认毫米）；纯计数模式豁免。"""
        if self.mode in ("polygons", "lines", "distance") and self.unit is None:
            raise ValueError(
                f"mode={self.mode} 涉及长度/面积量纲，unit 不得为 None（未知单位必须显式提供）。"
            )
        return self


class RuleSetInfo(BaseModel):
    path: str
    content_hash: str
    rule_count: int
    disabled_count: int
    rule_set_version: str = ""


class DisabledRuleInfo(BaseModel):
    """未执行规则与原因：disabled_by_config / missing_param / unit_unknown。

    区分"未检查"与"检查通过"——报告必须显著呈现，禁止混淆。
    """

    rule_id: str
    reason: Literal["disabled_by_config", "missing_param", "unit_unknown"]
    detail: str = ""


class CheckReport(BaseModel):
    """drawing_hash 为内容级绑定哈希（snapshot.bound_hash()）；
    file_hash + read 窗口（started_at）用于反查唯一快照版本。"""

    report_id: str  # 供 export_report / propose_fix 引用
    drawing_hash: str
    snapshot_version: str
    rule_set: RuleSetInfo
    issues: list[Issue] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)  # 按 severity/rule/layer 计数
    params_override: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime
    finished_at: datetime
    file_hash: str | None = None
    hash_mode: HashMode | None = None
    #: 快照是否被截断（汇总 Sheet 必须显著标注"部分检查（非全量）"）
    truncated: bool = False
    #: 检查作用域（xrefs_included=false 等声明必须在报告中显著呈现）
    scope: CalcScope | None = None
    #: 本次检查生效参数（统一要求：所有报告必含 effective_params）
    effective_params: dict[str, Any] = Field(default_factory=dict)
    #: 未执行规则清单与原因（统一要求：所有报告必含 disabled_rules）
    disabled_rules: list[DisabledRuleInfo] = Field(default_factory=list)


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
    """所有 MCP 工具的统一返回信封。

    P0-1：truncated 必须出现在顶层（读取截断或返回条数截断任一发生即为 True），
    不得只埋在 warnings 里——下游与用户必须第一眼可见。
    Phase 3：run_rules / export_report 额外在顶层透传 status / scope /
    rule_set_version / issue_count / report_id（其余工具保持 None）。
    """

    ok: bool
    data: dict[str, Any] | None = None
    error: ToolError | None = None
    drawing_hash: str | None = None
    truncated: bool = False
    warnings: list[str] = Field(default_factory=list)
    status: str | None = None
    scope: dict[str, Any] | None = None
    rule_set_version: str | None = None
    issue_count: int | None = None
    report_id: str | None = None

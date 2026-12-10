# 已知限制（Known Limitations）

版本：0.1.0（Phase 1）· 更新于 2026-12-08。逐阶段维护，交付新能力时同步修订本文。

## 输入格式

1. **DWG 不解析**。ezdxf 不是 DWG 转换器。遇到 DWG 一律返回 `UNSUPPORTED_FORMAT` 与两条转换指引：
   (a) AutoCAD 中另存/导出为 DXF；(b) ODA File Converter 转换（需记录转换器版本以便追溯）。
2. **PDF / 扫描件 / 光栅图不在本服务范围**。无矢量数据的输入无法计算。
3. 旧版 DXF（早于 R2007）使用代码页编码，中文文本可能乱码——读取时会产生 warning，需人工抽查。

## 单位

4. 仅支持 **mm / cm / m**（`$INSUNITS` = 4/5/6）。缺失、0（无单位）、英制或其他公制单位（如 km）
   一律判"未知"：计算入口报 `UNIT_UNKNOWN`，必须显式传 `unit` 参数；**绝不默认猜测为毫米**。
   显式参数与头变量冲突时会留痕（unit_source=explicit_param + 警告），但真实单位是否正确由调用者负责。

## 外部参照与块

5. **外部参照（xref）仅登记、不展开**：名称与路径进入 `external_refs`，并产生快照级警告
   "结果只基于主图"。需要含参照的总量时，应先在 AutoCAD 中绑定/合并参照后另存。
6. **块不做虚拟展开（Phase 1）**：模型空间记录 INSERT 引用，块定义独立存放（块坐标系）。
   嵌套块的几何展开、深度上限（默认上限 8，超出告警）在 Phase 2 的计算引擎中提供。
7. **阵列 INSERT**：登记 column_count/row_count；"按展开实例数计数"的统计口径在 Phase 2
   `count_blocks` 中实现。
8. 匿名块（如 `*D1` 标注块、箭头块 `_ARCHTICK`）属于图纸真实结构，**登记不丢弃**，属正常输出。

## 实体类型覆盖

9. Phase 1 几何建模覆盖：LINE / CIRCLE / ARC / POINT / LWPOLYLINE / POLYLINE / INSERT / TEXT /
   MTEXT / DIMENSION。**HATCH / SPLINE / ELLIPSE / LEADER / SOLID 等仅登记**（`geometry=None` +
   逐实体 warning），不静默丢弃；完整建模排期后续阶段。
10. **DIMENSION 的 measurement**：ezdxf 生成的标注不含实测值（DXF 组码 42 缺失）时置 None，
    不猜测；AutoCAD 原生存出的文件若带该值则透传。
11. **MTEXT 为近似纯文本提取**：去格式码后的文字；分栏、上下标、字段等复杂排版不保证还原。

## 数值口径

12. **圆弧不预离散**：模型保存原始 bulge/角度参数；离散只发生在 Phase 2 计算期，容差可配置且
    结果必须标注"离散近似"与容差值（此为 Phase 2 验收项）。
13. 浮点哈希规范化精度为 `%.9g`（几何哈希），极小坐标抖动可能被视作同一几何。
14. recover 模式可容忍轻微损坏：审计错误/修复计数进入 warnings，损坏实体可能被 ezdxf 丢弃。

## 规模与性能

15. 超大图纸受 `CAD_CALC_MAX_ENTITIES`（默认 200000）保护：超出即截断并告警，绝不静默。
16. Phase 1 无空间索引（STRtree 于 Phase 4 引入），全量距离检查在大图上为 O(n²)。

## 后端

17. COM 在线后端（Phase 5）：当前显式请求 `backend="com"` 返回 `BACKEND_UNAVAILABLE`。
18. 受控修复（Phase 6）：当前不存在任何修改图纸的代码路径；`propose_fix` 也未实现。

## 结论完整性与绑定语义（0.1.1 新增）

19. **哈希绑定语义（P1-3）**：Issue / CheckReport / CalcResult 的 `drawing_hash` 字段绑定
    **内容级哈希**（`DrawingSnapshot.bound_hash()`：优先 geometry_hash，无则退化为 drawing_hash）；
    文件字节哈希作为 `file_hash` 辅助溯源字段并列输出。COM 快照无文件路径时，几何哈希定义为
    **文档名 + 实体指纹集合（handle 排序、浮点 %.9g 规范化）**，与 DXF 侧 geometry_hash 同构，
    保证两端问题清单可互相校验。报告中凭 drawing_hash + hash_mode + 时间窗可反查唯一快照。
20. **截断污染防护（P0-1）**：快照被实体预算截断时 `snapshot.truncated=True`，且：
    - 所有聚合结果（CalcResult）必须携带 `scope`，`scope.partial=True`；
    - 模型层校验器**拒绝构造**未标 `partial=True` 的聚合条目（LineStatsItem / BlockCountItem）；
      单实体条目（PolygonCalcItem）不受影响——单个闭合多边形的面积在截断快照上仍然有效；
    - MCP 信封顶层必须暴露 `truncated`（tools/_envelope.py 强制），不得只埋在 warnings；
    - 报告层（Phase 3）对 partial 结果只能输出"部分统计（非全量）"，禁止全称总量结论。
21. **xref 作用域（P1-1）**：存在未展开外部参照时 `scope.partial=True` 并列出 `xrefs_seen`，
    note 提示"总量系统性偏小；如需完整统计请先绑定参照后另存重算"。
22. **DIMENSION 实测值与 NUM-001 数据源降级路径（P1-2）**：
    - 优先读 DXF 组码 42（真实 CAD 导出的图纸通常携带）；
    - 缺失时**不猜测**：Phase 3 的 NUM-001 输出"几何计算值 + 标注文字原文"并列对照，
      标记 `needs_manual_confirm`（人工确认），不计为 error；
    - **绝不**把标注文字做字符串解析后当作实测值参与数值比对。

## 版本验证声明

23. 本仓库在以下版本实测通过（2026-12-09，Windows / Python 3.14.5）：`mcp 2.3.0`、
    `ezdxf 1.4.5`、`pydantic 2.14.4`、`typer 0.29.3`、`shapely 2.2.0`、`openpyxl 3.1.5`。
    `requirements-lock.txt` 锁定全套传递依赖，CI（`.github/workflows/ci.yml`）按 lock 文件安装。
    `mcp_server.py` 中的 1.x FastMCP 兼容导入分支**未经测试**，不属于支持范围——
    "两个都支持"不被声称，只有锁定的版本被验证。

## Phase 2 计算口径补充（0.2.0 新增）

24. **精度分层**：LINE/ARC 长度、含弧多段线周长、CIRCLE 面积/周长均为解析式（浮点级）；
    纯直线多边形面积 ~1e-15 相对；**仅含弧闭合多边形面积为离散近似**（approx=true +
    sagitta 容差 + 理论误差上界，结果字段 `approx_area_error_bound_m2`）。
    两类精度承诺不混用（基准分桶：exact ≤1e-9；arc ≤1e-4 + |Δ|≤1e-9 兜底）。
25. **孔洞语义**：holes_mode=none（默认）只检测候选内环并警告"面积可能偏大"，不扣除；
    auto 用纯几何包含（不依赖顶点绕向）+ 奇偶嵌套深度扣孔，逐孔输出扣除量。
    孔洞判定基于同层闭合多边形之间的包含关系，不解析 HATCH/MPOLYGON。
26. **蝴蝶结（自交）**：鞋带面积正负互消不可信——非简单环以 buffer(0) 覆盖面积区分
    "共线塌缩（degenerate）"与"真自交（self_intersecting）"；两种状态的面积均为 None。
27. **嵌套块计数**：自模型空间向下传播（阵列因子相乘），深度上限 8、循环引用保护；
    超限产生 warning 且计数可能偏小（不冒充完整）。
28. **min_len_filter**：阈值单位恒为图纸原始单位（不做任何换算），结果与日志回显
    threshold_unit=drawing_units(<单位>)；图纸单位未知时该参数被拒绝（UNIT_UNKNOWN）。
29. **baseline COM 属性依赖**：AutoCAD 各版本 COM 暴露的属性可能有差异（如 LWPolyline
    无 Length 属性时该行记 note 跳过）；采集脚本在实机上的可用属性以运行输出为准，
    缺失项转人工录入。

## 真实样本阻塞项（2026-12-09，与 docs/acceptance-status.md 同步）

30. 以下验收**仅被合成夹具覆盖，不构成真实图纸验收通过**（状态 BLOCKED_NO_SAMPLE，
    禁止记为 PASS）：
    - 外部参照（#4）：仅有 flags=4 模拟；真实绑定参照未测；
    - 超大图纸（#8）：合成 300 实体；≥5 万实体真实大图未测；
    - R12 老图（G3）：合成 R12 通过，真实老图（含代码页/代理图形）未测；
    - G2 三张真实工程图 inspect 与 G5 客户端挂载：按用户决定推迟到多阶段完成后。
31. **CAD 原生 AREA 与本项目的语义差异**（三方对照实测）：AutoCAD 对开口多段线按闭合
    计面积、对自交多段线返回两瓣绝对值和；本项目按硬约束对 not_closed/
    self_intersecting/duplicate_points 拒绝输出面积。三方对照中此类行记
    tool_refuses_by_design，不是数值不一致。
32. **黄金夹具再生成会改变 drawing_hash**：需同步重采集 golden_baseline.csv，
    否则三方对照 CAD 列显示 NO_CAD_SAMPLE（不会误报通过）。0.2.2 起 NO_CAD_SAMPLE
    （未提供基准文件）与 BASELINE_STALE（基准在库但夹具哈希不匹配）分离报告。
33. **semantic_refusal 不参与数值精度门禁**：缺陷图形（not_closed/self_intersecting/
    duplicate_points）工具按语义硬约束拒绝输出面积，CAD 原生 AREA 会给值（开口按闭合、
    自交给两瓣和）——三方对照中记 semantic_refusal 留痕语义差异，门禁只统计 PASS/FAIL。
34. **单位检测的能力边界**（对应改名用例 test_explicit_unit_override_semantics_and_consequence）：
    可检出：显式参数与 $INSUNITS 冲突（警告+留痕）、$INSUNITS 缺失/英制（判未知并拒绝计算）；
    **不可检出**：单位"一致地错"（图纸本身画错比例、$INSUNITS 写错且无显式冲突）——
    此时无任何信号，只能人工核对。"单位错配"用例已改名以限定此边界，不宣称自动识别错单位。


## Phase 3 规则引擎口径（0.3.0 新增）

35. **GEO-003 v1 仅 LINE 实体**：多段线内部线段的重叠检测未实现。后续方案：把多段线
    按顶点离散为线段集合（含弧段按 GEO 弧离散容差折线化）后并入同一 STRtree 流水线，
    输出时标注来源多段线句柄与段索引；该方案列 Phase 4+ 待办，当前不偷做。
36. **NUM-001 业务主键模式**：attribute 模式下列表主键需与对象句柄建立映射——当前
    约定清单 id 直接填对象句柄；真正的"业务编号→多段线"归属映射需要属性块与面积对象
    的空间/命名关联规则，属项目侧数据治理，不在引擎内猜测。
37. **报告持久化默认在 TEMP**：正式留档必须设 CAD_CALC_SESSION_DIR（README 有说明）；
    _index.json 索引也在该根目录，清理 TEMP 会丢失跨目录找回能力（报告本体不受影响）。

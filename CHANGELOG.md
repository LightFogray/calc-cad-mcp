# Changelog

本项目按阶段交付，每阶段结束更新本文件。

## [0.3.0] — 2026-12-10 — Phase 3：规则引擎 + 8 条内置规则 + 三格式报告

- 规则引擎（rules/）：YAML/JSON 规则集，extra=forbid + 检查器注册表 + 参数模型
  执行前全量校验（RULESET_INVALID）；快照只读；单实体异常→rule_execution_error
  不中断；Issue 统一注入 scope/truncated/effective_params/fixture_version；
  disabled_rules（disabled_by_config/missing_param/unit_unknown）区分"未检查"与
  "检查通过"。
- 8 条内置规则：GEO-001 闭合（复用唯一判定）、GEO-002 几何有效（复用
  evaluate_polygon/detect_holes；候选内环强制 warning）、GEO-003 重叠线段
  （STRtree+同层分桶+五场景语义+max_pairs 显式截断）、GEO-004 碎线（默认关+
  必填阈值）、DAT-001 0 层（target 必显式）、DAT-002 必填三档空值+sensitive
  强制脱敏（masked_by_rule）、DAT-003 主键重复（空值不进统计）、NUM-001 清单
  比对（CSV/XLSX、双单位显式、截断拒绝、前置问题、缺项/多项/解析失败分列、
  每条结论含清单哈希）。
- 报告：JSON/xlsx（汇总+明细+执行参数）/md 三格式，均含 effective_params 与
  disabled_rules；持久化目录+manifest.json（文件级 sha256）+默认根 _index.json
  索引；目录优先级 显式>会话>TEMP；长路径保护。
- MCP：run_rules / export_report（顶层 status/scope/rule_set_version/issue_count/
  report_id；报告绝对路径）；CLI：validate / check / report。
- 负向验证实录：4 检查器改坏→红→还原绿（acceptance-status §七）。
- known-limitations 35-37；skill 第 11 条（涉密报告不外发）；测试 249→305 全绿。

## [0.2.3] — 2026-12-09 — A0：diagnose_context 只读坐标/上下文诊断

- **tray/ocs.py**：自实现 DXF 任意轴算法（OCS→WCS，extrusion 禁止省略），
  与 ezdxf.math.OCS 8 个法向逐一对齐（独立参照）；is_ocs_flipped / INSERT 变换
  （含负缩放镜像）/ 变换链复合（外→内存储、内→外应用）。
- **tray/diagnose_service.py + tools/diagnose.py**：MCP 工具 diagnose_context
  （path[+handle]、backend、max_block_depth=5）：document（INSUNITS/MEASUREMENT/
  LTSCALE/哈希，单位未知原样返回+警告不猜测）、space（model/paper+布局名+视口，
  运行态字段 null+警告）、entity（代理/xref/块内归属）、geometry_wcs（统一 WCS +
  210 原值 + 镜像标记）、transform_chain（嵌套/镜像/多引用警告/超深截断+局部链）、
  hints（仅基于证据，禁止"已定位原因"结论）。只读（save/saveas/write 拦截测试）。
- 测试 +24：OCS 数学（ezdxf 参照 8 法向）、旋转 30°/镜像/复合链 WCS 解析一致、
  extrusion 镜像、图纸空间、4 层嵌套截断、代理、只读、单位未知、字段完备性、
  未知句柄、COM 前置拒绝、负向元验证；**手工负向验证**：改坏 ocs_to_wcs→恒等，
  镜像测试 2 项 FAILED → 还原 25/25 PASS（实录入 acceptance-status §一A）。
- docs/offset-troubleshooting.md：偏移特征→原因→验证命令表 + ID/LIST/UCS 世界/
  INSUNITS 人工核对步骤；acceptance-status 增 A0 小节（真实天正图 BLOCKED_NO_SAMPLE）。
- 测试 225 → 249 全绿；ruff 零告警。

## [0.2.2] — 2026-12-09 — 评审修正：三方报告归档/敏感性/负向验证/状态分离

- 三方对照报告**归档入库**（docs/reports/three_way-20261209.{md,csv}）：新增逐夹具
  drawing_hash（三元组版本绑定）、arc 行离散参数三元组（sagitta/段数/理论上界）、
  绝对误差列、cad_status 列、生成时间戳；
- **BASELINE_STALE 与 NO_CAD_SAMPLE 分离**：基准在库但夹具哈希不匹配 → BASELINE_STALE
  （需重采集）；未提供基准 → NO_CAD_SAMPLE；另有 CAD_ROW_MISSING（hash 在库缺行）；
- 判定改名 **semantic_refusal** 并显式排除出数值精度门禁（门禁只统计 PASS/FAIL）；
- 含弧夹具**三档离散敏感性**（1.0/0.1/0.01mm：误差单调降、每档 ≤ 自报上界、最细档过
  1e-4、最粗档如实超阈值）+ 720 段上限行为（回报实际达到容差，不谎报）+ exact 桶/
  周长对容差不敏感对照；
- **负向验证（阴性对照）6 项**：干净矩形/小圆/开口线统计/未启用过滤/属性齐全/单位一致
  ——零误报断言；执行记录固化于 docs/acceptance-status.md §五；
- "单位错配"用例改名 test_explicit_unit_override_semantics_and_consequence 并限定
  能力边界（known-limitations 34：不可检出"一致地错"）；
- CI 实测查证：GitHub Actions 4/4 success（匿名 API，2026-12-09）；
- 测试 187 → 203 全绿（对既有文件仅有改名/增强替换，无删除断言换绿灯，diff 已审）。

## [0.2.1] — 2026-12-09 — 黄金图纸生成器 + 变异注入（替代部分真实图纸验收）

- **scripts/gen_golden_fixtures.py**：11 个黄金夹具，本机经【真实 AutoCAD 2025 COM
  序列化】生成（DWG+DXF 双格式入库，cad_serialized=true）；期望值由脚本内独立
  解析公式写入 tests/fixtures/expected/*.json（生成器不 import cad_calc）；
  无 AutoCAD 环境自动降级 ezdxf 并显式标注"未经真实 CAD 序列化验证"。
- **真实 CAD 基准入库**：scripts/baseline_autocad.py COM 只读采集 311 行
  （golden_baseline.csv，绑定 drawing_hash）；适配 2025 类型库（AddBlock→Add、
  属性小写、枚举器需动态重包装取派生属性、忙碌重试）。
- **scripts/three_way_report.py**：解析↔工具↔CAD 三方对照：7 PASS + 3
  tool_refuses_by_design（缺陷图工具拒给面积 vs CAD 给值的语义差异如实记录），
  exact 桶 0~2e-16，arc 桶 6.59e-05≤1e-4；无基准时 NO_CAD_SAMPLE 不冒充。
- **变异注入测试 ×13**：打断闭合/制造自交/重复点/单位错配/英制标记/重复块编号/
  空属性/缺属性/候选内环/含弧分桶/截断顶层 partial/闭合排除计数，全部检出断言。
- blocks.py 修正：空值/缺属性检测与 attribute_key 主键分析解耦（任何时候全面检测）。
- docs/acceptance-status.md：八类用例逐项 COVERED_BY_SYNTHETIC / BLOCKED_NO_SAMPLE；
  BLOCKED 项同步 known-limitations 30-32。
- 测试 156 → 187 全绿；ruff 零告警。

## [0.2.0] — 2026-12-09 — Phase 2：几何计算引擎 + 数值基准验收

- **geometry 纯函数引擎**（输入 DrawingSnapshot，无 IO/无 COM/无副作用）：
  - compute_polygons：独立状态码（not_closed / self_intersecting / duplicate_points /
    degenerate_single_vertex / degenerate_two_vertices / degenerate / valid）；
    面积仅 valid 输出；周长恒解析式（含弧精确）；蝴蝶结鞋带互消用 buffer(0) 甄别；
    holes_mode none/auto（纯几何包含 + 奇偶嵌套 + 逐孔扣除量 + 候选内环警告）；
    含弧面积离散近似（approx + sagitta 容差 + 段数 + 理论误差上界）。
  - compute_line_stats：解析式长度聚合（layer/linetype/color 分组）、闭合多段线默认排除
    （excluded_closed_count 回显、共用唯一闭合判定）、min_len_filter（图纸原始单位，
    threshold_unit 回显、单位未知即拒绝）。
  - count_block_references：INSERT×阵列因子、嵌套自顶向下传播（循环保护 + 深度上限 8）、
    空值两档（空串 vs 缺 ATTDEF）、主键重复清单；计数不涉量纲（unit 可 None）。
- **截断/作用域（决策点 1–6 全部落地）**：EffectiveParams 必填快照（unit/holes_mode/
  tolerance/include_closed_polylines/min_len_filter/threshold_unit/truncated/scope…）；
  PolylineStatus 改名 not_closed（无别名）；CalcResult.summary；中断→partial；
  xref 候选内环警告；误差阈值相对+绝对双轨（1e-9 / 1e-4 分桶不混用）。
- **数值基准**：scripts/baseline_autocad.py（COM 只读采集，降级人工录入）、
  baseline_template.csv、compare_baseline.py（自动比对 + 分桶阈值 + unexplained_error +
  CSV/Markdown 报告）。
- **CLI/MCP**：cadcalc compute（json/xlsx/md；xlsx 含 Params/Items 双表）；
  MCP compute_geometry / count_blocks（4/9）。
- 测试 96 → 156 全绿；ruff 零告警；README/已知限制/验收清单/Skill 同步更新。

## [0.1.1] — 2026-12-09 — Phase 1 评审修正（进入 Phase 2 前）

按外部评审意见修正，全部有测试锁定：

- **P0-1 截断污染防护**：`DrawingSnapshot.truncated` 顶层字段；新增 `CalcScope` 与
  `core/scope.py`；`CalcResult.scope` 必填 + 模型校验器拒绝构造未标 `partial=True` 的聚合条目
  （LineStats/BlockCount）；`ToolResponse.truncated` 信封顶层（不埋 warnings）；
  extract 区分 `read_truncated` / `limit_truncated`；CLI inspect 显著提示截断。
- **P1-1 作用域声明**：所有结果携带 scope（xrefs_seen、partial、note），xref 未展开即 partial。
- **P1-3 哈希绑定语义**：`DrawingSnapshot.bound_hash()`（内容级，Issue/报告绑定键）；
  Issue/CheckReport/CalcResult 增加 `file_hash`/`hash_mode` 辅助溯源；COM 几何哈希定义成文。
- **P1-2 NUM-001 降级路径**写入已知限制：组码42 优先，缺失即"计算值+标注原文并列、
  needs_manual_confirm"，绝不解析标注文字当实测值。
- **P2**：git tag `phase1`；mcp 锁定 `>=2,<3` + `requirements-lock.txt`（实测全套传递依赖）+
  GitHub Actions CI（Windows + Py3.14 + lock 安装）；"默认只读"变为可验证断言
  （tests/test_readonly.py：源文件字节/mtime/目录不变 + 保存接口被调用即失败）。
- README 注明实测版本与验证日期；文档同步更新；测试 80 → 96。

## [0.1.0] — 2026-12-08 — Phase 1

新增：
- `core/`：统一数据模型（DrawingSnapshot / EntityRecord / Issue / CalcResult / CheckReport / DiffReport / ToolResponse 等）、
  单位检测与换算（$INSUNITS：mm/cm/m；缺失或非公制一律判"未知"，不猜测）、
  文件哈希与几何哈希双轨、结构化错误码、路径检查、JSON 行日志、report_id 注册表、inspect 汇总。
- `adapters/`：适配器抽象基类与 `load_drawing()` 注册表（auto/dxf/com；.dwg 一律结构化拒绝并给出两条转换指引）；
  `DxfFileAdapter`（ezdxf + recover 模式）：支持 LINE/CIRCLE/ARC/POINT/LWPOLYLINE/POLYLINE/INSERT/TEXT/MTEXT/DIMENSION，
  不支持类型登记但附 warning（不静默丢弃），外部参照仅登记不展开，块定义与 ATTDEF 标签提取，模型/图纸空间过滤。
- CLI：`cadcalc inspect`、`cadcalc extract`、`cadcalc serve`。
- MCP：`inspect_drawing`、`extract_entities` 两个工具（薄封装，统一 ToolResponse 信封，
  工具描述注明"结果为确定性计算，不得由模型另行估算或改写数值"）。
- tests：单元测试 + 合成 DXF 夹具工厂 + `make_fixtures.py` 验收集夹具生成。
- docs：《已知限制》《真实图纸验收清单》《Skill 指令文本》。

已知限制：见 `docs/known-limitations.md`。

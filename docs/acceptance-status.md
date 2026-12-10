# 验收状态总表（真实图纸用例 → 合成覆盖 / 样本阻塞）

更新：2026-12-09（0.2.2 评审修正后）。归档报告：`docs/reports/three_way-20261209.{md,csv}`。
原则：**禁止把合成夹具结果表述为"真实图纸验收通过"**；BLOCKED 项只能因真实样本到位而解除。

## 一、原《真实图纸验收清单》八类用例状态

| # | 场景 | 状态 | 覆盖证据（合成） | 阻塞说明 |
|---|---|---|---|---|
| 1 | 中文图层名 | **COVERED_BY_SYNTHETIC** | g_chinese（真实 CAD 序列化）：图层"建筑-墙体/注释"读取与过滤测试通过 | — |
| 2 | 中文文字（TEXT/MTEXT） | **COVERED_BY_SYNTHETIC** | g_chinese：TEXT 原文与 MTEXT 换行提取逐字断言 | — |
| 3 | 属性块（含中文标签） | **COVERED_BY_SYNTHETIC** | g_attrblocks：空值/缺属性/重复主键检测 + 变异注入对照 | — |
| 4 | 外部参照 | **BLOCKED_NO_SAMPLE** | 仅 flags=4 模拟 xref（登记+警告有测试） | 真实绑定参照的 DWG 未生成/未提供；COM 生成器未实现 xref 附着 |
| 5 | 圆弧多段线 | **COVERED_BY_SYNTHETIC** | g_arcpoly：三方对照（解析/CAD 一致，工具离散 6.59e-05≤1e-4）+ 变异分桶 | — |
| 6 | 未闭合边界 | **COVERED_BY_SYNTHETIC** | g_open + 变异"打断闭合"：not_closed 检出，CAD 按闭合处理的语义差异已记录 | — |
| 7 | 自交多边形 | **COVERED_BY_SYNTHETIC** | g_bowtie + 变异"制造自交"：self_intersecting 检出（buffer(0) 甄别） | — |
| 8 | 超大图纸（≥5 万实体） | **BLOCKED_NO_SAMPLE**（部分） | g_overbudget（300 实体）覆盖预算/截断/15m 精确总长 | ≥5 万实体的真实大图未提供；截断机制有专项测试 |

## 一A、A0 坐标/上下文诊断（0.2.3 新增）

| 场景 | 状态 | 证据 |
|---|---|---|
| 旋转块内对象 WCS 换算 | **COVERED_BY_SYNTHETIC** | 解析期望一致（30° 块线段端点 1e-9） |
| 缩放+镜像块变换链 | **COVERED_BY_SYNTHETIC** | (440,520,0) 解析一致；mirror_flag/链字段完整 |
| extrusion=(0,0,-1) OCS 镜像 | **COVERED_BY_SYNTHETIC** | (−80,60,0) 解析一致；任意轴算法与 ezdxf 8 法向对齐 |
| 图纸空间对象 | **COVERED_BY_SYNTHETIC** | kind=paper + 布局名 + hint |
| 嵌套 4 层 + 深度截断 | **COVERED_BY_SYNTHETIC** | d=3 截断标记 + 局部链；d=5 全链 4 层 |
| 代理实体识别 | **COVERED_BY_SYNTHETIC** | ACAD_PROXY_ENTITY 往返识别 + hint |
| 只读承诺 | **COVERED_BY_SYNTHETIC** | save/saveas/write 拦截 + 字节/mtime/目录不变断言 |
| 负向验证 | **DONE** | 手工改坏 ocs_to_wcs→恒等：2 镜像测试 FAILED；还原后 25/25 PASS（2026-12-09 实录） |
| **真实天正建筑图诊断**（代理实体几何、真实 UCS/视口） | **BLOCKED_NO_SAMPLE** | 合成代理实体≠天正真实代理；待用户提供真实图 |
| COM 活动文档诊断（仅 handle 无 path） | **BLOCKED_NO_SAMPLE** | Phase 5 后端未落地 |

## 二、Phase 1 门禁项状态

| 门禁 | 状态 | 说明 |
|---|---|---|
| G1 git tag phase1/phase2 | DONE | |
| G2 三张真实工程图 inspect | **BLOCKED_NO_SAMPLE** | 用户决定推迟到多阶段完成后 |
| G3 R12 老图 | **BLOCKED_NO_SAMPLE** | 合成 R12 夹具（legacy_r12.dxf）通过，真实老图未提供 |
| G4 truncated 顶层可见 | DONE | 有测试锁定 |
| G5 AI 客户端挂载截图 | **BLOCKED_NO_SAMPLE** | 待用户操作 |
| G6 README 实测版本 | DONE | mcp 2.3.0 / ezdxf 1.4.5 / shapely 2.2.0（2026-12-09） |

## 三、三方对照快照（2026-12-09，真实 AutoCAD 2025 序列化 + COM 基准）

夹具 11 个全部经真实 CAD 序列化（cad_serialized=true）；COM 只读采集基准 311 行入库
（tests/fixtures/golden_baseline.csv，绑定 drawing_hash）。

| 夹具 | 桶 | 解析 | 工具 | CAD | rel(工具/解析) | 判定 |
|---|---|---|---|---|---|---|
| g_rect / g_lshape / g_hole×2 / g_circle | exact | ✓ | ✓ | ✓ | 0 ~ 2.06e-16 | PASS |
| g_arcpoly | arc | 0.0628318531 | 0.062827713 | 0.0628318531 | 6.59e-05 | PASS |
| g_overbudget 总长 | exact | 15 m | 15 m | 15 m | 0 | PASS |
| g_open / g_bowtie / g_duppts | defect | —（拒绝） | —（拒绝） | CAD 给值* | — | tool_refuses_by_design |

\* AutoCAD 原生 AREA 对开口多段线按闭合处理、对自交给两瓣绝对值和——与本项目
"未闭合/自交不得输出面积"的硬约束是**语义差异**，非数值错误，如实记录。

复现命令：
```bash
python scripts/gen_golden_fixtures.py --backend auto --dwg-dir tests/fixtures/golden_dwg
python scripts/baseline_autocad.py tests/fixtures/golden/*.dxf --out tests/fixtures/golden_baseline.csv
python scripts/three_way_report.py
```
注意：重新生成夹具会改变 drawing_hash，需同步重采集基准，否则 CAD 列将显示 NO_CAD_SAMPLE。

## 四、解除 BLOCKED 所需

- 用户提供：真实绑定 xref 的图纸 1 张（#4）、≥5 万实体大图 1 张（#8）、R12 老图 1 张（G3）、
  任意真实工程图 3 张（G2）、AI 客户端挂载截图（G5）。

## 五、执行记录（变异注入：正向检出 13 + 负向验证 6）

实测于 2026-12-09（Python 3.14.5 / Windows / pytest，`19 passed in 1.10s`）：

正向检出（注入缺陷 → 读取路径 → 断言检出）：
- test_mutate_break_closure / test_mutate_make_self_intersect / test_mutate_duplicate_vertex —— 打断闭合 / 交换顶点自交 / 插重复点：`not_closed` / `self_intersecting` / `duplicate_points`
- test_explicit_unit_override_semantics_and_consequence —— 显式单位覆盖语义（原名"单位错配"，已改名限定能力边界：不宣称自动识别错单位）
- test_mutate_imperial_header_flagged —— $INSUNITS=2 → 单位未知 + UNIT_UNKNOWN 拒算
- test_mutate_arc_enters_approx_bucket —— 注弧必入含弧桶（去弧即回 exact 桶）
- test_mutate_duplicate_block_number / test_mutate_empty_attribute / test_mutate_missing_attribute —— 重复主键 / 空值 / 缺属性清单
- test_mutate_add_inner_ring_triggers_candidate_warning —— 候选内环警告（holes_mode=none）
- test_mutate_truncation_top_level_and_partial —— 截断：信封顶层 truncated + 聚合 partial
- test_mutate_closed_polyline_exclusion_counted —— 闭合线排除计数 + 共用判定
- test_clean_graph_has_no_defects —— 干净块对照（零误报）

负向验证（阴性对照 ≥4 项，未注入缺陷的正确图形不得被误报）：
- test_negative_clean_rect_no_defects_no_warnings —— 干净矩形：valid / defects 空 / 零警告
- test_negative_small_circle_still_valid —— r=0.5mm 小圆：valid，不误判退化
- test_negative_open_polyline_normal_in_line_stats —— 开口多段线在线统计中是正常对象
- test_negative_min_len_disabled_filters_nothing —— 未启用 min_len 时零过滤
- test_negative_clean_block_attrs_no_findings —— 属性齐全：空值/缺属性/重复全空
- test_negative_matching_explicit_unit_no_mismatch_warning —— 显式单位一致：无"不一致"警告

含弧离散敏感性（三档 + 上限，详见 tests/test_discretization_sensitivity.py）：
容差 1.0 / 0.1 / 0.01 mm 下误差单调下降（√tol 规律）且每档 ≤ 自报理论上界；
最细档 rel≤1e-4、最粗档如实超阈值；极小容差触发 720 段上限时回报**实际达到**的容差（不谎报）；
exact 桶与周长对容差不敏感（对照）。

## 六、门禁语义（0.2.2 固化）

- 数值精度门禁只统计 PASS / FAIL；**semantic_refusal 不参与门禁**（语义差异留痕）；
- cad_status 与判定分列：ok / BASELINE_STALE（基准在库但夹具哈希不匹配，需重采集）/
  NO_CAD_SAMPLE（未提供基准文件）/ CAD_ROW_MISSING；
- CI：GitHub Actions `ci` 工作流，4/4 次 run success（含 9a58b8a，2026-12-09 查证）。


## 七、Phase 3 规则引擎（0.3.0，2026-12-10）

| 项 | 状态 | 证据 |
|---|---|---|
| 规则配置校验（未知字段/检查器/参数/必填） | **COVERED_BY_SYNTHETIC** | test_rules_schema 8 例 |
| GEO-001/002 闭合与几何有效 | **COVERED_BY_SYNTHETIC** | 黄金夹具命中/不命中/边界 14 例 |
| GEO-003 重叠线段五场景+决策点语义 | **COVERED_BY_SYNTHETIC** | 17 例（含 4000 线 STRtree 规模冒烟） |
| GEO-004 碎线（默认关/必填阈值/单位拒绝） | **COVERED_BY_SYNTHETIC** | enabled=false 记 disabled_by_config |
| DAT-001/002/003 | **COVERED_BY_SYNTHETIC** | 三档空值/脱敏优先级/主键重复 13 例 |
| NUM-001 清单比对（12 场景） | **COVERED_BY_SYNTHETIC** | 截断拒绝/前置问题/解析失败/GBK 回退等 |
| 三格式报告（effective_params+disabled_rules 必含） | **COVERED_BY_SYNTHETIC** | 12 例 |
| **真实天正图上的 8 条规则命中率** | **BLOCKED_NO_SAMPLE** | 合成夹具≠真实工程图规则调参 |
| 项目规则集（真实图层名/阈值）标定 | **BLOCKED_NO_SAMPLE** | builtin 为示例 target，需项目侧配置 |

### 负向验证实录（改坏检查器 → 目标测试红 → 还原绿，2026-12-10）

| 改坏对象 | 变红测试（摘要） | 还原后 |
|---|---|---|
| check_polyline_closed→[] | test_geo001 系列多个 FAILED（含绑定字段 IndexError） | 14/14 PASS |
| check_polygon_validity→[] | test_geo002_candidate_holes_force_warning FAILED | 14/14 PASS |
| check_attrib_required→[] | test_dat002_sensitive_forces_masking FAILED（assert []） | 13/13 PASS |
| check_manifest_area→[] | test_pass_and_exceeded_and_missing FAILED | 1/1 PASS |

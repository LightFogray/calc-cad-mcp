# 验收状态总表（真实图纸用例 → 合成覆盖 / 样本阻塞）

更新：2026-12-09（黄金图纸生成器 + 变异注入任务完成时）。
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

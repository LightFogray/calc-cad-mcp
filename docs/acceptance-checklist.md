# 真实图纸验收清单

用途：Phase 1 的合成夹具已覆盖结构正确性；本清单用于**真实工程图**到位后的验收。
合成版夹具见 `tests/fixtures/`（`tests/make_fixtures.py` 生成），与下表一一对应。

## 〇、Phase 1 验收门禁（放行 Phase 2 数值验收的前提）

| # | 门禁项 | 状态 |
|---|---|---|
| G1 | git init + tag `phase1` | ✅ 已完成（tag 锚定 Phase 1 提交） |
| G2 | 3 张真实工程图跑 inspect：中文图层/文字无乱码、单位正确识别或正确拒绝、实体数与 CAD 一致 | ⬜ 待真实图纸 |
| G3 | R12 老图单独验证：警告可见且不影响后续 | ⬜ 待真实图纸 |
| G4 | truncated 字段在 MCP 返回顶层可见 | ✅ 已实现并有测试锁定 |
| G5 | AI 客户端真实挂载一次，调用 inspect_drawing 并截图留档 | ⬜ 待用户操作 |
| G6 | README 注明 mcp / ezdxf 实测版本号 | ✅ mcp 2.3.0 / ezdxf 1.4.5（2026-12-09） |

**G2 未过之前，Phase 2 的数值验收不具备意义**（对照基准本身未校准）。

## 〇.5、数值基准自动化（P0-2，Phase 2 交付物设计，此处冻结方案）

人工填表不可回归。Phase 2 将交付 `benchmarks/autocad_baseline.py`（COM 驱动）：

1. 对同一批夹具 + 真实图在 AutoCAD 中调用原生查询（AREA / MEASUREGEOM / DIST / LIST），
   按句柄导出 CSV 基准（`benchmarks/baseline-<drawing_hash[:8]>.csv`）；
2. `compute_geometry` 结果与 CSV 自动比对，输出逐对象相对误差表；
3. 阈值分档，**不混用**：
   - 纯直线段多段线（无弧）：相对误差 < 1e-9（接近机器精度）；
   - 含弧边界：单独阈值，随结果输出 `discretization_tolerance` 与理论误差上界
     （弦线近似误差公式），禁止与纯多段线共用指标；
4. 基准 CSV 入库（绑定 drawing_hash），CI 可重复执行（COM 部分在装有 AutoCAD 的
   本机跑，产出 CSV 后 CI 只做比对）。

## 一、必备用例（各至少 1 例真实图纸）

| # | 场景 | 合成夹具 | 真实图纸文件 | 验收要点 |
|---|------|----------|--------------|----------|
| 1 | 中文图层名 | chinese_content.dxf | ____ | 图层名无乱码；过滤 `--layer 中文层名` 生效 |
| 2 | 中文文字（TEXT/MTEXT） | chinese_content.dxf | ____ | 文字内容完整；MTEXT 换行为 \n |
| 3 | 属性块（含中文标签） | attribute_blocks.dxf | ____ | ATTRIB 值（含空串）原样保留 |
| 4 | 外部参照 | —（合成夹具以 flags=4 模拟） | ____ | xref 登记且出现"未展开"警告 |
| 5 | 圆弧多段线 | arcs_polyline.dxf | ____ | bulge 保留；Phase 2 面积离散误差 ≤ 声明容差 |
| 6 | 未闭合边界 | open_and_degenerate.dxf | ____ | closed=false；Phase 2 不得给出面积 |
| 7 | 自交多边形 | open_and_degenerate.dxf | ____ | Phase 2 状态=self_intersecting |
| 8 | 超大图纸（≥5 万实体） | large_drawing.dxf（3000） | ____ | 读取时长可接受；无截断（或截断有告警） |

## 二、数值验收方法（Phase 2 起）

1. 在 AutoCAD 中用原生查询命令获取基准值：
   - 面积：`AREA` 命令（对象模式选闭合多段线）或 `LIST`；
   - 长度：`LIST` / `MEASUREGEOM`（距离）或 `LENGTHEN`（总量）；
2. 用本服务计算同一对象（凭 handle 定位），记录：

| 对象 handle | 类型 | AutoCAD 值 | 本服务值 | 相对误差 | 是否在容差内 |
|---|---|---|---|---|---|
| ____ | ____ | ____ | ____ | ____ | ____ |

3. 容差约定：直线段对象相对误差应 < 1e-9（纯浮点求和）；**圆弧多段线为离散近似**，
   相对误差 = 离散化容差的函数，须在 Phase 2 结果的 `discretization_tolerance` 字段下单独说明，
   不得为通过验收而放大容差。
4. 单位换算链（图纸单位 → m / m²）需在报告中保留来源单位与 unit_source。

## 三、执行记录

| 日期 | 图纸 | 版本/哈希前 8 位 | 执行人 | 结论 |
|---|---|---|---|---|
| ____ | ____ | ____ | ____ | ____ |

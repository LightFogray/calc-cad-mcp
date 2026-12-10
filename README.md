# cad-calc-mcp

只读优先的 **CAD 图纸计算与检查** MCP 服务。与现有 AutoCAD 控制 MCP（U-C4N/Autocad-MCP）并存、由同一
AI 客户端同时挂载：控制端负责"画"，本服务负责"算与查"。

## 核心原则（不可妥协）

1. **所有几何、面积、长度、数量、拓扑结果由确定性代码计算**，禁止大模型估算、改写或心算。
2. **默认只读**：不保存、不覆盖、不联网；任何修改能力与只读能力物理隔离且默认关闭。
3. **可定位、可复现、可追溯**：每条结论附句柄（handle）与坐标，并绑定 `drawing_hash`。
4. **单位缺失必须显式处理**：`$INSUNITS` 缺失或非公制（mm/cm/m）时单位为"未知"，计算报
   `UNIT_UNKNOWN`，绝不默认猜毫米。
5. **DWG 不直接解析**：返回结构化错误 + 两条转换指引（AutoCAD 另存 DXF / ODA File Converter）。

## 安装（Windows，Python ≥3.10）

```bash
cd D:\mycode\cad-calc-mcp
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

复现**实测锁定版本**（推荐，CI 同款）：`pip install -r requirements-lock.txt && pip install --no-deps -e .`

**实测版本声明（2026-12-09，Windows / Python 3.14.5）**：`mcp 2.3.0`、`ezdxf 1.4.5`、
`pydantic 2.14.4`、`typer 0.29.3`、`shapely 2.2.0`、`openpyxl 3.1.5`。MCP 集成仅在
mcp 2.x 上验证（lock 文件锁定）；源码中的 1.x 兼容导入分支未经测试，不在支持范围内。
此为实测结论与日期，非通用承诺。

COM 在线后端（Phase 5）依赖按需安装：`pip install -e ".[com]"`。

## CLI（与 MCP 工具共用同一服务层，可入 CI 批量跑）

```bash
.venv\Scripts\cadcalc inspect tests/fixtures/chinese_content.dxf          # 人类可读概览
.venv\Scripts\cadcalc inspect 图纸.dxf --json                             # 机器可读 JSON
.venv\Scripts\cadcalc extract 图纸.dxf --layer 墙线                       # 按图层提取实体（JSON）
.venv\Scripts\cadcalc extract 图纸.dxf --type INSERT --format csv --out e.csv
.venv\Scripts\cadcalc inspect 图纸.dwg                                    # → 结构化拒绝 + 转换指引（退出码 2）
# Phase 2：确定性计算
.venv\Scripts\cadcalc compute 图纸.dxf --mode area [--layer 墙线 --holes-mode auto --tolerance 0.01]
.venv\Scripts\cadcalc compute 图纸.dxf --mode length [--group-by layer --min-len 0.5]
.venv\Scripts\cadcalc compute 图纸.dxf --mode blocks [--attribute-key 编号]
.venv\Scripts\cadcalc compute 图纸.dxf --mode area --format xlsx --out 报告.xlsx   # Params/Items 双表
.venv\Scripts\cadcalc compute 图纸.dxf --mode length --format md --out 摘要.md
```

`inspect` 文本输出示例（真实运行结果节选）：

```
图纸      : D:\mycode\cad-calc-mcp\tests\fixtures\chinese_content.dxf (dxf)
drawing_hash : c88971ef80bcc3e17d7b5946961e4b4dcc23a1c59ebb32e3975ac724a060eb04 [file_content]
geometry_hash: 343b2a75a97ae330af6b26ff1872b4780fa87e9958b0d75c9d36d23f5fc0fb1
单位      : mm（来源: header_insunits）
图层      : 5 个
实体      : 共 4 个
    INSERT       1
    LWPOLYLINE   1
块定义    : 4 个
    门                    实体 1 个; 属性标签: 编号,宽度
读取器    : cad-calc/0.1.0; ezdxf/1.4.5   时间: 2026-12-08T08:44:52.530+00:00
警告 (0):
```

单位未知时的表现（真实运行结果）：

```
单位      : 未知 —— 计算前必须显式提供 --unit（本服务不猜测单位）
```

## 挂载到 AI 客户端（stdio，本机管道，不走网络端口）

在客户端 MCP 配置（如 `claude_desktop_config.json` / `.mcp.json`）中添加：

```json
{
  "mcpServers": {
    "cad-calc": {
      "command": "D:\\mycode\\cad-calc-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-m", "cad_calc.mcp_server"]
    }
  }
}
```

等价命令：`.venv\Scripts\cadcalc serve` 或 `.venv\Scripts\cadcalc-mcp.exe`。

## 黄金图纸 + 变异注入（0.2.1：不依赖真实图纸的可回归验收）

```bash
# 生成（优先真实 AutoCAD COM 序列化；无 AutoCAD 自动降级 ezdxf 并显式标注）
.venv\Scripts\python scripts\gen_golden_fixtures.py --backend auto --dwg-dir tests\fixtures\golden_dwg
# 采集真实 CAD 基准（只读；绑定 drawing_hash 入库）
.venv\Scripts\python scripts\baseline_autocad.py tests\fixtures\golden\*.dxf --out tests\fixtures\golden_baseline.csv
# 三方对照：解析解 ↔ compute_geometry ↔ AutoCAD
.venv\Scripts\python scripts\three_way_report.py
```

- 期望值由生成器内**独立解析公式**写入 `tests/fixtures/expected/*.json`（生成器不 import cad_calc）；
- 本机批次 11 个夹具全部经**真实 AutoCAD 2025 序列化**（DWG+DXF 入库），COM 基准 311 行；
- 三方对照：exact 桶 0~2.06e-16，arc 桶 6.59e-05（≤1e-4）；缺陷图形（未闭合/自交/重复点）
  工具按设计拒绝给面积，CAD 原生会给值——语义差异记 `tool_refuses_by_design`，不冒充数值一致；
- 变异注入测试 13 项：对已知正确的图注入缺陷（打断闭合/自交/重复点/单位错配/重复编号/
  空属性/缺属性/内环/弧分桶/截断/闭合排除），全部断言检出；
- 验收状态逐项见 `docs/acceptance-status.md`（COVERED_BY_SYNTHETIC / BLOCKED_NO_SAMPLE，
  合成结果**不表述为**"真实图纸验收通过"）。

## 数值基准（Phase 2 起，双模式）

数值正确性不靠口头保证：`compute` 结果与 **AutoCAD 原生查询**自动比对。

**模式 A · COM 自动采集**（本机装有 AutoCAD，`pip install -e ".[com]"`）：

```bash
.venv\Scripts\python scripts\baseline_autocad.py 图纸.dxf --out baseline.csv
.venv\Scripts\python scripts\compare_baseline.py baseline.csv --dxf 图纸.dxf --out cmp.csv --md cmp.md
```

COM 全程只读（ReadOnly 打开、`Close(False)` 不保存），按句柄导出原生
`Area / Length / ArcLength / Circumference`。

**模式 B · 人工录入降级**（无 AutoCAD / 无 pywin32 时）：复制 `scripts\baseline_template.csv`，
在 CAD 中用 `AREA` / `LIST` / `MEASUREGEOM` 查询后填表（列结构与 COM 模式完全一致），
再运行同一条 `compare_baseline.py`。COM 缺失时采集脚本输出结构化指引（退出码 3）。

**阈值分桶（不混用）**：纯直线/解析 exact 桶相对误差 ≤1e-9；含弧面积 arc 桶 ≤1e-4
（另有 |Δ|≤1e-9 绝对兜底），成组输出 sagitta 容差、离散段数、理论误差上界、实测相对误差；
实测误差超过自报上界 → `unexplained_error`（离散解释不了，疑似真 bug）。退出码 0/1 即判定。

## MCP 工具（Phase 1–3 已实现 7/9，命名固定，不扩充绘图类工具）

每个工具的返回都走统一信封：`{ok, data, drawing_hash, truncated, warnings}` 或
`{ok:false, error:{code, message, remediation, context}}`——错误必为结构化错误码，绝无裸异常文本。
**`truncated` 位于信封顶层**（读取截断或返回条数截断任一发生即为 true），绝不埋在 warnings 里。
**工具描述已声明：结果为确定性计算，不得由模型另行估算或改写数值。**

> 结论完整性约定：快照被截断（实体预算）或存在未展开外部参照时，Phase 2 起的所有聚合结果
> 必须携带 `scope.partial=true`，报告禁止输出"总面积/总长度/总数"类全称结论
> （模型层校验器强制，见 `docs/known-limitations.md` 第 20/21 条）。

### `inspect_drawing(path, backend="auto")`

正确调用（AI 客户端视角）：

```json
{"name": "inspect_drawing", "arguments": {"path": "D:/图纸/一层平面.dxf"}}
```

返回示例（真实结构，数值节选自实际运行）：

```json
{
  "ok": true,
  "data": {
    "source_path": "D:/图纸/一层平面.dxf",
    "drawing_hash": "c88971ef80bc…60eb04",
    "hash_mode": "file_content",
    "geometry_hash": "343b2a75a97a…fc0fb1",
    "unit": "mm",
    "unit_source": "header_insunits",
    "layer_count": 5,
    "entity_count_by_type": {"INSERT": 1, "LWPOLYLINE": 1, "MTEXT": 1, "TEXT": 1},
    "block_definitions": [{"name": "门", "entity_count": 1, "attribute_tags": ["编号", "宽度"]}],
    "warnings": []
  },
  "drawing_hash": "c88971ef80bc…60eb04",
  "warnings": []
}
```

DWG 输入的返回示例：

```json
{
  "ok": false,
  "error": {
    "code": "UNSUPPORTED_FORMAT",
    "message": "不支持的输入格式：D:/图纸/一层平面.dwg",
    "remediation": "ezdxf 不是 DWG 转换器，无法解析 DWG。两条路径任选其一：(a) 在 AutoCAD 中打开该文件，另存为/导出为 DXF 后重试…(b) 用外部转换器（如 ODA File Converter）转换为 DXF，并记录转换器版本以便追溯。"
  }
}
```

### `compute_geometry(path, layer?, mode="polygons", unit?, tolerance=0.01, backend="auto", holes_mode="none", ...)`

正确调用：

```json
{"name": "compute_geometry",
 "arguments": {"path": "D:/图纸/一层平面.dxf", "mode": "area", "tolerance": 0.01}}
```

返回示例（真实运行节选，chinese_content.dxf 墙体 6000×3000mm）：

```json
{
  "ok": true,
  "data": {
    "mode": "polygons", "unit": "mm", "unit_source": "header_insunits",
    "report_id": "rpt-992dfef6f435",
    "items": [{"kind": "polygon", "handle": "8c", "layer": "建筑-墙体",
               "status": "valid", "area_m2": 18.0, "perimeter_m": 18.0,
               "approx": false, "defects": []}],
    "summary": {"holes_mode": "none", "candidate_holes_detected": 0, "holes_deducted": 0},
    "scope": {"model_space_only": true, "xrefs_included": false, "partial": false},
    "effective_params": {"unit": "mm", "tolerance": 0.01, "holes_mode": "none",
                          "truncated": false}
  },
  "drawing_hash": "343b2a75a97a…fc0fb1",
  "truncated": false,
  "warnings": []
}
```

未闭合多段线返回 `"status": "not_closed", "area_m2": null`——**绝不自动连接首尾**。
含弧面积为离散近似：`"approx": true, "approx_tolerance": 0.01,
"approx_segments": 249, "approx_area_error_bound_m2": 1.04e-05`，引用时必须原样转述。
单位未知时传 `unit`（mm/cm/m），否则返回 `UNIT_UNKNOWN`；`min_len_filter` 单位为图纸
原始单位，**不做任何单位换算**。

### `count_blocks(path, block_name?, attribute_key?, backend="auto", expand_nested=true)`

正确调用：

```json
{"name": "count_blocks",
 "arguments": {"path": "D:/图纸/属性块测试.dxf", "attribute_key": "编号"}}
```

返回示例（真实运行节选）：阀门 `reference_count: 4`、空编号句柄 1 个、
`duplicate_keys: {"V-001": ["90", "92", ...]}`（重复主键 ×2）；`nested_instance_count`
单列嵌套展开贡献；循环引用/超深度会产生 warnings 而非静默。计数不涉及长度单位，
图纸单位未知也可用。

### `extract_entities(path, layer?, entity_type?, block_name?, backend="auto", space="model", has_attributes?, limit=500)`

正确调用：

```json
{"name": "extract_entities",
 "arguments": {"path": "D:/图纸/属性块测试.dxf", "entity_type": ["INSERT"]}}
```

返回示例（真实结构节选；注意 `attributes.编号` 的空串与重复值被原样保留）：

```json
{
  "ok": true,
  "data": {
    "entity_count": 4, "returned": 4, "truncated": false,
    "unit": "mm", "unit_source": "header_insunits",
    "entities": [
      {"handle": "90", "entity_type": "INSERT", "layer": "0", "color": 256,
       "geometry": {"kind": "insert", "name": "阀门", "insert_point": {"x": 0.0, "y": 0.0, "z": 0.0},
                    "rotation_deg": 0.0, "scale": {"x": 1.0, "y": 1.0, "z": 1.0}},
       "attributes": {"编号": "V-001", "口径": "DN100"}, "warnings": []}
    ]
  },
  "drawing_hash": "265b7a85ac35…be5bcd6",
  "warnings": []
}
```

## 环境变量

见 `.env.example`：日志目录（JSON 行，默认 `%TEMP%\cad-calc-mcp\logs\`，绝不写 stdout 以保护
MCP stdio 通道）、报告会话持久化目录、实体数上限（`CAD_CALC_MAX_ENTITIES`，默认 200000，超出截断
并告警）、输出根目录白名单、`CAD_CALC_COM_ENABLED` / `CAD_CALC_FIX_APPLY_ENABLED` 总开关（默认 0）。

## 目录结构

```
src/cad_calc/
├── core/       数据模型(pydantic) / 单位 / 哈希 / 错误码 / 路径 / JSON日志 / 注册表 / 汇总
├── adapters/   base(注册表 load_drawing) + dxf_adapter(ezdxf, 只读)
├── tools/      MCP 工具薄封装（仅校验→调用→序列化；业务逻辑零残留）
├── cli.py      cadcalc inspect|extract|serve（后续: compute|check|diff|report）
└── mcp_server.py  stdio 入口（兼容 mcp SDK 1.x FastMCP 与 2.x MCPServer）
rulesets/       内置规则 YAML（Phase 3）
tests/          单元测试 + 合成 DXF 夹具（make_fixtures.py 生成验收集）
docs/           已知限制 / 真实图纸验收清单 / Skill 指令文本
```

## 开发

```bash
.venv\Scripts\python -m pytest tests            # 80 个用例，全离线合成夹具
.venv\Scripts\python -m ruff check src tests
.venv\Scripts\python tests\make_fixtures.py     # 重新生成 tests/fixtures/*.dxf
```

### `run_rules(path, rule_set=None, params=None, backend="auto")`（Phase 3）

正确调用：

```json
{"name": "run_rules",
 "arguments": {"path": "D:/图纸/一层平面.dxf", "rule_set": null,
               "params": {"NUM-001": {"manifest_path": "D:/清单/面积.csv"}}}}
```

返回示例（真实结构节选；顶层含 status/drawing_hash/truncated/scope/
rule_set_version/issue_count/report_id，报告绝对路径在 data 内）：

```json
{
  "ok": true,
  "status": "completed",
  "drawing_hash": "47f0814a64e5…ba9c70bf7",
  "truncated": false,
  "scope": {"model_space_only": true, "xrefs_included": false, "partial": false},
  "rule_set_version": "builtin-1.0.0",
  "issue_count": 4,
  "report_id": "chk-fe18cb88c439",
  "data": {
    "by_severity": {"error": 2, "warning": 2},
    "disabled_rules": [{"rule_id": "GEO-004", "reason": "disabled_by_config"}],
    "report_files": ["C:/…/chk-fe18cb88c439/check-chk-fe18cb88c439.xlsx", "…"],
    "manifest": "C:/…/chk-fe18cb88c439/manifest.json"
  }
}
```

### `export_report(report_id, out_dir=None, formats=["json","xlsx","md"])`（Phase 3）

```json
{"name": "export_report", "arguments": {"report_id": "chk-fe18cb88c439",
                                        "formats": ["md"]}}
```

返回 `{"ok": true, "report_id": "chk-…", "files": ["绝对路径.md"], …}`。
报告目录优先级：显式 out_dir > CAD_CALC_SESSION_DIR > TEMP（TEMP 会被系统清理，
正式留档设 CAD_CALC_SESSION_DIR；每份报告含 manifest.json 文件级哈希）。
CLI 等价：`cadcalc check 图纸.dxf --rules builtin --out D:\报告` →
`cadcalc report <report_id> --formats xlsx`。

## 路线图（严格分阶段）

| 阶段 | 内容 | 状态 |
|---|---|---|
| P1 | 数据模型 + DXF 适配器 + inspect/extract + CLI + 测试 | ✅ |
| P2 | geometry 引擎（多边形/线统计/块计数）+ 数值基准（COM/人工双模式） | ✅ 本次交付 |
| P3 | 规则引擎（YAML，8 条内置规则）+ 三格式报告 | ✅ 本次交付 |
| P4 | diff 快照比对 + distance_check | ⬜ |
| P5 | ComAdapter 只读快照（句柄回传控制端高亮） | ⬜ |
| P6 | propose_fix（仅生成建议，不执行） | ⬜ |

## 预留接口设计：规范条文 → 规则参数（本期不实现 RAG）

规则引擎（Phase 3）的规则以 YAML 声明，字段含 `rule_id / target / checks / params / severity /
reference`。**预留的"规范条文 → 规则参数"映射接口**设计如下（仅在本文档约定，本期不实现）：

```
规范文档 ──(人工/未来RAG)──▶ 参数映射表 ──▶ 规则集 YAML
                              │
                              ├─ clause_id: 规范条文编号（如 GB50016-2014 表 5.5.2）
                              ├─ rule_id:   对应内置规则（如 GEO-001）
                              └─ params:    从条文提取的数值参数（阈值/容差/单位）
```

- 映射表本身是受版本控制的 YAML（含条文原文摘录、出处页码、提取人/时间），保证可追溯；
- 未来接 RAG 只做"条文检索与参数预填"，**数值进入规则集前必须人工确认**，且规则执行仍是确定性代码；
- 该接口刻意不放在模型推理路径上：模型不直接决定任何阈值。

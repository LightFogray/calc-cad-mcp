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
`pydantic 2.14.4`、`typer 0.29.3`。MCP 集成仅在 mcp 2.x 上验证（lock 文件锁定）；
源码中的 1.x 兼容导入分支未经测试，不在支持范围内。此为实测结论与日期，非通用承诺。

COM 在线后端（Phase 5）依赖按需安装：`pip install -e ".[com]"`。

## CLI（与 MCP 工具共用同一服务层，可入 CI 批量跑）

```bash
.venv\Scripts\cadcalc inspect tests/fixtures/chinese_content.dxf          # 人类可读概览
.venv\Scripts\cadcalc inspect 图纸.dxf --json                             # 机器可读 JSON
.venv\Scripts\cadcalc extract 图纸.dxf --layer 墙线                       # 按图层提取实体（JSON）
.venv\Scripts\cadcalc extract 图纸.dxf --type INSERT --format csv --out e.csv
.venv\Scripts\cadcalc inspect 图纸.dwg                                    # → 结构化拒绝 + 转换指引（退出码 2）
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

## MCP 工具（Phase 1 已实现 2/9，命名固定，不扩充绘图类工具）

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

## 路线图（严格分阶段）

| 阶段 | 内容 | 状态 |
|---|---|---|
| P1 | 数据模型 + DXF 适配器 + inspect/extract + CLI + 测试 | ✅ 本次交付 |
| P2 | geometry 引擎（多边形/线统计/块计数/文本表格）+ 数值验收 | ⬜ |
| P3 | 规则引擎（YAML，8 条内置规则）+ Excel/Markdown 报告 | ⬜ |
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

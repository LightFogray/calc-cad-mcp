# Changelog

本项目按阶段交付，每阶段结束更新本文件。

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

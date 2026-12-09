# Changelog

本项目按阶段交付，每阶段结束更新本文件。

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

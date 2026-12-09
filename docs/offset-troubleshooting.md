# 图纸偏移排查指南（diagnose_context 配套）

适用场景：基于既有建筑图画桥架/设备连线时，**已提供句柄和位置，绘制结果仍偏移**。
本服务只做只读诊断；结论必须落到下面表格中的可验证特征，禁止"已定位原因"式断言。

## 一、快速使用

```bash
.venv\Scripts\cadcalc serve    # 或客户端直接挂载 cadcalc-mcp
# MCP 调用：
#   diagnose_context(path="D:/图/一层.dxf", handle="1A2B")
#   diagnose_context(path="...", handle="...", max_block_depth=8)
```

返回六段：`document / space / entity / geometry_wcs / transform_chain / hints`。
所有坐标统一 **WCS**（`geometry_wcs.coordinate_system=="WCS"`），未知字段为 null 并进 warnings。

## 二、偏移特征 → 可能原因 → 验证命令

| # | 偏移特征 | diagnose 证据字段 | 可能原因 | CAD 人工核对 |
|---|---|---|---|---|
| 1 | 整体平移一个固定量 | `space.kind=="paper"` + hint"图纸空间" | 对象在图纸空间（布局），坐标体系与模型空间不同 | `LIST` 看实体；状态栏确认当前布局 |
| 2 | 镜像/翻向 | `geometry_wcs.is_ocs_flipped==true`、`ocs_extrusion=(0,0,-1)` | OCS 法向负 Z，坐标需经任意轴变换 | `LIST` 查看 extrusion direction |
| 3 | 绕某点旋转了一个角度 | `transform_chain[].rotation≠0` + hint"旋转 X°" | 块参照带旋转，局部坐标未换算 | `LIST` 块参照 Rotation |
| 4 | 位置对但尺寸/方向不对 | `transform_chain[].xscale/yscale≠1`、`mirror_flag` | 块缩放/负缩放镜像 | `LIST` 看 X/Y scale |
| 5 | 偏移随插入点成比例变化 | 同 4 | 坐标在块内，未乘缩放 | `ID` 目标位置 vs 块内坐标 |
| 6 | 找得到句柄但画不到该处 | `entity.is_in_block_definition==true` 且 `transform_chain` 为空/多条 | 对象只在块定义内，位置取决于具体 INSERT | `INSERT` 对象数量核对 |
| 7 | 句柄定位到别的文档 | `entity.is_in_xref==true` + hint | 对象在外部参照内，句柄不属于主文档 | 外部参照管理器（XREF） |
| 8 | 数值对但单位差 10/100/1000 倍 | `document.insunits` 为 0/null + hint"单位不一致风险" | INSUNITS 与调用方假设单位不一致 | `UNITS` 命令 / 头变量核对 |
| 9 | 对象"看不见"或几何为空 | `entity.is_proxy_entity==true` | 代理实体（天正等第三方），几何可能不可读 | `LIST` 显示 Proxy |
| 10 | 深层块内对象坐标不准 | `chain_truncated==true` | 嵌套深度超 max_block_depth | 提高 max_block_depth 重试 |

## 三、人工核对标准步骤（不依赖本服务）

1. **ID**：点取目标位置，读命令行坐标（注意当前 UCS）；
2. **UCS 世界**：输入 `UCS` → `W`（世界），再 `ID` 复测——两值不同即 UCS 偏移来源；
3. **LIST**：选中对象看 Layer / 空间 / 块名 / Rotation / Scale / Extrusion；
4. **INSUNITS 核对**：`UNITS` 命令或 DXF 头变量 `$INSUNITS`（4=mm 5=cm 6=m；0/缺失=未知，
   本服务不猜测，需人工确认）；
5. **跨文档确认**：对象若在 xref 内，在主文档按句柄查不到——到源文件中查。

## 四、能力边界（如实声明）

- 视口的 custom_scale / annotation_scale 属编辑器运行态，DXF 文件层不可得 → null + 警告；
- 仅凭 handle（无 path）定位需要 COM 后端（Phase 5）；
- 代理实体只标记类型与风险提示，不解析其几何；
- xref 不展开，只声明；
- hints 是**基于证据的可能性清单**，不是结论——最终原因须按上表第三节的 CAD 命令人工确认。

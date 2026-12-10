"""cad_calc/mcp_server.py — MCP 服务入口（stdio 传输）。

只注册 spec 固定命名的工具，不扩充绘图类工具。
运行：cadcalc serve 或 cadcalc-mcp 或 python -m cad_calc.mcp_server
"""

from __future__ import annotations

from .tools import compute as compute_tools
from .tools import diagnose as diagnose_tools
from .tools import inspect as inspect_tools
from .tools import rules as rules_tools

INSTRUCTIONS = (
    "cad-calc-mcp：只读优先的 CAD 图纸计算与检查服务。"
    "所有几何、面积、长度、数量结果均由确定性代码计算，模型不得估算或改写数值；"
    "单位未知时必须报错而不是猜测；未闭合多段线不得自动连接后计算面积；"
    "报告与问题清单必须附句柄与坐标。DWG 不直接解析（返回结构化转换指引）。"
)


def build_server():
    """构建 MCP 服务实例。兼容 mcp SDK 1.x（FastMCP）与 2.x（MCPServer，原 FastMCP 改名）。"""
    try:
        from mcp.server.mcpserver import MCPServer as Server  # mcp >= 2
    except ModuleNotFoundError:
        from mcp.server.fastmcp import FastMCP as Server  # mcp 1.x

    mcp = Server(name="cad-calc", instructions=INSTRUCTIONS)
    inspect_tools.register(mcp)
    compute_tools.register(mcp)
    diagnose_tools.register(mcp)
    rules_tools.register(mcp)
    # Phase 4+: diff 工具在此追加注册
    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()

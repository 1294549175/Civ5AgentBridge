"""Civ5 MCP Server 模块入口（`python -m civ5_agent_console.mcp_server`）。

模块职责：
    将 `python -m civ5_agent_console.mcp_server` 直接转发至 `cli.main()`，
    保证与 `civ5-mcp` console script 行为 100% 一致（无子命令时默认运行 `serve`）。

依赖边界与关联红线（M2-R01 / M2-R06）：
    - 仅允许从同包 `.cli` 导入 `main`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())

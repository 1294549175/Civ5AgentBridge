"""Civ5 Agent Console 顶层包初始化。

模块职责：
    暴露 `civ5_agent_console` 包版本与基础元数据，作为 M2~M6 工程命名空间根入口。

依赖边界与关联红线（M2-R01）：
    - 严禁在本文件导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或任何 `civ5_agent_console.mcp_server.*` 运行时符号；
    - 严禁包含磁盘 I/O、网络 I/O、环境变量读取或全局可变运行态。
"""

from __future__ import annotations

__version__: str = "0.1.0"

__all__: list[str] = ["__version__"]

"""Civ5 MCP Server 子包轻量初始化命名空间（`civ5_agent_console.mcp_server`）。

模块职责：
    仅对外重导出集中配置与统一分层异常符号（WP1 导出全部分层异常类，
    WP2 补齐 `McpServerConfig` 与路径推导函数），不触发任何运行时副作用。

依赖边界与关联红线（M2-R01 / M2-R06 / D-03）：
    - 严禁隐式导入尚未实现的 `sqlite_ipc`、`snapshot_store`、`mock_sandbox`、
      `normalizer`、`safety_guard`、`runtime`、`server`、`cli`、`__main__` 等子模块；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio`；
    - 严禁执行文件读写、环境变量解析、网络/数据库 I/O 或任何 `print()` / `sys.stdout` 写入。
"""

from __future__ import annotations

from .config import (
    McpServerConfig,
    resolve_default_live_db_path,
    resolve_default_mock_snapshot_path,
    resolve_default_snapshots_dir,
    resolve_repo_root,
)
from .errors import (
    BridgeConnectionError,
    BridgeTimeoutError,
    Civ5McpError,
    ConfigValidationError,
    LuaRpcError,
    ReadOnlyViolationError,
    SnapshotError,
)

__all__: list[str] = [
    "BridgeConnectionError",
    "BridgeTimeoutError",
    "Civ5McpError",
    "ConfigValidationError",
    "LuaRpcError",
    "McpServerConfig",
    "ReadOnlyViolationError",
    "SnapshotError",
    "resolve_default_live_db_path",
    "resolve_default_mock_snapshot_path",
    "resolve_default_snapshots_dir",
    "resolve_repo_root",
]

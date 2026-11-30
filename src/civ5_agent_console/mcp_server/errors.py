"""Civ5 MCP Server 统一分层异常基座（`civ5_agent_console.mcp_server.errors`）。

模块职责：
    定义模块 2（`mcp_server`）全部分层领域异常 `Civ5McpError` 及 6 个语义化子类，
    并提供向共享 Pydantic v2 结构化错误载荷（`ToolErrorDTO`、`ReadOnlyBlockedDTO`）的转换方法。

依赖边界与关联红线（M2-R01 / M2-R06 / D-03）：
    - 仅允许依赖 Python 标准库与 `civ5_agent_console.schemas`（`ToolErrorDTO`、`ReadOnlyBlockedDTO`）；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或尚未实现的同级子模块；
    - 严禁包含任何 `print()` 调用、向 `sys.stdout` 写入、磁盘/网络 I/O 或全局可变运行态。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from civ5_agent_console.schemas import ReadOnlyBlockedDTO, ToolErrorDTO


class Civ5McpError(Exception):
    """模块 2 全部分层领域异常的统一基类。

    为什么要这样做：
        将配置校验、SQLite IPC 连通性、轮询超时、Lua RPC 失败、只读模式拦截与快照校验
        收敛为携带稳定错误码（`code`）与结构化上下文（`details`）的异常基座，
        便于上层 `runtime.py` 与 `server.py` 无损转换为 `ToolErrorDTO` 返回给 MCP Client。

    参数：
        code: 非空错误码字符串（自动去除首尾空白；为空或纯空白时抛出 `ValueError`）。
        message: 面向调用方与日志的可读错误描述。
        details: 可选结构化上下文映射（内部执行浅拷贝，避免外部字典变更污染异常状态）。
    """

    def __init__(
        self,
        code: str,
        message: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        normalized_code = code.strip()
        if not normalized_code:
            raise ValueError("Civ5McpError.code 不能为空或纯空白字符串")

        self.code: str = normalized_code
        self.message: str = message
        self.details: dict[str, Any] = dict(details) if details is not None else {}
        super().__init__(f"[{self.code}] {self.message}")

    def to_tool_error_dto(self, tool_name: str | None = None) -> ToolErrorDTO:
        """将当前异常转换为标准结构化工具错误载荷 `ToolErrorDTO`。

        参数：
            tool_name: 可选的触发工具名称（例如 `"execute_unit_action"`）。

        返回：
            `ToolErrorDTO` 实例（`details` 为浅拷贝副本，防止外部修改反作用于异常实例）。
        """
        return ToolErrorDTO(
            code=self.code,
            message=self.message,
            tool_name=tool_name,
            details=dict(self.details),
        )


class _DefaultCodedMcpError(Civ5McpError):
    """内部辅助基类：为 6 个领域异常子类提供统一的默认错误码与关键字覆盖构造。"""

    DEFAULT_CODE: ClassVar[str]

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        resolved_code = self.DEFAULT_CODE if code is None else code
        super().__init__(code=resolved_code, message=message, details=details)


class ConfigValidationError(_DefaultCodedMcpError):
    """集中配置解析、环境变量校验或互斥参数冲突异常（默认错误码 `CONFIG_INVALID`）。"""

    DEFAULT_CODE: ClassVar[str] = "CONFIG_INVALID"


class BridgeConnectionError(_DefaultCodedMcpError):
    """SQLite DB 缺失、表不可访问、分片缺失或 `ping` 验活失败异常（默认错误码 `BRIDGE_UNAVAILABLE`）。"""

    DEFAULT_CODE: ClassVar[str] = "BRIDGE_UNAVAILABLE"


class BridgeTimeoutError(_DefaultCodedMcpError):
    """SQLite RPC 轮询或跨回合同步等待超时异常（默认错误码 `RPC_TIMEOUT`）。"""

    DEFAULT_CODE: ClassVar[str] = "RPC_TIMEOUT"


class LuaRpcError(_DefaultCodedMcpError):
    """模块 1 Lua 端明确返回 `ok = false` 的业务/前置校验失败异常（默认错误码 `LUA_RPC_ERROR`）。"""

    DEFAULT_CODE: ClassVar[str] = "LUA_RPC_ERROR"


class ReadOnlyViolationError(_DefaultCodedMcpError):
    """只读模式（`--read-only`）下拦截写工具调用的守卫异常（默认错误码 `READ_ONLY_MODE`）。"""

    DEFAULT_CODE: ClassVar[str] = "READ_ONLY_MODE"

    def to_read_only_blocked_dto(self, tool_name: str) -> ReadOnlyBlockedDTO:
        """将只读拦截异常转换为标准 `ReadOnlyBlockedDTO` 拒绝载荷。

        参数：
            tool_name: 被拦截的写工具名称。

        返回：
            `ReadOnlyBlockedDTO` 实例，其中 `error_reason` 映射自 `self.message`。
        """
        return ReadOnlyBlockedDTO(
            tool_name=tool_name,
            error_reason=self.message,
        )


class SnapshotError(_DefaultCodedMcpError):
    """离线快照文件缺失、JSON 损坏、路径越界逃逸或 Schema 校验失败异常（默认错误码 `SNAPSHOT_INVALID`）。"""

    DEFAULT_CODE: ClassVar[str] = "SNAPSHOT_INVALID"


__all__: list[str] = [
    "BridgeConnectionError",
    "BridgeTimeoutError",
    "Civ5McpError",
    "ConfigValidationError",
    "LuaRpcError",
    "ReadOnlyViolationError",
    "SnapshotError",
]

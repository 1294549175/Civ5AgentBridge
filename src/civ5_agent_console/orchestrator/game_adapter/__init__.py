"""Civ5 Agent Console 模块 4 游戏适配器子包（`orchestrator.game_adapter`）统一导出入口。

模块职责：
    作为模块 4 三层指挥链中 **Layer 0（协议与翻译底座层）** 的公开聚合出口，把 M2
    `civ5-mcp` 的 MCP 传输细节与 JSON 载荷翻译为上层可直接消费的强类型契约：
    - `config`：`stdio` 与 `streamable-http` 双传输的不可变配置、运行期强校验与敏感明文提取；
    - `protocol`：`CallToolResult` 强类型解包、四类受控业务态分层、可自愈拒绝纠偏提示与
      不可自愈故障构造（全链路强制脱敏）；
    - `mcp_session`：单协程 Owner Task 双传输会话托管、串行请求队列、`FAULTED` 雪崩排空、
      显式 `reconnect()` 与跨 Task 幂等 `aclose()`。

    当前已完整落地 `S1-D1` 决策锁定的 11 项 Layer 0 公开符号全集。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R08 / S1-AC-01 / S1-AC-08）：
    - 仅允许重导出本包内公开符号，严禁直接、相对或动态导入 `mcp_server.*`、
      `PIL`、`langgraph`、`textual`、`cli_console.*` 或兄弟编排子包；
    - Layer 0 必须对 Layer 1（`agent_graph`）与 Layer 2（`control_plane`）保持零反向依赖，
      仅由上层单向引用本层；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`；
    - `civ5_agent_console`、`orchestrator` 与 `orchestrator.ports` 保持零急切加载本包，
      独立干净子进程导入本包后禁导包与 `PIL` 命中数为 0。
"""

from __future__ import annotations

from .config import (
    GameAdapterTransportConfig,
    McpTransportModeLiteral,
    StdioTransportConfig,
    StreamableHttpTransportConfig,
)
from .mcp_session import (
    McpSessionManager,
    McpSessionStateEnum,
)
from .protocol import (
    McpOutcomeKind,
    McpToolCallOutcome,
    build_adapter_fault_error,
    build_remediation_hint,
    unpack_mcp_tool_result,
)

__all__: list[str] = [
    # `config.py` 公开配置符号（4）
    "GameAdapterTransportConfig",
    "McpTransportModeLiteral",
    "StdioTransportConfig",
    "StreamableHttpTransportConfig",
    # `protocol.py` 公开解包与故障符号（5）
    "McpOutcomeKind",
    "McpToolCallOutcome",
    "build_adapter_fault_error",
    "build_remediation_hint",
    "unpack_mcp_tool_result",
    # `mcp_session.py` 公开会话管理符号（2）
    "McpSessionManager",
    "McpSessionStateEnum",
]

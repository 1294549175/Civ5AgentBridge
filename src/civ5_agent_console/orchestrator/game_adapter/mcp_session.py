"""游戏适配器单协程 Owner Task 双传输 MCP 会话层（`orchestrator.game_adapter.mcp_session`）。

模块职责：
    1. 以“单协程独占 Owner Task + `contextlib.AsyncExitStack`”同构托管 `stdio` 子进程管道与
       `streamable-http` 流式 HTTP 两种 MCP 传输，确保全部 `anyio` CancelScope / TaskGroup
       的入栈与退栈 100% 绑定在同一协程内，彻底规避跨 Task 退栈崩溃；
    2. 通过内部串行请求队列承接任意多协程并发 `call_tool()` 调用，统一交由 `protocol.py`
       解包为强类型 `McpToolCallOutcome`；
    3. 严格执行 `S1-D2` 生命周期与故障态护栏：支持显式 `start()` 与首次 `call_tool()` 惰性拉起；
       传输断连/协议错误/超时失步时立即置 `FAULTED` 并雪崩排空当前与全部排队请求（逐条按各自
       `tool_name` 与 `confirmation_sent` 注入脱敏 `GameAdapterFaultError`），严禁静默重启；
       仅允许通过显式 `reconnect()` 清理旧代后重建；`aclose()` 支持跨 Task 并发与重复幂等关闭。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R08 / S1-AC-01 / S1-AC-03 / S1-AC-04 / S1-AC-05）：
    - 仅允许导入 Python 标准库、`anyio`、`httpx2`、`mcp`、`pydantic`、`civ5_agent_console.schemas.orchestrator`、
      `civ5_agent_console.orchestrator.ports` 及同包 `.config`、`.protocol`；
    - 严禁导入 `PIL`、`langgraph`、`textual`、`cli_console.*`、`mcp_server.*`、`llm_gateway.*`
      以及任何编排器兄弟子包或 Layer 1 / Layer 2 模块；
    - 严禁调用 `print()`、访问 `sys.stdout` / `sys.__stdout__` 或使用 `__import__` / `importlib` 动态导入；
    - 全部故障异常与 `last_fault` 强制经由 `build_adapter_fault_error` 执行凭证脱敏。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager, AsyncExitStack
import copy
from dataclasses import dataclass
from enum import StrEnum
import io
import logging
import math
import os
import sys
import traceback
from typing import Any, TextIO, TypeAlias

import anyio
import httpx2
from mcp import ClientSession, MCPError, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import (
    MAX_RECONNECTION_ATTEMPTS,
    streamable_http_client,
)
from mcp.shared._httpx_utils import create_mcp_http_client
from pydantic import BaseModel

from civ5_agent_console.orchestrator.ports import (
    GameAdapterFaultError,
    OrchestratorConfigError,
    redact_orchestrator_secrets,
)
from civ5_agent_console.schemas.orchestrator import GameAdapterFaultDTO

from .config import GameAdapterTransportConfig
from .protocol import (
    McpToolCallOutcome,
    TModel,
    build_adapter_fault_error,
    unpack_mcp_tool_result,
)

# =============================================================================
# 一、 会话状态枚举与私有类型/队列项定义
# =============================================================================


class McpSessionStateEnum(StrEnum):
    """MCP 双传输会话全生命周期状态机枚举。

    做什么：
        显式表达 `IDLE`、`STARTING`、`READY`、`FAULTED`、`CLOSING`、`CLOSED` 六个状态，
        约束 `start()`、`call_tool()`、`reconnect()` 与 `aclose()` 的确定性状态跃迁。

    为什么这么做（S1-D2 / S1-AC-04 / S1-AC-05）：
        把故障态与关闭态一等公民化，才能在运行期强力阻断 `FAULTED` 下的静默重启
        与 `CLOSED` 下的误用调用，避免隐藏底层失步与高危写指令双花风险。
    """

    IDLE = "IDLE"
    STARTING = "STARTING"
    READY = "READY"
    FAULTED = "FAULTED"
    CLOSING = "CLOSING"
    CLOSED = "CLOSED"


_TransportStreamPair: TypeAlias = tuple[Any, Any]
"""传输层异步上下文产出的 `(read_stream, write_stream)` 内存/管道流二元组类型别名。"""

_TransportContextFactory: TypeAlias = Callable[
    [GameAdapterTransportConfig],
    AbstractAsyncContextManager[_TransportStreamPair],
]
"""可选测试注入委托类型：接收传输配置，返回产出 `(read_stream, write_stream)` 的异步上下文管理器。"""


@dataclass(slots=True)
class _QueuedToolRequest:
    """排入 Owner Task 串行队列的单次工具调用请求项。

    做什么：
        携带请求专属的 `tool_name`、`arguments`、`timeout_sec`、`confirmation_sent`、
        `expected_model`、`allow_scalar_str` 以及用于回传强类型解包结果的 `response_future`。

    为什么这么做（S1-AC-07 / R1-P1-1）：
        将解包参数随请求一并送入 Owner Task 串行循环，使 `unpack_mcp_tool_result()` 的
        协议损坏 / Schema 校验失败 / M2 基础设施故障码都能就地触发会话 `FAULTED` 与队列雪崩；
        同时按每条请求各自的 `tool_name` 与 `confirmation_sent` 独立构造故障，杜绝跨请求串扰。
    """

    tool_name: str
    arguments: dict[str, Any]
    timeout_sec: float
    confirmation_sent: bool
    expected_model: type[BaseModel] | None
    allow_scalar_str: bool
    response_future: asyncio.Future[McpToolCallOutcome[Any]]


@dataclass(slots=True)
class _ShutdownSentinel:
    """通知 Owner Task 主动退出请求循环并就地关闭 `AsyncExitStack` 的关闭哨兵。

    做什么：
        携带关闭原因 `reason` 与完成回执 `ack_future`，经由同一请求队列投递给 Owner Task。

    为什么这么做（S1-AC-05）：
        通过队列哨兵而非外部 `task.cancel()` 驱动关闭，可保证 `stdio_client` 的 Windows
        Job Object 回收与 `anyio` CancelScope 退栈均在 Owner Task 自身内安全完成。
    """

    reason: str
    ack_future: asyncio.Future[None]


# =============================================================================
# 二、 异常解包与输入校验辅助函数
# =============================================================================


def _unwrap_exception_chain(exc: BaseException) -> tuple[BaseException, list[str]]:
    """展开 `BaseExceptionGroup` 以提取首个叶子异常并收集扁平类型清单。

    做什么：
        深度优先遍历嵌套异常组，返回首个非组异常作为主分类依据，同时返回全部叶子异常类型名。

    为什么这么做：
        `anyio` TaskGroup 在传输崩溃或子进程强杀时常把真实 `EndOfStream` / `OSError`
        包装进 `ExceptionGroup`，展开后才能做出准确的故障码分类与诊断留痕。
    """
    leaf_types: list[str] = []
    first_leaf: BaseException | None = None

    def _visit(current: BaseException) -> None:
        """递归遍历异常组节点并记录首个叶子异常及全部叶子类型名。"""
        nonlocal first_leaf
        if isinstance(current, BaseExceptionGroup):
            for sub in current.exceptions:
                _visit(sub)
            return
        if first_leaf is None:
            first_leaf = current
        leaf_types.append(type(current).__name__)

    _visit(exc)
    return (first_leaf if first_leaf is not None else exc), leaf_types


def _validate_call_timeout(value: Any) -> float:
    """校验单次 `call_tool` 覆盖超时秒数为非 `bool` 正有限浮点数。

    做什么：
        拒绝 `bool`、非数值、`NaN`、`Inf`、零与负数，非法时抛出 `OrchestratorConfigError`。

    为什么这么做：
        与 `config.py` 超时边界校验保持一致，避免无效超时导致 `asyncio.wait_for` 立即失真或挂死。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OrchestratorConfigError(
            "call_tool.timeout_sec 必须为正有限实数（拒绝 bool 与非数值），"
            f"实际收到类型: {type(value).__name__}",
            details={"field": "timeout_sec"},
        )
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise OrchestratorConfigError(
            "call_tool.timeout_sec 超出有限浮点数可表示范围",
            details={"field": "timeout_sec"},
        ) from exc
    if not math.isfinite(numeric) or numeric <= 0.0:
        raise OrchestratorConfigError(
            f"call_tool.timeout_sec 必须为大于 0 的有限实数，实际收到: {numeric!r}",
            details={"field": "timeout_sec"},
        )
    return numeric


def _validate_tool_arguments(arguments: Any) -> dict[str, Any]:
    """校验并浅拷贝 `call_tool` 入参字典。

    做什么：
        `None` 规范化为空字典；`Mapping` 校验全部键为非空字符串后复制为普通 `dict`。

    为什么这么做：
        `ClientSession.call_tool` 仅接受 `dict[str, Any]`，在入队前完成校验与浅拷贝
        既能阻断非法类型，又防止外部在请求排队期间就地篡改入参字典。
    """
    if arguments is None:
        return {}
    if not isinstance(arguments, Mapping):
        raise OrchestratorConfigError(
            "call_tool.arguments 必须为 Mapping 或 None，"
            f"实际收到类型: {type(arguments).__name__}",
            details={"field": "arguments"},
        )
    copied: dict[str, Any] = {}
    for key, value in arguments.items():
        if not isinstance(key, str) or not key.strip():
            raise OrchestratorConfigError(
                "call_tool.arguments 的键必须为非空字符串",
                details={"field": "arguments"},
            )
        copied[key] = value
    return copied


def _resolve_stdio_errlog(exit_stack: AsyncExitStack) -> TextIO:
    """探测 `sys.stderr` 文件描述符可用性，不可用时在 `exit_stack` 内托管 `os.devnull`。

    做什么：
        尝试调用 `sys.stderr.fileno()`，若当前运行环境（如 `pytest` 捕获流或无控制台进程）
        不支持真实 fd 或返回负值，则打开 `os.devnull` 文本句柄并压入 `exit_stack` 自动关闭。

    为什么这么做（S1-AC-03 / S1-AC-05）：
        `mcp.client.stdio.stdio_client` 在 Windows 上会把 `errlog` 传给子进程启动器，
        若传入伪造捕获流会直接触发 `io.UnsupportedOperation: fileno` 导致建连失败。
    """
    stderr_stream = sys.stderr
    if stderr_stream is not None:
        try:
            fd = stderr_stream.fileno()
        except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
            fd = -1
        if isinstance(fd, int) and fd >= 0:
            return stderr_stream
    return exit_stack.enter_context(open(os.devnull, "w", encoding="utf-8"))


# =============================================================================
# 三、 单协程 Owner Task 双传输会话管理器
# =============================================================================


class McpSessionManager:
    """单协程 Owner Task 驱动的双传输 MCP 会话管理器。

    做什么：
        以单协程 `_owner_loop` + `AsyncExitStack` 统一管理 `stdio` 与 `streamable-http`
        传输建连、`ClientSession.initialize()` 握手、串行工具调用执行、故障雪崩排空、
        显式 `reconnect()` 重建与跨 Task 幂等 `aclose()` 回收。

    为什么这么做（S1-D1 / S1-D2 / S1-AC-03 / S1-AC-04 / S1-AC-05）：
        `mcp 2.3.0` 底层基于 `anyio` TaskGroup / CancelScope，跨 Task 关闭上下文会直接抛出
        `RuntimeError: Attempted to exit cancel scope in a different task`。将全部传输与
        会话生命周期锁定在单一 Owner Task 内并通过队列通信，既消除跨 Task 退栈崩溃，
        又天然保证多协程并发调用的严格串行化与故障态快速排空。
    """

    def __init__(
        self,
        config: GameAdapterTransportConfig,
        *,
        _transport_factory: _TransportContextFactory | None = None,
    ) -> None:
        """初始化双传输会话管理器（不立即建立连接，初始状态为 `IDLE`）。

        参数：
            config: 已校验的双传输聚合配置 `GameAdapterTransportConfig`。
            _transport_factory: 可选私有测试注入工厂，仅用于离线内存流与故障注入测试；
                为 `None` 时走真实 `stdio` / `streamable-http` 传输栈。
        """
        if not isinstance(config, GameAdapterTransportConfig):
            raise OrchestratorConfigError(
                "McpSessionManager.config 必须为 GameAdapterTransportConfig 实例，"
                f"实际收到类型: {type(config).__name__}",
                details={"field": "config"},
            )
        if _transport_factory is not None and not callable(_transport_factory):
            raise OrchestratorConfigError(
                "McpSessionManager._transport_factory 必须为可调用对象或 None",
                details={"field": "_transport_factory"},
            )

        self._config: GameAdapterTransportConfig = config
        self._transport_factory: _TransportContextFactory | None = _transport_factory
        self._secret_values: tuple[str, ...] = config.collect_secret_values()
        self._state: McpSessionStateEnum = McpSessionStateEnum.IDLE
        self._lifecycle_lock: asyncio.Lock = asyncio.Lock()
        self._request_queue: asyncio.Queue[_QueuedToolRequest | _ShutdownSentinel] | None = None
        self._owner_task: asyncio.Task[None] | None = None
        self._owner_shutdown_event: asyncio.Event | None = None
        self._last_fault: GameAdapterFaultDTO | None = None
        self._generation_id: int = 0
        self._pending_request_count: int = 0
        self._cleanup_registered_tasks: set[asyncio.Task[None]] = set()

    @property
    def config(self) -> GameAdapterTransportConfig:
        """返回会话绑定的不可变传输配置。"""
        return self._config

    @property
    def state(self) -> McpSessionStateEnum:
        """返回当前会话状态机枚举值。"""
        return self._state

    @property
    def is_ready(self) -> bool:
        """指示会话当前是否处于可接收工具调用的 `READY` 态。"""
        return self._state is McpSessionStateEnum.READY

    @property
    def is_closed(self) -> bool:
        """指示会话是否已完成终态关闭（`CLOSED`）。"""
        return self._state is McpSessionStateEnum.CLOSED

    @property
    def last_fault(self) -> GameAdapterFaultDTO | None:
        """返回最近一次会话级脱敏故障摘要的独立深拷贝（无故障时返回 `None`）。"""
        if self._last_fault is None:
            return None
        return copy.deepcopy(self._last_fault)

    async def __aenter__(self) -> McpSessionManager:
        """支持 `async with McpSessionManager(...)` 语法：进入时显式启动会话。"""
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        """支持 `async with` 语法：退出时幂等安全关闭会话并回收全部底层资源。"""
        await self.aclose()

    # -------------------------------------------------------------------------
    # 公开生命周期与工具调用入口
    # -------------------------------------------------------------------------

    async def start(self) -> None:
        """显式启动 Owner Task 并完成底层建连与 MCP 协议握手。

        做什么：
            - `READY` 态幂等直接返回；
            - `CLOSING` / `CLOSED` 态抛 `MCP_SESSION_CLOSED(retryable=False)`；
            - `FAULTED` 态拒绝静默重启，抛 `MCP_SESSION_FAULTED`；
            - `IDLE` 态推进代次、拉起 `_owner_loop` 并在 `connect_timeout_sec` 内等待握手就绪。

        为什么这么做（S1-D2 / S1-AC-03 / S1-AC-04）：
            显式启动与首次调用惰性拉起共用 `_lifecycle_lock`，确保多协程并发启动不会派生重复子进程。
        """
        async with self._lifecycle_lock:
            if self._state is McpSessionStateEnum.READY:
                return
            if self._state in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED):
                raise self._build_closed_error(tool_name=None, confirmation_sent=False)
            if self._state is McpSessionStateEnum.FAULTED:
                raise self._build_faulted_error(tool_name=None, confirmation_sent=False)
            await self._start_locked()

    async def reconnect(self) -> None:
        """`S1-D2` 唯一合法的故障恢复与重建入口。

        做什么：
            持 `_lifecycle_lock`，若处于 `CLOSING`/`CLOSED` 立即抛 `MCP_SESSION_CLOSED`；
            否则先把状态切为 `STARTING` 并摘除旧队列引用（阻断重连窗口期新请求落入旧队列），
            排空旧队列、向旧代 Owner Task 投递关闭哨兵并等待其完整退栈回收资源；
            仅当旧代 Owner Task 真正 `done()` 后才清空 `_last_fault` 与旧引用并启动新一代；
            若旧代退栈超时，则严禁丢弃旧 Task 或派生新代，保持 `FAULTED` 并抛出
            `MCP_RECONNECT_CLEANUP_TIMEOUT(retryable=True)`。

        为什么这么做（S1-D2 / S1-AC-04 / R1-P1-3）：
            把故障恢复显式收口到 `reconnect()`，并确保旧子进程/旧连接完全回收后才建立新代，
            绝不静默掩盖底层故障或遗留孤儿进程；调用方取消或清理超时后再次调用 `reconnect()`
            可无缝接续等待同一个存活的旧代 Owner Task 退栈完成。
        """
        async with self._lifecycle_lock:
            if self._state in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED):
                raise self._build_closed_error(tool_name=None, confirmation_sent=False)

            old_queue = self._request_queue
            self._state = McpSessionStateEnum.STARTING
            self._request_queue = None

            reconnecting_fault = build_adapter_fault_error(
                code="MCP_SESSION_RECONNECTING",
                message="MCP 会话正在执行显式重连，排队中的旧请求已取消",
                tool_name=None,
                retryable=True,
                confirmation_sent=False,
                secret_values=self._secret_values,
            ).fault
            if old_queue is not None:
                self._drain_queue_with_fault(old_queue, reconnecting_fault)

            try:
                stopped = await self._stop_owner_locked(
                    reason="reconnect",
                    queue=old_queue,
                    force_cancel_on_timeout=False,
                )
            except asyncio.CancelledError:
                cancel_fault = build_adapter_fault_error(
                    code="MCP_RECONNECT_CANCELLED",
                    message="MCP 会话显式重连在等待旧代退栈期间被外部取消",
                    tool_name=None,
                    retryable=True,
                    confirmation_sent=False,
                    details={"generation_id": self._generation_id},
                    secret_values=self._secret_values,
                ).fault
                self._last_fault = copy.deepcopy(cancel_fault)
                if self._state not in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED):
                    self._state = McpSessionStateEnum.FAULTED
                raise

            if not stopped:
                cleanup_timeout_err = build_adapter_fault_error(
                    code="MCP_RECONNECT_CLEANUP_TIMEOUT",
                    message=(
                        "MCP 会话重连前等待旧代 Owner Task 退栈超时"
                        f"（上限 {self._config.close_timeout_sec:.2f}s），"
                        "已保留旧代引用并阻止派生新代；请稍后重试 reconnect() 或 aclose()"
                    ),
                    tool_name=None,
                    retryable=True,
                    confirmation_sent=False,
                    details={
                        "close_timeout_sec": self._config.close_timeout_sec,
                        "generation_id": self._generation_id,
                    },
                    secret_values=self._secret_values,
                )
                self._last_fault = copy.deepcopy(cleanup_timeout_err.fault)
                if self._state not in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED):
                    self._state = McpSessionStateEnum.FAULTED
                raise cleanup_timeout_err

            if old_queue is not None:
                self._drain_queue_with_fault(old_queue, reconnecting_fault)
            self._last_fault = None
            self._pending_request_count = 0
            self._state = McpSessionStateEnum.IDLE

            await self._start_locked()

    async def aclose(self) -> None:
        """跨任意外部 Task 并发且幂等安全地关闭会话并回收全部底层资源。

        做什么：
            持 `_lifecycle_lock`：`CLOSED` 态直接幂等返回；否则置 `CLOSING`，
            先排空队列中全部未执行请求并按各自 `tool_name`/`confirmation_sent` 注入
            `MCP_SESSION_CLOSED(retryable=False)`，再投递 `_ShutdownSentinel` 并在
            `close_timeout_sec` 内等待 Owner Task 自身退出 `AsyncExitStack`；
            仅当 Owner Task 真正 `done()` 后才置 `CLOSED`；若退栈超时则保留 `_owner_task`、
            维持 `CLOSING` 并抛出 `MCP_CLOSE_TIMEOUT(retryable=True)`。

        为什么这么做（S1-AC-05 / R1-P1-3）：
            常规关闭路径绝不从外部取消 `_owner_task`，也不在退栈完成前提前宣告 `CLOSED`；
            无论是超时重试还是调用方取消后重入，后续再次 `aclose()` 均无缝接续等待同一个
            存活的 `_owner_task` 直至彻底回收。
        """
        async with self._lifecycle_lock:
            if self._state is McpSessionStateEnum.CLOSED and self._owner_task is None:
                return

            old_queue = self._request_queue
            self._state = McpSessionStateEnum.CLOSING
            self._request_queue = None
            closed_fault = self._build_closed_error(tool_name=None, confirmation_sent=False).fault
            if old_queue is not None:
                self._drain_queue_with_fault(old_queue, closed_fault)

            stopped = await self._stop_owner_locked(
                reason="aclose",
                queue=old_queue,
                force_cancel_on_timeout=False,
            )
            if not stopped:
                raise build_adapter_fault_error(
                    code="MCP_CLOSE_TIMEOUT",
                    message=(
                        "MCP 会话关闭等待 Owner Task 退栈超时"
                        f"（上限 {self._config.close_timeout_sec:.2f}s），"
                        "会话仍处于 CLOSING 态；请稍后再次调用 aclose() 完成收口"
                    ),
                    tool_name=None,
                    retryable=True,
                    confirmation_sent=False,
                    details={
                        "session_state": McpSessionStateEnum.CLOSING.value,
                        "close_timeout_sec": self._config.close_timeout_sec,
                        "generation_id": self._generation_id,
                    },
                    secret_values=self._secret_values,
                )

            if old_queue is not None:
                self._drain_queue_with_fault(old_queue, closed_fault)
            self._pending_request_count = 0
            self._state = McpSessionStateEnum.CLOSED

    async def call_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        expected_model: type[TModel] | None = None,
        timeout_sec: float | None = None,
        confirmation_sent: bool = False,
        allow_scalar_str: bool = False,
    ) -> McpToolCallOutcome[TModel]:
        """向 MCP 服务端串行发起单次工具调用并解包为强类型受控结果。

        做什么：
            1. 校验 `tool_name`、`arguments`、`timeout_sec` 与布尔标志；
            2. 若会话处于 `IDLE` 或 `STARTING`，自动经 `_lifecycle_lock` 完成惰性拉起或等待就绪；
            3. `FAULTED` / `CLOSING` / `CLOSED` 态绝不静默重启，按本次请求的 `tool_name` 与
               `confirmation_sent` 立即抛出脱敏 `GameAdapterFaultError`；
            4. 校验队列深度上限（满时抛 `MCP_REQUEST_QUEUE_FULL(retryable=True)` 且保持 `READY`）；
            5. 入队等待 Owner Task 串行执行完成后，交 `unpack_mcp_tool_result` 返回 `McpToolCallOutcome`。

        为什么这么做（S1-D2 / S1-D3 / S1-AC-03 / S1-AC-07）：
            把并发请求汇聚到单一队列并在调用点绑定各自的 `tool_name` 与 `confirmation_sent`，
            既保证高并发 0 响应错配，又确保任意故障出口的副作用判定标记绝不串扰。
        """
        if not isinstance(tool_name, str) or not tool_name.strip():
            raise OrchestratorConfigError(
                "call_tool.tool_name 必须为非空字符串",
                details={"field": "tool_name"},
            )
        normalized_tool_name = tool_name.strip()
        if not isinstance(confirmation_sent, bool):
            raise OrchestratorConfigError(
                "call_tool.confirmation_sent 必须为纯 bool，"
                f"实际收到类型: {type(confirmation_sent).__name__}",
                details={"field": "confirmation_sent"},
            )
        if not isinstance(allow_scalar_str, bool):
            raise OrchestratorConfigError(
                "call_tool.allow_scalar_str 必须为纯 bool，"
                f"实际收到类型: {type(allow_scalar_str).__name__}",
                details={"field": "allow_scalar_str"},
            )
        normalized_arguments = _validate_tool_arguments(arguments)
        effective_timeout = (
            self._config.default_call_timeout_sec
            if timeout_sec is None
            else _validate_call_timeout(timeout_sec)
        )

        # 仅当处于 IDLE 或 STARTING 时尝试经生命周期锁惰性启动或等待启动完成
        if self._state in (McpSessionStateEnum.IDLE, McpSessionStateEnum.STARTING):
            await self._ensure_started_for_call(
                tool_name=normalized_tool_name,
                confirmation_sent=confirmation_sent,
            )

        # 状态守卫：FAULTED / CLOSING / CLOSED 绝不静默重启
        if self._state in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED):
            raise self._build_closed_error(
                tool_name=normalized_tool_name,
                confirmation_sent=confirmation_sent,
            )
        if self._state is McpSessionStateEnum.FAULTED:
            raise self._build_faulted_error(
                tool_name=normalized_tool_name,
                confirmation_sent=confirmation_sent,
            )
        queue = self._request_queue
        if self._state is not McpSessionStateEnum.READY or queue is None:
            raise build_adapter_fault_error(
                code="MCP_SESSION_NOT_READY",
                message=f"MCP 会话当前处于 {self._state.value} 态，无法执行工具调用",
                tool_name=normalized_tool_name,
                retryable=True,
                confirmation_sent=confirmation_sent,
                details={"session_state": self._state.value},
                secret_values=self._secret_values,
            )

        # 队列容量上限守卫：快速失败，不破坏 READY 态
        if self._pending_request_count >= self._config.max_pending_requests:
            raise build_adapter_fault_error(
                code="MCP_REQUEST_QUEUE_FULL",
                message=(
                    f"MCP 会话待处理请求队列已满（上限 {self._config.max_pending_requests}），"
                    "请稍后重试或降低并发度"
                ),
                tool_name=normalized_tool_name,
                retryable=True,
                confirmation_sent=confirmation_sent,
                details={
                    "max_pending_requests": self._config.max_pending_requests,
                    "pending_requests": self._pending_request_count,
                },
                secret_values=self._secret_values,
            )

        response_future: asyncio.Future[McpToolCallOutcome[Any]] = (
            asyncio.get_running_loop().create_future()
        )
        queued_request = _QueuedToolRequest(
            tool_name=normalized_tool_name,
            arguments=normalized_arguments,
            timeout_sec=effective_timeout,
            confirmation_sent=confirmation_sent,
            expected_model=expected_model,
            allow_scalar_str=allow_scalar_str,
            response_future=response_future,
        )
        self._pending_request_count += 1
        queue.put_nowait(queued_request)

        return await response_future

    # -------------------------------------------------------------------------
    # 内部生命周期协调（须在 `_lifecycle_lock` 下调用）
    # -------------------------------------------------------------------------

    async def _ensure_started_for_call(
        self,
        *,
        tool_name: str,
        confirmation_sent: bool,
    ) -> None:
        """为首次或并发 `call_tool()` 协调惰性启动，并把启动期故障绑定到当前请求上下文。

        为什么这么做：
            多个协程在 `IDLE` 态并发首次调用时，必须通过 `_lifecycle_lock` 串行化初始化，
            避免重复派生底层进程；若启动失败，每个等待协程都应收到带有各自 `tool_name`
            与 `confirmation_sent` 的脱敏故障异常。
        """
        async with self._lifecycle_lock:
            if self._state is McpSessionStateEnum.READY:
                return
            if self._state in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED):
                raise self._build_closed_error(
                    tool_name=tool_name,
                    confirmation_sent=confirmation_sent,
                )
            if self._state is McpSessionStateEnum.FAULTED:
                raise self._build_faulted_error(
                    tool_name=tool_name,
                    confirmation_sent=confirmation_sent,
                )
            try:
                await self._start_locked()
            except GameAdapterFaultError as exc:
                raise self._materialize_request_fault(
                    exc.fault,
                    tool_name=tool_name,
                    confirmation_sent=confirmation_sent,
                ) from exc

    async def _start_locked(self) -> None:
        """在持有 `_lifecycle_lock` 且无存活旧代 Owner Task 时拉起新一代并等待握手完成。

        做什么：
            先校验旧代 `_owner_task` 确已退出，否则拒绝派生新代；随后推进 `_generation_id`、
            置 `STARTING`、创建全新队列与 `ready_future`，拉起 `_owner_loop` 并在
            `connect_timeout_sec` 内等待握手完成；握手超时或失败时负责回收旧代、置 `FAULTED`
            并抛出脱敏 `GameAdapterFaultError`。
        """
        existing_owner = self._owner_task
        if existing_owner is not None:
            if existing_owner.done():
                self._consume_finished_task(existing_owner)
                self._owner_task = None
            else:
                self._ensure_owner_done_callback(existing_owner)
                still_running_err = build_adapter_fault_error(
                    code="MCP_PREVIOUS_OWNER_STILL_RUNNING",
                    message="旧代 MCP Owner Task 仍在退栈回收中，禁止并发启动新一代会话",
                    tool_name=None,
                    retryable=True,
                    confirmation_sent=False,
                    details={
                        "session_state": self._state.value,
                        "generation_id": self._generation_id,
                    },
                    secret_values=self._secret_values,
                )
                if self._state not in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED):
                    self._last_fault = copy.deepcopy(still_running_err.fault)
                    self._state = McpSessionStateEnum.FAULTED
                raise still_running_err

        self._generation_id += 1
        generation_id = self._generation_id
        self._state = McpSessionStateEnum.STARTING
        self._last_fault = None

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[_QueuedToolRequest | _ShutdownSentinel] = asyncio.Queue()
        ready_future: asyncio.Future[None] = loop.create_future()
        shutdown_event = asyncio.Event()
        self._request_queue = queue
        self._owner_shutdown_event = shutdown_event
        self._pending_request_count = 0

        owner_task = loop.create_task(
            self._owner_loop(generation_id, queue, ready_future, shutdown_event),
            name=f"civ5-mcp-session-owner-g{generation_id}",
        )
        self._owner_task = owner_task

        try:
            await asyncio.wait_for(
                asyncio.shield(ready_future),
                timeout=self._config.connect_timeout_sec,
            )
        except TimeoutError as exc:
            self._dismiss_future(ready_future)
            timeout_fault = build_adapter_fault_error(
                code="MCP_CONNECT_TIMEOUT",
                message=(
                    f"MCP 会话建连或 initialize 握手超时（上限 {self._config.connect_timeout_sec:.2f}s）"
                ),
                tool_name=None,
                retryable=True,
                confirmation_sent=False,
                details={
                    "transport": self._config.transport,
                    "connect_timeout_sec": self._config.connect_timeout_sec,
                    "generation_id": generation_id,
                },
                secret_values=self._secret_values,
            ).fault
            self._transition_to_faulted(generation_id, timeout_fault)
            await self._stop_owner_locked(reason="connect_timeout", force_cancel_on_timeout=True)
            raise self._materialize_request_fault(
                timeout_fault,
                tool_name=None,
                confirmation_sent=False,
            ) from exc
        except GameAdapterFaultError:
            await self._stop_owner_locked(reason="connect_failed")
            raise
        except asyncio.CancelledError:
            self._dismiss_future(ready_future)
            cancel_fault = build_adapter_fault_error(
                code="MCP_CONNECT_CANCELLED",
                message="MCP 会话启动在握手完成前被外部取消",
                tool_name=None,
                retryable=True,
                confirmation_sent=False,
                details={"generation_id": generation_id},
                secret_values=self._secret_values,
            ).fault
            self._transition_to_faulted(generation_id, cancel_fault)
            await self._stop_owner_locked(reason="connect_cancelled", force_cancel_on_timeout=True)
            raise

    async def _stop_owner_locked(
        self,
        *,
        reason: str,
        queue: asyncio.Queue[_QueuedToolRequest | _ShutdownSentinel] | None = None,
        force_cancel_on_timeout: bool = False,
    ) -> bool:
        """向当前 Owner Task 发送关闭哨兵并等待其自身退出 `AsyncExitStack`。

        做什么：
            1. 若 Owner Task 不存在，返回 `True`；
            2. 若 Owner Task 已 `done()`，安全消费异常并清空 `_owner_task`，返回 `True`；
            3. 若仍在运行，按需投递 `_ShutdownSentinel` 并用 `asyncio.wait` 在
               `close_timeout_sec` 内等待其退出；
            4. 仅在 `force_cancel_on_timeout=True`（如握手卡死）且超时后才尝试兜底取消短等待；
            5. 仅当 `owner_task.done()` 真正为 `True` 时才清空 `self._owner_task` 并返回 `True`；
               若超时仍存活或外部调用方收到 `CancelledError`，严禁清空 `self._owner_task`，
               必须挂载幂等 `done_callback` 并在取消路径原样重抛 `CancelledError`。

        为什么这么做（S1-AC-05 / R1-P1-3）：
            使用 `asyncio.wait` 可严格区分目标 Task 退出与外部调用方取消；保留未退出的
            `_owner_task` 引用则彻底杜绝“提前宣告 `CLOSED`”与“旧代未死就派生新代”。
        """
        owner_task = self._owner_task
        if owner_task is None:
            return True

        if owner_task.done():
            self._consume_finished_task(owner_task)
            self._owner_task = None
            self._owner_shutdown_event = None
            return True

        if self._owner_shutdown_event is not None:
            self._owner_shutdown_event.set()

        target_queue = queue if queue is not None else self._request_queue
        if target_queue is not None:
            ack_future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            target_queue.put_nowait(_ShutdownSentinel(reason=reason, ack_future=ack_future))

        try:
            done, _ = await asyncio.wait(
                {owner_task},
                timeout=self._config.close_timeout_sec,
            )
            if owner_task not in done and force_cancel_on_timeout and not owner_task.done():
                owner_task.cancel()
                await asyncio.wait(
                    {owner_task},
                    timeout=min(self._config.close_timeout_sec, 2.0),
                )
        except asyncio.CancelledError:
            if owner_task.done():
                self._consume_finished_task(owner_task)
                if self._owner_task is owner_task:
                    self._owner_task = None
                    self._owner_shutdown_event = None
            else:
                self._ensure_owner_done_callback(owner_task)
            raise

        if owner_task.done():
            self._consume_finished_task(owner_task)
            if self._owner_task is owner_task:
                self._owner_task = None
                self._owner_shutdown_event = None
            return True

        self._ensure_owner_done_callback(owner_task)
        return False

    def _ensure_owner_done_callback(self, owner_task: asyncio.Task[None]) -> None:
        """为延迟退栈中的存活 Owner Task 挂载幂等完成回调，确保其最终退出时安全收口。

        做什么：
            当延迟退栈的 `owner_task` 最终 `done()` 时，消费其异常并释放 `self._owner_task`
            与队列引用；若此时会话处于 `CLOSING` 态，则正式跃迁为 `CLOSED`。
        """
        if owner_task in self._cleanup_registered_tasks:
            return
        self._cleanup_registered_tasks.add(owner_task)

        def _on_owner_done(done_task: asyncio.Task[None]) -> None:
            """在存活 Owner Task 真正结束时回收引用并在 `CLOSING` 态下完成 `CLOSED` 跃迁。"""
            self._cleanup_registered_tasks.discard(done_task)
            self._consume_finished_task(done_task)
            if self._owner_task is done_task:
                self._owner_task = None
                self._owner_shutdown_event = None
                self._request_queue = None
                self._pending_request_count = 0
                if self._state is McpSessionStateEnum.CLOSING:
                    self._state = McpSessionStateEnum.CLOSED

        owner_task.add_done_callback(_on_owner_done)

    # -------------------------------------------------------------------------
    # 单协程 Owner Task 核心循环与传输构建
    # -------------------------------------------------------------------------

    def _create_transport_context(
        self,
        exit_stack: AsyncExitStack,
        *,
        on_idle_disconnect: Callable[[BaseException | None], None],
        is_expected_shutdown: Callable[[], bool],
    ) -> AbstractAsyncContextManager[_TransportStreamPair]:
        """按当前配置（或测试注入工厂）构建底层双传输异步上下文管理器。

        做什么：
            - 若注入了 `_transport_factory`，直接委托其返回 `(read_stream, write_stream)` 上下文；
            - `stdio` 模式：探测 `errlog`、构造 `StdioServerParameters` 并返回 `stdio_client(...)`；
            - `streamable-http` 模式：经 `create_mcp_http_client` 创建客户端并为其底层 HTTP 传输层
              包装空闲 GET SSE 断连监测与异常凭证脱敏代理，再经 `_HttpTransportContextBundle`
              统一挂载日志脱敏 Filter 并依次压入 `exit_stack`。

        为什么这么做（S1-D1 / S1-AC-03 / R2-P1-3 / R2-P1-4）：
            把两种传输与内存流工厂收口在单一构建入口，让 `_owner_loop` 其余状态机与队列代码
            对传输类型 100% 透明同构，同时确保 `streamable-http` 空闲 GET SSE 断连可可靠触发
            `FAULTED` 且退栈期 DELETE 终止日志 0 明文凭据泄露。
        """
        if self._transport_factory is not None:
            return self._transport_factory(self._config)

        if self._config.transport == "stdio":
            stdio_cfg = self._config.stdio
            assert stdio_cfg is not None  # 已由 GameAdapterTransportConfig.__post_init__ 保证
            errlog = _resolve_stdio_errlog(exit_stack)
            server_params = StdioServerParameters(
                command=stdio_cfg.command,
                args=list(stdio_cfg.args),
                env=dict(stdio_cfg.env) if stdio_cfg.env is not None else None,
                cwd=stdio_cfg.cwd,
                encoding=stdio_cfg.encoding,
                encoding_error_handler=stdio_cfg.encoding_error_handler,
            )
            return stdio_client(server_params, errlog=errlog)

        http_cfg = self._config.streamable_http
        assert http_cfg is not None  # 已由 GameAdapterTransportConfig.__post_init__ 保证
        timeout = httpx2.Timeout(
            http_cfg.http_timeout_sec,
            read=http_cfg.sse_read_timeout_sec,
        )
        http_client = create_mcp_http_client(
            headers=dict(http_cfg.headers) if http_cfg.headers else None,
            timeout=timeout,
        )
        _wrap_http_client_transport(
            http_client,
            on_idle_disconnect=on_idle_disconnect,
            is_expected_shutdown=is_expected_shutdown,
            secret_values=self._secret_values,
            max_get_failures=max(1, int(MAX_RECONNECTION_ATTEMPTS)),
        )
        # 注意：此处返回包装器以在 _owner_loop 内按 LIFO 顺序把日志脱敏 Filter、http_client
        # 与 streamable_http_client 依次压入 exit_stack
        return _HttpTransportContextBundle(
            url=http_cfg.url,
            http_client=http_client,
            terminate_on_close=http_cfg.terminate_on_close,
            max_sse_event_size=http_cfg.max_sse_event_size,
            secret_values=self._secret_values,
            exit_stack=exit_stack,
        )

    async def _owner_loop(
        self,
        generation_id: int,
        queue: asyncio.Queue[_QueuedToolRequest | _ShutdownSentinel],
        ready_future: asyncio.Future[None],
        shutdown_event: asyncio.Event,
    ) -> None:
        """单协程 Owner Task 主循环：独占全生命周期 `AsyncExitStack` 与串行请求消费。

        做什么：
            1. 在本 Task 内建立底层传输、`ClientSession` 并完成 `initialize()` 握手；
            2. 握手完成后严格复核代次、`STARTING` 状态、`ready_future` 与 `shutdown_event`，
               仅全部满足时置 `READY` 并唤醒 `ready_future`，否则严禁改写状态直接退栈；
            3. 串行消费队列并在发送每条 `session.call_tool` 前二次校验状态、代次与关闭信号，
               收到 `_ShutdownSentinel` 时有序跳出循环；
            4. 建连、空闲断连或工具调用遇任何传输/超时/协议异常时，写入脱敏会话级 `_last_fault`、
               置 `FAULTED`、对当前与全部排队请求按各自 `tool_name`/`confirmation_sent`
               注入脱敏 `GameAdapterFaultError`，随即跳出循环；
            5. 在 `finally` 中由本 Task 自身安全执行 `await exit_stack.aclose()`，
               再次兜底排空队列并确认所有关闭回执。
        """
        exit_stack = AsyncExitStack()
        shutdown_acks: list[asyncio.Future[None]] = []
        session_fault: GameAdapterFaultDTO | None = None
        shutdown_requested = False
        transport_eof_event = asyncio.Event()
        transport_eof_error: list[BaseException | None] = []

        def _is_expected_shutdown() -> bool:
            """判定当前是否处于主动关闭或已切换代次状态，用于过滤正常关闭引发的 EOF。"""
            return (
                shutdown_requested
                or shutdown_event.is_set()
                or self._generation_id != generation_id
                or self._state in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED)
            )

        def _on_read_stream_eof_or_error(exc: BaseException | None) -> None:
            """记录非主动关闭引发的底层读取流 EOF 或传输异常，并唤醒空闲等待中的 Owner Task。"""
            if _is_expected_shutdown():
                return
            if not transport_eof_event.is_set():
                transport_eof_error.append(exc)
                transport_eof_event.set()

        try:
            # 阶段 1：建连与 MCP 协议握手（全部压入同一 exit_stack）
            try:
                transport_cm = self._create_transport_context(
                    exit_stack,
                    on_idle_disconnect=_on_read_stream_eof_or_error,
                    is_expected_shutdown=_is_expected_shutdown,
                )
                read_stream, write_stream = await exit_stack.enter_async_context(transport_cm)
                monitored_read_stream = _EofMonitoringReadStream(
                    read_stream,
                    on_eof_or_error=_on_read_stream_eof_or_error,
                )
                session = await exit_stack.enter_async_context(
                    ClientSession(monitored_read_stream, write_stream)
                )
                await asyncio.wait_for(
                    session.initialize(),
                    timeout=self._config.connect_timeout_sec,
                )
            except BaseException as exc:  # noqa: BLE001 - 建连/握手阶段全部异常统一收敛为脱敏故障
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                session_fault = self._build_session_fault_dto(exc, phase="connect")
                self._transition_to_faulted(generation_id, session_fault)
                if not ready_future.done():
                    ready_future.set_exception(
                        self._materialize_request_fault(
                            session_fault,
                            tool_name=None,
                            confirmation_sent=False,
                        )
                    )
                return

            # R2-P1-1：握手完成准备发布 READY 前，严格校验当前代仍有效且处于 STARTING，
            # 且外部未取消/超时 ready_future 或发出关闭信号；否则严禁改写状态与 _last_fault，直接退栈
            if (
                self._generation_id != generation_id
                or self._state is not McpSessionStateEnum.STARTING
                or ready_future.done()
                or shutdown_event.is_set()
            ):
                if not ready_future.done():
                    if self._state in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED):
                        ready_future.set_exception(
                            self._build_closed_error(tool_name=None, confirmation_sent=False)
                        )
                    elif self._last_fault is not None:
                        ready_future.set_exception(
                            self._materialize_request_fault(
                                self._last_fault,
                                tool_name=None,
                                confirmation_sent=False,
                            )
                        )
                    else:
                        ready_future.set_exception(
                            self._build_closed_error(tool_name=None, confirmation_sent=False)
                        )
                return

            self._state = McpSessionStateEnum.READY
            self._last_fault = None
            ready_future.set_result(None)

            # 阶段 2：串行处理请求队列，同时并发监测空闲期底层读取流 EOF/断连事件
            while True:
                if _is_expected_shutdown():
                    shutdown_requested = True
                    break
                if transport_eof_event.is_set() and not _is_expected_shutdown():
                    eof_exc = transport_eof_error[0] if transport_eof_error else None
                    session_fault = self._build_idle_eof_fault_dto(eof_exc)
                    self._transition_to_faulted(generation_id, session_fault)
                    shutdown_acks.extend(self._drain_queue_with_fault(queue, session_fault))
                    break

                queue_get_task: asyncio.Task[_QueuedToolRequest | _ShutdownSentinel] = (
                    asyncio.create_task(queue.get())
                )
                eof_wait_task: asyncio.Task[bool] = asyncio.create_task(
                    transport_eof_event.wait()
                )
                try:
                    done, pending = await asyncio.wait(
                        {queue_get_task, eof_wait_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                except BaseException:
                    for wait_task in (queue_get_task, eof_wait_task):
                        if not wait_task.done():
                            wait_task.cancel()
                    await asyncio.gather(queue_get_task, eof_wait_task, return_exceptions=True)
                    if (
                        queue_get_task.done()
                        and not queue_get_task.cancelled()
                        and queue_get_task.exception() is None
                    ):
                        aborted_item = queue_get_task.result()
                        if isinstance(aborted_item, _ShutdownSentinel):
                            shutdown_acks.append(aborted_item.ack_future)
                        else:
                            self._pending_request_count = max(0, self._pending_request_count - 1)
                            if not aborted_item.response_future.done():
                                aborted_item.response_future.set_exception(
                                    self._build_closed_error(
                                        tool_name=aborted_item.tool_name,
                                        confirmation_sent=aborted_item.confirmation_sent,
                                    )
                                )
                    raise

                for pending_task in pending:
                    pending_task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)

                # 统一检查 queue_get_task 是否已实际取走队列元素，防止两 task 同时完成时静默丢弃
                has_dequeued_item = (
                    queue_get_task.done()
                    and not queue_get_task.cancelled()
                    and queue_get_task.exception() is None
                )
                if not has_dequeued_item:
                    if _is_expected_shutdown():
                        shutdown_requested = True
                        break
                    if eof_wait_task in done or transport_eof_event.is_set():
                        eof_exc = transport_eof_error[0] if transport_eof_error else None
                        session_fault = self._build_idle_eof_fault_dto(eof_exc)
                        self._transition_to_faulted(generation_id, session_fault)
                        shutdown_acks.extend(self._drain_queue_with_fault(queue, session_fault))
                        break
                    continue

                item = queue_get_task.result()
                if isinstance(item, _ShutdownSentinel):
                    shutdown_requested = True
                    shutdown_acks.append(item.ack_future)
                    break

                self._pending_request_count = max(0, self._pending_request_count - 1)

                # R2-P1-2：出队后、真正发送 session.call_tool 前二次校验关闭态/代次/关闭信号
                if (
                    self._state in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED)
                    or self._generation_id != generation_id
                    or shutdown_requested
                    or shutdown_event.is_set()
                ):
                    if not item.response_future.done():
                        if self._state in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED):
                            item.response_future.set_exception(
                                self._build_closed_error(
                                    tool_name=item.tool_name,
                                    confirmation_sent=item.confirmation_sent,
                                )
                            )
                        else:
                            reconnecting_fault = build_adapter_fault_error(
                                code="MCP_SESSION_RECONNECTING",
                                message="MCP 会话正在执行显式重连，排队中的旧请求已取消",
                                tool_name=None,
                                retryable=True,
                                confirmation_sent=False,
                                secret_values=self._secret_values,
                            ).fault
                            item.response_future.set_exception(
                                self._materialize_request_fault(
                                    reconnecting_fault,
                                    tool_name=item.tool_name,
                                    confirmation_sent=item.confirmation_sent,
                                )
                            )
                    shutdown_requested = True
                    break

                # 若已脱离 READY 或底层读取流已触发 EOF/断连，严禁发送该请求，直接按故障路径注入异常
                if self._state is not McpSessionStateEnum.READY or transport_eof_event.is_set():
                    if transport_eof_event.is_set():
                        eof_exc = transport_eof_error[0] if transport_eof_error else None
                        session_fault = self._build_idle_eof_fault_dto(eof_exc)
                        self._transition_to_faulted(generation_id, session_fault)
                    elif self._last_fault is not None:
                        session_fault = copy.deepcopy(self._last_fault)
                    else:
                        session_fault = self._build_faulted_error(
                            tool_name=None,
                            confirmation_sent=False,
                        ).fault
                    if not item.response_future.done():
                        item.response_future.set_exception(
                            self._materialize_request_fault(
                                session_fault,
                                tool_name=item.tool_name,
                                confirmation_sent=item.confirmation_sent,
                            )
                        )
                    shutdown_acks.extend(self._drain_queue_with_fault(queue, session_fault))
                    break

                if item.response_future.done():
                    # 调用方已取消等待，跳过该请求避免无谓 RPC 与 InvalidStateError
                    continue

                try:
                    raw_result = await asyncio.wait_for(
                        session.call_tool(
                            item.tool_name,
                            arguments=item.arguments,
                            read_timeout_seconds=item.timeout_sec,
                        ),
                        timeout=item.timeout_sec,
                    )
                    outcome = unpack_mcp_tool_result(
                        item.tool_name,
                        raw_result,
                        expected_model=item.expected_model,
                        allow_scalar_str=item.allow_scalar_str,
                        confirmation_sent=item.confirmation_sent,
                        secret_values=self._secret_values,
                    )
                except BaseException as exc:  # noqa: BLE001 - 任意传输/超时/解包协议异常均触发 FAULTED 雪崩
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    session_fault = self._build_session_fault_dto(exc, phase="call_tool")
                    self._transition_to_faulted(generation_id, session_fault)
                    if not item.response_future.done():
                        item.response_future.set_exception(
                            self._materialize_request_fault(
                                session_fault,
                                tool_name=item.tool_name,
                                confirmation_sent=item.confirmation_sent,
                            )
                        )
                    shutdown_acks.extend(self._drain_queue_with_fault(queue, session_fault))
                    break
                else:
                    if not item.response_future.done():
                        item.response_future.set_result(outcome)
        finally:
            shutdown_requested = True
            # 阶段 3：严格在 Owner Task 自身内执行 AsyncExitStack 退栈回收资源
            try:
                await exit_stack.aclose()
            except BaseException as close_exc:  # noqa: BLE001 - 断连后退栈可能抛出流已关闭错误，不得阻塞收尾
                if isinstance(close_exc, (KeyboardInterrupt, SystemExit)):
                    raise

            # 兜底排空队列，防止任何等待方永久挂起
            fallback_fault = (
                session_fault
                if session_fault is not None
                else self._build_closed_error(tool_name=None, confirmation_sent=False).fault
            )
            shutdown_acks.extend(self._drain_queue_with_fault(queue, fallback_fault))

            if not ready_future.done():
                ready_future.set_exception(
                    self._materialize_request_fault(
                        fallback_fault,
                        tool_name=None,
                        confirmation_sent=False,
                    )
                )

            for ack in shutdown_acks:
                if not ack.done():
                    ack.set_result(None)

    # -------------------------------------------------------------------------
    # 状态跃迁、故障构造与队列排空辅助方法
    # -------------------------------------------------------------------------

    def _transition_to_faulted(
        self,
        generation_id: int,
        fault_dto: GameAdapterFaultDTO,
    ) -> None:
        """在仍属当前代次、未进入关闭态且未记录既有故障根因时，写入脱敏故障并置 `FAULTED`。"""
        if self._generation_id != generation_id:
            return
        if self._state in (McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED):
            return
        if self._state is McpSessionStateEnum.FAULTED and self._last_fault is not None:
            return
        self._last_fault = copy.deepcopy(fault_dto)
        self._state = McpSessionStateEnum.FAULTED

    def _drain_queue_with_fault(
        self,
        queue: asyncio.Queue[_QueuedToolRequest | _ShutdownSentinel],
        fault_dto: GameAdapterFaultDTO,
    ) -> list[asyncio.Future[None]]:
        """非阻塞排空队列中全部待处理项：请求逐条注入独立脱敏异常，哨兵收集回执列表。

        为什么这么做（S1-AC-04 / S1-AC-07）：
            每条排队请求都拥有独立的 `tool_name` 与 `confirmation_sent`，逐条实例化异常
            才能保证故障雪崩时 0 跨请求串扰且 0 协程永久挂起。
        """
        collected_acks: list[asyncio.Future[None]] = []
        while True:
            try:
                queued_item = queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if isinstance(queued_item, _ShutdownSentinel):
                collected_acks.append(queued_item.ack_future)
                continue
            self._pending_request_count = max(0, self._pending_request_count - 1)
            if not queued_item.response_future.done():
                queued_item.response_future.set_exception(
                    self._materialize_request_fault(
                        fault_dto,
                        tool_name=queued_item.tool_name,
                        confirmation_sent=queued_item.confirmation_sent,
                    )
                )
        return collected_acks

    def _build_idle_eof_fault_dto(
        self,
        eof_exc: BaseException | None,
    ) -> GameAdapterFaultDTO:
        """构造空闲期间底层读取流意外 EOF 或传输异常对应的会话级脱敏故障摘要。

        做什么：
            - 当为正常 EOF（`None`、`anyio.EndOfStream`、`EOFError`）时归类为 `MCP_TRANSPORT_EOF`；
            - 当为其他底层传输异常时脱敏异常详情并归类为 `MCP_TRANSPORT_ERROR`。

        为什么这么做（R1-P1-2）：
            空闲期无活跃 `call_tool` 请求时，子进程崩溃或远端流关闭必须立即驱动状态机进入
            `FAULTED` 并回收资源，同时保证 `_last_fault` 不含单请求上下文且完成凭证脱敏。
        """
        if eof_exc is None or isinstance(eof_exc, (anyio.EndOfStream, EOFError)):
            return build_adapter_fault_error(
                code="MCP_TRANSPORT_EOF",
                message="MCP 底层传输通道在空闲期间意外结束（EOF），会话已切入 FAULTED 故障态",
                tool_name=None,
                retryable=True,
                confirmation_sent=False,
                details={
                    "phase": "idle_monitor",
                    "transport": self._config.transport,
                    "exception_type": type(eof_exc).__name__ if eof_exc is not None else "EndOfStream",
                },
                secret_values=self._secret_values,
            ).fault

        leaf_exc, leaf_types = _unwrap_exception_chain(eof_exc)
        safe_exc_text = redact_orchestrator_secrets(str(leaf_exc), self._secret_values).strip()
        details: dict[str, Any] = {
            "phase": "idle_monitor",
            "transport": self._config.transport,
            "exception_type": type(leaf_exc).__name__,
        }
        if len(leaf_types) > 1:
            details["exception_group_types"] = leaf_types
        return build_adapter_fault_error(
            code="MCP_TRANSPORT_ERROR",
            message=(
                f"MCP 底层传输通道在空闲期间发生异常（{type(leaf_exc).__name__}）"
                + (f": {safe_exc_text}" if safe_exc_text else "")
            ),
            tool_name=None,
            retryable=True,
            confirmation_sent=False,
            details=details,
            secret_values=self._secret_values,
        ).fault

    def _build_session_fault_dto(
        self,
        exc: BaseException,
        *,
        phase: str,
    ) -> GameAdapterFaultDTO:
        """把底层传输/超时/协议异常归类并脱敏为会话级 `GameAdapterFaultDTO`。

        做什么：
            先展开 `BaseExceptionGroup`，再按异常类型归类错误码与中文诊断描述，
            经由 `build_adapter_fault_error` 强制脱敏并抹除单次请求上下文（`tool_name=None`,
            `confirmation_sent=False`）。

        为什么这么做（S1-AC-04 / S1-AC-07）：
            `_last_fault` 是会话级根因快照，不得绑定某个特定请求的 `tool_name` 或
            `confirmation_sent`，否则后续请求复用时会造成副作用标记污染。
        """
        if isinstance(exc, GameAdapterFaultError):
            base_fault = exc.fault
            return build_adapter_fault_error(
                code=base_fault.code,
                message=base_fault.message,
                tool_name=None,
                retryable=base_fault.retryable,
                confirmation_sent=False,
                details={**base_fault.details, "phase": phase},
                secret_values=self._secret_values,
            ).fault

        leaf_exc, leaf_types = _unwrap_exception_chain(exc)
        safe_exc_text = redact_orchestrator_secrets(str(leaf_exc), self._secret_values).strip()
        details: dict[str, Any] = {
            "phase": phase,
            "transport": self._config.transport,
            "exception_type": type(leaf_exc).__name__,
        }
        if len(leaf_types) > 1:
            details["exception_group_types"] = leaf_types

        if isinstance(leaf_exc, (TimeoutError, asyncio.TimeoutError, httpx2.TimeoutException)):
            code = "MCP_CONNECT_TIMEOUT" if phase == "connect" else "MCP_CALL_TIMEOUT"
            message = (
                f"MCP {phase} 阶段发生传输超时（{type(leaf_exc).__name__}）"
                + (f": {safe_exc_text}" if safe_exc_text else "")
            )
            retryable = True
        elif isinstance(leaf_exc, MCPError):
            code = "MCP_PROTOCOL_ERROR"
            mcp_code = getattr(leaf_exc, "code", None)
            if mcp_code is not None:
                details["mcp_error_code"] = mcp_code
            message = f"MCP 协议层返回传输/会话异常: {safe_exc_text or type(leaf_exc).__name__}"
            retryable = True
        elif isinstance(leaf_exc, httpx2.HTTPError):
            code = "MCP_HTTP_TRANSPORT_ERROR"
            message = f"MCP streamable-http 传输异常: {safe_exc_text or type(leaf_exc).__name__}"
            retryable = True
        elif isinstance(
            leaf_exc,
            (
                anyio.EndOfStream,
                anyio.BrokenResourceError,
                anyio.ClosedResourceError,
                EOFError,
                BrokenPipeError,
                ConnectionError,
            ),
        ):
            code = "MCP_TRANSPORT_DISCONNECTED"
            message = (
                f"MCP 底层传输通道已断开（{type(leaf_exc).__name__}）"
                + (f": {safe_exc_text}" if safe_exc_text else "")
            )
            retryable = True
        elif isinstance(leaf_exc, OSError):
            code = "MCP_CONNECT_FAILED" if phase == "connect" else "MCP_TRANSPORT_IO_ERROR"
            message = f"MCP 底层 I/O 或子进程异常: {safe_exc_text or type(leaf_exc).__name__}"
            retryable = True
        else:
            code = "MCP_CONNECT_FAILED" if phase == "connect" else "MCP_SESSION_UNEXPECTED_ERROR"
            message = f"MCP 会话在 {phase} 阶段发生未预期异常: {safe_exc_text or type(leaf_exc).__name__}"
            retryable = True

        return build_adapter_fault_error(
            code=code,
            message=message,
            tool_name=None,
            retryable=retryable,
            confirmation_sent=False,
            details=details,
            secret_values=self._secret_values,
        ).fault

    def _materialize_request_fault(
        self,
        session_fault: GameAdapterFaultDTO,
        *,
        tool_name: str | None,
        confirmation_sent: bool,
    ) -> GameAdapterFaultError:
        """把会话级故障模板按指定请求的 `tool_name` 与 `confirmation_sent` 物化为独立脱敏异常。"""
        return build_adapter_fault_error(
            code=session_fault.code,
            message=session_fault.message,
            tool_name=tool_name,
            retryable=session_fault.retryable,
            confirmation_sent=confirmation_sent,
            details=session_fault.details,
            secret_values=self._secret_values,
        )

    def _build_faulted_error(
        self,
        *,
        tool_name: str | None,
        confirmation_sent: bool,
    ) -> GameAdapterFaultError:
        """构造 `FAULTED` 态快速失败异常（拒绝静默重启，附带上次脱敏根因摘要）。"""
        details: dict[str, Any] = {"session_state": McpSessionStateEnum.FAULTED.value}
        if self._last_fault is not None:
            details["last_fault_code"] = self._last_fault.code
            details["last_fault_message"] = self._last_fault.message
        return build_adapter_fault_error(
            code="MCP_SESSION_FAULTED",
            message="MCP 会话处于 FAULTED 故障态，已禁止静默重启；请显式调用 reconnect() 恢复后再试",
            tool_name=tool_name,
            retryable=True,
            confirmation_sent=confirmation_sent,
            details=details,
            secret_values=self._secret_values,
        )

    def _build_closed_error(
        self,
        *,
        tool_name: str | None,
        confirmation_sent: bool,
    ) -> GameAdapterFaultError:
        """构造 `CLOSING` / `CLOSED` 态不可重试快速失败异常。"""
        return build_adapter_fault_error(
            code="MCP_SESSION_CLOSED",
            message=f"MCP 会话已处于 {self._state.value} 态，无法继续执行操作",
            tool_name=tool_name,
            retryable=False,
            confirmation_sent=confirmation_sent,
            details={"session_state": self._state.value},
            secret_values=self._secret_values,
        )

    @staticmethod
    def _consume_finished_task(task: asyncio.Task[None]) -> None:
        """安全消费已完成 Task 的异常状态，避免 Python 输出未检索任务异常告警。"""
        if not task.done() or task.cancelled():
            return
        try:
            task.exception()
        except BaseException:  # noqa: BLE001 - 仅用于抑制未检索告警
            pass

    @staticmethod
    def _dismiss_future(fut: asyncio.Future[Any]) -> None:
        """安全撤销或消费不再等待的 Future，避免 shielded future 出现未检索异常日志。"""
        if not fut.done():
            fut.cancel()
            return
        if not fut.cancelled():
            try:
                fut.exception()
            except BaseException:  # noqa: BLE001 - 仅用于抑制未检索告警
                pass


class _EofMonitoringReadStream:
    """轻量透传只读流代理：在不干扰 `anyio` 流协议的前提下即时捕获 EOF 与读取异常。

    做什么：
        完整转发底层 `read_stream` 的异步迭代（`__aiter__` / `__anext__`）、`receive()`、
        `aclose()`、异步上下文管理器及任意扩展属性；当底层流触发 `StopAsyncIteration`、
        `anyio.EndOfStream` 或非取消类传输异常时，立即回调通知 Owner Task 的事件信号。

    为什么这么做（R1-P1-2）：
        `ClientSession` 内部接收协程在空闲期遇到服务端断开或子进程崩溃时仅静默退出循环，
        不会主动唤醒阻塞在 `queue.get()` 的 Owner Task；通过轻量代理无侵入地监听流结束，
        可在 `stdio`、`streamable-http` 与测试内存流上 100% 通用且零跨 Task CancelScope 风险。
    """

    def __init__(
        self,
        inner: Any,
        *,
        on_eof_or_error: Callable[[BaseException | None], None],
    ) -> None:
        """绑定底层只读流对象与 EOF/异常即时回调。"""
        self._inner = inner
        self._on_eof_or_error = on_eof_or_error
        self._aiter: Any | None = None

    def __aiter__(self) -> _EofMonitoringReadStream:
        """初始化并返回透传异步迭代器自身。"""
        self._aiter = self._inner.__aiter__()
        return self

    async def __anext__(self) -> Any:
        """透传读取下一条消息；若遇 EOF 或传输异常则立即触发回调并原样重抛。"""
        iterator = self._aiter if self._aiter is not None else self._inner
        try:
            return await iterator.__anext__()
        except StopAsyncIteration:
            self._on_eof_or_error(None)
            raise
        except anyio.EndOfStream as exc:
            self._on_eof_or_error(exc)
            raise
        except BaseException as exc:  # noqa: BLE001 - 仅在非取消/非进程退出时上报传输故障
            if not isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
                self._on_eof_or_error(exc)
            raise

    async def receive(self) -> Any:
        """透传 `anyio` 只读流 `receive()`；若遇 `EndOfStream` 或传输异常则触发回调并重抛。"""
        try:
            return await self._inner.receive()
        except anyio.EndOfStream as exc:
            self._on_eof_or_error(exc)
            raise
        except BaseException as exc:  # noqa: BLE001 - 仅在非取消/非进程退出时上报传输故障
            if not isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
                self._on_eof_or_error(exc)
            raise

    async def aclose(self) -> None:
        """透传关闭底层只读流。"""
        await self._inner.aclose()

    async def __aenter__(self) -> _EofMonitoringReadStream:
        """透传进入底层只读流异步上下文并返回代理自身。"""
        await self._inner.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> Any:
        """透传退出底层只读流异步上下文。"""
        return await self._inner.__aexit__(exc_type, exc_val, exc_tb)

    def __getattr__(self, name: str) -> Any:
        """透传底层只读流的其余属性与方法（如 `clone`、`statistics` 等）。"""
        return getattr(self._inner, name)


_HTTP_REDACTED_LOGGER_NAMES: tuple[str, ...] = (
    "mcp.client.streamable_http",
    "httpx2",
    "httpcore",
)
"""`streamable-http` 会话生命周期内需挂载临时凭证脱敏过滤器的标准日志器名称清单。"""


def _sanitize_transport_exception(
    exc: Exception,
    secret_values: tuple[str, ...],
) -> Exception:
    """对底层 HTTP 传输抛出的异常文本执行凭证脱敏，防止退栈日志或调用链泄露明文凭据。

    做什么：
        检查 `str(exc)` 经 `redact_orchestrator_secrets` 脱敏后是否发生变化；
        若未包含任何敏感值则原样返回原异常，若包含敏感值则按同异常类型（或回退类型）
        重建不含明文凭据的新异常对象。

    为什么这么做（R2-P1-4）：
        `mcp 2.3.0` 的 `terminate_session()` 会把 DELETE 终止请求抛出的异常原文写入
        `mcp.client.streamable_http` 的 `WARNING` 日志；在传输包装层源头先脱敏异常文本，
        可与日志 Filter 形成双重保险。
    """
    if not secret_values:
        return exc
    raw_text = str(exc)
    redacted_text = redact_orchestrator_secrets(raw_text, secret_values)
    if redacted_text == raw_text:
        return exc

    if isinstance(exc, httpx2.RequestError):
        request_obj = getattr(exc, "request", None)
        try:
            return type(exc)(redacted_text, request=request_obj)
        except Exception:  # noqa: BLE001 - 子类构造签名不兼容时回退通用传输异常
            return httpx2.TransportError(redacted_text)
    if isinstance(exc, httpx2.HTTPError):
        try:
            return type(exc)(redacted_text)
        except Exception:  # noqa: BLE001 - 子类构造签名不兼容时回退基类
            return httpx2.HTTPError(redacted_text)
    try:
        return type(exc)(redacted_text)
    except Exception:  # noqa: BLE001 - 自定义异常构造签名不兼容时回退 RuntimeError
        return RuntimeError(redacted_text)


class _SecretRedactingLogFilter(logging.Filter):
    """仅作用于单次 HTTP 会话生命周期的轻量日志凭证脱敏过滤器。

    做什么：
        拦截目标日志器发出的每条 `logging.LogRecord`，对 `getMessage()` 格式化结果、
        `exc_text` 以及 `exc_info` 堆栈文本中的本会话 `secret_values` 全部执行
        `redact_orchestrator_secrets` 脱敏，同时返回 `True` 保留日志可见性。

    为什么这么做（R2-P1-4）：
        `logging.Filter` 在记录分发至所有 `Handler`（含测试内存 Handler）之前执行；
        经 `AsyncExitStack.callback` 在退栈末尾自动卸载后，既能彻底阻断 `terminate_session`
        等 SDK 路径的 `WARNING` 日志凭据泄露，又不会持久污染全局日志器。
    """

    def __init__(self, secret_values: tuple[str, ...]) -> None:
        """绑定本会话需脱敏的敏感明文元组。"""
        super().__init__()
        self._secret_values: tuple[str, ...] = secret_values

    def filter(self, record: logging.LogRecord) -> bool:
        """就地脱敏日志消息与异常堆栈中的敏感凭据并放行该条日志。"""
        if not self._secret_values:
            return True

        try:
            formatted_msg = record.getMessage()
        except Exception:  # noqa: BLE001 - 异常格式化参数时退回原始文本脱敏
            formatted_msg = f"{record.msg} {record.args!r}" if record.args else str(record.msg)

        redacted_msg = redact_orchestrator_secrets(formatted_msg, self._secret_values)
        if redacted_msg != formatted_msg:
            record.msg = redacted_msg
            record.args = ()

        if record.exc_text:
            redacted_exc_text = redact_orchestrator_secrets(record.exc_text, self._secret_values)
            if redacted_exc_text != record.exc_text:
                record.exc_text = redacted_exc_text

        if record.exc_info:
            try:
                raw_tb = "".join(traceback.format_exception(*record.exc_info))
            except Exception:  # noqa: BLE001 - 异常信息格式不标准时退回字符串表示
                raw_tb = repr(record.exc_info)
            redacted_tb = redact_orchestrator_secrets(raw_tb, self._secret_values)
            if redacted_tb != raw_tb:
                record.exc_text = redacted_tb
                record.exc_info = None

        return True


class _MonitoringAsyncByteStream(httpx2.AsyncByteStream):
    """监测 `streamable-http` GET SSE 响应字节流读取异常与正常结束的轻量包装流。

    做什么：
        完整透传底层 `AsyncByteStream` 的 `__aiter__()` 与 `aclose()`；
        若流正常迭代完成则回调 `on_stream_completed()` 重置连续失败计数；
        若在读取期间抛出非取消类异常则先脱敏异常文本，回调 `on_stream_error(sanitized_exc)`
        后再抛出脱敏异常。

    为什么这么做（R2-P1-3 / R2-P1-4）：
        真实 `mcp 2.3.0` 的 `handle_get_stream()` 在 GET SSE 流中断并重试耗尽后仅静默退出，
        不会关闭 `ClientSession` 读取流；在字节流层实时捕获断连才能在空闲期驱动 `FAULTED`。
    """

    def __init__(
        self,
        inner: httpx2.AsyncByteStream,
        *,
        secret_values: tuple[str, ...],
        on_stream_completed: Callable[[], None],
        on_stream_error: Callable[[Exception], None],
    ) -> None:
        """绑定底层响应字节流、敏感凭据集合及完成/异常回调。"""
        self._inner = inner
        self._secret_values = secret_values
        self._on_stream_completed = on_stream_completed
        self._on_stream_error = on_stream_error

    async def __aiter__(self):
        """透传异步迭代字节块，并在正常结束或传输异常时触发对应回调。"""
        try:
            async for chunk in self._inner:
                yield chunk
        except Exception as exc:
            sanitized_exc = _sanitize_transport_exception(exc, self._secret_values)
            self._on_stream_error(sanitized_exc)
            if sanitized_exc is exc:
                raise
            raise sanitized_exc from None
        else:
            self._on_stream_completed()

    async def aclose(self) -> None:
        """透传关闭底层异步字节流。"""
        await self._inner.aclose()


class _MonitoringHttpTransport(httpx2.AsyncBaseTransport):
    """`httpx2` 异步传输代理：监测 GET SSE 空闲断连重试耗尽并脱敏传输层异常凭据。

    做什么：
        1. 拦截全部经由 `httpx2.AsyncClient` 发出的异步请求，对非 GET 请求仅执行异常脱敏透传；
        2. 对 `GET` SSE 监听请求区分以下场景：
           - 返回 `405 Method Not Allowed`（服务端合法表示不支持 GET SSE）或 `3xx` 重定向：
             直接放行，绝不计入断连失败；
           - 返回 `200` 且 `Content-Type` 含 `text/event-stream`：对流式响应包装
             `_MonitoringAsyncByteStream`，读取正常结束时清零连续失败计数，读取抛错时递增计数；
           - 返回其他 `4xx`/`5xx` 状态码、非 SSE 200 响应或抛出底层传输异常：递增连续失败计数；
        3. 当非主动关闭期间连续 GET SSE 失败次数达到 `max_get_failures`（与 `mcp 2.3.0`
           `MAX_RECONNECTION_ATTEMPTS` 对齐）时，立即回调 `on_idle_disconnect(exc)` 唤醒 Owner Task。

    为什么这么做（R2-P1-3 / R2-P1-4）：
        同时适配真实 `httpx2.AsyncHTTPTransport` 与测试注入的 `httpx2.MockTransport`，
        在不改动 SDK 源码的前提下精准对齐 `handle_get_stream` 的重试退出边界，且不误伤 `405` 服务端。
    """

    def __init__(
        self,
        inner: httpx2.AsyncBaseTransport,
        *,
        on_idle_disconnect: Callable[[BaseException | None], None],
        is_expected_shutdown: Callable[[], bool],
        secret_values: tuple[str, ...],
        max_get_failures: int,
    ) -> None:
        """绑定底层异步 HTTP 传输、空闲断连回调、关闭态探针、敏感值与重试阈值。"""
        self._inner = inner
        self._on_idle_disconnect = on_idle_disconnect
        self._is_expected_shutdown = is_expected_shutdown
        self._secret_values = secret_values
        self._max_get_failures = max(1, max_get_failures)
        self._consecutive_get_failures: int = 0

    def _record_get_failure(self, exc: BaseException) -> None:
        """在非主动关闭期间累计 GET SSE 连续失败次数，达到阈值时触发空闲断连故障。"""
        if self._is_expected_shutdown():
            return
        self._consecutive_get_failures += 1
        if self._consecutive_get_failures >= self._max_get_failures:
            self._on_idle_disconnect(exc)

    def _reset_get_failures(self) -> None:
        """在 GET SSE 响应流正常结束时重置连续失败计数（与 SDK `attempt = 0` 对齐）。"""
        self._consecutive_get_failures = 0

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        """转发单次异步 HTTP 请求，附加异常凭证脱敏与 GET SSE 空闲断连监测。"""
        is_get_request = request.method.upper() == "GET"
        try:
            response = await self._inner.handle_async_request(request)
        except Exception as exc:
            sanitized_exc = _sanitize_transport_exception(exc, self._secret_values)
            if is_get_request:
                self._record_get_failure(sanitized_exc)
            if sanitized_exc is exc:
                raise
            raise sanitized_exc from None

        if not is_get_request:
            return response

        status_code = response.status_code
        # 405 表示服务端按 MCP 规范显式声明不支持 GET SSE；3xx 为重定向探测，均不计为断连故障
        if status_code == 405 or 300 <= status_code < 400:
            return response

        if status_code >= 400:
            http_err = httpx2.HTTPStatusError(
                f"Streamable HTTP GET SSE 通道返回异常状态码 {status_code}",
                request=request,
                response=response,
            )
            self._record_get_failure(http_err)
            return response

        content_type = (response.headers.get("content-type") or "").lower()
        if "text/event-stream" not in content_type:
            self._record_get_failure(
                httpx2.TransportError(
                    f"Streamable HTTP GET SSE 通道返回非 SSE 响应类型: {content_type or 'unknown'}"
                )
            )
            return response

        if hasattr(response, "_content"):
            self._reset_get_failures()
            return response

        if isinstance(response.stream, httpx2.AsyncByteStream):
            response.stream = _MonitoringAsyncByteStream(
                response.stream,
                secret_values=self._secret_values,
                on_stream_completed=self._reset_get_failures,
                on_stream_error=self._record_get_failure,
            )
        return response

    async def aclose(self) -> None:
        """透传关闭底层异步 HTTP 传输。"""
        await self._inner.aclose()

    async def __aenter__(self) -> _MonitoringHttpTransport:
        """透传进入底层异步 HTTP 传输上下文。"""
        await self._inner.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        """透传退出底层异步 HTTP 传输上下文。"""
        await self._inner.__aexit__(exc_type, exc_val, exc_tb)


def _wrap_http_client_transport(
    http_client: httpx2.AsyncClient,
    *,
    on_idle_disconnect: Callable[[BaseException | None], None],
    is_expected_shutdown: Callable[[], bool],
    secret_values: tuple[str, ...],
    max_get_failures: int,
) -> None:
    """为 `httpx2.AsyncClient` 内部的默认与挂载传输对象套上监测与脱敏代理。

    做什么：
        将 `http_client._transport` 以及 `http_client._mounts` 中的每个 `AsyncBaseTransport`
        就地包装为 `_MonitoringHttpTransport`（已包装则幂等跳过）。

    为什么这么做（R2-P1-3 / R2-P1-4）：
        使生产环境的 `AsyncHTTPTransport` 与测试通过 `create_mcp_http_client` 注入的
        `MockTransport` 均走完全一致的 GET SSE 断连监测与异常脱敏路径。
    """
    default_transport = getattr(http_client, "_transport", None)
    if isinstance(default_transport, httpx2.AsyncBaseTransport) and not isinstance(
        default_transport, _MonitoringHttpTransport
    ):
        http_client._transport = _MonitoringHttpTransport(
            default_transport,
            on_idle_disconnect=on_idle_disconnect,
            is_expected_shutdown=is_expected_shutdown,
            secret_values=secret_values,
            max_get_failures=max_get_failures,
        )

    mounts = getattr(http_client, "_mounts", None)
    if isinstance(mounts, dict):
        for pattern, mounted_transport in list(mounts.items()):
            if isinstance(mounted_transport, httpx2.AsyncBaseTransport) and not isinstance(
                mounted_transport, _MonitoringHttpTransport
            ):
                mounts[pattern] = _MonitoringHttpTransport(
                    mounted_transport,
                    on_idle_disconnect=on_idle_disconnect,
                    is_expected_shutdown=is_expected_shutdown,
                    secret_values=secret_values,
                    max_get_failures=max_get_failures,
                )


class _HttpTransportContextBundle:
    """内部辅助异步上下文：按 LIFO 顺序将日志脱敏 Filter、`httpx2.AsyncClient` 与 `streamable_http_client` 压入 Owner Task 栈。

    做什么：
        在进入时先为 `mcp.client.streamable_http` 等日志器挂载会话级 `_SecretRedactingLogFilter`
        并登记退栈自动卸载回调，再将 `http_client` 托管到 `exit_stack`，最后进入
        `streamable_http_client(...)` 并返回 `(read_stream, write_stream)` 二元组。

    为什么这么做（S1-AC-03 / R2-P1-4）：
        LIFO 逆序退栈保证了 `streamable_http_client` 发送 DELETE 终止请求并输出 `WARNING` 日志时，
        底层 `http_client` 连接池尚未关闭且日志脱敏 Filter 仍在生效；退栈完成后 Filter 自动卸载，
        不留任何全局日志器残留。
    """

    def __init__(
        self,
        *,
        url: str,
        http_client: httpx2.AsyncClient,
        terminate_on_close: bool,
        max_sse_event_size: int,
        secret_values: tuple[str, ...],
        exit_stack: AsyncExitStack,
    ) -> None:
        """绑定 HTTP 客户端、连接参数、敏感凭据集合与所属 Owner Task 的 `AsyncExitStack`。"""
        self._url = url
        self._http_client = http_client
        self._terminate_on_close = terminate_on_close
        self._max_sse_event_size = max_sse_event_size
        self._secret_values = secret_values
        self._exit_stack = exit_stack

    async def __aenter__(self) -> _TransportStreamPair:
        """依次挂载日志脱敏 Filter、托管 `http_client` 与 `streamable_http_client` 并返回流二元组。"""
        if self._secret_values:
            log_filter = _SecretRedactingLogFilter(self._secret_values)
            for logger_name in _HTTP_REDACTED_LOGGER_NAMES:
                target_logger = logging.getLogger(logger_name)
                target_logger.addFilter(log_filter)
                self._exit_stack.callback(target_logger.removeFilter, log_filter)

        client = await self._exit_stack.enter_async_context(self._http_client)
        return await self._exit_stack.enter_async_context(
            streamable_http_client(
                self._url,
                http_client=client,
                terminate_on_close=self._terminate_on_close,
                max_sse_event_size=self._max_sse_event_size,
            )
        )

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        """退栈责任已完全交由外层 `exit_stack` 按 LIFO 逆序托管，此处保持空操作。"""
        return None


__all__: list[str] = [
    "McpSessionManager",
    "McpSessionStateEnum",
]

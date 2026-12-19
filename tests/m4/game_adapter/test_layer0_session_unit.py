"""M4-Pkg1-S1 阶段 Layer 0 `mcp_session.py` 离线纯单元测试（`S1-AC-03/04/05`）。

做什么：
    以 `anyio.create_memory_object_stream` 构造纯离线内存流 JSON-RPC Mock 服务端，
    通过 `McpSessionManager(..., _transport_factory=...)` 注入点驱动真实会话状态机，覆盖：
    1. 显式 `start()` 与首次 `call_tool()` 惰性拉起双路径、`READY` 幂等启动与公开导出契约；
    2. 多协程高并发串行化（>= 10 并发、0 响应错配、服务端实测零重叠）；
    3. `max_pending_requests` 队列背压快速失败且不破坏 `READY` 态；
    4. 受控拒绝态（待确认 / 只读拦截 / 业务拒绝）不破坏会话；
    5. 故障态 `FAULTED` 雪崩排空与 `confirmation_sent` 零串扰（断连 / 超时 / 空闲 EOF / 解包失败）；
    6. 严禁静默重启与显式 `reconnect()` 恢复；
    7. 建连握手超时或失败进入 `FAULTED` 并安全退栈；
    8. 跨 Task 幂等 `aclose()` 与 `CLOSED` 态快败；
    9. 会话层凭证脱敏（异常传播路径零明文泄露）。

为什么这么做（`S1-AC-03` / `S1-AC-04` / `S1-AC-05`）：
    `mcp 2.3.0` 的传输栈基于 `anyio` TaskGroup / CancelScope，真实 `stdio` 子进程与 HTTP 端口
    既慢又不可控；内存流 Mock 服务端能在同一事件循环内精确编排"何时回包、何时断连、何时不回包"，
    从而把故障雪崩、队列背压与跨 Task 关闭等边界变成确定性可复现的离线用例。

实现提示（`mcp 2.3.0` 契约）：
    `ClientSession.call_tool` 在收到带 `structuredContent` 的 `is_error=False` 结果时会自动发起
    `tools/list` 以校验 `outputSchema`，因此 Mock 服务端必须完整处理 `initialize`、
    `notifications/initialized`、`tools/list` 与 `tools/call` 四类消息，并以
    `mcp.shared.message.SessionMessage` 包裹 `mcp_types.JSONRPCResponse` 回写。

依赖边界：
    本文件仅使用标准库、`pytest`、`anyio`、`mcp` 公开类型与 `civ5_agent_console` 公开契约；
    不启动子进程、不占用网络端口、不读写仓库内任何文件。
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable

import anyio
import pytest
from mcp.shared.message import SessionMessage
from mcp_types import JSONRPCNotification, JSONRPCRequest, JSONRPCResponse

import civ5_agent_console.orchestrator.game_adapter as game_adapter_package
from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterTransportConfig,
    McpOutcomeKind,
    McpSessionManager,
    McpSessionStateEnum,
    StdioTransportConfig,
)
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError

# -----------------------------------------------------------------------------
# 一、 常量与 Mock 服务端基础设施
# -----------------------------------------------------------------------------

HANDSHAKE_PROTOCOL_VERSION = "2025-06-18"
"""Mock 服务端在 `initialize` 中回执的握手协议版本（须属 `HANDSHAKE_PROTOCOL_VERSIONS`）。"""

CONFIG_ENV_SECRET = "session-env-secret-7788"
"""注入 `stdio.env` 的凭据明文，用于验证会话层脱敏。"""

CONFIG_EXTRA_SECRET = "session-extra-secret-9911"
"""通过 `extra_secret_values` 注入的额外凭据明文。"""

CONFIG_URL_SECRET = "session-url-pass-3355"
"""注入故障消息 URL userinfo 中的口令明文（同样须登记进脱敏清单）。"""

SESSION_SECRETS: tuple[str, ...] = (CONFIG_ENV_SECRET, CONFIG_EXTRA_SECRET)
"""会话层必须零明文泄露的凭据集合。"""

REGISTERED_TOOLS: tuple[str, ...] = (
    "get_state",
    "execute_unit_action",
    "save_turn_snapshot",
    "slow_tool",
    "bad_tool",
    "infra_tool",
    "queue_tool",
)
"""Mock 服务端 `tools/list` 对外声明的工具名集合（覆盖本文件用到的全部工具）。"""


@dataclass(frozen=True)
class Reply:
    """Mock 服务端对单次 `tools/call` 的可编排处置脚本。

    属性：
        action: `result`（正常回包）、`hang`（永不回包）、`close`（关闭下行流模拟断连）。
        payload: `action="result"` 时写入 `structuredContent` 的结构化载荷。
        text: `action="result"` 时写入文本块的原始文本（可与 `payload` 二选一）。
        is_error: 结果是否标记为 `isError=True`。
        delay_sec: 回包前的模拟耗时（用于测量串行化与制造排队窗口）。
    """

    action: str = "result"
    payload: dict[str, Any] | None = None
    text: str | None = None
    is_error: bool = False
    delay_sec: float = 0.0


def ok_reply(payload: dict[str, Any], *, delay_sec: float = 0.0) -> Reply:
    """构造"结构化载荷正常回包"的处置脚本。

    参数：
        payload: 写入 `structuredContent` 的载荷。
        delay_sec: 回包前模拟耗时（秒）。

    返回：
        对应的 `Reply`。
    """
    return Reply(payload=payload, delay_sec=delay_sec)


def error_text_reply(code: str, *, message: str = "底层业务拒绝", details: Any = None) -> Reply:
    """构造"文本块内含标准 `ToolErrorDTO` JSON 且 `isError=True`"的处置脚本。

    参数：
        code: `ToolErrorDTO.code`。
        message: `ToolErrorDTO.message`。
        details: `ToolErrorDTO.details`。

    返回：
        对应的 `Reply`。
    """
    body = {"ok": False, "code": code, "message": message, "details": details or {}}
    return Reply(text=json.dumps(body, ensure_ascii=False), is_error=True)


def raw_error_reply(raw_text: str) -> Reply:
    """构造"`isError=True` 且文本块为非 JSON 纯文本"的处置脚本。

    参数：
        raw_text: 非标准错误文本。

    返回：
        对应的 `Reply`。
    """
    return Reply(text=raw_text, is_error=True)


def scalar_reply(text: str) -> Reply:
    """构造"标量字符串回包"的处置脚本（模拟 `save_turn_snapshot` 的裸路径返回）。

    参数：
        text: 标量文本。

    返回：
        对应的 `Reply`。
    """
    return Reply(text=text)


@dataclass
class ToolCallRecord:
    """Mock 服务端记录的单个 `tools/call` 执行区间（用于验证严格串行无重叠）。

    属性：
        tool_name: 被调用工具名。
        arguments: 调用入参。
        started_at: 进入处理的单调时钟时刻。
        ended_at: 完成处理的单调时钟时刻（未完成时为 `None`）。
    """

    tool_name: str
    arguments: dict[str, Any]
    started_at: float
    ended_at: float | None = None


class MemoryMcpServer:
    """纯离线内存流 MCP JSON-RPC Mock 服务端。

    做什么：
        消费客户端写入的 `SessionMessage`，按 `initialize` / `tools/list` / `tools/call`
        三类请求回写 JSON-RPC 响应，并记录每次工具调用的时间区间与并发重叠次数。

    为什么这么做（`S1-AC-03`）：
        会话层的"严格串行化"与"故障雪崩零串扰"只能由服务端侧实测数据佐证，
        单看客户端返回顺序无法排除底层并发发送。

    属性：
        calls: 已处理的工具调用记录列表。
        methods: 依次收到的 JSON-RPC 方法名（含 `initialize` / `tools/list`）。
        overlap_count: 观测到的并发重叠次数（期望恒为 0）。
    """

    def __init__(self, handler: Callable[[str, dict[str, Any]], Reply] | None = None) -> None:
        """绑定工具调用处置脚本，并初始化全部观测计数器。

        参数：
            handler: 接收 `(工具名, 入参)` 并返回 `Reply` 的处置函数；缺省为回显 `arguments`。
        """
        self._handler: Callable[[str, dict[str, Any]], Reply] = handler or (
            lambda name, arguments: ok_reply(dict(arguments))
        )
        self.calls: list[ToolCallRecord] = []
        self.methods: list[str] = []
        self.overlap_count: int = 0
        self._active_calls: int = 0

    async def run(self, recv: Any, send: Any) -> None:
        """主循环：逐条消费客户端消息并按方法分派响应。

        参数：
            recv: 客户端→服务端的 `anyio` 内存接收流。
            send: 服务端→客户端的 `anyio` 内存发送流。
        """
        async for session_message in recv:
            message = session_message.message
            if isinstance(message, JSONRPCNotification):
                self.methods.append(message.method)
                continue
            if not isinstance(message, JSONRPCRequest):
                continue
            self.methods.append(message.method)
            if message.method == "initialize":
                await self._send(
                    send,
                    message.id,
                    {
                        "protocolVersion": HANDSHAKE_PROTOCOL_VERSION,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "memory-mock", "version": "0.0.1"},
                    },
                )
            elif message.method == "tools/list":
                await self._send(
                    send,
                    message.id,
                    {
                        "tools": [
                            {"name": name, "inputSchema": {"type": "object", "properties": {}}}
                            for name in REGISTERED_TOOLS
                        ]
                    },
                )
            elif message.method == "tools/call":
                delivered = await self._handle_tool_call(message, send)
                if not delivered:
                    return
            else:
                await self._send(send, message.id, {})

    async def _handle_tool_call(self, message: JSONRPCRequest, send: Any) -> bool:
        """处理单次 `tools/call` 并回写结果；返回 `False` 表示已主动断开连接。

        参数：
            message: `tools/call` 请求消息。
            send: 服务端→客户端的发送流。

        返回：
            `True` 表示连接仍可继续，`False` 表示已模拟断连并应退出主循环。
        """
        params = message.params or {}
        tool_name = str(params.get("name"))
        arguments = params.get("arguments") or {}
        started_at = asyncio.get_running_loop().time()
        record = ToolCallRecord(tool_name=tool_name, arguments=dict(arguments), started_at=started_at)
        self.calls.append(record)

        self._active_calls += 1
        if self._active_calls > 1:
            self.overlap_count += 1
        try:
            reply = self._handler(tool_name, dict(arguments))
            if reply.delay_sec > 0:
                await asyncio.sleep(reply.delay_sec)
            if reply.action == "hang":
                return True
            if reply.action == "close":
                await send.aclose()
                return False
            await self._send(send, message.id, self._build_result(reply))
            return True
        finally:
            self._active_calls -= 1
            record.ended_at = asyncio.get_running_loop().time()

    @staticmethod
    def _build_result(reply: Reply) -> dict[str, Any]:
        """把 `Reply` 转换为 MCP `CallToolResult` 线格式字典。

        参数：
            reply: 处置脚本。

        返回：
            可直接放入 JSON-RPC `result` 字段的字典。
        """
        if reply.is_error:
            return {
                "content": [{"type": "text", "text": reply.text or ""}],
                "isError": True,
            }
        if reply.text is not None:
            return {
                "content": [{"type": "text", "text": reply.text}],
                "isError": False,
            }
        payload = reply.payload if reply.payload is not None else {}
        return {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "structuredContent": payload,
            "isError": False,
        }

    @staticmethod
    async def _send(send: Any, request_id: Any, result: dict[str, Any]) -> None:
        """把单个 JSON-RPC 成功响应包装为 `SessionMessage` 并写入发送流。

        参数：
            send: 服务端→客户端的发送流。
            request_id: 对应请求的 JSON-RPC id。
            result: 响应载荷字典。
        """
        await send.send(
            SessionMessage(message=JSONRPCResponse(jsonrpc="2.0", id=request_id, result=result))
        )


class MemoryTransportHarness:
    """把 `MemoryMcpServer` 包装为 `McpSessionManager._transport_factory` 注入点。

    做什么：
        每被调用一次即派生一代全新内存流与服务端任务，并累计代次数；
        同时暴露 `drop_latest_connection()` 以模拟空闲期底层读流 EOF。

    为什么这么做（`S1-AC-04`）：
        "故障态严禁静默重启"必须通过 `_transport_factory` 的调用计数证明，
        单看会话状态不足以排除后台悄悄重建连接。

    属性：
        generation_count: 工厂被调用次数（等价于底层建连代次）。
        servers: 各代 `MemoryMcpServer` 实例列表。
    """

    def __init__(self, handler: Callable[[str, dict[str, Any]], Reply] | None = None) -> None:
        """绑定可选处置脚本并初始化代次计数。

        参数：
            handler: 接收 `(工具名, 入参)` 的处置函数；缺省回显 `arguments`。
        """
        self._handler = handler
        self.generation_count: int = 0
        self.servers: list[MemoryMcpServer] = []
        self._server_send_streams: list[Any] = []

    @property
    def current_server(self) -> MemoryMcpServer:
        """返回最近一代 `MemoryMcpServer`（尚未建连时抛出断言错误）。"""
        assert self.servers, "尚未建立任何一代内存流传输"
        return self.servers[-1]

    @asynccontextmanager
    async def factory(self, config: GameAdapterTransportConfig) -> AsyncIterator[tuple[Any, Any]]:
        """构建一代内存流传输上下文（严格对应 `_transport_factory` 协议）。

        参数：
            config: 会话传入的传输配置（Mock 场景下不参与实际建连）。

        生成：
            `(read_stream, write_stream)` 二元组，形态与真实传输一致。
        """
        self.generation_count += 1
        server = MemoryMcpServer(self._handler)
        self.servers.append(server)

        client_to_server_send, client_to_server_recv = anyio.create_memory_object_stream(0)
        server_to_client_send, server_to_client_recv = anyio.create_memory_object_stream(0)
        self._server_send_streams.append(server_to_client_send)

        server_task = asyncio.get_running_loop().create_task(
            server.run(client_to_server_recv, server_to_client_send)
        )
        try:
            yield server_to_client_recv, client_to_server_send
        finally:
            # 先关两端发送流让服务端主循环自然退出，再回收接收端，避免 anyio 内存流
            # 未关闭析构时抛出的 ResourceWarning（`-W error` 下会升级为用例失败）。
            for stream in (client_to_server_send, server_to_client_send):
                try:
                    await stream.aclose()
                except Exception:  # noqa: BLE001 - 断连模拟下重复关闭属正常路径
                    pass
            await asyncio.gather(server_task, return_exceptions=True)
            for stream in (client_to_server_recv, server_to_client_recv):
                try:
                    await stream.aclose()
                except Exception:  # noqa: BLE001 - 断连模拟下重复关闭属正常路径
                    pass

    async def drop_latest_connection(self) -> None:
        """关闭最近一代服务端下行流，模拟空闲期底层读流 EOF。

        做什么：
            关闭服务端→客户端发送流，使客户端接收循环读到流结束（等价于子进程崩溃或
            远端连接被单方面断开）。
        """
        assert self._server_send_streams, "尚未建立任何一代内存流传输"
        try:
            await self._server_send_streams[-1].aclose()
        except Exception:  # noqa: BLE001 - 已关闭时保持幂等
            pass


def build_config(**overrides: Any) -> GameAdapterTransportConfig:
    """构造带凭据的合法双传输聚合配置（默认 `stdio`）。

    参数：
        overrides: 透传给 `GameAdapterTransportConfig` 的字段覆盖值。

    返回：
        含 `env` 与 `extra_secret_values` 两路凭据的聚合配置。
    """
    payload: dict[str, Any] = {
        "transport": "stdio",
        "stdio": StdioTransportConfig(
            command="placeholder-python",
            args=("-m", "civ5_agent_console.mcp_server"),
            env={"CIV5_MCP_API_TOKEN": CONFIG_ENV_SECRET, "PLAYER_ID": "1"},
        ),
        "extra_secret_values": (CONFIG_EXTRA_SECRET,),
    }
    payload.update(overrides)
    return GameAdapterTransportConfig(**payload)


def build_manager(
    handler: Callable[[str, dict[str, Any]], Reply] | None = None,
    *,
    harness: MemoryTransportHarness | None = None,
    **config_overrides: Any,
) -> tuple[McpSessionManager, MemoryTransportHarness]:
    """构造绑定内存流 Mock 传输的会话管理器。

    参数：
        handler: 工具调用处置脚本。
        harness: 可复用的传输夹具（为 `None` 时新建）。
        config_overrides: 透传给 `build_config` 的配置覆盖值。

    返回：
        `(会话管理器, 内存流传输夹具)`。
    """
    active_harness = harness if harness is not None else MemoryTransportHarness(handler)
    manager = McpSessionManager(build_config(**config_overrides), _transport_factory=active_harness.factory)
    return manager, active_harness


async def wait_for_state(
    manager: McpSessionManager,
    expected: McpSessionStateEnum,
    *,
    timeout_sec: float = 2.0,
) -> None:
    """轮询等待会话进入指定状态（用于空闲 EOF 等异步跃迁断言）。

    参数：
        manager: 目标会话管理器。
        expected: 期望状态。
        timeout_sec: 最长等待秒数。

    异常：
        AssertionError: 超时仍未进入期望状态。
    """
    deadline = asyncio.get_running_loop().time() + timeout_sec
    while asyncio.get_running_loop().time() < deadline:
        if manager.state is expected:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"会话未在 {timeout_sec}s 内进入 {expected.value} 态，当前为 {manager.state.value}")


def assert_no_plaintext(text: str, secrets: tuple[str, ...] = SESSION_SECRETS) -> None:
    """断言给定文本不残留任何会话层凭据明文。

    参数：
        text: 待检查文本。
        secrets: 必须零残留的凭据集合。
    """
    leaked = [secret for secret in secrets if secret and secret in text]
    assert leaked == [], f"会话层检测到明文凭据残留: {leaked}"


async def close_quietly(manager: McpSessionManager) -> None:
    """尽力关闭会话，屏蔽测试收尾阶段的二次关闭异常。

    参数：
        manager: 待关闭的会话管理器。
    """
    try:
        await manager.aclose()
    except GameAdapterFaultError:
        pass


# -----------------------------------------------------------------------------
# 二、 公开导出契约与双路径启动
# -----------------------------------------------------------------------------


def test_package_exports_exactly_eleven_public_symbols() -> None:
    """验证 `game_adapter.__init__` 的 11 项公开导出与 `__all__` 完全一致且可用。"""
    expected = {
        "GameAdapterTransportConfig",
        "McpTransportModeLiteral",
        "StdioTransportConfig",
        "StreamableHttpTransportConfig",
        "McpOutcomeKind",
        "McpToolCallOutcome",
        "build_adapter_fault_error",
        "build_remediation_hint",
        "unpack_mcp_tool_result",
        "McpSessionManager",
        "McpSessionStateEnum",
    }
    assert set(game_adapter_package.__all__) == expected
    assert len(game_adapter_package.__all__) == 11
    for name in game_adapter_package.__all__:
        assert getattr(game_adapter_package, name) is not None


@pytest.mark.asyncio
async def test_first_call_lazily_starts_session() -> None:
    """验证未显式 `start()` 时首次 `call_tool()` 会自动惰性拉起会话并完成握手。"""
    manager, harness = build_manager()
    try:
        assert manager.state is McpSessionStateEnum.IDLE
        outcome = await manager.call_tool("get_state", {"scope": "empire"})
        assert outcome.kind is McpOutcomeKind.OK
        assert outcome.raw_payload == {"scope": "empire"}
        assert manager.state is McpSessionStateEnum.READY
        assert manager.is_ready is True
        assert harness.generation_count == 1
        assert harness.current_server.methods[0] == "initialize"
        assert "notifications/initialized" in harness.current_server.methods
    finally:
        await close_quietly(manager)


@pytest.mark.asyncio
async def test_explicit_start_is_idempotent_when_ready() -> None:
    """验证显式 `start()` 可重复调用且 `READY` 态下不会重复派生子连接。"""
    manager, harness = build_manager()
    try:
        await manager.start()
        assert manager.state is McpSessionStateEnum.READY
        await manager.start()
        await manager.start()
        assert harness.generation_count == 1
        outcome = await manager.call_tool("get_state", {})
        assert outcome.kind is McpOutcomeKind.OK
    finally:
        await close_quietly(manager)


@pytest.mark.asyncio
async def test_context_manager_starts_and_closes_session() -> None:
    """验证 `async with McpSessionManager(...)` 进入即启动、退出即幂等关闭。"""
    harness = MemoryTransportHarness()
    manager = McpSessionManager(build_config(), _transport_factory=harness.factory)
    async with manager:
        assert manager.state is McpSessionStateEnum.READY
        outcome = await manager.call_tool("get_state", {})
        assert outcome.kind is McpOutcomeKind.OK
    assert manager.state is McpSessionStateEnum.CLOSED
    assert manager.is_closed is True


# -----------------------------------------------------------------------------
# 三、 多协程高并发串行化
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_calls_are_strictly_serialized() -> None:
    """验证 12 个并发协程调用不同工具时 0 异常、0 响应错配、服务端实测零重叠。

    做什么：
        每个协程携带唯一 `seq` 入参，服务端按 `seq` 原样回显；同时服务端在每次处理期间
        统计活动调用数，若出现并发即累计 `overlap_count`。
    """
    total = 12

    def handler(tool_name: str, arguments: dict[str, Any]) -> Reply:
        """按入参 `seq` 回显唯一载荷，并制造可观测的处理耗时。"""
        return ok_reply({"tool": tool_name, "seq": arguments["seq"]}, delay_sec=0.01)

    manager, harness = build_manager(handler)
    try:
        await manager.start()
        outcomes = await asyncio.gather(
            *(
                manager.call_tool("get_state", {"seq": index})
                for index in range(total)
            )
        )
        server = harness.current_server
        assert len(outcomes) == total
        for index, outcome in enumerate(outcomes):
            assert outcome.kind is McpOutcomeKind.OK
            assert outcome.raw_payload == {"tool": "get_state", "seq": index}, "响应与请求发生错配"
        assert len(server.calls) == total
        assert server.overlap_count == 0, "服务端观测到并发重叠，串行化失效"
        for record in server.calls:
            assert record.ended_at is not None
        ordered = sorted(server.calls, key=lambda record: record.started_at)
        for previous, current in zip(ordered, ordered[1:]):
            assert previous.ended_at is not None
            assert previous.ended_at <= current.started_at, "服务端处理区间出现重叠"
        assert manager.state is McpSessionStateEnum.READY
    finally:
        await close_quietly(manager)


# -----------------------------------------------------------------------------
# 四、 队列背压限流
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_queue_full_rejects_without_breaking_session() -> None:
    """验证队列容量满时确定性抛 `MCP_REQUEST_QUEUE_FULL`（透传确认标记）且会话保持 `READY`。

    做什么：
        把 `max_pending_requests` 压到 1，并让服务端首个请求延迟 0.2s 回包；
        其余协程在队列尚未被消费的窗口内必然撞上容量上限。
    """
    manager, harness = build_manager(
        lambda tool_name, arguments: ok_reply({"ok": True}, delay_sec=0.2),
        max_pending_requests=1,
    )
    try:
        await manager.start()
        results = await asyncio.gather(
            *(manager.call_tool("queue_tool", {"seq": index}, confirmation_sent=True) for index in range(4)),
            return_exceptions=True,
        )
        faults = [item for item in results if isinstance(item, GameAdapterFaultError)]
        successes = [item for item in results if not isinstance(item, BaseException)]
        assert faults, "队列容量为 1 时并发 4 个请求必须至少拒绝一个"
        for fault in faults:
            assert fault.code == "MCP_REQUEST_QUEUE_FULL"
            assert fault.retryable is True
            assert fault.confirmation_sent is True, "队列满故障必须精确透传本次请求的确认标记"
            assert fault.fault.tool_name == "queue_tool"
        assert all(item.kind is McpOutcomeKind.OK for item in successes)
        assert manager.state is McpSessionStateEnum.READY, "队列满属于快速失败，不得破坏 READY 态"
        assert manager.last_fault is None
        assert harness.generation_count == 1
        follow_up = await manager.call_tool("get_state", {"seq": 99})
        assert follow_up.kind is McpOutcomeKind.OK
    finally:
        await close_quietly(manager)


# -----------------------------------------------------------------------------
# 五、 受控拒绝态不破坏会话
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_controlled_rejections_keep_session_ready() -> None:
    """验证待确认 / 只读拦截 / 业务拒绝三类受控态返回后会话仍 `READY` 且可继续调用。"""
    confirm_payload = {
        "requires_confirmation": True,
        "status": "CONFIRMATION_REQUIRED",
        "tool_name": "execute_unit_action",
        "risk_category": "UNIT_MISSION_HIGH_RISK",
        "confirm_token": "token-xyz",
        "expires_at_epoch": 1_900_000_000.0,
        "ttl_sec": 60.0,
        "action_summary": "向 (3, 4) 发起攻击",
    }
    blocked_payload = {
        "executed": False,
        "blocked_by": "READ_ONLY_MODE",
        "tool_name": "execute_unit_action",
        "error_reason": "只读模式已拦截写工具",
    }

    def handler(tool_name: str, arguments: dict[str, Any]) -> Reply:
        """按工具名返回三类受控拒绝之一或正常结果。"""
        if tool_name == "slow_tool":
            return ok_reply(confirm_payload)
        if tool_name == "bad_tool":
            return ok_reply(blocked_payload)
        if tool_name == "infra_tool":
            return error_text_reply("UNIT_NOT_FOUND", message="单位不存在")
        return ok_reply({"turn": arguments.get("turn", 1)})

    manager, harness = build_manager(handler)
    try:
        await manager.start()
        confirm_outcome = await manager.call_tool("slow_tool", {})
        assert confirm_outcome.kind is McpOutcomeKind.CONFIRM_REQUIRED
        assert confirm_outcome.confirm_required is not None
        assert manager.state is McpSessionStateEnum.READY

        blocked_outcome = await manager.call_tool("bad_tool", {})
        assert blocked_outcome.kind is McpOutcomeKind.READ_ONLY_BLOCKED
        assert blocked_outcome.read_only_blocked is not None
        assert manager.state is McpSessionStateEnum.READY

        rejected_outcome = await manager.call_tool("infra_tool", {})
        assert rejected_outcome.kind is McpOutcomeKind.BUSINESS_REJECTED
        assert rejected_outcome.tool_error is not None
        assert rejected_outcome.remediation_hint.strip()
        assert manager.state is McpSessionStateEnum.READY

        final_outcome = await manager.call_tool("get_state", {"turn": 7})
        assert final_outcome.kind is McpOutcomeKind.OK
        assert final_outcome.raw_payload == {"turn": 7}
        assert manager.last_fault is None
        assert harness.generation_count == 1, "受控拒绝态不得触发重建连接"
    finally:
        await close_quietly(manager)


# -----------------------------------------------------------------------------
# 六、 故障态雪崩排空与 `confirmation_sent` 零串扰
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_disconnect_avalanche_drains_queue_without_crosstalk() -> None:
    """场景 A：执行中底层管道断连时，当前请求 + 3 个排队请求全部快速失败且零串扰。

    做什么：
        首个请求命中 `close` 处置（服务端主动断开下行流），其余三个请求在排队窗口内入队；
        逐条核验每条异常的错误码、工具名与 `confirmation_sent` 与各自请求精确对应。
    """
    request_plan: tuple[tuple[str, bool, dict[str, Any]], ...] = (
        ("execute_unit_action", True, {"unit": 7}),
        ("get_state", False, {"scope": "empire"}),
        ("slow_tool", True, {"goal": "plan"}),
        ("infra_tool", False, {"reason": "check"}),
    )

    def handler(tool_name: str, arguments: dict[str, Any]) -> Reply:
        """首个请求模拟断连，其余请求正常回包（正常回包必然因断连而失败）。"""
        if tool_name == "execute_unit_action":
            return Reply(action="close")
        return ok_reply({"echo": tool_name})

    manager, harness = build_manager(handler, default_call_timeout_sec=10.0)
    try:
        await manager.start()
        tasks = [
            asyncio.create_task(
                manager.call_tool(
                    tool_name,
                    arguments,
                    timeout_sec=5.0,
                    confirmation_sent=confirmation_sent,
                )
            )
            for tool_name, confirmation_sent, arguments in request_plan
        ]
        started_at = time.monotonic()
        results = await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True),
            timeout=1.5,
        )
        elapsed_sec = time.monotonic() - started_at
        assert elapsed_sec < 1.5, f"断连雪崩排空耗时 {elapsed_sec:.3f}s，不能被动等待单次请求超时"

        assert all(isinstance(item, GameAdapterFaultError) for item in results), "断连后全部请求必须快速失败"
        for (tool_name, confirmation_sent, _arguments), error in zip(request_plan, results):
            assert isinstance(error, GameAdapterFaultError)
            assert error.code, "雪崩排空异常必须携带确定性错误码"
            assert error.fault.tool_name == tool_name, f"{tool_name} 的故障串扰到其他请求"
            assert error.confirmation_sent is confirmation_sent, f"{tool_name} 的确认标记发生串扰"
            assert error.fault.confirmation_sent is confirmation_sent
            assert_no_plaintext(str(error))

        assert manager.state is McpSessionStateEnum.FAULTED
        assert manager.last_fault is not None
        assert manager.last_fault.tool_name is None, "会话级根因快照不得绑定单次请求上下文"
        assert manager.last_fault.confirmation_sent is False
        assert harness.generation_count == 1, "故障后严禁静默重启底层连接"
    finally:
        await close_quietly(manager)


@pytest.mark.asyncio
async def test_call_timeout_drives_faulted_and_drains_queue() -> None:
    """场景 B：单次调用超时失步触发 `FAULTED` 并雪崩排空排队请求。"""

    def handler(tool_name: str, arguments: dict[str, Any]) -> Reply:
        """超时工具永不回包，其余工具正常回包。"""
        if tool_name == "slow_tool":
            return Reply(action="hang")
        return ok_reply({"echo": tool_name})

    manager, _harness = build_manager(handler)
    try:
        await manager.start()
        tasks = [
            asyncio.create_task(manager.call_tool("slow_tool", {"seq": 0}, timeout_sec=0.2, confirmation_sent=True)),
            asyncio.create_task(
                manager.call_tool("get_state", {"seq": 1}, timeout_sec=5.0, confirmation_sent=False)
            ),
            asyncio.create_task(
                manager.call_tool("bad_tool", {"seq": 2}, timeout_sec=5.0, confirmation_sent=True)
            ),
            asyncio.create_task(
                manager.call_tool("infra_tool", {"seq": 3}, timeout_sec=5.0, confirmation_sent=False)
            ),
        ]
        started_at = time.monotonic()
        results = await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True),
            timeout=1.5,
        )
        elapsed_sec = time.monotonic() - started_at
        assert elapsed_sec < 1.5, f"超时雪崩排空耗时 {elapsed_sec:.3f}s，不能被动等待排队请求超时"

        first = results[0]
        assert isinstance(first, GameAdapterFaultError)
        assert first.code == "MCP_CALL_TIMEOUT"
        assert first.fault.tool_name == "slow_tool"
        assert first.confirmation_sent is True

        for (tool_name, confirmation_sent), error in zip(
            (("get_state", False), ("bad_tool", True), ("infra_tool", False)),
            results[1:],
        ):
            assert isinstance(error, GameAdapterFaultError), f"{tool_name} 排队请求必须被雪崩排空"
            assert error.fault.tool_name == tool_name
            assert error.confirmation_sent is confirmation_sent

        assert manager.state is McpSessionStateEnum.FAULTED
        assert manager.last_fault is not None
        assert manager.last_fault.code == "MCP_CALL_TIMEOUT"
    finally:
        await close_quietly(manager)


@pytest.mark.asyncio
async def test_idle_transport_eof_drives_faulted() -> None:
    """场景 C：空闲期底层读流 EOF 主动触发会话跃迁 `FAULTED`。"""
    manager, harness = build_manager()
    try:
        await manager.start()
        assert manager.state is McpSessionStateEnum.READY
        await harness.drop_latest_connection()
        await wait_for_state(manager, McpSessionStateEnum.FAULTED)
        assert manager.last_fault is not None
        assert manager.last_fault.code == "MCP_TRANSPORT_EOF"
        assert manager.last_fault.tool_name is None
    finally:
        await close_quietly(manager)


@pytest.mark.asyncio
async def test_owner_task_unpack_failure_drives_faulted() -> None:
    """场景 D：Owner Task 内解包失败（协议载荷损坏）按既定契约置 `FAULTED`。"""
    manager, harness = build_manager(lambda tool_name, arguments: raw_error_reply("connection reset by peer"))
    try:
        await manager.start()
        with pytest.raises(GameAdapterFaultError) as exc_info:
            await manager.call_tool("bad_tool", {}, confirmation_sent=True)
        assert exc_info.value.code == "MCP_PROTOCOL_PAYLOAD_CORRUPTED"
        assert exc_info.value.fault.tool_name == "bad_tool"
        assert exc_info.value.confirmation_sent is True
        assert manager.state is McpSessionStateEnum.FAULTED
        assert manager.last_fault is not None
        assert manager.last_fault.code == "MCP_PROTOCOL_PAYLOAD_CORRUPTED"
        assert harness.generation_count == 1
    finally:
        await close_quietly(manager)


@pytest.mark.asyncio
async def test_owner_task_infra_code_drives_faulted() -> None:
    """场景 D 补充：M2 基础设施故障码在 Owner Task 内直接置 `FAULTED` 并保留错误码。"""
    manager, _harness = build_manager(
        lambda tool_name, arguments: error_text_reply("BRIDGE_UNAVAILABLE", message="桥接不可用")
    )
    try:
        await manager.start()
        with pytest.raises(GameAdapterFaultError) as exc_info:
            await manager.call_tool("infra_tool", {}, confirmation_sent=False)
        assert exc_info.value.code == "BRIDGE_UNAVAILABLE"
        assert exc_info.value.retryable is True
        assert manager.state is McpSessionStateEnum.FAULTED
        assert manager.last_fault is not None
        assert manager.last_fault.code == "BRIDGE_UNAVAILABLE"
    finally:
        await close_quietly(manager)


# -----------------------------------------------------------------------------
# 七、 严禁静默重启与显式 `reconnect()` 恢复
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_faulted_state_blocks_restart_and_reconnect_recovers() -> None:
    """验证 `FAULTED` 态下调用与启动均快速失败且不重建连接，`reconnect()` 后完全恢复。"""
    state = {"broken": True}

    def handler(tool_name: str, arguments: dict[str, Any]) -> Reply:
        """按可变开关在"基础设施故障"与"正常结果"之间切换。"""
        if state["broken"]:
            return error_text_reply("INTERNAL_ERROR", message="内部错误")
        return ok_reply({"turn": 5})

    manager, harness = build_manager(handler)
    try:
        await manager.start()
        with pytest.raises(GameAdapterFaultError) as first_fault:
            await manager.call_tool("get_state", {}, confirmation_sent=True)
        assert first_fault.value.code == "INTERNAL_ERROR"
        assert manager.state is McpSessionStateEnum.FAULTED
        generations_after_fault = harness.generation_count

        started_at = time.monotonic()
        with pytest.raises(GameAdapterFaultError) as call_guard:
            await asyncio.wait_for(
                manager.call_tool("get_state", {}, timeout_sec=5.0, confirmation_sent=True),
                timeout=0.5,
            )
        elapsed_sec = time.monotonic() - started_at
        assert elapsed_sec < 0.5, f"FAULTED 态 call_tool 耗时 {elapsed_sec:.3f}s，未满足快速失败上限"
        assert call_guard.value.code == "MCP_SESSION_FAULTED"
        assert call_guard.value.retryable is True
        assert call_guard.value.confirmation_sent is True
        assert call_guard.value.fault.details["last_fault_code"] == "INTERNAL_ERROR"

        started_at = time.monotonic()
        with pytest.raises(GameAdapterFaultError) as start_guard:
            await asyncio.wait_for(manager.start(), timeout=0.5)
        elapsed_sec = time.monotonic() - started_at
        assert elapsed_sec < 0.5, f"FAULTED 态 start 耗时 {elapsed_sec:.3f}s，未满足快速失败上限"
        assert start_guard.value.code == "MCP_SESSION_FAULTED"
        assert harness.generation_count == generations_after_fault, "FAULTED 态严禁静默重建连接"

        state["broken"] = False
        await manager.reconnect()
        assert manager.state is McpSessionStateEnum.READY
        assert manager.last_fault is None, "显式重连成功后必须清空旧代故障摘要"
        assert harness.generation_count == generations_after_fault + 1

        outcome = await manager.call_tool("get_state", {"turn": 5})
        assert outcome.kind is McpOutcomeKind.OK
        assert outcome.raw_payload == {"turn": 5}
    finally:
        await close_quietly(manager)


@pytest.mark.asyncio
async def test_reconnect_is_idempotent_and_repeatable() -> None:
    """验证 `READY` 态下连续两次 `reconnect()` 均可完成重建且会话保持可用。"""
    manager, harness = build_manager()
    try:
        await manager.start()
        await manager.reconnect()
        assert manager.state is McpSessionStateEnum.READY
        await manager.reconnect()
        assert manager.state is McpSessionStateEnum.READY
        assert manager.last_fault is None
        assert harness.generation_count == 3
        outcome = await manager.call_tool("get_state", {"turn": 1})
        assert outcome.kind is McpOutcomeKind.OK
    finally:
        await close_quietly(manager)


# -----------------------------------------------------------------------------
# 八、 建连 / 握手超时或失败
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_connect_timeout_enters_faulted_and_tears_down_safely() -> None:
    """验证 `initialize` 握手超时时抛 `MCP_CONNECT_TIMEOUT`、置 `FAULTED` 并可安全关闭。"""

    @asynccontextmanager
    async def silent_factory(config: GameAdapterTransportConfig) -> AsyncIterator[tuple[Any, Any]]:
        """只建立内存流、永不回包，模拟握手阶段卡死。"""
        client_to_server_send, client_to_server_recv = anyio.create_memory_object_stream(0)
        server_to_client_send, server_to_client_recv = anyio.create_memory_object_stream(0)
        try:
            yield server_to_client_recv, client_to_server_send
        finally:
            for stream in (client_to_server_send, server_to_client_send):
                try:
                    await stream.aclose()
                except Exception:  # noqa: BLE001 - 收尾阶段重复关闭属正常路径
                    pass
            for stream in (client_to_server_recv, server_to_client_recv):
                try:
                    await stream.aclose()
                except Exception:  # noqa: BLE001 - 收尾阶段重复关闭属正常路径
                    pass

    manager = McpSessionManager(build_config(connect_timeout_sec=0.25), _transport_factory=silent_factory)
    try:
        with pytest.raises(GameAdapterFaultError) as exc_info:
            await manager.start()
        assert exc_info.value.code == "MCP_CONNECT_TIMEOUT"
        assert manager.state is McpSessionStateEnum.FAULTED
        assert manager.last_fault is not None
        assert manager.last_fault.code == "MCP_CONNECT_TIMEOUT"
    finally:
        await manager.aclose()
    assert manager.state is McpSessionStateEnum.CLOSED


@pytest.mark.asyncio
async def test_connect_failure_enters_faulted_and_tears_down_safely() -> None:
    """验证底层建连直接失败时抛脱敏故障、置 `FAULTED` 并可安全关闭。"""

    @asynccontextmanager
    async def broken_factory(config: GameAdapterTransportConfig) -> AsyncIterator[tuple[Any, Any]]:
        """进入即抛出底层异常，模拟子进程无法拉起。"""
        raise RuntimeError(f"spawn failed for {CONFIG_ENV_SECRET}")
        yield None, None  # pragma: no cover - 语法占位，确保本函数为异步生成器

    manager = McpSessionManager(build_config(), _transport_factory=broken_factory)
    try:
        with pytest.raises(GameAdapterFaultError) as exc_info:
            await manager.start()
        assert exc_info.value.code == "MCP_CONNECT_FAILED"
        assert manager.state is McpSessionStateEnum.FAULTED
        assert_no_plaintext(str(exc_info.value)), "建连失败异常不得泄露配置凭据"
        assert_no_plaintext(json.dumps(exc_info.value.details, ensure_ascii=False, default=str))
    finally:
        await manager.aclose()
    assert manager.state is McpSessionStateEnum.CLOSED


# -----------------------------------------------------------------------------
# 九、 跨 Task 幂等 `aclose()` 与 `CLOSED` 态快败
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_aclose_in_idle_state_is_safe() -> None:
    """验证从未启动（`IDLE`）时直接 `aclose()` 零异常且不触发底层建连。"""
    manager, harness = build_manager()
    # IDLE 态首次关闭也从独立 Task 与当前协程并发发起，确保未建连路径无跨 Task 错误。
    external_close = asyncio.create_task(manager.aclose())
    await asyncio.gather(external_close, manager.aclose(), manager.aclose())
    assert manager.state is McpSessionStateEnum.CLOSED
    assert harness.generation_count == 0
    await asyncio.gather(asyncio.create_task(manager.aclose()), manager.aclose())
    assert manager.state is McpSessionStateEnum.CLOSED


@pytest.mark.asyncio
async def test_aclose_from_separate_task_and_concurrently() -> None:
    """验证在独立 `asyncio.Task` 内关闭与多协程并发关闭均零异常（无跨 Task CancelScope 错误）。"""
    manager, _harness = build_manager()
    await manager.start()
    assert manager.state is McpSessionStateEnum.READY
    await asyncio.create_task(manager.aclose())
    assert manager.state is McpSessionStateEnum.CLOSED

    second_manager, _second_harness = build_manager()
    await second_manager.start()
    await asyncio.gather(second_manager.aclose(), second_manager.aclose(), second_manager.aclose())
    assert second_manager.state is McpSessionStateEnum.CLOSED
    await second_manager.aclose()
    assert second_manager.state is McpSessionStateEnum.CLOSED


@pytest.mark.asyncio
async def test_aclose_in_faulted_state_drains_and_closes() -> None:
    """验证 `FAULTED` 态跨 Task 并发 `aclose()` 可排空关闭，且 `CLOSED` 重复调用保持幂等。"""
    manager, _harness = build_manager(
        lambda tool_name, arguments: error_text_reply("CONFIG_INVALID", message="配置非法")
    )
    try:
        await manager.start()
        with pytest.raises(GameAdapterFaultError):
            await manager.call_tool("infra_tool", {})
        assert manager.state is McpSessionStateEnum.FAULTED

        # 首批关闭同时从独立 Task 和当前协程发起，覆盖 FAULTED 态的跨 Task 并发入口。
        external_close = asyncio.create_task(manager.aclose())
        await asyncio.gather(external_close, manager.aclose(), manager.aclose())
        assert manager.state is McpSessionStateEnum.CLOSED

        # 关闭完成后再次从多个外部 Task 并发调用，确认 CLOSED 态仍然零异常且幂等。
        await asyncio.gather(
            asyncio.create_task(manager.aclose()),
            asyncio.create_task(manager.aclose()),
            manager.aclose(),
        )
    finally:
        await close_quietly(manager)
    assert manager.state is McpSessionStateEnum.CLOSED
    await asyncio.gather(asyncio.create_task(manager.aclose()), manager.aclose())
    assert manager.state is McpSessionStateEnum.CLOSED


@pytest.mark.asyncio
async def test_closed_state_fast_fails_all_entry_points() -> None:
    """验证 `CLOSED` 态下 `call_tool` / `start` / `reconnect` 立即抛不可重试的 `MCP_SESSION_CLOSED`。"""
    manager, harness = build_manager()
    await manager.start()
    await manager.aclose()
    assert manager.state is McpSessionStateEnum.CLOSED
    generations = harness.generation_count

    started_at = time.monotonic()
    with pytest.raises(GameAdapterFaultError) as call_guard:
        await asyncio.wait_for(
            manager.call_tool("get_state", {}, timeout_sec=5.0, confirmation_sent=True),
            timeout=0.5,
        )
    elapsed_sec = time.monotonic() - started_at
    assert elapsed_sec < 0.5, f"CLOSED 态 call_tool 耗时 {elapsed_sec:.3f}s，未满足快速失败上限"
    assert call_guard.value.code == "MCP_SESSION_CLOSED"
    assert call_guard.value.retryable is False
    assert call_guard.value.confirmation_sent is True
    assert call_guard.value.fault.tool_name == "get_state"

    started_at = time.monotonic()
    with pytest.raises(GameAdapterFaultError) as start_guard:
        await asyncio.wait_for(manager.start(), timeout=0.5)
    elapsed_sec = time.monotonic() - started_at
    assert elapsed_sec < 0.5, f"CLOSED 态 start 耗时 {elapsed_sec:.3f}s，未满足快速失败上限"
    assert start_guard.value.code == "MCP_SESSION_CLOSED"
    assert start_guard.value.retryable is False

    started_at = time.monotonic()
    with pytest.raises(GameAdapterFaultError) as reconnect_guard:
        await asyncio.wait_for(manager.reconnect(), timeout=0.5)
    elapsed_sec = time.monotonic() - started_at
    assert elapsed_sec < 0.5, f"CLOSED 态 reconnect 耗时 {elapsed_sec:.3f}s，未满足快速失败上限"
    assert reconnect_guard.value.code == "MCP_SESSION_CLOSED"
    assert reconnect_guard.value.retryable is False

    assert harness.generation_count == generations, "CLOSED 态严禁重新建连"


# -----------------------------------------------------------------------------
# 十、 会话层凭证脱敏
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_session_layer_redacts_credentials_on_fault_path() -> None:
    """验证故障传播路径上四类异常出口对会话配置凭据明文零残留。"""
    leaky_message = (
        f"上游拒绝：api_key={CONFIG_ENV_SECRET}；Authorization: Bearer {CONFIG_EXTRA_SECRET}；"
        f"endpoint=https://user:{CONFIG_URL_SECRET}@bridge.local/mcp"
    )

    def handler(tool_name: str, arguments: dict[str, Any]) -> Reply:
        """回包内同时内嵌三路已登记凭据（含 URL userinfo 口令）。"""
        return error_text_reply(
            "RPC_TIMEOUT",
            message=leaky_message,
            details={"api_key": CONFIG_EXTRA_SECRET, "env": {"token": CONFIG_ENV_SECRET}},
        )

    manager, _harness = build_manager(
        handler,
        extra_secret_values=(CONFIG_EXTRA_SECRET, CONFIG_URL_SECRET),
    )
    secrets = (CONFIG_ENV_SECRET, CONFIG_EXTRA_SECRET, CONFIG_URL_SECRET)
    try:
        await manager.start()
        with pytest.raises(GameAdapterFaultError) as exc_info:
            await manager.call_tool("infra_tool", {}, confirmation_sent=True)
        error = exc_info.value
        assert error.code == "RPC_TIMEOUT"
        for surface_name, text in (
            ("str(err)", str(error)),
            ("err.message", error.message),
            ("err.details", json.dumps(error.details, ensure_ascii=False, default=str)),
            ("err.fault", repr(error.fault)),
            ("err.to_dict()", json.dumps(error.to_dict(), ensure_ascii=False, default=str)),
            ("last_fault", repr(manager.last_fault)),
        ):
            assert_no_plaintext(text, secrets), f"{surface_name} 泄露明文凭据"
    finally:
        await close_quietly(manager)


@pytest.mark.asyncio
async def test_session_layer_redacts_credentials_in_remediation_hint() -> None:
    """验证可自愈业务拒绝的纠偏提示与受控态载荷不含会话凭据明文。"""
    leaky_message = f"参数非法：token={CONFIG_ENV_SECRET}"

    manager, _harness = build_manager(
        lambda tool_name, arguments: error_text_reply(
            "INVALID_PARAMS",
            message=leaky_message,
            details={"field": "unit_id", "secret": CONFIG_EXTRA_SECRET},
        )
    )
    try:
        await manager.start()
        outcome = await manager.call_tool("execute_unit_action", {"unit_id": -1})
        assert outcome.kind is McpOutcomeKind.BUSINESS_REJECTED
        assert_no_plaintext(outcome.remediation_hint)
        assert_no_plaintext(json.dumps(outcome.raw_payload, ensure_ascii=False, default=str))
        assert outcome.tool_error is not None
        assert_no_plaintext(outcome.tool_error.message)
        assert manager.state is McpSessionStateEnum.READY
    finally:
        await close_quietly(manager)


@pytest.mark.asyncio
async def test_scalar_tool_stays_ok_through_session() -> None:
    """验证会话层对登记标量工具（`save_turn_snapshot`）的裸字符串结果保持 `OK` 语义。"""
    snapshot_path = "/srv/snapshots/turn-0007.json"
    manager, _harness = build_manager(lambda tool_name, arguments: scalar_reply(snapshot_path))
    try:
        await manager.start()
        outcome = await manager.call_tool("save_turn_snapshot", {})
        assert outcome.kind is McpOutcomeKind.OK
        assert isinstance(outcome.raw_payload, str)
        assert outcome.raw_payload == snapshot_path
        assert manager.state is McpSessionStateEnum.READY
    finally:
        await close_quietly(manager)

"""在真实双传输上验收写入故障隔离、人工对账重建和诊断脱敏。"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import logging
import re

import httpx2
import mcp.client.stdio as stdio_client
from pydantic import BaseModel
import pytest

from civ5_agent_console.orchestrator.foundation.media_asset_store import MediaAssetStore
from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterBundle,
    McpOutcomeKind,
    McpSessionStateEnum,
    create_game_adapter,
    mcp_session,
)
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum,
    AtomicGameCommandDTO,
    ReadOnlyToolResultDTO,
)

from ._layer2_process_guard import (
    ProcessIdentity,
    assert_process_tree_identities_exited,
    capture_process_tree_identities,
    terminate_process_identities,
)
from .test_layer0_integration import (
    _cleanup_process,
    _cleanup_step,
    _finish_cleanup,
    fault_injection_stdio_config,
    free_port,
    http_config,
    launch_http,
    stdio_processes,
    stop_http,
    suspend_process,
)


pytestmark = pytest.mark.asyncio

_MODES = ("stdio", "streamable-http")
_GAME = "t2-fault-rebuild"
_PURCHASE = "purchase_city_asset"
_RESEARCH = "set_research_tech"
_BRIDGE = "get_bridge_status"
_CITY = "get_city_detail"
_TOKEN = re.compile(r"tok_[0-9a-fA-F]{16}")
_LIMIT = 25
_FAST = 1

# 五个不同来源各用独立合成值，便于定位缺少保护的凭据入口。
_URL_USER = "t2-user-x821hb"
_URL_PASSWORD = "t2-url-k432xz"
_API_KEY = "t2-query-b479xy"
_SK = "sk-t2-header-d721zy"
_BEARER = "t2-bearer-s283bz"
_BRIDGE_AUTH = "t2-bridge-s761zw"
_CREDENTIALS = (_URL_USER, _URL_PASSWORD, _API_KEY, _SK, _BEARER, _BRIDGE_AUTH)


def _digest(secret: str) -> str:
    """给请求与挑战生成可比较的指纹，证据只记录摘要。"""
    return sha256(secret.encode()).hexdigest()


@dataclass
class _Wire:
    """记录真正下行的 RPC 与故障注入点，排除业务入口计数的误判。"""

    process: object | None = None
    identities: set[ProcessIdentity] = field(default_factory=set)
    methods: list[str] = field(default_factory=list)
    calls: list[tuple[str, str | None]] = field(default_factory=list)
    target: tuple[str, bool] | None = None
    suspend_only: bool = False
    sent: asyncio.Event = field(default_factory=asyncio.Event)
    credential_routes: set[str] = field(default_factory=set)

    def capture(self, process=None) -> None:
        """记录每次启动和故障前的进程身份，避免根退出后遗漏后代。"""
        if process is None:
            process = self.process
        assert process is not None
        self.identities.update(capture_process_tree_identities(process))
        assert any(item.pid == process.pid for item in self.identities)

    def before_send(self, body: bytes) -> bool:
        """识别目标请求并暂停真实服务，使管道或套接字能送完且服务无法处理它。"""
        message = json.loads(body)
        self.methods.append(message["method"])
        if message["method"] != "tools/call":
            return False
        params = message["params"]
        token = params.get("arguments", {}).get("confirm_token")
        name = params["name"]
        fingerprint = _digest(token) if token else None
        self.calls.append((name, fingerprint))
        if self.target != (name, fingerprint is not None) or self.sent.is_set():
            return False
        self.capture()
        suspend_process(self.process.pid)
        return True

    def after_send(self) -> None:
        """在底层完成写入后立刻强杀或保留暂停，以分别触发断连和超时。"""
        self.sent.set()
        if not self.suspend_only:
            self.process.kill()

    def observe_credentials(self, request: httpx2.Request) -> None:
        """只登记请求实际携带的合成凭据来源，收集结果不含明文。"""
        if (request.url.username, request.url.password) == (_URL_USER, _URL_PASSWORD):
            self.credential_routes.add("userinfo")
        if request.url.params.get("api_key") == _API_KEY:
            self.credential_routes.add("api_key query")
        for header, value in (
            ("x-api-key", _SK), ("x-test-authorization", f"Bearer {_BEARER}"),
            ("x-bridge-auth", _BRIDGE_AUTH),
        ):
            if request.headers.get(header) == value:
                self.credential_routes.add(header)


class _ObservedBody(httpx2.AsyncByteStream):
    """包住真实 HTTP 请求体，利用 HTTP/1.1 写完数据才继续迭代的顺序。"""

    def __init__(self, inner: httpx2.AsyncByteStream, wire: _Wire) -> None:
        """保留原始字节流，确保传输层发送的仍是 SDK 生成的请求。"""
        self.inner = inner
        self.wire = wire

    async def __aiter__(self):
        """完整转发单块 JSON 后触发事件，此时底层套接字写入已返回。"""
        async for body in self.inner:
            targeted = self.wire.before_send(body)
            yield body
            if targeted:
                self.wire.after_send()

    async def aclose(self) -> None:
        """透传请求体释放，保持客户端的清理顺序。"""
        await self.inner.aclose()


def _observe_http(patch, port: int, wire: _Wire) -> None:
    """在真实 HTTP 传输入口装入字节观察器，其他请求和响应均直接透传。"""
    original = httpx2.AsyncHTTPTransport.handle_async_request

    async def handle(transport, request):
        """仅观察当前服务的 POST，以保留 GET SSE 和关闭会话流程。"""
        if request.url.host == "127.0.0.1" and request.url.port == port:
            wire.observe_credentials(request)
            if request.method == "POST":
                request.stream = _ObservedBody(request.stream, wire)
        return await original(transport, request)

    patch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", handle)


def _observe_stdio(patch, wire: _Wire, processes: list) -> None:
    """观察 SDK 的真实子进程 stdin，保持原有 Job Object 与进程回收逻辑。"""
    original = stdio_client._create_platform_compatible_process

    async def spawn(*args, **kwargs):
        """记录真实启动并透传 stdin，证明确有下行而且没有静默拉起新进程。"""
        process = await original(*args, **kwargs)
        if wire.process is None:
            wire.process = process
        wire.capture(process)
        assert processes[-1] is process
        pipe = process.stdin
        send = pipe.send

        async def observed_send(data: bytes) -> None:
            """在写入真实子进程管道之后触发故障。"""
            targeted = wire.before_send(data)
            await send(data)
            if targeted:
                wire.after_send()

        patch.setattr(pipe, "send", observed_send)
        return process

    patch.setattr(stdio_client, "_create_platform_compatible_process", spawn)


@dataclass
class _Generation:
    """保存一代真实适配器与仅含安全字段的协议证据。"""

    bundle: GameAdapterBundle
    wire: _Wire
    connections: list[None]
    state: object
    challenges: list[str] = field(default_factory=list)

    def observe_replies(self, patch) -> None:
        """记录真实服务的确认挑战，并核对握手后的服务确实处于可写 MOCK 模式。"""
        original = self.state._session.call_tool

        async def call_tool(name, arguments, **kwargs):
            """原样返回业务回包，仅对捕获的挑战计算摘要。"""
            outcome = await original(name, arguments, **kwargs)
            if name == _BRIDGE and outcome.kind is McpOutcomeKind.OK:
                assert outcome.raw_payload["runtime_mode"] == "MOCK"
                assert outcome.raw_payload["read_only"] is False
            if name == _PURCHASE and outcome.kind is McpOutcomeKind.CONFIRM_REQUIRED:
                challenge = outcome.confirm_required
                if challenge is None or _TOKEN.fullmatch(challenge.confirm_token) is None:
                    pytest.fail("未收到真实服务签发的确认令牌", pytrace=False)
                self.challenges.append(_digest(challenge.confirm_token))
            return outcome

        patch.setattr(self.state._session, "call_tool", call_tool)

    async def sync(self):
        """通过 A 端公开入口同步固定局号，便于两代回合对账。"""
        return await asyncio.wait_for(self.bundle.game_port.sync_turn_context(_GAME), _LIMIT)

    async def read(self, name: str, arguments: dict) -> ReadOnlyToolResultDTO:
        """以 B 端真实工具回执验证读请求与断连故障。"""
        call = ToolCallDTO(call_id=f"t2-{name}", tool_name=name, arguments=arguments)
        return await asyncio.wait_for(
            self.bundle.readonly_tools_port.invoke_tool("TIER1_ADVISOR", call, game_id=_GAME, turn_number=45),
            _LIMIT,
        )

    async def write(self, command: AtomicGameCommandDTO):
        """通过公开写入口执行，测试上限只用于定位挂起。"""
        return await asyncio.wait_for(self.bundle.game_port.execute_command(command), _LIMIT)

    def assert_write_sequence(self, expected: list[tuple[str, str | None]]) -> None:
        """比较真实写报文次数与确认摘要，供重放和重建断言复用。"""
        assert [call for call in self.wire.calls if call[0] in {_RESEARCH, _PURCHASE}] == expected


def _http_config(port: int, credentials: bool, timeout: bool):
    """为真实 HTTP 服务配置凭据和可辨识的超时预算。"""
    config = http_config(port)
    http = replace(config.streamable_http, http_timeout_sec=8, sse_read_timeout_sec=8)
    if credentials:
        http = replace(
            http,
            url=f"http://{_URL_USER}:{_URL_PASSWORD}@127.0.0.1:{port}/mcp?api_key={_API_KEY}",
            headers={
                "X-Api-Key": _SK,
                # URL userinfo 会占用 Authorization，另一个鉴权头承载 Bearer。
                "X-Test-Authorization": f"Bearer {_BEARER}",
                "X-Bridge-Auth": _BRIDGE_AUTH,
            },
        )
    return replace(config, streamable_http=http, default_call_timeout_sec=2 if timeout else 6)


@asynccontextmanager
async def _generation(mode, directory, monkeypatch, processes, wire, *, credentials=False):
    """创建独立临时目录、可写真服务和公开工厂实例，并验证回收整棵进程树。"""
    snapshots = directory / "snapshots"
    snapshots.mkdir(parents=True)
    http_process = None
    generation = None
    body_error = None
    start = len(processes)
    connections = []
    with monkeypatch.context() as patch:
        try:
            if mode == "stdio":
                _observe_stdio(patch, wire, processes)
                config = fault_injection_stdio_config(snapshots)
            else:
                port = free_port()
                http_process = await launch_http(port, snapshots)
                wire.process = http_process
                wire.capture()
                _observe_http(patch, port, wire)
                config = _http_config(port, credentials, wire.suspend_only)

            name = "stdio_client" if mode == "stdio" else "streamable_http_client"
            connect = getattr(mcp_session, name)

            def observed_connect(*args, **kwargs):
                """计数每次真实 SDK 传输入口，检测故障后的新建连。"""
                connections.append(None)
                return connect(*args, **kwargs)

            patch.setattr(mcp_session, name, observed_connect)
            bundle = create_game_adapter(config=config, asset_store=MediaAssetStore(directory / "assets"))
            generation = _Generation(bundle, wire, connections, bundle.game_port._state)
            generation.observe_replies(patch)
            yield generation
        except BaseException as error:
            body_error = error
            raise
        finally:
            errors = []
            if wire.process is not None:
                await _cleanup_step(errors, wire.capture)
            if generation is not None:
                await _cleanup_step(errors, generation.bundle.game_port.aclose, timeout=15)
            if http_process is not None:
                await _cleanup_step(errors, lambda: stop_http(http_process), timeout=20)
            for process in processes[start:]:
                await _cleanup_step(errors, lambda: _cleanup_process(process, errors), timeout=None)
            error_count = len(errors)
            await _cleanup_step(errors, lambda: assert_process_tree_identities_exited(wire.identities), timeout=6)
            if len(errors) != error_count:
                await _cleanup_step(errors, lambda: terminate_process_identities(wire.identities), timeout=None)
                await _cleanup_step(errors, lambda: assert_process_tree_identities_exited(wire.identities), timeout=6)
            _finish_cleanup(body_error, errors)


def _purchase() -> AtomicGameCommandDTO:
    """构造固定快照中北京城的可购地块，保证走真实的两步写入。"""
    return AtomicGameCommandDTO(
        command_id="t2-buy-beijing-plot",
        category=AtomicCommandCategoryEnum.CITY_PURCHASE,
        mcp_tool_name=_PURCHASE,
        params={"city_id": 1, "asset_kind": "PLOT", "target_x": 12, "target_y": 16},
    )


async def _quote(generation: _Generation) -> ReadOnlyToolResultDTO:
    """从 B 端真实报价核对目标地块仍可买，用于故障后的外层对账。"""
    result = await generation.read(_CITY, {"city_id": 1, "include_purchasable": True})
    assert result.ok and not result.is_infra_fault
    city = json.loads(result.content_text)
    quote = next(plot for plot in city["purchasable_plots"] if (plot["x"], plot["y"]) == (12, 16))
    assert quote["can_afford_now"] is True and quote["gold_cost"] == 65
    return result


async def _assert_isolated(generation: _Generation, command: AtomicGameCommandDTO) -> list[GameAdapterFaultError]:
    """对旧端口验证同步、缓存读取与再次执行都快速失败，且无新建连和发送。"""
    wire = generation.wire
    before = (len(wire.methods), frozenset(wire.identities))
    assert generation.state._session.state is McpSessionStateEnum.FAULTED
    assert generation.bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
    game = generation.bundle.game_port
    errors = []
    for operation in (
        lambda: game.sync_turn_context(_GAME),
        lambda: game.get_tactical_candidates("U1"),
        lambda: game.execute_command(command),
    ):
        with pytest.raises(GameAdapterFaultError) as caught:
            await asyncio.wait_for(operation(), _FAST)
        assert caught.value.fault.code == "ADAPTER_UNAVAILABLE"
        errors.append(caught.value)
    assert len(generation.connections) == 1
    assert (len(wire.methods), frozenset(wire.identities)) == before
    return errors


def _text_leaves(value):
    """递归展开公开异常、DTO、日志字段和捕获输出，避免遗漏深层凭据。"""
    if isinstance(value, GameAdapterFaultError):
        yield from _text_leaves((str(value), value.details, value.fault, value.to_dict()))
    elif isinstance(value, BaseModel):
        yield from _text_leaves(value.model_dump(mode="json"))
    elif isinstance(value, logging.LogRecord):
        yield from _text_leaves((value.getMessage(), vars(value)))
    elif isinstance(value, BaseException):
        yield str(value)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _text_leaves((key, item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _text_leaves(item)
    elif isinstance(value, str):
        yield value
    elif isinstance(value, bytes):
        yield value.decode("utf-8", errors="replace")


def _scan(caplog, capfd, *visible, credentials=()):
    """扫描真实输出和递归字段，只用通道名报告命中，避免失败时复述敏感值。"""
    stdout, stderr = capfd.readouterr()
    channels = {
        "日志": (caplog.text, caplog.records),
        "捕获输出": (stdout, stderr),
        "公开回执或异常": visible,
    }
    for channel, value in channels.items():
        for leaf in _text_leaves(value):
            if _TOKEN.search(leaf) or any(secret in leaf for secret in credentials):
                raise pytest.fail.Exception(f"{channel}存在未脱敏的凭据或确认令牌", pytrace=False) from None



class _PrivateCaptureReport:
    """在扫描后的 pytest 报告中移除捕获原文，防止失败时二次泄露。"""

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item, call):
        """保留失败位置和原因，捕获内容只由本节点内部扫描。"""
        report = yield
        report.sections[:] = [(name, text) for name, text in report.sections if not name.startswith("Captured ")]
        return report


@pytest.fixture
def safe_capture(request, caplog, capfd):
    """开启 DEBUG 捕获，限定原文保护在需要扫描的测试节点内。"""
    plugin = _PrivateCaptureReport()
    manager = request.config.pluginmanager
    manager.register(plugin)
    caplog.set_level(logging.DEBUG)
    try:
        yield caplog, capfd
    finally:
        manager.unregister(plugin)


@pytest.mark.parametrize("mode", _MODES)
async def test_layer2_t2_fault_rebuild_first_send(mode, tmp_path, monkeypatch, stdio_processes):
    """已下行的首发写遭遇真断连，隔离旧端口且禁止重放和新建连。"""
    command = AtomicGameCommandDTO(
        command_id="t2-first-research",
        category=AtomicCommandCategoryEnum.TECH_AND_POLICY,
        mcp_tool_name=_RESEARCH,
        params={"tech": "TECH_PHILOSOPHY"},
    )
    wire = _Wire(target=(_RESEARCH, False))
    async with _generation(mode, tmp_path, monkeypatch, stdio_processes, wire) as old:
        await old.sync()
        with pytest.raises(GameAdapterFaultError) as caught:
            await old.write(command)
        assert wire.sent.is_set()
        assert caught.value.fault.confirmation_sent is False
        assert caught.value.fault.tool_name == _RESEARCH
        await _assert_isolated(old, command)
        old.assert_write_sequence([(_RESEARCH, None)])
    if mode == "stdio":
        assert len(stdio_processes) == 1


@pytest.mark.parametrize("mode", _MODES)
async def test_layer2_t2_fault_rebuild_confirmed(mode, tmp_path, monkeypatch, stdio_processes, safe_capture):
    """确认请求下行后杀死真实进程，核对故障位、隔离和令牌脱敏。"""
    caplog, capfd = safe_capture
    wire = _Wire(target=(_PURCHASE, True))
    command = _purchase()
    visible = []
    try:
        async with _generation(mode, tmp_path, monkeypatch, stdio_processes, wire) as old:
            visible.append(await old.sync())
            visible.append(await _quote(old))
            with pytest.raises(GameAdapterFaultError) as caught:
                await old.write(command)
            visible.append(caught.value)
            assert wire.sent.is_set()
            assert caught.value.fault.confirmation_sent is True
            assert caught.value.fault.tool_name == _PURCHASE
            visible.extend(await _assert_isolated(old, command))
            assert len(old.challenges) == 1
            old.assert_write_sequence([(_PURCHASE, None), (_PURCHASE, old.challenges[0])])
        if mode == "stdio":
            assert len(stdio_processes) == 1
    finally:
        _scan(caplog, capfd, *visible)


@pytest.mark.parametrize("mode", _MODES)
async def test_layer2_t2_fault_rebuild_explicit(mode, tmp_path, monkeypatch, stdio_processes):
    """关停第一代后显式创建第二代，重同步并对账后恢复依赖缓存的读取。"""
    command = _purchase()
    old_wire = _Wire(target=(_PURCHASE, True))
    async with _generation(mode, tmp_path / "old", monkeypatch, stdio_processes, old_wire) as old:
        before = await old.sync()
        await _quote(old)
        with pytest.raises(GameAdapterFaultError) as caught:
            await old.write(command)
        assert old_wire.sent.is_set() and caught.value.fault.confirmation_sent is True
        assert len(old.challenges) == 1
        old.assert_write_sequence([(_PURCHASE, None), (_PURCHASE, old.challenges[0])])

    # 退出上下文时已经验证第一代的全部历史 PID 退出。
    new_wire = _Wire()
    async with _generation(mode, tmp_path / "new", monkeypatch, stdio_processes, new_wire) as new:
        assert new.bundle is not old.bundle
        assert new.bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
        with pytest.raises(ValueError, match="请先同步"):
            await asyncio.wait_for(new.bundle.game_port.get_tactical_candidates("U1"), _FAST)
        assert not new_wire.methods and not new.connections
        after = await new.sync()
        assert (after.game_id, after.turn_number, after.turn_seq) == (before.game_id, before.turn_number, before.turn_seq)
        await _quote(new)
        tactical = await asyncio.wait_for(new.bundle.game_port.get_tactical_candidates("U1"), _LIMIT)
        assert tactical.resolved_unit_id == 101
        assert old_wire.process.pid != new_wire.process.pid
        with pytest.raises(GameAdapterFaultError) as closed:
            await asyncio.wait_for(old.bundle.game_port.sync_turn_context(_GAME), _FAST)
        assert closed.value.fault.code == "ADAPTER_UNAVAILABLE"
        assert len(old.connections) == 1
        assert len(new.connections) == 1
        new.assert_write_sequence([])
    if mode == "stdio":
        assert len(stdio_processes) == 2


@pytest.mark.parametrize("scenario", ("success", "timeout", "disconnect"))
async def test_layer2_t2_fault_rebuild_redaction(scenario, tmp_path, monkeypatch, stdio_processes, safe_capture):
    """在带凭据的真 HTTP 会话上扫描核销、超时和 B 端断连的全部公开诊断。"""
    caplog, capfd = safe_capture
    wire = _Wire(suspend_only=scenario == "timeout")
    visible = []
    try:
        async with _generation(
            "streamable-http", tmp_path, monkeypatch, stdio_processes, wire, credentials=True,
        ) as live:
            visible.append(await live.sync())
            visible.append(await _quote(live))
            command = _purchase()
            if scenario == "timeout":
                wire.target = (_PURCHASE, True)
                with pytest.raises(GameAdapterFaultError) as caught:
                    await live.write(command)
                visible.append(caught.value)
                assert wire.sent.is_set() and wire.process.poll() is None
                assert caught.value.fault.confirmation_sent is True
                assert caught.value.fault.code == "MCP_CALL_TIMEOUT"
                wire.process.kill()
            else:
                receipt = await live.write(command)
                visible.append(receipt)
                assert receipt.ok and receipt.side_effect_committed and receipt.confirm_token_auto_consumed
                if scenario == "disconnect":
                    wire.target = (_BRIDGE, False)
                    result = await live.read(_BRIDGE, {})
                    visible.append(result)
                    assert wire.sent.is_set()
                    assert isinstance(result, ReadOnlyToolResultDTO)
                    assert (result.ok, result.is_infra_fault) == (False, True)
                    assert result.fault is not None and result.content_text
                    assert result.fault.confirmation_sent is False
                    assert result.fault.code != "MCP_CALL_TIMEOUT"
            assert len(live.challenges) == 1
            live.assert_write_sequence([(_PURCHASE, None), (_PURCHASE, live.challenges[0])])
            assert wire.credential_routes == {
                "userinfo", "api_key query", "x-api-key", "x-test-authorization", "x-bridge-auth",
            }
        for logger, level in (("mcp.client.streamable_http", logging.DEBUG), ("httpx2", logging.INFO),
                              ("httpcore2.http11", logging.DEBUG)):
            assert any(item.name == logger and item.levelno == level for item in caplog.records)
        assert any(
            item.name == "mcp.client.streamable_http"
            and item.levelno == logging.DEBUG
            and "Sending client message" in item.getMessage()
            and "confirm_token" in item.getMessage()
            for item in caplog.records
        )
    finally:
        _scan(caplog, capfd, *visible, credentials=_CREDENTIALS)

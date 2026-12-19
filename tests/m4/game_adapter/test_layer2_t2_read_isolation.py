"""用双传输真实 MOCK 验证 B 只读目录、局部图和询价隔离。"""

from __future__ import annotations

import asyncio
from base64 import b64encode
from copy import deepcopy
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from time import monotonic
from typing import Any, cast

from mcp import ClientSession
import mcp.client.stdio as stdio_client
from PIL import Image
import pytest
import pywintypes
import win32api
import win32process

from civ5_agent_console.orchestrator.foundation.media_asset_store import MediaAssetStore
from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterBundle,
    GameAdapterTransportConfig,
    McpSessionStateEnum,
    PerceptionServiceConfig,
    create_game_adapter,
    mcp_session,
)
from civ5_agent_console.schemas.common import ReadOnlyBlockedDTO
from civ5_agent_console.schemas.llm import ToolCallDTO

from . import test_layer0_integration as layer0
from ._layer2_process_guard import (
    ProcessIdentity,
    assert_process_tree_identities_exited,
    capture_process_tree_identities,
    terminate_process_identities,
)
from .test_layer0_integration import (
    PYTHON_ENV,
    _cleanup_process,
    _cleanup_step,
    _finish_cleanup,
    free_port,
    http_config,
    stdio_processes,
    stop_http,
)
from .test_layer2_e3_integration import _assert_no_token_leak
from .test_layer2_e6_integration import (
    _CARAVAN_ID,
    _CITY_ID,
    _EXPECTED_NATIVE_NONREAD_TOOLS,
    _GAME_ID,
    _GOLD,
    _KEY_FIELDS,
    _NATIVE_DEFAULTS,
    _ROLES,
    _Role,
    _SNAPSHOT_RELATIVE,
    _TURN,
    _UNIT_ID,
    _UNREGISTERED_FORBIDDEN_TOOLS,
    _WireCall,
    _assert_b_schema,
    _assert_key_fields,
    _assert_native_schema,
    _assert_role_reads,
    _assert_unblocked,
    _native_arguments,
    _read_mcp_schemas,
    _reject_json_constant,
    readonly_stdio,
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.parametrize("transport", ("stdio", "streamable-http")),
]

_MAP = "inspect_local_map"
_QUOTE = "evaluate_diplomatic_deal"
_NATIVE_QUOTE = "propose_or_execute_deal"
_PAGE_SIZE = 5
_TOKENS = tuple(f"tok_{n:032x}" for n in range(1, 5))


def _process_created(pid: int):
    """取得 Windows 进程创建时间，排除父 PID 重用留下的旧进程。"""
    try:
        handle = win32api.OpenProcess(layer0.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except pywintypes.error as exc:
        if exc.winerror in (6, 87):
            return None  # 查询前进程已退出。
        raise
    try:
        return win32process.GetProcessTimes(handle)["CreationTime"]
    finally:
        handle.Close()


async def _launch_http(port: int, snapshot: Path, command: str, read_only: bool, capture):
    """沿用封版 HTTP 就绪与异常清理语义，使用本节点独占的快照和进程。"""
    args = [
        command, "-m", "civ5_agent_console.mcp_server", "serve",
        "--transport", "streamable-http", "--host", "127.0.0.1", "--port", str(port),
        "--mock-snapshot", str(snapshot), "--snapshots-dir", str(snapshot.parent),
    ]
    if read_only:
        args.append("--read-only")
    proc = subprocess.Popen(
        args, cwd=snapshot.parent.parent,
        env={**os.environ, **PYTHON_ENV, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        capture(proc)
        for _ in range(150):
            if proc.poll() is not None:
                raise RuntimeError(f"HTTP 服务提前退出 {proc.returncode}")
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                capture(proc)
                return proc
            except OSError:
                await asyncio.sleep(0.1)
        raise TimeoutError("HTTP 服务未监听")
    except BaseException as body_exc:
        errors: list[BaseException] = []
        await _cleanup_step(errors, lambda: _cleanup_process(proc, errors), None)
        _finish_cleanup(body_exc, errors)
        raise


@dataclass
class _Live:
    """用同一组公开端口完成两角色调用，保留 SDK 证据和独立资产仓。"""

    bundle: GameAdapterBundle
    store: MediaAssetStore
    asset_dir: Path
    calls: list[_WireCall]
    sessions: list[ClientSession]
    connections: list[str]
    processes: list[Any]
    read_only: bool
    port: int | None
    launch_http: Any
    count: int = 0

    @property
    def manager(self):
        """定位共享会话以观察惰性和读取真实 SDK 工具目录。"""
        return self.bundle.game_port._state._session

    async def start_server(self) -> None:
        """按需启动 HTTP 服务，stdio 由适配器首次使用时启动。"""
        if self.port is not None:
            assert not self.processes
            await self.launch_http()

    async def sync(self):
        """经公开 A 端口同步并核对两角色共用的局号、回合和进程。"""
        turn = await asyncio.wait_for(self.bundle.game_port.sync_turn_context(_GAME_ID), 30)
        assert (turn.game_id, turn.turn_number) == (_GAME_ID, _TURN)
        assert len(self.processes) == len(self.sessions) == len(self.connections) == 1
        assert self.processes[0].returncode is None
        return turn

    async def invoke(self, role: _Role, name: str, args: dict[str, Any], *, raw: str = "{}", timeout=15):
        """用公开 B 端口获取有界回执，并核对关联标识和输入副本。"""
        self.count += 1
        call = ToolCallDTO(
            call_id=f"{role}-{name}-{self.count}", tool_name=name,
            arguments=args, raw_arguments_json=raw,
        )
        original = call.model_copy(deep=True)
        result = await asyncio.wait_for(
            self.bundle.readonly_tools_port.invoke_tool(role, call, game_id=_GAME_ID, turn_number=_TURN),
            timeout,
        )
        assert call == original
        assert (result.call_id, result.tool_name) == (call.call_id, name)
        return result

    def single(self, start: int, name: str) -> _WireCall:
        """限定调用窗口只出现一次真实下行，捕获重试或额外写入。"""
        assert [call.name for call in self.calls[start:]] == [name]
        return self.calls[start]


@pytest.fixture
async def live(tmp_path, readonly_stdio, stdio_processes, transport, monkeypatch, request):
    """装配真实端口和透传记录器，并在异常路径回收已采样的整棵进程树。"""
    read_only = getattr(request, "param", True)
    snapshot = tmp_path / _SNAPSHOT_RELATIVE
    port = free_port() if transport == "streamable-http" else None
    stdio = readonly_stdio
    assert "--read-only" in stdio.args
    if not read_only:
        stdio = replace(stdio, args=tuple(arg for arg in stdio.args if arg != "--read-only"))
    config = http_config(port) if port is not None else GameAdapterTransportConfig(stdio=stdio)
    calls: list[_WireCall] = []
    sessions: list[ClientSession] = []
    connections: list[str] = []
    http_processes: list[subprocess.Popen] = []
    processes = stdio_processes if port is None else http_processes
    seen_identities: set[ProcessIdentity] = set()
    root_creation = {}
    original_tree = layer0.process_tree_pids
    original_spawn = stdio_client._create_platform_compatible_process
    original_call = ClientSession.call_tool
    original_initialize = ClientSession.initialize
    attr = "stdio_client" if port is None else "streamable_http_client"
    original_transport = getattr(mcp_session, attr)

    def process_tree(pid):
        """在封版回收器查找后代时也排除早于本次 MOCK 根进程的旧进程。"""
        children = {pid}
        root = root_creation.get(pid)
        if root is None:
            return children  # 未取得根进程身份时，仅回收所持有的进程对象。
        for child in original_tree(pid) - {pid}:
            created = _process_created(child)
            if created is not None and created >= root:
                children.add(child)
        return children

    def capture(process):
        """累积根和后代的创建身份，另为封版回收器保留根时间过滤。"""
        seen_identities.update(capture_process_tree_identities(process))
        assert any(item.pid == process.pid for item in seen_identities)
        if process.pid not in root_creation:
            root = _process_created(process.pid)
            if root is None:
                return
            root_creation[process.pid] = root

    async def spawn(*args, **kwargs):
        """串接封版 stdio 追踪器，在 SDK 初始化前保留真实根进程身份。"""
        process = await original_spawn(*args, **kwargs)
        capture(process)
        return process

    def connect(*args, **kwargs):
        """记录真实传输的创建，供离线目录检查检测任何建连尝试。"""
        connections.append(transport)
        return original_transport(*args, **kwargs)

    async def initialize(session, *args, **kwargs):
        """保留建连后的 SDK 实例，以便直接向真实服务读取 tools/list。"""
        for process in processes:
            capture(process)
        result = await original_initialize(session, *args, **kwargs)
        sessions.append(session)
        return result

    async def call_tool(session, name, arguments=None, **kwargs):
        """在 SDK 公共边界旁录原始参数与回包，两种传输均继续执行真实调用。"""
        record = _WireCall(name, deepcopy(arguments or {}))
        calls.append(record)
        record.reply = await original_call(session, name, arguments, **kwargs)
        return record.reply

    async def start_http():
        """启动本节点独立的 HTTP 进程，供统一生命周期核验。"""
        assert port is not None
        proc = await _launch_http(port, snapshot, stdio.command, read_only, capture)
        http_processes.append(proc)

    monkeypatch.setattr(mcp_session, attr, connect)
    monkeypatch.setattr(layer0, "process_tree_pids", process_tree)
    monkeypatch.setattr(stdio_client, "_create_platform_compatible_process", spawn)
    monkeypatch.setattr(ClientSession, "initialize", initialize)
    monkeypatch.setattr(ClientSession, "call_tool", call_tool)
    asset_dir = tmp_path / "assets"
    store = MediaAssetStore(asset_dir)
    bundle = create_game_adapter(
        config=config, asset_store=store, perception_config=PerceptionServiceConfig(page_size=_PAGE_SIZE),
    )
    try:
        yield _Live(bundle, store, asset_dir, calls, sessions, connections, processes, read_only, port, start_http)
    finally:
        errors: list[BaseException] = []
        for process in [*stdio_processes, *http_processes]:
            await _cleanup_step(errors, lambda process=process: capture(process))
        await _cleanup_step(errors, bundle.game_port.aclose, 15)
        for process in http_processes:
            await _cleanup_step(errors, lambda process=process: stop_http(process), 20)
        error_count = len(errors)
        await _cleanup_step(errors, lambda: assert_process_tree_identities_exited(seen_identities), timeout=6)
        if len(errors) != error_count:
            await _cleanup_step(errors, lambda: terminate_process_identities(seen_identities), timeout=None)
            await _cleanup_step(errors, lambda: assert_process_tree_identities_exited(seen_identities), timeout=6)
        _finish_cleanup(None, errors)


async def test_layer2_t2_read_isolation_catalog(live):
    """先验证离线目录和深拷贝，再逐项对账同模式真实只读服务的声明。"""
    port = live.bundle.readonly_tools_port
    expected = set(_KEY_FIELDS) | {_MAP, _QUOTE}
    baseline = port.list_tool_specs(_ROLES[0])
    assert len(_KEY_FIELDS) == 25 and len(baseline) == len(expected) == 27
    assert {spec.name for spec in baseline} == expected
    for role in _ROLES:
        specs = port.list_tool_specs(role)
        assert specs == baseline
        by_name = {spec.name: spec for spec in specs}
        for name in ("get_city_detail", _MAP, _QUOTE):
            by_name[name].parameters_json_schema["properties"].clear()
        specs.pop()
        assert port.list_tool_specs(role) == baseline
    with pytest.raises(ValueError, match="角色"):
        port.list_tool_specs(cast(_Role, "TIER3_EXECUTOR"))
    assert live.manager.state is McpSessionStateEnum.IDLE
    assert not (live.processes or live.connections or live.sessions or live.calls)

    await live.start_server()
    await asyncio.wait_for(live.manager.start(), 30)
    assert len(live.processes) == len(live.connections) == len(live.sessions) == 1
    assert live.processes[0].returncode is None
    schemas = await asyncio.wait_for(_read_mcp_schemas(live.sessions[0]), 15)
    assert _KEY_FIELDS.keys() <= schemas.keys()
    assert _EXPECTED_NATIVE_NONREAD_TOOLS <= schemas.keys() - _KEY_FIELDS.keys()
    assert {_MAP, _QUOTE}.isdisjoint(schemas)
    for spec in baseline:
        if spec.name in _KEY_FIELDS:
            _assert_native_schema(spec.name, schemas[spec.name])
            _assert_b_schema(spec, schemas[spec.name])
    assert not live.calls


def _native_expected(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """用已封版的默认值和固定实体映射比较完整下行参数。"""
    expected = {**_NATIVE_DEFAULTS.get(name, {}), **args}
    raw_ids = {"U1": _UNIT_ID, "U2": _CARAVAN_ID, "C1": _CITY_ID}
    for key in ("unit_id", "city_id"):
        if isinstance(expected.get(key), str):
            expected[key] = raw_ids[expected[key]]
    return expected


async def test_layer2_t2_read_isolation_native(live, tmp_path):
    """每个传输复用一个只读进程，逐角色验证 25 项成功下行及 A 状态守恒。"""
    snapshot = tmp_path / _SNAPSHOT_RELATIVE
    initial = snapshot.read_bytes()
    await live.start_server()
    turn = await live.sync()
    state = live.bundle.game_port._state
    original_turn = state.require_turn()
    cache = state.require_cache()
    baseline = (cache.overview.model_copy(deep=True), cache.intel.model_copy(deep=True))
    start = len(live.calls)
    for role in _ROLES:
        role_start = len(live.calls)
        matrix = _native_arguments(turn, include_status=role == _ROLES[0])
        payloads = {}
        for name in _KEY_FIELDS:
            args = matrix.get(name, {})
            index = len(live.calls)
            started = monotonic()
            result = await live.invoke(role, name, args, timeout=3 if name == "wait_for_next_turn" else 15)
            call = live.single(index, name)
            assert call.arguments == _native_expected(name, args), (role, name, call.arguments)
            assert result.ok is True, (role, name, result.content_text)
            assert result.is_infra_fault is False and result.fault is None
            _assert_key_fields(name, call.payload())
            _assert_unblocked(name, result.content_text)
            payload = json.loads(result.content_text, parse_constant=_reject_json_constant)
            _assert_key_fields(name, payload)
            payloads[name] = payload
            if name == "wait_for_next_turn":
                assert monotonic() - started < 3 and payload["waited_ms"] < 3000
                assert state.require_turn() == original_turn
                current = state.require_cache()
                assert current.turn_seq == turn.turn_seq
                assert (current.overview, current.intel) == baseline
        _assert_role_reads(payloads, live.calls[role_start:], matrix, turn)
        assert payloads["get_turn_overview"]["turn_number"] == _TURN
        assert payloads["get_empire_intel"]["economy"]["gold"] == _GOLD
    assert len(live.calls) - start == 50
    assert "end_turn" not in {call.name for call in live.calls[start:]}

    forbidden_start = len(live.calls)
    forbidden = _EXPECTED_NATIVE_NONREAD_TOOLS | (set(_UNREGISTERED_FORBIDDEN_TOOLS) - {_MAP, _QUOTE})
    for role in _ROLES:
        for name in sorted(forbidden):
            result = await live.invoke(role, name, {})
            assert result.ok is False and result.is_infra_fault is False and result.fault is None
            assert result.content_text.startswith("[TOOL_NOT_ALLOWED]"), (role, name, result.content_text)
            assert len(live.calls) == forbidden_start, (role, name)
    after = await live.sync()
    assert (after.game_id, after.turn_number, after.turn_seq) == (turn.game_id, turn.turn_number, turn.turn_seq)
    current = state.require_cache()
    assert (current.overview, current.intel) == baseline
    assert list(snapshot.parent.iterdir()) == [snapshot] and snapshot.read_bytes() == initial


async def _reject_map(live, role, args, error):
    """非法或失效视口须本地拒绝，避免发生传输或资产写入。"""
    start = len(live.calls)
    assets = await live.store.list_turn_assets(_GAME_ID, _TURN)
    result = await live.invoke(role, _MAP, {**args, "refresh_tiles": True})
    assert result.ok is False and result.is_infra_fault is False and result.fault is None
    assert result.content_text.startswith(f"[{error}]") and "纠偏建议" in result.content_text
    if error in {"TURN_SYNC_REQUIRED", "READ_CACHE_REQUIRED"}:
        assert "sync_turn_context" in result.content_text
    assert result.new_image_ref is None and not result.local_short_codes
    assert len(live.calls) == start
    assert await live.store.list_turn_assets(_GAME_ID, _TURN) == assets


def _assert_map_pages(calls: list[_WireCall]) -> None:
    """核对同一窗口的连续页、末页标记和合计地块。"""
    assert len(calls) > 1
    matched = set()
    tiles = []
    for page_number, call in enumerate(calls, 1):
        assert call.name == "get_explored_map"
        args, page = call.arguments, call.payload()
        assert tuple(args[k] for k in ("x1", "y1", "x2", "y2")) == (0, 0, 4, 4)
        assert args["page"] == page["page"] == page_number
        assert args["page_size"] == page["page_size"] == _PAGE_SIZE
        assert page["total_pages"] == len(calls) and page["has_more"] is (page_number < len(calls))
        matched.add(page["matched_total"])
        tiles.extend((tile["x"], tile["y"]) for tile in page["tiles"])
    assert matched == {len(tiles)} and len(set(tiles)) == len(tiles)


async def _assert_picture(live, result):
    """从新建资产仓读取持久化元数据和 PNG，核对短码、尺寸及回执边界。"""
    assert result.ok is True and result.is_infra_fault is False and result.fault is None, result.content_text
    ref = result.new_image_ref
    assert ref is not None and (ref.game_id, ref.turn_number) == (_GAME_ID, _TURN)
    assert (ref.viewport.center_x, ref.viewport.center_y, ref.viewport.radius) == (2, 2, 2)
    assert ref.viewport.is_full_overview is False
    reopened = MediaAssetStore(live.asset_dir)
    stored, codes = await reopened.get_asset_meta(ref.image_ref_id)
    assert stored == ref and codes == result.local_short_codes
    assert "U1" in {entry.short_code for entry in codes}
    path = reopened.resolve_local_path(ref.image_ref_id)
    assert path.resolve().is_relative_to(live.asset_dir.resolve())
    png = path.read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and ref.byte_size == len(png)
    assert sha256(png).hexdigest() == ref.sha256
    with Image.open(path) as image:
        image.load()
        assert image.format == "PNG" and image.size == (ref.viewport.width_px, ref.viewport.height_px)

    # 回执只携带引用及短码。连同文本扫描常见图片字节表示，防止夹带图像。
    serialized = result.model_dump_json()
    assert "base64" not in serialized.lower()
    assert b64encode(png[:12]).decode() not in serialized
    assert "png_bytes" not in serialized and "89504e470d0a1a0a" not in serialized.lower()
    assert "\\u0089PNG" not in serialized and "PNG" not in result.content_text
    drawn = next(line for line in result.content_text.splitlines() if line.startswith("已绘制 "))
    assert "MOVEMENT_AND_PATH" in drawn and "FOCUS_TARGETS" in drawn
    assert "高亮焦点短码 U1" in result.content_text
    return ref.image_ref_id


async def test_layer2_t2_read_isolation_map(live, monkeypatch):
    """两角色各走短码和坐标视口，检验分页刷新、战术高亮和无效缓存拒绝。"""
    center = {"center_x": 2, "center_y": 2}
    for role in _ROLES:
        await _reject_map(live, role, center, "TURN_SYNC_REQUIRED")
    assert not (live.processes or live.connections)
    await live.start_server()
    turn = await live.sync()
    state = live.bundle.game_port._state
    original = state.perception.inspect_local_map
    overlays = []

    async def inspect_map(viewport, **kwargs):
        """旁录进入真实渲染路径的高亮输入，继续执行原方法。"""
        overlays.append(kwargs["overlay_input"])
        return await original(viewport, **kwargs)

    monkeypatch.setattr(state.perception, "inspect_local_map", inspect_map)
    images = {turn.overview_image_ref.image_ref_id}
    path = [[2, 2], [3, 2], [3, 3], [3, 2]]
    for role in _ROLES:
        await _reject_map(live, role, {"anchor_ref": "U1", **center}, "INVALID_MAP_ANCHOR")
        await _reject_map(live, role, {"center_x": 2, "center_y": -1}, "OUT_OF_MAP_BOUNDS")
        for anchor, refresh in (({"anchor_ref": "U1"}, False), (center, True)):
            start = len(live.calls)
            result = await live.invoke(role, _MAP, {
                **anchor, "radius": 2, "refresh_tiles": refresh,
                "overlays": ["SHORT_CODE_BADGES", "MOVEMENT_AND_PATH", "FOCUS_TARGETS"],
                "path_coords": path, "focus_refs": [101],
            })
            image_id = await _assert_picture(live, result)
            assert image_id not in images
            images.add(image_id)
            overlay, = overlays
            overlays.clear()
            assert overlay.path_coords == tuple(map(tuple, path))
            assert overlay.focus_short_codes == ("U1",)
            if refresh:
                _assert_map_pages(live.calls[start:])
            else:
                assert len(live.calls) == start
    # 保留回合身份，只撤销视野缓存，以单独覆盖旧缓存防线。
    state.invalidate()
    for role in _ROLES:
        await _reject_map(live, role, {"anchor_ref": "U1"}, "READ_CACHE_REQUIRED")


async def _deal_state(live, turn, read_only):
    """同一服务强制重读金币、交易、外交和回合序号，避开本地缓存。"""
    payloads = {}
    for name in ("get_turn_overview", "get_empire_intel", "get_diplomacy_overview", "get_bridge_status"):
        start = len(live.calls)
        result = await live.invoke(_ROLES[0], name, {})
        assert result.ok is True and result.is_infra_fault is False, result.content_text
        payloads[name] = live.single(start, name).payload()
    status = payloads["get_bridge_status"]
    assert status["runtime_mode"] == "MOCK" and status["read_only"] is read_only
    diplomacy = payloads["get_diplomacy_overview"]
    wars = {civ["player_id"]: civ["is_at_war"] for civ in diplomacy["major_civs"]}
    assert 1 in wars and all(type(war) is bool for war in wars.values())
    assert len(live.processes) == len(live.sessions) == len(live.connections) == 1
    process, = live.processes
    assert process.returncode is None
    gold = payloads["get_empire_intel"]["economy"]["gold"]
    assert diplomacy["current_deals"] and gold == _GOLD
    assert diplomacy["turn"] == payloads["get_turn_overview"]["turn_number"] == turn.turn_number
    assert status["turn_overview_auto_seq"] == turn.turn_seq
    assert live.bundle.game_port._state.require_turn().game_id == turn.game_id
    return process.pid, turn.game_id, turn.turn_number, turn.turn_seq, gold, diplomacy, wars


@pytest.mark.parametrize("live", [True, False], indirect=True, ids=["read-only", "writable"])
async def test_layer2_t2_read_isolation_deal(live, caplog):
    """双模式询价只发一次净化请求，并区分可写报价和 M2 只读守卫。"""
    read_only = live.read_only
    await live.start_server()
    turn = await live.sync()
    before = await _deal_state(live, turn, read_only)
    for role in _ROLES:
        args = {
            "target_player_id": 1, "evaluate_only": False, "confirm_token": _TOKENS[0],
            "deal_spec": {
                "confirm_token": _TOKENS[1],
                "from_us": [{
                    "type": "GOLD", "amount": 15, "confirm_token": _TOKENS[2], "evaluate_only": False,
                }],
            },
        }
        raw = json.dumps({
            "target_player_id": 2, "evaluate_only": False, "confirm_token": _TOKENS[3],
            "deal_spec": {"from_us": [{"type": "GOLD", "amount": 99}]},
        })
        start = len(live.calls)
        result = await live.invoke(role, _QUOTE, args, raw=raw)
        call = live.single(start, _NATIVE_QUOTE)
        assert call.arguments == {
            "target_player_id": 1, "evaluate_only": True,
            "close_after": True, "evaluate_mode": None, "is_peace_negotiation": False,
            "deal_spec": {"from_us": [{"type": "GOLD", "amount": 15}], "from_them": []},
        }
        assert call.reply is not None
        for blob in (json.dumps(call.arguments), call.reply.model_dump_json(), result.model_dump_json(), caplog.text):
            for token in _TOKENS:
                _assert_no_token_leak(blob, token)
        assert result.is_infra_fault is False and result.fault is None
        assert result.new_image_ref is None and not result.local_short_codes
        if read_only:
            raw_blocked = call.reply.structured_content
            if raw_blocked is None:
                raw_blocked = json.loads(next(item.text for item in call.reply.content if item.type == "text"))
            blocked = ReadOnlyBlockedDTO.model_validate(raw_blocked)
            assert blocked.blocked_by == "READ_ONLY_MODE" and blocked.executed is False
            assert blocked.tool_name == _NATIVE_QUOTE and blocked.error_reason
            assert result.ok is False and result.content_text.startswith("[READ_ONLY_MODE]")
            assert all(text in result.content_text for text in ("只读", "询价", "纠偏建议"))
        else:
            gold, wars = before[4], before[6]
            payload = call.payload()
            assert payload["gold_before"] == payload["gold_after"] == gold
            assert payload["gold_delta"] == 0
            assert payload["is_at_war_before"] is payload["is_at_war_after"] is wars[1]
            assert result.ok is True
            for item in (payload, json.loads(result.content_text)):
                assert item["evaluate_only"] is True and item["applied"] is False
                assert item["target_player_id"] == 1 and item["settlement_kind"] == "DIPLO_DEAL"
                assert item["deal_snapshot"]["items"][0]["gold_amount"] == 15
        assert await _deal_state(live, turn, read_only) == before

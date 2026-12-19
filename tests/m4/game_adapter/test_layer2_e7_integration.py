"""E7 公开工厂与 B 通道的真实 stdio MOCK 实证。

仅在仓外临时目录运行，直接旁录子进程管道，不伪造回包、不发送签约或二次确认。
每个节点独占同局进程，异常退出时也须关闭公开端口并核验整棵进程树。
"""

from __future__ import annotations

import asyncio
from base64 import b64encode
from dataclasses import dataclass, field, replace
from hashlib import sha256
import inspect
import json
from typing import Any, Literal

import mcp.client.stdio as stdio_client
import pytest

from civ5_agent_console.orchestrator.game_adapter import (
    AgentReadOnlyToolsAdapter,
    DeterministicGameAdapter,
    GameAdapterBundle,
    GameAdapterTransportConfig,
    McpSessionManager,
    McpSessionStateEnum,
    PerceptionServiceConfig,
    create_game_adapter,
)
from civ5_agent_console.orchestrator.ports import (
    AgentReadOnlyToolsPort,
    DeterministicGamePort,
    GameAdapterFaultError,
    ShortCodeResolverPort,
)
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.schemas.orchestrator import ReadOnlyToolResultDTO, TurnSyncContextDTO

from ._layer2_process_guard import ProcessIdentity, assert_process_tree_identities_exited
from .test_layer0_integration import stdio_processes
from .test_layer1_perception_unit import DiskStore
from .test_layer2_e3_integration import (
    _assert_no_token_leak,
    _close_and_verify_processes,
    _record_process_pids,
)
from .test_layer2_e6_integration import _GOLD, _KEY_FIELDS, _TURN, readonly_stdio

_Role = Literal["TIER1_ADVISOR", "TIER2_CHIEF"]
_ROLES: tuple[_Role, ...] = ("TIER1_ADVISOR", "TIER2_CHIEF")
_GAME = "e7-6-stdio-mock"
_MAP = "inspect_local_map"
_QUOTE = "evaluate_diplomatic_deal"
_NATIVE = "propose_or_execute_deal"
_PAGE_SIZE = 5
_TOKENS = tuple(f"tok_{n:032x}" for n in range(1, 5))


@dataclass
class _Wire:
    """按 JSON-RPC 行保留双向报文，避免 SDK 解包或 DTO 默认值掩盖字段缺失。"""

    calls: list[dict[str, Any]] = field(default_factory=list)
    replies: dict[int | str, dict[str, Any]] = field(default_factory=dict)

    def attach(self, process, monkeypatch) -> None:
        """在 SDK 已创建的真实管道上透明转发字节，按换行重组可能跨块的 UTF-8 回包。"""
        send, receive = process.stdin.send, process.stdout.receive
        pending = bytearray()

        async def send_request(data):
            """记录 SDK 每次发出的完整行，随后原样写入真实 MOCK。"""
            for line in data.splitlines():
                request = json.loads(line)
                if request.get("method") == "tools/call":
                    self.calls.append(request)
            await send(data)

        async def receive_reply(*args, **kwargs):
            """原样返回读取块，按请求编号关联完整回包并忽略通知。"""
            data = await receive(*args, **kwargs)
            pending.extend(data)
            while b"\n" in pending:
                line, _, rest = pending.partition(b"\n")
                pending[:] = rest
                reply = json.loads(line)
                if "id" in reply and "method" not in reply:
                    assert reply["id"] not in self.replies
                    self.replies[reply["id"]] = reply
            return data

        monkeypatch.setattr(process.stdin, "send", send_request)
        monkeypatch.setattr(process.stdout, "receive", receive_reply)

    def payload(self, request: dict[str, Any]) -> dict[str, Any]:
        """按原始请求 ID 提取服务端业务对象，拒绝 JSON-RPC 或工具层错误。"""
        reply = self.replies[request["id"]]
        assert request["jsonrpc"] == reply["jsonrpc"] == "2.0"
        assert "error" not in reply
        result = reply["result"]
        assert result.get("isError", False) is False
        payload = result.get("structuredContent")
        if payload is None:
            payload = json.loads(next(item["text"] for item in result["content"] if item["type"] == "text"))
        assert isinstance(payload, dict) and payload
        return payload

    def single(self, start: int, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """要求窗口内只有指定的一次下行，杜绝旁路写入、重试或令牌核销。"""
        assert [call["params"]["name"] for call in self.calls[start:]] == [name]
        request = self.calls[start]
        return request["params"]["arguments"], self.payload(request)


@dataclass
class _Live:
    """把公开端口与本节点独占的抓包、资产和进程记录绑定在一起。"""

    bundle: GameAdapterBundle
    store: DiskStore
    wire: _Wire
    processes: list[Any]
    identities: set[ProcessIdentity] = field(default_factory=set)

    async def sync(self) -> TurnSyncContextDTO:
        """仅经公开 A 端口同步，并在进程尚存活时采集其后代。"""
        turn = await asyncio.wait_for(self.bundle.game_port.sync_turn_context(_GAME), 30)
        _record_process_pids(self.processes, self.identities)
        assert len(self.processes) == 1 and self.processes[0].returncode is None
        assert (turn.game_id, turn.turn_number) == (_GAME, _TURN)
        return turn

    async def invoke(
        self, role: _Role, name: str, args: dict[str, Any], *, raw: str = "{}", timeout: float = 15,
    ) -> ReadOnlyToolResultDTO:
        """通过公开 B 端口调用，核对请求关联和原始参数不被就地改写。"""
        call = ToolCallDTO(
            call_id=f"{role}-{name}-{len(self.wire.calls)}", tool_name=name,
            arguments=args, raw_arguments_json=raw,
        )
        original = call.model_copy(deep=True)
        result = await asyncio.wait_for(
            self.bundle.readonly_tools_port.invoke_tool(role, call, game_id=_GAME, turn_number=_TURN),
            timeout,
        )
        assert call == original
        assert (result.call_id, result.tool_name) == (call.call_id, name)
        return result


@pytest.fixture
async def live(tmp_path, readonly_stdio, stdio_processes, monkeypatch, request):
    """复用 E6 仓外快照，只有显式参数化的可写节点移除启动开关。"""
    assert "--read-only" in readonly_stdio.args
    stdio = readonly_stdio
    if getattr(request, "param", "readonly") == "writable":
        stdio = replace(stdio, args=tuple(arg for arg in stdio.args if arg != "--read-only"))
    wire = _Wire()
    spawn = stdio_client._create_platform_compatible_process

    async def spawn_and_record(*args, **kwargs):
        """串接已有的进程追踪夹具，保留 SDK 真实进程及关闭机制。"""
        process = await spawn(*args, **kwargs)
        wire.attach(process, monkeypatch)
        return process

    monkeypatch.setattr(stdio_client, "_create_platform_compatible_process", spawn_and_record)
    store = DiskStore(tmp_path)
    bundle = create_game_adapter(
        config=GameAdapterTransportConfig(stdio=stdio), asset_store=store,
        perception_config=PerceptionServiceConfig(page_size=_PAGE_SIZE),
    )
    instance = _Live(bundle, store, wire, stdio_processes)
    try:
        yield instance
    finally:
        # 先验证公开关闭路径，失败时仍通过共享状态兜底，并核对已采样的全部进程身份。
        _record_process_pids(stdio_processes, instance.identities)
        try:
            await asyncio.wait_for(bundle.game_port.aclose(), 15)
            assert bundle.game_port._state._session.state is McpSessionStateEnum.CLOSED
        finally:
            await _close_and_verify_processes(
                bundle.game_port._state, stdio_processes, instance.identities
            )
        assert len(stdio_processes) == 1


def _assert_public_contract(bundle: GameAdapterBundle, store: DiskStore) -> None:
    """按未绑定签名逐项比对三端口，并核对各操作实际持有的共享对象。"""
    assert not inspect.iscoroutinefunction(create_game_adapter)
    assert inspect.signature(create_game_adapter) == inspect.Signature([
        inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=None, annotation=annotation)
        for name, annotation in (
            ("config", "GameAdapterTransportConfig | None"),
            ("asset_store", "MediaAssetStorePort | None"),
            ("perception_config", "PerceptionServiceConfig | None"),
        )
    ], return_annotation="GameAdapterBundle")
    game, tools, codes = bundle.game_port, bundle.readonly_tools_port, bundle.shortcode_port
    assert isinstance(bundle, GameAdapterBundle)
    assert isinstance(game, DeterministicGameAdapter) and isinstance(tools, AgentReadOnlyToolsAdapter)
    sync_names, async_names = set(), set()
    for instance, port in (
        (game, DeterministicGamePort), (tools, AgentReadOnlyToolsPort), (codes, ShortCodeResolverPort),
    ):
        assert isinstance(instance, port)
        for name, contract in inspect.getmembers(port, inspect.isfunction):
            if name.startswith("_"):
                continue
            method = getattr(type(instance), name)
            assert inspect.signature(method) == inspect.signature(contract), name
            assert inspect.iscoroutinefunction(method) is inspect.iscoroutinefunction(contract), name
            (async_names if inspect.iscoroutinefunction(method) else sync_names).add(name)
    assert sync_names == {"resolve_entity", "format_index_markdown", "list_tool_specs"}
    assert async_names == {
        "sync_turn_context", "get_tactical_candidates", "execute_command", "scan_turn_blockers",
        "end_turn_and_wait_sync", "aclose", "invoke_tool",
    }
    for method, argument, output in (
        (type(game).save_turn_snapshot, "tag", "str"),
        (type(game).load_turn_snapshot, "snapshot_path", "LoadSnapshotResultDTO"),
    ):
        assert inspect.iscoroutinefunction(method)
        assert inspect.signature(method) == inspect.Signature([
            inspect.Parameter("self", inspect.Parameter.POSITIONAL_OR_KEYWORD),
            inspect.Parameter(argument, inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation="str"),
        ], return_annotation=output)

    state = game._state
    for operation in (
        game._tactical, game._commands, game._blockers, game._tail_sync, game._snapshots,
        tools._operations, codes, game._commands._kernel,
    ):
        assert operation._state is state
    assert game._commands._kernel is game._tail_sync._kernel
    assert isinstance(state._session, McpSessionManager)
    assert state.perception._session is state and state.perception.resolver is state.resolver
    assert state.perception._asset_store is store


@pytest.mark.asyncio
async def test_layer2_e7_integration_factory_lifecycle(live):
    """验证本地操作零启动、首次同步单进程、关闭后双通道快速失败且旧索引消失。"""
    bundle = live.bundle
    game, tools, codes = bundle.game_port, bundle.readonly_tools_port, bundle.shortcode_port
    _assert_public_contract(bundle, live.store)
    session = game._state._session
    first, second = (tools.list_tool_specs(role) for role in _ROLES)
    assert first == second and len(first) == 27
    assert {spec.name for spec in first} == set(_KEY_FIELDS) | {_MAP, _QUOTE}
    first[0].parameters_json_schema.clear()
    assert all(tools.list_tool_specs(role) == second for role in _ROLES)
    assert codes.resolve_entity("U1") is None and codes.format_index_markdown() == ""
    assert not live.processes and not live.wire.calls and session.state is McpSessionStateEnum.IDLE

    turn = await live.sync()
    assert game._state._session is session and session.state is McpSessionStateEnum.READY
    assert codes.resolve_entity("U1", "UNIT") in turn.short_codes
    assert codes.format_index_markdown() == turn.short_code_table_md
    assert "U1" in turn.short_code_table_md
    assert (await live.store.list_turn_assets(_GAME, _TURN)) == [turn.overview_image_ref]
    await _read_state(live, turn, read_only=True)
    assert len(live.processes) == 1 and live.processes[0].returncode is None

    await asyncio.wait_for(game.aclose(), 15)
    await asyncio.to_thread(assert_process_tree_identities_exited, live.identities)
    closed_at = len(live.wire.calls)
    assert codes.resolve_entity("U1") is None and codes.format_index_markdown() == ""
    with pytest.raises(GameAdapterFaultError) as fault:
        await asyncio.wait_for(game.sync_turn_context(_GAME), 2)
    assert fault.value.fault.code == "ADAPTER_UNAVAILABLE"
    for role in _ROLES:
        result = await live.invoke(role, "get_turn_overview", {}, timeout=2)
        assert result.ok is False and result.is_infra_fault is True
        assert result.fault is not None and result.fault.confirmation_sent is False
    assert len(live.wire.calls) == closed_at and len(live.processes) == 1


async def _read_state(live: _Live, turn: TurnSyncContextDTO, *, read_only: bool) -> dict[str, Any]:
    """强制从同一进程重读局态，桥接状态只比较回合序号以排除心跳和耗时噪声。"""
    data = {}
    for name in ("get_turn_overview", "get_empire_intel", "get_diplomacy_overview", "get_bridge_status"):
        start = len(live.wire.calls)
        result = await live.invoke(_ROLES[0], name, {})
        assert result.ok is True and result.is_infra_fault is False, result.content_text
        _, data[name] = live.wire.single(start, name)
    assert len(live.processes) == 1 and live.processes[0].returncode is None
    status = data["get_bridge_status"]
    assert status["runtime_mode"] == "MOCK" and status["read_only"] is read_only
    diplomacy = data["get_diplomacy_overview"]
    wars = {civ["player_id"]: civ["is_at_war"] for civ in diplomacy["major_civs"]}
    assert 1 in wars and all(type(value) is bool for value in wars.values())
    assert diplomacy["current_deals"] and data["get_empire_intel"]["economy"]["gold"] == _GOLD
    assert data["get_turn_overview"]["turn_number"] == diplomacy["turn"] == turn.turn_number
    assert type(status["turn_overview_auto_seq"]) is int and status["turn_overview_auto_seq"] == turn.turn_seq
    return {
        "pid": live.processes[0].pid, "game_id": turn.game_id, "turn": diplomacy["turn"],
        "turn_overview_auto_seq": status["turn_overview_auto_seq"],
        "gold": data["get_empire_intel"]["economy"]["gold"], "deals": diplomacy["current_deals"],
        "wars": wars, "diplomacy": diplomacy,
    }


async def _reject_map(live: _Live, role: _Role, args: dict[str, Any], code: str) -> None:
    """即使显式请求刷新，非法或无有效缓存的视口也不得下行或生成资产。"""
    start, assets = len(live.wire.calls), len(live.store.calls)
    result = await live.invoke(role, _MAP, {**args, "refresh_tiles": True})
    assert result.ok is False and result.is_infra_fault is False and result.fault is None
    assert result.content_text.startswith(f"[{code}]") and "纠偏建议" in result.content_text
    if code in {"TURN_SYNC_REQUIRED", "READ_CACHE_REQUIRED"}:
        assert "sync_turn_context" in result.content_text
    assert result.new_image_ref is None and not result.local_short_codes
    assert len(live.wire.calls) == start and len(live.store.calls) == assets


def _assert_pages(wire: _Wire, start: int) -> None:
    """独立核对刷新窗口的页码、范围、末页和地块总量，排除误计首同步的分页。"""
    calls = wire.calls[start:]
    assert len(calls) > 1
    assert all(call["params"]["name"] == "get_explored_map" for call in calls)
    pages = [wire.payload(call) for call in calls]
    windows = set()
    for number, (call, page) in enumerate(zip(calls, pages), 1):
        args = call["params"]["arguments"]
        windows.add(tuple(args[key] for key in ("x1", "y1", "x2", "y2")))
        assert args["page"] == page["page"] == number
        assert args["page_size"] == page["page_size"] == _PAGE_SIZE
        assert page["total_pages"] == len(calls) and page["has_more"] is (number < len(calls))
    assert len(windows) == 1
    assert sum(len(page["tiles"]) for page in pages) == pages[0]["matched_total"]


async def _assert_picture(live: _Live, result: ReadOnlyToolResultDTO) -> None:
    """读回新图及短码元数据，核对 PNG、实际高亮与纯文本回执。"""
    assert result.ok is True and result.is_infra_fault is False and result.fault is None, result.content_text
    ref = result.new_image_ref
    assert ref is not None and (ref.game_id, ref.turn_number) == (_GAME, _TURN)
    assert (ref.viewport.center_x, ref.viewport.center_y, ref.viewport.radius) == (2, 2, 2)
    stored, codes = await live.store.get_asset_meta(ref.image_ref_id)
    assert stored == ref and codes == result.local_short_codes
    assert "U1" in {entry.short_code for entry in codes}
    png = live.store.resolve_local_path(ref.image_ref_id).read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and ref.byte_size == len(png)
    assert ref.sha256 == sha256(png).hexdigest()
    text = result.content_text
    drawn = next(line for line in text.splitlines() if line.startswith("已绘制 "))
    assert "MOVEMENT_AND_PATH" in drawn and "FOCUS_TARGETS" in drawn
    assert "高亮焦点短码 U1" in text and "局部" in text
    assert "base64" not in text.lower() and b64encode(png[:12]).decode() not in text
    assert "PNG" not in text and "png_bytes" not in text and repr(png[:12])[2:-1] not in text


@pytest.mark.asyncio
async def test_layer2_e7_integration_readonly_map(live, monkeypatch):
    """两角色都以短码读缓存、以坐标跨页刷新，验证路径回折、焦点转换及旧图前拒。"""
    center = {"center_x": 2, "center_y": 2}
    for role in _ROLES:
        await _reject_map(live, role, center, "TURN_SYNC_REQUIRED")
    assert not live.processes
    turn = await live.sync()
    before = await _read_state(live, turn, read_only=True)
    state = live.bundle.game_port._state
    inspect_map = state.perception.inspect_local_map
    overlays = []

    async def record_overlay(viewport, **kwargs):
        """旁录进入感知层的真实路径与短码，继续调用原方法完成渲染和落盘。"""
        overlays.append(kwargs["overlay_input"])
        return await inspect_map(viewport, **kwargs)

    monkeypatch.setattr(state.perception, "inspect_local_map", record_overlay)
    images = {turn.overview_image_ref.image_ref_id}
    path = [[2, 2], [3, 2], [3, 3], [3, 2]]
    for role in _ROLES:
        await _reject_map(live, role, {"anchor_ref": "U1", **center}, "INVALID_MAP_ANCHOR")
        await _reject_map(live, role, {"center_x": 2, "center_y": -1}, "OUT_OF_MAP_BOUNDS")
        for anchor, refresh in (({"anchor_ref": "U1"}, False), (center, True)):
            start = len(live.wire.calls)
            result = await live.invoke(role, _MAP, {
                **anchor, "radius": 2, "refresh_tiles": refresh,
                "overlays": ["SHORT_CODE_BADGES", "MOVEMENT_AND_PATH", "FOCUS_TARGETS"],
                "path_coords": path, "focus_refs": [101],
            })
            await _assert_picture(live, result)
            assert result.new_image_ref.image_ref_id not in images
            images.add(result.new_image_ref.image_ref_id)
            assert len(overlays) == 1
            overlay = overlays.pop()
            assert overlay.path_coords == tuple(map(tuple, path))
            assert overlay.focus_short_codes == ("U1",)
            if refresh:
                _assert_pages(live.wire, start)
            else:
                assert len(live.wire.calls) == start
    assert await _read_state(live, turn, read_only=True) == before
    # 只撤销视野而保留回合身份，确保真正触达局部图的旧缓存防线。
    state.invalidate()
    for role in _ROLES:
        await _reject_map(live, role, {"anchor_ref": "U1"}, "READ_CACHE_REQUIRED")


async def _quote(live: _Live, role: _Role) -> tuple[ReadOnlyToolResultDTO, dict[str, Any]]:
    """注入三层令牌及相互冲突的交易，逐次验证管道只放行净化后的唯一询价。"""
    args = {
        "target_player_id": 1, "evaluate_only": False, "confirm_token": _TOKENS[0],
        "deal_spec": {
            "confirm_token": _TOKENS[1],
            "from_us": [{"type": "GOLD", "amount": 15, "confirm_token": _TOKENS[2], "evaluate_only": False}],
        },
    }
    raw = json.dumps({
        "target_player_id": 2, "evaluate_only": False, "confirm_token": _TOKENS[3],
        "deal_spec": {"from_us": [{"type": "GOLD", "amount": 99}]},
    })
    start = len(live.wire.calls)
    result = await live.invoke(role, _QUOTE, args, raw=raw)
    sent, payload = live.wire.single(start, _NATIVE)
    assert sent["evaluate_only"] is True
    assert "confirm_token" not in json.dumps(sent)
    assert sent["target_player_id"] == 1
    assert sent["deal_spec"] == {"from_us": [{"type": "GOLD", "amount": 15}], "from_them": []}
    for token in _TOKENS:
        _assert_no_token_leak(result.model_dump_json(), token)
        _assert_no_token_leak(json.dumps(sent), token)
    assert result.new_image_ref is None and not result.local_short_codes
    return result, payload


@pytest.mark.asyncio
async def test_layer2_e7_integration_readonly_guard(live):
    """用原始拒绝证明 M2 只读守卫先于询价生效，逐角色复查局态。"""
    turn = await live.sync()
    before = await _read_state(live, turn, read_only=True)
    for role in _ROLES:
        result, payload = await _quote(live, role)
        assert payload["blocked_by"] == "READ_ONLY_MODE" and payload["executed"] is False
        assert payload["tool_name"] == _NATIVE and payload["error_reason"]
        assert result.ok is False and result.is_infra_fault is False and result.fault is None
        assert result.content_text.startswith("[READ_ONLY_MODE]") and "只读" in result.content_text
        assert "询价" in result.content_text and "纠偏建议" in result.content_text
        assert await _read_state(live, turn, read_only=True) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("live", ["writable"], indirect=True)
async def test_layer2_e7_integration_writable_deal_isolation(live):
    """在可写 MOCK 上逐角色核对原始未成交回包、报价明细与同局零变更。"""
    turn = await live.sync()
    before = await _read_state(live, turn, read_only=False)
    for role in _ROLES:
        result, payload = await _quote(live, role)
        assert payload["evaluate_only"] is True and payload["applied"] is False
        assert payload["gold_before"] == payload["gold_after"] == before["gold"]
        assert payload["gold_delta"] == 0
        assert payload["is_at_war_before"] is payload["is_at_war_after"] is before["wars"][1]
        assert result.ok is True and result.is_infra_fault is False and result.fault is None
        quote = json.loads(result.content_text)
        for item in (payload, quote):
            assert item["evaluate_only"] is True and item["applied"] is False
            assert item["target_player_id"] == 1 and item["settlement_kind"] == "DIPLO_DEAL"
            assert item["deal_snapshot"]["items"][0]["gold_amount"] == 15
        assert await _read_state(live, turn, read_only=False) == before

"""从公开适配器入口回归 B 通道调用、A/B 隔离及协议脱敏。"""

from __future__ import annotations

from base64 import b64encode
from collections import UserDict
from contextlib import asynccontextmanager
from copy import deepcopy
import json
import logging
from pathlib import Path

import httpx2
import pytest

from civ5_agent_console.orchestrator.game_adapter import GameAdapterBundle, create_game_adapter, mcp_session
from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StreamableHttpTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_read_catalog import get_native_definition
from civ5_agent_console.orchestrator.game_adapter.perception import PerceptionServiceConfig
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.schemas.orchestrator import ReadOnlyToolResultDTO, TailSyncStatusEnum
from civ5_agent_console.schemas.world_map import ExploredTileCityDTO

from .test_layer0_session_unit import (
    HANDSHAKE_PROTOCOL_VERSION,
    MemoryMcpServer,
    build_config,
    error_text_reply,
    ok_reply,
)
from .test_layer1_perception_unit import INTEL, MAP, DiskStore, ScriptSession, _tile, _view
from .test_layer2_e7_deal_invoke import _ok as _deal_outcome
from .test_layer2_read_tools import _NATIVE_CASES
from .test_layer2_t1_public_tail import (
    BRIDGE,
    END,
    SEQ,
    TURN,
    WAIT,
    Clock,
    TailWire,
    _confirm_payload,
    _end_turn_raw,
    _http_client_factory,
    _install_clock,
    _no_blocking_status,
    _wait_raw,
)
from .test_layer2_t1_public_write_confirmation import (
    _assert_log_records_no_secrets,
    _assert_no_secrets,
)

_ROLES = ("TIER1_ADVISOR", "TIER2_CHIEF")
_GAME = "game-A"
_LOCAL = "inspect_local_map"
_DEAL = "evaluate_diplomatic_deal"
_DEAL_WIRE = "propose_or_execute_deal"
_UNIT = "get_unit_context_and_candidates"
_CITY = "get_city_detail"
_REDACTED = "***REDACTED***"
_CENTER = {"center_x": 3, "center_y": 2}
_DEAL_ARGS = {"target_player_id": 1, "deal_spec": {"from_us": [{"type": "GOLD", "amount": 15}]}}
_DEAL_DOWNLINK = {
    "target_player_id": 1,
    "evaluate_only": True,
    "evaluate_mode": None,
    "is_peace_negotiation": False,
    "close_after": True,
    "deal_spec": {"from_us": [{"type": "GOLD", "amount": 15}], "from_them": []},
}
_PERCEPTION = PerceptionServiceConfig(page_size=2, overview_viewport=_view(full=True))
_BOARD_PAGES = [
    {"page": page, "page_size": 2, "only_visible": False, "x1": 2, "y1": 1, "x2": 4, "y2": 3}
    for page in (1, 2)
]

# 独立固定真实传输参数，覆盖七个短码槽及原生工具填入的默认值。
_NATIVE_DOWNLINK = {
    _UNIT: {"unit_id": 7, "radius": 3},
    BRIDGE: {"include_end_turn_status": True},
    WAIT: {"after_turn_seq": SEQ, "timeout_sec": 1.0, "interrupt_on_diplo_prompt": True},
    INTEL: {"scope": "ALL", "include_details": False},
    _CITY: {"city_id": 10, "include_purchasable": True},
    "get_progression_options": {"scope": "UNIT_PROMOTIONS", "unit_id": 7},
    "get_city_production_options": {"city_id": 10, "include_unavailable": True},
    "get_city_citizens": {"city_id": 10},
    "get_diplomacy_overview": {"include_tradeable": True, "include_current_deals": True},
    "get_trade_routes_overview": {"unit_id": 7},
    MAP: {
        "page": 2, "page_size": 200, "x1": None, "y1": None, "x2": None, "y2": None, "only_visible": False,
    },
    "preview_unit_path": {
        "unit_id": 7, "targets": [{"target_x": 4, "target_y": 2, "label": "过河"}],
        "ignore_friendly_blocking": True,
    },
}
_TOOL_NAMES = (*_NATIVE_CASES, _LOCAL, _DEAL)


def _board():
    """配置两页局部地块，包含可见己方实体和历史披露过的迷雾城市。"""
    world = ScriptSession()
    world.tiles.extend([
        _tile(4, 2, city=ExploredTileCityDTO(city_id=10, owner_id=1, name="主城", pop=4, hp=180)),
        _tile(2, 2, fog=True, city=ExploredTileCityDTO(city_id=11, owner_id=2, name="雾中城", pop=3)),
        _tile(3, 1),
    ])
    return world


@asynccontextmanager
async def _memory_bundle(monkeypatch, tmp_path, *, wire=None, config=None):
    """由公开工厂装配对象，只把 MCP 传输接到进程内存流。"""
    wire = TailWire(_board()) if wire is None else wire
    store = DiskStore(tmp_path)
    bundle = create_game_adapter(
        config=build_config() if config is None else config,
        asset_store=store,
        perception_config=_PERCEPTION,
    )
    assert type(bundle) is GameAdapterBundle
    monkeypatch.setattr(bundle.game_port._state._session, "_transport_factory", wire.factory)
    try:
        yield bundle, wire, store
    finally:
        await bundle.game_port.aclose()


async def _synchronize(bundle, wire):
    """完成公开同步并清空握手后的工具记录，隔离被测请求的下行。"""
    context = await bundle.game_port.sync_turn_context()
    assert (context.game_id, context.turn_number, context.turn_seq) == (_GAME, TURN, SEQ)
    wire.reset_calls()
    return context


async def _invoke(bundle, name, arguments=None, *, role=_ROLES[0], game_id=_GAME, turn=TURN, raw="{}"):
    """发送有独立标识的公开请求，核对成功、拒绝和故障均原样回传标识。"""
    call = ToolCallDTO(
        call_id=f"public-read-{role}-{name}",
        tool_name=name,
        arguments=arguments if type(arguments) is dict else {},
        raw_arguments_json=raw,
    )
    if arguments is not None and type(arguments) is not dict:
        # 保留 Python 容器的实际类型，让公开调用层检查异常值。
        call = call.model_copy(update={"arguments": arguments})
    result = await bundle.readonly_tools_port.invoke_tool(role, call, game_id=game_id, turn_number=turn)
    assert type(result) is ReadOnlyToolResultDTO
    assert (result.call_id, result.tool_name) == (call.call_id, call.tool_name)
    assert result.content_text.strip()
    return result


def _assert_ok(result):
    """固定成功回执的三个状态字段。"""
    assert result.ok is True and result.is_infra_fault is False and result.fault is None, result


def _assert_rejected(result, code, hint):
    """要求自愈失败带对应纠偏提示，且不交付新资产。"""
    assert result.ok is False and result.is_infra_fault is False and result.fault is None, result
    assert f"[{code}]" in result.content_text and "纠偏建议" in result.content_text
    assert hint in result.content_text
    assert result.new_image_ref is None and result.local_short_codes == []


def _assert_fault(result, code):
    """要求故障回执有稳定故障码，确认从未发送，且不交付新资产。"""
    assert result.ok is False and result.is_infra_fault is True and result.fault is not None, result
    assert result.fault.code == code, result.fault
    assert result.fault.confirmation_sent is False
    assert result.new_image_ref is None and result.local_short_codes == []


def _bridge_response():
    """故意填满运行模式、路径和诊断，验证公开回执沿游戏字段白名单投影。"""
    status = _no_blocking_status().model_dump(mode="json")
    return {
        "turn_overview_auto_seq": SEQ,
        "end_turn_status": status | {"runtime_mode": "LIVE", "db_path": "hidden-database"},
        "runtime_mode": "LIVE",
        "read_only": True,
        "connected": True,
        "active_session_id": "hidden-session",
        "db_path": "hidden-database",
        "snapshot_path": "hidden-snapshot",
        "heartbeat": {"turn": TURN, "clock_ms": 999},
        "ping": {"pong": "hidden-ping"},
    }


def _assert_quote(result):
    """确认报价返回可用的领域数据，且没有真实签署语义。"""
    payload = json.loads(result.content_text)
    assert payload["evaluate_only"] is True and payload["applied"] is False
    assert payload["target_player_id"] == 1 and payload["settlement_kind"] == "DIPLO_DEAL"
    assert payload["evaluate_mode"] == "WHAT_AI_WANTS" and payload["timed_out"] is False
    assert payload["deal_snapshot"]["items"][0]["gold_amount"] == 20
    assert "询价" in payload["summary"] and "未签约" in payload["summary"]


async def _assert_picture(result, store, overview_image):
    """比较实际落盘图像、视口与短码，确认原总图和新局部图字节未进入回执。"""
    image = result.new_image_ref
    assert image is not None and image.image_ref_id != overview_image.image_ref_id
    assert (image.game_id, image.turn_number) == (_GAME, TURN)
    assert (image.viewport.center_x, image.viewport.center_y, image.viewport.radius) == (3, 2, 1)
    assert await store.get_asset_meta(image.image_ref_id) == (image, result.local_short_codes)
    assert {"U1", "C1"} <= {item.short_code for item in result.local_short_codes}
    assert len(store.calls) == 2
    serialized = result.model_dump_json()
    for ref in (overview_image, image):
        png = store.resolve_local_path(ref.image_ref_id).read_bytes()
        assert png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) == ref.byte_size
        assert b64encode(png).decode("ascii") not in serialized
        assert b64encode(png[:48]).decode("ascii") not in serialized
    assert "base64," not in serialized


@pytest.mark.parametrize("role", _ROLES, ids=_ROLES)
@pytest.mark.parametrize("name", _TOOL_NAMES, ids=_TOOL_NAMES)
async def test_layer2_public_read_all_tools(monkeypatch, tmp_path, role, name):
    """两个角色逐项走真实适配器、传输和 DTO 投影，覆盖公开目录的 54 种组合。"""
    async with _memory_bundle(monkeypatch, tmp_path) as (bundle, wire, store):
        context = await _synchronize(bundle, wire)
        specs = bundle.readonly_tools_port.list_tool_specs(role)
        assert len(specs) == len(_TOOL_NAMES) == 27
        assert {spec.name for spec in specs} == set(_TOOL_NAMES)

        if name == _LOCAL:
            arguments = {"anchor_ref": "U1", "radius": 1, "overlays": ["SHORT_CODE_BADGES"]}
            result = await _invoke(bundle, name, arguments, role=role)
            _assert_ok(result)
            assert wire.raw_calls == []
            await _assert_picture(result, store, context.overview_image_ref)
            return
        if name == _DEAL:
            wire.queue_ok(_DEAL_WIRE, _deal_outcome().raw_payload)
            result = await _invoke(bundle, name, _DEAL_ARGS, role=role)
            _assert_ok(result)
            assert wire.raw_calls == [(_DEAL_WIRE, _DEAL_DOWNLINK)]
            _assert_quote(result)
            return

        arguments, raw = _NATIVE_CASES[name]
        if name == BRIDGE:
            arguments, raw = {}, _bridge_response()
        elif name == WAIT:
            arguments, raw = {"after_turn_seq": SEQ}, _wait_raw()
        wire.queue_ok(name, raw)
        result = await _invoke(bundle, name, arguments, role=role)
        _assert_ok(result)
        assert wire.raw_calls == [(name, _NATIVE_DOWNLINK.get(name, {}))]
        assert result.new_image_ref is None and result.local_short_codes == []
        payload = json.loads(result.content_text)
        if name == BRIDGE:
            assert payload == {
                "turn_overview_auto_seq": SEQ, "end_turn_status": _no_blocking_status().model_dump(mode="json"),
            }
        elif name == WAIT:
            assert payload == {
                "synced": False, "turn_seq": SEQ, "waited_ms": 0, "interrupted_by_diplo_prompt": False,
            }
        else:
            expected = get_native_definition(name).expected_model.model_validate(raw)
            assert payload == expected.model_dump(mode="json")


@pytest.mark.parametrize("role", _ROLES, ids=_ROLES)
async def test_layer2_public_read_status_can_omit_blockers_and_wait_accepts_five(monkeypatch, tmp_path, role):
    """核对可省略阻塞信息的状态投影，以及等待上限 5 秒确实可下行。"""
    async with _memory_bundle(monkeypatch, tmp_path) as (bundle, wire, _):
        await _synchronize(bundle, wire)
        wire.queue_ok(BRIDGE, _bridge_response())
        status = await _invoke(bundle, BRIDGE, {"include_end_turn_status": False}, role=role)
        _assert_ok(status)
        assert json.loads(status.content_text) == {"turn_overview_auto_seq": SEQ}
        wire.queue_ok(WAIT, _wait_raw())
        wait = await _invoke(bundle, WAIT, {"timeout_sec": 5, "after_turn_seq": SEQ}, role=role)
        _assert_ok(wait)
        assert wire.raw_calls == [
            (BRIDGE, {"include_end_turn_status": False}),
            (WAIT, {"timeout_sec": 5.0, "after_turn_seq": SEQ, "interrupt_on_diplo_prompt": True}),
        ]


async def test_layer2_public_read_wait_preserves_a_tail_baseline(monkeypatch, tmp_path):
    """B 观察推进后旧图失效，A 以原序号续等并完成唯一一次 end_turn。"""
    async with _memory_bundle(monkeypatch, tmp_path) as (bundle, wire, store):
        await _synchronize(bundle, wire)
        _install_clock(bundle, Clock(), poll=0.125)
        wire.queue_ok(END, _end_turn_raw())
        wire.queue_ok(WAIT, _wait_raw())
        waiting = await bundle.game_port.end_turn_and_wait_sync(SEQ, wait_timeout_sec=0.125)
        assert waiting.status is TailSyncStatusEnum.WAIT_HEARTBEAT_TIMEOUT
        assert wire.tool_names() == [BRIDGE, END, WAIT]

        wire.advance_world(TURN + 1, SEQ + 2)
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 2, ready=True))
        before_b = len(wire.raw_calls)
        observed = await _invoke(bundle, WAIT, {"after_turn_seq": SEQ}, role=_ROLES[1])
        _assert_ok(observed)
        payload = json.loads(observed.content_text)
        assert payload["synced"] is True and payload["turn_seq"] == SEQ + 2
        assert payload["overview"]["turn_number"] == TURN + 1
        assert wire.raw_calls[before_b:] == [(WAIT, _NATIVE_DOWNLINK[WAIT])]
        assert bundle.shortcode_port.resolve_entity("U1") is None
        stale = await _invoke(bundle, _LOCAL, {**_CENTER, "refresh_tiles": True})
        _assert_rejected(stale, "TURN_STALE_RESYNC_REQUIRED", "sync_turn_context")
        assert len(wire.raw_calls) == before_b + 1 and len(store.calls) == 1

        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 2, ready=True))
        ready = await bundle.game_port.end_turn_and_wait_sync(None, wait_timeout_sec=2)
        assert ready.status is TailSyncStatusEnum.NEXT_TURN_READY
        assert (ready.new_turn_number, ready.new_turn_seq) == (TURN + 1, SEQ + 2)
        assert len(wire.calls_for(END)) == 1
        assert wire.calls_for(WAIT) == [
            {**_NATIVE_DOWNLINK[WAIT], "timeout_sec": timeout} for timeout in (0.125, 1.0, 2.0)
        ]


async def test_layer2_public_read_wait_invalidates_current_view(monkeypatch, tmp_path):
    """从有效视野开始，验证仅 B 等待也会撤销旧实体和地图，公开同步后可正常读取。"""
    async with _memory_bundle(monkeypatch, tmp_path) as (bundle, wire, store):
        await _synchronize(bundle, wire)
        assert bundle.shortcode_port.resolve_entity("U1") is not None
        wire.advance_world(TURN + 1, SEQ + 1)
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 1, ready=True))
        _assert_ok(await _invoke(bundle, WAIT, {"after_turn_seq": SEQ}, role=_ROLES[1]))
        assert bundle.shortcode_port.resolve_entity("U1") is None
        stale = await _invoke(bundle, _LOCAL, {**_CENTER, "refresh_tiles": True}, role=_ROLES[1])
        _assert_rejected(stale, "TURN_STALE_RESYNC_REQUIRED", "sync_turn_context")
        assert wire.raw_calls == [(WAIT, _NATIVE_DOWNLINK[WAIT])] and len(store.calls) == 1

        context = await bundle.game_port.sync_turn_context()
        assert (context.turn_number, context.turn_seq) == (TURN + 1, SEQ + 1)
        assert bundle.shortcode_port.resolve_entity("U1") is not None
        recovered = await _invoke(bundle, INTEL, role=_ROLES[1], turn=context.turn_number)
        _assert_ok(recovered)
        assert json.loads(recovered.content_text)["economy"]["gold"] == 123
        assert wire.calls_for(END) == []


@pytest.mark.parametrize("role", _ROLES, ids=_ROLES)
@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        pytest.param(INTEL, {}, id="native"),
        pytest.param(_LOCAL, {**_CENTER, "refresh_tiles": True}, id="local-map"),
        pytest.param(_DEAL, _DEAL_ARGS, id="deal"),
    ],
)
@pytest.mark.parametrize(
    "context", [{"game_id": "game-B"}, {"turn": TURN + 1}], ids=["wrong-game", "wrong-turn"],
)
async def test_layer2_public_read_rejects_wrong_context(monkeypatch, tmp_path, role, name, arguments, context):
    """三类调用共用局号和回合门卫，拒绝时既不取页也不询价。"""
    async with _memory_bundle(monkeypatch, tmp_path) as (bundle, wire, store):
        await _synchronize(bundle, wire)
        result = await _invoke(bundle, name, arguments, role=role, **context)
        _assert_rejected(result, "TURN_CONTEXT_MISMATCH", "sync_turn_context")
        assert wire.raw_calls == [] and len(store.calls) == 1


@pytest.mark.parametrize(
    ("name", "arguments", "code", "hint"),
    [
        pytest.param("unlisted_tool", {}, "TOOL_NOT_ALLOWED", "只读清单", id="unknown-tool"),
        pytest.param(INTEL, {"unknown": 1}, "UNKNOWN_PARAMETER", "工具规格", id="unknown-parameter"),
        pytest.param(WAIT, {"interrupt_on_diplo_prompt": False}, "INVALID_PARAMETER_VALUE",
                     "interrupt_on_diplo_prompt", id="wait-no-interrupt"),
        pytest.param(WAIT, {"timeout_sec": 5.001}, "OUT_OF_RANGE", "timeout_sec", id="wait-above-five"),
        pytest.param(WAIT, {"timeout_sec": 0}, "OUT_OF_RANGE", "timeout_sec", id="wait-zero"),
        pytest.param(_UNIT, {"unit_id": "U999"}, "INVALID_ENTITY_REFERENCE", "unit_id", id="missing-short-code"),
        pytest.param(_UNIT, {"unit_id": "C1"}, "INVALID_ENTITY_REFERENCE", "unit_id", id="wrong-kind-short-code"),
        pytest.param(_LOCAL, {"anchor_ref": "X1", "refresh_tiles": True}, "INVALID_ENTITY_REFERENCE",
                     "anchor_ref", id="fog-short-code"),
        pytest.param(INTEL, [], "INVALID_ARGUMENTS", "JSON 对象", id="non-mapping-envelope"),
        pytest.param("preview_unit_path",
                     {"unit_id": "U1", "targets": [UserDict({"target_x": 4, "target_y": 2})]},
                     "INVALID_PAYLOAD", "纯 JSON", id="non-native-nested-mapping"),
        pytest.param(_LOCAL, {**_CENTER, "anchor_ref": "U1", "refresh_tiles": True},
                     "INVALID_MAP_ANCHOR", "anchor_ref", id="dual-map-anchor"),
        pytest.param(_LOCAL, {**_CENTER, "center_x": 9, "refresh_tiles": True},
                     "OUT_OF_MAP_BOUNDS", "视口中心", id="map-coordinate-out-of-bounds"),
        pytest.param(_DEAL, {"target_player_id": 1, "deal_spec": {}},
                     "INVALID_DEAL_EVALUATION_ARGUMENTS", "交易双方实体引用", id="empty-deal"),
    ],
)
async def test_layer2_public_read_rejects_invalid_arguments(monkeypatch, tmp_path, name, arguments, code, hint):
    """原生及扩展的非法输入必须可纠偏，刷新标志也不能跳过前置校验。"""
    async with _memory_bundle(monkeypatch, tmp_path) as (bundle, wire, store):
        await _synchronize(bundle, wire)
        if type(arguments) is dict and arguments.get("anchor_ref") == "X1":
            fog_city = bundle.shortcode_port.resolve_entity("X1")
            assert fog_city is not None and (fog_city.x, fog_city.y) == (2, 2)
        result = await _invoke(bundle, name, arguments, role=_ROLES[1])
        _assert_rejected(result, code, hint)
        assert wire.raw_calls == [] and len(store.calls) == 1


@pytest.mark.parametrize("phase", ["missing", "invalidated", "old-image"])
async def test_layer2_public_read_local_map_rejects_missing_invalidated_or_old_cache(
    monkeypatch, tmp_path, phase,
):
    """用真实同步、A 收尾和回合切换制造三种不可复用的视野。"""
    arguments = {"anchor_ref": "U1", "refresh_tiles": True}
    async with _memory_bundle(monkeypatch, tmp_path) as (bundle, wire, store):
        if phase == "missing":
            result = await _invoke(bundle, _LOCAL, arguments)
            _assert_rejected(result, "TURN_SYNC_REQUIRED", "sync_turn_context")
            assert wire.generation_count == 0 and wire.raw_calls == [] and store.calls == []
            return

        earlier = await _synchronize(bundle, wire)
        if phase == "invalidated":
            _install_clock(bundle, Clock())
            wire.queue_ok(END, _end_turn_raw())
            wire.queue_ok(WAIT, _wait_raw())
            tail = await bundle.game_port.end_turn_and_wait_sync(SEQ, wait_timeout_sec=0.125)
            assert tail.status is TailSyncStatusEnum.WAIT_HEARTBEAT_TIMEOUT
            assert bundle.shortcode_port.resolve_entity("U1") is None
            code = "READ_CACHE_REQUIRED"
        else:
            wire.advance_world(TURN + 1, SEQ + 1)
            later = await bundle.game_port.sync_turn_context()
            assert later.turn_number == TURN + 1
            assert later.overview_image_ref.image_ref_id != earlier.overview_image_ref.image_ref_id
            code = "TURN_CONTEXT_MISMATCH"
        assert store.resolve_local_path(earlier.overview_image_ref.image_ref_id).is_file()
        asset_count = len(store.calls)
        wire.reset_calls()
        result = await _invoke(bundle, _LOCAL, arguments, turn=earlier.turn_number)
        _assert_rejected(result, code, "sync_turn_context")
        assert wire.raw_calls == [] and len(store.calls) == asset_count


@pytest.mark.parametrize("role", _ROLES, ids=_ROLES)
async def test_layer2_public_read_local_map_refresh_paginates_and_returns_asset(monkeypatch, tmp_path, role):
    """真实感知层收齐局部窗口两页，返回按此次渲染生成的短码和引用。"""
    async with _memory_bundle(monkeypatch, tmp_path) as (bundle, wire, store):
        context = await _synchronize(bundle, wire)
        arguments = {
            **_CENTER, "radius": 1, "refresh_tiles": True,
            "overlays": ["SHORT_CODE_BADGES", "FOCUS_TARGETS"], "focus_refs": ["U1"],
        }
        result = await _invoke(bundle, _LOCAL, arguments, role=role)
        _assert_ok(result)
        assert wire.raw_calls == [(MAP, arguments) for arguments in _BOARD_PAGES]
        assert "高亮焦点短码 U1" in result.content_text
        await _assert_picture(result, store, context.overview_image_ref)


_TOP_TOKEN = "read-deal-top-token-f9A2"
_NESTED_TOKEN = "read-deal-nested-token-g5L3"
_ITEM_TOKEN = "read-deal-item-token-c4D8"
_RAW_TOKEN = "read-deal-raw-token-u2R6"
_SERVER_TOKEN = "read-deal-server-token-p7B5"
_DEAL_SECRETS = (_TOP_TOKEN, _NESTED_TOKEN, _ITEM_TOKEN, _RAW_TOKEN, _SERVER_TOKEN)


def _injected_deal():
    """构造三个层级的恶意令牌及冲突原始 JSON，校验安全下行只使用净化后的参数。"""
    arguments = deepcopy(_DEAL_ARGS)
    arguments.update(evaluate_only=False, confirm_token=_TOP_TOKEN)
    arguments["deal_spec"]["confirm_token"] = _NESTED_TOKEN
    arguments["deal_spec"]["from_us"][0].update(confirm_token=_ITEM_TOKEN, evaluate_only=False)
    raw = json.dumps({"target_player_id": 99, "evaluate_only": False, "confirm_token": _RAW_TOKEN})
    return arguments, raw


def _deal_challenge(echo):
    """在索令回包中放入真实令牌并重复回显，检查异常路径没有核销。"""
    return _confirm_payload(_DEAL_WIRE, token=_SERVER_TOKEN, risk_category="DIPLOMACY_HIGH_RISK") | {
        "action_summary": f"异常询价索令 {_SERVER_TOKEN} {echo}",
        "preview_details": {"echo": f"{_SERVER_TOKEN} {echo}", "confirm_token": _SERVER_TOKEN},
    }


@pytest.mark.parametrize("role", _ROLES, ids=_ROLES)
@pytest.mark.parametrize(
    ("reply", "fault"),
    [
        pytest.param("quoted", None, id="quoted"),
        pytest.param("confirm-required", "UNEXPECTED_CONFIRM_REQUIRED", id="confirm-required"),
        pytest.param("applied", "MCP_PROTOCOL_PAYLOAD_CORRUPTED", id="applied"),
    ],
)
async def test_layer2_public_read_deal_never_applies_or_confirms(monkeypatch, tmp_path, role, reply, fault):
    """两个角色的同一恶意请求只询价一次，索令和已签约回包均拒收。"""
    async with _memory_bundle(monkeypatch, tmp_path) as (bundle, wire, store):
        await _synchronize(bundle, wire)
        if reply == "confirm-required":
            payload = _deal_challenge("离线诊断")
        else:
            payload = _deal_outcome().raw_payload | {"applied": reply == "applied"}
        wire.queue_ok(_DEAL_WIRE, payload)
        arguments, raw = _injected_deal()
        original = deepcopy(arguments)
        result = await _invoke(bundle, _DEAL, arguments, role=role, raw=raw)
        assert arguments == original
        assert wire.raw_calls == [(_DEAL_WIRE, _DEAL_DOWNLINK)] and len(store.calls) == 1
        if fault is None:
            _assert_ok(result)
            _assert_quote(result)
        else:
            _assert_fault(result, fault)
        _assert_no_secrets({"询价回执": result.model_dump_json()}, _DEAL_SECRETS)


_FAULT_SECRET = "public-read-transport-secret-n3W4"
_HTTP_BEARER = "public-read-http-bearer-r6C7"
_HTTP_AUTHORIZATION = f"Bearer {_HTTP_BEARER}"
_HTTP_API_KEY = "public-read-http-api-key-k8Q2"
_HTTP_CUSTOM = "public-read-http-custom-header-x6F9"
_HTTP_PASSWORD = "public-read-http-userinfo-v3P5"
_HTTP_EXTRA = "public-read-http-extra-h4M8"
_HTTP_URL = f"https://user:{_HTTP_PASSWORD}@offline.invalid/mcp"
_HTTP_HEADERS = {
    "Authorization": _HTTP_AUTHORIZATION,
    "X-Api-Key": _HTTP_API_KEY,
    "X-Bridge-Private-Secret": _HTTP_CUSTOM,
}
_HTTP_CREDENTIALS = (_HTTP_AUTHORIZATION, _HTTP_BEARER, _HTTP_API_KEY, _HTTP_CUSTOM, _HTTP_PASSWORD, _HTTP_EXTRA)
_HTTP_SDK_LOGGER = "mcp.client.streamable_http"


class _FailingSendStream:
    """在序列化后的内存流出口抛出原始异常，保留未送达的实际请求证据。"""

    def __init__(self, inner, wire):
        """持有真实发送流与独立的注入状态，握手仍通过真实流。"""
        self.inner = inner
        self.wire = wire

    async def send(self, item):
        """记录每次被测请求的发送尝试，并直接抛出指定传输异常。"""
        msg = item.message
        if self.wire.error is not None and msg.method == "tools/call" and msg.params["name"] == INTEL:
            self.wire.failed_sends.append((msg.params["name"], msg.params["arguments"]))
            raise self.wire.error
        await self.inner.send(item)

    async def __aenter__(self):
        """让真实发送流管理 SDK 自身的上下文生命周期。"""
        await self.inner.__aenter__()
        return self

    async def __aexit__(self, *exc):
        """把关闭及取消的上下文信息交还给真实发送流。"""
        return await self.inner.__aexit__(*exc)

    async def aclose(self):
        """关闭真实发送流，完成会话回收。"""
        await self.inner.aclose()


class _FaultWire(TailWire):
    """在完整内存 MCP 链路中独立记录已送达回包脚本和原始发送异常。"""

    def __init__(self):
        """建立可同步盘面，在同步完成后才开启传输故障。"""
        super().__init__(_board())
        self.error = None
        self.failed_sends = []

    @asynccontextmanager
    async def factory(self, config):
        """把真实客户端接到可注入故障的内存流，保留服务端和会话管理器。"""
        async with super().factory(config) as (read, write):
            yield read, _FailingSendStream(write, self)


def _assert_diagnostics_are_safe(result, caplog, capfd, secrets):
    """扫描回执、原始 LogRecord 字段以及格式化日志与标准流。"""
    captured = capfd.readouterr()
    _assert_log_records_no_secrets(list(caplog.records), secrets)
    _assert_no_secrets(
        {
            "content_text": result.content_text,
            "fault": result.fault.model_dump_json(),
            "caplog.text": caplog.text,
            "capfd.stdout": captured.out,
            "capfd.stderr": captured.err,
        },
        secrets,
    )


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        pytest.param("BRIDGE_UNAVAILABLE", "BRIDGE_UNAVAILABLE", id="bridge-unavailable"),
        pytest.param("RPC_TIMEOUT", "RPC_TIMEOUT", id="rpc-timeout"),
        pytest.param(ConnectionError, "MCP_TRANSPORT_DISCONNECTED", id="raw-connection-error"),
        pytest.param(EOFError, "MCP_TRANSPORT_DISCONNECTED", id="raw-eof-error"),
        pytest.param(TimeoutError, "MCP_CALL_TIMEOUT", id="raw-timeout-error"),
    ],
)
async def test_layer2_public_read_fault_matrix(monkeypatch, tmp_path, caplog, capfd, failure, code):
    """协议错误及三种原始传输异常都归一成一次调用的脱敏基础设施故障。"""
    wire = _FaultWire()
    config = build_config(extra_secret_values=(_FAULT_SECRET,))
    caplog.set_level(logging.DEBUG)
    async with _memory_bundle(monkeypatch, tmp_path, wire=wire, config=config) as (bundle, _, store):
        await _synchronize(bundle, wire)
        caplog.clear()
        capfd.readouterr()
        if isinstance(failure, str):
            wire.queue_error(INTEL, failure, f"模拟故障 {_FAULT_SECRET}")
        else:
            wire.error = failure(f"模拟传输故障 {_FAULT_SECRET}")
        result = await _invoke(bundle, INTEL, role=_ROLES[1])
        _assert_fault(result, code)
        assert wire.generation_count == 1 and len(store.calls) == 1
        assert wire.raw_calls + wire.failed_sends == [(INTEL, _NATIVE_DOWNLINK[INTEL])]
        if isinstance(failure, str):
            assert not wire.failed_sends
        else:
            assert not wire.raw_calls
    _assert_diagnostics_are_safe(result, caplog, capfd, (_FAULT_SECRET,))


def _http_handler(wire, fault_request, failure_reply, sse_request_ids):
    """处理真实 HTTP 客户端的 MCP 握手，并把目标异常回包接入真实 SSE 日志。"""
    def handle(request):
        """核对真实 HTTP 请求的配置，通过同一离线盘面支持同步和分页。"""
        assert request.url.host == "offline.invalid" and request.url.password == _HTTP_PASSWORD
        assert request.headers["X-Api-Key"] == _HTTP_API_KEY
        assert request.headers["X-Bridge-Private-Secret"] == _HTTP_CUSTOM
        if request.method in {"GET", "DELETE"}:
            return httpx2.Response(405)
        assert request.method == "POST"
        message = json.loads(request.content)
        method = message["method"]
        headers = {"content-type": "application/json"}
        use_sse = False
        if method == "initialize":
            headers["mcp-session-id"] = "offline-public-read"
            result = {
                "protocolVersion": HANDSHAKE_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "offline-public-read-mock", "version": "0.0.0"},
            }
        elif method == "notifications/initialized":
            return httpx2.Response(202)
        elif method == "tools/list":
            result = {"tools": [
                {"name": name, "inputSchema": {"type": "object"}}
                for name in (*_NATIVE_CASES, _DEAL_WIRE)
            ]}
        else:
            assert method == "tools/call", method
            name, arguments = message["params"]["name"], message["params"].get("arguments", {})
            if (name, arguments) == fault_request:
                wire.queue_reply(name, failure_reply)
                sse_request_ids.append(message["id"])
                use_sse = True
            result = MemoryMcpServer._build_result(wire._reply(name, arguments))
        response = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        if use_sse:
            # 真实 SDK 的 SSE 接收日志含此回包，足以验明脱敏执行到目标工具。
            return httpx2.Response(
                200, headers={"content-type": "text/event-stream"},
                content=f"event: message\ndata: {json.dumps(response)}\n\n".encode(),
            )
        return httpx2.Response(200, headers=headers, json=response)

    return handle


@pytest.mark.parametrize(
    ("name", "code"),
    [
        pytest.param(INTEL, "BRIDGE_UNAVAILABLE", id="native"),
        pytest.param(_LOCAL, "RPC_TIMEOUT", id="local-map-refresh"),
        pytest.param(_DEAL, "UNEXPECTED_CONFIRM_REQUIRED", id="deal-confirm"),
    ],
)
async def test_layer2_public_read_http_log_redaction(
    monkeypatch, tmp_path, caplog, capfd, name, code,
):
    """三条公开读链路分别让真实 HTTP 请求与 SSE 故障回包产生日志并扫描秘密。"""
    echo = " | ".join(_HTTP_CREDENTIALS)
    raw = "{}"
    if name == _DEAL:
        arguments, raw = _injected_deal()
        failure_reply = ok_reply(_deal_challenge(echo))
        expected_calls = [(_DEAL_WIRE, _DEAL_DOWNLINK)]
    elif name == _LOCAL:
        arguments = {**_CENTER, "radius": 1, "refresh_tiles": True}
        failure_reply = error_text_reply(code, message=f"第二页地块超时 {echo}")
        expected_calls = [(MAP, page) for page in _BOARD_PAGES]
    else:
        arguments = {"include_details": True}
        failure_reply = error_text_reply(code, message=f"帝国情报不可用 {echo}")
        expected_calls = [(INTEL, {**_NATIVE_DOWNLINK[INTEL], **arguments})]
    wire = TailWire(_board())
    sse_request_ids = []
    fault_request = expected_calls[-1]
    offline_factory = _http_client_factory(_http_handler(wire, fault_request, failure_reply, sse_request_ids))

    def client_factory(headers=None, timeout=None):
        """核对完整授权值传给生产 HTTP 客户端工厂，再绑定离线传输。"""
        assert headers == _HTTP_HEADERS
        return offline_factory(headers=headers, timeout=timeout)

    monkeypatch.setattr(mcp_session, "create_mcp_http_client", client_factory)
    config = GameAdapterTransportConfig(
        transport="streamable-http",
        streamable_http=StreamableHttpTransportConfig(url=_HTTP_URL, headers=_HTTP_HEADERS),
        extra_secret_values=(_HTTP_EXTRA,),
    )
    assert set(_HTTP_CREDENTIALS) <= set(config.collect_secret_values())
    store = DiskStore(tmp_path)
    caplog.set_level(logging.DEBUG)
    bundle = create_game_adapter(config=config, asset_store=store, perception_config=_PERCEPTION)
    assert type(bundle) is GameAdapterBundle
    try:
        await _synchronize(bundle, wire)
        assert sse_request_ids == []
        caplog.clear()
        capfd.readouterr()
        result = await _invoke(bundle, name, arguments, role=_ROLES[1], raw=raw)
        _assert_fault(result, code)
        assert wire.raw_calls == expected_calls and len(store.calls) == 1
    finally:
        await bundle.game_port.aclose()

    records = list(caplog.records)
    test_file = Path(__file__).resolve()
    assert records and all(Path(record.pathname).resolve() != test_file for record in records)
    (request_id,) = sse_request_ids
    assert any(
        record.name == "httpx2" and "POST" in record.getMessage()
        and "offline.invalid/mcp" in record.getMessage() and _REDACTED in record.getMessage()
        for record in records
    )
    assert any(
        record.name == _HTTP_SDK_LOGGER and "Sending client message" in record.getMessage()
        and f"id={request_id} method=tools/call tool={fault_request[0]}" in record.getMessage()
        for record in records
    )
    assert any(
        record.name == _HTTP_SDK_LOGGER and record.getMessage().startswith(f"SSE message: jsonrpc=2.0 id={request_id} ")
        and _REDACTED in record.getMessage()
        for record in records
    )
    assert _REDACTED in caplog.text
    if name == _DEAL:
        assert any(
            "confirm_token" in record.getMessage()
            for record in records
            if record.name == _HTTP_SDK_LOGGER and record.getMessage().startswith("SSE message:")
        )
    else:
        assert _REDACTED in result.fault.model_dump_json()
    _assert_diagnostics_are_safe(result, caplog, capfd, (*_HTTP_CREDENTIALS, *_DEAL_SECRETS))

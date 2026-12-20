"""使用真实状态锁和离线传输验证双角色只读调用及 E7 扩展边界。"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass
import json
from unittest.mock import AsyncMock, Mock

import pytest

from civ5_agent_console.orchestrator.game_adapter.layer2_read_catalog import get_native_definition
from civ5_agent_console.orchestrator.game_adapter.layer2_read_results import ReadToolOutput
from civ5_agent_console.orchestrator.game_adapter.layer2_read_tools import ReadOnlyToolOperations
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionStateEnum
from civ5_agent_console.orchestrator.game_adapter.protocol import (
    McpOutcomeKind,
    McpToolCallOutcome,
    build_adapter_fault_error,
)
from civ5_agent_console.schemas.common import ConfirmRequiredDTO, ReadOnlyBlockedDTO, ToolErrorDTO
from civ5_agent_console.schemas.llm import ToolCallDTO, ToolSpecDTO
from civ5_agent_console.schemas.orchestrator import (
    ImageRefDTO,
    MapViewportSpecDTO,
    ShortCodeEntryDTO,
    TailSyncStatusEnum,
)
from civ5_agent_console.schemas.world_map import ExploredTileCityDTO

from .test_layer0_session_unit import build_config
from .test_layer1_perception_unit import DiskStore, _tile
from .test_layer2_tail_sync import (
    BRIDGE,
    END,
    OVERVIEW,
    SEQ,
    TURN,
    WAIT,
    _advance_overview,
    _wait,
    rig,
)

_ROLES = ("TIER1_ADVISOR", "TIER2_CHIEF")
_EXTENSIONS = ("evaluate_diplomatic_deal", "inspect_local_map")
_GAME = "game-A"
_CALL_ID = "read-call-1"
_PRIVATE = "opaque-private-fixture-value"
_TARGET = {"target_x": 4, "target_y": 2, "label": "过河"}
_OVERVIEW = {"turn_number": TURN, "player_civ": "罗马", "active_player_id": 1}


def _tool_call(name=OVERVIEW, arguments=None, **kwargs):
    """给不同入口使用同一可核对的回执标识。"""
    return ToolCallDTO(call_id=_CALL_ID, tool_name=name, arguments=arguments or {}, **kwargs)


async def _invoke(ops, name=OVERVIEW, arguments=None, *, role=_ROLES[0], game_id=_GAME, turn_number=TURN):
    """只经公开只读入口发起测试请求。"""
    return await ops.invoke_tool(role, _tool_call(name, arguments), game_id=game_id, turn_number=turn_number)


def _reply(name, raw):
    """用真实响应 DTO 解析原文，保留原始证据供调用层验回包。"""
    model = get_native_definition(name).expected_model.model_validate(raw)
    return McpToolCallOutcome(McpOutcomeKind.OK, name, raw, model=model)


def _rejected(result, code, name=OVERVIEW):
    """确认业务拒绝可由请求方纠偏，并核对原调用的标识。"""
    assert not result.ok and not result.is_infra_fault and result.fault is None
    assert (result.call_id, result.tool_name) == (_CALL_ID, name)
    assert f"[{code}]" in result.content_text and "纠偏建议" in result.content_text


def _fault(result, code, name=OVERVIEW):
    """确认基础设施故障归一后仍无已发送确认标志。"""
    assert not result.ok and result.is_infra_fault and result.fault is not None
    assert (result.call_id, result.tool_name) == (_CALL_ID, name)
    assert result.fault.code == code and result.fault.confirmation_sent is False
    assert _PRIVATE not in result.model_dump_json()


@dataclass
class FakeExtension:
    """保留可变的声明，便于检查注册后的规格快照独立性。"""

    name: str
    spec: ToolSpecDTO
    invoke_in_operation: AsyncMock

    def build_spec(self) -> ToolSpecDTO:
        """返回扩展自持的规格，验证调用内核会复制其内容。"""
        return self.spec


def _extension(name):
    """构造具备真实规格与异步调用入口的扩展替身。"""
    schema = {"type": "object", "properties": {"query": {"type": "object"}}}
    spec = ToolSpecDTO(name=name, parameters_json_schema=schema)
    return FakeExtension(name, spec, AsyncMock(return_value=ReadToolOutput(payload={"game": True})))


@pytest.fixture
def cold_state(tmp_path, monkeypatch):
    """用真实惰性会话核实目录列举、前置拒绝均无启动或下行。"""
    state = AdapterState(config=build_config(), asset_store=DiskStore(tmp_path))
    send = AsyncMock(side_effect=AssertionError("预期没有下行"))
    monkeypatch.setattr(state._session, "call_tool", send)
    yield state
    send.assert_not_called()
    assert state._session.state is McpSessionStateEnum.IDLE


@pytest.mark.parametrize("with_extensions", [False, True])
def test_list_specs_is_lock_free_and_deeply_independent(cold_state, monkeypatch, with_extensions):
    """两个角色得到相同目录，嵌套修改与扩展声明修改均不污染目录。"""
    operation = Mock(side_effect=AssertionError("列举不应获取操作锁"))
    monkeypatch.setattr(cold_state, "operation", operation)
    extensions = [_extension(name) for name in reversed(_EXTENSIONS)] if with_extensions else []
    ops = ReadOnlyToolOperations(cold_state, extensions=extensions)
    first, second = [ops.list_tool_specs(role) for role in _ROLES]
    assert first == second and len(first) == (27 if with_extensions else 25)
    assert len({spec.name for spec in first}) == len(first)
    first[1].parameters_json_schema["properties"]["radius"]["default"] = 999
    assert second[1].parameters_json_schema["properties"]["radius"]["default"] == 3
    if with_extensions:
        assert tuple(spec.name for spec in first[-2:]) == _EXTENSIONS
        first[-1].parameters_json_schema["properties"]["query"]["type"] = "boolean"
        extensions[0].spec.parameters_json_schema["properties"]["query"]["type"] = "integer"
        extensions.clear()
        assert second[-1].parameters_json_schema["properties"]["query"]["type"] == "object"
    assert ops.list_tool_specs(_ROLES[0]) == second
    with pytest.raises(ValueError):
        ops.list_tool_specs("REFEREE")
    operation.assert_not_called()


# 最小合法回执按公开工具确定，保证新增目录项必须补上真实响应样例。
_NATIVE_CASES = {
    OVERVIEW: ({}, _OVERVIEW),
    "get_unit_context_and_candidates": ({"unit_id": "U1"}, {
        "unit": {"unit_id": 7, "name": "先锋", "unit_type": "UNIT_WARRIOR", "x": 3, "y": 2,
                 "hp": 73, "moves_left": 1, "max_moves": 2},
    }),
    BRIDGE: ({"include_end_turn_status": False}, {
        "runtime_mode": "MOCK", "turn_overview_auto_seq": SEQ, "active_session_id": _PRIVATE,
    }),
    WAIT: ({"after_turn_seq": SEQ, "timeout_sec": 5}, {
        **_wait(), "waited_ms": 5, "overview": _OVERVIEW,
    }),
    "get_empire_intel": ({}, {"economy": {"gold": 123}}),
    "get_city_detail": ({"city_id": "C1"}, {
        "city": {"city_id": 10, "name": "主城", "x": 2, "y": 2, "pop": 4, "hp": 180},
        "yields": {}, "production_state": {},
    }),
    "get_progression_options": ({"scope": "UNIT_PROMOTIONS", "unit_id": "U1"}, {}),
    "get_city_production_options": ({"city_id": "C1"}, {"city_id": 10}),
    "get_city_citizens": ({"city_id": "C1"}, {"city_id": 10}),
    "get_pending_city_capture": ({}, {"has_pending_capture": False}),
    "get_diplomacy_overview": ({}, {"turn": TURN}),
    "get_pending_diplo_prompt": ({}, {"turn": TURN}),
    "get_city_states_overview": ({}, {"turn": TURN}),
    "get_religion_overview": ({}, {}),
    "get_ideology_and_special_choices": ({}, {}),
    "get_trade_routes_overview": ({"unit_id": "U1"}, {"queried_unit_id": 7}),
    "get_espionage_overview": ({}, {}),
    "get_world_congress_overview": ({}, {}),
    "get_culture_and_tourism_overview": ({}, {}),
    "get_victory_and_demographics": ({}, {"current_turn": TURN}),
    "get_game_metadata": ({}, {
        "game_speed": "STANDARD", "handicap": "PRINCE", "current_era": "ANCIENT", "current_turn": TURN,
    }),
    "get_explored_map": ({"page": 2}, {"page": 2}),
    "get_notifications": ({}, {"turn_number": TURN}),
    "get_tech_tree": ({}, {}),
    "preview_unit_path": ({"unit_id": "U1", "targets": [_TARGET]}, {
        "unit_id": 7, "origin_x": 3, "origin_y": 2, "moves_left": 1, "max_moves": 2,
        "ignore_friendly_blocking": True,
        "results": [{**_TARGET, "reachability": "UNKNOWN", "destination_visibility": "UNEXPLORED"}],
    }),
}


@pytest.mark.parametrize("role", _ROLES)
async def test_every_native_tool_uses_one_read_and_projects_its_response(rig, role):
    """双角色逐项走真实操作与投影，校验短码、超时余量和脱敏下行。"""
    city = ExploredTileCityDTO(city_id=10, owner_id=1, name="主城", pop=4, hp=180)
    rig.script.tiles.append(_tile(2, 2, city=city))
    await rig.state.synchronize()
    rig.script.calls.clear()
    ops = ReadOnlyToolOperations(rig.state)
    assert {spec.name for spec in ops.list_tool_specs(role)} == set(_NATIVE_CASES)
    for index, (name, (args, raw)) in enumerate(_NATIVE_CASES.items(), start=1):
        response = _reply(name, raw)
        rig.script.queue_response(name, response)
        result = await _invoke(ops, name, args, role=role)
        assert result.ok and not result.is_infra_fault and result.fault is None, result
        assert (result.call_id, result.tool_name) == (_CALL_ID, name)
        assert len(rig.script.tail_calls) == index and not rig.script.steps
        sent_name, sent_args, options = rig.script.tail_calls[-1]
        assert sent_name == name and options["expected_model"] is type(response.model)
        assert options["confirmation_sent"] is False and "confirm_token" not in sent_args
        if "unit_id" in args:
            assert sent_args["unit_id"] == 7
        if "city_id" in args:
            assert sent_args["city_id"] == 10
        payload = json.loads(result.content_text)
        if name == BRIDGE:
            assert payload == {"turn_overview_auto_seq": SEQ}
        elif name == WAIT:
            assert options["timeout_sec"] > sent_args["timeout_sec"] == 5
            assert sent_args["interrupt_on_diplo_prompt"] is True and sent_args["after_turn_seq"] == SEQ
            assert payload["overview"]["turn_number"] == TURN and "runtime_mode" not in payload
        else:
            assert payload == response.model.model_dump(mode="json")
        assert _PRIVATE not in result.model_dump_json()
    assert not rig.script.calls and rig.state.resolve_entity("U1") is not None


@pytest.mark.parametrize("name", [
    "move_unit", "set_research_tech", END, "save_turn_snapshot", "load_turn_snapshot",
    "switch_to_live", "submit_command", "submit_plan", "request_handoff", "request_review",
    "read_handoff_history", *_EXTENSIONS,
])
async def test_unregistered_names_are_rejected_before_lock(cold_state, monkeypatch, name):
    """所有非白名单名称均在会话启动和获取操作锁之前被拒绝。"""
    operation = Mock(side_effect=AssertionError("越权请求不应获取操作锁"))
    monkeypatch.setattr(cold_state, "operation", operation)
    result = await _invoke(ReadOnlyToolOperations(cold_state), name)
    _rejected(result, "TOOL_NOT_ALLOWED", name)
    operation.assert_not_called()


@pytest.mark.parametrize(("role", "game_id", "turn_number", "arguments", "code"), [
    ("REFEREE", _GAME, TURN, {}, "INVALID_ROLE"),
    (_ROLES[0], 1, TURN, {}, "INVALID_CONTEXT"),
    (_ROLES[0], "", TURN, {}, "INVALID_CONTEXT"),
    (_ROLES[0], "  ", TURN, {}, "INVALID_CONTEXT"),
    (_ROLES[0], _GAME, True, {}, "INVALID_CONTEXT"),
    (_ROLES[0], _GAME, -1, {}, "INVALID_CONTEXT"),
    (_ROLES[0], _GAME, float(TURN), {}, "INVALID_CONTEXT"),
    (_ROLES[0], _GAME, TURN, [], "INVALID_ARGUMENTS"),
])
async def test_bad_envelope_rejected_before_lock(cold_state, monkeypatch, role, game_id, turn_number, arguments, code):
    """逐项覆盖锁前角色、局号、回合号和参数容器约束。"""
    operation = Mock(side_effect=AssertionError("无效请求不应获取操作锁"))
    monkeypatch.setattr(cold_state, "operation", operation)
    call = _tool_call().model_copy(update={"arguments": arguments})
    result = await ReadOnlyToolOperations(cold_state).invoke_tool(role, call, game_id=game_id, turn_number=turn_number)
    _rejected(result, code)
    operation.assert_not_called()


async def test_unsynchronized_state_requests_sync(cold_state):
    """未同步时给出可执行的纠偏提示，惰性会话保持空闲。"""
    result = await _invoke(ReadOnlyToolOperations(cold_state))
    _rejected(result, "TURN_SYNC_REQUIRED")
    assert "sync_turn_context" in result.content_text


@pytest.mark.parametrize(("field", "value"), [
    ("call_id", "call id"), ("call_id", "a\tb"), ("tool_name", "get turn"), ("tool_name", "get\u3000turn"),
])
async def test_invalid_call_ids_raise_before_receipt(cold_state, field, value):
    """含内部空白的原始标识无法通过回执契约，直接拒绝畸形信封。"""
    ops = ReadOnlyToolOperations(cold_state)
    call = _tool_call().model_copy(update={field: value})
    with pytest.raises(ValueError):
        await ops.invoke_tool(_ROLES[0], call, game_id=_GAME, turn_number=TURN)


async def test_non_dto_raises_before_receipt(cold_state):
    """拒绝模仿工具信封的普通映射。"""
    with pytest.raises(ValueError):
        await ReadOnlyToolOperations(cold_state).invoke_tool(
            _ROLES[0], {"call_id": _CALL_ID, "tool_name": OVERVIEW}, game_id=_GAME, turn_number=TURN,
        )


async def test_only_parsed_arguments_are_used(rig):
    """原始 JSON 即使混入控制令牌或无效内容，也不参与校验或下行。"""
    rig.script.queue_response(BRIDGE, _reply(BRIDGE, _NATIVE_CASES[BRIDGE][1]))
    call = _tool_call(BRIDGE, {"include_end_turn_status": False}, raw_arguments_json='{"confirm_token": broken')
    result = await ReadOnlyToolOperations(rig.state).invoke_tool(_ROLES[0], call, game_id=_GAME, turn_number=TURN)
    assert result.ok and json.loads(result.content_text) == {"turn_overview_auto_seq": SEQ}
    rig.script.assert_trace((BRIDGE, False))
    assert rig.script.tail_calls[0][1] == {"include_end_turn_status": False}


async def test_context_and_native_validation_do_not_dispatch(rig):
    """错局、错回合、未知参数、无效短码和已失效缓存均为可纠偏失败。"""
    ops = ReadOnlyToolOperations(rig.state)
    _rejected(await _invoke(ops, game_id="other-game"), "TURN_CONTEXT_MISMATCH")
    _rejected(await _invoke(ops, turn_number=TURN + 1), "TURN_CONTEXT_MISMATCH")
    name = "get_unit_context_and_candidates"
    _rejected(await _invoke(ops, name, {"unit_id": "U999"}), "INVALID_ENTITY_REFERENCE", name)
    invalid = await _invoke(ops, name, {"unit_id": True})
    assert not invalid.ok and not invalid.is_infra_fault and "unit_id" in invalid.content_text
    rig.state.invalidate()
    _rejected(await _invoke(ops, name, {"unit_id": "U1"}), "READ_CACHE_REQUIRED", name)
    assert not rig.script.calls and not rig.script.tail_calls


async def test_controlled_mcp_outcomes_never_confirm(rig):
    """四态响应各消耗一次下行，确认挑战只产生脱敏基础设施故障。"""
    ops = ReadOnlyToolOperations(rig.state)
    confirmation = ConfirmRequiredDTO.model_construct(confirm_token=_PRIVATE)
    responses = (
        _reply(OVERVIEW, _OVERVIEW),
        McpToolCallOutcome(
            McpOutcomeKind.BUSINESS_REJECTED, OVERVIEW, {},
            tool_error=ToolErrorDTO(code="INVALID_PARAMS", message="业务拒绝"),
        ),
        McpToolCallOutcome(
            McpOutcomeKind.READ_ONLY_BLOCKED, OVERVIEW, {},
            read_only_blocked=ReadOnlyBlockedDTO(tool_name=OVERVIEW, error_reason="只读拦截"),
        ),
        McpToolCallOutcome(
            McpOutcomeKind.CONFIRM_REQUIRED, OVERVIEW, {"confirm_token": _PRIVATE},
            confirm_required=confirmation, remediation_hint=f"诊断 {_PRIVATE}",
        ),
    )
    for response in responses:
        rig.script.queue_response(OVERVIEW, response)
    assert (await _invoke(ops)).ok
    _rejected(await _invoke(ops), "INVALID_PARAMS")
    _rejected(await _invoke(ops), "READ_ONLY_MODE")
    _fault(await _invoke(ops), "UNEXPECTED_CONFIRM_REQUIRED")
    rig.script.assert_trace(*([(OVERVIEW, False)] * 4))


@pytest.mark.parametrize("close", [False, True])
async def test_unavailable_state_returns_fault_without_dispatch(rig, close):
    """关闭或故障锁定的会话由状态门卫拒绝。"""
    if close:
        await rig.state.aclose()
    else:
        rig.script.state = McpSessionStateEnum.FAULTED
    _fault(await _invoke(ReadOnlyToolOperations(rig.state)), "ADAPTER_UNAVAILABLE")
    assert not rig.script.calls and not rig.script.tail_calls


@pytest.mark.parametrize(("error", "code"), [
    (TimeoutError(_PRIVATE), "MCP_CALL_TIMEOUT"),
    (RuntimeError(_PRIVATE), "READ_TOOL_FAILED"),
    (build_adapter_fault_error(code="MCP_PEER_CLOSED", message="传输 EOF", confirmation_sent=True), "MCP_PEER_CLOSED"),
    (_reply(BRIDGE, _NATIVE_CASES[BRIDGE][1]), "MCP_PROTOCOL_PAYLOAD_CORRUPTED"),
])
async def test_transport_and_protocol_faults_do_not_retry(rig, error, code):
    """超时、意外异常、断连和矛盾回包各归一为单次基础设施故障。"""
    rig.script.queue_response(OVERVIEW, error)
    _fault(await _invoke(ReadOnlyToolOperations(rig.state)), code)
    rig.script.assert_trace((OVERVIEW, False))


async def test_cancellation_propagates_same_exception(rig):
    """保留取消对象并释放共享锁，使后续请求可以继续。"""
    ops = ReadOnlyToolOperations(rig.state)
    cancellation = asyncio.CancelledError("取消")
    rig.script.queue_response(OVERVIEW, cancellation)
    with pytest.raises(asyncio.CancelledError) as caught:
        await _invoke(ops)
    assert caught.value is cancellation
    rig.script.queue_response(OVERVIEW, _reply(OVERVIEW, _OVERVIEW))
    assert (await _invoke(ops)).ok
    rig.script.assert_trace((OVERVIEW, False), (OVERVIEW, False))


async def test_queued_read_rejects_stale_branch(rig):
    """真实操作锁阻塞期间切换分支，排队请求返回同步提示且没有下行。"""
    ops = ReadOnlyToolOperations(rig.state)
    started = asyncio.Event()

    async def queued_read():
        """通知测试方后进入操作锁队列。"""
        started.set()
        return await _invoke(ops)

    async with rig.state.operation():
        task = asyncio.create_task(queued_read())
        await asyncio.wait_for(started.wait(), timeout=2)
        rig.state.invalidate(new_branch=True)
    result = await asyncio.wait_for(task, timeout=2)
    _rejected(result, "STALE_BRANCH")
    assert "sync_turn_context" in result.content_text
    assert not rig.script.calls and not rig.script.tail_calls


async def test_turn_advance_blocks_all_read_instances_until_new_turn_sync(rig):
    """同一状态的两个只读实例共享过期回合标记，发布新身份后均恢复下行。"""
    state = rig.state
    first = ReadOnlyToolOperations(state)
    second = ReadOnlyToolOperations(state)
    identity = state.require_turn()
    assert state.perception.cache is not None and state.resolve_entity("U1") is not None
    advanced = {**_OVERVIEW, "turn_number": TURN + 1}
    rig.script.queue_response(OVERVIEW, _reply(OVERVIEW, advanced))
    observed = await _invoke(first)
    assert observed.ok and json.loads(observed.content_text)["turn_number"] == TURN + 1
    rig.script.assert_trace((OVERVIEW, False))
    assert state.require_turn() == identity
    assert state.perception.cache is None and state.resolve_entity("U1") is None
    assert state.format_index_markdown() == ""
    for ops, role in zip((first, second), _ROLES):
        rejected = await _invoke(ops, role=role)
        _rejected(rejected, "TURN_STALE_RESYNC_REQUIRED")
        assert "sync_turn_context" in rejected.content_text
        rig.script.assert_trace((OVERVIEW, False))
    _advance_overview(rig.script)
    context = await state.synchronize()
    assert context.turn_number == TURN + 1 and state.resolve_entity("U1") is not None
    for ops, role in zip((first, second), _ROLES):
        rig.script.queue_response(OVERVIEW, _reply(OVERVIEW, advanced))
        assert (await _invoke(ops, role=role, turn_number=TURN + 1)).ok
    rig.script.assert_trace((OVERVIEW, False), (OVERVIEW, False), (OVERVIEW, False))


async def test_b_observation_preserves_a_waiting_baseline(rig):
    """B 的过期拦截跨实例共享，A 超时后仍沿原基线续等且仅结束一次。"""
    ops = ReadOnlyToolOperations(rig.state)
    other_ops = ReadOnlyToolOperations(rig.state)
    identity = rig.state.require_turn()
    rig.script.queue_end()
    rig.script.queue(WAIT, _wait())
    expired = await rig.sync.end_turn_and_wait_sync(SEQ, wait_timeout_sec=0.125)
    assert expired.status is TailSyncStatusEnum.WAIT_HEARTBEAT_TIMEOUT
    ready = _wait(seq=SEQ + 1, ready=True)
    rig.script.queue(WAIT, {**ready, "waited_ms": 10})
    observed = await _invoke(ops, WAIT, {"after_turn_seq": SEQ})
    assert observed.ok and json.loads(observed.content_text)["overview"]["turn_number"] == TURN + 1
    assert rig.state.require_turn() == identity and rig.state.perception.cache is None
    assert rig.state.resolve_entity("U1") is None
    _rejected(await _invoke(ops), "TURN_STALE_RESYNC_REQUIRED")
    _rejected(await _invoke(other_ops), "TURN_STALE_RESYNC_REQUIRED")
    rig.script.queue(WAIT, ready)
    resumed = await rig.sync.end_turn_and_wait_sync(None, wait_timeout_sec=2)
    assert resumed.status is TailSyncStatusEnum.NEXT_TURN_READY
    assert (resumed.new_turn_number, resumed.new_turn_seq) == (TURN + 1, SEQ + 1)
    rig.script.assert_trace((BRIDGE, False), (END, False), (WAIT, False), (WAIT, False), (WAIT, False))
    assert [args["after_turn_seq"] for name, args, _ in rig.script.tail_calls if name == WAIT] == [SEQ] * 3


@pytest.mark.parametrize("names", [
    (_EXTENSIONS[0],),
    (*_EXTENSIONS, "another_extension"),
    (_EXTENSIONS[0], _EXTENSIONS[0]),
    (OVERVIEW, _EXTENSIONS[1]),
])
def test_extension_registration_requires_exact_pair(cold_state, names):
    """拒绝单项、额外项、重名和企图覆盖原生目录的扩展。"""
    with pytest.raises(ValueError):
        ReadOnlyToolOperations(cold_state, extensions=[_extension(name) for name in names])


@pytest.mark.parametrize("invalid", ["name", "dto", "schema", "handler"])
def test_invalid_extension_spec_or_handler_is_rejected(cold_state, invalid):
    """有效名单仍须提交同名的合法规格和异步处理器。"""
    first, second = [_extension(name) for name in _EXTENSIONS]
    if invalid == "name":
        first.spec = ToolSpecDTO(name=second.name)
    elif invalid == "dto":
        first.spec = {"name": first.name}
    elif invalid == "schema":
        first.spec.parameters_json_schema["properties"]["query"]["type"] = "unknown"
    else:
        first.invoke_in_operation = Mock()
    with pytest.raises(ValueError):
        ReadOnlyToolOperations(cold_state, extensions=(first, second))


def test_constructor_rejects_non_adapter_state():
    """共享状态必须具备实际操作锁和回合失效语义。"""
    with pytest.raises(ValueError):
        ReadOnlyToolOperations(object())


async def test_extensions_receive_isolated_original_arguments_and_can_observe_advance(rig):
    """扩展持锁拿到未裁剪的副本，并由调用内核投影图片、短码和回合推进。"""
    evaluate, inspect_map = [_extension(name) for name in _EXTENSIONS]
    state = rig.state
    identity = state.require_turn()
    arguments = {"query": {"confirm_token": _PRIVATE, "nested": [{"dry_run": False}]}}
    original = deepcopy(arguments)
    image = ImageRefDTO(image_ref_id="local-map", game_id=_GAME, turn_number=TURN, viewport=MapViewportSpecDTO())
    code = state.resolve_entity("U1")
    assert isinstance(code, ShortCodeEntryDTO)

    async def evaluate_locked(bound_state, turn, args):
        """先验证伪造控制值完整传入，再模拟扩展在验参前整理副本。"""
        bound_state.require_operation(evaluate.name)
        assert bound_state is state and turn == identity and args == original
        args["query"].pop("confirm_token")
        args["query"]["nested"][0]["dry_run"] = True
        return ReadToolOutput(payload={"echo": _PRIVATE, "accepted": True})

    evaluate.invoke_in_operation.side_effect = evaluate_locked
    inspect_map.invoke_in_operation.return_value = ReadToolOutput(
        content_text="局部地图", new_image_ref=image, local_short_codes=(code,), turn_advanced_observed=True,
    )
    ops = ReadOnlyToolOperations(state, extensions=(inspect_map, evaluate))
    result = await _invoke(ops, evaluate.name, arguments)
    assert result.ok and _PRIVATE not in result.content_text
    assert json.loads(result.content_text)["accepted"] is True
    assert arguments == original
    result = await _invoke(ops, inspect_map.name, role=_ROLES[1])
    assert result.ok and result.new_image_ref == image and result.local_short_codes == [code]
    evaluate.invoke_in_operation.assert_awaited_once()
    inspect_map.invoke_in_operation.assert_awaited_once_with(state, identity, {})
    assert state.perception.cache is None and not state.resolve_entity("U1")
    _rejected(await _invoke(ops), "TURN_STALE_RESYNC_REQUIRED")
    assert not rig.script.calls and not rig.script.tail_calls


async def _assert_invalid_read_payload(state, monkeypatch, arguments, name=OVERVIEW):
    """绕过 DTO 的输入转换，确认原生和扩展在入锁及下行之前统一拒绝。"""
    operation = Mock(side_effect=AssertionError("非法载荷不应入锁"))
    monkeypatch.setattr(state, "operation", operation)
    extensions = [_extension(tool) for tool in _EXTENSIONS]
    ops = ReadOnlyToolOperations(state, extensions=extensions)
    call = _tool_call(name).model_copy(update={"arguments": arguments})
    result = await ops.invoke_tool(_ROLES[0], call, game_id=_GAME, turn_number=TURN)
    _rejected(result, "INVALID_PAYLOAD", name)
    assert result.is_infra_fault is False
    assert _PRIVATE not in result.model_dump_json()
    operation.assert_not_called()
    for extension in extensions:
        extension.invoke_in_operation.assert_not_called()


@pytest.mark.parametrize("raises", [False, True], ids=["converts", "uncopyable"])
async def test_read_payload_never_calls_deepcopy(cold_state, monkeypatch, raises):
    """即使钩子能转为合法列表或抛错，也不允许执行它。"""
    calls = []

    class Probe:
        def __deepcopy__(self, memo):
            """记录任何不应发生的隐式拷贝。"""
            calls.append(memo)
            if raises:
                raise TypeError(_PRIVATE)
            return []

    await _assert_invalid_read_payload(cold_state, monkeypatch, {"query": [Probe()]})
    assert not calls


@pytest.mark.parametrize("name", [OVERVIEW, *_EXTENSIONS])
async def test_read_payload_rejects_tuple_before_dispatch(cold_state, monkeypatch, name):
    """原生和两项扩展使用相同的容器契约。"""
    await _assert_invalid_read_payload(cold_state, monkeypatch, {"query": (1,)}, name)


@pytest.mark.parametrize("case", [
    "proxy", "nan", "inf", "-inf", "key", "cycle", "depth", "mapping", "root_dict",
    "dict", "list", "str", "int", "float", "str_key", "broken_proxy",
])
async def test_read_payload_rejects_non_json(cold_state, monkeypatch, case):
    """覆盖深度、环、严格原生类型和顶层代理遍历的异常边界。"""
    from collections import UserDict
    from types import MappingProxyType

    class BrokenMapping(dict):
        def items(self):
            """模拟遍历中途泄露原始参数的代理。"""
            yield "first", 1
            raise RuntimeError(_PRIVATE)

    cycle = []
    cycle.append({"back": cycle})
    deep = []
    for _ in range(127):
        deep = [deep]
    values = {
        "proxy": MappingProxyType({}), "nan": float("nan"), "inf": float("inf"),
        "-inf": float("-inf"), "key": {1: True}, "cycle": cycle, "depth": deep,
        "str_key": {type("Key", (str,), {})("key"): None},
    }
    for base in (dict, list, str, int, float):
        values[base.__name__] = type("Derived", (base,), {})()
    roots = {
        "mapping": UserDict(), "root_dict": values["dict"],
        "broken_proxy": MappingProxyType(BrokenMapping()),
    }
    arguments = roots[case] if case in roots else {"query": values[case]}
    await _assert_invalid_read_payload(cold_state, monkeypatch, arguments)


async def test_read_payload_clones_proxy_dag_at_depth_limit(rig):
    """第 127 层容器可含标量，共享字典与列表按出现顺序独立复制。"""
    from types import MappingProxyType

    shared = [None, True, 3, 4.5, "原值"]
    branch = {"z": shared, "a": shared}
    deep = "末端"
    for _ in range(127):
        deep = [deep]
    arguments = MappingProxyType({"query": [branch, branch], "deep": deep})
    extensions = [_extension(name) for name in _EXTENSIONS]
    ops = ReadOnlyToolOperations(rig.state, extensions=extensions)
    call = _tool_call(_EXTENSIONS[0]).model_copy(update={"arguments": arguments})
    result = await ops.invoke_tool(_ROLES[0], call, game_id=_GAME, turn_number=TURN)
    assert result.ok
    clone = extensions[0].invoke_in_operation.await_args.args[-1]
    assert type(clone) is dict and clone == arguments and list(clone) == ["query", "deep"]
    left, right = clone["query"]
    assert list(left) == ["z", "a"] and left is not right and left is not branch
    assert len({id(shared), id(left["z"]), id(left["a"]), id(right["z"]), id(right["a"])}) == 5


@pytest.mark.parametrize("limit", [True, False, -1, 1.5, None])
def test_read_payload_validates_depth_limit(limit):
    """布尔值不能作为深度，避免误设上限。"""
    from civ5_agent_console.orchestrator.game_adapter.layer2_read_tools import _clone_native_read_arguments

    with pytest.raises(ValueError):
        _clone_native_read_arguments({}, max_depth=limit)

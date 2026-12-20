"""验证 E6-3a 的只读回执、请求关联、游戏字段投影和回合证据。"""

import asyncio
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
import json
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from civ5_agent_console.orchestrator.game_adapter.config import GameAdapterTransportConfig, StdioTransportConfig
from civ5_agent_console.orchestrator.game_adapter.layer2_read_catalog import get_native_definition
from civ5_agent_console.orchestrator.game_adapter.layer2_read_payloads import project_native_result
from civ5_agent_console.orchestrator.game_adapter.layer2_read_results import (
    ReadToolOutput,
    ReadToolRejected,
    build_fault_result,
    build_rejected_result,
    build_success_result,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState, TurnIdentity
from civ5_agent_console.orchestrator.game_adapter.protocol import (
    McpOutcomeKind,
    McpToolCallOutcome,
    build_adapter_fault_error,
)
from civ5_agent_console.orchestrator.ports import REDACTED_PLACEHOLDER, GameAdapterFaultError
from civ5_agent_console.schemas.common import ConfirmRequiredDTO, ReadOnlyBlockedDTO, ToolErrorDTO
from civ5_agent_console.schemas.bridge import NextTurnSyncResultDTO
from civ5_agent_console.schemas.game_state import EmpireIntelDTO
from civ5_agent_console.schemas.orchestrator import ImageRefDTO, MapViewportSpecDTO, ShortCodeEntryDTO

_TURN = TurnIdentity(object(), "test-game", 7, 20)
_OVERVIEW = {"turn_number": 7, "player_civ": "TEST"}
_WAIT = "wait_for_next_turn"
_BRIDGE = "get_bridge_status"


@pytest.fixture
def state(monkeypatch):
    """建立本地状态和下行哨兵，确认结果投影没有读写或确认调用。"""
    assets = SimpleNamespace(
        put_png=AsyncMock(), get_asset_meta=AsyncMock(), list_turn_assets=AsyncMock(),
        resolve_local_path=Mock(),
    )
    config = GameAdapterTransportConfig(stdio=StdioTransportConfig(command="unused"))
    state = AdapterState(config=config, asset_store=assets)
    for owner in (state, state._session):
        monkeypatch.setattr(owner, "call_tool", AsyncMock(side_effect=AssertionError("投影不应下行")))
    yield state
    state.call_tool.assert_not_called()
    state._session.call_tool.assert_not_called()


def _project(state, name, args, outcome):
    """经实际工具目录使用生产投影入口。"""
    definition = get_native_definition(name)
    assert definition is not None
    return project_native_result(state, _TURN, definition, args, outcome)


def _ok(name, raw, *, model=None):
    """正常情况用真实 DTO，边界测试可分别指定解析值与原始证据。"""
    definition = get_native_definition(name)
    assert definition is not None
    if model is None:
        model = definition.expected_model.model_validate(raw)
    return McpToolCallOutcome(McpOutcomeKind.OK, name, raw, model=model)


def _assert_fault(state, name, args, outcome, code="MCP_PROTOCOL_PAYLOAD_CORRUPTED"):
    """核对错误会保留请求工具身份，且未发送确认。"""
    with pytest.raises(GameAdapterFaultError) as caught:
        _project(state, name, args, outcome)
    fault = caught.value.fault
    assert fault.code == code
    assert fault.tool_name == name
    assert fault.confirmation_sent is False
    assert fault.retryable is False
    return caught.value


def test_success_receipt_redacts_nested_payload_and_preserves_refs(state):
    """成功回执递归脱敏并透传图像引用与局部短码。"""
    secret = "test-private-value"
    image = ImageRefDTO(
        image_ref_id="map-7", game_id="test-game", turn_number=7, viewport=MapViewportSpecDTO(),
    )
    code = ShortCodeEntryDTO(short_code="U1", entity_id="0:11:UNIT_WARRIOR", entity_kind="OUR_UNIT")
    output = ReadToolOutput(
        payload={"nested": [{secret: f"值 {secret}", "confirm_token": "opaque"}]},
        new_image_ref=image, local_short_codes=(code,), turn_advanced_observed=True,
    )
    result = build_success_result("call-1", "test_read", output, state=state, extra_secrets=(secret,))
    assert result.ok and not result.is_infra_fault
    assert result.new_image_ref == image and result.local_short_codes == [code]
    assert result.call_id == "call-1" and result.tool_name == "test_read"
    assert "opaque" not in result.content_text and secret not in result.content_text
    assert "nested" in json.loads(result.content_text)
    text_output = replace(output, content_text=f"显式文本 {secret}")
    result = build_success_result("call-1", "test_read", text_output, extra_secrets=(secret,))
    assert result.content_text.startswith("显式文本") and secret not in result.content_text
    with pytest.raises(ValueError):
        build_success_result("call-1", "test_read", ReadToolOutput(content_text="   "))


@pytest.mark.parametrize("sensitive_key", ["confirm_token", "CONFIRM-TOKEN", "X-API-SESSION"])
def test_success_receipt_redacts_sensitive_values_repeated_in_payload_and_text(sensitive_key):
    """嵌套敏感值也应在普通字段和优先输出的显式文本中遮蔽。"""
    secret = "sample-abc"
    output = ReadToolOutput(payload={"nested": [{sensitive_key: secret, "echo": secret}]})

    result = build_success_result("call-1", "test_read", output)
    assert json.loads(result.content_text)["nested"] == [
        {sensitive_key: REDACTED_PLACEHOLDER, "echo": REDACTED_PLACEHOLDER},
    ]
    result = build_success_result("call-1", "test_read", replace(output, content_text=f"返回值 {secret}"))
    assert result.content_text == f"返回值 {REDACTED_PLACEHOLDER}"


def test_fault_receipt_propagates_cancellation():
    """异步取消必须原样传播，以便上层执行取消清理。"""
    cancelled = asyncio.CancelledError("取消只读调用")
    with pytest.raises(asyncio.CancelledError) as caught:
        build_fault_result("call-3", "test_read", error_code="DEFAULT", message="默认", exc=cancelled)
    assert caught.value is cancelled


def test_fault_receipt_redacts_sensitive_values_repeated_in_details_and_message():
    """显式故障详情中的嵌套敏感值也应从普通字段及故障消息中移除。"""
    secret = "sample-abc"
    failed = build_fault_result(
        "call-3", "test_read", error_code="DEFAULT", message=f"故障 {secret}",
        details={"nested": ({"confirm_token": secret, "echo": secret},)},
    )
    assert failed.fault is not None
    assert failed.fault.details["nested"] == [
        {"confirm_token": REDACTED_PLACEHOLDER, "echo": REDACTED_PLACEHOLDER},
    ]
    assert failed.fault.message == f"故障 {REDACTED_PLACEHOLDER}"
    assert secret not in failed.model_dump_json()


def test_fault_receipt_collects_secrets_from_both_sources_before_merging():
    """异常详情覆盖同名字段时，两份详情的敏感值都应从整份回执移除。"""
    local_secret, source_secret = "sample-local", "sample-source"
    source = build_adapter_fault_error(
        code="TRANSPORT_ERROR", message=f"故障 {local_secret} {source_secret}",
        details={"nested": [{"Cookie": source_secret, "echo": [local_secret, source_secret]}]},
    )
    failed = build_fault_result(
        "call-3", "test_read", error_code="DEFAULT", message="默认", exc=source,
        details={"nested": [{"CONFIRM-TOKEN": local_secret}]},
    )
    assert failed.fault is not None
    assert failed.fault.details["nested"] == [
        {"Cookie": REDACTED_PLACEHOLDER, "echo": [REDACTED_PLACEHOLDER, REDACTED_PLACEHOLDER]},
    ]
    assert failed.fault.message == f"故障 {REDACTED_PLACEHOLDER} {REDACTED_PLACEHOLDER}"
    assert all(secret not in failed.model_dump_json() for secret in (local_secret, source_secret))


def test_rejected_and_fault_receipts_redact_all_diagnostics(state):
    """业务拒绝保留纠偏建议，故障回执覆盖传入异常的确认标志。"""
    secret = "test-credential-value"
    rejected = build_rejected_result(
        "call-2", "test_read", error_code="INVALID_PARAMS", message=f"消息 {secret}",
        remediation=f"提示 {secret}", state=state, extra_secrets=(secret,),
    )
    assert not rejected.ok and not rejected.is_infra_fault and rejected.fault is None
    assert "[INVALID_PARAMS]" in rejected.content_text and "提示" in rejected.content_text
    assert secret not in rejected.content_text
    fallback = build_rejected_result("call-2", "test_read", error_code="INVALID_PARAMS", message="参数错误")
    assert "纠偏建议" in fallback.content_text

    source = build_adapter_fault_error(
        code="TRANSPORT_ERROR", message=f"错误 {secret}", confirmation_sent=True,
        retryable=True, details={"nested": [{"item": secret, "password": "another-secret"}]},
    )
    failed = build_fault_result(
        "call-3", "test_read", error_code="DEFAULT", message="默认", exc=source,
        details={"local": [secret]}, state=state, extra_secrets=(secret,),
    )
    assert not failed.ok and failed.is_infra_fault and failed.fault is not None
    assert failed.fault.code == "TRANSPORT_ERROR" and failed.fault.retryable
    assert failed.fault.confirmation_sent is False
    assert set(failed.fault.details) == {"local", "nested"}
    assert secret not in failed.model_dump_json() and "another-secret" not in failed.model_dump_json()
    generic = build_fault_result(
        "call-3", "test_read", error_code="DEFAULT", message="默认", exc=ValueError(secret),
    )
    assert generic.fault.confirmation_sent is False and secret not in generic.model_dump_json()


@pytest.mark.parametrize("blocked", [False, True])
def test_controlled_rejections(state, blocked):
    """两类可纠正的 MCP 结果都保留错误码、消息和提示。"""
    name = "get_turn_overview"
    if blocked:
        outcome = McpToolCallOutcome(
            McpOutcomeKind.READ_ONLY_BLOCKED, name, {},
            read_only_blocked=ReadOnlyBlockedDTO(tool_name=name, error_reason="只读拦截"),
            remediation_hint="检查请求",
        )
        expected = ("READ_ONLY_MODE", "只读拦截")
    else:
        outcome = McpToolCallOutcome(
            McpOutcomeKind.BUSINESS_REJECTED, name, {},
            tool_error=ToolErrorDTO(code="INVALID_PARAMS", message="参数错误"),
            remediation_hint="检查请求",
        )
        expected = ("INVALID_PARAMS", "参数错误")
    with pytest.raises(ReadToolRejected) as caught:
        _project(state, name, {}, outcome)
    assert (caught.value.error_code, caught.value.message) == expected
    assert caught.value.remediation == "检查请求"


def test_unexpected_confirmation_redacts_both_token_sources(state):
    """只读确认结果直接转故障，令牌在故障文本和详情中均不可见。"""
    name = "get_turn_overview"
    token, raw_token = "arbitrary-bound-value", "other-raw-value"
    confirmation = ConfirmRequiredDTO.model_construct(confirm_token=token)
    outcome = McpToolCallOutcome(
        McpOutcomeKind.CONFIRM_REQUIRED, name, {"confirm_token": raw_token},
        confirm_required=confirmation, remediation_hint=f"诊断 {token} {raw_token}",
    )
    error = _assert_fault(state, name, {}, outcome, code="UNEXPECTED_CONFIRM_REQUIRED")
    payload = error.fault.model_dump_json()
    assert token not in str(error) and token not in payload
    assert raw_token not in str(error) and raw_token not in payload
    assert "诊断" in error.fault.details["remediation"]


def test_protocol_checks_tool_identity_model_and_mapping(state):
    """故障先检查工具身份；合法的只读 Mapping 也可作为原始对象。"""
    name = "get_turn_overview"
    good = _ok(name, _OVERVIEW)
    result = _project(state, name, {}, replace(good, raw_payload=MappingProxyType(_OVERVIEW)))
    assert result.payload["player_civ"] == "TEST" and not result.turn_advanced_observed
    with pytest.raises(FrozenInstanceError):
        result.turn_advanced_observed = True
    for bad in (
        replace(good, tool_name="get_other", kind=McpOutcomeKind.BUSINESS_REJECTED),
        replace(good, model=EmpireIntelDTO()),
        replace(good, raw_payload="not an object"),
    ):
        _assert_fault(state, name, {}, bad)


@pytest.mark.parametrize(("name", "argument", "raw"), [
    ("get_unit_context_and_candidates", "unit_id", {
        "unit": {"unit_id": 11, "name": "战士", "unit_type": "UNIT_WARRIOR", "x": 0, "y": 0,
                 "hp": 100, "moves_left": 1, "max_moves": 2},
    }),
    ("get_city_detail", "city_id", {
        "city": {"city_id": 11, "name": "首都", "x": 0, "y": 0, "pop": 1, "hp": 100},
        "production_state": {}, "yields": {},
    }),
    ("get_city_production_options", "city_id", {"city_id": 11}),
    ("get_city_citizens", "city_id", {"city_id": 11}),
    ("get_trade_routes_overview", "unit_id", {"queried_unit_id": 11}),
])
def test_request_entity_correlation(state, name, argument, raw):
    """分别覆盖嵌套和顶层实体字段，确保异实体回包进入协议故障。"""
    outcome = _ok(name, raw)
    result = _project(state, name, {argument: 11}, outcome)
    assert result.payload == outcome.model.model_dump(mode="json")
    _assert_fault(state, name, {argument: 12}, outcome)
    if name == "get_trade_routes_overview":
        assert _project(state, name, {argument: None}, outcome).payload["queried_unit_id"] == 11


def test_path_correlation_preserves_order_repeats_eta_and_sources(state):
    """路径结果逐项匹配请求，并保留未知可达性、ETA 和来源。"""
    name = "preview_unit_path"
    a = {"target_x": 1, "target_y": 2, "label": "A"}
    b = {"target_x": 3, "target_y": 4, "label": "B"}
    args = {"unit_id": 11, "ignore_friendly_blocking": False, "targets": [a, b, a]}
    result_a = {**a, "reachability": "UNKNOWN", "destination_visibility": "UNEXPLORED"}
    result_b = {
        **b, "reachability": "REACHABLE", "destination_visibility": "VISIBLE",
        "estimated_turns": 2, "sources": {"estimated_turns": "PYTHON_ESTIMATE"},
    }
    raw = {
        "unit_id": 11, "ignore_friendly_blocking": False, "origin_x": 0, "origin_y": 0,
        "moves_left": 0, "max_moves": 2, "results": [result_a, result_b, result_a],
    }
    outcome = _ok(name, raw)
    results = _project(state, name, args, outcome).payload["results"]
    assert [item["label"] for item in results] == ["A", "B", "A"]
    assert results[0]["reachability"] == "UNKNOWN" and results[0]["estimated_turns"] is None
    assert results[1]["estimated_turns"] == 2
    assert results[1]["sources"]["estimated_turns"] == "PYTHON_ESTIMATE"
    for changed in (
        {"unit_id": 12}, {"ignore_friendly_blocking": True}, {"targets": [a, b]},
        {"targets": [b, a, a]}, {"targets": [{**a, "target_y": 9}, b, a]},
        {"targets": [a, {**b, "label": "changed"}, a]},
    ):
        _assert_fault(state, name, {**args, **changed}, outcome)


def test_bridge_status_uses_raw_evidence_and_keeps_only_requested_game_fields(state):
    """只保留序号和请求过的阻塞信息，并严格验证原始值。"""
    raw = {
        "turn_overview_auto_seq": 0, "runtime_mode": "MOCK", "connected": True,
        "read_only": True, "active_session_id": "private", "db_path": "private",
        "snapshot_path": "private", "end_turn_status": {
            "is_turn_active": True, "can_end_turn_now": False, "ping": "private",
        },
    }
    outcome = _ok(_BRIDGE, raw)
    with_status = {"include_end_turn_status": True}
    without_status = {"include_end_turn_status": False}
    result = _project(state, _BRIDGE, with_status, outcome)
    assert set(result.payload) == {"turn_overview_auto_seq", "end_turn_status"}
    assert result.payload["end_turn_status"]["can_end_turn_now"] is False
    assert "ping" not in result.payload["end_turn_status"] and not result.turn_advanced_observed
    assert _project(state, _BRIDGE, without_status, outcome).payload == {"turn_overview_auto_seq": 0}
    for value in (True, -1, 0.0, "0"):
        _assert_fault(state, _BRIDGE, without_status, replace(outcome, raw_payload={
            **raw, "turn_overview_auto_seq": value,
        }))
    _assert_fault(state, _BRIDGE, without_status, _ok(_BRIDGE, {"runtime_mode": "MOCK"}))
    _assert_fault(state, _BRIDGE, with_status, replace(outcome, raw_payload={**raw, "end_turn_status": {}}))


def _wait_raw(**changes):
    """构造 MOCK 与 LIVE 共用的原始等待外层字段。"""
    return {
        "runtime_mode": "MOCK", "synced": True, "turn_seq": 20, "waited_ms": 0,
        "interrupted_by_diplo_prompt": False, "overview": _OVERVIEW, **changes,
    }


@pytest.mark.parametrize(("baseline", "seq", "synced", "number", "advanced"), [
    (None, 20, True, 7, False),
    (18, 20, True, 7, False),
    (20, 20, False, 7, False),
    (25, 20, False, 7, False),
    (20, 21, True, 8, True),
    (25, 21, False, 8, True),
])
def test_wait_valid_baselines_and_turn_observation(state, baseline, seq, synced, number, advanced):
    """以实际游戏回合判断推进，包括未来序号基线下的合法未同步。"""
    raw = _wait_raw(synced=synced, turn_seq=seq, overview={
        **_OVERVIEW, "turn_number": number, "runtime_mode": "MOCK",
        "yields": {"gold": 3, "runtime_mode": "MOCK", "extra": [{"db_path": "private"}]},
    })
    result = _project(state, _WAIT, {"after_turn_seq": baseline}, _ok(_WAIT, raw))
    assert result.turn_advanced_observed is advanced
    assert set(result.payload) == {"synced", "turn_seq", "waited_ms", "interrupted_by_diplo_prompt", "overview"}
    assert result.payload["synced"] is synced and result.payload["turn_seq"] == seq
    assert result.payload["overview"]["turn_number"] == number
    assert result.payload["overview"]["yields"] == {"gold": 3, "extra": [{}]}
    assert "runtime_mode" not in json.dumps(result.payload)


def test_wait_diplomacy_interruption_does_not_observe_sequence_only_advance(state):
    """外交中断只投影游戏弹窗，序号变化本身不足以标记回合推进。"""
    raw = _wait_raw(
        synced=False, turn_seq=21, overview=None, interrupted_by_diplo_prompt=True,
        pending_diplo_prompt={"turn": 7, "has_pending_prompt": True, "connected": True},
    )
    result = _project(state, _WAIT, {"after_turn_seq": 20}, _ok(_WAIT, raw))
    assert result.payload["interrupted_by_diplo_prompt"] is True
    assert "overview" not in result.payload
    prompt = result.payload["pending_diplo_prompt"]
    assert prompt["has_pending_prompt"] is True and "connected" not in prompt
    assert not result.turn_advanced_observed


def test_wait_supports_nullable_sequence_and_fractional_time(state):
    """投影保留原始空序号和有限小数耗时，避免 DTO 整数默认值替代证据。"""
    raw = _wait_raw(synced=False, turn_seq=None, waited_ms=0.25, overview=None)
    model = NextTurnSyncResultDTO(runtime_mode="MOCK", synced=False)
    result = _project(state, _WAIT, {"after_turn_seq": 25}, _ok(_WAIT, raw, model=model))
    assert result.payload["turn_seq"] is None and result.payload["waited_ms"] == 0.25
    assert not result.turn_advanced_observed


@pytest.mark.parametrize("changes", [
    {"synced": 1}, {"interrupted_by_diplo_prompt": 0}, {"turn_seq": True}, {"turn_seq": -1},
    {"waited_ms": True}, {"waited_ms": -1}, {"waited_ms": float("nan")}, {"waited_ms": float("inf")},
    {"synced": True, "interrupted_by_diplo_prompt": True}, {"overview": None},
    {"overview": {**_OVERVIEW, "turn_number": 6}}, {"overview": {**_OVERVIEW, "turn_number": True}},
    {"overview": []}, {"pending_diplo_prompt": "invalid"},
    {"pending_diplo_prompt": {"has_pending_prompt": "yes"}},
])
def test_wait_rejects_invalid_and_contradictory_raw_payloads(state, changes):
    """原始字段缺陷即使被传输 DTO 转换或默认值遮住，仍会触发故障。"""
    good = _ok(_WAIT, _wait_raw())
    _assert_fault(state, _WAIT, {"after_turn_seq": None}, replace(good, raw_payload=_wait_raw(**changes)))


def test_wait_rejects_missing_fields_and_sequence_conflict(state):
    """缺失的必需原始字段不会由 DTO 的默认值补齐。"""
    good = _ok(_WAIT, _wait_raw())
    for field in ("synced", "turn_seq", "waited_ms", "interrupted_by_diplo_prompt"):
        raw = deepcopy(good.raw_payload)
        del raw[field]
        _assert_fault(state, _WAIT, {"after_turn_seq": None}, replace(good, raw_payload=raw))
    _assert_fault(state, _WAIT, {"after_turn_seq": 20}, good)


@pytest.mark.parametrize(("name", "field"), [
    ("get_diplomacy_overview", "turn"), ("get_pending_diplo_prompt", "turn"),
    ("get_city_states_overview", "turn"), ("get_victory_and_demographics", "current_turn"),
    ("get_notifications", "turn_number"),
])
def test_optional_turn_evidence_ignores_absent_zero_and_bool(state, name, field):
    """观察型回合字段允许 MOCK 的零值，只让显式整数推进触发观察。"""
    for raw, advanced in (({}, False), ({field: 0}, False), ({field: True}, False), ({field: 8}, True)):
        observed = _project(state, name, {}, _ok(name, raw))
        assert observed.turn_advanced_observed is advanced


@pytest.mark.parametrize(("name", "field", "raw"), [
    ("get_turn_overview", "turn_number", _OVERVIEW),
    ("get_game_metadata", "current_turn", {
        "game_speed": "TEST", "handicap": "TEST", "current_era": "TEST", "current_turn": 7,
    }),
])
def test_authoritative_turn_distinguishes_missing_and_explicit_regression(state, name, field, raw):
    """权威回合号仅在原始字段为严格整数时参与推进和倒退判断。"""
    outcome = _ok(name, raw)
    for number in (None, False, "0"):
        evidence = {key: value for key, value in raw.items() if key != field}
        if number is not None:
            evidence[field] = number
        assert not _project(state, name, {}, replace(outcome, raw_payload=evidence)).turn_advanced_observed
    _assert_fault(state, name, {}, _ok(name, {**raw, field: 0}))
    assert _project(state, name, {}, _ok(name, {**raw, field: 8})).turn_advanced_observed


@pytest.mark.parametrize("field", ["confirm_required", "read_only_blocked", "tool_error"])
def test_ok_rejects_conflicting_fields(state, field):
    """即使冲突字段为假值，完整的成功载荷也必须判为不可重试的协议故障。"""
    name = "get_turn_overview"
    outcome = replace(_ok(name, _OVERVIEW), **{field: False})
    _assert_fault(state, name, {}, outcome)

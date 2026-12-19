"""经真实 B 通道调度验证两级顾问的单次外交询价、回包证据和故障隔离。"""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from unittest.mock import AsyncMock

import pytest

from civ5_agent_console.orchestrator.game_adapter.layer2_deal_eval import EvaluateDiplomaticDealExtension
from civ5_agent_console.orchestrator.game_adapter.layer2_local_map import InspectLocalMapExtension
from civ5_agent_console.orchestrator.game_adapter.layer2_read_tools import ReadOnlyToolOperations
from civ5_agent_console.orchestrator.game_adapter.protocol import (
    McpOutcomeKind, McpToolCallOutcome, build_adapter_fault_error,
)
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.common import ConfirmRequiredDTO, ReadOnlyBlockedDTO, ToolErrorDTO
from civ5_agent_console.schemas.diplomacy import ProposeDealResultDTO
from civ5_agent_console.schemas.llm import ToolCallDTO

from .test_layer2_shared import rig

_NAME = "evaluate_diplomatic_deal"
_NATIVE = "propose_or_execute_deal"
_TOKEN = "tok_3741e2c39fca4a03a0512cc967aba419"
_OPAQUE = "opaque-server-value-7341"
_ARGS = {"target_player_id": 1, "deal_spec": {"from_us": [{"type": "GOLD", "amount": 15}]}}


def _ok():
    """按服务端序列化顺序构造独立原文和模型，使两侧可分别注入冲突。"""
    raw = ProposeDealResultDTO(
        target_player_id=1, evaluate_only=True, evaluate_mode="WHAT_AI_WANTS",
        deal_snapshot={
            "available": True, "num_items": 1,
            "items": [{"item_type_name": "GOLD", "gold_amount": 20}],
        },
    ).model_dump(mode="json")
    return McpToolCallOutcome(McpOutcomeKind.OK, _NATIVE, raw, model=ProposeDealResultDTO.model_validate(raw))


@pytest.fixture(params=["TIER1_ADVISOR", "TIER2_CHIEF"])
async def inquiry(rig, monkeypatch, request):
    """同步后仅替换传输，保留真实共享锁、双扩展注册和回执构造。"""
    state, session, _ = rig
    turn = await state.synchronize()
    send = AsyncMock()
    monkeypatch.setattr(session, "call_tool", send)
    tools = ReadOnlyToolOperations(state, extensions=(InspectLocalMapExtension(), EvaluateDiplomaticDealExtension()))

    async def invoke(*, arguments=None, raw="{}"):
        """对每个角色保留调用标识，统一检查所有回执均未泄露样本或夹带资产。"""
        call = ToolCallDTO(
            call_id="quote-7", tool_name=_NAME, arguments=deepcopy(_ARGS) if arguments is None else arguments,
            raw_arguments_json=raw,
        )
        original = call.model_copy(deep=True)
        result = await tools.invoke_tool(request.param, call, game_id=turn.game_id, turn_number=turn.turn_number)
        assert call == original
        assert (result.call_id, result.tool_name) == ("quote-7", _NAME)
        assert result.new_image_ref is None and result.local_short_codes == []
        assert _TOKEN not in result.model_dump_json() and _OPAQUE not in result.model_dump_json()
        return result

    return invoke, send


def _single_request(send):
    """检查完整下行参数树，排除额外字段、核销请求和任何形式的重发。"""
    send.assert_called_once()
    send.assert_awaited_once()
    name, args = send.await_args.args
    assert name == _NATIVE
    assert send.await_args.kwargs == {"expected_model": ProposeDealResultDTO, "confirmation_sent": False}
    assert args["evaluate_only"] is True
    assert args == {
        "target_player_id": 1, "evaluate_only": True, "evaluate_mode": None,
        "is_peace_negotiation": False, "close_after": True,
        "deal_spec": {"from_us": [{"type": "GOLD", "amount": 15}], "from_them": []},
    }
    assert "confirm_token" not in json.dumps(args)


def _assert_fault(result, code):
    """要求故障携带可定位的诊断码且确认位固定为假。"""
    assert result.ok is False and result.is_infra_fault is True
    assert result.fault is not None and result.fault.code == code
    assert result.fault.confirmation_sent is False


async def test_layer2_e7_deal_invoke_injected_controls(inquiry):
    """原始 JSON 与解析参数冲突时只采信净化副本，并保留可供决策的报价明细。"""
    invoke, send = inquiry
    args = deepcopy(_ARGS)
    args.update(evaluate_only=False, confirm_token="top-secret")
    args["deal_spec"]["confirm_token"] = "nested-secret"
    args["deal_spec"]["from_us"][0].update(confirm_token="item-secret", evaluate_only=False)
    raw = json.dumps({"target_player_id": 99, "evaluate_only": False, "confirm_token": "raw-secret"})
    outcome = _ok()
    outcome.raw_payload["diagnostic"] = {"confirm_token": _OPAQUE}
    outcome.raw_payload["deal_snapshot"]["items"][0]["city_name"] = _OPAQUE
    send.return_value = replace(outcome, model=ProposeDealResultDTO.model_validate(outcome.raw_payload))
    result = await invoke(arguments=args, raw=raw)
    _single_request(send)
    assert result.ok is True and result.is_infra_fault is False and result.fault is None
    quote = json.loads(result.content_text)
    assert "询价" in quote["summary"] and "未签约" in quote["summary"]
    assert quote["evaluate_only"] is True and quote["applied"] is False and quote["timed_out"] is False
    assert quote["target_player_id"] == 1 and quote["settlement_kind"] == "DIPLO_DEAL"
    assert quote["evaluate_mode"] == "WHAT_AI_WANTS"
    assert quote["deal_snapshot"]["items"][0]["gold_amount"] == 20


async def test_layer2_e7_deal_invoke_precheck(inquiry):
    """非法报价在参数净化阶段给出纠偏建议，不允许发出请求。"""
    invoke, send = inquiry
    result = await invoke(arguments={"target_player_id": 1, "deal_spec": {}, "confirm_token": _TOKEN})
    send.assert_not_called()
    assert result.ok is False and result.is_infra_fault is False and result.fault is None
    assert "INVALID_DEAL_EVALUATION_ARGUMENTS" in result.content_text and "纠偏建议" in result.content_text


@pytest.mark.parametrize("blocked", [True, False], ids=["read_only", "business_rejected"])
async def test_layer2_e7_deal_invoke_rejected(inquiry, blocked):
    """区分只读守卫和明确业务拒绝，服务端的错误原文与纠偏回显均不可外传。"""
    invoke, send = inquiry
    if blocked:
        dto = ReadOnlyBlockedDTO(tool_name=_NATIVE, error_reason=_OPAQUE)
        send.return_value = McpToolCallOutcome(
            McpOutcomeKind.READ_ONLY_BLOCKED, _NATIVE, dto.model_dump(), read_only_blocked=dto,
            remediation_hint=_TOKEN,
        )
        code, advice = "READ_ONLY_MODE", "外交概览"
    else:
        dto = ToolErrorDTO(code="INVALID_PARAMS", tool_name=_NATIVE, message=_OPAQUE)
        send.return_value = McpToolCallOutcome(
            McpOutcomeKind.BUSINESS_REJECTED, _NATIVE, dto.model_dump(), tool_error=dto, remediation_hint=_TOKEN,
        )
        code, advice = "INVALID_PARAMS", "目标玩家"
    result = await invoke()
    _single_request(send)
    assert result.ok is False and result.is_infra_fault is False and result.fault is None
    assert code in result.content_text and "纠偏建议" in result.content_text and advice in result.content_text


async def test_layer2_e7_deal_invoke_confirm_required(inquiry):
    """使用完整的索令 DTO 检验令牌、预览及提示不外泄，恰一次下行后终止。"""
    invoke, send = inquiry
    dto = ConfirmRequiredDTO(
        tool_name=_NATIVE, risk_category="DIPLOMACY_HIGH_RISK", confirm_token=_TOKEN,
        expires_at_epoch=2_000_000_000, ttl_sec=60, action_summary=_TOKEN, preview_details={"echo": _OPAQUE},
    )
    send.return_value = McpToolCallOutcome(
        McpOutcomeKind.CONFIRM_REQUIRED, _NATIVE, dto.model_dump(), confirm_required=dto, remediation_hint=_TOKEN,
    )
    result = await invoke()
    _single_request(send)
    _assert_fault(result, "UNEXPECTED_CONFIRM_REQUIRED")
    assert result.fault.retryable is False


@pytest.mark.parametrize("source", ["raw", "model"])
@pytest.mark.parametrize(("field", "value"), [
    ("applied", True), ("applied", 0), ("evaluate_only", False), ("evaluate_only", 1),
    ("target_player_id", 2), ("target_player_id", True), ("target_player_id", 1.0), ("target_player_id", "1"),
    ("settlement_kind", _OPAQUE), ("timed_out", True), ("timed_out", 0),
])
async def test_layer2_e7_deal_invoke_conflict(inquiry, source, field, value):
    """单侧冲突即可否决成功，目标选用 1 以识别布尔值和浮点数的等值陷阱。"""
    invoke, send = inquiry
    outcome = _ok()
    if source == "raw":
        outcome.raw_payload[field] = value
    else:
        outcome = replace(outcome, model=outcome.model.model_copy(update={field: value}))
    send.return_value = outcome
    result = await invoke()
    _single_request(send)
    _assert_fault(result, "MCP_PROTOCOL_PAYLOAD_CORRUPTED")


@pytest.mark.parametrize("field", ["applied", "evaluate_only", "target_player_id", "settlement_kind", "timed_out"])
async def test_layer2_e7_deal_invoke_missing_raw(inquiry, field):
    """即使模型完整且默认值恰与预期相同，也要求原始字典显式提供全部只读证据。"""
    invoke, send = inquiry
    outcome = _ok()
    del outcome.raw_payload[field]
    send.return_value = outcome
    result = await invoke()
    _single_request(send)
    _assert_fault(result, "MCP_PROTOCOL_PAYLOAD_CORRUPTED")


@pytest.mark.parametrize("changes", [
    {"tool_name": _OPAQUE}, {"raw_payload": None}, {"raw_payload": "{}"}, {"model": None},
    {"model": _ok().raw_payload}, {"kind": "OK"},
    {"tool_error": ToolErrorDTO(code="INVALID_PARAMS", message=_OPAQUE)},
], ids=["wrong_tool", "missing_raw", "scalar_raw", "missing_model", "wrong_model", "unknown_kind", "mixed_error"])
async def test_layer2_e7_deal_invoke_wrong_envelope(inquiry, changes):
    """工具串号、状态混杂或缺少正确类型的任一份依据都必须报告协议故障。"""
    invoke, send = inquiry
    send.return_value = replace(_ok(), **changes)
    result = await invoke()
    _single_request(send)
    _assert_fault(result, "MCP_PROTOCOL_PAYLOAD_CORRUPTED")


@pytest.mark.parametrize(("marker", "code"), [
    ({"requires_confirmation": True}, "UNEXPECTED_CONFIRM_REQUIRED"),
    ({"status": "CONFIRMATION_REQUIRED"}, "UNEXPECTED_CONFIRM_REQUIRED"),
    ({"confirm_token": _OPAQUE}, "UNEXPECTED_CONFIRM_REQUIRED"),
    ({"blocked_by": "READ_ONLY_MODE"}, "MCP_PROTOCOL_PAYLOAD_CORRUPTED"),
    ({"ok": False}, "MCP_PROTOCOL_PAYLOAD_CORRUPTED"),
])
async def test_layer2_e7_deal_invoke_incomplete_gate(inquiry, marker, code):
    """模拟门控信息不足以解包成完整拒绝或索令 DTO，避免被模型忽略后误判成功。"""
    invoke, send = inquiry
    outcome = _ok()
    outcome.raw_payload.update(marker)
    send.return_value = replace(outcome, model=ProposeDealResultDTO.model_validate(outcome.raw_payload))
    result = await invoke()
    _single_request(send)
    _assert_fault(result, code)


async def test_layer2_e7_deal_invoke_invalid_snapshot(inquiry):
    """无法序列化的自由字段不应使底层异常携带报价内容出站。"""
    invoke, send = inquiry
    outcome = _ok()
    outcome.model.deal_snapshot.items[0].data1 = object()
    send.return_value = outcome
    result = await invoke()
    _single_request(send)
    _assert_fault(result, "MCP_PROTOCOL_PAYLOAD_CORRUPTED")


@pytest.mark.parametrize(("error", "code"), [
    (TimeoutError(_OPAQUE), "MCP_CALL_TIMEOUT"),
    (ConnectionError(_OPAQUE), "MCP_TRANSPORT_DISCONNECTED"),
    (EOFError(_OPAQUE), "MCP_TRANSPORT_DISCONNECTED"),
    (RuntimeError(_OPAQUE), "READ_TOOL_FAILED"),
    (build_adapter_fault_error(code="MCP_TRANSPORT_EOF", message=_OPAQUE, details={"echo": _TOKEN}),
     "MCP_TRANSPORT_EOF"),
])
async def test_layer2_e7_deal_invoke_transport_failure(inquiry, error, code):
    """底层原始异常和结构化故障都只产生一次脱敏故障，不会触发补发。"""
    invoke, send = inquiry
    send.side_effect = error
    result = await invoke()
    _single_request(send)
    _assert_fault(result, code)


async def test_layer2_e7_deal_invoke_cancelled(inquiry):
    """保留调用方取消异常的对象身份，不将取消改写为故障或重试。"""
    invoke, send = inquiry
    cancelled = asyncio.CancelledError("stop")
    send.side_effect = cancelled
    with pytest.raises(asyncio.CancelledError) as caught:
        await invoke()
    _single_request(send)
    assert caught.value is cancelled


async def test_layer2_e7_deal_invoke_extension_fault_boundary(rig, monkeypatch):
    """直接核验扩展在锁外拒绝、锁内传输失败后丢弃异常链，不依赖外层兜底。"""
    state, session, _ = rig
    await state.synchronize()
    extension = EvaluateDiplomaticDealExtension()
    send = AsyncMock(side_effect=TimeoutError(_OPAQUE))
    monkeypatch.setattr(session, "call_tool", send)
    with pytest.raises(GameAdapterFaultError) as unlocked:
        await extension.invoke_in_operation(state, state.require_turn(), _ARGS)
    assert unlocked.value.fault.code == "OUTSIDE_OPERATION"
    send.assert_not_called()
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as caught:
            await extension.invoke_in_operation(state, state.require_turn(), _ARGS)
    _single_request(send)
    assert caught.value.__context__ is None and caught.value.__cause__ is None
    assert _OPAQUE not in caught.value.fault.model_dump_json()

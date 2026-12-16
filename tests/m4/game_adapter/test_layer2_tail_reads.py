"""在真实 AdapterState 操作锁下验证收尾只读查询的证据和故障边界。"""

from __future__ import annotations

import asyncio
from collections import deque
from copy import deepcopy
from typing import Any

import pytest

from civ5_agent_console.mcp_server.errors import BridgeTimeoutError
from civ5_agent_console.orchestrator.game_adapter import layer2_state
from civ5_agent_console.orchestrator.game_adapter.layer2_blockers import PENDING_CITY_CAPTURE_BLOCKER_TYPE
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState, TurnIdentity
from civ5_agent_console.orchestrator.game_adapter.layer2_tail_reads import TailReadOperations
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind, McpToolCallOutcome
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.actions import EndTurnResultDTO
from civ5_agent_console.schemas.bridge import BridgeStatusDTO, NextTurnSyncResultDTO
from civ5_agent_console.schemas.city_gov import PendingCityCaptureDTO
from civ5_agent_console.schemas.common import ToolErrorDTO
from civ5_agent_console.schemas.diplomacy import PendingDiploPromptDTO
from civ5_agent_console.schemas.game_state import EndTurnStatusDTO, TurnOverviewDTO

from .test_layer0_session_unit import CONFIG_ENV_SECRET, CONFIG_EXTRA_SECRET, build_config
from .test_layer1_perception_unit import DiskStore
from .test_layer2_shared import Script

TURN = TurnIdentity(branch=object(), game_id="tail-game", turn_number=40, turn_seq=18)
BRIDGE = "get_bridge_status"
OVERVIEW = "get_turn_overview"
CAPTURE = "get_pending_city_capture"
WAIT = "wait_for_next_turn"
PROMPT = "get_pending_diplo_prompt"
MODELS = {
    BRIDGE: BridgeStatusDTO,
    OVERVIEW: TurnOverviewDTO,
    CAPTURE: PendingCityCaptureDTO,
    WAIT: NextTurnSyncResultDTO,
    PROMPT: PendingDiploPromptDTO,
}


class TailReadScript(Script):
    """按既定序列回放只读工具，记录实际参数及确认位。"""

    def __init__(self, config) -> None:
        """提供真实脱敏配置，并为每个用例创建独立的脚本队列。"""
        super().__init__()
        self.config = config
        self.steps = deque()
        self.calls = []

    async def call_tool(self, name, args, **options):
        """拒绝未脚本化查询和任何写调用，便于断言补查次数。"""
        self.calls.append((name, deepcopy(args), options))
        assert name in MODELS and options["expected_model"] is MODELS[name]
        assert self.steps, f"未预期的调用 {name}"
        expected, reply = self.steps.popleft()
        assert name == expected
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def queue(self, name, raw, *, model=None) -> None:
        """模拟 L0 解析结果，允许单独替换 DTO 以注入证据冲突。"""
        if model is None:
            model = MODELS[name].model_validate(raw)
        self.steps.append((name, McpToolCallOutcome(McpOutcomeKind.OK, name, raw, model=model)))

    def assert_calls(self, names, *, confirmation_sent) -> None:
        """验证调用顺序、无额外下行及每一次下行的确认位。"""
        assert not self.steps
        assert [name for name, _, _ in self.calls] == names
        assert all(options["confirmation_sent"] is confirmation_sent for _, _, options in self.calls)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    """仅替换会话传输，保留真实 AdapterState 的锁及所有者检查。"""
    config = build_config()
    script = TailReadScript(config)
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda _: script)
    state = AdapterState(config=config, asset_store=DiskStore(tmp_path))
    return state, script, TailReadOperations(state)


def _status(**updates: Any) -> dict[str, Any]:
    """构造显式无阻塞状态，允许用例仅替换关键条件。"""
    return {
        "is_turn_active": True,
        "can_end_turn_now": True,
        "blocking_type_name": "NO_BLOCKING",
        **updates,
    }


def _blocked(**updates: Any) -> dict[str, Any]:
    """构造带关联单位的可判定阻塞，供合并与补查复用。"""
    return _status(
        can_end_turn_now=False,
        blocking_type_name="ENDTURN_BLOCKING_UNITS",
        blocking_unit_id=17,
        **updates,
    )


def _bridge(**updates: Any) -> dict[str, Any]:
    """构造含非零序号的桥接原文，便于发现错误默认值。"""
    return {"runtime_mode": "MOCK", "turn_overview_auto_seq": 63, **updates}


def _receipt(status=None) -> EndTurnResultDTO:
    """构造已判为 BLOCKED 的结束回执，用于核对重扫证据。"""
    return EndTurnResultDTO(
        turn_ended=False, ended_turn_number=TURN.turn_number, status="BLOCKED", blocking_info=status,
    )


def _wait(**updates: Any) -> dict[str, Any]:
    """构造单片等待结果，保留区分等待与中断的显式标志。"""
    return {
        "synced": False,
        "interrupted_by_diplo_prompt": False,
        "turn_seq": TURN.turn_seq,
        "runtime_mode": "MOCK",
        **updates,
    }


def _pending(message="愿意交换吗？") -> dict[str, Any]:
    """构造可独立补读的外交弹窗，用于冲突对比与跨载荷脱敏。"""
    return {
        "has_pending_prompt": True,
        "prompt": {
            "from_player": 5,
            "diplo_ui_state_name": "DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER",
            "message": message,
        },
        "available_responses": [{"action": "LEAVE", "button_id": 2}],
    }


@pytest.mark.parametrize("confirmation_sent", [False, True])
async def test_operation_owner_required_even_when_another_task_holds_lock(rig, confirmation_sent):
    """五个入口必须属于持锁 Task，并在所有锁外路径保持零下行。"""
    state, script, ops = rig
    wait = NextTurnSyncResultDTO.model_validate(_wait())
    calls = [
        (BRIDGE, False, lambda: ops.read_baseline_in_operation(TURN)),
        (BRIDGE, confirmation_sent, lambda: ops.scan_blockers_in_operation(confirmation_sent=confirmation_sent)),
        (
            BRIDGE, confirmation_sent,
            lambda: ops.merge_blockers_in_operation(_receipt(), confirmation_sent=confirmation_sent),
        ),
        (
            WAIT, confirmation_sent,
            lambda: ops.wait_once_in_operation(18, timeout_sec=1, confirmation_sent=confirmation_sent),
        ),
        (
            PROMPT, confirmation_sent,
            lambda: ops.read_prompt_in_operation(TURN, wait, confirmation_sent=confirmation_sent),
        ),
    ]
    async with asyncio.timeout(2):
        for tool, sent, invoke in calls:
            with pytest.raises(GameAdapterFaultError) as outside:
                await invoke()
            assert (outside.value.fault.code, outside.value.fault.tool_name) == ("OUTSIDE_OPERATION", tool)
            assert outside.value.confirmation_sent is sent

            async with state.operation():
                with pytest.raises(GameAdapterFaultError) as other_task:
                    await asyncio.create_task(invoke())
            assert other_task.value.fault.code == "OUTSIDE_OPERATION"
            assert other_task.value.confirmation_sent is sent
    assert script.calls == []


async def test_baseline_reads_explicit_value(rig):
    """同一持锁 Task 读取桥接基线，并显式请求回合结束状态。"""
    state, script, ops = rig
    script.queue(BRIDGE, _bridge())
    async with asyncio.timeout(2):
        async with state.operation():
            assert await ops.read_baseline_in_operation(TURN) == 63

    script.assert_calls([BRIDGE], confirmation_sent=False)
    assert script.calls[0][1] == {"include_end_turn_status": True}


@pytest.mark.parametrize(
    "raw",
    [
        {"runtime_mode": "MOCK"},
        _bridge(turn_overview_auto_seq=True),
        _bridge(turn_overview_auto_seq=-1),
        _bridge(turn_overview_auto_seq="63"),
        _bridge(extra=[(1, 2)]),
        _bridge(turn_overview_auto_seq=64),
    ],
    ids=["omitted", "bool", "negative", "string", "non-json", "dto-mismatch"],
)
async def test_baseline_rejects_invalid_raw(rig, raw):
    """宽松解析或缺省 DTO 都不能覆盖非法的原始基线。"""
    state, script, ops = rig
    script.queue(BRIDGE, raw, model=BridgeStatusDTO.model_validate(_bridge()))
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await ops.read_baseline_in_operation(TURN)
    assert (error.value.fault.code, error.value.fault.tool_name) == ("TAIL_READ_PAYLOAD_INVALID", BRIDGE)
    assert error.value.confirmation_sent is False
    script.assert_calls([BRIDGE], confirmation_sent=False)


@pytest.mark.parametrize("raise_exception", [False, True])
async def test_baseline_redacts_non_ok_and_exceptions(rig, raise_exception):
    """桥接故障携带明确工具名及确认位，且两路传输凭据均脱敏。"""
    state, script, ops = rig
    message = f"诊断包含 {CONFIG_ENV_SECRET} 和 {CONFIG_EXTRA_SECRET}"
    reply = (
        EOFError(message)
        if raise_exception
        else McpToolCallOutcome(
            McpOutcomeKind.BUSINESS_REJECTED, BRIDGE, None,
            tool_error=ToolErrorDTO(code="BRIDGE_BUSY", message=message),
        )
    )
    script.steps.append((BRIDGE, reply))
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await ops.read_baseline_in_operation(TURN)
    assert error.value.fault.code == ("TAIL_READ_FAILED" if raise_exception else "BRIDGE_BUSY")
    assert error.value.fault.tool_name == BRIDGE
    assert error.value.confirmation_sent is False
    assert CONFIG_ENV_SECRET not in str(error.value)
    assert CONFIG_EXTRA_SECRET not in error.value.fault.model_dump_json()


@pytest.mark.parametrize("confirmation_sent", [False, True])
async def test_merge_retains_receipt_order_and_deduplicates_capture(rig, confirmation_sent):
    """回执记录优先，重复单位阻塞合并，待决占领另行保留。"""
    state, script, ops = rig
    script.queue(BRIDGE, _bridge(end_turn_status=_blocked(notification_summary="扫描记录")))
    script.queue(CAPTURE, {"has_pending_capture": True, "city_id": 9, "available_decisions": ["PUPPET"]})
    async with asyncio.timeout(2):
        async with state.operation():
            result = await ops.merge_blockers_in_operation(
                _receipt(_blocked(notification_summary="回执记录")), confirmation_sent=confirmation_sent,
            )

    assert [(item.blocker_type, item.entity_ref) for item in result] == [
        ("ENDTURN_BLOCKING_UNITS", 17),
        (PENDING_CITY_CAPTURE_BLOCKER_TYPE, 9),
    ]
    assert result[0].description == "回执记录"
    script.assert_calls([BRIDGE, CAPTURE], confirmation_sent=confirmation_sent)


@pytest.mark.parametrize("confirmation_sent", [False, True])
@pytest.mark.parametrize("with_overview", [False, True])
@pytest.mark.parametrize("bridge_status", [None, _status(can_end_turn_now=False)])
async def test_scan_overview_fallback_once(rig, confirmation_sent, with_overview, bridge_status):
    """状态缺失或未决时只补查一次，仍矛盾则停止下行。"""
    state, script, ops = rig
    script.queue(BRIDGE, _bridge(end_turn_status=bridge_status))
    overview_status = _blocked() if with_overview else _status(can_end_turn_now=False)
    script.queue(OVERVIEW, {"turn_number": 40, "player_civ": "ROME", "end_turn_status": overview_status})
    async with asyncio.timeout(2):
        async with state.operation():
            if with_overview:
                script.queue(CAPTURE, {"has_pending_capture": False})
                blockers = await ops.scan_blockers_in_operation(confirmation_sent=confirmation_sent)
                assert [item.entity_ref for item in blockers] == [17]
            else:
                with pytest.raises(GameAdapterFaultError) as error:
                    await ops.scan_blockers_in_operation(confirmation_sent=confirmation_sent)
                assert error.value.fault.tool_name == OVERVIEW
                assert error.value.confirmation_sent is confirmation_sent
    script.assert_calls([BRIDGE, OVERVIEW] + ([CAPTURE] if with_overview else []), confirmation_sent=confirmation_sent)


@pytest.mark.parametrize("confirmation_sent", [False, True])
@pytest.mark.parametrize("second_capture, expected", [
    ({"has_pending_capture": True, "city_id": 9}, None),
    ({"has_pending_capture": False, "stale": True}, "PENDING_CAPTURE_STALE"),
    ({"has_pending_capture": False, "city_id": 9}, "PENDING_CAPTURE_INVALID"),
])
async def test_scan_capture_stale_rechecks_once(rig, confirmation_sent, second_capture, expected):
    """仅重查一次陈旧占领，拒绝仍陈旧或状态与城市详情矛盾的回包。"""
    state, script, ops = rig
    script.queue(BRIDGE, _bridge(end_turn_status=_status()))
    script.queue(CAPTURE, {"has_pending_capture": False, "stale": True})
    script.queue(CAPTURE, second_capture)
    async with state.operation():
        if expected is None:
            blockers = await ops.scan_blockers_in_operation(confirmation_sent=confirmation_sent)
            assert [item.entity_ref for item in blockers] == [9]
        else:
            with pytest.raises(GameAdapterFaultError) as error:
                await ops.scan_blockers_in_operation(confirmation_sent=confirmation_sent)
            assert error.value.fault.code == expected
            assert error.value.fault.tool_name == CAPTURE
            assert error.value.confirmation_sent is confirmation_sent
    script.assert_calls([BRIDGE, CAPTURE, CAPTURE], confirmation_sent=confirmation_sent)


@pytest.mark.parametrize("tool", [BRIDGE, CAPTURE])
async def test_scan_requires_raw_blocker_fields(rig, tool):
    """关键状态必须存在于原文，解析模型无法补齐缺失证据。"""
    state, script, ops = rig
    bridge_raw = _bridge(end_turn_status=_status())
    bridge_model = BridgeStatusDTO.model_validate(bridge_raw)
    if tool == BRIDGE:
        del bridge_raw["end_turn_status"]["blocking_type_name"]
    script.queue(BRIDGE, bridge_raw, model=bridge_model)
    if tool == CAPTURE:
        script.queue(CAPTURE, {}, model=PendingCityCaptureDTO(has_pending_capture=False))
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await ops.scan_blockers_in_operation(confirmation_sent=True)
    assert error.value.fault.tool_name == tool
    assert error.value.confirmation_sent is True
    script.assert_calls([BRIDGE] if tool == BRIDGE else [BRIDGE, CAPTURE], confirmation_sent=True)


@pytest.mark.parametrize("confirmation_sent", [False, True])
@pytest.mark.parametrize("receipt_status", [None, _status()])
async def test_merge_missing_blockers_is_fault(rig, confirmation_sent, receipt_status):
    """合法回执和重扫均未提供阻塞证据时，报告证据缺失。"""
    state, script, ops = rig
    script.queue(BRIDGE, _bridge(end_turn_status=_status()))
    script.queue(CAPTURE, {"has_pending_capture": False})
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await ops.merge_blockers_in_operation(_receipt(receipt_status), confirmation_sent=confirmation_sent)
    assert error.value.fault.code == "END_TURN_BLOCKERS_MISSING"
    assert error.value.confirmation_sent is confirmation_sent
    script.assert_calls([BRIDGE, CAPTURE], confirmation_sent=confirmation_sent)


@pytest.mark.parametrize("confirmation_sent", [False, True])
@pytest.mark.parametrize(
    "receipt",
    [
        pytest.param(
            _receipt(_blocked()).model_copy(update={"turn_ended": True, "status": "WAITING_NEXT_TURN"}),
            id="ended-waiting-with-blocker",
        ),
        pytest.param(_receipt().model_copy(update={"turn_ended": True}), id="ended-blocked"),
        pytest.param(_receipt(_blocked(is_turn_active=False)), id="inactive-with-unit-blocker"),
        pytest.param(_receipt(_status(can_end_turn_now=False)), id="cannot-end-with-no-blocker"),
        pytest.param(
            _receipt(_status(blocking_type_name="ENDTURN_BLOCKING_RESEARCH")),
            id="can-end-with-blocker",
        ),
        pytest.param(_receipt(_status(can_end_turn_now=False, blocking_type_name="")), id="blank-blocker-name"),
        pytest.param(_receipt(_status(blocking_unit_id=17)), id="can-end-with-blocking-entity"),
        pytest.param(_receipt().model_copy(update={"blocking_info": {}}), id="blocking-info-dict"),
        pytest.param(_receipt().model_copy(update={"blocking_info": object()}), id="blocking-info-object"),
        pytest.param(_receipt().model_dump(), id="receipt-dict"),
        pytest.param(_receipt().model_copy(update={"turn_ended": 0}), id="turn-ended-int"),
        pytest.param(_receipt().model_copy(update={"status": ["BLOCKED"]}), id="receipt-status-list"),
        pytest.param(_receipt().model_copy(update={"ended_turn_number": False}), id="turn-number-bool"),
        pytest.param(_receipt().model_copy(update={"auto_skipped_unit_ids": [True]}), id="skipped-unit-bool"),
        pytest.param(EndTurnResultDTO.model_construct(status="BLOCKED"), id="missing-turn-ended"),
        pytest.param(
            _receipt().model_copy(update={"blocking_info": EndTurnStatusDTO.model_construct(is_turn_active=True)}),
            id="missing-can-end",
        ),
    ],
)
async def test_merge_rejects_invalid_receipt_before_rescan(rig, confirmation_sent, receipt):
    """矛盾回执、非法嵌套对象及缺失字段必须在下行前归一为同一故障。"""
    state, script, ops = rig
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await ops.merge_blockers_in_operation(receipt, confirmation_sent=confirmation_sent)
    assert (error.value.fault.code, error.value.fault.tool_name) == ("END_TURN_RECEIPT_INVALID", "end_turn")
    assert error.value.confirmation_sent is confirmation_sent
    script.assert_calls([], confirmation_sent=confirmation_sent)


@pytest.mark.parametrize("confirmation_sent", [False, True])
@pytest.mark.parametrize(
    "updates",
    [
        pytest.param({"is_turn_active": 1}, id="active-int"),
        pytest.param({"can_end_turn_now": 0}, id="can-end-int"),
        pytest.param({"blocking_type_name": 1}, id="blocker-name-int"),
        pytest.param({"blocking_type_name": "ENDTURN BLOCKING UNITS"}, id="blocker-name-with-whitespace"),
        pytest.param({"blocking_type_id": True}, id="blocker-id-bool"),
        pytest.param({"blocking_unit_id": True}, id="unit-id-bool"),
        pytest.param({"blocking_city_id": 3}, id="conflicting-entities"),
        pytest.param({"notification_summary": {"raw": CONFIG_ENV_SECRET}}, id="summary-dict-with-secret"),
    ],
)
async def test_merge_rejects_corrupted_blocking_status_before_rescan(rig, confirmation_sent, updates):
    """绕过 DTO 校验写入的错误字段与实体冲突必须立即报错，且故障不包含原文。"""
    state, script, ops = rig
    status = EndTurnStatusDTO.model_validate(_blocked()).model_copy(update=updates)
    receipt = _receipt().model_copy(update={"blocking_info": status})
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await ops.merge_blockers_in_operation(receipt, confirmation_sent=confirmation_sent)
    assert (error.value.fault.code, error.value.fault.tool_name) == ("END_TURN_RECEIPT_INVALID", "end_turn")
    assert error.value.confirmation_sent is confirmation_sent
    assert CONFIG_ENV_SECRET not in repr(error.value.to_dict())
    script.assert_calls([], confirmation_sent=confirmation_sent)


async def test_merge_recovers_blockers_from_scan(rig):
    """回执无阻塞信息时，锁内重扫可以提供实际阻塞。"""
    state, script, ops = rig
    script.queue(BRIDGE, _bridge(end_turn_status=_blocked()))
    script.queue(CAPTURE, {"has_pending_capture": False})
    async with state.operation():
        blockers = await ops.merge_blockers_in_operation(_receipt(_status()), confirmation_sent=True)
    assert [item.entity_ref for item in blockers] == [17]
    script.assert_calls([BRIDGE, CAPTURE], confirmation_sent=True)


@pytest.mark.parametrize("confirmation_sent", [False, True])
async def test_wait_uses_fixed_arguments_and_extra_transport_time(rig, confirmation_sent):
    """验证 60 秒业务等待不会被更短的默认传输超时截断。"""
    state, script, ops = rig
    original = _wait(turn_seq=91, unknown_extension={"seen": True})
    script.queue(WAIT, original)
    async with asyncio.timeout(2):
        async with state.operation():
            dto, raw = await ops.wait_once_in_operation(91, timeout_sec=60, confirmation_sent=confirmation_sent)
    assert dto == NextTurnSyncResultDTO.model_validate(original)
    assert raw is original
    script.assert_calls([WAIT], confirmation_sent=confirmation_sent)
    _, args, options = script.calls[0]
    assert args == {"after_turn_seq": 91, "interrupt_on_diplo_prompt": True, "timeout_sec": 60.0}
    assert type(args["timeout_sec"]) is float
    assert options["timeout_sec"] > 60.0


@pytest.mark.parametrize(
    "baseline, timeout",
    [(True, 1), (-1, 1), ("18", 1), (18, True), (18, "1"), (18, 0), (18, -1), (18, float("nan")),
     (18, float("inf"))],
)
async def test_wait_rejects_invalid_arguments_without_transport(rig, baseline, timeout):
    """非法时间和序号在发请求前被拒绝。"""
    state, script, ops = rig
    async with state.operation():
        with pytest.raises(ValueError):
            await ops.wait_once_in_operation(baseline, timeout_sec=timeout, confirmation_sent=False)
    assert script.calls == []


@pytest.mark.parametrize("confirmation_sent", [False, True])
@pytest.mark.parametrize(
    "scenario, code",
    [
        ("bridge-timeout", "RPC_TIMEOUT"),
        ("l0-rpc-timeout", "RPC_TIMEOUT"),
        ("transport-timeout", "MCP_CALL_TIMEOUT"),
        ("transport-eof", "TAIL_READ_FAILED"),
        ("non-ok", "SERVER_BUSY"),
        ("non-ok-malformed-error", "TAIL_READ_NOT_OK"),
        ("broken-json", "TAIL_READ_PAYLOAD_INVALID"),
        ("omitted-flag", "TAIL_READ_PAYLOAD_INVALID"),
        ("mismatch", "TAIL_READ_PAYLOAD_INVALID"),
    ],
)
async def test_wait_real_failures_are_not_waiting(rig, confirmation_sent, scenario, code):
    """真实超时和坏回包进入故障通道，并保留准确确认位、工具名和错误码。"""
    from civ5_agent_console.orchestrator.game_adapter.protocol import build_adapter_fault_error

    state, script, ops = rig
    message = f"发生异常 {CONFIG_EXTRA_SECRET}"
    if scenario == "broken-json":
        script.queue(WAIT, _wait(extension={1: "非法键"}), model=NextTurnSyncResultDTO.model_validate(_wait()))
    elif scenario == "omitted-flag":
        raw = _wait()
        del raw["interrupted_by_diplo_prompt"]
        script.queue(WAIT, raw)
    elif scenario == "mismatch":
        script.queue(WAIT, _wait(turn_seq=19), model=NextTurnSyncResultDTO.model_validate(_wait()))
    else:
        replies = {
            "bridge-timeout": BridgeTimeoutError(message, details={"diagnostic": CONFIG_ENV_SECRET}),
            "l0-rpc-timeout": build_adapter_fault_error(
                code="RPC_TIMEOUT", message=message, tool_name=WAIT, confirmation_sent=False, retryable=True,
            ),
            "transport-timeout": TimeoutError(message),
            "transport-eof": EOFError(message),
            "non-ok-malformed-error": McpToolCallOutcome(
                McpOutcomeKind.BUSINESS_REJECTED, WAIT, None, tool_error={"code": "unparsed"},
            ),
            "non-ok": McpToolCallOutcome(
                McpOutcomeKind.BUSINESS_REJECTED, WAIT, None,
                tool_error=ToolErrorDTO(code="SERVER_BUSY", message=message),
            ),
        }
        script.steps.append((WAIT, replies[scenario]))

    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await ops.wait_once_in_operation(TURN.turn_seq, timeout_sec=2, confirmation_sent=confirmation_sent)
    assert (error.value.fault.code, error.value.fault.tool_name) == (code, WAIT)
    assert error.value.confirmation_sent is confirmation_sent
    assert CONFIG_ENV_SECRET not in error.value.fault.model_dump_json()
    assert CONFIG_EXTRA_SECRET not in str(error.value)
    script.assert_calls([WAIT], confirmation_sent=confirmation_sent)


@pytest.mark.parametrize("confirmation_sent", [False, True])
async def test_prompt_always_rereads_and_redacts_cross_payload_secrets(rig, confirmation_sent):
    """即使存在内嵌弹窗也独立补读一次，收集两份原文与配置的敏感值。"""
    state, script, ops = rig
    wait_only = "credential-found-in-wait"
    pending_only = "credential-found-in-pending"
    message = f"交易 {wait_only} {pending_only} {CONFIG_ENV_SECRET} {CONFIG_EXTRA_SECRET}"
    pending = _pending(message)
    pending["extension"] = {"api_token": pending_only}
    wait_raw = _wait(
        interrupted_by_diplo_prompt=True,
        pending_diplo_prompt=_pending(message),
        extra_diagnostics={"api_key": wait_only},
    )
    script.queue(PROMPT, pending)
    wait = NextTurnSyncResultDTO.model_validate(wait_raw)
    assert wait.pending_diplo_prompt is not None

    async with asyncio.timeout(2):
        async with state.operation():
            context = await ops.read_prompt_in_operation(
                TURN, wait, wait_raw=wait_raw, confirmation_sent=confirmation_sent,
            )
    assert context.from_player_ref == 5
    assert context.available_responses == ["LEAVE"]
    assert "交易" in context.offer_summary
    exported = context.model_dump_json()
    for secret in (wait_only, pending_only, CONFIG_ENV_SECRET, CONFIG_EXTRA_SECRET):
        assert secret not in exported
    assert wait_raw["extra_diagnostics"]["api_key"] == wait_only
    assert pending["extension"]["api_token"] == pending_only
    script.assert_calls([PROMPT], confirmation_sent=confirmation_sent)
    assert script.calls[0][1] == {}


@pytest.mark.parametrize("confirmation_sent", [False, True])
@pytest.mark.parametrize("scenario", ["conflict", "missing-flag", "dto-mismatch"])
async def test_prompt_fault_keeps_confirmation(rig, confirmation_sent, scenario):
    """外交补读冲突、缺失原始标志和 DTO 错配均经故障通道返回。"""
    state, script, ops = rig
    raw = _wait(interrupted_by_diplo_prompt=True, pending_diplo_prompt=_pending())
    pending = _pending()
    model = PendingDiploPromptDTO.model_validate(pending)
    if scenario == "conflict":
        pending["prompt"]["from_player"] = 9
        model = PendingDiploPromptDTO.model_validate(pending)
    elif scenario == "missing-flag":
        del pending["has_pending_prompt"]
    else:
        pending["prompt"]["from_player"] = 9
    script.queue(PROMPT, pending, model=model)
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await ops.read_prompt_in_operation(
                TURN, NextTurnSyncResultDTO.model_validate(raw), wait_raw=raw,
                confirmation_sent=confirmation_sent,
            )
    assert error.value.fault.code == (
        "DIPLO_PROMPT_PAYLOAD_INVALID" if scenario == "conflict" else "TAIL_READ_PAYLOAD_INVALID"
    )
    assert error.value.fault.tool_name == PROMPT
    assert error.value.confirmation_sent is confirmation_sent
    script.assert_calls([PROMPT], confirmation_sent=confirmation_sent)

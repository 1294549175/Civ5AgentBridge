"""通过公开适配器验证八域写确认、未决隔离和真实 HTTP 日志脱敏（S3-AC-04 / S3-AC-08）。"""

from __future__ import annotations

import asyncio
import gc
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
import json
import logging
from pathlib import Path
import sys
from typing import Any
import weakref

import httpx2
import pytest
from mcp.shared._context_streams import ContextReceiveStream

from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterBundle,
    McpSessionStateEnum,
    create_game_adapter,
    mcp_session,
)
from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StreamableHttpTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState, _SDK_LOGGER_NAMES
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum as Category,
    AtomicGameCommandDTO,
    CommandExecReceiptDTO,
    HighRiskDomainEnum as Risk,
    ReadOnlyToolResultDTO,
    TailSyncOutcomeDTO,
    TailSyncStatusEnum,
)

from .test_layer0_session_unit import (
    HANDSHAKE_PROTOCOL_VERSION,
    MemoryMcpServer,
    Reply,
    build_config,
    error_text_reply,
    ok_reply,
    raw_error_reply,
)
from .test_layer1_perception_unit import DiskStore
from .test_layer2_t1_bundle_entities import _rich_world
from .test_layer2_t1_public_tail import (
    BRIDGE,
    END,
    OVERVIEW_TOOL,
    SEQ,
    TURN,
    WAIT,
    WRITE_CONFIRM_LOGGER,
    TailWire,
    _confirm_payload,
    _end_turn_raw,
    _http_client_factory,
    _http_world_payloads,
    _wait_raw,
)
from .test_layer2_t1_public_write_routes import _CASES as WRITE_ROUTE_CASES


_FIRST_TOKEN = "public-write-first-confirm-27FY"
_SECOND_TOKEN = "public-write-second-challenge-84TK"
_REDACTED = "***REDACTED***"
_ROUTES = {case.sample_id: case for case in WRITE_ROUTE_CASES}
_STEP = _ROUTES["execute_unit_step"]
_DECLARE_WAR = replace(
    _STEP,
    native_args=_STEP.native_args | {"allow_declare_war": True},
    payload=_STEP.payload | {"war_declared": True, "war_declared_target_player_id": 2},
)
_DELETE = replace(
    _ROUTES["execute_unit_mission"],
    native_args={"unit_id": 7, "mission_category": "DELETE", "allow_declare_war": False},
    payload={"executed": True, "applied": True, "unit_id": 7, "mission_category": "DELETE", "unit_consumed": True},
)
_COUP = replace(
    _ROUTES["manage_espionage"],
    native_args={"operation": "STAGE_COUP", "agent_index": 0},
    payload={"applied": True, "operation": "STAGE_COUP", "agent_index": 0, "minor_ally_after": 1},
)
_UPGRADE = replace(
    _ROUTES["execute_unit_mission"],
    native_args={"unit_id": 7, "mission_category": "UPGRADE", "allow_declare_war": True},
    # 省略升级后单位，迫使真实钩子补读一次 get_turn_overview。
    payload={"executed": True, "applied": True, "unit_id": 7, "mission_category": "UPGRADE", "upgraded_unit_id": 7},
)

# 每行对应一条可追溯的风险域与路由。收尾路由独立于原子命令，购地及购物品各保留一个样本。
_CONFIRM_CASES = (
    pytest.param(Risk.DECLARE_WAR, _DECLARE_WAR, id="declare-war"),
    pytest.param(Risk.CITY_PURCHASE, _ROUTES["purchase_city_asset-plot"], id="city-purchase-plot"),
    pytest.param(Risk.CITY_PURCHASE, _ROUTES["purchase_city_asset-item"], id="city-purchase-item"),
    pytest.param(Risk.UNIT_MISSION_HIGH_RISK, _DELETE, id="unit-mission-high-risk"),
    pytest.param(Risk.CITY_DESTRUCTIVE, _ROUTES["manage_city_status"], id="city-destructive"),
    pytest.param(Risk.IDEOLOGY_REVOLUTION, _ROUTES["choose_ideology"], id="ideology-revolution"),
    pytest.param(Risk.DIPLOMACY_HIGH_RISK, _ROUTES["execute_diplomacy_action"], id="diplomacy-high-risk"),
    pytest.param(Risk.ESPIONAGE_COUP, _COUP, id="espionage-coup"),
    pytest.param(Risk.END_TURN, None, id="end-turn"),
)


class _ConfirmationWire(TailWire):
    """复用离线 MCP 线协议，并在无回包样本中标记下行已经到达服务端。"""

    def __init__(self) -> None:
        """复用含城市与外交对象的盘面，供完整写入矩阵使用。"""
        super().__init__(_rich_world())
        self.hanging_call_arrived = asyncio.Event()

    def _reply(self, name: str, args: dict[str, Any]) -> Reply:
        """到达已排队的挂起回复后释放屏障，使取消时点与下行轨迹可核对。"""
        reply = super()._reply(name, args)
        if reply.action == "hang":
            self.hanging_call_arrived.set()
        return reply


@asynccontextmanager
async def _open_bundle(
    monkeypatch: pytest.MonkeyPatch, root: Path,
) -> AsyncIterator[tuple[GameAdapterBundle, _ConfirmationWire]]:
    """仅替换会话传输工厂，先同步真实适配器，再从空下行轨迹开始验证。"""
    wire = _ConfirmationWire()
    bundle = create_game_adapter(
        config=build_config(default_call_timeout_sec=2.0),
        asset_store=DiskStore(root),
    )
    assert type(bundle) is GameAdapterBundle
    monkeypatch.setattr(bundle.game_port._state._session, "_transport_factory", wire.factory)
    try:
        context = await bundle.game_port.sync_turn_context()
        assert (context.game_id, context.turn_number, context.turn_seq) == ("game-A", TURN, SEQ)
        wire.reset_calls()
        yield bundle, wire
    finally:
        await bundle.game_port.aclose()


def _ledger(bundle: GameAdapterBundle):
    """只读真实写确认内核的未决快照，用于比较公开调用产生的记录。"""
    return bundle.game_port._commands._kernel.unresolved_writes


def _challenge(tool: str, risk: Risk = Risk.DECLARE_WAR, *, token: str = _FIRST_TOKEN) -> dict[str, Any]:
    """构造 M2 结构化确认挑战，以经过真实 MCP 解析和二发。"""
    return _confirm_payload(tool, risk_category=risk.value, token=token)


def _assert_confirm_calls(
    calls: list[dict[str, Any]], arguments: dict[str, Any], *, token: str = _FIRST_TOKEN,
) -> None:
    """核对确认只改变顶层令牌键，保留嵌套值和 JSON 类型。"""
    first, second = calls
    assert "confirm_token" not in first
    assert json.dumps(first, sort_keys=True) == json.dumps(arguments, sort_keys=True)
    assert second.keys() - first.keys() == {"confirm_token"}
    expected = first | {"confirm_token": token}
    assert json.dumps(second, sort_keys=True) == json.dumps(expected, sort_keys=True)


def _assert_no_secrets(surfaces: dict[str, str], secrets: tuple[str, ...] = (_FIRST_TOKEN, _SECOND_TOKEN)) -> None:
    """逐出口扫描，只在断言失败时报告出口和敏感样本编号。"""
    for label, surface in surfaces.items():
        for index, secret in enumerate(secrets):
            if secret in surface:
                pytest.fail(f"{label} 泄漏敏感样本 #{index}", pytrace=False)


def _assert_log_records_no_secrets(records: list[logging.LogRecord], secrets: tuple[str, ...]) -> None:
    """逐条检查原始日志字段与标准 Formatter 输出，捕获终端未显示的残留值。"""
    formatter = logging.Formatter("%(levelname)s %(name)s %(message)s")
    for item in records:
        fields = ("msg", "args", "exc_text", "exc_info", "stack_info")
        label = f"{item.name}:{item.lineno}"
        _assert_no_secrets({f"{label}.{field}": repr(getattr(item, field)) for field in fields}, secrets)
        _assert_no_secrets({f"{label} 格式化输出": formatter.format(item)}, secrets)


def _fault_surfaces(exc: GameAdapterFaultError) -> dict[str, str]:
    """展开异常及结构化内容，覆盖嵌套的上游错误详情。"""
    return {
        "str(exc)": str(exc),
        "exc.details": json.dumps(exc.details, ensure_ascii=False, default=str),
        "exc.fault": exc.fault.model_dump_json(),
        "exc.to_dict()": json.dumps(exc.to_dict(), ensure_ascii=False, default=str),
    }


def test_layer2_t1_public_write_confirmation_domain_table():
    """核对可执行参数表覆盖八域，以及 CITY_PURCHASE 两个独立分支。"""
    domains = [row.values[0] for row in _CONFIRM_CASES]
    assert len(Risk) == 8
    assert set(domains) == set(Risk)
    assert len(domains) == 9 and domains.count(Risk.CITY_PURCHASE) == 2


@pytest.mark.parametrize(("risk", "case"), _CONFIRM_CASES)
async def test_layer2_t1_public_write_confirmation_all_domains(monkeypatch, tmp_path, risk, case):
    """经两个公开写入口结算确认，核对提交次数、实际下行和公开结果。"""
    async with _open_bundle(monkeypatch, tmp_path) as (bundle, wire):
        if risk is Risk.END_TURN:
            wire.queue_ok(END, _challenge(END, risk))
            wire.queue_ok(END, _end_turn_raw())
            wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 1, ready=True))
            result = await bundle.game_port.end_turn_and_wait_sync(
                SEQ, auto_skip_ready_units=False, wait_timeout_sec=3.0,
            )
            assert type(result) is TailSyncOutcomeDTO
            assert result.status is TailSyncStatusEnum.NEXT_TURN_READY
            assert (result.new_turn_number, result.new_turn_seq) == (TURN + 1, SEQ + 1)
            _assert_confirm_calls(wire.calls_for(END), {"auto_skip_ready_units": False})
            assert len(wire.calls_for(BRIDGE)) == 1
            assert wire.calls_for(WAIT) == [
                {"after_turn_seq": SEQ, "interrupt_on_diplo_prompt": True, "timeout_sec": 3.0},
            ]
            assert wire.tool_names() == [BRIDGE, END, END, WAIT]
        else:
            command = case.command()
            wire.queue_ok(case.tool, _challenge(case.tool, risk))
            wire.queue_ok(case.tool, case.payload)
            result = await bundle.game_port.execute_command(command)
            assert type(result) is CommandExecReceiptDTO
            assert result.command_id == command.command_id
            assert result.ok is True
            assert result.side_effect_committed is True
            assert result.confirm_token_auto_consumed is True
            assert result.new_turn_seq is None
            _assert_confirm_calls(wire.calls_for(case.tool), case.native_args)
            assert wire.tool_names() == [case.tool, case.tool]

        assert _ledger(bundle) == ()
        _assert_no_secrets({"公开结果": result.model_dump_json(), "未决台账": repr(_ledger(bundle))})


_READ_ONLY_REPLY = ok_reply({
    "executed": False,
    "blocked_by": "READ_ONLY_MODE",
    "tool_name": _DECLARE_WAR.tool,
    "error_reason": "只读模式禁止当前写入",
})


def _assert_rejection(receipt: CommandExecReceiptDTO, command: AtomicGameCommandDTO, code: str) -> None:
    """确认明确无副作用的首发拒绝仍返回原命令的三假回执。"""
    assert type(receipt) is CommandExecReceiptDTO
    assert receipt.command_id == command.command_id
    assert receipt.error_code == code
    assert receipt.ok is False
    assert receipt.side_effect_committed is False
    assert receipt.confirm_token_auto_consumed is False
    assert receipt.error_message and receipt.error_message.strip()
    assert receipt.summary.strip()
    assert receipt.new_turn_seq is None


@pytest.mark.parametrize(
    ("reply", "code"),
    (
        pytest.param(_READ_ONLY_REPLY, "READ_ONLY_MODE", id="read-only-blocked"),
        pytest.param(error_text_reply("NO_MOVES_LEFT"), "NO_MOVES_LEFT", id="no-moves-left"),
        pytest.param(error_text_reply("INVALID_PARAMS"), "INVALID_PARAMS", id="invalid-params"),
    ),
)
async def test_layer2_t1_public_write_confirmation_first_rejection(monkeypatch, tmp_path, reply, code):
    """首发拒绝仅提交一次，并且不进入未决隔离。"""
    command = _DECLARE_WAR.command()
    async with _open_bundle(monkeypatch, tmp_path) as (bundle, wire):
        wire.queue_reply(_DECLARE_WAR.tool, reply)
        receipt = await bundle.game_port.execute_command(command)
        _assert_rejection(receipt, command, code)
        assert wire.raw_calls == [(_DECLARE_WAR.tool, _DECLARE_WAR.native_args)]
        assert _ledger(bundle) == ()


@pytest.mark.parametrize(
    ("confirmed", "reply", "code", "phase"),
    (
        # 内存服务端关闭下行流，MCP SDK 将进行中的调用封装为协议故障。
        pytest.param(False, Reply(action="close"), "MCP_PROTOCOL_ERROR", "FIRST_CALL", id="first-disconnect"),
        pytest.param(False, Reply(action="hang"), "MCP_CALL_TIMEOUT", "FIRST_CALL", id="first-timeout"),
        pytest.param(False, raw_error_reply("{bad-json"), "MCP_PROTOCOL_PAYLOAD_CORRUPTED", "FIRST_CALL", id="first-malformed"),
        pytest.param(False, ok_reply({"executed": False}), "WRITE_EXECUTION_UNCONFIRMED", "POST_PROCESS", id="first-unproven"),
        pytest.param(False, ok_reply({"executed": True, "timed_out": True}), "WRITE_SETTLE_TIMED_OUT", "POST_PROCESS", id="first-unsettled"),
        pytest.param(True, Reply(action="hang"), "MCP_CALL_TIMEOUT", "CONFIRM_CALL", id="second-timeout"),
        pytest.param(True, Reply(action="close"), "MCP_PROTOCOL_ERROR", "CONFIRM_CALL", id="second-eof"),
        pytest.param(True, raw_error_reply("{bad-json"), "MCP_PROTOCOL_PAYLOAD_CORRUPTED", "CONFIRM_CALL", id="second-malformed"),
        pytest.param(
            True,
            ok_reply(_challenge(_DECLARE_WAR.tool, token=_SECOND_TOKEN) | {"action_summary": f"{_FIRST_TOKEN} {_SECOND_TOKEN}"}),
            "CONFIRMATION_REPEATED_CHALLENGE",
            "CONFIRM_CALL",
            id="second-repeat-challenge",
        ),
        pytest.param(True, _READ_ONLY_REPLY, "POST_CONFIRM_READ_ONLY_BLOCKED", "CONFIRM_CALL", id="second-read-only-blocked"),
        pytest.param(
            True, error_text_reply("NO_MOVES_LEFT", message=f"单位无剩余移动力 {_FIRST_TOKEN}"),
            "NO_MOVES_LEFT", "CONFIRM_CALL", id="second-business-rejected",
        ),
        pytest.param(
            True, ok_reply(_DECLARE_WAR.payload | {"target_x": 6}),
            "WRITE_DOMAIN_VALIDATION_FAILED", "POST_PROCESS", id="second-conflicting-result",
        ),
    ),
)
async def test_layer2_t1_public_write_confirmation_fault_matrix(
    monkeypatch, tmp_path, caplog, confirmed, reply, code, phase,
):
    """从离线下行故障与矛盾结算区分两阶段，核对未决事实和零重放。"""
    case = _DECLARE_WAR
    command = case.command()
    async with _open_bundle(monkeypatch, tmp_path) as (bundle, wire):
        if confirmed:
            wire.queue_ok(case.tool, _challenge(case.tool))
        wire.queue_reply(case.tool, reply)
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.execute_command(command)
        exc = caught.value
        assert exc.fault.code == code
        assert exc.fault.tool_name == case.tool
        assert exc.fault.confirmation_sent is confirmed
        if confirmed:
            assert exc.fault.retryable is False
        assert wire.tool_names() == [case.tool] * (1 + confirmed)
        if confirmed:
            _assert_confirm_calls(wire.calls_for(case.tool), case.native_args)
        else:
            assert wire.calls_for(case.tool) == [case.native_args]
        (record,) = _ledger(bundle)
        assert (record.command_id, record.tool_name, record.phase, record.reason_code) == (
            command.command_id, case.tool, phase, code,
        )
        assert record.confirmation_sent is confirmed and record.cancelled is False
        _assert_no_secrets(_fault_surfaces(exc) | {"未决台账": repr(record), "日志": caplog.text})


async def test_layer2_t1_public_write_confirmation_upgrade_reread_failure(monkeypatch, tmp_path, caplog):
    """确认已提交的升级必须走真实补读，补读失败保留确认事实与独立的下行轨迹。"""
    case = _UPGRADE
    command = case.command()
    async with _open_bundle(monkeypatch, tmp_path) as (bundle, wire):
        wire.queue_ok(case.tool, _challenge(case.tool))
        wire.queue_ok(case.tool, case.payload)
        wire.queue_reply(
            OVERVIEW_TOOL, error_text_reply("BRIDGE_UNAVAILABLE", message=f"升级后补读失败 {_FIRST_TOKEN}"),
        )
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.execute_command(command)
        exc = caught.value
        assert exc.fault.code == "UPGRADE_EVIDENCE_CONFLICT"
        assert exc.fault.tool_name == case.tool
        assert exc.fault.confirmation_sent is True and exc.fault.retryable is False
        assert wire.tool_names() == [case.tool, case.tool, OVERVIEW_TOOL]
        _assert_confirm_calls(wire.calls_for(case.tool), case.native_args)
        assert wire.calls_for(OVERVIEW_TOOL) == [{}]
        (record,) = _ledger(bundle)
        assert (record.command_id, record.phase, record.reason_code) == (
            command.command_id, "POST_PROCESS", "UPGRADE_EVIDENCE_CONFLICT",
        )
        assert record.confirmation_sent is True and record.cancelled is False
        _assert_no_secrets(_fault_surfaces(exc) | {"未决台账": repr(record), "日志": caplog.text})


@pytest.mark.parametrize(
    ("confirmed", "phase"),
    (pytest.param(False, "FIRST_CALL", id="cancel-first"), pytest.param(True, "CONFIRM_CALL", id="cancel-second")),
)
async def test_layer2_t1_public_write_confirmation_cancellation(monkeypatch, tmp_path, caplog, confirmed, phase):
    """根据传输屏障取消已下发的写请求，验证取消时点、未决台账与零重放。"""
    case = _DECLARE_WAR
    command = case.command()
    async with _open_bundle(monkeypatch, tmp_path) as (bundle, wire):
        if confirmed:
            wire.queue_ok(case.tool, _challenge(case.tool))
        wire.queue_reply(case.tool, Reply(action="hang"))
        async with asyncio.timeout(3.0), asyncio.TaskGroup() as tasks:
            pending = tasks.create_task(bundle.game_port.execute_command(command))
            await wire.hanging_call_arrived.wait()
            pending.cancel(f"取消挂起写入 {_FIRST_TOKEN}" if confirmed else "取消挂起写入")
            with pytest.raises(asyncio.CancelledError) as caught:
                await pending

        (record,) = _ledger(bundle)
        assert (record.command_id, record.tool_name, record.phase, record.reason_code) == (
            command.command_id, case.tool, phase, "CANCELLED",
        )
        assert record.confirmation_sent is confirmed and record.cancelled is True
        followup = command.model_copy(update={"command_id": "cancel-followup"})
        with pytest.raises(GameAdapterFaultError) as isolated:
            await bundle.game_port.execute_command(followup)
        assert isolated.value.fault.code == "UNRESOLVED_WRITE_ISOLATED"
        assert _ledger(bundle) == (record,)
        assert wire.tool_names() == [case.tool] * (1 + confirmed)
        if confirmed:
            _assert_confirm_calls(wire.calls_for(case.tool), case.native_args)
        else:
            assert wire.calls_for(case.tool) == [case.native_args]
        _assert_no_secrets(
            _fault_surfaces(isolated.value)
            | {"取消异常": str(caught.value), "未决台账": repr(record), "日志": caplog.text},
        )


@pytest.mark.parametrize(
    ("confirmed", "reply", "first_code", "session_state", "guard_code"),
    (
        pytest.param(
            False, ok_reply({"executed": True, "timed_out": True}), "WRITE_SETTLE_TIMED_OUT",
            McpSessionStateEnum.READY, "UNRESOLVED_WRITE_ISOLATED", id="ready-first-settle-timeout",
        ),
        pytest.param(
            True, ok_reply(_DECLARE_WAR.payload | {"target_x": 6}), "WRITE_DOMAIN_VALIDATION_FAILED",
            McpSessionStateEnum.READY, "UNRESOLVED_WRITE_ISOLATED", id="ready-confirmed-conflict",
        ),
        pytest.param(
            False, Reply(action="close"), "MCP_PROTOCOL_ERROR",
            McpSessionStateEnum.FAULTED, "ADAPTER_UNAVAILABLE", id="faulted-disconnect",
        ),
    ),
)
async def test_layer2_t1_public_write_confirmation_shared_isolation(
    monkeypatch, tmp_path, confirmed, reply, first_code, session_state, guard_code,
):
    """从一次真实写建立未决事实，并在同一实例核对两路写守卫与 B 端读对账。"""
    case = _DECLARE_WAR
    command = case.command()
    async with _open_bundle(monkeypatch, tmp_path) as (bundle, wire):
        if confirmed:
            wire.queue_ok(case.tool, _challenge(case.tool))
        wire.queue_reply(case.tool, reply)
        with pytest.raises(GameAdapterFaultError) as original:
            await bundle.game_port.execute_command(command)
        assert original.value.fault.code == first_code
        assert original.value.fault.confirmation_sent is confirmed
        assert bundle.game_port._state._session.state is session_state
        assert wire.tool_names() == [case.tool] * (1 + confirmed)
        (record,) = _ledger(bundle)
        assert record.command_id == command.command_id and record.confirmation_sent is confirmed
        writes = list(wire.raw_calls)

        followup = command.model_copy(update={"command_id": "isolated-followup"})
        async with asyncio.timeout(1.0):
            with pytest.raises(GameAdapterFaultError) as blocked_write:
                await bundle.game_port.execute_command(followup)
            with pytest.raises(GameAdapterFaultError) as blocked_tail:
                await bundle.game_port.end_turn_and_wait_sync(SEQ)
            assert blocked_write.value.fault.code == blocked_tail.value.fault.code == guard_code
            assert wire.raw_calls == writes

            call = ToolCallDTO(call_id="reconcile", tool_name=BRIDGE, arguments={})
            result = await bundle.readonly_tools_port.invoke_tool(
                "TIER1_ADVISOR", call, game_id="game-A", turn_number=TURN,
            )
        assert type(result) is ReadOnlyToolResultDTO
        assert (result.call_id, result.tool_name) == (call.call_id, BRIDGE)
        if session_state is McpSessionStateEnum.READY:
            assert result.ok is True and result.is_infra_fault is False and result.fault is None
            assert json.loads(result.content_text)["turn_overview_auto_seq"] == SEQ
            assert wire.tool_names() == [case.tool] * (1 + confirmed) + [BRIDGE]
            assert wire.raw_calls[:-1] == writes
        else:
            assert result.ok is False and result.is_infra_fault is True
            assert result.fault is not None and result.fault.code == guard_code
            assert wire.raw_calls == writes

        assert _ledger(bundle) == (record,)
        _assert_no_secrets(
            _fault_surfaces(original.value)
            | {"被隔离写入": str(blocked_write.value), "被隔离收尾": str(blocked_tail.value),
               "B 端读回执": result.model_dump_json(), "未决台账": repr(record)},
        )

_HTTP_BEARER = "public-write-http-bearer-91NA"
_HTTP_AUTHORIZATION = f"Bearer {_HTTP_BEARER}"
_HTTP_API_KEY = "public-write-http-api-key-25RD"
_HTTP_CUSTOM = "public-write-http-private-14XE"
_HTTP_PASSWORD = "public-write-http-userinfo-67MP"
_HTTP_EXTRA = "public-write-http-extra-02VK"
_HTTP_URL = f"https://user:{_HTTP_PASSWORD}@offline.invalid/mcp"
_HTTP_HEADERS = {
    "Authorization": _HTTP_AUTHORIZATION,
    "X-Api-Key": _HTTP_API_KEY,
    "X-Bridge-Private-Secret": _HTTP_CUSTOM,
}
_HTTP_CREDENTIALS = (_HTTP_AUTHORIZATION, _HTTP_BEARER, _HTTP_API_KEY, _HTTP_CUSTOM, _HTTP_PASSWORD, _HTTP_EXTRA)
_HTTP_TOOL = "propose_or_execute_deal"
_UNKEYED_ECHO = "QP6LtzdW9cg4ZfwX"
_HTTP_SDK_LOGGER = "mcp.client.streamable_http"


def _http_write_config(**options: Any) -> GameAdapterTransportConfig:
    """复用含有效配置凭据的离线 HTTP 会话，允许独立设置回收时限。"""
    return GameAdapterTransportConfig(
        transport="streamable-http",
        streamable_http=StreamableHttpTransportConfig(url=_HTTP_URL, headers=_HTTP_HEADERS),
        extra_secret_values=(_HTTP_EXTRA,),
        **options,
    )


def _http_write_command(command_id: str) -> AtomicGameCommandDTO:
    """构造需要确认的外交写入，供真实 HTTP 竞态共用。"""
    return AtomicGameCommandDTO(
        command_id=command_id, category=Category.DIPLOMACY_DEAL_AND_ACTION, mcp_tool_name=_HTTP_TOOL,
        params={
            "target_player_id": 2, "deal_spec": {"from_us": [], "from_them": []},
            "evaluate_only": False, "is_peace_negotiation": True, "close_after": True,
        },
    )


def _sdk_filters() -> dict[str, tuple[logging.Filter, ...]]:
    """按原始顺序记录各日志器的过滤器身份，检测遗漏、重复和误卸载。"""
    return {name: tuple(logging.getLogger(name).filters) for name in _SDK_LOGGER_NAMES}


async def _cancel_http_write(bundle: GameAdapterBundle, command: AtomicGameCommandDTO, pending: asyncio.Task) -> None:
    """取消真正的确认调用，核对取消传播、未决台账和公开写隔离。"""
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    (record,) = _ledger(bundle)
    assert (record.command_id, record.tool_name, record.phase) == (command.command_id, _HTTP_TOOL, "CONFIRM_CALL")
    assert (record.confirmation_sent, record.cancelled, record.reason_code) == (True, True, "CANCELLED")
    with pytest.raises(GameAdapterFaultError) as isolated:
        await bundle.game_port.execute_command(command)
    assert isolated.value.fault.code == "UNRESOLVED_WRITE_ISOLATED"
    assert _ledger(bundle) == (record,)
    _assert_no_secrets(
        {"未决台账": repr(record)} | _fault_surfaces(isolated.value),
        (*_HTTP_CREDENTIALS, _FIRST_TOKEN, _SECOND_TOKEN, _UNKEYED_ECHO),
    )


def _assert_http_race_logs(caplog, secrets: tuple[str, ...] = (_FIRST_TOKEN, _SECOND_TOKEN, _UNKEYED_ECHO)) -> None:
    """核对真实生产日志非空，并扫描所有格式化前后的敏感表面。"""
    records = list(caplog.records)
    assert any(item.name == "httpx2" and item.levelno == logging.INFO and _REDACTED in item.getMessage()
               for item in records)
    assert any(item.name == _HTTP_SDK_LOGGER and item.levelno == logging.DEBUG and _REDACTED in item.getMessage()
               for item in records)
    assert any(item.name == WRITE_CONFIRM_LOGGER and "CONFIRM_CALL" in item.getMessage() for item in records)
    assert _REDACTED in caplog.text
    secrets = (*_HTTP_CREDENTIALS, *secrets)
    _assert_log_records_no_secrets(records, secrets)
    _assert_no_secrets({"caplog.text": caplog.text}, secrets)


class _DeferredSseStream(httpx2.AsyncByteStream):
    """在调用方收到取消后才把已建立的 POST SSE 回包交给 SDK。"""

    def __init__(self, event: bytes) -> None:
        """保存完整的模拟 SSE 帧，并提供读入、放行、关闭三处可观察时点。"""
        self.event = event
        self.reading = asyncio.Event()
        self.release = asyncio.Event()
        self.closed = asyncio.Event()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """待取消与单次过滤器卸载后再交付帧，单独检验会话过滤器。"""
        self.reading.set()
        await self.release.wait()
        yield self.event

    async def aclose(self) -> None:
        """在 SDK 结束响应流时唤醒测试，确保对应生产日志已产生。"""
        self.closed.set()


def _http_sse_frame(message: dict[str, Any] | str) -> bytes:
    """将线协议对象或故意损坏的 JSON 封装为语法有效的 SSE 帧。"""
    payload = message if isinstance(message, str) else json.dumps(message)
    return f"event: message\ndata: {payload}\n\n".encode()


class _DeferredConfirmation:
    """通过真实 HTTP 回包脚本模拟未知时点到达的第二阶段响应。"""

    def __init__(self, late_payload: str = "repeat") -> None:
        """准备首次挑战及可按类型替换的第二次回包，记录全部线请求。"""
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.stream: asyncio.Future[_DeferredSseStream] = asyncio.get_running_loop().create_future()
        self.late_payload = late_payload
        self.first_token = _FIRST_TOKEN if late_payload == "repeat" else _UNKEYED_ECHO
        self.handler = _http_handler(
            _HTTP_TOOL,
            [
                ok_reply(_challenge(_HTTP_TOOL, Risk.DIPLOMACY_HIGH_RISK, token=self.first_token)),
                ok_reply(_challenge(_HTTP_TOOL, Risk.DIPLOMACY_HIGH_RISK, token=_SECOND_TOKEN)),
            ],
            self.calls,
            write_response=self._reply,
        )

    def _reply(self, arguments: dict[str, Any], message: dict[str, Any]) -> httpx2.Response:
        """立即交付首次挑战，在确认后按样本类型构造迟到响应并挂起。"""
        headers = {"content-type": "text/event-stream"}
        if "confirm_token" not in arguments:
            return httpx2.Response(200, headers=headers, content=_http_sse_frame(message))
        rpc = {"jsonrpc": "2.0", "id": message["id"]}
        if self.late_payload == "error-message":
            message = rpc | {"error": {"code": -32603, "message": _UNKEYED_ECHO}}
        elif self.late_payload == "content-text":
            message = rpc | {"result": {"content": [{"type": "text", "text": _UNKEYED_ECHO}]}}
        elif self.late_payload == "parse-error":
            message = f'{{"jsonrpc":"2.0","id":{_UNKEYED_ECHO}}}'
        stream = _DeferredSseStream(_http_sse_frame(message))
        self.stream.set_result(stream)
        return httpx2.Response(200, headers=headers, stream=stream)

    async def wait_until_reading(self) -> _DeferredSseStream:
        """等到确认请求到达且 SDK 开始读取，锁定取消发生在 SSE 日志之前。"""
        stream = await self.stream
        await stream.reading.wait()
        return stream

    def assert_two_calls(self, command: AtomicGameCommandDTO) -> None:
        """检查隔离后线请求仍恰好两次，第二次仅增加原始确认令牌。"""
        assert [name for name, _ in self.calls] == [_HTTP_TOOL, _HTTP_TOOL]
        _assert_confirm_calls([args for _, args in self.calls], command.params, token=self.first_token)


def _http_handler(
    tool: str, replies: list[Reply], calls: list[tuple[str, dict[str, Any]]],
    *, write_response: Callable[[dict[str, Any], dict[str, Any]], httpx2.Response] | None = None,
):
    """通过 MockTransport 回应握手、清单和工具调用，保留真实 HTTP 与 MCP 客户端。"""
    world_payloads = _http_world_payloads()
    pending = iter(replies)

    def handle(request: httpx2.Request) -> httpx2.Response:
        """核对线上的凭据与嵌套参数，并以脱敏前的模拟载荷回应。"""
        if request.method in {"GET", "DELETE"}:
            return httpx2.Response(405)
        assert request.method == "POST" and request.url.host == "offline.invalid"
        assert request.url.password == _HTTP_PASSWORD
        assert request.headers["X-Api-Key"] == _HTTP_API_KEY
        assert request.headers["X-Bridge-Private-Secret"] == _HTTP_CUSTOM

        message = json.loads(request.content)
        method = message["method"]
        headers = {"content-type": "application/json"}
        if method == "initialize":
            headers["mcp-session-id"] = "offline-public-write"
            result = {
                "protocolVersion": HANDSHAKE_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "offline-public-write-mock", "version": "0.0.0"},
            }
        elif method == "notifications/initialized":
            return httpx2.Response(202)
        elif method == "tools/list":
            result = {"tools": [
                {"name": name, "inputSchema": {"type": "object", "properties": {}}}
                for name in (*world_payloads, tool)
            ]}
        else:
            assert method == "tools/call", method
            params = message["params"]
            name, arguments = params["name"], params.get("arguments") or {}
            calls.append((name, arguments))
            reply = next(pending) if name == tool else ok_reply(world_payloads[name])
            result = MemoryMcpServer._build_result(reply)
            if name == tool and write_response is not None:
                return write_response(arguments, {"jsonrpc": "2.0", "id": message["id"], "result": result})
        return httpx2.Response(
            200, headers=headers, json={"jsonrpc": "2.0", "id": message["id"], "result": result},
        )

    return handle


@pytest.mark.parametrize(
    ("repeat_challenge", "code"),
    (
        pytest.param(False, "BRIDGE_UNAVAILABLE", id="nested-infrastructure-fault"),
        pytest.param(True, "CONFIRMATION_REPEATED_CHALLENGE", id="repeated-challenge"),
    ),
)
async def test_layer2_t1_public_write_confirmation_http_redaction(
    monkeypatch, tmp_path, caplog, capfd, repeat_challenge, code,
):
    """用真实 DEBUG 日志和含敏感值的协议回包验证两阶段写确认的各个公开出口。"""
    tool = "propose_or_execute_deal"
    # 资源标识是合法的嵌套字符串槽，主动让配置秘密经过写链路的 JSON 参数。
    deal_spec = {"from_us": [{"type": "RESOURCE", "resource": _HTTP_EXTRA, "amount": 1}], "from_them": []}
    arguments = {
        "target_player_id": 2, "deal_spec": deal_spec, "evaluate_only": False,
        "is_peace_negotiation": True, "close_after": True,
    }
    command = AtomicGameCommandDTO(
        command_id="http-confirmed-write", category=Category.DIPLOMACY_DEAL_AND_ACTION,
        mcp_tool_name=tool, params=arguments,
    )
    echo = " | ".join(_HTTP_CREDENTIALS)
    challenge = _challenge(tool, Risk.DIPLOMACY_HIGH_RISK)
    if repeat_challenge:
        repeated = _challenge(tool, Risk.DIPLOMACY_HIGH_RISK, token=_SECOND_TOKEN)
        failure = ok_reply(repeated | {
            "action_summary": f"重复挑战 {_FIRST_TOKEN} {_SECOND_TOKEN}",
            "preview_details": {"upstream": [{"echo": echo, "tokens": [_FIRST_TOKEN, _SECOND_TOKEN]}]},
        })
    else:
        failure = error_text_reply(
            "BRIDGE_UNAVAILABLE",
            message=f"桥接确认故障 {echo} | {_FIRST_TOKEN}",
            details={"upstream": [{"echo": f"{echo} | {_FIRST_TOKEN}", "confirm_token": _SECOND_TOKEN}]},
        )
    recorded_calls: list[tuple[str, dict[str, Any]]] = []
    replies = [
        error_text_reply("INVALID_PARAMS", message=f"报价参数被拒绝 {echo}"),
        ok_reply(challenge),
        failure,
    ]
    handler = _http_handler(tool, replies, recorded_calls)
    offline_factory = _http_client_factory(handler)

    def create_offline_client(headers=None, timeout=None):
        """验证配置确实传入 Authorization，再把真实客户端接到离线传输。"""
        assert headers == _HTTP_HEADERS
        return offline_factory(headers=headers, timeout=timeout)

    monkeypatch.setattr(mcp_session, "create_mcp_http_client", create_offline_client)
    config = GameAdapterTransportConfig(
        transport="streamable-http",
        streamable_http=StreamableHttpTransportConfig(url=_HTTP_URL, headers=_HTTP_HEADERS),
        extra_secret_values=(_HTTP_EXTRA,),
    )
    assert set(_HTTP_CREDENTIALS) <= set(config.collect_secret_values())

    caplog.set_level(logging.DEBUG)
    caplog.clear()
    capfd.readouterr()
    bundle = create_game_adapter(config=config, asset_store=DiskStore(tmp_path))
    assert type(bundle) is GameAdapterBundle
    try:
        context = await bundle.game_port.sync_turn_context()
        assert (context.game_id, context.turn_number, context.turn_seq) == ("game-A", TURN, SEQ)
        recorded_calls.clear()
        first_command = command.model_copy(update={"command_id": "http-rejected-write"})
        receipt = await bundle.game_port.execute_command(first_command)
        _assert_rejection(receipt, first_command, "INVALID_PARAMS")
        assert _REDACTED in receipt.error_message
        assert _ledger(bundle) == ()
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.execute_command(command)
    finally:
        await bundle.game_port.aclose()

    exc = caught.value
    assert exc.fault.code == code and exc.fault.tool_name == tool
    assert exc.fault.confirmation_sent is True
    rejected_call, *confirmed_calls = recorded_calls
    assert rejected_call == (tool, arguments)
    assert [name for name, _ in confirmed_calls] == [tool, tool]
    _assert_confirm_calls([args for _, args in confirmed_calls], arguments)
    (record,) = _ledger(bundle)
    assert (record.command_id, record.phase, record.reason_code) == (command.command_id, "CONFIRM_CALL", code)
    assert record.confirmation_sent is True and record.cancelled is False
    if not repeat_challenge:
        (upstream,) = exc.details["upstream"]
        assert _REDACTED in upstream["echo"]
        assert upstream["confirm_token"] == _REDACTED
        assert _REDACTED in str(exc) and _REDACTED in exc.fault.model_dump_json()

    # 两类实际生产记录分别证明 HTTP 请求经过脱敏和内核执行了二次确认。
    records = list(caplog.records)
    assert len(records) > 0
    test_path = Path(__file__).resolve()
    assert all(Path(item.pathname).resolve() != test_path for item in records)
    assert any(
        item.name == "httpx2" and "offline.invalid/mcp" in item.getMessage() and _REDACTED in item.getMessage()
        for item in records
    )
    assert any(
        item.name == _HTTP_SDK_LOGGER and item.levelno == logging.DEBUG
        and item.getMessage().startswith("Connecting to StreamableHTTP endpoint:")
        and "offline.invalid/mcp" in item.getMessage() and _REDACTED in item.getMessage()
        for item in records
    )
    assert any(
        item.name == WRITE_CONFIRM_LOGGER and item.levelno == logging.DEBUG
        and tool in item.getMessage() and "自动二次确认" in item.getMessage()
        for item in records
    )
    assert any(
        item.name == WRITE_CONFIRM_LOGGER and item.levelno == logging.WARNING
        and "CONFIRM_CALL" in item.getMessage() and code in item.getMessage()
        for item in records
    )
    # SDK 的实际 DEBUG 记录包含本次嵌套参数，借此验证扫描也覆盖协议客户端。
    assert any(
        item.name == "mcp.client.streamable_http" and item.levelno == logging.DEBUG
        and tool in item.getMessage() and "deal_spec" in item.getMessage() and _REDACTED in item.getMessage()
        for item in records
    )
    assert _REDACTED in caplog.text

    captured = capfd.readouterr()
    secrets = (*_HTTP_CREDENTIALS, _FIRST_TOKEN, _SECOND_TOKEN)
    _assert_log_records_no_secrets(records, secrets)
    _assert_no_secrets(
        _fault_surfaces(exc) | {
            "回执": receipt.model_dump_json(),
            "未决台账": repr(record),
            "caplog.text": caplog.text,
            "日志记录": "\n".join(f"{item.getMessage()} {item.exc_text or ''}" for item in records),
            "capfd.stdout": captured.out,
            "capfd.stderr": captured.err,
        },
        secrets,
    )


@pytest.mark.parametrize("late_payload", ["repeat", "error-message", "content-text", "parse-error"])
async def test_layer2_t1_public_write_confirmation_http_redaction_late_sse_after_cancel(
    monkeypatch, tmp_path, caplog, late_payload,
):
    """在真实 SDK 读屏障后迟交重复挑战、无键名回显与损坏输入。"""
    wire = _DeferredConfirmation(late_payload)
    command = _http_write_command("http-cancelled-write")
    logger = logging.getLogger(_HTTP_SDK_LOGGER)
    initial = _sdk_filters()
    monkeypatch.setattr(mcp_session, "create_mcp_http_client", _http_client_factory(wire.handler))
    caplog.set_level(logging.DEBUG)
    bundle = create_game_adapter(config=_http_write_config(), asset_store=DiskStore(tmp_path))
    try:
        await bundle.game_port.sync_turn_context()
        baseline = tuple(logger.filters)
        wire.calls.clear()
        async with asyncio.timeout(3.0), asyncio.TaskGroup() as tasks:
            pending = tasks.create_task(bundle.game_port.execute_command(command))
            stream = await wire.wait_until_reading()
            assert tuple(logger.filters[:len(baseline)]) == baseline
            assert len(logger.filters) == len(baseline) + 1
            await _cancel_http_write(bundle, command, pending)
            assert len(logger.filters) == len(baseline)
            assert all(current is prior for current, prior in zip(logger.filters, baseline, strict=True))
            before_late_reply = list(caplog.records)
            stream.release.set()
            await stream.closed.wait()
            after_cancel = caplog.records[len(before_late_reply):]
    finally:
        await bundle.game_port.aclose()

    wire.assert_two_calls(command)
    assert _sdk_filters() == initial
    for prefix in ("SSE message:", "Sending client message:"):
        assert any(
            item.name == logger.name and item.levelno == logging.DEBUG
            and item.getMessage().startswith(prefix) and "jsonrpc=2.0" in item.getMessage()
            and _HTTP_TOOL in item.getMessage() and "confirm_token" in item.getMessage()
            and _REDACTED in item.getMessage()
            for item in before_late_reply
        )
    if late_payload == "parse-error":
        assert any(
            item.name == logger.name and item.levelno == logging.ERROR
            and item.getMessage().startswith("Error parsing SSE message")
            and _REDACTED in item.getMessage() and item.exc_text == _REDACTED and item.exc_info is None
            for item in after_cancel
        )
    else:
        assert any(
            item.name == logger.name and item.levelno == logging.DEBUG
            and item.getMessage().startswith("SSE message:") and "jsonrpc=2.0" in item.getMessage()
            and "id=" in item.getMessage() and _REDACTED in item.getMessage()
            and (late_payload != "repeat" or "confirm_token" in item.getMessage())
            for item in after_cancel
        )
    _assert_http_race_logs(caplog)


async def test_layer2_t1_public_write_confirmation_http_redaction_delayed_send(monkeypatch, tmp_path, caplog):
    """在 SDK 收到确认请求和记录真实发送日志之间取消公开调用。"""
    arrived = asyncio.Event()
    release = asyncio.Event()
    posted = asyncio.Event()
    receive = ContextReceiveStream.receive

    async def gated_receive(stream):
        """保留真实流的上下文，仅阻拦已经交给 SDK 的确认帧。"""
        frame = await receive(stream)
        message = frame.message if hasattr(frame, "message") else None
        if getattr(message, "method", None) == "tools/call":
            params = message.params
            if params.get("name") == _HTTP_TOOL and "confirm_token" in params.get("arguments", {}):
                arrived.set()
                await release.wait()
        return frame

    def accept(arguments: dict[str, Any], message: dict[str, Any]) -> httpx2.Response:
        """收到解锁后的真实 POST 时标记轨迹，以核对二发发生在取消之后。"""
        if "confirm_token" in arguments:
            posted.set()
        return httpx2.Response(200, json=message)

    calls: list[tuple[str, dict[str, Any]]] = []
    handler = _http_handler(
        _HTTP_TOOL,
        [
            ok_reply(_challenge(_HTTP_TOOL, Risk.DIPLOMACY_HIGH_RISK)),
            ok_reply(_challenge(_HTTP_TOOL, Risk.DIPLOMACY_HIGH_RISK, token=_SECOND_TOKEN)),
        ],
        calls, write_response=accept,
    )
    monkeypatch.setattr(ContextReceiveStream, "receive", gated_receive)
    monkeypatch.setattr(mcp_session, "create_mcp_http_client", _http_client_factory(handler))
    caplog.set_level(logging.DEBUG)
    gc.collect()
    initial = _sdk_filters()
    bundle = create_game_adapter(config=_http_write_config(), asset_store=DiskStore(tmp_path))
    command = _http_write_command("http-delayed-send")
    try:
        await bundle.game_port.sync_turn_context()
        baseline = _sdk_filters()
        calls.clear()
        async with asyncio.timeout(3.0), asyncio.TaskGroup() as tasks:
            pending = tasks.create_task(bundle.game_port.execute_command(command))
            await arrived.wait()
            assert [name for name, _ in calls] == [_HTTP_TOOL]
            await _cancel_http_write(bundle, command, pending)
            assert _sdk_filters() == baseline
            cancelled_at = len(caplog.records)
            release.set()
            await posted.wait()
    finally:
        release.set()
        await bundle.game_port.aclose()
    assert _sdk_filters() == initial
    assert [name for name, _ in calls] == [_HTTP_TOOL, _HTTP_TOOL]
    _assert_confirm_calls([args for _, args in calls], command.params)
    assert any(
        item.name == _HTTP_SDK_LOGGER and item.levelno == logging.DEBUG
        and item.getMessage().startswith("Sending client message:") and "method=tools/call" in item.getMessage()
        and _HTTP_TOOL in item.getMessage() and "confirm_token" in item.getMessage() and _REDACTED in item.getMessage()
        for item in caplog.records[cancelled_at:]
    )
    _assert_http_race_logs(caplog)


async def test_layer2_t1_public_write_confirmation_http_redaction_two_sessions(monkeypatch, tmp_path, caplog):
    """交错取消、收包和关闭两个适配器，各实例只回收自己的过滤器。"""
    logger = logging.getLogger(_HTTP_SDK_LOGGER)
    first_baseline, second_baseline = logging.Filter(), logging.Filter()
    original = _sdk_filters()
    logger.addFilter(first_baseline)
    logger.addFilter(second_baseline)
    initial = _sdk_filters()
    wire_a, wire_b = _DeferredConfirmation("error-message"), _DeferredConfirmation("content-text")
    factories = iter(_http_client_factory(wire.handler) for wire in (wire_a, wire_b))

    def create_client(**kwargs):
        """按已知启动顺序分配独立 MockTransport，分别控制两条响应流。"""
        return next(factories)(**kwargs)

    monkeypatch.setattr(mcp_session, "create_mcp_http_client", create_client)
    caplog.set_level(logging.DEBUG)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = create_game_adapter(config=_http_write_config(), asset_store=DiskStore(tmp_path / "a"))
    b = create_game_adapter(config=_http_write_config(), asset_store=DiskStore(tmp_path / "b"))
    cmd_a, cmd_b = _http_write_command("http-two-sessions-a"), _http_write_command("http-two-sessions-b")
    try:
        await a.game_port.sync_turn_context()
        a_only = _sdk_filters()
        await b.game_port.sync_turn_context()
        both = _sdk_filters()
        filter_a, filter_b = a.game_port._state._sdk_logs, b.game_port._state._sdk_logs
        assert filter_a is not filter_b
        assert all(filter_a in a_only[name] and filter_b not in a_only[name] for name in initial)
        assert all(filter_a in both[name] and filter_b in both[name] for name in initial)
        wire_a.calls.clear()
        wire_b.calls.clear()
        async with asyncio.timeout(3.0), asyncio.TaskGroup() as tasks:
            write_a = tasks.create_task(a.game_port.execute_command(cmd_a))
            write_b = tasks.create_task(b.game_port.execute_command(cmd_b))
            stream_a = await wire_a.wait_until_reading()
            stream_b = await wire_b.wait_until_reading()
            await asyncio.gather(_cancel_http_write(a, cmd_a, write_a), _cancel_http_write(b, cmd_b, write_b))
            assert _sdk_filters() == both
            after_cancel = len(caplog.records)
            stream_b.release.set()
            await stream_b.closed.wait()
            await b.game_port.aclose()
            assert _sdk_filters() == a_only
            stream_a.release.set()
            await stream_a.closed.wait()
            await a.game_port.aclose()
        assert _sdk_filters() == initial
    finally:
        await asyncio.gather(a.game_port.aclose(), b.game_port.aclose())
        logger.removeFilter(first_baseline)
        logger.removeFilter(second_baseline)
    assert _sdk_filters() == original
    wire_a.assert_two_calls(cmd_a)
    wire_b.assert_two_calls(cmd_b)
    late_records = [
        item for item in caplog.records[after_cancel:]
        if item.name == logger.name and item.levelno == logging.DEBUG and item.getMessage().startswith("SSE message:")
    ]
    assert len(late_records) == 2
    assert all("jsonrpc=2.0" in item.getMessage() and "id=" in item.getMessage() and _REDACTED in item.getMessage()
               for item in late_records)
    _assert_http_race_logs(caplog)


@pytest.mark.parametrize(
    ("outer_limit", "owner_limit", "code"),
    [
        pytest.param(0.05, 2.0, "ADAPTER_CLOSE_TIMEOUT", id="adapter-timeout"),
        pytest.param(2.0, 0.05, "MCP_CLOSE_TIMEOUT", id="owner-timeout"),
        pytest.param(2.0, 2.0, None, id="cancelled-close-waiter"),
    ],
)
async def test_layer2_t1_public_write_confirmation_http_redaction_close_wait(
    monkeypatch, tmp_path, caplog, outer_limit, owner_limit, code,
):
    """阻塞真实 Owner 的 HTTP 退栈，核对三种等待结束都保留日志保护。"""
    entered = asyncio.Event()
    release = asyncio.Event()
    delete_calls = []
    wire = _http_handler(_HTTP_TOOL, [], [])

    async def handler(request: httpx2.Request) -> httpx2.Response:
        """让真实 DELETE 卡在 Owner 退栈中，并用响应自由文本验证 HTTP 摘要白名单。"""
        if request.method != "DELETE":
            return wire(request)
        delete_calls.append(request.method)
        entered.set()
        await release.wait()
        return httpx2.Response(405, extensions={"reason_phrase": _UNKEYED_ECHO.encode()})

    monkeypatch.setattr(mcp_session, "create_mcp_http_client", _http_client_factory(handler))
    caplog.set_level(logging.DEBUG)
    gc.collect()
    initial = _sdk_filters()
    bundle = create_game_adapter(config=_http_write_config(close_timeout_sec=owner_limit), asset_store=DiskStore(tmp_path))
    state = bundle.game_port._state
    state._close_timeout = outer_limit
    try:
        async with asyncio.timeout(4.0):
            await bundle.game_port.sync_turn_context()
            owner = state._session._owner_task
            assert owner is not None
            baseline = _sdk_filters()
            waiter = asyncio.create_task(bundle.game_port.aclose())
            await entered.wait()
            if code is None:
                waiter.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await waiter
            else:
                with pytest.raises(GameAdapterFaultError) as failure:
                    await waiter
                assert failure.value.fault.code == code
            assert state._close_task.done() is (code == "MCP_CLOSE_TIMEOUT")
            assert state._session._owner_task is owner and not owner.done()
            assert _sdk_filters() == baseline and delete_calls == ["DELETE"]
            checkpoint = len(caplog.records)
            release.set()
            await asyncio.wait({owner})
            if code == "MCP_CLOSE_TIMEOUT":
                # 下层关闭回调及 Layer 2 的卸载必须在重试前自行完成。
                assert _sdk_filters() == initial
                assert state._session.state is McpSessionStateEnum.CLOSED
            await bundle.game_port.aclose()
            await bundle.game_port.aclose()
    finally:
        release.set()
        await bundle.game_port.aclose()
    assert owner.done() and state._session._owner_task is None
    assert state._session.state is McpSessionStateEnum.CLOSED
    assert _sdk_filters() == initial and delete_calls == ["DELETE"]
    late = caplog.records[checkpoint:]
    assert any(
        record.name == "httpx2" and record.levelno == logging.INFO
        and "DELETE" in record.getMessage() and "offline.invalid/mcp" in record.getMessage()
        and "405" in record.getMessage() and _REDACTED in record.getMessage()
        for record in late
    )
    assert any(record.name == _HTTP_SDK_LOGGER and record.getMessage() == "Server does not allow session termination"
               for record in late)
    secrets = (*_HTTP_CREDENTIALS, _UNKEYED_ECHO)
    _assert_log_records_no_secrets(late, secrets)
    _assert_no_secrets({"caplog.text": caplog.text}, secrets)


async def test_layer2_t1_public_write_confirmation_http_redaction_gc_and_record_fields(monkeypatch, tmp_path, caplog):
    """无写内核的状态采用固定脱敏，遗忘关闭后 GC 仍等待存活 Owner 实际结束。"""
    monkeypatch.setattr(mcp_session, "create_mcp_http_client", _http_client_factory(_http_handler(_HTTP_TOOL, [], [])))
    caplog.set_level(logging.DEBUG)
    gc.collect()
    initial = _sdk_filters()
    state = AdapterState(config=_http_write_config(), asset_store=DiskStore(tmp_path))
    session, state_ref = state._session, weakref.ref(state)
    try:
        await state.synchronize()
        owner = session._owner_task
        assert owner is not None and not owner.done()
        log_filter = state._sdk_logs
        baseline = _sdk_filters()
        assert all(log_filter in baseline[name] for name in initial)
        del state
        gc.collect()
        assert state_ref() is None
        assert not owner.done() and _sdk_filters() == baseline
        logger = logging.getLogger(_HTTP_SDK_LOGGER)
        try:
            raise ValueError(_UNKEYED_ECHO)
        except ValueError:
            record = logger.makeRecord(
                logger.name, logging.ERROR, __file__, 1, "raw %s", (_UNKEYED_ECHO,), sys.exc_info(),
                sinfo=f"上游堆栈 {_UNKEYED_ECHO}",
            )
            record.exc_text = f"已格式化异常 {_UNKEYED_ECHO}"
            logger.handle(record)
        assert record in caplog.records and record.levelno == logging.ERROR
        assert record.args == () and record.exc_info is None
        assert record.exc_text == record.stack_info == _REDACTED
        assert _REDACTED in record.getMessage()
        malformed = logger.makeRecord(logger.name, logging.DEBUG, __file__, 1, "%d", (_UNKEYED_ECHO,), None)
        malformed.stack_info = _UNKEYED_ECHO
        logger.handle(malformed)
        assert malformed in caplog.records and _REDACTED in malformed.getMessage()
        assert malformed.args == () and malformed.exc_info is malformed.exc_text is malformed.stack_info is None
    finally:
        await session.aclose()
    assert owner.done() and _sdk_filters() == initial
    assert any(item.name == _HTTP_SDK_LOGGER and item.levelno == logging.DEBUG
               and item.pathname.endswith("streamable_http.py") and _REDACTED in item.getMessage()
               for item in caplog.records)
    secrets = (*_HTTP_CREDENTIALS, _UNKEYED_ECHO)
    _assert_log_records_no_secrets(caplog.records, secrets)
    _assert_no_secrets({"caplog.text": caplog.text}, secrets)


async def test_layer2_t1_public_write_confirmation_http_redaction_partial_install(monkeypatch, tmp_path):
    """故障注入使一次挂载半途失败，验证按身份回滚后可以正常重新安装。"""
    monkeypatch.setattr(mcp_session, "create_mcp_http_client", _http_client_factory(_http_handler(_HTTP_TOOL, [], [])))
    logger = logging.getLogger(_SDK_LOGGER_NAMES[2])
    add_filter = logger.addFilter
    initial = _sdk_filters()
    state = AdapterState(config=_http_write_config(), asset_store=DiskStore(tmp_path))

    def fail_after_install(log_filter):
        """先安装当前项再抛错，覆盖当前项和此前各项全部回滚的路径。"""
        add_filter(log_filter)
        raise RuntimeError("模拟挂载失败")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(logger, "addFilter", fail_after_install)
            async with state.operation():
                with pytest.raises(RuntimeError, match="模拟挂载失败"):
                    await state.call_tool(OVERVIEW_TOOL, {})
        assert state._session._owner_task is None and _sdk_filters() == initial
        await state.synchronize()
        assert all(state._sdk_logs in filters for filters in _sdk_filters().values())
    finally:
        await state.aclose()
    assert _sdk_filters() == initial

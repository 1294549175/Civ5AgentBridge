"""M4-Pkg1-S3 T1-5（S3-AC-04 + S3-AC-07 A 收尾）公开闭环离线矩阵。

做什么：
    1. 全程经公开 `create_game_adapter()` 装配真实 `GameAdapterBundle`，仅在离线 MCP 传输
       或会话边界注入脚本回包，绝不替换被测 Operation、确认内核或状态机；
    2. 覆盖 `end_turn_and_wait_sync` 四种业务结局：`NEXT_TURN_READY`（推进、旧缓存/旧短码
       撤销、重复调用独立副本、等待参数）、`DIPLO_PROMPT_INTERRUPTED`（必补读与完整字段）、
       `BLOCKED_NOT_ENDED`（非空阻塞、零等待、清障后重新提交）、`WAIT_HEARTBEAT_TIMEOUT`
       （可控单调时钟下合法未推进分片续等、预算耗尽保留基线、再入新预算零二次结束）；
    3. 对照 `NextTurnSyncResultDTO` 不含 `timed_out` 字段、合法未推进业务解包与
       `ActionExecutionResultDTO(executed=True, timed_out=True)` 经写确认解包为结算不明故障；
    4. 覆盖尾读三工具（桥接状态/等待/外交补读）的 `READ_ONLY_BLOCKED` / `BUSINESS_REJECTED`
       / `CONFIRM_REQUIRED` 非 OK 三态、`end_turn` 首次拒绝与确认后拒绝/断连、`BLOCKED` DTO
       与协议级 `READ_ONLY_BLOCKED` 的显式区分；
    5. 覆盖外交应答离线闭环（`respond_to_diplo_prompt` 经公开 `execute_command`）、缺弹窗、
       序号/回合倒退、真实超时（`BridgeTimeoutError` / `RPC_TIMEOUT` / 传输 `TimeoutError`）、
       确认后断连、预算耗尽再入、显式旧基线拒绝及关闭旧实例后经 `create_game_adapter()`
       重建新实例同步对账；
    6. 以携带 `Authorization`、`X-Api-Key`、自定义敏感头、URL 口令与确认令牌的
       `StreamableHttpTransportConfig` 驱动离线 HTTP 传输与真实写确认内核，断言捕获到非空
       生产日志且各出口零明文、脱敏占位符 `***REDACTED***` 真实生效。

边界说明：
    全部资产与快照只写入仓外 `--basetemp` 的独立 `tmp_path`，HTTP 传输仅使用内存
    `httpx2.MockTransport`，不启动外部子进程或网络连接。
"""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import logging
from pathlib import Path
from typing import Any

import httpx2
import pytest

from civ5_agent_console.mcp_server.errors import BridgeTimeoutError
from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterBundle,
    McpSessionManager,
    McpOutcomeKind,
    McpToolCallOutcome,
    create_game_adapter,
    layer2_state,
    mcp_session,
)
from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StreamableHttpTransportConfig,
)
from civ5_agent_console.orchestrator.ports import (
    REDACTED_PLACEHOLDER,
    GameAdapterFaultError,
)
from civ5_agent_console.schemas.actions import ActionExecutionResultDTO, EndTurnResultDTO
from civ5_agent_console.schemas.bridge import BridgeStatusDTO, NextTurnSyncResultDTO
from civ5_agent_console.schemas.city_gov import PendingCityCaptureDTO
from civ5_agent_console.schemas.common import ConfirmRequiredDTO
from civ5_agent_console.schemas.game_state import EndTurnStatusDTO
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum,
    AtomicGameCommandDTO,
    TailSyncOutcomeDTO,
    TailSyncStatusEnum,
    TurnBlockerSummaryDTO,
)

from .test_layer0_session_unit import (
    MemoryTransportHarness,
    Reply,
    build_config,
    error_text_reply,
    ok_reply,
)
from .test_layer1_perception_unit import (
    INTEL,
    MAP,
    META,
    NOTES,
    OVERVIEW,
    STATES,
    STATUS,
    DiskStore,
    ScriptSession,
    _friendly,
    _tile,
)
from .test_layer2_shared import Script

BRIDGE = "get_bridge_status"
OVERVIEW_TOOL = "get_turn_overview"
CAPTURE = "get_pending_city_capture"
WAIT = "wait_for_next_turn"
PROMPT = "get_pending_diplo_prompt"
END = "end_turn"
RESPOND = "respond_to_diplo_prompt"
UNIT_STEP = "execute_unit_step"

TURN = 12
SEQ = 9
LIMIT = 8.0
TOKEN = "tail-confirmation-fixture-7F3A"
WRITE_CONFIRM_LOGGER = "civ5_agent_console.orchestrator.game_adapter.layer2_write_confirm"


def _no_blocking_status() -> EndTurnStatusDTO:
    """构造无阻塞且可正常结束回合的 `EndTurnStatusDTO`。"""
    return EndTurnStatusDTO(
        is_turn_active=True,
        can_end_turn_now=True,
        blocking_type_id=-1,
        blocking_type_name="NO_BLOCKING",
    )


def _blocked_status(summary: str = "结束回执") -> EndTurnStatusDTO:
    """构造带单位 7 关联阻塞的 `EndTurnStatusDTO`。"""
    return EndTurnStatusDTO(
        is_turn_active=True,
        can_end_turn_now=False,
        blocking_type_id=1,
        blocking_type_name="ENDTURN_BLOCKING_UNITS",
        blocking_unit_id=7,
        notification_summary=summary,
    )


def _end_turn_raw(
    *,
    blocked: bool = False,
    ended_turn_number: int = TURN,
) -> dict[str, Any]:
    """构造 `end_turn` 线格式回包：正常提交或受控 `BLOCKED` 回执。"""
    if blocked:
        return {
            "turn_ended": False,
            "ended_turn_number": ended_turn_number,
            "status": "BLOCKED",
            "auto_skipped_unit_ids": [],
            "blocking_info": _blocked_status().model_dump(mode="json"),
        }
    return {
        "turn_ended": True,
        "ended_turn_number": ended_turn_number,
        "status": "WAITING_NEXT_TURN",
        "auto_skipped_unit_ids": [],
    }


def _wait_raw(
    *,
    seq: int = SEQ,
    ready: bool = False,
    prompt: bool = False,
    turn: int = TURN,
    embedded_prompt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造 `wait_for_next_turn` 线格式回包：未推进分片、就绪或外交中断。"""
    raw: dict[str, Any] = {
        "synced": ready,
        "interrupted_by_diplo_prompt": prompt,
        "turn_seq": seq,
        "runtime_mode": "MOCK",
        "waited_ms": 0,
    }
    if ready:
        raw["overview"] = {
            "turn_number": turn + 1,
            "player_civ": "罗马",
            "active_player_id": 1,
        }
    if embedded_prompt is not None:
        raw["pending_diplo_prompt"] = deepcopy(embedded_prompt)
    return raw


def _confirm_payload(
    tool_name: str,
    *,
    token: str = TOKEN,
    risk_category: str = "END_TURN",
) -> dict[str, Any]:
    """构造协议可识别的合法 `CONFIRM_REQUIRED` 二次确认挑战载荷。"""
    return {
        "requires_confirmation": True,
        "status": "CONFIRMATION_REQUIRED",
        "tool_name": tool_name,
        "risk_category": risk_category,
        "confirm_token": token,
        "expires_at_epoch": 4_000_000_000.0,
        "ttl_sec": 120.0,
        "action_summary": f"确认执行 {tool_name} ({risk_category})",
        "preview_details": {"domain": risk_category},
    }


def _diplo_prompt_payload(message: str = "愿意交换吗？") -> dict[str, Any]:
    """构造字段完整的外交弹窗补读载荷（含报价摘要与多个可用应答动作）。"""
    return {
        "turn": TURN + 1,
        "active_player": 1,
        "in_leader_view": True,
        "has_pending_prompt": True,
        "prompt": {
            "from_player": 5,
            "from_name": "凯撒",
            "civ_type": "CIVILIZATION_ROME",
            "diplo_ui_state_name": "DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER",
            "diplo_ui_state": 5,
            "message": message,
            "context_tag": "TRADE",
            "anim_action": 3,
            "data1": {"value": 19},
            "received_turn": TURN + 1,
        },
        "scratch_deal_now": {
            "available": True,
            "num_items": 1,
            "from_player": 5,
            "to_player": 1,
            "items": [{"item_type_name": "TRADE_ITEM_GOLD", "gold_amount": 45}],
        },
        "available_responses": [
            {"action": "LEAVE", "button_id": 2},
            {"action": "DISCUSS_RESPONSE", "button_id": 1},
        ],
    }


def _respond_ok_payload(action: str = "LEAVE") -> dict[str, Any]:
    """构造 `respond_to_diplo_prompt` 成功结算回执载荷。"""
    return {
        "settlement_kind": "DIPLO_RESPONSE",
        "response_action": action,
        "leave_after": True,
        "applied": True,
    }


def _world() -> ScriptSession:
    """构造含存活单位 7（U1）的可同步盘面。"""
    world = ScriptSession()
    world.tiles = [_friendly(7, 3, 2, "先锋")]
    return world


class TailWire(MemoryTransportHarness):
    """保留真实 MCP 内存流协议栈，在服务端回包边界提供脚本队列、定时覆盖与盘面推进。"""

    def __init__(self, world: ScriptSession | None = None) -> None:
        """绑定脚本盘面、下行参数记录、回包队列与一次性覆盖规则。"""
        super().__init__(self._reply)
        self.world = world if world is not None else _world()
        self.raw_calls: list[tuple[str, dict[str, Any]]] = []
        self.queues: dict[str, deque[Reply]] = {}
        self.armed: list[list[Any]] = []
        self.counts: dict[str, int] = {}
        self.bridge_end_turn_status: EndTurnStatusDTO = _no_blocking_status()
        self.overview_end_turn_status: EndTurnStatusDTO = _no_blocking_status()

    def queue_ok(self, tool: str, payload: dict[str, Any]) -> None:
        """为指定工具排队一个结构化正常回包。"""
        self.queues.setdefault(tool, deque()).append(ok_reply(payload))

    def queue_error(self, tool: str, code: str, message: str = "模拟业务拒绝") -> None:
        """为指定工具排队一个标准 `ToolErrorDTO` 错误回包。"""
        self.queues.setdefault(tool, deque()).append(error_text_reply(code, message=message))

    def queue_reply(self, tool: str, reply: Reply) -> None:
        """为指定工具排队一个原始 `Reply` 脚本（支持 hang / close 等特殊动作）。"""
        self.queues.setdefault(tool, deque()).append(reply)

    def arm(self, tool: str, reply: Reply, *, after: int = 0) -> None:
        """登记一次性覆盖：该工具累计调用次数超过 `after` 后首次调用返回给定回包。"""
        self.armed.append([tool, after, reply, False])

    def calls_for(self, tool: str) -> list[dict[str, Any]]:
        """返回指定工具按序记录的下行参数快照列表。"""
        return [args for name, args in self.raw_calls if name == tool]

    def tool_names(self) -> list[str]:
        """返回自上次清空以来按序记录的下行工具名列表。"""
        return [name for name, _ in self.raw_calls]

    def reset_calls(self) -> None:
        """仅清空下行记录，保留工具累计调用计数以维持覆盖规则。"""
        self.raw_calls.clear()

    def advance_world(self, turn: int, seq: int) -> None:
        """同步推进脚本盘面的回合号、自动序号与所有只读子视图。"""
        self.world.models[STATUS] = self.world.models[STATUS].model_copy(
            update={"turn_overview_auto_seq": seq},
        )
        self.world.models[OVERVIEW] = self.world.models[OVERVIEW].model_copy(
            update={"turn_number": turn},
        )
        self.world.models[META] = self.world.models[META].model_copy(update={"current_turn": turn})
        self.world.models[NOTES] = self.world.models[NOTES].model_copy(
            update={"turn_number": turn},
        )
        self.world.models[STATES] = self.world.models[STATES].model_copy(update={"turn": turn})

    def _reply(self, name: str, args: dict[str, Any]) -> Reply:
        """记录下行参数快照，并按一次性覆盖、脚本队列、默认盘面顺序返回回包。"""
        snapshot = json.loads(json.dumps(args, ensure_ascii=False))
        self.raw_calls.append((name, snapshot))
        count = self.counts.get(name, 0) + 1
        self.counts[name] = count
        for entry in self.armed:
            if not entry[3] and entry[0] == name and count > entry[1]:
                entry[3] = True
                return entry[2]
        pending = self.queues.get(name)
        if pending:
            return pending.popleft()
        if name == MAP:
            page = self.world.page({key: value for key, value in args.items() if value is not None})
            return ok_reply(page.model_dump(mode="json"))
        if name == BRIDGE:
            model = self.world.models[STATUS].model_copy(
                update={"end_turn_status": self.bridge_end_turn_status},
            )
            return ok_reply(model.model_dump(mode="json"))
        if name == OVERVIEW_TOOL:
            model = self.world.models[OVERVIEW].model_copy(
                update={"end_turn_status": self.overview_end_turn_status},
            )
            return ok_reply(model.model_dump(mode="json"))
        if name in self.world.models:
            return ok_reply(self.world.models[name].model_dump(mode="json"))
        if name == CAPTURE:
            return ok_reply({"has_pending_capture": False, "stale": False})
        return error_text_reply("UNEXPECTED_CALL", message=f"未备好脚本回包: {name}")


class Clock:
    """受控单调时钟：记录每次节流片长并同步推进当前时间。"""

    def __init__(self) -> None:
        """从非零时刻起步，便于观察预算差值。"""
        self.now = 16.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        """返回最近一次人为推进的时间。"""
        return self.now

    async def sleep(self, delay: float) -> None:
        """记录实际节流片长并推进时间，不依赖操作系统调度精度。"""
        self.sleeps.append(delay)
        self.now += delay


def _make_bundle(
    monkeypatch,
    root: Path,
    *,
    wire: TailWire | None = None,
    config: GameAdapterTransportConfig | None = None,
) -> tuple[GameAdapterBundle, TailWire]:
    """经公开工厂装配真实 `GameAdapterBundle`，仅替换管理器传输工厂为离线内存流。"""
    root.mkdir(parents=True, exist_ok=True)
    active_wire = wire if wire is not None else TailWire()
    active_config = config if config is not None else build_config(
        default_call_timeout_sec=LIMIT, close_timeout_sec=LIMIT,
    )
    bundle = create_game_adapter(config=active_config, asset_store=DiskStore(root))
    manager = bundle.game_port._state._session
    assert type(manager) is McpSessionManager
    monkeypatch.setattr(manager, "_transport_factory", active_wire.factory)
    return bundle, active_wire


def _install_clock(bundle: GameAdapterBundle, clock: Clock, *, poll: float = 0.125) -> None:
    """仅替换真实收尾操作实例的时钟源、休眠函数与节流片长，不替换任何 Operation 或内核。"""
    tail = bundle.game_port._tail_sync
    assert type(tail).__name__ == "TailSyncOperations"
    tail._clock = clock
    tail._sleep = clock.sleep
    tail._poll_interval = poll


# =============================================================================
# 一、 四种业务结局公开闭环
# =============================================================================


@pytest.mark.parametrize("confirmed", [False, True], ids=["direct", "confirmed"])
async def test_layer2_t1_public_tail_next_turn_ready(monkeypatch, tmp_path, confirmed):
    """`NEXT_TURN_READY`：回合推进、旧缓存与旧短码撤销、重复调用独立副本与等待参数核对。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"ready-{confirmed}")
    try:
        context = await bundle.game_port.sync_turn_context()
        assert (context.game_id, context.turn_number, context.turn_seq) == ("game-A", TURN, SEQ)
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is not None
        wire.reset_calls()
        if confirmed:
            wire.queue_ok(END, _confirm_payload(END))
        wire.queue_ok(END, _end_turn_raw())
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 2, ready=True))

        ready = await bundle.game_port.end_turn_and_wait_sync(
            SEQ, auto_skip_ready_units=False, wait_timeout_sec=3,
        )
        assert ready.status is TailSyncStatusEnum.NEXT_TURN_READY
        assert ready.new_turn_number == TURN + 1
        assert ready.new_turn_seq == SEQ + 2
        assert ready.diplo_prompt is None
        assert ready.remaining_blockers == []

        # 旧缓存与旧短码立即撤销
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
        assert bundle.shortcode_port.format_index_markdown() == ""
        with pytest.raises(ValueError):
            await bundle.game_port.get_tactical_candidates("U1")

        end_calls = wire.calls_for(END)
        assert len(end_calls) == (2 if confirmed else 1)
        assert end_calls[0] == {"auto_skip_ready_units": False}
        if confirmed:
            assert end_calls[1] == {"auto_skip_ready_units": False, "confirm_token": TOKEN}
        wait_calls = wire.calls_for(WAIT)
        assert len(wait_calls) == 1
        assert wait_calls[0] == {
            "after_turn_seq": SEQ,
            "interrupt_on_diplo_prompt": True,
            "timeout_sec": 3.0,
        }
        assert type(wait_calls[0]["timeout_sec"]) is float

        # 重复调用返回与内部记录隔离的独立副本，且不追加任何下行
        # READY 后 `state.invalidate(turn_advanced=True)` 已撤销本地回合，重复调用须按同分支回执与显式基线取回
        repeated = await bundle.game_port.end_turn_and_wait_sync(SEQ)
        implicit = await bundle.game_port.end_turn_and_wait_sync(None)
        assert ready == repeated == implicit
        assert ready is not repeated and repeated is not implicit
        assert ready.remaining_blockers is not repeated.remaining_blockers
        assert repeated.remaining_blockers is not implicit.remaining_blockers
        repeated.remaining_blockers.append(
            TurnBlockerSummaryDTO(blocker_type="ENDTURN_BLOCKING_UNITS", description="篡改"),
        )
        assert ready.remaining_blockers == []
        assert implicit.remaining_blockers == []
        fresh = await bundle.game_port.end_turn_and_wait_sync(None)
        assert fresh.remaining_blockers == []
        assert len(wire.calls_for(END)) == (2 if confirmed else 1)
        assert len(wire.calls_for(WAIT)) == 1
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_public_tail_diplo_prompt_interrupted_fields(monkeypatch, tmp_path):
    """`DIPLO_PROMPT_INTERRUPTED`：必补读弹窗、稳定非空 `prompt_id` 与完整非空上下文字段。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "diplo-fields")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        prompt_raw = _diplo_prompt_payload()
        wire.queue_ok(END, _end_turn_raw())
        wire.queue_ok(
            WAIT,
            _wait_raw(seq=SEQ + 1, prompt=True, embedded_prompt=prompt_raw),
        )
        wire.queue_ok(PROMPT, prompt_raw)

        outcome = await bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert outcome.status is TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED
        assert wire.tool_names()[-3:] == [END, WAIT, PROMPT]
        assert wire.calls_for(PROMPT) == [{}]

        prompt = outcome.diplo_prompt
        assert prompt is not None
        assert isinstance(prompt.prompt_id, str) and prompt.prompt_id
        assert len(prompt.prompt_id) == 64
        assert all(ch in "0123456789abcdef" for ch in prompt.prompt_id)
        assert prompt.from_player_ref == 5
        assert prompt.prompt_type == "DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER"
        assert isinstance(prompt.offer_summary, str) and prompt.offer_summary.strip()
        assert "愿意交换吗？" in prompt.offer_summary
        assert "45 金币" in prompt.offer_summary
        assert prompt.available_responses == ["LEAVE", "DISCUSS_RESPONSE"]
        assert isinstance(prompt.raw_detail, dict) and prompt.raw_detail
        assert prompt.raw_detail["has_pending_prompt"] is True
        assert prompt.raw_detail["prompt"]["from_player"] == 5
        assert prompt.raw_detail["available_responses"] == prompt_raw["available_responses"]
        assert prompt.raw_detail["scratch_deal_now"]["available"] is True

        # 同一弹窗再次被等待中断时 prompt_id 稳定，且不重复结束回合
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 1, prompt=True, embedded_prompt=prompt_raw))
        wire.queue_ok(PROMPT, prompt_raw)
        repeated = await bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert repeated.status is TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED
        assert repeated.diplo_prompt is not None
        assert repeated.diplo_prompt.prompt_id == prompt.prompt_id
        assert len(wire.calls_for(END)) == 1
        wait_calls = wire.calls_for(WAIT)
        assert len(wait_calls) == 2
        assert all(
            args["after_turn_seq"] == SEQ and args["interrupt_on_diplo_prompt"] is True
            for args in wait_calls
        )
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_public_tail_blocked_not_ended_and_resubmit(monkeypatch, tmp_path):
    """`BLOCKED_NOT_ENDED`：非空阻塞、零等待调用，清障后重新提交成功并进入下一回合。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "blocked")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        wire.queue_ok(END, _end_turn_raw(blocked=True))

        blocked = await bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert blocked.status is TailSyncStatusEnum.BLOCKED_NOT_ENDED
        assert blocked.remaining_blockers
        assert blocked.remaining_blockers[0].blocker_type == "ENDTURN_BLOCKING_UNITS"
        assert blocked.remaining_blockers[0].description == "结束回执"
        assert blocked.remaining_blockers[0].requires_human_or_tier1 is False
        assert wire.calls_for(WAIT) == []
        assert len(wire.calls_for(END)) == 1
        # 受控阻塞后执行一次锁内重扫：基线桥接读取 + 结束回合 + 重扫桥接与待决占领，严格零写
        assert wire.tool_names() == [BRIDGE, END, BRIDGE, CAPTURE]

        # 清障后重新提交成功
        wire.queue_ok(END, _end_turn_raw())
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 2, ready=True))
        ready = await bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert ready.status is TailSyncStatusEnum.NEXT_TURN_READY
        assert (ready.new_turn_number, ready.new_turn_seq) == (TURN + 1, SEQ + 2)
        assert len(wire.calls_for(END)) == 2
        wait_calls = wire.calls_for(WAIT)
        assert len(wait_calls) == 1
        assert wait_calls[0]["after_turn_seq"] == SEQ
        assert wait_calls[0]["interrupt_on_diplo_prompt"] is True
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize("confirmed", [False, True], ids=["direct", "confirmed"])
async def test_layer2_t1_public_tail_wait_heartbeat_timeout_and_resume(monkeypatch, tmp_path, confirmed):
    """`WAIT_HEARTBEAT_TIMEOUT`：可控时钟验证合法未推进分片、预算耗尽、再入新预算沿原基线续等。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"heartbeat-{confirmed}")
    try:
        await bundle.game_port.sync_turn_context()
        clock = Clock()
        _install_clock(bundle, clock, poll=0.125)
        wire.reset_calls()
        if confirmed:
            wire.queue_ok(END, _confirm_payload(END))
        wire.queue_ok(END, _end_turn_raw())
        for _ in range(3):
            wire.queue_ok(WAIT, _wait_raw(seq=SEQ, ready=False))

        expired = await bundle.game_port.end_turn_and_wait_sync(SEQ, wait_timeout_sec=0.3125)
        assert expired.status is TailSyncStatusEnum.WAIT_HEARTBEAT_TIMEOUT
        assert expired.new_turn_number is None
        assert expired.new_turn_seq is None
        assert expired.remaining_blockers == []
        assert expired.message.strip()
        assert clock.sleeps == [0.125, 0.125, 0.0625]
        wait_calls = wire.calls_for(WAIT)
        assert len(wait_calls) == 3
        assert [args["timeout_sec"] for args in wait_calls] == [0.3125, 0.1875, 0.0625]
        assert all(args["after_turn_seq"] == SEQ for args in wait_calls)
        assert all(args["interrupt_on_diplo_prompt"] is True for args in wait_calls)
        end_calls_before = len(wire.calls_for(END))
        assert end_calls_before == (2 if confirmed else 1)

        # 预算耗尽后保留原基线，显式传入错误基线被拒绝且不触发新等待或二次结束
        with pytest.raises(GameAdapterFaultError) as stale:
            await bundle.game_port.end_turn_and_wait_sync(SEQ + 1, wait_timeout_sec=2)
        assert stale.value.fault.code == "TAIL_BASELINE_MISMATCH"
        assert stale.value.confirmation_sent is confirmed
        assert len(wire.calls_for(END)) == end_calls_before
        assert len(wire.calls_for(WAIT)) == 3

        # 再入开启新预算，沿原基线续等并返回 NEXT_TURN_READY，零二次 end_turn
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 2, ready=True))
        ready = await bundle.game_port.end_turn_and_wait_sync(None, wait_timeout_sec=2)
        assert ready.status is TailSyncStatusEnum.NEXT_TURN_READY
        assert (ready.new_turn_number, ready.new_turn_seq) == (TURN + 1, SEQ + 2)
        assert len(wire.calls_for(END)) == end_calls_before
        wait_calls = wire.calls_for(WAIT)
        assert len(wait_calls) == 4
        assert wait_calls[-1] == {
            "after_turn_seq": SEQ,
            "interrupt_on_diplo_prompt": True,
            "timeout_sec": 2.0,
        }
        assert all(args["after_turn_seq"] == SEQ for args in wait_calls)
    finally:
        await bundle.game_port.aclose()


# =============================================================================
# 二、 协议契约对照（S3-AC-04）
# =============================================================================


async def test_layer2_t1_public_tail_protocol_timed_out_contract(monkeypatch, tmp_path):
    """`NextTurnSyncResultDTO` 无 `timed_out` 字段；合法未推进正常解包，真实 `timed_out=True` 写结果转结算不明故障。"""
    assert "timed_out" not in NextTurnSyncResultDTO.model_fields
    assert "timed_out" in ActionExecutionResultDTO.model_fields

    bundle, wire = _make_bundle(monkeypatch, tmp_path / "timed-out-contract")
    try:
        await bundle.game_port.sync_turn_context()
        clock = Clock()
        _install_clock(bundle, clock, poll=0.125)
        wire.reset_calls()

        # 合法未推进的 NextTurnSyncResultDTO(synced=False, interrupted_by_diplo_prompt=False) 正常业务解包
        wire.queue_ok(END, _end_turn_raw())
        for _ in range(2):
            wire.queue_ok(WAIT, _wait_raw(seq=SEQ, ready=False))
        expired = await bundle.game_port.end_turn_and_wait_sync(SEQ, wait_timeout_sec=0.25)
        assert expired.status is TailSyncStatusEnum.WAIT_HEARTBEAT_TIMEOUT
        assert expired.new_turn_number is None and expired.new_turn_seq is None
        assert clock.sleeps == [0.125, 0.125]
        wait_calls = wire.calls_for(WAIT)
        assert len(wait_calls) == 2
        assert [args["timeout_sec"] for args in wait_calls] == [0.25, 0.125]

        # 结束回合已提交并撤销感知缓存：重新同步后（盘面仍停在原回合）再执行写命令
        await bundle.game_port.sync_turn_context()
        # 真实 ActionExecutionResultDTO(executed=True, timed_out=True, ...) 经写确认解包为结算不明故障
        wire.queue_ok(
            UNIT_STEP,
            {
                "executed": True,
                "timed_out": True,
                "action_type": "MOVE_STEP",
                "target_x": 4,
                "target_y": 2,
            },
        )
        command = AtomicGameCommandDTO(
            command_id="tail-timed-out-step",
            category=AtomicCommandCategoryEnum.UNIT_STEP,
            mcp_tool_name=UNIT_STEP,
            params={
                "unit_id": 7,
                "action_type": "MOVE_STEP",
                "target_x": 4,
                "target_y": 2,
            },
        )
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.execute_command(command)
        exc = caught.value
        assert exc.fault.code == "WRITE_SETTLE_TIMED_OUT"
        assert exc.fault.tool_name == UNIT_STEP
        assert exc.confirmation_sent is False
        assert exc.fault.retryable is False
        assert exc.fault.details.get("phase") == "POST_PROCESS"
        assert exc.fault.details.get("verdict_status") == "AMBIGUOUS_FAULT"
        step_calls = wire.calls_for(UNIT_STEP)
        assert len(step_calls) == 1
        assert step_calls[0]["unit_id"] == 7
        assert step_calls[0]["action_type"] == "MOVE_STEP"
        assert wire.calls_for(END) and len(wire.calls_for(END)) == 1
    finally:
        await bundle.game_port.aclose()


# =============================================================================
# 三、 尾读非 OK 三态与结束确认内核区分（S3-AC-04）
# =============================================================================


def _non_ok_reply(kind: str, tool_name: str) -> tuple[Reply, str]:
    """按非 OK 三态返回（脚本回包，预期故障码）：只读拦截/业务拒绝/待确认。"""
    if kind == "read-only-blocked":
        return error_text_reply("READ_ONLY_MODE", message=f"只读模式拦截 {tool_name}"), "TAIL_READ_NOT_OK"
    if kind == "business-rejected":
        return error_text_reply("INVALID_PARAMS", message=f"{tool_name} 参数非法"), "INVALID_PARAMS"
    if kind == "confirm-required":
        return ok_reply(_confirm_payload(tool_name)), "TAIL_READ_NOT_OK"
    raise AssertionError(f"未知非 OK 类型: {kind}")


@pytest.mark.parametrize(
    "kind",
    [
        pytest.param("read-only-blocked", id="read-only-blocked"),
        pytest.param("business-rejected", id="business-rejected"),
        pytest.param("confirm-required", id="confirm-required"),
    ],
)
async def test_layer2_t1_public_tail_bridge_baseline_non_ok_matrix(monkeypatch, tmp_path, kind):
    """尾读 `get_bridge_status` 基线读取非 OK 三态：抛故障、保留 `confirmation_sent=False` 且零重试。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"bridge-non-ok-{kind}")
    try:
        await bundle.game_port.sync_turn_context()
        assert wire.counts[BRIDGE] == 1
        reply, expected_code = _non_ok_reply(kind, BRIDGE)
        wire.arm(BRIDGE, reply, after=1)
        wire.reset_calls()

        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == expected_code
        assert exc.fault.tool_name == BRIDGE
        assert exc.confirmation_sent is False
        assert exc.fault.confirmation_sent is False
        assert exc.fault.retryable is False
        assert wire.tool_names() == [BRIDGE]
        assert wire.calls_for(BRIDGE) == [{"include_end_turn_status": True}]
        assert wire.calls_for(END) == [] and wire.calls_for(WAIT) == []
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize("confirmed", [False, True], ids=["direct", "confirmed"])
@pytest.mark.parametrize(
    "kind",
    [
        pytest.param("read-only-blocked", id="read-only-blocked"),
        pytest.param("business-rejected", id="business-rejected"),
        pytest.param("confirm-required", id="confirm-required"),
    ],
)
async def test_layer2_t1_public_tail_wait_non_ok_matrix(monkeypatch, tmp_path, kind, confirmed):
    """尾读 `wait_for_next_turn` 非 OK 三态：按当时确认位抛故障且零重试。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"wait-non-ok-{kind}-{confirmed}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        if confirmed:
            wire.queue_ok(END, _confirm_payload(END))
        wire.queue_ok(END, _end_turn_raw())
        reply, expected_code = _non_ok_reply(kind, WAIT)
        wire.queue_reply(WAIT, reply)

        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ, wait_timeout_sec=1)
        exc = caught.value
        assert exc.fault.code == expected_code
        assert exc.fault.tool_name == WAIT
        assert exc.confirmation_sent is confirmed
        assert exc.fault.confirmation_sent is confirmed
        assert exc.fault.retryable is False
        assert len(wire.calls_for(END)) == (2 if confirmed else 1)
        assert len(wire.calls_for(WAIT)) == 1
        assert wire.calls_for(PROMPT) == []
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize("confirmed", [False, True], ids=["direct", "confirmed"])
@pytest.mark.parametrize(
    "kind",
    [
        pytest.param("read-only-blocked", id="read-only-blocked"),
        pytest.param("business-rejected", id="business-rejected"),
        pytest.param("confirm-required", id="confirm-required"),
    ],
)
async def test_layer2_t1_public_tail_prompt_non_ok_matrix(monkeypatch, tmp_path, kind, confirmed):
    """尾读 `get_pending_diplo_prompt` 非 OK 三态：按当时确认位抛故障且零重试。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"prompt-non-ok-{kind}-{confirmed}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        if confirmed:
            wire.queue_ok(END, _confirm_payload(END))
        wire.queue_ok(END, _end_turn_raw())
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 1, prompt=True))
        reply, expected_code = _non_ok_reply(kind, PROMPT)
        wire.queue_reply(PROMPT, reply)

        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == expected_code
        assert exc.fault.tool_name == PROMPT
        assert exc.confirmation_sent is confirmed
        assert exc.fault.confirmation_sent is confirmed
        assert exc.fault.retryable is False
        assert len(wire.calls_for(END)) == (2 if confirmed else 1)
        assert len(wire.calls_for(WAIT)) == 1
        assert len(wire.calls_for(PROMPT)) == 1
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    "kind",
    [
        pytest.param("read-only-blocked", id="read-only-blocked"),
        pytest.param("business-rejected", id="business-rejected"),
        pytest.param("confirm-required", id="confirm-required"),
    ],
)
async def test_layer2_t1_public_tail_confirmed_blocked_rescan_non_ok_preserves_confirmation(
    monkeypatch, tmp_path, kind,
):
    """确认后的受控阻塞重扫遇到桥接非 OK 时保留 `confirmation_sent=True` 且零重试。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"blocked-rescan-{kind}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        wire.queue_ok(END, _confirm_payload(END))
        wire.queue_ok(END, _end_turn_raw(blocked=True))
        blocked = await bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert blocked.status is TailSyncStatusEnum.BLOCKED_NOT_ENDED
        assert blocked.remaining_blockers
        assert len(wire.calls_for(END)) == 2
        bridge_count = wire.counts[BRIDGE]
        reply, expected_code = _non_ok_reply(kind, BRIDGE)
        wire.arm(BRIDGE, reply, after=bridge_count)
        wire.reset_calls()

        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(None)
        exc = caught.value
        assert exc.fault.code == expected_code
        assert exc.fault.tool_name == BRIDGE
        assert exc.confirmation_sent is True
        assert exc.fault.confirmation_sent is True
        assert wire.tool_names() == [BRIDGE]
        assert wire.calls_for(END) == [] and wire.calls_for(WAIT) == []
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    ("kind", "expected_code"),
    [
        pytest.param("read-only-blocked", "READ_ONLY_MODE", id="read-only-blocked"),
        pytest.param("business-rejected", "INVALID_PARAMS", id="business-rejected"),
    ],
)
async def test_layer2_t1_public_tail_end_turn_first_readonly_and_business_rejected(
    monkeypatch, tmp_path, kind, expected_code,
):
    """`end_turn` 首次协议级只读拦截或业务拒绝：零副作用故障、不进入阻塞态、不隔离且零重试。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"end-first-{kind}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        reply, _ = _non_ok_reply(kind, END)
        wire.queue_reply(END, reply)

        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == expected_code
        assert exc.fault.tool_name == END
        assert exc.confirmation_sent is False
        assert exc.fault.confirmation_sent is False
        assert exc.fault.retryable is False
        assert len(wire.calls_for(END)) == 1
        assert wire.calls_for(WAIT) == []
        assert wire.calls_for(CAPTURE) == []

        # 零副作用拒绝未隔离写通道：随后一次正常结束仍可提交成功
        wire.queue_ok(END, _end_turn_raw())
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 2, ready=True))
        ready = await bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert ready.status is TailSyncStatusEnum.NEXT_TURN_READY
        assert len(wire.calls_for(END)) == 2
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_public_tail_end_turn_confirm_single_auto_consumption(monkeypatch, tmp_path):
    """`CONFIRM_REQUIRED` 只自动核销一次：恰两次 `end_turn`，二发仅附加同一令牌，令牌零回显。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "end-confirm-once")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        wire.queue_ok(END, _confirm_payload(END))
        wire.queue_ok(END, _end_turn_raw())
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 2, ready=True))

        ready = await bundle.game_port.end_turn_and_wait_sync(
            SEQ, auto_skip_ready_units=True, wait_timeout_sec=2,
        )
        assert ready.status is TailSyncStatusEnum.NEXT_TURN_READY
        end_calls = wire.calls_for(END)
        assert end_calls == [
            {"auto_skip_ready_units": True},
            {"auto_skip_ready_units": True, "confirm_token": TOKEN},
        ]
        wait_calls = wire.calls_for(WAIT)
        assert wait_calls == [{
            "after_turn_seq": SEQ,
            "interrupt_on_diplo_prompt": True,
            "timeout_sec": 2.0,
        }]
        assert TOKEN not in ready.model_dump_json()
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    ("case_id", "expected_code", "expected_isolation"),
    [
        pytest.param("post-confirm-read-only", "POST_CONFIRM_READ_ONLY_BLOCKED", "UNRESOLVED_WRITE_ISOLATED", id="post-confirm-read-only"),
        pytest.param("post-confirm-business", "INVALID_PARAMS", "UNRESOLVED_WRITE_ISOLATED", id="post-confirm-business"),
        pytest.param("post-confirm-repeat-challenge", "CONFIRMATION_REPEATED_CHALLENGE", "UNRESOLVED_WRITE_ISOLATED", id="post-confirm-repeat-challenge"),
        pytest.param("post-confirm-bridge-unavailable", "BRIDGE_UNAVAILABLE", "ADAPTER_UNAVAILABLE", id="post-confirm-bridge-unavailable"),
        pytest.param("post-confirm-disconnect", "MCP_PROTOCOL_ERROR", "ADAPTER_UNAVAILABLE", id="post-confirm-disconnect"),
    ],
)
async def test_layer2_t1_public_tail_end_turn_post_confirm_rejection_faults(
    monkeypatch, tmp_path, case_id, expected_code, expected_isolation,
):
    """确认后再次拒绝、重复索令、故障或断连：`confirmation_sent=True`、禁止重试并隔离写通道。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"end-post-{case_id}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        wire.queue_ok(END, _confirm_payload(END))
        if case_id == "post-confirm-read-only":
            wire.queue_reply(END, error_text_reply("READ_ONLY_MODE", message="确认后只读拦截"))
        elif case_id == "post-confirm-business":
            wire.queue_reply(END, error_text_reply("INVALID_PARAMS", message="确认后业务拒绝"))
        elif case_id == "post-confirm-repeat-challenge":
            wire.queue_ok(END, _confirm_payload(END, token="tok_repeatchallenge1234"))
        elif case_id == "post-confirm-bridge-unavailable":
            wire.queue_reply(END, error_text_reply("BRIDGE_UNAVAILABLE", message="确认后桥接不可用"))
        else:
            wire.queue_reply(END, Reply(action="close"))

        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == expected_code
        assert exc.fault.tool_name == END
        assert exc.confirmation_sent is True
        assert exc.fault.confirmation_sent is True
        assert exc.fault.retryable is False
        end_calls = wire.calls_for(END)
        assert len(end_calls) == 2
        assert end_calls[0] == {"auto_skip_ready_units": True}
        assert end_calls[1] == {"auto_skip_ready_units": True, "confirm_token": TOKEN}
        assert wire.calls_for(WAIT) == []

        # 故障后禁止自动重放：后续调用被隔离或会话不可用快速拒绝，且零新增 end_turn 下行
        with pytest.raises(GameAdapterFaultError) as blocked:
            await bundle.game_port.end_turn_and_wait_sync(None)
        assert blocked.value.fault.code == expected_isolation
        assert len(wire.calls_for(END)) == 2
        assert wire.calls_for(WAIT) == []
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_public_tail_blocked_dto_vs_protocol_readonly_distinct(monkeypatch, tmp_path):
    """显式区分：`EndTurnResultDTO(status='BLOCKED', turn_ended=False)` 归 `BLOCKED_NOT_ENDED`，
    协议级 `READ_ONLY_BLOCKED` 走故障通道，绝不误判为 `BLOCKED_NOT_ENDED`。"""
    blocked_bundle, blocked_wire = _make_bundle(monkeypatch, tmp_path / "dto-blocked")
    try:
        await blocked_bundle.game_port.sync_turn_context()
        blocked_wire.reset_calls()
        blocked_wire.queue_ok(END, _end_turn_raw(blocked=True))
        outcome = await blocked_bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert isinstance(outcome, TailSyncOutcomeDTO)
        assert outcome.status is TailSyncStatusEnum.BLOCKED_NOT_ENDED
        assert outcome.remaining_blockers
        assert blocked_wire.calls_for(WAIT) == []
    finally:
        await blocked_bundle.game_port.aclose()

    readonly_bundle, readonly_wire = _make_bundle(monkeypatch, tmp_path / "protocol-readonly")
    try:
        await readonly_bundle.game_port.sync_turn_context()
        readonly_wire.reset_calls()
        readonly_wire.queue_reply(END, error_text_reply("READ_ONLY_MODE", message="只读模式已拦截写工具"))
        with pytest.raises(GameAdapterFaultError) as caught:
            await readonly_bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert not isinstance(caught.value, TailSyncOutcomeDTO)
        assert caught.value.fault.code == "READ_ONLY_MODE"
        assert caught.value.fault.tool_name == END
        assert caught.value.confirmation_sent is False
        assert len(readonly_wire.calls_for(END)) == 1
        assert readonly_wire.calls_for(WAIT) == []
    finally:
        await readonly_bundle.game_port.aclose()


# =============================================================================
# 四、 外交应答离线闭环
# =============================================================================


@pytest.mark.parametrize("confirmed", [False, True], ids=["direct", "confirmed"])
async def test_layer2_t1_public_tail_diplo_respond_closed_loop(monkeypatch, tmp_path, confirmed):
    """同一 bundle：外交中断 → 公开 `execute_command(respond_to_diplo_prompt)` → 沿原基线续等就绪。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"diplo-loop-{confirmed}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        prompt_raw = _diplo_prompt_payload()
        if confirmed:
            wire.queue_ok(END, _confirm_payload(END))
        wire.queue_ok(END, _end_turn_raw())
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 1, prompt=True, embedded_prompt=prompt_raw))
        wire.queue_ok(PROMPT, prompt_raw)
        wire.queue_ok(RESPOND, _respond_ok_payload("LEAVE"))

        interrupted = await bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert interrupted.status is TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED
        assert interrupted.diplo_prompt is not None
        assert interrupted.diplo_prompt.available_responses == ["LEAVE", "DISCUSS_RESPONSE"]
        assert len(wire.calls_for(PROMPT)) == 1

        command = AtomicGameCommandDTO(
            command_id="tail-respond-leave",
            category=AtomicCommandCategoryEnum.DIPLO_PROMPT_RESPONSE,
            mcp_tool_name=RESPOND,
            params={"response_action": "LEAVE"},
        )
        receipt = await bundle.game_port.execute_command(command)
        assert receipt.command_id == "tail-respond-leave"
        assert receipt.ok is True
        assert receipt.side_effect_committed is True
        assert receipt.error_code is None
        assert receipt.confirm_token_auto_consumed is False
        assert wire.calls_for(RESPOND) == [{"response_action": "LEAVE"}]

        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 2, ready=True))
        ready = await bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert ready.status is TailSyncStatusEnum.NEXT_TURN_READY
        assert (ready.new_turn_number, ready.new_turn_seq) == (TURN + 1, SEQ + 2)

        # 直接写 1 次 end_turn、带确认写 2 次；wait 始终沿原基线与 interrupt_on_diplo_prompt=True
        end_calls = wire.calls_for(END)
        assert len(end_calls) == (2 if confirmed else 1)
        wait_calls = wire.calls_for(WAIT)
        assert len(wait_calls) == 2
        assert all(args["after_turn_seq"] == SEQ for args in wait_calls)
        assert all(args["interrupt_on_diplo_prompt"] is True for args in wait_calls)
        assert len(wire.calls_for(PROMPT)) == 1
        assert len(wire.calls_for(RESPOND)) == 1
    finally:
        await bundle.game_port.aclose()


# =============================================================================
# 五、 端到端故障、旧基线与重建对账
# =============================================================================


@pytest.mark.parametrize("confirmed", [False, True], ids=["direct", "confirmed"])
async def test_layer2_t1_public_tail_missing_prompt_fault(monkeypatch, tmp_path, confirmed):
    """外交中断后补读返回 `has_pending_prompt=False`：抛 `DIPLO_PROMPT_PAYLOAD_INVALID` 且零重试。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"missing-prompt-{confirmed}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        if confirmed:
            wire.queue_ok(END, _confirm_payload(END))
        wire.queue_ok(END, _end_turn_raw())
        wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 1, prompt=True))
        wire.queue_ok(PROMPT, {"has_pending_prompt": False, "prompt": None, "available_responses": []})

        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == "DIPLO_PROMPT_PAYLOAD_INVALID"
        assert exc.fault.tool_name == PROMPT
        assert exc.confirmation_sent is confirmed
        assert exc.fault.confirmation_sent is confirmed
        assert exc.fault.retryable is False
        assert len(wire.calls_for(END)) == (2 if confirmed else 1)
        assert len(wire.calls_for(WAIT)) == 1
        assert len(wire.calls_for(PROMPT)) == 1
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize("confirmed", [False, True], ids=["direct", "confirmed"])
@pytest.mark.parametrize(
    "case_id",
    [
        pytest.param("turn-seq-backward", id="turn-seq-backward"),
        pytest.param("synced-turn-not-advanced", id="synced-turn-not-advanced"),
        pytest.param("synced-turn-backward", id="synced-turn-backward"),
        pytest.param("synced-seq-not-advanced", id="synced-seq-not-advanced"),
        pytest.param("synced-missing-overview", id="synced-missing-overview"),
    ],
)
async def test_layer2_t1_public_tail_wait_progress_regression_fault(
    monkeypatch, tmp_path, case_id, confirmed,
):
    """等待回包序号倒退、回合未推进/倒退或缺失概览：抛 `WAIT_NEXT_TURN_PAYLOAD_INVALID` 且零重试。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"wait-regression-{case_id}-{confirmed}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        if confirmed:
            wire.queue_ok(END, _confirm_payload(END))
        wire.queue_ok(END, _end_turn_raw())
        if case_id == "turn-seq-backward":
            raw = _wait_raw(seq=SEQ - 1, ready=False)
        elif case_id == "synced-turn-not-advanced":
            raw = _wait_raw(seq=SEQ + 1, ready=True, turn=TURN - 1)
        elif case_id == "synced-turn-backward":
            raw = _wait_raw(seq=SEQ + 1, ready=True, turn=TURN - 2)
        elif case_id == "synced-seq-not-advanced":
            raw = _wait_raw(seq=SEQ, ready=True, turn=TURN)
        else:
            raw = _wait_raw(seq=SEQ + 1, ready=True)
            raw["overview"] = None
        wire.queue_ok(WAIT, raw)

        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == "WAIT_NEXT_TURN_PAYLOAD_INVALID"
        assert exc.fault.tool_name == WAIT
        assert exc.confirmation_sent is confirmed
        assert exc.fault.confirmation_sent is confirmed
        assert exc.fault.retryable is False
        assert len(wire.calls_for(END)) == (2 if confirmed else 1)
        assert len(wire.calls_for(WAIT)) == 1
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    "ended_turn_number",
    [
        pytest.param(TURN - 1, id="ended-turn-backward"),
        pytest.param(TURN + 1, id="ended-turn-ahead"),
    ],
)
async def test_layer2_t1_public_tail_end_turn_receipt_turn_regression_fault(
    monkeypatch, tmp_path, ended_turn_number,
):
    """`end_turn` 回执回合号与提交回合不一致：归结算不明故障 `END_TURN_PAYLOAD_INVALID` 且零重试。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"receipt-turn-{ended_turn_number}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        wire.queue_ok(END, _end_turn_raw(ended_turn_number=ended_turn_number))

        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == "END_TURN_PAYLOAD_INVALID"
        assert exc.fault.tool_name == END
        assert exc.confirmation_sent is False
        assert exc.fault.retryable is False
        assert exc.fault.details.get("phase") == "POST_PROCESS"
        assert exc.fault.details.get("verdict_status") == "AMBIGUOUS_FAULT"
        assert len(wire.calls_for(END)) == 1
        assert wire.calls_for(WAIT) == []
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_public_tail_real_timeout_faults(monkeypatch, tmp_path):
    """真实超时：RPC_TIMEOUT 错误回包与传输 TimeoutError（挂起超时）均进入故障通道且零重试。"""
    # 1) 等待阶段收到桥接 RPC_TIMEOUT 错误回包（带确认与不带确认两种）
    for confirmed in (False, True):
        bundle, wire = _make_bundle(monkeypatch, tmp_path / f"wait-rpc-timeout-{confirmed}")
        try:
            await bundle.game_port.sync_turn_context()
            wire.reset_calls()
            if confirmed:
                wire.queue_ok(END, _confirm_payload(END))
            wire.queue_ok(END, _end_turn_raw())
            wire.queue_error(WAIT, "RPC_TIMEOUT", "桥接等待超时")
            with pytest.raises(GameAdapterFaultError) as caught:
                await bundle.game_port.end_turn_and_wait_sync(SEQ)
            exc = caught.value
            assert exc.fault.code == "RPC_TIMEOUT"
            assert exc.fault.tool_name == WAIT
            assert exc.confirmation_sent is confirmed
            assert exc.fault.confirmation_sent is confirmed
            assert len(wire.calls_for(END)) == (2 if confirmed else 1)
            assert len(wire.calls_for(WAIT)) == 1
        finally:
            await bundle.game_port.aclose()

    # 2) 结束回合首次收到 RPC_TIMEOUT 错误回包
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "end-rpc-timeout")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        wire.queue_error(END, "RPC_TIMEOUT", "结束回合桥接超时")
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == "RPC_TIMEOUT"
        assert exc.fault.tool_name == END
        assert exc.confirmation_sent is False
        assert exc.fault.retryable is True
        assert len(wire.calls_for(END)) == 1
        assert wire.calls_for(WAIT) == []
    finally:
        await bundle.game_port.aclose()

    # 3) 传输层真实超时：服务端挂起不回应，由会话 wait_for 触发 TimeoutError → MCP_CALL_TIMEOUT
    config = build_config(default_call_timeout_sec=0.25, close_timeout_sec=LIMIT)
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "end-hang-timeout", config=config)
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        wire.queue_reply(END, Reply(action="hang"))
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == "MCP_CALL_TIMEOUT"
        assert exc.fault.tool_name == END
        assert exc.confirmation_sent is False
        assert exc.fault.retryable is True
        assert exc.fault.details.get("exception_type") == "TimeoutError"
        assert len(wire.calls_for(END)) == 1
        assert wire.calls_for(WAIT) == []
    finally:
        await bundle.game_port.aclose()


class _BridgeTimeoutScript(Script):
    """会话边界脚本：同步委托真实感知脚本，`end_turn` 返回合法回执，等待阶段抛 `BridgeTimeoutError`。"""

    def __init__(self, *, confirmed: bool) -> None:
        """记录是否要求二次确认以及尾步调用轨迹。"""
        super().__init__()
        self.confirmed = confirmed
        self.tail_calls: list[tuple[str, dict[str, Any], bool]] = []

    async def call_tool(self, name, args, **kwargs):
        """拦截 `end_turn` 与 `wait_for_next_turn`，其余尾读与同步读调用透传真实感知脚本。"""
        if name in (END, WAIT):
            self.tail_calls.append((name, deepcopy(args), kwargs.get("confirmation_sent", False)))
            if name == END:
                if self.confirmed and "confirm_token" not in args:
                    raw = _confirm_payload(END)
                    return McpToolCallOutcome(
                        McpOutcomeKind.CONFIRM_REQUIRED,
                        END,
                        raw,
                        confirm_required=ConfirmRequiredDTO.model_validate(raw),
                    )
                raw = _end_turn_raw()
                return McpToolCallOutcome(
                    McpOutcomeKind.OK,
                    END,
                    raw,
                    model=EndTurnResultDTO.model_validate(raw),
                )
            raise BridgeTimeoutError("桥接等待超时（会话边界注入）")
        if name == BRIDGE:
            # 尾读基线调用允许携带 confirmation_sent，构造带显式 end_turn_status 的完整原始载荷。
            model = self.models[STATUS].model_copy(
                update={"end_turn_status": _no_blocking_status()},
            )
            raw = model.model_dump(mode="json")
            return McpToolCallOutcome(
                McpOutcomeKind.OK, BRIDGE, raw, model=BridgeStatusDTO.model_validate(raw),
            )
        if name == CAPTURE:
            raw = {"has_pending_capture": False, "stale": False}
            return McpToolCallOutcome(
                McpOutcomeKind.OK, CAPTURE, raw, model=PendingCityCaptureDTO.model_validate(raw),
            )
        return await super().call_tool(name, args, **kwargs)


@pytest.mark.parametrize("confirmed", [False, True], ids=["direct", "confirmed"])
async def test_layer2_t1_public_tail_wait_bridge_timeout_error(monkeypatch, tmp_path, confirmed):
    """`BridgeTimeoutError` 在等待阶段经会话边界上抛：归 `RPC_TIMEOUT` 故障、保留确认位且零重试。"""
    script = _BridgeTimeoutScript(confirmed=confirmed)
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    asset_root = tmp_path / "bridge-timeout"
    asset_root.mkdir(parents=True, exist_ok=True)
    bundle = create_game_adapter(
        config=build_config(default_call_timeout_sec=LIMIT, close_timeout_sec=LIMIT),
        asset_store=DiskStore(asset_root),
    )
    try:
        context = await bundle.game_port.sync_turn_context()
        assert (context.game_id, context.turn_number, context.turn_seq) == ("game-A", TURN, SEQ)
        script.tail_calls.clear()
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == "RPC_TIMEOUT"
        assert exc.fault.tool_name == WAIT
        assert exc.confirmation_sent is confirmed
        assert exc.fault.confirmation_sent is confirmed
        assert exc.fault.retryable is False
        names = [name for name, _, _ in script.tail_calls]
        assert names == ([END, END, WAIT] if confirmed else [END, WAIT])
        assert script.tail_calls[-1][0] == WAIT
        assert script.tail_calls[-1][2] is confirmed
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    "requested",
    [
        pytest.param(SEQ - 1, id="stale-older-seq"),
        pytest.param(SEQ + 1, id="mismatch-newer-seq"),
    ],
)
async def test_layer2_t1_public_tail_explicit_stale_baseline_rejected(monkeypatch, tmp_path, requested):
    """显式传入与可信基线不符的序号：`TAIL_BASELINE_MISMATCH` 且零结束、零等待。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"stale-{requested}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(requested)
        exc = caught.value
        assert exc.fault.code == "TAIL_BASELINE_MISMATCH"
        assert exc.fault.tool_name == END
        assert exc.confirmation_sent is False
        assert exc.fault.retryable is False
        assert wire.tool_names() == [BRIDGE]
        assert wire.calls_for(END) == [] and wire.calls_for(WAIT) == []
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_public_tail_remote_baseline_drift_rejected(monkeypatch, tmp_path):
    """桥接可信基线已推进（10）而调用方仍传旧序号 9：`TAIL_BASELINE_MISMATCH` 且零结束。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "drift")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        bridge_model = wire.world.models[STATUS].model_copy(
            update={"turn_overview_auto_seq": SEQ + 1, "end_turn_status": _no_blocking_status()},
        )
        wire.queue_ok(BRIDGE, bridge_model.model_dump(mode="json"))
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
        exc = caught.value
        assert exc.fault.code == "TAIL_BASELINE_MISMATCH"
        assert exc.fault.tool_name == END
        assert exc.confirmation_sent is False
        assert wire.tool_names() == [BRIDGE]
        assert wire.calls_for(END) == [] and wire.calls_for(WAIT) == []
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize("confirmed", [False, True], ids=["direct", "confirmed"])
async def test_layer2_t1_public_tail_rebuild_new_bundle_reconciles_advanced_turn(
    monkeypatch, tmp_path, confirmed,
):
    """关闭旧 bundle 后经公开工厂重建新实例：同步已推进回合后不重复结束旧回合，累计次数精确对账。"""
    old_bundle, old_wire = _make_bundle(monkeypatch, tmp_path / f"old-{confirmed}")
    new_bundle: GameAdapterBundle | None = None
    try:
        await old_bundle.game_port.sync_turn_context()
        old_wire.reset_calls()
        if confirmed:
            old_wire.queue_ok(END, _confirm_payload(END))
        old_wire.queue_ok(END, _end_turn_raw())
        old_wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 2, ready=True))
        ready = await old_bundle.game_port.end_turn_and_wait_sync(SEQ)
        assert ready.status is TailSyncStatusEnum.NEXT_TURN_READY
        assert (ready.new_turn_number, ready.new_turn_seq) == (TURN + 1, SEQ + 2)
        old_end_calls = len(old_wire.calls_for(END))
        assert old_end_calls == (2 if confirmed else 1)
        assert len(old_wire.calls_for(WAIT)) == 1
        await old_bundle.game_port.aclose()

        # 重建新实例：新连接盘面已推进到回合 13 / 序号 11
        new_wire = TailWire(world=_world())
        new_wire.advance_world(TURN + 1, SEQ + 2)
        new_bundle, new_wire = _make_bundle(
            monkeypatch, tmp_path / f"new-{confirmed}", wire=new_wire,
        )
        synced = await new_bundle.game_port.sync_turn_context()
        assert (synced.turn_number, synced.turn_seq) == (TURN + 1, SEQ + 2)
        assert new_bundle.shortcode_port.resolve_entity("U1", "UNIT") is not None
        assert new_wire.calls_for(END) == [] and new_wire.calls_for(WAIT) == []
        # 旧实例累计 end_turn 次数保持不变，新实例同步不会重复结束旧回合
        assert len(old_wire.calls_for(END)) == old_end_calls

        # 新实例对已推进回合发起一次新的结束：按新基线 11 提交并进入回合 14
        new_wire.queue_ok(END, _end_turn_raw(ended_turn_number=TURN + 1))
        new_wire.queue_ok(WAIT, _wait_raw(seq=SEQ + 3, ready=True, turn=TURN + 1))
        next_ready = await new_bundle.game_port.end_turn_and_wait_sync(SEQ + 2)
        assert next_ready.status is TailSyncStatusEnum.NEXT_TURN_READY
        assert (next_ready.new_turn_number, next_ready.new_turn_seq) == (TURN + 2, SEQ + 3)
        assert new_wire.calls_for(END) == [{"auto_skip_ready_units": True}]
        assert new_wire.calls_for(WAIT) == [{
            "after_turn_seq": SEQ + 2,
            "interrupt_on_diplo_prompt": True,
            "timeout_sec": 60.0,
        }]
        # 累计 end_turn 调用次数：旧实例旧回合 + 新实例新回合，无重复结束
        cumulative = len(old_wire.calls_for(END)) + len(new_wire.calls_for(END))
        assert cumulative == old_end_calls + 1
    finally:
        if new_bundle is not None:
            await new_bundle.game_port.aclose()
        await old_bundle.game_port.aclose()


# =============================================================================
# 六、 HTTP 凭据与确认令牌日志脱敏扫描（严禁空转）
# =============================================================================


_HTTP_TOKEN = "http-confirm-token-7Q2W"
_HTTP_AUTH_SECRET = "http-auth-bearer-secret-9R4T"
_HTTP_AUTH_FULL = f"Bearer {_HTTP_AUTH_SECRET}"
_HTTP_API_KEY = "http-api-key-secret-5U6V"
_HTTP_CUSTOM = "http-custom-header-secret-3X8Y"
_HTTP_URL_PASS = "http-url-password-secret-2Z1A"
_HTTP_EXTRA = "http-extra-secret-4B5C"
_HTTP_URL = f"https://user:{_HTTP_URL_PASS}@offline.invalid/mcp"
_HTTP_SECRETS: tuple[str, ...] = (
    _HTTP_TOKEN,
    _HTTP_AUTH_FULL,
    _HTTP_AUTH_SECRET,
    _HTTP_API_KEY,
    _HTTP_CUSTOM,
    _HTTP_URL_PASS,
    _HTTP_EXTRA,
)
_HTTP_TOOL_NAMES: tuple[str, ...] = (
    BRIDGE, OVERVIEW_TOOL, INTEL, META, MAP, STATES, NOTES, END,
)


def _http_world_payloads() -> dict[str, dict[str, Any]]:
    """构造离线 HTTP Mock 服务端使用的同步只读载荷集合。"""
    world = _world()
    bridge = world.models[STATUS].model_copy(update={"end_turn_status": _no_blocking_status()})
    map_payload = world.page({"page": 1, "page_size": 200}).model_dump(mode="json")
    return {
        BRIDGE: bridge.model_dump(mode="json"),
        OVERVIEW_TOOL: world.models[OVERVIEW].model_dump(mode="json"),
        INTEL: world.models[INTEL].model_dump(mode="json"),
        META: world.models[META].model_dump(mode="json"),
        MAP: map_payload,
        STATES: world.models[STATES].model_dump(mode="json"),
        NOTES: world.models[NOTES].model_dump(mode="json"),
    }


def _http_client_factory(
    handler: Any,
) -> Any:
    """构造仅绑定离线 `httpx2.MockTransport` 的真实 `httpx2.AsyncClient` 工厂。"""
    def _factory(headers: Any = None, timeout: Any = None, auth: Any = None) -> httpx2.AsyncClient:
        """返回保留请求头与超时参数的离线 `AsyncClient`，绝不发起外网连接。"""
        kwargs: dict[str, Any] = {"transport": httpx2.MockTransport(handler)}
        if headers is not None:
            kwargs["headers"] = headers
        if timeout is not None:
            kwargs["timeout"] = timeout
        if auth is not None:
            kwargs["auth"] = auth
        return httpx2.AsyncClient(**kwargs)

    return _factory


async def test_layer2_t1_public_tail_http_credentials_and_confirm_token_log_redaction(
    monkeypatch, tmp_path, caplog, capfd,
):
    """离线 HTTP 传输 + 真实写确认内核：捕获非空生产日志，全出口零凭据/令牌明文且占位符生效。"""
    payloads = _http_world_payloads()
    recorded_calls: list[tuple[str, dict[str, Any]]] = []

    def _handler(request: httpx2.Request) -> httpx2.Response:
        """仅在内存中响应 MCP 握手、工具清单与工具调用，并在确认后回显全部敏感值构造故障。"""
        if request.method == "POST":
            payload = json.loads(request.content.decode("utf-8"))
            method = payload.get("method")
            if method == "initialize":
                return httpx2.Response(
                    200,
                    headers={
                        "content-type": "application/json",
                        "mcp-session-id": "offline-http-redaction-session",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": payload["id"],
                        "result": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "offline-http-mock", "version": "0.0.0"},
                        },
                    },
                )
            if method == "notifications/initialized":
                return httpx2.Response(202)
            if method == "tools/list":
                return httpx2.Response(
                    200,
                    headers={"content-type": "application/json"},
                    json={
                        "jsonrpc": "2.0",
                        "id": payload["id"],
                        "result": {
                            "tools": [
                                {"name": name, "inputSchema": {"type": "object", "properties": {}}}
                                for name in _HTTP_TOOL_NAMES
                            ],
                        },
                    },
                )
            if method == "tools/call":
                params = payload.get("params", {})
                name = params.get("name")
                args = params.get("arguments") or {}
                recorded_calls.append((name, deepcopy(args)))
                if name in payloads:
                    body = payloads[name]
                    return httpx2.Response(
                        200,
                        headers={"content-type": "application/json"},
                        json={
                            "jsonrpc": "2.0",
                            "id": payload["id"],
                            "result": {
                                "content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}],
                                "structuredContent": body,
                                "isError": False,
                            },
                        },
                    )
                if name == END:
                    if "confirm_token" not in args:
                        confirm = _confirm_payload(END, token=_HTTP_TOKEN)
                        return httpx2.Response(
                            200,
                            headers={"content-type": "application/json"},
                            json={
                                "jsonrpc": "2.0",
                                "id": payload["id"],
                                "result": {
                                    "content": [{"type": "text", "text": json.dumps(confirm, ensure_ascii=False)}],
                                    "structuredContent": confirm,
                                    "isError": False,
                                },
                            },
                        )
                    leaky_message = (
                        f"上游故障 Authorization: {_HTTP_AUTH_FULL}; "
                        f"X-Api-Key: {_HTTP_API_KEY}; "
                        f"X-Bridge-Private-Secret: {_HTTP_CUSTOM}; "
                        f"confirm_token={_HTTP_TOKEN}; url={_HTTP_URL}; extra={_HTTP_EXTRA}"
                    )
                    error_body = {
                        "ok": False,
                        "code": "BRIDGE_UNAVAILABLE",
                        "message": leaky_message,
                        "details": {"echo": f"{_HTTP_API_KEY} {_HTTP_CUSTOM} {_HTTP_TOKEN}"},
                    }
                    return httpx2.Response(
                        200,
                        headers={"content-type": "application/json"},
                        json={
                            "jsonrpc": "2.0",
                            "id": payload["id"],
                            "result": {
                                "content": [
                                    {"type": "text", "text": json.dumps(error_body, ensure_ascii=False)},
                                ],
                                "isError": True,
                            },
                        },
                    )
                return httpx2.Response(404)
            return httpx2.Response(404)
        if request.method in {"GET", "DELETE"}:
            return httpx2.Response(405)
        return httpx2.Response(500)

    monkeypatch.setattr(mcp_session, "create_mcp_http_client", _http_client_factory(_handler))
    http_config = StreamableHttpTransportConfig(
        url=_HTTP_URL,
        headers={
            "Authorization": _HTTP_AUTH_FULL,
            "X-Api-Key": _HTTP_API_KEY,
            "X-Bridge-Private-Secret": _HTTP_CUSTOM,
        },
    )
    config = GameAdapterTransportConfig(
        transport="streamable-http",
        streamable_http=http_config,
        extra_secret_values=(_HTTP_EXTRA,),
        default_call_timeout_sec=LIMIT,
        close_timeout_sec=LIMIT,
    )
    for secret in (_HTTP_URL_PASS, _HTTP_AUTH_FULL, _HTTP_AUTH_SECRET, _HTTP_API_KEY, _HTTP_CUSTOM, _HTTP_EXTRA):
        assert secret in config.collect_secret_values()

    assets_root = tmp_path / "http-assets"
    assets_root.mkdir()
    caplog.clear()
    caplog.set_level(logging.INFO)
    capfd.readouterr()

    bundle = create_game_adapter(config=config, asset_store=DiskStore(assets_root))
    try:
        context = await bundle.game_port.sync_turn_context()
        assert (context.game_id, context.turn_number, context.turn_seq) == ("game-A", TURN, SEQ)
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.end_turn_and_wait_sync(SEQ)
    finally:
        await bundle.game_port.aclose()

    exc = caught.value
    assert exc.fault.code == "BRIDGE_UNAVAILABLE"
    assert exc.fault.tool_name == END
    assert exc.confirmation_sent is True
    assert exc.fault.confirmation_sent is True
    end_attempts = [args for name, args in recorded_calls if name == END]
    assert len(end_attempts) == 2
    assert "confirm_token" not in end_attempts[0]
    assert end_attempts[1]["confirm_token"] == _HTTP_TOKEN

    captured = capfd.readouterr()
    records = list(caplog.records)
    # 非空生产日志：httpx2 真实请求日志与写确认内核警告日志均经生产路径发出
    assert len(records) > 0, "未捕获到任何生产日志记录"
    logger_names = {record.name for record in records}
    assert "httpx2" in logger_names
    assert WRITE_CONFIRM_LOGGER in logger_names
    test_file = Path(__file__).resolve()
    for record in records:
        assert Path(record.pathname).resolve() != test_file, "日志不得由测试文件自身伪造"
    httpx_records = [record for record in records if record.name == "httpx2"]
    assert any(record.levelno == logging.INFO for record in httpx_records)
    assert any("offline.invalid/mcp" in record.getMessage() for record in httpx_records)
    kernel_records = [record for record in records if record.name == WRITE_CONFIRM_LOGGER]
    assert any(
        record.levelno == logging.WARNING
        and "CONFIRM_CALL" in record.getMessage()
        and "BRIDGE_UNAVAILABLE" in record.getMessage()
        for record in kernel_records
    )

    # 脱敏占位符真实生效：httpx2 端点日志与异常各出口均出现 ***REDACTED***
    assert REDACTED_PLACEHOLDER == "***REDACTED***"
    assert "***REDACTED***" in caplog.text
    assert httpx_records
    assert all(REDACTED_PLACEHOLDER in record.getMessage() for record in httpx_records)
    assert REDACTED_PLACEHOLDER in str(exc)
    assert REDACTED_PLACEHOLDER in exc.fault.model_dump_json()
    assert REDACTED_PLACEHOLDER in str(exc.details["echo"])

    # 全出口零明文：异常消息/详情/故障 JSON、日志文本与进程输出
    record_texts = [record.getMessage() for record in records]
    record_texts.extend(record.exc_text or "" for record in records)
    surfaces: dict[str, str] = {
        "str(exc)": str(exc),
        "exc.message": exc.message,
        "exc.details": json.dumps(exc.details, ensure_ascii=False, default=str),
        "exc.fault.model_dump_json()": exc.fault.model_dump_json(),
        "exc.to_dict()": json.dumps(exc.to_dict(), ensure_ascii=False, default=str),
        "caplog.text": caplog.text,
        "records": "\n".join(record_texts),
        "stdout": captured.out,
        "stderr": captured.err,
    }
    leaks = [
        f"{surface_name}:{secret}"
        for surface_name, text in surfaces.items()
        for secret in _HTTP_SECRETS
        if secret in text
    ]
    assert leaks == [], f"检测到凭据或确认令牌明文泄漏: {leaks}"

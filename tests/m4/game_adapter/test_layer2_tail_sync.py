"""通过真实操作锁和确认内核验证结束回合、去重和续等。"""

from __future__ import annotations

import asyncio
from collections import deque
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

import pytest

from civ5_agent_console.mcp_server.errors import BridgeTimeoutError
from civ5_agent_console.orchestrator.game_adapter import layer2_state
from civ5_agent_console.orchestrator.game_adapter.layer2_snapshots import SnapshotOperations
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.layer2_tail_reads import TailReadOperations
from civ5_agent_console.orchestrator.game_adapter.layer2_tail_sync import TailSyncOperations
from civ5_agent_console.orchestrator.game_adapter.layer2_write_confirm import WriteConfirmationKernel
from civ5_agent_console.orchestrator.game_adapter.layer2_write_exec import (
    WRITE_COMMAND_ROUTES,
    CommandExecutionOperations,
)
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionStateEnum
from civ5_agent_console.orchestrator.game_adapter.protocol import (
    McpOutcomeKind,
    McpToolCallOutcome,
    build_adapter_fault_error,
)
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.actions import EndTurnResultDTO
from civ5_agent_console.schemas.orchestrator import AtomicGameCommandDTO, TailSyncStatusEnum

from .test_layer0_session_unit import build_config
from .test_layer1_perception_unit import META, NOTES, STATES, DiskStore, Gate
from .test_layer2_shared import Script
from .test_layer2_tail_reads import BRIDGE, CAPTURE, MODELS, OVERVIEW, PROMPT, WAIT, _blocked, _bridge, _pending, _status
from .test_layer2_write_confirm import _make_confirm_reply

END = "end_turn"
E4_TOOL = "set_research_tech"
TOKEN = "e5-confirmation-fixture"
SEQ = 9
TURN = 12


class Clock:
    """使用受控单调时间，记录每次节流并同步推进预算。"""

    def __init__(self) -> None:
        """从非零时刻起步，便于检查绝对截止时间。"""
        self.now = 16.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        """返回最近一次人为推进的时间。"""
        return self.now

    async def sleep(self, delay: float) -> None:
        """记录实际节流片长，不依赖操作系统调度精度。"""
        self.sleeps.append(delay)
        self.now += delay


class SyncScript(Script):
    """回放收尾和 E4 调用，普通感知与快照沿用共享夹具。"""

    def __init__(self, config) -> None:
        """独立记录工具顺序、参数、确认位和待回放步骤。"""
        super().__init__()
        self.config = config
        self.steps = deque()
        self.tail_calls = []

    async def call_tool(self, name, args, **options):
        """区分感知读取和收尾请求，为写入和等待提供可取消的屏障。"""
        if "confirmation_sent" not in options and name not in (END, WAIT, E4_TOOL, PROMPT, CAPTURE):
            return await super().call_tool(name, args, **options)
        self.tail_calls.append((name, deepcopy(args), options))
        assert self.steps, f"未预期的下行 {name}"
        expected, response, gate, disconnect = self.steps.popleft()
        assert name == expected
        if gate is not None:
            await gate.block()
        if disconnect:
            self.state = McpSessionStateEnum.FAULTED
        if isinstance(response, BaseException):
            raise response
        return response

    def queue(self, name, raw, *, gate=None, model=None) -> None:
        """从原文独立解析 DTO，并支持保留用于故障注入的矛盾模型。"""
        if model is None:
            schema = EndTurnResultDTO if name == END else MODELS[name]
            model = schema.model_validate(raw)
        self.steps.append((name, McpToolCallOutcome(McpOutcomeKind.OK, name, raw, model=model), gate, False))

    def queue_response(self, name, response, *, gate=None, disconnect=False) -> None:
        """注入挑战、传输异常或挂起的调用以覆盖写入边界。"""
        self.steps.append((name, response, gate, disconnect))

    def queue_end(self, *, confirm=False, blocked=False, baseline=SEQ, turn=TURN) -> None:
        """登记一次可信基线及一次提交，可选确认挑战或受控阻塞。"""
        self.queue(BRIDGE, _bridge(turn_overview_auto_seq=baseline))
        if confirm:
            self.queue_response(END, _make_confirm_reply(END, risk_category="END_TURN", token=TOKEN))
        raw = {
            "turn_ended": not blocked,
            "ended_turn_number": turn,
            "status": "BLOCKED" if blocked else "WAITING_NEXT_TURN",
            "auto_skipped_unit_ids": [17] if blocked else [],
        }
        if blocked:
            raw["blocking_info"] = _blocked(notification_summary="结束回执")
        self.queue(END, raw)

    def queue_scan(self, *, blocked) -> None:
        """回放阻塞状态和待决占领，以验证清障重扫。"""
        status = _blocked(notification_summary="重扫") if blocked else _status()
        self.queue(BRIDGE, _bridge(turn_overview_auto_seq=SEQ, end_turn_status=status))
        self.queue(CAPTURE, {"has_pending_capture": False})

    def assert_trace(self, *tools) -> None:
        """核对每次下行及其确认位，并检查脚本已耗尽。"""
        assert not self.steps
        assert [(name, options.get("confirmation_sent")) for name, _, options in self.tail_calls] == list(tools)


@dataclass
class Rig:
    """让两个真实写入通道共用同一状态、传输和隔离台账。"""

    state: AdapterState
    script: SyncScript
    kernel: WriteConfirmationKernel
    sync: TailSyncOperations
    e4: CommandExecutionOperations
    clock: Clock


@pytest.fixture
async def rig(monkeypatch, tmp_path):
    """先完成实际感知同步，再清空初始化下行以便精确断言。"""
    config = build_config()
    script = SyncScript(config)
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda _: script)
    state = AdapterState(config=config, asset_store=DiskStore(tmp_path))
    await state.synchronize()
    assert (state.require_turn().turn_number, state.require_turn().turn_seq) == (TURN, SEQ)
    script.calls.clear()
    kernel = WriteConfirmationKernel(state)
    clock = Clock()
    sync = TailSyncOperations(state, kernel, monotonic_clock=clock, sleep_fn=clock.sleep,
                              heartbeat_poll_interval_sec=0.125)
    return Rig(state, script, kernel, sync, CommandExecutionOperations(state, kernel), clock)


def _wait(*, seq=SEQ, ready=False, prompt=False, turn=TURN) -> dict[str, Any]:
    """生成有显式等待标志的原文，就绪时附带推进后的概览。"""
    raw = {"synced": ready, "interrupted_by_diplo_prompt": prompt, "turn_seq": seq, "runtime_mode": "MOCK"}
    if ready:
        raw["overview"] = {"turn_number": turn + 1, "player_civ": "罗马", "active_player_id": 1}
    return raw


def _advance_overview(script: SyncScript) -> None:
    """推进感知夹具的回合、序号和相关只读子视图。"""
    for name, values in (
        (BRIDGE, {"turn_overview_auto_seq": SEQ + 1}),
        (OVERVIEW, {"turn_number": TURN + 1}),
        (META, {"current_turn": TURN + 1}),
        (NOTES, {"turn_number": TURN + 1}),
        (STATES, {"turn": TURN + 1}),
    ):
        script.models[name] = script.models[name].model_copy(update=values)


def _research() -> AtomicGameCommandDTO:
    """使用合法科研命令进入 E4 的真实操作和隔离守卫。"""
    return AtomicGameCommandDTO(
        command_id="tail-sync-e4", category=WRITE_COMMAND_ROUTES[E4_TOOL].category,
        mcp_tool_name=E4_TOOL, params={"tech": 4},
    )


async def _start(invoke):
    """等子任务到达首次挂起，确保后续操作按指定顺序加入共享锁。"""
    started = asyncio.Event()

    async def run():
        """发出启动信号并在同一任务内进入待测入口。"""
        started.set()
        return await invoke()

    task = asyncio.create_task(run())
    await started.wait()
    return task


@pytest.mark.parametrize(
    "bad_poll", [True, 0, -1, "0.05", float("inf"), float("nan"), 10**400],
    ids=["bool", "zero", "negative", "text", "infinite", "nan", "overflow"],
)
async def test_constructor_rejects_bad_poll(rig, bad_poll):
    """节流间隔必须能表示为正的有限浮点数。"""
    with pytest.raises(ValueError):
        TailSyncOperations(rig.state, rig.kernel, heartbeat_poll_interval_sec=bad_poll)


async def test_constructor_requires_same_state(rig, tmp_path):
    """写确认和只读端口都必须绑定到同一把操作锁。"""
    other = AdapterState(config=build_config(), asset_store=DiskStore(tmp_path))
    with pytest.raises(TypeError):
        TailSyncOperations(object(), rig.kernel)
    with pytest.raises(TypeError):
        TailSyncOperations(rig.state, object())
    with pytest.raises(TypeError):
        TailSyncOperations(rig.state, rig.kernel, reads=object())
    with pytest.raises(ValueError):
        TailSyncOperations(other, rig.kernel)
    with pytest.raises(ValueError):
        TailSyncOperations(rig.state, rig.kernel, reads=TailReadOperations(other))
    TailSyncOperations(rig.state, rig.kernel, reads=TailReadOperations(rig.state))


@pytest.mark.parametrize(
    ("baseline", "auto_skip", "timeout"),
    [(True, True, 1), (-1, True, 1), ("9", True, 1), (None, 1, 1), (None, True, False),
     (None, True, 0), (None, True, float("inf")), (None, True, float("nan"))],
)
async def test_validation_precedes_lock(rig, baseline, auto_skip, timeout):
    """持锁且未关闭时验证非法入参立即失败，零下行。"""
    async with rig.state.operation(), asyncio.timeout(2):
        with pytest.raises(ValueError):
            await rig.sync.end_turn_and_wait_sync(baseline, auto_skip_ready_units=auto_skip, wait_timeout_sec=timeout)
    rig.script.assert_trace()


async def test_trusted_baseline_rejects_explicit_stale_sequence(rig):
    """显式序号只能等于可信桥接基线，即使等于本地旧序号也必须先拒绝。"""
    rig.script.queue(BRIDGE, _bridge(turn_overview_auto_seq=SEQ + 1))
    with pytest.raises(GameAdapterFaultError) as error:
        await rig.sync.end_turn_and_wait_sync(SEQ)
    assert error.value.fault.code == "TAIL_BASELINE_MISMATCH"
    rig.script.assert_trace((BRIDGE, False))


@pytest.mark.parametrize("confirmed", [False, True])
async def test_ready_preserves_arguments_and_closes_old_index(rig, confirmed):
    """核对首发和确认的原参数，并验证 READY 清除旧索引且副本无共享列表。"""
    assert rig.state.resolve_entity(7, "UNIT") is not None
    rig.script.queue_end(confirm=confirmed, baseline=SEQ + 2)
    rig.script.queue(WAIT, _wait(seq=SEQ + 3, ready=True))

    ready = await rig.sync.end_turn_and_wait_sync(None, auto_skip_ready_units=False, wait_timeout_sec=3)
    assert (ready.status, ready.new_turn_number, ready.new_turn_seq) == (
        TailSyncStatusEnum.NEXT_TURN_READY, TURN + 1, SEQ + 3,
    )
    repeated = await rig.sync.end_turn_and_wait_sync(SEQ + 2)
    implicit = await rig.sync.end_turn_and_wait_sync(None)
    assert ready == repeated == implicit
    assert ready is not repeated and repeated.remaining_blockers is not implicit.remaining_blockers
    assert not rig.state.format_index_markdown()
    assert rig.state.resolve_entity(7, "UNIT") is None
    with pytest.raises(ValueError):
        rig.state.require_turn()
    with pytest.raises(GameAdapterFaultError):
        await rig.sync.end_turn_and_wait_sync(SEQ)

    trace = [(BRIDGE, False), (END, False)]
    expected_arguments = [{"auto_skip_ready_units": False}]
    if confirmed:
        trace.append((END, True))
        expected_arguments.append({"auto_skip_ready_units": False, "confirm_token": TOKEN})
    rig.script.assert_trace(*trace, (WAIT, confirmed))
    assert [args for tool, args, _ in rig.script.tail_calls if tool == END] == expected_arguments
    _, args, options = rig.script.tail_calls[-1]
    assert args == {"after_turn_seq": SEQ + 2, "interrupt_on_diplo_prompt": True, "timeout_sec": 3.0}
    assert options["timeout_sec"] > args["timeout_sec"]


@pytest.mark.parametrize("resync", [None, "same-game", "new-game"])
async def test_queued_duplicates_share_ready_even_if_sync_runs_first(rig, resync):
    """将外层同步排在重复请求之前，验证旧请求只获取独立的 READY 回执。"""
    gate = Gate()
    rig.script.queue_end()
    rig.script.queue(WAIT, _wait(seq=SEQ + 1, ready=True), gate=gate)
    async with asyncio.timeout(3):
        first = asyncio.create_task(rig.sync.end_turn_and_wait_sync(SEQ))
        await gate.entered.wait()
        sync = None
        if resync is not None:
            _advance_overview(rig.script)
            sync = await _start(lambda: rig.state.synchronize("game-B" if resync == "new-game" else None))
        duplicates = [await _start(lambda seq=seq: rig.sync.end_turn_and_wait_sync(seq))
                      for seq in (SEQ, None, SEQ, None)]
        mismatched = await _start(lambda: rig.sync.end_turn_and_wait_sync(SEQ + 1))
        gate.release.set()
        if sync is not None:
            await sync
        ready = await first
        results = await asyncio.gather(*duplicates)
        with pytest.raises(GameAdapterFaultError):
            await mismatched
    assert all(result == ready and result is not ready for result in results)
    assert len({id(result.remaining_blockers) for result in [ready, *results]}) == 5
    rig.script.assert_trace((BRIDGE, False), (END, False), (WAIT, False))

    if resync is not None:
        rig.script.queue(BRIDGE, _bridge(turn_overview_auto_seq=SEQ + 1))
        with pytest.raises(GameAdapterFaultError) as error:
            await rig.sync.end_turn_and_wait_sync(SEQ)
        assert error.value.fault.code == "TAIL_BASELINE_MISMATCH"
        rig.script.assert_trace((BRIDGE, False), (END, False), (WAIT, False), (BRIDGE, False))


@pytest.mark.parametrize("change", ["advance", "load", "new-game", "branch"])
async def test_stale_queued_request_has_no_downstream(rig, change):
    """在队首改变已同步身份，验证缺少同回合 READY 的旧请求止于锁边界。"""
    async def change_turn():
        """模拟外层真实同步、读档或明确切断分支。"""
        if change == "load":
            await SnapshotOperations(rig.state).load_turn_snapshot(rig.script.requested)
        elif change == "branch":
            async with rig.state.operation():
                rig.state.invalidate(new_branch=True)
        else:
            if change == "advance":
                _advance_overview(rig.script)
            await rig.state.synchronize("game-B" if change == "new-game" else None)

    async with asyncio.timeout(3):
        async with rig.state.operation():
            replace_turn = await _start(change_turn)
            stale = await _start(lambda: rig.sync.end_turn_and_wait_sync(None))
        await replace_turn
        with pytest.raises(GameAdapterFaultError) as error:
            await stale
    assert error.value.fault.code == ("STALE_TAIL_TURN" if change == "advance" else "STALE_BRANCH")
    rig.script.assert_trace()


async def test_new_branch_same_identity_numbers_do_not_reuse_ready(rig):
    """读档后即使局名、回合号、序号相同，也须使用新分支自己的收尾记录。"""
    rig.script.queue_end()
    rig.script.queue(WAIT, _wait(seq=SEQ + 1, ready=True))
    await rig.sync.end_turn_and_wait_sync(SEQ)
    old_branch = rig.state._branch
    await SnapshotOperations(rig.state).load_turn_snapshot(rig.script.requested)
    await rig.state.synchronize()
    assert rig.state.require_turn().branch is not old_branch
    rig.script.queue_end()
    rig.script.queue(WAIT, _wait(seq=SEQ + 1, ready=True))
    assert (await rig.sync.end_turn_and_wait_sync(SEQ)).status is TailSyncStatusEnum.NEXT_TURN_READY
    rig.script.assert_trace(*([(BRIDGE, False), (END, False), (WAIT, False)] * 2))


async def test_closed_adapter_rejects_queued_and_new_requests(rig):
    """关闭开始后拒绝排队者和新请求，两者都不触发收尾下行。"""
    async with asyncio.timeout(3):
        async with rig.state.operation():
            queued = await _start(lambda: rig.sync.end_turn_and_wait_sync(None))
            close = await _start(rig.state.aclose)
        for invoke in (lambda: queued, lambda: rig.sync.end_turn_and_wait_sync(None)):
            with pytest.raises(GameAdapterFaultError) as error:
                await invoke()
            assert error.value.fault.code == "ADAPTER_UNAVAILABLE"
        await close
    rig.script.assert_trace()


@pytest.mark.parametrize("confirmed", [False, True])
async def test_blocked_rescans_then_allows_one_new_submission(rig, confirmed):
    """受控阻塞不等待，重扫确认清障并校验基线后才给出下一次提交资格。"""
    rig.script.queue_end(confirm=confirmed, blocked=True)
    rig.script.queue_scan(blocked=True)
    blocked = await rig.sync.end_turn_and_wait_sync(SEQ)
    assert blocked.status is TailSyncStatusEnum.BLOCKED_NOT_ENDED
    assert [item.description for item in blocked.remaining_blockers] == ["结束回执"]
    assert rig.state.resolve_entity(7, "UNIT") is None
    assert rig.state.require_turn().turn_seq == SEQ
    blocked.remaining_blockers.clear()

    rig.script.queue_scan(blocked=True)
    still_blocked = await rig.sync.end_turn_and_wait_sync(None)
    assert still_blocked.status is TailSyncStatusEnum.BLOCKED_NOT_ENDED
    assert [item.description for item in still_blocked.remaining_blockers] == ["重扫"]

    rig.script.queue_scan(blocked=False)
    rig.script.queue(BRIDGE, _bridge(turn_overview_auto_seq=SEQ))
    with pytest.raises(GameAdapterFaultError) as error:
        await rig.sync.end_turn_and_wait_sync(SEQ - 1)
    assert (error.value.fault.code, error.value.confirmation_sent) == ("TAIL_BASELINE_MISMATCH", confirmed)

    rig.script.queue_scan(blocked=False)
    rig.script.queue_end()
    rig.script.queue(WAIT, _wait(seq=SEQ + 1, ready=True))
    assert (await rig.sync.end_turn_and_wait_sync(SEQ)).status is TailSyncStatusEnum.NEXT_TURN_READY
    first_write = [(END, False)] + ([(END, True)] if confirmed else [])
    scan = [(BRIDGE, confirmed), (CAPTURE, confirmed)]
    rig.script.assert_trace(
        (BRIDGE, False), *first_write, *scan, *scan, *scan, (BRIDGE, False),
        *scan, (BRIDGE, False), (END, False), (WAIT, False),
    )


@pytest.mark.parametrize("requested", [None, SEQ])
@pytest.mark.parametrize("confirmed", [False, True])
async def test_blocked_clearance_rejects_baseline_drift(rig, requested, confirmed):
    """清障后可信序号从 9 变为 10 时，显式和隐式重入都拒绝重新提交。"""
    rig.script.queue_end(confirm=confirmed, blocked=True)
    rig.script.queue_scan(blocked=True)
    blocked = await rig.sync.end_turn_and_wait_sync(SEQ)
    assert blocked.status is TailSyncStatusEnum.BLOCKED_NOT_ENDED

    rig.script.queue_scan(blocked=False)
    rig.script.queue(BRIDGE, _bridge(turn_overview_auto_seq=SEQ + 1))
    with pytest.raises(GameAdapterFaultError) as error:
        await rig.sync.end_turn_and_wait_sync(requested)

    assert (error.value.fault.code, error.value.confirmation_sent) == ("TAIL_BASELINE_MISMATCH", confirmed)
    first_write = [(END, False)] + ([(END, True)] if confirmed else [])
    scan = [(BRIDGE, confirmed), (CAPTURE, confirmed)]
    rig.script.assert_trace((BRIDGE, False), *first_write, *scan, *scan, (BRIDGE, False))


@pytest.mark.parametrize("stage", ["rescan", "baseline"])
async def test_confirmed_blocked_reentry_read_fault_preserves_confirmation(rig, stage):
    """确认后二发受阻时，重扫或清障后读取超时都保留确认位并禁止重发。"""
    rig.script.queue_end(confirm=True, blocked=True)
    rig.script.queue_scan(blocked=True)
    blocked = await rig.sync.end_turn_and_wait_sync(SEQ)
    assert blocked.status is TailSyncStatusEnum.BLOCKED_NOT_ENDED

    scan = [(BRIDGE, True), (CAPTURE, True)]
    retry_trace = [(BRIDGE, True)]
    if stage == "baseline":
        rig.script.queue_scan(blocked=False)
        retry_trace = [*scan, (BRIDGE, False)]
    rig.script.queue_response(BRIDGE, TimeoutError("收尾重入读取超时"))
    with pytest.raises(GameAdapterFaultError) as error:
        await rig.sync.end_turn_and_wait_sync(None)

    fault = error.value.fault
    assert (fault.code, fault.tool_name, error.value.confirmation_sent) == ("MCP_CALL_TIMEOUT", BRIDGE, True)
    assert fault.retryable is False
    rig.script.assert_trace((BRIDGE, False), (END, False), (END, True), *scan, *retry_trace)


async def test_multiple_prompts_resume_at_original_baseline(rig):
    """不同外交弹窗、错误基线和最终就绪均不触发二次结束或代答。"""
    rig.script.queue_end(confirm=True)
    rig.script.queue(WAIT, _wait(seq=SEQ + 1, prompt=True))
    rig.script.queue(PROMPT, _pending("第一份提案"))
    first = await rig.sync.end_turn_and_wait_sync(None)
    assert first.status is TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED
    assert first.diplo_prompt.offer_summary == "第一份提案"
    with pytest.raises(GameAdapterFaultError) as error:
        await rig.sync.end_turn_and_wait_sync(SEQ + 1)
    assert error.value.fault.code == "TAIL_BASELINE_MISMATCH"
    assert error.value.confirmation_sent is True

    rig.script.queue(WAIT, _wait(seq=SEQ + 2, prompt=True))
    rig.script.queue(PROMPT, _pending("第二份提案"))
    second = await rig.sync.end_turn_and_wait_sync(SEQ)
    assert second.status is TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED
    assert second.diplo_prompt.prompt_id != first.diplo_prompt.prompt_id
    rig.script.queue(WAIT, _wait(seq=SEQ + 2, ready=True))
    assert (await rig.sync.end_turn_and_wait_sync(None)).status is TailSyncStatusEnum.NEXT_TURN_READY
    rig.script.assert_trace(
        (BRIDGE, False), (END, False), (END, True), (WAIT, True), (PROMPT, True),
        (WAIT, True), (PROMPT, True), (WAIT, True),
    )
    assert [args["after_turn_seq"] for name, args, _ in rig.script.tail_calls if name == WAIT] == [SEQ] * 3


async def test_heartbeat_polls_with_remaining_budget_and_resumes(rig):
    """合法心跳分片耗尽后开启新预算，但沿用同一次提交已确认的事实。"""
    rig.script.queue_end(confirm=True)
    for _ in range(3):
        rig.script.queue(WAIT, _wait())
    expired = await rig.sync.end_turn_and_wait_sync(SEQ, wait_timeout_sec=0.3125)
    assert expired.status is TailSyncStatusEnum.WAIT_HEARTBEAT_TIMEOUT
    assert rig.clock.sleeps == [0.125, 0.125, 0.0625]
    rig.script.queue(WAIT, _wait(seq=SEQ + 1, ready=True))
    assert (await rig.sync.end_turn_and_wait_sync(None, wait_timeout_sec=2)).status is TailSyncStatusEnum.NEXT_TURN_READY
    rig.script.assert_trace((BRIDGE, False), (END, False), (END, True), *([(WAIT, True)] * 4))
    waits = [args for name, args, _ in rig.script.tail_calls if name == WAIT]
    assert [args["timeout_sec"] for args in waits] == [0.3125, 0.1875, 0.0625, 2.0]
    assert all(args["after_turn_seq"] == SEQ for args in waits)


@pytest.mark.parametrize(
    ("fault", "code"),
    [(BridgeTimeoutError("真实桥接超时"), "RPC_TIMEOUT"),
     (build_adapter_fault_error(code="RPC_TIMEOUT", message="L0 超时", tool_name=WAIT), "RPC_TIMEOUT"),
     (TimeoutError("传输超时"), "MCP_CALL_TIMEOUT")],
)
async def test_wait_fault_propagates_and_is_resumable(rig, fault, code):
    """真实超时进入故障通道，续等保留原确认位且不重发。"""
    rig.script.queue_end(confirm=True)
    rig.script.queue_response(WAIT, fault)
    with pytest.raises(GameAdapterFaultError) as error:
        await rig.sync.end_turn_and_wait_sync(None)
    assert (error.value.fault.code, error.value.confirmation_sent) == (code, True)
    assert rig.clock.sleeps == []
    rig.script.queue(WAIT, _wait(seq=SEQ + 1, ready=True))
    assert (await rig.sync.end_turn_and_wait_sync(SEQ)).status is TailSyncStatusEnum.NEXT_TURN_READY
    rig.script.assert_trace((BRIDGE, False), (END, False), (END, True), (WAIT, True), (WAIT, True))


@pytest.mark.parametrize("stage", [WAIT, PROMPT])
async def test_wait_fault_or_prompt_reread_failure_retains_confirmation(rig, stage):
    """非法等待组合或确认后补读故障仍保留 WAITING，并报告真实确认位。"""
    rig.script.queue_end(confirm=True)
    rig.script.queue(WAIT, _wait(seq=SEQ + 1, prompt=stage == PROMPT))
    wait_trace = [(WAIT, True)]
    if stage == PROMPT:
        rig.script.queue_response(PROMPT, EOFError("补读失败"))
        wait_trace.append((PROMPT, True))
    with pytest.raises(GameAdapterFaultError) as error:
        await rig.sync.end_turn_and_wait_sync(None)
    assert error.value.fault.tool_name == stage
    assert error.value.confirmation_sent is True
    rig.script.queue(WAIT, _wait(seq=SEQ + 1, ready=True))
    assert (await rig.sync.end_turn_and_wait_sync(SEQ)).status is TailSyncStatusEnum.NEXT_TURN_READY
    rig.script.assert_trace((BRIDGE, False), (END, False), (END, True), *wait_trace, (WAIT, True))


@pytest.mark.parametrize("stage", [WAIT, PROMPT])
async def test_cancelled_wait_or_prompt_reread_is_resumable(rig, stage):
    """取消向上传播，已提交待续等的记录继续阻止第二次结束。"""
    gate = Gate()
    rig.script.queue_end(confirm=True)
    wait_trace = [(WAIT, True)]
    if stage == PROMPT:
        rig.script.queue(WAIT, _wait(seq=SEQ + 1, prompt=True))
        rig.script.queue(PROMPT, _pending(), gate=gate)
        wait_trace.append((PROMPT, True))
    else:
        rig.script.queue(WAIT, _wait(), gate=gate)
    async with asyncio.timeout(3):
        task = asyncio.create_task(rig.sync.end_turn_and_wait_sync(None))
        await gate.entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not rig.kernel.is_isolated
    rig.script.queue(WAIT, _wait(seq=SEQ + 1, ready=True))
    assert (await rig.sync.end_turn_and_wait_sync(SEQ)).status is TailSyncStatusEnum.NEXT_TURN_READY
    rig.script.assert_trace((BRIDGE, False), (END, False), (END, True), *wait_trace, (WAIT, True))


@pytest.mark.parametrize("waiting", [False, True])
async def test_e4_unresolved_isolates_e5_including_resume(rig, waiting):
    """在首次提交前及核销后的续等入口检查同一份 E4 未决台账。"""
    prefix = []
    if waiting:
        rig.script.queue_end(confirm=True)
        rig.script.queue(WAIT, _wait(seq=SEQ + 1, prompt=True))
        rig.script.queue(PROMPT, _pending())
        assert (await rig.sync.end_turn_and_wait_sync(None)).status is TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED
        prefix = [(BRIDGE, False), (END, False), (END, True), (WAIT, True), (PROMPT, True)]

    rig.script.queue_response(E4_TOOL, EOFError("E4 首发未决"))
    with pytest.raises(GameAdapterFaultError):
        await rig.e4.execute_command(_research())
    ledger, = rig.kernel.unresolved_writes
    assert (ledger.tool_name, ledger.confirmation_sent, ledger.phase) == (E4_TOOL, False, "FIRST_CALL")
    with pytest.raises(GameAdapterFaultError) as error:
        await rig.sync.end_turn_and_wait_sync(None)
    assert error.value.fault.code == "UNRESOLVED_WRITE_ISOLATED"
    assert error.value.confirmation_sent is waiting
    assert error.value.fault.details["latest_confirmation_sent"] is False
    rig.script.assert_trace(*prefix, (E4_TOOL, False))


@pytest.mark.parametrize(
    ("confirmed", "failure"),
    [(False, "exception"), (True, "exception"), (True, "disconnect"), (False, "cancel"), (True, "cancel")],
)
async def test_e5_unresolved_isolates_e4_and_e5(rig, confirmed, failure):
    """首发和确认调用出现未决时登记实际阶段，并阻断双通道重发。"""
    rig.script.queue(BRIDGE, _bridge(turn_overview_auto_seq=SEQ))
    trace = [(BRIDGE, False), (END, False)]
    if confirmed:
        rig.script.queue_response(END, _make_confirm_reply(END, risk_category="END_TURN", token=TOKEN))
        trace.append((END, True))
    gate = Gate() if failure == "cancel" else None
    rig.script.queue_response(END, EOFError("写回执丢失"), gate=gate, disconnect=failure == "disconnect")
    if gate is not None:
        async with asyncio.timeout(3):
            task = asyncio.create_task(rig.sync.end_turn_and_wait_sync(SEQ))
            await gate.entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    else:
        with pytest.raises(GameAdapterFaultError) as error:
            await rig.sync.end_turn_and_wait_sync(SEQ)
        assert error.value.confirmation_sent is confirmed

    ledger, = rig.kernel.unresolved_writes
    assert (ledger.tool_name, ledger.confirmation_sent, ledger.phase, ledger.cancelled) == (
        END, confirmed, "CONFIRM_CALL" if confirmed else "FIRST_CALL", failure == "cancel",
    )
    code = "ADAPTER_UNAVAILABLE" if failure == "disconnect" else "UNRESOLVED_WRITE_ISOLATED"
    for invoke in (lambda: rig.e4.execute_command(_research()), lambda: rig.sync.end_turn_and_wait_sync(None)):
        with pytest.raises(GameAdapterFaultError) as prevented:
            await invoke()
        assert prevented.value.fault.code == code
        if failure != "disconnect":
            assert prevented.value.confirmation_sent is confirmed
    rig.script.assert_trace(*trace)

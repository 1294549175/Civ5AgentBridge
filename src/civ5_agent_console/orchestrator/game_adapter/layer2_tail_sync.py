"""结束回合并监听推进，按已同步回合去重和续等。

依赖红线：
    禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
    civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
    裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
    禁止动态导入、直接写入标准输出及直接依赖 PIL。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic
from typing import Literal

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.actions import EndTurnResultDTO
from civ5_agent_console.schemas.orchestrator import TailSyncOutcomeDTO, TailSyncStatusEnum, TurnBlockerSummaryDTO

from .layer2_state import AdapterState, TurnIdentity
from .layer2_tail_payloads import build_end_turn_evaluator, classify_wait_result, validate_tail_arguments
from .layer2_tail_reads import TailReadOperations
from .layer2_write_confirm import WriteConfirmationKernel, WriteDispatchRequest
from .layer2_write_faults import WriteSettlementStatus, collect_state_secrets, normalize_write_fault
from .protocol import McpOutcomeKind, build_adapter_fault_error

__all__ = ["TailSyncOperations"]


@dataclass
class _TailRecord:
    """保存最近一次提交的证据，确认位在本次提交及续等期间固定。"""

    turn: TurnIdentity
    baseline: int
    phase: Literal["BLOCKED", "WAITING", "READY"]
    confirmation_sent: bool
    outcome: TailSyncOutcomeDTO | None = None


class TailSyncOperations:
    """在共享操作锁内协调一次结束提交、清障重扫和跨回合续等。"""

    def __init__(
        self,
        state: AdapterState,
        kernel: WriteConfirmationKernel,
        *,
        reads: TailReadOperations | None = None,
        monotonic_clock: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
        heartbeat_poll_interval_sec: float = 0.05,
    ) -> None:
        """校验依赖共用同一状态和锁，并配置可注入的等待时钟。"""
        if not isinstance(state, AdapterState):
            raise TypeError("state 必须为 AdapterState 实例")
        if not isinstance(kernel, WriteConfirmationKernel):
            raise TypeError("kernel 必须为 WriteConfirmationKernel 实例")
        if kernel._state is not state:
            raise ValueError("kernel 必须绑定同一 AdapterState")
        if reads is not None:
            if not isinstance(reads, TailReadOperations):
                raise TypeError("reads 必须为 TailReadOperations 实例")
            if reads._state is not state:
                raise ValueError("reads 必须绑定同一 AdapterState")
        self._poll_interval = validate_tail_arguments(None, True, heartbeat_poll_interval_sec)
        self._state = state
        self._kernel = kernel
        self._reads = TailReadOperations(state) if reads is None else reads
        self._clock = monotonic if monotonic_clock is None else monotonic_clock
        self._sleep = asyncio.sleep if sleep_fn is None else sleep_fn
        self._record: _TailRecord | None = None

    def _entry_turn(self) -> TurnIdentity | None:
        """只读取已发布的身份，开放性及操作资格留给共享锁裁决。"""
        # 普通失效保留 _turn。READY 撤销 _turn 后，同分支仍可重取最近回执。
        turn = self._state._turn
        record = self._record
        if turn is None and record is not None and record.phase == "READY":
            if record.turn.branch is self._state._branch:
                return record.turn
        return turn

    def _ready_copy(self, turn: TurnIdentity | None, baseline: int | None) -> TailSyncOutcomeDTO | None:
        """按入场身份及提交基线重取 READY，隔离调用者对 DTO 的改动。"""
        record = self._record
        if record is None or record.turn != turn or record.phase != "READY":
            return None
        if baseline is not None and baseline != record.baseline:
            return None
        assert record.outcome is not None
        return record.outcome.model_copy(deep=True)

    async def end_turn_and_wait_sync(
        self,
        after_turn_seq: int | None,
        *,
        auto_skip_ready_units: bool = True,
        wait_timeout_sec: float = 60.0,
    ) -> TailSyncOutcomeDTO:
        """锁前记录请求所属回合，锁内去重后才决定提交、重扫或续等。

        切分支时拒绝未决排队请求入场。若原回合已先达 READY，同基线排队重复请求
        仅返回既有 READY 回执的深副本，不发起新的下行调用。
        """
        timeout = validate_tail_arguments(after_turn_seq, auto_skip_ready_units, wait_timeout_sec)
        entry_turn = self._entry_turn()
        entered = False
        try:
            async with self._state.operation():
                entered = True
                return await self._run_in_operation(entry_turn, after_turn_seq, auto_skip_ready_units, timeout)
        except GameAdapterFaultError as exc:
            # 共享锁在切分支时拒绝入场。已排队的旧请求只能取回此前完成的回执。
            if not entered and exc.fault.code == "STALE_BRANCH":
                ready = self._ready_copy(entry_turn, after_turn_seq)
                if ready is not None:
                    return ready
            raise

    async def _run_in_operation(
        self, entry_turn: TurnIdentity | None, after_turn_seq: int | None, auto_skip: bool, timeout: float,
    ) -> TailSyncOutcomeDTO:
        """按当前锁内身份路由续等与重扫，避免排队请求在新回合提交。

        阻塞态重入先只读重扫，仍有阻塞则直接返回，清障后再核对基线与 after_turn_seq。
        """
        ready = self._ready_copy(entry_turn, after_turn_seq)
        if ready is not None:
            return ready
        if entry_turn != self._state._turn:
            raise build_adapter_fault_error(
                code="STALE_TAIL_TURN", message="排队请求的回合已失效或基线与收尾回执不符",
                tool_name="end_turn", retryable=False,
            )

        record = self._record
        if record is not None and record.turn != entry_turn:
            record = None
        self._assert_not_isolated(
            confirmation_sent=record is not None and record.phase in ("BLOCKED", "WAITING") and record.confirmation_sent,
        )
        turn = self._state.require_turn()
        if record is not None and record.phase == "WAITING":
            self._check_baseline(after_turn_seq, record.baseline, confirmation_sent=record.confirmation_sent)
            return await self._wait_in_operation(record, timeout)
        if record is not None and record.phase == "BLOCKED":
            blockers = await self._reads.scan_blockers_in_operation(confirmation_sent=record.confirmation_sent)
            if blockers:
                return self._publish_blockers(record, blockers)
            await self._recheck_blocked_baseline_in_operation(record, after_turn_seq)
            baseline = record.baseline
        else:
            baseline = await self._reads.read_baseline_in_operation(turn)
            self._check_baseline(after_turn_seq, baseline)
        return await self._submit_in_operation(turn, baseline, auto_skip, timeout)

    async def _recheck_blocked_baseline_in_operation(self, record: _TailRecord, requested: int | None) -> None:
        """阻塞态重入先只读重扫，仅在清障后核对原提交基线与 after_turn_seq。

        复核期间的故障沿用原确认位。
        """
        try:
            current_seq = await self._reads.read_baseline_in_operation(record.turn)
        except GameAdapterFaultError as exc:
            if record.confirmation_sent and not exc.confirmation_sent:
                raise normalize_write_fault(
                    exc, tool_name="end_turn", confirmation_sent=True,
                    default_code=exc.fault.code, default_message=exc.fault.message,
                    secret_values=collect_state_secrets(self._state),
                ) from None
            raise
        self._check_baseline(current_seq, record.baseline, confirmation_sent=record.confirmation_sent)
        self._check_baseline(requested, record.baseline, confirmation_sent=record.confirmation_sent)

    def _assert_not_isolated(self, *, confirmation_sent: bool) -> None:
        """检查共享内核的未决写，并在故障中保留收尾记录上已发送的确认。"""
        secrets = collect_state_secrets(self._state)
        try:
            self._kernel.assert_not_isolated(tool_name="end_turn", secret_values=secrets)
        except GameAdapterFaultError as exc:
            if confirmation_sent and not exc.confirmation_sent:
                raise normalize_write_fault(
                    exc, tool_name="end_turn", confirmation_sent=True,
                    default_code=exc.fault.code, default_message=exc.fault.message, secret_values=secrets,
                ) from None
            raise

    @staticmethod
    def _check_baseline(requested: int | None, baseline: int, *, confirmation_sent: bool = False) -> None:
        """拒绝与可信基线不符的序号，避免误结束回合或覆盖续等起点。"""
        if requested is not None and requested != baseline:
            raise build_adapter_fault_error(
                code="TAIL_BASELINE_MISMATCH", message="请求序号与可信收尾基线不符",
                tool_name="end_turn", confirmation_sent=confirmation_sent, retryable=False,
            )

    @staticmethod
    def _publish(record: _TailRecord, result: TailSyncOutcomeDTO) -> TailSyncOutcomeDTO:
        """保存最近一次确定结果，并交付与记录隔离的副本。"""
        record.outcome = result
        return result.model_copy(deep=True)

    def _publish_blockers(
        self, record: _TailRecord, blockers: list[TurnBlockerSummaryDTO],
    ) -> TailSyncOutcomeDTO:
        """返回本次核实到的阻塞，由调用方清障后再重入。"""
        return self._publish(record, TailSyncOutcomeDTO(
            status=TailSyncStatusEnum.BLOCKED_NOT_ENDED,
            remaining_blockers=blockers,
            message="当前回合尚有阻塞，清障后可重新提交",
        ))

    async def _submit_in_operation(
        self, turn: TurnIdentity, baseline: int, auto_skip: bool, timeout: float,
    ) -> TailSyncOutcomeDTO:
        """用已核实的基线发起新提交，由共享内核判断写入是否已经结算。"""
        execution = await self._kernel.execute_in_operation(WriteDispatchRequest(
            tool_name="end_turn",
            arguments={"auto_skip_ready_units": auto_skip},
            expected_model=EndTurnResultDTO,
            evaluator=build_end_turn_evaluator(turn),
            allow_post_confirm_controlled_result=True,
        ))
        sent = execution.confirmation_sent
        if execution.status is WriteSettlementStatus.COMMITTED:
            # 先保存已结束事实，任何等待异常或取消都不能让下一次调用重发。
            record = _TailRecord(turn, baseline, "WAITING", sent)
            self._record = record
            self._state.invalidate()
            return await self._wait_in_operation(record, timeout)

        outcome = execution.outcome
        receipt = outcome.model if outcome is not None and outcome.kind is McpOutcomeKind.OK else None
        if (
            execution.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
            and isinstance(receipt, EndTurnResultDTO)
            and receipt.status == "BLOCKED"
            and receipt.turn_ended is False
        ):
            # BLOCKED 也可能已跳过部分单位。先撤销旧视野并登记重扫义务。
            record = _TailRecord(turn, baseline, "BLOCKED", sent)
            self._record = record
            self._state.invalidate()
            blockers = await self._reads.merge_blockers_in_operation(receipt, confirmation_sent=sent)
            return self._publish_blockers(record, blockers)

        raise build_adapter_fault_error(
            code=execution.verdict.error_code or "END_TURN_REJECTED",
            message=execution.verdict.error_message or "结束回合未提交",
            tool_name="end_turn", confirmation_sent=sent, retryable=False,
            secret_values=collect_state_secrets(self._state),
        )

    async def _wait_in_operation(self, record: _TailRecord, timeout: float) -> TailSyncOutcomeDTO:
        """在本次等待预算内轮询，使用同一基线和确认位处理每个回包。"""
        deadline = self._clock() + timeout
        remaining = timeout
        sent = record.confirmation_sent
        while remaining > 0:
            dto, raw = await self._reads.wait_once_in_operation(
                record.baseline, timeout_sec=remaining, confirmation_sent=sent,
            )
            status = classify_wait_result(
                dto, raw, turn=record.turn, baseline=record.baseline, confirmation_sent=sent,
            )
            if status is TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED:
                prompt = await self._reads.read_prompt_in_operation(
                    record.turn, dto, wait_raw=raw, confirmation_sent=sent,
                )
                return self._publish(record, TailSyncOutcomeDTO(
                    status=status, diplo_prompt=prompt, message="等待因外交弹窗中断",
                ))
            if status is TailSyncStatusEnum.NEXT_TURN_READY:
                assert dto.overview is not None  # 载荷判据已核实概览、回合号及序号。
                result = TailSyncOutcomeDTO(
                    status=status, new_turn_number=dto.overview.turn_number,
                    new_turn_seq=dto.turn_seq, message="下一回合已就绪",
                )
                record.phase = "READY"
                published = self._publish(record, result)
                self._state.invalidate(turn_advanced=True)
                return published

            remaining = deadline - self._clock()
            if remaining > 0:
                await self._sleep(min(self._poll_interval, remaining))
                remaining = deadline - self._clock()

        return self._publish(record, TailSyncOutcomeDTO(
            status=TailSyncStatusEnum.WAIT_HEARTBEAT_TIMEOUT, message="本次等待预算已耗尽，可继续等待",
        ))

"""在调用方持有共享操作锁时，执行回合收尾所需的只读查询。

依赖红线：
    禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
    civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
    裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
    禁止动态导入、直接写入标准输出及直接依赖 PIL。
"""

from __future__ import annotations

import math
from typing import Any, TypeVar

from pydantic import BaseModel

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.actions import EndTurnResultDTO
from civ5_agent_console.schemas.bridge import BridgeStatusDTO, NextTurnSyncResultDTO
from civ5_agent_console.schemas.city_gov import PendingCityCaptureDTO
from civ5_agent_console.schemas.common import ToolErrorDTO
from civ5_agent_console.schemas.diplomacy import PendingDiploPromptDTO
from civ5_agent_console.schemas.game_state import EndTurnStatusDTO, TurnOverviewDTO
from civ5_agent_console.schemas.orchestrator import DiploPromptContextDTO, TurnBlockerSummaryDTO

from .layer2_blockers import (
    _needs_end_turn_fallback,
    _validate_end_turn_entity_ids,
    _validate_raw_end_turn_status,
    build_end_turn_blocker,
    build_pending_capture_blocker,
    deduplicate_blockers,
)
from .layer2_state import AdapterState, TurnIdentity
from .layer2_tail_payloads import (
    TAIL_WAIT_TRANSPORT_MARGIN_SEC,
    _require_fields,
    _validate_model,
    build_diplo_prompt_context,
)
from .layer2_write_faults import collect_state_secrets, normalize_write_fault
from .protocol import McpOutcomeKind, McpToolCallOutcome

_Model = TypeVar("_Model", bound=BaseModel)

_BRIDGE = "get_bridge_status"
_OVERVIEW = "get_turn_overview"
_CAPTURE = "get_pending_city_capture"
_WAIT = "wait_for_next_turn"
_PROMPT = "get_pending_diplo_prompt"
_NO_CAPTURE = PendingCityCaptureDTO(has_pending_capture=False)


class TailReadOperations:
    """在共享操作边界内读取基线、阻塞证据和外交弹窗。"""

    def __init__(self, state: AdapterState) -> None:
        """保存调用方的状态对象，使收尾查询与结束回合共用会话和操作锁。"""
        if not isinstance(state, AdapterState):
            raise TypeError("state 必须为 AdapterState 实例")
        self._state = state

    def _fault(
        self, tool: str, confirmation_sent: bool, exc: Exception, *, code: str, message: str,
    ) -> GameAdapterFaultError:
        """复用写事务的故障脱敏，并保留桥接异常声明的原始错误码和明细。"""
        metadata = vars(exc)
        reported_code = metadata.get("code")
        return normalize_write_fault(
            exc,
            tool_name=tool,
            confirmation_sent=confirmation_sent,
            default_code=reported_code if type(reported_code) is str and reported_code.strip() else code,
            default_message=message,
            details=metadata.get("details"),
            secret_values=collect_state_secrets(self._state),
        )

    async def _read(
        self,
        tool: str,
        arguments: dict[str, Any],
        expected: type[_Model],
        *,
        confirmation_sent: bool,
        required_fields: tuple[str, ...] = (),
        timeout_sec: float | None = None,
    ) -> tuple[_Model, dict[str, Any]]:
        """统一核对单次只读回包，区分下行故障和载荷证据错误。"""
        options = {} if timeout_sec is None else {"timeout_sec": timeout_sec}
        try:
            reply = await self._state.call_tool(
                tool, arguments, expected_model=expected, confirmation_sent=confirmation_sent, **options,
            )
        except Exception as exc:
            code = "MCP_CALL_TIMEOUT" if isinstance(exc, TimeoutError) else "TAIL_READ_FAILED"
            raise self._fault(tool, confirmation_sent, exc, code=code, message="收尾查询失败") from None

        if isinstance(reply, McpToolCallOutcome) and reply.tool_name == tool:
            if reply.kind is not McpOutcomeKind.OK:
                error = reply.tool_error
                if isinstance(error, ToolErrorDTO):
                    exc = _ReportedReadError(error.code, error.message, error.details)
                else:
                    exc = RuntimeError("收尾查询返回非 OK 状态")
                raise self._fault(
                    tool, confirmation_sent, exc, code="TAIL_READ_NOT_OK", message="收尾查询失败",
                ) from None
            try:
                raw = reply.raw_payload
                _require_fields(raw, *required_fields)
                return _validate_model(reply.model, raw, expected), raw
            except (TypeError, ValueError, RecursionError):
                # 验证错误可能携带输入原文，仅提供固定诊断。
                pass

        raise self._fault(
            tool, confirmation_sent, ValueError("原始载荷缺少关键字段、类型无效或与回包模型不一致"),
            code="TAIL_READ_PAYLOAD_INVALID", message="收尾回包核验失败",
        ) from None

    async def read_baseline_in_operation(self, turn: TurnIdentity) -> int:
        """读取桥接显式收尾基线序号（turn_overview_auto_seq），拒绝 DTO 默认值补位。"""
        self._state.require_operation(_BRIDGE, confirmation_sent=False)
        bridge, _ = await self._read(
            _BRIDGE, {"include_end_turn_status": True}, BridgeStatusDTO,
            confirmation_sent=False, required_fields=("turn_overview_auto_seq",),
        )
        return bridge.turn_overview_auto_seq

    async def _read_end_turn_status(self, *, confirmation_sent: bool) -> tuple[EndTurnStatusDTO, str]:
        """沿用 E2 的判定规则，只对缺失或未决状态补读一次概览。"""
        source = _BRIDGE
        bridge, raw = await self._read(
            source, {"include_end_turn_status": True}, BridgeStatusDTO, confirmation_sent=confirmation_sent,
        )
        status = bridge.end_turn_status
        try:
            if status is not None:
                _validate_raw_end_turn_status(raw.get("end_turn_status"), tool_name=source)
        except GameAdapterFaultError as exc:
            raise self._fault(
                source, confirmation_sent, exc, code="END_TURN_STATUS_INVALID", message="回合阻塞证据无效",
            ) from None

        if _needs_end_turn_fallback(status):
            source = _OVERVIEW
            overview, raw = await self._read(source, {}, TurnOverviewDTO, confirmation_sent=confirmation_sent)
            status = overview.end_turn_status

        try:
            if status is None:
                raise ValueError("补查回合概览后仍缺少 end_turn_status")
            _validate_raw_end_turn_status(raw.get("end_turn_status"), tool_name=source)
            if _needs_end_turn_fallback(status):
                raise ValueError("补查回合概览后 end_turn_status 仍未决或矛盾")
            _validate_end_turn_entity_ids(status, tool_name=source)
        except (ValueError, GameAdapterFaultError) as exc:
            raise self._fault(
                source, confirmation_sent, exc, code="END_TURN_STATUS_UNRESOLVED", message="回合阻塞证据无效",
            ) from None
        return status, source

    async def _read_capture(self, *, confirmation_sent: bool) -> PendingCityCaptureDTO:
        """只重查一次陈旧弹窗，要求最新结果与待决标志一致。"""
        for _ in range(2):
            capture, _ = await self._read(
                _CAPTURE, {}, PendingCityCaptureDTO,
                confirmation_sent=confirmation_sent, required_fields=("has_pending_capture",),
            )
            if capture.city_id is not None and capture.city_id < 0:
                code = "PENDING_CAPTURE_INVALID"
                reason = "待决占领城市编号必须为非负整数"
                break
            if capture.stale is True:
                code = "PENDING_CAPTURE_STALE"
                reason = "待决占领经一次重查后仍为 stale=True"
                continue
            if not capture.has_pending_capture and capture.model_copy(update={"stale": None}) != _NO_CAPTURE:
                code = "PENDING_CAPTURE_INVALID"
                reason = "待决占领标志与城市详情或处置选项矛盾"
                break
            return capture

        raise self._fault(
            _CAPTURE, confirmation_sent, ValueError(reason), code=code, message="待决占领证据无效",
        ) from None

    def _end_turn_blocker(
        self, status: EndTurnStatusDTO, *, source: str, confirmation_sent: bool,
    ) -> TurnBlockerSummaryDTO | None:
        """沿用 E2 构造与实体映射，并为构造故障附上查询来源和真实确认位。"""
        try:
            return build_end_turn_blocker(self._state, status)
        except Exception as exc:
            raise self._fault(
                source, confirmation_sent, exc, code="END_TURN_STATUS_INVALID", message="回合阻塞证据无效",
            ) from None

    async def scan_blockers_in_operation(self, *, confirmation_sent: bool) -> list[TurnBlockerSummaryDTO]:
        """读取当前回合与待决占领的阻塞证据，保留 E2 的短码映射与去重语义。"""
        self._state.require_operation(_BRIDGE, confirmation_sent=confirmation_sent)
        status, source = await self._read_end_turn_status(confirmation_sent=confirmation_sent)
        capture = await self._read_capture(confirmation_sent=confirmation_sent)
        end_turn_blocker = self._end_turn_blocker(status, source=source, confirmation_sent=confirmation_sent)
        try:
            capture_blocker = build_pending_capture_blocker(self._state, capture)
        except Exception as exc:
            raise self._fault(
                _CAPTURE, confirmation_sent, exc, code="PENDING_CAPTURE_INVALID", message="待决占领证据无效",
            ) from None
        return deduplicate_blockers([item for item in (end_turn_blocker, capture_blocker) if item is not None])

    def _validate_blocked_receipt(
        self, result: EndTurnResultDTO, *, confirmation_sent: bool,
    ) -> EndTurnStatusDTO | None:
        """在重扫前核验 BLOCKED 回执，防止未经校验的 DTO 被当作阻塞证据。"""
        try:
            if type(result) is not EndTurnResultDTO:
                raise TypeError("结束回合回执类型无效")
            if result.turn_ended is not False or type(result.status) is not str or result.status != "BLOCKED":
                raise ValueError("回执必须明确表示结束回合受阻")
            if type(result.ended_turn_number) is not int or result.ended_turn_number < 0:
                raise ValueError("结束回合编号无效")
            if type(result.auto_skipped_unit_ids) is not list or any(
                type(unit_id) is not int or unit_id < 0 for unit_id in result.auto_skipped_unit_ids
            ):
                raise ValueError("自动跳过的单位编号无效")

            status = result.blocking_info
            if status is None:
                return None
            if type(status) is not EndTurnStatusDTO or type(status.can_end_turn_now) is not bool:
                raise TypeError("回执阻塞状态类型无效")
            if _needs_end_turn_fallback(status):
                raise ValueError("回执阻塞状态未决或矛盾")
            if type(status.blocking_type_id) is not int or type(status.notification_summary) not in (str, type(None)):
                raise TypeError("回执阻塞详情类型无效")
            _validate_end_turn_entity_ids(status, tool_name="end_turn")
            return status
        except Exception:
            # 损坏的回执或校验异常可能携带输入原文，只提供固定诊断。
            pass

        raise self._fault(
            "end_turn", confirmation_sent, ValueError("BLOCKED 回执结构无效或状态矛盾"),
            code="END_TURN_RECEIPT_INVALID", message="结束回合回执核验失败",
        ) from None

    async def merge_blockers_in_operation(
        self, result: EndTurnResultDTO, *, confirmation_sent: bool,
    ) -> list[TurnBlockerSummaryDTO]:
        """保序合并回执和重扫的阻塞证据，证据为空时将 BLOCKED 归入故障。"""
        self._state.require_operation(_BRIDGE, confirmation_sent=confirmation_sent)
        status = self._validate_blocked_receipt(result, confirmation_sent=confirmation_sent)
        blockers: list[TurnBlockerSummaryDTO] = []
        if status is not None:
            blocker = self._end_turn_blocker(status, source="end_turn", confirmation_sent=confirmation_sent)
            if blocker is not None:
                blockers.append(blocker)

        blockers.extend(await self.scan_blockers_in_operation(confirmation_sent=confirmation_sent))
        if not blockers:
            raise self._fault(
                "end_turn", confirmation_sent, ValueError("BLOCKED 回执及重扫均缺少有效阻塞证据"),
                code="END_TURN_BLOCKERS_MISSING", message="无法确认结束回合的阻塞原因",
            ) from None
        return deduplicate_blockers(blockers)

    async def wait_once_in_operation(
        self, baseline: int, *, timeout_sec: float, confirmation_sent: bool,
    ) -> tuple[NextTurnSyncResultDTO, dict[str, Any]]:
        """以固定基线等待一个业务片长，并为传输返回与外交中断保留余量。"""
        self._state.require_operation(_WAIT, confirmation_sent=confirmation_sent)
        if type(baseline) is not int or baseline < 0:
            raise ValueError("baseline 必须为非负整数")
        if type(timeout_sec) not in (int, float) or timeout_sec <= 0:
            raise ValueError("timeout_sec 必须为正有限数值")
        try:
            business_timeout = float(timeout_sec)
        except OverflowError:
            raise ValueError("timeout_sec 必须为正有限数值") from None
        call_timeout = max(
            business_timeout + TAIL_WAIT_TRANSPORT_MARGIN_SEC,
            math.nextafter(business_timeout, math.inf),
        )
        if not math.isfinite(call_timeout):
            raise ValueError("timeout_sec 必须为传输返回预留有限余量")

        return await self._read(
            _WAIT,
            {
                "after_turn_seq": baseline,
                "interrupt_on_diplo_prompt": True,
                "timeout_sec": business_timeout,
            },
            NextTurnSyncResultDTO,
            confirmation_sent=confirmation_sent,
            required_fields=("synced", "interrupted_by_diplo_prompt", "turn_seq", "runtime_mode"),
            timeout_sec=call_timeout,
        )

    async def read_prompt_in_operation(
        self,
        turn: TurnIdentity,
        result: NextTurnSyncResultDTO,
        *,
        wait_raw: dict[str, Any] | None = None,
        confirmation_sent: bool,
    ) -> DiploPromptContextDTO:
        """独立补读一次外交弹窗，交由 E5-1 核对两份原文并统一脱敏。"""
        self._state.require_operation(_PROMPT, confirmation_sent=confirmation_sent)
        pending, raw = await self._read(
            _PROMPT, {}, PendingDiploPromptDTO,
            confirmation_sent=confirmation_sent, required_fields=("has_pending_prompt", "prompt"),
        )
        return build_diplo_prompt_context(
            turn,
            result,
            pending,
            pending_raw=raw,
            wait_raw=wait_raw,
            secret_values=collect_state_secrets(self._state),
            confirmation_sent=confirmation_sent,
        )


class _ReportedReadError(Exception):
    """把非 OK 回包的结构化诊断交给统一故障归一化。"""

    def __init__(self, code: str, message: str, details: dict[str, Any]) -> None:
        """保留桥接报告的错误码和明细，延迟到统一边界脱敏。"""
        super().__init__(message)
        self.code = code
        self.details = details


__all__ = ["TailReadOperations"]

"""回合收尾的纯载荷判据与外交弹窗映射。

依赖红线：
    禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
    civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
    裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
    禁止动态导入、直接写入标准输出及直接依赖 PIL。
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
from typing import Any, TypeVar

from pydantic import BaseModel

from civ5_agent_console.orchestrator.ports import REDACTED_PLACEHOLDER
from civ5_agent_console.schemas.actions import EndTurnResultDTO
from civ5_agent_console.schemas.bridge import NextTurnSyncResultDTO
from civ5_agent_console.schemas.diplomacy import PendingDiploPromptDTO, ScratchDealSnapshotDTO
from civ5_agent_console.schemas.orchestrator import DiploPromptContextDTO, TailSyncStatusEnum

from .layer2_blockers import NO_BLOCKING_NAME
from .layer2_state import TurnIdentity
from .layer2_write_faults import (
    WriteOutcomeEvaluator,
    WriteSettlementStatus,
    WriteSettlementVerdict,
    ensure_pure_json_payload,
    redact_write_data,
    redact_write_text,
)
from .protocol import build_adapter_fault_error

# 入口预检和等待层共用传输余量，为业务等待结束后的回包预留时间。
TAIL_WAIT_TRANSPORT_MARGIN_SEC: float = 2.0

_Model = TypeVar("_Model", bound=BaseModel)
_PROMPT_EVENT_FIELDS = {
    "from_player", "diplo_ui_state_name", "diplo_ui_state", "context_tag",
    "message", "anim_action", "data1", "received_turn",
}
_PROMPT_STATE_FIELDS = ("turn", "active_player", "in_leader_view")
_SENSITIVE_PROBE = "E5 sensitive key probe"


def _is_nonnegative_int(value: Any) -> bool:
    """识别原生非负整数，避免布尔值被当成回合号、序号或实体 ID。"""
    return type(value) is int and value >= 0


def validate_tail_arguments(
    after_turn_seq: int | None, auto_skip_ready_units: bool, wait_timeout_sec: float,
) -> float:
    """校验收尾参数并规范化超时，让调用方可直接据此计算等待预算。"""
    if after_turn_seq is not None and not _is_nonnegative_int(after_turn_seq):
        raise ValueError("after_turn_seq 必须为非负整数或 None")
    if type(auto_skip_ready_units) is not bool:
        raise ValueError("auto_skip_ready_units 必须为布尔值")
    if type(wait_timeout_sec) not in (int, float) or wait_timeout_sec <= 0:
        raise ValueError("wait_timeout_sec 必须为正有限数值")
    try:
        timeout = float(wait_timeout_sec)
    except OverflowError:
        raise ValueError("wait_timeout_sec 超出有限浮点数范围") from None
    if not math.isfinite(timeout):
        raise ValueError("wait_timeout_sec 必须为正有限数值")
    # 在入锁和提交 end_turn 前确认传输超时可表示，避免大数加余量后仍等于原值。
    if not math.isfinite(max(timeout + TAIL_WAIT_TRANSPORT_MARGIN_SEC, math.nextafter(timeout, math.inf))):
        raise ValueError("wait_timeout_sec 必须为传输返回预留有限余量")
    return timeout


def _canonical_json(data: Any) -> str:
    """规范化 JSON，以固定键序生成指纹，并保留比较时的数字和布尔类型差异。"""
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _require_fields(raw: Any, *fields: str) -> None:
    """要求关键证据在原始对象中显式出现，避免 DTO 默认值补齐缺失证据。"""
    if type(raw) is not dict or any(name not in raw for name in fields):
        raise ValueError("原始载荷缺少关键字段或对象结构无效")


def _validate_model(model: BaseModel, raw: Any, expected: type[_Model]) -> _Model:
    """用严格 DTO 重验纯 JSON，再核对已解析模型，避免隐式强转和回包错配。"""
    if type(model) is not expected or type(raw) is not dict:
        raise ValueError("回包 DTO 或原始载荷类型无效")
    ensure_pure_json_payload(raw)
    parsed = expected.model_validate(raw, strict=True)
    actual = model.model_dump(warnings=False)
    ensure_pure_json_payload(actual)
    if isinstance(model, NextTurnSyncResultDTO) and type(model.pending_diplo_prompt) is dict:
        # 内嵌字典用与原始载荷相同的严格规则补齐默认值，其他字段仍直接比较。
        normalized = expected.model_validate(actual, strict=True)
        actual["pending_diplo_prompt"] = normalized.model_dump(include={"pending_diplo_prompt"})[
            "pending_diplo_prompt"
        ]
    if _canonical_json(actual) != _canonical_json(parsed.model_dump()):
        raise ValueError("原始载荷与回包 DTO 不一致")
    return parsed


def _has_end_turn_blocker(result: EndTurnResultDTO, raw: dict[str, Any]) -> bool:
    """识别结束成功时仍存在的阻塞证据，兼顾原始回包中的可结束标志。"""
    info = result.blocking_info
    if info is None:
        return False
    raw_info = raw["blocking_info"]
    return (
        raw_info.get("can_end_turn", True) is not True
        or not info.can_end_turn_now
        or info.blocking_type_name != NO_BLOCKING_NAME
        or info.blocking_type_id >= 0
        or info.blocking_unit_id is not None
        or info.blocking_city_id is not None
        or bool(info.notification_summary)
    )


def build_end_turn_evaluator(turn: TurnIdentity) -> WriteOutcomeEvaluator:
    """绑定提交回合，按 E3 三态协议裁定结束结果供确认内核消费。"""

    def evaluate(model: BaseModel, raw: dict[str, Any]) -> WriteSettlementVerdict:
        """仅凭严格回包认定结束或受控阻塞，矛盾及证据缺失交由确认内核对账。"""
        try:
            _require_fields(raw, "turn_ended", "status", "ended_turn_number", "auto_skipped_unit_ids")
            result = _validate_model(model, raw, EndTurnResultDTO)
            if not all(_is_nonnegative_int(unit_id) for unit_id in result.auto_skipped_unit_ids):
                raise ValueError("自动跳过单位 ID 无效")
            if result.ended_turn_number != turn.turn_number:
                raise ValueError("结束回合号与提交回合不一致")
            if result.turn_ended and result.status == "WAITING_NEXT_TURN":
                if _has_end_turn_blocker(result, raw):
                    raise ValueError("回合已结束与阻塞信息矛盾")
                return WriteSettlementVerdict(
                    status=WriteSettlementStatus.COMMITTED,
                    summary="回合已结束，等待下一回合",
                )
            if not result.turn_ended and result.status == "BLOCKED":
                return WriteSettlementVerdict(
                    status=WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED,
                    error_code="END_TURN_BLOCKED",
                    error_message="结束回合受阻",
                    invalidate_cache=bool(result.auto_skipped_unit_ids),
                )
        except ValueError:
            pass
        return WriteSettlementVerdict(
            status=WriteSettlementStatus.AMBIGUOUS_FAULT,
            error_code="END_TURN_PAYLOAD_INVALID",
            error_message="结束回合回包缺少可信证据或状态矛盾",
        )

    return evaluate


def _validate_wait_payload(result: NextTurnSyncResultDTO, raw: dict[str, Any]) -> NextTurnSyncResultDTO:
    """核对等待状态位和回合证据，允许可选概览与内嵌弹窗缺省。"""
    _require_fields(raw, "synced", "interrupted_by_diplo_prompt", "turn_seq", "runtime_mode")
    overview = raw.get("overview")
    if overview is not None:
        _require_fields(overview, "turn_number")
    return _validate_model(result, raw, NextTurnSyncResultDTO)


def classify_wait_result(
    result: NextTurnSyncResultDTO,
    raw: dict[str, Any],
    *,
    turn: TurnIdentity,
    baseline: int,
    confirmation_sent: bool = False,
) -> TailSyncStatusEnum | None:
    """判定单次等待是否就绪、中断或可续等，并保留非法载荷的确认发送位。"""
    try:
        checked = _validate_wait_payload(result, raw)
        if not _is_nonnegative_int(baseline) or checked.turn_seq < baseline:
            raise ValueError("等待序号倒退或基线非法")

        # MOCK 先推进序号，再优先返回外交弹窗；此时概览可以为空。
        if checked.interrupted_by_diplo_prompt and not checked.synced:
            return TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED
        if not checked.interrupted_by_diplo_prompt:
            # 原文已与 DTO 核对，直接读取显式标志可统一处理 DTO 和字典两种内嵌形式。
            pending = raw.get("pending_diplo_prompt")
            if pending is not None:
                if type(pending) is not dict:
                    raise ValueError("内嵌外交弹窗必须为对象或空值")
                has_pending_prompt = pending.get("has_pending_prompt", False)
                if type(has_pending_prompt) is not bool:
                    raise ValueError("has_pending_prompt 必须为布尔值")
                if has_pending_prompt:
                    raise ValueError("挂起外交弹窗与未中断状态矛盾")

            overview = checked.overview
            if checked.synced and checked.turn_seq > baseline and overview is not None:
                if overview.turn_number > turn.turn_number:
                    return TailSyncStatusEnum.NEXT_TURN_READY
            if not checked.synced and checked.turn_seq == baseline:
                if overview is None or overview.turn_number == turn.turn_number:
                    return None
    except ValueError:
        pass

    raise build_adapter_fault_error(
        code="WAIT_NEXT_TURN_PAYLOAD_INVALID",
        message="等待下一回合的回包缺少可信证据或推进状态矛盾",
        tool_name="wait_for_next_turn",
        retryable=False,
        confirmation_sent=confirmation_sent,
    )


def _validate_pending(
    pending: PendingDiploPromptDTO | dict[str, Any], raw: dict[str, Any] | None,
) -> tuple[PendingDiploPromptDTO, dict[str, Any], dict[str, Any]]:
    """校验外交弹窗并保留显式证据，避免后续把 DTO 默认值当成实测状态。"""
    if type(pending) is dict:
        raw = pending if raw is None else raw
        ensure_pure_json_payload(pending)
        pending = PendingDiploPromptDTO.model_validate(pending, strict=True)
    if type(pending) is not PendingDiploPromptDTO:
        raise ValueError("挂起外交弹窗 DTO 无效")
    evidence = pending.model_dump(exclude_unset=True, warnings=False) if raw is None else raw
    _require_fields(evidence, "has_pending_prompt", "prompt")
    _require_fields(evidence["prompt"], "from_player", "diplo_ui_state_name")
    payload = pending.model_dump(warnings=False) if raw is None else raw
    checked = _validate_model(pending, payload, PendingDiploPromptDTO)
    prompt = checked.prompt
    if (
        not checked.has_pending_prompt
        or prompt is None
        or not _is_nonnegative_int(prompt.from_player)
        or not prompt.diplo_ui_state_name.strip()
        or any(char.isspace() for char in prompt.diplo_ui_state_name)
    ):
        raise ValueError("挂起外交弹窗缺少有效身份")
    return checked, payload, evidence


def _prompt_event(pending: PendingDiploPromptDTO) -> dict[str, Any]:
    """提取影响事件身份的字段，排除等待耗时、界面轮询状态与未读到的报价。"""
    assert pending.prompt is not None
    deal = pending.scratch_deal_now
    return {
        **pending.prompt.model_dump(include=_PROMPT_EVENT_FIELDS),
        "scratch_deal_now": deal.model_dump(exclude={"available", "read_error"})
        if deal.available and not deal.read_error else None,
        "available_responses": [
            response.model_dump() for response in pending.available_responses
        ],
    }


def _scrub_prompt_data(value: Any, found_secrets: set[str], *, sensitive: bool = False) -> Any:
    """收集敏感键下的明文并从指纹投影中剔除这些键，防止同一凭据从其他字段泄漏。"""
    if type(value) is str:
        if sensitive and value.strip():
            found_secrets.add(value)
        return value
    if type(value) is list:
        return [_scrub_prompt_data(item, found_secrets, sensitive=sensitive) for item in value]
    if type(value) is dict:
        result: dict[str, Any] = {}
        for key, item in value.items():
            sensitive_key = redact_write_data({key: _SENSITIVE_PROBE}).get(key) != _SENSITIVE_PROBE
            cleaned = _scrub_prompt_data(item, found_secrets, sensitive=sensitive or sensitive_key)
            if not sensitive_key:
                result[key] = cleaned
        return result
    return value


def _offer_summary(message: str, deal: ScratchDealSnapshotDTO, secrets: tuple[str, ...]) -> str:
    """从外交消息与可用报价提取可读摘要，再整体脱敏后交给上层。"""
    parts = [message.strip()] if message.strip() else []
    if deal.available and not deal.read_error:
        items = []
        for item in deal.items:
            label = item.item_type_name or "交易项"
            terms = [
                f"{item.gold_amount} 金币" if item.gold_amount is not None else None,
                f"每回合 {item.gold_per_turn} 金币" if item.gold_per_turn is not None else None,
                item.city_name,
                item.resource_type,
                f"数量 {item.resource_amount}" if item.resource_amount is not None else None,
                f"{item.duration} 回合" if item.duration > 0 else None,
            ]
            items.append(" ".join([label, *(term for term in terms if term)]))
        if items or deal.num_items:
            parts.append("报价 " + ("、".join(items) if items else f"{deal.num_items} 项"))
    return redact_write_text("；".join(parts), secret_values=secrets).strip() or "AI 外交弹窗"


def _keeps_validated_detail_fields(before: Any, after: Any, model: Any) -> bool:
    """核对原文中已验证的 DTO 字段，允许自由文本及嵌套扩展数据接受脱敏。"""
    if type(before) is not type(after):
        return False
    if isinstance(model, BaseModel):
        return all(
            key in after and _keeps_validated_detail_fields(before[key], after[key], getattr(model, key))
            for key in type(model).model_fields if key in before
        )
    if type(model) is list and model and isinstance(model[0], BaseModel):
        return len(before) == len(after) and all(
            _keeps_validated_detail_fields(original, redacted, item)
            for original, redacted, item in zip(before, after, model, strict=True)
        )
    return True


def build_diplo_prompt_context(
    turn: TurnIdentity,
    wait_result: NextTurnSyncResultDTO,
    pending: PendingDiploPromptDTO,
    *,
    pending_raw: dict[str, Any] | None = None,
    wait_raw: dict[str, Any] | None = None,
    secret_values: Iterable[str] = (),
    confirmation_sent: bool = False,
) -> DiploPromptContextDTO:
    """核对内嵌弹窗与独立补读，映射稳定外交上下文。

    用当前已同步回合身份（game_id/turn_number/turn_seq）和脱敏后的业务内容生成 prompt_id。
    """
    try:
        if type(wait_result) is not NextTurnSyncResultDTO:
            raise ValueError("等待结果 DTO 无效")
        checked_wait = _validate_wait_payload(wait_result, wait_raw) if wait_raw is not None else wait_result
        if checked_wait.synced is not False or checked_wait.interrupted_by_diplo_prompt is not True:
            raise ValueError("等待结果并非外交中断")

        if type(pending) is not PendingDiploPromptDTO:
            raise ValueError("补读外交弹窗 DTO 无效")
        checked, source, evidence = _validate_pending(pending, pending_raw)
        event = _prompt_event(checked)
        embedded = checked_wait.pending_diplo_prompt
        embedded_source = None
        if embedded is not None:
            embedded_raw = wait_raw.get("pending_diplo_prompt") if wait_raw is not None else None
            embedded_pending, embedded_source, embedded_evidence = _validate_pending(embedded, embedded_raw)
            # 两份回包已严格校验类型，只比较双方都显式提供的状态。
            for field in _PROMPT_STATE_FIELDS:
                if field in embedded_evidence and field in evidence and embedded_evidence[field] != evidence[field]:
                    raise ValueError("内嵌外交弹窗与独立补读的状态冲突")
            if _canonical_json(_prompt_event(embedded_pending)) != _canonical_json(event):
                raise ValueError("内嵌外交弹窗与独立补读冲突")

        secrets_found: set[str] = set()
        _scrub_prompt_data(source, secrets_found)
        if wait_raw is not None:
            _scrub_prompt_data(wait_raw, secrets_found)
        elif embedded_source is not None:
            _scrub_prompt_data(embedded_source, secrets_found)
        # 保留同步时的 turn_seq，不以桥接显式收尾基线序号替换。
        identity = {
            "game_id": turn.game_id,
            "turn_number": turn.turn_number,
            "turn_seq": turn.turn_seq,
            **_scrub_prompt_data(event, secrets_found),
        }
        supplied = (secret_values,) if type(secret_values) is str else tuple(secret_values)
        secrets = (*supplied, *sorted(secrets_found))
        safe_identity = redact_write_data(identity, secret_values=secrets, max_depth=128)
        prompt_id = hashlib.sha256(_canonical_json(safe_identity).encode("utf-8")).hexdigest()

        assert checked.prompt is not None
        prompt = checked.prompt
        # 保留完整弹窗及现有的展平字段，顶层字段即使缺省也由补读回包提供。
        detail = {
            key: value for key, value in source["prompt"].items()
            if key not in PendingDiploPromptDTO.model_fields
        }
        detail.update(source)
        actions = [response.action for response in checked.available_responses]
        safe_actions = [redact_write_text(action, secret_values=secrets) for action in actions]
        safe_detail = redact_write_data(detail, secret_values=secrets, max_depth=128)
        # 合法动作和结构键必须原样保留，凭据与契约冲突时拒绝交付损坏的上下文。
        if (
            safe_actions != actions
            or any(REDACTED_PLACEHOLDER in action for action in safe_actions)
            or not _keeps_validated_detail_fields(detail, safe_detail, checked)
            or not detail.keys() <= safe_detail.keys()
            or [button["action"] for button in safe_detail.get("available_responses", [])] != actions
        ):
            raise build_adapter_fault_error(
                code="DIPLO_PROMPT_REDACTION_CONFLICT",
                message=redact_write_text("外交弹窗脱敏后无法保留合法动作或详情结构", secret_values=secrets),
                tool_name="get_pending_diplo_prompt",
                retryable=False,
                confirmation_sent=confirmation_sent,
                secret_values=secrets,
            )

        return DiploPromptContextDTO(
            prompt_id=prompt_id,
            from_player_ref=prompt.from_player,
            prompt_type=redact_write_text(prompt.diplo_ui_state_name, secret_values=secrets),
            offer_summary=_offer_summary(prompt.message, checked.scratch_deal_now, secrets),
            available_responses=safe_actions,
            raw_detail=safe_detail,
        )
    except ValueError:
        pass

    raise build_adapter_fault_error(
        code="DIPLO_PROMPT_PAYLOAD_INVALID",
        message="外交弹窗回包无效或等待结果与独立补读冲突",
        tool_name="get_pending_diplo_prompt",
        retryable=False,
        confirmation_sent=confirmation_sent,
    )


__all__ = [
    "build_diplo_prompt_context",
    "build_end_turn_evaluator",
    "classify_wait_result",
    "validate_tail_arguments",
]

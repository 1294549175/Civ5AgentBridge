"""核对原生只读回包与请求的关联，并投影游戏数据和跨回合证据。

依赖红线
禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
禁止动态导入、直接标准输出及直接依赖 PIL。通道 B 只读，零游戏写入，
不核销确认令牌，不发起签约或状态变更写操作，仅复用既有共享校验、脱敏等只读辅助依赖。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from typing import Any, NoReturn

from pydantic import BaseModel, ValidationError

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.diplomacy import PendingDiploPromptDTO
from civ5_agent_console.schemas.game_state import EndTurnStatusDTO, TurnOverviewDTO

from .layer2_read_catalog import NativeReadDefinition
from .layer2_read_results import ReadToolRejected
from .layer2_state import AdapterState, TurnIdentity
from .layer2_write_faults import collect_state_secrets, redact_write_text
from .protocol import McpOutcomeKind, McpToolCallOutcome, build_adapter_fault_error


@dataclass(frozen=True, slots=True)
class ProjectedNativeRead:
    """携带模型可见的游戏数据和调用期间观察到的回合推进。"""

    payload: dict[str, Any]
    turn_advanced_observed: bool


_AUTHORITATIVE_TURN_FIELDS = {
    "get_turn_overview": "turn_number",
    "get_game_metadata": "current_turn",
}
_OBSERVATION_TURN_FIELDS = {
    "get_diplomacy_overview": "turn",
    "get_pending_diplo_prompt": "turn",
    "get_city_states_overview": "turn",
    "get_victory_and_demographics": "current_turn",
    "get_notifications": "turn_number",
}
_OPERATIONAL_KEYS = frozenset({
    "runtime_mode", "connected", "read_only", "active_session_id", "session_id",
    "db_path", "snapshot_path", "heartbeat", "ping",
})


def _protocol_fault(name: str, message: str) -> GameAdapterFaultError:
    """用固定诊断生成不可重试的读协议故障，避免夹带原始回包。"""
    return build_adapter_fault_error(
        code="MCP_PROTOCOL_PAYLOAD_CORRUPTED",
        message=message,
        tool_name=name,
        retryable=False,
        confirmation_sent=False,
    )


def _reject_outcome(state: AdapterState, outcome: McpToolCallOutcome[Any]) -> NoReturn:
    """保留业务码和纠偏提示，并在生成拒绝异常前擦除会话凭据。"""
    if outcome.tool_error is not None:
        code, message = outcome.tool_error.code, outcome.tool_error.message
    elif outcome.read_only_blocked is not None:
        code, message = outcome.read_only_blocked.blocked_by, outcome.read_only_blocked.error_reason
    elif outcome.kind is McpOutcomeKind.READ_ONLY_BLOCKED:
        code, message = "READ_ONLY_MODE", "只读模式拦截了该请求。"
    else:
        code, message = "UNKNOWN_TOOL_ERROR", "原生只读请求被拒绝。"
    secrets = collect_state_secrets(state)
    raise ReadToolRejected(
        redact_write_text(code, secret_values=secrets),
        redact_write_text(message, secret_values=secrets),
        redact_write_text(outcome.remediation_hint, secret_values=secrets),
    )


def _unexpected_confirmation(
    state: AdapterState, name: str, outcome: McpToolCallOutcome[Any],
) -> GameAdapterFaultError:
    """将意外的确认请求归为协议故障，令牌仅用于遮蔽诊断文本。"""
    token = outcome.confirm_required.confirm_token if outcome.confirm_required is not None else None
    raw_token = outcome.raw_payload.get("confirm_token") if isinstance(outcome.raw_payload, Mapping) else None
    secrets = collect_state_secrets(
        state, extra_secrets=tuple(value for value in (token, raw_token) if isinstance(value, str)),
    )
    details = {}
    if outcome.remediation_hint:
        details["remediation"] = redact_write_text(outcome.remediation_hint, secret_values=secrets)
    return build_adapter_fault_error(
        code="UNEXPECTED_CONFIRM_REQUIRED",
        message="原生只读工具返回了意外的确认请求。",
        tool_name=name,
        retryable=False,
        confirmation_sent=False,
        details=details,
        secret_values=secrets,
    )


def _require_match(name: str, field: str, actual: Any, requested: Any) -> None:
    """核对请求关联字段的值及类型，避免把布尔值与整数视为相等。"""
    if type(actual) is not type(requested) or actual != requested:
        raise _protocol_fault(name, f"原生只读回包的 {field} 与请求不一致。")


def _check_request(name: str, model: Any, arguments: Mapping[str, Any]) -> None:
    """核对工具 DTO 中的实体和路径目标，避免将其他请求的结果交给模型。"""
    if name == "get_unit_context_and_candidates":
        _require_match(name, "unit_id", model.unit.unit_id, arguments["unit_id"])
    elif name == "get_city_detail":
        _require_match(name, "city_id", model.city.city_id, arguments["city_id"])
    elif name in ("get_city_production_options", "get_city_citizens"):
        _require_match(name, "city_id", model.city_id, arguments["city_id"])
    elif name == "get_trade_routes_overview" and arguments["unit_id"] is not None:
        _require_match(name, "queried_unit_id", model.queried_unit_id, arguments["unit_id"])
    elif name == "preview_unit_path":
        _require_match(name, "unit_id", model.unit_id, arguments["unit_id"])
        _require_match(
            name, "ignore_friendly_blocking",
            model.ignore_friendly_blocking, arguments["ignore_friendly_blocking"],
        )
        targets = arguments["targets"]
        _require_match(name, "目标数量", len(model.results), len(targets))
        for index, (result, target) in enumerate(zip(model.results, targets, strict=True)):
            for field in ("target_x", "target_y", "label"):
                _require_match(name, f"results[{index}].{field}", getattr(result, field), target.get(field))


def _observed_advance(name: str, turn: TurnIdentity, number: Any, *, authoritative: bool) -> bool:
    """仅用显式原始回合号判断推进，权威回合号倒退时报告协议冲突。"""
    if type(number) is not int:
        return False
    if authoritative and number < turn.turn_number:
        raise _protocol_fault(name, "原生只读回包的权威回合号早于当前回合。")
    return number > turn.turn_number


def _strip_operational_keys(value: Any) -> Any:
    """仅供 _project_optional_dto 裁剪 get_bridge_status / wait_for_next_turn 内嵌 DTO 的运维键。

    保留游戏字段和列表次序。
    """
    if isinstance(value, dict):
        return {key: _strip_operational_keys(item) for key, item in value.items() if key not in _OPERATIONAL_KEYS}
    if isinstance(value, list):
        return [_strip_operational_keys(item) for item in value]
    return value


def _project_optional_dto(
    name: str, raw: Mapping[str, Any], field: str, model_type: type[BaseModel],
) -> dict[str, Any] | None:
    """严格校验可空的内嵌对象，只保留其游戏 DTO 允许的字段。"""
    value = raw.get(field)
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise _protocol_fault(name, f"原生只读回包的 {field} 必须为对象或空值。")
    try:
        parsed = model_type.model_validate(dict(value), strict=True)
    except ValidationError:
        raise _protocol_fault(name, f"原生只读回包的 {field} 不符合游戏 DTO。") from None
    return _strip_operational_keys(parsed.model_dump(mode="json"))


def _project_bridge_status(
    name: str, raw: Mapping[str, Any], arguments: Mapping[str, Any],
) -> ProjectedNativeRead:
    """从原始回包取出序号和按需请求的阻塞诊断，排除桥接运维状态。"""
    seq = raw.get("turn_overview_auto_seq")
    if type(seq) is not int or seq < 0:
        raise _protocol_fault(name, "桥接状态缺少有效的 turn_overview_auto_seq。")
    payload: dict[str, Any] = {"turn_overview_auto_seq": seq}
    if arguments["include_end_turn_status"] is True:
        payload["end_turn_status"] = _project_optional_dto(name, raw, "end_turn_status", EndTurnStatusDTO)
    return ProjectedNativeRead(payload, False)


def _project_wait(
    name: str, turn: TurnIdentity, raw: Mapping[str, Any], arguments: Mapping[str, Any],
) -> ProjectedNativeRead:
    """独立校验 B 通道等待结果，以游戏回合号而非同步序号观察回合推进。"""
    synced, interrupted = raw.get("synced"), raw.get("interrupted_by_diplo_prompt")
    if type(synced) is not bool or type(interrupted) is not bool:
        raise _protocol_fault(name, "等待结果缺少有效的同步或外交中断标志。")
    waited_ms = raw.get("waited_ms")
    if type(waited_ms) not in (int, float) or waited_ms < 0 or (
        type(waited_ms) is float and not isfinite(waited_ms)
    ):
        raise _protocol_fault(name, "等待耗时必须为非负有限数。")
    seq = raw.get("turn_seq")
    if "turn_seq" not in raw or (seq is not None and (type(seq) is not int or seq < 0)):
        raise _protocol_fault(name, "等待回合序号必须为非负整数或空值。")
    if synced and (interrupted or raw.get("overview") is None):
        raise _protocol_fault(name, "同步成功的等待结果必须包含回合总览且未被外交中断。")
    baseline = arguments["after_turn_seq"]
    if not interrupted and baseline is not None and seq is not None and synced != (seq > baseline):
        raise _protocol_fault(name, "等待同步标志与请求基线及返回序号矛盾。")

    payload: dict[str, Any] = {
        "synced": synced, "turn_seq": seq, "waited_ms": waited_ms,
        "interrupted_by_diplo_prompt": interrupted,
    }
    for field, model_type in (("overview", TurnOverviewDTO), ("pending_diplo_prompt", PendingDiploPromptDTO)):
        projected = _project_optional_dto(name, raw, field, model_type)
        if projected is not None:
            payload[field] = projected
    overview = raw.get("overview")
    number = overview.get("turn_number") if isinstance(overview, Mapping) else None
    return ProjectedNativeRead(payload, _observed_advance(name, turn, number, authoritative=True))


def project_native_result(
    state: AdapterState,
    turn: TurnIdentity,
    definition: NativeReadDefinition,
    native_arguments: Mapping[str, Any],
    outcome: McpToolCallOutcome[Any],
) -> ProjectedNativeRead:
    """将单次 MCP 结果转换为 B 通道投影、业务拒绝或协议故障。"""
    name = definition.name
    if outcome.tool_name != name:
        raise _protocol_fault(name, "原生只读回包的工具名与请求不一致。")
    if outcome.kind in (McpOutcomeKind.BUSINESS_REJECTED, McpOutcomeKind.READ_ONLY_BLOCKED):
        _reject_outcome(state, outcome)
    if outcome.kind is McpOutcomeKind.CONFIRM_REQUIRED:
        raise _unexpected_confirmation(state, name, outcome)
    if outcome.kind is not McpOutcomeKind.OK:
        raise _protocol_fault(name, "原生只读回包包含未知结果状态。")

    if (outcome.confirm_required is not None or outcome.read_only_blocked is not None
            or outcome.tool_error is not None):
        raise _protocol_fault(name, "原生只读 OK 回包不得携带冲突门控或错误字段。")

    model, raw = outcome.model, outcome.raw_payload
    if not isinstance(model, definition.expected_model) or not isinstance(raw, Mapping):
        raise _protocol_fault(name, "原生只读回包缺少预期 DTO 或原始对象。")
    if definition.projection_kind == "BRIDGE_STATUS":
        return _project_bridge_status(name, raw, native_arguments)
    if definition.projection_kind == "WAIT_NEXT_TURN":
        return _project_wait(name, turn, raw, native_arguments)

    _check_request(name, model, native_arguments)
    field = _AUTHORITATIVE_TURN_FIELDS.get(name) or _OBSERVATION_TURN_FIELDS.get(name)
    advanced = field is not None and _observed_advance(
        name, turn, raw.get(field), authoritative=name in _AUTHORITATIVE_TURN_FIELDS,
    )
    return ProjectedNativeRead(model.model_dump(mode="json"), advanced)

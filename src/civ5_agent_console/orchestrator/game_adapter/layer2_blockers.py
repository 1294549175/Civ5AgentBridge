"""回合结束 24 类硬阻塞与待决攻城占领弹窗只读扫描模块（Layer 2）。

模块职责：
    面向 `DeterministicGamePort.scan_turn_blockers`（以及后续 E5 尾步重扫）提供确定性、
    严格零写操作的阻塞扫描能力，组合共享 `AdapterState` 实现：
    1. 公开不可变映射 `ENDTURN_BLOCKING_ESCALATION_MAP`（与 `mod/Lua/CAB_Collector_Core.lua`
       中 24 类 `ENDTURN_BLOCKING_ENUM_NAMES` 100% 一致）、`NO_BLOCKING_NAME` 与
       `PENDING_CITY_CAPTURE_BLOCKER_TYPE` 常量；
    2. 四个可复用的纯辅助函数：`resolve_blocker_entity_ref`、`build_end_turn_blocker`、
       `build_pending_capture_blocker` 与 `deduplicate_blockers`；
    3. `BlockerScanOperations.scan_turn_blockers`：在共享操作锁内依次拉取并严格核验
       `get_bridge_status`（必要时至多补查一次 `get_turn_overview`）与
       `get_pending_city_capture`（`stale=True` 时至多原样重查一次），全程零写操作、
       不强制要求有效感知缓存，将全部协议异常收敛为 `GameAdapterFaultError(confirmation_sent=False)`。

依赖红线：
    禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
    civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
    裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
    禁止动态导入、直接写入标准输出及直接依赖 PIL。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
from types import MappingProxyType
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.bridge import BridgeStatusDTO
from civ5_agent_console.schemas.city_gov import PendingCityCaptureDTO
from civ5_agent_console.schemas.game_state import EndTurnStatusDTO, TurnOverviewDTO
from civ5_agent_console.schemas.orchestrator import (
    ShortCodeEntityKindEnum as Kind,
    TurnBlockerSummaryDTO,
)

from .layer2_state import AdapterState
from .layer2_write_faults import collect_state_secrets, redact_write_data, redact_write_text
from .protocol import McpOutcomeKind, McpToolCallOutcome, build_adapter_fault_error

_ModelT = TypeVar("_ModelT", bound=BaseModel)

NO_BLOCKING_NAME: str = "NO_BLOCKING"
"""无回合结束阻塞时的标准枚举名称常量（与 Lua 采集层保持一致）。"""

PENDING_CITY_CAPTURE_BLOCKER_TYPE: str = "PENDING_CITY_CAPTURE"
"""待决攻城占领弹窗映射为 `TurnBlockerSummaryDTO.blocker_type` 时使用的固定类型名。"""

ENDTURN_BLOCKING_ESCALATION_MAP: Mapping[str, bool] = MappingProxyType(
    {
        # 4 类常规战术阻塞（无需上提 Tier 1 / 人类）
        "ENDTURN_BLOCKING_UNITS": False,
        "ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS": False,
        "ENDTURN_BLOCKING_STACKED_UNITS": False,
        "ENDTURN_BLOCKING_CITY_RANGE_ATTACK": False,
        # 20 类内政/战略/高影响阻塞（需上提 Tier 1 / 人类）
        "ENDTURN_BLOCKING_UNIT_PROMOTION": True,
        "ENDTURN_BLOCKING_RESEARCH": True,
        "ENDTURN_BLOCKING_FREE_TECH": True,
        "ENDTURN_BLOCKING_PRODUCTION": True,
        "ENDTURN_BLOCKING_POLICY": True,
        "ENDTURN_BLOCKING_FREE_POLICY": True,
        "ENDTURN_BLOCKING_DIPLO_VOTE": True,
        "ENDTURN_BLOCKING_MINOR_QUEST": True,
        "ENDTURN_BLOCKING_FOUND_PANTHEON": True,
        "ENDTURN_BLOCKING_FOUND_RELIGION": True,
        "ENDTURN_BLOCKING_ENHANCE_RELIGION": True,
        "ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF": True,
        "ENDTURN_BLOCKING_FAITH_GREAT_PERSON": True,
        "ENDTURN_BLOCKING_STEAL_TECH": True,
        "ENDTURN_BLOCKING_MAYA_LONG_COUNT": True,
        "ENDTURN_BLOCKING_FREE_ITEMS": True,
        "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS": True,
        "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES": True,
        "ENDTURN_BLOCKING_CHOOSE_ARCHAEOLOGY": True,
        "ENDTURN_BLOCKING_CHOOSE_IDEOLOGY": True,
    }
)
"""24 类官方回合结束阻塞枚举到 `requires_human_or_tier1` 的不可变映射表。"""

_MAX_PURE_JSON_DEPTH: int = 128
"""原始 JSON 载荷显式栈校验允许的最大容器嵌套深度，防止超深嵌套触发递归溢出。"""

_GET_BRIDGE_STATUS_TOOL: str = "get_bridge_status"
_GET_TURN_OVERVIEW_TOOL: str = "get_turn_overview"
_GET_PENDING_CAPTURE_TOOL: str = "get_pending_city_capture"

_END_TURN_REQUIRED_KEYS: frozenset[str] = frozenset(
    {"is_turn_active", "can_end_turn_now", "blocking_type_name"}
)
_CAPTURE_DECISION_FLAG_MAP: tuple[tuple[str, str], ...] = (
    ("can_annex", "ANNEX"),
    ("can_puppet", "PUPPET"),
    ("can_raze", "RAZE"),
    ("can_liberate", "LIBERATE"),
)

_INVALID_DETAIL_PLACEHOLDER: str = "<invalid>"
"""不受信任字段未通过原生标量类型核验时写入故障详情的固定安全占位符。"""


def _safe_detail_scalar(value: Any) -> str | int | bool | None:
    """仅在值为原生 `str` / `int` / `bool` / `None` 时原样返回，否则返回固定安全占位符。

    做什么：
        使用身份比较 `type(value) is ...` 排除子类、容器、自定义对象与枚举实例，
        绝不触发不受信任对象的 `__str__` / `__repr__`，防止脱敏递归或 `RecursionError`。
    """
    if value is None or type(value) is bool or type(value) is int or type(value) is str:
        return value
    return _INVALID_DETAIL_PLACEHOLDER


def _safe_outcome_kind(reply: Any) -> str | None:
    """安全提取 `McpToolCallOutcome.kind` 详情值，仅接受原生 `McpOutcomeKind` 枚举。"""
    if type(reply) is not McpToolCallOutcome:
        return None
    kind = reply.kind
    if type(kind) is McpOutcomeKind:
        return kind.value if type(kind.value) is str else _INVALID_DETAIL_PLACEHOLDER
    return _INVALID_DETAIL_PLACEHOLDER


def _safe_exception_reason(exc: BaseException) -> str:
    """把内部受控异常转换为原生 `str` 诊断文案，异常文本化失败时回落固定安全值。"""
    try:
        reason = str(exc)
    except Exception:
        return _INVALID_DETAIL_PLACEHOLDER
    return reason if type(reason) is str else _INVALID_DETAIL_PLACEHOLDER


def _strict_validation_details(exc: Exception) -> dict[str, Any]:
    """保留严格校验的字段位置与错误类型，避免 Pydantic 截断的原始输入进入诊断。"""
    if isinstance(exc, ValidationError):
        return {
            "reason": "ValidationError",
            "errors": [
                {"loc": list(error["loc"]), "type": error["type"]}
                for error in exc.errors(include_input=False, include_context=False, include_url=False)
            ],
        }
    return {"reason": "模型严格校验异常"}


def _blocker_fault(
    code: str,
    message: str,
    *,
    secret_values: tuple[str, ...] = (),
    tool_name: str | None = None,
    details: dict[str, Any] | None = None,
) -> GameAdapterFaultError:
    """构造不可重试的只读阻塞故障，统一擦除动态详情键值和消息中的运行期凭据。"""
    # 动态诊断先完成全部脱敏，固定协议标识使用空凭据集以避免子串碰撞。
    return build_adapter_fault_error(
        code=code,
        message=redact_write_text(message, secret_values=secret_values),
        tool_name=tool_name,
        confirmation_sent=False,
        retryable=False,
        details=redact_write_data(details, secret_values=secret_values),
        secret_values=(),
    )


def _ensure_pure_json_payload(value: Any, *, max_depth: int = _MAX_PURE_JSON_DEPTH) -> None:
    """使用显式迭代栈校验原始载荷必须为纯 JSON 兼容结构，消除递归栈溢出并阻断非法对象绕过。

    做什么：
        通过四元组 `(is_exit, payload_or_id, depth, path)` 显式遍历容器并维护当前活动祖先集合：
        1. 仅允许原生 `dict`（键严格满足 `type(k) is str`）、原生 `list`、`None`、`bool`、
           `int`、`str` 及有限 `float`，全部类型检查采用身份比较 `is`；
        2. 显式拒绝自定义子类、`BaseModel`、`tuple`、`set`、非有限浮点、循环引用与超深嵌套；
        3. 精准区分循环引用与合法共享子对象（DAG），所有诊断错误均使用固定安全文案，
           严禁对不受信任对象读取 `__name__`、`repr` 或 `str`。
    """
    active_ids: set[int] = set()
    stack: list[tuple[bool, Any, int, str]] = [(False, value, 0, "$")]

    while stack:
        is_exit, current, depth, path = stack.pop()
        if is_exit:
            active_ids.remove(current)
            continue

        current_type = type(current)
        if (
            current is None
            or current_type is bool
            or current_type is int
            or current_type is str
        ):
            continue

        if current_type is float:
            if not math.isfinite(current):
                raise ValueError(f"原始载荷 {path} 包含非有限浮点数")
            continue

        if current_type is list:
            obj_id = id(current)
            if obj_id in active_ids:
                raise ValueError(f"原始载荷 {path} 存在循环引用")
            if depth >= max_depth:
                raise ValueError(f"原始载荷 {path} 嵌套深度超过上限 {max_depth}")
            active_ids.add(obj_id)
            stack.append((True, obj_id, depth, path))
            next_depth = depth + 1
            for index in range(len(current) - 1, -1, -1):
                stack.append((False, current[index], next_depth, f"{path}[{index}]"))
            continue

        if current_type is dict:
            obj_id = id(current)
            if obj_id in active_ids:
                raise ValueError(f"原始载荷 {path} 存在循环引用")
            if depth >= max_depth:
                raise ValueError(f"原始载荷 {path} 嵌套深度超过上限 {max_depth}")
            items = list(current.items())
            for key, _ in items:
                if type(key) is not str:
                    raise ValueError(f"原始载荷 {path} 包含非原生字符串键")
            active_ids.add(obj_id)
            stack.append((True, obj_id, depth, path))
            next_depth = depth + 1
            for key, item in reversed(items):
                # 用括号隔开原始键，便于故障出口识别键内的凭据标签。
                stack.append((False, item, next_depth, f"{path}[{key}]"))
            continue

        raise ValueError(f"原始载荷 {path} 包含非纯 JSON 类型值")


def _validate_strict_outcome(
    reply: Any,
    *,
    expected_tool: str,
    expected_model: type[_ModelT],
    fault_prefix: str,
    secret_values: tuple[str, ...] = (),
) -> tuple[_ModelT, dict[str, Any]]:
    """对单次只读 MCP 工具回包执行高强度协议核验并返回严格重建的模型与原始字典。

    做什么：
        1. 按身份比较核验 `reply` 为 `McpToolCallOutcome`、`kind is OK`、工具名与模型类型精确匹配、
           `raw_payload` 为原生 `dict`；
        2. 在任何字典键查找之前运行显式迭代栈纯 JSON 校验；
        3. 通过 `expected_model.model_validate(raw_payload, strict=True)` 严格重建模型，
           并在安全异常边界内比对 `checked == reply.model`。
    """
    if (
        type(reply) is not McpToolCallOutcome
        or reply.kind is not McpOutcomeKind.OK
        or type(reply.tool_name) is not str
        or reply.tool_name != expected_tool
        or type(reply.model) is not expected_model
        or type(reply.raw_payload) is not dict
    ):
        raise _blocker_fault(
            f"{fault_prefix}_INVALID",
            "阻塞扫描回包状态、工具名、模型类型或原始载荷结构不合法",
            tool_name=expected_tool,
            secret_values=secret_values,
            details={"outcome_kind": _safe_outcome_kind(reply)},
        )

    raw_payload: dict[str, Any] = reply.raw_payload
    try:
        _ensure_pure_json_payload(raw_payload)
    except ValueError as exc:
        raise _blocker_fault(
            f"{fault_prefix}_NON_JSON_PAYLOAD",
            "阻塞扫描原始载荷包含非纯 JSON 结构",
            tool_name=expected_tool,
            secret_values=secret_values,
            details={"reason": _safe_exception_reason(exc)},
        ) from None

    try:
        checked = expected_model.model_validate(raw_payload, strict=True)
    except (ValidationError, TypeError, ValueError, RecursionError) as exc:
        raise _blocker_fault(
            f"{fault_prefix}_STRICT_FAILED",
            "阻塞扫描原始载荷未通过严格类型核验",
            tool_name=expected_tool,
            secret_values=secret_values,
            details=_strict_validation_details(exc),
        ) from None

    try:
        is_equal = bool(checked == reply.model)
    except Exception:
        is_equal = False
    if not is_equal:
        raise _blocker_fault(
            f"{fault_prefix}_MISMATCH",
            "阻塞扫描原始载荷与解析模型不一致",
            tool_name=expected_tool,
            secret_values=secret_values,
        )

    return checked, raw_payload


def _validate_raw_end_turn_status(
    raw_end_turn_status: Any,
    *,
    tool_name: str,
    secret_values: tuple[str, ...] = (),
) -> None:
    """核验非空 `end_turn_status` 原始字典显式包含必填键且类型严格合法。"""
    if type(raw_end_turn_status) is not dict:
        raise _blocker_fault(
            "END_TURN_STATUS_INVALID",
            "end_turn_status 原始载荷必须为 JSON 对象",
            tool_name=tool_name,
            secret_values=secret_values,
        )
    if not (_END_TURN_REQUIRED_KEYS <= raw_end_turn_status.keys()):
        raise _blocker_fault(
            "END_TURN_STATUS_INCOMPLETE",
            "end_turn_status 原始载荷缺少必填字段",
            tool_name=tool_name,
            secret_values=secret_values,
        )
    if (
        type(raw_end_turn_status["is_turn_active"]) is not bool
        or type(raw_end_turn_status["can_end_turn_now"]) is not bool
        or type(raw_end_turn_status["blocking_type_name"]) is not str
    ):
        raise _blocker_fault(
            "END_TURN_STATUS_TYPE_INVALID",
            "end_turn_status 必填字段类型不合法",
            tool_name=tool_name,
            secret_values=secret_values,
        )


def _is_valid_blocking_type_name(name: Any) -> bool:
    """判断阻塞枚举名是否为非空且不含任何首尾或内部空白字符的原生字符串。"""
    return type(name) is str and bool(name) and not any(ch.isspace() for ch in name)


def _needs_end_turn_fallback(status: EndTurnStatusDTO | None) -> bool:
    """判定当前 `EndTurnStatusDTO` 是否缺失或处于未决/自相矛盾态，需要补查一次概览。"""
    if status is None:
        return True
    if status.is_turn_active is not True:
        return True
    name = status.blocking_type_name
    if not _is_valid_blocking_type_name(name):
        return True
    if status.can_end_turn_now is False and name == NO_BLOCKING_NAME:
        return True
    if status.can_end_turn_now is True and name != NO_BLOCKING_NAME:
        return True
    if status.can_end_turn_now is True and (
        status.blocking_unit_id is not None or status.blocking_city_id is not None
    ):
        return True
    return False


def _validate_non_negative_strict_int(
    value: Any,
    *,
    field_name: str,
    tool_name: str | None,
    secret_values: tuple[str, ...] = (),
) -> int:
    """严格校验实体 ID 必须为非负原生 `int`（拒绝 `bool`、负数及子类），否则抛协议故障。"""
    if type(value) is not int or value < 0:
        raise _blocker_fault(
            "BLOCKER_INVALID_ENTITY_ID",
            f"阻塞关联实体字段 {field_name} 必须为非负整数",
            tool_name=tool_name,
            secret_values=secret_values,
        )
    return value


def _validate_end_turn_entity_ids(
    status: EndTurnStatusDTO,
    *,
    tool_name: str,
    secret_values: tuple[str, ...] = (),
) -> None:
    """核验 `EndTurnStatusDTO` 关联单位/城市编号无双实体冲突、无布尔与无负数。"""
    unit_id = status.blocking_unit_id
    city_id = status.blocking_city_id
    if unit_id is not None and city_id is not None:
        raise _blocker_fault(
            "BLOCKER_ENTITY_CONFLICT",
            "回合阻塞同时包含 blocking_unit_id 与 blocking_city_id，实体引用冲突",
            tool_name=tool_name,
            secret_values=secret_values,
        )
    if unit_id is not None:
        _validate_non_negative_strict_int(
            unit_id, field_name="blocking_unit_id", tool_name=tool_name, secret_values=secret_values,
        )
    if city_id is not None:
        _validate_non_negative_strict_int(
            city_id, field_name="blocking_city_id", tool_name=tool_name, secret_values=secret_values,
        )


def resolve_blocker_entity_ref(
    state: AdapterState,
    *,
    unit_id: int | None = None,
    city_id: int | None = None,
) -> str | int | None:
    """将阻塞项携带的单位或城市原生编号解析为当前有效短码，未同步或未命中时回落原生整数。

    做什么：
        1. 校验 `state` 为 `AdapterState`；若 `unit_id` 与 `city_id` 同时非空则抛
           `GameAdapterFaultError(confirmation_sent=False)`；
        2. 对非空编号严格校验 `type(v) is int and v >= 0`（拒绝 `bool`、负数与 `int` 子类）；
        3. 若当前感知缓存有效，优先经 `state.resolve_entity` 匹配对应我方唯一短码
           （单位限 `OUR_UNIT`、城市限 `OUR_CITY`，并核对归属为当前活跃玩家）；
        4. 未同步、缓存已失效或未命中唯一我方短码时回落返回严格 `int`；全缺失返回 `None`。

    为什么这么做：
        阻塞扫描在回合同步前、写操作使缓存失效后及 E5 尾步重扫期间均可调用；
        命中短码时便于上层与地图锚定。读取缓存时仅对 ValueError 和关闭或故障期间的
        ADAPTER_UNAVAILABLE 回落 raw_id，其他 GameAdapterFaultError 原样透传。
    """
    if not isinstance(state, AdapterState):
        raise TypeError("state 必须为 AdapterState 实例")
    secret_values = collect_state_secrets(state)
    if unit_id is not None and city_id is not None:
        raise _blocker_fault(
            "BLOCKER_ENTITY_CONFLICT",
            "阻塞实体解析不能同时提供 unit_id 与 city_id",
            secret_values=secret_values,
        )
    if unit_id is None and city_id is None:
        return None

    if unit_id is not None:
        raw_id = _validate_non_negative_strict_int(
            unit_id, field_name="unit_id", tool_name=None, secret_values=secret_values,
        )
        expected_kind = "UNIT"
        required_kind = Kind.OUR_UNIT
    else:
        raw_id = _validate_non_negative_strict_int(
            city_id, field_name="city_id", tool_name=None, secret_values=secret_values,
        )
        expected_kind = "CITY"
        required_kind = Kind.OUR_CITY

    try:
        cache = state.require_cache()
    except ValueError:
        return raw_id
    except GameAdapterFaultError as exc:
        if exc.fault.code == "ADAPTER_UNAVAILABLE":
            return raw_id
        raise

    active_player_id = cache.overview.active_player_id
    if type(active_player_id) is not int or active_player_id < 0:
        return raw_id

    entry = state.resolve_entity(raw_id, expected_kind)
    if entry is None:
        # 敌我同号导致裸整数存在歧义时，改用带归属前缀的原生复合串定向查找我方唯一短码。
        entry = state.resolve_entity(f"{active_player_id}:{raw_id}", expected_kind)

    if (
        entry is not None
        and entry.entity_kind is required_kind
        and entry.owner_player_id == active_player_id
    ):
        return entry.short_code
    return raw_id


def build_end_turn_blocker(
    state: AdapterState,
    status: EndTurnStatusDTO,
) -> TurnBlockerSummaryDTO | None:
    """将已判定的确定态 `EndTurnStatusDTO` 构造为 `TurnBlockerSummaryDTO`，无阻塞返回 `None`。

    做什么：
        1. 校验 `state` 与 `status` 类型，拦截非法或含空白的 `blocking_type_name`；
        2. 当 `blocking_type_name == NO_BLOCKING_NAME` 时返回 `None`；
        3. 已知 24 类按 `ENDTURN_BLOCKING_ESCALATION_MAP` 映射 `requires_human_or_tier1`，
           未知非空无空白枚举名原样保留并保守上提（`requires_human_or_tier1=True`）；
        4. 通过 `resolve_blocker_entity_ref` 映射关联实体，并生成优先取自
           `notification_summary.strip()` 的可读中文描述。
    """
    if not isinstance(state, AdapterState):
        raise TypeError("state 必须为 AdapterState 实例")
    if not isinstance(status, EndTurnStatusDTO):
        raise TypeError("status 必须为 EndTurnStatusDTO 实例")

    blocking_name = status.blocking_type_name
    if not _is_valid_blocking_type_name(blocking_name):
        raise _blocker_fault(
            "BLOCKER_TYPE_NAME_INVALID",
            "阻塞类型名必须为非空且不含空白字符的字符串",
            secret_values=collect_state_secrets(state),
        )
    if blocking_name == NO_BLOCKING_NAME:
        return None

    entity_ref = resolve_blocker_entity_ref(
        state,
        unit_id=status.blocking_unit_id,
        city_id=status.blocking_city_id,
    )
    requires_escalation = ENDTURN_BLOCKING_ESCALATION_MAP.get(blocking_name, True)

    summary_text = (
        status.notification_summary.strip()
        if type(status.notification_summary) is str
        else ""
    )
    if summary_text:
        description = summary_text
    elif entity_ref is not None:
        description = f"当前存在回合结束阻塞：{blocking_name}（关联实体：{entity_ref}）"
    else:
        description = f"当前存在回合结束阻塞：{blocking_name}"

    return TurnBlockerSummaryDTO(
        blocker_type=blocking_name,
        entity_ref=entity_ref,
        description=description,
        requires_human_or_tier1=requires_escalation,
    )


def build_pending_capture_blocker(
    state: AdapterState,
    capture: PendingCityCaptureDTO,
) -> TurnBlockerSummaryDTO | None:
    """将有效的待决攻城占领弹窗上下文构造为 `TurnBlockerSummaryDTO`，否则返回 `None`。

    做什么：
        1. 仅当 `capture.has_pending_capture is True and capture.stale is not True` 时生成记录；
        2. 通过 `resolve_blocker_entity_ref(state, city_id=capture.city_id)` 映射占领城市引用
           （缺失留 `None`，非法类型或负数抛 `GameAdapterFaultError(confirmation_sent=False)`）；
        3. 汇总城市名与可用处置选项生成可读中文描述，并固定标记 `requires_human_or_tier1=True`。
    """
    if not isinstance(state, AdapterState):
        raise TypeError("state 必须为 AdapterState 实例")
    if not isinstance(capture, PendingCityCaptureDTO):
        raise TypeError("capture 必须为 PendingCityCaptureDTO 实例")

    if capture.has_pending_capture is not True or capture.stale is True:
        return None

    entity_ref = resolve_blocker_entity_ref(state, city_id=capture.city_id)

    city_name = capture.city_name.strip() if type(capture.city_name) is str else ""
    decisions: list[str] = [
        item.strip()
        for item in capture.available_decisions
        if type(item) is str and item.strip()
    ]
    if not decisions:
        decisions = [
            label
            for attr_name, label in _CAPTURE_DECISION_FLAG_MAP
            if getattr(capture, attr_name, False) is True
        ]

    parts: list[str] = ["存在待决攻城占领弹窗"]
    if city_name:
        parts.append(f"城市「{city_name}」")
    if decisions:
        parts.append(f"可用处置选项：{', '.join(decisions)}")
    else:
        parts.append("等待决策处置")
    description = "，".join(parts)

    return TurnBlockerSummaryDTO(
        blocker_type=PENDING_CITY_CAPTURE_BLOCKER_TYPE,
        entity_ref=entity_ref,
        description=description,
        requires_human_or_tier1=True,
    )


def deduplicate_blockers(
    blockers: Sequence[TurnBlockerSummaryDTO],
) -> list[TurnBlockerSummaryDTO]:
    """按 `(blocker_type, entity_ref)` 对阻塞列表保序去重并返回全新列表。

    做什么：
        校验输入为 `TurnBlockerSummaryDTO` 序列，保留每个 `(blocker_type, entity_ref)` 组合
        首次出现的条目。返回全新外层列表（浅拷贝），元素沿用原 TurnBlockerSummaryDTO 引用。
    """
    if isinstance(blockers, (str, bytes, bytearray)) or not isinstance(blockers, Sequence):
        raise TypeError("blockers 必须为 TurnBlockerSummaryDTO 序列")

    seen: set[tuple[str, type[Any], str | int | None]] = set()
    result: list[TurnBlockerSummaryDTO] = []
    for item in blockers:
        if not isinstance(item, TurnBlockerSummaryDTO):
            raise TypeError("blockers 元素必须全部为 TurnBlockerSummaryDTO 实例")
        key = (item.blocker_type, type(item.entity_ref), item.entity_ref)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


class BlockerScanOperations:
    """确定性回合硬阻塞与待决攻城占领弹窗只读扫描操作类。

    做什么：
        组合共享 `AdapterState`，提供 `scan_turn_blockers` 统一扫描入口，在共享操作锁内
        执行严格只读查询、单次概览补查与单次陈旧占领重查，绝不触发任何游戏写操作。
    """

    def __init__(self, state: AdapterState) -> None:
        """校验并保存共享 `AdapterState` 引用，禁止私自创建独立会话。"""
        if not isinstance(state, AdapterState):
            raise TypeError("state 必须为 AdapterState 实例")
        self._state = state

    async def _fetch_pending_capture_once(
        self, *, secret_values: tuple[str, ...] = (),
    ) -> PendingCityCaptureDTO:
        """执行单次 `get_pending_city_capture` 查询并完成显式字段与严格类型核验。"""
        reply = await self._state.call_tool(
            _GET_PENDING_CAPTURE_TOOL,
            {},
            expected_model=PendingCityCaptureDTO,
        )
        capture, raw_payload = _validate_strict_outcome(
            reply,
            expected_tool=_GET_PENDING_CAPTURE_TOOL,
            expected_model=PendingCityCaptureDTO,
            fault_prefix="PENDING_CAPTURE",
            secret_values=secret_values,
        )
        if "has_pending_capture" not in raw_payload or type(raw_payload["has_pending_capture"]) is not bool:
            raise _blocker_fault(
                "PENDING_CAPTURE_INCOMPLETE",
                "待决占领原始载荷缺少严格布尔字段 has_pending_capture",
                tool_name=_GET_PENDING_CAPTURE_TOOL,
                secret_values=secret_values,
            )
        if capture.city_id is not None:
            _validate_non_negative_strict_int(
                capture.city_id,
                field_name="city_id",
                tool_name=_GET_PENDING_CAPTURE_TOOL,
                secret_values=secret_values,
            )
        return capture

    async def scan_turn_blockers(self) -> list[TurnBlockerSummaryDTO]:
        """扫描当前全部 24 类回合结束硬阻塞与待决攻城占领弹窗清单（严格零写）。

        做什么：
            1. 在 `self._state.operation()` 锁内运行（关闭/故障实例立即抛故障，不要求缓存有效）；
            2. 调用 `get_bridge_status(include_end_turn_status=True)` 并严格核验；
            3. 若 `end_turn_status` 缺失或处于未决/矛盾态，至多调用一次 `get_turn_overview` 补查，
               补查后仍未决、矛盾或存在非法字段/双实体冲突时抛 `GameAdapterFaultError(confirmation_sent=False)`；
            4. 调用 `get_pending_city_capture` 并严格核验，若 `stale is True` 则至多原样重查一次，
               二次仍 `stale is True` 时抛 `GameAdapterFaultError(confirmation_sent=False)`；
            5. 分别构造 0~1 条回合阻塞与 0~1 条待决占领记录，合并去重后返回。
        """
        async with self._state.operation():
            # 扫描与补查共用会话凭据清单，避免任一协议故障分支漏掉脱敏。
            secret_values = collect_state_secrets(self._state)
            bridge_reply = await self._state.call_tool(
                _GET_BRIDGE_STATUS_TOOL,
                {"include_end_turn_status": True},
                expected_model=BridgeStatusDTO,
            )
            bridge_status, raw_bridge = _validate_strict_outcome(
                bridge_reply,
                expected_tool=_GET_BRIDGE_STATUS_TOOL,
                expected_model=BridgeStatusDTO,
                fault_prefix="BRIDGE_STATUS",
                secret_values=secret_values,
            )

            end_turn_status = bridge_status.end_turn_status
            end_turn_source_tool = _GET_BRIDGE_STATUS_TOOL
            if end_turn_status is not None:
                _validate_raw_end_turn_status(
                    raw_bridge.get("end_turn_status"),
                    tool_name=_GET_BRIDGE_STATUS_TOOL,
                    secret_values=secret_values,
                )

            if _needs_end_turn_fallback(end_turn_status):
                overview_reply = await self._state.call_tool(
                    _GET_TURN_OVERVIEW_TOOL,
                    {},
                    expected_model=TurnOverviewDTO,
                )
                overview, raw_overview = _validate_strict_outcome(
                    overview_reply,
                    expected_tool=_GET_TURN_OVERVIEW_TOOL,
                    expected_model=TurnOverviewDTO,
                    fault_prefix="TURN_OVERVIEW",
                    secret_values=secret_values,
                )
                end_turn_status = overview.end_turn_status
                end_turn_source_tool = _GET_TURN_OVERVIEW_TOOL
                if end_turn_status is None:
                    raise _blocker_fault(
                        "END_TURN_STATUS_MISSING",
                        "补查回合概览后仍缺少 end_turn_status",
                        tool_name=_GET_TURN_OVERVIEW_TOOL,
                        secret_values=secret_values,
                    )
                _validate_raw_end_turn_status(
                    raw_overview.get("end_turn_status"),
                    tool_name=_GET_TURN_OVERVIEW_TOOL,
                    secret_values=secret_values,
                )
                if _needs_end_turn_fallback(end_turn_status):
                    raise _blocker_fault(
                        "END_TURN_STATUS_UNRESOLVED",
                        "补查回合概览后 end_turn_status 仍处于非活动回合、未决或自相矛盾状态",
                        tool_name=_GET_TURN_OVERVIEW_TOOL,
                        secret_values=secret_values,
                        details={
                            "is_turn_active": _safe_detail_scalar(end_turn_status.is_turn_active),
                            "can_end_turn_now": _safe_detail_scalar(end_turn_status.can_end_turn_now),
                            "blocking_type_name": _safe_detail_scalar(end_turn_status.blocking_type_name),
                        },
                    )

            if end_turn_status is None:
                raise _blocker_fault(
                    "END_TURN_STATUS_MISSING",
                    "回合结束阻塞状态缺失",
                    tool_name=end_turn_source_tool,
                    secret_values=secret_values,
                )
            _validate_end_turn_entity_ids(
                end_turn_status, tool_name=end_turn_source_tool, secret_values=secret_values,
            )

            capture = await self._fetch_pending_capture_once(secret_values=secret_values)
            if capture.stale is True:
                capture = await self._fetch_pending_capture_once(secret_values=secret_values)
                if capture.stale is True:
                    raise _blocker_fault(
                        "PENDING_CAPTURE_STALE",
                        "待决攻城占领查询经一次重查后仍处于 stale=True 状态",
                        tool_name=_GET_PENDING_CAPTURE_TOOL,
                        secret_values=secret_values,
                        details={"has_pending_capture": _safe_detail_scalar(capture.has_pending_capture)},
                    )

            blockers: list[TurnBlockerSummaryDTO] = []
            end_turn_blocker = build_end_turn_blocker(self._state, end_turn_status)
            if end_turn_blocker is not None:
                blockers.append(end_turn_blocker)
            capture_blocker = build_pending_capture_blocker(self._state, capture)
            if capture_blocker is not None:
                blockers.append(capture_blocker)
            return deduplicate_blockers(blockers)


__all__ = [
    "BlockerScanOperations",
    "ENDTURN_BLOCKING_ESCALATION_MAP",
    "NO_BLOCKING_NAME",
    "PENDING_CITY_CAPTURE_BLOCKER_TYPE",
    "build_end_turn_blocker",
    "build_pending_capture_blocker",
    "deduplicate_blockers",
    "resolve_blocker_entity_ref",
]

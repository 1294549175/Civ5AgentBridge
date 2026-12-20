"""离线核对单位、城市与科技政策写指令，并生成 M2 所需的原生参数。

依赖红线
禁止导入 `civ5_agent_console.{mcp_server,llm_gateway,cli_console}`、
`civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}`、
裸包 `mcp_server`、`llm_gateway`、`cli_console` 以及 `langgraph`、`textual`。
禁止动态导入、直接写入标准输出或直接依赖 `PIL`。
写通道禁止引入 `HighRiskGrantDTO`，禁止与授权记账或确认预览漂移比对耦合。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal, TypeAlias, get_args

from pydantic import BaseModel

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.actions import (
    ActionExecutionResultDTO,
    AdoptPolicyResultDTO,
    CityAttackResultDTO,
    PromoteUnitResultDTO,
    PurchaseItemResultDTO,
    PurchasePlotResultDTO,
    SetProductionResultDTO,
    SetResearchResultDTO,
)
from civ5_agent_console.schemas.city_gov import (
    CityCaptureDecisionLiteral,
    CityCitizenOperationLiteral,
    CityQueueBuildingOperationLiteral,
    CityStatusActionLiteral,
    ManageCityCitizensResultDTO,
    ManageCityQueueBuildingResultDTO,
    ManageCityStatusResultDTO,
    ResolveCityCaptureResultDTO,
)
from civ5_agent_console.schemas.common import (
    ActionTypeLiteral,
    AssetKindLiteral,
    OrderCategoryLiteral,
    PolicyTargetCategoryLiteral,
    UnitMissionCategoryLiteral,
    YieldTypeLiteral,
)
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum,
    AtomicGameCommandDTO,
    ShortCodeEntryDTO,
    ShortCodeEntityKindEnum as Kind,
)
from civ5_agent_console.schemas.world_map import UnitMissionResultDTO

from .layer2_entities import resolve_target
from .layer2_state import AdapterState
from .layer2_write_faults import assert_no_embedded_confirm_token, ensure_pure_json_payload


class CommandPrecheckError(ValueError):
    """报告本地参数拒绝原因，便于上层在发出任何工具调用前记录失败。"""

    def __init__(self, error_code: str, message: str) -> None:
        """保留可机读错误码与不含原始入参的消息。"""
        super().__init__(message)
        self.error_code = error_code
        self.message = message


@dataclass(frozen=True, slots=True)
class PreparedWriteCommand:
    """保存经校验的 M2 入参与回执判定信息，供写确认内核调度。"""

    category: AtomicCommandCategoryEnum
    tool_name: str
    arguments: dict[str, Any]
    expected_model: type[BaseModel]
    success_field: Literal["executed", "applied", "purchased", "adopted", "promoted"]
    require_applied_true: bool = False
    upgrade_unit_short_code: str | None = None


WriteParamBuilder: TypeAlias = Callable[[AdapterState, AtomicGameCommandDTO, dict[str, Any]], PreparedWriteCommand]


@dataclass(frozen=True, slots=True)
class WriteRouteSpec:
    """登记工具所属领域与参数构建器，供调用方核对命令类别后分发。"""

    category: AtomicCommandCategoryEnum
    tool_name: str
    builder: WriteParamBuilder


def precheck_raw_command_params(command: AtomicGameCommandDTO) -> dict[str, Any]:
    """复用 E3 的纯 JSON 与令牌检查，防止构造绕过及外带确认令牌。"""
    params = command.params
    if type(params) is not dict:
        raise CommandPrecheckError("INVALID_PARAMS", "命令参数必须为原生字典")
    try:
        ensure_pure_json_payload(params)
    except ValueError:
        raise CommandPrecheckError("INVALID_PARAMS", "命令参数必须为纯 JSON") from None
    try:
        assert_no_embedded_confirm_token(params)
    except ValueError:
        raise CommandPrecheckError("EMBEDDED_CONFIRM_TOKEN_FORBIDDEN", "命令参数不得外带确认令牌") from None
    return params.copy()


def ensure_allowed_keys(params: Mapping[str, Any], allowed: frozenset[str], *, context: str) -> None:
    """仅允许工具明确处理的参数键，诊断中省略外部键名。"""
    for key in params:
        if type(key) is not str or key not in allowed:
            raise CommandPrecheckError("INVALID_PARAMS", f"{context} 含有不支持的参数键")


def reject_unused_command_fields(
    command: AtomicGameCommandDTO, *, allow_actor: bool = False,
    allow_target: bool = False, allow_coords: bool = False,
) -> None:
    """拒绝没有原生落点的顶层实体或坐标字段，避免悄悄丢弃调用意图。"""
    if not allow_actor and command.actor_ref is not None:
        raise CommandPrecheckError("INVALID_PARAMS", "此操作不接受 actor_ref")
    if not allow_target and command.target_ref is not None:
        raise CommandPrecheckError("INVALID_PARAMS", "此操作不接受 target_ref")
    if not allow_coords and (command.target_x is not None or command.target_y is not None):
        raise CommandPrecheckError("INVALID_PARAMS", "此操作不接受顶层目标坐标")


def require_strict_int(value: Any, name: str) -> int:
    """校验原生整数，阻止布尔值、子类和字符串隐式转换。"""
    if type(value) is not int:
        raise CommandPrecheckError("INVALID_PARAMS", f"{name} 必须为整数")
    return value


def require_non_negative_int(value: Any, name: str) -> int:
    """校验原生非负整数，供数字 ID 和队列索引使用。"""
    number = require_strict_int(value, name)
    if number < 0:
        raise CommandPrecheckError("INVALID_PARAMS", f"{name} 必须为非负整数")
    return number


def require_positive_int(value: Any, name: str) -> int:
    """校验原生正整数，避免把零或负数作为数量下发。"""
    number = require_strict_int(value, name)
    if number <= 0:
        raise CommandPrecheckError("INVALID_PARAMS", f"{name} 必须为正整数")
    return number


def require_strict_bool(value: Any, name: str) -> bool:
    """只接收原生布尔值，保持显式开关语义。"""
    if type(value) is not bool:
        raise CommandPrecheckError("INVALID_PARAMS", f"{name} 必须为布尔值")
    return value


def require_positive_finite_float(value: Any, name: str) -> float:
    """按 M2 接收原生整数或浮点数，并拒绝溢出、非有限数及非正值。"""
    if type(value) is int or type(value) is float:
        try:
            number = float(value)
        except OverflowError:
            pass
        else:
            if math.isfinite(number) and number > 0:
                return number
    raise CommandPrecheckError("INVALID_PARAMS", f"{name} 必须为有限正数")


def require_literal_str(value: Any, name: str, allowed: frozenset[str]) -> str:
    """校验与 M2 完全一致的字面量，禁止隐式大小写转换。"""
    if type(value) is not str or value not in allowed:
        raise CommandPrecheckError("INVALID_PARAMS", f"{name} 必须为支持的字面量")
    return value


def _require_nonblank_str(value: Any, name: str) -> str:
    """按 M2 去除标识首尾空白，避免将空内容传入原生接口。"""
    if type(value) is str:
        cleaned = value.strip()
        if cleaned:
            return cleaned
    raise CommandPrecheckError("INVALID_PARAMS", f"{name} 必须为非空字符串")


def require_non_entity_identifier(value: Any, name: str) -> str | int:
    """保留 M2 项目标识的字符串或整数类型，数字取值由 M2 领域查找解释。"""
    if type(value) is int:
        return value
    return _require_nonblank_str(value, name)


def require_building_identifier(value: Any, name: str) -> str | int:
    """校验建筑类型或非负 ID，使专家与出售操作遵循 M2 的建筑标识契约。"""
    if type(value) is int:
        return require_non_negative_int(value, name)
    return _require_nonblank_str(value, name)


def _resolve_visible(
    state: AdapterState, ref: Any, expected_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"],
    *, required_kind: Kind | None = None, owner_id: int | None = None,
) -> tuple[ShortCodeEntryDTO, int]:
    """让可见索引解释短码与复合标识，统一转换为不含实体原值的前拒。"""
    if type(ref) is int:
        require_non_negative_int(ref, "实体引用")
    elif type(ref) is not str:
        raise CommandPrecheckError("INVALID_PARAMS", "实体引用必须为字符串或整数")
    try:
        return resolve_target(state, ref, expected_kind, required_kind=required_kind, owner_id=owner_id)
    except (ValueError, GameAdapterFaultError):
        raise CommandPrecheckError("INVALID_PARAMS", "实体不可见、存在歧义或类型与归属不符") from None


def _resolve_merged_owned(
    state: AdapterState, ref: Any, param: Any, *, param_key: str, required: bool,
    expected_kind: Literal["UNIT", "CITY"], required_kind: Kind,
) -> tuple[ShortCodeEntryDTO, int] | None:
    """校验两个引用的可见性与当前归属，共存时要求相同原生编号。"""
    sources = [value for value in (ref, param) if value is not None]
    if not sources:
        if required:
            raise CommandPrecheckError("INVALID_PARAMS", f"缺少 {param_key} 对应的己方实体")
        return None

    try:
        owner = state.require_cache().overview.active_player_id
    except (ValueError, GameAdapterFaultError):
        raise CommandPrecheckError("INVALID_PARAMS", "需要有效的当前回合视野") from None
    owner = require_non_negative_int(owner, "当前玩家编号")
    resolved = [
        _resolve_visible(state, value, expected_kind, required_kind=required_kind, owner_id=owner)
        for value in sources
    ]
    if len(resolved) == 2 and resolved[0][1] != resolved[1][1]:
        raise CommandPrecheckError("INVALID_PARAMS", f"{param_key} 的实体来源冲突")
    return resolved[0]


def resolve_merged_our_unit(
    state: AdapterState, command: AtomicGameCommandDTO, params: Mapping[str, Any],
    *, param_key: str = "unit_id", required: bool = True,
) -> tuple[ShortCodeEntryDTO, int] | None:
    """合并主体和原生槽的引用，并确认它们均指向当前玩家单位。"""
    return _resolve_merged_owned(
        state, command.actor_ref, params.get(param_key), param_key=param_key, required=required,
        expected_kind="UNIT", required_kind=Kind.OUR_UNIT,
    )


def resolve_merged_our_city(
    state: AdapterState, command: AtomicGameCommandDTO, params: Mapping[str, Any],
    *, ref_slot: Literal["actor", "target"], param_key: str = "city_id", required: bool = True,
) -> tuple[ShortCodeEntryDTO, int] | None:
    """合并指定顶层引用和原生槽，城市缺省时避免访问视野缓存。"""
    ref = command.actor_ref if ref_slot == "actor" else command.target_ref
    return _resolve_merged_owned(
        state, ref, params.get(param_key), param_key=param_key, required=required,
        expected_kind="CITY", required_kind=Kind.OUR_CITY,
    )


def _coords_pair(x: Any, y: Any, x_name: str, y_name: str) -> tuple[int, int] | None:
    """独立核对每个坐标来源，防止把两个来源的单边坐标拼在一起。"""
    if x is None and y is None:
        return None
    if x is None or y is None:
        raise CommandPrecheckError("INVALID_PARAMS", f"{x_name} 和 {y_name} 必须成对提供")
    return require_strict_int(x, x_name), require_strict_int(y, y_name)


def resolve_merged_coords(
    state: AdapterState, command: AtomicGameCommandDTO, params: Mapping[str, Any],
    *, x_key: str = "target_x", y_key: str = "target_y", allow_target_ref_coord: bool = False,
    target_ref_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"] = "ANY",
    target_ref_required_kind: Kind | None = None, required: bool = False,
) -> tuple[int, int] | None:
    """合并顶层坐标、原生槽和可见实体坐标，确保所有来源一致。"""
    sources = [
        _coords_pair(command.target_x, command.target_y, "target_x", "target_y"),
        _coords_pair(params.get(x_key), params.get(y_key), x_key, y_key),
    ]
    if allow_target_ref_coord and command.target_ref is not None:
        entry, _ = _resolve_visible(
            state, command.target_ref, target_ref_kind, required_kind=target_ref_required_kind,
        )
        if entry.x is None or entry.y is None:
            raise CommandPrecheckError("INVALID_PARAMS", "目标实体没有可用坐标")
        sources.append(_coords_pair(entry.x, entry.y, x_key, y_key))
    chosen = None
    for coords in sources:
        if coords is not None:
            if chosen is not None and chosen != coords:
                raise CommandPrecheckError("INVALID_PARAMS", "目标坐标来源冲突")
            chosen = coords
    if required and chosen is None:
        raise CommandPrecheckError("INVALID_PARAMS", f"缺少 {x_key} 和 {y_key}")
    return chosen


_Category = AtomicCommandCategoryEnum
_ACTIONS = frozenset(get_args(ActionTypeLiteral))
_MISSIONS = frozenset(get_args(UnitMissionCategoryLiteral))
_DIRECTED_MISSIONS = frozenset({"SWAP_UNITS", "REBASE", "AIR_SWEEP", "NUKE", "PARADROP", "AIRLIFT", "EMBARK"})
_ORDERS = frozenset(get_args(OrderCategoryLiteral))
_ASSET_KINDS = frozenset(get_args(AssetKindLiteral))
_YIELD_TYPES = frozenset(get_args(YieldTypeLiteral))
_CITY_STATUS_ACTIONS = frozenset(get_args(CityStatusActionLiteral))
_CITIZEN_OPERATIONS = frozenset(get_args(CityCitizenOperationLiteral))
_QUEUE_OPERATIONS = frozenset(get_args(CityQueueBuildingOperationLiteral))
_CAPTURE_DECISIONS = frozenset(get_args(CityCaptureDecisionLiteral))
_POLICY_CATEGORIES = frozenset(get_args(PolicyTargetCategoryLiteral))
_TARGET_COORD_KEYS = frozenset({"target_x", "target_y"})
_CITY_CITIZEN_KEYS = frozenset({"plot_index", "x", "y", "building", "focus_type", "avoid_growth", "enabled"})
_CITY_QUEUE_KEYS = frozenset({"queue_index", "building"})


def _own_city_id(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> int:
    """取得治理工具必填的当前玩家城市编号。"""
    resolved = resolve_merged_our_city(state, command, params, ref_slot="actor")
    assert resolved is not None
    return resolved[1]


def _required_target_coords(
    state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any],
) -> tuple[int, int]:
    """为战术与购地动作汇合必须提供的目标坐标。"""
    coords = resolve_merged_coords(state, command, params, allow_target_ref_coord=True, required=True)
    assert coords is not None
    return coords


def _unit_step(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """将己方单位与必填目标位置转换为单步动作参数。"""
    tool = "execute_unit_step"
    ensure_allowed_keys(params, _TARGET_COORD_KEYS | {"unit_id", "action_type", "allow_declare_war"}, context=tool)
    reject_unused_command_fields(command, allow_actor=True, allow_target=True, allow_coords=True)
    unit = resolve_merged_our_unit(state, command, params)
    assert unit is not None
    x, y = _required_target_coords(state, command, params)
    arguments = {
        "unit_id": unit[1],
        "action_type": require_literal_str(params.get("action_type"), "action_type", _ACTIONS),
        "target_x": x,
        "target_y": y,
        "allow_declare_war": require_strict_bool(params.get("allow_declare_war", False), "allow_declare_war"),
    }
    return PreparedWriteCommand(_Category.UNIT_STEP, tool, arguments, ActionExecutionResultDTO, "executed")


def _unit_promote(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """校验晋升主体与晋升标识，保留数字和字符串两种原生形式。"""
    tool = "promote_unit"
    ensure_allowed_keys(params, frozenset({"unit_id", "promotion"}), context=tool)
    reject_unused_command_fields(command, allow_actor=True)
    unit = resolve_merged_our_unit(state, command, params)
    assert unit is not None
    arguments = {"unit_id": unit[1], "promotion": require_non_entity_identifier(params.get("promotion"), "promotion")}
    return PreparedWriteCommand(_Category.UNIT_PROMOTE, tool, arguments, PromoteUnitResultDTO, "promoted")


def _unit_mission(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """按任务类别核对条件入参，并为升级保留本回合的精确短码。"""
    tool = "execute_unit_mission"
    ensure_allowed_keys(
        params, _TARGET_COORD_KEYS | {"unit_id", "mission_category", "build_type", "allow_declare_war", "settle_delay_sec"},
        context=tool,
    )
    reject_unused_command_fields(command, allow_actor=True, allow_target=True, allow_coords=True)
    unit = resolve_merged_our_unit(state, command, params)
    assert unit is not None
    entry, raw_id = unit
    mission = require_literal_str(params.get("mission_category"), "mission_category", _MISSIONS)
    coords = resolve_merged_coords(
        state, command, params, allow_target_ref_coord=True, required=mission in _DIRECTED_MISSIONS,
    )
    arguments: dict[str, Any] = {
        "unit_id": raw_id,
        "mission_category": mission,
        "allow_declare_war": require_strict_bool(params.get("allow_declare_war", False), "allow_declare_war"),
    }
    if coords is not None:
        arguments["target_x"], arguments["target_y"] = coords
    build_type = params.get("build_type")
    if build_type is not None or mission == "BUILD_IMPROVEMENT":
        arguments["build_type"] = _require_nonblank_str(build_type, "build_type")
    delay = params.get("settle_delay_sec")
    if delay is not None:
        arguments["settle_delay_sec"] = require_positive_finite_float(delay, "settle_delay_sec")
    return PreparedWriteCommand(
        _Category.UNIT_MISSION, tool, arguments, UnitMissionResultDTO, "executed",
        require_applied_true=True, upgrade_unit_short_code=entry.short_code if mission == "UPGRADE" else None,
    )


def _city_production(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """按生产类别保留项目标识和清队列开关，拒绝无落点字段。"""
    tool = "set_city_production"
    ensure_allowed_keys(params, frozenset({"city_id", "order_category", "item", "clear_queue"}), context=tool)
    reject_unused_command_fields(command, allow_actor=True)
    arguments = {
        "city_id": _own_city_id(state, command, params),
        "order_category": require_literal_str(params.get("order_category"), "order_category", _ORDERS),
        "item": require_non_entity_identifier(params.get("item"), "item"),
        "clear_queue": require_strict_bool(params.get("clear_queue", True), "clear_queue"),
    }
    return PreparedWriteCommand(_Category.CITY_PRODUCTION, tool, arguments, SetProductionResultDTO, "executed")


def _city_purchase(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """按购买品类选择原生参数与回执模型，避免信仰购地被当作金币购地。"""
    tool = "purchase_city_asset"
    ensure_allowed_keys(params, _TARGET_COORD_KEYS | {"city_id", "asset_kind", "item", "yield_type"}, context=tool)
    kind = require_literal_str(params.get("asset_kind"), "asset_kind", _ASSET_KINDS)
    yield_type = require_literal_str(params.get("yield_type", "GOLD"), "yield_type", _YIELD_TYPES)
    is_plot = kind == "PLOT"
    reject_unused_command_fields(command, allow_actor=True, allow_target=is_plot, allow_coords=is_plot)
    arguments: dict[str, Any] = {"city_id": _own_city_id(state, command, params), "asset_kind": kind, "yield_type": yield_type}
    model: type[BaseModel] = PurchaseItemResultDTO
    if is_plot:
        if params.get("item") is not None or yield_type != "GOLD":
            raise CommandPrecheckError("INVALID_PARAMS", "购地仅接受金币和地块坐标")
        arguments["target_x"], arguments["target_y"] = _required_target_coords(state, command, params)
        model = PurchasePlotResultDTO
    else:
        if any(params.get(key) is not None for key in _TARGET_COORD_KEYS):
            raise CommandPrecheckError("INVALID_PARAMS", "购买建筑或单位不接受地块坐标")
        arguments["item"] = require_non_entity_identifier(params.get("item"), "item")
    return PreparedWriteCommand(_Category.CITY_PURCHASE, tool, arguments, model, "purchased")


def _city_attack(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """为城市炮击保留己方城市、目标坐标及宣战开关。"""
    tool = "execute_city_attack"
    ensure_allowed_keys(params, _TARGET_COORD_KEYS | {"city_id", "allow_declare_war"}, context=tool)
    reject_unused_command_fields(command, allow_actor=True, allow_target=True, allow_coords=True)
    x, y = _required_target_coords(state, command, params)
    arguments = {
        "city_id": _own_city_id(state, command, params),
        "target_x": x,
        "target_y": y,
        "allow_declare_war": require_strict_bool(params.get("allow_declare_war", False), "allow_declare_war"),
    }
    return PreparedWriteCommand(_Category.CITY_CITIZENS_AND_STATUS, tool, arguments, CityAttackResultDTO, "executed")


def _city_status(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """核对既有城市状态动作，并声明回执还须报告已生效。"""
    tool = "manage_city_status"
    ensure_allowed_keys(params, frozenset({"city_id", "action"}), context=tool)
    reject_unused_command_fields(command, allow_actor=True)
    arguments = {
        "city_id": _own_city_id(state, command, params),
        "action": require_literal_str(params.get("action"), "action", _CITY_STATUS_ACTIONS),
    }
    return PreparedWriteCommand(
        _Category.CITY_CITIZENS_AND_STATUS, tool, arguments, ManageCityStatusResultDTO, "executed",
        require_applied_true=True,
    )


def _reject_other_operation_fields(
    params: Mapping[str, Any], fields: frozenset[str], active_fields: frozenset[str],
) -> None:
    """拒绝当前操作用不到的显式值，同时接受可选槽的空占位。"""
    if any(params.get(field) is not None for field in fields - active_fields):
        raise CommandPrecheckError("INVALID_PARAMS", "当前操作收到其他操作专用的参数")


def _toggle_plot_args(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> dict[str, int]:
    """给切换工作地块选择唯一来源，同时将顶层目标坐标改名为 x 和 y。"""
    index = params.get("plot_index")
    coords = resolve_merged_coords(state, command, params, x_key="x", y_key="y", allow_target_ref_coord=True)
    if (index is None) == (coords is None):
        raise CommandPrecheckError("INVALID_PARAMS", "plot_index 与地块坐标必须二选一")
    if coords is not None:
        return {"x": coords[0], "y": coords[1]}
    return {"plot_index": require_non_negative_int(index, "plot_index")}


_CITIZEN_FIELD_CHECKS: Mapping[str, tuple[str, Callable[[Any, str], Any]]] = MappingProxyType({
    "ADD_SPECIALIST": ("building", require_building_identifier),
    "REMOVE_SPECIALIST": ("building", require_building_identifier),
    "SET_FOCUS": ("focus_type", require_non_entity_identifier),
    "SET_AVOID_GROWTH": ("avoid_growth", require_strict_bool),
    "SET_MANUAL_SPECIALISTS": ("enabled", require_strict_bool),
})


def _city_citizens(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """按市民操作核对落点字段，拒绝跨操作混传。"""
    tool = "manage_city_citizens"
    ensure_allowed_keys(params, _CITY_CITIZEN_KEYS | {"city_id", "operation"}, context=tool)
    operation = require_literal_str(params.get("operation"), "operation", _CITIZEN_OPERATIONS)
    is_toggle = operation == "TOGGLE_PLOT"
    reject_unused_command_fields(command, allow_actor=True, allow_target=is_toggle, allow_coords=is_toggle)
    arguments: dict[str, Any] = {"city_id": _own_city_id(state, command, params), "operation": operation}
    if is_toggle:
        _reject_other_operation_fields(params, _CITY_CITIZEN_KEYS, frozenset({"plot_index", "x", "y"}))
        arguments.update(_toggle_plot_args(state, command, params))
    else:
        field_check = _CITIZEN_FIELD_CHECKS.get(operation)
        active = frozenset() if field_check is None else frozenset({field_check[0]})
        _reject_other_operation_fields(params, _CITY_CITIZEN_KEYS, active)
        if field_check is not None:
            name, validate = field_check
            arguments[name] = validate(params.get(name), name)
    return PreparedWriteCommand(
        _Category.CITY_CITIZENS_AND_STATUS, tool, arguments, ManageCityCitizensResultDTO, "executed",
        require_applied_true=True,
    )


def _city_queue(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """按卖建筑或队列操作选择唯一专用参数，防止执行错误分支。"""
    tool = "manage_city_queue_and_buildings"
    ensure_allowed_keys(params, _CITY_QUEUE_KEYS | {"city_id", "operation"}, context=tool)
    reject_unused_command_fields(command, allow_actor=True)
    operation = require_literal_str(params.get("operation"), "operation", _QUEUE_OPERATIONS)
    if operation == "SELL_BUILDING":
        name, validate = "building", require_building_identifier
    else:
        name, validate = "queue_index", require_non_negative_int
    _reject_other_operation_fields(params, _CITY_QUEUE_KEYS, frozenset({name}))
    arguments = {"city_id": _own_city_id(state, command, params), "operation": operation, name: validate(params.get(name), name)}
    return PreparedWriteCommand(
        _Category.CITY_CITIZENS_AND_STATUS, tool, arguments, ManageCityQueueBuildingResultDTO, "executed",
        require_applied_true=True,
    )


def _city_capture(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """允许 M2 从待决占城弹窗定位城市，显式引用仍须经过己方视野核验。"""
    tool = "resolve_city_capture"
    ensure_allowed_keys(params, frozenset({"city_id", "decision"}), context=tool)
    reject_unused_command_fields(command, allow_actor=True)
    arguments: dict[str, Any] = {
        "decision": require_literal_str(params.get("decision"), "decision", _CAPTURE_DECISIONS),
    }
    city = resolve_merged_our_city(state, command, params, ref_slot="actor", required=False)
    if city is not None:
        arguments["city_id"] = city[1]
    return PreparedWriteCommand(
        _Category.CITY_CAPTURE_RESOLVE, tool, arguments, ResolveCityCaptureResultDTO, "executed",
        require_applied_true=True,
    )


def _research(_state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """仅校验科技标识，科研选择可独立于实体视野执行。"""
    tool = "set_research_tech"
    ensure_allowed_keys(params, frozenset({"tech"}), context=tool)
    reject_unused_command_fields(command)
    arguments = {"tech": require_non_entity_identifier(params.get("tech"), "tech")}
    return PreparedWriteCommand(_Category.TECH_AND_POLICY, tool, arguments, SetResearchResultDTO, "executed")


def _policy(_state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """核对政策或分支标识，按 M2 默认值处理省略的目标类别。"""
    tool = "adopt_policy"
    ensure_allowed_keys(params, frozenset({"target", "target_category"}), context=tool)
    reject_unused_command_fields(command)
    arguments = {
        "target": require_non_entity_identifier(params.get("target"), "target"),
        "target_category": require_literal_str(params.get("target_category", "POLICY"), "target_category", _POLICY_CATEGORIES),
    }
    return PreparedWriteCommand(_Category.TECH_AND_POLICY, tool, arguments, AdoptPolicyResultDTO, "adopted")


CORE_WRITE_ROUTES: Mapping[str, WriteRouteSpec] = MappingProxyType({
    spec.tool_name: spec
    for spec in (
        WriteRouteSpec(_Category.UNIT_STEP, "execute_unit_step", _unit_step),
        WriteRouteSpec(_Category.UNIT_PROMOTE, "promote_unit", _unit_promote),
        WriteRouteSpec(_Category.UNIT_MISSION, "execute_unit_mission", _unit_mission),
        WriteRouteSpec(_Category.CITY_PRODUCTION, "set_city_production", _city_production),
        WriteRouteSpec(_Category.CITY_PURCHASE, "purchase_city_asset", _city_purchase),
        WriteRouteSpec(_Category.CITY_CITIZENS_AND_STATUS, "execute_city_attack", _city_attack),
        WriteRouteSpec(_Category.CITY_CITIZENS_AND_STATUS, "manage_city_status", _city_status),
        WriteRouteSpec(_Category.CITY_CITIZENS_AND_STATUS, "manage_city_citizens", _city_citizens),
        WriteRouteSpec(_Category.CITY_CITIZENS_AND_STATUS, "manage_city_queue_and_buildings", _city_queue),
        WriteRouteSpec(_Category.CITY_CAPTURE_RESOLVE, "resolve_city_capture", _city_capture),
        WriteRouteSpec(_Category.TECH_AND_POLICY, "set_research_tech", _research),
        WriteRouteSpec(_Category.TECH_AND_POLICY, "adopt_policy", _policy),
    )
})

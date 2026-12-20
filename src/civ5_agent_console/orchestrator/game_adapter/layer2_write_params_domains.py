"""校验宗教、外交与世界系统写参数，并提供统一的离线分发入口。

依赖红线
禁止导入 `civ5_agent_console.{mcp_server,llm_gateway,cli_console}`、
`civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}`、
裸包 `mcp_server`、`llm_gateway`、`cli_console` 以及 `langgraph`、`textual`。
禁止动态导入、直接写入标准输出或直接依赖 `PIL`。
写通道禁止引入 `HighRiskGrantDTO`，禁止与授权记账或确认预览漂移比对耦合。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any, get_args

from pydantic import BaseModel, ValidationError

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.diplomacy import (
    CityStateActionResultDTO,
    CityStateActionTypeLiteral,
    DealEvaluateModeLiteral,
    DealItemTypeLiteral,
    DealSpecDTO,
    DiplomacyActionResultDTO,
    DiplomacyActionTypeLiteral,
    DiploPromptResponseActionLiteral,
    ProposeDealResultDTO,
    RespondDiploPromptResultDTO,
)
from civ5_agent_console.schemas.domestic import (
    ArchaeologyChoiceNameLiteral,
    ChooseArchaeologyResultDTO,
    ChooseGreatPersonResultDTO,
    ChooseIdeologyResultDTO,
    FoundOrEnhanceReligionResultDTO,
    FoundPantheonResultDTO,
    GreatPersonSourceLiteral,
    ReligionActionModeLiteral,
    SetFaithPurchasePrefResultDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum as Category,
    AtomicGameCommandDTO,
    ShortCodeEntityKindEnum as Kind,
)
from civ5_agent_console.schemas.world_systems import (
    EspionageOperationLiteral,
    GreatWorkOperationLiteral,
    ManageEspionageResultDTO,
    ManageGreatWorksResultDTO,
    ManageTradeUnitResultDTO,
    TradeUnitOperationLiteral,
    WorldCongressActionResultDTO,
    WorldCongressDirectionLiteral,
    WorldCongressOperationLiteral,
)

from .layer2_entities import native_id, player_id, resolve_target
from .layer2_state import AdapterState
from .layer2_write_faults import assert_no_embedded_confirm_token, ensure_pure_json_payload
from .layer2_write_params_core import (
    CORE_WRITE_ROUTES,
    CommandPrecheckError,
    PreparedWriteCommand,
    WriteRouteSpec,
    _require_nonblank_str,
    _resolve_visible,
    ensure_allowed_keys,
    precheck_raw_command_params,
    reject_unused_command_fields,
    require_building_identifier as require_identifier,
    require_literal_str,
    require_non_negative_int,
    require_positive_int,
    require_strict_bool,
    require_strict_int,
    resolve_merged_coords,
    resolve_merged_our_city,
    resolve_merged_our_unit,
)
from .short_codes import parse_entity_raw_id

_RELIGION_MODES = frozenset(get_args(ReligionActionModeLiteral))
_RELIGION_REQUIRED = {
    "FOUND": ("religion", "founder_belief", "follower_belief"),
    "ENHANCE": ("follower_belief", "enhancer_belief"),
    "REFORMATION": ("reformation_belief",),
}
_RELIGION_REQUIRED_KEYS = frozenset(key for keys in _RELIGION_REQUIRED.values() for key in keys)
_FAITH_TYPES = {
    "NONE": "NONE",
    "PROMPT": "NONE",
    "NO_AUTOMATIC_FAITH_PURCHASE": "NONE",
    "SAVE_PROPHET": "SAVE_PROPHET",
    "FAITH_PURCHASE_SAVE_PROPHET": "SAVE_PROPHET",
    "UNIT": "UNIT",
    "FAITH_PURCHASE_UNIT": "UNIT",
    "BUILDING": "BUILDING",
    "FAITH_PURCHASE_BUILDING": "BUILDING",
}
_DEAL_ITEM_TYPES = frozenset(get_args(DealItemTypeLiteral))
_DEAL_EVALUATE_MODES = frozenset(get_args(DealEvaluateModeLiteral))
_DIPLO_ACTIONS = frozenset(get_args(DiplomacyActionTypeLiteral))
_PROMPT_RESPONSES = frozenset(get_args(DiploPromptResponseActionLiteral))
_CITY_STATE_ACTIONS = frozenset(get_args(CityStateActionTypeLiteral))
_GP_SOURCES = frozenset(get_args(GreatPersonSourceLiteral))
_ARCHAEOLOGY_CHOICES = frozenset(get_args(ArchaeologyChoiceNameLiteral))
_TRADE_OPS = frozenset(get_args(TradeUnitOperationLiteral))
_ESPIONAGE_OPS = frozenset(get_args(EspionageOperationLiteral))
_CONGRESS_OPS = frozenset(get_args(WorldCongressOperationLiteral))
_CONGRESS_DIRECTIONS = frozenset(get_args(WorldCongressDirectionLiteral))
_GREAT_WORK_OPS = frozenset(get_args(GreatWorkOperationLiteral))

_DEAL_ALIASES = {
    "type": ("item_type",),
    "amount": ("gold", "gpt", "gold_per_turn"),
    "resource": ("resource_type", "resource_id"),
    "x": ("city_x",),
    "y": ("city_y",),
}
_DEAL_ITEM_KEYS = frozenset({
    *_DEAL_ALIASES, *(alias for aliases in _DEAL_ALIASES.values() for alias in aliases),
    "duration", "city_id", "third_party_player_id", "third_party_team",
})
_CITY_STATE_FIELDS = {
    "GIFT_GOLD": frozenset({"gold_amount"}),
    "GIFT_UNIT": frozenset({"unit_id"}),
    "GIFT_TILE_IMPROVEMENT": frozenset({"plot_x", "plot_y"}),
    "TOGGLE_UNIT_SPAWNING": frozenset({"disable"}),
}
_ESPIONAGE_FIELDS = {
    "MOVE_SPY": frozenset({"agent_index", "target_player_id", "target_city_id", "as_diplomat"}),
    "STAGE_COUP": frozenset({"agent_index"}),
    "STEAL_TECH": frozenset({"tech", "target_player_id"}),
    "SHARE_INTRIGUE": frozenset({"target_player_id", "plotter_player_id", "intrigue_type"}),
}
_CONGRESS_FIELDS = {
    "PROPOSE_ENACT": frozenset({"resolution_type", "choice"}),
    "PROPOSE_REPEAL": frozenset({"resolution_id"}),
    "DIPLO_VOTE": frozenset({"target_player_id"}),
    "VOTE": frozenset({"abstain", "allocations", "resolution_id", "votes", "direction", "choice"}),
}
_GREAT_WORK_FIELDS = {
    "MOVE": frozenset({"from_city_id", "from_building", "from_slot", "to_city_id", "to_building", "to_slot"}),
    "SET_SWAPPABLE": frozenset({"work_class", "work_index"}),
    "SWAP": frozenset({"partner_player_id", "your_work_index", "their_work_index"}),
}


def _enum(value: Any, name: str, allowed: frozenset[str]) -> str:
    """沿用 M2 的大写规则，同时拒绝空值与非原生字符串。"""
    return require_literal_str(_require_nonblank_str(value, name).upper(), name, allowed)


def _optional(
    destination: dict[str, Any], source: Mapping[str, Any], key: str,
    validate: Callable[[Any, str], Any],
) -> None:
    """验证有值的可选参数，避免把冗余空值传给 M2。"""
    value = source.get(key)
    if value is not None:
        destination[key] = validate(value, key)


def _reject_branch_fields(params: Mapping[str, Any], fields: frozenset[str]) -> None:
    """拒绝其他分支的实参，保留可空字段的显式占位语义。"""
    if any(params.get(key) is not None for key in fields):
        raise CommandPrecheckError("INVALID_PARAMS", "当前操作分支含有不适用的参数")


def _operation(
    command: AtomicGameCommandDTO, params: Mapping[str, Any],
    fields: Mapping[str, frozenset[str]], *, key: str = "operation",
) -> str:
    """先校验所有已声明键，再按选定分支筛去没有落点的值。"""
    all_fields = frozenset().union(*fields.values())
    ensure_allowed_keys(params, all_fields | {key}, context=command.mcp_tool_name)
    operation = _enum(params.get(key), key, frozenset(fields))
    _reject_branch_fields(params, all_fields - fields[operation])
    return operation


def _active_player(state: AdapterState) -> int:
    """取得当前视野中的活跃玩家，归属校验不可使用已失效回合。"""
    try:
        return native_id(state.require_cache().overview.active_player_id)
    except (ValueError, GameAdapterFaultError):
        raise CommandPrecheckError("INVALID_PARAMS", "需要有效的当前回合视野") from None


def _player(state: AdapterState, ref: Any, name: str, *, require_city_state_str: bool = False) -> int:
    """按 E1 解析原生编号或登记玩家短码，将无效引用映射为参数错误。"""
    if type(ref) not in (int, str):
        raise CommandPrecheckError("INVALID_PARAMS", f"{name} 必须为玩家编号或短码")
    try:
        if type(ref) is str and require_city_state_str:
            return resolve_target(state, ref, "PLAYER", required_kind=Kind.CITY_STATE)[1]
        return player_id(state, ref)
    except (ValueError, GameAdapterFaultError):
        raise CommandPrecheckError("INVALID_PARAMS", f"{name} 的玩家引用无效") from None


def resolve_merged_player(
    state: AdapterState, command: AtomicGameCommandDTO, params: Mapping[str, Any], *,
    param_key: str, allow_target_ref: bool = True, required: bool = True, require_city_state_str: bool = False,
) -> int | None:
    """合并单玩家槽的两个来源，并为多义槽拒绝顶层引用。"""
    if not allow_target_ref and command.target_ref is not None:
        raise CommandPrecheckError("INVALID_PARAMS", "此操作不接受 target_ref")
    refs = (command.target_ref, params.get(param_key))
    ids = [
        _player(state, ref, param_key, require_city_state_str=require_city_state_str)
        for ref in refs if ref is not None
    ]
    if not ids:
        if required:
            raise CommandPrecheckError("INVALID_PARAMS", f"缺少 {param_key}")
        return None
    if len(ids) == 2 and ids[0] != ids[1]:
        raise CommandPrecheckError("INVALID_PARAMS", f"{param_key} 的玩家来源冲突")
    return ids[0]


def _reject_nested_token(payload: Any) -> None:
    """为直接调用嵌套规范化助手的入口提供相同令牌防护。"""
    try:
        ensure_pure_json_payload(payload)
    except ValueError:
        raise CommandPrecheckError("INVALID_PARAMS", "命令参数必须为纯 JSON") from None
    try:
        assert_no_embedded_confirm_token({"value": payload})
    except ValueError:
        raise CommandPrecheckError("EMBEDDED_CONFIRM_TOKEN_FORBIDDEN", "命令参数不得外带确认令牌") from None


def _read_deal_aliases(raw: dict[str, Any]) -> dict[str, Any]:
    """按 M2 契约将空值视为缺失，并在 DTO 转换前拦截非空别名冲突。"""
    item = dict(raw)
    for key, aliases in _DEAL_ALIASES.items():
        values = [raw[name] for name in (key, *aliases) if raw.get(name) is not None]
        if values:
            first = values[0]
            if any(type(value) is not type(first) or value != first for value in values[1:]):
                raise CommandPrecheckError("INVALID_PARAMS", "交易条目包含冲突别名")
            item[key] = first
        for alias in aliases:
            item.pop(alias, None)
    return item


def _deal_city(
    state: AdapterState, ref: Any, *, from_us: bool, target_player_id: int | None,
) -> tuple[int, tuple[int | None, int | None]]:
    """以交易方向限定城市所有者，并排除目前处于迷雾中的城市。"""
    owner = _active_player(state) if from_us else target_player_id
    if owner is None:
        raise CommandPrecheckError("INVALID_PARAMS", "对方城市交易项需要明确交易对象")
    kind = Kind.OUR_CITY if from_us else Kind.ENEMY_CITY
    entry, raw_id = _resolve_visible(state, ref, "CITY", required_kind=kind, owner_id=owner)
    cache = state.require_cache()
    coords = entry.x, entry.y
    # 短码索引也保留已探明的迷雾城市，交易需核对同回合的可见观察。
    if not any(
        obs.key.kind is kind and obs.key.owner_player_id == owner and obs.key.raw_id == raw_id
        and (obs.x, obs.y) == coords and obs.visibility == "VISIBLE"
        for obs in cache.observations
    ):
        raise CommandPrecheckError("INVALID_PARAMS", "交易城市必须处于当前视野内")
    return raw_id, coords


def _normalize_deal_item(
    state: AdapterState, raw: Any, *, from_us: bool, target_player_id: int | None,
) -> dict[str, Any]:
    """在交易 DTO 复验之前核对原生类型，并解析双方城市与第三方玩家。"""
    if type(raw) is not dict:
        raise CommandPrecheckError("INVALID_PARAMS", "交易条目必须为原生字典")
    ensure_allowed_keys(raw, _DEAL_ITEM_KEYS, context="交易条目")
    item = _read_deal_aliases(raw)
    result: dict[str, Any] = {"type": _enum(item.get("type"), "type", _DEAL_ITEM_TYPES)}
    for key in ("amount", "x", "y"):
        _optional(result, item, key, require_strict_int)
    _optional(result, item, "duration", require_positive_int)
    _optional(result, item, "resource", require_identifier)
    _optional(result, item, "third_party_team", require_non_negative_int)
    if item.get("city_id") is not None:
        raw_id, coords = _deal_city(state, item["city_id"], from_us=from_us, target_player_id=target_player_id)
        result["city_id"] = raw_id
        if any(key in result for key in ("x", "y")) and (result.get("x"), result.get("y")) != coords:
            raise CommandPrecheckError("INVALID_PARAMS", "交易城市编号与坐标不一致")
    if item.get("third_party_player_id") is not None:
        result["third_party_player_id"] = _player(state, item["third_party_player_id"], "third_party_player_id")
    return result


def normalize_deal_spec(
    state: AdapterState, raw_spec: Any, *, param_name: str, target_player_id: int | None,
    allow_empty: bool = False, require_from_them: bool = False,
) -> dict[str, Any]:
    """规范化交易双方的条目，复验 M2 交易契约后输出纯 JSON。"""
    if type(raw_spec) is not dict:
        raise CommandPrecheckError("INVALID_PARAMS", f"{param_name} 必须为原生字典")
    _reject_nested_token(raw_spec)
    ensure_allowed_keys(raw_spec, frozenset({"from_us", "from_them"}), context=param_name)
    normalized = {}
    for side in ("from_us", "from_them"):
        items = raw_spec.get(side, [])
        if type(items) is not list:
            raise CommandPrecheckError("INVALID_PARAMS", f"{param_name}.{side} 必须为原生列表")
        normalized[side] = [
            _normalize_deal_item(state, item, from_us=side == "from_us", target_player_id=target_player_id)
            for item in items
        ]
    if require_from_them and not normalized["from_them"]:
        raise CommandPrecheckError("INVALID_PARAMS", f"{param_name} 必须包含对方条目")
    if not allow_empty and not any(normalized.values()):
        raise CommandPrecheckError("INVALID_PARAMS", f"{param_name} 不得为空")
    try:
        return DealSpecDTO.model_validate(normalized).model_dump(mode="json", exclude_none=True)
    except ValidationError:
        raise CommandPrecheckError("INVALID_PARAMS", f"{param_name} 含有无效交易条目") from None


def _nonzero_votes(value: Any, name: str) -> int:
    """保留负票的原生含义，同时拒绝零票与隐式类型转换。"""
    votes = require_strict_int(value, name)
    if votes == 0:
        raise CommandPrecheckError("INVALID_PARAMS", f"{name} 不得为 0")
    return votes


def normalize_vote_allocations(raw_allocations: Any) -> list[dict[str, Any]]:
    """逐条规范化议会分票，补齐 M2 的方向及选项默认值。"""
    if type(raw_allocations) is not list or not raw_allocations:
        raise CommandPrecheckError("INVALID_PARAMS", "allocations 必须为非空原生列表")
    _reject_nested_token(raw_allocations)
    result = []
    for allocation in raw_allocations:
        if type(allocation) is not dict:
            raise CommandPrecheckError("INVALID_PARAMS", "投票分配必须为原生字典")
        ensure_allowed_keys(
            allocation, frozenset({"direction", "resolution_id", "votes", "choice"}), context="投票分配",
        )
        result.append({
            "direction": _enum(allocation.get("direction", "ENACT"), "direction", _CONGRESS_DIRECTIONS),
            "resolution_id": require_non_negative_int(allocation.get("resolution_id"), "resolution_id"),
            "votes": _nonzero_votes(allocation.get("votes"), "votes"),
            "choice": require_strict_int(allocation.get("choice", -1), "choice"),
        })
    return result


def _applied(
    command: AtomicGameCommandDTO, arguments: dict[str, Any], model: type[BaseModel],
) -> PreparedWriteCommand:
    """登记后半域的统一 applied 回执字段与具体结果 DTO。"""
    return PreparedWriteCommand(Category(command.category), command.mcp_tool_name, arguments, model, "applied")


def _pantheon(_state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """仅接受原生信条标识，创立万神殿无需查询当前视野。"""
    ensure_allowed_keys(params, frozenset({"belief"}), context=command.mcp_tool_name)
    reject_unused_command_fields(command)
    return _applied(command, {"belief": require_identifier(params.get("belief"), "belief")}, FoundPantheonResultDTO)


def _religion(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """按宗教阶段核对信条，并汇合己方城市与坐标来源。"""
    optional_beliefs = ("pantheon_belief", "bonus_belief")
    ensure_allowed_keys(params, _RELIGION_REQUIRED_KEYS | {
        "mode", "custom_name", "city_x", "city_y", *optional_beliefs,
    }, context=command.mcp_tool_name)
    reject_unused_command_fields(command, allow_target=True, allow_coords=True)
    mode = _enum(params.get("mode"), "mode", _RELIGION_MODES)
    required = _RELIGION_REQUIRED[mode]
    _reject_branch_fields(params, _RELIGION_REQUIRED_KEYS.difference(required))
    arguments: dict[str, Any] = {"mode": mode}
    for key in required:
        arguments[key] = require_identifier(params.get(key), key)
    for key in optional_beliefs:
        _optional(arguments, params, key, require_identifier)
    _optional(arguments, params, "custom_name", _require_nonblank_str)
    if command.target_ref is not None:
        resolve_merged_our_city(state, command, {}, ref_slot="target")
    coords = resolve_merged_coords(
        state, command, params, x_key="city_x", y_key="city_y", allow_target_ref_coord=True,
        target_ref_kind="CITY", target_ref_required_kind=Kind.OUR_CITY,
    )
    if coords is not None:
        arguments["city_x"], arguments["city_y"] = coords
    return _applied(command, arguments, FoundOrEnhanceReligionResultDTO)


def _faith_purchase(_state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """把自动信仰购买别名归一，并按类别核对购买项目。"""
    ensure_allowed_keys(params, frozenset({"purchase_type", "item"}), context=command.mcp_tool_name)
    reject_unused_command_fields(command)
    raw_type = _require_nonblank_str(params.get("purchase_type"), "purchase_type").upper()
    purchase_type = _FAITH_TYPES.get(raw_type)
    if purchase_type is None:
        raise CommandPrecheckError("INVALID_PARAMS", "purchase_type 不受支持")
    arguments: dict[str, Any] = {"purchase_type": purchase_type}
    if purchase_type in {"UNIT", "BUILDING"}:
        arguments["item"] = require_identifier(params.get("item"), "item")
    else:
        _reject_branch_fields(params, frozenset({"item"}))
    return _applied(command, arguments, SetFaithPurchasePrefResultDTO)


def _ideology(_state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """首次选择须指定意识形态，革命可由 M2 采用原生目标。"""
    ensure_allowed_keys(params, frozenset({"is_revolution", "ideology"}), context=command.mcp_tool_name)
    reject_unused_command_fields(command)
    revolution = require_strict_bool(params.get("is_revolution", False), "is_revolution")
    arguments: dict[str, Any] = {"is_revolution": revolution}
    if not revolution or params.get("ideology") is not None:
        arguments["ideology"] = require_identifier(params.get("ideology"), "ideology")
    return _applied(command, arguments, ChooseIdeologyResultDTO)


def _great_person(_state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """保留伟人单位标识，并校验可选的伟人来源。"""
    ensure_allowed_keys(params, frozenset({"unit_type", "source_kind"}), context=command.mcp_tool_name)
    reject_unused_command_fields(command)
    arguments = {"unit_type": require_identifier(params.get("unit_type"), "unit_type")}
    if params.get("source_kind") is not None:
        arguments["source_kind"] = _enum(params["source_kind"], "source_kind", _GP_SOURCES)
    return _applied(command, arguments, ChooseGreatPersonResultDTO)


def _archaeology(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """允许直接回填考古选择，指定单位或地块时才核对实体与坐标。"""
    ensure_allowed_keys(params, frozenset({"choice", "unit_id", "plot_x", "plot_y"}), context=command.mcp_tool_name)
    reject_unused_command_fields(command, allow_actor=True, allow_target=True, allow_coords=True)
    choice = params.get("choice")
    if type(choice) is int:
        if not 1 <= choice <= 5:
            raise CommandPrecheckError("INVALID_PARAMS", "考古 choice 必须在 1 到 5 之间")
    else:
        choice = _enum(choice, "choice", _ARCHAEOLOGY_CHOICES)
    arguments: dict[str, Any] = {"choice": choice}
    unit = resolve_merged_our_unit(state, command, params, required=False)
    if unit is not None:
        arguments["unit_id"] = unit[1]
    coords = resolve_merged_coords(state, command, params, x_key="plot_x", y_key="plot_y", allow_target_ref_coord=True)
    if coords is not None:
        arguments["plot_x"], arguments["plot_y"] = coords
    return _applied(command, arguments, ChooseArchaeologyResultDTO)


def _propose_deal(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """只构建正式成交请求，并仅在议和分支允许空报价。"""
    ensure_allowed_keys(params, frozenset({
        "target_player_id", "deal_spec", "evaluate_only", "evaluate_mode", "is_peace_negotiation", "close_after",
    }), context=command.mcp_tool_name)
    reject_unused_command_fields(command, allow_target=True)
    if require_strict_bool(params.get("evaluate_only", False), "evaluate_only"):
        raise CommandPrecheckError("INVALID_PARAMS", "写入通道不接受 evaluate_only=True")
    peace = require_strict_bool(params.get("is_peace_negotiation", False), "is_peace_negotiation")
    target = resolve_merged_player(state, command, params, param_key="target_player_id")
    arguments = {
        "target_player_id": target,
        "deal_spec": normalize_deal_spec(
            state, params.get("deal_spec"), param_name="deal_spec", target_player_id=target, allow_empty=peace,
        ),
        "evaluate_only": False,
        "is_peace_negotiation": peace,
        "close_after": require_strict_bool(params.get("close_after", True), "close_after"),
    }
    if params.get("evaluate_mode") is not None:
        arguments["evaluate_mode"] = _enum(params["evaluate_mode"], "evaluate_mode", _DEAL_EVALUATE_MODES)
    return _applied(command, arguments, ProposeDealResultDTO)


def _diplo_extra(state: AdapterState, raw: Any, action: str, target: int | None) -> dict[str, Any]:
    """规范化外交附参，确保索贡条目和共战对象满足各自的必填条件。"""
    if raw is None:
        raw = {}
    if type(raw) is not dict:
        raise CommandPrecheckError("INVALID_PARAMS", "extra_params 必须为原生字典")
    ensure_allowed_keys(raw, frozenset({
        "deal_spec", "third_party_player_id", "plotter_id", "intrigue_type", "close_after",
    }), context="extra_params")
    extra: dict[str, Any] = {}
    if action == "DEMAND" or raw.get("deal_spec") is not None:
        extra["deal_spec"] = normalize_deal_spec(
            state, raw.get("deal_spec"), param_name="extra_params.deal_spec",
            target_player_id=target, require_from_them=action == "DEMAND",
        )
    if action == "COOP_WAR_OFFER" or raw.get("third_party_player_id") is not None:
        third_party = _player(state, raw.get("third_party_player_id"), "third_party_player_id")
        if action == "COOP_WAR_OFFER" and third_party == target:
            raise CommandPrecheckError("INVALID_PARAMS", "共战对象不得等于外交目标玩家")
        extra["third_party_player_id"] = third_party
    if raw.get("plotter_id") is not None:
        extra["plotter_id"] = _player(state, raw["plotter_id"], "plotter_id")
    _optional(extra, raw, "intrigue_type", require_non_negative_int)
    _optional(extra, raw, "close_after", require_strict_bool)
    return extra


def _diplo_action(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """解析外交对象及动作，再提交经过封闭校验的附参。"""
    ensure_allowed_keys(params, frozenset({"target_player_id", "action_type", "extra_params"}), context=command.mcp_tool_name)
    reject_unused_command_fields(command, allow_target=True)
    target = resolve_merged_player(state, command, params, param_key="target_player_id")
    action = _enum(params.get("action_type"), "action_type", _DIPLO_ACTIONS)
    arguments: dict[str, Any] = {"target_player_id": target, "action_type": action}
    extra = _diplo_extra(state, params.get("extra_params"), action, target)
    if extra:
        arguments["extra_params"] = extra
    return _applied(command, arguments, DiplomacyActionResultDTO)


def _diplo_prompt(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """允许原生参数在弹窗期直通，遇到实体引用时才访问可见索引。"""
    ensure_allowed_keys(params, frozenset({
        "response_action", "counter_deal_spec", "response_index", "target_player_id", "event_name", "data2", "leave_after",
    }), context=command.mcp_tool_name)
    reject_unused_command_fields(command, allow_target=True)
    action = _enum(params.get("response_action"), "response_action", _PROMPT_RESPONSES)
    target = resolve_merged_player(state, command, params, param_key="target_player_id", required=False)
    arguments: dict[str, Any] = {"response_action": action}
    if target is not None:
        arguments["target_player_id"] = target
    _optional(arguments, params, "response_index", require_positive_int)
    _optional(arguments, params, "event_name", _require_nonblank_str)
    _optional(arguments, params, "data2", require_strict_int)
    _optional(arguments, params, "leave_after", require_strict_bool)
    if action == "COUNTER_DEAL" or params.get("counter_deal_spec") is not None:
        arguments["counter_deal_spec"] = normalize_deal_spec(
            state, params.get("counter_deal_spec"), param_name="counter_deal_spec", target_player_id=target,
        )
    return _applied(command, arguments, RespondDiploPromptResultDTO)


def _city_state(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """城邦始终使用玩家槽，赠兵和资助改良各自启用对应的顶层槽。"""
    fields = {action: _CITY_STATE_FIELDS.get(action, frozenset()) | {"minor_player_id"} for action in _CITY_STATE_ACTIONS}
    action = _operation(command, params, fields, key="action_type")
    reject_unused_command_fields(
        command, allow_target=True, allow_actor=action == "GIFT_UNIT",
        allow_coords=action == "GIFT_TILE_IMPROVEMENT",
    )
    target = resolve_merged_player(state, command, params, param_key="minor_player_id", require_city_state_str=True)
    arguments: dict[str, Any] = {"minor_player_id": target, "action_type": action}
    if action == "GIFT_GOLD":
        arguments["gold_amount"] = require_positive_int(params.get("gold_amount"), "gold_amount")
    elif action == "GIFT_UNIT":
        unit = resolve_merged_our_unit(state, command, params)
        assert unit is not None
        arguments["unit_id"] = unit[1]
    elif action == "GIFT_TILE_IMPROVEMENT":
        coords = resolve_merged_coords(state, command, params, x_key="plot_x", y_key="plot_y", required=True)
        assert coords is not None
        arguments["plot_x"], arguments["plot_y"] = coords
    else:
        _optional(arguments, params, "disable", require_strict_bool)
    return _applied(command, arguments, CityStateActionResultDTO)


def _trade_unit(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """匹配商路目的地或己方母城，两路各自处理目标引用及参数。"""
    ensure_allowed_keys(params, frozenset({
        "unit_id", "operation", "target_city_id", "target_x", "target_y", "trade_connection_type",
    }), context=command.mcp_tool_name)
    reject_unused_command_fields(command, allow_actor=True, allow_target=True, allow_coords=True)
    operation = _enum(params.get("operation"), "operation", _TRADE_OPS)
    unit = resolve_merged_our_unit(state, command, params)
    assert unit is not None
    arguments: dict[str, Any] = {"unit_id": unit[1], "operation": operation}
    if operation == "ESTABLISH_ROUTE":
        _reject_branch_fields(params, frozenset({"target_city_id"}))
        coords = resolve_merged_coords(state, command, params, allow_target_ref_coord=True, required=True)
        _optional(arguments, params, "trade_connection_type", require_identifier)
    else:
        _reject_branch_fields(params, frozenset({"trade_connection_type"}))
        city = resolve_merged_our_city(state, command, params, ref_slot="target", param_key="target_city_id", required=False)
        coords = resolve_merged_coords(state, command, params, required=city is None)
        if city is not None:
            entry, arguments["target_city_id"] = city
            if coords is not None and coords != (entry.x, entry.y):
                raise CommandPrecheckError("INVALID_PARAMS", "母城编号与目标坐标不一致")
    if coords is not None:
        arguments["target_x"], arguments["target_y"] = coords
    return _applied(command, arguments, ManageTradeUnitResultDTO)


def _spy_city(state: AdapterState, ref: Any, target: int) -> int:
    """校验驻地归属，给合并登记的城邦保留原生城市编号入口。"""
    active = _active_player(state)
    if target == active:
        return _resolve_visible(state, ref, "CITY", required_kind=Kind.OUR_CITY, owner_id=target)[1]
    player_entry = state.resolve_entity(target, "PLAYER")
    if type(ref) is int and player_entry is not None and player_entry.entity_kind is Kind.CITY_STATE:
        city_id = require_non_negative_int(ref, "target_city_id")
        # 玩家各自分配城市编号，逐个检查已登记条目可发现同号歧义。
        for entry in state.resolver.list_active_entries():
            if entry.entity_kind in (Kind.OUR_CITY, Kind.ENEMY_CITY) and entry.owner_player_id != target:
                if parse_entity_raw_id(entry) == city_id:
                    raise CommandPrecheckError("INVALID_PARAMS", "原生城邦城市编号与已登记城市冲突")
        return native_id(city_id)
    return _resolve_visible(state, ref, "CITY", required_kind=Kind.ENEMY_CITY, owner_id=target)[1]


def _spy_destination(state: AdapterState, params: Mapping[str, Any]) -> tuple[int, int]:
    """将回藏身处的两个哨兵视为一组，其余目标必须明确匹配城市归属。"""
    player_ref = params.get("target_player_id")
    city_ref = params.get("target_city_id")
    recall_player = type(player_ref) is int and player_ref == -1
    recall_city = type(city_ref) is int and city_ref == -1
    if (player_ref is None and city_ref is None) or (recall_player and recall_city):
        return -1, -1
    if player_ref is None or city_ref is None or recall_player or recall_city:
        raise CommandPrecheckError("INVALID_PARAMS", "调动间谍必须同时指定玩家与城市")
    target = _player(state, player_ref, "target_player_id")
    return target, _spy_city(state, city_ref, target)


def _espionage(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """依操作拆分间谍字段，仅偷取科技可将顶层引用映射为玩家。"""
    operation = _operation(command, params, _ESPIONAGE_FIELDS)
    reject_unused_command_fields(command, allow_target=operation == "STEAL_TECH")
    arguments: dict[str, Any] = {"operation": operation}
    if operation in {"MOVE_SPY", "STAGE_COUP"}:
        arguments["agent_index"] = require_non_negative_int(params.get("agent_index"), "agent_index")
    if operation == "MOVE_SPY":
        arguments["target_player_id"], arguments["target_city_id"] = _spy_destination(state, params)
        arguments["as_diplomat"] = require_strict_bool(params.get("as_diplomat", False), "as_diplomat")
    elif operation == "STEAL_TECH":
        arguments["tech"] = require_identifier(params.get("tech"), "tech")
        target = resolve_merged_player(state, command, params, param_key="target_player_id", required=False)
        if target is not None:
            arguments["target_player_id"] = target
    elif operation == "SHARE_INTRIGUE":
        arguments["target_player_id"] = resolve_merged_player(
            state, command, params, param_key="target_player_id", allow_target_ref=False,
        )
        if params.get("plotter_player_id") is not None:
            arguments["plotter_player_id"] = _player(state, params["plotter_player_id"], "plotter_player_id")
        _optional(arguments, params, "intrigue_type", require_strict_int)
    return _applied(command, arguments, ManageEspionageResultDTO)


def _vote_arguments(params: Mapping[str, Any]) -> dict[str, Any]:
    """区分弃权、分票及单条投票，拒绝 M2 会因分支优先级而忽略的实参。"""
    single_fields = frozenset({"resolution_id", "direction", "choice"})
    if require_strict_bool(params.get("abstain", False), "abstain"):
        _reject_branch_fields(params, single_fields | {"allocations"})
        arguments: dict[str, Any] = {"abstain": True}
        _optional(arguments, params, "votes", require_positive_int)
        return arguments
    if params.get("allocations") is not None:
        _reject_branch_fields(params, single_fields | {"votes"})
        return {"allocations": normalize_vote_allocations(params["allocations"])}
    arguments = {
        "resolution_id": require_non_negative_int(params.get("resolution_id"), "resolution_id"),
        "votes": _nonzero_votes(params.get("votes"), "votes"),
    }
    if params.get("direction") is not None:
        arguments["direction"] = _enum(params["direction"], "direction", _CONGRESS_DIRECTIONS)
    _optional(arguments, params, "choice", require_strict_int)
    return arguments


def _world_congress(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """核对四类议会操作，仅外交投票接受玩家目标引用。"""
    operation = _operation(command, params, _CONGRESS_FIELDS)
    reject_unused_command_fields(command, allow_target=operation == "DIPLO_VOTE")
    arguments: dict[str, Any] = {"operation": operation}
    if operation == "PROPOSE_ENACT":
        arguments["resolution_type"] = require_identifier(params.get("resolution_type"), "resolution_type")
        _optional(arguments, params, "choice", require_strict_int)
    elif operation == "PROPOSE_REPEAL":
        arguments["resolution_id"] = require_non_negative_int(params.get("resolution_id"), "resolution_id")
    elif operation == "DIPLO_VOTE":
        arguments["target_player_id"] = resolve_merged_player(state, command, params, param_key="target_player_id")
    else:
        arguments.update(_vote_arguments(params))
    return _applied(command, arguments, WorldCongressActionResultDTO)


def _move_work(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> dict[str, Any]:
    """同时检查移动两端的己方城市、建筑标识与槽位。"""
    arguments: dict[str, Any] = {}
    for prefix, ref_slot in (("from", "actor"), ("to", "target")):
        city_key = f"{prefix}_city_id"
        building_key = f"{prefix}_building"
        slot_key = f"{prefix}_slot"
        city = resolve_merged_our_city(state, command, params, ref_slot=ref_slot, param_key=city_key)
        assert city is not None
        arguments[city_key] = city[1]
        arguments[building_key] = require_identifier(params.get(building_key), building_key)
        arguments[slot_key] = require_non_negative_int(params.get(slot_key), slot_key)
    return arguments


def _great_works(state: AdapterState, command: AtomicGameCommandDTO, params: dict[str, Any]) -> PreparedWriteCommand:
    """区分城内移动、挂牌与跨国交换，限定取消挂牌哨兵的使用范围。"""
    operation = _operation(command, params, _GREAT_WORK_FIELDS)
    reject_unused_command_fields(command, allow_actor=operation == "MOVE", allow_target=operation in {"MOVE", "SWAP"})
    arguments: dict[str, Any] = {"operation": operation}
    if operation == "MOVE":
        arguments.update(_move_work(state, command, params))
    elif operation == "SET_SWAPPABLE":
        index = require_strict_int(params.get("work_index"), "work_index")
        if index < -1:
            raise CommandPrecheckError("INVALID_PARAMS", "work_index 必须大于等于 -1")
        arguments["work_class"] = require_identifier(params.get("work_class"), "work_class")
        arguments["work_index"] = index
    else:
        arguments["partner_player_id"] = resolve_merged_player(state, command, params, param_key="partner_player_id")
        for key in ("your_work_index", "their_work_index"):
            arguments[key] = require_non_negative_int(params.get(key), key)
    return _applied(command, arguments, ManageGreatWorksResultDTO)


DOMAIN_WRITE_ROUTES: Mapping[str, WriteRouteSpec] = MappingProxyType({
    spec.tool_name: spec
    for spec in (
        WriteRouteSpec(Category.RELIGION_AND_IDEOLOGY, "found_pantheon", _pantheon),
        WriteRouteSpec(Category.RELIGION_AND_IDEOLOGY, "found_or_enhance_religion", _religion),
        WriteRouteSpec(Category.RELIGION_AND_IDEOLOGY, "set_faith_purchase_preference", _faith_purchase),
        WriteRouteSpec(Category.RELIGION_AND_IDEOLOGY, "choose_ideology", _ideology),
        WriteRouteSpec(Category.RELIGION_AND_IDEOLOGY, "choose_free_great_person", _great_person),
        WriteRouteSpec(Category.RELIGION_AND_IDEOLOGY, "choose_archaeology_action", _archaeology),
        WriteRouteSpec(Category.DIPLOMACY_DEAL_AND_ACTION, "propose_or_execute_deal", _propose_deal),
        WriteRouteSpec(Category.DIPLOMACY_DEAL_AND_ACTION, "execute_diplomacy_action", _diplo_action),
        WriteRouteSpec(Category.DIPLO_PROMPT_RESPONSE, "respond_to_diplo_prompt", _diplo_prompt),
        WriteRouteSpec(Category.CITY_STATE_ACTION, "execute_city_state_action", _city_state),
        WriteRouteSpec(Category.WORLD_SYSTEMS, "manage_trade_unit", _trade_unit),
        WriteRouteSpec(Category.WORLD_SYSTEMS, "manage_espionage", _espionage),
        WriteRouteSpec(Category.WORLD_SYSTEMS, "execute_world_congress_action", _world_congress),
        WriteRouteSpec(Category.WORLD_SYSTEMS, "manage_great_works", _great_works),
    )
})

assert len(CORE_WRITE_ROUTES) == 12 and len(DOMAIN_WRITE_ROUTES) == 14
assert not CORE_WRITE_ROUTES.keys() & DOMAIN_WRITE_ROUTES.keys()
WRITE_COMMAND_ROUTES: Mapping[str, WriteRouteSpec] = MappingProxyType({**CORE_WRITE_ROUTES, **DOMAIN_WRITE_ROUTES})
assert len(WRITE_COMMAND_ROUTES) == 26
assert {route.category for route in WRITE_COMMAND_ROUTES.values()} == set(Category)
assert not any(
    tool in {"end_turn", "switch_to_live"} or "snapshot" in tool for tool in WRITE_COMMAND_ROUTES
)


def prepare_write_command(state: AdapterState, command: AtomicGameCommandDTO) -> PreparedWriteCommand:
    """离线核对命令类型、原生参数与路由类别，再交给对应的参数构建器。"""
    if not isinstance(command, AtomicGameCommandDTO):
        raise CommandPrecheckError("INVALID_PARAMS", "命令必须为 AtomicGameCommandDTO")
    params = precheck_raw_command_params(command)
    tool = command.mcp_tool_name
    route = WRITE_COMMAND_ROUTES.get(tool) if type(tool) is str else None
    if route is None:
        raise CommandPrecheckError("UNKNOWN_TOOL", "命令的工具未登记为原子写入路由")
    if route.category != command.category:
        raise CommandPrecheckError("INVALID_PARAMS", "命令类别与工具路由不符")
    return route.builder(state, command, params)


__all__ = [
    "DOMAIN_WRITE_ROUTES",
    "WRITE_COMMAND_ROUTES",
    "normalize_deal_spec",
    "normalize_vote_allocations",
    "prepare_write_command",
    "resolve_merged_player",
]

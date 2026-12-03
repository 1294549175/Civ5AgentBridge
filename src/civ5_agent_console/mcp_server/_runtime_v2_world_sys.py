"""双模运行时域扩展：BNW 世界系统（商路 / 间谍 / 世界议会 / 文化巨作 / 统计胜利，`M2V2-WPE`）。

模块职责：
    作为 `Civ5BridgeRuntime` 的私有业务域协作模块，承接 `M2V2-WPE` 新增 9 项接口的
    前置参数校验、M1 Lua 真实键名对齐、`--read-only` 一级拦截、高危写动作两步
    `confirm_token` 守卫（复用 `runtime._guard_write_action`）以及 `LIVE` / `MOCK`
    双模分发（复用 `runtime._dispatch_call`）：
    1. `rt_get_trade_routes_overview`（AI 回合只读放行；可选 `unit_id` 查询报价单与可换母城）
    2. `rt_get_espionage_overview`（AI 回合只读放行）
    3. `rt_get_world_congress_overview`（AI 回合只读放行）
    4. `rt_get_culture_and_tourism_overview`（AI 回合只读放行）
    5. `rt_get_victory_and_demographics`（AI 回合只读放行）
    6. `rt_manage_trade_unit`（`ESTABLISH_ROUTE` / `CHANGE_HOME_CITY`）
    7. `rt_manage_espionage`（`MOVE_SPY` / `STAGE_COUP` / `STEAL_TECH` / `SHARE_INTRIGUE`；`STAGE_COUP` 强制触发 `ESPIONAGE_COUP` 两步确认并预检政变成功率）
    8. `rt_execute_world_congress_action`（`PROPOSE_ENACT` / `PROPOSE_REPEAL` / `VOTE` / `DIPLO_VOTE`）
    9. `rt_manage_great_works`（`MOVE` / `SET_SWAPPABLE` / `SWAP`）

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R05 / M2-R06）：
    - 仅允许依赖 Python 标准库（严禁 `sqlite3`）、`civ5_agent_console.schemas` 及同包 `.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`pydantic`、`httpx`、`anyio`、`server`、`cli` 或 `_oracle_cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

import logging
from typing import Any, get_args

from civ5_agent_console.schemas import (
    ConfirmRequiredDTO,
    CultureTourismOverviewDTO,
    EspionageOperationLiteral,
    EspionageOverviewDTO,
    GreatWorkOperationLiteral,
    ManageEspionageResultDTO,
    ManageGreatWorksResultDTO,
    ManageTradeUnitResultDTO,
    ReadOnlyBlockedDTO,
    TradeRoutesOverviewDTO,
    TradeUnitOperationLiteral,
    VictoryDemographicsDTO,
    WorldCongressActionResultDTO,
    WorldCongressDirectionLiteral,
    WorldCongressOperationLiteral,
    WorldCongressOverviewDTO,
)

from .errors import Civ5McpError, LuaRpcError

logger = logging.getLogger(__name__)

_VALID_TRADE_OPS: frozenset[str] = frozenset(get_args(TradeUnitOperationLiteral))
_VALID_ESPIONAGE_OPS: frozenset[str] = frozenset(get_args(EspionageOperationLiteral))
_VALID_WC_OPS: frozenset[str] = frozenset(get_args(WorldCongressOperationLiteral))
_VALID_WC_DIRS: frozenset[str] = frozenset(get_args(WorldCongressDirectionLiteral))
_VALID_GW_OPS: frozenset[str] = frozenset(get_args(GreatWorkOperationLiteral))


# ---------------------------------------------------------------------------
# 参数前置校验辅助函数
# ---------------------------------------------------------------------------


def _require_strict_int(value: Any, name: str) -> int:
    """校验参数为非布尔整数，否则抛出 `LuaRpcError(code='INVALID_PARAMS')`。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise LuaRpcError(
            f"参数 {name} 必须为整数，收到 {type(value).__name__}: {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    return value


def _require_non_negative_int(value: Any, name: str) -> int:
    """校验参数为非负严格整数。"""
    iv = _require_strict_int(value, name)
    if iv < 0:
        raise LuaRpcError(
            f"参数 {name} 必须 >= 0，收到 {iv}",
            code="INVALID_PARAMS",
            details={"param": name, "value": iv},
        )
    return iv


def _require_optional_non_negative_int(value: Any, name: str) -> int | None:
    """校验可选参数为 `None` 或非负严格整数。"""
    if value is None:
        return None
    return _require_non_negative_int(value, name)


def _require_bool(value: Any, name: str) -> bool:
    """校验参数为严格布尔值。"""
    if not isinstance(value, bool):
        raise LuaRpcError(
            f"参数 {name} 必须为布尔值，收到 {type(value).__name__}: {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    return value


def _require_enum_str(value: Any, name: str, valid_set: frozenset[str]) -> str:
    """校验字符串参数（大小写归一化）属于指定枚举集合。"""
    if not isinstance(value, str) or not value.strip():
        raise LuaRpcError(
            f"参数 {name} 必须为非空字符串，收到 {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    upper = value.strip().upper()
    if upper not in valid_set:
        raise LuaRpcError(
            f"参数 {name} 值非法: {value!r}，允许集合: {sorted(valid_set)}",
            code="INVALID_PARAMS",
            details={"param": name, "value": value, "allowed": sorted(valid_set)},
        )
    return upper


def _require_str_or_non_negative_int(value: Any, name: str) -> str | int:
    """校验参数为非空字符串或非负整数（用于科技/建筑/决议/巨作类别等标识）。"""
    if isinstance(value, bool):
        raise LuaRpcError(
            f"参数 {name} 必须为非空字符串或非负整数，收到 bool",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    if isinstance(value, int):
        if value < 0:
            raise LuaRpcError(
                f"参数 {name} 若为整数则必须 >= 0，收到 {value}",
                code="INVALID_PARAMS",
                details={"param": name, "value": value},
            )
        return value
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise LuaRpcError(
        f"参数 {name} 必须为非空字符串或非负整数，收到 {value!r}",
        code="INVALID_PARAMS",
        details={"param": name, "value": repr(value)},
    )


# ---------------------------------------------------------------------------
# 5 项只读查询（AI 回合放行）
# ---------------------------------------------------------------------------


async def rt_get_trade_routes_overview(
    runtime: Any,
    *,
    unit_id: int | None = None,
) -> TradeRoutesOverviewDTO:
    """双模查询商路系统总览（可选指定 `unit_id` 返回合法候选路线报价单与可换母城）。"""
    valid_uid = _require_optional_non_negative_int(unit_id, "unit_id")
    ipc_params: dict[str, Any] = {}
    if valid_uid is not None:
        ipc_params["unit_id"] = valid_uid
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_trade_routes_overview(unit_id=valid_uid),
        live_method="get_trade_routes_overview",
        live_params=ipc_params,
        normalizer_fn=runtime._normalizer.normalize_trade_routes_overview,
    )


async def rt_get_espionage_overview(runtime: Any) -> EspionageOverviewDTO:
    """双模查询间谍/外交官态势、可派驻城市池、密谋与待偷科技池。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_espionage_overview(),
        live_method="get_espionage_overview",
        live_params={},
        normalizer_fn=runtime._normalizer.normalize_espionage_overview,
    )


async def rt_get_world_congress_overview(runtime: Any) -> WorldCongressOverviewDTO:
    """双模查询世界议会成立态、成员票数、生效决议、待表决提案、可提决议与世界工程。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_world_congress_overview(),
        live_method="get_world_congress_overview",
        live_params={},
        normalizer_fn=runtime._normalizer.normalize_world_congress_overview,
    )


async def rt_get_culture_and_tourism_overview(runtime: Any) -> CultureTourismOverviewDTO:
    """双模查询文化旅游、公众舆论压力、文化影响力矩阵、己方巨作槽位与全球可交换巨作。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_culture_and_tourism_overview(),
        live_method="get_culture_and_tourism_overview",
        live_params={},
        normalizer_fn=runtime._normalizer.normalize_culture_and_tourism_overview,
    )


async def rt_get_victory_and_demographics(runtime: Any) -> VictoryDemographicsDTO:
    """双模查询 F9 人口统计 8 项指标、各国得分榜与五大胜利条件进度。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_victory_and_demographics(),
        live_method="get_victory_and_demographics",
        live_params={},
        normalizer_fn=runtime._normalizer.normalize_victory_and_demographics,
    )


# ---------------------------------------------------------------------------
# 4 项写执行（含 --read-only 一级拦截与 STAGE_COUP 高危确认）
# ---------------------------------------------------------------------------


async def rt_manage_trade_unit(
    runtime: Any,
    *,
    unit_id: int,
    operation: TradeUnitOperationLiteral,
    target_city_id: int | None = None,
    target_x: int | None = None,
    target_y: int | None = None,
    trade_connection_type: str | int | None = None,
) -> ManageTradeUnitResultDTO | ReadOnlyBlockedDTO:
    """双模执行商队/货船的建立商路（ESTABLISH_ROUTE）或更换母城（CHANGE_HOME_CITY）。"""
    ro_blocked = await runtime._guard_write_action(
        tool_name="manage_trade_unit",
        risk_category=None,
        canonical_params={},
        confirm_token=None,
        action_summary="",
    )
    if ro_blocked is not None:
        return ro_blocked

    valid_uid = _require_non_negative_int(unit_id, "unit_id")
    norm_op = _require_enum_str(operation, "operation", _VALID_TRADE_OPS)
    valid_tcid = _require_optional_non_negative_int(target_city_id, "target_city_id")
    valid_tx = _require_strict_int(target_x, "target_x") if target_x is not None else None
    valid_ty = _require_strict_int(target_y, "target_y") if target_y is not None else None

    params: dict[str, Any] = {}
    if norm_op == "ESTABLISH_ROUTE":
        if valid_tx is None or valid_ty is None:
            raise LuaRpcError(
                "ESTABLISH_ROUTE 必须提供整数 target_x 与 target_y",
                code="INVALID_PARAMS",
                details={"operation": norm_op},
            )
        params["target_x"] = valid_tx
        params["target_y"] = valid_ty
        if trade_connection_type is not None:
            params["trade_connection_type"] = _require_str_or_non_negative_int(
                trade_connection_type, "trade_connection_type"
            )
    else:  # CHANGE_HOME_CITY
        if valid_tcid is None and (valid_tx is None or valid_ty is None):
            raise LuaRpcError(
                "CHANGE_HOME_CITY 必须提供 target_city_id 或 (target_x, target_y)",
                code="INVALID_PARAMS",
                details={"operation": norm_op},
            )
        if valid_tcid is not None:
            params["target_city_id"] = valid_tcid
        if valid_tx is not None and valid_ty is not None:
            params["target_x"] = valid_tx
            params["target_y"] = valid_ty

    ipc_payload = {"unit_id": valid_uid, "operation": norm_op, **params}
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.manage_trade_unit(
            unit_id=valid_uid,
            operation=norm_op,
            params=params,
        ),
        live_method="manage_trade_unit",
        live_params=ipc_payload,
        normalizer_fn=runtime._normalizer.normalize_manage_trade_unit_result,
    )


async def rt_manage_espionage(
    runtime: Any,
    *,
    operation: EspionageOperationLiteral,
    agent_index: int | None = None,
    target_player_id: int | None = None,
    target_city_id: int | None = None,
    as_diplomat: bool = False,
    tech: str | int | None = None,
    plotter_player_id: int | None = None,
    intrigue_type: int | None = None,
    confirm_token: str | None = None,
) -> ManageEspionageResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
    """双模执行间谍 4 类写操作；`STAGE_COUP` 强制触发 `ESPIONAGE_COUP` 两步 `confirm_token`。"""
    ro_blocked = await runtime._guard_write_action(
        tool_name="manage_espionage",
        risk_category=None,
        canonical_params={},
        confirm_token=None,
        action_summary="",
    )
    if ro_blocked is not None:
        return ro_blocked

    norm_op = _require_enum_str(operation, "operation", _VALID_ESPIONAGE_OPS)
    valid_as_diplo = _require_bool(as_diplomat, "as_diplomat")
    params: dict[str, Any] = {}

    if norm_op == "MOVE_SPY":
        valid_agent = _require_non_negative_int(agent_index, "agent_index")
        valid_tpid = _require_strict_int(target_player_id, "target_player_id") if target_player_id is not None else -1
        valid_tcid = _require_strict_int(target_city_id, "target_city_id") if target_city_id is not None else -1
        if valid_tpid < -1 or valid_tcid < -1:
            raise LuaRpcError(
                "MOVE_SPY 的 target_player_id / target_city_id 必须 >= -1（-1 表示召回藏身处）",
                code="INVALID_PARAMS",
            )
        params.update(
            {
                "agent_index": valid_agent,
                "target_player_id": valid_tpid,
                "target_city_id": valid_tcid,
                "as_diplomat": valid_as_diplo,
            }
        )
    elif norm_op == "STAGE_COUP":
        valid_agent = _require_non_negative_int(agent_index, "agent_index")
        params["agent_index"] = valid_agent

        # 强制两步 confirm_token 守卫（best-effort 预检目标城邦与政变成功率）
        preview_details: dict[str, Any] = {
            "operation": norm_op,
            "agent_index": valid_agent,
        }
        summary = f"间谍 #{valid_agent} 准备在驻地城邦发动高危政变（失败将导致间谍阵亡）"
        try:
            esp_overview = await rt_get_espionage_overview(runtime)
            spy_info = next((s for s in esp_overview.spies if s.agent_index == valid_agent), None)
            if spy_info is not None:
                preview_details.update(
                    {
                        "spy_name": spy_info.name,
                        "city_name": spy_info.city_name,
                        "city_owner_id": spy_info.city_owner_id,
                        "can_stage_coup": spy_info.can_stage_coup,
                        "coup_chance": spy_info.coup_chance,
                    }
                )
                summary = (
                    f"间谍 {spy_info.name} (#{valid_agent}) 准备在城邦 {spy_info.city_name or '未知'} "
                    f"发动政变（预估成功率 {spy_info.coup_chance}%，失败将导致间谍阵亡）"
                )
        except Civ5McpError as exc:
            logger.debug("STAGE_COUP 预检间谍态势降级忽略: %s", exc)

        guard_res = await runtime._guard_write_action(
            tool_name="manage_espionage",
            risk_category="ESPIONAGE_COUP",
            canonical_params={"operation": norm_op, "agent_index": valid_agent},
            confirm_token=confirm_token,
            action_summary=summary,
            preview_details=preview_details,
        )
        if guard_res is not None:
            return guard_res
    elif norm_op == "STEAL_TECH":
        valid_tech = _require_str_or_non_negative_int(tech, "tech")
        params["tech"] = valid_tech
        if isinstance(valid_tech, int):
            params["tech_id"] = valid_tech
        else:
            params["tech_type"] = valid_tech
        if target_player_id is not None:
            params["target_player_id"] = _require_non_negative_int(target_player_id, "target_player_id")
    else:  # SHARE_INTRIGUE
        valid_tpid = _require_non_negative_int(target_player_id, "target_player_id")
        params["target_player_id"] = valid_tpid
        if plotter_player_id is not None:
            params["plotter_player_id"] = _require_non_negative_int(plotter_player_id, "plotter_player_id")
        if intrigue_type is not None:
            params["intrigue_type"] = _require_strict_int(intrigue_type, "intrigue_type")

    ipc_payload = {"operation": norm_op, **params}
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.manage_espionage(
            operation=norm_op,
            params=params,
        ),
        live_method="manage_espionage",
        live_params=ipc_payload,
        normalizer_fn=runtime._normalizer.normalize_manage_espionage_result,
    )


async def rt_execute_world_congress_action(
    runtime: Any,
    *,
    operation: WorldCongressOperationLiteral,
    resolution_type: str | int | None = None,
    resolution_id: int | None = None,
    choice: int | None = None,
    allocations: list[dict[str, Any]] | None = None,
    votes: int | None = None,
    direction: WorldCongressDirectionLiteral | None = None,
    abstain: bool = False,
    target_player_id: int | None = None,
) -> WorldCongressActionResultDTO | ReadOnlyBlockedDTO:
    """双模执行世界议会提案（颁布/废除）、投票（弃权/批量/单条）与外交胜利投票。"""
    ro_blocked = await runtime._guard_write_action(
        tool_name="execute_world_congress_action",
        risk_category=None,
        canonical_params={},
        confirm_token=None,
        action_summary="",
    )
    if ro_blocked is not None:
        return ro_blocked

    norm_op = _require_enum_str(operation, "operation", _VALID_WC_OPS)
    valid_abstain = _require_bool(abstain, "abstain")
    params: dict[str, Any] = {}

    if norm_op == "PROPOSE_ENACT":
        valid_res = _require_str_or_non_negative_int(resolution_type, "resolution_type")
        valid_choice = _require_strict_int(choice, "choice") if choice is not None else -1
        params["resolution_type"] = valid_res
        if isinstance(valid_res, int):
            params["resolution_type_id"] = valid_res
        params["choice_data"] = valid_choice
        params["choice"] = valid_choice
    elif norm_op == "PROPOSE_REPEAL":
        params["resolution_id"] = _require_non_negative_int(resolution_id, "resolution_id")
    elif norm_op == "DIPLO_VOTE":
        valid_tpid = _require_non_negative_int(target_player_id, "target_player_id")
        params["vote_player_id"] = valid_tpid
        params["target_player_id"] = valid_tpid
    else:  # VOTE
        if valid_abstain:
            params["abstain"] = True
            if votes is not None:
                v_int = _require_strict_int(votes, "votes")
                if v_int <= 0:
                    raise LuaRpcError("弃权票数 votes 必须为正整数", code="INVALID_PARAMS")
                params["votes"] = v_int
        elif allocations is not None:
            if not isinstance(allocations, list) or len(allocations) == 0:
                raise LuaRpcError("VOTE 的 allocations 必须为非空列表", code="INVALID_PARAMS")
            norm_allocs: list[dict[str, Any]] = []
            for idx, item in enumerate(allocations):
                if not isinstance(item, dict):
                    raise LuaRpcError(f"allocations[{idx}] 必须为字典对象", code="INVALID_PARAMS")
                a_res_id = _require_non_negative_int(item.get("resolution_id"), f"allocations[{idx}].resolution_id")
                a_votes = _require_strict_int(item.get("votes"), f"allocations[{idx}].votes")
                if a_votes == 0:
                    raise LuaRpcError(f"allocations[{idx}].votes 不能为 0", code="INVALID_PARAMS")
                a_dir = _require_enum_str(item.get("direction", "ENACT"), f"allocations[{idx}].direction", _VALID_WC_DIRS)
                a_choice_raw = item.get("choice", -1)
                a_choice = _require_strict_int(a_choice_raw, f"allocations[{idx}].choice")
                norm_allocs.append(
                    {
                        "direction": a_dir,
                        "resolution_id": a_res_id,
                        "votes": a_votes,
                        "choice": a_choice,
                    }
                )
            params["allocations"] = norm_allocs
        elif resolution_id is not None and votes is not None:
            s_res_id = _require_non_negative_int(resolution_id, "resolution_id")
            s_votes = _require_strict_int(votes, "votes")
            if s_votes == 0:
                raise LuaRpcError("单条投票 votes 不能为 0", code="INVALID_PARAMS")
            s_dir = _require_enum_str(direction or "ENACT", "direction", _VALID_WC_DIRS)
            s_choice = _require_strict_int(choice, "choice") if choice is not None else -1
            params.update(
                {
                    "resolution_id": s_res_id,
                    "votes": s_votes,
                    "direction": s_dir,
                    "choice": s_choice,
                }
            )
        else:
            raise LuaRpcError(
                "VOTE 必须提供 abstain=True、非空 allocations 列表或单条 (resolution_id, votes)",
                code="INVALID_PARAMS",
            )

    ipc_payload = {"operation": norm_op, **params}
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.execute_world_congress_action(
            operation=norm_op,
            params=params,
        ),
        live_method="execute_world_congress_action",
        live_params=ipc_payload,
        normalizer_fn=runtime._normalizer.normalize_world_congress_action_result,
    )


async def rt_manage_great_works(
    runtime: Any,
    *,
    operation: GreatWorkOperationLiteral,
    from_city_id: int | None = None,
    from_building: str | int | None = None,
    from_slot: int | None = None,
    to_city_id: int | None = None,
    to_building: str | int | None = None,
    to_slot: int | None = None,
    work_class: str | int | None = None,
    work_index: int | None = None,
    your_work_index: int | None = None,
    partner_player_id: int | None = None,
    their_work_index: int | None = None,
) -> ManageGreatWorksResultDTO | ReadOnlyBlockedDTO:
    """双模执行巨作槽位移动重排（MOVE）、设置挂牌（SET_SWAPPABLE）与跨国交换（SWAP）。"""
    ro_blocked = await runtime._guard_write_action(
        tool_name="manage_great_works",
        risk_category=None,
        canonical_params={},
        confirm_token=None,
        action_summary="",
    )
    if ro_blocked is not None:
        return ro_blocked

    norm_op = _require_enum_str(operation, "operation", _VALID_GW_OPS)
    params: dict[str, Any] = {}

    if norm_op == "MOVE":
        params["from_city_id"] = _require_non_negative_int(from_city_id, "from_city_id")
        params["to_city_id"] = _require_non_negative_int(to_city_id, "to_city_id")
        params["from_building"] = _require_str_or_non_negative_int(from_building, "from_building")
        params["to_building"] = _require_str_or_non_negative_int(to_building, "to_building")
        f_slot = _require_non_negative_int(from_slot, "from_slot")
        t_slot = _require_non_negative_int(to_slot, "to_slot")
        params["from_slot"] = f_slot
        params["from_slot_index"] = f_slot
        params["to_slot"] = t_slot
        params["to_slot_index"] = t_slot
    elif norm_op == "SET_SWAPPABLE":
        w_class = _require_str_or_non_negative_int(work_class, "work_class")
        w_idx = _require_strict_int(work_index, "work_index")
        if w_idx < -1:
            raise LuaRpcError(
                f"SET_SWAPPABLE 的 work_index 必须 >= -1（-1 表示取消挂牌），收到 {w_idx}",
                code="INVALID_PARAMS",
            )
        params["work_class"] = w_class
        if isinstance(w_class, int):
            params["work_class_id"] = w_class
        params["work_index"] = w_idx
    else:  # SWAP
        params["your_work_index"] = _require_non_negative_int(your_work_index, "your_work_index")
        p_id = _require_non_negative_int(partner_player_id, "partner_player_id")
        params["partner_player_id"] = p_id
        params["target_player_id"] = p_id
        params["their_work_index"] = _require_non_negative_int(their_work_index, "their_work_index")

    ipc_payload = {"operation": norm_op, **params}
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.manage_great_works(
            operation=norm_op,
            params=params,
        ),
        live_method="manage_great_works",
        live_params=ipc_payload,
        normalizer_fn=runtime._normalizer.normalize_manage_great_works_result,
    )


__all__: list[str] = [
    "rt_execute_world_congress_action",
    "rt_get_culture_and_tourism_overview",
    "rt_get_espionage_overview",
    "rt_get_trade_routes_overview",
    "rt_get_victory_and_demographics",
    "rt_get_world_congress_overview",
    "rt_manage_espionage",
    "rt_manage_great_works",
    "rt_manage_trade_unit",
]

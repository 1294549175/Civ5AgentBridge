"""双模运行时域扩展：主外交、双边交易、AI 外交弹窗与城邦外交（`M2V2-WPD`）。

模块职责：
    作为 `Civ5BridgeRuntime` 的私有业务域协作模块，承接 `M2V2-WPD` 新增 7 项接口的
    前置参数校验、M1 Lua 真实键名对齐、`--read-only` 一级拦截、高危写动作两步
    `confirm_token` 守卫（复用 `runtime._guard_write_action`）以及 `LIVE` / `MOCK`
    双模分发（复用 `runtime._dispatch_call`）：
    1. `get_diplomacy_overview`（AI 回合只读放行）
    2. `get_pending_diplo_prompt`（AI 回合只读放行）
    3. `get_city_states_overview`（AI 回合只读放行）
    4. `propose_or_execute_deal`（`evaluate_only=True` 免二次确认；`evaluate_only=False` 触发 `DIPLOMACY_HIGH_RISK` 确认）
    5. `execute_diplomacy_action`（`DECLARE_WAR` 触发 `DECLARE_WAR` 确认；`DENOUNCE`/`DEMAND` 触发 `DIPLOMACY_HIGH_RISK` 确认；扁平展开 `extra_params`）
    6. `respond_to_diplo_prompt`（严禁基于 `is_turn_active == False` 拦截，AI 弹窗特批放行；`ACCEPT_DEAL`/`COUNTER_DEAL` 触发 `DIPLOMACY_HIGH_RISK` 确认）
    7. `execute_city_state_action`（`GIFT_GOLD`/`GIFT_UNIT`/`BULLY_GOLD`/`BULLY_UNIT`/`BUYOUT` 触发 `DIPLOMACY_HIGH_RISK` 确认）

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R05 / M2-R06）：
    - 仅允许依赖 Python 标准库（严禁 `sqlite3`）、`civ5_agent_console.schemas` 及同包 `.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`pydantic`、`httpx`、`anyio`、`server`、`cli` 或 `_oracle_cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

import logging
from typing import Any, get_args

from civ5_agent_console.schemas import (
    CityStateActionResultDTO,
    CityStateActionTypeLiteral,
    CityStatesOverviewDTO,
    ConfirmRequiredDTO,
    DealEvaluateModeLiteral,
    DealSpecDTO,
    DiplomacyActionResultDTO,
    DiplomacyActionTypeLiteral,
    DiplomacyOverviewDTO,
    DiploPromptResponseActionLiteral,
    PendingDiploPromptDTO,
    ProposeDealResultDTO,
    ReadOnlyBlockedDTO,
    RespondDiploPromptResultDTO,
)

from .errors import Civ5McpError, LuaRpcError

logger = logging.getLogger(__name__)

_VALID_EVALUATE_MODES: frozenset[str] = frozenset(get_args(DealEvaluateModeLiteral))
_VALID_DIPLO_ACTIONS: frozenset[str] = frozenset(get_args(DiplomacyActionTypeLiteral))
_VALID_PROMPT_RESPONSES: frozenset[str] = frozenset(get_args(DiploPromptResponseActionLiteral))
_VALID_CITY_STATE_ACTIONS: frozenset[str] = frozenset(get_args(CityStateActionTypeLiteral))

_HIGH_RISK_DIPLO_ACTIONS: frozenset[str] = frozenset({"DENOUNCE", "DEMAND"})
_HIGH_RISK_PROMPT_RESPONSES: frozenset[str] = frozenset({"ACCEPT_DEAL", "COUNTER_DEAL"})
_HIGH_RISK_CITY_STATE_ACTIONS: frozenset[str] = frozenset(
    {"GIFT_GOLD", "GIFT_UNIT", "BULLY_GOLD", "BULLY_UNIT", "BUYOUT"}
)
_RESERVED_DIPLO_ACTION_KEYS: frozenset[str] = frozenset({"target_player_id", "action_type"})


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


def _require_positive_int(value: Any, name: str) -> int:
    """校验参数为正严格整数。"""
    iv = _require_strict_int(value, name)
    if iv <= 0:
        raise LuaRpcError(
            f"参数 {name} 必须为正整数，收到 {iv}",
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
            f"参数 {name} 必须为非空字符串，收到 {type(value).__name__}: {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    norm = value.strip().upper()
    if norm not in valid_set:
        raise LuaRpcError(
            f"不支持的 {name}: {value!r}，允许值: {sorted(valid_set)}",
            code="INVALID_PARAMS",
            details={"param": name, "value": value, "allowed": sorted(valid_set)},
        )
    return norm


def _validate_deal_spec(
    raw_spec: Any,
    param_name: str,
    *,
    allow_empty: bool = False,
    require_from_them: bool = False,
) -> dict[str, Any]:
    """用 `DealSpecDTO` 严格校验交易报价单并输出可直接透传给 Lua 的规范字典。

    为什么要这样做：
        提前拦截结构错误或缺少必填字段的交易项，避免向实机发送非法报价单触发残余交易上下文。
    """
    if not isinstance(raw_spec, dict):
        raise LuaRpcError(
            f"参数 {param_name} 必须为包含 from_us/from_them 的字典对象",
            code="INVALID_PARAMS",
            details={"param": param_name, "type": type(raw_spec).__name__},
        )
    try:
        dto = DealSpecDTO.model_validate(raw_spec)
    except ValueError as exc:
        raise LuaRpcError(
            f"参数 {param_name} 校验失败: {exc}",
            code="INVALID_PARAMS",
            details={"param": param_name, "error": str(exc)},
        ) from exc

    if require_from_them and not dto.from_them:
        raise LuaRpcError(
            f"参数 {param_name} 必须包含至少 1 条 from_them 条目",
            code="INVALID_PARAMS",
            details={"param": param_name},
        )
    if not allow_empty and not dto.from_us and not dto.from_them:
        raise LuaRpcError(
            f"参数 {param_name} 不能为空（from_us 与 from_them 至少包含 1 条有效交易项）",
            code="INVALID_PARAMS",
            details={"param": param_name},
        )
    return dto.model_dump(mode="json", exclude_none=True)


# ---------------------------------------------------------------------------
# 3 项只读查询（均支持 AI 回合白名单放行）
# ---------------------------------------------------------------------------


async def runtime_get_diplomacy_overview(
    runtime: Any,
    *,
    include_tradeable: bool = True,
    include_current_deals: bool = True,
) -> DiplomacyOverviewDTO:
    """双模查询已遇主要文明完整外交态势、生效交易与可交易池。"""
    inc_trade = _require_bool(include_tradeable, "include_tradeable")
    inc_deals = _require_bool(include_current_deals, "include_current_deals")
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_diplomacy_overview(
            include_tradeable=inc_trade,
            include_current_deals=inc_deals,
        ),
        live_method="get_diplomacy_overview",
        live_params={
            "include_tradeable": inc_trade,
            "include_current_deals": inc_deals,
        },
        normalizer_fn=runtime._normalizer.normalize_diplomacy_overview,
    )


async def runtime_get_pending_diplo_prompt(runtime: Any) -> PendingDiploPromptDTO:
    """双模查询当前挂起的 AI 主动外交弹窗、实时报价单与合法回应枚举。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_pending_diplo_prompt(),
        live_method="get_pending_diplo_prompt",
        live_params={},
        normalizer_fn=runtime._normalizer.normalize_pending_diplo_prompt,
    )


async def runtime_get_city_states_overview(runtime: Any) -> CityStatesOverviewDTO:
    """双模查询已遇城邦完整外交态势、任务与可执行操作费用。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_city_states_overview(),
        live_method="get_city_states_overview",
        live_params={},
        normalizer_fn=runtime._normalizer.normalize_city_states_overview,
    )


# ---------------------------------------------------------------------------
# 4 项写执行（含 --read-only 一级拦截与高危两步 confirm_token 守卫）
# ---------------------------------------------------------------------------


async def runtime_propose_or_execute_deal(
    runtime: Any,
    *,
    target_player_id: int,
    deal_spec: dict[str, Any],
    evaluate_only: bool = False,
    evaluate_mode: str | None = None,
    is_peace_negotiation: bool = False,
    close_after: bool = True,
    confirm_token: str | None = None,
) -> ProposeDealResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
    """双模执行双边交易询价评估或正式提交成交（支持战时议和停战）。

    写安全规则：
        - `--read-only` 模式下无论 `evaluate_only` 真假均一律拦截返回 `ReadOnlyBlockedDTO`；
        - 可写模式下 `evaluate_only=True` 仅询价不成交，免二次确认直通；
        - 可写模式下 `evaluate_only=False` 正式提交成交，强制走 `DIPLOMACY_HIGH_RISK` 两步确认。
    """
    ro_blocked = await runtime._guard_write_action(
        tool_name="propose_or_execute_deal",
        risk_category=None,
        canonical_params={},
        confirm_token=None,
        action_summary="",
    )
    if ro_blocked is not None:
        return ro_blocked

    tid = _require_non_negative_int(target_player_id, "target_player_id")
    eval_only = _require_bool(evaluate_only, "evaluate_only")
    is_peace = _require_bool(is_peace_negotiation, "is_peace_negotiation")
    close_flag = _require_bool(close_after, "close_after")

    eval_mode = "EQUALIZE"
    if evaluate_mode is not None:
        eval_mode = _require_enum_str(evaluate_mode, "evaluate_mode", _VALID_EVALUATE_MODES)

    # 议和模式下 Lua 会自动补齐双方和约，允许调用方传空 from_us/from_them
    normalized_spec = _validate_deal_spec(deal_spec, "deal_spec", allow_empty=is_peace)

    if not eval_only:
        canonical_params = {
            "target_player_id": tid,
            "deal_spec": normalized_spec,
            "evaluate_only": False,
            "evaluate_mode": eval_mode,
            "is_peace_negotiation": is_peace,
            "close_after": close_flag,
        }
        blocked = await runtime._guard_write_action(
            tool_name="propose_or_execute_deal",
            risk_category="DIPLOMACY_HIGH_RISK",
            canonical_params=canonical_params,
            confirm_token=confirm_token,
            action_summary=(
                f"拟向文明 player_id={tid} 正式提交双边{'议和' if is_peace else '交易'}报价单"
                f"（from_us={len(normalized_spec.get('from_us', []))} 项，"
                f"from_them={len(normalized_spec.get('from_them', []))} 项），需二次确认。"
            ),
            preview_details={
                "target_player_id": tid,
                "is_peace_negotiation": is_peace,
                "deal_spec": normalized_spec,
            },
        )
        if blocked is not None:
            return blocked

    live_params: dict[str, Any] = {
        "target_player_id": tid,
        "deal_spec": normalized_spec,
        "evaluate_only": eval_only,
        "evaluate_mode": eval_mode,
        "is_peace_negotiation": is_peace,
        "close_after": close_flag,
    }
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.propose_or_execute_deal(
            target_player_id=tid,
            deal_spec=normalized_spec,
            evaluate_only=eval_only,
            evaluate_mode=eval_mode,
            is_peace_negotiation=is_peace,
            close_after=close_flag,
        ),
        live_method="propose_or_execute_deal",
        live_params=live_params,
        normalizer_fn=runtime._normalizer.normalize_propose_deal_result,
    )


async def runtime_execute_diplomacy_action(
    runtime: Any,
    *,
    target_player_id: int,
    action_type: str,
    extra_params: dict[str, Any] | None = None,
    confirm_token: str | None = None,
) -> DiplomacyActionResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
    """双模执行面向已遇主要文明的 10 类主动外交动作。

    键名对齐：
        Lua `CAB_Dispatcher` 将顶层 `params` 直接传给 `ExecuteDiplomacyAction`，因此本函数
        在校验后将 `extra_params` 扁平展开至 `live_params` 顶层（禁止覆盖 `target_player_id`
        与 `action_type`）。
    """
    ro_blocked = await runtime._guard_write_action(
        tool_name="execute_diplomacy_action",
        risk_category=None,
        canonical_params={},
        confirm_token=None,
        action_summary="",
    )
    if ro_blocked is not None:
        return ro_blocked

    tid = _require_non_negative_int(target_player_id, "target_player_id")
    act = _require_enum_str(action_type, "action_type", _VALID_DIPLO_ACTIONS)

    if extra_params is not None and not isinstance(extra_params, dict):
        raise LuaRpcError(
            f"参数 extra_params 必须为字典或 None，收到 {type(extra_params).__name__}",
            code="INVALID_PARAMS",
            details={"param": "extra_params"},
        )
    merged_extra: dict[str, Any] = {}
    if extra_params:
        for k, v in extra_params.items():
            if k in _RESERVED_DIPLO_ACTION_KEYS:
                raise LuaRpcError(
                    f"extra_params 禁止覆盖保留字段 {k!r}",
                    code="INVALID_PARAMS",
                    details={"param": "extra_params", "forbidden_key": k},
                )
            merged_extra[k] = v

    # 按动作分支执行严格前置校验
    if act == "DEMAND":
        merged_extra["deal_spec"] = _validate_deal_spec(
            merged_extra.get("deal_spec"),
            "extra_params.deal_spec",
            require_from_them=True,
        )
    elif act == "COOP_WAR_OFFER":
        third_id = _require_non_negative_int(
            merged_extra.get("third_party_player_id"),
            "extra_params.third_party_player_id",
        )
        if third_id == tid:
            raise LuaRpcError(
                "COOP_WAR_OFFER 的 third_party_player_id 不能等于 target_player_id",
                code="INVALID_PARAMS",
                details={"target_player_id": tid, "third_party_player_id": third_id},
            )
        merged_extra["third_party_player_id"] = third_id
    elif act == "SHARE_INTRIGUE":
        if "plotter_id" in merged_extra and merged_extra["plotter_id"] is not None:
            merged_extra["plotter_id"] = _require_non_negative_int(
                merged_extra["plotter_id"], "extra_params.plotter_id"
            )
        if "intrigue_type" in merged_extra and merged_extra["intrigue_type"] is not None:
            merged_extra["intrigue_type"] = _require_non_negative_int(
                merged_extra["intrigue_type"], "extra_params.intrigue_type"
            )
    if "close_after" in merged_extra and merged_extra["close_after"] is not None:
        merged_extra["close_after"] = _require_bool(
            merged_extra["close_after"], "extra_params.close_after"
        )

    if act == "DECLARE_WAR" or act in _HIGH_RISK_DIPLO_ACTIONS:
        risk_cat = "DECLARE_WAR" if act == "DECLARE_WAR" else "DIPLOMACY_HIGH_RISK"
        canonical_params = {
            "target_player_id": tid,
            "action_type": act,
            "extra_params": merged_extra,
        }
        blocked = await runtime._guard_write_action(
            tool_name="execute_diplomacy_action",
            risk_category=risk_cat,
            canonical_params=canonical_params,
            confirm_token=confirm_token,
            action_summary=f"拟对文明 player_id={tid} 执行高危外交动作 {act}，可能触发全面开战或严重关系恶化，需二次确认。",
            preview_details={
                "target_player_id": tid,
                "action_type": act,
                "extra_params": merged_extra,
            },
        )
        if blocked is not None:
            return blocked

    live_params: dict[str, Any] = {
        "target_player_id": tid,
        "action_type": act,
        **merged_extra,
    }
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.execute_diplomacy_action(
            target_player_id=tid,
            action_type=act,
            params=merged_extra,
        ),
        live_method="execute_diplomacy_action",
        live_params=live_params,
        normalizer_fn=runtime._normalizer.normalize_diplomacy_action_result,
    )


async def runtime_respond_to_diplo_prompt(
    runtime: Any,
    *,
    response_action: str,
    counter_deal_spec: dict[str, Any] | None = None,
    response_index: int | None = None,
    target_player_id: int | None = None,
    event_name: str | None = None,
    data2: int | None = None,
    leave_after: bool | None = None,
    confirm_token: str | None = None,
) -> RespondDiploPromptResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
    """双模响应 AI 主动外交弹窗（AI 回合弹窗挂起态特批放行，绝不以 `is_turn_active` 拦截）。

    写安全规则：
        - `--read-only` 模式下仍拦截返回 `ReadOnlyBlockedDTO`；
        - `ACCEPT_DEAL` / `COUNTER_DEAL` 强制触发 `DIPLOMACY_HIGH_RISK` 两步确认；
        - 其余应答动作（`REJECT_DEAL`/`EQUALIZE_DEAL`/`REFUSE_DEMAND`/`REFUSE_REQUEST`/`DISCUSS_RESPONSE`/`LEAVE`）直通。
    """
    ro_blocked = await runtime._guard_write_action(
        tool_name="respond_to_diplo_prompt",
        risk_category=None,
        canonical_params={},
        confirm_token=None,
        action_summary="",
    )
    if ro_blocked is not None:
        return ro_blocked

    resp_act = _require_enum_str(response_action, "response_action", _VALID_PROMPT_RESPONSES)
    tid = _require_optional_non_negative_int(target_player_id, "target_player_id")

    button_id: int | None = None
    if response_index is not None:
        button_id = _require_positive_int(response_index, "response_index")

    d2: int | None = None
    if data2 is not None:
        d2 = _require_strict_int(data2, "data2")

    ev_name: str | None = None
    if event_name is not None:
        if not isinstance(event_name, str) or not event_name.strip():
            raise LuaRpcError(
                "参数 event_name 必须为非空字符串或 None",
                code="INVALID_PARAMS",
                details={"param": "event_name"},
            )
        ev_name = event_name.strip()

    leave_flag: bool | None = None
    if leave_after is not None:
        leave_flag = _require_bool(leave_after, "leave_after")

    norm_counter: dict[str, Any] | None = None
    if resp_act == "COUNTER_DEAL":
        norm_counter = _validate_deal_spec(counter_deal_spec, "counter_deal_spec")
    elif counter_deal_spec is not None:
        norm_counter = _validate_deal_spec(counter_deal_spec, "counter_deal_spec")

    action_params: dict[str, Any] = {}
    if tid is not None:
        action_params["target_player_id"] = tid
    if button_id is not None:
        action_params["button_id"] = button_id
    if ev_name is not None:
        action_params["event_name"] = ev_name
    if d2 is not None:
        action_params["data2"] = d2
    if leave_flag is not None:
        action_params["leave_after"] = leave_flag
    if norm_counter is not None:
        action_params["counter_deal_spec"] = norm_counter

    if resp_act in _HIGH_RISK_PROMPT_RESPONSES:
        preview_details: dict[str, Any] = {
            "response_action": resp_act,
            **action_params,
        }
        # Best-effort 附带当前弹窗上下文预览，便于人类审批或 AI 复核
        try:
            prompt_snap = await runtime_get_pending_diplo_prompt(runtime)
            preview_details["has_pending_prompt"] = prompt_snap.has_pending_prompt
            if prompt_snap.prompt is not None:
                preview_details["from_player"] = prompt_snap.prompt.from_player
                preview_details["from_name"] = prompt_snap.prompt.from_name
                preview_details["diplo_ui_state_name"] = prompt_snap.prompt.diplo_ui_state_name
        except Civ5McpError as exc:
            logger.debug("respond_to_diplo_prompt 预检弹窗上下文失败（忽略继续）: %s", exc)

        canonical_params = {
            "response_action": resp_act,
            **action_params,
        }
        blocked = await runtime._guard_write_action(
            tool_name="respond_to_diplo_prompt",
            risk_category="DIPLOMACY_HIGH_RISK",
            canonical_params=canonical_params,
            confirm_token=confirm_token,
            action_summary=f"拟对 AI 主动外交弹窗执行成交类回应 {resp_act}，将立即产生外交/资产变更，需二次确认。",
            preview_details=preview_details,
        )
        if blocked is not None:
            return blocked

    live_params: dict[str, Any] = {
        "response_action": resp_act,
        **action_params,
    }
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.respond_to_diplo_prompt(
            response_action=resp_act,
            params=action_params,
        ),
        live_method="respond_to_diplo_prompt",
        live_params=live_params,
        normalizer_fn=runtime._normalizer.normalize_respond_diplo_prompt_result,
    )


async def runtime_execute_city_state_action(
    runtime: Any,
    *,
    minor_player_id: int,
    action_type: str,
    gold_amount: int | None = None,
    unit_id: int | None = None,
    plot_x: int | None = None,
    plot_y: int | None = None,
    disable: bool | None = None,
    confirm_token: str | None = None,
) -> CityStateActionResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
    """双模执行面向已遇城邦的全部 10 类外交操作。"""
    ro_blocked = await runtime._guard_write_action(
        tool_name="execute_city_state_action",
        risk_category=None,
        canonical_params={},
        confirm_token=None,
        action_summary="",
    )
    if ro_blocked is not None:
        return ro_blocked

    mid = _require_non_negative_int(minor_player_id, "minor_player_id")
    act = _require_enum_str(action_type, "action_type", _VALID_CITY_STATE_ACTIONS)

    action_params: dict[str, Any] = {}
    if act == "GIFT_GOLD":
        action_params["gold_amount"] = _require_positive_int(gold_amount, "gold_amount")
    elif act == "GIFT_UNIT":
        action_params["unit_id"] = _require_non_negative_int(unit_id, "unit_id")
    elif act == "GIFT_TILE_IMPROVEMENT":
        action_params["plot_x"] = _require_strict_int(plot_x, "plot_x")
        action_params["plot_y"] = _require_strict_int(plot_y, "plot_y")
    elif act == "TOGGLE_UNIT_SPAWNING":
        if disable is not None:
            action_params["disable"] = _require_bool(disable, "disable")
    else:
        # 其他动作若显式传了可选参数则仅在类型正确时透传
        if gold_amount is not None:
            action_params["gold_amount"] = _require_positive_int(gold_amount, "gold_amount")
        if unit_id is not None:
            action_params["unit_id"] = _require_non_negative_int(unit_id, "unit_id")
        if plot_x is not None:
            action_params["plot_x"] = _require_strict_int(plot_x, "plot_x")
        if plot_y is not None:
            action_params["plot_y"] = _require_strict_int(plot_y, "plot_y")
        if disable is not None:
            action_params["disable"] = _require_bool(disable, "disable")

    if act in _HIGH_RISK_CITY_STATE_ACTIONS:
        canonical_params = {
            "minor_player_id": mid,
            "action_type": act,
            **action_params,
        }
        blocked = await runtime._guard_write_action(
            tool_name="execute_city_state_action",
            risk_category="DIPLOMACY_HIGH_RISK",
            canonical_params=canonical_params,
            confirm_token=confirm_token,
            action_summary=f"拟对城邦 minor_player_id={mid} 执行高危/资产变更操作 {act}，需二次确认。",
            preview_details={
                "minor_player_id": mid,
                "action_type": act,
                **action_params,
            },
        )
        if blocked is not None:
            return blocked

    live_params: dict[str, Any] = {
        "minor_player_id": mid,
        "action_type": act,
        **action_params,
    }
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.execute_city_state_action(
            minor_player_id=mid,
            action_type=act,
            params=action_params,
        ),
        live_method="execute_city_state_action",
        live_params=live_params,
        normalizer_fn=runtime._normalizer.normalize_city_state_action_result,
    )


__all__: list[str] = [
    "runtime_execute_city_state_action",
    "runtime_execute_diplomacy_action",
    "runtime_get_city_states_overview",
    "runtime_get_diplomacy_overview",
    "runtime_get_pending_diplo_prompt",
    "runtime_propose_or_execute_deal",
    "runtime_respond_to_diplo_prompt",
]

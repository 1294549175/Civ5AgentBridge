"""双模运行时域扩展：完整城市治理、攻城占领弹窗与市民/专家微操（`M2V2-WPB`）。

模块职责：
    作为 `Civ5BridgeRuntime` 的私有业务域协作模块，承接 `M2V2-WPB` 新增 7 项接口的
    前置参数校验、M1 真实键名映射、`--read-only` 一级拦截、高危写操作 `CITY_DESTRUCTIVE`
    两步 `confirm_token` 守卫（复用 `runtime._guard_write_action`）以及 `LIVE` / `MOCK`
    双模分发（复用 `runtime._dispatch_call`）。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R05 / M2-R06）：
    - 仅允许依赖 Python 标准库（严禁 `sqlite3`）、`civ5_agent_console.schemas` 及同包 `.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`httpx`、`anyio`、`server`、`cli` 或 `_oracle_cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

import logging
from typing import Any, get_args

from civ5_agent_console.schemas import (
    CityCaptureDecisionLiteral,
    CityCitizenOperationLiteral,
    CityCitizensDTO,
    CityProductionOptionsDTO,
    CityQueueBuildingOperationLiteral,
    CityStatusActionLiteral,
    ConfirmRequiredDTO,
    ManageCityCitizensResultDTO,
    ManageCityQueueBuildingResultDTO,
    ManageCityStatusResultDTO,
    PendingCityCaptureDTO,
    ReadOnlyBlockedDTO,
    ResolveCityCaptureResultDTO,
)

from .errors import Civ5McpError, LuaRpcError

logger = logging.getLogger(__name__)

_VALID_CAPTURE_DECISIONS: frozenset[str] = frozenset(get_args(CityCaptureDecisionLiteral))
_HIGH_RISK_CAPTURE_DECISIONS: frozenset[str] = frozenset({"RAZE", "LIBERATE"})

_VALID_STATUS_ACTIONS: frozenset[str] = frozenset(get_args(CityStatusActionLiteral))
_HIGH_RISK_STATUS_ACTIONS: frozenset[str] = frozenset({"START_RAZE", "ANNEX_PUPPET"})

_VALID_CITIZEN_OPERATIONS: frozenset[str] = frozenset(get_args(CityCitizenOperationLiteral))
_VALID_QUEUE_BUILDING_OPERATIONS: frozenset[str] = frozenset(get_args(CityQueueBuildingOperationLiteral))


def _require_strict_int(value: Any, name: str) -> int:
    """校验参数为非布尔整数，否则抛出 `LuaRpcError(code='INVALID_PARAMS')`。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise LuaRpcError(
            f"参数 {name} 必须为整数，收到 {type(value).__name__}: {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    return value


def _require_optional_strict_int(value: Any, name: str) -> int | None:
    """校验可选参数为 `None` 或非布尔整数。"""
    if value is None:
        return None
    return _require_strict_int(value, name)


def _require_bool(value: Any, name: str) -> bool:
    """严格校验参数为布尔值，否则抛出 `LuaRpcError(code='INVALID_PARAMS')`。"""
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


def _require_building_key_or_id(value: Any, name: str = "building") -> tuple[str | int, dict[str, Any]]:
    """校验建筑标识符（非空 `str` 或非负严格整数），并返回 `(规范值, M1 映射键值)`。

    为什么要这样做：
        模块 1 `CAB_Executor_City.lua` 按 `building_type`（字符串）或 `building_id`（整数）
        解析建筑，本辅助函数对外提供统一的 `building: str | int` 体验，对内 100% 对齐 M1 键名。
    """
    if isinstance(value, bool):
        raise LuaRpcError(
            f"参数 {name} 必须为非空建筑类型字符串或非负整数 ID，收到 bool: {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    if isinstance(value, int):
        if value < 0:
            raise LuaRpcError(
                f"参数 {name} 整数 ID 必须 >= 0，收到 {value}",
                code="INVALID_PARAMS",
                details={"param": name, "value": value},
            )
        return value, {"building_id": value}
    if isinstance(value, str) and value.strip():
        clean = value.strip()
        return clean, {"building_type": clean}
    raise LuaRpcError(
        f"参数 {name} 必须为非空建筑类型字符串或非负整数 ID，收到 {type(value).__name__}: {value!r}",
        code="INVALID_PARAMS",
        details={"param": name, "value": repr(value)},
    )


def _require_focus_key_or_id(value: Any) -> str | int:
    """校验聚焦类型参数为非空字符串或严格整数。"""
    if isinstance(value, bool):
        raise LuaRpcError(
            f"参数 focus_type 必须为字符串或整数枚举，收到 bool: {value!r}",
            code="INVALID_PARAMS",
            details={"param": "focus_type", "value": repr(value)},
        )
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise LuaRpcError(
        f"参数 focus_type 必须为非空字符串或整数枚举，收到 {type(value).__name__}: {value!r}",
        code="INVALID_PARAMS",
        details={"param": "focus_type", "value": repr(value)},
    )


# ---------------------------------------------------------------------------
# 1 ~ 3. 只读查询双模分发（AI 回合放行）
# ---------------------------------------------------------------------------


async def rt_get_city_production_options(
    runtime: Any,
    *,
    city_id: int,
    include_unavailable: bool = True,
) -> CityProductionOptionsDTO:
    """双模查询单座己方城市全量可生产选项与完整队列（AI 回合放行）。"""
    cid = _require_strict_int(city_id, "city_id")
    inc = _require_bool(include_unavailable, "include_unavailable")
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_city_production_options(city_id=cid, include_unavailable=inc),
        live_method="get_city_production_options",
        live_params={"city_id": cid, "include_unavailable": inc},
        normalizer_fn=runtime.normalizer.normalize_city_production_options,
    )


async def rt_get_city_citizens(runtime: Any, *, city_id: int) -> CityCitizensDTO:
    """双模查询单座己方城市 3 环地块、专家槽位与伟人进度（AI 回合放行）。"""
    cid = _require_strict_int(city_id, "city_id")
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_city_citizens(city_id=cid),
        live_method="get_city_citizens",
        live_params={"city_id": cid},
        normalizer_fn=runtime.normalizer.normalize_city_citizens,
    )


async def rt_get_pending_city_capture(runtime: Any) -> PendingCityCaptureDTO:
    """双模查询当前挂起攻城占领弹窗上下文与处置预测（AI 回合放行）。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_pending_city_capture(),
        live_method="get_pending_city_capture",
        live_params=None,
        normalizer_fn=runtime.normalizer.normalize_pending_city_capture,
    )


# ---------------------------------------------------------------------------
# 4 ~ 7. 城市治理写执行双模分发（含 --read-only 与高危 confirm_token 守卫）
# ---------------------------------------------------------------------------


async def rt_resolve_city_capture(
    runtime: Any,
    *,
    decision: CityCaptureDecisionLiteral,
    city_id: int | None = None,
    confirm_token: str | None = None,
) -> ResolveCityCaptureResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
    """双模处置攻城占领弹窗；`RAZE` / `LIBERATE` 强制走 `CITY_DESTRUCTIVE` 两步确认。"""
    norm_decision = _require_enum_str(decision, "decision", _VALID_CAPTURE_DECISIONS)
    cid = _require_optional_strict_int(city_id, "city_id")

    is_high_risk = norm_decision in _HIGH_RISK_CAPTURE_DECISIONS
    preview_details: dict[str, Any] = {
        "decision": norm_decision,
        "city_id": cid,
    }
    summary = f"对攻占城市执行处置 {norm_decision}（city_id={cid}）"
    if is_high_risk:
        try:
            pending = await rt_get_pending_city_capture(runtime)
            if pending.has_pending_capture:
                preview_details["city_name"] = pending.city_name
                preview_details["city_id"] = pending.city_id if cid is None else cid
                preview_details["pop"] = pending.pop
                preview_details["unhappiness_delta_annex"] = pending.unhappiness_delta_annex
                preview_details["unhappiness_delta_puppet"] = pending.unhappiness_delta_puppet
                summary = (
                    f"对攻占城市 {pending.city_name}(id={pending.city_id}, pop={pending.pop}) "
                    f"执行 {norm_decision} 处置"
                )
        except Civ5McpError as exc:
            logger.debug("resolve_city_capture 预检挂起攻城弹窗失败（忽略继续签发确认）: %s", exc)

    guard_res = await runtime._guard_write_action(
        tool_name="resolve_city_capture",
        risk_category="CITY_DESTRUCTIVE" if is_high_risk else None,
        canonical_params={
            "decision": norm_decision,
            "city_id": cid,
        },
        confirm_token=confirm_token,
        action_summary=summary,
        preview_details=preview_details,
    )
    if guard_res is not None:
        return guard_res

    live_params: dict[str, Any] = {"decision": norm_decision}
    if cid is not None:
        live_params["city_id"] = cid

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.resolve_city_capture(decision=norm_decision, city_id=cid),
        live_method="resolve_city_capture",
        live_params=live_params,
        normalizer_fn=runtime.normalizer.normalize_resolve_city_capture_result,
    )


async def rt_manage_city_status(
    runtime: Any,
    *,
    city_id: int,
    action: CityStatusActionLiteral,
    confirm_token: str | None = None,
) -> ManageCityStatusResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
    """双模变更既有己方城市状态；`START_RAZE` / `ANNEX_PUPPET` 强制走 `CITY_DESTRUCTIVE` 两步确认。"""
    cid = _require_strict_int(city_id, "city_id")
    norm_action = _require_enum_str(action, "action", _VALID_STATUS_ACTIONS)

    is_high_risk = norm_action in _HIGH_RISK_STATUS_ACTIONS
    preview_details: dict[str, Any] = {
        "city_id": cid,
        "action": norm_action,
    }
    summary = f"对城市(id={cid}) 执行状态变更 {norm_action}"
    if is_high_risk:
        try:
            detail = await runtime.get_city_detail(city_id=cid, include_purchasable=False)
            preview_details["city_name"] = detail.city.name
            preview_details["pop"] = detail.city.pop
            preview_details["is_puppet"] = detail.city.is_puppet
            preview_details["is_razing"] = detail.city.is_razing
            summary = f"对城市 {detail.city.name}(id={cid}, pop={detail.city.pop}) 执行 {norm_action}"
        except Civ5McpError as exc:
            logger.debug("manage_city_status 预检城市详情失败（忽略继续签发确认）: %s", exc)

    guard_res = await runtime._guard_write_action(
        tool_name="manage_city_status",
        risk_category="CITY_DESTRUCTIVE" if is_high_risk else None,
        canonical_params={
            "city_id": cid,
            "action": norm_action,
        },
        confirm_token=confirm_token,
        action_summary=summary,
        preview_details=preview_details,
    )
    if guard_res is not None:
        return guard_res

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.manage_city_status(city_id=cid, action=norm_action),
        live_method="manage_city_status",
        live_params={"city_id": cid, "action": norm_action},
        normalizer_fn=runtime.normalizer.normalize_manage_city_status_result,
    )


async def rt_manage_city_citizens(
    runtime: Any,
    *,
    city_id: int,
    operation: CityCitizenOperationLiteral,
    plot_index: int | None = None,
    x: int | None = None,
    y: int | None = None,
    building: str | int | None = None,
    focus_type: str | int | None = None,
    avoid_growth: bool | None = None,
    enabled: bool | None = None,
) -> ManageCityCitizensResultDTO | ReadOnlyBlockedDTO:
    """双模执行 8 类城市市民与专家微操（受 `--read-only` 拦截，可逆操作免二次确认）。"""
    cid = _require_strict_int(city_id, "city_id")
    norm_op = _require_enum_str(operation, "operation", _VALID_CITIZEN_OPERATIONS)

    live_params: dict[str, Any] = {
        "city_id": cid,
        "operation": norm_op,
    }
    norm_plot_index: int | None = None
    norm_x: int | None = None
    norm_y: int | None = None
    norm_building: str | int | None = None
    norm_focus: str | int | None = None
    norm_avoid_growth: bool | None = None
    norm_enabled: bool | None = None

    if norm_op == "TOGGLE_PLOT":
        if plot_index is not None:
            norm_plot_index = _require_strict_int(plot_index, "plot_index")
            if norm_plot_index < 0:
                raise LuaRpcError(
                    f"参数 plot_index 必须 >= 0，收到 {norm_plot_index}",
                    code="INVALID_PARAMS",
                    details={"param": "plot_index", "value": norm_plot_index},
                )
            live_params["plot_index"] = norm_plot_index
        elif x is not None or y is not None:
            if x is None or y is None:
                raise LuaRpcError(
                    "TOGGLE_PLOT 使用坐标时必须同时提供 x 与 y",
                    code="INVALID_PARAMS",
                    details={"x": x, "y": y},
                )
            norm_x = _require_strict_int(x, "x")
            norm_y = _require_strict_int(y, "y")
            live_params["x"] = norm_x
            live_params["y"] = norm_y
        else:
            raise LuaRpcError(
                "TOGGLE_PLOT 必须提供 plot_index 或 (x, y) 坐标",
                code="INVALID_PARAMS",
            )
    elif norm_op in ("ADD_SPECIALIST", "REMOVE_SPECIALIST"):
        norm_building, bld_live = _require_building_key_or_id(building, "building")
        live_params.update(bld_live)
    elif norm_op == "SET_FOCUS":
        norm_focus = _require_focus_key_or_id(focus_type)
        live_params["focus_type"] = norm_focus
    elif norm_op == "SET_AVOID_GROWTH":
        norm_avoid_growth = _require_bool(avoid_growth, "avoid_growth")
        live_params["avoid_growth"] = norm_avoid_growth
    elif norm_op == "SET_MANUAL_SPECIALISTS":
        norm_enabled = _require_bool(enabled, "enabled")
        live_params["enabled"] = norm_enabled
    # RESET_CITIZENS / REMOVE_SLACKER 无需额外参数

    guard_res = await runtime._guard_write_action(
        tool_name="manage_city_citizens",
        risk_category=None,
        canonical_params=live_params,
        confirm_token=None,
        action_summary=f"对城市(id={cid}) 执行市民微操 {norm_op}",
        preview_details=live_params,
    )
    if guard_res is not None:
        return guard_res  # type: ignore[return-value]

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.manage_city_citizens(
            city_id=cid,
            operation=norm_op,
            plot_index=norm_plot_index,
            x=norm_x,
            y=norm_y,
            building=norm_building,
            focus_type=norm_focus,
            avoid_growth=norm_avoid_growth,
            enabled=norm_enabled,
        ),
        live_method="manage_city_citizens",
        live_params=live_params,
        normalizer_fn=runtime.normalizer.normalize_manage_city_citizens_result,
    )


async def rt_manage_city_queue_and_buildings(
    runtime: Any,
    *,
    city_id: int,
    operation: CityQueueBuildingOperationLiteral,
    queue_index: int | None = None,
    building: str | int | None = None,
    confirm_token: str | None = None,
) -> ManageCityQueueBuildingResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
    """双模编辑城市生产队列或出售建筑；`SELL_BUILDING` 强制走 `CITY_DESTRUCTIVE` 两步确认。"""
    cid = _require_strict_int(city_id, "city_id")
    norm_op = _require_enum_str(operation, "operation", _VALID_QUEUE_BUILDING_OPERATIONS)

    live_params: dict[str, Any] = {
        "city_id": cid,
        "operation": norm_op,
    }
    norm_queue_index: int | None = None
    norm_building: str | int | None = None
    is_high_risk = norm_op == "SELL_BUILDING"
    preview_details: dict[str, Any] = {
        "city_id": cid,
        "operation": norm_op,
    }
    summary = f"对城市(id={cid}) 执行队列/建筑操作 {norm_op}"

    if norm_op in ("POP_QUEUE_ITEM", "SWAP_QUEUE_ITEM"):
        norm_queue_index = _require_strict_int(queue_index, "queue_index")
        if norm_queue_index < 0:
            raise LuaRpcError(
                f"参数 queue_index 必须 >= 0，收到 {norm_queue_index}",
                code="INVALID_PARAMS",
                details={"param": "queue_index", "value": norm_queue_index},
            )
        live_params["queue_index"] = norm_queue_index
        preview_details["queue_index"] = norm_queue_index
    elif norm_op == "SELL_BUILDING":
        norm_building, bld_live = _require_building_key_or_id(building, "building")
        live_params.update(bld_live)
        preview_details["building"] = norm_building
        summary = f"出售城市(id={cid}) 建筑 {norm_building}"
        try:
            detail = await runtime.get_city_detail(city_id=cid, include_purchasable=False)
            preview_details["city_name"] = detail.city.name
            summary = f"出售城市 {detail.city.name}(id={cid}) 中的建筑 {norm_building}"
        except Civ5McpError as exc:
            logger.debug("SELL_BUILDING 预检城市详情失败（忽略继续签发确认）: %s", exc)

    guard_res = await runtime._guard_write_action(
        tool_name="manage_city_queue_and_buildings",
        risk_category="CITY_DESTRUCTIVE" if is_high_risk else None,
        canonical_params={
            "city_id": cid,
            "operation": norm_op,
            "queue_index": norm_queue_index,
            "building": norm_building,
        },
        confirm_token=confirm_token,
        action_summary=summary,
        preview_details=preview_details,
    )
    if guard_res is not None:
        return guard_res

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.manage_city_queue_and_buildings(
            city_id=cid,
            operation=norm_op,
            queue_index=norm_queue_index,
            building=norm_building,
        ),
        live_method="manage_city_queue_and_buildings",
        live_params=live_params,
        normalizer_fn=runtime.normalizer.normalize_manage_city_queue_building_result,
    )


__all__: list[str] = [
    "rt_get_city_citizens",
    "rt_get_city_production_options",
    "rt_get_pending_city_capture",
    "rt_manage_city_citizens",
    "rt_manage_city_queue_and_buildings",
    "rt_manage_city_status",
    "rt_resolve_city_capture",
]

"""双模运行时域扩展：全图探索、元数据、通知/科技树与全量单位任务（`M2V2-WPA`）。

模块职责：
    作为 `Civ5BridgeRuntime` 的私有业务域协作模块，承接 `M2V2-WPA` 新增 5 项接口的
    前置参数校验、高危写操作两步 `confirm_token` 守卫（复用 `runtime._guard_write_action`）
    与 `LIVE` / `MOCK` 双模分发（复用 `runtime._dispatch_call`）。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R05 / M2-R06）：
    - 仅允许依赖 Python 标准库（严禁 `sqlite3`）、`civ5_agent_console.schemas` 及同包 `.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`httpx`、`anyio`、`server`、`cli` 或 `_oracle_cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

import logging
import math
from typing import Any, get_args

from civ5_agent_console.schemas import (
    ConfirmRequiredDTO,
    ExploredMapDTO,
    GameMetadataDTO,
    NotificationsDTO,
    ReadOnlyBlockedDTO,
    RiskCategoryLiteral,
    TechTreeDTO,
    UnitMissionCategoryLiteral,
    UnitMissionResultDTO,
)

from .errors import LuaRpcError

logger = logging.getLogger(__name__)

_VALID_UNIT_MISSION_CATEGORIES: frozenset[str] = frozenset(get_args(UnitMissionCategoryLiteral))

_TARGETED_UNIT_MISSIONS: frozenset[str] = frozenset(
    {
        "SWAP_UNITS",
        "REBASE",
        "AIR_SWEEP",
        "NUKE",
        "PARADROP",
        "AIRLIFT",
        "EMBARK",
    }
)

_HIGH_RISK_UNIT_MISSIONS: frozenset[str] = frozenset(
    {
        "FOUND_CITY",
        "DELETE",
        "NUKE",
        "GIFT_UNIT",
    }
)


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
    """校验可选参数为 `None` 或非布尔整数，否则抛出 `LuaRpcError(code='INVALID_PARAMS')`。"""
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


def _require_optional_non_empty_str(value: Any, name: str) -> str | None:
    """校验可选参数为 `None` 或非空字符串，否则抛出 `LuaRpcError(code='INVALID_PARAMS')`。"""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise LuaRpcError(
            f"参数 {name} 必须为非空字符串，收到 {type(value).__name__}: {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    return value.strip()


def _require_optional_positive_float(value: Any, name: str) -> float | None:
    """校验可选参数为 `None` 或大于 0 的有限浮点数。"""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LuaRpcError(
            f"参数 {name} 必须为大于 0 的有限数值，收到 {type(value).__name__}: {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    num = float(value)
    if math.isnan(num) or math.isinf(num) or num <= 0.0:
        raise LuaRpcError(
            f"参数 {name} 必须为大于 0 的有限数值，收到 {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    return num


async def rt_get_game_metadata(runtime: Any) -> GameMetadataDTO:
    """双模查询对局静态与半静态元数据快照（AI 回合放行）。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_game_metadata(),
        live_method="get_game_metadata",
        live_params=None,
        normalizer_fn=runtime.normalizer.normalize_game_metadata,
    )


async def rt_get_explored_map(
    runtime: Any,
    *,
    page: int = 1,
    page_size: int = 200,
    x1: int | None = None,
    y1: int | None = None,
    x2: int | None = None,
    y2: int | None = None,
    only_visible: bool = False,
) -> ExploredMapDTO:
    """双模分页/矩形窗查询已探索地图快照（AI 回合放行，严守分页安全阀与迷雾红线）。"""
    p = _require_strict_int(page, "page")
    if p < 1:
        raise LuaRpcError(
            f"参数 page 必须 >= 1，收到 {p}",
            code="INVALID_PARAMS",
            details={"param": "page", "value": p},
        )

    ps = _require_strict_int(page_size, "page_size")
    max_ps = runtime.config.explored_map_max_page_size
    if ps < 1 or ps > max_ps:
        raise LuaRpcError(
            f"参数 page_size 必须位于 [1, {max_ps}]，收到 {ps}",
            code="INVALID_PARAMS",
            details={"param": "page_size", "value": ps, "max_page_size": max_ps},
        )

    ov = _require_bool(only_visible, "only_visible")

    rx1 = _require_optional_strict_int(x1, "x1")
    ry1 = _require_optional_strict_int(y1, "y1")
    rx2 = _require_optional_strict_int(x2, "x2")
    ry2 = _require_optional_strict_int(y2, "y2")
    rect_vals = (rx1, ry1, rx2, ry2)
    has_any_rect = any(v is not None for v in rect_vals)
    if has_any_rect and not all(v is not None for v in rect_vals):
        raise LuaRpcError(
            "矩形窗口参数 x1, y1, x2, y2 必须同时提供或同时省略",
            code="INVALID_PARAMS",
            details={"x1": rx1, "y1": ry1, "x2": rx2, "y2": ry2},
        )

    live_params: dict[str, Any] = {
        "page": p,
        "page_size": ps,
        "only_visible": ov,
    }
    if has_any_rect:
        live_params["x1"] = rx1
        live_params["y1"] = ry1
        live_params["x2"] = rx2
        live_params["y2"] = ry2

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_explored_map(
            page=p,
            page_size=ps,
            x1=rx1,
            y1=ry1,
            x2=rx2,
            y2=ry2,
            only_visible=ov,
        ),
        live_method="get_explored_map",
        live_params=live_params,
        normalizer_fn=runtime.normalizer.normalize_explored_map,
    )


async def rt_get_notifications(runtime: Any) -> NotificationsDTO:
    """双模查询本回合右侧事件通知流（AI 回合放行）。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_notifications(),
        live_method="get_notifications",
        live_params=None,
        normalizer_fn=runtime.normalizer.normalize_notifications,
    )


async def rt_get_tech_tree(runtime: Any) -> TechTreeDTO:
    """双模查询完整科技树 DAG 快照（AI 回合放行，`LIVE` 经自动分片拼装）。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_tech_tree(),
        live_method="get_tech_tree",
        live_params=None,
        normalizer_fn=runtime.normalizer.normalize_tech_tree,
    )


async def rt_execute_unit_mission(
    runtime: Any,
    *,
    unit_id: int,
    mission_category: UnitMissionCategoryLiteral,
    target_x: int | None = None,
    target_y: int | None = None,
    build_type: str | None = None,
    allow_declare_war: bool = False,
    settle_delay_sec: float | None = None,
    confirm_token: str | None = None,
) -> UnitMissionResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
    """双模执行全量 31 类单位扩展任务（含前置校验、只读拦截与高危两步确认）。

    高危二次确认策略：
        当 `mission_category` 属于 `{"FOUND_CITY", "DELETE", "NUKE", "GIFT_UNIT"}` 或
        `allow_declare_war=True` 时，经 `runtime._guard_write_action` 触发两步 `confirm_token`；
        其余常规任务通过 `--read-only` 校验后直接下发执行。
    """
    uid = _require_strict_int(unit_id, "unit_id")

    if not isinstance(mission_category, str) or mission_category not in _VALID_UNIT_MISSION_CATEGORIES:
        raise LuaRpcError(
            f"参数 mission_category 非法：{mission_category!r}，允许值为 31 项标准单位任务枚举",
            code="INVALID_PARAMS",
            details={
                "param": "mission_category",
                "value": repr(mission_category),
                "allowed": sorted(_VALID_UNIT_MISSION_CATEGORIES),
            },
        )
    cat: UnitMissionCategoryLiteral = mission_category  # type: ignore[assignment]

    tx = _require_optional_strict_int(target_x, "target_x")
    ty = _require_optional_strict_int(target_y, "target_y")
    btype = _require_optional_non_empty_str(build_type, "build_type")
    allow_war = _require_bool(allow_declare_war, "allow_declare_war")
    delay = _require_optional_positive_float(settle_delay_sec, "settle_delay_sec")

    if cat == "BUILD_IMPROVEMENT" and btype is None:
        raise LuaRpcError(
            "执行 BUILD_IMPROVEMENT 必须提供非空 build_type",
            code="INVALID_PARAMS",
            details={"param": "build_type", "mission_category": cat},
        )

    if cat in _TARGETED_UNIT_MISSIONS and (tx is None or ty is None):
        raise LuaRpcError(
            f"执行定向任务 {cat} 必须同时提供整数 target_x 与 target_y",
            code="INVALID_PARAMS",
            details={"mission_category": cat, "target_x": tx, "target_y": ty},
        )

    is_high_risk = allow_war or (cat in _HIGH_RISK_UNIT_MISSIONS)
    risk_category: RiskCategoryLiteral | None = None
    action_summary = f"对单位 {uid} 执行任务 {cat}"
    preview_details: dict[str, Any] = {
        "unit_id": uid,
        "mission_category": cat,
        "allow_declare_war": allow_war,
    }
    if tx is not None and ty is not None:
        preview_details["target_x"] = tx
        preview_details["target_y"] = ty
    if btype is not None:
        preview_details["build_type"] = btype

    if is_high_risk:
        risk_category = "DECLARE_WAR" if allow_war else "UNIT_MISSION_HIGH_RISK"
        # best-effort 读取单位摘要以丰富人类/AI 复核预览，失败不阻断令牌签发
        try:
            overview = await runtime.get_turn_overview()
            matched_unit = next((u for u in overview.our_units if u.unit_id == uid), None)
            if matched_unit is not None:
                preview_details["unit_type"] = matched_unit.unit_type
                preview_details["unit_name"] = matched_unit.name
                preview_details["unit_x"] = matched_unit.x
                preview_details["unit_y"] = matched_unit.y
        except Exception as exc:  # noqa: BLE001 - best-effort 预检失败降级记录 debug
            logger.debug("execute_unit_mission 高危预检获取单位摘要降级: %s", exc)

        if allow_war:
            action_summary = (
                f"高危宣战风险：单位 {uid} 执行 {cat}（allow_declare_war=True）"
                + (f"，目标 ({tx}, {ty})" if tx is not None and ty is not None else "")
            )
        else:
            action_summary = (
                f"高危不可逆单位任务：单位 {uid} 执行 {cat}"
                + (f"，目标 ({tx}, {ty})" if tx is not None and ty is not None else "")
            )

    canonical_params: dict[str, Any] = {
        "unit_id": uid,
        "mission_category": cat,
        "target_x": tx,
        "target_y": ty,
        "build_type": btype,
        "allow_declare_war": allow_war,
    }
    guard_res = await runtime._guard_write_action(
        tool_name="execute_unit_mission",
        risk_category=risk_category,
        canonical_params=canonical_params,
        confirm_token=confirm_token,
        action_summary=action_summary,
        preview_details=preview_details,
    )
    if guard_res is not None:
        return guard_res

    live_params: dict[str, Any] = {
        "unit_id": uid,
        "mission_category": cat,
        "allow_declare_war": allow_war,
    }
    if tx is not None:
        live_params["target_x"] = tx
    if ty is not None:
        live_params["target_y"] = ty
    if btype is not None:
        live_params["build_type"] = btype
    if delay is not None:
        live_params["settle_delay_sec"] = delay

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.execute_unit_mission(
            unit_id=uid,
            mission_category=cat,
            target_x=tx,
            target_y=ty,
            build_type=btype,
            allow_declare_war=allow_war,
        ),
        live_method="execute_unit_mission",
        live_params=live_params,
        normalizer_fn=runtime.normalizer.normalize_unit_mission_result,
    )


__all__ = [
    "rt_execute_unit_mission",
    "rt_get_explored_map",
    "rt_get_game_metadata",
    "rt_get_notifications",
    "rt_get_tech_tree",
]

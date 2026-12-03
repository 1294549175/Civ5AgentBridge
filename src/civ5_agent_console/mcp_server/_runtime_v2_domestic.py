"""双模运行时域扩展：宗教全系统、意识形态与非议会类硬阻塞闭环（`M2V2-WPC`）。

模块职责：
    作为 `Civ5BridgeRuntime` 的私有业务域协作模块，承接 `M2V2-WPC` 新增 8 项接口的
    前置参数校验、M1 真实键名对齐、`--read-only` 一级拦截、意识形态革命
    `IDEOLOGY_REVOLUTION` 两步 `confirm_token` 守卫（复用 `runtime._guard_write_action`）
    以及 `LIVE` / `MOCK` 双模分发（复用 `runtime._dispatch_call`）。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R05 / M2-R06）：
    - 仅允许依赖 Python 标准库（严禁 `sqlite3`）、`civ5_agent_console.schemas` 及同包 `.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`httpx`、`anyio`、`server`、`cli` 或 `_oracle_cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

import logging
from typing import Any, get_args

from civ5_agent_console.schemas import (
    ArchaeologyChoiceNameLiteral,
    ChooseArchaeologyResultDTO,
    ChooseGreatPersonResultDTO,
    ChooseIdeologyResultDTO,
    ConfirmRequiredDTO,
    FoundOrEnhanceReligionResultDTO,
    FoundPantheonResultDTO,
    GreatPersonSourceLiteral,
    IdeologyAndSpecialChoicesDTO,
    ReadOnlyBlockedDTO,
    ReligionActionModeLiteral,
    ReligionOverviewDTO,
    SetFaithPurchasePrefResultDTO,
)

from .errors import Civ5McpError, LuaRpcError

logger = logging.getLogger(__name__)

_VALID_RELIGION_MODES: frozenset[str] = frozenset(get_args(ReligionActionModeLiteral))
_VALID_GP_SOURCES: frozenset[str] = frozenset(get_args(GreatPersonSourceLiteral))
_VALID_ARCHAEOLOGY_NAMES: frozenset[str] = frozenset(get_args(ArchaeologyChoiceNameLiteral))

_FAITH_PURCHASE_CANONICAL: dict[str, str] = {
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


def _require_optional_strict_int(value: Any, name: str) -> int | None:
    """校验可选参数为 `None` 或非布尔整数。"""
    if value is None:
        return None
    return _require_strict_int(value, name)


def _require_bool(value: Any, name: str) -> bool:
    """校验参数为布尔值，否则抛出 `LuaRpcError(code='INVALID_PARAMS')`。"""
    if not isinstance(value, bool):
        raise LuaRpcError(
            f"参数 {name} 必须为布尔值，收到 {type(value).__name__}: {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    return value


def _require_identifier(value: Any, name: str) -> str | int:
    """校验标识符参数为非空字符串或非负严格整数（拒绝 `bool`、负数或空白串）。"""
    if isinstance(value, bool):
        raise LuaRpcError(
            f"参数 {name} 必须为非空字符串或非负整数 ID，收到 bool: {value!r}",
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
        return value
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise LuaRpcError(
        f"参数 {name} 必须为非空字符串或非负整数 ID，收到 {type(value).__name__}: {value!r}",
        code="INVALID_PARAMS",
        details={"param": name, "value": repr(value)},
    )


def _require_optional_identifier(value: Any, name: str) -> str | int | None:
    """校验可选标识符参数为 `None`、非空字符串或非负严格整数。"""
    if value is None:
        return None
    return _require_identifier(value, name)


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


def _normalize_faith_purchase_type(value: Any) -> str:
    """归一化自动信仰购买偏好类型（兼容简写与引擎全称枚举名）。"""
    if not isinstance(value, str) or not value.strip():
        raise LuaRpcError(
            f"参数 purchase_type 必须为非空字符串，收到 {type(value).__name__}: {value!r}",
            code="INVALID_PARAMS",
            details={"param": "purchase_type", "value": repr(value)},
        )
    norm = _FAITH_PURCHASE_CANONICAL.get(value.strip().upper())
    if norm is None:
        raise LuaRpcError(
            f"不支持的 purchase_type: {value!r}，允许值: NONE / SAVE_PROPHET / UNIT / BUILDING",
            code="INVALID_PARAMS",
            details={"param": "purchase_type", "value": value},
        )
    return norm


def _normalize_archaeology_choice(value: Any) -> int | str:
    """校验考古发掘抉择参数为整数 `1..5` 或 5 类合法语义名称之一。"""
    if isinstance(value, bool):
        raise LuaRpcError(
            f"参数 choice 必须为 1..5 整数或合法语义名，收到 bool: {value!r}",
            code="INVALID_PARAMS",
            details={"param": "choice", "value": repr(value)},
        )
    if isinstance(value, int):
        if 1 <= value <= 5:
            return value
        raise LuaRpcError(
            f"参数 choice 整数范围必须为 1..5，收到 {value}",
            code="INVALID_PARAMS",
            details={"param": "choice", "value": value},
        )
    if isinstance(value, str) and value.strip():
        norm = value.strip().upper()
        if norm in _VALID_ARCHAEOLOGY_NAMES:
            return norm
    raise LuaRpcError(
        f"无效的考古抉择 choice: {value!r}，允许值: 1..5 或 {sorted(_VALID_ARCHAEOLOGY_NAMES)}",
        code="INVALID_PARAMS",
        details={"param": "choice", "value": repr(value)},
    )


# ---------------------------------------------------------------------------
# 1 ~ 2. 只读查询双模分发（AI 回合白名单放行）
# ---------------------------------------------------------------------------


async def rt_get_religion_overview(runtime: Any) -> ReligionOverviewDTO:
    """双模查询完整宗教全系统态势总览（AI 回合白名单放行）。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_religion_overview(),
        live_method="get_religion_overview",
        live_params={},
        normalizer_fn=runtime.normalizer.normalize_religion_overview,
    )


async def rt_get_ideology_and_special_choices(runtime: Any) -> IdeologyAndSpecialChoicesDTO:
    """双模查询意识形态首立/革命预测、三类伟人候选项与考古抉择（AI 回合白名单放行）。"""
    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.get_ideology_and_special_choices(),
        live_method="get_ideology_and_special_choices",
        live_params={},
        normalizer_fn=runtime.normalizer.normalize_ideology_and_special_choices,
    )


# ---------------------------------------------------------------------------
# 3 ~ 8. 写执行双模分发（含 --read-only 拦截与意识形态革命 confirm_token 守卫）
# ---------------------------------------------------------------------------


async def rt_found_pantheon(
    runtime: Any,
    *,
    belief: str | int,
) -> FoundPantheonResultDTO | ReadOnlyBlockedDTO:
    """双模创立万神殿（仅受 `--read-only` 一级拦截，可写模式下直通解阻）。"""
    clean_belief = _require_identifier(belief, "belief")

    guard_res = await runtime._guard_write_action(
        tool_name="found_pantheon",
        risk_category=None,
        canonical_params={"belief": clean_belief},
        confirm_token=None,
        action_summary=f"创立万神殿信条 {clean_belief}",
        preview_details={"belief": clean_belief},
    )
    if guard_res is not None:
        return guard_res

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.found_pantheon(belief=clean_belief),
        live_method="found_pantheon",
        live_params={"belief": clean_belief},
        normalizer_fn=runtime.normalizer.normalize_found_pantheon_result,
    )


async def rt_found_or_enhance_religion(
    runtime: Any,
    *,
    mode: ReligionActionModeLiteral,
    religion: str | int | None = None,
    custom_name: str | None = None,
    pantheon_belief: str | int | None = None,
    founder_belief: str | int | None = None,
    follower_belief: str | int | None = None,
    bonus_belief: str | int | None = None,
    enhancer_belief: str | int | None = None,
    reformation_belief: str | int | None = None,
    city_x: int | None = None,
    city_y: int | None = None,
) -> FoundOrEnhanceReligionResultDTO | ReadOnlyBlockedDTO:
    """双模执行创立宗教（FOUND）、强化宗教（ENHANCE）或添加改革信条（REFORMATION）。

    为什么要按模式严格校验字段：
        严格对齐 `CAB_Executor_Domestic.lua` 真实入参契约，在进入 SQLite IPC 前即拦截
        缺漏的必填信条/宗教标识符或不成对的 `(city_x, city_y)` 坐标。
    """
    norm_mode = _require_enum_str(mode, "mode", _VALID_RELIGION_MODES)
    clean_religion = _require_optional_identifier(religion, "religion")
    clean_pantheon = _require_optional_identifier(pantheon_belief, "pantheon_belief")
    clean_founder = _require_optional_identifier(founder_belief, "founder_belief")
    clean_follower = _require_optional_identifier(follower_belief, "follower_belief")
    clean_bonus = _require_optional_identifier(bonus_belief, "bonus_belief")
    clean_enhancer = _require_optional_identifier(enhancer_belief, "enhancer_belief")
    clean_reformation = _require_optional_identifier(reformation_belief, "reformation_belief")
    cx = _require_optional_strict_int(city_x, "city_x")
    cy = _require_optional_strict_int(city_y, "city_y")
    if (cx is None) != (cy is None):
        raise LuaRpcError(
            "参数 city_x 与 city_y 必须同时传入或同时省略",
            code="INVALID_PARAMS",
            details={"city_x": cx, "city_y": cy},
        )
    if custom_name is not None and not isinstance(custom_name, str):
        raise LuaRpcError(
            f"参数 custom_name 必须为字符串或 None，收到 {type(custom_name).__name__}",
            code="INVALID_PARAMS",
            details={"param": "custom_name"},
        )

    if norm_mode == "FOUND":
        if clean_religion is None or clean_founder is None or clean_follower is None:
            raise LuaRpcError(
                "FOUND 模式必须提供 religion、founder_belief 与 follower_belief",
                code="INVALID_PARAMS",
                details={"mode": norm_mode},
            )
    elif norm_mode == "ENHANCE":
        if clean_follower is None or clean_enhancer is None:
            raise LuaRpcError(
                "ENHANCE 模式必须提供 follower_belief 与 enhancer_belief",
                code="INVALID_PARAMS",
                details={"mode": norm_mode},
            )
    elif norm_mode == "REFORMATION":
        if clean_reformation is None:
            raise LuaRpcError(
                "REFORMATION 模式必须提供 reformation_belief",
                code="INVALID_PARAMS",
                details={"mode": norm_mode},
            )

    live_params: dict[str, Any] = {"mode": norm_mode}
    if clean_religion is not None:
        live_params["religion"] = clean_religion
    if custom_name is not None:
        live_params["custom_name"] = custom_name
    if clean_pantheon is not None:
        live_params["pantheon_belief"] = clean_pantheon
    if clean_founder is not None:
        live_params["founder_belief"] = clean_founder
    if clean_follower is not None:
        live_params["follower_belief"] = clean_follower
    if clean_bonus is not None:
        live_params["bonus_belief"] = clean_bonus
    if clean_enhancer is not None:
        live_params["enhancer_belief"] = clean_enhancer
    if clean_reformation is not None:
        live_params["reformation_belief"] = clean_reformation
    if cx is not None and cy is not None:
        live_params["city_x"] = cx
        live_params["city_y"] = cy

    guard_res = await runtime._guard_write_action(
        tool_name="found_or_enhance_religion",
        risk_category=None,
        canonical_params=live_params,
        confirm_token=None,
        action_summary=f"执行宗教操作 {norm_mode}",
        preview_details=dict(live_params),
    )
    if guard_res is not None:
        return guard_res

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.found_or_enhance_religion(
            mode=norm_mode,  # type: ignore[arg-type]
            religion=clean_religion,
            custom_name=custom_name,
            pantheon_belief=clean_pantheon,
            founder_belief=clean_founder,
            follower_belief=clean_follower,
            bonus_belief=clean_bonus,
            enhancer_belief=clean_enhancer,
            reformation_belief=clean_reformation,
            city_x=cx,
            city_y=cy,
        ),
        live_method="found_or_enhance_religion",
        live_params=live_params,
        normalizer_fn=runtime.normalizer.normalize_found_or_enhance_religion_result,
    )


async def rt_set_faith_purchase_preference(
    runtime: Any,
    *,
    purchase_type: str,
    item: str | int | None = None,
) -> SetFaithPurchasePrefResultDTO | ReadOnlyBlockedDTO:
    """双模设置自动信仰购买偏好（NONE / SAVE_PROPHET / UNIT / BUILDING）。"""
    norm_type = _normalize_faith_purchase_type(purchase_type)
    clean_item = _require_optional_identifier(item, "item")
    if norm_type in {"UNIT", "BUILDING"} and clean_item is None:
        raise LuaRpcError(
            f"purchase_type={norm_type} 时必须提供目标 item（单位或建筑标识符）",
            code="INVALID_PARAMS",
            details={"purchase_type": norm_type},
        )

    live_params: dict[str, Any] = {"purchase_type": norm_type}
    if clean_item is not None:
        live_params["item"] = clean_item

    guard_res = await runtime._guard_write_action(
        tool_name="set_faith_purchase_preference",
        risk_category=None,
        canonical_params=live_params,
        confirm_token=None,
        action_summary=f"设置自动信仰购买偏好为 {norm_type}（item={clean_item}）",
        preview_details=dict(live_params),
    )
    if guard_res is not None:
        return guard_res

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.set_faith_purchase_preference(
            purchase_type=norm_type,
            item=clean_item,
        ),
        live_method="set_faith_purchase_preference",
        live_params=live_params,
        normalizer_fn=runtime.normalizer.normalize_set_faith_purchase_pref_result,
    )


async def rt_choose_ideology(
    runtime: Any,
    *,
    ideology: str | int | None = None,
    is_revolution: bool = False,
    confirm_token: str | None = None,
) -> ChooseIdeologyResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
    """双模首次选择意识形态或在高不满度下革命切换意识形态。

    安全策略：
        当 `is_revolution=True` 时，由于革命将触发无政府停摆与信条损失，强制触发
        `IDEOLOGY_REVOLUTION` 两步 `confirm_token` 确认并附带公众舆论与代价预览；
        当 `is_revolution=False` 时，仅受 `--read-only` 一级拦截。
    """
    rev_flag = _require_bool(is_revolution, "is_revolution")
    clean_ideology = _require_optional_identifier(ideology, "ideology")
    if (not rev_flag) and clean_ideology is None:
        raise LuaRpcError(
            "首次选择意识形态（is_revolution=False）时必须提供 ideology 参数",
            code="INVALID_PARAMS",
            details={"is_revolution": rev_flag},
        )

    canonical_params: dict[str, Any] = {
        "ideology": clean_ideology,
        "is_revolution": rev_flag,
    }
    preview_details: dict[str, Any] = dict(canonical_params)
    summary = (
        f"发动意识形态革命切换（target={clean_ideology or 'PUBLIC_OPINION_PREFERRED'}）"
        if rev_flag
        else f"首次选择意识形态 {clean_ideology}"
    )

    if rev_flag:
        try:
            choices = await rt_get_ideology_and_special_choices(runtime)
            ideo = choices.ideology
            rev = ideo.revolution
            preview_details.update(
                {
                    "current_ideology_type": ideo.current_ideology_type,
                    "preferred_ideology_type": rev.preferred_ideology_type,
                    "public_opinion_type": rev.public_opinion_type,
                    "public_opinion_unhappiness": rev.public_opinion_unhappiness,
                    "anarchy_turns": rev.anarchy_turns,
                    "current_tenets_count": rev.current_tenets_count,
                    "tenets_lost": rev.tenets_lost,
                }
            )
            summary = (
                f"发动意识形态革命：{ideo.current_ideology_type or 'UNKNOWN'} -> "
                f"{rev.preferred_ideology_type or clean_ideology or 'UNKNOWN'}"
                f"（预计无政府 {rev.anarchy_turns} 回合，损失 {rev.tenets_lost} 条信条）"
            )
        except Civ5McpError as exc:
            logger.debug("choose_ideology 预检意识形态革命详情失败（忽略继续签发确认）: %s", exc)

    guard_res = await runtime._guard_write_action(
        tool_name="choose_ideology",
        risk_category="IDEOLOGY_REVOLUTION" if rev_flag else None,
        canonical_params=canonical_params,
        confirm_token=confirm_token,
        action_summary=summary,
        preview_details=preview_details,
    )
    if guard_res is not None:
        return guard_res

    live_params: dict[str, Any] = {"is_revolution": rev_flag}
    if clean_ideology is not None:
        live_params["ideology"] = clean_ideology

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.choose_ideology(
            ideology=clean_ideology,
            is_revolution=rev_flag,
        ),
        live_method="choose_ideology",
        live_params=live_params,
        normalizer_fn=runtime.normalizer.normalize_choose_ideology_result,
    )


async def rt_choose_free_great_person(
    runtime: Any,
    *,
    unit_type: str | int,
    source_kind: GreatPersonSourceLiteral | None = None,
) -> ChooseGreatPersonResultDTO | ReadOnlyBlockedDTO:
    """双模选择自由 / 信仰 / 玛雅长计历伟人并解除对应阻塞。"""
    clean_unit = _require_identifier(unit_type, "unit_type")
    norm_source: GreatPersonSourceLiteral | None = None
    if source_kind is not None:
        norm_source = _require_enum_str(source_kind, "source_kind", _VALID_GP_SOURCES)  # type: ignore[assignment]

    live_params: dict[str, Any] = {"unit_type": clean_unit}
    if norm_source is not None:
        live_params["source_kind"] = norm_source

    guard_res = await runtime._guard_write_action(
        tool_name="choose_free_great_person",
        risk_category=None,
        canonical_params=live_params,
        confirm_token=None,
        action_summary=f"选择伟人 {clean_unit}（source_kind={norm_source or 'AUTO'}）",
        preview_details=dict(live_params),
    )
    if guard_res is not None:
        return guard_res

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.choose_free_great_person(
            unit_type=clean_unit,
            source_kind=norm_source,
        ),
        live_method="choose_free_great_person",
        live_params=live_params,
        normalizer_fn=runtime.normalizer.normalize_choose_great_person_result,
    )


async def rt_choose_archaeology_action(
    runtime: Any,
    *,
    choice: int | str,
    plot_x: int | None = None,
    plot_y: int | None = None,
    unit_id: int | None = None,
) -> ChooseArchaeologyResultDTO | ReadOnlyBlockedDTO:
    """双模提交考古发掘抉择（1..5 或语义名）并解除考古阻塞。"""
    clean_choice = _normalize_archaeology_choice(choice)
    px = _require_optional_strict_int(plot_x, "plot_x")
    py = _require_optional_strict_int(plot_y, "plot_y")
    if (px is None) != (py is None):
        raise LuaRpcError(
            "参数 plot_x 与 plot_y 必须同时传入或同时省略",
            code="INVALID_PARAMS",
            details={"plot_x": px, "plot_y": py},
        )
    uid = _require_optional_strict_int(unit_id, "unit_id")

    live_params: dict[str, Any] = {"choice": clean_choice}
    if px is not None and py is not None:
        live_params["plot_x"] = px
        live_params["plot_y"] = py
    if uid is not None:
        live_params["unit_id"] = uid

    guard_res = await runtime._guard_write_action(
        tool_name="choose_archaeology_action",
        risk_category=None,
        canonical_params=live_params,
        confirm_token=None,
        action_summary=f"提交考古发掘抉择 {clean_choice}",
        preview_details=dict(live_params),
    )
    if guard_res is not None:
        return guard_res

    return await runtime._dispatch_call(
        mock_fn=lambda sb: sb.choose_archaeology_action(
            choice=clean_choice,
            plot_x=px,
            plot_y=py,
            unit_id=uid,
        ),
        live_method="choose_archaeology_action",
        live_params=live_params,
        normalizer_fn=runtime.normalizer.normalize_choose_archaeology_result,
    )


__all__: list[str] = [
    "rt_choose_archaeology_action",
    "rt_choose_free_great_person",
    "rt_choose_ideology",
    "rt_found_or_enhance_religion",
    "rt_found_pantheon",
    "rt_get_ideology_and_special_choices",
    "rt_get_religion_overview",
    "rt_set_faith_purchase_preference",
]

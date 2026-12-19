"""离线同构 MOCK 沙盘域扩展：主外交、双边交易、AI 外交弹窗与城邦外交（`M2V2-WPD`）。

模块职责：
    作为 `OfflineCiv5Sandbox` 的私有业务域协作模块，承接 `M2V2-WPD` 新增 7 项接口的
    有状态离线推演与规则联动，并将状态持久化在 `sandbox._v2_extensions["diplomacy"]` 中，
    确保 `save_turn_snapshot` / `load_turn_snapshot`（`civ5_snapshot_v3`）100% 无损往返：
    1. `get_diplomacy_overview`（严守迷雾零泄露：未遇主要文明不导出；领袖界面态自动跳过 ScratchDeal）；
    2. `get_pending_diplo_prompt`（实时返回挂起 AI 弹窗、报价单与合法回应列表）；
    3. `get_city_states_overview`（严守迷雾零泄露：未遇城邦不导出，未遇主要文明盟友严格脱敏为 `UNMET`）；
    4. `propose_or_execute_deal`（询价评估无副作用；成交真实结算金币/条约/停战并写入 `current_deals`）；
    5. `execute_diplomacy_action`（宣战联动 `sandbox._war_teams`、宣友、谴责、索贡、共战邀约、分享密谋、外交质询）；
    6. `respond_to_diplo_prompt`（支持 AI 弹窗应答与交易结算，退出时清空弹窗态）；
    7. `execute_city_state_action`（10 类城邦操作全覆盖：送金/送兵/改良/保护/撤保/勒索/买断/停战/禁赠兵）。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R06）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas` 及同包 `.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`pydantic`、`runtime`、`server`、`cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

import copy
from typing import Any

from civ5_agent_console.schemas import (
    AvailableDiploResponseDTO,
    CityStateActionResultDTO,
    CityStateGoldGiftTierDTO,
    CityStateImprovablePlotDTO,
    CityStateInfoDTO,
    CityStateQuestDTO,
    CityStateResourceDTO,
    CityStatesOverviewDTO,
    CurrentDealDTO,
    DealItemSnapshotDTO,
    DiplomacyActionResultDTO,
    DiplomacyOverviewDTO,
    DiploPromptDetailDTO,
    MajorCivDiploDTO,
    PendingDiploPromptDTO,
    ProposeDealResultDTO,
    RespondDiploPromptResultDTO,
    ScratchDealSnapshotDTO,
    SideTradeablesDTO,
    TradeableCityDTO,
    TradeableResourceDTO,
)

from .errors import LuaRpcError

_DEFAULT_DEAL_DURATION = 30
_DEFAULT_PEACE_LENGTH = 10
_GOLD_GIFT_TIERS: tuple[tuple[int, int], ...] = (
    (250, 20),
    (500, 45),
    (1000, 95),
)

_DEAL_ITEM_TYPE_CODE: dict[str, tuple[int, str]] = {
    "GOLD": (0, "TRADE_ITEM_GOLD"),
    "GPT": (1, "TRADE_ITEM_GOLD_PER_TURN"),
    "GOLD_PER_TURN": (1, "TRADE_ITEM_GOLD_PER_TURN"),
    "RESOURCE": (2, "TRADE_ITEM_RESOURCES"),
    "CITY": (3, "TRADE_ITEM_CITIES"),
    "OPEN_BORDERS": (4, "TRADE_ITEM_OPEN_BORDERS"),
    "DEFENSIVE_PACT": (5, "TRADE_ITEM_DEFENSIVE_PACT"),
    "RESEARCH_AGREEMENT": (6, "TRADE_ITEM_RESEARCH_AGREEMENT"),
    "PEACE_TREATY": (7, "TRADE_ITEM_PEACE_TREATY"),
    "THIRD_PARTY_PEACE": (8, "TRADE_ITEM_THIRD_PARTY_PEACE"),
    "THIRD_PARTY_WAR": (9, "TRADE_ITEM_THIRD_PARTY_WAR"),
    "EMBASSY": (10, "TRADE_ITEM_ALLOW_EMBASSY"),
    "ALLOW_EMBASSY": (10, "TRADE_ITEM_ALLOW_EMBASSY"),
}


# ---------------------------------------------------------------------------
# 内部状态初始化与工具函数
# ---------------------------------------------------------------------------


def _default_diplomacy_state(sandbox: Any) -> dict[str, Any]:
    """构造默认的轻量外交与城邦离线沙盘状态（含未遇势力用于迷雾零泄露回归）。

    为什么这样做：
        使既有 `civ5_snapshot_v2` 历史快照在未显式携带 `v2_extensions["diplomacy"]` 时，
        也能开箱即用进行主外交、双边交易、AI 弹窗与城邦 10 类操作的完整同构推演。
    """
    war_teams = set(getattr(sandbox, "_war_teams", set()))
    return {
        "in_leader_view": False,
        "pending_prompt": None,
        "scratch_deal": {
            "available": False,
            "num_items": 0,
            "from_player": -1,
            "to_player": -1,
            "items": [],
            "read_error": False,
        },
        "major_civs": {
            1: {
                "player_id": 1,
                "team_id": 1,
                "name": "Rome",
                "civ_type": "CIVILIZATION_ROME",
                "leader_type": "LEADER_AUGUSTUS",
                "met": True,
                "alive": True,
                "score": 185,
                "era_id": 1,
                "approach_guess": 4,
                "approach_guess_name": "MAJOR_CIV_APPROACH_NEUTRAL",
                "opinion_modifiers": ["They covet lands that you currently own!"],
                "is_at_war": 1 in war_teams,
                "peace_treaty_turns": 0,
                "is_dof": False,
                "we_denounced_them": False,
                "they_denounced_us": False,
                "we_have_embassy_there": False,
                "they_have_embassy_here": False,
                "we_allow_open_borders": False,
                "they_allow_open_borders": False,
                "has_defensive_pact": False,
                "has_research_agreement": False,
                "gold": 420,
                "gpt": 18,
                "resources": [
                    {
                        "resource_id": 10,
                        "resource_type": "RESOURCE_WINE",
                        "usage": "LUXURY",
                        "available_quantity": 2,
                    },
                    {
                        "resource_id": 0,
                        "resource_type": "RESOURCE_IRON",
                        "usage": "STRATEGIC",
                        "available_quantity": 4,
                    },
                ],
                "cities": [
                    {
                        "city_id": 101,
                        "name": "Antium",
                        "x": 14,
                        "y": 9,
                        "revealed": True,
                        "population": 5,
                    }
                ],
            },
            2: {
                "player_id": 2,
                "team_id": 2,
                "name": "Egypt",
                "civ_type": "CIVILIZATION_EGYPT",
                "leader_type": "LEADER_RAMESSES",
                "met": True,
                "alive": True,
                "score": 210,
                "era_id": 1,
                "approach_guess": 5,
                "approach_guess_name": "MAJOR_CIV_APPROACH_FRIENDLY",
                "opinion_modifiers": ["We have traded recently."],
                "is_at_war": 2 in war_teams,
                "peace_treaty_turns": 0,
                "is_dof": True,
                "we_denounced_them": False,
                "they_denounced_us": False,
                "we_have_embassy_there": True,
                "they_have_embassy_here": True,
                "we_allow_open_borders": True,
                "they_allow_open_borders": True,
                "has_defensive_pact": False,
                "has_research_agreement": False,
                "gold": 680,
                "gpt": 26,
                "resources": [
                    {
                        "resource_id": 12,
                        "resource_type": "RESOURCE_SILK",
                        "usage": "LUXURY",
                        "available_quantity": 2,
                    }
                ],
                "cities": [],
            },
            # 未遇主要文明：严禁在 get_diplomacy_overview 中泄露，也用于验证城邦盟友脱敏
            3: {
                "player_id": 3,
                "team_id": 3,
                "name": "Japan",
                "civ_type": "CIVILIZATION_JAPAN",
                "leader_type": "LEADER_ODA",
                "met": False,
                "alive": True,
                "score": 195,
                "era_id": 1,
                "approach_guess": 3,
                "approach_guess_name": "MAJOR_CIV_APPROACH_GUARDED",
                "opinion_modifiers": [],
                "is_at_war": False,
                "peace_treaty_turns": 0,
                "is_dof": False,
                "we_denounced_them": False,
                "they_denounced_us": False,
                "we_have_embassy_there": False,
                "they_have_embassy_here": False,
                "we_allow_open_borders": False,
                "they_allow_open_borders": False,
                "has_defensive_pact": False,
                "has_research_agreement": False,
                "gold": 300,
                "gpt": 12,
                "resources": [],
                "cities": [],
            },
        },
        "current_deals": [
            {
                "deal_index": 0,
                "other_player_id": 2,
                "start_turn": max(1, int(getattr(sandbox, "_turn_number", 45)) - 5),
                "duration": _DEFAULT_DEAL_DURATION,
                "items": [
                    {
                        "item_type": 4,
                        "item_type_name": "TRADE_ITEM_OPEN_BORDERS",
                        "from_player": 0,
                        "duration": _DEFAULT_DEAL_DURATION,
                        "final_turn": max(1, int(getattr(sandbox, "_turn_number", 45)) - 5)
                        + _DEFAULT_DEAL_DURATION,
                    }
                ],
            }
        ],
        "city_states": {
            22: {
                "player_id": 22,
                "team_id": 22,
                "name": "Geneva",
                "minor_civ_type": "MINOR_CIV_GENEVA",
                "trait": "MINOR_CIV_TRAIT_RELIGIOUS",
                "personality": "MINOR_CIV_PERSONALITY_FRIENDLY",
                "met": True,
                "alive": True,
                "capital_x": 11,
                "capital_y": 6,
                "capital_revealed": True,
                "influence": 35,
                "influence_anchor": 0,
                "influence_delta_per_turn": -0.75,
                "is_at_war": 22 in war_teams,
                "is_permanent_war": False,
                "ally_player_id": 3,  # 未遇主要文明 Japan -> 必须脱敏为 UNMET
                "ally_influence": 72,
                "is_protected_by_us": False,
                "resources": [
                    {
                        "resource_id": 14,
                        "resource_type": "RESOURCE_PEARLS",
                        "usage": "LUXURY",
                        "quantity": 1,
                    }
                ],
                "active_quests": [
                    {
                        "quest_type_id": 1,
                        "quest_type_name": "MINOR_CIV_QUEST_KILL_CAMP",
                        "data1": 12,
                        "data2": 7,
                        "turns_remaining": -1,
                    }
                ],
                "can_gift_tile_improvement": True,
                "gift_tile_improvement_cost": 200,
                "improvable_plots": [
                    {"x": 12, "y": 6, "resource_type": "RESOURCE_PEARLS"},
                ],
                "can_bully_gold": True,
                "bully_gold_amount": 135,
                "can_bully_unit": True,
                "can_buyout": True,
                "buyout_cost": 500,
                "unit_spawning_disabled": False,
            },
            23: {
                "player_id": 23,
                "team_id": 23,
                "name": "Valletta",
                "minor_civ_type": "MINOR_CIV_VALLETTA",
                "trait": "MINOR_CIV_TRAIT_MILITARISTIC",
                "personality": "MINOR_CIV_PERSONALITY_HOSTILE",
                "met": True,
                "alive": True,
                "capital_x": 18,
                "capital_y": 4,
                "capital_revealed": False,  # 未探索首都坐标 -> 必须置 None
                "influence": -20,
                "influence_anchor": 0,
                "influence_delta_per_turn": 1.0,
                "is_at_war": True,
                "is_permanent_war": False,
                "ally_player_id": -1,
                "ally_influence": None,
                "is_protected_by_us": False,
                "resources": [],
                "active_quests": [],
                "can_gift_tile_improvement": False,
                "gift_tile_improvement_cost": 200,
                "improvable_plots": [],
                "can_bully_gold": False,
                "bully_gold_amount": 120,
                "can_bully_unit": False,
                "can_buyout": False,
                "buyout_cost": 0,
                "unit_spawning_disabled": False,
            },
            # 未遇城邦：严禁导出
            24: {
                "player_id": 24,
                "team_id": 24,
                "name": "Sidon",
                "minor_civ_type": "MINOR_CIV_SIDON",
                "trait": "MINOR_CIV_TRAIT_MILITARISTIC",
                "personality": "MINOR_CIV_PERSONALITY_NEUTRAL",
                "met": False,
                "alive": True,
                "capital_x": 25,
                "capital_y": 15,
                "capital_revealed": False,
                "influence": 0,
                "influence_anchor": 0,
                "influence_delta_per_turn": 0.0,
                "is_at_war": False,
                "is_permanent_war": False,
                "ally_player_id": -1,
                "ally_influence": None,
                "is_protected_by_us": False,
                "resources": [],
                "active_quests": [],
                "can_gift_tile_improvement": False,
                "gift_tile_improvement_cost": 200,
                "improvable_plots": [],
                "can_bully_gold": False,
                "bully_gold_amount": 0,
                "can_bully_unit": False,
                "can_buyout": False,
                "buyout_cost": 0,
                "unit_spawning_disabled": False,
            },
        },
        "recent_intrigue": {
            1: {"plotter_id": 2, "intrigue_type": 0},
        },
    }


def ensure_diplomacy_state(sandbox: Any) -> dict[str, Any]:
    """确保 `sandbox._v2_extensions["diplomacy"]` 已初始化并返回可变字典引用。"""
    ext = sandbox._v2_extensions
    raw = ext.get("diplomacy")
    if not isinstance(raw, dict):
        state = _default_diplomacy_state(sandbox)
        ext["diplomacy"] = state
        return state
    # 兼容 JSON 反序列化后整数键变为字符串键的情况
    for map_key in ("major_civs", "city_states", "recent_intrigue"):
        sub = raw.get(map_key)
        if isinstance(sub, dict):
            normalized_sub: dict[int, Any] = {}
            for k, v in sub.items():
                try:
                    normalized_sub[int(k)] = v
                except (TypeError, ValueError):
                    continue
            raw[map_key] = normalized_sub
    return raw


def _get_player_gold(sandbox: Any) -> int:
    """读取当前沙盘己方国库金币。"""
    econ = getattr(sandbox, "_economy", None)
    if econ is not None:
        return int(getattr(econ, "gold", 0))
    return 0


def _set_player_gold(sandbox: Any, new_gold: int) -> None:
    """更新当前沙盘己方国库金币（钳制 >= 0）。"""
    econ = getattr(sandbox, "_economy", None)
    if econ is not None:
        econ.gold = max(0, int(new_gold))


def _get_player_gpt(sandbox: Any) -> int:
    """读取当前沙盘己方每回合净金币产出。"""
    econ = getattr(sandbox, "_economy", None)
    if econ is not None:
        return max(0, int(getattr(econ, "gold_per_turn", 0)))
    return 0


def _get_met_major_civ(state: dict[str, Any], target_player_id: int) -> dict[str, Any]:
    """校验并获取已遇存活主要文明状态，非法则抛出 `LuaRpcError`。"""
    if target_player_id == 0:
        raise LuaRpcError("Cannot perform diplomacy with self", code="LUA_EXECUTION_ERROR")
    civ = state["major_civs"].get(target_player_id)
    if not isinstance(civ, dict) or not civ.get("alive", True):
        raise LuaRpcError(
            f"Target player {target_player_id} does not exist or is not alive",
            code="LUA_EXECUTION_ERROR",
        )
    if not civ.get("met", False):
        raise LuaRpcError(
            f"Have not met target civilization {target_player_id}",
            code="LUA_EXECUTION_ERROR",
        )
    return civ


def _get_met_city_state(state: dict[str, Any], minor_player_id: int) -> dict[str, Any]:
    """校验并获取已遇存活城邦状态，非法则抛出 `LuaRpcError`。"""
    cs = state["city_states"].get(minor_player_id)
    if not isinstance(cs, dict) or not cs.get("alive", True):
        raise LuaRpcError(
            f"Target city-state {minor_player_id} does not exist or is not alive",
            code="LUA_EXECUTION_ERROR",
        )
    if not cs.get("met", False):
        raise LuaRpcError(
            f"Have not met target city-state {minor_player_id}",
            code="LUA_EXECUTION_ERROR",
        )
    return cs


def _compute_friendship_level(influence: int) -> int:
    """按原生 BNW 规则由影响力推导关系等级（-1 敌对 / 0 中立 / 1 友好 / 2 盟友）。"""
    if influence < 0:
        return -1
    if influence >= 60:
        return 2
    if influence >= 30:
        return 1
    return 0


def _build_deal_snapshot(
    active_player_id: int,
    target_player_id: int,
    deal_spec: dict[str, Any],
    cur_turn: int,
    *,
    is_peace: bool = False,
) -> ScratchDealSnapshotDTO:
    """将结构化 `deal_spec` 转换为与 Lua `serializeDealItems` 同构的 `ScratchDealSnapshotDTO`。"""
    items: list[DealItemSnapshotDTO] = []
    has_peace_us = False
    has_peace_them = False

    def _append_side(side_items: list[dict[str, Any]], from_id: int) -> None:
        nonlocal has_peace_us, has_peace_them
        for raw_item in side_items:
            kind = str(raw_item.get("type") or "").upper()
            code, type_name = _DEAL_ITEM_TYPE_CODE.get(kind, (-1, f"TRADE_ITEM_{kind}"))
            dur = int(raw_item.get("duration") or _DEFAULT_DEAL_DURATION)
            if kind in ("GOLD", "EMBASSY", "ALLOW_EMBASSY", "CITY", "THIRD_PARTY_WAR", "THIRD_PARTY_PEACE"):
                dur = 0
            elif kind == "PEACE_TREATY":
                dur = _DEFAULT_PEACE_LENGTH
                if from_id == active_player_id:
                    has_peace_us = True
                else:
                    has_peace_them = True
            snap = DealItemSnapshotDTO(
                item_type=code,
                item_type_name=type_name,
                from_player=from_id,
                duration=dur,
                final_turn=(cur_turn + dur) if dur > 0 else 0,
            )
            if kind == "GOLD":
                amt = int(raw_item.get("amount") or 0)
                snap.data1 = amt
                snap.gold_amount = amt
            elif kind in ("GPT", "GOLD_PER_TURN"):
                amt = int(raw_item.get("amount") or 0)
                snap.data1 = amt
                snap.gold_per_turn = amt
            elif kind == "RESOURCE":
                res = raw_item.get("resource")
                snap.resource_type = str(res) if res is not None else None
                snap.resource_amount = int(raw_item.get("amount") or 1)
                snap.data2 = snap.resource_amount
            elif kind == "CITY":
                snap.city_x = raw_item.get("x")
                snap.city_y = raw_item.get("y")
                snap.data1 = snap.city_x
                snap.data2 = snap.city_y
            elif kind in ("THIRD_PARTY_WAR", "THIRD_PARTY_PEACE"):
                tp = raw_item.get("third_party_team")
                if tp is None:
                    tp = raw_item.get("third_party_player_id")
                snap.third_party_team = int(tp) if tp is not None else None
                snap.data1 = snap.third_party_team
            items.append(snap)

    _append_side(list(deal_spec.get("from_us") or []), active_player_id)
    _append_side(list(deal_spec.get("from_them") or []), target_player_id)

    if is_peace:
        if not has_peace_us:
            items.append(
                DealItemSnapshotDTO(
                    item_type=7,
                    item_type_name="TRADE_ITEM_PEACE_TREATY",
                    from_player=active_player_id,
                    duration=_DEFAULT_PEACE_LENGTH,
                    final_turn=cur_turn + _DEFAULT_PEACE_LENGTH,
                )
            )
        if not has_peace_them:
            items.append(
                DealItemSnapshotDTO(
                    item_type=7,
                    item_type_name="TRADE_ITEM_PEACE_TREATY",
                    from_player=target_player_id,
                    duration=_DEFAULT_PEACE_LENGTH,
                    final_turn=cur_turn + _DEFAULT_PEACE_LENGTH,
                )
            )

    return ScratchDealSnapshotDTO(
        available=True,
        num_items=len(items),
        from_player=active_player_id,
        to_player=target_player_id,
        items=items,
    )


def _apply_deal_effects(
    sandbox: Any,
    state: dict[str, Any],
    civ: dict[str, Any],
    deal_spec: dict[str, Any],
    snap: ScratchDealSnapshotDTO,
    *,
    is_peace: bool = False,
) -> None:
    """在 MOCK 沙盘中结算双方成交的金币、开边、使馆、停战与持续交易记录。"""
    gold = _get_player_gold(sandbox)
    for item in deal_spec.get("from_us") or []:
        kind = str(item.get("type") or "").upper()
        if kind == "GOLD":
            amt = int(item.get("amount") or 0)
            if gold < amt:
                raise LuaRpcError("Insufficient gold for deal", code="LUA_EXECUTION_ERROR")
            gold -= amt
            civ["gold"] = int(civ.get("gold", 0)) + amt
        elif kind == "OPEN_BORDERS":
            civ["we_allow_open_borders"] = True
        elif kind in ("EMBASSY", "ALLOW_EMBASSY"):
            civ["they_have_embassy_here"] = True
        elif kind == "DEFENSIVE_PACT":
            civ["has_defensive_pact"] = True
        elif kind == "RESEARCH_AGREEMENT":
            civ["has_research_agreement"] = True
        elif kind == "PEACE_TREATY":
            is_peace = True

    for item in deal_spec.get("from_them") or []:
        kind = str(item.get("type") or "").upper()
        if kind == "GOLD":
            amt = int(item.get("amount") or 0)
            gold += amt
            civ["gold"] = max(0, int(civ.get("gold", 0)) - amt)
        elif kind == "OPEN_BORDERS":
            civ["they_allow_open_borders"] = True
        elif kind in ("EMBASSY", "ALLOW_EMBASSY"):
            civ["we_have_embassy_there"] = True
        elif kind == "DEFENSIVE_PACT":
            civ["has_defensive_pact"] = True
        elif kind == "RESEARCH_AGREEMENT":
            civ["has_research_agreement"] = True
        elif kind == "PEACE_TREATY":
            is_peace = True

    _set_player_gold(sandbox, gold)

    if is_peace:
        civ["is_at_war"] = False
        civ["peace_treaty_turns"] = _DEFAULT_PEACE_LENGTH
        team_id = int(civ.get("team_id", civ["player_id"]))
        sandbox._war_teams.discard(team_id)

    # 若存在持续性条款，追加至 current_deals
    if any(it.duration > 0 for it in snap.items):
        cur_turn = int(getattr(sandbox, "_turn_number", 0))
        max_dur = max(it.duration for it in snap.items)
        state["current_deals"].append(
            {
                "deal_index": len(state["current_deals"]),
                "other_player_id": int(civ["player_id"]),
                "start_turn": cur_turn,
                "duration": max_dur,
                "items": [it.model_dump(mode="python") for it in snap.items],
            }
        )


def _infer_mock_responses(diplo_ui_state_name: str) -> list[AvailableDiploResponseDTO]:
    """根据弹窗状态名推导合法回应列表（与 `CAB_Collector_Diplo.lua` 语义对齐）。"""
    if "DEMAND" in diplo_ui_state_name:
        return [
            AvailableDiploResponseDTO(action="ACCEPT_DEAL", description="屈服并接受 AI 索贡"),
            AvailableDiploResponseDTO(action="REFUSE_DEMAND", description="拒绝 AI 索贡"),
        ]
    if "REQUEST" in diplo_ui_state_name and "COOP_WAR" not in diplo_ui_state_name:
        return [
            AvailableDiploResponseDTO(action="ACCEPT_DEAL", description="答应 AI 无偿请求"),
            AvailableDiploResponseDTO(action="REFUSE_REQUEST", description="拒绝 AI 无偿请求"),
        ]
    if "TRADE" in diplo_ui_state_name:
        return [
            AvailableDiploResponseDTO(action="ACCEPT_DEAL", description="接受当前交易报价"),
            AvailableDiploResponseDTO(action="EQUALIZE_DEAL", description="询问 AI 平衡条件"),
            AvailableDiploResponseDTO(action="COUNTER_DEAL", description="提交修改后的还价单"),
            AvailableDiploResponseDTO(action="REJECT_DEAL", description="拒绝交易并退出"),
        ]
    if "DISCUSS" in diplo_ui_state_name:
        return [
            AvailableDiploResponseDTO(action="DISCUSS_RESPONSE", button_id=1, description="同意/承诺"),
            AvailableDiploResponseDTO(action="DISCUSS_RESPONSE", button_id=2, description="强硬拒绝"),
        ]
    return [AvailableDiploResponseDTO(action="LEAVE", description="确认并退出领袖界面")]


# ---------------------------------------------------------------------------
# 对外公开 7 项离线同构沙盘操作
# ---------------------------------------------------------------------------


def get_diplomacy_overview(
    sandbox: Any,
    *,
    include_tradeable: bool = True,
    include_current_deals: bool = True,
) -> DiplomacyOverviewDTO:
    """采集当前玩家所有已遇存活主要文明的外交态势、生效交易与可交易池（迷雾零泄露）。"""
    state = ensure_diplomacy_state(sandbox)
    cur_turn = int(getattr(sandbox, "_turn_number", 0))
    in_leader_view = bool(state.get("in_leader_view", False))
    player_gold = _get_player_gold(sandbox)
    player_gpt = _get_player_gpt(sandbox)

    major_civs: list[MajorCivDiploDTO] = []
    for pid in sorted(state["major_civs"]):
        civ = state["major_civs"][pid]
        if not civ.get("alive", True) or not civ.get("met", False):
            continue
        is_at_war = bool(civ.get("is_at_war", False)) or (int(civ.get("team_id", pid)) in sandbox._war_teams)
        peace_turns = int(civ.get("peace_treaty_turns", 0))
        is_dof = bool(civ.get("is_dof", False))

        tradeable_from_us: SideTradeablesDTO | None = None
        tradeable_from_them: SideTradeablesDTO | None = None
        if include_tradeable and not in_leader_view:
            tradeable_from_us = SideTradeablesDTO(
                max_gold=player_gold,
                max_gpt=player_gpt,
                can_trade_gold=(not is_at_war) and player_gold > 0,
                can_trade_gpt=(not is_at_war) and player_gpt > 0,
                can_allow_embassy=(not is_at_war) and (not bool(civ.get("they_have_embassy_here", False))),
                can_open_borders=(not is_at_war) and (not bool(civ.get("we_allow_open_borders", False))),
                can_defensive_pact=(not is_at_war) and (not bool(civ.get("has_defensive_pact", False))),
                can_research_agreement=(not is_at_war) and is_dof and (not bool(civ.get("has_research_agreement", False))),
                can_peace_treaty=is_at_war,
                resources=[],
                tradeable_cities=[],
            )
            them_cities: list[TradeableCityDTO] = []
            for city in civ.get("cities") or []:
                revealed = bool(city.get("revealed", False))
                them_cities.append(
                    TradeableCityDTO(
                        city_id=int(city["city_id"]),
                        name=str(city.get("name", "")),
                        x=int(city["x"]) if revealed and city.get("x") is not None else None,
                        y=int(city["y"]) if revealed and city.get("y") is not None else None,
                        population=int(city.get("population", 1)),
                    )
                )
            tradeable_from_them = SideTradeablesDTO(
                max_gold=max(0, int(civ.get("gold", 0))),
                max_gpt=max(0, int(civ.get("gpt", 0))),
                can_trade_gold=(not is_at_war) and int(civ.get("gold", 0)) > 0,
                can_trade_gpt=(not is_at_war) and int(civ.get("gpt", 0)) > 0,
                can_allow_embassy=(not is_at_war) and (not bool(civ.get("we_have_embassy_there", False))),
                can_open_borders=(not is_at_war) and (not bool(civ.get("they_allow_open_borders", False))),
                can_defensive_pact=(not is_at_war) and (not bool(civ.get("has_defensive_pact", False))),
                can_research_agreement=(not is_at_war) and is_dof and (not bool(civ.get("has_research_agreement", False))),
                can_peace_treaty=is_at_war,
                resources=[TradeableResourceDTO.model_validate(r) for r in (civ.get("resources") or [])],
                tradeable_cities=them_cities,
            )

        major_civs.append(
            MajorCivDiploDTO(
                player_id=pid,
                team_id=int(civ.get("team_id", pid)),
                name=str(civ.get("name", "")),
                civ_type=str(civ.get("civ_type", "")),
                leader_type=str(civ.get("leader_type", "")),
                score=int(civ.get("score", 0)),
                era_id=int(civ.get("era_id", 0)),
                approach_guess=int(civ.get("approach_guess", -1)),
                approach_guess_name=str(civ.get("approach_guess_name", "UNKNOWN")),
                opinion_modifiers=list(civ.get("opinion_modifiers") or []),
                is_at_war=is_at_war,
                can_declare_war=(not is_at_war) and peace_turns == 0,
                can_make_peace=is_at_war,
                peace_treaty_turns=peace_turns,
                is_dof=is_dof,
                can_ask_dof=(not is_at_war) and (not is_dof),
                we_denounced_them=bool(civ.get("we_denounced_them", False)),
                they_denounced_us=bool(civ.get("they_denounced_us", False)),
                we_have_embassy_there=bool(civ.get("we_have_embassy_there", False)),
                they_have_embassy_here=bool(civ.get("they_have_embassy_here", False)),
                we_allow_open_borders=bool(civ.get("we_allow_open_borders", False)),
                they_allow_open_borders=bool(civ.get("they_allow_open_borders", False)),
                has_defensive_pact=bool(civ.get("has_defensive_pact", False)),
                has_research_agreement=bool(civ.get("has_research_agreement", False)),
                tradeable_from_us=tradeable_from_us,
                tradeable_from_them=tradeable_from_them,
            )
        )

    current_deals: list[CurrentDealDTO] = []
    if include_current_deals and not in_leader_view:
        for idx, raw_deal in enumerate(state.get("current_deals") or []):
            start_t = int(raw_deal.get("start_turn", 0))
            dur = int(raw_deal.get("duration", 0))
            current_deals.append(
                CurrentDealDTO(
                    deal_index=int(raw_deal.get("deal_index", idx)),
                    other_player_id=int(raw_deal.get("other_player_id", -1)),
                    start_turn=start_t,
                    duration=dur,
                    turns_remaining=max(0, start_t + dur - cur_turn),
                    items=[DealItemSnapshotDTO.model_validate(it) for it in (raw_deal.get("items") or [])],
                )
            )

    return DiplomacyOverviewDTO(
        turn=cur_turn,
        active_player=0,
        met_major_civ_count=len(major_civs),
        major_civs=major_civs,
        current_deals=current_deals,
        scratch_deal_skipped_in_leader_view=in_leader_view,
    )


def get_pending_diplo_prompt(sandbox: Any) -> PendingDiploPromptDTO:
    """查询当前挂起的 AI 主动外交弹窗、实时报价单与合法回应枚举。"""
    state = ensure_diplomacy_state(sandbox)
    cur_turn = int(getattr(sandbox, "_turn_number", 0))
    raw_prompt = state.get("pending_prompt")
    has_prompt = isinstance(raw_prompt, dict)
    prompt_dto: DiploPromptDetailDTO | None = None
    available_responses: list[AvailableDiploResponseDTO] = []

    if has_prompt:
        prompt_dto = DiploPromptDetailDTO.model_validate(raw_prompt)
        raw_avail = raw_prompt.get("available_responses")
        if isinstance(raw_avail, list) and raw_avail:
            available_responses = [AvailableDiploResponseDTO.model_validate(r) for r in raw_avail]
        else:
            available_responses = _infer_mock_responses(prompt_dto.diplo_ui_state_name)

    scratch_raw = state.get("scratch_deal") or {}
    scratch_dto = ScratchDealSnapshotDTO.model_validate(scratch_raw)

    return PendingDiploPromptDTO(
        turn=cur_turn,
        active_player=0,
        in_leader_view=bool(state.get("in_leader_view", False)),
        has_pending_prompt=has_prompt,
        prompt=prompt_dto,
        scratch_deal_now=scratch_dto,
        available_responses=available_responses,
    )


def get_city_states_overview(sandbox: Any) -> CityStatesOverviewDTO:
    """采集当前玩家所有已遇存活城邦的完整态势与操作可行性（严格遵守迷雾与未遇盟友脱敏）。"""
    state = ensure_diplomacy_state(sandbox)
    cur_turn = int(getattr(sandbox, "_turn_number", 0))
    player_gold = _get_player_gold(sandbox)
    major_civs = state["major_civs"]

    city_states: list[CityStateInfoDTO] = []
    for minor_id in sorted(state["city_states"]):
        cs = state["city_states"][minor_id]
        if not cs.get("alive", True) or not cs.get("met", False):
            continue
        is_at_war = bool(cs.get("is_at_war", False)) or (int(cs.get("team_id", minor_id)) in sandbox._war_teams)
        is_perm_war = bool(cs.get("is_permanent_war", False))
        influence = int(cs.get("influence", 0))

        # 未遇主要文明盟友严格脱敏
        raw_ally = int(cs.get("ally_player_id", -1))
        ally_player_id = -1
        ally_name: str | None = None
        ally_is_unmet = False
        ally_influence: int | None = None
        if raw_ally == 0:
            ally_player_id = 0
            ally_name = "Player 0"
            ally_influence = influence
        elif raw_ally > 0:
            ally_civ = major_civs.get(raw_ally)
            if isinstance(ally_civ, dict) and ally_civ.get("met", False):
                ally_player_id = raw_ally
                ally_name = str(ally_civ.get("name", f"Player {raw_ally}"))
                ally_influence = cs.get("ally_influence")
            else:
                ally_player_id = -1
                ally_name = "UNMET"
                ally_is_unmet = True
                ally_influence = None

        cap_revealed = bool(cs.get("capital_revealed", False))
        cap_x = int(cs["capital_x"]) if cap_revealed and cs.get("capital_x") is not None else None
        cap_y = int(cs["capital_y"]) if cap_revealed and cs.get("capital_y") is not None else None

        is_protected = bool(cs.get("is_protected_by_us", False))
        gold_tiers = [
            CityStateGoldGiftTierDTO(
                gold=amt,
                predicted_influence=pred,
                can_afford=(not is_at_war) and (player_gold >= amt),
            )
            for amt, pred in _GOLD_GIFT_TIERS
        ]
        can_gift_imp = (not is_at_war) and bool(cs.get("can_gift_tile_improvement", False))
        can_buyout = (not is_at_war) and bool(cs.get("can_buyout", False))

        city_states.append(
            CityStateInfoDTO(
                player_id=minor_id,
                team_id=int(cs.get("team_id", minor_id)),
                name=str(cs.get("name", "")),
                minor_civ_type=str(cs.get("minor_civ_type", "")),
                trait=str(cs.get("trait", "UNKNOWN")),
                personality=str(cs.get("personality", "UNKNOWN")),
                capital_x=cap_x,
                capital_y=cap_y,
                influence=influence,
                friendship_level=_compute_friendship_level(influence),
                influence_anchor=int(cs.get("influence_anchor", 0)),
                influence_delta_per_turn=float(cs.get("influence_delta_per_turn", 0.0)),
                is_at_war=is_at_war,
                can_make_peace=is_at_war and (not is_perm_war),
                is_permanent_war=is_perm_war,
                ally_player_id=ally_player_id,
                ally_name=ally_name,
                ally_is_unmet=ally_is_unmet,
                ally_influence=ally_influence,
                is_protected_by_us=is_protected,
                can_pledge_protection=(not is_at_war) and (not is_protected),
                can_revoke_protection=is_protected,
                resources=[CityStateResourceDTO.model_validate(r) for r in (cs.get("resources") or [])],
                active_quests=[CityStateQuestDTO.model_validate(q) for q in (cs.get("active_quests") or [])],
                gold_gift_tiers=gold_tiers,
                can_gift_tile_improvement=can_gift_imp,
                gift_tile_improvement_cost=int(cs.get("gift_tile_improvement_cost", 200)),
                improvable_plots=[
                    CityStateImprovablePlotDTO.model_validate(p)
                    for p in (cs.get("improvable_plots") or [])
                ]
                if can_gift_imp
                else [],
                can_bully_gold=(not is_at_war) and bool(cs.get("can_bully_gold", False)),
                bully_gold_amount=int(cs.get("bully_gold_amount", 0)),
                can_bully_unit=(not is_at_war) and bool(cs.get("can_bully_unit", False)),
                can_buyout=can_buyout,
                buyout_cost=int(cs.get("buyout_cost", 0)) if can_buyout else 0,
                unit_spawning_disabled=bool(cs.get("unit_spawning_disabled", False)),
            )
        )

    return CityStatesOverviewDTO(
        turn=cur_turn,
        active_player=0,
        met_city_state_count=len(city_states),
        city_states=city_states,
    )


def _read_diplomacy_state_for_eval(sandbox: Any) -> dict[str, Any]:
    """读取外交状态副本，兼容历史快照中的字符串玩家编号，避免询价回写沙盘。"""
    raw = sandbox._v2_extensions.get("diplomacy")
    state = copy.deepcopy(raw if isinstance(raw, dict) else _default_diplomacy_state(sandbox))
    for map_key in ("major_civs", "city_states", "recent_intrigue"):
        sub = state.get(map_key)
        if isinstance(sub, dict):
            normalized_sub: dict[int, Any] = {}
            for player_id, entry in sub.items():
                try:
                    normalized_sub[int(player_id)] = entry
                except (TypeError, ValueError):
                    continue
            state[map_key] = normalized_sub
    return state


def propose_or_execute_deal(
    sandbox: Any,
    *,
    target_player_id: int,
    deal_spec: dict[str, Any],
    evaluate_only: bool = False,
    evaluate_mode: str = "EQUALIZE",
    is_peace_negotiation: bool = False,
    close_after: bool = True,
) -> ProposeDealResultDTO:
    """离线同构执行双边交易询价评估或正式成交（支持战时议和停战）。"""
    state = _read_diplomacy_state_for_eval(sandbox) if evaluate_only else ensure_diplomacy_state(sandbox)
    civ = _get_met_major_civ(state, target_player_id)
    cur_turn = int(getattr(sandbox, "_turn_number", 0))

    gold_before = _get_player_gold(sandbox)
    is_at_war_before = bool(civ.get("is_at_war", False)) or (int(civ.get("team_id", target_player_id)) in sandbox._war_teams)
    is_peace = bool(is_peace_negotiation) or is_at_war_before
    snap = _build_deal_snapshot(0, target_player_id, deal_spec, cur_turn, is_peace=is_peace)
    if snap.num_items == 0:
        raise LuaRpcError("deal_spec contains no valid items", code="LUA_EXECUTION_ERROR")

    if not evaluate_only:
        _apply_deal_effects(sandbox, state, civ, deal_spec, snap, is_peace=is_peace)
        # 仅正式成交时根据 close_after 更新领袖界面与交易草稿。
        if close_after:
            state["in_leader_view"] = False
            state["scratch_deal"] = ScratchDealSnapshotDTO().model_dump(mode="python")
        else:
            state["scratch_deal"] = snap.model_dump(mode="python")

    gold_after = _get_player_gold(sandbox)
    is_at_war_after = bool(civ.get("is_at_war", False))
    return ProposeDealResultDTO(
        settlement_kind="DIPLO_DEAL",
        target_player_id=target_player_id,
        evaluate_only=bool(evaluate_only),
        evaluate_mode=str(evaluate_mode),
        applied=not evaluate_only,
        gold_before=gold_before,
        gold_after=gold_after,
        gold_delta=gold_after - gold_before,
        is_at_war_before=is_at_war_before,
        is_at_war_after=is_at_war_after,
        open_borders_after=bool(civ.get("we_allow_open_borders", False)),
        embassy_after=bool(civ.get("we_have_embassy_there", False)),
        deal_snapshot=snap,
        settle_wait_ms=10,
        timed_out=False,
    )


def execute_diplomacy_action(
    sandbox: Any,
    *,
    target_player_id: int,
    action_type: str,
    params: dict[str, Any] | None = None,
) -> DiplomacyActionResultDTO:
    """离线同构执行面向已遇主要文明的 10 类主动外交动作。"""
    state = ensure_diplomacy_state(sandbox)
    civ = _get_met_major_civ(state, target_player_id)
    p = dict(params or {})
    team_id = int(civ.get("team_id", target_player_id))
    is_at_war = bool(civ.get("is_at_war", False)) or (team_id in sandbox._war_teams)

    if action_type == "DECLARE_WAR":
        if is_at_war:
            raise LuaRpcError("Already at war with target civilization", code="LUA_EXECUTION_ERROR")
        if int(civ.get("peace_treaty_turns", 0)) > 0:
            raise LuaRpcError("Cannot declare war during active peace treaty", code="LUA_EXECUTION_ERROR")
        civ["is_at_war"] = True
        civ["is_dof"] = False
        civ["we_allow_open_borders"] = False
        civ["they_allow_open_borders"] = False
        sandbox._war_teams.add(team_id)
    elif action_type == "MAKE_DOF":
        if is_at_war:
            raise LuaRpcError("Cannot declare friendship while at war", code="LUA_EXECUTION_ERROR")
        if civ.get("is_dof", False):
            raise LuaRpcError("Already have Declaration of Friendship with target", code="LUA_EXECUTION_ERROR")
        civ["is_dof"] = True
    elif action_type == "DENOUNCE":
        if civ.get("we_denounced_them", False):
            raise LuaRpcError("Already denounced target civilization", code="LUA_EXECUTION_ERROR")
        civ["we_denounced_them"] = True
    elif action_type == "DEMAND":
        if is_at_war:
            raise LuaRpcError("Cannot make demand while at war", code="LUA_EXECUTION_ERROR")
        deal_spec = p.get("deal_spec")
        if not isinstance(deal_spec, dict) or not (deal_spec.get("from_them")):
            raise LuaRpcError("DEMAND requires 'deal_spec' with 'from_them' items", code="LUA_EXECUTION_ERROR")
        # 模拟索贡记录观点恶化
        opinions = list(civ.get("opinion_modifiers") or [])
        opinions.append("You made a demand of them.")
        civ["opinion_modifiers"] = opinions
    elif action_type == "COOP_WAR_OFFER":
        third_id = p.get("third_party_player_id")
        if not isinstance(third_id, int) or isinstance(third_id, bool):
            raise LuaRpcError("COOP_WAR_OFFER requires integer third_party_player_id", code="LUA_EXECUTION_ERROR")
        if third_id == target_player_id:
            raise LuaRpcError("third_party_player_id cannot equal target_player_id", code="LUA_EXECUTION_ERROR")
        _get_met_major_civ(state, third_id)
    elif action_type == "SHARE_INTRIGUE":
        plotter_id = p.get("plotter_id")
        intrigue_type = p.get("intrigue_type")
        if plotter_id is None or intrigue_type is None:
            recent = state.get("recent_intrigue", {}).get(target_player_id)
            if not isinstance(recent, dict):
                raise LuaRpcError("No recent intrigue info available to share with target", code="LUA_EXECUTION_ERROR")
    elif action_type in (
        "DISCUSS_DONT_SETTLE",
        "DISCUSS_STOP_RELIGION",
        "DISCUSS_STOP_SPYING",
        "DISCUSS_STOP_DIGGING",
    ):
        pass
    else:
        raise LuaRpcError(f"Unsupported diplomacy action_type: {action_type}", code="LUA_EXECUTION_ERROR")

    return DiplomacyActionResultDTO(
        settlement_kind="DIPLO_ACTION",
        target_player_id=target_player_id,
        action_type=action_type,
        applied=True,
        is_at_war_after=bool(civ.get("is_at_war", False)),
        is_dof_after=bool(civ.get("is_dof", False)),
        is_denounced_after=bool(civ.get("we_denounced_them", False)),
        settle_wait_ms=10,
        timed_out=False,
    )


def respond_to_diplo_prompt(
    sandbox: Any,
    *,
    response_action: str,
    params: dict[str, Any] | None = None,
) -> RespondDiploPromptResultDTO:
    """离线同构响应 AI 主动外交弹窗并在 `leave_after=True` 时清空弹窗挂起态。"""
    state = ensure_diplomacy_state(sandbox)
    p = dict(params or {})
    cur_turn = int(getattr(sandbox, "_turn_number", 0))

    raw_prompt = state.get("pending_prompt")
    has_prompt = isinstance(raw_prompt, dict)
    target_id = p.get("target_player_id")
    if target_id is None and has_prompt:
        target_id = raw_prompt.get("from_player")

    if p.get("leave_after") is not None:
        leave_after = bool(p["leave_after"])
    else:
        leave_after = response_action != "EQUALIZE_DEAL"

    scratch_after = ScratchDealSnapshotDTO.model_validate(state.get("scratch_deal") or {})

    if response_action == "ACCEPT_DEAL":
        # 若挂起报价单包含对方提议的金币项，则同步结算
        if isinstance(target_id, int) and target_id in state["major_civs"]:
            civ = state["major_civs"][target_id]
            deal_spec_from_prompt = raw_prompt.get("deal_spec") if has_prompt else None
            if isinstance(deal_spec_from_prompt, dict):
                snap = _build_deal_snapshot(0, target_id, deal_spec_from_prompt, cur_turn)
                _apply_deal_effects(sandbox, state, civ, deal_spec_from_prompt, snap)
                scratch_after = snap
    elif response_action == "COUNTER_DEAL":
        if not isinstance(target_id, int):
            raise LuaRpcError("COUNTER_DEAL requires target_player_id", code="LUA_EXECUTION_ERROR")
        counter_spec = p.get("counter_deal_spec")
        if not isinstance(counter_spec, dict):
            raise LuaRpcError("COUNTER_DEAL requires 'counter_deal_spec'", code="LUA_EXECUTION_ERROR")
        civ = _get_met_major_civ(state, target_id)
        snap = _build_deal_snapshot(0, target_id, counter_spec, cur_turn)
        _apply_deal_effects(sandbox, state, civ, counter_spec, snap)
        scratch_after = snap
    elif response_action == "EQUALIZE_DEAL":
        state["scratch_deal"] = scratch_after.model_dump(mode="python")
    elif response_action in ("REJECT_DEAL", "REFUSE_DEMAND", "REFUSE_REQUEST", "DISCUSS_RESPONSE", "LEAVE"):
        pass
    else:
        raise LuaRpcError(f"Unsupported response_action: {response_action}", code="LUA_EXECUTION_ERROR")

    if leave_after:
        state["pending_prompt"] = None
        state["in_leader_view"] = False
        state["scratch_deal"] = ScratchDealSnapshotDTO().model_dump(mode="python")

    return RespondDiploPromptResultDTO(
        settlement_kind="DIPLO_RESPONSE",
        target_player_id=target_id if isinstance(target_id, int) else None,
        response_action=response_action,
        leave_after=leave_after,
        applied=True,
        scratch_deal_after=scratch_after,
        settle_wait_ms=10,
        timed_out=False,
    )


def execute_city_state_action(
    sandbox: Any,
    *,
    minor_player_id: int,
    action_type: str,
    params: dict[str, Any] | None = None,
) -> CityStateActionResultDTO:
    """离线同构执行面向已遇城邦的全部 10 类外交操作。"""
    state = ensure_diplomacy_state(sandbox)
    cs = _get_met_city_state(state, minor_player_id)
    p = dict(params or {})

    gold_before = _get_player_gold(sandbox)
    influence_before = int(cs.get("influence", 0))
    ally_before = int(cs.get("ally_player_id", -1))
    team_id = int(cs.get("team_id", minor_player_id))
    is_at_war = bool(cs.get("is_at_war", False)) or (team_id in sandbox._war_teams)
    is_protected = bool(cs.get("is_protected_by_us", False))
    spawning_disabled = bool(cs.get("unit_spawning_disabled", False))

    if action_type == "GIFT_GOLD":
        if is_at_war:
            raise LuaRpcError("Cannot gift gold to a city-state at war", code="LUA_EXECUTION_ERROR")
        amt = int(p.get("gold_amount") or 0)
        if amt <= 0 or gold_before < amt:
            raise LuaRpcError("Insufficient gold for city-state gift", code="LUA_EXECUTION_ERROR")
        _set_player_gold(sandbox, gold_before - amt)
        gain = max(10, amt // 10)
        cs["influence"] = influence_before + gain
    elif action_type == "GIFT_UNIT":
        if is_at_war:
            raise LuaRpcError("Cannot gift unit to a city-state at war", code="LUA_EXECUTION_ERROR")
        unit_id = p.get("unit_id")
        if not isinstance(unit_id, int) or unit_id not in sandbox._our_units:
            raise LuaRpcError("Specified unit does not exist or is not alive", code="LUA_EXECUTION_ERROR")
        del sandbox._our_units[unit_id]
        cs["influence"] = influence_before + 5
    elif action_type == "GIFT_TILE_IMPROVEMENT":
        if is_at_war or not cs.get("can_gift_tile_improvement", False):
            raise LuaRpcError("Cannot gift tile improvement at specified plot", code="LUA_EXECUTION_ERROR")
        px, py = p.get("plot_x"), p.get("plot_y")
        plots = list(cs.get("improvable_plots") or [])
        matched = [pl for pl in plots if pl.get("x") == px and pl.get("y") == py]
        if not matched:
            raise LuaRpcError("Specified plot is not eligible for tile improvement gift", code="LUA_EXECUTION_ERROR")
        cost = int(cs.get("gift_tile_improvement_cost", 200))
        if gold_before < cost:
            raise LuaRpcError("Insufficient gold for tile improvement gift", code="LUA_EXECUTION_ERROR")
        _set_player_gold(sandbox, gold_before - cost)
        cs["improvable_plots"] = [pl for pl in plots if not (pl.get("x") == px and pl.get("y") == py)]
        if not cs["improvable_plots"]:
            cs["can_gift_tile_improvement"] = False
    elif action_type == "PLEDGE_PROTECTION":
        if is_at_war or is_protected:
            raise LuaRpcError("Cannot start protection for this city-state right now", code="LUA_EXECUTION_ERROR")
        cs["is_protected_by_us"] = True
        cs["influence_anchor"] = max(int(cs.get("influence_anchor", 0)), 5)
    elif action_type == "REVOKE_PROTECTION":
        if not is_protected:
            raise LuaRpcError("Not currently protecting this city-state", code="LUA_EXECUTION_ERROR")
        cs["is_protected_by_us"] = False
        cs["influence_anchor"] = 0
    elif action_type == "BULLY_GOLD":
        if is_at_war or not cs.get("can_bully_gold", False):
            raise LuaRpcError("Cannot bully gold from this city-state", code="LUA_EXECUTION_ERROR")
        bully_amt = int(cs.get("bully_gold_amount", 100))
        _set_player_gold(sandbox, gold_before + bully_amt)
        cs["influence"] = influence_before - 15
        cs["can_bully_gold"] = False
    elif action_type == "BULLY_UNIT":
        if is_at_war or not cs.get("can_bully_unit", False):
            raise LuaRpcError("Cannot bully unit from this city-state", code="LUA_EXECUTION_ERROR")
        cs["influence"] = influence_before - 20
        cs["can_bully_unit"] = False
    elif action_type == "BUYOUT":
        if is_at_war or not cs.get("can_buyout", False):
            raise LuaRpcError("Cannot buy out this city-state", code="LUA_EXECUTION_ERROR")
        cost = int(cs.get("buyout_cost", 500))
        if gold_before < cost:
            raise LuaRpcError("Insufficient gold for city-state buyout", code="LUA_EXECUTION_ERROR")
        _set_player_gold(sandbox, gold_before - cost)
        cs["alive"] = False
    elif action_type == "MAKE_PEACE":
        if not is_at_war:
            raise LuaRpcError("Not at war with this city-state", code="LUA_EXECUTION_ERROR")
        if cs.get("is_permanent_war", False):
            raise LuaRpcError("Cannot make peace: permanent war with city-state", code="LUA_EXECUTION_ERROR")
        cs["is_at_war"] = False
        sandbox._war_teams.discard(team_id)
    elif action_type == "TOGGLE_UNIT_SPAWNING":
        if p.get("disable") is not None:
            cs["unit_spawning_disabled"] = bool(p["disable"])
        else:
            cs["unit_spawning_disabled"] = not spawning_disabled
    else:
        raise LuaRpcError(f"Unsupported city-state action_type: {action_type}", code="LUA_EXECUTION_ERROR")

    minor_alive_after = bool(cs.get("alive", True))
    influence_after = int(cs.get("influence", 0)) if minor_alive_after else 0
    if minor_alive_after and influence_after >= 60:
        cur_ally_inf = cs.get("ally_influence")
        if ally_before == -1 or (isinstance(cur_ally_inf, int) and influence_after > cur_ally_inf):
            cs["ally_player_id"] = 0
            cs["ally_influence"] = influence_after

    gold_after = _get_player_gold(sandbox)
    ally_after = int(cs.get("ally_player_id", -1)) if minor_alive_after else -1
    return CityStateActionResultDTO(
        settlement_kind="CITY_STATE_ACTION",
        minor_player_id=minor_player_id,
        action_type=action_type,
        applied=True,
        minor_alive_after=minor_alive_after,
        gold_before=gold_before,
        gold_after=gold_after,
        gold_delta=gold_after - gold_before,
        influence_before=influence_before,
        influence_after=influence_after,
        influence_delta=influence_after - influence_before,
        ally_before=ally_before,
        ally_after=ally_after,
        is_at_war_after=bool(cs.get("is_at_war", False)) if minor_alive_after else False,
        is_protected_after=bool(cs.get("is_protected_by_us", False)) if minor_alive_after else False,
        unit_spawning_disabled_after=bool(cs.get("unit_spawning_disabled", False)) if minor_alive_after else False,
        settle_wait_ms=10,
        timed_out=False,
    )


def inject_pending_diplo_prompt_for_test(
    sandbox: Any,
    prompt_payload: dict[str, Any] | None,
    *,
    scratch_deal: dict[str, Any] | None = None,
    in_leader_view: bool = True,
) -> None:
    """在离线沙盘中注入或清空挂起 AI 外交弹窗（供离线推演与自动化测试使用）。"""
    state = ensure_diplomacy_state(sandbox)
    state["pending_prompt"] = copy.deepcopy(prompt_payload) if prompt_payload is not None else None
    state["in_leader_view"] = bool(in_leader_view) if prompt_payload is not None else False
    if scratch_deal is not None:
        state["scratch_deal"] = copy.deepcopy(scratch_deal)
    elif prompt_payload is None:
        state["scratch_deal"] = ScratchDealSnapshotDTO().model_dump(mode="python")


__all__: list[str] = [
    "ensure_diplomacy_state",
    "execute_city_state_action",
    "execute_diplomacy_action",
    "get_city_states_overview",
    "get_diplomacy_overview",
    "get_pending_diplo_prompt",
    "inject_pending_diplo_prompt_for_test",
    "propose_or_execute_deal",
    "respond_to_diplo_prompt",
]

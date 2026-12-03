"""离线 MOCK 沙盘域扩展：BNW 世界系统（商路 / 间谍 / 议会 / 文化巨作 / 统计胜利，`M2V2-WPE`）。

模块职责：
    作为 `OfflineCiv5Sandbox` 的私有业务域协作模块，在 `sandbox._v2_extensions["world_systems"]`
    中维护 BNW 世界系统的轻量有状态规则状态机，100% 同构返回 `M2V2-WPE` 全部 9 项 DTO：
    1. `mock_get_trade_routes_overview`（现行内外商路、空闲商队、可选 `unit_id` 目标报价单与可换母城；产出已除 100）
    2. `mock_get_espionage_overview`（间谍/外交官态势、可派驻城市池、密谋情报、可分享密谋、待偷科技池）
    3. `mock_get_world_congress_overview`（世界议会成员脱敏、生效决议、待表决提案、可提颁布/废除、世界工程）
    4. `mock_get_culture_and_tourism_overview`（旅游输出、舆论压力、已遇文明影响力矩阵、巨作槽位与主题化、跨国可交换巨作）
    5. `mock_get_victory_and_demographics`（F9 8 项人口统计、得分榜与五大胜利进度；未遇文明严格脱敏）
    6. `mock_manage_trade_unit`（`ESTABLISH_ROUTE` / `CHANGE_HOME_CITY` 状态变更）
    7. `mock_manage_espionage`（`MOVE_SPY` / `STAGE_COUP` / `STEAL_TECH` / `SHARE_INTRIGUE` 状态变更与阻塞解除）
    8. `mock_execute_world_congress_action`（`PROPOSE_ENACT` / `PROPOSE_REPEAL` / `VOTE` / `DIPLO_VOTE` 与阻塞解除）
    9. `mock_manage_great_works`（`MOVE` / `SET_SWAPPABLE` / `SWAP` 状态变更与主题化加成重算）

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R06）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas` 及同包 `.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`pydantic`、`runtime`、`server` 或 `cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`；
    - 严守战争迷雾红线：默认内建 1 个未遇主要文明（`player_id=9`），所有对外查询一律脱敏为
      `player_id=None` / `civ_name="UNKNOWN"` / `leader_name="UNKNOWN"`。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from civ5_agent_console.schemas import (
    CultureTourismOverviewDTO,
    EspionageOverviewDTO,
    ManageEspionageResultDTO,
    ManageGreatWorksResultDTO,
    ManageTradeUnitResultDTO,
    TradeRoutesOverviewDTO,
    VictoryDemographicsDTO,
    WorldCongressActionResultDTO,
    WorldCongressOverviewDTO,
)

from .errors import LuaRpcError

_WORLD_SYS_EXT_KEY = "world_systems"

# 阻塞枚举 ID 映射（对齐原生 EndTurnBlockingTypes）
_BLOCKING_TYPE_MAP: dict[str, tuple[int, str, str]] = {
    "ENDTURN_BLOCKING_STEAL_TECH": (21, "ENDTURN_BLOCKING_STEAL_TECH", "有待偷取科技需要选择"),
    "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS": (
        25,
        "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS",
        "世界议会需要提交本轮提案",
    ),
    "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES": (
        26,
        "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES",
        "世界议会需要分配代表票数",
    ),
    "ENDTURN_BLOCKING_DIPLO_VOTE": (19, "ENDTURN_BLOCKING_DIPLO_VOTE", "世界领袖外交投票等待提交"),
}

_GW_CLASS_ALIAS_MAP: dict[str, tuple[str, str]] = {
    "WRITING": ("GREAT_WORK_LITERATURE", "writing_work_index"),
    "LITERATURE": ("GREAT_WORK_LITERATURE", "writing_work_index"),
    "GREAT_WORK_LITERATURE": ("GREAT_WORK_LITERATURE", "writing_work_index"),
    "GREAT_WORK_WRITING": ("GREAT_WORK_LITERATURE", "writing_work_index"),
    "GREAT_WORK_CLASS_WRITING": ("GREAT_WORK_LITERATURE", "writing_work_index"),
    "ART": ("GREAT_WORK_ART", "art_work_index"),
    "GREAT_WORK_ART": ("GREAT_WORK_ART", "art_work_index"),
    "GREAT_WORK_CLASS_ART": ("GREAT_WORK_ART", "art_work_index"),
    "ARTIFACT": ("GREAT_WORK_ARTIFACT", "artifact_work_index"),
    "GREAT_WORK_ARTIFACT": ("GREAT_WORK_ARTIFACT", "artifact_work_index"),
    "GREAT_WORK_CLASS_ARTIFACT": ("GREAT_WORK_ARTIFACT", "artifact_work_index"),
    "MUSIC": ("GREAT_WORK_MUSIC", "music_work_index"),
    "GREAT_WORK_MUSIC": ("GREAT_WORK_MUSIC", "music_work_index"),
    "GREAT_WORK_CLASS_MUSIC": ("GREAT_WORK_MUSIC", "music_work_index"),
}


def _build_default_world_systems_state(sandbox: Any) -> dict[str, Any]:
    """基于当前沙盘城市与回合构造默认的 BNW 世界系统状态字典。

    为什么这样做：
        使任意旧版 `civ5_snapshot_v1/v2` 快照加载后均可无缝延迟初始化 WP-E 领域状态，
        且不破坏既有 `end_turn` 回归（`pending_blocking` 默认为空）。
    """
    cities = getattr(sandbox, "_cities", {})
    city_list = list(cities.values()) if isinstance(cities, dict) else []
    cap_id = city_list[0].city_id if city_list else 8192
    cap_name = city_list[0].name if city_list else "Beijing"
    cap_x = city_list[0].x if city_list else 2
    cap_y = city_list[0].y if city_list else 2

    second_id = city_list[1].city_id if len(city_list) > 1 else cap_id + 1
    second_name = city_list[1].name if len(city_list) > 1 else "Shanghai"
    second_x = city_list[1].x if len(city_list) > 1 else cap_x + 4
    second_y = city_list[1].y if len(city_list) > 1 else cap_y + 1

    return {
        "pending_blocking": None,
        "trade": {
            "num_routes_used": 1,
            "num_routes_available": 3,
            "active_routes": [
                {
                    "from_player_id": 0,
                    "to_player_id": 1,
                    "from_civ_name": "China",
                    "to_civ_name": "Rome",
                    "from_city_id": cap_id,
                    "to_city_id": 9001,
                    "from_city_name": cap_name,
                    "to_city_name": "Rome",
                    "from_x": cap_x,
                    "from_y": cap_y,
                    "to_x": 12,
                    "to_y": 8,
                    "domain_id": 2,
                    "domain": "LAND",
                    "turns_left": 18,
                    "from_gold_per_turn": 7.5,
                    "to_gold_per_turn": 3.0,
                    "from_science": 2.0,
                    "to_science": 1.0,
                    "from_food": 0.0,
                    "to_food": 0.0,
                    "from_production": 0.0,
                    "to_production": 0.0,
                    "from_religion_id": 1,
                    "from_religion_pressure": 6,
                    "to_religion_id": -1,
                    "to_religion_pressure": 0,
                }
            ],
            "incoming_routes": [
                {
                    "from_player_id": 1,
                    "to_player_id": 0,
                    "from_civ_name": "Rome",
                    "to_civ_name": "China",
                    "from_city_id": 9001,
                    "to_city_id": cap_id,
                    "from_city_name": "Rome",
                    "to_city_name": cap_name,
                    "from_x": 12,
                    "from_y": 8,
                    "to_x": cap_x,
                    "to_y": cap_y,
                    "domain_id": 2,
                    "domain": "LAND",
                    "turns_left": 12,
                    "from_gold_per_turn": 6.25,
                    "to_gold_per_turn": 2.5,
                    "from_science": 1.0,
                    "to_science": 2.0,
                    "from_food": 0.0,
                    "to_food": 0.0,
                    "from_production": 0.0,
                    "to_production": 0.0,
                    "from_religion_id": -1,
                    "from_religion_pressure": 0,
                    "to_religion_id": 1,
                    "to_religion_pressure": 4,
                }
            ],
            "trade_units": [
                {
                    "unit_id": 5001,
                    "unit_type": "UNIT_CARAVAN",
                    "domain_id": 2,
                    "domain": "LAND",
                    "x": cap_x,
                    "y": cap_y,
                    "home_city_id": cap_id,
                    "home_city_name": cap_name,
                    "is_ready_to_move": True,
                    "moves_left": 2.0,
                }
            ],
            "potential_destinations": [
                {
                    "target_x": 14,
                    "target_y": 7,
                    "target_city_id": 9101,
                    "target_city_name": "Geneva",
                    "target_owner_id": 22,
                    "target_civ_name": "Geneva",
                    "category": "CITY_STATE",
                    "trade_connection_type_id": 0,
                    "trade_connection_type": "INTERNATIONAL",
                    "domain_id": 2,
                    "domain": "LAND",
                    "my_gold": 8.4,
                    "their_gold": 2.0,
                    "my_science": 0.0,
                    "their_science": 0.0,
                    "my_food": 0.0,
                    "their_food": 0.0,
                    "my_production": 0.0,
                    "their_production": 0.0,
                    "from_religion_id": 1,
                    "from_pressure": 6,
                    "to_religion_id": -1,
                    "to_pressure": 0,
                },
                {
                    "target_x": second_x,
                    "target_y": second_y,
                    "target_city_id": second_id,
                    "target_city_name": second_name,
                    "target_owner_id": 0,
                    "target_civ_name": "China",
                    "category": "DOMESTIC",
                    "trade_connection_type_id": 1,
                    "trade_connection_type": "FOOD",
                    "domain_id": 2,
                    "domain": "LAND",
                    "my_gold": 0.0,
                    "their_gold": 0.0,
                    "my_science": 0.0,
                    "their_science": 0.0,
                    "my_food": 4.5,
                    "their_food": 0.0,
                    "my_production": 0.0,
                    "their_production": 0.0,
                    "from_religion_id": -1,
                    "from_pressure": 0,
                    "to_religion_id": -1,
                    "to_pressure": 0,
                },
            ],
            "home_cities": [
                {"city_id": cap_id, "name": cap_name, "x": cap_x, "y": cap_y, "is_coastal": False},
                {"city_id": second_id, "name": second_name, "x": second_x, "y": second_y, "is_coastal": True},
            ],
        },
        "espionage": {
            "espionage_enabled": True,
            "spies": [
                {
                    "agent_index": 0,
                    "name": "Agent Li",
                    "rank": 1,
                    "rank_name": "Agent",
                    "state_key": "TXT_KEY_SPY_STATE_GATHERING_INTEL",
                    "state_text": "Gathering Intelligence",
                    "turns_left": 5,
                    "is_diplomat": False,
                    "city_x": 12,
                    "city_y": 8,
                    "city_id": 9001,
                    "city_name": "Rome",
                    "city_owner_id": 1,
                    "can_stage_coup": False,
                    "coup_chance": 0,
                },
                {
                    "agent_index": 1,
                    "name": "Agent Chen",
                    "rank": 2,
                    "rank_name": "Special Agent",
                    "state_key": "TXT_KEY_SPY_STATE_RIGGING_ELECTION",
                    "state_text": "Rigging Elections",
                    "turns_left": 3,
                    "is_diplomat": False,
                    "city_x": 14,
                    "city_y": 7,
                    "city_id": 9101,
                    "city_name": "Geneva",
                    "city_owner_id": 22,
                    "can_stage_coup": True,
                    "coup_chance": 65,
                    "minor_ally_id": 1,
                },
            ],
            "city_targets": [
                {
                    "player_id": 1,
                    "civ_name": "Rome",
                    "city_id": 9001,
                    "city_name": "Rome",
                    "potential": 4,
                    "population": 12,
                    "is_capital": True,
                    "has_spy": True,
                    "can_be_diplomat": True,
                },
                {
                    "player_id": 22,
                    "civ_name": "Geneva",
                    "city_id": 9101,
                    "city_name": "Geneva",
                    "potential": 2,
                    "population": 7,
                    "is_capital": True,
                    "has_spy": True,
                    "can_be_diplomat": False,
                },
            ],
            "intrigue_messages": [
                {
                    "discovering_player_id": 0,
                    "turn": 42,
                    "message": "Rome is plotting against China.",
                }
            ],
            "shareable_intrigues": [
                {
                    "target_player_id": 1,
                    "target_civ_name": "Rome",
                    "plotter_player_id": 2,
                    "intrigue_type": 1,
                }
            ],
            "pending_steal_techs": [
                {
                    "target_player_id": 1,
                    "target_civ_name": "Rome",
                    "num_techs_to_steal": 1,
                    "stealable_techs": [
                        {
                            "tech_id": 28,
                            "tech_type": "TECH_BANKING",
                            "name": "Banking",
                            "cost": 780,
                        }
                    ],
                }
            ],
        },
        "world_congress": {
            "league_founded": True,
            "league_id": 1,
            "league_name": "World Congress",
            "is_united_nations": False,
            "host_player_id": 0,
            "turns_until_session": 0,
            "turns_until_victory_session": -1,
            "my_remaining_votes": 4,
            "my_spent_votes": 0,
            "my_remaining_proposals": 1,
            "can_propose_now": True,
            "members": [
                {
                    "player_id": 0,
                    "is_met": True,
                    "civ_name": "China",
                    "is_host": True,
                    "total_votes": 4,
                    "remaining_votes": 4,
                    "spent_votes": 0,
                },
                {
                    "player_id": 1,
                    "is_met": True,
                    "civ_name": "Rome",
                    "is_host": False,
                    "total_votes": 3,
                    "remaining_votes": 3,
                    "spent_votes": 0,
                },
                {
                    "player_id": 9,
                    "is_met": False,
                    "civ_name": "SecretUnmetCiv",
                    "is_host": False,
                    "total_votes": 2,
                    "remaining_votes": 2,
                    "spent_votes": 0,
                },
            ],
            "active_resolutions": [
                {
                    "resolution_id": 100,
                    "resolution_type_id": 5,
                    "resolution_type": "RESOLUTION_STANDING_ARMY_TAX",
                    "name": "Standing Army Tax",
                    "choice_data": -1,
                    "can_propose_repeal": True,
                }
            ],
            "pending_proposals": [
                {
                    "resolution_id": 201,
                    "resolution_type_id": 10,
                    "resolution_type": "RESOLUTION_WORLD_FAIR",
                    "direction": "ENACT",
                    "on_hold": False,
                    "proposer_player_id": 0,
                    "proposer_choice": -1,
                    "voter_decision": "RESOLUTION_DECISION_YES_OR_NO",
                    "voter_choices": [],
                    "name": "World's Fair",
                }
            ],
            "proposable_enact_resolutions": [
                {
                    "resolution_type_id": 11,
                    "resolution_type": "RESOLUTION_ARTS_FUNDING",
                    "name": "Arts Funding",
                    "proposer_decision": "RESOLUTION_DECISION_NONE",
                    "valid_choices": [],
                },
                {
                    "resolution_type_id": 12,
                    "resolution_type": "RESOLUTION_SCIENCES_FUNDING",
                    "name": "Sciences Funding",
                    "proposer_decision": "RESOLUTION_DECISION_NONE",
                    "valid_choices": [],
                },
            ],
            "world_projects": [
                {
                    "project_id": 0,
                    "project_type": "LEAGUE_PROJECT_WORLD_FAIR",
                    "name": "World's Fair",
                    "is_active": True,
                    "is_complete": False,
                    "my_contribution": 120,
                    "progress_percent": 35,
                }
            ],
        },
        "culture": {
            "my_tourism": 28,
            "public_opinion_type": "CONTENT",
            "public_opinion_unhappiness": 0,
            "preferred_ideology_branch_id": None,
            "influence_matrix": [
                {
                    "player_id": 1,
                    "is_met": True,
                    "civ_name": "Rome",
                    "their_tourism": 14,
                    "our_influence_on_them": 420,
                    "our_influence_percent": 35,
                    "our_influence_level": "FAMILIAR",
                    "our_tourism_modifier": 25,
                    "their_influence_on_us": 180,
                    "their_influence_percent": 15,
                    "their_influence_level": "EXOTIC",
                },
                {
                    "player_id": 9,
                    "is_met": False,
                    "civ_name": "SecretUnmetCiv",
                    "their_tourism": 99,
                    "our_influence_on_them": 0,
                    "our_influence_percent": 0,
                    "our_influence_level": "UNKNOWN",
                    "our_tourism_modifier": 0,
                    "their_influence_on_us": 0,
                    "their_influence_percent": 0,
                    "their_influence_level": "UNKNOWN",
                },
            ],
            "my_great_work_slots": [
                {
                    "city_id": cap_id,
                    "city_name": cap_name,
                    "building_id": 18,
                    "building_type": "BUILDING_GREAT_LIBRARY",
                    "building_name": "Great Library",
                    "building_class_id": 18,
                    "building_class": "BUILDINGCLASS_GREAT_LIBRARY",
                    "slot_type": "GREAT_WORK_SLOT_LITERATURE",
                    "theming_bonus": 0,
                    "slots": [
                        {
                            "slot_index": 0,
                            "work_index": 10,
                            "work": {
                                "work_index": 10,
                                "great_work_type_id": 1,
                                "great_work_type": "GREAT_WORK_ART_OF_WAR",
                                "great_work_class_id": 1,
                                "great_work_class": "GREAT_WORK_LITERATURE",
                                "name": "The Art of War",
                                "creator_player_id": 0,
                                "creator_civ_name": "China",
                                "era_id": 1,
                                "era_type": "ERA_CLASSICAL",
                                "era_short": "Classical",
                            },
                        },
                        {
                            "slot_index": 1,
                            "work_index": -1,
                            "work": None,
                        },
                    ],
                }
            ],
            "my_swappable_works": {
                "writing_work_index": -1,
                "art_work_index": -1,
                "artifact_work_index": -1,
                "music_work_index": -1,
            },
            "global_swappable_works": [
                {
                    "owner_player_id": 1,
                    "is_met": True,
                    "owner_civ_name": "Rome",
                    "swap_category": "WRITING",
                    "work": {
                        "work_index": 21,
                        "great_work_type_id": 2,
                        "great_work_type": "GREAT_WORK_AENEID",
                        "great_work_class_id": 1,
                        "great_work_class": "GREAT_WORK_LITERATURE",
                        "name": "The Aeneid",
                        "creator_player_id": 1,
                        "creator_civ_name": "Rome",
                        "era_id": 1,
                        "era_type": "ERA_CLASSICAL",
                        "era_short": "Classical",
                    },
                },
                {
                    "owner_player_id": 9,
                    "is_met": False,
                    "owner_civ_name": "SecretUnmetCiv",
                    "swap_category": "ART",
                    "work": {
                        "work_index": 99,
                        "great_work_type_id": 9,
                        "great_work_type": "GREAT_WORK_SECRET",
                        "great_work_class_id": 2,
                        "great_work_class": "GREAT_WORK_ART",
                        "name": "Hidden Painting",
                        "creator_player_id": 9,
                        "creator_civ_name": "SecretUnmetCiv",
                        "era_id": 2,
                        "era_type": "ERA_MEDIEVAL",
                        "era_short": "Medieval",
                    },
                },
            ],
        },
        "victory_stats": {
            "max_turns": 500,
            "civs": [
                {
                    "player_id": 0,
                    "is_met": True,
                    "civ_name": "China",
                    "leader_name": "Wu Zetian",
                    "population": 120000,
                    "crop_yield": 42,
                    "manufactured_goods": 36,
                    "gnp": 55,
                    "land": 280000,
                    "soldiers": 32000,
                    "approval": 78,
                    "literacy": 45.0,
                    "total_score": 412,
                    "score_cities": 32,
                    "score_population": 80,
                    "score_land": 40,
                    "score_wonders": 50,
                    "score_techs": 120,
                    "score_future_tech": 0,
                    "score_policies": 40,
                    "score_great_works": 20,
                    "score_religion": 30,
                    "apollo_completed": False,
                    "spaceship_parts_completed": 0,
                },
                {
                    "player_id": 1,
                    "is_met": True,
                    "civ_name": "Rome",
                    "leader_name": "Augustus Caesar",
                    "population": 95000,
                    "crop_yield": 35,
                    "manufactured_goods": 31,
                    "gnp": 48,
                    "land": 240000,
                    "soldiers": 38000,
                    "approval": 69,
                    "literacy": 41.0,
                    "total_score": 370,
                    "score_cities": 28,
                    "score_population": 68,
                    "score_land": 35,
                    "score_wonders": 25,
                    "score_techs": 112,
                    "score_future_tech": 0,
                    "score_policies": 36,
                    "score_great_works": 36,
                    "score_religion": 30,
                    "apollo_completed": False,
                    "spaceship_parts_completed": 0,
                },
                {
                    "player_id": 9,
                    "is_met": False,
                    "civ_name": "SecretUnmetCiv",
                    "leader_name": "HiddenLeader",
                    "population": 150000,
                    "crop_yield": 50,
                    "manufactured_goods": 44,
                    "gnp": 70,
                    "land": 310000,
                    "soldiers": 45000,
                    "approval": 84,
                    "literacy": 52.0,
                    "total_score": 495,
                    "score_cities": 40,
                    "score_population": 100,
                    "score_land": 50,
                    "score_wonders": 75,
                    "score_techs": 140,
                    "score_future_tech": 0,
                    "score_policies": 45,
                    "score_great_works": 15,
                    "score_religion": 30,
                    "apollo_completed": True,
                    "spaceship_parts_completed": 2,
                },
            ],
        },
    }


def ensure_world_systems_state(sandbox: Any) -> dict[str, Any]:
    """确保 `sandbox._v2_extensions["world_systems"]` 已初始化并返回可变引用。"""
    ext = sandbox._v2_extensions
    if _WORLD_SYS_EXT_KEY not in ext or not isinstance(ext[_WORLD_SYS_EXT_KEY], dict):
        ext[_WORLD_SYS_EXT_KEY] = _build_default_world_systems_state(sandbox)
    return ext[_WORLD_SYS_EXT_KEY]


def get_pending_world_systems_blocking(sandbox: Any) -> tuple[int, str, str] | None:
    """查询世界系统当前是否存在未解除的回合硬阻塞，供 `get_end_turn_status` 联动。"""
    ext = sandbox._v2_extensions
    ws = ext.get(_WORLD_SYS_EXT_KEY)
    if not isinstance(ws, dict):
        return None
    blocking_key = ws.get("pending_blocking")
    if isinstance(blocking_key, str) and blocking_key in _BLOCKING_TYPE_MAP:
        return _BLOCKING_TYPE_MAP[blocking_key]
    return None


def _current_blocking_name(sandbox: Any) -> str:
    """读取当前沙盘的 `blocking_type_name` 供写结果回填。"""
    return sandbox.get_end_turn_status().blocking_type_name


def _clear_blocking_if_matches(ws: dict[str, Any], *blocking_names: str) -> None:
    """若当前挂起阻塞属于指定枚举名之一，则将其清除。"""
    if ws.get("pending_blocking") in blocking_names:
        ws["pending_blocking"] = None


# ---------------------------------------------------------------------------
# 5 项只读查询
# ---------------------------------------------------------------------------


def mock_get_trade_routes_overview(
    sandbox: Any,
    *,
    unit_id: int | None = None,
) -> TradeRoutesOverviewDTO:
    """离线同构查询商路总览；当指定 `unit_id` 时返回其合法候选路线与可换母城。"""
    ws = ensure_world_systems_state(sandbox)
    trade = ws["trade"]
    units = trade["trade_units"]

    queried_unit_id: int | None = None
    potential_destinations: list[dict[str, Any]] = []
    potential_home_cities: list[dict[str, Any]] = []

    if unit_id is not None:
        target_unit = next((u for u in units if u["unit_id"] == unit_id), None)
        if target_unit is None:
            raise LuaRpcError(
                f"Trade unit not found or not a trade unit: {unit_id}",
                code="LUA_RPC_ERROR",
            )
        queried_unit_id = unit_id
        potential_destinations = deepcopy(trade["potential_destinations"])
        is_sea = target_unit.get("domain") == "SEA"
        for c in trade["home_cities"]:
            if c["x"] == target_unit["x"] and c["y"] == target_unit["y"]:
                continue
            if is_sea and not c.get("is_coastal", False):
                continue
            potential_home_cities.append(deepcopy(c))

    return TradeRoutesOverviewDTO.model_validate(
        {
            "num_routes_used": trade["num_routes_used"],
            "num_routes_available": trade["num_routes_available"],
            "active_routes": deepcopy(trade["active_routes"]),
            "incoming_routes": deepcopy(trade["incoming_routes"]),
            "trade_units": deepcopy(units),
            "queried_unit_id": queried_unit_id,
            "potential_destinations": potential_destinations,
            "potential_home_cities": potential_home_cities,
        }
    )


def mock_get_espionage_overview(sandbox: Any) -> EspionageOverviewDTO:
    """离线同构查询间谍/外交官总览、可派驻城市池、密谋与待偷科技池。"""
    ws = ensure_world_systems_state(sandbox)
    esp = ws["espionage"]
    return EspionageOverviewDTO.model_validate(
        {
            "espionage_enabled": esp["espionage_enabled"],
            "spies": deepcopy(esp["spies"]),
            "city_targets": deepcopy(esp["city_targets"]),
            "intrigue_messages": deepcopy(esp["intrigue_messages"]),
            "shareable_intrigues": deepcopy(esp["shareable_intrigues"]),
            "pending_steal_techs": deepcopy(esp["pending_steal_techs"]),
        }
    )


def mock_get_world_congress_overview(sandbox: Any) -> WorldCongressOverviewDTO:
    """离线同构查询世界议会总览（对未遇成员严格执行战争迷雾脱敏）。"""
    ws = ensure_world_systems_state(sandbox)
    wc = ws["world_congress"]
    safe_members: list[dict[str, Any]] = []
    for m in wc["members"]:
        is_met = bool(m.get("is_met", False))
        safe_members.append(
            {
                "player_id": m["player_id"] if is_met else None,
                "civ_name": m["civ_name"] if is_met else "UNKNOWN",
                "is_host": bool(m.get("is_host", False)),
                "total_votes": m["total_votes"],
                "remaining_votes": m["remaining_votes"],
                "spent_votes": m["spent_votes"],
            }
        )
    active_res = deepcopy(wc["active_resolutions"])
    repealable = [r for r in active_res if r.get("can_propose_repeal")]
    return WorldCongressOverviewDTO.model_validate(
        {
            "league_founded": wc["league_founded"],
            "league_id": wc["league_id"],
            "league_name": wc["league_name"],
            "is_united_nations": wc["is_united_nations"],
            "host_player_id": wc["host_player_id"],
            "turns_until_session": wc["turns_until_session"],
            "turns_until_victory_session": wc["turns_until_victory_session"],
            "my_remaining_votes": wc["my_remaining_votes"],
            "my_spent_votes": wc["my_spent_votes"],
            "my_remaining_proposals": wc["my_remaining_proposals"],
            "can_propose_now": wc["can_propose_now"],
            "members": safe_members,
            "active_resolutions": active_res,
            "pending_proposals": deepcopy(wc["pending_proposals"]),
            "proposable_enact_resolutions": deepcopy(wc["proposable_enact_resolutions"]),
            "proposable_repeal_resolutions": repealable,
            "world_projects": deepcopy(wc["world_projects"]),
        }
    )


def mock_get_culture_and_tourism_overview(sandbox: Any) -> CultureTourismOverviewDTO:
    """离线同构查询文化旅游与巨作总览（过滤未遇文明影响矩阵与未遇可交换巨作）。"""
    ws = ensure_world_systems_state(sandbox)
    cul = ws["culture"]
    safe_matrix = [deepcopy(row) for row in cul["influence_matrix"] if row.get("is_met", False)]
    safe_global_swap = [
        deepcopy(item) for item in cul["global_swappable_works"] if item.get("is_met", False)
    ]
    return CultureTourismOverviewDTO.model_validate(
        {
            "my_tourism": cul["my_tourism"],
            "public_opinion_type": cul["public_opinion_type"],
            "public_opinion_unhappiness": cul["public_opinion_unhappiness"],
            "preferred_ideology_branch_id": cul["preferred_ideology_branch_id"],
            "influence_matrix": safe_matrix,
            "my_great_work_slots": deepcopy(cul["my_great_work_slots"]),
            "my_swappable_works": deepcopy(cul["my_swappable_works"]),
            "global_swappable_works": safe_global_swap,
        }
    )


def _compute_mock_demo_metric(civs: list[dict[str, Any]], key: str) -> dict[str, Any]:
    """按原生 Demographics.lua 口径计算 F9 单项极值/均值/排名并对未遇文明脱敏。"""
    my_row = next((c for c in civs if c["player_id"] == 0), civs[0])
    my_val = float(my_row[key])
    best_row = max(civs, key=lambda c: float(c[key]))
    worst_row = min(civs, key=lambda c: float(c[key]))
    avg_val = round(sum(float(c[key]) for c in civs) / max(1, len(civs)), 2)
    rank = 1 + sum(1 for c in civs if c["player_id"] != 0 and float(c[key]) > my_val)
    return {
        "value": my_val,
        "rank": rank,
        "total_civs": len(civs),
        "best_value": float(best_row[key]),
        "best_player_id": best_row["player_id"] if best_row["is_met"] else None,
        "best_civ_name": best_row["civ_name"] if best_row["is_met"] else "UNKNOWN",
        "average_value": avg_val,
        "worst_value": float(worst_row[key]),
        "worst_player_id": worst_row["player_id"] if worst_row["is_met"] else None,
        "worst_civ_name": worst_row["civ_name"] if worst_row["is_met"] else "UNKNOWN",
    }


def mock_get_victory_and_demographics(sandbox: Any) -> VictoryDemographicsDTO:
    """离线同构查询 F9 人口统计、得分榜与五大胜利进度（未遇文明严格脱敏）。"""
    ws = ensure_world_systems_state(sandbox)
    stats = ws["victory_stats"]
    civs = stats["civs"]
    current_turn = int(getattr(sandbox, "_turn_number", 45))
    max_turns = int(stats["max_turns"])

    demographics = {
        metric: _compute_mock_demo_metric(civs, metric)
        for metric in (
            "population",
            "crop_yield",
            "manufactured_goods",
            "gnp",
            "land",
            "soldiers",
            "approval",
            "literacy",
        )
    }

    scores = []
    for c in sorted(civs, key=lambda x: x["total_score"], reverse=True):
        met = bool(c["is_met"])
        scores.append(
            {
                "player_id": c["player_id"] if met else None,
                "is_met": met,
                "civ_name": c["civ_name"] if met else "UNKNOWN",
                "leader_name": c["leader_name"] if met else "UNKNOWN",
                "total_score": c["total_score"],
                "score_cities": c["score_cities"],
                "score_population": c["score_population"],
                "score_land": c["score_land"],
                "score_wonders": c["score_wonders"],
                "score_techs": c["score_techs"],
                "score_future_tech": c["score_future_tech"],
                "score_policies": c["score_policies"],
                "score_great_works": c["score_great_works"],
                "score_religion": c["score_religion"],
            }
        )

    known_science = [
        {
            "player_id": c["player_id"],
            "civ_name": c["civ_name"],
            "apollo_completed": bool(c["apollo_completed"]),
            "spaceship_parts_completed": int(c["spaceship_parts_completed"]),
        }
        for c in civs
        if c["is_met"]
    ]
    my_civ = next((c for c in civs if c["player_id"] == 0), civs[0])
    wc = ws["world_congress"]
    cul = ws["culture"]

    return VictoryDemographicsDTO.model_validate(
        {
            "current_turn": current_turn,
            "max_turns": max_turns,
            "demographics": demographics,
            "scores": scores,
            "victories": {
                "domination": {
                    "enabled": True,
                    "my_original_capitals_controlled": 1,
                    "total_original_capitals": len(civs),
                },
                "science": {
                    "enabled": True,
                    "my_apollo_completed": bool(my_civ["apollo_completed"]),
                    "my_spaceship_parts_completed": int(my_civ["spaceship_parts_completed"]),
                    "spaceship_parts_required": 6,
                    "known_civs_progress": known_science,
                },
                "cultural": {
                    "enabled": True,
                    "my_civs_influential_on": 0,
                    "civs_needed": max(0, len(civs) - 1),
                    "my_tourism": int(cul["my_tourism"]),
                },
                "diplomatic": {
                    "enabled": True,
                    "is_united_nations_active": bool(wc["is_united_nations"]),
                    "votes_needed": 16,
                    "my_total_votes": int(wc["my_remaining_votes"]) + int(wc["my_spent_votes"]),
                },
                "time": {
                    "enabled": True,
                    "current_turn": current_turn,
                    "max_turns": max_turns,
                },
            },
        }
    )


# ---------------------------------------------------------------------------
# 4 项写操作状态机
# ---------------------------------------------------------------------------


def mock_manage_trade_unit(
    sandbox: Any,
    *,
    unit_id: int,
    operation: str,
    params: dict[str, Any] | None = None,
) -> ManageTradeUnitResultDTO:
    """离线同构执行商队/货船的建立商路（ESTABLISH_ROUTE）或更换母城（CHANGE_HOME_CITY）。"""
    ws = ensure_world_systems_state(sandbox)
    trade = ws["trade"]
    p = params or {}
    norm_op = operation.upper()

    unit_idx = next((i for i, u in enumerate(trade["trade_units"]) if u["unit_id"] == unit_id), None)
    if unit_idx is None:
        raise LuaRpcError(
            f"Trade unit not found or not a valid trade unit: {unit_id}",
            code="LUA_RPC_ERROR",
        )
    unit = trade["trade_units"][unit_idx]

    if norm_op == "ESTABLISH_ROUTE":
        tx = p.get("target_x")
        ty = p.get("target_y")
        req_conn = p.get("trade_connection_type")
        req_conn_upper = str(req_conn).upper() if isinstance(req_conn, str) else None
        matched = None
        for dest in trade["potential_destinations"]:
            if dest["target_x"] == tx and dest["target_y"] == ty:
                if (
                    req_conn is None
                    or (isinstance(req_conn, int) and dest["trade_connection_type_id"] == req_conn)
                    or (req_conn_upper is not None and dest["trade_connection_type"] == req_conn_upper)
                ):
                    matched = dest
                    break
        if matched is None:
            raise LuaRpcError(
                "Target plot/connection_type is not a legal trade destination for this unit",
                code="LUA_RPC_ERROR",
            )
        trade["trade_units"].pop(unit_idx)
        trade["num_routes_used"] = int(trade["num_routes_used"]) + 1
        trade["active_routes"].append(
            {
                "from_player_id": 0,
                "to_player_id": matched["target_owner_id"],
                "from_civ_name": "China",
                "to_civ_name": matched["target_civ_name"],
                "from_city_id": unit["home_city_id"],
                "to_city_id": matched["target_city_id"],
                "from_city_name": unit["home_city_name"],
                "to_city_name": matched["target_city_name"],
                "from_x": unit["x"],
                "from_y": unit["y"],
                "to_x": matched["target_x"],
                "to_y": matched["target_y"],
                "domain_id": unit["domain_id"],
                "domain": unit["domain"],
                "turns_left": 30,
                "from_gold_per_turn": matched["my_gold"],
                "to_gold_per_turn": matched["their_gold"],
                "from_science": matched["my_science"],
                "to_science": matched["their_science"],
                "from_food": matched["my_food"],
                "to_food": matched["their_food"],
                "from_production": matched["my_production"],
                "to_production": matched["their_production"],
                "from_religion_id": matched["from_religion_id"],
                "from_religion_pressure": matched["from_pressure"],
                "to_religion_id": matched["to_religion_id"],
                "to_religion_pressure": matched["to_pressure"],
            }
        )
        return ManageTradeUnitResultDTO(
            applied=True,
            operation="ESTABLISH_ROUTE",
            unit_id=unit_id,
            target_x=matched["target_x"],
            target_y=matched["target_y"],
            routes_used_after=trade["num_routes_used"],
            blocking_after=_current_blocking_name(sandbox),
            settle_wait_ms=10,
            timed_out=False,
        )

    if norm_op == "CHANGE_HOME_CITY":
        target_city = None
        tcid = p.get("target_city_id")
        tx = p.get("target_x")
        ty = p.get("target_y")
        for c in trade["home_cities"]:
            if tcid is not None and c["city_id"] == tcid:
                target_city = c
                break
            if tcid is None and c["x"] == tx and c["y"] == ty:
                target_city = c
                break
        if target_city is None:
            raise LuaRpcError(
                "CHANGE_HOME_CITY requires a valid owned target city",
                code="LUA_RPC_ERROR",
            )
        if target_city["x"] == unit["x"] and target_city["y"] == unit["y"]:
            raise LuaRpcError(
                "Trade unit is already stationed at target home city",
                code="LUA_RPC_ERROR",
            )
        unit["x"] = target_city["x"]
        unit["y"] = target_city["y"]
        unit["home_city_id"] = target_city["city_id"]
        unit["home_city_name"] = target_city["name"]
        unit["moves_left"] = 0.0
        unit["is_ready_to_move"] = False
        return ManageTradeUnitResultDTO(
            applied=True,
            operation="CHANGE_HOME_CITY",
            unit_id=unit_id,
            target_x=target_city["x"],
            target_y=target_city["y"],
            routes_used_after=trade["num_routes_used"],
            blocking_after=_current_blocking_name(sandbox),
            settle_wait_ms=10,
            timed_out=False,
        )

    raise LuaRpcError(f"Unsupported trade unit operation: {operation}", code="INVALID_PARAMS")


def mock_manage_espionage(
    sandbox: Any,
    *,
    operation: str,
    params: dict[str, Any] | None = None,
) -> ManageEspionageResultDTO:
    """离线同构执行间谍 4 类写操作（MOVE_SPY / STAGE_COUP / STEAL_TECH / SHARE_INTRIGUE）。"""
    ws = ensure_world_systems_state(sandbox)
    esp = ws["espionage"]
    if not esp.get("espionage_enabled", True):
        raise LuaRpcError("Espionage is disabled by game options", code="LUA_RPC_ERROR")
    p = params or {}
    norm_op = operation.upper()

    if norm_op == "MOVE_SPY":
        agent_idx = p.get("agent_index")
        spy = next((s for s in esp["spies"] if s["agent_index"] == agent_idx), None)
        if spy is None:
            raise LuaRpcError(f"Spy not found for agent_index: {agent_idx}", code="LUA_RPC_ERROR")
        t_pid = p.get("target_player_id", -1)
        t_cid = p.get("target_city_id", -1)
        as_diplo = bool(p.get("as_diplomat", False))
        if t_pid == -1 or t_cid == -1:
            spy["city_x"] = -1
            spy["city_y"] = -1
            spy["city_id"] = None
            spy["city_name"] = ""
            spy["city_owner_id"] = None
            spy["is_diplomat"] = False
            spy["can_stage_coup"] = False
            spy["coup_chance"] = 0
            spy["state_key"] = "TXT_KEY_SPY_STATE_UNASSIGNED"
            spy["state_text"] = "Unassigned"
        else:
            target = next(
                (c for c in esp["city_targets"] if c["player_id"] == t_pid and c["city_id"] == t_cid),
                None,
            )
            if target is None:
                raise LuaRpcError("Target city not found for target_player_id", code="LUA_RPC_ERROR")
            spy["city_id"] = target["city_id"]
            spy["city_name"] = target["city_name"]
            spy["city_owner_id"] = target["player_id"]
            spy["is_diplomat"] = as_diplo
            spy["state_key"] = "TXT_KEY_SPY_STATE_TRAVELLING"
            spy["state_text"] = "Travelling"
            spy["turns_left"] = 1
        return ManageEspionageResultDTO(
            applied=True,
            operation="MOVE_SPY",
            agent_index=agent_idx,
            target_player_id=t_pid,
            target_city_id=t_cid,
            blocking_after=_current_blocking_name(sandbox),
            settle_wait_ms=10,
            timed_out=False,
        )

    if norm_op == "STAGE_COUP":
        agent_idx = p.get("agent_index")
        spy = next((s for s in esp["spies"] if s["agent_index"] == agent_idx), None)
        if spy is None:
            raise LuaRpcError(f"Spy not found for agent_index: {agent_idx}", code="LUA_RPC_ERROR")
        if not spy.get("can_stage_coup", False):
            raise LuaRpcError("City-State has no rival ally to coup or spy not in City-State", code="LUA_RPC_ERROR")
        spy["minor_ally_id"] = 0
        spy["can_stage_coup"] = False
        spy["coup_chance"] = 0
        return ManageEspionageResultDTO(
            applied=True,
            operation="STAGE_COUP",
            agent_index=agent_idx,
            minor_ally_after=0,
            blocking_after=_current_blocking_name(sandbox),
            settle_wait_ms=10,
            timed_out=False,
        )

    if norm_op == "STEAL_TECH":
        tech_spec = p.get("tech")
        target_pid = p.get("target_player_id")
        pending_list = esp["pending_steal_techs"]
        if target_pid is None:
            if len(pending_list) == 1:
                target_pid = pending_list[0]["target_player_id"]
            else:
                raise LuaRpcError("STEAL_TECH requires explicit target_player_id", code="LUA_RPC_ERROR")
        entry = next((e for e in pending_list if e["target_player_id"] == target_pid), None)
        if entry is None or entry["num_techs_to_steal"] <= 0:
            raise LuaRpcError(f"No pending tech to steal from target_player_id={target_pid}", code="LUA_RPC_ERROR")
        matched_tech = None
        for t in entry["stealable_techs"]:
            if (isinstance(tech_spec, int) and t["tech_id"] == tech_spec) or (
                isinstance(tech_spec, str) and t["tech_type"].upper() == tech_spec.upper()
            ):
                matched_tech = t
                break
        if matched_tech is None:
            raise LuaRpcError(f"Requested tech not stealable: {tech_spec}", code="LUA_RPC_ERROR")
        entry["num_techs_to_steal"] -= 1
        entry["stealable_techs"] = [t for t in entry["stealable_techs"] if t["tech_id"] != matched_tech["tech_id"]]
        if entry["num_techs_to_steal"] <= 0:
            esp["pending_steal_techs"] = [e for e in pending_list if e["target_player_id"] != target_pid]
        _clear_blocking_if_matches(ws, "ENDTURN_BLOCKING_STEAL_TECH")
        return ManageEspionageResultDTO(
            applied=True,
            operation="STEAL_TECH",
            target_player_id=target_pid,
            tech_id=matched_tech["tech_id"],
            tech_type=matched_tech["tech_type"],
            blocking_after=_current_blocking_name(sandbox),
            settle_wait_ms=10,
            timed_out=False,
        )

    if norm_op == "SHARE_INTRIGUE":
        target_pid = p.get("target_player_id")
        shareable = esp["shareable_intrigues"]
        idx = next((i for i, x in enumerate(shareable) if x["target_player_id"] == target_pid), None)
        if idx is None:
            raise LuaRpcError("No shareable intrigue available for target_player_id", code="LUA_RPC_ERROR")
        shareable.pop(idx)
        return ManageEspionageResultDTO(
            applied=True,
            operation="SHARE_INTRIGUE",
            target_player_id=target_pid,
            blocking_after=_current_blocking_name(sandbox),
            settle_wait_ms=10,
            timed_out=False,
        )

    raise LuaRpcError(f"Unsupported espionage operation: {operation}", code="INVALID_PARAMS")


def mock_execute_world_congress_action(
    sandbox: Any,
    *,
    operation: str,
    params: dict[str, Any] | None = None,
) -> WorldCongressActionResultDTO:
    """离线同构执行世界议会提案、投票（含弃权与批量分配）与外交胜利投票。"""
    ws = ensure_world_systems_state(sandbox)
    wc = ws["world_congress"]
    p = params or {}
    norm_op = operation.upper()

    if norm_op == "DIPLO_VOTE":
        _clear_blocking_if_matches(ws, "ENDTURN_BLOCKING_DIPLO_VOTE")
        return WorldCongressActionResultDTO(
            applied=True,
            operation="DIPLO_VOTE",
            league_id=wc["league_id"],
            remaining_votes_after=wc["my_remaining_votes"],
            remaining_proposals_after=wc["my_remaining_proposals"],
            blocking_after=_current_blocking_name(sandbox),
            settle_wait_ms=10,
            timed_out=False,
        )

    if not wc.get("league_founded", False):
        raise LuaRpcError("World Congress has not been founded yet", code="LUA_RPC_ERROR")

    if norm_op == "PROPOSE_ENACT":
        if wc["my_remaining_proposals"] <= 0:
            raise LuaRpcError("No remaining World Congress proposals", code="LUA_RPC_ERROR")
        res_spec = p.get("resolution_type")
        matched = next(
            (
                r
                for r in wc["proposable_enact_resolutions"]
                if (isinstance(res_spec, int) and r["resolution_type_id"] == res_spec)
                or (isinstance(res_spec, str) and r["resolution_type"].upper() == res_spec.upper())
            ),
            None,
        )
        if matched is None:
            raise LuaRpcError(f"Cannot propose enacting resolution: {res_spec}", code="LUA_RPC_ERROR")
        wc["my_remaining_proposals"] -= 1
        wc["can_propose_now"] = wc["my_remaining_proposals"] > 0
        wc["pending_proposals"].append(
            {
                "resolution_id": 300 + len(wc["pending_proposals"]),
                "resolution_type_id": matched["resolution_type_id"],
                "resolution_type": matched["resolution_type"],
                "direction": "ENACT",
                "on_hold": False,
                "proposer_player_id": 0,
                "proposer_choice": int(p.get("choice_data", -1)),
                "voter_decision": "RESOLUTION_DECISION_YES_OR_NO",
                "voter_choices": [],
                "name": matched["name"],
            }
        )
        _clear_blocking_if_matches(ws, "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS")
        return WorldCongressActionResultDTO(
            applied=True,
            operation="PROPOSE_ENACT",
            league_id=wc["league_id"],
            remaining_votes_after=wc["my_remaining_votes"],
            remaining_proposals_after=wc["my_remaining_proposals"],
            blocking_after=_current_blocking_name(sandbox),
            settle_wait_ms=10,
            timed_out=False,
        )

    if norm_op == "PROPOSE_REPEAL":
        if wc["my_remaining_proposals"] <= 0:
            raise LuaRpcError("No remaining World Congress proposals", code="LUA_RPC_ERROR")
        res_id = p.get("resolution_id")
        matched = next(
            (r for r in wc["active_resolutions"] if r["resolution_id"] == res_id and r.get("can_propose_repeal")),
            None,
        )
        if matched is None:
            raise LuaRpcError(f"Cannot propose repealing resolution_id={res_id}", code="LUA_RPC_ERROR")
        wc["my_remaining_proposals"] -= 1
        wc["can_propose_now"] = wc["my_remaining_proposals"] > 0
        wc["pending_proposals"].append(
            {
                "resolution_id": matched["resolution_id"],
                "resolution_type_id": matched["resolution_type_id"],
                "resolution_type": matched["resolution_type"],
                "direction": "REPEAL",
                "on_hold": False,
                "proposer_player_id": 0,
                "proposer_choice": matched["choice_data"],
                "voter_decision": "RESOLUTION_DECISION_YES_OR_NO",
                "voter_choices": [],
                "name": matched["name"],
            }
        )
        _clear_blocking_if_matches(ws, "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS")
        return WorldCongressActionResultDTO(
            applied=True,
            operation="PROPOSE_REPEAL",
            league_id=wc["league_id"],
            remaining_votes_after=wc["my_remaining_votes"],
            remaining_proposals_after=wc["my_remaining_proposals"],
            blocking_after=_current_blocking_name(sandbox),
            settle_wait_ms=10,
            timed_out=False,
        )

    if norm_op == "VOTE":
        rem = int(wc["my_remaining_votes"])
        if rem <= 0:
            raise LuaRpcError("No remaining World Congress votes to cast", code="LUA_RPC_ERROR")
        if p.get("abstain") is True:
            cast = int(p["votes"]) if isinstance(p.get("votes"), int) else rem
            if cast <= 0 or cast > rem:
                raise LuaRpcError("Invalid abstain vote count", code="LUA_RPC_ERROR")
        else:
            allocs = p.get("allocations")
            if isinstance(allocs, list):
                cast = sum(abs(int(item["votes"])) for item in allocs)
            elif isinstance(p.get("votes"), int):
                cast = abs(int(p["votes"]))
            else:
                raise LuaRpcError("VOTE requires allocations, single votes, or abstain=true", code="LUA_RPC_ERROR")
            if cast <= 0 or cast > rem:
                raise LuaRpcError(
                    f"Total allocated votes ({cast}) exceed remaining votes ({rem})",
                    code="LUA_RPC_ERROR",
                )
        wc["my_remaining_votes"] = rem - cast
        wc["my_spent_votes"] = int(wc["my_spent_votes"]) + cast
        for m in wc["members"]:
            if m["player_id"] == 0:
                m["remaining_votes"] = wc["my_remaining_votes"]
                m["spent_votes"] = wc["my_spent_votes"]
        if wc["my_remaining_votes"] == 0:
            _clear_blocking_if_matches(ws, "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES")
        return WorldCongressActionResultDTO(
            applied=True,
            operation="VOTE",
            league_id=wc["league_id"],
            remaining_votes_after=wc["my_remaining_votes"],
            remaining_proposals_after=wc["my_remaining_proposals"],
            blocking_after=_current_blocking_name(sandbox),
            settle_wait_ms=10,
            timed_out=False,
        )

    raise LuaRpcError(f"Unsupported world congress operation: {operation}", code="INVALID_PARAMS")


def _match_building_slot_group(
    groups: list[dict[str, Any]],
    city_id: int,
    building_spec: str | int,
) -> dict[str, Any] | None:
    """按城市 ID 与建筑标识（`building_class_id` / `building_class` / `building_type`）定位巨作槽位组。"""
    spec_upper = building_spec.upper() if isinstance(building_spec, str) else None
    for g in groups:
        if g["city_id"] != city_id:
            continue
        if isinstance(building_spec, int) and g["building_class_id"] == building_spec:
            return g
        if spec_upper is not None and (
            g["building_class"].upper() == spec_upper or g["building_type"].upper() == spec_upper
        ):
            return g
    return None


def mock_manage_great_works(
    sandbox: Any,
    *,
    operation: str,
    params: dict[str, Any] | None = None,
) -> ManageGreatWorksResultDTO:
    """离线同构执行巨作槽位移动（MOVE）、挂牌可交换（SET_SWAPPABLE）与跨国交换（SWAP）。"""
    ws = ensure_world_systems_state(sandbox)
    cul = ws["culture"]
    p = params or {}
    norm_op = operation.upper()

    if norm_op == "MOVE":
        src_group = _match_building_slot_group(
            cul["my_great_work_slots"],
            int(p["from_city_id"]),
            p["from_building"],
        )
        dst_group = _match_building_slot_group(
            cul["my_great_work_slots"],
            int(p["to_city_id"]),
            p["to_building"],
        )
        if src_group is None or dst_group is None:
            raise LuaRpcError("Source or destination Great Work building not found", code="LUA_RPC_ERROR")
        f_idx = int(p["from_slot"])
        t_idx = int(p["to_slot"])
        src_slot = next((s for s in src_group["slots"] if s["slot_index"] == f_idx), None)
        dst_slot = next((s for s in dst_group["slots"] if s["slot_index"] == t_idx), None)
        if src_slot is None or dst_slot is None:
            raise LuaRpcError("Source or destination Great Work slot index out of range", code="LUA_RPC_ERROR")
        if src_slot["work_index"] < 0 and dst_slot["work_index"] < 0:
            raise LuaRpcError("Both source and destination Great Work slots are empty", code="LUA_RPC_ERROR")
        src_slot["work_index"], dst_slot["work_index"] = dst_slot["work_index"], src_slot["work_index"]
        src_slot["work"], dst_slot["work"] = dst_slot["work"], src_slot["work"]
        return ManageGreatWorksResultDTO(
            applied=True,
            operation="MOVE",
            settle_wait_ms=10,
            timed_out=False,
        )

    if norm_op == "SET_SWAPPABLE":
        w_class = p.get("work_class")
        w_idx = int(p["work_index"])
        field_key: str | None = None
        if isinstance(w_class, str):
            mapped = _GW_CLASS_ALIAS_MAP.get(w_class.upper())
            if mapped is not None:
                field_key = mapped[1]
        elif isinstance(w_class, int):
            int_map = {
                1: "writing_work_index",
                2: "art_work_index",
                3: "artifact_work_index",
                4: "music_work_index",
            }
            field_key = int_map.get(w_class)
        if field_key is None:
            raise LuaRpcError(f"Unsupported Great Work class: {w_class}", code="LUA_RPC_ERROR")
        cul["my_swappable_works"][field_key] = w_idx
        return ManageGreatWorksResultDTO(
            applied=True,
            operation="SET_SWAPPABLE",
            settle_wait_ms=10,
            timed_out=False,
        )

    if norm_op == "SWAP":
        your_idx = int(p["your_work_index"])
        partner_id = int(p["partner_player_id"])
        their_idx = int(p["their_work_index"])
        partner_item = next(
            (
                item
                for item in cul["global_swappable_works"]
                if item["owner_player_id"] == partner_id
                and item.get("is_met", False)
                and item.get("work") is not None
                and item["work"]["work_index"] == their_idx
            ),
            None,
        )
        if partner_item is None:
            raise LuaRpcError("Cannot swap Great Works with unmet civilization or missing work", code="LUA_RPC_ERROR")
        my_slot = None
        for grp in cul["my_great_work_slots"]:
            for slot in grp["slots"]:
                if slot["work_index"] == your_idx:
                    my_slot = slot
                    break
        if my_slot is None:
            raise LuaRpcError(f"Your Great Work index not found: {your_idx}", code="LUA_RPC_ERROR")
        old_my_work = deepcopy(my_slot["work"])
        my_slot["work_index"] = their_idx
        my_slot["work"] = deepcopy(partner_item["work"])
        partner_item["work"] = old_my_work
        # 清空己方对应挂牌槽位
        for k, v in list(cul["my_swappable_works"].items()):
            if v == your_idx:
                cul["my_swappable_works"][k] = -1
        return ManageGreatWorksResultDTO(
            applied=True,
            operation="SWAP",
            settle_wait_ms=10,
            timed_out=False,
        )

    raise LuaRpcError(f"Unsupported great works operation: {operation}", code="INVALID_PARAMS")


__all__: list[str] = [
    "ensure_world_systems_state",
    "get_pending_world_systems_blocking",
    "mock_execute_world_congress_action",
    "mock_get_culture_and_tourism_overview",
    "mock_get_espionage_overview",
    "mock_get_trade_routes_overview",
    "mock_get_victory_and_demographics",
    "mock_get_world_congress_overview",
    "mock_manage_espionage",
    "mock_manage_great_works",
    "mock_manage_trade_unit",
]

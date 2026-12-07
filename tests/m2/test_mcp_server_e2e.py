"""M2S6 WP1 MCP 协议服务层（`server.py`）静态审计与双传输 E2E 测试集。

覆盖验收项：
    - S6-01：AST 静态红线审计（零 `print()`、零 `sys.stdout`、严格单向依赖白名单、
      `__init__.py` 未重导出 `server`）；
    - S6-02：18 个 MCP Tools 名称、参数名与默认值契约校验（100% 对齐内部接口设计 §七），
      以及基线工具（`save_turn_snapshot` 返回 `str` 等）向后兼容；
    - S6-03：安全门控态（`ReadOnlyBlockedDTO`、`ConfirmRequiredDTO`）与阻塞业务态正常返回
      （`is_error=False`），`Civ5McpError` 与未预期异常均返回 `CallToolResult(is_error=True)`
      封装的 `ToolErrorDTO` JSON（零堆栈泄露）；
    - S6-04：`stdio` 进程 `stdout` 零非 JSON-RPC 脏字节校验、`stdio` 模拟 LIVE
      （复用 `simulated_lua_worker.py` 实证 `end_turn` 1 帧吸收与 `wait_for_next_turn`）
      以及 `streamable-http`（`/mcp`）双客户端并发无冲突验真。
"""

from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
import pytest

import civ5_agent_console.mcp_server as mcp_server_pkg
from civ5_agent_console.mcp_server.config import (
    McpServerConfig,
    resolve_default_mock_snapshot_path,
    resolve_repo_root,
)
from civ5_agent_console.mcp_server.server import (
    SERVER_INSTRUCTIONS,
    SERVER_NAME,
    STREAMABLE_HTTP_PATH,
    create_civ5_mcp_server,
    run_civ5_mcp_server,
)
from civ5_agent_console.schemas import (
    ActionExecutionResultDTO,
    AdoptPolicyResultDTO,
    BridgeStatusDTO,
    CityAttackResultDTO,
    CityDetailDTO,
    ConfirmRequiredDTO,
    EmpireIntelDTO,
    EndTurnResultDTO,
    LoadSnapshotResultDTO,
    NextTurnSyncResultDTO,
    ProgressionOptionsDTO,
    PromoteUnitResultDTO,
    PurchaseItemResultDTO,
    PurchasePlotResultDTO,
    ReadOnlyBlockedDTO,
    SetProductionResultDTO,
    SetResearchResultDTO,
    SnapshotV2Document,
    SwitchModeResultDTO,
    ToolErrorDTO,
    TurnOverviewDTO,
    UnitTacticalContextDTO,
)

REPO_ROOT = resolve_repo_root()
SRC_ROOT = REPO_ROOT / "src"
SERVER_FILE = SRC_ROOT / "civ5_agent_console" / "mcp_server" / "server.py"
MCP_INIT_FILE = SRC_ROOT / "civ5_agent_console" / "mcp_server" / "__init__.py"
DEFAULT_SNAPSHOT_PATH = resolve_default_mock_snapshot_path()
M2_TESTS_DIR = str(Path(__file__).resolve().parent)

_SERVER_ALLOWED_LOCAL_SUBMODULES: frozenset[str] = frozenset({"config", "errors", "runtime"})
_SERVER_FORBIDDEN_IMPORTS: frozenset[str] = frozenset(
    {
        "sqlite3",
        "sqlite_ipc",
        "mock_sandbox",
        "snapshot_store",
        "normalizer",
        "safety_guard",
        "cli",
    }
)

# 与《模块2内部接口设计.md》§七 严格对齐的 18 个工具契约：(参数列表, required 列表, 默认值映射)
EXPECTED_18_TOOL_CONTRACTS: dict[str, tuple[list[str], list[str], dict[str, Any]]] = {
    "get_turn_overview": ([], [], {}),
    "get_unit_context_and_candidates": (["unit_id", "radius"], ["unit_id"], {"radius": 3}),
    "execute_unit_step": (
        [
            "unit_id",
            "action_type",
            "target_x",
            "target_y",
            "allow_declare_war",
            "confirm_token",
        ],
        ["unit_id", "action_type", "target_x", "target_y"],
        {"allow_declare_war": False, "confirm_token": None},
    ),
    "save_turn_snapshot": (["tag"], ["tag"], {}),
    "load_turn_snapshot": (["snapshot_path"], ["snapshot_path"], {}),
    "get_bridge_status": (["include_end_turn_status"], [], {"include_end_turn_status": True}),
    "switch_to_live": (["live_db_path"], [], {"live_db_path": None}),
    "wait_for_next_turn": (
        ["timeout_sec", "after_turn_seq", "interrupt_on_diplo_prompt"],
        [],
        {"timeout_sec": 60.0, "after_turn_seq": None, "interrupt_on_diplo_prompt": True},
    ),
    "get_empire_intel": (
        ["scope", "include_details"],
        [],
        {"scope": "ALL", "include_details": False},
    ),
    "get_city_detail": (["city_id", "include_purchasable"], ["city_id"], {"include_purchasable": True}),
    "get_progression_options": (
        ["scope", "unit_id"],
        [],
        {"scope": "ALL", "unit_id": None},
    ),
    "execute_city_attack": (
        ["city_id", "target_x", "target_y", "allow_declare_war", "confirm_token"],
        ["city_id", "target_x", "target_y"],
        {"allow_declare_war": False, "confirm_token": None},
    ),
    "purchase_city_asset": (
        [
            "city_id",
            "asset_kind",
            "item",
            "yield_type",
            "target_x",
            "target_y",
            "confirm_token",
        ],
        ["city_id", "asset_kind"],
        {
            "item": None,
            "yield_type": "GOLD",
            "target_x": None,
            "target_y": None,
            "confirm_token": None,
        },
    ),
    "set_city_production": (
        ["city_id", "order_category", "item", "clear_queue"],
        ["city_id", "order_category", "item"],
        {"clear_queue": True},
    ),
    "set_research_tech": (["tech"], ["tech"], {}),
    "adopt_policy": (["target", "target_category"], ["target"], {"target_category": "POLICY"}),
    "promote_unit": (["unit_id", "promotion"], ["unit_id", "promotion"], {}),
    "end_turn": (
        ["auto_skip_ready_units", "confirm_token"],
        [],
        {"auto_skip_ready_units": False, "confirm_token": None},
    ),
    # M2V2-WPA（+5 项，累计 23 项）
    "get_game_metadata": ([], [], {}),
    "get_explored_map": (
        ["page", "page_size", "x1", "y1", "x2", "y2", "only_visible"],
        [],
        {
            "page": 1,
            "page_size": 200,
            "x1": None,
            "y1": None,
            "x2": None,
            "y2": None,
            "only_visible": False,
        },
    ),
    "get_notifications": ([], [], {}),
    "get_tech_tree": ([], [], {}),
    "preview_unit_path": (
        ["unit_id", "targets", "ignore_friendly_blocking"],
        ["unit_id", "targets"],
        {"ignore_friendly_blocking": True},
    ),
    "execute_unit_mission": (
        [
            "unit_id",
            "mission_category",
            "target_x",
            "target_y",
            "build_type",
            "allow_declare_war",
            "settle_delay_sec",
            "confirm_token",
        ],
        ["unit_id", "mission_category"],
        {
            "target_x": None,
            "target_y": None,
            "build_type": None,
            "allow_declare_war": False,
            "settle_delay_sec": None,
            "confirm_token": None,
        },
    ),
    # M2V2-WPB（+7 项，累计 30 项）
    "get_city_production_options": (
        ["city_id", "include_unavailable"],
        ["city_id"],
        {"include_unavailable": True},
    ),
    "get_city_citizens": (["city_id"], ["city_id"], {}),
    "get_pending_city_capture": ([], [], {}),
    "resolve_city_capture": (
        ["decision", "city_id", "confirm_token"],
        ["decision"],
        {"city_id": None, "confirm_token": None},
    ),
    "manage_city_status": (
        ["city_id", "action", "confirm_token"],
        ["city_id", "action"],
        {"confirm_token": None},
    ),
    "manage_city_citizens": (
        [
            "city_id",
            "operation",
            "plot_index",
            "x",
            "y",
            "building",
            "focus_type",
            "avoid_growth",
            "enabled",
        ],
        ["city_id", "operation"],
        {
            "plot_index": None,
            "x": None,
            "y": None,
            "building": None,
            "focus_type": None,
            "avoid_growth": None,
            "enabled": None,
        },
    ),
    "manage_city_queue_and_buildings": (
        ["city_id", "operation", "queue_index", "building", "confirm_token"],
        ["city_id", "operation"],
        {"queue_index": None, "building": None, "confirm_token": None},
    ),
    # M2V2-WPC（+8 项，累计 38 项）
    "get_religion_overview": ([], [], {}),
    "get_ideology_and_special_choices": ([], [], {}),
    "found_pantheon": (["belief"], ["belief"], {}),
    "found_or_enhance_religion": (
        [
            "mode",
            "religion",
            "custom_name",
            "pantheon_belief",
            "founder_belief",
            "follower_belief",
            "bonus_belief",
            "enhancer_belief",
            "reformation_belief",
            "city_x",
            "city_y",
        ],
        ["mode"],
        {
            "religion": None,
            "custom_name": None,
            "pantheon_belief": None,
            "founder_belief": None,
            "follower_belief": None,
            "bonus_belief": None,
            "enhancer_belief": None,
            "reformation_belief": None,
            "city_x": None,
            "city_y": None,
        },
    ),
    "set_faith_purchase_preference": (
        ["purchase_type", "item"],
        ["purchase_type"],
        {"item": None},
    ),
    "choose_ideology": (
        ["ideology", "is_revolution", "confirm_token"],
        [],
        {"ideology": None, "is_revolution": False, "confirm_token": None},
    ),
    "choose_free_great_person": (
        ["unit_type", "source_kind"],
        ["unit_type"],
        {"source_kind": None},
    ),
    "choose_archaeology_action": (
        ["choice", "plot_x", "plot_y", "unit_id"],
        ["choice"],
        {"plot_x": None, "plot_y": None, "unit_id": None},
    ),
    # M2V2-WPD（+7 项，累计 45 项）
    "get_diplomacy_overview": (
        ["include_tradeable", "include_current_deals"],
        [],
        {"include_tradeable": True, "include_current_deals": True},
    ),
    "get_pending_diplo_prompt": ([], [], {}),
    "get_city_states_overview": ([], [], {}),
    "propose_or_execute_deal": (
        [
            "target_player_id",
            "deal_spec",
            "evaluate_only",
            "evaluate_mode",
            "is_peace_negotiation",
            "close_after",
            "confirm_token",
        ],
        ["target_player_id", "deal_spec"],
        {
            "evaluate_only": False,
            "evaluate_mode": None,
            "is_peace_negotiation": False,
            "close_after": True,
            "confirm_token": None,
        },
    ),
    "execute_diplomacy_action": (
        ["target_player_id", "action_type", "extra_params", "confirm_token"],
        ["target_player_id", "action_type"],
        {"extra_params": None, "confirm_token": None},
    ),
    "respond_to_diplo_prompt": (
        [
            "response_action",
            "counter_deal_spec",
            "response_index",
            "target_player_id",
            "event_name",
            "data2",
            "leave_after",
            "confirm_token",
        ],
        ["response_action"],
        {
            "counter_deal_spec": None,
            "response_index": None,
            "target_player_id": None,
            "event_name": None,
            "data2": None,
            "leave_after": None,
            "confirm_token": None,
        },
    ),
    "execute_city_state_action": (
        [
            "minor_player_id",
            "action_type",
            "gold_amount",
            "unit_id",
            "plot_x",
            "plot_y",
            "disable",
            "confirm_token",
        ],
        ["minor_player_id", "action_type"],
        {
            "gold_amount": None,
            "unit_id": None,
            "plot_x": None,
            "plot_y": None,
            "disable": None,
            "confirm_token": None,
        },
    ),
    # M2V2-WPE（+9 项，累计永久固定 54 项）
    "get_trade_routes_overview": (
        ["unit_id"],
        [],
        {"unit_id": None},
    ),
    "get_espionage_overview": ([], [], {}),
    "get_world_congress_overview": ([], [], {}),
    "get_culture_and_tourism_overview": ([], [], {}),
    "get_victory_and_demographics": ([], [], {}),
    "manage_trade_unit": (
        [
            "unit_id",
            "operation",
            "target_city_id",
            "target_x",
            "target_y",
            "trade_connection_type",
        ],
        ["unit_id", "operation"],
        {
            "target_city_id": None,
            "target_x": None,
            "target_y": None,
            "trade_connection_type": None,
        },
    ),
    "manage_espionage": (
        [
            "operation",
            "agent_index",
            "target_player_id",
            "target_city_id",
            "as_diplomat",
            "tech",
            "plotter_player_id",
            "intrigue_type",
            "confirm_token",
        ],
        ["operation"],
        {
            "agent_index": None,
            "target_player_id": None,
            "target_city_id": None,
            "as_diplomat": False,
            "tech": None,
            "plotter_player_id": None,
            "intrigue_type": None,
            "confirm_token": None,
        },
    ),
    "execute_world_congress_action": (
        [
            "operation",
            "resolution_type",
            "resolution_id",
            "choice",
            "allocations",
            "votes",
            "direction",
            "abstain",
            "target_player_id",
        ],
        ["operation"],
        {
            "resolution_type": None,
            "resolution_id": None,
            "choice": None,
            "allocations": None,
            "votes": None,
            "direction": None,
            "abstain": False,
            "target_player_id": None,
        },
    ),
    "manage_great_works": (
        [
            "operation",
            "from_city_id",
            "from_building",
            "from_slot",
            "to_city_id",
            "to_building",
            "to_slot",
            "work_class",
            "work_index",
            "your_work_index",
            "partner_player_id",
            "their_work_index",
        ],
        ["operation"],
        {
            "from_city_id": None,
            "from_building": None,
            "from_slot": None,
            "to_city_id": None,
            "to_building": None,
            "to_slot": None,
            "work_class": None,
            "work_index": None,
            "your_work_index": None,
            "partner_player_id": None,
            "their_work_index": None,
        },
    ),
}

# 用于 stdio / streamable-http 子进程自举（WP2 cli.py 实现前使用纯内联引导启动 run_civ5_mcp_server）
_SERVER_SUBPROCESS_BOOTSTRAP = """
import json
import sys
from pathlib import Path

from civ5_agent_console.mcp_server.config import McpServerConfig
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
from civ5_agent_console.mcp_server.server import run_civ5_mcp_server

overrides = json.loads(sys.argv[1])
cfg = McpServerConfig.from_env_and_args(cli_overrides=overrides, env={})
runtime = Civ5BridgeRuntime.from_config(cfg)
run_civ5_mcp_server(runtime)
"""

# 对齐 M2S4 LivePayloadNormalizer 契约的模拟 Lua 子进程（复用 SimulatedLuaWorker 传输层）
_LIVE_WORKER_BOOTSTRAP = r'''
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from simulated_lua_worker import SimulatedLuaWorker, _is_int_strict


class E2ELiveLuaWorker(SimulatedLuaWorker):
    def _build_turn_overview(self):
        return {
            "turn_number": self.current_turn,
            "active_player_id": self.active_player,
            "player_civ": "中国",
            "yields": {
                "gold": 265,
                "gold_per_turn": 15,
                "science_per_turn": 42,
                "culture_per_turn": 18,
                "faith_per_turn": 6,
                "faith_total": 95,
                "happiness": 7,
                "strategic_resources": {"RESOURCE_HORSES": 4},
                "luxury_resources": {"RESOURCE_SILK": 1},
            },
            "our_units": [
                {
                    "unit_id": 101,
                    "name": "第1侦察队",
                    "unit_type": "UNIT_SCOUT",
                    "domain": "LAND",
                    "x": 14,
                    "y": 18,
                    "hp": 100,
                    "max_hp": 100,
                    "moves_left": 2.0,
                    "max_moves": 2.0,
                    "combat_str": 5,
                    "ranged_str": 0,
                    "range": 0,
                    "is_fortified": False,
                    "can_act": True,
                }
            ],
            "visible_enemies": [
                {
                    "enemy_id": "63:501",
                    "owner_id": 63,
                    "owner_name": "蛮族",
                    "is_barbarian": True,
                    "unit_type": "UNIT_BARBARIAN_ARCHER",
                    "x": 14,
                    "y": 17,
                    "hp": 35,
                    "combat_str": 4,
                    "ranged_str": 7,
                    "enemy_killed": False,
                }
            ],
            "our_cities": [
                {
                    "city_id": 1,
                    "name": "北京",
                    "x": 11,
                    "y": 15,
                    "pop": 7,
                    "hp": 100,
                    "max_hp": 200,
                    "current_production": "UNIT_COMPOSITE_BOWMAN",
                    "turns_left": 2,
                    "can_range_strike": True,
                }
            ],
            "visible_enemy_cities": {},
            "end_turn_status": {
                "is_turn_active": self.is_turn_active,
                "can_end_turn_now": (not self._skip_blocked_pending) and self.is_turn_active,
                "blocking_type_id": 1 if self._skip_blocked_pending else -1,
                "blocking_type_name": "ENDTURN_BLOCKING_UNITS" if self._skip_blocked_pending else "NO_BLOCKING",
                "blocking_unit_id": 101 if self._skip_blocked_pending else None,
            },
        }

    def _dispatch_rpc(self, req_id: int, method: str, params: dict) -> None:
        if self.status == "AI_TURN_LOCKED" and method not in {
            "ping",
            "test_large_payload",
            "get_turn_overview",
            "get_empire_economy",
            "get_visibility_summary",
            "get_city_detail",
            "get_end_turn_status",
            "get_research_options",
            "get_policy_options",
            "get_unit_promotions",
        }:
            self._send_rpc_response(
                req_id,
                ok=False,
                error="AI_TURN_LOCKED: 非玩家活动回合禁止调用该方法",
            )
            return

        if method == "get_empire_economy":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "gold": 265,
                    "gold_per_turn": 15,
                    "science_per_turn": 42,
                    "culture_per_turn": 18,
                    "faith_per_turn": 6,
                    "faith_total": 95,
                    "happiness": 7,
                    "is_golden_age": False,
                    "strategic_resources": {"RESOURCE_HORSES": 4},
                    "luxury_resources": {},
                },
            )
            return

        if method == "get_visibility_summary":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "visible_enemies": [
                        {
                            "enemy_id": "63:501",
                            "owner_id": 63,
                            "owner_name": "蛮族",
                            "is_barbarian": True,
                            "unit_type": "UNIT_BARBARIAN_ARCHER",
                            "x": 14,
                            "y": 17,
                            "hp": 35,
                        }
                    ],
                    "visible_enemy_cities": {},
                },
            )
            return

        if method == "get_city_detail":
            city_id = params.get("city_id")
            if not _is_int_strict(city_id) or city_id != 1:
                self._send_rpc_response(req_id, ok=False, error=f"CITY_NOT_FOUND: {city_id!r}")
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "city": {
                        "city_id": 1,
                        "name": "北京",
                        "x": 11,
                        "y": 15,
                        "pop": 7,
                        "hp": 100,
                        "max_hp": 200,
                        "combat_str": 16,
                        "is_capital": True,
                    },
                    "yields": {
                        "food": 18,
                        "food_net": 4,
                        "turns_to_growth": 5,
                        "production": 14,
                        "gold": 12,
                        "science": 16,
                        "culture": 8,
                        "faith": 4,
                    },
                    "production_state": {
                        "current_item": "UNIT_COMPOSITE_BOWMAN",
                        "order_queue_length": 1,
                        "turns_left": 2,
                    },
                    "built_buildings": [
                        {"building_id": 1, "building_type": "BUILDING_PALACE", "name": "宫殿", "count": 1}
                    ],
                    "ranged_attack_targets": {},
                    "purchasable_buildings": [
                        {
                            "building_id": 11,
                            "building_type": "BUILDING_WALLS",
                            "name": "城墙",
                            "gold_cost": 240,
                            "faith_cost": 0,
                            "can_afford_gold_now": True,
                            "can_afford_faith_now": False,
                        }
                    ],
                    "purchasable_units": {},
                    "purchasable_plots": {},
                },
            )
            return

        if method == "get_end_turn_status":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "is_turn_active": self.is_turn_active,
                    "can_end_turn_now": (not self._skip_blocked_pending) and self.is_turn_active,
                    "blocking_type_id": 1 if self._skip_blocked_pending else -1,
                    "blocking_type_name": "ENDTURN_BLOCKING_UNITS" if self._skip_blocked_pending else "NO_BLOCKING",
                    "blocking_unit_id": 101 if self._skip_blocked_pending else None,
                },
            )
            return

        if method == "get_unit_context":
            unit_id = params.get("unit_id")
            if not _is_int_strict(unit_id) or unit_id != 101:
                self._send_rpc_response(req_id, ok=False, error="UNIT_NOT_FOUND: 单位不存在")
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "unit": {
                        "unit_id": 101,
                        "name": "第1侦察队",
                        "unit_type": "UNIT_SCOUT",
                        "domain": "LAND",
                        "x": 14,
                        "y": 18,
                        "hp": 100,
                        "max_hp": 100,
                        "moves_left": 2.0,
                        "max_moves": 2.0,
                    },
                    "surrounding_tiles": [
                        {
                            "x": 14,
                            "y": 18,
                            "distance": 0,
                            "visibility": "VISIBLE",
                            "terrain": "TERRAIN_PLAINS",
                            "is_hills": True,
                            "has_river": True,
                            "friendly_unit_id": 101,
                        },
                        {
                            "x": 15,
                            "y": 18,
                            "distance": 1,
                            "visibility": "VISIBLE",
                            "terrain": "TERRAIN_GRASS",
                        },
                    ],
                    "candidate_actions": [
                        {
                            "action_id": "101:MOVE_STEP:15:18",
                            "action_type": "MOVE_STEP",
                            "target_x": 15,
                            "target_y": 18,
                            "estimated_cost_moves": 1.0,
                        }
                    ],
                },
            )
            return

        if method == "get_research_options":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "science_per_turn": 42,
                    "current_research": {
                        "tech_id": 18,
                        "tech_type": "TECH_CONSTRUCTION",
                        "name": "建筑学",
                        "cost": 105,
                        "progress": 42,
                        "turns_left": 2,
                        "is_current": True,
                    },
                    "available_techs": {},
                    "researched_techs": ["TECH_AGRICULTURE"],
                },
            )
            return

        if method == "get_policy_options":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "culture": 120,
                    "culture_per_turn": 18,
                    "next_policy_cost": 105,
                    "can_adopt_now": True,
                    "policy_branches": [
                        {"branch_id": 0, "branch_type": "POLICY_BRANCH_TRADITION", "name": "传统", "unlocked": True}
                    ],
                    "unlockable_branches": {},
                    "adoptable_policies": {},
                    "adopted_policies": ["POLICY_TRADITION"],
                },
            )
            return

        if method == "get_unit_promotions":
            unit_id = params.get("unit_id")
            if not _is_int_strict(unit_id) or unit_id != 101:
                self._send_rpc_response(req_id, ok=False, error="UNIT_NOT_FOUND: 单位不存在")
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "unit_id": 101,
                    "unit_type": "UNIT_SCOUT",
                    "name": "第1侦察队",
                    "hp": 100,
                    "max_hp": 100,
                    "level": 1,
                    "experience": 5,
                    "experience_needed": 10,
                    "earned_promotions": {},
                    "available_promotions": {},
                },
            )
            return

        if method == "end_turn":
            auto_skip = bool(params.get("auto_skip_ready_units", False))
            if auto_skip and self._skip_blocked_pending:
                self._skip_blocked_pending = False
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "turn_ended": False,
                        "ended_turn_number": self.current_turn,
                        "auto_skipped_unit_ids": [101],
                        "status": "BLOCKED",
                        "blocking_info": {
                            "is_turn_active": True,
                            "can_end_turn_now": True,
                            "blocking_type_id": -1,
                            "blocking_type_name": "NO_BLOCKING",
                        },
                    },
                )
                return

            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "turn_ended": True,
                    "ended_turn_number": self.current_turn,
                    "auto_skipped_unit_ids": [101] if auto_skip else {},
                    "status": "WAITING_NEXT_TURN",
                    "blocking_info": None,
                },
            )
            self.status = "AI_TURN_LOCKED"
            self.is_turn_active = False
            self._advance_at = time.monotonic() + self.auto_advance_delay
            self._write_heartbeat()
            return

        super()._dispatch_rpc(req_id, method, params)


worker = E2ELiveLuaWorker(
    Path(sys.argv[2]),
    poll_interval=0.01,
    heartbeat_interval=0.1,
    auto_advance_delay=float(sys.argv[4]),
    first_skip_blocked=sys.argv[5] == "1",
    stop_file=Path(sys.argv[3]),
)
worker.run_forever()
'''


class _LiveWorkerProcess:
    """管理与 Schema 对齐的模拟 Lua 子进程生命周期（防止 Windows 句柄残留）。"""

    def __init__(
        self,
        db_path: Path,
        *,
        auto_advance_delay: float = 0.2,
        first_skip_blocked: bool = False,
        ready_timeout: float = 6.0,
    ) -> None:
        self.db_path = db_path
        self.stop_file = db_path.with_suffix(".stop")
        self.auto_advance_delay = auto_advance_delay
        self.first_skip_blocked = first_skip_blocked
        self.ready_timeout = ready_timeout
        self.process: subprocess.Popen[str] | None = None

    def __enter__(self) -> _LiveWorkerProcess:
        import sqlite3

        if self.stop_file.exists():
            self.stop_file.unlink()
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                _LIVE_WORKER_BOOTSTRAP,
                M2_TESTS_DIR,
                str(self.db_path),
                str(self.stop_file),
                str(self.auto_advance_delay),
                "1" if self.first_skip_blocked else "0",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + self.ready_timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                _, err = self.process.communicate()
                self._close_pipes()
                raise RuntimeError(f"E2E 模拟 Lua 子进程提前退出: {err}")
            if self.db_path.is_file():
                try:
                    conn = sqlite3.connect(
                        f"{self.db_path.resolve().as_uri()}?mode=ro",
                        timeout=0.5,
                        uri=True,
                    )
                    try:
                        row = conn.execute(
                            "SELECT Value FROM SimpleValues WHERE Name = 'bridge_heartbeat'"
                        ).fetchone()
                        if row is not None and row[0] is not None:
                            return self
                    finally:
                        conn.close()
                except sqlite3.Error:
                    pass
            time.sleep(0.02)
        self._stop()
        raise RuntimeError("E2E 模拟 Lua 子进程启动超时")

    def _close_pipes(self) -> None:
        if self.process is None:
            return
        for pipe in (self.process.stdout, self.process.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass

    def _stop(self) -> None:
        proc = self.process
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    self.stop_file.write_text("stop", encoding="utf-8")
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.5)
        finally:
            self._close_pipes()
            if self.stop_file.exists():
                try:
                    self.stop_file.unlink()
                except OSError:
                    pass

    def __exit__(self, *_exc: object) -> None:
        self._stop()


def _reserve_free_port() -> int:
    """申请一个当前空闲的回环 TCP 端口用于 streamable-http E2E。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _build_server_env() -> dict[str, str]:
    """构造带 PYTHONPATH 的子进程环境变量（兼容非 editable 安装与隔离运行）。"""
    import os

    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    src_str = str(SRC_ROOT)
    env["PYTHONPATH"] = f"{src_str}{os.pathsep}{existing}" if existing else src_str
    return env


def _make_stdio_server_params(cli_overrides: dict[str, Any]) -> StdioServerParameters:
    """构造以独立子进程启动 `run_civ5_mcp_server` 的 `StdioServerParameters`。"""
    return StdioServerParameters(
        command=sys.executable,
        args=["-c", _SERVER_SUBPROCESS_BOOTSTRAP, json.dumps(cli_overrides)],
        env=_build_server_env(),
        cwd=str(REPO_ROOT),
    )


def _extract_text(result: Any) -> str:
    """从 MCP CallToolResult 提取首段文本内容。"""
    assert result.content, f"期望非空 content，实际收到 {result!r}"
    first = result.content[0]
    text = getattr(first, "text", None)
    assert isinstance(text, str), f"期望 TextContent.text 为 str，实际收到 {first!r}"
    return text


def _parse_json_result(result: Any) -> dict[str, Any]:
    """断言调用未触发协议错误并解析 JSON 字典。"""
    assert result.is_error is False, f"预期 is_error=False，实际出错: {_extract_text(result)}"
    data = json.loads(_extract_text(result))
    assert isinstance(data, dict)
    return data


def _parse_error_dto(result: Any) -> ToolErrorDTO:
    """断言调用返回 `CallToolResult(is_error=True)` 且内容合法反序列化为 `ToolErrorDTO`。"""
    assert result.is_error is True, f"预期 is_error=True，实际成功返回: {_extract_text(result)}"
    return ToolErrorDTO.model_validate_json(_extract_text(result))


async def _wait_for_tcp_port(host: str, port: int, proc: subprocess.Popen[str], timeout_sec: float = 8.0) -> None:
    """轮询等待 streamable-http 服务器端口就绪，若进程提前退出则直接报错。"""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate()
            raise RuntimeError(f"streamable-http 服务端提前退出 rc={proc.returncode}: out={out!r} err={err!r}")
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return
        except OSError:
            await asyncio.sleep(0.05)
    raise TimeoutError(f"等待 {host}:{port} 就绪超时（>{timeout_sec}s）")


# ---------------------------------------------------------------------------
# 1. S6-01：AST 静态红线与依赖白名单审计
# ---------------------------------------------------------------------------


def test_server_ast_compliance_and_package_isolation() -> None:
    """S6-01：校验 server.py 零 print/stdout、严格单向依赖白名单且 __init__.py 未重导出。"""
    source = SERVER_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(SERVER_FILE))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "print", f"server.py:{node.lineno} 禁止调用 print()"
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert not (node.value.id == "sys" and node.attr == "stdout"), (
                f"server.py:{node.lineno} 禁止访问 sys.stdout"
            )
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in _SERVER_FORBIDDEN_IMPORTS, f"禁止导入 {alias.name}"
                assert (
                    root in sys.stdlib_module_names
                    or root in {"mcp", "pydantic"}
                    or alias.name.startswith("civ5_agent_console.schemas")
                    or alias.name
                    in {f"civ5_agent_console.mcp_server.{m}" for m in _SERVER_ALLOWED_LOCAL_SUBMODULES}
                ), f"超出 server.py 白名单导入: {alias.name}"
        if isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            if node.level == 0 and mod_name == "sys":
                assert all(a.name != "stdout" for a in node.names), "禁止从 sys 导入 stdout"
            if node.level > 0:
                assert node.level == 1 and (
                    mod_name in _SERVER_ALLOWED_LOCAL_SUBMODULES
                    or mod_name.startswith("_tools_v2_")
                ), (
                    f"server.py 仅允许相对导入 {sorted(_SERVER_ALLOWED_LOCAL_SUBMODULES)} 或 _tools_v2_*，实际 {mod_name!r}"
                )
            else:
                root = mod_name.split(".")[0]
                assert root not in _SERVER_FORBIDDEN_IMPORTS, f"禁止从 {mod_name} 导入"
                assert (
                    root in sys.stdlib_module_names
                    or root in {"mcp", "pydantic"}
                    or mod_name.startswith("civ5_agent_console.schemas")
                    or mod_name
                    in {f"civ5_agent_console.mcp_server.{m}" for m in _SERVER_ALLOWED_LOCAL_SUBMODULES}
                ), f"超出 server.py 白名单导入: {mod_name}"

    assert "server" not in getattr(mcp_server_pkg, "__all__", [])
    assert "create_civ5_mcp_server" not in getattr(mcp_server_pkg, "__all__", [])
    init_source = MCP_INIT_FILE.read_text(encoding="utf-8")
    init_tree = ast.parse(init_source, filename=str(MCP_INIT_FILE))
    for node in ast.walk(init_tree):
        if isinstance(node, ast.Import):
            assert all("server" not in a.name for a in node.names)
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert "server" not in mod
            assert all("server" not in a.name for a in node.names)


# ---------------------------------------------------------------------------
# 2. S6-02 / S6-03：stdio MOCK 全 18 工具 + Schema 契约 + 高危二次确认
# ---------------------------------------------------------------------------


async def test_stdio_mock_all_18_tools_schemas_and_confirm_flow(tmp_path: Path) -> None:
    """S6-02 / S6-03：stdio 官方 ClientSession 验证 18 工具契约、全链路与 confirm_token 核销。"""
    params = _make_stdio_server_params(
        {
            "runtime_mode": "MOCK",
            "mock_snapshot_path": str(DEFAULT_SNAPSHOT_PATH),
            "snapshots_dir": str(tmp_path),
            "read_only": False,
            "transport": "stdio",
            "log_level": "WARNING",
        }
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            init_res = await session.initialize()
            assert init_res.server_info.name == SERVER_NAME
            assert init_res.instructions == SERVER_INSTRUCTIONS
            assert STREAMABLE_HTTP_PATH == "/mcp"

            # 精确校验 18 个工具名称、参数列表、必填字段与默认值
            tools_res = await session.list_tools()
            tools_by_name = {t.name: t for t in tools_res.tools}
            assert set(tools_by_name.keys()) == set(EXPECTED_18_TOOL_CONTRACTS.keys())
            assert len(tools_by_name) == len(EXPECTED_18_TOOL_CONTRACTS)

            for name, (exp_params, exp_required, exp_defaults) in EXPECTED_18_TOOL_CONTRACTS.items():
                schema = tools_by_name[name].input_schema
                props = schema.get("properties", {})
                assert list(props.keys()) == exp_params, f"工具 {name} 参数签名不匹配: {list(props.keys())}"
                assert schema.get("required", []) == exp_required, (
                    f"工具 {name} required 不匹配: {schema.get('required', [])}"
                )
                for param_name, default_val in exp_defaults.items():
                    assert props[param_name].get("default") == default_val, (
                        f"工具 {name}.{param_name} 默认值不匹配: {props[param_name]}"
                    )

            # 1) get_bridge_status & 2) get_turn_overview & 3) get_unit_context_and_candidates
            status_dto = BridgeStatusDTO.model_validate(
                _parse_json_result(await session.call_tool("get_bridge_status", {"include_end_turn_status": True}))
            )
            assert status_dto.runtime_mode == "MOCK"
            assert status_dto.connected is True

            overview_dto = TurnOverviewDTO.model_validate(
                _parse_json_result(await session.call_tool("get_turn_overview", {}))
            )
            assert overview_dto.turn_number == 45

            ctx_dto = UnitTacticalContextDTO.model_validate(
                _parse_json_result(
                    await session.call_tool("get_unit_context_and_candidates", {"unit_id": 101, "radius": 2})
                )
            )
            assert ctx_dto.unit.unit_id == 101

            # 4) get_empire_intel & 5) get_city_detail & 6) get_progression_options
            intel_dto = EmpireIntelDTO.model_validate(
                _parse_json_result(await session.call_tool("get_empire_intel", {"scope": "ALL"}))
            )
            assert intel_dto.economy is not None and intel_dto.visibility is not None

            city_dto = CityDetailDTO.model_validate(
                _parse_json_result(await session.call_tool("get_city_detail", {"city_id": 1}))
            )
            assert city_dto.city.name == "北京"

            prog_dto = ProgressionOptionsDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "get_progression_options", {"scope": "UNIT_PROMOTIONS", "unit_id": 103}
                    )
                )
            )
            assert prog_dto.unit_promotions is not None

            # 7) execute_unit_step（非宣战 + 宣战两步确认）
            move_dto = ActionExecutionResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "execute_unit_step",
                        {"unit_id": 101, "action_type": "MOVE_STEP", "target_x": 15, "target_y": 18},
                    )
                )
            )
            assert move_dto.executed is True

            war_confirm = ConfirmRequiredDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "execute_unit_step",
                        {
                            "unit_id": 102,
                            "action_type": "RANGE_ATTACK",
                            "target_x": 14,
                            "target_y": 17,
                            "allow_declare_war": True,
                        },
                    )
                )
            )
            assert war_confirm.risk_category == "DECLARE_WAR"
            war_exec = ActionExecutionResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "execute_unit_step",
                        {
                            "unit_id": 102,
                            "action_type": "RANGE_ATTACK",
                            "target_x": 14,
                            "target_y": 17,
                            "allow_declare_war": True,
                            "confirm_token": war_confirm.confirm_token,
                        },
                    )
                )
            )
            assert war_exec.executed is True

            # 8) execute_city_attack（含 allow_declare_war=True 二次确认验证协议路径）
            city_atk_confirm = ConfirmRequiredDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "execute_city_attack",
                        {"city_id": 1, "target_x": 14, "target_y": 17, "allow_declare_war": True},
                    )
                )
            )
            city_atk_res = CityAttackResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "execute_city_attack",
                        {
                            "city_id": 1,
                            "target_x": 14,
                            "target_y": 17,
                            "allow_declare_war": True,
                            "confirm_token": city_atk_confirm.confirm_token,
                        },
                    )
                )
            )
            assert city_atk_res.city_id == 1

            # 9) purchase_city_asset（PLOT + BUILDING 两步确认）
            plot_confirm = ConfirmRequiredDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "purchase_city_asset",
                        {"city_id": 1, "asset_kind": "PLOT", "target_x": 12, "target_y": 16},
                    )
                )
            )
            plot_res = PurchasePlotResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "purchase_city_asset",
                        {
                            "city_id": 1,
                            "asset_kind": "PLOT",
                            "target_x": 12,
                            "target_y": 16,
                            "confirm_token": plot_confirm.confirm_token,
                        },
                    )
                )
            )
            assert plot_res.purchased is True

            unit_confirm = ConfirmRequiredDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "purchase_city_asset",
                        {"city_id": 1, "asset_kind": "UNIT", "item": "UNIT_ARCHER"},
                    )
                )
            )
            unit_res = PurchaseItemResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "purchase_city_asset",
                        {
                            "city_id": 1,
                            "asset_kind": "UNIT",
                            "item": "UNIT_ARCHER",
                            "confirm_token": unit_confirm.confirm_token,
                        },
                    )
                )
            )
            assert unit_res.purchased is True

            # 10) set_city_production / 11) set_research_tech / 12) adopt_policy / 13) promote_unit
            prod_res = SetProductionResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "set_city_production",
                        {"city_id": 1, "order_category": "BUILDING", "item": "BUILDING_GRANARY"},
                    )
                )
            )
            assert prod_res.executed is True

            tech_res = SetResearchResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool("set_research_tech", {"tech": "TECH_PHILOSOPHY"})
                )
            )
            assert tech_res.executed is True

            pol_res = AdoptPolicyResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "adopt_policy", {"target": "POLICY_OLIGARCHY", "target_category": "POLICY"}
                    )
                )
            )
            assert pol_res.adopted is True

            promo_res = PromoteUnitResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "promote_unit", {"unit_id": 103, "promotion": "PROMOTION_SHOCK_1"}
                    )
                )
            )
            assert promo_res.promoted is True

            # 14) end_turn 两步确认 & 15) wait_for_next_turn
            et_confirm = ConfirmRequiredDTO.model_validate(
                _parse_json_result(
                    await session.call_tool("end_turn", {"auto_skip_ready_units": True})
                )
            )
            et_res = EndTurnResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool(
                        "end_turn",
                        {"auto_skip_ready_units": True, "confirm_token": et_confirm.confirm_token},
                    )
                )
            )
            assert et_res.turn_ended is True

            sync_res = NextTurnSyncResultDTO.model_validate(
                _parse_json_result(await session.call_tool("wait_for_next_turn", {}))
            )
            assert sync_res.synced is True
            assert sync_res.overview.turn_number == 46

            # 16) save_turn_snapshot（基线返回纯 str 绝对路径，落盘在 tmp_path）
            snap_call = await session.call_tool("save_turn_snapshot", {"tag": "wp1_mock_e2e"})
            assert snap_call.is_error is False
            saved_path_str = _extract_text(snap_call)
            assert not saved_path_str.startswith("{")
            saved_path = Path(saved_path_str)
            assert saved_path.is_file()
            assert saved_path.parent == tmp_path.resolve()

            # 17) load_turn_snapshot
            loaded_res = LoadSnapshotResultDTO.model_validate(
                _parse_json_result(
                    await session.call_tool("load_turn_snapshot", {"snapshot_path": saved_path_str})
                )
            )
            assert loaded_res.loaded is True
            assert loaded_res.overview.turn_number == 46

            # 18) switch_to_live（指向不存在 DB 应返回 CallToolResult(is_error=True)）
            sw_err = _parse_error_dto(
                await session.call_tool(
                    "switch_to_live", {"live_db_path": str(tmp_path / "missing_live.db")}
                )
            )
            assert sw_err.code == "BRIDGE_UNAVAILABLE"
            assert sw_err.tool_name == "switch_to_live"


# ---------------------------------------------------------------------------
# 3. S6-03：read-only 拦截与协议层 is_error=True 错误封装（含未预期异常脱敏）
# ---------------------------------------------------------------------------


async def test_stdio_read_only_and_protocol_error_handling(tmp_path: Path) -> None:
    """S6-03：验证 read-only 正常返回 ReadOnlyBlockedDTO，领域异常与未知异常均返回 is_error=True。"""
    params = _make_stdio_server_params(
        {
            "runtime_mode": "MOCK",
            "mock_snapshot_path": str(DEFAULT_SNAPSHOT_PATH),
            "snapshots_dir": str(tmp_path),
            "read_only": True,
            "transport": "stdio",
            "log_level": "WARNING",
        }
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            for tool_name, args in (
                ("execute_unit_step", {"unit_id": 101, "action_type": "MOVE_STEP", "target_x": 15, "target_y": 18}),
                ("purchase_city_asset", {"city_id": 1, "asset_kind": "PLOT", "target_x": 12, "target_y": 16}),
                ("set_city_production", {"city_id": 1, "order_category": "BUILDING", "item": "BUILDING_GRANARY"}),
                ("end_turn", {"auto_skip_ready_units": True}),
            ):
                blocked = ReadOnlyBlockedDTO.model_validate(
                    _parse_json_result(await session.call_tool(tool_name, args))
                )
                assert blocked.executed is False
                assert blocked.blocked_by == "READ_ONLY_MODE"
                assert blocked.tool_name == tool_name

            # Civ5McpError -> CallToolResult(is_error=True) + ToolErrorDTO JSON
            snap_err = _parse_error_dto(
                await session.call_tool("load_turn_snapshot", {"snapshot_path": "nonexistent_snap_xxx.json"})
            )
            assert snap_err.code == "SNAPSHOT_INVALID"
            assert snap_err.tool_name == "load_turn_snapshot"

            param_err = _parse_error_dto(
                await session.call_tool("get_progression_options", {"scope": "UNIT_PROMOTIONS"})
            )
            assert param_err.code == "INVALID_PARAMS"
            assert param_err.tool_name == "get_progression_options"


async def test_unexpected_exception_masked_as_internal_error_without_traceback(tmp_path: Path) -> None:
    """S6-03：未预期系统异常返回 INTERNAL_ERROR 且严禁将原始异常信息/堆栈泄露给客户端。"""

    class _BrokenRuntimeStub:
        def __init__(self, config: McpServerConfig) -> None:
            self.config = config

        async def get_turn_overview(self) -> Any:
            raise RuntimeError("boom secret internal detail")

        async def save_turn_snapshot(self, tag: str) -> str:
            raise OSError(f"disk secret path failure for {tag}")

    cfg = McpServerConfig.from_env_and_args(
        cli_overrides={
            "runtime_mode": "MOCK",
            "mock_snapshot_path": str(DEFAULT_SNAPSHOT_PATH),
            "snapshots_dir": str(tmp_path),
            "log_level": "ERROR",
        },
        env={},
    )
    server = create_civ5_mcp_server(_BrokenRuntimeStub(cfg), log_level="CRITICAL")  # type: ignore[arg-type]

    dto_res = await server.call_tool("get_turn_overview", {})
    err_dto = _parse_error_dto(dto_res)
    assert err_dto.code == "INTERNAL_ERROR"
    assert err_dto.tool_name == "get_turn_overview"
    assert err_dto.details.get("exception_type") == "RuntimeError"
    assert "boom secret" not in err_dto.message
    assert "Traceback" not in err_dto.message

    str_res = await server.call_tool("save_turn_snapshot", {"tag": "secret_tag"})
    str_err_dto = _parse_error_dto(str_res)
    assert str_err_dto.code == "INTERNAL_ERROR"
    assert str_err_dto.tool_name == "save_turn_snapshot"
    assert str_err_dto.details.get("exception_type") == "OSError"
    assert "disk secret" not in str_err_dto.message
    assert "Traceback" not in str_err_dto.message


async def test_run_server_invalid_transport_and_bad_return_types(tmp_path: Path) -> None:
    """S6-03 补测：非法 transport 立即抛 ValueError；非预期返回类型经协议边界安全兜底为 INTERNAL_ERROR。"""

    class _BadReturnRuntimeStub:
        def __init__(self, config: McpServerConfig) -> None:
            self.config = config

        async def get_turn_overview(self) -> Any:
            return ["not_a_dto_or_dict"]

        async def save_turn_snapshot(self, tag: str) -> Any:
            return 12345

    cfg = McpServerConfig.from_env_and_args(
        cli_overrides={
            "runtime_mode": "MOCK",
            "mock_snapshot_path": str(DEFAULT_SNAPSHOT_PATH),
            "snapshots_dir": str(tmp_path),
            "log_level": "ERROR",
        },
        env={},
    )
    stub = _BadReturnRuntimeStub(cfg)

    with pytest.raises(ValueError, match="不支持的 MCP 传输协议"):
        run_civ5_mcp_server(stub, transport="sse")  # type: ignore[arg-type]

    server = create_civ5_mcp_server(stub, log_level="CRITICAL")  # type: ignore[arg-type]
    dto_err = _parse_error_dto(await server.call_tool("get_turn_overview", {}))
    assert dto_err.code == "INTERNAL_ERROR"
    assert dto_err.details.get("exception_type") == "TypeError"

    str_err = _parse_error_dto(await server.call_tool("save_turn_snapshot", {"tag": "bad"}))
    assert str_err.code == "INTERNAL_ERROR"
    assert str_err.details.get("exception_type") == "TypeError"


# ---------------------------------------------------------------------------
# 4. S6-04：stdio 进程 stdout 零非 JSON-RPC 脏字节校验
# ---------------------------------------------------------------------------


def test_stdio_stdout_zero_dirty_bytes(tmp_path: Path) -> None:
    """S6-04：原生 Popen 驱动 stdio 服务端，逐行核验 stdout 100% 为合法 JSON-RPC 2.0 帧。"""
    overrides = {
        "runtime_mode": "MOCK",
        "mock_snapshot_path": str(DEFAULT_SNAPSHOT_PATH),
        "snapshots_dir": str(tmp_path),
        "transport": "stdio",
        "log_level": "DEBUG",
    }
    init_frame = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "dirty-byte-probe", "version": "1.0"},
        },
    }
    post_init_frames = [
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_bridge_status", "arguments": {}}},
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "load_turn_snapshot", "arguments": {"snapshot_path": "missing_probe.json"}},
        },
    ]

    proc = subprocess.Popen(
        [sys.executable, "-c", _SERVER_SUBPROCESS_BOOTSTRAP, json.dumps(overrides)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
        env=_build_server_env(),
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        # 先完成 initialize 握手，避免在初始化完成前并发发出 tools/call
        proc.stdin.write(json.dumps(init_frame) + "\n")
        proc.stdin.flush()
        first_line = proc.stdout.readline()
        assert first_line.strip(), "initialize 未收到 stdout 响应"
        init_resp = json.loads(first_line)
        assert init_resp.get("jsonrpc") == "2.0" and init_resp.get("id") == 1
        assert "result" in init_resp

        for frame in post_init_frames:
            proc.stdin.write(json.dumps(frame) + "\n")
        proc.stdin.flush()

        # 先读回 id=2/3/4 对应的 3 行响应，再关闭 stdin，避免提前 EOF 取消在途 to_thread 请求
        response_lines = [first_line]
        for _ in range(3):
            line = proc.stdout.readline()
            assert line.strip(), "未收到预期数量的 JSON-RPC 响应行"
            response_lines.append(line)

        proc.stdin.close()
        trailing_stdout = proc.stdout.read()
        proc.wait(timeout=15.0)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2.0)
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass

    assert proc.returncode == 0
    lines = [*response_lines, *[line for line in trailing_stdout.splitlines() if line.strip()]]
    assert len(lines) >= 4
    parsed_by_id: dict[int, dict[str, Any]] = {}
    for line in lines:
        obj = json.loads(line)
        assert isinstance(obj, dict)
        assert obj.get("jsonrpc") == "2.0"
        if "id" in obj:
            parsed_by_id[int(obj["id"])] = obj
    assert set(parsed_by_id.keys()) == {1, 2, 3, 4}
    assert "result" in parsed_by_id[2] and len(parsed_by_id[2]["result"]["tools"]) == len(EXPECTED_18_TOOL_CONTRACTS)
    assert "result" in parsed_by_id[3] and parsed_by_id[3]["result"].get("isError") is False
    # 实证线协议 JSON 正确输出 camelCase "isError": true 与 ToolErrorDTO JSON 载荷
    err_result = parsed_by_id[4]["result"]
    assert err_result.get("isError") is True
    wire_err_dto = ToolErrorDTO.model_validate_json(err_result["content"][0]["text"])
    assert wire_err_dto.code == "SNAPSHOT_INVALID"
    assert wire_err_dto.tool_name == "load_turn_snapshot"


# ---------------------------------------------------------------------------
# 5. S6-04：stdio 模拟 LIVE（1 帧 MISSION_SKIP 吸收、wait_for_next_turn 与模式热切）
# ---------------------------------------------------------------------------


async def test_stdio_simulated_live_end_turn_wait_and_hot_switch(tmp_path: Path) -> None:
    """S6-04：stdio 对接模拟 Lua 子进程，实证 LIVE 查询、快照录制、1 帧吸收、跨回合同步与热切换。"""
    db_path = tmp_path / "live_e2e.db"
    with _LiveWorkerProcess(db_path, auto_advance_delay=0.2, first_skip_blocked=True):
        params = _make_stdio_server_params(
            {
                "runtime_mode": "LIVE",
                "live_db_path": str(db_path),
                "snapshots_dir": str(tmp_path),
                "transport": "stdio",
                "end_turn_skip_retry_delay_sec": 0.02,
                "log_level": "WARNING",
            }
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                status = BridgeStatusDTO.model_validate(
                    _parse_json_result(await session.call_tool("get_bridge_status", {}))
                )
                assert status.runtime_mode == "LIVE"
                assert status.connected is True
                assert status.ping is not None

                overview = TurnOverviewDTO.model_validate(
                    _parse_json_result(await session.call_tool("get_turn_overview", {}))
                )
                assert overview.turn_number == 45

                _ = EmpireIntelDTO.model_validate(
                    _parse_json_result(await session.call_tool("get_empire_intel", {"scope": "ALL"}))
                )
                _ = CityDetailDTO.model_validate(
                    _parse_json_result(await session.call_tool("get_city_detail", {"city_id": 1}))
                )
                _ = ProgressionOptionsDTO.model_validate(
                    _parse_json_result(
                        await session.call_tool("get_progression_options", {"scope": "ALL", "unit_id": 101})
                    )
                )

                # 录制 LIVE 深度快照落盘
                snap_call = await session.call_tool("save_turn_snapshot", {"tag": "wp1_live_45"})
                assert snap_call.is_error is False
                live_snap_path = _extract_text(snap_call)
                doc = SnapshotV2Document.model_validate_json(Path(live_snap_path).read_text(encoding="utf-8"))
                assert doc.recorded_from_mode == "LIVE"
                assert doc.hidden_fog_enemies == []

                # end_turn(auto_skip_ready_units=True) 两步核销 + 1 帧 MISSION_SKIP 自动吸收
                et_confirm = ConfirmRequiredDTO.model_validate(
                    _parse_json_result(await session.call_tool("end_turn", {"auto_skip_ready_units": True}))
                )
                et_res = EndTurnResultDTO.model_validate(
                    _parse_json_result(
                        await session.call_tool(
                            "end_turn",
                            {"auto_skip_ready_units": True, "confirm_token": et_confirm.confirm_token},
                        )
                    )
                )
                assert et_res.turn_ended is True
                assert et_res.status == "WAITING_NEXT_TURN"
                assert et_res.auto_skipped_unit_ids == [101]

                # 跨回合异步等待同步到回合 46
                sync_res = NextTurnSyncResultDTO.model_validate(
                    _parse_json_result(
                        await session.call_tool(
                            "wait_for_next_turn", {"timeout_sec": 5.0, "after_turn_seq": 1}
                        )
                    )
                )
                assert sync_res.synced is True
                assert sync_res.turn_seq == 2
                assert sync_res.overview.turn_number == 46

                # 热切换至 MOCK 后再热切回 LIVE
                loaded = LoadSnapshotResultDTO.model_validate(
                    _parse_json_result(
                        await session.call_tool("load_turn_snapshot", {"snapshot_path": live_snap_path})
                    )
                )
                assert loaded.runtime_mode == "MOCK"
                assert loaded.overview.turn_number == 45

                switched = SwitchModeResultDTO.model_validate(
                    _parse_json_result(
                        await session.call_tool("switch_to_live", {"live_db_path": str(db_path)})
                    )
                )
                assert switched.switched is True
                assert switched.runtime_mode == "LIVE"
                assert switched.ping.pong == "switch_to_live"


# ---------------------------------------------------------------------------
# 6. S6-04：streamable-http（/mcp）双客户端并发 E2E（覆盖 MOCK + 模拟 LIVE）
# ---------------------------------------------------------------------------


async def test_streamable_http_dual_clients_concurrent_mock_and_live(tmp_path: Path) -> None:
    """S6-04：验证 streamable-http(/mcp) 下双客户端并发读写与模拟 LIVE RPC 无冲突。"""
    port = _reserve_free_port()
    db_path = tmp_path / "http_live.db"
    overrides = {
        "runtime_mode": "MOCK",
        "mock_snapshot_path": str(DEFAULT_SNAPSHOT_PATH),
        "snapshots_dir": str(tmp_path),
        "transport": "streamable-http",
        "host": "127.0.0.1",
        "port": port,
        "log_level": "WARNING",
    }

    with _LiveWorkerProcess(db_path, auto_advance_delay=0.15, first_skip_blocked=False):
        proc = subprocess.Popen(
            [sys.executable, "-c", _SERVER_SUBPROCESS_BOOTSTRAP, json.dumps(overrides)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=str(REPO_ROOT),
            env=_build_server_env(),
        )
        try:
            await _wait_for_tcp_port("127.0.0.1", port, proc, timeout_sec=8.0)
            endpoint = f"http://127.0.0.1:{port}{STREAMABLE_HTTP_PATH}"

            async with (
                streamable_http_client(endpoint) as (r1, w1),
                streamable_http_client(endpoint) as (r2, w2),
                ClientSession(r1, w1) as s1,
                ClientSession(r2, w2) as s2,
            ):
                await asyncio.gather(s1.initialize(), s2.initialize())

                # 阶段 1：MOCK 模式下双客户端并发只读查询 + 各自写动作
                res_a, res_b, res_c, res_d = await asyncio.gather(
                    s1.call_tool("get_turn_overview", {}),
                    s2.call_tool("get_empire_intel", {"scope": "ECONOMY"}),
                    s1.call_tool(
                        "execute_unit_step",
                        {"unit_id": 101, "action_type": "MOVE_STEP", "target_x": 15, "target_y": 18},
                    ),
                    s2.call_tool("set_research_tech", {"tech": "TECH_PHILOSOPHY"}),
                )
                assert TurnOverviewDTO.model_validate(_parse_json_result(res_a)).turn_number == 45
                assert EmpireIntelDTO.model_validate(_parse_json_result(res_b)).economy is not None
                assert ActionExecutionResultDTO.model_validate(_parse_json_result(res_c)).executed is True
                assert SetResearchResultDTO.model_validate(_parse_json_result(res_d)).executed is True

                # 阶段 2：切入模拟 LIVE，双客户端并发调用状态与态势 RPC 零冲突
                switched = SwitchModeResultDTO.model_validate(
                    _parse_json_result(
                        await s1.call_tool("switch_to_live", {"live_db_path": str(db_path)})
                    )
                )
                assert switched.runtime_mode == "LIVE"

                live_calls = await asyncio.gather(
                    s1.call_tool("get_bridge_status", {}),
                    s2.call_tool("get_turn_overview", {}),
                    s1.call_tool("get_city_detail", {"city_id": 1}),
                    s2.call_tool("get_empire_intel", {"scope": "ALL"}),
                )
                assert BridgeStatusDTO.model_validate(_parse_json_result(live_calls[0])).connected is True
                assert TurnOverviewDTO.model_validate(_parse_json_result(live_calls[1])).turn_number == 45
                assert CityDetailDTO.model_validate(_parse_json_result(live_calls[2])).city.name == "北京"
                assert EmpireIntelDTO.model_validate(_parse_json_result(live_calls[3])).visibility is not None
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass


# ---------------------------------------------------------------------------
# 7. WP2（S6-01 / S6-05）：CLI（cli.py + __main__.py）静态审计与四子命令 E2E
# ---------------------------------------------------------------------------

CLI_FILE = SRC_ROOT / "civ5_agent_console" / "mcp_server" / "cli.py"
MAIN_FILE = SRC_ROOT / "civ5_agent_console" / "mcp_server" / "__main__.py"
_CLI_ALLOWED_LOCAL_SUBMODULES: frozenset[str] = frozenset(
    {"config", "errors", "sqlite_ipc", "runtime", "server", "_oracle_cli"}
)
_CLI_FORBIDDEN_IMPORTS: frozenset[str] = frozenset(
    {
        "mock_sandbox",
        "normalizer",
        "snapshot_store",
        "safety_guard",
        "sqlite3",
        "mcp",
        "httpx",
        "anyio",
    }
)


def _resolve_civ5_mcp_executable() -> Path:
    """定位当前 Python 环境下的 `civ5-mcp` console script 可执行文件。"""
    scripts_dir = Path(sys.executable).resolve().parent
    for name in ("civ5-mcp.exe", "civ5-mcp"):
        candidate = scripts_dir / name
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"未在 {scripts_dir} 下找到 civ5-mcp 可执行入口")


def _build_clean_cli_env() -> dict[str, str]:
    """构造剥离宿主机 CIV5_* 覆盖变量的洁净子进程环境变量。"""
    env = _build_server_env()
    for key in list(env):
        if key.startswith("CIV5_"):
            del env[key]
    return env


def test_cli_and_main_static_ast_audit() -> None:
    """S6-01 / S6-05：校验 cli.py 与 __main__.py AST 合规性及 civ5-mcp console script 绑定。"""
    import importlib.metadata

    assert CLI_FILE.is_file(), f"缺少 cli.py: {CLI_FILE}"
    assert MAIN_FILE.is_file(), f"缺少 __main__.py: {MAIN_FILE}"

    # 1. 审计 cli.py：零 print()、依赖白名单
    cli_tree = ast.parse(CLI_FILE.read_text(encoding="utf-8"), filename=str(CLI_FILE))
    cli_violations: list[str] = []
    for node in ast.walk(cli_tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            cli_violations.append(f"cli.py:{node.lineno} 禁止调用 print()")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in _CLI_FORBIDDEN_IMPORTS or any(
                    f".{forb}" in alias.name for forb in _CLI_FORBIDDEN_IMPORTS
                ):
                    cli_violations.append(f"cli.py:{node.lineno} 禁止导入 {alias.name}")
                elif root not in sys.stdlib_module_names and not (
                    alias.name == "civ5_agent_console.schemas"
                    or alias.name.startswith("civ5_agent_console.schemas.")
                    or alias.name
                    in {f"civ5_agent_console.mcp_server.{sub}" for sub in _CLI_ALLOWED_LOCAL_SUBMODULES}
                ):
                    cli_violations.append(f"cli.py:{node.lineno} 导入超出白名单 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level > 0:
                if node.level != 1 or mod not in _CLI_ALLOWED_LOCAL_SUBMODULES:
                    cli_violations.append(f"cli.py:{node.lineno} 禁止相对导入 level={node.level} mod={mod!r}")
            else:
                root = mod.split(".")[0]
                if root in _CLI_FORBIDDEN_IMPORTS or any(
                    f".{forb}" in mod for forb in _CLI_FORBIDDEN_IMPORTS
                ):
                    cli_violations.append(f"cli.py:{node.lineno} 禁止从 {mod} 导入")
                elif root not in sys.stdlib_module_names and not (
                    mod == "civ5_agent_console.schemas"
                    or mod.startswith("civ5_agent_console.schemas.")
                    or mod in {f"civ5_agent_console.mcp_server.{sub}" for sub in _CLI_ALLOWED_LOCAL_SUBMODULES}
                ):
                    cli_violations.append(f"cli.py:{node.lineno} 导入超出白名单 {mod}")
    assert not cli_violations, f"cli.py AST 合规性失败: {cli_violations}"

    # 2. 审计 __main__.py：零 print()、零 sys.stdout、仅导入 .cli
    main_tree = ast.parse(MAIN_FILE.read_text(encoding="utf-8"), filename=str(MAIN_FILE))
    main_violations: list[str] = []
    for node in ast.walk(main_tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            main_violations.append(f"__main__.py:{node.lineno} 禁止调用 print()")
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
            and node.attr == "stdout"
        ):
            main_violations.append(f"__main__.py:{node.lineno} 禁止访问 sys.stdout")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in sys.stdlib_module_names:
                    main_violations.append(f"__main__.py:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level > 0:
                if node.level != 1 or mod != "cli":
                    main_violations.append(f"__main__.py:{node.lineno} 禁止相对导入 {mod!r}")
            elif mod.split(".")[0] not in sys.stdlib_module_names:
                main_violations.append(f"__main__.py:{node.lineno} 禁止从 {mod} 导入")
    assert not main_violations, f"__main__.py AST 合规性失败: {main_violations}"

    # 3. 审计 __init__.py 未重导出 cli
    init_tree = ast.parse(MCP_INIT_FILE.read_text(encoding="utf-8"), filename=str(MCP_INIT_FILE))
    for node in ast.walk(init_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "cli" not in alias.name.split(".")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            names = [alias.name for alias in node.names]
            assert "cli" not in mod.split(".") and "cli" not in names

    # 4. 校验 console_scripts entry point 与可执行文件存在
    eps = importlib.metadata.entry_points(group="console_scripts")
    civ5_ep = [ep for ep in eps if ep.name == "civ5-mcp"]
    assert civ5_ep, "缺少 console_scripts 入口 civ5-mcp"
    assert civ5_ep[0].value == "civ5_agent_console.mcp_server.cli:main"
    assert _resolve_civ5_mcp_executable().is_file()


async def test_cli_serve_via_module_and_console_script_stdio(tmp_path: Path) -> None:
    """S6-05：验证 `python -m` 无子命令默认 serve（--read-only）与 `civ5-mcp.exe serve` stdio 端到端。"""
    clean_env = _build_clean_cli_env()
    civ5_mcp_exe = _resolve_civ5_mcp_executable()

    # 路径 A：python -m civ5_agent_console.mcp_server 直接传 --mock-snapshot 与 --read-only（默认等价 serve）
    module_params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "civ5_agent_console.mcp_server",
            "--mock-snapshot",
            str(DEFAULT_SNAPSHOT_PATH),
            "--snapshots-dir",
            str(tmp_path),
            "--read-only",
        ],
        env=clean_env,
        cwd=str(REPO_ROOT),
    )
    async with stdio_client(module_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools_res = await session.list_tools()
            assert {t.name for t in tools_res.tools} == set(EXPECTED_18_TOOL_CONTRACTS.keys())

            overview = TurnOverviewDTO.model_validate(
                _parse_json_result(await session.call_tool("get_turn_overview", {}))
            )
            assert overview.turn_number == 45

            blocked = ReadOnlyBlockedDTO.model_validate(
                _parse_json_result(await session.call_tool("end_turn", {}))
            )
            assert blocked.executed is False
            assert blocked.blocked_by == "READ_ONLY_MODE"

    # 路径 B：civ5-mcp.exe serve 子命令启动可写 MOCK 服务
    exe_params = StdioServerParameters(
        command=str(civ5_mcp_exe),
        args=[
            "serve",
            "--mock-snapshot",
            str(DEFAULT_SNAPSHOT_PATH),
            "--snapshots-dir",
            str(tmp_path),
        ],
        env=clean_env,
        cwd=str(REPO_ROOT),
    )
    async with stdio_client(exe_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            status = BridgeStatusDTO.model_validate(
                _parse_json_result(await session.call_tool("get_bridge_status", {}))
            )
            assert status.runtime_mode == "MOCK"
            assert status.read_only is False

            overview = TurnOverviewDTO.model_validate(
                _parse_json_result(await session.call_tool("get_turn_overview", {}))
            )
            assert overview.turn_number == 45


def test_cli_status_snapshot_diag_chunk_against_simulated_live(tmp_path: Path) -> None:
    """S6-05：对接 simulated_lua_worker.py 验证 civ5-mcp 与 python -m 的 status / snapshot / diag-chunk。"""
    db_path = tmp_path / "cli_live.db"
    clean_env = _build_clean_cli_env()
    civ5_mcp_exe = _resolve_civ5_mcp_executable()

    def _run_cli(cmd_prefix: list[str], sub_args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [*cmd_prefix, *sub_args],
            cwd=str(REPO_ROOT),
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20.0,
        )

    exe_prefix = [str(civ5_mcp_exe)]
    mod_prefix = [sys.executable, "-m", "civ5_agent_console.mcp_server"]

    with _LiveWorkerProcess(db_path):
        # 1. status --json (via civ5-mcp.exe) + 人类可读模式 (via python -m)
        res_status_json = _run_cli(exe_prefix, ["status", "--live-db", str(db_path), "--json"])
        assert res_status_json.returncode == 0, f"stderr={res_status_json.stderr}"
        status_data = json.loads(res_status_json.stdout)
        assert status_data["runtime_mode"] == "LIVE"
        assert status_data["connected"] is True
        assert status_data["turn_overview_auto_seq"] >= 1
        assert status_data["ping"]["pong"] == "status_check"
        assert status_data["end_turn_status"] is not None

        res_status_text = _run_cli(mod_prefix, ["status", "--live-db", str(db_path)])
        assert res_status_text.returncode == 0, f"stderr={res_status_text.stderr}"
        assert "已连接" in res_status_text.stdout
        assert "LIVE" in res_status_text.stdout

        # 2. snapshot --json (via civ5-mcp.exe) + 普通路径输出 (via python -m)
        res_snap_json = _run_cli(
            exe_prefix,
            [
                "snapshot",
                "--tag",
                "cli_e2e",
                "--live-db",
                str(db_path),
                "--snapshots-dir",
                str(tmp_path),
                "--json",
            ],
        )
        assert res_snap_json.returncode == 0, f"stderr={res_snap_json.stderr}"
        snap_data = json.loads(res_snap_json.stdout)
        assert snap_data["saved"] is True
        assert snap_data["tag"] == "cli_e2e"
        assert snap_data["mode"] == "LIVE"
        snap_file = Path(snap_data["snapshot_path"])
        assert snap_file.is_file() and snap_file.parent.resolve() == tmp_path.resolve()
        doc = SnapshotV2Document.model_validate_json(snap_file.read_text(encoding="utf-8"))
        assert doc.recorded_from_mode == "LIVE"
        assert doc.initial_overview.turn_number == 45

        res_snap_plain = _run_cli(
            mod_prefix,
            [
                "snapshot",
                "--tag",
                "cli_plain",
                "--live-db",
                str(db_path),
                "--snapshots-dir",
                str(tmp_path),
            ],
        )
        assert res_snap_plain.returncode == 0, f"stderr={res_snap_plain.stderr}"
        plain_snap_path = Path(res_snap_plain.stdout.strip())
        assert plain_snap_path.is_file()
        SnapshotV2Document.model_validate_json(plain_snap_path.read_text(encoding="utf-8"))

        # 3. diag-chunk 36KB 分片压测（含简/繁中文 + 4 字节表情，0 严检错误）
        res_diag = _run_cli(
            exe_prefix,
            ["diag-chunk", "--live-db", str(db_path), "--bytes", "36000", "--json"],
        )
        assert res_diag.returncode == 0, f"stdout={res_diag.stdout} stderr={res_diag.stderr}"
        diag_data = json.loads(res_diag.stdout)
        assert diag_data["ok"] is True
        assert diag_data["sent_bytes"] == 36000
        assert diag_data["received_len"] == 36000
        assert diag_data["generated_len"] == 36000
        assert diag_data["response_blob_bytes"] == 36000
        assert diag_data["response_audit"]["strict_chunk_errors"] == []
        assert diag_data["request_audit"]["strict_chunk_errors"] == []
        assert diag_data["response_audit"]["chunk_count"] >= 1
        assert diag_data["failures"] == []

        # 4. diag-chunk --no-chunk 单槽直传路径
        res_no_chunk = _run_cli(
            mod_prefix,
            ["diag-chunk", "--live-db", str(db_path), "--bytes", "1024", "--no-chunk", "--json"],
        )
        assert res_no_chunk.returncode == 0, f"stdout={res_no_chunk.stdout} stderr={res_no_chunk.stderr}"
        no_chunk_data = json.loads(res_no_chunk.stdout)
        assert no_chunk_data["ok"] is True
        assert no_chunk_data["use_chunk"] is False
        assert no_chunk_data["response_audit"]["strict_chunk_errors"] == []


def test_cli_error_exit_codes(tmp_path: Path) -> None:
    """S6-05：验证缺失数据库返回退出码 1、互斥与越界参数返回退出码 2。"""
    clean_env = _build_clean_cli_env()
    civ5_mcp_exe = _resolve_civ5_mcp_executable()
    missing_db = tmp_path / "does_not_exist.db"

    def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(civ5_mcp_exe), *args],
            cwd=str(REPO_ROOT),
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15.0,
        )

    # 业务/连接失败（缺失 DB）-> 退出码 1
    res_status = _run(["status", "--live-db", str(missing_db), "--json"])
    assert res_status.returncode == 1
    assert json.loads(res_status.stdout)["connected"] is False

    res_snap = _run(["snapshot", "--live-db", str(missing_db), "--snapshots-dir", str(tmp_path), "--json"])
    assert res_snap.returncode == 1
    snap_err = json.loads(res_snap.stdout)
    assert snap_err["saved"] is False
    assert snap_err["error"]["code"] == "BRIDGE_UNAVAILABLE"

    res_diag = _run(["diag-chunk", "--live-db", str(missing_db), "--json"])
    assert res_diag.returncode == 1
    diag_err = json.loads(res_diag.stdout)
    assert diag_err["ok"] is False
    assert diag_err["error"]["code"] == "BRIDGE_UNAVAILABLE"

    # CLI 参数或配置冲突 -> 退出码 2
    res_conflict = _run(["serve", "--mock-snapshot", str(DEFAULT_SNAPSHOT_PATH), "--live-db", str(missing_db)])
    assert res_conflict.returncode == 2

    res_neg_bytes = _run(["diag-chunk", "--bytes", "-1", "--json"])
    assert res_neg_bytes.returncode == 2
    assert json.loads(res_neg_bytes.stdout)["error"]["code"] == "CONFIG_INVALID"

    res_over_bytes = _run(["diag-chunk", "--bytes", "999999", "--json"])
    assert res_over_bytes.returncode == 2
    assert json.loads(res_over_bytes.stdout)["error"]["code"] == "CONFIG_INVALID"


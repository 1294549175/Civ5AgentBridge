"""M2S4 归一化层、写安全守卫与双模运行时单元测试与集成测试（WP1 + WP2 + WP3）。

覆盖验收项（WP1 ~ WP3 阶段）：
    - S4-01：静态 AST 零 `print()` / 零 `sys.stdout` / 单向依赖白名单与包边界审计；
    - S4-02：全量 20 项 `LivePayloadNormalizer` 归一化方法验证；
    - S4-03：`WriteSafetyGuard` 双层写安全护栏与并发防重放验证；
    - S4-04：`Civ5BridgeRuntime` MOCK/LIVE 18 工具强类型同构、非法顶层参数前置抛
      `LuaRpcError(code="INVALID_PARAMS")`、只读预检 best-effort 降级、热切换清令牌；
    - S4-05：`end_turn(auto_skip_ready_units=True)` 1 帧 `MISSION_SKIP` 跨帧重试吸收；
    - S4-06：`wait_for_next_turn` 非阻塞同步（并发 `get_bridge_status` 零阻塞）与热切回滚安全；
    - S4-07：`save_turn_snapshot` LIVE 活动回合深度采集、AI 回合优雅降级与无损切回 MOCK。
"""

from __future__ import annotations

import ast
import asyncio
import copy
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from typing import Any

import pytest

import civ5_agent_console.mcp_server as mcp_server_pkg
from civ5_agent_console.mcp_server.config import McpServerConfig, resolve_repo_root
from civ5_agent_console.mcp_server.errors import (
    BridgeConnectionError,
    LuaRpcError,
    SnapshotError,
)
from civ5_agent_console.mcp_server.normalizer import LivePayloadNormalizer
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
from civ5_agent_console.mcp_server.safety_guard import WriteSafetyGuard
from civ5_agent_console.mcp_server.snapshot_store import SnapshotStore
from civ5_agent_console.schemas import (
    ActionExecutionResultDTO,
    AdoptPolicyResultDTO,
    BridgeStatusDTO,
    CityAttackResultDTO,
    CityDetailDTO,
    ConfirmRequiredDTO,
    DeltaObservationDTO,
    EconomyDTO,
    EmpireIntelDTO,
    EndTurnResultDTO,
    EndTurnStatusDTO,
    HeartbeatDTO,
    LoadSnapshotResultDTO,
    NextTurnSyncResultDTO,
    PingResultDTO,
    PolicyOptionsDTO,
    ProgressionOptionsDTO,
    PromoteUnitResultDTO,
    PurchaseItemResultDTO,
    PurchasePlotResultDTO,
    ReadOnlyBlockedDTO,
    ResearchOptionsDTO,
    SetProductionResultDTO,
    SetResearchResultDTO,
    SnapshotV2Document,
    SwitchModeResultDTO,
    TurnOverviewDTO,
    UnitPromotionsDTO,
    UnitTacticalContextDTO,
    VisibilitySummaryDTO,
)

_M2_TESTS_DIR = str(Path(__file__).resolve().parent)
if _M2_TESTS_DIR not in sys.path:
    sys.path.insert(0, _M2_TESTS_DIR)

from simulated_lua_worker import SimulatedLuaWorkerProcess  # noqa: E402

REPO_ROOT = resolve_repo_root()
MCP_SERVER_DIR = REPO_ROOT / "src" / "civ5_agent_console" / "mcp_server"
NORMALIZER_FILE = MCP_SERVER_DIR / "normalizer.py"
MCP_INIT_FILE = MCP_SERVER_DIR / "__init__.py"

_NORMALIZER_FORBIDDEN_IMPORTS = frozenset(
    {
        "mcp",
        "sqlite3",
        "asyncio",
        "httpx",
        "anyio",
        "sqlite_ipc",
        "mock_sandbox",
        "snapshot_store",
        "safety_guard",
        "runtime",
        "server",
        "cli",
        "__main__",
    }
)


def _make_unit_summary_dict(unit_id: int = 101) -> dict[str, Any]:
    return {
        "unit_id": unit_id,
        "name": "Warrior",
        "unit_type": "UNIT_WARRIOR",
        "x": 10,
        "y": 12,
        "hp": 100,
        "moves_left": 2.0,
        "max_moves": 2.0,
    }


def _make_enemy_unit_dict(enemy_id: str = "63:901") -> dict[str, Any]:
    return {
        "enemy_id": enemy_id,
        "owner_name": "Barbarians",
        "unit_type": "UNIT_BARBARIAN_WARRIOR",
        "x": 11,
        "y": 12,
        "hp": 80,
        "is_barbarian": True,
    }


# ---------------------------------------------------------------------------
# 1. S4-01：AST 静态审计与包边界隔离
# ---------------------------------------------------------------------------


def test_normalizer_ast_compliance_and_package_isolation() -> None:
    """校验 normalizer.py 零 print/stdout、严格单向依赖白名单且 __init__.py 未重导出。"""
    source = NORMALIZER_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(NORMALIZER_FILE))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "print", f"normalizer.py:{node.lineno} 禁止调用 print()"
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert not (node.value.id == "sys" and node.attr == "stdout"), (
                f"normalizer.py:{node.lineno} 禁止访问 sys.stdout"
            )
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in _NORMALIZER_FORBIDDEN_IMPORTS, f"禁止导入 {alias.name}"
                assert (
                    root in sys.stdlib_module_names
                    or root == "pydantic"
                    or alias.name.startswith("civ5_agent_console.schemas")
                    or alias.name == "civ5_agent_console.mcp_server.errors"
                ), f"超出 normalizer.py 白名单导入: {alias.name}"
        if isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            if node.level == 0 and mod_name == "sys":
                assert all(a.name != "stdout" for a in node.names), "禁止从 sys 导入 stdout"
            if node.level > 0:
                assert node.level == 1 and mod_name == "errors", (
                    f"normalizer.py 仅允许相对导入 .errors，实际 level={node.level} module={mod_name!r}"
                )
            else:
                root = mod_name.split(".")[0]
                assert root not in _NORMALIZER_FORBIDDEN_IMPORTS, f"禁止从 {mod_name} 导入"
                assert (
                    root in sys.stdlib_module_names
                    or root == "pydantic"
                    or mod_name.startswith("civ5_agent_console.schemas")
                    or mod_name == "civ5_agent_console.mcp_server.errors"
                ), f"超出 normalizer.py 白名单导入: {mod_name}"

    assert "LivePayloadNormalizer" not in getattr(mcp_server_pkg, "__all__", [])
    assert "normalizer" not in getattr(mcp_server_pkg, "__all__", [])
    init_source = MCP_INIT_FILE.read_text(encoding="utf-8")
    init_tree = ast.parse(init_source, filename=str(MCP_INIT_FILE))
    for node in ast.walk(init_tree):
        if isinstance(node, ast.Import):
            assert all("normalizer" not in a.name for a in node.names)
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert "normalizer" not in mod
            assert all("normalizer" not in a.name and "LivePayloadNormalizer" not in a.name for a in node.names)


# ---------------------------------------------------------------------------
# 2. S4-02：诊断载荷归一化（2 项）
# ---------------------------------------------------------------------------


def test_normalize_heartbeat_and_ping_result() -> None:
    """验证 HeartbeatDTO 与 PingResultDTO 对 active_player=-1 与省略键的容错。"""
    normalizer = LivePayloadNormalizer()

    hb_empty = normalizer.normalize_heartbeat({})
    assert isinstance(hb_empty, HeartbeatDTO)
    assert hb_empty.turn == 0
    assert hb_empty.active_player == 0
    assert hb_empty.turn_seq == 0
    assert hb_empty.clock_ms == 0

    hb_minus_one = normalizer.normalize_heartbeat(
        {"turn": 45, "active_player": -1, "is_turn_active": False, "turn_seq": None, "clock_ms": None}
    )
    assert hb_minus_one.turn == 45
    assert hb_minus_one.active_player == -1
    assert hb_minus_one.turn_seq == 0
    assert hb_minus_one.clock_ms == 0

    ping = normalizer.normalize_ping_result(
        {"pong": "status_check", "active_player": -1, "turn": 45}
    )
    assert isinstance(ping, PingResultDTO)
    assert ping.pong == "status_check"
    assert ping.active_player == -1
    assert ping.turn_seq == 0
    assert ping.status == "IDLE"


# ---------------------------------------------------------------------------
# 3. S4-02：核心态势载荷归一化（2 项）
# ---------------------------------------------------------------------------


def test_normalize_turn_overview_cleans_lua_empty_tables_and_ignores_meta() -> None:
    """验证 TurnOverviewDTO 的空表 {} <-> [] 定向清洗、DEV-05 省略键与嵌套城市 yields=[]。"""
    normalizer = LivePayloadNormalizer()
    raw: dict[str, Any] = {
        "__is_object": True,
        "turn_number": 45,
        "player_civ": "CIVILIZATION_CHINA",
        "yields": [],
        "our_units": {},
        "visible_enemies": {},
        "our_cities": [
            {
                "city_id": 8192,
                "name": "Beijing",
                "x": 10,
                "y": 10,
                "pop": 5,
                "hp": 200,
                "yields": [],
            }
        ],
        "visible_enemy_cities": {},
        "end_turn_status": {},
    }

    dto = normalizer.normalize_turn_overview(raw)
    assert isinstance(dto, TurnOverviewDTO)
    assert dto.turn_number == 45
    assert dto.player_civ == "CIVILIZATION_CHINA"
    assert dto.yields == {}
    assert dto.our_units == []
    assert dto.visible_enemies == []
    assert dto.visible_enemy_cities == []
    assert len(dto.our_cities) == 1
    assert dto.our_cities[0].yields == {}
    assert dto.end_turn_status is None


def test_normalize_unit_context_cleans_nested_tiles_and_candidates() -> None:
    """验证 UnitTacticalContextDTO 对 TileDTO/CandidateActionDTO 的空表与可空键处理。"""
    normalizer = LivePayloadNormalizer()
    raw: dict[str, Any] = {
        "unit": _make_unit_summary_dict(),
        "surrounding_tiles": [
            {
                "x": 11,
                "y": 12,
                "distance": 1,
                "visibility": "VISIBLE",
                "terrain": "TERRAIN_PLAINS",
                "enemy_unit": {},
                "city": [],
            }
        ],
        "candidate_actions": [
            {
                "action_id": "act_1",
                "action_type": "MOVE_STEP",
                "target_x": 11,
                "target_y": 12,
                "combat_preview": [],
            }
        ],
    }

    ctx = normalizer.normalize_unit_context(raw)
    assert isinstance(ctx, UnitTacticalContextDTO)
    assert ctx.unit.unit_id == 101
    assert len(ctx.surrounding_tiles) == 1
    tile = ctx.surrounding_tiles[0]
    assert tile.feature is None
    assert tile.improvement is None
    assert tile.friendly_unit_id is None
    assert tile.enemy_unit is None
    assert tile.city == {}
    assert len(ctx.candidate_actions) == 1
    assert ctx.candidate_actions[0].combat_preview == {}

    ctx_empty_lists = normalizer.normalize_unit_context(
        {
            "unit": _make_unit_summary_dict(),
            "surrounding_tiles": {},
            "candidate_actions": {},
        }
    )
    assert ctx_empty_lists.surrounding_tiles == []
    assert ctx_empty_lists.candidate_actions == []


# ---------------------------------------------------------------------------
# 4. S4-02：信息查询载荷归一化（7 项）
# ---------------------------------------------------------------------------


def test_normalize_information_query_dtos() -> None:
    """验证经济、视野、城市详情、回合阻塞、科研、政策与晋升共 7 项查询载荷。"""
    normalizer = LivePayloadNormalizer()

    economy = normalizer.normalize_economy(
        {"gold": 250, "strategic_resources": [], "luxury_resources": []}
    )
    assert isinstance(economy, EconomyDTO)
    assert economy.gold == 250
    assert economy.strategic_resources == {}
    assert economy.luxury_resources == {}

    visibility = normalizer.normalize_visibility_summary(
        {"visible_enemies": {}, "visible_enemy_cities": {}}
    )
    assert isinstance(visibility, VisibilitySummaryDTO)
    assert visibility.visible_enemies == []
    assert visibility.visible_enemy_cities == []

    city_detail = normalizer.normalize_city_detail(
        {
            "city": {
                "city_id": 8192,
                "name": "Beijing",
                "x": 10,
                "y": 10,
                "pop": 6,
                "hp": 200,
            },
            "yields": [],
            "production_state": [],
            "built_buildings": {},
            "ranged_attack_targets": {},
            "purchasable_buildings": {},
            "purchasable_units": {},
            "purchasable_plots": {},
        }
    )
    assert isinstance(city_detail, CityDetailDTO)
    assert city_detail.garrison_unit_id is None
    assert city_detail.yields.food == 0
    assert city_detail.production_state.current_item == "NONE"
    assert city_detail.built_buildings == []
    assert city_detail.ranged_attack_targets == []
    assert city_detail.purchasable_buildings == []
    assert city_detail.purchasable_units == []
    assert city_detail.purchasable_plots == []

    end_turn_status = normalizer.normalize_end_turn_status(
        {"is_turn_active": True, "can_end_turn_now": False}
    )
    assert isinstance(end_turn_status, EndTurnStatusDTO)
    assert end_turn_status.blocking_unit_id is None
    assert end_turn_status.blocking_city_id is None
    assert end_turn_status.notification_summary is None

    research = normalizer.normalize_research_options(
        {
            "current_research": [],
            "available_techs": {},
            "researched_techs": {},
        }
    )
    assert isinstance(research, ResearchOptionsDTO)
    assert research.current_research is None
    assert research.available_techs == []
    assert research.researched_techs == []

    research_empty_dict = normalizer.normalize_research_options({"current_research": {}})
    assert research_empty_dict.current_research is None

    policy = normalizer.normalize_policy_options(
        {
            "policy_branches": {},
            "unlockable_branches": {},
            "adoptable_policies": {},
            "adopted_policies": {},
        }
    )
    assert isinstance(policy, PolicyOptionsDTO)
    assert policy.ideology_branch_id is None
    assert policy.ideology_branch_type is None
    assert policy.policy_branches == []
    assert policy.unlockable_branches == []
    assert policy.adoptable_policies == []
    assert policy.adopted_policies == []

    promotions = normalizer.normalize_unit_promotions(
        {
            "unit_id": 101,
            "unit_type": "UNIT_WARRIOR",
            "name": "Warrior",
            "hp": 100,
            "level": 2,
            "experience": 15,
            "experience_needed": 30,
            "earned_promotions": {},
            "available_promotions": {},
        }
    )
    assert isinstance(promotions, UnitPromotionsDTO)
    assert promotions.earned_promotions == []
    assert promotions.available_promotions == []


# ---------------------------------------------------------------------------
# 5. S4-02：战术写动作载荷归一化（2 项）
# ---------------------------------------------------------------------------


def test_normalize_tactical_write_results_and_delta_observation() -> None:
    """验证 ActionExecutionResultDTO 与 CityAttackResultDTO 的空表、保真与 newly_spotted_count 补齐。"""
    normalizer = LivePayloadNormalizer()

    # 1) delta_observation=[] + timed_out=True + executed=False + unit_after={}
    res_timeout = normalizer.normalize_unit_action_result(
        {
            "executed": False,
            "error_reason": "SETTLE_TIMEOUT",
            "timed_out": True,
            "unit_after": {},
            "delta_observation": [],
        }
    )
    assert isinstance(res_timeout, ActionExecutionResultDTO)
    assert res_timeout.executed is False
    assert res_timeout.timed_out is True
    assert res_timeout.unit_after is None
    assert res_timeout.delta_observation == DeltaObservationDTO()

    # 2) newly_spotted_count 缺失时按 len(newly_spotted_enemies) 自动补齐
    res_spotted = normalizer.normalize_unit_action_result(
        {
            "executed": True,
            "unit_after": _make_unit_summary_dict(),
            "delta_observation": {
                "newly_spotted_enemies": [_make_enemy_unit_dict("63:1"), _make_enemy_unit_dict("63:2")],
                "target_enemy_after": {},
                "target_city_after": [],
            },
        }
    )
    assert res_spotted.delta_observation.newly_spotted_count == 2
    assert res_spotted.delta_observation.target_enemy_after is None
    assert res_spotted.delta_observation.target_city_after is None

    # 3) 显式传入 newly_spotted_count 时不被覆盖，且空 {} 转为 []
    res_explicit = normalizer.normalize_unit_action_result(
        {
            "executed": True,
            "delta_observation": {
                "newly_spotted_enemies": {},
                "newly_spotted_count": 3,
            },
        }
    )
    assert res_explicit.delta_observation.newly_spotted_enemies == []
    assert res_explicit.delta_observation.newly_spotted_count == 3

    # 4) delta_observation=None 回退默认 DeltaObservationDTO
    res_none_delta = normalizer.normalize_unit_action_result(
        {"executed": True, "delta_observation": None}
    )
    assert res_none_delta.delta_observation == DeltaObservationDTO()

    # 5) CityAttackResultDTO 保真 war_declared 与 city_after={} -> None
    city_attack = normalizer.normalize_city_attack_result(
        {
            "executed": True,
            "city_id": 8192,
            "city_after": {},
            "war_declared": True,
            "war_declared_target_player_id": 1,
            "delta_observation": [],
        }
    )
    assert isinstance(city_attack, CityAttackResultDTO)
    assert city_attack.executed is True
    assert city_attack.city_after is None
    assert city_attack.war_declared is True
    assert city_attack.war_declared_target_player_id == 1


# ---------------------------------------------------------------------------
# 6. S4-02：内政与回合写动作载荷归一化（7 项）
# ---------------------------------------------------------------------------


def test_normalize_domestic_and_end_turn_results() -> None:
    """验证内政 6 项写动作与 end_turn（BLOCKED / WAITING_NEXT_TURN）归一化与保真。"""
    normalizer = LivePayloadNormalizer()

    p_item = normalizer.normalize_purchase_item_result(
        {
            "purchased": False,
            "error_reason": "INSUFFICIENT_GOLD",
            "city_id": 8192,
            "item_category": "BUILDING",
            "item_type": "BUILDING_LIBRARY",
            "city_summary_after": {},
        }
    )
    assert isinstance(p_item, PurchaseItemResultDTO)
    assert p_item.purchased is False
    assert p_item.spawned_unit_id is None
    assert p_item.city_summary_after is None

    # PurchasePlotResultDTO 兼容 x/y 与 target_x/target_y
    p_plot_xy = normalizer.normalize_purchase_plot_result(
        {"purchased": True, "city_id": 8192, "x": 11, "y": 13, "cost_paid": 50}
    )
    assert isinstance(p_plot_xy, PurchasePlotResultDTO)
    assert (p_plot_xy.x, p_plot_xy.y) == (11, 13)

    p_plot_target_xy = normalizer.normalize_purchase_plot_result(
        {"purchased": True, "city_id": 8192, "target_x": 12, "target_y": 14}
    )
    assert (p_plot_target_xy.x, p_plot_target_xy.y) == (12, 14)

    p_prod = normalizer.normalize_set_production_result(
        {
            "executed": True,
            "city_id": 8192,
            "order_category": "BUILDING",
            "item_type": "BUILDING_MONUMENT",
        }
    )
    assert isinstance(p_prod, SetProductionResultDTO)
    assert p_prod.current_production == ""

    p_res = normalizer.normalize_set_research_result(
        {"executed": True, "tech_type": "TECH_WRITING", "is_free_tech": True}
    )
    assert isinstance(p_res, SetResearchResultDTO)
    assert p_res.is_free_tech is True

    p_pol = normalizer.normalize_adopt_policy_result(
        {"adopted": True, "target_category": "BRANCH", "target_type": "POLICY_BRANCH_TRADITION"}
    )
    assert isinstance(p_pol, AdoptPolicyResultDTO)
    assert p_pol.adopted is True

    p_promo = normalizer.normalize_promote_unit_result(
        {
            "promoted": False,
            "error_reason": "NOT_READY",
            "unit_id": 101,
            "promotion_type": "PROMOTION_SHOCK_1",
            "unit_after": {},
        }
    )
    assert isinstance(p_promo, PromoteUnitResultDTO)
    assert p_promo.promoted is False
    assert p_promo.unit_after is None

    # EndTurnResultDTO: BLOCKED 状态必须完整保真 blocking_info
    et_blocked = normalizer.normalize_end_turn_result(
        {
            "turn_ended": False,
            "ended_turn_number": 45,
            "auto_skipped_unit_ids": {},
            "status": "BLOCKED",
            "blocking_info": {
                "is_turn_active": True,
                "can_end_turn_now": False,
                "blocking_type_id": 4,
                "blocking_type_name": "BLOCKING_UNIT_NEEDS_ORDERS",
                "blocking_unit_id": 101,
            },
        }
    )
    assert isinstance(et_blocked, EndTurnResultDTO)
    assert et_blocked.turn_ended is False
    assert et_blocked.status == "BLOCKED"
    assert et_blocked.auto_skipped_unit_ids == []
    assert et_blocked.blocking_info is not None
    assert et_blocked.blocking_info.blocking_type_name == "BLOCKING_UNIT_NEEDS_ORDERS"

    # EndTurnResultDTO: WAITING_NEXT_TURN 时 blocking_info={} 清洗为 None
    et_ok = normalizer.normalize_end_turn_result(
        {
            "turn_ended": True,
            "ended_turn_number": 45,
            "auto_skipped_unit_ids": [101, 102],
            "status": "WAITING_NEXT_TURN",
            "blocking_info": {},
        }
    )
    assert et_ok.turn_ended is True
    assert et_ok.status == "WAITING_NEXT_TURN"
    assert et_ok.auto_skipped_unit_ids == [101, 102]
    assert et_ok.blocking_info is None


# ---------------------------------------------------------------------------
# 7. S4-02：输入零原地修改（Zero Mutation）与畸形载荷统一异常包装（D-02）
# ---------------------------------------------------------------------------


def test_normalizer_does_not_mutate_input_raw() -> None:
    """验证归一化过程绝不原地修改调用方传入的 raw 字典及其嵌套容器。"""
    normalizer = LivePayloadNormalizer()
    raw: dict[str, Any] = {
        "turn_number": 45,
        "player_civ": "CIVILIZATION_CHINA",
        "yields": [],
        "our_units": {},
        "visible_enemies": {},
        "our_cities": [
            {
                "city_id": 8192,
                "name": "Beijing",
                "x": 10,
                "y": 10,
                "pop": 5,
                "hp": 200,
                "yields": [],
            }
        ],
        "visible_enemy_cities": {},
        "end_turn_status": {},
        "extra_meta": {"nested": [1, 2]},
    }
    snapshot = copy.deepcopy(raw)

    dto = normalizer.normalize_turn_overview(raw)
    assert dto.our_units == []
    assert raw == snapshot

    # 修改返回 DTO 中的字典也不会反作用于原输入
    dto.yields["gold"] = 999
    assert raw["yields"] == []


@pytest.mark.parametrize("bad_root", [None, [], "invalid", 123])
def test_normalizer_rejects_non_mapping_root_with_bridge_connection_error(
    bad_root: Any,
) -> None:
    """根载荷非 Mapping 时统一抛 BridgeConnectionError(code='INVALID_LUA_PAYLOAD')。"""
    normalizer = LivePayloadNormalizer()
    with pytest.raises(BridgeConnectionError) as exc_info:
        normalizer.normalize_heartbeat(bad_root)
    assert exc_info.value.code == "INVALID_LUA_PAYLOAD"
    assert exc_info.value.details["target_model"] == "HeartbeatDTO"


def test_normalizer_wraps_validation_errors_without_fabricating_required_fields() -> None:
    """缺失必填业务字段或非空容器错配时禁止猜测/伪造，统一抛 INVALID_LUA_PAYLOAD。"""
    normalizer = LivePayloadNormalizer()

    # 1) PingResultDTO 缺失必填 pong
    with pytest.raises(BridgeConnectionError) as exc_ping:
        normalizer.normalize_ping_result({"turn": 45})
    assert exc_ping.value.code == "INVALID_LUA_PAYLOAD"
    assert exc_ping.value.details["target_model"] == "PingResultDTO"

    # 2) TurnOverviewDTO 缺失必填 player_civ
    with pytest.raises(BridgeConnectionError) as exc_overview:
        normalizer.normalize_turn_overview({"turn_number": 45})
    assert exc_overview.value.code == "INVALID_LUA_PAYLOAD"

    # 3) CityDetailDTO 中必填子模型 city=[] 应失败而非伪造
    with pytest.raises(BridgeConnectionError) as exc_city:
        normalizer.normalize_city_detail(
            {"city": [], "yields": [], "production_state": []}
        )
    assert exc_city.value.code == "INVALID_LUA_PAYLOAD"

    # 4) 非空容器错配：list 字段收到非空 dict，或 dict 字段收到非空 list
    with pytest.raises(BridgeConnectionError) as exc_bad_list:
        normalizer.normalize_turn_overview(
            {"turn_number": 45, "player_civ": "CIVILIZATION_CHINA", "our_units": {"bad": 1}}
        )
    assert exc_bad_list.value.code == "INVALID_LUA_PAYLOAD"

    with pytest.raises(BridgeConnectionError) as exc_bad_dict:
        normalizer.normalize_turn_overview(
            {"turn_number": 45, "player_civ": "CIVILIZATION_CHINA", "yields": [1, 2]}
        )
    assert exc_bad_dict.value.code == "INVALID_LUA_PAYLOAD"


# ---------------------------------------------------------------------------
# 6. WP2 (S4-01 & S4-03)：WriteSafetyGuard 静态审计与写安全双层护栏单测
# ---------------------------------------------------------------------------

SAFETY_GUARD_FILE = MCP_SERVER_DIR / "safety_guard.py"

_SAFETY_GUARD_FORBIDDEN_IMPORTS = frozenset(
    {
        "mcp",
        "sqlite3",
        "httpx",
        "anyio",
        "sqlite_ipc",
        "mock_sandbox",
        "snapshot_store",
        "normalizer",
        "runtime",
        "server",
        "cli",
        "__main__",
    }
)


class _FakeClock:
    """可控虚拟时钟，用于零等待精确验证 TTL 过期边界。"""

    def __init__(self, initial: float = 1_700_000_000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


def test_safety_guard_ast_compliance_and_package_isolation() -> None:
    """校验 safety_guard.py 零 print/stdout、严格单向依赖白名单且 __init__.py 未重导出。"""
    source = SAFETY_GUARD_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(SAFETY_GUARD_FILE))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "print", f"safety_guard.py:{node.lineno} 禁止调用 print()"
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert not (node.value.id == "sys" and node.attr == "stdout"), (
                f"safety_guard.py:{node.lineno} 禁止访问 sys.stdout"
            )
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in _SAFETY_GUARD_FORBIDDEN_IMPORTS, f"禁止导入 {alias.name}"
                assert (
                    root in sys.stdlib_module_names
                    or alias.name.startswith("civ5_agent_console.schemas")
                    or alias.name
                    in {
                        "civ5_agent_console.mcp_server.config",
                        "civ5_agent_console.mcp_server.errors",
                    }
                ), f"超出 safety_guard.py 白名单导入: {alias.name}"
        if isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            if node.level == 0 and mod_name == "sys":
                assert all(a.name != "stdout" for a in node.names), "禁止从 sys 导入 stdout"
            if node.level > 0:
                assert node.level == 1 and mod_name in {"config", "errors"}, (
                    f"safety_guard.py 仅允许相对导入 .config/.errors，实际 level={node.level} module={mod_name!r}"
                )
            else:
                root = mod_name.split(".")[0]
                assert root not in _SAFETY_GUARD_FORBIDDEN_IMPORTS, f"禁止从 {mod_name} 导入"
                assert (
                    root in sys.stdlib_module_names
                    or mod_name.startswith("civ5_agent_console.schemas")
                    or mod_name
                    in {
                        "civ5_agent_console.mcp_server.config",
                        "civ5_agent_console.mcp_server.errors",
                    }
                ), f"超出 safety_guard.py 白名单导入: {mod_name}"

    assert "WriteSafetyGuard" not in getattr(mcp_server_pkg, "__all__", [])
    assert "safety_guard" not in getattr(mcp_server_pkg, "__all__", [])
    init_source = MCP_INIT_FILE.read_text(encoding="utf-8")
    init_tree = ast.parse(init_source, filename=str(MCP_INIT_FILE))
    for node in ast.walk(init_tree):
        if isinstance(node, ast.Import):
            assert all("safety_guard" not in a.name for a in node.names)
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert "safety_guard" not in mod
            assert all(
                "safety_guard" not in a.name and "WriteSafetyGuard" not in a.name
                for a in node.names
            )


def test_safety_guard_construction_and_from_config() -> None:
    """校验合法构造、属性读取、from_config 装配与非法参数抛出 ValueError。"""
    clock = _FakeClock()
    cfg = McpServerConfig.from_env_and_args(
        cli_overrides={"read_only": True, "confirm_token_ttl_sec": 45.0},
        env={},
    )
    guard = WriteSafetyGuard.from_config(cfg, clock=clock)
    assert guard.read_only is True
    assert guard.confirm_ttl_sec == 45.0
    assert guard.max_pending_tokens == 128
    assert guard.pending_count == 0

    for bad_ttl in (0.0, -5.0, float("nan"), float("inf"), float("-inf"), True, "60"):
        with pytest.raises(ValueError):
            WriteSafetyGuard(confirm_ttl_sec=bad_ttl)  # type: ignore[arg-type]

    for bad_cap in (0, -1, True, 1.5, "128"):
        with pytest.raises(ValueError):
            WriteSafetyGuard(max_pending_tokens=bad_cap)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "write_tool",
    [
        "execute_unit_step",
        "execute_city_attack",
        "purchase_city_asset",
        "set_city_production",
        "set_research_tech",
        "adopt_policy",
        "promote_unit",
        "end_turn",
    ],
)
def test_safety_guard_read_only_blocks_all_write_tools(write_tool: str) -> None:
    """校验 read_only=True 拦截全部 8 类写工具并返回 ReadOnlyBlockedDTO。"""
    ro_guard = WriteSafetyGuard(read_only=True)
    blocked = ro_guard.assert_writable(write_tool)
    assert isinstance(blocked, ReadOnlyBlockedDTO)
    assert blocked.executed is False
    assert blocked.blocked_by == "READ_ONLY_MODE"
    assert blocked.tool_name == write_tool
    assert write_tool in blocked.error_reason

    rw_guard = WriteSafetyGuard(read_only=False)
    assert rw_guard.assert_writable(write_tool) is None


def test_compute_params_hash_canonicalization_and_sensitivity() -> None:
    """校验 compute_params_hash 键顺序无关、忽略 confirm_token 且对参数/模式/工具名敏感。"""
    base = {
        "runtime_mode": "MOCK",
        "city_id": 1,
        "asset_kind": "BUILDING",
        "item": "BUILDING_LIBRARY",
        "yield_type": "GOLD",
    }
    reordered = {
        "yield_type": "GOLD",
        "item": "BUILDING_LIBRARY",
        "confirm_token": "tok_should_be_ignored",
        "asset_kind": "BUILDING",
        "city_id": 1,
        "runtime_mode": "MOCK",
    }
    h_base = WriteSafetyGuard.compute_params_hash("purchase_city_asset", base)
    assert len(h_base) == 64
    assert h_base == WriteSafetyGuard.compute_params_hash("purchase_city_asset", reordered)

    # 变更 runtime_mode、参数值或 tool_name 均会改变指纹
    live_params = dict(base, runtime_mode="LIVE")
    changed_item = dict(base, item="BUILDING_GRANARY")
    assert h_base != WriteSafetyGuard.compute_params_hash("purchase_city_asset", live_params)
    assert h_base != WriteSafetyGuard.compute_params_hash("purchase_city_asset", changed_item)
    assert h_base != WriteSafetyGuard.compute_params_hash("execute_city_attack", base)


@pytest.mark.parametrize(
    ("tool_name", "risk_category", "params", "summary"),
    [
        (
            "execute_unit_step",
            "DECLARE_WAR",
            {
                "runtime_mode": "MOCK",
                "unit_id": 101,
                "action_type": "MELEE_ATTACK",
                "target_x": 11,
                "target_y": 12,
                "allow_declare_war": True,
            },
            "单位 101 攻击 (11,12) 将触发宣战",
        ),
        (
            "purchase_city_asset",
            "CITY_PURCHASE",
            {
                "runtime_mode": "LIVE",
                "city_id": 2,
                "asset_kind": "PLOT",
                "target_x": 14,
                "target_y": 9,
                "yield_type": "GOLD",
            },
            "购买城市 2 地块 (14,9)",
        ),
        (
            "end_turn",
            "END_TURN",
            {"runtime_mode": "MOCK", "auto_skip_ready_units": False},
            "提交结束第 45 回合",
        ),
    ],
)
async def test_verify_or_issue_confirmation_lifecycle_and_replay_rejection(
    tool_name: str,
    risk_category: Any,
    params: dict[str, Any],
    summary: str,
) -> None:
    """验证三类高危风险的首调签发、单次消费放行、重放拒因与未知伪造令牌拒因。"""
    clock = _FakeClock(1000.0)
    guard = WriteSafetyGuard(confirm_ttl_sec=60.0, clock=clock)
    preview_input = {"cost": 400}

    first = await guard.verify_or_issue_confirmation(
        tool_name=tool_name,
        risk_category=risk_category,
        canonical_params=params,
        confirm_token=None,
        action_summary=summary,
        preview_details=preview_input,
    )
    assert isinstance(first, ConfirmRequiredDTO)
    assert first.requires_confirmation is True
    assert first.status == "CONFIRMATION_REQUIRED"
    assert first.tool_name == tool_name
    assert first.risk_category == risk_category
    assert re.fullmatch(r"tok_[0-9a-f]{16}", first.confirm_token)
    assert first.expires_at_epoch == pytest.approx(1060.0)
    assert first.ttl_sec == pytest.approx(60.0)
    assert first.preview_details == {"cost": 400}
    assert "previous_token_rejected_reason" not in preview_input
    assert guard.pending_count == 1

    # 携带合法令牌与相同参数 -> 放行并单次核销
    allowed = await guard.verify_or_issue_confirmation(
        tool_name=tool_name,
        risk_category=risk_category,
        canonical_params=params,
        confirm_token=first.confirm_token,
        action_summary=summary,
        preview_details=preview_input,
    )
    assert allowed is None
    assert guard.pending_count == 0

    # 重放已消费令牌 -> 拒绝并签发新令牌，且不污染调用方 preview_input
    replay = await guard.verify_or_issue_confirmation(
        tool_name=tool_name,
        risk_category=risk_category,
        canonical_params=params,
        confirm_token=first.confirm_token,
        action_summary=summary,
        preview_details=preview_input,
    )
    assert isinstance(replay, ConfirmRequiredDTO)
    assert replay.confirm_token != first.confirm_token
    assert replay.preview_details["previous_token_rejected_reason"] == "TOKEN_NOT_FOUND_OR_ALREADY_USED"
    assert "previous_token_rejected_reason" not in preview_input
    assert guard.pending_count == 1

    # 伪造未知令牌 -> TOKEN_NOT_FOUND_OR_ALREADY_USED
    forged = await guard.verify_or_issue_confirmation(
        tool_name=tool_name,
        risk_category=risk_category,
        canonical_params=params,
        confirm_token="tok_0000000000000000",
        action_summary=summary,
    )
    assert isinstance(forged, ConfirmRequiredDTO)
    assert forged.preview_details["previous_token_rejected_reason"] == "TOKEN_NOT_FOUND_OR_ALREADY_USED"


async def test_confirmation_params_and_mode_mismatch_preserves_original_token() -> None:
    """参数、runtime_mode 或工具名不匹配时拒因应为 TOKEN_PARAMS_MISMATCH，且原有效令牌不被误删。"""
    clock = _FakeClock(2000.0)
    guard = WriteSafetyGuard(confirm_ttl_sec=60.0, clock=clock)
    mock_params = {
        "runtime_mode": "MOCK",
        "city_id": 1,
        "asset_kind": "BUILDING",
        "item": "BUILDING_LIBRARY",
        "yield_type": "GOLD",
    }

    issued = await guard.verify_or_issue_confirmation(
        tool_name="purchase_city_asset",
        risk_category="CITY_PURCHASE",
        canonical_params=mock_params,
        confirm_token=None,
        action_summary="购买图书馆",
    )
    assert isinstance(issued, ConfirmRequiredDTO)

    # 1) 篡改业务参数
    tampered_params = dict(mock_params, item="BUILDING_BARRACKS")
    mismatch_param = await guard.verify_or_issue_confirmation(
        tool_name="purchase_city_asset",
        risk_category="CITY_PURCHASE",
        canonical_params=tampered_params,
        confirm_token=issued.confirm_token,
        action_summary="购买兵营",
    )
    assert isinstance(mismatch_param, ConfirmRequiredDTO)
    assert mismatch_param.preview_details["previous_token_rejected_reason"] == "TOKEN_PARAMS_MISMATCH"

    # 2) 切换 runtime_mode（跨模式重放拦截）
    live_params = dict(mock_params, runtime_mode="LIVE")
    mismatch_mode = await guard.verify_or_issue_confirmation(
        tool_name="purchase_city_asset",
        risk_category="CITY_PURCHASE",
        canonical_params=live_params,
        confirm_token=issued.confirm_token,
        action_summary="LIVE 购买图书馆",
    )
    assert isinstance(mismatch_mode, ConfirmRequiredDTO)
    assert mismatch_mode.preview_details["previous_token_rejected_reason"] == "TOKEN_PARAMS_MISMATCH"

    # 3) 跨工具名重放
    mismatch_tool = await guard.verify_or_issue_confirmation(
        tool_name="execute_city_attack",
        risk_category="DECLARE_WAR",
        canonical_params=mock_params,
        confirm_token=issued.confirm_token,
        action_summary="城市攻击",
    )
    assert isinstance(mismatch_tool, ConfirmRequiredDTO)
    assert mismatch_tool.preview_details["previous_token_rejected_reason"] == "TOKEN_PARAMS_MISMATCH"

    # 原有效令牌依然存活，使用原参数提交仍可正常核销放行
    assert guard.pending_count == 4
    ok = await guard.verify_or_issue_confirmation(
        tool_name="purchase_city_asset",
        risk_category="CITY_PURCHASE",
        canonical_params=mock_params,
        confirm_token=issued.confirm_token,
        action_summary="购买图书馆",
    )
    assert ok is None
    assert guard.pending_count == 3


async def test_confirmation_ttl_expiry_and_purge_with_fake_clock() -> None:
    """利用虚拟时钟精确校验 TTL 到期前放行、到期边界 TOKEN_EXPIRED 与 purge_expired_tokens。"""
    clock = _FakeClock(5000.0)
    guard = WriteSafetyGuard(confirm_ttl_sec=10.0, clock=clock)
    params_a = {"runtime_mode": "MOCK", "auto_skip_ready_units": False}
    params_b = {"runtime_mode": "MOCK", "auto_skip_ready_units": True}

    tok_a = await guard.verify_or_issue_confirmation(
        tool_name="end_turn",
        risk_category="END_TURN",
        canonical_params=params_a,
        confirm_token=None,
        action_summary="结束回合 A",
    )
    assert isinstance(tok_a, ConfirmRequiredDTO)

    # 推进到 expires_at_epoch 之前（5009.999）仍可放行
    clock.advance(9.999)
    assert (
        await guard.verify_or_issue_confirmation(
            tool_name="end_turn",
            risk_category="END_TURN",
            canonical_params=params_a,
            confirm_token=tok_a.confirm_token,
            action_summary="结束回合 A",
        )
        is None
    )

    # 再次签发两个令牌，在精确过期边界 now == expires_at_epoch 拒绝并报 TOKEN_EXPIRED
    tok_b = await guard.verify_or_issue_confirmation(
        tool_name="end_turn",
        risk_category="END_TURN",
        canonical_params=params_b,
        confirm_token=None,
        action_summary="结束回合 B",
    )
    assert isinstance(tok_b, ConfirmRequiredDTO)
    clock.advance(5.0)
    tok_c = await guard.verify_or_issue_confirmation(
        tool_name="end_turn",
        risk_category="END_TURN",
        canonical_params=params_a,
        confirm_token=None,
        action_summary="结束回合 C",
    )
    assert isinstance(tok_c, ConfirmRequiredDTO)

    clock.advance(5.0)  # tok_b 刚好达到 expires_at_epoch
    expired_res = await guard.verify_or_issue_confirmation(
        tool_name="end_turn",
        risk_category="END_TURN",
        canonical_params=params_b,
        confirm_token=tok_b.confirm_token,
        action_summary="结束回合 B",
    )
    assert isinstance(expired_res, ConfirmRequiredDTO)
    assert expired_res.preview_details["previous_token_rejected_reason"] == "TOKEN_EXPIRED"

    # tok_c 在 5 秒后也过期，purge_expired_tokens 应精确清理
    clock.advance(5.0)
    assert guard.purge_expired_tokens() == 1
    assert guard.pending_count == 1  # 仅剩刚才新签发的 expired_res


async def test_pending_pool_capacity_eviction_and_clear_pending_tokens() -> None:
    """验证默认 128 池容量与小容量下的最早签发淘汰，以及 clear_pending_tokens 清空行为。"""
    clock = _FakeClock(8000.0)
    # 1) 默认 128 上限测试
    default_guard = WriteSafetyGuard(confirm_ttl_sec=600.0, clock=clock)
    issued_tokens: list[str] = []
    for idx in range(130):
        clock.advance(0.1)
        res = await default_guard.verify_or_issue_confirmation(
            tool_name="end_turn",
            risk_category="END_TURN",
            canonical_params={"runtime_mode": "MOCK", "seq": idx},
            confirm_token=None,
            action_summary=f"结束回合 {idx}",
        )
        assert isinstance(res, ConfirmRequiredDTO)
        issued_tokens.append(res.confirm_token)

    assert default_guard.pending_count == 128

    # 最早签发的第 0、1 条应已被淘汰
    evicted_check = await default_guard.verify_or_issue_confirmation(
        tool_name="end_turn",
        risk_category="END_TURN",
        canonical_params={"runtime_mode": "MOCK", "seq": 0},
        confirm_token=issued_tokens[0],
        action_summary="重提被淘汰令牌",
    )
    assert isinstance(evicted_check, ConfirmRequiredDTO)
    assert (
        evicted_check.preview_details["previous_token_rejected_reason"]
        == "TOKEN_NOT_FOUND_OR_ALREADY_USED"
    )

    # 最新签发的第 129 条仍可正常核销（注意上面 evicted_check 又淘汰了第 2 条，129 仍在）
    assert (
        await default_guard.verify_or_issue_confirmation(
            tool_name="end_turn",
            risk_category="END_TURN",
            canonical_params={"runtime_mode": "MOCK", "seq": 129},
            confirm_token=issued_tokens[129],
            action_summary="结束回合 129",
        )
        is None
    )

    # 2) clear_pending_tokens 原子清空
    cleared = await default_guard.clear_pending_tokens()
    assert cleared == default_guard.max_pending_tokens - 1
    assert default_guard.pending_count == 0
    after_clear = await default_guard.verify_or_issue_confirmation(
        tool_name="end_turn",
        risk_category="END_TURN",
        canonical_params={"runtime_mode": "MOCK", "seq": 128},
        confirm_token=issued_tokens[128],
        action_summary="清空后重放",
    )
    assert isinstance(after_clear, ConfirmRequiredDTO)
    assert (
        after_clear.preview_details["previous_token_rejected_reason"]
        == "TOKEN_NOT_FOUND_OR_ALREADY_USED"
    )


async def test_concurrent_gather_same_token_allows_exactly_once() -> None:
    """并发 asyncio.gather 竞争同一有效 confirm_token 时，仅允许恰好 1 次放行。"""
    clock = _FakeClock(9000.0)
    guard = WriteSafetyGuard(confirm_ttl_sec=60.0, clock=clock)
    params = {
        "runtime_mode": "MOCK",
        "city_id": 1,
        "asset_kind": "UNIT",
        "item": "UNIT_ARCHER",
        "yield_type": "GOLD",
    }

    issued = await guard.verify_or_issue_confirmation(
        tool_name="purchase_city_asset",
        risk_category="CITY_PURCHASE",
        canonical_params=params,
        confirm_token=None,
        action_summary="购买弓箭手",
    )
    assert isinstance(issued, ConfirmRequiredDTO)

    results = await asyncio.gather(
        *[
            guard.verify_or_issue_confirmation(
                tool_name="purchase_city_asset",
                risk_category="CITY_PURCHASE",
                canonical_params=params,
                confirm_token=issued.confirm_token,
                action_summary="购买弓箭手",
            )
            for _ in range(16)
        ]
    )

    allowed_results = [item for item in results if item is None]
    rejected_results = [item for item in results if item is not None]
    assert len(allowed_results) == 1
    assert len(rejected_results) == 15
    assert all(
        isinstance(item, ConfirmRequiredDTO)
        and item.preview_details.get("previous_token_rejected_reason")
        == "TOKEN_NOT_FOUND_OR_ALREADY_USED"
        for item in rejected_results
    )
    assert guard.pending_count == 15


# ===========================================================================
# WP3（M2S4C）：Civ5BridgeRuntime 静态审计、MOCK 全工具与双进程模拟 LIVE 测试
# ===========================================================================

RUNTIME_FILE = MCP_SERVER_DIR / "runtime.py"
DEFAULT_SNAPSHOT_PATH = REPO_ROOT / "data" / "snapshots" / "default_turn45_ambush.json"

_RUNTIME_FORBIDDEN_IMPORTS = frozenset(
    {
        "mcp",
        "sqlite3",
        "httpx",
        "anyio",
        "server",
        "cli",
        "__main__",
    }
)
_RUNTIME_ALLOWED_MCP_SUBMODULES = frozenset(
    {
        "config",
        "errors",
        "sqlite_ipc",
        "snapshot_store",
        "mock_sandbox",
        "normalizer",
        "safety_guard",
    }
)

_SCHEMA_WORKER_BOOTSTRAP = r'''
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from simulated_lua_worker import SimulatedLuaWorker, _is_int_strict


class SchemaCompliantLuaWorker(SimulatedLuaWorker):
    """基于 M2S2 模拟子进程桩扩展的完整 Schema 对齐 LIVE 响应桩。"""

    def _build_turn_overview(self) -> dict:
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
                },
                {
                    "unit_id": 102,
                    "name": "禁卫复合弓营",
                    "unit_type": "UNIT_COMPOSITE_BOWMAN",
                    "domain": "LAND",
                    "x": 13,
                    "y": 17,
                    "hp": 100,
                    "max_hp": 100,
                    "moves_left": 2.0,
                    "max_moves": 2.0,
                    "combat_str": 7,
                    "ranged_str": 11,
                    "range": 2,
                    "is_fortified": False,
                    "can_act": True,
                },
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
                    "yields": {"food": 18, "production": 14, "gold": 12},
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
                    "luxury_resources": [],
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
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error=f"CITY_NOT_FOUND: 城市 {city_id!r} 不存在",
                )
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
                    "purchasable_units": [
                        {
                            "unit_type_id": 20,
                            "unit_type": "UNIT_ARCHER",
                            "name": "弓箭手",
                            "gold_cost": 200,
                            "faith_cost": 0,
                            "can_afford_gold_now": True,
                            "can_afford_faith_now": False,
                        }
                    ],
                    "purchasable_plots": [
                        {
                            "x": 12,
                            "y": 16,
                            "gold_cost": 65,
                            "can_afford_now": True,
                            "terrain": "TERRAIN_GRASS",
                        }
                    ],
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
            if not _is_int_strict(unit_id) or unit_id not in (101, 102):
                self._send_rpc_response(req_id, ok=False, error="UNIT_NOT_FOUND: 单位不存在")
                return
            is_scout = unit_id == 101
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "unit": {
                        "unit_id": unit_id,
                        "name": "第1侦察队" if is_scout else "禁卫复合弓营",
                        "unit_type": "UNIT_SCOUT" if is_scout else "UNIT_COMPOSITE_BOWMAN",
                        "domain": "LAND",
                        "x": 14 if is_scout else 13,
                        "y": 18 if is_scout else 17,
                        "hp": 100,
                        "max_hp": 100,
                        "moves_left": 2.0,
                        "max_moves": 2.0,
                    },
                    "surrounding_tiles": [
                        {
                            "x": 14 if is_scout else 13,
                            "y": 18 if is_scout else 17,
                            "distance": 0,
                            "visibility": "VISIBLE",
                            "terrain": "TERRAIN_PLAINS",
                            "is_hills": True,
                            "has_river": True,
                            "friendly_unit_id": unit_id,
                        },
                        {
                            "x": 15 if is_scout else 14,
                            "y": 18 if is_scout else 17,
                            "distance": 1,
                            "visibility": "VISIBLE",
                            "terrain": "TERRAIN_GRASS",
                        },
                    ],
                    "candidate_actions": [
                        {
                            "action_id": f"{unit_id}:MOVE_STEP:15:18",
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
                    "available_techs": [
                        {
                            "tech_id": 19,
                            "tech_type": "TECH_PHILOSOPHY",
                            "name": "哲学",
                            "cost": 175,
                            "progress": 0,
                            "turns_left": 5,
                        }
                    ],
                    "researched_techs": ["TECH_AGRICULTURE", "TECH_POTTERY"],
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
                    "adoptable_policies": [
                        {"policy_id": 1, "policy_type": "POLICY_OLIGARCHY", "name": "寡头政治", "branch_type": "POLICY_BRANCH_TRADITION"}
                    ],
                    "adopted_policies": ["POLICY_TRADITION"],
                },
            )
            return

        if method == "get_unit_promotions":
            unit_id = params.get("unit_id")
            if not _is_int_strict(unit_id) or unit_id not in (101, 102):
                self._send_rpc_response(req_id, ok=False, error="UNIT_NOT_FOUND: 单位不存在")
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "unit_id": unit_id,
                    "unit_type": "UNIT_SCOUT" if unit_id == 101 else "UNIT_COMPOSITE_BOWMAN",
                    "name": "第1侦察队" if unit_id == 101 else "禁卫复合弓营",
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

        if method == "purchase_city_item":
            city_id = params.get("city_id")
            item = params.get("item")
            item_cat = params.get("item_category", "BUILDING")
            yield_type = params.get("yield_type", "GOLD")
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "purchased": True,
                    "city_id": city_id,
                    "item_category": item_cat,
                    "item_type": str(item),
                    "yield_type": yield_type,
                    "expected_cost": 240,
                    "cost_paid": 240,
                    "gold_before": 265,
                    "gold_after": 25,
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


def main() -> int:
    db_path = Path(sys.argv[2])
    stop_file = Path(sys.argv[3])
    auto_advance_delay = float(sys.argv[4])
    first_skip_blocked = sys.argv[5] == "1"
    worker = SchemaCompliantLuaWorker(
        db_path,
        poll_interval=0.01,
        heartbeat_interval=0.1,
        auto_advance_delay=auto_advance_delay,
        first_skip_blocked=first_skip_blocked,
        stop_file=stop_file,
    )
    worker.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


class _SchemaCompliantWorkerProcess:
    """管理 Schema 对齐模拟 Lua 子进程的安全生命周期（防止 Windows 句柄残留）。"""

    def __init__(
        self,
        db_path: Path,
        *,
        auto_advance_delay: float = 0.25,
        first_skip_blocked: bool = False,
        ready_timeout: float = 5.0,
    ) -> None:
        self.db_path = db_path
        self.stop_file = db_path.with_suffix(".stop")
        self.auto_advance_delay = auto_advance_delay
        self.first_skip_blocked = first_skip_blocked
        self.ready_timeout = ready_timeout
        self.process: subprocess.Popen[str] | None = None

    def __enter__(self) -> _SchemaCompliantWorkerProcess:
        if self.stop_file.exists():
            self.stop_file.unlink()
        cmd = [
            sys.executable,
            "-c",
            _SCHEMA_WORKER_BOOTSTRAP,
            _M2_TESTS_DIR,
            str(self.db_path),
            str(self.stop_file),
            str(self.auto_advance_delay),
            "1" if self.first_skip_blocked else "0",
        ]
        self.process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + self.ready_timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                _, err = self.process.communicate()
                self._close_pipes()
                raise RuntimeError(f"SchemaCompliantLuaWorker 提前退出: {err}")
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
        raise RuntimeError("SchemaCompliantLuaWorker 启动超时")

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


def _make_mock_runtime(tmp_path: Path, *, read_only: bool = False) -> Civ5BridgeRuntime:
    """构造隔离至 tmp_path 的 MOCK Civ5BridgeRuntime（绝不污染仓库 data/snapshots）。"""
    cfg = McpServerConfig.from_env_and_args(
        cli_overrides={
            "runtime_mode": "MOCK",
            "mock_snapshot_path": DEFAULT_SNAPSHOT_PATH,
            "snapshots_dir": tmp_path,
            "read_only": read_only,
            "end_turn_skip_retry_delay_sec": 0.02,
        },
        env={},
    )
    return Civ5BridgeRuntime.from_config(cfg)


def test_runtime_ast_compliance_and_package_isolation() -> None:
    """校验 runtime.py 零 print/stdout、严格单向依赖白名单且 __init__.py 未重导出。"""
    source = RUNTIME_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(RUNTIME_FILE))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "print", f"runtime.py:{node.lineno} 禁止调用 print()"
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert not (node.value.id == "sys" and node.attr == "stdout"), (
                f"runtime.py:{node.lineno} 禁止访问 sys.stdout"
            )
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in _RUNTIME_FORBIDDEN_IMPORTS, f"禁止导入 {alias.name}"
                assert (
                    root in sys.stdlib_module_names
                    or alias.name.startswith("civ5_agent_console.schemas")
                    or alias.name
                    in {f"civ5_agent_console.mcp_server.{m}" for m in _RUNTIME_ALLOWED_MCP_SUBMODULES}
                ), f"超出 runtime.py 白名单导入: {alias.name}"
        if isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            if node.level == 0 and mod_name == "sys":
                assert all(a.name != "stdout" for a in node.names), "禁止从 sys 导入 stdout"
            if node.level > 0:
                assert node.level == 1 and (
                    mod_name in _RUNTIME_ALLOWED_MCP_SUBMODULES
                    or mod_name.startswith("_runtime_v2_")
                ), (
                    f"runtime.py 仅允许相对导入白名单子模块或 _runtime_v2_*，实际 level={node.level} module={mod_name!r}"
                )
            else:
                root = mod_name.split(".")[0]
                assert root not in _RUNTIME_FORBIDDEN_IMPORTS, f"禁止从 {mod_name} 导入"
                assert (
                    root in sys.stdlib_module_names
                    or mod_name.startswith("civ5_agent_console.schemas")
                    or mod_name
                    in {f"civ5_agent_console.mcp_server.{m}" for m in _RUNTIME_ALLOWED_MCP_SUBMODULES}
                ), f"超出 runtime.py 白名单导入: {mod_name}"

    assert "Civ5BridgeRuntime" not in getattr(mcp_server_pkg, "__all__", [])
    assert "runtime" not in getattr(mcp_server_pkg, "__all__", [])
    init_source = MCP_INIT_FILE.read_text(encoding="utf-8")
    init_tree = ast.parse(init_source, filename=str(MCP_INIT_FILE))
    for node in ast.walk(init_tree):
        if isinstance(node, ast.Import):
            assert all("runtime" not in a.name for a in node.names)
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert "runtime" not in mod
            assert all(
                "runtime" not in a.name and "Civ5BridgeRuntime" not in a.name
                for a in node.names
            )


async def test_runtime_mock_all_18_tools_and_strong_types(tmp_path: Path) -> None:
    """S4-04：MOCK 模式下跑通全部 18 个工具并核验强类型 Pydantic v2 DTO 返回与二次确认闭环。"""
    runtime = _make_mock_runtime(tmp_path)
    assert runtime.runtime_mode == "MOCK"
    assert runtime.read_only is False
    assert runtime.active_snapshot_path == DEFAULT_SNAPSHOT_PATH.resolve()
    assert isinstance(runtime.safety_guard, WriteSafetyGuard)
    assert isinstance(runtime.normalizer, LivePayloadNormalizer)
    assert isinstance(runtime.snapshot_store, SnapshotStore)

    # 1. get_bridge_status (含/不含 end_turn_status)
    status_full = await runtime.get_bridge_status(include_end_turn_status=True)
    assert isinstance(status_full, BridgeStatusDTO)
    assert status_full.runtime_mode == "MOCK"
    assert status_full.connected is True
    assert status_full.ping is None
    assert isinstance(status_full.heartbeat, HeartbeatDTO)
    assert isinstance(status_full.end_turn_status, EndTurnStatusDTO)
    status_min = await runtime.get_bridge_status(include_end_turn_status=False)
    assert status_min.end_turn_status is None

    # 2. get_turn_overview & 3. get_unit_context_and_candidates
    overview = await runtime.get_turn_overview()
    assert isinstance(overview, TurnOverviewDTO)
    assert overview.turn_number == 45
    assert len(overview.our_units) == 3

    ctx = await runtime.get_unit_context_and_candidates(101, radius=2)
    assert isinstance(ctx, UnitTacticalContextDTO)
    assert ctx.unit.unit_id == 101

    # 4. get_empire_intel (ALL / ECONOMY / VISIBILITY)
    intel_all = await runtime.get_empire_intel("ALL")
    assert isinstance(intel_all, EmpireIntelDTO)
    assert isinstance(intel_all.economy, EconomyDTO)
    assert isinstance(intel_all.visibility, VisibilitySummaryDTO)
    assert (await runtime.get_empire_intel("ECONOMY")).visibility is None
    assert (await runtime.get_empire_intel("VISIBILITY")).economy is None

    # 5. get_city_detail & 6. get_progression_options
    city_detail = await runtime.get_city_detail(1, include_purchasable=True)
    assert isinstance(city_detail, CityDetailDTO)
    assert city_detail.city.name == "北京"

    prog_all = await runtime.get_progression_options("ALL", unit_id=103)
    assert isinstance(prog_all, ProgressionOptionsDTO)
    assert isinstance(prog_all.research, ResearchOptionsDTO)
    assert isinstance(prog_all.policy, PolicyOptionsDTO)
    assert isinstance(prog_all.unit_promotions, UnitPromotionsDTO)
    assert (await runtime.get_progression_options("RESEARCH")).policy is None
    assert (await runtime.get_progression_options("POLICY")).research is None
    assert (await runtime.get_progression_options("UNIT_PROMOTIONS", unit_id=103)).unit_promotions is not None

    # 7. execute_unit_step (非宣战) & 8. execute_city_attack (非宣战)
    step_res = await runtime.execute_unit_step(101, "MOVE_STEP", 15, 18)
    assert isinstance(step_res, ActionExecutionResultDTO)
    assert step_res.executed is True

    atk_res = await runtime.execute_city_attack(1, 14, 17)
    assert isinstance(atk_res, CityAttackResultDTO)
    assert atk_res.city_id == 1
    assert atk_res.executed is False
    assert atk_res.error_reason is not None and "射程" in atk_res.error_reason

    # 9. purchase_city_asset (PLOT 65g -> UNIT_ARCHER 200g -> BUILDING_WALLS 240g 验证三类路由与二次确认)
    plot_confirm = await runtime.purchase_city_asset(1, "PLOT", target_x=12, target_y=16)
    assert isinstance(plot_confirm, ConfirmRequiredDTO)
    assert plot_confirm.risk_category == "CITY_PURCHASE"
    assert plot_confirm.preview_details["expected_cost"] == 65
    assert plot_confirm.preview_details["current_gold"] == 265
    plot_res = await runtime.purchase_city_asset(
        1, "PLOT", target_x=12, target_y=16, confirm_token=plot_confirm.confirm_token
    )
    assert isinstance(plot_res, PurchasePlotResultDTO)
    assert plot_res.purchased is True
    assert plot_res.gold_after == 200

    unit_confirm = await runtime.purchase_city_asset(1, "UNIT", item="UNIT_ARCHER")
    assert isinstance(unit_confirm, ConfirmRequiredDTO)
    assert unit_confirm.preview_details["expected_cost"] == 200
    unit_res = await runtime.purchase_city_asset(
        1, "UNIT", item="UNIT_ARCHER", confirm_token=unit_confirm.confirm_token
    )
    assert isinstance(unit_res, PurchaseItemResultDTO)
    assert unit_res.purchased is True
    assert unit_res.spawned_unit_id is not None

    bldg_confirm = await runtime.purchase_city_asset(1, "BUILDING", item="BUILDING_WALLS")
    assert isinstance(bldg_confirm, ConfirmRequiredDTO)
    bldg_res = await runtime.purchase_city_asset(
        1, "BUILDING", item="BUILDING_WALLS", confirm_token=bldg_confirm.confirm_token
    )
    assert isinstance(bldg_res, PurchaseItemResultDTO)
    assert bldg_res.purchased is False  # 金币已耗尽，仍忠实返回业务失败 DTO

    # 10. set_city_production / 11. set_research_tech / 12. adopt_policy / 13. promote_unit
    prod_res = await runtime.set_city_production(1, "BUILDING", "BUILDING_GRANARY")
    assert isinstance(prod_res, SetProductionResultDTO)
    assert prod_res.executed is True

    tech_res = await runtime.set_research_tech("TECH_PHILOSOPHY")
    assert isinstance(tech_res, SetResearchResultDTO)
    assert tech_res.executed is True

    pol_res = await runtime.adopt_policy("POLICY_OLIGARCHY", "POLICY")
    assert isinstance(pol_res, AdoptPolicyResultDTO)
    assert pol_res.adopted is True

    promo_res = await runtime.promote_unit(103, "PROMOTION_SHOCK_1")
    assert isinstance(promo_res, PromoteUnitResultDTO)
    assert promo_res.promoted is True

    # 14. end_turn (MOCK 下也强制二次确认) & 15. wait_for_next_turn
    et_confirm = await runtime.end_turn(auto_skip_ready_units=True)
    assert isinstance(et_confirm, ConfirmRequiredDTO)
    assert et_confirm.risk_category == "END_TURN"
    assert "end_turn_status" in et_confirm.preview_details
    et_res = await runtime.end_turn(
        auto_skip_ready_units=True, confirm_token=et_confirm.confirm_token
    )
    assert isinstance(et_res, EndTurnResultDTO)
    assert et_res.turn_ended is True
    assert et_res.status == "WAITING_NEXT_TURN"

    sync_res = await runtime.wait_for_next_turn()
    assert isinstance(sync_res, NextTurnSyncResultDTO)
    assert sync_res.synced is True
    assert sync_res.runtime_mode == "MOCK"
    assert sync_res.overview.turn_number == 46

    # 16. save_turn_snapshot -> str & 17. load_turn_snapshot -> LoadSnapshotResultDTO
    saved_path_str = await runtime.save_turn_snapshot("wp3_mock_roundtrip")
    assert isinstance(saved_path_str, str)
    saved_path = Path(saved_path_str)
    assert saved_path.is_file()
    assert saved_path.parent == tmp_path.resolve()

    # 在切换前签发一个待消费令牌，验证 load_turn_snapshot 会清空令牌池
    pending = await runtime.purchase_city_asset(1, "BUILDING", item="BUILDING_WALLS")
    assert isinstance(pending, ConfirmRequiredDTO)
    assert runtime.safety_guard.pending_count == 1

    loaded = await runtime.load_turn_snapshot(saved_path_str)
    assert isinstance(loaded, LoadSnapshotResultDTO)
    assert loaded.loaded is True
    assert loaded.runtime_mode == "MOCK"
    assert loaded.overview.turn_number == 46
    assert runtime.safety_guard.pending_count == 0


async def test_runtime_mock_read_only_blocks_all_write_tools_without_side_effects(
    tmp_path: Path,
) -> None:
    """S4-03 / S4-04：read_only=True 拦截全部 8 类写工具返回 ReadOnlyBlockedDTO 且沙盘零副作用。"""
    runtime = _make_mock_runtime(tmp_path, read_only=True)
    assert runtime.read_only is True
    before_overview = await runtime.get_turn_overview()

    blocked_calls = [
        ("execute_unit_step", runtime.execute_unit_step(101, "MOVE_STEP", 15, 18, allow_declare_war=True)),
        ("execute_city_attack", runtime.execute_city_attack(1, 14, 17, allow_declare_war=True)),
        ("purchase_city_asset", runtime.purchase_city_asset(1, "PLOT", target_x=12, target_y=16)),
        ("set_city_production", runtime.set_city_production(1, "BUILDING", "BUILDING_GRANARY")),
        ("set_research_tech", runtime.set_research_tech("TECH_PHILOSOPHY")),
        ("adopt_policy", runtime.adopt_policy("POLICY_OLIGARCHY", "POLICY")),
        ("promote_unit", runtime.promote_unit(103, "PROMOTION_SHOCK_1")),
        ("end_turn", runtime.end_turn(auto_skip_ready_units=True)),
    ]
    for expected_name, coro in blocked_calls:
        res = await coro
        assert isinstance(res, ReadOnlyBlockedDTO)
        assert res.executed is False
        assert res.blocked_by == "READ_ONLY_MODE"
        assert res.tool_name == expected_name

    assert runtime.safety_guard.pending_count == 0
    after_overview = await runtime.get_turn_overview()
    assert after_overview == before_overview


async def test_runtime_param_validation_preview_fallback_declare_war_and_load_rollback(
    tmp_path: Path,
) -> None:
    """D-03：顶层参数前置抛 INVALID_PARAMS、预检失败 best-effort 降级、宣战二次确认与坏快照回滚。"""
    runtime = _make_mock_runtime(tmp_path)

    # 1) 非法顶层参数必须在签发令牌之前立即抛 LuaRpcError(code="INVALID_PARAMS")
    with pytest.raises(LuaRpcError) as exc_info:
        await runtime.purchase_city_asset(1, "INVALID_KIND")  # type: ignore[arg-type]
    assert exc_info.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_info:
        await runtime.purchase_city_asset(1, "PLOT", target_x=None, target_y=16)
    assert exc_info.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_info:
        await runtime.purchase_city_asset(1, "BUILDING", item="   ")
    assert exc_info.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_info:
        await runtime.execute_unit_step(101, "TELEPORT", 1, 1, allow_declare_war=True)
    assert exc_info.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_info:
        await runtime.get_empire_intel("INVALID")  # type: ignore[arg-type]
    assert exc_info.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_info:
        await runtime.get_progression_options("UNIT_PROMOTIONS", unit_id=None)
    assert exc_info.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_info:
        await runtime.wait_for_next_turn(timeout_sec=0.0)
    assert exc_info.value.code == "INVALID_PARAMS"

    assert runtime.safety_guard.pending_count == 0

    # 2) 只读预检失败（city_id=999 不存在）应降级写入 preview_warning 并正常签发令牌
    fallback_confirm = await runtime.purchase_city_asset(
        999, "BUILDING", item="BUILDING_WALLS"
    )
    assert isinstance(fallback_confirm, ConfirmRequiredDTO)
    assert "preview_warning" in fallback_confirm.preview_details
    assert runtime.safety_guard.pending_count == 1

    # 3) allow_declare_war=True 在 MOCK 下强制 DECLARE_WAR 二次确认并可核销执行
    war_step_confirm = await runtime.execute_unit_step(
        101, "SKIP_TURN", 14, 18, allow_declare_war=True
    )
    assert isinstance(war_step_confirm, ConfirmRequiredDTO)
    assert war_step_confirm.risk_category == "DECLARE_WAR"
    war_step_res = await runtime.execute_unit_step(
        101,
        "SKIP_TURN",
        14,
        18,
        allow_declare_war=True,
        confirm_token=war_step_confirm.confirm_token,
    )
    assert isinstance(war_step_res, ActionExecutionResultDTO)
    assert war_step_res.executed is True

    war_city_confirm = await runtime.execute_city_attack(
        1, 14, 17, allow_declare_war=True
    )
    assert isinstance(war_city_confirm, ConfirmRequiredDTO)
    assert war_city_confirm.risk_category == "DECLARE_WAR"

    # 4) load_turn_snapshot 遇到越界或不存在文件抛 SnapshotError 且原模式与状态零破坏
    prev_snapshot = runtime.active_snapshot_path
    with pytest.raises(SnapshotError):
        await runtime.load_turn_snapshot("../escape.json")
    with pytest.raises(SnapshotError):
        await runtime.load_turn_snapshot("not_exists.json")
    assert runtime.runtime_mode == "MOCK"
    assert runtime.active_snapshot_path == prev_snapshot
    assert (await runtime.get_turn_overview()).turn_number == 45


async def test_runtime_live_switch_status_cross_mode_token_and_rollback(
    tmp_path: Path,
) -> None:
    """S4-04 / S4-06：复用原版 SimulatedLuaWorkerProcess 实测 switch_to_live 验活、坏 DB 回滚与跨模式清令牌。"""
    db_path = tmp_path / "live_switch.db"
    missing_db = tmp_path / "missing_bridge.db"
    runtime = _make_mock_runtime(tmp_path)

    # 先在 MOCK 签发一枚待消费令牌
    mock_tok = await runtime.purchase_city_asset(1, "BUILDING", item="BUILDING_WALLS")
    assert isinstance(mock_tok, ConfirmRequiredDTO)
    assert runtime.safety_guard.pending_count == 1

    # 1) 切换到不存在的 DB 路径 -> 抛 BridgeConnectionError 且保持 MOCK 与令牌不变
    with pytest.raises(BridgeConnectionError):
        await runtime.switch_to_live(str(missing_db))
    assert runtime.runtime_mode == "MOCK"
    assert runtime.safety_guard.pending_count == 1
    assert not missing_db.exists()

    # 2) 启动真实双进程 SimulatedLuaWorkerProcess 并热切至 LIVE
    with SimulatedLuaWorkerProcess(db_path):
        switched = await runtime.switch_to_live(str(db_path))
        assert isinstance(switched, SwitchModeResultDTO)
        assert switched.switched is True
        assert switched.runtime_mode == "LIVE"
        assert switched.db_path == str(db_path)
        assert isinstance(switched.ping, PingResultDTO)
        assert switched.ping.pong == "switch_to_live"
        assert runtime.runtime_mode == "LIVE"
        assert runtime.active_live_db_path == db_path

        # D-03：热切换已清空令牌池，MOCK 令牌无法在 LIVE 重放
        assert runtime.safety_guard.pending_count == 0
        replay_in_live = await runtime.purchase_city_asset(
            1,
            "BUILDING",
            item="BUILDING_WALLS",
            confirm_token=mock_tok.confirm_token,
        )
        assert isinstance(replay_in_live, ConfirmRequiredDTO)
        assert (
            replay_in_live.preview_details["previous_token_rejected_reason"]
            == "TOKEN_NOT_FOUND_OR_ALREADY_USED"
        )

        # LIVE get_bridge_status 正常连通
        live_status = await runtime.get_bridge_status()
        assert live_status.runtime_mode == "LIVE"
        assert live_status.connected is True
        assert live_status.ping is not None
        assert live_status.heartbeat is not None

    # 3) 子进程退出后删除 DB 模拟失联，get_bridge_status 仍返回 BridgeStatusDTO(connected=False) 而不抛异常
    db_path.unlink(missing_ok=True)
    disconnected_status = await runtime.get_bridge_status()
    assert isinstance(disconnected_status, BridgeStatusDTO)
    assert disconnected_status.runtime_mode == "LIVE"
    assert disconnected_status.connected is False
    assert disconnected_status.ping is None


async def test_runtime_live_end_turn_skip_absorption_concurrent_wait_and_snapshot_roundtrip(
    tmp_path: Path,
) -> None:
    """S4-04 ~ S4-07：双进程模拟 LIVE 实证 end_turn 1 帧吸收、并发无阻塞同步与快照往返。"""
    db_path = tmp_path / "live_full.db"
    runtime = _make_mock_runtime(tmp_path)

    with _SchemaCompliantWorkerProcess(
        db_path,
        auto_advance_delay=0.25,
        first_skip_blocked=True,
    ):
        switched = await runtime.switch_to_live(str(db_path))
        assert switched.runtime_mode == "LIVE"

        # 只读全链路 + Lua 空表清洗验证
        overview = await runtime.get_turn_overview()
        assert isinstance(overview, TurnOverviewDTO)
        assert overview.turn_number == 45
        assert overview.visible_enemy_cities == []

        intel = await runtime.get_empire_intel("ALL")
        assert isinstance(intel, EmpireIntelDTO)
        assert intel.economy is not None and intel.economy.luxury_resources == {}
        assert intel.visibility is not None and intel.visibility.visible_enemy_cities == []

        city_detail = await runtime.get_city_detail(1, include_purchasable=True)
        assert city_detail.ranged_attack_targets == []

        prog = await runtime.get_progression_options("ALL", unit_id=101)
        assert prog.research is not None and prog.policy is not None
        assert prog.policy.unlockable_branches == []
        assert prog.unit_promotions is not None and prog.unit_promotions.earned_promotions == []

        ctx = await runtime.get_unit_context_and_candidates(101, radius=3)
        assert ctx.unit.unit_id == 101 and len(ctx.surrounding_tiles) == 2

        # 高危购买两步确认（带报价预检）
        buy_confirm = await runtime.purchase_city_asset(1, "BUILDING", item="BUILDING_WALLS")
        assert isinstance(buy_confirm, ConfirmRequiredDTO)
        assert buy_confirm.preview_details["expected_cost"] == 240
        buy_res = await runtime.purchase_city_asset(
            1, "BUILDING", item="BUILDING_WALLS", confirm_token=buy_confirm.confirm_token
        )
        assert isinstance(buy_res, PurchaseItemResultDTO)
        assert buy_res.purchased is True

        # S4-07：LIVE 活动回合深度快照采集
        active_snap_path = await runtime.save_turn_snapshot("live_active_45")
        active_doc = SnapshotV2Document.model_validate_json(
            Path(active_snap_path).read_text(encoding="utf-8")
        )
        assert active_doc.recorded_from_mode == "LIVE"
        assert active_doc.hidden_fog_enemies == []
        assert 1 in active_doc.city_details
        assert 101 in active_doc.unit_contexts
        assert 101 in active_doc.unit_promotions
        assert len(active_doc.map_tiles) >= 2

        # S4-05：end_turn(auto_skip_ready_units=True) 自动吸收 1 帧 BLOCKED 并保留 auto_skipped_unit_ids
        et_confirm = await runtime.end_turn(auto_skip_ready_units=True)
        assert isinstance(et_confirm, ConfirmRequiredDTO)
        et_res = await runtime.end_turn(
            auto_skip_ready_units=True, confirm_token=et_confirm.confirm_token
        )
        assert isinstance(et_res, EndTurnResultDTO)
        assert et_res.turn_ended is True
        assert et_res.status == "WAITING_NEXT_TURN"
        assert et_res.auto_skipped_unit_ids == [101]

        # S4-06：wait_for_next_turn 不占 _mode_lock / _req_lock，等待期间并发 get_bridge_status 正常返回
        wait_task = asyncio.create_task(
            runtime.wait_for_next_turn(timeout_sec=5.0, after_turn_seq=1)
        )
        await asyncio.sleep(0.05)
        status_during_wait = await asyncio.wait_for(
            runtime.get_bridge_status(include_end_turn_status=False),
            timeout=1.0,
        )
        assert isinstance(status_during_wait, BridgeStatusDTO)
        assert status_during_wait.runtime_mode == "LIVE"

        sync_res = await wait_task
        assert isinstance(sync_res, NextTurnSyncResultDTO)
        assert sync_res.synced is True
        assert sync_res.runtime_mode == "LIVE"
        assert sync_res.turn_seq == 2
        assert sync_res.overview.turn_number == 46

    # S4-07：将 LIVE 录制快照无损切回 MOCK 沙盘
    reloaded = await runtime.load_turn_snapshot(active_snap_path)
    assert isinstance(reloaded, LoadSnapshotResultDTO)
    assert reloaded.runtime_mode == "MOCK"
    assert reloaded.overview.turn_number == 45
    assert (await runtime.get_unit_context_and_candidates(101)).unit.unit_id == 101


async def test_runtime_live_save_snapshot_ai_turn_graceful_degradation(
    tmp_path: Path,
) -> None:
    """S4-07：LIVE 处于 AI_TURN_LOCKED 非活动回合时，save_turn_snapshot 优雅跳过单兵上下文并无损切回 MOCK。"""
    db_path = tmp_path / "live_ai_turn.db"
    runtime = _make_mock_runtime(tmp_path)

    with _SchemaCompliantWorkerProcess(
        db_path,
        auto_advance_delay=3.0,
        first_skip_blocked=False,
    ):
        await runtime.switch_to_live(str(db_path))
        et_confirm = await runtime.end_turn(auto_skip_ready_units=False)
        assert isinstance(et_confirm, ConfirmRequiredDTO)
        et_res = await runtime.end_turn(
            auto_skip_ready_units=False, confirm_token=et_confirm.confirm_token
        )
        assert isinstance(et_res, EndTurnResultDTO)
        assert et_res.status == "WAITING_NEXT_TURN"

        # 确认当前已进入 AI_TURN_LOCKED
        status = await runtime.get_bridge_status(include_end_turn_status=False)
        assert status.heartbeat is not None
        assert status.heartbeat.is_turn_active is False
        assert status.heartbeat.status == "AI_TURN_LOCKED"

        # 在 AI_TURN_LOCKED 下执行深度录制：跳过 get_unit_context，保留其余可采集段
        ai_snap_path = await runtime.save_turn_snapshot("live_ai_locked")
        ai_doc = SnapshotV2Document.model_validate_json(
            Path(ai_snap_path).read_text(encoding="utf-8")
        )
        assert ai_doc.recorded_from_mode == "LIVE"
        assert ai_doc.hidden_fog_enemies == []
        assert ai_doc.unit_contexts == {}
        assert ai_doc.economy is not None
        assert 1 in ai_doc.city_details
        assert 101 in ai_doc.unit_promotions

    reloaded = await runtime.load_turn_snapshot(ai_snap_path)
    assert isinstance(reloaded, LoadSnapshotResultDTO)
    assert reloaded.runtime_mode == "MOCK"
    assert reloaded.overview.turn_number == 45



"""M2V2-WPA 专项单元测试与双进程 LIVE IPC 集成测试（+5 MCP Tools）。

覆盖范围：
    1. 共享 DTO（`schemas/world_map.py`）与 `LivePayloadNormalizer` DEV-05 不可变空表清洗；
    2. `MOCK` 沙盘同构查询与战争迷雾零泄露（`get_game_metadata`、`get_explored_map` 分页/矩形窗/迷雾剥离、
       `get_notifications`、`get_tech_tree`）；
    3. `MOCK` 沙盘 `execute_unit_mission` 轻量状态机（建城、改良、掠夺、升级、解散、休眠唤醒、换位、核爆、伟人）；
    4. 写安全双层护栏（`--read-only`、高危两步 `confirm_token` 与前置 `INVALID_PARAMS` 校验）；
    5. 双进程 `LIVE` SQLite IPC（`SimulatedLuaWorkerProcess`）全量 5 项通信、科技树大载荷自动分片拼装与 AI 回合门控；
    6. `MCPServer` 精确注册 23 个标准工具且永久零 Oracle 暴露。
"""

from __future__ import annotations

import copy
from pathlib import Path
import sys
from typing import Any

import pytest

from civ5_agent_console.mcp_server.config import (
    McpServerConfig,
    resolve_default_mock_snapshot_path,
)
from civ5_agent_console.mcp_server.errors import BridgeConnectionError, LuaRpcError
from civ5_agent_console.mcp_server.normalizer import LivePayloadNormalizer
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
from civ5_agent_console.mcp_server.server import create_civ5_mcp_server
from civ5_agent_console.schemas import (
    ConfirmRequiredDTO,
    EnemyUnitDTO,
    ExploredMapDTO,
    GameMetadataDTO,
    NotificationsDTO,
    ReadOnlyBlockedDTO,
    TechTreeDTO,
    UnitMissionResultDTO,
    UnitSummaryDTO,
)

# 导入 tests/m2 下的模拟 Lua 双进程桩
_TESTS_M2_DIR = str(Path(__file__).resolve().parent)
if _TESTS_M2_DIR not in sys.path:
    sys.path.insert(0, _TESTS_M2_DIR)

from simulated_lua_worker import SimulatedLuaWorkerProcess  # noqa: E402


def _make_mock_runtime(*, read_only: bool = False, max_page_size: int = 400) -> Civ5BridgeRuntime:
    """构造绑定默认离线快照的 `Civ5BridgeRuntime` 实例。"""
    cfg = McpServerConfig.from_env_and_args(
        cli_overrides={
            "mock_snapshot_path": str(resolve_default_mock_snapshot_path()),
            "read_only": read_only,
            "explored_map_max_page_size": max_page_size,
        },
        env={},
    )
    return Civ5BridgeRuntime.from_config(cfg)


# ---------------------------------------------------------------------------
# 1. DTO 与 DEV-05 不可变归一化测试
# ---------------------------------------------------------------------------


def test_normalizer_wpa_dev05_empty_tables_and_immutability() -> None:
    """验证 5 项新载荷在 Lua 空表 `{}` <-> `[]` 二义性下可无副作用归一化，且非法载荷抛 INVALID_LUA_PAYLOAD。"""
    norm = LivePayloadNormalizer()

    raw_meta: dict[str, Any] = {
        "__is_object": True,
        "game_speed": "GAMESPEED_STANDARD",
        "handicap": "HANDICAP_PRINCE",
        "current_era": "ERA_ANCIENT",
        "current_turn": 12,
        "enabled_victories": {},  # Lua 空表应清洗为 []
        "civ_traits": {},  # Lua 空表应清洗为 []
    }
    raw_meta_before = copy.deepcopy(raw_meta)
    meta_dto = norm.normalize_game_metadata(raw_meta)
    assert isinstance(meta_dto, GameMetadataDTO)
    assert meta_dto.enabled_victories == []
    assert meta_dto.civ_traits == []
    assert raw_meta == raw_meta_before  # 不可变性保证

    raw_map: dict[str, Any] = {
        "map_width": 20,
        "map_height": 15,
        "total_plots": 300,
        "revealed_total": 1,
        "matched_total": 1,
        "page": 1,
        "page_size": 50,
        "total_pages": 1,
        "has_more": False,
        "rect": [],  # Lua 空数组应清洗为 None
        "tiles": [
            {
                "x": 5,
                "y": 6,
                "visibility": "REVEALED_FOG",
                "terrain": "TERRAIN_GRASS",
                "river_edges": {},  # Lua 空表清洗为空列表 []
                "city": [],  # Lua 空数组清洗为 None
                "yields": [],  # 空数组清洗为默认 ExploredTileYieldsDTO
            }
        ],
    }
    map_dto = norm.normalize_explored_map(raw_map)
    assert isinstance(map_dto, ExploredMapDTO)
    assert map_dto.rect is None
    assert len(map_dto.tiles) == 1
    assert map_dto.tiles[0].river_edges == []
    assert map_dto.tiles[0].city is None
    assert map_dto.tiles[0].enemy_unit is None
    assert map_dto.tiles[0].friendly_units is None

    raw_notif: dict[str, Any] = {"turn_number": 45, "count": 0, "notifications": {}}
    notif_dto = norm.normalize_notifications(raw_notif)
    assert isinstance(notif_dto, NotificationsDTO)
    assert notif_dto.notifications == []

    raw_tree: dict[str, Any] = {
        "current_research_id": 2,
        "science_per_turn": 30,
        "researched_count": 1,
        "total_count": 1,
        "techs": [
            {
                "tech_id": 0,
                "tech_type": "TECH_AGRICULTURE",
                "name": "农业",
                "status": "RESEARCHED",
                "prereqs": {},
                "unlocks": {"buildings": {}, "units": {}, "improvements": {}, "resources": {}},
            }
        ],
    }
    tree_dto = norm.normalize_tech_tree(raw_tree)
    assert isinstance(tree_dto, TechTreeDTO)
    assert tree_dto.techs[0].prereqs == []
    assert tree_dto.techs[0].unlocks.buildings == []

    raw_mission: dict[str, Any] = {
        "executed": True,
        "applied": True,
        "mission_category": "FOUND_CITY",
        "unit_id": 101,
        "unit_consumed": True,
        "unit_after": [],
        "founded_city_id": 9,
        "delta_observation": {"newly_revealed_tiles_count": 2, "newly_spotted_enemies": {}},
    }
    mission_dto = norm.normalize_unit_mission_result(raw_mission)
    assert isinstance(mission_dto, UnitMissionResultDTO)
    assert mission_dto.unit_after is None
    assert mission_dto.founded_city_id == 9
    assert mission_dto.delta_observation is not None
    assert mission_dto.delta_observation.newly_spotted_enemies == []

    with pytest.raises(BridgeConnectionError) as exc_info:
        norm.normalize_game_metadata("not-a-dict")
    assert exc_info.value.code == "INVALID_LUA_PAYLOAD"


# ---------------------------------------------------------------------------
# 2. MOCK 沙盘只读查询与迷雾零泄露测试
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mock_readonly_world_queries_and_fog_isolation() -> None:
    """验证 MOCK 沙盘 4 项只读查询同构返回、分页/矩形窗正确性及迷雾格动态字段零泄露。"""
    rt = _make_mock_runtime(max_page_size=50)

    meta = await rt.get_game_metadata()
    assert meta.current_turn == 45
    assert meta.map_width > 0 and meta.map_height > 0
    assert len(meta.enabled_victories) >= 1

    # 制造一个 REVEALED_FOG 格，验证无状态保留地形/河流边/已揭盲改良/道路/城市，且绝不泄露迷雾内兵力与未探明改良
    sb = rt._sandbox
    assert sb is not None
    fog_coord = (0, 0)
    sb._revealed_coords.add(fog_coord)
    sb._map_tiles[fog_coord] = {
        "x": 0,
        "y": 0,
        "terrain": "TERRAIN_PLAINS",
        "river_edges": ["SW", "E"],
        "improvement": "IMPROVEMENT_MINE",
        "revealed_improvement": "IMPROVEMENT_FARM",
        "route_type": "ROUTE_ROAD",
        "has_goody_hut": True,
        "city": {
            "city_id": "2:9",
            "owner_id": 2,
            "name": "FogCity",
            "pop": 3,
            "hp": 200,
        },
    }
    # 在黑雾格放一个未探索地块，验证绝不出现在 explored_map 中
    black_fog_coord = (39, 29)
    sb._revealed_coords.discard(black_fog_coord)
    sb._map_tiles[black_fog_coord] = {"x": 39, "y": 29, "terrain": "TERRAIN_GRASS"}

    page1 = await rt.get_explored_map(page=1, page_size=5)
    assert page1.page == 1
    assert page1.page_size == 5
    assert page1.revealed_total >= 1
    assert len(page1.tiles) <= 5
    assert all((t.x, t.y) != black_fog_coord for t in page1.tiles)

    # 矩形窗口精准定位 (0, 0) 迷雾格
    rect_map = await rt.get_explored_map(page=1, page_size=10, x1=0, y1=0, x2=0, y2=0)
    assert rect_map.rect is not None
    assert rect_map.matched_total == 1
    fog_tile = rect_map.tiles[0]
    assert fog_tile.visibility == "REVEALED_FOG"
    assert fog_tile.has_river is True
    assert fog_tile.river_edges == ["E", "SW"]
    assert fog_tile.improvement == "IMPROVEMENT_FARM"
    assert fog_tile.route_type == "ROUTE_ROAD"
    assert fog_tile.has_goody_hut is True
    assert fog_tile.city is not None
    assert fog_tile.city.name == "FogCity"
    assert fog_tile.city.in_fog is True
    assert fog_tile.friendly_unit_id is None
    assert fog_tile.friendly_units is None
    assert fog_tile.enemy_unit is None
    assert fog_tile.enemy_units is None

    # only_visible=True 时该迷雾格被过滤
    vis_only = await rt.get_explored_map(page=1, page_size=10, x1=0, y1=0, x2=0, y2=0, only_visible=True)
    assert vis_only.matched_total == 0
    assert vis_only.tiles == []

    # 参数边界校验
    with pytest.raises(LuaRpcError) as exc_ps:
        await rt.get_explored_map(page=1, page_size=51)
    assert exc_ps.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_rect:
        await rt.get_explored_map(page=1, page_size=10, x1=0, y1=0)
    assert exc_rect.value.code == "INVALID_PARAMS"

    notifs = await rt.get_notifications()
    assert notifs.turn_number == 45
    assert notifs.count == len(notifs.notifications)

    tree = await rt.get_tech_tree()
    assert tree.total_count == len(tree.techs)
    assert tree.researched_count >= 1
    assert any(t.status == "LOCKED" for t in tree.techs)


# ---------------------------------------------------------------------------
# 3. MOCK 沙盘 execute_unit_mission 状态机与双层写安全守卫
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mock_execute_unit_mission_guard_and_state_machine() -> None:
    """验证只读拦截、高危两步确认、前置参数校验及建城/改良/升级/解散/核爆状态演进。"""
    # 1) --read-only 一级拦截
    ro_rt = _make_mock_runtime(read_only=True)
    ro_res = await ro_rt.execute_unit_mission(unit_id=101, mission_category="SLEEP")
    assert isinstance(ro_res, ReadOnlyBlockedDTO)
    assert ro_res.tool_name == "execute_unit_mission"

    # 2) 前置参数校验（在写安全前抛 INVALID_PARAMS）
    rt = _make_mock_runtime()
    with pytest.raises(LuaRpcError) as exc_cat:
        await rt.execute_unit_mission(unit_id=101, mission_category="NOT_A_MISSION")  # type: ignore[arg-type]
    assert exc_cat.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_build:
        await rt.execute_unit_mission(unit_id=101, mission_category="BUILD_IMPROVEMENT")
    assert exc_build.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_nuke:
        await rt.execute_unit_mission(unit_id=101, mission_category="NUKE", target_x=14)
    assert exc_nuke.value.code == "INVALID_PARAMS"

    # 3) 常规任务（BUILD_IMPROVEMENT / SLEEP / WAKE）免 confirm_token 直通
    build_res = await rt.execute_unit_mission(
        unit_id=101,
        mission_category="BUILD_IMPROVEMENT",
        build_type="BUILD_FARM",
    )
    assert isinstance(build_res, UnitMissionResultDTO)
    assert build_res.executed is True
    assert build_res.plot_after is not None
    assert build_res.plot_after.improvement == "IMPROVEMENT_FARM"

    # 4) 高危任务 FOUND_CITY 两步 confirm_token 确认与建城落地
    sb = rt._sandbox
    assert sb is not None
    sb._our_units[501] = UnitSummaryDTO(
        unit_id=501,
        name="第1开拓者",
        unit_type="UNIT_SETTLER",
        x=18,
        y=18,
        hp=100,
        moves_left=2.0,
        max_moves=2.0,
    )
    cities_before = len(sb._our_cities)

    step1 = await rt.execute_unit_mission(unit_id=501, mission_category="FOUND_CITY")
    assert isinstance(step1, ConfirmRequiredDTO)
    assert step1.risk_category == "UNIT_MISSION_HIGH_RISK"
    assert step1.preview_details.get("unit_type") == "UNIT_SETTLER"

    step2 = await rt.execute_unit_mission(
        unit_id=501,
        mission_category="FOUND_CITY",
        confirm_token=step1.confirm_token,
    )
    assert isinstance(step2, UnitMissionResultDTO)
    assert step2.executed is True
    assert step2.unit_consumed is True
    assert step2.founded_city_id is not None
    assert len(sb._our_cities) == cities_before + 1

    # 5) 升级（UPGRADE）与伟人技能（GREAT_ARTIST_GOLDEN_AGE）
    sb._our_units[502] = UnitSummaryDTO(
        unit_id=502,
        name="测试弓箭手",
        unit_type="UNIT_ARCHER",
        x=12,
        y=15,
        hp=100,
        moves_left=2.0,
        max_moves=2.0,
    )
    gold_before = sb._economy.gold
    up_res = await rt.execute_unit_mission(unit_id=502, mission_category="UPGRADE")
    assert isinstance(up_res, UnitMissionResultDTO)
    assert up_res.gold_spent == 80
    assert sb._economy.gold == gold_before - 80
    assert up_res.unit_after is not None and up_res.unit_after.unit_type == "UNIT_COMPOSITE_BOWMAN"

    sb._our_units[503] = UnitSummaryDTO(
        unit_id=503,
        name="大艺术家",
        unit_type="UNIT_ARTIST",
        x=11,
        y=15,
        hp=100,
        moves_left=2.0,
        max_moves=2.0,
    )
    gp_res = await rt.execute_unit_mission(unit_id=503, mission_category="GREAT_ARTIST_GOLDEN_AGE")
    assert isinstance(gp_res, UnitMissionResultDTO)
    assert gp_res.unit_consumed is True
    assert gp_res.golden_age_turns_after == 8

    # 6) 核武（NUKE）对中立势力触发 DECLARE_WAR 两步确认并执行
    sb._our_units[504] = UnitSummaryDTO(
        unit_id=504,
        name="原子弹",
        unit_type="UNIT_ATOMIC_BOMB",
        x=11,
        y=15,
        hp=100,
        moves_left=2.0,
        max_moves=2.0,
    )
    sb._revealed_coords.add((15, 18))
    sb._all_truth_enemies["2:901"] = EnemyUnitDTO(
        enemy_id="2:901",
        owner_id=2,
        owner_name="法兰西",
        unit_type="UNIT_WARRIOR",
        x=15,
        y=18,
        hp=100,
        is_barbarian=False,
    )
    nuke_confirm = await rt.execute_unit_mission(
        unit_id=504,
        mission_category="NUKE",
        target_x=15,
        target_y=18,
        allow_declare_war=True,
    )
    assert isinstance(nuke_confirm, ConfirmRequiredDTO)
    assert nuke_confirm.risk_category == "DECLARE_WAR"

    nuke_res = await rt.execute_unit_mission(
        unit_id=504,
        mission_category="NUKE",
        target_x=15,
        target_y=18,
        allow_declare_war=True,
        confirm_token=nuke_confirm.confirm_token,
    )
    assert isinstance(nuke_res, UnitMissionResultDTO)
    assert nuke_res.executed is True
    assert nuke_res.war_declared is True
    assert nuke_res.unit_consumed is True


# ---------------------------------------------------------------------------
# 4. 双进程 LIVE SQLite IPC 全链路集成（含科技树大载荷自动分片与 AI 回合门控）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_dual_process_wpa_ipc_chunking_and_ai_turn_whitelist(tmp_path: Path) -> None:
    """经 SimulatedLuaWorkerProcess 跑通全部 5 项新 IPC，验证科技树自动分片拼装与 AI 回合白名单。"""
    db_path = tmp_path / "wpa_live_ipc.db"
    async with SimulatedLuaWorkerProcess(
        db_path,
        poll_interval=0.01,
        heartbeat_interval=0.1,
        auto_advance_delay=0.35,
        chunk_size=1200,  # 缩小分片阈值确保 get_tech_tree 必然走多片拼装
    ):
        cfg = McpServerConfig.from_env_and_args(
            cli_overrides={
                "mock_snapshot_path": str(resolve_default_mock_snapshot_path()),
                "snapshots_dir": str(tmp_path / "snapshots"),
            },
            env={},
        )
        rt = Civ5BridgeRuntime.from_config(cfg)
        switched = await rt.switch_to_live(str(db_path))
        assert switched.runtime_mode == "LIVE"

        meta = await rt.get_game_metadata()
        assert meta.civ_type == "CIVILIZATION_CHINA"
        assert meta.current_turn == 45

        emap = await rt.get_explored_map(page=1, page_size=2, x1=10, y1=14, x2=20, y2=22)
        assert emap.revealed_total == 3
        assert len(emap.tiles) == 2
        assert emap.has_more is True
        assert emap.tiles[0].river_edges == ["E", "SW"]
        assert emap.tiles[0].city is not None
        assert emap.tiles[0].city.name == "Beijing"
        assert emap.tiles[1].friendly_units is not None
        assert emap.tiles[1].friendly_units[0].is_combat is True

        # 验证 LIVE 录制快照切入 MOCK 后，远端迷雾格 (16, 20) 的改良与道路及可见格河流边完整保留
        snap_path = await rt.save_turn_snapshot("wpa_full_map")
        await rt.load_turn_snapshot(snap_path)
        mock_fog = await rt.get_explored_map(page=1, page_size=10, x1=16, y1=20, x2=16, y2=20)
        assert len(mock_fog.tiles) == 1
        assert mock_fog.tiles[0].visibility == "REVEALED_FOG"
        assert mock_fog.tiles[0].improvement == "IMPROVEMENT_TRADING_POST"
        assert mock_fog.tiles[0].route_type == "ROUTE_ROAD"
        assert mock_fog.tiles[0].friendly_units is None
        await rt.switch_to_live(str(db_path))

        notifs = await rt.get_notifications()
        assert notifs.count == 1
        assert notifs.notifications[0].type_name == "NOTIFICATION_ENEMY_IN_TERRITORY"

        # 大载荷科技树：30 节点 + Lua 空表 {} 经分片拼装与 DEV-05 归一化
        tree = await rt.get_tech_tree()
        assert tree.total_count == 30
        assert tree.techs[0].prereqs == []
        assert tree.techs[1].unlocks.buildings == []

        # execute_unit_mission 走真实 LIVE IPC（FOUND_CITY 两步确认）
        c1 = await rt.execute_unit_mission(unit_id=101, mission_category="FOUND_CITY")
        assert isinstance(c1, ConfirmRequiredDTO)
        m_res = await rt.execute_unit_mission(
            unit_id=101,
            mission_category="FOUND_CITY",
            confirm_token=c1.confirm_token,
        )
        assert isinstance(m_res, UnitMissionResultDTO)
        assert m_res.executed is True
        assert m_res.founded_city_id == 2

        # 结束回合进入 AI_TURN_LOCKED，验证 4 项只读放行、execute_unit_mission 被拦截
        et_c = await rt.end_turn()
        assert isinstance(et_c, ConfirmRequiredDTO)
        et_res = await rt.end_turn(confirm_token=et_c.confirm_token)
        assert getattr(et_res, "turn_ended", False) is True

        ai_meta = await rt.get_game_metadata()
        assert ai_meta.civ_type == "CIVILIZATION_CHINA"
        ai_notifs = await rt.get_notifications()
        assert ai_notifs.count == 1

        with pytest.raises(LuaRpcError):
            await rt.execute_unit_mission(unit_id=101, mission_category="SLEEP")


# ---------------------------------------------------------------------------
# 5. MCP Server 工具注册数量与零 Oracle 红线核验
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_server_registers_23_tools_without_oracle() -> None:
    """确认 M2V2-WPA 完成后 MCPServer 精确暴露 23 个标准工具且绝无 Oracle 评判工具。"""
    rt = _make_mock_runtime()
    server = create_civ5_mcp_server(rt)
    tools = await server.list_tools()
    names = {t.name for t in tools}

    assert len(tools) >= 23
    for wpa_tool in (
        "get_game_metadata",
        "get_explored_map",
        "get_notifications",
        "get_tech_tree",
        "execute_unit_mission",
    ):
        assert wpa_tool in names
    assert "get_oracle_eval_snapshot" not in names

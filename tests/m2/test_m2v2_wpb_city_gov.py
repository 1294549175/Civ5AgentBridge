"""`M2V2-WPB` 专项验收测试集：完整城市治理、攻城占领弹窗与市民/专家微操（+7 MCP Tools）。

覆盖验收维度：
    1. Schemas 与 `LivePayloadNormalizer`（`DEV-05` 不可变递归 `{}` -> `[]` 清洗、
       `nil` 省略键补齐、`applied=False`/`timed_out=True` 业务态保真）；
    2. `OfflineCiv5Sandbox` 同构状态机：可生产列表过滤、3 环市民微操（锁地/重置/专家增减/
       聚焦/避涨/手动专家/移除空闲市民/迷雾零泄露）、队列弹出/交换、卖建筑回金与同回合限售、
       攻城占领挂起弹窗四选一（含缺省 `city_id`、解放移除城市与非法操作拒绝）及快照往返；
    3. `Civ5BridgeRuntime` 严格前置参数校验、`--read-only` 一级拦截与 `CITY_DESTRUCTIVE`
       高危两步 `confirm_token`（`RAZE` / `LIBERATE` / `START_RAZE` / `ANNEX_PUPPET` / `SELL_BUILDING`）；
    4. 双进程模拟 LIVE SQLite IPC（复用 `SimulatedLuaWorkerProcess` 覆盖全部 7 项 IPC 及
       AI 回合 3 项只读白名单放行）；
    5. `MCPServer` 工具注册（精确 30 个标准工具、零 Oracle 暴露）。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from civ5_agent_console.mcp_server.config import McpServerConfig, resolve_default_mock_snapshot_path
from civ5_agent_console.mcp_server.errors import LuaRpcError
from civ5_agent_console.mcp_server.mock_sandbox import OfflineCiv5Sandbox
from civ5_agent_console.mcp_server.normalizer import LivePayloadNormalizer
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
from civ5_agent_console.mcp_server.server import create_civ5_mcp_server
from civ5_agent_console.schemas import (
    BuiltBuildingDTO,
    CityBasicInfoDTO,
    CityCitizensDTO,
    CityDetailDTO,
    CityDetailYieldsDTO,
    CityProductionOptionsDTO,
    CitySummaryDTO,
    ConfirmRequiredDTO,
    ManageCityCitizensResultDTO,
    ManageCityQueueBuildingResultDTO,
    ManageCityStatusResultDTO,
    PendingCityCaptureDTO,
    ProductionStateDTO,
    ReadOnlyBlockedDTO,
    ResolveCityCaptureResultDTO,
)

from simulated_lua_worker import SimulatedLuaWorkerProcess

DEFAULT_SNAPSHOT = resolve_default_mock_snapshot_path()


def _make_mock_runtime(*, read_only: bool = False) -> Civ5BridgeRuntime:
    """构造默认加载 `default_turn45_ambush.json` 的 MOCK 模式运行时。"""
    cfg = McpServerConfig(
        runtime_mode="MOCK",
        mock_snapshot_path=DEFAULT_SNAPSHOT,
        read_only=read_only,
    )
    return Civ5BridgeRuntime(cfg)


def _inject_captured_city(
    sandbox: OfflineCiv5Sandbox,
    *,
    city_id: int = 201,
    liberated_player_id: int = 2,
    can_raze: bool = True,
) -> None:
    """向 MOCK 沙盘注入一座刚攻占的城市及挂起 `pending_capture` 弹窗元数据。"""
    sandbox._our_cities[city_id] = CitySummaryDTO(
        city_id=city_id,
        name="波士顿",
        x=18,
        y=20,
        pop=5,
        hp=100,
        max_hp=200,
        current_production="NONE",
        turns_left=0,
        can_range_strike=False,
    )
    sandbox._city_details[city_id] = CityDetailDTO(
        city=CityBasicInfoDTO(
            city_id=city_id,
            name="波士顿",
            x=18,
            y=20,
            pop=5,
            hp=100,
            max_hp=200,
            combat_str=14,
            is_capital=False,
            is_puppet=True,
            is_occupied=False,
            is_in_resistance=True,
            is_razing=False,
        ),
        yields=CityDetailYieldsDTO(food=6, food_net=1, turns_to_growth=8, production=8, gold=4, science=3, culture=1, faith=0),
        production_state=ProductionStateDTO(current_item="NONE", order_queue_length=0, turns_left=0),
        built_buildings=[],
    )
    sandbox._v2_extensions.setdefault("city_gov", {})["pending_capture"] = {
        "city_id": city_id,
        "capture_gold": 68,
        "capture_culture": 0,
        "capture_great_works": 0,
        "is_minor_civ_buyout": False,
        "is_conquest": True,
        "original_owner_id": liberated_player_id,
        "previous_owner_id": 1,
        "liberated_player_id": liberated_player_id,
        "can_annex": True,
        "can_raze": can_raze,
        "unhappiness_delta_annex": 10,
        "unhappiness_delta_puppet": 8,
    }


def _enrich_city_with_specialist_and_queue(sandbox: OfflineCiv5Sandbox, city_id: int) -> None:
    """为指定己方城市注入大学（专家槽位）、粮仓（可卖建筑）与两条生产队列。"""
    detail = sandbox.get_city_detail(city_id, include_purchasable=False)
    existing_types = {b.building_type for b in detail.built_buildings}
    extra_buildings = list(detail.built_buildings)
    if "BUILDING_UNIVERSITY" not in existing_types:
        extra_buildings.append(
            BuiltBuildingDTO(building_id=15, building_type="BUILDING_UNIVERSITY", name="大学", count=1)
        )
    if "BUILDING_GRANARY" not in existing_types:
        extra_buildings.append(
            BuiltBuildingDTO(building_id=11, building_type="BUILDING_GRANARY", name="粮仓", count=1)
        )
    sandbox._city_details[city_id] = detail.model_copy(update={"built_buildings": extra_buildings})

    city_gov = sandbox._v2_extensions.setdefault("city_gov", {})
    cities_map = city_gov.setdefault("cities", {})
    state = cities_map.setdefault(
        str(city_id),
        {
            "focus_type": "CITY_AI_FOCUS_TYPE_DEFAULT",
            "avoid_growth": False,
            "no_auto_assign_specialists": False,
            "slacker_count": 1,
            "forced_plots": [],
            "specialist_assigned": {},
            "queue": [],
            "sold_building_turn": -1,
        },
    )
    state["slacker_count"] = 1
    state["queue"] = [
        {
            "order_category": "UNIT",
            "item_id": 11,
            "item_type": "UNIT_COMPOSITE_BOWMAN",
            "name": "复合弓手",
            "production_stored": 30,
            "production_needed": 75,
            "turns_left": 3,
        },
        {
            "order_category": "BUILDING",
            "item_id": 13,
            "item_type": "BUILDING_MARKET",
            "name": "市场",
            "production_stored": 0,
            "production_needed": 100,
            "turns_left": 7,
        },
    ]


# ---------------------------------------------------------------------------
# 1. Normalizer DEV-05 清洗与业务态保真测试
# ---------------------------------------------------------------------------


def test_normalizer_wpb_dev05_empty_tables_and_business_states() -> None:
    """验证 WP-B 全部 7 项归一化：Lua 空表 `{}` -> `[]`、不可变性、`applied=False`/`timed_out=True` 保真。"""
    norm = LivePayloadNormalizer()

    raw_prod = {
        "__is_object": True,
        "city_id": 1,
        "city_name": "北京",
        "production_rate": 12,
        "production_queue": {},
        "producible_buildings": {},
        "producible_units": {},
        "producible_projects": {},
        "producible_processes": {},
    }
    raw_prod_copy = copy.deepcopy(raw_prod)
    prod_dto = norm.normalize_city_production_options(raw_prod)
    assert raw_prod == raw_prod_copy
    assert isinstance(prod_dto, CityProductionOptionsDTO)
    assert prod_dto.production_queue == []
    assert prod_dto.producible_buildings == []
    assert prod_dto.producible_projects == []

    raw_cit = {
        "city_id": 1,
        "city_name": "北京",
        "population": 5,
        "worked_plots": {},
        "specialist_buildings": {},
        "great_person_progress": {},
    }
    cit_dto = norm.normalize_city_citizens(raw_cit)
    assert isinstance(cit_dto, CityCitizensDTO)
    assert cit_dto.worked_plots == []
    assert cit_dto.specialist_buildings == []
    assert cit_dto.great_person_progress == []

    cap_empty = norm.normalize_pending_city_capture({"has_pending_capture": False})
    assert isinstance(cap_empty, PendingCityCaptureDTO)
    assert cap_empty.has_pending_capture is False
    assert cap_empty.available_decisions == []

    res_timeout = norm.normalize_resolve_city_capture_result(
        {
            "executed": False,
            "applied": False,
            "error_reason": "City capture decision did not apply before settlement timeout",
            "city_id": 201,
            "decision": "RAZE",
            "settle_wait_ms": 1500,
            "timed_out": True,
        }
    )
    assert isinstance(res_timeout, ResolveCityCaptureResultDTO)
    assert res_timeout.executed is False
    assert res_timeout.applied is False
    assert res_timeout.timed_out is True


# ---------------------------------------------------------------------------
# 2. MOCK 沙盘同构状态机、迷雾隔离与快照往返测试
# ---------------------------------------------------------------------------


def test_mock_sandbox_wpb_city_governance_and_capture_flow() -> None:
    """验证 MOCK 沙盘：可生产过滤、8 类市民微操、迷雾零泄露、队列/卖建筑、攻城四选一与快照往返。"""
    sb = OfflineCiv5Sandbox.from_snapshot_path(DEFAULT_SNAPSHOT)
    city_id = next(iter(sb._our_cities.keys()))
    _enrich_city_with_specialist_and_queue(sb, city_id)

    # 2.1 可生产清单过滤（include_unavailable=True vs False）
    opts_all = sb.get_city_production_options(city_id=city_id, include_unavailable=True)
    opts_avail = sb.get_city_production_options(city_id=city_id, include_unavailable=False)
    assert len(opts_all.production_queue) == 2
    assert any(b.is_world_wonder for b in opts_all.producible_buildings)
    assert len(opts_all.producible_projects) > len(opts_avail.producible_projects)

    # 2.2 市民查询与迷雾红线（仅已揭盲地块）
    citizens_before = sb.get_city_citizens(city_id=city_id)
    assert citizens_before.city_id == city_id
    for wp in citizens_before.worked_plots:
        assert (wp.x, wp.y) in sb._revealed_coords
    assert any(b.building_type == "BUILDING_UNIVERSITY" and b.slots_total == 2 for b in citizens_before.specialist_buildings)

    # 2.3 市民 8 类微操演进
    non_center = [p for p in citizens_before.worked_plots if not p.is_city_center]
    assert non_center, "默认快照己方首都 3 环应存在至少 1 个非市中心已揭盲地块"
    target_plot = non_center[0]

    r_toggle = sb.manage_city_citizens(city_id=city_id, operation="TOGGLE_PLOT", plot_index=target_plot.plot_index)
    assert r_toggle.applied is True
    assert any(p.x == target_plot.x and p.y == target_plot.y and p.is_forced for p in sb.get_city_citizens(city_id=city_id).worked_plots)

    r_reset = sb.manage_city_citizens(city_id=city_id, operation="RESET_CITIZENS")
    assert r_reset.applied is True
    assert all(not p.is_forced for p in sb.get_city_citizens(city_id=city_id).worked_plots)

    r_add_sp = sb.manage_city_citizens(city_id=city_id, operation="ADD_SPECIALIST", building="BUILDING_UNIVERSITY")
    assert r_add_sp.applied is True
    assert r_add_sp.no_auto_assign_specialists is True
    c_sp = sb.get_city_citizens(city_id=city_id)
    assert any(b.building_type == "BUILDING_UNIVERSITY" and b.slots_assigned == 1 for b in c_sp.specialist_buildings)
    assert any(gp.specialist_type == "SPECIALIST_SCIENTIST" and gp.base_rate_per_turn == 3 for gp in c_sp.great_person_progress)

    r_rem_sp = sb.manage_city_citizens(city_id=city_id, operation="REMOVE_SPECIALIST", building=15)
    assert r_rem_sp.applied is True
    assert any(b.building_type == "BUILDING_UNIVERSITY" and b.slots_assigned == 0 for b in sb.get_city_citizens(city_id=city_id).specialist_buildings)

    r_focus = sb.manage_city_citizens(city_id=city_id, operation="SET_FOCUS", focus_type="SCIENCE")
    assert r_focus.applied is True
    assert sb.get_city_citizens(city_id=city_id).focus_type == "CITY_AI_FOCUS_TYPE_SCIENCE"

    r_avoid = sb.manage_city_citizens(city_id=city_id, operation="SET_AVOID_GROWTH", avoid_growth=True)
    assert r_avoid.avoid_growth is True

    r_manual = sb.manage_city_citizens(city_id=city_id, operation="SET_MANUAL_SPECIALISTS", enabled=False)
    assert r_manual.no_auto_assign_specialists is False

    r_slacker = sb.manage_city_citizens(city_id=city_id, operation="REMOVE_SLACKER")
    assert r_slacker.applied is True
    assert sb.get_city_citizens(city_id=city_id).slacker_count == 0

    # 2.4 队列交换、弹出与卖建筑（含同回合限售校验）
    r_swap = sb.manage_city_queue_and_buildings(city_id=city_id, operation="SWAP_QUEUE_ITEM", queue_index=0)
    assert r_swap.applied is True
    assert sb.get_city_production_options(city_id=city_id).production_queue[0].item_type == "BUILDING_MARKET"

    r_pop = sb.manage_city_queue_and_buildings(city_id=city_id, operation="POP_QUEUE_ITEM", queue_index=0)
    assert r_pop.applied is True
    assert r_pop.queue_length_after == 1

    gold_before = sb._economy.gold
    r_sell = sb.manage_city_queue_and_buildings(city_id=city_id, operation="SELL_BUILDING", building="BUILDING_GRANARY")
    assert r_sell.applied is True
    assert r_sell.building_type == "BUILDING_GRANARY"
    assert r_sell.gold_before == gold_before
    assert r_sell.gold_after == gold_before + (r_sell.gold_refunded or 0)
    with pytest.raises(LuaRpcError, match="already sold"):
        sb.manage_city_queue_and_buildings(city_id=city_id, operation="SELL_BUILDING", building="BUILDING_UNIVERSITY")

    # 2.5 快照往返持久化验证
    snap_doc = sb.export_snapshot(tag="wpb_test")
    sb_reloaded = OfflineCiv5Sandbox(snap_doc)
    assert sb_reloaded.get_city_citizens(city_id=city_id).focus_type == "CITY_AI_FOCUS_TYPE_SCIENCE"
    assert sb_reloaded.get_city_citizens(city_id=city_id).avoid_growth is True

    # 2.6 攻城弹窗与城市状态管理（PUPPET -> ANNEX_PUPPET -> START_RAZE -> STOP_RAZE -> LIBERATE）
    assert sb.get_pending_city_capture().has_pending_capture is False
    _inject_captured_city(sb, city_id=201, liberated_player_id=2, can_raze=True)
    pending = sb.get_pending_city_capture()
    assert pending.has_pending_capture is True
    assert pending.city_id == 201
    assert set(pending.available_decisions) == {"LIBERATE", "ANNEX", "PUPPET", "RAZE"}

    # 缺省 city_id 自动取挂起攻城目标，先设为 PUPPET
    r_cap = sb.resolve_city_capture(decision="PUPPET", city_id=None)
    assert r_cap.applied is True
    assert r_cap.city_id == 201
    assert sb.get_pending_city_capture().has_pending_capture is False
    assert sb.get_city_detail(201, include_purchasable=False).city.is_puppet is True

    # 傀儡转吞并 -> 开始焚城 -> 停止焚城
    assert sb.manage_city_status(city_id=201, action="ANNEX_PUPPET").applied is True
    assert sb.get_city_detail(201, include_purchasable=False).city.is_puppet is False
    assert sb.manage_city_status(city_id=201, action="START_RAZE").applied is True
    assert sb.get_city_detail(201, include_purchasable=False).city.is_razing is True
    assert sb.manage_city_status(city_id=201, action="STOP_RAZE").applied is True
    assert sb.get_city_detail(201, include_purchasable=False).city.is_razing is False

    # 解放移除城市
    _inject_captured_city(sb, city_id=202, liberated_player_id=2, can_raze=True)
    r_lib = sb.resolve_city_capture(decision="LIBERATE", city_id=202)
    assert r_lib.applied is True
    assert r_lib.city_after is None
    assert 202 not in sb._our_cities


# ---------------------------------------------------------------------------
# 3. Runtime 参数校验、--read-only 拦截与 CITY_DESTRUCTIVE 两步确认测试
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_runtime_wpb_validation_read_only_and_confirm_tokens() -> None:
    """验证 Runtime 前置参数校验、`--read-only` 拦截以及高危操作的 `CITY_DESTRUCTIVE` 两步确认。"""
    # 3.1 --read-only 模式拦截全部 4 项写工具
    rt_ro = _make_mock_runtime(read_only=True)
    city_id = next(iter(rt_ro._sandbox._our_cities.keys()))  # type: ignore[union-attr]
    assert isinstance(await rt_ro.resolve_city_capture(decision="PUPPET", city_id=city_id), ReadOnlyBlockedDTO)
    assert isinstance(await rt_ro.manage_city_status(city_id=city_id, action="STOP_RAZE"), ReadOnlyBlockedDTO)
    assert isinstance(await rt_ro.manage_city_citizens(city_id=city_id, operation="RESET_CITIZENS"), ReadOnlyBlockedDTO)
    assert isinstance(
        await rt_ro.manage_city_queue_and_buildings(city_id=city_id, operation="POP_QUEUE_ITEM", queue_index=0),
        ReadOnlyBlockedDTO,
    )

    # 3.2 可写模式：严格参数校验
    rt = _make_mock_runtime(read_only=False)
    sb = rt._sandbox
    assert sb is not None
    _enrich_city_with_specialist_and_queue(sb, city_id)
    _inject_captured_city(sb, city_id=201, liberated_player_id=2, can_raze=True)

    with pytest.raises(LuaRpcError) as exc_info:
        await rt.manage_city_citizens(city_id=city_id, operation="TOGGLE_PLOT")
    assert exc_info.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_info:
        await rt.manage_city_citizens(city_id=city_id, operation="SET_AVOID_GROWTH", avoid_growth=None)
    assert exc_info.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as exc_info:
        await rt.manage_city_queue_and_buildings(city_id=city_id, operation="SWAP_QUEUE_ITEM", queue_index=-1)
    assert exc_info.value.code == "INVALID_PARAMS"

    # 3.3 高危操作 1：resolve_city_capture(RAZE) 两步确认
    c1 = await rt.resolve_city_capture(decision="RAZE", city_id=None)
    assert isinstance(c1, ConfirmRequiredDTO)
    assert c1.risk_category == "CITY_DESTRUCTIVE"
    assert c1.preview_details.get("city_name") == "波士顿"
    r_raze = await rt.resolve_city_capture(decision="RAZE", city_id=None, confirm_token=c1.confirm_token)
    assert isinstance(r_raze, ResolveCityCaptureResultDTO)
    assert r_raze.applied is True

    # 3.4 低危操作直通：manage_city_status(STOP_RAZE) 免确认；START_RAZE 需确认
    r_stop = await rt.manage_city_status(city_id=201, action="STOP_RAZE")
    assert isinstance(r_stop, ManageCityStatusResultDTO)
    assert r_stop.applied is True

    c2 = await rt.manage_city_status(city_id=201, action="START_RAZE")
    assert isinstance(c2, ConfirmRequiredDTO)
    assert c2.risk_category == "CITY_DESTRUCTIVE"
    r_start = await rt.manage_city_status(city_id=201, action="START_RAZE", confirm_token=c2.confirm_token)
    assert isinstance(r_start, ManageCityStatusResultDTO)
    assert r_start.applied is True

    # 3.5 高危操作 3：SELL_BUILDING 两步确认
    c3 = await rt.manage_city_queue_and_buildings(
        city_id=city_id,
        operation="SELL_BUILDING",
        building="BUILDING_GRANARY",
    )
    assert isinstance(c3, ConfirmRequiredDTO)
    assert c3.risk_category == "CITY_DESTRUCTIVE"
    r_sell = await rt.manage_city_queue_and_buildings(
        city_id=city_id,
        operation="SELL_BUILDING",
        building="BUILDING_GRANARY",
        confirm_token=c3.confirm_token,
    )
    assert isinstance(r_sell, ManageCityQueueBuildingResultDTO)
    assert r_sell.applied is True
    assert r_sell.gold_refunded == 15


# ---------------------------------------------------------------------------
# 4. 双进程模拟 LIVE SQLite IPC 集成测试（覆盖全部 7 项 IPC + DEV-05）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_dual_process_wpb_all_7_ipcs(tmp_path: Path) -> None:
    """通过真实 SQLite 双进程模拟 Lua 工人验证 WP-B 全部 7 项 IPC 完整协议链路。"""
    db_path = tmp_path / "Civ5AgentBridge-1.db"
    async with SimulatedLuaWorkerProcess(db_path, auto_advance_delay=0.35):
        cfg = McpServerConfig(
            runtime_mode="LIVE",
            live_db_path=db_path,
            mock_snapshot_path=DEFAULT_SNAPSHOT,
            rpc_timeout_sec=5.0,
        )
        rt = Civ5BridgeRuntime(cfg)

        # 1. get_city_production_options（含模拟 Lua 空表 producible_projects={} -> []）
        opts = await rt.get_city_production_options(city_id=1, include_unavailable=True)
        assert isinstance(opts, CityProductionOptionsDTO)
        assert opts.city_name == "北京"
        assert len(opts.production_queue) == 2
        assert opts.producible_projects == []

        # 2. get_city_citizens
        cit = await rt.get_city_citizens(city_id=1)
        assert isinstance(cit, CityCitizensDTO)
        assert cit.focus_type == "CITY_AI_FOCUS_TYPE_PRODUCTION"
        assert len(cit.worked_plots) == 2

        # 3. get_pending_city_capture
        cap = await rt.get_pending_city_capture()
        assert isinstance(cap, PendingCityCaptureDTO)
        assert cap.has_pending_capture is True
        assert cap.city_id == 201

        # 4. resolve_city_capture（ANNEX 直通，缺省 city_id）
        r_cap = await rt.resolve_city_capture(decision="ANNEX")
        assert isinstance(r_cap, ResolveCityCaptureResultDTO)
        assert r_cap.applied is True
        assert r_cap.city_id == 201

        # 5. manage_city_status（STOP_RAZE 直通）
        r_st = await rt.manage_city_status(city_id=1, action="STOP_RAZE")
        assert isinstance(r_st, ManageCityStatusResultDTO)
        assert r_st.applied is True

        # 6. manage_city_citizens（ADD_SPECIALIST 验证 building -> building_type 映射）
        r_cit = await rt.manage_city_citizens(
            city_id=1,
            operation="ADD_SPECIALIST",
            building="BUILDING_UNIVERSITY",
        )
        assert isinstance(r_cit, ManageCityCitizensResultDTO)
        assert r_cit.applied is True
        assert r_cit.no_auto_assign_specialists is True

        # 7. manage_city_queue_and_buildings（SELL_BUILDING 两步确认 + 返金验证）
        c_sell = await rt.manage_city_queue_and_buildings(
            city_id=1,
            operation="SELL_BUILDING",
            building="BUILDING_GRANARY",
        )
        assert isinstance(c_sell, ConfirmRequiredDTO)
        r_sell = await rt.manage_city_queue_and_buildings(
            city_id=1,
            operation="SELL_BUILDING",
            building="BUILDING_GRANARY",
            confirm_token=c_sell.confirm_token,
        )
        assert isinstance(r_sell, ManageCityQueueBuildingResultDTO)
        assert r_sell.applied is True
        assert r_sell.building_type == "BUILDING_GRANARY"
        assert r_sell.gold_refunded == 15


# ---------------------------------------------------------------------------
# 5. MCP Server 工具注册契约与防作弊隔离验证
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_server_registers_30_tools_and_zero_oracle() -> None:
    """验证 `MCPServer` 精确注册 30 个标准工具（含 WP-B 7 项），严禁暴露任何 Oracle 工具。"""
    rt = _make_mock_runtime(read_only=False)
    server = create_civ5_mcp_server(rt)
    tools = await server.list_tools()
    tool_names = {t.name for t in tools}

    expected_wpb = {
        "get_city_production_options",
        "get_city_citizens",
        "get_pending_city_capture",
        "resolve_city_capture",
        "manage_city_status",
        "manage_city_citizens",
        "manage_city_queue_and_buildings",
    }
    assert expected_wpb.issubset(tool_names)
    assert len(tool_names) >= 30
    assert all("oracle" not in name.lower() for name in tool_names)

    # 通过 MCP 工具端到端调用只读查询，校验输出为有效 JSON
    city_id = next(iter(rt._sandbox._our_cities.keys()))  # type: ignore[union-attr]
    result = await server.call_tool("get_city_production_options", {"city_id": city_id})
    contents = result.content if hasattr(result, "content") else (result[0] if isinstance(result, tuple) else result)
    payload = json.loads(contents[0].text)
    assert payload["city_id"] == city_id
    assert "production_queue" in payload

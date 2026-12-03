"""`M2V2-WPE` BNW 世界系统（商路 / 间谍 / 世界议会 / 文化巨作 / 统计胜利）专项测试套件。

覆盖范围：
    1. `schemas/world_systems.py` 与 `schemas/__init__.py` 符号导出与商路产出不二次除 100；
    2. `LivePayloadNormalizer` 全部 9 项 `DEV-05` 空表 `{}` -> `[]`、省略键补齐与不可变性；
    3. `OfflineCiv5Sandbox` 全 9 项状态机、战争迷雾未遇文明脱敏、`end_turn_status` 解阻联动
       以及 `civ5_snapshot_v3` `save/load` 无损往返；
    4. `Civ5BridgeRuntime` 前置参数校验、`--read-only` 拦截、`manage_espionage(STAGE_COUP)`
       两步 `confirm_token`（含预检政变成功率与防重放）；
    5. 真实 SQLite 双进程 `LIVE` 集成（对接 `SimulatedLuaWorkerProcess`，含 AI 回合只读放行）；
    6. `create_civ5_mcp_server` 永久固定 54 项标准 MCP Tools 契约与零 Oracle 暴露红线。
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path
import sys

import pytest

_M2_TESTS_DIR = str(Path(__file__).resolve().parent)
if _M2_TESTS_DIR not in sys.path:
    sys.path.insert(0, _M2_TESTS_DIR)

import civ5_agent_console.schemas as schemas
from civ5_agent_console.mcp_server.config import (
    McpServerConfig,
    resolve_default_mock_snapshot_path,
)
from civ5_agent_console.mcp_server.errors import LuaRpcError
from civ5_agent_console.mcp_server.normalizer import LivePayloadNormalizer
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
from civ5_agent_console.mcp_server.server import create_civ5_mcp_server
from civ5_agent_console.schemas import (
    ConfirmRequiredDTO,
    CultureTourismOverviewDTO,
    EspionageOverviewDTO,
    ManageEspionageResultDTO,
    ManageGreatWorksResultDTO,
    ManageTradeUnitResultDTO,
    ReadOnlyBlockedDTO,
    TradeRoutesOverviewDTO,
    VictoryDemographicsDTO,
    WorldCongressActionResultDTO,
    WorldCongressOverviewDTO,
)

from simulated_lua_worker import SimulatedLuaWorkerProcess


def _make_mock_runtime(*, read_only: bool = False) -> Civ5BridgeRuntime:
    cfg = McpServerConfig(
        runtime_mode="MOCK",
        read_only=read_only,
        mock_snapshot_path=resolve_default_mock_snapshot_path(),
    )
    return Civ5BridgeRuntime(cfg)


def test_wpe_schemas_export_and_trade_yield_no_double_scaling() -> None:
    """校验 WP-E 新增符号完整导出，且商路产出保留 Lua 已除 100 的浮点真值。"""
    expected_symbols = (
        "TradeRoutesOverviewDTO",
        "EspionageOverviewDTO",
        "WorldCongressOverviewDTO",
        "CultureTourismOverviewDTO",
        "VictoryDemographicsDTO",
        "ManageTradeUnitResultDTO",
        "ManageEspionageResultDTO",
        "WorldCongressActionResultDTO",
        "ManageGreatWorksResultDTO",
        "WorldCongressVoteAllocationDTO",
    )
    for sym in expected_symbols:
        assert hasattr(schemas, sym), f"schemas.__init__ 缺少导出符号 {sym}"
        assert sym in schemas.__all__

    dto = TradeRoutesOverviewDTO.model_validate(
        {
            "num_routes_used": 1,
            "num_routes_available": 2,
            "active_routes": [
                {
                    "from_gold_per_turn": 7.5,
                    "to_gold_per_turn": 3.0,
                    "from_science": 2.25,
                }
            ],
        }
    )
    assert dto.active_routes[0].from_gold_per_turn == 7.5
    assert dto.active_routes[0].from_science == 2.25


def test_wpe_normalizer_dev05_empty_tables_and_immutability() -> None:
    """校验 `LivePayloadNormalizer` 全部 9 项 WP-E 方法的 DEV-05 清洗与输入不可变性。"""
    norm = LivePayloadNormalizer()

    raw_trade = {
        "num_routes_used": 0,
        "num_routes_available": 2,
        "active_routes": {},
        "incoming_routes": {},
        "trade_units": {},
        "potential_destinations": {},
        "potential_home_cities": {},
    }
    raw_trade_copy = deepcopy(raw_trade)
    trade_dto = norm.normalize_trade_routes_overview(raw_trade)
    assert trade_dto.active_routes == []
    assert trade_dto.trade_units == []
    assert raw_trade == raw_trade_copy

    esp_dto = norm.normalize_espionage_overview(
        {
            "espionage_enabled": True,
            "spies": {},
            "city_targets": {},
            "intrigue_messages": {},
            "shareable_intrigues": {},
            "pending_steal_techs": {},
        }
    )
    assert esp_dto.spies == [] and esp_dto.pending_steal_techs == []

    wc_dto = norm.normalize_world_congress_overview(
        {
            "league_founded": False,
            "members": {},
            "active_resolutions": {},
            "pending_proposals": {},
            "proposable_enact_resolutions": {},
            "proposable_repeal_resolutions": {},
            "world_projects": {},
        }
    )
    assert wc_dto.league_founded is False and wc_dto.members == []

    cul_dto = norm.normalize_culture_and_tourism_overview(
        {
            "my_tourism": 0,
            "public_opinion_type": "UNKNOWN",
            "influence_matrix": {},
            "my_great_work_slots": {},
            "my_swappable_works": {},
            "global_swappable_works": {},
        }
    )
    assert cul_dto.public_opinion_type == "UNKNOWN"
    assert cul_dto.my_swappable_works.writing_work_index == -1

    vic_dto = norm.normalize_victory_and_demographics(
        {
            "current_turn": 45,
            "max_turns": 500,
            "demographics": {},
            "scores": {},
            "victories": {},
        }
    )
    assert vic_dto.current_turn == 45 and vic_dto.scores == []

    # 4 项写结果保真 applied=False / timed_out=True
    tr_res = norm.normalize_manage_trade_unit_result(
        {"applied": False, "operation": "ESTABLISH_ROUTE", "unit_id": 5001, "timed_out": True}
    )
    assert tr_res.applied is False and tr_res.timed_out is True

    esp_res = norm.normalize_manage_espionage_result(
        {"applied": False, "operation": "STAGE_COUP", "agent_index": 1, "error_reason": "timeout"}
    )
    assert esp_res.applied is False and esp_res.error_reason == "timeout"

    wc_res = norm.normalize_world_congress_action_result(
        {"applied": True, "operation": "VOTE", "remaining_votes_after": 0}
    )
    assert wc_res.applied is True and wc_res.remaining_votes_after == 0

    gw_res = norm.normalize_manage_great_works_result(
        {"applied": True, "operation": "MOVE", "settle_wait_ms": 50}
    )
    assert gw_res.applied is True and gw_res.operation == "MOVE"


def test_wpe_mock_fog_of_war_state_machine_and_snapshot_roundtrip(tmp_path: Path) -> None:
    """校验 MOCK 沙盘战争迷雾脱敏、9 项状态机演进、阻塞解除与快照无损往返。"""

    async def _run() -> None:
        rt = _make_mock_runtime(read_only=False)

        # 1. 商路只读 + 换母城 + 建商路
        tr0 = await rt.get_trade_routes_overview(unit_id=5001)
        assert isinstance(tr0, TradeRoutesOverviewDTO)
        assert tr0.queried_unit_id == 5001
        assert len(tr0.potential_destinations) == 2
        assert tr0.potential_destinations[0].my_gold == 8.4
        assert len(tr0.potential_home_cities) == 1

        new_home_id = tr0.potential_home_cities[0].city_id
        ch_res = await rt.manage_trade_unit(
            unit_id=5001,
            operation="CHANGE_HOME_CITY",
            target_city_id=new_home_id,
        )
        assert isinstance(ch_res, ManageTradeUnitResultDTO) and ch_res.applied is True

        est_res = await rt.manage_trade_unit(
            unit_id=5001,
            operation="ESTABLISH_ROUTE",
            target_x=14,
            target_y=7,
            trade_connection_type="INTERNATIONAL",
        )
        assert isinstance(est_res, ManageTradeUnitResultDTO) and est_res.routes_used_after == 2

        # 2. 世界议会迷雾脱敏 + 提案 + 投票解阻
        wc0 = await rt.get_world_congress_overview()
        assert isinstance(wc0, WorldCongressOverviewDTO)
        unmet_members = [m for m in wc0.members if m.player_id is None]
        assert len(unmet_members) == 1 and unmet_members[0].civ_name == "UNKNOWN"
        assert all("SecretUnmetCiv" not in m.civ_name for m in wc0.members)

        # 清空默认快照前序阻塞（政策/单位移动力），精准验证世界议会与偷科技阻塞联动
        rt._sandbox._policy_options = rt._sandbox._policy_options.model_copy(
            update={"can_adopt_now": False}
        )
        rt._sandbox._our_units.clear()

        # 显式挂起议会提案阻塞并解除
        rt._sandbox._v2_extensions["world_systems"]["pending_blocking"] = (
            "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS"
        )
        assert rt._sandbox.get_end_turn_status().blocking_type_name == "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS"
        prop_res = await rt.execute_world_congress_action(
            operation="PROPOSE_ENACT",
            resolution_type="RESOLUTION_ARTS_FUNDING",
        )
        assert isinstance(prop_res, WorldCongressActionResultDTO) and prop_res.remaining_proposals_after == 0
        assert rt._sandbox.get_end_turn_status().blocking_type_name == "NO_BLOCKING"

        vote_res = await rt.execute_world_congress_action(
            operation="VOTE",
            allocations=[{"direction": "ENACT", "resolution_id": 201, "votes": 4, "choice": -1}],
        )
        assert isinstance(vote_res, WorldCongressActionResultDTO) and vote_res.remaining_votes_after == 0

        # 3. 文化与巨作迷雾脱敏 + MOVE / SET_SWAPPABLE / SWAP
        cul0 = await rt.get_culture_and_tourism_overview()
        assert isinstance(cul0, CultureTourismOverviewDTO)
        assert all(row.civ_name != "SecretUnmetCiv" for row in cul0.influence_matrix)
        assert all(item.owner_civ_name != "SecretUnmetCiv" for item in cul0.global_swappable_works)

        cap_id = cul0.my_great_work_slots[0].city_id
        mv_res = await rt.manage_great_works(
            operation="MOVE",
            from_city_id=cap_id,
            from_building="BUILDINGCLASS_GREAT_LIBRARY",
            from_slot=0,
            to_city_id=cap_id,
            to_building="BUILDINGCLASS_GREAT_LIBRARY",
            to_slot=1,
        )
        assert isinstance(mv_res, ManageGreatWorksResultDTO) and mv_res.applied is True

        sw_set = await rt.manage_great_works(
            operation="SET_SWAPPABLE",
            work_class="GREAT_WORK_CLASS_WRITING",
            work_index=10,
        )
        assert isinstance(sw_set, ManageGreatWorksResultDTO) and sw_set.applied is True
        cul1 = await rt.get_culture_and_tourism_overview()
        assert cul1.my_swappable_works.writing_work_index == 10

        sw_do = await rt.manage_great_works(
            operation="SWAP",
            your_work_index=10,
            partner_player_id=1,
            their_work_index=21,
        )
        assert isinstance(sw_do, ManageGreatWorksResultDTO) and sw_do.applied is True

        # 4. F9 统计与五大胜利未遇文明脱敏校验
        vic0 = await rt.get_victory_and_demographics()
        assert isinstance(vic0, VictoryDemographicsDTO)
        assert vic0.demographics.population.best_player_id is None
        assert vic0.demographics.population.best_civ_name == "UNKNOWN"
        assert vic0.scores[0].is_met is False and vic0.scores[0].civ_name == "UNKNOWN"
        assert all(p.civ_name != "SecretUnmetCiv" for p in vic0.victories.science.known_civs_progress)

        # 5. 间谍偷科技解除阻塞 + 快照往返
        rt._sandbox._v2_extensions["world_systems"]["pending_blocking"] = "ENDTURN_BLOCKING_STEAL_TECH"
        steal_res = await rt.manage_espionage(operation="STEAL_TECH", tech="TECH_BANKING")
        assert isinstance(steal_res, ManageEspionageResultDTO) and steal_res.tech_type == "TECH_BANKING"
        assert rt._sandbox.get_end_turn_status().blocking_type_name != "ENDTURN_BLOCKING_STEAL_TECH"

        snap_file = tmp_path / "wpe_roundtrip.json"
        saved = await rt.save_turn_snapshot(str(snap_file))
        assert Path(saved).is_file()

        rt2 = _make_mock_runtime(read_only=False)
        await rt2.load_turn_snapshot(saved)
        tr_loaded = await rt2.get_trade_routes_overview()
        assert tr_loaded.num_routes_used == 2
        wc_loaded = await rt2.get_world_congress_overview()
        assert wc_loaded.my_remaining_votes == 0

    asyncio.run(_run())


def test_wpe_safety_guard_readonly_and_coup_confirm_token() -> None:
    """校验 `--read-only` 拦截、参数前置校验与 `STAGE_COUP` 两步 `confirm_token` 守卫。"""

    async def _run() -> None:
        ro_rt = _make_mock_runtime(read_only=True)
        assert isinstance(
            await ro_rt.manage_trade_unit(unit_id=5001, operation="ESTABLISH_ROUTE", target_x=14, target_y=7),
            ReadOnlyBlockedDTO,
        )
        assert isinstance(
            await ro_rt.manage_espionage(operation="STAGE_COUP", agent_index=1),
            ReadOnlyBlockedDTO,
        )
        assert isinstance(
            await ro_rt.execute_world_congress_action(operation="DIPLO_VOTE", target_player_id=0),
            ReadOnlyBlockedDTO,
        )
        assert isinstance(
            await ro_rt.manage_great_works(operation="SET_SWAPPABLE", work_class="WRITING", work_index=-1),
            ReadOnlyBlockedDTO,
        )

        rt = _make_mock_runtime(read_only=False)
        # 参数非法前置拦截
        with pytest.raises(LuaRpcError) as exc_info:
            await rt.manage_trade_unit(unit_id=5001, operation="ESTABLISH_ROUTE")
        assert exc_info.value.code == "INVALID_PARAMS"

        with pytest.raises(LuaRpcError):
            await rt.manage_great_works(operation="SET_SWAPPABLE", work_class="WRITING", work_index=-2)

        # STAGE_COUP 强制两步 confirm_token + 预检政变成功率
        req = await rt.manage_espionage(operation="STAGE_COUP", agent_index=1)
        assert isinstance(req, ConfirmRequiredDTO)
        assert req.risk_category == "ESPIONAGE_COUP"
        assert req.preview_details.get("coup_chance") == 65
        assert req.preview_details.get("city_name") == "Geneva"

        res = await rt.manage_espionage(
            operation="STAGE_COUP",
            agent_index=1,
            confirm_token=req.confirm_token,
        )
        assert isinstance(res, ManageEspionageResultDTO)
        assert res.applied is True and res.minor_ally_after == 0

        # 令牌单次核销，复调再次拦截
        req_again = await rt.manage_espionage(
            operation="STAGE_COUP",
            agent_index=1,
            confirm_token=req.confirm_token,
        )
        assert isinstance(req_again, ConfirmRequiredDTO)

    asyncio.run(_run())


def test_wpe_live_ipc_integration_and_54_tools_contract(tmp_path: Path) -> None:
    """校验真实 SQLite 双进程 `LIVE` 全部 9 项 IPC 闭环及 MCP 永久固定 54 Tools 零 Oracle 契约。"""

    async def _run() -> None:
        db_path = tmp_path / "Civ5AgentBridge-1.db"
        async with SimulatedLuaWorkerProcess(db_path, auto_advance_delay=0.1) as _worker:
            cfg = McpServerConfig(
                runtime_mode="LIVE",
                live_db_path=db_path,
                read_only=False,
                mock_snapshot_path=resolve_default_mock_snapshot_path(),
            )
            rt = Civ5BridgeRuntime(cfg)
            try:
                # 5 项只读
                tr = await rt.get_trade_routes_overview(unit_id=5001)
                assert tr.queried_unit_id == 5001 and tr.potential_destinations[0].my_gold == 8.4

                esp = await rt.get_espionage_overview()
                assert isinstance(esp, EspionageOverviewDTO) and len(esp.spies) == 2

                wc = await rt.get_world_congress_overview()
                assert wc.league_founded is True and wc.members[1].civ_name == "UNKNOWN"

                cul = await rt.get_culture_and_tourism_overview()
                assert cul.my_tourism == 28 and cul.global_swappable_works == []

                vic = await rt.get_victory_and_demographics()
                assert vic.current_turn == 45 and vic.scores[0].civ_name == "UNKNOWN"

                # 4 项写执行
                r1 = await rt.manage_trade_unit(
                    unit_id=5001, operation="ESTABLISH_ROUTE", target_x=14, target_y=7
                )
                assert isinstance(r1, ManageTradeUnitResultDTO) and r1.routes_used_after == 2

                coup_req = await rt.manage_espionage(operation="STAGE_COUP", agent_index=1)
                assert isinstance(coup_req, ConfirmRequiredDTO)
                assert coup_req.preview_details.get("coup_chance") == 72
                r2 = await rt.manage_espionage(
                    operation="STAGE_COUP",
                    agent_index=1,
                    confirm_token=coup_req.confirm_token,
                )
                assert isinstance(r2, ManageEspionageResultDTO) and r2.minor_ally_after == 0

                r3 = await rt.execute_world_congress_action(operation="VOTE", abstain=True)
                assert isinstance(r3, WorldCongressActionResultDTO) and r3.remaining_votes_after == 0

                r4 = await rt.manage_great_works(
                    operation="SET_SWAPPABLE", work_class="GREAT_WORK_LITERATURE", work_index=10
                )
                assert isinstance(r4, ManageGreatWorksResultDTO) and r4.applied is True

                # MCP Server 54 Tools 永久契约与零 Oracle 暴露校验
                server = create_civ5_mcp_server(rt)
                tools = await server.list_tools()
                tool_names = {t.name for t in tools}
                assert len(tool_names) == 54
                assert "get_oracle_eval_snapshot" not in tool_names
                assert all("oracle" not in name.lower() for name in tool_names)
            finally:
                pass

    asyncio.run(_run())

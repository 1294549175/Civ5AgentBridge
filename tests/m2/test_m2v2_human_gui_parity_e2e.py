# -*- coding: utf-8 -*-
"""`M2V2-FIN` 人类玩家 GUI 信息与操作全量等价性（Human-GUI Parity）逐项 E2E 测试套件。

做什么：
    站在《文明5：美丽新世界（BNW）》人类玩家通过游戏 GUI 获取信息与执行操作的完整视角，
    划分 7 大 GUI 界面分区 + 1 项防作弊隔离红线，通过真实 MCP `stdio` 子进程客户端
    （`mcp.client.stdio.stdio_client` + `ClientSession`）在 `MOCK` 与模拟 `LIVE`
    （`SimulatedLuaWorkerProcess` 双进程真实 SQLite IPC）下逐项调用并强类型校验全部
    **54 个标准 MCP Tools**，确保人类玩家能看到的一切信息与能点击的一切操作均可经由
    MCP 接口 100% 等价完成，且超人类 Oracle 通道被永久物理隔离于独立 CLI。

覆盖范围：
    1. 清单完备性自检：7 大 GUI 界面分区工具并集 == 全部 54 个标准 MCP Tools 且零 Oracle 暴露；
    2. `MOCK` 模式下经真实 MCP `stdio` 协议逐项执行 UI-1 ~ UI-7（覆盖 53/53 非切换工具 + 8 类高危确认）；
    3. 模拟 `LIVE` 双进程 SQLite IPC 下经真实 MCP `stdio` 协议逐项执行 UI-1 ~ UI-7
       （覆盖 54/54 全部工具，含快照热切回 LIVE 与 AI 主动外交弹窗自动唤醒应答闭环）；
    4. 防作弊隔离核验：`civ5-mcp oracle-snapshot` 在 M1 闭锁态与放行态均强制追加持久化审计日志。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
import pytest

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from simulated_lua_worker import SimulatedLuaWorkerProcess  # noqa: E402

from civ5_agent_console.mcp_server.cli import EXIT_OK, EXIT_RUNTIME_ERROR
from civ5_agent_console.schemas import (
    ActionExecutionResultDTO,
    AdoptPolicyResultDTO,
    BridgeStatusDTO,
    ChooseArchaeologyResultDTO,
    ChooseGreatPersonResultDTO,
    ChooseIdeologyResultDTO,
    CityAttackResultDTO,
    CityCitizensDTO,
    CityDetailDTO,
    CityProductionOptionsDTO,
    CityStateActionResultDTO,
    CityStatesOverviewDTO,
    ConfirmRequiredDTO,
    CultureTourismOverviewDTO,
    DiplomacyActionResultDTO,
    DiplomacyOverviewDTO,
    EmpireIntelDTO,
    EndTurnResultDTO,
    EspionageOverviewDTO,
    ExploredMapDTO,
    FoundOrEnhanceReligionResultDTO,
    FoundPantheonResultDTO,
    GameMetadataDTO,
    IdeologyAndSpecialChoicesDTO,
    LoadSnapshotResultDTO,
    ManageCityCitizensResultDTO,
    ManageCityQueueBuildingResultDTO,
    ManageCityStatusResultDTO,
    ManageEspionageResultDTO,
    ManageGreatWorksResultDTO,
    ManageTradeUnitResultDTO,
    NextTurnSyncResultDTO,
    NotificationsDTO,
    OracleAuditRecordDTO,
    PendingCityCaptureDTO,
    PendingDiploPromptDTO,
    PreviewUnitPathResultDTO,
    ProgressionOptionsDTO,
    PromoteUnitResultDTO,
    ProposeDealResultDTO,
    PurchaseItemResultDTO,
    ReligionOverviewDTO,
    ResolveCityCaptureResultDTO,
    RespondDiploPromptResultDTO,
    SetFaithPurchasePrefResultDTO,
    SetProductionResultDTO,
    SetResearchResultDTO,
    SwitchModeResultDTO,
    TechTreeDTO,
    TradeRoutesOverviewDTO,
    TurnOverviewDTO,
    UnitMissionResultDTO,
    UnitTacticalContextDTO,
    VictoryDemographicsDTO,
    WorldCongressActionResultDTO,
    WorldCongressOverviewDTO,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
DEFAULT_SNAPSHOT = REPO_ROOT / "data" / "snapshots" / "default_turn45_ambush.json"

# 按《文明5：BNW》人类玩家 GUI 7 大界面分区归类全部 54 个标准 MCP Tools
HUMAN_GUI_PARITY_ZONES: dict[str, tuple[str, ...]] = {
    "UI-1_主地图顶栏与全局面板": (
        "get_turn_overview",
        "get_empire_intel",
        "get_game_metadata",
        "get_explored_map",
        "get_notifications",
        "get_tech_tree",
        "get_bridge_status",
    ),
    "UI-2_单位选中与战术面板": (
        "get_unit_context_and_candidates",
        "preview_unit_path",
        "execute_unit_step",
        "promote_unit",
        "execute_unit_mission",
    ),
    "UI-3_城市界面与攻城占领弹窗": (
        "get_city_detail",
        "get_city_production_options",
        "get_city_citizens",
        "get_pending_city_capture",
        "set_city_production",
        "purchase_city_asset",
        "execute_city_attack",
        "manage_city_citizens",
        "manage_city_queue_and_buildings",
        "resolve_city_capture",
        "manage_city_status",
    ),
    "UI-4_科研政策宗教意识形态与特殊抉择": (
        "get_progression_options",
        "set_research_tech",
        "adopt_policy",
        "get_religion_overview",
        "get_ideology_and_special_choices",
        "found_pantheon",
        "found_or_enhance_religion",
        "set_faith_purchase_preference",
        "choose_ideology",
        "choose_free_great_person",
        "choose_archaeology_action",
    ),
    "UI-5_外交面板双边交易城邦与AI弹窗": (
        "get_diplomacy_overview",
        "get_pending_diplo_prompt",
        "get_city_states_overview",
        "propose_or_execute_deal",
        "execute_diplomacy_action",
        "respond_to_diplo_prompt",
        "execute_city_state_action",
    ),
    "UI-6_BNW世界系统与F9胜利统计": (
        "get_trade_routes_overview",
        "get_espionage_overview",
        "get_world_congress_overview",
        "get_culture_and_tourism_overview",
        "get_victory_and_demographics",
        "manage_trade_unit",
        "manage_espionage",
        "execute_world_congress_action",
        "manage_great_works",
    ),
    "UI-7_回合推进快照与双模热切": (
        "save_turn_snapshot",
        "load_turn_snapshot",
        "switch_to_live",
        "end_turn",
        "wait_for_next_turn",
    ),
}

ALL_54_EXPECTED_TOOLS: frozenset[str] = frozenset(
    tool_name for tools in HUMAN_GUI_PARITY_ZONES.values() for tool_name in tools
)


def _subprocess_env() -> dict[str, str]:
    """构造带 `PYTHONPATH` 与 UTF-8 IO 编码的子进程环境变量。"""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    src_str = str(SRC_ROOT)
    env["PYTHONPATH"] = f"{src_str}{os.pathsep}{existing}" if existing else src_str
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_oracle_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    """将含子命令的参数列表交给独立进程，隔离生产 CLI 对全局日志级别和输出流的修改。

    返回退出码及 UTF-8 标准输出和错误输出，供调用方核对成功与拒绝场景。
    超时或输出含日志故障、异常堆栈时直接令测试失败，保留现场诊断。
    """
    command = [sys.executable, "-m", "civ5_agent_console.mcp_server", *args]
    try:
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            env=_subprocess_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            check=False,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(
            f"Oracle CLI 超时（{exc.timeout} 秒），命令 {exc.cmd!r}\n"
            f"stdout={exc.stdout!r}\nstderr={exc.stderr!r}"
        )

    for stream in (result.stdout, result.stderr):
        for marker in ("Logging error", "I/O operation on closed file", "Traceback"):
            assert marker not in stream, result
    return result


def _extract_text(result: Any) -> str:
    """从 MCP `CallToolResult` 提取首段文本内容。"""
    assert result.content, f"期望非空 content，实际收到 {result!r}"
    text = getattr(result.content[0], "text", None)
    assert isinstance(text, str), f"期望 TextContent.text 为 str，实际收到 {result.content[0]!r}"
    return text


async def _call_json(
    session: ClientSession,
    called_tools: set[str],
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """经 MCP 协议调用返回 JSON 对象的工具，记录覆盖集合并断言无协议级报错。"""
    result = await session.call_tool(tool_name, arguments or {})
    text = _extract_text(result)
    assert not result.is_error, f"工具 {tool_name} 返回协议错误 isError=True: {text}"
    data = json.loads(text)
    assert isinstance(data, dict), f"工具 {tool_name} 期望返回 JSON 对象，实际 {type(data).__name__}"
    called_tools.add(tool_name)
    return data


async def _call_json_or_rule_reject(
    session: ClientSession,
    called_tools: set[str],
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """调用工具：若局面满足前置条件则返回 JSON 对象；若游戏规则拒绝（无挂起态）则校验结构化 `LUA_RPC_ERROR`。"""
    result = await session.call_tool(tool_name, arguments or {})
    text = _extract_text(result)
    called_tools.add(tool_name)
    if result.is_error:
        payload = json.loads(text)
        assert payload.get("code") == "LUA_RPC_ERROR", f"{tool_name} 非预期错误码: {text}"
        assert "Traceback" not in payload.get("message", "")
        return None
    data = json.loads(text)
    assert isinstance(data, dict)
    return data


async def _call_str(
    session: ClientSession,
    called_tools: set[str],
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> str:
    """经 MCP 协议调用返回纯字符串的工具（如 `save_turn_snapshot`）并记录覆盖集合。"""
    result = await session.call_tool(tool_name, arguments or {})
    text = _extract_text(result)
    assert not result.is_error, f"工具 {tool_name} 返回协议错误 isError=True: {text}"
    assert text.strip(), f"工具 {tool_name} 返回空字符串"
    called_tools.add(tool_name)
    return text


async def _call_two_step_confirm(
    session: ClientSession,
    called_tools: set[str],
    tool_name: str,
    arguments: dict[str, Any],
    *,
    expected_risk: str,
) -> dict[str, Any]:
    """验证高危写工具首次签发 `ConfirmRequiredDTO`，带令牌复调后成功执行。"""
    first = ConfirmRequiredDTO.model_validate(
        await _call_json(session, called_tools, tool_name, arguments)
    )
    assert first.requires_confirmation is True
    assert first.risk_category == expected_risk
    assert first.confirm_token
    return await _call_json(
        session,
        called_tools,
        tool_name,
        {**arguments, "confirm_token": first.confirm_token},
    )


def test_human_gui_parity_manifest_covers_exact_54_tools_and_zero_oracle() -> None:
    """自检 7 大人类 GUI 界面分区清单精确覆盖全部 55 个标准 MCP Tools，无重复且无 Oracle。"""
    flat = [name for group in HUMAN_GUI_PARITY_ZONES.values() for name in group]
    assert len(flat) == 55, f"清单工具总数应为 55，实际 {len(flat)}"
    assert len(set(flat)) == 55, "清单存在重复工具名"
    assert not any("oracle" in name.lower() for name in flat)


@pytest.mark.asyncio
async def test_human_gui_parity_all_tools_in_mock_stdio(tmp_path: Path) -> None:
    """MOCK 模式下经真实 MCP `stdio` 客户端逐项执行 UI-1 ~ UI-7 全部人类等价功能（53/53）。"""
    snapshots_dir = tmp_path / "snapshots"
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "civ5_agent_console.mcp_server",
            "serve",
            "--mock-snapshot",
            str(DEFAULT_SNAPSHOT),
            "--snapshots-dir",
            str(snapshots_dir),
            "--transport",
            "stdio",
            "--log-level",
            "WARNING",
        ],
        env=_subprocess_env(),
        cwd=str(REPO_ROOT),
    )
    called: set[str] = set()

    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            listed = await session.list_tools()
            listed_names = {t.name for t in listed.tools}
            assert listed_names == ALL_54_EXPECTED_TOOLS
            assert "get_oracle_eval_snapshot" not in listed_names

            # ---------- UI-1：主地图、顶栏与全局面板 ----------
            status = BridgeStatusDTO.model_validate(
                await _call_json(session, called, "get_bridge_status", {"include_end_turn_status": True})
            )
            assert status.runtime_mode == "MOCK" and status.connected is True

            overview = TurnOverviewDTO.model_validate(
                await _call_json(session, called, "get_turn_overview")
            )
            assert overview.our_cities and overview.our_units
            first_city_id = overview.our_cities[0].city_id
            first_unit_id = overview.our_units[0].unit_id

            intel = EmpireIntelDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "get_empire_intel",
                    {"scope": "ALL", "include_details": True},
                )
            )
            assert intel.economy is not None and intel.economy.gold_breakdown is not None
            assert intel.economy.resource_details is not None
            assert intel.visibility is not None

            meta = GameMetadataDTO.model_validate(
                await _call_json(session, called, "get_game_metadata")
            )
            assert meta.map_width > 0 and meta.map_height > 0

            explored = ExploredMapDTO.model_validate(
                await _call_json(session, called, "get_explored_map", {"page": 1, "page_size": 50})
            )
            assert explored.revealed_total >= 0

            notifs = NotificationsDTO.model_validate(
                await _call_json(session, called, "get_notifications")
            )
            assert notifs.count == len(notifs.notifications)

            tech_tree = TechTreeDTO.model_validate(
                await _call_json(session, called, "get_tech_tree")
            )
            assert tech_tree.total_count > 0

            # ---------- UI-2：单位选中与战术面板 ----------
            u_ctx = UnitTacticalContextDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "get_unit_context_and_candidates",
                    {"unit_id": first_unit_id, "radius": 3},
                )
            )
            assert u_ctx.unit.unit_id == first_unit_id

            step_res = ActionExecutionResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "execute_unit_step",
                    {
                        "unit_id": first_unit_id,
                        "action_type": "SKIP_TURN",
                        "target_x": u_ctx.unit.x,
                        "target_y": u_ctx.unit.y,
                    },
                )
            )
            assert step_res.executed is True

            # 晋升查询与执行（动态找可晋升单位或确认接口调用链路）
            prog_u = ProgressionOptionsDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "get_progression_options",
                    {"scope": "UNIT_PROMOTIONS", "unit_id": first_unit_id},
                )
            )
            assert prog_u.unit_promotions is not None
            promo_uid = first_unit_id
            promo_type = "PROMOTION_SHOCK_1"
            for u in overview.our_units:
                pu = ProgressionOptionsDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "get_progression_options",
                        {"scope": "UNIT_PROMOTIONS", "unit_id": u.unit_id},
                    )
                )
                if pu.unit_promotions and pu.unit_promotions.available_promotions:
                    promo_uid = u.unit_id
                    promo_type = pu.unit_promotions.available_promotions[0].promotion_type
                    break
            promo_res = PromoteUnitResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "promote_unit",
                    {"unit_id": promo_uid, "promotion": promo_type},
                )
            )
            assert promo_res.unit_id == promo_uid

            # 非高危单位任务（使用仍有移动力的单位执行 ALERT）+ 高危单位任务（DELETE 两步确认）
            mission_uid = (
                overview.our_units[1].unit_id
                if len(overview.our_units) > 1
                else first_unit_id
            )
            mission_alert = UnitMissionResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "execute_unit_mission",
                    {"unit_id": mission_uid, "mission_category": "ALERT"},
                )
            )
            assert mission_alert.executed is True
            confirm_del = ConfirmRequiredDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "execute_unit_mission",
                    {"unit_id": first_unit_id, "mission_category": "DELETE"},
                )
            )
            assert confirm_del.risk_category == "UNIT_MISSION_HIGH_RISK"

            path_preview = PreviewUnitPathResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "preview_unit_path",
                    {
                        "unit_id": first_unit_id,
                        "targets": [{"target_x": u_ctx.unit.x, "target_y": u_ctx.unit.y, "label": "self"}],
                    },
                )
            )
            assert path_preview.unit_id == first_unit_id
            assert len(path_preview.results) == 1
            assert path_preview.results[0].estimated_turns == 0

            # ---------- UI-3：城市界面与攻城占领弹窗 ----------
            c_detail = CityDetailDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "get_city_detail",
                    {"city_id": first_city_id, "include_purchasable": True},
                )
            )
            assert c_detail.city.city_id == first_city_id

            c_prod = CityProductionOptionsDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "get_city_production_options",
                    {"city_id": first_city_id, "include_unavailable": True},
                )
            )
            assert c_prod.city_id == first_city_id

            c_cit = CityCitizensDTO.model_validate(
                await _call_json(session, called, "get_city_citizens", {"city_id": first_city_id})
            )
            assert c_cit.city_id == first_city_id

            c_cap = PendingCityCaptureDTO.model_validate(
                await _call_json(session, called, "get_pending_city_capture")
            )
            assert isinstance(c_cap.has_pending_capture, bool)

            prod_item = (
                c_prod.producible_buildings[0].building_type
                if c_prod.producible_buildings
                else "BUILDING_MONUMENT"
            )
            set_prod = SetProductionResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "set_city_production",
                    {
                        "city_id": first_city_id,
                        "order_category": "BUILDING",
                        "item": prod_item,
                        "clear_queue": False,
                    },
                )
            )
            assert set_prod.executed is True

            # 购买资产两步确认（选可负担建筑或验证令牌拦截）
            buy_item = (
                c_detail.purchasable_buildings[0].building_type
                if c_detail.purchasable_buildings
                else "BUILDING_GRANARY"
            )
            confirm_buy = ConfirmRequiredDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "purchase_city_asset",
                    {
                        "city_id": first_city_id,
                        "asset_kind": "BUILDING",
                        "item": buy_item,
                        "yield_type": "GOLD",
                    },
                )
            )
            assert confirm_buy.risk_category == "CITY_PURCHASE"

            # 城防炮击（若无射程目标则通过 allow_declare_war=True 验证确认护栏，保证工具走通）
            if c_detail.ranged_attack_targets:
                tgt = c_detail.ranged_attack_targets[0]
                atk_res = CityAttackResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "execute_city_attack",
                        {"city_id": first_city_id, "target_x": tgt.x, "target_y": tgt.y},
                    )
                )
                assert atk_res.city_id == first_city_id
            else:
                c_atk_guard = ConfirmRequiredDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "execute_city_attack",
                        {
                            "city_id": first_city_id,
                            "target_x": c_detail.city.x,
                            "target_y": c_detail.city.y,
                            "allow_declare_war": True,
                        },
                    )
                )
                assert c_atk_guard.risk_category == "DECLARE_WAR"

            cit_res = ManageCityCitizensResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "manage_city_citizens",
                    {
                        "city_id": first_city_id,
                        "operation": "SET_FOCUS",
                        "focus_type": "CITY_AI_FOCUS_TYPE_PRODUCTION",
                    },
                )
            )
            assert cit_res.applied is True

            q_res = ManageCityQueueBuildingResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "manage_city_queue_and_buildings",
                    {"city_id": first_city_id, "operation": "POP_QUEUE_ITEM", "queue_index": 0},
                )
            )
            assert q_res.city_id == first_city_id

            # 攻城处置与城市状态高危确认护栏
            c_raze_cap = ConfirmRequiredDTO.model_validate(
                await _call_json(
                    session, called, "resolve_city_capture", {"decision": "RAZE"}
                )
            )
            assert c_raze_cap.risk_category == "CITY_DESTRUCTIVE"

            c_raze_st = ConfirmRequiredDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "manage_city_status",
                    {"city_id": first_city_id, "action": "START_RAZE"},
                )
            )
            assert c_raze_st.risk_category == "CITY_DESTRUCTIVE"

            # ---------- UI-4：科研、政策、宗教、意识形态与特殊抉择 ----------
            prog_all = ProgressionOptionsDTO.model_validate(
                await _call_json(session, called, "get_progression_options", {"scope": "ALL"})
            )
            assert prog_all.research is not None and prog_all.policy is not None
            tech_pick = (
                prog_all.research.available_techs[0].tech_type
                if prog_all.research.available_techs
                else "TECH_WRITING"
            )
            res_tech = SetResearchResultDTO.model_validate(
                await _call_json(session, called, "set_research_tech", {"tech": tech_pick})
            )
            assert res_tech.executed is True

            pol_target = (
                prog_all.policy.adoptable_policies[0].policy_type
                if prog_all.policy.adoptable_policies
                else (
                    prog_all.policy.unlockable_branches[0].branch_type
                    if prog_all.policy.unlockable_branches
                    else "POLICY_LIBERTY"
                )
            )
            pol_cat = (
                "POLICY"
                if prog_all.policy.adoptable_policies
                else ("BRANCH" if prog_all.policy.unlockable_branches else "POLICY")
            )
            res_pol = AdoptPolicyResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "adopt_policy",
                    {"target": pol_target, "target_category": pol_cat},
                )
            )
            assert res_pol.target_type

            rel_ov = ReligionOverviewDTO.model_validate(
                await _call_json(session, called, "get_religion_overview")
            )
            assert rel_ov.faith >= 0

            ideo_ov = IdeologyAndSpecialChoicesDTO.model_validate(
                await _call_json(session, called, "get_ideology_and_special_choices")
            )
            assert ideo_ov.ideology is not None

            pantheon_belief = (
                rel_ov.pending_belief_pools.pantheon_beliefs[0].belief_type
                if rel_ov.pending_belief_pools and rel_ov.pending_belief_pools.pantheon_beliefs
                else "BELIEF_GOD_KING"
            )
            pan_res = FoundPantheonResultDTO.model_validate(
                await _call_json(
                    session, called, "found_pantheon", {"belief": pantheon_belief}
                )
            )
            assert pan_res.applied is True

            rel_type = (
                rel_ov.available_religions[0].religion_type
                if rel_ov.available_religions
                else "RELIGION_TAOISM"
            )
            founder_b = (
                rel_ov.pending_belief_pools.founder_beliefs[0].belief_type
                if rel_ov.pending_belief_pools and rel_ov.pending_belief_pools.founder_beliefs
                else "BELIEF_TITHE"
            )
            follower_b = (
                rel_ov.pending_belief_pools.follower_beliefs[0].belief_type
                if rel_ov.pending_belief_pools and rel_ov.pending_belief_pools.follower_beliefs
                else "BELIEF_PAGODAS"
            )
            rel_act = FoundOrEnhanceReligionResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "found_or_enhance_religion",
                    {
                        "mode": "FOUND",
                        "religion": rel_type,
                        "founder_belief": founder_b,
                        "follower_belief": follower_b,
                    },
                )
            )
            assert rel_act.mode == "FOUND"

            fp_res = SetFaithPurchasePrefResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "set_faith_purchase_preference",
                    {"purchase_type": "SAVE_PROPHET"},
                )
            )
            assert fp_res.applied is True

            # 意识形态革命高危确认拦截
            c_rev = ConfirmRequiredDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "choose_ideology",
                    {"ideology": "POLICY_BRANCH_FREEDOM", "is_revolution": True},
                )
            )
            assert c_rev.risk_category == "IDEOLOGY_REVOLUTION"

            gp_raw = await _call_json_or_rule_reject(
                session,
                called,
                "choose_free_great_person",
                {"unit_type": "UNIT_SCIENTIST", "source_kind": "FREE"},
            )
            if gp_raw is not None:
                ChooseGreatPersonResultDTO.model_validate(gp_raw)

            arch_raw = await _call_json_or_rule_reject(
                session, called, "choose_archaeology_action", {"choice": 1}
            )
            if arch_raw is not None:
                ChooseArchaeologyResultDTO.model_validate(arch_raw)

            # ---------- UI-5：外交面板、双边交易、城邦与 AI 弹窗 ----------
            diplo_ov = DiplomacyOverviewDTO.model_validate(
                await _call_json(session, called, "get_diplomacy_overview")
            )
            target_major = diplo_ov.major_civs[0].player_id if diplo_ov.major_civs else 1

            prompt_ov = PendingDiploPromptDTO.model_validate(
                await _call_json(session, called, "get_pending_diplo_prompt")
            )
            assert isinstance(prompt_ov.has_pending_prompt, bool)

            cs_ov = CityStatesOverviewDTO.model_validate(
                await _call_json(session, called, "get_city_states_overview")
            )
            target_minor = cs_ov.city_states[0].player_id if cs_ov.city_states else 22

            deal_eval = ProposeDealResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "propose_or_execute_deal",
                    {
                        "target_player_id": target_major,
                        "deal_spec": {"from_us": [{"type": "GOLD", "amount": 50}]},
                        "evaluate_only": True,
                    },
                )
            )
            assert deal_eval.evaluate_only is True

            diplo_act = DiplomacyActionResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "execute_diplomacy_action",
                    {"target_player_id": target_major, "action_type": "MAKE_DOF"},
                )
            )
            assert diplo_act.action_type == "MAKE_DOF"

            prompt_raw = await _call_json_or_rule_reject(
                session, called, "respond_to_diplo_prompt", {"response_action": "LEAVE"}
            )
            if prompt_raw is not None:
                RespondDiploPromptResultDTO.model_validate(prompt_raw)

            cs_act = CityStateActionResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "execute_city_state_action",
                    {"minor_player_id": target_minor, "action_type": "PLEDGE_PROTECTION"},
                )
            )
            assert cs_act.action_type == "PLEDGE_PROTECTION"

            # ---------- UI-6：BNW 世界系统与 F9 统计 ----------
            tr_ov = TradeRoutesOverviewDTO.model_validate(
                await _call_json(session, called, "get_trade_routes_overview")
            )
            tr_uid = tr_ov.trade_units[0].unit_id if tr_ov.trade_units else first_unit_id
            tr_raw = await _call_json_or_rule_reject(
                session,
                called,
                "manage_trade_unit",
                {
                    "unit_id": tr_uid,
                    "operation": "CHANGE_HOME_CITY",
                    "target_city_id": first_city_id,
                },
            )
            if tr_raw is not None:
                ManageTradeUnitResultDTO.model_validate(tr_raw)

            esp_ov = EspionageOverviewDTO.model_validate(
                await _call_json(session, called, "get_espionage_overview")
            )
            assert isinstance(esp_ov.spies, list)
            c_coup = ConfirmRequiredDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "manage_espionage",
                    {"operation": "STAGE_COUP", "agent_index": 0},
                )
            )
            assert c_coup.risk_category == "ESPIONAGE_COUP"

            wc_ov = WorldCongressOverviewDTO.model_validate(
                await _call_json(session, called, "get_world_congress_overview")
            )
            assert isinstance(wc_ov.league_founded, bool)
            wc_raw = await _call_json_or_rule_reject(
                session,
                called,
                "execute_world_congress_action",
                {"operation": "PROPOSE_ENACT", "resolution_type": "RESOLUTION_WORLD_FAIR"},
            )
            if wc_raw is not None:
                WorldCongressActionResultDTO.model_validate(wc_raw)

            cul_ov = CultureTourismOverviewDTO.model_validate(
                await _call_json(session, called, "get_culture_and_tourism_overview")
            )
            assert cul_ov.my_tourism >= 0
            gw_raw = await _call_json_or_rule_reject(
                session,
                called,
                "manage_great_works",
                {
                    "operation": "SET_SWAPPABLE",
                    "work_index": 0,
                    "work_class": "GREAT_WORK_ART",
                },
            )
            if gw_raw is not None:
                ManageGreatWorksResultDTO.model_validate(gw_raw)

            vic_ov = VictoryDemographicsDTO.model_validate(
                await _call_json(session, called, "get_victory_and_demographics")
            )
            assert vic_ov.demographics is not None

            # ---------- UI-7：快照录制加载与回合推进 ----------
            saved_path = await _call_str(
                session, called, "save_turn_snapshot", {"tag": "gui_parity_mock"}
            )
            assert Path(saved_path).is_file()

            loaded = LoadSnapshotResultDTO.model_validate(
                await _call_json(
                    session, called, "load_turn_snapshot", {"snapshot_path": saved_path}
                )
            )
            assert loaded.loaded is True and loaded.runtime_mode == "MOCK"

            # 补回北京生产项目以解除 POP_QUEUE_ITEM 造成的 ENDTURN_BLOCKING_PRODUCTION 阻塞
            await _call_json(
                session,
                called,
                "set_city_production",
                {
                    "city_id": first_city_id,
                    "order_category": "BUILDING",
                    "item": prod_item,
                    "clear_queue": True,
                },
            )

            end_raw = await _call_two_step_confirm(
                session,
                called,
                "end_turn",
                {"auto_skip_ready_units": True},
                expected_risk="END_TURN",
            )
            end_res = EndTurnResultDTO.model_validate(end_raw)
            assert end_res.turn_ended is True

            sync_res = NextTurnSyncResultDTO.model_validate(
                await _call_json(
                    session,
                    called,
                    "wait_for_next_turn",
                    {"timeout_sec": 5.0, "interrupt_on_diplo_prompt": True},
                )
            )
            assert sync_res.synced is True

    # 除纯 LIVE 切换工具 switch_to_live 外，全部 53/53 工具均须通过真实 MCP 协议调用验真
    expected_mock_tools = ALL_54_EXPECTED_TOOLS - {"switch_to_live"}
    assert called == expected_mock_tools, (
        f"MOCK 人类 GUI 等价覆盖缺失: {sorted(expected_mock_tools - called)}"
    )


@pytest.mark.asyncio
async def test_human_gui_parity_all_54_tools_in_simulated_live_stdio(tmp_path: Path) -> None:
    """模拟 LIVE 双进程真实 SQLite IPC 下，经 MCP `stdio` 逐项走通全部 54/54 工具与 AI 弹窗唤醒闭环。"""
    db_path = tmp_path / "Civ5AgentBridge-1.db"
    snapshots_dir = tmp_path / "snapshots"
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    called: set[str] = set()

    with SimulatedLuaWorkerProcess(
        db_path,
        poll_interval=0.01,
        auto_advance_delay=0.12,
        diplo_prompt_on_ai_turn=True,
        full_v1_dto=True,
    ):
        server_params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "civ5_agent_console.mcp_server",
                "serve",
                "--live-db",
                str(db_path),
                "--snapshots-dir",
                str(snapshots_dir),
                "--rpc-timeout",
                "6.0",
                "--transport",
                "stdio",
                "--log-level",
                "WARNING",
            ],
            env={**_subprocess_env(), "CIV5_MCP_DIPLO_PROMPT_POLL_INTERVAL_SEC": "0.1"},
            cwd=str(REPO_ROOT),
        )

        async with stdio_client(server_params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                listed = await session.list_tools()
                assert {t.name for t in listed.tools} == ALL_54_EXPECTED_TOOLS

                # ---------- UI-1：主地图、顶栏与全局面板 ----------
                st = BridgeStatusDTO.model_validate(
                    await _call_json(
                        session, called, "get_bridge_status", {"include_end_turn_status": True}
                    )
                )
                assert st.runtime_mode == "LIVE" and st.connected is True
                before_seq = st.turn_overview_auto_seq

                ov = TurnOverviewDTO.model_validate(
                    await _call_json(session, called, "get_turn_overview")
                )
                cid = ov.our_cities[0].city_id
                uid = ov.our_units[0].unit_id

                intel = EmpireIntelDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "get_empire_intel",
                        {"scope": "ALL", "include_details": True},
                    )
                )
                assert intel.economy is not None and intel.economy.gold_breakdown is not None
                GameMetadataDTO.model_validate(
                    await _call_json(session, called, "get_game_metadata")
                )
                ExploredMapDTO.model_validate(
                    await _call_json(session, called, "get_explored_map", {"page": 1, "page_size": 50})
                )
                NotificationsDTO.model_validate(
                    await _call_json(session, called, "get_notifications")
                )
                TechTreeDTO.model_validate(await _call_json(session, called, "get_tech_tree"))

                # ---------- UI-2：单位选中与战术面板 ----------
                uctx = UnitTacticalContextDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "get_unit_context_and_candidates",
                        {"unit_id": uid, "radius": 3},
                    )
                )
                live_path = PreviewUnitPathResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "preview_unit_path",
                        {
                            "unit_id": uid,
                            "targets": [{"target_x": uctx.unit.x, "target_y": uctx.unit.y, "label": "origin"}],
                        },
                    )
                )
                assert live_path.unit_id == uid and len(live_path.results) == 1
                ActionExecutionResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "execute_unit_step",
                        {
                            "unit_id": uid,
                            "action_type": "FORTIFY",
                            "target_x": uctx.unit.x,
                            "target_y": uctx.unit.y,
                        },
                    )
                )
                PromoteUnitResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "promote_unit",
                        {"unit_id": uid, "promotion": "PROMOTION_SHOCK_1"},
                    )
                )
                UnitMissionResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "execute_unit_mission",
                        {"unit_id": uid, "mission_category": "SLEEP"},
                    )
                )

                # ---------- UI-3：城市界面与攻城占领弹窗 ----------
                cd = CityDetailDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "get_city_detail",
                        {"city_id": cid, "include_purchasable": True},
                    )
                )
                CityProductionOptionsDTO.model_validate(
                    await _call_json(session, called, "get_city_production_options", {"city_id": cid})
                )
                CityCitizensDTO.model_validate(
                    await _call_json(session, called, "get_city_citizens", {"city_id": cid})
                )
                PendingCityCaptureDTO.model_validate(
                    await _call_json(session, called, "get_pending_city_capture")
                )
                SetProductionResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "set_city_production",
                        {
                            "city_id": cid,
                            "order_category": "BUILDING",
                            "item": "BUILDING_MONUMENT",
                            "clear_queue": False,
                        },
                    )
                )
                PurchaseItemResultDTO.model_validate(
                    await _call_two_step_confirm(
                        session,
                        called,
                        "purchase_city_asset",
                        {
                            "city_id": cid,
                            "asset_kind": "BUILDING",
                            "item": "BUILDING_WALLS",
                            "yield_type": "GOLD",
                        },
                        expected_risk="CITY_PURCHASE",
                    )
                )
                if cd.ranged_attack_targets:
                    tgt = cd.ranged_attack_targets[0]
                    CityAttackResultDTO.model_validate(
                        await _call_json(
                            session,
                            called,
                            "execute_city_attack",
                            {"city_id": cid, "target_x": tgt.x, "target_y": tgt.y},
                        )
                    )
                else:
                    ConfirmRequiredDTO.model_validate(
                        await _call_json(
                            session,
                            called,
                            "execute_city_attack",
                            {
                                "city_id": cid,
                                "target_x": cd.city.x,
                                "target_y": cd.city.y,
                                "allow_declare_war": True,
                            },
                        )
                    )
                ManageCityCitizensResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "manage_city_citizens",
                        {"city_id": cid, "operation": "RESET_CITIZENS"},
                    )
                )
                ManageCityQueueBuildingResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "manage_city_queue_and_buildings",
                        {"city_id": cid, "operation": "POP_QUEUE_ITEM", "queue_index": 0},
                    )
                )
                ResolveCityCaptureResultDTO.model_validate(
                    await _call_json(session, called, "resolve_city_capture", {"decision": "PUPPET"})
                )
                ManageCityStatusResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "manage_city_status",
                        {"city_id": cid, "action": "STOP_RAZE"},
                    )
                )

                # ---------- UI-4：科研、政策、宗教、意识形态与特殊抉择 ----------
                ProgressionOptionsDTO.model_validate(
                    await _call_json(session, called, "get_progression_options", {"scope": "ALL"})
                )
                SetResearchResultDTO.model_validate(
                    await _call_json(session, called, "set_research_tech", {"tech": "TECH_WRITING"})
                )
                AdoptPolicyResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "adopt_policy",
                        {"target": "POLICY_LIBERTY", "target_category": "POLICY"},
                    )
                )
                ReligionOverviewDTO.model_validate(
                    await _call_json(session, called, "get_religion_overview")
                )
                IdeologyAndSpecialChoicesDTO.model_validate(
                    await _call_json(session, called, "get_ideology_and_special_choices")
                )
                FoundPantheonResultDTO.model_validate(
                    await _call_json(
                        session, called, "found_pantheon", {"belief": "BELIEF_FERTILITY_RITES"}
                    )
                )
                FoundOrEnhanceReligionResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "found_or_enhance_religion",
                        {
                            "mode": "FOUND",
                            "religion": "RELIGION_TAOISM",
                            "founder_belief": "BELIEF_TITHE",
                            "follower_belief": "BELIEF_PAGODAS",
                        },
                    )
                )
                SetFaithPurchasePrefResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "set_faith_purchase_preference",
                        {"purchase_type": "SAVE_PROPHET"},
                    )
                )
                ChooseIdeologyResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "choose_ideology",
                        {"ideology": "POLICY_BRANCH_FREEDOM", "is_revolution": False},
                    )
                )
                ChooseGreatPersonResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "choose_free_great_person",
                        {"unit_type": "UNIT_SCIENTIST", "source_kind": "FREE"},
                    )
                )
                ChooseArchaeologyResultDTO.model_validate(
                    await _call_json(session, called, "choose_archaeology_action", {"choice": 1})
                )

                # ---------- UI-5：外交面板、双边交易、城邦 ----------
                DiplomacyOverviewDTO.model_validate(
                    await _call_json(session, called, "get_diplomacy_overview")
                )
                PendingDiploPromptDTO.model_validate(
                    await _call_json(session, called, "get_pending_diplo_prompt")
                )
                CityStatesOverviewDTO.model_validate(
                    await _call_json(session, called, "get_city_states_overview")
                )
                ProposeDealResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "propose_or_execute_deal",
                        {
                            "target_player_id": 1,
                            "deal_spec": {"from_us": [{"type": "GOLD", "amount": 50}]},
                            "evaluate_only": True,
                        },
                    )
                )
                DiplomacyActionResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "execute_diplomacy_action",
                        {"target_player_id": 1, "action_type": "MAKE_DOF"},
                    )
                )
                CityStateActionResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "execute_city_state_action",
                        {"minor_player_id": 22, "action_type": "PLEDGE_PROTECTION"},
                    )
                )

                # ---------- UI-6：BNW 世界系统与 F9 统计 ----------
                TradeRoutesOverviewDTO.model_validate(
                    await _call_json(session, called, "get_trade_routes_overview")
                )
                ManageTradeUnitResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "manage_trade_unit",
                        {"unit_id": uid, "operation": "CHANGE_HOME_CITY", "target_city_id": cid},
                    )
                )
                EspionageOverviewDTO.model_validate(
                    await _call_json(session, called, "get_espionage_overview")
                )
                ManageEspionageResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "manage_espionage",
                        {"operation": "MOVE_SPY", "agent_index": 0, "target_x": 10, "target_y": 8},
                    )
                )
                WorldCongressOverviewDTO.model_validate(
                    await _call_json(session, called, "get_world_congress_overview")
                )
                WorldCongressActionResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "execute_world_congress_action",
                        {"operation": "PROPOSE_ENACT", "resolution_type": "RESOLUTION_WORLD_FAIR"},
                    )
                )
                CultureTourismOverviewDTO.model_validate(
                    await _call_json(session, called, "get_culture_and_tourism_overview")
                )
                ManageGreatWorksResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "manage_great_works",
                        {
                            "operation": "SET_SWAPPABLE",
                            "work_index": 0,
                            "work_class": "GREAT_WORK_ART",
                        },
                    )
                )
                VictoryDemographicsDTO.model_validate(
                    await _call_json(session, called, "get_victory_and_demographics")
                )

                # ---------- UI-7：快照热切 + AI 主动外交弹窗唤醒闭环 ----------
                snap_file = await _call_str(
                    session, called, "save_turn_snapshot", {"tag": "gui_parity_live"}
                )
                LoadSnapshotResultDTO.model_validate(
                    await _call_json(
                        session, called, "load_turn_snapshot", {"snapshot_path": snap_file}
                    )
                )
                switched = SwitchModeResultDTO.model_validate(
                    await _call_json(
                        session, called, "switch_to_live", {"live_db_path": str(db_path)}
                    )
                )
                assert switched.switched is True and switched.runtime_mode == "LIVE"

                end_res = EndTurnResultDTO.model_validate(
                    await _call_two_step_confirm(
                        session,
                        called,
                        "end_turn",
                        {"auto_skip_ready_units": True},
                        expected_risk="END_TURN",
                    )
                )
                assert end_res.status == "WAITING_NEXT_TURN"

                # 等待下一回合：AI 回合主动外交弹窗触发即时唤醒
                woke = NextTurnSyncResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "wait_for_next_turn",
                        {
                            "timeout_sec": 5.0,
                            "after_turn_seq": before_seq,
                            "interrupt_on_diplo_prompt": True,
                        },
                    )
                )
                assert woke.synced is False and woke.interrupted_by_diplo_prompt is True
                assert woke.pending_diplo_prompt is not None
                assert woke.pending_diplo_prompt.has_pending_prompt is True

                # AI 回合特批放行 respond_to_diplo_prompt 应答弹窗
                resp_res = RespondDiploPromptResultDTO.model_validate(
                    await _call_json(
                        session, called, "respond_to_diplo_prompt", {"response_action": "REJECT_DEAL"}
                    )
                )
                assert resp_res.applied is True

                # 继续等待回合推进完成
                synced = NextTurnSyncResultDTO.model_validate(
                    await _call_json(
                        session,
                        called,
                        "wait_for_next_turn",
                        {
                            "timeout_sec": 5.0,
                            "after_turn_seq": woke.turn_seq,
                            "interrupt_on_diplo_prompt": True,
                        },
                    )
                )
                assert synced.synced is True and synced.overview is not None
                assert synced.overview.turn_number == ov.turn_number + 1

    # 全部 54/54 标准 MCP Tools 在真实双进程 SQLite IPC 下达成 100% 覆盖
    assert called == ALL_54_EXPECTED_TOOLS, (
        f"LIVE 双进程人类 GUI 等价覆盖缺失: {sorted(ALL_54_EXPECTED_TOOLS - called)}"
    )


def test_human_gui_parity_anti_cheat_oracle_cli_audit_both_states(tmp_path: Path) -> None:
    """防作弊边界核验：`civ5-mcp oracle-snapshot` 在 M1 默认闭锁态与放行态均强制审计留痕。"""
    audit_log = tmp_path / "oracle_audit.jsonl"

    # 1. 默认闭锁态（生产默认）
    db_closed = tmp_path / "closed.db"
    with SimulatedLuaWorkerProcess(db_closed, poll_interval=0.01, enable_oracle_channel=False):
        closed_result = _run_oracle_cli(
            [
                "oracle-snapshot",
                "--live-db",
                str(db_closed),
                "--audit-log",
                str(audit_log),
                "--json",
            ]
        )
        assert closed_result.returncode == EXIT_RUNTIME_ERROR
        assert json.loads(closed_result.stdout)["ok"] is False

    # 2. 放行态（独立评判环境）
    db_open = tmp_path / "open.db"
    out_file = tmp_path / "oracle_out.json"
    with SimulatedLuaWorkerProcess(db_open, poll_interval=0.01, enable_oracle_channel=True):
        open_result = _run_oracle_cli(
            [
                "oracle-snapshot",
                "--live-db",
                str(db_open),
                "--audit-log",
                str(audit_log),
                "--output",
                str(out_file),
                "--json",
            ]
        )
        assert open_result.returncode == EXIT_OK
        assert json.loads(open_result.stdout)["ok"] is True
        assert out_file.is_file()

    records = [
        OracleAuditRecordDTO.model_validate_json(line)
        for line in audit_log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(records) == 2
    assert records[0].outcome == "DISABLED_BY_M1"
    assert records[1].outcome == "OK"

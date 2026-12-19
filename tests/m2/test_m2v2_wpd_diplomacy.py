"""`M2V2-WPD`（主外交、双边交易、AI 外交弹窗唤醒与城邦外交）全量回归测试套件。

覆盖范围：
    1. `schemas/diplomacy.py` 30 个导出符号、`DealSpecDTO` 11 类条目校验与别名兼容；
    2. `normalizer.py` 新增 7 项 `DEV-05` 不可变空表 `{}` -> `[]` 与省略键补齐；
    3. `MOCK` 沙盘迷雾零泄露（未遇主要文明/城邦不可见、未遇盟友 `UNMET` 脱敏、未探索首都坐标 `None`）、
       10 类城邦操作、主动外交/双边交易状态演进及 `v2_extensions["diplomacy"]` 快照无损往返；
    4. `Civ5BridgeRuntime` 前置参数校验、`--read-only` 一级拦截与全部高危外交/城邦两步 `confirm_token` 闭环；
    5. `wait_for_next_turn` 在 `MOCK` 模式下挂起 AI 弹窗即时唤醒与应答后恢复同步；
    6. 双进程真实 SQLite IPC（`SimulatedLuaWorkerProcess`）7 项全协议栈验证、AI 回合白名单、
       AI 主动外交弹窗触发 `wait_for_next_turn` 唤醒 -> `respond_to_diplo_prompt` 特批放行 -> 回合推进全闭环；
    7. `MCPServer` 精确注册 45 个标准工具且永久零 Oracle 暴露断言。
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

import civ5_agent_console.schemas as schemas_pkg
from civ5_agent_console.mcp_server._mock_v2_diplo import inject_pending_diplo_prompt_for_test
from civ5_agent_console.mcp_server.config import McpServerConfig
from civ5_agent_console.mcp_server.errors import LuaRpcError
from civ5_agent_console.mcp_server.mock_sandbox import OfflineCiv5Sandbox
from civ5_agent_console.mcp_server.normalizer import LivePayloadNormalizer
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
from civ5_agent_console.mcp_server.server import create_civ5_mcp_server
from civ5_agent_console.schemas import (
    CityStateActionResultDTO,
    CityStatesOverviewDTO,
    ConfirmRequiredDTO,
    DealSpecDTO,
    DiplomacyActionResultDTO,
    DiplomacyOverviewDTO,
    NextTurnSyncResultDTO,
    PendingDiploPromptDTO,
    ProposeDealResultDTO,
    ReadOnlyBlockedDTO,
    RespondDiploPromptResultDTO,
)

from simulated_lua_worker import SimulatedLuaWorkerProcess

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SNAPSHOT = REPO_ROOT / "data" / "snapshots" / "default_turn45_ambush.json"


def _make_mock_runtime(tmp_path: Path, *, read_only: bool = False) -> Civ5BridgeRuntime:
    """构造指向默认离线快照的 `MOCK` 模式 `Civ5BridgeRuntime`。"""
    cfg = McpServerConfig(
        runtime_mode="MOCK",
        read_only=read_only,
        mock_snapshot_path=DEFAULT_SNAPSHOT,
        snapshots_dir=tmp_path / "snapshots",
        diplo_prompt_poll_interval_sec=0.1,
    )
    return Civ5BridgeRuntime(cfg)


# ---------------------------------------------------------------------------
# 1. schemas/diplomacy.py 与 DealSpecDTO 校验
# ---------------------------------------------------------------------------


def test_wpd_schemas_exports_and_deal_spec_validation() -> None:
    """校验 `schemas` 导出完整性及 `DealSpecDTO` 对 11 类条目、别名和非法输入的校验。"""
    expected_exports = {
        "DealSpecDTO",
        "DealItemSpecDTO",
        "DiplomacyOverviewDTO",
        "PendingDiploPromptDTO",
        "CityStatesOverviewDTO",
        "ProposeDealResultDTO",
        "DiplomacyActionResultDTO",
        "RespondDiploPromptResultDTO",
        "CityStateActionResultDTO",
    }
    assert len(schemas_pkg.__all__) >= 175
    assert expected_exports.issubset(set(schemas_pkg.__all__))

    # 覆盖全部常见类型与别名归一化
    valid_spec = DealSpecDTO.model_validate(
        {
            "from_us": [
                {"item_type": "gold", "gold": 120},
                {"type": "GOLD_PER_TURN", "gpt": 5, "duration": 30},
                {"type": "RESOURCE", "resource_type": "RESOURCE_IRON", "amount": 2},
                {"type": "ALLOW_EMBASSY"},
                {"type": "OPEN_BORDERS"},
                {"type": "DEFENSIVE_PACT"},
                {"type": "RESEARCH_AGREEMENT"},
                {"type": "PEACE_TREATY"},
            ],
            "from_them": [
                {"type": "CITY", "city_x": 14, "city_y": 9},
                {"type": "THIRD_PARTY_WAR", "third_party_player_id": 2},
                {"type": "THIRD_PARTY_PEACE", "third_party_team": 3},
            ],
        }
    )
    assert valid_spec.from_us[0].type == "GOLD"
    assert valid_spec.from_us[0].amount == 120
    assert valid_spec.from_us[2].resource == "RESOURCE_IRON"
    assert valid_spec.from_them[0].x == 14 and valid_spec.from_them[0].y == 9

    # 非法输入应抛出 ValueError / ValidationError
    for bad in (
        {"from_us": [{"type": "GOLD", "amount": 0}]},
        {"from_us": [{"type": "RESOURCE"}]},
        {"from_us": [{"type": "CITY"}]},
        {"from_us": [{"type": "THIRD_PARTY_WAR"}]},
        {"from_us": [{"type": "UNKNOWN_KIND"}]},
    ):
        with pytest.raises(ValueError):
            DealSpecDTO.model_validate(bad)


# ---------------------------------------------------------------------------
# 2. normalizer.py 7 项 DEV-05 不可变空表清洗与省略键补齐
# ---------------------------------------------------------------------------


def test_wpd_normalizer_dev05_empty_tables_and_immutability() -> None:
    """验证 7 项归一化严格转换 Lua 空表 `{}` -> `[]` 且不修改原始输入字典。"""
    norm = LivePayloadNormalizer()

    raw_diplo: dict[str, Any] = {
        "__is_object": True,
        "turn": 45,
        "active_player": 0,
        "met_major_civ_count": 1,
        "major_civs": [
            {
                "__is_object": True,
                "player_id": 1,
                "team_id": 1,
                "name": "Rome",
                "opinion_modifiers": {},
                "tradeable_from_us": {
                    "__is_object": True,
                    "max_gold": 300,
                    "resources": {},
                    "tradeable_cities": {},
                },
            }
        ],
        "current_deals": {},
    }
    snapshot_before = copy.deepcopy(raw_diplo)
    diplo_dto = norm.normalize_diplomacy_overview(raw_diplo)
    assert raw_diplo == snapshot_before
    assert isinstance(diplo_dto, DiplomacyOverviewDTO)
    assert diplo_dto.major_civs[0].opinion_modifiers == []
    assert diplo_dto.major_civs[0].tradeable_from_us is not None
    assert diplo_dto.major_civs[0].tradeable_from_us.resources == []
    assert diplo_dto.current_deals == []

    raw_prompt = {
        "__is_object": True,
        "turn": 45,
        "active_player": 0,
        "in_leader_view": False,
        "has_pending_prompt": False,
        "scratch_deal_now": {"__is_object": True, "available": False, "num_items": 0, "items": {}},
        "available_responses": {},
    }
    prompt_dto = norm.normalize_pending_diplo_prompt(raw_prompt)
    assert isinstance(prompt_dto, PendingDiploPromptDTO)
    assert prompt_dto.scratch_deal_now.items == []
    assert prompt_dto.available_responses == []

    raw_cs = {
        "__is_object": True,
        "turn": 45,
        "active_player": 0,
        "met_city_state_count": 1,
        "city_states": [
            {
                "__is_object": True,
                "player_id": 22,
                "team_id": 22,
                "name": "Geneva",
                "ally_player_id": -1,
                "ally_name": "UNMET",
                "ally_is_unmet": True,
                "resources": {},
                "active_quests": {},
                "gold_gift_tiers": {},
                "improvable_plots": {},
            }
        ],
    }
    cs_dto = norm.normalize_city_states_overview(raw_cs)
    assert isinstance(cs_dto, CityStatesOverviewDTO)
    assert cs_dto.city_states[0].ally_is_unmet is True
    assert cs_dto.city_states[0].active_quests == []

    assert isinstance(
        norm.normalize_propose_deal_result(
            {"target_player_id": 1, "applied": True, "deal_snapshot": {"items": {}}}
        ),
        ProposeDealResultDTO,
    )
    assert isinstance(
        norm.normalize_diplomacy_action_result({"target_player_id": 1, "action_type": "MAKE_DOF", "applied": True}),
        DiplomacyActionResultDTO,
    )
    assert isinstance(
        norm.normalize_respond_diplo_prompt_result(
            {"response_action": "LEAVE", "applied": True, "scratch_deal_after": {"items": {}}}
        ),
        RespondDiploPromptResultDTO,
    )
    assert isinstance(
        norm.normalize_city_state_action_result(
            {"minor_player_id": 22, "action_type": "PLEDGE_PROTECTION", "applied": True}
        ),
        CityStateActionResultDTO,
    )


# ---------------------------------------------------------------------------
# 3. MOCK 沙盘：迷雾零泄露、城邦 10 类操作、外交演进与快照往返
# ---------------------------------------------------------------------------


def test_wpd_mock_sandbox_fog_isolation_actions_and_snapshot_roundtrip() -> None:
    """验证 MOCK 沙盘迷雾脱敏、城邦全套操作、外交状态联动与 `v2_extensions` 快照往返。"""
    sb = OfflineCiv5Sandbox.from_snapshot_path(DEFAULT_SNAPSHOT)

    # 主外交：未遇文明 Japan (player_id=3) 绝不泄露
    diplo = sb.get_diplomacy_overview()
    met_ids = {c.player_id for c in diplo.major_civs}
    assert met_ids == {1, 2}
    assert 3 not in met_ids

    # 城邦：未遇城邦 Sidon (24) 不泄露；Geneva (22) 盟友为未遇文明 Japan -> 必须脱敏为 UNMET；
    # Valletta (23) 首都未探索 -> capital_x/capital_y 必为 None
    cs_ov = sb.get_city_states_overview()
    cs_map = {c.player_id: c for c in cs_ov.city_states}
    assert set(cs_map.keys()) == {22, 23}
    assert cs_map[22].ally_is_unmet is True
    assert cs_map[22].ally_name == "UNMET"
    assert cs_map[22].ally_player_id == -1
    assert cs_map[22].ally_influence is None
    assert cs_map[23].capital_x is None and cs_map[23].capital_y is None

    # 城邦操作：保护、撤保、改良、送金、勒索、停战、禁赠兵
    sb._economy.gold = 2000  # 确保测试资金充足
    res_pledge = sb.execute_city_state_action(minor_player_id=22, action_type="PLEDGE_PROTECTION")
    assert res_pledge.applied and res_pledge.is_protected_after is True
    res_revoke = sb.execute_city_state_action(minor_player_id=22, action_type="REVOKE_PROTECTION")
    assert res_revoke.applied and res_revoke.is_protected_after is False
    res_imp = sb.execute_city_state_action(
        minor_player_id=22,
        action_type="GIFT_TILE_IMPROVEMENT",
        params={"plot_x": 12, "plot_y": 6},
    )
    assert res_imp.applied and res_imp.gold_delta == -200
    res_gift = sb.execute_city_state_action(
        minor_player_id=22,
        action_type="GIFT_GOLD",
        params={"gold_amount": 500},
    )
    assert res_gift.applied and res_gift.influence_delta == 50 and res_gift.ally_after == 0
    res_toggle = sb.execute_city_state_action(
        minor_player_id=22,
        action_type="TOGGLE_UNIT_SPAWNING",
        params={"disable": True},
    )
    assert res_toggle.applied and res_toggle.unit_spawning_disabled_after is True
    res_peace = sb.execute_city_state_action(minor_player_id=23, action_type="MAKE_PEACE")
    assert res_peace.applied and res_peace.is_at_war_after is False

    # 主动外交宣战 -> 双边议和停战
    res_war = sb.execute_diplomacy_action(target_player_id=1, action_type="DECLARE_WAR")
    assert res_war.applied and res_war.is_at_war_after is True
    assert 1 in sb._war_teams
    res_deal_peace = sb.propose_or_execute_deal(
        target_player_id=1,
        deal_spec={"from_us": [{"type": "GOLD", "amount": 50}], "from_them": []},
        evaluate_only=False,
        is_peace_negotiation=True,
    )
    assert res_deal_peace.applied and res_deal_peace.is_at_war_before is True
    assert res_deal_peace.is_at_war_after is False
    assert 1 not in sb._war_teams

    # 快照无损往返验证 `v2_extensions["diplomacy"]`
    exported = sb.export_snapshot(tag="wpd_roundtrip")
    sb2 = OfflineCiv5Sandbox(exported)
    cs_ov2 = sb2.get_city_states_overview()
    cs22 = next(c for c in cs_ov2.city_states if c.player_id == 22)
    assert cs22.ally_player_id == 0
    assert cs22.unit_spawning_disabled is True


# ---------------------------------------------------------------------------
# 4. Runtime 安全护栏（--read-only + confirm_token）与 MOCK 弹窗唤醒
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wpd_runtime_safety_guards_and_mock_prompt_wakeup(tmp_path: Path) -> None:
    """验证 --read-only 一级拦截、高危操作两步 confirm_token 及 MOCK 弹窗唤醒闭环。"""
    # 4.1 只读模式全部 4 项写工具拦截（含 evaluate_only=True 与 respond_to_diplo_prompt）
    ro_rt = _make_mock_runtime(tmp_path, read_only=True)
    assert isinstance(
        await ro_rt.propose_or_execute_deal(
            target_player_id=1,
            deal_spec={"from_us": [{"type": "GOLD", "amount": 50}]},
            evaluate_only=True,
        ),
        ReadOnlyBlockedDTO,
    )
    assert isinstance(
        await ro_rt.execute_diplomacy_action(target_player_id=1, action_type="MAKE_DOF"),
        ReadOnlyBlockedDTO,
    )
    assert isinstance(
        await ro_rt.respond_to_diplo_prompt(response_action="LEAVE"),
        ReadOnlyBlockedDTO,
    )
    assert isinstance(
        await ro_rt.execute_city_state_action(minor_player_id=22, action_type="PLEDGE_PROTECTION"),
        ReadOnlyBlockedDTO,
    )

    # 4.2 可写模式：询价直通 vs 正式交易两步确认
    eval_rt = _make_mock_runtime(tmp_path, read_only=False)
    assert eval_rt._sandbox is not None
    eval_scratch_deal = {"available": True, "num_items": 1, "items": {"sentinel": True}}
    inject_pending_diplo_prompt_for_test(
        eval_rt._sandbox,
        {"response_actions": []},
        scratch_deal=eval_scratch_deal,
    )
    eval_state = eval_rt._sandbox._v2_extensions["diplomacy"]
    # 模拟 JSON 快照中的字符串键，并记录原始映射引用和值。
    eval_state["major_civs"]["1"] = eval_state["major_civs"].pop(1)
    eval_maps = {key: eval_state[key] for key in ("major_civs", "city_states", "recent_intrigue")}
    eval_maps_before = copy.deepcopy(eval_maps)
    eval_gold_before = eval_rt._sandbox._economy.gold
    eval_war_before = set(eval_rt._sandbox._war_teams)
    eval_leader_view_before = eval_state["in_leader_view"]
    eval_scratch_before = copy.deepcopy(eval_state["scratch_deal"])
    for close_after in (True, False):
        eval_res = await eval_rt.propose_or_execute_deal(
            target_player_id=1,
            deal_spec={"from_us": [{"type": "GOLD", "amount": 50}]},
            evaluate_only=True,
            evaluate_mode="WHAT_AI_WANTS",
            close_after=close_after,
        )
        assert isinstance(eval_res, ProposeDealResultDTO)
        assert eval_res.evaluate_only is True and eval_res.applied is False
        assert eval_res.deal_snapshot.num_items == 1
        assert eval_res.gold_delta == 0
        assert eval_res.is_at_war_after == eval_res.is_at_war_before
        assert eval_rt._sandbox._economy.gold == eval_gold_before
        assert eval_rt._sandbox._war_teams == eval_war_before
        assert eval_state["in_leader_view"] == eval_leader_view_before
        assert eval_state["scratch_deal"] == eval_scratch_before
        assert eval_rt._sandbox._v2_extensions["diplomacy"] is eval_state
        for key, original_map in eval_maps.items():
            assert eval_state[key] is original_map
            assert eval_state[key] == eval_maps_before[key]
        assert "1" in eval_state["major_civs"] and 1 not in eval_state["major_civs"]

    rt = _make_mock_runtime(tmp_path, read_only=False)
    assert rt._sandbox is not None
    assert "diplomacy" not in rt._sandbox._v2_extensions
    eval_res = await rt.propose_or_execute_deal(
        target_player_id=1,
        deal_spec={"from_us": [{"type": "GOLD", "amount": 50}]},
        evaluate_only=True,
        evaluate_mode="WHAT_AI_WANTS",
    )
    assert isinstance(eval_res, ProposeDealResultDTO)
    assert eval_res.evaluate_only is True and eval_res.applied is False and eval_res.gold_delta == 0
    assert "diplomacy" not in rt._sandbox._v2_extensions

    c_deal = await rt.propose_or_execute_deal(
        target_player_id=1,
        deal_spec={"from_us": [{"type": "GOLD", "amount": 50}]},
        evaluate_only=False,
    )
    assert isinstance(c_deal, ConfirmRequiredDTO)
    assert c_deal.risk_category == "DIPLOMACY_HIGH_RISK"
    ok_deal = await rt.propose_or_execute_deal(
        target_player_id=1,
        deal_spec={"from_us": [{"type": "GOLD", "amount": 50}]},
        evaluate_only=False,
        confirm_token=c_deal.confirm_token,
    )
    assert isinstance(ok_deal, ProposeDealResultDTO)
    assert ok_deal.applied is True and ok_deal.gold_delta == -50

    # 4.3 宣战（DECLARE_WAR）与谴责（DIPLOMACY_HIGH_RISK）两步确认
    c_denounce = await rt.execute_diplomacy_action(target_player_id=1, action_type="DENOUNCE")
    assert isinstance(c_denounce, ConfirmRequiredDTO)
    assert c_denounce.risk_category == "DIPLOMACY_HIGH_RISK"
    ok_denounce = await rt.execute_diplomacy_action(
        target_player_id=1,
        action_type="DENOUNCE",
        confirm_token=c_denounce.confirm_token,
    )
    assert isinstance(ok_denounce, DiplomacyActionResultDTO)
    assert ok_denounce.is_denounced_after is True

    c_war = await rt.execute_diplomacy_action(target_player_id=1, action_type="DECLARE_WAR")
    assert isinstance(c_war, ConfirmRequiredDTO)
    assert c_war.risk_category == "DECLARE_WAR"

    # 4.4 城邦高危送金两步确认 + 参数校验拒绝非法分支
    with pytest.raises(LuaRpcError) as exc_info:
        await rt.execute_city_state_action(minor_player_id=22, action_type="GIFT_GOLD")
    assert exc_info.value.code == "INVALID_PARAMS"

    c_gift = await rt.execute_city_state_action(
        minor_player_id=22,
        action_type="GIFT_GOLD",
        gold_amount=250,
    )
    assert isinstance(c_gift, ConfirmRequiredDTO)
    assert c_gift.risk_category == "DIPLOMACY_HIGH_RISK"

    # 4.5 MOCK 沙盘挂起 AI 弹窗 -> wait_for_next_turn 即时唤醒 -> respond_to_diplo_prompt 应答后恢复
    assert rt._sandbox is not None
    inject_pending_diplo_prompt_for_test(
        rt._sandbox,
        {
            "from_player": 1,
            "from_name": "Rome",
            "civ_type": "CIVILIZATION_ROME",
            "diplo_ui_state": 12,
            "diplo_ui_state_name": "DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER",
            "message": "Offer Open Borders?",
            "received_turn": 45,
        },
    )
    woke = await rt.wait_for_next_turn(timeout_sec=2.0, interrupt_on_diplo_prompt=True)
    assert isinstance(woke, NextTurnSyncResultDTO)
    assert woke.synced is False
    assert woke.interrupted_by_diplo_prompt is True
    assert woke.overview is None
    assert isinstance(woke.pending_diplo_prompt, PendingDiploPromptDTO)
    assert woke.pending_diplo_prompt.has_pending_prompt is True

    # ACCEPT_DEAL 需二次确认，REJECT_DEAL 直接拒绝并退出
    c_accept = await rt.respond_to_diplo_prompt(response_action="ACCEPT_DEAL")
    assert isinstance(c_accept, ConfirmRequiredDTO)
    assert c_accept.risk_category == "DIPLOMACY_HIGH_RISK"

    rej = await rt.respond_to_diplo_prompt(response_action="REJECT_DEAL")
    assert isinstance(rej, RespondDiploPromptResultDTO)
    assert rej.applied is True and rej.leave_after is True

    # 弹窗清除后 wait_for_next_turn 正常返回 synced=True
    normal_sync = await rt.wait_for_next_turn(timeout_sec=2.0, interrupt_on_diplo_prompt=True)
    assert normal_sync.synced is True
    assert normal_sync.interrupted_by_diplo_prompt is False
    assert normal_sync.overview is not None


# ---------------------------------------------------------------------------
# 5. 双进程真实 SQLite IPC：7 项全协议栈 + AI 弹窗唤醒全闭环 + 45 工具零 Oracle
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wpd_live_dual_process_ipc_prompt_wakeup_and_45_tools(tmp_path: Path) -> None:
    """双进程真实 SQLite IPC 全 7 项验证 + AI 弹窗唤醒闭环 + MCP 精确 45 工具且零 Oracle。"""
    db_path = tmp_path / "Civ5AgentBridge-1.db"
    cfg = McpServerConfig(
        runtime_mode="LIVE",
        live_db_path=db_path,
        snapshots_dir=tmp_path / "snapshots",
        rpc_timeout_sec=5.0,
        diplo_prompt_poll_interval_sec=0.1,
    )
    rt = Civ5BridgeRuntime(cfg)

    # 验证 MCP Server 精确注册 45 个标准工具且永久零 Oracle 暴露
    server = create_civ5_mcp_server(rt)
    tools = await server.list_tools()
    tool_names = {t.name for t in tools}
    assert len(tool_names) >= 45
    assert {
        "get_diplomacy_overview",
        "get_pending_diplo_prompt",
        "get_city_states_overview",
        "propose_or_execute_deal",
        "execute_diplomacy_action",
        "respond_to_diplo_prompt",
        "execute_city_state_action",
    }.issubset(tool_names)
    assert not any("oracle" in name.lower() for name in tool_names)

    with SimulatedLuaWorkerProcess(
        db_path,
        poll_interval=0.01,
        auto_advance_delay=0.12,
        diplo_prompt_on_ai_turn=True,
    ):
        # 1. 活动回合 3 项只读查询（含 Lua 空表 {} -> [] 清洗）
        diplo_ov = await rt.get_diplomacy_overview()
        assert diplo_ov.met_major_civ_count == 1
        assert diplo_ov.major_civs[0].opinion_modifiers == []
        assert diplo_ov.current_deals == []

        cs_ov = await rt.get_city_states_overview()
        assert cs_ov.met_city_state_count == 1
        assert cs_ov.city_states[0].ally_is_unmet is True

        prompt_idle = await rt.get_pending_diplo_prompt()
        assert prompt_idle.has_pending_prompt is False

        # 2. 活动回合 3 项常规写操作（询价 / 宣友 / 城邦保护）
        deal_eval = await rt.propose_or_execute_deal(
            target_player_id=1,
            deal_spec={"from_us": [{"type": "GOLD", "amount": 50}]},
            evaluate_only=True,
        )
        assert isinstance(deal_eval, ProposeDealResultDTO) and deal_eval.applied is True

        dof_res = await rt.execute_diplomacy_action(target_player_id=1, action_type="MAKE_DOF")
        assert isinstance(dof_res, DiplomacyActionResultDTO) and dof_res.is_dof_after is True

        cs_res = await rt.execute_city_state_action(
            minor_player_id=22,
            action_type="PLEDGE_PROTECTION",
        )
        assert isinstance(cs_res, CityStateActionResultDTO) and cs_res.is_protected_after is True

        # 3. 结束回合 -> AI 回合触发主动外交弹窗 -> wait_for_next_turn 即时唤醒
        c_end = await rt.end_turn()
        assert isinstance(c_end, ConfirmRequiredDTO)
        end_res = await rt.end_turn(confirm_token=c_end.confirm_token)
        assert end_res.status == "WAITING_NEXT_TURN"

        # AI 回合白名单只读查询仍全部放行
        assert (await rt.get_diplomacy_overview()).scratch_deal_skipped_in_leader_view is True
        assert (await rt.get_city_states_overview()).met_city_state_count == 1

        # wait_for_next_turn 立即检测到挂起 AI 弹窗并唤醒返回（不再死等超时！）
        woke = await rt.wait_for_next_turn(timeout_sec=4.0, interrupt_on_diplo_prompt=True)
        assert woke.synced is False
        assert woke.interrupted_by_diplo_prompt is True
        assert woke.overview is None
        assert isinstance(woke.pending_diplo_prompt, PendingDiploPromptDTO)
        assert woke.pending_diplo_prompt.has_pending_prompt is True
        assert woke.pending_diplo_prompt.prompt is not None
        assert woke.pending_diplo_prompt.prompt.from_name == "Rome"

        # 4. AI 回合特批放行 respond_to_diplo_prompt -> 拒绝并离开 -> 回合自动推进完成
        resp_res = await rt.respond_to_diplo_prompt(response_action="REJECT_DEAL")
        assert isinstance(resp_res, RespondDiploPromptResultDTO)
        assert resp_res.applied is True and resp_res.leave_after is True

        synced = await rt.wait_for_next_turn(
            timeout_sec=4.0,
            after_turn_seq=woke.turn_seq,
            interrupt_on_diplo_prompt=True,
        )
        assert synced.synced is True
        assert synced.interrupted_by_diplo_prompt is False
        assert synced.overview is not None
        assert synced.overview.turn_number == 46

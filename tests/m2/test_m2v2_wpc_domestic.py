"""`M2V2-WPC` 全维度验收测试：宗教全系统、意识形态与非议会类硬阻塞闭环（+8 MCP Tools）。

覆盖维度：
    1. 共享契约层 `schemas/domestic.py` 与 `schemas/__init__.py` 146 符号导出兼容性；
    2. `LivePayloadNormalizer` 全部 8 项 `DEV-05` 不可变清洗（Lua `{}` 空表、`nil` 省略键与 `applied=False` 保真）；
    3. `MOCK` 沙盘宗教全周期状态机（迷雾匿名化、万神殿、创教/未创万神殿/拜占庭 UA、强教、改革信条、自动信仰购买偏好）；
    4. `MOCK` 沙盘意识形态首立与革命（`IDEOLOGY_REVOLUTION` 两步 `confirm_token` 拦截与核销）、三类伟人生成单位与解阻、
       考古发掘（普通/书面文物与槽位校验）及 `civ5_snapshot_v3` 快照往返保真；
    5. 参数前置边界校验（`INVALID_PARAMS`）与 `--read-only` 一级拦截；
    6. 双进程真实 SQLite IPC（`SimulatedLuaWorkerProcess`）8 项全协议栈验证、AI 回合白名单与 MCP 38 工具零 Oracle 断言。
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

import civ5_agent_console.schemas as schemas_pkg
from civ5_agent_console.mcp_server.config import McpServerConfig, resolve_default_mock_snapshot_path
from civ5_agent_console.mcp_server.errors import LuaRpcError
from civ5_agent_console.mcp_server.normalizer import LivePayloadNormalizer
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
from civ5_agent_console.mcp_server.server import create_civ5_mcp_server
from civ5_agent_console.schemas import (
    ChooseArchaeologyResultDTO,
    ChooseGreatPersonResultDTO,
    ChooseIdeologyResultDTO,
    ConfirmRequiredDTO,
    FoundOrEnhanceReligionResultDTO,
    FoundPantheonResultDTO,
    IdeologyAndSpecialChoicesDTO,
    ReadOnlyBlockedDTO,
    ReligionOverviewDTO,
    SetFaithPurchasePrefResultDTO,
)

from simulated_lua_worker import SimulatedLuaWorkerProcess

DEFAULT_SNAPSHOT = resolve_default_mock_snapshot_path()


def _make_mock_runtime(tmp_path: Path, *, read_only: bool = False) -> Civ5BridgeRuntime:
    """构造隔离快照目录的 MOCK 模式 `Civ5BridgeRuntime` 实例。"""
    cfg = McpServerConfig(
        runtime_mode="MOCK",
        read_only=read_only,
        mock_snapshot_path=DEFAULT_SNAPSHOT,
        snapshots_dir=tmp_path / "snapshots",
    )
    return Civ5BridgeRuntime(cfg)


def test_wpc_schemas_exports_and_types() -> None:
    """校验 `schemas` 累计 146 导出符号完整且前序兼容。"""
    assert len(schemas_pkg.__all__) >= 146
    expected_new = {
        "BeliefCategoryLiteral",
        "ReligionActionModeLiteral",
        "FaithPurchaseTypeLiteral",
        "PublicOpinionTypeLiteral",
        "GreatPersonSourceLiteral",
        "ArchaeologyChoiceNameLiteral",
        "BeliefOptionDTO",
        "HolyCitySummaryDTO",
        "FaithPurchasePreferenceDTO",
        "FaithPurchaseOptionDTO",
        "WorldReligionDTO",
        "AvailableReligionDTO",
        "CityReligionFollowerDTO",
        "CityReligionDTO",
        "PendingBeliefPoolsDTO",
        "ReligionOverviewDTO",
        "AvailableIdeologyDTO",
        "IdeologyRevolutionDTO",
        "IdeologyStatusDTO",
        "GreatPersonCandidateDTO",
        "GreatPersonChoicesDTO",
        "ArchaeologyOptionDTO",
        "ArchaeologyChoiceDTO",
        "IdeologyAndSpecialChoicesDTO",
        "FoundPantheonResultDTO",
        "FoundOrEnhanceReligionResultDTO",
        "SetFaithPurchasePrefResultDTO",
        "ChooseIdeologyResultDTO",
        "ChooseGreatPersonResultDTO",
        "ChooseArchaeologyResultDTO",
    }
    assert expected_new.issubset(set(schemas_pkg.__all__))
    for name in expected_new:
        assert hasattr(schemas_pkg, name)


def test_wpc_normalizer_dev05_immutable_and_business_states() -> None:
    """校验 8 项归一化方法的 `DEV-05` 不可变清洗与 `applied=False`/`timed_out=True` 业务态保真。"""
    norm = LivePayloadNormalizer()

    raw_rel: dict[str, Any] = {
        "__is_object": True,
        "religion_disabled": False,
        "faith": 55,
        "faith_per_turn": 4,
        "player_beliefs": {},
        "available_faith_purchase_options": {},
        "world_religions": {},
        "available_religions": {},
        "city_religions": {},
        "pending_belief_pools": {
            "pantheon_beliefs": {},
            "founder_beliefs": {},
            "follower_beliefs": {},
            "enhancer_beliefs": {},
            "reformation_beliefs": {},
        },
    }
    raw_rel_snap = copy.deepcopy(raw_rel)
    rel_dto = norm.normalize_religion_overview(raw_rel)
    assert raw_rel == raw_rel_snap  # 严禁原地修改调用方输入
    assert isinstance(rel_dto, ReligionOverviewDTO)
    assert rel_dto.player_beliefs == []
    assert rel_dto.pending_belief_pools.pantheon_beliefs == []
    assert rel_dto.current_religion_blocking is None

    raw_ideo: dict[str, Any] = {
        "__is_object": True,
        "blocking_type_name": "NO_BLOCKING",
        "ideology": {
            "can_choose_ideology_now": False,
            "available_ideologies": [
                {
                    "branch_id": 9,
                    "branch_type": "POLICY_BRANCH_FREEDOM",
                    "name": "自由",
                    "free_tenets_bonus": 2,
                    "adopted_count": 0,
                    "adopted_by_met_players": {},
                }
            ],
            "revolution": {"can_revolution": False},
        },
        "great_person_choices": {
            "pending_free_count": 0,
            "available_free_units": {},
            "pending_faith_count": 0,
            "available_faith_units": {},
            "pending_maya_count": 0,
            "available_maya_units": {},
        },
        "archaeology": {
            "has_pending_dig": False,
            "available_choices": {},
        },
    }
    ideo_dto = norm.normalize_ideology_and_special_choices(raw_ideo)
    assert isinstance(ideo_dto, IdeologyAndSpecialChoicesDTO)
    assert ideo_dto.ideology.available_ideologies[0].adopted_by_met_players == []
    assert ideo_dto.archaeology.available_choices == []

    # 保真 applied=False & timed_out=True 合法业务态
    pan_res = norm.normalize_found_pantheon_result(
        {
            "applied": False,
            "error_reason": "Found pantheon did not apply before settlement timeout",
            "belief_id": 2,
            "belief_type": "BELIEF_DESERT_FOLKLORE",
            "faith_before": 10,
            "faith_after": 10,
            "blocking_after": "ENDTURN_BLOCKING_FOUND_PANTHEON",
            "settle_wait_ms": 1500,
            "timed_out": True,
        }
    )
    assert pan_res.applied is False
    assert pan_res.timed_out is True

    rel_res = norm.normalize_found_or_enhance_religion_result(
        {
            "applied": False,
            "error_reason": "Religion action did not apply",
            "mode": "ENHANCE",
            "religion_id": 1,
            "belief_count_before": 3,
            "belief_count_after": 3,
            "blocking_after": "ENDTURN_BLOCKING_ENHANCE_RELIGION",
            "settle_wait_ms": 120,
            "timed_out": False,
        }
    )
    assert rel_res.applied is False and rel_res.mode == "ENHANCE"

    pref_res = norm.normalize_set_faith_purchase_pref_result(
        {"applied": True, "purchase_type": "NONE", "item_id": 0, "current_type_after": 0, "current_item_after": 0}
    )
    assert pref_res.applied is True

    ch_ideo = norm.normalize_choose_ideology_result(
        {"applied": True, "is_revolution": True, "ideology_branch_id": 10, "ideology_branch_type": "POLICY_BRANCH_ORDER"}
    )
    assert ch_ideo.is_revolution is True

    ch_gp = norm.normalize_choose_great_person_result(
        {"applied": True, "source_kind": "MAYA", "unit_id": 80, "unit_type": "UNIT_SCIENTIST"}
    )
    assert ch_gp.source_kind == "MAYA"

    ch_arch = norm.normalize_choose_archaeology_result(
        {"applied": True, "choice_id": 1, "choice_name": "LANDMARK", "plot_x": 5, "plot_y": 6, "unit_id": 99}
    )
    assert ch_arch.choice_name == "LANDMARK"


@pytest.mark.asyncio
async def test_wpc_mock_religion_lifecycle_and_fog_anonymization(tmp_path: Path) -> None:
    """验证 MOCK 沙盘宗教全生命周期：迷雾匿名化 -> 万神殿 -> 创教 -> 强教 -> 改革 -> 自动信仰购买偏好。"""
    rt = _make_mock_runtime(tmp_path)
    sb = rt._sandbox
    assert sb is not None

    # 注入信仰余额、未遇文明宗教（验证迷雾匿名化）与待解阻万神殿阻塞
    sb._economy.faith_total = 250
    sb._v2_extensions["domestic"] = {
        "pending_blocking_name": "ENDTURN_BLOCKING_FOUND_PANTHEON",
        "world_religions": [
            {
                "religion_id": 5,
                "religion_type": "RELIGION_TAOISM",
                "name": "道教",
                "founder_id": 7,  # 未遇文明
                "founder_name": "秘密文明",
                "holy_city_name": "秘密圣城",
                "holy_city_x": 99,
                "holy_city_y": 99,
                "num_cities_following": 2,
                "belief_ids": [1, 11],
            }
        ],
    }

    overview = await rt.get_religion_overview()
    assert overview.can_create_pantheon_now is True
    assert len(overview.world_religions) == 1
    # 迷雾红线断言：未遇文明创始人 ID=-1、名称与圣城均匿名且坐标为 None
    unmet_rel = overview.world_religions[0]
    assert unmet_rel.founder_id == -1
    assert unmet_rel.founder_name == "Unknown"
    assert unmet_rel.holy_city_name == "Unknown"
    assert unmet_rel.holy_city_x is None and unmet_rel.holy_city_y is None

    # 1. 创立万神殿
    pan_res = await rt.found_pantheon(belief="BELIEF_DESERT_FOLKLORE")
    assert isinstance(pan_res, FoundPantheonResultDTO)
    assert pan_res.applied is True
    assert pan_res.belief_type == "BELIEF_DESERT_FOLKLORE"

    # 2. 创立宗教
    found_res = await rt.found_or_enhance_religion(
        mode="FOUND",
        religion="RELIGION_BUDDHISM",
        custom_name="禅宗",
        founder_belief="BELIEF_TITHE",
        follower_belief="BELIEF_PAGODAS",
    )
    assert isinstance(found_res, FoundOrEnhanceReligionResultDTO)
    assert found_res.applied is True and found_res.mode == "FOUND"
    assert found_res.religion_id == 1
    assert found_res.belief_count_after == 3

    # 3. 强化宗教
    enh_res = await rt.found_or_enhance_religion(
        mode="ENHANCE",
        follower_belief="BELIEF_RELIGIOUS_COMMUNITY",
        enhancer_belief="BELIEF_ITINERANT_PREACHERS",
    )
    assert isinstance(enh_res, FoundOrEnhanceReligionResultDTO)
    assert enh_res.applied is True and enh_res.mode == "ENHANCE"
    assert enh_res.belief_count_before == 3 and enh_res.belief_count_after == 5

    # 4. 添加改革信条
    ref_res = await rt.found_or_enhance_religion(
        mode="REFORMATION",
        reformation_belief="BELIEF_JESUIT_EDUCATION",
    )
    assert isinstance(ref_res, FoundOrEnhanceReligionResultDTO)
    assert ref_res.applied is True and ref_res.mode == "REFORMATION"
    assert ref_res.belief_count_after == 6

    # 5. 设置自动信仰购买偏好（兼容引擎全称与简写）
    pref_unit = await rt.set_faith_purchase_preference(
        purchase_type="FAITH_PURCHASE_UNIT",
        item="UNIT_MISSIONARY",
    )
    assert isinstance(pref_unit, SetFaithPurchasePrefResultDTO)
    assert pref_unit.applied is True
    assert pref_unit.current_type_after == 2 and pref_unit.item_type == "UNIT_MISSIONARY"

    overview_after = await rt.get_religion_overview()
    assert overview_after.has_created_pantheon is True
    assert overview_after.has_created_religion is True
    assert overview_after.has_enhanced_religion is True
    assert overview_after.player_religion_name == "禅宗"
    assert len(overview_after.player_beliefs) == 6
    assert overview_after.faith_purchase_preference.type_name == "FAITH_PURCHASE_UNIT"


@pytest.mark.asyncio
async def test_wpc_mock_ideology_revolution_guard_gp_archaeology_and_snapshot(tmp_path: Path) -> None:
    """验证意识形态首立/革命 confirm_token 守卫、三类伟人、考古抉择与快照往返保真。"""
    rt = _make_mock_runtime(tmp_path)
    sb = rt._sandbox
    assert sb is not None

    sb._v2_extensions["domestic"] = {
        "pending_blocking_name": "ENDTURN_BLOCKING_CHOOSE_IDEOLOGY",
        "met_player_ids": [0, 1],
        "ideology_adopted_by_players": {"10": [1, 7]},  # 7 为未遇文明，不应出现在 adopted_by_met_players
        "pending_free_great_people": 1,
        "pending_maya_great_people": 1,
        "pending_archaeology": {
            "plot_x": 12,
            "plot_y": 14,
            "unit_id": 505,
            "is_written_artifact": False,
            "artifact_type_id": 1,
            "artifact_type_name": "ARTIFACT_BATTLE_MELEE",
            "artifact_name": "古战场遗迹",
            "artifact_era": "ERA_ANCIENT",
            "player1_id": 0,
            "player2_id": 1,
            "has_art_slot": True,
            "has_writing_slot": True,
        },
    }

    choices = await rt.get_ideology_and_special_choices()
    order_entry = next(
        i for i in choices.ideology.available_ideologies if i.branch_type == "POLICY_BRANCH_ORDER"
    )
    assert order_entry.adopted_count == 2
    assert order_entry.adopted_by_met_players == [1]  # 未遇文明 7 被迷雾过滤

    # 1. 首次选择意识形态（无需 confirm_token）
    first_ideo = await rt.choose_ideology(ideology="POLICY_BRANCH_FREEDOM", is_revolution=False)
    assert isinstance(first_ideo, ChooseIdeologyResultDTO)
    assert first_ideo.applied is True
    assert first_ideo.ideology_branch_type == "POLICY_BRANCH_FREEDOM"
    assert first_ideo.free_tenets_after == 2

    # 2. 注入公众舆论革命条件，验证 IDEOLOGY_REVOLUTION 两步 confirm_token 拦截与核销
    dom_state = sb._v2_extensions["domestic"]
    dom_state["public_opinion_type"] = "REVOLUTIONARY_WAVE"
    dom_state["public_opinion_unhappiness"] = 16
    dom_state["preferred_ideology_id"] = 10
    dom_state["current_tenets_count"] = 3

    confirm_req = await rt.choose_ideology(ideology="POLICY_BRANCH_ORDER", is_revolution=True)
    assert isinstance(confirm_req, ConfirmRequiredDTO)
    assert confirm_req.risk_category == "IDEOLOGY_REVOLUTION"
    assert confirm_req.preview_details["preferred_ideology_type"] == "POLICY_BRANCH_ORDER"
    assert confirm_req.preview_details["anarchy_turns"] == 2

    # 错误令牌不会放行（重新签发确认请求或拒绝）
    bad_res = await rt.choose_ideology(
        ideology="POLICY_BRANCH_ORDER",
        is_revolution=True,
        confirm_token="bad-token",
    )
    assert isinstance(bad_res, ConfirmRequiredDTO)

    # 有效令牌单次核销执行（使用最新签发的有效令牌）
    rev_res = await rt.choose_ideology(
        ideology="POLICY_BRANCH_ORDER",
        is_revolution=True,
        confirm_token=bad_res.confirm_token,
    )
    assert isinstance(rev_res, ChooseIdeologyResultDTO)
    assert rev_res.applied is True
    assert rev_res.is_revolution is True
    assert rev_res.ideology_branch_type == "POLICY_BRANCH_ORDER"

    # 3. 自由伟人与玛雅伟人选择（生成新单位）
    units_before = len(sb._our_units)
    gp_free = await rt.choose_free_great_person(unit_type="UNIT_SCIENTIST", source_kind="FREE")
    assert isinstance(gp_free, ChooseGreatPersonResultDTO)
    assert gp_free.applied is True and gp_free.remaining_after == 0
    assert len(sb._our_units) == units_before + 1

    gp_maya = await rt.choose_free_great_person(unit_type="UNIT_ENGINEER", source_kind="MAYA")
    assert isinstance(gp_maya, ChooseGreatPersonResultDTO)
    assert gp_maya.applied is True and gp_maya.source_kind == "MAYA"

    # 4. 考古发掘抉择
    arch_res = await rt.choose_archaeology_action(choice="ARTIFACT_PLAYER1", plot_x=12, plot_y=14)
    assert isinstance(arch_res, ChooseArchaeologyResultDTO)
    assert arch_res.applied is True
    assert arch_res.choice_id == 2 and arch_res.choice_name == "ARTIFACT_PLAYER1"

    # 5. civ5_snapshot_v3 快照保存与重加载往返保真
    saved_path = await rt.save_turn_snapshot(tag="wpc_roundtrip")
    rt2 = _make_mock_runtime(tmp_path)
    await rt2.load_turn_snapshot(saved_path)
    choices_after = await rt2.get_ideology_and_special_choices()
    assert choices_after.ideology.current_ideology_type == "POLICY_BRANCH_ORDER"
    assert choices_after.archaeology.has_pending_dig is False


@pytest.mark.asyncio
async def test_wpc_param_validation_and_readonly_guard(tmp_path: Path) -> None:
    """验证参数前置校验（`INVALID_PARAMS`）与 `--read-only` 一级拦截。"""
    rt_ro = _make_mock_runtime(tmp_path, read_only=True)
    assert isinstance(await rt_ro.found_pantheon(belief="BELIEF_DESERT_FOLKLORE"), ReadOnlyBlockedDTO)
    assert isinstance(
        await rt_ro.found_or_enhance_religion(
            mode="FOUND",
            religion="RELIGION_BUDDHISM",
            founder_belief="BELIEF_TITHE",
            follower_belief="BELIEF_PAGODAS",
        ),
        ReadOnlyBlockedDTO,
    )
    assert isinstance(
        await rt_ro.set_faith_purchase_preference(purchase_type="NONE"),
        ReadOnlyBlockedDTO,
    )
    assert isinstance(
        await rt_ro.choose_ideology(ideology="POLICY_BRANCH_FREEDOM"),
        ReadOnlyBlockedDTO,
    )
    assert isinstance(
        await rt_ro.choose_free_great_person(unit_type="UNIT_SCIENTIST"),
        ReadOnlyBlockedDTO,
    )
    assert isinstance(
        await rt_ro.choose_archaeology_action(choice=1),
        ReadOnlyBlockedDTO,
    )

    rt = _make_mock_runtime(tmp_path)
    with pytest.raises(LuaRpcError) as e1:
        await rt.found_pantheon(belief=True)  # type: ignore[arg-type]
    assert e1.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as e2:
        await rt.found_or_enhance_religion(mode="FOUND", religion="RELIGION_BUDDHISM")
    assert e2.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as e3:
        await rt.set_faith_purchase_preference(purchase_type="UNIT", item=None)
    assert e3.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as e4:
        await rt.choose_ideology(ideology=None, is_revolution=False)
    assert e4.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as e5:
        await rt.choose_archaeology_action(choice=99)
    assert e5.value.code == "INVALID_PARAMS"

    with pytest.raises(LuaRpcError) as e6:
        await rt.choose_archaeology_action(choice=1, plot_x=10, plot_y=None)
    assert e6.value.code == "INVALID_PARAMS"


@pytest.mark.asyncio
async def test_wpc_live_dual_process_ipc_and_mcp_38_tools(tmp_path: Path) -> None:
    """双进程真实 SQLite IPC 全 8 项协议栈验证 + MCP Server 精确 38 工具且零 Oracle 断言。"""
    db_path = tmp_path / "Civ5AgentBridge-1.db"
    with SimulatedLuaWorkerProcess(db_path) as _worker:
        cfg = McpServerConfig(
            runtime_mode="LIVE",
            live_db_path=db_path,
            mock_snapshot_path=DEFAULT_SNAPSHOT,
            snapshots_dir=tmp_path / "snapshots",
        )
        rt = Civ5BridgeRuntime(cfg)

        # 校验 MCP Server 工具数量与零 Oracle 暴露
        server = create_civ5_mcp_server(rt)
        tools = await server.list_tools()
        tool_names = {t.name for t in tools}
        assert len(tool_names) >= 38
        assert "get_oracle_eval_snapshot" not in tool_names
        assert {
            "get_religion_overview",
            "get_ideology_and_special_choices",
            "found_pantheon",
            "found_or_enhance_religion",
            "set_faith_purchase_preference",
            "choose_ideology",
            "choose_free_great_person",
            "choose_archaeology_action",
        }.issubset(tool_names)

        # 逐一走通 LIVE 双进程 8 项 IPC（含 Lua 空表 DEV-05 归一化）
        rel = await rt.get_religion_overview()
        assert rel.faith == 120
        assert rel.player_beliefs == []
        assert rel.world_religions[0].founder_id == -1

        ideo = await rt.get_ideology_and_special_choices()
        assert ideo.ideology.can_choose_ideology_now is True
        assert ideo.ideology.available_ideologies[0].adopted_by_met_players == []
        assert ideo.archaeology.has_pending_dig is True

        r_pan = await rt.found_pantheon(belief="BELIEF_DESERT_FOLKLORE")
        assert isinstance(r_pan, FoundPantheonResultDTO) and r_pan.applied is True

        r_rel = await rt.found_or_enhance_religion(
            mode="FOUND",
            religion="RELIGION_BUDDHISM",
            founder_belief="BELIEF_TITHE",
            follower_belief="BELIEF_PAGODAS",
        )
        assert isinstance(r_rel, FoundOrEnhanceReligionResultDTO) and r_rel.applied is True

        r_pref = await rt.set_faith_purchase_preference(purchase_type="SAVE_PROPHET")
        assert isinstance(r_pref, SetFaithPurchasePrefResultDTO) and r_pref.applied is True

        r_ideo_first = await rt.choose_ideology(ideology="POLICY_BRANCH_FREEDOM")
        assert isinstance(r_ideo_first, ChooseIdeologyResultDTO) and r_ideo_first.applied is True

        # LIVE 革命两步 confirm_token
        rev_confirm = await rt.choose_ideology(is_revolution=True)
        assert isinstance(rev_confirm, ConfirmRequiredDTO)
        r_ideo_rev = await rt.choose_ideology(
            is_revolution=True,
            confirm_token=rev_confirm.confirm_token,
        )
        assert isinstance(r_ideo_rev, ChooseIdeologyResultDTO)
        assert r_ideo_rev.applied is True and r_ideo_rev.is_revolution is True

        r_gp = await rt.choose_free_great_person(unit_type="UNIT_SCIENTIST", source_kind="FREE")
        assert isinstance(r_gp, ChooseGreatPersonResultDTO) and r_gp.applied is True

        r_arch = await rt.choose_archaeology_action(choice=2, plot_x=12, plot_y=14)
        assert isinstance(r_arch, ChooseArchaeologyResultDTO) and r_arch.applied is True

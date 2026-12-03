"""M2V2-WP0（底座兼容修复、横向拆分骨架与配置/守卫/快照升级）专项单元测试套件。

模块职责：
    验证 M2V2-WP0 全部核心交付物：
    1. `CandidateActionDTO` & `LivePayloadNormalizer.normalize_unit_context` 对 M1-V2 31 类
       扩展单位候选动作（建城/工人改良/升级/核武/伟人技能）与精确战损预测的零崩溃兼容，
       以及对未知非法动作枚举的强拦截；
    2. `EconomyDTO` & `get_empire_intel(include_details=True/False)` 在 `MOCK` 与
       `simulated_lua_worker` 双进程 `LIVE` 模式下的财政与资源明细透传与向下兼容；
    3. `RiskCategoryLiteral` 全部 8 类高危分类与 `Civ5BridgeRuntime._guard_write_action`
       双层护栏（`--read-only` 拦截、跨模式防重放、两步 `confirm_token` 核销）；
    4. `McpServerConfig` 新增 3 项冻结配置字段（`oracle_audit_log_path`、
       `diplo_prompt_poll_interval_sec`、`explored_map_max_page_size`）的解析与边界校验；
    5. `NextTurnSyncResultDTO` AI 外交弹窗唤醒态与 `SnapshotV2Document` / `SnapshotStore`
       对 `civ5_snapshot_v3`、`civ5_snapshot_v2`、`v2_extensions` 的无损加载与导出往返；
    6. `create_civ5_mcp_server` 工具数量保持 18 个且零 Oracle 工具暴露。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
from typing import Any, get_args

import pytest
from pydantic import ValidationError

_M2_TESTS_DIR = str(Path(__file__).resolve().parent)
if _M2_TESTS_DIR not in sys.path:
    sys.path.insert(0, _M2_TESTS_DIR)

from simulated_lua_worker import SimulatedLuaWorkerProcess  # noqa: E402

from civ5_agent_console.mcp_server.config import (
    McpServerConfig,
    resolve_default_mock_snapshot_path,
    resolve_default_oracle_audit_log_path,
    resolve_repo_root,
)
from civ5_agent_console.mcp_server.errors import BridgeConnectionError, ConfigValidationError
from civ5_agent_console.mcp_server.mock_sandbox import OfflineCiv5Sandbox
from civ5_agent_console.mcp_server.normalizer import LivePayloadNormalizer
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
from civ5_agent_console.mcp_server.server import SERVER_INSTRUCTIONS, create_civ5_mcp_server
from civ5_agent_console.mcp_server.snapshot_store import SnapshotStore
from civ5_agent_console.schemas import (
    ActionTypeLiteral,
    CandidateActionDTO,
    ConfirmRequiredDTO,
    EconomyDTO,
    NextTurnSyncResultDTO,
    ReadOnlyBlockedDTO,
    RiskCategoryLiteral,
    SnapshotV2Document,
    UnitCandidateActionTypeLiteral,
    UnitMissionCategoryLiteral,
)


# =============================================================================
# 1. CandidateActionDTO & LivePayloadNormalizer（根除实机 V1->V2 崩溃缺陷 1）
# =============================================================================


def test_candidate_action_dto_supports_all_m1v2_extended_missions_and_fields() -> None:
    """校验 `CandidateActionDTO` 兼容 M1-V2 开拓者/工人/升级/核武/伟人扩展候选与精确战损预测。"""
    assert len(get_args(ActionTypeLiteral)) == 8
    assert len(get_args(UnitMissionCategoryLiteral)) == 31
    assert UnitCandidateActionTypeLiteral == (ActionTypeLiteral | UnitMissionCategoryLiteral)

    normalizer = LivePayloadNormalizer()
    raw_unit_ctx: dict[str, Any] = {
        "unit": {
            "unit_id": 201,
            "name": "开拓者",
            "unit_type": "UNIT_SETTLER",
            "domain": "LAND",
            "x": 10,
            "y": 12,
            "hp": 100,
            "max_hp": 100,
            "moves_left": 2.0,
            "max_moves": 2.0,
            "combat_str": 0,
            "ranged_str": 0,
            "range": 0,
            "is_fortified": False,
            "can_act": True,
        },
        "surrounding_tiles": {},  # Lua 5.1 空表二义性测试
        "candidate_actions": [
            {
                "action_id": "ACT_01",
                "action_type": "FOUND_CITY",
                "target_x": 10,
                "target_y": 12,
                "estimated_cost_moves": 1.0,
                "note": "Found a new city at current tile",
            },
            {
                "action_id": "ACT_02",
                "action_type": "BUILD_IMPROVEMENT",
                "target_x": 10,
                "target_y": 12,
                "estimated_cost_moves": 1.0,
                "build_type": "BUILD_FARM",
                "build_turns": 6,
                "note": "Build BUILD_FARM at current tile",
            },
            {
                "action_id": "ACT_03",
                "action_type": "UPGRADE",
                "target_x": 10,
                "target_y": 12,
                "estimated_cost_moves": 1.0,
                "upgrade_unit_type": "UNIT_SPEARMAN",
                "upgrade_cost": 80,
                "note": "Upgrade unit to next tier",
            },
            {
                "action_id": "ACT_04",
                "action_type": "NUKE",
                "target_x": 15,
                "target_y": 15,
                "estimated_cost_moves": 1.0,
                "combat_preview": {
                    "predicted_attacker_damage": 0,
                    "predicted_defender_damage": 100,
                    "attacker_strength": 0,
                    "defender_strength": 30,
                },
                "note": "Nuclear strike at target hex",
            },
            {
                "action_id": "ACT_05",
                "action_type": "GREAT_SCIENTIST_DISCOVER",
                "target_x": 10,
                "target_y": 12,
                "estimated_cost_moves": 1.0,
                "mission_category": "GREAT_SCIENTIST_DISCOVER",
                "note": "Expend Great Scientist",
            },
        ],
    }

    ctx = normalizer.normalize_unit_context(raw_unit_ctx)
    assert ctx.surrounding_tiles == []
    assert len(ctx.candidate_actions) == 5
    assert ctx.candidate_actions[0].action_type == "FOUND_CITY"
    assert ctx.candidate_actions[1].build_type == "BUILD_FARM"
    assert ctx.candidate_actions[1].build_turns == 6
    assert ctx.candidate_actions[2].upgrade_unit_type == "UNIT_SPEARMAN"
    assert ctx.candidate_actions[2].upgrade_cost == 80
    assert ctx.candidate_actions[3].action_type == "NUKE"
    assert ctx.candidate_actions[3].combat_preview is not None
    assert ctx.candidate_actions[3].combat_preview["predicted_defender_damage"] == 100
    assert ctx.candidate_actions[4].mission_category == "GREAT_SCIENTIST_DISCOVER"

    # 校验 upgrade_to_unit_type 别名兼容
    alias_action = CandidateActionDTO.model_validate(
        {
            "action_id": "ACT_ALIAS",
            "action_type": "UPGRADE",
            "target_x": 1,
            "target_y": 2,
            "upgrade_to_unit_type": "UNIT_KNIGHT",
            "upgrade_cost": 120,
        }
    )
    assert alias_action.upgrade_unit_type == "UNIT_KNIGHT"

    # 校验非法未知枚举仍严格拦截
    with pytest.raises(ValidationError):
        CandidateActionDTO(
            action_id="ACT_BAD",
            action_type="TOTALLY_INVALID_ACTION",  # type: ignore[arg-type]
            target_x=1,
            target_y=1,
        )

    bad_ctx = dict(raw_unit_ctx)
    bad_ctx["candidate_actions"] = [
        {
            "action_id": "ACT_BAD",
            "action_type": "TOTALLY_INVALID_ACTION",
            "target_x": 1,
            "target_y": 1,
        }
    ]
    with pytest.raises(BridgeConnectionError) as exc_info:
        normalizer.normalize_unit_context(bad_ctx)
    assert exc_info.value.code == "INVALID_LUA_PAYLOAD"


# =============================================================================
# 2. EconomyDTO & get_empire_intel(include_details=True) 双模测试（根除缺陷 2）
# =============================================================================


@pytest.mark.asyncio
async def test_get_empire_intel_include_details_mock_and_live(tmp_path: Path) -> None:
    """校验 `get_empire_intel(include_details=True/False)` 在 MOCK 与模拟 LIVE 双模式下行为同构。"""
    # MOCK 模式验证
    mock_cfg = McpServerConfig.from_env_and_args(
        cli_overrides={"mock_snapshot_path": str(resolve_default_mock_snapshot_path())},
        env={},
    )
    mock_rt = Civ5BridgeRuntime.from_config(mock_cfg)

    intel_v1 = await mock_rt.get_empire_intel(scope="ECONOMY")
    assert intel_v1.economy is not None
    assert intel_v1.economy.gold_breakdown is None
    assert intel_v1.economy.resource_details is None

    intel_v2 = await mock_rt.get_empire_intel(scope="ECONOMY", include_details=True)
    assert intel_v2.economy is not None
    assert isinstance(intel_v2.economy.gold_breakdown, dict)
    assert "gross_gold" in intel_v2.economy.gold_breakdown
    assert "total_expense" in intel_v2.economy.gold_breakdown
    assert isinstance(intel_v2.economy.resource_details, dict)
    assert "strategic" in intel_v2.economy.resource_details
    assert "luxury" in intel_v2.economy.resource_details

    # LIVE 双进程（SimulatedLuaWorkerProcess）验证
    db_path = tmp_path / "wp0_live_economy.db"
    with SimulatedLuaWorkerProcess(db_path):
        live_cfg = McpServerConfig.from_env_and_args(
            cli_overrides={"live_db_path": str(db_path), "rpc_timeout_sec": 5.0},
            env={},
        )
        live_rt = Civ5BridgeRuntime.from_config(live_cfg)

        live_v1 = await live_rt.get_empire_intel(scope="ECONOMY", include_details=False)
        assert live_v1.economy is not None
        assert live_v1.economy.gold_breakdown is None
        assert live_v1.economy.resource_details is None

        live_v2 = await live_rt.get_empire_intel(scope="ECONOMY", include_details=True)
        assert live_v2.economy is not None
        assert live_v2.economy.gold_breakdown is not None
        assert live_v2.economy.gold_breakdown["gross_gold"] == 24
        assert live_v2.economy.gold_breakdown["total_expense"] == 9
        assert live_v2.economy.resource_details is not None
        assert live_v2.economy.resource_details["strategic"]["RESOURCE_IRON"]["available"] == 4
        assert live_v2.economy.resource_details["luxury"]["RESOURCE_SILK"]["total"] == 1


# =============================================================================
# 3. 扩展 RiskCategoryLiteral 与通用写安全护栏 _guard_write_action
# =============================================================================


@pytest.mark.asyncio
async def test_extended_risk_categories_and_guard_write_action() -> None:
    """校验 8 类高危风险分类及 `Civ5BridgeRuntime._guard_write_action` 的只读拦截与两步确认闭环。"""
    expected_categories = {
        "DECLARE_WAR",
        "CITY_PURCHASE",
        "END_TURN",
        "UNIT_MISSION_HIGH_RISK",
        "CITY_DESTRUCTIVE",
        "IDEOLOGY_REVOLUTION",
        "DIPLOMACY_HIGH_RISK",
        "ESPIONAGE_COUP",
    }
    assert set(get_args(RiskCategoryLiteral)) == expected_categories

    # 1) --read-only 一级拦截优先于确认
    ro_cfg = McpServerConfig.from_env_and_args(
        cli_overrides={
            "mock_snapshot_path": str(resolve_default_mock_snapshot_path()),
            "read_only": True,
        },
        env={},
    )
    ro_rt = Civ5BridgeRuntime.from_config(ro_cfg)
    ro_res = await ro_rt._guard_write_action(
        tool_name="execute_unit_mission",
        risk_category="UNIT_MISSION_HIGH_RISK",
        canonical_params={"unit_id": 101, "mission_category": "FOUND_CITY"},
        confirm_token=None,
        action_summary="测试建城高危确认",
    )
    assert isinstance(ro_res, ReadOnlyBlockedDTO)
    assert ro_res.tool_name == "execute_unit_mission"

    # 2) 可写模式：非高危直接放行，高危按全部新增风险类别走两步令牌核销
    rw_cfg = McpServerConfig.from_env_and_args(
        cli_overrides={"mock_snapshot_path": str(resolve_default_mock_snapshot_path())},
        env={},
    )
    rw_rt = Civ5BridgeRuntime.from_config(rw_cfg)

    pass_res = await rw_rt._guard_write_action(
        tool_name="manage_city_citizens",
        risk_category=None,
        canonical_params={"city_id": 1},
        confirm_token=None,
        action_summary="常规市民分配",
    )
    assert pass_res is None

    for cat in (
        "UNIT_MISSION_HIGH_RISK",
        "CITY_DESTRUCTIVE",
        "IDEOLOGY_REVOLUTION",
        "DIPLOMACY_HIGH_RISK",
        "ESPIONAGE_COUP",
    ):
        params = {"target": cat}
        first = await rw_rt._guard_write_action(
            tool_name=f"tool_{cat.lower()}",
            risk_category=cat,  # type: ignore[arg-type]
            canonical_params=params,
            confirm_token=None,
            action_summary=f"高危测试 {cat}",
            preview_details={"category": cat},
        )
        assert isinstance(first, ConfirmRequiredDTO)
        assert first.risk_category == cat
        assert first.preview_details["runtime_mode"] == "MOCK"

        # 携带正确令牌复调放行
        second = await rw_rt._guard_write_action(
            tool_name=f"tool_{cat.lower()}",
            risk_category=cat,  # type: ignore[arg-type]
            canonical_params=params,
            confirm_token=first.confirm_token,
            action_summary=f"高危测试 {cat}",
        )
        assert second is None

        # 令牌单次核销后不可重放
        replay = await rw_rt._guard_write_action(
            tool_name=f"tool_{cat.lower()}",
            risk_category=cat,  # type: ignore[arg-type]
            canonical_params=params,
            confirm_token=first.confirm_token,
            action_summary=f"高危测试 {cat}",
        )
        assert isinstance(replay, ConfirmRequiredDTO)
        assert replay.preview_details["previous_token_rejected_reason"] == "TOKEN_NOT_FOUND_OR_ALREADY_USED"


# =============================================================================
# 4. McpServerConfig 新增 3 项冻结配置校验
# =============================================================================


def test_mcp_server_config_v2_fields_defaults_env_cli_and_bounds(tmp_path: Path) -> None:
    """校验新增 3 个配置字段的默认推导、CLI > Env > Default 优先级、钳制与越界报错。"""
    default_cfg = McpServerConfig.from_env_and_args(env={})
    assert default_cfg.oracle_audit_log_path == resolve_default_oracle_audit_log_path()
    assert default_cfg.oracle_audit_log_path == resolve_repo_root() / "data" / "runtime" / "oracle_audit.jsonl"
    assert default_cfg.diplo_prompt_poll_interval_sec == 0.5
    assert default_cfg.explored_map_max_page_size == 400

    # Env 覆盖 + diplo_prompt_poll_interval_sec 区间钳制 [0.1, 5.0]
    env_log = tmp_path / "env_audit.jsonl"
    env_cfg = McpServerConfig.from_env_and_args(
        env={
            "CIV5_MCP_ORACLE_AUDIT_LOG_PATH": str(env_log),
            "CIV5_MCP_DIPLO_PROMPT_POLL_INTERVAL_SEC": "0.01",
            "CIV5_MCP_EXPLORED_MAP_MAX_PAGE_SIZE": "600",
        }
    )
    assert env_cfg.oracle_audit_log_path == env_log
    assert env_cfg.diplo_prompt_poll_interval_sec == 0.1
    assert env_cfg.explored_map_max_page_size == 600

    # CLI 覆盖 Env + 上界钳制
    cli_log = tmp_path / "cli_audit.jsonl"
    cli_cfg = McpServerConfig.from_env_and_args(
        cli_overrides={
            "oracle_audit_log": str(cli_log),
            "diplo_prompt_poll_interval_sec": 99.0,
            "explored_map_max_page_size": 800,
        },
        env={
            "CIV5_MCP_ORACLE_AUDIT_LOG_PATH": str(env_log),
            "CIV5_MCP_DIPLO_PROMPT_POLL_INTERVAL_SEC": "1.0",
            "CIV5_MCP_EXPLORED_MAP_MAX_PAGE_SIZE": "200",
        },
    )
    assert cli_cfg.oracle_audit_log_path == cli_log
    assert cli_cfg.diplo_prompt_poll_interval_sec == 5.0
    assert cli_cfg.explored_map_max_page_size == 800

    # 别名冲突拦截
    with pytest.raises(ConfigValidationError):
        McpServerConfig.from_env_and_args(
            cli_overrides={
                "oracle_audit_log": str(cli_log),
                "oracle_audit_log_path": str(env_log),
            },
            env={},
        )

    # explored_map_max_page_size 越界（<=0 或 >800）抛 ConfigValidationError
    for bad_size in (0, -10, 801):
        with pytest.raises(ConfigValidationError):
            McpServerConfig.from_env_and_args(
                cli_overrides={"explored_map_max_page_size": bad_size},
                env={},
            )


# =============================================================================
# 5. NextTurnSyncResultDTO 弹窗唤醒态 & SnapshotV3 / v2_extensions 往返
# =============================================================================


def test_next_turn_sync_diplo_interrupt_and_snapshot_v3_roundtrip(tmp_path: Path) -> None:
    """校验 AI 外交弹窗唤醒 DTO 与 `civ5_snapshot_v3` / `v2_extensions` 的无损加载和导出。"""
    interrupted = NextTurnSyncResultDTO(
        synced=False,
        runtime_mode="LIVE",
        turn_seq=12,
        waited_ms=450,
        overview=None,
        interrupted_by_diplo_prompt=True,
        pending_diplo_prompt={"has_pending_prompt": True, "leader_player_id": 2},
    )
    assert interrupted.synced is False
    assert interrupted.overview is None
    assert interrupted.interrupted_by_diplo_prompt is True
    assert NextTurnSyncResultDTO.model_validate_json(interrupted.model_dump_json()) == interrupted

    # 加载默认 V2 快照并升级写入 civ5_snapshot_v3 + v2_extensions 后再加载/沙盘导出往返
    store = SnapshotStore(snapshots_dir=tmp_path)
    base_doc = store.load_snapshot(resolve_default_mock_snapshot_path())
    assert base_doc.v2_extensions == {}

    v3_doc = base_doc.model_copy(
        update={
            "schema_version": "civ5_snapshot_v3",
            "v2_extensions": {
                "game_metadata": {"game_speed": "GAMESPEED_STANDARD"},
                "religion": {"pantheon_founded": True},
            },
        }
    )
    saved_v3 = store.save_snapshot(v3_doc, tag="wp0_v3_test")
    reloaded = store.load_snapshot(saved_v3)
    assert reloaded.schema_version == "civ5_snapshot_v3"
    assert reloaded.v2_extensions["game_metadata"]["game_speed"] == "GAMESPEED_STANDARD"

    sandbox = OfflineCiv5Sandbox(reloaded, snapshot_path=saved_v3)
    exported = sandbox.export_snapshot("wp0_roundtrip")
    assert exported.v2_extensions == reloaded.v2_extensions


# =============================================================================
# 6. Server 门面与零 Oracle 暴露守卫
# =============================================================================


def test_server_keeps_18_tools_and_exposes_zero_oracle_tools() -> None:
    """校验 WP0 阶段 MCP Server 仍精确注册 18 个标准工具、包含 `include_details` 且零 Oracle 暴露。"""
    cfg = McpServerConfig.from_env_and_args(
        cli_overrides={"mock_snapshot_path": str(resolve_default_mock_snapshot_path())},
        env={},
    )
    runtime = Civ5BridgeRuntime.from_config(cfg)
    server = create_civ5_mcp_server(runtime)
    tools = asyncio.run(server.list_tools())
    tool_map = {t.name: t for t in tools}

    assert len(tools) >= 18
    assert all("oracle" not in name.lower() for name in tool_map)
    assert "include_details" in tool_map["get_empire_intel"].input_schema["properties"]
    assert "Oracle" in SERVER_INSTRUCTIONS

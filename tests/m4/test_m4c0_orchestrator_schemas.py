"""M4-C0 阶段 S2（`schemas/orchestrator.py`）核心编排共享 DTO 契约与安全护栏单元测试套件。

模块职责：
    完整覆盖 `M4-C0验收要求.md` 中的 `AC-04` 与 `AC-10`（`schemas/orchestrator.py` 部分）：
    1. `Civ5OrchestratorBaseDTO` 继承 `Civ5BaseDTO` 家族兼容与 `extra="forbid"` 未知键强制拦截；
    2. 全部 15 个领域 `enum.StrEnum` 的字符串行为、JSON 序列化以及 `HighRiskDomainEnum` 与 M2 8 类高危域对齐；
    3. 四大分组全部 30 个编排共享 DTO 的 `model_dump_json()` -> `model_validate_json()` 无损往返；
    4. 7 大关键安全护栏与边界负向拦截：
       - `ImageRefDTO` 与 `GraphMessageRecordDTO.image_ref_ids` 反 Base64 / 反 `data:image/` / 反空白 / 反路径护栏；
       - `AtomicGameCommandDTO` 零 `HighRiskGrantDTO` 授权字段（含 `params` 嵌套拦截）；
       - `TaskPackageDTO` 双轨（`MACRO_ATOMIC` / `TACTICAL_UNIT`）必填交叉校验；
       - `WorkDirectiveDTO.high_risk_grants` 内 `grant_id` 全局唯一校验；
       - `GraphMessageRecordDTO` 的 `role == "tool"` 配对与 `assistant` `tool_calls` 角色约束；
       - `GateInterruptPayloadDTO` 在 `INFRA_FAULT_RECOVERY` 下必填 `failed_source`；
       - `ReadOnlyToolResultDTO` 在 `is_infra_fault=True` 下必填 `fault`；
    5. AST 静态审计 `schemas/orchestrator.py` 模块、全部类与全部函数的中文 docstring 100% 覆盖率及 `__all__` 完整性。
"""

from __future__ import annotations

import ast
from enum import StrEnum
import json
from pathlib import Path
import re
from typing import Any, get_args

import pytest
from pydantic import BaseModel, ValidationError

from civ5_agent_console.schemas.common import Civ5BaseDTO, RiskCategoryLiteral
from civ5_agent_console.schemas.llm import TokenUsageDTO, ToolCallDTO
from civ5_agent_console.schemas import orchestrator as orch
from civ5_agent_console.schemas.orchestrator import (
    AdvisorWakeupReasonEnum,
    AtomicCommandCategoryEnum,
    AtomicGameCommandDTO,
    AutonomyModeEnum,
    ChiefWakeupReasonEnum,
    Civ5OrchestratorBaseDTO,
    CommandExecReceiptDTO,
    DiploExchangeRecordDTO,
    DiploPromptContextDTO,
    FaultSourceNodeEnum,
    GameAdapterFaultDTO,
    GateInterruptPayloadDTO,
    GateKindEnum,
    GateReplyActionEnum,
    GrantEscalationRequestDTO,
    GraphMessageRecordDTO,
    HandoffDocumentDTO,
    HandoffDraftDTO,
    HighRiskDomainEnum,
    HighRiskGrantDTO,
    HumanGateReplyDTO,
    ImageRefDTO,
    MapViewportSpecDTO,
    MicroContingencyActionEnum,
    MicroContingencyDTO,
    MicroContingencyTriggerEnum,
    ModelStepOutcomeDTO,
    PlanAuditReportDTO,
    PlanAuditViolationDTO,
    ReadOnlyToolResultDTO,
    ShortCodeEntityKindEnum,
    ShortCodeEntryDTO,
    StrategicLedgerDTO,
    TacticalOverlayEnum,
    TacticalPostureEnum,
    TailSyncOutcomeDTO,
    TailSyncStatusEnum,
    TaskKindEnum,
    TaskPackageDTO,
    TheaterDirectiveDTO,
    TurnBlockerSummaryDTO,
    TurnMemoryBundleDTO,
    TurnSyncContextDTO,
    UnitSurvivalSnapshotDTO,
    UnitTacticalSnapshotDTO,
    WorkDirectiveDTO,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ORCHESTRATOR_SCHEMA_FILE = (
    PROJECT_ROOT / "src" / "civ5_agent_console" / "schemas" / "orchestrator.py"
)
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")

EXPECTED_15_STRENUMS: tuple[type[StrEnum], ...] = (
    AutonomyModeEnum,
    TacticalOverlayEnum,
    ShortCodeEntityKindEnum,
    HighRiskDomainEnum,
    TaskKindEnum,
    TacticalPostureEnum,
    MicroContingencyTriggerEnum,
    MicroContingencyActionEnum,
    AdvisorWakeupReasonEnum,
    ChiefWakeupReasonEnum,
    GateKindEnum,
    FaultSourceNodeEnum,
    GateReplyActionEnum,
    TailSyncStatusEnum,
    AtomicCommandCategoryEnum,
)


def _assert_json_roundtrip(instance: Civ5OrchestratorBaseDTO) -> None:
    """通用断言助手：验证 DTO 实例属于 `Civ5BaseDTO` 家族、JSON 无损往返相等且拒绝未知字段。"""
    assert isinstance(instance, Civ5OrchestratorBaseDTO)
    assert isinstance(instance, Civ5BaseDTO)

    dumped_json = instance.model_dump_json()
    restored = type(instance).model_validate_json(dumped_json)
    assert restored == instance

    raw_payload = json.loads(dumped_json)
    raw_payload["__unexpected_unknown_field__"] = "forbidden"
    with pytest.raises(ValidationError):
        type(instance).model_validate(raw_payload)


def _build_sample_image_ref(ref_id: str = "img_g01_t45_overview_01") -> ImageRefDTO:
    """构造测试用合法 `ImageRefDTO` 样本。"""
    viewport = MapViewportSpecDTO(
        center_x=14,
        center_y=18,
        radius=0,
        is_full_overview=True,
        zoom_scale=1.0,
        overlays=[
            TacticalOverlayEnum.SHORT_CODE_BADGES,
            TacticalOverlayEnum.THREAT_AND_RANGE,
        ],
        width_px=1600,
        height_px=900,
    )
    return ImageRefDTO(
        image_ref_id=ref_id,
        game_id="game_china_001",
        turn_number=45,
        viewport=viewport,
        sha256="a" * 64,
        byte_size=245760,
        created_at_iso="2026-12-10T18:00:00+08:00",
    )


def test_orchestrator_base_dto_inheritance_and_extra_forbid() -> None:
    """AC-04.1：核验全部编排 DTO 继承 `Civ5OrchestratorBaseDTO(Civ5BaseDTO)` 且严格执行 `extra='forbid'`。"""
    assert issubclass(Civ5OrchestratorBaseDTO, Civ5BaseDTO)
    assert Civ5OrchestratorBaseDTO.model_config.get("extra") == "forbid"
    assert Civ5OrchestratorBaseDTO.model_config.get("populate_by_name") is True

    dto_classes = [
        getattr(orch, name)
        for name in orch.__all__
        if isinstance(getattr(orch, name), type)
        and issubclass(getattr(orch, name), BaseModel)
    ]
    # 1 个基类 + 30 个业务 DTO = 31 个类
    assert len(dto_classes) == 31
    for cls in dto_classes:
        assert issubclass(cls, Civ5OrchestratorBaseDTO), f"{cls.__name__} 未继承 Civ5OrchestratorBaseDTO"
        assert issubclass(cls, Civ5BaseDTO), f"{cls.__name__} 未保持 Civ5BaseDTO 家族兼容"
        assert cls.model_config.get("extra") == "forbid", f"{cls.__name__} 未锁定 extra='forbid'"

    # 基类自身直接拒绝未知键
    with pytest.raises(ValidationError):
        Civ5OrchestratorBaseDTO.model_validate({"unknown_key": 123})


def test_all_15_orchestrator_strenums_and_m2_risk_domain_alignment() -> None:
    """AC-04.2：核验全部 15 个编排枚举均为标准库 `StrEnum`，且 `HighRiskDomainEnum` 完整对齐 M2 8 类高危域。"""
    exported_enums = [
        getattr(orch, name)
        for name in orch.__all__
        if isinstance(getattr(orch, name), type) and issubclass(getattr(orch, name), StrEnum)
    ]
    assert len(exported_enums) == 15
    assert set(exported_enums) == set(EXPECTED_15_STRENUMS)

    for enum_cls in EXPECTED_15_STRENUMS:
        members = list(enum_cls)
        assert len(members) >= 2, f"{enum_cls.__name__} 枚举成员不应少于 2 个"
        for member in members:
            assert isinstance(member, str)
            assert isinstance(member, StrEnum)
            assert json.loads(json.dumps(member)) == member.value

    # 核心对齐断言：HighRiskDomainEnum 必须与 schemas.common.RiskCategoryLiteral 的 8 类完全一致
    m2_risk_categories = set(get_args(RiskCategoryLiteral))
    m4_high_risk_domains = {member.value for member in HighRiskDomainEnum}
    assert len(m4_high_risk_domains) == 8
    assert m4_high_risk_domains == m2_risk_categories

    # 专项核验五大闸门场景、四态收尾同步及崩溃恢复唤醒原因存在
    assert {m.value for m in GateKindEnum} == {
        "DIRECTIVE_APPROVAL",
        "MODEL_QUESTION",
        "GRANT_ESCALATION",
        "AI_DIPLO_PROMPT",
        "INFRA_FAULT_RECOVERY",
    }
    assert {m.value for m in TailSyncStatusEnum} == {
        "NEXT_TURN_READY",
        "DIPLO_PROMPT_INTERRUPTED",
        "BLOCKED_NOT_ENDED",
        "WAIT_HEARTBEAT_TIMEOUT",
    }
    assert AdvisorWakeupReasonEnum.CRASH_RECOVERY_RESYNC == "CRASH_RECOVERY_RESYNC"
    assert ChiefWakeupReasonEnum.CRASH_RECOVERY_RESYNC == "CRASH_RECOVERY_RESYNC"


def test_shortcode_entity_id_schema() -> None:
    """核验对外契约要求必填字符串，避免调用方继续传入数字 ID。"""
    schema = ShortCodeEntryDTO.model_json_schema()
    assert schema["properties"]["entity_id"]["type"] == "string"
    assert "entity_id" in schema["required"]


@pytest.mark.parametrize(
    ("short_code", "kind", "entity_id"),
    [
        ("U1", ShortCodeEntityKindEnum.OUR_UNIT, "0:101:SCOUT"),
        ("U2", ShortCodeEntityKindEnum.OUR_UNIT, "0:102:COMPOSITE_BOWMAN"),
        ("E1", ShortCodeEntityKindEnum.ENEMY_UNIT, "63:501:BARBARIAN_ARCHER"),
        ("U1", ShortCodeEntityKindEnum.OUR_UNIT, "0:101:ARCHER->COMPOSITE_BOWMAN"),
        ("C1", ShortCodeEntityKindEnum.OUR_CITY, "0:1(7)"),
        ("X1", ShortCodeEntityKindEnum.ENEMY_CITY, "2:8192(5)"),
        ("X1", ShortCodeEntityKindEnum.ENEMY_CITY, "2:8192(?)"),
        ("S1", ShortCodeEntityKindEnum.CITY_STATE, "CUL:22(6)"),
        ("S2", ShortCodeEntityKindEnum.CITY_STATE, "MAR:23(?)"),
        ("S3", ShortCodeEntityKindEnum.CITY_STATE, "UNK:24(?)"),
    ],
)
def test_shortcode_entity_id_roundtrip(
    short_code: str, kind: ShortCodeEntityKindEnum, entity_id: str
) -> None:
    """验证五类标识原样往返，确保升级箭头和未知人口等信息可供查询。"""
    entry = ShortCodeEntryDTO(short_code=short_code, entity_kind=kind, entity_id=entity_id)
    assert entry.entity_id == entity_id
    _assert_json_roundtrip(entry)


@pytest.mark.parametrize(
    "entity_id",
    [
        101, 0, True, False, b"0:101:SCOUT", None, 1.5, [], {},
        "", "   ", " 0:101:SCOUT", "0:101:SCOUT ", "0:101:COMPOSITE BOWMAN",
        "0:101:\tSCOUT", "0:101:\nSCOUT", "0:101:\rSCOUT", "0:101:\u3000SCOUT",
    ],
)
def test_shortcode_rejects_invalid_entity_id(entity_id: Any) -> None:
    """拒绝非字符串、空串和任意位置的空白，确保媒体层能统一捕获校验异常。"""
    with pytest.raises(ValidationError, match="entity_id"):
        ShortCodeEntryDTO(short_code="U1", entity_kind=ShortCodeEntityKindEnum.OUR_UNIT, entity_id=entity_id)


def test_media_shortcode_and_turn_sync_dtos_roundtrip() -> None:
    """AC-04.3（分组 A）：核验媒体视口、`ImageRefDTO`、短码条目、存活快照、回合同步与单位战术快照 JSON 无损往返。"""
    image_ref = _build_sample_image_ref()
    _assert_json_roundtrip(image_ref.viewport)
    _assert_json_roundtrip(image_ref)

    sc_unit = ShortCodeEntryDTO(
        short_code="U1",
        entity_id="0:101:COMPOSITE_BOWMAN",
        entity_kind=ShortCodeEntityKindEnum.OUR_UNIT,
        display_name="第1复合弓手",
        x=14,
        y=18,
        owner_player_id=0,
    )
    sc_enemy = ShortCodeEntryDTO(
        short_code="E1",
        entity_id="2:501:HORSE_ARCHER",
        entity_kind=ShortCodeEntityKindEnum.ENEMY_UNIT,
        display_name="匈奴骑射手",
        x=16,
        y=17,
        owner_player_id=2,
    )
    _assert_json_roundtrip(sc_unit)

    survival = UnitSurvivalSnapshotDTO(
        unit_id=101,
        short_code="U1",
        unit_type="UNIT_COMPOSITE_BOWMAN",
        hp=78,
        max_hp=100,
        x=14,
        y=18,
        alive=True,
    )
    dead_survival = UnitSurvivalSnapshotDTO(
        unit_id=102,
        short_code="U2",
        unit_type="UNIT_SCOUT",
        hp=0,
        max_hp=100,
        alive=False,
    )
    _assert_json_roundtrip(survival)
    _assert_json_roundtrip(dead_survival)

    sync_ctx = TurnSyncContextDTO(
        game_id="game_china_001",
        turn_number=45,
        turn_seq=910,
        overview_image_ref=image_ref,
        short_code_table_md="| 短码 | 名称 | 坐标 |\n|---|---|---|\n| U1 | 第1复合弓手 | (14,18) |",
        short_codes=[sc_unit, sc_enemy],
        scalar_digest="T45 | 金币 265 (+15) | 科研 青铜器(2T) | 快乐 +9",
        survival_snapshot=[survival, dead_survival],
    )
    _assert_json_roundtrip(sync_ctx)
    restored_sync = TurnSyncContextDTO.model_validate_json(sync_ctx.model_dump_json())
    entity_ids = [entry.entity_id for entry in restored_sync.short_codes]
    assert entity_ids == ["0:101:COMPOSITE_BOWMAN", "2:501:HORSE_ARCHER"]
    assert all(type(entity_id) is str for entity_id in entity_ids)

    tactical_snap = UnitTacticalSnapshotDTO(
        unit_ref="U1",
        resolved_unit_id=101,
        short_code="U1",
        unit_context_payload={"moves_left": 2.0, "candidate_actions": [{"action_type": "RANGE_ATTACK"}]},
        path_previews=[{"target_x": 15, "target_y": 18, "eta_turns": 1}],
        visible_enemy_count=1,
    )
    _assert_json_roundtrip(tactical_snap)

    # 边界负向：hp=0 但 alive=True 或 zoom_scale 为 NaN/Inf 应拦截
    with pytest.raises(ValidationError):
        UnitSurvivalSnapshotDTO(unit_id=103, unit_type="UNIT_WARRIOR", hp=0, alive=True)
    with pytest.raises(ValidationError):
        MapViewportSpecDTO(zoom_scale=float("inf"))


def test_directive_handoff_ledger_and_task_package_dtos_roundtrip() -> None:
    """AC-04.3（分组 B）：核验高危授权、工作文书、两段式交接、长期账本、双轨任务包、预审报告与越权申请单无损往返。"""
    grant_buy = HighRiskGrantDTO(
        grant_id="grant_t45_buy_walls",
        domain=HighRiskDomainEnum.CITY_PURCHASE,
        target_refs=["C1", 8192],
        max_gold_cost=300,
        max_uses=1,
        rationale="前线阿提拉兵临城下，急购城墙保首都",
        expires_turn=45,
    )
    _assert_json_roundtrip(grant_buy)

    theater = TheaterDirectiveDTO(
        theater_id="north_front",
        priority=1,
        involved_refs=["U1", "C1", "E1"],
        directive_text="依托北河北岸丘陵卡位集火敌先头骑射手，首都紧急购置城墙",
    )
    _assert_json_roundtrip(theater)

    directive = WorkDirectiveDTO(
        turn_number=45,
        commander_intent_summary="北线稳守反击消耗匈奴机动兵力，内政优先保障首都城防",
        theater_directives=[theater],
        redline_constraints=["严禁主力过河孤军深入黑雾", "国库保留至少 50 金应急"],
        high_risk_grants=[grant_buy],
    )
    _assert_json_roundtrip(directive)

    draft = HandoffDraftDTO(
        from_turn=45,
        long_term_strategy="走传统四城科技胜利路线，中期诸葛弩成型后反推匈奴分城",
        active_operations=["北河防线阻击战", "分城上海图书馆建设"],
        unresolved_threats=["匈奴主力攻城槌可能在东北迷雾集结"],
        ledger_patch_notes="匈奴保持敌对防备态势",
    )
    _assert_json_roundtrip(draft)

    diplo_rec = DiploExchangeRecordDTO(
        other_player_ref=2,
        prompt_summary="匈奴阿提拉索取 100 金币",
        decision_action="REFUSE_DEMAND",
        decision_reason="已完成城墙防备，拒绝屈服勒索",
        executed_ok=True,
    )
    _assert_json_roundtrip(diplo_rec)

    handoff_doc = HandoffDocumentDTO(
        game_id="game_china_001",
        from_turn=45,
        long_term_strategy=draft.long_term_strategy,
        active_operations=draft.active_operations,
        unresolved_threats=draft.unresolved_threats,
        chief_tactical_notes="U1 集火击伤 E1，首都城墙已买断落成",
        tier3_execution_summary="完成 2 个任务包（1 宏买断 + 1 战术射击），0 伤亡",
        diplo_records=[diplo_rec],
        finalized_at_iso="2026-12-10T18:05:00+08:00",
    )
    _assert_json_roundtrip(handoff_doc)

    ledger = StrategicLedgerDTO(
        game_id="game_china_001",
        updated_turn=45,
        victory_route="SCIENCE",
        diplomatic_postures={"匈奴": "HOSTILE_DEFEND", "巴比伦": "FRIENDLY_DOF"},
        milestones=["T32 建立分城上海", "T45 首都购置城墙"],
        open_long_term_goals=["研发机械解锁诸葛弩", "维持国家学院按时开工"],
    )
    _assert_json_roundtrip(ledger)

    memory_bundle = TurnMemoryBundleDTO(
        strategic_ledger=ledger,
        last_turn_handoff=handoff_doc,
        recent_turn_summaries=["T43: 发现匈奴前哨", "T44: 北撤复合弓手卡住丘陵"],
    )
    _assert_json_roundtrip(memory_bundle)
    _assert_json_roundtrip(TurnMemoryBundleDTO())  # 首回合空基线

    contingency = MicroContingencyDTO(
        trigger=MicroContingencyTriggerEnum.PRIMARY_TARGET_ELIMINATED,
        action=MicroContingencyActionEnum.FORTIFY_IN_PLACE,
        hp_threshold=40,
    )
    coord_contingency = MicroContingencyDTO(
        trigger=MicroContingencyTriggerEnum.TARGET_TILE_OCCUPIED,
        action=MicroContingencyActionEnum.MOVE_FALLBACK_TILE,
        fallback_x=13,
        fallback_y=18,
    )
    _assert_json_roundtrip(contingency)
    _assert_json_roundtrip(coord_contingency)

    macro_cmd = AtomicGameCommandDTO(
        command_id="cmd_t45_01",
        category=AtomicCommandCategoryEnum.CITY_PURCHASE,
        mcp_tool_name="purchase_city_asset",
        actor_ref="C1",
        params={"asset_kind": "BUILDING", "item_type": "BUILDING_WALLS", "yield_type": "GOLD"},
    )
    _assert_json_roundtrip(macro_cmd)

    macro_pkg = TaskPackageDTO(
        task_id="task_macro_walls",
        execution_order=1,
        task_kind=TaskKindEnum.MACRO_ATOMIC,
        actor_refs=["C1"],
        intent="首都立即金币买断城墙提升城防与远程反击能力",
        dependency_group="grp_city_defense",
        macro_command=macro_cmd,
        expected_grant_ids=["grant_t45_buy_walls"],
    )
    tactical_pkg = TaskPackageDTO(
        task_id="task_unit_u1_fire",
        execution_order=2,
        task_kind=TaskKindEnum.TACTICAL_UNIT,
        actor_refs=["U1"],
        intent="复合弓手在丘陵远程射击削弱敌骑射手 E1",
        tactical_posture=TacticalPostureEnum.DEFENSIVE_HOLD,
        guardrails=["禁止下丘陵进入平原开阔地"],
        dependency_group="grp_north_fire",
        depends_on_groups=["grp_city_defense"],
        micro_contingencies=[contingency, coord_contingency],
    )
    _assert_json_roundtrip(macro_pkg)
    _assert_json_roundtrip(tactical_pkg)

    violation = PlanAuditViolationDTO(
        task_id="task_unauth_war",
        violation_code="MISSING_HIGH_RISK_GRANT",
        missing_grant_domain=HighRiskDomainEnum.DECLARE_WAR,
        detail="任务尝试向城邦 S1 宣战，但本回合 WorkDirective 未包含 DECLARE_WAR 授权",
    )
    _assert_json_roundtrip(violation)

    report_pass = PlanAuditReportDTO(
        passed=True,
        violations=[],
        checked_task_count=2,
        summary="全部 2 项任务包静态配额与拓扑依赖核查通过",
    )
    report_fail = PlanAuditReportDTO(
        passed=False,
        violations=[violation],
        checked_task_count=3,
        summary="拦截 1 项未授权宣战任务",
    )
    _assert_json_roundtrip(report_pass)
    _assert_json_roundtrip(report_fail)

    escalation_req = GrantEscalationRequestDTO(
        request_id="esc_t45_01",
        task_id="task_buy_archer",
        requested_domain=HighRiskDomainEnum.CITY_PURCHASE,
        target_refs=["C1"],
        reason="北线敌军数量超预期，需额外花费 200 金增购一队弓箭手协防",
        proposed_grant=HighRiskGrantDTO(
            grant_id="grant_t45_buy_archer_extra",
            domain=HighRiskDomainEnum.CITY_PURCHASE,
            target_refs=["C1"],
            max_gold_cost=220,
            max_uses=1,
            rationale="紧急补防北线缺口",
        ),
    )
    _assert_json_roundtrip(escalation_req)


def test_receipts_blockers_tail_sync_and_gate_dtos_roundtrip() -> None:
    """AC-04.3（分组 C & D）：核验游戏回执、只读回执、清障、收尾同步、隔离消息轨、模型输出与人类闸门无损往返。"""
    fault = GameAdapterFaultDTO(
        code="MCP_CONFIRM_TIMEOUT",
        message="发送二次确认令牌后等待 civ5-mcp 响应超时，写副作用状态未知",
        tool_name="purchase_city_asset",
        retryable=True,
        confirmation_sent=True,
        details={"timeout_sec": 15.0},
    )
    _assert_json_roundtrip(fault)

    receipt = CommandExecReceiptDTO(
        command_id="cmd_t45_01",
        ok=True,
        side_effect_committed=True,
        confirm_token_auto_consumed=True,
        summary="北京成功花费 300 金币购买城墙",
        delta_observation={"newly_revealed_tiles_count": 0, "newly_spotted_count": 0},
        derived_pending_prompts=[],
        new_turn_seq=911,
    )
    _assert_json_roundtrip(receipt)

    img_ref = _build_sample_image_ref("img_g01_t45_local_zoom_02")
    ro_ok = ReadOnlyToolResultDTO(
        call_id="call_zoom_01",
        tool_name="inspect_local_map",
        ok=True,
        content_text="已渲染北线 (14,18) 半径 4 局部威胁高亮态势图",
        new_image_ref=img_ref,
        local_short_codes=[
            ShortCodeEntryDTO(
                short_code="U1",
                entity_id="0:101:COMPOSITE_BOWMAN",
                entity_kind=ShortCodeEntityKindEnum.OUR_UNIT,
                display_name="第1复合弓手",
                x=14,
                y=18,
            )
        ],
        is_infra_fault=False,
    )
    ro_fault = ReadOnlyToolResultDTO(
        call_id="call_zoom_02",
        tool_name="inspect_local_map",
        ok=False,
        content_text="MCP 管道连接中断",
        is_infra_fault=True,
        fault=fault,
    )
    _assert_json_roundtrip(ro_ok)
    restored_result = ReadOnlyToolResultDTO.model_validate_json(ro_ok.model_dump_json())
    local_id = restored_result.local_short_codes[0].entity_id
    assert local_id == "0:101:COMPOSITE_BOWMAN"
    assert type(local_id) is str
    _assert_json_roundtrip(ro_fault)

    blocker = TurnBlockerSummaryDTO(
        blocker_type="ENDTURN_BLOCKING_PRODUCTION",
        entity_ref="C2",
        description="分城上海尚未指定本回合生产项目",
        requires_human_or_tier1=False,
    )
    _assert_json_roundtrip(blocker)

    diplo_ctx = DiploPromptContextDTO(
        prompt_id="diplo_t45_attila_01",
        from_player_ref=2,
        prompt_type="DEAL_OFFER",
        offer_summary="匈奴提议双方互开边境",
        available_responses=["ACCEPT_DEAL", "REJECT_DEAL", "COUNTER_DEAL"],
        raw_detail={"from_leader": "阿提拉"},
    )
    _assert_json_roundtrip(diplo_ctx)

    tail_next = TailSyncOutcomeDTO(
        status=TailSyncStatusEnum.NEXT_TURN_READY,
        new_turn_number=46,
        new_turn_seq=925,
        message="已顺利推进至第 46 回合",
    )
    tail_diplo = TailSyncOutcomeDTO(
        status=TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED,
        new_turn_number=45,
        new_turn_seq=918,
        diplo_prompt=diplo_ctx,
        message="AI 回合捕获匈奴外交来访弹窗",
    )
    _assert_json_roundtrip(tail_next)
    _assert_json_roundtrip(tail_diplo)

    tool_call = ToolCallDTO(
        call_id="call_zoom_01",
        tool_name="inspect_local_map",
        arguments={"center_x": 14, "center_y": 18, "radius": 4},
        raw_arguments_json='{"center_x": 14, "center_y": 18, "radius": 4}',
    )
    msg_user = GraphMessageRecordDTO(
        role="user",
        content="请评估第 45 回合北线态势并提交工作文书",
        image_ref_ids=["img_g01_t45_overview_01"],
    )
    msg_assistant = GraphMessageRecordDTO(
        role="assistant",
        content="我先查看北线局部威胁范围",
        tool_calls=[tool_call],
    )
    msg_tool = GraphMessageRecordDTO(
        role="tool",
        content="局部态势图已生成",
        image_ref_ids=["img_g01_t45_local_zoom_02"],
        tool_call_id="call_zoom_01",
        tool_name="inspect_local_map",
    )
    _assert_json_roundtrip(msg_user)
    _assert_json_roundtrip(msg_assistant)
    _assert_json_roundtrip(msg_tool)

    step_outcome = ModelStepOutcomeDTO(
        content="",
        thinking_content="北线有一支敌骑射手，需先观察射程覆盖",
        tool_calls=[tool_call],
        stop_reason="TOOL_CALLS",
        cancelled=False,
        folded_messages=[msg_user],
        usage=TokenUsageDTO(
            prompt_tokens=1800,
            completion_tokens=120,
            thinking_tokens=80,
            total_tokens=2000,
        ),
        cached_tokens=1500,
        provider_id="openai:deepseek",
        latency_ms=840,
    )
    _assert_json_roundtrip(step_outcome)

    gate_fault_payload = GateInterruptPayloadDTO(
        interrupt_id="gate_t45_fault_01",
        gate_kind=GateKindEnum.INFRA_FAULT_RECOVERY,
        turn_number=45,
        title="Tier 3 执行中途遇到 MCP 确认超时故障",
        summary="买断城墙二次确认已发出但响应超时，关联授权已冻结，请检查连接后选择重试恢复",
        options=["RETRY_FAILED_NODE", "ABORT_SESSION"],
        failed_source=FaultSourceNodeEnum.TIER3_EXECUTOR,
        fault_detail=fault,
        metadata={"frozen_grant_ids": ["grant_t45_buy_walls"]},
    )
    _assert_json_roundtrip(gate_fault_payload)

    gate_reply = HumanGateReplyDTO(
        interrupt_id="gate_t45_fault_01",
        action=GateReplyActionEnum.RETRY_FAILED_NODE,
        selected_option_index=0,
        comment="已确认游戏进程连接恢复，并热切换备用模型",
        target_model_spec="api:deepseek:deepseek-chat@medium",
    )
    _assert_json_roundtrip(gate_reply)


@pytest.mark.parametrize(
    "bad_ref_id",
    [
        "",
        "   ",
        "img ref with space",
        " img_leading_space",
        "img_trailing_newline\n",
        "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAUA",
        "DATA:IMAGE/JPEG;BASE64,/9j/4AAQSkZJRg==",
        "C:\\Users\\Chen\\map.png",
        "/tmp/runtime/turn_45/overview.png",
        "runtime/overview.png",
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ",
        "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7",
        "UklGRh4AAABXRUJQVlA4TBEAAAAvAAAAAAfQ//73v/+BiOh/AAA=",
        "dGVzdF9iYXNlNjRfcGFkZGluZw==",
        "a" * 64,  # 64+ 字符无分隔符疑似裸编码串
        "img_" + ("x" * 130),  # 超过 128 字符上限
    ],
)
def test_image_ref_anti_base64_and_path_guardrails(bad_ref_id: str) -> None:
    """AC-04.4（护栏 1）：`ImageRefDTO` 与 `GraphMessageRecordDTO.image_ref_ids` 严格拦截 Base64/路径/空白载荷。"""
    viewport = MapViewportSpecDTO()

    with pytest.raises(ValidationError):
        ImageRefDTO(
            image_ref_id=bad_ref_id,
            game_id="game_01",
            turn_number=1,
            viewport=viewport,
        )

    with pytest.raises(ValidationError):
        GraphMessageRecordDTO(
            role="user",
            content="附图分析",
            image_ref_ids=["img_valid_01", bad_ref_id],
        )


def test_image_ref_sha256_also_blocks_base64_smuggling() -> None:
    """AC-04.4 补充：防止通过 `ImageRefDTO.sha256` 字段偷塞非十六进制 Base64 数据。"""
    with pytest.raises(ValidationError):
        ImageRefDTO(
            image_ref_id="img_valid_01",
            game_id="game_01",
            turn_number=1,
            viewport=MapViewportSpecDTO(),
            sha256="data:image/png;base64,iVBORw0KGgo=",
        )


def test_atomic_command_zero_grant_and_task_package_dual_track_guardrails() -> None:
    """AC-04.4（护栏 2/3/4）：核验 `AtomicGameCommandDTO` 零授权字段、`TaskPackageDTO` 双轨必填与 `grant_id` 唯一性。"""
    # 1. AtomicGameCommandDTO 字段集合显式不含任何 grant / high_risk_grant 字段
    for field_name, field_info in AtomicGameCommandDTO.model_fields.items():
        assert "grant" not in field_name.lower()
        assert "HighRiskGrantDTO" not in str(field_info.annotation)

    sample_grant = HighRiskGrantDTO(
        grant_id="g_war_1",
        domain=HighRiskDomainEnum.DECLARE_WAR,
        target_refs=[2],
    )

    # 尝试向 AtomicGameCommandDTO 传入顶层 grant 或 high_risk_grant 必须抛 ValidationError
    for illegal_key in ("grant", "high_risk_grant", "high_risk_grants"):
        payload: dict[str, Any] = {
            "command_id": "cmd_01",
            "category": "DIPLOMACY_DEAL_AND_ACTION",
            "mcp_tool_name": "execute_diplomacy_action",
            illegal_key: sample_grant.model_dump(),
        }
        with pytest.raises(ValidationError):
            AtomicGameCommandDTO.model_validate(payload)

    # 尝试将 HighRiskGrantDTO 实例夹带在 params 嵌套结构中同样必须拦截
    with pytest.raises(ValidationError):
        AtomicGameCommandDTO(
            command_id="cmd_02",
            category=AtomicCommandCategoryEnum.DIPLOMACY_DEAL_AND_ACTION,
            mcp_tool_name="execute_diplomacy_action",
            params={"nested": [sample_grant]},
        )

    # 尝试将序列化后的授权字典（含显式键名、驼峰变形、无外层键名列表嵌套、剔除 grant_id 的结构指纹及 JSON 字符串）塞入 params 同样必须全部拦截
    serialized_smuggling_cases: list[dict[str, Any]] = [
        {"high_risk_grant": sample_grant.model_dump()},
        {"highRiskGrant": sample_grant.model_dump()},
        {"nested": [sample_grant.model_dump()]},
        {"meta": {"grant_id": "g_war_1"}},
        {"payload": [{"domain": "DECLARE_WAR", "target_refs": [2], "max_uses": 1}]},
        {"raw_json": sample_grant.model_dump_json()},
    ]
    for smuggled_params in serialized_smuggling_cases:
        with pytest.raises(ValidationError):
            AtomicGameCommandDTO(
                command_id="cmd_02_dict",
                category=AtomicCommandCategoryEnum.DIPLOMACY_DEAL_AND_ACTION,
                mcp_tool_name="execute_diplomacy_action",
                params=smuggled_params,
            )
        raw_cmd_json = json.dumps(
            {
                "command_id": "cmd_02_json",
                "category": "DIPLOMACY_DEAL_AND_ACTION",
                "mcp_tool_name": "execute_diplomacy_action",
                "params": smuggled_params,
            }
        )
        with pytest.raises(ValidationError):
            AtomicGameCommandDTO.model_validate_json(raw_cmd_json)

    # 确认常规合法的 M2 MCP 写工具嵌套参数（如外交交易条目、单位坐标）正常放行不受误伤
    valid_deal_cmd = AtomicGameCommandDTO(
        command_id="cmd_03_valid",
        category=AtomicCommandCategoryEnum.DIPLOMACY_DEAL_AND_ACTION,
        mcp_tool_name="propose_peace_or_deal",
        target_ref=2,
        params={
            "evaluate_only": False,
            "our_items": [{"item_type": "GOLD", "amount": 50}],
            "their_items": [{"item_type": "OPEN_BORDERS"}],
        },
    )
    _assert_json_roundtrip(valid_deal_cmd)

    # 2. TaskPackageDTO 双轨必填交叉校验
    with pytest.raises(ValidationError):
        TaskPackageDTO(
            task_id="bad_macro_missing_cmd",
            task_kind=TaskKindEnum.MACRO_ATOMIC,
            intent="缺少 macro_command 的非法宏任务包",
            macro_command=None,
        )

    with pytest.raises(ValidationError):
        TaskPackageDTO(
            task_id="bad_tactical_empty_actors",
            task_kind=TaskKindEnum.TACTICAL_UNIT,
            actor_refs=[],
            intent="缺少 actor_refs 的非法战术单位任务包",
        )

    # 3. WorkDirectiveDTO 强制校验 high_risk_grants 内 grant_id 唯一
    dup_grant_a = HighRiskGrantDTO(
        grant_id="dup_grant_01",
        domain=HighRiskDomainEnum.CITY_PURCHASE,
        target_refs=["C1"],
    )
    dup_grant_b = HighRiskGrantDTO(
        grant_id="dup_grant_01",
        domain=HighRiskDomainEnum.DECLARE_WAR,
        target_refs=[2],
    )
    with pytest.raises(ValidationError):
        WorkDirectiveDTO(
            turn_number=10,
            commander_intent_summary="测试重复授权 ID 拦截",
            high_risk_grants=[dup_grant_a, dup_grant_b],
        )


def test_message_pairing_gate_fault_source_and_readonly_fault_guardrails() -> None:
    """AC-04.4（护栏 5/6/7）：核验消息角色配平、故障恢复闸门必填 `failed_source` 与只读故障回执必填 `fault`。"""
    sample_call = ToolCallDTO(call_id="c1", tool_name="get_turn_overview")

    # 护栏 5：GraphMessageRecordDTO role == "tool" 缺 tool_call_id 或空白必须拦截
    with pytest.raises(ValidationError):
        GraphMessageRecordDTO(role="tool", content="回执正文", tool_call_id=None)
    with pytest.raises(ValidationError):
        GraphMessageRecordDTO(role="tool", content="回执正文", tool_call_id="   ")

    # 非 assistant 角色携带 tool_calls 必须拦截
    for non_assistant_role in ("system", "user", "tool"):
        with pytest.raises(ValidationError):
            GraphMessageRecordDTO(
                role=non_assistant_role,  # type: ignore[arg-type]
                content="非法携带 tool_calls",
                tool_calls=[sample_call],
                tool_call_id="c1" if non_assistant_role == "tool" else None,
            )

    # 护栏 6：GateInterruptPayloadDTO 当 gate_kind == INFRA_FAULT_RECOVERY 时必含 failed_source
    with pytest.raises(ValidationError):
        GateInterruptPayloadDTO(
            interrupt_id="gate_missing_src",
            gate_kind=GateKindEnum.INFRA_FAULT_RECOVERY,
            turn_number=12,
            title="模型连接失败",
            failed_source=None,
        )

    # 非故障恢复闸门允许 failed_source 为 None
    normal_gate = GateInterruptPayloadDTO(
        interrupt_id="gate_directive_ok",
        gate_kind=GateKindEnum.DIRECTIVE_APPROVAL,
        turn_number=12,
        title="请审批第 12 回合工作文书",
        failed_source=None,
    )
    assert normal_gate.failed_source is None

    # 护栏 7：ReadOnlyToolResultDTO 当 is_infra_fault is True 时必含非空 fault
    with pytest.raises(ValidationError):
        ReadOnlyToolResultDTO(
            call_id="call_01",
            tool_name="get_city_detail",
            ok=False,
            content_text="MCP 断连",
            is_infra_fault=True,
            fault=None,
        )

    # 额外交叉自洽护栏：TailSyncOutcomeDTO DIPLO_PROMPT_INTERRUPTED 必带 diplo_prompt；MicroContingencyDTO 坐标成对
    with pytest.raises(ValidationError):
        TailSyncOutcomeDTO(status=TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED, diplo_prompt=None)
    with pytest.raises(ValidationError):
        MicroContingencyDTO(
            trigger=MicroContingencyTriggerEnum.TARGET_TILE_OCCUPIED,
            action=MicroContingencyActionEnum.MOVE_FALLBACK_TILE,
            fallback_x=10,
            fallback_y=None,
        )


def test_orchestrator_schema_module_100_percent_chinese_docstrings_and_all_exports() -> None:
    """AC-10：AST 审计 `schemas/orchestrator.py` 模块、全部类与全部函数 100% 具备中文 docstring 且 `__all__` 无遗漏无重复。"""
    assert ORCHESTRATOR_SCHEMA_FILE.is_file()
    source = ORCHESTRATOR_SCHEMA_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(ORCHESTRATOR_SCHEMA_FILE))

    mod_doc = ast.get_docstring(tree)
    assert mod_doc and _CJK_CHAR_RE.search(mod_doc), "模块级 docstring 缺失或不含中文说明"

    missing_or_non_chinese: list[str] = []
    top_public_classes: list[str] = []

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            if not node.name.startswith("_"):
                top_public_classes.append(node.name)
            cls_doc = ast.get_docstring(node)
            if not cls_doc or not _CJK_CHAR_RE.search(cls_doc):
                missing_or_non_chinese.append(f"class {node.name}")
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    fn_doc = ast.get_docstring(item)
                    if not fn_doc or not _CJK_CHAR_RE.search(fn_doc):
                        missing_or_non_chinese.append(f"method {node.name}.{item.name}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn_doc = ast.get_docstring(node)
            if not fn_doc or not _CJK_CHAR_RE.search(fn_doc):
                missing_or_non_chinese.append(f"function {node.name}")

    assert not missing_or_non_chinese, (
        "以下类或函数缺少中文 docstring:\n" + "\n".join(missing_or_non_chinese)
    )

    # 核验 __all__ 无重复且完整覆盖全部 46 个公开枚举与 DTO 类（1 基类 + 15 StrEnum + 30 DTO）
    assert len(orch.__all__) == len(set(orch.__all__)), "__all__ 存在重复导出项"
    assert len(orch.__all__) == 46
    assert set(orch.__all__) == set(top_public_classes)
    for name in orch.__all__:
        assert hasattr(orch, name), f"__all__ 声明的符号 {name} 在模块中不存在"

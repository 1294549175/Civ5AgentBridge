"""M4-C0（阶段 S3）`schemas/jev.py`、`schemas/events.py` 与 `schemas/__init__.py` 自动化测试套件。

模块职责：
    完整覆盖 `M4-C0验收要求.md` 的以下核心条款：
    - `AC-05`：`schemas/jev.py` 协议版本常量、4 个 `StrEnum`、8 个核心 DTO、开放非空有限标量特征护栏
      （支持 1/14/18/24 维等任意正整数维度，拦截空字典/空白键/`NaN`/`Inf`/嵌套容器/`None`）、
      崩溃防重放标记、三态授权互斥与置信度边界测试；
    - `AC-06`：`schemas/events.py` 2 个 `StrEnum`、3 个控制状态 DTO、8 个下行事件子载荷 DTO 与
      顶层 `OrchestratorEventDTO` 关键控制标记强校验（`GATE_INTERRUPTED`/`INFRA_FAULT` 禁置 `False`），
      以及 `schemas/__init__.py` 零破坏增量导出与零重复对象同一性核验；
    - `AC-10`：`schemas/jev.py` 与 `schemas/events.py` 模块及全部公开类/方法 100% 中文 docstring 抽检。
"""

from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping
from enum import StrEnum
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from civ5_agent_console import schemas
from civ5_agent_console.schemas import (
    actions as actions_mod,
    bridge as bridge_mod,
    city_gov as city_gov_mod,
    common as common_mod,
    diplomacy as diplomacy_mod,
    domestic as domestic_mod,
    events as events_mod,
    game_state as game_state_mod,
    jev as jev_mod,
    llm as llm_mod,
    orchestrator as orchestrator_mod,
    world_map as world_map_mod,
    world_systems as world_systems_mod,
)
from civ5_agent_console.schemas.common import Civ5BaseDTO
from civ5_agent_console.schemas.events import (
    GateInterruptedPayloadDTO,
    InfraFaultPayloadDTO,
    LlmStreamChunkPayloadDTO,
    MapImageReadyPayloadDTO,
    OrchestratorEventDTO,
    OrchestratorEventTypeEnum,
    PhaseChangedPayloadDTO,
    PlayerDelegationDTO,
    SessionRunStateEnum,
    SessionStatusDTO,
    SystemNoticePayloadDTO,
    Tier3ProgressPayloadDTO,
    TurnHandoffCommittedPayloadDTO,
    UrgentInterjectionDTO,
)
from civ5_agent_console.schemas.jev import (
    ActionRankTierEnum,
    EscalationLevelEnum,
    JEV_TRAJ_SCHEMA_VERSION,
    JevStepTrajectoryDTO,
    KevActionCandidateInputDTO,
    KevEvalRequestDTO,
    KevEvalResultDTO,
    KevScoredActionDTO,
    KevTaskTypeEnum,
    M4ModelRoleEnum,
    Tier2TraceRecordDTO,
    Tier3InFlightMarkerDTO,
    Tier3RunSummaryDTO,
)
from civ5_agent_console.schemas.llm import RouteTargetDTO
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum,
    AtomicGameCommandDTO,
    AutonomyModeEnum,
    Civ5OrchestratorBaseDTO,
    FaultSourceNodeEnum,
    GameAdapterFaultDTO,
    GateInterruptPayloadDTO,
    GateKindEnum,
    ImageRefDTO,
    MapViewportSpecDTO,
    TacticalOverlayEnum,
    TaskKindEnum,
    TaskPackageDTO,
)

SCHEMAS_DIR = Path(__file__).resolve().parents[2] / "src" / "civ5_agent_console" / "schemas"


def _build_feature_map(dimension: int) -> dict[str, int | float | bool | str]:
    """按指定正整数维度构造混合 `int | float | bool | str` 合法标量特征字典。"""
    features: dict[str, int | float | bool | str] = {}
    for idx in range(dimension):
        mod = idx % 4
        if mod == 0:
            features[f"feat_int_{idx}"] = idx * 3
        elif mod == 1:
            features[f"feat_float_{idx}"] = round(idx * 0.25 + 0.1, 4)
        elif mod == 2:
            features[f"feat_bool_{idx}"] = (idx % 2 == 0)
        else:
            features[f"feat_str_{idx}"] = f"terrain_{idx}"
    return features


def _sample_image_ref() -> ImageRefDTO:
    """构造用于事件测试的标准合法 `ImageRefDTO` 实例。"""
    return ImageRefDTO(
        image_ref_id="img_g1_t5_overview_01",
        game_id="game_001",
        turn_number=5,
        viewport=MapViewportSpecDTO(
            center_x=10,
            center_y=12,
            radius=6,
            is_full_overview=True,
            overlays=[TacticalOverlayEnum.SHORT_CODE_BADGES, TacticalOverlayEnum.BORDER_AND_FOG],
            width_px=1280,
            height_px=720,
        ),
        sha256="a" * 64,
        byte_size=4096,
    )


def _sample_task_package() -> TaskPackageDTO:
    """构造用于 `Tier2TraceRecordDTO` 测试的标准合法 `TaskPackageDTO` 实例。"""
    return TaskPackageDTO(
        task_id="task_macro_001",
        task_kind=TaskKindEnum.MACRO_ATOMIC,
        intent="首都排产图书馆",
        macro_command=AtomicGameCommandDTO(
            command_id="cmd_001",
            category=AtomicCommandCategoryEnum.CITY_PRODUCTION,
            mcp_tool_name="set_city_production",
            target_ref="C1",
            params={"item_id": "BUILDING_LIBRARY"},
        ),
    )


def _sample_gate_payload() -> GateInterruptPayloadDTO:
    """构造用于 `GateInterruptedPayloadDTO` 测试的合法人类闸门载荷。"""
    return GateInterruptPayloadDTO(
        interrupt_id="int_t5_approval_01",
        gate_kind=GateKindEnum.DIRECTIVE_APPROVAL,
        turn_number=5,
        title="审批第 5 回合工作文书",
        summary="请确认本回合宣战与买地高危授权清单。",
        options=["批准执行", "打回重做"],
    )


# =============================================================================
# 一、 AC-05：schemas/jev.py 常量、枚举、8 个 DTO 与开放标量特征护栏
# =============================================================================


def test_jev_constants_and_strenums() -> None:
    """校验 `JEV_TRAJ_SCHEMA_VERSION` 常量与全部 4 个 `StrEnum` 成员及 JSON 序列化（AC-05.1）。"""
    assert JEV_TRAJ_SCHEMA_VERSION == "jev_traj_v1"

    enum_expectations: list[tuple[type[StrEnum], set[str]]] = [
        (M4ModelRoleEnum, {"TIER1_ADVISOR", "TIER2_CHIEF", "KEV_JUDGE"}),
        (KevTaskTypeEnum, {"ACTION_RANK", "STEP_ESCALATION"}),
        (ActionRankTierEnum, {"OPTIMAL", "VIABLE", "RISKY", "FORBIDDEN"}),
        (EscalationLevelEnum, {"LEVEL_0", "LEVEL_1", "LEVEL_2"}),
    ]
    for enum_cls, expected_values in enum_expectations:
        assert issubclass(enum_cls, StrEnum)
        actual_values = {member.value for member in enum_cls}
        assert actual_values == expected_values
        for member in enum_cls:
            assert isinstance(member, str)
            assert json.loads(json.dumps(member)) == member.value


def test_jev_all_eight_dtos_inheritance_extra_forbid_and_json_roundtrip() -> None:
    """校验 `schemas/jev.py` 全部 8 个 DTO 继承基类、`extra='forbid'` 与无损 JSON 往返（AC-05.2）。"""
    candidate = KevActionCandidateInputDTO(
        candidate_id="cand_move_1",
        action_type="MOVE",
        target_coord=(11, 12),
        features=_build_feature_map(18),
        feature_schema_tag="civ5_action_18d_v1",
        raw_summary="移动至丘陵林地",
    )
    eval_req_rank = KevEvalRequestDTO(
        task_type=KevTaskTypeEnum.ACTION_RANK,
        game_id="game_001",
        turn_number=5,
        unit_ref="U1",
        task_id="task_u1_01",
        candidates=[candidate],
        feature_schema_tag="civ5_action_18d_v1",
    )
    scored = KevScoredActionDTO(
        candidate_id="cand_move_1",
        rank_tier=ActionRankTierEnum.OPTIMAL,
        score=0.92,
        confidence=0.88,
        rationale="地形防御加成最高",
    )
    eval_res_rank = KevEvalResultDTO(
        task_type=KevTaskTypeEnum.ACTION_RANK,
        scored_actions=[scored],
        selected_candidate_id="cand_move_1",
        confidence=0.88,
        backend_used="rule_stub_v1",
        latency_ms=4,
    )
    step_traj = JevStepTrajectoryDTO(
        record_id="traj_g1_t5_s0",
        game_id="game_001",
        turn_number=5,
        step_index=0,
        unit_ref=1024,
        task_id="task_u1_01",
        state_features=_build_feature_map(14),
        feature_schema_tag="civ5_state_14d_v1",
        chosen_action_type="MOVE",
        chosen_candidate_id="cand_move_1",
        kev_rank_tier=ActionRankTierEnum.OPTIMAL,
        kev_escalation_level=EscalationLevelEnum.LEVEL_0,
        immediate_rule_score=1.25,
        survived_next_turn=True,
        next_turn_hp_delta=-10,
        outcome_score=0.75,
        recorded_at_iso="2026-12-10T21:00:00+08:00",
    )
    tier2_trace = Tier2TraceRecordDTO(
        trace_id="t2_g1_t5_01",
        game_id="game_001",
        turn_number=5,
        directive_id="dir_t5_01",
        input_image_ref_ids=["img_g1_t5_overview_01"],
        tool_call_names=["get_turn_overview", "preview_unit_path"],
        planned_tasks=[_sample_task_package()],
        replan_attempt=0,
        recorded_at_iso="2026-12-10T21:01:00+08:00",
    )
    inflight_marker = Tier3InFlightMarkerDTO(
        game_id="game_001",
        turn_number=5,
        batch_id="batch_t5_01",
        pre_turn_seq=42,
        candidate_grant_ids=["grant_01", "grant_02"],
        started_at_iso="2026-12-10T21:02:00+08:00",
    )
    run_summary = Tier3RunSummaryDTO(
        batch_id="batch_t5_01",
        turn_number=5,
        executed_steps=3,
        succeeded_steps=2,
        failed_steps=1,
        step_log_ref_id="step_log_g1_t5_b01",
        consumed_grant_ids=["grant_01"],
        pending_reconcile_grant_ids=["grant_02"],
        escalation_level=EscalationLevelEnum.LEVEL_1,
        escalation_reason="侧翼发现敌方骑兵",
        crash_recovered=True,
        summary_text="完成 2 步移动，1 步遇敌中断上报参谋长。",
    )

    samples: list[Civ5OrchestratorBaseDTO] = [
        candidate,
        eval_req_rank,
        scored,
        eval_res_rank,
        step_traj,
        tier2_trace,
        inflight_marker,
        run_summary,
    ]
    assert len(samples) == 8

    for instance in samples:
        cls = type(instance)
        assert isinstance(instance, Civ5OrchestratorBaseDTO)
        assert isinstance(instance, Civ5BaseDTO)

        # JSON 无损往返
        dumped_json = instance.model_dump_json()
        restored = cls.model_validate_json(dumped_json)
        assert restored == instance

        # 未知字段必抛 ValidationError（extra="forbid"）
        raw_dict = instance.model_dump()
        raw_dict["unexpected_extra_key"] = "should_fail"
        with pytest.raises(ValidationError):
            cls.model_validate(raw_dict)


class _FakeNonEmptyMapping(Mapping[str, Any]):
    """伪造 `__len__ == 1` 但实际迭代为空的恶意映射（回归 P1-3）。"""

    def __getitem__(self, key: str) -> Any:
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 1


class _EvilStripStr(str):
    """覆写 `strip()` 返回单空格的恶意字符串子类（回归 P1-3）。"""

    def strip(self, chars: str | None = None) -> str:
        return " "


@pytest.mark.parametrize("dimension", [1, 14, 18, 24])
def test_jev_open_scalar_features_accept_arbitrary_positive_dimensions(dimension: int) -> None:
    """验证开放标量特征映射支持任意正整数维度且往返保持精确标量类型（C0-D4 / AC-05.3）。"""
    feat_map = _build_feature_map(dimension)
    # 额外显式构造同值不同类型样本（True / 1 / 1.0 / "1"）验证 JSON 往返不发生类型漂移
    if dimension >= 4:
        feat_map["feat_int_0"] = 1
        feat_map["feat_float_1"] = 1.0
        feat_map["feat_bool_2"] = True
        feat_map["feat_str_3"] = "1"

    cand = KevActionCandidateInputDTO(
        candidate_id=f"cand_d{dimension}",
        action_type="ATTACK",
        features=feat_map,
    )
    assert len(cand.features) == dimension
    cand_restored = KevActionCandidateInputDTO.model_validate_json(cand.model_dump_json())
    for k, v in feat_map.items():
        assert cand_restored.features[k] == v
        assert type(cand_restored.features[k]) is type(v)

    req = KevEvalRequestDTO(
        task_type=KevTaskTypeEnum.STEP_ESCALATION,
        game_id="game_dim",
        turn_number=1,
        escalation_features=feat_map,
    )
    assert req.escalation_features is not None
    assert len(req.escalation_features) == dimension
    req_restored = KevEvalRequestDTO.model_validate_json(req.model_dump_json())
    assert req_restored.escalation_features is not None
    for k, v in feat_map.items():
        assert req_restored.escalation_features[k] == v
        assert type(req_restored.escalation_features[k]) is type(v)

    traj = JevStepTrajectoryDTO(
        record_id=f"rec_d{dimension}",
        game_id="game_dim",
        turn_number=1,
        step_index=0,
        unit_ref="U1",
        state_features=feat_map,
        chosen_action_type="ATTACK",
        recorded_at_iso="2026-12-10T21:00:00+08:00",
    )
    assert traj.schema_version == "jev_traj_v1"
    assert len(traj.state_features) == dimension
    traj_restored = JevStepTrajectoryDTO.model_validate_json(traj.model_dump_json())
    for k, v in feat_map.items():
        assert traj_restored.state_features[k] == v
        assert type(traj_restored.state_features[k]) is type(v)


@pytest.mark.parametrize(
    "bad_features",
    [
        {},
        _FakeNonEmptyMapping(),
        {"   ": 1},
        {"": 1.0},
        {_EvilStripStr("   "): 1},
        {"hp": 50, " hp ": 60},
        {"nan_val": float("nan")},
        {"pos_inf": float("inf")},
        {"neg_inf": float("-inf")},
        {"none_val": None},
        {"nested_dict": {"a": 1}},
        {"nested_list": [1, 2, 3]},
        {"nested_tuple": (1, 2)},
        {"nested_set": {1, 2}},
    ],
)
def test_jev_open_scalar_features_reject_invalid_payloads(bad_features: Any) -> None:
    """验证三大特征字段全部拦截空字典、空白键、NaN/Inf、嵌套容器与 None（C0-D4 / AC-05.3）。"""
    with pytest.raises(ValidationError):
        KevActionCandidateInputDTO(
            candidate_id="cand_bad",
            action_type="MOVE",
            features=bad_features,
        )

    with pytest.raises(ValidationError):
        KevEvalRequestDTO(
            task_type=KevTaskTypeEnum.STEP_ESCALATION,
            game_id="game_bad",
            turn_number=1,
            escalation_features=bad_features,
        )

    with pytest.raises(ValidationError):
        JevStepTrajectoryDTO(
            record_id="rec_bad",
            game_id="game_bad",
            turn_number=1,
            step_index=0,
            unit_ref="U1",
            state_features=bad_features,
            chosen_action_type="MOVE",
            recorded_at_iso="2026-12-10T21:00:00+08:00",
        )


def test_jev_cross_field_guards_confidence_and_three_state_grants() -> None:
    """校验 Kev 请求/结果交叉规则、置信度范围、图像引用护栏与三态授权互斥（AC-05.4）。"""
    # ACTION_RANK 缺 candidates 必报错
    with pytest.raises(ValidationError):
        KevEvalRequestDTO(
            task_type=KevTaskTypeEnum.ACTION_RANK,
            game_id="game_001",
            turn_number=2,
            candidates=[],
        )

    # ACTION_RANK 重复 candidate_id 必报错
    dup_cand = KevActionCandidateInputDTO(
        candidate_id="dup_1", action_type="MOVE", features={"hp": 100}
    )
    with pytest.raises(ValidationError):
        KevEvalRequestDTO(
            task_type=KevTaskTypeEnum.ACTION_RANK,
            game_id="game_001",
            turn_number=2,
            candidates=[dup_cand, dup_cand],
        )

    # STEP_ESCALATION 缺 escalation_features 必报错
    with pytest.raises(ValidationError):
        KevEvalRequestDTO(
            task_type=KevTaskTypeEnum.STEP_ESCALATION,
            game_id="game_001",
            turn_number=2,
            escalation_features=None,
        )

    # confidence 越界 / NaN / Inf / bool 必报错
    for bad_conf in (-0.01, 1.01, float("nan"), float("inf"), True):
        with pytest.raises(ValidationError):
            KevScoredActionDTO(
                candidate_id="cand_1",
                rank_tier=ActionRankTierEnum.VIABLE,
                score=0.5,
                confidence=bad_conf,  # type: ignore[arg-type]
            )

    # KevEvalResultDTO: selected_candidate_id 不在 scored_actions 必报错
    with pytest.raises(ValidationError):
        KevEvalResultDTO(
            task_type=KevTaskTypeEnum.ACTION_RANK,
            scored_actions=[
                KevScoredActionDTO(
                    candidate_id="cand_1",
                    rank_tier=ActionRankTierEnum.OPTIMAL,
                    score=1.0,
                    confidence=0.9,
                )
            ],
            selected_candidate_id="cand_missing",
        )

    # KevEvalResultDTO: STEP_ESCALATION 缺 escalation_level 必报错
    with pytest.raises(ValidationError):
        KevEvalResultDTO(
            task_type=KevTaskTypeEnum.STEP_ESCALATION,
            escalation_level=None,
        )

    # Tier3RunSummaryDTO: consumed_grant_ids 与 pending_reconcile_grant_ids 交集必报错
    with pytest.raises(ValidationError):
        Tier3RunSummaryDTO(
            batch_id="batch_1",
            turn_number=5,
            executed_steps=1,
            succeeded_steps=1,
            failed_steps=0,
            step_log_ref_id="log_1",
            consumed_grant_ids=["grant_x"],
            pending_reconcile_grant_ids=["grant_x"],
        )

    # Tier3RunSummaryDTO: succeeded_steps + failed_steps > executed_steps 必报错
    with pytest.raises(ValidationError):
        Tier3RunSummaryDTO(
            batch_id="batch_1",
            turn_number=5,
            executed_steps=2,
            succeeded_steps=2,
            failed_steps=1,
            step_log_ref_id="log_1",
        )

    # Tier2TraceRecordDTO 拦截非法图像引用载荷（与 orchestrator.py 公共护栏 100% 对齐）
    for bad_img_ref in (
        "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg==",
        "QUJDRA==",
        "QUJ+",
        "A" * 64,
        "runtime/overview.png",
    ):
        with pytest.raises(ValidationError):
            Tier2TraceRecordDTO(
                trace_id="t2_bad_img",
                game_id="game_001",
                turn_number=5,
                input_image_ref_ids=[bad_img_ref],
                recorded_at_iso="2026-12-10T21:00:00+08:00",
            )

    # 超大整数（10**400）应抛出 Pydantic ValidationError，绝不泄露裸 OverflowError
    huge_int = 10**400
    with pytest.raises(ValidationError):
        KevScoredActionDTO(
            candidate_id="cand_huge",
            rank_tier=ActionRankTierEnum.VIABLE,
            score=huge_int,
            confidence=0.5,
        )
    with pytest.raises(ValidationError):
        KevScoredActionDTO(
            candidate_id="cand_huge_conf",
            rank_tier=ActionRankTierEnum.VIABLE,
            score=0.5,
            confidence=huge_int,
        )
    with pytest.raises(ValidationError):
        JevStepTrajectoryDTO(
            record_id="rec_huge",
            game_id="game_001",
            turn_number=1,
            step_index=0,
            unit_ref="U1",
            state_features={"hp": 100},
            chosen_action_type="MOVE",
            immediate_rule_score=huge_int,
            recorded_at_iso="2026-12-10T21:00:00+08:00",
        )

    # 可选标识字段拒绝空白串
    with pytest.raises(ValidationError):
        KevEvalRequestDTO(
            task_type=KevTaskTypeEnum.STEP_ESCALATION,
            game_id="game_001",
            turn_number=1,
            task_id="   ",
            escalation_features={"hp": 50},
        )
    with pytest.raises(ValidationError):
        KevEvalResultDTO(
            task_type=KevTaskTypeEnum.STEP_ESCALATION,
            escalation_level=EscalationLevelEnum.LEVEL_0,
            selected_candidate_id="   ",
        )
    with pytest.raises(ValidationError):
        Tier2TraceRecordDTO(
            trace_id="t2_blank_dir",
            game_id="game_001",
            turn_number=5,
            directive_id="   ",
            recorded_at_iso="2026-12-10T21:00:00+08:00",
        )
    with pytest.raises(ValidationError):
        JevStepTrajectoryDTO(
            record_id="rec_blank_opt",
            game_id="game_001",
            turn_number=1,
            step_index=0,
            unit_ref="U1",
            task_id="   ",
            state_features={"hp": 100},
            chosen_action_type="MOVE",
            recorded_at_iso="2026-12-10T21:00:00+08:00",
        )

    # 三态授权列表内重复项（如 ['g', ' g ']）必抛 ValidationError
    with pytest.raises(ValidationError):
        Tier3InFlightMarkerDTO(
            game_id="game_001",
            turn_number=5,
            batch_id="batch_dup",
            pre_turn_seq=1,
            candidate_grant_ids=["g", " g "],
            started_at_iso="2026-12-10T21:00:00+08:00",
        )
    with pytest.raises(ValidationError):
        Tier3RunSummaryDTO(
            batch_id="batch_dup",
            turn_number=5,
            step_log_ref_id="log_1",
            consumed_grant_ids=["g", " g "],
        )
    with pytest.raises(ValidationError):
        Tier3RunSummaryDTO(
            batch_id="batch_dup",
            turn_number=5,
            step_log_ref_id="log_1",
            pending_reconcile_grant_ids=["g", " g "],
        )

    # JevStepTrajectoryDTO 固定协议版本与严格布尔校验
    with pytest.raises(ValidationError):
        JevStepTrajectoryDTO(
            schema_version="other",  # type: ignore[arg-type]
            record_id="rec_bad_ver",
            game_id="game_001",
            turn_number=1,
            step_index=0,
            unit_ref="U1",
            state_features={"hp": 100},
            chosen_action_type="MOVE",
            recorded_at_iso="2026-12-10T21:00:00+08:00",
        )
    with pytest.raises(ValidationError):
        JevStepTrajectoryDTO(
            record_id="rec_bad_bool",
            game_id="game_001",
            turn_number=1,
            step_index=0,
            unit_ref="U1",
            state_features={"hp": 100},
            chosen_action_type="MOVE",
            survived_next_turn="false",  # type: ignore[arg-type]
            recorded_at_iso="2026-12-10T21:00:00+08:00",
        )
    with pytest.raises(ValidationError):
        Tier3RunSummaryDTO(
            batch_id="batch_bad_bool",
            turn_number=5,
            step_log_ref_id="log_1",
            crash_recovered="false",  # type: ignore[arg-type]
        )


# =============================================================================
# 二、 AC-06：schemas/events.py 契约与关键控制标记强校验
# =============================================================================


def test_events_strenums_and_control_status_dtos() -> None:
    """校验 `schemas/events.py` 2 个 `StrEnum` 与 3 个控制/会话状态 DTO（AC-06.1）。"""
    assert issubclass(OrchestratorEventTypeEnum, StrEnum)
    assert issubclass(SessionRunStateEnum, StrEnum)
    assert {m.value for m in OrchestratorEventTypeEnum} == {
        "PHASE_CHANGED",
        "LLM_STREAM_CHUNK",
        "MAP_IMAGE_READY",
        "GATE_INTERRUPTED",
        "INFRA_FAULT",
        "TIER3_PROGRESS",
        "TURN_HANDOFF_COMMITTED",
        "SYSTEM_NOTICE",
    }
    assert {m.value for m in SessionRunStateEnum} == {
        "IDLE",
        "RUNNING",
        "WAITING_GATE",
        "PAUSED",
        "STOPPED",
        "ERROR",
    }

    delegation = PlayerDelegationDTO(
        goal_text="优先冲刺国立学院并防御北方蛮族",
        max_turns=10,
        stop_at_turn=50,
        stop_milestones=["完成国立学院"],
        updated_at_iso="2026-12-10T21:00:00+08:00",
    )
    interjection = UrgentInterjectionDTO(
        interjection_id="interj_001",
        text="立刻停止攻击城邦，转头防守首都",
        seq=3,
        created_at_iso="2026-12-10T21:05:00+08:00",
    )
    status = SessionStatusDTO(
        session_id="sess_001",
        run_state=SessionRunStateEnum.WAITING_GATE,
        game_id="game_001",
        turn_number=5,
        current_phase="HUMAN_GATE",
        autonomy_mode=AutonomyModeEnum.INTERVENE_ON_ANOMALY,
        delegation=delegation,
        pending_gate=_sample_gate_payload(),
        routing_snapshot={
            M4ModelRoleEnum.TIER1_ADVISOR: RouteTargetDTO(profile_id="agy:default", effort="medium"),
            M4ModelRoleEnum.KEV_JUDGE: RouteTargetDTO(profile_id="api:local_vllm", effort="low"),
        },
        active_thread_id="game_001:turn_5",
        updated_at_iso="2026-12-10T21:06:00+08:00",
    )

    for obj in (delegation, interjection, status):
        cls = type(obj)
        assert isinstance(obj, Civ5OrchestratorBaseDTO)
        assert isinstance(obj, Civ5BaseDTO)
        restored = cls.model_validate_json(obj.model_dump_json())
        assert restored == obj

        bad = obj.model_dump()
        bad["unknown_field"] = 123
        with pytest.raises(ValidationError):
            cls.model_validate(bad)


def test_events_all_eight_payloads_and_envelope_roundtrip() -> None:
    """校验全部 8 类下行事件子载荷与顶层 `OrchestratorEventDTO` 无损往返及精确类型还原（AC-06.1）。"""
    event_cases: list[tuple[OrchestratorEventTypeEnum, bool, Civ5OrchestratorBaseDTO]] = [
        (
            OrchestratorEventTypeEnum.PHASE_CHANGED,
            False,
            PhaseChangedPayloadDTO(
                from_phase="TURN_INIT",
                to_phase="TIER1_ADVISOR",
                turn_number=5,
                node_name="turn_init_node",
                detail="回合初同步完成",
            ),
        ),
        (
            OrchestratorEventTypeEnum.LLM_STREAM_CHUNK,
            False,
            LlmStreamChunkPayloadDTO(
                role=M4ModelRoleEnum.TIER1_ADVISOR,
                chunk_type="TEXT",
                content="建议本回合先买丘陵地块。",
                provider_id="agy:default",
                chunk_seq=12,
            ),
        ),
        (
            OrchestratorEventTypeEnum.MAP_IMAGE_READY,
            False,
            MapImageReadyPayloadDTO(
                image_ref=_sample_image_ref(),
                short_code_count=18,
                is_overview=True,
            ),
        ),
        (
            OrchestratorEventTypeEnum.GATE_INTERRUPTED,
            True,
            GateInterruptedPayloadDTO(
                gate_payload=_sample_gate_payload(),
                thread_id="game_001:turn_5",
            ),
        ),
        (
            OrchestratorEventTypeEnum.INFRA_FAULT,
            True,
            InfraFaultPayloadDTO(
                failed_source=FaultSourceNodeEnum.TIER3_EXECUTOR,
                fault=GameAdapterFaultDTO(
                    code="MCP_TIMEOUT",
                    message="调用 move_unit 超时",
                    tool_name="move_unit",
                    retryable=True,
                    confirmation_sent=False,
                ),
                error_code="MCP_TIMEOUT",
                summary="MCP 通信超时，已安全挂起等待重试",
                retryable=True,
                interrupt_id="int_t5_fault_01",
            ),
        ),
        (
            OrchestratorEventTypeEnum.TIER3_PROGRESS,
            False,
            Tier3ProgressPayloadDTO(
                batch_id="batch_t5_01",
                step_index=2,
                total_planned_tasks=5,
                unit_ref="U1",
                action_summary="勇士 U1 移动至 (11, 12)",
                escalation_level=EscalationLevelEnum.LEVEL_0,
            ),
        ),
        (
            OrchestratorEventTypeEnum.TURN_HANDOFF_COMMITTED,
            False,
            TurnHandoffCommittedPayloadDTO(
                game_id="game_001",
                turn_number=5,
                handoff_path="data/handoffs/game_001/turn_0005.json",
                ledger_updated=True,
                summary="第 5 回合顺利结束",
            ),
        ),
        (
            OrchestratorEventTypeEnum.SYSTEM_NOTICE,
            False,
            SystemNoticePayloadDTO(
                level="INFO",
                code="AUTONOMY_UPDATED",
                message="自治模式已切换为 INTERVENE_ON_ANOMALY",
                details={"mode": "INTERVENE_ON_ANOMALY"},
            ),
        ),
    ]

    assert len(event_cases) == 8

    for idx, (ev_type, is_critical, payload) in enumerate(event_cases):
        assert isinstance(payload, Civ5OrchestratorBaseDTO)
        event = OrchestratorEventDTO(
            event_id=f"evt_{idx:03d}",
            seq=idx,
            event_type=ev_type,
            game_id="game_001",
            turn_number=5,
            timestamp_iso="2026-12-10T21:10:00+08:00",
            is_critical_control=is_critical,
            payload=payload,
        )
        raw_json = event.model_dump_json()
        restored = OrchestratorEventDTO.model_validate_json(raw_json)
        assert restored == event
        assert type(restored.payload) is type(payload)


def test_events_critical_control_and_payload_mismatch_guards() -> None:
    """校验关键控制事件禁置 `False`、`is_critical_control` 严格布尔及载荷类型匹配（AC-06.2）。"""
    gate_payload = GateInterruptedPayloadDTO(
        gate_payload=_sample_gate_payload(),
        thread_id="game_001:turn_5",
    )
    fault_payload = InfraFaultPayloadDTO(
        failed_source=FaultSourceNodeEnum.TURN_INIT,
        error_code="MCP_DISCONNECTED",
        summary="底层 MCP 会话断开",
    )

    # GATE_INTERRUPTED 显式传 False 或省略均必抛 ValidationError
    with pytest.raises(ValidationError):
        OrchestratorEventDTO(
            event_id="evt_gate_false",
            seq=1,
            event_type=OrchestratorEventTypeEnum.GATE_INTERRUPTED,
            timestamp_iso="2026-12-10T21:10:00+08:00",
            is_critical_control=False,
            payload=gate_payload,
        )
    with pytest.raises(ValidationError):
        OrchestratorEventDTO(
            event_id="evt_gate_omit",
            seq=2,
            event_type=OrchestratorEventTypeEnum.GATE_INTERRUPTED,
            timestamp_iso="2026-12-10T21:10:00+08:00",
            payload=gate_payload,
        )

    # INFRA_FAULT 显式传 False 或省略均必抛 ValidationError
    with pytest.raises(ValidationError):
        OrchestratorEventDTO(
            event_id="evt_fault_false",
            seq=3,
            event_type=OrchestratorEventTypeEnum.INFRA_FAULT,
            timestamp_iso="2026-12-10T21:10:00+08:00",
            is_critical_control=False,
            payload=fault_payload,
        )
    with pytest.raises(ValidationError):
        OrchestratorEventDTO(
            event_id="evt_fault_omit",
            seq=4,
            event_type=OrchestratorEventTypeEnum.INFRA_FAULT,
            timestamp_iso="2026-12-10T21:10:00+08:00",
            payload=fault_payload,
        )

    # event_type 与 payload 类型不匹配必抛 ValidationError
    with pytest.raises(ValidationError):
        OrchestratorEventDTO(
            event_id="evt_mismatch",
            seq=5,
            event_type=OrchestratorEventTypeEnum.PHASE_CHANGED,
            timestamp_iso="2026-12-10T21:10:00+08:00",
            is_critical_control=False,
            payload=SystemNoticePayloadDTO(message="错配载荷"),
        )

    # is_critical_control 传入非布尔值（如 1 / "true"）必抛 ValidationError
    for bad_flag in (1, "true"):
        with pytest.raises(ValidationError):
            OrchestratorEventDTO(
                event_id="evt_non_bool",
                seq=6,
                event_type=OrchestratorEventTypeEnum.GATE_INTERRUPTED,
                timestamp_iso="2026-12-10T21:10:00+08:00",
                is_critical_control=bad_flag,  # type: ignore[arg-type]
                payload=gate_payload,
            )

    # 冻结保护：合法关键控制事件构造后禁止赋值降级或篡改 event_type/payload（P1-1）
    valid_gate_event = OrchestratorEventDTO(
        event_id="evt_gate_frozen",
        seq=7,
        event_type=OrchestratorEventTypeEnum.GATE_INTERRUPTED,
        timestamp_iso="2026-12-10T21:10:00+08:00",
        is_critical_control=True,
        payload=gate_payload,
    )
    valid_fault_event = OrchestratorEventDTO(
        event_id="evt_fault_frozen",
        seq=8,
        event_type=OrchestratorEventTypeEnum.INFRA_FAULT,
        timestamp_iso="2026-12-10T21:10:00+08:00",
        is_critical_control=True,
        payload=fault_payload,
    )
    for ev in (valid_gate_event, valid_fault_event):
        with pytest.raises(ValidationError):
            ev.is_critical_control = False  # type: ignore[misc]
        with pytest.raises(ValidationError):
            ev.event_type = OrchestratorEventTypeEnum.SYSTEM_NOTICE  # type: ignore[misc]

    # 事件子载荷严格布尔校验（P2-3）
    with pytest.raises(ValidationError):
        MapImageReadyPayloadDTO(image_ref=_sample_image_ref(), is_overview="false")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        InfraFaultPayloadDTO(
            failed_source=FaultSourceNodeEnum.TURN_INIT,
            error_code="MCP_ERR",
            summary="故障",
            retryable="false",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        TurnHandoffCommittedPayloadDTO(
            game_id="game_001",
            turn_number=5,
            handoff_path="data/handoffs/t5.json",
            ledger_updated="true",  # type: ignore[arg-type]
        )


@pytest.mark.parametrize("entry_mode", ["init", "validate_dict", "validate_json"])
def test_events_three_entry_modes_negative_guards_and_payload_error_loc(entry_mode: str) -> None:
    """参数化验证直接构造、`model_validate(dict)` 与 `model_validate_json(str)` 三入口校验与错误路径（P2-4）。"""

    def _parse(raw: dict[str, Any]) -> OrchestratorEventDTO:
        if entry_mode == "init":
            return OrchestratorEventDTO(**raw)
        if entry_mode == "validate_dict":
            return OrchestratorEventDTO.model_validate(raw)
        return OrchestratorEventDTO.model_validate_json(json.dumps(raw))

    base_fault_payload = {
        "failed_source": "TURN_INIT",
        "error_code": "MCP_DISCONNECTED",
        "summary": "底层 MCP 会话断开",
    }

    # 1. 关键控制标志显式 False / 省略均拦截
    for bad_raw in (
        {
            "event_id": "evt_f1",
            "seq": 1,
            "event_type": "INFRA_FAULT",
            "timestamp_iso": "2026-12-10T21:10:00+08:00",
            "is_critical_control": False,
            "payload": base_fault_payload,
        },
        {
            "event_id": "evt_f2",
            "seq": 2,
            "event_type": "INFRA_FAULT",
            "timestamp_iso": "2026-12-10T21:10:00+08:00",
            "payload": base_fault_payload,
        },
    ):
        with pytest.raises(ValidationError):
            _parse(bad_raw)

    # 2. 错配载荷拦截
    with pytest.raises(ValidationError):
        _parse(
            {
                "event_id": "evt_mismatch_entry",
                "seq": 3,
                "event_type": "PHASE_CHANGED",
                "timestamp_iso": "2026-12-10T21:10:00+08:00",
                "is_critical_control": False,
                "payload": {"message": "错配到系统通知载荷"},
            }
        )

    # 3. 子载荷含未知字段拦截，且错误路径必须包含 ("payload", "extra")
    with pytest.raises(ValidationError) as exc_info:
        _parse(
            {
                "event_id": "evt_extra_loc",
                "seq": 4,
                "event_type": "INFRA_FAULT",
                "timestamp_iso": "2026-12-10T21:10:00+08:00",
                "is_critical_control": True,
                "payload": {**base_fault_payload, "extra": "forbidden_key"},
            }
        )
    error_locs = [err["loc"] for err in exc_info.value.errors()]
    assert ("payload", "extra") in error_locs


# =============================================================================
# 三、 AC-06.3：schemas/__init__.py 零破坏增量导出与对象同一性核验
# =============================================================================


def test_schemas_init_exports_complete_unique_and_non_breaking() -> None:
    """校验 `schemas/__init__.py` 零重复、完整保留既有全部符号并追加导出 M4 全部符号（AC-06.3）。"""
    all_exports = schemas.__all__
    assert len(all_exports) == len(set(all_exports)), "schemas.__all__ 存在重复导出符号"

    # 校验全部既有子模块与新增 M4 子模块的 __all__ 均 100% 导出且对象严格同一（is）
    source_modules = (
        common_mod,
        game_state_mod,
        actions_mod,
        bridge_mod,
        llm_mod,
        world_map_mod,
        city_gov_mod,
        domestic_mod,
        diplomacy_mod,
        world_systems_mod,
        orchestrator_mod,
        jev_mod,
        events_mod,
    )
    export_set = set(all_exports)
    expected_union: set[str] = set()
    for mod in source_modules:
        mod_all = getattr(mod, "__all__")
        assert len(mod_all) == len(set(mod_all)), f"{mod.__name__}.__all__ 存在重复符号"
        for sym in mod_all:
            expected_union.add(sym)
            assert sym in export_set, f"{mod.__name__}.{sym} 未出现在 schemas.__all__"
            assert getattr(schemas, sym) is getattr(mod, sym), (
                f"schemas.{sym} 与 {mod.__name__}.{sym} 不是同一对象"
            )

    assert export_set == expected_union


# =============================================================================
# 四、 AC-10：100% 中文 docstring 覆盖率抽检
# =============================================================================


@pytest.mark.parametrize("filename", ["jev.py", "events.py"])
def test_s3_modules_have_100_percent_chinese_docstrings(filename: str) -> None:
    """静态 AST 核验 `schemas/jev.py` 与 `schemas/events.py` 全部公开类/方法均含中文 docstring（AC-10）。"""
    file_path = SCHEMAS_DIR / filename
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))

    def _has_cjk(text: str | None) -> bool:
        return bool(text) and any("\u4e00" <= ch <= "\u9fff" for ch in text)

    assert _has_cjk(ast.get_docstring(tree)), f"{filename} 缺少中文模块 docstring"

    for node in tree.body:
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            assert _has_cjk(ast.get_docstring(node)), f"{filename}:{node.name} 缺少中文类 docstring"
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not item.name.startswith("_"):
                    assert _has_cjk(ast.get_docstring(item)), (
                        f"{filename}:{node.name}.{item.name} 缺少中文方法 docstring"
                    )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            assert _has_cjk(ast.get_docstring(node)), f"{filename}:{node.name} 缺少中文函数 docstring"

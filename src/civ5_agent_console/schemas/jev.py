"""模块 4（基于 LangGraph 的三层指挥链编排引擎）Kev 判别、在途标记与蒸馏轨迹纯 DTO 契约层。

模块职责：
    定义 `agent_graph`、`foundation.ModelFactory`、`foundation.TrajectoryLogger` 与后续模块 5
    （在线蒸馏 / DPO 训练管道）之间共享的纯数据契约模型：
    1. 在线蒸馏轨迹协议版本号常量 `JEV_TRAJ_SCHEMA_VERSION = "jev_traj_v1"` 与标量特征类型别名 `FeatureScalar`；
    2. 4 个领域 `enum.StrEnum` 枚举：`M4ModelRoleEnum`、`KevTaskTypeEnum`、`ActionRankTierEnum`、`EscalationLevelEnum`；
    3. 8 个核心强校验 DTO（均继承 `Civ5OrchestratorBaseDTO` 且 `extra="forbid"`）：
       - Kev 判别契约：`KevActionCandidateInputDTO`、`KevEvalRequestDTO`、`KevScoredActionDTO`、`KevEvalResultDTO`；
       - 在线蒸馏与轨迹：`JevStepTrajectoryDTO`、`Tier2TraceRecordDTO`；
       - Tier 3 崩溃防重放与执行摘要：`Tier3InFlightMarkerDTO`、`Tier3RunSummaryDTO`。

依赖边界与关联红线（M4-R01 ~ M4-R08 / C0-D1 / C0-D4 / AC-02 / AC-05）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.orchestrator`；
    - 严禁导入 `langgraph`、`mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio`、`openai`、`PIL`、`textual`
      或任何运行态子包（`mcp_server`、`llm_gateway`、`orchestrator`、`cli_console`）；
    - 严禁调用 `print()`、直接访问 `sys.stdout`、读取环境变量或执行任何磁盘/网络 I/O；
    - 严守 `C0-D4` 开放非空有限标量特征契约：不硬锁 18/14 维固定长度，强校验字典非空、键非空且无清洗碰撞、
      值严格为有限标量（拦截 `NaN`/`Inf`、嵌套容器与 `None`）。
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
import math
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from .orchestrator import (
    Civ5OrchestratorBaseDTO,
    TaskPackageDTO,
    _validate_safe_image_ref_id,
)

# 在线蒸馏轨迹 Schema 版本常量（供 foundation.TrajectoryLogger 与 M5 训练管道对齐）
JEV_TRAJ_SCHEMA_VERSION: Literal["jev_traj_v1"] = "jev_traj_v1"

# 战术特征字典允许的开放标量值类型（遵循 C0-D4）
type FeatureScalar = int | float | bool | str


# =============================================================================
# 一、 内部通用校验与开放有限标量特征护栏助手
# =============================================================================


def _reject_bool_as_int(value: Any, field_label: str) -> Any:
    """拦截布尔值伪装成整数（Python 中 `bool` 是 `int` 的子类）。

    做什么：
        在字段前置校验阶段检查输入是否为 `bool`，若是则立即抛出 `ValueError`。

    为什么这么做：
        回合号、步进序号、计数与实体整数 ID 在非严格模式下可能把 `True`/`False` 静默转为 `1`/`0`，
        显式拦截可消除跨包对账中的隐式类型污染。
    """
    if isinstance(value, bool):
        raise ValueError(f"{field_label} 不允许传入布尔值")
    return value


def _validate_strict_bool(value: Any, field_label: str) -> bool:
    """强制校验布尔标志字段为严格 `bool` 类型，拒绝字符串或整数隐式转换。

    做什么：
        检查 `isinstance(value, bool)`，非布尔类型立即抛出 `ValueError`。

    为什么这么做：
        `survived_next_turn` 与 `crash_recovered` 等机器结算标志一旦接受 `'false'` 或 `1`
        等宽松输入，容易掩盖上游序列化错误。
    """
    if not isinstance(value, bool):
        raise ValueError(f"{field_label} 必须为严格布尔值")
    return value


def _validate_finite_float(value: Any, field_label: str) -> float:
    """校验浮点数值为有限实数，严禁布尔值、`NaN`、正负无穷大或超大整数溢出。

    做什么：
        拒绝 `bool`、非数值类型、转换 `float` 时发生 `OverflowError` 的超大整数以及
        `math.isfinite` 为假的值，返回标准 `float`。

    为什么这么做：
        Kev 评分、置信度与强化学习奖励分将直接落盘 JSONL 并参与训练，
        捕获溢出并统一转为 `ValueError` 可确保始终走 Pydantic `ValidationError` 路径。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_label} 必须为有限数值（不允许布尔值）")
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field_label} 数值超出有限浮点数范围") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{field_label} 必须为有限实数，不允许 NaN 或 Inf")
    return numeric


def _validate_non_blank_str(value: str, field_label: str, *, forbid_inner_ws: bool = False) -> str:
    """校验字符串去除首尾空白后非空，并可选禁止内部空白字符。

    做什么：
        去除首尾空白后校验非空；当 `forbid_inner_ws=True` 时拒绝包含任何空白字符的标识串。

    为什么这么做：
        `game_id`、`batch_id`、`record_id`、`candidate_id` 与 `step_log_ref_id` 等均为落盘与回填锚点，
        必须防止空串或含空白的脏标识符破坏对账。
    """
    if not isinstance(value, str):
        raise ValueError(f"{field_label} 必须为字符串")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_label} 不能为空或纯空白字符串")
    if forbid_inner_ws and any(ch.isspace() for ch in stripped):
        raise ValueError(f"{field_label} 内部不能包含空白字符")
    return stripped


def _validate_entity_ref(value: Any, field_label: str) -> str | int:
    """校验兼容实体短码（如 `'U1'`）与真实整数 ID 的实体引用。

    做什么：
        拦截布尔值与空白字符串，仅放行整数或紧致非空短码字符串。

    为什么这么做：
        Kev 判别请求与轨迹记录需要与 `game_adapter` 短码解析表一致，确保单位引用无歧义。
    """
    _reject_bool_as_int(value, field_label)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return _validate_non_blank_str(value, field_label, forbid_inner_ws=True)
    raise ValueError(f"{field_label} 必须为非空短码字符串或整数 ID")


def _validate_open_scalar_feature_map(value: Any, field_label: str) -> dict[str, FeatureScalar]:
    """校验开放非空有限标量战术特征映射（严格落实 `C0-D4` / `AC-05.3`）。

    做什么：
        1. 校验输入为 `Mapping` 并按实际迭代结果判空（免疫伪造 `__len__` 的空迭代映射）；
        2. 校验每个键为字符串并按内建 `str.__str__` 与 `str.strip` 语义清洗非空（免疫覆写 `strip()`
           的 `str` 子类），同时检测清洗后的重复键名冲突；
        3. 校验每个值严格属于 `int | float | bool | str`（拦截 `None`、`dict`/`list`/`tuple`/`set` 等嵌套容器），
           且当值为 `float`（非 `bool`）时必须满足 `math.isfinite(val)`（拦截 `NaN`/`Inf`/`-Inf`）。

    为什么这么做（C0-D4）：
        `M4-C0` 不硬锁 18/14 维固定特征长度，以支持 `agent_graph` 与 `M5` 演进特征集，
        但必须在契约层彻底阻断空特征、坏数值与嵌套对象进入判别器及 JSONL 样本库。
    """
    if not isinstance(value, Mapping):
        raise ValueError(f"{field_label} 必须为非空标量特征映射字典")

    cleaned: dict[str, FeatureScalar] = {}
    for raw_key, raw_val in value.items():
        if not isinstance(raw_key, str):
            raise ValueError(f"{field_label} 的键名必须为字符串")
        # 使用内建 str 语义剥离潜在恶意子类覆写的 strip() 行为
        key = str.strip(str.__str__(raw_key))
        if not key:
            raise ValueError(f"{field_label} 不允许包含空或纯空白键名")
        if key in cleaned:
            raise ValueError(f"{field_label} 存在去空白后冲突的重复键名：{key!r}")

        if isinstance(raw_val, bool):
            cleaned[key] = raw_val
        elif isinstance(raw_val, int):
            cleaned[key] = raw_val
        elif isinstance(raw_val, float):
            if not math.isfinite(raw_val):
                raise ValueError(f"{field_label}[{key!r}] 不允许 NaN 或 Inf 浮点值")
            cleaned[key] = raw_val
        elif isinstance(raw_val, str):
            cleaned[key] = raw_val
        else:
            raise ValueError(
                f"{field_label}[{key!r}] 仅允许 int/float/bool/str 标量值，禁止 None 或嵌套容器"
            )
    if not cleaned:
        raise ValueError(f"{field_label} 不能为空字典")
    return cleaned


def _validate_id_list(values: Any, field_label: str, *, require_unique: bool = False) -> list[str]:
    """校验标识字符串列表（每个元素去空白非空且不含内部空白），可选强制列表内唯一。

    做什么：
        校验输入为列表，逐项执行 `_validate_non_blank_str(..., forbid_inner_ws=True)` 清洗；
        当 `require_unique=True` 时拒绝清洗后出现重复元素。

    为什么这么做：
        用于清洗授权 ID 列表与工具名列表，防止空串或重复授权 ID（如 `['g', ' g ']`）混入三态授权对账账本。
    """
    if not isinstance(values, list):
        raise ValueError(f"{field_label} 必须为列表")
    cleaned = [
        _validate_non_blank_str(item, f"{field_label}[{idx}]", forbid_inner_ws=True)
        for idx, item in enumerate(values)
    ]
    if require_unique and len(cleaned) != len(set(cleaned)):
        raise ValueError(f"{field_label} 不允许包含重复标识")
    return cleaned


# =============================================================================
# 二、 Kev / Jev 领域枚举（4 个标准库 StrEnum）
# =============================================================================


class M4ModelRoleEnum(StrEnum):
    """模块 4 三层指挥链运行期可独立路由与热切换的模型角色枚举。

    做什么：
        区分 Tier 1 战略顾问（`TIER1_ADVISOR`）、Tier 2 战区参谋长（`TIER2_CHIEF`）
        与轻量战术判别器（`KEV_JUDGE`）。

    为什么这么做：
        供 `ModelFactoryPort.switch_role_model`、`get_routing_snapshot` 与控制面板状态快照使用，
        确保角色标识跨子包强类型一致。
    """

    TIER1_ADVISOR = "TIER1_ADVISOR"
    TIER2_CHIEF = "TIER2_CHIEF"
    KEV_JUDGE = "KEV_JUDGE"


class KevTaskTypeEnum(StrEnum):
    """Kev 单核心战术判别器的两类判别任务枚举。

    做什么：
        区分动作前候选排序评级（`ACTION_RANK`）与步后异常中断分级（`STEP_ESCALATION`）。

    为什么这么做：
        统一 `ModelFactoryPort.evaluate_kev` 入口签名，同时通过交叉校验保证两类任务的
        必填特征与必填输出字段互不混淆。
    """

    ACTION_RANK = "ACTION_RANK"
    STEP_ESCALATION = "STEP_ESCALATION"


class ActionRankTierEnum(StrEnum):
    """Kev 候选动作四档战术评级枚举。

    做什么：
        将候选动作按收益与风险划分为最优（`OPTIMAL`）、可行（`VIABLE`）、
        高风险（`RISKY`）与禁止（`FORBIDDEN`）四档。

    为什么这么做：
        与《模块4内部接口说明》四档评级语义对齐，方便 `Tier3ExecutorNode` 基于离散档位
        与置信度执行确定性决策，并作为 M5 分类/排序蒸馏标签。
    """

    OPTIMAL = "OPTIMAL"
    VIABLE = "VIABLE"
    RISKY = "RISKY"
    FORBIDDEN = "FORBIDDEN"


class EscalationLevelEnum(StrEnum):
    """Tier 3 步后异常检测三级中断上报枚举。

    做什么：
        定义正常继续（`LEVEL_0`）、退回 Tier 2 参谋长局部重排（`LEVEL_1`）与
        紧急升级 Tier 1 战略顾问/人类介入（`LEVEL_2`）三个中断等级。

    为什么这么做：
        支撑分层指挥链的按需上浮机制，避免小幅战术波动惊动顶层大模型，
        同时在重大意外（如遭遇伏击或核心单位濒危）时立即熔断升级。
    """

    LEVEL_0 = "LEVEL_0"
    LEVEL_1 = "LEVEL_1"
    LEVEL_2 = "LEVEL_2"


# =============================================================================
# 三、 Kev 判别请求与响应 DTO（4 个）
# =============================================================================


class KevActionCandidateInputDTO(Civ5OrchestratorBaseDTO):
    """单个候选战术动作的标准化特征输入契约。

    做什么：
        承载候选动作 ID、动作类型、可选目标六边形坐标、开放非空有限标量特征映射 `features`、
        可选特征集标签 `feature_schema_tag` 与简要可读描述。

    为什么这么做（C0-D4 / AC-05.3）：
        将特征提取职责留在 `agent_graph`，`foundation.ModelFactory` 仅消费标准化标量特征字典，
        实现判别模型与文明 5 游戏规则解耦。
    """

    candidate_id: str = Field(min_length=1)
    action_type: str = Field(min_length=1)
    target_coord: tuple[int, int] | None = None
    features: dict[str, FeatureScalar]
    feature_schema_tag: str | None = None
    raw_summary: str = ""

    @field_validator("candidate_id")
    @classmethod
    def _check_candidate_id(cls, value: str) -> str:
        """校验候选动作 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(
            value, "KevActionCandidateInputDTO.candidate_id", forbid_inner_ws=True
        )

    @field_validator("action_type")
    @classmethod
    def _check_action_type(cls, value: str) -> str:
        """校验候选动作类型标识去除空白后非空。"""
        return _validate_non_blank_str(value, "KevActionCandidateInputDTO.action_type")

    @field_validator("target_coord", mode="before")
    @classmethod
    def _check_target_coord(cls, value: Any) -> Any:
        """校验目标坐标二元组元素均为非布尔整数。"""
        if value is None:
            return None
        if isinstance(value, (list, tuple)) and len(value) == 2:
            _reject_bool_as_int(value[0], "KevActionCandidateInputDTO.target_coord[0]")
            _reject_bool_as_int(value[1], "KevActionCandidateInputDTO.target_coord[1]")
        return value

    @field_validator("features", mode="before")
    @classmethod
    def _check_features(cls, value: Any) -> dict[str, FeatureScalar]:
        """校验候选动作特征为非空有限标量映射（C0-D4）。"""
        return _validate_open_scalar_feature_map(value, "KevActionCandidateInputDTO.features")


class KevEvalRequestDTO(Civ5OrchestratorBaseDTO):
    """`ModelFactoryPort.evaluate_kev` 统一战术判别请求契约。

    做什么：
        封装判别任务类型（`ACTION_RANK` 或 `STEP_ESCALATION`）、对局与回合上下文、可选单位/任务引用、
        候选动作列表（`candidates`）及步后中断检测特征（`escalation_features`）。

    为什么这么做（AC-05.4）：
        通过跨字段校验强制确保 `ACTION_RANK` 必带非空且 ID 唯一的 `candidates`，
        `STEP_ESCALATION` 必带非空合法 `escalation_features`，防止非法半残请求穿透到推理端。
    """

    task_type: KevTaskTypeEnum
    game_id: str = Field(min_length=1)
    turn_number: int = Field(ge=0)
    unit_ref: str | int | None = None
    task_id: str | None = None
    candidates: list[KevActionCandidateInputDTO] = Field(default_factory=list)
    escalation_features: dict[str, FeatureScalar] | None = None
    feature_schema_tag: str | None = None
    context_hint: str = ""

    @field_validator("turn_number", mode="before")
    @classmethod
    def _check_turn_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入回合号。"""
        return _reject_bool_as_int(value, "KevEvalRequestDTO.turn_number")

    @field_validator("game_id")
    @classmethod
    def _check_game_id(cls, value: str) -> str:
        """校验对局 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "KevEvalRequestDTO.game_id", forbid_inner_ws=True)

    @field_validator("task_id")
    @classmethod
    def _check_optional_task_id(cls, value: str | None) -> str | None:
        """校验可选 `task_id` 若非空则不含空白字符。"""
        if value is None:
            return None
        return _validate_non_blank_str(value, "KevEvalRequestDTO.task_id", forbid_inner_ws=True)

    @field_validator("unit_ref", mode="before")
    @classmethod
    def _check_unit_ref(cls, value: Any) -> str | int | None:
        """校验可选单位引用兼容短码与真实整数 ID 且非布尔值。"""
        if value is None:
            return None
        return _validate_entity_ref(value, "KevEvalRequestDTO.unit_ref")

    @field_validator("escalation_features", mode="before")
    @classmethod
    def _check_escalation_features(cls, value: Any) -> dict[str, FeatureScalar] | None:
        """当提供 `escalation_features` 时强制执行开放非空有限标量映射校验（C0-D4）。"""
        if value is None:
            return None
        return _validate_open_scalar_feature_map(value, "KevEvalRequestDTO.escalation_features")

    @model_validator(mode="after")
    def _validate_task_payload_consistency(self) -> KevEvalRequestDTO:
        """校验 `ACTION_RANK` 与 `STEP_ESCALATION` 两种任务类型的必填载荷与候选 ID 唯一性（AC-05.4）。"""
        if self.task_type == KevTaskTypeEnum.ACTION_RANK:
            if not self.candidates:
                raise ValueError("KevEvalRequestDTO 当 task_type='ACTION_RANK' 时必须提供非空 candidates")
            seen_ids: set[str] = set()
            for candidate in self.candidates:
                if candidate.candidate_id in seen_ids:
                    raise ValueError(
                        f"KevEvalRequestDTO.candidates 存在重复 candidate_id：{candidate.candidate_id!r}"
                    )
                seen_ids.add(candidate.candidate_id)
        elif self.task_type == KevTaskTypeEnum.STEP_ESCALATION:
            if self.escalation_features is None:
                raise ValueError(
                    "KevEvalRequestDTO 当 task_type='STEP_ESCALATION' 时必须提供非空 escalation_features"
                )
        return self


class KevScoredActionDTO(Civ5OrchestratorBaseDTO):
    """Kev 判别器输出的单个候选动作评分与评级条目契约。

    做什么：
        关联原 `candidate_id`，给出四档评级（`rank_tier`）、有限浮点得分（`score`）、
        约束在 `[0.0, 1.0]` 的置信度（`confidence`）与简要判别理由。

    为什么这么做（AC-05.4）：
        严格限制 `confidence` 区间与有限浮点性质，保证下游置信度阈值路由逻辑稳定可靠。
    """

    candidate_id: str = Field(min_length=1)
    rank_tier: ActionRankTierEnum
    score: float
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = ""

    @field_validator("candidate_id")
    @classmethod
    def _check_candidate_id(cls, value: str) -> str:
        """校验候选动作 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(
            value, "KevScoredActionDTO.candidate_id", forbid_inner_ws=True
        )

    @field_validator("score", mode="before")
    @classmethod
    def _check_score_finite(cls, value: Any) -> float:
        """校验评分字段为有限浮点数且非布尔值。"""
        return _validate_finite_float(value, "KevScoredActionDTO.score")

    @field_validator("confidence", mode="before")
    @classmethod
    def _check_confidence_finite(cls, value: Any) -> float:
        """校验置信度为有限浮点数且非布尔值（随后由 Field 约束在 `[0.0, 1.0]`）。"""
        return _validate_finite_float(value, "KevScoredActionDTO.confidence")


class KevEvalResultDTO(Civ5OrchestratorBaseDTO):
    """`ModelFactoryPort.evaluate_kev` 统一战术判别结果契约。

    做什么：
        承载对应任务类型的输出：动作排序模式输出 `scored_actions` 与可选推荐 `selected_candidate_id`；
        步后中断模式输出 `escalation_level` 与 `escalation_reason`；同时记录整体置信度、命中后端与耗时。

    为什么这么做：
        在契约层校验任务类型与输出载荷一致性，避免消费方读取到缺失 `escalation_level`
        或引用不存在 `selected_candidate_id` 的异常结果。
    """

    task_type: KevTaskTypeEnum
    scored_actions: list[KevScoredActionDTO] = Field(default_factory=list)
    selected_candidate_id: str | None = None
    escalation_level: EscalationLevelEnum | None = None
    escalation_reason: str = ""
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    backend_used: str = ""
    latency_ms: int = Field(default=0, ge=0)

    @field_validator("latency_ms", mode="before")
    @classmethod
    def _check_latency_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入推理耗时毫秒数。"""
        return _reject_bool_as_int(value, "KevEvalResultDTO.latency_ms")

    @field_validator("confidence", mode="before")
    @classmethod
    def _check_confidence_finite(cls, value: Any) -> float:
        """校验整体置信度为有限浮点数且非布尔值。"""
        return _validate_finite_float(value, "KevEvalResultDTO.confidence")

    @field_validator("selected_candidate_id")
    @classmethod
    def _check_optional_selected_candidate_id(cls, value: str | None) -> str | None:
        """校验可选 `selected_candidate_id` 若非空则去除空白后非空且不含内部空白。"""
        if value is None:
            return None
        return _validate_non_blank_str(
            value, "KevEvalResultDTO.selected_candidate_id", forbid_inner_ws=True
        )

    @model_validator(mode="after")
    def _validate_result_consistency(self) -> KevEvalResultDTO:
        """校验判别结果与任务类型严格匹配，且 `selected_candidate_id` 必存在于评分列表中。"""
        if self.task_type == KevTaskTypeEnum.ACTION_RANK:
            if not self.scored_actions:
                raise ValueError("KevEvalResultDTO 当 task_type='ACTION_RANK' 时必须包含非空 scored_actions")
            candidate_ids = {item.candidate_id for item in self.scored_actions}
            if len(candidate_ids) != len(self.scored_actions):
                raise ValueError("KevEvalResultDTO.scored_actions 不允许包含重复 candidate_id")
            if self.selected_candidate_id is not None and self.selected_candidate_id not in candidate_ids:
                raise ValueError(
                    f"KevEvalResultDTO.selected_candidate_id ({self.selected_candidate_id!r}) "
                    "不在 scored_actions 列表内"
                )
        elif self.task_type == KevTaskTypeEnum.STEP_ESCALATION:
            if self.escalation_level is None:
                raise ValueError(
                    "KevEvalResultDTO 当 task_type='STEP_ESCALATION' 时必须提供非空 escalation_level"
                )
        return self


# =============================================================================
# 四、 在线蒸馏轨迹、Tier 2 追溯、在途标记与执行摘要 DTO（4 个）
# =============================================================================


class JevStepTrajectoryDTO(Civ5OrchestratorBaseDTO):
    """兼容 `jev_traj_v1` 协议的单步在线蒸馏样本契约。

    做什么：
        记录 Tier 3 某一步决策时的博弈状态标量特征（`state_features`）、选中动作、Kev 判别结论、
        即时规则合规分（`immediate_rule_score`）、Turn `N+1` 延迟回填字段（`survived_next_turn` /
        `next_turn_hp_delta` / `outcome_score`）及可选人类纠偏标签（`human_override_label`）。

    为什么这么做（C0-D4 / AC-05.3）：
        同时满足模块 4 在线非阻塞 JSONL 采集与模块 5 监督微调/DPO 数据筛选需求，
        并通过 `schema_version="jev_traj_v1"` 与开放标量特征护栏保证跨版本长期演进兼容。
    """

    schema_version: Literal["jev_traj_v1"] = JEV_TRAJ_SCHEMA_VERSION
    record_id: str = Field(min_length=1)
    game_id: str = Field(min_length=1)
    turn_number: int = Field(ge=0)
    step_index: int = Field(ge=0)
    unit_ref: str | int
    task_id: str | None = None
    state_features: dict[str, FeatureScalar]
    feature_schema_tag: str | None = None
    chosen_action_type: str = Field(min_length=1)
    chosen_candidate_id: str | None = None
    kev_rank_tier: ActionRankTierEnum | None = None
    kev_escalation_level: EscalationLevelEnum | None = None
    immediate_rule_score: float = 0.0
    survived_next_turn: bool | None = None
    next_turn_hp_delta: int | None = None
    outcome_score: float | None = None
    human_override_label: str | None = None
    recorded_at_iso: str = Field(min_length=1)

    @field_validator("turn_number", "step_index", "next_turn_hp_delta", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入回合号、步进序号与下回合血量变化字段。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "JevStepTrajectoryDTO 整数字段")

    @field_validator("survived_next_turn", mode="before")
    @classmethod
    def _check_survived_strict_bool(cls, value: Any) -> bool | None:
        """校验可选 `survived_next_turn` 为严格布尔值，防止 `'false'` 等字符串被静默转换。"""
        if value is None:
            return None
        return _validate_strict_bool(value, "JevStepTrajectoryDTO.survived_next_turn")

    @field_validator("record_id", "game_id")
    @classmethod
    def _check_strict_ids(cls, value: str) -> str:
        """校验样本记录 ID 与对局 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "JevStepTrajectoryDTO 标识字段", forbid_inner_ws=True)

    @field_validator("task_id", "chosen_candidate_id")
    @classmethod
    def _check_optional_strict_ids(cls, value: str | None) -> str | None:
        """校验可选 `task_id` 与 `chosen_candidate_id` 若非空则不含空白字符。"""
        if value is None:
            return None
        return _validate_non_blank_str(
            value, "JevStepTrajectoryDTO 可选标识字段", forbid_inner_ws=True
        )

    @field_validator("chosen_action_type", "recorded_at_iso")
    @classmethod
    def _check_non_blank_texts(cls, value: str) -> str:
        """校验动作类型与记录时间戳去空白后非空。"""
        return _validate_non_blank_str(value, "JevStepTrajectoryDTO 文本字段")

    @field_validator("unit_ref", mode="before")
    @classmethod
    def _check_unit_ref(cls, value: Any) -> str | int:
        """校验单位引用兼容短码与真实整数 ID 且非布尔值。"""
        return _validate_entity_ref(value, "JevStepTrajectoryDTO.unit_ref")

    @field_validator("state_features", mode="before")
    @classmethod
    def _check_state_features(cls, value: Any) -> dict[str, FeatureScalar]:
        """校验博弈状态特征为开放非空有限标量映射（C0-D4 / AC-05.3）。"""
        return _validate_open_scalar_feature_map(value, "JevStepTrajectoryDTO.state_features")

    @field_validator("immediate_rule_score", "outcome_score", mode="before")
    @classmethod
    def _check_scores_finite(cls, value: Any) -> float | None:
        """校验即时规则分与回填战损交换分为有限浮点数且非布尔值。"""
        if value is None:
            return None
        return _validate_finite_float(value, "JevStepTrajectoryDTO 评分字段")


class Tier2TraceRecordDTO(Civ5OrchestratorBaseDTO):
    """Tier 2 参谋长拆单决策追溯轨迹契约。

    做什么：
        记录参谋长拆单关联的对局/回合、所依赖的战略文书 ID、输入态势图引用 ID 列表、
        调用过的只读工具名序列、最终产出的双轨 `TaskPackageDTO` 列表、同回合重排次数及人类纠偏标签。

    为什么这么做：
        供 `TrajectoryLoggerPort.log_tier2_trace` 落盘审计与未来 M5 策略蒸馏分析，
        同时通过图像引用安全校验确保不混入原始图像字节。
    """

    trace_id: str = Field(min_length=1)
    game_id: str = Field(min_length=1)
    turn_number: int = Field(ge=0)
    directive_id: str | None = None
    input_image_ref_ids: list[str] = Field(default_factory=list)
    tool_call_names: list[str] = Field(default_factory=list)
    planned_tasks: list[TaskPackageDTO] = Field(default_factory=list)
    replan_attempt: int = Field(default=0, ge=0)
    human_override_label: str | None = None
    recorded_at_iso: str = Field(min_length=1)

    @field_validator("turn_number", "replan_attempt", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入回合号与重排尝试次数。"""
        return _reject_bool_as_int(value, "Tier2TraceRecordDTO 整数字段")

    @field_validator("trace_id", "game_id")
    @classmethod
    def _check_strict_ids(cls, value: str) -> str:
        """校验追溯 ID 与对局 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "Tier2TraceRecordDTO 标识字段", forbid_inner_ws=True)

    @field_validator("directive_id")
    @classmethod
    def _check_optional_directive_id(cls, value: str | None) -> str | None:
        """校验可选 `directive_id` 若非空则去除空白后非空且不含内部空白。"""
        if value is None:
            return None
        return _validate_non_blank_str(
            value, "Tier2TraceRecordDTO.directive_id", forbid_inner_ws=True
        )

    @field_validator("recorded_at_iso")
    @classmethod
    def _check_recorded_at(cls, value: str) -> str:
        """校验记录时间戳去除空白后非空。"""
        return _validate_non_blank_str(value, "Tier2TraceRecordDTO.recorded_at_iso")

    @field_validator("input_image_ref_ids")
    @classmethod
    def _check_input_image_ref_ids(cls, values: list[str]) -> list[str]:
        """逐项校验输入图像引用 ID 严禁混入 Base64 载荷、路径或空白（M4-R04）。"""
        return [
            _validate_safe_image_ref_id(ref_id, f"Tier2TraceRecordDTO.input_image_ref_ids[{idx}]")
            for idx, ref_id in enumerate(values)
        ]

    @field_validator("tool_call_names", mode="before")
    @classmethod
    def _check_tool_call_names(cls, values: Any) -> list[str]:
        """校验调用工具名列表各元素非空且不含内部空白。"""
        return _validate_id_list(values, "Tier2TraceRecordDTO.tool_call_names")


class Tier3InFlightMarkerDTO(Civ5OrchestratorBaseDTO):
    """Tier 3 写循环崩溃防重放轻量在途标记契约。

    做什么：
        在 `Tier3ExecutorNode` 启动写操作循环前原子落盘对局 ID、回合号、批次 ID、执行前 `turn_seq`、
        本批次涉及的候选高危授权 ID 列表及启动时间戳。

    为什么这么做（M4-SYNC-01 / AC-05.4）：
        若进程在 Tier 3 写循环中途意外崩溃，重启后 `enter_tier3_inflight` 检测到未封口的旧标记，
        即可立即禁止盲目重放旧指令队列，冻结 `candidate_grant_ids` 进入 `pending_reconcile_grant_ids`
        并触发残局重扫重规划，彻底防止高危动作双花。
    """

    game_id: str = Field(min_length=1)
    turn_number: int = Field(ge=0)
    batch_id: str = Field(min_length=1)
    pre_turn_seq: int = Field(ge=0)
    candidate_grant_ids: list[str] = Field(default_factory=list)
    started_at_iso: str = Field(min_length=1)

    @field_validator("turn_number", "pre_turn_seq", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入回合号与执行前 `turn_seq`。"""
        return _reject_bool_as_int(value, "Tier3InFlightMarkerDTO 整数字段")

    @field_validator("game_id", "batch_id")
    @classmethod
    def _check_strict_ids(cls, value: str) -> str:
        """校验对局 ID 与批次 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(
            value, "Tier3InFlightMarkerDTO 标识字段", forbid_inner_ws=True
        )

    @field_validator("candidate_grant_ids", mode="before")
    @classmethod
    def _check_candidate_grant_ids(cls, values: Any) -> list[str]:
        """校验候选高危授权 ID 列表各项非空、无内部空白且列表内唯一。"""
        return _validate_id_list(
            values, "Tier3InFlightMarkerDTO.candidate_grant_ids", require_unique=True
        )

    @field_validator("started_at_iso")
    @classmethod
    def _check_started_at(cls, value: str) -> str:
        """校验在途标记启动时间戳去除空白后非空。"""
        return _validate_non_blank_str(value, "Tier3InFlightMarkerDTO.started_at_iso")


class Tier3RunSummaryDTO(Civ5OrchestratorBaseDTO):
    """Tier 3 批次执行退出时写回父图 Checkpoint 的粗粒度摘要契约。

    做什么：
        汇总本批次执行步数统计、外置全量步进明细文件指针（`step_log_ref_id`）、
        已核销高危授权列表（`consumed_grant_ids`）、待对账冻结高危授权列表（`pending_reconcile_grant_ids`）、
        退出时的中断升级等级、崩溃恢复标志（`crash_recovered`）及面向交接文书的文本摘要。

    为什么这么做（AC-05.4）：
        将重型原子步明细外置存储以保持 SQLite Checkpoint 轻量化，同时在契约层保证
        `consumed_grant_ids` 与 `pending_reconcile_grant_ids` 严格互斥，守住三态授权账本一致性。
    """

    batch_id: str = Field(min_length=1)
    turn_number: int = Field(ge=0)
    executed_steps: int = Field(default=0, ge=0)
    succeeded_steps: int = Field(default=0, ge=0)
    failed_steps: int = Field(default=0, ge=0)
    step_log_ref_id: str = Field(min_length=1)
    consumed_grant_ids: list[str] = Field(default_factory=list)
    pending_reconcile_grant_ids: list[str] = Field(default_factory=list)
    escalation_level: EscalationLevelEnum = EscalationLevelEnum.LEVEL_0
    escalation_reason: str = ""
    crash_recovered: bool = False
    summary_text: str = ""

    @field_validator("turn_number", "executed_steps", "succeeded_steps", "failed_steps", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入回合号与步数统计字段。"""
        return _reject_bool_as_int(value, "Tier3RunSummaryDTO 整数字段")

    @field_validator("batch_id", "step_log_ref_id")
    @classmethod
    def _check_strict_ids(cls, value: str) -> str:
        """校验批次 ID 与外置步进日志指针 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "Tier3RunSummaryDTO 标识字段", forbid_inner_ws=True)

    @field_validator("crash_recovered", mode="before")
    @classmethod
    def _check_crash_recovered_strict_bool(cls, value: Any) -> bool:
        """校验 `crash_recovered` 为严格布尔值，拒绝字符串或整数隐式转换。"""
        return _validate_strict_bool(value, "Tier3RunSummaryDTO.crash_recovered")

    @field_validator("consumed_grant_ids", "pending_reconcile_grant_ids", mode="before")
    @classmethod
    def _check_grant_id_lists(cls, values: Any) -> list[str]:
        """校验已核销与待对账高危授权 ID 列表元素合法性及各自列表内唯一性。"""
        return _validate_id_list(values, "Tier3RunSummaryDTO 授权 ID 列表", require_unique=True)

    @model_validator(mode="after")
    def _validate_grant_and_step_consistency(self) -> Tier3RunSummaryDTO:
        """校验已核销与待对账授权集合互斥，且成功/失败步数之和不超过已执行总步数。"""
        overlap = set(self.consumed_grant_ids) & set(self.pending_reconcile_grant_ids)
        if overlap:
            raise ValueError(
                f"Tier3RunSummaryDTO 中 consumed_grant_ids 与 pending_reconcile_grant_ids 存在冲突交集：{sorted(overlap)}"
            )
        if self.succeeded_steps + self.failed_steps > self.executed_steps:
            raise ValueError(
                "Tier3RunSummaryDTO 中 succeeded_steps + failed_steps 不能超过 executed_steps"
            )
        return self


__all__: list[str] = [
    # 常量与类型别名
    "FeatureScalar",
    "JEV_TRAJ_SCHEMA_VERSION",
    # 领域枚举（4 个 StrEnum）
    "ActionRankTierEnum",
    "EscalationLevelEnum",
    "KevTaskTypeEnum",
    "M4ModelRoleEnum",
    # 核心 DTO（8 个）
    "JevStepTrajectoryDTO",
    "KevActionCandidateInputDTO",
    "KevEvalRequestDTO",
    "KevEvalResultDTO",
    "KevScoredActionDTO",
    "Tier2TraceRecordDTO",
    "Tier3InFlightMarkerDTO",
    "Tier3RunSummaryDTO",
]

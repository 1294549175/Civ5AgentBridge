"""模块 4（基于 LangGraph 的三层指挥链编排引擎）控制面板事件与指令纯 DTO 契约层。

模块职责：
    定义无头控制面（`control_plane`）与外部交互壳（`M6-Lite` CLI / Web HUD、未来 `M6 TUI`）
    之间 100% 零 UI 耦合的双向纯数据契约：
    1. 2 个领域 `enum.StrEnum` 枚举：`OrchestratorEventTypeEnum`、`SessionRunStateEnum`；
    2. 3 个上行控制与会话状态快照 DTO：`PlayerDelegationDTO`、`UrgentInterjectionDTO`、`SessionStatusDTO`；
    3. 8 个强类型下行事件子载荷 DTO：
       `PhaseChangedPayloadDTO`、`LlmStreamChunkPayloadDTO`、`MapImageReadyPayloadDTO`、
       `GateInterruptedPayloadDTO`、`InfraFaultPayloadDTO`、`Tier3ProgressPayloadDTO`、
       `TurnHandoffCommittedPayloadDTO`、`SystemNoticePayloadDTO`；
    4. 顶层事件信封 `OrchestratorEventDTO`（强制校验 `event_type` 与子载荷 1:1 匹配，
       并强制要求 `GATE_INTERRUPTED` 与 `INFRA_FAULT` 的 `is_critical_control == True`）。

依赖边界与关联红线（M4-R01 ~ M4-R08 / M4-SYNC-01 / AC-02 / AC-06）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.llm`、`.orchestrator`、`.jev`；
    - 严禁导入 `langgraph`、`mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio`、`openai`、`PIL`、`textual`
      或任何运行态子包（`mcp_server`、`llm_gateway`、`orchestrator`、`cli_console`）；
    - 严禁调用 `print()`、直接访问 `sys.stdout`、读取环境变量或执行任何磁盘/网络 I/O；
    - 从契约层夯实 `M4-SYNC-01` 背压禁丢底线：凡关键控制事件（`GATE_INTERRUPTED` / `INFRA_FAULT`），
      必须标记 `is_critical_control=True`，显式传入 `False` 或未置 `True` 均抛出 `ValidationError`。
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any, Literal

from pydantic import ConfigDict, Field, ValidationInfo, field_validator, model_validator

from .jev import EscalationLevelEnum, M4ModelRoleEnum
from .llm import RouteTargetDTO, StreamChunkType
from .orchestrator import (
    AutonomyModeEnum,
    Civ5OrchestratorBaseDTO,
    FaultSourceNodeEnum,
    GameAdapterFaultDTO,
    GateInterruptPayloadDTO,
    ImageRefDTO,
)


# =============================================================================
# 一、 内部通用字段校验助手
# =============================================================================


def _validate_strict_bool(value: Any, field_label: str) -> bool:
    """强制校验状态/控制标志为严格 `bool` 类型，拒绝字符串或整数隐式转换。

    做什么：
        检查 `isinstance(value, bool)`，非布尔类型立即抛出 `ValueError`。

    为什么这么做：
        `is_critical_control`、`retryable`、`ledger_updated` 与 `is_overview` 均为机器生成的状态标志，
        拒绝 `'false'` / `1` 等宽松输入可防止上游契约漂移被静默吞掉。
    """
    if not isinstance(value, bool):
        raise ValueError(f"{field_label} 必须为严格布尔值")
    return value


def _reject_bool_as_int(value: Any, field_label: str) -> Any:
    """拦截布尔值伪装成整数（Python 中 `bool` 是 `int` 的子类）。

    做什么：
        检查输入是否为 `bool`，若是则立即抛出 `ValueError`。

    为什么这么做：
        事件序号、回合号、托管回合上限等整数字段若接收布尔值，容易掩盖调用方传参错误。
    """
    if isinstance(value, bool):
        raise ValueError(f"{field_label} 不允许传入布尔值")
    return value


def _validate_non_blank_str(value: str, field_label: str, *, forbid_inner_ws: bool = False) -> str:
    """校验字符串去除首尾空白后非空，并可选禁止内部空白字符。

    做什么：
        去除首尾空白后检查非空；当 `forbid_inner_ws=True` 时拒绝包含任何空白字符的标识符。

    为什么这么做：
        `event_id`、`session_id`、`thread_id`、`interjection_id` 等跨通道关联键必须保持紧凑非空。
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
        拒绝布尔值与空/含空白字符串，仅放行整数 ID 或紧致非空短码字符串。

    为什么这么做：
        `Tier3ProgressPayloadDTO.unit_ref` 用于向前端推送当前执行单位标识，需与短码体系一致。
    """
    _reject_bool_as_int(value, field_label)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return _validate_non_blank_str(value, field_label, forbid_inner_ws=True)
    raise ValueError(f"{field_label} 必须为非空短码字符串或整数 ID")


# =============================================================================
# 二、 控制平面事件与会话状态枚举（2 个标准库 StrEnum）
# =============================================================================


class OrchestratorEventTypeEnum(StrEnum):
    """编排引擎下行异步事件类型枚举。

    做什么：
        枚举 `OrchestratorEventSinkPort` 与 `ControlPlaneFacadePort.subscribe_events` 之间
        传递的 8 类标准化下行事件。

    为什么这么做：
        与 8 个强类型事件子载荷 DTO 形成 1:1 映射，方便前端（CLI / Web HUD / TUI）按类型分发渲染，
        同时识别关键控制事件（`GATE_INTERRUPTED`、`INFRA_FAULT`）实施背压禁丢保护。
    """

    PHASE_CHANGED = "PHASE_CHANGED"
    LLM_STREAM_CHUNK = "LLM_STREAM_CHUNK"
    MAP_IMAGE_READY = "MAP_IMAGE_READY"
    GATE_INTERRUPTED = "GATE_INTERRUPTED"
    INFRA_FAULT = "INFRA_FAULT"
    TIER3_PROGRESS = "TIER3_PROGRESS"
    TURN_HANDOFF_COMMITTED = "TURN_HANDOFF_COMMITTED"
    SYSTEM_NOTICE = "SYSTEM_NOTICE"


class SessionRunStateEnum(StrEnum):
    """编排会话外层运行器（`GraphRunner`）生命周期状态枚举。

    做什么：
        表征当前托管会话处于空闲（`IDLE`）、运行中（`RUNNING`）、闸门挂起待批复（`WAITING_GATE`）、
        已暂停（`PAUSED`）、已停止（`STOPPED`）或异常终止（`ERROR`）。

    为什么这么做：
        供 `ControlPlaneFacadePort.get_session_status` 向外部交互壳暴露确定性状态机视图，
        避免 UI 通过猜测内部标志位判断当前是否允许提交批复或热切模型。
    """

    IDLE = "IDLE"
    RUNNING = "RUNNING"
    WAITING_GATE = "WAITING_GATE"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"
    ERROR = "ERROR"


# =============================================================================
# 三、 上行控制与会话状态快照 DTO（3 个）
# =============================================================================


class PlayerDelegationDTO(Civ5OrchestratorBaseDTO):
    """玩家长线战略委托与可选托管停止条件契约。

    做什么：
        描述玩家下达的总体战略目标文本（`goal_text`）、可选托管最大回合数（`max_turns`）、
        可选截止回合号（`stop_at_turn`）、可选里程碑交还条件（`stop_milestones`）及更新时间戳。

    为什么这么做（M4-SYNC-01）：
        支撑 `ControlPlaneFacadePort.start_or_resume_session` 与运行期 `update_delegation`
        热更新战略委托，并在跨回合边界由 `GraphRunner` 判定是否交还控制权。
    """

    goal_text: str = Field(min_length=1)
    max_turns: int | None = Field(default=None, ge=1)
    stop_at_turn: int | None = Field(default=None, ge=1)
    stop_milestones: list[str] = Field(default_factory=list)
    updated_at_iso: str = ""

    @field_validator("max_turns", "stop_at_turn", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入托管回合上限与截止回合号。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "PlayerDelegationDTO 回合整数字段")

    @field_validator("goal_text")
    @classmethod
    def _check_goal_text(cls, value: str) -> str:
        """校验玩家战略委托正文去除空白后非空。"""
        return _validate_non_blank_str(value, "PlayerDelegationDTO.goal_text")

    @field_validator("stop_milestones")
    @classmethod
    def _check_stop_milestones(cls, values: list[str]) -> list[str]:
        """校验里程碑停止条件列表各项去除空白后非空。"""
        return [
            _validate_non_blank_str(item, f"PlayerDelegationDTO.stop_milestones[{idx}]")
            for idx, item in enumerate(values)
        ]


class UrgentInterjectionDTO(Civ5OrchestratorBaseDTO):
    """玩家运行期紧急插入指令载荷契约。

    做什么：
        承载全局唯一插入 ID（`interjection_id`）、玩家紧急干预正文（`text`）、
        单调递增序号（`seq`）及创建时间戳（`created_at_iso`）。

    为什么这么做：
        由 `RuntimeControlService` 独立托管并由子图思考取消恢复分支或 `Tier3ExecutorNode`
        步前预检原子消费（`consume_interjection`），杜绝外部事件并发篡改 LangGraph State。
    """

    interjection_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    seq: int = Field(ge=0)
    created_at_iso: str = Field(min_length=1)

    @field_validator("seq", mode="before")
    @classmethod
    def _check_seq_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入紧急插入序号。"""
        return _reject_bool_as_int(value, "UrgentInterjectionDTO.seq")

    @field_validator("interjection_id")
    @classmethod
    def _check_interjection_id(cls, value: str) -> str:
        """校验紧急插入 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(
            value, "UrgentInterjectionDTO.interjection_id", forbid_inner_ws=True
        )

    @field_validator("text", "created_at_iso")
    @classmethod
    def _check_non_blank_texts(cls, value: str) -> str:
        """校验紧急插入正文与时间戳去除空白后非空。"""
        return _validate_non_blank_str(value, "UrgentInterjectionDTO 文本字段")


class SessionStatusDTO(Civ5OrchestratorBaseDTO):
    """编排会话运行态只读综合快照契约。

    做什么：
        聚合会话 ID、运行状态（`SessionRunStateEnum`）、当前对局与回合号、所处阶段名、
        实时自治档位（`AutonomyModeEnum`）、当前生效的玩家委托（`delegation`）、
        当前挂起闸门载荷（`pending_gate`）、多角色模型路由快照（`routing_snapshot`）及活跃 `thread_id`。

    为什么这么做：
        供 `ControlPlaneFacadePort` 全部控制方法与 `get_session_status` 返回一致的状态视图，
        使外部 CLI / Web HUD / TUI 无需拼接多次查询即可刷新完整仪表盘。
    """

    session_id: str = Field(min_length=1)
    run_state: SessionRunStateEnum
    game_id: str | None = None
    turn_number: int | None = Field(default=None, ge=0)
    current_phase: str = ""
    autonomy_mode: AutonomyModeEnum = AutonomyModeEnum.STRICT_HUMAN_IN_LOOP
    delegation: PlayerDelegationDTO | None = None
    pending_gate: GateInterruptPayloadDTO | None = None
    routing_snapshot: dict[M4ModelRoleEnum, RouteTargetDTO] = Field(default_factory=dict)
    active_thread_id: str | None = None
    updated_at_iso: str = ""

    @field_validator("turn_number", mode="before")
    @classmethod
    def _check_turn_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入当前回合号。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "SessionStatusDTO.turn_number")

    @field_validator("session_id")
    @classmethod
    def _check_session_id(cls, value: str) -> str:
        """校验会话 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "SessionStatusDTO.session_id", forbid_inner_ws=True)

    @field_validator("game_id", "active_thread_id")
    @classmethod
    def _check_optional_strict_ids(cls, value: str | None) -> str | None:
        """校验可选 `game_id` 与 `active_thread_id` 非空且不含内部空白。"""
        if value is None:
            return None
        return _validate_non_blank_str(value, "SessionStatusDTO 可选标识字段", forbid_inner_ws=True)


# =============================================================================
# 四、 下行异步事件子载荷 DTO（8 个）
# =============================================================================


class PhaseChangedPayloadDTO(Civ5OrchestratorBaseDTO):
    """编排图阶段/节点流转事件子载荷（对应 `PHASE_CHANGED`）。

    做什么：
        记录状态图从 `from_phase` 迁移至 `to_phase` 的回合号、触发节点名与补充说明。

    为什么这么做：
        让外部交互壳实时显示当前处于回合初同步、Tier 1 谋划、PlanAudit 预审、Tier 3 执行或收尾同步。
    """

    from_phase: str = ""
    to_phase: str = Field(min_length=1)
    turn_number: int = Field(ge=0)
    node_name: str = ""
    detail: str = ""

    @field_validator("turn_number", mode="before")
    @classmethod
    def _check_turn_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入回合号。"""
        return _reject_bool_as_int(value, "PhaseChangedPayloadDTO.turn_number")

    @field_validator("to_phase")
    @classmethod
    def _check_to_phase(cls, value: str) -> str:
        """校验目标阶段名称去除空白后非空。"""
        return _validate_non_blank_str(value, "PhaseChangedPayloadDTO.to_phase")


class LlmStreamChunkPayloadDTO(Civ5OrchestratorBaseDTO):
    """大模型思考或正文流式分块事件子载荷（对应 `LLM_STREAM_CHUNK`）。

    做什么：
        透传发声角色（`M4ModelRoleEnum`）、分块类型（`THINKING` / `TEXT`）、增量文本内容、
        命中 Provider 标识及分块序号。

    为什么这么做：
        与 `llm_gateway.StreamEvent` 语义对齐但保持控制面角色枚举统一，便于慢消费者场景下
        由事件总线对高频流式分块单独实施限流或合并，而不影响关键控制事件。
    """

    role: M4ModelRoleEnum
    chunk_type: StreamChunkType
    content: str
    provider_id: str = ""
    chunk_seq: int = Field(default=0, ge=0)

    @field_validator("chunk_seq", mode="before")
    @classmethod
    def _check_chunk_seq_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入流式分块序号。"""
        return _reject_bool_as_int(value, "LlmStreamChunkPayloadDTO.chunk_seq")


class MapImageReadyPayloadDTO(Civ5OrchestratorBaseDTO):
    """新态势图资产落盘就绪通知子载荷（对应 `MAP_IMAGE_READY`）。

    做什么：
        推送不可变轻量引用 `image_ref`（不含二进制字节）、关联短码条目数及是否为全景概览图标志。

    为什么这么做（M4-R04）：
        驱动 `M6-Lite` 本地 `127.0.0.1` Web HUD 通过 SSE 自动刷新最新态势图与短码索引表，
        同时严守事件流零图像二进制载荷原则。
    """

    image_ref: ImageRefDTO
    short_code_count: int = Field(default=0, ge=0)
    is_overview: bool = True

    @field_validator("short_code_count", mode="before")
    @classmethod
    def _check_count_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入短码条目数。"""
        return _reject_bool_as_int(value, "MapImageReadyPayloadDTO.short_code_count")

    @field_validator("is_overview", mode="before")
    @classmethod
    def _check_is_overview_strict_bool(cls, value: Any) -> bool:
        """校验 `is_overview` 为严格布尔值。"""
        return _validate_strict_bool(value, "MapImageReadyPayloadDTO.is_overview")


class GateInterruptedPayloadDTO(Civ5OrchestratorBaseDTO):
    """人类闸门挂起事件子载荷（对应 `GATE_INTERRUPTED`，必须标记 `is_critical_control=True`）。

    做什么：
        封装完整的 `GateInterruptPayloadDTO` 与所属 LangGraph `thread_id`，供交互壳弹窗展示并提交批复。

    为什么这么做：
        确保外部 UI 收到闸门通知时即拥有展示与回复所需的全部上下文及幂等 `interrupt_id`。
    """

    gate_payload: GateInterruptPayloadDTO
    thread_id: str = Field(min_length=1)

    @field_validator("thread_id")
    @classmethod
    def _check_thread_id(cls, value: str) -> str:
        """校验 `thread_id` 非空且不含内部空白。"""
        return _validate_non_blank_str(
            value, "GateInterruptedPayloadDTO.thread_id", forbid_inner_ws=True
        )


class InfraFaultPayloadDTO(Civ5OrchestratorBaseDTO):
    """基础设施故障告警事件子载荷（对应 `INFRA_FAULT`，必须标记 `is_critical_control=True`）。

    做什么：
        携带故障源节点（`FaultSourceNodeEnum`）、可选底层适配器故障详情（`GameAdapterFaultDTO`）、
        标准化错误码、脱敏摘要、是否可重试标志及关联闸门 `interrupt_id`。

    为什么这么做：
        当 MCP 断连或大模型 API 故障触发挂起时，保障前端第一时间展示可操作的故障排查与恢复提示。
    """

    failed_source: FaultSourceNodeEnum
    fault: GameAdapterFaultDTO | None = None
    error_code: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    retryable: bool = True
    interrupt_id: str | None = None

    @field_validator("error_code")
    @classmethod
    def _check_error_code(cls, value: str) -> str:
        """校验错误码非空且不含内部空白。"""
        return _validate_non_blank_str(value, "InfraFaultPayloadDTO.error_code", forbid_inner_ws=True)

    @field_validator("summary")
    @classmethod
    def _check_summary(cls, value: str) -> str:
        """校验脱敏故障摘要去除空白后非空。"""
        return _validate_non_blank_str(value, "InfraFaultPayloadDTO.summary")

    @field_validator("retryable", mode="before")
    @classmethod
    def _check_retryable_strict_bool(cls, value: Any) -> bool:
        """校验 `retryable` 为严格布尔值。"""
        return _validate_strict_bool(value, "InfraFaultPayloadDTO.retryable")

    @field_validator("interrupt_id")
    @classmethod
    def _check_interrupt_id(cls, value: str | None) -> str | None:
        """校验可选关联 `interrupt_id` 非空且不含内部空白。"""
        if value is None:
            return None
        return _validate_non_blank_str(
            value, "InfraFaultPayloadDTO.interrupt_id", forbid_inner_ws=True
        )


class Tier3ProgressPayloadDTO(Civ5OrchestratorBaseDTO):
    """Tier 3 批次步进执行进度事件子载荷（对应 `TIER3_PROGRESS`）。

    做什么：
        汇报当前批次 ID、已执行步序号、计划任务总数、当前操作单位引用、动作摘要及中断升级等级。

    为什么这么做：
        在不将重型步进明细塞入控制面事件流的前提下，为前端提供实时进度条与异常升级可见性。
    """

    batch_id: str = Field(min_length=1)
    step_index: int = Field(ge=0)
    total_planned_tasks: int = Field(default=0, ge=0)
    unit_ref: str | int | None = None
    action_summary: str = ""
    escalation_level: EscalationLevelEnum = EscalationLevelEnum.LEVEL_0

    @field_validator("step_index", "total_planned_tasks", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入步序号与计划任务总数。"""
        return _reject_bool_as_int(value, "Tier3ProgressPayloadDTO 整数字段")

    @field_validator("batch_id")
    @classmethod
    def _check_batch_id(cls, value: str) -> str:
        """校验批次 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(
            value, "Tier3ProgressPayloadDTO.batch_id", forbid_inner_ws=True
        )

    @field_validator("unit_ref", mode="before")
    @classmethod
    def _check_unit_ref(cls, value: Any) -> str | int | None:
        """校验可选单位引用兼容短码与真实整数 ID 且非布尔值。"""
        if value is None:
            return None
        return _validate_entity_ref(value, "Tier3ProgressPayloadDTO.unit_ref")


class TurnHandoffCommittedPayloadDTO(Civ5OrchestratorBaseDTO):
    """回合终版交接文书提交完成事件子载荷（对应 `TURN_HANDOFF_COMMITTED`）。

    做什么：
        通知外层交互壳某回合终版交接档案已原子落盘，包含对局 ID、回合号、落盘路径、
        战略账本是否同步更新标志及简明回合结语。

    为什么这么做：
        标志着广义单回合完整闭环，便于 CLI/TUI 展示回合回顾摘要与归档位置。
    """

    game_id: str = Field(min_length=1)
    turn_number: int = Field(ge=0)
    handoff_path: str = Field(min_length=1)
    ledger_updated: bool = False
    summary: str = ""

    @field_validator("turn_number", mode="before")
    @classmethod
    def _check_turn_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入回合号。"""
        return _reject_bool_as_int(value, "TurnHandoffCommittedPayloadDTO.turn_number")

    @field_validator("game_id")
    @classmethod
    def _check_game_id(cls, value: str) -> str:
        """校验对局 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(
            value, "TurnHandoffCommittedPayloadDTO.game_id", forbid_inner_ws=True
        )

    @field_validator("ledger_updated", mode="before")
    @classmethod
    def _check_ledger_updated_strict_bool(cls, value: Any) -> bool:
        """校验 `ledger_updated` 为严格布尔值。"""
        return _validate_strict_bool(value, "TurnHandoffCommittedPayloadDTO.ledger_updated")

    @field_validator("handoff_path")
    @classmethod
    def _check_handoff_path(cls, value: str) -> str:
        """校验交接档案落盘路径去除空白后非空。"""
        return _validate_non_blank_str(value, "TurnHandoffCommittedPayloadDTO.handoff_path")


class SystemNoticePayloadDTO(Civ5OrchestratorBaseDTO):
    """通用系统提示、自治模式切换或委托更新通知子载荷（对应 `SYSTEM_NOTICE`）。

    做什么：
        承载通知级别（`INFO`/`WARNING`/`ERROR`）、可选机器码、可读消息正文与结构化补充详情。

    为什么这么做：
        用于承载运行期自治档位切换、模型热切完成、委托更新广播等非阻塞系统通知。
    """

    level: Literal["INFO", "WARNING", "ERROR"] = "INFO"
    code: str = ""
    message: str = Field(min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("message")
    @classmethod
    def _check_message(cls, value: str) -> str:
        """校验系统通知正文去除空白后非空。"""
        return _validate_non_blank_str(value, "SystemNoticePayloadDTO.message")


# 顶层事件子载荷联合类型别名
type OrchestratorEventPayload = (
    PhaseChangedPayloadDTO
    | LlmStreamChunkPayloadDTO
    | MapImageReadyPayloadDTO
    | GateInterruptedPayloadDTO
    | InfraFaultPayloadDTO
    | Tier3ProgressPayloadDTO
    | TurnHandoffCommittedPayloadDTO
    | SystemNoticePayloadDTO
)

# 事件类型与子载荷 DTO 类的 1:1 映射表（用于定向反序列化与类型强校验）
_EVENT_TYPE_TO_PAYLOAD_CLS: dict[OrchestratorEventTypeEnum, type[Civ5OrchestratorBaseDTO]] = {
    OrchestratorEventTypeEnum.PHASE_CHANGED: PhaseChangedPayloadDTO,
    OrchestratorEventTypeEnum.LLM_STREAM_CHUNK: LlmStreamChunkPayloadDTO,
    OrchestratorEventTypeEnum.MAP_IMAGE_READY: MapImageReadyPayloadDTO,
    OrchestratorEventTypeEnum.GATE_INTERRUPTED: GateInterruptedPayloadDTO,
    OrchestratorEventTypeEnum.INFRA_FAULT: InfraFaultPayloadDTO,
    OrchestratorEventTypeEnum.TIER3_PROGRESS: Tier3ProgressPayloadDTO,
    OrchestratorEventTypeEnum.TURN_HANDOFF_COMMITTED: TurnHandoffCommittedPayloadDTO,
    OrchestratorEventTypeEnum.SYSTEM_NOTICE: SystemNoticePayloadDTO,
}

# 背压禁丢的关键控制事件集合（M4-SYNC-01 / AC-06.2）
_CRITICAL_CONTROL_EVENT_TYPES: frozenset[OrchestratorEventTypeEnum] = frozenset(
    {
        OrchestratorEventTypeEnum.GATE_INTERRUPTED,
        OrchestratorEventTypeEnum.INFRA_FAULT,
    }
)


# =============================================================================
# 五、 顶层事件信封 DTO
# =============================================================================


class OrchestratorEventDTO(Civ5OrchestratorBaseDTO):
    """编排引擎与外部交互壳之间的统一顶层下行异步事件信封契约。

    做什么：
        封装事件唯一 ID、全局序号（`seq`）、事件类型（`event_type`）、可选对局/回合上下文、
        ISO 时间戳、关键控制背压禁丢标记（`is_critical_control`）及强类型子载荷（`payload`）。

    为什么这么做（M4-SYNC-01 / AC-06.2）：
        1. 借助前置路由解析与后置类型核验，确保 `event_type` 与 8 类子载荷 DTO 严格 1:1 绑定，
           在 `model_dump_json()` -> `model_validate_json()` 往返中零歧义还原原始子载荷类型；
        2. 强制要求 `GATE_INTERRUPTED` 与 `INFRA_FAULT` 的 `is_critical_control == True`
           （显式传入 `False` 或漏标必须抛出 `ValidationError`），从契约层夯实关键控制事件禁丢底线。
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    event_id: str = Field(min_length=1)
    seq: int = Field(ge=0)
    event_type: OrchestratorEventTypeEnum
    game_id: str | None = None
    turn_number: int | None = Field(default=None, ge=0)
    timestamp_iso: str = Field(min_length=1)
    is_critical_control: bool = False
    payload: OrchestratorEventPayload

    @field_validator("payload", mode="before")
    @classmethod
    def _coerce_typed_payload(cls, value: Any, info: ValidationInfo) -> Any:
        """在字典/JSON 反序列化阶段按 `event_type` 定向解析 `payload`，并保留 `('payload', ...)` 错误路径。"""
        if not isinstance(value, Mapping):
            return value
        event_type = info.data.get("event_type")
        if not isinstance(event_type, OrchestratorEventTypeEnum):
            return value
        target_cls = _EVENT_TYPE_TO_PAYLOAD_CLS.get(event_type)
        if target_cls is None:
            return value
        return target_cls.model_validate(value)

    @field_validator("seq", "turn_number", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入事件序号与回合号。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "OrchestratorEventDTO 整数字段")

    @field_validator("event_id")
    @classmethod
    def _check_event_id(cls, value: str) -> str:
        """校验事件唯一 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "OrchestratorEventDTO.event_id", forbid_inner_ws=True)

    @field_validator("game_id")
    @classmethod
    def _check_game_id(cls, value: str | None) -> str | None:
        """校验可选对局 ID 非空且不含内部空白。"""
        if value is None:
            return None
        return _validate_non_blank_str(value, "OrchestratorEventDTO.game_id", forbid_inner_ws=True)

    @field_validator("timestamp_iso")
    @classmethod
    def _check_timestamp(cls, value: str) -> str:
        """校验事件时间戳去除空白后非空。"""
        return _validate_non_blank_str(value, "OrchestratorEventDTO.timestamp_iso")

    @field_validator("is_critical_control", mode="before")
    @classmethod
    def _check_critical_flag_strict_bool(cls, value: Any) -> bool:
        """强制 `is_critical_control` 必须为严格布尔类型，避免整数或字符串隐式真值误标。"""
        return _validate_strict_bool(value, "OrchestratorEventDTO.is_critical_control")

    @model_validator(mode="after")
    def _validate_payload_type_and_critical_flag(self) -> OrchestratorEventDTO:
        """校验 `event_type` 与 `payload` 严格 1:1 匹配，并强制关键控制事件 `is_critical_control == True`（AC-06.2）。"""
        expected_cls = _EVENT_TYPE_TO_PAYLOAD_CLS[self.event_type]
        if not isinstance(self.payload, expected_cls):
            raise ValueError(
                f"OrchestratorEventDTO 当 event_type={self.event_type.value!r} 时，"
                f"payload 必须为 {expected_cls.__name__}，实际收到 {type(self.payload).__name__}"
            )
        if self.event_type in _CRITICAL_CONTROL_EVENT_TYPES and not self.is_critical_control:
            raise ValueError(
                f"OrchestratorEventDTO 当 event_type={self.event_type.value!r} 时，"
                "必须显式设置 is_critical_control=True（背压禁丢红线）"
            )
        return self


__all__: list[str] = [
    # 领域枚举（2 个 StrEnum）
    "OrchestratorEventTypeEnum",
    "SessionRunStateEnum",
    # 控制与会话状态 DTO（3 个）
    "PlayerDelegationDTO",
    "SessionStatusDTO",
    "UrgentInterjectionDTO",
    # 下行事件子载荷 DTO（8 个）
    "GateInterruptedPayloadDTO",
    "InfraFaultPayloadDTO",
    "LlmStreamChunkPayloadDTO",
    "MapImageReadyPayloadDTO",
    "PhaseChangedPayloadDTO",
    "SystemNoticePayloadDTO",
    "Tier3ProgressPayloadDTO",
    "TurnHandoffCommittedPayloadDTO",
    # 顶层事件信封与联合类型别名
    "OrchestratorEventDTO",
    "OrchestratorEventPayload",
]

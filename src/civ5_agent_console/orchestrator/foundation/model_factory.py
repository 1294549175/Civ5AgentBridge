"""多角色模型工厂、前缀锚定生成、可取消推理作用域与 Kev 双模判别实现（`orchestrator.foundation.model_factory`）。

模块职责：
    1. 定义冻结配置类 `ModelFactoryConfig`，严格校验上下文预算、折叠尾长与超时参数；
    2. 实现线程安全的 `ManagedLlmCancelScope`（对齐 `LlmCancelScopePort`），支持跨线程非阻塞取消、
       事件循环线程边界校验与全路径单次取消派发保护，杜绝双重取消中断 Provider 清理及锁重入死锁；
    3. 实现 `ModelFactory`（对齐 `ModelFactoryPort`），薄封装已封版 `llm_gateway` 并提供：
       - KV-Cache 友好的静态前缀顺序锚定与记忆块置顶；
       - 超上下文预算时按 `call_id` / `tool_call_id` 配对链对齐的一次性 LLM 摘要折叠；
       - 仅对实际出站消息执行的 `ImageRef` 延迟读盘与本地路径物化；
       - 强类型 `OrchestratorEventDTO(LLM_STREAM_CHUNK)` 流式事件转发与异常隔离；
       - `evaluate_kev` 通用零规则耦合确定性评估桩（`mock`）与单次路由解析结构化判别（非 `mock`）；
       - 运行期角色路由原子热切换、快照读取及受等待者取消隔离保护的有序排空关闭 `aclose()`。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R03 / M4-R04 / M4-R08 / P4-D4 / AC-02 / AC-06 ~ AC-09）：
    - 仅允许导入 Python 标准库、`civ5_agent_console.schemas.*`、`civ5_agent_console.orchestrator.ports`、
      同包 `._storage` 以及已封版 `civ5_agent_console.llm_gateway.*`；
    - 严禁直接、相对或动态（`__import__` / `importlib`）导入 `mcp`、`mcp_server.*`、`langgraph`、
      `PIL`、`textual`、`cli_console.*` 或其他编排器子包；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`；
    - 严禁写入任何特定游戏业务规则硬编码特征或快通道逻辑。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass
import json
import logging
import math
import threading
import time
from typing import Any, Literal
import uuid

from civ5_agent_console.llm_gateway import (
    LLMGateway,
    LLMGenerateRequest,
    StructuredOutputError,
    create_default_gateway,
)
from civ5_agent_console.orchestrator.ports import (
    MediaAssetStorePort,
    OrchestratorConfigError,
    OrchestratorEventSinkPort,
    RuntimeControlPort,
    redact_orchestrator_secrets,
)
from civ5_agent_console.schemas.events import (
    LlmStreamChunkPayloadDTO,
    OrchestratorEventDTO,
    OrchestratorEventTypeEnum,
)
from civ5_agent_console.schemas.jev import (
    ActionRankTierEnum,
    EscalationLevelEnum,
    KevEvalRequestDTO,
    KevEvalResultDTO,
    KevScoredActionDTO,
    KevTaskTypeEnum,
    M4ModelRoleEnum,
)
from civ5_agent_console.schemas.llm import (
    ImageAttachmentDTO,
    LLMMessageDTO,
    LLMResponse,
    RoleTier,
    RouteTargetDTO,
    StreamEvent,
    ToolSpecDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    GraphMessageRecordDTO,
    ModelStepOutcomeDTO,
)

from ._storage import utc_now_iso, validate_strict_int

_LOGGER = logging.getLogger(__name__)

# 静态前缀块固定分隔符：确保同回合内 system_prompt 字节完全稳定以命中 KV-Cache
STATIC_PREFIX_SEPARATOR: str = "\n\n---\n\n"

# 一次性历史消息摘要折叠系统提示词（通用对话压缩，零游戏规则耦合）
FOLD_SUMMARY_PROMPT: str = (
    "你是一名严谨的对话上下文压缩助手。请将给定的历史对话消息浓缩为简洁、准确、保留关键结论、"
    "已执行工具结果与未决约束的结构化中文摘要，严禁编造历史中未出现的事实。"
)

# 真实模型 Kev 结构化判别系统提示词（通用数值与候选评估契约，零游戏规则耦合）
KEV_EVAL_SYSTEM_PROMPT: str = (
    "你是一名严谨的结构化判别器。请根据输入的 JSON 请求载荷严格返回符合 KevEvalResultDTO "
    "契约的 JSON 结果：当 task_type 为 ACTION_RANK 时，仅对请求中已给出的合法 candidate_id 评分并"
    "给出四档评级与可选推荐 selected_candidate_id；当 task_type 为 STEP_ESCALATION 时，仅输出 "
    "escalation_level、escalation_reason 与 confidence，且必须保持 scored_actions 为空列表、"
    "selected_candidate_id 为 null。"
)

# 模块 4 三角色到已封版网关四角色的确定性映射表
_M4_TO_GATEWAY_ROLE: dict[M4ModelRoleEnum, RoleTier] = {
    M4ModelRoleEnum.TIER1_ADVISOR: "TIER1_ADVISOR",
    M4ModelRoleEnum.TIER2_CHIEF: "TIER2_CHIEF",
    M4ModelRoleEnum.KEV_JUDGE: "JEV_COLDSTART",
}

# `generate_step` 合法角色白名单
_ALLOWED_STEP_ROLES: frozenset[str] = frozenset({"TIER1_ADVISOR", "TIER2_CHIEF"})

# 确定性评估桩整数特征饱和截断边界（彻底免疫超大整数转浮点触发 OverflowError）
_KEV_INT_SATURATION_BOUND: int = 1_000_000

# 内部取消哨兵对象：用于区分作用域主动取消与正常返回结果
_CANCELLED_SENTINEL: object = object()


def _validate_positive_finite_float(value: Any, field_label: str) -> float:
    """校验配置参数为大于 0 的有限实数（拒绝 `bool`、`NaN`、`Inf` 与非正数）。

    原因：
        超时参数若传入 `bool`、`0`、负数或 `NaN`/`Inf` 会导致底层异步等待立即失效或永久挂起，
        必须在配置构造期统一拦截并转为 `OrchestratorConfigError`。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OrchestratorConfigError(
            f"{field_label} 必须为正有限实数（拒绝 bool），实际收到: {type(value).__name__}",
            details={"field": field_label},
        )
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise OrchestratorConfigError(
            f"{field_label} 超出有限浮点数范围",
            details={"field": field_label},
        ) from exc
    if not math.isfinite(numeric) or numeric <= 0.0:
        raise OrchestratorConfigError(
            f"{field_label} 必须为大于 0 的有限实数，实际收到: {value!r}",
            details={"field": field_label},
        )
    return numeric


def _normalize_numeric_feature(value: Any) -> float | None:
    """将开放特征字典中的单个数值标量安全归一化至 `(-1.0, 1.0)` 区间。

    做什么：
        1. 显式排除 `bool` 与非数值类型（返回 `None`）；
        2. 对 `int` 在转换为 `float` 前先按 `[-1_000_000, 1_000_000]` 饱和截断，
           彻底避免 `10**400` / `-10**400` 等任意精度大整数触发 `OverflowError`；
        3. 对有限 `float` 直接计算 `math.tanh(val / 100.0)` 映射到有界区间。

    为什么这么做（AC-08.2）：
        保证 `ACTION_RANK` 与 `STEP_ESCALATION` 两条确定性评估桩路径在任意极端标量输入下
        均保持 100% 数值安全、无溢出且输出稳定可复现。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        clamped = max(-_KEV_INT_SATURATION_BOUND, min(_KEV_INT_SATURATION_BOUND, value))
        return math.tanh(float(clamped) / 100.0)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return math.tanh(value / 100.0)
    return None


def _estimate_outbound_chars(
    system_prompt: str,
    memory_block: str,
    messages: Sequence[GraphMessageRecordDTO],
    tools: Sequence[ToolSpecDTO],
) -> int:
    """按实际出站结构估算本次模型请求的近似总字符长度。

    做什么：
        累加 `system_prompt`、`memory_block`、全部消息文本/引用 ID/工具调用参数序列化长度
        以及工具 JSON Schema 序列化长度，作为触发一次性摘要折叠的确定性预算依据。

    为什么这么做（P4-D4 / AC-06.4）：
        以统一、无外部 Tokenizer 依赖的确定性口径评估上下文膨胀程度，避免单步请求超窗。
    """
    total = len(system_prompt) + len(memory_block)
    for msg in messages:
        total += len(msg.role) + len(msg.content)
        for ref_id in msg.image_ref_ids:
            total += len(ref_id)
        if msg.tool_call_id:
            total += len(msg.tool_call_id)
        if msg.tool_name:
            total += len(msg.tool_name)
        for tool_call in msg.tool_calls:
            total += len(tool_call.call_id) + len(tool_call.tool_name)
            total += len(tool_call.raw_arguments_json)
            if tool_call.arguments:
                total += len(json.dumps(tool_call.arguments, ensure_ascii=False))
    for spec in tools:
        total += len(spec.name) + len(spec.description)
        total += len(json.dumps(spec.parameters_json_schema, ensure_ascii=False))
    return total


def _compute_safe_fold_split(
    messages: Sequence[GraphMessageRecordDTO],
    keep_tail: int,
) -> tuple[list[GraphMessageRecordDTO], list[GraphMessageRecordDTO]]:
    """计算保护完整工具调用配对链的安全折叠切分点 `(head_msgs, tail_msgs)`。

    做什么：
        1. 从尾部至少保留 `keep_tail` 条消息；
        2. 迭代检查尾部 `role == "tool"` 消息依赖的所有 `tool_call_id`，若其配对的
           `assistant(tool_calls)` 落在前序段内，则将切点向前扩展至该 `assistant` 消息之前；
        3. 若切点首条仍为孤儿 `tool` 消息，继续向前扩展一位直至脱离孤儿段或抵达下标 `0`。

    为什么这么做（P4-D4 / AC-06.4）：
        防止一次性折叠截断多工具调用的 `assistant -> tool` 配对链或将孤儿工具回执剥离上下文，
        避免下游大模型 API 因配对协议违例直接报错。
    """
    total = len(messages)
    if total <= keep_tail:
        return [], list(messages)

    split_idx = total - keep_tail
    while split_idx > 0:
        needed_call_ids: set[str] = {
            msg.tool_call_id
            for msg in messages[split_idx:]
            if msg.role == "tool" and msg.tool_call_id
        }
        earliest_required = split_idx
        if needed_call_ids:
            for idx in range(split_idx):
                candidate = messages[idx]
                if candidate.role == "assistant" and any(
                    tc.call_id in needed_call_ids for tc in candidate.tool_calls
                ):
                    earliest_required = min(earliest_required, idx)
                    break

        if earliest_required < split_idx:
            split_idx = earliest_required
            continue

        if messages[split_idx].role == "tool":
            split_idx -= 1
            continue

        break

    return list(messages[:split_idx]), list(messages[split_idx:])


def _format_messages_for_fold(head_msgs: Sequence[GraphMessageRecordDTO]) -> str:
    """将待折叠前序消息序列化为纯文本提示词（图像引用仅保留纯文本占位，绝不读盘）。

    为什么这么做（M4-R04 / P4-D4）：
        摘要折叠阶段无需也不应附带历史图像二进制载荷，将 `image_ref_ids` 转为
        `[历史图像引用: <id>]` 占位可节省多模态开销并避免提前触发磁盘读图。
    """
    lines: list[str] = []
    for idx, msg in enumerate(head_msgs, start=1):
        header = f"[{idx}] role={msg.role}"
        if msg.tool_name:
            header += f" tool_name={msg.tool_name}"
        if msg.tool_call_id:
            header += f" tool_call_id={msg.tool_call_id}"
        lines.append(header)
        if msg.content:
            lines.append(msg.content)
        for ref_id in msg.image_ref_ids:
            lines.append(f"[历史图像引用: {ref_id}]")
        for tc in msg.tool_calls:
            args_text = tc.raw_arguments_json or json.dumps(tc.arguments, ensure_ascii=False)
            lines.append(f"[工具调用: id={tc.call_id}, name={tc.tool_name}, args={args_text}]")
    return "\n".join(lines).strip() or "[空历史消息段]"


@dataclass(frozen=True, slots=True)
class ModelFactoryConfig:
    """`ModelFactory` 不可变运行配置数据类。

    做什么：
        集中声明上下文折叠字符预算、折叠尾部最小保留消息数、摘要折叠超时及真实 Kev
        结构化评估超时参数，并在构造期强制校验所有参数合法性。

    为什么这么做：
        确保非法配置（如布尔值、非正整数、非正或非有限浮点超时）在装配阶段立即快速失败，
        防止异常参数穿透至运行期模型调用。
    """

    context_char_budget: int = 48_000
    fold_keep_tail_messages: int = 4
    fold_summary_timeout_sec: float = 30.0
    kev_eval_timeout_sec: float = 20.0

    def __post_init__(self) -> None:
        """校验上下文预算、保留尾长与超时参数均为合法正值。"""
        validate_strict_int(
            self.context_char_budget,
            "ModelFactoryConfig.context_char_budget",
            min_value=1,
        )
        validate_strict_int(
            self.fold_keep_tail_messages,
            "ModelFactoryConfig.fold_keep_tail_messages",
            min_value=1,
        )
        _validate_positive_finite_float(
            self.fold_summary_timeout_sec,
            "ModelFactoryConfig.fold_summary_timeout_sec",
        )
        _validate_positive_finite_float(
            self.kev_eval_timeout_sec,
            "ModelFactoryConfig.kev_eval_timeout_sec",
        )


class ManagedLlmCancelScope:
    """受管单步 LLM 生成非阻塞取消作用域（实现 `LlmCancelScopePort`）。

    做什么：
        管理单次 `generate_step` 周期内的跨线程取消状态、首次取消原因锁定、所属事件循环绑定
        以及对底层在途 `asyncio.Task` 的严格单次取消派发保护。

    为什么这么做（AC-07）：
        1. `cancel()` 与只读属性需支持任意外部控制线程非阻塞调用，并通过
           `loop.call_soon_threadsafe` 将实际 `task.cancel()` 派发回所属事件循环线程；
        2. `bind_task()`、`clear_task()` 与 `request_task_cancel_once()` 仅允许在所属事件循环线程调用，
           通过同步 `_task_cancel_dispatched` 标志确保作用域取消与外层取消并发发生时，
           对同一底层 Task 合计绝对只派发一次 `cancel()`，绝不二次中断 Provider 清理；
        3. `bind_task()` 在释放非重入锁后再触发预取消派发，彻底杜绝“绑定前已取消”场景锁重入死锁。
    """

    def __init__(self, *, loop: asyncio.AbstractEventLoop) -> None:
        """初始化取消作用域并绑定所属事件循环。

        参数：
            loop: 托管在途生成任务的 `asyncio.AbstractEventLoop` 实例。
        """
        if not isinstance(loop, asyncio.AbstractEventLoop):
            raise OrchestratorConfigError(
                f"ManagedLlmCancelScope.loop 必须为 asyncio.AbstractEventLoop，实际收到: {type(loop).__name__}"
            )
        self._loop: asyncio.AbstractEventLoop = loop
        self._lock: threading.Lock = threading.Lock()
        self._cancelled: bool = False
        self._cancel_reason: str | None = None
        self._bound_task: asyncio.Task[Any] | None = None
        self._task_cancel_dispatched: bool = False

    def _assert_owner_loop_thread(self, method_name: str) -> None:
        """校验当前调用线程正在运行且恰好运行 `self._loop`，否则抛出 `OrchestratorConfigError`。"""
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError as exc:
            raise OrchestratorConfigError(
                f"ManagedLlmCancelScope.{method_name} 仅允许在所属事件循环线程内调用（当前线程无运行中事件循环）"
            ) from exc
        if running_loop is not self._loop:
            raise OrchestratorConfigError(
                f"ManagedLlmCancelScope.{method_name} 仅允许在所属事件循环线程内调用（检测到其他事件循环）"
            )

    @property
    def is_cancelled(self) -> bool:
        """线程安全返回当前取消作用域是否已被触发。"""
        with self._lock:
            return self._cancelled

    @property
    def cancel_reason(self) -> str | None:
        """线程安全返回首次触发取消时锁定的原因标识；未取消时返回 `None`。"""
        with self._lock:
            return self._cancel_reason

    def cancel(self, reason: str = "URGENT_HUMAN_INTERJECTION") -> None:
        """线程安全、幂等且非阻塞地触发取消并锁定首次取消原因。

        做什么：
            首次调用原子记录 `_cancelled = True` 与 `_cancel_reason`（后续重复调用不覆写首次原因）；
            若当前已绑定未完成且尚未派发取消的底层 Task，则经 `loop.call_soon_threadsafe` 排队调用
            `request_task_cancel_once(target_task)` 完成单次取消派发。
        """
        normalized_reason = (
            reason.strip()
            if isinstance(reason, str) and reason.strip()
            else "URGENT_HUMAN_INTERJECTION"
        )
        target_task: asyncio.Task[Any] | None = None
        should_dispatch = False
        with self._lock:
            if not self._cancelled:
                self._cancelled = True
                self._cancel_reason = normalized_reason
            if (
                self._bound_task is not None
                and not self._task_cancel_dispatched
                and not self._bound_task.done()
            ):
                target_task = self._bound_task
                should_dispatch = True

        if should_dispatch and target_task is not None:
            try:
                self._loop.call_soon_threadsafe(self.request_task_cancel_once, target_task)
            except RuntimeError:
                # 所属事件循环已关闭时无法再派发回调，取消状态与原因已安全记录
                return

    def request_task_cancel_once(self, task: asyncio.Task[Any]) -> bool:
        """在所属事件循环线程内对指定已绑定任务执行原子单次取消派发。

        做什么：
            先校验所属事件循环线程，再在锁内原子检查 `self._bound_task is task`、
            `not self._task_cancel_dispatched` 与 `not task.done()`；仅首次满足时置位并调用一次 `task.cancel()`。

        返回：
            本次调用是否实际执行了 `task.cancel()`。
        """
        self._assert_owner_loop_thread("request_task_cancel_once")
        should_cancel = False
        with self._lock:
            if (
                self._bound_task is task
                and not self._task_cancel_dispatched
                and not task.done()
            ):
                self._task_cancel_dispatched = True
                should_cancel = True
        if should_cancel:
            task.cancel()
        return should_cancel

    def bind_task(self, task: asyncio.Task[Any]) -> None:
        """在所属事件循环线程内绑定当前在途生成任务，并在已预取消时锁外安全派发单次取消。

        为什么这么做（AC-07.2）：
            若在持锁状态下直接调用 `request_task_cancel_once(task)`，非重入 `threading.Lock`
            会立即自锁死锁；改为先在锁内记录 `should_cancel` 并释放锁，再调用 `request_task_cancel_once`
            可彻底杜绝死锁且保持单次取消原子性。
        """
        self._assert_owner_loop_thread("bind_task")
        if not isinstance(task, asyncio.Task):
            raise OrchestratorConfigError(
                f"ManagedLlmCancelScope.bind_task 仅接受 asyncio.Task，实际收到: {type(task).__name__}"
            )
        with self._lock:
            self._bound_task = task
            self._task_cancel_dispatched = False
            should_cancel = self._cancelled
        if should_cancel:
            self.request_task_cancel_once(task)

    def clear_task(self) -> None:
        """在所属事件循环线程内安全解绑在途任务并复位单次派发标志。"""
        self._assert_owner_loop_thread("clear_task")
        with self._lock:
            self._bound_task = None
            self._task_cancel_dispatched = False


class _ManagedKevCall:
    """真实模型 `evaluate_kev` 在途调用登记项，提供与 `aclose()` 共享的单次取消派发保护。"""

    __slots__ = ("task", "_cancel_dispatched")

    def __init__(self, task: asyncio.Task[Any]) -> None:
        """初始化登记项并绑定底层 `asyncio.Task`。"""
        self.task: asyncio.Task[Any] = task
        self._cancel_dispatched: bool = False

    def cancel_once(self) -> bool:
        """原子确保对同一底层 Kev 任务合计仅调用一次 `task.cancel()`。"""
        if not self._cancel_dispatched and not self.task.done():
            self._cancel_dispatched = True
            self.task.cancel()
            return True
        return False


class ModelFactory:
    """模块 4 多角色模型工厂实现（实现 `ModelFactoryPort`）。

    做什么：
        组合复用已封版 `LLMGateway` 与 `MediaAssetStorePort`，向上层子图节点和控制平面
        提供前缀锚定单步多模态推理、一次性安全折叠、跨线程可取消作用域管理、流式事件封套转发、
        Kev 双模评估、运行期角色路由热切及有序排空关闭能力。

    为什么这么做（M4-R03 / M4-R04 / M4-R08 / P4-D4）：
        将所有与底层 `llm_gateway` 交互的适配细节收敛于 `foundation` 边界内，使上层编排图
        零直接依赖具体模型驱动或传输层附件结构，并保障单活取消与关闭生命周期严格可控。
    """

    def __init__(
        self,
        *,
        media_store: MediaAssetStorePort,
        gateway: LLMGateway | None = None,
        runtime_ctrl: RuntimeControlPort | None = None,
        event_sink: OrchestratorEventSinkPort | None = None,
        config: ModelFactoryConfig | None = None,
    ) -> None:
        """初始化 `ModelFactory` 并校验依赖与配置合法性。

        参数：
            media_store: 实现 `MediaAssetStorePort` 的媒体资产存储，用于出站前延迟解析本地图片路径。
            gateway: 可选注入的 `LLMGateway`（注入后其关闭生命周期由本工厂独占托管）；未传时自动创建默认网关。
            runtime_ctrl: 可选注入的 `RuntimeControlPort`，用于在 `generate_step` 期间绑定/清空取消作用域。
            event_sink: 可选注入的 `OrchestratorEventSinkPort`，用于转发 `LLM_STREAM_CHUNK` 事件封套。
            config: 可选 `ModelFactoryConfig` 冻结配置对象；未传时使用默认配置。
        """
        if not isinstance(media_store, MediaAssetStorePort):
            raise OrchestratorConfigError(
                "ModelFactory.media_store 必须实现 MediaAssetStorePort 协议"
            )
        if gateway is not None and not isinstance(gateway, LLMGateway):
            raise OrchestratorConfigError(
                f"ModelFactory.gateway 必须为 LLMGateway 实例或 None，实际收到: {type(gateway).__name__}"
            )
        if runtime_ctrl is not None and not isinstance(runtime_ctrl, RuntimeControlPort):
            raise OrchestratorConfigError(
                "ModelFactory.runtime_ctrl 必须实现 RuntimeControlPort 协议或为 None"
            )
        if event_sink is not None and not isinstance(event_sink, OrchestratorEventSinkPort):
            raise OrchestratorConfigError(
                "ModelFactory.event_sink 必须实现 OrchestratorEventSinkPort 协议或为 None"
            )
        if config is not None and not isinstance(config, ModelFactoryConfig):
            raise OrchestratorConfigError(
                f"ModelFactory.config 必须为 ModelFactoryConfig 实例或 None，实际收到: {type(config).__name__}"
            )

        self._media_store: MediaAssetStorePort = media_store
        self._gateway: LLMGateway = gateway if gateway is not None else create_default_gateway()
        self._runtime_ctrl: RuntimeControlPort | None = runtime_ctrl
        self._event_sink: OrchestratorEventSinkPort | None = event_sink
        self._config: ModelFactoryConfig = config if config is not None else ModelFactoryConfig()
        self._event_seq_counter: int = 0
        self._active_step_scope: ManagedLlmCancelScope | None = None
        self._active_step_task: asyncio.Task[Any] | None = None
        self._active_step_done_event: asyncio.Event | None = None
        self._active_kev_calls: set[_ManagedKevCall] = set()
        self._close_task: asyncio.Task[None] | None = None
        self._close_done_event: asyncio.Event | None = None
        self._closed: bool = False

    def _next_event_seq(self) -> int:
        """分配实例内严格单调递增的事件封套序号（从 0 开始）。"""
        seq = self._event_seq_counter
        self._event_seq_counter += 1
        return seq

    def _check_not_closed(self, operation: str) -> None:
        """校验工厂尚未关闭，已关闭时立即抛出 `OrchestratorConfigError`。"""
        if self._closed:
            raise OrchestratorConfigError(
                f"ModelFactory 已关闭，拒绝执行 {operation}",
                details={"operation": operation},
            )

    def _build_stream_callback(
        self,
        role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"],
    ) -> Any:
        """在注入 `_event_sink` 时构造将 `StreamEvent` 转为 `OrchestratorEventDTO` 的隔离异步回调。

        为什么这么做（AC-06.5）：
            网关推送的 `StreamEvent.seq` 每次请求从 0 重置，需由本工厂分配实例单调封套 `seq`
            并保留原始 `chunk_seq=ev.seq`；同时捕获并脱敏记录下游事件总线异常，防止中断流式输出。
        """
        if self._event_sink is None:
            return None

        event_sink = self._event_sink
        m4_role = M4ModelRoleEnum(role)

        async def _on_stream_event(ev: StreamEvent) -> None:
            dto = OrchestratorEventDTO(
                event_id=f"evt_{uuid.uuid4().hex}",
                seq=self._next_event_seq(),
                event_type=OrchestratorEventTypeEnum.LLM_STREAM_CHUNK,
                timestamp_iso=utc_now_iso(),
                is_critical_control=False,
                payload=LlmStreamChunkPayloadDTO(
                    role=m4_role,
                    chunk_type=ev.chunk_type,
                    content=ev.content,
                    provider_id=ev.provider_id,
                    chunk_seq=ev.seq,
                ),
            )
            try:
                await event_sink.emit_event(dto)
            except Exception as exc:
                _LOGGER.warning(
                    "转发 LLM_STREAM_CHUNK 事件至 event_sink 失败（已隔离，不中断生成流）: %s",
                    redact_orchestrator_secrets(f"{type(exc).__name__}: {exc}"),
                )

        return _on_stream_event

    async def _run_cancellable_gateway_call(
        self,
        scope: ManagedLlmCancelScope,
        coro: Awaitable[Any],
    ) -> Any:
        """以双路径可取消、单次派发与终态先收集后裁决语义执行底层网关异步调用。

        做什么：
            1. 将 `coro` 包装为子任务、挂载 `done_event.set()` 完成回调并绑定到 `scope`；
            2. 在 `while not gen_task.done(): await done_event.wait()` 循环中等待底层 Provider
               清理完成：`done_event.wait()` 仅在真正的外层取消时抛 `asyncio.CancelledError`
               （底层任务自身被作用域取消或抛错只会置位 `done_event` 正常返回），从而 100% 精确
               区分外层取消与作用域取消，且避免 `asyncio.shield` 经事件循环回调泄露未脱敏异常；
            3. `finally` 必解绑 `scope.clear_task()`，并在退出循环后显式检索 `gen_task.exception()`；
            4. 按严格优先级裁决终态：① `outer_cancelled` 优先原样重抛捕获到的 `outer_cancel_exc`；
               ② `scope.is_cancelled` 收敛返回 `_CANCELLED_SENTINEL`；
               ③ `task_exc` 原样重抛（严格快速失败）。

        为什么这么做（AC-07.2 / AC-07.3）：
            摘要折叠与主推理共享同一套取消与清理护栏，可防止对称双重取消中断 Provider 资源回收，
            并确保外层取消永不被清理期异常覆盖或被残留 `cancelling()` 计数误判。
        """
        gen_task: asyncio.Task[Any] = asyncio.create_task(coro)
        done_event = asyncio.Event()
        gen_task.add_done_callback(lambda _t: done_event.set())
        scope.bind_task(gen_task)
        outer_cancelled = False
        outer_cancel_exc: asyncio.CancelledError | None = None
        task_exc: BaseException | None = None

        try:
            while not gen_task.done():
                try:
                    await done_event.wait()
                except asyncio.CancelledError as exc:
                    outer_cancelled = True
                    outer_cancel_exc = exc
                    scope.request_task_cancel_once(gen_task)

            if not gen_task.cancelled():
                task_exc = gen_task.exception()
        finally:
            scope.clear_task()

        if outer_cancelled:
            if task_exc is not None:
                _LOGGER.warning(
                    "受管网关调用在外层取消清理期间抛出异常（已隔离并优先传播 CancelledError）: %s",
                    redact_orchestrator_secrets(f"{type(task_exc).__name__}: {task_exc}"),
                )
            if outer_cancel_exc is not None:
                raise outer_cancel_exc
            raise asyncio.CancelledError

        if scope.is_cancelled:
            if task_exc is not None:
                _LOGGER.warning(
                    "受管网关调用在作用域取消清理期间抛出异常（已记录并收敛为取消结果）: %s",
                    redact_orchestrator_secrets(f"{type(task_exc).__name__}: {task_exc}"),
                )
            return _CANCELLED_SENTINEL

        if task_exc is not None:
            raise task_exc

        if gen_task.cancelled():
            raise asyncio.CancelledError

        return gen_task.result()

    async def _run_cancellable_kev_call(
        self,
        coro: Awaitable[LLMResponse[KevEvalResultDTO]],
    ) -> LLMResponse[KevEvalResultDTO]:
        """受管执行真实分支 `evaluate_kev` 调用，与 `aclose()` 共享单次取消派发与终态先收集裁决。

        为什么这么做（AC-07.4）：
            采用与主推理一致的 `done_event` 等待机制，确保调用方取消与 `aclose()` 并发触发时
            对同一底层 Provider 任务合计仅派发一次取消、绝不经 `asyncio.shield` 泄露未脱敏异常，
            且仅在任务彻底退出后才移出 `_active_kev_calls`。
        """
        kev_task: asyncio.Task[LLMResponse[KevEvalResultDTO]] = asyncio.create_task(coro)
        done_event = asyncio.Event()
        kev_task.add_done_callback(lambda _t: done_event.set())
        entry = _ManagedKevCall(kev_task)
        self._active_kev_calls.add(entry)
        outer_cancelled = False
        outer_cancel_exc: asyncio.CancelledError | None = None
        task_exc: BaseException | None = None

        try:
            while not kev_task.done():
                try:
                    await done_event.wait()
                except asyncio.CancelledError as exc:
                    outer_cancelled = True
                    outer_cancel_exc = exc
                    entry.cancel_once()

            if not kev_task.cancelled():
                task_exc = kev_task.exception()
        finally:
            self._active_kev_calls.discard(entry)

        if outer_cancelled:
            if task_exc is not None:
                _LOGGER.warning(
                    "真实 Kev 评估在外层取消清理期间抛出异常（已隔离并优先传播 CancelledError）: %s",
                    redact_orchestrator_secrets(f"{type(task_exc).__name__}: {task_exc}"),
                )
            if outer_cancel_exc is not None:
                raise outer_cancel_exc
            raise asyncio.CancelledError

        if task_exc is not None:
            raise task_exc

        if kev_task.cancelled():
            raise asyncio.CancelledError

        return kev_task.result()

    def _build_outbound_messages(
        self,
        memory_block: str,
        active_messages: Sequence[GraphMessageRecordDTO],
    ) -> list[LLMMessageDTO]:
        """组装发往底层网关的出站消息列表，并仅在此边界执行 `ImageRef` 延迟本地路径解析。

        为什么这么做（M4-R04 / AC-06.3）：
            保持 `memory_block` 置顶为首条稳定消息，完整保留 `tool_calls`/`tool_call_id`/`tool_name`
            且仅对实际出站消息解析 `image_ref_ids`；任一图片引用缺失将立即抛出 `MediaAssetNotFoundError`
            且绝不触达主 LLM 调用。
        """
        outbound: list[LLMMessageDTO] = []
        if memory_block:
            outbound.append(LLMMessageDTO(role="user", content=memory_block))

        for msg in active_messages:
            attachments: list[ImageAttachmentDTO] = []
            for ref_id in msg.image_ref_ids:
                local_path = self._media_store.resolve_local_path(ref_id)
                attachments.append(
                    ImageAttachmentDTO(
                        image_id=ref_id,
                        mime_type="image/png",
                        local_path=str(local_path),
                    )
                )
            outbound.append(
                LLMMessageDTO(
                    role=msg.role,
                    content=msg.content,
                    images=attachments,
                    tool_calls=list(msg.tool_calls),
                    tool_call_id=msg.tool_call_id,
                    tool_name=msg.tool_name,
                )
            )
        return outbound

    async def generate_step(
        self,
        role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"],
        static_prefix_blocks: Sequence[str],
        memory_block: str,
        messages: Sequence[GraphMessageRecordDTO],
        tools: Sequence[ToolSpecDTO],
        *,
        workspace_scope: str,
        task_id: str,
        timeout_sec: float | None = None,
    ) -> ModelStepOutcomeDTO:
        """执行可取消的单步多模态 LLM 推理，返回结构化 `ModelStepOutcomeDTO`。

        做什么：
            1. 校验工厂未关闭、`role` 合法、`messages` 非空且无并发在途 `generate_step`（单活约束）；
            2. 按原序以固定分隔符拼装 `static_prefix_blocks` 为不可变 `system_prompt`；
            3. 创建并登记 `ManagedLlmCancelScope`（`finally` 必解绑并通知关闭等待者）；
            4. 超上下文字符预算时，按完整工具配对链计算安全切点并执行恰好一次纯文本摘要折叠；
            5. 摘要与主推理间隙复检取消状态，随后对实际出站消息执行 `ImageRef` 延迟读盘；
            6. 通过受管双路径可取消助手调用 `_gateway.generate_step` 并精确映射响应字段。

        为什么这么做（M4-R03 / M4-R04 / P4-D4 / AC-06 / AC-07）：
            在单一边界内同时保证 KV-Cache 前缀稳定性、MCP 强制隔离、防孤儿工具链折叠、
            出站前媒体校验以及紧急取消 100ms 内派发与 Provider 清理完整性。
        """
        self._check_not_closed("generate_step")
        if not isinstance(role, str) or role not in _ALLOWED_STEP_ROLES:
            raise OrchestratorConfigError(
                f"generate_step 仅允许 role 为 TIER1_ADVISOR 或 TIER2_CHIEF，实际收到: {role!r}",
                details={"role": str(role)},
            )
        if not messages:
            raise OrchestratorConfigError("generate_step 的 messages 不能为空序列")
        if timeout_sec is not None:
            _validate_positive_finite_float(timeout_sec, "generate_step.timeout_sec")
        if self._active_step_scope is not None:
            raise OrchestratorConfigError(
                "ModelFactory 同一时刻仅允许存在一个在途 generate_step 调用（违反单活约束）"
            )

        gateway_role = _M4_TO_GATEWAY_ROLE[M4ModelRoleEnum(role)]
        system_prompt = STATIC_PREFIX_SEPARATOR.join(static_prefix_blocks)
        loop = asyncio.get_running_loop()
        scope = ManagedLlmCancelScope(loop=loop)
        done_event = asyncio.Event()

        self._active_step_scope = scope
        self._active_step_task = asyncio.current_task()
        self._active_step_done_event = done_event
        scope_bound_to_ctrl = False

        folded_messages: list[GraphMessageRecordDTO] | None = None
        active_messages: list[GraphMessageRecordDTO] = list(messages)

        try:
            if self._runtime_ctrl is not None:
                self._runtime_ctrl.bind_llm_cancel_scope(scope)
                scope_bound_to_ctrl = True
            estimated_chars = _estimate_outbound_chars(
                system_prompt,
                memory_block,
                active_messages,
                tools,
            )
            if estimated_chars > self._config.context_char_budget:
                head_msgs, tail_msgs = _compute_safe_fold_split(
                    active_messages,
                    self._config.fold_keep_tail_messages,
                )
                if not head_msgs:
                    _LOGGER.warning(
                        "估算上下文长度(%d)超过预算(%d)，但无安全可折叠前序段，已跳过摘要折叠",
                        estimated_chars,
                        self._config.context_char_budget,
                    )
                else:
                    if scope.is_cancelled:
                        return ModelStepOutcomeDTO(
                            cancelled=True,
                            cancel_reason=scope.cancel_reason,
                            folded_messages=None,
                        )
                    formatted_head = _format_messages_for_fold(head_msgs)
                    summary_resp = await self._run_cancellable_gateway_call(
                        scope,
                        self._gateway.generate(
                            role_tier=gateway_role,
                            prompt=formatted_head,
                            system_prompt=FOLD_SUMMARY_PROMPT,
                            allow_mcp_tools=False,
                            force_disable_mcp=True,
                            workspace_scope=workspace_scope,
                            task_id=task_id,
                            timeout_sec=self._config.fold_summary_timeout_sec,
                            call_tag=f"{role}:fold_summary",
                        ),
                    )
                    if summary_resp is _CANCELLED_SENTINEL:
                        return ModelStepOutcomeDTO(
                            cancelled=True,
                            cancel_reason=scope.cancel_reason,
                            folded_messages=None,
                        )
                    summary_text = summary_resp.text.strip() or "(历史摘要为空)"
                    folded_messages = [
                        GraphMessageRecordDTO(
                            role="user",
                            content=f"[历史对话摘要]\n{summary_text}",
                        ),
                        *tail_msgs,
                    ]
                    active_messages = folded_messages
                    post_fold_chars = _estimate_outbound_chars(
                        system_prompt,
                        memory_block,
                        active_messages,
                        tools,
                    )
                    if post_fold_chars > self._config.context_char_budget:
                        _LOGGER.warning(
                            "一次性摘要折叠后估算长度(%d)仍超过预算(%d)，严禁二次折叠，继续执行主推理",
                            post_fold_chars,
                            self._config.context_char_budget,
                        )

            if scope.is_cancelled:
                return ModelStepOutcomeDTO(
                    cancelled=True,
                    cancel_reason=scope.cancel_reason,
                    folded_messages=folded_messages,
                )

            outbound_messages = self._build_outbound_messages(memory_block, active_messages)
            stream_cb = self._build_stream_callback(role)

            main_resp = await self._run_cancellable_gateway_call(
                scope,
                self._gateway.generate_step(
                    role_tier=gateway_role,
                    messages=outbound_messages,
                    system_prompt=system_prompt,
                    tools=tools,
                    on_stream_event=stream_cb,
                    allow_mcp_tools=False,
                    force_disable_mcp=True,
                    workspace_scope=workspace_scope,
                    task_id=task_id,
                    timeout_sec=timeout_sec,
                ),
            )
            if main_resp is _CANCELLED_SENTINEL:
                return ModelStepOutcomeDTO(
                    cancelled=True,
                    cancel_reason=scope.cancel_reason,
                    folded_messages=folded_messages,
                )

            return ModelStepOutcomeDTO(
                content=main_resp.text,
                thinking_content=main_resp.thinking_log,
                tool_calls=list(main_resp.tool_calls),
                stop_reason=main_resp.stop_reason,
                cancelled=False,
                cancel_reason=None,
                folded_messages=folded_messages,
                usage=main_resp.meta.usage.model_copy(),
                cached_tokens=0,
                provider_id=main_resp.meta.profile_id,
                latency_ms=main_resp.latency_ms,
            )
        finally:
            if self._active_step_scope is scope:
                self._active_step_scope = None
                self._active_step_task = None
                self._active_step_done_event = None
            try:
                if scope_bound_to_ctrl and self._runtime_ctrl is not None:
                    self._runtime_ctrl.bind_llm_cancel_scope(None)
            finally:
                done_event.set()

    def _evaluate_kev_deterministic_stub(
        self,
        request: KevEvalRequestDTO,
        started_at: float,
    ) -> KevEvalResultDTO:
        """执行零规则耦合的通用确定性特征评估桩（`mock` 路由分支）。

        做什么：
            1. `ACTION_RANK`：对每个候选动作的开放标量特征执行溢出安全均值归一化，
               按 `(score 降序, candidate_id 升序)` 稳定破平排序并映射四档评级与 `[0.5, 0.95]` 置信度；
            2. `STEP_ESCALATION`：复用同一溢出安全归一化助手，结合数值均值与布尔告警比例
               确定性映射 `LEVEL_0` / `LEVEL_1` / `LEVEL_2`。

        为什么这么做（M4-R08 / AC-08.2）：
            在不引入任何游戏规则硬编码键的前提下，为离线测试与冷启动阶段提供 100% 确定性、
            免疫超大整数溢出的合法 `KevEvalResultDTO` 输出。
        """
        elapsed_ms = max(0, int((time.monotonic() - started_at) * 1000))

        if request.task_type == KevTaskTypeEnum.ACTION_RANK:
            scored: list[KevScoredActionDTO] = []
            for candidate in request.candidates:
                numeric_vals = [
                    norm
                    for raw_val in candidate.features.values()
                    if (norm := _normalize_numeric_feature(raw_val)) is not None
                ]
                mean_score = round(sum(numeric_vals) / len(numeric_vals), 6) if numeric_vals else 0.0
                if mean_score >= 0.5:
                    tier = ActionRankTierEnum.OPTIMAL
                elif mean_score >= 0.0:
                    tier = ActionRankTierEnum.VIABLE
                elif mean_score >= -0.5:
                    tier = ActionRankTierEnum.RISKY
                else:
                    tier = ActionRankTierEnum.FORBIDDEN
                conf = round(min(0.95, max(0.5, 0.55 + abs(mean_score) * 0.4)), 4)
                scored.append(
                    KevScoredActionDTO(
                        candidate_id=candidate.candidate_id,
                        rank_tier=tier,
                        score=mean_score,
                        confidence=conf,
                        rationale=f"deterministic_feature_mean={mean_score:.4f}",
                    )
                )

            scored.sort(key=lambda item: (-item.score, item.candidate_id))
            selected_id = next(
                (item.candidate_id for item in scored if item.rank_tier != ActionRankTierEnum.FORBIDDEN),
                None,
            )
            overall_conf = scored[0].confidence if scored else 0.5
            return KevEvalResultDTO(
                task_type=KevTaskTypeEnum.ACTION_RANK,
                scored_actions=scored,
                selected_candidate_id=selected_id,
                escalation_level=None,
                escalation_reason="",
                confidence=overall_conf,
                backend_used="kev_deterministic_stub",
                latency_ms=elapsed_ms,
            )

        features = request.escalation_features or {}
        numeric_vals = [
            norm
            for raw_val in features.values()
            if (norm := _normalize_numeric_feature(raw_val)) is not None
        ]
        numeric_mean = sum(numeric_vals) / len(numeric_vals) if numeric_vals else 0.0
        bool_vals = [raw_val for raw_val in features.values() if isinstance(raw_val, bool)]
        bool_alert_ratio = (sum(1 for flag in bool_vals if flag) / len(bool_vals)) if bool_vals else 0.0
        risk_index = round(bool_alert_ratio * 0.6 + max(0.0, -numeric_mean) * 0.4, 6)

        if risk_index >= 0.65 or numeric_mean <= -0.6:
            level = EscalationLevelEnum.LEVEL_2
        elif risk_index >= 0.30 or numeric_mean <= -0.2:
            level = EscalationLevelEnum.LEVEL_1
        else:
            level = EscalationLevelEnum.LEVEL_0

        conf = round(min(0.95, max(0.5, 0.6 + abs(risk_index - 0.3) * 0.5)), 4)
        return KevEvalResultDTO(
            task_type=KevTaskTypeEnum.STEP_ESCALATION,
            scored_actions=[],
            selected_candidate_id=None,
            escalation_level=level,
            escalation_reason=f"deterministic_risk_index={risk_index:.4f}",
            confidence=conf,
            backend_used="kev_deterministic_stub",
            latency_ms=elapsed_ms,
        )

    def _validate_kev_parsed_result(
        self,
        request: KevEvalRequestDTO,
        response: LLMResponse[KevEvalResultDTO],
        profile_id: str,
    ) -> KevEvalResultDTO:
        """严格校验真实模型返回的 `KevEvalResultDTO` 结构与业务边界一致性。

        为什么这么做（AC-08.3）：
            拦截缺失 `parsed_model`、`task_type` 错配、`ACTION_RANK` 越界候选 ID 或
            `STEP_ESCALATION` 夹带候选列表等结构化幻觉，统一抛出 `StructuredOutputError`
            供上游节点快速收束。
        """
        parsed = response.parsed_model
        if parsed is None or not isinstance(parsed, KevEvalResultDTO):
            raise StructuredOutputError(
                "Kev 真实模型响应缺少已校验的 KevEvalResultDTO 结构化结果",
                raw_preview=response.text,
                provider_id=profile_id,
            )

        if parsed.task_type != request.task_type:
            raise StructuredOutputError(
                f"Kev 响应 task_type({parsed.task_type.value}) 与请求({request.task_type.value})不一致",
                raw_preview=response.text,
                provider_id=profile_id,
            )

        if request.task_type == KevTaskTypeEnum.ACTION_RANK:
            valid_candidate_ids = {cand.candidate_id for cand in request.candidates}
            if not parsed.scored_actions:
                raise StructuredOutputError(
                    "Kev ACTION_RANK 响应的 scored_actions 不能为空",
                    raw_preview=response.text,
                    provider_id=profile_id,
                )
            invalid_scored = [
                item.candidate_id
                for item in parsed.scored_actions
                if item.candidate_id not in valid_candidate_ids
            ]
            if invalid_scored:
                raise StructuredOutputError(
                    f"Kev ACTION_RANK 响应包含请求外越界 candidate_id: {invalid_scored}",
                    raw_preview=response.text,
                    provider_id=profile_id,
                )
            if (
                parsed.selected_candidate_id is not None
                and parsed.selected_candidate_id not in valid_candidate_ids
            ):
                raise StructuredOutputError(
                    f"Kev ACTION_RANK 响应的 selected_candidate_id({parsed.selected_candidate_id!r}) 不在请求候选集中",
                    raw_preview=response.text,
                    provider_id=profile_id,
                )
        else:
            if parsed.scored_actions or parsed.selected_candidate_id is not None:
                raise StructuredOutputError(
                    "Kev STEP_ESCALATION 响应严禁携带 scored_actions 或 selected_candidate_id",
                    raw_preview=response.text,
                    provider_id=profile_id,
                )
            if parsed.escalation_level is None:
                raise StructuredOutputError(
                    "Kev STEP_ESCALATION 响应必须提供非空 escalation_level",
                    raw_preview=response.text,
                    provider_id=profile_id,
                )

        return parsed

    async def evaluate_kev(self, request: KevEvalRequestDTO) -> KevEvalResultDTO:
        """按当前 `KEV_JUDGE` 路由配置执行候选动作四档评级或步后三级中断判别。

        做什么：
            1. 校验工厂未关闭且 `request` 为合法 `KevEvalRequestDTO`；
            2. 入口一次性解析 `profile, resolved_target = _gateway.router.resolve("JEV_COLDSTART")`，
               全程锁定独立副本以免疫并发热切换撕裂；
            3. 若 `profile.provider_type == "mock"`，走零规则耦合确定性评估桩；
            4. 否则先通过 `await _gateway.__aenter__()` 校验底层网关未关闭，再直接经
               `_gateway.registry.get_or_create(profile, _gateway.config)` 发起冻结结构化请求、
               严格校验返回载荷并回填真实 `backend_used` 与 `latency_ms`。
        """
        self._check_not_closed("evaluate_kev")
        if not isinstance(request, KevEvalRequestDTO):
            raise OrchestratorConfigError(
                f"evaluate_kev.request 必须为 KevEvalRequestDTO 实例，实际收到: {type(request).__name__}"
            )

        started_at = time.monotonic()
        profile, resolved_target = self._gateway.router.resolve("JEV_COLDSTART")

        if profile.provider_type == "mock":
            return self._evaluate_kev_deterministic_stub(request, started_at)

        # 公开协议关闭探针：已关闭网关立即抛 ProviderUnavailableError，绝不触达 registry.get_or_create
        await self._gateway.__aenter__()
        provider = self._gateway.registry.get_or_create(profile, self._gateway.config)

        llm_req: LLMGenerateRequest[KevEvalResultDTO] = LLMGenerateRequest(
            role_tier="JEV_COLDSTART",
            prompt=request.model_dump_json(),
            system_prompt=KEV_EVAL_SYSTEM_PROMPT,
            response_model=KevEvalResultDTO,
            effort=resolved_target.effort or "low",
            enable_thinking=bool(resolved_target.enable_thinking),
            allow_mcp_tools=False,
            force_disable_mcp=True,
            timeout_sec=self._config.kev_eval_timeout_sec,
            call_tag=f"kev:{request.task_type.value}",
            model_override=resolved_target.model_override,
        )

        response = await self._run_cancellable_kev_call(
            provider.generate(llm_req, on_stream_event=None)
        )
        parsed = self._validate_kev_parsed_result(request, response, profile.profile_id)

        elapsed_ms = max(0, int((time.monotonic() - started_at) * 1000))
        backend_used = response.backend_used or response.meta.backend_used or profile.profile_id
        latency_ms = response.latency_ms if response.latency_ms > 0 else elapsed_ms
        return parsed.model_copy(
            update={
                "backend_used": backend_used,
                "latency_ms": latency_ms,
            }
        )

    def switch_role_model(
        self,
        role: M4ModelRoleEnum,
        target_spec: str,
        *,
        validate_env: bool = True,
    ) -> RouteTargetDTO:
        """原子热切换指定编排角色的后端模型目标规格，返回生效后的 `RouteTargetDTO`。

        做什么：
            校验工厂未关闭且 `role` 为合法 `M4ModelRoleEnum`，映射至网关 `RoleTier` 后
            转发 `_gateway.switch_tier_model(...)`，网关异常原样透传且原路由零污染。
        """
        self._check_not_closed("switch_role_model")
        if not isinstance(role, M4ModelRoleEnum):
            raise OrchestratorConfigError(
                f"switch_role_model.role 必须为 M4ModelRoleEnum 实例，实际收到: {role!r}",
                details={"role": str(role)},
            )
        gateway_role = _M4_TO_GATEWAY_ROLE[role]
        return self._gateway.switch_tier_model(
            gateway_role,
            target_spec,
            validate_env=validate_env,
        )

    def get_routing_snapshot(self) -> dict[M4ModelRoleEnum, RouteTargetDTO]:
        """返回当前全部编排角色与生效路由目标的只读快照字典。

        为什么这么做（AC-08.1）：
            将底层网关 4 角色快照收敛映射为仅含 M4 三角色（`TIER1_ADVISOR`、`TIER2_CHIEF`、`KEV_JUDGE`）
            的独立副本字典，避免外部调用方修改污染内部状态或暴露模块 4 未使用角色。
        """
        gateway_snapshot = self._gateway.get_routing_snapshot()
        return {
            m4_role: gateway_snapshot[gateway_role].model_copy()
            for m4_role, gateway_role in _M4_TO_GATEWAY_ROLE.items()
            if gateway_role in gateway_snapshot
        }

    async def _drain_and_close_gateway(self) -> None:
        """在共享关闭任务内依次取消并排空全部在途生成与 Kev 请求，最后必关闭底层网关。"""
        try:
            active_scope = self._active_step_scope
            active_done_event = self._active_step_done_event
            active_step_task = self._active_step_task
            if active_scope is not None:
                active_scope.cancel("FACTORY_CLOSED")
                if active_done_event is not None and active_step_task is not asyncio.current_task():
                    try:
                        await active_done_event.wait()
                    except asyncio.CancelledError:
                        _LOGGER.warning("等待在途 generate_step 清理退出时收到取消信号（已隔离）")
                    except Exception as exc:
                        _LOGGER.warning(
                            "等待在途 generate_step 清理退出时发生异常（已隔离）: %s",
                            redact_orchestrator_secrets(f"{type(exc).__name__}: {exc}"),
                        )

            while self._active_kev_calls:
                pending_entries = tuple(self._active_kev_calls)
                for entry in pending_entries:
                    entry.cancel_once()
                for entry in pending_entries:
                    try:
                        await entry.task
                    except asyncio.CancelledError:
                        pass
                    except Exception as exc:
                        _LOGGER.warning(
                            "排空在途 evaluate_kev 任务时捕获异常（已隔离并继续排空其余任务）: %s",
                            redact_orchestrator_secrets(f"{type(exc).__name__}: {exc}"),
                        )
                    finally:
                        # 仅当任务已完成时，确保即使外层尚未调度回 finally 也能防止死循环
                        if entry.task.done():
                            self._active_kev_calls.discard(entry)
        finally:
            await self._gateway.aclose()

    async def aclose(self) -> None:
        """优雅释放底层模型网关连接池与受管 CLI 子进程资源。

        做什么：
            1. 同步置 `_closed = True` 立即阻断所有新请求；
            2. 懒创建或复用唯一共享关闭任务 `_close_task` 及其完成事件 `_close_done_event`
               （完成回调同时检索异常防事件循环泄露）；
            3. 调用方通过 `await _close_done_event.wait()` 等待，确保单个等待者被取消时
               绝不中断在途请求清理与底层网关关闭，其余等待者与后续重调均可安全汇合。
        """
        self._closed = True
        if self._close_task is None or self._close_done_event is None:
            close_done_event = asyncio.Event()
            close_task = asyncio.create_task(self._drain_and_close_gateway())

            def _on_close_done(task: asyncio.Task[None]) -> None:
                if not task.cancelled():
                    _ = task.exception()
                close_done_event.set()

            close_task.add_done_callback(_on_close_done)
            self._close_done_event = close_done_event
            self._close_task = close_task

        await self._close_done_event.wait()
        if not self._close_task.cancelled():
            exc = self._close_task.exception()
            if exc is not None:
                raise exc


__all__: list[str] = [
    "FOLD_SUMMARY_PROMPT",
    "KEV_EVAL_SYSTEM_PROMPT",
    "ManagedLlmCancelScope",
    "ModelFactory",
    "ModelFactoryConfig",
    "STATIC_PREFIX_SEPARATOR",
]

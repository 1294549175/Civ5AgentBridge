"""Civ5 多模型统一网关门面层（`civ5_agent_console.llm_gateway.gateway`）。

模块职责：
    1. 实现 `LLMGateway` 统一异步门面：对外 100% 兼容《03_接口设计说明书》§3.1 的
       `generate()` 位置与关键字签名，并向后兼容扩展 `allow_mcp_tools`、`timeout_sec`、
       `call_tag`、`profile_override` 等高级参数；
    2. 在门面层提供 `safe_callback` 流式回调包装器（`D-02`）：将每次 `generate()`
       推送给上层的 `StreamEvent.seq` 统一归一化为 `0-based` 连续递增序列并补齐空
       `provider_id`，同时隔离单次用户回调异常防止破坏底层流与资源回收；
    3. 提供运行期角色模型热切换 `switch_tier_model()`、路由快照 `get_routing_snapshot()`、
       Profile 列表 `list_profiles()`、并发容错健康探活 `check_health()` 以及
       `aclose()` / `async with` 异步生命周期管理；
    4. 提供开箱即用的便捷装配工厂 `create_default_gateway()`。

依赖边界与关联红线（M3-R02 / M3-R03 / M3-R04 / M3-R05 / M3-R06 / D-01 / D-02）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas.llm` 及同包 `.base`、`.config`、
      `.errors`、`.registry`、`.router`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`tests.*`、`openai`、`httpx` 或具体 Provider 驱动模块；
    - 严禁出现具体 Provider 驱动类的 `isinstance` 硬编码分支；
    - 严格快速失败：底层 Provider 抛出的任何 `Civ5LlmError` 或 `asyncio.CancelledError`
      必须原样向上透传，绝不静默降级至其他后端或 `"mock"`；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`，代码字面量严禁出现禁止参数。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any

from civ5_agent_console.schemas.llm import (
    EffortLevel,
    ImageAttachmentDTO,
    LLMMessageDTO,
    LLMResponse,
    ProviderHealthDTO,
    RoleTier,
    RouteTargetDTO,
    StreamEvent,
    ToolDispatchMode,
    ToolSpecDTO,
)

from .base import LLMGenerateRequest, StreamEventCallback, TModel
from .config import LlmGatewayConfig, ProviderProfileConfig
from .errors import (
    Civ5LlmError,
    LlmConfigError,
    ProviderUnavailableError,
    redact_secrets,
)
from .registry import ProviderRegistry, create_default_registry
from .router import ModelRouter

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _ConversationBinding:
    """运行期多轮会话归属绑定快照。

    做什么：
        将后端返回的 `conversation_id` 与 `(workspace_scope, task_id, profile_id, model_used)`
        归属四元组、已确认消息游标及前缀历史内容指纹绑定在一起。

    为什么这么做（M4-P2 阶段 3）：
        确保网关在发送前即可精准拦截跨任务误传 ID、同 Profile 切换模型、图像窗口折叠或
        历史裁剪等场景，强制回退至本地完整历史重建。
    """

    conversation_id: str
    workspace_scope: str
    task_id: str
    profile_id: str
    model_used: str
    confirmed_message_count: int
    history_fingerprint: str


def _normalize_scope_or_task(value: str | None) -> str:
    """将可选的隔离域或任务标识规范化为非空稳定键（空值统一归约为 `'default'`）。"""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            return stripped
    return "default"


def _resolve_pre_send_model(
    profile: ProviderProfileConfig,
    model_override: str | None,
) -> str | None:
    """在发送前解析本次可确定的实际模型名；自动选模（`None`/`default`）返回 `None`。

    做什么：
        优先读取路由解析后的 `model_override`，否则读取 Profile 配置的 `model` 属性；
        若结果为 `None`、空串或 `"default"`（忽略大小写），返回 `None`。

    为什么这么做（M4-P2 阶段 3）：
        仅当发送前能明确确定本次实际模型且与已绑定模型一致时才允许续聊；
        若本次仍为自动选模（即便上一轮 CLI 曾回报具体模型），发送前无法确认实际模型，
        必须改用本地完整历史重建。
    """
    raw_model = model_override if model_override is not None else getattr(profile, "model", None)
    if not isinstance(raw_model, str):
        return None
    normalized = raw_model.strip()
    if not normalized or normalized.lower() == "default":
        return None
    return normalized


def _compute_messages_fingerprint(messages: Sequence[LLMMessageDTO]) -> str:
    """对多轮消息序列计算确定性 SHA-256 指纹，用于检测历史裁剪或图像折叠。"""
    canonical: list[dict[str, Any]] = []
    for msg in messages:
        canonical.append(
            {
                "role": msg.role,
                "content": msg.content,
                "tool_call_id": msg.tool_call_id,
                "tool_name": msg.tool_name,
                "tool_calls": [
                    {
                        "call_id": tc.call_id,
                        "tool_name": tc.tool_name,
                        "arguments": tc.arguments,
                    }
                    for tc in msg.tool_calls
                ],
                "images": [
                    {
                        "image_id": img.image_id,
                        "mime_type": img.mime_type,
                        "caption": img.caption,
                        "local_path": img.local_path,
                        "has_base64": bool(img.base64_data),
                    }
                    for img in msg.images
                ],
            }
        )
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


class LLMGateway:
    """多模型统一网关顶层异步门面。

    做什么：
        串联 `LlmGatewayConfig`、`ModelRouter` 与 `ProviderRegistry`，向上层决策/编排、
        CLI 与 TUI 提供单一稳定的异步生成、流式事件归一化、热切换、并发健康探活及
        异步上下文资源清理接口。

    为什么这么做（M3-R03 / M3-R04 / M3-R06 / D-01 / D-02）：
        屏蔽底层 CLI 子进程与 HTTP/SSE 驱动的全部实现细节，同时在门面层统一落实
        `seq` 0-based 归一化、用户回调异常隔离与严格快速失败语义。
    """

    def __init__(
        self,
        config: LlmGatewayConfig | None = None,
        *,
        router: ModelRouter | None = None,
        registry: ProviderRegistry | None = None,
    ) -> None:
        """初始化 `LLMGateway` 实例并装配默认路由与注册表组件。

        参数：
            config: 可选网关总配置；传 `None` 时自动调用 `LlmGatewayConfig.load()`。
            router: 可选外部注入的 `ModelRouter`；传 `None` 时基于 `config` 与 `registry` 自动构造。
            registry: 可选外部注入的 `ProviderRegistry`；传 `None` 时调用 `create_default_registry()`。
        """
        effective_config = config if config is not None else LlmGatewayConfig.load()
        effective_registry = registry if registry is not None else create_default_registry()
        effective_router = (
            router
            if router is not None
            else ModelRouter(effective_config, registry=effective_registry)
        )

        self._config: LlmGatewayConfig = effective_config
        self._registry: ProviderRegistry = effective_registry
        self._router: ModelRouter = effective_router
        self._closed: bool = False
        self._conversation_bindings: dict[str, _ConversationBinding] = {}
        self._invalidated_conversation_ids: set[str] = set()

    @property
    def config(self) -> LlmGatewayConfig:
        """返回当前网关绑定的只读 `LlmGatewayConfig` 配置对象。"""
        return self._config

    @property
    def router(self) -> ModelRouter:
        """返回当前网关内部持有的 `ModelRouter` 路由器实例。"""
        return self._router

    @property
    def registry(self) -> ProviderRegistry:
        """返回当前网关内部持有的 `ProviderRegistry` 动态工厂注册表实例。"""
        return self._registry

    def _wrap_stream_callback(
        self,
        callback: StreamEventCallback | None,
        *,
        default_provider_id: str,
    ) -> StreamEventCallback | None:
        """包装用户传入的流式事件回调以实现 `0-based seq` 归一化与异常隔离。

        做什么：
            1. 若 `callback is None`，直接返回 `None` 避免额外包装开销；
            2. 否则返回闭包 `safe_callback`：为本次 `generate()` 调用维护独占的 `seq_counter`
               （从 `0` 起单调递增），将每条 `StreamEvent` 的 `seq` 重写为连续 `0-based` 序号，
               并在 `event.provider_id` 为空时补齐 `default_provider_id`；
            3. 调用用户 `callback` 时捕获所有 `Exception`（不捕获 `asyncio.CancelledError`），
               记录脱敏 `logging.warning` 后安全吞掉。

        为什么这么做（D-02 / M3-R06）：
            在不修改 `AgyCliProvider`（1-based）与 `OpenAICompatibleApiProvider`/`Mock`（0-based）
            源码的前提下，向上层提供绝对一致的 `0, 1, 2...` 序号契约，并防止用户 UI 回调
            偶发异常中断底层流消费或破坏子进程/HTTP 资源的 `finally` 回收。
        """
        if callback is None:
            return None

        seq_counter = 0

        async def _safe_callback(event: StreamEvent) -> None:
            nonlocal seq_counter
            normalized_event = event.model_copy(
                update={
                    "seq": seq_counter,
                    "provider_id": event.provider_id or default_provider_id,
                }
            )
            seq_counter += 1
            try:
                await callback(normalized_event)
            except Exception as exc:
                _LOGGER.warning(
                    "流式回调处理事件(seq=%s, provider_id=%s)抛出异常（已隔离，不中断底层流）: %s",
                    normalized_event.seq,
                    normalized_event.provider_id,
                    redact_secrets(str(exc)),
                )

        return _safe_callback

    def _invalidate_conversation(self, conversation_id: str | None) -> None:
        """立即作废指定会话 ID 的归属绑定，防止后续继续通过续聊校验。"""
        if not isinstance(conversation_id, str):
            return
        normalized = conversation_id.strip()
        if not normalized:
            return
        self._conversation_bindings.pop(normalized, None)
        self._invalidated_conversation_ids.add(normalized)

    def _record_conversation_binding(
        self,
        *,
        conversation_id: str | None,
        workspace_scope: str,
        task_id: str,
        profile_id: str,
        model_used: str,
        messages: tuple[LLMMessageDTO, ...],
    ) -> None:
        """在多轮调用成功后登记或更新会话归属绑定与已确认消息游标。"""
        if not isinstance(conversation_id, str):
            return
        normalized = conversation_id.strip()
        if not normalized or normalized in self._invalidated_conversation_ids:
            return
        self._conversation_bindings[normalized] = _ConversationBinding(
            conversation_id=normalized,
            workspace_scope=workspace_scope,
            task_id=task_id,
            profile_id=profile_id,
            model_used=model_used,
            confirmed_message_count=len(messages),
            history_fingerprint=_compute_messages_fingerprint(messages),
        )

    def _resolve_multiturn_resume(
        self,
        *,
        profile: ProviderProfileConfig,
        resolved_target: RouteTargetDTO,
        messages: tuple[LLMMessageDTO, ...],
        conversation_id: str | None,
        workspace_scope: str,
        task_id: str,
        confirmed_message_count: int | None,
        bound_profile_id: str | None,
        bound_model: str | None,
    ) -> tuple[str | None, int | None, str | None]:
        """在发送前对多轮请求执行全量会话归属校验，决定续聊或本地完整历史重建。

        做什么：
            校验会话 ID 非空且未作废、发送前可明确确认本次实际模型、四元组
            `(workspace_scope, task_id, profile_id, model_used)` 完全一致、游标合法且
            前缀历史指纹未发生裁剪或图像折叠。

        返回：
            `(effective_conversation_id, effective_confirmed_count, pre_send_model)`：
            校验通过时返回原会话 ID 与有效游标；否则返回 `(None, None, pre_send_model)`。
        """
        pre_send_model = _resolve_pre_send_model(profile, resolved_target.model_override)
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            return None, None, pre_send_model

        normalized_conv = conversation_id.strip()
        if normalized_conv in self._invalidated_conversation_ids:
            return None, None, pre_send_model

        if pre_send_model is None:
            return None, None, None

        binding = self._conversation_bindings.get(normalized_conv)
        if binding is None:
            return None, None, pre_send_model

        if (
            binding.workspace_scope != workspace_scope
            or binding.task_id != task_id
            or binding.profile_id != profile.profile_id
            or not binding.model_used
            or binding.model_used != pre_send_model
        ):
            return None, None, pre_send_model

        if isinstance(bound_profile_id, str) and bound_profile_id.strip():
            if bound_profile_id.strip() != profile.profile_id:
                return None, None, pre_send_model

        if isinstance(bound_model, str) and bound_model.strip():
            if bound_model.strip() != pre_send_model:
                return None, None, pre_send_model

        cursor = binding.confirmed_message_count
        if confirmed_message_count is not None and confirmed_message_count != cursor:
            return None, None, pre_send_model

        if cursor <= 0 or cursor > len(messages):
            return None, None, pre_send_model

        prefix_fingerprint = _compute_messages_fingerprint(messages[:cursor])
        if prefix_fingerprint != binding.history_fingerprint:
            return None, None, pre_send_model

        return normalized_conv, cursor, pre_send_model

    async def generate(
        self,
        role_tier: RoleTier,
        prompt: str,
        system_prompt: str,
        response_model: type[TModel] | None = None,
        conversation_id: str | None = None,
        effort: EffortLevel | None = None,
        enable_thinking: bool | None = None,
        on_stream_event: StreamEventCallback | None = None,
        *,
        allow_mcp_tools: bool = False,
        timeout_sec: float | None = None,
        call_tag: str | None = None,
        profile_override: str | None = None,
        messages: Sequence[LLMMessageDTO] | None = None,
        images: Sequence[ImageAttachmentDTO] | None = None,
        tools: Sequence[ToolSpecDTO] | None = None,
        tool_mode_override: ToolDispatchMode | None = None,
        workspace_scope: str | None = None,
        task_id: str | None = None,
        confirmed_message_count: int | None = None,
        bound_profile_id: str | None = None,
        bound_model: str | None = None,
        force_disable_mcp: bool = False,
    ) -> LLMResponse[TModel]:
        """按角色层级发起一次统一异步模型生成调用。

        做什么：
            1. 校验网关尚未关闭（已关闭时立即抛 `ProviderUnavailableError`）；
            2. 委托 `ModelRouter.resolve()` 解析目标 Profile 与规范化路由目标（遵循 `D-01`
               `None` 哨兵优先级回退：`显式入参 > 路由配置 > Profile 默认 > "low"/False`）；
            3. 通过 `ProviderRegistry.get_or_create()` 获取对应 `BaseLLMProvider` 实例；
            4. 构造不可变 `LLMGenerateRequest[TModel]`（透传可选 `messages`/`images`/`tools`）
               并用 `_wrap_stream_callback` 包装回调；
            5. 异步执行 `provider.generate(...)` 并原样返回结果或向上透传任何异常。

        为什么这么做（M3-R04 / D-01 / D-02 / M4-P2）：
            100% 兼容《03_接口设计说明书》§3.1 的位置与关键字调用，同时向后兼容扩展
            单步多模态与工具调度载荷，落实严格快速失败，绝不静默切换后端或降级为 `"mock"`。

        返回：
            包含正文、可选结构化模型、工具调用列表与响应元数据的 `LLMResponse[TModel]`。
        """
        if self._closed:
            raise ProviderUnavailableError(
                "LLMGateway 已关闭，无法继续发起模型生成请求",
                retryable=False,
            )

        profile, resolved_target = self._router.resolve(
            role_tier,
            profile_override=profile_override,
            effort_override=effort,
            enable_thinking_override=enable_thinking,
        )
        provider = self._registry.get_or_create(profile, self._config)

        message_tuple = tuple(messages) if messages is not None else ()
        normalized_scope = _normalize_scope_or_task(workspace_scope)
        normalized_task = _normalize_scope_or_task(task_id)

        effective_conv_id = conversation_id
        effective_confirmed_count = confirmed_message_count
        pre_send_model: str | None = None

        if message_tuple:
            (
                effective_conv_id,
                effective_confirmed_count,
                pre_send_model,
            ) = self._resolve_multiturn_resume(
                profile=profile,
                resolved_target=resolved_target,
                messages=message_tuple,
                conversation_id=conversation_id,
                workspace_scope=normalized_scope,
                task_id=normalized_task,
                confirmed_message_count=confirmed_message_count,
                bound_profile_id=bound_profile_id,
                bound_model=bound_model,
            )

        request: LLMGenerateRequest[TModel] = LLMGenerateRequest(
            role_tier=role_tier,
            prompt=prompt,
            system_prompt=system_prompt,
            response_model=response_model,
            conversation_id=effective_conv_id,
            effort=resolved_target.effort or "low",
            enable_thinking=bool(resolved_target.enable_thinking),
            allow_mcp_tools=allow_mcp_tools,
            timeout_sec=timeout_sec,
            call_tag=call_tag,
            model_override=resolved_target.model_override,
            messages=message_tuple,
            images=tuple(images) if images is not None else (),
            tools=tuple(tools) if tools is not None else (),
            tool_mode_override=tool_mode_override,
            workspace_scope=workspace_scope,
            task_id=task_id,
            confirmed_message_count=effective_confirmed_count,
            bound_profile_id=bound_profile_id,
            bound_model=bound_model,
            force_disable_mcp=force_disable_mcp,
        )
        safe_cb = self._wrap_stream_callback(
            on_stream_event,
            default_provider_id=profile.profile_id,
        )

        if not message_tuple:
            return await provider.generate(request, on_stream_event=safe_cb)

        try:
            response = await provider.generate(request, on_stream_event=safe_cb)
        except BaseException:
            # 增量续聊若在远端可能已接收输入后失败/取消/超时，必须立即作废旧绑定且不推进游标
            if effective_conv_id is not None:
                self._invalidate_conversation(effective_conv_id)
            raise

        if effective_conv_id is not None and (
            response.meta.used_schema_fallback or response.conversation_id != effective_conv_id
        ):
            self._invalidate_conversation(effective_conv_id)

        reported_model = response.meta.model_used.strip() if isinstance(response.meta.model_used, str) else ""
        bound_model_used = reported_model or (pre_send_model or "")
        self._record_conversation_binding(
            conversation_id=response.conversation_id,
            workspace_scope=normalized_scope,
            task_id=normalized_task,
            profile_id=response.meta.profile_id,
            model_used=bound_model_used,
            messages=message_tuple,
        )
        return response

    async def generate_step(
        self,
        role_tier: RoleTier,
        messages: Sequence[LLMMessageDTO],
        system_prompt: str,
        *,
        response_model: type[TModel] | None = None,
        tools: Sequence[ToolSpecDTO] | None = None,
        images: Sequence[ImageAttachmentDTO] | None = None,
        conversation_id: str | None = None,
        effort: EffortLevel | None = None,
        enable_thinking: bool | None = None,
        on_stream_event: StreamEventCallback | None = None,
        allow_mcp_tools: bool = False,
        timeout_sec: float | None = None,
        call_tag: str | None = None,
        profile_override: str | None = None,
        tool_mode_override: ToolDispatchMode | None = None,
        workspace_scope: str | None = None,
        task_id: str | None = None,
        confirmed_message_count: int | None = None,
        bound_profile_id: str | None = None,
        bound_model: str | None = None,
        force_disable_mcp: bool = True,
    ) -> LLMResponse[TModel]:
        """发起一次面向认知内核的单步多模态/工具调用生成请求。

        做什么：
            校验 `messages` 非空后，以传入的多轮消息历史为准（保留全部 `tool_call_id`
            与附件 `image_id`），复用 `generate()` 的网关路由解析、流式回调 `0-based seq`
            归一化与异常隔离及严格快速失败机制完成单步推演。

        为什么这么做（M4-P2）：
            为 M4 `CognitiveAgentKernel` 提供清晰语义化的单步循环入口，避免在门面层
            重复编写路由与回调包装逻辑。

        参数：
            role_tier: 目标决策/执行角色层级。
            messages: 非空多轮历史消息序列。
            system_prompt: 本步系统提示词。
            response_model: 可选终稿 Pydantic v2 强校验模型。
            tools: 可选本步允许模型调用的工具规格列表。
            images: 可选本步附带的额外图像附件列表。
            conversation_id: 可选后端会话续聊标识。
            effort: 可选推理思考强度覆写。
            enable_thinking: 可选思考流开关覆写。
            on_stream_event: 可选异步流式事件回调。
            allow_mcp_tools: 是否允许后端透传外部 MCP 工具（默认 `False`）。
            timeout_sec: 可选单步超时秒数。
            call_tag: 可选调用语义标签。
            profile_override: 可选临时覆盖的目标 `profile_id`。
            tool_mode_override: 可选单步工具轨道覆盖（`auto`/`native_function_call`/`json_envelope`）。

        返回：
            标准化单步 `LLMResponse[TModel]`（工具步含 `stop_reason="TOOL_CALLS"` 与 `tool_calls`，
            终稿步含 `stop_reason="END_TURN"` 与校验后的 `parsed_model`）。
        """
        message_tuple = tuple(messages)
        if not message_tuple:
            raise ValueError("LLMGateway.generate_step 的 messages 不能为空序列")

        return await self.generate(
            role_tier=role_tier,
            prompt="",
            system_prompt=system_prompt,
            response_model=response_model,
            conversation_id=conversation_id,
            effort=effort,
            enable_thinking=enable_thinking,
            on_stream_event=on_stream_event,
            allow_mcp_tools=allow_mcp_tools,
            timeout_sec=timeout_sec,
            call_tag=call_tag,
            profile_override=profile_override,
            messages=message_tuple,
            images=images,
            tools=tools,
            tool_mode_override=tool_mode_override,
            workspace_scope=workspace_scope,
            task_id=task_id,
            confirmed_message_count=confirmed_message_count,
            bound_profile_id=bound_profile_id,
            bound_model=bound_model,
            force_disable_mcp=force_disable_mcp,
        )

    def switch_tier_model(
        self,
        role_tier: RoleTier,
        provider_and_model: str,
        *,
        validate_env: bool = True,
    ) -> RouteTargetDTO:
        """运行期热切换指定角色的路由目标（对接《03》§6.2 `SwitchTierModelCommand`）。

        参数：
            role_tier: 待切换的四角色层级之一。
            provider_and_model: 目标路由简写字符串（如 `"agy:default@medium"`）。
            validate_env: 是否校验 `OpenAIApiProfileConfig` 必填密钥环境变量，默认 `True`。

        返回：
            已原子生效的 `RouteTargetDTO`。
        """
        return self._router.switch_tier_target(
            role_tier,
            provider_and_model,
            validate_env=validate_env,
        )

    def get_routing_snapshot(self) -> dict[RoleTier, RouteTargetDTO]:
        """返回当前 4 角色生效路由表的只读快照字典。"""
        return self._router.get_routing_snapshot()

    def list_profiles(self) -> list[ProviderProfileConfig]:
        """按 `profile_id` 升序返回全部已声明的 `ProviderProfileConfig` 列表。"""
        return self._router.list_profiles()

    async def check_health(
        self,
        profile_ids: Sequence[str] | None = None,
        timeout_sec: float = 10.0,
    ) -> list[ProviderHealthDTO]:
        """并发探测全部或指定 Profile 的健康可用性状态。

        做什么：
            1. 校验网关未关闭且 `timeout_sec` 为有限正数；
            2. 若 `profile_ids is None` 则探测全部已声明 Profile，否则按入参顺序解析目标
               Profile（遇未知 `profile_id` 立即抛 `LlmConfigError`）；
            3. 使用 `asyncio.gather(..., return_exceptions=True)` 并发调用各 Profile 的
               `health_check(timeout_sec=timeout_sec)`，单个 Profile 构造或探测抛出异常时
               收敛为脱敏的 `ProviderHealthDTO(available=False, ...)`，不拖垮其余节点。

        为什么这么做（M3-R05 / M3-R06）：
            保证 `civ5-llm ping` 与启动自检能快速汇总多后端状态，且单点网络/配置/鉴权故障
            不会中断其他可用后端的健康报告。

        参数：
            profile_ids: 可选待探测 `profile_id` 序列；传 `None` 探测全部。
            timeout_sec: 单个 Profile 探活最大等待秒数，默认 `10.0`。

        返回：
            与目标列表一一对应的 `ProviderHealthDTO` 列表。
        """
        if self._closed:
            raise ProviderUnavailableError(
                "LLMGateway 已关闭，无法执行健康探活检查",
                retryable=False,
            )

        if (
            isinstance(timeout_sec, bool)
            or not isinstance(timeout_sec, (int, float))
            or not math.isfinite(timeout_sec)
            or timeout_sec <= 0
        ):
            raise LlmConfigError(f"check_health 的 timeout_sec 必须为大于 0 的有限数值，收到: {timeout_sec!r}")

        if profile_ids is None:
            targets = self._router.list_profiles()
        else:
            targets = [self._router.get_profile(pid) for pid in profile_ids]

        if not targets:
            return []

        async def _probe_single(profile: ProviderProfileConfig) -> ProviderHealthDTO:
            try:
                provider = self._registry.get_or_create(profile, self._config)
                return await provider.health_check(timeout_sec=timeout_sec)
            except Civ5LlmError as exc:
                return ProviderHealthDTO(
                    profile_id=profile.profile_id,
                    provider_type=profile.provider_type,
                    available=False,
                    latency_ms=None,
                    detail=redact_secrets(exc.message),
                    error_code=exc.code,
                )
            except Exception as exc:
                return ProviderHealthDTO(
                    profile_id=profile.profile_id,
                    provider_type=profile.provider_type,
                    available=False,
                    latency_ms=None,
                    detail=redact_secrets(f"{type(exc).__name__}: {exc}"),
                    error_code="HEALTH_CHECK_ERROR",
                )

        raw_results = await asyncio.gather(
            *(_probe_single(profile) for profile in targets),
            return_exceptions=True,
        )

        reports: list[ProviderHealthDTO] = []
        for profile, item in zip(targets, raw_results, strict=True):
            if isinstance(item, ProviderHealthDTO):
                reports.append(item)
            elif isinstance(item, BaseException):
                # 保留任务取消等 BaseException 语义，不静默吞掉 CancelledError
                if isinstance(item, asyncio.CancelledError):
                    raise item
                reports.append(
                    ProviderHealthDTO(
                        profile_id=profile.profile_id,
                        provider_type=profile.provider_type,
                        available=False,
                        latency_ms=None,
                        detail=redact_secrets(f"{type(item).__name__}: {item}"),
                        error_code="HEALTH_CHECK_ERROR",
                    )
                )
        return reports

    async def aclose(self) -> None:
        """幂等关闭网关并释放全部已缓存 Provider 持有的异步资源。

        做什么：
            标记 `_closed = True` 并委托 `ProviderRegistry.aclose_all()` 容错清理所有连接池与句柄。
        """
        self._closed = True
        await self._registry.aclose_all()

    async def __aenter__(self) -> LLMGateway:
        """进入异步上下文管理器并返回当前网关实例（已关闭时拒绝重入）。"""
        if self._closed:
            raise ProviderUnavailableError(
                "LLMGateway 已关闭，无法重新进入异步上下文",
                retryable=False,
            )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """退出异步上下文管理器时确保调用 `aclose()` 释放全部资源。"""
        await self.aclose()


def create_default_gateway(
    config_path: Path | str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    overrides: Mapping[str, Any] | None = None,
    registry: ProviderRegistry | None = None,
) -> LLMGateway:
    """加载网关配置并装配开箱即用的默认 `LLMGateway` 实例。

    做什么：
        依次调用 `LlmGatewayConfig.load(...)`、`create_default_registry()`（若未注入 `registry`）
        与 `ModelRouter(config, registry=...)`，返回可直接 `async with` 使用的 `LLMGateway`。

    为什么这么做：
        为上层编排模块、`civ5-llm` CLI 与测试脚本提供零样板代码的标准装配入口，同时支持
        通过 `env` / `overrides` / `registry` 实现完全隔离的可测试性。

    参数：
        config_path: 可选显式 JSON 配置文件路径。
        env: 可选环境变量映射（传 `None` 读取 `os.environ`，传 `{}` 隔离宿主机环境）。
        overrides: 可选最高优先级运行期配置覆写字典。
        registry: 可选自定义 `ProviderRegistry`（例如已注册第三方驱动的注册表）。

    返回：
        已完成装配的 `LLMGateway` 实例。
    """
    config = LlmGatewayConfig.load(
        config_path=config_path,
        env=env,
        overrides=overrides,
    )
    effective_registry = registry if registry is not None else create_default_registry()
    router = ModelRouter(config, registry=effective_registry)
    return LLMGateway(config=config, router=router, registry=effective_registry)


__all__: list[str] = [
    "LLMGateway",
    "create_default_gateway",
]

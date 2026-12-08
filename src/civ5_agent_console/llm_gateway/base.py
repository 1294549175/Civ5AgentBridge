"""Civ5 多模型统一网关最小抽象层（`civ5_agent_console.llm_gateway.base`）。

模块职责：
    定义模块 3（`llm_gateway`）面向所有驱动实现的极简统一抽象契约，包括：
    1. 泛型模型类型变量 `TModel` 与异步流式事件回调委托 `StreamEventCallback`；
    2. 不可变内部生成请求数据类 `LLMGenerateRequest[TModel]`（含核心不变量校验）；
    3. 最小抽象基类 `BaseLLMProvider`（4 个抽象成员 + 1 个默认空 `aclose` 资源释放钩子）。

依赖边界与关联红线（M3-R02 / M3-R03 / M3-R06）：
    - 仅允许依赖 Python 标准库、`pydantic` 与 `civ5_agent_console.schemas.llm`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`tests.*`、`openai`、`httpx` 或具体驱动实现；
    - 严禁构建厚重子进程/HTTP 继承树，保持 `BaseLLMProvider` 最小平级抽象接口；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`。
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

from pydantic import BaseModel

from civ5_agent_console.schemas.llm import (
    EffortLevel,
    ImageAttachmentDTO,
    LLMMessageDTO,
    LLMResponse,
    ProviderCapabilities,
    ProviderHealthDTO,
    RoleTier,
    StreamEvent,
    ToolDispatchMode,
    ToolSpecDTO,
)

TModel = TypeVar("TModel", bound=BaseModel)
"""结构化输出目标 Pydantic v2 模型泛型变量。"""

StreamEventCallback = Callable[[StreamEvent], Awaitable[None]]
"""异步流式事件回调委托：接收单条 `StreamEvent` 并在事件循环内异步推送。"""


def _derive_fallback_prompt_from_messages(messages: tuple[LLMMessageDTO, ...]) -> str:
    """从多轮历史消息中派生非空兜底 `prompt` 文本以兼容既有不变量。

    做什么：
        优先选取最后一条 `role == "user"` 且 `content` 非空的消息正文；
        若不存在则回退到最后一条非空 `content`；若历史仅含图片或工具调用，
        返回固定占位摘要 `"[multimodal_or_tool_step]"`。

    为什么这么做（M4-P2）：
        当调用方传入 `messages` 走多轮/多模态通道时，实际请求历史以 `messages` 为准，
        但既有日志、Mock 与单步驱动仍可能读取 `request.prompt`，派生兜底文本可避免破坏旧不变量。
    """
    for msg in reversed(messages):
        if msg.role == "user" and msg.content.strip():
            return msg.content
    for msg in reversed(messages):
        if msg.content.strip():
            return msg.content
    return "[multimodal_or_tool_step]"


@dataclass(frozen=True, slots=True)
class LLMGenerateRequest(Generic[TModel]):
    """网关内部统一 LLM 生成请求数据类。

    做什么：
        封装单次模型调用所需的角色层级、用户提示词、系统提示词、可选结构化输出模型、
        会话续聊标识、推理强度、思考流开关、MCP 工具权限、超时、调用标签，以及
        M4-P2 增量扩展的多轮历史 `messages`、附加 `images`、可用 `tools` 与 `tool_mode_override`。

    为什么这么做（M3-R03 / M4-P2）：
        通过冻结且带基础不变量校验的数据载体，在路由器与各类平级驱动之间传递一致的
        调用上下文，在不破坏既有驱动签名的前提下支持单步多模态与双轨工具协议。
    """

    role_tier: RoleTier
    prompt: str
    system_prompt: str
    response_model: type[TModel] | None = None
    conversation_id: str | None = None
    effort: EffortLevel = "low"
    enable_thinking: bool = False
    allow_mcp_tools: bool = False
    timeout_sec: float | None = None
    call_tag: str | None = None
    model_override: str | None = None
    messages: tuple[LLMMessageDTO, ...] = ()
    images: tuple[ImageAttachmentDTO, ...] = ()
    tools: tuple[ToolSpecDTO, ...] = ()
    tool_mode_override: ToolDispatchMode | None = None
    workspace_scope: str | None = None
    task_id: str | None = None
    confirmed_message_count: int | None = None
    bound_profile_id: str | None = None
    bound_model: str | None = None
    force_disable_mcp: bool = False

    def __post_init__(self) -> None:
        """校验请求核心不变量：拦截空白提示词、重复工具名与非法超时参数。

        做什么：
            1. 当 `messages` 为空时，要求 `prompt` 为非空且非纯空白字符串；
               当 `messages` 非空且 `prompt` 为空时，从 `messages` 自动派生非空兜底 `prompt`；
            2. 校验 `tools` 中不存在重复的工具名；
            3. 校验非空的 `timeout_sec` 为大于 0 的有限数值。

        为什么这么做：
            在进入具体驱动之前快速失败，防止空白提示词、重名工具或非正超时导致
            远端调用与协议编解码出现未定义行为。
        """
        if not self.messages:
            if not isinstance(self.prompt, str) or not self.prompt.strip():
                raise ValueError("LLMGenerateRequest.prompt 不能为空或纯空白字符串")
        else:
            if not isinstance(self.prompt, str):
                raise ValueError("LLMGenerateRequest.prompt 必须为字符串类型")
            if not self.prompt.strip():
                object.__setattr__(
                    self,
                    "prompt",
                    _derive_fallback_prompt_from_messages(self.messages),
                )

        if self.tools:
            seen_tool_names: set[str] = set()
            for spec in self.tools:
                if spec.name in seen_tool_names:
                    raise ValueError(f"LLMGenerateRequest.tools 包含重复的工具名称: {spec.name}")
                seen_tool_names.add(spec.name)

        if self.timeout_sec is not None:
            if (
                isinstance(self.timeout_sec, bool)
                or not isinstance(self.timeout_sec, (int, float))
                or not math.isfinite(self.timeout_sec)
                or self.timeout_sec <= 0
            ):
                raise ValueError("LLMGenerateRequest.timeout_sec 必须为大于 0 的有限数值")

        if self.confirmed_message_count is not None:
            if (
                isinstance(self.confirmed_message_count, bool)
                or not isinstance(self.confirmed_message_count, int)
                or self.confirmed_message_count < 0
            ):
                raise ValueError("LLMGenerateRequest.confirmed_message_count 必须为非负整数或 None")


class BaseLLMProvider(ABC):
    """多模型统一网关最小 Provider 抽象基类。

    做什么：
        约束所有具体驱动（如 Mock、AGY CLI、OpenAI 兼容 API 或未来第三方 CLI）必须提供的
        4 个核心契约成员（`profile_id`、`capabilities`、`generate`、`health_check`）以及
        可选覆写的异步资源释放钩子 `aclose`。

    为什么这么做（M3-R03 / M3-R06）：
        遵循“零继承树、最小接口”红线，不绑定子进程或 HTTP 连接细节，确保新驱动可
        以平级零侵入方式接入动态工厂注册表，并统一支持异步生命周期清理。
    """

    @property
    @abstractmethod
    def profile_id(self) -> str:
        """返回当前 Provider 实例绑定的 Profile 唯一标识（如 `'mock:deterministic'`）。"""

    @property
    @abstractmethod
    def capabilities(self) -> ProviderCapabilities:
        """返回当前 Provider 的静态能力声明 DTO，供路由器按能力决策与降级。"""

    @abstractmethod
    async def generate(
        self,
        request: LLMGenerateRequest[TModel],
        on_stream_event: StreamEventCallback | None = None,
    ) -> LLMResponse[TModel]:
        """执行一次异步模型生成任务并返回强类型响应。

        参数：
            request: 标准化生成请求，包含提示词、可选结构化模型与运行控制项。
            on_stream_event: 可选异步流式事件回调，用于实时推送 `THINKING` / `TEXT` 片段。

        返回：
            包含文本、可选校验后结构化模型与响应元数据的 `LLMResponse[TModel]`。
        """

    @abstractmethod
    async def health_check(self, timeout_sec: float = 10.0) -> ProviderHealthDTO:
        """执行异步健康探活检查并返回结构化可用性状态。

        参数：
            timeout_sec: 本次探活允许的最大等待秒数，默认 10.0 秒。

        返回：
            包含可用性标记、探测耗时与诊断信息的 `ProviderHealthDTO`。
        """

    async def aclose(self) -> None:
        """释放当前 Provider 持有的异步资源（如连接池或后台句柄）。

        做什么：
            提供默认空实现，避免无状态驱动被迫编写样板代码；有状态驱动可按需覆写。
        """
        return None


__all__: list[str] = [
    "BaseLLMProvider",
    "LLMGenerateRequest",
    "StreamEventCallback",
    "TModel",
]

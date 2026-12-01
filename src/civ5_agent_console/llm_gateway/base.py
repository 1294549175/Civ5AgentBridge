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
    LLMResponse,
    ProviderCapabilities,
    ProviderHealthDTO,
    RoleTier,
    StreamEvent,
)

TModel = TypeVar("TModel", bound=BaseModel)
"""结构化输出目标 Pydantic v2 模型泛型变量。"""

StreamEventCallback = Callable[[StreamEvent], Awaitable[None]]
"""异步流式事件回调委托：接收单条 `StreamEvent` 并在事件循环内异步推送。"""


@dataclass(frozen=True, slots=True)
class LLMGenerateRequest(Generic[TModel]):
    """网关内部统一 LLM 生成请求数据类。

    做什么：
        封装单次模型调用所需的角色层级、用户提示词、系统提示词、可选结构化输出模型、
        会话续聊标识、推理强度、思考流开关、MCP 工具权限、超时与调用标签。

    为什么这么做（M3-R03）：
        通过冻结且带基础不变量校验的数据载体，在路由器与各类平级驱动之间传递一致的
        调用上下文，避免驱动签名随参数扩展而频繁破坏兼容性。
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

    def __post_init__(self) -> None:
        """校验请求核心不变量：拦截空白提示词与非法超时参数。

        做什么：
            检查 `prompt` 为非空且非纯空白字符串，以及非空的 `timeout_sec` 为有限正数。

        为什么这么做：
            在进入具体驱动之前快速失败，防止空白提示词浪费远端调用或非正超时导致
            异步等待逻辑出现未定义行为。
        """
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise ValueError("LLMGenerateRequest.prompt 不能为空或纯空白字符串")

        if self.timeout_sec is not None:
            if (
                isinstance(self.timeout_sec, bool)
                or not isinstance(self.timeout_sec, (int, float))
                or not math.isfinite(self.timeout_sec)
                or self.timeout_sec <= 0
            ):
                raise ValueError("LLMGenerateRequest.timeout_sec 必须为大于 0 的有限数值")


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

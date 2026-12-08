"""多模型统一网关共享纯 Pydantic v2 LLM DTO 契约层。

模块职责：
    定义模块 3（`llm_gateway`）与上层决策/编排模块之间跨进程或跨模块共享的
    强类型 LLM 请求路由目标、流式输出事件、Token 用量、能力声明、健康状态及
    泛型结构化响应契约模型。

依赖边界与关联红线（M3-R02 / D-01）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）与同包 `.common`（`Civ5BaseDTO`）；
    - 严禁导入 `openai`、`httpx`、`mcp`、`sqlite3`、`asyncio`、`anyio`、
      `civ5_agent_console.mcp_server.*` 或 `civ5_agent_console.llm_gateway.*`；
    - 严禁使用 `print()`、直接访问 `sys.stdout`、执行磁盘/网络 I/O 或读取环境变量。
"""

from __future__ import annotations

from typing import Any, Generic, Literal, TypeVar

from pydantic import ConfigDict, Field, field_validator, model_validator

from .common import Civ5BaseDTO

# 泛型响应载荷类型变量（私有，不纳入 __all__ 对外契约符号清单）
TModel = TypeVar("TModel")


class Civ5LlmBaseDTO(Civ5BaseDTO):
    """模块 3（LLM 网关）专属 Pydantic v2 DTO 基类。

    做什么：
        继承 `Civ5BaseDTO` 以保持 `isinstance(..., Civ5BaseDTO)` 家族一致性，
        同时显式覆写 `extra="forbid"`，严格拒绝未知或拼写错误的键。

    为什么这么做（D-01 / M3S1-SYNC-01）：
        M2 已封版的 `Civ5BaseDTO` 使用 `extra="ignore"` 以容忍游戏侧 Lua 诊断键，
        而 LLM 网关契约需要强校验配置与结构化输出字段完整性，因此通过子类隔离收紧，
        避免修改已封版的 `schemas/common.py`。
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


RoleTier = Literal[
    "TIER1_ADVISOR",
    "TIER2_CHIEF",
    "TIER3_EXECUTOR",
    "JEV_COLDSTART",
]
"""四类决策/执行角色层级字面量，对应多源路由表 `tier_routes` 的键集合。"""

# 预留未来扩展：当前版本仅开放 "low" / "medium"，后续按需追加 "high"
EffortLevel = Literal["low", "medium"]
"""推理思考强度字面量（当前开放 `low` 与 `medium`，预留未来 `high` 扩展）。"""

StreamChunkType = Literal["THINKING", "TEXT"]
"""流式回调事件分块类型：思考过程（`THINKING`）或正式输出正文（`TEXT`）。"""

PromptInjectionMode = Literal["SKILL_WORKSPACE", "RULE_WORKSPACE", "INLINE_PROMPT"]
"""提示词注入方式：技能工作区、规则工作区或内联提示词。"""

ApiJsonMode = Literal["none", "json_object", "json_schema"]
"""OpenAI 兼容接口结构化 JSON 输出约束模式。"""

LLMMessageRole = Literal["system", "user", "assistant", "tool"]
"""单步多轮对话历史消息角色字面量。"""

ToolDispatchMode = Literal["auto", "native_function_call", "json_envelope"]
"""工具调度轨道模式：自动选择、原生 Function Call 或 JSON 信封回退。"""

StopReasonEnum = Literal["END_TURN", "TOOL_CALLS", "MAX_TOKENS", "ERROR"]
"""单步模型生成结束原因字面量。"""


class ImageAttachmentDTO(Civ5LlmBaseDTO):
    """单步多模态图像附件契约。

    做什么：
        描述传递给网关的单张图片标识、MIME 类型、本地文件路径或 Base64 载荷及说明文字，
        并强制校验 `local_path` 与 `base64_data` 至少提供其一。

    为什么这么做（M4-P2）：
        统一 OpenAI 兼容 API（Base64 Data URL）与 `agy` CLI（隔离工作区附件物化）的
        图像输入载体，避免各驱动各自约定松散字典结构。
    """

    image_id: str = Field(min_length=1)
    mime_type: Literal["image/png", "image/jpeg", "image/webp"] = "image/png"
    local_path: str | None = None
    base64_data: str | None = None
    caption: str = ""

    @field_validator("image_id")
    @classmethod
    def _validate_image_id(cls, value: str) -> str:
        """校验 `image_id` 去除首尾空白后非空，保证附件与历史引用可稳定关联。"""
        stripped = value.strip()
        if not stripped:
            raise ValueError("ImageAttachmentDTO.image_id 不能为空或纯空白字符串")
        return stripped

    @model_validator(mode="after")
    def _validate_image_source(self) -> ImageAttachmentDTO:
        """校验 `local_path` 与 `base64_data` 至少提供一个非空图像来源。"""
        has_local_path = isinstance(self.local_path, str) and bool(self.local_path.strip())
        has_base64 = isinstance(self.base64_data, str) and bool(self.base64_data.strip())
        if not (has_local_path or has_base64):
            raise ValueError("ImageAttachmentDTO 必须至少提供非空的 local_path 或 base64_data")
        return self


class ToolSpecDTO(Civ5LlmBaseDTO):
    """面向 LLM 网关的工具规格声明契约。

    做什么：
        定义单个工具的名称、说明及标准 JSON Schema 入参对象。

    为什么这么做（M4-P2）：
        由 M4 认知内核按角色白名单裁剪后传入 M3，使 M3 在零业务耦合前提下同时编译
        原生 OpenAI `tools` 参数与 JSON 信封 Schema。
    """

    name: str = Field(min_length=1)
    description: str = ""
    parameters_json_schema: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )

    @field_validator("name")
    @classmethod
    def _validate_tool_name(cls, value: str) -> str:
        """校验工具名去除空白后非空且内部不含空白字符，防止双轨协议解析歧义。"""
        stripped = value.strip()
        if not stripped:
            raise ValueError("ToolSpecDTO.name 不能为空或纯空白字符串")
        if any(ch.isspace() for ch in stripped):
            raise ValueError("ToolSpecDTO.name 不能包含空白字符")
        return stripped


class ToolCallDTO(Civ5LlmBaseDTO):
    """跨原生 Function Call 与 JSON 信封统一的标准化工具调用输出契约。

    做什么：
        记录单次工具调用的唯一 `call_id`、目标 `tool_name`、已解析的 `arguments` 字典
        以及原始 JSON 参数文本 `raw_arguments_json`。

    为什么这么做（M4-P2）：
        屏蔽底层双轨协议差异，让上层 `CognitiveAgentKernel` 用同一套逻辑执行工具与
        回填 `tool_call_id` 配对历史。
    """

    call_id: str = Field(min_length=1)
    tool_name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)
    raw_arguments_json: str = "{}"

    @field_validator("call_id", "tool_name")
    @classmethod
    def _validate_non_blank_identifiers(cls, value: str) -> str:
        """校验 `call_id` 与 `tool_name` 去除空白后非空。"""
        stripped = value.strip()
        if not stripped:
            raise ValueError("ToolCallDTO 的标识字段不能为空或纯空白字符串")
        return stripped


class LLMMessageDTO(Civ5LlmBaseDTO):
    """单步多轮对话历史消息契约。

    做什么：
        表示一条带可选多模态附件、工具调用列表或工具回执配对标识的对话消息，
        并校验 `tool` 角色必带 `tool_call_id`、非 `assistant` 角色不得携带 `tool_calls`。

    为什么这么做（M4-P2）：
        使 M4 认知内核维护的滑动图像窗口与工具调用历史能无损透传至 OpenAI API 与
        `agy` 信封序列化层，保留完整 `tool_call_id` 与 `image_id` 配对关系。
    """

    role: LLMMessageRole
    content: str = ""
    images: list[ImageAttachmentDTO] = Field(default_factory=list)
    tool_calls: list[ToolCallDTO] = Field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None

    @model_validator(mode="after")
    def _validate_role_consistency(self) -> LLMMessageDTO:
        """校验消息角色与 `tool_call_id` / `tool_calls` 字段的一致性。"""
        if self.role == "tool":
            if not isinstance(self.tool_call_id, str) or not self.tool_call_id.strip():
                raise ValueError("LLMMessageDTO 当 role='tool' 时必须提供非空 tool_call_id")
        if self.tool_calls and self.role != "assistant":
            raise ValueError("LLMMessageDTO 仅允许 role='assistant' 携带 tool_calls")
        return self


class StreamEvent(Civ5LlmBaseDTO):
    """流式生成回调事件契约。

    做什么：
        封装网关向调用方推送的单条增量文本或思考片段及其来源信息。

    为什么这么做：
        统一屏蔽底层驱动（AGY CLI 流与 OpenAI SSE 流）的差异，使上层观测与 UI
        仅通过稳定强类型事件消费流式输出。
    """

    role_tier: RoleTier
    chunk_type: StreamChunkType
    content: str
    provider_id: str = ""
    seq: int = Field(default=0, ge=0)


class TokenUsageDTO(Civ5LlmBaseDTO):
    """单次 LLM 调用 Token 消耗统计契约。

    做什么：
        记录提示词、补全、思考及总 Token 计数，均约束为非负整数。

    为什么这么做：
        为成本监控与后续多模型配额审计提供统一计数结构，未上报时安全归零。
    """

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    thinking_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class ProviderCapabilities(Civ5LlmBaseDTO):
    """LLM Provider 能力声明契约。

    做什么：
        描述某类 Provider 是否支持流式输出、思考流、会话续聊、工作区技能注入及 MCP 透传。

    为什么这么做：
        供路由器与上层编排在执行前按能力降级或选择兼容策略，避免硬编码驱动名称判断。
    """

    provider_type: str = Field(min_length=1)
    supports_streaming: bool
    supports_thinking_stream: bool
    supports_conversation_resume: bool
    supports_skill_workspace: bool
    supports_mcp_passthrough: bool
    supports_vision: bool = False
    supports_native_tools: bool = False


class RouteTargetDTO(Civ5LlmBaseDTO):
    """角色路由目标契约。

    做什么：
        表示单个角色最终解析出的目标 `profile_id` 与可选模型/推理强度/思考开关覆写。

    为什么这么做：
        将字符串简写（如 `agy:default@medium` 或 `api:ollama:qwen3:8b@low`）与完整字典配置
        统一规约为不可歧义的结构化路由指令。
    """

    profile_id: str = Field(min_length=1)
    model_override: str | None = None
    effort: EffortLevel | None = None
    enable_thinking: bool | None = None


class LLMResponseMeta(Civ5LlmBaseDTO):
    """LLM 调用响应元数据契约。

    做什么：
        记录实际命中的角色、Provider 类型与 Profile、耗时、回退标记、提示词注入方式及 Token 用量。

    为什么这么做：
        将可观测性指标与业务响应正文分离，同时保证 `usage` 使用独立工厂避免共享可变默认值。
    """

    role_tier: RoleTier
    provider_type: str = Field(min_length=1)
    profile_id: str = Field(min_length=1)
    backend_used: str = Field(min_length=1)
    latency_ms: int = Field(ge=0)
    conversation_id: str | None = None
    used_schema_fallback: bool = False
    injection_mode_used: PromptInjectionMode = "INLINE_PROMPT"
    usage: TokenUsageDTO = Field(default_factory=TokenUsageDTO)
    tool_mode_used: Literal["none", "native_function_call", "json_envelope"] = "none"
    image_count_sent: int = Field(default=0, ge=0)
    model_used: str = ""


class LLMResponse(Civ5LlmBaseDTO, Generic[TModel]):
    """多模型统一网关标准泛型响应契约。

    做什么：
        100% 对齐《03_接口设计说明书》§3.1 既有核心字段，并附带强类型 `meta` 元数据与
        泛型 `parsed_model: TModel | None` 结构化校验载荷。

    为什么这么做：
        既兼容仅读取文本/字典载荷的旧调用方，又支持 `LLMResponse[MySchema]` 的端到端
        Pydantic v2 泛型解析与 JSON 往返序列化。
    """

    text: str
    structured_data: dict[str, Any] | None = None
    parsed_model: TModel | None = None
    thinking_log: str = ""
    conversation_id: str | None = None
    backend_used: str = Field(min_length=1)
    latency_ms: int = Field(ge=0)
    meta: LLMResponseMeta
    tool_calls: list[ToolCallDTO] = Field(default_factory=list)
    stop_reason: StopReasonEnum = "END_TURN"


class ProviderHealthDTO(Civ5LlmBaseDTO):
    """Provider 健康检查结果契约。

    做什么：
        反馈指定 Profile 的连通性/可用性状态、探测延迟、诊断详情与标准错误码。

    为什么这么做：
        为网关启动自检、`civ5-llm` 状态探测与故障排查提供脱敏后的结构化状态快照。
    """

    profile_id: str = Field(min_length=1)
    provider_type: str = Field(min_length=1)
    available: bool
    latency_ms: int | None = Field(default=None, ge=0)
    detail: str = ""
    error_code: str | None = None


__all__: list[str] = [
    "ApiJsonMode",
    "Civ5LlmBaseDTO",
    "EffortLevel",
    "ImageAttachmentDTO",
    "LLMMessageDTO",
    "LLMMessageRole",
    "LLMResponse",
    "LLMResponseMeta",
    "PromptInjectionMode",
    "ProviderCapabilities",
    "ProviderHealthDTO",
    "RoleTier",
    "RouteTargetDTO",
    "StopReasonEnum",
    "StreamChunkType",
    "StreamEvent",
    "TokenUsageDTO",
    "ToolCallDTO",
    "ToolDispatchMode",
    "ToolSpecDTO",
]

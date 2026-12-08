"""Civ5 多模型统一网关子包初始化命名空间（`civ5_agent_console.llm_gateway`）。

模块职责：
    - M3-S1 阶段：导出 `errors.py`（脱敏工具与 7 个分层异常符号）及
      `config.py`（4 类冻结 Profile 模型、`LlmGatewayConfig`、`parse_target_spec` 与路径/环境常量）；
    - M3-S2 阶段：增量导出最小抽象层（`base.py`）、动态工厂注册表（`registry.py`）、
      无状态 JSON 工具（`json_utils.py`）、隔离工作区提示词注入器（`prompt_workspace.py`）与
      确定性离线测试桩（`mock_provider.py`）；
    - M3-S4 阶段：增量导出四角色动态路由器（`ModelRouter`）、统一网关门面（`LLMGateway`）与
      便捷工厂（`create_default_gateway`）；严禁急切导入实体驱动、`openai`、`httpx` 或 `cli`。

依赖边界与关联红线（M3-R02 / M3-R03 / M3-R05）：
    - M3-R02（进程内零耦合）：严禁导入 `civ5_agent_console.mcp_server.*`、`tests.*`、`openai`、`httpx`；
    - M3-R05（密钥零落盘与脱敏）：严禁在配置或代码字面量中落盘明文密钥；
    - 静态约束：严禁执行 `print()` 或直接写入 `sys.stdout`。
"""

from __future__ import annotations

from .base import (
    BaseLLMProvider,
    LLMGenerateRequest,
    StreamEventCallback,
    TModel,
)
from .config import (
    ALL_ROLE_TIERS,
    DEFAULT_AGY_PROFILE_ID,
    DEFAULT_CONFIG_RELATIVE_PATH,
    DEFAULT_MOCK_PROFILE_ID,
    ENV_AGY_EXE,
    ENV_CONFIG_PATH,
    ENV_DEFAULT_PROXY,
    ENV_TIER_TARGETS,
    ENV_WORKSPACE_ROOT,
    AgyProfileConfig,
    CustomProfileConfig,
    LlmGatewayConfig,
    MockProfileConfig,
    OpenAIApiProfileConfig,
    ProviderProfileConfig,
    parse_target_spec,
    resolve_default_config_path,
    resolve_default_workspace_root,
    resolve_repo_root,
)
from .errors import (
    DEFAULT_RAW_PREVIEW_MAX_LEN,
    REDACTED_PLACEHOLDER,
    Civ5LlmError,
    LlmConfigError,
    ProviderAuthError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    QuotaProtectionViolationError,
    StructuredOutputError,
    redact_secrets,
)
from .gateway import (
    LLMGateway,
    create_default_gateway,
)
from .json_utils import (
    compact_json_schema,
    extract_first_json_object,
    parse_and_validate_model,
)
from .mock_provider import (
    BUILTIN_CALL_TAGS,
    DeterministicMockProvider,
    MockHandler,
    MockScriptedStep,
    MockStepPredicate,
)
from .prompt_workspace import (
    ANTI_TOOL_CALL_GUARD_TEXT,
    PreparedWorkspace,
    PromptWorkspaceBuilder,
)
from .registry import (
    ProviderFactory,
    ProviderRegistry,
    create_default_registry,
)
from .router import (
    ModelRouter,
)
from .tool_envelope import (
    ENVELOPE_ALLOWED_KEYS,
    STEP_ACTION_CALL_TOOLS,
    STEP_ACTION_FINAL_ANSWER,
    build_envelope_instruction_block,
    build_step_envelope_schema,
    serialize_messages_for_envelope_prompt,
    unpack_envelope_to_response_parts,
)

__all__: list[str] = [
    "ALL_ROLE_TIERS",
    "ANTI_TOOL_CALL_GUARD_TEXT",
    "AgyProfileConfig",
    "BUILTIN_CALL_TAGS",
    "BaseLLMProvider",
    "Civ5LlmError",
    "CustomProfileConfig",
    "DEFAULT_AGY_PROFILE_ID",
    "DEFAULT_CONFIG_RELATIVE_PATH",
    "DEFAULT_MOCK_PROFILE_ID",
    "DEFAULT_RAW_PREVIEW_MAX_LEN",
    "DeterministicMockProvider",
    "ENV_AGY_EXE",
    "ENV_CONFIG_PATH",
    "ENV_DEFAULT_PROXY",
    "ENV_TIER_TARGETS",
    "ENV_WORKSPACE_ROOT",
    "ENVELOPE_ALLOWED_KEYS",
    "LLMGateway",
    "LLMGenerateRequest",
    "LlmConfigError",
    "LlmGatewayConfig",
    "MockHandler",
    "MockProfileConfig",
    "MockScriptedStep",
    "MockStepPredicate",
    "ModelRouter",
    "OpenAIApiProfileConfig",
    "PreparedWorkspace",
    "PromptWorkspaceBuilder",
    "ProviderAuthError",
    "ProviderFactory",
    "ProviderProfileConfig",
    "ProviderRegistry",
    "ProviderTimeoutError",
    "ProviderUnavailableError",
    "QuotaProtectionViolationError",
    "REDACTED_PLACEHOLDER",
    "STEP_ACTION_CALL_TOOLS",
    "STEP_ACTION_FINAL_ANSWER",
    "StreamEventCallback",
    "StructuredOutputError",
    "TModel",
    "build_envelope_instruction_block",
    "build_step_envelope_schema",
    "compact_json_schema",
    "create_default_gateway",
    "create_default_registry",
    "extract_first_json_object",
    "parse_and_validate_model",
    "parse_target_spec",
    "redact_secrets",
    "resolve_default_config_path",
    "resolve_default_workspace_root",
    "resolve_repo_root",
    "serialize_messages_for_envelope_prompt",
    "unpack_envelope_to_response_parts",
]

"""Civ5 多模型统一网关子包初始化命名空间（`civ5_agent_console.llm_gateway`）。

模块职责：
    - WP1 阶段：作为模块 3 顶层包的轻量占位命名空间；
    - WP3 阶段：导出 `errors.py`（脱敏工具与 7 个分层异常符号）及
      `config.py`（4 类冻结 Profile 模型、`LlmGatewayConfig`、`parse_target_spec` 与路径/环境常量）；
    - 后续 M3-S2 ~ M3-S4 阶段：继续增量导出基类、注册表、驱动、路由器与统一网关门面。

依赖边界与关联红线（M3-R01 / M3-R02 / M3-R05）：
    - M3-R02（进程内零耦合）：严禁导入 `civ5_agent_console.mcp_server.*`；
    - M3-R01（反重力 4 倍额度防线）：严禁定义自定义智能体配置或传入 `--agent` 参数；
    - M3-R05（密钥零落盘与脱敏）：严禁在配置或代码字面量中落盘明文密钥；
    - 静态约束：严禁执行 `print()` 或直接写入 `sys.stdout`。
"""

from __future__ import annotations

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

__all__: list[str] = [
    "ALL_ROLE_TIERS",
    "AgyProfileConfig",
    "Civ5LlmError",
    "CustomProfileConfig",
    "DEFAULT_AGY_PROFILE_ID",
    "DEFAULT_CONFIG_RELATIVE_PATH",
    "DEFAULT_MOCK_PROFILE_ID",
    "DEFAULT_RAW_PREVIEW_MAX_LEN",
    "ENV_AGY_EXE",
    "ENV_CONFIG_PATH",
    "ENV_DEFAULT_PROXY",
    "ENV_TIER_TARGETS",
    "ENV_WORKSPACE_ROOT",
    "LlmConfigError",
    "LlmGatewayConfig",
    "MockProfileConfig",
    "OpenAIApiProfileConfig",
    "ProviderAuthError",
    "ProviderProfileConfig",
    "ProviderTimeoutError",
    "ProviderUnavailableError",
    "QuotaProtectionViolationError",
    "REDACTED_PLACEHOLDER",
    "StructuredOutputError",
    "parse_target_spec",
    "redact_secrets",
    "resolve_default_config_path",
    "resolve_default_workspace_root",
    "resolve_repo_root",
]

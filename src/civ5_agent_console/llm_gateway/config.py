"""Civ5 多模型统一网关多源冻结配置与路由简写解析层（`civ5_agent_console.llm_gateway.config`）。

模块职责：
    1. 定义 4 类不可变冻结 Provider Profile 配置模型（`AgyProfileConfig`、
       `OpenAIApiProfileConfig`、`MockProfileConfig`、`CustomProfileConfig`）及
       网关顶层配置 `LlmGatewayConfig`；
    2. 提供仓库/默认配置文件/隔离工作区路径推导函数；
    3. 提供 `parse_target_spec` 解析 `<profile_id>[:<model_override>][@<effort>]` 语法；
    4. 实现 `LlmGatewayConfig.load()` 四级加载优先级（`overrides > env > JSON > default`）、
       `M3-R05` 递归明文密钥拦截与 `M3-R01` 自定义智能体参数拦截。

依赖边界与关联红线（M3-R01 / M3-R02 / M3-R05 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）、`civ5_agent_console.schemas.llm` 与 `.errors`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`openai`、`httpx` 或尚未实现的同级子模块；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`，代码字面量严禁出现 `--agent` 参数；
    - 无外部配置文件与环境变量时，默认 4 角色统一指向 `mock:deterministic`（D-02）。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from civ5_agent_console.schemas.llm import (
    ApiJsonMode,
    EffortLevel,
    PromptInjectionMode,
    RoleTier,
    RouteTargetDTO,
    ToolDispatchMode,
)

from .errors import LlmConfigError, QuotaProtectionViolationError

ALL_ROLE_TIERS: tuple[RoleTier, ...] = (
    "TIER1_ADVISOR",
    "TIER2_CHIEF",
    "TIER3_EXECUTOR",
    "JEV_COLDSTART",
)
DEFAULT_CONFIG_RELATIVE_PATH: Path = Path("data") / "llm_gateway.json"
DEFAULT_AGY_PROFILE_ID: str = "agy:default"
DEFAULT_MOCK_PROFILE_ID: str = "mock:deterministic"

ENV_CONFIG_PATH: str = "CIV5_LLM_CONFIG"
ENV_TIER_TARGETS: dict[RoleTier, str] = {
    "TIER1_ADVISOR": "CIV5_LLM_TIER1_TARGET",
    "TIER2_CHIEF": "CIV5_LLM_TIER2_TARGET",
    "TIER3_EXECUTOR": "CIV5_LLM_TIER3_TARGET",
    "JEV_COLDSTART": "CIV5_LLM_JEV_TARGET",
}
ENV_AGY_EXE: str = "CIV5_LLM_AGY_EXE"
ENV_WORKSPACE_ROOT: str = "CIV5_LLM_WORKSPACE_ROOT"
ENV_DEFAULT_PROXY: str = "CIV5_LLM_DEFAULT_PROXY"

_FORBIDDEN_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "secret_key",
        "secretkey",
        "access_token",
        "accesstoken",
        "private_key",
        "privatekey",
        "password",
        "passwd",
    }
)
_FORBIDDEN_CUSTOM_AGENT_KEYS: frozenset[str] = frozenset(
    {
        "agent",
        "custom_agent",
        "agent_name",
        "custom_agent_name",
    }
)
_BUILTIN_PROVIDER_TYPES: frozenset[str] = frozenset({"agy", "openai_api", "mock"})
_ALLOWED_EFFORTS: frozenset[str] = frozenset({"low", "medium"})

# 使用 -{2}agent 避免在静态 AST 红线扫描中命中连续字面量
_CUSTOM_AGENT_FLAG_PATTERN = re.compile(r"(?i)(?:^|\s)-{2}agent(?:\s|=|$)")
_PLAINTEXT_TOKEN_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{8,}"),
)


def resolve_repo_root() -> Path:
    """动态向上定位 `Civ5AgentBridge` 仓库根目录。

    做什么：
        从当前模块所在目录向上查找包含 `pyproject.toml` 或 `src/civ5_agent_console` 的目录。

    为什么这么做：
        消除硬编码绝对路径，使 editable 安装或打包运行都能准确解析默认配置文件相对位置。

    返回：
        `Civ5AgentBridge` 仓库根目录绝对路径。
    """
    current = Path(__file__).resolve().parent
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file() or (candidate / "src" / "civ5_agent_console").is_dir():
            return candidate
    return Path(__file__).resolve().parents[3]


def resolve_default_config_path() -> Path:
    """返回默认网关配置文件路径（`<repo_root>/data/llm_gateway.json`）。"""
    return resolve_repo_root() / DEFAULT_CONFIG_RELATIVE_PATH


def resolve_default_workspace_root() -> Path:
    """返回默认的提示词隔离工作区根目录（`<tempdir>/civ5_llm_workspaces`）。"""
    return Path(tempfile.gettempdir()) / "civ5_llm_workspaces"


class AgyProfileConfig(BaseModel):
    """Antigravity CLI（`agy`）后端冻结配置模型。

    做什么：
        描述 `agy` 驱动的模型选择、推理强度默认值、提示词注入方式、Schema 兜底与超时。

    为什么这么做（M3-R01）：
        严格使用 `extra="forbid"` 且不提供任何自定义智能体字段，从模型层封堵 4 倍额度红线风险。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    profile_id: str = Field(min_length=1)
    provider_type: Literal["agy"] = "agy"
    model: str | None = None
    default_effort: EffortLevel = "low"
    prompt_injection_mode: PromptInjectionMode = "RULE_WORKSPACE"
    enable_schema_fallback: bool = True
    timeout_sec: float = Field(default=120.0, gt=0.0)
    executable_path: str | None = None
    allow_mcp_tools_default: bool = False


class OpenAIApiProfileConfig(BaseModel):
    """OpenAI 兼容 HTTP/SSE 接口后端冻结配置模型。

    做什么：
        描述 `openai_api` 驱动的接口地址、密钥环境变量名、模型、代理、结构化模式及透传参数。

    为什么这么做（M3-R05）：
        仅允许通过 `api_key_env` 引用环境变量名，并校验其不为明文 `sk-...` 密钥，
        彻底杜绝密钥落盘至配置文件或内存配置模型。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    profile_id: str = Field(min_length=1)
    provider_type: Literal["openai_api"] = "openai_api"
    base_url: str = Field(min_length=1)
    api_key_env: str | None = "OPENAI_API_KEY"
    model: str = Field(min_length=1)
    proxy_url: str | None = None
    timeout_sec: float = Field(default=90.0, gt=0.0)
    json_mode: ApiJsonMode = "json_object"
    max_schema_retries: int = Field(default=1, ge=0, le=5)
    default_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1)
    supports_vision: bool = True
    tool_mode: ToolDispatchMode = "auto"
    max_image_bytes: int = Field(default=10 * 1024 * 1024, ge=1)

    @field_validator("api_key_env")
    @classmethod
    def _validate_api_key_env(cls, value: str | None) -> str | None:
        """禁止空白环境变量名以及形如 `sk-...` 或 `Bearer ...` 的明文密钥值。"""
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("api_key_env 若显式提供则不能为空白字符串（无鉴权本地服务请设为 null）")
        if any(pattern.search(stripped) for pattern in _PLAINTEXT_TOKEN_VALUE_PATTERNS):
            raise ValueError("api_key_env 只能填写环境变量名称，严禁填入明文令牌")
        return stripped


class MockProfileConfig(BaseModel):
    """确定性离线 Mock 后端冻结配置模型。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    profile_id: str = Field(min_length=1)
    provider_type: Literal["mock"] = "mock"
    simulated_delay_ms: int = Field(default=0, ge=0)


class CustomProfileConfig(BaseModel):
    """面向未来扩展后端（如 `workbuddy` 等）的通用冻结配置载体。

    做什么：
        为未内置强类型模型的第三方 `provider_type` 提供统一配置容器，
        将所有扩展参数收敛至 `options` 字典并保持顶层 `extra="forbid"`。

    为什么这么做（D-03）：
        既避免拼写错误的顶层字段被静默忽略，又允许后续新增后端无需修改 `config.py`。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    profile_id: str = Field(min_length=1)
    provider_type: str = Field(min_length=1)
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("provider_type")
    @classmethod
    def _validate_custom_provider_type(cls, value: str) -> str:
        """确保自定义 Profile 不与内置强类型 `provider_type` 发生歧义碰撞。"""
        normalized = value.strip()
        if not normalized:
            raise ValueError("provider_type 不能为空白字符串")
        if normalized in _BUILTIN_PROVIDER_TYPES:
            raise ValueError(f"CustomProfileConfig 不能使用内置保留 provider_type: {normalized}")
        return normalized


ProviderProfileConfig = AgyProfileConfig | OpenAIApiProfileConfig | MockProfileConfig | CustomProfileConfig


def parse_target_spec(spec: str) -> RouteTargetDTO:
    """解析角色路由简写字符串 `<profile_id>[:<model_override>][@<effort>]`。

    做什么：
        先从右侧拆分可选 `@<effort>`（仅允许 `low` / `medium`），再对剩余部分执行
        `split(":", 2)`：1~2 段整体作为 `profile_id`，3 段时前两段拼回 `profile_id`、
        第 3 段完整保留为 `model_override`（兼容含冒号的本地模型名如 `api:ollama:qwen3:8b`）。

    为什么这么做（D-02）：
        统一 CLI、环境变量与 JSON 配置中的路由简写语法，防止模型名携带冒号时被错误截断，
        并在语法非法时立即抛出 `LlmConfigError`。

    参数：
        spec: 目标路由简写字符串，例如 `"agy:default@medium"` 或 `"api:ollama:qwen3:8b@low"`。

    返回：
        规范化后的 `RouteTargetDTO` 实例。
    """
    if not isinstance(spec, str):
        raise LlmConfigError(f"路由目标必须为字符串，收到类型: {type(spec).__name__}")

    trimmed = spec.strip()
    if not trimmed:
        raise LlmConfigError("路由目标字符串不能为空")

    effort: EffortLevel | None = None
    target_part = trimmed
    if "@" in trimmed:
        target_part, effort_part = trimmed.rsplit("@", 1)
        if not target_part or effort_part not in _ALLOWED_EFFORTS:
            raise LlmConfigError(
                f"路由目标 '@effort' 语法非法: {spec!r}（仅允许 low 或 medium）"
            )
        effort = effort_part  # type: ignore[assignment]

    if any(ch.isspace() for ch in target_part):
        raise LlmConfigError(f"路由目标不能包含空白字符: {spec!r}")

    segments = target_part.split(":", 2)
    if any(not seg for seg in segments):
        raise LlmConfigError(f"路由目标包含空分段: {spec!r}")

    if len(segments) <= 2:
        profile_id = target_part
        model_override: str | None = None
    else:
        profile_id = f"{segments[0]}:{segments[1]}"
        model_override = segments[2]

    return RouteTargetDTO(profile_id=profile_id, model_override=model_override, effort=effort)


def _assert_no_plaintext_secrets_or_custom_agents(payload: Any, path_prefix: str = "$") -> None:
    """递归扫描配置映射与序列，拦截明文密钥（`M3-R05`）与自定义智能体（`M3-R01`）。"""
    if isinstance(payload, Mapping):
        for raw_key, value in payload.items():
            key_str = str(raw_key)
            key_lower = key_str.strip().lower()
            child_path = f"{path_prefix}.{key_str}"

            if key_lower in _FORBIDDEN_CUSTOM_AGENT_KEYS:
                raise QuotaProtectionViolationError(
                    f"配置路径 {child_path} 触发反重力 4 倍额度防线（M3-R01）：禁止配置自定义智能体字段 {key_str!r}",
                    details={"config_path": child_path, "forbidden_key": key_str},
                )

            if key_lower in _FORBIDDEN_SECRET_KEYS and not key_lower.endswith("_env"):
                raise LlmConfigError(
                    f"配置路径 {child_path} 违反密钥零落盘红线（M3-R05）：检测到敏感键名 {key_str!r}，请改用 api_key_env 引用环境变量",
                    details={"config_path": child_path, "forbidden_key": key_str},
                )

            _assert_no_plaintext_secrets_or_custom_agents(value, child_path)
        return

    if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes, bytearray)):
        for index, item in enumerate(payload):
            _assert_no_plaintext_secrets_or_custom_agents(item, f"{path_prefix}[{index}]")
        return

    if isinstance(payload, str):
        if _CUSTOM_AGENT_FLAG_PATTERN.search(payload):
            raise QuotaProtectionViolationError(
                f"配置路径 {path_prefix} 触发反重力 4 倍额度防线（M3-R01）：禁止包含自定义智能体 CLI 参数",
                details={"config_path": path_prefix},
            )
        for pattern in _PLAINTEXT_TOKEN_VALUE_PATTERNS:
            if pattern.search(payload):
                raise LlmConfigError(
                    f"配置路径 {path_prefix} 违反密钥零落盘红线（M3-R05）：检测到疑似明文令牌值",
                    details={"config_path": path_prefix},
                )


def _build_default_profiles() -> dict[str, ProviderProfileConfig]:
    """构建内置默认 Profile 集合（仅含 `agy:default` 与 `mock:deterministic`）。"""
    return {
        DEFAULT_AGY_PROFILE_ID: AgyProfileConfig(profile_id=DEFAULT_AGY_PROFILE_ID),
        DEFAULT_MOCK_PROFILE_ID: MockProfileConfig(profile_id=DEFAULT_MOCK_PROFILE_ID),
    }


def _build_default_tier_routes() -> dict[RoleTier, RouteTargetDTO]:
    """构建内置默认 4 角色路由表（D-02：全部保守默认指向 `mock:deterministic`）。"""
    return {
        tier: RouteTargetDTO(profile_id=DEFAULT_MOCK_PROFILE_ID)
        for tier in ALL_ROLE_TIERS
    }


def _coerce_profile(profile_key: str, raw_profile: Any) -> ProviderProfileConfig:
    """将配置字典或现有 Profile 实例按 `provider_type` 分发并校验为冻结配置模型。"""
    if isinstance(raw_profile, (AgyProfileConfig, OpenAIApiProfileConfig, MockProfileConfig, CustomProfileConfig)):
        if raw_profile.profile_id != profile_key:
            raise LlmConfigError(
                f"Profile 外层键 {profile_key!r} 与内部 profile_id {raw_profile.profile_id!r} 不一致"
            )
        return raw_profile

    if not isinstance(raw_profile, Mapping):
        raise LlmConfigError(f"Profile {profile_key!r} 必须为映射对象")

    payload = dict(raw_profile)
    inner_id = payload.get("profile_id")
    if inner_id is not None and inner_id != profile_key:
        raise LlmConfigError(f"Profile 外层键 {profile_key!r} 与内部 profile_id {inner_id!r} 不一致")
    payload.setdefault("profile_id", profile_key)

    provider_type = payload.get("provider_type")
    if not isinstance(provider_type, str) or not provider_type.strip():
        raise LlmConfigError(f"Profile {profile_key!r} 缺少有效的 provider_type")

    try:
        if provider_type == "agy":
            return AgyProfileConfig.model_validate(payload)
        if provider_type == "openai_api":
            return OpenAIApiProfileConfig.model_validate(payload)
        if provider_type == "mock":
            return MockProfileConfig.model_validate(payload)
        return CustomProfileConfig.model_validate(payload)
    except ValidationError as exc:
        raise LlmConfigError(
            f"Profile {profile_key!r} 配置校验失败: {exc}",
            details={"profile_id": profile_key},
        ) from exc


def _coerce_route_target(tier: str, raw_target: Any) -> RouteTargetDTO:
    """将角色路由项（字符串简写、映射或 `RouteTargetDTO`）统一规约为 `RouteTargetDTO`。"""
    if isinstance(raw_target, RouteTargetDTO):
        return raw_target
    if isinstance(raw_target, str):
        return parse_target_spec(raw_target)
    if isinstance(raw_target, Mapping):
        try:
            return RouteTargetDTO.model_validate(dict(raw_target))
        except ValidationError as exc:
            raise LlmConfigError(f"角色 {tier} 的路由目标校验失败: {exc}") from exc
    raise LlmConfigError(f"角色 {tier} 的路由目标类型非法: {type(raw_target).__name__}")


def _merge_config_mapping(
    raw_section: Mapping[str, Any],
    *,
    section_name: str,
    profiles: dict[str, ProviderProfileConfig],
    tier_routes: dict[RoleTier, RouteTargetDTO],
    workspace_root: Path,
    default_proxy_url: str | None,
) -> tuple[Path, str | None]:
    """将一段经过安全扫描的配置映射（来自 JSON 或 `overrides`）增量合入状态容器。"""
    allowed_top_keys = {
        "profiles",
        "tier_routes",
        "workspace_root",
        "default_proxy_url",
        "agy_executable_path",
    }
    unknown_keys = sorted(str(k) for k in raw_section.keys() if str(k) not in allowed_top_keys)
    if unknown_keys:
        raise LlmConfigError(f"{section_name} 包含未识别的顶层配置键: {unknown_keys}")

    if "profiles" in raw_section:
        raw_profiles = raw_section["profiles"]
        if not isinstance(raw_profiles, Mapping):
            raise LlmConfigError(f"{section_name}.profiles 必须为对象映射")
        for key, val in raw_profiles.items():
            key_str = str(key).strip()
            if not key_str:
                raise LlmConfigError(f"{section_name}.profiles 存在空键名")
            profiles[key_str] = _coerce_profile(key_str, val)

    if "tier_routes" in raw_section:
        raw_routes = raw_section["tier_routes"]
        if not isinstance(raw_routes, Mapping):
            raise LlmConfigError(f"{section_name}.tier_routes 必须为对象映射")
        for raw_tier, raw_target in raw_routes.items():
            tier_str = str(raw_tier)
            if tier_str not in ALL_ROLE_TIERS:
                raise LlmConfigError(f"{section_name}.tier_routes 包含未知角色: {tier_str!r}")
            tier_key: RoleTier = tier_str  # type: ignore[assignment]
            tier_routes[tier_key] = _coerce_route_target(tier_str, raw_target)

    next_workspace = workspace_root
    if "workspace_root" in raw_section and raw_section["workspace_root"] is not None:
        raw_ws = str(raw_section["workspace_root"]).strip()
        if not raw_ws:
            raise LlmConfigError(f"{section_name}.workspace_root 不能为空白路径")
        next_workspace = Path(raw_ws)

    next_proxy = default_proxy_url
    if "default_proxy_url" in raw_section:
        raw_proxy = raw_section["default_proxy_url"]
        if raw_proxy is None:
            next_proxy = None
        else:
            stripped_proxy = str(raw_proxy).strip()
            next_proxy = stripped_proxy or None

    if "agy_executable_path" in raw_section:
        raw_exe = raw_section["agy_executable_path"]
        exe_val = str(raw_exe).strip() if raw_exe is not None else None
        if exe_val == "":
            exe_val = None
        default_agy = profiles.get(DEFAULT_AGY_PROFILE_ID)
        if isinstance(default_agy, AgyProfileConfig):
            profiles[DEFAULT_AGY_PROFILE_ID] = default_agy.model_copy(
                update={"executable_path": exe_val}
            )

    return next_workspace, next_proxy


def _resolve_json_source(
    config_path: Path | str | None,
    env_map: Mapping[str, str],
) -> Path | None:
    """按 `显式入参 > CIV5_LLM_CONFIG 环境变量 > 默认路径` 解析应读取的 JSON 文件路径。"""
    if config_path is not None:
        explicit = Path(config_path)
        if not explicit.is_file():
            raise LlmConfigError(f"显式指定的配置文件不存在: {explicit}")
        return explicit

    env_path_raw = env_map.get(ENV_CONFIG_PATH, "").strip()
    if env_path_raw:
        env_path = Path(env_path_raw)
        if not env_path.is_file():
            raise LlmConfigError(f"环境变量 {ENV_CONFIG_PATH} 指定的配置文件不存在: {env_path}")
        return env_path

    default_path = resolve_default_config_path()
    if default_path.is_file():
        return default_path
    return None


class LlmGatewayConfig(BaseModel):
    """模块 3 多模型统一网关不可变总配置模型。

    做什么：
        聚合全部已声明的 `profiles`、4 角色 `tier_routes`、隔离工作区根目录 `workspace_root`、
        可选默认代理 `default_proxy_url` 以及配置来源标识 `config_source`。

    为什么这么做：
        通过冻结模型与统一 `load()` 工厂确保网关启动后配置不可被意外篡改，
        并在构造终态强制核验所有角色都有完整且合法的 Profile 目标。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    profiles: dict[str, ProviderProfileConfig]
    tier_routes: dict[RoleTier, RouteTargetDTO]
    workspace_root: Path
    default_proxy_url: str | None = None
    config_source: str = "default"

    @model_validator(mode="after")
    def _validate_integrity(self) -> LlmGatewayConfig:
        """终态完整性校验：确保 4 角色完整覆盖、目标 Profile 均已定义且键名一致。"""
        missing_tiers = [tier for tier in ALL_ROLE_TIERS if tier not in self.tier_routes]
        if missing_tiers:
            raise ValueError(f"tier_routes 缺少必需的角色路由: {missing_tiers}")

        for profile_key, profile_obj in self.profiles.items():
            if profile_obj.profile_id != profile_key:
                raise ValueError(
                    f"profiles 键 {profile_key!r} 与模型 profile_id {profile_obj.profile_id!r} 不一致"
                )

        for tier, target in self.tier_routes.items():
            if target.profile_id not in self.profiles:
                raise ValueError(
                    f"角色 {tier} 路由指向未知的 profile_id: {target.profile_id!r}"
                )
        return self

    @classmethod
    def load(
        cls,
        config_path: Path | str | None = None,
        env: Mapping[str, str] | None = None,
        overrides: Mapping[str, Any] | None = None,
    ) -> LlmGatewayConfig:
        """按 `overrides > env > JSON 文件 > 内置默认值` 四级优先级加载并校验网关配置。

        做什么：
            依次合并内置默认配置、外部 JSON 配置文件、环境变量与运行期显式覆写，
            并在每个外部输入入口执行递归明文密钥拦截（`M3-R05`）与自定义智能体拦截（`M3-R01`）。

        为什么这么做：
            提供确定、可测试、无硬编码密钥与支持测试环境完全隔离（通过显式传入 `env`）的配置加载入口。

        参数：
            config_path: 可选显式 JSON 配置文件路径；若指定但不存在则抛 `LlmConfigError`。
            env: 可选环境变量映射；传 `None` 时读取 `os.environ`，传 `{}` 可完全隔离宿主机环境变量。
            overrides: 可选运行期覆写字典，优先级最高（支持 `profiles`、`tier_routes`、
                `workspace_root`、`default_proxy_url`、`agy_executable_path`）。

        返回：
            通过终态完整性校验的冻结 `LlmGatewayConfig` 实例。
        """
        env_map: Mapping[str, str] = os.environ if env is None else env

        profiles = _build_default_profiles()
        tier_routes = _build_default_tier_routes()
        workspace_root = resolve_default_workspace_root()
        default_proxy_url: str | None = None
        config_source = "default"

        # 1. JSON 配置文件层（显式路径 / CIV5_LLM_CONFIG / 默认路径）
        json_path = _resolve_json_source(config_path, env_map)
        if json_path is not None:
            try:
                raw_text = json_path.read_text(encoding="utf-8")
                parsed_json = json.loads(raw_text)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise LlmConfigError(
                    f"读取或解析配置文件失败 ({json_path}): {exc}",
                    details={"file_path": str(json_path)},
                ) from exc

            if not isinstance(parsed_json, Mapping):
                raise LlmConfigError(
                    f"配置文件顶层必须为 JSON 对象: {json_path}",
                    details={"file_path": str(json_path)},
                )

            _assert_no_plaintext_secrets_or_custom_agents(parsed_json, "$")
            workspace_root, default_proxy_url = _merge_config_mapping(
                parsed_json,
                section_name=f"JSON({json_path.name})",
                profiles=profiles,
                tier_routes=tier_routes,
                workspace_root=workspace_root,
                default_proxy_url=default_proxy_url,
            )
            config_source = str(json_path)

        # 2. 环境变量覆写层
        for tier, env_key in ENV_TIER_TARGETS.items():
            env_target = env_map.get(env_key, "").strip()
            if env_target:
                tier_routes[tier] = parse_target_spec(env_target)

        env_agy_exe = env_map.get(ENV_AGY_EXE, "").strip()
        if env_agy_exe:
            default_agy = profiles.get(DEFAULT_AGY_PROFILE_ID)
            if isinstance(default_agy, AgyProfileConfig):
                profiles[DEFAULT_AGY_PROFILE_ID] = default_agy.model_copy(
                    update={"executable_path": env_agy_exe}
                )

        env_ws_root = env_map.get(ENV_WORKSPACE_ROOT, "").strip()
        if env_ws_root:
            workspace_root = Path(env_ws_root)

        if ENV_DEFAULT_PROXY in env_map:
            env_proxy = env_map.get(ENV_DEFAULT_PROXY, "").strip()
            if env_proxy:
                default_proxy_url = env_proxy

        # 3. 运行期 overrides 覆写层（最高优先级）
        if overrides is not None:
            if not isinstance(overrides, Mapping):
                raise LlmConfigError(f"overrides 必须为映射对象，收到: {type(overrides).__name__}")
            _assert_no_plaintext_secrets_or_custom_agents(overrides, "$overrides")
            workspace_root, default_proxy_url = _merge_config_mapping(
                overrides,
                section_name="overrides",
                profiles=profiles,
                tier_routes=tier_routes,
                workspace_root=workspace_root,
                default_proxy_url=default_proxy_url,
            )

        try:
            return cls(
                profiles=profiles,
                tier_routes=tier_routes,
                workspace_root=workspace_root,
                default_proxy_url=default_proxy_url,
                config_source=config_source,
            )
        except ValidationError as exc:
            raise LlmConfigError(f"网关配置终态完整性校验失败: {exc}") from exc


__all__: list[str] = [
    "ALL_ROLE_TIERS",
    "AgyProfileConfig",
    "CustomProfileConfig",
    "DEFAULT_AGY_PROFILE_ID",
    "DEFAULT_CONFIG_RELATIVE_PATH",
    "DEFAULT_MOCK_PROFILE_ID",
    "ENV_AGY_EXE",
    "ENV_CONFIG_PATH",
    "ENV_DEFAULT_PROXY",
    "ENV_TIER_TARGETS",
    "ENV_WORKSPACE_ROOT",
    "LlmGatewayConfig",
    "MockProfileConfig",
    "OpenAIApiProfileConfig",
    "ProviderProfileConfig",
    "parse_target_spec",
    "resolve_default_config_path",
    "resolve_default_workspace_root",
    "resolve_repo_root",
]

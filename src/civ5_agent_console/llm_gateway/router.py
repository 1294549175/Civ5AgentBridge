"""Civ5 多模型统一网关四角色动态路由器（`civ5_agent_console.llm_gateway.router`）。

模块职责：
    实现 `ModelRouter`，负责维护 4 类角色层级（`TIER1_ADVISOR`、`TIER2_CHIEF`、
    `TIER3_EXECUTOR`、`JEV_COLDSTART`）到后端 Profile 的运行期动态路由表，包括：
    1. 按角色与可选单次调用覆写参数解析目标 Profile 与规范化 `RouteTargetDTO`；
    2. 线程安全的原子热切换 `switch_tier_target()`（校验合法性、注册表状态及可选密钥环境变量，
       失败时保证原路由表严格不变）；
    3. 提供只读路由快照 `get_routing_snapshot()` 与已声明 Profile 查询接口。

依赖边界与关联红线（M3-R02 / M3-R03 / M3-R04 / M3-R05 / D-01）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas.llm` 及同包 `.config`、`.errors`、`.registry`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`tests.*`、`openai`、`httpx` 或具体 Provider 驱动模块；
    - 严禁出现具体 Provider 驱动类（如 `AgyCliProvider`）的 `isinstance` 硬编码分支；
    - 严禁在日志、异常或返回值中泄露任何环境变量明文密钥；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`，代码字面量严禁出现禁止参数。
"""

from __future__ import annotations

import os
import threading
from typing import Final

from civ5_agent_console.schemas.llm import (
    EffortLevel,
    RoleTier,
    RouteTargetDTO,
)

from .config import (
    ALL_ROLE_TIERS,
    AgyProfileConfig,
    LlmGatewayConfig,
    OpenAIApiProfileConfig,
    ProviderProfileConfig,
    parse_target_spec,
)
from .errors import LlmConfigError, ProviderAuthError
from .registry import ProviderRegistry

_ALLOWED_EFFORTS: Final[frozenset[str]] = frozenset({"low", "medium"})


def _validate_role_tier(role_tier: str) -> RoleTier:
    """校验 `role_tier` 是否为合法的四角色层级之一。

    做什么：
        检查入参是否为 `ALL_ROLE_TIERS` 中的合法字符串；非法时立即抛出 `LlmConfigError`。

    为什么这么做（M3-R04）：
        在路由查询与热切换入口尽早拦截拼写错误或未定义角色，避免产生隐式降级或 KeyError。
    """
    if not isinstance(role_tier, str) or role_tier not in ALL_ROLE_TIERS:
        raise LlmConfigError(
            f"未知的角色层级 role_tier: {role_tier!r}（允许值: {list(ALL_ROLE_TIERS)}）",
            details={"role_tier": str(role_tier)},
        )
    return role_tier  # type: ignore[return-value]


class ModelRouter:
    """多模型统一网关四角色动态路由器。

    做什么：
        持有网关冻结配置中的 `profiles` 与运行期可热切换的 4 角色 `tier_routes`，
        通过可重入锁保护路由表的原子更新与并发读取，并按确定优先级计算单次调用的
        有效推理强度（`effort`）与思考流开关（`enable_thinking`）。

    为什么这么做（M3-R03 / M3-R04 / D-01）：
        将“选哪个后端、用什么参数”从 `LLMGateway` 门面与具体 Provider 驱动中解耦，
        支持运行期热切换且在任何配置/注册/鉴权校验失败时保持原路由严格无污染。
    """

    def __init__(
        self,
        config: LlmGatewayConfig,
        *,
        registry: ProviderRegistry | None = None,
    ) -> None:
        """初始化 `ModelRouter` 并校验初始 4 角色路由完整性。

        参数：
            config: 已加载并通过校验的冻结网关总配置 `LlmGatewayConfig`。
            registry: 可选注入的 `ProviderRegistry`，用于在 `switch_tier_target()` 时
                校验目标 Profile 的 `provider_type` 是否已注册。
        """
        if not isinstance(config, LlmGatewayConfig):
            raise LlmConfigError(
                f"ModelRouter 需要 LlmGatewayConfig 实例，收到: {type(config).__name__}"
            )

        missing_tiers = [tier for tier in ALL_ROLE_TIERS if tier not in config.tier_routes]
        if missing_tiers:
            raise LlmConfigError(
                f"网关配置 tier_routes 缺少必需的角色路由: {missing_tiers}",
                details={"missing_tiers": missing_tiers},
            )

        for tier, target in config.tier_routes.items():
            if target.profile_id not in config.profiles:
                raise LlmConfigError(
                    f"角色 {tier} 的初始路由指向未知 profile_id: {target.profile_id!r}",
                    provider_id=target.profile_id,
                    details={"role_tier": tier, "profile_id": target.profile_id},
                )

        self._config: LlmGatewayConfig = config
        self._profiles: dict[str, ProviderProfileConfig] = dict(config.profiles)
        self._routes: dict[RoleTier, RouteTargetDTO] = {
            tier: target.model_copy() for tier, target in config.tier_routes.items()
        }
        self._registry: ProviderRegistry | None = registry
        self._lock: threading.RLock = threading.RLock()

    def resolve(
        self,
        role_tier: RoleTier,
        *,
        profile_override: str | None = None,
        effort_override: EffortLevel | None = None,
        enable_thinking_override: bool | None = None,
    ) -> tuple[ProviderProfileConfig, RouteTargetDTO]:
        """解析指定角色本次调用应命中的 Profile 与规范化路由目标。

        做什么：
            1. 校验角色层级与可选覆写参数合法性；
            2. 若传入 `profile_override` 则通过 `parse_target_spec()` 解析临时目标，
               否则读取当前锁内生效的角色路由；
            3. 按 `显式覆写 > 路由/覆盖目标配置 > Profile 默认值 > 全局默认值("low"/False)`
               优先级计算最终的 `effort` 与 `enable_thinking`。

        为什么这么做（D-01）：
            让路由表中配置的 `@medium` 或 `enable_thinking` 在上层未显式传参时能够生效，
            同时允许上层按单次调用需要显式覆盖。

        参数：
            role_tier: 四角色层级之一。
            profile_override: 可选单次调用目标简写（如 `"agy:default@medium"`）。
            effort_override: 可选单次推理强度覆盖（`None` 表示遵循路由与 Profile 默认）。
            enable_thinking_override: 可选单次思考流开关覆盖（`None` 表示遵循路由默认）。

        返回：
            `(ProviderProfileConfig, 规范化后的 RouteTargetDTO)` 二元组。
        """
        valid_tier = _validate_role_tier(role_tier)

        if effort_override is not None:
            if not isinstance(effort_override, str) or effort_override not in _ALLOWED_EFFORTS:
                raise LlmConfigError(
                    f"非法的 effort_override 值: {effort_override!r}（仅允许 low 或 medium）",
                    details={"effort_override": str(effort_override)},
                )

        if enable_thinking_override is not None and not isinstance(enable_thinking_override, bool):
            raise LlmConfigError(
                f"enable_thinking_override 必须为 bool 或 None，收到: {type(enable_thinking_override).__name__}"
            )

        with self._lock:
            base_target = self._routes[valid_tier]

        if profile_override is not None:
            active_target = parse_target_spec(profile_override)
            if active_target.profile_id not in self._profiles:
                raise LlmConfigError(
                    f"profile_override 指向未知 profile_id: {active_target.profile_id!r}",
                    provider_id=active_target.profile_id,
                    details={
                        "role_tier": valid_tier,
                        "profile_override": profile_override,
                        "known_profiles": sorted(self._profiles.keys()),
                    },
                )
        else:
            active_target = base_target

        profile = self._profiles[active_target.profile_id]

        # 推理强度回退链：显式入参 > 路由/覆盖目标 > AgyProfileConfig.default_effort > "low"
        if effort_override is not None:
            effective_effort: EffortLevel = effort_override
        elif active_target.effort is not None:
            effective_effort = active_target.effort
        elif isinstance(profile, AgyProfileConfig):
            effective_effort = profile.default_effort
        else:
            effective_effort = "low"

        # 思考流开关回退链：显式入参 > 路由/覆盖目标 > False
        if enable_thinking_override is not None:
            effective_thinking = enable_thinking_override
        elif active_target.enable_thinking is not None:
            effective_thinking = active_target.enable_thinking
        else:
            effective_thinking = False

        resolved_target = RouteTargetDTO(
            profile_id=active_target.profile_id,
            model_override=active_target.model_override,
            effort=effective_effort,
            enable_thinking=effective_thinking,
        )
        return profile, resolved_target

    def switch_tier_target(
        self,
        role_tier: RoleTier,
        target: str | RouteTargetDTO,
        *,
        validate_env: bool = True,
    ) -> RouteTargetDTO:
        """校验并原子热切换指定角色的路由目标。

        做什么：
            1. 校验 `role_tier` 合法并将 `target` 规范化为 `RouteTargetDTO`；
            2. 校验目标 `profile_id` 存在于配置中；若注入了 `registry`，再校验其
               `provider_type` 已在注册表中注册（违者抛 `LlmConfigError`）；
            3. 当 `validate_env=True` 且目标为 `OpenAIApiProfileConfig` 且 `api_key_env` 非空时，
               校验对应环境变量在当前进程中非空（缺失抛 `ProviderAuthError`）；
            4. 全部校验通过后在锁内原子替换 `_routes[role_tier]` 并返回生效目标。

        为什么这么做（M3-R04 / M3-R05 / D-01）：
            确保热切换失败时原路由表零污染，且密钥校验仅提示环境变量名绝不泄露任何值；
            提供 `validate_env=False` 供离线测试或延迟注入密钥场景使用。

        参数：
            role_tier: 待切换的角色层级。
            target: 路由目标简写字符串或 `RouteTargetDTO` 对象。
            validate_env: 是否校验 `OpenAIApiProfileConfig` 必填密钥环境变量，默认 `True`。

        返回：
            已原子生效的 `RouteTargetDTO` 副本。
        """
        valid_tier = _validate_role_tier(role_tier)

        if isinstance(target, str):
            target_dto = parse_target_spec(target)
        elif isinstance(target, RouteTargetDTO):
            target_dto = target.model_copy()
        else:
            raise LlmConfigError(
                f"target 必须为路由简写字符串或 RouteTargetDTO，收到: {type(target).__name__}",
                details={"role_tier": valid_tier},
            )

        profile = self._profiles.get(target_dto.profile_id)
        if profile is None:
            raise LlmConfigError(
                f"无法将角色 {valid_tier} 切换至未知 profile_id: {target_dto.profile_id!r}",
                provider_id=target_dto.profile_id,
                details={
                    "role_tier": valid_tier,
                    "profile_id": target_dto.profile_id,
                    "known_profiles": sorted(self._profiles.keys()),
                },
            )

        if self._registry is not None:
            registered_types = self._registry.list_registered_types()
            if profile.provider_type not in registered_types:
                raise LlmConfigError(
                    f"无法将角色 {valid_tier} 切换至 Profile {profile.profile_id!r}："
                    f"provider_type={profile.provider_type!r} 尚未在注册表中注册（已注册: {registered_types}）",
                    provider_id=profile.profile_id,
                    details={
                        "role_tier": valid_tier,
                        "profile_id": profile.profile_id,
                        "provider_type": profile.provider_type,
                        "registered_types": registered_types,
                    },
                )

        if validate_env and isinstance(profile, OpenAIApiProfileConfig) and profile.api_key_env:
            env_value = os.environ.get(profile.api_key_env, "").strip()
            if not env_value:
                raise ProviderAuthError(
                    f"无法将角色 {valid_tier} 切换至 Profile {profile.profile_id!r}："
                    f"缺少必填 API 密钥环境变量 {profile.api_key_env!r}",
                    provider_id=profile.profile_id,
                    details={
                        "role_tier": valid_tier,
                        "profile_id": profile.profile_id,
                        "api_key_env": profile.api_key_env,
                    },
                )

        with self._lock:
            self._routes[valid_tier] = target_dto
        return target_dto.model_copy()

    def get_routing_snapshot(self) -> dict[RoleTier, RouteTargetDTO]:
        """在锁内返回当前 4 角色路由表的独立浅拷贝快照。

        做什么：
            为每个角色返回独立的 `RouteTargetDTO` 副本字典，防止外部修改污染内部状态。
        """
        with self._lock:
            return {tier: target.model_copy() for tier, target in self._routes.items()}

    def list_profiles(self) -> list[ProviderProfileConfig]:
        """按 `profile_id` 字母升序返回全部已声明的 `ProviderProfileConfig` 列表。"""
        return [self._profiles[pid] for pid in sorted(self._profiles.keys())]

    def get_profile(self, profile_id: str) -> ProviderProfileConfig:
        """按 `profile_id` 查询已声明的 Profile 配置，不存在时抛 `LlmConfigError`。"""
        if not isinstance(profile_id, str) or profile_id not in self._profiles:
            raise LlmConfigError(
                f"未知的 profile_id: {profile_id!r}",
                provider_id=str(profile_id) if isinstance(profile_id, str) else None,
                details={"known_profiles": sorted(self._profiles.keys())},
            )
        return self._profiles[profile_id]


__all__: list[str] = [
    "ModelRouter",
]

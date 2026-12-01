"""Civ5 多模型统一网关动态工厂注册表（`civ5_agent_console.llm_gateway.registry`）。

模块职责：
    1. 定义驱动构造工厂委托类型 `ProviderFactory`；
    2. 实现平级无继承树的 `ProviderRegistry` 动态工厂注册表，负责 `provider_type`
       工厂注册/注销、按 `profile_id` 懒加载并缓存实例，以及容错批量异步清理；
    3. 提供默认注册表构造器 `create_default_registry()`，遵循 `D-01` 分阶段策略：
       固定预注册 `"mock"` 延迟工厂，并对 `"agy"` / `"openai_api"` 执行按需模块探测注册。

依赖边界与关联红线（M3-R02 / M3-R03 / M3-R04 / M3-R06 / D-01）：
    - 仅允许依赖 Python 标准库及同包 `.base`、`.config`、`.errors`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`tests.*`、`openai`、`httpx`；
    - 内部严禁出现针对具体驱动类的 `isinstance(...)` 硬编码分支；
    - 遇到未注册类型、重复注册（`overwrite=False`）或构造失败立即抛 `LlmConfigError`，
      绝不静默降级至 `"mock"`；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`。
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
from collections.abc import Callable
from typing import Final

from .base import BaseLLMProvider
from .config import LlmGatewayConfig, ProviderProfileConfig
from .errors import LlmConfigError

_LOGGER = logging.getLogger(__name__)

ProviderFactory = Callable[[ProviderProfileConfig, LlmGatewayConfig], BaseLLMProvider]
"""驱动构造工厂委托：根据 Profile 与网关总配置构造 `BaseLLMProvider` 实例。"""

# 可选内置驱动模块探测清单：(provider_type, 模块全名, 驱动类名, 是否传入 gateway_config)
_OPTIONAL_BUILTIN_PROVIDERS: Final[tuple[tuple[str, str, str, bool], ...]] = (
    ("agy", "civ5_agent_console.llm_gateway.agy_provider", "AgyCliProvider", True),
    (
        "openai_api",
        "civ5_agent_console.llm_gateway.openai_api_provider",
        "OpenAICompatibleApiProvider",
        True,
    ),
)


def _normalize_provider_type(provider_type: str) -> str:
    """规范化并校验 `provider_type` 字符串，拒绝非字符串或纯空白值。"""
    if not isinstance(provider_type, str) or not provider_type.strip():
        raise LlmConfigError(f"provider_type 必须为非空字符串，收到: {provider_type!r}")
    return provider_type.strip()


class ProviderRegistry:
    """多模型统一网关平级动态 Provider 工厂注册表。

    做什么：
        维护 `provider_type -> ProviderFactory` 的动态映射与 `profile_id -> BaseLLMProvider`
        的运行期实例缓存，并提供统一容错的 `aclose_all()` 异步清理入口。

    为什么这么做（M3-R03 / M3-R04 / M3-R06）：
        让新增第三方驱动（例如未来扩展的 `"workbuddy"`）通过外部调用 `register()` 即可
        零侵入接入路由器与网关，同时在类型未注册或重复注册时快速失败并确保资源可靠回收。
    """

    def __init__(self) -> None:
        """初始化空的工厂映射表、实例缓存与构造期 Profile 快照表。"""
        self._factories: dict[str, ProviderFactory] = {}
        self._instances: dict[str, BaseLLMProvider] = {}
        self._instance_profiles: dict[str, ProviderProfileConfig] = {}

    def register(
        self,
        provider_type: str,
        factory: ProviderFactory,
        *,
        overwrite: bool = False,
    ) -> None:
        """注册指定 `provider_type` 的构造工厂函数。

        做什么：
            校验类型标识非空且工厂可调用后登记映射；若类型已存在且未允许覆写则快速失败。

        为什么这么做（M3-R04）：
            防止重复注册悄然覆盖既有后端导致不可预期的路由漂移。

        参数：
            provider_type: 后端类型唯一标识（如 `"mock"`、`"agy"`、`"workbuddy"`）。
            factory: 接收 `(profile, gateway_config)` 并返回 `BaseLLMProvider` 的可调用对象。
            overwrite: 是否允许显式覆盖同名已注册工厂，默认 `False`。
        """
        normalized = _normalize_provider_type(provider_type)
        if not callable(factory):
            raise LlmConfigError(
                f"provider_type {normalized!r} 的 factory 必须为可调用对象，收到: {type(factory).__name__}"
            )

        if normalized in self._factories and not overwrite:
            raise LlmConfigError(
                f"provider_type {normalized!r} 已注册，如需覆盖请显式传入 overwrite=True",
                details={"provider_type": normalized},
            )

        self._factories[normalized] = factory

    def unregister(self, provider_type: str) -> None:
        """注销已注册的 `provider_type` 工厂。

        做什么：
            从 `_factories` 移除指定类型的工厂条目；若该类型未注册则抛出 `LlmConfigError`。
            已缓存的活跃实例不受影响，由调用方按需通过 `aclose_all()` 统一释放。

        参数：
            provider_type: 待注销的后端类型标识。
        """
        normalized = _normalize_provider_type(provider_type)
        if normalized not in self._factories:
            raise LlmConfigError(
                f"无法注销未注册的 provider_type: {normalized!r}",
                details={
                    "provider_type": normalized,
                    "registered_types": self.list_registered_types(),
                },
            )
        del self._factories[normalized]

    def list_registered_types(self) -> list[str]:
        """返回按字母升序排列的当前已注册 `provider_type` 列表。"""
        return sorted(self._factories.keys())

    def get_or_create(
        self,
        profile: ProviderProfileConfig,
        gateway_config: LlmGatewayConfig,
    ) -> BaseLLMProvider:
        """按 `profile.profile_id` 获取已缓存或新建的 Provider 实例。

        做什么：
            1. 命中 `_instances[profile.profile_id]` 时直接复用返回；
            2. 未命中时按 `profile.provider_type` 查找已注册工厂并构造实例；
            3. 校验返回值为 `BaseLLMProvider` 子类实例后写入缓存与 Profile 快照。

        为什么这么做（M3-R04）：
            复用长连接或上下文状态，并在未知 `provider_type` 或工厂构造异常时立即抛出
            `LlmConfigError`，严禁静默降级至 `"mock"`。

        参数：
            profile: 目标后端 Profile 冻结配置对象。
            gateway_config: 当前网关总配置对象。

        返回：
            与 `profile.profile_id` 对应的 `BaseLLMProvider` 实例。
        """
        profile_id = profile.profile_id
        cached = self._instances.get(profile_id)
        if cached is not None:
            return cached

        provider_type = _normalize_provider_type(profile.provider_type)
        factory = self._factories.get(provider_type)
        if factory is None:
            registered = self.list_registered_types()
            raise LlmConfigError(
                f"未注册的 provider_type: {provider_type!r}（当前已注册: {registered}）",
                provider_id=profile_id,
                details={
                    "provider_type": provider_type,
                    "registered_types": registered,
                },
            )

        try:
            provider = factory(profile, gateway_config)
        except LlmConfigError:
            raise
        except Exception as exc:
            raise LlmConfigError(
                f"构造 provider_type={provider_type!r}（profile_id={profile_id!r}）实例失败: {exc}",
                provider_id=profile_id,
                details={
                    "provider_type": provider_type,
                    "error_type": type(exc).__name__,
                },
            ) from exc

        if not isinstance(provider, BaseLLMProvider):
            raise LlmConfigError(
                f"provider_type={provider_type!r} 的工厂返回值必须为 BaseLLMProvider 实例，"
                f"实际收到: {type(provider).__name__}",
                provider_id=profile_id,
                details={
                    "provider_type": provider_type,
                    "returned_type": type(provider).__name__,
                },
            )

        self._instances[profile_id] = provider
        self._instance_profiles[profile_id] = profile
        return provider

    async def aclose_all(self) -> None:
        """异步批量关闭全部已缓存的 Provider 实例并清空实例缓存。

        做什么：
            先快照当前缓存条目并立即清空 `_instances` 与 `_instance_profiles`，
            再依次调用每个实例的 `await provider.aclose()`。

        为什么这么做（M3-R06）：
            保证即便单个实例关闭抛错也不会阻断其余实例的资源释放，且清理结束后
            注册表不会残留半死状态的失效缓存。
        """
        snapshot = list(self._instances.items())
        self._instances.clear()
        self._instance_profiles.clear()

        for profile_id, provider in snapshot:
            try:
                await provider.aclose()
            except Exception as exc:
                _LOGGER.warning(
                    "关闭 Provider 实例 %s 失败（已跳过并继续清理其余实例）: %s",
                    profile_id,
                    exc,
                )


def _make_lazy_provider_factory(
    provider_type: str,
    module_name: str,
    class_name: str,
    *,
    pass_gateway_config: bool,
) -> ProviderFactory:
    """构造按需延迟导入指定驱动类的通用工厂函数。

    做什么：
        在真正调用 `get_or_create()` 时才导入 `module_name` 并实例化 `class_name`，
        若模块或符号尚未落地则抛出带清晰指引的 `LlmConfigError`。

    为什么这么做（D-01 / M3-R02）：
        避免在导入 `registry.py` 时提前拉入未交付驱动或重型网络 SDK，同时使分阶段交付的
        `mock_provider` / `agy_provider` / `openai_api_provider` 在落地后零改动自动生效。
    """

    def _factory(
        profile: ProviderProfileConfig,
        gateway_config: LlmGatewayConfig,
    ) -> BaseLLMProvider:
        try:
            module = importlib.import_module(module_name)
            provider_cls = getattr(module, class_name)
        except (ModuleNotFoundError, AttributeError) as exc:
            raise LlmConfigError(
                f"provider_type={provider_type!r} 对应的驱动 {module_name}.{class_name} 尚未就绪或不可导入",
                provider_id=profile.profile_id,
                details={
                    "provider_type": provider_type,
                    "module_name": module_name,
                    "class_name": class_name,
                },
            ) from exc

        if pass_gateway_config:
            return provider_cls(profile, gateway_config)
        return provider_cls(profile)

    return _factory


def create_default_registry() -> ProviderRegistry:
    """创建并预注册默认可用驱动的 `ProviderRegistry` 实例。

    做什么：
        1. 固定预注册 `"mock"`（延迟指向 `DeterministicMockProvider`）；
        2. 使用 `importlib.util.find_spec` 按需探测 `"agy"` 与 `"openai_api"` 驱动模块：
           模块存在时自动注册其延迟构造工厂，尚未交付时不报错。

    为什么这么做（D-01）：
        让 M3-S2 在 `M3-S3A` / `M3-S3B` 落地前即可独立运行与测试，并在后续子模块交付后
        无需修改 `registry.py` 即可自动激活对应默认后端。

    返回：
        已完成默认注册的 `ProviderRegistry` 实例。
    """
    registry = ProviderRegistry()
    registry.register(
        "mock",
        _make_lazy_provider_factory(
            "mock",
            "civ5_agent_console.llm_gateway.mock_provider",
            "DeterministicMockProvider",
            pass_gateway_config=False,
        ),
    )

    for provider_type, module_name, class_name, pass_gateway_config in _OPTIONAL_BUILTIN_PROVIDERS:
        if importlib.util.find_spec(module_name) is not None:
            registry.register(
                provider_type,
                _make_lazy_provider_factory(
                    provider_type,
                    module_name,
                    class_name,
                    pass_gateway_config=pass_gateway_config,
                ),
            )

    return registry


__all__: list[str] = [
    "ProviderFactory",
    "ProviderRegistry",
    "create_default_registry",
]

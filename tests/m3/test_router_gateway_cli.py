"""M3S4（`ModelRouter`、`LLMGateway` 与 `civ5-llm` CLI）离线全分支单元测试套件。

模块职责：
    在 100% 离线、零外网、零真实额度消耗的前提下，完整覆盖《M3S4工作计划.md》验收矩阵
    `A-02` ~ `A-08`：
    - `A-02`：`ModelRouter` 四角色解析、优先级回退、原子热切换、`validate_env` 开关与异常无污染；
    - `A-03`：`LLMGateway.generate()` 《03》§3.1 签名兼容、`None` 哨兵优先级回退与覆盖参数透传；
    - `A-04`：严格快速失败（`M3-R04`），底层领域异常与取消原样透传、绝不静默降级；
    - `A-05`：`safe_callback` 0-based `seq` 归一化、空 `provider_id` 补齐与回调异常隔离；
    - `A-06`：`check_health()` 并发容错探活与 `async with` / `aclose()` 生命周期管理；
    - `A-07`：`civ5-llm` CLI 四子命令（`models`/`ping`/`probe`/`smoke`）、`--json`、脱敏与退出码 `0`/`1`/`2`；
    - `A-08`：零侵入自定义外部 Provider（`CustomProfileConfig`）端到端闭环。
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, Field

from civ5_agent_console.llm_gateway import (
    ALL_ROLE_TIERS,
    AgyProfileConfig,
    BaseLLMProvider,
    CustomProfileConfig,
    DeterministicMockProvider,
    LLMGateway,
    LLMGenerateRequest,
    LlmConfigError,
    LlmGatewayConfig,
    MockProfileConfig,
    ModelRouter,
    OpenAIApiProfileConfig,
    ProviderAuthError,
    ProviderProfileConfig,
    ProviderRegistry,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StreamEventCallback,
    StructuredOutputError,
    TModel,
    create_default_gateway,
)
from civ5_agent_console.llm_gateway.cli import (
    EXIT_OK,
    EXIT_RUNTIME_ERROR,
    EXIT_USAGE_OR_CONFIG_ERROR,
    main as cli_main,
    run_cli_async,
)
from civ5_agent_console.schemas.llm import (
    LLMResponse,
    LLMResponseMeta,
    ProviderCapabilities,
    ProviderHealthDTO,
    RouteTargetDTO,
    StreamEvent,
    TokenUsageDTO,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class _AdvisorPlan(BaseModel):
    """用于结构化输出端到端测试的轻量 Pydantic v2 模型。"""

    priority: str = Field(min_length=1)
    score: int = Field(ge=0, le=100)


class _StubProvider(BaseLLMProvider):
    """可编程离线测试桩 Provider，用于精确验证门面透传、流式归一化、探活与关闭语义。"""

    def __init__(
        self,
        profile: ProviderProfileConfig,
        *,
        stream_events: Sequence[StreamEvent] = (),
        raise_on_generate: BaseException | None = None,
        health_result: ProviderHealthDTO | None = None,
        raise_on_health: BaseException | None = None,
        health_delay_sec: float = 0.0,
        text_reply: str = "stub-ok",
        structured_payload: dict[str, Any] | None = None,
    ) -> None:
        self._profile = profile
        self._stream_events = list(stream_events)
        self._raise_on_generate = raise_on_generate
        self._health_result = health_result
        self._raise_on_health = raise_on_health
        self._health_delay_sec = health_delay_sec
        self._text_reply = text_reply
        self._structured_payload = structured_payload
        self.received_requests: list[LLMGenerateRequest[Any]] = []
        self.health_calls: int = 0
        self.closed: bool = False
        self.close_count: int = 0

    @property
    def profile_id(self) -> str:
        return self._profile.profile_id

    @property
    def provider_type(self) -> str:
        return self._profile.provider_type

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_type=self.provider_type,
            supports_streaming=True,
            supports_thinking_stream=True,
            supports_conversation_resume=False,
            supports_skill_workspace=False,
            supports_mcp_passthrough=False,
        )

    async def generate(
        self,
        request: LLMGenerateRequest[TModel],
        *,
        on_stream_event: StreamEventCallback | None = None,
    ) -> LLMResponse[TModel]:
        self.received_requests.append(request)
        if self._raise_on_generate is not None:
            raise self._raise_on_generate

        for ev in self._stream_events:
            if on_stream_event is not None:
                await on_stream_event(ev)

        parsed_model = None
        structured_data = None
        text = self._text_reply
        if request.response_model is not None and self._structured_payload is not None:
            parsed_model = request.response_model.model_validate(self._structured_payload)
            structured_data = parsed_model.model_dump(mode="json")
            text = parsed_model.model_dump_json()

        backend_used = request.model_override or f"{self.provider_type}-stub"
        return LLMResponse[TModel](
            text=text,
            parsed_model=parsed_model,
            structured_data=structured_data,
            thinking_log="stub-thinking" if request.enable_thinking else "",
            conversation_id=request.conversation_id,
            backend_used=backend_used,
            latency_ms=5,
            meta=LLMResponseMeta(
                role_tier=request.role_tier,
                provider_type=self.provider_type,
                profile_id=self.profile_id,
                backend_used=backend_used,
                latency_ms=5,
                conversation_id=request.conversation_id,
                usage=TokenUsageDTO(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                used_schema_fallback=False,
            ),
        )

    async def health_check(self, timeout_sec: float = 10.0) -> ProviderHealthDTO:
        self.health_calls += 1
        if self._health_delay_sec > 0:
            await asyncio.sleep(self._health_delay_sec)
        if self._raise_on_health is not None:
            raise self._raise_on_health
        if self._health_result is not None:
            return self._health_result
        return ProviderHealthDTO(
            profile_id=self.profile_id,
            provider_type=self.provider_type,
            available=True,
            latency_ms=3,
            detail="stub healthy",
        )

    async def aclose(self) -> None:
        self.closed = True
        self.close_count += 1


def _build_rich_config(
    *,
    tier_routes: dict[str, RouteTargetDTO] | None = None,
    extra_profiles: dict[str, ProviderProfileConfig] | None = None,
) -> LlmGatewayConfig:
    """构造覆盖 agy / openai_api(有密钥+无密钥) / mock / custom 的离线测试配置。"""
    profiles: dict[str, ProviderProfileConfig] = {
        "agy:default": AgyProfileConfig(
            profile_id="agy:default",
            default_effort="medium",
        ),
        "api:deepseek": OpenAIApiProfileConfig(
            profile_id="api:deepseek",
            base_url="https://api.deepseek.com/v1",
            api_key_env="TEST_DEEPSEEK_KEY",
            model="deepseek-chat",
        ),
        "api:local": OpenAIApiProfileConfig(
            profile_id="api:local",
            base_url="http://127.0.0.1:11434/v1",
            api_key_env=None,
            model="qwen2.5:14b",
        ),
        "mock:deterministic": MockProfileConfig(
            profile_id="mock:deterministic",
            simulated_delay_ms=0,
        ),
    }
    if extra_profiles:
        profiles.update(extra_profiles)

    routes: dict[str, RouteTargetDTO] = {
        "TIER1_ADVISOR": RouteTargetDTO(profile_id="agy:default", effort=None, enable_thinking=True),
        "TIER2_CHIEF": RouteTargetDTO(profile_id="api:deepseek", effort="medium", enable_thinking=False),
        "TIER3_EXECUTOR": RouteTargetDTO(profile_id="mock:deterministic"),
        "JEV_COLDSTART": RouteTargetDTO(profile_id="api:local"),
    }
    if tier_routes:
        routes.update(tier_routes)

    return LlmGatewayConfig(
        profiles=profiles,
        tier_routes=routes,  # type: ignore[arg-type]
        workspace_root=PROJECT_ROOT / "logs" / "test_llm_workspaces",
        config_source="unit-test",
    )


def _write_cli_config_file(tmp_path: Path) -> Path:
    """在临时目录生成专供 CLI 离线测试的 JSON 配置文件。"""
    cfg_path = tmp_path / "llm_cli_test.json"
    payload = {
        "profiles": {
            "mock:deterministic": {
                "profile_id": "mock:deterministic",
                "provider_type": "mock",
                "simulated_delay_ms": 0,
            },
            "api:deepseek": {
                "profile_id": "api:deepseek",
                "provider_type": "openai_api",
                "base_url": "https://api.deepseek.com/v1",
                "api_key_env": "TEST_CLI_SECRET_KEY",
                "model": "deepseek-chat",
            },
            "api:local": {
                "profile_id": "api:local",
                "provider_type": "openai_api",
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key_env": None,
                "model": "qwen2.5:7b",
            },
            "agy:default": {
                "profile_id": "agy:default",
                "provider_type": "agy",
                "default_effort": "low",
            },
        },
        "tier_routes": {
            "TIER1_ADVISOR": {"profile_id": "mock:deterministic", "effort": "medium", "enable_thinking": True},
            "TIER2_CHIEF": {"profile_id": "mock:deterministic"},
            "TIER3_EXECUTOR": {"profile_id": "mock:deterministic"},
            "JEV_COLDSTART": {"profile_id": "mock:deterministic"},
        },
    }
    cfg_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg_path


# =============================================================================
# A-02：ModelRouter 四角色解析、优先级回退与原子热切换
# =============================================================================


def test_router_init_validation_and_queries() -> None:
    """验证 ModelRouter 构造校验、4 角色查询、Profile 排序与快照隔离。"""
    with pytest.raises(LlmConfigError):
        ModelRouter("not-a-config")  # type: ignore[arg-type]

    cfg = _build_rich_config()
    router = ModelRouter(cfg)

    profiles = router.list_profiles()
    assert [p.profile_id for p in profiles] == sorted(cfg.profiles.keys())
    assert router.get_profile("api:deepseek").provider_type == "openai_api"
    with pytest.raises(LlmConfigError):
        router.get_profile("unknown:profile")

    snap = router.get_routing_snapshot()
    assert set(snap.keys()) == set(ALL_ROLE_TIERS)
    # 修改快照字典不应影响路由器内部状态
    snap["TIER3_EXECUTOR"] = RouteTargetDTO(profile_id="agy:default")
    assert router.get_routing_snapshot()["TIER3_EXECUTOR"].profile_id == "mock:deterministic"


def test_router_resolve_priority_fallback_and_overrides() -> None:
    """验证 resolve() 的 effort/enable_thinking 回退链与 profile_override 覆盖。"""
    cfg = _build_rich_config()
    router = ModelRouter(cfg)

    # 1. TIER1_ADVISOR 指向 agy:default（路由 effort=None，Profile default_effort="medium"，路由 enable_thinking=True）
    p1, t1 = router.resolve("TIER1_ADVISOR")
    assert p1.profile_id == "agy:default"
    assert t1.effort == "medium"
    assert t1.enable_thinking is True

    # 显式覆盖 effort="low", enable_thinking=False 优先级高于路由与 Profile 默认
    _, t1_override = router.resolve(
        "TIER1_ADVISOR",
        effort_override="low",
        enable_thinking_override=False,
    )
    assert t1_override.effort == "low"
    assert t1_override.enable_thinking is False

    # 2. TIER3_EXECUTOR 指向 mock:deterministic（路由与 Profile 均无默认 effort -> 回退 "low" / False）
    p3, t3 = router.resolve("TIER3_EXECUTOR")
    assert p3.profile_id == "mock:deterministic"
    assert t3.effort == "low"
    assert t3.enable_thinking is False

    # 3. profile_override 支持带模型和 @effort 的简写
    p_ov, t_ov = router.resolve(
        "TIER3_EXECUTOR",
        profile_override="api:deepseek:deepseek-reasoner@medium",
    )
    assert p_ov.profile_id == "api:deepseek"
    assert t_ov.model_override == "deepseek-reasoner"
    assert t_ov.effort == "medium"

    # 4. 非法参数全部立即抛 LlmConfigError
    with pytest.raises(LlmConfigError):
        router.resolve("UNKNOWN_TIER")  # type: ignore[arg-type]
    with pytest.raises(LlmConfigError):
        router.resolve("TIER1_ADVISOR", profile_override="no:such")
    with pytest.raises(LlmConfigError):
        router.resolve("TIER1_ADVISOR", effort_override="high")  # type: ignore[arg-type]
    with pytest.raises(LlmConfigError):
        router.resolve("TIER1_ADVISOR", enable_thinking_override="yes")  # type: ignore[arg-type]


def test_router_switch_tier_target_atomic_and_env_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 switch_tier_target() 的原子校验、validate_env 开关与失败零污染（D-01）。"""
    monkeypatch.delenv("TEST_DEEPSEEK_KEY", raising=False)
    cfg = _build_rich_config(
        extra_profiles={
            "custom:unregistered": CustomProfileConfig(
                profile_id="custom:unregistered",
                provider_type="workbuddy",
            )
        }
    )
    registry = ProviderRegistry()
    registry.register("mock", lambda p, c: DeterministicMockProvider(p))
    registry.register("openai_api", lambda p, c: _StubProvider(p))
    registry.register("agy", lambda p, c: _StubProvider(p))

    router = ModelRouter(cfg, registry=registry)
    initial_snapshot = router.get_routing_snapshot()

    # 1. 未知 role_tier / 非法类型 / 未知 profile / 未注册 provider_type 均抛 LlmConfigError 且路由不变
    with pytest.raises(LlmConfigError):
        router.switch_tier_target("BAD_TIER", "mock:deterministic")  # type: ignore[arg-type]
    with pytest.raises(LlmConfigError):
        router.switch_tier_target("TIER3_EXECUTOR", 12345)  # type: ignore[arg-type]
    with pytest.raises(LlmConfigError):
        router.switch_tier_target("TIER3_EXECUTOR", "missing:profile")
    with pytest.raises(LlmConfigError):
        router.switch_tier_target("TIER3_EXECUTOR", "custom:unregistered")
    assert router.get_routing_snapshot() == initial_snapshot

    # 2. validate_env=True 时缺失必填 API Key 环境变量抛 ProviderAuthError 且路由不变
    with pytest.raises(ProviderAuthError) as auth_exc:
        router.switch_tier_target("TIER3_EXECUTOR", "api:deepseek")
    assert "TEST_DEEPSEEK_KEY" in auth_exc.value.message
    assert router.get_routing_snapshot() == initial_snapshot

    # 3. 本地无密钥模式（api_key_env=None）在 validate_env=True 时允许切换
    switched_local = router.switch_tier_target("TIER3_EXECUTOR", "api:local@medium")
    assert switched_local.profile_id == "api:local"
    assert switched_local.effort == "medium"
    assert router.get_routing_snapshot()["TIER3_EXECUTOR"] == switched_local

    # 4. validate_env=False 允许离线跳过 API Key 环境变量检查（支持 RouteTargetDTO）
    dto_target = RouteTargetDTO(
        profile_id="api:deepseek",
        model_override="deepseek-reasoner",
        effort="medium",
        enable_thinking=True,
    )
    switched_dto = router.switch_tier_target("TIER3_EXECUTOR", dto_target, validate_env=False)
    assert switched_dto == dto_target
    assert router.get_routing_snapshot()["TIER3_EXECUTOR"] == dto_target

    # 5. 设置环境变量后，validate_env=True 正常放行
    monkeypatch.setenv("TEST_DEEPSEEK_KEY", "sk-live-secret-for-router-test")
    switched_env = router.switch_tier_target("JEV_COLDSTART", "api:deepseek:deepseek-chat")
    assert switched_env.profile_id == "api:deepseek"
    assert switched_env.model_override == "deepseek-chat"


# =============================================================================
# A-03：LLMGateway.generate() 签名兼容与覆盖优先级
# =============================================================================


async def test_gateway_generate_signature_compatibility_and_priority() -> None:
    """验证《03》§3.1 位置/关键字调用、None 哨兵回退与高级参数透传。"""
    cfg = _build_rich_config()
    stub_agy = _StubProvider(cfg.profiles["agy:default"], structured_payload={"priority": "science", "score": 92})
    stub_api = _StubProvider(cfg.profiles["api:deepseek"])
    registry = ProviderRegistry()
    registry.register("agy", lambda p, c: stub_agy)
    registry.register("openai_api", lambda p, c: stub_api)
    registry.register("mock", lambda p, c: DeterministicMockProvider(p))

    async with LLMGateway(cfg, registry=registry) as gw:
        # 1. 完全按《03》§3.1 位置参数调用（不传 effort/enable_thinking -> 遵循路由与 Profile 默认）
        resp_pos = await gw.generate(
            "TIER1_ADVISOR",
            "分析当前科技路线",
            "你是文明5科技顾问",
            _AdvisorPlan,
            "conv-001",
        )
        assert isinstance(resp_pos.parsed_model, _AdvisorPlan)
        assert resp_pos.parsed_model.priority == "science"
        req1 = stub_agy.received_requests[-1]
        assert req1.effort == "medium"
        assert req1.enable_thinking is True
        assert req1.conversation_id == "conv-001"
        assert req1.allow_mcp_tools is False

        # 2. 显式关键字覆盖 effort="low", enable_thinking=False 与高级扩展参数
        await gw.generate(
            role_tier="TIER1_ADVISOR",
            prompt="简短回复",
            system_prompt="系统提示",
            effort="low",
            enable_thinking=False,
            allow_mcp_tools=True,
            timeout_sec=12.5,
            call_tag="CUSTOM_TAG",
            profile_override="api:deepseek:deepseek-reasoner",
        )
        req2 = stub_api.received_requests[-1]
        assert req2.effort == "low"
        assert req2.enable_thinking is False
        assert req2.allow_mcp_tools is True
        assert req2.timeout_sec == 12.5
        assert req2.call_tag == "CUSTOM_TAG"
        assert req2.model_override == "deepseek-reasoner"


# =============================================================================
# A-04：严格快速失败（M3-R04）
# =============================================================================


@pytest.mark.parametrize(
    "exc_to_raise",
    [
        ProviderAuthError("缺少密钥", provider_id="api:deepseek"),
        ProviderTimeoutError("请求超时", provider_id="api:deepseek", retryable=True),
        ProviderUnavailableError("上游 503", provider_id="api:deepseek", retryable=True),
        StructuredOutputError("JSON 校验失败", provider_id="api:deepseek"),
        asyncio.CancelledError(),
    ],
)
async def test_gateway_strict_fail_fast_no_silent_fallback(
    exc_to_raise: BaseException,
) -> None:
    """验证底层任何领域异常或 CancelledError 均原样透传，绝不降级调用 mock 或其他后端。"""
    cfg = _build_rich_config()
    failing_provider = _StubProvider(cfg.profiles["api:deepseek"], raise_on_generate=exc_to_raise)
    mock_spy = _StubProvider(cfg.profiles["mock:deterministic"])
    registry = ProviderRegistry()
    registry.register("openai_api", lambda p, c: failing_provider)
    registry.register("mock", lambda p, c: mock_spy)
    registry.register("agy", lambda p, c: _StubProvider(p))

    async with LLMGateway(cfg, registry=registry) as gw:
        with pytest.raises(type(exc_to_raise)) as raised:
            await gw.generate("TIER2_CHIEF", "hello", "sys")
        assert raised.value is exc_to_raise
        assert len(mock_spy.received_requests) == 0


# =============================================================================
# A-05：safe_callback 0-based seq 归一化与异常隔离（D-02）
# =============================================================================


async def test_gateway_safe_callback_seq_normalization_and_error_isolation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """验证 1-based/非连续 seq 归一化为 0-based、空 provider_id 补齐与回调异常隔离。"""
    cfg = _build_rich_config()
    # 模拟 Agy 风格 1-based 且混杂空 provider_id 的事件流
    raw_events = [
        StreamEvent(role_tier="TIER1_ADVISOR", seq=1, chunk_type="THINKING", content="思考1", provider_id=""),
        StreamEvent(role_tier="TIER1_ADVISOR", seq=5, chunk_type="TEXT", content="正文1", provider_id="agy:default"),
        StreamEvent(role_tier="TIER1_ADVISOR", seq=9, chunk_type="TEXT", content="正文2", provider_id=""),
    ]
    stub_agy = _StubProvider(cfg.profiles["agy:default"], stream_events=raw_events, text_reply="正文1正文2")
    registry = ProviderRegistry()
    registry.register("agy", lambda p, c: stub_agy)
    registry.register("mock", lambda p, c: DeterministicMockProvider(p))

    received: list[StreamEvent] = []

    async def _flaky_callback(event: StreamEvent) -> None:
        received.append(event)
        if event.seq == 1:
            raise RuntimeError("UI 渲染异常 sk-secretkey1234567890abcdef")

    async with LLMGateway(cfg, registry=registry) as gw:
        with caplog.at_level(logging.WARNING, logger="civ5_agent_console.llm_gateway.gateway"):
            resp1 = await gw.generate("TIER1_ADVISOR", "p1", "s1", on_stream_event=_flaky_callback)

        assert resp1.text == "正文1正文2"
        assert [ev.seq for ev in received] == [0, 1, 2]
        assert all(ev.provider_id == "agy:default" for ev in received)
        # 日志已记录 warning 且敏感密钥已脱敏
        assert any("流式回调处理事件" in rec.message for rec in caplog.records)
        assert all("sk-secretkey1234567890abcdef" not in rec.message for rec in caplog.records)

        # 第二次调用 seq 重新独立从 0 开始
        received_second: list[StreamEvent] = []

        async def _collect_second(event: StreamEvent) -> None:
            received_second.append(event)

        await gw.generate("TIER1_ADVISOR", "p2", "s2", on_stream_event=_collect_second)
        assert [ev.seq for ev in received_second] == [0, 1, 2]

        # 回调抛出 CancelledError 时不得被吞掉
        async def _cancel_callback(_event: StreamEvent) -> None:
            raise asyncio.CancelledError()

        with pytest.raises(asyncio.CancelledError):
            await gw.generate("TIER1_ADVISOR", "p3", "s3", on_stream_event=_cancel_callback)


# =============================================================================
# A-06：check_health 并发探活与 async with 生命周期
# =============================================================================


async def test_gateway_check_health_concurrent_fault_isolation_and_lifecycle() -> None:
    """验证并发探活单点容错、脱敏收敛及 async with 退出后资源清理与防重入。"""
    cfg = _build_rich_config()
    p_agy = _StubProvider(cfg.profiles["agy:default"], health_delay_sec=0.02)
    p_api = _StubProvider(
        cfg.profiles["api:deepseek"],
        raise_on_health=RuntimeError("连接失败 Bearer sk-leak9876543210abcdef"),
    )
    p_local = _StubProvider(
        cfg.profiles["api:local"],
        raise_on_health=ProviderUnavailableError("端口未监听", provider_id="api:local"),
    )
    p_mock = _StubProvider(cfg.profiles["mock:deterministic"], health_delay_sec=0.02)

    provider_map: dict[str, _StubProvider] = {
        "agy:default": p_agy,
        "api:deepseek": p_api,
        "api:local": p_local,
        "mock:deterministic": p_mock,
    }
    registry = ProviderRegistry()
    for ptype in ("agy", "openai_api", "mock"):
        registry.register(ptype, lambda p, c: provider_map[p.profile_id])

    gw = LLMGateway(cfg, registry=registry)
    async with gw:
        reports = await gw.check_health(timeout_sec=5.0)
        by_id = {r.profile_id: r for r in reports}
        assert len(reports) == 4
        assert by_id["agy:default"].available is True
        assert by_id["mock:deterministic"].available is True
        assert by_id["api:deepseek"].available is False
        assert by_id["api:deepseek"].error_code == "HEALTH_CHECK_ERROR"
        assert "sk-leak9876543210abcdef" not in by_id["api:deepseek"].detail
        assert by_id["api:local"].available is False
        assert by_id["api:local"].error_code == "PROVIDER_UNAVAILABLE"

        # 指定子集探活
        sub_reports = await gw.check_health(profile_ids=["mock:deterministic"])
        assert [r.profile_id for r in sub_reports] == ["mock:deterministic"]

        # 未知 profile 或非法 timeout 抛 LlmConfigError
        with pytest.raises(LlmConfigError):
            await gw.check_health(profile_ids=["no:such"])
        with pytest.raises(LlmConfigError):
            await gw.check_health(timeout_sec=0)
        with pytest.raises(LlmConfigError):
            await gw.check_health(timeout_sec=True)  # type: ignore[arg-type]

    # 退出 async with 后全部已实例化 Provider 均已关闭
    assert all(p.closed for p in provider_map.values())

    # 幂等二次 aclose 不报错
    await gw.aclose()

    # 关闭后调用 generate / check_health / 重入 async with 均立即抛 ProviderUnavailableError
    with pytest.raises(ProviderUnavailableError) as gen_exc:
        await gw.generate("TIER3_EXECUTOR", "hi", "sys")
    assert gen_exc.value.retryable is False

    with pytest.raises(ProviderUnavailableError):
        await gw.check_health()

    with pytest.raises(ProviderUnavailableError):
        async with gw:
            pass


# =============================================================================
# A-07：civ5-llm CLI 四子命令、--json、脱敏与退出码契约
# =============================================================================


async def test_cli_models_redacts_secret_and_supports_json_and_text(tmp_path: Path) -> None:
    """验证 `civ5-llm models` 在文本与 JSON 模式下密钥零明文泄露且正确标识状态。"""
    cfg_path = _write_cli_config_file(tmp_path)
    secret_val = "sk-cli-super-secret-value-99887766"

    # 1. JSON 模式（--json 置于子命令前）+ 已设置密钥
    out_json = io.StringIO()
    err_json = io.StringIO()
    code = await run_cli_async(
        ["--json", "--config", str(cfg_path), "models"],
        out_stream=out_json,
        err_stream=err_json,
        env={"TEST_CLI_SECRET_KEY": secret_val},
    )
    assert code == EXIT_OK
    assert err_json.getvalue() == ""
    raw_json_text = out_json.getvalue()
    assert secret_val not in raw_json_text
    data = json.loads(raw_json_text)
    assert data["ok"] is True
    assert data["command"] == "models"
    profiles_by_id = {item["profile_id"]: item for item in data["profiles"]}
    assert profiles_by_id["api:deepseek"]["api_key_env"] == "TEST_CLI_SECRET_KEY"
    assert profiles_by_id["api:deepseek"]["api_key_status"] == "SET"
    assert profiles_by_id["api:local"]["api_key_status"] == "LOCAL_NO_KEY"

    # 2. 人类可读模式 + 未设置密钥 -> UNSET
    out_txt = io.StringIO()
    err_txt = io.StringIO()
    code2 = await run_cli_async(
        ["models", "--config", str(cfg_path)],
        out_stream=out_txt,
        err_stream=err_txt,
        env={},
    )
    assert code2 == EXIT_OK
    rendered = out_txt.getvalue()
    assert "TEST_CLI_SECRET_KEY (UNSET)" in rendered
    assert "LOCAL_NO_KEY" in rendered
    assert "TIER1_ADVISOR" in rendered


async def test_cli_ping_probe_smoke_and_exit_codes(tmp_path: Path) -> None:
    """验证 ping / probe / smoke 正常路径与退出码 0/1/2 映射。"""
    cfg_path = _write_cli_config_file(tmp_path)

    # 1. ping 指定 mock -> 退出码 0
    out_ping = io.StringIO()
    err_ping = io.StringIO()
    code_ping = await run_cli_async(
        ["ping", "--config", str(cfg_path), "--profile", "mock:deterministic", "--json"],
        out_stream=out_ping,
        err_stream=err_ping,
        env={},
    )
    assert code_ping == EXIT_OK
    ping_data = json.loads(out_ping.getvalue())
    assert ping_data["ok"] is True
    assert ping_data["results"][0]["available"] is True

    # 2. ping 指定缺少密钥的 openai_api -> 探活不可用 -> 退出码 1
    out_ping_fail = io.StringIO()
    err_ping_fail = io.StringIO()
    code_ping_fail = await run_cli_async(
        ["ping", "--config", str(cfg_path), "--profile", "api:deepseek", "--json"],
        out_stream=out_ping_fail,
        err_stream=err_ping_fail,
        env={},
    )
    assert code_ping_fail == EXIT_RUNTIME_ERROR
    ping_fail_data = json.loads(out_ping_fail.getvalue())
    assert ping_fail_data["ok"] is False
    assert ping_fail_data["results"][0]["available"] is False

    # 3. probe 文本流式模式（含思考流与结构化输出）
    out_probe_txt = io.StringIO()
    err_probe_txt = io.StringIO()
    code_probe_txt = await run_cli_async(
        [
            "probe",
            "--config",
            str(cfg_path),
            "--tier",
            "TIER1_ADVISOR",
            "--enable-thinking",
            "--structured",
        ],
        out_stream=out_probe_txt,
        err_stream=err_probe_txt,
        env={},
    )
    assert code_probe_txt == EXIT_OK
    probe_txt = out_probe_txt.getvalue()
    assert "[THINKING]" in probe_txt
    assert "[TEXT]" in probe_txt
    assert "[STRUCTURED]" in probe_txt
    assert "--- Meta ---" in probe_txt

    # 4. probe JSON 结构化模式
    out_probe_json = io.StringIO()
    err_probe_json = io.StringIO()
    code_probe_json = await run_cli_async(
        [
            "probe",
            "--config",
            str(cfg_path),
            "--tier",
            "TIER2_CHIEF",
            "--structured",
            "--json",
        ],
        out_stream=out_probe_json,
        err_stream=err_probe_json,
        env={},
    )
    assert code_probe_json == EXIT_OK
    probe_json = json.loads(out_probe_json.getvalue())
    assert probe_json["ok"] is True
    assert probe_json["structured_data"]["status"] == "ok"
    assert probe_json["stream_event_count"] > 0

    # 5. smoke 默认 100% 离线自检（JSON & 文本）
    out_smoke = io.StringIO()
    err_smoke = io.StringIO()
    code_smoke = await run_cli_async(
        ["smoke", "--config", str(cfg_path), "--json"],
        out_stream=out_smoke,
        err_stream=err_smoke,
        env={},
    )
    assert code_smoke == EXIT_OK
    smoke_data = json.loads(out_smoke.getvalue())
    assert smoke_data["ok"] is True
    assert len(smoke_data["checks"]) == 5
    assert all(c["passed"] for c in smoke_data["checks"])

    # 6. 配置/参数错误统一返回退出码 2
    out_err = io.StringIO()
    err_err = io.StringIO()
    assert (
        await run_cli_async(
            ["models", "--config", str(tmp_path / "does_not_exist.json")],
            out_stream=out_err,
            err_stream=err_err,
            env={},
        )
        == EXIT_USAGE_OR_CONFIG_ERROR
    )
    assert (
        await run_cli_async(
            ["smoke", "--config", str(cfg_path), "--live-api", "mock:deterministic"],
            out_stream=out_err,
            err_stream=err_err,
            env={},
        )
        == EXIT_USAGE_OR_CONFIG_ERROR
    )
    assert (
        await run_cli_async(
            ["ping", "--config", str(cfg_path), "--timeout", "0"],
            out_stream=out_err,
            err_stream=err_err,
            env={},
        )
        == EXIT_USAGE_OR_CONFIG_ERROR
    )


def test_cli_sync_main_and_module_entrypoint(tmp_path: Path) -> None:
    """验证同步 `cli.main()` 与 `python -m civ5_agent_console.llm_gateway` 入口可用。"""
    cfg_path = _write_cli_config_file(tmp_path)
    out = io.StringIO()
    err = io.StringIO()
    code = cli_main(
        ["smoke", "--config", str(cfg_path)],
        out_stream=out,
        err_stream=err,
        env={},
    )
    assert code == EXIT_OK
    assert "总体结论: 通过" in out.getvalue()

    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "civ5_agent_console.llm_gateway",
            "smoke",
            "--config",
            str(cfg_path),
            "--json",
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True


# =============================================================================
# A-08：零侵入自定义外部 Provider 端到端闭环
# =============================================================================


async def test_custom_external_provider_end_to_end_zero_intrusion() -> None:
    """验证通过 registry.register + CustomProfileConfig 零修改接入自定义外部 Provider。"""
    custom_profile = CustomProfileConfig(
        profile_id="workbuddy:cli",
        provider_type="workbuddy",
        options={"binary": "workbuddy", "mode": "fast"},
    )
    created_instances: list[_StubProvider] = []

    def _workbuddy_factory(
        profile: ProviderProfileConfig,
        _config: LlmGatewayConfig,
    ) -> BaseLLMProvider:
        inst = _StubProvider(
            profile,
            stream_events=[
                StreamEvent(role_tier="TIER3_EXECUTOR", seq=10, chunk_type="TEXT", content="custom-", provider_id=""),
                StreamEvent(role_tier="TIER3_EXECUTOR", seq=20, chunk_type="TEXT", content="ok", provider_id=""),
            ],
            text_reply="custom-ok",
            structured_payload={"priority": "production", "score": 88},
        )
        created_instances.append(inst)
        return inst

    registry = ProviderRegistry()
    registry.register("mock", lambda p, c: DeterministicMockProvider(p))
    registry.register("workbuddy", _workbuddy_factory)

    overrides = {
        "profiles": {
            "mock:deterministic": {
                "profile_id": "mock:deterministic",
                "provider_type": "mock",
                "simulated_delay_ms": 0,
            },
            "workbuddy:cli": custom_profile.model_dump(mode="python"),
        },
        "tier_routes": {
            "TIER1_ADVISOR": {"profile_id": "mock:deterministic"},
            "TIER2_CHIEF": {"profile_id": "mock:deterministic"},
            "TIER3_EXECUTOR": {"profile_id": "mock:deterministic"},
            "JEV_COLDSTART": {"profile_id": "mock:deterministic"},
        },
    }

    async with create_default_gateway(env={}, overrides=overrides, registry=registry) as gw:
        switched = gw.switch_tier_model("TIER3_EXECUTOR", "workbuddy:cli@medium")
        assert switched.profile_id == "workbuddy:cli"
        assert switched.effort == "medium"

        events: list[StreamEvent] = []

        async def _collect(ev: StreamEvent) -> None:
            events.append(ev)

        resp = await gw.generate(
            "TIER3_EXECUTOR",
            "执行生产队列优化",
            "你是文明5执行官",
            response_model=_AdvisorPlan,
            on_stream_event=_collect,
        )
        assert isinstance(resp.parsed_model, _AdvisorPlan)
        assert resp.parsed_model.priority == "production"
        assert resp.parsed_model.score == 88
        assert [ev.seq for ev in events] == [0, 1]
        assert all(ev.provider_id == "workbuddy:cli" for ev in events)

        health_reports = await gw.check_health(profile_ids=["workbuddy:cli"])
        assert len(health_reports) == 1
        assert health_reports[0].available is True

    assert len(created_instances) == 1
    assert created_instances[0].closed is True

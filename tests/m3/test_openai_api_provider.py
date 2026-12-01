"""M3S3 赛道 B（`OpenAICompatibleApiProvider`）离线单元测试（基于 `httpx.MockTransport`）。

模块职责：
    在 100% 离线、零外网、零真实额度消耗的前提下，使用 `httpx.MockTransport` 完整验证
    `OpenAICompatibleApiProvider` 的构造与代理优先级、延迟密钥读取与本地无密钥模式、
    SSE 思考/正文拆分与 `enable_thinking` 门控、`stream_options` 400/422 降级缓存、
    结构化输出与同后端修正重试、异常映射与密钥脱敏、`health_check`、`aclose` 幂等清理
    以及 `create_default_registry()` 自动探测接入。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, Field

from civ5_agent_console.llm_gateway.base import LLMGenerateRequest
from civ5_agent_console.llm_gateway.config import (
    LlmGatewayConfig,
    MockProfileConfig,
    OpenAIApiProfileConfig,
)
from civ5_agent_console.llm_gateway.errors import (
    LlmConfigError,
    ProviderAuthError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StructuredOutputError,
)
from civ5_agent_console.llm_gateway.openai_api_provider import (
    OpenAICompatibleApiProvider,
)
from civ5_agent_console.llm_gateway.registry import create_default_registry
from civ5_agent_console.schemas.llm import StreamEvent


class _SimpleDecision(BaseModel):
    """用于结构化输出与重试测试的轻量 Pydantic v2 模型。"""

    action: str = Field(min_length=1)
    score: int = Field(ge=0, le=100)


def _build_sse_bytes(chunks: list[dict[str, Any]]) -> bytes:
    """将 OpenAI 兼容 SSE chunk 字典列表编码为标准 `data: ...\n\n` 字节流。"""
    lines: list[str] = []
    for chunk in chunks:
        lines.append(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n")
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode("utf-8")


def _make_chat_chunk(
    *,
    content: str | None = None,
    reasoning_content: str | None = None,
    reasoning: str | None = None,
    usage: dict[str, Any] | None = None,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    """构造单条 OpenAI Chat Completions 流式 chunk 字典。"""
    delta: dict[str, Any] = {}
    if content is not None:
        delta["content"] = content
    if reasoning_content is not None:
        delta["reasoning_content"] = reasoning_content
    if reasoning is not None:
        delta["reasoning"] = reasoning

    payload: dict[str, Any] = {
        "id": "chatcmpl-test-001",
        "object": "chat.completion.chunk",
        "created": 1700000000,
        "model": "gpt-test",
        "choices": [
            {
                "index": 0,
                "delta": delta,
                "finish_reason": finish_reason,
            }
        ],
    }
    if usage is not None:
        payload["usage"] = usage
    return payload


def _make_profile(**overrides: Any) -> OpenAIApiProfileConfig:
    """构造测试用 `OpenAIApiProfileConfig`，支持按需覆写字段。"""
    defaults: dict[str, Any] = {
        "profile_id": "api:test",
        "base_url": "https://mock.api.local/v1",
        "api_key_env": "TEST_CIV5_API_KEY",
        "model": "test-model",
        "timeout_sec": 15.0,
        "json_mode": "json_object",
        "max_schema_retries": 1,
    }
    defaults.update(overrides)
    return OpenAIApiProfileConfig(**defaults)


def test_init_validation_lazy_key_and_proxy_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证构造期类型校验、延迟读密钥（缺失不报错）以及三层代理优先级解析。"""
    monkeypatch.delenv("TEST_CIV5_API_KEY", raising=False)

    with pytest.raises(LlmConfigError):
        OpenAICompatibleApiProvider(MockProfileConfig(profile_id="mock:bad"))  # type: ignore[arg-type]

    gw_cfg = LlmGatewayConfig.load(
        env={},
        overrides={"default_proxy_url": "http://127.0.0.1:7897"},
    )

    p1 = OpenAICompatibleApiProvider(_make_profile(proxy_url="http://127.0.0.1:9001"), gw_cfg)
    assert p1._effective_proxy_url == "http://127.0.0.1:9001"
    assert p1.profile_id == "api:test"
    assert p1.capabilities.provider_type == "openai_api"
    assert p1.capabilities.supports_streaming is True
    assert p1.capabilities.supports_thinking_stream is True
    assert p1.capabilities.supports_conversation_resume is False

    p2 = OpenAICompatibleApiProvider(
        _make_profile(proxy_url=None),
        gw_cfg,
        default_proxy_url="http://127.0.0.1:8888",
    )
    assert p2._effective_proxy_url == "http://127.0.0.1:8888"

    p3 = OpenAICompatibleApiProvider(_make_profile(proxy_url=None), gw_cfg)
    assert p3._effective_proxy_url == "http://127.0.0.1:7897"


async def test_missing_api_key_and_local_no_key_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证调用期缺环境变量抛 ProviderAuthError，以及 `api_key_env=None` 本地无密钥模式。"""
    monkeypatch.delenv("TEST_CIV5_API_KEY", raising=False)
    provider = OpenAICompatibleApiProvider(_make_profile(api_key_env="TEST_CIV5_API_KEY"))
    req = LLMGenerateRequest(
        role_tier="TIER1_ADVISOR",
        prompt="分析局势",
        system_prompt="你是顾问",
    )
    with pytest.raises(ProviderAuthError) as exc_info:
        await provider.generate(req)
    assert "TEST_CIV5_API_KEY" in exc_info.value.message
    assert exc_info.value.retryable is False

    captured_auth: list[str] = []

    def _handler(http_req: httpx.Request) -> httpx.Response:
        captured_auth.append(http_req.headers.get("authorization", ""))
        body = _build_sse_bytes([_make_chat_chunk(content="本地模型回复", finish_reason="stop")])
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        local_provider = OpenAICompatibleApiProvider(
            _make_profile(profile_id="api:ollama", api_key_env=None, model="qwen3:8b"),
            http_client=http_client,
        )
        resp = await local_provider.generate(req)
        assert resp.text == "本地模型回复"
        assert captured_auth == ["Bearer local-no-key"]


async def test_sse_streaming_thinking_gate_and_callback_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 SSE 思考/正文拆分、`enable_thinking` 门控、usage 提取与回调异常隔离。"""
    monkeypatch.setenv("TEST_CIV5_API_KEY", "sk-test-secret-12345678")

    def _handler(http_req: httpx.Request) -> httpx.Response:
        chunks = [
            _make_chat_chunk(reasoning_content="先评估北线兵力；"),
            _make_chat_chunk(reasoning="再判断视野。"),
            _make_chat_chunk(content="建议"),
            _make_chat_chunk(content="稳步推进。", finish_reason="stop"),
            {
                "id": "chatcmpl-test-001",
                "object": "chat.completion.chunk",
                "created": 1700000000,
                "model": "test-model",
                "choices": [],
                "usage": {
                    "prompt_tokens": 25,
                    "completion_tokens": 12,
                    "total_tokens": 37,
                    "completion_tokens_details": {"reasoning_tokens": 8},
                },
            },
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)

        # 1. enable_thinking=False：thinking_log 仍累积，但回调仅收到 TEXT
        events_no_think: list[StreamEvent] = []

        async def _collect_no_think(ev: StreamEvent) -> None:
            events_no_think.append(ev)

        resp1 = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="测试思考门控",
                system_prompt="系统指令",
                enable_thinking=False,
            ),
            on_stream_event=_collect_no_think,
        )
        assert resp1.text == "建议稳步推进。"
        assert resp1.thinking_log == "先评估北线兵力；再判断视野。"
        assert [ev.chunk_type for ev in events_no_think] == ["TEXT", "TEXT"]
        assert [ev.seq for ev in events_no_think] == [0, 1]
        assert resp1.meta.usage.prompt_tokens == 25
        assert resp1.meta.usage.completion_tokens == 12
        assert resp1.meta.usage.thinking_tokens == 8
        assert resp1.meta.usage.total_tokens == 37

        # 2. enable_thinking=True 且回调抛错：隔离异常不中断流
        events_with_think: list[StreamEvent] = []

        async def _flaky_callback(ev: StreamEvent) -> None:
            events_with_think.append(ev)
            if ev.seq == 0:
                raise RuntimeError("UI 渲染回调瞬时故障")

        resp2 = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="测试思考流开启",
                system_prompt="系统指令",
                enable_thinking=True,
            ),
            on_stream_event=_flaky_callback,
        )
        assert resp2.text == "建议稳步推进。"
        assert [ev.chunk_type for ev in events_with_think] == [
            "THINKING",
            "THINKING",
            "TEXT",
            "TEXT",
        ]
        assert [ev.seq for ev in events_with_think] == [0, 1, 2, 3]


async def test_stream_options_400_fallback_and_instance_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 `stream_options` 遇 400 自动去掉重试 1 次，且二次调用直接命中降级缓存。"""
    monkeypatch.setenv("TEST_CIV5_API_KEY", "sk-test-secret-12345678")
    seen_stream_options: list[bool] = []

    def _handler(http_req: httpx.Request) -> httpx.Response:
        body_json = json.loads(http_req.content.decode("utf-8"))
        has_opt = "stream_options" in body_json
        seen_stream_options.append(has_opt)
        if has_opt:
            return httpx.Response(
                400,
                json={"error": {"message": "Unknown parameter: stream_options"}},
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chat_chunk(content="降级成功", finish_reason="stop")]),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        req = LLMGenerateRequest(role_tier="TIER2_CHIEF", prompt="执行", system_prompt="参谋")

        r1 = await provider.generate(req)
        assert r1.text == "降级成功"
        assert seen_stream_options == [True, False]

        # 第二次调用应直接不携带 stream_options
        r2 = await provider.generate(req)
        assert r2.text == "降级成功"
        assert seen_stream_options == [True, False, False]


async def test_structured_output_repair_retry_and_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证结构化输出首轮坏 JSON 触发同后端修正重试，以及重试耗尽抛脱敏 StructuredOutputError。"""
    custom_secret = "my-ultra-secret-custom-token-999"
    monkeypatch.setenv("TEST_CIV5_API_KEY", custom_secret)

    # 场景 1：第 1 轮坏 JSON，第 2 轮修正通过
    round_idx = 0
    captured_bodies: list[dict[str, Any]] = []

    def _repair_handler(http_req: httpx.Request) -> httpx.Response:
        nonlocal round_idx
        round_idx += 1
        captured_bodies.append(json.loads(http_req.content.decode("utf-8")))
        if round_idx == 1:
            content = "这不是合法 JSON"
        else:
            content = '{"action": "RECON_EAST", "score": 88}'
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chat_chunk(content=content, finish_reason="stop")]),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_repair_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(
            _make_profile(json_mode="json_schema", max_schema_retries=1),
            http_client=http_client,
        )
        resp = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER2_CHIEF",
                prompt="输出决策",
                system_prompt="输出 JSON",
                response_model=_SimpleDecision,
            )
        )
        assert resp.parsed_model == _SimpleDecision(action="RECON_EAST", score=88)
        assert resp.structured_data == {"action": "RECON_EAST", "score": 88}
        assert resp.meta.used_schema_fallback is True
        assert round_idx == 2
        assert captured_bodies[0]["response_format"]["type"] == "json_schema"
        assert len(captured_bodies[1]["messages"]) == 4

    # 场景 2：全部轮次均非法且包含运行期自定义密钥 -> 脱敏后抛 StructuredOutputError
    def _always_bad_handler(http_req: httpx.Request) -> httpx.Response:
        content = f"坏输出携带了敏感值 {custom_secret}"
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chat_chunk(content=content, finish_reason="stop")]),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_always_bad_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(
            _make_profile(max_schema_retries=1),
            http_client=http_client,
        )
        with pytest.raises(StructuredOutputError) as exc_info:
            await provider.generate(
                LLMGenerateRequest(
                    role_tier="TIER2_CHIEF",
                    prompt="输出决策",
                    system_prompt="输出 JSON",
                    response_model=_SimpleDecision,
                )
            )
        assert custom_secret not in str(exc_info.value)
        assert custom_secret not in exc_info.value.raw_preview


async def test_error_mapping_redaction_and_health_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 401/429/超时异常映射与密钥脱敏，以及 `health_check` 的 200/404/401 分支。"""
    secret = "custom-bearer-secret-xyz789"
    monkeypatch.setenv("TEST_CIV5_API_KEY", secret)
    req = LLMGenerateRequest(role_tier="TIER3_EXECUTOR", prompt="执行指令", system_prompt="执行者")

    # 401 -> ProviderAuthError（脱敏）
    def _handler_401(http_req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": f"Invalid token {secret}"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_401)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        with pytest.raises(ProviderAuthError) as auth_exc:
            await provider.generate(req)
        assert secret not in str(auth_exc.value)
        health_401 = await provider.health_check()
        assert health_401.available is False
        assert health_401.error_code == "PROVIDER_AUTH_FAILED"
        assert secret not in health_401.detail

    # 429 -> ProviderUnavailableError（快速失败，仅请求 1 次）
    calls_429 = 0

    def _handler_429(http_req: httpx.Request) -> httpx.Response:
        nonlocal calls_429
        calls_429 += 1
        return httpx.Response(429, json={"error": {"message": f"Rate limit {secret}"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_429)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        with pytest.raises(ProviderUnavailableError) as unavail_exc:
            await provider.generate(req)
        assert calls_429 == 1
        assert unavail_exc.value.retryable is True
        assert secret not in str(unavail_exc.value)

    # 超时 -> ProviderTimeoutError
    async def _handler_slow(http_req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1.0)
        return httpx.Response(200, json={"data": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_slow)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(timeout_sec=0.05), http_client=http_client)
        with pytest.raises(ProviderTimeoutError):
            await provider.generate(req)

    # health_check 200 与 404
    def _handler_models_200(http_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"object": "list", "data": [{"id": "m1"}, {"id": "m2"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_models_200)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        h_ok = await provider.health_check()
        assert h_ok.available is True
        assert "2" in h_ok.detail

    def _handler_models_404(http_req: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"message": "Not Found"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_models_404)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        h_404 = await provider.health_check()
        assert h_404.available is True
        assert "404" in h_404.detail


async def test_aclose_idempotency_and_default_registry_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 `aclose()` 幂等关闭自建连接池（不误关外部注入客户端）及默认注册表自动探测接入。"""
    monkeypatch.setenv("TEST_CIV5_API_KEY", "sk-test-secret-12345678")

    # 1. 外部注入客户端不应被 provider.aclose() 关闭
    external_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": []})))
    provider_ext = OpenAICompatibleApiProvider(_make_profile(), http_client=external_client)
    await provider_ext.health_check()
    await provider_ext.aclose()
    await provider_ext.aclose()  # 幂等
    assert external_client.is_closed is False
    await external_client.aclose()

    # 2. 自建客户端应被 aclose() 关闭且幂等
    provider_owned = OpenAICompatibleApiProvider(_make_profile())
    provider_owned._ensure_client("sk-test-secret-12345678", 5.0)
    owned_http = provider_owned._http_client
    assert owned_http is not None
    await provider_owned.aclose()
    assert owned_http.is_closed is True
    await provider_owned.aclose()  # 二次调用幂等不抛错

    # 3. create_default_registry() 零改动自动探测 "openai_api"（含完整三类后端）
    registry = create_default_registry()
    assert {"agy", "mock", "openai_api"}.issubset(set(registry.list_registered_types()))
    gw_cfg = LlmGatewayConfig.load(
        env={},
        overrides={
            "profiles": {
                "api:deepseek": {
                    "provider_type": "openai_api",
                    "base_url": "https://api.deepseek.com/v1",
                    "api_key_env": "DEEPSEEK_API_KEY",
                    "model": "deepseek-chat",
                }
            }
        },
    )
    inst = registry.get_or_create(gw_cfg.profiles["api:deepseek"], gw_cfg)
    assert isinstance(inst, OpenAICompatibleApiProvider)
    assert inst.profile_id == "api:deepseek"
    await registry.aclose_all()


async def test_vendor_headers_extra_body_model_override_and_sampling_params(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 A-06：多厂商 `default_headers`、`extra_body`、`model_override`、`temperature`/`max_tokens` 透传。"""
    monkeypatch.setenv("TEST_CIV5_API_KEY", "sk-vendor-key-0001")
    captured_headers: dict[str, str] = {}
    captured_body: dict[str, Any] = {}

    def _handler(http_req: httpx.Request) -> httpx.Response:
        captured_headers.update({k.lower(): v for k, v in http_req.headers.items()})
        captured_body.update(json.loads(http_req.content.decode("utf-8")))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chat_chunk(content="厂商透传正常", finish_reason="stop")]),
        )

    profile = _make_profile(
        profile_id="api:openrouter",
        base_url="https://openrouter.ai/api/v1",
        model="anthropic/claude-sonnet-4",
        temperature=0.35,
        max_tokens=512,
        default_headers={
            "HTTP-Referer": "https://civ5-agent.local",
            "X-Title": "Civ5AgentBridge",
        },
        extra_body={
            "provider": {"order": ["Anthropic"], "allow_fallbacks": False},
            "enable_thinking": True,
        },
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(profile, http_client=http_client)
        resp = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="评估首都科技路线",
                system_prompt="你是首席战略顾问",
                model_override="deepseek/deepseek-r1",
            )
        )

    assert resp.text == "厂商透传正常"
    assert resp.backend_used == "api:openrouter:deepseek/deepseek-r1"
    assert captured_headers.get("http-referer") == "https://civ5-agent.local"
    assert captured_headers.get("x-title") == "Civ5AgentBridge"
    assert captured_body["model"] == "deepseek/deepseek-r1"
    assert captured_body["temperature"] == pytest.approx(0.35)
    assert captured_body["max_tokens"] == 512
    assert captured_body["provider"] == {"order": ["Anthropic"], "allow_fallbacks": False}
    assert captured_body["enable_thinking"] is True


async def test_stream_options_422_fallback_and_instance_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 A-07：`stream_options` 遇 422 同样自动去掉重试 1 次并缓存实例级降级标记。"""
    monkeypatch.setenv("TEST_CIV5_API_KEY", "sk-test-422-secret")
    seen_stream_options: list[bool] = []

    def _handler(http_req: httpx.Request) -> httpx.Response:
        body_json = json.loads(http_req.content.decode("utf-8"))
        has_opt = "stream_options" in body_json
        seen_stream_options.append(has_opt)
        if has_opt:
            return httpx.Response(
                422,
                json={"error": {"message": "Unprocessable field: stream_options"}},
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chat_chunk(content="422 降级成功", finish_reason="stop")]),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        req = LLMGenerateRequest(role_tier="TIER2_CHIEF", prompt="测试422降级", system_prompt="参谋")

        r1 = await provider.generate(req)
        assert r1.text == "422 降级成功"
        assert seen_stream_options == [True, False]

        r2 = await provider.generate(req)
        assert r2.text == "422 降级成功"
        assert seen_stream_options == [True, False, False]


async def test_json_mode_none_and_json_object_and_retry_usage_accumulation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 A-08：`json_mode="none"` 与 `"json_object"` 请求体差异及重试多轮 usage/thinking 累加。"""
    monkeypatch.setenv("TEST_CIV5_API_KEY", "sk-json-mode-test")

    # 1) json_mode="none"：不传 response_format，但 system 消息仍嵌入紧凑 Schema
    captured_none: dict[str, Any] = {}

    def _none_handler(http_req: httpx.Request) -> httpx.Response:
        captured_none.update(json.loads(http_req.content.decode("utf-8")))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(
                [_make_chat_chunk(content='{"action": "BUILD_GRANARY", "score": 90}', finish_reason="stop")]
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_none_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(json_mode="none"), http_client=http_client)
        resp_none = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER2_CHIEF",
                prompt="决定建筑顺序",
                system_prompt="你是内政参谋",
                response_model=_SimpleDecision,
            )
        )
        assert resp_none.parsed_model == _SimpleDecision(action="BUILD_GRANARY", score=90)
        assert resp_none.meta.used_schema_fallback is False
        assert "response_format" not in captured_none
        assert "action" in captured_none["messages"][0]["content"]

    # 2) json_mode="json_object"：携带 response_format={"type": "json_object"}，首轮坏 JSON 触发重试并累加 usage
    call_idx = 0
    captured_obj_bodies: list[dict[str, Any]] = []

    def _obj_handler(http_req: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        captured_obj_bodies.append(json.loads(http_req.content.decode("utf-8")))
        if call_idx == 1:
            chunks = [
                _make_chat_chunk(reasoning_content="首轮思考"),
                _make_chat_chunk(content='{"action": "BAD_SCORE", "score": 999}', finish_reason="stop"),
                {
                    "id": "c1",
                    "object": "chat.completion.chunk",
                    "created": 1700000001,
                    "model": "test-model",
                    "choices": [],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                },
            ]
        else:
            chunks = [
                _make_chat_chunk(reasoning_content="修正轮思考"),
                _make_chat_chunk(content='{"action": "FIXED_SCORE", "score": 75}', finish_reason="stop"),
                {
                    "id": "c2",
                    "object": "chat.completion.chunk",
                    "created": 1700000002,
                    "model": "test-model",
                    "choices": [],
                    "usage": {"prompt_tokens": 40, "completion_tokens": 15, "total_tokens": 55},
                },
            ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_obj_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(
            _make_profile(json_mode="json_object", max_schema_retries=1),
            http_client=http_client,
        )
        resp_obj = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER2_CHIEF",
                prompt="决定建筑顺序",
                system_prompt="你是内政参谋",
                response_model=_SimpleDecision,
            )
        )
        assert resp_obj.parsed_model == _SimpleDecision(action="FIXED_SCORE", score=75)
        assert resp_obj.meta.used_schema_fallback is True
        assert captured_obj_bodies[0]["response_format"] == {"type": "json_object"}
        assert resp_obj.meta.usage.prompt_tokens == 60
        assert resp_obj.meta.usage.completion_tokens == 25
        assert resp_obj.meta.usage.total_tokens == 85
        assert "首轮思考" in resp_obj.thinking_log
        assert "修正轮思考" in resp_obj.thinking_log


async def test_error_403_500_connect_error_redaction_and_cancelled_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 A-08：403/500/网络断连异常映射与全量脱敏，以及 `asyncio.CancelledError` 原样传播。"""
    secret = "custom-runtime-secret-token-778899"
    monkeypatch.setenv("TEST_CIV5_API_KEY", secret)
    req = LLMGenerateRequest(role_tier="TIER3_EXECUTOR", prompt="执行指令", system_prompt="执行者")

    # 1) 403 -> ProviderAuthError（脱敏）
    def _handler_403(http_req: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": f"Forbidden key {secret}"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_403)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        with pytest.raises(ProviderAuthError) as exc_403:
            await provider.generate(req)
        assert exc_403.value.retryable is False
        assert exc_403.value.details.get("status_code") == 403
        assert secret not in str(exc_403.value)

    # 2) 500 -> ProviderUnavailableError（脱敏，快速失败仅 1 次请求）
    calls_500 = 0

    def _handler_500(http_req: httpx.Request) -> httpx.Response:
        nonlocal calls_500
        calls_500 += 1
        return httpx.Response(500, json={"error": {"message": f"Upstream crash with {secret}"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_500)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        with pytest.raises(ProviderUnavailableError) as exc_500:
            await provider.generate(req)
        assert calls_500 == 1
        assert exc_500.value.retryable is True
        assert exc_500.value.details.get("status_code") == 500
        assert secret not in str(exc_500.value)

    # 3) 网络断连 httpx.ConnectError -> ProviderUnavailableError（脱敏）
    def _handler_connect_err(http_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"Connection refused while using {secret}", request=http_req)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_connect_err)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        with pytest.raises(ProviderUnavailableError) as exc_conn:
            await provider.generate(req)
        assert exc_conn.value.retryable is True
        assert secret not in str(exc_conn.value)

    # 4) asyncio.CancelledError 必须原样传播（不被捕获或包装）
    started = asyncio.Event()

    async def _handler_hang(http_req: httpx.Request) -> httpx.Response:
        started.set()
        await asyncio.sleep(10.0)
        return httpx.Response(200, content=b"")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_hang)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(timeout_sec=15.0), http_client=http_client)
        task = asyncio.create_task(provider.generate(req))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_health_check_405_timeout_missing_key_403_and_5xx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 A-08：`health_check()` 覆盖缺密钥、405、超时、403 与 5xx 全分支且全量脱敏。"""
    # 1) 缺密钥 -> available=False, PROVIDER_AUTH_FAILED
    monkeypatch.delenv("TEST_CIV5_API_KEY", raising=False)
    provider_no_key = OpenAICompatibleApiProvider(_make_profile(api_key_env="TEST_CIV5_API_KEY"))
    h_missing = await provider_no_key.health_check()
    assert h_missing.available is False
    assert h_missing.error_code == "PROVIDER_AUTH_FAILED"
    assert "TEST_CIV5_API_KEY" in h_missing.detail

    secret = "custom-health-secret-556677"
    monkeypatch.setenv("TEST_CIV5_API_KEY", secret)

    # 2) 405 -> available=True（端点可达但未实现 /models）
    def _handler_405(http_req: httpx.Request) -> httpx.Response:
        return httpx.Response(405, json={"error": {"message": "Method Not Allowed"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_405)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        h_405 = await provider.health_check()
        assert h_405.available is True
        assert h_405.error_code is None
        assert "405" in h_405.detail

    # 3) 超时 -> available=False, PROVIDER_TIMEOUT
    async def _handler_slow(http_req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1.0)
        return httpx.Response(200, json={"data": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_slow)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        h_timeout = await provider.health_check(timeout_sec=0.05)
        assert h_timeout.available is False
        assert h_timeout.error_code == "PROVIDER_TIMEOUT"

    # 4) 403 -> available=False, PROVIDER_AUTH_FAILED（脱敏）
    def _handler_403(http_req: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": f"Denied {secret}"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_403)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        h_403 = await provider.health_check()
        assert h_403.available is False
        assert h_403.error_code == "PROVIDER_AUTH_FAILED"
        assert secret not in h_403.detail

    # 5) 503 -> available=False, PROVIDER_UNAVAILABLE（脱敏）
    def _handler_503(http_req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": f"Service unavailable {secret}"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_503)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        h_503 = await provider.health_check()
        assert h_503.available is False
        assert h_503.error_code == "PROVIDER_UNAVAILABLE"
        assert secret not in h_503.detail

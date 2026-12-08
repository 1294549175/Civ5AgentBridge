# -*- coding: utf-8 -*-
"""M4-P2 阶段二（OpenAI 兼容 API 多模态输入、原生工具 SSE 拼接及 JSON 信封双轨）离线单测。

覆盖范围：
    1. `OpenAIApiProfileConfig` 新增 `supports_vision` / `tool_mode` / `max_image_bytes` 配置与能力声明；
    2. Base64 与本地磁盘路径（异步读取）图像编码、单图 10 MB 上限、缺失/损坏/禁用视觉快速失败；
    3. 两轮完整 HTTP 请求捕获：第 1 轮原生 `tools` + 全景图 → SSE 乱序分片聚合多工具调用；
       第 2 轮 `assistant.tool_calls` → 逐 ID 纯文本 `tool` 回执 → 一条带 `image_id` 与说明的
       `user` 多模态消息 → 强类型终稿 Pydantic 校验；
    4. 已折叠图片保留文本摘要与 `tool_call_id` 配对、不发送多余图片块；
    5. 破损工具参数按配置至多同后端修正 1 次、修正耗尽脱敏报错，以及 `finish_reason='length'` 截断拦截；
    6. 显式 `json_envelope` 两轮往返、`auto` 精准识别端点拒绝 `tools` 后同后端回退与实例缓存、
       `stream_options` 400 不误切信封、显式 `native_function_call` 不回退；
    7. 中途 `asyncio.CancelledError` 关闭底层 HTTP 流并原样透传；
    8. 通过 `LLMGateway.generate_step()` 端到端串联路由与流式回调归一化。
"""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, Field

from civ5_agent_console.llm_gateway import (
    LLMGateway,
    LLMGenerateRequest,
    LlmConfigError,
    LlmGatewayConfig,
    ProviderRegistry,
    ProviderUnavailableError,
    StructuredOutputError,
)
from civ5_agent_console.llm_gateway.config import OpenAIApiProfileConfig
from civ5_agent_console.llm_gateway.openai_api_provider import (
    DEFAULT_MAX_IMAGE_BYTES,
    OpenAICompatibleApiProvider,
)
from civ5_agent_console.schemas.llm import (
    ImageAttachmentDTO,
    LLMMessageDTO,
    StreamEvent,
    ToolCallDTO,
    ToolSpecDTO,
)

# 最小 1x1 合法 PNG 字节（用于纯离线多模态测试）
_TINY_PNG_BYTES: bytes = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)
_TINY_PNG_B64: str = base64.b64encode(_TINY_PNG_BYTES).decode("ascii")


class _StrategicOrder(BaseModel):
    """用于终稿强校验测试的 Pydantic v2 模型。"""

    directive: str = Field(min_length=1)
    target_x: int
    target_y: int
    confidence: float = Field(ge=0.0, le=1.0)


def _sample_tools() -> tuple[ToolSpecDTO, ...]:
    """构造测试用双工具规格（含必填参数与无必填参数各一）。"""
    return (
        ToolSpecDTO(
            name="inspect_map_view",
            description="渲染指定坐标的局部六边形战术放大图",
            parameters_json_schema={
                "type": "object",
                "required": ["center_x", "center_y"],
                "properties": {
                    "center_x": {"type": "integer"},
                    "center_y": {"type": "integer"},
                    "radius": {"type": "integer", "default": 4},
                },
            },
        ),
        ToolSpecDTO(
            name="query_economy_brief",
            description="查询当前帝国经济与国库快照（无必填参数）",
            parameters_json_schema={
                "type": "object",
                "properties": {},
            },
        ),
    )


def _build_sse_bytes(chunks: list[dict[str, Any]]) -> bytes:
    """将 OpenAI 兼容 SSE chunk 字典列表编码为标准字节流。"""
    lines = [f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n" for chunk in chunks]
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode("utf-8")


def _make_chunk(
    *,
    content: str | None = None,
    reasoning_content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    finish_reason: str | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造单条 OpenAI Chat Completions 流式 chunk。"""
    delta: dict[str, Any] = {}
    if content is not None:
        delta["content"] = content
    if reasoning_content is not None:
        delta["reasoning_content"] = reasoning_content
    if tool_calls is not None:
        delta["tool_calls"] = tool_calls

    payload: dict[str, Any] = {
        "id": "chatcmpl-m4p2-test",
        "object": "chat.completion.chunk",
        "created": 1700000000,
        "model": "gpt-4o-test",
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
    """构造测试用 `OpenAIApiProfileConfig`。"""
    defaults: dict[str, Any] = {
        "profile_id": "api:vision-test",
        "base_url": "https://mock.api.local/v1",
        "api_key_env": "TEST_M4P2_API_KEY",
        "model": "vision-model-v1",
        "timeout_sec": 15.0,
        "json_mode": "json_object",
        "max_schema_retries": 1,
    }
    defaults.update(overrides)
    return OpenAIApiProfileConfig(**defaults)


def test_profile_config_defaults_and_capabilities() -> None:
    """验证 `OpenAIApiProfileConfig` 新增默认值、自定义覆写与 `capabilities` 声明。"""
    default_profile = _make_profile()
    assert default_profile.supports_vision is True
    assert default_profile.tool_mode == "auto"
    assert default_profile.max_image_bytes == DEFAULT_MAX_IMAGE_BYTES

    p_default = OpenAICompatibleApiProvider(default_profile)
    assert p_default.capabilities.supports_vision is True
    assert p_default.capabilities.supports_native_tools is True

    env_profile = _make_profile(
        supports_vision=False,
        tool_mode="json_envelope",
        max_image_bytes=2048,
    )
    p_env = OpenAICompatibleApiProvider(env_profile)
    assert p_env.capabilities.supports_vision is False
    assert p_env.capabilities.supports_native_tools is False


async def test_image_encoding_sources_and_validation_guards(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """验证 base64/本地文件编码、10 MB 上限拦截、缺失文件与 `supports_vision=False` 快速失败。"""
    monkeypatch.setenv("TEST_M4P2_API_KEY", "sk-test-img-key-001")

    # 1. supports_vision=False 携带图片 -> 立即 LlmConfigError，不发 HTTP 请求
    called = False

    def _never_called(http_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_never_called)) as http_client:
        no_vision_provider = OpenAICompatibleApiProvider(
            _make_profile(supports_vision=False),
            http_client=http_client,
        )
        with pytest.raises(LlmConfigError, match="supports_vision=False"):
            await no_vision_provider.generate(
                LLMGenerateRequest(
                    role_tier="TIER1_ADVISOR",
                    prompt="请看这张地图",
                    system_prompt="你是顾问",
                    images=(
                        ImageAttachmentDTO(
                            image_id="img_overview",
                            mime_type="image/png",
                            base64_data=_TINY_PNG_B64,
                        ),
                    ),
                )
            )
        assert called is False

    # 2. 本地文件与带 data URI 前缀的 base64 正常编码，且超过 max_image_bytes 拦截
    valid_img_path = tmp_path / "local_crop.png"
    valid_img_path.write_bytes(_TINY_PNG_BYTES)
    oversized_path = tmp_path / "huge.png"
    oversized_path.write_bytes(b"\x89PNG" + b"\x00" * 2048)

    captured_bodies: list[dict[str, Any]] = []

    def _ok_handler(http_req: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(http_req.content.decode("utf-8")))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chunk(content="看图完毕", finish_reason="stop")]),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(
            _make_profile(max_image_bytes=1024),
            http_client=http_client,
        )
        resp = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="分析两张图",
                system_prompt="顾问",
                images=(
                    ImageAttachmentDTO(
                        image_id="img_local",
                        mime_type="image/png",
                        local_path=str(valid_img_path),
                        caption="前线局部图",
                    ),
                    ImageAttachmentDTO(
                        image_id="img_b64",
                        mime_type="image/png",
                        base64_data=f"data:image/png;base64,{_TINY_PNG_B64}",
                        caption="全景图",
                    ),
                ),
            )
        )
        assert resp.text == "看图完毕"
        assert resp.meta.image_count_sent == 2
        assert resp.meta.tool_mode_used == "none"

        user_content = captured_bodies[0]["messages"][-1]["content"]
        assert isinstance(user_content, list)
        image_blocks = [blk for blk in user_content if blk["type"] == "image_url"]
        assert len(image_blocks) == 2
        expected_uri = f"data:image/png;base64,{_TINY_PNG_B64}"
        assert image_blocks[0]["image_url"]["url"] == expected_uri
        assert image_blocks[1]["image_url"]["url"] == expected_uri

        # 超限本地文件 -> LlmConfigError
        with pytest.raises(LlmConfigError, match="超过上限"):
            await provider.generate(
                LLMGenerateRequest(
                    role_tier="TIER1_ADVISOR",
                    prompt="超大图",
                    system_prompt="顾问",
                    images=(
                        ImageAttachmentDTO(
                            image_id="img_huge",
                            mime_type="image/png",
                            local_path=str(oversized_path),
                        ),
                    ),
                )
            )

        # 不存在的路径 -> LlmConfigError
        with pytest.raises(LlmConfigError, match="不存在"):
            await provider.generate(
                LLMGenerateRequest(
                    role_tier="TIER1_ADVISOR",
                    prompt="缺失图",
                    system_prompt="顾问",
                    images=(
                        ImageAttachmentDTO(
                            image_id="img_missing",
                            mime_type="image/png",
                            local_path=str(tmp_path / "does_not_exist.png"),
                        ),
                    ),
                )
            )

        # 非法 base64 -> LlmConfigError
        with pytest.raises(LlmConfigError, match="base64_data"):
            await provider.generate(
                LLMGenerateRequest(
                    role_tier="TIER1_ADVISOR",
                    prompt="坏图",
                    system_prompt="顾问",
                    images=(
                        ImageAttachmentDTO(
                            image_id="img_bad_b64",
                            mime_type="image/png",
                            base64_data="!!!not-valid-base64!!!",
                        ),
                    ),
                )
            )


async def test_two_round_native_tools_parallel_calls_tool_image_and_final_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """核心交接用例：两轮完整 HTTP 捕获（同批多工具 SSE 分片 + 工具回执带图 + 终稿校验）。"""
    monkeypatch.setenv("TEST_M4P2_API_KEY", "sk-two-round-secret-888")
    captured_requests: list[dict[str, Any]] = []
    round_no = 0

    def _handler(http_req: httpx.Request) -> httpx.Response:
        nonlocal round_no
        round_no += 1
        captured_requests.append(json.loads(http_req.content.decode("utf-8")))

        if round_no == 1:
            # 模拟交错/分片推送 2 个并行工具调用（先推 index=1 再穿插 index=0）
            chunks = [
                _make_chunk(reasoning_content="先查局部地形并核对国库。"),
                _make_chunk(
                    tool_calls=[
                        {
                            "index": 1,
                            "id": "call_econ_02",
                            "type": "function",
                            "function": {"name": "query_economy_brief", "arguments": ""},
                        }
                    ]
                ),
                _make_chunk(
                    tool_calls=[
                        {
                            "index": 0,
                            "id": "call_map_01",
                            "type": "function",
                            "function": {"name": "inspect_map_", "arguments": '{"center_x":'},
                        }
                    ]
                ),
                _make_chunk(
                    tool_calls=[
                        {
                            "index": 0,
                            "function": {"name": "view", "arguments": ' 12, "center_y": 7, "radius": 3}'},
                        }
                    ]
                ),
                _make_chunk(finish_reason="tool_calls"),
                {
                    "id": "chatcmpl-m4p2-test",
                    "object": "chat.completion.chunk",
                    "created": 1700000000,
                    "model": "vision-model-v1",
                    "choices": [],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 35, "total_tokens": 155},
                },
            ]
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_build_sse_bytes(chunks),
            )

        # 第 2 轮：模型看完局部图后交付强类型终稿
        final_json = json.dumps(
            {
                "directive": "远程弓手先集火东侧丘陵，近战矛兵推进占领隘口",
                "target_x": 12,
                "target_y": 7,
                "confidence": 0.92,
            },
            ensure_ascii=False,
        )
        chunks = [
            _make_chunk(reasoning_content="局部图确认东侧有河流掩护。"),
            _make_chunk(content=final_json, finish_reason="stop"),
            {
                "id": "chatcmpl-m4p2-test",
                "object": "chat.completion.chunk",
                "created": 1700000000,
                "model": "vision-model-v1",
                "choices": [],
                "usage": {"prompt_tokens": 260, "completion_tokens": 48, "total_tokens": 308},
            },
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    tools = _sample_tools()
    overview_img = ImageAttachmentDTO(
        image_id="img_turn10_overview",
        mime_type="image/png",
        base64_data=_TINY_PNG_B64,
        caption="第10回合全景态势图",
    )
    local_img = ImageAttachmentDTO(
        image_id="img_crop_12_7",
        mime_type="image/png",
        base64_data=_TINY_PNG_B64,
        caption="坐标(12,7)局部放大图",
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)

        # 第 1 轮请求
        msg_turn1 = [
            LLMMessageDTO(
                role="user",
                content="请分析当前局势并制定本回合战略。",
                images=[overview_img],
            )
        ]
        events_r1: list[StreamEvent] = []

        async def _collect(ev: StreamEvent) -> None:
            events_r1.append(ev)

        resp1 = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="",
                system_prompt="你是首席战略顾问",
                response_model=_StrategicOrder,
                enable_thinking=True,
                messages=tuple(msg_turn1),
                tools=tools,
            ),
            on_stream_event=_collect,
        )

        # 校验第 1 轮返回：TOOL_CALLS、按 index 排序的 2 条工具调用、跳过终稿校验
        assert resp1.stop_reason == "TOOL_CALLS"
        assert resp1.parsed_model is None
        assert resp1.structured_data is None
        assert resp1.meta.tool_mode_used == "native_function_call"
        assert resp1.meta.image_count_sent == 1
        assert resp1.meta.usage.total_tokens == 155
        assert [ev.chunk_type for ev in events_r1] == ["THINKING"]
        assert len(resp1.tool_calls) == 2
        assert resp1.tool_calls[0].call_id == "call_map_01"
        assert resp1.tool_calls[0].tool_name == "inspect_map_view"
        assert resp1.tool_calls[0].arguments == {"center_x": 12, "center_y": 7, "radius": 3}
        assert resp1.tool_calls[1].call_id == "call_econ_02"
        assert resp1.tool_calls[1].tool_name == "query_economy_brief"
        assert resp1.tool_calls[1].arguments == {}

        # 校验第 1 轮实际发出的 HTTP 请求体
        req1_body = captured_requests[0]
        assert len(req1_body["tools"]) == 2
        assert req1_body["tools"][0]["function"]["name"] == "inspect_map_view"
        assert req1_body["messages"][1]["role"] == "user"
        assert any(blk["type"] == "image_url" for blk in req1_body["messages"][1]["content"])

        # 第 2 轮请求：追加 assistant.tool_calls 与 2 条同批 tool 回执（其中 1 条含局部图）
        msg_turn2 = [
            *msg_turn1,
            LLMMessageDTO(
                role="assistant",
                content="",
                tool_calls=resp1.tool_calls,
            ),
            LLMMessageDTO(
                role="tool",
                tool_call_id="call_map_01",
                tool_name="inspect_map_view",
                content="已渲染坐标(12,7)局部放大图，东侧存在河流与丘陵。",
                images=[local_img],
            ),
            LLMMessageDTO(
                role="tool",
                tool_call_id="call_econ_02",
                tool_name="query_economy_brief",
                content='{"gold": 215, "gold_per_turn": 14}',
            ),
        ]
        resp2 = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="",
                system_prompt="你是首席战略顾问",
                response_model=_StrategicOrder,
                messages=tuple(msg_turn2),
                tools=tools,
            )
        )

        # 校验第 2 轮返回：END_TURN 与强类型 parsed_model
        assert resp2.stop_reason == "END_TURN"
        assert resp2.tool_calls == []
        assert resp2.parsed_model == _StrategicOrder(
            directive="远程弓手先集火东侧丘陵，近战矛兵推进占领隘口",
            target_x=12,
            target_y=7,
            confidence=0.92,
        )
        assert resp2.meta.tool_mode_used == "native_function_call"
        assert resp2.meta.image_count_sent == 2

        # 严格检查第 2 轮实际 HTTP 消息序列顺序：
        # system -> user(全景图) -> assistant(tool_calls) -> tool(call_map_01) -> tool(call_econ_02) -> user(局部图)
        req2_msgs = captured_requests[1]["messages"]
        assert [m["role"] for m in req2_msgs] == [
            "system",
            "user",
            "assistant",
            "tool",
            "tool",
            "user",
        ]
        assert len(req2_msgs[2]["tool_calls"]) == 2
        assert req2_msgs[2]["tool_calls"][0]["id"] == "call_map_01"
        assert req2_msgs[2]["tool_calls"][1]["id"] == "call_econ_02"
        assert req2_msgs[3] == {
            "role": "tool",
            "tool_call_id": "call_map_01",
            "content": "已渲染坐标(12,7)局部放大图，东侧存在河流与丘陵。",
        }
        assert req2_msgs[4] == {
            "role": "tool",
            "tool_call_id": "call_econ_02",
            "content": '{"gold": 215, "gold_per_turn": 14}',
        }
        # 紧随工具回执之后的 user 多模态消息携带 image_id、tool_call_id 与 image_url
        followup_user_blocks = req2_msgs[5]["content"]
        assert isinstance(followup_user_blocks, list)
        text_block = followup_user_blocks[0]["text"]
        assert "img_crop_12_7" in text_block
        assert "call_map_01" in text_block
        assert "坐标(12,7)局部放大图" in text_block
        img_blocks = [b for b in followup_user_blocks if b["type"] == "image_url"]
        assert len(img_blocks) == 1
        assert img_blocks[0]["image_url"]["url"] == f"data:image/png;base64,{_TINY_PNG_B64}"


async def test_folded_images_preserve_summary_and_tool_pairing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证已折叠图片的历史轮次仅保留文本摘要与 `tool_call_id` 配对，不插入多余图片消息。"""
    monkeypatch.setenv("TEST_M4P2_API_KEY", "sk-folded-test-key")
    captured_body: dict[str, Any] = {}

    def _handler(http_req: httpx.Request) -> httpx.Response:
        captured_body.update(json.loads(http_req.content.decode("utf-8")))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chunk(content="已基于折叠摘要继续决策", finish_reason="stop")]),
        )

    messages = (
        LLMMessageDTO(role="user", content="请结合之前已折叠的视觉摘要给出建议。"),
        LLMMessageDTO(
            role="assistant",
            content="",
            tool_calls=[
                ToolCallDTO(
                    call_id="call_old_01",
                    tool_name="inspect_map_view",
                    arguments={"center_x": 5, "center_y": 5},
                )
            ],
        ),
        LLMMessageDTO(
            role="tool",
            tool_call_id="call_old_01",
            tool_name="inspect_map_view",
            content="[图像 img_old_crop 已移出滑动窗口；摘要：西南方向森林无敌军]",
            images=[],
        ),
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        resp = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="",
                system_prompt="战略顾问",
                messages=messages,
                tools=_sample_tools(),
            )
        )

    assert resp.stop_reason == "END_TURN"
    assert resp.meta.image_count_sent == 0
    sent_msgs = captured_body["messages"]
    assert [m["role"] for m in sent_msgs] == ["system", "user", "assistant", "tool"]
    assert sent_msgs[2]["tool_calls"][0]["id"] == "call_old_01"
    assert sent_msgs[3]["tool_call_id"] == "call_old_01"
    assert "img_old_crop" in sent_msgs[3]["content"]


async def test_broken_and_truncated_native_tool_calls_repair_and_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证原生工具参数破损至多修正 1 次、修正耗尽脱敏报错，以及 `finish_reason='length'` 截断拦截。"""
    secret = "custom-native-secret-xyz777"
    monkeypatch.setenv("TEST_M4P2_API_KEY", secret)

    # 场景 1：首轮参数 JSON 破损，修正 1 次后恢复合法工具调用
    attempt = 0

    def _repair_once_handler(http_req: httpx.Request) -> httpx.Response:
        nonlocal attempt
        attempt += 1
        if attempt == 1:
            chunks = [
                _make_chunk(
                    tool_calls=[
                        {
                            "index": 0,
                            "id": "call_broken_1",
                            "type": "function",
                            "function": {"name": "inspect_map_view", "arguments": '{"center_x": 12,'},
                        }
                    ],
                    finish_reason="tool_calls",
                )
            ]
        else:
            chunks = [
                _make_chunk(
                    tool_calls=[
                        {
                            "index": 0,
                            "id": "call_fixed_1",
                            "type": "function",
                            "function": {
                                "name": "inspect_map_view",
                                "arguments": '{"center_x": 12, "center_y": 8}',
                            },
                        }
                    ],
                    finish_reason="tool_calls",
                )
            ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_repair_once_handler)) as http_client:
        # 即便 max_schema_retries=3，破损工具参数也按规范最多修正 1 次
        provider = OpenAICompatibleApiProvider(
            _make_profile(max_schema_retries=3),
            http_client=http_client,
        )
        resp = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="查看坐标(12,8)",
                system_prompt="顾问",
                tools=_sample_tools(),
            )
        )
        assert attempt == 2
        assert resp.stop_reason == "TOOL_CALLS"
        assert resp.meta.used_schema_fallback is True
        assert resp.tool_calls[0].arguments == {"center_x": 12, "center_y": 8}

    # 场景 2：连续破损且包含密钥 -> 最多请求 2 次（初轮 + 1 次修正），抛脱敏 StructuredOutputError
    always_broken_calls = 0

    def _always_broken_handler(http_req: httpx.Request) -> httpx.Response:
        nonlocal always_broken_calls
        always_broken_calls += 1
        chunks = [
            _make_chunk(
                tool_calls=[
                    {
                        "index": 0,
                        "id": "call_bad",
                        "type": "function",
                        "function": {
                            "name": "inspect_map_view",
                            "arguments": f'{{"bad_secret": "{secret}"',
                        },
                    }
                ],
                finish_reason="tool_calls",
            )
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_always_broken_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(
            _make_profile(max_schema_retries=3),
            http_client=http_client,
        )
        with pytest.raises(StructuredOutputError) as exc_info:
            await provider.generate(
                LLMGenerateRequest(
                    role_tier="TIER1_ADVISOR",
                    prompt="查看坐标",
                    system_prompt="顾问",
                    tools=_sample_tools(),
                )
            )
        assert always_broken_calls == 2
        assert secret not in str(exc_info.value)
        assert secret not in exc_info.value.raw_preview

    # 场景 3：finish_reason='length' 截断的工具调用，即使 JSON 碰巧闭合也不得作为可执行结果返回
    def _truncated_handler(http_req: httpx.Request) -> httpx.Response:
        chunks = [
            _make_chunk(
                tool_calls=[
                    {
                        "index": 0,
                        "id": "call_trunc",
                        "type": "function",
                        "function": {
                            "name": "inspect_map_view",
                            "arguments": '{"center_x": 12, "center_y": 8}',
                        },
                    }
                ],
                finish_reason="length",
            )
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_truncated_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(
            _make_profile(max_schema_retries=0),
            http_client=http_client,
        )
        with pytest.raises(StructuredOutputError, match="length"):
            await provider.generate(
                LLMGenerateRequest(
                    role_tier="TIER1_ADVISOR",
                    prompt="查看坐标",
                    system_prompt="顾问",
                    tools=_sample_tools(),
                )
            )


async def test_explicit_json_envelope_two_round_and_repair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证显式 `json_envelope` 轨道的两轮往返（含图片发送、历史配对、信封修正与终稿校验）。"""
    monkeypatch.setenv("TEST_M4P2_API_KEY", "sk-envelope-secret")
    captured_bodies: list[dict[str, Any]] = []
    call_idx = 0

    def _handler(http_req: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        captured_bodies.append(json.loads(http_req.content.decode("utf-8")))

        if call_idx == 1:
            # 故意首轮返回非法截断信封，触发同后端修正重试
            content = '{"step_action": "CALL_TOOLS", "tool_calls": ['
        elif call_idx == 2:
            content = json.dumps(
                {
                    "step_action": "CALL_TOOLS",
                    "reasoning_brief": "先放大前线坐标",
                    "tool_calls": [
                        {
                            "call_id": "env_map_1",
                            "tool_name": "inspect_map_view",
                            "arguments": {"center_x": 9, "center_y": 4},
                        }
                    ],
                },
                ensure_ascii=False,
            )
        else:
            content = json.dumps(
                {
                    "step_action": "FINAL_ANSWER",
                    "reasoning_brief": "已看完局部图，交付终稿",
                    "final_answer": {
                        "directive": "固守河流高地",
                        "target_x": 9,
                        "target_y": 4,
                        "confidence": 0.85,
                    },
                },
                ensure_ascii=False,
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chunk(content=content, finish_reason="stop")]),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(
            _make_profile(tool_mode="json_envelope", json_mode="json_schema", max_schema_retries=1),
            http_client=http_client,
        )

        # 第 1 轮：坏信封 -> 修正重试 -> CALL_TOOLS
        r1 = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="分析北线防线",
                system_prompt="你是顾问",
                response_model=_StrategicOrder,
                tools=_sample_tools(),
                images=(
                    ImageAttachmentDTO(
                        image_id="img_env_1",
                        mime_type="image/png",
                        base64_data=_TINY_PNG_B64,
                        caption="北线图",
                    ),
                ),
            )
        )
        assert r1.stop_reason == "TOOL_CALLS"
        assert r1.meta.tool_mode_used == "json_envelope"
        assert r1.meta.used_schema_fallback is True
        assert r1.meta.image_count_sent == 1
        assert r1.tool_calls[0].call_id == "env_map_1"
        assert "tools" not in captured_bodies[0]
        assert captured_bodies[0]["response_format"]["type"] == "json_schema"
        assert captured_bodies[0]["response_format"]["json_schema"]["name"] == "StepDecisionEnvelope"

        # 第 2 轮：带历史 tool 回执与新图 -> FINAL_ANSWER
        r2 = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="",
                system_prompt="你是顾问",
                response_model=_StrategicOrder,
                tools=_sample_tools(),
                messages=(
                    LLMMessageDTO(role="user", content="分析北线防线"),
                    LLMMessageDTO(role="assistant", content="", tool_calls=r1.tool_calls),
                    LLMMessageDTO(
                        role="tool",
                        tool_call_id="env_map_1",
                        tool_name="inspect_map_view",
                        content="坐标(9,4)为河流高地",
                        images=[
                            ImageAttachmentDTO(
                                image_id="img_env_crop",
                                mime_type="image/png",
                                base64_data=_TINY_PNG_B64,
                                caption="河流高地放大图",
                            )
                        ],
                    ),
                ),
            )
        )
        assert r2.stop_reason == "END_TURN"
        assert r2.meta.tool_mode_used == "json_envelope"
        assert r2.meta.image_count_sent == 1
        assert r2.parsed_model == _StrategicOrder(
            directive="固守河流高地",
            target_x=9,
            target_y=4,
            confidence=0.85,
        )
        # 确认未向端点发送 role="tool"，且文本中保留 tool_call_id 配对，附带 image_url
        r2_msgs = captured_bodies[2]["messages"]
        assert [m["role"] for m in r2_msgs] == ["system", "user"]
        user_blocks = r2_msgs[1]["content"]
        assert "env_map_1" in user_blocks[0]["text"]
        assert any(b["type"] == "image_url" for b in user_blocks)


async def test_auto_fallback_on_tools_unsupported_and_mode_boundaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 `auto` 精准识别端点拒绝 `tools` 后切同后端信封与缓存、`stream_options` 不误切、显式原生不回退。"""
    monkeypatch.setenv("TEST_M4P2_API_KEY", "sk-auto-fallback-key")

    # 1. auto 模式：端点返回 400 明确提示不支持 tools -> 自动切换同一后端信封并缓存
    seen_has_tools: list[bool] = []

    def _no_tools_endpoint(http_req: httpx.Request) -> httpx.Response:
        body = json.loads(http_req.content.decode("utf-8"))
        has_tools = "tools" in body
        seen_has_tools.append(has_tools)
        if has_tools:
            return httpx.Response(
                400,
                json={"error": {"message": "This model does not support tools / function calling"}},
            )
        content = json.dumps(
            {
                "step_action": "CALL_TOOLS",
                "reasoning_brief": "走信封调用经济查询",
                "tool_calls": [{"tool_name": "query_economy_brief", "arguments": {}}],
            },
            ensure_ascii=False,
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chunk(content=content, finish_reason="stop")]),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_no_tools_endpoint)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(tool_mode="auto"), http_client=http_client)
        req = LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="查经济",
            system_prompt="参谋",
            tools=_sample_tools(),
        )
        resp1 = await provider.generate(req)
        assert resp1.stop_reason == "TOOL_CALLS"
        assert resp1.meta.tool_mode_used == "json_envelope"
        assert resp1.tool_calls[0].tool_name == "query_economy_brief"
        assert seen_has_tools == [True, False]

        # 二次调用命中实例缓存，直接走信封不再探测原生 tools
        resp2 = await provider.generate(req)
        assert resp2.meta.tool_mode_used == "json_envelope"
        assert seen_has_tools == [True, False, False]

    # 2. auto 模式：端点仅不支持 stream_options -> 仅去掉 stream_options，保留原生 tools 轨道
    seen_flags: list[tuple[bool, bool]] = []

    def _no_stream_options_endpoint(http_req: httpx.Request) -> httpx.Response:
        body = json.loads(http_req.content.decode("utf-8"))
        has_so = "stream_options" in body
        has_tools = "tools" in body
        seen_flags.append((has_so, has_tools))
        if has_so:
            return httpx.Response(
                400,
                json={"error": {"message": "Unknown parameter: stream_options"}},
            )
        chunks = [
            _make_chunk(
                tool_calls=[
                    {
                        "index": 0,
                        "id": "call_native_ok",
                        "type": "function",
                        "function": {"name": "query_economy_brief", "arguments": "{}"},
                    }
                ],
                finish_reason="tool_calls",
            )
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_no_stream_options_endpoint)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(tool_mode="auto"), http_client=http_client)
        resp = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER2_CHIEF",
                prompt="查经济",
                system_prompt="参谋",
                tools=_sample_tools(),
            )
        )
        assert resp.meta.tool_mode_used == "native_function_call"
        assert seen_flags == [(True, True), (False, True)]

    # 3. 显式 native_function_call：遇端点拒绝 tools 直接快速失败，不回退信封
    explicit_calls = 0

    def _reject_tools_always(http_req: httpx.Request) -> httpx.Response:
        nonlocal explicit_calls
        explicit_calls += 1
        return httpx.Response(
            400,
            json={"error": {"message": "Unsupported parameter: tools"}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_reject_tools_always)) as http_client:
        provider = OpenAICompatibleApiProvider(
            _make_profile(tool_mode="native_function_call"),
            http_client=http_client,
        )
        with pytest.raises(ProviderUnavailableError):
            await provider.generate(
                LLMGenerateRequest(
                    role_tier="TIER2_CHIEF",
                    prompt="查经济",
                    system_prompt="参谋",
                    tools=_sample_tools(),
                )
            )
        assert explicit_calls == 1


async def test_auto_mode_does_not_fallback_on_tool_schema_validation_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """阶段 5 整改项 3：工具参数 JSON Schema 校验 400 不触发信封回退，也不污染后续合法 auto 请求。"""
    monkeypatch.setenv("TEST_M4P2_API_KEY", "sk-auto-schema-err-key")
    captured_bodies: list[dict[str, Any]] = []
    fail_with_schema_error = True

    def _handler(http_req: httpx.Request) -> httpx.Response:
        body = json.loads(http_req.content.decode("utf-8"))
        captured_bodies.append(body)
        if fail_with_schema_error:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "message": "Invalid parameter: 'tools[0].function.parameters' is not a valid JSON schema",
                        "type": "invalid_request_error",
                        "param": "tools[0].function.parameters",
                    }
                },
            )
        chunks = [
            _make_chunk(
                tool_calls=[
                    {
                        "index": 0,
                        "id": "call_after_schema_err",
                        "type": "function",
                        "function": {"name": "query_economy_brief", "arguments": "{}"},
                    }
                ],
                finish_reason="tool_calls",
            )
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(tool_mode="auto"), http_client=http_client)
        req = LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="查经济",
            system_prompt="参谋",
            tools=_sample_tools(),
        )

        # 1) 遭遇 tools[0].function.parameters 校验错误 -> 标准错误向上传播，且绝不发出信封请求
        with pytest.raises(ProviderUnavailableError, match="not a valid JSON schema"):
            await provider.generate(req)

        assert len(captured_bodies) >= 1
        for body in captured_bodies:
            assert "tools" in body
            resp_fmt = body.get("response_format") or {}
            assert resp_fmt.get("json_schema", {}).get("name") != "StepDecisionEnvelope"
        assert provider._supports_native_tools is True

        # 2) 同实例下一笔合法 auto 请求依然发送原生 tools（未被错误缓存为不支持工具）
        fail_with_schema_error = False
        before_ok_count = len(captured_bodies)
        resp_ok = await provider.generate(req)
        assert resp_ok.stop_reason == "TOOL_CALLS"
        assert resp_ok.meta.tool_mode_used == "native_function_call"
        assert resp_ok.tool_calls[0].call_id == "call_after_schema_err"
        assert "tools" in captured_bodies[before_ok_count]

    # 3) 明确返回 "This endpoint does not support tools" 依然触发同端点回退并缓存
    fallback_has_tools: list[bool] = []

    def _unsupported_endpoint(http_req: httpx.Request) -> httpx.Response:
        body = json.loads(http_req.content.decode("utf-8"))
        has_tools = "tools" in body
        fallback_has_tools.append(has_tools)
        if has_tools:
            return httpx.Response(
                400,
                json={"error": {"message": "This endpoint does not support tools"}},
            )
        content = json.dumps(
            {
                "step_action": "CALL_TOOLS",
                "reasoning_brief": "端点明确不支持工具，回退信封",
                "tool_calls": [{"tool_name": "query_economy_brief", "arguments": {}}],
            },
            ensure_ascii=False,
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chunk(content=content, finish_reason="stop")]),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_unsupported_endpoint)) as http_client:
        provider2 = OpenAICompatibleApiProvider(_make_profile(tool_mode="auto"), http_client=http_client)
        req2 = LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="查经济",
            system_prompt="参谋",
            tools=_sample_tools(),
        )
        r1 = await provider2.generate(req2)
        r2 = await provider2.generate(req2)
        assert r1.meta.tool_mode_used == "json_envelope"
        assert r2.meta.tool_mode_used == "json_envelope"
        assert fallback_has_tools == [True, False, False]


async def test_auto_mode_does_not_fallback_on_tool_choice_unsupported_value_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """阶段 5 整改项 3（补测）：参数值错误（如 tool_choice='required'）在首发与去 stream_options 重试均不切信封。"""
    monkeypatch.setenv("TEST_M4P2_API_KEY", "sk-auto-val-err-key")
    err_payload = {
        "error": {
            "message": "Unsupported value: 'required' is not supported for parameter 'tool_choice'.",
            "type": "invalid_request_error",
            "param": "tool_choice",
        }
    }

    def _ok_native_response() -> httpx.Response:
        chunks = [
            _make_chunk(
                tool_calls=[
                    {
                        "index": 0,
                        "id": "call_after_val_err",
                        "type": "function",
                        "function": {"name": "query_economy_brief", "arguments": "{}"},
                    }
                ],
                finish_reason="tool_calls",
            )
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    # 1) 首发判定（无 stream_options 或首次直接返回参数值错误）
    bodies_first: list[dict[str, Any]] = []
    fail_first = True

    def _first_attempt_handler(http_req: httpx.Request) -> httpx.Response:
        body = json.loads(http_req.content.decode("utf-8"))
        bodies_first.append(body)
        if fail_first:
            return httpx.Response(400, json=err_payload)
        return _ok_native_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(_first_attempt_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(tool_mode="auto"), http_client=http_client)
        # 模拟已完成 stream_options 降级，直接验证首发判定分支
        provider._supports_stream_options = False
        req = LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="查经济",
            system_prompt="参谋",
            tools=_sample_tools(),
        )
        with pytest.raises(ProviderUnavailableError, match="Unsupported value"):
            await provider.generate(req)

        assert len(bodies_first) == 1
        assert "tools" in bodies_first[0]
        assert provider._supports_native_tools is True

        fail_first = False
        resp_ok = await provider.generate(req)
        assert resp_ok.stop_reason == "TOOL_CALLS"
        assert resp_ok.meta.tool_mode_used == "native_function_call"
        assert "tools" in bodies_first[1]
        assert all(
            (b.get("response_format") or {}).get("json_schema", {}).get("name") != "StepDecisionEnvelope"
            for b in bodies_first
        )

    # 2) 移除 stream_options 后重试判定（首包因 stream_options 报 400，去 stream_options 后返回 tool_choice 值错误）
    bodies_retry: list[dict[str, Any]] = []
    fail_retry = True

    def _retry_attempt_handler(http_req: httpx.Request) -> httpx.Response:
        body = json.loads(http_req.content.decode("utf-8"))
        bodies_retry.append(body)
        if "stream_options" in body:
            return httpx.Response(400, json={"error": {"message": "Unknown parameter: stream_options"}})
        if fail_retry:
            return httpx.Response(400, json=err_payload)
        return _ok_native_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(_retry_attempt_handler)) as http_client:
        provider2 = OpenAICompatibleApiProvider(_make_profile(tool_mode="auto"), http_client=http_client)
        req2 = LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="查经济",
            system_prompt="参谋",
            tools=_sample_tools(),
        )
        with pytest.raises(ProviderUnavailableError, match="Unsupported value"):
            await provider2.generate(req2)

        # 首包(带 stream_options + tools) + 重试(去 stream_options + tools)，绝无信封请求
        assert len(bodies_retry) == 2
        assert "stream_options" in bodies_retry[0] and "tools" in bodies_retry[0]
        assert "stream_options" not in bodies_retry[1] and "tools" in bodies_retry[1]
        assert provider2._supports_native_tools is True

        # 同实例下一笔合法 auto 请求仍发送原生 tools
        fail_retry = False
        resp_ok2 = await provider2.generate(req2)
        assert resp_ok2.stop_reason == "TOOL_CALLS"
        assert resp_ok2.meta.tool_mode_used == "native_function_call"
        assert len(bodies_retry) == 3
        assert "tools" in bodies_retry[2]
        assert all(
            (b.get("response_format") or {}).get("json_schema", {}).get("name") != "StepDecisionEnvelope"
            for b in bodies_retry
        )


@pytest.mark.parametrize(
    "combo_message",
    [
        "Tools are not allowed when response_format is set to json_schema",
        "Tools are not supported in JSON mode.",
        "Tool calling is not supported in streaming mode.",
    ],
)
async def test_auto_mode_does_not_cache_tool_combination_restriction_as_unsupported(
    monkeypatch: pytest.MonkeyPatch,
    combo_message: str,
) -> None:
    """阶段 5 第二轮复查 P2：请求组合限制（如 tools 与 json_schema 互斥）不切信封也不污染全局工具能力缓存。"""
    monkeypatch.setenv("TEST_M4P2_API_KEY", "sk-auto-combo-err-key")
    combo_err_payload = {
        "error": {
            "message": combo_message,
            "type": "invalid_request_error",
            "param": "tools",
        }
    }

    def _ok_native_response(call_id: str) -> httpx.Response:
        chunks = [
            _make_chunk(
                tool_calls=[
                    {
                        "index": 0,
                        "id": call_id,
                        "type": "function",
                        "function": {"name": "query_economy_brief", "arguments": "{}"},
                    }
                ],
                finish_reason="tool_calls",
            )
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    # 1) 首发分支：带 response_model(json_schema) + tools 遭组合限制拒绝 -> 标准错误返回、能力缓存保持可用、后续无 Schema 合法请求仍发原生 tools
    captured_first: list[dict[str, Any]] = []

    def _combo_first_handler(http_req: httpx.Request) -> httpx.Response:
        body = json.loads(http_req.content.decode("utf-8"))
        captured_first.append(body)
        resp_fmt = body.get("response_format") or {}
        if "tools" in body and resp_fmt.get("type") == "json_schema":
            return httpx.Response(400, json=combo_err_payload)
        return _ok_native_response("call_after_combo_first")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_combo_first_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(
            _make_profile(tool_mode="auto", json_mode="json_schema"),
            http_client=http_client,
        )
        provider._supports_stream_options = False
        combo_req = LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="查经济并输出战略指令",
            system_prompt="参谋",
            tools=_sample_tools(),
            response_model=_StrategicOrder,
        )
        with pytest.raises(ProviderUnavailableError) as error:
            await provider.generate(combo_req)
        assert combo_message in str(error.value)

        assert len(captured_first) == 1
        assert "tools" in captured_first[0]
        assert (captured_first[0].get("response_format") or {}).get("type") == "json_schema"
        assert provider._supports_native_tools is True

        # 随后无终稿 Schema 的合法 auto 请求仍发送原生 tools，不切信封
        plain_tools_req = LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="仅查经济",
            system_prompt="参谋",
            tools=_sample_tools(),
        )
        resp_ok = await provider.generate(plain_tools_req)
        assert resp_ok.stop_reason == "TOOL_CALLS"
        assert resp_ok.meta.tool_mode_used == "native_function_call"
        assert resp_ok.tool_calls[0].call_id == "call_after_combo_first"
        assert len(captured_first) == 2
        assert "tools" in captured_first[1]
        assert "response_format" not in captured_first[1]
        assert all(
            (b.get("response_format") or {}).get("json_schema", {}).get("name") != "StepDecisionEnvelope"
            for b in captured_first
        )

    # 2) 移除 stream_options 后重试分支：同样不切信封且不污染全局能力缓存
    captured_retry: list[dict[str, Any]] = []

    def _combo_retry_handler(http_req: httpx.Request) -> httpx.Response:
        body = json.loads(http_req.content.decode("utf-8"))
        captured_retry.append(body)
        if "stream_options" in body:
            return httpx.Response(400, json={"error": {"message": "Unknown parameter: stream_options"}})
        resp_fmt = body.get("response_format") or {}
        if "tools" in body and resp_fmt.get("type") == "json_schema":
            return httpx.Response(400, json=combo_err_payload)
        return _ok_native_response("call_after_combo_retry")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_combo_retry_handler)) as http_client:
        provider_retry = OpenAICompatibleApiProvider(
            _make_profile(tool_mode="auto", json_mode="json_schema"),
            http_client=http_client,
        )
        combo_req2 = LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="查经济并输出战略指令",
            system_prompt="参谋",
            tools=_sample_tools(),
            response_model=_StrategicOrder,
        )
        with pytest.raises(ProviderUnavailableError) as error:
            await provider_retry.generate(combo_req2)
        assert combo_message in str(error.value)

        assert len(captured_retry) == 2
        assert "stream_options" in captured_retry[0] and "tools" in captured_retry[0]
        assert "stream_options" not in captured_retry[1] and "tools" in captured_retry[1]
        assert provider_retry._supports_native_tools is True

        plain_tools_req2 = LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="仅查经济",
            system_prompt="参谋",
            tools=_sample_tools(),
        )
        resp_ok2 = await provider_retry.generate(plain_tools_req2)
        assert resp_ok2.stop_reason == "TOOL_CALLS"
        assert resp_ok2.meta.tool_mode_used == "native_function_call"
        assert resp_ok2.tool_calls[0].call_id == "call_after_combo_retry"
        assert len(captured_retry) == 3
        assert "tools" in captured_retry[2]
        assert all(
            (b.get("response_format") or {}).get("json_schema", {}).get("name") != "StepDecisionEnvelope"
            for b in captured_retry
        )

    # 3) 端点明确拒绝整个顶层 tools 参数时，保留回退信封与能力缓存
    fallback_has_tools: list[bool] = []

    def _reject_top_level_tools_handler(http_req: httpx.Request) -> httpx.Response:
        body = json.loads(http_req.content.decode("utf-8"))
        has_tools = "tools" in body
        fallback_has_tools.append(has_tools)
        if has_tools:
            return httpx.Response(
                400,
                json={"error": {"message": "Unknown parameter: 'tools'", "param": "tools"}},
            )
        content = json.dumps(
            {
                "step_action": "CALL_TOOLS",
                "reasoning_brief": "端点明确拒绝顶层 tools，回退信封",
                "tool_calls": [{"tool_name": "query_economy_brief", "arguments": {}}],
            },
            ensure_ascii=False,
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes([_make_chunk(content=content, finish_reason="stop")]),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_reject_top_level_tools_handler)) as http_client:
        provider_fallback = OpenAICompatibleApiProvider(
            _make_profile(tool_mode="auto"),
            http_client=http_client,
        )
        provider_fallback._supports_stream_options = False
        req_fb = LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="查经济",
            system_prompt="参谋",
            tools=_sample_tools(),
        )
        r1 = await provider_fallback.generate(req_fb)
        r2 = await provider_fallback.generate(req_fb)
        assert provider_fallback._supports_native_tools is False
        assert r1.meta.tool_mode_used == "json_envelope"
        assert r2.meta.tool_mode_used == "json_envelope"
        assert fallback_has_tools == [True, False, False]


async def test_cancellation_closes_http_stream_and_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证流式读取中途取消任务时，底层 HTTP 流被正确关闭且 `CancelledError` 原样透传。"""
    monkeypatch.setenv("TEST_M4P2_API_KEY", "sk-cancel-test-key")
    first_chunk_delivered = asyncio.Event()
    stream_closed = False

    class _SlowCancellableStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield (
                f"data: {json.dumps(_make_chunk(content='片段1'), ensure_ascii=False)}\n\n"
            ).encode("utf-8")
            first_chunk_delivered.set()
            await asyncio.sleep(10.0)

        async def aclose(self) -> None:
            nonlocal stream_closed
            stream_closed = True

    def _handler(http_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_SlowCancellableStream(),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = OpenAICompatibleApiProvider(_make_profile(), http_client=http_client)
        task = asyncio.create_task(
            provider.generate(
                LLMGenerateRequest(
                    role_tier="TIER1_ADVISOR",
                    prompt="长流生成",
                    system_prompt="顾问",
                )
            )
        )
        await asyncio.wait_for(first_chunk_delivered.wait(), timeout=2.0)
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task
        assert stream_closed is True


async def test_gateway_generate_step_end_to_end_with_openai_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 `LLMGateway.generate_step()` 端到端路由至 `OpenAICompatibleApiProvider` 并归一化流式回调。"""
    monkeypatch.setenv("TEST_M4P2_API_KEY", "sk-gateway-e2e-key")

    def _handler(http_req: httpx.Request) -> httpx.Response:
        chunks = [
            _make_chunk(reasoning_content="分析中"),
            _make_chunk(
                tool_calls=[
                    {
                        "index": 0,
                        "id": "call_gw_1",
                        "type": "function",
                        "function": {"name": "query_economy_brief", "arguments": "{}"},
                    }
                ],
                finish_reason="tool_calls",
            ),
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_build_sse_bytes(chunks),
        )

    profile = _make_profile(profile_id="api:gw_test")
    gw_cfg = LlmGatewayConfig.load(
        env={},
        overrides={
            "profiles": {"api:gw_test": profile},
            "tier_routes": {"TIER1_ADVISOR": "api:gw_test"},
        },
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        registry = ProviderRegistry()
        registry.register(
            "openai_api",
            lambda p, cfg: OpenAICompatibleApiProvider(p, cfg, http_client=http_client),  # type: ignore[arg-type]
        )
        gateway = LLMGateway(config=gw_cfg, registry=registry)
        events: list[StreamEvent] = []

        async def _on_ev(ev: StreamEvent) -> None:
            events.append(ev)

        resp = await gateway.generate_step(
            role_tier="TIER1_ADVISOR",
            messages=[LLMMessageDTO(role="user", content="查一下国库")],
            system_prompt="战略顾问",
            tools=_sample_tools(),
            enable_thinking=True,
            on_stream_event=_on_ev,
        )
        assert resp.stop_reason == "TOOL_CALLS"
        assert resp.meta.tool_mode_used == "native_function_call"
        assert resp.tool_calls[0].call_id == "call_gw_1"
        assert [ev.seq for ev in events] == [0]
        assert events[0].provider_id == "api:gw_test"
        await gateway.aclose()

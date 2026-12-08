# -*- coding: utf-8 -*-
"""M4-P2 阶段 4（Mock 脚本队列与跨驱动多模态/工具集成汇总）离线测试套件。

覆盖范围：
    1. `DeterministicMockProvider` 脚本队列两步多模态往返：
       第 1 步携带全景图请求局部放大图（`stop_reason="TOOL_CALLS"` + `tool_calls`），
       回填 `assistant.tool_calls` → `tool` 回执 → 带局部图的 `user` 消息后，
       第 2 步产出强类型终稿（`stop_reason="END_TURN"` + `parsed_model`），并验证
       `recorded_requests`、`meta.image_count_sent`、`meta.tool_mode_used` 与 `0-based` 流式事件；
    2. 脚本队列作用域与优先级（`call_tag` 专属队列 > 全局默认队列 > `register_handler` >
       内置 EXP-05 模板 > Schema 反射）、`predicate` 前置校验、异常注入、同批多工具、
       越权工具名透传（供 M4 认知内核测白名单拦截）、`MockScriptedStep` 不变量校验、
       队列管理及延迟模拟期间 `asyncio.CancelledError` 透传；
    3. 跨驱动四轨同构两步集成测试：使用同一套 `LLMGateway.generate_step()` 两步调用逻辑、
       同一 `ToolSpecDTO`、同一内存 PNG 局部图与同一终稿 `response_model`，分别驱动
       `mock:deterministic`、OpenAI 原生工具轨道、OpenAI `json_envelope` 轨道与 `agy` 假 CLI，
       断言四条路径对外契约 100% 同构；
    4. M4-P2 `llm_gateway/` 全包依赖边界静态 AST 审计（零 `mcp_server`/`orchestrator`/`tests.*`
       导入，非 `cli.py` 零 `print()`/`sys.stdout`）。
"""

from __future__ import annotations

import ast
import asyncio
import base64
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, Field

from civ5_agent_console.llm_gateway import (
    DeterministicMockProvider,
    LLMGateway,
    LLMGenerateRequest,
    LlmConfigError,
    LlmGatewayConfig,
    MockProfileConfig,
    MockScriptedStep,
    OpenAIApiProfileConfig,
    ProviderRegistry,
    ProviderUnavailableError,
    StructuredOutputError,
)
from civ5_agent_console.llm_gateway.agy_provider import AgyCliProvider
from civ5_agent_console.llm_gateway.openai_api_provider import OpenAICompatibleApiProvider
from civ5_agent_console.schemas.llm import (
    ImageAttachmentDTO,
    LLMMessageDTO,
    StreamEvent,
    ToolCallDTO,
    ToolSpecDTO,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LLM_GATEWAY_DIR = PROJECT_ROOT / "src" / "civ5_agent_console" / "llm_gateway"
FAKE_CLI_PATH = PROJECT_ROOT / "tests" / "m3" / "fake_agy_cli.py"

# 最小 1x1 合法 PNG 字节（纯离线多模态测试夹具）
_TINY_PNG_BYTES: bytes = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)
_TINY_PNG_B64: str = base64.b64encode(_TINY_PNG_BYTES).decode("ascii")


class _TacticalDirectiveModel(BaseModel):
    """跨驱动集成测试共享的终稿强校验模型。"""

    action: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(min_length=1)


def _inspect_map_tool() -> ToolSpecDTO:
    """构造标准局部地图查看工具规格。"""
    return ToolSpecDTO(
        name="inspect_map_view",
        description="渲染指定中心格坐标的局部六边形战术放大图",
        parameters_json_schema={
            "type": "object",
            "required": ["center_x", "center_y"],
            "properties": {
                "center_x": {"type": "integer"},
                "center_y": {"type": "integer"},
                "radius": {"type": "integer", "default": 3},
            },
        },
    )


def _build_sse_bytes(chunks: list[dict[str, Any]]) -> bytes:
    """将 OpenAI 兼容 SSE chunk 列表编码为标准事件流字节。"""
    lines = [f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n" for chunk in chunks]
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode("utf-8")


def _make_sse_chunk(
    *,
    content: str | None = None,
    reasoning_content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    finish_reason: str | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造单条 OpenAI Chat Completions 流式 SSE chunk。"""
    delta: dict[str, Any] = {}
    if content is not None:
        delta["content"] = content
    if reasoning_content is not None:
        delta["reasoning_content"] = reasoning_content
    if tool_calls is not None:
        delta["tool_calls"] = tool_calls
    payload: dict[str, Any] = {
        "id": "chatcmpl-m4p2-stage4",
        "object": "chat.completion.chunk",
        "created": 1733600000,
        "model": "gpt-4o-mini",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }
    if usage is not None:
        payload["usage"] = usage
    return payload


def _make_mock_gateway(
    *,
    profile: MockProfileConfig | None = None,
) -> tuple[LLMGateway, DeterministicMockProvider]:
    """构建默认路由全部指向 `DeterministicMockProvider` 的网关与底层驱动实例。"""
    mock_profile = profile or MockProfileConfig(profile_id="mock:deterministic")
    cfg = LlmGatewayConfig.load(
        env={},
        overrides={
            "profiles": {
                mock_profile.profile_id: mock_profile.model_dump(mode="json"),
            },
            "tier_routes": {
                "TIER1_ADVISOR": mock_profile.profile_id,
                "TIER2_CHIEF": mock_profile.profile_id,
                "TIER3_EXECUTOR": mock_profile.profile_id,
                "JEV_COLDSTART": mock_profile.profile_id,
            },
        },
    )
    provider = DeterministicMockProvider(mock_profile)
    registry = ProviderRegistry()
    registry.register("mock", lambda _p, _c: provider)
    gw = LLMGateway(config=cfg, registry=registry)
    return gw, provider


# =============================================================================
# 1. DeterministicMockProvider 脚本队列两步局部图往返
# =============================================================================


async def test_mock_scripted_two_step_local_zoom_roundtrip() -> None:
    """验真 Mock 脚本队列复现“请求局部图 → 回填结果与图片 → 强类型终稿”两步往返。"""
    gw, mock_provider = _make_mock_gateway()
    assert mock_provider.capabilities.supports_vision is True
    assert mock_provider.capabilities.supports_native_tools is True

    panorama = ImageAttachmentDTO(
        image_id="img_panorama_t45",
        mime_type="image/png",
        base64_data=_TINY_PNG_B64,
        caption="第45回合北河全景态势图",
    )
    local_zoom = ImageAttachmentDTO(
        image_id="img_zoom_16_18",
        mime_type="image/png",
        base64_data=_TINY_PNG_B64,
        caption="坐标 (16,18) 局部放大战术图",
    )
    tool_spec = _inspect_map_tool()

    mock_provider.enqueue_tool_call_step(
        [
            {
                "call_id": "call_zoom_01",
                "tool_name": "inspect_map_view",
                "arguments": {"center_x": 16, "center_y": 18, "radius": 3},
            }
        ],
        call_tag="ADVISOR_T45",
        thinking="先放大北河东北迷雾边缘 (16,18) 确认地形与敌情。",
        conversation_id="mock-conv-roundtrip-01",
    )
    mock_provider.enqueue_final_answer_step(
        {
            "action": "HOLD_RIVER_LINE",
            "confidence": 0.92,
            "reason": "局部放大图确认东岸出现敌方主力，建议收缩至河岸丘陵防线。",
        },
        call_tag="ADVISOR_T45",
        thinking="局部图已回报敌军位置，签发最终防线收缩指令。",
        conversation_id="mock-conv-roundtrip-01",
        predicate=lambda req: any(
            m.role == "tool" and m.tool_call_id == "call_zoom_01" for m in req.messages
        )
        and any(img.image_id == "img_zoom_16_18" for m in req.messages for img in m.images),
    )
    assert mock_provider.pending_script_count(call_tag="ADVISOR_T45") == 2

    step1_events: list[StreamEvent] = []

    async def _on_step1(ev: StreamEvent) -> None:
        step1_events.append(ev)

    messages: list[LLMMessageDTO] = [
        LLMMessageDTO(
            role="user",
            content="请结合全景图研判第45回合北线部署，如需细节可调用局部看图工具。",
            images=[panorama],
        )
    ]

    # 第 1 步：发起工具调用请求局部图
    resp1 = await gw.generate_step(
        "TIER1_ADVISOR",
        messages=messages,
        system_prompt="你是首席战略顾问。",
        response_model=_TacticalDirectiveModel,
        tools=[tool_spec],
        enable_thinking=True,
        on_stream_event=_on_step1,
        call_tag="ADVISOR_T45",
        workspace_scope="game_t45",
        task_id="advisor_draft_01",
    )
    assert resp1.stop_reason == "TOOL_CALLS"
    assert resp1.parsed_model is None
    assert resp1.structured_data is None
    assert len(resp1.tool_calls) == 1
    assert resp1.tool_calls[0].call_id == "call_zoom_01"
    assert resp1.tool_calls[0].tool_name == "inspect_map_view"
    assert resp1.tool_calls[0].arguments == {"center_x": 16, "center_y": 18, "radius": 3}
    assert resp1.meta.image_count_sent == 1
    assert resp1.meta.tool_mode_used == "native_function_call"
    assert resp1.meta.profile_id == "mock:deterministic"
    assert resp1.meta.model_used == "deterministic-mock"
    assert resp1.conversation_id == "mock-conv-roundtrip-01"
    assert [ev.seq for ev in step1_events] == list(range(len(step1_events)))
    assert any(ev.chunk_type == "THINKING" for ev in step1_events)
    assert mock_provider.pending_script_count(call_tag="ADVISOR_T45") == 1

    # 模拟上层执行工具并回填 assistant.tool_calls → tool 纯文本回执 → user 局部图
    messages.append(LLMMessageDTO(role="assistant", content="", tool_calls=resp1.tool_calls))
    messages.append(
        LLMMessageDTO(
            role="tool",
            tool_call_id="call_zoom_01",
            tool_name="inspect_map_view",
            content=json.dumps({"image_id": "img_zoom_16_18", "enemies_visible": 3}, ensure_ascii=False),
        )
    )
    messages.append(
        LLMMessageDTO(
            role="user",
            content="附带局部放大图 img_zoom_16_18（对应工具调用 call_zoom_01）。",
            images=[local_zoom],
        )
    )

    step2_events: list[StreamEvent] = []

    async def _on_step2(ev: StreamEvent) -> None:
        step2_events.append(ev)

    # 第 2 步：携带工具回执与局部图产出强类型终稿
    resp2 = await gw.generate_step(
        "TIER1_ADVISOR",
        messages=messages,
        system_prompt="你是首席战略顾问。",
        response_model=_TacticalDirectiveModel,
        tools=[tool_spec],
        conversation_id=resp1.conversation_id,
        enable_thinking=True,
        on_stream_event=_on_step2,
        call_tag="ADVISOR_T45",
        workspace_scope="game_t45",
        task_id="advisor_draft_01",
    )
    assert resp2.stop_reason == "END_TURN"
    assert resp2.tool_calls == []
    assert isinstance(resp2.parsed_model, _TacticalDirectiveModel)
    assert resp2.parsed_model.action == "HOLD_RIVER_LINE"
    assert resp2.parsed_model.confidence == pytest.approx(0.92)
    assert resp2.structured_data == resp2.parsed_model.model_dump(mode="json")
    assert resp2.meta.image_count_sent == 2
    assert resp2.meta.tool_mode_used == "native_function_call"
    assert resp2.meta.usage.prompt_tokens > resp1.meta.usage.prompt_tokens
    assert [ev.seq for ev in step2_events] == list(range(len(step2_events)))
    assert any(ev.chunk_type == "THINKING" for ev in step2_events)
    assert any(ev.chunk_type == "TEXT" for ev in step2_events)
    assert mock_provider.pending_script_count(call_tag="ADVISOR_T45") == 0

    # 校验 recorded_requests 完整记录两步请求且保留 tool_call_id 与 image_id
    assert len(mock_provider.recorded_requests) == 2
    req2 = mock_provider.recorded_requests[1]
    assert len(req2.messages) == 4
    assert req2.messages[2].role == "tool"
    assert req2.messages[2].tool_call_id == "call_zoom_01"
    assert req2.messages[3].images[0].image_id == "img_zoom_16_18"

    await gw.aclose()


# =============================================================================
# 2. 脚本队列作用域、优先级、回落、异常注入与取消透传
# =============================================================================


async def test_mock_script_queue_scoping_fallback_and_errors() -> None:
    """验真脚本队列优先级、耗尽回落、越权工具透传、predicate/error 注入与取消透传。"""
    # 1) MockScriptedStep 构造不变量校验
    with pytest.raises(ValueError, match="TOOL_CALLS"):
        MockScriptedStep(stop_reason="TOOL_CALLS", tool_calls=())
    with pytest.raises(ValueError, match="不允许携带 tool_calls"):
        MockScriptedStep(
            stop_reason="END_TURN",
            tool_calls=(ToolCallDTO(call_id="c1", tool_name="inspect_map_view"),),
        )

    provider = DeterministicMockProvider(MockProfileConfig(profile_id="mock:scoped"))

    # 注册自定义 handler 作为队列耗尽后的兜底
    provider.register_handler(
        "TAG_A",
        lambda _req: {"action": "FROM_HANDLER", "confidence": 0.5, "reason": "队列已耗尽"},
    )

    # 入队全局默认步骤与 TAG_A 专属步骤
    provider.enqueue_final_answer_step(
        {"action": "FROM_DEFAULT_QUEUE", "confidence": 0.7, "reason": "默认队列"},
        call_tag=None,
    )
    # 专属队列故意返回不在 request.tools 白名单中的工具名，确认 Mock 透传供上层 Kernel 测拦截
    provider.enqueue_tool_call_step(
        [
            ToolCallDTO(call_id="c_ok", tool_name="inspect_map_view", arguments={"center_x": 1, "center_y": 2}),
            ToolCallDTO(call_id="c_forbid", tool_name="forbidden_write_tool", arguments={"force": True}),
        ],
        call_tag="TAG_A",
        tool_mode_used="json_envelope",
    )

    # 第 1 次（TAG_A）命中 TAG_A 专属队列（优先于全局默认队列与 handler）
    r1 = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="步骤1",
            system_prompt="参谋长",
            response_model=_TacticalDirectiveModel,
            tools=(_inspect_map_tool(),),
            call_tag="TAG_A",
        )
    )
    assert r1.stop_reason == "TOOL_CALLS"
    assert [tc.tool_name for tc in r1.tool_calls] == ["inspect_map_view", "forbidden_write_tool"]
    assert r1.meta.tool_mode_used == "json_envelope"

    # 第 2 次（TAG_A）：TAG_A 队列已空，按优先级消费全局默认队列
    r2 = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="步骤2",
            system_prompt="参谋长",
            response_model=_TacticalDirectiveModel,
            call_tag="TAG_A",
        )
    )
    assert r2.stop_reason == "END_TURN"
    assert r2.parsed_model is not None
    assert r2.parsed_model.action == "FROM_DEFAULT_QUEUE"

    # 第 3 次（TAG_A）：所有队列已空，回落至 register_handler
    r3 = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="步骤3",
            system_prompt="参谋长",
            response_model=_TacticalDirectiveModel,
            call_tag="TAG_A",
        )
    )
    assert r3.parsed_model is not None
    assert r3.parsed_model.action == "FROM_HANDLER"

    # 第 4 次：predicate 失败抛 LlmConfigError；error 注入原样抛出
    provider.enqueue_script_steps(
        [
            MockScriptedStep(
                stop_reason="END_TURN",
                payload={"action": "NEVER", "confidence": 0.1, "reason": "blocked"},
                predicate=lambda req: "MUST_EXIST" in req.prompt,
            ),
            MockScriptedStep(
                error=ProviderUnavailableError("模拟临时上游不可用", retryable=True),
            ),
            MockScriptedStep(
                stop_reason="END_TURN",
                payload={"action": "", "confidence": 2.0, "reason": "invalid"},
            ),
        ]
    )
    with pytest.raises(LlmConfigError, match="前置断言"):
        await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="缺少关键字",
                system_prompt="顾问",
                response_model=_TacticalDirectiveModel,
            )
        )
    with pytest.raises(ProviderUnavailableError, match="模拟临时上游不可用"):
        await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="触发注入异常",
                system_prompt="顾问",
            )
        )
    with pytest.raises(StructuredOutputError):
        await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="触发终稿校验失败",
                system_prompt="顾问",
                response_model=_TacticalDirectiveModel,
            )
        )

    # clear_script_queue 与 clear_recorded_requests
    provider.enqueue_final_answer_step("pending-1", call_tag="TAG_B")
    provider.enqueue_final_answer_step("pending-2", call_tag=None)
    assert provider.pending_script_count(call_tag="TAG_B") == 1
    provider.clear_script_queue(clear_all=True)
    assert provider.pending_script_count(call_tag="TAG_B") == 0
    assert provider.pending_script_count(call_tag=None) == 0
    provider.clear_recorded_requests()
    assert provider.recorded_requests == ()

    # simulated_delay_ms 期间取消应原样透传 asyncio.CancelledError
    slow_provider = DeterministicMockProvider(
        MockProfileConfig(profile_id="mock:slow", simulated_delay_ms=500)
    )
    task = asyncio.create_task(
        slow_provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="等待被取消",
                system_prompt="顾问",
            )
        )
    )
    await asyncio.sleep(0.03)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# =============================================================================
# 3. 跨驱动（Mock / OpenAI 原生 / OpenAI 信封 / 假 agy CLI）四轨同构两步集成测试
# =============================================================================


async def _run_shared_two_step_loop(
    gw: LLMGateway,
    *,
    profile_id: str,
    task_id: str,
    expected_tool_mode: str,
    on_before_step2: Any | None = None,
) -> tuple[Any, Any]:
    """跨驱动复用的标准两步多模态+工具往返调用流程。"""
    panorama = ImageAttachmentDTO(
        image_id="img_pano_shared",
        mime_type="image/png",
        base64_data=_TINY_PNG_B64,
        caption="共享全景图",
    )
    local_zoom = ImageAttachmentDTO(
        image_id="img_zoom_shared",
        mime_type="image/png",
        base64_data=_TINY_PNG_B64,
        caption="共享局部放大图",
    )
    tools = [_inspect_map_tool()]
    messages: list[LLMMessageDTO] = [
        LLMMessageDTO(
            role="user",
            content="请分析当前局势，先查看南北两处局部地图再下达最终命令。",
            images=[panorama],
        )
    ]

    events_step1: list[StreamEvent] = []
    resp1 = await gw.generate_step(
        "TIER1_ADVISOR",
        messages=messages,
        system_prompt="你是文明5首席顾问。",
        response_model=_TacticalDirectiveModel,
        tools=tools,
        on_stream_event=lambda ev: _append_event(events_step1, ev),
        workspace_scope="parity_game",
        task_id=task_id,
    )
    assert resp1.stop_reason == "TOOL_CALLS"
    assert resp1.parsed_model is None
    assert len(resp1.tool_calls) == 2
    assert all(tc.tool_name == "inspect_map_view" for tc in resp1.tool_calls)
    assert len({tc.call_id for tc in resp1.tool_calls}) == 2
    assert resp1.meta.profile_id == profile_id
    assert resp1.meta.tool_mode_used == expected_tool_mode
    assert resp1.meta.image_count_sent >= 1
    assert [ev.seq for ev in events_step1] == list(range(len(events_step1)))

    # 回填本批所有工具回执与局部图
    messages.append(LLMMessageDTO(role="assistant", content="", tool_calls=resp1.tool_calls))
    for idx, tc in enumerate(resp1.tool_calls, start=1):
        messages.append(
            LLMMessageDTO(
                role="tool",
                tool_call_id=tc.call_id,
                tool_name=tc.tool_name,
                content=f"局部视野 #{idx} 渲染完成（center={tc.arguments}），未见敌方伏兵。",
            )
        )
    messages.append(
        LLMMessageDTO(
            role="user",
            content="已附带局部放大图 img_zoom_shared，请给出最终指令。",
            images=[local_zoom],
        )
    )

    if on_before_step2 is not None:
        on_before_step2()

    events_step2: list[StreamEvent] = []
    resp2 = await gw.generate_step(
        "TIER1_ADVISOR",
        messages=messages,
        system_prompt="你是文明5首席顾问。",
        response_model=_TacticalDirectiveModel,
        tools=tools,
        conversation_id=resp1.conversation_id,
        on_stream_event=lambda ev: _append_event(events_step2, ev),
        workspace_scope="parity_game",
        task_id=task_id,
    )
    assert resp2.stop_reason == "END_TURN"
    assert resp2.tool_calls == []
    assert isinstance(resp2.parsed_model, _TacticalDirectiveModel)
    assert resp2.parsed_model.action == "ADVANCE"
    assert resp2.parsed_model.confidence == pytest.approx(0.91)
    assert resp2.meta.profile_id == profile_id
    assert resp2.meta.tool_mode_used == expected_tool_mode
    assert [ev.seq for ev in events_step2] == list(range(len(events_step2)))
    return resp1, resp2


async def _append_event(target: list[StreamEvent], event: StreamEvent) -> None:
    """异步流式事件收集辅助函数。"""
    target.append(event)


@pytest.mark.parametrize(
    "backend_mode",
    ["mock", "openai_native", "openai_envelope", "agy_fake"],
)
async def test_cross_provider_two_step_multimodal_and_tools_parity(
    backend_mode: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验真 Mock、OpenAI 原生、OpenAI 信封与假 agy CLI 在统一网关下的两步契约完全同构。"""
    if backend_mode == "mock":
        gw, mock_provider = _make_mock_gateway()
        mock_provider.enqueue_tool_call_step(
            [
                {"call_id": "call_mock_1", "tool_name": "inspect_map_view", "arguments": {"center_x": 10, "center_y": 20}},
                {"call_id": "call_mock_2", "tool_name": "inspect_map_view", "arguments": {"center_x": 30, "center_y": 40}},
            ]
        )
        mock_provider.enqueue_final_answer_step(
            {"action": "ADVANCE", "confidence": 0.91, "reason": "两翼视野已清"}
        )
        try:
            await _run_shared_two_step_loop(
                gw,
                profile_id="mock:deterministic",
                task_id="task_mock",
                expected_tool_mode="native_function_call",
            )
        finally:
            await gw.aclose()
        return

    if backend_mode in ("openai_native", "openai_envelope"):
        is_native = backend_mode == "openai_native"
        captured_bodies: list[dict[str, Any]] = []

        def _transport_handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            captured_bodies.append(body)
            turn = len(captured_bodies)
            if is_native:
                if turn == 1:
                    sse = _build_sse_bytes(
                        [
                            _make_sse_chunk(
                                tool_calls=[
                                    {
                                        "index": 0,
                                        "id": "call_oai_1",
                                        "type": "function",
                                        "function": {
                                            "name": "inspect_map_view",
                                            "arguments": '{"center_x":10,"center_y":20}',
                                        },
                                    },
                                    {
                                        "index": 1,
                                        "id": "call_oai_2",
                                        "type": "function",
                                        "function": {
                                            "name": "inspect_map_view",
                                            "arguments": '{"center_x":30,"center_y":40}',
                                        },
                                    },
                                ],
                                finish_reason="tool_calls",
                            )
                        ]
                    )
                else:
                    sse = _build_sse_bytes(
                        [
                            _make_sse_chunk(
                                content=json.dumps(
                                    {"action": "ADVANCE", "confidence": 0.91, "reason": "两翼视野已清"},
                                    ensure_ascii=False,
                                ),
                                finish_reason="stop",
                            )
                        ]
                    )
            else:
                if turn == 1:
                    env_obj = {
                        "step_action": "CALL_TOOLS",
                        "reasoning_brief": "先查看两处局部图",
                        "tool_calls": [
                            {"tool_name": "inspect_map_view", "arguments": {"center_x": 10, "center_y": 20}},
                            {"tool_name": "inspect_map_view", "arguments": {"center_x": 30, "center_y": 40}},
                        ],
                    }
                else:
                    env_obj = {
                        "step_action": "FINAL_ANSWER",
                        "reasoning_brief": "信息充分",
                        "final_answer": {"action": "ADVANCE", "confidence": 0.91, "reason": "两翼视野已清"},
                    }
                sse = _build_sse_bytes(
                    [
                        _make_sse_chunk(
                            content=json.dumps(env_obj, ensure_ascii=False),
                            finish_reason="stop",
                        )
                    ]
                )
            return httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})

        monkeypatch.setenv("TEST_PARITY_API_KEY", "sk-test-parity-key")
        profile_id = f"api:{backend_mode}"
        api_profile = OpenAIApiProfileConfig(
            profile_id=profile_id,
            provider_type="openai_api",
            base_url="https://mock-openai.local/v1",
            model="gpt-4o-mini",
            api_key_env="TEST_PARITY_API_KEY",
            supports_vision=True,
            tool_mode="native_function_call" if is_native else "json_envelope",
        )
        cfg = LlmGatewayConfig.load(
            env={"TEST_PARITY_API_KEY": "sk-test-parity-key"},
            overrides={
                "profiles": {profile_id: api_profile.model_dump(mode="json")},
                "tier_routes": {
                    "TIER1_ADVISOR": profile_id,
                    "TIER2_CHIEF": profile_id,
                    "TIER3_EXECUTOR": profile_id,
                    "JEV_COLDSTART": profile_id,
                },
            },
        )
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(_transport_handler))
        registry = ProviderRegistry()
        registry.register(
            "openai_api",
            lambda p, c: OpenAICompatibleApiProvider(
                p,
                c,
                http_client=http_client,
            ),
        )
        gw = LLMGateway(config=cfg, registry=registry)
        try:
            await _run_shared_two_step_loop(
                gw,
                profile_id=profile_id,
                task_id=f"task_{backend_mode}",
                expected_tool_mode="native_function_call" if is_native else "json_envelope",
            )
            assert len(captured_bodies) == 2
        finally:
            await gw.aclose()
        return

    # backend_mode == "agy_fake"
    capture_file = tmp_path / "parity_agy_cap.jsonl"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "envelope_call_tools_duplicate_omit_call_id")
    monkeypatch.setenv("FAKE_AGY_MODEL_REPORT", "gemini-2.5-pro")

    cfg = LlmGatewayConfig.load(
        env={},
        overrides={
            "workspace_root": str(tmp_path / "agy_workspaces"),
            "profiles": {
                "agy:default": {
                    "profile_id": "agy:default",
                    "provider_type": "agy",
                    "model": "gemini-2.5-pro",
                    "prompt_injection_mode": "RULE_WORKSPACE",
                    "timeout_sec": 15.0,
                }
            },
            "tier_routes": {
                "TIER1_ADVISOR": "agy:default",
                "TIER2_CHIEF": "agy:default",
                "TIER3_EXECUTOR": "agy:default",
                "JEV_COLDSTART": "agy:default",
            },
        },
    )
    registry = ProviderRegistry()
    registry.register(
        "agy",
        lambda p, c: AgyCliProvider(
            p,
            c,
            command_prefix=[sys.executable, str(FAKE_CLI_PATH)],
        ),
    )
    gw = LLMGateway(config=cfg, registry=registry)
    try:
        await _run_shared_two_step_loop(
            gw,
            profile_id="agy:default",
            task_id="task_agy_fake",
            expected_tool_mode="json_envelope",
            on_before_step2=lambda: monkeypatch.setenv("FAKE_AGY_SCENARIO", "envelope_final_answer_ok"),
        )
    finally:
        await gw.aclose()


# =============================================================================
# 4. M4-P2 llm_gateway 依赖边界静态 AST 审计
# =============================================================================


def test_m4p2_llm_gateway_dependency_boundaries() -> None:
    """静态 AST 审计 `llm_gateway/` 全包：严禁导入 `mcp_server`/`orchestrator`/`tests.*` 及非法打印。"""
    py_files = sorted(LLM_GATEWAY_DIR.glob("*.py"))
    assert len(py_files) >= 8

    violations: list[str] = []
    banned_segments = ("mcp_server", "orchestrator")

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        allow_stdout = py_file.name == "cli.py"

        for node in ast.walk(tree):
            if (
                not allow_stdout
                and isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                violations.append(f"{py_file.name}:{node.lineno} 禁止调用 print()")
            elif (
                not allow_stdout
                and isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "sys"
                and node.attr == "stdout"
            ):
                violations.append(f"{py_file.name}:{node.lineno} 禁止直接访问 sys.stdout")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root == "tests" or any(seg in alias.name for seg in banned_segments):
                        violations.append(f"{py_file.name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                root = mod_name.split(".")[0] if mod_name else ""
                names = [alias.name for alias in node.names]
                if (
                    root == "tests"
                    or any(seg in mod_name for seg in banned_segments)
                    or any(any(seg in name for seg in banned_segments) for name in names)
                ):
                    violations.append(f"{py_file.name}:{node.lineno} 禁止从 {mod_name} 导入 {names}")

    assert not violations, "llm_gateway 依赖边界违规:\n" + "\n".join(violations)

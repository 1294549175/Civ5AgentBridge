# -*- coding: utf-8 -*-
"""M4-P2 阶段一（共享契约与网关 + 无状态工具信封）离线单元测试。

覆盖范围：
    1. `schemas/llm.py` 与 `schemas/__init__.py` 新增 7 个多模态/工具契约符号、
       `extra="forbid"`、不变量校验与既有 DTO 新默认字段的向后兼容；
    2. `llm_gateway/base.py` 与 `llm_gateway/gateway.py` 旧 `generate()` 签名兼容、
       `LLMGenerateRequest` 多轮消息兜底与重名工具拦截、`generate_step()` 路由与
       `0-based seq` 流式回调复用；
    3. `llm_gateway/tool_envelope.py` 的 `CALL_TOOLS` / `FINAL_ANSWER` 信封编译、
       多轮历史与折叠图序列化、合法反解样例、全套非法/截断信封拦截及依赖边界静态审计。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, Field, ValidationError

from civ5_agent_console import schemas
from civ5_agent_console.llm_gateway import (
    BaseLLMProvider,
    LLMGateway,
    LLMGenerateRequest,
    LlmGatewayConfig,
    ProviderRegistry,
    ProviderUnavailableError,
    REDACTED_PLACEHOLDER,
    StreamEventCallback,
    StructuredOutputError,
    build_envelope_instruction_block,
    build_step_envelope_schema,
    serialize_messages_for_envelope_prompt,
    unpack_envelope_to_response_parts,
)
from civ5_agent_console.schemas.llm import (
    Civ5LlmBaseDTO,
    ImageAttachmentDTO,
    LLMMessageDTO,
    LLMResponse,
    LLMResponseMeta,
    ProviderCapabilities,
    ProviderHealthDTO,
    StreamEvent,
    ToolCallDTO,
    ToolSpecDTO,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"


class _NestedTargetModel(BaseModel):
    x: int
    y: int


class _SampleFinalDecision(BaseModel):
    summary: str = Field(min_length=1)
    priority_target: _NestedTargetModel
    confidence: float = Field(ge=0.0, le=1.0)


class _RecordingProvider(BaseLLMProvider):
    """用于验证 `LLMGateway.generate()` 与 `generate_step()` 透传行为的轻量内存桩。"""

    def __init__(self, profile_id: str = "custom:recorder") -> None:
        self._profile_id = profile_id
        self.received_requests: list[LLMGenerateRequest[Any]] = []
        self.emit_events: list[StreamEvent] = []
        self.next_response_tool_calls: list[ToolCallDTO] = []
        self.next_stop_reason: str = "END_TURN"

    @property
    def profile_id(self) -> str:
        return self._profile_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_type="custom",
            supports_streaming=True,
            supports_thinking_stream=True,
            supports_conversation_resume=True,
            supports_skill_workspace=False,
            supports_mcp_passthrough=False,
            supports_vision=True,
            supports_native_tools=True,
        )

    async def generate(
        self,
        request: LLMGenerateRequest[Any],
        on_stream_event: StreamEventCallback | None = None,
    ) -> LLMResponse[Any]:
        self.received_requests.append(request)
        if on_stream_event is not None:
            for event in self.emit_events:
                await on_stream_event(event)
        return LLMResponse(
            text="recorded-ok",
            backend_used=self._profile_id,
            latency_ms=3,
            meta=LLMResponseMeta(
                role_tier=request.role_tier,
                provider_type="custom",
                profile_id=self._profile_id,
                backend_used=self._profile_id,
                latency_ms=3,
                tool_mode_used="json_envelope" if request.tools else "none",
                image_count_sent=len(request.images),
            ),
            tool_calls=list(self.next_response_tool_calls),
            stop_reason=self.next_stop_reason,  # type: ignore[arg-type]
        )

    async def health_check(self, timeout_sec: float = 10.0) -> ProviderHealthDTO:
        return ProviderHealthDTO(
            profile_id=self._profile_id,
            provider_type="custom",
            available=True,
            latency_ms=1,
            detail="ok",
        )


def _sample_tools() -> list[ToolSpecDTO]:
    return [
        ToolSpecDTO(
            name="inspect_map_view",
            description="渲染局部六边形战术放大图",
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
            name="query_units_tactical",
            description="查询指定我方单位的战术上下文与候选动作",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "unit_refs": {"type": "array", "items": {"type": "string"}},
                },
            },
        ),
    ]


# =============================================================================
# 1. 共享 DTO 契约校验与向后兼容测试
# =============================================================================


def test_new_llm_dtos_exported_and_strict_validation() -> None:
    """校验新增 7 个符号完整导出，且满足 `Civ5LlmBaseDTO(extra='forbid')` 与不变量约束。"""
    expected_new = (
        "ImageAttachmentDTO",
        "LLMMessageDTO",
        "LLMMessageRole",
        "StopReasonEnum",
        "ToolCallDTO",
        "ToolDispatchMode",
        "ToolSpecDTO",
    )
    for sym in expected_new:
        assert hasattr(schemas, sym), f"schemas.__init__ 缺少导出符号 {sym}"
        assert sym in schemas.__all__

    img_local = ImageAttachmentDTO(
        image_id="pano_t12",
        mime_type="image/png",
        local_path="renders/turn_12_pano.png",
        caption="第 12 回合全景图",
    )
    img_b64 = ImageAttachmentDTO(
        image_id="zoom_u1",
        mime_type="image/jpeg",
        base64_data="ZmFrZQ==",
    )
    assert isinstance(img_local, Civ5LlmBaseDTO)
    assert img_b64.caption == ""

    # 缺少 local_path 和 base64_data 时必须拦截
    with pytest.raises(ValidationError):
        ImageAttachmentDTO(image_id="bad_img")
    with pytest.raises(ValidationError):
        ImageAttachmentDTO(image_id="bad_img", local_path="   ", base64_data="")
    with pytest.raises(ValidationError):
        ImageAttachmentDTO(image_id="   ", base64_data="ZmFrZQ==")
    with pytest.raises(ValidationError):
        ImageAttachmentDTO(image_id="extra_key", base64_data="ZmFrZQ==", extra_field=1)  # type: ignore[call-arg]

    # ToolSpecDTO / ToolCallDTO 校验
    tool = _sample_tools()[0]
    assert tool.name == "inspect_map_view"
    with pytest.raises(ValidationError):
        ToolSpecDTO(name="bad name", description="含空格非法")

    tc = ToolCallDTO(
        call_id="call_1",
        tool_name="inspect_map_view",
        arguments={"center_x": 10, "center_y": 8},
        raw_arguments_json='{"center_x":10,"center_y":8}',
    )
    assert tc.arguments["center_x"] == 10
    with pytest.raises(ValidationError):
        ToolCallDTO(call_id="  ", tool_name="inspect_map_view")

    # LLMMessageDTO 角色一致性校验
    tool_msg = LLMMessageDTO(
        role="tool",
        content='{"ok":true}',
        tool_call_id="call_1",
        tool_name="inspect_map_view",
    )
    assert tool_msg.tool_call_id == "call_1"

    with pytest.raises(ValidationError):
        LLMMessageDTO(role="tool", content="缺少 tool_call_id")
    with pytest.raises(ValidationError):
        LLMMessageDTO(role="tool", content="空白 ID", tool_call_id="   ")
    with pytest.raises(ValidationError):
        LLMMessageDTO(role="user", content="非法挂载工具调用", tool_calls=[tc])

    # 既有 DTO 新字段默认向后兼容
    caps = ProviderCapabilities(
        provider_type="mock",
        supports_streaming=True,
        supports_thinking_stream=False,
        supports_conversation_resume=False,
        supports_skill_workspace=False,
        supports_mcp_passthrough=False,
    )
    assert caps.supports_vision is False
    assert caps.supports_native_tools is False

    meta = LLMResponseMeta(
        role_tier="TIER1_ADVISOR",
        provider_type="mock",
        profile_id="mock:deterministic",
        backend_used="mock:deterministic",
        latency_ms=1,
    )
    assert meta.tool_mode_used == "none"
    assert meta.image_count_sent == 0

    resp = LLMResponse[_SampleFinalDecision](
        text="{}",
        backend_used="mock:deterministic",
        latency_ms=1,
        meta=meta,
    )
    assert resp.tool_calls == []
    assert resp.stop_reason == "END_TURN"


# =============================================================================
# 2. LLMGenerateRequest 与 LLMGateway.generate / generate_step 兼容性测试
# =============================================================================


def test_llm_generate_request_messages_fallback_and_duplicate_tool_guard() -> None:
    """校验无 messages 时保留空白 prompt 拦截；有 messages 时派生兜底 prompt 且拦截重复工具名。"""
    with pytest.raises(ValueError, match="prompt"):
        LLMGenerateRequest(role_tier="TIER1_ADVISOR", prompt="   ", system_prompt="sys")

    msgs = (
        LLMMessageDTO(role="user", content="请分析前线局势"),
        LLMMessageDTO(
            role="assistant",
            content="",
            tool_calls=[
                ToolCallDTO(
                    call_id="call_1",
                    tool_name="inspect_map_view",
                    arguments={"center_x": 5, "center_y": 6},
                )
            ],
        ),
        LLMMessageDTO(
            role="tool",
            content="已生成局部图",
            tool_call_id="call_1",
            tool_name="inspect_map_view",
        ),
    )
    req = LLMGenerateRequest(
        role_tier="TIER1_ADVISOR",
        prompt="",
        system_prompt="sys",
        messages=msgs,
        tools=tuple(_sample_tools()),
    )
    assert req.prompt == "请分析前线局势"
    assert req.messages[2].tool_call_id == "call_1"

    # 纯图片消息时回填非空占位摘要
    img_only_req = LLMGenerateRequest(
        role_tier="TIER1_ADVISOR",
        prompt="",
        system_prompt="sys",
        messages=(
            LLMMessageDTO(
                role="user",
                content="",
                images=[ImageAttachmentDTO(image_id="img_1", base64_data="ZmFrZQ==")],
            ),
        ),
    )
    assert img_only_req.prompt == "[multimodal_or_tool_step]"

    # 重复工具名必须拦截
    dup_tool = _sample_tools()[0]
    with pytest.raises(ValueError, match="重复的工具名称"):
        LLMGenerateRequest(
            role_tier="TIER1_ADVISOR",
            prompt="hello",
            system_prompt="sys",
            tools=(dup_tool, dup_tool),
        )


@pytest.mark.asyncio
async def test_gateway_generate_compat_and_generate_step_routing_and_callbacks() -> None:
    """校验旧 generate() 位置/关键字完全兼容，且 generate_step() 复用路由、回调归一化与异常隔离。"""
    recorder = _RecordingProvider("custom:recorder")
    recorder.emit_events = [
        StreamEvent(role_tier="TIER1_ADVISOR", chunk_type="THINKING", content="t1", provider_id="", seq=7),
        StreamEvent(role_tier="TIER1_ADVISOR", chunk_type="TEXT", content="c2", provider_id="", seq=9),
    ]
    recorder.next_response_tool_calls = [
        ToolCallDTO(
            call_id="call_step_1",
            tool_name="inspect_map_view",
            arguments={"center_x": 12, "center_y": 4},
        )
    ]
    recorder.next_stop_reason = "TOOL_CALLS"

    registry = ProviderRegistry()
    registry.register("custom", lambda profile, cfg: recorder)

    config = LlmGatewayConfig.load(
        env={},
        overrides={
            "profiles": {
                "custom:recorder": {
                    "profile_id": "custom:recorder",
                    "provider_type": "custom",
                }
            },
            "tier_routes": {
                "TIER1_ADVISOR": "custom:recorder@medium",
            },
        },
    )

    received_events: list[StreamEvent] = []

    async def _flaky_cb(event: StreamEvent) -> None:
        received_events.append(event)
        if event.seq == 0:
            raise RuntimeError("UI callback error sk-secret12345678")

    async with LLMGateway(config=config, registry=registry) as gw:
        # 旧位置参数调用保持 100% 兼容
        legacy_resp = await gw.generate(
            "TIER1_ADVISOR",
            "旧入口提示词",
            "旧系统提示词",
            None,
            "conv_legacy",
            "low",
            True,
            None,
        )
        assert legacy_resp.text == "recorded-ok"
        assert recorder.received_requests[0].prompt == "旧入口提示词"
        assert recorder.received_requests[0].effort == "low"
        assert recorder.received_requests[0].messages == ()

        # generate_step 复用路由(@medium)、保留 tool_call_id 与 image_id、复用 safe_callback 归一化
        step_messages = [
            LLMMessageDTO(
                role="user",
                content="检查北方山口",
                images=[ImageAttachmentDTO(image_id="pano_01", base64_data="ZmFrZQ==", caption="全景")],
            ),
            LLMMessageDTO(
                role="assistant",
                tool_calls=[
                    ToolCallDTO(
                        call_id="prev_call_1",
                        tool_name="query_units_tactical",
                        arguments={"unit_refs": ["U1"]},
                    )
                ],
            ),
            LLMMessageDTO(
                role="tool",
                content='{"hp":100}',
                tool_call_id="prev_call_1",
                tool_name="query_units_tactical",
            ),
        ]
        step_resp = await gw.generate_step(
            "TIER1_ADVISOR",
            step_messages,
            "顾问系统提示词",
            response_model=_SampleFinalDecision,
            tools=_sample_tools(),
            on_stream_event=_flaky_cb,
            tool_mode_override="json_envelope",
        )

        assert step_resp.stop_reason == "TOOL_CALLS"
        assert step_resp.tool_calls[0].call_id == "call_step_1"
        assert [ev.seq for ev in received_events] == [0, 1]
        assert all(ev.provider_id == "custom:recorder" for ev in received_events)

        sent_req = recorder.received_requests[1]
        assert sent_req.effort == "medium"
        assert sent_req.tool_mode_override == "json_envelope"
        assert len(sent_req.messages) == 3
        assert sent_req.messages[0].images[0].image_id == "pano_01"
        assert sent_req.messages[2].tool_call_id == "prev_call_1"

        # 空 messages 必须拦截
        with pytest.raises(ValueError, match="messages 不能为空"):
            await gw.generate_step("TIER1_ADVISOR", [], "sys")

    # 关闭后拒绝调用
    with pytest.raises(ProviderUnavailableError):
        await gw.generate_step("TIER1_ADVISOR", step_messages, "sys")


# =============================================================================
# 3. 无状态工具信封编解码（CALL_TOOLS / FINAL_ANSWER / 历史序列化 / 非法信封）
# =============================================================================


def test_envelope_schema_compilation_and_instruction_block() -> None:
    """校验信封 Schema 编译（含嵌套 $defs 提升与无工具约束）及协议说明块生成。"""
    tools = _sample_tools()
    schema = build_step_envelope_schema(tools, _SampleFinalDecision)

    assert schema["additionalProperties"] is False
    assert schema["properties"]["step_action"]["enum"] == ["CALL_TOOLS", "FINAL_ANSWER"]
    assert schema["properties"]["tool_calls"]["items"]["properties"]["tool_name"]["enum"] == [
        "inspect_map_view",
        "query_units_tactical",
    ]
    assert "$defs" in schema and "_NestedTargetModel" in schema["$defs"]
    assert "$defs" not in schema["properties"]["final_answer"]

    # 无工具时仅允许 FINAL_ANSWER
    no_tool_schema = build_step_envelope_schema([], _SampleFinalDecision)
    assert no_tool_schema["properties"]["step_action"]["enum"] == ["FINAL_ANSWER"]

    block = build_envelope_instruction_block(tools, _SampleFinalDecision)
    assert "inspect_map_view" in block
    assert "CALL_TOOLS" in block and "FINAL_ANSWER" in block


def test_serialize_messages_preserves_tool_pairing_and_folded_images() -> None:
    """校验多轮历史序列化保留 tool_call_id、附件工作区路径映射以及已折叠图片摘要。"""
    messages = [
        LLMMessageDTO(
            role="user",
            content="第 10 回合全景态势",
            images=[
                ImageAttachmentDTO(
                    image_id="pano_t10",
                    local_path="renders/pano_t10.png",
                    caption="主战场全景",
                )
            ],
        ),
        LLMMessageDTO(
            role="assistant",
            content="先放大前线山口并查单位状态",
            tool_calls=[
                ToolCallDTO(
                    call_id="call_a",
                    tool_name="inspect_map_view",
                    arguments={"center_x": 14, "center_y": 9, "radius": 3},
                )
            ],
        ),
        LLMMessageDTO(
            role="tool",
            content="[已折叠历史局部图 zoom_old：山口北侧发现 2 支敌方矛兵]",
            tool_call_id="call_a",
            tool_name="inspect_map_view",
        ),
    ]

    text = serialize_messages_for_envelope_prompt(
        messages,
        image_ref_map={"pano_t10": "@attachments/pano_t10.png"},
    )
    assert "[USER]" in text
    assert "image_id=pano_t10 ref=@attachments/pano_t10.png caption=主战场全景" in text
    assert "call_id=call_a tool_name=inspect_map_view" in text
    assert "[TOOL tool_call_id=call_a tool_name=inspect_map_view]" in text
    assert "[已折叠历史局部图 zoom_old：山口北侧发现 2 支敌方矛兵]" in text


def test_unpack_envelope_valid_call_tools_and_final_answer() -> None:
    """交接样例：验证合法 CALL_TOOLS（含 Markdown 围栏与多工具）及 FINAL_ANSWER 终稿校验。"""
    tools = _sample_tools()

    # 样例 A：同批多工具 CALL_TOOLS
    raw_tool_step = (
        "先收集视野与单位数据。\n```json\n"
        + json.dumps(
            {
                "step_action": "CALL_TOOLS",
                "reasoning_brief": "需要查看山口局部图并核实 U1 血量",
                "tool_calls": [
                    {
                        "tool_name": "inspect_map_view",
                        "arguments": {"center_x": 14, "center_y": 9, "radius": 4},
                    },
                    {
                        "call_id": "custom_u1",
                        "tool_name": "query_units_tactical",
                        "arguments": {"unit_refs": ["U1"]},
                    },
                ],
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    stop_reason, calls, parsed, data = unpack_envelope_to_response_parts(
        raw_tool_step,
        tools,
        _SampleFinalDecision,
        provider_id="agy:default",
    )
    assert stop_reason == "TOOL_CALLS"
    assert parsed is None and data is None
    assert len(calls) == 2
    assert calls[0].call_id == "env_call_1"
    assert calls[0].tool_name == "inspect_map_view"
    assert calls[0].arguments == {"center_x": 14, "center_y": 9, "radius": 4}
    assert calls[1].call_id == "custom_u1"

    # 样例 B：FINAL_ANSWER + Pydantic 终稿强校验
    raw_final_step = json.dumps(
        {
            "step_action": "FINAL_ANSWER",
            "reasoning_brief": "情报齐备，输出本回合建议",
            "final_answer": {
                "summary": "弓箭手后撤至丘陵防线",
                "priority_target": {"x": 14, "y": 9},
                "confidence": 0.92,
            },
        },
        ensure_ascii=False,
    )
    stop_reason2, calls2, parsed2, data2 = unpack_envelope_to_response_parts(
        raw_final_step,
        tools,
        _SampleFinalDecision,
        provider_id="agy:default",
    )
    assert stop_reason2 == "END_TURN"
    assert calls2 == []
    assert isinstance(parsed2, _SampleFinalDecision)
    assert parsed2.priority_target.x == 14
    assert data2 == {
        "summary": "弓箭手后撤至丘陵防线",
        "priority_target": {"x": 14, "y": 9},
        "confidence": 0.92,
    }


@pytest.mark.parametrize(
    ("case_name", "raw_text", "tools_override"),
    [
        (
            "truncated_tool_call_unclosed_json",
            '{"step_action":"CALL_TOOLS","reasoning_brief":"截断","tool_calls":[{"tool_name":"inspect_map_view","arguments":{"center_x":14',
            None,
        ),
        (
            "invalid_step_action",
            '{"step_action":"THINK_MORE","reasoning_brief":"非法动作"}',
            None,
        ),
        (
            "unknown_extra_top_key",
            '{"step_action":"FINAL_ANSWER","reasoning_brief":"x","final_answer":{"summary":"ok","priority_target":{"x":1,"y":2},"confidence":0.5},"rogue":1}',
            None,
        ),
        (
            "call_tools_empty_list",
            '{"step_action":"CALL_TOOLS","reasoning_brief":"空调用","tool_calls":[]}',
            None,
        ),
        (
            "call_tools_unknown_tool_name",
            '{"step_action":"CALL_TOOLS","reasoning_brief":"越权工具","tool_calls":[{"tool_name":"declare_war_directly","arguments":{}}]}',
            None,
        ),
        (
            "call_tools_arguments_not_dict",
            '{"step_action":"CALL_TOOLS","reasoning_brief":"破损字符串参数","tool_calls":[{"tool_name":"inspect_map_view","arguments":"{\\"center_x\\":1"}]}',
            None,
        ),
        (
            "call_tools_when_no_tools_allowed",
            '{"step_action":"CALL_TOOLS","reasoning_brief":"无工具","tool_calls":[{"tool_name":"inspect_map_view","arguments":{}}]}',
            [],
        ),
        (
            "call_tools_with_conflicting_final_answer",
            '{"step_action":"CALL_TOOLS","reasoning_brief":"冲突","tool_calls":[{"tool_name":"inspect_map_view","arguments":{"center_x":1,"center_y":2}}],"final_answer":{"summary":"x","priority_target":{"x":1,"y":2},"confidence":0.5}}',
            None,
        ),
        (
            "final_answer_with_conflicting_tool_calls",
            '{"step_action":"FINAL_ANSWER","reasoning_brief":"冲突","tool_calls":[{"tool_name":"inspect_map_view","arguments":{}}],"final_answer":{"summary":"x","priority_target":{"x":1,"y":2},"confidence":0.5}}',
            None,
        ),
        (
            "final_answer_missing",
            '{"step_action":"FINAL_ANSWER","reasoning_brief":"缺少终稿"}',
            None,
        ),
        (
            "final_answer_pydantic_validation_error",
            '{"step_action":"FINAL_ANSWER","reasoning_brief":"置信度越界","final_answer":{"summary":"ok","priority_target":{"x":1,"y":2},"confidence":1.8}}',
            None,
        ),
    ],
)
def test_unpack_envelope_rejects_illegal_and_truncated_payloads(
    case_name: str,
    raw_text: str,
    tools_override: list[ToolSpecDTO] | None,
) -> None:
    """校验所有截断、越权、冲突与 Schema 违规信封均抛出 StructuredOutputError。"""
    active_tools = _sample_tools() if tools_override is None else tools_override
    with pytest.raises(StructuredOutputError, match=".") as exc_info:
        unpack_envelope_to_response_parts(
            raw_text,
            active_tools,
            _SampleFinalDecision,
            provider_id="agy:default",
        )
    assert exc_info.value.code == "STRUCTURED_OUTPUT_INVALID", f"用例 {case_name} 错误码异常"


def test_unpack_envelope_error_redacts_secrets() -> None:
    """校验非法信封异常预览自动脱敏敏感凭证。"""
    raw_with_secret = "not json sk-supersecretvalue123456"
    with pytest.raises(StructuredOutputError) as exc_info:
        unpack_envelope_to_response_parts(raw_with_secret, _sample_tools(), _SampleFinalDecision)
    assert "sk-supersecretvalue123456" not in exc_info.value.raw_preview
    assert REDACTED_PLACEHOLDER in exc_info.value.raw_preview


def test_stage1_files_ast_isolation_redline() -> None:
    """静态 AST 核验 `tool_envelope.py` 与 `gateway.py` 禁止导入 `mcp_server`/`orchestrator`/`openai`/`httpx`。"""
    banned_submods = ("mcp_server", "orchestrator", "openai", "httpx")
    for rel in ("llm_gateway/tool_envelope.py", "llm_gateway/base.py", "llm_gateway/gateway.py"):
        file_path = SRC_ROOT / rel
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not any(b in alias.name for b in banned_submods), f"{rel} 违规导入 {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not any(b in mod for b in banned_submods), f"{rel} 违规从 {mod} 导入"
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                raise AssertionError(f"{rel} 禁止调用 print()")

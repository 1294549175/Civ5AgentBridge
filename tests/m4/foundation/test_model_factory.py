"""M4-Pkg4 S4 阶段 `ModelFactory` 与 `ManagedLlmCancelScope` 单元测试套件。

模块职责：
    完整覆盖冻结版 `M4-Pkg4验收要求.md` 中的 `AC-06`、`AC-07`、`AC-08` 全部刚性子条款：
    - `AC-06`：端口逐符号签名对齐、`ModelFactoryConfig`/入参校验、KV-Cache 静态前缀顺序与
      记忆块置顶、MCP 强制隔离、`ImageRef` 延迟读盘与缺失拦截、超上下文预算一次性 LLM 摘要折叠
      （含多工具配对链保护、不可折叠部分超预算严禁二次循环、前序为空跳过）、无损响应映射与
      真实 `OrchestratorEventDTO(LLM_STREAM_CHUNK)` 事件封套转发及异常隔离；
    - `AC-07`：取消句柄绑定/解绑与单活约束、跨线程 100ms 内派发与慢速 Provider 延迟清理、
      可终止独立子进程“绑定前已取消”无死锁回归、摘要与主推理两阶段对称双路径取消屏障
      （含清理抛错脱敏且优先传播 `CancelledError`、事件循环零未脱敏异常泄露）、非所属线程边界、
      `Civ5LlmError` 严格快速失败及 `aclose()` 共享排空/等待者取消/Kev 对称取消/异常隔离/已关闭网关拦截；
    - `AC-08`：M4 三角色路由映射与原子热切换、`evaluate_kev` 分支 A 溢出安全确定性评估桩
      （含 `10**400`/`-10**400`/`1e308`/`-1e308`/纯非数值/同分字典序破平/全 FORBIDDEN 选 None）、
      分支 B 真实网关多 Profile 形态、确定性屏障并发热切单次 `router.resolve` 锁定入口副本与
      `StructuredOutputError` 全失败契约。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import copy
import inspect
import json
import logging
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

import pytest

from civ5_agent_console.llm_gateway import (
    BaseLLMProvider,
    CustomProfileConfig,
    LLMGateway,
    LLMGenerateRequest,
    LlmConfigError,
    LlmGatewayConfig,
    MockProfileConfig,
    ProviderRegistry,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StreamEventCallback,
    StructuredOutputError,
)
from civ5_agent_console.orchestrator.foundation import (
    ManagedLlmCancelScope,
    MediaAssetStore,
    ModelFactory,
    ModelFactoryConfig,
)
from civ5_agent_console.orchestrator.foundation.model_factory import (
    FOLD_SUMMARY_PROMPT,
    KEV_EVAL_SYSTEM_PROMPT,
    STATIC_PREFIX_SEPARATOR,
)
from civ5_agent_console.orchestrator.ports import (
    LlmCancelScopePort,
    MediaAssetNotFoundError,
    ModelFactoryPort,
    OrchestratorConfigError,
    OrchestratorEventSinkPort,
    RuntimeControlPort,
)
from civ5_agent_console.schemas.events import (
    LlmStreamChunkPayloadDTO,
    OrchestratorEventDTO,
    OrchestratorEventTypeEnum,
)
from civ5_agent_console.schemas.jev import (
    ActionRankTierEnum,
    EscalationLevelEnum,
    KevActionCandidateInputDTO,
    KevEvalRequestDTO,
    KevEvalResultDTO,
    KevScoredActionDTO,
    KevTaskTypeEnum,
    M4ModelRoleEnum,
)
from civ5_agent_console.schemas.llm import (
    LLMMessageDTO,
    LLMResponse,
    LLMResponseMeta,
    ProviderCapabilities,
    ProviderHealthDTO,
    RoleTier,
    RouteTargetDTO,
    StopReasonEnum,
    StreamEvent,
    TokenUsageDTO,
    ToolCallDTO,
    ToolSpecDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    AutonomyModeEnum,
    GraphMessageRecordDTO,
    MapViewportSpecDTO,
    ModelStepOutcomeDTO,
)

# 合法最小 PNG 字节流（含标准 8 字节 PNG 魔数与 IHDR/IEND 占位）
_VALID_PNG_BYTES: bytes = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


# =============================================================================
# 局部测试替身与辅助构造器（严格限定在本文件内，严禁创建 tests/m4/fakes/）
# =============================================================================


class _FakeRuntimeControl:
    """局部测试用 `RuntimeControlPort` 替身，记录取消作用域绑定历史并支持故障注入。"""

    def __init__(
        self,
        *,
        on_bind: Callable[[LlmCancelScopePort | None], None] | None = None,
        fail_on_non_none_bind: Exception | None = None,
    ) -> None:
        self.bound_history: list[LlmCancelScopePort | None] = []
        self.current_scope: LlmCancelScopePort | None = None
        self._on_bind = on_bind
        self._fail_on_non_none_bind = fail_on_non_none_bind

    def get_autonomy_mode(self) -> AutonomyModeEnum:
        return AutonomyModeEnum.FULL_AUTO

    def get_delegation_goal(self) -> Any:
        return None

    def peek_interjection(self) -> Any:
        return None

    def consume_interjection(self) -> Any:
        return None

    def bind_llm_cancel_scope(self, scope: LlmCancelScopePort | None) -> None:
        if scope is not None and self._fail_on_non_none_bind is not None:
            exc = self._fail_on_non_none_bind
            self._fail_on_non_none_bind = None
            raise exc
        self.current_scope = scope
        self.bound_history.append(scope)
        if self._on_bind is not None:
            self._on_bind(scope)


class _FakeEventSink:
    """局部测试用 `OrchestratorEventSinkPort` 替身，记录下行事件封套并支持异常注入。"""

    def __init__(self, *, fail_with: Exception | None = None) -> None:
        self.events: list[OrchestratorEventDTO] = []
        self.fail_with = fail_with

    async def emit_event(self, event: OrchestratorEventDTO) -> None:
        self.events.append(event)
        if self.fail_with is not None:
            raise self.fail_with


def _make_llm_response(
    *,
    role_tier: RoleTier = "TIER1_ADVISOR",
    profile_id: str = "test:primary",
    provider_type: str = "test_custom",
    text: str = "ok",
    thinking_log: str = "",
    tool_calls: list[ToolCallDTO] | None = None,
    stop_reason: StopReasonEnum = "END_TURN",
    usage: TokenUsageDTO | None = None,
    latency_ms: int = 12,
    parsed_model: Any = None,
    backend_used: str | None = None,
) -> LLMResponse[Any]:
    """构造测试用真实 `LLMResponse` 对象。"""
    resolved_backend = backend_used or profile_id
    return LLMResponse(
        text=text,
        parsed_model=parsed_model,
        thinking_log=thinking_log,
        backend_used=resolved_backend,
        latency_ms=latency_ms,
        tool_calls=tool_calls or [],
        stop_reason=stop_reason,
        meta=LLMResponseMeta(
            role_tier=role_tier,
            provider_type=provider_type,
            profile_id=profile_id,
            backend_used=resolved_backend,
            latency_ms=latency_ms,
            usage=usage or TokenUsageDTO(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        ),
    )


_ProviderHandler = Callable[
    [LLMGenerateRequest[Any], StreamEventCallback | None],
    Awaitable[LLMResponse[Any]],
]


class _RecordingProvider(BaseLLMProvider):
    """局部测试用自定义 `BaseLLMProvider`，捕获完整出站请求并支持异步屏障/取消模拟。"""

    def __init__(
        self,
        profile_id: str,
        *,
        provider_type: str = "test_custom",
        handler: _ProviderHandler | None = None,
    ) -> None:
        self._profile_id = profile_id
        self._provider_type = provider_type
        self._handler = handler
        self.requests: list[LLMGenerateRequest[Any]] = []
        self.aclose_count: int = 0

    @property
    def profile_id(self) -> str:
        return self._profile_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_type=self._provider_type,
            supports_streaming=True,
            supports_thinking_stream=True,
            supports_conversation_resume=False,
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
        self.requests.append(request)
        if self._handler is not None:
            return await self._handler(request, on_stream_event)
        return _make_llm_response(
            role_tier=request.role_tier,
            profile_id=self._profile_id,
            provider_type=self._provider_type,
            text=f"reply:{request.call_tag or 'main'}",
        )

    async def health_check(self, timeout_sec: float = 10.0) -> ProviderHealthDTO:
        return ProviderHealthDTO(
            profile_id=self._profile_id,
            provider_type=self._provider_type,
            available=True,
            latency_ms=1,
            detail="ok",
        )

    async def aclose(self) -> None:
        self.aclose_count += 1


def _build_gateway_with_providers(
    tmp_path: Path,
    providers: dict[str, _RecordingProvider],
    *,
    tier_routes: dict[RoleTier, RouteTargetDTO] | None = None,
    include_mock: bool = True,
    factory_call_counter: list[str] | None = None,
) -> LLMGateway:
    """构造 100% 离线、使用自定义 Provider 的真实 `LLMGateway` 实例。"""
    profiles: dict[str, Any] = {}
    if include_mock:
        profiles["mock:deterministic"] = MockProfileConfig(profile_id="mock:deterministic")
    for pid, prov in providers.items():
        profiles[pid] = CustomProfileConfig(profile_id=pid, provider_type=prov.capabilities.provider_type)

    default_pid = next(iter(providers.keys()), "mock:deterministic")
    routes: dict[RoleTier, RouteTargetDTO] = (
        dict(tier_routes)
        if tier_routes is not None
        else {
            "TIER1_ADVISOR": RouteTargetDTO(profile_id=default_pid),
            "TIER2_CHIEF": RouteTargetDTO(profile_id=default_pid),
            "TIER3_EXECUTOR": RouteTargetDTO(profile_id="mock:deterministic" if include_mock else default_pid),
            "JEV_COLDSTART": RouteTargetDTO(profile_id="mock:deterministic" if include_mock else default_pid),
        }
    )

    cfg = LlmGatewayConfig(
        profiles=profiles,
        tier_routes=routes,
        workspace_root=tmp_path / "llm_ws",
    )
    registry = ProviderRegistry()
    registered_types: set[str] = set()
    for prov in providers.values():
        ptype = prov.capabilities.provider_type
        if ptype not in registered_types:
            registered_types.add(ptype)

            def _make_factory() -> Callable[[Any, LlmGatewayConfig], BaseLLMProvider]:
                def _factory(profile: Any, _gw_cfg: LlmGatewayConfig) -> BaseLLMProvider:
                    if factory_call_counter is not None:
                        factory_call_counter.append(profile.profile_id)
                    return providers[profile.profile_id]

                return _factory

            registry.register(ptype, _make_factory())

    return LLMGateway(cfg, registry=registry)


def _make_action_rank_request(
    candidates: list[KevActionCandidateInputDTO] | None = None,
) -> KevEvalRequestDTO:
    """构造测试用合法 `ACTION_RANK` 判别请求。"""
    return KevEvalRequestDTO(
        task_type=KevTaskTypeEnum.ACTION_RANK,
        game_id="game_kev",
        turn_number=10,
        unit_ref="U1",
        task_id="task_kev_1",
        candidates=candidates
        or [
            KevActionCandidateInputDTO(
                candidate_id="cand_a",
                action_type="MOVE",
                target_coord=(4, 5),
                features={"metric_1": 80, "metric_2": 0.5},
            ),
            KevActionCandidateInputDTO(
                candidate_id="cand_b",
                action_type="FORTIFY",
                features={"metric_1": 20, "metric_2": 0.1},
            ),
        ],
        context_hint="rank_test",
    )


def _make_escalation_request(
    features: dict[str, Any] | None = None,
) -> KevEvalRequestDTO:
    """构造测试用合法 `STEP_ESCALATION` 判别请求。"""
    return KevEvalRequestDTO(
        task_type=KevTaskTypeEnum.STEP_ESCALATION,
        game_id="game_kev",
        turn_number=10,
        unit_ref=101,
        task_id="task_kev_2",
        escalation_features=features if features is not None else {"delta_ratio": -0.1, "alert_flag": False},
        context_hint="escalation_test",
    )


# =============================================================================
# 一、 端口契约、配置与入参校验（AC-06.1）
# =============================================================================


class TestModelFactoryContractAndConfig:
    """核验 `ModelFactory` / `ManagedLlmCancelScope` 逐符号协议对齐与非法配置/入参拦截。"""

    def test_port_protocol_exact_signature_alignment(self, tmp_path: Path) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        gateway = _build_gateway_with_providers(tmp_path, {})
        factory = ModelFactory(media_store=media_store, gateway=gateway)
        assert isinstance(factory, ModelFactoryPort)

        expected_methods: tuple[tuple[str, bool], ...] = (
            ("generate_step", True),
            ("evaluate_kev", True),
            ("switch_role_model", False),
            ("get_routing_snapshot", False),
            ("aclose", True),
        )
        for method_name, is_async in expected_methods:
            port_fn = getattr(ModelFactoryPort, method_name)
            impl_fn = getattr(ModelFactory, method_name)
            assert inspect.iscoroutinefunction(impl_fn) is is_async
            assert inspect.signature(impl_fn) == inspect.signature(port_fn)

        loop = asyncio.new_event_loop()
        try:
            scope = ManagedLlmCancelScope(loop=loop)
            assert isinstance(scope, LlmCancelScopePort)
            assert inspect.signature(ManagedLlmCancelScope.cancel) == inspect.signature(LlmCancelScopePort.cancel)
            assert isinstance(ManagedLlmCancelScope.is_cancelled, property)
            assert isinstance(ManagedLlmCancelScope.cancel_reason, property)
            assert not inspect.iscoroutinefunction(ManagedLlmCancelScope.cancel)
        finally:
            loop.close()

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"context_char_budget": True},
            {"context_char_budget": False},
            {"context_char_budget": 0},
            {"context_char_budget": -10},
            {"context_char_budget": 100.0},
            {"fold_keep_tail_messages": True},
            {"fold_keep_tail_messages": 0},
            {"fold_keep_tail_messages": -1},
            {"fold_summary_timeout_sec": True},
            {"fold_summary_timeout_sec": 0},
            {"fold_summary_timeout_sec": -1.5},
            {"fold_summary_timeout_sec": float("nan")},
            {"fold_summary_timeout_sec": float("inf")},
            {"fold_summary_timeout_sec": float("-inf")},
            {"fold_summary_timeout_sec": 10**400},
            {"kev_eval_timeout_sec": False},
            {"kev_eval_timeout_sec": 0.0},
            {"kev_eval_timeout_sec": -0.1},
            {"kev_eval_timeout_sec": float("nan")},
            {"kev_eval_timeout_sec": float("inf")},
        ],
    )
    def test_config_invalid_parameters_rejected(self, kwargs: dict[str, Any]) -> None:
        with pytest.raises(OrchestratorConfigError):
            ModelFactoryConfig(**kwargs)

    def test_constructor_invalid_dependencies_rejected(self, tmp_path: Path) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        gateway = _build_gateway_with_providers(tmp_path, {})

        with pytest.raises(OrchestratorConfigError):
            ModelFactory(media_store=object())  # type: ignore[arg-type]
        with pytest.raises(OrchestratorConfigError):
            ModelFactory(media_store=media_store, gateway="not_a_gateway")  # type: ignore[arg-type]
        with pytest.raises(OrchestratorConfigError):
            ModelFactory(media_store=media_store, gateway=gateway, runtime_ctrl=object())  # type: ignore[arg-type]
        with pytest.raises(OrchestratorConfigError):
            ModelFactory(media_store=media_store, gateway=gateway, event_sink=object())  # type: ignore[arg-type]
        with pytest.raises(OrchestratorConfigError):
            ModelFactory(media_store=media_store, gateway=gateway, config="bad")  # type: ignore[arg-type]

        with pytest.raises(OrchestratorConfigError):
            ManagedLlmCancelScope(loop="not_a_loop")  # type: ignore[arg-type]

    @pytest.mark.asyncio
    async def test_generate_step_invalid_arguments_rejected(self, tmp_path: Path) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        provider = _RecordingProvider("test:primary")
        gateway = _build_gateway_with_providers(tmp_path, {"test:primary": provider})
        factory = ModelFactory(media_store=media_store, gateway=gateway)

        valid_msg = [GraphMessageRecordDTO(role="user", content="hello")]
        try:
            # 不可哈希 role、非法角色字符串、非字符串 role
            for bad_role in (["TIER1_ADVISOR"], {"role": "TIER1_ADVISOR"}, "JEV_COLDSTART", "UNKNOWN", 123):
                with pytest.raises(OrchestratorConfigError):
                    await factory.generate_step(
                        bad_role,  # type: ignore[arg-type]
                        ["block1"],
                        "mem",
                        valid_msg,
                        [],
                        workspace_scope="ws_1",
                        task_id="t_1",
                    )

            # 空 messages
            with pytest.raises(OrchestratorConfigError):
                await factory.generate_step(
                    "TIER1_ADVISOR",
                    ["block1"],
                    "mem",
                    [],
                    [],
                    workspace_scope="ws_1",
                    task_id="t_1",
                )

            # 非法 timeout_sec
            for bad_timeout in (True, 0, -5.0, float("nan"), float("inf")):
                with pytest.raises(OrchestratorConfigError):
                    await factory.generate_step(
                        "TIER1_ADVISOR",
                        ["block1"],
                        "mem",
                        valid_msg,
                        [],
                        workspace_scope="ws_1",
                        task_id="t_1",
                        timeout_sec=bad_timeout,
                    )

            assert len(provider.requests) == 0
        finally:
            await factory.aclose()


# =============================================================================
# 二、 前缀锚定、延迟读图、一次性 LLM 摘要折叠、响应映射与事件封套（AC-06.2 ~ AC-06.5）
# =============================================================================


class TestModelFactoryPrefixMediaFoldingAndEvents:
    """核验 KV-Cache 前缀锚定、延迟读图、一次性摘要折叠与真实事件封套转发。"""

    @pytest.mark.asyncio
    async def test_prefix_order_memory_block_tool_preservation_and_mcp_isolation(
        self, tmp_path: Path
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        provider = _RecordingProvider("test:primary")
        gateway = _build_gateway_with_providers(tmp_path, {"test:primary": provider})
        factory = ModelFactory(media_store=media_store, gateway=gateway)

        tc = ToolCallDTO(
            call_id="call_001",
            tool_name="inspect_region",
            arguments={"x": 3, "y": 4},
            raw_arguments_json='{"x":3,"y":4}',
        )
        original_messages = [
            GraphMessageRecordDTO(role="user", content="请侦察坐标(3,4)"),
            GraphMessageRecordDTO(role="assistant", content="正在调用工具", tool_calls=[tc]),
            GraphMessageRecordDTO(
                role="tool",
                content='{"status":"ok"}',
                tool_call_id="call_001",
                tool_name="inspect_region",
            ),
        ]
        snapshot_before = copy.deepcopy(original_messages)
        tool_specs = [ToolSpecDTO(name="inspect_region", description="只读侦察")]

        try:
            outcome = await factory.generate_step(
                "TIER2_CHIEF",
                ["[STATIC_1] 角色宪章", "[STATIC_2] 工具约束", "[STATIC_3] 输出规范"],
                "[MEMORY_BLOCK] 上回合交接摘要",
                original_messages,
                tool_specs,
                workspace_scope="game_alpha:turn_0005",
                task_id="tier2_step_01",
                timeout_sec=45.0,
            )

            assert outcome.cancelled is False
            assert outcome.folded_messages is None
            # 输入列表与内容绝不被原地改写
            assert original_messages == snapshot_before
            assert len(provider.requests) == 1

            req = provider.requests[0]
            assert req.role_tier == "TIER2_CHIEF"
            assert req.system_prompt == STATIC_PREFIX_SEPARATOR.join(
                ["[STATIC_1] 角色宪章", "[STATIC_2] 工具约束", "[STATIC_3] 输出规范"]
            )
            assert req.allow_mcp_tools is False
            assert req.force_disable_mcp is True
            assert req.workspace_scope == "game_alpha:turn_0005"
            assert req.task_id == "tier2_step_01"
            assert req.timeout_sec == 45.0
            assert [t.name for t in req.tools] == ["inspect_region"]

            # memory_block 置顶为首条 user 消息，后续消息及工具字段完整无损
            assert len(req.messages) == 4
            assert req.messages[0] == LLMMessageDTO(role="user", content="[MEMORY_BLOCK] 上回合交接摘要")
            assert req.messages[1].role == "user" and req.messages[1].content == "请侦察坐标(3,4)"
            assert req.messages[2].role == "assistant" and req.messages[2].tool_calls == [tc]
            assert req.messages[3].role == "tool"
            assert req.messages[3].tool_call_id == "call_001"
            assert req.messages[3].tool_name == "inspect_region"
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    async def test_lazy_image_resolution_and_missing_asset_blocks_llm(self, tmp_path: Path) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        ref = await media_store.put_png(
            "game_img",
            3,
            _VALID_PNG_BYTES,
            MapViewportSpecDTO(center_x=10, center_y=10, radius=6),
            [],
        )
        expected_path = media_store.resolve_local_path(ref.image_ref_id)

        provider = _RecordingProvider("test:vision")
        gateway = _build_gateway_with_providers(tmp_path, {"test:vision": provider})
        factory = ModelFactory(media_store=media_store, gateway=gateway)

        try:
            # 正常延迟读盘：构造 ImageAttachmentDTO(mime_type="image/png", local_path=str(...))
            await factory.generate_step(
                "TIER1_ADVISOR",
                ["sys"],
                "mem",
                [GraphMessageRecordDTO(role="user", content="看图分析", image_ref_ids=[ref.image_ref_id])],
                [],
                workspace_scope="ws_img",
                task_id="task_img_ok",
            )
            assert len(provider.requests) == 1
            sent_msg = provider.requests[0].messages[1]
            assert len(sent_msg.images) == 1
            att = sent_msg.images[0]
            assert att.image_id == ref.image_ref_id
            assert att.mime_type == "image/png"
            assert att.local_path == str(expected_path)
            assert att.base64_data is None

            # 缺失图片立即抛 MediaAssetNotFoundError，且主 LLM 调用次数严格不增加
            provider.requests.clear()
            with pytest.raises(MediaAssetNotFoundError) as exc_info:
                await factory.generate_step(
                    "TIER1_ADVISOR",
                    ["sys"],
                    "mem",
                    [GraphMessageRecordDTO(role="user", content="看缺图", image_ref_ids=["img_t0003_missing0001"])],
                    [],
                    workspace_scope="ws_img",
                    task_id="task_img_miss",
                )
            assert exc_info.value.image_ref_id == "img_t0003_missing0001"
            assert len(provider.requests) == 0
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    async def test_context_folding_not_triggered_under_budget(self, tmp_path: Path) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        provider = _RecordingProvider("test:primary")
        gateway = _build_gateway_with_providers(tmp_path, {"test:primary": provider})
        factory = ModelFactory(
            media_store=media_store,
            gateway=gateway,
            config=ModelFactoryConfig(context_char_budget=10_000, fold_keep_tail_messages=2),
        )
        try:
            outcome = await factory.generate_step(
                "TIER1_ADVISOR",
                ["prefix"],
                "mem",
                [
                    GraphMessageRecordDTO(role="user", content="m1"),
                    GraphMessageRecordDTO(role="assistant", content="m2"),
                    GraphMessageRecordDTO(role="user", content="m3"),
                ],
                [],
                workspace_scope="ws_budget",
                task_id="t_under",
            )
            assert outcome.folded_messages is None
            assert len(provider.requests) == 1
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    async def test_context_folding_once_with_tool_chain_protection_and_image_placeholder(
        self, tmp_path: Path
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        tail_img_ref = await media_store.put_png(
            "game_fold",
            4,
            _VALID_PNG_BYTES,
            MapViewportSpecDTO(center_x=5, center_y=6, radius=4),
            [],
        )

        async def _handler(
            req: LLMGenerateRequest[Any],
            _cb: StreamEventCallback | None,
        ) -> LLMResponse[Any]:
            if req.call_tag and req.call_tag.endswith(":fold_summary"):
                return _make_llm_response(
                    role_tier=req.role_tier,
                    profile_id="test:primary",
                    text="压缩后的前序关键结论",
                )
            return _make_llm_response(
                role_tier=req.role_tier,
                profile_id="test:primary",
                text="主推理最终回答",
            )

        provider = _RecordingProvider("test:primary", handler=_handler)
        gateway = _build_gateway_with_providers(tmp_path, {"test:primary": provider})
        cfg = ModelFactoryConfig(
            context_char_budget=260,
            fold_keep_tail_messages=2,
            fold_summary_timeout_sec=17.5,
        )
        factory = ModelFactory(media_store=media_store, gateway=gateway, config=cfg)

        tc1 = ToolCallDTO(call_id="c_pair_1", tool_name="tool_a", arguments={"k": 1}, raw_arguments_json='{"k":1}')
        tc2 = ToolCallDTO(call_id="c_pair_2", tool_name="tool_b", arguments={"k": 2}, raw_arguments_json='{"k":2}')
        messages = [
            # 前序可折叠段：携带未落盘图片 ID，验证折叠段以纯文本占位且绝不触发读盘
            GraphMessageRecordDTO(
                role="user",
                content="早先对话内容 " + ("A" * 180),
                image_ref_ids=["img_t0001_folded_only_never_read"],
            ),
            GraphMessageRecordDTO(role="assistant", content="早先回复 " + ("B" * 120)),
            # 尾部受保护多工具调用配对链（keep_tail=2 初始切在 tool c_pair_1，须回溯至 assistant）
            GraphMessageRecordDTO(role="assistant", content="发起双工具调用", tool_calls=[tc1, tc2]),
            GraphMessageRecordDTO(role="tool", content="结果1", tool_call_id="c_pair_1", tool_name="tool_a"),
            GraphMessageRecordDTO(
                role="tool",
                content="结果2",
                tool_call_id="c_pair_2",
                tool_name="tool_b",
                image_ref_ids=[tail_img_ref.image_ref_id],
            ),
        ]

        try:
            outcome = await factory.generate_step(
                "TIER1_ADVISOR",
                ["STATIC_PREFIX"],
                "MEM_BLOCK",
                messages,
                [],
                workspace_scope="ws_fold",
                task_id="task_fold_1",
                timeout_sec=60.0,
            )

            # 恰好 1 次摘要折叠 + 1 次主推理
            assert len(provider.requests) == 2
            fold_req, main_req = provider.requests[0], provider.requests[1]

            # 摘要请求契约：纯文本占位图像、MCP 隔离、透传 workspace_scope/task_id、超时为 fold_summary_timeout_sec
            assert fold_req.system_prompt == FOLD_SUMMARY_PROMPT
            assert fold_req.allow_mcp_tools is False
            assert fold_req.force_disable_mcp is True
            assert fold_req.workspace_scope == "ws_fold"
            assert fold_req.task_id == "task_fold_1"
            assert fold_req.timeout_sec == 17.5
            assert fold_req.images == ()
            assert "[历史图像引用: img_t0001_folded_only_never_read]" in fold_req.prompt

            # folded_messages 包含摘要首条 + 完整未截断的 assistant -> tool1 -> tool2 配对链
            assert outcome.folded_messages is not None
            assert len(outcome.folded_messages) == 4
            assert outcome.folded_messages[0].role == "user"
            assert outcome.folded_messages[0].content == "[历史对话摘要]\n压缩后的前序关键结论"
            assert outcome.folded_messages[1].role == "assistant"
            assert [c.call_id for c in outcome.folded_messages[1].tool_calls] == ["c_pair_1", "c_pair_2"]
            assert outcome.folded_messages[2].tool_call_id == "c_pair_1"
            assert outcome.folded_messages[3].tool_call_id == "c_pair_2"

            # 主推理出站消息使用 folded_messages 且仅解析尾段有效图片
            assert main_req.timeout_sec == 60.0
            assert main_req.allow_mcp_tools is False
            assert main_req.force_disable_mcp is True
            assert len(main_req.messages) == 5  # memory_block + 4 folded_messages
            assert main_req.messages[1].content == "[历史对话摘要]\n压缩后的前序关键结论"
            assert len(main_req.messages[4].images) == 1
            assert main_req.messages[4].images[0].image_id == tail_img_ref.image_ref_id
            assert outcome.content == "主推理最终回答"
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    async def test_context_folding_unfoldable_over_budget_still_folds_once_no_loop(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        provider = _RecordingProvider("test:primary")
        gateway = _build_gateway_with_providers(tmp_path, {"test:primary": provider})
        factory = ModelFactory(
            media_store=media_store,
            gateway=gateway,
            config=ModelFactoryConfig(context_char_budget=120, fold_keep_tail_messages=1),
        )
        try:
            with caplog.at_level(logging.WARNING):
                outcome = await factory.generate_step(
                    "TIER1_ADVISOR",
                    ["X" * 200],  # 不可折叠的静态前缀自身已超过预算
                    "M" * 50,
                    [
                        GraphMessageRecordDTO(role="user", content="head_1"),
                        GraphMessageRecordDTO(role="assistant", content="head_2"),
                        GraphMessageRecordDTO(role="user", content="tail_only"),
                    ],
                    [],
                    workspace_scope="ws_once",
                    task_id="task_once",
                )
            # 触发恰好 1 次摘要 + 1 次主推理，严禁二次循环折叠
            assert len(provider.requests) == 2
            assert outcome.folded_messages is not None
            assert len(outcome.folded_messages) == 2
            assert any("严禁二次折叠" in rec.getMessage() for rec in caplog.records)
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    async def test_context_folding_skipped_when_head_empty(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        provider = _RecordingProvider("test:primary")
        gateway = _build_gateway_with_providers(tmp_path, {"test:primary": provider})
        factory = ModelFactory(
            media_store=media_store,
            gateway=gateway,
            config=ModelFactoryConfig(context_char_budget=50, fold_keep_tail_messages=2),
        )
        try:
            # 场景 1：消息条数 <= fold_keep_tail_messages
            with caplog.at_level(logging.WARNING):
                out1 = await factory.generate_step(
                    "TIER1_ADVISOR",
                    ["S" * 80],
                    "mem",
                    [
                        GraphMessageRecordDTO(role="user", content="u1"),
                        GraphMessageRecordDTO(role="assistant", content="a1"),
                    ],
                    [],
                    workspace_scope="ws_skip1",
                    task_id="t_skip1",
                )
            assert out1.folded_messages is None
            assert len(provider.requests) == 1

            # 场景 2：消息条数 > fold_keep_tail_messages，但受保护尾链覆盖全部消息（index 0 是配对 assistant）
            provider.requests.clear()
            tc = ToolCallDTO(call_id="c_all", tool_name="scan", arguments={}, raw_arguments_json="{}")
            out2 = await factory.generate_step(
                "TIER1_ADVISOR",
                ["S" * 80],
                "mem",
                [
                    GraphMessageRecordDTO(role="assistant", content="call_start", tool_calls=[tc]),
                    GraphMessageRecordDTO(role="user", content="mid_note"),
                    GraphMessageRecordDTO(role="tool", content="tool_res", tool_call_id="c_all", tool_name="scan"),
                ],
                [],
                workspace_scope="ws_skip2",
                task_id="t_skip2",
            )
            assert out2.folded_messages is None
            assert len(provider.requests) == 1
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    async def test_response_mapping_lossless_and_event_sink_envelope(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        expected_tc = ToolCallDTO(
            call_id="call_resp_1",
            tool_name="zoom_map",
            arguments={"radius": 3},
            raw_arguments_json='{"radius":3}',
        )
        expected_usage = TokenUsageDTO(
            prompt_tokens=123,
            completion_tokens=45,
            thinking_tokens=67,
            total_tokens=235,
        )

        async def _streaming_handler(
            req: LLMGenerateRequest[Any],
            on_stream_event: StreamEventCallback | None,
        ) -> LLMResponse[Any]:
            if on_stream_event is not None:
                await on_stream_event(
                    StreamEvent(
                        role_tier=req.role_tier,
                        chunk_type="THINKING",
                        content="思考片段",
                        provider_id="test:stream_prof",
                        seq=0,
                    )
                )
                await on_stream_event(
                    StreamEvent(
                        role_tier=req.role_tier,
                        chunk_type="TEXT",
                        content="正文片段",
                        provider_id="test:stream_prof",
                        seq=1,
                    )
                )
            return _make_llm_response(
                role_tier=req.role_tier,
                profile_id="test:stream_prof",
                text="完整回复文本",
                thinking_log="完整思考链",
                tool_calls=[expected_tc],
                stop_reason="TOOL_CALLS",
                usage=expected_usage,
                latency_ms=345,
            )

        provider = _RecordingProvider("test:stream_prof", handler=_streaming_handler)
        gateway = _build_gateway_with_providers(tmp_path, {"test:stream_prof": provider})
        sink = _FakeEventSink()
        factory = ModelFactory(media_store=media_store, gateway=gateway, event_sink=sink)

        try:
            # 连续执行 2 次推理，验证实例单调递增封套 seq 与每次请求重归 0 的 chunk_seq
            out1 = await factory.generate_step(
                "TIER1_ADVISOR",
                ["sys"],
                "mem",
                [GraphMessageRecordDTO(role="user", content="turn 1")],
                [],
                workspace_scope="ws_ev",
                task_id="t_ev_1",
            )
            assert out1.content == "完整回复文本"
            assert out1.thinking_content == "完整思考链"
            assert out1.tool_calls == [expected_tc]
            assert out1.stop_reason == "TOOL_CALLS"
            assert out1.usage == expected_usage
            assert out1.provider_id == "test:stream_prof"
            assert out1.cached_tokens == 0
            assert out1.latency_ms == 345

            await factory.generate_step(
                "TIER2_CHIEF",
                ["sys"],
                "mem",
                [GraphMessageRecordDTO(role="user", content="turn 2")],
                [],
                workspace_scope="ws_ev",
                task_id="t_ev_2",
            )

            assert len(sink.events) == 4
            assert [ev.seq for ev in sink.events] == [0, 1, 2, 3]
            for idx, ev in enumerate(sink.events):
                assert isinstance(ev, OrchestratorEventDTO)
                assert ev.event_id and not any(ch.isspace() for ch in ev.event_id)
                assert ev.timestamp_iso.endswith("Z")
                assert ev.event_type == OrchestratorEventTypeEnum.LLM_STREAM_CHUNK
                assert ev.is_critical_control is False
                assert isinstance(ev.payload, LlmStreamChunkPayloadDTO)
                assert ev.payload.chunk_seq == idx % 2
                assert ev.payload.provider_id == "test:stream_prof"
            assert sink.events[0].payload.role == M4ModelRoleEnum.TIER1_ADVISOR  # type: ignore[union-attr]
            assert sink.events[2].payload.role == M4ModelRoleEnum.TIER2_CHIEF  # type: ignore[union-attr]

            # emit_event 抛含敏感凭证异常被安全隔离记脱敏 warning，不中断主推理
            sink.fail_with = RuntimeError("sink down token=sk-supersecret12345678")
            with caplog.at_level(logging.WARNING):
                out3 = await factory.generate_step(
                    "TIER1_ADVISOR",
                    ["sys"],
                    "mem",
                    [GraphMessageRecordDTO(role="user", content="turn 3")],
                    [],
                    workspace_scope="ws_ev",
                    task_id="t_ev_3",
                )
            assert out3.content == "完整回复文本"
            warn_texts = [rec.getMessage() for rec in caplog.records if rec.levelno >= logging.WARNING]
            assert any("转发 LLM_STREAM_CHUNK 事件至 event_sink 失败" in msg for msg in warn_texts)
            assert all("sk-supersecret12345678" not in msg for msg in warn_texts)
        finally:
            await factory.aclose()

        # 未注入 event_sink 时安全空操作
        gateway2 = _build_gateway_with_providers(tmp_path, {"test:stream_prof": provider})
        factory_no_sink = ModelFactory(media_store=media_store, gateway=gateway2, event_sink=None)
        try:
            out_no_sink = await factory_no_sink.generate_step(
                "TIER1_ADVISOR",
                ["sys"],
                "mem",
                [GraphMessageRecordDTO(role="user", content="no sink")],
                [],
                workspace_scope="ws_nosink",
                task_id="t_nosink",
            )
            assert out_no_sink.content == "完整回复文本"
        finally:
            await factory_no_sink.aclose()


# =============================================================================
# 三、 可取消作用域、竞态防护、严格快速失败与生命周期（AC-07.1 ~ AC-07.4）
# =============================================================================


class TestModelFactoryCancellationAndLifecycle:
    """核验跨线程取消、两阶段对称取消屏障、独立子进程无死锁回归、快速失败与 `aclose()` 有序关闭。"""

    @pytest.mark.asyncio
    async def test_cancel_scope_binding_unbind_failure_isolation_and_single_active(
        self, tmp_path: Path
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        started = asyncio.Event()
        release = asyncio.Event()

        async def _blocking_handler(
            req: LLMGenerateRequest[Any],
            _cb: StreamEventCallback | None,
        ) -> LLMResponse[Any]:
            started.set()
            await release.wait()
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:primary", text="done")

        provider = _RecordingProvider("test:primary", handler=_blocking_handler)
        gateway = _build_gateway_with_providers(tmp_path, {"test:primary": provider})
        ctrl = _FakeRuntimeControl(fail_on_non_none_bind=RuntimeError("bind_failed_once"))
        factory = ModelFactory(media_store=media_store, gateway=gateway, runtime_ctrl=ctrl)

        try:
            # 1. bind_llm_cancel_scope(scope) 抛异常时不污染活跃状态、不误调用解绑、不阻塞后续请求
            with pytest.raises(RuntimeError, match="bind_failed_once"):
                await factory.generate_step(
                    "TIER1_ADVISOR",
                    ["sys"],
                    "mem",
                    [GraphMessageRecordDTO(role="user", content="fail bind")],
                    [],
                    workspace_scope="ws_bind",
                    task_id="t_bind_fail",
                )
            assert ctrl.bound_history == []
            assert factory._active_step_scope is None

            # 2. 正常绑定 + 同实例并发重入 generate_step 抛 OrchestratorConfigError + finally 必解绑 None
            first_task = asyncio.create_task(
                factory.generate_step(
                    "TIER1_ADVISOR",
                    ["sys"],
                    "mem",
                    [GraphMessageRecordDTO(role="user", content="first")],
                    [],
                    workspace_scope="ws_bind",
                    task_id="t_first",
                )
            )
            await asyncio.wait_for(started.wait(), timeout=2.0)
            assert isinstance(ctrl.current_scope, ManagedLlmCancelScope)

            with pytest.raises(OrchestratorConfigError, match="单活约束"):
                await factory.generate_step(
                    "TIER2_CHIEF",
                    ["sys"],
                    "mem",
                    [GraphMessageRecordDTO(role="user", content="second_reentrant")],
                    [],
                    workspace_scope="ws_bind",
                    task_id="t_second",
                )

            release.set()
            res = await first_task
            assert res.content == "done"
            assert ctrl.current_scope is None
            assert len(ctrl.bound_history) == 2
            assert isinstance(ctrl.bound_history[0], ManagedLlmCancelScope)
            assert ctrl.bound_history[1] is None
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    async def test_cross_thread_cancel_latency_under_100ms_and_slow_provider_cleanup(
        self, tmp_path: Path
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        in_provider = asyncio.Event()
        cancel_received_at: list[float] = []
        cleanup_finished = False

        async def _slow_cleanup_handler(
            req: LLMGenerateRequest[Any],
            _cb: StreamEventCallback | None,
        ) -> LLMResponse[Any]:
            nonlocal cleanup_finished
            in_provider.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                cancel_received_at.append(time.perf_counter())
                # 模拟慢速 Provider 延迟清理（约 180ms）
                await asyncio.sleep(0.18)
                cleanup_finished = True
                raise
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:slow", text="unreachable")

        provider = _RecordingProvider("test:slow", handler=_slow_cleanup_handler)
        gateway = _build_gateway_with_providers(tmp_path, {"test:slow": provider})
        ctrl = _FakeRuntimeControl()
        factory = ModelFactory(media_store=media_store, gateway=gateway, runtime_ctrl=ctrl)

        try:
            step_task = asyncio.create_task(
                factory.generate_step(
                    "TIER1_ADVISOR",
                    ["sys"],
                    "mem",
                    [GraphMessageRecordDTO(role="user", content="slow step")],
                    [],
                    workspace_scope="ws_slow",
                    task_id="t_slow",
                )
            )
            await asyncio.wait_for(in_provider.wait(), timeout=2.0)
            scope = ctrl.current_scope
            assert scope is not None

            cancel_dispatched_at: list[float] = []

            def _external_cancel_thread() -> None:
                cancel_dispatched_at.append(time.perf_counter())
                scope.cancel("URGENT_HUMAN_INTERJECTION")

            thread = threading.Thread(target=_external_cancel_thread)
            thread.start()
            thread.join(timeout=2.0)
            assert not thread.is_alive()

            outcome = await asyncio.wait_for(step_task, timeout=3.0)
            assert cleanup_finished is True
            assert outcome.cancelled is True
            assert outcome.cancel_reason == "URGENT_HUMAN_INTERJECTION"
            assert ctrl.current_scope is None
            assert ctrl.bound_history[-1] is None
            assert len(cancel_received_at) == 1
            dispatch_latency_ms = (cancel_received_at[0] - cancel_dispatched_at[0]) * 1000.0
            assert dispatch_latency_ms < 100.0, f"跨线程取消派发耗时过高: {dispatch_latency_ms:.2f}ms"
        finally:
            await factory.aclose()

    def test_pre_cancelled_bind_task_no_deadlock_in_subprocess(self) -> None:
        """在可终止独立子进程内验证“绑定前已取消”无锁重入死锁且 `Task.cancel()` 恰好调用 1 次。"""
        probe_code = (
            "import asyncio\n"
            "from civ5_agent_console.orchestrator.foundation import ManagedLlmCancelScope\n"
            "async def main():\n"
            "    loop = asyncio.get_running_loop()\n"
            "    scope = ManagedLlmCancelScope(loop=loop)\n"
            "    scope.cancel('PRE_CANCELLED')\n"
            "    task = asyncio.create_task(asyncio.sleep(10.0))\n"
            "    orig_cancel = task.cancel\n"
            "    calls = 0\n"
            "    def counting_cancel(*a, **kw):\n"
            "        nonlocal calls\n"
            "        calls += 1\n"
            "        return orig_cancel(*a, **kw)\n"
            "    task.cancel = counting_cancel\n"
            "    scope.bind_task(task)\n"
            "    # 重复触发 cancel() 绝不二次调用 task.cancel()\n"
            "    scope.cancel('SECOND')\n"
            "    scope.request_task_cancel_once(task)\n"
            "    try:\n"
            "        await task\n"
            "    except asyncio.CancelledError:\n"
            "        pass\n"
            "    scope.clear_task()\n"
            "    assert calls == 1, f'expected 1, got {calls}'\n"
            "    assert scope.cancel_reason == 'PRE_CANCELLED'\n"
            "    print('PRE_CANCEL_OK')\n"
            "asyncio.run(main())\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe_code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
        assert proc.returncode == 0, f"子进程失败: stdout={proc.stdout!r}, stderr={proc.stderr!r}"
        assert "PRE_CANCEL_OK" in proc.stdout

    @pytest.mark.asyncio
    async def test_gap_cancel_between_fold_and_main_and_duplicate_cancel_first_reason(
        self, tmp_path: Path
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        ctrl = _FakeRuntimeControl()

        async def _gap_cancel_handler(
            req: LLMGenerateRequest[Any],
            _cb: StreamEventCallback | None,
        ) -> LLMResponse[Any]:
            assert req.call_tag and req.call_tag.endswith(":fold_summary")
            assert ctrl.current_scope is not None
            # 摘要完成返回前触发首次与重复取消，验证锁定首次原因并阻止主推理出站
            ctrl.current_scope.cancel("FIRST_GAP_REASON")
            ctrl.current_scope.cancel("SECOND_IGNORED_REASON")
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:gap", text="摘要完成")

        provider = _RecordingProvider("test:gap", handler=_gap_cancel_handler)
        gateway = _build_gateway_with_providers(tmp_path, {"test:gap": provider})
        factory = ModelFactory(
            media_store=media_store,
            gateway=gateway,
            runtime_ctrl=ctrl,
            config=ModelFactoryConfig(context_char_budget=80, fold_keep_tail_messages=1),
        )
        try:
            outcome = await factory.generate_step(
                "TIER1_ADVISOR",
                ["prefix"],
                "mem",
                [
                    GraphMessageRecordDTO(role="user", content="A" * 120),
                    GraphMessageRecordDTO(role="assistant", content="B" * 60),
                    GraphMessageRecordDTO(role="user", content="tail"),
                ],
                [],
                workspace_scope="ws_gap",
                task_id="t_gap",
            )
            assert outcome.cancelled is True
            assert outcome.cancel_reason == "FIRST_GAP_REASON"
            # 主推理绝未出站（总计仅有 1 次摘要调用）
            assert len(provider.requests) == 1
            assert provider.requests[0].call_tag == "TIER1_ADVISOR:fold_summary"
            assert ctrl.current_scope is None
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("phase", ["fold", "main"])
    async def test_two_phase_dual_path_cancel_barriers(
        self,
        tmp_path: Path,
        phase: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """在摘要折叠（fold）与主推理（main）两阶段对称验证全部 4 类双路径取消契约。"""
        media_store = MediaAssetStore(tmp_path / "media")

        def _make_step_args() -> tuple[list[str], str, list[GraphMessageRecordDTO], ModelFactoryConfig]:
            if phase == "fold":
                return (
                    ["sys"],
                    "mem",
                    [
                        GraphMessageRecordDTO(role="user", content="H" * 160),
                        GraphMessageRecordDTO(role="assistant", content="H2" * 60),
                        GraphMessageRecordDTO(role="user", content="tail"),
                    ],
                    ModelFactoryConfig(context_char_budget=80, fold_keep_tail_messages=1),
                )
            return (
                ["sys"],
                "mem",
                [GraphMessageRecordDTO(role="user", content="short_main")],
                ModelFactoryConfig(context_char_budget=10_000, fold_keep_tail_messages=2),
            )

        def _is_target_phase(req: LLMGenerateRequest[Any]) -> bool:
            is_fold = bool(req.call_tag and req.call_tag.endswith(":fold_summary"))
            return is_fold if phase == "fold" else not is_fold

        # --- 子用例 ①：作用域主动取消返回 cancelled=True（含调用方曾有残留取消/uncancel 不误判） ---
        in_target = asyncio.Event()
        release_cleanup = asyncio.Event()
        cancel_hits = 0

        async def _handler_scope_cancel(
            req: LLMGenerateRequest[Any], _cb: StreamEventCallback | None
        ) -> LLMResponse[Any]:
            nonlocal cancel_hits
            if not _is_target_phase(req):
                return _make_llm_response(role_tier=req.role_tier, profile_id="test:p1", text="ok")
            in_target.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                cancel_hits += 1
                await release_cleanup.wait()
                raise
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:p1", text="unreachable")

        prefix, mem, msgs, cfg = _make_step_args()
        ctrl1 = _FakeRuntimeControl()
        gw1 = _build_gateway_with_providers(tmp_path, {"test:p1": _RecordingProvider("test:p1", handler=_handler_scope_cancel)})
        f1 = ModelFactory(media_store=media_store, gateway=gw1, runtime_ctrl=ctrl1, config=cfg)
        try:
            async def _caller_with_residual_cancel() -> ModelStepOutcomeDTO:
                # 模拟调用方此前经历过一次被吞掉的外层取消（保留非零 cancelling() 计数）
                try:
                    await asyncio.sleep(10.0)
                except asyncio.CancelledError:
                    pass
                return await f1.generate_step(
                    "TIER1_ADVISOR", prefix, mem, msgs, [], workspace_scope="ws_c1", task_id="t_c1"
                )

            t1 = asyncio.create_task(_caller_with_residual_cancel())
            await asyncio.sleep(0)
            t1.cancel()
            await asyncio.wait_for(in_target.wait(), timeout=2.0)
            assert ctrl1.current_scope is not None
            ctrl1.current_scope.cancel("SCOPE_ONLY")
            await asyncio.sleep(0.02)
            release_cleanup.set()
            res1 = await asyncio.wait_for(t1, timeout=2.0)
            assert res1.cancelled is True
            assert res1.cancel_reason == "SCOPE_ONLY"
            assert cancel_hits == 1
        finally:
            await f1.aclose()

        # --- 子用例 ②：纯外层 task.cancel() 清理后重抛 CancelledError ---
        in_target2 = asyncio.Event()
        in_cleanup2 = asyncio.Event()
        release_cleanup2 = asyncio.Event()
        cleanup_done2 = False
        cancel_hits2 = 0

        async def _handler_outer_only(
            req: LLMGenerateRequest[Any], _cb: StreamEventCallback | None
        ) -> LLMResponse[Any]:
            nonlocal cleanup_done2, cancel_hits2
            if not _is_target_phase(req):
                return _make_llm_response(role_tier=req.role_tier, profile_id="test:p2", text="ok")
            in_target2.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                cancel_hits2 += 1
                in_cleanup2.set()
                await release_cleanup2.wait()
                cleanup_done2 = True
                raise
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:p2", text="unreachable")

        ctrl2 = _FakeRuntimeControl()
        gw2 = _build_gateway_with_providers(tmp_path, {"test:p2": _RecordingProvider("test:p2", handler=_handler_outer_only)})
        f2 = ModelFactory(media_store=media_store, gateway=gw2, runtime_ctrl=ctrl2, config=cfg)
        try:
            t2 = asyncio.create_task(
                f2.generate_step("TIER1_ADVISOR", prefix, mem, msgs, [], workspace_scope="ws_c2", task_id="t_c2")
            )
            await asyncio.wait_for(in_target2.wait(), timeout=2.0)
            t2.cancel()
            await asyncio.wait_for(in_cleanup2.wait(), timeout=2.0)
            assert not t2.done()
            release_cleanup2.set()
            with pytest.raises(asyncio.CancelledError):
                await t2
            assert cleanup_done2 is True
            assert cancel_hits2 == 1
            assert ctrl2.current_scope is None
        finally:
            await f2.aclose()

        # --- 子用例 ③-A & ③-B：对称双重取消（作用域先→清理中→外层再；外层先→清理中→作用域再） ---
        for order in ("scope_then_outer", "outer_then_scope"):
            in_target3 = asyncio.Event()
            in_cleanup3 = asyncio.Event()
            release_cleanup3 = asyncio.Event()
            cleanup_done3 = False
            cancel_hits3 = 0

            async def _handler_double(
                req: LLMGenerateRequest[Any],
                _cb: StreamEventCallback | None,
                *,
                _in_t: asyncio.Event = in_target3,
                _in_c: asyncio.Event = in_cleanup3,
                _rel_c: asyncio.Event = release_cleanup3,
            ) -> LLMResponse[Any]:
                nonlocal cleanup_done3, cancel_hits3
                if not _is_target_phase(req):
                    return _make_llm_response(role_tier=req.role_tier, profile_id="test:p3", text="ok")
                _in_t.set()
                try:
                    await asyncio.sleep(10.0)
                except asyncio.CancelledError:
                    cancel_hits3 += 1
                    _in_c.set()
                    try:
                        await _rel_c.wait()
                    except asyncio.CancelledError:
                        cancel_hits3 += 1
                        raise
                    cleanup_done3 = True
                    raise
                return _make_llm_response(role_tier=req.role_tier, profile_id="test:p3", text="unreachable")

            ctrl3 = _FakeRuntimeControl()
            gw3 = _build_gateway_with_providers(tmp_path, {"test:p3": _RecordingProvider("test:p3", handler=_handler_double)})
            f3 = ModelFactory(media_store=media_store, gateway=gw3, runtime_ctrl=ctrl3, config=cfg)
            try:
                t3 = asyncio.create_task(
                    f3.generate_step("TIER1_ADVISOR", prefix, mem, msgs, [], workspace_scope="ws_c3", task_id="t_c3")
                )
                await asyncio.wait_for(in_target3.wait(), timeout=2.0)
                scope3 = ctrl3.current_scope
                assert scope3 is not None

                if order == "scope_then_outer":
                    scope3.cancel("FIRST_SCOPE")
                    await asyncio.wait_for(in_cleanup3.wait(), timeout=2.0)
                    t3.cancel()
                else:
                    t3.cancel()
                    await asyncio.wait_for(in_cleanup3.wait(), timeout=2.0)
                    scope3.cancel("LATE_SCOPE")

                # 给事件循环多次调度机会确认绝不发生二次取消中断清理
                await asyncio.sleep(0.03)
                assert not t3.done()
                release_cleanup3.set()

                with pytest.raises(asyncio.CancelledError):
                    await t3
                assert cleanup_done3 is True
                assert cancel_hits3 == 1, f"{phase}/{order}: 底层 Task 收到 {cancel_hits3} 次取消，期望恰好 1 次"
                assert ctrl3.current_scope is None
            finally:
                await f3.aclose()

        # --- 子用例 ④：外层取消后 Provider 清理抛含敏感令牌普通异常 -> 记脱敏 warning、零事件循环泄露、优先传播 CancelledError ---
        in_target4 = asyncio.Event()
        secret_token = "sk-cleanup-leaked-secret-99887766"

        async def _handler_cleanup_crash(
            req: LLMGenerateRequest[Any], _cb: StreamEventCallback | None
        ) -> LLMResponse[Any]:
            if not _is_target_phase(req):
                return _make_llm_response(role_tier=req.role_tier, profile_id="test:p4", text="ok")
            in_target4.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                await asyncio.sleep(0.01)
                raise RuntimeError(f"provider cleanup failed with {secret_token}")
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:p4", text="unreachable")

        loop = asyncio.get_running_loop()
        loop_exceptions: list[dict[str, Any]] = []
        prev_handler = loop.get_exception_handler()
        loop.set_exception_handler(lambda _lp, ctx: loop_exceptions.append(ctx))

        ctrl4 = _FakeRuntimeControl()
        gw4 = _build_gateway_with_providers(tmp_path, {"test:p4": _RecordingProvider("test:p4", handler=_handler_cleanup_crash)})
        f4 = ModelFactory(media_store=media_store, gateway=gw4, runtime_ctrl=ctrl4, config=cfg)
        try:
            caplog.clear()
            with caplog.at_level(logging.WARNING):
                t4 = asyncio.create_task(
                    f4.generate_step("TIER1_ADVISOR", prefix, mem, msgs, [], workspace_scope="ws_c4", task_id="t_c4")
                )
                await asyncio.wait_for(in_target4.wait(), timeout=2.0)
                t4.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await t4
            # 触发 GC 回调检查事件循环零未检索异常泄露
            await asyncio.sleep(0.02)
            assert loop_exceptions == []
            warn_msgs = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
            assert any("优先传播 CancelledError" in m for m in warn_msgs)
            assert all(secret_token not in m for m in warn_msgs)
        finally:
            loop.set_exception_handler(prev_handler)
            await f4.aclose()

    @pytest.mark.asyncio
    async def test_cancel_scope_invalid_thread_boundaries(self) -> None:
        owner_loop = asyncio.get_running_loop()
        scope = ManagedLlmCancelScope(loop=owner_loop)
        dummy_task = asyncio.create_task(asyncio.sleep(10.0))

        try:
            # 1. 无运行事件循环的外部线程调用 bind_task / clear_task / request_task_cancel_once
            errors_no_loop: list[Exception] = []

            def _worker_no_loop() -> None:
                for fn in (
                    lambda: scope.bind_task(dummy_task),
                    lambda: scope.clear_task(),
                    lambda: scope.request_task_cancel_once(dummy_task),
                ):
                    try:
                        fn()
                    except Exception as exc:  # noqa: BLE001
                        errors_no_loop.append(exc)

            t_no_loop = threading.Thread(target=_worker_no_loop)
            t_no_loop.start()
            t_no_loop.join(timeout=2.0)
            assert len(errors_no_loop) == 3
            assert all(isinstance(e, OrchestratorConfigError) for e in errors_no_loop)

            # 2. 运行另一事件循环的外部线程调用 bind_task / clear_task / request_task_cancel_once
            errors_other_loop: list[Exception] = []

            def _worker_other_loop() -> None:
                async def _inner() -> None:
                    for fn in (
                        lambda: scope.bind_task(dummy_task),
                        lambda: scope.clear_task(),
                        lambda: scope.request_task_cancel_once(dummy_task),
                    ):
                        try:
                            fn()
                        except Exception as exc:  # noqa: BLE001
                            errors_other_loop.append(exc)

                asyncio.run(_inner())

            t_other_loop = threading.Thread(target=_worker_other_loop)
            t_other_loop.start()
            t_other_loop.join(timeout=2.0)
            assert len(errors_other_loop) == 3
            assert all(isinstance(e, OrchestratorConfigError) for e in errors_other_loop)

            # 3. 所属线程传入非 asyncio.Task 也抛 OrchestratorConfigError
            with pytest.raises(OrchestratorConfigError):
                scope.bind_task("not_a_task")  # type: ignore[arg-type]
        finally:
            dummy_task.cancel()
            try:
                await dummy_task
            except asyncio.CancelledError:
                pass

    @pytest.mark.asyncio
    async def test_strict_fail_fast_propagates_civ5_llm_error_in_both_phases(
        self, tmp_path: Path
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")

        # 阶段 A：摘要折叠抛 ProviderTimeoutError 原样透传
        async def _fail_fold(req: LLMGenerateRequest[Any], _cb: StreamEventCallback | None) -> LLMResponse[Any]:
            raise ProviderTimeoutError("fold timeout", provider_id="test:fail")

        gw_fold = _build_gateway_with_providers(tmp_path, {"test:fail": _RecordingProvider("test:fail", handler=_fail_fold)})
        f_fold = ModelFactory(
            media_store=media_store,
            gateway=gw_fold,
            config=ModelFactoryConfig(context_char_budget=60, fold_keep_tail_messages=1),
        )
        try:
            with pytest.raises(ProviderTimeoutError, match="fold timeout"):
                await f_fold.generate_step(
                    "TIER1_ADVISOR",
                    ["sys"],
                    "mem",
                    [
                        GraphMessageRecordDTO(role="user", content="A" * 120),
                        GraphMessageRecordDTO(role="assistant", content="B" * 60),
                        GraphMessageRecordDTO(role="user", content="tail"),
                    ],
                    [],
                    workspace_scope="ws_ff",
                    task_id="t_ff_fold",
                )
        finally:
            await f_fold.aclose()

        # 阶段 B：主推理抛 ProviderUnavailableError 原样透传
        async def _fail_main(req: LLMGenerateRequest[Any], _cb: StreamEventCallback | None) -> LLMResponse[Any]:
            raise ProviderUnavailableError("main unavailable", provider_id="test:fail")

        gw_main = _build_gateway_with_providers(tmp_path, {"test:fail": _RecordingProvider("test:fail", handler=_fail_main)})
        f_main = ModelFactory(media_store=media_store, gateway=gw_main)
        try:
            with pytest.raises(ProviderUnavailableError, match="main unavailable"):
                await f_main.generate_step(
                    "TIER1_ADVISOR",
                    ["sys"],
                    "mem",
                    [GraphMessageRecordDTO(role="user", content="hi")],
                    [],
                    workspace_scope="ws_ff",
                    task_id="t_ff_main",
                )
        finally:
            await f_main.aclose()

    @pytest.mark.asyncio
    async def test_aclose_concurrent_waiter_cancel_and_post_close_rejection(
        self, tmp_path: Path
    ) -> None:
        """主推理与真实 Kev 同时在途时并发多次 `aclose()` 并取消其中一个等待者，验证共享关闭安全汇合。"""
        media_store = MediaAssetStore(tmp_path / "media")
        main_started = asyncio.Event()
        kev_started = asyncio.Event()
        release_cleanups = asyncio.Event()
        cleanup_flags = {"main": False, "kev": False}

        async def _main_handler(req: LLMGenerateRequest[Any], _cb: StreamEventCallback | None) -> LLMResponse[Any]:
            main_started.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                await release_cleanups.wait()
                cleanup_flags["main"] = True
                raise
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:main", text="no")

        async def _kev_handler(req: LLMGenerateRequest[Any], _cb: StreamEventCallback | None) -> LLMResponse[Any]:
            kev_started.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                await release_cleanups.wait()
                cleanup_flags["kev"] = True
                raise
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:kev", text="no")

        p_main = _RecordingProvider("test:main", handler=_main_handler)
        p_kev = _RecordingProvider("test:kev", handler=_kev_handler)
        gateway = _build_gateway_with_providers(
            tmp_path,
            {"test:main": p_main, "test:kev": p_kev},
            tier_routes={
                "TIER1_ADVISOR": RouteTargetDTO(profile_id="test:main"),
                "TIER2_CHIEF": RouteTargetDTO(profile_id="test:main"),
                "TIER3_EXECUTOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "JEV_COLDSTART": RouteTargetDTO(profile_id="test:kev"),
            },
        )
        factory = ModelFactory(media_store=media_store, gateway=gateway)

        step_task = asyncio.create_task(
            factory.generate_step(
                "TIER1_ADVISOR",
                ["sys"],
                "mem",
                [GraphMessageRecordDTO(role="user", content="main")],
                [],
                workspace_scope="ws_close",
                task_id="t_close",
            )
        )
        kev_task = asyncio.create_task(factory.evaluate_kev(_make_action_rank_request()))
        await asyncio.wait_for(asyncio.gather(main_started.wait(), kev_started.wait()), timeout=2.0)

        # 并发调用两个 aclose()，取消其中一个等待者，绝不中断共享关闭与清理
        close_w1 = asyncio.create_task(factory.aclose())
        close_w2 = asyncio.create_task(factory.aclose())
        await asyncio.sleep(0.02)
        close_w1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await close_w1

        # 清理尚未放行时，网关绝不能提前关闭
        assert p_main.aclose_count == 0
        assert p_kev.aclose_count == 0
        release_cleanups.set()

        await asyncio.wait_for(close_w2, timeout=2.0)
        # 后续重调 aclose() 幂等安全汇合
        await factory.aclose()

        assert cleanup_flags == {"main": True, "kev": True}
        assert p_main.aclose_count == 1
        assert p_kev.aclose_count == 1

        step_res = await step_task
        assert step_res.cancelled is True
        assert step_res.cancel_reason == "FACTORY_CLOSED"
        with pytest.raises(asyncio.CancelledError):
            await kev_task

        # 关闭后拒绝所有新请求
        with pytest.raises(OrchestratorConfigError):
            await factory.generate_step(
                "TIER1_ADVISOR",
                ["sys"],
                "mem",
                [GraphMessageRecordDTO(role="user", content="after close")],
                [],
                workspace_scope="ws_close",
                task_id="t_after",
            )
        with pytest.raises(OrchestratorConfigError):
            await factory.evaluate_kev(_make_action_rank_request())
        with pytest.raises(OrchestratorConfigError):
            factory.switch_role_model(M4ModelRoleEnum.TIER1_ADVISOR, "mock:deterministic")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("order", ["caller_then_aclose", "aclose_then_caller"])
    async def test_aclose_kev_symmetric_cancel_barriers(self, tmp_path: Path, order: str) -> None:
        """Kev 对称取消屏障：调用方与 `aclose()` 任一顺序并发取消均仅派发 1 次底层取消且清理完才关网关。"""
        media_store = MediaAssetStore(tmp_path / "media")
        in_kev = asyncio.Event()
        in_cleanup = asyncio.Event()
        release_cleanup = asyncio.Event()
        cleanup_done = False
        cancel_hits = 0

        async def _kev_handler(req: LLMGenerateRequest[Any], _cb: StreamEventCallback | None) -> LLMResponse[Any]:
            nonlocal cleanup_done, cancel_hits
            in_kev.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                cancel_hits += 1
                in_cleanup.set()
                try:
                    await release_cleanup.wait()
                except asyncio.CancelledError:
                    cancel_hits += 1
                    raise
                cleanup_done = True
                raise
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:kev", text="no")

        p_kev = _RecordingProvider("test:kev", handler=_kev_handler)
        gateway = _build_gateway_with_providers(
            tmp_path,
            {"test:kev": p_kev},
            tier_routes={
                "TIER1_ADVISOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER2_CHIEF": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER3_EXECUTOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "JEV_COLDSTART": RouteTargetDTO(profile_id="test:kev"),
            },
        )
        factory = ModelFactory(media_store=media_store, gateway=gateway)

        kev_task = asyncio.create_task(factory.evaluate_kev(_make_action_rank_request()))
        await asyncio.wait_for(in_kev.wait(), timeout=2.0)

        if order == "caller_then_aclose":
            kev_task.cancel()
            await asyncio.wait_for(in_cleanup.wait(), timeout=2.0)
            close_task = asyncio.create_task(factory.aclose())
        else:
            close_task = asyncio.create_task(factory.aclose())
            await asyncio.wait_for(in_cleanup.wait(), timeout=2.0)
            kev_task.cancel()

        await asyncio.sleep(0.03)
        assert p_kev.aclose_count == 0
        release_cleanup.set()

        await asyncio.wait_for(close_task, timeout=2.0)
        with pytest.raises(asyncio.CancelledError):
            await kev_task
        assert cleanup_done is True
        assert cancel_hits == 1
        assert p_kev.aclose_count == 1

    @pytest.mark.asyncio
    async def test_kev_cleanup_exception_redacted_drain_isolation_and_closed_gateway_guard(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")

        # 1. Kev 外层取消后清理抛含敏感令牌普通异常 -> 记脱敏 warning 且优先传播 CancelledError
        secret = "sk-kev-cleanup-secret-11223344"
        in_kev = asyncio.Event()

        async def _crash_on_cancel(req: LLMGenerateRequest[Any], _cb: StreamEventCallback | None) -> LLMResponse[Any]:
            in_kev.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                await asyncio.sleep(0.01)
                raise RuntimeError(f"kev cleanup failed {secret}")
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:kev_crash", text="no")

        p_crash = _RecordingProvider("test:kev_crash", handler=_crash_on_cancel)
        gw1 = _build_gateway_with_providers(
            tmp_path,
            {"test:kev_crash": p_crash},
            tier_routes={
                "TIER1_ADVISOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER2_CHIEF": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER3_EXECUTOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "JEV_COLDSTART": RouteTargetDTO(profile_id="test:kev_crash"),
            },
        )
        f1 = ModelFactory(media_store=media_store, gateway=gw1)
        try:
            with caplog.at_level(logging.WARNING):
                t = asyncio.create_task(f1.evaluate_kev(_make_action_rank_request()))
                await asyncio.wait_for(in_kev.wait(), timeout=2.0)
                t.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await t
            warns = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
            assert any("真实 Kev 评估在外层取消清理期间抛出异常" in m for m in warns)
            assert all(secret not in m for m in warns)
        finally:
            await f1.aclose()

        # 2. 排空异常隔离：两个在途 Kev 中一个清理抛异常，另一个仍正常排空且底层网关完成关闭
        started_count = 0
        both_started = asyncio.Event()
        second_cleaned = False

        async def _mixed_drain_handler(
            req: LLMGenerateRequest[Any], _cb: StreamEventCallback | None
        ) -> LLMResponse[Any]:
            nonlocal started_count, second_cleaned
            started_count += 1
            my_idx = started_count
            if started_count == 2:
                both_started.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                await asyncio.sleep(0.02)
                if my_idx == 1:
                    raise RuntimeError("drain_first_failed_token=sk-drain-secret-99999")
                second_cleaned = True
                raise
            return _make_llm_response(role_tier=req.role_tier, profile_id="test:kev_mix", text="no")

        p_mix = _RecordingProvider("test:kev_mix", handler=_mixed_drain_handler)
        gw2 = _build_gateway_with_providers(
            tmp_path,
            {"test:kev_mix": p_mix},
            tier_routes={
                "TIER1_ADVISOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER2_CHIEF": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER3_EXECUTOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "JEV_COLDSTART": RouteTargetDTO(profile_id="test:kev_mix"),
            },
        )
        f2 = ModelFactory(media_store=media_store, gateway=gw2)
        k1 = asyncio.create_task(f2.evaluate_kev(_make_action_rank_request()))
        k2 = asyncio.create_task(f2.evaluate_kev(_make_action_rank_request()))
        await asyncio.wait_for(both_started.wait(), timeout=2.0)

        await asyncio.wait_for(f2.aclose(), timeout=2.0)
        assert second_cleaned is True
        assert p_mix.aclose_count == 1
        with pytest.raises(RuntimeError, match="drain_first_failed"):
            await k1
        with pytest.raises(asyncio.CancelledError):
            await k2

        # 3. 已关闭注入网关拦截：传入已提前 aclose() 的网关调用 evaluate_kev 真实分支抛 ProviderUnavailableError 且工厂调用次数为 0
        factory_calls: list[str] = []
        p_never = _RecordingProvider("test:never_created")
        closed_gw = _build_gateway_with_providers(
            tmp_path,
            {"test:never_created": p_never},
            tier_routes={
                "TIER1_ADVISOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER2_CHIEF": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER3_EXECUTOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "JEV_COLDSTART": RouteTargetDTO(profile_id="test:never_created"),
            },
            factory_call_counter=factory_calls,
        )
        await closed_gw.aclose()
        f3 = ModelFactory(media_store=media_store, gateway=closed_gw)
        try:
            with pytest.raises(ProviderUnavailableError):
                await f3.evaluate_kev(_make_action_rank_request())
            assert factory_calls == []
        finally:
            await f3.aclose()


# =============================================================================
# 四、 `evaluate_kev` 双模路由与角色热切换（AC-08.1 ~ AC-08.3）
# =============================================================================


class TestModelFactoryKevAndRouting:
    """核验 M4 三角色热切、分支 A 溢出安全评估桩与分支 B 真实网关多 Profile/热切锁快照与失败契约。"""

    @pytest.mark.asyncio
    async def test_role_mapping_hot_switch_error_isolation_and_snapshot(
        self, tmp_path: Path
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        p1 = _RecordingProvider("custom:alpha")
        p2 = _RecordingProvider("custom:beta")
        gateway = _build_gateway_with_providers(
            tmp_path,
            {"custom:alpha": p1, "custom:beta": p2},
            tier_routes={
                "TIER1_ADVISOR": RouteTargetDTO(profile_id="custom:alpha"),
                "TIER2_CHIEF": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER3_EXECUTOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "JEV_COLDSTART": RouteTargetDTO(profile_id="mock:deterministic"),
            },
        )
        factory = ModelFactory(media_store=media_store, gateway=gateway)

        try:
            snap_init = factory.get_routing_snapshot()
            # 快照仅含 M4 三角色，不含 TIER3_EXECUTOR
            assert set(snap_init.keys()) == {
                M4ModelRoleEnum.TIER1_ADVISOR,
                M4ModelRoleEnum.TIER2_CHIEF,
                M4ModelRoleEnum.KEV_JUDGE,
            }
            assert snap_init[M4ModelRoleEnum.TIER1_ADVISOR].profile_id == "custom:alpha"
            assert snap_init[M4ModelRoleEnum.KEV_JUDGE].profile_id == "mock:deterministic"

            # 修改返回快照不影响内部路由
            snap_init[M4ModelRoleEnum.TIER1_ADVISOR] = RouteTargetDTO(profile_id="tampered")
            assert factory.get_routing_snapshot()[M4ModelRoleEnum.TIER1_ADVISOR].profile_id == "custom:alpha"

            # 原子热切 KEV_JUDGE -> 映射至网关 JEV_COLDSTART
            updated = factory.switch_role_model(
                M4ModelRoleEnum.KEV_JUDGE,
                "custom:beta:model-x@medium",
                validate_env=False,
            )
            assert updated.profile_id == "custom:beta"
            assert updated.model_override == "model-x"
            assert updated.effort == "medium"
            assert gateway.get_routing_snapshot()["JEV_COLDSTART"].profile_id == "custom:beta"

            # 非法角色抛 OrchestratorConfigError
            with pytest.raises(OrchestratorConfigError):
                factory.switch_role_model("TIER1_ADVISOR", "custom:beta", validate_env=False)  # type: ignore[arg-type]

            # 非法目标规格透传网关 LlmConfigError 且原路由零污染
            with pytest.raises(LlmConfigError):
                factory.switch_role_model(M4ModelRoleEnum.KEV_JUDGE, "unknown:profile@low", validate_env=False)
            assert factory.get_routing_snapshot()[M4ModelRoleEnum.KEV_JUDGE].profile_id == "custom:beta"
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    async def test_evaluate_kev_branch_a_deterministic_stub_action_rank_and_escalation(
        self, tmp_path: Path
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        gateway = _build_gateway_with_providers(tmp_path, {})
        factory = ModelFactory(media_store=media_store, gateway=gateway)

        try:
            # 1. ACTION_RANK：极端数值安全（纯非数值、10**400/-10**400、1e308/-1e308、混合特征）+ 同分字典序破平
            req_rank = _make_action_rank_request(
                candidates=[
                    KevActionCandidateInputDTO(
                        candidate_id="cand_z_tie",
                        action_type="ACT",
                        features={"flag": True, "label": "non_numeric_only"},
                    ),
                    KevActionCandidateInputDTO(
                        candidate_id="cand_a_tie",
                        action_type="ACT",
                        features={"flag": False, "label": "also_non_numeric"},
                    ),
                    KevActionCandidateInputDTO(
                        candidate_id="cand_huge_pos",
                        action_type="ACT",
                        features={"big_int": 10**400, "big_float": 1e308, "tag": "pos"},
                    ),
                    KevActionCandidateInputDTO(
                        candidate_id="cand_huge_neg",
                        action_type="ACT",
                        features={"big_int": -(10**400), "big_float": -1e308, "flag": True},
                    ),
                ]
            )
            res1 = await factory.evaluate_kev(req_rank)
            res2 = await factory.evaluate_kev(req_rank)

            # 同输入业务输出 100% 确定性（排除实时 latency_ms）
            assert res1.model_dump(exclude={"latency_ms"}) == res2.model_dump(exclude={"latency_ms"})
            assert res1.backend_used == "kev_deterministic_stub"
            assert 0.0 <= res1.confidence <= 1.0
            assert [item.candidate_id for item in res1.scored_actions] == [
                "cand_huge_pos",
                "cand_a_tie",
                "cand_z_tie",
                "cand_huge_neg",
            ]
            assert res1.scored_actions[0].rank_tier == ActionRankTierEnum.OPTIMAL
            assert res1.scored_actions[1].score == res1.scored_actions[2].score == 0.0
            assert res1.scored_actions[3].rank_tier == ActionRankTierEnum.FORBIDDEN
            assert res1.selected_candidate_id == "cand_huge_pos"

            # 2. ACTION_RANK：全 FORBIDDEN 时 selected_candidate_id 为 None
            req_all_forbidden = _make_action_rank_request(
                candidates=[
                    KevActionCandidateInputDTO(candidate_id="f1", action_type="ACT", features={"v": -(10**400)}),
                    KevActionCandidateInputDTO(candidate_id="f2", action_type="ACT", features={"v": -1e308}),
                ]
            )
            res_forb = await factory.evaluate_kev(req_all_forbidden)
            assert all(item.rank_tier == ActionRankTierEnum.FORBIDDEN for item in res_forb.scored_actions)
            assert res_forb.selected_candidate_id is None

            # 3. STEP_ESCALATION：覆盖纯非数值、10**400/-10**400、1e308/-1e308、混合特征与确定性
            escalation_cases: list[dict[str, Any]] = [
                {"note": "only_str", "ok": False},
                {"huge_pos": 10**400, "huge_float": 1e308},
                {"huge_neg": -(10**400), "neg_float": -1e308, "alert": True},
                {"mixed_num": -30.0, "flag_a": True, "flag_b": False, "desc": "mixed"},
            ]
            for feat in escalation_cases:
                req_esc = _make_escalation_request(feat)
                e1 = await factory.evaluate_kev(req_esc)
                e2 = await factory.evaluate_kev(req_esc)
                assert e1.model_dump(exclude={"latency_ms"}) == e2.model_dump(exclude={"latency_ms"})
                assert e1.backend_used == "kev_deterministic_stub"
                assert e1.scored_actions == []
                assert e1.selected_candidate_id is None
                assert e1.escalation_level in {
                    EscalationLevelEnum.LEVEL_0,
                    EscalationLevelEnum.LEVEL_1,
                    EscalationLevelEnum.LEVEL_2,
                }
                assert 0.0 <= e1.confidence <= 1.0
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("profile_id", "route_target", "hot_switch_target"),
        [
            # 单段 Profile 无 model_override
            (
                "kev_single",
                RouteTargetDTO(profile_id="kev_single", model_override=None, effort="low", enable_thinking=False),
                "custom:alt@medium",
            ),
            # 单段 Profile 有 model_override + enable_thinking=True
            (
                "kev_single",
                RouteTargetDTO(profile_id="kev_single", model_override="single-override-v2", effort="medium", enable_thinking=True),
                "custom:alt:other-model@low",
            ),
            # 双段 Profile
            (
                "custom:kev_dual",
                RouteTargetDTO(profile_id="custom:kev_dual", model_override=None, effort="medium", enable_thinking=False),
                "custom:alt@low",
            ),
            # 含冒号模型名（如 api:ollama:qwen3:8b）
            (
                "api:ollama",
                RouteTargetDTO(profile_id="api:ollama", model_override="qwen3:8b", effort="medium", enable_thinking=True),
                "custom:alt@low",
            ),
        ],
    )
    async def test_evaluate_kev_branch_b_profiles_barrier_hot_switch_and_payload_lock(
        self,
        tmp_path: Path,
        profile_id: str,
        route_target: RouteTargetDTO,
        hot_switch_target: str,
    ) -> None:
        """验证单/双段 Profile 与含冒号模型名，及 router.resolve 后、generate 前并发热切时入口副本 100% 锁定。"""
        media_store = MediaAssetStore(tmp_path / "media")

        async def _kev_ok_handler(
            req: LLMGenerateRequest[Any],
            _cb: StreamEventCallback | None,
        ) -> LLMResponse[Any]:
            payload = json.loads(req.prompt)
            if payload["task_type"] == KevTaskTypeEnum.ACTION_RANK.value:
                parsed = KevEvalResultDTO(
                    task_type=KevTaskTypeEnum.ACTION_RANK,
                    scored_actions=[
                        KevScoredActionDTO(
                            candidate_id="cand_a",
                            rank_tier=ActionRankTierEnum.OPTIMAL,
                            score=0.92,
                            confidence=0.9,
                            rationale="best",
                        )
                    ],
                    selected_candidate_id="cand_a",
                    confidence=0.9,
                )
            else:
                parsed = KevEvalResultDTO(
                    task_type=KevTaskTypeEnum.STEP_ESCALATION,
                    escalation_level=EscalationLevelEnum.LEVEL_1,
                    escalation_reason="replan_needed",
                    confidence=0.85,
                )
            return _make_llm_response(
                role_tier="JEV_COLDSTART",
                profile_id=profile_id,
                text=parsed.model_dump_json(),
                parsed_model=parsed,
                latency_ms=23,
            )

        p_entry = _RecordingProvider(profile_id, handler=_kev_ok_handler)
        p_alt = _RecordingProvider("custom:alt")
        gateway = _build_gateway_with_providers(
            tmp_path,
            {profile_id: p_entry, "custom:alt": p_alt},
            tier_routes={
                "TIER1_ADVISOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER2_CHIEF": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER3_EXECUTOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "JEV_COLDSTART": route_target,
            },
        )
        cfg = ModelFactoryConfig(kev_eval_timeout_sec=13.5)
        factory = ModelFactory(media_store=media_store, gateway=gateway, config=cfg)

        # 统计 router.resolve("JEV_COLDSTART") 调用次数
        resolve_calls = 0
        orig_resolve = gateway.router.resolve

        def _counting_resolve(tier: RoleTier) -> Any:
            nonlocal resolve_calls
            if tier == "JEV_COLDSTART":
                resolve_calls += 1
            return orig_resolve(tier)

        gateway.router.resolve = _counting_resolve  # type: ignore[method-assign]

        # 确定性屏障：在 router.resolve 完成后、provider.generate 前通过真实路由器执行热切
        switched_once = False
        orig_get_or_create = gateway.registry.get_or_create

        def _barrier_get_or_create(prof: Any, gw_cfg: LlmGatewayConfig) -> BaseLLMProvider:
            nonlocal switched_once
            prov = orig_get_or_create(prof, gw_cfg)
            if not switched_once:
                switched_once = True
                factory.switch_role_model(M4ModelRoleEnum.KEV_JUDGE, hot_switch_target, validate_env=False)
                # 确认新路由已立即生效
                assert factory.get_routing_snapshot()[M4ModelRoleEnum.KEV_JUDGE].profile_id == "custom:alt"
            return prov

        gateway.registry.get_or_create = _barrier_get_or_create  # type: ignore[method-assign]

        try:
            # 1. ACTION_RANK：触发屏障热切，仍锁定入口副本执行
            rank_req = _make_action_rank_request()
            rank_res = await factory.evaluate_kev(rank_req)

            assert resolve_calls == 1
            assert len(p_entry.requests) == 1
            assert len(p_alt.requests) == 0
            out_req = p_entry.requests[0]
            assert out_req.role_tier == "JEV_COLDSTART"
            assert out_req.model_override == route_target.model_override
            assert out_req.effort == (route_target.effort or "low")
            assert out_req.enable_thinking is bool(route_target.enable_thinking)
            assert out_req.system_prompt == KEV_EVAL_SYSTEM_PROMPT
            assert out_req.response_model is KevEvalResultDTO
            assert out_req.timeout_sec == 13.5
            assert out_req.allow_mcp_tools is False
            assert out_req.force_disable_mcp is True
            assert KevEvalRequestDTO.model_validate_json(out_req.prompt) == rank_req
            assert rank_res.selected_candidate_id == "cand_a"
            assert rank_res.backend_used == profile_id
            assert rank_res.latency_ms == 23

            # 2. STEP_ESCALATION：切回入口路由验证 STEP_ESCALATION 请求载荷无损
            gateway.registry.get_or_create = orig_get_or_create  # type: ignore[method-assign]
            # 直接在路由器重置回原目标以覆盖含单段 + model_override 的场景
            spec_restore = (
                f"{profile_id}:{route_target.model_override}@{route_target.effort or 'low'}"
                if route_target.model_override and ":" in profile_id
                else f"{profile_id}@{route_target.effort or 'low'}"
            )
            factory.switch_role_model(M4ModelRoleEnum.KEV_JUDGE, spec_restore, validate_env=False)
            esc_req = _make_escalation_request({"metric": 42, "flag": True})
            esc_res = await factory.evaluate_kev(esc_req)
            assert KevEvalRequestDTO.model_validate_json(p_entry.requests[1].prompt) == esc_req
            assert esc_res.escalation_level == EscalationLevelEnum.LEVEL_1
        finally:
            await factory.aclose()

    @pytest.mark.asyncio
    async def test_evaluate_kev_branch_b_structured_output_errors_and_gateway_passthrough(
        self, tmp_path: Path
    ) -> None:
        media_store = MediaAssetStore(tmp_path / "media")
        next_response: list[LLMResponse[Any] | Exception] = []

        async def _scripted_handler(
            req: LLMGenerateRequest[Any],
            _cb: StreamEventCallback | None,
        ) -> LLMResponse[Any]:
            item = next_response.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        p_kev = _RecordingProvider("custom:kev_err", handler=_scripted_handler)
        gateway = _build_gateway_with_providers(
            tmp_path,
            {"custom:kev_err": p_kev},
            tier_routes={
                "TIER1_ADVISOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER2_CHIEF": RouteTargetDTO(profile_id="mock:deterministic"),
                "TIER3_EXECUTOR": RouteTargetDTO(profile_id="mock:deterministic"),
                "JEV_COLDSTART": RouteTargetDTO(profile_id="custom:kev_err"),
            },
        )
        factory = ModelFactory(media_store=media_store, gateway=gateway)

        rank_req = _make_action_rank_request()
        esc_req = _make_escalation_request()
        scored_ok = KevScoredActionDTO(
            candidate_id="cand_a",
            rank_tier=ActionRankTierEnum.VIABLE,
            score=0.2,
            confidence=0.7,
        )
        scored_out_of_bounds = KevScoredActionDTO(
            candidate_id="cand_ghost",
            rank_tier=ActionRankTierEnum.OPTIMAL,
            score=0.9,
            confidence=0.9,
        )

        try:
            # 非 KevEvalRequestDTO 入参抛 OrchestratorConfigError
            with pytest.raises(OrchestratorConfigError):
                await factory.evaluate_kev("bad_req")  # type: ignore[arg-type]

            bad_cases: list[tuple[KevEvalRequestDTO, Any]] = [
                # 1. parsed_model is None
                (rank_req, None),
                # 2. task_type 不一致
                (
                    rank_req,
                    KevEvalResultDTO(
                        task_type=KevTaskTypeEnum.STEP_ESCALATION,
                        escalation_level=EscalationLevelEnum.LEVEL_0,
                    ),
                ),
                # 3. ACTION_RANK 空 scored_actions（用 model_construct 绕过 DTO 自校验直达工厂防线）
                (
                    rank_req,
                    KevEvalResultDTO.model_construct(
                        task_type=KevTaskTypeEnum.ACTION_RANK,
                        scored_actions=[],
                        selected_candidate_id=None,
                        escalation_level=None,
                        escalation_reason="",
                        confidence=0.8,
                        backend_used="",
                        latency_ms=0,
                    ),
                ),
                # 4. ACTION_RANK 越界 scored_actions candidate_id
                (
                    rank_req,
                    KevEvalResultDTO(
                        task_type=KevTaskTypeEnum.ACTION_RANK,
                        scored_actions=[scored_out_of_bounds],
                        selected_candidate_id="cand_ghost",
                    ),
                ),
                # 5. ACTION_RANK 越界 selected_candidate_id
                (
                    rank_req,
                    KevEvalResultDTO.model_construct(
                        task_type=KevTaskTypeEnum.ACTION_RANK,
                        scored_actions=[scored_ok],
                        selected_candidate_id="cand_ghost",
                        escalation_level=None,
                        escalation_reason="",
                        confidence=0.8,
                        backend_used="",
                        latency_ms=0,
                    ),
                ),
                # 6. STEP_ESCALATION 携带非空 scored_actions
                (
                    esc_req,
                    KevEvalResultDTO(
                        task_type=KevTaskTypeEnum.STEP_ESCALATION,
                        scored_actions=[scored_ok],
                        escalation_level=EscalationLevelEnum.LEVEL_0,
                    ),
                ),
                # 7. STEP_ESCALATION 携带非空 selected_candidate_id
                (
                    esc_req,
                    KevEvalResultDTO(
                        task_type=KevTaskTypeEnum.STEP_ESCALATION,
                        selected_candidate_id="cand_a",
                        escalation_level=EscalationLevelEnum.LEVEL_0,
                    ),
                ),
            ]

            for req_obj, bad_parsed in bad_cases:
                next_response.append(
                    _make_llm_response(
                        role_tier="JEV_COLDSTART",
                        profile_id="custom:kev_err",
                        text="{}",
                        parsed_model=bad_parsed,
                    )
                )
                with pytest.raises(StructuredOutputError):
                    await factory.evaluate_kev(req_obj)

            # 底层网关异常原样透传
            next_response.append(ProviderTimeoutError("kev backend timed out", provider_id="custom:kev_err"))
            with pytest.raises(ProviderTimeoutError, match="kev backend timed out"):
                await factory.evaluate_kev(rank_req)
        finally:
            await factory.aclose()

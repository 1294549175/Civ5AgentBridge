"""M3S2（最小抽象层、动态注册表、无状态工具与 Mock 桩）离线单元测试套件。

覆盖范围：
    - WP1：
      * A-01：M3S2 新增模块静态 AST 零耦合与规范审计；
      * A-02：`LLMGenerateRequest` 冻结/校验与 `BaseLLMProvider` 最小 4 抽象成员契约；
      * A-03：`ProviderRegistry` 动态扩展（如 `"workbuddy"`）、缓存复用、异常快速失败、
        `aclose_all()` 容错清理及 `create_default_registry()` 按需探测注册（D-01）。
    - WP2：
      * A-04：`json_utils` 围栏剥离/嵌套转义抽取、紧凑 Schema 与脱敏 `StructuredOutputError` 校验；
      * A-05：`PromptWorkspaceBuilder` 三模式注入、跨模式残留清理、SHA-256 去重、原子覆写与防路径穿越。
    - WP3：
      * A-06：`DeterministicMockProvider` 7 类内置标签、同步/异步 handler、轻量 Schema 反射回退、
        纯文本回退、分段 `THINKING`/`TEXT` 流式事件、`simulated_delay_ms` 异步延迟与默认注册表端到端闭环；
      * A-07：`llm_gateway/__init__.py` 顶层包导出完整性（保留 M3S1 29 符号 + 增量导出 M3S2 符号）。
"""

from __future__ import annotations

import ast
import asyncio
import dataclasses
import importlib.util
import json
import logging
import math
import time
from pathlib import Path
from typing import Any, Literal

import pytest
from pydantic import BaseModel, Field, model_validator

import civ5_agent_console.llm_gateway as llm_gateway_pkg
from civ5_agent_console.llm_gateway.base import (
    BaseLLMProvider,
    LLMGenerateRequest,
    StreamEventCallback,
    TModel,
)
from civ5_agent_console.llm_gateway.config import (
    CustomProfileConfig,
    LlmGatewayConfig,
    MockProfileConfig,
    ProviderProfileConfig,
)
from civ5_agent_console.llm_gateway.errors import (
    REDACTED_PLACEHOLDER,
    LlmConfigError,
    StructuredOutputError,
)
from civ5_agent_console.llm_gateway.json_utils import (
    compact_json_schema,
    extract_first_json_object,
    parse_and_validate_model,
)
from civ5_agent_console.llm_gateway.mock_provider import (
    BUILTIN_CALL_TAGS,
    DeterministicMockProvider,
    MockHandler,
)
from civ5_agent_console.llm_gateway.prompt_workspace import (
    ANTI_TOOL_CALL_GUARD_TEXT,
    PreparedWorkspace,
    PromptWorkspaceBuilder,
)
from civ5_agent_console.llm_gateway.registry import (
    ProviderRegistry,
    create_default_registry,
)
from civ5_agent_console.schemas.llm import (
    LLMResponse,
    LLMResponseMeta,
    ProviderCapabilities,
    ProviderHealthDTO,
    StreamEvent,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LLM_GATEWAY_DIR = PROJECT_ROOT / "src" / "civ5_agent_console" / "llm_gateway"
M3S2_MODULE_NAMES = (
    "base.py",
    "registry.py",
    "json_utils.py",
    "prompt_workspace.py",
    "mock_provider.py",
)
FORBIDDEN_IMPORT_ROOTS = frozenset({"openai", "httpx", "tests"})


class _SampleDecision(BaseModel):
    """用于泛型 `LLMGenerateRequest` / `LLMResponse` 校验的轻量测试模型。"""

    action: str
    priority: int = 1


class _DummyWorkbuddyProvider(BaseLLMProvider):
    """模拟外部第三方 CLI 驱动（如 `workbuddy`）的最小合规实现。"""

    def __init__(
        self,
        profile: ProviderProfileConfig,
        gateway_config: LlmGatewayConfig,
        *,
        fail_on_close: bool = False,
    ) -> None:
        self._profile = profile
        self._gateway_config = gateway_config
        self._fail_on_close = fail_on_close
        self.closed = False

    @property
    def profile_id(self) -> str:
        return self._profile.profile_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_type=self._profile.provider_type,
            supports_streaming=True,
            supports_thinking_stream=False,
            supports_conversation_resume=True,
            supports_skill_workspace=True,
            supports_mcp_passthrough=False,
        )

    async def generate(
        self,
        request: LLMGenerateRequest[TModel],
        on_stream_event: StreamEventCallback | None = None,
    ) -> LLMResponse[TModel]:
        if on_stream_event is not None:
            await on_stream_event(
                StreamEvent(
                    role_tier=request.role_tier,
                    chunk_type="TEXT",
                    content="ok",
                    provider_id=self.profile_id,
                    seq=0,
                )
            )
        return LLMResponse[TModel](
            text="ok",
            backend_used=self.profile_id,
            latency_ms=1,
            meta=LLMResponseMeta(
                role_tier=request.role_tier,
                provider_type=self._profile.provider_type,
                profile_id=self.profile_id,
                backend_used=self.profile_id,
                latency_ms=1,
            ),
        )

    async def health_check(self, timeout_sec: float = 10.0) -> ProviderHealthDTO:
        return ProviderHealthDTO(
            profile_id=self.profile_id,
            provider_type=self._profile.provider_type,
            available=True,
            latency_ms=0,
            detail="workbuddy ok",
        )

    async def aclose(self) -> None:
        self.closed = True
        if self._fail_on_close:
            raise RuntimeError(f"模拟关闭失败: {self.profile_id}")


def _collect_docstring_ids(tree: ast.AST) -> set[int]:
    """收集模块、类与函数首个 docstring 常量节点 ID。"""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr):
                val = body[0].value
                if isinstance(val, ast.Constant) and isinstance(val.value, str):
                    ids.add(id(val))
    return ids


# =============================================================================
# A-01：M3S2 静态 AST 零耦合与规范审计
# =============================================================================


def test_m3s2_ast_zero_coupling_and_hygiene() -> None:
    """验真 M3S2 已落地模块满足零耦合、零标准输出、非 docstring 零禁用字面量约束。"""
    existing_files = [
        LLM_GATEWAY_DIR / name for name in M3S2_MODULE_NAMES if (LLM_GATEWAY_DIR / name).is_file()
    ]
    assert (LLM_GATEWAY_DIR / "base.py") in existing_files
    assert (LLM_GATEWAY_DIR / "registry.py") in existing_files
    assert (LLM_GATEWAY_DIR / "json_utils.py") in existing_files
    assert (LLM_GATEWAY_DIR / "prompt_workspace.py") in existing_files

    violations: list[str] = []
    forbidden_flag = "-" * 2 + "agent"

    for py_file in existing_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        doc_ids = _collect_docstring_ids(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                violations.append(f"{py_file.name}:{node.lineno} 禁止调用 print()")
            elif (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "sys"
                and node.attr == "stdout"
            ):
                violations.append(f"{py_file.name}:{node.lineno} 禁止访问 sys.stdout")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in FORBIDDEN_IMPORT_ROOTS or "mcp_server" in alias.name:
                        violations.append(f"{py_file.name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                root = mod.split(".")[0] if mod else ""
                names = [alias.name for alias in node.names]
                if (
                    root in FORBIDDEN_IMPORT_ROOTS
                    or "mcp_server" in mod
                    or any("mcp_server" in n for n in names)
                ):
                    violations.append(f"{py_file.name}:{node.lineno} 禁止从 {mod} 导入 {names}")
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in doc_ids
                and forbidden_flag in node.value
            ):
                violations.append(f"{py_file.name}:{node.lineno} 代码字面量包含禁止参数")

    assert violations == []


# =============================================================================
# A-02：BaseLLMProvider 最小抽象契约与 LLMGenerateRequest 校验
# =============================================================================


def test_llm_generate_request_defaults_and_frozen() -> None:
    """验真 `LLMGenerateRequest` 默认字段、泛型标注与冻结不可变性。"""
    req = LLMGenerateRequest[_SampleDecision](
        role_tier="TIER1_ADVISOR",
        prompt="分析当前首都周边地块并制定开局规划",
        system_prompt="你是文明5战略顾问。",
        response_model=_SampleDecision,
    )
    assert req.role_tier == "TIER1_ADVISOR"
    assert req.effort == "low"
    assert req.enable_thinking is False
    assert req.allow_mcp_tools is False
    assert req.timeout_sec is None
    assert req.conversation_id is None
    assert req.call_tag is None
    assert req.model_override is None

    with pytest.raises(dataclasses.FrozenInstanceError):
        req.prompt = "尝试篡改"  # type: ignore[misc]


@pytest.mark.parametrize("bad_prompt", ["", "   ", "\n\t  "])
def test_llm_generate_request_rejects_blank_prompt(bad_prompt: str) -> None:
    """验真 `LLMGenerateRequest` 拦截空字符串与纯空白提示词。"""
    with pytest.raises(ValueError, match="prompt"):
        LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt=bad_prompt,
            system_prompt="系统指令",
        )


@pytest.mark.parametrize("bad_timeout", [0, 0.0, -1.5, math.nan, math.inf, -math.inf, True, False])
def test_llm_generate_request_rejects_invalid_timeout(bad_timeout: Any) -> None:
    """验真 `LLMGenerateRequest` 拦截非正、非有限或布尔类型的 `timeout_sec`。"""
    with pytest.raises(ValueError, match="timeout_sec"):
        LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="执行战术评估",
            system_prompt="系统指令",
            timeout_sec=bad_timeout,
        )


async def test_base_llm_provider_minimal_abstract_contract() -> None:
    """验真 `BaseLLMProvider` 仅要求 4 个抽象成员且默认 `aclose()` 为空异步实现。"""
    assert BaseLLMProvider.__abstractmethods__ == frozenset(
        {"profile_id", "capabilities", "generate", "health_check"}
    )

    class _IncompleteProvider(BaseLLMProvider):
        @property
        def profile_id(self) -> str:
            return "incomplete:1"

        @property
        def capabilities(self) -> ProviderCapabilities:
            return ProviderCapabilities(
                provider_type="incomplete",
                supports_streaming=False,
                supports_thinking_stream=False,
                supports_conversation_resume=False,
                supports_skill_workspace=False,
                supports_mcp_passthrough=False,
            )

        async def generate(
            self,
            request: LLMGenerateRequest[TModel],
            on_stream_event: StreamEventCallback | None = None,
        ) -> LLMResponse[TModel]:
            raise NotImplementedError

    with pytest.raises(TypeError):
        _IncompleteProvider()  # type: ignore[abstract]

    class _MinimalValidProvider(_IncompleteProvider):
        async def health_check(self, timeout_sec: float = 10.0) -> ProviderHealthDTO:
            return ProviderHealthDTO(
                profile_id=self.profile_id,
                provider_type="incomplete",
                available=True,
                latency_ms=0,
            )

    provider = _MinimalValidProvider()
    assert await provider.aclose() is None


# =============================================================================
# A-03：ProviderRegistry 动态扩展、实例缓存、异常拦截与容错清理
# =============================================================================


async def test_registry_custom_provider_zero_invasive_and_cache_reuse() -> None:
    """验真外部自定义 `provider_type`（如 `'workbuddy'`）零侵入注册与按 `profile_id` 缓存复用。"""
    gateway_config = LlmGatewayConfig.load(env={})
    registry = ProviderRegistry()
    created_calls: list[str] = []

    def _workbuddy_factory(
        profile: ProviderProfileConfig,
        cfg: LlmGatewayConfig,
    ) -> BaseLLMProvider:
        created_calls.append(profile.profile_id)
        return _DummyWorkbuddyProvider(profile, cfg)

    registry.register("workbuddy", _workbuddy_factory)
    assert registry.list_registered_types() == ["workbuddy"]

    profile_a = CustomProfileConfig(
        profile_id="workbuddy:fast",
        provider_type="workbuddy",
        options={"mode": "fast"},
    )
    profile_b = CustomProfileConfig(
        profile_id="workbuddy:deep",
        provider_type="workbuddy",
        options={"mode": "deep"},
    )

    inst_a1 = registry.get_or_create(profile_a, gateway_config)
    inst_a2 = registry.get_or_create(profile_a, gateway_config)
    inst_b = registry.get_or_create(profile_b, gateway_config)

    assert inst_a1 is inst_a2
    assert inst_a1 is not inst_b
    assert created_calls == ["workbuddy:fast", "workbuddy:deep"]

    events: list[StreamEvent] = []

    async def _collect(ev: StreamEvent) -> None:
        events.append(ev)

    resp = await inst_a1.generate(
        LLMGenerateRequest(role_tier="TIER3_EXECUTOR", prompt="测试生成", system_prompt="指令"),
        on_stream_event=_collect,
    )
    assert resp.text == "ok"
    assert len(events) == 1
    assert events[0].provider_id == "workbuddy:fast"


def test_registry_validation_duplicate_overwrite_and_unregister() -> None:
    """验真 `register` / `unregister` 参数校验、重复注册拦截、显式覆盖与未知类型快速失败。"""
    gateway_config = LlmGatewayConfig.load(env={})
    registry = ProviderRegistry()

    with pytest.raises(LlmConfigError, match="provider_type"):
        registry.register("   ", lambda p, c: _DummyWorkbuddyProvider(p, c))

    with pytest.raises(LlmConfigError, match="可调用"):
        registry.register("workbuddy", "not_callable")  # type: ignore[arg-type]

    registry.register("workbuddy", lambda p, c: _DummyWorkbuddyProvider(p, c))

    # 重复注册且 overwrite=False 必须快速失败
    with pytest.raises(LlmConfigError, match="已注册"):
        registry.register("workbuddy", lambda p, c: _DummyWorkbuddyProvider(p, c))

    # overwrite=True 允许显式替换
    override_called: list[bool] = []

    def _override_factory(p: ProviderProfileConfig, c: LlmGatewayConfig) -> BaseLLMProvider:
        override_called.append(True)
        return _DummyWorkbuddyProvider(p, c)

    registry.register("workbuddy", _override_factory, overwrite=True)
    profile = CustomProfileConfig(profile_id="workbuddy:v2", provider_type="workbuddy")
    registry.get_or_create(profile, gateway_config)
    assert override_called == [True]

    # 注销后新建其他 profile_id 必须抛 LlmConfigError，绝不静默降级
    registry.unregister("workbuddy")
    assert registry.list_registered_types() == []
    with pytest.raises(LlmConfigError, match="未注册的 provider_type"):
        registry.get_or_create(
            CustomProfileConfig(profile_id="workbuddy:v3", provider_type="workbuddy"),
            gateway_config,
        )

    # 重复注销不存在类型抛 LlmConfigError
    with pytest.raises(LlmConfigError, match="无法注销未注册"):
        registry.unregister("workbuddy")


def test_registry_wraps_factory_errors_and_invalid_return_type() -> None:
    """验真工厂构造抛错或返回非 `BaseLLMProvider` 时统一抛 `LlmConfigError`。"""
    gateway_config = LlmGatewayConfig.load(env={})
    registry = ProviderRegistry()

    def _boom_factory(p: ProviderProfileConfig, c: LlmGatewayConfig) -> BaseLLMProvider:
        raise RuntimeError("连接池初始化失败")

    def _bad_return_factory(p: ProviderProfileConfig, c: LlmGatewayConfig) -> Any:
        return {"not": "a_provider"}

    registry.register("boom", _boom_factory)
    registry.register("bad_return", _bad_return_factory)

    with pytest.raises(LlmConfigError, match="连接池初始化失败"):
        registry.get_or_create(
            CustomProfileConfig(profile_id="boom:1", provider_type="boom"),
            gateway_config,
        )

    with pytest.raises(LlmConfigError, match="BaseLLMProvider"):
        registry.get_or_create(
            CustomProfileConfig(profile_id="bad_return:1", provider_type="bad_return"),
            gateway_config,
        )


async def test_registry_aclose_all_fault_tolerance_and_cache_clear(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """验真 `aclose_all()` 在单个实例关闭抛错时仍释放其余实例并清空缓存（M3-R06）。"""
    gateway_config = LlmGatewayConfig.load(env={})
    registry = ProviderRegistry()
    created: list[_DummyWorkbuddyProvider] = []

    def _factory(profile: ProviderProfileConfig, cfg: LlmGatewayConfig) -> BaseLLMProvider:
        fail_flag = bool(getattr(profile, "options", {}).get("fail_close", False))
        inst = _DummyWorkbuddyProvider(profile, cfg, fail_on_close=fail_flag)
        created.append(inst)
        return inst

    registry.register("workbuddy", _factory)

    p1 = CustomProfileConfig(
        profile_id="workbuddy:1", provider_type="workbuddy", options={"fail_close": False}
    )
    p2 = CustomProfileConfig(
        profile_id="workbuddy:2", provider_type="workbuddy", options={"fail_close": True}
    )
    p3 = CustomProfileConfig(
        profile_id="workbuddy:3", provider_type="workbuddy", options={"fail_close": False}
    )

    inst1 = registry.get_or_create(p1, gateway_config)
    inst2 = registry.get_or_create(p2, gateway_config)
    inst3 = registry.get_or_create(p3, gateway_config)

    with caplog.at_level(logging.WARNING):
        await registry.aclose_all()

    assert all(inst.closed for inst in created)
    assert any("workbuddy:2" in rec.message for rec in caplog.records)

    # 缓存已清空：再次获取应创建新实例
    inst1_new = registry.get_or_create(p1, gateway_config)
    assert inst1_new is not inst1
    assert inst2.closed and inst3.closed


def test_create_default_registry_progressive_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """验真 `create_default_registry()` 的 D-01 分阶段按需探测与延迟工厂行为。"""
    gateway_config = LlmGatewayConfig.load(env={})

    # 1. 当前 S3A/S3B 未落地时，不报错且固定包含 mock
    registry = create_default_registry()
    assert "mock" in registry.list_registered_types()
    if importlib.util.find_spec("civ5_agent_console.llm_gateway.agy_provider") is None:
        assert "agy" not in registry.list_registered_types()
    if importlib.util.find_spec("civ5_agent_console.llm_gateway.openai_api_provider") is None:
        assert "openai_api" not in registry.list_registered_types()

    # 若 mock_provider.py 尚未落地（WP1 阶段），延迟工厂应抛出清晰的 LlmConfigError
    if importlib.util.find_spec("civ5_agent_console.llm_gateway.mock_provider") is None:
        with pytest.raises(LlmConfigError, match="尚未就绪"):
            registry.get_or_create(
                MockProfileConfig(profile_id="mock:deterministic"),
                gateway_config,
            )

    # 2. 模拟未来 M3-S3A / M3-S3B 模块已落地，验证按需自动探测注册
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, package: str | None = None) -> Any:
        if name in {
            "civ5_agent_console.llm_gateway.agy_provider",
            "civ5_agent_console.llm_gateway.openai_api_provider",
        }:
            return object()
        return real_find_spec(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    probed_registry = create_default_registry()
    assert probed_registry.list_registered_types() == ["agy", "mock", "openai_api"]


# =============================================================================
# A-04：json_utils 稳健 JSON 抽取、紧凑 Schema 与脱敏校验
# =============================================================================


class _NestedTarget(BaseModel):
    """用于验证嵌套对象与中文描述 Schema 压缩的测试模型。"""

    city_name: str = Field(description="目标城市名称")
    turn: int = Field(ge=1, description="生效回合数")


class _StructuredOrder(BaseModel):
    """用于验证 `parse_and_validate_model` 正常与异常分支的复合模型。"""

    action: str = Field(min_length=1, description="执行动作")
    note: str = ""
    target: _NestedTarget


def test_extract_first_json_object_fenced_nested_and_escaped() -> None:
    """验真围栏剥离、中文前后缀、嵌套花括号、转义引号与多 JSON 仅取首个。"""
    raw_fenced = (
        "以下是本回合战略建议（注意：说明文字中的孤立 { 符号不应干扰）：\n"
        "```json\n"
        '{"action": "BUILD", "note": "含花括号 {inner} 与引号 \\"ok\\" 及反斜杠 \\\\", '
        '"target": {"city_name": "北京", "turn": 12}}\n'
        "```\n"
        '附带第二个对象：{"action": "IGNORED", "target": {"city_name": "上海", "turn": 99}}'
    )
    extracted = extract_first_json_object(raw_fenced)
    parsed = json.loads(extracted)
    assert parsed["action"] == "BUILD"
    assert parsed["note"] == '含花括号 {inner} 与引号 "ok" 及反斜杠 \\'
    assert parsed["target"] == {"city_name": "北京", "turn": 12}

    # 无围栏脏前后缀 + 多对象仅取首个
    raw_plain = '前缀说明 {"a": {"b": 1}} 中间噪音 {"c": 2} 尾部'
    assert extract_first_json_object(raw_plain) == '{"a": {"b": 1}}'


@pytest.mark.parametrize(
    "bad_text",
    [
        "",
        "   \n\t ",
        "纯自然语言输出，没有任何对象结构",
        '{"action": "BUILD", "target": {"city_name": "北京"',
    ],
)
def test_extract_first_json_object_rejects_invalid_inputs(bad_text: str) -> None:
    """验真非法/缺失/未闭合文本均抛出 `ValueError`。"""
    with pytest.raises(ValueError):
        extract_first_json_object(bad_text)


def test_compact_json_schema_output_and_type_guard() -> None:
    """验真 `compact_json_schema` 输出紧凑合法 JSON 且保留中文描述。"""
    compact = compact_json_schema(_StructuredOrder)
    assert "\n" not in compact
    assert ": " not in compact
    assert ", " not in compact
    assert "目标城市名称" in compact
    assert json.loads(compact) == _StructuredOrder.model_json_schema()

    with pytest.raises(TypeError, match="BaseModel"):
        compact_json_schema(dict)  # type: ignore[arg-type]


def test_parse_and_validate_model_success_and_redacted_errors() -> None:
    """验真校验成功返回二元组，以及抽取/校验失败抛出脱敏 `StructuredOutputError`。"""
    raw_ok = (
        "分析完成：\n```json\n"
        '{"action": "FOUND_CITY", "note": "高产能丘陵", '
        '"target": {"city_name": "长安", "turn": 3}}\n```'
    )
    model_obj, data_dict = parse_and_validate_model(
        raw_ok,
        _StructuredOrder,
        provider_id="mock:test",
    )
    assert isinstance(model_obj, _StructuredOrder)
    assert model_obj.action == "FOUND_CITY"
    assert model_obj.target.city_name == "长安"
    assert data_dict == {
        "action": "FOUND_CITY",
        "note": "高产能丘陵",
        "target": {"city_name": "长安", "turn": 3},
    }

    # 抽取失败时：raw_preview 与错误消息必须自动脱敏密钥
    secret_raw = "调用失败，附带凭证 sk-supersecretkey987654321 与 Bearer abcdef1234567890"
    with pytest.raises(StructuredOutputError) as extract_exc_info:
        parse_and_validate_model(secret_raw, _StructuredOrder, provider_id="openai:prod")
    extract_err = extract_exc_info.value
    assert extract_err.provider_id == "openai:prod"
    assert "sk-supersecretkey987654321" not in extract_err.raw_preview
    assert "abcdef1234567890" not in extract_err.raw_preview
    assert REDACTED_PLACEHOLDER in extract_err.raw_preview
    assert len(extract_err.validation_errors) == 1

    # Pydantic 字段校验失败时：携带结构化 validation_errors 并脱敏敏感凭证
    invalid_schema_raw = (
        '{"action": "", "note": "api_key=my_secret_token_9999", '
        '"target": {"city_name": "洛阳", "turn": 0}}'
    )
    with pytest.raises(StructuredOutputError) as val_exc_info:
        parse_and_validate_model(invalid_schema_raw, _StructuredOrder, provider_id="agy:default")
    val_err = val_exc_info.value
    assert val_err.provider_id == "agy:default"
    assert "my_secret_token_9999" not in val_err.raw_preview
    assert REDACTED_PLACEHOLDER in val_err.raw_preview
    assert len(val_err.validation_errors) >= 2
    # 确保 validation_errors 可安全 JSON 序列化
    json.dumps(val_err.validation_errors, ensure_ascii=False)


# =============================================================================
# A-05：PromptWorkspaceBuilder 三模式注入、去重、原子覆写与残留清理
# =============================================================================


def test_prompt_workspace_skill_mode_cleanup_and_dedup(tmp_path: Path) -> None:
    """验真 `SKILL_WORKSPACE` 写入 `SKILL.md`、清理残留 `GEMINI.md` 及 SHA-256 去重。"""
    builder = PromptWorkspaceBuilder(tmp_path)
    expected_cwd = (tmp_path / "tier1_advisor_skill_workspace").resolve()
    expected_cwd.mkdir(parents=True, exist_ok=True)
    stale_rule = expected_cwd / "GEMINI.md"
    stale_rule.write_text("旧规则残留", encoding="utf-8")

    ws1 = builder.prepare(
        "TIER1_ADVISOR",
        "你是文明5最高战略顾问，负责宏观科技与外交规划。",
        "SKILL_WORKSPACE",
    )
    assert isinstance(ws1, PreparedWorkspace)
    assert ws1.cwd == expected_cwd
    assert ws1.injection_mode == "SKILL_WORKSPACE"
    assert ws1.written is True
    assert not stale_rule.exists()

    expected_skill = expected_cwd / ".agents" / "skills" / "civ5-tier1_advisor" / "SKILL.md"
    assert ws1.injected_file == expected_skill
    assert expected_skill.is_file()
    skill_text = expected_skill.read_text(encoding="utf-8")
    assert "name: civ5-tier1_advisor" in skill_text
    assert "文明5最高战略顾问" in skill_text
    assert ANTI_TOOL_CALL_GUARD_TEXT in skill_text
    assert "civ5-tier1_advisor" in ws1.prompt_prefix

    # 同内容二次调用：命中 SHA-256 内存去重，不重复写盘
    ws2 = builder.prepare(
        "TIER1_ADVISOR",
        "你是文明5最高战略顾问，负责宏观科技与外交规划。",
        "SKILL_WORKSPACE",
    )
    assert ws2.written is False

    # 新建 builder 实例指向同一目录：命中磁盘 SHA-256 去重，不重复写盘
    fresh_builder = PromptWorkspaceBuilder(tmp_path)
    ws3 = fresh_builder.prepare(
        "TIER1_ADVISOR",
        "你是文明5最高战略顾问，负责宏观科技与外交规划。",
        "SKILL_WORKSPACE",
    )
    assert ws3.written is False

    # 变更提示词正文：原子覆写并无临时文件残留
    ws4 = builder.prepare(
        "TIER1_ADVISOR",
        "你是文明5最高战略顾问（更新版）。",
        "SKILL_WORKSPACE",
    )
    assert ws4.written is True
    assert "更新版" in expected_skill.read_text(encoding="utf-8")
    leftover_tmps = list(expected_skill.parent.glob("*.tmp"))
    assert leftover_tmps == []


def test_prompt_workspace_rule_mode_and_mcp_guard_toggle(tmp_path: Path) -> None:
    """验真 `RULE_WORKSPACE` 写入 `GEMINI.md`、清理残留 `.agents/skills` 及 `allow_mcp_tools` 切换。"""
    builder = PromptWorkspaceBuilder(tmp_path)
    expected_cwd = (tmp_path / "tier2_chief_rule_workspace").resolve()
    stale_skill = expected_cwd / ".agents" / "skills" / "civ5-tier2_chief" / "SKILL.md"
    stale_skill.parent.mkdir(parents=True, exist_ok=True)
    stale_skill.write_text("旧技能残留", encoding="utf-8")

    # allow_mcp_tools=True 时不附加防误调声明
    ws1 = builder.prepare(
        "TIER2_CHIEF",
        "你是总参谋长，可按需调用游戏状态查询工具。",
        "RULE_WORKSPACE",
        allow_mcp_tools=True,
    )
    assert ws1.cwd == expected_cwd
    assert ws1.written is True
    assert not (expected_cwd / ".agents" / "skills").exists()
    rule_file = expected_cwd / "GEMINI.md"
    assert ws1.injected_file == rule_file
    rule_text_allow = rule_file.read_text(encoding="utf-8")
    assert "总参谋长" in rule_text_allow
    assert ANTI_TOOL_CALL_GUARD_TEXT not in rule_text_allow

    # 切换 allow_mcp_tools=False：内容变化，重新原子覆写并附加防误调声明
    ws2 = builder.prepare(
        "TIER2_CHIEF",
        "你是总参谋长，可按需调用游戏状态查询工具。",
        "RULE_WORKSPACE",
        allow_mcp_tools=False,
    )
    assert ws2.written is True
    assert ANTI_TOOL_CALL_GUARD_TEXT in rule_file.read_text(encoding="utf-8")


def test_prompt_workspace_inline_mode_keeps_empty_dir(tmp_path: Path) -> None:
    """验真 `INLINE_PROMPT` 清理全部残留文件、保持空目录并将完整系统指令内联进前缀。"""
    builder = PromptWorkspaceBuilder(tmp_path)
    expected_cwd = (tmp_path / "tier3_executor_inline_prompt").resolve()
    (expected_cwd / ".agents" / "skills" / "old").mkdir(parents=True, exist_ok=True)
    (expected_cwd / ".agents" / "skills" / "old" / "SKILL.md").write_text("stale", encoding="utf-8")
    (expected_cwd / "GEMINI.md").write_text("stale", encoding="utf-8")

    ws = builder.prepare(
        "TIER3_EXECUTOR",
        "你是前线执行官，严格按 JSON 协议输出指令。",
        "INLINE_PROMPT",
        allow_mcp_tools=False,
    )
    assert ws.cwd == expected_cwd
    assert ws.injected_file is None
    assert ws.written is False
    assert list(expected_cwd.iterdir()) == []
    assert "前线执行官" in ws.prompt_prefix
    assert ANTI_TOOL_CALL_GUARD_TEXT in ws.prompt_prefix


def test_prompt_workspace_rejects_invalid_args_and_path_traversal(tmp_path: Path) -> None:
    """验真非法根目录、未知角色/模式及路径穿越均快速抛出 `LlmConfigError`。"""
    with pytest.raises(LlmConfigError, match="workspace_root"):
        PromptWorkspaceBuilder("   ")

    builder = PromptWorkspaceBuilder(tmp_path)
    assert builder.workspace_root == tmp_path.resolve()

    with pytest.raises(LlmConfigError, match="role_tier"):
        builder.prepare("../escape", "指令", "RULE_WORKSPACE")  # type: ignore[arg-type]

    with pytest.raises(LlmConfigError, match="PromptInjectionMode"):
        builder.prepare("TIER1_ADVISOR", "指令", "UNKNOWN_MODE")  # type: ignore[arg-type]

    with pytest.raises(LlmConfigError, match="越界"):
        builder._assert_within_root(tmp_path.parent)

    with pytest.raises(LlmConfigError, match="越界"):
        builder._assert_within_root(tmp_path)


# =============================================================================
# A-06：DeterministicMockProvider 全分支、轻量反射回退、流式推送与默认注册表闭环
# =============================================================================


class _ReflectionChild(BaseModel):
    """用于验证嵌套 BaseModel 轻量反射回退的子模型。"""

    label: str
    score: float = Field(gt=0.0, lt=10.0)


class _ReflectionTarget(BaseModel):
    """覆盖常见字段类型与基本约束的轻量反射测试模型。"""

    title: str = Field(min_length=4)
    count: int = Field(ge=2)
    ratio: float = Field(ge=0.5)
    active: bool
    mode: Literal["DEFEND", "ADVANCE"]
    tags: list[str] = Field(min_length=1)
    metadata: dict[str, Any]
    optional_note: str | None = None
    child: _ReflectionChild
    default_turn: int = 42


class _StrictCrossFieldModel(BaseModel):
    """具备复杂跨字段校验约束的模型：轻量反射无法自动满足，用于验证错误提示。"""

    start_turn: int = Field(ge=5)
    end_turn: int = Field(ge=1)

    @model_validator(mode="after")
    def _check_strict_range(self) -> "_StrictCrossFieldModel":
        if self.end_turn <= self.start_turn + 10:
            raise ValueError("end_turn 必须大于 start_turn + 10")
        return self


async def test_mock_provider_builtin_seven_exp05_tags() -> None:
    """验真内置 7 类 EXP-05 `call_tag` 全部返回合法结构化字典且副本隔离。"""
    expected_tags = {
        "ADVISOR_INITIAL_DRAFT",
        "CHIEF_INITIAL_DISPATCH",
        "CHIEF_EVAL_ESCALATION_L2",
        "ADVISOR_ESCALATION_ALERT",
        "ADVISOR_REVISED_DIRECTIVE",
        "CHIEF_REVISED_DISPATCH",
        "CHIEF_EVAL_ESCALATION_L1",
    }
    assert BUILTIN_CALL_TAGS == expected_tags

    provider = DeterministicMockProvider()
    assert provider.profile_id == "mock:deterministic"
    assert provider.capabilities.provider_type == "mock"
    assert provider.capabilities.supports_streaming is True
    assert provider.capabilities.supports_thinking_stream is True
    assert provider.capabilities.supports_conversation_resume is True
    assert provider.capabilities.supports_skill_workspace is False
    assert provider.capabilities.supports_mcp_passthrough is False
    assert set(provider.list_supported_tags()) == expected_tags

    expected_top_keys = {
        "ADVISOR_INITIAL_DRAFT": {"advisor_brief_to_player", "work_directive", "next_handoff_draft"},
        "CHIEF_INITIAL_DISPATCH": {"dispatch_summary", "tasks"},
        "CHIEF_EVAL_ESCALATION_L2": {"can_resolve_tactically", "chief_assessment", "replanned_tasks"},
        "ADVISOR_ESCALATION_ALERT": {"urgent_brief_to_player", "recommended_option_index", "options_for_player"},
        "ADVISOR_REVISED_DIRECTIVE": {"advisor_brief_to_player", "work_directive", "next_handoff_draft"},
        "CHIEF_REVISED_DISPATCH": {"dispatch_summary", "tasks"},
        "CHIEF_EVAL_ESCALATION_L1": {"can_resolve_tactically", "chief_assessment", "replanned_tasks"},
    }

    for tag, keys in expected_top_keys.items():
        resp = await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt=f"触发标签 {tag}",
                system_prompt="系统设定",
                call_tag=tag,
            )
        )
        assert resp.structured_data is not None
        assert keys.issubset(resp.structured_data.keys())
        assert json.loads(resp.text) == resp.structured_data
        assert resp.meta.provider_type == "mock"
        assert resp.meta.profile_id == "mock:deterministic"
        assert resp.backend_used == "deterministic-mock"

    # 验证返回字典为深拷贝副本：外部篡改不影响下次调用
    first = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="首次调用",
            system_prompt="指令",
            call_tag="CHIEF_INITIAL_DISPATCH",
        )
    )
    assert first.structured_data is not None
    first.structured_data["dispatch_summary"] = "MUTATED"

    second = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="二次调用",
            system_prompt="指令",
            call_tag="CHIEF_INITIAL_DISPATCH",
        )
    )
    assert second.structured_data is not None
    assert second.structured_data["dispatch_summary"] != "MUTATED"


async def test_mock_provider_custom_sync_and_async_handlers() -> None:
    """验真同步/异步 `register_handler` 优先覆盖、多返回类型校验与注销行为。"""
    provider = DeterministicMockProvider(MockProfileConfig(profile_id="mock:custom"))

    with pytest.raises(ValueError, match="call_tag"):
        provider.register_handler("   ", lambda req: {})

    with pytest.raises(ValueError, match="可调用"):
        provider.register_handler("CUSTOM_TAG", "not_callable")  # type: ignore[arg-type]

    # 1. 同步 handler 优先覆盖内置标签，返回 BaseModel 实例
    def _sync_handler(req: LLMGenerateRequest[Any]) -> _SampleDecision:
        return _SampleDecision(action=f"override:{req.prompt}", priority=9)

    provider.register_handler("ADVISOR_INITIAL_DRAFT", _sync_handler)
    resp_sync = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER1_ADVISOR",
            prompt="优先覆盖",
            system_prompt="指令",
            response_model=_SampleDecision,
            call_tag="ADVISOR_INITIAL_DRAFT",
        )
    )
    assert resp_sync.parsed_model == _SampleDecision(action="override:优先覆盖", priority=9)
    assert resp_sync.structured_data == {"action": "override:优先覆盖", "priority": 9}

    # 2. 异步 handler 返回带围栏的 JSON 字符串
    async def _async_handler(req: LLMGenerateRequest[Any]) -> str:
        await asyncio.sleep(0)
        return f'说明前缀\n```json\n{{"action": "async:{req.role_tier}", "priority": 5}}\n```'

    provider.register_handler("CUSTOM_ASYNC_TAG", _async_handler)
    assert "CUSTOM_ASYNC_TAG" in provider.list_supported_tags()

    resp_async = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER3_EXECUTOR",
            prompt="异步测试",
            system_prompt="指令",
            response_model=_SampleDecision,
            call_tag="CUSTOM_ASYNC_TAG",
        )
    )
    assert resp_async.parsed_model == _SampleDecision(action="async:TIER3_EXECUTOR", priority=5)

    # 3. handler 返回非法结构化字段时抛 StructuredOutputError
    provider.register_handler("BAD_PAYLOAD_TAG", lambda req: {"priority": "not_an_int"})
    with pytest.raises(StructuredOutputError) as exc_info:
        await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER3_EXECUTOR",
                prompt="非法载荷",
                system_prompt="指令",
                response_model=_SampleDecision,
                call_tag="BAD_PAYLOAD_TAG",
            )
        )
    assert exc_info.value.provider_id == "mock:custom"
    assert len(exc_info.value.validation_errors) >= 1

    # 4. 注销 handler 及注销不存在标签
    provider.unregister_handler("CUSTOM_ASYNC_TAG")
    assert "CUSTOM_ASYNC_TAG" not in provider.list_supported_tags()
    with pytest.raises(KeyError):
        provider.unregister_handler("CUSTOM_ASYNC_TAG")


async def test_mock_provider_schema_reflection_fallback_and_complex_constraint_error() -> None:
    """验真未知 `call_tag` 触发轻量 Schema 反射确定性回退及复杂约束报错引导（D-03）。"""
    provider = DeterministicMockProvider()

    resp = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="未知标签反射测试",
            system_prompt="指令",
            response_model=_ReflectionTarget,
            call_tag="UNKNOWN_FUTURE_TAG",
        )
    )
    assert isinstance(resp.parsed_model, _ReflectionTarget)
    assert len(resp.parsed_model.title) >= 4
    assert resp.parsed_model.count >= 2
    assert resp.parsed_model.ratio >= 0.5
    assert resp.parsed_model.active is False
    assert resp.parsed_model.mode == "DEFEND"
    assert len(resp.parsed_model.tags) >= 1
    assert resp.parsed_model.optional_note is None
    assert 0.0 < resp.parsed_model.child.score < 10.0
    assert resp.parsed_model.default_turn == 42
    assert resp.structured_data == resp.parsed_model.model_dump(mode="json")

    # 同样验证 call_tag=None 触发相同反射回退
    resp_none_tag = await provider.generate(
        LLMGenerateRequest(
            role_tier="JEV_COLDSTART",
            prompt="无标签反射测试",
            system_prompt="指令",
            response_model=_ReflectionTarget,
            call_tag=None,
        )
    )
    assert resp_none_tag.parsed_model == resp.parsed_model

    # 复杂跨字段约束无法由轻量反射满足时，抛出 StructuredOutputError 并提示 register_handler
    with pytest.raises(StructuredOutputError, match="register_handler"):
        await provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="复杂约束模型",
                system_prompt="指令",
                response_model=_StrictCrossFieldModel,
                call_tag="COMPLEX_UNREGISTERED",
            )
        )


async def test_mock_provider_plain_text_fallback_and_health_check() -> None:
    """验真无 `response_model` 纯文本回退、会话 ID 续接、调用计数与健康检查。"""
    provider = DeterministicMockProvider()

    health = await provider.health_check(timeout_sec=3.0)
    assert health == ProviderHealthDTO(
        profile_id="mock:deterministic",
        provider_type="mock",
        available=True,
        latency_ms=0,
        detail="Deterministic mock provider ready",
    )

    resp1 = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER3_EXECUTOR",
            prompt="  汇报前线侦察状态  ",
            system_prompt="你是执行官",
        )
    )
    assert resp1.parsed_model is None
    assert resp1.structured_data is None
    assert "[mock:TIER3_EXECUTOR]" in resp1.text
    assert "汇报前线侦察状态" in resp1.text
    assert resp1.conversation_id == "mock-conv-tier3_executor-001"
    assert resp1.meta.usage.prompt_tokens > 0
    assert resp1.meta.usage.completion_tokens > 0
    assert resp1.meta.usage.total_tokens == (
        resp1.meta.usage.prompt_tokens
        + resp1.meta.usage.completion_tokens
        + resp1.meta.usage.thinking_tokens
    )
    assert provider.call_count == 1

    # 显式传入 conversation_id 应原样透传
    resp2 = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER3_EXECUTOR",
            prompt="续接上一轮",
            system_prompt="你是执行官",
            conversation_id="conv-user-999",
        )
    )
    assert resp2.conversation_id == "conv-user-999"
    assert resp2.meta.conversation_id == "conv-user-999"
    assert provider.call_count == 2


async def test_mock_provider_streaming_thinking_text_and_async_delay() -> None:
    """验真分段 `THINKING`/`TEXT` 流式事件顺序与 `simulated_delay_ms` 异步非阻塞延迟（M3-R06）。"""
    provider = DeterministicMockProvider(
        MockProfileConfig(profile_id="mock:delayed", simulated_delay_ms=30)
    )
    events: list[StreamEvent] = []

    async def _on_event(ev: StreamEvent) -> None:
        events.append(ev)

    concurrent_ticks = 0

    async def _background_ticker() -> None:
        nonlocal concurrent_ticks
        for _ in range(3):
            await asyncio.sleep(0.005)
            concurrent_ticks += 1

    t0 = time.perf_counter()
    resp, _ = await asyncio.gather(
        provider.generate(
            LLMGenerateRequest(
                role_tier="TIER1_ADVISOR",
                prompt="开启思考流并测试异步延迟",
                system_prompt="战略顾问",
                response_model=_SampleDecision,
                enable_thinking=True,
                call_tag="STREAM_TEST",
            ),
            on_stream_event=_on_event,
        ),
        _background_ticker(),
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # 异步延迟生效且并发协程未被阻塞
    assert elapsed_ms >= 20.0
    assert concurrent_ticks == 3
    assert resp.thinking_log != ""
    assert resp.meta.usage.thinking_tokens > 0

    thinking_events = [ev for ev in events if ev.chunk_type == "THINKING"]
    text_events = [ev for ev in events if ev.chunk_type == "TEXT"]
    assert len(thinking_events) >= 1
    assert len(text_events) >= 2
    assert [ev.seq for ev in events] == list(range(len(events)))
    assert all(ev.provider_id == "mock:delayed" for ev in events)
    assert all(ev.role_tier == "TIER1_ADVISOR" for ev in events)
    # 先 THINKING 后 TEXT，且分片拼接严格还原完整输出
    first_text_seq = text_events[0].seq
    assert all(ev.seq < first_text_seq for ev in thinking_events)
    assert "".join(ev.content for ev in thinking_events) == resp.thinking_log
    assert "".join(ev.content for ev in text_events) == resp.text


async def test_create_default_registry_mock_end_to_end() -> None:
    """验真 `create_default_registry()` 端到端构造并复用 `DeterministicMockProvider`。"""
    gateway_config = LlmGatewayConfig.load(env={})
    registry = create_default_registry()

    profile = MockProfileConfig(profile_id="mock:deterministic")
    provider = registry.get_or_create(profile, gateway_config)
    assert isinstance(provider, DeterministicMockProvider)
    assert registry.get_or_create(profile, gateway_config) is provider

    health = await provider.health_check()
    assert health.available is True

    resp = await provider.generate(
        LLMGenerateRequest(
            role_tier="TIER2_CHIEF",
            prompt="端到端验证",
            system_prompt="总参谋长",
            call_tag="CHIEF_EVAL_ESCALATION_L1",
        )
    )
    assert resp.structured_data is not None
    assert resp.structured_data["can_resolve_tactically"] is True

    await registry.aclose_all()


# =============================================================================
# A-07：llm_gateway 顶层包导出完整性（保留 M3S1 29 符号 + 增量导出 M3S2 符号）
# =============================================================================


def test_llm_gateway_package_exports_preserve_m3s1_and_add_m3s2() -> None:
    """验真 `llm_gateway/__init__.py` 完整保留 M3S1 原有 29 符号并增量导出 M3S2 公共符号。"""
    m3s1_expected = {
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
    }
    m3s2_expected = {
        "ANTI_TOOL_CALL_GUARD_TEXT",
        "BUILTIN_CALL_TAGS",
        "BaseLLMProvider",
        "DeterministicMockProvider",
        "LLMGenerateRequest",
        "MockHandler",
        "PreparedWorkspace",
        "PromptWorkspaceBuilder",
        "ProviderFactory",
        "ProviderRegistry",
        "StreamEventCallback",
        "TModel",
        "compact_json_schema",
        "create_default_registry",
        "extract_first_json_object",
        "parse_and_validate_model",
    }

    exported = set(llm_gateway_pkg.__all__)
    assert len(m3s1_expected) == 29
    assert m3s1_expected.issubset(exported)
    assert m3s2_expected.issubset(exported)
    # 按 M3S4-SYNC-06 特批放宽：保留 S1/S2 子集完整性校验，允许后续子模块增量导出新公共符号

    for symbol_name in exported:
        assert hasattr(llm_gateway_pkg, symbol_name), f"顶层包缺少导出符号: {symbol_name}"
    assert llm_gateway_pkg.DeterministicMockProvider is DeterministicMockProvider
    assert llm_gateway_pkg.MockHandler == MockHandler

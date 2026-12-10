# -*- coding: utf-8 -*-
"""
M3S1（共享 LLM DTO 契约、多源配置、脱敏异常与工程底座）自动化测试集。

职责范围：
    - WP1：工程配置（`pyproject.toml`）、核心依赖（`openai` / `httpx` / `pydantic`）
      及 `llm_gateway` / `schemas/llm.py` 的静态 AST 零耦合与红线审计；
    - WP2：共享纯 Pydantic v2 LLM DTO 契约（`schemas/llm.py` 与 `schemas/__init__.py`
      增量导出、基类继承与 `extra="forbid"`、5 个 `Literal` 枚举、7 个核心模型与
      泛型 `LLMResponse[TModel]` 往返序列化）；
    - WP3（后续扩充）：脱敏分层异常与多源冻结配置单元测试。
"""

from __future__ import annotations

import ast
import importlib
import sys
import tomllib
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT_FILE = PROJECT_ROOT / "pyproject.toml"
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
LLM_GATEWAY_DIR = SRC_ROOT / "llm_gateway"
SCHEMAS_LLM_FILE = SRC_ROOT / "schemas" / "llm.py"

SCHEMAS_FORBIDDEN_ROOTS = frozenset({"openai", "httpx", "mcp", "sqlite3", "asyncio", "anyio"})


def _collect_docstring_node_ids(tree: ast.AST) -> set[int]:
    """收集模块、类、函数与异步函数首条 docstring 常量节点 ID，避免文档说明误触发字面量审计。"""
    docstring_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr):
                expr_val = body[0].value
                if isinstance(expr_val, ast.Constant) and isinstance(expr_val.value, str):
                    docstring_ids.add(id(expr_val))
    return docstring_ids


def _is_sys_stdout_attr(node: ast.AST) -> bool:
    """判断 AST 节点是否为 `sys.stdout` 属性访问。"""
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "sys"
        and node.attr == "stdout"
    )


def _is_allowed_schemas_llm_import(
    module_name: str,
    *,
    level: int = 0,
    imported_names: list[str] | None = None,
) -> bool:
    """校验 `schemas/llm.py` 的导入是否严格限定于标准库、`pydantic` 与同包 `.common` / `.schemas`。"""
    if level > 0:
        # 仅允许同包相对导入 `from .common import ...` 或 `from . import common`
        if level != 1:
            return False
        if module_name == "common":
            return True
        if module_name == "" and imported_names is not None:
            return all(name == "common" for name in imported_names)
        return False

    root = module_name.split(".")[0]
    if root in SCHEMAS_FORBIDDEN_ROOTS:
        return False
    if module_name == "civ5_agent_console.mcp_server" or module_name.startswith("civ5_agent_console.mcp_server."):
        return False
    if module_name == "civ5_agent_console.llm_gateway" or module_name.startswith("civ5_agent_console.llm_gateway."):
        return False
    if module_name in {"civ5_agent_console.schemas", "civ5_agent_console.schemas.common"}:
        return True
    if module_name == "civ5_agent_console" and imported_names is not None:
        return all(name == "schemas" for name in imported_names)
    return root == "pydantic" or root in sys.stdlib_module_names


def test_pyproject_declares_m3_dependencies_scripts_and_testpaths() -> None:
    """核验 `pyproject.toml` 已正确声明 M3 核心依赖、CLI 入口与 pytest `testpaths`。"""
    assert PYPROJECT_FILE.is_file(), f"缺少工程配置文件: {PYPROJECT_FILE}"
    data = tomllib.loads(PYPROJECT_FILE.read_text(encoding="utf-8"))

    project = data.get("project", {})
    dependencies = project.get("dependencies", [])
    assert "openai>=1.60" in dependencies, f"core dependencies 缺少 openai>=1.60: {dependencies}"
    assert "httpx>=0.27" in dependencies, f"core dependencies 缺少 httpx>=0.27: {dependencies}"

    scripts = project.get("scripts", {})
    assert scripts.get("civ5-mcp") == "civ5_agent_console.mcp_server.cli:main"
    assert scripts.get("civ5-llm") == "civ5_agent_console.llm_gateway.cli:main"

    pytest_opts = data.get("tool", {}).get("pytest", {}).get("ini_options", {})
    assert pytest_opts.get("testpaths", [])[:2] == ["tests/m2", "tests/m3"]
    assert pytest_opts.get("asyncio_mode") == "auto"
    assert pytest_opts.get("asyncio_default_fixture_loop_scope") == "function"


def test_m3_core_dependencies_and_gateway_package_importable() -> None:
    """核验 `.venv` 中 `openai.AsyncOpenAI`、`httpx.AsyncClient`、`pydantic` v2 与 `llm_gateway` 均可导入。"""
    openai_mod = importlib.import_module("openai")
    assert hasattr(openai_mod, "AsyncOpenAI")

    httpx_mod = importlib.import_module("httpx")
    assert hasattr(httpx_mod, "AsyncClient")

    pydantic_mod = importlib.import_module("pydantic")
    assert getattr(pydantic_mod, "__version__", "").startswith("2.")

    gateway_mod = importlib.import_module("civ5_agent_console.llm_gateway")
    assert hasattr(gateway_mod, "__all__")
    assert isinstance(gateway_mod.__all__, list)


def test_llm_gateway_ast_isolation_and_redlines() -> None:
    """AST 审计 `llm_gateway/*.py`：零 `mcp_server` 导入、零 `print()`/`sys.stdout`、代码字面量零 `--agent`。"""
    py_files = sorted(LLM_GATEWAY_DIR.glob("*.py")) if LLM_GATEWAY_DIR.is_dir() else []
    assert py_files, f"未在 {LLM_GATEWAY_DIR} 找到任何 Python 文件"
    assert any(p.name == "__init__.py" for p in py_files), "llm_gateway 缺少 __init__.py"

    violations: list[str] = []
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        docstring_ids = _collect_docstring_node_ids(tree)
        # D-07 / M3S4-SYNC-07 特批：同步 D-05，仅对终端诊断 CLI（cli.py）豁免 print()/sys.stdout 审计
        allow_stdout = py_file.name == "cli.py"

        for node in ast.walk(tree):
            if (
                not allow_stdout
                and isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                violations.append(f"{py_file.name}:{node.lineno} 禁止调用 print()")
            elif not allow_stdout and _is_sys_stdout_attr(node):
                violations.append(f"{py_file.name}:{node.lineno} 禁止直接访问 sys.stdout")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if "mcp_server" in alias.name:
                        violations.append(f"{py_file.name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                names = [alias.name for alias in node.names]
                if "mcp_server" in mod_name or any("mcp_server" in name for name in names):
                    violations.append(f"{py_file.name}:{node.lineno} 禁止从 {mod_name} 导入 {names}")
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstring_ids
                and "--agent" in node.value
            ):
                violations.append(f"{py_file.name}:{node.lineno} 禁止在代码字面量中出现 '--agent'")

    assert not violations, "llm_gateway 静态红线审计失败: " + "; ".join(violations)


def test_schemas_llm_ast_zero_coupling_if_present() -> None:
    """若 `schemas/llm.py` 已存在，则执行静态 AST 零耦合与零 `print()` 审计（WP1 占位通过，WP2 自动生效）。"""
    if not SCHEMAS_LLM_FILE.is_file():
        assert not SCHEMAS_LLM_FILE.exists()
        return

    tree = ast.parse(SCHEMAS_LLM_FILE.read_text(encoding="utf-8"), filename=str(SCHEMAS_LLM_FILE))
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            violations.append(f"llm.py:{node.lineno} 禁止调用 print()")
        elif _is_sys_stdout_attr(node):
            violations.append(f"llm.py:{node.lineno} 禁止直接访问 sys.stdout")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if not _is_allowed_schemas_llm_import(alias.name):
                    violations.append(f"llm.py:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            names = [alias.name for alias in node.names]
            if not _is_allowed_schemas_llm_import(mod_name, level=node.level, imported_names=names):
                violations.append(f"llm.py:{node.lineno} 禁止从 {mod_name} 导入 {names}")

    assert not violations, "schemas/llm.py 静态零耦合审计失败: " + "; ".join(violations)


# =============================================================================
# WP2：共享纯 Pydantic v2 LLM DTO 契约（`schemas/llm.py`）单元测试
# =============================================================================

EXPECTED_LLM_PUBLIC_SYMBOLS = frozenset(
    {
        "ApiJsonMode",
        "Civ5LlmBaseDTO",
        "EffortLevel",
        "LLMResponse",
        "LLMResponseMeta",
        "PromptInjectionMode",
        "ProviderCapabilities",
        "ProviderHealthDTO",
        "RoleTier",
        "RouteTargetDTO",
        "StreamChunkType",
        "StreamEvent",
        "TokenUsageDTO",
    }
)


def test_schemas_llm_file_exists_for_ast_audit() -> None:
    """确认 WP2 已创建 `schemas/llm.py`，避免 AST 审计走 WP1 跳过分支。"""
    assert SCHEMAS_LLM_FILE.is_file(), f"缺少 WP2 目标文件: {SCHEMAS_LLM_FILE}"


def test_schemas_llm_exports_and_m2_zero_regression() -> None:
    """A-03：核验 `schemas/llm.py` 导出 13 个符号、`schemas.__all__` 达 79 符号且原 M2 66 符号零破坏。"""
    import civ5_agent_console.schemas as schemas_pkg
    from civ5_agent_console.schemas import actions, bridge, common, game_state, llm

    assert len(llm.__all__) >= 13
    assert len(set(llm.__all__)) == len(llm.__all__)
    assert EXPECTED_LLM_PUBLIC_SYMBOLS.issubset(set(llm.__all__))
    assert "TModel" not in llm.__all__

    m2_expected = (
        set(common.__all__)
        | set(game_state.__all__)
        | set(actions.__all__)
        | set(bridge.__all__)
    )
    assert len(m2_expected) >= 66
    assert len(schemas_pkg.__all__) >= 79
    assert len(set(schemas_pkg.__all__)) == len(schemas_pkg.__all__)
    assert m2_expected.issubset(set(schemas_pkg.__all__))
    assert EXPECTED_LLM_PUBLIC_SYMBOLS.issubset(set(schemas_pkg.__all__))

    for symbol in EXPECTED_LLM_PUBLIC_SYMBOLS:
        assert hasattr(llm, symbol), f"schemas.llm 缺少公开符号: {symbol}"
        assert hasattr(schemas_pkg, symbol), f"schemas.__init__ 缺少重导出符号: {symbol}"
        assert getattr(schemas_pkg, symbol) is getattr(llm, symbol)


def test_civ5_llm_base_dto_inheritance_and_extra_forbid() -> None:
    """A-03 / D-01：校验 `Civ5LlmBaseDTO` 继承 `Civ5BaseDTO` 且严格 `extra='forbid'`，同时不破坏 `Civ5BaseDTO`。"""
    from civ5_agent_console.schemas import (
        Civ5BaseDTO,
        Civ5LlmBaseDTO,
        LLMResponse,
        LLMResponseMeta,
        ProviderCapabilities,
        ProviderHealthDTO,
        RouteTargetDTO,
        StreamEvent,
        TokenUsageDTO,
    )

    assert issubclass(Civ5LlmBaseDTO, Civ5BaseDTO)
    assert Civ5BaseDTO.model_config.get("extra") == "ignore"
    assert Civ5LlmBaseDTO.model_config.get("extra") == "forbid"
    assert Civ5LlmBaseDTO.model_config.get("populate_by_name") is True

    class _M2Sample(Civ5BaseDTO):
        name: str

    # M2 基类仍保持 extra="ignore"
    m2_obj = _M2Sample.model_validate({"name": "ok", "__is_object": True})
    assert m2_obj.name == "ok"

    # 全部 7 个 LLM DTO 均满足 isinstance(..., Civ5BaseDTO) 且拒绝未知字段
    valid_meta = {
        "role_tier": "TIER1_ADVISOR",
        "provider_type": "mock",
        "profile_id": "mock:deterministic",
        "backend_used": "mock:deterministic",
        "latency_ms": 5,
    }
    cases: list[tuple[type[Civ5LlmBaseDTO], dict[str, object]]] = [
        (
            StreamEvent,
            {"role_tier": "TIER1_ADVISOR", "chunk_type": "TEXT", "content": "hi"},
        ),
        (TokenUsageDTO, {}),
        (
            ProviderCapabilities,
            {
                "provider_type": "mock",
                "supports_streaming": True,
                "supports_thinking_stream": False,
                "supports_conversation_resume": False,
                "supports_skill_workspace": False,
                "supports_mcp_passthrough": False,
            },
        ),
        (RouteTargetDTO, {"profile_id": "mock:deterministic"}),
        (LLMResponseMeta, valid_meta),
        (
            LLMResponse,
            {
                "text": "ok",
                "backend_used": "mock:deterministic",
                "latency_ms": 5,
                "meta": valid_meta,
            },
        ),
        (
            ProviderHealthDTO,
            {"profile_id": "mock:deterministic", "provider_type": "mock", "available": True},
        ),
    ]
    for model_cls, payload in cases:
        instance = model_cls.model_validate(payload)
        assert isinstance(instance, Civ5LlmBaseDTO)
        assert isinstance(instance, Civ5BaseDTO)
        with pytest.raises(ValidationError):
            model_cls.model_validate({**payload, "unexpected_typo_key": 123})


def test_llm_literal_enums_valid_and_invalid_boundaries() -> None:
    """A-03：校验 5 个 `Literal` 枚举的全部合法值及非法值拦截。"""
    from civ5_agent_console.schemas.llm import (
        ApiJsonMode,
        EffortLevel,
        PromptInjectionMode,
        RoleTier,
        StreamChunkType,
    )

    enum_cases: list[tuple[object, tuple[str, ...], tuple[str, ...]]] = [
        (
            RoleTier,
            ("TIER1_ADVISOR", "TIER2_CHIEF", "TIER3_EXECUTOR", "JEV_COLDSTART"),
            ("TIER4_UNKNOWN", "tier1_advisor", ""),
        ),
        (
            EffortLevel,
            ("low", "medium"),
            ("high", "LOW", ""),
        ),
        (
            StreamChunkType,
            ("THINKING", "TEXT"),
            ("TOOL_CALL", "text", ""),
        ),
        (
            PromptInjectionMode,
            ("SKILL_WORKSPACE", "RULE_WORKSPACE", "INLINE_PROMPT"),
            ("CUSTOM_AGENT", "inline", ""),
        ),
        (
            ApiJsonMode,
            ("none", "json_object", "json_schema"),
            ("strict", "json", ""),
        ),
    ]

    for literal_type, valid_values, invalid_values in enum_cases:
        adapter = TypeAdapter(literal_type)
        for val in valid_values:
            assert adapter.validate_python(val) == val
        for bad in invalid_values:
            with pytest.raises(ValidationError):
                adapter.validate_python(bad)


def test_llm_dto_defaults_and_field_constraints() -> None:
    """A-03：校验各核心 LLM DTO 的默认值、独立可变默认值隔离及字段边界负向约束。"""
    from civ5_agent_console.schemas import (
        LLMResponseMeta,
        ProviderCapabilities,
        ProviderHealthDTO,
        RouteTargetDTO,
        StreamEvent,
        TokenUsageDTO,
    )

    # StreamEvent 默认值与 seq >= 0
    evt = StreamEvent(role_tier="TIER2_CHIEF", chunk_type="THINKING", content="分析局势")
    assert evt.provider_id == ""
    assert evt.seq == 0
    with pytest.raises(ValidationError):
        StreamEvent(role_tier="TIER2_CHIEF", chunk_type="TEXT", content="x", seq=-1)

    # TokenUsageDTO 默认全 0 且非负
    usage = TokenUsageDTO()
    assert (usage.prompt_tokens, usage.completion_tokens, usage.thinking_tokens, usage.total_tokens) == (0, 0, 0, 0)
    for field_name in ("prompt_tokens", "completion_tokens", "thinking_tokens", "total_tokens"):
        with pytest.raises(ValidationError):
            TokenUsageDTO.model_validate({field_name: -1})

    # ProviderCapabilities 非空 provider_type
    caps = ProviderCapabilities(
        provider_type="agy",
        supports_streaming=True,
        supports_thinking_stream=True,
        supports_conversation_resume=True,
        supports_skill_workspace=True,
        supports_mcp_passthrough=False,
    )
    assert ProviderCapabilities.model_validate_json(caps.model_dump_json()) == caps
    with pytest.raises(ValidationError):
        ProviderCapabilities(
            provider_type="",
            supports_streaming=False,
            supports_thinking_stream=False,
            supports_conversation_resume=False,
            supports_skill_workspace=False,
            supports_mcp_passthrough=False,
        )

    # RouteTargetDTO 默认可选字段与 effort 校验
    target = RouteTargetDTO(profile_id="agy:default")
    assert target.model_override is None
    assert target.effort is None
    assert target.enable_thinking is None
    with pytest.raises(ValidationError):
        RouteTargetDTO(profile_id="")
    with pytest.raises(ValidationError):
        RouteTargetDTO.model_validate({"profile_id": "agy:default", "effort": "high"})

    # LLMResponseMeta 默认值及 usage 工厂不共享实例
    meta1 = LLMResponseMeta(
        role_tier="TIER3_EXECUTOR",
        provider_type="openai_api",
        profile_id="api:deepseek",
        backend_used="api:deepseek:deepseek-chat",
        latency_ms=120,
    )
    meta2 = LLMResponseMeta(
        role_tier="TIER3_EXECUTOR",
        provider_type="openai_api",
        profile_id="api:deepseek",
        backend_used="api:deepseek:deepseek-chat",
        latency_ms=120,
    )
    assert meta1.used_schema_fallback is False
    assert meta1.injection_mode_used == "INLINE_PROMPT"
    assert meta1.usage is not meta2.usage
    meta1.usage.total_tokens = 99
    assert meta2.usage.total_tokens == 0

    for bad_field in ("provider_type", "profile_id", "backend_used"):
        with pytest.raises(ValidationError):
            LLMResponseMeta.model_validate(
                {
                    "role_tier": "TIER1_ADVISOR",
                    "provider_type": "mock",
                    "profile_id": "mock:deterministic",
                    "backend_used": "mock:deterministic",
                    "latency_ms": 0,
                    bad_field: "",
                }
            )
    with pytest.raises(ValidationError):
        LLMResponseMeta(
            role_tier="TIER1_ADVISOR",
            provider_type="mock",
            profile_id="mock:deterministic",
            backend_used="mock:deterministic",
            latency_ms=-1,
        )

    # ProviderHealthDTO 可选 latency_ms 与边界
    health = ProviderHealthDTO(profile_id="mock:deterministic", provider_type="mock", available=True)
    assert health.latency_ms is None
    assert health.detail == ""
    assert health.error_code is None
    with pytest.raises(ValidationError):
        ProviderHealthDTO(profile_id="mock:deterministic", provider_type="mock", available=False, latency_ms=-5)
    with pytest.raises(ValidationError):
        ProviderHealthDTO(profile_id="", provider_type="mock", available=False)
    with pytest.raises(ValidationError):
        ProviderHealthDTO(profile_id="mock:deterministic", provider_type="", available=False)


def test_llm_response_generic_model_roundtrip_and_validation() -> None:
    """A-03：校验泛型 `LLMResponse[TModel]` 与嵌套 Pydantic 模型的构造、JSON 往返与负向拦截。"""
    from civ5_agent_console.schemas import (
        Civ5BaseDTO,
        Civ5LlmBaseDTO,
        LLMResponse,
        LLMResponseMeta,
        TokenUsageDTO,
    )

    class _SampleOrder(Civ5LlmBaseDTO):
        action: str
        target_city_id: int

    meta = LLMResponseMeta(
        role_tier="JEV_COLDSTART",
        provider_type="agy",
        profile_id="agy:default",
        backend_used="agy:default",
        latency_ms=345,
        conversation_id="conv-001",
        used_schema_fallback=True,
        injection_mode_used="RULE_WORKSPACE",
        usage=TokenUsageDTO(prompt_tokens=100, completion_tokens=50, thinking_tokens=20, total_tokens=170),
    )
    order = _SampleOrder(action="FOUND_CITY", target_city_id=7)
    resp = LLMResponse[_SampleOrder](
        text='{"action": "FOUND_CITY", "target_city_id": 7}',
        structured_data={"action": "FOUND_CITY", "target_city_id": 7},
        parsed_model=order,
        thinking_log="评估首都落城收益",
        conversation_id="conv-001",
        backend_used="agy:default",
        latency_ms=345,
        meta=meta,
    )

    assert isinstance(resp, Civ5LlmBaseDTO)
    assert isinstance(resp, Civ5BaseDTO)
    assert isinstance(resp.parsed_model, _SampleOrder)

    dumped = resp.model_dump()
    assert dumped["parsed_model"] == {"action": "FOUND_CITY", "target_city_id": 7}
    assert dumped["meta"]["usage"]["total_tokens"] == 170

    raw_json = resp.model_dump_json()
    restored = LLMResponse[_SampleOrder].model_validate_json(raw_json)
    assert restored == resp
    assert isinstance(restored.parsed_model, _SampleOrder)
    assert restored.parsed_model.target_city_id == 7

    # 未参数化 LLMResponse 正常构造与往返
    plain = LLMResponse(
        text="纯文本回复",
        backend_used="mock:deterministic",
        latency_ms=0,
        meta=LLMResponseMeta(
            role_tier="TIER1_ADVISOR",
            provider_type="mock",
            profile_id="mock:deterministic",
            backend_used="mock:deterministic",
            latency_ms=0,
        ),
    )
    assert plain.parsed_model is None
    assert LLMResponse.model_validate_json(plain.model_dump_json()) == plain

    # 负向校验：parsed_model 字段类型错误、未知顶层字段、负延迟
    with pytest.raises(ValidationError):
        LLMResponse[_SampleOrder].model_validate(
            {
                "text": "bad",
                "parsed_model": {"action": "FOUND_CITY", "target_city_id": "not-an-int"},
                "backend_used": "agy:default",
                "latency_ms": 10,
                "meta": meta.model_dump(),
            }
        )
    with pytest.raises(ValidationError):
        LLMResponse[_SampleOrder].model_validate(
            {
                "text": "bad",
                "backend_used": "agy:default",
                "latency_ms": -1,
                "meta": meta.model_dump(),
            }
        )
    with pytest.raises(ValidationError):
        LLMResponse[_SampleOrder].model_validate(
            {
                "text": "bad",
                "backend_used": "agy:default",
                "latency_ms": 1,
                "meta": meta.model_dump(),
                "extra_unknown": True,
            }
        )


# =============================================================================
# WP3：脱敏分层异常体系（`errors.py`）与多源冻结配置层（`config.py`）单元测试
# =============================================================================


def test_llm_gateway_wp3_public_exports() -> None:
    """核验 `llm_gateway.__init__` 增量导出 `errors.py` 与 `config.py` 全部公开符号。"""
    import civ5_agent_console.llm_gateway as gw_pkg

    expected_exports = {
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
    assert expected_exports.issubset(set(gw_pkg.__all__))
    for symbol in expected_exports:
        assert hasattr(gw_pkg, symbol), f"llm_gateway 缺少导出符号: {symbol}"


def test_redact_secrets_and_error_hierarchy_sanitization() -> None:
    """A-04：校验 `redact_secrets`、6 个领域异常错误码/`retryable` 及全字段自动脱敏。"""
    from civ5_agent_console.llm_gateway import (
        REDACTED_PLACEHOLDER,
        Civ5LlmError,
        LlmConfigError,
        ProviderAuthError,
        ProviderTimeoutError,
        ProviderUnavailableError,
        QuotaProtectionViolationError,
        StructuredOutputError,
        redact_secrets,
    )

    secret_val = "my-super-secret-env-token-9988"
    raw_text = (
        f"key1=sk-proj-1234567890abcdef "
        f"auth=Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig "
        f"api_key=custom_plain_secret "
        f"authorization: token_abcd1234 "
        f"env={secret_val}"
    )
    sanitized = redact_secrets(raw_text, secret_values=[secret_val, "abc"])
    assert "sk-proj-1234567890abcdef" not in sanitized
    assert "eyJhbGciOiJIUzI1NiJ9" not in sanitized
    assert "custom_plain_secret" not in sanitized
    assert "token_abcd1234" not in sanitized
    assert secret_val not in sanitized
    assert "Bearer " + REDACTED_PLACEHOLDER in sanitized
    assert sanitized.count(REDACTED_PLACEHOLDER) >= 5

    # 空 code 校验
    with pytest.raises(ValueError):
        Civ5LlmError("   ", "msg")

    # 6 个子类默认 code / retryable 矩阵
    expected_classes = [
        (LlmConfigError, "LLM_CONFIG_INVALID", False),
        (ProviderAuthError, "PROVIDER_AUTH_FAILED", False),
        (ProviderUnavailableError, "PROVIDER_UNAVAILABLE", True),
        (ProviderTimeoutError, "PROVIDER_TIMEOUT", True),
        (StructuredOutputError, "STRUCTURED_OUTPUT_INVALID", False),
        (QuotaProtectionViolationError, "QUOTA_POLICY_VIOLATION", False),
    ]
    for err_cls, default_code, default_retryable in expected_classes:
        err = err_cls("boom")
        assert isinstance(err, Civ5LlmError)
        assert err.code == default_code
        assert err.retryable is default_retryable

    # details 递归脱敏且不污染调用方原容器
    original_details = {
        "headers": {"Authorization": "Bearer secret_header_token_1234"},
        "trace": ["sk-or-v1-abcdef123456", ("nested", secret_val)],
    }
    auth_err = ProviderAuthError(
        f"认证失败 sk-1234567890abcd ({secret_val})",
        provider_id=f"api:{secret_val}",
        details=original_details,
        secret_values=[secret_val],
    )
    assert "sk-1234567890abcd" not in auth_err.message
    assert secret_val not in auth_err.message
    assert secret_val not in (auth_err.provider_id or "")
    assert "secret_header_token_1234" in original_details["headers"]["Authorization"]

    dumped = auth_err.to_dict()
    dumped["details"]["extra"] = "mutated"
    assert "extra" not in auth_err.details
    assert dumped["code"] == "PROVIDER_AUTH_FAILED"
    assert dumped["retryable"] is False
    assert "secret_header_token_1234" not in str(dumped)
    assert "sk-or-v1-abcdef123456" not in str(dumped)
    assert secret_val not in str(dumped)

    # StructuredOutputError：先脱敏再截断 + validation_errors 脱敏
    long_raw = ("A" * 490) + "sk-12345678901234567890" + ("Z" * 50)
    struct_err = StructuredOutputError(
        "结构化输出失败",
        raw_preview=long_raw,
        validation_errors=[{"loc": ["token"], "msg": f"bad Bearer bearer_tok_987654 ({secret_val})"}],
        max_preview_len=500,
        secret_values=[secret_val],
    )
    assert "sk-12345678901234567890" not in struct_err.raw_preview
    assert struct_err.raw_preview.endswith("...")
    assert len(struct_err.raw_preview) <= 503
    assert "bearer_tok_987654" not in struct_err.validation_errors[0]["msg"]
    assert secret_val not in struct_err.validation_errors[0]["msg"]
    assert struct_err.to_dict()["details"]["raw_preview"] == struct_err.raw_preview


def test_parse_target_spec_and_default_routes() -> None:
    """A-05：校验 `parse_target_spec` 全分支解析、非法语法拦截及内置默认 4 角色全指向 `mock:deterministic`。"""
    from civ5_agent_console.llm_gateway import (
        ALL_ROLE_TIERS,
        DEFAULT_AGY_PROFILE_ID,
        DEFAULT_MOCK_PROFILE_ID,
        LlmConfigError,
        LlmGatewayConfig,
        parse_target_spec,
    )

    t1 = parse_target_spec("agy:default")
    assert (t1.profile_id, t1.model_override, t1.effort) == ("agy:default", None, None)

    t2 = parse_target_spec("agy:default@medium")
    assert (t2.profile_id, t2.model_override, t2.effort) == ("agy:default", None, "medium")

    t3 = parse_target_spec("api:openrouter:google/gemini-2.5-pro")
    assert (t3.profile_id, t3.model_override, t3.effort) == (
        "api:openrouter",
        "google/gemini-2.5-pro",
        None,
    )

    t4 = parse_target_spec("api:ollama:qwen3:8b@low")
    assert (t4.profile_id, t4.model_override, t4.effort) == ("api:ollama", "qwen3:8b", "low")

    t5 = parse_target_spec("  mock  ")
    assert (t5.profile_id, t5.model_override, t5.effort) == ("mock", None, None)

    for bad_spec in ("", "   ", "@low", "agy:default@high", "agy:default@", ":model", "api::m", "agy:default bad"):
        with pytest.raises(LlmConfigError):
            parse_target_spec(bad_spec)

    # 无外部 JSON 且无环境变量时，内置默认全部指向 mock:deterministic
    cfg = LlmGatewayConfig.load(env={})
    assert cfg.config_source == "default"
    assert DEFAULT_AGY_PROFILE_ID in cfg.profiles
    assert DEFAULT_MOCK_PROFILE_ID in cfg.profiles
    assert set(cfg.tier_routes.keys()) == set(ALL_ROLE_TIERS)
    for tier in ALL_ROLE_TIERS:
        assert cfg.tier_routes[tier].profile_id == DEFAULT_MOCK_PROFILE_ID


def test_llm_gateway_config_precedence_frozen_and_validation(tmp_path: Path) -> None:
    """A-06：校验 `overrides > env > JSON > default` 优先级、冻结不可变与负向完整性拦截。"""
    import json

    from civ5_agent_console.llm_gateway import (
        ENV_AGY_EXE,
        ENV_CONFIG_PATH,
        ENV_DEFAULT_PROXY,
        ENV_TIER_TARGETS,
        ENV_WORKSPACE_ROOT,
        AgyProfileConfig,
        CustomProfileConfig,
        LlmConfigError,
        LlmGatewayConfig,
        MockProfileConfig,
        OpenAIApiProfileConfig,
    )

    config_file = tmp_path / "gateway.json"
    json_ws = tmp_path / "ws_json"
    env_ws = tmp_path / "ws_env"
    override_ws = tmp_path / "ws_override"

    config_file.write_text(
        json.dumps(
            {
                "profiles": {
                    "api:deepseek": {
                        "provider_type": "openai_api",
                        "base_url": "https://api.deepseek.com/v1",
                        "api_key_env": "DEEPSEEK_API_KEY",
                        "model": "deepseek-chat",
                    },
                    "api:ollama": {
                        "provider_type": "openai_api",
                        "base_url": "http://127.0.0.1:11434/v1",
                        "api_key_env": None,
                        "model": "qwen3:8b",
                    },
                    "wb:cli": {
                        "provider_type": "workbuddy",
                        "options": {"timeout": 45},
                    },
                },
                "tier_routes": {
                    "TIER1_ADVISOR": "api:deepseek",
                    "TIER2_CHIEF": "agy:default@medium",
                },
                "workspace_root": str(json_ws),
                "default_proxy_url": "http://127.0.0.1:8888",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    env_map = {
        ENV_CONFIG_PATH: str(config_file),
        ENV_TIER_TARGETS["TIER1_ADVISOR"]: "api:ollama:qwen3:8b@low",
        ENV_TIER_TARGETS["TIER3_EXECUTOR"]: "wb:cli",
        ENV_AGY_EXE: "C:/tools/agy.exe",
        ENV_WORKSPACE_ROOT: str(env_ws),
        ENV_DEFAULT_PROXY: "http://127.0.0.1:7897",
    }
    cfg = LlmGatewayConfig.load(
        env=env_map,
        overrides={
            "tier_routes": {"TIER1_ADVISOR": "agy:default@medium"},
            "workspace_root": str(override_ws),
            "default_proxy_url": "http://127.0.0.1:9999",
        },
    )

    assert cfg.config_source == str(config_file)
    assert cfg.tier_routes["TIER1_ADVISOR"].profile_id == "agy:default"
    assert cfg.tier_routes["TIER1_ADVISOR"].effort == "medium"
    assert cfg.tier_routes["TIER2_CHIEF"].profile_id == "agy:default"
    assert cfg.tier_routes["TIER3_EXECUTOR"].profile_id == "wb:cli"
    assert cfg.tier_routes["JEV_COLDSTART"].profile_id == "mock:deterministic"
    assert cfg.workspace_root == override_ws
    assert cfg.default_proxy_url == "http://127.0.0.1:9999"

    assert isinstance(cfg.profiles["agy:default"], AgyProfileConfig)
    assert cfg.profiles["agy:default"].executable_path == "C:/tools/agy.exe"
    assert isinstance(cfg.profiles["api:deepseek"], OpenAIApiProfileConfig)
    assert isinstance(cfg.profiles["mock:deterministic"], MockProfileConfig)
    assert isinstance(cfg.profiles["wb:cli"], CustomProfileConfig)
    assert cfg.profiles["wb:cli"].options == {"timeout": 45}

    # 验证 env 优先级高于 JSON（无 overrides 时）
    cfg_env_only = LlmGatewayConfig.load(env=env_map)
    assert cfg_env_only.tier_routes["TIER1_ADVISOR"].model_override == "qwen3:8b"
    assert cfg_env_only.workspace_root == env_ws
    assert cfg_env_only.default_proxy_url == "http://127.0.0.1:7897"

    # 冻结不可变验证
    with pytest.raises(ValidationError):
        cfg.default_proxy_url = "http://other"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        cfg.profiles["agy:default"].timeout_sec = 10.0  # type: ignore[misc]

    # 负向用例：显式/环境变量路径缺失、坏 JSON、未知 profile_id、profile_id 不匹配、CustomProfileConfig 保留类型
    with pytest.raises(LlmConfigError):
        LlmGatewayConfig.load(config_path=tmp_path / "missing.json", env={})
    with pytest.raises(LlmConfigError):
        LlmGatewayConfig.load(env={ENV_CONFIG_PATH: str(tmp_path / "missing_env.json")})

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken json", encoding="utf-8")
    with pytest.raises(LlmConfigError):
        LlmGatewayConfig.load(config_path=bad_json, env={})

    arr_json = tmp_path / "arr.json"
    arr_json.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(LlmConfigError):
        LlmGatewayConfig.load(config_path=arr_json, env={})

    with pytest.raises(LlmConfigError):
        LlmGatewayConfig.load(env={}, overrides={"tier_routes": {"TIER1_ADVISOR": "api:not_exists"}})

    with pytest.raises(LlmConfigError):
        LlmGatewayConfig.load(
            env={},
            overrides={
                "profiles": {
                    "api:a": {
                        "profile_id": "api:b",
                        "provider_type": "openai_api",
                        "base_url": "http://localhost/v1",
                        "model": "m",
                    }
                }
            },
        )

    with pytest.raises(ValidationError):
        CustomProfileConfig(profile_id="x", provider_type="agy")


def test_config_recursive_secret_and_custom_agent_protection(tmp_path: Path) -> None:
    """A-07：校验 `M3-R05` 递归明文密钥拦截（含嵌套）与 `M3-R01` 自定义智能体拦截。"""
    import json

    from civ5_agent_console.llm_gateway import (
        LlmConfigError,
        LlmGatewayConfig,
        QuotaProtectionViolationError,
    )

    # 1. JSON 嵌套 extra_body / default_headers / options 中的明文密钥键名与令牌值
    secret_key_cfg = tmp_path / "secret_key.json"
    secret_key_cfg.write_text(
        json.dumps(
            {
                "profiles": {
                    "api:test": {
                        "provider_type": "openai_api",
                        "base_url": "https://example.com/v1",
                        "model": "gpt-test",
                        "extra_body": {"nested": {"api_key": "raw-should-fail"}},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(LlmConfigError) as exc_info:
        LlmGatewayConfig.load(config_path=secret_key_cfg, env={})
    assert "raw-should-fail" not in str(exc_info.value)

    bearer_cfg = tmp_path / "bearer_val.json"
    bearer_cfg.write_text(
        json.dumps(
            {
                "profiles": {
                    "wb:test": {
                        "provider_type": "workbuddy",
                        "options": {"headers": ["Bearer abcdefgh12345678"]},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(LlmConfigError) as bearer_exc:
        LlmGatewayConfig.load(config_path=bearer_cfg, env={})
    assert "abcdefgh12345678" not in str(bearer_exc.value)

    # overrides 中的明文 sk-... 令牌
    with pytest.raises(LlmConfigError) as ov_exc:
        LlmGatewayConfig.load(
            env={},
            overrides={
                "profiles": {
                    "api:test": {
                        "provider_type": "openai_api",
                        "base_url": "https://example.com/v1",
                        "api_key_env": "TEST_KEY",
                        "model": "sk-proj-secret12345678",
                    }
                }
            },
        )
    assert "sk-proj-secret12345678" not in str(ov_exc.value)

    # 2. M3-R01：禁止 custom_agent 键名及自定义智能体 CLI 参数
    with pytest.raises(QuotaProtectionViolationError):
        LlmGatewayConfig.load(
            env={},
            overrides={"profiles": {"wb:bad": {"provider_type": "workbuddy", "options": {"custom_agent": "x"}}}},
        )

    cli_flag = "--" + "agent"
    with pytest.raises(QuotaProtectionViolationError):
        LlmGatewayConfig.load(
            env={},
            overrides={
                "profiles": {
                    "wb:bad_flag": {
                        "provider_type": "workbuddy",
                        "options": {"args": [f"{cli_flag} my-agent"]},
                    }
                }
            },
        )

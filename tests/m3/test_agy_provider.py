"""M3S3 赛道 A（`AgyCliProvider`）离线全分支集成测试套件（WP-A1 + WP-A2）。

覆盖范围：
    - 构造契约校验：错误 Profile 类型抛 `LlmConfigError`、`capabilities` 与 `profile_id` 契约；
    - 隔离工作区三模式注入：`SKILL_WORKSPACE` / `RULE_WORKSPACE` / `INLINE_PROMPT` 与独立 `cwd`；
    - 命令行参数门控：`--model` 透传与 `"default"` 省略、`--conversation` 续接、`allow_mcp_tools`
      请求级与 Profile 默认级门控；
    - 正常文本流式生成与容错：NDJSON `init`/`step_update`/`result` 解析与噪声行忽略、
      `thinking_log` 始终累积、`enable_thinking` 推送门控、`seq` 单调递增、`on_stream_event`
      回调异常隔离；
    - 结构化输出与双保险兜底：`structured_ok` 直出校验、`bad_json_then_schema_ok` 自动写临时
      `schema_<uuid>.json` 并以 `conversation_id=None` 重试 1 次且清理临时文件、
      `enable_schema_fallback=False` 关闭兜底、`bad_json_always` 耗尽抛脱敏 `StructuredOutputError`；
    - 错误映射与脱敏：`auth_error` 映射 `ProviderAuthError` 并脱敏密钥、`crash_nonzero` 映射
      `ProviderUnavailableError`；
    - 超时、取消与防孤儿进程治理：基于 `FAKE_AGY_PID_FILE` 实测超时、`CancelledError` 取消
      及 `aclose()` 回收后目标子进程 PID 零孤儿残留、`_active_procs` 清空；
    - 探活与默认注册表闭环：`health_check()` 正常/缺失/超时/非零退出全分支、
      `create_default_registry()` 零改动自动探测并实例化 `"agy"`。
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, Field

from civ5_agent_console.llm_gateway.agy_provider import AgyCliProvider
from civ5_agent_console.llm_gateway.base import LLMGenerateRequest
from civ5_agent_console.llm_gateway.config import (
    AgyProfileConfig,
    LlmGatewayConfig,
    MockProfileConfig,
)
from civ5_agent_console.llm_gateway.errors import (
    REDACTED_PLACEHOLDER,
    LlmConfigError,
    ProviderAuthError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StructuredOutputError,
)
from civ5_agent_console.llm_gateway.prompt_workspace import PromptWorkspaceBuilder
from civ5_agent_console.llm_gateway.registry import create_default_registry
from civ5_agent_console.schemas.llm import StreamEvent

FAKE_CLI_PATH = Path(__file__).resolve().parent / "fake_agy_cli.py"


class _DemoDirective(BaseModel):
    """用于结构化输出与 Schema 兜底测试的最小 Pydantic v2 契约模型。"""

    action: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(min_length=1)


def _make_provider(
    tmp_path: Path,
    *,
    profile_kwargs: dict[str, Any] | None = None,
    use_fake_cli: bool = True,
) -> AgyCliProvider:
    """构造绑定到独立 `tmp_path` 隔离工作区与伪 CLI 桩的 `AgyCliProvider` 实例。"""
    kwargs: dict[str, Any] = {
        "profile_id": "agy:test",
        "prompt_injection_mode": "RULE_WORKSPACE",
        "timeout_sec": 15.0,
    }
    if profile_kwargs:
        kwargs.update(profile_kwargs)
    profile = AgyProfileConfig(**kwargs)
    ws_builder = PromptWorkspaceBuilder(tmp_path / "workspaces")
    cmd_prefix = [sys.executable, str(FAKE_CLI_PATH)] if use_fake_cli else None
    return AgyCliProvider(
        profile,
        workspace_builder=ws_builder,
        command_prefix=cmd_prefix,
    )


def _read_capture_records(capture_file: Path) -> list[dict[str, Any]]:
    """读取 `fake_agy_cli.py` 写入的 JSONL 参数与目录快照记录。"""
    lines = [
        line.strip()
        for line in capture_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [json.loads(line) for line in lines]


def _is_pid_alive(pid: int) -> bool:
    """跨平台精确检测指定 PID 进程是否仍然存活（Windows 使用 Kernel32 句柄查询）。"""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        process_query_limited_information = 0x1000
        still_active = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(process_query_limited_information, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


async def _wait_for_pid_file(pid_file: Path, timeout_sec: float = 10.0) -> int:
    """轮询等待 `fake_agy_cli.py` 落盘子进程 PID，便于取消/关闭前拿到精确目标 PID。"""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if pid_file.is_file():
            raw = pid_file.read_text(encoding="utf-8").strip()
            if raw.isdigit():
                return int(raw)
        await asyncio.sleep(0.03)
    raise AssertionError(f"等待伪 CLI 写入 PID 文件超时: {pid_file}")


def test_init_rejects_wrong_profile_and_exposes_capabilities(tmp_path: Path) -> None:
    """校验错误 Profile 类型立即抛 `LlmConfigError`，正确构造暴露完整能力声明。"""
    mock_profile = MockProfileConfig(profile_id="mock:wrong")
    with pytest.raises(LlmConfigError):
        AgyCliProvider(mock_profile)  # type: ignore[arg-type]

    provider = _make_provider(tmp_path)
    assert provider.profile_id == "agy:test"
    caps = provider.capabilities
    assert caps.provider_type == "agy"
    assert caps.supports_streaming is True
    assert caps.supports_thinking_stream is True
    assert caps.supports_conversation_resume is True
    assert caps.supports_skill_workspace is True
    assert caps.supports_mcp_passthrough is True


def test_normal_text_streaming_and_thinking_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 NDJSON 流解析、噪声行忽略、`thinking_log` 累积、`enable_thinking` 门控与隔离 `cwd`。"""
    capture_file = tmp_path / "capture.jsonl"
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))

    provider = _make_provider(tmp_path)

    # 1) enable_thinking=False：thinking_log 仍累积，但回调仅收到 TEXT 事件
    events_no_thinking: list[StreamEvent] = []

    async def _collect_no_thinking(evt: StreamEvent) -> None:
        events_no_thinking.append(evt)

    req_no_thinking = LLMGenerateRequest[BaseModel](
        role_tier="TIER1_ADVISOR",
        prompt="汇报北线侦察建议",
        system_prompt="你是首席战略顾问",
        enable_thinking=False,
    )
    resp1 = asyncio.run(provider.generate(req_no_thinking, on_stream_event=_collect_no_thinking))

    assert resp1.text == "建议先派侦察兵探明东北迷雾。"
    assert resp1.thinking_log == "分析北线局势..."
    assert resp1.conversation_id == "conv-normal-001"
    assert resp1.parsed_model is None
    assert resp1.structured_data is None
    assert resp1.meta.provider_type == "agy"
    assert resp1.meta.profile_id == "agy:test"
    assert resp1.meta.injection_mode_used == "RULE_WORKSPACE"
    assert resp1.meta.used_schema_fallback is False
    assert resp1.meta.usage.prompt_tokens == 120
    assert resp1.meta.usage.completion_tokens == 45
    assert resp1.meta.usage.thinking_tokens == 30
    assert resp1.meta.usage.total_tokens == 195

    assert [e.chunk_type for e in events_no_thinking] == ["TEXT", "TEXT"]
    assert [e.seq for e in events_no_thinking] == [1, 2]

    # 2) enable_thinking=True：回调按序收到 THINKING + TEXT，且 seq 单调递增
    events_with_thinking: list[StreamEvent] = []

    async def _collect_with_thinking(evt: StreamEvent) -> None:
        events_with_thinking.append(evt)

    req_with_thinking = LLMGenerateRequest[BaseModel](
        role_tier="TIER1_ADVISOR",
        prompt="汇报北线侦察建议",
        system_prompt="你是首席战略顾问",
        enable_thinking=True,
    )
    resp2 = asyncio.run(
        provider.generate(req_with_thinking, on_stream_event=_collect_with_thinking)
    )
    assert resp2.thinking_log == "分析北线局势..."
    assert [e.chunk_type for e in events_with_thinking] == ["THINKING", "TEXT", "TEXT"]
    assert [e.seq for e in events_with_thinking] == [1, 2, 3]

    records = _read_capture_records(capture_file)
    assert len(records) == 2
    assert "GEMINI.md" in records[0]["files"]
    assert records[0]["has_skip_permissions"] is False
    assert Path(records[0]["cwd"]).is_relative_to((tmp_path / "workspaces").resolve())


def test_structured_output_direct_ok(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证结构化模型直出校验通过，`used_schema_fallback=False`。"""
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "structured_ok")
    provider = _make_provider(tmp_path)

    req = LLMGenerateRequest[_DemoDirective](
        role_tier="TIER2_CHIEF",
        prompt="生成作战指令",
        system_prompt="你是参谋长",
        response_model=_DemoDirective,
    )
    resp = asyncio.run(provider.generate(req))

    assert resp.parsed_model is not None
    assert isinstance(resp.parsed_model, _DemoDirective)
    assert resp.parsed_model.action == "SCOUT"
    assert resp.parsed_model.confidence == pytest.approx(0.92)
    assert resp.structured_data == {
        "action": "SCOUT",
        "confidence": 0.92,
        "reason": "优先揭盲",
    }
    assert resp.meta.used_schema_fallback is False


def test_bad_json_triggers_schema_fallback_and_cleans_temp_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证首轮坏 JSON 自动触发 `--json-schema` 重试（重置 conversation_id）并清理临时 schema 文件。"""
    capture_file = tmp_path / "capture_fallback.jsonl"
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "bad_json_then_schema_ok")
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))

    provider = _make_provider(tmp_path)
    req = LLMGenerateRequest[_DemoDirective](
        role_tier="TIER2_CHIEF",
        prompt="生成作战指令",
        system_prompt="你是参谋长",
        response_model=_DemoDirective,
        conversation_id="conv-prev-007",
    )
    resp = asyncio.run(provider.generate(req))

    assert resp.parsed_model is not None
    assert resp.parsed_model.action == "DEFEND"
    assert resp.meta.used_schema_fallback is True
    assert "schema-fallback" in resp.backend_used
    assert resp.meta.usage.total_tokens == 175

    records = _read_capture_records(capture_file)
    assert len(records) == 2
    assert records[0]["conversation_arg"] == "conv-prev-007"
    assert records[0]["schema_arg"] is None
    assert records[1]["conversation_arg"] is None
    assert records[1]["schema_file_exists"] is True
    assert records[1]["schema_valid_json"] is True

    # 临时 schema_<uuid>.json 必须在 finally 中彻底清理
    schema_path = Path(records[1]["schema_arg"])
    assert not schema_path.exists()


def test_bad_json_always_raises_redacted_structured_output_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证兜底重试仍失败时抛出脱敏后的 `StructuredOutputError`。"""
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "bad_json_always")
    provider = _make_provider(tmp_path)

    req = LLMGenerateRequest[_DemoDirective](
        role_tier="TIER3_EXECUTOR",
        prompt="生成执行指令",
        system_prompt="你是执行器",
        response_model=_DemoDirective,
    )
    with pytest.raises(StructuredOutputError) as exc_info:
        asyncio.run(provider.generate(req))

    err = exc_info.value
    assert err.provider_id == "agy:test"
    assert "sk-leak-preview-99999999" not in err.raw_preview
    assert REDACTED_PLACEHOLDER in err.raw_preview


def test_auth_error_and_crash_nonzero_mapping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证鉴权错误脱敏映射 `ProviderAuthError`，非零退出映射 `ProviderUnavailableError`。"""
    provider = _make_provider(tmp_path)
    req = LLMGenerateRequest[BaseModel](
        role_tier="TIER1_ADVISOR",
        prompt="测试错误映射",
        system_prompt="顾问",
    )

    monkeypatch.setenv("FAKE_AGY_SCENARIO", "auth_error")
    with pytest.raises(ProviderAuthError) as auth_exc:
        asyncio.run(provider.generate(req))
    assert "sk-secret-token-12345678" not in str(auth_exc.value)
    assert REDACTED_PLACEHOLDER in str(auth_exc.value)
    assert auth_exc.value.retryable is False

    monkeypatch.setenv("FAKE_AGY_SCENARIO", "crash_nonzero")
    with pytest.raises(ProviderUnavailableError) as crash_exc:
        asyncio.run(provider.generate(req))
    assert crash_exc.value.retryable is True
    assert crash_exc.value.details.get("returncode") == 2


def test_timeout_and_cancel_cleanup_active_procs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证超时抛 `ProviderTimeoutError`、取消传播 `CancelledError`，且 `_active_procs` 清空。"""
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "hang_forever")
    provider = _make_provider(tmp_path)

    req_timeout = LLMGenerateRequest[BaseModel](
        role_tier="TIER1_ADVISOR",
        prompt="测试超时回收",
        system_prompt="顾问",
        timeout_sec=0.4,
    )
    with pytest.raises(ProviderTimeoutError):
        asyncio.run(provider.generate(req_timeout))
    assert len(provider._active_procs) == 0

    async def _run_and_cancel() -> None:
        task = asyncio.create_task(
            provider.generate(
                LLMGenerateRequest[BaseModel](
                    role_tier="TIER1_ADVISOR",
                    prompt="测试取消回收",
                    system_prompt="顾问",
                    timeout_sec=10.0,
                )
            )
        )
        await asyncio.sleep(0.25)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run_and_cancel())
    assert len(provider._active_procs) == 0
    asyncio.run(provider.aclose())


def test_health_check_and_default_registry_auto_discovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 `health_check()` 正常/缺失可执行文件表现与 `create_default_registry()` 自动探测。"""
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    provider_ok = _make_provider(tmp_path)
    health_ok = asyncio.run(provider_ok.health_check(timeout_sec=5.0))
    assert health_ok.available is True
    assert health_ok.provider_type == "agy"
    assert "agy-fake 0.1.0" in health_ok.detail
    assert health_ok.error_code is None

    provider_missing = _make_provider(
        tmp_path,
        profile_kwargs={"executable_path": str(tmp_path / "nonexistent_agy.exe")},
        use_fake_cli=False,
    )
    health_missing = asyncio.run(provider_missing.health_check(timeout_sec=5.0))
    assert health_missing.available is False
    assert health_missing.error_code == "PROVIDER_UNAVAILABLE"

    registry = create_default_registry()
    registered = set(registry.list_registered_types())
    assert {"agy", "mock", "openai_api"}.issubset(registered)
    cfg = LlmGatewayConfig.load(env={}, overrides={"workspace_root": str(tmp_path / "reg_ws")})
    agy_instance = registry.get_or_create(cfg.profiles["agy:default"], cfg)
    assert isinstance(agy_instance, AgyCliProvider)
    asyncio.run(registry.aclose_all())


def test_three_prompt_injection_modes_in_isolated_workspaces(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 A-02：`SKILL_WORKSPACE` / `RULE_WORKSPACE` / `INLINE_PROMPT` 三模式隔离注入与独立 `cwd`。"""
    capture_file = tmp_path / "capture_modes.jsonl"
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))

    sys_prompt = "你是文明5资深战略参谋，优先控制产能与科技节奏。"
    user_prompt = "分析当前首都扩张方案"

    for mode in ("SKILL_WORKSPACE", "RULE_WORKSPACE", "INLINE_PROMPT"):
        provider = _make_provider(
            tmp_path,
            profile_kwargs={
                "profile_id": f"agy:{mode.lower()}",
                "prompt_injection_mode": mode,
            },
        )
        req = LLMGenerateRequest[BaseModel](
            role_tier="TIER1_ADVISOR",
            prompt=user_prompt,
            system_prompt=sys_prompt,
        )
        resp = asyncio.run(provider.generate(req))
        assert resp.meta.injection_mode_used == mode

    records = _read_capture_records(capture_file)
    assert len(records) == 3
    ws_root = (tmp_path / "workspaces").resolve()

    # 1) SKILL_WORKSPACE：存在 .agents/skills/*/SKILL.md
    rec_skill = records[0]
    assert Path(rec_skill["cwd"]).is_relative_to(ws_root)
    assert any(path.endswith("SKILL.md") for path in rec_skill["files"])
    assert "GEMINI.md" not in rec_skill["files"]

    # 2) RULE_WORKSPACE：存在 GEMINI.md
    rec_rule = records[1]
    assert Path(rec_rule["cwd"]).is_relative_to(ws_root)
    assert "GEMINI.md" in rec_rule["files"]

    # 3) INLINE_PROMPT：工作区不含注入规则文件，且 -p 内联包含 system_prompt 与 user_prompt
    rec_inline = records[2]
    assert Path(rec_inline["cwd"]).is_relative_to(ws_root)
    assert rec_inline["files"] == []
    assert sys_prompt in (rec_inline["prompt_arg"] or "")
    assert user_prompt in (rec_inline["prompt_arg"] or "")


def test_model_conversation_and_allow_mcp_tools_gating(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 A-02：`--model` 透传与 `"default"` 省略、`--conversation` 续接与 `allow_mcp_tools` 门控。"""
    capture_file = tmp_path / "capture_flags.jsonl"
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))

    # 1) profile.model="default" 且默认禁用 MCP 工具 -> 不传 --model 与 --dangerously-skip-permissions
    p_default = _make_provider(
        tmp_path,
        profile_kwargs={"model": "default", "allow_mcp_tools_default": False},
    )
    asyncio.run(
        p_default.generate(
            LLMGenerateRequest[BaseModel](
                role_tier="TIER1_ADVISOR",
                prompt="默认参数测试",
                system_prompt="顾问",
            )
        )
    )

    # 2) 请求级 model_override、conversation_id、allow_mcp_tools=True 与 effort="high"
    asyncio.run(
        p_default.generate(
            LLMGenerateRequest[BaseModel](
                role_tier="TIER1_ADVISOR",
                prompt="覆写参数测试",
                system_prompt="顾问",
                effort="high",
                model_override="gemini-2.5-pro",
                conversation_id="conv-resume-42",
                allow_mcp_tools=True,
            )
        )
    )

    # 3) Profile 级 allow_mcp_tools_default=True 与非 default 模型，请求级 allow_mcp_tools=False 仍放行
    p_mcp_default = _make_provider(
        tmp_path,
        profile_kwargs={
            "profile_id": "agy:mcp",
            "model": "gemini-2.5-flash",
            "allow_mcp_tools_default": True,
        },
    )
    asyncio.run(
        p_mcp_default.generate(
            LLMGenerateRequest[BaseModel](
                role_tier="TIER2_CHIEF",
                prompt="Profile 默认工具权限测试",
                system_prompt="参谋",
                allow_mcp_tools=False,
            )
        )
    )

    records = _read_capture_records(capture_file)
    assert len(records) == 3

    assert records[0]["model_arg"] is None
    assert records[0]["conversation_arg"] is None
    assert records[0]["has_skip_permissions"] is False

    assert records[1]["model_arg"] == "gemini-2.5-pro"
    assert records[1]["conversation_arg"] == "conv-resume-42"
    assert records[1]["effort_arg"] == "high"
    assert records[1]["has_skip_permissions"] is True

    assert records[2]["model_arg"] == "gemini-2.5-flash"
    assert records[2]["has_skip_permissions"] is True


def test_schema_fallback_disabled_raises_immediately_without_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 `enable_schema_fallback=False` 时首轮坏 JSON 直接抛 `StructuredOutputError` 不重试。"""
    capture_file = tmp_path / "capture_no_fallback.jsonl"
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "bad_json_then_schema_ok")
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))

    provider = _make_provider(
        tmp_path,
        profile_kwargs={"enable_schema_fallback": False},
    )
    req = LLMGenerateRequest[_DemoDirective](
        role_tier="TIER2_CHIEF",
        prompt="输出指令",
        system_prompt="参谋",
        response_model=_DemoDirective,
    )
    with pytest.raises(StructuredOutputError):
        asyncio.run(provider.generate(req))

    records = _read_capture_records(capture_file)
    assert len(records) == 1
    assert records[0]["schema_arg"] is None


def test_stream_callback_exception_is_isolated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 A-03：`on_stream_event` 回调抛出异常被隔离，不中断流式消费与最终响应返回。"""
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    provider = _make_provider(tmp_path)

    received: list[StreamEvent] = []

    async def _flaky_callback(evt: StreamEvent) -> None:
        received.append(evt)
        if evt.seq == 1:
            raise RuntimeError("模拟 UI 渲染层回调异常")

    req = LLMGenerateRequest[BaseModel](
        role_tier="TIER1_ADVISOR",
        prompt="测试回调容错",
        system_prompt="顾问",
        enable_thinking=True,
    )
    resp = asyncio.run(provider.generate(req, on_stream_event=_flaky_callback))

    assert resp.text == "建议先派侦察兵探明东北迷雾。"
    assert resp.thinking_log == "分析北线局势..."
    assert [evt.chunk_type for evt in received] == ["THINKING", "TEXT", "TEXT"]
    assert [evt.seq for evt in received] == [1, 2, 3]


def test_timeout_cancel_and_aclose_leave_zero_orphan_pids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 A-05：基于 `FAKE_AGY_PID_FILE` 实测超时、任务取消与 `aclose()` 后目标 PID 零孤儿残留。"""
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "hang_forever")
    provider = _make_provider(tmp_path)

    # 1) 超时路径从伪 CLI 就绪后计时，隔离 Windows 解释器启动耗时。
    pid_timeout_file = tmp_path / "pid_timeout.txt"
    monkeypatch.setenv("FAKE_AGY_PID_FILE", str(pid_timeout_file))
    spawn = asyncio.create_subprocess_exec

    async def _spawn_ready(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        """等待真实子进程写入 PID，再交给 Provider 执行原超时和回收逻辑。"""
        proc = await spawn(*args, **kwargs)
        try:
            # Windows venv 启动器与实际运行伪 CLI 的解释器可能使用不同 PID。
            assert _is_pid_alive(await _wait_for_pid_file(pid_timeout_file))
        except BaseException:
            if proc.returncode is None:
                proc.kill()
            await proc.communicate()
            raise
        return proc

    with monkeypatch.context() as patch:
        patch.setattr(asyncio, "create_subprocess_exec", _spawn_ready)
        with pytest.raises(ProviderTimeoutError):
            asyncio.run(
                provider.generate(
                    LLMGenerateRequest[BaseModel](
                        role_tier="TIER1_ADVISOR",
                        prompt="超时防孤儿验真",
                        system_prompt="顾问",
                        timeout_sec=0.5,
                    )
                )
            )
    timeout_pid = int(pid_timeout_file.read_text(encoding="utf-8").strip())
    assert _is_pid_alive(timeout_pid) is False
    assert len(provider._active_procs) == 0

    # 2) CancelledError 取消路径：等待子进程落盘 PID 后取消任务，确认 PID 退出
    pid_cancel_file = tmp_path / "pid_cancel.txt"
    monkeypatch.setenv("FAKE_AGY_PID_FILE", str(pid_cancel_file))

    async def _cancel_and_verify() -> int:
        task = asyncio.create_task(
            provider.generate(
                LLMGenerateRequest[BaseModel](
                    role_tier="TIER1_ADVISOR",
                    prompt="取消防孤儿验真",
                    system_prompt="顾问",
                    timeout_sec=15.0,
                )
            )
        )
        pid = await _wait_for_pid_file(pid_cancel_file)
        assert _is_pid_alive(pid) is True
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return pid

    cancel_pid = asyncio.run(_cancel_and_verify())
    assert _is_pid_alive(cancel_pid) is False
    assert len(provider._active_procs) == 0

    # 3) aclose() 强制回收在途子进程路径
    pid_aclose_file = tmp_path / "pid_aclose.txt"
    monkeypatch.setenv("FAKE_AGY_PID_FILE", str(pid_aclose_file))

    async def _aclose_active_proc() -> int:
        task = asyncio.create_task(
            provider.generate(
                LLMGenerateRequest[BaseModel](
                    role_tier="TIER1_ADVISOR",
                    prompt="aclose 回收验真",
                    system_prompt="顾问",
                    timeout_sec=15.0,
                )
            )
        )
        pid = await _wait_for_pid_file(pid_aclose_file)
        assert _is_pid_alive(pid) is True
        await provider.aclose()
        assert len(provider._active_procs) == 0
        # 子进程被 aclose 终止后，原 generate 任务应迅速退出（通常以非零退出码抛错）
        with pytest.raises((ProviderUnavailableError, ProviderTimeoutError, asyncio.CancelledError)):
            await task
        return pid

    aclose_pid = asyncio.run(_aclose_active_proc())
    assert _is_pid_alive(aclose_pid) is False
    assert len(provider._active_procs) == 0


def test_health_check_timeout_and_nonzero_exit_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 A-05：`health_check()` 在 `--version` 超时与非零退出时返回准确错误码且不留孤儿进程。"""
    provider = _make_provider(tmp_path)

    # 1) --version 挂起超时 -> available=False, PROVIDER_TIMEOUT 且子进程被回收
    pid_file = tmp_path / "pid_health_hang.txt"
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "version_hang")
    monkeypatch.setenv("FAKE_AGY_PID_FILE", str(pid_file))
    health_timeout = asyncio.run(provider.health_check(timeout_sec=0.4))
    assert health_timeout.available is False
    assert health_timeout.error_code == "PROVIDER_TIMEOUT"
    assert len(provider._active_procs) == 0
    if pid_file.is_file():
        hang_pid = int(pid_file.read_text(encoding="utf-8").strip())
        assert _is_pid_alive(hang_pid) is False

    # 2) --version 返回非零退出码 -> available=False, PROVIDER_UNAVAILABLE
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "version_fail")
    monkeypatch.delenv("FAKE_AGY_PID_FILE", raising=False)
    health_fail = asyncio.run(provider.health_check(timeout_sec=5.0))
    assert health_fail.available is False
    assert health_fail.error_code == "PROVIDER_UNAVAILABLE"
    assert "broken installation" in health_fail.detail

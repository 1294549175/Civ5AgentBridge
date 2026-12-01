"""Civ5 多模型统一网关 Antigravity CLI 异步子进程驱动（`civ5_agent_console.llm_gateway.agy_provider`）。

模块职责：
    实现 `BaseLLMProvider` 的官方 Antigravity CLI（`agy`）异步子进程驱动 `AgyCliProvider`，包括：
    1. 隔离工作区提示词注入：通过 `PromptWorkspaceBuilder` 在独立 `cwd` 下物化 `SKILL.md` /
       `GEMINI.md` 或内联前缀，杜绝误读项目根目录规则与默认工具权限越界；
    2. 异步 NDJSON 流式消费：并发读取 `stdout` 与 `stderr`（防止 Windows 管道缓冲区死锁），
       解析 `init` / `step_update` / `result` 事件，忽略非 JSON 噪声行，始终累积 `thinking_log`
       并按 `request.enable_thinking` 门控推送 `StreamEvent(chunk_type="THINKING")`；
    3. 双保险结构化输出：首轮依赖提示词紧凑 Schema 与 `parse_and_validate_model` 提取校验，
       失败且 `enable_schema_fallback=True` 时自动写临时 `schema_<uuid>.json` 并以
       `conversation_id=None` + `--json-schema` 重试 1 次；
    4. 子进程防孤儿治理与探活：超时/取消时在 `finally` 中 `terminate()` -> 等待 2.0s -> `kill()` +
       `wait()`，并支持 `health_check()`（`--version`）与 `aclose()` 统一回收在途进程。

依赖边界与关联红线（M3-R01 / M3-R02 / M3-R03 / M3-R04 / M3-R05 / M3-R06 / D-02）：
    - 仅允许依赖 Python 标准库、`pydantic`、`civ5_agent_console.schemas.llm` 及同包
      `.base`、`.config`、`.errors`、`.json_utils`、`.prompt_workspace`；
    - 严禁导入 `openai`、`httpx`、`civ5_agent_console.mcp_server.*`、`tests.*`；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`，代码字面量严禁出现自定义智能体参数；
    - 失败时严格快速抛出分层 `Civ5LlmError` 子类（脱敏），绝不静默降级至其他后端或 `"mock"`。
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from civ5_agent_console.schemas.llm import (
    EffortLevel,
    LLMResponse,
    LLMResponseMeta,
    ProviderCapabilities,
    ProviderHealthDTO,
    StreamEvent,
    TokenUsageDTO,
)

from .base import BaseLLMProvider, LLMGenerateRequest, StreamEventCallback, TModel
from .config import AgyProfileConfig, LlmGatewayConfig, resolve_default_workspace_root
from .errors import (
    LlmConfigError,
    ProviderAuthError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StructuredOutputError,
    redact_secrets,
)
from .json_utils import compact_json_schema, parse_and_validate_model
from .prompt_workspace import PreparedWorkspace, PromptWorkspaceBuilder

_LOGGER = logging.getLogger(__name__)

_SUBPROCESS_TERMINATE_GRACE_SEC: float = 2.0
"""超时或取消回收子进程时，发送 `terminate()` 后的宽限等待秒数。"""

_AUTH_ERROR_MARKERS: tuple[str, ...] = (
    "unauthorized",
    "not logged in",
    "authentication",
    "login required",
    "invalid token",
    "access denied",
    "401",
    "403",
)
"""用于从 CLI `stderr` 中识别鉴权/登录态失效的关键词集合（小写匹配）。"""


@dataclass(slots=True)
class _AgySubprocessResult:
    """单次 `agy` 子进程调用的内部汇聚结果。"""

    text: str
    thinking_log: str
    conversation_id: str | None
    structured_output: dict[str, Any] | None
    usage: TokenUsageDTO
    returncode: int
    stderr_text: str


def _safe_nonneg_int(value: Any, default: int = 0) -> int:
    """将未知用量字段安全转换为非负整数，避免上游字段缺失或类型异常导致解析崩溃。"""
    if isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


def _parse_usage_dict(raw_usage: Any, fallback: TokenUsageDTO) -> TokenUsageDTO:
    """从 NDJSON `usage` 字典提取标准化 `TokenUsageDTO`，兼容不同字段命名风格。

    做什么：
        兼容 `prompt_tokens`/`input_tokens`、`completion_tokens`/`output_tokens`、
        `thinking_tokens`/`reasoning_tokens` 及 `total_tokens` 键名。

    为什么这么做：
        不同版本的 `agy` CLI 在 `step_update` 与 `result` 事件中可能使用略有差异的
        token 计数字段，统一规约可保证上层遥测稳定非负。
    """
    if not isinstance(raw_usage, Mapping):
        return fallback

    prompt_tokens = _safe_nonneg_int(
        raw_usage.get("prompt_tokens", raw_usage.get("input_tokens")),
        fallback.prompt_tokens,
    )
    completion_tokens = _safe_nonneg_int(
        raw_usage.get("completion_tokens", raw_usage.get("output_tokens")),
        fallback.completion_tokens,
    )
    thinking_tokens = _safe_nonneg_int(
        raw_usage.get("thinking_tokens", raw_usage.get("reasoning_tokens")),
        fallback.thinking_tokens,
    )
    raw_total = raw_usage.get("total_tokens")
    if raw_total is not None:
        total_tokens = _safe_nonneg_int(raw_total, fallback.total_tokens)
    else:
        computed = prompt_tokens + completion_tokens + thinking_tokens
        total_tokens = computed if computed > 0 else fallback.total_tokens

    return TokenUsageDTO(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        thinking_tokens=thinking_tokens,
        total_tokens=total_tokens,
    )


def _merge_usage(first: TokenUsageDTO, second: TokenUsageDTO) -> TokenUsageDTO:
    """累加两轮调用（首轮 + Schema 兜底重试轮）的 Token 消耗统计。"""
    return TokenUsageDTO(
        prompt_tokens=first.prompt_tokens + second.prompt_tokens,
        completion_tokens=first.completion_tokens + second.completion_tokens,
        thinking_tokens=first.thinking_tokens + second.thinking_tokens,
        total_tokens=first.total_tokens + second.total_tokens,
    )


def _serialize_pydantic_errors(exc: ValidationError) -> list[dict[str, Any]]:
    """将 Pydantic `ValidationError` 规范化为可安全 JSON 序列化的字典列表。"""
    serialized: list[dict[str, Any]] = []
    for err in exc.errors(include_url=False):
        item: dict[str, Any] = {
            "type": str(err.get("type", "")),
            "loc": list(err.get("loc", ())),
            "msg": str(err.get("msg", "")),
        }
        if "input" in err:
            raw_input = err["input"]
            if isinstance(raw_input, (str, int, float, bool)) or raw_input is None:
                item["input"] = raw_input
            else:
                item["input"] = repr(raw_input)
        serialized.append(item)
    return serialized


class AgyCliProvider(BaseLLMProvider):
    """Antigravity CLI（`agy`）异步子进程驱动。

    做什么：
        在 `PromptWorkspaceBuilder` 准备的隔离目录 `cwd` 中启动 `agy` 子进程，
        以 `--output-format stream-json` 实时消费 NDJSON 流并按需触发双保险 `--json-schema`
        结构化兜底，同时在超时/取消与 `aclose()` 时可靠回收在途子进程。

    为什么这么做（M3-R01 / M3-R03 / M3-R05 / M3-R06 / D-02）：
        1. 直接平级继承 `BaseLLMProvider`，零 `openai`/`httpx` 依赖；
        2. 隔离 `cwd` 与默认禁用 `--dangerously-skip-permissions` 防止模型越权触发工具；
        3. 提供 `command_prefix` 测试注入参数，使 Windows 测试可直连伪 Python CLI 并精确
           验真子进程 PID 回收，避免 `.cmd` 包装残留。
    """

    def __init__(
        self,
        profile: AgyProfileConfig,
        gateway_config: LlmGatewayConfig | None = None,
        *,
        workspace_builder: PromptWorkspaceBuilder | None = None,
        command_prefix: Sequence[str] | None = None,
    ) -> None:
        """初始化 `AgyCliProvider` 实例。

        参数：
            profile: 冻结的 `AgyProfileConfig` 配置对象。
            gateway_config: 可选网关总配置（用于推导默认 `workspace_root`，兼容工厂协议）。
            workspace_builder: 可选显式注入的隔离工作区构建器。
            command_prefix: 可选命令前缀（如 `[sys.executable, "fake_agy_cli.py"]`），
                仅用于测试直连伪 CLI；生产默认 `None` 时自动解析 `agy` 可执行文件。
        """
        if not isinstance(profile, AgyProfileConfig):
            raise LlmConfigError(
                f"AgyCliProvider 仅接受 AgyProfileConfig，实际收到: {type(profile).__name__}"
            )

        self._profile: AgyProfileConfig = profile

        if workspace_builder is not None:
            self._workspace_builder: PromptWorkspaceBuilder = workspace_builder
        else:
            ws_root = (
                gateway_config.workspace_root
                if gateway_config is not None
                else resolve_default_workspace_root()
            )
            self._workspace_builder = PromptWorkspaceBuilder(ws_root)

        if command_prefix is not None:
            normalized_prefix = tuple(str(part).strip() for part in command_prefix)
            if not normalized_prefix or any(not part for part in normalized_prefix):
                raise LlmConfigError("AgyCliProvider.command_prefix 若显式提供则不能为空序列或含空白项")
            self._command_prefix: tuple[str, ...] | None = normalized_prefix
        else:
            self._command_prefix = None

        self._active_procs: set[asyncio.subprocess.Process] = set()

    @property
    def profile_id(self) -> str:
        """返回绑定的 Profile 唯一标识。"""
        return self._profile.profile_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        """返回 AGY CLI 驱动的静态能力声明。"""
        return ProviderCapabilities(
            provider_type="agy",
            supports_streaming=True,
            supports_thinking_stream=True,
            supports_conversation_resume=True,
            supports_skill_workspace=True,
            supports_mcp_passthrough=True,
        )

    def _resolve_command_prefix(self) -> tuple[str, ...]:
        """按 `command_prefix > profile.executable_path > PATH(agy/agy.exe)` 顺序解析启动命令前缀。"""
        if self._command_prefix is not None:
            return self._command_prefix

        if self._profile.executable_path:
            configured = self._profile.executable_path.strip()
            if configured:
                configured_path = Path(configured)
                if configured_path.is_file():
                    return (str(configured_path),)
                resolved_from_path = shutil.which(configured)
                if resolved_from_path:
                    return (resolved_from_path,)
            raise ProviderUnavailableError(
                f"配置的 agy 可执行文件不存在或不可执行: {self._profile.executable_path}",
                provider_id=self.profile_id,
                retryable=True,
                details={"executable_path": self._profile.executable_path},
            )

        found = shutil.which("agy") or shutil.which("agy.exe")
        if not found:
            raise ProviderUnavailableError(
                "未在系统 PATH 中找到 agy / agy.exe 可执行文件，请检查安装或配置 executable_path",
                provider_id=self.profile_id,
                retryable=True,
            )
        return (found,)

    def _compose_prompt(
        self,
        ws: PreparedWorkspace,
        user_prompt: str,
        response_model: type[BaseModel] | None,
    ) -> str:
        """组合隔离工作区前缀、用户输入与可选的紧凑 JSON Schema 约束说明。"""
        base_prompt = f"{ws.prompt_prefix}{user_prompt}" if ws.prompt_prefix else user_prompt
        if response_model is None:
            return base_prompt

        compact_schema = compact_json_schema(response_model)
        return (
            f"{base_prompt}\n\n"
            "[结构化输出契约] 请仅输出一个合法的 JSON 对象（不要附加额外解释或前后缀文本），"
            f"且必须严格符合以下 JSON Schema：\n{compact_schema}"
        )

    def _build_argv(
        self,
        cmd_prefix: Sequence[str],
        composed_prompt: str,
        *,
        effort: EffortLevel,
        model: str | None,
        conversation_id: str | None,
        allow_mcp_tools: bool,
        schema_file: Path | None,
    ) -> list[str]:
        """组装安全的 `agy` 子进程参数列表（按 M3-R01/M3-R05 严格门控权限与参数）。"""
        argv: list[str] = [
            *cmd_prefix,
            "-p",
            composed_prompt,
            "--output-format",
            "stream-json",
            "--effort",
            effort,
            "--disable-slash-commands",
        ]

        if model is not None:
            normalized_model = model.strip()
            if normalized_model and normalized_model.lower() != "default":
                argv.extend(["--model", normalized_model])

        if conversation_id is not None:
            normalized_conv = conversation_id.strip()
            if normalized_conv:
                argv.extend(["--conversation", normalized_conv])

        if allow_mcp_tools:
            argv.append("--dangerously-skip-permissions")

        if schema_file is not None:
            argv.extend(["--json-schema", str(schema_file)])

        return argv

    async def _terminate_process(self, proc: asyncio.subprocess.Process) -> None:
        """可靠回收仍在运行的异步子进程：先 `terminate()` 宽限 2.0s，仍存活则 `kill()` + `wait()`。

        为什么这么做（M3-R06）：
            防止超时、任务取消或 `aclose()` 时在 Windows/POSIX 留下孤儿进程或占用隔离工作区文件句柄。
        """
        if proc.returncode is not None:
            return

        try:
            proc.terminate()
        except ProcessLookupError:
            return
        except OSError:
            pass

        try:
            await asyncio.wait_for(proc.wait(), timeout=_SUBPROCESS_TERMINATE_GRACE_SEC)
            return
        except TimeoutError:
            pass

        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                return
            except OSError:
                pass
            await proc.wait()

    async def _safe_emit(
        self,
        on_stream_event: StreamEventCallback | None,
        event: StreamEvent,
    ) -> None:
        """受异常隔离保护的流式事件推送，确保回调错误不中断子进程流消费与回收。"""
        if on_stream_event is None:
            return
        try:
            await on_stream_event(event)
        except Exception as exc:
            _LOGGER.warning(
                "AgyCliProvider(%s) 流式事件回调抛出异常（已隔离忽略）: %s",
                self.profile_id,
                exc,
            )

    def _raise_subprocess_error(self, result: _AgySubprocessResult) -> None:
        """将子进程非零退出码按 `stderr` 特征映射为脱敏后的分层领域异常。"""
        stderr_clean = redact_secrets(result.stderr_text.strip())
        lowered = stderr_clean.lower()
        details = {
            "returncode": result.returncode,
            "stderr_preview": stderr_clean[:500],
        }
        if any(marker in lowered for marker in _AUTH_ERROR_MARKERS):
            raise ProviderAuthError(
                f"agy CLI 鉴权或登录态异常（退出码 {result.returncode}）: {stderr_clean[:300]}",
                provider_id=self.profile_id,
                retryable=False,
                details=details,
            )
        raise ProviderUnavailableError(
            f"agy CLI 子进程异常退出（退出码 {result.returncode}）: {stderr_clean[:300]}",
            provider_id=self.profile_id,
            retryable=True,
            details=details,
        )

    def _validate_structured_result(
        self,
        result: _AgySubprocessResult,
        response_model: type[TModel],
    ) -> tuple[TModel, dict[str, Any]]:
        """优先校验 `structured_output`，否则回落对文本执行 `parse_and_validate_model`。"""
        if result.structured_output is not None:
            try:
                parsed = response_model.model_validate(result.structured_output)
                return parsed, parsed.model_dump(mode="json")
            except ValidationError as exc:
                raw_json = json.dumps(result.structured_output, ensure_ascii=False)
                serialized_errors = _serialize_pydantic_errors(exc)
                raise StructuredOutputError(
                    f"agy CLI 返回的 structured_output 未通过 {response_model.__name__} 校验"
                    f"（共 {len(serialized_errors)} 项错误）",
                    raw_preview=raw_json,
                    validation_errors=serialized_errors,
                    provider_id=self.profile_id,
                ) from exc

        return parse_and_validate_model(
            result.text,
            response_model,
            provider_id=self.profile_id,
        )

    async def _invoke_once(
        self,
        *,
        cmd_prefix: Sequence[str],
        ws: PreparedWorkspace,
        request: LLMGenerateRequest[Any],
        composed_prompt: str,
        effort: EffortLevel,
        model: str | None,
        conversation_id: str | None,
        allow_mcp_tools: bool,
        timeout_sec: float,
        schema_file: Path | None,
        on_stream_event: StreamEventCallback | None,
        seq_counter: list[int],
    ) -> _AgySubprocessResult:
        """执行单轮 `agy` 异步子进程调用，并发消费 `stdout`/`stderr` 并确保 `finally` 防孤儿回收。"""
        argv = self._build_argv(
            cmd_prefix,
            composed_prompt,
            effort=effort,
            model=model,
            conversation_id=conversation_id,
            allow_mcp_tools=allow_mcp_tools,
            schema_file=schema_file,
        )

        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(ws.cwd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            if schema_file is not None:
                schema_file.unlink(missing_ok=True)
            raise ProviderUnavailableError(
                f"启动 agy CLI 子进程失败: {exc}",
                provider_id=self.profile_id,
                retryable=True,
                details={"os_error": str(exc)},
            ) from exc

        self._active_procs.add(proc)
        assert proc.stdout is not None
        assert proc.stderr is not None

        # 并发消费 stderr，避免 stdout/stderr 同时大量输出时在 Windows 触发管道写满死锁
        stderr_task: asyncio.Task[bytes] = asyncio.create_task(proc.stderr.read())

        conv_id: str | None = conversation_id
        text_parts: list[str] = []
        thinking_parts: list[str] = []
        final_response_text: str = ""
        structured_output: dict[str, Any] | None = None
        usage = TokenUsageDTO()

        try:
            async with asyncio.timeout(timeout_sec):
                while True:
                    line_bytes = await proc.stdout.readline()
                    if not line_bytes:
                        break

                    line_str = line_bytes.decode("utf-8", errors="replace").strip()
                    if not line_str or not line_str.startswith("{"):
                        continue

                    try:
                        evt = json.loads(line_str)
                    except json.JSONDecodeError:
                        continue

                    if not isinstance(evt, Mapping):
                        continue

                    etype = evt.get("event")

                    if etype == "init":
                        raw_conv = evt.get("conversation_id")
                        if isinstance(raw_conv, str) and raw_conv.strip():
                            conv_id = raw_conv.strip()

                    elif etype == "step_update":
                        step_obj = evt.get("step_update")
                        su = step_obj if isinstance(step_obj, Mapping) else evt

                        thinking_chunk = (
                            su.get("thinking_delta")
                            or su.get("reasoning_delta")
                            or su.get("reasoning")
                        )
                        if isinstance(thinking_chunk, str) and thinking_chunk:
                            thinking_parts.append(thinking_chunk)
                            if request.enable_thinking:
                                seq_counter[0] += 1
                                await self._safe_emit(
                                    on_stream_event,
                                    StreamEvent(
                                        role_tier=request.role_tier,
                                        chunk_type="THINKING",
                                        content=thinking_chunk,
                                        provider_id=self.profile_id,
                                        seq=seq_counter[0],
                                    ),
                                )

                        text_chunk = su.get("text_delta")
                        if isinstance(text_chunk, str) and text_chunk:
                            text_parts.append(text_chunk)
                            seq_counter[0] += 1
                            await self._safe_emit(
                                on_stream_event,
                                StreamEvent(
                                    role_tier=request.role_tier,
                                    chunk_type="TEXT",
                                    content=text_chunk,
                                    provider_id=self.profile_id,
                                    seq=seq_counter[0],
                                ),
                            )

                        if "usage" in su:
                            usage = _parse_usage_dict(su.get("usage"), usage)

                    elif etype == "result":
                        res_obj = evt.get("result")
                        res = res_obj if isinstance(res_obj, Mapping) else evt

                        raw_conv = res.get("conversation_id")
                        if isinstance(raw_conv, str) and raw_conv.strip():
                            conv_id = raw_conv.strip()

                        raw_response = res.get("response")
                        if isinstance(raw_response, str):
                            final_response_text = raw_response

                        raw_structured = res.get("structured_output")
                        if isinstance(raw_structured, Mapping):
                            structured_output = dict(raw_structured)

                        raw_thinking = res.get("thinking_log") or res.get("thinking")
                        if isinstance(raw_thinking, str) and raw_thinking and not thinking_parts:
                            thinking_parts.append(raw_thinking)

                        if "usage" in res:
                            usage = _parse_usage_dict(res.get("usage"), usage)

                returncode = await proc.wait()
                stderr_bytes = await stderr_task
        except TimeoutError as exc:
            raise ProviderTimeoutError(
                f"agy CLI 调用超过超时上限 {timeout_sec}s（profile_id={self.profile_id}）",
                provider_id=self.profile_id,
                retryable=True,
                details={"timeout_sec": timeout_sec},
            ) from exc
        finally:
            try:
                await self._terminate_process(proc)
            finally:
                self._active_procs.discard(proc)
                if not stderr_task.done():
                    stderr_task.cancel()
                    try:
                        await stderr_task
                    except (asyncio.CancelledError, Exception):
                        pass
                if schema_file is not None:
                    schema_file.unlink(missing_ok=True)

        merged_text = final_response_text if final_response_text else "".join(text_parts)
        stderr_text = stderr_bytes.decode("utf-8", errors="replace")

        return _AgySubprocessResult(
            text=merged_text,
            thinking_log="".join(thinking_parts),
            conversation_id=conv_id,
            structured_output=structured_output,
            usage=usage,
            returncode=returncode,
            stderr_text=stderr_text,
        )

    async def generate(
        self,
        request: LLMGenerateRequest[TModel],
        on_stream_event: StreamEventCallback | None = None,
    ) -> LLMResponse[TModel]:
        """执行异步模型生成并返回强类型 `LLMResponse[TModel]`。

        做什么：
            1. 准备隔离工作区与提示词前缀，并按需附加紧凑 JSON Schema；
            2. 启动第 1 轮 `agy` 异步子进程消费 NDJSON 流；
            3. 若请求结构化模型且首轮校验失败、且 `enable_schema_fallback=True`，在隔离目录
               写入临时 `schema_<uuid>.json` 并以 `conversation_id=None` 发起第 2 轮强约束重试；
            4. 汇总文本、结构化模型、思考日志、会话 ID、Token 用量与响应元数据。
        """
        t0 = time.perf_counter()
        cmd_prefix = self._resolve_command_prefix()

        effective_timeout = (
            request.timeout_sec if request.timeout_sec is not None else self._profile.timeout_sec
        )
        effective_effort: EffortLevel = request.effort
        effective_model = (
            request.model_override if request.model_override is not None else self._profile.model
        )
        effective_allow_mcp = bool(
            request.allow_mcp_tools or self._profile.allow_mcp_tools_default
        )

        ws = self._workspace_builder.prepare(
            request.role_tier,
            request.system_prompt,
            self._profile.prompt_injection_mode,
            allow_mcp_tools=effective_allow_mcp,
        )
        composed_prompt = self._compose_prompt(ws, request.prompt, request.response_model)
        seq_counter: list[int] = [0]

        first_result = await self._invoke_once(
            cmd_prefix=cmd_prefix,
            ws=ws,
            request=request,
            composed_prompt=composed_prompt,
            effort=effective_effort,
            model=effective_model,
            conversation_id=request.conversation_id,
            allow_mcp_tools=effective_allow_mcp,
            timeout_sec=effective_timeout,
            schema_file=None,
            on_stream_event=on_stream_event,
            seq_counter=seq_counter,
        )
        if first_result.returncode != 0:
            self._raise_subprocess_error(first_result)

        used_schema_fallback = False
        final_result = first_result
        total_usage = first_result.usage
        combined_thinking = first_result.thinking_log
        parsed_model: TModel | None = None
        structured_data: dict[str, Any] | None = None

        if request.response_model is not None:
            try:
                parsed_model, structured_data = self._validate_structured_result(
                    first_result,
                    request.response_model,
                )
            except StructuredOutputError:
                if not self._profile.enable_schema_fallback:
                    raise

                schema_file = ws.cwd / f"schema_{uuid.uuid4().hex}.json"
                schema_file.write_text(
                    json.dumps(request.response_model.model_json_schema(), ensure_ascii=False),
                    encoding="utf-8",
                )
                fallback_result = await self._invoke_once(
                    cmd_prefix=cmd_prefix,
                    ws=ws,
                    request=request,
                    composed_prompt=composed_prompt,
                    effort=effective_effort,
                    model=effective_model,
                    conversation_id=None,
                    allow_mcp_tools=effective_allow_mcp,
                    timeout_sec=effective_timeout,
                    schema_file=schema_file,
                    on_stream_event=on_stream_event,
                    seq_counter=seq_counter,
                )
                if fallback_result.returncode != 0:
                    self._raise_subprocess_error(fallback_result)

                parsed_model, structured_data = self._validate_structured_result(
                    fallback_result,
                    request.response_model,
                )
                used_schema_fallback = True
                final_result = fallback_result
                total_usage = _merge_usage(first_result.usage, fallback_result.usage)
                if fallback_result.thinking_log:
                    combined_thinking = (
                        f"{combined_thinking}\n{fallback_result.thinking_log}"
                        if combined_thinking
                        else fallback_result.thinking_log
                    )

        latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
        backend_used = (
            f"agy-cli(effort={effective_effort},schema-fallback)"
            if used_schema_fallback
            else f"agy-cli(effort={effective_effort})"
        )
        final_text = final_result.text
        if not final_text and structured_data is not None:
            final_text = json.dumps(structured_data, ensure_ascii=False)

        meta = LLMResponseMeta(
            role_tier=request.role_tier,
            provider_type="agy",
            profile_id=self.profile_id,
            backend_used=backend_used,
            latency_ms=latency_ms,
            conversation_id=final_result.conversation_id,
            used_schema_fallback=used_schema_fallback,
            injection_mode_used=ws.injection_mode,
            usage=total_usage,
        )
        return LLMResponse[TModel](
            text=final_text,
            structured_data=structured_data,
            parsed_model=parsed_model,
            thinking_log=combined_thinking,
            conversation_id=final_result.conversation_id,
            backend_used=backend_used,
            latency_ms=latency_ms,
            meta=meta,
        )

    async def health_check(self, timeout_sec: float = 10.0) -> ProviderHealthDTO:
        """通过执行 `agy --version` 检查 CLI 可用性与响应耗时（绝不向外抛出异常）。"""
        t0 = time.perf_counter()
        try:
            cmd_prefix = self._resolve_command_prefix()
        except ProviderUnavailableError as exc:
            latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
            return ProviderHealthDTO(
                profile_id=self.profile_id,
                provider_type="agy",
                available=False,
                latency_ms=latency_ms,
                detail=exc.message,
                error_code=exc.code,
            )

        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd_prefix,
                "--version",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._active_procs.add(proc)
            async with asyncio.timeout(timeout_sec):
                stdout_bytes, stderr_bytes = await proc.communicate()
        except TimeoutError:
            latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
            return ProviderHealthDTO(
                profile_id=self.profile_id,
                provider_type="agy",
                available=False,
                latency_ms=latency_ms,
                detail=f"agy --version 探活超过 {timeout_sec}s 超时",
                error_code="PROVIDER_TIMEOUT",
            )
        except OSError as exc:
            latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
            return ProviderHealthDTO(
                profile_id=self.profile_id,
                provider_type="agy",
                available=False,
                latency_ms=latency_ms,
                detail=redact_secrets(f"执行 agy --version 失败: {exc}"),
                error_code="PROVIDER_UNAVAILABLE",
            )
        finally:
            if proc is not None:
                try:
                    await self._terminate_process(proc)
                finally:
                    self._active_procs.discard(proc)

        latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
        stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

        if proc.returncode == 0:
            first_line = next((ln.strip() for ln in stdout_text.splitlines() if ln.strip()), "")
            detail = redact_secrets(first_line or "agy CLI available")
            return ProviderHealthDTO(
                profile_id=self.profile_id,
                provider_type="agy",
                available=True,
                latency_ms=latency_ms,
                detail=detail,
                error_code=None,
            )

        err_preview = redact_secrets(stderr_text or stdout_text or f"exit code {proc.returncode}")
        return ProviderHealthDTO(
            profile_id=self.profile_id,
            provider_type="agy",
            available=False,
            latency_ms=latency_ms,
            detail=f"agy --version 返回非零退出码 ({proc.returncode}): {err_preview[:200]}",
            error_code="PROVIDER_UNAVAILABLE",
        )

    async def aclose(self) -> None:
        """强制清理当前 Provider 追踪的所有在途异步子进程，防止退出后残留孤儿进程。"""
        snapshot = list(self._active_procs)
        self._active_procs.clear()
        for proc in snapshot:
            try:
                await self._terminate_process(proc)
            except Exception as exc:
                _LOGGER.warning(
                    "AgyCliProvider(%s) aclose 回收子进程失败（已跳过）: %s",
                    self.profile_id,
                    exc,
                )


__all__: list[str] = [
    "AgyCliProvider",
]

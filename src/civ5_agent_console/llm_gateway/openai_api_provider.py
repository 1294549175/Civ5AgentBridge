"""Civ5 多模型统一网关 OpenAI 兼容 HTTP/SSE 异步驱动（`civ5_agent_console.llm_gateway.openai_api_provider`）。

模块职责：
    实现平级 `BaseLLMProvider` 子类 `OpenAICompatibleApiProvider`，通过官方异步 SDK
    `openai.AsyncOpenAI` 与 `httpx.AsyncClient` 连接任意 OpenAI 兼容 API 端点（包括
    OpenAI 官方、DeepSeek、OpenRouter、SiliconFlow、Ollama/vLLM 等本地无密钥服务）：
    1. 运行期延迟读取环境变量密钥（`api_key_env=None` 时使用本地占位密钥），构造期零网络 I/O；
    2. 按 `profile.proxy_url > default_proxy_url > gateway_config.default_proxy_url` 透传代理；
    3. SSE 流式拆分思考内容（`reasoning_content` / `reasoning`）与正文（`content`），
       `thinking_log` 始终累积，仅当 `request.enable_thinking=True` 时推送 `THINKING` 事件；
    4. 默认附带 `stream_options={"include_usage": True}`，遇 `400`/`422` 自动去掉重试 1 次并在
       实例级缓存降级标记（`D-03`）；
    5. 支持 `none` / `json_object` / `json_schema` 三种结构化模式与同后端校验修正重试；
    6. 所有 SDK/HTTP 异常与预览文本全量脱敏后快速失败，提供 `health_check()` 与幂等 `aclose()`。

依赖边界与关联红线（M3-R02 / M3-R03 / M3-R04 / M3-R05 / M3-R06 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`、`openai`、`httpx`、`civ5_agent_console.schemas.llm`
      以及同包 `.base`、`.config`、`.errors`、`.json_utils`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`tests.*` 或 `agy_provider`；
    - 严禁使用 `print()` 或直接访问 `sys.stdout`，代码字面量严禁出现禁用参数；
    - 显式设置 `AsyncOpenAI(..., max_retries=0)`，遵循快速失败契约，绝不静默切换后端。
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

import httpx
import openai
from openai import AsyncOpenAI
from pydantic import BaseModel

from civ5_agent_console.schemas.llm import (
    LLMResponse,
    LLMResponseMeta,
    ProviderCapabilities,
    ProviderHealthDTO,
    StreamEvent,
    TokenUsageDTO,
)

from .base import BaseLLMProvider, LLMGenerateRequest, StreamEventCallback, TModel
from .config import LlmGatewayConfig, OpenAIApiProfileConfig
from .errors import (
    Civ5LlmError,
    LlmConfigError,
    ProviderAuthError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StructuredOutputError,
    redact_secrets,
)
from .json_utils import compact_json_schema, parse_and_validate_model

_LOGGER = logging.getLogger(__name__)

_LOCAL_NO_KEY_PLACEHOLDER: str = "local-no-key"
"""当 `profile.api_key_env is None`（本地无鉴权端点如 Ollama/vLLM）时注入的占位密钥。"""

_SCHEMA_REPAIR_SYSTEM_HINT: str = (
    "你上一轮的输出未通过目标 JSON Schema 校验，请仅输出一个合法且完整符合要求的 JSON 对象，"
    "不要附加额外说明文字或 Markdown 围栏。\n校验错误摘要：\n{errors_summary}"
)
"""同后端结构化校验失败重试轮使用的精简格式修正指令模板。"""


def _elapsed_ms(start_perf: float) -> int:
    """计算从单调时钟起点 `start_perf` 到当前的非负整数毫秒耗时。"""
    return max(0, int(round((time.perf_counter() - start_perf) * 1000.0)))


def _add_usage(left: TokenUsageDTO, right: TokenUsageDTO) -> TokenUsageDTO:
    """合并多轮结构化修正重试累计的 Token 用量统计。"""
    return TokenUsageDTO(
        prompt_tokens=left.prompt_tokens + right.prompt_tokens,
        completion_tokens=left.completion_tokens + right.completion_tokens,
        thinking_tokens=left.thinking_tokens + right.thinking_tokens,
        total_tokens=left.total_tokens + right.total_tokens,
    )


def _extract_thinking_delta(delta: Any) -> str:
    """从 SSE chunk 的 `delta` 对象提取兼容多厂商的思考流文本片段。

    做什么：
        依次兼容标准扩展属性 `reasoning_content`、`reasoning` 以及 Pydantic `model_extra`
        中透传的同名字段，返回非空字符串；未命中时返回空字符串。

    为什么这么做：
        不同 OpenAI 兼容端点（如 DeepSeek、OpenRouter、本地推理引擎）对思考链增量字段
        命名不统一，统一在单点提取可保持主循环简洁且无需厂商硬编码分支。
    """
    for attr in ("reasoning_content", "reasoning"):
        val = getattr(delta, attr, None)
        if isinstance(val, str) and val:
            return val

    extra = getattr(delta, "model_extra", None)
    if isinstance(extra, dict):
        for key in ("reasoning_content", "reasoning"):
            val = extra.get(key)
            if isinstance(val, str) and val:
                return val
    return ""


def _extract_usage_dto(chunk: Any) -> TokenUsageDTO | None:
    """从 SSE chunk 提取标准化 `TokenUsageDTO`（含可选思考 Token 计数）。"""
    usage_obj = getattr(chunk, "usage", None)
    if usage_obj is None:
        return None

    prompt_tokens = max(0, int(getattr(usage_obj, "prompt_tokens", 0) or 0))
    completion_tokens = max(0, int(getattr(usage_obj, "completion_tokens", 0) or 0))
    total_tokens = max(0, int(getattr(usage_obj, "total_tokens", 0) or 0))

    thinking_tokens = 0
    details = getattr(usage_obj, "completion_tokens_details", None)
    if details is not None:
        reasoning_val = getattr(details, "reasoning_tokens", None)
        if isinstance(reasoning_val, int) and reasoning_val > 0:
            thinking_tokens = reasoning_val
    else:
        extra = getattr(usage_obj, "model_extra", None)
        if isinstance(extra, dict):
            for key in ("reasoning_tokens", "thinking_tokens"):
                raw_val = extra.get(key)
                if isinstance(raw_val, int) and raw_val > 0:
                    thinking_tokens = raw_val
                    break

    if total_tokens == 0 and (prompt_tokens > 0 or completion_tokens > 0):
        total_tokens = prompt_tokens + completion_tokens

    return TokenUsageDTO(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        thinking_tokens=thinking_tokens,
        total_tokens=total_tokens,
    )


def _format_validation_errors_summary(
    exc: StructuredOutputError,
    *,
    secret_values: tuple[str, ...],
) -> str:
    """将结构化校验错误列表压缩为脱敏可读摘要，用于构造同后端修正提示。"""
    if exc.validation_errors:
        lines: list[str] = []
        for item in exc.validation_errors[:8]:
            loc = item.get("loc", [])
            loc_str = ".".join(str(part) for part in loc) if isinstance(loc, list) and loc else "<root>"
            msg = str(item.get("msg", ""))
            err_type = str(item.get("type", ""))
            lines.append(f"- [{loc_str}] ({err_type}): {msg}")
        raw_summary = "\n".join(lines)
    else:
        raw_summary = exc.message
    return redact_secrets(raw_summary, secret_values)


class OpenAICompatibleApiProvider(BaseLLMProvider):
    """通用 OpenAI 兼容 HTTP/SSE 异步后端驱动。

    做什么：
        基于 `openai.AsyncOpenAI` 与 `httpx.AsyncClient` 封装单 Profile 的流式生成、
        结构化输出校验与同后端重试、端点探活及连接池生命周期管理。

    为什么这么做（M3-R03 / M3-R04 / M3-R05 / M3-R06 / D-03）：
        通过平级继承 `BaseLLMProvider`、构造签名兼容 `create_default_registry()` 的
        `(profile, gateway_config)` 工厂契约、运行期延迟读密钥与全量异常脱敏，实现
        对多厂商与本地兼容服务的零硬编码统一接入。
    """

    def __init__(
        self,
        profile: OpenAIApiProfileConfig,
        gateway_config: LlmGatewayConfig | None = None,
        *,
        default_proxy_url: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        """初始化 OpenAI 兼容 API 驱动（构造期不读取环境变量、不建立网络连接）。

        参数：
            profile: 已校验的 `OpenAIApiProfileConfig` 冻结配置模型。
            gateway_config: 可选网关总配置，用于提取全局 `default_proxy_url`。
            default_proxy_url: 可选显式默认代理，优先级高于 `gateway_config.default_proxy_url`。
            http_client: 可选外部注入的 `httpx.AsyncClient`（常用于离线 `MockTransport` 测试）。
        """
        if not isinstance(profile, OpenAIApiProfileConfig):
            raise LlmConfigError(
                f"OpenAICompatibleApiProvider 需要 OpenAIApiProfileConfig，收到: {type(profile).__name__}",
                provider_id=getattr(profile, "profile_id", None),
            )

        self._profile: OpenAIApiProfileConfig = profile
        if profile.proxy_url is not None:
            effective_proxy: str | None = profile.proxy_url
        elif default_proxy_url is not None:
            effective_proxy = default_proxy_url
        elif gateway_config is not None:
            effective_proxy = gateway_config.default_proxy_url
        else:
            effective_proxy = None

        self._effective_proxy_url: str | None = effective_proxy
        self._http_client: httpx.AsyncClient | None = http_client
        self._owns_http_client: bool = http_client is None
        self._client: AsyncOpenAI | None = None
        self._active_api_key: str | None = None
        self._supports_stream_options: bool = True

    @property
    def profile_id(self) -> str:
        """返回当前驱动绑定的 Profile 唯一标识。"""
        return self._profile.profile_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        """返回 OpenAI 兼容 API 驱动的静态能力声明 DTO。"""
        return ProviderCapabilities(
            provider_type="openai_api",
            supports_streaming=True,
            supports_thinking_stream=True,
            supports_conversation_resume=False,
            supports_skill_workspace=False,
            supports_mcp_passthrough=False,
        )

    def _resolve_api_key(self) -> tuple[str, tuple[str, ...]]:
        """运行期延迟解析 API 密钥与需要精确脱敏的明文集合。

        返回：
            `(api_key, secret_values)` 二元组；本地无密钥模式返回 `("local-no-key", ())`。
        """
        env_name = self._profile.api_key_env
        if env_name is None:
            return _LOCAL_NO_KEY_PLACEHOLDER, ()

        raw_key = os.environ.get(env_name, "").strip()
        if not raw_key:
            raise ProviderAuthError(
                f"缺少必需的 API 密钥环境变量: {env_name}",
                provider_id=self.profile_id,
                details={"api_key_env": env_name},
            )
        return raw_key, (raw_key,)

    def _ensure_client(self, api_key: str, timeout_sec: float) -> AsyncOpenAI:
        """延迟初始化并复用 `httpx.AsyncClient` 与 `AsyncOpenAI` 客户端。

        做什么：
            未注入外部 `http_client` 时按有效代理与超时创建自管理连接池；
            显式设置 `max_retries=0` 关闭 SDK 隐式重试，确保超时与快速失败完全可控。
        """
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(
                proxy=self._effective_proxy_url,
                timeout=timeout_sec,
            )
            self._owns_http_client = True

        if self._client is None or self._active_api_key != api_key:
            headers = dict(self._profile.default_headers) or None
            self._client = AsyncOpenAI(
                api_key=api_key,
                base_url=self._profile.base_url,
                http_client=self._http_client,
                default_headers=headers,
                max_retries=0,
            )
            self._active_api_key = api_key

        return self._client

    def _build_messages(self, request: LLMGenerateRequest[Any]) -> list[dict[str, str]]:
        """构造初始 `system` + `user` 消息列表，并在结构化请求时嵌入紧凑 JSON Schema。"""
        system_content = request.system_prompt or ""
        if request.response_model is not None:
            schema_text = compact_json_schema(request.response_model)
            schema_instruction = (
                "请严格按照以下 JSON Schema 仅输出一个合法的 JSON 对象，不要包含多余文本：\n"
                f"{schema_text}"
            )
            system_content = (
                f"{system_content}\n\n{schema_instruction}"
                if system_content.strip()
                else schema_instruction
            )

        messages: list[dict[str, str]] = []
        if system_content.strip():
            messages.append({"role": "system", "content": system_content})
        messages.append({"role": "user", "content": request.prompt})
        return messages

    def _build_request_kwargs(
        self,
        *,
        messages: list[dict[str, str]],
        request: LLMGenerateRequest[Any],
        include_stream_options: bool,
    ) -> dict[str, Any]:
        """按 Profile 配置与当前请求组装 `chat.completions.create` 关键字参数。"""
        effective_model = request.model_override or self._profile.model
        kwargs: dict[str, Any] = {
            "model": effective_model,
            "messages": messages,
            "stream": True,
        }

        if self._profile.temperature is not None:
            kwargs["temperature"] = self._profile.temperature
        if self._profile.max_tokens is not None:
            kwargs["max_tokens"] = self._profile.max_tokens
        if include_stream_options:
            kwargs["stream_options"] = {"include_usage": True}

        if request.response_model is not None:
            if self._profile.json_mode == "json_object":
                kwargs["response_format"] = {"type": "json_object"}
            elif self._profile.json_mode == "json_schema":
                kwargs["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": request.response_model.__name__,
                        "schema": request.response_model.model_json_schema(),
                        "strict": False,
                    },
                }

        if self._profile.extra_body:
            kwargs["extra_body"] = dict(self._profile.extra_body)

        return kwargs

    def _map_openai_error(
        self,
        exc: Exception,
        *,
        secret_values: tuple[str, ...],
    ) -> Civ5LlmError:
        """将 `openai` / `httpx` / 超时异常统一映射为脱敏 `Civ5LlmError` 子类。"""
        safe_msg = redact_secrets(str(exc), secret_values)
        error_type = type(exc).__name__

        if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
            status_code = getattr(exc, "status_code", None)
            return ProviderAuthError(
                f"API 鉴权或权限校验失败 (HTTP {status_code}): {safe_msg}",
                provider_id=self.profile_id,
                retryable=False,
                details={"status_code": status_code, "error_type": error_type},
                secret_values=secret_values,
            )

        if isinstance(exc, (openai.APITimeoutError, TimeoutError, httpx.TimeoutException)):
            return ProviderTimeoutError(
                f"API 请求超时: {safe_msg}",
                provider_id=self.profile_id,
                retryable=True,
                details={"error_type": error_type},
                secret_values=secret_values,
            )

        if isinstance(exc, openai.APIStatusError):
            status_code = getattr(exc, "status_code", None)
            if status_code in (401, 403):
                return ProviderAuthError(
                    f"API 鉴权或权限校验失败 (HTTP {status_code}): {safe_msg}",
                    provider_id=self.profile_id,
                    retryable=False,
                    details={"status_code": status_code, "error_type": error_type},
                    secret_values=secret_values,
                )
            return ProviderUnavailableError(
                f"API 端点返回异常状态 (HTTP {status_code}): {safe_msg}",
                provider_id=self.profile_id,
                retryable=True,
                details={"status_code": status_code, "error_type": error_type},
                secret_values=secret_values,
            )

        if isinstance(exc, (openai.APIConnectionError, openai.APIError, httpx.HTTPError)):
            return ProviderUnavailableError(
                f"API 网络连接或服务调用失败: {safe_msg}",
                provider_id=self.profile_id,
                retryable=True,
                details={"error_type": error_type},
                secret_values=secret_values,
            )

        return ProviderUnavailableError(
            f"API 调用发生未预期异常 ({error_type}): {safe_msg}",
            provider_id=self.profile_id,
            retryable=True,
            details={"error_type": error_type},
            secret_values=secret_values,
        )

    async def _safe_emit(
        self,
        on_stream_event: StreamEventCallback | None,
        event: StreamEvent,
        *,
        secret_values: tuple[str, ...],
    ) -> None:
        """安全触发流式事件回调，隔离回调异常以防破坏底层 SSE 流与连接归还。"""
        if on_stream_event is None:
            return
        try:
            await on_stream_event(event)
        except Exception as exc:
            _LOGGER.warning(
                "OpenAICompatibleApiProvider(%s) 流式回调异常（已隔离）: %s",
                self.profile_id,
                redact_secrets(str(exc), secret_values),
            )

    async def _stream_once(
        self,
        *,
        client: AsyncOpenAI,
        messages: list[dict[str, str]],
        request: LLMGenerateRequest[Any],
        timeout_sec: float,
        secret_values: tuple[str, ...],
        on_stream_event: StreamEventCallback | None,
        seq_counter: list[int],
    ) -> tuple[str, str, TokenUsageDTO]:
        """执行单轮 SSE 流式请求并实时拆分思考与正文分块。

        做什么：
            1. 在 `asyncio.timeout(timeout_sec)` 保护下发起流式补全；
            2. 若开启 `stream_options` 遭遇 400/422，按 `D-03` 置 `_supports_stream_options=False`
               并立即去掉 `stream_options` 同后端重试 1 次；
            3. 逐 chunk 累积 `thinking_log` 与正文 `text`，仅在 `request.enable_thinking=True`
               时推送 `THINKING` 事件，并提取最终 `TokenUsageDTO`。
        """
        text_parts: list[str] = []
        thinking_parts: list[str] = []
        usage_dto = TokenUsageDTO()

        try:
            async with asyncio.timeout(timeout_sec):
                include_stream_options = self._supports_stream_options
                kwargs = self._build_request_kwargs(
                    messages=messages,
                    request=request,
                    include_stream_options=include_stream_options,
                )
                try:
                    stream = await client.chat.completions.create(
                        **kwargs,
                        timeout=timeout_sec,
                    )
                except openai.APIStatusError as status_exc:
                    if include_stream_options and status_exc.status_code in (400, 422):
                        self._supports_stream_options = False
                        _LOGGER.info(
                            "OpenAICompatibleApiProvider(%s) 端点不支持 stream_options (HTTP %s)，已缓存降级并重试",
                            self.profile_id,
                            status_exc.status_code,
                        )
                        fallback_kwargs = self._build_request_kwargs(
                            messages=messages,
                            request=request,
                            include_stream_options=False,
                        )
                        stream = await client.chat.completions.create(
                            **fallback_kwargs,
                            timeout=timeout_sec,
                        )
                    else:
                        raise

                async with stream:
                    async for chunk in stream:
                        chunk_usage = _extract_usage_dto(chunk)
                        if chunk_usage is not None:
                            usage_dto = chunk_usage

                        choices = getattr(chunk, "choices", None)
                        if not choices:
                            continue
                        delta = getattr(choices[0], "delta", None)
                        if delta is None:
                            continue

                        thinking_piece = _extract_thinking_delta(delta)
                        if thinking_piece:
                            thinking_parts.append(thinking_piece)
                            if request.enable_thinking:
                                await self._safe_emit(
                                    on_stream_event,
                                    StreamEvent(
                                        role_tier=request.role_tier,
                                        chunk_type="THINKING",
                                        content=thinking_piece,
                                        provider_id=self.profile_id,
                                        seq=seq_counter[0],
                                    ),
                                    secret_values=secret_values,
                                )
                                seq_counter[0] += 1

                        content_piece = getattr(delta, "content", None)
                        if isinstance(content_piece, str) and content_piece:
                            text_parts.append(content_piece)
                            await self._safe_emit(
                                on_stream_event,
                                StreamEvent(
                                    role_tier=request.role_tier,
                                    chunk_type="TEXT",
                                    content=content_piece,
                                    provider_id=self.profile_id,
                                    seq=seq_counter[0],
                                ),
                                secret_values=secret_values,
                            )
                            seq_counter[0] += 1
        except Civ5LlmError:
            raise
        except Exception as exc:
            raise self._map_openai_error(exc, secret_values=secret_values) from exc

        return "".join(text_parts), "".join(thinking_parts), usage_dto

    async def generate(
        self,
        request: LLMGenerateRequest[TModel],
        on_stream_event: StreamEventCallback | None = None,
    ) -> LLMResponse[TModel]:
        """执行异步 OpenAI 兼容 API 生成，按需完成结构化校验与同后端修正重试。

        参数：
            request: 标准化网关生成请求。
            on_stream_event: 可选异步流式事件回调。

        返回：
            包含正文、思考日志、可选强类型 `parsed_model` 与完整 `meta` 的 `LLMResponse[TModel]`。
        """
        t0 = time.perf_counter()
        api_key, secret_values = self._resolve_api_key()
        timeout_sec = (
            request.timeout_sec
            if request.timeout_sec is not None
            else self._profile.timeout_sec
        )
        effective_model = request.model_override or self._profile.model
        backend_used = f"{self.profile_id}:{effective_model}"

        client = self._ensure_client(api_key, timeout_sec)
        messages = self._build_messages(request)
        seq_counter: list[int] = [0]

        total_usage = TokenUsageDTO()
        thinking_segments: list[str] = []
        used_schema_fallback = False

        last_text, round_thinking, round_usage = await self._stream_once(
            client=client,
            messages=messages,
            request=request,
            timeout_sec=timeout_sec,
            secret_values=secret_values,
            on_stream_event=on_stream_event,
            seq_counter=seq_counter,
        )
        total_usage = _add_usage(total_usage, round_usage)
        if round_thinking:
            thinking_segments.append(round_thinking)

        parsed_model: TModel | None = None
        structured_data: dict[str, Any] | None = None

        if request.response_model is not None:
            max_retries = self._profile.max_schema_retries
            for attempt in range(max_retries + 1):
                try:
                    parsed_model, structured_data = parse_and_validate_model(
                        last_text,
                        request.response_model,
                        provider_id=self.profile_id,
                    )
                    break
                except StructuredOutputError as schema_exc:
                    if attempt >= max_retries:
                        # 使用运行期 secret_values 重新脱敏，确保非标准格式密钥亦零泄露
                        raise StructuredOutputError(
                            schema_exc.message,
                            raw_preview=last_text,
                            validation_errors=schema_exc.validation_errors,
                            provider_id=self.profile_id,
                            details={
                                "attempts": attempt + 1,
                                "response_model": request.response_model.__name__,
                            },
                            secret_values=secret_values,
                        ) from schema_exc

                    used_schema_fallback = True
                    errors_summary = _format_validation_errors_summary(
                        schema_exc,
                        secret_values=secret_values,
                    )
                    messages.append({"role": "assistant", "content": last_text})
                    messages.append(
                        {
                            "role": "user",
                            "content": _SCHEMA_REPAIR_SYSTEM_HINT.format(
                                errors_summary=errors_summary
                            ),
                        }
                    )
                    last_text, round_thinking, round_usage = await self._stream_once(
                        client=client,
                        messages=messages,
                        request=request,
                        timeout_sec=timeout_sec,
                        secret_values=secret_values,
                        on_stream_event=on_stream_event,
                        seq_counter=seq_counter,
                    )
                    total_usage = _add_usage(total_usage, round_usage)
                    if round_thinking:
                        thinking_segments.append(round_thinking)

        latency_ms = _elapsed_ms(t0)
        thinking_log = "\n".join(thinking_segments)

        meta = LLMResponseMeta(
            role_tier=request.role_tier,
            provider_type="openai_api",
            profile_id=self.profile_id,
            backend_used=backend_used,
            latency_ms=latency_ms,
            conversation_id=None,
            used_schema_fallback=used_schema_fallback,
            injection_mode_used="INLINE_PROMPT",
            usage=total_usage,
        )
        return LLMResponse[TModel](
            text=last_text,
            structured_data=structured_data,
            parsed_model=parsed_model,
            thinking_log=thinking_log,
            conversation_id=None,
            backend_used=backend_used,
            latency_ms=latency_ms,
            meta=meta,
        )

    async def health_check(self, timeout_sec: float = 10.0) -> ProviderHealthDTO:
        """执行异步健康探活（校验密钥并请求 `GET /models`，不向外抛业务异常）。

        做什么（D-03）：
            - 先检查密钥环境变量是否存在（`api_key_env=None` 直接放行）；
            - 请求 `GET /models`：`2xx` 判可用；`404`/`405` 判端点可达但未实现 `/models`（`available=True`）；
              `401`/`403` 判鉴权失败；超时判 `PROVIDER_TIMEOUT`；其余网络或 5xx 错判 `PROVIDER_UNAVAILABLE`。
        """
        t0 = time.perf_counter()
        try:
            api_key, secret_values = self._resolve_api_key()
        except ProviderAuthError as exc:
            return ProviderHealthDTO(
                profile_id=self.profile_id,
                provider_type="openai_api",
                available=False,
                latency_ms=_elapsed_ms(t0),
                detail=exc.message,
                error_code=exc.code,
            )

        try:
            client = self._ensure_client(api_key, timeout_sec)
            async with asyncio.timeout(timeout_sec):
                models_page = await client.models.list(timeout=timeout_sec)
            model_count = len(getattr(models_page, "data", []) or [])
            return ProviderHealthDTO(
                profile_id=self.profile_id,
                provider_type="openai_api",
                available=True,
                latency_ms=_elapsed_ms(t0),
                detail=f"端点可达，/models 返回 {model_count} 个模型",
                error_code=None,
            )
        except openai.APIStatusError as exc:
            status_code = getattr(exc, "status_code", None)
            if status_code in (404, 405):
                return ProviderHealthDTO(
                    profile_id=self.profile_id,
                    provider_type="openai_api",
                    available=True,
                    latency_ms=_elapsed_ms(t0),
                    detail=f"端点可达（HTTP {status_code}，服务未实现 /models 路由）",
                    error_code=None,
                )
            mapped = self._map_openai_error(exc, secret_values=secret_values)
            return ProviderHealthDTO(
                profile_id=self.profile_id,
                provider_type="openai_api",
                available=False,
                latency_ms=_elapsed_ms(t0),
                detail=mapped.message,
                error_code=mapped.code,
            )
        except Exception as exc:
            mapped = self._map_openai_error(exc, secret_values=secret_values)
            return ProviderHealthDTO(
                profile_id=self.profile_id,
                provider_type="openai_api",
                available=False,
                latency_ms=_elapsed_ms(t0),
                detail=mapped.message,
                error_code=mapped.code,
            )

    async def aclose(self) -> None:
        """幂等释放内部 `AsyncOpenAI` 客户端与自建 `httpx.AsyncClient` 连接池。

        做什么：
            仅当连接池由本实例内部创建（`_owns_http_client=True`）时关闭底层 `httpx.AsyncClient`，
            避免误关闭测试或上层调用方显式注入的共享客户端。
        """
        client = self._client
        http_client = self._http_client
        owns_http_client = self._owns_http_client

        self._client = None
        self._active_api_key = None
        if owns_http_client:
            self._http_client = None

        if owns_http_client:
            if client is not None:
                await client.close()
            if http_client is not None and not http_client.is_closed:
                await http_client.aclose()


__all__: list[str] = [
    "OpenAICompatibleApiProvider",
]

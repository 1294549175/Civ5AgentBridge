"""Civ5 多模型统一网关 OpenAI 兼容 HTTP/SSE 异步驱动（`civ5_agent_console.llm_gateway.openai_api_provider`）。

模块职责：
    实现平级 `BaseLLMProvider` 子类 `OpenAICompatibleApiProvider`，通过官方异步 SDK
    `openai.AsyncOpenAI` 与 `httpx.AsyncClient` 连接任意 OpenAI 兼容 API 端点（包括
    OpenAI 官方、DeepSeek、OpenRouter、SiliconFlow、Ollama/vLLM 等本地无密钥服务）：
    1. 运行期延迟读取环境变量密钥（`api_key_env=None` 时使用本地占位密钥），构造期零网络 I/O；
    2. 按 `profile.proxy_url > default_proxy_url > gateway_config.default_proxy_url` 透传代理；
    3. SSE 流式拆分思考内容（`reasoning_content` / `reasoning`）、正文（`content`）与原生
       `delta.tool_calls` 分片，`thinking_log` 始终累积，仅当 `request.enable_thinking=True`
       时推送 `THINKING` 事件；
    4. 默认附带 `stream_options={"include_usage": True}`，遇 `400`/`422` 自动去掉重试 1 次并在
       实例级缓存降级标记（`D-03`）；
    5. 支持多模态 Base64 `image_url`（默认单图上限 10 MB）、多轮 `assistant.tool_calls` →
       逐 ID 纯文本 `tool` 回执 → 一条带图片 ID/说明的 `user` 多模态消息序列化及折叠图保留；
    6. 支持 `auto` / `native_function_call` / `json_envelope` 双轨工具调度：原生轨道按索引
       聚合工具调用并拦截截断/破损参数（按配置至多同后端修正 1 次），`auto` 仅在明确识别
       端点拒绝原生 `tools` 时切换同一后端的 JSON 信封并缓存标记；
    7. 支持 `none` / `json_object` / `json_schema` 三种结构化模式与同后端校验修正重试；
    8. 所有 SDK/HTTP 异常与预览文本全量脱敏后快速失败，提供 `health_check()` 与幂等 `aclose()`。

依赖边界与关联红线（M3-R02 / M3-R03 / M3-R04 / M3-R05 / M3-R06 / D-03 / M4-P2）：
    - 仅允许依赖 Python 标准库、`pydantic`、`openai`、`httpx`、`civ5_agent_console.schemas.llm`
      以及同包 `.base`、`.config`、`.errors`、`.json_utils`、`.tool_envelope`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`civ5_agent_console.orchestrator.*`、
      `tests.*` 或 `agy_provider`；
    - 严禁使用 `print()` 或直接访问 `sys.stdout`，代码字面量严禁出现禁用参数；
    - 显式设置 `AsyncOpenAI(..., max_retries=0)`，遵循快速失败契约，绝不静默切换后端。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Literal

import httpx
import openai
from openai import AsyncOpenAI

from civ5_agent_console.schemas.llm import (
    ImageAttachmentDTO,
    LLMMessageDTO,
    LLMResponse,
    LLMResponseMeta,
    ProviderCapabilities,
    ProviderHealthDTO,
    StopReasonEnum,
    StreamEvent,
    TokenUsageDTO,
    ToolCallDTO,
    ToolSpecDTO,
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
from .tool_envelope import (
    build_envelope_instruction_block,
    build_step_envelope_schema,
    serialize_messages_for_envelope_prompt,
    unpack_envelope_to_response_parts,
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_MAX_IMAGE_BYTES: int = 10 * 1024 * 1024
"""默认单张图像解码后字节数上限（10 MB），防止超大图片引发内存爆胀。"""

_LOCAL_NO_KEY_PLACEHOLDER: str = "local-no-key"
"""当 `profile.api_key_env is None`（本地无鉴权端点如 Ollama/vLLM）时注入的占位密钥。"""

_SCHEMA_REPAIR_SYSTEM_HINT: str = (
    "你上一轮的输出未通过目标 JSON Schema 校验，请仅输出一个合法且完整符合要求的 JSON 对象，"
    "不要附加额外说明文字或 Markdown 围栏。\n校验错误摘要：\n{errors_summary}"
)
"""同后端结构化校验失败重试轮使用的精简格式修正指令模板。"""

_NATIVE_TOOL_REPAIR_HINT: str = (
    "你上一轮发起的工具调用存在语法破损、被截断或工具名不在允许清单内的问题。"
    "请重新给出完整且合法的工具调用（参数必须是完整闭合的 JSON 对象），"
    "或在信息已充分时直接给出最终回答。\n错误摘要：\n{errors_summary}"
)
"""原生工具调用参数破损或截断时同后端修正重试使用的提示模板。"""

_ENVELOPE_REPAIR_HINT: str = (
    "你上一轮输出的决策信封 JSON 未通过协议校验（可能存在截断、字段冲突、未知工具名或终稿字段缺失）。"
    "请严格按信封 JSON Schema 仅输出一个完整闭合的 JSON 对象，不要附加多余文本。\n校验错误摘要：\n{errors_summary}"
)
"""JSON 信封轨道反解失败时同后端修正重试使用的提示模板。"""

_DATA_URI_PREFIX_RE: re.Pattern[str] = re.compile(
    r"^data:[^;,\s]+;base64,",
    re.IGNORECASE,
)

_TOOLS_KEYWORD_RE: re.Pattern[str] = re.compile(
    r"\b(tools?|tool_choice|function_call(?:ing)?|functions?)\b",
    re.IGNORECASE,
)
_TOP_LEVEL_TOOL_PARAM_NAMES: frozenset[str] = frozenset(
    {"tools", "tool_choice", "functions", "function_call"}
)
_VALUE_VALIDATION_ERROR_CODES: frozenset[str] = frozenset(
    {
        "invalid_value",
        "unsupported_value",
        "invalid_type",
        "missing_required_parameter",
        "invalid_json_schema",
    }
)
"""表明请求参数值或 Schema 校验失败的结构化错误码集合（绝不视为端点不支持原生工具）。"""

_TOOL_VALIDATION_ERROR_RE: re.Pattern[str] = re.compile(
    r"(?:\b(?:tools|functions)\s*(?:\[\s*\d+\s*\]|\.\d+)|"
    r"\bfunction\.(?:parameters|name|description|strict)\b|"
    r"not\s+a\s+valid\s+json\s+schema|invalid\s+(?:json\s+)?schema|"
    r"schema\s+validation|"
    r"unsupported\s+value|invalid\s+value(?:\s+for)?|"
    r"not\s+supported\s+for\s+(?:the\s+)?param(?:eter)?|"
    r"(?:must\s+be\s+one\s+of|allowed\s+values|valid\s+values|expected\s+one\s+of)|"
    r"must\s+be\s+an?\s+(?:object|array|string|boolean))",
    re.IGNORECASE,
)
"""匹配工具定义 Schema 或参数取值校验错误（命中时表明端点支持工具但入参非法，绝不回退信封）。"""

_TOOL_COMBINATION_RESTRICTION_RE: re.Pattern[str] = re.compile(
    r"(?:"
    r"\b(?:when|while|if)\b"
    r"|"
    r"\b(?:together\s+with|in\s+combination\s+with|combined\s+with|alongside|along\s+with|"
    r"mutually\s+exclusive|incompatible\s+with|"
    r"cannot\s+be\s+(?:used|combined)\s+with|cannot\s+specify\s+both|"
    r"conflict(?:s|ing)?\s+with)\b"
    r"|"
    r"\b(?:not\s+(?:allowed|supported|permitted)|unsupported|cannot\s+(?:use|be\s+used))\s+(?:with|in)\s+"
    r"(?:['\"`]?response_format['\"`]?|['\"`]?json_schema['\"`]?|['\"`]?json_object['\"`]?|"
    r"['\"`]?json\s+mode['\"`]?|structured[\s_-]?outputs?|['\"`]?stream(?:ing)?['\"`]?|['\"`]?reasoning['\"`]?|"
    r"['\"`]?thinking['\"`]?|['\"`]?modalities['\"`]?|['\"`]?audio['\"`]?|"
    r"['\"`]?parallel_tool_calls['\"`]?)\b"
    r")",
    re.IGNORECASE,
)
"""匹配请求参数组合或条件限制报错（如 `tools` 与 `response_format=json_schema` 互斥），绝不缓存为全局不支持工具。"""

_TOOLS_CAPABILITY_UNSUPPORTED_RE: re.Pattern[str] = re.compile(
    r"(?:"
    r"(?:does\s+not|doesn'?t|do\s+not|don'?t|not|cannot|can'?t)\s+"
    r"(?:support|use|accept|allow)\s+[^.:\n]{0,40}\b(?:tools?|tool_choice|function[\s_-]?call(?:s|ing)?|functions?)\b"
    r"|"
    r"\b(?:tools?|tool_choice|function[\s_-]?call(?:s|ing)?|functions?)\b(?![.\[])"
    r"[^.:\n]{0,40}\b(?:(?:is|are)\s+)?(?:not\s+supported|unsupported|not\s+implemented|not\s+allowed|disabled)\b"
    r")",
    re.IGNORECASE,
)
"""匹配端点或模型明确声明不支持原生工具调用或函数调用的能力报错。"""

_TOP_LEVEL_TOOL_PARAM_REJECTED_RE: re.Pattern[str] = re.compile(
    r"(?:"
    r"(?:unknown\s+param(?:eter)?|unrecognized\s+(?:request\s+argument|param(?:eter)?|field)|"
    r"unsupported\s+param(?:eter)?|extra\s+inputs?\s+are\s+not\s+permitted)"
    r"[^.\n]{0,60}['\"`]?\b(?:tools|tool_choice|functions|function_call)\b['\"`]?(?![.\[])"
    r"|"
    r"['\"`]?\b(?:tools|tool_choice|functions|function_call)\b['\"`]?(?![.\[])"
    r"[^.\n]{0,40}(?:unknown\s+param(?:eter)?|unrecognized|unsupported\s+param(?:eter)?|"
    r"extra\s+inputs?\s+are\s+not\s+permitted)"
    r")",
    re.IGNORECASE,
)
"""匹配端点明确拒绝顶层 `tools`/`tool_choice`/`functions`/`function_call` 参数本身的报错。"""


@dataclass(slots=True)
class _ToolCallSlot:
    """单条原生 SSE 工具调用按 `index` 聚合的可变增量缓冲槽。"""

    index: int
    call_id: str = ""
    name_parts: list[str] = field(default_factory=list)
    argument_parts: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _StreamRoundResult:
    """单轮 SSE 流消费完成后的汇总载荷。"""

    text: str
    thinking: str
    usage: TokenUsageDTO
    tool_slots: list[_ToolCallSlot] = field(default_factory=list)
    finish_reason: str | None = None


class _NativeToolsUnsupportedSignal(Exception):
    """内部私有控制信号：指示 `auto` 模式下当前端点明确拒绝原生 `tools` 参数。"""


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


def _extract_tool_call_deltas(delta: Any) -> list[Any]:
    """从 SSE chunk 的 `delta` 对象安全提取 `tool_calls` 增量列表。"""
    raw_calls = getattr(delta, "tool_calls", None)
    if isinstance(raw_calls, list) and raw_calls:
        return raw_calls

    extra = getattr(delta, "model_extra", None)
    if isinstance(extra, dict):
        extra_calls = extra.get("tool_calls")
        if isinstance(extra_calls, list) and extra_calls:
            return extra_calls
    return []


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


def _read_local_image_bytes(local_path: str, max_image_bytes: int) -> bytes:
    """在工作线程中同步校验并读取本地图像字节（最多多读 1 字节以检测超限）。

    做什么：
        检查路径存在且为普通文件，以受限读取方式避免超大文件一次性占满内存，
        校验文件非空且字节大小不超过 `max_image_bytes`。

    为什么这么做（M4-P2）：
        由 `_encode_image_to_data_url` 经 `asyncio.to_thread` 调用，既不阻塞事件循环，
        又严格守住单图 10 MB 默认上限与路径存在性校验。
    """
    path = Path(local_path)
    if not path.exists():
        raise FileNotFoundError(f"图像文件不存在: {local_path}")
    if not path.is_file():
        raise ValueError(f"图像路径不是普通文件: {local_path}")

    with path.open("rb") as fp:
        raw = fp.read(max_image_bytes + 1)

    if not raw:
        raise ValueError(f"图像文件为空: {local_path}")
    if len(raw) > max_image_bytes:
        raise ValueError(
            f"图像文件大小超过上限 {max_image_bytes} 字节: {local_path}"
        )
    return raw


async def _encode_image_to_data_url(
    att: ImageAttachmentDTO,
    *,
    max_image_bytes: int,
    provider_id: str,
) -> str:
    """将单张 `ImageAttachmentDTO` 编码为 OpenAI 兼容的 Base64 `data:` URI。

    做什么：
        1. 若提供 `base64_data`：兼容剥离可选 `data:...;base64,` 前缀，严格校验 Base64 语法
           与解码后字节大小 `0 < size <= max_image_bytes`；
        2. 否则使用 `local_path`：经 `asyncio.to_thread` 读取本地图像字节并校验大小上限，
           编码为标准单行 Base64；
        3. 统一返回 `data:{att.mime_type};base64,{clean_b64}`。

    为什么这么做（M4-P2）：
        为 OpenAI 兼容 API 提供统一、可控内存上限且非阻塞事件循环的图像编码通道，
        任一路径/格式/大小错误均在发包前快速失败抛出 `LlmConfigError`。
    """
    if att.base64_data is not None and att.base64_data.strip():
        raw_b64 = att.base64_data.strip()
        raw_b64 = _DATA_URI_PREFIX_RE.sub("", raw_b64, count=1)
        compact_b64 = "".join(raw_b64.split())
        try:
            decoded = base64.b64decode(compact_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise LlmConfigError(
                f"图像附件 {att.image_id!r} 的 base64_data 格式非法: {exc}",
                provider_id=provider_id,
                details={"image_id": att.image_id},
            ) from exc
        if not decoded:
            raise LlmConfigError(
                f"图像附件 {att.image_id!r} 的 base64_data 解码结果为空",
                provider_id=provider_id,
                details={"image_id": att.image_id},
            )
        if len(decoded) > max_image_bytes:
            raise LlmConfigError(
                f"图像附件 {att.image_id!r} 解码后大小 {len(decoded)} 字节超过上限 {max_image_bytes} 字节",
                provider_id=provider_id,
                details={
                    "image_id": att.image_id,
                    "image_bytes": len(decoded),
                    "max_image_bytes": max_image_bytes,
                },
            )
        normalized_b64 = base64.b64encode(decoded).decode("ascii")
        return f"data:{att.mime_type};base64,{normalized_b64}"

    local_path = (att.local_path or "").strip()
    if not local_path:
        raise LlmConfigError(
            f"图像附件 {att.image_id!r} 缺少有效的 local_path 或 base64_data",
            provider_id=provider_id,
            details={"image_id": att.image_id},
        )

    try:
        raw_bytes = await asyncio.to_thread(_read_local_image_bytes, local_path, max_image_bytes)
    except (OSError, ValueError) as exc:
        raise LlmConfigError(
            f"图像附件 {att.image_id!r} 读取或校验失败: {exc}",
            provider_id=provider_id,
            details={"image_id": att.image_id, "local_path": local_path},
        ) from exc

    encoded_b64 = base64.b64encode(raw_bytes).decode("ascii")
    return f"data:{att.mime_type};base64,{encoded_b64}"


def _compile_openai_tools(tools: Sequence[ToolSpecDTO]) -> list[dict[str, Any]]:
    """将标准 `ToolSpecDTO` 列表编译为 OpenAI Chat Completions 原生 `tools` 参数格式。"""
    compiled: list[dict[str, Any]] = []
    for spec in tools:
        compiled.append(
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": dict(spec.parameters_json_schema),
                },
            }
        )
    return compiled


def _extract_status_error_text(exc: openai.APIStatusError) -> str:
    """从 `openai.APIStatusError` 提取用于能力判定的合并错误文本（消息 + 响应体）。"""
    parts: list[str] = [str(exc)]
    body = getattr(exc, "body", None)
    if body is not None:
        try:
            parts.append(json.dumps(body, ensure_ascii=False))
        except (TypeError, ValueError):
            parts.append(str(body))
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            resp_text = response.text
            if isinstance(resp_text, str) and resp_text:
                parts.append(resp_text)
        except Exception:
            pass
    return " ".join(parts)


def _extract_error_param_field(exc: openai.APIStatusError) -> str:
    """从 `openai.APIStatusError.body` 中提取结构化 `param` 定位字段（缺失时返回空串）。"""
    body = getattr(exc, "body", None)
    if isinstance(body, Mapping):
        err_obj = body.get("error")
        if isinstance(err_obj, Mapping):
            raw_param = err_obj.get("param")
            if isinstance(raw_param, str):
                return raw_param.strip()
        raw_top_param = body.get("param")
        if isinstance(raw_top_param, str):
            return raw_top_param.strip()
    return ""


def _extract_error_code_field(exc: openai.APIStatusError) -> str:
    """从 `openai.APIStatusError.body` 提取结构化 `code` 字段（小写去空白，缺失时返回空串）。"""
    body = getattr(exc, "body", None)
    if isinstance(body, Mapping):
        err_obj = body.get("error")
        if isinstance(err_obj, Mapping):
            raw_code = err_obj.get("code")
            if isinstance(raw_code, str):
                return raw_code.strip().lower()
        raw_top_code = body.get("code")
        if isinstance(raw_top_code, str):
            return raw_top_code.strip().lower()
    return ""


def _is_tools_unsupported_error(exc: openai.APIStatusError) -> bool:
    """精准判定 HTTP 400/422/501 异常是否明确表明端点不支持原生 `tools` / Function Calling。

    做什么：
        1. 校验状态码属于 `(400, 422, 501)`；
        2. 优先识别并排除结构化值校验错误码、嵌套工具定义路径（如 `tools[0].function.parameters`）、
           参数取值/枚举/Schema 校验错误（如 `Unsupported value: 'required' is not supported
           for parameter 'tool_choice'.`）以及请求组合/条件限制错误（如 `Tools are not allowed
           when response_format is set to json_schema`），绝不将其当作端点全局不支持原生工具；
        3. 排除仅指向 `stream_options` 的报错；
        4. 仅当错误文本明确声明端点/模型不支持工具调用，或明确拒绝顶层 `tools`/`tool_choice`/
           `functions`/`function_call` 参数本身时返回 `True`。

    为什么这么做（M4-P2 阶段 5 整改）：
        严格守住“`auto` 仅在端点明确拒绝顶层原生工具参数或声明不支持工具调用时，才切换到同一后端的
        JSON 信封并缓存能力”约定，防止参数值、Schema 校验或请求组合限制永久污染 `_supports_native_tools`。
    """
    status_code = getattr(exc, "status_code", None)
    if status_code not in (400, 422, 501):
        return False

    combined_text = _extract_status_error_text(exc)
    param_field = _extract_error_param_field(exc).lower()
    error_code = _extract_error_code_field(exc)

    if error_code in _VALUE_VALIDATION_ERROR_CODES:
        return False

    # 嵌套工具定义路径（如 tools[0].function.parameters）属于参数校验错误，绝非端点不支持工具
    if param_field and (
        param_field.startswith("tools[")
        or param_field.startswith("tools.")
        or param_field.startswith("functions[")
        or param_field.startswith("functions.")
    ):
        return False

    if _TOOL_VALIDATION_ERROR_RE.search(combined_text):
        return False

    # 请求组合/条件限制（如 tools 与 response_format=json_schema 互斥）属于单次请求约束，不得污染全局能力缓存
    if _TOOL_COMBINATION_RESTRICTION_RE.search(combined_text):
        return False

    lowered = combined_text.lower()
    if "stream_options" in lowered and not _TOOLS_KEYWORD_RE.search(combined_text):
        return False

    if _TOOLS_CAPABILITY_UNSUPPORTED_RE.search(combined_text):
        return True

    if _TOP_LEVEL_TOOL_PARAM_REJECTED_RE.search(combined_text):
        return True

    # 结构化 param 精确指向顶层工具参数，且消息明确表达参数本身未知/不被允许/未实现
    if param_field in _TOP_LEVEL_TOOL_PARAM_NAMES and re.search(
        r"(?:unknown\s+param(?:eter)?|unrecognized|unsupported\s+param(?:eter)?|"
        r"not\s+allowed|not\s+implemented|extra\s+inputs?\s+are\s+not\s+permitted)",
        combined_text,
        re.IGNORECASE,
    ):
        return True

    return False


def _format_image_caption_line(
    att: ImageAttachmentDTO,
    *,
    tool_call_id: str | None = None,
    tool_name: str | None = None,
) -> str:
    """构造单张图片附带在多模态文本块中的可读元数据行（含 ID、来源工具与说明）。"""
    meta_parts: list[str] = [f"image_id={att.image_id}"]
    if tool_call_id:
        meta_parts.append(f"tool_call_id={tool_call_id}")
    if tool_name:
        meta_parts.append(f"tool_name={tool_name}")
    if att.caption:
        meta_parts.append(f"caption={att.caption}")
    return "- " + " | ".join(meta_parts)


def _parse_and_validate_native_tool_calls(
    tool_slots: Sequence[_ToolCallSlot],
    allowed_tools: Mapping[str, ToolSpecDTO],
    finish_reason: str | None,
    *,
    provider_id: str,
    secret_values: tuple[str, ...],
) -> list[ToolCallDTO]:
    """校验按索引聚合的原生 SSE 工具调用槽位并构造标准化 `list[ToolCallDTO]`。

    做什么：
        1. 若 `finish_reason == "length"`，判定输出截断，立即抛出 `StructuredOutputError`；
        2. 按 `index` 升序逐槽校验：`tool_name` 必须在允许白名单内、`arguments` 必须是完整
           合法的 JSON 对象字典（仅在非截断且工具无必填项时允许空串兜底 `{}`）；
        3. 保证每条 `ToolCallDTO` 具备唯一非空 `call_id` 与规范化 `raw_arguments_json`。

    为什么这么做（M4-P2）：
        严守“截断的工具调用不得作为可执行结果返回”红线，将原生轨道输出归一为与信封轨道
        完全等价的 `list[ToolCallDTO]`。
    """
    sorted_slots = sorted(tool_slots, key=lambda item: item.index)
    raw_preview_items = [
        {
            "index": slot.index,
            "id": slot.call_id,
            "name": "".join(slot.name_parts),
            "arguments": "".join(slot.argument_parts),
        }
        for slot in sorted_slots
    ]
    raw_preview = json.dumps(raw_preview_items, ensure_ascii=False)

    if finish_reason == "length":
        raise StructuredOutputError(
            "原生工具调用因达到输出长度上限被截断（finish_reason='length'），禁止执行",
            raw_preview=raw_preview,
            validation_errors=[
                {
                    "type": "tool_call_truncated",
                    "loc": ["finish_reason"],
                    "msg": "finish_reason='length' 表示工具调用参数可能不完整",
                }
            ],
            provider_id=provider_id,
            secret_values=secret_values,
        )

    parsed_calls: list[ToolCallDTO] = []
    used_call_ids: set[str] = set()

    for pos, slot in enumerate(sorted_slots):
        tool_name = "".join(slot.name_parts).strip()
        if not tool_name or tool_name not in allowed_tools:
            raise StructuredOutputError(
                f"原生工具调用槽位 index={slot.index} 的工具名非法或不在允许清单内: {tool_name!r}",
                raw_preview=raw_preview,
                validation_errors=[
                    {
                        "type": "native_unknown_tool_name",
                        "loc": ["tool_calls", pos, "function", "name"],
                        "msg": f"不允许的工具名: {tool_name!r}",
                    }
                ],
                provider_id=provider_id,
                secret_values=secret_values,
            )

        spec = allowed_tools[tool_name]
        raw_args_text = "".join(slot.argument_parts).strip()
        if not raw_args_text:
            required_fields = spec.parameters_json_schema.get("required")
            if isinstance(required_fields, list) and len(required_fields) > 0:
                raise StructuredOutputError(
                    f"工具 {tool_name!r} 缺少必需参数（收到空参数串）",
                    raw_preview=raw_preview,
                    validation_errors=[
                        {
                            "type": "native_empty_tool_arguments",
                            "loc": ["tool_calls", pos, "function", "arguments"],
                            "msg": f"工具 {tool_name!r} 存在必填参数 {required_fields}，但收到空参数",
                        }
                    ],
                    provider_id=provider_id,
                    secret_values=secret_values,
                )
            parsed_args: dict[str, Any] = {}
            normalized_raw_args = "{}"
        else:
            try:
                loaded_args = json.loads(raw_args_text)
            except json.JSONDecodeError as exc:
                raise StructuredOutputError(
                    f"工具 {tool_name!r} 的参数 JSON 语法破损或被截断: {exc.msg}",
                    raw_preview=raw_preview,
                    validation_errors=[
                        {
                            "type": "native_tool_arguments_json_error",
                            "loc": ["tool_calls", pos, "function", "arguments"],
                            "msg": f"JSON 解析失败: {exc.msg}",
                        }
                    ],
                    provider_id=provider_id,
                    secret_values=secret_values,
                ) from exc

            if not isinstance(loaded_args, dict):
                raise StructuredOutputError(
                    f"工具 {tool_name!r} 的参数必须为 JSON 对象，收到 {type(loaded_args).__name__}",
                    raw_preview=raw_preview,
                    validation_errors=[
                        {
                            "type": "native_tool_arguments_not_object",
                            "loc": ["tool_calls", pos, "function", "arguments"],
                            "msg": f"参数必须为 JSON 对象，收到 {type(loaded_args).__name__}",
                        }
                    ],
                    provider_id=provider_id,
                    secret_values=secret_values,
                )
            parsed_args = loaded_args
            normalized_raw_args = json.dumps(parsed_args, ensure_ascii=False, separators=(",", ":"))

        candidate_id = slot.call_id.strip() or f"native_call_{pos + 1}"
        if candidate_id in used_call_ids:
            suffix = 2
            base_id = candidate_id
            while f"{base_id}_{suffix}" in used_call_ids:
                suffix += 1
            candidate_id = f"{base_id}_{suffix}"
        used_call_ids.add(candidate_id)

        parsed_calls.append(
            ToolCallDTO(
                call_id=candidate_id,
                tool_name=tool_name,
                arguments=parsed_args,
                raw_arguments_json=normalized_raw_args,
            )
        )

    return parsed_calls


def _build_broken_tool_slots_summary(tool_slots: Sequence[_ToolCallSlot]) -> str:
    """将破损工具调用槽位压缩为文本摘要，便于在修正重试轮作为上下文回传。"""
    sorted_slots = sorted(tool_slots, key=lambda item: item.index)
    lines: list[str] = []
    for slot in sorted_slots:
        name = "".join(slot.name_parts).strip() or "<missing_name>"
        args = "".join(slot.argument_parts).strip() or "<empty>"
        lines.append(f"- index={slot.index} name={name} arguments={args}")
    return "上一轮破损的工具调用片段：\n" + "\n".join(lines)


class OpenAICompatibleApiProvider(BaseLLMProvider):
    """通用 OpenAI 兼容 HTTP/SSE 异步后端驱动。

    做什么：
        基于 `openai.AsyncOpenAI` 与 `httpx.AsyncClient` 封装单 Profile 的流式生成、
        多模态 Base64 图像输入、原生 Function Call 与 JSON 信封双轨工具调度、
        结构化输出校验与同后端重试、端点探活及连接池生命周期管理。

    为什么这么做（M3-R03 / M3-R04 / M3-R05 / M3-R06 / D-03 / M4-P2）：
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
        self._supports_native_tools: bool = True

    @property
    def profile_id(self) -> str:
        """返回当前驱动绑定的 Profile 唯一标识。"""
        return self._profile.profile_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        """返回 OpenAI 兼容 API 驱动的能力声明 DTO（反映视觉与原生工具配置）。"""
        return ProviderCapabilities(
            provider_type="openai_api",
            supports_streaming=True,
            supports_thinking_stream=True,
            supports_conversation_resume=False,
            supports_skill_workspace=False,
            supports_mcp_passthrough=False,
            supports_vision=self._profile.supports_vision,
            supports_native_tools=self._profile.tool_mode != "json_envelope",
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

    def _validate_vision_and_count_images(self, request: LLMGenerateRequest[Any]) -> int:
        """统计请求包含的图像总数，并在当前 Profile 禁用视觉能力时快速失败。"""
        total_images = len(request.images)
        for msg in request.messages:
            total_images += len(msg.images)

        if total_images > 0 and not self._profile.supports_vision:
            raise LlmConfigError(
                f"Profile {self.profile_id!r} 配置为 supports_vision=False，无法处理 {total_images} 张图像附件，"
                "请切换支持多模态视觉的模型或关闭图像输入",
                provider_id=self.profile_id,
                details={"image_count": total_images, "supports_vision": False},
            )
        return total_images

    def _resolve_effective_tool_mode(
        self,
        request: LLMGenerateRequest[Any],
    ) -> tuple[Literal["none", "native_function_call", "json_envelope"], bool]:
        """解析本步生效的工具调度轨道与是否允许 `auto` 自动回退信封。

        返回：
            `(effective_mode, allow_auto_fallback)` 二元组。
        """
        if not request.tools:
            return "none", False

        configured = request.tool_mode_override or self._profile.tool_mode
        if configured == "json_envelope":
            return "json_envelope", False
        if configured == "native_function_call":
            return "native_function_call", False
        # configured == "auto"
        if not self._supports_native_tools:
            return "json_envelope", False
        return "native_function_call", True

    async def _build_multimodal_user_content(
        self,
        text: str,
        image_entries: Sequence[tuple[ImageAttachmentDTO, str | None, str | None]],
    ) -> list[dict[str, Any]]:
        """将正文文本与一组带可选工具来源信息的图片编码为 OpenAI 多模态 `content` 数组。"""
        caption_lines = [
            _format_image_caption_line(att, tool_call_id=tc_id, tool_name=t_name)
            for att, tc_id, t_name in image_entries
        ]
        parts: list[str] = []
        if text.strip():
            parts.append(text)
        parts.append("附带图像清单：\n" + "\n".join(caption_lines))
        combined_text = "\n\n".join(parts)

        content_blocks: list[dict[str, Any]] = [{"type": "text", "text": combined_text}]
        for att, _tc_id, _t_name in image_entries:
            data_url = await _encode_image_to_data_url(
                att,
                max_image_bytes=self._profile.max_image_bytes,
                provider_id=self.profile_id,
            )
            content_blocks.append(
                {
                    "type": "image_url",
                    "image_url": {"url": data_url},
                }
            )
        return content_blocks

    async def _append_top_level_images(
        self,
        encoded_messages: list[dict[str, Any]],
        top_images: Sequence[ImageAttachmentDTO],
    ) -> None:
        """将请求顶层附加的 `request.images` 合并至末条 `user` 消息或追加一条多模态 `user` 消息。"""
        if not top_images:
            return

        image_entries = [(att, None, None) for att in top_images]
        if encoded_messages and encoded_messages[-1].get("role") == "user":
            existing_content = encoded_messages[-1].get("content")
            if isinstance(existing_content, str):
                encoded_messages[-1]["content"] = await self._build_multimodal_user_content(
                    existing_content,
                    image_entries,
                )
                return
            if isinstance(existing_content, list):
                extra_blocks = await self._build_multimodal_user_content("", image_entries)
                existing_content.extend(extra_blocks)
                return

        encoded_messages.append(
            {
                "role": "user",
                "content": await self._build_multimodal_user_content(
                    "以下是当前步骤附加的视觉图像附件：",
                    image_entries,
                ),
            }
        )

    async def _build_native_messages(
        self,
        request: LLMGenerateRequest[Any],
    ) -> tuple[list[dict[str, Any]], int]:
        """构造原生 Chat Completions 轨道的 `messages` 列表与实际发送图片计数。

        做什么：
            1. 合并 `system_prompt` 与可选终态 JSON Schema 说明；
            2. 当 `request.messages` 为空时保持旧单轮逻辑（含可选顶层 `request.images`）；
            3. 当 `request.messages` 非空时以多轮历史为准：
               - `assistant.tool_calls` 完整保留 `call_id`、`tool_name` 与紧凑 JSON 参数；
               - 同批连续 `tool` 消息先逐 ID 输出纯文本 `tool` 回执，随后若本批含未折叠图片，
                 统一追加一条携带 `image_id`、来源 `tool_call_id` 与说明的多模态 `user` 消息；
               - 已折叠图片仅保留纯文本摘要与工具配对，不插入多余图片消息。
        """
        system_content = request.system_prompt or ""
        if request.response_model is not None:
            schema_text = compact_json_schema(request.response_model)
            if request.tools:
                schema_instruction = (
                    "如需获取额外信息请先调用允许的工具；当你准备交付最终结论时，"
                    "请严格按照以下 JSON Schema 仅输出一个合法的 JSON 对象，不要包含多余文本：\n"
                    f"{schema_text}"
                )
            else:
                schema_instruction = (
                    "请严格按照以下 JSON Schema 仅输出一个合法的 JSON 对象，不要包含多余文本：\n"
                    f"{schema_text}"
                )
            system_content = (
                f"{system_content}\n\n{schema_instruction}"
                if system_content.strip()
                else schema_instruction
            )

        encoded: list[dict[str, Any]] = []
        if system_content.strip():
            encoded.append({"role": "system", "content": system_content})

        image_count = 0

        if not request.messages:
            if request.images:
                image_entries = [(att, None, None) for att in request.images]
                content_blocks = await self._build_multimodal_user_content(
                    request.prompt,
                    image_entries,
                )
                encoded.append({"role": "user", "content": content_blocks})
                image_count += len(request.images)
            else:
                encoded.append({"role": "user", "content": request.prompt})
            return encoded, image_count

        msg_list = request.messages
        idx = 0
        total_len = len(msg_list)

        while idx < total_len:
            msg = msg_list[idx]

            if msg.role == "system":
                encoded.append({"role": "system", "content": msg.content})
                idx += 1
                continue

            if msg.role == "user":
                if msg.images:
                    image_entries = [(att, None, None) for att in msg.images]
                    content_blocks = await self._build_multimodal_user_content(
                        msg.content,
                        image_entries,
                    )
                    encoded.append({"role": "user", "content": content_blocks})
                    image_count += len(msg.images)
                else:
                    encoded.append({"role": "user", "content": msg.content})
                idx += 1
                continue

            if msg.role == "assistant":
                assistant_payload: dict[str, Any] = {
                    "role": "assistant",
                    "content": msg.content if msg.content else None,
                }
                if msg.tool_calls:
                    assistant_payload["tool_calls"] = [
                        {
                            "id": tc.call_id,
                            "type": "function",
                            "function": {
                                "name": tc.tool_name,
                                "arguments": json.dumps(
                                    tc.arguments,
                                    ensure_ascii=False,
                                    separators=(",", ":"),
                                ),
                            },
                        }
                        for tc in msg.tool_calls
                    ]
                else:
                    assistant_payload["content"] = msg.content
                encoded.append(assistant_payload)
                idx += 1
                continue

            # msg.role == "tool"：聚合连续的同批 tool 回执，先配平全部纯文本回执，再发一条多模态 user 消息
            batch_images: list[tuple[ImageAttachmentDTO, str | None, str | None]] = []
            while idx < total_len and msg_list[idx].role == "tool":
                tmsg = msg_list[idx]
                encoded.append(
                    {
                        "role": "tool",
                        "tool_call_id": tmsg.tool_call_id,
                        "content": tmsg.content,
                    }
                )
                for att in tmsg.images:
                    batch_images.append((att, tmsg.tool_call_id, tmsg.tool_name))
                idx += 1

            if batch_images:
                user_blocks = await self._build_multimodal_user_content(
                    "以下是上述工具调用返回的未折叠视觉图像附件，请结合对应 tool_call_id 与 image_id 审视：",
                    batch_images,
                )
                encoded.append({"role": "user", "content": user_blocks})
                image_count += len(batch_images)

        if request.images:
            await self._append_top_level_images(encoded, request.images)
            image_count += len(request.images)

        return encoded, image_count

    async def _build_envelope_messages(
        self,
        request: LLMGenerateRequest[Any],
    ) -> tuple[list[dict[str, Any]], int]:
        """构造 JSON 信封轨道的 `messages` 列表与实际发送图片计数。

        做什么：
            1. 在 `system` 消息中注入 `build_envelope_instruction_block(...)`；
            2. 收集历史消息与顶层附件中的所有未折叠图像并建立 `image_ref_map`；
            3. 使用 `serialize_messages_for_envelope_prompt(...)` 序列化完整多轮历史
               （含 `tool_call_id` 配对与已折叠图片摘要），避免向不支持 `tools` 的端点发送
               `role="tool"`；同时将未折叠图片作为 Base64 `image_url` 附在 `user` 消息中。
        """
        envelope_block = build_envelope_instruction_block(
            request.tools,
            request.response_model,
        )
        system_content = (
            f"{request.system_prompt}\n\n{envelope_block}"
            if (request.system_prompt or "").strip()
            else envelope_block
        )

        image_entries: list[tuple[ImageAttachmentDTO, str | None, str | None]] = []
        image_ref_map: dict[str, str] = {}

        for msg in request.messages:
            for att in msg.images:
                image_ref_map[att.image_id] = f"[attached_image:{att.image_id}]"
                image_entries.append((att, msg.tool_call_id, msg.tool_name))

        for att in request.images:
            image_ref_map[att.image_id] = f"[attached_image:{att.image_id}]"
            image_entries.append((att, None, None))

        if request.messages:
            user_text = serialize_messages_for_envelope_prompt(
                request.messages,
                image_ref_map=image_ref_map,
            )
        else:
            user_text = request.prompt

        encoded: list[dict[str, Any]] = [{"role": "system", "content": system_content}]
        if image_entries:
            content_blocks = await self._build_multimodal_user_content(
                user_text,
                image_entries,
            )
            encoded.append({"role": "user", "content": content_blocks})
        else:
            encoded.append({"role": "user", "content": user_text})

        return encoded, len(image_entries)

    def _build_request_kwargs(
        self,
        *,
        messages: list[dict[str, Any]],
        request: LLMGenerateRequest[Any],
        include_stream_options: bool,
        tools_payload: list[dict[str, Any]] | None = None,
        envelope_schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """按 Profile 配置、工具轨道与当前请求组装 `chat.completions.create` 关键字参数。"""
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
        if tools_payload:
            kwargs["tools"] = tools_payload

        if envelope_schema is not None:
            if self._profile.json_mode == "json_object":
                kwargs["response_format"] = {"type": "json_object"}
            elif self._profile.json_mode == "json_schema":
                kwargs["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "StepDecisionEnvelope",
                        "schema": envelope_schema,
                        "strict": False,
                    },
                }
        elif request.response_model is not None:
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
        messages: list[dict[str, Any]],
        request: LLMGenerateRequest[Any],
        timeout_sec: float,
        secret_values: tuple[str, ...],
        on_stream_event: StreamEventCallback | None,
        seq_counter: list[int],
        tools_payload: list[dict[str, Any]] | None = None,
        envelope_schema: dict[str, Any] | None = None,
        allow_auto_tool_fallback: bool = False,
    ) -> _StreamRoundResult:
        """执行单轮 SSE 流式请求并实时拆分思考、正文与原生工具调用分片。

        做什么：
            1. 在 `asyncio.timeout(timeout_sec)` 保护下发起流式补全；
            2. 若端点明确拒绝原生 `tools` 且处于 `auto` 模式，缓存 `_supports_native_tools=False`
               并抛出 `_NativeToolsUnsupportedSignal` 触发同后端信封切换；
            3. 若开启 `stream_options` 遭遇普通 400/422，按 `D-03` 置 `_supports_stream_options=False`
               并立即去掉 `stream_options` 同后端重试 1 次（重试若仍命中拒绝 `tools` 同样触发 `auto` 回退）；
            4. 逐 chunk 累积 `thinking_log`、`text`、按 `index` 聚合 `delta.tool_calls`、
               捕获 `finish_reason` 与最终 `TokenUsageDTO`；
            5. 发生 `asyncio.CancelledError` 时通过 `async with stream:` 关闭底层 HTTP 流并原样透传。
        """
        text_parts: list[str] = []
        thinking_parts: list[str] = []
        usage_dto = TokenUsageDTO()
        tool_slots_by_index: dict[int, _ToolCallSlot] = {}
        last_finish_reason: str | None = None

        try:
            async with asyncio.timeout(timeout_sec):
                include_stream_options = self._supports_stream_options
                kwargs = self._build_request_kwargs(
                    messages=messages,
                    request=request,
                    include_stream_options=include_stream_options,
                    tools_payload=tools_payload,
                    envelope_schema=envelope_schema,
                )
                try:
                    stream = await client.chat.completions.create(
                        **kwargs,
                        timeout=timeout_sec,
                    )
                except openai.APIStatusError as status_exc:
                    if tools_payload and _is_tools_unsupported_error(status_exc):
                        if allow_auto_tool_fallback:
                            self._supports_native_tools = False
                            _LOGGER.info(
                                "OpenAICompatibleApiProvider(%s) 端点明确不支持原生 tools (HTTP %s)，已缓存并在同后端切换 JSON 信封轨道",
                                self.profile_id,
                                status_exc.status_code,
                            )
                            raise _NativeToolsUnsupportedSignal() from status_exc
                        raise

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
                            tools_payload=tools_payload,
                            envelope_schema=envelope_schema,
                        )
                        try:
                            stream = await client.chat.completions.create(
                                **fallback_kwargs,
                                timeout=timeout_sec,
                            )
                        except openai.APIStatusError as retry_exc:
                            if (
                                tools_payload
                                and allow_auto_tool_fallback
                                and _is_tools_unsupported_error(retry_exc)
                            ):
                                self._supports_native_tools = False
                                _LOGGER.info(
                                    "OpenAICompatibleApiProvider(%s) 去掉 stream_options 后仍不支持原生 tools (HTTP %s)，切换 JSON 信封轨道",
                                    self.profile_id,
                                    retry_exc.status_code,
                                )
                                raise _NativeToolsUnsupportedSignal() from retry_exc
                            raise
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
                        choice0 = choices[0]
                        finish_reason = getattr(choice0, "finish_reason", None)
                        if isinstance(finish_reason, str) and finish_reason:
                            last_finish_reason = finish_reason

                        delta = getattr(choice0, "delta", None)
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

                        for tc_delta in _extract_tool_call_deltas(delta):
                            raw_idx = (
                                tc_delta.get("index")
                                if isinstance(tc_delta, Mapping)
                                else getattr(tc_delta, "index", None)
                            )
                            slot_idx = int(raw_idx) if isinstance(raw_idx, int) else 0
                            slot = tool_slots_by_index.get(slot_idx)
                            if slot is None:
                                slot = _ToolCallSlot(index=slot_idx)
                                tool_slots_by_index[slot_idx] = slot

                            tc_id = (
                                tc_delta.get("id")
                                if isinstance(tc_delta, Mapping)
                                else getattr(tc_delta, "id", None)
                            )
                            if isinstance(tc_id, str) and tc_id:
                                slot.call_id = tc_id

                            func_obj = (
                                tc_delta.get("function")
                                if isinstance(tc_delta, Mapping)
                                else getattr(tc_delta, "function", None)
                            )
                            if func_obj is not None:
                                fn_name = (
                                    func_obj.get("name")
                                    if isinstance(func_obj, Mapping)
                                    else getattr(func_obj, "name", None)
                                )
                                if isinstance(fn_name, str) and fn_name:
                                    slot.name_parts.append(fn_name)

                                fn_args = (
                                    func_obj.get("arguments")
                                    if isinstance(func_obj, Mapping)
                                    else getattr(func_obj, "arguments", None)
                                )
                                if isinstance(fn_args, str) and fn_args:
                                    slot.argument_parts.append(fn_args)
        except (_NativeToolsUnsupportedSignal, Civ5LlmError):
            raise
        except Exception as exc:
            raise self._map_openai_error(exc, secret_values=secret_values) from exc

        ordered_slots = [tool_slots_by_index[k] for k in sorted(tool_slots_by_index)]
        return _StreamRoundResult(
            text="".join(text_parts),
            thinking="".join(thinking_parts),
            usage=usage_dto,
            tool_slots=ordered_slots,
            finish_reason=last_finish_reason,
        )

    async def _validate_final_text_with_retries(
        self,
        *,
        client: AsyncOpenAI,
        messages: list[dict[str, Any]],
        request: LLMGenerateRequest[TModel],
        timeout_sec: float,
        secret_values: tuple[str, ...],
        on_stream_event: StreamEventCallback | None,
        seq_counter: list[int],
        initial_text: str,
        total_usage: TokenUsageDTO,
        thinking_segments: list[str],
        used_schema_fallback: bool,
        tools_payload: list[dict[str, Any]] | None = None,
    ) -> tuple[str, TModel | None, dict[str, Any] | None, TokenUsageDTO, bool]:
        """对非工具终稿输出按 `request.response_model` 执行强校验与同后端修正重试。"""
        if request.response_model is None:
            return initial_text, None, None, total_usage, used_schema_fallback

        last_text = initial_text
        max_retries = self._profile.max_schema_retries
        parsed_model: TModel | None = None
        structured_data: dict[str, Any] | None = None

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
                round_res = await self._stream_once(
                    client=client,
                    messages=messages,
                    request=request,
                    timeout_sec=timeout_sec,
                    secret_values=secret_values,
                    on_stream_event=on_stream_event,
                    seq_counter=seq_counter,
                    tools_payload=tools_payload,
                )
                last_text = round_res.text
                total_usage = _add_usage(total_usage, round_res.usage)
                if round_res.thinking:
                    thinking_segments.append(round_res.thinking)

        return last_text, parsed_model, structured_data, total_usage, used_schema_fallback

    async def _run_envelope_tool_step(
        self,
        *,
        client: AsyncOpenAI,
        request: LLMGenerateRequest[TModel],
        timeout_sec: float,
        secret_values: tuple[str, ...],
        on_stream_event: StreamEventCallback | None,
        seq_counter: list[int],
        total_usage: TokenUsageDTO,
        thinking_segments: list[str],
        used_schema_fallback: bool,
    ) -> tuple[
        str,
        StopReasonEnum,
        list[ToolCallDTO],
        TModel | None,
        dict[str, Any] | None,
        TokenUsageDTO,
        bool,
        int,
    ]:
        """执行 JSON 信封轨道单步生成、反解校验与同后端修正重试。"""
        messages, image_count_sent = await self._build_envelope_messages(request)
        envelope_schema = build_step_envelope_schema(
            request.tools,
            request.response_model,
        )
        max_retries = self._profile.max_schema_retries

        round_res = await self._stream_once(
            client=client,
            messages=messages,
            request=request,
            timeout_sec=timeout_sec,
            secret_values=secret_values,
            on_stream_event=on_stream_event,
            seq_counter=seq_counter,
            envelope_schema=envelope_schema,
        )
        last_text = round_res.text
        total_usage = _add_usage(total_usage, round_res.usage)
        if round_res.thinking:
            thinking_segments.append(round_res.thinking)

        for attempt in range(max_retries + 1):
            try:
                if round_res.finish_reason == "length":
                    raise StructuredOutputError(
                        "信封输出因达到长度上限被截断（finish_reason='length'），禁止执行",
                        raw_preview=last_text,
                        validation_errors=[
                            {
                                "type": "envelope_truncated",
                                "loc": ["finish_reason"],
                                "msg": "finish_reason='length' 表示信封输出可能不完整",
                            }
                        ],
                        provider_id=self.profile_id,
                        secret_values=secret_values,
                    )
                stop_reason, tool_calls, parsed_model, structured_data = (
                    unpack_envelope_to_response_parts(
                        last_text,
                        request.tools,
                        request.response_model,
                        provider_id=self.profile_id,
                    )
                )
                return (
                    last_text,
                    stop_reason,
                    tool_calls,
                    parsed_model,
                    structured_data,
                    total_usage,
                    used_schema_fallback,
                    image_count_sent,
                )
            except StructuredOutputError as env_exc:
                if attempt >= max_retries:
                    raise StructuredOutputError(
                        env_exc.message,
                        raw_preview=last_text,
                        validation_errors=env_exc.validation_errors,
                        provider_id=self.profile_id,
                        details={
                            "attempts": attempt + 1,
                            "tool_mode": "json_envelope",
                        },
                        secret_values=secret_values,
                    ) from env_exc

                used_schema_fallback = True
                errors_summary = _format_validation_errors_summary(
                    env_exc,
                    secret_values=secret_values,
                )
                messages.append({"role": "assistant", "content": last_text})
                messages.append(
                    {
                        "role": "user",
                        "content": _ENVELOPE_REPAIR_HINT.format(
                            errors_summary=errors_summary
                        ),
                    }
                )
                round_res = await self._stream_once(
                    client=client,
                    messages=messages,
                    request=request,
                    timeout_sec=timeout_sec,
                    secret_values=secret_values,
                    on_stream_event=on_stream_event,
                    seq_counter=seq_counter,
                    envelope_schema=envelope_schema,
                )
                last_text = round_res.text
                total_usage = _add_usage(total_usage, round_res.usage)
                if round_res.thinking:
                    thinking_segments.append(round_res.thinking)

        raise StructuredOutputError(
            "信封轨道修正重试耗尽",
            raw_preview=last_text,
            provider_id=self.profile_id,
            secret_values=secret_values,
        )

    async def _run_native_tool_step(
        self,
        *,
        client: AsyncOpenAI,
        request: LLMGenerateRequest[TModel],
        timeout_sec: float,
        secret_values: tuple[str, ...],
        on_stream_event: StreamEventCallback | None,
        seq_counter: list[int],
        total_usage: TokenUsageDTO,
        thinking_segments: list[str],
        allow_auto_fallback: bool,
    ) -> tuple[
        str,
        StopReasonEnum,
        list[ToolCallDTO],
        TModel | None,
        dict[str, Any] | None,
        TokenUsageDTO,
        bool,
        int,
    ]:
        """执行原生 Function Call 轨道单步生成，支持破损工具调用至多 1 次修正与终稿校验。"""
        messages, image_count_sent = await self._build_native_messages(request)
        tools_payload = _compile_openai_tools(request.tools)
        allowed_tool_map = {spec.name: spec for spec in request.tools}
        max_tool_repair = min(1, self._profile.max_schema_retries)
        used_schema_fallback = False

        round_res = await self._stream_once(
            client=client,
            messages=messages,
            request=request,
            timeout_sec=timeout_sec,
            secret_values=secret_values,
            on_stream_event=on_stream_event,
            seq_counter=seq_counter,
            tools_payload=tools_payload,
            allow_auto_tool_fallback=allow_auto_fallback,
        )
        total_usage = _add_usage(total_usage, round_res.usage)
        if round_res.thinking:
            thinking_segments.append(round_res.thinking)

        tool_repair_attempts = 0
        while round_res.tool_slots:
            try:
                tool_calls = _parse_and_validate_native_tool_calls(
                    round_res.tool_slots,
                    allowed_tool_map,
                    round_res.finish_reason,
                    provider_id=self.profile_id,
                    secret_values=secret_values,
                )
                return (
                    round_res.text,
                    "TOOL_CALLS",
                    tool_calls,
                    None,
                    None,
                    total_usage,
                    used_schema_fallback,
                    image_count_sent,
                )
            except StructuredOutputError as tool_exc:
                if tool_repair_attempts >= max_tool_repair:
                    raise StructuredOutputError(
                        tool_exc.message,
                        raw_preview=tool_exc.raw_preview,
                        validation_errors=tool_exc.validation_errors,
                        provider_id=self.profile_id,
                        details={
                            "attempts": tool_repair_attempts + 1,
                            "tool_mode": "native_function_call",
                        },
                        secret_values=secret_values,
                    ) from tool_exc

                tool_repair_attempts += 1
                used_schema_fallback = True
                errors_summary = _format_validation_errors_summary(
                    tool_exc,
                    secret_values=secret_values,
                )
                messages.append(
                    {
                        "role": "assistant",
                        "content": _build_broken_tool_slots_summary(round_res.tool_slots),
                    }
                )
                messages.append(
                    {
                        "role": "user",
                        "content": _NATIVE_TOOL_REPAIR_HINT.format(
                            errors_summary=errors_summary
                        ),
                    }
                )
                round_res = await self._stream_once(
                    client=client,
                    messages=messages,
                    request=request,
                    timeout_sec=timeout_sec,
                    secret_values=secret_values,
                    on_stream_event=on_stream_event,
                    seq_counter=seq_counter,
                    tools_payload=tools_payload,
                    allow_auto_tool_fallback=False,
                )
                total_usage = _add_usage(total_usage, round_res.usage)
                if round_res.thinking:
                    thinking_segments.append(round_res.thinking)

        # 模型未发起工具调用 -> 视作终稿轮次并按 response_model 强校验
        (
            last_text,
            parsed_model,
            structured_data,
            total_usage,
            used_schema_fallback,
        ) = await self._validate_final_text_with_retries(
            client=client,
            messages=messages,
            request=request,
            timeout_sec=timeout_sec,
            secret_values=secret_values,
            on_stream_event=on_stream_event,
            seq_counter=seq_counter,
            initial_text=round_res.text,
            total_usage=total_usage,
            thinking_segments=thinking_segments,
            used_schema_fallback=used_schema_fallback,
            tools_payload=tools_payload,
        )
        return (
            last_text,
            "END_TURN",
            [],
            parsed_model,
            structured_data,
            total_usage,
            used_schema_fallback,
            image_count_sent,
        )

    async def generate(
        self,
        request: LLMGenerateRequest[TModel],
        on_stream_event: StreamEventCallback | None = None,
    ) -> LLMResponse[TModel]:
        """执行异步 OpenAI 兼容 API 单步生成，支持多模态输入与双轨工具协议。

        参数：
            request: 标准化网关生成请求（含可选多轮 `messages`、`images`、`tools` 与 `tool_mode_override`）。
            on_stream_event: 可选异步流式事件回调。

        返回：
            包含正文、思考日志、可选 `tool_calls` / `parsed_model` 与完整 `meta` 的 `LLMResponse[TModel]`。
        """
        t0 = time.perf_counter()
        api_key, secret_values = self._resolve_api_key()
        self._validate_vision_and_count_images(request)

        timeout_sec = (
            request.timeout_sec
            if request.timeout_sec is not None
            else self._profile.timeout_sec
        )
        effective_model = request.model_override or self._profile.model
        backend_used = f"{self.profile_id}:{effective_model}"

        client = self._ensure_client(api_key, timeout_sec)
        seq_counter: list[int] = [0]
        total_usage = TokenUsageDTO()
        thinking_segments: list[str] = []

        effective_mode, allow_auto_fallback = self._resolve_effective_tool_mode(request)
        tool_mode_used: Literal["none", "native_function_call", "json_envelope"] = effective_mode
        stop_reason: StopReasonEnum = "END_TURN"
        tool_calls: list[ToolCallDTO] = []
        parsed_model: TModel | None = None
        structured_data: dict[str, Any] | None = None
        used_schema_fallback = False
        image_count_sent = 0
        last_text = ""

        if effective_mode == "none":
            messages, image_count_sent = await self._build_native_messages(request)
            round_res = await self._stream_once(
                client=client,
                messages=messages,
                request=request,
                timeout_sec=timeout_sec,
                secret_values=secret_values,
                on_stream_event=on_stream_event,
                seq_counter=seq_counter,
            )
            total_usage = _add_usage(total_usage, round_res.usage)
            if round_res.thinking:
                thinking_segments.append(round_res.thinking)
            (
                last_text,
                parsed_model,
                structured_data,
                total_usage,
                used_schema_fallback,
            ) = await self._validate_final_text_with_retries(
                client=client,
                messages=messages,
                request=request,
                timeout_sec=timeout_sec,
                secret_values=secret_values,
                on_stream_event=on_stream_event,
                seq_counter=seq_counter,
                initial_text=round_res.text,
                total_usage=total_usage,
                thinking_segments=thinking_segments,
                used_schema_fallback=False,
            )
        elif effective_mode == "native_function_call":
            try:
                (
                    last_text,
                    stop_reason,
                    tool_calls,
                    parsed_model,
                    structured_data,
                    total_usage,
                    used_schema_fallback,
                    image_count_sent,
                ) = await self._run_native_tool_step(
                    client=client,
                    request=request,
                    timeout_sec=timeout_sec,
                    secret_values=secret_values,
                    on_stream_event=on_stream_event,
                    seq_counter=seq_counter,
                    total_usage=total_usage,
                    thinking_segments=thinking_segments,
                    allow_auto_fallback=allow_auto_fallback,
                )
            except _NativeToolsUnsupportedSignal:
                tool_mode_used = "json_envelope"
                (
                    last_text,
                    stop_reason,
                    tool_calls,
                    parsed_model,
                    structured_data,
                    total_usage,
                    used_schema_fallback,
                    image_count_sent,
                ) = await self._run_envelope_tool_step(
                    client=client,
                    request=request,
                    timeout_sec=timeout_sec,
                    secret_values=secret_values,
                    on_stream_event=on_stream_event,
                    seq_counter=seq_counter,
                    total_usage=total_usage,
                    thinking_segments=thinking_segments,
                    used_schema_fallback=False,
                )
        else:
            (
                last_text,
                stop_reason,
                tool_calls,
                parsed_model,
                structured_data,
                total_usage,
                used_schema_fallback,
                image_count_sent,
            ) = await self._run_envelope_tool_step(
                client=client,
                request=request,
                timeout_sec=timeout_sec,
                secret_values=secret_values,
                on_stream_event=on_stream_event,
                seq_counter=seq_counter,
                total_usage=total_usage,
                thinking_segments=thinking_segments,
                used_schema_fallback=False,
            )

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
            tool_mode_used=tool_mode_used,
            image_count_sent=image_count_sent,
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
            tool_calls=tool_calls,
            stop_reason=stop_reason,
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
    "DEFAULT_MAX_IMAGE_BYTES",
    "OpenAICompatibleApiProvider",
]

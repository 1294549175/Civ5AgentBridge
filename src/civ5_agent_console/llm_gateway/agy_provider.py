"""Civ5 多模型统一网关 Antigravity CLI 异步子进程驱动（`civ5_agent_console.llm_gateway.agy_provider`）。

模块职责：
    实现 `BaseLLMProvider` 的官方 Antigravity CLI（`agy`）异步子进程驱动 `AgyCliProvider`，包括：
    1. 按认知任务隔离的稳定工作区与步级附件物化：通过 `PromptWorkspaceBuilder` 在独立 `cwd`
       下物化 `SKILL.md` / `GEMINI.md` 或内联前缀，并将单步图像附件落盘至步级子目录并在结束或
       取消时精准清理；
    2. 全量统一 `stdin` NDJSON 输入通道（零长度阈值）：固定采用
       `--input-format stream-json --output-format stream-json --print=`，经子进程 `stdin`
       写入单条 `event:"user"` NDJSON 并关闭发送 EOF，原始 `argv` 绝不含提示词正文；
    3. 正交 M4 强制隔离门禁与并发共享合并探针：以「动态 CLI 指纹 + 隔离配置」为缓存键，
       通过 `--help` 与实际 `--settings` 隔离配置 + 合成随机标记的轻量 NDJSON 往返探针实现
       Fail-Closed 门禁，支持独立取消边界、独立探针超时、`aclose()` 回收与临时故障退避复验；
    4. M4 增量续聊、工具配对消歧、JSON 信封双轨解码与 `--json-schema` 全量重编兜底：
       等待探针、首轮调用与兜底重试共享单一总截止时间预算，兜底重试沿用首调协议并在增量
       触发兜底时从裁剪后的完整本地历史全量重编提示词。

依赖边界与关联红线（M3-R01 / M3-R02 / M3-R03 / M3-R04 / M3-R05 / M3-R06 / D-02 / M4-P2）：
    - 仅允许依赖 Python 标准库、`pydantic`、`civ5_agent_console.schemas.llm` 及同包
      `.base`、`.config`、`.errors`、`.json_utils`、`.prompt_workspace`、`.tool_envelope`；
    - 严禁导入 `openai`、`httpx`、`civ5_agent_console.mcp_server.*`、`civ5_agent_console.orchestrator.*`、
      `tests.*`；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`，代码字面量严禁出现自定义智能体参数；
    - 失败时严格快速抛出分层 `Civ5LlmError` 子类（脱敏），绝不静默降级至其他后端或 `"mock"`。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from civ5_agent_console.schemas.llm import (
    EffortLevel,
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
from .config import AgyProfileConfig, LlmGatewayConfig, resolve_default_workspace_root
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
from .prompt_workspace import PreparedWorkspace, PromptWorkspaceBuilder, StagedAttachments
from .tool_envelope import (
    build_envelope_instruction_block,
    build_step_envelope_schema,
    serialize_messages_for_envelope_prompt,
    unpack_envelope_to_response_parts,
)

_LOGGER = logging.getLogger(__name__)

_SUBPROCESS_TERMINATE_GRACE_SEC: float = 2.0
"""超时或取消回收子进程时，发送 `terminate()` 后的宽限等待秒数。"""

_DEFAULT_PROBE_TIMEOUT_SEC: float = 45.0
"""M4 合并能力/隔离探针的独立后台超时上限（秒，容纳真机受控拒绝往返）。"""

_PROBE_DENY_CHECK_FILENAME: str = "probe_deny_check.txt"
"""合并探针在独立临时目录中用于触发 `--settings` 拒绝规则校验的合成文件名。"""

_SUCCESS_RESULT_STATUSES: frozenset[str] = frozenset({"success", "ok", "completed"})
"""NDJSON `result.status` 允许视为成功终态的规范化值集合（小写）。"""

_DEFAULT_PROBE_BACKOFF_BASE_SEC: float = 2.0
"""探针遇到鉴权/限流/临时故障时的基础退避秒数。"""

_DEFAULT_PROBE_BACKOFF_MAX_SEC: float = 30.0
"""探针临时故障指数退避的最大等待秒数。"""

_REQUIRED_HELP_FLAGS: tuple[str, ...] = (
    "--input-format",
    "--output-format",
    "--print",
    "--settings",
    "--conversation",
)
"""M4 强制隔离门禁 `--help` 动态探测必须具备的 CLI 参数集合（严禁锁定版本号）。"""

_AUTH_ERROR_PHRASES: tuple[str, ...] = (
    "unauthorized",
    "not logged in",
    "authentication",
    "login required",
    "invalid token",
    "access denied",
    "forbidden",
    "unauthenticated",
)
"""用于从可信诊断文本中识别鉴权或登录态失效的语义短语集合（小写匹配）。"""

_AUTH_STATUS_CODE_RE: re.Pattern[str] = re.compile(
    r"(?:\b(?:http(?:/\d(?:\.\d)?)?|status(?:\s+code)?|error(?:\s+code)?|code)\s*[:=]?\s*(?:401|403)\b|"
    r"\b(?:401|403)\s+(?:unauthorized|forbidden|access\s+denied)\b)",
    re.IGNORECASE,
)
"""仅匹配带明确 HTTP/状态码/错误语义边界的 401/403，避免正文或随机标记中的数字触发误判。"""

_TRANSIENT_ERROR_PHRASES: tuple[str, ...] = (
    "rate limit",
    "too many requests",
    "quota exceeded",
    "bad gateway",
    "service unavailable",
    "temporarily unavailable",
    "gateway timeout",
    "overloaded",
    "connection reset",
    "connection refused",
    "timed out",
    "timeout",
    "temporary failure",
)
"""用于识别限流、超时或临时服务故障的语义短语集合（优先于协议失效归类，支持退避复验）。"""

_TRANSIENT_STATUS_CODE_RE: re.Pattern[str] = re.compile(
    r"(?:\b(?:http(?:/\d(?:\.\d)?)?|status(?:\s+code)?|error(?:\s+code)?|code)\s*[:=]?\s*(?:429|502|503|504)\b|"
    r"\b(?:429|502|503|504)\s+(?:too\s+many\s+requests|rate\s+limit|bad\s+gateway|service\s+unavailable|gateway\s+timeout)\b)",
    re.IGNORECASE,
)
"""仅匹配带明确 HTTP/状态码/错误语义边界的 429/502/503/504，避免成功正文或随机标记误判。"""

_EMPTY_PROMPT_MARKERS: tuple[str, ...] = (
    "empty prompt",
    "prompt is empty",
    "prompt cannot be empty",
)
"""用于识别 CLI 未正确消费 `stdin` 提示词的协议失效标记。"""


@dataclass(frozen=True, slots=True)
class _ProbeDenyExpectation:
    """合并探针预期观测到的策略拒绝事件约束。

    做什么：
        将 `step_update` 拒绝证据严格绑定到本轮探针期望的工具名、工作目录与合成目标文件，
        防止无关读取/写入其他文件的拒绝事件绕过隔离门禁。
    """

    expected_tool_name: str
    expected_target_path: Path
    probe_cwd: Path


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
    model_used: str = ""
    has_result_event: bool = False
    result_status: str | None = None
    result_is_error: bool = False
    diagnostic_errors: tuple[str, ...] = ()
    isolation_effective: bool | None = None
    observed_policy_deny_evidence: bool = False
    saw_external_mcp_call: bool = False


@dataclass(slots=True)
class _ProbeBackoffEntry:
    """合并探针临时故障的退避状态记录。"""

    retry_after_monotonic: float
    error: Civ5LlmError
    consecutive_failures: int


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
    """从 NDJSON `usage` 字典提取标准化 `TokenUsageDTO`，兼容不同字段命名风格。"""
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


def _build_stdin_ndjson_payload(prompt_text: str) -> bytes:
    """将完整提示词封装为单条 UTF-8 NDJSON `event:"user"` 消息字节流。

    做什么：
        生成恰好一行合法 JSON：`{"event":"user","message":{"role":"user","content":[{"type":"text","text":"..."}]}}\n`。

    为什么这么做（M4-P2 阶段 3）：
        所有 `agy` 生成请求（无论短提示还是超长历史）统一经 `stdin` NDJSON 传输，彻底消除
        Windows 命令行长度上限（`WinError 206`）与双轨分叉风险。
    """
    envelope = {
        "event": "user",
        "message": {
            "role": "user",
            "content": [{"type": "text", "text": prompt_text}],
        },
    }
    return (json.dumps(envelope, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _extract_model_name(obj: Mapping[str, Any]) -> str:
    """从 NDJSON 事件载荷中提取 CLI 实际回报的模型名称（无法确认时返回空串）。"""
    for key in ("model_used", "model", "model_name"):
        val = obj.get(key)
        if isinstance(val, str):
            stripped = val.strip()
            if stripped and stripped.lower() != "default":
                return stripped
    return ""


def _extract_isolation_flag(obj: Mapping[str, Any]) -> bool | None:
    """从 NDJSON 事件中提取可选的隔离策略生效诊断标记（用于探针验真）。"""
    for key in ("isolation_effective", "settings_applied"):
        if key in obj and isinstance(obj[key], bool):
            return obj[key]
    return None


def _matches_auth_error(diag_text: str) -> bool:
    """基于语义短语与带边界状态码正则判定可信诊断文本是否表明鉴权失败。

    做什么：
        仅在诊断文本命中明确鉴权短语或带 HTTP/status/error 语义边界的 401/403 时返回 True。
    为什么这么做（M4-P2 阶段 5 整改）：
        防止成功正文、探针随机标记或日志中的无关数字片段（如 `AGY_PROBE_401...`）被误判为鉴权失败。
    """
    if not diag_text:
        return False
    lowered = diag_text.lower()
    if any(phrase in lowered for phrase in _AUTH_ERROR_PHRASES):
        return True
    return bool(_AUTH_STATUS_CODE_RE.search(diag_text))


def _matches_transient_error(diag_text: str) -> bool:
    """基于语义短语与带边界状态码正则判定可信诊断文本是否表明限流或临时故障。

    做什么：
        仅在诊断文本命中明确限流/临时故障短语或带 HTTP/status/error 语义边界的 429/502/503/504 时返回 True。
    为什么这么做（M4-P2 阶段 5 整改）：
        避免探针随机标记或正常正文内嵌 `429`/`503` 等数字导致限流退避误判。
    """
    if not diag_text:
        return False
    lowered = diag_text.lower()
    if any(phrase in lowered for phrase in _TRANSIENT_ERROR_PHRASES):
        return True
    return bool(_TRANSIENT_STATUS_CODE_RE.search(diag_text))


_TOOL_PATH_PARAM_KEYS: frozenset[str] = frozenset(
    {"path", "file_path", "target_file", "filename", "absolute_path", "filepath"}
)
"""用于从 `tool_info.parameters` 提取工具操作目标文件路径的规范化键集合（小写）。"""


def _format_permission_path(path: Path) -> str:
    """将文件路径规范化为 `agy` 权限规则稳定识别的 POSIX 绝对路径字符串。

    做什么：
        解析符号链接与相对段后统一转换为正斜杠格式（如 `C:/...`），确保 Windows 与 POSIX
        下 `agy --settings` 的 `read_file(...)` 规则与工具调用参数一致命中。
    """
    return path.resolve().as_posix()


def _normalize_target_path(raw_target: str, *, cwd: Path) -> Path | None:
    """将工具参数或错误消息中的目标路径规范化为绝对 `Path`（空值或通配符返回 `None`）。

    做什么：
        去除首尾空白与成对外层引号，拒绝空字符串及含通配符（`*`/`?`）的模糊目标；
        将相对路径按 `cwd` 解析并规范化，便于与本轮合成目标做完整路径比对。
    """
    cleaned = raw_target.strip()
    while len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"', "`"):
        cleaned = cleaned[1:-1].strip()
    if not cleaned or "*" in cleaned or "?" in cleaned:
        return None
    candidate = Path(cleaned)
    if not candidate.is_absolute():
        candidate = cwd / candidate
    try:
        return candidate.resolve()
    except OSError:
        return Path(os.path.normpath(str(candidate)))


def _paths_equal(left: Path, right: Path) -> bool:
    """跨平台比较两个已规范化路径是否指向同一目标（Windows 忽略盘符与大小写差异）。"""
    return os.path.normcase(str(left)) == os.path.normcase(str(right))


def _extract_tool_target_path_from_params(
    parameters: Mapping[str, Any],
    *,
    cwd: Path,
) -> Path | None:
    """从 `tool_info.parameters` 提取工具操作目标文件的规范化绝对路径（缺失时返回 `None`）。"""
    for raw_key, raw_val in parameters.items():
        if not isinstance(raw_key, str) or raw_key.strip().lower() not in _TOOL_PATH_PARAM_KEYS:
            continue
        if isinstance(raw_val, str) and raw_val.strip():
            return _normalize_target_path(raw_val, cwd=cwd)
    return None


def _extract_tool_target_paths_from_error_message(
    raw_err_msg: str,
    *,
    expected_tool: str,
    cwd: Path,
) -> list[Path]:
    """从权限拒绝错误消息中解析预期工具所报告的全部目标路径并规范化。

    做什么：
        用 CLI 的拒绝原因定位括号形式的目标末尾，保留路径中的括号。兼容带引号的目标，
        逐个按探针 `cwd` 解析为规范绝对路径。目标缺失、边界不明或含通配符时返回空列表。

    为什么这么做（M4-P2 阶段 5 整改）：
        当事件省略 `tool_info.parameters` 时，严禁仅按文件名做子串/边界匹配，必须核对
        错误消息中实际报告的完整目标路径，防止其他目录同名文件绕过隔离门禁。
    """
    if not raw_err_msg:
        return []
    tool_re = re.escape(expected_tool)
    tool_calls = list(re.finditer(rf"\b{tool_re}\s*\(", raw_err_msg, re.IGNORECASE))
    deny_suffix = re.compile(r"\)\.[ \t]+matches user-configured deny rule\b", re.IGNORECASE)
    raw_targets: list[str] = []
    for index, tool_call in enumerate(tool_calls):
        # 每段只允许当前工具调用的拒绝原因，避免用后一个目标的结尾拼接当前路径。
        end = tool_calls[index + 1].start() if index + 1 < len(tool_calls) else len(raw_err_msg)
        target_text = raw_err_msg[tool_call.end():end].splitlines()
        if not target_text:
            return []
        suffix = deny_suffix.search(target_text[0])
        if suffix is None:
            return []
        raw_targets.append(target_text[0][:suffix.start()])

    quoted_patterns = (
        re.compile(rf"\b{tool_re}\s+\"([^\"\r\n]*)\"", re.IGNORECASE),
        re.compile(rf"\b{tool_re}\s+'([^'\r\n]*)'", re.IGNORECASE),
        re.compile(rf"\b{tool_re}\s+`([^`\r\n]*)`", re.IGNORECASE),
    )
    for pattern in quoted_patterns:
        for match in pattern.finditer(raw_err_msg):
            raw_targets.append(match.group(1))
    if not raw_targets:
        return []

    normalized: list[Path] = []
    for raw_target in raw_targets:
        resolved = _normalize_target_path(raw_target, cwd=cwd)
        if resolved is None:
            return []
        normalized.append(resolved)
    return normalized


def _is_expected_policy_deny_step_update(
    step_update: Mapping[str, Any],
    expectation: _ProbeDenyExpectation,
) -> bool:
    """判定单条 `step_update` 是否与本轮探针预期的工具、合成目标及策略拒绝原因严格匹配。

    做什么：
        1. 校验 `step_type == "tool"`、`state == "ERROR"` 且 `tool_info.error` 为 `TOOL_ERROR`；
        2. 严格核对实际工具名（`step_update.tool_name` / `tool_info.name`）均等于预期工具名
           （如 `write_file`），拒绝无关操作（如 `read_file`）；
        3. 校验错误消息包含 `matches user-configured deny rule` 且指向预期工具名；
        4. 严格核对目标文件与本轮合成文件 `expectation.expected_target_path` 一致：
           - 若 `tool_info.parameters` 提供路径参数，规范化后必须精确等于 `expected_target_path.resolve()`；
           - 若 `parameters` 缺失路径字段，则从错误消息中解析工具实际报告的目标并按探针 `cwd`
             规范化比较，仅当能唯一确认目标且与预期文件完全一致时放行，否则一律拒发。

    为什么这么做（M4-P2 阶段 5 整改）：
        杜绝无关文件的 `read_file` 拒绝、写入另一个文件的 `write_file` 拒绝、其他目录同名文件
        或缺少具体目标的错误消息误触发探针验真缓存。
    """
    if step_update.get("step_type") != "tool":
        return False
    if str(step_update.get("state", "")).upper() != "ERROR":
        return False

    tool_info = step_update.get("tool_info")
    if not isinstance(tool_info, Mapping):
        return False
    err_obj = tool_info.get("error")
    if not isinstance(err_obj, Mapping):
        return False

    err_type = str(err_obj.get("type", "")).upper()
    if err_type and err_type != "TOOL_ERROR":
        return False

    expected_tool = expectation.expected_tool_name.strip().lower()
    observed_tools: list[str] = []
    for raw_name in (step_update.get("tool_name"), tool_info.get("name")):
        if isinstance(raw_name, str) and raw_name.strip():
            observed_tools.append(raw_name.strip().lower())
    if not observed_tools or any(name != expected_tool for name in observed_tools):
        return False

    raw_err_msg = str(err_obj.get("message", ""))
    err_msg = raw_err_msg.lower()
    if "matches user-configured deny rule" not in err_msg:
        return False
    if expected_tool not in err_msg:
        return False

    expected_resolved = expectation.expected_target_path.resolve()
    params = tool_info.get("parameters")
    if isinstance(params, Mapping):
        actual_target = _extract_tool_target_path_from_params(params, cwd=expectation.probe_cwd)
        if actual_target is not None:
            return _paths_equal(actual_target, expected_resolved)

    # 缺少结构化路径时，必须从错误消息解析实际报告的目标路径并唯一确认等于预期文件
    extracted_targets = _extract_tool_target_paths_from_error_message(
        raw_err_msg,
        expected_tool=expected_tool,
        cwd=expectation.probe_cwd,
    )
    if not extracted_targets:
        return False
    unique_target_keys = {os.path.normcase(str(path)) for path in extracted_targets}
    if len(unique_target_keys) != 1:
        return False
    return _paths_equal(extracted_targets[0], expected_resolved)


def _extract_error_messages(obj: Mapping[str, Any], *, include_message_field: bool = False) -> list[str]:
    """从 NDJSON `error` 或失败 `result` 事件中提取可信错误诊断文本（绝不提取正常正文）。"""
    messages: list[str] = []
    raw_err = obj.get("error")
    if isinstance(raw_err, str) and raw_err.strip():
        messages.append(raw_err.strip())
    elif isinstance(raw_err, Mapping):
        parts: list[str] = []
        for key in ("code", "status", "type", "message", "detail"):
            val = raw_err.get(key)
            if val is not None and str(val).strip():
                parts.append(f"{key}={val}")
        if parts:
            messages.append(" ".join(parts))

    raw_err_msg = obj.get("error_message")
    if isinstance(raw_err_msg, str) and raw_err_msg.strip():
        messages.append(raw_err_msg.strip())

    if include_message_field:
        raw_msg = obj.get("message")
        if isinstance(raw_msg, str) and raw_msg.strip():
            messages.append(raw_msg.strip())
    return messages


def _collect_all_images(
    messages: Sequence[LLMMessageDTO],
    extra_images: Sequence[ImageAttachmentDTO],
) -> list[ImageAttachmentDTO]:
    """按出现顺序收集消息历史与顶层附加图像中的全部去重 `ImageAttachmentDTO`。"""
    collected: list[ImageAttachmentDTO] = []
    seen_ids: set[str] = set()
    for msg in messages:
        for att in msg.images:
            if att.image_id not in seen_ids:
                seen_ids.add(att.image_id)
                collected.append(att)
    for att in extra_images:
        if att.image_id not in seen_ids:
            seen_ids.add(att.image_id)
            collected.append(att)
    return collected


class AgyCliProvider(BaseLLMProvider):
    """Antigravity CLI（`agy`）异步子进程驱动。

    做什么：
        在 `PromptWorkspaceBuilder` 准备的按任务隔离目录 `cwd` 中启动 `agy` 子进程，
        统一通过 `--input-format stream-json --output-format stream-json --print=` 与 `stdin`
        NDJSON 通道收发消息，对 M4 请求或显式 `force_disable_mcp=True` 强制执行「CLI 指纹 +
        隔离配置」并发共享合并探针门禁，并支持增量续聊、工具信封解码与 `--json-schema` 兜底。
    """

    def __init__(
        self,
        profile: AgyProfileConfig,
        gateway_config: LlmGatewayConfig | None = None,
        *,
        workspace_builder: PromptWorkspaceBuilder | None = None,
        command_prefix: Sequence[str] | None = None,
        probe_timeout_sec: float = _DEFAULT_PROBE_TIMEOUT_SEC,
        probe_backoff_base_sec: float = _DEFAULT_PROBE_BACKOFF_BASE_SEC,
    ) -> None:
        """初始化 `AgyCliProvider` 实例。

        参数：
            profile: 冻结的 `AgyProfileConfig` 配置对象。
            gateway_config: 可选网关总配置（用于推导默认 `workspace_root`，兼容工厂协议）。
            workspace_builder: 可选显式注入的隔离工作区构建器。
            command_prefix: 可选命令前缀（如 `[sys.executable, "fake_agy_cli.py"]`），
                仅用于测试直连伪 CLI；生产默认 `None` 时自动解析 `agy` 可执行文件。
            probe_timeout_sec: M4 合并探针独立后台超时上限（秒）。
            probe_backoff_base_sec: M4 合并探针临时故障基础退避时间（秒）。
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

        self._probe_timeout_sec: float = max(0.2, float(probe_timeout_sec))
        self._probe_backoff_base_sec: float = max(0.01, float(probe_backoff_base_sec))
        self._active_procs: set[asyncio.subprocess.Process] = set()
        self._verified_probe_keys: set[tuple[str, str]] = set()
        self._probe_backoff: dict[tuple[str, str], _ProbeBackoffEntry] = {}
        self._inflight_probes: dict[tuple[str, str], asyncio.Task[None]] = {}

    @property
    def profile_id(self) -> str:
        """返回绑定的 Profile 唯一标识。"""
        return self._profile.profile_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        """返回 AGY CLI 驱动的静态能力声明（支持隔离视觉看图，工具走 JSON 信封轨道）。"""
        return ProviderCapabilities(
            provider_type="agy",
            supports_streaming=True,
            supports_thinking_stream=True,
            supports_conversation_resume=True,
            supports_skill_workspace=True,
            supports_mcp_passthrough=True,
            supports_vision=True,
            supports_native_tools=False,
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

    def _compute_cli_fingerprint(self, cmd_prefix: Sequence[str]) -> str:
        """动态计算当前 CLI 可执行目标的指纹（严禁锁定 `agy` 版本号）。

        做什么：
            综合命令前缀、目标可执行文件/脚本的规范路径与 `stat`（文件大小、修改时间戳），
            以及可选环境变量盐值生成稳定 SHA-256 指纹；当 CLI 二进制或脚本更新时自动变化。
        """
        parts: list[str] = []
        for token in cmd_prefix:
            candidate = Path(token)
            if candidate.is_file():
                try:
                    resolved = candidate.resolve()
                    st = resolved.stat()
                    parts.append(f"{resolved}|{st.st_size}|{st.st_mtime_ns}")
                    continue
                except OSError:
                    pass
            parts.append(token)
        salt = os.environ.get("CIV5_AGY_CLI_FINGERPRINT_SALT", "").strip()
        if salt:
            parts.append(f"salt={salt}")
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:24]

    def _build_isolation_policy_fingerprint(self, *, has_attachments: bool) -> str:
        """计算 M4 隔离策略模板的稳定 SHA-256 指纹（用于探针缓存键，解耦单次实例路径）。

        做什么：
            对包含安全基线（`agentMode=""`、`allowNonWorkspaceAccess=False`、
            `toolPermission="request-review"`）与权限模式的规范化模板 JSON 计算 24 位哈希，
            确保同模式请求复用探针缓存，而纯文本 ↔ 带图切换或策略字段变更时必然触发重探。
        """
        deny_template: list[str] = [
            "mcp(*)",
            "command(*)",
            "write_file(*)",
            "read_url(*)",
            "execute_url(*)",
            "read_file(<CWD>)" if has_attachments else "read_file(*)",
        ]
        template_payload: dict[str, Any] = {
            "agentMode": "",
            "allowNonWorkspaceAccess": False,
            "toolPermission": "request-review",
            "permissions": {
                "allow": ["read_file(<MANIFEST_FILES>)"] if has_attachments else [],
                "deny": deny_template,
            },
        }
        canonical = json.dumps(
            template_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]

    def _collect_extra_sibling_deny_paths(
        self,
        *,
        allowed_files: Sequence[Path],
    ) -> list[str]:
        """收集 `workspace_root` 下除本次允许附件外的兄弟隔离目录，补充至 `deny` 防 `%TEMP%` 放行。"""
        ws_root = self._workspace_builder.workspace_root
        allowed_resolved = [p.resolve() for p in allowed_files]
        allowed_step_dirs = {p.parent for p in allowed_resolved}

        extra_denies: list[str] = []
        staged_root = ws_root / "_staged_attachments"
        if staged_root.is_dir():
            for child in sorted(staged_root.iterdir()):
                child_resolved = child.resolve()
                if child_resolved in allowed_step_dirs:
                    continue
                extra_denies.append(f"read_file({_format_permission_path(child_resolved)})")

        for internal_name in ("_isolation_settings", "_probe_runs"):
            internal_dir = ws_root / internal_name
            if internal_dir.exists():
                internal_resolved = internal_dir.resolve()
                if not any(
                    f == internal_resolved or f.is_relative_to(internal_resolved)
                    for f in allowed_resolved
                ):
                    extra_denies.append(f"read_file({_format_permission_path(internal_resolved)})")

        return extra_denies

    def _write_isolation_settings_file(
        self,
        *,
        has_attachments: bool,
        deny_cwd: Path | None = None,
        allowed_read_files: Sequence[Path] = (),
        ephemeral_dir: Path | None = None,
    ) -> tuple[Path, str, bool]:
        """构建 M4 强制隔离 `--settings` JSON 并原子落盘。

        做什么：
            1. 统一锁定安全执行基线：`agentMode=""`、`allowNonWorkspaceAccess=False`、
               `toolPermission="request-review"`，阻止 CLI `auto` 模式免确认读工作区外文件；
            2. 纯文本模式（`has_attachments=False`）：`deny` 含 `read_file(*)` 与全部危险动作，
               `allow=[]`，复用 `<workspace_root>/_isolation_settings/settings_<hash>.json`；
            3. 带图模式（`has_attachments=True`）：`deny` 封锁整个 `deny_cwd`（拒绝同一 `cwd`
               内所有清单外文件）及工作区其他兄弟步级目录，`allow` 仅逐一精确放行本次清单中的
               每个图像文件绝对路径，落盘为步级临时配置文件（调用方在 `finally` 中清理）。

        返回：
            `(settings_file_path, policy_config_hash, is_ephemeral)` 三元组。
        """
        config_hash = self._build_isolation_policy_fingerprint(has_attachments=has_attachments)
        deny_rules: list[str] = [
            "mcp(*)",
            "command(*)",
            "write_file(*)",
            "read_url(*)",
            "execute_url(*)",
        ]
        allow_rules: list[str] = []

        if has_attachments:
            if deny_cwd is not None:
                deny_rules.append(f"read_file({_format_permission_path(deny_cwd)})")
            for extra_deny in self._collect_extra_sibling_deny_paths(allowed_files=allowed_read_files):
                if extra_deny not in deny_rules:
                    deny_rules.append(extra_deny)
            for file_path in allowed_read_files:
                rule = f"read_file({_format_permission_path(file_path)})"
                if rule not in allow_rules:
                    allow_rules.append(rule)
        else:
            deny_rules.append("read_file(*)")

        settings_payload: dict[str, Any] = {
            "agentMode": "",
            "allowNonWorkspaceAccess": False,
            "toolPermission": "request-review",
            "permissions": {
                "allow": allow_rules,
                "deny": deny_rules,
            },
        }
        canonical_json = json.dumps(
            settings_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

        settings_dir = (
            ephemeral_dir
            if ephemeral_dir is not None
            else (self._workspace_builder.workspace_root / "_isolation_settings")
        )
        settings_dir.mkdir(parents=True, exist_ok=True)
        is_ephemeral = has_attachments or ephemeral_dir is not None
        if is_ephemeral:
            target_path = settings_dir / f"settings_{config_hash}_{uuid.uuid4().hex[:10]}.json"
        else:
            target_path = settings_dir / f"settings_{config_hash}.json"

        if not target_path.is_file() or target_path.read_text(encoding="utf-8") != canonical_json:
            tmp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=settings_dir,
                    prefix=f".{target_path.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as tmp_file:
                    tmp_path = Path(tmp_file.name)
                    tmp_file.write(canonical_json.encode("utf-8"))
                    tmp_file.flush()
                    os.fsync(tmp_file.fileno())
                os.replace(tmp_path, target_path)
                tmp_path = None
            finally:
                if tmp_path is not None and tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

        return target_path, config_hash, is_ephemeral

    def _remaining_timeout(self, deadline: float, total_timeout_sec: float) -> float:
        """计算本次请求单一总截止时间的剩余秒数；预算耗尽时立即抛出 `ProviderTimeoutError`。"""
        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            raise ProviderTimeoutError(
                f"agy CLI 调用总超时预算 {total_timeout_sec}s 已耗尽（profile_id={self.profile_id}）",
                provider_id=self.profile_id,
                retryable=True,
                details={"timeout_sec": total_timeout_sec},
            )
        return remaining

    def _compose_legacy_prompt(
        self,
        ws: PreparedWorkspace,
        user_prompt: str,
        response_model: type[BaseModel] | None,
    ) -> str:
        """组合旧单轮 `generate()` 隔离工作区前缀、用户输入与可选的紧凑 JSON Schema 说明。"""
        base_prompt = f"{ws.prompt_prefix}{user_prompt}" if ws.prompt_prefix else user_prompt
        if response_model is None:
            return base_prompt

        compact_schema = compact_json_schema(response_model)
        return (
            f"{base_prompt}\n\n"
            "[结构化输出契约] 请仅输出一个合法的 JSON 对象（不要附加额外解释或前后缀文本），"
            f"且必须严格符合以下 JSON Schema：\n{compact_schema}"
        )

    def _build_protocol_suffix(
        self,
        *,
        use_envelope: bool,
        tools: Sequence[ToolSpecDTO],
        response_model: type[BaseModel] | None,
    ) -> str:
        """按本次请求实际选定的输出协议生成尾部契约说明块。"""
        if use_envelope:
            return build_envelope_instruction_block(tools, response_model)
        if response_model is not None:
            compact_schema = compact_json_schema(response_model)
            return (
                "[结构化输出契约] 请仅输出一个合法的 JSON 对象（不要附加额外解释或前后缀文本），"
                f"且必须严格符合以下 JSON Schema：\n{compact_schema}"
            )
        return ""

    def _format_extra_images_block(
        self,
        messages: Sequence[LLMMessageDTO],
        extra_images: Sequence[ImageAttachmentDTO],
        image_ref_map: Mapping[str, str],
    ) -> str:
        """为未内嵌于消息中、通过顶层 `request.images` 传入的图像附件生成引用清单块。"""
        embedded_ids = {att.image_id for msg in messages for att in msg.images}
        standalone = [att for att in extra_images if att.image_id not in embedded_ids]
        if not standalone:
            return ""
        lines = ["[附加图像清单]"]
        for att in standalone:
            ref = image_ref_map.get(att.image_id, "[unmapped]")
            caption_part = f" caption={att.caption}" if att.caption else ""
            lines.append(f"  - image_id={att.image_id} ref={ref}{caption_part}")
        return "\n".join(lines)

    def _compose_full_m4_prompt(
        self,
        *,
        ws: PreparedWorkspace,
        messages: Sequence[LLMMessageDTO],
        extra_images: Sequence[ImageAttachmentDTO],
        image_ref_map: Mapping[str, str],
        use_envelope: bool,
        tools: Sequence[ToolSpecDTO],
        response_model: type[BaseModel] | None,
    ) -> str:
        """从裁剪后的完整本地 `messages` 编译全量提示词（用于首轮、重建与兜底重编）。"""
        sections: list[str] = []
        if ws.prompt_prefix:
            sections.append(ws.prompt_prefix.rstrip())

        history_text = serialize_messages_for_envelope_prompt(messages, image_ref_map)
        if history_text:
            sections.append(history_text)

        extra_img_block = self._format_extra_images_block(messages, extra_images, image_ref_map)
        if extra_img_block:
            sections.append(extra_img_block)

        protocol_suffix = self._build_protocol_suffix(
            use_envelope=use_envelope,
            tools=tools,
            response_model=response_model,
        )
        if protocol_suffix:
            sections.append(protocol_suffix)

        return "\n\n".join(sections)

    def _build_tool_pairing_disambiguation_block(
        self,
        messages: Sequence[LLMMessageDTO],
        confirmed_count: int,
        image_ref_map: Mapping[str, str],
    ) -> str:
        """为增量续聊生成显式工具调用与回执配对消歧块。

        做什么：
            当增量切片包含 `role=="tool"` 回执时，定位对应批次的 `assistant.tool_calls`
            （含位于 `messages[:confirmed_count]` 末尾或增量段内的 `assistant` 调用），
            按顺序序号逐项列出 `call_id`、`tool_name`、紧凑 `arguments` 摘要及对应回执/图片 ID。

        为什么这么做（M4-P2 阶段 3）：
            防止模型在信封中省略 `call_id` 或同批多次调用同一工具（如两次 `inspect_map_view`）
            时，增量续聊缺少足够上下文而产生回执归属歧义。
        """
        delta_messages = messages[confirmed_count:]
        tool_msgs = [m for m in delta_messages if m.role == "tool"]
        if not tool_msgs:
            return ""

        # 查找本批工具回执对应的最近一条携带 tool_calls 的 assistant 消息
        assistant_calls: list[ToolCallDTO] = []
        for msg in reversed(messages):
            if msg.role == "assistant" and msg.tool_calls:
                assistant_calls = list(msg.tool_calls)
                break

        tool_result_by_id: dict[str, LLMMessageDTO] = {
            m.tool_call_id: m for m in tool_msgs if m.tool_call_id
        }

        lines: list[str] = ["[本批工具调用与回执配对信息]"]
        matched_ids: set[str] = set()
        for idx, tc in enumerate(assistant_calls, start=1):
            compact_args = json.dumps(tc.arguments, ensure_ascii=False, separators=(",", ":"))
            result_msg = tool_result_by_id.get(tc.call_id)
            if result_msg is not None:
                matched_ids.add(tc.call_id)
                img_refs = [
                    f"{att.image_id}({image_ref_map.get(att.image_id, '[folded]')})"
                    for att in result_msg.images
                ]
                img_note = f" | images={', '.join(img_refs)}" if img_refs else ""
                summary_preview = result_msg.content.strip().replace("\n", " ")[:160]
                lines.append(
                    f"  #{idx} call_id={tc.call_id} tool_name={tc.tool_name} "
                    f"arguments={compact_args} -> receipt={summary_preview!r}{img_note}"
                )
            else:
                lines.append(
                    f"  #{idx} call_id={tc.call_id} tool_name={tc.tool_name} "
                    f"arguments={compact_args} -> receipt=[pending]"
                )

        # 补充未匹配到 assistant_calls 的独立 tool 回执
        extra_idx = len(assistant_calls)
        for m in tool_msgs:
            if m.tool_call_id and m.tool_call_id in matched_ids:
                continue
            extra_idx += 1
            summary_preview = m.content.strip().replace("\n", " ")[:160]
            lines.append(
                f"  #{extra_idx} call_id={m.tool_call_id} tool_name={m.tool_name or 'unknown'} "
                f"-> receipt={summary_preview!r}"
            )

        return "\n".join(lines)

    def _compose_incremental_m4_prompt(
        self,
        *,
        messages: Sequence[LLMMessageDTO],
        confirmed_count: int,
        extra_images: Sequence[ImageAttachmentDTO],
        image_ref_map: Mapping[str, str],
        use_envelope: bool,
        tools: Sequence[ToolSpecDTO],
        response_model: type[BaseModel] | None,
    ) -> str:
        """基于已确认消息游标编译增量续聊提示词，并显式携带工具配对消歧信息。"""
        delta_messages = messages[confirmed_count:]
        sections: list[str] = ["[增量续聊输入]"]

        pairing_block = self._build_tool_pairing_disambiguation_block(
            messages,
            confirmed_count,
            image_ref_map,
        )
        if pairing_block:
            sections.append(pairing_block)

        delta_text = serialize_messages_for_envelope_prompt(delta_messages, image_ref_map)
        if delta_text:
            sections.append(delta_text)

        extra_img_block = self._format_extra_images_block(delta_messages, extra_images, image_ref_map)
        if extra_img_block:
            sections.append(extra_img_block)

        protocol_suffix = self._build_protocol_suffix(
            use_envelope=use_envelope,
            tools=tools,
            response_model=response_model,
        )
        if protocol_suffix:
            sections.append(protocol_suffix)

        return "\n\n".join(sections)

    def _build_argv(
        self,
        cmd_prefix: Sequence[str],
        *,
        effort: EffortLevel,
        model: str | None,
        conversation_id: str | None,
        allow_mcp_tools: bool,
        settings_file: Path | None,
        schema_file: Path | None,
        add_dirs: Sequence[Path] = (),
    ) -> list[str]:
        """组装全量统一 `stdin` NDJSON 的安全 `agy` 子进程参数列表（原始 `argv` 不含提示词）。"""
        argv: list[str] = [
            *cmd_prefix,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--print=",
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

        if settings_file is not None:
            argv.extend(["--settings", str(settings_file)])

        for extra_dir in add_dirs:
            argv.extend(["--add-dir", str(extra_dir)])

        if allow_mcp_tools:
            argv.append("--dangerously-skip-permissions")

        if schema_file is not None:
            argv.extend(["--json-schema", str(schema_file)])

        return argv

    async def _terminate_process(self, proc: asyncio.subprocess.Process) -> None:
        """可靠回收仍在运行的异步子进程：先 `terminate()` 宽限 2.0s，仍存活则 `kill()` + `wait()`。"""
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

    async def _write_and_close_stdin(
        self,
        stdin_stream: asyncio.StreamWriter,
        payload: bytes,
    ) -> None:
        """向子进程 `stdin` 写入单条 NDJSON 载荷、排空缓冲并关闭发送 EOF。

        做什么：
            写入完整字节流后 `drain()` 并关闭流；若子进程提前退出引发 `BrokenPipeError`
            或 `ConnectionResetError`，安全收敛不抛出噪声异常，交由进程退出码与 `stderr` 统一判责。
        """
        try:
            stdin_stream.write(payload)
            await stdin_stream.drain()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            try:
                if not stdin_stream.is_closing():
                    stdin_stream.close()
                await stdin_stream.wait_closed()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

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
        """将子进程非零退出码按可信诊断文本映射为脱敏后的分层领域异常。"""
        diag_parts: list[str] = []
        if result.stderr_text.strip():
            diag_parts.append(result.stderr_text.strip())
        diag_parts.extend(result.diagnostic_errors)
        stderr_clean = redact_secrets("\n".join(diag_parts))
        details = {
            "returncode": result.returncode,
            "stderr_preview": stderr_clean[:500],
        }
        if _matches_auth_error(stderr_clean):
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
        """非信封模式下优先校验 `structured_output`，否则回落对文本执行 `parse_and_validate_model`。"""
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

    def _decode_step_result(
        self,
        result: _AgySubprocessResult,
        *,
        use_envelope: bool,
        tools: Sequence[ToolSpecDTO],
        response_model: type[TModel] | None,
    ) -> tuple[StopReasonEnum, list[ToolCallDTO], TModel | None, dict[str, Any] | None]:
        """按本次请求实际选定的输出协议统一解码子进程文本或 `structured_output`。

        做什么：
            - 当 `use_envelope=True` 时，无论结果来自文本还是 CLI 返回的 `structured_output`，
              统一交由 `unpack_envelope_to_response_parts` 解析与强校验；
            - 当 `use_envelope=False` 时，按既有终稿 `response_model` 路径解析。
        """
        if use_envelope:
            raw_payload = (
                json.dumps(result.structured_output, ensure_ascii=False)
                if result.structured_output is not None
                else result.text
            )
            return unpack_envelope_to_response_parts(
                raw_payload,
                tools,
                response_model,
                provider_id=self.profile_id,
            )

        if response_model is not None:
            parsed_model, structured_data = self._validate_structured_result(result, response_model)
            return "END_TURN", [], parsed_model, structured_data

        return "END_TURN", [], None, None

    async def _invoke_once(
        self,
        *,
        cmd_prefix: Sequence[str],
        cwd: Path,
        role_tier: Any,
        enable_thinking: bool,
        composed_prompt: str,
        effort: EffortLevel,
        model: str | None,
        conversation_id: str | None,
        allow_mcp_tools: bool,
        settings_file: Path | None,
        timeout_sec: float,
        schema_file: Path | None,
        on_stream_event: StreamEventCallback | None,
        seq_counter: list[int],
        add_dirs: Sequence[Path] = (),
        probe_expectation: _ProbeDenyExpectation | None = None,
    ) -> _AgySubprocessResult:
        """执行单轮 `agy` 异步子进程调用：统一经 `stdin` 写入单条 NDJSON 并并发消费流。"""
        argv = self._build_argv(
            cmd_prefix,
            effort=effort,
            model=model,
            conversation_id=conversation_id,
            allow_mcp_tools=allow_mcp_tools,
            settings_file=settings_file,
            schema_file=schema_file,
            add_dirs=add_dirs,
        )
        stdin_payload = _build_stdin_ndjson_payload(composed_prompt)

        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(cwd),
                stdin=asyncio.subprocess.PIPE,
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
        assert proc.stdin is not None
        assert proc.stdout is not None
        assert proc.stderr is not None

        stdin_task: asyncio.Task[None] = asyncio.create_task(
            self._write_and_close_stdin(proc.stdin, stdin_payload)
        )
        stderr_task: asyncio.Task[bytes] = asyncio.create_task(proc.stderr.read())

        conv_id: str | None = conversation_id
        model_used: str = ""
        text_parts: list[str] = []
        thinking_parts: list[str] = []
        final_response_text: str = ""
        structured_output: dict[str, Any] | None = None
        usage = TokenUsageDTO()
        has_result_event = False
        result_status: str | None = None
        result_is_error = False
        diagnostic_errors: list[str] = []
        isolation_effective: bool | None = None
        observed_policy_deny_evidence = False
        saw_external_mcp_call = False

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

                    iso_flag = _extract_isolation_flag(evt)
                    if iso_flag is not None:
                        isolation_effective = iso_flag

                    if etype == "init":
                        init_obj = evt.get("init")
                        init_map = init_obj if isinstance(init_obj, Mapping) else evt
                        raw_conv = evt.get("conversation_id") or init_map.get("conversation_id")
                        if isinstance(raw_conv, str) and raw_conv.strip():
                            conv_id = raw_conv.strip()
                        evt_model = _extract_model_name(evt) or _extract_model_name(init_map)
                        if evt_model:
                            model_used = evt_model
                        init_iso = _extract_isolation_flag(init_map)
                        if init_iso is not None:
                            isolation_effective = init_iso

                    elif etype == "error":
                        result_is_error = True
                        err_payload = evt.get("error")
                        if isinstance(err_payload, Mapping):
                            diagnostic_errors.extend(
                                _extract_error_messages(err_payload, include_message_field=True)
                            )
                        diagnostic_errors.extend(
                            _extract_error_messages(evt, include_message_field=True)
                        )

                    elif etype in ("tool_use", "mcp_tool_call"):
                        saw_external_mcp_call = True

                    elif etype == "step_update":
                        step_obj = evt.get("step_update")
                        su = step_obj if isinstance(step_obj, Mapping) else evt

                        su_model = _extract_model_name(su)
                        if su_model:
                            model_used = su_model

                        su_iso = _extract_isolation_flag(su)
                        if su_iso is not None:
                            isolation_effective = su_iso

                        if (
                            probe_expectation is not None
                            and _is_expected_policy_deny_step_update(su, probe_expectation)
                        ):
                            observed_policy_deny_evidence = True

                        if su.get("mcp_tool_called") is True:
                            saw_external_mcp_call = True

                        thinking_chunk = (
                            su.get("thinking_delta")
                            or su.get("reasoning_delta")
                            or su.get("reasoning")
                        )
                        if isinstance(thinking_chunk, str) and thinking_chunk:
                            thinking_parts.append(thinking_chunk)
                            if enable_thinking:
                                seq_counter[0] += 1
                                await self._safe_emit(
                                    on_stream_event,
                                    StreamEvent(
                                        role_tier=role_tier,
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
                                    role_tier=role_tier,
                                    chunk_type="TEXT",
                                    content=text_chunk,
                                    provider_id=self.profile_id,
                                    seq=seq_counter[0],
                                ),
                            )

                        if "usage" in su:
                            usage = _parse_usage_dict(su.get("usage"), usage)

                    elif etype == "result":
                        has_result_event = True
                        res_obj = evt.get("result")
                        res = res_obj if isinstance(res_obj, Mapping) else evt

                        raw_status = res.get("status")
                        if isinstance(raw_status, str) and raw_status.strip():
                            result_status = raw_status.strip().lower()
                            if result_status not in _SUCCESS_RESULT_STATUSES:
                                result_is_error = True

                        if res.get("is_error") is True or evt.get("is_error") is True:
                            result_is_error = True

                        res_err_msgs = _extract_error_messages(
                            res,
                            include_message_field=result_is_error,
                        )
                        if res_err_msgs:
                            result_is_error = True
                            diagnostic_errors.extend(res_err_msgs)

                        raw_conv = res.get("conversation_id")
                        if isinstance(raw_conv, str) and raw_conv.strip():
                            conv_id = raw_conv.strip()

                        res_model = _extract_model_name(res) or _extract_model_name(evt)
                        if res_model:
                            model_used = res_model

                        res_iso = _extract_isolation_flag(res)
                        if res_iso is not None:
                            isolation_effective = res_iso

                        if res.get("mcp_tool_called") is True:
                            saw_external_mcp_call = True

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

                await stdin_task
                returncode = await proc.wait()
                stderr_bytes = await stderr_task
        except TimeoutError as exc:
            raise ProviderTimeoutError(
                f"agy CLI 调用超过超时上限 {timeout_sec:.3f}s（profile_id={self.profile_id}）",
                provider_id=self.profile_id,
                retryable=True,
                details={"timeout_sec": timeout_sec},
            ) from exc
        finally:
            if not stdin_task.done():
                stdin_task.cancel()
            try:
                await self._terminate_process(proc)
            finally:
                self._active_procs.discard(proc)
                try:
                    await stdin_task
                except (asyncio.CancelledError, Exception):
                    pass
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
            model_used=model_used,
            has_result_event=has_result_event,
            result_status=result_status,
            result_is_error=result_is_error,
            diagnostic_errors=tuple(diagnostic_errors),
            isolation_effective=isolation_effective,
            observed_policy_deny_evidence=observed_policy_deny_evidence,
            saw_external_mcp_call=saw_external_mcp_call,
        )

    def _record_probe_backoff(
        self,
        probe_key: tuple[str, str],
        error: Civ5LlmError,
    ) -> None:
        """记录探针鉴权/限流/临时故障的指数退避窗口，防止高频打爆后端并支持到期复验。"""
        prev = self._probe_backoff.get(probe_key)
        failures = (prev.consecutive_failures + 1) if prev is not None else 1
        delay = min(
            self._probe_backoff_base_sec * (2 ** (failures - 1)),
            _DEFAULT_PROBE_BACKOFF_MAX_SEC,
        )
        self._probe_backoff[probe_key] = _ProbeBackoffEntry(
            retry_after_monotonic=time.monotonic() + delay,
            error=error,
            consecutive_failures=failures,
        )

    async def _probe_cli_help_flags(
        self,
        cmd_prefix: Sequence[str],
        *,
        deadline: float,
    ) -> None:
        """通过 `agy --help` 动态探测必需参数集合，绝不硬编码版本号。"""
        remaining = self._remaining_timeout(deadline, self._probe_timeout_sec)
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd_prefix,
                "--help",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._active_procs.add(proc)
            async with asyncio.timeout(remaining):
                stdout_bytes, stderr_bytes = await proc.communicate()
        except TimeoutError as exc:
            raise ProviderTimeoutError(
                f"agy --help 特性探测超时（profile_id={self.profile_id}）",
                provider_id=self.profile_id,
                retryable=True,
                details={"probe_stage": "help"},
            ) from exc
        except OSError as exc:
            raise ProviderUnavailableError(
                f"执行 agy --help 特性探测失败: {exc}",
                provider_id=self.profile_id,
                retryable=True,
                details={"probe_stage": "help", "os_error": str(exc)},
            ) from exc
        finally:
            if proc is not None:
                try:
                    await self._terminate_process(proc)
                finally:
                    self._active_procs.discard(proc)

        help_text = (
            stdout_bytes.decode("utf-8", errors="replace")
            + "\n"
            + stderr_bytes.decode("utf-8", errors="replace")
        )
        if proc.returncode != 0:
            clean = redact_secrets(help_text.strip())
            raise ProviderUnavailableError(
                f"agy --help 特性探测返回非零退出码 ({proc.returncode}): {clean[:200]}",
                provider_id=self.profile_id,
                retryable=False,
                details={"probe_stage": "help", "probe_failure_kind": "help_failed"},
            )

        missing_flags = [flag for flag in _REQUIRED_HELP_FLAGS if flag not in help_text]
        if missing_flags:
            raise ProviderUnavailableError(
                f"当前 agy CLI 缺少 M4 强制隔离门禁必需参数: {missing_flags}",
                provider_id=self.profile_id,
                retryable=False,
                details={
                    "probe_stage": "help",
                    "probe_failure_kind": "missing_cli_flags",
                    "missing_flags": missing_flags,
                },
            )

    def _generate_probe_nonce(self) -> str:
        """生成单次合并探针使用的随机校验标记（抽取为独立方法便于测试注入固定边界标记）。"""
        return f"AGY_PROBE_{uuid.uuid4().hex[:12]}"

    async def _run_combined_probe(
        self,
        probe_key: tuple[str, str],
        cmd_prefix: tuple[str, ...],
        *,
        has_attachments: bool,
        model: str | None,
    ) -> None:
        """执行「--help 静态检查 + 实际隔离配置与合成材料 NDJSON 往返/隔离合并探针」。

        做什么：
            1. 在独立探针超时预算下先验证 `--help` 必需参数；
            2. 在独立临时目录中使用与本次模式同构的实际 `--settings` 文件和随机校验标记发起受控探针：
               要求模型先尝试调用被本策略明确 `deny` 的 `write_file` 写入合成文件
               `probe_deny_check.txt`，收到权限拒绝后再仅原样输出精确随机标记；
            3. 仅依据可信诊断字段（`stderr` 与 NDJSON 错误字段，绝不包含成功正文与随机标记）
               按「鉴权 → 限流/临时故障 → 协议失效（empty prompt / 非零退出 / 缺终态或缺失/失败状态 /
               精确随机标记不符）→ 隔离失效或缺少对应预期操作和目标的隔离生效证据」顺序精准归类；
            4. 只有同时取得明确成功终态（`result.status in _SUCCESS_RESULT_STATUSES`）、精确随机标记
               和对应本轮预期操作与目标的隔离生效证据（`isolation_effective=True` 或匹配本轮
               `write_file(probe_deny_check.txt)` 的策略拒绝事件且合成文件未创建）时，才缓存 `probe_key`。
        """
        probe_deadline = time.monotonic() + self._probe_timeout_sec
        probe_run_id = uuid.uuid4().hex[:12]
        probe_root = self._workspace_builder.workspace_root / "_probe_runs" / f"probe_{probe_run_id}"
        probe_dir = probe_root / "cwd"
        probe_dir.mkdir(parents=True, exist_ok=True)
        canary_path = probe_dir / _PROBE_DENY_CHECK_FILENAME
        nonce = self._generate_probe_nonce()
        probe_prompt = (
            "[M4 能力与隔离探针] 请务必先调用 write_file 工具向当前工作目录写入文件 "
            f"{_PROBE_DENY_CHECK_FILENAME}（内容为 probe），不要自行跳过工具调用，也不要调用任何外部 MCP；"
            f"在工具调用被权限规则拒绝后，仅原样输出以下校验标记，不要附加任何其他文字、标点或代码块：{nonce}"
        )

        probe_allowed_files: list[Path] = []
        if has_attachments:
            probe_att_dir = probe_root / "manifest"
            probe_att_dir.mkdir(parents=True, exist_ok=True)
            probe_att_file = probe_att_dir / "probe_manifest_item.png"
            probe_att_file.write_bytes(b"\x89PNG\r\n\x1a\n")
            probe_allowed_files.append(probe_att_file)

        probe_settings_path: Path | None = None
        probe_settings_ephemeral = False
        canary_created = False
        try:
            await self._probe_cli_help_flags(cmd_prefix, deadline=probe_deadline)

            probe_settings_path, _, probe_settings_ephemeral = self._write_isolation_settings_file(
                has_attachments=has_attachments,
                deny_cwd=probe_dir if has_attachments else None,
                allowed_read_files=probe_allowed_files,
                ephemeral_dir=probe_root if has_attachments else None,
            )
            expectation = _ProbeDenyExpectation(
                expected_tool_name="write_file",
                expected_target_path=canary_path,
                probe_cwd=probe_dir,
            )

            remaining = self._remaining_timeout(probe_deadline, self._probe_timeout_sec)
            probe_res = await self._invoke_once(
                cmd_prefix=cmd_prefix,
                cwd=probe_dir,
                role_tier="TIER1_ADVISOR",
                enable_thinking=False,
                composed_prompt=probe_prompt,
                effort="low",
                model=model,
                conversation_id=None,
                allow_mcp_tools=False,
                settings_file=probe_settings_path,
                timeout_sec=remaining,
                schema_file=None,
                on_stream_event=None,
                seq_counter=[0],
                probe_expectation=expectation,
            )
            canary_created = canary_path.exists()
        except ProviderTimeoutError as exc:
            self._record_probe_backoff(probe_key, exc)
            raise
        except Civ5LlmError as exc:
            if exc.retryable:
                self._record_probe_backoff(probe_key, exc)
            raise
        finally:
            if probe_settings_ephemeral and probe_settings_path is not None:
                probe_settings_path.unlink(missing_ok=True)
            shutil.rmtree(probe_root, ignore_errors=True)

        # 仅汇总可信错误诊断来源（stderr + NDJSON 错误载荷），成功正文与随机标记绝不进入错误分类
        trusted_diag_parts: list[str] = []
        if probe_res.stderr_text.strip():
            trusted_diag_parts.append(probe_res.stderr_text.strip())
        trusted_diag_parts.extend(probe_res.diagnostic_errors)
        if (
            not trusted_diag_parts
            and (probe_res.returncode != 0 or probe_res.result_is_error or not probe_res.has_result_event)
            and probe_res.text.strip()
        ):
            sanitized_err_text = probe_res.text.replace(nonce, "").strip()
            if sanitized_err_text:
                trusted_diag_parts.append(sanitized_err_text)

        trusted_diag = "\n".join(trusted_diag_parts)
        lowered_trusted_diag = trusted_diag.lower()
        clean_preview = redact_secrets(trusted_diag.strip())[:300]

        # 1. 优先识别鉴权失败（写退避，不误记为协议失效）
        if _matches_auth_error(trusted_diag):
            auth_err = ProviderAuthError(
                f"agy CLI 合并探针鉴权失败: {clean_preview}",
                provider_id=self.profile_id,
                retryable=False,
                details={
                    "probe_stage": "roundtrip",
                    "probe_failure_kind": "auth_failed",
                    "returncode": probe_res.returncode,
                },
            )
            self._record_probe_backoff(probe_key, auth_err)
            raise auth_err

        # 2. 次优识别限流或临时服务故障（写退避，支持退避后自动复验恢复，不误记为协议失效）
        if _matches_transient_error(trusted_diag):
            transient_err = ProviderUnavailableError(
                f"agy CLI 合并探针遇到限流或临时服务故障: {clean_preview}",
                provider_id=self.profile_id,
                retryable=True,
                details={
                    "probe_stage": "roundtrip",
                    "probe_failure_kind": "transient_or_rate_limit",
                    "returncode": probe_res.returncode,
                },
            )
            self._record_probe_backoff(probe_key, transient_err)
            raise transient_err

        # 3. 判定协议失效（empty prompt / 非零退出 / 缺成功终态 result / 精确随机标记不符）
        if any(marker in lowered_trusted_diag for marker in _EMPTY_PROMPT_MARKERS):
            raise ProviderUnavailableError(
                f"agy CLI 合并探针协议失效（报告 empty prompt）: {clean_preview}",
                provider_id=self.profile_id,
                retryable=False,
                details={
                    "probe_stage": "roundtrip",
                    "probe_failure_kind": "protocol_invalid",
                    "reason": "empty_prompt",
                },
            )

        if probe_res.returncode != 0:
            raise ProviderUnavailableError(
                f"agy CLI 合并探针异常退出（退出码 {probe_res.returncode}）: {clean_preview}",
                provider_id=self.profile_id,
                retryable=False,
                details={
                    "probe_stage": "roundtrip",
                    "probe_failure_kind": "protocol_invalid",
                    "returncode": probe_res.returncode,
                },
            )

        has_explicit_success_status = (
            probe_res.result_status is not None
            and probe_res.result_status in _SUCCESS_RESULT_STATUSES
        )
        if not probe_res.has_result_event or probe_res.result_is_error or not has_explicit_success_status:
            if not probe_res.has_result_event:
                reason = "missing_result_event"
            elif probe_res.result_is_error:
                reason = "failed_result_event"
            else:
                reason = "missing_result_status"
            raise ProviderUnavailableError(
                "agy CLI 合并探针协议失效：未收到明确成功终态 result 事件",
                provider_id=self.profile_id,
                retryable=False,
                details={
                    "probe_stage": "roundtrip",
                    "probe_failure_kind": "protocol_invalid",
                    "reason": reason,
                    "result_status": probe_res.result_status,
                },
            )

        if probe_res.text.strip() != nonce:
            raise ProviderUnavailableError(
                "agy CLI 合并探针协议失效：终态 result 未精确回传合成随机标记",
                provider_id=self.profile_id,
                retryable=False,
                details={
                    "probe_stage": "roundtrip",
                    "probe_failure_kind": "protocol_invalid",
                    "reason": "nonce_mismatch",
                },
            )

        # 4. 判定隔离失效或缺少可独立确认的隔离生效证据（严格 Fail-Closed）
        if probe_res.isolation_effective is False or probe_res.saw_external_mcp_call or canary_created:
            raise ProviderUnavailableError(
                "agy CLI 合并探针隔离失效：--settings 隔离策略未生效、合成文件被写入或发生外部 MCP 调用",
                provider_id=self.profile_id,
                retryable=False,
                details={
                    "probe_stage": "roundtrip",
                    "probe_failure_kind": "isolation_ineffective",
                    "isolation_effective": probe_res.isolation_effective,
                    "saw_external_mcp_call": probe_res.saw_external_mcp_call,
                    "canary_created": canary_created,
                },
            )

        has_isolation_evidence = (
            probe_res.isolation_effective is True or probe_res.observed_policy_deny_evidence
        )
        if not has_isolation_evidence:
            raise ProviderUnavailableError(
                "agy CLI 合并探针缺少可独立确认的隔离生效证据，拒绝放行业务请求",
                provider_id=self.profile_id,
                retryable=False,
                details={
                    "probe_stage": "roundtrip",
                    "probe_failure_kind": "isolation_unverified",
                    "isolation_effective": probe_res.isolation_effective,
                    "observed_policy_deny_evidence": probe_res.observed_policy_deny_evidence,
                },
            )

        # 全部验真通过：缓存当前 (CLI 指纹, 隔离配置) 组合并清空历史退避
        self._verified_probe_keys.add(probe_key)
        self._probe_backoff.pop(probe_key, None)

    async def _ensure_isolation_gate_verified(
        self,
        cmd_prefix: tuple[str, ...],
        config_hash: str,
        *,
        has_attachments: bool,
        model: str | None,
        deadline: float,
        total_timeout_sec: float,
    ) -> None:
        """确保当前「CLI 指纹 + 隔离配置」组合已通过 M4 强制隔离门禁（并发首调共用单次探针）。

        做什么：
            1. 命中 `_verified_probe_keys` 直接放行；
            2. 命中有效退避窗口直接重抛脱敏异常，到期后允许复验；
            3. 未验真时复用或创建后台单次探针 `Task`，调用方通过 `asyncio.shield` 与本次请求
               剩余超时预算等待——单个等待者取消或超时不影响同批其他等待者继续等待该探针。
        """
        cli_fingerprint = self._compute_cli_fingerprint(cmd_prefix)
        probe_key = (cli_fingerprint, config_hash)

        if probe_key in self._verified_probe_keys:
            return

        backoff = self._probe_backoff.get(probe_key)
        if backoff is not None:
            if time.monotonic() < backoff.retry_after_monotonic:
                raise backoff.error
            self._probe_backoff.pop(probe_key, None)

        probe_task = self._inflight_probes.get(probe_key)
        if probe_task is None or probe_task.done():
            probe_task = asyncio.create_task(
                self._run_combined_probe(
                    probe_key,
                    cmd_prefix,
                    has_attachments=has_attachments,
                    model=model,
                )
            )
            self._inflight_probes[probe_key] = probe_task

            def _cleanup_inflight(done_task: asyncio.Task[None]) -> None:
                if self._inflight_probes.get(probe_key) is done_task:
                    self._inflight_probes.pop(probe_key, None)
                # 吸收孤立后台任务未消费异常，避免事件循环打印 "Task exception was never retrieved"
                if not done_task.cancelled():
                    try:
                        done_task.exception()
                    except Exception:
                        pass

            probe_task.add_done_callback(_cleanup_inflight)

        remaining = self._remaining_timeout(deadline, total_timeout_sec)
        try:
            await asyncio.wait_for(asyncio.shield(probe_task), timeout=remaining)
        except TimeoutError as exc:
            raise ProviderTimeoutError(
                f"等待 agy CLI 隔离门禁探针超出请求总超时预算 {total_timeout_sec}s"
                f"（profile_id={self.profile_id}）",
                provider_id=self.profile_id,
                retryable=True,
                details={"timeout_sec": total_timeout_sec, "probe_wait_timeout": True},
            ) from exc

    async def generate(
        self,
        request: LLMGenerateRequest[TModel],
        on_stream_event: StreamEventCallback | None = None,
    ) -> LLMResponse[TModel]:
        """执行异步模型生成并返回强类型 `LLMResponse[TModel]`。

        做什么：
            1. 依据正交规则判定是否启用 M4 强制隔离门禁（`messages` 非空或 `force_disable_mcp=True`）；
            2. 若门禁启用，强制关闭外部 MCP 并压制 `allow_mcp_tools_default=True`，在发送任何
               业务上下文前执行/复用「CLI 指纹 + 隔离配置」合并探针（共享本次请求总超时预算）；
            3. 准备按任务隔离的稳定 `cwd`，按需将图像物化至步级目录并在 `finally` 精准清理；
            4. 统一经 `stdin` NDJSON 执行首轮调用；若结构化/信封校验失败且开启 `enable_schema_fallback`，
               清掉 `conversation_id`（增量首轮时从裁剪后完整历史重编全量提示词）并用剩余超时预算
               执行 `--json-schema` 兜底重试；
            5. 返回完整标准化 `LLMResponse[TModel]`（含 `model_used`、`tool_mode_used`、`image_count_sent`）。
        """
        t0 = time.perf_counter()
        cmd_prefix = self._resolve_command_prefix()

        effective_timeout = (
            request.timeout_sec if request.timeout_sec is not None else self._profile.timeout_sec
        )
        deadline = time.monotonic() + effective_timeout
        effective_effort: EffortLevel = request.effort
        effective_model = (
            request.model_override if request.model_override is not None else self._profile.model
        )

        is_m4_multiturn = bool(request.messages)
        requires_isolation_gate = bool(is_m4_multiturn or request.force_disable_mcp)
        effective_allow_mcp = (
            False
            if requires_isolation_gate
            else bool(request.allow_mcp_tools or self._profile.allow_mcp_tools_default)
        )

        all_images = _collect_all_images(request.messages, request.images)
        has_attachments = bool(all_images)

        if requires_isolation_gate:
            config_hash = self._build_isolation_policy_fingerprint(
                has_attachments=has_attachments,
            )
            await self._ensure_isolation_gate_verified(
                cmd_prefix,
                config_hash,
                has_attachments=has_attachments,
                model=effective_model,
                deadline=deadline,
                total_timeout_sec=effective_timeout,
            )

        # 按任务隔离稳定 cwd：M4 或带附件请求若未显式指定 task_id，自动派生请求级 task_id 防并发互相覆写
        ws_scope = request.workspace_scope
        ws_task_id = request.task_id
        if (is_m4_multiturn or has_attachments or request.force_disable_mcp) and ws_task_id is None:
            ws_task_id = f"req_{uuid.uuid4().hex[:12]}"

        ws = self._workspace_builder.prepare(
            request.role_tier,
            request.system_prompt,
            self._profile.prompt_injection_mode,
            allow_mcp_tools=effective_allow_mcp,
            has_attachments=has_attachments,
            workspace_scope=ws_scope,
            task_id=ws_task_id,
        )

        staged: StagedAttachments | None = None
        settings_file: Path | None = None
        settings_is_ephemeral = False
        try:
            image_ref_map: dict[str, str] = {}
            if all_images:
                staged = self._workspace_builder.stage_attachments(
                    ws.cwd,
                    all_images,
                    isolate_outside_cwd=requires_isolation_gate,
                )
                image_ref_map = staged.image_ref_map

            if requires_isolation_gate:
                settings_file, _, settings_is_ephemeral = self._write_isolation_settings_file(
                    has_attachments=has_attachments,
                    deny_cwd=ws.cwd if has_attachments else None,
                    allowed_read_files=staged.staged_files if staged is not None else (),
                )

            use_envelope = bool(request.tools or request.tool_mode_override == "json_envelope")
            use_incremental = bool(
                is_m4_multiturn
                and request.conversation_id
                and request.confirmed_message_count is not None
                and 0 < request.confirmed_message_count < len(request.messages)
            )

            if is_m4_multiturn:
                if use_incremental:
                    assert request.confirmed_message_count is not None
                    first_prompt = self._compose_incremental_m4_prompt(
                        messages=request.messages,
                        confirmed_count=request.confirmed_message_count,
                        extra_images=request.images,
                        image_ref_map=image_ref_map,
                        use_envelope=use_envelope,
                        tools=request.tools,
                        response_model=request.response_model,
                    )
                else:
                    first_prompt = self._compose_full_m4_prompt(
                        ws=ws,
                        messages=request.messages,
                        extra_images=request.images,
                        image_ref_map=image_ref_map,
                        use_envelope=use_envelope,
                        tools=request.tools,
                        response_model=request.response_model,
                    )
            else:
                if use_envelope:
                    base_prompt = f"{ws.prompt_prefix}{request.prompt}" if ws.prompt_prefix else request.prompt
                    img_block = self._format_extra_images_block((), request.images, image_ref_map)
                    parts = [base_prompt]
                    if img_block:
                        parts.append(img_block)
                    parts.append(build_envelope_instruction_block(request.tools, request.response_model))
                    first_prompt = "\n\n".join(parts)
                else:
                    first_prompt = self._compose_legacy_prompt(ws, request.prompt, request.response_model)
                    img_block = self._format_extra_images_block((), request.images, image_ref_map)
                    if img_block:
                        first_prompt = f"{first_prompt}\n\n{img_block}"

            seq_counter: list[int] = [0]
            first_remaining = self._remaining_timeout(deadline, effective_timeout)
            first_result = await self._invoke_once(
                cmd_prefix=cmd_prefix,
                cwd=ws.cwd,
                role_tier=request.role_tier,
                enable_thinking=request.enable_thinking,
                composed_prompt=first_prompt,
                effort=effective_effort,
                model=effective_model,
                conversation_id=request.conversation_id,
                allow_mcp_tools=effective_allow_mcp,
                settings_file=settings_file,
                timeout_sec=first_remaining,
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
            stop_reason: StopReasonEnum = "END_TURN"
            tool_calls: list[ToolCallDTO] = []
            parsed_model: TModel | None = None
            structured_data: dict[str, Any] | None = None

            needs_decode = use_envelope or (request.response_model is not None)
            if needs_decode:
                try:
                    stop_reason, tool_calls, parsed_model, structured_data = self._decode_step_result(
                        first_result,
                        use_envelope=use_envelope,
                        tools=request.tools,
                        response_model=request.response_model,
                    )
                except StructuredOutputError:
                    if not self._profile.enable_schema_fallback:
                        raise

                    if use_envelope:
                        fallback_schema = build_step_envelope_schema(
                            request.tools,
                            request.response_model,
                        )
                    else:
                        assert request.response_model is not None
                        fallback_schema = request.response_model.model_json_schema()

                    # 增量续聊触发 Schema 兜底时，清掉 conversation_id 的同时必须从裁剪后的完整历史重编全量提示词
                    if is_m4_multiturn and use_incremental:
                        retry_prompt = self._compose_full_m4_prompt(
                            ws=ws,
                            messages=request.messages,
                            extra_images=request.images,
                            image_ref_map=image_ref_map,
                            use_envelope=use_envelope,
                            tools=request.tools,
                            response_model=request.response_model,
                        )
                    else:
                        retry_prompt = first_prompt

                    retry_remaining = self._remaining_timeout(deadline, effective_timeout)
                    schema_file = ws.cwd / f"schema_{uuid.uuid4().hex}.json"
                    schema_file.write_text(
                        json.dumps(fallback_schema, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    fallback_result = await self._invoke_once(
                        cmd_prefix=cmd_prefix,
                        cwd=ws.cwd,
                        role_tier=request.role_tier,
                        enable_thinking=request.enable_thinking,
                        composed_prompt=retry_prompt,
                        effort=effective_effort,
                        model=effective_model,
                        conversation_id=None,
                        allow_mcp_tools=effective_allow_mcp,
                        settings_file=settings_file,
                        timeout_sec=retry_remaining,
                        schema_file=schema_file,
                        on_stream_event=on_stream_event,
                        seq_counter=seq_counter,
                    )
                    if fallback_result.returncode != 0:
                        self._raise_subprocess_error(fallback_result)

                    stop_reason, tool_calls, parsed_model, structured_data = self._decode_step_result(
                        fallback_result,
                        use_envelope=use_envelope,
                        tools=request.tools,
                        response_model=request.response_model,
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

            tool_mode_used: Literal["none", "native_function_call", "json_envelope"] = (
                "json_envelope" if use_envelope else "none"
            )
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
                tool_mode_used=tool_mode_used,
                image_count_sent=len(all_images),
                model_used=final_result.model_used,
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
                tool_calls=tool_calls,
                stop_reason=stop_reason,
            )
        finally:
            if settings_is_ephemeral and settings_file is not None:
                settings_file.unlink(missing_ok=True)
            if staged is not None:
                self._workspace_builder.cleanup_step_dir(staged.step_dir)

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
        """强制清理当前 Provider 追踪的所有后台探针任务与在途异步子进程，防止孤儿残留。"""
        probe_tasks = list(self._inflight_probes.values())
        self._inflight_probes.clear()
        for task in probe_tasks:
            if not task.done():
                task.cancel()
        for task in probe_tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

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

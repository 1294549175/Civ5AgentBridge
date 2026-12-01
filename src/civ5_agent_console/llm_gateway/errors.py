"""Civ5 多模型统一网关脱敏分层异常体系（`civ5_agent_console.llm_gateway.errors`）。

模块职责：
    定义模块 3（`llm_gateway`）统一密钥脱敏工具 `redact_secrets`、异常基类 `Civ5LlmError`
    以及 6 个语义化领域异常子类（配置非法、鉴权失败、后端不可用、调用超时、
    结构化输出校验失败、反重力 4 倍额度保护违规）。

依赖边界与关联红线（M3-R01 / M3-R02 / M3-R05）：
    - 仅允许依赖 Python 标准库（`collections.abc`、`copy`、`re`、`typing`）；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`openai`、`httpx` 或尚未实现的同级子模块；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`；
    - 所有异常在构造时强制对 `message`、`provider_id`、`details`、`raw_preview` 与
      `validation_errors` 执行密钥脱敏，确保日志、`str(exc)` 与 `to_dict()` 绝不泄露明文凭证。
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, ClassVar

REDACTED_PLACEHOLDER: str = "***REDACTED***"
DEFAULT_RAW_PREVIEW_MAX_LEN: int = 500

# 预编译脱敏正则组：按具体凭证格式到通用键值对顺序匹配，保留键名或 Bearer 前缀便于排障
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), REDACTED_PLACEHOLDER),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}"), rf"\1{REDACTED_PLACEHOLDER}"),
    (
        re.compile(
            r"(?i)((?:api[_-]?key|secret[_-]?key|access[_-]?token|private[_-]?key|authorization)"
            r"""\s*[:=]\s*["']?)[^\s"',;}]{4,}(["']?)"""
        ),
        rf"\g<1>{REDACTED_PLACEHOLDER}\g<2>",
    ),
)


def _normalize_secret_values(secret_values: Iterable[str]) -> tuple[str, ...]:
    """筛选并按长度降序去重待字面量脱敏的敏感字符串，避免短子串抢先部分替换。"""
    unique = {
        val
        for val in secret_values
        if isinstance(val, str) and len(val) >= 4
    }
    return tuple(sorted(unique, key=len, reverse=True))


def redact_secrets(text: str, secret_values: Iterable[str] = ()) -> str:
    """对文本中的显式密钥与常见凭证格式执行不可逆脱敏替换。

    做什么：
        依次将传入的真实密钥字面量及 `sk-...`、`Bearer ...`、`api_key=...` 等常见凭证
        替换为固定占位符 `REDACTED_PLACEHOLDER`。

    为什么这么做（M3-R05）：
        网关异常、子进程 stderr、HTTP 状态错误及结构化解析预览文本经常直接进入日志或 TUI，
        必须在异常构造与输出边界统一拦截明文密钥，防止环境变量或配置值意外外泄。

    参数：
        text: 原始待脱敏字符串。
        secret_values: 可选的运行期敏感明文集合（例如当前进程读取到的环境变量值）。

    返回：
        脱敏后的安全字符串。
    """
    if not text:
        return text

    sanitized = text
    for secret in _normalize_secret_values(secret_values):
        if secret in sanitized:
            sanitized = sanitized.replace(secret, REDACTED_PLACEHOLDER)

    for pattern, replacement in _SECRET_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


def _redact_value(value: Any, secret_values: tuple[str, ...]) -> Any:
    """递归脱敏字符串与嵌套容器中的敏感信息，返回全新对象而不修改原容器。"""
    if isinstance(value, str):
        return redact_secrets(value, secret_values)
    if isinstance(value, Mapping):
        return {
            (redact_secrets(key, secret_values) if isinstance(key, str) else key): _redact_value(
                item, secret_values
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(item, secret_values) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item, secret_values) for item in value)
    return value


class Civ5LlmError(Exception):
    """模块 3（LLM 网关）全部分层领域异常的统一基类。

    做什么：
        封装稳定错误码 `code`、脱敏可读描述 `message`、可选后端标识 `provider_id`、
        可重试标记 `retryable` 与脱敏上下文 `details`，并提供 `to_dict()` 快照导出。

    为什么这么做：
        遵循《模块3设计说明》快速失败与错误透明原则，让路由器、上层编排与 CLI/TUI
        能以统一结构判断错误语义（是否可重试、是否配置/鉴权/合规问题），同时保证零密钥泄露。

    参数：
        code: 非空错误码（去除首尾空白后为空时抛出 `ValueError`）。
        message: 可读错误描述（构造期强制执行 `redact_secrets`）。
        provider_id: 可选触发异常的 Profile 或后端标识（非空时同步脱敏）。
        retryable: 指示调用方或上层策略是否允许原路重试。
        details: 可选结构化上下文字典（递归脱敏并生成独立副本）。
        secret_values: 可选额外敏感明文集合，用于针对当前运行期密钥做精确遮蔽。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        provider_id: str | None = None,
        retryable: bool = False,
        details: Mapping[str, Any] | None = None,
        secret_values: Iterable[str] = (),
    ) -> None:
        normalized_code = code.strip()
        if not normalized_code:
            raise ValueError("Civ5LlmError.code 不能为空或纯空白字符串")

        normalized_secrets = _normalize_secret_values(secret_values)
        self.code: str = normalized_code
        self.message: str = redact_secrets(message, normalized_secrets)
        self.provider_id: str | None = (
            redact_secrets(provider_id, normalized_secrets) if provider_id is not None else None
        )
        self.retryable: bool = bool(retryable)
        self.details: dict[str, Any] = (
            dict(_redact_value(details, normalized_secrets)) if details is not None else {}
        )
        super().__init__(f"[{self.code}] {self.message}")

    def to_dict(self) -> dict[str, Any]:
        """导出可 JSON 序列化的脱敏异常快照字典。

        返回：
            包含 `code`、`message`、`provider_id`、`retryable` 与深拷贝 `details` 的字典。
        """
        return {
            "code": self.code,
            "message": self.message,
            "provider_id": self.provider_id,
            "retryable": self.retryable,
            "details": copy.deepcopy(self.details),
        }


class _DefaultCodedLlmError(Civ5LlmError):
    """内部辅助基类：为领域异常子类提供默认错误码与默认 `retryable` 标记。"""

    DEFAULT_CODE: ClassVar[str]
    DEFAULT_RETRYABLE: ClassVar[bool]

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        provider_id: str | None = None,
        retryable: bool | None = None,
        details: Mapping[str, Any] | None = None,
        secret_values: Iterable[str] = (),
    ) -> None:
        resolved_code = self.DEFAULT_CODE if code is None else code
        resolved_retryable = self.DEFAULT_RETRYABLE if retryable is None else retryable
        super().__init__(
            code=resolved_code,
            message=message,
            provider_id=provider_id,
            retryable=resolved_retryable,
            details=details,
            secret_values=secret_values,
        )


class LlmConfigError(_DefaultCodedLlmError):
    """网关配置文件缺失/损坏、路由目标语法非法、完整性或明文密钥落盘拦截异常。"""

    DEFAULT_CODE: ClassVar[str] = "LLM_CONFIG_INVALID"
    DEFAULT_RETRYABLE: ClassVar[bool] = False


class ProviderAuthError(_DefaultCodedLlmError):
    """API 密钥环境变量缺失、HTTP 401/403 鉴权拒绝或 CLI 登录态失效异常。"""

    DEFAULT_CODE: ClassVar[str] = "PROVIDER_AUTH_FAILED"
    DEFAULT_RETRYABLE: ClassVar[bool] = False


class ProviderUnavailableError(_DefaultCodedLlmError):
    """后端服务不可达、可执行文件缺失、网络故障或 429/5xx 限流与服务端异常。"""

    DEFAULT_CODE: ClassVar[str] = "PROVIDER_UNAVAILABLE"
    DEFAULT_RETRYABLE: ClassVar[bool] = True


class ProviderTimeoutError(_DefaultCodedLlmError):
    """LLM 子进程或 HTTP 流式响应超时异常（可由上层按策略决定是否原路重试）。"""

    DEFAULT_CODE: ClassVar[str] = "PROVIDER_TIMEOUT"
    DEFAULT_RETRYABLE: ClassVar[bool] = True


class StructuredOutputError(_DefaultCodedLlmError):
    """模型输出无法提取合法 JSON 或未通过 Pydantic v2 `response_model` 校验的异常。

    做什么：
        携带经脱敏与安全截断的模型原始输出预览 `raw_preview` 及脱敏校验错误列表
        `validation_errors`，并同步写入 `details` 便于自检与修正重试诊断。

    为什么这么做：
        先脱敏再截断可避免截断位置恰好切碎 `sk-...` 或 `Bearer ...` 导致正则失配而
        泄漏半截明文凭证。
    """

    DEFAULT_CODE: ClassVar[str] = "STRUCTURED_OUTPUT_INVALID"
    DEFAULT_RETRYABLE: ClassVar[bool] = False

    def __init__(
        self,
        message: str,
        *,
        raw_preview: str = "",
        validation_errors: Sequence[Mapping[str, Any]] = (),
        max_preview_len: int = DEFAULT_RAW_PREVIEW_MAX_LEN,
        code: str | None = None,
        provider_id: str | None = None,
        retryable: bool | None = None,
        details: Mapping[str, Any] | None = None,
        secret_values: Iterable[str] = (),
    ) -> None:
        if max_preview_len < 0:
            raise ValueError("max_preview_len 不能为负数")

        normalized_secrets = _normalize_secret_values(secret_values)
        # 必须先全量脱敏再截断，防止截断破坏密钥前缀/长度特征而泄露片段
        sanitized_preview = redact_secrets(raw_preview, normalized_secrets)
        if len(sanitized_preview) > max_preview_len:
            sanitized_preview = sanitized_preview[:max_preview_len] + "..."

        sanitized_errors: list[dict[str, Any]] = [
            dict(_redact_value(item, normalized_secrets)) for item in validation_errors
        ]

        merged_details: dict[str, Any] = dict(details) if details is not None else {}
        merged_details["raw_preview"] = sanitized_preview
        merged_details["validation_errors"] = sanitized_errors

        super().__init__(
            message=message,
            code=code,
            provider_id=provider_id,
            retryable=retryable,
            details=merged_details,
            secret_values=normalized_secrets,
        )
        self.raw_preview: str = self.details["raw_preview"]
        self.validation_errors: list[dict[str, Any]] = self.details["validation_errors"]


class QuotaProtectionViolationError(_DefaultCodedLlmError):
    """触发反重力 4 倍额度红线（`M3-R01`）的拦截异常，如配置或参数出现自定义智能体。"""

    DEFAULT_CODE: ClassVar[str] = "QUOTA_POLICY_VIOLATION"
    DEFAULT_RETRYABLE: ClassVar[bool] = False


__all__: list[str] = [
    "Civ5LlmError",
    "DEFAULT_RAW_PREVIEW_MAX_LEN",
    "LlmConfigError",
    "ProviderAuthError",
    "ProviderTimeoutError",
    "ProviderUnavailableError",
    "QuotaProtectionViolationError",
    "REDACTED_PLACEHOLDER",
    "StructuredOutputError",
    "redact_secrets",
]

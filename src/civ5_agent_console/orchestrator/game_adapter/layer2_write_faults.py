"""写通道纯核验、递归脱敏与故障/回执归一底座（Layer 2）。

提供零 I/O 写操作安全底座：高危域与零副作用前拒错误码常量、结算三态与未决追踪数据类、
显式栈纯 JSON 校验、外带 `confirm_token` 拦截、会话敏感词提取与递归脱敏、
`ConfirmRequiredDTO` / 写成功回包严格核验、标准写结果评估器工厂、写异常归一与脱敏回执构造。

依赖红线
禁止导入 `civ5_agent_console.{mcp_server,llm_gateway,cli_console}`、
`civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}`、
裸包 `mcp_server`、`llm_gateway`、`cli_console` 以及 `langgraph`、`textual`。
禁止动态导入、直接写入标准输出或直接依赖 `PIL`。
写通道禁止引入 `HighRiskGrantDTO`，禁止与授权记账或确认预览漂移比对耦合。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping, Sequence
import copy
from dataclasses import dataclass, field
from enum import Enum, StrEnum
import json
import math
import re
from typing import Any, Literal, TypeAlias

from pydantic import BaseModel, ValidationError

from civ5_agent_console.orchestrator.ports import (
    REDACTED_PLACEHOLDER,
    GameAdapterFaultError,
    redact_orchestrator_secrets,
)
from civ5_agent_console.schemas.common import ConfirmRequiredDTO
from civ5_agent_console.schemas.orchestrator import (
    CommandExecReceiptDTO,
    GameAdapterFaultDTO,
    HighRiskDomainEnum,
)

from .config import GameAdapterTransportConfig
from .layer2_state import AdapterState
from .protocol import McpOutcomeKind, McpToolCallOutcome, TModel

# 与 `HighRiskDomainEnum` 1:1 对应（当前 8 类，基数由单测锁定）。
KNOWN_HIGH_RISK_DOMAINS: frozenset[str] = frozenset(m.value for m in HighRiskDomainEnum)
"""与 `HighRiskDomainEnum` 1:1 对应的 8 类高危写操作风险域白名单。"""

# 仅纳入可证明零副作用的前置业务拒绝错误码。
# 显式排除 `LUA_RPC_ERROR` 与 `LUA_EXECUTION_ERROR`：经核对 `mcp_server/sqlite_ipc.py`
# （`_extract_lua_error_code`）与 `mcp_server/errors.py`，`LUA_RPC_ERROR` 是 Lua 返回
# `ok=false` 但无显式错误码时的兜底回退码，无法保证未产生副作用，故与 `LUA_EXECUTION_ERROR`
# 一并保守归为未决故障。
ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES: frozenset[str] = frozenset(
    {
        "INVALID_PARAMS", "UNKNOWN_TOOL", "UNIT_NOT_FOUND", "CITY_NOT_FOUND",
        "NO_MOVES_LEFT", "INSUFFICIENT_GOLD", "CANNOT_UPGRADE", "INVALID_TARGET",
    }
)
"""首发阶段可证明零副作用的前置业务拒绝错误码集合（排除 `LUA_RPC_ERROR` 与 `LUA_EXECUTION_ERROR`）。"""

_ALLOWED_SUCCESS_FIELDS: frozenset[str] = frozenset({"executed", "applied", "purchased", "adopted", "promoted"})
_CONFIRM_REQUIRED_KEYS: frozenset[str] = frozenset(
    {"requires_confirmation", "status", "tool_name", "risk_category", "confirm_token", "expires_at_epoch", "ttl_sec", "action_summary"}
)
_DEFAULT_MAX_REDACT_DEPTH: int = 64
_DEFAULT_MAX_COMPARE_DEPTH: int = 128
_UNPRINTABLE: str = "<unprintable>"
_PASSTHROUGH_EXCEPTIONS: tuple[type[BaseException], ...] = (
    asyncio.CancelledError,
    KeyboardInterrupt,
    SystemExit,
)

_JSON_WHITESPACE: frozenset[str] = frozenset((" ", "\t", "\r", "\n"))
_HORIZONTAL_WHITESPACE: frozenset[str] = frozenset((" ", "\t"))

_EXACT_SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "confirm_token", "authorization", "proxy_authorization", "cookie", "set_cookie",
        "x_api_key", "x_auth_token", "x_access_token", "api_key", "apikey", "access_token",
        "auth_token", "refresh_token", "id_token", "secret_key", "private_key",
        "token", "secret", "password", "passwd", "credential", "credentials",
    }
)
_SENSITIVE_KEY_SUFFIXES: tuple[str, ...] = (
    "_token", "_secret", "_password", "_passwd", "_api_key", "_apikey",
    "_auth", "_authorization", "_cookie", "_credential", "_credentials", "_private_key",
)
_SENSITIVE_KEY_PREFIXES: tuple[str, ...] = ("x_auth_", "x_api_", "x_token_")

_TOK_LITERAL_RE: re.Pattern[str] = re.compile(r"\btok_[0-9a-fA-F]{8,}\b")
_FAULT_CODE_WS_RE: re.Pattern[str] = re.compile(r"\s+")
_LINE_BREAK_SPLIT_RE: re.Pattern[str] = re.compile(r"(\r\n|\n|\r)")
_HTTP_HEADER_LINE_RE: re.Pattern[str] = re.compile(
    r"(?i)([ \t]*(?:authorization|proxy-authorization|cookie|set-cookie|"
    r"x-api-key|x-auth-token|x-access-token|x-[a-z0-9-]*token|"
    r"x-[a-z0-9-]*key|x-[a-z0-9-]*auth|x-[a-z0-9-]*secret)[ \t]*:[ \t]*)([^\r\n\t ][^\r\n]*)"
)
_INLINE_UNQUOTED_VAL_RE: re.Pattern[str] = re.compile(r"""(?i)(?:(?:Bearer|Basic)[ \t]+)?[^\s"',;}\]\r\n&]+""")
_INLINE_MAX_NESTED_VALUE_DEPTH: int = 8
_SINGLE_QUOTE_ESCAPES: dict[str, str] = {
    "\\": "\\",
    "'": "'",
    '"': '"',
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_HEX_DIGITS: frozenset[str] = frozenset("0123456789abcdefABCDEF")
_SINGLE_QUOTE_ENCODE_MAP: dict[str, str] = {
    "\\": "\\\\",
    "'": "\\'",
    "\b": "\\b",
    "\f": "\\f",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
}


class WriteSettlementStatus(StrEnum):
    """写通道单次指令结算的三态裁定枚举：用于区分已提交、零副作用前拒与未决故障。

    原因：调用方必须严格区分“副作用已落地”“可证明零副作用前拒”与“副作用未知需人工对账”，
    防止对未决写操作盲目自动重试导致游戏内双花。
    """

    COMMITTED = "COMMITTED"
    ZERO_SIDE_EFFECT_REJECTED = "ZERO_SIDE_EFFECT_REJECTED"
    AMBIGUOUS_FAULT = "AMBIGUOUS_FAULT"


@dataclass(frozen=True, slots=True)
class WriteSettlementVerdict:
    """写结果评估器对单次写工具回包给出的结算裁定，解耦协议核验与业务语义判定。

    顶层浅冻结。`delta_observation` 为严格原生纯 JSON `dict`，出站时由内核递归脱敏并生成新副本。
    """

    status: WriteSettlementStatus
    summary: str = ""
    delta_observation: dict[str, Any] = field(default_factory=dict)
    derived_pending_prompts: tuple[str, ...] = ()
    error_code: str | None = None
    error_message: str | None = None
    new_turn_seq: int | None = None
    invalidate_cache: bool = True


@dataclass(frozen=True, slots=True)
class UnresolvedWriteRecord:
    """写操作中途故障或被取消时的脱敏未决追踪记录（绝不存储 `confirm_token`），供对账防双花。

    原因：二发确认后断连或被取消时需保留阶段与确认位证据供人工对账，同时严禁持久化敏感令牌。
    """

    command_id: str | None
    tool_name: str
    confirmation_sent: bool
    phase: Literal["FIRST_CALL", "CONFIRM_CALL", "POST_PROCESS"]
    reason_code: str
    cancelled: bool = False


WriteOutcomeEvaluator: TypeAlias = Callable[[BaseModel, dict[str, Any]], WriteSettlementVerdict]
"""写工具成功回包业务评估器委托签名：`(validated_model, raw_payload) -> WriteSettlementVerdict`。"""


def _safe_is_type_subclass(
    cls: type[Any],
    target: type[Any] | tuple[type[Any], ...],
) -> bool:
    """基于底层 `type(obj)` 安全判定继承关系，绝不读取 `obj.__class__` 且兜底恶意元类异常。"""
    try:
        return issubclass(cls, target)
    except _PASSTHROUGH_EXCEPTIONS:
        raise
    except BaseException:
        return False


def _normalize_key_name(key: str) -> str:
    """单遍线性 O(n) 将驼峰、缩写、连字符、点号与空白变体统一归一化为小写下划线键名，供敏感键识别复用。

    原因：消除正则 `([A-Z]+)([A-Z][a-z])` 在超长全大写键上的 O(n²) 二次回溯风险，
    同时保持小写/数字->大写、大写缩写+大写小写拆词及连续非 ASCII 字母数字折叠语义完全一致。
    """
    n = len(key)
    if n == 0:
        return ""
    out: list[str] = []
    pending_sep = False
    prev_kind = 0  # 0: 非 ASCII 字母数字或起点, 1: ASCII 小写或数字, 2: ASCII 大写

    for idx, ch in enumerate(key):
        if "A" <= ch <= "Z":
            if out and (
                pending_sep
                or prev_kind == 1
                or (prev_kind == 2 and idx + 1 < n and "a" <= key[idx + 1] <= "z")
            ):
                out.append("_")
            out.append(chr(ord(ch) + 32))
            pending_sep = False
            prev_kind = 2
        elif ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            if out and pending_sep:
                out.append("_")
            out.append(ch)
            pending_sep = False
            prev_kind = 1
        else:
            if out:
                pending_sep = True
            prev_kind = 0

    return "".join(out)


def _normalize_secrets(
    secret_values: Iterable[str],
    *,
    min_length: int = 1,
) -> tuple[str, ...]:
    """单次消费可迭代对象，过滤纯空白与非原生字符串，按长度降序去重返回不可变敏感明文元组。"""
    candidates: Iterable[Any] = (secret_values,) if type(secret_values) is str else secret_values
    unique: set[str] = set()
    for item in candidates:
        if type(item) is str:
            stripped = item.strip()
            if len(stripped) >= min_length:
                unique.add(item)
                if stripped != item:
                    unique.add(stripped)
    return tuple(sorted(unique, key=len, reverse=True))


def _replace_secrets_preserving_placeholder(text: str, normalized_secrets: tuple[str, ...]) -> str:
    """在保护 `REDACTED_PLACEHOLDER` 不被极短敏感词二次误替换的前提下，逐项替换显式敏感明文。"""
    if not text or not normalized_secrets:
        return text
    sanitized = text
    for secret in normalized_secrets:
        if secret not in sanitized:
            continue
        parts = sanitized.split(REDACTED_PLACEHOLDER)
        sanitized = REDACTED_PLACEHOLDER.join(
            part.replace(secret, REDACTED_PLACEHOLDER) if (part and secret in part) else part
            for part in parts
        )
    return sanitized


def _is_ascii_alpha(ch: str) -> bool:
    """判断单字符是否为 ASCII 字母，供无引号内联键起点判定复用。"""
    return ("A" <= ch <= "Z") or ("a" <= ch <= "z")


def _is_bare_key_char(ch: str) -> bool:
    """判断单字符是否属于无引号内联键字符集 `[A-Za-z0-9_.-]`。"""
    return _is_ascii_alpha(ch) or ("0" <= ch <= "9") or ch in ("_", ".", "-")


def _scan_quoted_literal(text: str, start: int, quote: str) -> tuple[int | None, int]:
    """线性 O(n) 扫描同行业内任意长度的引号字面量，处理反斜杠转义且不跨行，避免正则回溯风险。

    返回 `(闭合结束下标或 None, 实际扫描终止下标)`，供调用方跳过已证实无闭合引号的区间。
    """
    n = len(text)
    i = start + 1
    while i < n:
        ch = text[i]
        if ch == "\\":
            if i + 1 < n and text[i + 1] not in ("\r", "\n"):
                i += 2
                continue
            return (None, i)
        if ch == quote:
            return (i + 1, i + 1)
        if ch in ("\r", "\n"):
            return (None, i)
        i += 1
    return (None, n)


def _scan_balanced_container(text: str, start: int) -> tuple[int | None, int]:
    """使用显式栈线性 O(n) 扫描起始于 `{` 或 `[` 的平衡容器范围，支持跨行与嵌套字符串转义。

    原因：避免敏感键对应 JSON 对象/数组值时仅截断首字符 `{`/`[` 导致破坏 JSON 且泄漏内部键值，
    同时杜绝递归栈溢出与 ReDoS 回溯风险。
    返回 `(闭合结束下标或 None, 实际扫描终止下标)`。
    """
    n = len(text)
    if start >= n:
        return (None, n)
    opener = text[start]
    if opener == "{":
        stack: list[str] = ["}"]
    elif opener == "[":
        stack = ["]"]
    else:
        return (None, start)

    in_quote: str | None = None
    i = start + 1
    while i < n:
        ch = text[i]
        if in_quote is not None:
            if ch == "\\":
                if i + 1 < n:
                    i += 2
                    continue
                return (None, n)
            if ch == in_quote:
                in_quote = None
            i += 1
            continue

        if ch == '"' or ch == "'":
            in_quote = ch
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch == "}" or ch == "]":
            if not stack or stack[-1] != ch:
                return (None, i)
            stack.pop()
            if not stack:
                return (i + 1, i + 1)
        i += 1
    return (None, n)


def _scan_kv_separator(
    text: str,
    pos: int,
    *,
    allow_multiline: bool,
) -> int | None:
    """线性匹配键值分隔符，命中时返回值起始下标，否则返回 `None`。

    原因：
    - `allow_multiline=True`（引号键，如 JSON/字典字面量）：分隔符两侧允许 4 种 JSON 空白（空格、制表符、回车、换行），
      避免多行 JSON 漏脱敏；
    - `allow_multiline=False`（无引号裸键，如 HTTP 头与普通日志）：分隔符两侧仅允许水平空白（空格、制表符），
      绝不跨越 `\\r`/`\\n`，且分隔符后若直接到达行尾或文本末尾视为该键空值并返回 `None`，避免误吞下一行正常内容。
    """
    ws = _JSON_WHITESPACE if allow_multiline else _HORIZONTAL_WHITESPACE
    n = len(text)
    i = pos
    while i < n and text[i] in ws:
        i += 1
    if i >= n or text[i] not in (":", "="):
        return None
    i += 1
    while i < n and text[i] in ws:
        i += 1
    if not allow_multiline and (i >= n or text[i] in ("\r", "\n")):
        return None
    return i


def _decode_double_quoted_key(raw_quoted: str) -> str:
    """使用 `json.loads` 解码双引号内联键（含 `\\t`/`\\uXXXX` 等 JSON 转义），非法时安全回退去引号原文。"""
    try:
        decoded = json.loads(raw_quoted)
    except ValueError:
        return raw_quoted[1:-1]
    return decoded if type(decoded) is str else raw_quoted[1:-1]


def _decode_single_quoted_key(raw_inner: str) -> str:
    """线性解码单引号内联键中的常见转义与 `\\uXXXX`，保持与 JSON 双引号键同源的敏感键识别能力。"""
    if "\\" not in raw_inner:
        return raw_inner
    parts: list[str] = []
    n = len(raw_inner)
    i = 0
    while i < n:
        ch = raw_inner[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw_inner[i + 1]
            mapped = _SINGLE_QUOTE_ESCAPES.get(nxt)
            if mapped is not None:
                parts.append(mapped)
                i += 2
                continue
            if nxt == "u" and i + 6 <= n:
                hex_part = raw_inner[i + 2 : i + 6]
                if all(c in _HEX_DIGITS for c in hex_part):
                    parts.append(chr(int(hex_part, 16)))
                    i += 6
                    continue
        parts.append(ch)
        i += 1
    return "".join(parts)


def _encode_single_quoted_inner(text: str) -> str:
    """将脱敏后的单引号字符串内容重新转义反斜杠、单引号及控制空白，保持单引号字面量结构无损。"""
    return "".join(_SINGLE_QUOTE_ENCODE_MAP.get(ch, ch) for ch in text)


def _redact_double_quoted_literal(
    raw_literal: str,
    normalized_secrets: tuple[str, ...],
    depth: int,
) -> str:
    """对完整双引号字面量执行 JSON 解码 -> 统一纯文本脱敏 -> JSON 重编码，超深时 Fail-Closed 占位。

    原因：复用统一纯文本脱敏管线消除引号内跳过 HTTP 敏感头规则的分叉，且达到嵌套深度上限时
    强制返回带双引号的脱敏占位符（严禁原样放行），防止深层凭据 Fail-Open 泄漏并保持外层合法 JSON。
    """
    if len(raw_literal) < 2:
        return raw_literal
    if depth >= _INLINE_MAX_NESTED_VALUE_DEPTH:
        return f'"{REDACTED_PLACEHOLDER}"'
    try:
        decoded = json.loads(raw_literal)
    except ValueError:
        raw_inner = raw_literal[1:-1]
        redacted_inner = _redact_plain_text_with_secrets(
            raw_inner,
            normalized_secrets,
            _depth=depth + 1,
        )
        return f'"{redacted_inner}"' if redacted_inner != raw_inner else raw_literal
    if type(decoded) is not str:
        return raw_literal
    redacted_inner = _redact_plain_text_with_secrets(
        decoded,
        normalized_secrets,
        _depth=depth + 1,
    )
    if redacted_inner == decoded:
        return raw_literal
    return json.dumps(redacted_inner, ensure_ascii=False)


def _redact_single_quoted_literal(
    raw_literal: str,
    normalized_secrets: tuple[str, ...],
    depth: int,
) -> str:
    """对完整单引号字面量执行转义解码 -> 统一纯文本脱敏 -> 单引号重转义，超深时 Fail-Closed 占位。

    原因：使单引号字面量与双引号字面量共享同一套完整纯文本脱敏管线及超深 Fail-Closed 语义，
    同时无变化时保持原始转义形式无损且不破坏外层单引号边界。
    """
    if len(raw_literal) < 2:
        return raw_literal
    if depth >= _INLINE_MAX_NESTED_VALUE_DEPTH:
        return f"'{REDACTED_PLACEHOLDER}'"
    raw_inner = raw_literal[1:-1]
    decoded = _decode_single_quoted_key(raw_inner)
    redacted_inner = _redact_plain_text_with_secrets(
        decoded,
        normalized_secrets,
        _depth=depth + 1,
    )
    if redacted_inner == decoded:
        return raw_literal
    return f"'{_encode_single_quoted_inner(redacted_inner)}'"


def _redact_inline_sensitive_kv(
    text: str,
    *,
    normalized_secrets: tuple[str, ...] = (),
    _depth: int = 0,
) -> str:
    """线性 O(n) 扫描任意长度的引号/无引号内联键值对，解码键名后复用 `_is_sensitive_write_key` 脱敏。

    原因：彻底消除正则长度截断（如超过 64 字符的键）与未解码 JSON 转义（如 `\\t`/`\\uXXXX`）导致的漏脱敏，
    同时保证零 ReDoS 回溯风险，且非敏感键的引号/值不会吞掉后续敏感键。
    """
    if not text or (":" not in text and "=" not in text and '"' not in text and "'" not in text):
        return text
    out_parts: list[str] = []
    emit_pos = 0
    i = 0
    n = len(text)
    no_close_dq_until = -1
    no_close_sq_until = -1

    while i < n:
        ch = text[i]
        key_end: int | None = None
        decoded_key: str | None = None
        key_quote: str | None = None
        left_boundary_ok = i == 0 or not _is_bare_key_char(text[i - 1])

        if (ch == '"' or ch == "'") and left_boundary_ok:
            no_close_until = no_close_dq_until if ch == '"' else no_close_sq_until
            if i >= no_close_until:
                q_end, scan_stop = _scan_quoted_literal(text, i, ch)
                if q_end is None:
                    if ch == '"':
                        no_close_dq_until = scan_stop
                    else:
                        no_close_sq_until = scan_stop
                    i += 1
                    continue
                val_start = _scan_kv_separator(text, q_end, allow_multiline=True)
                if val_start is None:
                    # 独立完整引号字面量（如 JSON 数组字符串元素）：整体按字面量脱敏并推进至闭合引号后，
                    # 防止将其内部文本误当作外层文本扫描而破坏外层 JSON 数组/对象结构
                    raw_literal = text[i:q_end]
                    redacted_literal = (
                        _redact_double_quoted_literal(raw_literal, normalized_secrets, _depth)
                        if ch == '"'
                        else _redact_single_quoted_literal(raw_literal, normalized_secrets, _depth)
                    )
                    if redacted_literal != raw_literal:
                        out_parts.append(text[emit_pos:i])
                        out_parts.append(redacted_literal)
                        emit_pos = q_end
                    i = q_end
                    continue
                key_end = q_end
                key_quote = ch
                decoded_key = (
                    _decode_double_quoted_key(text[i:q_end])
                    if ch == '"'
                    else _decode_single_quoted_key(text[i + 1 : q_end - 1])
                )
            else:
                i += 1
                continue
        elif _is_ascii_alpha(ch) and left_boundary_ok:
            j = i + 1
            while j < n and _is_bare_key_char(text[j]):
                j += 1
            val_start = _scan_kv_separator(text, j, allow_multiline=False)
            if val_start is None:
                i = j
                continue
            key_end = j
            decoded_key = text[i:j]
        else:
            i += 1
            continue

        assert key_end is not None and decoded_key is not None
        if not decoded_key or not _is_sensitive_write_key(decoded_key):
            # 非敏感键：仅当紧跟完整引号值且其后不再接 `:`/`=`（排除如 `msg: "sessionToken": "..."` 的嵌套键）时，
            # 按需对其内部内联键值对脱敏并消费到闭合引号后，防止闭合引号干扰后续键扫描
            if val_start < n and text[val_start] in ('"', "'"):
                v_quote = text[val_start]
                v_no_close = no_close_dq_until if v_quote == '"' else no_close_sq_until
                if val_start >= v_no_close:
                    v_end, v_stop = _scan_quoted_literal(text, val_start, v_quote)
                    if v_end is not None:
                        if _scan_kv_separator(text, v_end, allow_multiline=True) is None:
                            raw_literal = text[val_start:v_end]
                            redacted_literal = (
                                _redact_double_quoted_literal(raw_literal, normalized_secrets, _depth)
                                if v_quote == '"'
                                else _redact_single_quoted_literal(raw_literal, normalized_secrets, _depth)
                            )
                            if redacted_literal != raw_literal:
                                out_parts.append(text[emit_pos:val_start])
                                out_parts.append(redacted_literal)
                                emit_pos = v_end
                            i = v_end
                            continue
                    else:
                        if v_quote == '"':
                            no_close_dq_until = v_stop
                        else:
                            no_close_sq_until = v_stop
            i = val_start
            continue

        # 敏感键：按值首字符分类整值脱敏（平衡容器 `{...}`/`[...]`、引号字面量或无引号标量）
        quoted_placeholder = (
            f"{key_quote}{REDACTED_PLACEHOLDER}{key_quote}"
            if key_quote is not None
            else REDACTED_PLACEHOLDER
        )
        if val_start < n and text[val_start] in ("{", "["):
            c_end, _ = _scan_balanced_container(text, val_start)
            out_parts.append(text[emit_pos:val_start])
            out_parts.append(quoted_placeholder)
            # 容器闭合则消费整个容器；未闭合（截断/畸形文本）则保守遮盖至末尾并终止扫描，确保零泄漏与严格 O(n)
            next_pos = c_end if c_end is not None else n
            emit_pos = next_pos
            i = next_pos
            continue

        if val_start < n and text[val_start] in ('"', "'"):
            v_quote = text[val_start]
            v_no_close = no_close_dq_until if v_quote == '"' else no_close_sq_until
            line_scan_start = val_start + 1
            if val_start >= v_no_close:
                v_end, v_stop = _scan_quoted_literal(text, val_start, v_quote)
                if v_end is not None:
                    out_parts.append(text[emit_pos:val_start])
                    out_parts.append(f"{v_quote}{REDACTED_PLACEHOLDER}{v_quote}")
                    emit_pos = v_end
                    i = v_end
                    continue
                if v_quote == '"':
                    no_close_dq_until = v_stop
                else:
                    no_close_sq_until = v_stop
                line_scan_start = v_stop
            # 未闭合引号：不落入无引号分支，线性扫描至当前行尾并保守遮盖，避免截断引号值明文泄漏
            line_end = line_scan_start
            while line_end < n and text[line_end] not in ("\r", "\n"):
                line_end += 1
            out_parts.append(text[emit_pos:val_start])
            out_parts.append(f"{v_quote}{REDACTED_PLACEHOLDER}{v_quote}")
            emit_pos = line_end
            i = line_end
            continue

        uq_match = _INLINE_UNQUOTED_VAL_RE.match(text, val_start)
        if uq_match is not None:
            out_parts.append(text[emit_pos:val_start])
            out_parts.append(quoted_placeholder)
            emit_pos = uq_match.end()
            i = uq_match.end()
            continue

        i = val_start

    if emit_pos == 0:
        return text
    out_parts.append(text[emit_pos:])
    return "".join(out_parts)


def _merge_normalized_secrets(*groups: tuple[str, ...]) -> tuple[str, ...]:
    """合并多组已归一化敏感词并按长度降序去重，防止短子串抢先部分替换导致长凭据残留。"""
    merged: set[str] = set()
    for group in groups:
        merged.update(group)
    return tuple(sorted(merged, key=len, reverse=True))


def _is_sensitive_write_key(key: str) -> bool:
    """判断原生字符串键名（含 camelCase/kebab-case 变体）是否属于凭据/令牌类敏感键。"""
    normalized = _normalize_key_name(key)
    if not normalized:
        return False
    return (
        normalized in _EXACT_SENSITIVE_KEYS
        or any(normalized.endswith(s) for s in _SENSITIVE_KEY_SUFFIXES)
        or any(normalized.startswith(p) for p in _SENSITIVE_KEY_PREFIXES)
    )


def _extract_safe_text(value: Any) -> tuple[str, bool]:
    """安全提取待脱敏文本并返回 `(文本, 是否内部安全占位符)`，严禁对不受信任对象盲调 `__repr__`/`__str__`。"""
    if value is None:
        return ("", True)
    vt = type(value)
    if vt is str:
        return (value, False)
    if vt is bool or vt is int:
        try:
            return (str(value), False)
        except _PASSTHROUGH_EXCEPTIONS:
            raise
        except Exception:
            return (_UNPRINTABLE, True)
    if vt is float:
        if not math.isfinite(value):
            return ("<non-finite-float>", True)
        try:
            return (str(value), False)
        except _PASSTHROUGH_EXCEPTIONS:
            raise
        except Exception:
            return (_UNPRINTABLE, True)
    if vt is bytes or vt is bytearray:
        return (bytes(value).decode("utf-8", errors="replace"), False)
    if _safe_is_type_subclass(vt, StrEnum):
        try:
            raw_val = value.value
        except _PASSTHROUGH_EXCEPTIONS:
            raise
        except BaseException:
            return (_UNPRINTABLE, True)
        return (raw_val, False) if type(raw_val) is str else (_UNPRINTABLE, True)
    if _safe_is_type_subclass(vt, BaseException):
        try:
            rendered = str(value)
        except _PASSTHROUGH_EXCEPTIONS:
            raise
        except BaseException:
            return (_UNPRINTABLE, True)
        return (rendered, False) if type(rendered) is str else (_UNPRINTABLE, True)
    return (_UNPRINTABLE, True)


def _safe_text(value: Any) -> str:
    """安全提取待脱敏文本，严禁对不受信任对象盲调 `__repr__`/`__str__`，并兜底恶意异常 `__str__`。"""
    return _extract_safe_text(value)[0]


def _safe_finite_float(value: Any) -> float | None:
    """安全将原生 `int`/`float` 转为有限浮点数；对非数值、超大整数溢出或 NaN/Inf 返回 `None`。"""
    vt = type(value)
    if vt is not int and vt is not float:
        return None
    try:
        numeric = float(value)
    except (OverflowError, ValueError, TypeError):
        return None
    if not math.isfinite(numeric):
        return None
    return numeric


def _extract_candidate_tokens(reply: Any) -> tuple[str, ...]:
    """在任何载荷/类型校验前静默抽取回包中的候选 `confirm_token`（含短令牌与变体键），防止报错泄密。"""
    if type(reply) is not McpToolCallOutcome:
        return ()
    found: list[str] = []
    raw_payload = reply.raw_payload
    if type(raw_payload) is dict:
        for k, v in list(raw_payload.items()):
            if type(k) is str and _normalize_key_name(k) == "confirm_token" and type(v) is str and v.strip():
                found.append(v)
    for obj in (reply.confirm_required, reply.model):
        if type(obj) is ConfirmRequiredDTO:
            obj_dict = object.__getattribute__(obj, "__dict__")
            tok = obj_dict.get("confirm_token")
            if type(tok) is str and tok.strip():
                found.append(tok)
    return tuple(found)


def _safe_outcome_kind(reply: Any) -> str | None:
    """安全提取 `McpToolCallOutcome.kind`，仅放行原生 `McpOutcomeKind` 枚举值。"""
    if type(reply) is not McpToolCallOutcome:
        return None
    return reply.kind.value if (type(reply.kind) is McpOutcomeKind and type(reply.kind.value) is str) else "<invalid>"


def _reject_json_constant(constant: str) -> Any:
    """拒绝非标准 JSON 常量（`NaN`/`Infinity`/`-Infinity`），触发文本扫描安全回退。"""
    raise ValueError(f"unsupported json constant: {constant}")


def _strict_no_dup_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """严格拒绝重复键的 JSON 对象构造钩子，防止 `json.loads` 静默丢键导致漏脱敏。"""
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate json key")
        obj[key] = value
    return obj


def _try_strict_json_container_loads(text: str) -> dict[str, Any] | list[Any] | None:
    """尝试以无重复键且拒绝非标准常量的严格模式解析整段 JSON 对象/数组；失败返回 `None`。"""
    stripped = text.strip()
    if not stripped or stripped[0] not in ("{", "["):
        return None
    try:
        parsed = json.loads(
            stripped,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_strict_no_dup_object_pairs,
        )
    except (ValueError, RecursionError, TypeError):
        return None
    pt = type(parsed)
    if pt is dict or pt is list:
        return parsed
    return None


def _redact_http_header_lines(text: str) -> str:
    """按 LF/CRLF/单独 CR 逐行脱敏行首敏感 HTTP 头，精确保留原始换行符与引号类型。

    原因：Python 正则 `(?m)^` 不识别单独 `\\r` 换行，逐行拆分后执行整行匹配可使
    LF、CRLF 与单独 CR 行为 100% 一致且零回溯；按冒号后原值首字符保留引号类型并
    补齐闭合引号，同时遮盖整行余下内容防止分号后凭据泄漏。
    """
    if ":" not in text:
        return text
    parts = _LINE_BREAK_SPLIT_RE.split(text)
    changed = False
    for idx in range(0, len(parts), 2):
        line = parts[idx]
        if ":" not in line:
            continue
        match = _HTTP_HEADER_LINE_RE.fullmatch(line)
        if match is None:
            continue
        prefix, raw_value = match.group(1), match.group(2)
        first_ch = raw_value[0]
        if first_ch == '"':
            replacement = f'{prefix}"{REDACTED_PLACEHOLDER}"'
        elif first_ch == "'":
            replacement = f"{prefix}'{REDACTED_PLACEHOLDER}'"
        else:
            replacement = f"{prefix}{REDACTED_PLACEHOLDER}"
        if replacement != line:
            parts[idx] = replacement
            changed = True
    return "".join(parts) if changed else text


def _redact_orchestrator_secrets_per_line(text: str) -> str:
    """按 LF/CRLF/单独 CR 逐行调用 `redact_orchestrator_secrets`，保留原始换行符且禁止跨行吞值。

    原因：上游 `ports.redact_orchestrator_secrets` 中的键值正则使用 `\\s*[:=]\\s*`，若整段传入多行文本，
    空值或纯空白值的敏感头（如 `Authorization:\\nkeep=5`）会被跨行误匹配并遮盖下一行正常内容。
    """
    if "\n" not in text and "\r" not in text:
        return redact_orchestrator_secrets(text, ())
    parts = _LINE_BREAK_SPLIT_RE.split(text)
    changed = False
    for idx in range(0, len(parts), 2):
        line = parts[idx]
        if not line:
            continue
        redacted_line = redact_orchestrator_secrets(line, ())
        if redacted_line != line:
            parts[idx] = redacted_line
            changed = True
    return "".join(parts) if changed else text


def _redact_plain_text_with_secrets(
    text: str,
    normalized_secrets: tuple[str, ...],
    *,
    _depth: int = 0,
) -> str:
    """执行统一纯文本脱敏管线：逐行 HTTP 敏感头、线性内联键值、编排器规则、`tok_` 与显式敏感词替换。

    原因：确保顶层文本与引号嵌套字面量复用同一套脱敏管线，彻底消除引号内部跳过 HTTP 敏感头规则的分叉。
    """
    if not text:
        return text
    sanitized = _redact_http_header_lines(text)
    sanitized = _redact_inline_sensitive_kv(
        sanitized,
        normalized_secrets=normalized_secrets,
        _depth=_depth,
    )
    sanitized = _redact_orchestrator_secrets_per_line(sanitized)
    sanitized = _TOK_LITERAL_RE.sub(REDACTED_PLACEHOLDER, sanitized)
    return _replace_secrets_preserving_placeholder(sanitized, normalized_secrets)


def _redact_write_text_with_secrets(
    text: Any,
    *,
    normalized_secrets: tuple[str, ...],
    _depth: int = 0,
) -> str:
    """使用预归一化敏感词集合执行写通道文本多规则脱敏（合法整段 JSON 与结构化路径恒等对齐）。

    原因：对严格无重复键且无非标准常量的合法 JSON 对象/数组直接委托结构化脱敏再序列化，
    保证文本与结构化入口在任意嵌套深度下结果 100% 恒等；非纯 JSON 或解析失败则安全回退统一文本管线。
    """
    raw, is_placeholder = _extract_safe_text(text)
    if not raw or is_placeholder:
        return raw
    if _depth == 0:
        parsed_container = _try_strict_json_container_loads(raw)
        if parsed_container is not None:
            redacted_obj = _redact_write_data_with_secrets(
                parsed_container,
                normalized_secrets=normalized_secrets,
            )
            if _strict_value_equal(redacted_obj, parsed_container):
                return raw
            try:
                return json.dumps(redacted_obj, ensure_ascii=False)
            except (ValueError, RecursionError, TypeError):
                pass
    return _redact_plain_text_with_secrets(raw, normalized_secrets, _depth=_depth)


def _redact_write_data_with_secrets(
    value: Any,
    *,
    normalized_secrets: tuple[str, ...],
    max_depth: int = _DEFAULT_MAX_REDACT_DEPTH,
) -> Any:
    """使用预归一化敏感词集合递归脱敏原生容器（严格身份判断，敏感键整值替换为占位符）。"""
    limit = max_depth if (type(max_depth) is int and max_depth >= 0) else _DEFAULT_MAX_REDACT_DEPTH
    active_ids: set[int] = set()

    def _walk(cur: Any, depth: int) -> Any:
        if cur is None:
            return None
        ct = type(cur)
        if ct is bool or ct is int:
            return cur
        if ct is float:
            return cur if math.isfinite(cur) else "<non-finite-float>"
        if ct is str or ct is bytes or ct is bytearray or _safe_is_type_subclass(ct, StrEnum):
            raw_leaf, is_placeholder = _extract_safe_text(cur)
            if not raw_leaf or is_placeholder:
                return raw_leaf
            # 容器内部（dict 值、list/tuple 元素）的字符串叶子在文本形态下已由外层引号字面量消耗 1 层深度，
            # 统一传入 _depth=1 以保证结构化、纯 JSON 与混排文本三条路径在深度上限处严格同层截断
            leaf_text_depth = 1 if depth > 0 else 0
            return _redact_plain_text_with_secrets(raw_leaf, normalized_secrets, _depth=leaf_text_depth)
        if depth >= limit:
            return "<max_depth_exceeded>"
        if ct is dict or ct is list or ct is tuple:
            oid = id(cur)
            if oid in active_ids:
                return "<circular_ref>"
            active_ids.add(oid)
            try:
                if ct is dict:
                    out: dict[str, Any] = {}
                    for rk, iv in list(cur.items()):
                        sk = (
                            _redact_plain_text_with_secrets(rk, normalized_secrets, _depth=0)
                            if type(rk) is str
                            else _UNPRINTABLE
                        )
                        if (type(rk) is str and _is_sensitive_write_key(rk)) or _is_sensitive_write_key(sk):
                            out[sk] = REDACTED_PLACEHOLDER
                        else:
                            out[sk] = _walk(iv, depth + 1)
                    return out
                return [_walk(item, depth + 1) for item in cur]
            finally:
                active_ids.remove(oid)
        return _UNPRINTABLE

    return _walk(value, 0)


def _redact_optional_tool_name(tool_name: Any, *, normalized_secrets: tuple[str, ...]) -> str | None:
    """使用完整敏感词集合预先脱敏可选工具名；输入为 `None` 或脱敏后为空白时保持 `None`。"""
    if tool_name is None:
        return None
    redacted = _redact_write_text_with_secrets(tool_name, normalized_secrets=normalized_secrets).strip()
    return redacted or None


def _safe_redact_details(details: Any, *, normalized_secrets: tuple[str, ...]) -> dict[str, Any]:
    """安全脱敏故障 `details`：仅接受 `None` 或严格原生 `dict`，对任意代理/自定义 `Mapping` 安全降级而不调 `.items()`。"""
    if details is None:
        return {}
    if type(details) is dict:
        redacted = _redact_write_data_with_secrets(details, normalized_secrets=normalized_secrets)
        return redacted if type(redacted) is dict else {}
    return {"details": _UNPRINTABLE}


class _WriteAdapterFaultError(GameAdapterFaultError):
    """写通道专用脱敏故障异常子类：跳过封版 `ports` 的跨行正则二次改写，保持与 `GameAdapterFaultError` 完全一致的只读契约。

    原因：封版 `ports.redact_orchestrator_secrets` 在 `__init__` 与 `to_dict()` 中对多行文本执行跨行 `\\s*[:=]\\s*`
    替换，会误将已逐行脱敏的空值敏感头后的下一行正常内容（如 `Authorization:\\nkeep=5`）改写为占位符；
    本子类仅由 `_build_write_fault_error` 在完成严格逐行脱敏后构造，避免二次误伤同时保留全部基类语义。
    """

    def __init__(self, fault: GameAdapterFaultDTO) -> None:
        self._fault: GameAdapterFaultDTO = fault.model_copy(deep=True)
        merged_details: dict[str, Any] = copy.deepcopy(self._fault.details)
        merged_details["confirmation_sent"] = self._fault.confirmation_sent
        if self._fault.tool_name is not None:
            merged_details["tool_name"] = self._fault.tool_name

        self._secret_values: tuple[str, ...] = ()
        self._code: str = self._fault.code
        self._message: str = self._fault.message
        self._retryable: bool = self._fault.retryable
        self._details: dict[str, Any] = merged_details
        Exception.__init__(self, f"[{self._code}] {self._message}")

    def to_dict(self) -> dict[str, Any]:
        """导出与 `GameAdapterFaultError.to_dict()` 字段完全一致的深拷贝脱敏快照，不触发跨行二次改写。"""
        return {
            "error_type": GameAdapterFaultError.__name__,
            "code": self._code,
            "message": self._message,
            "retryable": self._retryable,
            "details": copy.deepcopy(self._details),
            "confirmation_sent": self._fault.confirmation_sent,
            "fault": self._fault.model_dump(mode="json"),
        }


def _build_write_fault_error(
    *,
    code: Any,
    message: Any,
    tool_name: Any = None,
    retryable: bool = True,
    confirmation_sent: bool = False,
    details: Any = None,
    normalized_secrets: tuple[str, ...] = (),
    _details_already_redacted: bool = False,
) -> GameAdapterFaultError:
    """使用本模块严格逐行脱敏管线构造 `GameAdapterFaultError`，杜绝下游封版跨行正则二次误伤。

    原因：与 `protocol.build_adapter_fault_error` 保持完全一致的 `GameAdapterFaultDTO` 字段契约、
    故障码空白折叠与空消息兜底语义，同时全程复用本模块行边界脱敏管线。
    """
    redacted_code = _redact_write_text_with_secrets(code, normalized_secrets=normalized_secrets).strip()
    normalized_code = _FAULT_CODE_WS_RE.sub("_", redacted_code) or "GAME_ADAPTER_FAULT"
    normalized_message = _redact_write_text_with_secrets(message, normalized_secrets=normalized_secrets).strip()
    if not normalized_message:
        normalized_message = f"游戏适配器故障：{normalized_code}（底层未提供可读诊断描述）"
    safe_tool_name = _redact_optional_tool_name(tool_name, normalized_secrets=normalized_secrets)
    safe_details = (
        dict(details)
        if (_details_already_redacted and type(details) is dict)
        else _safe_redact_details(details, normalized_secrets=normalized_secrets)
    )
    dto = GameAdapterFaultDTO(
        code=normalized_code,
        message=normalized_message,
        tool_name=safe_tool_name,
        retryable=bool(retryable),
        confirmation_sent=bool(confirmation_sent),
        details=safe_details,
    )
    return _WriteAdapterFaultError(dto)


def _safe_typed_hash_key(key: Any) -> tuple[type[Any], Any] | None:
    """为字典键/集合元素生成带严格类型身份的哈希键，杜绝 `1 == True` 碰撞与不受信任 `__hash__`/`__eq__`。"""
    kt = type(key)
    if key is None or kt is bool or kt is int or kt is str or kt is bytes:
        return (kt, key)
    if kt is float:
        return (kt, key) if math.isfinite(key) else None
    if _safe_is_type_subclass(kt, Enum):
        return (kt, key)
    return None


def _strict_value_equal(left: Any, right: Any, *, max_depth: int = _DEFAULT_MAX_COMPARE_DEPTH) -> bool:
    """显式迭代严格结构相等比较器：按类型身份逐字段核对模型与容器，绝不放行 `1 == True` 或盲调未知 `__eq__`。"""
    if type(max_depth) is not int or max_depth < 0:
        return False
    active_pairs: set[tuple[int, int]] = set()
    stack: list[tuple[bool, Any, Any, int]] = [(False, left, right, 0)]

    while stack:
        is_exit, a, b, depth = stack.pop()
        if is_exit:
            active_pairs.remove((a, b))
            continue

        ta = type(a)
        tb = type(b)
        if ta is not tb:
            return False

        if a is None:
            continue
        if ta is bool:
            if a is not b:
                return False
            continue
        if ta is int or ta is str or ta is bytes:
            if a != b:
                return False
            continue
        if ta is float:
            if not (math.isfinite(a) and math.isfinite(b) and a == b):
                return False
            continue
        if _safe_is_type_subclass(ta, Enum):
            if a is not b:
                return False
            continue

        if depth >= max_depth:
            return False

        pair_id = (id(a), id(b))
        if pair_id in active_pairs:
            return False

        if ta is list or ta is tuple:
            if len(a) != len(b):
                return False
            active_pairs.add(pair_id)
            stack.append((True, pair_id[0], pair_id[1], depth))
            for idx in range(len(a) - 1, -1, -1):
                stack.append((False, a[idx], b[idx], depth + 1))
            continue

        if ta is dict:
            if len(a) != len(b):
                return False
            a_items = list(a.items())
            b_items = list(b.items())
            b_map: dict[tuple[type[Any], Any], Any] = {}
            for bk, bv in b_items:
                typed_bk = _safe_typed_hash_key(bk)
                if typed_bk is None or typed_bk in b_map:
                    return False
                b_map[typed_bk] = bv
            active_pairs.add(pair_id)
            stack.append((True, pair_id[0], pair_id[1], depth))
            for ak, av in reversed(a_items):
                typed_ak = _safe_typed_hash_key(ak)
                if typed_ak is None or typed_ak not in b_map:
                    return False
                stack.append((False, av, b_map[typed_ak], depth + 1))
            continue

        if ta is set or ta is frozenset:
            if len(a) != len(b):
                return False
            a_keys: set[tuple[type[Any], Any]] = set()
            b_keys: set[tuple[type[Any], Any]] = set()
            for item in a:
                tk = _safe_typed_hash_key(item)
                if tk is None:
                    return False
                a_keys.add(tk)
            for item in b:
                tk = _safe_typed_hash_key(item)
                if tk is None:
                    return False
                b_keys.add(tk)
            if a_keys != b_keys:
                return False
            continue

        if _safe_is_type_subclass(ta, BaseModel):
            a_dict = object.__getattribute__(a, "__dict__")
            b_dict = object.__getattribute__(b, "__dict__")
            a_extra = object.__getattribute__(a, "__pydantic_extra__")
            b_extra = object.__getattribute__(b, "__pydantic_extra__")
            if type(a_dict) is not dict or type(b_dict) is not dict:
                return False

            a_has_extra = a_extra is not None and len(a_extra) > 0 if type(a_extra) is dict else (a_extra is not None)
            b_has_extra = b_extra is not None and len(b_extra) > 0 if type(b_extra) is dict else (b_extra is not None)
            if a_has_extra != b_has_extra:
                return False
            if a_has_extra and (type(a_extra) is not dict or type(b_extra) is not dict):
                return False

            active_pairs.add(pair_id)
            stack.append((True, pair_id[0], pair_id[1], depth))
            if a_has_extra:
                stack.append((False, a_extra, b_extra, depth + 1))
            for fname in reversed(tuple(ta.model_fields.keys())):
                in_a = fname in a_dict
                in_b = fname in b_dict
                if in_a != in_b:
                    return False
                if in_a:
                    stack.append((False, a_dict[fname], b_dict[fname], depth + 1))
            continue

        return False

    return True


def _validate_trusted_command_id(command_id: Any, *, normalized_secrets: tuple[str, ...] = ()) -> str:
    """严格校验回执 `command_id` 可信边界：保留原值绝不静默改写，命中空白或敏感规则时直接拒绝。"""
    if type(command_id) is not str:
        raise ValueError("command_id 非法或包含敏感明文")
    if not command_id or command_id.strip() != command_id:
        raise ValueError("command_id 非法或包含敏感明文")
    if _redact_write_text_with_secrets(command_id, normalized_secrets=normalized_secrets) != command_id:
        raise ValueError("command_id 非法或包含敏感明文")
    return command_id


def ensure_pure_json_payload(value: Any, *, max_depth: int = 128) -> None:
    """使用显式迭代栈校验载荷为纯 JSON 结构，区分循环引用与合法 DAG 并阻断子类/恶意对象绕过。

    原因：写回包必须先经零副作用纯 JSON 核验，防止 `model_construct` 绕过、恶意魔术方法或栈溢出；
    诊断路径使用安全占位 `$[<key>]`，从根源杜绝经报错路径回显不受信任的原始字典键名。
    """
    if type(max_depth) is not int or max_depth < 0:
        raise ValueError("max_depth 必须为非负整数")
    active_ids: set[int] = set()
    stack: list[tuple[bool, Any, int, str]] = [(False, value, 0, "$")]
    while stack:
        is_exit, current, depth, path = stack.pop()
        if is_exit:
            active_ids.remove(current)
            continue
        ct = type(current)
        if current is None or ct is bool or ct is int or ct is str:
            continue
        if ct is float:
            if not math.isfinite(current):
                raise ValueError(f"原始载荷 {path} 包含非有限浮点数")
            continue
        if ct is list or ct is dict:
            oid = id(current)
            if oid in active_ids:
                raise ValueError(f"原始载荷 {path} 存在循环引用")
            if depth >= max_depth:
                raise ValueError(f"原始载荷 {path} 嵌套深度超过上限 {max_depth}")
            if ct is dict:
                items = list(current.items())
                for k, _ in items:
                    if type(k) is not str:
                        raise ValueError(f"原始载荷 {path} 包含非原生字符串键")
                active_ids.add(oid)
                stack.append((True, oid, depth, path))
                for _, item in reversed(items):
                    stack.append((False, item, depth + 1, f"{path}[<key>]"))
            else:
                active_ids.add(oid)
                stack.append((True, oid, depth, path))
                for idx in range(len(current) - 1, -1, -1):
                    stack.append((False, current[idx], depth + 1, f"{path}[{idx}]"))
            continue
        raise ValueError(f"原始载荷 {path} 包含非纯 JSON 类型值")


def assert_no_embedded_confirm_token(arguments: Mapping[str, Any], *, max_depth: int = 128) -> None:
    """显式迭代扫描写工具入参，阻断顶层及任意嵌套外带 `confirm_token`（含大小写/驼峰/空白变体），绝不回显令牌值。

    原因：二次确认令牌仅由适配器内部托管核销，禁止外部入参偷渡令牌，同时严格拒绝 `MappingProxyType`
    及一切非原生/循环容器，避免恶意映射子类或自定义元类触发副作用。
    """
    if type(max_depth) is not int or max_depth < 0:
        raise ValueError("max_depth 必须为非负整数")
    if type(arguments) is not dict:
        raise ValueError("写工具入参顶层必须为原生字典")
    active_ids: set[int] = set()
    stack: list[tuple[bool, Any, int]] = [(False, arguments, 0)]
    while stack:
        is_exit, current, depth = stack.pop()
        if is_exit:
            active_ids.remove(current)
            continue
        ct = type(current)
        if current is None or ct is bool or ct is int or ct is float or ct is str:
            continue
        if ct is dict or ct is list or ct is tuple:
            oid = id(current)
            if oid in active_ids:
                raise ValueError("写工具入参存在循环引用")
            if depth >= max_depth:
                raise ValueError(f"写工具入参嵌套深度超过上限 {max_depth}")
            if ct is dict:
                items = list(current.items())
                for k, _ in items:
                    if type(k) is not str:
                        raise ValueError("写工具入参映射键必须为原生字符串")
                    if _normalize_key_name(k) == "confirm_token":
                        raise ValueError("写工具入参严禁外带 confirm_token 字段（二次确认令牌由适配器内部托管）")
                active_ids.add(oid)
                stack.append((True, oid, depth))
                for _, item in reversed(items):
                    stack.append((False, item, depth + 1))
            else:
                active_ids.add(oid)
                stack.append((True, oid, depth))
                for idx in range(len(current) - 1, -1, -1):
                    stack.append((False, current[idx], depth + 1))
            continue
        raise ValueError("写工具入参包含非原生容器或不受支持的对象类型")


def collect_state_secrets(state: AdapterState, *, extra_secrets: Iterable[str] = ()) -> tuple[str, ...]:
    """只读提取共享会话配置中的凭据明文并与 `extra_secrets` 合并去重排序，供全链路脱敏使用。

    原因：写通道故障、日志与回执均需与传输层共享同一份动态凭据黑名单。
    所有显式登记的非空白字符串凭据（忽略空串与纯空白串）均包括在内，短令牌也不例外。
    凭据须在入口单次物化并按长度降序保留，确保错误路径不漏掉任意凭据。
    """
    extra_normalized = _normalize_secrets(extra_secrets)
    cfg = getattr(getattr(state, "_session", None), "config", None)
    cfg_normalized = (
        _normalize_secrets(cfg.collect_secret_values())
        if _safe_is_type_subclass(type(cfg), GameAdapterTransportConfig)
        else ()
    )
    return _merge_normalized_secrets(cfg_normalized, extra_normalized)


def redact_write_text(text: Any, *, secret_values: Iterable[str] = ()) -> str:
    """对写通道文本执行多规则脱敏（`secret_values`、`sk-`、`Bearer`、`tok_<hex>`、HTTP 头行与带引号/无引号敏感键值）。

    原因：异常消息、回执与诊断详情均可能流入日志与人类闸门，必须完整消费含空格引号凭据与驼峰键名，
    且绝不盲调不受信任对象的 `__repr__`/`__str__`，保证零明文凭据残留。
    """
    return _redact_write_text_with_secrets(text, normalized_secrets=_normalize_secrets(secret_values))


def redact_write_data(
    value: Any,
    *,
    secret_values: Iterable[str] = (),
    max_depth: int = _DEFAULT_MAX_REDACT_DEPTH,
) -> Any:
    """递归脱敏嵌套原生数据结构并返回全新副本（带深度上限、循环引用防护、键名脱敏与敏感键整值替换）。

    原因：防止 `details`、`delta_observation` 等嵌套诊断载荷在任意深度经键名或敏感容器子结构泄漏凭据；
    同时仅展开严格原生 `dict`/`list`/`tuple`，对 `MappingProxyType` 及未知对象直接返回安全占位而不触发魔术方法。
    """
    return _redact_write_data_with_secrets(
        value,
        normalized_secrets=_normalize_secrets(secret_values),
        max_depth=max_depth,
    )


def validate_confirm_required_outcome(
    reply: McpToolCallOutcome[Any],
    *,
    expected_tool: str,
    secret_values: Iterable[str] = (),
) -> ConfirmRequiredDTO:
    """严格核验首次写调用返回的 `CONFIRM_REQUIRED` 回包并返回已验证的 `ConfirmRequiredDTO`。

    原因：在任何载荷/类型检查前先抽取任意长度的非空候选 `confirm_token` 并入局部脱敏集，再依次执行
    纯 JSON、八域白名单、令牌格式、有限数值有效期与严格结构相等核验，确保任何非法确认回包均抛脱敏
    `GameAdapterFaultError(confirmation_sent=False)` 且零令牌泄漏、零 `OverflowError` 逃逸。
    """
    caller_secrets = _normalize_secrets(secret_values)
    candidate_tokens = _normalize_secrets(_extract_candidate_tokens(reply), min_length=1)
    local_secrets = _merge_normalized_secrets(caller_secrets, candidate_tokens)

    def _fail(code: str, message: str, *, details: Any = None) -> GameAdapterFaultError:
        return _build_write_fault_error(
            code=code,
            message=message,
            tool_name=expected_tool,
            retryable=False,
            confirmation_sent=False,
            details=details,
            normalized_secrets=local_secrets,
        )

    if (
        type(reply) is not McpToolCallOutcome or reply.kind is not McpOutcomeKind.CONFIRM_REQUIRED
        or type(reply.tool_name) is not str or reply.tool_name != expected_tool
        or type(reply.raw_payload) is not dict or type(reply.confirm_required) is not ConfirmRequiredDTO
    ):
        raise _fail("WRITE_CONFIRM_OUTCOME_INVALID", "二次确认回包状态、工具名、模型类型或原始载荷结构不合法", details={"outcome_kind": _safe_outcome_kind(reply)})

    raw = reply.raw_payload
    try:
        ensure_pure_json_payload(raw)
    except ValueError as exc:
        raise _fail("WRITE_CONFIRM_NON_JSON_PAYLOAD", "二次确认原始载荷包含非纯 JSON 结构", details={"reason": _safe_text(exc)}) from None
    if not (_CONFIRM_REQUIRED_KEYS <= raw.keys()):
        raise _fail("WRITE_CONFIRM_INCOMPLETE", "二次确认原始载荷缺少必填契约字段")

    tok = raw["confirm_token"]
    ttl_val = _safe_finite_float(raw["ttl_sec"])
    exp_val = _safe_finite_float(raw["expires_at_epoch"])
    if (
        raw["requires_confirmation"] is not True
        or type(raw["status"]) is not str or raw["status"] != "CONFIRMATION_REQUIRED"
        or type(raw["tool_name"]) is not str or raw["tool_name"] != expected_tool
        or type(raw["risk_category"]) is not str or raw["risk_category"] not in KNOWN_HIGH_RISK_DOMAINS
        or type(tok) is not str or not tok or any(ch.isspace() for ch in tok)
        or ttl_val is None or ttl_val <= 0.0
        or exp_val is None
        or type(raw["action_summary"]) is not str
        or ("preview_details" in raw and type(raw["preview_details"]) is not dict)
    ):
        raise _fail("WRITE_CONFIRM_FIELD_INVALID", "二次确认载荷字段值、风险域、令牌格式或有效期不满足严格契约")

    try:
        checked = ConfirmRequiredDTO.model_validate_json(json.dumps(raw, allow_nan=False), strict=True)
    except (ValidationError, TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise _fail("WRITE_CONFIRM_STRICT_FAILED", "二次确认原始载荷未通过严格模型核验", details={"reason": _safe_text(exc)}) from None
    if not _strict_value_equal(checked, reply.confirm_required):
        raise _fail("WRITE_CONFIRM_MISMATCH", "二次确认原始载荷与模型实例不一致")
    return checked


def validate_strict_write_ok_outcome(
    reply: McpToolCallOutcome[Any],
    *,
    expected_tool: str,
    expected_model: type[TModel],
    confirmation_sent: bool,
    secret_values: Iterable[str] = (),
) -> tuple[TModel, dict[str, Any]]:
    """严格核验写工具 `OK` 回包并返回重建模型与原始字典。

    原因：纯 JSON 核验后采用 JSON 模式 `strict=True` 重建模型，并通过严格类型身份比较器逐字段核对
    重建模型与原模型，既兼容合法 `StrEnum`/`int`-to-`float`，又拒绝 `bool` 与 `int` 互等或未知对象绕过，
    并按阶段精确透传 `confirmation_sent`。
    """
    secrets = _normalize_secrets(secret_values)
    sent_flag = bool(confirmation_sent)

    def _fail(code: str, message: str, *, details: Any = None) -> GameAdapterFaultError:
        return _build_write_fault_error(
            code=code,
            message=message,
            tool_name=expected_tool,
            retryable=False,
            confirmation_sent=sent_flag,
            details=details,
            normalized_secrets=secrets,
        )

    if (
        type(reply) is not McpToolCallOutcome or reply.kind is not McpOutcomeKind.OK
        or type(reply.tool_name) is not str or reply.tool_name != expected_tool
        or type(reply.model) is not expected_model or type(reply.raw_payload) is not dict
    ):
        raise _fail("WRITE_OK_OUTCOME_INVALID", "写操作回包状态、工具名、模型类型或原始载荷结构不合法", details={"outcome_kind": _safe_outcome_kind(reply)})

    raw = reply.raw_payload
    try:
        ensure_pure_json_payload(raw)
    except ValueError as exc:
        raise _fail("WRITE_OK_NON_JSON_PAYLOAD", "写操作原始载荷包含非纯 JSON 结构", details={"reason": _safe_text(exc)}) from None
    try:
        checked = expected_model.model_validate_json(json.dumps(raw, allow_nan=False), strict=True)
    except (ValidationError, TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise _fail("WRITE_OK_STRICT_FAILED", "写操作原始载荷未通过严格类型核验", details={"reason": _safe_text(exc)}) from None
    if not _strict_value_equal(checked, reply.model):
        raise _fail("WRITE_OK_MISMATCH", "写操作原始载荷与解析模型不一致")
    return checked, raw


def make_standard_write_evaluator(
    *,
    success_field: Literal["executed", "applied", "purchased", "adopted", "promoted"],
    summary_builder: Callable[[BaseModel], str] | None = None,
    delta_extractor: Callable[[BaseModel], Mapping[str, Any]] | None = None,
    prompts_extractor: Callable[[BaseModel], Sequence[str]] | None = None,
    turn_seq_extractor: Callable[[BaseModel], int | None] | None = None,
    domain_validator: Callable[[BaseModel, dict[str, Any]], None] | None = None,
) -> WriteOutcomeEvaluator:
    """构造标准写结果评估器：严格核对布尔成功位、`timed_out`、矛盾 `error_reason` 与可选领域校验。

    原因：统一收口 5 类成功位判定；显式 `timed_out=None`/`True`/非布尔值或成功位为 `False` 且无零副作用证明时
    一律保守判为 `AMBIGUOUS_FAULT`，绝不将异常超时状态误判为已提交。
    """
    if type(success_field) is not str or success_field not in _ALLOWED_SUCCESS_FIELDS:
        raise ValueError(f"不受支持的写成功位字段名: {success_field!r}")

    def _ambiguous(code: str, msg: str) -> WriteSettlementVerdict:
        return WriteSettlementVerdict(status=WriteSettlementStatus.AMBIGUOUS_FAULT, error_code=code, error_message=msg)

    def _evaluate(model: BaseModel, raw: dict[str, Any]) -> WriteSettlementVerdict:
        if type(raw) is not dict or success_field not in raw:
            return _ambiguous("WRITE_SUCCESS_FIELD_MISSING", f"写结果原始载荷缺少成功位字段 {success_field}")
        raw_ok, mod_ok = raw[success_field], getattr(model, success_field, None)
        if type(raw_ok) is not bool or type(mod_ok) is not bool or raw_ok is not mod_ok:
            return _ambiguous("WRITE_SUCCESS_FLAG_INVALID", f"写结果成功位 {success_field} 必须为严格布尔值且与模型一致")

        if "timed_out" in raw:
            raw_to = raw["timed_out"]
            if type(raw_to) is not bool or raw_to is True:
                return _ambiguous("WRITE_SETTLE_TIMED_OUT", "写操作结算超时或 timed_out 状态异常，无法确认副作用")
        model_fields = getattr(type(model), "model_fields", {})
        if (type(model_fields) is dict and "timed_out" in model_fields) or hasattr(model, "timed_out"):
            mod_to = getattr(model, "timed_out", None)
            if type(mod_to) is not bool or mod_to is True:
                return _ambiguous("WRITE_SETTLE_TIMED_OUT", "写操作结算超时或模型 timed_out 状态异常，无法确认副作用")

        raw_err = raw.get("error_reason") if "error_reason" in raw else None
        mod_err = getattr(model, "error_reason", None)
        has_err = (raw_err is not None and (type(raw_err) is not str or bool(raw_err.strip()))) or (
            mod_err is not None and (type(mod_err) is not str or bool(mod_err.strip()))
        )
        err_text = mod_err.strip() if (type(mod_err) is str and mod_err.strip()) else (raw_err.strip() if (type(raw_err) is str and raw_err.strip()) else "")

        if raw_ok is False:
            return _ambiguous("WRITE_EXECUTION_UNCONFIRMED", err_text or f"写操作 {success_field}=False 且无零副作用证明")
        if has_err:
            return _ambiguous("WRITE_OUTCOME_CONTRADICTORY", f"写结果同时声明 {success_field}=True 与非空 error_reason")

        if domain_validator is not None:
            try:
                domain_validator(model, raw)
            except Exception as exc:
                return _ambiguous("WRITE_DOMAIN_VALIDATION_FAILED", _safe_text(exc) or "写结果领域核验失败")

        summary = ""
        if summary_builder is not None:
            summary = summary_builder(model)
            if type(summary) is not str:
                return _ambiguous("WRITE_SUMMARY_INVALID", "summary_builder 返回值必须为原生字符串")

        delta: dict[str, Any] = {}
        if delta_extractor is not None:
            extracted = delta_extractor(model)
            if type(extracted) is not dict:
                return _ambiguous("WRITE_DELTA_INVALID", "delta_extractor 返回值必须为原生字典")
            delta = dict(extracted)

        prompts: tuple[str, ...] = ()
        if prompts_extractor is not None:
            extracted_p = prompts_extractor(model)
            ep_type = type(extracted_p)
            if (
                _safe_is_type_subclass(ep_type, (str, bytes, bytearray))
                or not _safe_is_type_subclass(ep_type, Sequence)
                or any(type(i) is not str for i in extracted_p)
            ):
                return _ambiguous("WRITE_PROMPTS_INVALID", "prompts_extractor 必须返回原生字符串序列")
            prompts = tuple(extracted_p)

        seq: int | None = None
        if turn_seq_extractor is not None:
            seq = turn_seq_extractor(model)
            if seq is not None and (type(seq) is not int or seq < 0):
                return _ambiguous("WRITE_TURN_SEQ_INVALID", "turn_seq_extractor 必须返回非负整数或 None")

        return WriteSettlementVerdict(
            status=WriteSettlementStatus.COMMITTED, summary=summary,
            delta_observation=delta, derived_pending_prompts=prompts,
            new_turn_seq=seq, invalidate_cache=True,
        )

    return _evaluate


def normalize_write_fault(
    exc: BaseException,
    *,
    tool_name: str,
    confirmation_sent: bool,
    default_code: str,
    default_message: str,
    details: Mapping[str, Any] | None = None,
    secret_values: Iterable[str] = (),
) -> GameAdapterFaultError:
    """将写通道异常归一为全量脱敏 `GameAdapterFaultError`，透传取消类异常并保证确认位单调不可逆。

    原因：二发阶段必须强制 `confirmation_sent=True` 且 `retryable=False`，阻断自动重放双花与凭据泄漏；
    同时保护恶意异常 `__str__` 与非原生 `details` 映射，绝不因诊断收集本身引发二次崩溃。
    """
    exc_type = type(exc)
    if _safe_is_type_subclass(exc_type, _PASSTHROUGH_EXCEPTIONS):
        raise exc
    secrets = _normalize_secrets(secret_values)
    safe_tool = _redact_write_text_with_secrets(tool_name, normalized_secrets=secrets).strip() or "<unknown-tool>"
    safe_default_msg = _redact_write_text_with_secrets(default_message, normalized_secrets=secrets).strip() or "写操作发生未决故障"
    extra = _safe_redact_details(details, normalized_secrets=secrets)

    if _safe_is_type_subclass(exc_type, GameAdapterFaultError):
        fault = exc.fault
        sent = bool(fault.confirmation_sent or confirmation_sent)
        merged = _safe_redact_details(fault.details, normalized_secrets=secrets)
        merged.update(extra)
        return _build_write_fault_error(
            code=fault.code.strip() if (type(fault.code) is str and fault.code.strip()) else default_code,
            message=_redact_write_text_with_secrets(fault.message, normalized_secrets=secrets).strip() or safe_default_msg,
            tool_name=fault.tool_name.strip() if (type(fault.tool_name) is str and fault.tool_name.strip()) else safe_tool,
            retryable=False if sent else bool(fault.retryable),
            confirmation_sent=sent,
            details=merged,
            normalized_secrets=secrets,
            _details_already_redacted=True,
        )

    raw_msg = _redact_write_text_with_secrets(exc, normalized_secrets=secrets).strip()
    combined = f"{safe_default_msg}：{raw_msg}" if (raw_msg and raw_msg != _UNPRINTABLE and raw_msg not in safe_default_msg) else safe_default_msg
    return _build_write_fault_error(
        code=default_code,
        message=combined,
        tool_name=safe_tool,
        retryable=False,
        confirmation_sent=bool(confirmation_sent),
        details=extra,
        normalized_secrets=secrets,
        _details_already_redacted=True,
    )


def build_rejected_receipt(
    *,
    command_id: str,
    error_code: str,
    error_message: str,
    summary: str = "",
    secret_values: Iterable[str] = (),
) -> CommandExecReceiptDTO:
    """构造全字段脱敏的零副作用前置业务拒绝回执，固定 `ok=False`、`side_effect_committed=False` 与空观测。

    原因：调用方依赖原样保留的 `command_id` 关联指令台账，故对 `command_id` 执行显式可信边界校验
    （拒绝空白或含敏感明文的非法关联 ID，绝不静默改写），同时确保错误码与错误消息全量脱敏。
    """
    secrets = _normalize_secrets(secret_values)
    trusted_command_id = _validate_trusted_command_id(command_id, normalized_secrets=secrets)
    safe_code = _redact_write_text_with_secrets(error_code, normalized_secrets=secrets).strip() or "WRITE_REJECTED"
    safe_msg = _redact_write_text_with_secrets(error_message, normalized_secrets=secrets).strip()
    return CommandExecReceiptDTO(
        command_id=trusted_command_id,
        ok=False, side_effect_committed=False, confirm_token_auto_consumed=False,
        summary=_redact_write_text_with_secrets(summary, normalized_secrets=secrets).strip(),
        delta_observation={}, derived_pending_prompts=[],
        error_code=safe_code, error_message=safe_msg or safe_code, new_turn_seq=None,
    )


def build_committed_receipt(
    *,
    command_id: str,
    confirm_token_auto_consumed: bool = False,
    summary: str = "",
    delta_observation: Mapping[str, Any] | None = None,
    derived_pending_prompts: Sequence[str] = (),
    new_turn_seq: int | None = None,
    secret_values: Iterable[str] = (),
) -> CommandExecReceiptDTO:
    """构造全字段递归脱敏的写成功结算回执，严格校验关联 ID、布尔确认消费位与非负回合序号。

    原因：上层编排器据此推进回合台账与状态缓存，必须原样保留经校验的 `command_id`、拒绝非布尔
    `confirm_token_auto_consumed` 与非法 `new_turn_seq` 强转，并对观测字段与派生提示递归脱敏。
    """
    secrets = _normalize_secrets(secret_values)
    trusted_command_id = _validate_trusted_command_id(command_id, normalized_secrets=secrets)
    if type(confirm_token_auto_consumed) is not bool:
        raise ValueError("confirm_token_auto_consumed 必须为严格布尔值")
    if new_turn_seq is not None and (type(new_turn_seq) is not int or new_turn_seq < 0):
        raise ValueError("new_turn_seq 必须为非负整数或 None")
    prompts_type = type(derived_pending_prompts)
    if (
        _safe_is_type_subclass(prompts_type, (str, bytes, bytearray))
        or not _safe_is_type_subclass(prompts_type, Sequence)
    ):
        raise ValueError("derived_pending_prompts 必须为字符串序列")
    if delta_observation is not None and type(delta_observation) is not dict:
        raise ValueError("delta_observation 必须为原生字典或 None")
    safe_delta = (
        _redact_write_data_with_secrets(delta_observation, normalized_secrets=secrets)
        if delta_observation is not None
        else {}
    )
    return CommandExecReceiptDTO(
        command_id=trusted_command_id,
        ok=True, side_effect_committed=True,
        confirm_token_auto_consumed=confirm_token_auto_consumed,
        summary=_redact_write_text_with_secrets(summary, normalized_secrets=secrets).strip(),
        delta_observation=safe_delta,
        derived_pending_prompts=[_redact_write_text_with_secrets(i, normalized_secrets=secrets) for i in derived_pending_prompts],
        error_code=None, error_message=None, new_turn_seq=new_turn_seq,
    )


__all__ = [
    "KNOWN_HIGH_RISK_DOMAINS", "ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES",
    "UnresolvedWriteRecord", "WriteOutcomeEvaluator", "WriteSettlementStatus", "WriteSettlementVerdict",
    "assert_no_embedded_confirm_token", "build_committed_receipt", "build_rejected_receipt",
    "collect_state_secrets", "ensure_pure_json_payload", "make_standard_write_evaluator",
    "normalize_write_fault", "redact_write_data", "redact_write_text",
    "validate_confirm_required_outcome", "validate_strict_write_ok_outcome",
]

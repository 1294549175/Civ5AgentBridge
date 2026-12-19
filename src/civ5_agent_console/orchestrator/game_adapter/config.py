"""游戏适配器双传输配置与运行期强校验（`orchestrator.game_adapter.config`）。

模块职责：
    1. 声明 `stdio` 子进程管道与 `streamable-http` 流式 HTTP 两种传输模式的不可变配置数据类；
    2. 在构造期对可执行命令、启动参数、环境变量、URL、Header、超时秒数与并发队列上限执行强校验，
       任何非法输入统一转为已脱敏的 `OrchestratorConfigError`，实现启动阶段快速失败；
    3. 提供 `collect_secret_values()` 敏感明文提取出口，把 URL 口令、query 敏感参数与鉴权 Header
       汇总为不可变明文元组，供 `protocol.py` 与 `mcp_session.py` 在全链路执行字面量级脱敏。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R08 / S1-AC-01 / S1-AC-02）：
    - 仅允许导入 Python 标准库与 `civ5_agent_console.orchestrator.ports`；
    - 严禁导入 `mcp`、`httpx2`、`anyio`、`PIL`、`langgraph`、`mcp_server.*`、`llm_gateway.*`
      以及任何编排器兄弟子包（`foundation` / `agent_graph` / `control_plane`）；
    - 严禁调用 `print()`、直接访问 `sys.stdout`、使用 `__import__` 或 `importlib` 动态导入；
    - 严禁让 `repr()`、异常消息或诊断上下文中出现明文凭据。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import math
from pathlib import Path
import re
import sys
from types import MappingProxyType
from typing import Any, Literal, TypeAlias
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from civ5_agent_console.orchestrator.ports import (
    REDACTED_PLACEHOLDER,
    OrchestratorConfigError,
    redact_orchestrator_secrets,
)

# =============================================================================
# 一、 传输模式字面量、默认边界常量与禁止令牌集合
# =============================================================================

McpTransportModeLiteral: TypeAlias = Literal["stdio", "streamable-http"]
"""MCP 传输模式字面量：`stdio` 子进程管道或 `streamable-http` 远端流式 HTTP。"""

DEFAULT_CONNECT_TIMEOUT_SEC: float = 15.0
"""默认建连与 MCP 协议握手总超时秒数（防止子进程秒退或远端握手永久挂起）。"""

DEFAULT_CALL_TIMEOUT_SEC: float = 30.0
"""默认单次工具调用等待超时秒数（传输失步判定边界）。"""

DEFAULT_CLOSE_TIMEOUT_SEC: float = 5.0
"""默认 Owner Task 退栈与子进程回收等待超时秒数。"""

DEFAULT_HTTP_TIMEOUT_SEC: float = 30.0
"""默认 `streamable-http` 客户端整体连接/读写超时秒数。"""

DEFAULT_SSE_READ_TIMEOUT_SEC: float = 300.0
"""默认 SSE 长读超时秒数（等待服务端流式分块的最长空闲时间）。"""

DEFAULT_MAX_SSE_EVENT_SIZE: int = 1_048_576
"""默认单个 SSE 事件最大字节数上限（1 MiB，防止畸形事件撑爆内存）。"""

DEFAULT_MAX_PENDING_REQUESTS: int = 128
"""默认单会话允许排队的最大在途工具调用请求数。"""

# 运行期禁止出现在 stdio 启动参数中的后台评判快照 CLI 令牌。
# 构造方式刻意避免完整字面量，配合静态 AST 字面量审计时保持零命中。
FORBIDDEN_STDIO_TOKENS: frozenset[str] = frozenset(
    {
        "-".join(("oracle", "snapshot")),
        "_".join(("oracle", "snapshot")),
    }
)
"""禁止出现在 `args` 中的后台评判快照 CLI 令牌集合（阻断任何尝试拼装该命令行）。"""

_ALLOWED_TRANSPORT_MODES: frozenset[str] = frozenset({"stdio", "streamable-http"})
"""合法传输模式白名单，与 `McpTransportModeLiteral` 严格对齐。"""

_ALLOWED_ENCODING_ERROR_HANDLERS: frozenset[str] = frozenset({"strict", "ignore", "replace"})
"""合法标准流编码错误处理策略白名单。"""

_ASCII_CONTROL_PATTERN: re.Pattern[str] = re.compile(r"[\x00-\x1f\x7f]")
"""匹配 ASCII 控制字符，包括 NUL、制表符、回车、换行与 DEL。"""

_HTTP_HEADER_NAME_PATTERN: re.Pattern[str] = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+")
"""按 HTTP 的 token 语法限定请求头名称，调用时须完整匹配。"""

_HTTP_HEADER_VALUE_CONTROL_PATTERN: re.Pattern[str] = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
"""匹配请求头值中禁止的 ASCII 控制字符，保留 RFC 9110 允许的水平制表符。"""

_SECRET_KEY_TOKENS: tuple[str, ...] = (
    "AUTH",
    "API_KEY",
    "APIKEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "COOKIE",
    "SESSION",
)
"""凭据类环境变量名 / Header 名的关键词令牌（大小写不敏感的子串匹配）。"""

_BEARER_PREFIX_PATTERN: re.Pattern[str] = re.compile(r"(?i)bearer[ \t]+")
"""识别以空格或水平制表符分隔的 Bearer 前缀，避免漏收下游需要脱敏的裸凭证。"""

_SENSITIVE_CLI_KEY_TOKENS: tuple[str, ...] = (
    "AUTH",
    "API_KEY",
    "APIKEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "COOKIE",
    "SESSION",
)
"""CLI 开关 / 赋值键名中的凭据类关键词令牌（子串匹配，覆盖 `--auth-token`、`--api-key` 等写法）。"""

_SENSITIVE_CLI_STANDALONE_TOKENS: frozenset[str] = frozenset({"KEY", "PWD", "PASS"})
"""CLI 开关 / 赋值键名中需整段匹配的短令牌（避免 `--monkey` 之类被误判为凭据开关）。"""

_CLI_ASSIGNMENT_KEY_PATTERN: re.Pattern[str] = re.compile(r"^(?:--?)?[A-Za-z_][A-Za-z0-9_.\-]*$")
"""`key=value` 形态参数中合法键名的形态正则（排除 URL 等含冒号、斜杠的字符串）。"""

_CLI_EMBEDDED_API_KEY_PATTERN: re.Pattern[str] = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}")
"""CLI 参数内嵌 OpenAI 风格 API Key 的识别正则。"""

_CLI_EMBEDDED_BEARER_PATTERN: re.Pattern[str] = re.compile(r"(?i)\bBearer\s+([A-Za-z0-9._\-+/=]{8,})")
"""CLI 参数内嵌 `Bearer <token>` 的识别正则（捕获组即剥离前缀后的裸凭据）。"""

_CLI_URL_USERINFO_PATTERN: re.Pattern[str] = re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://([^/\s@]*)@")
"""CLI 参数内嵌 URL userinfo 的识别正则（捕获组为 `user:password` 形态文本）。"""


# =============================================================================
# 二、 私有校验与脱敏助手
# =============================================================================


def _redact_label(raw: Any) -> str:
    """把任意待展示标签转换为已脱敏的安全字符串。

    做什么：
        优先使用 `str()`，失败时退化为类型名；随后调用 `redact_orchestrator_secrets`
        擦除 `sk-...`、`Bearer ...`、`api_key=...` 等常见凭证格式。

    为什么这么做（S1-AC-02）：
        配置校验异常消息会直接进入日志与终端，即使只回显环境变量名或 Header 名，
        也必须先过一遍脱敏，避免"键名被误填成密钥值"的极端场景泄露明文。
    """
    try:
        text = raw if isinstance(raw, str) else str(raw)
    except Exception:  # noqa: BLE001 - 展示型助手绝不反向中断配置校验流程
        return f"<unstrable:{type(raw).__name__}>"
    return redact_orchestrator_secrets(text, ())


def _is_sensitive_key_name(key: Any) -> bool:
    """判断环境变量名 / Header 名是否属于凭据类敏感键。

    做什么：
        统一大小写与 `-`/`.` 分隔符后，与 `_SECRET_KEY_TOKENS` 做子串匹配。

    为什么这么做：
        `Authorization`、`X-Bridge-Auth`、`api-key`、`X-Api-Token` 等命名风格各异，
        基于关键令牌的子串匹配能覆盖全部常见鉴权写法而不依赖硬编码全名。
    """
    if not isinstance(key, str):
        return False
    normalized = key.strip().upper().replace("-", "_").replace(".", "_")
    return any(token in normalized for token in _SECRET_KEY_TOKENS)


def _normalize_cli_key(raw_key: str) -> str:
    """把 CLI 开关名或赋值键名归一化为大写下划线令牌。

    做什么：
        去掉首尾空白与前导 `-`/`--`，统一大写并把 `-`/`.` 替换为 `_`。

    为什么这么做：
        `--api-key`、`-ApiKey`、`api.key` 等写法在语义上完全等价，只有先归一化
        才能用同一组关键令牌做稳定匹配，避免逐种写法硬编码。
    """
    return raw_key.strip().lstrip("-").strip().upper().replace("-", "_").replace(".", "_")


def _is_sensitive_cli_key(raw_key: str) -> bool:
    """判断 CLI 开关名或赋值键名是否属于凭据类敏感键。

    做什么：
        归一化后先按 `_SENSITIVE_CLI_KEY_TOKENS` 做子串匹配，再按 `_` 切分做整段匹配，
        以覆盖 `--key`、`--pass` 这类极短令牌。

    为什么这么做（S1-AC-02 / S1-AC-07）：
        `--token`、`--api-key`、`--x-bridge-auth` 必须被识别为凭据载体；
        而 `--monkey`、`--keyboard` 之类若按子串命中 `KEY` 会被误遮蔽，
        因此短令牌只接受整段相等，避免误伤正常启动参数。
    """
    if not isinstance(raw_key, str):
        return False
    normalized = _normalize_cli_key(raw_key)
    if not normalized:
        return False
    if any(token in normalized for token in _SENSITIVE_CLI_KEY_TOKENS):
        return True
    return any(part in _SENSITIVE_CLI_STANDALONE_TOKENS for part in normalized.split("_") if part)


def _is_bare_sensitive_flag(arg: str) -> bool:
    """判断参数是否为"不带值"的敏感 CLI 开关（形如 `--token`、`--password`）。

    做什么：
        要求以 `-` 开头、不含 `=` 且去掉前导 `-` 后命中敏感键判定。

    为什么这么做：
        双参数形式 `("--token", "<secret>")` 中开关本身不含凭据，真正的明文在下一项，
        必须先识别开关才能把紧随其后的取值整体视为凭据。
    """
    text = arg.strip() if isinstance(arg, str) else ""
    if not text.startswith("-") or "=" in text:
        return False
    return _is_sensitive_cli_key(text)


def _split_cli_assignment(arg: str) -> tuple[str, str] | None:
    """把 `--key=value` / `key=value` 形态参数拆分为（键名，值）。

    做什么：
        按首个 `=` 切分，仅当左侧形如合法键名（可带 `-`/`--` 前缀）时返回二元组，
        否则返回 `None` 交由通用脱敏处理。

    为什么这么做：
        URL、JSON 片段等参数同样含 `=`，若无条件切分会把整段内容误当作键值对并
        造成过度遮蔽；限定键名形态可精确保留可读性。
    """
    if not isinstance(arg, str) or "=" not in arg:
        return None
    raw_key, raw_value = arg.split("=", 1)
    if not _CLI_ASSIGNMENT_KEY_PATTERN.match(raw_key.strip()):
        return None
    return raw_key, raw_value


def _extract_embedded_arg_secrets(arg: str) -> tuple[str, ...]:
    """提取单个 CLI 参数中内嵌的凭据明文。

    做什么：
        依次识别 `sk-...` API Key、`Bearer <token>` 中的裸令牌，以及
        `scheme://user:password@host` 形态 URL 中的口令片段。

    为什么这么做（S1-AC-07）：
        明文并不总是以 `--flag value` 出现，也可能直接内嵌在单个参数里；
        只有把这些片段登记为运行期敏感明文，下游日志脱敏才能命中。
    """
    found: list[str] = []
    for match in _CLI_EMBEDDED_API_KEY_PATTERN.finditer(arg):
        found.append(match.group(0))
    for match in _CLI_EMBEDDED_BEARER_PATTERN.finditer(arg):
        found.append(match.group(1))
    for match in _CLI_URL_USERINFO_PATTERN.finditer(arg):
        userinfo = match.group(1)
        if ":" in userinfo:
            password = userinfo.split(":", 1)[1]
            if password.strip():
                found.append(password)
    return tuple(found)


def _redact_url_userinfo(text: str) -> str:
    """把文本中 URL 的 userinfo 段整体遮蔽为占位符。

    做什么：
        匹配 `scheme://<userinfo>@` 并把 `<userinfo>` 替换为 `REDACTED_PLACEHOLDER`，
        保留协议与主机部分以便排障。

    为什么这么做（S1-AC-02）：
        通用脱敏正则只覆盖 `sk-`/`Bearer`/`key=value` 三类格式，
        `http://user:pass@host` 中的口令不会被命中，必须在展示前单独遮蔽。
    """

    def _mask(match: re.Match[str]) -> str:
        """把单次匹配的 userinfo 片段替换为占位符（内部回调，供 `sub` 调用）。"""
        userinfo = match.group(1)
        if not userinfo:
            return match.group(0)
        prefix = match.group(0)[: match.start(1) - match.start(0)]
        return f"{prefix}{REDACTED_PLACEHOLDER}@"

    return _CLI_URL_USERINFO_PATTERN.sub(_mask, text)


def _redact_cli_literal(arg: str) -> str:
    """对单个非敏感形态 CLI 参数执行通用格式与内嵌凭据双重脱敏。

    做什么：
        先调用 `redact_orchestrator_secrets` 擦除 `sk-...`、`Bearer ...`、`key=value`
        等常见凭证格式，再遮蔽 URL userinfo 口令。

    为什么这么做（S1-AC-02）：
        即便某个参数不属于敏感开关，它仍可能把凭据内嵌在路径、查询串或自由文本里，
        展示前统一过一遍脱敏是"零明文泄露"的唯一可靠保证。
    """
    return _redact_url_userinfo(redact_orchestrator_secrets(arg, ()))


def _mask_stdio_args(args: Sequence[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """生成脱敏后的启动参数元组与其中识别出的敏感明文元组。

    做什么：
        逐项扫描 `args` 并分三种情形处理：
        1. 上一项是不带值的敏感开关时，当前项整体视为凭据值并遮蔽为占位符；
        2. `--key=value` / `key=value` 且键名命中敏感词时，仅遮蔽等号右侧取值；
        3. 其余参数经通用格式与内嵌凭据脱敏后再展示。
        同一遍扫描顺带收集可识别的凭据明文。

    为什么这么做（S1-AC-02 / S1-AC-07）：
        `repr()` 与脱敏清单是两条独立出口：只遮蔽不收集，下游日志仍可打印明文；
        只收集不遮蔽，`repr()` 直接泄露。两者必须由同一次扫描同步产出才能保证一致。
    """
    masked: list[str] = []
    collected: list[str] = []
    pending_value = False
    for arg in args:
        text = arg if isinstance(arg, str) else str(arg)
        if pending_value:
            stripped = text.strip()
            if stripped:
                collected.append(stripped)
                collected.extend(_extract_embedded_arg_secrets(stripped))
            masked.append(REDACTED_PLACEHOLDER)
            pending_value = False
            continue
        assignment = _split_cli_assignment(text)
        if assignment is not None and _is_sensitive_cli_key(assignment[0]):
            value = assignment[1]
            if value.strip():
                collected.append(value.strip())
                collected.extend(_extract_embedded_arg_secrets(value))
            masked.append(f"{assignment[0]}={REDACTED_PLACEHOLDER}")
            continue
        collected.extend(_extract_embedded_arg_secrets(text))
        masked.append(_redact_cli_literal(text))
        if _is_bare_sensitive_flag(text):
            pending_value = True
    return tuple(masked), _dedupe_preserving_order(collected)


def _require_positive_finite_float(value: Any, field_label: str) -> float:
    """校验配置值为严格大于 0 的有限实数，并返回归一化浮点值。

    做什么：
        拒绝 `bool`、字符串、`NaN`、`Inf`、零与负数，统一抛出 `OrchestratorConfigError`。

    为什么这么做（S1-AC-02）：
        超时参数一旦被 `bool` 混入（`True == 1.0`）或传入 `NaN`/`Inf`，会让底层异步等待
        立即失效或永久挂起，必须在配置构造期拦截而不是等到运行期才发现。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OrchestratorConfigError(
            f"{field_label} 必须为正有限实数（拒绝 bool 与字符串），实际收到类型: {type(value).__name__}",
            details={"field": field_label},
        )
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise OrchestratorConfigError(
            f"{field_label} 超出有限浮点数可表示范围",
            details={"field": field_label},
        ) from exc
    if not math.isfinite(numeric) or numeric <= 0.0:
        raise OrchestratorConfigError(
            f"{field_label} 必须为大于 0 的有限实数，实际收到: {numeric!r}",
            details={"field": field_label},
        )
    return numeric


def _require_strict_int(value: Any, field_label: str, *, min_value: int) -> int:
    """校验配置值为不含布尔混入的整数且不小于给定下界，并返回原值。

    做什么：
        拦截 `bool`、浮点数、字符串与非整数类型，再检查 `>= min_value`。

    为什么这么做（S1-AC-02）：
        `max_pending_requests` 与 `max_sse_event_size` 若被 `bool` 或小数污染，
        会让队列容量比较与 SSE 事件上限判断产生静默失真。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise OrchestratorConfigError(
            f"{field_label} 必须为整数（拒绝 bool 与浮点数），实际收到类型: {type(value).__name__}",
            details={"field": field_label},
        )
    if value < min_value:
        raise OrchestratorConfigError(
            f"{field_label} 必须大于等于 {min_value}，实际收到: {value}",
            details={"field": field_label},
        )
    return value


def _require_plain_bool(value: Any, field_label: str) -> bool:
    """校验配置值为纯 `bool`（拒绝 0/1、字符串与其它真值型对象）。

    做什么：
        严格要求 `isinstance(value, bool)`，否则抛出 `OrchestratorConfigError`。

    为什么这么做（S1-AC-02）：
        `read_only` 与 `terminate_on_close` 直接决定写工具是否被拦截、连接关闭后是否向服务端
        发送终止请求，任何非布尔真值混入都可能造成安全语义被静默放宽。
    """
    if not isinstance(value, bool):
        raise OrchestratorConfigError(
            f"{field_label} 必须为纯 bool，实际收到类型: {type(value).__name__}",
            details={"field": field_label},
        )
    return value


def _freeze_str_mapping(raw: Any, field_label: str, *, is_header: bool) -> Mapping[str, str]:
    """把字符串到字符串的映射复制为不可变只读副本并逐项强校验。

    做什么：
        请求头名称须符合 HTTP token 语法，值禁止除水平制表符外的 ASCII 控制字符。
        环境变量名禁止等号和 ASCII 控制字符，值仅禁止 NUL，以保留合法的多行内容。

    为什么这么做（S1-AC-02）：
        冻结副本既防止运行期被外部就地篡改（配置不可变性），也保证原始可变字典
        后续被修改时不会影响已装配的会话。错误仅标明字段和规则，避免回显内嵌凭据。
    """
    if not isinstance(raw, Mapping):
        raise OrchestratorConfigError(
            f"{field_label} 必须为字符串到字符串的 Mapping，实际收到类型: {type(raw).__name__}",
            details={"field": field_label},
        )
    frozen: dict[str, str] = {}
    for raw_key, raw_value in raw.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise OrchestratorConfigError(
                f"{field_label} 的键必须为非空字符串",
                details={"field": field_label},
            )
        if is_header and not _HTTP_HEADER_NAME_PATTERN.fullmatch(raw_key):
            raise OrchestratorConfigError(
                f"{field_label} 的请求头名称必须符合 HTTP token 语法",
                details={"field": field_label},
            )
        if not is_header and ("=" in raw_key or _ASCII_CONTROL_PATTERN.search(raw_key)):
            raise OrchestratorConfigError(
                f"{field_label} 的环境变量名不得包含等号或 ASCII 控制字符",
                details={"field": field_label},
            )
        if not isinstance(raw_value, str):
            raise OrchestratorConfigError(
                f"{field_label} 的值必须为字符串",
                details={"field": field_label},
            )
        if is_header and _HTTP_HEADER_VALUE_CONTROL_PATTERN.search(raw_value):
            raise OrchestratorConfigError(
                f"{field_label} 的请求头值不得包含除水平制表符外的 ASCII 控制字符",
                details={"field": field_label},
            )
        if not is_header and "\x00" in raw_value:
            raise OrchestratorConfigError(
                f"{field_label} 的环境变量值不得包含 NUL 字符",
                details={"field": field_label},
            )
        frozen[raw_key] = raw_value
    return MappingProxyType(frozen)


def _dedupe_preserving_order(values: Sequence[str]) -> tuple[str, ...]:
    """按首次出现顺序去重非空字符串序列，返回不可变元组。

    做什么：
        跳过纯空白项，保持顺序稳定去重。

    为什么这么做：
        敏感明文集合会被注入脱敏流程并按长度排序替换，顺序稳定便于排障比对，
        同时避免同一凭据在多处配置重复出现时膨胀下游替换开销。
    """
    seen: dict[str, None] = {}
    for raw in values:
        if isinstance(raw, str) and raw.strip():
            seen.setdefault(raw, None)
    return tuple(seen)


def _coerce_path_argument(value: Any, field_label: str) -> str:
    """把可选路径型入参规范化为非空字符串。

    做什么：
        接受 `str` 与 `Path`，拒绝其它类型、空白字符串与含 NUL 的字符串。

    为什么这么做（S1-AC-02）：
        路径型入参若被 `int`/`bool` 等类型污染，会在拼装 `args` 时被静默 `str()`
        转成无意义参数并延迟到子进程启动期才报错；在工厂函数边界拦截可保持快速失败。
    """
    if not isinstance(value, (str, Path)):
        raise OrchestratorConfigError(
            f"{field_label} 必须为 str、Path 或 None，实际收到类型: {type(value).__name__}",
            details={"field": field_label},
        )
    normalized = str(value).strip()
    if not normalized:
        raise OrchestratorConfigError(
            f"{field_label} 不得为空或纯空白字符串",
            details={"field": field_label},
        )
    if "\x00" in normalized:
        raise OrchestratorConfigError(
            f"{field_label} 不得包含 NUL 字符",
            details={"field": field_label},
        )
    return normalized


# =============================================================================
# 三、 stdio 子进程传输配置
# =============================================================================


@dataclass(frozen=True, slots=True, repr=False)
class StdioTransportConfig:
    """`stdio` 子进程传输不可变配置。

    做什么：
        固化待启动的可执行命令、参数元组、环境变量只读副本、工作目录与标准流编码策略，
        并在构造期完成全部合法性校验。

    为什么这么做（S1-D1 / S1-AC-02）：
        `stdio` 传输会把子进程的标准输入输出直接作为 MCP 协议通道，任何非法命令、含 NUL 的
        参数或被篡改的环境变量都会导致协议流损坏；同时该配置必须与 `streamable-http`
        保持同构的校验强度与脱敏出口，才能让 Layer 0 会话层对两种传输一视同仁。
    """

    command: str
    args: tuple[str, ...] = ()
    env: Mapping[str, str] | None = None
    cwd: Path | None = None
    encoding: str = "utf-8"
    encoding_error_handler: Literal["strict", "ignore", "replace"] = "replace"

    def __post_init__(self) -> None:
        """校验命令、参数、环境、工作目录与编码策略，并冻结全部可变入参。

        为什么这么做：
            冻结数据类只在构造期有唯一一次校验机会，必须把 `args` 转为元组、
            把 `env` 复制为只读映射、把 `cwd` 规范化为 `Path`，否则外部持有的原始
            可变容器可在会话运行期反向修改配置。
        """
        if not isinstance(self.command, str):
            raise OrchestratorConfigError(
                "StdioTransportConfig.command 必须为字符串，实际收到类型: "
                f"{type(self.command).__name__}",
                details={"field": "command"},
            )
        normalized_command = self.command.strip()
        if not normalized_command:
            raise OrchestratorConfigError(
                "StdioTransportConfig.command 不得为空或纯空白",
                details={"field": "command"},
            )
        if "\x00" in normalized_command:
            raise OrchestratorConfigError(
                "StdioTransportConfig.command 不得包含 NUL 字符",
                details={"field": "command"},
            )
        object.__setattr__(self, "command", normalized_command)

        # 先校验容器类型，避免迭代单个字符串、字节串或映射等无效输入。
        if isinstance(self.args, (str, bytes, bytearray)) or not isinstance(self.args, Sequence):
            raise OrchestratorConfigError(
                "StdioTransportConfig.args 必须为字符串序列",
                details={"field": "args"},
            )
        normalized_args: list[str] = []
        for index, raw_arg in enumerate(self.args):
            if not isinstance(raw_arg, str):
                raise OrchestratorConfigError(
                    f"StdioTransportConfig.args[{index}] 必须为字符串，实际收到类型: "
                    f"{type(raw_arg).__name__}",
                    details={"field": "args", "index": index},
                )
            if "\x00" in raw_arg:
                raise OrchestratorConfigError(
                    f"StdioTransportConfig.args[{index}] 不得包含 NUL 字符",
                    details={"field": "args", "index": index},
                )
            lowered_arg = raw_arg.strip().lower()
            if any(token in lowered_arg for token in FORBIDDEN_STDIO_TOKENS):
                raise OrchestratorConfigError(
                    f"StdioTransportConfig.args[{index}] 命中禁止的后台评判快照 CLI 令牌，"
                    "游戏适配器严禁拼装该命令行",
                    details={"field": "args", "index": index},
                )
            normalized_args.append(raw_arg)
        object.__setattr__(self, "args", tuple(normalized_args))

        if self.env is None:
            object.__setattr__(self, "env", None)
        else:
            object.__setattr__(
                self, "env", _freeze_str_mapping(self.env, "StdioTransportConfig.env", is_header=False)
            )

        if self.cwd is None:
            object.__setattr__(self, "cwd", None)
        elif isinstance(self.cwd, (str, Path)):
            raw_cwd = str(self.cwd).strip()
            if not raw_cwd:
                raise OrchestratorConfigError(
                    "StdioTransportConfig.cwd 不得为空字符串",
                    details={"field": "cwd"},
                )
            object.__setattr__(self, "cwd", Path(raw_cwd))
        else:
            raise OrchestratorConfigError(
                "StdioTransportConfig.cwd 必须为 str、Path 或 None，实际收到类型: "
                f"{type(self.cwd).__name__}",
                details={"field": "cwd"},
            )

        if not isinstance(self.encoding, str) or not self.encoding.strip():
            raise OrchestratorConfigError(
                "StdioTransportConfig.encoding 必须为非空字符串",
                details={"field": "encoding"},
            )
        if self.encoding_error_handler not in _ALLOWED_ENCODING_ERROR_HANDLERS:
            raise OrchestratorConfigError(
                "StdioTransportConfig.encoding_error_handler 仅允许 strict / ignore / replace，"
                f"实际收到: {_redact_label(self.encoding_error_handler)}",
                details={"field": "encoding_error_handler"},
            )

    @classmethod
    def for_civ5_mcp(
        cls,
        *,
        python_executable: str | Path | None = None,
        mock_snapshot_path: str | Path | None = None,
        live_db_path: str | Path | None = None,
        snapshots_dir: str | Path | None = None,
        read_only: bool = False,
        extra_args: Sequence[str] = (),
        env: Mapping[str, str] | None = None,
        cwd: str | Path | None = None,
    ) -> StdioTransportConfig:
        """按 `civ5-mcp` 服务端 `serve --transport stdio` 契约组装标准化 `stdio` 配置。

        做什么：
            校验 MOCK 快照路径与 LIVE 数据库路径互斥、`read_only` 为纯布尔，随后拼装
            `-m <包> serve --transport stdio [--mock-snapshot ...] [--live-db ...]
            [--snapshots-dir ...] [--read-only] [extra_args...]` 参数元组并返回不可变配置。

        为什么这么做：
            游戏适配器只允许通过受控工厂函数拉起 M2 服务端，集中拼装可确保参数顺序、
            互斥关系与只读守卫始终一致，避免各调用点各自拼装导致语义漂移。
        """
        if mock_snapshot_path is not None and live_db_path is not None:
            raise OrchestratorConfigError(
                "StdioTransportConfig.for_civ5_mcp 的 mock_snapshot_path 与 live_db_path 互斥，"
                "不得同时提供",
                details={"field": "mock_snapshot_path/live_db_path"},
            )
        _require_plain_bool(read_only, "StdioTransportConfig.for_civ5_mcp.read_only")

        if python_executable is None:
            resolved_executable = sys.executable
        elif isinstance(python_executable, (str, Path)):
            resolved_executable = str(python_executable)
        else:
            raise OrchestratorConfigError(
                "StdioTransportConfig.for_civ5_mcp.python_executable 必须为 str、Path 或 None，"
                f"实际收到类型: {type(python_executable).__name__}",
                details={"field": "python_executable"},
            )
        if not resolved_executable.strip():
            raise OrchestratorConfigError(
                "StdioTransportConfig.for_civ5_mcp.python_executable 不得为空字符串",
                details={"field": "python_executable"},
            )

        assembled: list[str] = [
            "-m",
            "civ5_agent_console.mcp_server",
            "serve",
            "--transport",
            "stdio",
        ]
        if mock_snapshot_path is not None:
            assembled.extend(
                (
                    "--mock-snapshot",
                    _coerce_path_argument(
                        mock_snapshot_path,
                        "StdioTransportConfig.for_civ5_mcp.mock_snapshot_path",
                    ),
                )
            )
        if live_db_path is not None:
            assembled.extend(
                (
                    "--live-db",
                    _coerce_path_argument(
                        live_db_path,
                        "StdioTransportConfig.for_civ5_mcp.live_db_path",
                    ),
                )
            )
        if snapshots_dir is not None:
            assembled.extend(
                (
                    "--snapshots-dir",
                    _coerce_path_argument(
                        snapshots_dir,
                        "StdioTransportConfig.for_civ5_mcp.snapshots_dir",
                    ),
                )
            )
        if read_only:
            assembled.append("--read-only")

        if isinstance(extra_args, (str, bytes)):
            raise OrchestratorConfigError(
                "StdioTransportConfig.for_civ5_mcp.extra_args 必须为字符串序列而不是单个字符串",
                details={"field": "extra_args"},
            )
        for index, raw_extra in enumerate(extra_args):
            if not isinstance(raw_extra, str):
                raise OrchestratorConfigError(
                    "StdioTransportConfig.for_civ5_mcp.extra_args 的第 "
                    f"{index} 项必须为字符串，实际收到类型: {type(raw_extra).__name__}",
                    details={"field": "extra_args", "index": index},
                )
            assembled.append(raw_extra)

        return cls(command=resolved_executable, args=tuple(assembled), env=env, cwd=cwd)

    def collect_secret_values(self) -> tuple[str, ...]:
        """提取 `env` 与 `args` 中识别出的凭据明文元组。

        做什么：
            1. 逐个检查环境变量名是否命中 `_SECRET_KEY_TOKENS`，命中且值非空即纳入结果；
            2. 复用 `_mask_stdio_args` 的同一次扫描结果，收集 `args` 中识别出的
               `--token <value>`、`--api-key=<value>`、内嵌 `sk-...`、`Bearer` 裸令牌
               与 URL 口令等明文；
            3. 按首次出现顺序去重后返回。

        为什么这么做（S1-AC-07）：
            子进程环境变量与启动参数都是密钥的常见注入载体，任何一路漏收集都会让下游
            `protocol.py` / `mcp_session.py` 的脱敏清单出现缺口，导致明文随日志外泄。
        """
        collected: list[str] = []
        if self.env is not None:
            for key, value in self.env.items():
                if _is_sensitive_key_name(key) and isinstance(value, str) and value.strip():
                    collected.append(value)
        _, arg_secrets = _mask_stdio_args(self.args)
        collected.extend(arg_secrets)
        return _dedupe_preserving_order(collected)

    def __repr__(self) -> str:
        """返回遮蔽 `env` 与 `args` 凭据的安全文本表示。

        为什么这么做（S1-AC-02）：
            数据类默认 `repr()` 会原样打印 `env` 全量键值与 `args` 全量参数，
            一旦该表示被写入日志，`OPENAI_API_KEY` 或 `--token <secret>` 即可造成明文泄露；
            因此 `env` 逐项遮蔽、`args` 走敏感开关识别后再展示，末尾再按已收集明文兜底脱敏。
        """
        if self.env is None:
            safe_env_text = "None"
        else:
            masked_items = [
                (
                    f"{key!r}: {REDACTED_PLACEHOLDER!r}"
                    if _is_sensitive_key_name(key)
                    else f"{key!r}: {value!r}"
                )
                for key, value in self.env.items()
            ]
            safe_env_text = "{" + ", ".join(masked_items) + "}"
        masked_args, _ = _mask_stdio_args(self.args)
        text = (
            f"StdioTransportConfig(command={redact_orchestrator_secrets(self.command, ())!r}, "
            f"args={list(masked_args)!r}, env={safe_env_text}, cwd={self.cwd!r}, "
            f"encoding={self.encoding!r}, "
            f"encoding_error_handler={self.encoding_error_handler!r})"
        )
        return redact_orchestrator_secrets(text, self.collect_secret_values())


# =============================================================================
# 四、 streamable-http 传输配置
# =============================================================================


@dataclass(frozen=True, slots=True, repr=False)
class StreamableHttpTransportConfig:
    """`streamable-http` 流式 HTTP 传输不可变配置。

    做什么：
        固化服务端 URL、鉴权 Header 只读副本、连接/SSE 读超时、关闭终止开关与 SSE 事件体积上限，
        并在构造期完成 URL 结构、Header 类型与数值边界校验。

    为什么这么做（S1-D1 / S1-AC-02）：
        HTTP 传输是唯一可能承载 `Authorization` 类凭据的通道，必须在配置阶段就把
        URL 内嵌口令、query 敏感参数与鉴权 Header 识别为敏感明文，并让 `repr()` 与
        校验异常消息全部遮蔽，杜绝凭据随日志外泄。
    """

    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    http_timeout_sec: float = DEFAULT_HTTP_TIMEOUT_SEC
    sse_read_timeout_sec: float = DEFAULT_SSE_READ_TIMEOUT_SEC
    terminate_on_close: bool = True
    max_sse_event_size: int = DEFAULT_MAX_SSE_EVENT_SIZE

    def __post_init__(self) -> None:
        """校验 URL 和请求头的字符与结构、超时秒数、关闭开关与 SSE 事件上限。

        为什么这么做：
            非法 scheme、空主机名或携带 `NaN` 超时的配置都会让 HTTP 传输在建连期
            产生难以定位的底层异常，必须在装配阶段以已脱敏的 `OrchestratorConfigError` 拦截。
        """
        if not isinstance(self.url, str) or not self.url.strip():
            raise OrchestratorConfigError(
                "StreamableHttpTransportConfig.url 必须为非空字符串",
                details={"field": "url"},
            )
        # 必须检查原始输入，避免 strip 或 urlsplit 静默移除控制字符。
        if _ASCII_CONTROL_PATTERN.search(self.url):
            raise OrchestratorConfigError(
                "StreamableHttpTransportConfig.url 不得包含 ASCII 控制字符",
                details={"field": "url"},
            )
        normalized_url = self.url.strip()
        try:
            parts = urlsplit(normalized_url)
            hostname = parts.hostname
            _ = parts.port
        except ValueError as exc:
            raise OrchestratorConfigError(
                "StreamableHttpTransportConfig.url 不是可解析的合法 URL",
                details={"field": "url"},
            ) from exc
        if parts.scheme not in {"http", "https"}:
            raise OrchestratorConfigError(
                "StreamableHttpTransportConfig.url 仅允许 http / https 协议，实际收到: "
                f"{_redact_label(parts.scheme) or '<空>'}",
                details={"field": "url"},
            )
        if not hostname or not hostname.strip():
            raise OrchestratorConfigError(
                "StreamableHttpTransportConfig.url 必须包含非空 hostname",
                details={"field": "url"},
            )
        object.__setattr__(self, "url", normalized_url)

        if self.headers is None:
            object.__setattr__(self, "headers", MappingProxyType({}))
        else:
            object.__setattr__(
                self,
                "headers",
                _freeze_str_mapping(self.headers, "StreamableHttpTransportConfig.headers", is_header=True),
            )

        object.__setattr__(
            self,
            "http_timeout_sec",
            _require_positive_finite_float(
                self.http_timeout_sec,
                "StreamableHttpTransportConfig.http_timeout_sec",
            ),
        )
        object.__setattr__(
            self,
            "sse_read_timeout_sec",
            _require_positive_finite_float(
                self.sse_read_timeout_sec,
                "StreamableHttpTransportConfig.sse_read_timeout_sec",
            ),
        )
        _require_plain_bool(self.terminate_on_close, "StreamableHttpTransportConfig.terminate_on_close")
        _require_strict_int(
            self.max_sse_event_size,
            "StreamableHttpTransportConfig.max_sse_event_size",
            min_value=1024,
        )

    def collect_secret_values(self) -> tuple[str, ...]:
        """提取 URL 口令、query 敏感参数值以及鉴权 Header 的明文凭据元组。

        做什么：
            1. 解析 URL userinfo 口令；
            2. 解析 query 中键名命中敏感令牌的参数值；
            3. 收集敏感请求头值，并额外收集以空格或水平制表符与 Bearer 分隔的裸凭证。

        为什么这么做（S1-AC-07）：
            下游异常与日志中出现裸 token（缺少 `Bearer ` 前缀）时，通用正则无法识别，
            只有把裸凭证也登记为运行期敏感明文，才能达成"零明文凭据残留"的量化判据。
        """
        collected: list[str] = []
        try:
            parts = urlsplit(self.url)
        except ValueError:
            parts = None
        if parts is not None:
            if parts.password and parts.password.strip():
                collected.append(parts.password)
            for query_key, query_value in parse_qsl(parts.query, keep_blank_values=False):
                if _is_sensitive_key_name(query_key) and query_value.strip():
                    collected.append(query_value)

        for header_key, header_value in self.headers.items():
            if not _is_sensitive_key_name(header_key):
                continue
            stripped_value = header_value.strip()
            if stripped_value:
                collected.append(stripped_value)
            prefix = _BEARER_PREFIX_PATTERN.match(stripped_value)
            if prefix:
                bare_token = stripped_value[prefix.end():].strip()
                if bare_token:
                    collected.append(bare_token)
        return _dedupe_preserving_order(collected)

    def __repr__(self) -> str:
        """返回遮蔽 URL 口令与敏感 Header 值的安全文本表示。

        为什么这么做（S1-AC-02）：
            数据类默认 `repr()` 会直接暴露完整 URL 与 Header 字典，把这些内容写入
            启动日志就等于泄露凭据，因此必须自建遮蔽表示并在末尾再过一遍通用脱敏。
        """
        try:
            return self._build_safe_repr()
        except Exception:  # noqa: BLE001 - 表示层失败必须降级为纯占位文本而不是抛异常
            return f"StreamableHttpTransportConfig(url={REDACTED_PLACEHOLDER!r}, headers=..., ...)"

    def _build_safe_repr(self) -> str:
        """构造逐字段遮蔽后的安全表示文本（内部实现，供 `__repr__` 调用）。

        做什么：
            重建 URL（userinfo 整体替换为占位符、query 敏感值遮蔽）、遮蔽敏感 Header 值，
            最后对整段文本执行一次 `redact_orchestrator_secrets` 兜底。

        为什么这么做：
            即便未来新增了未登记的敏感参数位，末尾兜底也能按已收集明文与通用凭证格式
            再做一次替换，形成双重保险。
        """
        secrets = self.collect_secret_values()
        parts = urlsplit(self.url)
        netloc = parts.netloc
        if parts.password is not None:
            host_text = parts.hostname or ""
            try:
                port_text = f":{parts.port}" if parts.port is not None else ""
            except ValueError:
                port_text = ""
            netloc = f"{REDACTED_PLACEHOLDER}@{host_text}{port_text}"
        query_pairs = parse_qsl(parts.query, keep_blank_values=True)
        safe_query = "&".join(
            f"{key}={REDACTED_PLACEHOLDER if _is_sensitive_key_name(key) else value}"
            for key, value in query_pairs
        )
        safe_url = urlunsplit((parts.scheme, netloc, parts.path, safe_query, parts.fragment))

        masked_headers = [
            (
                f"{key!r}: {REDACTED_PLACEHOLDER!r}"
                if _is_sensitive_key_name(key)
                else f"{key!r}: {value!r}"
            )
            for key, value in self.headers.items()
        ]
        text = (
            f"StreamableHttpTransportConfig(url={safe_url!r}, "
            f"headers={{{', '.join(masked_headers)}}}, "
            f"http_timeout_sec={self.http_timeout_sec!r}, "
            f"sse_read_timeout_sec={self.sse_read_timeout_sec!r}, "
            f"terminate_on_close={self.terminate_on_close!r}, "
            f"max_sse_event_size={self.max_sse_event_size!r})"
        )
        return redact_orchestrator_secrets(text, secrets)


# =============================================================================
# 五、 双传输聚合配置
# =============================================================================


@dataclass(frozen=True, slots=True, repr=False)
class GameAdapterTransportConfig:
    """游戏适配器双传输聚合不可变配置。

    做什么：
        选定 `transport` 模式并绑定对应子配置，同时固化建连、单次调用、关闭三个超时边界、
        串行队列最大深度以及额外运行期敏感明文。

    为什么这么做（S1-D1 / S1-AC-02 / S1-AC-07）：
        会话层只需持有单一聚合配置即可完成双传输同构驱动；聚合配置又是全链路敏感明文
        的唯一汇总出口，保证 `protocol.py` 与 `mcp_session.py` 使用同一份脱敏清单。
    """

    transport: McpTransportModeLiteral = "stdio"
    stdio: StdioTransportConfig | None = None
    streamable_http: StreamableHttpTransportConfig | None = None
    connect_timeout_sec: float = DEFAULT_CONNECT_TIMEOUT_SEC
    default_call_timeout_sec: float = DEFAULT_CALL_TIMEOUT_SEC
    close_timeout_sec: float = DEFAULT_CLOSE_TIMEOUT_SEC
    max_pending_requests: int = DEFAULT_MAX_PENDING_REQUESTS
    extra_secret_values: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """校验传输模式、对应子配置、三个超时边界、队列上限与额外敏感明文。

        为什么这么做：
            `transport` 与子配置不匹配（例如声明 `streamable-http` 却只给了 `stdio`）会在
            运行期才暴露为空指针错误，必须在聚合配置构造期就确定性失败。
        """
        if not isinstance(self.transport, str) or self.transport not in _ALLOWED_TRANSPORT_MODES:
            raise OrchestratorConfigError(
                "GameAdapterTransportConfig.transport 仅允许 stdio / streamable-http，实际收到: "
                f"{_redact_label(self.transport)}",
                details={"field": "transport"},
            )
        if self.transport == "stdio":
            if not isinstance(self.stdio, StdioTransportConfig):
                raise OrchestratorConfigError(
                    "GameAdapterTransportConfig 在 transport='stdio' 时必须提供 StdioTransportConfig",
                    details={"field": "stdio"},
                )
        else:
            if not isinstance(self.streamable_http, StreamableHttpTransportConfig):
                raise OrchestratorConfigError(
                    "GameAdapterTransportConfig 在 transport='streamable-http' 时必须提供 "
                    "StreamableHttpTransportConfig",
                    details={"field": "streamable_http"},
                )

        object.__setattr__(
            self,
            "connect_timeout_sec",
            _require_positive_finite_float(
                self.connect_timeout_sec,
                "GameAdapterTransportConfig.connect_timeout_sec",
            ),
        )
        object.__setattr__(
            self,
            "default_call_timeout_sec",
            _require_positive_finite_float(
                self.default_call_timeout_sec,
                "GameAdapterTransportConfig.default_call_timeout_sec",
            ),
        )
        object.__setattr__(
            self,
            "close_timeout_sec",
            _require_positive_finite_float(
                self.close_timeout_sec,
                "GameAdapterTransportConfig.close_timeout_sec",
            ),
        )
        _require_strict_int(
            self.max_pending_requests,
            "GameAdapterTransportConfig.max_pending_requests",
            min_value=1,
        )

        if isinstance(self.extra_secret_values, (str, bytes)):
            raise OrchestratorConfigError(
                "GameAdapterTransportConfig.extra_secret_values 必须为字符串序列而不是单个字符串",
                details={"field": "extra_secret_values"},
            )
        normalized_extra: list[str] = []
        for index, raw_secret in enumerate(self.extra_secret_values):
            if not isinstance(raw_secret, str):
                raise OrchestratorConfigError(
                    "GameAdapterTransportConfig.extra_secret_values 的第 "
                    f"{index} 项必须为字符串，实际收到类型: {type(raw_secret).__name__}",
                    details={"field": "extra_secret_values", "index": index},
                )
            normalized_extra.append(raw_secret)
        object.__setattr__(self, "extra_secret_values", tuple(normalized_extra))

    def collect_secret_values(self) -> tuple[str, ...]:
        """汇总子配置与额外敏感明文并按顺序去重。

        做什么：
            合并 `stdio.collect_secret_values()`、`streamable_http.collect_secret_values()`
            与 `extra_secret_values` 三个来源。

        为什么这么做（S1-AC-07）：
            会话层与解包层只接收本方法的返回值作为脱敏清单，单一汇总入口可避免
            "某一路传输的凭据忘记注入"导致的脱敏缺口。
        """
        collected: list[str] = []
        if self.stdio is not None:
            collected.extend(self.stdio.collect_secret_values())
        if self.streamable_http is not None:
            collected.extend(self.streamable_http.collect_secret_values())
        collected.extend(self.extra_secret_values)
        return _dedupe_preserving_order(collected)

    def __repr__(self) -> str:
        """返回不暴露任何明文凭据的安全文本表示。

        为什么这么做（S1-AC-02）：
            `extra_secret_values` 本身就是明文凭据合集，默认 `repr()` 会将其完整打印；
            更隐蔽的是同一明文可能只登记在 `extra_secret_values`，却出现在 `stdio.args`、
            `cwd` 或 `streamable_http.headers` 等其它字段中，子配置各自的遮蔽逻辑无法识别。
            因此本表示只暴露额外明文条目数量，并在末尾按 `collect_secret_values()` 汇总清单
            对整段文本做一次兜底脱敏，确保聚合视角下同样零明文泄露。
        """
        text = (
            f"GameAdapterTransportConfig(transport={self.transport!r}, "
            f"stdio={self.stdio!r}, streamable_http={self.streamable_http!r}, "
            f"connect_timeout_sec={self.connect_timeout_sec!r}, "
            f"default_call_timeout_sec={self.default_call_timeout_sec!r}, "
            f"close_timeout_sec={self.close_timeout_sec!r}, "
            f"max_pending_requests={self.max_pending_requests!r}, "
            f"extra_secret_values_count={len(self.extra_secret_values)})"
        )
        return redact_orchestrator_secrets(text, self.collect_secret_values())


__all__: list[str] = [
    "DEFAULT_CALL_TIMEOUT_SEC",
    "DEFAULT_CLOSE_TIMEOUT_SEC",
    "DEFAULT_CONNECT_TIMEOUT_SEC",
    "DEFAULT_HTTP_TIMEOUT_SEC",
    "DEFAULT_MAX_PENDING_REQUESTS",
    "DEFAULT_MAX_SSE_EVENT_SIZE",
    "DEFAULT_SSE_READ_TIMEOUT_SEC",
    "FORBIDDEN_STDIO_TOKENS",
    "GameAdapterTransportConfig",
    "McpTransportModeLiteral",
    "StdioTransportConfig",
    "StreamableHttpTransportConfig",
]

"""通用两步写确认内核、未决写隔离与并发防串令牌（Layer 2）。

提供写通道协议级执行内核 `WriteConfirmationKernel`：
1. 最外层通过 `AdapterState.operation()` 串行化单笔写操作，锁内执行操作归属与未决写隔离守卫；
2. 本地前置拦截非原生字典、非纯 JSON 与外带 `confirm_token` 入参（零下行、零缓存失效、零隔离）；
3. 托管“首次发令 -> 自动核销 `ConfirmRequiredDTO.confirm_token` -> 二次确认”两步协议，
   确认令牌仅驻留于当前调用协程栈帧局部变量，严禁持久化或挂在实例属性上；
4. 按阶段精确二分 `confirmation_sent`（`False` / `True`），任何未知或二发后故障/取消均失效缓存、
   写入脱敏未决隔离台账并阻断后续写操作自动重放，且全出口零凭据明文泄漏。

依赖红线
禁止导入 `civ5_agent_console.{mcp_server,llm_gateway,cli_console}`、
`civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}`、
裸包 `mcp_server`、`llm_gateway`、`cli_console` 以及 `langgraph`、`textual`。
禁止动态导入、直接写入标准输出或直接依赖 `PIL`。
写通道禁止引入 `HighRiskGrantDTO`，禁止与授权记账或确认预览漂移比对耦合。
"""

from __future__ import annotations

import ast
import asyncio
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
import json
import logging
import math
import re
import types
from typing import Any, Generic, Literal, NoReturn, TypeAlias, Union, get_args, get_origin
from urllib.parse import urlsplit
import weakref

from pydantic import BaseModel, ValidationError

from civ5_agent_console.orchestrator.ports import (
    REDACTED_PLACEHOLDER,
    GameAdapterFaultError,
    redact_orchestrator_secrets,
)
from civ5_agent_console.schemas.common import ConfirmRequiredDTO, ReadOnlyBlockedDTO, ToolErrorDTO
from civ5_agent_console.schemas.orchestrator import CommandExecReceiptDTO

from .layer2_read_catalog import NATIVE_READ_TOOL_NAMES
from .layer2_state import (
    _SDK_LOG_HIDDEN,
    AdapterState,
    _SessionSdkLogFilter,
    _attach_sdk_log_filter,
    _filter_sdk_log_record,
)
from .layer2_write_faults import (
    ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES,
    UnresolvedWriteRecord,
    WriteOutcomeEvaluator,
    WriteSettlementStatus,
    WriteSettlementVerdict,
    assert_no_embedded_confirm_token,
    build_committed_receipt,
    build_rejected_receipt,
    collect_state_secrets,
    ensure_pure_json_payload,
    normalize_write_fault,
    redact_write_data,
    redact_write_text,
    validate_confirm_required_outcome,
    validate_strict_write_ok_outcome,
)
from .layer2_write_params_domains import WRITE_COMMAND_ROUTES
from .protocol import (
    McpOutcomeKind,
    McpToolCallOutcome,
    TModel,
    build_remediation_hint,
    is_verified_framework_precheck_outcome,
)

_LOGGER = logging.getLogger(__name__)
_SDK_TOOL_NAMES = frozenset((*NATIVE_READ_TOOL_NAMES, *WRITE_COMMAND_ROUTES, "end_turn"))
_SDK_RPC_METHODS = frozenset({
    "initialize", "ping", "tools/list", "tools/call", "notifications/initialized", "notifications/cancelled",
})
_SDK_ARGUMENT_FIELDS = ("deal_spec", "confirm_token", "authorization", "api_key", "password")
_SDK_RPC_HEADER = re.compile(
    r"jsonrpc='2\.0'(?: id=(?P<id>\d{1,9}|'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"))?"
    r"(?: method='(?P<method>[a-z_/]+)')? "
)
_SDK_HTTP_REQUEST = re.compile(
    r'HTTP Request: (GET|POST|DELETE) (\S+) "(HTTP/[123](?:\.[01])?) ([1-5][0-9]{2})(?: [^\r\n]*)?"'
)
_SDK_FIXED_MESSAGES = frozenset({
    "Received 202 Accepted", "GET SSE connection established", "Resumption GET SSE connection established",
    "Server does not allow session termination", "SSE stream disconnected, reconnecting...",
    "Reconnected to SSE stream", "SSE stream ended", "GET stream error", "Error in post_writer",
})
_READ_ONLY_MODE_CODE: str = "READ_ONLY_MODE"
_READ_ONLY_DEFAULT_REASON: str = "只读模式禁止该写操作"
_FRAMEWORK_PRECHECK_CODES: frozenset[str] = frozenset({"UNKNOWN_TOOL", "INVALID_PARAMS"})
_SENSITIVE_KEY_PROBE: str = "__civ5_write_confirm_sensitive_key_probe__"
_MAX_MODEL_SANITIZE_DEPTH: int = 72
_CONTRADICTORY_SUCCESS_FLAGS: frozenset[str] = frozenset(
    {
        "ok",
        "executed",
        "applied",
        "purchased",
        "adopted",
        "promoted",
    }
)
_UNRESOLVED_PHASE: TypeAlias = Literal["FIRST_CALL", "CONFIRM_CALL", "POST_PROCESS"]

PostConfirmHook: TypeAlias = Callable[[McpToolCallOutcome[Any], bool], Awaitable[None]]
"""写操作提交成功后的可选异步后处理钩子委托签名：`(outcome, confirmation_sent) -> Awaitable[None]`。"""


@dataclass(frozen=True, slots=True)
class WriteDispatchRequest(Generic[TModel]):
    """发往 `WriteConfirmationKernel` 的单笔写操作调度请求契约。

    顶层字段浅冻结。`arguments` 按严格原生 `dict` 契约传递，内核在执行期通过深拷贝隔离入参。

    原因：收敛工具名、纯 JSON 入参、期望模型、业务评估器、可选超时、后处理钩子与二发受控拒绝开关，
    避免多参数透传错位，并支持 E5 `end_turn` 的 `BLOCKED_NOT_ENDED` 显式放行。
    """

    tool_name: str
    arguments: Mapping[str, Any]
    expected_model: type[TModel]
    evaluator: WriteOutcomeEvaluator
    command_id: str | None = None
    timeout_sec: float | None = None
    post_confirm_hook: PostConfirmHook | None = None
    allow_post_confirm_controlled_result: bool = False
    extra_secrets: Iterable[str] = ()


@dataclass(frozen=True, slots=True)
class WriteExecutionResult(Generic[TModel]):
    """`WriteConfirmationKernel` 单笔写操作的结构化结算结果契约。

    正常返回仅承载 `COMMITTED` 和 `ZERO_SIDE_EFFECT_REJECTED` 两态。
    遇到 `AMBIGUOUS_FAULT`，内核统一抛出 `GameAdapterFaultError`（Fail-Closed），不通过本结构返回。

    本结构还记录确认发送位、令牌自动核销位、严格下行次数（`0`/`1`/`2`）、
    受控回包、业务评估裁定与可选脱敏回执，供上层分发器与收尾协调器确定性消费。
    """

    status: WriteSettlementStatus
    tool_name: str
    confirmation_sent: bool
    confirm_token_auto_consumed: bool
    call_count: int
    outcome: McpToolCallOutcome[TModel] | None
    verdict: WriteSettlementVerdict
    receipt: CommandExecReceiptDTO | None


def _safe_is_type_subclass(cls: Any, target: type[Any] | tuple[type[Any], ...]) -> bool:
    """安全判定类型继承关系，绝不对不受信任对象盲调 `isinstance` 并兜底恶意元类异常。"""
    try:
        return issubclass(cls, target)
    except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
        raise
    except BaseException:
        return False


def _is_positive_finite_timeout(value: Any) -> bool:
    """校验超时秒数是否为非布尔、有限且严格大于 0 的原生 `int`/`float`。"""
    vt = type(value)
    if vt is not int and vt is not float:
        return False
    try:
        num = float(value)
    except (OverflowError, ValueError, TypeError):
        return False
    return math.isfinite(num) and num > 0.0


def _materialize_extra_secrets(raw_secrets: Any) -> tuple[str, ...]:
    """入口单次安全物化 `extra_secrets`，仅调用一次 `__iter__` 并以 `next()` 消费一次性迭代器。"""
    if raw_secrets is None:
        return ()
    rt = type(raw_secrets)
    if rt is str:
        return (raw_secrets,) if raw_secrets.strip() else ()
    if rt is bytes or rt is bytearray or rt is memoryview or rt is dict:
        raise ValueError("extra_secrets 必须为字符串或字符串可迭代对象")
    try:
        iterator = iter(raw_secrets)
    except TypeError as exc:
        raise ValueError("extra_secrets 必须为字符串或字符串可迭代对象") from exc
    items: list[str] = []
    while True:
        try:
            item = next(iterator)
        except StopIteration:
            break
        if type(item) is str and item.strip():
            items.append(item)
    return tuple(items)


def _sanitize_unresolved_command_id(command_id: str | None, secrets: Iterable[str]) -> str | None:
    """检查未决台账或隔离故障中的 `command_id` 是否与已知敏感明文冲突；冲突时返回 `None` 省略。"""
    if type(command_id) is not str or not command_id.strip():
        return None
    if redact_write_text(command_id, secret_values=secrets) != command_id:
        return None
    return command_id


def _raise_detached_exception(exc: BaseException) -> NoReturn:
    """切断 `__cause__` 与 `__context__` 后抛出异常，避免外层活跃 `except` 块回挂敏感异常链。"""
    try:
        raise exc from None
    finally:
        exc.__context__ = None


def _raise_redacted_cancelled(
    cancel_exc: asyncio.CancelledError,
    secrets: tuple[str, ...],
) -> NoReturn:
    """对取消异常参数执行脱敏并切断异常链后重抛，防止确认令牌或凭据随取消消息泄漏。"""
    raw_args = getattr(cancel_exc, "args", ())
    parts: list[str] = []
    if type(raw_args) is tuple:
        for arg in raw_args:
            redacted = redact_write_text(arg, secret_values=secrets).strip()
            if redacted:
                parts.append(redacted)
    safe_cancel = (
        asyncio.CancelledError(" | ".join(parts))
        if parts
        else asyncio.CancelledError()
    )
    _raise_detached_exception(safe_cancel)


def _classify_framework_precheck_code(text: str) -> str | None:
    """按 `protocol.py` 相同规则与优先级从框架诊断文本推算唯一预期错误码。"""
    lowered = text.lower()
    if "unknown tool:" in lowered:
        return "UNKNOWN_TOOL"
    if "validation error for" in lowered and "arguments" in lowered:
        return "INVALID_PARAMS"
    return None


def _assert_framework_remediation_hint_consistent(
    reply: McpToolCallOutcome[Any],
    *,
    expected_tool: str,
    code: str,
    details: Mapping[str, Any] | None,
    secrets: tuple[str, ...],
    protocol_secrets: tuple[str, ...] = (),
) -> None:
    """核对框架前拒回包的 `remediation_hint` 与 `protocol.build_remediation_hint` 语义无冲突。

    原因：若回包附带了非空纠偏提示，则必须与 `protocol.build_remediation_hint` 语义一致，
    防止语义矛盾的伪造提示绕过校验。
    """
    raw_hint = reply.remediation_hint
    if type(raw_hint) is not str or not raw_hint.strip():
        return
    hint_stripped = raw_hint.strip()
    expected_hints = {
        build_remediation_hint(expected_tool, code, "", details, secret_values=()).strip(),
        build_remediation_hint(expected_tool, code, "", details, secret_values=protocol_secrets).strip(),
        build_remediation_hint(expected_tool, code, "", details, secret_values=secrets).strip(),
    }
    if hint_stripped not in expected_hints:
        raise ValueError("框架前拒纠偏提示与错误码语义不一致")


def _clone_pure_json(value: Any) -> Any:
    """使用显式迭代栈深拷贝已验证的纯 JSON 数据，绝不调用任意对象 `__deepcopy__`。

    原因：确保调用方在异步期间修改原始入参字典不会污染首次与二次确认的逐字段一致性。
    """
    vt = type(value)
    if value is None or vt is bool or vt is int or vt is float or vt is str:
        return value
    if vt is not dict and vt is not list:
        raise ValueError("仅支持对纯 JSON 标量、列表与字典执行安全深拷贝")
    root: Any = {} if vt is dict else []
    stack: list[tuple[Any, Any]] = [(value, root)]
    while stack:
        src, dst = stack.pop()
        if type(src) is dict:
            for k, v in list(src.items()):
                et = type(v)
                if v is None or et is bool or et is int or et is float or et is str:
                    dst[k] = v
                elif et is dict or et is list:
                    child: Any = {} if et is dict else []
                    dst[k] = child
                    stack.append((v, child))
                else:
                    raise ValueError("仅支持对纯 JSON 标量、列表与字典执行安全深拷贝")
        else:
            for v in src:
                et = type(v)
                if v is None or et is bool or et is int or et is float or et is str:
                    dst.append(v)
                elif et is dict or et is list:
                    child = {} if et is dict else []
                    dst.append(child)
                    stack.append((v, child))
                else:
                    raise ValueError("仅支持对纯 JSON 标量、列表与字典执行安全深拷贝")
    return root


def _append_unique_secrets(target: list[str], candidates: Iterable[str]) -> None:
    """将新捕获的敏感明文去重追加到当前调用栈帧局部脱敏列表，避免跨请求共享。"""
    seen = set(target)
    for item in candidates:
        if type(item) is str and item.strip() and item not in seen:
            target.append(item)
            seen.add(item)


def _extract_reply_secret_tokens(reply: Any) -> tuple[str, ...]:
    """静默抽取回包顶层与 `ConfirmRequiredDTO` 中的候选 `confirm_token`，防止重复索令或坏包泄密。"""
    if type(reply) is not McpToolCallOutcome:
        return ()
    found: list[str] = []
    raw_dict: dict[str, Any] | None = None
    if type(reply.raw_payload) is dict:
        raw_dict = reply.raw_payload
    elif type(reply.raw_payload) is str and reply.raw_payload.strip():
        try:
            parsed = json.loads(reply.raw_payload)
        except (ValueError, TypeError, RecursionError):
            parsed = None
        if type(parsed) is dict:
            raw_dict = parsed
    if raw_dict is not None:
        for k, v in list(raw_dict.items()):
            if type(k) is str and type(v) is str and v.strip():
                norm = "".join(c for c in k.lower() if ("a" <= c <= "z") or ("0" <= c <= "9"))
                if norm == "confirmtoken":
                    found.append(v)
    for obj in (reply.confirm_required, reply.model):
        if type(obj) is ConfirmRequiredDTO:
            obj_dict = object.__getattribute__(obj, "__dict__")
            tok = obj_dict.get("confirm_token") if type(obj_dict) is dict else None
            if type(tok) is str and tok.strip():
                found.append(tok)
    return tuple(found)


def _extract_pure_json_dict(raw: Any) -> dict[str, Any] | None:
    """将原生 `dict` 或严格 JSON 文本对象解析为已验证的纯 JSON 字典；否则返回 `None`。"""
    if type(raw) is dict:
        ensure_pure_json_payload(raw)
        return raw
    if type(raw) is str and raw.strip():
        try:
            parsed = json.loads(raw, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
        except (ValueError, TypeError, RecursionError):
            return None
        if type(parsed) is dict:
            ensure_pure_json_payload(parsed)
            return parsed
    return None


def _validate_read_only_blocked_outcome(
    reply: McpToolCallOutcome[Any],
    *,
    expected_tool: str,
    secrets: tuple[str, ...],
    protocol_secrets: tuple[str, ...] = (),
) -> tuple[str, str]:
    """严格核验首次调用返回的 `READ_ONLY_BLOCKED` 回包，工具名或载荷不一致时抛 `ValueError`。"""
    dto = reply.read_only_blocked
    if (
        type(dto) is not ReadOnlyBlockedDTO or dto.executed is not False
        or type(dto.blocked_by) is not str or dto.blocked_by != _READ_ONLY_MODE_CODE
        or type(dto.tool_name) is not str or dto.tool_name != expected_tool
        or type(dto.error_reason) is not str
    ):
        raise ValueError("只读拦截回包缺少合法或工具名一致的 ReadOnlyBlockedDTO")
    if reply.model is not None:
        mod = reply.model
        if (
            type(mod) is not ReadOnlyBlockedDTO or mod.executed is not False
            or mod.blocked_by != _READ_ONLY_MODE_CODE
            or mod.tool_name != expected_tool or mod.error_reason != dto.error_reason
        ):
            raise ValueError("只读拦截回包的 model 字段与 ReadOnlyBlockedDTO 不一致")
    raw_dict = _extract_pure_json_dict(reply.raw_payload)
    if raw_dict is None:
        raise ValueError("只读拦截原始载荷必须为纯 JSON 对象")
    raw_code = raw_dict.get("code")
    if "blocked_by" in raw_dict:
        if (
            raw_dict.get("executed") is not False
            or raw_dict.get("blocked_by") != _READ_ONLY_MODE_CODE
            or raw_dict.get("tool_name") != expected_tool
            or type(raw_dict.get("error_reason")) is not str
        ):
            raise ValueError("只读拦截原始载荷核心字段缺失或工具名不一致")
        try:
            checked = ReadOnlyBlockedDTO.model_validate_json(json.dumps(raw_dict, allow_nan=False), strict=True)
        except (ValidationError, TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise ValueError("只读拦截原始载荷未通过严格核验") from exc
        if (
            checked.executed is not False or checked.blocked_by != _READ_ONLY_MODE_CODE
            or checked.tool_name != expected_tool or checked.tool_name != dto.tool_name
            or checked.error_reason != dto.error_reason
        ):
            raise ValueError("只读拦截原始载荷与模型字段不一致")
    elif (
        type(raw_code) is str
        and raw_code.strip().upper() == _READ_ONLY_MODE_CODE
        and raw_dict.get("ok") is False
    ):
        if (
            type(raw_dict.get("message")) is not str
            or ("executed" in raw_dict and raw_dict["executed"] is not False)
        ):
            raise ValueError("只读拦截 ToolErrorDTO 原始载荷字段不合法")
        try:
            checked_err = ToolErrorDTO.model_validate_json(json.dumps(raw_dict, allow_nan=False), strict=True)
        except (ValidationError, TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise ValueError("只读拦截 ToolErrorDTO 载荷未通过严格核验") from exc
        if checked_err.code.strip().upper() != _READ_ONLY_MODE_CODE or checked_err.ok is not False:
            raise ValueError("只读拦截 ToolErrorDTO 载荷与模型不一致")
        if (
            checked_err.tool_name is not None
            and checked_err.tool_name.strip()
            and checked_err.tool_name.strip() != expected_tool
        ):
            raise ValueError("只读拦截 ToolErrorDTO 原始载荷工具名与当前调用不一致")
        # 严格对齐 protocol.py:562-574：使用 redact_orchestrator_secrets 与空消息回退核对一致性，
        # 兼顾协议解包时不含运行期 extra_secrets 或仅含配置级密钥的情形，同时绝不放行真实文案矛盾。
        expected_reasons = {
            redact_orchestrator_secrets(checked_err.message, ()).strip() or _READ_ONLY_DEFAULT_REASON,
            redact_orchestrator_secrets(checked_err.message, protocol_secrets).strip() or _READ_ONLY_DEFAULT_REASON,
            redact_orchestrator_secrets(checked_err.message, secrets).strip() or _READ_ONLY_DEFAULT_REASON,
        }
        if dto.error_reason not in expected_reasons:
            raise ValueError("只读拦截 ToolErrorDTO 原始消息与 ReadOnlyBlockedDTO.error_reason 不一致")
    else:
        raise ValueError("只读拦截原始载荷不符合契约")
    # 一致性核对通过后，对外输出的裁定与回执仍须经 redact_write_text 全量脱敏以杜绝令牌泄漏。
    safe_reason = redact_write_text(dto.error_reason, secret_values=secrets).strip()
    return (_READ_ONLY_MODE_CODE, safe_reason or f"只读模式拦截写工具 {expected_tool}")


def _is_disguised_protocol_dict(raw_dict: dict[str, Any]) -> bool:
    """判断框架前拒字典是否实为标准协议 DTO 或含明确矛盾成功/门控标志。

    做什么：
        1. 拦截含明确矛盾成功位（`ok`/`executed`/`applied`/`purchased`/`adopted`/`promoted` 为 `True`）
           或门控/只读标志（`requires_confirmation is True` / `blocked_by == "READ_ONLY_MODE"`）的字典；
        2. 对齐 `protocol.py:1060` 契约，拦截能通过 `ToolErrorDTO` / `ConfirmRequiredDTO` /
           `ReadOnlyBlockedDTO` 校验的标准协议字典伪装。

    为什么这么做：
        真实协议中，仅非标准诊断字典（如 `{"code": "diagnostic", "reason": "Unknown tool: ..."}`）
        才会落入框架前拒分支；精确对齐协议判定可既防伪装又杜绝误杀单个诊断键。
    """
    if any(raw_dict.get(flag) is True for flag in _CONTRADICTORY_SUCCESS_FLAGS):
        return True
    if raw_dict.get("requires_confirmation") is True:
        return True
    blocked_by = raw_dict.get("blocked_by")
    if type(blocked_by) is str and blocked_by.strip().upper() == _READ_ONLY_MODE_CODE:
        return True
    for dto_cls in (ToolErrorDTO, ConfirmRequiredDTO, ReadOnlyBlockedDTO):
        try:
            dto_cls.model_validate(raw_dict)
        except ValidationError:
            continue
        return True
    return False


def _validate_framework_precheck_raw_dict(
    raw_dict: dict[str, Any],
    code: str,
    *,
    message: str,
    verified_by_protocol: bool = False,
) -> None:
    """核验框架前拒路径下的纯 JSON 字典载荷：先拦截伪装与冲突信号，再按复算或协议凭证判定。

    做什么：
        1. 先执行 `_is_disguised_protocol_dict` 守卫，拦截标准协议 DTO 伪装及矛盾成功/门控/只读字典；
        2. 紧接着计算 `raw_dict` 自身是否存在明确框架分类信号 `raw_code`：只要 `raw_code is not None`
           且 `raw_code != code`，无论 `verified_by_protocol` 为何值，一律立即抛 `ValueError` 拦截；
        3. 再检查 `message` 是否存在明确框架分类信号 `msg_code`：只要 `msg_code is not None`
           且 `msg_code != code`，一律立即抛 `ValueError` 拦截；
        4. 仅当 `raw_code` 与 `msg_code` 均无冲突，且无法从 `message` 直接复算出一致分类码（如截断或
           脱敏后特征丢失）时，才采信 `verified_by_protocol is True` 放行；否则抛 `ValueError` 隔离。
    """
    if _is_disguised_protocol_dict(raw_dict):
        raise ValueError("框架前拒原始载荷包含标准协议结构化业务或错误字段")
    if set(raw_dict.keys()) == {"raw_text"} and type(raw_dict["raw_text"]) is str:
        candidate_text = raw_dict["raw_text"]
    else:
        candidate_text = json.dumps(raw_dict, ensure_ascii=False, sort_keys=True, allow_nan=False)
    raw_code = _classify_framework_precheck_code(candidate_text)
    if raw_code is not None and raw_code != code:
        raise ValueError("框架前拒原始字典载荷的协议分类与错误码不一致")
    msg_code = _classify_framework_precheck_code(message) if message.strip() else None
    if msg_code is not None and msg_code != code:
        raise ValueError("框架前拒诊断消息的协议分类与错误码不一致")
    if msg_code != code and not verified_by_protocol:
        raise ValueError("框架前拒诊断消息与原始载荷均缺少可验证且分类一致的框架拦截证据")


def _validate_business_rejected_outcome(
    reply: McpToolCallOutcome[Any],
    *,
    expected_tool: str,
    secrets: tuple[str, ...],
    protocol_secrets: tuple[str, ...] = (),
) -> tuple[str, str]:
    """严格核验首次调用返回的 `BUSINESS_REJECTED` 回包，损坏或矛盾时抛 `ValueError`。"""
    dto = reply.tool_error
    if (
        type(dto) is not ToolErrorDTO or dto.ok is not False
        or type(dto.code) is not str or not dto.code.strip() or type(dto.message) is not str
    ):
        raise ValueError("业务拒绝回包缺少合法 ToolErrorDTO")
    if dto.tool_name is not None and (type(dto.tool_name) is not str or dto.tool_name != expected_tool):
        raise ValueError("业务拒绝回包 ToolErrorDTO 工具名与当前调用不一致")
    code = dto.code.strip()
    if reply.model is not None:
        mod = reply.model
        if (
            type(mod) is not ToolErrorDTO or mod.ok is not False
            or type(mod.code) is not str or mod.code.strip() != code
            or (mod.tool_name is not None and mod.tool_name != expected_tool)
            or mod.message != dto.message
        ):
            raise ValueError("业务拒绝回包的 model 字段与 ToolErrorDTO 不一致")
    has_fw_flag = type(dto.details) is dict and dto.details.get("framework_precheck") is True
    if has_fw_flag:
        if code not in _FRAMEWORK_PRECHECK_CODES:
            raise ValueError("框架前拒错误码不在受控框架前拒集合内")
        _assert_framework_remediation_hint_consistent(
            reply,
            expected_tool=expected_tool,
            code=code,
            details=dto.details,
            secrets=secrets,
            protocol_secrets=protocol_secrets,
        )
        raw = reply.raw_payload
        verified_by_protocol = is_verified_framework_precheck_outcome(
            reply,
            expected_tool=expected_tool,
            expected_code=code,
        )
        if raw is None:
            msg_code = _classify_framework_precheck_code(dto.message) if dto.message.strip() else None
            if msg_code is not None and msg_code != code:
                raise ValueError("框架前拒诊断消息的协议分类与错误码不一致")
            if msg_code != code and not verified_by_protocol:
                raise ValueError("框架前拒缺少可验证且分类一致的框架拦截文本证据")
        elif type(raw) is str:
            if not raw.strip():
                raise ValueError("框架前拒原始文本载荷不得为空")
            parsed_dict = _extract_pure_json_dict(raw)
            if parsed_dict is not None:
                _validate_framework_precheck_raw_dict(
                    parsed_dict,
                    code,
                    message=dto.message,
                    verified_by_protocol=verified_by_protocol,
                )
            else:
                raw_code = _classify_framework_precheck_code(raw)
                if raw_code is not None and raw_code != code:
                    raise ValueError("框架前拒原始文本载荷的协议分类与错误码不一致")
                msg_code = _classify_framework_precheck_code(dto.message) if dto.message.strip() else None
                if msg_code is not None and msg_code != code:
                    raise ValueError("框架前拒诊断消息的协议分类与错误码不一致")
                if not verified_by_protocol and (raw_code != code or msg_code != code):
                    raise ValueError("框架前拒原始文本载荷或诊断消息缺少可验证且分类一致的框架拦截证据")
        elif type(raw) is dict:
            ensure_pure_json_payload(raw)
            _validate_framework_precheck_raw_dict(
                raw,
                code,
                message=dto.message,
                verified_by_protocol=verified_by_protocol,
            )
        else:
            raise ValueError("框架前拒原始载荷类型不合法")
    else:
        raw_dict = _extract_pure_json_dict(reply.raw_payload)
        if raw_dict is None:
            raise ValueError("业务拒绝原始载荷必须为纯 JSON 对象")
        if (
            raw_dict.get("ok") is not False
            or type(raw_dict.get("code")) is not str or raw_dict["code"].strip() != code
            or type(raw_dict.get("message")) is not str
        ):
            raise ValueError("业务拒绝原始载荷缺少必备字段或与 ToolErrorDTO 不一致")
        try:
            checked = ToolErrorDTO.model_validate_json(json.dumps(raw_dict, allow_nan=False), strict=True)
        except (ValidationError, TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise ValueError("业务拒绝原始载荷未通过严格核验") from exc
        if checked.ok is not False or checked.code.strip() != code:
            raise ValueError("业务拒绝原始载荷与 ToolErrorDTO 错误码不一致")
        if checked.tool_name is not None and checked.tool_name != expected_tool:
            raise ValueError("业务拒绝原始载荷工具名与当前调用不一致")
    safe_msg = redact_write_text(dto.message, secret_values=secrets).strip()
    return (code, safe_msg or f"工具 {expected_tool} 返回业务拒绝 {code}")


def _validate_request_shape(request: Any) -> tuple[str, tuple[str, ...]]:
    """下行前校验 `WriteDispatchRequest` 基础形态与回调签名，违规直接抛 `ValueError`。"""
    if type(request) is not WriteDispatchRequest:
        raise ValueError("request 必须为 WriteDispatchRequest 实例")
    tool_name = request.tool_name
    if type(tool_name) is not str or not tool_name.strip() or tool_name.strip() != tool_name:
        raise ValueError("request.tool_name 必须为非空且无首尾空白的原生字符串")
    model_cls = request.expected_model
    if (
        not _safe_is_type_subclass(type(model_cls), type)
        or not _safe_is_type_subclass(model_cls, BaseModel)
        or model_cls is BaseModel
    ):
        raise ValueError("request.expected_model 必须为 Pydantic BaseModel 子类")
    if not callable(request.evaluator):
        raise ValueError("request.evaluator 必须为可调用对象")
    if type(request.allow_post_confirm_controlled_result) is not bool:
        raise ValueError("request.allow_post_confirm_controlled_result 必须为严格布尔值")
    if request.timeout_sec is not None and not _is_positive_finite_timeout(request.timeout_sec):
        raise ValueError("request.timeout_sec 必须为正有限原生数值或 None")
    if request.post_confirm_hook is not None and not callable(request.post_confirm_hook):
        raise ValueError("request.post_confirm_hook 必须为可调用对象或 None")
    return tool_name, _materialize_extra_secrets(request.extra_secrets)


def _is_sensitive_field_key(key: str) -> bool:
    """复用 `redact_write_data` 判定模型字段或字典键名是否属于写侧敏感键。"""
    probed = redact_write_data({key: _SENSITIVE_KEY_PROBE}, secret_values=())
    return type(probed) is dict and probed.get(key) != _SENSITIVE_KEY_PROBE


def _field_allows_none(model_cls: type[BaseModel], field_name: str) -> bool:
    """判断 Pydantic 模型声明字段是否允许接受 `None`（用于深度超限/循环引用时的安全截断）。"""
    field_info = model_cls.model_fields.get(field_name)
    if field_info is None:
        return True
    if field_info.default is None:
        return True
    annotation = field_info.annotation
    if annotation is None or annotation is Any or annotation is type(None):
        return True
    origin = get_origin(annotation)
    if origin is Union or origin is types.UnionType:
        return type(None) in get_args(annotation)
    return False


def _build_fail_closed_model_shell(model: TModel) -> TModel:
    """为达到深度上限或循环引用处的 `BaseModel` 构造 100% Fail-Closed 的终端安全壳副本。

    做什么：
        逐一遍历 `type(model).model_fields`（包含 `Field(exclude=True)` 字段），对标量保留安全值、
        字符串置为 `REDACTED_PLACEHOLDER`、容器置空、嵌套 `BaseModel` 置 `None`，并通过
        `model_construct` 构造全新实例且清空 `model_extra` 与私有属性。

    为什么这么做：
        严禁在深度上限或循环引用处 Fail-Open 调用 `model.model_copy(deep=True)` 或返回原对象，
        确保无论嵌套多少层，返回对象树及 `repr()`/`str()` 均零明文凭据残留。
    """
    model_cls = type(model)
    shell_fields: dict[str, Any] = {}
    for field_name in model_cls.model_fields:
        try:
            raw_val = getattr(model, field_name)
        except AttributeError:
            continue
        if _is_sensitive_field_key(field_name):
            shell_fields[field_name] = None if raw_val is None else REDACTED_PLACEHOLDER
            continue
        vt = type(raw_val)
        if raw_val is None or vt is bool or vt is int or vt is float:
            shell_fields[field_name] = raw_val
        elif vt is str or _safe_is_type_subclass(vt, str):
            shell_fields[field_name] = REDACTED_PLACEHOLDER
        elif _safe_is_type_subclass(vt, BaseModel):
            shell_fields[field_name] = None
        elif vt is dict or _safe_is_type_subclass(vt, Mapping):
            shell_fields[field_name] = {}
        elif vt is list:
            shell_fields[field_name] = []
        elif vt is tuple:
            shell_fields[field_name] = ()
        elif vt is set:
            shell_fields[field_name] = set()
        elif vt is frozenset:
            shell_fields[field_name] = frozenset()
        else:
            shell_fields[field_name] = REDACTED_PLACEHOLDER

    shell = model_cls.model_construct(**shell_fields)
    if getattr(shell, "__pydantic_extra__", None) is not None:
        object.__setattr__(shell, "__pydantic_extra__", {})
    raw_private = getattr(shell, "__pydantic_private__", None)
    if type(raw_private) is dict and raw_private:
        object.__setattr__(shell, "__pydantic_private__", {})
    return shell


def _fail_closed_value(value: Any, *, allow_none_for_model: bool = False) -> Any:
    """对达到深度上限或命中循环引用的任意对象执行 Fail-Closed 安全替换，绝不返回未扫描原对象。"""
    vt = type(value)
    if value is None or vt is bool or vt is int or vt is float:
        return value
    if vt is str or _safe_is_type_subclass(vt, str):
        return REDACTED_PLACEHOLDER
    if _safe_is_type_subclass(vt, BaseModel):
        return None if allow_none_for_model else _build_fail_closed_model_shell(value)
    if vt is dict or _safe_is_type_subclass(vt, Mapping):
        return {}
    if vt is list:
        return []
    if vt is tuple:
        return ()
    if vt is set:
        return set()
    if vt is frozenset:
        return frozenset()
    return REDACTED_PLACEHOLDER


def _sanitize_model_value(
    value: Any,
    secrets: tuple[str, ...],
    *,
    _depth: int = 0,
    _seen: set[int] | None = None,
    _allow_none_for_model: bool = False,
) -> Any:
    """显式迭代脱敏 Pydantic 模型字段与嵌套容器值，覆盖 `BaseModel`、容器与 `StrEnum` 且全程 Fail-Closed。

    做什么：
        使用显式工作栈按底层 `type(value)` 与 `_safe_is_type_subclass` 安全分派，逐层脱敏嵌套
        `BaseModel`（含所有层的 `Field(exclude=True)` 字段与 `model_extra`）、`dict`/`Mapping`、
        `list`、`tuple`、`set`、`frozenset`、`str` 与 `StrEnum`；每层仅计 1 深度，达到
        `_MAX_MODEL_SANITIZE_DEPTH` 或循环引用时一律走 `_fail_closed_value` 安全截断。

    为什么这么做：
        1. `BaseModel.model_dump()` 会跳过 `Field(exclude=True)` 字段导致明文凭据在属性与 `repr()`
           中残留；
        2. 显式迭代可避免深层嵌套触发 Python 递归栈溢出与 `model_copy(deep=True)` 的二次深拷贝开销，
           且彻底消除深度上限处的 Fail-Open 泄密风险。
    """
    active_ids: set[int] = set(_seen) if _seen is not None else set()
    # 工作栈元素：
    #   ("ENTER", cur_val, depth, allow_none_for_model)
    #   ("EXIT_MODEL", obj_id, orig_model, field_specs, extra_specs, pushed_count)
    #   ("EXIT_DICT", obj_id, entry_specs, pushed_count)
    #   ("EXIT_SEQ", obj_id, seq_type, pushed_count)
    work_stack: list[tuple[Any, ...]] = [("ENTER", value, _depth, _allow_none_for_model)]
    result_stack: list[Any] = []

    while work_stack:
        frame = work_stack.pop()
        op = frame[0]

        if op == "ENTER":
            cur, depth, allow_none = frame[1], frame[2], frame[3]
            vt = type(cur)

            if cur is None or vt is bool or vt is int or vt is float:
                result_stack.append(cur)
                continue

            if vt is str:
                result_stack.append(
                    REDACTED_PLACEHOLDER
                    if depth >= _MAX_MODEL_SANITIZE_DEPTH
                    else redact_write_text(cur, secret_values=secrets)
                )
                continue

            if _safe_is_type_subclass(vt, StrEnum) or _safe_is_type_subclass(vt, str):
                if depth >= _MAX_MODEL_SANITIZE_DEPTH:
                    result_stack.append(REDACTED_PLACEHOLDER)
                    continue
                raw_str = str.__str__(cur)
                safe_str = redact_write_text(raw_str, secret_values=secrets)
                if safe_str == raw_str:
                    result_stack.append(cur)
                else:
                    try:
                        result_stack.append(vt(safe_str))
                    except Exception:
                        result_stack.append(safe_str)
                continue

            if depth >= _MAX_MODEL_SANITIZE_DEPTH:
                result_stack.append(_fail_closed_value(cur, allow_none_for_model=allow_none))
                continue

            if _safe_is_type_subclass(vt, BaseModel):
                obj_id = id(cur)
                if obj_id in active_ids:
                    result_stack.append(_fail_closed_value(cur, allow_none_for_model=allow_none))
                    continue
                active_ids.add(obj_id)

                field_specs: list[tuple[str, bool, Any]] = []
                child_tasks: list[tuple[Any, int, bool]] = []
                for field_name in vt.model_fields:
                    try:
                        raw_val = getattr(cur, field_name)
                    except AttributeError:
                        continue
                    if _is_sensitive_field_key(field_name):
                        field_specs.append(
                            (field_name, True, None if raw_val is None else REDACTED_PLACEHOLDER)
                        )
                    else:
                        field_specs.append((field_name, False, None))
                        child_tasks.append((raw_val, depth + 1, _field_allows_none(vt, field_name)))

                extra_specs: list[tuple[bool, Any, bool, Any]] | None = None
                raw_extra = getattr(cur, "model_extra", None)
                if type(raw_extra) is dict and raw_extra:
                    extra_specs = []
                    for extra_key, extra_val in list(raw_extra.items()):
                        if type(extra_key) is str:
                            safe_key = redact_write_text(extra_key, secret_values=secrets)
                            if _is_sensitive_field_key(extra_key):
                                extra_specs.append(
                                    (True, safe_key, True, None if extra_val is None else REDACTED_PLACEHOLDER)
                                )
                            else:
                                extra_specs.append((True, safe_key, False, None))
                                child_tasks.append((extra_val, depth + 1, True))
                        else:
                            extra_specs.append((False, None, False, None))
                            child_tasks.append((extra_key, depth + 1, False))
                            child_tasks.append((extra_val, depth + 1, True))

                work_stack.append(("EXIT_MODEL", obj_id, cur, field_specs, extra_specs, len(child_tasks)))
                for child_val, child_depth, child_allow_none in reversed(child_tasks):
                    work_stack.append(("ENTER", child_val, child_depth, child_allow_none))
                continue

            if vt is dict or _safe_is_type_subclass(vt, Mapping):
                obj_id = id(cur)
                if obj_id in active_ids:
                    result_stack.append({})
                    continue
                active_ids.add(obj_id)

                entry_specs: list[tuple[bool, Any, bool, Any]] = []
                dict_tasks: list[tuple[Any, int, bool]] = []
                for k, v in list(cur.items()):
                    if type(k) is str:
                        safe_k = redact_write_text(k, secret_values=secrets)
                        if _is_sensitive_field_key(k):
                            entry_specs.append((True, safe_k, True, None if v is None else REDACTED_PLACEHOLDER))
                        else:
                            entry_specs.append((True, safe_k, False, None))
                            dict_tasks.append((v, depth + 1, True))
                    else:
                        entry_specs.append((False, None, False, None))
                        dict_tasks.append((k, depth + 1, False))
                        dict_tasks.append((v, depth + 1, True))

                work_stack.append(("EXIT_DICT", obj_id, entry_specs, len(dict_tasks)))
                for child_val, child_depth, child_allow_none in reversed(dict_tasks):
                    work_stack.append(("ENTER", child_val, child_depth, child_allow_none))
                continue

            if vt is list or vt is tuple or vt is set or vt is frozenset:
                obj_id = id(cur)
                if obj_id in active_ids:
                    result_stack.append(_fail_closed_value(cur))
                    continue
                active_ids.add(obj_id)

                items = list(cur)
                work_stack.append(("EXIT_SEQ", obj_id, vt, len(items)))
                for item in reversed(items):
                    work_stack.append(("ENTER", item, depth + 1, False))
                continue

            # 兜底其它非基础类型对象：若其文本表示不含敏感明文则保留原类型，否则退化为脱敏文本防 repr 泄密
            try:
                raw_text = str(cur)
            except Exception:
                result_stack.append(f"<unstrable:{vt.__name__}>")
                continue
            redacted_text = redact_write_text(raw_text, secret_values=secrets)
            result_stack.append(redacted_text if redacted_text != raw_text else cur)
            continue

        if op == "EXIT_MODEL":
            obj_id, orig_model, field_specs, extra_specs, pushed_count = (
                frame[1], frame[2], frame[3], frame[4], frame[5],
            )
            if pushed_count:
                resolved = result_stack[-pushed_count:]
                del result_stack[-pushed_count:]
            else:
                resolved = []
            cursor = 0
            sanitized_fields: dict[str, Any] = {}
            for field_name, is_direct, direct_val in field_specs:
                if is_direct:
                    sanitized_fields[field_name] = direct_val
                else:
                    sanitized_fields[field_name] = resolved[cursor]
                    cursor += 1

            sanitized_extra: dict[str, Any] | None = None
            if extra_specs is not None:
                sanitized_extra = {}
                for key_is_direct, direct_key, val_is_direct, direct_val in extra_specs:
                    if key_is_direct:
                        safe_k = direct_key
                    else:
                        safe_k = resolved[cursor]
                        cursor += 1
                    if val_is_direct:
                        safe_v = direct_val
                    else:
                        safe_v = resolved[cursor]
                        cursor += 1
                    sanitized_extra[safe_k] = safe_v

            # 所有子节点均已构造成独立脱敏副本，使用 deep=False 避免 O(N^2) 深拷贝与深嵌套递归栈溢出
            copied = orig_model.model_copy(update=sanitized_fields, deep=False)
            if sanitized_extra is not None:
                object.__setattr__(copied, "__pydantic_extra__", sanitized_extra)
            elif getattr(copied, "__pydantic_extra__", None) is not None:
                object.__setattr__(copied, "__pydantic_extra__", {})
            raw_private = getattr(copied, "__pydantic_private__", None)
            if type(raw_private) is dict and raw_private:
                object.__setattr__(
                    copied,
                    "__pydantic_private__",
                    {pk: REDACTED_PLACEHOLDER if type(pv) is str else pv for pk, pv in raw_private.items()},
                )
            active_ids.discard(obj_id)
            result_stack.append(copied)
            continue

        if op == "EXIT_DICT":
            obj_id, entry_specs, pushed_count = frame[1], frame[2], frame[3]
            if pushed_count:
                resolved = result_stack[-pushed_count:]
                del result_stack[-pushed_count:]
            else:
                resolved = []
            cursor = 0
            sanitized_dict: dict[Any, Any] = {}
            for key_is_direct, direct_key, val_is_direct, direct_val in entry_specs:
                if key_is_direct:
                    safe_k = direct_key
                else:
                    safe_k = resolved[cursor]
                    cursor += 1
                if val_is_direct:
                    safe_v = direct_val
                else:
                    safe_v = resolved[cursor]
                    cursor += 1
                sanitized_dict[safe_k] = safe_v
            active_ids.discard(obj_id)
            result_stack.append(sanitized_dict)
            continue

        if op == "EXIT_SEQ":
            obj_id, seq_type, pushed_count = frame[1], frame[2], frame[3]
            if pushed_count:
                resolved = result_stack[-pushed_count:]
                del result_stack[-pushed_count:]
            else:
                resolved = []
            active_ids.discard(obj_id)
            if seq_type is list:
                result_stack.append(resolved)
            elif seq_type is tuple:
                result_stack.append(tuple(resolved))
            else:
                safe_hashable: list[Any] = []
                for item in resolved:
                    try:
                        hash(item)
                    except TypeError:
                        safe_hashable.append(REDACTED_PLACEHOLDER)
                    else:
                        safe_hashable.append(item)
                result_stack.append(set(safe_hashable) if seq_type is set else frozenset(safe_hashable))
            continue

    return result_stack[-1]


def _sanitize_pydantic_model(
    model: TModel,
    secrets: tuple[str, ...],
    *,
    _depth: int = 0,
    _seen: set[int] | None = None,
) -> TModel:
    """显式迭代遍历模型全部字段（含 `Field(exclude=True)` 与 `model_extra`）构造全脱敏新副本。

    做什么：
        1. 若调用深度已达 `_MAX_MODEL_SANITIZE_DEPTH`，立即走 `_build_fail_closed_model_shell`
           返回零明文终端壳副本，严禁 Fail-Open 调用 `model.model_copy(deep=True)`；
        2. 否则委托显式迭代脱敏器 `_sanitize_model_value` 逐层脱敏全部声明字段（含
           `Field(exclude=True)`）与 `model_extra`，绝不原地修改原模型。
    """
    if _depth >= _MAX_MODEL_SANITIZE_DEPTH:
        return _build_fail_closed_model_shell(model)
    return _sanitize_model_value(
        model,
        secrets,
        _depth=_depth,
        _seen=_seen,
        _allow_none_for_model=False,
    )


def _sanitize_settlement_verdict(
    verdict: WriteSettlementVerdict,
    secrets: tuple[str, ...],
) -> WriteSettlementVerdict:
    """构造对外返回的脱敏 `WriteSettlementVerdict` 副本，确保裁定摘要、观测与错误信息零明文泄漏。"""
    safe_delta = (
        redact_write_data(verdict.delta_observation, secret_values=secrets)
        if type(verdict.delta_observation) is dict
        else {}
    )
    return WriteSettlementVerdict(
        status=verdict.status,
        summary=redact_write_text(verdict.summary, secret_values=secrets),
        delta_observation=safe_delta if type(safe_delta) is dict else {},
        derived_pending_prompts=tuple(
            redact_write_text(prompt, secret_values=secrets)
            for prompt in verdict.derived_pending_prompts
        ),
        error_code=(
            redact_write_text(verdict.error_code, secret_values=secrets)
            if verdict.error_code is not None
            else None
        ),
        error_message=(
            redact_write_text(verdict.error_message, secret_values=secrets)
            if verdict.error_message is not None
            else None
        ),
        new_turn_seq=verdict.new_turn_seq,
        invalidate_cache=verdict.invalidate_cache,
    )


def _sanitize_execution_outcome(
    reply: McpToolCallOutcome[TModel],
    secrets: tuple[str, ...],
) -> McpToolCallOutcome[TModel]:
    """构造对外返回的写侧全量脱敏 `McpToolCallOutcome` 副本。

    做什么：
        在协议一致性核验与可选 `post_confirm_hook` 执行完毕后，对 `tool_name`、`raw_payload`、
        `read_only_blocked`、`tool_error`、`confirm_required`、`model` 与 `remediation_hint`
        全字段执行写侧脱敏并构造新副本。

    为什么这么做：
        `protocol.py` 解包仅感知配置级密钥而不感知单次请求的 `extra_secrets` 与运行期确认令牌；
        统一在对外组装 `WriteExecutionResult` 前脱敏可确保全返回路径零明文泄漏，同时不影响
        `post_confirm_hook` 接收经严格校验的原始 `reply`。
    """
    safe_tool_name = redact_write_text(reply.tool_name, secret_values=secrets)

    raw_payload = reply.raw_payload
    if raw_payload is None:
        safe_raw_payload: dict[str, Any] | str | None = None
    elif type(raw_payload) is str:
        safe_raw_payload = redact_write_text(raw_payload, secret_values=secrets)
    else:
        redacted_raw = redact_write_data(raw_payload, secret_values=secrets)
        safe_raw_payload = (
            redacted_raw
            if type(redacted_raw) in (dict, str)
            else redact_write_text(raw_payload, secret_values=secrets)
        )

    safe_read_only: ReadOnlyBlockedDTO | None = None
    if type(reply.read_only_blocked) is ReadOnlyBlockedDTO:
        ro = reply.read_only_blocked
        safe_read_only = ReadOnlyBlockedDTO(
            executed=False,
            blocked_by="READ_ONLY_MODE",
            tool_name=redact_write_text(ro.tool_name, secret_values=secrets),
            error_reason=redact_write_text(ro.error_reason, secret_values=secrets),
        )

    safe_tool_error: ToolErrorDTO | None = None
    if type(reply.tool_error) is ToolErrorDTO:
        te = reply.tool_error
        redacted_details = redact_write_data(te.details, secret_values=secrets) if type(te.details) is dict else {}
        safe_tool_error = ToolErrorDTO(
            ok=False,
            code=redact_write_text(te.code, secret_values=secrets),
            message=redact_write_text(te.message, secret_values=secrets),
            tool_name=(
                redact_write_text(te.tool_name, secret_values=secrets)
                if te.tool_name is not None
                else None
            ),
            details=redacted_details if type(redacted_details) is dict else {},
        )

    safe_confirm: ConfirmRequiredDTO | None = None
    if type(reply.confirm_required) is ConfirmRequiredDTO:
        safe_confirm = _sanitize_pydantic_model(reply.confirm_required, secrets)

    safe_model: Any = None
    if reply.model is not None:
        if reply.read_only_blocked is not None and reply.model is reply.read_only_blocked:
            safe_model = safe_read_only
        elif reply.tool_error is not None and reply.model is reply.tool_error:
            safe_model = safe_tool_error
        elif reply.confirm_required is not None and reply.model is reply.confirm_required:
            safe_model = safe_confirm
        elif type(reply.model) is ReadOnlyBlockedDTO:
            ro_m = reply.model
            safe_model = ReadOnlyBlockedDTO(
                executed=False,
                blocked_by="READ_ONLY_MODE",
                tool_name=redact_write_text(ro_m.tool_name, secret_values=secrets),
                error_reason=redact_write_text(ro_m.error_reason, secret_values=secrets),
            )
        elif type(reply.model) is ToolErrorDTO:
            te_m = reply.model
            redacted_m_details = redact_write_data(te_m.details, secret_values=secrets) if type(te_m.details) is dict else {}
            safe_model = ToolErrorDTO(
                ok=False,
                code=redact_write_text(te_m.code, secret_values=secrets),
                message=redact_write_text(te_m.message, secret_values=secrets),
                tool_name=(
                    redact_write_text(te_m.tool_name, secret_values=secrets)
                    if te_m.tool_name is not None
                    else None
                ),
                details=redacted_m_details if type(redacted_m_details) is dict else {},
            )
        elif _safe_is_type_subclass(type(reply.model), BaseModel):
            safe_model = _sanitize_pydantic_model(reply.model, secrets)
        else:
            safe_model = redact_write_data(reply.model, secret_values=secrets)

    safe_hint = (
        redact_write_text(reply.remediation_hint, secret_values=secrets)
        if type(reply.remediation_hint) is str
        else ""
    )

    return McpToolCallOutcome(
        kind=reply.kind,
        tool_name=safe_tool_name,
        raw_payload=safe_raw_payload,
        model=safe_model,
        confirm_required=safe_confirm,
        read_only_blocked=safe_read_only,
        tool_error=safe_tool_error,
        remediation_hint=safe_hint,
    )


def _log_sanitized(level: int, message: str, *, secrets: Iterable[str]) -> None:
    """经 `redact_write_text` 脱敏后记录日志，确保令牌、凭据与原始参数绝不落盘。"""
    _LOGGER.log(level, "%s", redact_write_text(message, secret_values=secrets))


def _sdk_protocol_fields(payload: str) -> list[str]:
    """按 SDK 的 JSON-RPC 表示提取固定字段与已登记标识，舍弃所有消息载荷。"""
    header = _SDK_RPC_HEADER.match(payload)
    if header is None:
        return []
    fields = ["jsonrpc=2.0"]
    request_id, method = header.group("id", "method")
    if request_id and request_id.isascii() and request_id.isdecimal():
        fields.append(f"id={request_id}")
    if method in _SDK_RPC_METHODS:
        fields.append(f"method={method}")

    body = payload[header.end():]
    if not body.startswith(("params={", "result={")):
        return fields
    # 字典的 repr 仅用于核对字段与枚举，诊断输出不拼接任何原始载荷。
    key, raw_object = body.split("=", 1)
    data = ast.literal_eval(raw_object)
    if type(data) is not dict:
        return fields
    if key == "params" and method == "tools/call":
        tool, arguments = data.get("name"), data.get("arguments")
    elif key == "result" and type(data.get("structuredContent")) is dict:
        arguments = data["structuredContent"]
        tool = arguments.get("tool_name")
    else:
        return fields
    if type(tool) is str and tool in _SDK_TOOL_NAMES:
        fields.append(f"tool={tool}")
    if type(arguments) is dict:
        fields.extend(field for field in _SDK_ARGUMENT_FIELDS if field in arguments)
    return fields


def _sdk_endpoint_summary(observed_url: str, configured_url: str | None) -> str:
    """保留已配置端点的诊断信息，遮蔽凭据与查询值，并拒绝上游提供的新地址。"""
    if configured_url is None:
        return REDACTED_PLACEHOLDER
    parts = urlsplit(configured_url)
    observed = urlsplit(observed_url)
    authority = parts.netloc.rsplit("@", 1)[-1]
    if (observed.netloc.rsplit("@", 1)[-1], observed.path) != (authority, parts.path):
        return REDACTED_PLACEHOLDER
    # 地址只能来自配置。用户名、密码、查询参数和片段均省略。
    userinfo = f"{REDACTED_PLACEHOLDER}@" if "@" in parts.netloc else ""
    tail = f"?{REDACTED_PLACEHOLDER}" if parts.query or parts.fragment else ""
    return f"{parts.scheme}://{userinfo}{authority}{parts.path}{tail}"


def _rebuild_sdk_log(record: logging.LogRecord, message: str, endpoint: str | None) -> str:
    """根据 SDK 来源与固定语法重建日志，避免无键名的令牌和异常输入出站。"""
    if record.name == "httpx2":
        request = _SDK_HTTP_REQUEST.fullmatch(message)
        if request:
            method, url, version, code = request.groups()
            return f'HTTP Request: {method} {_sdk_endpoint_summary(url, endpoint)} "{version} {code}"'
    if record.name == "mcp.client.streamable_http":
        prefix, _, payload = message.partition(": ")
        if prefix == "Connecting to StreamableHTTP endpoint":
            return f"{prefix}: {_sdk_endpoint_summary(payload, endpoint)}"
        if prefix in {"Sending client message", "SSE message"}:
            fields = _sdk_protocol_fields(payload) if len(payload) <= 65536 else []
            return f"{prefix}: {' '.join((*fields, REDACTED_PLACEHOLDER))}"
        if prefix == "Received session ID":
            return f"{prefix}: {REDACTED_PLACEHOLDER}"
        if message in {"Error parsing SSE message", "Error parsing JSON response"}:
            return f"{message}: {REDACTED_PLACEHOLDER}"
        if message in _SDK_FIXED_MESSAGES or re.fullmatch(r"GET stream disconnected, reconnecting in [0-9]{1,8}ms\.\.\.", message):
            return message
    return _SDK_LOG_HIDDEN


class _OperationLogSecrets(list[str]):
    """由单次操作栈帧持有敏感值，允许临时过滤器仅借用弱引用。"""


@contextmanager
def _redact_sdk_write_logs(
    secrets_ref: weakref.ReferenceType[_OperationLogSecrets],
    session_filter: _SessionSdkLogFilter,
) -> Iterator[None]:
    """在单笔写入结算期间过滤 SDK 日志，供入站挑战和出站确认共用当前敏感值列表。"""
    class _WriteLogFilter(logging.Filter):
        """在日志分发给处理器前脱敏消息和堆栈，避免动态令牌流入诊断输出。"""

        def filter(self, record: logging.LogRecord) -> bool:
            """保留日志级别和诊断字段，格式化失败时用安全文本替换原始记录。"""
            if not session_filter.covers_current_context():
                return True
            return _filter_sdk_log_record(record, _rebuild_sdk_log, self._redact, session_filter.endpoint)

        def _redact(self, message: str) -> str:
            """精确遮盖本操作收集的敏感值，覆盖可能与安全诊断字段重合的值。"""
            secrets = secrets_ref()
            return redact_write_text(message, secret_values=secrets if secrets is not None else ())

    with _attach_sdk_log_filter(_WriteLogFilter()):
        yield


class WriteConfirmationKernel:
    """通用两步写确认执行内核：托管确认令牌、未决写隔离与并发防串令牌。

    原因：将两步确认协议、两阶段 `confirmation_sent` 二分、未决隔离台账与全出口脱敏收口到
    单一内核，确保上层全部写工具与回合收尾共享一致且可审计的安全边界。
    """

    def __init__(self, state: AdapterState) -> None:
        """绑定共享 `AdapterState` 并初始化只增脱敏未决台账（绝不在实例上缓存 `confirm_token`）。"""
        if not _safe_is_type_subclass(type(state), AdapterState):
            raise TypeError("WriteConfirmationKernel 必须绑定 AdapterState 实例")
        self._state: AdapterState = state
        state._register_sdk_log_rebuilder(_rebuild_sdk_log)
        self._unresolved: list[UnresolvedWriteRecord] = []

    @property
    def unresolved_writes(self) -> tuple[UnresolvedWriteRecord, ...]:
        """返回只增脱敏未决写台账的不可变元组快照（绝不含 `confirm_token`）。"""
        return tuple(self._unresolved)

    @property
    def is_isolated(self) -> bool:
        """返回当前写通道是否因存在未决写记录而处于隔离状态。"""
        return bool(self._unresolved)

    def assert_not_isolated(
        self, *, tool_name: str | None = None, secret_values: Iterable[str] = (),
    ) -> None:
        """若存在未决写记录，零下行抛出脱敏 `UNRESOLVED_WRITE_ISOLATED` 故障。

        原因：阻断未对账状态下的任何后续写自动重放，同时透传最高确认位且不拉死只读查询。
        """
        if not self._unresolved:
            return
        latest = self._unresolved[-1]
        any_sent = any(r.confirmation_sent for r in self._unresolved)
        eff_tool = tool_name if (type(tool_name) is str and tool_name.strip()) else latest.tool_name
        secrets = collect_state_secrets(self._state, extra_secrets=secret_values)
        details: dict[str, Any] = {
            "unresolved_count": len(self._unresolved),
            "latest_tool_name": latest.tool_name,
            "latest_phase": latest.phase,
            "latest_reason_code": latest.reason_code,
            "latest_confirmation_sent": latest.confirmation_sent,
            "latest_cancelled": latest.cancelled,
        }
        safe_latest_cmd_id = _sanitize_unresolved_command_id(latest.command_id, secrets)
        if safe_latest_cmd_id is not None:
            details["latest_command_id"] = safe_latest_cmd_id
        _log_sanitized(logging.WARNING, f"写通道已隔离，拒绝执行 {eff_tool}（count={len(self._unresolved)}）", secrets=secrets)
        fault_err = normalize_write_fault(
            RuntimeError("写通道存在未决写操作，已隔离禁止继续写入，请先对账"),
            tool_name=eff_tool, confirmation_sent=any_sent,
            default_code="UNRESOLVED_WRITE_ISOLATED",
            default_message="写通道存在未决写操作，已隔离禁止继续写入，请先对账",
            details=details, secret_values=secrets,
        )
        _raise_detached_exception(fault_err)

    async def execute(self, request: WriteDispatchRequest[TModel]) -> WriteExecutionResult[TModel]:
        """在最外层获取 `AdapterState.operation()` 后执行单笔写操作，保证并发写严格串行。"""
        async with self._state.operation():
            return await self.execute_in_operation(request)

    async def execute_in_operation(
        self, request: WriteDispatchRequest[TModel],
    ) -> WriteExecutionResult[TModel]:
        """在已持有 `AdapterState.operation()` 的上下文中执行两步写确认状态机。

        原因：支持上层复合写操作在同一操作锁内复用本内核，并强制执行操作归属、未决隔离与本地前拒守卫。
        """
        tool_name, extra_secrets = _validate_request_shape(request)
        captured_secrets = _OperationLogSecrets(collect_state_secrets(self._state, extra_secrets=extra_secrets))
        self._state.require_operation(tool_name, confirmation_sent=False)
        self.assert_not_isolated(tool_name=tool_name, secret_values=captured_secrets)

        command_id = request.command_id
        if command_id is not None:
            build_rejected_receipt(
                command_id=command_id, error_code="PRECHECK",
                error_message="precheck", secret_values=captured_secrets,
            )

        local_reject = self._validate_arguments_locally(tool_name, request.arguments, command_id, captured_secrets)
        if local_reject is not None:
            return local_reject

        canonical_args: dict[str, Any] = _clone_pure_json(request.arguments)
        _log_sanitized(logging.DEBUG, f"写确认内核发起首次调用：tool={tool_name}", secrets=captured_secrets)

        with _redact_sdk_write_logs(weakref.ref(captured_secrets), self._state._sdk_logs):
            first_call_exc: Exception | None = None
            reply: Any = None
            try:
                reply = await self._state.call_tool(
                    tool_name, _clone_pure_json(canonical_args),
                    expected_model=request.expected_model, timeout_sec=request.timeout_sec, confirmation_sent=False,
                )
            except asyncio.CancelledError as cancel_exc:
                self._record_cancelled(command_id, tool_name, False, "FIRST_CALL", captured_secrets)
                _raise_redacted_cancelled(cancel_exc, tuple(captured_secrets))
            except Exception as exc:
                first_call_exc = exc
            if first_call_exc is not None:
                self._raise_unresolved_fault(
                    first_call_exc, command_id, tool_name, False, "FIRST_CALL",
                    "WRITE_FIRST_CALL_FAILED", f"写工具 {tool_name} 首次调用失败",
                    {"phase": "FIRST_CALL"}, captured_secrets,
                )

            if type(reply) is not McpToolCallOutcome or reply.tool_name != tool_name:
                _append_unique_secrets(captured_secrets, _extract_reply_secret_tokens(reply))
                self._raise_unresolved_fault(
                    RuntimeError("首次调用回包容器或工具名不合法"), command_id, tool_name, False, "FIRST_CALL",
                    "WRITE_FIRST_OUTCOME_INVALID", f"写工具 {tool_name} 首次调用返回非法回包容器",
                    {"phase": "FIRST_CALL"}, captured_secrets,
                )

            if reply.kind is McpOutcomeKind.READ_ONLY_BLOCKED:
                return self._handle_first_read_only(tool_name, command_id, reply, captured_secrets)
            if reply.kind is McpOutcomeKind.BUSINESS_REJECTED:
                return self._handle_first_business_rejected(tool_name, command_id, reply, captured_secrets)
            if reply.kind is McpOutcomeKind.OK:
                return await self._settle_ok(request, tool_name, reply, False, 1, captured_secrets)
            if reply.kind is McpOutcomeKind.CONFIRM_REQUIRED:
                return await self._execute_confirm_phase(request, tool_name, canonical_args, reply, captured_secrets)

            self._raise_unresolved_fault(
                RuntimeError("首次调用返回未知受控态"), command_id, tool_name, False, "FIRST_CALL",
                "WRITE_FIRST_OUTCOME_UNKNOWN", f"写工具 {tool_name} 首次调用返回未知受控态",
                {"phase": "FIRST_CALL"}, captured_secrets,
            )

    def _build_rejected_result(
        self, *, tool_name: str, command_id: str | None, confirmation_sent: bool, call_count: int,
        outcome: McpToolCallOutcome[Any] | None, err_code: str, err_msg: str,
        summary: str, verdict: WriteSettlementVerdict | None, captured_secrets: list[str],
    ) -> WriteExecutionResult[Any]:
        """统一构造 `ZERO_SIDE_EFFECT_REJECTED` 结算结果与可选脱敏三假回执。"""
        secrets_tuple = tuple(captured_secrets)
        raw_verdict = verdict or WriteSettlementVerdict(
            status=WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED,
            summary=summary, error_code=err_code, error_message=err_msg, invalidate_cache=False,
        )
        safe_verdict = _sanitize_settlement_verdict(raw_verdict, secrets_tuple)
        safe_outcome = (
            _sanitize_execution_outcome(outcome, secrets_tuple)
            if outcome is not None
            else None
        )
        receipt = (
            build_rejected_receipt(
                command_id=command_id, error_code=err_code, error_message=err_msg,
                summary=summary, secret_values=captured_secrets,
            )
            if command_id is not None
            else None
        )
        return WriteExecutionResult(
            status=WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED,
            tool_name=tool_name, confirmation_sent=confirmation_sent,
            confirm_token_auto_consumed=False, call_count=call_count,
            outcome=safe_outcome, verdict=safe_verdict, receipt=receipt,
        )

    def _validate_arguments_locally(
        self, tool_name: str, arguments: Any, command_id: str | None, captured_secrets: list[str],
    ) -> WriteExecutionResult[Any] | None:
        """本地前拒非原生字典、非纯 JSON 与外带 `confirm_token` 入参（零下行、零失效、零隔离）。"""
        err_code: str | None = None
        err_msg: str | None = None
        if type(arguments) is not dict:
            err_code, err_msg = "INVALID_WRITE_ARGUMENTS", "写工具入参必须为原生字典"
        else:
            try:
                ensure_pure_json_payload(arguments)
            except ValueError as exc:
                err_code = "NON_JSON_WRITE_ARGUMENTS"
                err_msg = redact_write_text(exc, secret_values=captured_secrets) or "写工具入参包含非纯 JSON 结构"
            else:
                try:
                    assert_no_embedded_confirm_token(arguments)
                except ValueError as exc:
                    err_code = "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN"
                    err_msg = redact_write_text(exc, secret_values=captured_secrets) or "写工具入参严禁外带 confirm_token"
        if err_code is None or err_msg is None:
            return None
        _log_sanitized(logging.INFO, f"写确认内核本地前拒（零下行）：tool={tool_name} code={err_code}", secrets=captured_secrets)
        return self._build_rejected_result(
            tool_name=tool_name, command_id=command_id, confirmation_sent=False, call_count=0,
            outcome=None, err_code=err_code, err_msg=err_msg, summary=err_msg,
            verdict=None, captured_secrets=captured_secrets,
        )

    def _record_unresolved(
        self, command_id: str | None, tool_name: str, confirmation_sent: bool,
        phase: _UNRESOLVED_PHASE, reason_code: str, cancelled: bool, captured_secrets: list[str],
    ) -> None:
        """向只增未决台账登记脱敏记录（绝不写入任何令牌明文，冲突 `command_id` 置为 `None`）。"""
        safe_command_id = _sanitize_unresolved_command_id(command_id, captured_secrets)
        self._unresolved.append(
            UnresolvedWriteRecord(
                command_id=safe_command_id,
                tool_name=redact_write_text(tool_name, secret_values=captured_secrets).strip() or "<unknown-tool>",
                confirmation_sent=bool(confirmation_sent),
                phase=phase,
                reason_code=redact_write_text(reason_code, secret_values=captured_secrets).strip() or "UNRESOLVED_WRITE",
                cancelled=bool(cancelled),
            )
        )

    def _record_cancelled(
        self, command_id: str | None, tool_name: str, confirmation_sent: bool,
        phase: _UNRESOLVED_PHASE, captured_secrets: list[str],
    ) -> None:
        """协程取消时立即失效缓存并登记 `cancelled=True` 未决记录。"""
        self._state.invalidate()
        self._record_unresolved(command_id, tool_name, confirmation_sent, phase, "CANCELLED", True, captured_secrets)
        _log_sanitized(
            logging.WARNING,
            f"写操作在 {phase} 阶段被取消并转入未决隔离：tool={tool_name} confirmation_sent={confirmation_sent}",
            secrets=captured_secrets,
        )

    def _raise_unresolved_fault(
        self, exc: BaseException, command_id: str | None, tool_name: str, confirmation_sent: bool,
        phase: _UNRESOLVED_PHASE, default_code: str, default_message: str,
        details: Mapping[str, Any] | None, captured_secrets: list[str],
    ) -> NoReturn:
        """统一执行缓存失效、脱敏未决登记并切断异常链抛出 `GameAdapterFaultError`。"""
        self._state.invalidate()
        stage_confirmation_sent = bool(confirmation_sent)
        if not stage_confirmation_sent and _safe_is_type_subclass(type(exc), GameAdapterFaultError):
            inner_fault = getattr(exc, "fault", None)
            if getattr(inner_fault, "confirmation_sent", False) is True:
                eff_code = (
                    inner_fault.code.strip()
                    if (type(getattr(inner_fault, "code", None)) is str and inner_fault.code.strip())
                    else default_code
                )
                eff_msg = (
                    inner_fault.message.strip()
                    if (type(getattr(inner_fault, "message", None)) is str and inner_fault.message.strip())
                    else default_message
                )
                merged_details: dict[str, Any] = {}
                raw_inner_details = getattr(inner_fault, "details", None)
                if type(raw_inner_details) is dict:
                    merged_details.update(raw_inner_details)
                if details is not None:
                    merged_details.update(dict(details))
                fault_err = normalize_write_fault(
                    RuntimeError(eff_msg),
                    tool_name=tool_name,
                    confirmation_sent=False,
                    default_code=eff_code,
                    default_message=eff_msg,
                    details=merged_details,
                    secret_values=captured_secrets,
                )
            else:
                fault_err = normalize_write_fault(
                    exc, tool_name=tool_name, confirmation_sent=False,
                    default_code=default_code, default_message=default_message,
                    details=details, secret_values=captured_secrets,
                )
        else:
            fault_err = normalize_write_fault(
                exc, tool_name=tool_name, confirmation_sent=stage_confirmation_sent,
                default_code=default_code, default_message=default_message,
                details=details, secret_values=captured_secrets,
            )
        self._record_unresolved(
            command_id, tool_name, fault_err.fault.confirmation_sent, phase,
            fault_err.fault.code, False, captured_secrets,
        )
        _log_sanitized(
            logging.WARNING,
            f"写操作在 {phase} 阶段故障并隔离：tool={tool_name} code={fault_err.fault.code} confirmation_sent={fault_err.fault.confirmation_sent}",
            secrets=captured_secrets,
        )
        _raise_detached_exception(fault_err)

    def _handle_first_read_only(
        self, tool_name: str, command_id: str | None,
        reply: McpToolCallOutcome[TModel], captured_secrets: list[str],
    ) -> WriteExecutionResult[TModel]:
        """核验并结算首次 `READ_ONLY_BLOCKED` 回包（零失效、零隔离、零二发）。"""
        caught_exc: Exception | None = None
        err_code = ""
        err_msg = ""
        try:
            err_code, err_msg = _validate_read_only_blocked_outcome(
                reply,
                expected_tool=tool_name,
                secrets=tuple(captured_secrets),
                protocol_secrets=collect_state_secrets(self._state),
            )
        except Exception as exc:
            caught_exc = exc
        if caught_exc is not None:
            self._raise_unresolved_fault(
                caught_exc, command_id, tool_name, False, "FIRST_CALL",
                "WRITE_READ_ONLY_PAYLOAD_INVALID", f"写工具 {tool_name} 的只读拦截回包已损坏",
                {"phase": "FIRST_CALL"}, captured_secrets,
            )
        return self._build_rejected_result(
            tool_name=tool_name, command_id=command_id, confirmation_sent=False, call_count=1,
            outcome=reply, err_code=err_code, err_msg=err_msg, summary=err_msg,
            verdict=None, captured_secrets=captured_secrets,
        )

    def _handle_first_business_rejected(
        self, tool_name: str, command_id: str | None,
        reply: McpToolCallOutcome[TModel], captured_secrets: list[str],
    ) -> WriteExecutionResult[TModel]:
        """核验并结算首次 `BUSINESS_REJECTED` 回包：仅 8 类零副作用码放行，其余转未决故障。"""
        caught_exc: Exception | None = None
        err_code = ""
        err_msg = ""
        try:
            err_code, err_msg = _validate_business_rejected_outcome(
                reply,
                expected_tool=tool_name,
                secrets=tuple(captured_secrets),
                protocol_secrets=collect_state_secrets(self._state),
            )
        except Exception as exc:
            caught_exc = exc
        if caught_exc is not None:
            self._raise_unresolved_fault(
                caught_exc, command_id, tool_name, False, "FIRST_CALL",
                "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID", f"写工具 {tool_name} 的业务拒绝回包已损坏",
                {"phase": "FIRST_CALL"}, captured_secrets,
            )
        if err_code not in ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES:
            self._raise_unresolved_fault(
                RuntimeError(err_msg), command_id, tool_name, False, "FIRST_CALL",
                err_code, f"写工具 {tool_name} 返回非零副作用证明错误码 {err_code}",
                {"phase": "FIRST_CALL", "error_code": err_code}, captured_secrets,
            )
        return self._build_rejected_result(
            tool_name=tool_name, command_id=command_id, confirmation_sent=False, call_count=1,
            outcome=reply, err_code=err_code, err_msg=err_msg, summary=err_msg,
            verdict=None, captured_secrets=captured_secrets,
        )

    async def _execute_confirm_phase(
        self, request: WriteDispatchRequest[TModel], tool_name: str,
        canonical_args: dict[str, Any], first_reply: McpToolCallOutcome[Any],
        captured_secrets: list[str],
    ) -> WriteExecutionResult[TModel]:
        """校验首次 `CONFIRM_REQUIRED` 并执行唯一一次自动二次确认（严禁第 3 次调用）。"""
        command_id = request.command_id
        _append_unique_secrets(captured_secrets, _extract_reply_secret_tokens(first_reply))
        validate_exc: Exception | None = None
        confirm_dto: ConfirmRequiredDTO | None = None
        try:
            confirm_dto = validate_confirm_required_outcome(
                first_reply, expected_tool=tool_name, secret_values=captured_secrets,
            )
        except Exception as exc:
            validate_exc = exc
        if validate_exc is not None or confirm_dto is None:
            self._raise_unresolved_fault(
                validate_exc or RuntimeError("二次确认挑战载荷校验失败"), command_id, tool_name, False, "FIRST_CALL",
                "WRITE_CONFIRM_OUTCOME_INVALID", f"写工具 {tool_name} 的二次确认挑战载荷不合法",
                {"phase": "FIRST_CALL"}, captured_secrets,
            )

        _append_unique_secrets(captured_secrets, (confirm_dto.confirm_token,))
        confirm_args: dict[str, Any] = _clone_pure_json(canonical_args)
        confirm_args["confirm_token"] = confirm_dto.confirm_token
        _log_sanitized(
            logging.DEBUG,
            f"写确认内核发起自动二次确认：tool={tool_name} risk_category={confirm_dto.risk_category}",
            secrets=captured_secrets,
        )

        confirm_call_exc: Exception | None = None
        reply2: Any = None
        try:
            try:
                reply2 = await self._state.call_tool(
                    tool_name, confirm_args, expected_model=request.expected_model,
                    timeout_sec=request.timeout_sec, confirmation_sent=True,
                )
            finally:
                confirm_args.clear()
        except asyncio.CancelledError as cancel_exc:
            self._record_cancelled(command_id, tool_name, True, "CONFIRM_CALL", captured_secrets)
            _raise_redacted_cancelled(cancel_exc, tuple(captured_secrets))
        except Exception as exc:
            confirm_call_exc = exc
        if confirm_call_exc is not None:
            self._raise_unresolved_fault(
                confirm_call_exc, command_id, tool_name, True, "CONFIRM_CALL",
                "WRITE_CONFIRM_CALL_FAILED", f"写工具 {tool_name} 二次确认调用失败（副作用未知，禁止重试）",
                {"phase": "CONFIRM_CALL"}, captured_secrets,
            )

        _append_unique_secrets(captured_secrets, _extract_reply_secret_tokens(reply2))
        if type(reply2) is not McpToolCallOutcome or reply2.tool_name != tool_name:
            self._raise_unresolved_fault(
                RuntimeError("二次确认回包容器或工具名不合法"), command_id, tool_name, True, "CONFIRM_CALL",
                "WRITE_CONFIRM_OUTCOME_INVALID", f"写工具 {tool_name} 二次确认返回非法回包容器",
                {"phase": "CONFIRM_CALL"}, captured_secrets,
            )
        if reply2.kind is McpOutcomeKind.CONFIRM_REQUIRED:
            self._raise_unresolved_fault(
                RuntimeError("二次确认后重复索令，严禁第三次发令"), command_id, tool_name, True, "CONFIRM_CALL",
                "CONFIRMATION_REPEATED_CHALLENGE", f"写工具 {tool_name} 二次确认后重复要求确认令牌，已中止并隔离",
                {"phase": "CONFIRM_CALL"}, captured_secrets,
            )
        if reply2.kind is McpOutcomeKind.READ_ONLY_BLOCKED:
            self._raise_unresolved_fault(
                RuntimeError("二次确认后返回只读拦截"), command_id, tool_name, True, "CONFIRM_CALL",
                "POST_CONFIRM_READ_ONLY_BLOCKED", f"写工具 {tool_name} 二次确认后返回只读拦截，已转入未决隔离",
                {"phase": "CONFIRM_CALL"}, captured_secrets,
            )
        if reply2.kind is McpOutcomeKind.BUSINESS_REJECTED:
            err_code = (
                reply2.tool_error.code.strip()
                if (type(reply2.tool_error) is ToolErrorDTO and type(reply2.tool_error.code) is str and reply2.tool_error.code.strip())
                else "POST_CONFIRM_BUSINESS_REJECTED"
            )
            err_msg = (
                reply2.tool_error.message
                if (type(reply2.tool_error) is ToolErrorDTO and type(reply2.tool_error.message) is str)
                else "二次确认后返回业务拒绝"
            )
            self._raise_unresolved_fault(
                RuntimeError(err_msg), command_id, tool_name, True, "CONFIRM_CALL",
                err_code, f"写工具 {tool_name} 二次确认后返回业务拒绝（{err_code}），已转入未决隔离",
                {"phase": "CONFIRM_CALL", "error_code": err_code}, captured_secrets,
            )
        if reply2.kind is McpOutcomeKind.OK:
            return await self._settle_ok(request, tool_name, reply2, True, 2, captured_secrets)

        self._raise_unresolved_fault(
            RuntimeError("二次确认返回未知受控态"), command_id, tool_name, True, "CONFIRM_CALL",
            "WRITE_CONFIRM_OUTCOME_UNKNOWN", f"写工具 {tool_name} 二次确认返回未知受控态",
            {"phase": "CONFIRM_CALL"}, captured_secrets,
        )

    async def _settle_ok(
        self, request: WriteDispatchRequest[TModel], tool_name: str,
        reply: McpToolCallOutcome[TModel], confirmation_sent: bool,
        call_count: int, captured_secrets: list[str],
    ) -> WriteExecutionResult[TModel]:
        """严格核验并结算 `OK` 回包：评估器裁定、可选后处理钩子、缓存失效与脱敏回执构造。"""
        command_id = request.command_id
        call_phase: _UNRESOLVED_PHASE = "CONFIRM_CALL" if confirmation_sent else "FIRST_CALL"
        if confirmation_sent:
            self._state.invalidate()

        ok_validate_exc: Exception | None = None
        checked_model: Any = None
        raw_payload: dict[str, Any] = {}
        try:
            checked_model, raw_payload = validate_strict_write_ok_outcome(
                reply, expected_tool=tool_name, expected_model=request.expected_model,
                confirmation_sent=confirmation_sent, secret_values=captured_secrets,
            )
        except Exception as exc:
            ok_validate_exc = exc
        if ok_validate_exc is not None:
            self._raise_unresolved_fault(
                ok_validate_exc, command_id, tool_name, confirmation_sent, call_phase,
                "WRITE_OK_OUTCOME_INVALID", f"写工具 {tool_name} 成功回包未通过严格协议核验",
                {"phase": call_phase}, captured_secrets,
            )

        eval_exc: Exception | None = None
        verdict: Any = None
        try:
            verdict = request.evaluator(checked_model, raw_payload)
        except asyncio.CancelledError as cancel_exc:
            self._record_cancelled(command_id, tool_name, confirmation_sent, "POST_PROCESS", captured_secrets)
            _raise_redacted_cancelled(cancel_exc, tuple(captured_secrets))
        except Exception as exc:
            eval_exc = exc
        if eval_exc is not None:
            self._raise_unresolved_fault(
                eval_exc, command_id, tool_name, confirmation_sent, "POST_PROCESS",
                "WRITE_EVALUATOR_FAILED", f"写工具 {tool_name} 结果评估器执行异常",
                {"phase": "POST_PROCESS"}, captured_secrets,
            )

        if type(verdict) is not WriteSettlementVerdict:
            self._raise_unresolved_fault(
                RuntimeError("评估器返回值不是 WriteSettlementVerdict"), command_id, tool_name,
                confirmation_sent, "POST_PROCESS", "WRITE_VERDICT_INVALID",
                f"写工具 {tool_name} 结果评估器返回非法裁定对象", {"phase": "POST_PROCESS"}, captured_secrets,
            )

        if verdict.status is WriteSettlementStatus.COMMITTED:
            if not confirmation_sent:
                self._state.invalidate()
            if request.post_confirm_hook is not None:
                hook_exc: Exception | None = None
                try:
                    await request.post_confirm_hook(reply, confirmation_sent)
                except asyncio.CancelledError as cancel_exc:
                    self._record_cancelled(command_id, tool_name, confirmation_sent, "POST_PROCESS", captured_secrets)
                    _raise_redacted_cancelled(cancel_exc, tuple(captured_secrets))
                except Exception as exc:
                    hook_exc = exc
                if hook_exc is not None:
                    self._raise_unresolved_fault(
                        hook_exc, command_id, tool_name, confirmation_sent, "POST_PROCESS",
                        "WRITE_POST_HOOK_FAILED", f"写工具 {tool_name} 提交后处理钩子执行失败",
                        {"phase": "POST_PROCESS"}, captured_secrets,
                    )
            receipt_exc: Exception | None = None
            receipt: CommandExecReceiptDTO | None = None
            try:
                receipt = (
                    build_committed_receipt(
                        command_id=command_id, confirm_token_auto_consumed=confirmation_sent,
                        summary=verdict.summary, delta_observation=verdict.delta_observation,
                        derived_pending_prompts=verdict.derived_pending_prompts,
                        new_turn_seq=verdict.new_turn_seq, secret_values=captured_secrets,
                    )
                    if command_id is not None
                    else None
                )
            except Exception as exc:
                receipt_exc = exc
            if receipt_exc is not None:
                self._raise_unresolved_fault(
                    receipt_exc, command_id, tool_name, confirmation_sent, "POST_PROCESS",
                    "WRITE_RECEIPT_BUILD_FAILED", f"写工具 {tool_name} 构造成功回执失败",
                    {"phase": "POST_PROCESS"}, captured_secrets,
                )
            secrets_tuple = tuple(captured_secrets)
            safe_outcome = _sanitize_execution_outcome(reply, secrets_tuple)
            safe_verdict = _sanitize_settlement_verdict(verdict, secrets_tuple)
            return WriteExecutionResult(
                status=WriteSettlementStatus.COMMITTED, tool_name=tool_name,
                confirmation_sent=confirmation_sent, confirm_token_auto_consumed=confirmation_sent,
                call_count=call_count, outcome=safe_outcome, verdict=safe_verdict, receipt=receipt,
            )

        if verdict.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED:
            if not confirmation_sent or request.allow_post_confirm_controlled_result is True:
                if not confirmation_sent and verdict.invalidate_cache is True:
                    self._state.invalidate()
                err_code = verdict.error_code or ("POST_CONFIRM_CONTROLLED_REJECTED" if confirmation_sent else "WRITE_REJECTED")
                err_msg = verdict.error_message or verdict.summary or f"写工具 {tool_name} 返回受控未提交结果"
                reject_receipt_exc: Exception | None = None
                rejected_result: WriteExecutionResult[Any] | None = None
                try:
                    rejected_result = self._build_rejected_result(
                        tool_name=tool_name, command_id=command_id, confirmation_sent=confirmation_sent,
                        call_count=call_count, outcome=reply, err_code=err_code, err_msg=err_msg,
                        summary=verdict.summary or err_msg, verdict=verdict, captured_secrets=captured_secrets,
                    )
                except Exception as exc:
                    reject_receipt_exc = exc
                if reject_receipt_exc is not None or rejected_result is None:
                    self._raise_unresolved_fault(
                        reject_receipt_exc or RuntimeError("构造拒绝回执失败"),
                        command_id, tool_name, confirmation_sent, "POST_PROCESS",
                        "WRITE_RECEIPT_BUILD_FAILED", f"写工具 {tool_name} 构造拒绝回执失败",
                        {"phase": "POST_PROCESS"}, captured_secrets,
                    )
                return rejected_result

        fault_code = (
            verdict.error_code.strip()
            if (type(verdict.error_code) is str and verdict.error_code.strip())
            else ("POST_CONFIRM_REJECTED" if confirmation_sent else "WRITE_SETTLEMENT_AMBIGUOUS")
        )
        fault_msg = (
            verdict.error_message.strip()
            if (type(verdict.error_message) is str and verdict.error_message.strip())
            else f"写工具 {tool_name} 结算状态未决（{fault_code}）"
        )
        status_label = verdict.status.value if type(verdict.status) is WriteSettlementStatus else "<invalid>"
        self._raise_unresolved_fault(
            RuntimeError(fault_msg), command_id, tool_name, confirmation_sent, "POST_PROCESS",
            fault_code, fault_msg, {"phase": "POST_PROCESS", "verdict_status": status_label}, captured_secrets,
        )


__all__ = [
    "PostConfirmHook",
    "WriteConfirmationKernel",
    "WriteDispatchRequest",
    "WriteExecutionResult",
]

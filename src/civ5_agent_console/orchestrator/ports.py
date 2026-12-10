"""Civ5 Agent Console 模块 4 跨子包抽象端口、回调委托与脱敏异常契约（`orchestrator.ports`）。

模块职责：
    作为模块 4 四大无头核心子包（`foundation`、`game_adapter`、`agent_graph`、`control_plane`）
    及交互壳（`M6-Lite` / 未来 `M6 TUI`）之间唯一允许跨边界共享的抽象行为契约锚点，集中定义：
    1. 3 个跨边界回调委托类型别名（`StreamEventCallback`、`EventSubscriberStream`、`LlmCancelTrigger`）；
    2. 统一密钥脱敏助手 `redact_orchestrator_secrets` 与 5 个跨包分层领域异常类
       （`Civ5OrchestratorError`、`GameAdapterFaultError`、`MediaAssetNotFoundError`、
       `GateInterruptMismatchError`、`OrchestratorConfigError`）；
    3. 全部 12 个 `@runtime_checkable` `typing.Protocol` 抽象端口（4 个 `foundation` 端口、
       3 个 `game_adapter` 端口、1 个 `agent_graph` 端口、4 个 `control_plane` 端口）。

依赖边界与关联红线（M4-R01 ~ M4-R08 / C0-D3 / AC-02 / AC-03 / AC-07 / AC-08）：
    - 运行期仅允许导入 Python 标准库与 `civ5_agent_console.schemas.*`；
    - `langgraph` 类型（`BaseCheckpointSaver`、`CompiledStateGraph`）严格置于 `if TYPE_CHECKING:` 块内，
      配合 `from __future__ import annotations` 保证导入本模块零急切加载 `langgraph` 与重依赖；
    - 严禁导入 `mcp_server.*`、`llm_gateway.*`、`orchestrator.{foundation,game_adapter,agent_graph,control_plane}.*`、
      `cli_console.*`、`textual` 或任何 UI/Web 框架；
    - 严禁调用 `print()`、直接访问 `sys.stdout` 或包含任何具体业务/I/O 实现。
"""

from __future__ import annotations

import copy
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeAlias, runtime_checkable

from civ5_agent_console.schemas.events import (
    OrchestratorEventDTO,
    PlayerDelegationDTO,
    SessionStatusDTO,
    UrgentInterjectionDTO,
)
from civ5_agent_console.schemas.jev import (
    JevStepTrajectoryDTO,
    KevEvalRequestDTO,
    KevEvalResultDTO,
    M4ModelRoleEnum,
    Tier2TraceRecordDTO,
    Tier3InFlightMarkerDTO,
)
from civ5_agent_console.schemas.llm import (
    RouteTargetDTO,
    StreamEvent,
    ToolCallDTO,
    ToolSpecDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    AtomicGameCommandDTO,
    AutonomyModeEnum,
    CommandExecReceiptDTO,
    GameAdapterFaultDTO,
    GraphMessageRecordDTO,
    HandoffDocumentDTO,
    HumanGateReplyDTO,
    ImageRefDTO,
    MapViewportSpecDTO,
    ModelStepOutcomeDTO,
    ReadOnlyToolResultDTO,
    ShortCodeEntryDTO,
    StrategicLedgerDTO,
    TailSyncOutcomeDTO,
    TurnBlockerSummaryDTO,
    TurnMemoryBundleDTO,
    TurnSyncContextDTO,
    UnitSurvivalSnapshotDTO,
    UnitTacticalSnapshotDTO,
)

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from langgraph.graph.state import CompiledStateGraph


# =============================================================================
# 一、 跨边界回调委托类型别名（3 个）
# =============================================================================

StreamEventCallback: TypeAlias = Callable[[StreamEvent], Awaitable[None]]
"""单步 LLM 流式片段回调委托签名：`(StreamEvent) -> Awaitable[None]`。"""

EventSubscriberStream: TypeAlias = Callable[[], AsyncIterator[OrchestratorEventDTO]]
"""控制平面下行事件异步订阅流工厂委托签名：`() -> AsyncIterator[OrchestratorEventDTO]`。"""

LlmCancelTrigger: TypeAlias = Callable[[str], None]
"""在途 LLM 生成非阻塞取消触发器委托签名：`(reason: str) -> None`。"""


# =============================================================================
# 二、 凭证脱敏助手与跨包统一异常体系（5 个异常类）
# =============================================================================

REDACTED_PLACEHOLDER: str = "***REDACTED***"

# 预编译凭证脱敏正则：覆盖常见 API Key、Bearer Token 与键值形式凭据，保留键名/前缀便于排障
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), REDACTED_PLACEHOLDER),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}"), rf"\1{REDACTED_PLACEHOLDER}"),
    (
        re.compile(
            r"(?i)((?:api[_-]?key|secret[_-]?key|access[_-]?token|private[_-]?key|"
            r"authorization|auth[_-]?token|password|passwd)"
            r"""\s*[:=]\s*["']?)[^\s"',;}\]]{4,}(["']?)"""
        ),
        rf"\g<1>{REDACTED_PLACEHOLDER}\g<2>",
    ),
)

# 结构化 `details` 中视为敏感凭据键的关键词模式：匹配时直接遮蔽其标量字符串值
_SENSITIVE_KEY_PATTERN: re.Pattern[str] = re.compile(
    r"(?i)(?:^|[_\-.])(?:api[_-]?key|secret|token|authorization|password|passwd|private[_-]?key|credential)(?:$|[_\-.])"
)


def _normalize_secret_values(secret_values: Iterable[str]) -> tuple[str, ...]:
    """规范化并按长度降序去重待脱敏的敏感明文集合。

    做什么：
        兼容单字符串误传与可迭代集合，过滤空字符串及纯空白项，并按长度降序排序。

    为什么这么做：
        按长度降序替换可防止短子串抢先部分替换导致长密钥残留片段；
        拦截单字符串误传可避免将单个密钥拆解成单字符把整段文本全部破坏。
    """
    if isinstance(secret_values, str):
        candidates: Iterable[str] = (secret_values,)
    else:
        candidates = secret_values

    unique = {
        val
        for val in candidates
        if isinstance(val, str) and val.strip() != ""
    }
    return tuple(sorted(unique, key=len, reverse=True))


def redact_orchestrator_secrets(text: str, secret_values: Iterable[str] = ()) -> str:
    """对编排器异常消息与诊断文本执行不可逆凭证脱敏。

    做什么：
        依次将显式传入的运行期敏感明文及 `sk-...`、`Bearer ...`、`api_key=...` 等
        常见凭证格式替换为固定占位符 `REDACTED_PLACEHOLDER`。

    为什么这么做（C0-D3 / AC-08）：
        编排器异常消息经常直接透传至 `GateInterruptPayloadDTO`、下行事件流与 CLI/TUI 终端，
        必须在异常构造边界强制脱敏，确保零明文凭证泄露。

    参数：
        text: 待脱敏的原始文本。
        secret_values: 可选的运行期敏感明文集合。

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


def _is_sensitive_key(key: Any) -> bool:
    """判断字典键名是否代表凭证/密钥类敏感字段。"""
    return isinstance(key, str) and bool(_SENSITIVE_KEY_PATTERN.search(key))


def _safe_repr(value: Any, secret_values: tuple[str, ...]) -> str:
    """安全获取对象的脱敏文本表示，避免 `__repr__` 抛异常中断领域异常构造。"""
    try:
        raw_text = repr(value)
    except Exception:
        return f"<unreprable:{type(value).__name__}>"
    return redact_orchestrator_secrets(raw_text, secret_values)


def _safe_key_to_str(raw_key: Any, secret_values: tuple[str, ...]) -> str:
    """安全将映射键转为脱敏字符串，避免非字符串键 `__str__` 抛异常中断领域异常构造。"""
    if isinstance(raw_key, str):
        return redact_orchestrator_secrets(raw_key, secret_values)
    try:
        raw_text = str(raw_key)
    except Exception:
        return f"<unstrable:{type(raw_key).__name__}>"
    return redact_orchestrator_secrets(raw_text, secret_values)


def _mask_sensitive_normalized_value(value: Any) -> Any:
    """对敏感键对应的规范化值执行递归遮蔽（覆盖字符串、嵌套映射、列表、元组及模型展开字典）。"""
    if isinstance(value, str):
        return REDACTED_PLACEHOLDER if value.strip() else value
    if isinstance(value, Mapping):
        return {k: _mask_sensitive_normalized_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_sensitive_normalized_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_mask_sensitive_normalized_value(item) for item in value)
    return value


def _redact_value(
    value: Any,
    secret_values: tuple[str, ...],
    *,
    _seen: set[int] | None = None,
) -> Any:
    """递归脱敏字符串、容器、Pydantic 模型及未知对象并生成可安全序列化的全新副本。

    做什么：
        1. 字符串执行 `redact_orchestrator_secrets`；
        2. 原始标量（`None`/`bool`/`int`/`float`）原样返回；
        3. `Mapping`/`list`/`tuple`/`set`/`frozenset` 与支持 `model_dump()` 的模型对象
           递归遍历脱敏，并带 `_seen` 防循环引用；
        4. 在 `Mapping` 分支中先规范化值，再对敏感键应用统一遮蔽，避免 `bytes`/`bytearray`/`Path`
           及嵌套模型中的非字符串凭证经转换后逃逸；
        5. `model_dump()` 或 `repr()` 失败时返回固定安全占位符，绝不覆盖原始领域异常。
    """
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact_orchestrator_secrets(value, secret_values)
    if isinstance(value, (bytes, bytearray)):
        decoded = bytes(value).decode("utf-8", errors="replace")
        return redact_orchestrator_secrets(decoded, secret_values)
    if isinstance(value, Path):
        return redact_orchestrator_secrets(str(value), secret_values)

    seen = set() if _seen is None else _seen
    obj_id = id(value)
    if obj_id in seen:
        return "<circular_ref>"

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        seen.add(obj_id)
        try:
            try:
                dumped = model_dump(mode="python")
            except TypeError:
                dumped = model_dump()
            return _redact_value(dumped, secret_values, _seen=seen)
        except Exception:
            return f"<unserializable:{type(value).__name__}>"
        finally:
            seen.remove(obj_id)

    if isinstance(value, (Mapping, list, tuple, set, frozenset)):
        seen.add(obj_id)
        try:
            if isinstance(value, Mapping):
                result: dict[str, Any] = {}
                for raw_key, item in value.items():
                    safe_key = _safe_key_to_str(raw_key, secret_values)
                    normalized_item = _redact_value(item, secret_values, _seen=seen)
                    if _is_sensitive_key(raw_key) or _is_sensitive_key(safe_key):
                        result[safe_key] = _mask_sensitive_normalized_value(normalized_item)
                    else:
                        result[safe_key] = normalized_item
                return result
            if isinstance(value, list):
                return [_redact_value(item, secret_values, _seen=seen) for item in value]
            if isinstance(value, tuple):
                return tuple(_redact_value(item, secret_values, _seen=seen) for item in value)
            if isinstance(value, set):
                return [_redact_value(item, secret_values, _seen=seen) for item in value]
            return [_redact_value(item, secret_values, _seen=seen) for item in value]
        finally:
            seen.remove(obj_id)

    return _safe_repr(value, secret_values)


class Civ5OrchestratorError(Exception):
    """模块 4 跨包统一领域异常基类（只读不可篡改属性 + 脱敏 + 深拷贝快照导出）。

    做什么：
        封装规范化错误码 `code`、已脱敏可读错误描述 `message`、可重试标记 `retryable`
        与已脱敏独立副本 `details`，全部以只读属性暴露，并通过 `to_dict()` 提供可安全
        JSON 序列化的深拷贝脱敏快照。

    为什么这么做（C0-D3 / AC-08）：
        统一 `foundation`、`game_adapter`、`agent_graph` 与 `control_plane` 之间的跨包异常语义，
        在构造期与只读出口双重阻断敏感凭证泄露，防止构造后就地改写绕过脱敏护栏。

    参数：
        code: 非空错误码字符串（去除首尾空白后为空或非字符串时抛出 `ValueError`）。
        message: 可读错误描述（构造期强制脱敏）。
        retryable: 指示调用方或人类闸门是否建议重试该操作。
        details: 可选结构化诊断上下文映射（递归脱敏并生成独立副本）。
        secret_values: 可选运行期敏感明文集合，用于执行字面量级精确遮蔽。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        details: Mapping[str, Any] | None = None,
        secret_values: Iterable[str] = (),
    ) -> None:
        if not isinstance(code, str) or not code.strip():
            raise ValueError("Civ5OrchestratorError.code 必须为非空字符串")
        if not isinstance(message, str):
            raise TypeError("Civ5OrchestratorError.message 必须为字符串")
        if details is not None and not isinstance(details, Mapping):
            raise TypeError("Civ5OrchestratorError.details 必须为 Mapping 或 None")

        normalized_secrets = _normalize_secret_values(secret_values)
        self._secret_values: tuple[str, ...] = normalized_secrets
        self._code: str = redact_orchestrator_secrets(code.strip(), normalized_secrets)
        self._message: str = redact_orchestrator_secrets(message, normalized_secrets)
        self._retryable: bool = bool(retryable)
        self._details: dict[str, Any] = (
            dict(_redact_value(details, normalized_secrets)) if details is not None else {}
        )
        super().__init__(f"[{self._code}] {self._message}")

    @property
    def code(self) -> str:
        """返回只读且已脱敏的规范化错误码。"""
        return self._code

    @property
    def message(self) -> str:
        """返回只读且已脱敏的可读错误描述。"""
        return self._message

    @property
    def retryable(self) -> bool:
        """返回指示调用方是否建议重试该操作的只读布尔标记。"""
        return self._retryable

    @property
    def details(self) -> dict[str, Any]:
        """返回已脱敏诊断上下文字典的独立深拷贝，防止外部就地篡改异常内部状态。"""
        return copy.deepcopy(self._details)

    def __str__(self) -> str:
        """返回与快照数据源严格一致的脱敏格式化异常文本。"""
        return f"[{self._code}] {self._message}"

    def to_dict(self) -> dict[str, Any]:
        """导出可 JSON 序列化的脱敏异常快照字典（出口再次保障脱敏与深拷贝隔离）。

        做什么：
            返回包含异常类名、错误码、脱敏消息、可重试标志及 `details` 独立脱敏深拷贝的字典。

        为什么这么做：
            隔离外部日志/序列化消费方对字典的就地修改，确保异常实例内部状态不可被外部污染。
        """
        return {
            "error_type": type(self).__name__,
            "code": redact_orchestrator_secrets(self._code, self._secret_values),
            "message": redact_orchestrator_secrets(self._message, self._secret_values),
            "retryable": self._retryable,
            "details": _redact_value(self._details, self._secret_values),
        }


class GameAdapterFaultError(Civ5OrchestratorError):
    """游戏适配器不可自愈基础设施故障异常（封装结构化 `GameAdapterFaultDTO`）。

    做什么：
        包装底层 MCP 断连、超时或子进程崩溃形成的 `GameAdapterFaultDTO`，
        对外直接暴露已脱敏的只读 `fault` 与 `confirmation_sent` 属性。

    为什么这么做（M4-R06 / AC-08）：
        供 `agent_graph` 确定性节点统一捕获并路由至 `HumanGateNode`（`INFRA_FAULT_RECOVERY`），
        同时通过 `confirmation_sent` 精确区分“零副作用发令前失败”与“二次确认已发出结果未知需冻结防双花”。
    """

    def __init__(
        self,
        fault: GameAdapterFaultDTO,
        *,
        message: str | None = None,
        details: Mapping[str, Any] | None = None,
        secret_values: Iterable[str] = (),
    ) -> None:
        if not isinstance(fault, GameAdapterFaultDTO):
            raise TypeError("GameAdapterFaultError.fault 必须为 GameAdapterFaultDTO 实例")

        normalized_secrets = _normalize_secret_values(secret_values)
        sanitized_fault = GameAdapterFaultDTO(
            code=redact_orchestrator_secrets(fault.code, normalized_secrets),
            message=redact_orchestrator_secrets(fault.message, normalized_secrets),
            tool_name=(
                redact_orchestrator_secrets(fault.tool_name, normalized_secrets)
                if fault.tool_name is not None
                else None
            ),
            retryable=fault.retryable,
            confirmation_sent=fault.confirmation_sent,
            details=dict(_redact_value(fault.details, normalized_secrets)),
        )
        self._fault: GameAdapterFaultDTO = sanitized_fault

        merged_details: dict[str, Any] = copy.deepcopy(sanitized_fault.details)
        if details is not None:
            if not isinstance(details, Mapping):
                raise TypeError("GameAdapterFaultError.details 必须为 Mapping 或 None")
            merged_details.update(dict(_redact_value(details, normalized_secrets)))
        merged_details["confirmation_sent"] = sanitized_fault.confirmation_sent
        if sanitized_fault.tool_name is not None:
            merged_details["tool_name"] = sanitized_fault.tool_name

        super().__init__(
            code=sanitized_fault.code,
            message=sanitized_fault.message if message is None else message,
            retryable=sanitized_fault.retryable,
            details=merged_details,
            secret_values=normalized_secrets,
        )

    @property
    def fault(self) -> GameAdapterFaultDTO:
        """返回已脱敏的 `GameAdapterFaultDTO` 独立拷贝，防止外部就地篡改。"""
        return self._fault.model_copy(deep=True)

    @property
    def confirmation_sent(self) -> bool:
        """指示高危指令二次确认（`confirm_token`）是否在故障前已向底层发出。"""
        return self._fault.confirmation_sent

    def to_dict(self) -> dict[str, Any]:
        """导出包含 `confirmation_sent` 与脱敏 `fault` 快照的异常字典。"""
        snapshot = super().to_dict()
        snapshot["confirmation_sent"] = self._fault.confirmation_sent
        snapshot["fault"] = _redact_value(
            self._fault.model_dump(mode="json"),
            self._secret_values,
        )
        return snapshot


class MediaAssetNotFoundError(Civ5OrchestratorError):
    """不可变态势图资产缺失或索引失效异常。

    做什么：
        在 `MediaAssetStorePort.resolve_local_path` 或元数据查询找不到对应 `image_ref_id` 时抛出，
        并以只读属性暴露已脱敏的 `image_ref_id`。

    为什么这么做（AC-08）：
        让 `ModelFactory` 出站读图与 `M6-Lite` 本地看图 HUD 能明确区分“资产索引失效”与其他 I/O 错误。
    """

    def __init__(
        self,
        image_ref_id: str,
        message: str | None = None,
        *,
        code: str = "MEDIA_ASSET_NOT_FOUND",
        retryable: bool = False,
        details: Mapping[str, Any] | None = None,
        secret_values: Iterable[str] = (),
    ) -> None:
        if not isinstance(image_ref_id, str) or not image_ref_id.strip():
            raise ValueError("MediaAssetNotFoundError.image_ref_id 必须为非空字符串")

        normalized_secrets = _normalize_secret_values(secret_values)
        self._image_ref_id: str = redact_orchestrator_secrets(
            image_ref_id.strip(),
            normalized_secrets,
        )
        resolved_message = (
            f"未找到态势图资产: {self._image_ref_id}" if message is None else message
        )
        merged_details: dict[str, Any] = {}
        if details is not None:
            if not isinstance(details, Mapping):
                raise TypeError("MediaAssetNotFoundError.details 必须为 Mapping 或 None")
            merged_details.update(dict(details))
        merged_details["image_ref_id"] = self._image_ref_id

        super().__init__(
            code=code,
            message=resolved_message,
            retryable=retryable,
            details=merged_details,
            secret_values=normalized_secrets,
        )

    @property
    def image_ref_id(self) -> str:
        """返回只读且已脱敏的缺失态势图资产引用 ID。"""
        return self._image_ref_id

    def to_dict(self) -> dict[str, Any]:
        """导出包含 `image_ref_id` 的脱敏异常快照字典。"""
        snapshot = super().to_dict()
        snapshot["image_ref_id"] = redact_orchestrator_secrets(
            self._image_ref_id,
            self._secret_values,
        )
        return snapshot


class GateInterruptMismatchError(Civ5OrchestratorError):
    """人类闸门批复 `interrupt_id` 幂等不匹配异常。

    做什么：
        在 `ControlPlaneFacadePort.submit_gate_reply` 收到过期、重复或错误的 `interrupt_id`
        时抛出，并以只读属性暴露 `expected_interrupt_id` 与 `received_interrupt_id`。

    为什么这么做（AC-08）：
        阻断重复点击或旧页面残留提交误唤醒错误的 `HumanGateNode` 断点，保障闸门恢复幂等性。
    """

    def __init__(
        self,
        expected_interrupt_id: str | None,
        received_interrupt_id: str | None,
        message: str | None = None,
        *,
        code: str = "GATE_INTERRUPT_MISMATCH",
        retryable: bool = False,
        details: Mapping[str, Any] | None = None,
        secret_values: Iterable[str] = (),
    ) -> None:
        if expected_interrupt_id is not None and not isinstance(expected_interrupt_id, str):
            raise TypeError("GateInterruptMismatchError.expected_interrupt_id 必须为 str 或 None")
        if received_interrupt_id is not None and not isinstance(received_interrupt_id, str):
            raise TypeError("GateInterruptMismatchError.received_interrupt_id 必须为 str 或 None")

        normalized_secrets = _normalize_secret_values(secret_values)
        self._expected_interrupt_id: str | None = (
            redact_orchestrator_secrets(expected_interrupt_id, normalized_secrets)
            if expected_interrupt_id is not None
            else None
        )
        self._received_interrupt_id: str | None = (
            redact_orchestrator_secrets(received_interrupt_id, normalized_secrets)
            if received_interrupt_id is not None
            else None
        )
        resolved_message = (
            f"人类闸门 interrupt_id 不匹配: expected={self._expected_interrupt_id!r}, "
            f"received={self._received_interrupt_id!r}"
            if message is None
            else message
        )
        merged_details: dict[str, Any] = {}
        if details is not None:
            if not isinstance(details, Mapping):
                raise TypeError("GateInterruptMismatchError.details 必须为 Mapping 或 None")
            merged_details.update(dict(details))
        merged_details["expected_interrupt_id"] = self._expected_interrupt_id
        merged_details["received_interrupt_id"] = self._received_interrupt_id

        super().__init__(
            code=code,
            message=resolved_message,
            retryable=retryable,
            details=merged_details,
            secret_values=normalized_secrets,
        )

    @property
    def expected_interrupt_id(self) -> str | None:
        """返回只读且已脱敏的当前挂起闸门期望 `interrupt_id`。"""
        return self._expected_interrupt_id

    @property
    def received_interrupt_id(self) -> str | None:
        """返回只读且已脱敏的实际收到批复 `interrupt_id`。"""
        return self._received_interrupt_id

    def to_dict(self) -> dict[str, Any]:
        """导出包含 `expected_interrupt_id` 与 `received_interrupt_id` 的脱敏异常快照字典。"""
        snapshot = super().to_dict()
        snapshot["expected_interrupt_id"] = (
            redact_orchestrator_secrets(self._expected_interrupt_id, self._secret_values)
            if self._expected_interrupt_id is not None
            else None
        )
        snapshot["received_interrupt_id"] = (
            redact_orchestrator_secrets(self._received_interrupt_id, self._secret_values)
            if self._received_interrupt_id is not None
            else None
        )
        return snapshot


class OrchestratorConfigError(Civ5OrchestratorError):
    """模块 4 编排器配置非法、依赖缺失或运行期装配校验失败异常。

    做什么：
        在工作目录、Checkpointer 路径、模型角色路由或编排参数校验不通过时抛出。

    为什么这么做（AC-08）：
        在启动与配置阶段严格快速失败，避免带着非法配置进入游戏写操作或长循环。
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "ORCHESTRATOR_CONFIG_INVALID",
        retryable: bool = False,
        details: Mapping[str, Any] | None = None,
        secret_values: Iterable[str] = (),
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            retryable=retryable,
            details=details,
            secret_values=secret_values,
        )


# =============================================================================
# 三、 包 4（`foundation`）对外提供的抽象端口（4 个）
# =============================================================================


@runtime_checkable
class MediaAssetStorePort(Protocol):
    """不可变态势图资产存储端口（由 `foundation` 提供）。

    做什么：
        隔离离屏渲染 PNG 的落盘写入、按 `image_ref_id` 延迟解析本地路径及元数据/短码查询。

    为什么这么做（M4-R04）：
        确保 LangGraph `State` 与 Checkpointer 中只保存轻量 `ImageRefDTO`，零二进制/Base64 入库。
    """

    async def put_png(
        self,
        game_id: str,
        turn_number: int,
        png_bytes: bytes,
        viewport: MapViewportSpecDTO,
        short_codes: Sequence[ShortCodeEntryDTO],
    ) -> ImageRefDTO:
        """异步落盘渲染 PNG 与视口/短码元数据，返回全局唯一不可变 `ImageRefDTO`。"""
        ...

    def resolve_local_path(self, image_ref_id: str) -> Path:
        """校验并解析 `image_ref_id` 对应的本地磁盘 PNG 绝对路径，缺失时抛 `MediaAssetNotFoundError`。"""
        ...

    async def get_asset_meta(
        self,
        image_ref_id: str,
    ) -> tuple[ImageRefDTO, list[ShortCodeEntryDTO]]:
        """按资产 ID 异步读取 `ImageRefDTO` 与其锚定的短码索引快照。"""
        ...

    async def list_turn_assets(self, game_id: str, turn_number: int) -> list[ImageRefDTO]:
        """异步列出指定对局与回合已生成的全部态势图引用列表。"""
        ...


@runtime_checkable
class HandoffStorePort(Protocol):
    """跨回合两段式交接文书与长期战略账本存储端口（由 `foundation` 提供）。

    做什么：
        管理按 `game_id` 隔离的长期战略账本、每回合终版交接文书的加载、历史检索与原子提交。

    为什么这么做：
        支撑 `TurnInitNode` 组装静态记忆块、`read_handoff_history` 只读工具翻阅历史档案
        及 `TurnTailSyncNode` 落盘跨回合闭环记忆。
    """

    async def load_turn_memory(
        self,
        game_id: str,
        current_turn: int,
        recent_window: int = 4,
    ) -> TurnMemoryBundleDTO:
        """加载本回合所需的长期战略账本、上轮完整交接文书及近 `recent_window` 回合摘要。"""
        ...

    async def query_handoff_history(
        self,
        game_id: str,
        start_turn: int | None = None,
        end_turn: int | None = None,
        keyword: str | None = None,
        limit: int = 5,
    ) -> list[HandoffDocumentDTO]:
        """按可选回合区间与关键词检索早期历史交接文书列表。"""
        ...

    async def commit_turn_handoff(
        self,
        game_id: str,
        final_handoff: HandoffDocumentDTO,
        ledger_patch: StrategicLedgerDTO | None = None,
    ) -> Path:
        """原子提交本回合终版交接文书并按需更新长期战略账本，返回落盘文件路径。"""
        ...


@runtime_checkable
class TrajectoryLoggerPort(Protocol):
    """在线蒸馏轨迹采集、Turn `N+1` 回填与 Tier 3 崩溃防重放在途标记端口（由 `foundation` 提供）。

    做什么：
        提供下回合存活回填、Tier 2 拆单轨迹记录、Tier 3 在途崩溃标记登记/清除、
        Tier 3 步进明细外置持久化及人类纠偏负例打标能力。

    为什么这么做（M4-SYNC-01 / AC-07）：
        将重型步进日志移出 LangGraph Checkpoint，同时通过磁盘在途标记在进程崩溃重启时
        阻断 `Tier3ExecutorNode` 重复执行已发出的高危写队列。
    """

    async def backfill_turn_outcomes(
        self,
        game_id: str,
        current_turn: int,
        survival_snapshot: Sequence[UnitSurvivalSnapshotDTO],
    ) -> int:
        """根据新回合我方单位存活快照回填上一回合 `jev_traj_v1` 样本结果，返回回填条数。"""
        ...

    async def log_tier2_trace(self, trace: Tier2TraceRecordDTO) -> str:
        """非阻塞记录参谋长拆单上下文引用、工具轨迹与任务包输出，返回轨迹记录 ID。"""
        ...

    async def enter_tier3_inflight(
        self,
        marker: Tier3InFlightMarkerDTO,
    ) -> Tier3InFlightMarkerDTO | None:
        """登记 Tier 3 执行在途标记；若同局同回合已存在未封口旧标记则原样返回以触发崩溃重扫。"""
        ...

    async def clear_tier3_inflight(self, game_id: str, turn_number: int) -> None:
        """在 Tier 3 正常退出或完成崩溃残局重扫后清除指定对局回合的在途标记。"""
        ...

    async def persist_tier3_run(
        self,
        game_id: str,
        turn_number: int,
        step_details: Sequence[dict[str, Any]],
        jev_samples: Sequence[JevStepTrajectoryDTO],
    ) -> str:
        """将 Tier 3 步进明细外置落盘并追加写入 `jev_traj_v1` 样本，返回外置文件指针 ID。"""
        ...

    async def log_human_override(
        self,
        game_id: str,
        turn_number: int,
        target_record_ids: Sequence[str],
        override_reason: str,
        replacement_summary: str,
    ) -> None:
        """为人类驳回、紧急插入覆写或上级纠偏关联的轨迹样本打上高权重负例/纠偏标签。"""
        ...


@runtime_checkable
class ModelFactoryPort(Protocol):
    """多角色模型工厂、前缀锚定生成、Kev 判别与路由热切换端口（由 `foundation` 提供）。

    做什么：
        统一屏蔽底层 `llm_gateway` 适配细节，提供 KV-Cache 友好前缀拼装、延迟多模态读图、
        可取消单步推理、Kev 动作/中断判别及运行期模型路由热切换能力。

    为什么这么做：
        确保 `agent_graph` 与 `control_plane` 零直接依赖 `llm_gateway` 或具体大模型 SDK。
    """

    async def generate_step(
        self,
        role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"],
        static_prefix_blocks: Sequence[str],
        memory_block: str,
        messages: Sequence[GraphMessageRecordDTO],
        tools: Sequence[ToolSpecDTO],
        *,
        workspace_scope: str,
        task_id: str,
        timeout_sec: float | None = None,
    ) -> ModelStepOutcomeDTO:
        """执行可取消的单步多模态 LLM 推理，返回结构化 `ModelStepOutcomeDTO`。"""
        ...

    async def evaluate_kev(self, request: KevEvalRequestDTO) -> KevEvalResultDTO:
        """按当前 `KEV_JUDGE` 路由配置执行候选动作四档评级或步后三级中断判别。"""
        ...

    def switch_role_model(
        self,
        role: M4ModelRoleEnum,
        target_spec: str,
        *,
        validate_env: bool = True,
    ) -> RouteTargetDTO:
        """原子热切换指定编排角色的后端模型目标规格，返回生效后的 `RouteTargetDTO`。"""
        ...

    def get_routing_snapshot(self) -> dict[M4ModelRoleEnum, RouteTargetDTO]:
        """返回当前全部编排角色与生效路由目标的只读快照字典。"""
        ...

    async def aclose(self) -> None:
        """优雅释放底层模型网关连接池与受管 CLI 子进程资源。"""
        ...


# =============================================================================
# 四、 包 1（`game_adapter`）对外提供的抽象端口（3 个）
# =============================================================================


@runtime_checkable
class ShortCodeResolverPort(Protocol):
    """本回合实体短码与真实游戏 ID 双向解析端口（由 `game_adapter` 提供）。

    做什么：
        在当前回合短码注册表内将短码（如 `U1`/`C2`/`E3`/`S1`）或真实游戏整数 ID 解析为
        标准化 `ShortCodeEntryDTO`，并生成与态势图一一锚定的 Markdown 对照表。

    为什么这么做：
        供 `PlanAuditNode` 与 `Tier3ExecutorNode` 归一化校验实体身份，防止跨模型短码幻觉。
    """

    def resolve_entity(
        self,
        ref: str | int,
        expected_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"] = "ANY",
    ) -> ShortCodeEntryDTO | None:
        """按短码字符串或真实整数 ID 双向查询实体元数据，未命中返回 `None`。"""
        ...

    def format_index_markdown(self) -> str:
        """输出与当前全景态势图短码徽标一一对应的紧凑 Markdown 索引表文本。"""
        ...


@runtime_checkable
class DeterministicGamePort(Protocol):
    """确定性父节点直调游戏服务端口（由 `game_adapter` 提供，严禁暴露给任何 LLM）。

    做什么：
        封装回合初态势同步与全景图渲染、单位战术候选拉取、原子游戏写指令执行、
        回合末硬阻塞扫描、跨回合/外交弹窗同步等待及 MCP 会话关闭。

    为什么这么做（决策 5 / M4-R02 / AC-07）：
        适配器无条件信任 `agent_graph`，`execute_command` 严禁接收任何 `HighRiskGrantDTO`
        或授权参数，所有高危审批与配额管控完全收口于 `agent_graph`。
    """

    async def sync_turn_context(
        self,
        game_id_override: str | None = None,
    ) -> TurnSyncContextDTO:
        """同步全局态势、刷新短码注册表、离屏渲染全景图并组装 `TurnSyncContextDTO`。"""
        ...

    async def get_tactical_candidates(
        self,
        unit_ref: str | int,
        *,
        target_coords: Sequence[tuple[int, int]] = (),
    ) -> UnitTacticalSnapshotDTO:
        """拉取指定单位最新合法候选动作、战损预测及可选目标路径 ETA 预演快照。"""
        ...

    async def execute_command(
        self,
        command: AtomicGameCommandDTO,
    ) -> CommandExecReceiptDTO:
        """执行单条标准化原子游戏写指令（内部自动完成 `confirm_token` 闭环，零授权形参）。"""
        ...

    async def scan_turn_blockers(self) -> list[TurnBlockerSummaryDTO]:
        """扫描当前全部 24 类回合结束硬阻塞与待决攻城占领弹窗清单。"""
        ...

    async def end_turn_and_wait_sync(
        self,
        after_turn_seq: int | None,
        *,
        auto_skip_ready_units: bool = True,
        wait_timeout_sec: float = 60.0,
    ) -> TailSyncOutcomeDTO:
        """提交结束回合（若尚处玩家回合）并监听跨回合推进或 AI 主动外交来访弹窗。"""
        ...

    async def aclose(self) -> None:
        """通知底层 MCP 单协程 Owner Task 安全退出并回收 `civ5-mcp` 子进程。"""
        ...


@runtime_checkable
class AgentReadOnlyToolsPort(Protocol):
    """纯游戏域模型受限只读工具端口（由 `game_adapter` 提供）。

    做什么：
        向 `Tier1Subgraph` / `Tier2Subgraph` 提供 100% 零写操作的游戏域只读查询、
        局部缩放/战术高亮看图及外交询价预推演工具清单与执行入口。

    为什么这么做（M4-R02）：
        从工具暴露面彻底物理隔离所有游戏写工具，防止 LLM 直接绕过编排审校链修改游戏状态。
    """

    def list_tool_specs(
        self,
        role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"],
    ) -> list[ToolSpecDTO]:
        """返回指定角色白名单允许调用的纯游戏域只读工具 `ToolSpecDTO` 列表。"""
        ...

    async def invoke_tool(
        self,
        role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"],
        tool_call: ToolCallDTO,
        *,
        game_id: str,
        turn_number: int,
    ) -> ReadOnlyToolResultDTO:
        """校验角色白名单并执行单次游戏域只读工具调用，返回文本回执与可选局部新 `ImageRefDTO`。"""
        ...


# =============================================================================
# 五、 包 3（`agent_graph`）对外提供的抽象端口（1 个）
# =============================================================================


@runtime_checkable
class AgentGraphBuilderPort(Protocol):
    """三层指挥链 LangGraph 状态图装配端口（由 `agent_graph` 提供）。

    做什么：
        接收其余子包抽象端口依赖与 LangGraph `BaseCheckpointSaver`，
        装配并返回绑定统一 `HumanGateNode` 断点与故障收束路由的 `CompiledStateGraph`。

    为什么这么做：
        让 `control_plane.GraphRunner` 通过纯依赖注入驱动状态图，无需感知内部节点拓扑细节。
    """

    def build_turn_graph(
        self,
        *,
        game_port: DeterministicGamePort,
        readonly_tools_port: AgentReadOnlyToolsPort,
        shortcode_port: ShortCodeResolverPort,
        model_port: ModelFactoryPort,
        handoff_port: HandoffStorePort,
        trajectory_port: TrajectoryLoggerPort,
        runtime_ctrl_port: RuntimeControlPort,
        event_sink_port: OrchestratorEventSinkPort,
        checkpointer: BaseCheckpointSaver,
    ) -> CompiledStateGraph:
        """装配确定性父图与 Tier 1/2 编译子图并返回可按 `thread_id` 执行的 `CompiledStateGraph`。"""
        ...


# =============================================================================
# 六、 包 2（`control_plane`）对外提供的双向抽象端口（4 个）
# =============================================================================


@runtime_checkable
class LlmCancelScopePort(Protocol):
    """在途 LLM 生成非阻塞取消作用域端口（由 `control_plane` / `foundation` 协作使用）。

    做什么：
        抽象单次模型推理请求的取消触发与状态查询接口，支持携带取消原因。

    为什么这么做：
        让 `ModelFactory` 与子图节点能够精确区分“人类紧急插入主动取消”与“会话/进程关闭取消”。
    """

    def cancel(self, reason: str = "URGENT_HUMAN_INTERJECTION") -> None:
        """非阻塞触发在途 LLM 生成任务取消并记录取消原因。"""
        ...

    @property
    def is_cancelled(self) -> bool:
        """指示当前取消作用域是否已被触发。"""
        ...

    @property
    def cancel_reason(self) -> str | None:
        """返回触发取消时的原因标识；未取消时返回 `None`。"""
        ...


@runtime_checkable
class RuntimeControlPort(Protocol):
    """图外运行态控制只读与原子消费端口（由 `control_plane` 提供）。

    做什么：
        向图节点与 `ModelFactory` 暴露线程/协程安全的自治档位查询、玩家委托读取、
        紧急人类插入查看/原子消费以及在途 LLM 取消句柄绑定接口。

    为什么这么做（M4-R05）：
        杜绝外部 UI 事件直接并发篡改 LangGraph `State`，保持 Checkpoint 状态转换严格确定。
    """

    def get_autonomy_mode(self) -> AutonomyModeEnum:
        """读取当前实时生效的三档自治模式。"""
        ...

    def get_delegation_goal(self) -> PlayerDelegationDTO | None:
        """读取当前生效的玩家长线战略委托与托管停止条件。"""
        ...

    def peek_interjection(self) -> UrgentInterjectionDTO | None:
        """非破坏性查看当前是否存在待消费的人类紧急插入指令。"""
        ...

    def consume_interjection(self) -> UrgentInterjectionDTO | None:
        """原子取走并清空当前待消费的人类紧急插入指令；若无则返回 `None`。"""
        ...

    def bind_llm_cancel_scope(self, scope: LlmCancelScopePort | None) -> None:
        """登记当前活跃的 LLM 生成取消作用域，或在生成结束时传入 `None` 清空绑定。"""
        ...


@runtime_checkable
class OrchestratorEventSinkPort(Protocol):
    """图内无阻塞下行事件汇聚端口（由 `control_plane` 提供）。

    做什么：
        接收图节点与 `ModelFactory` 发出的强类型 `OrchestratorEventDTO` 并异步扇出至外部订阅者。

    为什么这么做（M4-SYNC-01）：
        隔离慢订阅者背压，确保 `GATE_INTERRUPTED` 与 `INFRA_FAULT` 等关键控制事件绝不因流式文本丢失。
    """

    async def emit_event(self, event: OrchestratorEventDTO) -> None:
        """无阻塞提交单条标准化下行事件至控制平面事件总线。"""
        ...


@runtime_checkable
class ControlPlaneFacadePort(Protocol):
    """面向外部交互壳（`M6-Lite` CLI/Web HUD 与未来 `M6 TUI`）的统一无头控制门面端口。

    做什么：
        统一封装会话启停/断点恢复、运行期委托动态更新、人类闸门批复、自治模式热切、
        紧急插入、模型路由热切、状态快照查询与异步事件流订阅。

    为什么这么做（M4-R01 / M4-SYNC-01 / AC-07）：
        作为所有交互外壳与编排引擎之间的唯一合法边界，保持引擎 100% 零 UI 耦合。
    """

    async def start_or_resume_session(
        self,
        *,
        delegation: PlayerDelegationDTO | None = None,
        resume_thread_id: str | None = None,
    ) -> SessionStatusDTO:
        """启动多回合编排会话，或从指定/未封板的 SQLite Checkpointer 断点无缝恢复。"""
        ...

    async def update_delegation(
        self,
        delegation: PlayerDelegationDTO | None,
        *,
        interrupt_current_turn: bool = False,
    ) -> SessionStatusDTO:
        """运行期原子更新玩家战略委托；当 `interrupt_current_turn=True` 时立即打断当前回合重规划。"""
        ...

    async def pause_session(self) -> SessionStatusDTO:
        """请求会话在当前安全检查点或回合边界暂停并交还控制权。"""
        ...

    async def stop_session(self) -> None:
        """安全停止后台编排任务并依次关闭 Checkpointer、模型工厂与游戏适配器会话。"""
        ...

    async def submit_gate_reply(self, reply: HumanGateReplyDTO) -> SessionStatusDTO:
        """校验 `interrupt_id` 幂等匹配后提交人类闸门批复并驱动图恢复执行。"""
        ...

    def set_autonomy_mode(self, mode: AutonomyModeEnum) -> AutonomyModeEnum:
        """运行期零延迟热切换三档自治模式并返回最新生效档位。"""
        ...

    async def submit_urgent_interjection(self, text: str) -> UrgentInterjectionDTO:
        """提交人类紧急插入指令，若存在在途 LLM 思考则立即触发取消。"""
        ...

    def switch_role_model(self, role: M4ModelRoleEnum, target_spec: str) -> RouteTargetDTO:
        """透传模型工厂原子热切换指定角色模型路由，返回生效后的 `RouteTargetDTO`。"""
        ...

    def get_session_status(self) -> SessionStatusDTO:
        """返回当前会话运行态、回合、自治档位、当前委托、挂起闸门与模型路由快照。"""
        ...

    def subscribe_events(self) -> AsyncIterator[OrchestratorEventDTO]:
        """创建面向外部 UI 消费者的独立异步下行事件订阅流。"""
        ...


__all__: list[str] = [
    # 回调委托类型别名（3）
    "EventSubscriberStream",
    "LlmCancelTrigger",
    "StreamEventCallback",
    # 脱敏常量与助手（2）
    "REDACTED_PLACEHOLDER",
    "redact_orchestrator_secrets",
    # 跨包统一异常体系（5）
    "Civ5OrchestratorError",
    "GameAdapterFaultError",
    "GateInterruptMismatchError",
    "MediaAssetNotFoundError",
    "OrchestratorConfigError",
    # foundation 端口（4）
    "HandoffStorePort",
    "MediaAssetStorePort",
    "ModelFactoryPort",
    "TrajectoryLoggerPort",
    # game_adapter 端口（3）
    "AgentReadOnlyToolsPort",
    "DeterministicGamePort",
    "ShortCodeResolverPort",
    # agent_graph 端口（1）
    "AgentGraphBuilderPort",
    # control_plane 端口（4）
    "ControlPlaneFacadePort",
    "LlmCancelScopePort",
    "OrchestratorEventSinkPort",
    "RuntimeControlPort",
]

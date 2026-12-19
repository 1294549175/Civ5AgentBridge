"""M2 工具响应强类型解包、受控态分层与凭证脱敏（`orchestrator.game_adapter.protocol`）。

模块职责：
    1. 把 `mcp 2.3.0` 的 `CallToolResult` 统一解包为强类型 `McpToolCallOutcome`，
       支持 `structured_content` 字典路径与 `content[0].text` JSON 文本双路径，并按需自动完成
       Pydantic 强类型反序列化；
    2. 严格区分四类受控业务态（`OK` / `CONFIRM_REQUIRED` / `READ_ONLY_BLOCKED` /
       `BUSINESS_REJECTED`）与不可自愈基础设施故障，未知错误码按 Fail-Closed 归类为故障；
    3. 为可自愈业务拒绝生成中文 `remediation_hint`，并把全部错误载荷、提示与故障详情
       强制过 `redact_orchestrator_secrets`，确保零明文凭据残留。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R08 / S1-AC-01 / S1-AC-06 / S1-AC-07）：
    - 仅允许导入 Python 标准库、`pydantic`、`civ5_agent_console.schemas.*` 与
      `civ5_agent_console.orchestrator.ports`；
    - 对 `CallToolResult` 全程采用鸭子类型（`is_error` / `content` / `structured_content`）
      判断，运行期零导入 `mcp`，从源头杜绝 `mcp` / `anyio` / `httpx2` 的急切加载；
    - 严禁导入 `PIL`、`httpx2`、`anyio`、`langgraph`、`mcp_server.*`、`llm_gateway.*`
      以及任何编排器兄弟子包；
    - 严禁调用 `print()`、直接访问 `sys.stdout`、使用 `__import__` 或 `importlib` 动态导入。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
import json
import math
import re
import threading
from typing import Any, Generic, TypeVar
import weakref

from pydantic import BaseModel, ValidationError

from civ5_agent_console.orchestrator.ports import (
    GameAdapterFaultError,
    redact_orchestrator_secrets,
)
from civ5_agent_console.schemas.common import (
    ConfirmRequiredDTO,
    ReadOnlyBlockedDTO,
    ToolErrorDTO,
)
from civ5_agent_console.schemas.orchestrator import GameAdapterFaultDTO

# =============================================================================
# 一、 类型变量、白名单常量与错误分类字典
# =============================================================================

TModel = TypeVar("TModel", bound=BaseModel)
"""受约束的 Pydantic 模型类型变量，用于 `expected_model` 强类型反序列化。"""

SCALAR_STRING_TOOLS: frozenset[str] = frozenset({"save_turn_snapshot"})
"""契约登记为"直接返回裸字符串"的工具白名单（快照落盘绝对路径）。"""

RECOVERABLE_BUSINESS_ERROR_CODES: frozenset[str] = frozenset(
    {
        "INVALID_PARAMS",
        "LUA_RPC_ERROR",
        "LUA_EXECUTION_ERROR",
        "UNIT_NOT_FOUND",
        "CITY_NOT_FOUND",
        "NO_MOVES_LEFT",
        "INSUFFICIENT_GOLD",
        "CANNOT_UPGRADE",
        "INVALID_TARGET",
        "UNKNOWN_TOOL",
    }
)
"""可自愈业务拒绝错误码白名单：返回 `BUSINESS_REJECTED` 并附带中文纠偏提示。"""

INFRA_FAULT_ERROR_CODES: frozenset[str] = frozenset(
    {
        "BRIDGE_UNAVAILABLE",
        "RPC_TIMEOUT",
        "INVALID_LUA_PAYLOAD",
        "INTERNAL_ERROR",
        "CONFIG_INVALID",
        "SNAPSHOT_INVALID",
    }
)
"""不可自愈基础设施故障错误码白名单：直接抛出脱敏 `GameAdapterFaultError`。"""

_READ_ONLY_MODE_CODE: str = "READ_ONLY_MODE"
"""只读守卫拦截错误码，命中后转 `READ_ONLY_BLOCKED` 受控态。"""

_READ_ONLY_BLOCKED_BY: str = "READ_ONLY_MODE"
"""`ReadOnlyBlockedDTO.blocked_by` 的固定取值，用于指纹识别。"""

_PROTOCOL_PAYLOAD_CORRUPTED: str = "MCP_PROTOCOL_PAYLOAD_CORRUPTED"
"""协议载荷损坏错误码（容器畸形、空内容块、非对象 JSON 等）。"""

_RESPONSE_SCHEMA_INVALID: str = "MCP_RESPONSE_SCHEMA_INVALID"
"""强类型反序列化失败错误码。"""

_UNKNOWN_TOOL_LABEL: str = "<unknown-tool>"
"""工具名为空时使用的安全占位标签。"""

_FRAMEWORK_UNKNOWN_TOOL_MARKER: str = "unknown tool:"
"""MCP 框架层"工具未注册"前置拦截文本特征（小写比较）。"""

_FRAMEWORK_VALIDATION_MARKER: str = "validation error for"
"""MCP 框架层参数类型校验失败文本特征（需与 `arguments` 特征同时命中）。"""

_FRAMEWORK_ARGUMENTS_MARKER: str = "arguments"
"""MCP 框架层参数校验失败文本的第二特征。"""

_DIAGNOSTIC_MESSAGE_LIMIT: int = 800
"""业务错误文本转入 DTO 时的截断长度上限（防止超长拦截文本污染诊断上下文）。"""

_WHITESPACE_PATTERN: re.Pattern[str] = re.compile(r"\s+")
"""错误码内部空白规范化正则（`GameAdapterFaultDTO.code` 禁止内部空白）。"""

_FRAMEWORK_PRECHECK_SEAL: object = object()
"""仅由本模块 `_classify_framework_rejection` 签发的内部防伪哨兵（不对外导出）。"""

_MAX_RAW_PAYLOAD_FINGERPRINT_DEPTH: int = 64
"""`raw_payload` 精确类型指纹遍历的最大容器嵌套深度上限（超深 Fail-Closed 返回 `None`）。"""


@dataclass(frozen=True, slots=True)
class _FrameworkPrecheckProof:
    """协议层框架前拒不可伪造分类凭证（模块私有）。

    做什么：
        在 `_classify_framework_rejection` 依据完整未截断原文完成分类并经
        `_classify_tool_error` 脱敏收口时，以模块私有哨兵 `_FRAMEWORK_PRECHECK_SEAL`
        绑定工具名、分类码、脱敏诊断消息、纠偏提示、截断标志与脱敏原始载荷的精确类型规范指纹。

    为什么这么做：
        超长框架前拒原文经先截断后脱敏（甚至坍缩为单占位符）后，下游仅凭保留文本无法
        区分真实协议分类与手工伪造/篡改回包；通过模块私有凭证+精确类型全字段指纹绑定，
        可在不改变公开 DTO 与 `McpToolCallOutcome` 既有契约的前提下实现确定性防伪与防篡改。
    """

    _seal: object
    tool_name: str
    code: str
    message: str
    remediation_hint: str
    truncated: bool
    raw_payload_fingerprint: tuple[Any, ...]


_FRAMEWORK_PROOF_LOCK: threading.Lock = threading.Lock()
"""保护框架前拒弱引用凭证注册表的线程锁。"""

_FRAMEWORK_PROOF_REGISTRY: dict[int, tuple[weakref.ReferenceType[Any], _FrameworkPrecheckProof]] = {}
"""以对象身份为键、弱引用与内部凭证二元组为值的框架前拒凭证注册表（零内存泄漏）。"""


# =============================================================================
# 二、 受控态枚举与统一返回契约
# =============================================================================


class McpOutcomeKind(StrEnum):
    """MCP 工具调用结果的四类受控业务态枚举。

    做什么：
        用字符串枚举精确表达 `OK`、`CONFIRM_REQUIRED`、`READ_ONLY_BLOCKED` 与
        `BUSINESS_REJECTED`，便于 Layer 1/Layer 2 做确定性分支判断与序列化留痕。

    为什么这么做（S1-D3 / S1-AC-06）：
        受控业务态必须以强类型枚举表达而非布尔/字符串魔数，否则"二次确认待办"、
        "只读拦截"与"可自愈业务拒绝"极易被上层误当作故障或误当作成功。
    """

    OK = "OK"
    CONFIRM_REQUIRED = "CONFIRM_REQUIRED"
    READ_ONLY_BLOCKED = "READ_ONLY_BLOCKED"
    BUSINESS_REJECTED = "BUSINESS_REJECTED"


@dataclass(frozen=True, slots=True, weakref_slot=True)
class McpToolCallOutcome(Generic[TModel]):
    """单次 MCP 工具调用的统一强类型返回契约。

    做什么：
        封装受控态类别、工具名、原始载荷、可选强类型模型、二次确认令牌、只读拦截载荷、
        结构化业务错误与中文纠偏提示。

    为什么这么做（S1-D3）：
        Layer 1/Layer 2 只依赖本契约即可完成"成功落库 / 挂起等人 / 转写拒绝提示"三种处置，
        无需再感知 `CallToolResult` 的传输细节；成功路径的 `raw_payload` 保留无损原始载荷
        便于审计回溯，而受控拒绝路径（待确认 / 只读拦截 / 业务拒绝）的 `raw_payload`
        已在产出前递归脱敏，防止原始载荷携带明文凭据随结果外泄。
    """

    kind: McpOutcomeKind
    tool_name: str
    raw_payload: dict[str, Any] | str | None
    model: TModel | None = None
    confirm_required: ConfirmRequiredDTO | None = None
    read_only_blocked: ReadOnlyBlockedDTO | None = None
    tool_error: ToolErrorDTO | None = None
    remediation_hint: str = ""


# =============================================================================
# 三、 私有脱敏与解析助手
# =============================================================================


def _normalize_secret_values(secret_values: Iterable[str]) -> tuple[str, ...]:
    """把运行期敏感明文输入规范化为长度降序去重的不可变元组。

    做什么：
        兼容单字符串误传，过滤空串与纯空白项，并按长度降序排列。

    为什么这么做：
        长明文先替换可避免短子串抢先部分替换导致密钥残留片段；拦截单字符串误传可防止
        密钥被拆成单字符而把整段文本全部破坏。
    """
    if isinstance(secret_values, str):
        candidates: Iterable[str] = (secret_values,)
    else:
        candidates = secret_values
    unique = {
        value
        for value in candidates
        if isinstance(value, str) and value.strip() != ""
    }
    return tuple(sorted(unique, key=len, reverse=True))


def _redact_text(text: Any, secrets: tuple[str, ...]) -> str:
    """对任意文本执行脱敏；非字符串输入先安全转为字符串。

    做什么：
        先做类型归一，再调用 `redact_orchestrator_secrets` 擦除显式明文与常见凭证格式。

    为什么这么做（S1-AC-07）：
        全部错误载荷、提示文本与故障详情都必须经过同一个脱敏出口，避免出现遗漏分支。
    """
    if isinstance(text, str):
        return redact_orchestrator_secrets(text, secrets)
    if text is None:
        return ""
    try:
        return redact_orchestrator_secrets(str(text), secrets)
    except Exception:  # noqa: BLE001 - 脱敏助手绝不反向中断解包流程
        return f"<unstrable:{type(text).__name__}>"


def _redact_json_like(value: Any, secrets: tuple[str, ...]) -> Any:
    """递归脱敏字典 / 列表 / 元组中的字符串值，并生成可 JSON 序列化的新副本。

    做什么：
        字符串走 `_redact_text`，`None`/`bool`/`int`/`float` 原样返回，
        `Mapping`/`list`/`tuple` 递归处理，其余对象退化为脱敏后的文本表示。

    为什么这么做（S1-AC-07）：
        `details` 常携带嵌套错误上下文，只有递归脱敏才能保证深层字段不泄露明文凭据。
    """
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _redact_text(value, secrets)
    if isinstance(value, Mapping):
        return {_redact_text(key, secrets): _redact_json_like(item, secrets) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_json_like(item, secrets) for item in value]
    return _redact_text(value, secrets)


def _coerce_payload_mapping(raw: Any) -> dict[str, Any] | None:
    """把 `structured_content` 或 JSON 文本尽力转换为普通字典。

    做什么：
        已是 `Mapping` 时直接浅拷贝；字符串时尝试 `json.loads` 并要求结果为对象。

    为什么这么做：
        `structured_content` 在 M2 正常路径下就是字典，但框架层异常路径可能给出 JSON 文本，
        统一转换为字典后即可复用同一套 `ToolErrorDTO` 校验逻辑。
    """
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        parsed = _try_json_load(raw)
        if isinstance(parsed, Mapping):
            return dict(parsed)
    return None


def _try_json_load(text: str) -> Any:
    """尝试把文本解析为 JSON；解析失败返回 `None` 而不抛异常。

    做什么：
        包装 `json.loads`，仅吞掉解析类异常。

    为什么这么做：
        解包流程需要区分"合法 JSON"与"纯文本标量/畸形文本"，用 `None` 表达失败
        可让后续分支保持线性可读。
    """
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


def _try_parse_tool_error(payload: Any) -> ToolErrorDTO | None:
    """尝试把载荷校验为 `ToolErrorDTO`；不匹配时返回 `None`。

    做什么：
        已是 `ToolErrorDTO` 实例直接返回，`Mapping` 走 `model_validate`，
        `ValidationError` 一律视为"不是标准业务错误载荷"。

    为什么这么做（S1-AC-07）：
        只有标准 `ToolErrorDTO` 才能进入四级错误码分类；非标准载荷必须落到框架特征识别
        或直接 Fail-Closed，绝不能被宽松解析吞成成功。
    """
    if isinstance(payload, ToolErrorDTO):
        return payload
    if isinstance(payload, Mapping):
        try:
            return ToolErrorDTO.model_validate(dict(payload))
        except ValidationError:
            return None
    return None


def _first_text_content(chunks: Sequence[Any] | None) -> str | None:
    """返回内容块序列中首个文本块的 `text` 字段。

    做什么：
        遍历 `content`，跳过非文本块（图片等）与空 `text` 属性，返回首个命中的字符串。

    为什么这么做：
        `content[0].text` 是 M2 错误载荷与标量返回的唯一文本载体，但偶发会夹杂非文本块，
        逐个探测比硬取下标 0 更稳健。
    """
    if not isinstance(chunks, (list, tuple)):
        return None
    for chunk in chunks:
        text = getattr(chunk, "text", None)
        if isinstance(text, str):
            return text
    return None


def _normalize_fault_code(raw_code: str) -> str:
    """把错误码规范化为非空且无内部空白的故障码。

    做什么：
        去除首尾空白、把内部空白折叠为下划线，空值退化为 `GAME_ADAPTER_FAULT`。

    为什么这么做：
        `GameAdapterFaultDTO.code` 强制禁止内部空白，未知错误码若带空格会先触发
        Pydantic 校验异常而掩盖原本要上报的故障语义。
    """
    normalized = _WHITESPACE_PATTERN.sub("_", raw_code.strip())
    return normalized or "GAME_ADAPTER_FAULT"


def _truncate_diagnostic(text: str) -> str:
    """把诊断文本截断到 `_DIAGNOSTIC_MESSAGE_LIMIT` 长度以内。

    做什么：
        超长时保留前段并追加省略标记。

    为什么这么做：
        框架层校验失败文本可能包含完整参数指纹，直接塞进 DTO 会污染诊断上下文。
    """
    if len(text) <= _DIAGNOSTIC_MESSAGE_LIMIT:
        return text
    return text[:_DIAGNOSTIC_MESSAGE_LIMIT] + "...(truncated)"


def _build_exact_raw_payload_fingerprint(raw_payload: Any) -> tuple[Any, ...] | None:
    """为 `raw_payload` 生成精确 JSON 类型敏感的不可变规范指纹；非法输入返回 `None`。

    做什么：
        使用显式迭代栈、活动容器集合（防循环引用）与 `_MAX_RAW_PAYLOAD_FINGERPRINT_DEPTH`
        深度上限，全程严格以 `type(x) is ...`（零 `isinstance`）校验并编码：
        1. 顶层仅允许 `None`、原生 `str` 或原生 `dict`；
        2. 嵌套值仅接受严格原生 JSON 类型：`None`、`bool`、`int`、有限 `float`、`str`、
           `list`、`dict`（且所有键必须满足 `type(k) is str`）；
        3. 严格拒绝 `tuple`、任意自定义子类、`NaN`/`Inf`、循环引用与超深嵌套；
        4. 输出带精确类型标签的不可变元组指纹，严格区分 `int` `1` 与 `float` `1.0`、
           `bool` 与 `int`、`-0.0` 与 `0.0`，`dict` 按键排序、`list` 保序。

    为什么这么做：
        `json.dumps` 会把 `list` 与 `tuple`、原生类型与自定义子类编码为相同文本，无法
        阻断签发后的原地类型篡改；精确类型指纹可确保任何结构、数值或运行时类型篡改
        在 `is_verified_framework_precheck_outcome` 复核时 100% 失配并 Fail-Closed。
    """
    if raw_payload is None:
        return ("none",)
    if type(raw_payload) is str:
        return ("str", raw_payload)
    if type(raw_payload) is not dict:
        return None

    # 顶层 dict 键必须全部为原生 str，按字典序排序保证规范性
    root_items: list[tuple[str, Any]] = []
    for k, v in dict.items(raw_payload):
        if type(k) is not str:
            return None
        root_items.append((k, v))
    root_items.sort(key=lambda pair: pair[0])

    root_id = id(raw_payload)
    active_ids: set[int] = {root_id}
    # 栈帧布局：[kind, obj_id, depth, items, next_idx, acc]
    stack: list[list[Any]] = [["dict", root_id, 0, root_items, 0, []]]

    while stack:
        frame = stack[-1]
        kind: str = frame[0]
        obj_id: int = frame[1]
        depth: int = frame[2]
        items: Any = frame[3]
        idx: int = frame[4]
        acc: list[Any] = frame[5]

        if idx == len(items):
            stack.pop()
            active_ids.remove(obj_id)
            container_fp: tuple[Any, ...] = (kind, tuple(acc))
            if not stack:
                return container_fp
            parent = stack[-1]
            if parent[0] == "list":
                parent[5].append(container_fp)
            else:
                parent_key = parent[3][parent[4] - 1][0]
                parent[5].append((parent_key, container_fp))
            continue

        frame[4] = idx + 1
        if kind == "list":
            child_key: str | None = None
            child = items[idx]
        else:
            child_key, child = items[idx]

        child_type = type(child)
        if child is None:
            child_fp: tuple[Any, ...] = ("none",)
        elif child_type is bool:
            child_fp = ("bool", "true" if child else "false")
        elif child_type is int:
            child_fp = ("int", child)
        elif child_type is float:
            if not math.isfinite(child):
                return None
            child_fp = ("float", float.hex(child))
        elif child_type is str:
            child_fp = ("str", child)
        elif child_type is list:
            child_depth = depth + 1
            if child_depth > _MAX_RAW_PAYLOAD_FINGERPRINT_DEPTH:
                return None
            child_id = id(child)
            if child_id in active_ids:
                return None
            active_ids.add(child_id)
            stack.append(["list", child_id, child_depth, child, 0, []])
            continue
        elif child_type is dict:
            child_depth = depth + 1
            if child_depth > _MAX_RAW_PAYLOAD_FINGERPRINT_DEPTH:
                return None
            child_id = id(child)
            if child_id in active_ids:
                return None
            child_items: list[tuple[str, Any]] = []
            for ck, cv in dict.items(child):
                if type(ck) is not str:
                    return None
                child_items.append((ck, cv))
            child_items.sort(key=lambda pair: pair[0])
            active_ids.add(child_id)
            stack.append(["dict", child_id, child_depth, child_items, 0, []])
            continue
        else:
            return None

        if kind == "list":
            acc.append(child_fp)
        else:
            acc.append((child_key, child_fp))

    return None


def _register_framework_precheck_proof(
    outcome: McpToolCallOutcome[Any],
    proof: _FrameworkPrecheckProof,
) -> None:
    """将框架前拒凭证登记到模块私有弱引用注册表，GC 时安全回收且防 `id` 复用 ABA 竞态。

    做什么：
        以 `id(outcome)` 为键写入 `(weakref.ref(outcome, _on_finalize), proof)`；
        对象回收回调在 `_FRAMEWORK_PROOF_LOCK` 锁内仅当当前表项弱引用 `is dead_ref` 时才删除。

    为什么这么做：
        不向 `McpToolCallOutcome` 增加任何 dataclass 字段即可为不可哈希（含 `dict` 载荷）的
        实例绑定不可伪造凭证，同时保证零内存泄漏且免疫对象回收后 `id` 复用导致的误删或误命中。
    """
    obj_id = id(outcome)

    def _on_finalize(dead_ref: weakref.ReferenceType[Any]) -> None:
        with _FRAMEWORK_PROOF_LOCK:
            entry = _FRAMEWORK_PROOF_REGISTRY.get(obj_id)
            if entry is not None and entry[0] is dead_ref:
                _FRAMEWORK_PROOF_REGISTRY.pop(obj_id, None)

    ref = weakref.ref(outcome, _on_finalize)
    with _FRAMEWORK_PROOF_LOCK:
        _FRAMEWORK_PROOF_REGISTRY[obj_id] = (ref, proof)


def is_verified_framework_precheck_outcome(
    outcome: Any,
    *,
    expected_tool: str,
    expected_code: str,
) -> bool:
    """核验结果是否为本模块基于完整原文签发的未篡改框架前拒回包。

    做什么：
        全程使用精确类型判定（零 `isinstance` 防恶意 `__class__`），严格核对：
        1. `outcome` 为 `McpToolCallOutcome` 且 `kind is McpOutcomeKind.BUSINESS_REJECTED`；
        2. 在 `_FRAMEWORK_PROOF_LOCK` 保护下查询模块私有弱引用注册表 `_FRAMEWORK_PROOF_REGISTRY`，
           确认存在登记项且弱引用解引用结果与 `outcome` 严格同一对象（`entry[0]() is outcome`），
           且凭证为 `_FrameworkPrecheckProof` 并持有模块私有哨兵 `_FRAMEWORK_PRECHECK_SEAL`；
        3. `proof.tool_name`、`outcome.tool_name` 与 `tool_error.tool_name` 均等于 `expected_tool`；
        4. `proof.code` 与 `tool_error.code` 均等于 `expected_code`，且 `tool_error` 为原生
           `ToolErrorDTO`、`tool_error.message == proof.message`、`tool_error.details` 含
           `framework_precheck=True`；
        5. `outcome.remediation_hint == proof.remediation_hint`；
        6. 当前 `outcome.raw_payload` 重新计算精确 JSON 类型指纹后严格等于
           `proof.raw_payload_fingerprint`。

    为什么这么做：
        当超长框架前拒原文经截断与脱敏后丢失特征关键词甚至坍缩为单占位符时，
        下游写侧内核必须仅凭本模块签发的不可伪造凭证与全字段指纹放行；通过外置弱引用注册表
        既保持 `McpToolCallOutcome` 严格 8 字段公开契约零变更，又天然拦截 `dataclasses.replace`
        复制与 `raw_payload` 原地篡改。
    """
    if type(expected_tool) is not str or type(expected_code) is not str:
        return False
    if type(outcome) is not McpToolCallOutcome:
        return False
    if outcome.kind is not McpOutcomeKind.BUSINESS_REJECTED:
        return False
    with _FRAMEWORK_PROOF_LOCK:
        entry = _FRAMEWORK_PROOF_REGISTRY.get(id(outcome))
    if entry is None or entry[0]() is not outcome:
        return False
    proof = entry[1]
    if type(proof) is not _FrameworkPrecheckProof:
        return False
    if proof._seal is not _FRAMEWORK_PRECHECK_SEAL:
        return False
    if proof.tool_name != expected_tool or outcome.tool_name != expected_tool:
        return False
    if proof.code != expected_code:
        return False
    tool_error = outcome.tool_error
    if type(tool_error) is not ToolErrorDTO:
        return False
    if (
        tool_error.code != expected_code
        or tool_error.message != proof.message
        or tool_error.tool_name != expected_tool
        or type(tool_error.details) is not dict
        or tool_error.details.get("framework_precheck") is not True
    ):
        return False
    if type(outcome.remediation_hint) is not str or outcome.remediation_hint != proof.remediation_hint:
        return False
    current_raw_fp = _build_exact_raw_payload_fingerprint(outcome.raw_payload)
    if current_raw_fp is None or current_raw_fp != proof.raw_payload_fingerprint:
        return False
    return True


# =============================================================================
# 四、 故障构造与中文纠偏提示
# =============================================================================


def build_adapter_fault_error(
    *,
    code: str,
    message: str,
    tool_name: str | None = None,
    retryable: bool = True,
    confirmation_sent: bool = False,
    details: Mapping[str, Any] | None = None,
    secret_values: Iterable[str] = (),
) -> GameAdapterFaultError:
    """构造 100% 脱敏的 `GameAdapterFaultError`（内含结构化 `GameAdapterFaultDTO`）。

    做什么：
        先对 `code` / `message` / `tool_name` / `details` 逐个脱敏并修正错误码格式，
        再构造 `GameAdapterFaultDTO` 并包装为 `GameAdapterFaultError`。

        为什么这么做（S1-AC-07 / M4-R06）：
        `GameAdapterFaultError` 会被整条指挥链捕获并路由至人工闸门，其 `str(err)`、
        `err.message`、`err.details`、`err.fault` 与 `err.to_dict()` 都可能进入日志与
        下行事件；在构造入口完成脱敏是唯一能保证全出口零明文凭据的方式。
        同时 `confirmation_sent` 必须精确透传，用于区分"发令前断连零副作用"与
        "二次确认已发出但结果未知需冻结防双花"。
    """
    secrets = _normalize_secret_values(secret_values)
    normalized_code = _normalize_fault_code(_redact_text(code, secrets))
    normalized_message = _redact_text(message, secrets).strip()
    if not normalized_message:
        normalized_message = f"游戏适配器故障：{normalized_code}（底层未提供可读诊断描述）"
    safe_tool_name: str | None = None
    if tool_name is not None:
        safe_tool_name = _redact_text(tool_name, secrets).strip() or None
    safe_details = _redact_json_like(dict(details), secrets) if details is not None else {}

    dto = GameAdapterFaultDTO(
        code=normalized_code,
        message=normalized_message,
        tool_name=safe_tool_name,
        retryable=bool(retryable),
        confirmation_sent=bool(confirmation_sent),
        details=safe_details,
    )
    return GameAdapterFaultError(dto, secret_values=secrets)


_REMEDIATION_TEMPLATES: dict[str, str] = {
    "INVALID_PARAMS": (
        "工具 {tool_name} 判定入参非法（多为 {field} 类型、取值或必填项不匹配 M2 契约）："
        "请对照该工具参数契约修正后再调用，禁止原样重试。"
    ),
    "UNKNOWN_TOOL": (
        "M2 服务端未注册工具 {tool_name}：请从已发布工具清单中重新选择工具，或修正工具名拼写。"
    ),
    "READ_ONLY_MODE": (
        "当前 M2 以只读模式运行，写工具 {tool_name} 被强制拦截：请改用只读查询替代，"
        "或由人工在具备写权限的模式下重放该操作。"
    ),
    "LUA_RPC_ERROR": (
        "Lua RPC 通道未完成 {tool_name} 的执行：请稍后重试；若连续失败，请核对游戏侧桥接是否"
        "仍处于可接受指令状态。"
    ),
    "LUA_EXECUTION_ERROR": (
        "Lua 执行期发生异常（{tool_name}）：请检查目标对象是否存在、前置条件是否满足后再重试。"
    ),
    "UNIT_NOT_FOUND": "目标单位不存在或已不在当前视野（{tool_name}）：请重新查询单位列表后选择合法单位 ID。",
    "CITY_NOT_FOUND": "目标城市不存在或不属于当前玩家（{tool_name}）：请重新查询城市列表后再发起调用。",
    "NO_MOVES_LEFT": "该单位本回合已无剩余移动力（{tool_name}）：请改用其它单位或结束回合后再行动。",
    "INSUFFICIENT_GOLD": "国库金币不足以支付本次操作（{tool_name}）：请调整预算或改选更廉价的选项。",
    "CANNOT_UPGRADE": "该单位当前不满足升级条件（{tool_name}）：请核对科技、资源与金币前置条件。",
    "INVALID_TARGET": "目标格或目标实体不合法（{tool_name}）：请从工具返回的合法候选列表中重新选择。",
}
"""可自愈业务错误码到中文纠偏提示模板的映射表（`{tool_name}` 与 `{field}` 为占位符）。"""


def build_remediation_hint(
    tool_name: str,
    error_code: str,
    error_message: str,
    details: Mapping[str, Any] | None = None,
    *,
    secret_values: Iterable[str] = (),
) -> str:
    """生成面向模型/节点的脱敏中文纠偏提示。

    做什么：
        按 `error_code` 选取对应中文模板，从 `details` 中尽力解析字段名填充 `{field}`，
        未登记错误码则给出"核对参数后转人工排查契约变更"的兜底提示，最后统一脱敏。

    为什么这么做（S1-AC-07 / S1-D3）：
        `Layer 2` 会把该提示直接回灌给模型继续推理，提示必须可执行且不得携带任何
        底层明文凭据或密钥片段；统一模板还保证同一错误码在不同工具上的表达一致。
    """
    secrets = _normalize_secret_values(secret_values)
    safe_tool_name = _redact_text(tool_name, secrets).strip() or _UNKNOWN_TOOL_LABEL
    normalized_code = (error_code or "").strip().upper()
    field_hint = _extract_field_hint(details, secrets)

    template = _REMEDIATION_TEMPLATES.get(normalized_code)
    if template is None:
        excerpt = _redact_text(error_message, secrets).strip()
        excerpt = _truncate_diagnostic(excerpt)
        hint = (
            f"工具 {safe_tool_name} 返回未登记业务错误码 {normalized_code or 'UNKNOWN'}："
            f"请先核对调用参数与前置条件；若确认无误，应转人工排查 M2 侧契约变更。"
            f"底层原始描述：{excerpt or '<空>'}"
        )
    else:
        hint = template.replace("{tool_name}", safe_tool_name).replace("{field}", field_hint)
    return _redact_text(hint, secrets)


def _extract_field_hint(details: Mapping[str, Any] | None, secrets: tuple[str, ...]) -> str:
    """从诊断详情中尽力解析首个非法字段名，用于填充纠偏提示占位符。

    做什么：
        依次探测 `field`、`fields`、`invalid_fields`、`validation_errors` 四种常见结构，
        命中字符串或序列首项即返回脱敏后的字段名。

    为什么这么做：
        Pydantic 与工具侧拒绝载荷对字段名的承载方式并不统一，宽松探测能让提示更具体，
        从而降低模型反复用同一错误参数重试的概率。
    """
    if not isinstance(details, Mapping):
        return "相关字段"
    for key in ("field", "fields", "invalid_fields", "validation_errors"):
        candidate = details.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return _redact_text(candidate.strip(), secrets)
        if isinstance(candidate, (list, tuple)) and candidate:
            first_item = candidate[0]
            if isinstance(first_item, str) and first_item.strip():
                return _redact_text(first_item.strip(), secrets)
            if isinstance(first_item, Mapping):
                nested = first_item.get("loc") or first_item.get("field")
                if isinstance(nested, str) and nested.strip():
                    return _redact_text(nested.strip(), secrets)
    return "相关字段"


# =============================================================================
# 五、 容器校验与错误分支分类
# =============================================================================


def _is_pending_input_result(result: Any) -> bool:
    """判断结果对象是否为 MCP 交互式挂起结果（需人工补录输入的中间态）。

    做什么：
        先按类型名匹配 `InputRequiredResult`，再按 `input_requests` 属性兜底识别。

    为什么这么做（S1-AC-06）：
        该类结果不携带业务载荷，若被当作普通 `CallToolResult` 解包会误判为载荷损坏，
        直接抛出协议损坏故障正是期望的 Fail-Closed 行为，但必须先准确识别才能给出正确诊断。
    """
    if type(result).__name__ == "InputRequiredResult":
        return True
    return hasattr(result, "input_requests")


def _assert_result_container(
    result: Any,
    tool_name: str,
    *,
    confirmation_sent: bool,
    secrets: tuple[str, ...],
) -> None:
    """校验结果对象具备 `is_error` / `content` / `structured_content` 且非交互挂起结果。

    做什么：
        缺少任一属性或属于交互挂起结果时，抛出 `MCP_PROTOCOL_PAYLOAD_CORRUPTED` 故障。

    为什么这么做（S1-AC-07）：
        容器畸形说明 MCP 层已偏离契约，此时任何字段猜测都可能把底层错误静默吞成成功，
        必须 Fail-Closed 抛不可自愈故障。
    """
    if _is_pending_input_result(result):
        raise build_adapter_fault_error(
            code=_PROTOCOL_PAYLOAD_CORRUPTED,
            message="MCP 返回交互挂起结果（InputRequiredResult），适配器不支持交互式补录输入",
            tool_name=tool_name,
            retryable=False,
            confirmation_sent=confirmation_sent,
            details={"received_type": type(result).__name__},
            secret_values=secrets,
        )
    for attribute_name in ("is_error", "content", "structured_content"):
        if not hasattr(result, attribute_name):
            raise build_adapter_fault_error(
                code=_PROTOCOL_PAYLOAD_CORRUPTED,
                message=f"MCP 工具结果缺少必备属性 {attribute_name}，协议载荷已损坏",
                tool_name=tool_name,
                retryable=False,
                confirmation_sent=confirmation_sent,
                details={
                    "received_type": type(result).__name__,
                    "missing_attribute": attribute_name,
                },
                secret_values=secrets,
            )


def _classify_tool_error(
    *,
    tool_name: str,
    dto: ToolErrorDTO,
    raw_payload: dict[str, Any] | str | None,
    confirmation_sent: bool,
    secrets: tuple[str, ...],
    _framework_precheck_verified: bool = False,
    _framework_precheck_truncated: bool = False,
) -> McpToolCallOutcome[Any]:
    """按四级优先级把标准 `ToolErrorDTO` 归类为受控态或抛出脱敏故障。

    做什么：
        ① `READ_ONLY_MODE` → `READ_ONLY_BLOCKED`；
        ② 命中 `RECOVERABLE_BUSINESS_ERROR_CODES` → `BUSINESS_REJECTED` 并附中文提示；
        ③ 命中 `INFRA_FAULT_ERROR_CODES` → 抛脱敏 `GameAdapterFaultError`；
        ④ 未命中任何白名单 → Fail-Closed 抛脱敏 `GameAdapterFaultError`（`retryable=True`）。
        ①②两条受控拒绝出口的 `raw_payload` 一律经 `_redact_json_like` 递归脱敏后再返回。

    为什么这么做（S1-AC-07）：
        底层未知错误码既可能来自新增业务规则、也可能来自真实设施故障，静默降级为
        "可自愈业务拒绝"会让上层模型用同一参数无限重试并把故障掩盖成推理失败；
        因此未知码一律按不可自愈故障上抛，交由人工闸门定位。
        同时 `raw_payload` 承载的是底层原始载荷，其中 `message` / `details` 常原样携带
        配置里的凭据明文，若不脱敏则"脱敏后的 DTO 与提示"会与泄露凭据的原始载荷一同返回。
    """
    raw_code = dto.code if isinstance(dto.code, str) else ""
    normalized_code = raw_code.strip()
    safe_message = _redact_text(dto.message, secrets).strip()
    safe_details = _redact_json_like(dict(dto.details), secrets)
    safe_tool_name = (
        _redact_text(dto.tool_name, secrets).strip()
        if isinstance(dto.tool_name, str) and dto.tool_name.strip()
        else None
    )
    effective_tool_name = safe_tool_name or tool_name

    if normalized_code == _READ_ONLY_MODE_CODE:
        blocked_dto = ReadOnlyBlockedDTO(
            tool_name=effective_tool_name,
            error_reason=safe_message or "只读模式禁止该写操作",
        )
        return McpToolCallOutcome(
            kind=McpOutcomeKind.READ_ONLY_BLOCKED,
            tool_name=tool_name,
            raw_payload=_redact_json_like(raw_payload, secrets),
            read_only_blocked=blocked_dto,
            remediation_hint=build_remediation_hint(
                effective_tool_name,
                _READ_ONLY_MODE_CODE,
                safe_message,
                safe_details,
                secret_values=secrets,
            ),
        )

    safe_error = ToolErrorDTO(
        code=normalized_code or "UNKNOWN_TOOL_ERROR",
        message=safe_message or f"工具 {effective_tool_name} 返回业务错误码 {normalized_code or '<空>'}",
        tool_name=safe_tool_name,
        details=safe_details,
    )

    if normalized_code in RECOVERABLE_BUSINESS_ERROR_CODES:
        safe_raw_payload = _redact_json_like(raw_payload, secrets)
        hint = build_remediation_hint(
            effective_tool_name,
            normalized_code,
            safe_message,
            safe_details,
            secret_values=secrets,
        )
        proof: _FrameworkPrecheckProof | None = None
        if _framework_precheck_verified:
            raw_payload_fingerprint = _build_exact_raw_payload_fingerprint(safe_raw_payload)
            if raw_payload_fingerprint is not None:
                proof = _FrameworkPrecheckProof(
                    _seal=_FRAMEWORK_PRECHECK_SEAL,
                    tool_name=tool_name,
                    code=normalized_code,
                    message=safe_error.message,
                    remediation_hint=hint,
                    truncated=bool(_framework_precheck_truncated),
                    raw_payload_fingerprint=raw_payload_fingerprint,
                )
        outcome = McpToolCallOutcome(
            kind=McpOutcomeKind.BUSINESS_REJECTED,
            tool_name=tool_name,
            raw_payload=safe_raw_payload,
            tool_error=safe_error,
            remediation_hint=hint,
        )
        if proof is not None:
            _register_framework_precheck_proof(outcome, proof)
        return outcome

    classification = (
        "INFRA_FAULT" if normalized_code in INFRA_FAULT_ERROR_CODES else "UNKNOWN_CODE_FAIL_CLOSED"
    )
    fault_details = dict(safe_details)
    fault_details["classification"] = classification
    fault_details["error_code"] = normalized_code or "UNKNOWN"
    raise build_adapter_fault_error(
        code=normalized_code or "MCP_TOOL_ERROR_UNKNOWN",
        message=safe_message or f"工具 {effective_tool_name} 返回不可自愈故障（{classification}）",
        tool_name=effective_tool_name,
        retryable=True,
        confirmation_sent=confirmation_sent,
        details=fault_details,
        secret_values=secrets,
    )


def _classify_framework_rejection(
    *,
    tool_name: str,
    payload_mapping: dict[str, Any] | None,
    raw_text: str | None,
    confirmation_sent: bool,
    secrets: tuple[str, ...],
) -> McpToolCallOutcome[Any]:
    """把 MCP 框架层前置拦截的纯文本拒绝识别为可自愈业务拒绝。

    做什么：
        以文本特征判定：命中 `Unknown tool:` 合成 `UNKNOWN_TOOL`；同时命中
        `validation error for` 与 `Arguments` 合成 `INVALID_PARAMS`；
        其余情况一律抛 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`。

    为什么这么做（S1-AC-07）：
        这两类拦截发生在工具函数执行之前，属于模型可通过改参数或换工具自愈的拒绝；
        但若放宽为"任何纯文本错误都算业务拒绝"，真实的管道损坏与桥接崩溃就会被
        静默吞成可重试业务错，因此必须严格限定特征文本。
    """
    diagnostic_text = raw_text.strip() if isinstance(raw_text, str) and raw_text.strip() else ""
    if not diagnostic_text and payload_mapping is not None:
        diagnostic_text = json.dumps(payload_mapping, ensure_ascii=False, sort_keys=True)
    lowered = diagnostic_text.lower()

    synthesized_code: str | None = None
    if _FRAMEWORK_UNKNOWN_TOOL_MARKER in lowered:
        synthesized_code = "UNKNOWN_TOOL"
    elif (
        _FRAMEWORK_VALIDATION_MARKER in lowered
        and _FRAMEWORK_ARGUMENTS_MARKER in lowered
    ):
        synthesized_code = "INVALID_PARAMS"

    if synthesized_code is not None:
        is_truncated = len(diagnostic_text) > _DIAGNOSTIC_MESSAGE_LIMIT
        synthesized_dto = ToolErrorDTO(
            code=synthesized_code,
            message=_truncate_diagnostic(diagnostic_text),
            tool_name=tool_name,
            details={"framework_precheck": True},
        )
        return _classify_tool_error(
            tool_name=tool_name,
            dto=synthesized_dto,
            raw_payload=payload_mapping if payload_mapping is not None else diagnostic_text,
            confirmation_sent=confirmation_sent,
            secrets=secrets,
            _framework_precheck_verified=True,
            _framework_precheck_truncated=is_truncated,
        )

    raise build_adapter_fault_error(
        code=_PROTOCOL_PAYLOAD_CORRUPTED,
        message="MCP 错误结果既非标准业务错误载荷，也不命中框架层前置拦截特征",
        tool_name=tool_name,
        retryable=False,
        confirmation_sent=confirmation_sent,
        details={
            "diagnostic_excerpt": _truncate_diagnostic(diagnostic_text),
            "has_structured_payload": payload_mapping is not None,
        },
        secret_values=secrets,
    )


# =============================================================================
# 六、 成功路径载荷提取
# =============================================================================


def _finalize_scalar_payload(
    scalar_text: str,
    *,
    tool_name: str,
    effective_scalar: bool,
    expected_model: type[BaseModel] | None,
    confirmation_sent: bool,
    secrets: tuple[str, ...],
) -> str:
    """校验并返回受控标量字符串载荷。

    做什么：
        未放行标量时抛 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`；放行但误传 `expected_model` 时
        抛 `MCP_RESPONSE_SCHEMA_INVALID`；否则原样返回字符串。

    为什么这么做（S1-AC-06）：
        仅 `save_turn_snapshot` 等已登记工具允许返回裸字符串；其余工具出现标量说明协议
        已偏离契约，必须 Fail-Closed。同时"标量 + 期望模型"是调用方参数错误，
        必须用独立的 schema 错误码区分于载荷损坏。
    """
    if not effective_scalar:
        raise build_adapter_fault_error(
            code=_PROTOCOL_PAYLOAD_CORRUPTED,
            message=(
                f"工具 {tool_name} 返回纯文本标量载荷，但该工具未登记为标量返回工具，"
                "请显式传入 allow_scalar_str 或核对 M2 契约"
            ),
            tool_name=tool_name,
            retryable=False,
            confirmation_sent=confirmation_sent,
            details={"scalar_length": len(scalar_text)},
            secret_values=secrets,
        )
    if expected_model is not None:
        raise build_adapter_fault_error(
            code=_RESPONSE_SCHEMA_INVALID,
            message=(
                f"工具 {tool_name} 返回标量字符串，无法反序列化为 {expected_model.__name__}；"
                "标量工具调用不得传 expected_model"
            ),
            tool_name=tool_name,
            retryable=False,
            confirmation_sent=confirmation_sent,
            details={"expected_model": expected_model.__name__},
            secret_values=secrets,
        )
    return scalar_text


def _extract_success_payload(
    *,
    tool_name: str,
    structured_content: Any,
    content_chunks: Any,
    effective_scalar: bool,
    expected_model: type[BaseModel] | None,
    confirmation_sent: bool,
    secrets: tuple[str, ...],
) -> dict[str, Any] | str:
    """按"结构化优先、文本回退"的双路径规则提取成功载荷。

    做什么：
        1. `structured_content` 为非空字典时直接采用；
        2. 否则回退首个 `TextContent.text`（或字符串型 `structured_content`）并 `json.loads`；
        3. 解析为对象返回字典；解析为字符串或解析失败且文本非空时，仅在标量放行下返回字符串；
        4. 空内容块、非对象非字符串 JSON、未放行的标量一律抛故障。

    为什么这么做（S1-AC-06）：
        `mcp 2.3.0` 对 DTO 工具填充 `structured_content`，对 `str` 工具只填充文本块，
        两条路径都必须无损支持；严格区分"对象/字符串/其它"可避免把畸形载荷误读成成功。
    """
    if isinstance(structured_content, Mapping) and structured_content:
        return dict(structured_content)

    candidate_text: str | None = None
    if isinstance(structured_content, str) and structured_content.strip():
        candidate_text = structured_content
    else:
        text_chunk = _first_text_content(content_chunks)
        if isinstance(text_chunk, str) and text_chunk.strip():
            candidate_text = text_chunk

    if candidate_text is None:
        raise build_adapter_fault_error(
            code=_PROTOCOL_PAYLOAD_CORRUPTED,
            message=f"工具 {tool_name} 的成功结果为空白载荷（无结构化内容且无文本内容块）",
            tool_name=tool_name,
            retryable=False,
            confirmation_sent=confirmation_sent,
            details={"content_block_count": len(content_chunks) if isinstance(content_chunks, (list, tuple)) else 0},
            secret_values=secrets,
        )

    parsed = _try_json_load(candidate_text)
    if parsed is None:
        return _finalize_scalar_payload(
            candidate_text.strip(),
            tool_name=tool_name,
            effective_scalar=effective_scalar,
            expected_model=expected_model,
            confirmation_sent=confirmation_sent,
            secrets=secrets,
        )
    if isinstance(parsed, Mapping):
        return dict(parsed)
    if isinstance(parsed, str):
        return _finalize_scalar_payload(
            parsed,
            tool_name=tool_name,
            effective_scalar=effective_scalar,
            expected_model=expected_model,
            confirmation_sent=confirmation_sent,
            secrets=secrets,
        )
    raise build_adapter_fault_error(
        code=_PROTOCOL_PAYLOAD_CORRUPTED,
        message=f"工具 {tool_name} 的 JSON 载荷既非对象也非字符串，无法判定为合法业务结果",
        tool_name=tool_name,
        retryable=False,
        confirmation_sent=confirmation_sent,
        details={"payload_json_type": type(parsed).__name__},
        secret_values=secrets,
    )


# =============================================================================
# 七、 受控门控态识别
# =============================================================================


def _try_parse_confirm_required(payload: Mapping[str, Any]) -> ConfirmRequiredDTO | None:
    """按 `requires_confirmation` / `status` 指纹识别二次确认令牌载荷。

    做什么：
        指纹命中后尝试 `model_validate`，校验失败视为"不是该受控态"并返回 `None`。

    为什么这么做（S1-AC-06）：
        `ConfirmRequiredDTO` 优先级高于 `expected_model`，因为高危写操作首次调用返回的是
        挂起待确认令牌而非业务结果，直接强转业务模型会误报 schema 故障。
    """
    if payload.get("requires_confirmation") is not True:
        return None
    if payload.get("status") != "CONFIRMATION_REQUIRED":
        return None
    try:
        return ConfirmRequiredDTO.model_validate(dict(payload))
    except ValidationError:
        return None


def _try_parse_read_only_blocked(payload: Mapping[str, Any]) -> ReadOnlyBlockedDTO | None:
    """按 `blocked_by` / `executed` 指纹识别只读模式拦截载荷。

    做什么：
        指纹命中后尝试 `model_validate`，校验失败视为"不是该受控态"并返回 `None`。

    为什么这么做（S1-AC-06）：
        只读拦截不是故障也不是成功，必须映射为独立的 `READ_ONLY_BLOCKED` 态，
        让上层改用只读查询或转人工授权，而不是把拦截误记为执行成功。
    """
    if payload.get("blocked_by") != _READ_ONLY_BLOCKED_BY:
        return None
    if payload.get("executed") is not False:
        return None
    try:
        return ReadOnlyBlockedDTO.model_validate(dict(payload))
    except ValidationError:
        return None


def _try_parse_defensive_tool_error(payload: Mapping[str, Any]) -> ToolErrorDTO | None:
    """防御性识别 `is_error=False` 却被透传的错误载荷。

    做什么：
        仅当 `ok` 明确为 `False` 时才尝试按 `ToolErrorDTO` 校验。

    为什么这么做（S1-AC-07）：
        `ToolErrorDTO` 的 `ok` 字段带默认值，若不加 `ok is False` 前置条件，
        任何恰好含 `code` 与 `message` 的正常业务 DTO 都会被误判为业务错误。
    """
    if payload.get("ok") is not False:
        return None
    return _try_parse_tool_error(payload)


# =============================================================================
# 八、 统一解包入口
# =============================================================================


def unpack_mcp_tool_result(
    tool_name: str,
    result: Any,
    *,
    expected_model: type[TModel] | None = None,
    allow_scalar_str: bool = False,
    confirmation_sent: bool = False,
    secret_values: Iterable[str] = (),
) -> McpToolCallOutcome[TModel]:
    """把单次 MCP `CallToolResult` 解包为强类型受控态结果。

    做什么（严格五步，顺序不可调换）：
        1. 容器校验：必须具备 `is_error` / `content` / `structured_content` 且非交互挂起结果，
           否则抛 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`；
        2. 错误分支（`is_error is True`）：`READ_ONLY_MODE` → `READ_ONLY_BLOCKED`；
           可自愈业务码 → `BUSINESS_REJECTED` + 中文提示；设施故障码与未知码 → 抛脱敏
           `GameAdapterFaultError`；非标准载荷仅在命中框架拦截特征时合成业务拒绝，其余抛载荷损坏；
        3. 成功分支（`is_error is False`）：结构化字典优先、文本 JSON 回退，标量仅在
           显式放行或工具已登记时接受；
        4. 受控门控态：`ConfirmRequiredDTO` → `CONFIRM_REQUIRED`（优先于 `expected_model`）；
           `ReadOnlyBlockedDTO` → `READ_ONLY_BLOCKED`；防御性透传的 `ToolErrorDTO` 走四级分类；
           `EndTurnResultDTO(status="BLOCKED")`、`NextTurnSyncResultDTO(synced=False /
           interrupted_by_diplo_prompt=True)` 及含 `timed_out=True` 的合法业务结果 DTO
           在 `is_error=False` 下属于 `OK` 受控业务态，直通强类型校验，绝不误判为故障；
           受控门控态的 `raw_payload` 与错误分支一致，返回前统一递归脱敏；
        5. 强类型校验：传入 `expected_model` 时执行 `model_validate`，失败转
           `MCP_RESPONSE_SCHEMA_INVALID` 脱敏故障。

    为什么这么做（S1-D3 / S1-AC-06 / S1-AC-07）：
        Layer 1/Layer 2 只应看到"成功数据 / 待确认 / 只读拦截 / 可自愈拒绝 / 不可自愈故障"
        五种确定性结局；本函数是唯一收口点，任何协议偏差都必须在此 Fail-Closed，
        错误、拒绝、故障及诊断出口按调用方提供的敏感明文清单完成脱敏。
        成功结果的 `raw_payload` 无损保留。合法 `CONFIRM_REQUIRED` 的确认令牌在
        `confirm_required` DTO 中保留，以便后续确认，其 `raw_payload` 仍递归脱敏。
        `confirmation_sent` 则原样透传以保证高危指令的副作用判定不被跨请求串扰。
    """
    secrets = _normalize_secret_values(secret_values)
    normalized_tool_name = tool_name.strip() if isinstance(tool_name, str) else ""
    if not normalized_tool_name:
        normalized_tool_name = _UNKNOWN_TOOL_LABEL

    _assert_result_container(
        result,
        normalized_tool_name,
        confirmation_sent=confirmation_sent,
        secrets=secrets,
    )

    content_chunks = result.content
    structured_content = result.structured_content
    is_error_value = result.is_error

    if is_error_value is True:
        return _unpack_error_result(
            tool_name=normalized_tool_name,
            structured_content=structured_content,
            content_chunks=content_chunks,
            confirmation_sent=confirmation_sent,
            secrets=secrets,
        )

    effective_scalar = bool(allow_scalar_str) or normalized_tool_name in SCALAR_STRING_TOOLS
    payload = _extract_success_payload(
        tool_name=normalized_tool_name,
        structured_content=structured_content,
        content_chunks=content_chunks,
        effective_scalar=effective_scalar,
        expected_model=expected_model,
        confirmation_sent=confirmation_sent,
        secrets=secrets,
    )

    if isinstance(payload, str):
        return McpToolCallOutcome(
            kind=McpOutcomeKind.OK,
            tool_name=normalized_tool_name,
            raw_payload=payload,
        )

    confirm_dto = _try_parse_confirm_required(payload)
    if confirm_dto is not None:
        return McpToolCallOutcome(
            kind=McpOutcomeKind.CONFIRM_REQUIRED,
            tool_name=normalized_tool_name,
            raw_payload=_redact_json_like(payload, secrets),
            confirm_required=confirm_dto,
        )

    blocked_dto = _try_parse_read_only_blocked(payload)
    if blocked_dto is not None:
        safe_blocked_dto = ReadOnlyBlockedDTO(
            tool_name=_redact_text(blocked_dto.tool_name, secrets),
            error_reason=_redact_text(blocked_dto.error_reason, secrets),
        )
        return McpToolCallOutcome(
            kind=McpOutcomeKind.READ_ONLY_BLOCKED,
            tool_name=normalized_tool_name,
            raw_payload=_redact_json_like(payload, secrets),
            read_only_blocked=safe_blocked_dto,
            remediation_hint=build_remediation_hint(
                normalized_tool_name,
                _READ_ONLY_MODE_CODE,
                safe_blocked_dto.error_reason,
                None,
                secret_values=secrets,
            ),
        )

    defensive_error_dto = _try_parse_defensive_tool_error(payload)
    if defensive_error_dto is not None:
        return _classify_tool_error(
            tool_name=normalized_tool_name,
            dto=defensive_error_dto,
            raw_payload=payload,
            confirmation_sent=confirmation_sent,
            secrets=secrets,
        )

    validated_model: TModel | None = None
    if expected_model is not None:
        try:
            validated_model = expected_model.model_validate(payload)
        except ValidationError as exc:
            error_types = sorted({str(item.get("type", "unknown")) for item in exc.errors()})
            field_paths = sorted(
                {
                    ".".join(str(part) for part in item.get("loc", ()))
                    for item in exc.errors()
                    if item.get("loc")
                }
            )
            raise build_adapter_fault_error(
                code=_RESPONSE_SCHEMA_INVALID,
                message=(
                    f"工具 {normalized_tool_name} 的返回载荷无法反序列化为 "
                    f"{expected_model.__name__}（校验错误 {exc.error_count()} 项）"
                ),
                tool_name=normalized_tool_name,
                retryable=False,
                confirmation_sent=confirmation_sent,
                details={
                    "expected_model": expected_model.__name__,
                    "error_count": exc.error_count(),
                    "error_types": error_types,
                    "field_paths": field_paths,
                },
                secret_values=secrets,
            ) from exc

    return McpToolCallOutcome(
        kind=McpOutcomeKind.OK,
        tool_name=normalized_tool_name,
        raw_payload=payload,
        model=validated_model,
    )


def _unpack_error_result(
    *,
    tool_name: str,
    structured_content: Any,
    content_chunks: Any,
    confirmation_sent: bool,
    secrets: tuple[str, ...],
) -> McpToolCallOutcome[Any]:
    """处理 `is_error is True` 分支：解析 `ToolErrorDTO` 并路由到四级分类。

    做什么：
        先尝试从 `structured_content` 解析对象载荷，再回退首个文本块 JSON；
        解析成功即交给 `_classify_tool_error`，解析失败转框架拦截特征识别。

    为什么这么做（S1-AC-07）：
        M2 正常错误路径把 `ToolErrorDTO` JSON 放在文本块里，而框架层前置拦截可能是
        纯文本；两者必须走不同通道，才能既保留结构化错误码分类又识别框架拦截。
    """
    payload_mapping = _coerce_payload_mapping(structured_content)
    raw_text = _first_text_content(content_chunks)

    dto = _try_parse_tool_error(payload_mapping)
    if dto is None and isinstance(raw_text, str) and raw_text.strip():
        dto = _try_parse_tool_error(_try_json_load(raw_text))

    if dto is not None:
        return _classify_tool_error(
            tool_name=tool_name,
            dto=dto,
            raw_payload=payload_mapping if payload_mapping is not None else raw_text,
            confirmation_sent=confirmation_sent,
            secrets=secrets,
        )

    return _classify_framework_rejection(
        tool_name=tool_name,
        payload_mapping=payload_mapping,
        raw_text=raw_text,
        confirmation_sent=confirmation_sent,
        secrets=secrets,
    )


__all__: list[str] = [
    "INFRA_FAULT_ERROR_CODES",
    "RECOVERABLE_BUSINESS_ERROR_CODES",
    "SCALAR_STRING_TOOLS",
    "TModel",
    "McpOutcomeKind",
    "McpToolCallOutcome",
    "build_adapter_fault_error",
    "build_remediation_hint",
    "is_verified_framework_precheck_outcome",
    "unpack_mcp_tool_result",
]

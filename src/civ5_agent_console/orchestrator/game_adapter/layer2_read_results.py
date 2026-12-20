"""构造 B 通道的只读工具回执，在文本和故障详情出站前统一脱敏。

依赖红线
禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
禁止动态导入、直接标准输出及直接依赖 PIL。通道 B 只读，零游戏写入，
不核销确认令牌，不发起签约或状态变更写操作，仅复用既有的敏感信息收集、脱敏与故障构造只读辅助依赖。
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from typing import Any

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.orchestrator import ImageRefDTO, ReadOnlyToolResultDTO, ShortCodeEntryDTO

from .layer2_state import AdapterState
from .layer2_write_faults import (
    _is_sensitive_write_key,
    collect_state_secrets,
    redact_write_data,
    redact_write_text,
)
from .protocol import build_adapter_fault_error, build_remediation_hint


@dataclass(frozen=True, slots=True)
class ReadToolOutput:
    """携带原生读工具或扩展处理器的内容、资产引用和回合观察。"""

    payload: Any = None
    content_text: str | None = None
    new_image_ref: ImageRefDTO | None = None
    local_short_codes: tuple[ShortCodeEntryDTO, ...] = ()
    turn_advanced_observed: bool = False


class ReadToolRejected(Exception):
    """携带可交给模型纠正的业务拒绝信息。"""

    def __init__(self, error_code: str, message: str, remediation: str = "") -> None:
        """保留业务码与纠偏建议，供调用层构造普通失败回执。"""
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.remediation = remediation


def _collect_result_secrets(
    state: AdapterState | None,
    extra_secrets: Sequence[str],
    *values: Any,
) -> tuple[str, ...]:
    """汇总嵌套敏感键的明文值，使同一回执中的普通字段和文本也能脱敏。"""
    pending = list(values)
    seen: set[int] = set()
    found: set[str] = set()
    while pending:
        value = pending.pop()
        value_type = type(value)
        # 与结构化脱敏使用相同的原生容器范围，避免调用自定义对象的方法。
        if value_type is not dict and value_type is not list and value_type is not tuple:
            continue
        container_id = id(value)
        if container_id in seen:
            continue
        seen.add(container_id)
        if value_type is dict:
            for key, item in value.items():
                if type(key) is str and type(item) is str and item.strip() and _is_sensitive_write_key(key):
                    found.add(item)
                pending.append(item)
        else:
            pending.extend(value)

    # 保留原有脱敏函数对单个字符串参数的兼容行为。
    extras = (extra_secrets,) if type(extra_secrets) is str else extra_secrets
    secrets = (*extras, *found)
    return collect_state_secrets(state, extra_secrets=secrets) if state is not None else secrets


def build_success_result(
    call_id: str,
    tool_name: str,
    output: ReadToolOutput,
    *,
    state: AdapterState | None = None,
    extra_secrets: Sequence[str] = (),
) -> ReadOnlyToolResultDTO:
    """优先使用显式文本，否则将递归脱敏的游戏数据序列化为 JSON。"""
    secrets = _collect_result_secrets(state, extra_secrets, output.payload)
    if output.content_text is not None and output.content_text.strip():
        content = redact_write_text(output.content_text, secret_values=secrets)
    elif output.payload is not None:
        content = json.dumps(redact_write_data(output.payload, secret_values=secrets), ensure_ascii=False)
    else:
        raise ValueError("只读工具成功回包必须提供有效文本或结构化内容")

    # DTO 禁止 call_id 和 tool_name 含内部空白。E6-3b 在调用前核验，回执仍走正常校验。
    return ReadOnlyToolResultDTO(
        call_id=call_id,
        tool_name=tool_name,
        ok=True,
        content_text=content,
        new_image_ref=output.new_image_ref,
        local_short_codes=list(output.local_short_codes),
    )


def build_rejected_result(
    call_id: str,
    tool_name: str,
    *,
    error_code: str,
    message: str,
    remediation: str = "",
    state: AdapterState | None = None,
    extra_secrets: Sequence[str] = (),
) -> ReadOnlyToolResultDTO:
    """生成脱敏的业务拒绝回执，缺少明确建议时使用协议层纠偏提示。"""
    secrets = collect_state_secrets(state, extra_secrets=extra_secrets) if state is not None else extra_secrets
    safe_code = redact_write_text(error_code, secret_values=secrets).strip() or "UNKNOWN"
    safe_message = redact_write_text(message, secret_values=secrets).strip() or "只读请求被拒绝。"
    hint = redact_write_text(remediation, secret_values=secrets).strip()
    if not hint:
        hint = build_remediation_hint(tool_name, safe_code, safe_message, secret_values=secrets)
        hint = redact_write_text(hint, secret_values=secrets)
    return ReadOnlyToolResultDTO(
        call_id=call_id,
        tool_name=tool_name,
        ok=False,
        content_text=f"[{safe_code}] {safe_message}\n纠偏建议：{hint}",
    )


def build_fault_result(
    call_id: str,
    tool_name: str,
    *,
    error_code: str,
    message: str,
    exc: BaseException | None = None,
    details: Mapping[str, Any] | None = None,
    state: AdapterState | None = None,
    extra_secrets: Sequence[str] = (),
) -> ReadOnlyToolResultDTO:
    """沿用可信故障的诊断数据并再次脱敏，只读通道的确认发送标志固定为 False。"""
    if isinstance(exc, asyncio.CancelledError):
        raise exc

    fault_details = dict(details) if details is not None else {}
    source = exc.fault if isinstance(exc, GameAdapterFaultError) else None
    # 先收集再合并，避免被覆盖的详情字段仍在消息中泄漏。
    source_details = source.details if source is not None else None
    secrets = _collect_result_secrets(state, extra_secrets, fault_details, source_details)
    retryable = False
    if source is not None:
        error_code, message, retryable = source.code, source.message, source.retryable
        fault_details.update(source.details)

    # 通用异常可能携带原始凭据，诊断仅使用显式消息或已结构化的适配器故障。
    fault = build_adapter_fault_error(
        code=redact_write_text(error_code, secret_values=secrets),
        message=redact_write_text(message, secret_values=secrets),
        tool_name=redact_write_text(tool_name, secret_values=secrets),
        retryable=retryable,
        confirmation_sent=False,
        details=redact_write_data(fault_details, secret_values=secrets),
        secret_values=secrets,
    ).fault
    return ReadOnlyToolResultDTO(
        call_id=call_id,
        tool_name=tool_name,
        ok=False,
        content_text=f"[{fault.code}] {fault.message}",
        is_infra_fault=True,
        fault=fault,
    )

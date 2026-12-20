"""为 B 通道执行单次外交询价，双重核验只读结算证据，禁止核销令牌或降级签约。

依赖红线
禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
禁止动态导入、直接标准输出及直接依赖 PIL。通道 B 只读，零游戏写入，
不核销确认令牌，不发起签约或状态变更写操作，仅复用既有的询价参数校验、回包核验与脱敏只读辅助依赖。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.diplomacy import ProposeDealResultDTO
from civ5_agent_console.schemas.llm import ToolSpecDTO

from .layer2_deal_eval_params import build_deal_evaluation_tool_spec, prepare_deal_evaluation_arguments
from .layer2_read_results import ReadToolOutput, ReadToolRejected, _collect_result_secrets
from .layer2_read_tools import ReadToolExtension
from .layer2_state import AdapterState, TurnIdentity
from .layer2_write_faults import redact_write_data
from .protocol import (
    RECOVERABLE_BUSINESS_ERROR_CODES,
    McpOutcomeKind,
    McpToolCallOutcome,
    build_adapter_fault_error,
)

_NATIVE_TOOL = "propose_or_execute_deal"


def _fault(message: str, code: str = "MCP_PROTOCOL_PAYLOAD_CORRUPTED") -> GameAdapterFaultError:
    """仅用固定诊断构造故障，避免原始回包、确认令牌和传输异常进入回执。"""
    return build_adapter_fault_error(
        code=code, message=message, tool_name=_NATIVE_TOOL, retryable=False, confirmation_sent=False,
    )


def _checked_evaluation(
    outcome: McpToolCallOutcome[ProposeDealResultDTO], target: int,
) -> ProposeDealResultDTO:
    """分流拒绝和索令，逐项比对原始字段与模型，防止默认值和类型转换掩盖协议冲突。"""
    if (type(outcome) is not McpToolCallOutcome or type(outcome.tool_name) is not str
            or outcome.tool_name != _NATIVE_TOOL):
        raise _fault("外交询价回包的工具名或结果类型不符。")
    if outcome.kind is McpOutcomeKind.CONFIRM_REQUIRED or outcome.confirm_required is not None:
        raise _fault("外交询价意外要求确认，已停止处理。", "UNEXPECTED_CONFIRM_REQUIRED")
    if outcome.kind is McpOutcomeKind.READ_ONLY_BLOCKED:
        raise ReadToolRejected(
            "READ_ONLY_MODE", "当前只读服务拦截了外交询价。",
            "请改用外交概览查看可交易项目，不要提交交易或确认令牌。",
        )
    if outcome.kind is McpOutcomeKind.BUSINESS_REJECTED:
        code = outcome.tool_error.code if outcome.tool_error is not None else None
        if type(code) is not str or code not in RECOVERABLE_BUSINESS_ERROR_CODES:
            code = "BUSINESS_REJECTED"
        raise ReadToolRejected(
            code, "外交询价被拒绝。", "请核对目标玩家、双方可交易项目和数量后再询价。",
        )
    model, raw = outcome.model, outcome.raw_payload
    if (outcome.kind is not McpOutcomeKind.OK or outcome.tool_error is not None
            or outcome.read_only_blocked is not None or type(model) is not ProposeDealResultDTO
            or type(raw) is not dict):
        raise _fault("外交询价回包状态异常或缺少结算模型、原始对象。")
    # 残缺的门控载荷可能未被协议层识别，结算 DTO 又会忽略额外字段，不能据此放行。
    if (raw.get("requires_confirmation") is True or raw.get("status") == "CONFIRMATION_REQUIRED"
            or "confirm_token" in raw):
        raise _fault("外交询价回包混入确认请求。", "UNEXPECTED_CONFIRM_REQUIRED")
    if raw.get("blocked_by") == "READ_ONLY_MODE" or raw.get("ok") is False:
        raise _fault("外交询价成功回包混入拒绝标记。")

    required = {
        "settlement_kind": "DIPLO_DEAL", "target_player_id": target,
        "evaluate_only": True, "applied": False, "timed_out": False,
    }
    for field, expected in required.items():
        # 缺失字段取 None，无法与任何必需值匹配。先比类型，避免 True == 1 或 False == 0。
        for actual in (raw.get(field), getattr(model, field, None)):
            if type(actual) is not type(expected) or actual != expected:
                raise _fault(f"外交询价回包的 {field} 缺失或与只读请求不符。")
    return model


def _quote_output(
    state: AdapterState, arguments: dict[str, Any], outcome: McpToolCallOutcome[ProposeDealResultDTO], target: int,
) -> ReadToolOutput:
    """保留通过核验的报价明细，利用原文中的敏感值遮蔽快照普通字段内的回显。"""
    model = _checked_evaluation(outcome, target)
    try:
        payload = model.model_dump(mode="json", exclude_none=True, include={
            "settlement_kind", "target_player_id", "evaluate_only", "applied", "timed_out",
            "evaluate_mode", "deal_snapshot",
        })
        payload["summary"] = f"已完成对玩家 {target} 的外交询价，未签约。"
        secrets = _collect_result_secrets(state, (), arguments, outcome.raw_payload, payload)
        safe = redact_write_data(payload, secret_values=secrets)
        return ReadToolOutput(content_text=json.dumps(safe, ensure_ascii=False, allow_nan=False))
    except Exception:
        # 自由字段可能无法序列化，禁止把异常中的报价内容交给上层。
        pass
    raise _fault("外交询价的报价明细无法安全展示。") from None


class EvaluateDiplomaticDealExtension(ReadToolExtension):
    """以独立的只读工具名提供报价，让两级顾问无需接触签约和确认入口。"""

    name = "evaluate_diplomatic_deal"

    def build_spec(self) -> ToolSpecDTO:
        """复用询价参数模块的封闭规格，确保列举时不暴露签约控制字段。"""
        return build_deal_evaluation_tool_spec()

    async def invoke_in_operation(
        self, state: AdapterState, turn: TurnIdentity, arguments: dict[str, Any],
    ) -> ReadToolOutput:
        """在调用方已核对回合的共享锁内净化参数并只发一次请求，仅交付通过核验的脱敏报价。"""
        state.require_operation(self.name)
        args = prepare_deal_evaluation_arguments(state, arguments)
        target = args["target_player_id"]
        try:
            outcome = await state.call_tool(
                _NATIVE_TOOL, args, expected_model=ProposeDealResultDTO, confirmation_sent=False,
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            fault = _fault("外交询价调用超时。", "MCP_CALL_TIMEOUT")
        except (ConnectionError, EOFError):
            fault = _fault("外交询价连接中断。", "MCP_TRANSPORT_DISCONNECTED")
        except GameAdapterFaultError as exc:
            # 仅保留可识别的传输诊断码，不转发服务端自由文本或详情。
            code = exc.fault.code
            if code not in {
                "MCP_CALL_TIMEOUT", "MCP_CONNECT_TIMEOUT", "MCP_TRANSPORT_DISCONNECTED",
                "MCP_TRANSPORT_EOF", "MCP_PROTOCOL_PAYLOAD_CORRUPTED", "MCP_RESPONSE_SCHEMA_INVALID",
            }:
                code = "READ_TOOL_FAILED"
            fault = _fault("外交询价调用失败。", code)
        except Exception:
            fault = _fault("外交询价调用失败。", "READ_TOOL_FAILED")
        else:
            return _quote_output(state, arguments, outcome, target)

        # 离开捕获块再抛出，避免异常链携带底层错误原文。
        raise fault from None

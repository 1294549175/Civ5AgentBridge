"""E3-2 通用两步写确认内核、未决写隔离与并发防串令牌单元测试。"""

from __future__ import annotations

import asyncio
import dataclasses
import gc
import inspect
import json
import logging
from pathlib import Path
import time
import traceback
from types import MappingProxyType, SimpleNamespace
from typing import Any
import weakref

from pydantic import BaseModel, ConfigDict, Field
import pytest

from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StreamableHttpTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState, TurnIdentity
from civ5_agent_console.orchestrator.game_adapter.layer2_write_confirm import (
    WriteConfirmationKernel,
    WriteDispatchRequest,
    _MAX_MODEL_SANITIZE_DEPTH,
    _sanitize_pydantic_model,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_write_faults import (
    ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES,
    WriteSettlementStatus,
    WriteSettlementVerdict,
    make_standard_write_evaluator,
)
from civ5_agent_console.orchestrator.game_adapter.protocol import (
    _FRAMEWORK_PROOF_REGISTRY,
    McpOutcomeKind,
    McpToolCallOutcome,
    build_adapter_fault_error,
    build_remediation_hint,
    is_verified_framework_precheck_outcome,
    unpack_mcp_tool_result,
)
from civ5_agent_console.orchestrator.ports import REDACTED_PLACEHOLDER, GameAdapterFaultError
from civ5_agent_console.schemas.common import (
    ConfirmRequiredDTO,
    ReadOnlyBlockedDTO,
    ToolErrorDTO,
)
from civ5_agent_console.schemas.orchestrator import HighRiskDomainEnum, ImageRefDTO

_SECRET_BEARER = "bearer-live-secret-8842"
_SECRET_API_KEY = "sk-live-secret-99771122"
_SECRET_EXTRA = "extra-secret-header-4411"
_FORBIDDEN_LEAKS = (
    _SECRET_BEARER,
    _SECRET_API_KEY,
    _SECRET_EXTRA,
    "Bearer ",
    "sk-live-",
)


class _DummyWriteDTO(BaseModel):
    """写确认内核测试用标准写结果模型。"""

    executed: bool
    timed_out: bool = False
    error_reason: str | None = None
    turn_seq: int | None = None
    note: str = ""


class _DummyEndTurnDTO(BaseModel):
    """模拟 E5 `end_turn` 的受控阻塞/提交模型。"""

    status: str
    turn_seq: int | None = None
    blockers: list[str] = []


class _FakeAssetStore:
    """满足 `MediaAssetStorePort` 协议的离线最小替身。"""

    async def put_png(self, *args: Any, **kwargs: Any) -> ImageRefDTO:
        raise NotImplementedError

    async def get_asset_meta(self, image_ref_id: str) -> ImageRefDTO | None:
        return None

    async def list_turn_assets(self, game_id: str, turn_number: int) -> list[ImageRefDTO]:
        return []

    def resolve_local_path(self, image_ref_id: str) -> Path:
        return Path(f"fake/{image_ref_id}.png")


def _make_state(
    monkeypatch: pytest.MonkeyPatch,
    handler: Any,
) -> tuple[AdapterState, list[dict[str, Any]], TurnIdentity]:
    """构造带凭据配置与可控底层 `call_tool` 桩的 `AdapterState` 并标记可见视野。"""
    cfg = GameAdapterTransportConfig(
        transport="streamable-http",
        streamable_http=StreamableHttpTransportConfig(
            url="http://127.0.0.1:8765/mcp",
            headers={
                "Authorization": f"Bearer {_SECRET_BEARER}",
                "X-Api-Key": _SECRET_API_KEY,
            },
        ),
    )
    state = AdapterState(config=cfg, asset_store=_FakeAssetStore())
    turn = TurnIdentity(state._branch, "game-e32", 12, 5)
    state._turn = turn
    state._visible = True
    calls: list[dict[str, Any]] = []

    async def _stub_call_tool(
        name: str,
        arguments: dict[str, Any],
        **options: Any,
    ) -> McpToolCallOutcome[Any]:
        # 记录拷贝，防止后续 `confirm_args.clear()` 清空断言证据
        snapshot_args = json.loads(json.dumps(arguments))
        call_entry = {"name": name, "arguments": snapshot_args, "options": dict(options)}
        calls.append(call_entry)
        return await handler(len(calls), name, snapshot_args, options)

    monkeypatch.setattr(state._session, "call_tool", _stub_call_tool)
    return state, calls, turn


def _make_ok_reply(
    tool_name: str,
    *,
    executed: bool = True,
    timed_out: bool = False,
    error_reason: str | None = None,
    turn_seq: int | None = 6,
    note: str = "ok",
) -> McpToolCallOutcome[_DummyWriteDTO]:
    """构造标准写成功 `McpToolCallOutcome`。"""
    raw = {
        "executed": executed,
        "timed_out": timed_out,
        "error_reason": error_reason,
        "turn_seq": turn_seq,
        "note": note,
    }
    return McpToolCallOutcome(
        kind=McpOutcomeKind.OK,
        tool_name=tool_name,
        raw_payload=raw,
        model=_DummyWriteDTO.model_validate(raw),
    )


def _make_confirm_reply(
    tool_name: str,
    *,
    risk_category: str,
    token: str,
) -> McpToolCallOutcome[Any]:
    """构造合法 `CONFIRM_REQUIRED` 挑战回包。"""
    raw = {
        "requires_confirmation": True,
        "status": "CONFIRMATION_REQUIRED",
        "tool_name": tool_name,
        "risk_category": risk_category,
        "confirm_token": token,
        "expires_at_epoch": time.time() + 120.0,
        "ttl_sec": 120.0,
        "action_summary": f"确认执行 {tool_name} ({risk_category})",
        "preview_details": {"domain": risk_category},
    }
    return McpToolCallOutcome(
        kind=McpOutcomeKind.CONFIRM_REQUIRED,
        tool_name=tool_name,
        raw_payload=raw,
        confirm_required=ConfirmRequiredDTO.model_validate(raw),
    )


def _standard_evaluator():
    """构造标准写结果评估器，透传摘要、增量与 `turn_seq`。"""
    return make_standard_write_evaluator(
        success_field="executed",
        summary_builder=lambda m: f"已执行:{m.note}",
        delta_extractor=lambda m: {"note": m.note},
        turn_seq_extractor=lambda m: m.turn_seq,
    )


def _assert_no_secrets_leaked(blob: Any, extra_tokens: tuple[str, ...] = ()) -> None:
    """递归扫描任意对象/文本/日志，断言零敏感明文与令牌泄漏。"""
    text = json.dumps(blob, ensure_ascii=False, default=str) if not isinstance(blob, str) else blob
    for forbidden in (*_FORBIDDEN_LEAKS, *extra_tokens):
        assert forbidden not in text, f"检测到敏感明文泄漏: {forbidden!r}"


# =============================================================================
# 1. 本地前拒零下行与请求形态守卫
# =============================================================================


@pytest.mark.asyncio
async def test_layer2_write_confirm_local_precheck_rejects_zero_downstream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """外带 confirm_token（顶层/嵌套/驼峰）、非纯 JSON 与 MappingProxyType 均零下行前拒且不隔离。"""

    async def _never_called(*_args: Any) -> Any:
        raise AssertionError("本地前拒场景绝不允许触达底层 call_tool")

    state, calls, orig_turn = _make_state(monkeypatch, _never_called)
    kernel = WriteConfirmationKernel(state)
    evaluator = _standard_evaluator()

    bad_cases: list[tuple[str, Any, str]] = [
        ("cmd-top-tok", {"unit_id": 1, "confirm_token": "tok_aabbccddeeff"}, "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN"),
        ("cmd-nested-tok", {"payload": [{"confirmToken": "tok_1122334455"}]}, "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN"),
        ("cmd-camel-tok", {"Confirm-Token": "tok_9988776655"}, "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN"),
        ("cmd-non-json", {"ratio": float("nan")}, "NON_JSON_WRITE_ARGUMENTS"),
        ("cmd-proxy-map", MappingProxyType({"unit_id": 1}), "INVALID_WRITE_ARGUMENTS"),
    ]

    for cmd_id, args, expected_code in bad_cases:
        res = await kernel.execute(
            WriteDispatchRequest(
                tool_name="execute_unit_mission",
                arguments=args,
                expected_model=_DummyWriteDTO,
                evaluator=evaluator,
                command_id=cmd_id,
            )
        )
        assert res.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
        assert res.call_count == 0
        assert res.confirmation_sent is False
        assert res.confirm_token_auto_consumed is False
        assert res.outcome is None
        assert res.receipt is not None
        assert res.receipt.command_id == cmd_id
        assert res.receipt.ok is False
        assert res.receipt.side_effect_committed is False
        assert res.receipt.confirm_token_auto_consumed is False
        assert res.receipt.error_code == expected_code
        _assert_no_secrets_leaked(res.receipt.model_dump(mode="json"), ("tok_aabbccddeeff", "tok_1122334455", "tok_9988776655"))

    assert calls == []
    assert state._visible is True
    assert state._turn is orig_turn
    assert kernel.is_isolated is False
    assert kernel.unresolved_writes == ()


@pytest.mark.asyncio
async def test_layer2_write_confirm_request_validation_and_kernel_init(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非法构造参数、非法请求形态与非法 command_id 均零下行直接拒绝。"""
    with pytest.raises(TypeError):
        WriteConfirmationKernel(object())  # type: ignore[arg-type]

    async def _never_called(*_args: Any) -> Any:
        raise AssertionError("非法请求形态绝不允许下行")

    state, calls, _ = _make_state(monkeypatch, _never_called)
    kernel = WriteConfirmationKernel(state)
    evaluator = _standard_evaluator()

    with pytest.raises(ValueError):
        await kernel.execute("not-a-request")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        await kernel.execute(WriteDispatchRequest(" ", {}, _DummyWriteDTO, evaluator))
    with pytest.raises(ValueError):
        await kernel.execute(WriteDispatchRequest("move_unit", {}, dict, evaluator))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        await kernel.execute(WriteDispatchRequest("move_unit", {}, _DummyWriteDTO, evaluator, timeout_sec=0))
    with pytest.raises(ValueError):
        await kernel.execute(WriteDispatchRequest("move_unit", {}, _DummyWriteDTO, evaluator, timeout_sec=True))
    with pytest.raises(ValueError):
        await kernel.execute(WriteDispatchRequest("move_unit", {}, _DummyWriteDTO, evaluator, command_id="bad id"))
    with pytest.raises(ValueError):
        await kernel.execute(
            WriteDispatchRequest("move_unit", {}, _DummyWriteDTO, evaluator, command_id=f"cmd-{_SECRET_API_KEY}")
        )

    assert calls == []
    assert kernel.is_isolated is False


# =============================================================================
# 2. 四种底层结果全矩阵（OK / READ_ONLY / BUSINESS_REJECTED / CONFIRM_REQUIRED）
# =============================================================================


@pytest.mark.asyncio
async def test_layer2_write_confirm_first_call_ok_invalidates_vision_keeps_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """首发直接 OK：call_count=1、三真两假回执精确、缓存失效且保留 _turn。"""
    hook_seen: list[tuple[str, bool]] = []

    async def _handler(_idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]) -> McpToolCallOutcome[Any]:
        assert opts["confirmation_sent"] is False
        return _make_ok_reply(name, note="moved", turn_seq=7)

    async def _hook(reply: McpToolCallOutcome[Any], sent: bool) -> None:
        hook_seen.append((reply.tool_name, sent))

    state, calls, orig_turn = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    res = await kernel.execute(
        WriteDispatchRequest(
            tool_name="move_unit",
            arguments={"unit_id": 101, "x": 3, "y": 4},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-move-1",
            post_confirm_hook=_hook,
        )
    )

    assert res.status is WriteSettlementStatus.COMMITTED
    assert res.call_count == 1
    assert res.confirmation_sent is False
    assert res.confirm_token_auto_consumed is False
    assert res.receipt is not None
    assert res.receipt.ok is True
    assert res.receipt.side_effect_committed is True
    assert res.receipt.confirm_token_auto_consumed is False
    assert res.receipt.new_turn_seq == 7
    assert hook_seen == [("move_unit", False)]
    assert len(calls) == 1
    assert state._visible is False
    assert state._turn is orig_turn
    assert kernel.is_isolated is False


@pytest.mark.asyncio
async def test_layer2_write_confirm_first_call_read_only_valid_and_corrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """首发 READ_ONLY_BLOCKED 合法时零失效不隔离；损坏 DTO 载荷归故障并隔离。"""
    mode = {"corrupt": False}

    async def _handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> McpToolCallOutcome[Any]:
        raw = {
            "executed": False,
            "blocked_by": "READ_ONLY_MODE",
            "tool_name": name,
            "error_reason": "当前处于只读模式",
        }
        if not mode["corrupt"]:
            return McpToolCallOutcome(
                kind=McpOutcomeKind.READ_ONLY_BLOCKED,
                tool_name=name,
                raw_payload=raw,
                read_only_blocked=ReadOnlyBlockedDTO.model_validate(raw),
            )
        return McpToolCallOutcome(
            kind=McpOutcomeKind.READ_ONLY_BLOCKED,
            tool_name=name,
            raw_payload={"executed": True, "blocked_by": "READ_ONLY_MODE"},
            read_only_blocked=ReadOnlyBlockedDTO.model_validate(raw),
        )

    state, calls, orig_turn = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    req = WriteDispatchRequest(
        tool_name="purchase_city_asset",
        arguments={"city_id": 1},
        expected_model=_DummyWriteDTO,
        evaluator=_standard_evaluator(),
        command_id="cmd-ro-1",
    )
    res = await kernel.execute(req)
    assert res.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res.call_count == 1
    assert res.receipt is not None
    assert res.receipt.ok is False and res.receipt.side_effect_committed is False
    assert res.receipt.error_code == "READ_ONLY_MODE"
    assert state._visible is True and state._turn is orig_turn
    assert kernel.is_isolated is False

    mode["corrupt"] = True
    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute(req)
    assert exc_info.value.fault.confirmation_sent is False
    assert exc_info.value.fault.retryable is False
    assert state._visible is False
    assert kernel.is_isolated is True
    assert len(calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("err_code", sorted(ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES))
async def test_layer2_write_confirm_first_call_zero_side_effect_business_codes(
    monkeypatch: pytest.MonkeyPatch,
    err_code: str,
) -> None:
    """8 个零副作用业务拒绝码均返回三假回执、不失效缓存、不触发隔离。"""

    async def _handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> McpToolCallOutcome[Any]:
        raw = {"ok": False, "code": err_code, "message": f"前拒 {err_code}", "tool_name": name, "details": {}}
        return McpToolCallOutcome(
            kind=McpOutcomeKind.BUSINESS_REJECTED,
            tool_name=name,
            raw_payload=raw,
            tool_error=ToolErrorDTO.model_validate(raw),
        )

    state, calls, orig_turn = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    res = await kernel.execute(
        WriteDispatchRequest(
            tool_name="execute_unit_mission",
            arguments={"unit_id": 9},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id=f"cmd-biz-{err_code}",
        )
    )
    assert res.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res.call_count == 1
    assert res.receipt is not None
    assert res.receipt.ok is False
    assert res.receipt.side_effect_committed is False
    assert res.receipt.confirm_token_auto_consumed is False
    assert res.receipt.error_code == err_code
    assert len(calls) == 1
    assert state._visible is True and state._turn is orig_turn
    assert kernel.is_isolated is False


@pytest.mark.asyncio
@pytest.mark.parametrize("err_code", ["LUA_EXECUTION_ERROR", "LUA_RPC_ERROR"])
async def test_layer2_write_confirm_first_call_non_zero_side_effect_business_codes_isolate(
    monkeypatch: pytest.MonkeyPatch,
    err_code: str,
) -> None:
    """LUA_EXECUTION_ERROR 与 LUA_RPC_ERROR 必须保守归故障并触发未决隔离。"""

    async def _handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> McpToolCallOutcome[Any]:
        raw = {"ok": False, "code": err_code, "message": f"失败 {err_code}", "tool_name": name, "details": {}}
        return McpToolCallOutcome(
            kind=McpOutcomeKind.BUSINESS_REJECTED,
            tool_name=name,
            raw_payload=raw,
            tool_error=ToolErrorDTO.model_validate(raw),
        )

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute(
            WriteDispatchRequest(
                tool_name="execute_unit_mission",
                arguments={"unit_id": 9},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id=f"cmd-fail-{err_code}",
            )
        )
    assert exc_info.value.fault.confirmation_sent is False
    assert exc_info.value.fault.retryable is False
    assert exc_info.value.fault.code == err_code
    assert len(calls) == 1
    assert state._visible is False
    assert kernel.is_isolated is True


@pytest.mark.asyncio
@pytest.mark.parametrize("domain", list(HighRiskDomainEnum))
async def test_layer2_write_confirm_two_step_all_8_high_risk_domains(
    monkeypatch: pytest.MonkeyPatch,
    domain: HighRiskDomainEnum,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """全部 8 个 HighRiskDomainEnum 高危域：恰 2 次调用、参数差集严格仅多顶层 confirm_token、零令牌缓存与泄漏。"""
    caplog.set_level(logging.DEBUG)
    token_val = f"tok_{domain.value.lower()[:4]}0123456789abcdef"
    source_args: dict[str, Any] = {"actor_id": 42, "nested": {"domain": domain.value, "list": [1, 2]}}

    async def _handler(idx: int, name: str, args: dict[str, Any], opts: dict[str, Any]) -> McpToolCallOutcome[Any]:
        if idx == 1:
            assert opts["confirmation_sent"] is False
            assert "confirm_token" not in args
            # 模拟调用方在异步窗口篡改原 dict，内核不得受影响
            source_args["actor_id"] = 99999
            return _make_confirm_reply(name, risk_category=domain.value, token=token_val)
        assert idx == 2
        assert opts["confirmation_sent"] is True
        return _make_ok_reply(name, note=f"done-{domain.value}", turn_seq=9)

    state, calls, orig_turn = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    res = await kernel.execute(
        WriteDispatchRequest(
            tool_name="high_risk_action",
            arguments=source_args,
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id=f"cmd-hr-{domain.value}",
        )
    )

    assert res.status is WriteSettlementStatus.COMMITTED
    assert res.call_count == 2
    assert res.confirmation_sent is True
    assert res.confirm_token_auto_consumed is True
    assert res.receipt is not None
    assert res.receipt.ok is True
    assert res.receipt.side_effect_committed is True
    assert res.receipt.confirm_token_auto_consumed is True

    assert len(calls) == 2
    first_args = calls[0]["arguments"]
    second_args = calls[1]["arguments"]
    assert set(second_args.keys()) - set(first_args.keys()) == {"confirm_token"}
    assert second_args["confirm_token"] == token_val
    second_without_tok = {k: v for k, v in second_args.items() if k != "confirm_token"}
    assert second_without_tok == first_args
    assert second_without_tok["actor_id"] == 42

    assert state._visible is False
    assert state._turn is orig_turn
    assert kernel.is_isolated is False
    # 实例属性零令牌缓存 + 日志与回执零令牌明文泄漏
    _assert_no_secrets_leaked(vars(kernel), (token_val,))
    _assert_no_secrets_leaked(res.receipt.model_dump(mode="json"), (token_val,))
    _assert_no_secrets_leaked(caplog.text, (token_val,))


@pytest.mark.asyncio
async def test_layer2_write_confirm_invalid_confirm_dto_zero_second_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非法 ConfirmRequiredDTO（坏风险域/空白令牌）零二发并立即转入未决隔离。"""
    bad_tok = "tok_invalid99887766"

    async def _handler(idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> McpToolCallOutcome[Any]:
        assert idx == 1
        raw = {
            "requires_confirmation": True,
            "status": "CONFIRMATION_REQUIRED",
            "tool_name": name,
            "risk_category": "UNKNOWN_DOMAIN",
            "confirm_token": bad_tok,
            "expires_at_epoch": time.time() + 60.0,
            "ttl_sec": 60.0,
            "action_summary": "bad",
        }
        return McpToolCallOutcome(
            kind=McpOutcomeKind.CONFIRM_REQUIRED,
            tool_name=name,
            raw_payload=raw,
            confirm_required=ConfirmRequiredDTO.model_construct(**raw),
        )

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute(
            WriteDispatchRequest("declare_war", {"target": 1}, _DummyWriteDTO, _standard_evaluator(), command_id="cmd-bad-c")
        )
    assert len(calls) == 1
    assert exc_info.value.fault.confirmation_sent is False
    assert exc_info.value.fault.retryable is False
    assert kernel.is_isolated is True
    _assert_no_secrets_leaked(exc_info.value.to_dict(), (bad_tok,))


# =============================================================================
# 3. 两阶段故障二分、零自动重放与只读对账可用性
# =============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    [
        "conn_error",
        "eof_error",
        "timeout_error",
        "rpc_timeout_fault",
        "bridge_unavailable_fault",
        "corrupted_outcome",
        "timed_out_true",
        "executed_false",
        "evaluator_raises",
        "post_hook_raises",
    ],
)
async def test_layer2_write_confirm_first_phase_faults_and_readonly_still_works(
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
) -> None:
    """首发期全类故障：confirmation_sent=False、call_count=1、隔离后续写且不拉死只读查询。"""

    async def _handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        if name == "get_turn_overview":
            return McpToolCallOutcome(kind=McpOutcomeKind.OK, tool_name=name, raw_payload={"ok": True})
        if scenario == "conn_error":
            raise ConnectionError(f"disconnect Authorization: Bearer {_SECRET_BEARER}")
        if scenario == "eof_error":
            raise EOFError(f"eof {_SECRET_API_KEY}")
        if scenario == "timeout_error":
            raise TimeoutError(f"timeout {_SECRET_EXTRA}")
        if scenario == "rpc_timeout_fault":
            raise build_adapter_fault_error(code="RPC_TIMEOUT", message="rpc timeout", tool_name=name, confirmation_sent=False)
        if scenario == "bridge_unavailable_fault":
            raise build_adapter_fault_error(code="BRIDGE_UNAVAILABLE", message="bridge down", tool_name=name, confirmation_sent=False)
        if scenario == "corrupted_outcome":
            return {"not": "an outcome"}
        if scenario == "timed_out_true":
            return _make_ok_reply(name, executed=True, timed_out=True)
        if scenario == "executed_false":
            return _make_ok_reply(name, executed=False)
        return _make_ok_reply(name, executed=True)

    def _eval(model: BaseModel, raw: dict[str, Any]) -> WriteSettlementVerdict:
        if scenario == "evaluator_raises":
            raise RuntimeError(f"eval boom {_SECRET_EXTRA}")
        return _standard_evaluator()(model, raw)

    async def _hook(_reply: McpToolCallOutcome[Any], _sent: bool) -> None:
        if scenario == "post_hook_raises":
            raise RuntimeError(f"hook boom {_SECRET_API_KEY}")

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    req = WriteDispatchRequest(
        tool_name="move_unit",
        arguments={"unit_id": 7},
        expected_model=_DummyWriteDTO,
        evaluator=_eval,
        command_id=f"cmd-p1-{scenario}",
        post_confirm_hook=_hook,
        extra_secrets=(_SECRET_EXTRA,),
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute(req)
    assert exc_info.value.fault.confirmation_sent is False
    assert len(calls) == 1
    assert state._visible is False
    assert kernel.is_isolated is True
    assert len(kernel.unresolved_writes) == 1
    assert kernel.unresolved_writes[0].confirmation_sent is False
    _assert_no_secrets_leaked(exc_info.value.to_dict())

    # 后续写操作零下行直接抛 UNRESOLVED_WRITE_ISOLATED(confirmation_sent=False)
    with pytest.raises(GameAdapterFaultError) as iso_exc:
        await kernel.execute(req)
    assert iso_exc.value.fault.code == "UNRESOLVED_WRITE_ISOLATED"
    assert iso_exc.value.fault.confirmation_sent is False
    assert iso_exc.value.fault.retryable is False
    assert len(calls) == 1

    # 隔离写通道不拉死只读对账
    async with state.operation():
        ro_reply = await state.call_tool("get_turn_overview", {})
    assert ro_reply.kind is McpOutcomeKind.OK
    assert len(calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    [
        "conn_error",
        "eof_error",
        "timeout_error",
        "corrupted_outcome",
        "repeated_confirm_challenge",
        "post_confirm_read_only",
        "post_confirm_business_rejected",
        "timed_out_true",
        "verdict_conflict",
        "post_confirm_hook_reread_failed",
    ],
)
async def test_layer2_write_confirm_second_phase_faults_and_double_token_redaction(
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """二发期及之后故障：confirmation_sent=True、retryable=False、call_count=2、双令牌全脱敏。"""
    caplog.set_level(logging.DEBUG)
    tok1 = "tok_first11223344aabb"
    tok2 = "tok_second55667788ccdd"

    async def _handler(idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        if idx == 1:
            return _make_confirm_reply(name, risk_category="DECLARE_WAR", token=tok1)
        assert idx == 2, "严禁出现第 3 次调用"
        if scenario == "conn_error":
            raise ConnectionError(f"lost after confirm {tok1} {_SECRET_BEARER}")
        if scenario == "eof_error":
            raise EOFError(f"eof after confirm {tok1}")
        if scenario == "timeout_error":
            raise TimeoutError(f"timeout after confirm {tok1}")
        if scenario == "corrupted_outcome":
            return "corrupted-reply"
        if scenario == "repeated_confirm_challenge":
            return _make_confirm_reply(name, risk_category="DECLARE_WAR", token=tok2)
        if scenario == "post_confirm_read_only":
            raw = {"executed": False, "blocked_by": "READ_ONLY_MODE", "tool_name": name, "error_reason": f"ro {tok1}"}
            return McpToolCallOutcome(
                kind=McpOutcomeKind.READ_ONLY_BLOCKED,
                tool_name=name,
                raw_payload=raw,
                read_only_blocked=ReadOnlyBlockedDTO.model_validate(raw),
            )
        if scenario == "post_confirm_business_rejected":
            raw = {"ok": False, "code": "INVALID_TARGET", "message": f"bad target {tok1}", "tool_name": name, "details": {}}
            return McpToolCallOutcome(
                kind=McpOutcomeKind.BUSINESS_REJECTED,
                tool_name=name,
                raw_payload=raw,
                tool_error=ToolErrorDTO.model_validate(raw),
            )
        if scenario == "timed_out_true":
            return _make_ok_reply(name, executed=True, timed_out=True)
        if scenario == "verdict_conflict":
            return _make_ok_reply(name, executed=True, error_reason=f"conflict {tok1}")
        return _make_ok_reply(name, executed=True)

    async def _hook(_reply: McpToolCallOutcome[Any], sent: bool) -> None:
        if scenario == "post_confirm_hook_reread_failed":
            assert sent is True
            raise RuntimeError(f"record_confirmed_upgrade 补读冲突 {tok1} {_SECRET_API_KEY}")

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    req = WriteDispatchRequest(
        tool_name="declare_war",
        arguments={"target_player_id": 2},
        expected_model=_DummyWriteDTO,
        evaluator=_standard_evaluator(),
        command_id=f"cmd-p2-{scenario}",
        post_confirm_hook=_hook,
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute(req)
    fault = exc_info.value.fault
    assert fault.confirmation_sent is True
    assert fault.retryable is False
    if scenario == "repeated_confirm_challenge":
        assert fault.code == "CONFIRMATION_REPEATED_CHALLENGE"
    assert len(calls) == 2
    assert state._visible is False
    assert kernel.is_isolated is True
    assert kernel.unresolved_writes[0].confirmation_sent is True

    _assert_no_secrets_leaked(exc_info.value.to_dict(), (tok1, tok2))
    _assert_no_secrets_leaked(str(exc_info.value), (tok1, tok2))
    _assert_no_secrets_leaked(kernel.unresolved_writes, (tok1, tok2))
    _assert_no_secrets_leaked(caplog.text, (tok1, tok2))

    # 后续写零下行直接抛 UNRESOLVED_WRITE_ISOLATED(confirmation_sent=True)
    with pytest.raises(GameAdapterFaultError) as iso_exc:
        await kernel.execute(req)
    assert iso_exc.value.fault.code == "UNRESOLVED_WRITE_ISOLATED"
    assert iso_exc.value.fault.confirmation_sent is True
    assert iso_exc.value.fault.retryable is False
    assert len(calls) == 2


# =============================================================================
# 4. 取消保留未决、并发防串令牌与操作归属守卫
# =============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_phase", ["FIRST_CALL", "CONFIRM_CALL"])
async def test_layer2_write_confirm_cancellation_records_unresolved_and_isolates(
    monkeypatch: pytest.MonkeyPatch,
    cancel_phase: str,
) -> None:
    """首发中或二发中被 cancel：原样抛 CancelledError、失效缓存、准确登记未决并阻断后续写。"""
    entered = asyncio.Event()
    tok = "tok_cancel11223344"

    async def _handler(idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> McpToolCallOutcome[Any]:
        if cancel_phase == "FIRST_CALL":
            entered.set()
            await asyncio.Future()
        if idx == 1:
            return _make_confirm_reply(name, risk_category="CITY_PURCHASE", token=tok)
        entered.set()
        await asyncio.Future()

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    req = WriteDispatchRequest(
        tool_name="purchase_city_asset",
        arguments={"city_id": 3},
        expected_model=_DummyWriteDTO,
        evaluator=_standard_evaluator(),
        command_id=f"cmd-cancel-{cancel_phase}",
    )

    task = asyncio.create_task(kernel.execute(req))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    expected_sent = cancel_phase == "CONFIRM_CALL"
    assert state._visible is False
    assert kernel.is_isolated is True
    assert len(kernel.unresolved_writes) == 1
    rec = kernel.unresolved_writes[0]
    assert rec.phase == cancel_phase
    assert rec.confirmation_sent is expected_sent
    assert rec.cancelled is True
    assert rec.reason_code == "CANCELLED"
    _assert_no_secrets_leaked(rec, (tok,))

    call_count_before = len(calls)
    with pytest.raises(GameAdapterFaultError) as iso_exc:
        await kernel.execute(req)
    assert iso_exc.value.fault.code == "UNRESOLVED_WRITE_ISOLATED"
    assert iso_exc.value.fault.confirmation_sent is expected_sent
    assert len(calls) == call_count_before


@pytest.mark.asyncio
async def test_layer2_write_confirm_concurrent_writes_never_mix_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """并发两笔高危写竞争 operation()：严格串行且各自核销各自令牌互不串扰。"""
    tok_a = "tok_alpha11112222aaaa"
    tok_b = "tok_beta33334444bbbb"

    async def _handler(_idx: int, name: str, args: dict[str, Any], opts: dict[str, Any]) -> McpToolCallOutcome[Any]:
        await asyncio.sleep(0.01)
        if not opts["confirmation_sent"]:
            tok = tok_a if args["tag"] == "A" else tok_b
            return _make_confirm_reply(name, risk_category="DIPLOMACY_HIGH_RISK", token=tok)
        expected_tok = tok_a if args["tag"] == "A" else tok_b
        assert args["confirm_token"] == expected_tok
        return _make_ok_reply(name, note=f"ok-{args['tag']}")

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    req_a = WriteDispatchRequest("propose_trade", {"tag": "A"}, _DummyWriteDTO, _standard_evaluator(), command_id="cmd-a")
    req_b = WriteDispatchRequest("propose_trade", {"tag": "B"}, _DummyWriteDTO, _standard_evaluator(), command_id="cmd-b")

    res_a, res_b = await asyncio.gather(kernel.execute(req_a), kernel.execute(req_b))
    assert res_a.status is WriteSettlementStatus.COMMITTED and res_a.call_count == 2
    assert res_b.status is WriteSettlementStatus.COMMITTED and res_b.call_count == 2
    assert len(calls) == 4
    # 严格成对串行：[A1, A2, B1, B2] 或 [B1, B2, A1, A2]
    assert calls[0]["arguments"]["tag"] == calls[1]["arguments"]["tag"]
    assert calls[2]["arguments"]["tag"] == calls[3]["arguments"]["tag"]
    assert calls[0]["arguments"]["tag"] != calls[2]["arguments"]["tag"]
    _assert_no_secrets_leaked(vars(kernel), (tok_a, tok_b))


@pytest.mark.asyncio
async def test_layer2_write_confirm_outside_operation_rejected_zero_downstream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """锁外直接调用 execute_in_operation() 零下行抛 OUTSIDE_OPERATION 故障。"""

    async def _never_called(*_args: Any) -> Any:
        raise AssertionError("锁外调用绝不允许触达底层 call_tool")

    state, calls, _ = _make_state(monkeypatch, _never_called)
    kernel = WriteConfirmationKernel(state)
    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute_in_operation(
            WriteDispatchRequest("move_unit", {"unit_id": 1}, _DummyWriteDTO, _standard_evaluator())
        )
    assert exc_info.value.fault.code == "OUTSIDE_OPERATION"
    assert exc_info.value.fault.confirmation_sent is False
    assert calls == []
    assert kernel.is_isolated is False


# =============================================================================
# 5. E5 allow_post_confirm_controlled_result 开关行为
# =============================================================================


@pytest.mark.asyncio
async def test_layer2_write_confirm_post_confirm_controlled_result_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """allow_post_confirm_controlled_result=True 允许二发受控未提交且不锁死；默认 False 严格隔离。"""
    step = {"attempt": 0}
    tok1 = "tok_endturn11112222"
    tok2 = "tok_endturn33334444"

    async def _handler(_idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]) -> McpToolCallOutcome[Any]:
        if not opts["confirmation_sent"]:
            step["attempt"] += 1
            return _make_confirm_reply(name, risk_category="END_TURN", token=tok1 if step["attempt"] == 1 else tok2)
        if step["attempt"] == 1:
            raw = {"status": "BLOCKED", "turn_seq": 10, "blockers": ["CHOOSE_PRODUCTION"]}
        else:
            raw = {"status": "ENDED", "turn_seq": 11, "blockers": []}
        return McpToolCallOutcome(
            kind=McpOutcomeKind.OK,
            tool_name=name,
            raw_payload=raw,
            model=_DummyEndTurnDTO.model_validate(raw),
        )

    def _end_turn_eval(model: BaseModel, _raw: dict[str, Any]) -> WriteSettlementVerdict:
        assert isinstance(model, _DummyEndTurnDTO)
        if model.status == "BLOCKED":
            return WriteSettlementVerdict(
                status=WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED,
                summary="回合尚有阻塞项未清理",
                error_code="BLOCKED_NOT_ENDED",
                error_message="存在待决阻塞项",
            )
        return WriteSettlementVerdict(
            status=WriteSettlementStatus.COMMITTED,
            summary="已成功结束回合",
            new_turn_seq=model.turn_seq,
        )

    # 场景 A：allow_post_confirm_controlled_result=True -> 不锁死，允许清障后再次提交
    state_a, calls_a, _ = _make_state(monkeypatch, _handler)
    kernel_a = WriteConfirmationKernel(state_a)
    req_a = WriteDispatchRequest(
        tool_name="end_turn",
        arguments={},
        expected_model=_DummyEndTurnDTO,
        evaluator=_end_turn_eval,
        command_id="cmd-end-1",
        allow_post_confirm_controlled_result=True,
    )
    res1 = await kernel_a.execute(req_a)
    assert res1.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res1.call_count == 2
    assert res1.confirmation_sent is True
    assert res1.confirm_token_auto_consumed is False
    assert res1.receipt is not None and res1.receipt.error_code == "BLOCKED_NOT_ENDED"
    assert state_a._visible is False
    assert kernel_a.is_isolated is False

    # 清障后重提成功
    res2 = await kernel_a.execute(req_a)
    assert res2.status is WriteSettlementStatus.COMMITTED
    assert res2.call_count == 2
    assert res2.confirm_token_auto_consumed is True
    assert len(calls_a) == 4

    # 场景 B：默认 False -> 二发受控拒绝严格抛故障并锁死未决
    step["attempt"] = 0
    state_b, calls_b, _ = _make_state(monkeypatch, _handler)
    kernel_b = WriteConfirmationKernel(state_b)
    req_b = WriteDispatchRequest(
        tool_name="end_turn",
        arguments={},
        expected_model=_DummyEndTurnDTO,
        evaluator=_end_turn_eval,
        command_id="cmd-end-strict",
    )
    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel_b.execute(req_b)
    assert exc_info.value.fault.confirmation_sent is True
    assert exc_info.value.fault.retryable is False
    assert len(calls_b) == 2
    assert kernel_b.is_isolated is True


@pytest.mark.asyncio
async def test_layer2_write_confirm_single_use_extra_secrets_iterator_and_hostile_class(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """一次性 extra_secrets 迭代器单次物化复用不漏脱敏，且恶意 __class__ 伪装无法绕过类型守卫。"""
    caplog.set_level(logging.DEBUG)
    one_shot_secret = "ephemeral-secret-iter-7755"
    tok = "tok_iter99887766aabb"

    class _HostileRequest:
        @property
        def __class__(self) -> type[Any]:  # type: ignore[override]
            return WriteDispatchRequest

    class _HostileState:
        @property
        def __class__(self) -> type[Any]:  # type: ignore[override]
            return AdapterState

    class _HostileDict:
        @property
        def __class__(self) -> type[Any]:  # type: ignore[override]
            return dict

    with pytest.raises(TypeError):
        WriteConfirmationKernel(_HostileState())  # type: ignore[arg-type]

    async def _handler(idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        if idx == 1:
            return _make_confirm_reply(name, risk_category="DECLARE_WAR", token=tok)
        raise RuntimeError(f"confirm failed with {one_shot_secret} and {tok}")

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)

    with pytest.raises(ValueError):
        await kernel.execute(_HostileRequest())  # type: ignore[arg-type]

    local_res = await kernel.execute(
        WriteDispatchRequest(
            tool_name="declare_war",
            arguments=_HostileDict(),  # type: ignore[arg-type]
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-hostile-dict",
        )
    )
    assert local_res.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert local_res.call_count == 0
    assert local_res.receipt is not None
    assert local_res.receipt.error_code == "INVALID_WRITE_ARGUMENTS"
    assert calls == []

    # 一次性生成器传入 extra_secrets：日志、异常、未决台账全链路脱敏
    req = WriteDispatchRequest(
        tool_name="declare_war",
        arguments={"target_player_id": 3},
        expected_model=_DummyWriteDTO,
        evaluator=_standard_evaluator(),
        command_id="cmd-iter-secret",
        extra_secrets=(s for s in (one_shot_secret,)),
    )
    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute(req)
    assert exc_info.value.fault.confirmation_sent is True
    assert exc_info.value.fault.retryable is False
    assert len(calls) == 2
    _assert_no_secrets_leaked(exc_info.value.to_dict(), (one_shot_secret, tok))
    _assert_no_secrets_leaked(str(exc_info.value), (one_shot_secret, tok))
    _assert_no_secrets_leaked(kernel.unresolved_writes, (one_shot_secret, tok))
    _assert_no_secrets_leaked(caplog.text, (one_shot_secret, tok))


# =============================================================================
# 6. 第 1 轮独立验收 REJECT 阻塞项定向回归测试
# =============================================================================


@pytest.mark.asyncio
async def test_layer2_write_confirm_confirm_error_severs_exception_chain_and_traceback(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """阻塞 1 回归：二发抛含令牌 RuntimeError 时彻底切断异常链，traceback/message/details/caplog 零残留。"""
    caplog.set_level(logging.DEBUG)
    tok = "tok_chainleak11223344aa"

    async def _handler(idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        if idx == 1:
            return _make_confirm_reply(name, risk_category="DECLARE_WAR", token=tok)
        raise RuntimeError(f"confirm crash token={tok} bearer={_SECRET_BEARER}")

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute(
            WriteDispatchRequest(
                tool_name="declare_war",
                arguments={"target_player_id": 2},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-chain-1",
            )
        )

    err = exc_info.value
    assert len(calls) == 2
    assert err.__cause__ is None
    assert err.__context__ is None
    formatted_tb = "".join(traceback.format_exception(type(err), err, err.__traceback__))
    _assert_no_secrets_leaked(formatted_tb, (tok,))
    _assert_no_secrets_leaked(err.fault.message, (tok,))
    _assert_no_secrets_leaked(err.fault.details, (tok,))
    _assert_no_secrets_leaked(caplog.text, (tok,))


@pytest.mark.asyncio
async def test_layer2_write_confirm_command_id_matching_token_omitted_from_unresolved_and_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """阻塞 2 回归：command_id 与 confirm_token 冲突时未决台账省略 command_id，隔离故障与 traceback 零明文。"""
    tok = "cmd-tok-collision-alpha9988"

    async def _handler(idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        if idx == 1:
            return _make_confirm_reply(name, risk_category="CITY_PURCHASE", token=tok)
        return _make_ok_reply(name, note="purchased")

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    req = WriteDispatchRequest(
        tool_name="purchase_city_asset",
        arguments={"city_id": 5},
        expected_model=_DummyWriteDTO,
        evaluator=_standard_evaluator(),
        command_id=tok,
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute(req)
    first_err = exc_info.value
    assert len(calls) == 2
    assert first_err.fault.code == "WRITE_RECEIPT_BUILD_FAILED"
    assert first_err.fault.confirmation_sent is True
    assert first_err.__cause__ is None
    assert first_err.__context__ is None
    assert kernel.is_isolated is True
    assert len(kernel.unresolved_writes) == 1
    rec = kernel.unresolved_writes[0]
    assert rec.command_id is None
    assert rec.tool_name == "purchase_city_asset"
    assert rec.confirmation_sent is True
    assert rec.phase == "POST_PROCESS"
    assert rec.reason_code == "WRITE_RECEIPT_BUILD_FAILED"
    assert rec.cancelled is False
    _assert_no_secrets_leaked(rec, (tok,))
    _assert_no_secrets_leaked(first_err.to_dict(), (tok,))
    _assert_no_secrets_leaked("".join(traceback.format_exception(type(first_err), first_err, first_err.__traceback__)), (tok,))

    with pytest.raises(GameAdapterFaultError) as iso_exc:
        await kernel.execute(
            WriteDispatchRequest(
                tool_name="purchase_city_asset",
                arguments={"city_id": 5},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-next-safe",
            )
        )
    iso_err = iso_exc.value
    assert iso_err.fault.code == "UNRESOLVED_WRITE_ISOLATED"
    assert iso_err.fault.confirmation_sent is True
    assert "latest_command_id" not in iso_err.fault.details
    assert iso_err.__cause__ is None
    assert iso_err.__context__ is None
    _assert_no_secrets_leaked(iso_err.to_dict(), (tok,))
    _assert_no_secrets_leaked("".join(traceback.format_exception(type(iso_err), iso_err, iso_err.__traceback__)), (tok,))


@pytest.mark.asyncio
async def test_layer2_write_confirm_mismatched_read_only_and_contradictory_framework_precheck(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """阻塞 3 回归：只读工具名错位与矛盾框架前拒转首发未决故障；合法框架前拒正常零副作用前拒。"""
    # 子场景 3a：READ_ONLY_BLOCKED 外层工具名一致但 DTO/raw_payload 指向另一工具
    async def _ro_mismatch_handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        raw = {
            "executed": False,
            "blocked_by": "READ_ONLY_MODE",
            "tool_name": "other_write_tool",
            "error_reason": "只读拦截其他工具",
        }
        return McpToolCallOutcome(
            kind=McpOutcomeKind.READ_ONLY_BLOCKED,
            tool_name=name,
            raw_payload=raw,
            read_only_blocked=ReadOnlyBlockedDTO.model_validate(raw),
        )

    state_ro, calls_ro, _ = _make_state(monkeypatch, _ro_mismatch_handler)
    kernel_ro = WriteConfirmationKernel(state_ro)
    with pytest.raises(GameAdapterFaultError) as ro_exc:
        await kernel_ro.execute(
            WriteDispatchRequest(
                tool_name="purchase_city_asset",
                arguments={"city_id": 1},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-ro-mismatch",
            )
        )
    assert ro_exc.value.fault.confirmation_sent is False
    assert ro_exc.value.fault.code == "WRITE_READ_ONLY_PAYLOAD_INVALID"
    assert len(calls_ro) == 1
    assert state_ro._visible is False
    assert kernel_ro.is_isolated is True

    # 子场景 3b-负例：BUSINESS_REJECTED(code=INVALID_PARAMS, framework_precheck=True, raw_payload={"ok": True})
    async def _fw_contradict_handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        return McpToolCallOutcome(
            kind=McpOutcomeKind.BUSINESS_REJECTED,
            tool_name=name,
            raw_payload={"ok": True},
            tool_error=ToolErrorDTO(
                code="INVALID_PARAMS",
                message="1 validation error for MoveUnitArguments\nx\n  Input should be a valid integer",
                tool_name=name,
                details={"framework_precheck": True},
            ),
        )

    state_fw_bad, calls_fw_bad, _ = _make_state(monkeypatch, _fw_contradict_handler)
    kernel_fw_bad = WriteConfirmationKernel(state_fw_bad)
    with pytest.raises(GameAdapterFaultError) as fw_exc:
        await kernel_fw_bad.execute(
            WriteDispatchRequest(
                tool_name="move_unit",
                arguments={"unit_id": 1},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-fw-bad",
            )
        )
    assert fw_exc.value.fault.confirmation_sent is False
    assert fw_exc.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
    assert len(calls_fw_bad) == 1
    assert state_fw_bad._visible is False
    assert kernel_fw_bad.is_isolated is True

    # 子场景 3b-正例：合法 framework_precheck=True（纯文本框架校验错误）正常零副作用前拒
    async def _fw_valid_handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        msg = "1 validation error for MoveUnitArguments\nx\n  Input should be a valid integer"
        return McpToolCallOutcome(
            kind=McpOutcomeKind.BUSINESS_REJECTED,
            tool_name=name,
            raw_payload=msg,
            tool_error=ToolErrorDTO(
                code="INVALID_PARAMS",
                message=msg,
                tool_name=name,
                details={"framework_precheck": True},
            ),
        )

    state_fw_ok, calls_fw_ok, orig_turn = _make_state(monkeypatch, _fw_valid_handler)
    kernel_fw_ok = WriteConfirmationKernel(state_fw_ok)
    res_ok = await kernel_fw_ok.execute(
        WriteDispatchRequest(
            tool_name="move_unit",
            arguments={"unit_id": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-fw-ok",
        )
    )
    assert res_ok.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_ok.confirmation_sent is False
    assert res_ok.call_count == 1
    assert res_ok.receipt is not None and res_ok.receipt.error_code == "INVALID_PARAMS"
    assert len(calls_fw_ok) == 1
    assert state_fw_ok._visible is True and state_fw_ok._turn is orig_turn
    assert kernel_fw_ok.is_isolated is False


@pytest.mark.asyncio
async def test_layer2_write_confirm_first_phase_fault_never_elevates_confirmation_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """阻塞 4 回归：首发桩抛 confirmation_sent=True 的 GameAdapterFaultError，内核强制压回 False。"""

    async def _handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        raise build_adapter_fault_error(
            code="RPC_TIMEOUT",
            message=f"underlying timeout {_SECRET_BEARER}",
            tool_name=name,
            confirmation_sent=True,
            details={"src": "downstream"},
        )

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute(
            WriteDispatchRequest(
                tool_name="move_unit",
                arguments={"unit_id": 7},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-p1-no-elevate",
            )
        )

    err = exc_info.value
    assert len(calls) == 1
    assert err.fault.code == "RPC_TIMEOUT"
    assert err.fault.confirmation_sent is False
    assert err.fault.retryable is False
    assert err.__cause__ is None
    assert err.__context__ is None
    assert kernel.is_isolated is True
    assert len(kernel.unresolved_writes) == 1
    assert kernel.unresolved_writes[0].confirmation_sent is False
    _assert_no_secrets_leaked(err.to_dict())


@pytest.mark.asyncio
async def test_layer2_write_confirm_once_iterable_extra_secrets_called_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """阻塞 5 回归：自定义 _OnceIterable（二次 __iter__ 即抛错）传入 extra_secrets 正常执行并脱敏。"""
    once_secret = "once-iterable-secret-6633"

    class _OnceIterable:
        def __init__(self, items: tuple[str, ...]) -> None:
            self._it = iter(items)
            self._iter_called = 0

        def __iter__(self) -> _OnceIterable:
            self._iter_called += 1
            if self._iter_called > 1:
                raise RuntimeError("double iter")
            return self

        def __next__(self) -> str:
            return next(self._it)

    async def _handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        return _make_ok_reply(name, note=f"echo {once_secret}")

    once_iter = _OnceIterable((once_secret,))
    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    res = await kernel.execute(
        WriteDispatchRequest(
            tool_name="move_unit",
            arguments={"unit_id": 8},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-once-iter",
            extra_secrets=once_iter,
        )
    )

    assert once_iter._iter_called == 1
    assert len(calls) == 1
    assert res.status is WriteSettlementStatus.COMMITTED
    assert res.receipt is not None
    _assert_no_secrets_leaked(res.receipt.model_dump(mode="json"), (once_secret,))


# =============================================================================
# 7. 第 2 轮独立验收 REJECT 阻塞项定向回归测试
# =============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("fault_phase", ["FIRST_CALL", "CONFIRM_CALL"])
async def test_layer2_write_confirm_active_except_block_detaches_context_and_traceback(
    monkeypatch: pytest.MonkeyPatch,
    fault_phase: str,
) -> None:
    """第 2 轮阻塞 1：外层处于活跃 except RuntimeError(token) 时，首发与二发故障及后续隔离均彻底清空 __context__。"""
    tok = "tok_outer_ctx_99887766aa"

    async def _handler(idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        if fault_phase == "FIRST_CALL":
            raise ConnectionError(f"first conn err {tok}")
        if idx == 1:
            return _make_confirm_reply(name, risk_category="DECLARE_WAR", token=tok)
        raise ConnectionError(f"confirm conn err {tok}")

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    req = WriteDispatchRequest(
        tool_name="declare_war",
        arguments={"target_player_id": 4},
        expected_model=_DummyWriteDTO,
        evaluator=_standard_evaluator(),
        command_id=f"cmd-ctx-{fault_phase}",
        extra_secrets=(tok,),
    )

    caught: GameAdapterFaultError | None = None
    try:
        try:
            raise RuntimeError(f"outer active exception {tok}")
        except RuntimeError:
            await kernel.execute(req)
    except GameAdapterFaultError as err:
        caught = err

    assert caught is not None
    expected_sent = fault_phase == "CONFIRM_CALL"
    assert caught.fault.confirmation_sent is expected_sent
    assert caught.__cause__ is None
    assert caught.__context__ is None
    formatted_tb = "".join(traceback.format_exception(type(caught), caught, caught.__traceback__))
    _assert_no_secrets_leaked(formatted_tb, (tok,))
    _assert_no_secrets_leaked(caught.to_dict(), (tok,))
    assert len(calls) == (2 if expected_sent else 1)
    assert kernel.is_isolated is True

    # 隔离态在活跃 except 块中再次调用同样必须彻底断链
    iso_caught: GameAdapterFaultError | None = None
    try:
        try:
            raise RuntimeError(f"outer isolated context {tok}")
        except RuntimeError:
            await kernel.execute(req)
    except GameAdapterFaultError as err:
        iso_caught = err

    assert iso_caught is not None
    assert iso_caught.fault.code == "UNRESOLVED_WRITE_ISOLATED"
    assert iso_caught.__cause__ is None
    assert iso_caught.__context__ is None
    iso_tb = "".join(traceback.format_exception(type(iso_caught), iso_caught, iso_caught.__traceback__))
    _assert_no_secrets_leaked(iso_tb, (tok,))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cancel_point", "expected_phase", "expected_sent"),
    [
        ("first_call", "FIRST_CALL", False),
        ("confirm_call", "CONFIRM_CALL", True),
        ("post_hook_after_first", "POST_PROCESS", False),
        ("post_hook_after_confirm", "POST_PROCESS", True),
    ],
)
async def test_layer2_write_confirm_cancelled_error_redacts_token_and_detaches_context(
    monkeypatch: pytest.MonkeyPatch,
    cancel_point: str,
    expected_phase: str,
    expected_sent: bool,
) -> None:
    """第 2 轮阻塞 2：首发、二发、后处理钩子抛 CancelledError(token) 且外层在 except 块内，脱敏断链且零泄漏。"""
    tok = "tok_cancel_secret_445566"
    outer_tok = "tok_outer_cancel_778899"

    async def _handler(idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        if cancel_point == "first_call":
            raise asyncio.CancelledError(f"cancelled in first {tok} {_SECRET_BEARER}")
        if cancel_point == "confirm_call":
            if idx == 1:
                return _make_confirm_reply(name, risk_category="CITY_PURCHASE", token=tok)
            raise asyncio.CancelledError(f"cancelled in confirm {tok} {_SECRET_API_KEY}")
        if cancel_point == "post_hook_after_first":
            return _make_ok_reply(name, note="first-ok")
        if idx == 1:
            return _make_confirm_reply(name, risk_category="CITY_PURCHASE", token=tok)
        return _make_ok_reply(name, note="confirm-ok")

    async def _hook(_reply: McpToolCallOutcome[Any], _sent: bool) -> None:
        if cancel_point in ("post_hook_after_first", "post_hook_after_confirm"):
            raise asyncio.CancelledError(f"cancelled in hook {tok} {_SECRET_EXTRA}")

    state, _calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    req = WriteDispatchRequest(
        tool_name="purchase_city_asset",
        arguments={"city_id": 6},
        expected_model=_DummyWriteDTO,
        evaluator=_standard_evaluator(),
        command_id=f"cmd-cancel-redact-{cancel_point}",
        post_confirm_hook=_hook,
        extra_secrets=(tok, outer_tok, _SECRET_EXTRA),
    )

    caught_cancel: asyncio.CancelledError | None = None
    try:
        try:
            raise RuntimeError(f"outer active error {outer_tok}")
        except RuntimeError:
            await kernel.execute(req)
    except asyncio.CancelledError as err:
        caught_cancel = err

    assert caught_cancel is not None
    assert type(caught_cancel) is asyncio.CancelledError
    assert caught_cancel.__cause__ is None
    assert caught_cancel.__context__ is None
    assert state._visible is False
    assert kernel.is_isolated is True
    assert len(kernel.unresolved_writes) == 1
    rec = kernel.unresolved_writes[0]
    assert rec.phase == expected_phase
    assert rec.confirmation_sent is expected_sent
    assert rec.cancelled is True
    assert rec.reason_code == "CANCELLED"

    cancel_tb = "".join(traceback.format_exception(type(caught_cancel), caught_cancel, caught_cancel.__traceback__))
    _assert_no_secrets_leaked(str(caught_cancel), (tok, outer_tok))
    _assert_no_secrets_leaked(cancel_tb, (tok, outer_tok))
    _assert_no_secrets_leaked(rec, (tok, outer_tok))


@pytest.mark.asyncio
async def test_layer2_write_confirm_read_only_tool_error_reason_mismatch_isolates_and_valid_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 2 轮阻塞 3：READ_ONLY_BLOCKED 下 ToolErrorDTO.message 与 error_reason 矛盾必须隔离，匹配正例通过。"""
    # 反例：error_reason='different-denial' 与 ToolErrorDTO.message='raw-denial' 矛盾
    async def _mismatch_handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        raw_err = {
            "ok": False,
            "code": "READ_ONLY_MODE",
            "message": "raw-denial",
            "tool_name": name,
            "details": {},
        }
        return McpToolCallOutcome(
            kind=McpOutcomeKind.READ_ONLY_BLOCKED,
            tool_name=name,
            raw_payload=raw_err,
            read_only_blocked=ReadOnlyBlockedDTO(
                tool_name=name,
                error_reason="different-denial",
            ),
        )

    state_bad, calls_bad, _ = _make_state(monkeypatch, _mismatch_handler)
    kernel_bad = WriteConfirmationKernel(state_bad)
    with pytest.raises(GameAdapterFaultError) as bad_exc:
        await kernel_bad.execute(
            WriteDispatchRequest(
                tool_name="purchase_city_asset",
                arguments={"city_id": 1},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-ro-reason-mismatch",
            )
        )
    assert bad_exc.value.fault.confirmation_sent is False
    assert bad_exc.value.fault.code == "WRITE_READ_ONLY_PAYLOAD_INVALID"
    assert len(calls_bad) == 1
    assert state_bad._visible is False
    assert kernel_bad.is_isolated is True
    assert kernel_bad.unresolved_writes[0].phase == "FIRST_CALL"
    assert kernel_bad.unresolved_writes[0].confirmation_sent is False

    # 正例 1：合法匹配的 ToolErrorDTO -> ReadOnlyBlockedDTO
    async def _valid_handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        raw_err = {
            "ok": False,
            "code": "READ_ONLY_MODE",
            "message": "raw-denial",
            "tool_name": name,
            "details": {},
        }
        return McpToolCallOutcome(
            kind=McpOutcomeKind.READ_ONLY_BLOCKED,
            tool_name=name,
            raw_payload=raw_err,
            read_only_blocked=ReadOnlyBlockedDTO(
                tool_name=name,
                error_reason="raw-denial",
            ),
        )

    state_ok, calls_ok, orig_turn = _make_state(monkeypatch, _valid_handler)
    kernel_ok = WriteConfirmationKernel(state_ok)
    res_ok = await kernel_ok.execute(
        WriteDispatchRequest(
            tool_name="purchase_city_asset",
            arguments={"city_id": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-ro-reason-ok",
        )
    )
    assert res_ok.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_ok.confirmation_sent is False
    assert res_ok.call_count == 1
    assert res_ok.receipt is not None and res_ok.receipt.error_code == "READ_ONLY_MODE"
    assert len(calls_ok) == 1
    assert state_ok._visible is True and state_ok._turn is orig_turn
    assert kernel_ok.is_isolated is False

    # 正例 2：空消息回退默认文案匹配（与 protocol.py:574 一致）
    async def _empty_msg_handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        raw_err = {
            "ok": False,
            "code": "READ_ONLY_MODE",
            "message": "   ",
            "tool_name": name,
            "details": {},
        }
        return McpToolCallOutcome(
            kind=McpOutcomeKind.READ_ONLY_BLOCKED,
            tool_name=name,
            raw_payload=raw_err,
            read_only_blocked=ReadOnlyBlockedDTO(
                tool_name=name,
                error_reason="只读模式禁止该写操作",
            ),
        )

    state_fb, calls_fb, orig_turn_fb = _make_state(monkeypatch, _empty_msg_handler)
    kernel_fb = WriteConfirmationKernel(state_fb)
    res_fb = await kernel_fb.execute(
        WriteDispatchRequest(
            tool_name="purchase_city_asset",
            arguments={"city_id": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-ro-reason-fallback",
        )
    )
    assert res_fb.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert len(calls_fb) == 1
    assert state_fb._visible is True and state_fb._turn is orig_turn_fb
    assert kernel_fb.is_isolated is False


@pytest.mark.asyncio
async def test_layer2_write_confirm_framework_precheck_priority_and_structured_error_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 2 轮阻塞 4：framework_precheck=True 严守协议优先级并拦截伪装标准错误载荷，合法正例正常前拒。"""
    # 反例 A：同时含 Unknown tool: 与 validation error for MoveArguments，DTO 却声明 INVALID_PARAMS
    async def _priority_conflict_handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        ambiguous_text = "Unknown tool: move_unit; 1 validation error for MoveArguments\nx\n  invalid"
        return McpToolCallOutcome(
            kind=McpOutcomeKind.BUSINESS_REJECTED,
            tool_name=name,
            raw_payload=ambiguous_text,
            tool_error=ToolErrorDTO(
                code="INVALID_PARAMS",
                message=ambiguous_text,
                tool_name=name,
                details={"framework_precheck": True},
            ),
        )

    state_a, calls_a, _ = _make_state(monkeypatch, _priority_conflict_handler)
    kernel_a = WriteConfirmationKernel(state_a)
    with pytest.raises(GameAdapterFaultError) as exc_a:
        await kernel_a.execute(
            WriteDispatchRequest(
                tool_name="move_unit",
                arguments={"unit_id": 1},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-fw-priority-conflict",
            )
        )
    assert exc_a.value.fault.confirmation_sent is False
    assert exc_a.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
    assert len(calls_a) == 1
    assert state_a._visible is False
    assert kernel_a.is_isolated is True
    assert kernel_a.unresolved_writes[0].phase == "FIRST_CALL"

    # 反例 B：标准 ToolErrorDTO 字典伪装 framework_precheck=True 且 code=UNKNOWN_TOOL
    async def _disguised_std_err_handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        raw_std_err = {
            "ok": False,
            "code": "LUA_RPC_ERROR",
            "tool_name": "other",
            "message": "Unknown tool: x",
            "details": {},
        }
        return McpToolCallOutcome(
            kind=McpOutcomeKind.BUSINESS_REJECTED,
            tool_name=name,
            raw_payload=raw_std_err,
            tool_error=ToolErrorDTO(
                code="UNKNOWN_TOOL",
                message="Unknown tool: x",
                tool_name=name,
                details={"framework_precheck": True},
            ),
        )

    state_b, calls_b, _ = _make_state(monkeypatch, _disguised_std_err_handler)
    kernel_b = WriteConfirmationKernel(state_b)
    with pytest.raises(GameAdapterFaultError) as exc_b:
        await kernel_b.execute(
            WriteDispatchRequest(
                tool_name="move_unit",
                arguments={"unit_id": 1},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-fw-disguised-std",
            )
        )
    assert exc_b.value.fault.confirmation_sent is False
    assert exc_b.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
    assert len(calls_b) == 1
    assert state_b._visible is False
    assert kernel_b.is_isolated is True
    assert kernel_b.unresolved_writes[0].phase == "FIRST_CALL"

    # 正例 A：合法 UNKNOWN_TOOL 框架前拒
    async def _valid_unknown_handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        text = f"Unknown tool: {name}"
        return McpToolCallOutcome(
            kind=McpOutcomeKind.BUSINESS_REJECTED,
            tool_name=name,
            raw_payload=text,
            tool_error=ToolErrorDTO(
                code="UNKNOWN_TOOL",
                message=text,
                tool_name=name,
                details={"framework_precheck": True},
            ),
        )

    state_ok_u, calls_ok_u, turn_u = _make_state(monkeypatch, _valid_unknown_handler)
    kernel_ok_u = WriteConfirmationKernel(state_ok_u)
    res_u = await kernel_ok_u.execute(
        WriteDispatchRequest(
            tool_name="phantom_write_tool",
            arguments={"x": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-fw-valid-unknown",
        )
    )
    assert res_u.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_u.confirmation_sent is False
    assert res_u.call_count == 1
    assert res_u.receipt is not None and res_u.receipt.error_code == "UNKNOWN_TOOL"
    assert len(calls_ok_u) == 1
    assert state_ok_u._visible is True and state_ok_u._turn is turn_u
    assert kernel_ok_u.is_isolated is False

    # 正例 B：合法 INVALID_PARAMS 框架前拒
    async def _valid_invalid_handler(_idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        text = "1 validation error for MoveArguments\nx\n  Input should be a valid integer"
        return McpToolCallOutcome(
            kind=McpOutcomeKind.BUSINESS_REJECTED,
            tool_name=name,
            raw_payload=text,
            tool_error=ToolErrorDTO(
                code="INVALID_PARAMS",
                message=text,
                tool_name=name,
                details={"framework_precheck": True},
            ),
        )

    state_ok_p, calls_ok_p, turn_p = _make_state(monkeypatch, _valid_invalid_handler)
    kernel_ok_p = WriteConfirmationKernel(state_ok_p)
    res_p = await kernel_ok_p.execute(
        WriteDispatchRequest(
            tool_name="move_unit",
            arguments={"x": "bad"},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-fw-valid-params",
        )
    )
    assert res_p.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_p.confirmation_sent is False
    assert res_p.call_count == 1
    assert res_p.receipt is not None and res_p.receipt.error_code == "INVALID_PARAMS"
    assert len(calls_ok_p) == 1
    assert state_ok_p._visible is True and state_ok_p._turn is turn_p
    assert kernel_ok_p.is_isolated is False


# =============================================================================
# 7. 第 3 轮回归：真实 protocol.py 解包端到端对齐（READ_ONLY_MODE 与框架诊断字典）
# =============================================================================


@pytest.mark.asyncio
async def test_layer2_write_confirm_real_protocol_read_only_token_message_and_padded_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 3 轮阻塞 1：真实 protocol.py 解包含令牌片段与首尾空格 code 的 READ_ONLY_MODE 均正常前拒且输出全脱敏。"""
    # 场景 1：message 含 confirm_token=synthetic-review-token，protocol.py 保留原文，内核放行且对外脱敏
    async def _token_msg_handler(_idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]) -> Any:
        raw_result = SimpleNamespace(
            is_error=True,
            content=[],
            structured_content={
                "ok": False,
                "code": "READ_ONLY_MODE",
                "message": "confirm_token=synthetic-review-token",
                "tool_name": name,
                "details": {},
            },
        )
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )

    state_tok, calls_tok, orig_turn_tok = _make_state(monkeypatch, _token_msg_handler)
    kernel_tok = WriteConfirmationKernel(state_tok)
    res_tok = await kernel_tok.execute(
        WriteDispatchRequest(
            tool_name="purchase_city_asset",
            arguments={"city_id": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-ro-real-proto-token",
            extra_secrets=(_SECRET_EXTRA,),
        )
    )
    assert res_tok.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_tok.confirmation_sent is False
    assert res_tok.call_count == 1
    assert len(calls_tok) == 1
    assert state_tok._visible is True and state_tok._turn is orig_turn_tok
    assert kernel_tok.is_isolated is False
    assert res_tok.verdict.error_code == "READ_ONLY_MODE"
    assert res_tok.verdict.error_message is not None
    assert "synthetic-review-token" not in res_tok.verdict.error_message
    assert res_tok.receipt is not None
    assert res_tok.receipt.error_code == "READ_ONLY_MODE"
    assert res_tok.receipt.error_message is not None
    assert "synthetic-review-token" not in res_tok.receipt.error_message
    _assert_no_secrets_leaked(res_tok.receipt.model_dump(mode="json"), ("synthetic-review-token",))

    # 场景 2：code 带首尾空格 " READ_ONLY_MODE "，真实 protocol.py 规范化后送入内核应正常前拒且不隔离
    async def _padded_code_handler(_idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]) -> Any:
        raw_result = SimpleNamespace(
            is_error=True,
            content=[],
            structured_content={
                "ok": False,
                "code": " READ_ONLY_MODE ",
                "message": "read only",
                "tool_name": name,
                "details": {},
            },
        )
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )

    state_pad, calls_pad, orig_turn_pad = _make_state(monkeypatch, _padded_code_handler)
    kernel_pad = WriteConfirmationKernel(state_pad)
    res_pad = await kernel_pad.execute(
        WriteDispatchRequest(
            tool_name="purchase_city_asset",
            arguments={"city_id": 2},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-ro-real-proto-padded",
        )
    )
    assert res_pad.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_pad.confirmation_sent is False
    assert res_pad.call_count == 1
    assert len(calls_pad) == 1
    assert state_pad._visible is True and state_pad._turn is orig_turn_pad
    assert kernel_pad.is_isolated is False
    assert res_pad.receipt is not None
    assert res_pad.receipt.error_code == "READ_ONLY_MODE"
    assert res_pad.receipt.error_message == "read only"


@pytest.mark.asyncio
async def test_layer2_write_confirm_real_protocol_framework_diagnostic_dict_and_disguise_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 3 轮阻塞 2：真实 protocol.py 解包单 code 键诊断字典正常前拒，同时标准 ToolErrorDTO 伪装与矛盾成功位仍被隔离。"""
    # 场景 3：真实 protocol.py 解包非标准诊断字典 structured_content={"code": "diagnostic", "reason": "Unknown tool: sample"}
    async def _diag_dict_handler(_idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]) -> Any:
        raw_result = SimpleNamespace(
            is_error=True,
            content=[],
            structured_content={"code": "diagnostic", "reason": "Unknown tool: sample"},
        )
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )

    state_diag, calls_diag, orig_turn_diag = _make_state(monkeypatch, _diag_dict_handler)
    kernel_diag = WriteConfirmationKernel(state_diag)
    res_diag = await kernel_diag.execute(
        WriteDispatchRequest(
            tool_name="sample_write_tool",
            arguments={"x": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-fw-real-proto-diag-dict",
        )
    )
    assert res_diag.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_diag.confirmation_sent is False
    assert res_diag.call_count == 1
    assert len(calls_diag) == 1
    assert state_diag._visible is True and state_diag._turn is orig_turn_diag
    assert kernel_diag.is_isolated is False
    assert res_diag.outcome is not None
    assert res_diag.outcome.tool_error is not None
    assert res_diag.outcome.tool_error.details.get("framework_precheck") is True
    assert res_diag.receipt is not None and res_diag.receipt.error_code == "UNKNOWN_TOOL"

    # 守卫核验：含明确矛盾成功标志（ok=True / executed=True / requires_confirmation=True）的伪框架字典必须拒绝并隔离
    for idx, bad_payload in enumerate(
        (
            {"ok": True, "reason": "Unknown tool: sample"},
            {"executed": True, "reason": "Unknown tool: sample"},
            {"requires_confirmation": True, "reason": "Unknown tool: sample"},
            {"blocked_by": "READ_ONLY_MODE", "reason": "Unknown tool: sample"},
        )
    ):
        async def _bad_flag_handler(
            _call_idx: int,
            name: str,
            _args: dict[str, Any],
            _opts: dict[str, Any],
            payload: dict[str, Any] = bad_payload,
        ) -> Any:
            return McpToolCallOutcome(
                kind=McpOutcomeKind.BUSINESS_REJECTED,
                tool_name=name,
                raw_payload=payload,
                tool_error=ToolErrorDTO(
                    code="UNKNOWN_TOOL",
                    message="Unknown tool: sample",
                    tool_name=name,
                    details={"framework_precheck": True},
                ),
            )

        state_bad, calls_bad, _ = _make_state(monkeypatch, _bad_flag_handler)
        kernel_bad = WriteConfirmationKernel(state_bad)
        with pytest.raises(GameAdapterFaultError) as exc_bad:
            await kernel_bad.execute(
                WriteDispatchRequest(
                    tool_name="sample_write_tool",
                    arguments={"x": 1},
                    expected_model=_DummyWriteDTO,
                    evaluator=_standard_evaluator(),
                    command_id=f"cmd-fw-bad-flag-{idx}",
                )
            )
        assert exc_bad.value.fault.confirmation_sent is False
        assert exc_bad.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
        assert len(calls_bad) == 1
        assert state_bad._visible is False
        assert kernel_bad.is_isolated is True
        assert kernel_bad.unresolved_writes[0].phase == "FIRST_CALL"


# =============================================================================
# 8. 第 4 轮独立验收 REJECT 阻塞项定向回归测试
# =============================================================================


@pytest.mark.asyncio
async def test_layer2_write_confirm_real_protocol_dual_payload_framework_precheck_and_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 4 轮阻塞 1：真实 protocol.py 双载荷框架前拒放行合法 UNKNOWN_TOOL，同时拦截优先级冲突与伪装载荷。"""
    # 正例：is_error=True + structured_content 非标准诊断字典 + 文本块 "Unknown tool: sample"
    async def _dual_payload_valid_handler(
        _idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]
    ) -> Any:
        raw_result = SimpleNamespace(
            is_error=True,
            content=[SimpleNamespace(type="text", text="Unknown tool: sample")],
            structured_content={"code": "diagnostic", "reason": "see text"},
        )
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )

    state_ok, calls_ok, orig_turn_ok = _make_state(monkeypatch, _dual_payload_valid_handler)
    kernel_ok = WriteConfirmationKernel(state_ok)
    res_ok = await kernel_ok.execute(
        WriteDispatchRequest(
            tool_name="sample_write_tool",
            arguments={"x": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-fw-dual-valid",
        )
    )
    assert res_ok.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_ok.confirmation_sent is False
    assert res_ok.call_count == 1
    assert len(calls_ok) == 1
    assert state_ok._visible is True and state_ok._turn is orig_turn_ok
    assert kernel_ok.is_isolated is False
    assert res_ok.verdict.error_code == "UNKNOWN_TOOL"
    assert res_ok.receipt is not None and res_ok.receipt.error_code == "UNKNOWN_TOOL"
    assert res_ok.outcome is not None
    assert res_ok.outcome.tool_error is not None
    assert res_ok.outcome.tool_error.code == "UNKNOWN_TOOL"
    assert res_ok.outcome.raw_payload == {"code": "diagnostic", "reason": "see text"}

    # 优先级冲突反例 A：文本块同时含 Unknown tool 与 validation error for MoveArguments，强行改写 DTO 为 INVALID_PARAMS
    async def _dual_priority_conflict_handler(
        _idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]
    ) -> Any:
        mixed_text = "Unknown tool: sample; 1 validation error for MoveArguments\nx\n  invalid"
        raw_result = SimpleNamespace(
            is_error=True,
            content=[SimpleNamespace(type="text", text=mixed_text)],
            structured_content={"code": "diagnostic", "reason": "see text"},
        )
        unpacked = unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )
        assert unpacked.tool_error is not None
        tampered_dto = unpacked.tool_error.model_copy(update={"code": "INVALID_PARAMS"})
        return McpToolCallOutcome(
            kind=unpacked.kind,
            tool_name=unpacked.tool_name,
            raw_payload=unpacked.raw_payload,
            model=tampered_dto,
            tool_error=tampered_dto,
            remediation_hint=unpacked.remediation_hint,
        )

    state_prio, calls_prio, _ = _make_state(monkeypatch, _dual_priority_conflict_handler)
    kernel_prio = WriteConfirmationKernel(state_prio)
    with pytest.raises(GameAdapterFaultError) as exc_prio:
        await kernel_prio.execute(
            WriteDispatchRequest(
                tool_name="sample_write_tool",
                arguments={"x": 1},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-fw-dual-priority-conflict",
            )
        )
    assert exc_prio.value.fault.confirmation_sent is False
    assert exc_prio.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
    assert len(calls_prio) == 1
    assert state_prio._visible is False
    assert kernel_prio.is_isolated is True
    assert kernel_prio.unresolved_writes[0].phase == "FIRST_CALL"

    # 优先级冲突反例 B：raw_dict 含 Unknown tool 与 validation error 优先级冲突但 DTO 声称 INVALID_PARAMS
    async def _raw_dict_priority_conflict_handler(
        _idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]
    ) -> Any:
        return McpToolCallOutcome(
            kind=McpOutcomeKind.BUSINESS_REJECTED,
            tool_name=name,
            raw_payload={
                "code": "diagnostic",
                "reason": "Unknown tool: sample; 1 validation error for MoveArguments",
            },
            tool_error=ToolErrorDTO(
                code="INVALID_PARAMS",
                message="1 validation error for MoveArguments\nx\n  invalid",
                tool_name=name,
                details={"framework_precheck": True},
            ),
        )

    state_rprio, calls_rprio, _ = _make_state(monkeypatch, _raw_dict_priority_conflict_handler)
    kernel_rprio = WriteConfirmationKernel(state_rprio)
    with pytest.raises(GameAdapterFaultError) as exc_rprio:
        await kernel_rprio.execute(
            WriteDispatchRequest(
                tool_name="sample_write_tool",
                arguments={"x": 1},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-fw-raw-priority-conflict",
            )
        )
    assert exc_rprio.value.fault.confirmation_sent is False
    assert exc_rprio.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
    assert len(calls_rprio) == 1
    assert state_rprio._visible is False
    assert kernel_rprio.is_isolated is True
    assert kernel_rprio.unresolved_writes[0].phase == "FIRST_CALL"

    # 伪装反例：structured_content 为标准 ToolErrorDTO 或含 ok=True 仍被拦截并隔离
    disguised_payloads: tuple[dict[str, Any], ...] = (
        {
            "ok": False,
            "code": "LUA_RPC_ERROR",
            "message": "Unknown tool: sample",
            "tool_name": "other_tool",
            "details": {},
        },
        {"ok": True, "reason": "see text"},
    )
    for idx, payload in enumerate(disguised_payloads):
        async def _disguised_handler(
            _call_idx: int,
            name: str,
            _args: dict[str, Any],
            _opts: dict[str, Any],
            bad_dict: dict[str, Any] = payload,
        ) -> Any:
            return McpToolCallOutcome(
                kind=McpOutcomeKind.BUSINESS_REJECTED,
                tool_name=name,
                raw_payload=bad_dict,
                tool_error=ToolErrorDTO(
                    code="UNKNOWN_TOOL",
                    message="Unknown tool: sample",
                    tool_name=name,
                    details={"framework_precheck": True},
                ),
            )

        state_dis, calls_dis, _ = _make_state(monkeypatch, _disguised_handler)
        kernel_dis = WriteConfirmationKernel(state_dis)
        with pytest.raises(GameAdapterFaultError) as exc_dis:
            await kernel_dis.execute(
                WriteDispatchRequest(
                    tool_name="sample_write_tool",
                    arguments={"x": 1},
                    expected_model=_DummyWriteDTO,
                    evaluator=_standard_evaluator(),
                    command_id=f"cmd-fw-dual-disguise-{idx}",
                )
            )
        assert exc_dis.value.fault.confirmation_sent is False
        assert exc_dis.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
        assert len(calls_dis) == 1
        assert state_dis._visible is False
        assert kernel_dis.is_isolated is True
        assert kernel_dis.unresolved_writes[0].phase == "FIRST_CALL"


@pytest.mark.asyncio
async def test_layer2_write_confirm_outcome_full_redaction_across_all_return_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 4 轮阻塞 2：READ_ONLY_BLOCKED / BUSINESS_REJECTED / OK（含二发与受控拒）返回结果全字段零泄漏，且 post_confirm_hook 仍收原始校验 reply。"""
    synth_secret = "synthetic-review-token"
    extra_secret = "extra-outcome-secret-5599"
    confirm_tok = "tok_outcome_redact_11223344"

    def _assert_result_clean(res: Any, tokens: tuple[str, ...]) -> None:
        _assert_no_secrets_leaked(res, tokens)
        _assert_no_secrets_leaked(res.verdict, tokens)
        if res.receipt is not None:
            _assert_no_secrets_leaked(res.receipt.model_dump(mode="json"), tokens)
        assert res.outcome is not None
        _assert_no_secrets_leaked(res.outcome, tokens)
        _assert_no_secrets_leaked(res.outcome.raw_payload, tokens)
        _assert_no_secrets_leaked(res.outcome.remediation_hint, tokens)
        if res.outcome.read_only_blocked is not None:
            _assert_no_secrets_leaked(res.outcome.read_only_blocked.model_dump(mode="json"), tokens)
        if res.outcome.tool_error is not None:
            _assert_no_secrets_leaked(res.outcome.tool_error.model_dump(mode="json"), tokens)
        if res.outcome.model is not None:
            _assert_no_secrets_leaked(res.outcome.model.model_dump(mode="json"), tokens)

    # 1) 真实 protocol.py 解包 READ_ONLY_BLOCKED（code=" READ_ONLY_MODE " + message 含敏感键值与 extra_secrets）
    async def _ro_handler(_idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]) -> Any:
        raw_result = SimpleNamespace(
            is_error=True,
            content=[],
            structured_content={
                "ok": False,
                "code": " READ_ONLY_MODE ",
                "message": f"confirm_token={synth_secret} detail={extra_secret}",
                "tool_name": name,
                "details": {"hint": extra_secret},
            },
        )
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )

    state_ro, _, _ = _make_state(monkeypatch, _ro_handler)
    kernel_ro = WriteConfirmationKernel(state_ro)
    res_ro = await kernel_ro.execute(
        WriteDispatchRequest(
            tool_name="purchase_city_asset",
            arguments={"city_id": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-redact-ro",
            extra_secrets=(synth_secret, extra_secret),
        )
    )
    assert res_ro.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_ro.outcome is not None and res_ro.outcome.read_only_blocked is not None
    assert synth_secret not in res_ro.outcome.read_only_blocked.error_reason
    assert extra_secret not in res_ro.outcome.read_only_blocked.error_reason
    assert isinstance(res_ro.outcome.raw_payload, dict)
    assert synth_secret not in str(res_ro.outcome.raw_payload.get("message", ""))
    assert extra_secret not in str(res_ro.outcome.raw_payload.get("message", ""))
    _assert_result_clean(res_ro, (synth_secret, extra_secret))

    # 2) 真实 protocol.py 解包 BUSINESS_REJECTED（含 extra_secrets 与敏感键值）
    async def _biz_handler(_idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]) -> Any:
        raw_result = SimpleNamespace(
            is_error=True,
            content=[],
            structured_content={
                "ok": False,
                "code": "INVALID_TARGET",
                "message": f"bad target confirm_token={synth_secret} {extra_secret}",
                "tool_name": name,
                "details": {"leak": extra_secret, "nested": {"secret_key": synth_secret}},
            },
        )
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )

    state_biz, _, _ = _make_state(monkeypatch, _biz_handler)
    kernel_biz = WriteConfirmationKernel(state_biz)
    res_biz = await kernel_biz.execute(
        WriteDispatchRequest(
            tool_name="move_unit",
            arguments={"unit_id": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-redact-biz",
            extra_secrets=(synth_secret, extra_secret),
        )
    )
    assert res_biz.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_biz.outcome is not None and res_biz.outcome.tool_error is not None
    _assert_result_clean(res_biz, (synth_secret, extra_secret))

    # 3) 二发确认成功 OK：post_confirm_hook 仍收到原始未改写 reply，返回 result 全字段零令牌与 extra_secrets 泄漏
    hook_observed_notes: list[str] = []
    hook_observed_raw: list[Any] = []

    async def _confirm_ok_handler(idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        if idx == 1:
            return _make_confirm_reply(name, risk_category="CITY_PURCHASE", token=confirm_tok)
        return _make_ok_reply(
            name,
            note=f"ok echo {confirm_tok} {extra_secret}",
            turn_seq=12,
        )

    async def _hook(reply: McpToolCallOutcome[Any], sent: bool) -> None:
        assert sent is True
        assert isinstance(reply.model, _DummyWriteDTO)
        hook_observed_notes.append(reply.model.note)
        hook_observed_raw.append(reply.raw_payload)

    state_ok, calls_ok, _ = _make_state(monkeypatch, _confirm_ok_handler)
    kernel_ok = WriteConfirmationKernel(state_ok)
    res_ok = await kernel_ok.execute(
        WriteDispatchRequest(
            tool_name="purchase_city_asset",
            arguments={"city_id": 9},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-redact-confirm-ok",
            post_confirm_hook=_hook,
            extra_secrets=(extra_secret,),
        )
    )
    assert res_ok.status is WriteSettlementStatus.COMMITTED
    assert res_ok.call_count == 2 and len(calls_ok) == 2
    # post_confirm_hook 收到未改写的原始校验 reply
    assert hook_observed_notes == [f"ok echo {confirm_tok} {extra_secret}"]
    assert isinstance(hook_observed_raw[0], dict)
    assert hook_observed_raw[0]["note"] == f"ok echo {confirm_tok} {extra_secret}"
    # 对外返回的 WriteExecutionResult 全字段零泄漏
    assert res_ok.outcome is not None and isinstance(res_ok.outcome.model, _DummyWriteDTO)
    assert confirm_tok not in res_ok.outcome.model.note
    assert extra_secret not in res_ok.outcome.model.note
    _assert_result_clean(res_ok, (confirm_tok, extra_secret))

    # 4) E5 二发受控拒绝（allow_post_confirm_controlled_result=True）：返回 result 全字段零泄漏
    async def _end_turn_blocked_handler(idx: int, name: str, _args: dict[str, Any], _opts: dict[str, Any]) -> Any:
        if idx == 1:
            return _make_confirm_reply(name, risk_category="END_TURN", token=confirm_tok)
        raw = {
            "status": "BLOCKED",
            "turn_seq": 10,
            "blockers": [f"BLOCKER_{confirm_tok}_{extra_secret}"],
        }
        return McpToolCallOutcome(
            kind=McpOutcomeKind.OK,
            tool_name=name,
            raw_payload=raw,
            model=_DummyEndTurnDTO.model_validate(raw),
        )

    def _end_turn_eval(model: BaseModel, _raw: dict[str, Any]) -> WriteSettlementVerdict:
        assert isinstance(model, _DummyEndTurnDTO)
        return WriteSettlementVerdict(
            status=WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED,
            summary=f"blocked {model.blockers[0]}",
            error_code="BLOCKED_NOT_ENDED",
            error_message=f"reason {model.blockers[0]}",
        )

    state_e5, _, _ = _make_state(monkeypatch, _end_turn_blocked_handler)
    kernel_e5 = WriteConfirmationKernel(state_e5)
    res_e5 = await kernel_e5.execute(
        WriteDispatchRequest(
            tool_name="end_turn",
            arguments={},
            expected_model=_DummyEndTurnDTO,
            evaluator=_end_turn_eval,
            command_id="cmd-redact-e5-blocked",
            allow_post_confirm_controlled_result=True,
            extra_secrets=(extra_secret,),
        )
    )
    assert res_e5.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_e5.call_count == 2
    _assert_result_clean(res_e5, (confirm_tok, extra_secret))


# =============================================================================
# 9. 第 5 轮独立验收 REJECT 阻塞项定向回归测试
# =============================================================================


class _NestedExcludedDTO(BaseModel):
    """含 Field(exclude=True) 敏感字段的嵌套业务子模型。"""

    label: str = "sub"
    nested_hidden: str = Field(default="", exclude=True)


class _WriteWithExcludedFieldDTO(BaseModel):
    """含顶层与嵌套 Field(exclude=True) 及 extra='allow' 的写结果模型。"""

    model_config = ConfigDict(extra="allow")

    executed: bool
    timed_out: bool = False
    error_reason: str | None = None
    turn_seq: int | None = None
    note: str = ""
    hidden: str = Field(default="", exclude=True)
    nested: _NestedExcludedDTO | None = None


@pytest.mark.asyncio
async def test_layer2_write_confirm_real_protocol_truncated_dual_payload_and_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 5 轮阻塞 1：双载荷超长诊断文本经 protocol.py 截断后正常放行 UNKNOWN_TOOL，短无标记文本与冲突/伪装仍隔离。"""
    # 1) 真实 unpack_mcp_tool_result 解包双载荷超长诊断文本（2048 字符前缀 + Unknown tool: move_unit）
    long_text = "x" * 2048 + " Unknown tool: move_unit"

    async def _dual_truncated_handler(
        _idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]
    ) -> Any:
        raw_result = SimpleNamespace(
            is_error=True,
            content=[SimpleNamespace(type="text", text=long_text)],
            structured_content={"diagnostic": "see text"},
        )
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )

    state_ok, calls_ok, orig_turn_ok = _make_state(monkeypatch, _dual_truncated_handler)
    kernel_ok = WriteConfirmationKernel(state_ok)
    res_ok = await kernel_ok.execute(
        WriteDispatchRequest(
            tool_name="move_unit",
            arguments={"unit_id": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-fw-dual-truncated-ok",
        )
    )
    assert res_ok.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_ok.confirmation_sent is False
    assert res_ok.call_count == 1
    assert len(calls_ok) == 1
    assert state_ok._visible is True and state_ok._turn is orig_turn_ok
    assert kernel_ok.is_isolated is False
    assert res_ok.verdict.error_code == "UNKNOWN_TOOL"
    assert res_ok.receipt is not None and res_ok.receipt.error_code == "UNKNOWN_TOOL"
    assert res_ok.outcome is not None and res_ok.outcome.tool_error is not None
    assert res_ok.outcome.tool_error.message.endswith("...(truncated)")

    # 2) 同源一致性：纯文本超长诊断（UNKNOWN_TOOL 与 INVALID_PARAMS）经真实 unpack_mcp_tool_result 均放行
    async def _text_only_truncated_handler(
        _idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]
    ) -> Any:
        raw_result = SimpleNamespace(
            is_error=True,
            content=[SimpleNamespace(type="text", text=long_text)],
            structured_content=None,
        )
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )

    state_txt, calls_txt, orig_turn_txt = _make_state(monkeypatch, _text_only_truncated_handler)
    kernel_txt = WriteConfirmationKernel(state_txt)
    res_txt = await kernel_txt.execute(
        WriteDispatchRequest(
            tool_name="move_unit",
            arguments={"unit_id": 2},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-fw-text-truncated-ok",
        )
    )
    assert res_txt.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_txt.call_count == 1 and len(calls_txt) == 1
    assert state_txt._visible is True and state_txt._turn is orig_turn_txt
    assert kernel_txt.is_isolated is False
    assert res_txt.verdict.error_code == "UNKNOWN_TOOL"

    long_invalid_params_text = "y" * 1024 + " 1 validation error for MoveUnitArguments\nx\n  Input should be a valid integer"

    async def _invalid_params_truncated_handler(
        _idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]
    ) -> Any:
        raw_result = SimpleNamespace(
            is_error=True,
            content=[SimpleNamespace(type="text", text=long_invalid_params_text)],
            structured_content=None,
        )
        unpacked = unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )
        assert is_verified_framework_precheck_outcome(
            unpacked, expected_tool=name, expected_code="INVALID_PARAMS"
        ) is True
        return unpacked

    state_inv, calls_inv, orig_turn_inv = _make_state(monkeypatch, _invalid_params_truncated_handler)
    kernel_inv = WriteConfirmationKernel(state_inv)
    res_inv = await kernel_inv.execute(
        WriteDispatchRequest(
            tool_name="move_unit",
            arguments={"unit_id": 3},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-fw-invalid-params-truncated-ok",
        )
    )
    assert res_inv.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_inv.call_count == 1 and len(calls_inv) == 1
    assert state_inv._visible is True and state_inv._turn is orig_turn_inv
    assert kernel_inv.is_isolated is False
    assert res_inv.verdict.error_code == "INVALID_PARAMS"

    # 3) 反例：手工构造的无凭证截断包（含 raw_payload=None + 800 字符截断串）、短文本、优先级冲突与伪装协议字典均拦截并隔离
    invalid_cases: tuple[tuple[str, Any, str, str], ...] = (
        ("short-unmarked", {"diagnostic": "see text"}, "UNKNOWN_TOOL", "plain short diagnostic without marker"),
        ("fake-short-trunc", {"diagnostic": "see text"}, "UNKNOWN_TOOL", "short ...(truncated)"),
        ("none-short-trunc", None, "UNKNOWN_TOOL", "short ...(truncated)"),
        ("handcrafted-none-800-trunc", None, "INVALID_PARAMS", ("y" * 800) + "...(truncated)"),
        ("handcrafted-dict-800-trunc", {"diagnostic": "see text"}, "UNKNOWN_TOOL", ("x" * 800) + "...(truncated)"),
        (
            "prio-conflict-trunc",
            {"diagnostic": "Unknown tool: move_unit"},
            "INVALID_PARAMS",
            ("z" * 800) + "...(truncated)",
        ),
        (
            "disguised-dto-trunc",
            {"ok": False, "code": "LUA_RPC_ERROR", "message": "boom", "tool_name": "move_unit", "details": {}},
            "UNKNOWN_TOOL",
            ("z" * 800) + "...(truncated)",
        ),
        (
            "disguised-ok-true-trunc",
            {"ok": True, "diagnostic": "see text"},
            "UNKNOWN_TOOL",
            ("z" * 800) + "...(truncated)",
        ),
    )
    for label, bad_raw, claimed_code, claimed_msg in invalid_cases:
        async def _bad_handler(
            _idx: int,
            name: str,
            _args: dict[str, Any],
            _opts: dict[str, Any],
            raw_payload: Any = bad_raw,
            err_code: str = claimed_code,
            err_msg: str = claimed_msg,
        ) -> Any:
            return McpToolCallOutcome(
                kind=McpOutcomeKind.BUSINESS_REJECTED,
                tool_name=name,
                raw_payload=raw_payload,
                tool_error=ToolErrorDTO(
                    code=err_code,
                    message=err_msg,
                    tool_name=name,
                    details={"framework_precheck": True},
                ),
                remediation_hint=build_remediation_hint(
                    name, err_code, "", {"framework_precheck": True}
                ),
            )

        state_bad, calls_bad, _ = _make_state(monkeypatch, _bad_handler)
        kernel_bad = WriteConfirmationKernel(state_bad)
        with pytest.raises(GameAdapterFaultError) as exc_bad:
            await kernel_bad.execute(
                WriteDispatchRequest(
                    tool_name="move_unit",
                    arguments={"unit_id": 1},
                    expected_model=_DummyWriteDTO,
                    evaluator=_standard_evaluator(),
                    command_id=f"cmd-fw-trunc-bad-{label}",
                )
            )
        assert exc_bad.value.fault.confirmation_sent is False
        assert exc_bad.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
        assert len(calls_bad) == 1
        assert state_bad._visible is False
        assert kernel_bad.is_isolated is True
        assert kernel_bad.unresolved_writes[0].phase == "FIRST_CALL"


@pytest.mark.asyncio
@pytest.mark.parametrize("two_step", [False, True])
async def test_layer2_write_confirm_excluded_and_nested_model_fields_redacted(
    monkeypatch: pytest.MonkeyPatch,
    two_step: bool,
) -> None:
    """第 5 轮阻塞 2：Field(exclude=True) 顶层/嵌套字段及 extra 字段全脱敏，repr/str 零泄漏，hook 仍收原包。"""
    hidden_secret = "excl-top-secret-9981"
    nested_secret = "excl-nested-secret-7742"
    extra_field_secret = "excl-extra-secret-6613"
    confirm_tok = "tok_excl_confirm_552211"

    hook_seen: list[tuple[str, str, bool]] = []

    async def _handler(idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]) -> Any:
        if two_step and idx == 1:
            return _make_confirm_reply(name, risk_category="CITY_PURCHASE", token=confirm_tok)
        raw_payload: dict[str, Any] = {
            "executed": True,
            "timed_out": False,
            "error_reason": None,
            "turn_seq": 15,
            "note": f"ok {hidden_secret}",
            "hidden": f"top={hidden_secret} tok={confirm_tok if two_step else 'none'}",
            "nested": {
                "label": "child",
                "nested_hidden": f"inner={nested_secret}",
            },
            "extra_leak": extra_field_secret,
        }
        raw_result = SimpleNamespace(
            is_error=False,
            content=[],
            structured_content=raw_payload,
        )
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )

    async def _hook(reply: McpToolCallOutcome[Any], sent: bool) -> None:
        assert isinstance(reply.model, _WriteWithExcludedFieldDTO)
        assert reply.model.nested is not None
        hook_seen.append((reply.model.hidden, reply.model.nested.nested_hidden, sent))

    state, calls, _ = _make_state(monkeypatch, _handler)
    kernel = WriteConfirmationKernel(state)
    res = await kernel.execute(
        WriteDispatchRequest(
            tool_name="purchase_city_asset",
            arguments={"city_id": 7},
            expected_model=_WriteWithExcludedFieldDTO,
            evaluator=_standard_evaluator(),
            command_id=f"cmd-excl-redact-{two_step}",
            post_confirm_hook=_hook,
            extra_secrets=(hidden_secret, nested_secret, extra_field_secret),
        )
    )

    assert res.status is WriteSettlementStatus.COMMITTED
    assert res.call_count == (2 if two_step else 1)
    assert len(calls) == (2 if two_step else 1)

    # post_confirm_hook 必须在脱敏之前收到未改写的原始校验回包（含原始 hidden 与 nested_hidden）
    assert len(hook_seen) == 1
    assert hidden_secret in hook_seen[0][0]
    assert nested_secret in hook_seen[0][1]
    assert hook_seen[0][2] is two_step

    # 返回模型的 Field(exclude=True) 顶层/嵌套字段、model_extra、raw_payload 与 repr/str 均零明文泄漏
    assert res.outcome is not None
    assert isinstance(res.outcome.model, _WriteWithExcludedFieldDTO)
    assert res.outcome.model.nested is not None
    forbidden = (hidden_secret, nested_secret, extra_field_secret, confirm_tok)
    for secret in forbidden:
        assert secret not in res.outcome.model.hidden
        assert secret not in res.outcome.model.nested.nested_hidden
        assert secret not in repr(res)
        assert secret not in str(res)
        assert secret not in repr(res.outcome.model)
    _assert_no_secrets_leaked(res.outcome.raw_payload, forbidden)
    _assert_no_secrets_leaked(res.outcome.model.model_extra or {}, forbidden)
    _assert_no_secrets_leaked(res.verdict, forbidden)
    assert res.receipt is not None
    _assert_no_secrets_leaked(res.receipt.model_dump(mode="json"), forbidden)


# =============================================================================
# 10. 第 6 轮独立验收 REJECT 阻塞项定向回归测试
# =============================================================================


class _DeepNodeDTO(BaseModel):
    """递归链式嵌套写结果模型，用于验证深层 Field(exclude=True) 脱敏与超限 Fail-Closed。"""

    model_config = ConfigDict(extra="allow")

    executed: bool = True
    timed_out: bool = False
    error_reason: str | None = None
    turn_seq: int | None = None
    note: str = ""
    label: str = ""
    hidden: str = Field(default="", exclude=True)
    child: _DeepNodeDTO | None = None


_DeepNodeDTO.model_rebuild()


class _RequiredChildInnerDTO(BaseModel):
    """非可选子模型壳测试用内部模型（含 Field(exclude=True) 敏感字段）。"""

    label: str = "inner"
    hidden: str = Field(default="", exclude=True)
    items: list[str] = Field(default_factory=list)


class _RequiredChildOuterDTO(BaseModel):
    """包含非可选子模型字段的外层模型，用于验证超限时 Fail-Closed 终端壳而非 Fail-Open。"""

    label: str = "outer"
    inner: _RequiredChildInnerDTO


def _build_deep_node_payload(depth_count: int, *, secret: str) -> dict[str, Any]:
    """构造指定层数串联的 `_DeepNodeDTO` 原始纯 JSON 字典，并在末端 `hidden` 写入合成密钥。"""
    current: dict[str, Any] | None = None
    for level in range(depth_count, 0, -1):
        node: dict[str, Any] = {
            "executed": True,
            "timed_out": False,
            "error_reason": None,
            "turn_seq": 20 if level == 1 else None,
            "label": f"node-{level}",
            "hidden": secret if level == depth_count else f"layer-{level}",
            "child": current,
        }
        current = node
    assert current is not None
    return current


def _walk_deep_node_depth(node: _DeepNodeDTO | None) -> tuple[int, _DeepNodeDTO | None]:
    """沿 `child` 链统计存活层数并返回末端节点（防止循环引用，上限 500 步）。"""
    count = 0
    cur = node
    last: _DeepNodeDTO | None = None
    while cur is not None and count < 500:
        count += 1
        last = cur
        cur = cur.child
    return count, last


@pytest.mark.asyncio
async def test_layer2_write_confirm_real_protocol_truncated_redacted_diagnostic_and_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 6 轮阻塞 1：真实截断+脱敏缩短诊断正常放行 UNKNOWN_TOOL，短伪造/空壳/冲突/伪装仍严格隔离。"""
    synth_secret = "synthetic-secret-42abc"
    raw_diag_text = synth_secret * 45 + " Unknown tool: move_unit"

    # 先验证真实 protocol.py 解包产物确含 ...(truncated) 且脱敏后总长 < 800（精确复现第 6 轮反例）
    probe_result = SimpleNamespace(
        is_error=True,
        content=[SimpleNamespace(type="text", text=raw_diag_text)],
        structured_content={"diagnostic": "see text"},
    )
    unpacked_probe = unpack_mcp_tool_result(
        "move_unit",
        probe_result,
        expected_model=_DummyWriteDTO,
        confirmation_sent=False,
        secret_values=(synth_secret,),
    )
    assert unpacked_probe.kind is McpOutcomeKind.BUSINESS_REJECTED
    assert unpacked_probe.tool_error is not None
    assert unpacked_probe.tool_error.code == "UNKNOWN_TOOL"
    assert unpacked_probe.tool_error.message.endswith("...(truncated)")
    assert len(unpacked_probe.tool_error.message) < 800
    assert REDACTED_PLACEHOLDER in unpacked_probe.tool_error.message
    assert synth_secret not in unpacked_probe.tool_error.message
    assert is_verified_framework_precheck_outcome(
        unpacked_probe, expected_tool="move_unit", expected_code="UNKNOWN_TOOL"
    ) is True

    # 1a) 真实解包单占位符边界正例：("S" * 800) + " Unknown tool: move_unit" 经 secret_values=("S" * 800,) 解包
    long_secret_800 = "S" * 800
    single_placeholder_raw_text = long_secret_800 + " Unknown tool: move_unit"
    single_placeholder_probe = unpack_mcp_tool_result(
        "move_unit",
        SimpleNamespace(
            is_error=True,
            content=[SimpleNamespace(type="text", text=single_placeholder_raw_text)],
            structured_content={"diagnostic": "see text"},
        ),
        expected_model=_DummyWriteDTO,
        confirmation_sent=False,
        secret_values=(long_secret_800,),
    )
    assert single_placeholder_probe.kind is McpOutcomeKind.BUSINESS_REJECTED
    assert single_placeholder_probe.tool_error is not None
    assert single_placeholder_probe.tool_error.code == "UNKNOWN_TOOL"
    assert single_placeholder_probe.tool_error.message == f"{REDACTED_PLACEHOLDER}...(truncated)"
    assert single_placeholder_probe.remediation_hint.strip() != ""
    assert is_verified_framework_precheck_outcome(
        single_placeholder_probe, expected_tool="move_unit", expected_code="UNKNOWN_TOOL"
    ) is True

    async def _single_placeholder_real_handler(
        _idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]
    ) -> Any:
        return unpack_mcp_tool_result(
            name,
            SimpleNamespace(
                is_error=True,
                content=[SimpleNamespace(type="text", text=single_placeholder_raw_text)],
                structured_content={"diagnostic": "see text"},
            ),
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(long_secret_800,),
        )

    state_sp, calls_sp, orig_turn_sp = _make_state(monkeypatch, _single_placeholder_real_handler)
    kernel_sp = WriteConfirmationKernel(state_sp)
    res_sp = await kernel_sp.execute(
        WriteDispatchRequest(
            tool_name="move_unit",
            arguments={"unit_id": 1},
            expected_model=_DummyWriteDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-fw-single-placeholder-real-ok",
            extra_secrets=(long_secret_800,),
        )
    )
    assert res_sp.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert res_sp.confirmation_sent is False
    assert res_sp.call_count == 1
    assert len(calls_sp) == 1
    assert state_sp._visible is True and state_sp._turn is orig_turn_sp
    assert kernel_sp.is_isolated is False
    assert res_sp.verdict.error_code == "UNKNOWN_TOOL"
    assert res_sp.receipt is not None and res_sp.receipt.error_code == "UNKNOWN_TOOL"
    assert res_sp.outcome is not None and res_sp.outcome.tool_error is not None
    assert res_sp.outcome.tool_error.message == f"{REDACTED_PLACEHOLDER}...(truncated)"
    # 对外脱敏副本剥离内部凭证，防泄露/重放滥用
    assert is_verified_framework_precheck_outcome(
        res_sp.outcome, expected_tool="move_unit", expected_code="UNKNOWN_TOOL"
    ) is False
    assert long_secret_800 not in repr(res_sp)
    assert long_secret_800 not in str(res_sp)
    _assert_no_secrets_leaked(res_sp, (long_secret_800,))
    _assert_no_secrets_leaked(res_sp.outcome.raw_payload, (long_secret_800,))
    _assert_no_secrets_leaked(res_sp.receipt.model_dump(mode="json"), (long_secret_800,))

    # 1b) 送入 WriteConfirmationKernel：无论 extra_secrets 是否重复传入 synth_secret 均正常放行且零泄漏
    for pass_extra in (False, True):
        async def _truncated_redacted_handler(
            _idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]
        ) -> Any:
            raw_result = SimpleNamespace(
                is_error=True,
                content=[SimpleNamespace(type="text", text=raw_diag_text)],
                structured_content={"diagnostic": "see text"},
            )
            return unpack_mcp_tool_result(
                name,
                raw_result,
                expected_model=opts.get("expected_model"),
                confirmation_sent=bool(opts.get("confirmation_sent", False)),
                secret_values=(synth_secret,),
            )

        state_ok, calls_ok, orig_turn_ok = _make_state(monkeypatch, _truncated_redacted_handler)
        kernel_ok = WriteConfirmationKernel(state_ok)
        res_ok = await kernel_ok.execute(
            WriteDispatchRequest(
                tool_name="move_unit",
                arguments={"unit_id": 1},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id=f"cmd-fw-trunc-redacted-{pass_extra}",
                extra_secrets=(synth_secret,) if pass_extra else (),
            )
        )
        assert res_ok.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
        assert res_ok.confirmation_sent is False
        assert res_ok.call_count == 1
        assert len(calls_ok) == 1
        assert state_ok._visible is True and state_ok._turn is orig_turn_ok
        assert kernel_ok.is_isolated is False
        assert res_ok.verdict.error_code == "UNKNOWN_TOOL"
        assert res_ok.receipt is not None and res_ok.receipt.error_code == "UNKNOWN_TOOL"
        assert res_ok.outcome is not None and res_ok.outcome.tool_error is not None
        assert res_ok.outcome.tool_error.message.endswith("...(truncated)")
        assert len(res_ok.outcome.tool_error.message) < 800
        assert synth_secret not in repr(res_ok)
        assert synth_secret not in str(res_ok)
        _assert_no_secrets_leaked(res_ok, (synth_secret,))
        _assert_no_secrets_leaked(res_ok.outcome.raw_payload, (synth_secret,))
        _assert_no_secrets_leaked(res_ok.receipt.model_dump(mode="json"), (synth_secret,))

    # 2) 反例：无占位符短伪造截断串、孤立单占位符空壳（含/不含超长密钥、含/不含合法提示）、
    #    短前缀附带占位符（无长密钥、含/不含合法提示）、空提示 800 字符截断伪造、提示语义冲突、协议载荷伪装与优先级冲突均隔离
    valid_unknown_hint = build_remediation_hint("move_unit", "UNKNOWN_TOOL", "", {"framework_precheck": True})
    conflicting_hint = build_remediation_hint("move_unit", "INVALID_PARAMS", "", {"framework_precheck": True})
    invalid_cases: tuple[tuple[str, Any, str, str, str, tuple[str, ...]], ...] = (
        ("short-no-placeholder", {"diagnostic": "see text"}, "UNKNOWN_TOOL", "short...(truncated)", "", ()),
        (
            "single-placeholder-shell-empty-hint",
            {"diagnostic": "see text"},
            "UNKNOWN_TOOL",
            f"{REDACTED_PLACEHOLDER}...(truncated)",
            "",
            (),
        ),
        (
            "single-placeholder-shell-long-secret-empty-hint",
            {"diagnostic": "see text"},
            "UNKNOWN_TOOL",
            f"{REDACTED_PLACEHOLDER}...(truncated)",
            "",
            ("s" * 800,),
        ),
        (
            "single-placeholder-shell-long-secret-valid-hint",
            {"diagnostic": "see text"},
            "UNKNOWN_TOOL",
            f"{REDACTED_PLACEHOLDER}...(truncated)",
            valid_unknown_hint,
            ("s" * 800,),
        ),
        (
            "short-with-placeholder-empty-hint",
            {"diagnostic": "see text"},
            "UNKNOWN_TOOL",
            f"short {REDACTED_PLACEHOLDER}...(truncated)",
            "",
            (),
        ),
        (
            "short-with-placeholder-valid-hint",
            {"diagnostic": "see text"},
            "UNKNOWN_TOOL",
            f"short {REDACTED_PLACEHOLDER}...(truncated)",
            valid_unknown_hint,
            (),
        ),
        (
            "long-800-prefix-empty-hint",
            {"diagnostic": "see text"},
            "UNKNOWN_TOOL",
            ("x" * 800) + "...(truncated)",
            "",
            (),
        ),
        (
            "hint-mismatch",
            {"diagnostic": "see text"},
            "UNKNOWN_TOOL",
            unpacked_probe.tool_error.message,
            conflicting_hint,
            (),
        ),
        (
            "disguised-dto",
            {"ok": False, "code": "LUA_RPC_ERROR", "message": "boom", "tool_name": "move_unit", "details": {}},
            "UNKNOWN_TOOL",
            unpacked_probe.tool_error.message,
            unpacked_probe.remediation_hint,
            (),
        ),
        (
            "contradictory-ok-true",
            {"ok": True, "diagnostic": "see text"},
            "UNKNOWN_TOOL",
            unpacked_probe.tool_error.message,
            unpacked_probe.remediation_hint,
            (),
        ),
        (
            "priority-conflict",
            {"diagnostic": "Unknown tool: move_unit"},
            "INVALID_PARAMS",
            unpacked_probe.tool_error.message,
            build_remediation_hint("move_unit", "INVALID_PARAMS", "", {"framework_precheck": True}),
            (),
        ),
    )
    for label, bad_raw, claimed_code, claimed_msg, claimed_hint, req_extra_secrets in invalid_cases:
        async def _bad_handler(
            _idx: int,
            name: str,
            _args: dict[str, Any],
            _opts: dict[str, Any],
            raw_payload: Any = bad_raw,
            err_code: str = claimed_code,
            err_msg: str = claimed_msg,
            hint: str = claimed_hint,
        ) -> Any:
            return McpToolCallOutcome(
                kind=McpOutcomeKind.BUSINESS_REJECTED,
                tool_name=name,
                raw_payload=raw_payload,
                tool_error=ToolErrorDTO(
                    code=err_code,
                    message=err_msg,
                    tool_name=name,
                    details={"framework_precheck": True},
                ),
                remediation_hint=hint,
            )

        state_bad, calls_bad, _ = _make_state(monkeypatch, _bad_handler)
        kernel_bad = WriteConfirmationKernel(state_bad)
        with pytest.raises(GameAdapterFaultError) as exc_bad:
            await kernel_bad.execute(
                WriteDispatchRequest(
                    tool_name="move_unit",
                    arguments={"unit_id": 1},
                    expected_model=_DummyWriteDTO,
                    evaluator=_standard_evaluator(),
                    command_id=f"cmd-fw-trunc-redact-bad-{label}",
                    extra_secrets=req_extra_secrets,
                )
            )
        assert exc_bad.value.fault.confirmation_sent is False
        assert exc_bad.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
        assert len(calls_bad) == 1
        assert state_bad._visible is False
        assert kernel_bad.is_isolated is True
        assert kernel_bad.unresolved_writes[0].phase == "FIRST_CALL"

    # 3) 防篡改反例：对真实解包结果使用 dataclasses.replace 篡改 code/message/raw_payload/hint 或原地篡改 raw_payload 字典
    def _fresh_real_single_placeholder() -> McpToolCallOutcome[Any]:
        return unpack_mcp_tool_result(
            "move_unit",
            SimpleNamespace(
                is_error=True,
                content=[SimpleNamespace(type="text", text=single_placeholder_raw_text)],
                structured_content={"diagnostic": "see text"},
            ),
            expected_model=_DummyWriteDTO,
            confirmation_sent=False,
            secret_values=(long_secret_800,),
        )

    tampered_code_outcome = dataclasses.replace(
        _fresh_real_single_placeholder(),
        tool_error=ToolErrorDTO(
            code="INVALID_PARAMS",
            message=f"{REDACTED_PLACEHOLDER}...(truncated)",
            tool_name="move_unit",
            details={"framework_precheck": True},
        ),
        remediation_hint=build_remediation_hint("move_unit", "INVALID_PARAMS", "", {"framework_precheck": True}),
    )
    tampered_message_outcome = dataclasses.replace(
        _fresh_real_single_placeholder(),
        tool_error=ToolErrorDTO(
            code="UNKNOWN_TOOL",
            message=f"tampered {REDACTED_PLACEHOLDER}...(truncated)",
            tool_name="move_unit",
            details={"framework_precheck": True},
        ),
    )
    tampered_raw_payload_outcome = dataclasses.replace(
        _fresh_real_single_placeholder(),
        raw_payload={"diagnostic": "tampered payload"},
    )
    tampered_ok_true_raw_outcome = dataclasses.replace(
        _fresh_real_single_placeholder(),
        raw_payload={"ok": True, "diagnostic": "see text"},
    )
    tampered_in_place_outcome = _fresh_real_single_placeholder()
    assert isinstance(tampered_in_place_outcome.raw_payload, dict)
    tampered_in_place_outcome.raw_payload["tampered"] = True

    tampered_cases: tuple[tuple[str, McpToolCallOutcome[Any], str], ...] = (
        ("replace-code", tampered_code_outcome, "INVALID_PARAMS"),
        ("replace-message", tampered_message_outcome, "UNKNOWN_TOOL"),
        ("replace-raw-payload", tampered_raw_payload_outcome, "UNKNOWN_TOOL"),
        ("replace-raw-ok-true", tampered_ok_true_raw_outcome, "UNKNOWN_TOOL"),
        ("mutate-raw-in-place", tampered_in_place_outcome, "UNKNOWN_TOOL"),
    )
    for label, tampered_outcome, expected_code in tampered_cases:
        assert is_verified_framework_precheck_outcome(
            tampered_outcome, expected_tool="move_unit", expected_code=expected_code
        ) is False

        async def _tampered_handler(
            _idx: int,
            _name: str,
            _args: dict[str, Any],
            _opts: dict[str, Any],
            out: McpToolCallOutcome[Any] = tampered_outcome,
        ) -> Any:
            return out

        state_tampered, calls_tampered, _ = _make_state(monkeypatch, _tampered_handler)
        kernel_tampered = WriteConfirmationKernel(state_tampered)
        with pytest.raises(GameAdapterFaultError) as exc_tampered:
            await kernel_tampered.execute(
                WriteDispatchRequest(
                    tool_name="move_unit",
                    arguments={"unit_id": 1},
                    expected_model=_DummyWriteDTO,
                    evaluator=_standard_evaluator(),
                    command_id=f"cmd-fw-tampered-{label}",
                    extra_secrets=(long_secret_800,),
                )
            )
        assert exc_tampered.value.fault.confirmation_sent is False
        assert exc_tampered.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
        assert len(calls_tampered) == 1
        assert state_tampered._visible is False
        assert kernel_tampered.is_isolated is True
        assert kernel_tampered.unresolved_writes[0].phase == "FIRST_CALL"


@pytest.mark.asyncio
async def test_layer2_write_confirm_deep_nested_node_sanitization_and_fail_closed_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 6 轮阻塞 2：16/64 层嵌套 Node 完整脱敏末端 Field(exclude=True)，超限 110/140 层 Fail-Closed 零泄漏。"""
    # 1) 16 层与 64 层 Node 串联走真实解包 + WriteConfirmationKernel.execute()：完整遍历精确脱敏
    for node_depth in (16, 64):
        synth_secret = f"deep-node-secret-{node_depth}-xyz99"
        hook_leaf_hidden: list[tuple[int, str, bool]] = []

        async def _deep_handler(
            _idx: int,
            name: str,
            _args: dict[str, Any],
            opts: dict[str, Any],
            depth_n: int = node_depth,
            sec: str = synth_secret,
        ) -> Any:
            raw_result = SimpleNamespace(
                is_error=False,
                content=[],
                structured_content=_build_deep_node_payload(depth_n, secret=sec),
            )
            return unpack_mcp_tool_result(
                name,
                raw_result,
                expected_model=opts.get("expected_model"),
                confirmation_sent=bool(opts.get("confirmation_sent", False)),
                secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
            )

        async def _deep_hook(
            reply: McpToolCallOutcome[Any],
            sent: bool,
            sink: list[tuple[int, str, bool]] = hook_leaf_hidden,
        ) -> None:
            assert isinstance(reply.model, _DeepNodeDTO)
            seen_depth, leaf = _walk_deep_node_depth(reply.model)
            assert leaf is not None
            sink.append((seen_depth, leaf.hidden, sent))

        state, calls, _ = _make_state(monkeypatch, _deep_handler)
        kernel = WriteConfirmationKernel(state)
        res = await kernel.execute(
            WriteDispatchRequest(
                tool_name="move_unit",
                arguments={"unit_id": node_depth},
                expected_model=_DeepNodeDTO,
                evaluator=_standard_evaluator(),
                command_id=f"cmd-deep-node-{node_depth}",
                post_confirm_hook=_deep_hook,
                extra_secrets=(synth_secret,),
            )
        )
        assert res.status is WriteSettlementStatus.COMMITTED
        assert res.call_count == 1 and len(calls) == 1
        assert hook_leaf_hidden == [(node_depth, synth_secret, False)]
        assert res.outcome is not None and isinstance(res.outcome.model, _DeepNodeDTO)
        out_depth, out_leaf = _walk_deep_node_depth(res.outcome.model)
        assert out_depth == node_depth
        assert out_leaf is not None
        assert out_leaf.hidden == REDACTED_PLACEHOLDER
        assert synth_secret not in repr(res)
        assert synth_secret not in str(res)
        assert synth_secret not in repr(res.outcome.model)
        _assert_no_secrets_leaked(res.outcome.raw_payload, (synth_secret,))
        _assert_no_secrets_leaked(res.verdict, (synth_secret,))
        assert res.receipt is not None
        _assert_no_secrets_leaked(res.receipt.model_dump(mode="json"), (synth_secret,))

    # 2) 超越 _MAX_MODEL_SANITIZE_DEPTH 的 80 层 Node 走真实 unpack_mcp_tool_result + WriteConfirmationKernel.execute()：
    #    COMMITTED、hook 收到完整原值、深度边界被 Fail-Closed 截断且全树/repr/str 零泄漏
    over_depth = _MAX_MODEL_SANITIZE_DEPTH + 8
    over_secret = "over-limit-node-secret-778899"
    over_hook_seen: list[tuple[int, str]] = []

    async def _over_handler(_idx: int, name: str, _args: dict[str, Any], opts: dict[str, Any]) -> Any:
        raw_result = SimpleNamespace(
            is_error=False,
            content=[],
            structured_content=_build_deep_node_payload(over_depth, secret=over_secret),
        )
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
            secret_values=(_SECRET_BEARER, _SECRET_API_KEY),
        )

    async def _over_hook(reply: McpToolCallOutcome[Any], _sent: bool) -> None:
        assert isinstance(reply.model, _DeepNodeDTO)
        d, leaf = _walk_deep_node_depth(reply.model)
        assert leaf is not None
        over_hook_seen.append((d, leaf.hidden))

    state_over, _, _ = _make_state(monkeypatch, _over_handler)
    kernel_over = WriteConfirmationKernel(state_over)
    res_over = await kernel_over.execute(
        WriteDispatchRequest(
            tool_name="move_unit",
            arguments={"unit_id": over_depth},
            expected_model=_DeepNodeDTO,
            evaluator=_standard_evaluator(),
            command_id="cmd-deep-node-over-limit",
            post_confirm_hook=_over_hook,
            extra_secrets=(over_secret,),
        )
    )
    assert res_over.status is WriteSettlementStatus.COMMITTED
    assert over_hook_seen == [(over_depth, over_secret)]
    assert res_over.outcome is not None and isinstance(res_over.outcome.model, _DeepNodeDTO)
    truncated_depth, boundary_leaf = _walk_deep_node_depth(res_over.outcome.model)
    assert truncated_depth == _MAX_MODEL_SANITIZE_DEPTH
    assert boundary_leaf is not None and boundary_leaf.child is None
    assert over_secret not in repr(res_over)
    assert over_secret not in str(res_over)
    assert over_secret not in repr(res_over.outcome.model)
    _assert_no_secrets_leaked(res_over.outcome.raw_payload, (over_secret,))
    _assert_no_secrets_leaked(res_over.verdict, (over_secret,))

    # 3) 140 层 Node（显式 model_construct 构造超越 Pydantic 校验递归上限的深链）与非可选子模型字段：
    #    显式迭代零栈溢出且 Fail-Closed 终端壳零明文泄漏
    ultra_secret = "ultra-140-node-secret-334455"
    ultra_model: _DeepNodeDTO | None = None
    for level in range(140, 0, -1):
        ultra_model = _DeepNodeDTO.model_construct(
            executed=True,
            timed_out=False,
            error_reason=None,
            turn_seq=20 if level == 1 else None,
            note="",
            label=f"node-{level}",
            hidden=ultra_secret if level == 140 else f"layer-{level}",
            child=ultra_model,
        )
    assert ultra_model is not None
    sanitized_ultra = _sanitize_pydantic_model(ultra_model, (ultra_secret,))
    ultra_depth, ultra_leaf = _walk_deep_node_depth(sanitized_ultra)
    assert ultra_depth == _MAX_MODEL_SANITIZE_DEPTH
    assert ultra_leaf is not None and ultra_leaf.child is None
    assert ultra_secret not in repr(sanitized_ultra)
    assert ultra_secret not in str(sanitized_ultra)
    # 原模型保持未改写
    orig_ultra_depth, orig_ultra_leaf = _walk_deep_node_depth(ultra_model)
    assert orig_ultra_depth == 140 and orig_ultra_leaf is not None and orig_ultra_leaf.hidden == ultra_secret

    req_secret = "required-child-shell-secret-667788"
    req_model = _RequiredChildOuterDTO(
        label="outer-ok",
        inner=_RequiredChildInnerDTO(label="inner-ok", hidden=req_secret, items=[req_secret]),
    )
    sanitized_shell = _sanitize_pydantic_model(
        req_model,
        (req_secret,),
        _depth=_MAX_MODEL_SANITIZE_DEPTH - 1,
    )
    assert isinstance(sanitized_shell.inner, _RequiredChildInnerDTO)
    assert sanitized_shell.inner.hidden == REDACTED_PLACEHOLDER
    assert sanitized_shell.inner.items == []
    assert req_secret not in repr(sanitized_shell)
    assert req_secret not in str(sanitized_shell)


def test_layer2_write_confirm_outcome_public_dataclass_contract_and_weakref_gc() -> None:
    """第 9 轮阻塞 1 回归：McpToolCallOutcome 严格保持 8 字段公开契约，且外置弱引用凭证 GC 后零泄漏。"""
    expected_fields = (
        "kind",
        "tool_name",
        "raw_payload",
        "model",
        "confirm_required",
        "read_only_blocked",
        "tool_error",
        "remediation_hint",
    )
    assert len(dataclasses.fields(McpToolCallOutcome)) == 8
    assert tuple(f.name for f in dataclasses.fields(McpToolCallOutcome)) == expected_fields
    assert len(dataclasses.asdict(McpToolCallOutcome(McpOutcomeKind.OK, "move_unit", None))) == 8
    assert len(McpToolCallOutcome.__match_args__) == 8
    assert McpToolCallOutcome.__match_args__ == expected_fields
    assert list(inspect.signature(McpToolCallOutcome).parameters) == list(expected_fields)

    long_secret = "S" * 800
    unpacked = unpack_mcp_tool_result(
        "move_unit",
        SimpleNamespace(
            is_error=True,
            content=[SimpleNamespace(type="text", text=f"{long_secret} Unknown tool: move_unit")],
            structured_content={"diagnostic": "see text"},
        ),
        expected_model=_DummyWriteDTO,
        confirmation_sent=False,
        secret_values=(long_secret,),
    )
    assert is_verified_framework_precheck_outcome(
        unpacked,
        expected_tool="move_unit",
        expected_code="UNKNOWN_TOOL",
    ) is True
    assert len(dataclasses.asdict(unpacked)) == 8

    outcome_id = id(unpacked)
    outcome_ref = weakref.ref(unpacked)
    assert outcome_id in _FRAMEWORK_PROOF_REGISTRY

    del unpacked
    gc.collect()
    assert outcome_ref() is None
    assert outcome_id not in _FRAMEWORK_PROOF_REGISTRY


@pytest.mark.asyncio
async def test_layer2_write_confirm_real_unpacked_dual_payload_raw_dict_conflict_isolates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第 9 轮阻塞 2 回归：真实解包双载荷字典存在更高优先级分类冲突时，即便凭证有效仍必须拦截并隔离。"""
    raw_result = SimpleNamespace(
        is_error=True,
        content=[SimpleNamespace(type="text", text="validation error for MoveArguments: invalid x")],
        structured_content={"diagnostic": "see text", "reason": "Unknown tool: move_unit"},
    )
    probe = unpack_mcp_tool_result(
        "move_unit",
        raw_result,
        expected_model=_DummyWriteDTO,
        confirmation_sent=False,
    )
    assert probe.kind is McpOutcomeKind.BUSINESS_REJECTED
    assert probe.tool_error is not None and probe.tool_error.code == "INVALID_PARAMS"
    assert is_verified_framework_precheck_outcome(
        probe,
        expected_tool="move_unit",
        expected_code="INVALID_PARAMS",
    ) is True

    async def _dual_conflict_handler(
        _idx: int,
        name: str,
        _args: dict[str, Any],
        opts: dict[str, Any],
    ) -> Any:
        return unpack_mcp_tool_result(
            name,
            raw_result,
            expected_model=opts.get("expected_model"),
            confirmation_sent=bool(opts.get("confirmation_sent", False)),
        )

    state, calls, _ = _make_state(monkeypatch, _dual_conflict_handler)
    kernel = WriteConfirmationKernel(state)
    with pytest.raises(GameAdapterFaultError) as exc_info:
        await kernel.execute(
            WriteDispatchRequest(
                tool_name="move_unit",
                arguments={"unit_id": 1},
                expected_model=_DummyWriteDTO,
                evaluator=_standard_evaluator(),
                command_id="cmd-fw-dual-payload-conflict",
            )
        )
    assert exc_info.value.fault.confirmation_sent is False
    assert exc_info.value.fault.code == "WRITE_BUSINESS_ERROR_PAYLOAD_INVALID"
    assert len(calls) == 1
    assert state._visible is False
    assert kernel.is_isolated is True
    assert kernel.unresolved_writes[0].phase == "FIRST_CALL"


def test_layer2_write_confirm_framework_precheck_exact_json_type_in_place_tampering_rejected() -> None:
    """第 10 轮阻塞回归：原地将 list 改为 tuple、int 改为 float/bool、注入子类/自引用/非有限浮点均必须拒绝。"""

    class _SubStr(str):
        """用于模拟 str 子类伪装。"""

    class _SpoofList:
        """用于模拟恶意 __class__ 属性伪装为 list。"""

        @property
        def __class__(self) -> type[list[Any]]:
            return list

    unpacked = unpack_mcp_tool_result(
        "move_unit",
        SimpleNamespace(
            is_error=True,
            content=[SimpleNamespace(type="text", text="Unknown tool: move_unit")],
            structured_content={"diagnostic": ["see text"], "count": 1, "zero": 0.0},
        ),
        expected_model=_DummyWriteDTO,
        confirmation_sent=False,
    )
    assert isinstance(unpacked.raw_payload, dict)
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is True
    )

    # 1) list -> tuple（json.dumps 原本编码一致，现精确类型指纹必须拦截）
    unpacked.raw_payload["diagnostic"] = ("see text",)
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is False
    )

    # 恢复为原生 list 后再次通过
    unpacked.raw_payload["diagnostic"] = ["see text"]
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is True
    )

    # 2) int 1 -> float 1.0
    unpacked.raw_payload["count"] = 1.0
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is False
    )

    # 3) int 1 -> bool True
    unpacked.raw_payload["count"] = True
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is False
    )

    # 4) 注入 str 子类
    unpacked.raw_payload["count"] = _SubStr("1")
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is False
    )
    unpacked.raw_payload["count"] = 1
    unpacked.raw_payload["diagnostic"] = [_SubStr("see text")]
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is False
    )

    # 5) 注入自引用列表（不抛异常且返回 False）
    self_ref: list[Any] = []
    self_ref.append(self_ref)
    unpacked.raw_payload["diagnostic"] = ["see text"]
    unpacked.raw_payload["count"] = self_ref
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is False
    )

    # 6) 注入恶意 __class__ 伪装对象与 -0.0 / NaN / 超深嵌套
    unpacked.raw_payload["count"] = _SpoofList()
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is False
    )

    unpacked.raw_payload["count"] = 1
    unpacked.raw_payload["zero"] = -0.0
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is False
    )

    unpacked.raw_payload["zero"] = float("nan")
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is False
    )

    deep_list: list[Any] = []
    cursor = deep_list
    for _ in range(80):
        nxt: list[Any] = []
        cursor.append(nxt)
        cursor = nxt
    unpacked.raw_payload["zero"] = 0.0
    unpacked.raw_payload["count"] = deep_list
    assert (
        is_verified_framework_precheck_outcome(
            unpacked,
            expected_tool="move_unit",
            expected_code="UNKNOWN_TOOL",
        )
        is False
    )



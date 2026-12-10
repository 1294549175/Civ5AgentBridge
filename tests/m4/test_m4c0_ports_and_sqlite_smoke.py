"""M4-C0 跨包抽象端口签名审计、脱敏异常体系与真实 `AsyncSqliteSaver` 冒烟测试套件。

模块职责：
    覆盖 `M4-C0验收要求.md` 中的以下刚性验收条款：
    - `AC-07`：12 个 `@runtime_checkable` `typing.Protocol` 与 3 个回调委托别名完整导出、
      `inspect.signature` 与异步标注精确对齐《模块4内部接口说明.md》§3.1~3.4、
      `DeterministicGamePort.execute_command` 零授权形参红线、结构化 `isinstance` 正负判定；
    - `AC-08`：`Civ5OrchestratorError` 及 4 个跨包最小子类的构造校验、多层嵌套凭证脱敏、
      深拷贝 `to_dict()` 隔离及子类专属属性核验；
    - `AC-09`：基于真实磁盘 SQLite 文件的 `langgraph.graph.StateGraph` + `AsyncSqliteSaver`
      端到端冒烟（挂起落盘 → 全新实例崩溃恢复 → `Command(resume=...)` 续跑完结 →
      多 `thread_id` 隔离与 `adelete_thread` 清理 → Windows 零句柄残留删除验证）；
    - `AC-10`：`orchestrator/ports.py` 与 `orchestrator/__init__.py` 100% 中文 docstring 覆盖率核验。
"""

from __future__ import annotations

import ast
import inspect
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, TypedDict, get_args, get_origin

import pytest

import civ5_agent_console.orchestrator as orchestrator_pkg
import civ5_agent_console.orchestrator.ports as ports_mod
from civ5_agent_console.orchestrator import (
    REDACTED_PLACEHOLDER,
    AgentGraphBuilderPort,
    AgentReadOnlyToolsPort,
    Civ5OrchestratorError,
    ControlPlaneFacadePort,
    DeterministicGamePort,
    EventSubscriberStream,
    GameAdapterFaultError,
    GateInterruptMismatchError,
    HandoffStorePort,
    LlmCancelScopePort,
    LlmCancelTrigger,
    MediaAssetNotFoundError,
    MediaAssetStorePort,
    ModelFactoryPort,
    OrchestratorConfigError,
    OrchestratorEventSinkPort,
    RuntimeControlPort,
    ShortCodeResolverPort,
    StreamEventCallback,
    TrajectoryLoggerPort,
    redact_orchestrator_secrets,
)
from civ5_agent_console.schemas.events import OrchestratorEventDTO
from civ5_agent_console.schemas.llm import StreamEvent
from civ5_agent_console.schemas.orchestrator import GameAdapterFaultDTO

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ORCHESTRATOR_DIR = PROJECT_ROOT / "src" / "civ5_agent_console" / "orchestrator"

ALL_TWELVE_PORTS: tuple[type[Any], ...] = (
    # foundation (4)
    MediaAssetStorePort,
    HandoffStorePort,
    TrajectoryLoggerPort,
    ModelFactoryPort,
    # game_adapter (3)
    ShortCodeResolverPort,
    DeterministicGamePort,
    AgentReadOnlyToolsPort,
    # agent_graph (1)
    AgentGraphBuilderPort,
    # control_plane (4)
    LlmCancelScopePort,
    RuntimeControlPort,
    OrchestratorEventSinkPort,
    ControlPlaneFacadePort,
)

# 每个方法形参的精确期望规格：(参数名, Parameter.kind, 默认值, 类型注解字符串)
_NO_DEFAULT = inspect.Parameter.empty
ParamSpec = tuple[str, inspect._ParameterKind, Any, str]
# (is_async, params_excluding_self, return_annotation)
MethodSpec = tuple[bool, tuple[ParamSpec, ...], str]

POS_OR_KW = inspect.Parameter.POSITIONAL_OR_KEYWORD
KW_ONLY = inspect.Parameter.KEYWORD_ONLY

EXPECTED_PORT_SIGNATURES: dict[type[Any], dict[str, MethodSpec]] = {
    MediaAssetStorePort: {
        "put_png": (
            True,
            (
                ("game_id", POS_OR_KW, _NO_DEFAULT, "str"),
                ("turn_number", POS_OR_KW, _NO_DEFAULT, "int"),
                ("png_bytes", POS_OR_KW, _NO_DEFAULT, "bytes"),
                ("viewport", POS_OR_KW, _NO_DEFAULT, "MapViewportSpecDTO"),
                ("short_codes", POS_OR_KW, _NO_DEFAULT, "Sequence[ShortCodeEntryDTO]"),
            ),
            "ImageRefDTO",
        ),
        "resolve_local_path": (
            False,
            (("image_ref_id", POS_OR_KW, _NO_DEFAULT, "str"),),
            "Path",
        ),
        "get_asset_meta": (
            True,
            (("image_ref_id", POS_OR_KW, _NO_DEFAULT, "str"),),
            "tuple[ImageRefDTO, list[ShortCodeEntryDTO]]",
        ),
        "list_turn_assets": (
            True,
            (
                ("game_id", POS_OR_KW, _NO_DEFAULT, "str"),
                ("turn_number", POS_OR_KW, _NO_DEFAULT, "int"),
            ),
            "list[ImageRefDTO]",
        ),
    },
    HandoffStorePort: {
        "load_turn_memory": (
            True,
            (
                ("game_id", POS_OR_KW, _NO_DEFAULT, "str"),
                ("current_turn", POS_OR_KW, _NO_DEFAULT, "int"),
                ("recent_window", POS_OR_KW, 4, "int"),
            ),
            "TurnMemoryBundleDTO",
        ),
        "query_handoff_history": (
            True,
            (
                ("game_id", POS_OR_KW, _NO_DEFAULT, "str"),
                ("start_turn", POS_OR_KW, None, "int | None"),
                ("end_turn", POS_OR_KW, None, "int | None"),
                ("keyword", POS_OR_KW, None, "str | None"),
                ("limit", POS_OR_KW, 5, "int"),
            ),
            "list[HandoffDocumentDTO]",
        ),
        "commit_turn_handoff": (
            True,
            (
                ("game_id", POS_OR_KW, _NO_DEFAULT, "str"),
                ("final_handoff", POS_OR_KW, _NO_DEFAULT, "HandoffDocumentDTO"),
                ("ledger_patch", POS_OR_KW, None, "StrategicLedgerDTO | None"),
            ),
            "Path",
        ),
    },
    TrajectoryLoggerPort: {
        "backfill_turn_outcomes": (
            True,
            (
                ("game_id", POS_OR_KW, _NO_DEFAULT, "str"),
                ("current_turn", POS_OR_KW, _NO_DEFAULT, "int"),
                ("survival_snapshot", POS_OR_KW, _NO_DEFAULT, "Sequence[UnitSurvivalSnapshotDTO]"),
            ),
            "int",
        ),
        "log_tier2_trace": (
            True,
            (("trace", POS_OR_KW, _NO_DEFAULT, "Tier2TraceRecordDTO"),),
            "str",
        ),
        "enter_tier3_inflight": (
            True,
            (("marker", POS_OR_KW, _NO_DEFAULT, "Tier3InFlightMarkerDTO"),),
            "Tier3InFlightMarkerDTO | None",
        ),
        "clear_tier3_inflight": (
            True,
            (
                ("game_id", POS_OR_KW, _NO_DEFAULT, "str"),
                ("turn_number", POS_OR_KW, _NO_DEFAULT, "int"),
            ),
            "None",
        ),
        "persist_tier3_run": (
            True,
            (
                ("game_id", POS_OR_KW, _NO_DEFAULT, "str"),
                ("turn_number", POS_OR_KW, _NO_DEFAULT, "int"),
                ("step_details", POS_OR_KW, _NO_DEFAULT, "Sequence[dict[str, Any]]"),
                ("jev_samples", POS_OR_KW, _NO_DEFAULT, "Sequence[JevStepTrajectoryDTO]"),
            ),
            "str",
        ),
        "log_human_override": (
            True,
            (
                ("game_id", POS_OR_KW, _NO_DEFAULT, "str"),
                ("turn_number", POS_OR_KW, _NO_DEFAULT, "int"),
                ("target_record_ids", POS_OR_KW, _NO_DEFAULT, "Sequence[str]"),
                ("override_reason", POS_OR_KW, _NO_DEFAULT, "str"),
                ("replacement_summary", POS_OR_KW, _NO_DEFAULT, "str"),
            ),
            "None",
        ),
    },
    ModelFactoryPort: {
        "generate_step": (
            True,
            (
                ("role", POS_OR_KW, _NO_DEFAULT, "Literal['TIER1_ADVISOR', 'TIER2_CHIEF']"),
                ("static_prefix_blocks", POS_OR_KW, _NO_DEFAULT, "Sequence[str]"),
                ("memory_block", POS_OR_KW, _NO_DEFAULT, "str"),
                ("messages", POS_OR_KW, _NO_DEFAULT, "Sequence[GraphMessageRecordDTO]"),
                ("tools", POS_OR_KW, _NO_DEFAULT, "Sequence[ToolSpecDTO]"),
                ("workspace_scope", KW_ONLY, _NO_DEFAULT, "str"),
                ("task_id", KW_ONLY, _NO_DEFAULT, "str"),
                ("timeout_sec", KW_ONLY, None, "float | None"),
            ),
            "ModelStepOutcomeDTO",
        ),
        "evaluate_kev": (
            True,
            (("request", POS_OR_KW, _NO_DEFAULT, "KevEvalRequestDTO"),),
            "KevEvalResultDTO",
        ),
        "switch_role_model": (
            False,
            (
                ("role", POS_OR_KW, _NO_DEFAULT, "M4ModelRoleEnum"),
                ("target_spec", POS_OR_KW, _NO_DEFAULT, "str"),
                ("validate_env", KW_ONLY, True, "bool"),
            ),
            "RouteTargetDTO",
        ),
        "get_routing_snapshot": (False, (), "dict[M4ModelRoleEnum, RouteTargetDTO]"),
        "aclose": (True, (), "None"),
    },
    ShortCodeResolverPort: {
        "resolve_entity": (
            False,
            (
                ("ref", POS_OR_KW, _NO_DEFAULT, "str | int"),
                ("expected_kind", POS_OR_KW, "ANY", "Literal['UNIT', 'CITY', 'PLAYER', 'ANY']"),
            ),
            "ShortCodeEntryDTO | None",
        ),
        "format_index_markdown": (False, (), "str"),
    },
    DeterministicGamePort: {
        "sync_turn_context": (
            True,
            (("game_id_override", POS_OR_KW, None, "str | None"),),
            "TurnSyncContextDTO",
        ),
        "get_tactical_candidates": (
            True,
            (
                ("unit_ref", POS_OR_KW, _NO_DEFAULT, "str | int"),
                ("target_coords", KW_ONLY, (), "Sequence[tuple[int, int]]"),
            ),
            "UnitTacticalSnapshotDTO",
        ),
        "execute_command": (
            True,
            (("command", POS_OR_KW, _NO_DEFAULT, "AtomicGameCommandDTO"),),
            "CommandExecReceiptDTO",
        ),
        "scan_turn_blockers": (True, (), "list[TurnBlockerSummaryDTO]"),
        "end_turn_and_wait_sync": (
            True,
            (
                ("after_turn_seq", POS_OR_KW, _NO_DEFAULT, "int | None"),
                ("auto_skip_ready_units", KW_ONLY, True, "bool"),
                ("wait_timeout_sec", KW_ONLY, 60.0, "float"),
            ),
            "TailSyncOutcomeDTO",
        ),
        "aclose": (True, (), "None"),
    },
    AgentReadOnlyToolsPort: {
        "list_tool_specs": (
            False,
            (("role", POS_OR_KW, _NO_DEFAULT, "Literal['TIER1_ADVISOR', 'TIER2_CHIEF']"),),
            "list[ToolSpecDTO]",
        ),
        "invoke_tool": (
            True,
            (
                ("role", POS_OR_KW, _NO_DEFAULT, "Literal['TIER1_ADVISOR', 'TIER2_CHIEF']"),
                ("tool_call", POS_OR_KW, _NO_DEFAULT, "ToolCallDTO"),
                ("game_id", KW_ONLY, _NO_DEFAULT, "str"),
                ("turn_number", KW_ONLY, _NO_DEFAULT, "int"),
            ),
            "ReadOnlyToolResultDTO",
        ),
    },
    AgentGraphBuilderPort: {
        "build_turn_graph": (
            False,
            (
                ("game_port", KW_ONLY, _NO_DEFAULT, "DeterministicGamePort"),
                ("readonly_tools_port", KW_ONLY, _NO_DEFAULT, "AgentReadOnlyToolsPort"),
                ("shortcode_port", KW_ONLY, _NO_DEFAULT, "ShortCodeResolverPort"),
                ("model_port", KW_ONLY, _NO_DEFAULT, "ModelFactoryPort"),
                ("handoff_port", KW_ONLY, _NO_DEFAULT, "HandoffStorePort"),
                ("trajectory_port", KW_ONLY, _NO_DEFAULT, "TrajectoryLoggerPort"),
                ("runtime_ctrl_port", KW_ONLY, _NO_DEFAULT, "RuntimeControlPort"),
                ("event_sink_port", KW_ONLY, _NO_DEFAULT, "OrchestratorEventSinkPort"),
                ("checkpointer", KW_ONLY, _NO_DEFAULT, "BaseCheckpointSaver"),
            ),
            "CompiledStateGraph",
        ),
    },
    LlmCancelScopePort: {
        "cancel": (
            False,
            (("reason", POS_OR_KW, "URGENT_HUMAN_INTERJECTION", "str"),),
            "None",
        ),
    },
    RuntimeControlPort: {
        "get_autonomy_mode": (False, (), "AutonomyModeEnum"),
        "get_delegation_goal": (False, (), "PlayerDelegationDTO | None"),
        "peek_interjection": (False, (), "UrgentInterjectionDTO | None"),
        "consume_interjection": (False, (), "UrgentInterjectionDTO | None"),
        "bind_llm_cancel_scope": (
            False,
            (("scope", POS_OR_KW, _NO_DEFAULT, "LlmCancelScopePort | None"),),
            "None",
        ),
    },
    OrchestratorEventSinkPort: {
        "emit_event": (
            True,
            (("event", POS_OR_KW, _NO_DEFAULT, "OrchestratorEventDTO"),),
            "None",
        ),
    },
    ControlPlaneFacadePort: {
        "start_or_resume_session": (
            True,
            (
                ("delegation", KW_ONLY, None, "PlayerDelegationDTO | None"),
                ("resume_thread_id", KW_ONLY, None, "str | None"),
            ),
            "SessionStatusDTO",
        ),
        "update_delegation": (
            True,
            (
                ("delegation", POS_OR_KW, _NO_DEFAULT, "PlayerDelegationDTO | None"),
                ("interrupt_current_turn", KW_ONLY, False, "bool"),
            ),
            "SessionStatusDTO",
        ),
        "pause_session": (True, (), "SessionStatusDTO"),
        "stop_session": (True, (), "None"),
        "submit_gate_reply": (
            True,
            (("reply", POS_OR_KW, _NO_DEFAULT, "HumanGateReplyDTO"),),
            "SessionStatusDTO",
        ),
        "set_autonomy_mode": (
            False,
            (("mode", POS_OR_KW, _NO_DEFAULT, "AutonomyModeEnum"),),
            "AutonomyModeEnum",
        ),
        "submit_urgent_interjection": (
            True,
            (("text", POS_OR_KW, _NO_DEFAULT, "str"),),
            "UrgentInterjectionDTO",
        ),
        "switch_role_model": (
            False,
            (
                ("role", POS_OR_KW, _NO_DEFAULT, "M4ModelRoleEnum"),
                ("target_spec", POS_OR_KW, _NO_DEFAULT, "str"),
            ),
            "RouteTargetDTO",
        ),
        "get_session_status": (False, (), "SessionStatusDTO"),
        "subscribe_events": (False, (), "AsyncIterator[OrchestratorEventDTO]"),
    },
}


# =============================================================================
# 一、 AC-07：导出一致性、回调委托、12 个 Protocol 签名与结构化运行期检查
# =============================================================================


def test_orchestrator_package_reexports_all_ports_symbols_identically() -> None:
    """AC-07：核验 `orchestrator.__all__` 与 `orchestrator.ports.__all__` 零重复且对象严格同一。"""
    ports_all = ports_mod.__all__
    pkg_all = orchestrator_pkg.__all__

    assert len(ports_all) == len(set(ports_all)), "ports.__all__ 存在重复导出项"
    assert len(pkg_all) == len(set(pkg_all)), "orchestrator.__all__ 存在重复导出项"
    assert set(pkg_all) == set(ports_all), "orchestrator.__all__ 必须完整重导出 ports.__all__"

    for symbol in ports_all:
        assert getattr(orchestrator_pkg, symbol) is getattr(ports_mod, symbol), (
            f"符号 {symbol} 在 orchestrator 与 orchestrator.ports 中对象不一致"
        )


def test_callback_delegate_type_aliases_exported() -> None:
    """AC-07：核验 3 个跨边界回调委托类型别名的完整参数与返回类型签名精确对齐 §5.1。"""
    # 1. StreamEventCallback == Callable[[StreamEvent], Awaitable[None]]
    assert get_origin(StreamEventCallback) is Callable
    stream_params, stream_ret = get_args(StreamEventCallback)
    assert stream_params == [StreamEvent]
    assert get_origin(stream_ret) is Awaitable
    assert get_args(stream_ret) in {(None,), (type(None),)}

    # 2. EventSubscriberStream == Callable[[], AsyncIterator[OrchestratorEventDTO]]
    assert get_origin(EventSubscriberStream) is Callable
    sub_params, sub_ret = get_args(EventSubscriberStream)
    assert sub_params == []
    assert get_origin(sub_ret) is AsyncIterator
    assert get_args(sub_ret) == (OrchestratorEventDTO,)

    # 3. LlmCancelTrigger == Callable[[str], None]
    assert get_origin(LlmCancelTrigger) is Callable
    cancel_params, cancel_ret = get_args(LlmCancelTrigger)
    assert cancel_params == [str]
    assert cancel_ret in {None, type(None)}


def test_all_twelve_protocols_are_runtime_checkable() -> None:
    """AC-07：核验全部 12 个跨包端口均为 `@runtime_checkable` `Protocol`。"""
    assert len(ALL_TWELVE_PORTS) == 12
    for port_cls in ALL_TWELVE_PORTS:
        assert getattr(port_cls, "_is_protocol", False) is True, (
            f"{port_cls.__name__} 必须继承 typing.Protocol"
        )
        assert getattr(port_cls, "_is_runtime_protocol", False) is True, (
            f"{port_cls.__name__} 必须标记 @runtime_checkable"
        )


def _normalize_annotation(annotation: Any) -> str:
    """将注解文本归一化（统一单引号与空白），便于稳定比对 `from __future__ import annotations` 签名。"""
    text = str(annotation).strip()
    return text.replace('"', "'")


def test_all_twelve_protocol_signatures_match_interface_spec() -> None:
    """AC-07：使用 `inspect.signature` 与 `inspect.iscoroutinefunction` 逐方法核验全部 12 个端口签名。"""
    assert set(EXPECTED_PORT_SIGNATURES.keys()) == set(ALL_TWELVE_PORTS)

    for port_cls, expected_methods in EXPECTED_PORT_SIGNATURES.items():
        # 核验端口本身声明的全部公开方法（不含 property 与 dunder）
        actual_methods = {
            name
            for name, member in port_cls.__dict__.items()
            if not name.startswith("_") and callable(member)
        }
        assert actual_methods == set(expected_methods.keys()), (
            f"{port_cls.__name__} 方法集不匹配: actual={sorted(actual_methods)}, "
            f"expected={sorted(expected_methods.keys())}"
        )

        for method_name, (
            expected_async,
            expected_params,
            expected_return,
        ) in expected_methods.items():
            func = port_cls.__dict__[method_name]
            assert inspect.iscoroutinefunction(func) is expected_async, (
                f"{port_cls.__name__}.{method_name} 异步协程标注不匹配: "
                f"expected_async={expected_async}"
            )
            sig = inspect.signature(func)
            params = list(sig.parameters.values())
            assert params and params[0].name == "self", (
                f"{port_cls.__name__}.{method_name} 首个形参必须为 self"
            )
            actual_params = tuple(
                (p.name, p.kind, p.default, _normalize_annotation(p.annotation))
                for p in params[1:]
            )
            assert actual_params == expected_params, (
                f"{port_cls.__name__}.{method_name} 参数签名不匹配:\n"
                f"  actual  ={actual_params}\n"
                f"  expected={expected_params}"
            )
            actual_return = _normalize_annotation(sig.return_annotation)
            assert actual_return == expected_return, (
                f"{port_cls.__name__}.{method_name} 返回类型注解不匹配:\n"
                f"  actual  ={actual_return!r}\n"
                f"  expected={expected_return!r}"
            )

    # 额外核验 LlmCancelScopePort 的两个只读属性及其返回注解
    is_cancelled_prop = LlmCancelScopePort.__dict__["is_cancelled"]
    cancel_reason_prop = LlmCancelScopePort.__dict__["cancel_reason"]
    assert isinstance(is_cancelled_prop, property) and is_cancelled_prop.fget is not None
    assert isinstance(cancel_reason_prop, property) and cancel_reason_prop.fget is not None
    assert (
        _normalize_annotation(inspect.signature(is_cancelled_prop.fget).return_annotation)
        == "bool"
    )
    assert (
        _normalize_annotation(inspect.signature(cancel_reason_prop.fget).return_annotation)
        == "str | None"
    )


def test_protocol_redlines_and_sync01_additions() -> None:
    """AC-07：专项核验决策 5 零授权形参红线及 M4-SYNC-01 增补方法。"""
    # 红线 1：DeterministicGamePort.execute_command 仅接收 (self, command)，绝不含授权形参
    exec_sig = inspect.signature(DeterministicGamePort.execute_command)
    param_names = list(exec_sig.parameters.keys())
    assert param_names == ["self", "command"]
    assert all("grant" not in name.lower() for name in param_names)

    # 红线 2：TrajectoryLoggerPort 必含在途标记双方法
    assert hasattr(TrajectoryLoggerPort, "enter_tier3_inflight")
    assert hasattr(TrajectoryLoggerPort, "clear_tier3_inflight")
    assert inspect.iscoroutinefunction(TrajectoryLoggerPort.enter_tier3_inflight)
    assert inspect.iscoroutinefunction(TrajectoryLoggerPort.clear_tier3_inflight)

    # 红线 3：ControlPlaneFacadePort 必含 update_delegation(..., *, interrupt_current_turn=False)
    upd_sig = inspect.signature(ControlPlaneFacadePort.update_delegation)
    assert list(upd_sig.parameters.keys()) == ["self", "delegation", "interrupt_current_turn"]
    ict_param = upd_sig.parameters["interrupt_current_turn"]
    assert ict_param.kind == KW_ONLY
    assert ict_param.default is False


def test_all_twelve_protocols_runtime_isinstance_positive_and_negative() -> None:
    """AC-07：为 12 个 Protocol 构造局部合规桩与残缺桩，验证 `@runtime_checkable` 正负判定。"""
    for port_cls in ALL_TWELVE_PORTS:
        # 提取该 Protocol 声明的所有公开成员（方法与属性）
        members: dict[str, Any] = {}
        for name, val in port_cls.__dict__.items():
            if name.startswith("_"):
                continue
            if isinstance(val, property):
                members[name] = property(lambda self: None)
            elif inspect.iscoroutinefunction(val):
                async def _async_stub(self: Any, *args: Any, **kwargs: Any) -> Any:
                    return None

                members[name] = _async_stub
            elif callable(val):
                def _sync_stub(self: Any, *args: Any, **kwargs: Any) -> Any:
                    return None

                members[name] = _sync_stub

        assert members, f"{port_cls.__name__} 必须至少声明 1 个公开成员"
        compliant_cls = type(f"_Compliant{port_cls.__name__}", (), members)
        compliant_obj = compliant_cls()
        assert isinstance(compliant_obj, port_cls), (
            f"合规局部实现应满足 isinstance(..., {port_cls.__name__})"
        )

        # 逐个移除一个成员，确认残缺实现必然被拦截
        first_member = next(iter(members))
        broken_members = {k: v for k, v in members.items() if k != first_member}
        broken_cls = type(f"_Broken{port_cls.__name__}", (), broken_members)
        broken_obj = broken_cls()
        assert not isinstance(broken_obj, port_cls), (
            f"缺失 {first_member} 的残缺实现不应满足 isinstance(..., {port_cls.__name__})"
        )


# =============================================================================
# 二、 AC-08：跨包统一异常体系、凭证脱敏与深拷贝快照
# =============================================================================


def test_base_orchestrator_error_validation_and_deepcopy_isolation() -> None:
    """AC-08：核验 `Civ5OrchestratorError` 空 `code` 拦截与 `to_dict()` 深拷贝隔离。"""
    for invalid_code in ("", "   ", "\t\n"):
        with pytest.raises(ValueError, match="code"):
            Civ5OrchestratorError(invalid_code, "失败")

    with pytest.raises(ValueError, match="code"):
        Civ5OrchestratorError(123, "失败")  # type: ignore[arg-type]

    with pytest.raises(TypeError, match="details"):
        Civ5OrchestratorError("ERR_TEST", "失败", details=["not-a-mapping"])  # type: ignore[arg-type]

    origin_details: dict[str, Any] = {"nested": {"step": 1}, "items": ["a", "b"]}
    exc = Civ5OrchestratorError(
        "  ORCH_STEP_FAILED  ",
        "步骤执行失败",
        retryable=True,
        details=origin_details,
    )
    assert exc.code == "ORCH_STEP_FAILED"
    assert exc.retryable is True

    # 修改外部原始字典不影响异常内部 details
    origin_details["nested"]["step"] = 999
    origin_details["items"].append("mutated")
    assert exc.details["nested"]["step"] == 1
    assert exc.details["items"] == ["a", "b"]

    # 修改 exc.details 返回的深拷贝属性副本不影响异常内部状态
    details_view = exc.details
    details_view["nested"]["step"] = 888
    details_view["items"].append("view-mutated")
    assert exc.details["nested"]["step"] == 1
    assert exc.details["items"] == ["a", "b"]

    # 校验基类核心属性全部只读，阻断构造后写入明文凭证绕过脱敏
    for attr_name in ("code", "message", "retryable", "details"):
        with pytest.raises(AttributeError):
            setattr(exc, attr_name, "sk-tampered1234567890")

    # 修改 to_dict() 返回值不影响异常内部 details
    snapshot = exc.to_dict()
    assert snapshot["error_type"] == "Civ5OrchestratorError"
    assert snapshot["code"] == "ORCH_STEP_FAILED"
    assert snapshot["retryable"] is True
    snapshot["details"]["nested"]["step"] = 777
    snapshot["details"]["items"].append("hacked")
    assert exc.details["nested"]["step"] == 1
    assert exc.details["items"] == ["a", "b"]


def test_orchestrator_error_redacts_pydantic_models_and_non_deepcopyable_objects() -> None:
    """AC-08：核验 `details` 中的 Pydantic `BaseModel`、`Path`、`bytes` 与不可深拷贝对象均递归脱敏且可 JSON 序列化。"""
    secret = "MODEL_EMBEDDED_SECRET_888"

    class _NonDeepCopyableObj:
        """故意禁用深拷贝且文本表示含明文凭证的诊断对象。"""

        def __deepcopy__(self, memo: Any) -> Any:
            raise TypeError("不允许深拷贝")

        def __repr__(self) -> str:
            return f"<Conn token=sk-noncopysecret12345 raw={secret}>"

    nested_model = GameAdapterFaultDTO(
        code="INNER_FAULT",
        message=f"内部模型消息 Bearer innerbearertoken123 {secret}",
        tool_name="move_unit",
        retryable=True,
        confirmation_sent=False,
        details={"api_key": "direct-model-key", "trace": f"sk-modelsecret999999"},
    )
    exc = Civ5OrchestratorError(
        "DETAIL_COMPLEX_ERR",
        "复杂上下文异常",
        details={
            "fault_model": nested_model,
            "path": Path(f"/tmp/{secret}/map.png"),
            "raw_bytes": f"Bearer bytesbearertoken999 {secret}".encode("utf-8"),
            "non_copyable": _NonDeepCopyableObj(),
        },
        secret_values=[secret],
    )

    snapshot = exc.to_dict()
    # 必须 100% 可 JSON 序列化，且 nested_model 已转为普通 dict 而非裸 BaseModel
    dumped_json = json.dumps(snapshot, ensure_ascii=False)
    assert isinstance(snapshot["details"]["fault_model"], dict)
    assert snapshot["details"]["fault_model"]["details"]["api_key"] == REDACTED_PLACEHOLDER
    for leaked in (
        secret,
        "innerbearertoken123",
        "direct-model-key",
        "sk-modelsecret999999",
        "bytesbearertoken999",
        "sk-noncopysecret12345",
    ):
        assert leaked not in dumped_json, f"复杂上下文脱敏失败，检测到明文泄露: {leaked}"
        assert leaked not in repr(exc.details), f"details 属性存在明文泄露: {leaked}"


def test_orchestrator_error_redacts_sensitive_keys_after_type_normalization_and_survives_broken_diag_objects() -> None:
    """AC-08：核验敏感键经类型转换（`bytes`/`bytearray`/`Path`/模型字段）不泄漏明文，且损坏诊断对象不破坏异常构造。"""
    from pydantic import BaseModel, field_serializer

    class _BytesCredModel(BaseModel):
        """包含 `bytes` 敏感字段的局部 Pydantic 测试模型。"""

        api_key: bytes
        token_path: Path

    class _BrokenSerializerModel(BaseModel):
        """序列化器必定抛 `RuntimeError` 的 Pydantic 测试模型。"""

        label: str

        @field_serializer("label")
        def _boom(self, _value: str) -> str:
            raise RuntimeError("serializer boom")

    class _BrokenReprObj:
        """`__repr__` 必定抛 `RuntimeError` 的自定义诊断对象。"""

        def __repr__(self) -> str:
            raise RuntimeError("repr boom")

    class _OpaqueValueModel(BaseModel):
        """用于测试敏感键直接包裹 Pydantic 模型的普通字段模型。"""

        value: str
        nested: dict[str, str]

    # 1. 敏感键对应 bytes / bytearray / Path / 嵌套映射 / 映射列表 / 嵌套 Pydantic 模型
    exc = Civ5OrchestratorError(
        "SENSITIVE_NORMALIZED",
        "敏感键类型转换测试",
        details={
            "api_key": b"opaque-credential-42",
            "secret": bytearray(b"opaque-bytearray-99"),
            "access_token": Path("/secure/opaque-path-token"),
            "nested_cred_model": _BytesCredModel(
                api_key=b"model-opaque-bytes-77",
                token_path=Path("/secure/model-path-token-88"),
            ),
            "api_key_map": {"value": "nested-map-credential-11", "inner": {"raw": "deep-map-cred-12"}},
            "secret_list": [{"value": "list-map-credential-22"}],
            "credential": _OpaqueValueModel(
                value="wrapped-model-credential-33",
                nested={"part": "wrapped-model-nested-34"},
            ),
            "broken_model": _BrokenSerializerModel(label="x"),
            "broken_repr": _BrokenReprObj(),
        },
    )
    assert exc.details["api_key"] == REDACTED_PLACEHOLDER
    assert exc.details["secret"] == REDACTED_PLACEHOLDER
    assert exc.details["access_token"] == REDACTED_PLACEHOLDER
    assert exc.details["nested_cred_model"]["api_key"] == REDACTED_PLACEHOLDER
    assert exc.details["nested_cred_model"]["token_path"] == REDACTED_PLACEHOLDER
    assert exc.details["api_key_map"]["value"] == REDACTED_PLACEHOLDER
    assert exc.details["api_key_map"]["inner"]["raw"] == REDACTED_PLACEHOLDER
    assert exc.details["secret_list"][0]["value"] == REDACTED_PLACEHOLDER
    assert exc.details["credential"]["value"] == REDACTED_PLACEHOLDER
    assert exc.details["credential"]["nested"]["part"] == REDACTED_PLACEHOLDER
    assert exc.details["broken_model"] == "<unserializable:_BrokenSerializerModel>"
    assert exc.details["broken_repr"] == "<unreprable:_BrokenReprObj>"

    snap_json = json.dumps(exc.to_dict(), ensure_ascii=False)
    for leaked in (
        "opaque-credential-42",
        "opaque-bytearray-99",
        "opaque-path-token",
        "model-opaque-bytes-77",
        "model-path-token-88",
        "nested-map-credential-11",
        "deep-map-cred-12",
        "list-map-credential-22",
        "wrapped-model-credential-33",
        "wrapped-model-nested-34",
    ):
        assert leaked not in snap_json
        assert leaked not in repr(exc.details)

    # 2. GameAdapterFaultError.fault.details 中的敏感键非字符串值与嵌套映射同样一致遮蔽
    fault_dto = GameAdapterFaultDTO(
        code="MCP_FAULT",
        message="适配器故障",
        details={
            "api_key": b"fault-opaque-bytes-55",
            "token": Path("/secure/fault-token-path"),
            "secret": {"value": "fault-map-secret-66"},
            "credential": [{"value": "fault-list-secret-67"}],
        },
    )
    fault_exc = GameAdapterFaultError(fault_dto)
    assert fault_exc.fault.details["api_key"] == REDACTED_PLACEHOLDER
    assert fault_exc.fault.details["token"] == REDACTED_PLACEHOLDER
    assert fault_exc.fault.details["secret"]["value"] == REDACTED_PLACEHOLDER
    assert fault_exc.fault.details["credential"][0]["value"] == REDACTED_PLACEHOLDER
    assert fault_exc.details["api_key"] == REDACTED_PLACEHOLDER
    assert fault_exc.details["token"] == REDACTED_PLACEHOLDER
    assert fault_exc.details["secret"]["value"] == REDACTED_PLACEHOLDER
    assert fault_exc.details["credential"][0]["value"] == REDACTED_PLACEHOLDER
    fault_json = json.dumps(fault_exc.to_dict(), ensure_ascii=False)
    for leaked in (
        "fault-opaque-bytes-55",
        "fault-token-path",
        "fault-map-secret-66",
        "fault-list-secret-67",
    ):
        assert leaked not in fault_json
        assert leaked not in repr(fault_exc.fault.details)


def test_orchestrator_error_redacts_secrets_in_message_details_and_nested_containers() -> None:
    """AC-08：核验 `sk-...`、`Bearer ...`、`api_key=...` 与运行期明文在所有输出面 100% 脱敏。"""
    runtime_secret = "CIV5_TOP_SECRET_TOKEN_98765"
    sk_secret = "sk-proj-1234567890abcdef"
    bearer_secret = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    inline_key = "plain_key_value_xyz"

    raw_message = (
        f"调用失败: key={sk_secret}, header=Bearer {bearer_secret}, "
        f"api_key={inline_key}, runtime={runtime_secret}"
    )
    raw_details: dict[str, Any] = {
        "nested_dict": {
            "authorization": f"Bearer {bearer_secret}",
            "api_key": "raw-direct-secret-value",
            "note": f"泄漏点 {runtime_secret}",
        },
        "nested_list": [sk_secret, (f"api_key={inline_key}", runtime_secret)],
        "nested_set": {sk_secret},
    }

    exc = Civ5OrchestratorError(
        "INFRA_AUTH_ERR",
        raw_message,
        retryable=False,
        details=raw_details,
        secret_values=[runtime_secret],
    )

    serialized = f"{exc.message}\n{exc!s}\n{exc.details!r}\n{exc.to_dict()!r}"
    for leaked in (runtime_secret, sk_secret, bearer_secret, inline_key, "raw-direct-secret-value"):
        assert leaked not in serialized, f"检测到明文凭证泄露: {leaked}"
    assert REDACTED_PLACEHOLDER in exc.message
    assert exc.details["nested_dict"]["api_key"] == REDACTED_PLACEHOLDER

    # 校验单字符串误传 secret_values 不会被拆成单字符破坏全文
    single_secret_out = redact_orchestrator_secrets(
        "hello secret_xyz world",
        secret_values="secret_xyz",  # type: ignore[arg-type]
    )
    assert single_secret_out == f"hello {REDACTED_PLACEHOLDER} world"

    # 校验循环引用 details 不触发无限递归
    cyclic: dict[str, Any] = {"msg": sk_secret}
    cyclic["self"] = cyclic
    cyclic_exc = Civ5OrchestratorError("CYCLIC_ERR", "循环测试", details=cyclic)
    assert cyclic_exc.details["msg"] == REDACTED_PLACEHOLDER
    assert cyclic_exc.details["self"] == "<circular_ref>"


def test_orchestrator_error_subclasses_properties_and_redaction() -> None:
    """AC-08：核验 4 个跨包异常子类的专属属性、脱敏行为与 `to_dict()` 输出。"""
    secret = "MY_LIVE_MCP_CREDENTIAL_42"

    # 1. GameAdapterFaultError
    fault_dto = GameAdapterFaultDTO(
        code="MCP_TIMEOUT",
        message=f"二次确认发令后超时 Bearer abcdefgh12345678 {secret}",
        tool_name="end_turn",
        retryable=True,
        confirmation_sent=True,
        details={"raw_err": f"sk-1234567890abcdef {secret}"},
    )
    fault_exc = GameAdapterFaultError(fault_dto, secret_values=[secret])
    assert isinstance(fault_exc, Civ5OrchestratorError)
    assert fault_exc.confirmation_sent is True
    assert fault_exc.fault.confirmation_sent is True
    assert fault_exc.fault.code == "MCP_TIMEOUT"
    assert secret not in fault_exc.fault.message
    assert secret not in str(fault_exc)
    assert "sk-1234567890abcdef" not in str(fault_exc.to_dict())
    assert "abcdefgh12345678" not in fault_exc.fault.message
    assert fault_exc.to_dict()["confirmation_sent"] is True

    # 修改 fault_exc.fault 返回的副本不影响内部 _fault，且公开属性只读
    fault_copy = fault_exc.fault
    fault_copy.details["tampered"] = True
    assert "tampered" not in fault_exc.fault.details
    with pytest.raises(AttributeError):
        fault_exc.fault = fault_dto  # type: ignore[misc]
    with pytest.raises(AttributeError):
        fault_exc.confirmation_sent = False  # type: ignore[misc]

    # 2. MediaAssetNotFoundError
    media_exc = MediaAssetNotFoundError(
        "img_turn3_01",
        details={"path_hint": f"api_key={secret}"},
        secret_values=[secret],
    )
    assert isinstance(media_exc, Civ5OrchestratorError)
    assert media_exc.image_ref_id == "img_turn3_01"
    assert media_exc.to_dict()["image_ref_id"] == "img_turn3_01"
    assert secret not in str(media_exc.to_dict())
    with pytest.raises(AttributeError):
        media_exc.image_ref_id = "sk-tampered1234567890"  # type: ignore[misc]

    with pytest.raises(ValueError, match="image_ref_id"):
        MediaAssetNotFoundError("   ")

    # 3. GateInterruptMismatchError
    gate_exc = GateInterruptMismatchError(
        expected_interrupt_id="gate_turn1_001",
        received_interrupt_id="gate_turn1_stale",
    )
    assert isinstance(gate_exc, Civ5OrchestratorError)
    assert gate_exc.expected_interrupt_id == "gate_turn1_001"
    assert gate_exc.received_interrupt_id == "gate_turn1_stale"
    gate_dict = gate_exc.to_dict()
    assert gate_dict["expected_interrupt_id"] == "gate_turn1_001"
    assert gate_dict["received_interrupt_id"] == "gate_turn1_stale"
    with pytest.raises(AttributeError):
        gate_exc.expected_interrupt_id = "sk-tampered1234567890"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        gate_exc.received_interrupt_id = "sk-tampered1234567890"  # type: ignore[misc]

    # 4. OrchestratorConfigError
    cfg_exc = OrchestratorConfigError(
        f"无效配置: sk-configsecret123456",
    )
    assert isinstance(cfg_exc, Civ5OrchestratorError)
    assert cfg_exc.code == "ORCHESTRATOR_CONFIG_INVALID"
    assert cfg_exc.retryable is False
    assert "sk-configsecret123456" not in str(cfg_exc)
    assert REDACTED_PLACEHOLDER in cfg_exc.message


# =============================================================================
# 三、 AC-09：真实 `langgraph` + `AsyncSqliteSaver` 磁盘持久化、崩溃恢复与清理冒烟
# =============================================================================


class _SmokeGraphState(TypedDict):
    """AC-09 冒烟测试专用最小状态图类型。"""

    turn_label: str
    draft_summary: str
    gate_reply: dict[str, Any] | None
    final_status: str


def _build_smoke_graph(checkpointer: Any) -> Any:
    """构造含确定性前驱节点、唯一 `interrupt()` 闸门节点与终态汇总节点的最小测试图。"""
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import interrupt

    def prepare_node(state: _SmokeGraphState) -> dict[str, Any]:
        """确定性前驱节点：生成待审批草案摘要。"""
        return {"draft_summary": f"prepared:{state['turn_label']}"}

    def human_gate_node(state: _SmokeGraphState) -> dict[str, Any]:
        """唯一人类闸门节点：触发 `interrupt()` 挂起并等待 `Command(resume=...)` 批复。"""
        reply = interrupt(
            {
                "interrupt_id": f"gate:{state['turn_label']}",
                "draft_summary": state["draft_summary"],
            }
        )
        return {"gate_reply": dict(reply)}

    def finalize_node(state: _SmokeGraphState) -> dict[str, Any]:
        """确定性终态节点：融合批复产出终态结果。"""
        reply = state["gate_reply"] or {}
        action = reply.get("action", "UNKNOWN")
        return {"final_status": f"DONE:{state['turn_label']}:{action}"}

    builder = StateGraph(_SmokeGraphState)
    builder.add_node("prepare", prepare_node)
    builder.add_node("human_gate", human_gate_node)
    builder.add_node("finalize", finalize_node)
    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", "human_gate")
    builder.add_edge("human_gate", "finalize")
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer)


@pytest.mark.asyncio
async def test_real_async_sqlite_saver_persistence_crash_recovery_resume_and_cleanup(
    tmp_path: Path,
) -> None:
    """AC-09：真实磁盘 `AsyncSqliteSaver` 挂起落盘、跨实例崩溃恢复、`Command(resume)` 与 `adelete_thread` 隔离清理。"""
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
    from langgraph.types import Command

    db_path = tmp_path / "m4c0_checkpoints.sqlite"
    thread_1_id = "smoke_game:turn_1"
    thread_2_id = "smoke_game:turn_2"
    cfg_t1 = {"configurable": {"thread_id": thread_1_id}}
    cfg_t2 = {"configurable": {"thread_id": thread_2_id}}

    # 步骤 1（挂起落盘）：首个 Saver 实例运行至 interrupt() 挂起并关闭上下文
    async with AsyncSqliteSaver.from_conn_string(str(db_path)) as saver_1:
        graph_1 = _build_smoke_graph(saver_1)
        result_1 = await graph_1.ainvoke(
            {
                "turn_label": "turn_1",
                "draft_summary": "",
                "gate_reply": None,
                "final_status": "",
            },
            config=cfg_t1,
        )
        assert "__interrupt__" in result_1
        interrupts_1 = result_1["__interrupt__"]
        assert len(interrupts_1) == 1
        assert interrupts_1[0].value == {
            "interrupt_id": "gate:turn_1",
            "draft_summary": "prepared:turn_1",
        }

    assert db_path.is_file(), "SQLite Checkpointer 文件未落盘"
    assert db_path.stat().st_size > 0, "SQLite Checkpointer 文件为空"

    # 步骤 2（模拟进程重启）& 步骤 3（Command(resume=...) 续跑完结）& 步骤 4（多 thread 隔离与清理）
    async with AsyncSqliteSaver.from_conn_string(str(db_path)) as saver_2:
        graph_2 = _build_smoke_graph(saver_2)

        # 验证跨实例读取挂起检查点与 interrupt 载荷
        restored_state = await graph_2.aget_state(cfg_t1)
        assert restored_state.values["draft_summary"] == "prepared:turn_1"
        assert "human_gate" in restored_state.next
        assert restored_state.tasks
        assert restored_state.tasks[0].interrupts
        assert restored_state.tasks[0].interrupts[0].value == {
            "interrupt_id": "gate:turn_1",
            "draft_summary": "prepared:turn_1",
        }

        # 使用 Command(resume=...) 唤醒新图实例并抵达 END
        resumed_result = await graph_2.ainvoke(
            Command(resume={"action": "APPROVE", "note": "批准执行"}),
            config=cfg_t1,
        )
        assert "__interrupt__" not in resumed_result
        assert resumed_result["gate_reply"] == {"action": "APPROVE", "note": "批准执行"}
        assert resumed_result["final_status"] == "DONE:turn_1:APPROVE"

        completed_state = await graph_2.aget_state(cfg_t1)
        assert completed_state.next == ()
        assert completed_state.values["final_status"] == "DONE:turn_1:APPROVE"

        # 写入第二个回合 thread_id = smoke_game:turn_2 的挂起检查点
        result_2 = await graph_2.ainvoke(
            {
                "turn_label": "turn_2",
                "draft_summary": "",
                "gate_reply": None,
                "final_status": "",
            },
            config=cfg_t2,
        )
        assert "__interrupt__" in result_2
        assert result_2["__interrupt__"][0].value["interrupt_id"] == "gate:turn_2"

        # 清理已完结的 turn_1 断点，验证 turn_1 清空且 turn_2 毫发无损
        await saver_2.adelete_thread(thread_1_id)

        deleted_t1 = await graph_2.aget_state(cfg_t1)
        assert not deleted_t1.values
        assert deleted_t1.config.get("configurable", {}).get("checkpoint_id") is None

        intact_t2 = await graph_2.aget_state(cfg_t2)
        assert intact_t2.values["draft_summary"] == "prepared:turn_2"
        assert "human_gate" in intact_t2.next
        assert intact_t2.tasks[0].interrupts[0].value["interrupt_id"] == "gate:turn_2"

    # 步骤 5：确认退出上下文后在 Windows 下无文件锁残留，可直接删除临时 SQLite 文件
    db_path.unlink()
    assert not db_path.exists()


# =============================================================================
# 四、 AC-10：100% 中文 docstring 覆盖率静态抽检
# =============================================================================


def _contains_cjk(text: str | None) -> bool:
    """判断字符串中是否包含至少一个中文字符。"""
    return bool(text) and any("\u4e00" <= ch <= "\u9fff" for ch in text)


def test_orchestrator_ports_and_init_have_full_chinese_docstrings() -> None:
    """AC-10：核验 `orchestrator/ports.py` 与 `orchestrator/__init__.py` 全部公开类、函数与方法 100% 具备中文 docstring。"""
    missing: list[str] = []

    for rel_name in ("__init__.py", "ports.py"):
        file_path = ORCHESTRATOR_DIR / rel_name
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))

        if not _contains_cjk(ast.get_docstring(tree)):
            missing.append(f"{rel_name}:<module>")

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_") and not _contains_cjk(ast.get_docstring(node)):
                    missing.append(f"{rel_name}:{node.name}")
            elif isinstance(node, ast.ClassDef):
                if node.name.startswith("_"):
                    continue
                if not _contains_cjk(ast.get_docstring(node)):
                    missing.append(f"{rel_name}:{node.name}")
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if not item.name.startswith("_") and not _contains_cjk(
                            ast.get_docstring(item)
                        ):
                            missing.append(f"{rel_name}:{node.name}.{item.name}")

    assert not missing, "以下公开符号缺少中文 docstring:\n" + "\n".join(missing)

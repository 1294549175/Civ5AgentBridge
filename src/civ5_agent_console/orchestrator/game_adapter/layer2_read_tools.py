"""为两级顾问提供白名单只读调用，并保留 E7 的构造期扩展入口。

依赖红线
禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
禁止动态导入、直接标准输出及直接依赖 PIL。通道 B 只读，零游戏写入，
不核销确认令牌，不发起签约或状态变更写操作，仅复用既有共享校验、脱敏等只读辅助依赖。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from inspect import iscoroutinefunction
import json
import math
from types import MappingProxyType
from typing import Any, Literal, Protocol
from weakref import WeakKeyDictionary

from jsonschema.validators import validator_for

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.llm import ToolCallDTO, ToolSpecDTO
from civ5_agent_console.schemas.orchestrator import ReadOnlyToolResultDTO

from .layer2_read_catalog import (
    NATIVE_READ_TOOL_NAMES,
    NativeReadDefinition,
    build_native_specs,
    get_native_definition,
)
from .layer2_read_params import ReadParamValidationError, prepare_native_arguments
from .layer2_read_payloads import project_native_result
from .layer2_read_results import (
    ReadToolOutput,
    ReadToolRejected,
    _collect_result_secrets,
    build_fault_result,
    build_rejected_result,
    build_success_result,
)
from .layer2_state import AdapterState, TurnIdentity

ALLOWED_READ_ROLES = ("TIER1_ADVISOR", "TIER2_CHIEF")
ALLOWED_EXTENSION_NAMES = frozenset({"inspect_local_map", "evaluate_diplomatic_deal"})

_SYNC_HINT = "请先调用 sync_turn_context 获取当前回合上下文，再重试。"
_WAIT_TRANSPORT_MARGIN_SEC = 2.0

# 同一状态的只读实例在操作锁内共享过期身份，弱键避免延长状态对象的生命周期。
_OBSERVED_STALE_TURNS: WeakKeyDictionary[AdapterState, TurnIdentity] = WeakKeyDictionary()


class ReadToolExtension(Protocol):
    """声明 E7 处理器的公开规格及其在共享操作锁内的调用方式。"""

    name: str

    def build_spec(self) -> ToolSpecDTO:
        """生成用于列举的工具规格，供调用层在构造时校验和保存。"""
        ...

    async def invoke_in_operation(
        self, state: AdapterState, turn: TurnIdentity, arguments: dict[str, Any],
    ) -> ReadToolOutput:
        """在调用方持锁期间处理原始参数，由扩展负责领域校验和下行约束。"""
        ...


@dataclass(frozen=True, slots=True)
class _RegisteredExtension:
    """保存已校验的规格快照和绑定的处理器，避免重新读取扩展声明。"""

    spec: ToolSpecDTO
    invoke: Callable[[AdapterState, TurnIdentity, dict[str, Any]], Awaitable[ReadToolOutput]]


def _register_extensions(extensions: Sequence[ReadToolExtension]) -> tuple[_RegisteredExtension, ...]:
    """一次核对 E7 名单和规格，按工具名固定列举顺序。"""
    try:
        by_name: dict[str, ReadToolExtension] = {}
        for extension in extensions:
            name = extension.name
            if not isinstance(name, str) or name in NATIVE_READ_TOOL_NAMES or name not in ALLOWED_EXTENSION_NAMES:
                raise ValueError("扩展名称超出 E7 白名单。")
            if name in by_name:
                raise ValueError("E7 扩展名称重复。")
            by_name[name] = extension
        if by_name and by_name.keys() != ALLOWED_EXTENSION_NAMES:
            raise ValueError("E7 扩展必须成对注册。")

        registered = []
        for name, extension in sorted(by_name.items()):
            source = extension.build_spec()
            invoke = extension.invoke_in_operation
            if not isinstance(source, ToolSpecDTO) or source.name != name or not iscoroutinefunction(invoke):
                raise ValueError("E7 扩展规格名称、类型或异步处理器不符合契约。")
            # 重新验证 DTO 并切断与扩展持有的嵌套规格之间的引用。
            spec = ToolSpecDTO.model_validate(deepcopy(source.model_dump()))
            schema = spec.parameters_json_schema
            json.dumps(schema, allow_nan=False)
            validator_for(schema).check_schema(schema)
            registered.append(_RegisteredExtension(spec, invoke))
        return tuple(registered)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("E7 扩展规格或处理器不合法。") from exc


def _call_identity(tool_call: ToolCallDTO) -> tuple[str, str]:
    """在构造回执前验证两端共用的标识，确保无需修剪或替换原值。"""
    if not isinstance(tool_call, ToolCallDTO):
        raise ValueError("tool_call 必须为 ToolCallDTO。")
    call_id, name = getattr(tool_call, "call_id", None), getattr(tool_call, "tool_name", None)
    for value in (call_id, name):
        if not isinstance(value, str) or not value or any(ch.isspace() for ch in value):
            raise ValueError("call_id 和 tool_name 必须为不含空白的非空字符串。")
    return call_id, name


def _clone_native_read_arguments(arguments: Mapping[str, Any], *, max_depth: int = 128) -> dict[str, Any]:
    """在入锁前逐项校验并复制纯 JSON 参数，避免执行调用方的自定义拷贝钩子。

    仅根映射可用只读代理。根深度为 0，深度上限仅约束容器。
    栈只追踪当前路径，既能拒绝环，也能为共享子树的每次出现生成独立副本。
    """
    if type(max_depth) is not int or max_depth < 0:
        raise ValueError("max_depth 必须为非负整数")

    def invalid_payload() -> ReadToolRejected:
        """使用固定文案，避免泄露代理异常、参数键名或原始值。"""
        return ReadToolRejected(
            "INVALID_PAYLOAD", "只读参数必须是纯 JSON 对象。", "请使用字符串键和纯 JSON 值，数值必须有限。",
        )

    if max_depth == 0:
        raise invalid_payload()
    if type(arguments) is dict:
        items = iter(arguments.items())
    elif isinstance(arguments, MappingProxyType):
        try:
            # 代理可包装自定义映射，先在异常边界内完成遍历及键值解包。
            items = iter([(key, value) for key, value in arguments.items()])
        except Exception:
            raise invalid_payload() from None
    else:
        raise invalid_payload()

    result: dict[str, Any] = {}
    active_ids = {id(arguments)}
    # 每帧保留源容器、目标容器和顺序迭代器，栈长即下一个子节点的深度。
    stack: list[tuple[Any, Any, Iterator[tuple[Any, Any]]]] = [(arguments, result, items)]
    while stack:
        source, target, children = stack[-1]
        try:
            key, value = next(children)
        except StopIteration:
            active_ids.remove(id(source))
            stack.pop()
            continue

        if type(target) is dict and type(key) is not str:
            raise invalid_payload()
        kind = type(value)
        if kind is dict or kind is list:
            if len(stack) >= max_depth or id(value) in active_ids:
                raise invalid_payload()
            clone: Any = {} if kind is dict else []
            active_ids.add(id(value))
            stack.append((value, clone, iter(value.items()) if kind is dict else enumerate(value)))
        elif (value is None or kind is bool or kind is int or kind is str
              or (kind is float and math.isfinite(value))):
            clone = value
        else:
            raise invalid_payload()

        if type(target) is list:
            target.append(clone)
        else:
            target[key] = clone
    return result


class ReadOnlyToolOperations:
    """串行执行已授权的读请求并统一回执，观察到回合推进时撤销旧视野。"""

    def __init__(self, state: AdapterState, *, extensions: Sequence[ReadToolExtension] = ()) -> None:
        """绑定共享状态及固定扩展名单，让 E7 无需修改原生调度。

        extensions 为空时暴露 25 项原生只读查询，非空时须成对注册
        inspect_local_map 和 evaluate_diplomatic_deal，构成 27 项工具集。
        """
        if not isinstance(state, AdapterState):
            raise ValueError("state 必须为 AdapterState。")
        self._state = state
        self._extensions = _register_extensions(extensions)

    def list_tool_specs(
        self, role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"],
    ) -> list[ToolSpecDTO]:
        """直接从本地目录生成独立规格，在同步或启动会话之前即可列举。"""
        if role not in ALLOWED_READ_ROLES:
            raise ValueError("角色无权列举只读工具。")
        return build_native_specs() + [item.spec.model_copy(deep=True) for item in self._extensions]

    def _require_turn(self, game_id: str, turn_number: int) -> TurnIdentity:
        """在锁内判断同步和请求身份，同时允许 A 在视野失效后凭原回合身份续等。"""
        try:
            turn = self._state.require_turn()
        except ValueError as exc:
            raise ReadToolRejected("TURN_SYNC_REQUIRED", "当前回合尚未同步或已失效。", _SYNC_HINT) from exc
        stale_turn = _OBSERVED_STALE_TURNS.get(self._state)
        if stale_turn is not None:
            if turn == stale_turn:
                raise ReadToolRejected("TURN_STALE_RESYNC_REQUIRED", "已观察到回合推进。", _SYNC_HINT)
            # 同步发布了不同的回合身份，旧标记已完成隔离作用。
            del _OBSERVED_STALE_TURNS[self._state]
        if game_id != turn.game_id or turn_number != turn.turn_number:
            raise ReadToolRejected("TURN_CONTEXT_MISMATCH", "请求与已同步的局号或回合号不一致。", _SYNC_HINT)
        return turn

    async def _invoke_native(
        self, turn: TurnIdentity, definition: NativeReadDefinition, args: dict[str, Any],
    ) -> ReadToolOutput:
        """以单次传输调用执行目录定义，将回包和回合推进证据交给统一回执层。"""
        native_args = prepare_native_arguments(self._state, definition, args)
        timeout = (
            native_args["timeout_sec"] + _WAIT_TRANSPORT_MARGIN_SEC
            if definition.name == "wait_for_next_turn" else None
        )
        outcome = await self._state.call_tool(
            definition.name, native_args, expected_model=definition.expected_model,
            confirmation_sent=False, timeout_sec=timeout,
        )
        projected = project_native_result(self._state, turn, definition, native_args, outcome)
        return ReadToolOutput(payload=projected.payload, turn_advanced_observed=projected.turn_advanced_observed)

    async def invoke_tool(
        self,
        role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"],
        tool_call: ToolCallDTO,
        *,
        game_id: str,
        turn_number: int,
    ) -> ReadOnlyToolResultDTO:
        """在入锁前验权，并在一次共享操作内完成校验、调用和回合隔离。

        回执前校验 tool_call 类型及非空、无空白的 call_id/tool_name，非法直接抛 ValueError。
        其余业务拒绝与运行时故障均封装为回执，asyncio.CancelledError 透传。
        """
        call_id, name = _call_identity(tool_call)
        secrets: tuple[str, ...] = ()
        try:
            if role not in ALLOWED_READ_ROLES:
                raise ReadToolRejected("INVALID_ROLE", "角色无权调用只读工具。", "请使用一级顾问或二级主策角色。")
            definition = get_native_definition(name)
            extension = next((item for item in self._extensions if item.spec.name == name), None)
            if definition is None and extension is None:
                raise ReadToolRejected("TOOL_NOT_ALLOWED", "工具未在只读白名单中注册。", "请从当前角色的只读清单选择工具。")
            if (not isinstance(game_id, str) or not game_id.strip()
                    or not isinstance(turn_number, int) or isinstance(turn_number, bool) or turn_number < 0):
                raise ReadToolRejected("INVALID_CONTEXT", "局号或回合号不合法。", _SYNC_HINT)
            arguments = getattr(tool_call, "arguments", None)
            if not isinstance(arguments, Mapping):
                raise ReadToolRejected("INVALID_ARGUMENTS", "只读参数必须是映射。", "请传入 JSON 对象。")
            args = _clone_native_read_arguments(arguments)
            # 扩展可移除伪造令牌，仍需遮蔽它在输出或异常其他字段中的回显。
            secrets = _collect_result_secrets(None, (), args)

            async with self._state.operation():
                turn = self._require_turn(game_id, turn_number)
                if extension is not None:
                    output = await extension.invoke(self._state, turn, args)
                else:
                    output = await self._invoke_native(turn, definition, args)
                if output.turn_advanced_observed:
                    # 保留 A 通道 WAITING 续等使用的回合身份，只撤销旧视野。
                    self._state.invalidate()
                    _OBSERVED_STALE_TURNS[self._state] = turn
                return build_success_result(call_id, name, output, state=self._state, extra_secrets=secrets)
        except asyncio.CancelledError:
            raise
        except (ReadParamValidationError, ReadToolRejected) as exc:
            return build_rejected_result(
                call_id, name, error_code=exc.error_code, message=exc.message,
                remediation=exc.remediation, state=self._state, extra_secrets=secrets,
            )
        except GameAdapterFaultError as exc:
            if exc.fault.code == "STALE_BRANCH":
                return build_rejected_result(
                    call_id, name, error_code="STALE_BRANCH", message="排队期间已切换对局分支。",
                    remediation=_SYNC_HINT, state=self._state, extra_secrets=secrets,
                )
            return build_fault_result(
                call_id, name, error_code="READ_TOOL_FAILED", message="只读调用失败。",
                exc=exc, state=self._state, extra_secrets=secrets,
            )
        except Exception as exc:
            code = "MCP_CALL_TIMEOUT" if isinstance(exc, TimeoutError) else "READ_TOOL_FAILED"
            return build_fault_result(
                call_id, name, error_code=code, message="只读调用失败。",
                exc=exc, state=self._state, extra_secrets=secrets,
            )

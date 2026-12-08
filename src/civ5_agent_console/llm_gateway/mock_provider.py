"""Civ5 多模型统一网关离线确定性测试桩（`civ5_agent_console.llm_gateway.mock_provider`）。

模块职责：
    提供零网络、零外部 SDK 依赖的确定性 `BaseLLMProvider` 实现 `DeterministicMockProvider`，
    供上层状态机回归、路由编排与 TUI 流式渲染离线验证使用：
    1. 内置覆盖 EXP-05 全部 7 类标准 `call_tag` 的纯字典业务模板（零依赖 `tests/exp05/*`）；
    2. 支持通过 `register_handler(call_tag, handler)` 注册同步或异步自定义回复处理器；
    3. 遇到未命中 handler 与内置模板的未知 `call_tag` 时，按 `D-03` 执行轻量 Pydantic Schema
       反射确定性回退（复杂约束无法构造时抛 `StructuredOutputError` 引导注册 handler），
       无 `response_model` 时返回确定性纯文本；
    4. 支持异步 `simulated_delay_ms` 延迟模拟与分段 `THINKING` / `TEXT` 流式事件推送。

依赖边界与关联红线（M3-R02 / M3-R04 / M3-R06 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`、`civ5_agent_console.schemas.llm` 以及同包
      `.base`、`.config`、`.errors`、`.json_utils`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`tests.*`（含 `tests/exp05/*`）、
      `openai` 或 `httpx`；
    - 严禁使用阻塞式 `time.sleep`，异步延迟必须通过 `await asyncio.sleep(...)` 实现；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`。
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import math
import time
import types
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError
from pydantic_core import PydanticUndefined

from civ5_agent_console.schemas.llm import (
    LLMResponse,
    LLMResponseMeta,
    ProviderCapabilities,
    ProviderHealthDTO,
    StopReasonEnum,
    StreamEvent,
    TokenUsageDTO,
    ToolCallDTO,
)

from .base import BaseLLMProvider, LLMGenerateRequest, StreamEventCallback, TModel
from .config import DEFAULT_MOCK_PROFILE_ID, MockProfileConfig
from .errors import LlmConfigError, StructuredOutputError
from .json_utils import parse_and_validate_model

MockHandler = Callable[[LLMGenerateRequest[Any]], Any]
"""自定义 Mock 回复处理器委托：接收请求并返回 `dict`、`BaseModel`、`str` 或对应的协程。"""

MockStepPredicate = Callable[[LLMGenerateRequest[Any]], bool]
"""脚本步骤前置断言委托：接收当前请求，返回 `True` 表示允许消费该步骤。"""

_ToolModeUsed = Literal["none", "native_function_call", "json_envelope"]


@dataclass(frozen=True, slots=True)
class MockScriptedStep:
    """确定性 Mock 驱动的单步脚本响应规格（M4-P2 阶段 4）。

    做什么：
        封装单步响应的结束原因（`TOOL_CALLS` / `END_TURN` 等）、工具调用列表、
        终稿载荷、可选正文/思考文本覆盖、会话 ID、工具轨道标记、异常注入与请求断言钩子，
        并在构造时校验 `stop_reason` 与 `tool_calls` 的一致性不变量。

    为什么这么做（M4-P2）：
        支撑 M4 认知内核与集成测试在零网络环境下精确编排多轮多模态/工具往返
        （如第 1 步请求局部放大图，第 2 步接收图与工具回执后产出强类型终稿）。
    """

    stop_reason: StopReasonEnum = "END_TURN"
    tool_calls: tuple[ToolCallDTO, ...] = ()
    payload: Any = None
    text: str | None = None
    thinking: str | None = None
    conversation_id: str | None = None
    tool_mode_used: _ToolModeUsed | None = None
    error: Exception | None = None
    predicate: MockStepPredicate | None = None

    def __post_init__(self) -> None:
        """校验脚本步骤的 `tool_calls` 类型与 `stop_reason` 一致性。"""
        if not isinstance(self.tool_calls, tuple):
            object.__setattr__(self, "tool_calls", tuple(self.tool_calls))
        for idx, tc in enumerate(self.tool_calls):
            if not isinstance(tc, ToolCallDTO):
                raise ValueError(
                    f"MockScriptedStep.tool_calls[{idx}] 必须为 ToolCallDTO，实际收到: {type(tc).__name__}"
                )
        if self.error is None:
            if self.stop_reason == "TOOL_CALLS" and not self.tool_calls:
                raise ValueError("MockScriptedStep 当 stop_reason='TOOL_CALLS' 时必须提供非空 tool_calls")
            if self.stop_reason != "TOOL_CALLS" and self.tool_calls:
                raise ValueError(
                    f"MockScriptedStep 当 stop_reason={self.stop_reason!r} 时不允许携带 tool_calls"
                )

# 内置覆盖 EXP-05 全部 7 类标准调用标签的纯字典业务模板（与 tests/exp05 完全解耦）
_BUILTIN_PAYLOADS: dict[str, dict[str, Any]] = {
    "ADVISOR_INITIAL_DRAFT": {
        "advisor_brief_to_player": (
            "第45回合北线态势平稳：建议派第1侦察队(101)先行向东北迷雾(16,18)探路，"
            "禁卫复合弓营(102)与北河长矛营(103)协同清剿(14,17)残血蛮族并跟进河岸高地。"
        ),
        "work_directive": {
            "turn_number": 45,
            "commander_intent_summary": (
                "尖兵侦察先行探明东北战争迷雾，主力随后清理侧翼残余蛮族并推进占领北河丘陵要点。"
            ),
            "theater_directives": [
                {
                    "theater_id": "NORTH_RIVER_FRONT",
                    "priority": "HIGH",
                    "involved_unit_ids": [101, 102, 103],
                    "directive_text": (
                        "101侦察队沿(15,18)->(16,18)谨慎前出揭开东北迷雾；"
                        "102复合弓远程清除(14,17)残血蛮族弓手，103长矛营推进掩护河岸高地。"
                    ),
                }
            ],
            "redline_constraints": [
                "任何我方单位严禁孤军陷入敌方主力军团包围",
                "侦察单位揭盲若发现2支及以上敌方正规军主力，必须立即停止东进并逐级上报请示",
            ],
        },
        "next_handoff_draft": {
            "from_turn": 45,
            "long_term_strategy": "稳步控制北河丘陵视野，肃清边境威胁后护送移民建城。",
            "active_operations": [
                {
                    "op_name": "北河迷雾侦察与高地推进",
                    "assigned_unit_ids": [101, 102, 103],
                    "status": "PLANNED",
                    "next_turn_focus": "根据第45回合东北迷雾侦察结果决定继续前推或构筑防线。",
                }
            ],
            "unresolved_threats": ["东北迷雾区潜在匈奴边境部队"],
            "last_turn_execution_summary": "待本回合执行完毕后自动修订。",
        },
    },
    "CHIEF_INITIAL_DISPATCH": {
        "dispatch_summary": (
            "按先侦察后主力原则拆分为2个有序任务包：TASK_T45_01由侦察兵101探明(16,18)迷雾；"
            "TASK_T45_02由复合弓102与矛兵103协同清除(14,17)残敌并跟进。"
        ),
        "tasks": [
            {
                "task_id": "TASK_T45_01",
                "execution_order": 1,
                "executor_type": "SCOUT_EXECUTOR",
                "unit_ids": [101],
                "tactical_posture": "RECON_CAUTIOUS",
                "target_area": {"target_x": 16, "target_y": 18, "target_enemy_id": None},
                "step_instruction": (
                    "第1侦察队(101)由(14,18)经(15,18)向(16,18)单步谨慎探路，"
                    "遇2支以上敌军立即中止上报。"
                ),
                "abort_on_new_enemy_count": 2,
            },
            {
                "task_id": "TASK_T45_02",
                "execution_order": 2,
                "executor_type": "COMBAT_UNIT_EXECUTOR",
                "unit_ids": [102, 103],
                "tactical_posture": "ADVANCE",
                "target_area": {"target_x": 15, "target_y": 18, "target_enemy_id": "63:501"},
                "step_instruction": "主力梯队102与103在侦察确认安全后清剿侧翼蛮族并向(15,18)河岸高地推进。",
                "abort_on_new_enemy_count": 2,
            },
        ],
    },
    "CHIEF_EVAL_ESCALATION_L2": {
        "can_resolve_tactically": False,
        "chief_assessment": (
            "侦察兵101在(16,18)揭盲发现3支满编匈奴正规军（2支骑射手+1支攻城槌），"
            "战力远超前锋梯队且直接触犯《工作文书》红线约束，参谋部无权继续执行原东进计划，"
            "立即转呈顾问请示玩家调整全局方针！"
        ),
        "replanned_tasks": [],
    },
    "ADVISOR_ESCALATION_ALERT": {
        "urgent_brief_to_player": (
            "【紧急战略警报】第1侦察队(101)推进至(16,18)时揭开迷雾，正面遭遇匈奴主力兵团"
            "（骑射手x2、攻城槌x1）！侦察兵本回合移动力已耗尽，幸而主力复合弓(102)与长矛营(103)"
            "尚未前出。建议立即中止东进，转入河岸防线收缩并先清除侧翼残血蛮族。"
        ),
        "recommended_option_index": 0,
        "options_for_player": [
            "A. 立即中止东进转入防御：102复合弓远程射击清除(14,17)侧翼蛮族，103长矛营抢占(14,18)河岸丘陵驻防掩护",
            "B. 全线后撤至北京城郊(12,17)一线放弃河岸高地",
            "C. 强行投入102与103向(16,18)迎击匈奴前锋",
        ],
    },
    "ADVISOR_REVISED_DIRECTIVE": {
        "advisor_brief_to_player": (
            "已按指挥官决断签发修订版《工作文书》：放弃东进，101原地隐蔽待下回合撤回，"
            "102火力清除(14,17)蛮族消除侧翼隐患，103进占(14,18)河岸丘陵筑垒。"
        ),
        "work_directive": {
            "turn_number": 45,
            "commander_intent_summary": (
                "应对东北匈奴主力逼近，全面中止东进扩张，收缩依托(14,18)河岸丘陵防线并肃清(14,17)侧翼残余蛮族。"
            ),
            "theater_directives": [
                {
                    "theater_id": "NORTH_RIVER_DEFENSE",
                    "priority": "CRITICAL",
                    "involved_unit_ids": [102, 103],
                    "directive_text": (
                        "禁卫复合弓营(102)原地对(14,17)残血蛮族弓箭手实施远程集火；"
                        "北河长矛营(103)机动至(14,18)河岸丘陵驻扎构筑阻击阵地（101移动力已耗尽保持原地）。"
                    ),
                }
            ],
            "redline_constraints": [
                "严禁主力越过(14,18)河岸防线向东冒进",
                "必须在本回合彻底肃清(14,17)侧翼残血蛮族，防止腹背受敌",
            ],
        },
        "next_handoff_draft": {
            "from_turn": 45,
            "long_term_strategy": "依托北河丘陵阻击匈奴主力南下，北京加速生产复合弓箭手增援前线。",
            "active_operations": [
                {
                    "op_name": "北河防线紧急阻击战",
                    "assigned_unit_ids": [101, 102, 103],
                    "status": "DEFENDING",
                    "next_turn_focus": "第46回合初接应101侦察队后撤过河，依托丘陵集火消耗来袭匈奴骑射手。",
                }
            ],
            "unresolved_threats": [
                "东北(17,17)~(18,18)方向3支满编匈奴主力军团（含攻城槌）即将压境"
            ],
            "last_turn_execution_summary": "侦察揭盲发现匈奴主力后及时刹车并调整部署。",
        },
    },
    "CHIEF_REVISED_DISPATCH": {
        "dispatch_summary": (
            "根据防线收缩文书与现场状态（101已耗尽移动力），仅对剩余可行动的102与103编组2个有序任务包："
            "先由102远程打击(14,17)残敌，再由103进占(14,18)河岸丘陵驻防。"
        ),
        "tasks": [
            {
                "task_id": "TASK_T45_03",
                "execution_order": 1,
                "executor_type": "COMBAT_UNIT_EXECUTOR",
                "unit_ids": [102],
                "tactical_posture": "FOCUS_FIRE",
                "target_area": {"target_x": 14, "target_y": 17, "target_enemy_id": "63:501"},
                "step_instruction": "复合弓102原地远程射击(14,17)残血蛮族弓手。",
                "abort_on_new_enemy_count": 2,
            },
            {
                "task_id": "TASK_T45_04",
                "execution_order": 2,
                "executor_type": "COMBAT_UNIT_EXECUTOR",
                "unit_ids": [103],
                "tactical_posture": "HOLD_DEFEND",
                "target_area": {"target_x": 14, "target_y": 18, "target_enemy_id": None},
                "step_instruction": "长矛营103移动至(14,18)河岸丘陵并就地驻扎防御。",
                "abort_on_new_enemy_count": 2,
            },
        ],
    },
    "CHIEF_EVAL_ESCALATION_L1": {
        "can_resolve_tactically": True,
        "chief_assessment": (
            "102远程打击后(14,17)蛮族弓手仅剩6HP侥幸未死，属局部战术补刀范畴，未触犯战略红线，"
            "无需惊动顾问与玩家。立即将尚未行动的长矛营(103)改派经(14,18)突击收割(14,17)残敌！"
        ),
        "replanned_tasks": [
            {
                "task_id": "TASK_T45_04_REPLAN",
                "execution_order": 1,
                "executor_type": "COMBAT_UNIT_EXECUTOR",
                "unit_ids": [103],
                "tactical_posture": "FOCUS_FIRE",
                "target_area": {"target_x": 14, "target_y": 17, "target_enemy_id": "63:501"},
                "step_instruction": (
                    "长矛营103由(13,18)经(14,18)近战突击彻底歼灭(14,17)仅剩6HP的蛮族弓箭手，肃清侧翼威胁。"
                ),
                "abort_on_new_enemy_count": 2,
            }
        ],
    },
}

BUILTIN_CALL_TAGS: frozenset[str] = frozenset(_BUILTIN_PAYLOADS.keys())
"""内置支持的 7 类 EXP-05 标准 `call_tag` 集合。"""

_MAX_REFLECTION_DEPTH: int = 8
_MOCK_BACKEND_NAME: str = "deterministic-mock"


def _extract_field_constraints(metadata: Sequence[Any]) -> dict[str, Any]:
    """从 Pydantic 字段 `metadata` 中提取常见数值与长度边界约束。"""
    constraints: dict[str, Any] = {}
    for item in metadata:
        for attr in ("ge", "gt", "le", "lt", "min_length", "max_length"):
            val = getattr(item, attr, None)
            if val is not None:
                constraints[attr] = val
    return constraints


def _build_constrained_int(constraints: dict[str, Any]) -> int:
    """根据 `ge`/`gt`/`le`/`lt` 约束构造确定性整数占位值。"""
    lower: int | None = None
    if "ge" in constraints:
        lower = math.ceil(float(constraints["ge"]))
    if "gt" in constraints:
        gt_min = math.floor(float(constraints["gt"])) + 1
        lower = gt_min if lower is None else max(lower, gt_min)

    upper: int | None = None
    if "le" in constraints:
        upper = math.floor(float(constraints["le"]))
    if "lt" in constraints:
        lt_max = math.ceil(float(constraints["lt"])) - 1
        upper = lt_max if upper is None else min(upper, lt_max)

    value = 0
    if lower is not None and value < lower:
        value = lower
    if upper is not None and value > upper:
        value = upper
    return value


def _build_constrained_float(constraints: dict[str, Any]) -> float:
    """根据 `ge`/`gt`/`le`/`lt` 约束构造确定性浮点数占位值。"""
    lower: float | None = None
    lower_strict = False
    if "ge" in constraints:
        lower = float(constraints["ge"])
    if "gt" in constraints:
        gt_val = float(constraints["gt"])
        if lower is None or gt_val >= lower:
            lower = gt_val
            lower_strict = True

    upper: float | None = None
    upper_strict = False
    if "le" in constraints:
        upper = float(constraints["le"])
    if "lt" in constraints:
        lt_val = float(constraints["lt"])
        if upper is None or lt_val <= upper:
            upper = lt_val
            upper_strict = True

    value = 0.0
    if lower is not None:
        if lower_strict and value <= lower:
            if upper is not None and upper > lower:
                value = (lower + upper) / 2.0
            else:
                value = lower + 0.5
        elif not lower_strict and value < lower:
            value = lower
    if upper is not None:
        if upper_strict and value >= upper:
            if lower is not None and lower < upper:
                value = (lower + upper) / 2.0
            else:
                value = upper - 0.5
        elif not upper_strict and value > upper:
            value = upper
    return value


def _build_constrained_str(field_name: str, constraints: dict[str, Any]) -> str:
    """根据 `min_length`/`max_length` 约束构造确定性字符串占位值。"""
    text = f"mock_{field_name}"
    min_len = constraints.get("min_length")
    max_len = constraints.get("max_length")
    if isinstance(min_len, int) and len(text) < min_len:
        text = text + ("_" * (min_len - len(text)))
    if isinstance(max_len, int) and max_len >= 0 and len(text) > max_len:
        text = text[:max_len]
    return text


def _build_value_for_annotation(
    annotation: Any,
    field_name: str,
    constraints: dict[str, Any],
    *,
    depth: int,
) -> Any:
    """按类型注解与基本约束递归构造确定性占位值。

    做什么：
        支持 `Annotated`、`Optional`/`Union`、`Literal`、`Enum`、`bool`/`int`/`float`/`str`、
        `list`/`tuple`/`set`/`dict` 及嵌套 Pydantic `BaseModel` 的确定性值构造。

    为什么这么做（D-03）：
        为未知 `call_tag` 提供零外部 Faker 依赖、可完全复现的轻量结构化回退能力，
        同时通过 `_MAX_REFLECTION_DEPTH` 防止自引用模型无限递归。
    """
    if depth > _MAX_REFLECTION_DEPTH:
        return None

    origin = get_origin(annotation)

    if origin is Annotated:
        ann_args = get_args(annotation)
        merged = dict(constraints)
        merged.update(_extract_field_constraints(ann_args[1:]))
        return _build_value_for_annotation(ann_args[0], field_name, merged, depth=depth)

    if origin in (Union, types.UnionType):
        union_args = get_args(annotation)
        non_none = [arg for arg in union_args if arg is not type(None)]
        if non_none:
            return _build_value_for_annotation(non_none[0], field_name, constraints, depth=depth)
        return None

    if origin is Literal:
        lit_args = get_args(annotation)
        return lit_args[0] if lit_args else f"mock_{field_name}"

    if origin in (list, Sequence):
        elem_args = get_args(annotation)
        min_len = int(constraints.get("min_length", 0) or 0)
        if min_len <= 0:
            return []
        elem_type = elem_args[0] if elem_args else str
        return [
            _build_value_for_annotation(elem_type, f"{field_name}_{idx}", {}, depth=depth + 1)
            for idx in range(min_len)
        ]

    if origin is tuple:
        tuple_args = get_args(annotation)
        if not tuple_args:
            return ()
        if len(tuple_args) == 2 and tuple_args[1] is Ellipsis:
            min_len = int(constraints.get("min_length", 0) or 0)
            return tuple(
                _build_value_for_annotation(tuple_args[0], f"{field_name}_{idx}", {}, depth=depth + 1)
                for idx in range(min_len)
            )
        return tuple(
            _build_value_for_annotation(arg, f"{field_name}_{idx}", {}, depth=depth + 1)
            for idx, arg in enumerate(tuple_args)
        )

    if origin in (set, frozenset):
        elem_args = get_args(annotation)
        min_len = int(constraints.get("min_length", 0) or 0)
        elem_type = elem_args[0] if elem_args else str
        items = [
            _build_value_for_annotation(elem_type, f"{field_name}_{idx}", {}, depth=depth + 1)
            for idx in range(min_len)
        ]
        return frozenset(items) if origin is frozenset else set(items)

    if origin in (dict, Mapping):
        return {}

    if annotation is Any or annotation is object or annotation is None:
        return _build_constrained_str(field_name, constraints)

    if isinstance(annotation, type):
        if issubclass(annotation, BaseModel):
            return _build_fallback_payload(annotation, depth=depth + 1)
        if issubclass(annotation, Enum):
            members = list(annotation)
            return members[0].value if members else f"mock_{field_name}"
        if issubclass(annotation, bool):
            return False
        if issubclass(annotation, int):
            return _build_constrained_int(constraints)
        if issubclass(annotation, float):
            return _build_constrained_float(constraints)
        if issubclass(annotation, str):
            return _build_constrained_str(field_name, constraints)
        if issubclass(annotation, list):
            return []
        if issubclass(annotation, dict):
            return {}

    return _build_constrained_str(field_name, constraints)


def _build_fallback_payload(
    response_model: type[BaseModel],
    *,
    depth: int = 0,
) -> dict[str, Any]:
    """遍历 Pydantic v2 模型字段，构造确定性回退字典载荷。"""
    if depth > _MAX_REFLECTION_DEPTH:
        return {}

    payload: dict[str, Any] = {}
    for field_name, field_info in response_model.model_fields.items():
        if field_info.default is not PydanticUndefined:
            payload[field_name] = copy.deepcopy(field_info.default)
            continue
        if field_info.default_factory is not None:
            try:
                payload[field_name] = field_info.default_factory()  # type: ignore[call-arg]
                continue
            except TypeError:
                pass

        constraints = _extract_field_constraints(field_info.metadata)
        payload[field_name] = _build_value_for_annotation(
            field_info.annotation,
            field_name,
            constraints,
            depth=depth,
        )
    return payload


def _serialize_validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    """将 Pydantic `ValidationError` 转换为可安全序列化的纯字典列表。"""
    serialized: list[dict[str, Any]] = []
    for err in exc.errors(include_url=False):
        item: dict[str, Any] = {
            "type": str(err.get("type", "")),
            "loc": list(err.get("loc", ())),
            "msg": str(err.get("msg", "")),
        }
        if "input" in err:
            raw_input = err["input"]
            if isinstance(raw_input, (str, int, float, bool)) or raw_input is None:
                item["input"] = raw_input
            else:
                item["input"] = repr(raw_input)
        serialized.append(item)
    return serialized


def _split_stream_chunks(text: str, max_chunks: int = 3) -> list[str]:
    """将完整输出文本确定性切分为 2~3 个非空流式分片（极短文本返回单片）。"""
    if not text:
        return []
    if len(text) < 2:
        return [text]
    chunk_count = min(max_chunks, len(text))
    if len(text) < 6:
        chunk_count = 2
    base_size, remainder = divmod(len(text), chunk_count)
    chunks: list[str] = []
    cursor = 0
    for idx in range(chunk_count):
        step = base_size + (1 if idx < remainder else 0)
        chunks.append(text[cursor : cursor + step])
        cursor += step
    return chunks


def _estimate_tokens(text: str) -> int:
    """按字符长度执行轻量确定性 Token 估算，供离线统计断言使用。"""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _build_plain_text_fallback(request: LLMGenerateRequest[Any]) -> str:
    """无 `response_model` 时生成确定性纯文本响应。"""
    prompt_single_line = " ".join(request.prompt.strip().split())
    summary = prompt_single_line[:60] + ("..." if len(prompt_single_line) > 60 else "")
    tag_part = f"({request.call_tag})" if request.call_tag else ""
    return f"[mock:{request.role_tier}{tag_part}] {summary}"


def _normalize_scripted_tool_calls(
    tool_calls: Sequence[ToolCallDTO | Mapping[str, Any]],
) -> tuple[ToolCallDTO, ...]:
    """将脚本步骤传入的工具调用规格序列归一化为不可变 `ToolCallDTO` 元组。

    做什么：
        支持直接传入 `ToolCallDTO` 或等价字典（若字典省略 `raw_arguments_json`，
        自动将 `arguments` 序列化为紧凑 JSON），并校验序列非空。

    为什么这么做：
        降低离线单测编写脚本队列的样板成本，同时保证入队前即完成强类型契约校验。
    """
    if not tool_calls:
        raise ValueError("enqueue_tool_call_step 至少需要提供一个工具调用")

    normalized: list[ToolCallDTO] = []
    for idx, item in enumerate(tool_calls):
        if isinstance(item, ToolCallDTO):
            normalized.append(item)
            continue
        if isinstance(item, Mapping):
            raw_dict = dict(item)
            args_val = raw_dict.get("arguments", {})
            if "raw_arguments_json" not in raw_dict and isinstance(args_val, Mapping):
                raw_dict["raw_arguments_json"] = json.dumps(
                    dict(args_val),
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            try:
                normalized.append(ToolCallDTO.model_validate(raw_dict))
            except ValidationError as exc:
                raise ValueError(f"tool_calls[{idx}] 校验失败: {exc}") from exc
            continue
        raise ValueError(
            f"tool_calls[{idx}] 必须为 ToolCallDTO 或字典映射，实际收到: {type(item).__name__}"
        )
    return tuple(normalized)


def _count_request_images(request: LLMGenerateRequest[Any]) -> int:
    """统计单步生成请求中直接附加与历史消息携带的图像附件总数。"""
    return len(request.images) + sum(len(msg.images) for msg in request.messages)


def _estimate_request_prompt_tokens(request: LLMGenerateRequest[Any]) -> int:
    """估算单步请求的输入 Token 数，兼容旧单轮与多轮 `messages` 场景。"""
    base_tokens = _estimate_tokens(request.system_prompt) + _estimate_tokens(request.prompt)
    if not request.messages:
        return base_tokens

    history_tokens = 0
    for msg in request.messages:
        history_tokens += _estimate_tokens(msg.content)
        for tc in msg.tool_calls:
            history_tokens += _estimate_tokens(tc.tool_name) + _estimate_tokens(tc.raw_arguments_json)
        for img in msg.images:
            history_tokens += _estimate_tokens(img.image_id) + _estimate_tokens(img.caption)
    return base_tokens + history_tokens


def _resolve_mock_tool_mode(
    request: LLMGenerateRequest[Any],
    explicit_mode: _ToolModeUsed | None,
    *,
    has_tool_calls: bool,
) -> _ToolModeUsed:
    """根据显式覆盖、请求工具清单与返回工具调用情况归一化 `meta.tool_mode_used`。"""
    if explicit_mode is not None:
        return explicit_mode
    if not request.tools and not has_tool_calls:
        return "none"
    if request.tool_mode_override == "json_envelope":
        return "json_envelope"
    return "native_function_call"


class DeterministicMockProvider(BaseLLMProvider):
    """离线确定性多模型网关测试桩。

    做什么：
        实现 `BaseLLMProvider` 全部契约，按“自定义 handler > 内置 7 类 EXP-05 标签 >
        轻量 Schema 反射/纯文本回退”的优先级生成完全可复现的响应，并支持分段流式推送与
        异步延迟模拟。

    为什么这么做（D-03 / M3-R02 / M3-R06）：
        让上层路由、决策状态机与 TUI 在断网与零模型配额开销下完成毫秒级全分支回归测试，
        同时不反向耦合 `tests/exp05/*` 或任何网络 SDK。
    """

    def __init__(self, profile: MockProfileConfig | None = None) -> None:
        """初始化确定性 Mock Provider 实例。

        参数：
            profile: 可选 `MockProfileConfig`；未提供时使用默认 `"mock:deterministic"` 配置。
        """
        if profile is None:
            resolved_profile = MockProfileConfig(profile_id=DEFAULT_MOCK_PROFILE_ID)
        elif isinstance(profile, MockProfileConfig):
            resolved_profile = profile
        else:
            raise LlmConfigError(
                f"DeterministicMockProvider 仅接受 MockProfileConfig，收到: {type(profile).__name__}"
            )

        self._profile: MockProfileConfig = resolved_profile
        self._handlers: dict[str, MockHandler] = {}
        self._script_queues: dict[str | None, deque[MockScriptedStep]] = {}
        self._recorded_requests: list[LLMGenerateRequest[Any]] = []
        self._call_count: int = 0

    @property
    def profile_id(self) -> str:
        """返回当前 Mock 实例绑定的 Profile 唯一标识。"""
        return self._profile.profile_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        """返回确定性 Mock 驱动的静态能力声明 DTO。"""
        return ProviderCapabilities(
            provider_type="mock",
            supports_streaming=True,
            supports_thinking_stream=True,
            supports_conversation_resume=True,
            supports_skill_workspace=False,
            supports_mcp_passthrough=False,
            supports_vision=True,
            supports_native_tools=True,
        )

    @property
    def call_count(self) -> int:
        """返回当前实例累计处理的 `generate()` 调用次数，便于单测断言。"""
        return self._call_count

    @property
    def recorded_requests(self) -> tuple[LLMGenerateRequest[Any], ...]:
        """返回按调用顺序记录的请求只读快照元组，供单测核验多轮历史与附件。"""
        return tuple(self._recorded_requests)

    def clear_recorded_requests(self) -> None:
        """清空已记录的请求历史。"""
        self._recorded_requests.clear()

    def _normalize_queue_key(self, call_tag: str | None) -> str | None:
        """将脚本队列索引键规范化为非空 `call_tag` 或 `None`（全局默认队列）。"""
        if call_tag is None:
            return None
        if not isinstance(call_tag, str) or not call_tag.strip():
            raise ValueError("call_tag 必须为非空字符串或 None")
        return call_tag.strip()

    def enqueue_script_steps(
        self,
        steps: Sequence[MockScriptedStep],
        *,
        call_tag: str | None = None,
    ) -> None:
        """按 FIFO 顺序向指定 `call_tag`（或全局默认队列）追加一个或多个脚本步骤。

        做什么：
            校验队列键与每个步骤类型后依次入队；在后续 `generate()` 中优先于
            `register_handler` 与内置模板按序消费。

        为什么这么做（M4-P2）：
            便于在离线单测中一次性编排“第 1 步调用工具 → 第 2 步输出强类型终稿”的
            多轮认知往返脚本。
        """
        queue_key = self._normalize_queue_key(call_tag)
        validated_steps: list[MockScriptedStep] = []
        for idx, step in enumerate(steps):
            if not isinstance(step, MockScriptedStep):
                raise ValueError(
                    f"steps[{idx}] 必须为 MockScriptedStep，实际收到: {type(step).__name__}"
                )
            validated_steps.append(step)

        queue = self._script_queues.setdefault(queue_key, deque())
        queue.extend(validated_steps)

    def enqueue_tool_call_step(
        self,
        tool_calls: Sequence[ToolCallDTO | Mapping[str, Any]],
        *,
        call_tag: str | None = None,
        text: str = "",
        thinking: str | None = None,
        conversation_id: str | None = None,
        tool_mode_used: _ToolModeUsed | None = None,
        predicate: MockStepPredicate | None = None,
    ) -> MockScriptedStep:
        """便捷入队一个 `stop_reason='TOOL_CALLS'` 的脚本步骤并返回该步骤对象。"""
        normalized_calls = _normalize_scripted_tool_calls(tool_calls)
        step = MockScriptedStep(
            stop_reason="TOOL_CALLS",
            tool_calls=normalized_calls,
            text=text,
            thinking=thinking,
            conversation_id=conversation_id,
            tool_mode_used=tool_mode_used,
            predicate=predicate,
        )
        self.enqueue_script_steps((step,), call_tag=call_tag)
        return step

    def enqueue_final_answer_step(
        self,
        payload: Any,
        *,
        call_tag: str | None = None,
        text: str | None = None,
        thinking: str | None = None,
        conversation_id: str | None = None,
        tool_mode_used: _ToolModeUsed | None = None,
        predicate: MockStepPredicate | None = None,
    ) -> MockScriptedStep:
        """便捷入队一个 `stop_reason='END_TURN'` 的终稿脚本步骤并返回该步骤对象。"""
        step = MockScriptedStep(
            stop_reason="END_TURN",
            payload=payload,
            text=text,
            thinking=thinking,
            conversation_id=conversation_id,
            tool_mode_used=tool_mode_used,
            predicate=predicate,
        )
        self.enqueue_script_steps((step,), call_tag=call_tag)
        return step

    def clear_script_queue(
        self,
        *,
        call_tag: str | None = None,
        clear_all: bool = False,
    ) -> None:
        """清空指定 `call_tag` 队列；当 `clear_all=True` 时清空全部脚本队列。"""
        if clear_all:
            self._script_queues.clear()
            return
        queue_key = self._normalize_queue_key(call_tag)
        self._script_queues.pop(queue_key, None)

    def pending_script_count(self, *, call_tag: str | None = None) -> int:
        """返回指定 `call_tag`（或全局默认队列）剩余未消费的脚本步骤数。"""
        queue_key = self._normalize_queue_key(call_tag)
        queue = self._script_queues.get(queue_key)
        return len(queue) if queue is not None else 0

    def _pop_scripted_step(
        self,
        request: LLMGenerateRequest[Any],
    ) -> MockScriptedStep | None:
        """按“专属 `call_tag` 队列 > 全局默认队列”优先级弹出下一条脚本步骤。"""
        tag = (
            request.call_tag.strip()
            if isinstance(request.call_tag, str) and request.call_tag.strip()
            else None
        )
        if tag is not None:
            tag_queue = self._script_queues.get(tag)
            if tag_queue:
                return tag_queue.popleft()
        default_queue = self._script_queues.get(None)
        if default_queue:
            return default_queue.popleft()
        return None

    def register_handler(self, call_tag: str, handler: MockHandler) -> None:
        """为指定 `call_tag` 注册自定义同步或异步回复处理器（优先级高于内置模板）。

        参数：
            call_tag: 目标调用标签非空字符串。
            handler: 接收 `LLMGenerateRequest` 的同步函数或协程函数。
        """
        if not isinstance(call_tag, str) or not call_tag.strip():
            raise ValueError("call_tag 必须为非空字符串")
        if not callable(handler):
            raise ValueError(f"handler 必须为可调用对象，收到: {type(handler).__name__}")
        self._handlers[call_tag.strip()] = handler

    def unregister_handler(self, call_tag: str) -> None:
        """移除已注册的自定义 `call_tag` 处理器；若未注册则抛出 `KeyError`。"""
        if not isinstance(call_tag, str) or not call_tag.strip():
            raise KeyError(call_tag)
        normalized = call_tag.strip()
        if normalized not in self._handlers:
            raise KeyError(f"未找到已注册的自定义 handler: {normalized!r}")
        del self._handlers[normalized]

    def list_supported_tags(self) -> list[str]:
        """返回内置 7 类标准标签与自定义注册标签的升序并集列表。"""
        return sorted(BUILTIN_CALL_TAGS | set(self._handlers.keys()))

    async def _resolve_raw_payload(
        self,
        request: LLMGenerateRequest[Any],
    ) -> tuple[Any, bool]:
        """按优先级解析响应载荷，返回 `(raw_payload, used_schema_reflection)`。"""
        tag = request.call_tag.strip() if isinstance(request.call_tag, str) and request.call_tag.strip() else None

        if tag is not None and tag in self._handlers:
            result = self._handlers[tag](request)
            if inspect.isawaitable(result):
                result = await result
            return result, False

        if tag is not None and tag in _BUILTIN_PAYLOADS:
            return copy.deepcopy(_BUILTIN_PAYLOADS[tag]), False

        if request.response_model is not None:
            return _build_fallback_payload(request.response_model), True

        return _build_plain_text_fallback(request), False

    def _validate_and_format_output(
        self,
        raw_payload: Any,
        response_model: type[TModel] | None,
        *,
        used_reflection: bool,
    ) -> tuple[str, dict[str, Any] | None, TModel | None]:
        """按是否声明 `response_model` 执行结构化校验并归一化输出三元组。"""
        if response_model is None:
            if isinstance(raw_payload, BaseModel):
                data = raw_payload.model_dump(mode="json")
                return json.dumps(data, ensure_ascii=False, separators=(",", ":")), data, None
            if isinstance(raw_payload, dict):
                return (
                    json.dumps(raw_payload, ensure_ascii=False, separators=(",", ":")),
                    raw_payload,
                    None,
                )
            return str(raw_payload), None, None

        if isinstance(raw_payload, response_model):
            data = raw_payload.model_dump(mode="json")
            return (
                json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                data,
                raw_payload,
            )

        if isinstance(raw_payload, str):
            parsed_model, structured_data = parse_and_validate_model(
                raw_payload,
                response_model,
                provider_id=self.profile_id,
            )
            return (
                json.dumps(structured_data, ensure_ascii=False, separators=(",", ":")),
                structured_data,
                parsed_model,
            )

        candidate_dict: Any = (
            raw_payload.model_dump(mode="json") if isinstance(raw_payload, BaseModel) else raw_payload
        )
        if not isinstance(candidate_dict, dict):
            raise StructuredOutputError(
                f"Mock 处理器返回值类型不受支持（期望 dict / BaseModel / str，实际收到 {type(raw_payload).__name__}）",
                raw_preview=repr(raw_payload),
                validation_errors=[
                    {
                        "type": "mock_invalid_return_type",
                        "loc": [],
                        "msg": f"unsupported type: {type(raw_payload).__name__}",
                    }
                ],
                provider_id=self.profile_id,
            )

        try:
            parsed_model = response_model.model_validate(candidate_dict)
        except ValidationError as exc:
            serialized_errors = _serialize_validation_errors(exc)
            hint = (
                "；轻量 Schema 反射无法满足复杂模型约束，请通过 register_handler() 注册自定义处理器"
                if used_reflection
                else ""
            )
            raise StructuredOutputError(
                f"Mock 载荷未通过 {response_model.__name__} 校验（共 {len(serialized_errors)} 项错误）{hint}",
                raw_preview=json.dumps(candidate_dict, ensure_ascii=False, default=str),
                validation_errors=serialized_errors,
                provider_id=self.profile_id,
            ) from exc

        structured_data = parsed_model.model_dump(mode="json")
        text = json.dumps(structured_data, ensure_ascii=False, separators=(",", ":"))
        return text, structured_data, parsed_model

    async def generate(
        self,
        request: LLMGenerateRequest[TModel],
        on_stream_event: StreamEventCallback | None = None,
    ) -> LLMResponse[TModel]:
        """执行离线确定性生成并按需推送分段 `THINKING` / `TEXT` 流式事件。

        参数：
            request: 标准化生成请求对象。
            on_stream_event: 可选异步流式事件回调。

        返回：
            完整强类型 `LLMResponse[TModel]`。
        """
        t0 = time.perf_counter()
        self._recorded_requests.append(request)
        self._call_count += 1

        if self._profile.simulated_delay_ms > 0:
            await asyncio.sleep(self._profile.simulated_delay_ms / 1000.0)

        scripted_step = self._pop_scripted_step(request)
        conv_id = (
            scripted_step.conversation_id
            if scripted_step is not None and scripted_step.conversation_id is not None
            else (
                request.conversation_id
                or f"mock-conv-{request.role_tier.lower()}-{self._call_count:03d}"
            )
        )

        tool_calls: list[ToolCallDTO] = []
        stop_reason: StopReasonEnum = "END_TURN"
        explicit_tool_mode: _ToolModeUsed | None = None

        if scripted_step is not None:
            if scripted_step.predicate is not None and not scripted_step.predicate(request):
                raise LlmConfigError(
                    f"MockScriptedStep 前置断言未通过（call_tag={request.call_tag!r}, call_count={self._call_count}）"
                )
            if scripted_step.error is not None:
                raise scripted_step.error

            stop_reason = scripted_step.stop_reason
            explicit_tool_mode = scripted_step.tool_mode_used

            if stop_reason == "TOOL_CALLS":
                # 工具调用步跳过终稿 response_model 校验，原样透传脚本 tool_calls（含越权测试场景）
                tool_calls = list(scripted_step.tool_calls)
                if scripted_step.text is not None:
                    text = scripted_step.text
                elif scripted_step.payload is not None:
                    text = str(scripted_step.payload)
                else:
                    text = ""
                structured_data = None
                parsed_model = None
            else:
                raw_script_payload = (
                    scripted_step.payload
                    if scripted_step.payload is not None
                    else (
                        scripted_step.text
                        if scripted_step.text is not None
                        else _build_plain_text_fallback(request)
                    )
                )
                text, structured_data, parsed_model = self._validate_and_format_output(
                    raw_script_payload,
                    request.response_model,
                    used_reflection=False,
                )
                if scripted_step.text is not None and scripted_step.payload is not None:
                    text = scripted_step.text
        else:
            raw_payload, used_reflection = await self._resolve_raw_payload(request)
            text, structured_data, parsed_model = self._validate_and_format_output(
                raw_payload,
                request.response_model,
                used_reflection=used_reflection,
            )

        thinking_chunks: list[str] = []
        if scripted_step is not None and scripted_step.thinking is not None:
            if scripted_step.thinking:
                thinking_chunks = [scripted_step.thinking]
        elif request.enable_thinking:
            tag_label = request.call_tag or "default"
            thinking_chunks = [
                f"[mock-thinking:{request.role_tier}] 正在分析请求上下文（call_tag={tag_label}）。",
                "已完成约束校验并生成确定性响应。",
            ]
        thinking_log = "".join(thinking_chunks)

        if on_stream_event is not None:
            seq = 0
            for chunk in thinking_chunks:
                await on_stream_event(
                    StreamEvent(
                        role_tier=request.role_tier,
                        chunk_type="THINKING",
                        content=chunk,
                        provider_id=self.profile_id,
                        seq=seq,
                    )
                )
                seq += 1

            for chunk in _split_stream_chunks(text):
                await on_stream_event(
                    StreamEvent(
                        role_tier=request.role_tier,
                        chunk_type="TEXT",
                        content=chunk,
                        provider_id=self.profile_id,
                        seq=seq,
                    )
                )
                seq += 1

        latency_ms = max(0, int(round((time.perf_counter() - t0) * 1000.0)))
        prompt_tokens = _estimate_request_prompt_tokens(request)
        completion_tokens = _estimate_tokens(text)
        thinking_tokens = _estimate_tokens(thinking_log)
        usage = TokenUsageDTO(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            thinking_tokens=thinking_tokens,
            total_tokens=prompt_tokens + completion_tokens + thinking_tokens,
        )
        tool_mode_used = _resolve_mock_tool_mode(
            request,
            explicit_tool_mode,
            has_tool_calls=bool(tool_calls),
        )
        image_count_sent = _count_request_images(request)
        model_used = request.model_override or _MOCK_BACKEND_NAME

        meta = LLMResponseMeta(
            role_tier=request.role_tier,
            provider_type="mock",
            profile_id=self.profile_id,
            backend_used=_MOCK_BACKEND_NAME,
            latency_ms=latency_ms,
            conversation_id=conv_id,
            used_schema_fallback=False,
            injection_mode_used="INLINE_PROMPT",
            usage=usage,
            tool_mode_used=tool_mode_used,
            image_count_sent=image_count_sent,
            model_used=model_used,
        )
        return LLMResponse[TModel](
            text=text,
            structured_data=structured_data,
            parsed_model=parsed_model,
            thinking_log=thinking_log,
            conversation_id=conv_id,
            backend_used=_MOCK_BACKEND_NAME,
            latency_ms=latency_ms,
            meta=meta,
            tool_calls=tool_calls,
            stop_reason=stop_reason,
        )

    async def health_check(self, timeout_sec: float = 10.0) -> ProviderHealthDTO:
        """立即返回确定性 Mock 驱动的健康就绪状态。"""
        _ = timeout_sec
        return ProviderHealthDTO(
            profile_id=self.profile_id,
            provider_type="mock",
            available=True,
            latency_ms=0,
            detail="Deterministic mock provider ready",
        )


__all__: list[str] = [
    "BUILTIN_CALL_TAGS",
    "DeterministicMockProvider",
    "MockHandler",
    "MockScriptedStep",
    "MockStepPredicate",
]

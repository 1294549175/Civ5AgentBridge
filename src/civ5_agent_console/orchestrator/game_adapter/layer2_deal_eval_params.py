"""构造安全的外交询价工具规格，并在下行发往只读外交询价前净化参数（强制 `evaluate_only=True`、剥离 `confirm_token`，绝不签约写入）。

依赖红线
禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
禁止动态导入、直接标准输出及直接依赖 PIL。通道 B 只读，零游戏写入，
不核销确认令牌，不发起签约或状态变更写操作，仅复用既有的玩家标识解析与交易规范化只读辅助依赖。
"""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any, get_args

from civ5_agent_console.schemas.diplomacy import (
    DealEvaluateModeLiteral,
    DealSpecDTO,
)
from civ5_agent_console.schemas.llm import ToolSpecDTO

from .layer2_entities import player_id
from .layer2_read_results import ReadToolRejected
from .layer2_state import AdapterState
from .layer2_write_params_domains import _DEAL_ALIASES, normalize_deal_spec

_TOOL_NAME = "evaluate_diplomatic_deal"
_ALLOWED_ARGUMENTS = frozenset({
    "target_player_id", "deal_spec", "evaluate_mode", "is_peace_negotiation", "close_after",
})
_DEAL_EVALUATE_MODES = tuple(get_args(DealEvaluateModeLiteral))
_SYNC_HINT = "请先同步当前回合，并检查玩家短码和交易双方实体引用后重试。"


def _normalized_key(key: str) -> str:
    """统一大小写与分隔符，识别控制字段和令牌字段的常见拼写变体。"""
    return re.sub(r"[^a-z0-9]", "", key.casefold())


def _strip_untrusted_controls(value: Any, active: set[int] | None = None) -> Any:
    """只复制原生容器与标量，在剥离控制字段前拒绝其值中的自定义对象。"""
    value_type = type(value)
    if value_type is str or value_type is int or value_type is float or value_type is bool or value is None:
        return value
    if value_type is not dict and value_type is not list and value_type is not tuple:
        raise ValueError("参数必须为原生 JSON 类型")
    if active is None:
        active = set()
    marker = id(value)
    if marker in active:
        raise ValueError("参数包含循环引用")
    active.add(marker)
    try:
        if value_type is dict:
            cleaned: dict[str, Any] = {}
            for key, item in value.items():
                if type(key) is not str:
                    raise ValueError("参数对象的键必须为字符串")
                sanitized_item = _strip_untrusted_controls(item, active)
                if _normalized_key(key) not in {"confirmtoken", "evaluateonly"}:
                    cleaned[key] = sanitized_item
            return cleaned
        items = [_strip_untrusted_controls(item, active) for item in value]
        return items if value_type is list else tuple(items)
    finally:
        active.remove(marker)


def _assert_no_confirm_token(value: Any) -> None:
    """递归核验规范化载荷中不存在任何拼写形式的确认令牌键。"""
    pending = [value]
    while pending:
        current = pending.pop()
        if type(current) is dict:
            if any(
                type(key) is str and _normalized_key(key) == "confirmtoken"
                for key in current
            ):
                raise AssertionError("净化后的询价参数仍含确认令牌键")
            pending.extend(current.values())
        elif type(current) is list or type(current) is tuple:
            pending.extend(current)


def build_deal_evaluation_tool_spec() -> ToolSpecDTO:
    """生成封闭的外交询价工具规格，并为每次调用提供独立 Schema 副本。"""
    deal_schema = DealSpecDTO.model_json_schema()
    definitions = deal_schema.pop("$defs")
    item_schema = definitions["DealItemSpecDTO"]
    item_properties = item_schema["properties"]
    item_properties["city_id"]["anyOf"].insert(1, {"type": "string"})
    item_properties["third_party_player_id"]["anyOf"].insert(1, {"type": "string"})
    # DTO 生成的 Schema 只声明标准字段。复用 E4 的别名才能封闭条目并保留合法输入。
    for field, aliases in _DEAL_ALIASES.items():
        for alias in aliases:
            item_properties[alias] = item_properties[field]
    item_schema.pop("required")
    item_schema["anyOf"] = [{"required": [key]} for key in ("type", *_DEAL_ALIASES["type"])]
    item_schema["additionalProperties"] = False
    deal_schema["additionalProperties"] = False
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "$defs": definitions,
        "properties": {
            "target_player_id": {"oneOf": [{"type": "integer"}, {"type": "string"}]},
            "deal_spec": deal_schema,
            "evaluate_mode": {
                "anyOf": [
                    {"type": "string", "enum": list(_DEAL_EVALUATE_MODES)},
                    {"type": "null"},
                ],
                "default": None,
            },
            "is_peace_negotiation": {"type": "boolean", "default": False},
            "close_after": {"type": "boolean", "default": True},
        },
        "required": ["target_player_id", "deal_spec"],
    }
    return ToolSpecDTO(
        name=_TOOL_NAME,
        description="仅询价评估双边外交交易，不提交成交。",
        parameters_json_schema=schema,
    )


def prepare_deal_evaluation_arguments(
    state: AdapterState, arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """读取原生字典并重建询价载荷，确保调用方无法关闭只询价模式。"""
    try:
        # 只读映射代理也能转发到自定义容器，必须在读取前检查真实类型。
        if type(arguments) is not dict:
            raise ValueError("参数必须为原生字典")
        cleaned = _strip_untrusted_controls(arguments)
        unknown = set(cleaned) - _ALLOWED_ARGUMENTS
        if unknown:
            raise ValueError("包含不支持的顶层参数")

        if "target_player_id" not in cleaned:
            raise ValueError("缺少 target_player_id")
        target_ref = cleaned["target_player_id"]
        if type(target_ref) not in (int, str):
            raise ValueError("target_player_id 必须为玩家编号或玩家短码")
        resolved_player_id = player_id(state, target_ref)

        if "deal_spec" not in cleaned:
            raise ValueError("缺少 deal_spec")
        peace_value = cleaned.get("is_peace_negotiation", False)
        if type(peace_value) is not bool:
            raise ValueError("is_peace_negotiation 必须为布尔值")
        close_value = cleaned.get("close_after", True)
        if type(close_value) is not bool:
            raise ValueError("close_after 必须为布尔值")

        evaluate_mode = cleaned.get("evaluate_mode")
        if evaluate_mode is not None and (
            type(evaluate_mode) is not str or evaluate_mode not in _DEAL_EVALUATE_MODES
        ):
            raise ValueError("evaluate_mode 必须为合法询价模式或 null")

        normalized_deal = normalize_deal_spec(
            state,
            cleaned["deal_spec"],
            param_name="deal_spec",
            target_player_id=resolved_player_id,
            allow_empty=peace_value,
        )
        prepared = {
            "target_player_id": resolved_player_id,
            "deal_spec": normalized_deal,
            "evaluate_mode": evaluate_mode,
            "is_peace_negotiation": peace_value,
            "close_after": close_value,
        }
        prepared["evaluate_only"] = True
        _assert_no_confirm_token(prepared)
        return prepared
    except Exception:
        # 离开异常处理块后再抛出，避免在异常链中保留原始错误与令牌。
        pass
    raise ReadToolRejected(
        "INVALID_DEAL_EVALUATION_ARGUMENTS",
        "外交询价参数无效或实体引用无法解析。",
        _SYNC_HINT,
    ) from None


__all__ = ["build_deal_evaluation_tool_spec", "prepare_deal_evaluation_arguments"]

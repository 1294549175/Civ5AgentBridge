"""按原生只读目录校验调用参数，并用当前回合视野解析己方实体。

依赖红线
禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
禁止动态导入、直接标准输出及直接依赖 PIL。通道 B 只读，零游戏写入，
不核销确认令牌，不发起签约或状态变更写操作，仅复用既有的参数校验与实体解析只读辅助依赖。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from civ5_agent_console.schemas.orchestrator import ShortCodeEntityKindEnum

from .layer2_entities import native_id, resolve_target
from .layer2_read_catalog import NativeReadDefinition, ReadParamRule
from .layer2_state import AdapterState
from .layer2_write_faults import assert_no_embedded_confirm_token, ensure_pure_json_payload
from .short_codes import EntityKey


class ReadParamValidationError(ValueError):
    """携带只读参数拒绝原因和修正建议，供调用层生成结构化结果。"""

    def __init__(self, error_code: str, message: str, remediation: str) -> None:
        """保留结构化字段和标准异常消息，供调用方直接读取。"""
        super().__init__(message)
        self.error_code: str = error_code
        self.message: str = message
        self.remediation: str = remediation


_NATIVE_TYPES = {
    "int": (int,),
    "float": (int, float),
    "bool": (bool,),
    "str": (str,),
    "literal": (str,),
    "entity": (int, str),
    "path_targets": (list,),
}


def _validate_payload(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    """将外层 Mapping 复制为字典，再复用纯 JSON 和确认令牌检查。"""
    if arguments is None:
        return {}
    if not isinstance(arguments, Mapping):
        raise ReadParamValidationError("INVALID_PAYLOAD", "只读参数必须为对象。", "请传入 JSON 对象。")
    payload = dict(arguments)
    try:
        ensure_pure_json_payload(payload)
    except ValueError as exc:
        raise ReadParamValidationError(
            "INVALID_PAYLOAD", str(exc), "请使用字符串键和纯 JSON 值，数值必须有限。",
        ) from exc
    try:
        assert_no_embedded_confirm_token(payload)
    except ValueError as exc:
        raise ReadParamValidationError(
            "FORBIDDEN_CONFIRM_TOKEN", "只读参数禁止包含 confirm_token 字段。", "请移除所有层级的确认令牌字段。",
        ) from exc
    return payload


def _validate_object(
    value: dict[str, Any], rules: tuple[ReadParamRule, ...], path: str,
) -> dict[str, Any]:
    """用同一组字段规则校验封闭对象，并补齐目录声明的默认值。"""
    names = {rule.name for rule in rules}
    if value.keys() - names:
        raise ReadParamValidationError(
            "UNKNOWN_PARAMETER", f"{path} 包含未知字段。", "请仅传入工具规格声明的字段。",
        )

    prepared: dict[str, Any] = {}
    for rule in rules:
        field_path = f"{path}.{rule.name}"
        if rule.required and rule.name not in value:
            raise ReadParamValidationError(
                "MISSING_PARAMETER", f"缺少必填字段 {field_path}。", "请补充工具规格要求的字段。",
            )
        prepared[rule.name] = _validate_value(value.get(rule.name, rule.default), rule, field_path)
    return prepared


def _check_number(value: int | float, rule: ReadParamRule, path: str) -> None:
    """检查目录声明的开闭区间，保持 Python 整数比较的精度。"""
    if (
        (rule.ge is not None and value < rule.ge)
        or (rule.gt is not None and value <= rule.gt)
        or (rule.le is not None and value > rule.le)
        or (rule.lt is not None and value >= rule.lt)
    ):
        raise ReadParamValidationError(
            "OUT_OF_RANGE", f"{path} 超出允许范围。", "请按工具规格调整数值。",
        )


def _validate_targets(value: list[Any], rule: ReadParamRule, path: str) -> list[dict[str, Any]]:
    """按目录核对目标列表及每个封闭对象，并逐项重建以保留顺序和重复项。"""
    count = len(value)
    if (rule.min_items is not None and count < rule.min_items) or (
        rule.max_items is not None and count > rule.max_items
    ):
        raise ReadParamValidationError(
            "OUT_OF_RANGE", f"{path} 的目标数量超出允许范围。", "请按工具规格调整目标数量。",
        )
    prepared = []
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        if type(item) is not dict:
            raise ReadParamValidationError(
                "INVALID_PARAMETER_TYPE", f"{item_path} 必须为对象。", "请为每个目标传入坐标对象。",
            )
        prepared.append(_validate_object(item, rule.item_fields, item_path))
    return prepared


def _validate_value(value: Any, rule: ReadParamRule, path: str) -> Any:
    """严格验证字段类型和取值，避免布尔值或浮点值被隐式转成整数。"""
    if value is None and rule.nullable:
        return None
    if type(value) not in _NATIVE_TYPES[rule.kind]:
        raise ReadParamValidationError(
            "INVALID_PARAMETER_TYPE", f"{path} 的类型不符。", "请按工具规格传入对应的 JSON 类型。",
        )
    if (rule.kind == "literal" and value not in rule.enum_values) or (
        rule.const_value is not None and value is not rule.const_value
    ):
        raise ReadParamValidationError(
            "INVALID_PARAMETER_VALUE", f"{path} 的取值不符。", "请使用工具规格列出的允许值。",
        )
    if rule.kind in ("int", "float"):
        _check_number(value, rule, path)
    if rule.kind == "path_targets":
        return _validate_targets(value, rule, path)
    return value


def _check_dependencies(definition: NativeReadDefinition, prepared: dict[str, Any]) -> None:
    """校验目录声明的成组字段和条件必填规则，允许地图窗口跨卷绕边界。"""
    fields = definition.all_or_none
    present = sum(prepared[name] is not None for name in fields)
    if present not in (0, len(fields)):
        raise ReadParamValidationError(
            "INCOMPLETE_PARAMETER_GROUP", f"{'、'.join(fields)} 必须同时提供或同时留空。",
            "请补齐同组字段，或将它们一并留空。",
        )

    condition = definition.required_when
    if condition and prepared[condition.field] == condition.value and prepared[condition.required_field] is None:
        raise ReadParamValidationError(
            "MISSING_PARAMETER", f"{condition.field} 为 {condition.value} 时必须提供 {condition.required_field}。",
            f"请传入非空的 {condition.required_field}。",
        )


def _resolve_entity(state: AdapterState, rule: ReadParamRule, ref: str | int) -> int:
    """用当前视野唯一解析单位或城市，再核对实体属于当前玩家且可见。"""
    if type(ref) is str and not ref.strip():
        raise ReadParamValidationError(
            "INVALID_ENTITY_REFERENCE", f"{rule.name} 必须为非空实体引用。", "请使用当前实体短码或 ID。",
        )
    try:
        cache = state.require_cache()
    except ValueError as exc:
        raise ReadParamValidationError(
            "READ_CACHE_REQUIRED", f"当前回合视野不可用，无法解析 {rule.name}。", "请先同步回合上下文再重试。",
        ) from exc

    owner = native_id(cache.overview.active_player_id)
    kind = ShortCodeEntityKindEnum(rule.entity_slot)
    family: Literal["UNIT", "CITY"] = "UNIT" if kind is ShortCodeEntityKindEnum.OUR_UNIT else "CITY"
    rejection = ReadParamValidationError(
        "INVALID_ENTITY_REFERENCE", f"{rule.name} 无法解析为唯一可见的己方实体。",
        "请使用当前回合实体索引中的对应类别短码或 ID。",
    )
    try:
        _, raw_id = resolve_target(state, ref, family, required_kind=kind, owner_id=owner)
    except ValueError as exc:
        raise rejection from exc

    raw_id = native_id(raw_id)
    key = EntityKey(kind, owner, raw_id)
    if not any(obs.key == key and obs.visibility == "VISIBLE" for obs in cache.observations):
        raise rejection
    return raw_id


def prepare_native_arguments(
    state: AdapterState, definition: NativeReadDefinition, arguments: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """完成本地校验后解析非空实体槽，输出可直接传给原生只读工具的新字典。"""
    payload = _validate_payload(arguments)
    prepared = _validate_object(payload, definition.params, "arguments")
    _check_dependencies(definition, prepared)
    for rule in definition.params:
        if rule.entity_slot is not None and (ref := prepared[rule.name]) is not None:
            prepared[rule.name] = _resolve_entity(state, rule, ref)
    return prepared


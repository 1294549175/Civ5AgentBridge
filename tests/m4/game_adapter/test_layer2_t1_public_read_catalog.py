"""通过公开 B 通道验收只读工具目录、目录副本隔离与越权零下行。"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from copy import deepcopy
from functools import cache
import inspect
import json
from typing import Any
from unittest.mock import Mock

from jsonschema import Draft202012Validator
import pytest

from civ5_agent_console.mcp_server.server import create_civ5_mcp_server
from civ5_agent_console.orchestrator.game_adapter import GameAdapterBundle, create_game_adapter
from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StdioTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionManager
from civ5_agent_console.schemas.diplomacy import DealSpecDTO
from civ5_agent_console.schemas.llm import ToolCallDTO, ToolSpecDTO
from civ5_agent_console.schemas.orchestrator import ReadOnlyToolResultDTO, TacticalOverlayEnum
from civ5_agent_console.schemas.world_map import PreviewUnitPathRequestDTO


_ROLES = ("TIER1_ADVISOR", "TIER2_CHIEF")

# §5.1 是权限基准，MCP 注册提供签名和原始参数规格。
_NATIVE_READ_NAMES = (
    "get_turn_overview",
    "get_unit_context_and_candidates",
    "get_bridge_status",
    "wait_for_next_turn",
    "get_empire_intel",
    "get_city_detail",
    "get_progression_options",
    "get_city_production_options",
    "get_city_citizens",
    "get_pending_city_capture",
    "get_diplomacy_overview",
    "get_pending_diplo_prompt",
    "get_city_states_overview",
    "get_religion_overview",
    "get_ideology_and_special_choices",
    "get_trade_routes_overview",
    "get_espionage_overview",
    "get_world_congress_overview",
    "get_culture_and_tourism_overview",
    "get_victory_and_demographics",
    "get_game_metadata",
    "get_explored_map",
    "get_notifications",
    "get_tech_tree",
    "preview_unit_path",
)
_EXTENSION_NAMES = ("inspect_local_map", "evaluate_diplomatic_deal")

# 按 S3 任务进度 §5.1、§5.2 独立维护用途与限制片段，允许描述调整措辞和标点。
_EXPECTED_DESCRIPTION_FRAGMENTS = {
    "get_turn_overview": ("只读", "当前回合态势", "己方单位与城市", "视野内的敌军"),
    "get_unit_context_and_candidates": ("己方单位", "周边地块", "合法行动", "战损", "视野限制"),
    "get_bridge_status": (
        "仅返回回合序号", "按需请求", "结束回合阻塞", "不含路径", "运行模式", "会话", "心跳", "运维信息",
    ),
    "wait_for_next_turn": (
        "只读等待下一回合", "外交来访", "最多等待 5 秒", "无结束权或确认权", "不消费 A 收尾进度",
    ),
    "get_empire_intel": ("按范围", "己方经济", "资源明细", "视野内的敌情"),
    "get_city_detail": ("己方城市", "产出", "建筑", "可选购买报价"),
    "get_progression_options": ("只读", "科技", "社会政策", "单位晋升", "UNIT_PROMOTIONS", "非空 unit_id"),
    "get_city_production_options": ("只读", "单座己方城市", "生产候选", "队列", "可选不可用原因"),
    "get_city_citizens": ("只读", "单座己方城市", "市民", "专家", "地块分配"),
    "get_pending_city_capture": ("待决", "城市占领", "候选处置", "无权处置"),
    "get_diplomacy_overview": ("已遇存活主要文明", "外交关系", "条约", "可选报价池", "生效交易"),
    "get_pending_diplo_prompt": ("只读", "外交来访弹窗", "候选回应"),
    "get_city_states_overview": ("只读", "已遇城邦", "关系", "影响力", "已知任务"),
    "get_religion_overview": ("只读", "己方信仰", "宗教状态", "可用选项"),
    "get_ideology_and_special_choices": ("只读", "己方意识形态", "待决", "特殊选择"),
    "get_trade_routes_overview": ("己方商路槽位", "现行商路", "空闲商队或货船", "合法路线报价", "可换母城"),
    "get_espionage_overview": ("只读", "己方间谍", "可见的行动和目标"),
    "get_world_congress_overview": ("只读", "世界议会", "提案", "表决", "已知决议"),
    "get_culture_and_tourism_overview": ("只读", "文化", "旅游", "巨作", "可见的影响力进度"),
    "get_victory_and_demographics": ("只读", "可见的胜利进度", "人口统计"),
    "get_game_metadata": ("只读", "地图尺寸", "游戏速度", "本局基础信息"),
    "get_explored_map": ("分页", "已探索地块", "当前可见地块", "四个坐标", "全部非空或全部留空"),
    "get_notifications": ("只读", "当前玩家", "游戏通知"),
    "get_tech_tree": ("只读", "科技树", "依赖", "研究规划"),
    "preview_unit_path": ("只读预估", "己方单位", "1 至 16 个目标格", "路线", "到达回合", "未探索", "可达性未知"),
    "inspect_local_map": ("可见实体", "地图坐标", "局部态势图", "战术图层", "地块刷新"),
    "evaluate_diplomatic_deal": ("仅询价", "双边外交交易", "不提交成交"),
}

_ENTITY_SLOTS = {
    "get_unit_context_and_candidates": "unit_id",
    "get_progression_options": "unit_id",
    "get_trade_routes_overview": "unit_id",
    "preview_unit_path": "unit_id",
    "get_city_detail": "city_id",
    "get_city_production_options": "city_id",
    "get_city_citizens": "city_id",
}
_VIRTUAL_FORBIDDEN_NAMES = (
    "submit_command",
    "submit_plan",
    "submit_advisor_directive",
    "submit_diplo_response",
    "submit_tactical_plan",
    "submit_turn_plan",
    "request_handoff",
    "request_review",
    "request_human_input",
    "request_grant_escalation",
    "request_human_approval",
    "read_handoff_history",
)
_SESSION_CONTROL_NAMES = {"end_turn", "save_turn_snapshot", "load_turn_snapshot", "switch_to_live"}


@cache
def _registered_tools() -> tuple[dict[str, Any], dict[str, inspect.Signature]]:
    """离线读取真实 MCP 注册条目和函数签名，复用同一批注册数据做目录与权限对账。"""
    server = create_civ5_mcp_server(object(), log_level="CRITICAL")
    tools = asyncio.run(server.list_tools())
    by_name = {tool.name: tool for tool in tools}
    assert len(by_name) == len(tools), "MCP 注册名称重复"
    signatures = {
        name: inspect.signature(server._tool_manager.get_tool(name).fn)
        for name in by_name
    }
    return by_name, signatures


def _forbidden_native_names() -> tuple[str, ...]:
    """从注册全集扣除独立的只读名录，让每个实际注册的禁止名称进入矩阵。"""
    tools, _ = _registered_tools()
    return tuple(sorted(tools.keys() - set(_NATIVE_READ_NAMES)))


class _OfflineAssetStore:
    """满足真实工厂的端口校验，并将目录操作误触资产端口视为失败。"""

    async def put_png(self, *args: Any, **kwargs: Any) -> None:
        """捕获意外的资产写入。"""
        pytest.fail("目录操作不应写入资产")

    def resolve_local_path(self, image_ref_id: str) -> None:
        """捕获意外的资产路径解析。"""
        pytest.fail("目录操作不应解析资产路径")

    async def get_asset_meta(self, image_ref_id: str) -> None:
        """捕获意外的资产元数据读取。"""
        pytest.fail("目录操作不应读取资产元数据")

    async def list_turn_assets(self, game_id: str, turn_number: int) -> None:
        """捕获意外的回合资产列举。"""
        pytest.fail("目录操作不应列举回合资产")


@pytest.fixture
def bundle(monkeypatch: pytest.MonkeyPatch) -> Iterator[GameAdapterBundle]:
    """经公开工厂保留真实会话对象，用哨兵记录并截断启动、传输创建和下行。"""
    session_calls = {}
    for method in ("start", "reconnect", "_start_locked", "_create_transport_context", "call_tool"):
        guard = Mock(side_effect=AssertionError(f"离线目录验收触发 MCP {method}"))
        monkeypatch.setattr(McpSessionManager, method, guard)
        session_calls[method] = guard

    adapter = create_game_adapter(
        config=GameAdapterTransportConfig(
            transport="stdio",
            stdio=StdioTransportConfig(command="unused-civ5-mcp"),
        ),
        asset_store=_OfflineAssetStore(),
    )
    try:
        assert isinstance(adapter, GameAdapterBundle)
        yield adapter
    finally:
        asyncio.run(adapter.game_port.aclose())
        for guard in session_calls.values():
            guard.assert_not_called()


def _without_schema_annotations(value: Any) -> Any:
    """递归去除展示用的标题和说明，保留所有影响参数校验和默认值的键。"""
    if isinstance(value, dict):
        if "description" in value:
            assert value["description"].strip()
        return {
            key: _without_schema_annotations(item)
            for key, item in value.items()
            if key not in {"title", "description"}
        }
    if isinstance(value, list):
        return [_without_schema_annotations(item) for item in value]
    return value


def _native_field_types(field: dict[str, Any]) -> dict[str, Any]:
    """将注册 Schema 的纯类型 anyOf 转成等价类型数组，保留复杂分支。"""
    variants = field.get("anyOf", [])
    if variants and all(set(variant) == {"type"} for variant in variants):
        return {
            **{key: value for key, value in field.items() if key != "anyOf"},
            "type": [variant["type"] for variant in variants],
        }
    return field


def _native_expected_schema(name: str) -> dict[str, Any]:
    """从 MCP 签名和工具注册 Schema 推导原生规格，并叠加 §5.1 约束。"""
    tools, signatures = _registered_tools()
    tool = tools[name]
    registered = _without_schema_annotations(tool.input_schema)
    parameters = signatures[name].parameters
    properties = registered["properties"]
    assert tuple(properties) == tuple(parameters)
    required = [key for key, parameter in parameters.items() if parameter.default is inspect.Parameter.empty]
    assert registered.get("required", []) == required
    for key, parameter in parameters.items():
        if key in required:
            assert "default" not in properties[key]
        else:
            default = properties[key]["default"]
            assert type(default) is type(parameter.default) and default == parameter.default

    fields = {key: _native_field_types(rule) for key, rule in properties.items()}
    expected = {**registered, "properties": fields, "required": required, "additionalProperties": False}
    if slot := _ENTITY_SLOTS.get(name):
        native_types = fields[slot]["type"]
        assert native_types == ("integer" if slot in required else ["integer", "null"])
        fields[slot]["type"] = ["integer", "string"] if slot in required else ["integer", "string", "null"]

    if name == "wait_for_next_turn":
        fields["timeout_sec"].update(default=1.0, exclusiveMinimum=0, maximum=5)
        fields["after_turn_seq"]["minimum"] = 0
        fields["interrupt_on_diplo_prompt"].update(default=True, const=True)
    elif name == "get_explored_map":
        fields["page"]["minimum"] = 1
        fields["page_size"].update(minimum=1, maximum=400)
        coords = ["x1", "y1", "x2", "y2"]
        expected["anyOf"] = [
            {"properties": {coord: {"type": "null"} for coord in coords}},
            {
                "properties": {coord: {"not": {"type": "null"}} for coord in coords},
                "required": coords,
            },
        ]
    elif name == "get_progression_options":
        expected["if"] = {
            "properties": {"scope": {"const": "UNIT_PROMOTIONS"}}, "required": ["scope"],
        }
        expected["then"] = {
            "properties": {"unit_id": {"not": {"type": "null"}}}, "required": ["unit_id"],
        }
    elif name == "preview_unit_path":
        dto = _without_schema_annotations(PreviewUnitPathRequestDTO.model_json_schema())
        targets = dto["properties"]["targets"]
        assert (targets["minItems"], targets["maxItems"]) == (1, 16)
        target = dto["$defs"]["PathPreviewTargetSpecDTO"]
        target["properties"]["label"] = _native_field_types(target["properties"]["label"])
        target["additionalProperties"] = False
        fields["targets"].update(targets, items=target)
    return expected


def _local_map_expected_schema() -> dict[str, Any]:
    """按 §5.2 展开局部图字段、八层枚举和互斥定位分支。"""
    overlay_values = [item.value for item in TacticalOverlayEnum]
    assert len(overlay_values) == 8
    coordinate_fields = ("threat_coords", "range_coords", "reachable_coords", "path_coords", "zoc_coords", "focus_coords")
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "anchor_ref": {"type": ["string", "integer"]},
            "center_x": {"type": "integer"},
            "center_y": {"type": "integer"},
            "radius": {"type": "integer", "minimum": 0, "default": 6},
            "zoom_scale": {"type": "number", "exclusiveMinimum": 0, "default": 1.0},
            "overlays": {
                "type": "array", "items": {"type": "string", "enum": overlay_values},
                "uniqueItems": True, "default": [],
            },
            "refresh_tiles": {"type": "boolean", "default": False},
            "focus_refs": {"type": "array", "items": {"type": ["string", "integer"]}, "default": []},
            **{
                field: {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                }
                for field in coordinate_fields
            },
        },
        "oneOf": [
            {"required": ["anchor_ref"], "not": {"anyOf": [{"required": ["center_x"]}, {"required": ["center_y"]}]}},
            {"required": ["center_x", "center_y"], "not": {"required": ["anchor_ref"]}},
        ],
    }


def _deal_expected_schema() -> dict[str, Any]:
    """以注册询价参数和交易 DTO 为基准，展开 §5.2 可见字段和 E4 条目别名。"""
    tools, _ = _registered_tools()
    registered = _without_schema_annotations(tools["propose_or_execute_deal"].input_schema)
    deal = _without_schema_annotations(DealSpecDTO.model_json_schema())
    definitions = deal.pop("$defs")
    deal["additionalProperties"] = False
    item = definitions["DealItemSpecDTO"]
    item["additionalProperties"] = False

    fields = item["properties"]
    for field in ("city_id", "third_party_player_id"):
        fields[field]["anyOf"] = [{"type": "integer"}, {"type": "string"}, {"type": "null"}]
    fields.update(
        item_type=fields["type"],
        gold=fields["amount"],
        gpt=fields["amount"],
        gold_per_turn=fields["amount"],
        resource_type=fields["resource"],
        resource_id=fields["resource"],
        city_x=fields["x"],
        city_y=fields["y"],
    )
    assert item.pop("required") == ["type"]
    item["anyOf"] = [{"required": ["type"]}, {"required": ["item_type"]}]
    registered_fields = registered["properties"]
    return {
        "type": "object",
        "additionalProperties": False,
        "$defs": definitions,
        "properties": {
            "target_player_id": {"oneOf": [{"type": "integer"}, {"type": "string"}]},
            "deal_spec": deal,
            **{key: registered_fields[key] for key in ("evaluate_mode", "is_peace_negotiation", "close_after")},
        },
        "required": ["target_player_id", "deal_spec"],
    }


_EXPECTED_SCHEMA_BUILDERS = {
    "inspect_local_map": _local_map_expected_schema,
    "evaluate_diplomatic_deal": _deal_expected_schema,
}


def test_layer2_public_read_catalog_names_and_role_parity(bundle: GameAdapterBundle) -> None:
    """检查两角色按设计列出相同的 27 项，规格全部字段一致，且名称无重复。"""
    port = bundle.readonly_tools_port
    advisor = port.list_tool_specs(_ROLES[0])
    chief = port.list_tool_specs(_ROLES[1])
    for specs in (advisor, chief):
        names = tuple(spec.name for spec in specs)
        assert len(names) == len(set(names)) == 27
        assert names[:len(_NATIVE_READ_NAMES)] == _NATIVE_READ_NAMES
        assert set(names[len(_NATIVE_READ_NAMES):]) == set(_EXTENSION_NAMES)
        assert set(names) == _EXPECTED_DESCRIPTION_FRAGMENTS.keys()
    assert [spec.model_dump() for spec in advisor] == [spec.model_dump() for spec in chief]


@pytest.mark.parametrize("name", _NATIVE_READ_NAMES + _EXTENSION_NAMES, ids=str)
@pytest.mark.parametrize("role", _ROLES, ids=str)
def test_layer2_public_read_catalog_schema_matches_contract(
    bundle: GameAdapterBundle, role: str, name: str,
) -> None:
    """逐角色逐工具验证描述的用途与限制，同时对账机器可读参数规格。"""
    builder = _EXPECTED_SCHEMA_BUILDERS.get(name)
    expected = builder() if builder is not None else _native_expected_schema(name)
    spec, = (entry for entry in bundle.readonly_tools_port.list_tool_specs(role) if entry.name == name)
    assert isinstance(spec, ToolSpecDTO)
    missing = [fragment for fragment in _EXPECTED_DESCRIPTION_FRAGMENTS[name] if fragment not in spec.description]
    assert not missing, (role, name, missing, spec.description)
    schema = spec.parameters_json_schema
    Draft202012Validator.check_schema(schema)
    actual = _without_schema_annotations(schema)
    assert actual == expected, (role, name)
    # JSON 编码比较可区分 Python 视为相等的 1、1.0 和 True。
    assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), (role, name)


def _mutate_schema(value: Any) -> None:
    """篡改每个嵌套字典和列表，验证属性、分支、枚举及定义都没有共享副本。"""
    if isinstance(value, dict):
        for item in value.values():
            _mutate_schema(item)
        value["test-only"] = "polluted"
    elif isinstance(value, list):
        for item in value:
            _mutate_schema(item)
        value.append("polluted")


@pytest.mark.parametrize("role", _ROLES, ids=str)
def test_layer2_public_read_catalog_deep_copy(bundle: GameAdapterBundle, role: str) -> None:
    """用任一角色的返回值做破坏性修改，同时检查在手副本和两个角色的新副本。"""
    port = bundle.readonly_tools_port
    existing = {other: port.list_tool_specs(other) for other in _ROLES}
    baseline = deepcopy(existing)
    modified = port.list_tool_specs(role)
    for spec in modified:
        _mutate_schema(spec.parameters_json_schema)
    modified[0].name = "polluted_name"
    modified[0].description = "polluted"
    modified.reverse()
    modified.pop()

    assert existing == baseline
    for other in _ROLES:
        assert port.list_tool_specs(other) == baseline[other]


def _assert_read_rejection(result: ReadOnlyToolResultDTO, call: ToolCallDTO, code: str, hint: str) -> None:
    """核验回执关联、业务拒绝分类及明确的下一步操作提示。"""
    assert isinstance(result, ReadOnlyToolResultDTO)
    assert (result.call_id, result.tool_name) == (call.call_id, call.tool_name)
    assert result.ok is False and result.is_infra_fault is False
    assert result.fault is None
    assert result.content_text.strip()
    assert f"[{code}]" in result.content_text
    assert "纠偏建议" in result.content_text
    assert hint in result.content_text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role",
    (
        pytest.param("REFEREE", id="referee"),
        pytest.param("", id="empty"),
        pytest.param("tier1_advisor", id="lowercase"),
        pytest.param(None, id="none"),
    ),
)
async def test_layer2_public_read_catalog_invalid_role(bundle: GameAdapterBundle, role: Any) -> None:
    """用合法只读名称验证非法角色在列举与调用两个公开入口均先被拒绝。"""
    port = bundle.readonly_tools_port
    with pytest.raises(ValueError, match="角色"):
        port.list_tool_specs(role)
    call = ToolCallDTO(call_id="invalid-role", tool_name="get_turn_overview")
    result = await port.invoke_tool(role, call, game_id="offline-game", turn_number=12)
    _assert_read_rejection(result, call, "INVALID_ROLE", "请使用一级顾问或二级主策角色")


def test_layer2_public_read_catalog_forbidden_registry_partition() -> None:
    """锁定真实注册全集、动态禁止集合和两类额外名称的边界。"""
    tools, _ = _registered_tools()
    read_names = set(_NATIVE_READ_NAMES)
    forbidden_names = set(_forbidden_native_names())
    virtual_names = set(_VIRTUAL_FORBIDDEN_NAMES)

    assert len(tools) == 55
    assert len(read_names) == 25
    assert len(forbidden_names) == 30
    assert read_names.isdisjoint(forbidden_names)
    assert read_names | forbidden_names == tools.keys()
    assert _SESSION_CONTROL_NAMES <= forbidden_names
    assert len(forbidden_names - _SESSION_CONTROL_NAMES) == 26
    assert len(virtual_names) == len(_VIRTUAL_FORBIDDEN_NAMES) == 12
    assert virtual_names.isdisjoint(tools.keys() | set(_EXTENSION_NAMES))


@pytest.mark.asyncio
@pytest.mark.parametrize("role", _ROLES, ids=str)
@pytest.mark.parametrize("tool_name", _forbidden_native_names() + _VIRTUAL_FORBIDDEN_NAMES, ids=str)
async def test_layer2_public_read_catalog_forbidden_tool(
    bundle: GameAdapterBundle, role: str, tool_name: str,
) -> None:
    """逐角色逐名验证越权拒绝，回执应提示从只读清单重新选择。"""
    call = ToolCallDTO(call_id=f"blocked-{role}-{tool_name}", tool_name=tool_name)
    result = await bundle.readonly_tools_port.invoke_tool(role, call, game_id="offline-game", turn_number=12)
    _assert_read_rejection(result, call, "TOOL_NOT_ALLOWED", "请从当前角色的只读清单选择工具")

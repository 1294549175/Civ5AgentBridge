"""通过真实只读 stdio MOCK 对账 E6 目录、传输调用和关闭行为。"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Any, Literal, Never, cast

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, PaginatedRequestParams
import pytest

from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StdioTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_read_tools import ReadOnlyToolOperations
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionStateEnum
from civ5_agent_console.orchestrator.game_adapter.short_codes import parse_entity_raw_id
from civ5_agent_console.schemas.bridge import SnapshotV2Document
from civ5_agent_console.schemas.game_state import (
    CitySummaryDTO,
    EconomyDTO,
    PolicyOptionsDTO,
    ResearchOptionsDTO,
    TurnOverviewDTO,
    UnitSummaryDTO,
)
from civ5_agent_console.schemas.llm import ToolCallDTO, ToolSpecDTO
from civ5_agent_console.schemas.orchestrator import ReadOnlyToolResultDTO, TurnSyncContextDTO

from .test_layer0_integration import PYTHON_ENV, ROOT, stdio_processes
from .test_layer1_perception_unit import DiskStore
from .test_layer2_e3_integration import _close_and_verify_processes, _record_process_pids

_Role = Literal["TIER1_ADVISOR", "TIER2_CHIEF"]
_ROLES: tuple[_Role, ...] = ("TIER1_ADVISOR", "TIER2_CHIEF")
_GAME_ID = "e6-4-read-only-stdio-mock"
_TURN = 45
_GOLD = 265
_UNIT_ID = 101
_CITY_ID = 41
_SNAPSHOT_RELATIVE = Path("snapshots") / "input.json"
# MOCK 世界系统提供同 ID 的商队明细，快照也须包含该单位以生成己方短码。
_CARAVAN_ID = 5001
_ENTITY_SLOTS = {
    ("get_unit_context_and_candidates", "unit_id"): {"integer", "string"},
    ("get_city_detail", "city_id"): {"integer", "string"},
    ("get_city_production_options", "city_id"): {"integer", "string"},
    ("get_city_citizens", "city_id"): {"integer", "string"},
    ("get_progression_options", "unit_id"): {"integer", "string", "null"},
    ("get_trade_routes_overview", "unit_id"): {"integer", "string", "null"},
    ("preview_unit_path", "unit_id"): {"integer", "string"},
}
_TARGETS = [
    {"target_x": 3, "target_y": 2, "label": "东侧"},
    {"target_x": 2, "target_y": 3, "label": "南侧"},
    {"target_x": 3, "target_y": 2, "label": "同格另名"},
    {"target_x": 3, "target_y": 2, "label": "东侧"},
]
_UNREGISTERED_FORBIDDEN_TOOLS = (
    "submit_advisor_directive", "submit_diplo_response", "submit_tactical_plan",
    "request_human_input", "request_grant_escalation",
    "submit_command", "submit_plan", "submit_turn_plan",
    "request_handoff", "request_review", "request_human_approval",
    "read_handoff_history", "inspect_local_map", "evaluate_diplomatic_deal",
)
_EXPECTED_NATIVE_NONREAD_TOOLS = frozenset({
    "execute_unit_step", "execute_city_attack", "purchase_city_asset", "set_city_production",
    "set_research_tech", "adopt_policy", "promote_unit", "end_turn", "save_turn_snapshot",
    "load_turn_snapshot", "switch_to_live", "execute_unit_mission", "manage_trade_unit",
    "manage_espionage", "execute_world_congress_action", "manage_great_works", "found_pantheon",
    "found_or_enhance_religion", "set_faith_purchase_preference", "choose_ideology",
    "choose_free_great_person", "choose_archaeology_action", "propose_or_execute_deal",
    "execute_diplomacy_action", "respond_to_diplo_prompt", "execute_city_state_action",
    "resolve_city_capture", "manage_city_status", "manage_city_citizens",
    "manage_city_queue_and_buildings",
})
_KEY_FIELDS: dict[str, dict[str, type]] = {
    "get_turn_overview": {"turn_number": int, "our_units": list, "our_cities": list},
    "get_unit_context_and_candidates": {"unit": dict, "surrounding_tiles": list, "candidate_actions": list},
    "get_bridge_status": {"turn_overview_auto_seq": int},
    "wait_for_next_turn": {"synced": bool, "waited_ms": int, "turn_seq": int, "overview": dict},
    "get_empire_intel": {"scope": str, "economy": dict, "visibility": dict},
    "get_city_detail": {"city": dict, "yields": dict},
    "get_progression_options": {"scope": str, "unit_promotions": dict},
    "get_city_production_options": {"city_id": int, "production_queue": list},
    "get_city_citizens": {"city_id": int, "population": int, "worked_plots": list},
    "get_pending_city_capture": {"has_pending_capture": bool, "available_decisions": list},
    "get_diplomacy_overview": {"turn": int, "major_civs": list, "current_deals": list},
    "get_pending_diplo_prompt": {"turn": int, "has_pending_prompt": bool, "available_responses": list},
    "get_city_states_overview": {"turn": int, "city_states": list},
    "get_religion_overview": {"religion_disabled": bool, "faith": int, "player_beliefs": list},
    "get_ideology_and_special_choices": {"ideology": dict, "great_person_choices": dict, "archaeology": dict},
    "get_trade_routes_overview": {"trade_units": list, "active_routes": list},
    "get_espionage_overview": {"espionage_enabled": bool, "spies": list, "city_targets": list},
    "get_world_congress_overview": {"league_founded": bool, "members": list, "active_resolutions": list},
    "get_culture_and_tourism_overview": {"my_tourism": int, "influence_matrix": list},
    "get_victory_and_demographics": {"current_turn": int, "demographics": dict, "victories": dict},
    "get_game_metadata": {"current_turn": int, "map_width": int, "map_height": int},
    "get_explored_map": {"page": int, "page_size": int, "tiles": list},
    "get_notifications": {"turn_number": int, "count": int, "notifications": list},
    "get_tech_tree": {"researched_count": int, "total_count": int, "techs": list},
    "preview_unit_path": {"unit_id": int, "origin_x": int, "results": list},
}
_REQUIRED = {
    "get_unit_context_and_candidates": {"unit_id"},
    "get_city_detail": {"city_id"},
    "get_city_production_options": {"city_id"},
    "get_city_citizens": {"city_id"},
    "preview_unit_path": {"unit_id", "targets"},
}
_NATIVE_DEFAULTS = {
    "get_unit_context_and_candidates": {"radius": 3},
    "get_bridge_status": {"include_end_turn_status": True},
    "wait_for_next_turn": {"timeout_sec": 60.0, "after_turn_seq": None, "interrupt_on_diplo_prompt": True},
    "get_empire_intel": {"scope": "ALL", "include_details": False},
    "get_city_detail": {"include_purchasable": True},
    "get_progression_options": {"scope": "ALL", "unit_id": None},
    "get_city_production_options": {"include_unavailable": True},
    "get_diplomacy_overview": {"include_tradeable": True, "include_current_deals": True},
    "get_trade_routes_overview": {"unit_id": None},
    "get_explored_map": {
        "page": 1, "page_size": 200, "x1": None, "y1": None, "x2": None, "y2": None,
        "only_visible": False,
    },
    "preview_unit_path": {"ignore_friendly_blocking": True},
}
_SCOPE_ENUMS = {
    "get_empire_intel": {"ALL", "ECONOMY", "VISIBILITY"},
    "get_progression_options": {"ALL", "RESEARCH", "POLICY", "UNIT_PROMOTIONS"},
}
_BLOCKED_MARKERS = ("READ_ONLY_BLOCKED", "READ_ONLY_MODE", '"blocked_by"')


@pytest.fixture
def readonly_stdio(tmp_path: Path) -> StdioTransportConfig:
    """在仓外生成可重复的回合快照，隔离子进程工作目录、快照和感知资产。"""
    assert not tmp_path.resolve().is_relative_to(ROOT)
    # MOCK 启动守卫要求绝对输入路径位于配置的快照目录内。
    snapshot = tmp_path / _SNAPSHOT_RELATIVE
    snapshot.parent.mkdir()
    document = SnapshotV2Document(
        scenario_id=_GAME_ID,
        initial_overview=TurnOverviewDTO(
            turn_number=_TURN,
            player_civ="CIVILIZATION_CHINA",
            our_units=[
                UnitSummaryDTO(
                    unit_id=_UNIT_ID, name="勇士", unit_type="UNIT_WARRIOR",
                    x=2, y=2, hp=100, moves_left=2, max_moves=2, can_act=True,
                ),
                UnitSummaryDTO(
                    unit_id=_CARAVAN_ID, name="商队", unit_type="UNIT_CARAVAN",
                    x=1, y=1, hp=100, moves_left=2, max_moves=2, can_act=True,
                ),
            ],
            our_cities=[CitySummaryDTO(city_id=_CITY_ID, name="北京", x=1, y=1, pop=4, hp=200)],
        ),
        economy=EconomyDTO(gold=_GOLD),
        map_tiles=[
            {"x": x, "y": y, "terrain": "TERRAIN_GRASS"}
            for y in range(6) for x in range(6)
        ],
        research_options=ResearchOptionsDTO(science_disabled=True),
        policy_options=PolicyOptionsDTO(policies_disabled=True),
    )
    snapshot.write_text(document.model_dump_json(), encoding="utf-8")
    return StdioTransportConfig.for_civ5_mcp(
        mock_snapshot_path=snapshot, snapshots_dir=snapshot.parent, read_only=True, cwd=tmp_path,
        python_executable=sys._base_executable,
        env={**PYTHON_ENV, "PYTHONDONTWRITEBYTECODE": "1"},
    )


async def _read_mcp_schemas(session: ClientSession) -> dict[str, dict[str, Any]]:
    """用 SDK 读取所有 tools/list 分页，并拒绝重复的工具声明。"""
    schemas = {}
    page = await session.list_tools()
    while True:
        for tool in page.tools:
            assert tool.name not in schemas
            schemas[tool.name] = tool.input_schema
        if page.next_cursor is None:
            return schemas
        page = await session.list_tools(params=PaginatedRequestParams(cursor=page.next_cursor))


async def _list_mcp_schemas(
    config: StdioTransportConfig, processes: list[Any], seen_pids: set[int],
) -> dict[str, dict[str, Any]]:
    """独立启动真实 MCP 会话，验证离线列举无需连接适配器。"""
    params = StdioServerParameters(
        command=config.command, args=list(config.args), env=dict(config.env or {}), cwd=config.cwd,
    )
    async with asyncio.timeout(30):
        async with stdio_client(params) as (reader, writer):
            _record_process_pids(processes, seen_pids)
            assert len(processes) == 1 and processes[0].returncode is None
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                return await _read_mcp_schemas(session)


def _assert_schema_parameters(
    name: str, schema: dict[str, Any], defaults: dict[str, Any],
) -> None:
    """检查完整参数键、必填集、默认值和默认值类型，避免把布尔值当成整数。"""
    required = _REQUIRED.get(name, set())
    assert schema["type"] == "object", name
    assert set(schema.get("required", [])) == required, name
    assert set(schema["properties"]) == required | defaults.keys(), name
    actual_defaults = {
        key: item["default"] for key, item in schema["properties"].items() if "default" in item
    }
    assert actual_defaults == defaults, name
    for key, value in defaults.items():
        assert type(actual_defaults[key]) is type(value), (name, key)
    if name in _SCOPE_ENUMS:
        assert set(schema["properties"]["scope"]["enum"]) == _SCOPE_ENUMS[name], name


def _parameter_types(schema: dict[str, Any]) -> set[str]:
    """将 SDK 的可空 anyOf 与 B 侧 type 联合转换为可直接比较的类型集。"""
    if "anyOf" in schema:
        return {item["type"] for item in schema["anyOf"]}
    declared = schema["type"]
    return {declared} if isinstance(declared, str) else set(declared)


def _assert_native_schema(name: str, schema: dict[str, Any]) -> None:
    """锁定真实 SDK 声明，明确记录只在 B 侧规格中补充的约束。"""
    _assert_schema_parameters(name, schema, _NATIVE_DEFAULTS.get(name, {}))
    # SDK 顶层参数对象省略闭合声明，B 侧显式设置 additionalProperties=False。
    assert "additionalProperties" not in schema, name
    properties = schema["properties"]
    if name == "wait_for_next_turn":
        assert {"minimum", "exclusiveMinimum", "maximum"}.isdisjoint(properties["timeout_sec"])
        assert "const" not in properties["interrupt_on_diplo_prompt"]
    if name == "get_explored_map":
        for field in ("page", "page_size"):
            assert {"minimum", "maximum"}.isdisjoint(properties[field]), field
    if name == "preview_unit_path":
        targets = properties["targets"]
        assert {"minItems", "maxItems"}.isdisjoint(targets)
        assert targets["items"] == {"type": "object", "additionalProperties": True}


def _assert_b_schema(spec: ToolSpecDTO, native: dict[str, Any]) -> None:
    """逐项对账共同字段，并检查 B 侧实体槽、等待及封闭规格。"""
    name = spec.name
    schema = spec.parameters_json_schema
    defaults = _NATIVE_DEFAULTS.get(name, {}).copy()
    if name == "wait_for_next_turn":
        defaults["timeout_sec"] = 1.0
    _assert_schema_parameters(name, schema, defaults)
    assert schema["additionalProperties"] is False, name

    properties = schema["properties"]
    for key, prop in properties.items():
        native_types = _parameter_types(native["properties"][key])
        expected_types = _ENTITY_SLOTS.get((name, key), native_types)
        if (name, key) in _ENTITY_SLOTS:
            assert native_types == expected_types - {"string"}, (name, key)
        assert _parameter_types(prop) == expected_types, (name, key)

    if name == "wait_for_next_turn":
        timeout = properties["timeout_sec"]
        assert timeout["exclusiveMinimum"] == 0 and timeout["maximum"] == 5.0
        assert {"minimum", "exclusiveMaximum"}.isdisjoint(timeout)
        assert properties["after_turn_seq"]["minimum"] == 0
        assert properties["interrupt_on_diplo_prompt"]["const"] is True
    if name == "get_explored_map":
        assert properties["page"]["minimum"] == 1
        assert properties["page_size"]["minimum"] == 1
        assert properties["page_size"]["maximum"] == 400
        window = ("x1", "y1", "x2", "y2")
        assert schema["anyOf"] == [
            {"properties": {key: {"type": "null"} for key in window}},
            {
                "properties": {key: {"not": {"type": "null"}} for key in window},
                "required": list(window),
            },
        ]
    if name == "get_progression_options":
        assert schema["if"] == {
            "properties": {"scope": {"const": "UNIT_PROMOTIONS"}}, "required": ["scope"],
        }
        assert schema["then"] == {
            "properties": {"unit_id": {"not": {"type": "null"}}}, "required": ["unit_id"],
        }
    if name == "preview_unit_path":
        targets = properties["targets"]
        assert targets["minItems"] == 1 and targets["maxItems"] == 16
        item = targets["items"]
        assert item["type"] == "object" and item["additionalProperties"] is False
        assert set(item["required"]) == {"target_x", "target_y"}
        fields = item["properties"]
        assert {key: _parameter_types(value) for key, value in fields.items()} == {
            "target_x": {"integer"}, "target_y": {"integer"}, "label": {"string", "null"},
        }
        assert {key: value["default"] for key, value in fields.items() if "default" in value} == {
            "label": None,
        }


@pytest.mark.asyncio
async def test_layer2_e6_integration_catalog(tmp_path, readonly_stdio, stdio_processes):
    """先离线列举两角色目录，再逐名对账真实只读 MOCK 暴露的工具和参数键。"""
    state = AdapterState(
        config=GameAdapterTransportConfig(stdio=readonly_stdio), asset_store=DiskStore(tmp_path),
    )
    seen_pids: set[int] = set()
    try:
        operations = ReadOnlyToolOperations(state)
        local = {role: operations.list_tool_specs(role) for role in _ROLES}
        assert not stdio_processes
        assert state._session.state is McpSessionStateEnum.IDLE

        schemas = await _list_mcp_schemas(readonly_stdio, stdio_processes, seen_pids)
        # --read-only 在执行端拦截写工具，tools/list 仍包含写工具的声明。
        expected_reads = set(_KEY_FIELDS)
        assert len(expected_reads) == 25 and expected_reads <= schemas.keys()
        assert _EXPECTED_NATIVE_NONREAD_TOOLS <= schemas.keys() - expected_reads
        for name in expected_reads:
            _assert_native_schema(name, schemas[name])
        for specs in local.values():
            assert len(specs) == 25 and {spec.name for spec in specs} == expected_reads
            for spec in specs:
                _assert_b_schema(spec, schemas[spec.name])
        assert state._session.state is McpSessionStateEnum.IDLE
    finally:
        await _close_and_verify_processes(state, stdio_processes, seen_pids)


@dataclass
class _WireCall:
    """记录由真实 SDK 发送的请求及收到的回包，用于定位下行与投影差异。"""

    name: str
    arguments: dict[str, Any]
    reply: CallToolResult | None = None

    def payload(self) -> dict[str, Any]:
        """从 MCP 原始成功回包读取业务对象，保留待裁剪的字段。"""
        assert self.reply is not None and self.reply.is_error is False, self.name
        _assert_unblocked(self.name, self.reply.model_dump_json())
        payload = self.reply.structured_content
        if not payload:
            text_block = next(block for block in self.reply.content if block.type == "text")
            _assert_unblocked(self.name, text_block.text)
            payload = json.loads(text_block.text)
        assert isinstance(payload, dict) and payload, self.name
        return payload


def _assert_unblocked(name: str, reply_json: str) -> None:
    """识别 SDK 文本、结构化回包及投影中可能伪装为成功的只读拦截。"""
    for marker in _BLOCKED_MARKERS:
        assert marker not in reply_json, (name, marker)


def _assert_key_fields(name: str, payload: dict[str, Any]) -> None:
    """逐项核对工具领域字段，确保回包具备原生业务结构。"""
    for field, expected_type in _KEY_FIELDS[name].items():
        assert field in payload, (name, field, "缺少字段")
        assert type(payload[field]) is expected_type, (name, field, type(payload[field]))


async def _invoke(
    operations: ReadOnlyToolOperations, role: _Role, call: ToolCallDTO,
    game_id: str, turn_number: int, *, deadline: float = 15,
) -> ReadOnlyToolResultDTO:
    """以真实调用入口获取有界回执，并核对所有分支的关联标识。"""
    result = await asyncio.wait_for(
        operations.invoke_tool(role, call, game_id=game_id, turn_number=turn_number), deadline,
    )
    assert (result.call_id, result.tool_name) == (call.call_id, call.tool_name)
    return result


def _native_arguments(context: TurnSyncContextDTO, *, include_status: bool) -> dict[str, dict[str, Any]]:
    """从首同步取得实体短码，再分两角色覆盖状态开关和商路可空槽。"""
    short_codes = {parse_entity_raw_id(entry): entry.short_code for entry in context.short_codes}
    unit, city, caravan = (short_codes[entity_id] for entity_id in (_UNIT_ID, _CITY_ID, _CARAVAN_ID))
    assert (unit, city, caravan) == ("U1", "C1", "U2")
    return {
        "get_unit_context_and_candidates": {"unit_id": unit},
        "get_city_detail": {"city_id": city},
        "get_city_production_options": {"city_id": city},
        "get_city_citizens": {"city_id": city},
        "get_progression_options": {"scope": "UNIT_PROMOTIONS", "unit_id": unit},
        "get_trade_routes_overview": {"unit_id": None if include_status else caravan},
        "preview_unit_path": {"unit_id": unit, "targets": deepcopy(_TARGETS)},
        "get_bridge_status": {"include_end_turn_status": include_status},
        "wait_for_next_turn": {
            "after_turn_seq": context.turn_seq, "timeout_sec": 0.1, "interrupt_on_diplo_prompt": True,
        },
    }


def _assert_role_reads(
    results: dict[str, dict[str, Any]], wire: list[_WireCall],
    args: dict[str, dict[str, Any]], turn: TurnSyncContextDTO,
) -> None:
    """核对实体实值、路径多重序列、桥接字段白名单及未推进的等待回执。"""
    assert len(wire) == 25 and [call.name for call in wire] == list(results)
    native = {call.name: call for call in wire}
    for call in wire:
        assert '"confirm_token"' not in json.dumps(call.arguments)
        assert "confirm_token" not in call.payload()

    city_tools = ("get_city_detail", "get_city_production_options", "get_city_citizens")
    for name in city_tools:
        assert native[name].arguments["city_id"] == _CITY_ID
    assert results["get_city_detail"]["city"]["city_id"] == _CITY_ID
    assert results["get_city_production_options"]["city_id"] == _CITY_ID
    assert results["get_city_citizens"]["city_id"] == _CITY_ID

    for name in ("get_unit_context_and_candidates", "get_progression_options", "preview_unit_path"):
        assert native[name].arguments["unit_id"] == _UNIT_ID
    assert results["get_unit_context_and_candidates"]["unit"]["unit_id"] == _UNIT_ID
    progression = results["get_progression_options"]
    assert progression["scope"] == "UNIT_PROMOTIONS"
    assert progression["unit_promotions"]["unit_id"] == _UNIT_ID
    path = results["preview_unit_path"]
    assert path["unit_id"] == _UNIT_ID
    assert (path["origin_x"], path["origin_y"]) == (2, 2)
    returned_targets = [
        {key: target[key] for key in ("target_x", "target_y", "label")} for target in path["results"]
    ]
    assert returned_targets == _TARGETS
    assert native["preview_unit_path"].arguments["targets"] == _TARGETS

    queried_unit = None if args["get_trade_routes_overview"]["unit_id"] is None else _CARAVAN_ID
    assert native["get_trade_routes_overview"].arguments == {"unit_id": queried_unit}
    trade = results["get_trade_routes_overview"]
    assert trade["queried_unit_id"] == queried_unit
    assert any(unit["unit_id"] == _CARAVAN_ID for unit in trade["trade_units"])

    bridge = results["get_bridge_status"]
    expected_bridge: dict[str, Any] = {"turn_overview_auto_seq": turn.turn_seq}
    assert native["get_bridge_status"].arguments == args["get_bridge_status"]
    raw_status = native["get_bridge_status"].payload()
    assert raw_status["runtime_mode"] == "MOCK" and raw_status["read_only"] is True
    assert raw_status["connected"] is True and raw_status["heartbeat"] is not None
    if args["get_bridge_status"]["include_end_turn_status"]:
        assert raw_status["end_turn_status"]
        expected_bridge["end_turn_status"] = raw_status["end_turn_status"]
    assert bridge == expected_bridge

    wait = results["wait_for_next_turn"]
    assert native["wait_for_next_turn"].arguments == args["wait_for_next_turn"]
    raw_wait = native["wait_for_next_turn"].payload()
    assert raw_wait["runtime_mode"] == "MOCK"
    assert wait == {
        "synced": False, "turn_seq": turn.turn_seq, "waited_ms": raw_wait["waited_ms"],
        "interrupted_by_diplo_prompt": False, "overview": results["get_turn_overview"],
    }
    assert wait["synced"] is False and wait["interrupted_by_diplo_prompt"] is False
    assert type(wait["waited_ms"]) is int and wait["waited_ms"] >= 0
    assert wait["overview"]["turn_number"] == turn.turn_number


async def _assert_refusals(
    operations: ReadOnlyToolOperations, turn: TurnSyncContextDTO, wire: list[_WireCall],
    schemas: dict[str, dict[str, Any]], confirmation_attempts: list[str],
) -> None:
    """逐个验证本地拒绝，分别核对 SDK 下行与适配器确认分支。"""
    nonread_tools = schemas.keys() - _KEY_FIELDS.keys()
    assert _EXPECTED_NATIVE_NONREAD_TOOLS <= nonread_tools
    forbidden = nonread_tools | set(_UNREGISTERED_FORBIDDEN_TOOLS)
    cases = []
    for name in sorted(forbidden):
        properties = schemas.get(name, {}).get("properties", {})
        # 对可二次确认的工具携带伪令牌，验证越权请求无法尝试核销。
        arguments = {"confirm_token": "e6-fake-token"} if "confirm_token" in properties else {}
        cases.append((name, arguments, "TOOL_NOT_ALLOWED", turn.game_id, turn.turn_number))
    cases.extend([
        ("get_turn_overview", {}, "TURN_CONTEXT_MISMATCH", "other-game", turn.turn_number),
        ("get_turn_overview", {}, "TURN_CONTEXT_MISMATCH", turn.game_id, turn.turn_number + 1),
        (
            "wait_for_next_turn", {"interrupt_on_diplo_prompt": False},
            "INVALID_PARAMETER_VALUE", turn.game_id, turn.turn_number,
        ),
        (
            "preview_unit_path", {
                "unit_id": "U1",
                "targets": [{"target_x": 3, "target_y": 2, "confirm_token": "e6-fake-token"}],
            }, "FORBIDDEN_CONFIRM_TOKEN", turn.game_id, turn.turn_number,
        ),
    ])
    start = len(wire)
    for role in _ROLES:
        for index, (name, arguments, code, game_id, turn_number) in enumerate(cases):
            call = ToolCallDTO(call_id=f"{role}-denied-{index}", tool_name=name, arguments=arguments)
            result = await _invoke(operations, role, call, game_id, turn_number)
            assert result.ok is False and result.is_infra_fault is False and result.fault is None
            assert result.content_text.startswith(f"[{code}]"), result.content_text
            assert "e6-fake-token" not in result.content_text
            _assert_unblocked(name, result.content_text)
            assert len(wire) == start, (role, name)
            assert not confirmation_attempts, (role, name, confirmation_attempts)

    call = ToolCallDTO(call_id="invalid-role", tool_name="get_turn_overview", arguments={})
    result = await _invoke(operations, cast(_Role, "TIER3_EXECUTOR"), call, turn.game_id, turn.turn_number)
    assert result.ok is False and result.is_infra_fault is False and result.fault is None
    assert result.content_text.startswith("[INVALID_ROLE]")
    assert len(wire) == start
    assert not confirmation_attempts


@pytest.mark.asyncio
async def test_layer2_e6_integration_invoke(tmp_path, readonly_stdio, stdio_processes, monkeypatch):
    """真实首同步后完成 50 次只读下行，验证拒绝、状态守恒和关闭后快速故障。"""
    snapshot = tmp_path / _SNAPSHOT_RELATIVE
    initial_snapshot = snapshot.read_bytes()
    state = AdapterState(
        config=GameAdapterTransportConfig(stdio=readonly_stdio), asset_store=DiskStore(tmp_path),
    )
    operations = ReadOnlyToolOperations(state)
    seen_pids: set[int] = set()
    wire: list[_WireCall] = []
    confirmation_attempts: list[str] = []
    active_sdk_session: ClientSession | None = None
    original_call = ClientSession.call_tool
    original_state_call = state.call_tool

    async def record_call(session, name, arguments=None, **options):
        """在真实 MCP SDK 边界记录调用，始终透传请求与响应。"""
        nonlocal active_sdk_session
        active_sdk_session = session
        call = _WireCall(name, deepcopy(arguments or {}))
        wire.append(call)
        call.reply = await original_call(session, name, arguments, **options)
        return call.reply

    async def record_confirmation(name, arguments, **options):
        """单独记录带令牌或确认标志的请求，覆盖 SDK 下行前的核销尝试。"""
        if options.get("confirmation_sent") or "confirm_token" in arguments:
            confirmation_attempts.append(name)
        return await original_state_call(name, arguments, **options)

    monkeypatch.setattr(ClientSession, "call_tool", record_call)
    monkeypatch.setattr(state, "call_tool", record_confirmation)
    try:
        turn = await asyncio.wait_for(state.synchronize(_GAME_ID), 30)
        _record_process_pids(stdio_processes, seen_pids)
        assert len(stdio_processes) == 1 and stdio_processes[0].returncode is None
        assert (turn.game_id, turn.turn_number) == (_GAME_ID, _TURN)
        assert type(turn.turn_seq) is int and turn.turn_seq >= 0
        before = state.require_cache()
        assert before.intel.economy is not None and before.intel.economy.gold == _GOLD
        assert {unit.unit_id: (unit.x, unit.y) for unit in before.overview.our_units} == {
            _UNIT_ID: (2, 2), _CARAVAN_ID: (1, 1),
        }
        assert active_sdk_session is not None
        schemas = await asyncio.wait_for(_read_mcp_schemas(active_sdk_session), 15)
        assert _KEY_FIELDS.keys() <= schemas.keys()

        first_read = len(wire)
        for role in _ROLES:
            role_start = len(wire)
            args = _native_arguments(turn, include_status=role == "TIER1_ADVISOR")
            payloads = {}
            for spec in operations.list_tool_specs(role):
                call = ToolCallDTO(
                    call_id=f"{role}-{spec.name}", tool_name=spec.name, arguments=args.get(spec.name, {}),
                )
                request_start = len(wire)
                result = await _invoke(operations, role, call, turn.game_id, turn.turn_number)
                assert [request.name for request in wire[request_start:]] == [spec.name]
                assert result.ok is True, (role, spec.name, result.content_text)
                assert result.is_infra_fault is False and result.fault is None
                _assert_key_fields(spec.name, wire[-1].payload())
                payload = json.loads(result.content_text, parse_constant=_reject_json_constant)
                assert isinstance(payload, dict) and payload, spec.name
                _assert_unblocked(spec.name, result.content_text)
                _assert_key_fields(spec.name, payload)
                payloads[spec.name] = payload
            _assert_role_reads(payloads, wire[role_start:], args, turn)
            assert payloads["get_turn_overview"]["turn_number"] == turn.turn_number
            assert payloads["get_empire_intel"]["economy"]["gold"] == _GOLD
        assert len(wire) - first_read == 50

        await _assert_refusals(operations, turn, wire, schemas, confirmation_attempts)

        # 重读同一服务的状态，防止仅比较适配器旧缓存而掩盖远程写入。
        after = await asyncio.wait_for(state.synchronize(_GAME_ID), 30)
        assert (after.game_id, after.turn_number, after.turn_seq) == (
            turn.game_id, turn.turn_number, turn.turn_seq,
        )
        current = state.require_cache()
        assert current.intel.economy == before.intel.economy
        assert current.overview.our_units == before.overview.our_units
        assert current.overview.our_cities == before.overview.our_cities
        assert snapshot.read_bytes() == initial_snapshot
        assert list(snapshot.parent.iterdir()) == [snapshot]
        assert len(stdio_processes) == 1

        await asyncio.wait_for(state.aclose(), 15)
        closed_at = len(wire)
        call = ToolCallDTO(call_id="after-close", tool_name="get_turn_overview", arguments={})
        result = await _invoke(operations, "TIER1_ADVISOR", call, turn.game_id, turn.turn_number, deadline=2)
        assert result.ok is False and result.is_infra_fault is True
        assert result.fault is not None and result.fault.confirmation_sent is False
        assert len(wire) == closed_at and len(stdio_processes) == 1
    finally:
        await _close_and_verify_processes(state, stdio_processes, seen_pids)


def _reject_json_constant(value: str) -> Never:
    """拒绝 JSON 标准未定义的 NaN 和 Infinity，保证模型收到合法文本。"""
    raise ValueError(f"非 JSON 数值：{value}")

"""验收 E6 原生只读目录及其 MCP 签名对账边界。"""

from __future__ import annotations

import ast
import asyncio
from dataclasses import FrozenInstanceError
import inspect
from pathlib import Path
import subprocess
import sys
from typing import get_type_hints

from jsonschema import Draft202012Validator
import pytest

from civ5_agent_console.orchestrator.game_adapter import layer2_read_catalog as catalog
from civ5_agent_console.schemas.llm import ToolSpecDTO

# 独立的 §5.1 顺序、响应类型及 B 侧参数规格，不从实装目录反推预期。
_REQUIRED = inspect.Parameter.empty


def _bool(default: bool) -> dict:
    """构造常用的可选布尔字段预期，减少表中的重复文字。"""
    return {"type": "boolean", "default": default}


_ENTITY = {"type": ["integer", "string"]}
_OPTIONAL_ENTITY = {"type": ["integer", "string", "null"], "default": None}
_OPTIONAL_INT = {"type": ["integer", "null"], "default": None}
_EXPECTED = (
    ("get_turn_overview", "TurnOverviewDTO", {}),
    (
        "get_unit_context_and_candidates", "UnitTacticalContextDTO",
        {"unit_id": _ENTITY, "radius": {"type": "integer", "default": 3}},
    ),
    (
        "get_bridge_status", "BridgeStatusDTO",
        {"include_end_turn_status": _bool(True)},
    ),
    (
        "wait_for_next_turn", "NextTurnSyncResultDTO",
        {
            "timeout_sec": {"type": "number", "default": 1.0, "exclusiveMinimum": 0, "maximum": 5},
            "after_turn_seq": {**_OPTIONAL_INT, "minimum": 0},
            "interrupt_on_diplo_prompt": {**_bool(True), "const": True},
        },
    ),
    (
        "get_empire_intel", "EmpireIntelDTO",
        {
            "scope": {"type": "string", "default": "ALL", "enum": ["ALL", "ECONOMY", "VISIBILITY"]},
            "include_details": _bool(False),
        },
    ),
    ("get_city_detail", "CityDetailDTO", {"city_id": _ENTITY, "include_purchasable": _bool(True)}),
    (
        "get_progression_options", "ProgressionOptionsDTO",
        {
            "scope": {
                "type": "string", "default": "ALL", "enum": ["ALL", "RESEARCH", "POLICY", "UNIT_PROMOTIONS"],
            },
            "unit_id": _OPTIONAL_ENTITY,
        },
    ),
    (
        "get_city_production_options", "CityProductionOptionsDTO",
        {"city_id": _ENTITY, "include_unavailable": _bool(True)},
    ),
    ("get_city_citizens", "CityCitizensDTO", {"city_id": _ENTITY}),
    ("get_pending_city_capture", "PendingCityCaptureDTO", {}),
    (
        "get_diplomacy_overview", "DiplomacyOverviewDTO",
        {"include_tradeable": _bool(True), "include_current_deals": _bool(True)},
    ),
    ("get_pending_diplo_prompt", "PendingDiploPromptDTO", {}),
    ("get_city_states_overview", "CityStatesOverviewDTO", {}),
    ("get_religion_overview", "ReligionOverviewDTO", {}),
    ("get_ideology_and_special_choices", "IdeologyAndSpecialChoicesDTO", {}),
    ("get_trade_routes_overview", "TradeRoutesOverviewDTO", {"unit_id": _OPTIONAL_ENTITY}),
    ("get_espionage_overview", "EspionageOverviewDTO", {}),
    ("get_world_congress_overview", "WorldCongressOverviewDTO", {}),
    ("get_culture_and_tourism_overview", "CultureTourismOverviewDTO", {}),
    ("get_victory_and_demographics", "VictoryDemographicsDTO", {}),
    ("get_game_metadata", "GameMetadataDTO", {}),
    (
        "get_explored_map", "ExploredMapDTO",
        {
            "page": {"type": "integer", "default": 1, "minimum": 1},
            "page_size": {"type": "integer", "default": 200, "minimum": 1, "maximum": 400},
            "x1": _OPTIONAL_INT,
            "y1": _OPTIONAL_INT,
            "x2": _OPTIONAL_INT,
            "y2": _OPTIONAL_INT,
            "only_visible": _bool(False),
        },
    ),
    ("get_notifications", "NotificationsDTO", {}),
    ("get_tech_tree", "TechTreeDTO", {}),
    (
        "preview_unit_path", "PreviewUnitPathResultDTO",
        {
            "unit_id": _ENTITY,
            "targets": {
                "type": "array", "minItems": 1, "maxItems": 16,
                "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["target_x", "target_y"],
                    "properties": {
                        "target_x": {"type": "integer"},
                        "target_y": {"type": "integer"},
                        "label": {"type": ["string", "null"], "default": None},
                    },
                },
            },
            "ignore_friendly_blocking": _bool(True),
        },
    ),
)
_EXPECTED_NAMES = tuple(name for name, _, _ in _EXPECTED)
_FORBIDDEN_NAMES = {
    "end_turn", "execute_unit_mission", "propose_or_execute_deal", "resolve_city_capture",
    "save_turn_snapshot", "load_turn_snapshot", "switch_to_live", "get_heartbeat",
    "inspect_local_map", "evaluate_diplomatic_deal",
}


def _schema_without_descriptions(value):
    """验证字段有说明后剥离说明，便于逐键比较机器校验约束。"""
    if not isinstance(value, dict):
        return value
    if "description" in value:
        assert value["description"].strip()
    return {
        key: _schema_without_descriptions(item)
        for key, item in value.items()
        if key != "description"
    }


def _public_schema(name: str) -> dict:
    """从列举入口取得公开规格，使测试覆盖消费者看到的内容。"""
    return next(spec.parameters_json_schema for spec in catalog.build_native_specs() if spec.name == name)


def test_catalog_names_order_and_tool_boundaries():
    """校验固定工具顺序、排除项和两项特殊投影的公开说明。"""
    assert catalog.NATIVE_READ_TOOL_NAMES == _EXPECTED_NAMES
    assert tuple(d.name for d in catalog.native_definitions()) == _EXPECTED_NAMES
    assert tuple(s.name for s in catalog.build_native_specs()) == _EXPECTED_NAMES
    assert not _FORBIDDEN_NAMES.intersection(catalog.NATIVE_READ_TOOL_NAMES)
    for name in _FORBIDDEN_NAMES | {"GET_TURN_OVERVIEW", "get_turn_overview "}:
        assert catalog.get_native_definition(name) is None

    bridge = catalog.get_native_definition("get_bridge_status")
    assert bridge.projection_kind == "BRIDGE_STATUS"
    for fragment in ("回合序号", "按需", "阻塞", "不含", "路径", "运行模式", "会话", "心跳", "运维"):
        assert fragment in bridge.description
    wait = catalog.get_native_definition("wait_for_next_turn")
    assert wait.projection_kind == "WAIT_NEXT_TURN"
    for fragment in ("只读", "无结束权", "确认权", "不消费 A 收尾进度"):
        assert fragment in wait.description
    for definition in catalog.native_definitions():
        if definition.name not in {bridge.name, wait.name}:
            assert definition.projection_kind == "DEFAULT"


@pytest.mark.parametrize(("name", "response_model", "expected"), _EXPECTED, ids=_EXPECTED_NAMES)
def test_parameter_schema_matches_contract(name, response_model, expected):
    """逐项校验公开规格、默认值和嵌套字段，以及对应的响应 DTO。"""
    definition = catalog.get_native_definition(name)
    assert definition.expected_model.__name__ == response_model
    specs = {spec.name: spec for spec in catalog.build_native_specs()}
    spec = specs[name]
    assert ToolSpecDTO.model_validate(spec.model_dump()) == spec
    assert spec.description.strip() and spec.description == definition.description
    schema = spec.parameters_json_schema
    Draft202012Validator.check_schema(schema)
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    fields = schema["properties"]
    assert tuple(fields) == tuple(expected)
    assert all(field["description"].strip() for field in fields.values())
    assert schema["required"] == [field for field, rule in expected.items() if "default" not in rule]
    assert _schema_without_descriptions(fields) == expected
    for field, rule in expected.items():
        if "default" in rule:
            assert type(fields[field]["default"]) is type(rule["default"])


def test_entity_slots_and_immutable_rules():
    """检查七个实体槽、必填缓存和冻结的规则对象。"""
    slots = {
        (definition.name, rule.name): (rule.entity_slot, rule.nullable, definition.requires_cache)
        for definition in catalog.native_definitions()
        for rule in definition.params
        if rule.entity_slot is not None or rule.name.endswith("_id")
    }
    assert slots == {
        ("get_unit_context_and_candidates", "unit_id"): ("OUR_UNIT", False, True),
        ("get_progression_options", "unit_id"): ("OUR_UNIT", True, False),
        ("get_trade_routes_overview", "unit_id"): ("OUR_UNIT", True, False),
        ("preview_unit_path", "unit_id"): ("OUR_UNIT", False, True),
        ("get_city_detail", "city_id"): ("OUR_CITY", False, True),
        ("get_city_production_options", "city_id"): ("OUR_CITY", False, True),
        ("get_city_citizens", "city_id"): ("OUR_CITY", False, True),
    }
    definitions = catalog.native_definitions()
    assert isinstance(definitions, tuple)
    assert {d.name for d in definitions if d.requires_cache} == {
        name for (name, _), (_, _, needs_cache) in slots.items() if needs_cache
    }
    preview = catalog.get_native_definition("preview_unit_path")
    target_list = preview.params[1]
    assert isinstance(preview.params, tuple)
    assert isinstance(target_list.item_fields, tuple)
    for frozen in (preview, target_list, target_list.item_fields[0]):
        assert not hasattr(frozen, "__dict__")
        with pytest.raises(FrozenInstanceError):
            frozen.name = "replacement"


def test_map_window_and_progression_dependencies():
    """验证导出的 Schema 与供调用层复用的跨字段依赖。"""
    mapping = catalog.get_native_definition("get_explored_map")
    assert mapping.all_or_none == ("x1", "y1", "x2", "y2")
    validator = Draft202012Validator(_public_schema(mapping.name))
    assert validator.is_valid({})
    assert validator.is_valid({"x1": None, "y1": None})
    assert validator.is_valid({"x1": -1, "y1": 2, "x2": 3, "y2": 4})
    assert not validator.is_valid({"x1": 0, "y1": 1, "x2": 2})
    assert not validator.is_valid({"x1": 0, "y1": 1, "x2": 2, "y2": None})
    assert not validator.is_valid({"x1": True, "y1": 1, "x2": 2, "y2": 3})
    assert not validator.is_valid({"page": 0, "page_size": 400})
    assert not validator.is_valid({"page": 1, "page_size": 401})

    progression = catalog.get_native_definition("get_progression_options")
    assert (progression.required_when.field, progression.required_when.value,
            progression.required_when.required_field) == ("scope", "UNIT_PROMOTIONS", "unit_id")
    assert "UNIT_PROMOTIONS" in progression.description
    validator = Draft202012Validator(_public_schema(progression.name))
    assert validator.is_valid({})
    assert validator.is_valid({"scope": "ALL", "unit_id": None})
    assert validator.is_valid({"scope": "UNIT_PROMOTIONS", "unit_id": "U1"})
    assert validator.is_valid({"scope": "UNIT_PROMOTIONS", "unit_id": 1})
    assert not validator.is_valid({"scope": "UNIT_PROMOTIONS"})
    assert not validator.is_valid({"scope": "UNIT_PROMOTIONS", "unit_id": None})


def test_wait_and_preview_constraints():
    """测试等待和路径预览的边界值及未知字段拒绝行为。"""
    validator = Draft202012Validator(_public_schema("wait_for_next_turn"))
    assert validator.is_valid({"timeout_sec": 5, "after_turn_seq": 0})
    for args in (
        {"timeout_sec": 0},
        {"timeout_sec": 5.01},
        {"after_turn_seq": -1},
        {"interrupt_on_diplo_prompt": False},
    ):
        assert not validator.is_valid(args)

    validator = Draft202012Validator(_public_schema("preview_unit_path"))
    target = {"target_x": -1, "target_y": 2}
    assert validator.is_valid({"unit_id": 1, "targets": [target] * 16})
    assert validator.is_valid({"unit_id": "U1", "targets": [{**target, "label": None}]})
    for targets in ([], [target] * 17, [{"target_x": 2}], [{**target, "unexpected": 1}]):
        assert not validator.is_valid({"unit_id": 1, "targets": targets})
    assert not validator.is_valid({"unit_id": 1, "targets": [target], "another_id": 2})


def test_registered_mcp_signatures_and_return_types():
    """在测试中对账实际注册的工具及运行时声明的响应模型。"""
    from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
    from civ5_agent_console.mcp_server.server import create_civ5_mcp_server

    # 注册只捕获 runtime，检查签名无需读写游戏状态。
    server = create_civ5_mcp_server(object(), log_level="CRITICAL")
    registered_names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert set(_EXPECTED_NAMES) <= registered_names
    for name, _, expected in _EXPECTED:
        tool = server._tool_manager.get_tool(name)
        parameters = inspect.signature(tool.fn).parameters
        assert tuple(parameters) == tuple(expected), name
        for key, param in parameters.items():
            default = 60.0 if (name, key) == ("wait_for_next_turn", "timeout_sec") else (
                expected[key].get("default", _REQUIRED)
            )
            assert param.default == default, (name, key)
            assert type(param.default) is type(default), (name, key)
        definition = catalog.get_native_definition(name)
        result_type = get_type_hints(getattr(Civ5BridgeRuntime, name))["return"]
        assert definition.expected_model is result_type


def test_specs_are_independent_at_every_level():
    """修改列表、DTO、枚举和路径目标 Schema 后重新列举并检查独立性。"""
    original = catalog.build_native_specs()
    changed = catalog.build_native_specs()
    changed.pop(0)
    changed[0].description = "modified description"
    changed[0].name = "modified_name"
    empire_schema = next(s.parameters_json_schema for s in changed if s.name == "get_empire_intel")
    empire_schema["properties"]["scope"]["enum"].append("modified_scope")
    map_schema = next(s.parameters_json_schema for s in changed if s.name == "get_explored_map")
    map_schema["anyOf"][1]["required"].clear()
    targets = changed[-1].parameters_json_schema["properties"]["targets"]["items"]
    targets["properties"]["label"]["type"].remove("null")
    targets["required"].clear()
    changed[-1].parameters_json_schema["additionalProperties"] = True
    assert catalog.build_native_specs() == original


def test_catalog_import_and_listing_start_no_process_or_server():
    """静态检查服务端导入，并用干净解释器探测导入与列举副作用。"""
    source = Path(catalog.__file__).read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            assert "mcp_server" not in (node.module or "").split(".")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            assert all("mcp_server" not in alias.name.split(".") for alias in node.names)

    probe = """
import sys

events = []

def reject_process(event, args):
    if event in {"subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.startfile"}:
        events.append(event)
        raise AssertionError(event)

sys.addaudithook(reject_process)
sys.path.insert(0, sys.argv[1])
import civ5_agent_console.orchestrator.game_adapter.layer2_read_catalog as catalog
assert len(catalog.native_definitions()) == len(catalog.build_native_specs()) == 25
prefix = "civ5_agent_console.mcp_server"
assert not any(name == prefix or name.startswith(prefix + ".") for name in sys.modules)
assert not events, events
"""
    src = Path(catalog.__file__).resolve().parents[3]
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe, str(src)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr

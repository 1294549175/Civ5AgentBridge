"""用真实公开端口和内存 MCP 流核对 §4.1 的写入口、实体参数与本地前拒。"""

from __future__ import annotations

import ast
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import inspect
import json
from pathlib import Path
import re
from typing import Any, get_args, get_type_hints

from pydantic import BaseModel
import pytest

from civ5_agent_console import schemas
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
from civ5_agent_console.mcp_server.server import create_civ5_mcp_server
from civ5_agent_console.orchestrator.game_adapter import GameAdapterBundle, create_game_adapter
from civ5_agent_console.orchestrator.game_adapter.layer2_write_params_domains import WRITE_COMMAND_ROUTES
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum as Category,
    AtomicGameCommandDTO,
    CommandExecReceiptDTO,
)

from .test_layer0_session_unit import MemoryTransportHarness, Reply, build_config, ok_reply
from .test_layer1_perception_unit import INTEL, MAP, OVERVIEW, DiskStore, _friendly, _tile
from .test_layer2_t1_bundle_entities import _make_enemy, _rich_world


@dataclass(frozen=True)
class _WriteCase:
    """登记从设计和 M2 契约取得的分类、成功证据及原生实参，供公开端口逐项对账。"""

    tool: str
    category: Category
    result_model: type[BaseModel]
    success_field: str
    native_args: dict[str, Any]
    payload: dict[str, Any]
    ref_args: dict[str, Any] = field(default_factory=dict)
    native_slots: tuple[str, ...] = ()
    no_entity_slot_reason: str | None = None
    branch: str | None = None
    target_refs: tuple[str, int] | None = None

    @property
    def sample_id(self) -> str:
        """给同一工具的购买分支各自保留固定 ID。"""
        return f"{self.tool}-{self.branch}" if self.branch else self.tool

    def command(self, *, reference: bool = False, category: Category | None = None) -> AtomicGameCommandDTO:
        """以相同业务参数构造两种实体表示，保留可独立对账的原生报文。"""
        params = self.native_args | (self.ref_args if reference else {})
        target_ref = None
        if self.target_refs is not None:
            short_ref, native_ref = self.target_refs
            target_ref = short_ref if reference else native_ref
        return AtomicGameCommandDTO(
            command_id=f"{self.sample_id}-{'ref' if reference else 'native'}",
            category=self.category if category is None else category,
            mcp_tool_name=self.tool, params=params, target_ref=target_ref,
        )


_TARGET = {"target_x": 5, "target_y": 2}
_NATIVE_DEAL = {
    "from_us": [{"type": "CITY", "city_id": 3}],
    "from_them": [{"type": "CITY", "city_id": 4}, {"type": "THIRD_PARTY_PEACE", "third_party_player_id": 22}],
}
_REFERENCE_DEAL = {
    "from_us": [{"type": "CITY", "city_id": "C1"}],
    "from_them": [{"type": "CITY", "city_id": "2:4"}, {"type": "THIRD_PARTY_PEACE", "third_party_player_id": "S3"}],
}
# 设计 §4.1 的 26 个不同入口。购地与购兵共享路由，各用自己的结果模型和原始回包。
_CASES = (
    _WriteCase(
        "execute_unit_step", Category.UNIT_STEP, schemas.ActionExecutionResultDTO, "executed",
        {"unit_id": 7, "action_type": "MELEE_ATTACK", "allow_declare_war": False, **_TARGET},
        {"executed": True, "action_type": "MELEE_ATTACK", **_TARGET}, {"unit_id": "U1"},
    ),
    _WriteCase(
        "execute_city_attack", Category.CITY_CITIZENS_AND_STATUS, schemas.CityAttackResultDTO, "executed",
        {"city_id": 3, "allow_declare_war": False, **_TARGET},
        {"executed": True, "city_id": 3, **_TARGET}, {"city_id": "C1"},
    ),
    _WriteCase(
        "purchase_city_asset", Category.CITY_PURCHASE, schemas.PurchasePlotResultDTO, "purchased",
        {"city_id": 3, "asset_kind": "PLOT", "yield_type": "GOLD", **_TARGET},
        {"purchased": True, "city_id": 3, "x": 5, "y": 2, "gold_before": 100, "gold_after": 50,
         "cost_paid": 50, "new_owner_id": 1},
        {"city_id": "C1"}, native_slots=("item",), branch="plot",
    ),
    _WriteCase(
        "purchase_city_asset", Category.CITY_PURCHASE, schemas.PurchaseItemResultDTO, "purchased",
        {"city_id": 3, "asset_kind": "UNIT", "item": "UNIT_ARCHER", "yield_type": "FAITH"},
        {"purchased": True, "city_id": 3, "item_category": "UNIT", "item_type": "UNIT_ARCHER",
         "yield_type": "FAITH", "spawned_unit_id": 33, "faith_before": 150, "faith_after": 50},
        {"city_id": "C1"}, native_slots=("target_x", "target_y"), branch="item",
    ),
    _WriteCase(
        "set_city_production", Category.CITY_PRODUCTION, schemas.SetProductionResultDTO, "executed",
        {"city_id": 3, "order_category": "UNIT", "item": "UNIT_ARCHER", "clear_queue": True},
        {"executed": True, "city_id": 3, "order_category": "UNIT", "item_type": "UNIT_ARCHER",
         "clear_queue": True, "order_queue_length": 1}, {"city_id": "C1"},
    ),
    _WriteCase(
        "set_research_tech", Category.TECH_AND_POLICY, schemas.SetResearchResultDTO, "executed",
        {"tech": 4}, {"executed": True, "tech_id": 4, "tech_type": "TECH_POTTERY"},
        no_entity_slot_reason="tech 是科技表标识",
    ),
    _WriteCase(
        "adopt_policy", Category.TECH_AND_POLICY, schemas.AdoptPolicyResultDTO, "adopted",
        {"target": 0, "target_category": "POLICY"},
        {"adopted": True, "target_id": 0, "target_type": "POLICY_TRADITION", "target_category": "POLICY",
         "culture_before": 25, "culture_after": 0},
        no_entity_slot_reason="target 是政策或分支表标识",
    ),
    _WriteCase(
        "promote_unit", Category.UNIT_PROMOTE, schemas.PromoteUnitResultDTO, "promoted",
        {"unit_id": 7, "promotion": 2},
        {"promoted": True, "unit_id": 7, "promotion_id": 2, "promotion_type": "PROMOTION_DRILL_1",
         "level_before": 1, "level_after": 2}, {"unit_id": "1:7:WARRIOR"},
    ),
    _WriteCase(
        "resolve_city_capture", Category.CITY_CAPTURE_RESOLVE, schemas.ResolveCityCaptureResultDTO, "executed",
        {"city_id": 3, "decision": "PUPPET"},
        {"executed": True, "applied": True, "city_id": 3, "decision": "PUPPET"}, {"city_id": "C1"},
    ),
    _WriteCase(
        "manage_city_status", Category.CITY_CITIZENS_AND_STATUS, schemas.ManageCityStatusResultDTO, "executed",
        {"city_id": 3, "action": "START_RAZE"},
        {"executed": True, "applied": True, "city_id": 3, "action": "START_RAZE"}, {"city_id": "C1"},
    ),
    _WriteCase(
        "manage_city_citizens", Category.CITY_CITIZENS_AND_STATUS, schemas.ManageCityCitizensResultDTO, "executed",
        {"city_id": 3, "operation": "SET_AVOID_GROWTH", "avoid_growth": True},
        {"executed": True, "applied": True, "city_id": 3, "operation": "SET_AVOID_GROWTH", "avoid_growth": True},
        {"city_id": "C1"},
    ),
    _WriteCase(
        "manage_city_queue_and_buildings", Category.CITY_CITIZENS_AND_STATUS,
        schemas.ManageCityQueueBuildingResultDTO, "executed",
        {"city_id": 3, "operation": "SWAP_QUEUE_ITEM", "queue_index": 0},
        {"executed": True, "applied": True, "city_id": 3, "operation": "SWAP_QUEUE_ITEM", "queue_length_after": 2},
        {"city_id": "C1"},
    ),
    _WriteCase(
        "propose_or_execute_deal", Category.DIPLOMACY_DEAL_AND_ACTION, schemas.ProposeDealResultDTO, "applied",
        {"target_player_id": 2, "deal_spec": _NATIVE_DEAL, "evaluate_only": False,
         "is_peace_negotiation": False, "close_after": True},
        {"applied": True, "target_player_id": 2, "evaluate_only": False, "gold_delta": 0},
        {"deal_spec": _REFERENCE_DEAL},
    ),
    _WriteCase(
        "execute_diplomacy_action", Category.DIPLOMACY_DEAL_AND_ACTION, schemas.DiplomacyActionResultDTO, "applied",
        {"target_player_id": 2, "action_type": "COOP_WAR_OFFER", "extra_params": {"third_party_player_id": 22}},
        {"applied": True, "target_player_id": 2, "action_type": "COOP_WAR_OFFER"},
        {"extra_params": {"third_party_player_id": "S3"}},
    ),
    _WriteCase(
        "respond_to_diplo_prompt", Category.DIPLO_PROMPT_RESPONSE, schemas.RespondDiploPromptResultDTO, "applied",
        {"response_action": "COUNTER_DEAL", "target_player_id": 2, "counter_deal_spec": _NATIVE_DEAL},
        {"applied": True, "response_action": "COUNTER_DEAL", "target_player_id": 2},
        {"counter_deal_spec": _REFERENCE_DEAL},
    ),
    _WriteCase(
        "execute_city_state_action", Category.CITY_STATE_ACTION, schemas.CityStateActionResultDTO, "applied",
        {"minor_player_id": 22, "action_type": "GIFT_UNIT", "unit_id": 7},
        {"applied": True, "minor_player_id": 22, "action_type": "GIFT_UNIT", "minor_alive_after": True},
        {"minor_player_id": "S3", "unit_id": "U1"}, native_slots=("plot_x", "plot_y"),
    ),
    _WriteCase(
        "found_pantheon", Category.RELIGION_AND_IDEOLOGY, schemas.FoundPantheonResultDTO, "applied",
        {"belief": 0}, {"applied": True, "belief_id": 0, "belief_type": "BELIEF_TEST", "faith_before": 10,
                        "faith_after": 0},
        no_entity_slot_reason="belief 是信条表标识",
    ),
    _WriteCase(
        "found_or_enhance_religion", Category.RELIGION_AND_IDEOLOGY,
        schemas.FoundOrEnhanceReligionResultDTO, "applied",
        {"mode": "FOUND", "religion": 0, "founder_belief": 1, "follower_belief": 2, "city_x": 2, "city_y": 2},
        {"applied": True, "mode": "FOUND", "religion_id": 0, "belief_count_after": 2, "blocking_after": "UNKNOWN"},
        # 宗教入口接收城市引用，M2 签名只接收从城市解析出的坐标。
        target_refs=("C1", 3),
    ),
    _WriteCase(
        "set_faith_purchase_preference", Category.RELIGION_AND_IDEOLOGY,
        schemas.SetFaithPurchasePrefResultDTO, "applied",
        {"purchase_type": "BUILDING", "item": 0},
        {"applied": True, "purchase_type": "BUILDING", "item_id": 0, "current_item_after": 0},
        no_entity_slot_reason="item 是购买项目表标识",
    ),
    _WriteCase(
        "choose_ideology", Category.RELIGION_AND_IDEOLOGY, schemas.ChooseIdeologyResultDTO, "applied",
        {"is_revolution": True}, {"applied": True, "is_revolution": True, "ideology_branch_id": 3},
        native_slots=("ideology",), no_entity_slot_reason="ideology 是意识形态表标识",
    ),
    _WriteCase(
        "choose_free_great_person", Category.RELIGION_AND_IDEOLOGY, schemas.ChooseGreatPersonResultDTO, "applied",
        {"unit_type": "UNIT_GREAT_SCIENTIST", "source_kind": "FREE"},
        {"applied": True, "source_kind": "FREE", "unit_id": 30, "unit_type": "UNIT_GREAT_SCIENTIST",
         "remaining_before": 1, "remaining_after": 0},
        no_entity_slot_reason="unit_type 是待生成兵种标识",
    ),
    _WriteCase(
        "choose_archaeology_action", Category.RELIGION_AND_IDEOLOGY, schemas.ChooseArchaeologyResultDTO, "applied",
        {"choice": "LANDMARK", "unit_id": 7, "plot_x": 5, "plot_y": 2},
        {"applied": True, "choice_id": 1, "choice_name": "LANDMARK", "unit_id": 7, "plot_x": 5, "plot_y": 2},
        {"unit_id": "U1"},
    ),
    _WriteCase(
        "manage_trade_unit", Category.WORLD_SYSTEMS, schemas.ManageTradeUnitResultDTO, "applied",
        {"operation": "CHANGE_HOME_CITY", "unit_id": 7, "target_city_id": 5, "target_x": 4, "target_y": 3},
        {"applied": True, "operation": "CHANGE_HOME_CITY", "unit_id": 7, "target_x": 4, "target_y": 3},
        {"unit_id": "U1", "target_city_id": "C2"},
    ),
    _WriteCase(
        "manage_espionage", Category.WORLD_SYSTEMS, schemas.ManageEspionageResultDTO, "applied",
        {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": 2, "target_city_id": 4, "as_diplomat": False},
        {"applied": True, "operation": "MOVE_SPY", "agent_index": 0, "target_player_id": 2, "target_city_id": 4},
        {"target_city_id": "X1"}, native_slots=("plotter_player_id",),
    ),
    _WriteCase(
        "execute_world_congress_action", Category.WORLD_SYSTEMS, schemas.WorldCongressActionResultDTO, "applied",
        {"operation": "DIPLO_VOTE", "target_player_id": 22}, {"applied": True, "operation": "DIPLO_VOTE"},
        {"target_player_id": "S3"}, native_slots=("resolution_id",),
    ),
    _WriteCase(
        "manage_great_works", Category.WORLD_SYSTEMS, schemas.ManageGreatWorksResultDTO, "applied",
        {"operation": "MOVE", "from_city_id": 3, "from_building": "BUILDING_MUSEUM", "from_slot": 0,
         "to_city_id": 5, "to_building": "BUILDING_MUSEUM", "to_slot": 1},
        {"applied": True, "operation": "MOVE"}, {"from_city_id": "C1", "to_city_id": "1:5"},
        native_slots=("partner_player_id",),
    ),
    _WriteCase(
        "execute_unit_mission", Category.UNIT_MISSION, schemas.UnitMissionResultDTO, "executed",
        {"unit_id": 7, "mission_category": "UPGRADE", "allow_declare_war": False},
        {"executed": True, "applied": True, "unit_id": 7, "mission_category": "UPGRADE", "upgraded_unit_id": 7,
         "unit_after": {"unit_id": 7, "name": "先锋", "unit_type": "UNIT_SWORDSMAN", "x": 3, "y": 2,
                        "hp": 73, "max_hp": 100, "moves_left": 1, "max_moves": 2, "combat_str": 14}},
        {"unit_id": "U1"}, native_slots=("target_x", "target_y"),
    ),
)

# 显式列出设计中的 25 个只读工具以及独立的收尾、运维入口。
_READ_ONLY = {
    "get_turn_overview", "get_unit_context_and_candidates", "get_bridge_status", "wait_for_next_turn",
    "get_empire_intel", "get_city_detail", "get_progression_options", "get_city_production_options",
    "get_city_citizens", "get_pending_city_capture", "get_diplomacy_overview", "get_pending_diplo_prompt",
    "get_city_states_overview", "get_religion_overview", "get_ideology_and_special_choices",
    "get_trade_routes_overview", "get_espionage_overview", "get_world_congress_overview",
    "get_culture_and_tourism_overview", "get_victory_and_demographics", "get_game_metadata",
    "get_explored_map", "get_notifications", "get_tech_tree", "preview_unit_path",
}
_NON_ATOMIC_WRITES = ("end_turn", "save_turn_snapshot", "load_turn_snapshot", "switch_to_live")
_SOURCE = Path(__file__).resolve().parents[3] / "src" / "civ5_agent_console" / "orchestrator"


def test_layer2_t1_public_write_routes_registered_contract():
    """独立对账设计预期、M2 真实注册签名和 13 类原子写入路由。"""
    expected_categories = {case.tool: case.category for case in _CASES}
    assert len(expected_categories) == 26
    assert len(_CASES) == len({case.sample_id for case in _CASES}) == 27
    assert set(expected_categories.values()) == set(Category)
    assert len(Category) == 13
    assert {name: route.category for name, route in WRITE_COMMAND_ROUTES.items()} == expected_categories
    assert {case.tool for case in _CASES if case.no_entity_slot_reason} == {
        "set_research_tech", "adopt_policy", "found_pantheon", "set_faith_purchase_preference",
        "choose_ideology", "choose_free_great_person",
    }
    assert len(_READ_ONLY) == 25
    assert WRITE_COMMAND_ROUTES.keys().isdisjoint(_READ_ONLY | set(_NON_ATOMIC_WRITES))

    # 注册工具只闭包捕获 runtime，本测试仅取得名称及签名。
    server = create_civ5_mcp_server(object(), log_level="CRITICAL")
    registered_names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert set(expected_categories) | _READ_ONLY | set(_NON_ATOMIC_WRITES) <= registered_names
    for case in _CASES:
        registered = server._tool_manager.get_tool(case.tool)
        signature = inspect.signature(registered.fn)
        expected_parameters = case.native_args.keys() | set(case.native_slots)
        assert expected_parameters <= signature.parameters.keys(), (case.sample_id, signature)
        signature.bind(**case.native_args)
        assert bool(case.no_entity_slot_reason) != bool(case.ref_args or case.target_refs), case.sample_id
        runtime_method = getattr(Civ5BridgeRuntime, case.tool)
        declared_result = get_type_hints(runtime_method)["return"]
        assert case.result_model in (get_args(declared_result) or (declared_result,)), case.sample_id
        assert case.success_field in case.result_model.model_fields, case.sample_id


_FORBIDDEN_RESPONSIBILITY = re.compile(
    r"HighRiskGrantDTO|grant|(?:risk|authorization|approval|authori[sz]ed).*(?:quota|allowance|budget|ledger|account|usage|limit|balance)"
    r"|(?:quota|allowance|budget|ledger|account|usage|limit|balance).*(?:risk|authorization|approval)"
    r"|preview.*drift|drift.*preview|(?:confirm|confirmation|token).*preview.*(?:compar|check|match|validat)"
    r"|(?:compar|check|match|validat).*(?:confirm|confirmation|token).*preview"
    r"|(?:授权|高危|审批).*(?:额度|配额|账本|记账)|预览.*漂移",
    flags=re.IGNORECASE,
)


def _ast_names(node: ast.AST) -> tuple[str, ...]:
    """读取 AST 中的符号、字段键和前置注解，以便定位越界职责。"""
    if isinstance(node, ast.alias):
        return (node.name, node.asname or "")
    if isinstance(node, ast.ImportFrom):
        return (node.module or "",)
    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        return (node.name,)
    if isinstance(node, ast.arg):
        return (node.arg,)
    if isinstance(node, ast.Name):
        return (node.id,)
    if isinstance(node, ast.Attribute):
        return (node.attr,)
    if isinstance(node, ast.keyword):
        return (node.arg or "",)
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
        return (node.slice.value,)
    if isinstance(node, ast.Dict):
        return tuple(key.value for key in node.keys if isinstance(key, ast.Constant) and isinstance(key.value, str))
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        value = node.value
        if all(part.isidentifier() for part in value.replace(".", "-").split("-")):
            return (value,)
    return ()


def test_layer2_t1_public_write_routes_ast_responsibility_boundary():
    """静态检查适配器模块和公开写签名，防止授权账本或确认预览漂移逻辑进入适配层。"""
    adapter_paths = sorted((_SOURCE / "game_adapter").glob("*.py"))
    assert adapter_paths
    trees = {path.name: ast.parse(path.read_text(encoding="utf-8"), filename=str(path)) for path in adapter_paths}
    violations = []
    for filename, tree in trees.items():
        for node in ast.walk(tree):
            for name in _ast_names(node):
                key = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]", "", name)
                if _FORBIDDEN_RESPONSIBILITY.search(key):
                    violations.append((filename, node.lineno, name))
    assert violations == []

    ports = _SOURCE / "ports.py"
    protocol = ast.parse(ports.read_text(encoding="utf-8"), filename=str(ports))
    for tree, class_name in (
        (trees["layer2_adapter.py"], "DeterministicGameAdapter"),
        (protocol, "DeterministicGamePort"),
    ):
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
        method = next(node for node in cls.body if isinstance(node, ast.AsyncFunctionDef)
                      and node.name == "execute_command")
        assert [arg.arg for arg in method.args.args] == ["self", "command"]
        assert ast.unparse(method.args.args[1].annotation) == "AtomicGameCommandDTO"
        assert ast.unparse(method.returns) == "CommandExecReceiptDTO"
        assert not (method.args.posonlyargs or method.args.kwonlyargs or method.args.vararg
                    or method.args.kwarg or method.args.defaults or method.args.kw_defaults)


class _WriteWire(MemoryTransportHarness):
    """只在 JSON-RPC 服务端收包后返回脚本响应，保留适配器与协议栈。"""

    def __init__(self, *, ambiguous: bool) -> None:
        """扩充可见盘面，供双城与重复来源反例使用。"""
        super().__init__(self._reply)
        self.world = _rich_world()
        self.replies: dict[str, dict[str, Any]] = {}
        overview = self.world.models[OVERVIEW]
        city = overview.our_cities[0].model_copy(update={"city_id": 5, "name": "安提乌姆", "x": 4, "y": 3})
        overview.our_cities.append(city)
        self.world.tiles.append(_tile(4, 3, city=schemas.ExploredTileCityDTO(
            city_id=5, owner_id=1, name=city.name, pop=city.pop, hp=city.hp, max_hp=city.max_hp,
        )))
        unit = overview.our_units[0].model_copy(update={"unit_id": 8, "name": "卫队", "x": 4, "y": 4})
        overview.our_units.append(unit)
        self.world.tiles.append(_friendly(8, 4, 4, "卫队"))
        if ambiguous:
            same_id = _make_enemy(2, 7, 8, 4, "UNIT_WARRIOR")
            overview.visible_enemies.append(same_id)
            self.world.models[INTEL].visibility.visible_enemies = list(overview.visible_enemies)
            self.world.tiles.append(_tile(8, 4, enemy_unit=same_id, enemy_units=[same_id]))

    def _reply(self, name: str, args: dict[str, Any]) -> Reply:
        """响应同步读和明确排队的单次写，意外下行可由传输日志追溯。"""
        if name in self.replies:
            return ok_reply(self.replies.pop(name))
        if name == MAP:
            args = {key: value for key, value in args.items() if value is not None}
            return ok_reply(self.world.page(args).model_dump(mode="json"))
        if name in self.world.models:
            return ok_reply(self.world.models[name].model_dump(mode="json"))
        pytest.fail(f"未预期的 MCP 传输调用 {name}")


@asynccontextmanager
async def _open_bundle(
    monkeypatch: pytest.MonkeyPatch, root: Path, *, ambiguous: bool = False,
) -> AsyncIterator[tuple[GameAdapterBundle, _WriteWire]]:
    """通过公开工厂建立独立盘面，确保两轨写入都从同一初始状态出发。"""
    root.mkdir()
    bundle = create_game_adapter(config=build_config(), asset_store=DiskStore(root))
    assert type(bundle) is GameAdapterBundle
    wire = _WriteWire(ambiguous=ambiguous)
    monkeypatch.setattr(bundle.game_port._state._session, "_transport_factory", wire.factory)
    try:
        await bundle.game_port.sync_turn_context()
        wire.current_server.calls.clear()
        yield bundle, wire
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize("case", _CASES, ids=lambda case: case.sample_id)
async def test_layer2_t1_public_write_routes_direct_success(monkeypatch, tmp_path, case):
    """逐路检查公开回执和实际下发参数，并对有实体的入口逐键比较两轨。"""
    model = case.result_model.model_validate(case.payload, strict=True)
    assert type(model) is case.result_model
    assert case.payload[case.success_field] is getattr(model, case.success_field) is True

    captures = []
    variants = (False,) if case.no_entity_slot_reason else (False, True)
    for reference in variants:
        command = case.command(reference=reference)
        async with _open_bundle(monkeypatch, tmp_path / command.command_id) as (bundle, wire):
            wire.replies[case.tool] = case.payload
            receipt = await bundle.game_port.execute_command(command)
            assert type(receipt) is CommandExecReceiptDTO
            assert receipt.command_id == command.command_id
            assert receipt.ok is True
            assert receipt.side_effect_committed is True
            assert receipt.confirm_token_auto_consumed is False
            assert receipt.new_turn_seq is None and receipt.error_code is None
            assert re.search(r"[\u4e00-\u9fff]", receipt.summary)
            assert not wire.replies
            (call,) = wire.current_server.calls
            assert call.tool_name == case.tool
            assert call.arguments == case.native_args
            # JSON 对比同时约束类型，避免 True 和 1 在字典比较中被视为相同。
            assert json.dumps(call.arguments, sort_keys=True) == json.dumps(case.native_args, sort_keys=True)
            captures.append(call.arguments)
            if case.tool == "execute_unit_mission":
                assert receipt.delta_observation["upgraded_unit_id"] == 7
    if case.no_entity_slot_reason is None:
        assert captures[0] == captures[1]


@pytest.mark.parametrize("case", _CASES, ids=lambda case: case.sample_id)
async def test_layer2_t1_public_write_routes_false_domain_success(monkeypatch, tmp_path, case):
    """仅翻转独立预期的成功位，验证其他结果字段为真也不能结算。"""
    command = case.command()
    async with _open_bundle(monkeypatch, tmp_path / "false-success") as (bundle, wire):
        wire.replies[case.tool] = case.payload | {case.success_field: False}
        with pytest.raises(GameAdapterFaultError) as failure:
            await bundle.game_port.execute_command(command)
        assert failure.value.fault.code == "WRITE_EXECUTION_UNCONFIRMED"
        assert case.success_field in failure.value.fault.message
        assert failure.value.confirmation_sent is False
        (call,) = wire.current_server.calls
        assert call.tool_name == case.tool


async def _assert_local_rejection(bundle, wire, command, error_code, message_fragment):
    """比较拒绝前后的原缓存和公开短码，确保本地错误不改变盘面或触发传输。"""
    state = bundle.game_port._state
    cache = state.require_cache()
    shortcode = bundle.shortcode_port
    index = shortcode.format_index_markdown()
    resolved = {entry.short_code: shortcode.resolve_entity(entry.short_code) for entry in cache.short_codes}
    assert resolved and all(resolved.values())

    receipt = await bundle.game_port.execute_command(command)

    assert type(receipt) is CommandExecReceiptDTO
    assert receipt.command_id == command.command_id
    assert receipt.ok is False
    assert receipt.side_effect_committed is False
    assert receipt.confirm_token_auto_consumed is False
    assert receipt.error_code == error_code
    assert receipt.error_message and receipt.error_message.strip()
    assert message_fragment in receipt.error_message
    assert wire.current_server.calls == []
    assert wire.generation_count == 1
    assert state.require_cache() == cache
    assert shortcode.format_index_markdown() == index
    assert {code: shortcode.resolve_entity(code) for code in resolved} == resolved


@pytest.mark.parametrize("case", _CASES, ids=lambda case: case.sample_id)
async def test_layer2_t1_public_write_routes_wrong_category(monkeypatch, tmp_path, case):
    """每个入口传入合法实参和不匹配的类别，逐项验证前拒。"""
    wrong_category = next(category for category in Category if category is not case.category)
    command = case.command(category=wrong_category)
    async with _open_bundle(monkeypatch, tmp_path / "wrong-category") as (bundle, wire):
        await _assert_local_rejection(bundle, wire, command, "INVALID_PARAMS", "类别")


_UNKNOWN_TOOLS = (*_NON_ATOMIC_WRITES, "submit_turn_plan", "unknown_atomic_write", "get_turn_overview")
_REJECTIONS = (
    *(pytest.param(tool, Category.WORLD_SYSTEMS, {}, {}, "UNKNOWN_TOOL", "未登记", id=tool)
      for tool in _UNKNOWN_TOOLS),
    pytest.param(
        "promote_unit", Category.UNIT_STEP, {"unit_id": 7, "promotion": 2}, {}, "INVALID_PARAMS", "类别",
        id="wrong-category",
    ),
    pytest.param(
        "promote_unit", Category.UNIT_PROMOTE, {"unit_id": 7, "promotion": 2, "confirm_token": "outside"}, {},
        "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN", "确认令牌", id="confirm-token-top-level",
    ),
    pytest.param(
        "propose_or_execute_deal", Category.DIPLOMACY_DEAL_AND_ACTION,
        {"target_player_id": 2, "deal_spec": {"from_us": [{"type": "GOLD", "amount": 10, "confirm_token": "outside"}]}},
        {}, "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN", "确认令牌", id="confirm-token-nested",
    ),
    pytest.param(
        "promote_unit", Category.UNIT_PROMOTE, {"unit_id": 7, "promotion": 2}, {},
        "INVALID_PARAMS", "歧义", id="cross-owner-same-id",
    ),
    pytest.param(
        "promote_unit", Category.UNIT_PROMOTE, {"unit_id": 8, "promotion": 2}, {"actor_ref": "U1"},
        "INVALID_PARAMS", "来源冲突", id="actor-ref-conflict",
    ),
    pytest.param(
        "execute_city_state_action", Category.CITY_STATE_ACTION,
        {"minor_player_id": 23, "action_type": "PLEDGE_PROTECTION"}, {"target_ref": "S3"},
        "INVALID_PARAMS", "来源冲突", id="target-ref-conflict",
    ),
    pytest.param(
        "propose_or_execute_deal", Category.DIPLOMACY_DEAL_AND_ACTION,
        {"target_player_id": 2, "deal_spec": _NATIVE_DEAL, "evaluate_only": True}, {},
        "INVALID_PARAMS", "evaluate_only", id="evaluate-only",
    ),
    pytest.param(
        "promote_unit", Category.UNIT_PROMOTE, {"unit_id": True, "promotion": 2}, {},
        "INVALID_PARAMS", "实体引用", id="boolean-unit-id",
    ),
    pytest.param(
        "set_research_tech", Category.TECH_AND_POLICY, {"tech": 4, "extra_option": "invalid"}, {},
        "INVALID_PARAMS", "不支持的参数键", id="unknown-param",
    ),
    pytest.param(
        "set_research_tech", Category.TECH_AND_POLICY, {"tech": 4}, {"target_ref": "U1"},
        "INVALID_PARAMS", "target_ref", id="target-ref-without-slot",
    ),
    pytest.param(
        "choose_ideology", Category.RELIGION_AND_IDEOLOGY, {"is_revolution": True}, {"actor_ref": "U1"},
        "INVALID_PARAMS", "actor_ref", id="actor-ref-without-slot",
    ),
)


@pytest.mark.parametrize("tool,category,params,fields,error_code,message_fragment", _REJECTIONS)
async def test_layer2_t1_public_write_routes_precheck_matrix(
    monkeypatch, tmp_path, request, tool, category, params, fields, error_code, message_fragment,
):
    """从正常合法视野触发每条前拒，验证原因、原指令 ID、零下行及原索引。"""
    sample_id = request.node.callspec.id
    ambiguous = sample_id == "cross-owner-same-id"
    command = AtomicGameCommandDTO(
        command_id=f"reject-{sample_id}", category=category, mcp_tool_name=tool, params=params, **fields,
    )
    async with _open_bundle(monkeypatch, tmp_path / "local-precheck", ambiguous=ambiguous) as (bundle, wire):
        if ambiguous:
            assert bundle.shortcode_port.resolve_entity(7, "UNIT") is None
            for ref, owner in (("1:7", 1), ("2:7", 2)):
                entry = bundle.shortcode_port.resolve_entity(ref, "UNIT")
                assert entry is not None and entry.owner_player_id == owner
        await _assert_local_rejection(bundle, wire, command, error_code, message_fragment)

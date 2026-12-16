"""验证后半域的路由、嵌套实体归属和 M2 分支边界。"""

from dataclasses import replace
from types import MappingProxyType

import pytest

from civ5_agent_console.orchestrator.game_adapter.layer2_write_params_core import (
    CORE_WRITE_ROUTES,
    CommandPrecheckError,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_write_params_domains import (
    DOMAIN_WRITE_ROUTES,
    WRITE_COMMAND_ROUTES,
    normalize_deal_spec,
    normalize_vote_allocations,
    prepare_write_command,
)
from civ5_agent_console.orchestrator.game_adapter.short_codes import EntityKey, EntityObservation
from civ5_agent_console.schemas import (
    ChooseArchaeologyResultDTO,
    ChooseGreatPersonResultDTO,
    ChooseIdeologyResultDTO,
    CityStateActionResultDTO,
    DiplomacyActionResultDTO,
    FoundOrEnhanceReligionResultDTO,
    FoundPantheonResultDTO,
    ManageEspionageResultDTO,
    ManageGreatWorksResultDTO,
    ManageTradeUnitResultDTO,
    ProposeDealResultDTO,
    RespondDiploPromptResultDTO,
    SetFaithPurchasePrefResultDTO,
    WorldCongressActionResultDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum as Category,
    AtomicGameCommandDTO,
    ShortCodeEntityKindEnum as Kind,
)

from .test_layer2_shared import rig


@pytest.fixture
async def state(rig, monkeypatch):
    """准备真实适配器与实体索引，并验证前置检查零 MCP 调用。"""
    adapter, session, _ = rig
    turn = await adapter.synchronize()
    observations = (
        EntityObservation(EntityKey(Kind.OUR_UNIT, 1, 7), 4, 5, unit_type="WARRIOR"),
        EntityObservation(EntityKey(Kind.OUR_CITY, 1, 30), 5, 6),
        EntityObservation(EntityKey(Kind.OUR_CITY, 1, 31), 7, 8),
        EntityObservation(EntityKey(Kind.ENEMY_CITY, 2, 50), 12, 16),
        EntityObservation(EntityKey(Kind.ENEMY_CITY, 2, 51), 21, 22, "REVEALED_FOG"),
        EntityObservation(EntityKey(Kind.ENEMY_CITY, 3, 52), 13, 17),
        EntityObservation(EntityKey(Kind.CITY_STATE, 22, 22), 18, 19),
    )
    adapter.resolver.update(turn.game_id, turn.turn_number, observations)
    cache = replace(adapter.require_cache(), observations=observations)
    monkeypatch.setattr(adapter.perception, "_cache", cache)
    session.calls.clear()
    yield adapter
    assert session.calls == []


def _prepare(state, tool, params, *, category=None, **fields):
    """保留原始参数类型，再通过统一入口分发。"""
    if category is None:
        category = WRITE_COMMAND_ROUTES[tool].category
    command = AtomicGameCommandDTO.model_construct(
        command_id="e4-2", category=category, mcp_tool_name=tool, params=params, **fields,
    )
    return prepare_write_command(state, command)


@pytest.mark.parametrize(
    "tool, params, fields, arguments, model",
    [
        ("found_pantheon", {"belief": 0}, {}, {"belief": 0}, FoundPantheonResultDTO),
        ("found_or_enhance_religion", {
            "mode": "FOUND", "religion": 0, "founder_belief": 1, "follower_belief": 2, "enhancer_belief": None,
        }, {"target_ref": "1:30", "target_x": 5, "target_y": 6},
         {"mode": "FOUND", "religion": 0, "founder_belief": 1, "follower_belief": 2, "city_x": 5, "city_y": 6},
         FoundOrEnhanceReligionResultDTO),
        ("set_faith_purchase_preference", {"purchase_type": " faith_purchase_building ", "item": 0},
         {}, {"purchase_type": "BUILDING", "item": 0}, SetFaithPurchasePrefResultDTO),
        ("choose_ideology", {"is_revolution": True, "ideology": None}, {},
         {"is_revolution": True}, ChooseIdeologyResultDTO),
        ("choose_free_great_person", {"unit_type": 0, "source_kind": "MAYA"}, {},
         {"unit_type": 0, "source_kind": "MAYA"}, ChooseGreatPersonResultDTO),
        ("choose_archaeology_action", {"choice": "LANDMARK"}, {"actor_ref": "1:7", "target_ref": "2:50"},
         {"choice": "LANDMARK", "unit_id": 7, "plot_x": 12, "plot_y": 16}, ChooseArchaeologyResultDTO),
        ("propose_or_execute_deal", {"deal_spec": {}, "is_peace_negotiation": True}, {"target_ref": 2},
         {"target_player_id": 2, "deal_spec": {"from_us": [], "from_them": []}, "evaluate_only": False,
          "is_peace_negotiation": True, "close_after": True}, ProposeDealResultDTO),
        ("execute_diplomacy_action", {"action_type": "DEMAND", "extra_params": {
            "deal_spec": {"from_them": [{"item_type": "GOLD", "gold": 10}]}, "close_after": False,
        }}, {"target_ref": 2},
         {"target_player_id": 2, "action_type": "DEMAND", "extra_params": {
             "deal_spec": {"from_us": [], "from_them": [{"type": "GOLD", "amount": 10}]}, "close_after": False,
         }}, DiplomacyActionResultDTO),
        ("respond_to_diplo_prompt", {"response_action": "LEAVE", "response_index": 1}, {},
         {"response_action": "LEAVE", "response_index": 1}, RespondDiploPromptResultDTO),
        ("execute_city_state_action", {"action_type": "GIFT_UNIT", "minor_player_id": 22, "gold_amount": None},
         {"actor_ref": "1:7", "target_ref": "S1"},
         {"action_type": "GIFT_UNIT", "minor_player_id": 22, "unit_id": 7}, CityStateActionResultDTO),
        ("manage_trade_unit", {"operation": "ESTABLISH_ROUTE", "target_city_id": None, "trade_connection_type": 0},
         {"actor_ref": "1:7", "target_ref": "2:50"},
         {"operation": "ESTABLISH_ROUTE", "unit_id": 7, "target_x": 12, "target_y": 16, "trade_connection_type": 0},
         ManageTradeUnitResultDTO),
        ("manage_espionage", {"operation": "STEAL_TECH", "tech": 0, "agent_index": None}, {"target_ref": "S1"},
         {"operation": "STEAL_TECH", "tech": 0, "target_player_id": 22}, ManageEspionageResultDTO),
        ("execute_world_congress_action", {"operation": "DIPLO_VOTE", "choice": None}, {"target_ref": "S1"},
         {"operation": "DIPLO_VOTE", "target_player_id": 22}, WorldCongressActionResultDTO),
        ("manage_great_works", {"operation": "MOVE", "from_building": 0, "to_building": " BUILDING_MUSEUM ",
                               "from_slot": 0, "to_slot": 1, "work_index": None},
         {"actor_ref": "1:30", "target_ref": "1:31"},
         {"operation": "MOVE", "from_city_id": 30, "to_city_id": 31, "from_building": 0,
          "to_building": "BUILDING_MUSEUM", "from_slot": 0, "to_slot": 1}, ManageGreatWorksResultDTO),
    ],
)
def test_layer2_write_params_domains_route(state, tool, params, fields, arguments, model):
    """逐入口核对工具参数及回执类型。"""
    prepared = _prepare(state, tool, params, **fields)
    assert (prepared.tool_name, prepared.category) == (tool, DOMAIN_WRITE_ROUTES[tool].category)
    assert prepared.arguments == arguments
    assert prepared.expected_model is model
    assert prepared.success_field == "applied"


def test_layer2_write_params_domains_dispatch(state):
    """锁定只读调度表、类别覆盖及前拒错误码。"""
    assert type(DOMAIN_WRITE_ROUTES) is MappingProxyType
    assert type(WRITE_COMMAND_ROUTES) is MappingProxyType
    assert len(CORE_WRITE_ROUTES) == 12
    assert len(DOMAIN_WRITE_ROUTES) == 14
    assert len(WRITE_COMMAND_ROUTES) == 26
    assert not CORE_WRITE_ROUTES.keys() & DOMAIN_WRITE_ROUTES.keys()
    assert {route.category for route in WRITE_COMMAND_ROUTES.values()} == set(Category)
    assert len(Category) == 13
    assert not any("snapshot" in tool for tool in WRITE_COMMAND_ROUTES)
    for tool in ("end_turn", "switch_to_live", "unknown"):
        with pytest.raises(CommandPrecheckError) as error:
            _prepare(state, tool, {}, category=Category.WORLD_SYSTEMS)
        assert error.value.error_code == "UNKNOWN_TOOL"
    with pytest.raises(CommandPrecheckError) as error:
        _prepare(state, "found_pantheon", {"belief": 1}, category=Category.WORLD_SYSTEMS)
    assert error.value.error_code == "INVALID_PARAMS"
    with pytest.raises(CommandPrecheckError):
        prepare_write_command(state, {})
    assert _prepare(state, "set_research_tech", {"tech": 0}).arguments == {"tech": 0}


def test_layer2_write_params_domains_nested_deal(state):
    """按出让方核对城市归属，同时合并同值别名并解析第三方短码。"""
    deal = {
        "from_us": [{"type": "CITY", "city_id": "1:30"}, {"type": "GOLD", "amount": 10, "gold": 10}],
        "from_them": [{"type": "CITY", "city_id": "2:50"},
                      {"type": "THIRD_PARTY_PEACE", "third_party_player_id": "S1"}],
    }
    args = _prepare(state, "propose_or_execute_deal", {"target_player_id": 2, "deal_spec": deal}).arguments
    assert args["evaluate_only"] is False
    assert args["deal_spec"] == {
        "from_us": [{"type": "CITY", "city_id": 30}, {"type": "GOLD", "amount": 10}],
        "from_them": [{"type": "CITY", "city_id": 50}, {"type": "THIRD_PARTY_PEACE", "third_party_player_id": 22}],
    }
    args = _prepare(state, "respond_to_diplo_prompt",
                    {"response_action": "COUNTER_DEAL", "counter_deal_spec": deal}, target_ref=2).arguments
    assert args["counter_deal_spec"]["from_them"][0]["city_id"] == 50


def test_layer2_write_params_domains_deal_null_aliases(state):
    """三个交易入口均以非空别名补全条目，并省略无值字段。"""
    deal = {"from_them": [
        {"type": "GOLD", "amount": None, "gold": 10},
        {"type": "GOLD", "amount": 10, "gold": None},
        {"type": "RESOURCE", "resource": None, "resource_id": 0},
        {"type": None, "item_type": "GPT", "gpt": None, "gold_per_turn": 3, "duration": 30},
        {"type": "CITY", "x": None, "city_x": 7, "y": 8, "city_y": None, "duration": None},
    ]}
    expected = {"from_us": [], "from_them": [
        {"type": "GOLD", "amount": 10},
        {"type": "GOLD", "amount": 10},
        {"type": "RESOURCE", "resource": 0},
        {"type": "GPT", "amount": 3, "duration": 30},
        {"type": "CITY", "x": 7, "y": 8},
    ]}

    proposal = _prepare(state, "propose_or_execute_deal", {"deal_spec": deal}, target_ref=2).arguments
    demand = _prepare(state, "execute_diplomacy_action", {
        "action_type": "DEMAND", "extra_params": {"deal_spec": deal},
    }, target_ref=2).arguments
    counter = _prepare(state, "respond_to_diplo_prompt", {
        "response_action": "COUNTER_DEAL", "counter_deal_spec": deal,
    }, target_ref=2).arguments

    assert proposal["deal_spec"] == expected
    assert demand["extra_params"]["deal_spec"] == expected
    assert counter["counter_deal_spec"] == expected


@pytest.mark.parametrize("item, message", [
    ({"type": "GOLD", "amount": None, "gold": 10, "gpt": 11}, "冲突别名"),
    ({"type": "GOLD", "amount": 1, "gold": True, "gpt": None}, "冲突别名"),
    ({"type": "GOLD", "amount": None, "gold": None, "gpt": None, "gold_per_turn": None}, "无效交易条目"),
])
def test_layer2_write_params_domains_deal_null_alias_rejections(state, item, message):
    """空值占位后仍须校验非空别名冲突及交易项必填字段。"""
    with pytest.raises(CommandPrecheckError, match=message):
        normalize_deal_spec(state, {"from_us": [item]}, param_name="deal_spec", target_player_id=2)


@pytest.mark.parametrize("side, ref", [
    ("from_them", "2:51"), ("from_them", "3:52"), ("from_them", "1:30"), ("from_them", 999),
    ("from_them", True), ("from_us", "2:50"),
])
def test_layer2_write_params_domains_deal_city_rejections(state, side, ref):
    """拒绝未知、迷雾、错属及错误类型的交易城市。"""
    with pytest.raises(CommandPrecheckError):
        normalize_deal_spec(state, {side: [{"type": "CITY", "city_id": ref}]},
                            param_name="deal_spec", target_player_id=2)


@pytest.mark.parametrize("item", [
    {"type": "GOLD", "amount": 10, "gold": 11},
    {"type": "GOLD", "amount": True},
    {"type": "GOLD", "amount": 1, "unknown": 2},
    {"type": "RESOURCE", "resource_id": -1},
    {"type": "THIRD_PARTY_WAR", "third_party_player_id": True},
])
def test_layer2_write_params_domains_deal_item_rejections(state, item):
    """拒绝别名冲突、错误类型及 DTO 的交易项不变量违规。"""
    with pytest.raises(CommandPrecheckError):
        normalize_deal_spec(state, {"from_us": [item]}, param_name="deal_spec", target_player_id=2)


def test_layer2_write_params_domains_diplo_branches(state):
    """共战玩家归一化，弹窗原生 ID 在无缓存时仍有效。"""
    args = _prepare(state, "execute_diplomacy_action", {
        "action_type": "COOP_WAR_OFFER", "extra_params": {"third_party_player_id": "S1", "plotter_id": None},
    }, target_ref=2).arguments
    assert args["extra_params"] == {"third_party_player_id": 22}
    state.invalidate()
    assert _prepare(state, "respond_to_diplo_prompt", {
        "response_action": "DISCUSS_RESPONSE", "target_player_id": 2, "data2": -7, "leave_after": False,
    }).arguments == {"response_action": "DISCUSS_RESPONSE", "target_player_id": 2, "data2": -7, "leave_after": False}
    assert _prepare(state, "choose_archaeology_action", {"choice": 5}).arguments == {"choice": 5}
    with pytest.raises(CommandPrecheckError):
        _prepare(state, "respond_to_diplo_prompt", {"response_action": "LEAVE"}, target_ref="S1")


@pytest.mark.parametrize(
    "tool, params, fields, arguments",
    [
        ("found_or_enhance_religion", {"mode": "ENHANCE", "follower_belief": 0, "enhancer_belief": 1},
         {"target_x": 5, "target_y": 6},
         {"mode": "ENHANCE", "follower_belief": 0, "enhancer_belief": 1, "city_x": 5, "city_y": 6}),
        ("found_or_enhance_religion", {"mode": "REFORMATION", "reformation_belief": 0, "follower_belief": None},
         {}, {"mode": "REFORMATION", "reformation_belief": 0}),
        ("set_faith_purchase_preference", {"purchase_type": "NO_AUTOMATIC_FAITH_PURCHASE", "item": None},
         {}, {"purchase_type": "NONE"}),
        ("execute_city_state_action", {"action_type": "GIFT_TILE_IMPROVEMENT", "disable": None},
         {"target_ref": "S1", "target_x": 18, "target_y": 19},
         {"action_type": "GIFT_TILE_IMPROVEMENT", "minor_player_id": 22, "plot_x": 18, "plot_y": 19}),
        ("manage_trade_unit", {"operation": "CHANGE_HOME_CITY", "target_city_id": 30, "trade_connection_type": None},
         {"actor_ref": "1:7", "target_ref": "1:30", "target_x": 5, "target_y": 6},
         {"operation": "CHANGE_HOME_CITY", "unit_id": 7, "target_city_id": 30, "target_x": 5, "target_y": 6}),
        ("manage_trade_unit", {"operation": "CHANGE_HOME_CITY", "target_x": 5, "target_y": 6},
         {"actor_ref": "1:7"}, {"operation": "CHANGE_HOME_CITY", "unit_id": 7, "target_x": 5, "target_y": 6}),
        ("manage_espionage", {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": -1, "target_city_id": -1},
         {}, {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": -1, "target_city_id": -1, "as_diplomat": False}),
        ("manage_espionage", {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": "S1", "target_city_id": 23},
         {}, {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": 22, "target_city_id": 23, "as_diplomat": False}),
        ("manage_espionage", {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": 1, "target_city_id": "1:30"},
         {}, {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": 1, "target_city_id": 30, "as_diplomat": False}),
        ("manage_espionage", {"operation": "STAGE_COUP", "agent_index": 0, "target_city_id": None},
         {}, {"operation": "STAGE_COUP", "agent_index": 0}),
        ("manage_espionage", {"operation": "SHARE_INTRIGUE", "target_player_id": 2, "plotter_player_id": "S1",
                             "intrigue_type": -1}, {},
         {"operation": "SHARE_INTRIGUE", "target_player_id": 2, "plotter_player_id": 22, "intrigue_type": -1}),
        ("execute_world_congress_action", {"operation": "PROPOSE_ENACT", "resolution_type": 0, "choice": -1},
         {}, {"operation": "PROPOSE_ENACT", "resolution_type": 0, "choice": -1}),
        ("execute_world_congress_action", {"operation": "PROPOSE_REPEAL", "resolution_id": 0, "target_player_id": None},
         {}, {"operation": "PROPOSE_REPEAL", "resolution_id": 0}),
        ("execute_world_congress_action", {"operation": "VOTE", "abstain": True, "votes": 2, "resolution_id": None},
         {}, {"operation": "VOTE", "abstain": True, "votes": 2}),
        ("execute_world_congress_action", {"operation": "VOTE", "resolution_id": 0, "votes": -1, "allocations": None},
         {}, {"operation": "VOTE", "resolution_id": 0, "votes": -1}),
        ("execute_world_congress_action", {"operation": "VOTE", "votes": None, "allocations": [
            {"direction": "REPEAL", "resolution_id": 0, "votes": -2},
            {"resolution_id": 1, "votes": 3, "choice": 0},
        ]}, {}, {"operation": "VOTE", "allocations": [
            {"direction": "REPEAL", "resolution_id": 0, "votes": -2, "choice": -1},
            {"direction": "ENACT", "resolution_id": 1, "votes": 3, "choice": 0},
        ]}),
        ("manage_great_works", {"operation": "SET_SWAPPABLE", "work_class": 0, "work_index": -1},
         {}, {"operation": "SET_SWAPPABLE", "work_class": 0, "work_index": -1}),
        ("manage_great_works", {"operation": "SWAP", "your_work_index": 0, "their_work_index": 1},
         {"target_ref": "S1"}, {"operation": "SWAP", "partner_player_id": 22, "your_work_index": 0, "their_work_index": 1}),
    ],
)
def test_layer2_write_params_domains_other_branches(state, tool, params, fields, arguments):
    """覆盖各分支的原生下发行为和显式空值占位。"""
    assert _prepare(state, tool, params, **fields).arguments == arguments


@pytest.mark.parametrize("tool, params, fields", [
    ("found_pantheon", {"belief": -1}, {}),
    ("found_pantheon", {"belief": True}, {}),
    ("found_pantheon", {"belief": "  "}, {}),
    ("found_pantheon", {"belief": 0}, {"target_ref": 2}),
    ("found_or_enhance_religion", {"mode": "REFORMATION", "reformation_belief": 0, "founder_belief": 1}, {}),
    ("found_or_enhance_religion", {"mode": "REFORMATION", "reformation_belief": 0}, {"target_x": 4}),
    ("set_faith_purchase_preference", {"purchase_type": "UNIT", "item": -1}, {}),
    ("set_faith_purchase_preference", {"purchase_type": "NONE", "item": 0}, {}),
    ("choose_ideology", {"ideology": None}, {}),
    ("choose_free_great_person", {"unit_type": -1}, {}),
    ("choose_archaeology_action", {"choice": 6}, {}),
    ("propose_or_execute_deal", {"evaluate_only": True, "is_peace_negotiation": True, "deal_spec": {}}, {"target_ref": 2}),
    ("propose_or_execute_deal", {"deal_spec": {}}, {"target_ref": 2}),
    ("propose_or_execute_deal", {"deal_spec": {}, "is_peace_negotiation": True, "target_player_id": 3}, {"target_ref": 2}),
    ("execute_diplomacy_action", {"action_type": "DEMAND", "extra_params": {
        "deal_spec": {"from_us": [{"type": "GOLD", "amount": 1}]},
    }}, {"target_ref": 2}),
    ("execute_diplomacy_action", {"action_type": "COOP_WAR_OFFER", "extra_params": {"third_party_player_id": 2}}, {"target_ref": 2}),
    ("execute_diplomacy_action", {"action_type": "DENOUNCE", "extra_params": {"target_player_id": None}}, {"target_ref": 2}),
    ("execute_diplomacy_action", {"action_type": "DENOUNCE", "extra_params": {"action_type": "DEMAND"}}, {"target_ref": 2}),
    ("execute_diplomacy_action", {"action_type": "DENOUNCE", "extra_params": {"unknown": False}}, {"target_ref": 2}),
    ("respond_to_diplo_prompt", {"response_action": "COUNTER_DEAL"}, {}),
    ("respond_to_diplo_prompt", {"response_action": "LEAVE", "response_index": 0}, {}),
    ("execute_city_state_action", {"action_type": "GIFT_GOLD", "gold_amount": 0}, {"target_ref": "S1"}),
    ("execute_city_state_action", {"action_type": "GIFT_GOLD", "gold_amount": 1, "disable": False}, {"target_ref": "S1"}),
    ("execute_city_state_action", {"action_type": "MAKE_PEACE", "minor_player_id": 22}, {"actor_ref": "1:7"}),
    ("manage_trade_unit", {"operation": "CHANGE_HOME_CITY", "target_city_id": 30},
     {"actor_ref": "1:7", "target_x": 7, "target_y": 8}),
    ("manage_trade_unit", {"operation": "CHANGE_HOME_CITY", "trade_connection_type": 0},
     {"actor_ref": "1:7", "target_ref": "1:30"}),
    ("manage_trade_unit", {"operation": "ESTABLISH_ROUTE", "target_city_id": 30},
     {"actor_ref": "1:7", "target_ref": "2:50"}),
    ("manage_espionage", {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": -1, "target_city_id": 30}, {}),
    ("manage_espionage", {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": -1}, {}),
    ("manage_espionage", {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": 1, "target_city_id": 50}, {}),
    ("manage_espionage", {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": 22, "target_city_id": 30}, {}),
    ("manage_espionage", {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": 22, "target_city_id": 52}, {}),
    ("manage_espionage", {"operation": "MOVE_SPY", "agent_index": 0, "target_player_id": 22, "target_city_id": "23"}, {}),
    ("manage_espionage", {"operation": "MOVE_SPY", "agent_index": 0}, {"target_ref": "S1"}),
    ("manage_espionage", {"operation": "SHARE_INTRIGUE", "target_player_id": 22}, {"target_ref": "S1"}),
    ("manage_espionage", {"operation": "STAGE_COUP", "agent_index": -1}, {}),
    ("manage_espionage", {"operation": "STEAL_TECH", "tech": -1}, {}),
    ("execute_world_congress_action", {"operation": "PROPOSE_ENACT", "resolution_type": -1}, {}),
    ("execute_world_congress_action", {"operation": "PROPOSE_REPEAL", "resolution_id": 0}, {"target_ref": 2}),
    ("execute_world_congress_action", {"operation": "VOTE", "abstain": True, "votes": -1}, {}),
    ("execute_world_congress_action", {"operation": "VOTE", "abstain": True, "resolution_id": 0}, {}),
    ("execute_world_congress_action", {"operation": "VOTE", "allocations": [{"resolution_id": 0, "votes": 1}], "votes": 1}, {}),
    ("execute_world_congress_action", {"operation": "VOTE", "resolution_id": 0}, {}),
    ("manage_great_works", {"operation": "MOVE", "from_building": -1, "to_building": 0, "from_slot": 0, "to_slot": 0},
     {"actor_ref": "1:30", "target_ref": "1:31"}),
    ("manage_great_works", {"operation": "MOVE", "from_building": 0, "to_building": 0, "from_slot": 0, "to_slot": -1},
     {"actor_ref": "1:30", "target_ref": "1:31"}),
    ("manage_great_works", {"operation": "SET_SWAPPABLE", "work_class": -1, "work_index": -1}, {}),
    ("manage_great_works", {"operation": "SET_SWAPPABLE", "work_class": 0, "work_index": -2}, {}),
    ("manage_great_works", {"operation": "SWAP", "your_work_index": 0, "their_work_index": -1}, {"target_ref": 2}),
])
def test_layer2_write_params_domains_invalid_branches(state, tool, params, fields):
    """前拒无落点顶层字段、非空跨分支字段及非法参数边界。"""
    with pytest.raises(CommandPrecheckError):
        _prepare(state, tool, params, **fields)


@pytest.mark.parametrize("allocations", [
    [], (), [{"resolution_id": False, "votes": 1}], [{"resolution_id": -1, "votes": 1}],
    [{"resolution_id": 1, "votes": 0}], [{"resolution_id": 1, "votes": True}],
    [{"resolution_id": 1, "votes": 1, "choice": False}],
    [{"resolution_id": 1, "votes": 1, "direction": " "}],
    [{"resolution_id": 1, "votes": 1, "direction": "UNKNOWN"}],
    [{"resolution_id": 1, "votes": 1, "extra": 1}],
])
def test_layer2_write_params_domains_invalid_allocations(allocations):
    """逐条检查分票列表、精确类型、方向和封闭键集。"""
    with pytest.raises(CommandPrecheckError) as error:
        normalize_vote_allocations(allocations)
    assert error.value.error_code == "INVALID_PARAMS"


class _IntSubclass(int):
    """模拟绕过模型构造的非原生整数。"""


@pytest.mark.parametrize("value", [float("nan"), float("inf"), _IntSubclass(1)])
def test_layer2_write_params_domains_non_json(state, value):
    """统一入口在分发前拒绝非有限数及非原生数值。"""
    with pytest.raises(CommandPrecheckError) as error:
        _prepare(state, "found_pantheon", {"belief": value})
    assert error.value.error_code == "INVALID_PARAMS"


def test_layer2_write_params_domains_embedded_token(state):
    """路由和直接调用的嵌套助手均拒绝调用方传入令牌。"""
    allocations = [{"resolution_id": 1, "votes": 1, "confirmToken": "secret"}]
    deal = {"from_us": [{"type": "GOLD", "amount": 1, "confirm_token": "secret"}]}
    with pytest.raises(CommandPrecheckError) as error:
        _prepare(state, "execute_world_congress_action", {"operation": "VOTE", "allocations": allocations})
    assert error.value.error_code == "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN"
    with pytest.raises(CommandPrecheckError) as error:
        normalize_vote_allocations(allocations)
    assert error.value.error_code == "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN"
    with pytest.raises(CommandPrecheckError) as error:
        normalize_deal_spec(state, deal, param_name="deal_spec", target_player_id=2)
    assert error.value.error_code == "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN"

"""通过真实写确认内核离线测试原子命令结算、升级和故障隔离。"""

from dataclasses import dataclass, field, replace
from time import time

import pytest

from civ5_agent_console import schemas
from civ5_agent_console.orchestrator.game_adapter.layer2_entities import resolve_target
from civ5_agent_console.orchestrator.game_adapter.layer2_write_confirm import WriteConfirmationKernel
from civ5_agent_console.orchestrator.game_adapter.layer2_write_exec import CommandExecutionOperations
from civ5_agent_console.orchestrator.game_adapter.layer2_write_params_domains import WRITE_COMMAND_ROUTES
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind as Outcome
from civ5_agent_console.orchestrator.game_adapter.protocol import McpToolCallOutcome
from civ5_agent_console.orchestrator.game_adapter.short_codes import EntityKey, EntityObservation
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum as Category,
    AtomicGameCommandDTO,
    ShortCodeEntityKindEnum as Kind,
)

from .test_layer2_shared import OVERVIEW, _friendly, rig

_TOKEN = "e4-test-confirm-915277"
_TARGET = {"target_x": 4, "target_y": 2}
_CAPTURE = {
    "target_city_after": {
        "city_id": "2:3", "owner_id": 2, "x": 4, "y": 2, "hp": 0, "captured": True,
    },
}


@dataclass(frozen=True)
class RouteCase:
    """以独立的原始回包和冲突变体验证一路工具的调用及结算契约。"""

    tool: str
    model: type
    params: dict
    payload: dict
    conflict: dict
    delta: dict = field(default_factory=dict)
    prompts: tuple[str, ...] = ()
    risk: str | None = None


_ROUTES = (
    RouteCase("execute_unit_step", schemas.ActionExecutionResultDTO,
              {"unit_id": 7, "action_type": "MELEE_ATTACK", "allow_declare_war": True, **_TARGET},
              {"executed": True, "action_type": "MELEE_ATTACK", **_TARGET, "delta_observation": _CAPTURE},
              {"target_x": 5}, {"delta_observation": _CAPTURE}, ("PENDING_CITY_CAPTURE",), "DECLARE_WAR"),
    RouteCase("promote_unit", schemas.PromoteUnitResultDTO,
              {"unit_id": 7, "promotion": 2},
              {"promoted": True, "unit_id": 7, "promotion_id": 2, "promotion_type": "PROMOTION_DRILL_1",
               "level_before": 1, "level_after": 2, "is_promotion_ready_after": True},
              {"unit_id": 8}, {"level_before": 1, "level_after": 2, "is_promotion_ready_after": True},
              ("ENDTURN_BLOCKING_UNIT_PROMOTION",)),
    RouteCase("execute_unit_mission", schemas.UnitMissionResultDTO,
              {"unit_id": 7, "mission_category": "DELETE"},
              {"unit_id": 7, "mission_category": "DELETE", "executed": True, "applied": True, "unit_consumed": True},
              {"applied": False}, {"unit_consumed": True}, risk="UNIT_MISSION_HIGH_RISK"),
    RouteCase("set_city_production", schemas.SetProductionResultDTO,
              {"city_id": 3, "order_category": "UNIT", "item": "UNIT_ARCHER"},
              {"executed": True, "city_id": 3, "order_category": "UNIT", "item_type": "UNIT_ARCHER",
               "order_queue_length": 1},
              {"order_category": "BUILDING"}, {"order_queue_length": 1}),
    RouteCase("purchase_city_asset", schemas.PurchasePlotResultDTO,
              {"city_id": 3, "asset_kind": "PLOT", **_TARGET},
              {"purchased": True, "city_id": 3, "x": 4, "y": 2, "gold_before": 100, "gold_after": 50,
               "cost_paid": 50, "new_owner_id": 1},
              {"x": 5}, {"gold_before": 100, "gold_after": 50, "cost_paid": 50, "new_owner_id": 1},
              risk="CITY_PURCHASE"),
    RouteCase("execute_city_attack", schemas.CityAttackResultDTO,
              {"city_id": 3, **_TARGET},
              {"executed": True, "city_id": 3, **_TARGET, "delta_observation": {"newly_spotted_count": 0}},
              {"city_id": 4}),
    RouteCase("manage_city_status", schemas.ManageCityStatusResultDTO,
              {"city_id": 3, "action": "START_RAZE"},
              {"executed": True, "applied": True, "city_id": 3, "action": "START_RAZE"},
              {"applied": False}, risk="CITY_DESTRUCTIVE"),
    RouteCase("manage_city_citizens", schemas.ManageCityCitizensResultDTO,
              {"city_id": 3, "operation": "SET_AVOID_GROWTH", "avoid_growth": True},
              {"executed": True, "applied": True, "city_id": 3, "operation": "SET_AVOID_GROWTH", "avoid_growth": True},
              {"applied": False}, {"avoid_growth": True}),
    RouteCase("manage_city_queue_and_buildings", schemas.ManageCityQueueBuildingResultDTO,
              {"city_id": 3, "operation": "SWAP_QUEUE_ITEM", "queue_index": 0},
              {"executed": True, "applied": True, "city_id": 3, "operation": "SWAP_QUEUE_ITEM", "queue_length_after": 2},
              {"applied": False}, {"queue_length_after": 2}),
    RouteCase("resolve_city_capture", schemas.ResolveCityCaptureResultDTO,
              {"city_id": 3, "decision": "PUPPET"},
              {"executed": True, "applied": True, "city_id": 3, "decision": "PUPPET"},
              {"applied": False}),
    RouteCase("set_research_tech", schemas.SetResearchResultDTO, {"tech": 4},
              {"executed": True, "tech_type": "TECH_POTTERY", "tech_id": 4, "free_techs_after": 1},
              {"tech_id": 5}, {"free_techs_after": 1}, ("ENDTURN_BLOCKING_FREE_TECH",)),
    RouteCase("adopt_policy", schemas.AdoptPolicyResultDTO, {"target": 0},
              {"adopted": True, "target_id": 0, "target_type": "POLICY_TRADITION", "culture_before": 25,
               "culture_after": 0, "free_policies_after": 1, "end_turn_status": {"blocking_type_name": "NO_BLOCKING"}},
              {"target_id": 1}, {"culture_before": 25, "culture_after": 0, "free_policies_after": 1},
              ("ENDTURN_BLOCKING_FREE_POLICY",)),
    RouteCase("found_pantheon", schemas.FoundPantheonResultDTO, {"belief": 0},
              {"applied": True, "belief_id": 0, "belief_type": "BELIEF_TEST", "faith_before": 10, "faith_after": 0,
               "blocking_after": "ENDTURN_BLOCKING_FREE_TECH",
               "end_turn_status": {"blocking_type_name": "ENDTURN_BLOCKING_FREE_TECH"}},
              {"belief_id": 1}, {"faith_before": 10, "faith_after": 0}, ("ENDTURN_BLOCKING_FREE_TECH",)),
    RouteCase("found_or_enhance_religion", schemas.FoundOrEnhanceReligionResultDTO,
              {"mode": "FOUND", "religion": 0, "founder_belief": 1, "follower_belief": 2},
              {"applied": True, "mode": "FOUND", "religion_id": 0, "belief_count_after": 2, "blocking_after": "UNKNOWN"},
              {"mode": "ENHANCE"}, {"religion_id": 0, "belief_count_after": 2}),
    RouteCase("set_faith_purchase_preference", schemas.SetFaithPurchasePrefResultDTO,
              {"purchase_type": "BUILDING", "item": 0},
              {"applied": True, "purchase_type": "BUILDING", "item_id": 0, "current_item_after": 0},
              {"purchase_type": "UNIT"}, {"current_item_after": 0}),
    RouteCase("choose_ideology", schemas.ChooseIdeologyResultDTO, {"is_revolution": True},
              {"applied": True, "is_revolution": True, "ideology_branch_id": 3},
              {"is_revolution": False}, {"ideology_branch_id": 3}, risk="IDEOLOGY_REVOLUTION"),
    RouteCase("choose_free_great_person", schemas.ChooseGreatPersonResultDTO,
              {"unit_type": "UNIT_GREAT_SCIENTIST", "source_kind": "FREE"},
              {"applied": True, "source_kind": "FREE", "unit_id": 30, "unit_type": "UNIT_GREAT_SCIENTIST",
               "remaining_before": 1, "remaining_after": 0},
              {"source_kind": "MAYA"}, {"unit_id": 30, "unit_type": "UNIT_GREAT_SCIENTIST",
                                        "remaining_before": 1, "remaining_after": 0}),
    RouteCase("choose_archaeology_action", schemas.ChooseArchaeologyResultDTO,
              {"choice": "LANDMARK", "unit_id": 7, "plot_x": 4, "plot_y": 2},
              {"applied": True, "choice_id": 1, "choice_name": "LANDMARK", "unit_id": 7, "plot_x": 4, "plot_y": 2},
              {"unit_id": 8}),
    RouteCase("propose_or_execute_deal", schemas.ProposeDealResultDTO,
              {"target_player_id": 2, "deal_spec": {}, "is_peace_negotiation": True},
              {"applied": True, "target_player_id": 2, "evaluate_only": False, "gold_delta": 0},
              {"evaluate_only": True}, {"gold_delta": 0}, risk="DIPLOMACY_HIGH_RISK"),
    RouteCase("execute_diplomacy_action", schemas.DiplomacyActionResultDTO,
              {"target_player_id": 2, "action_type": "DENOUNCE"},
              {"applied": True, "target_player_id": 2, "action_type": "DENOUNCE", "is_denounced_after": True},
              {"target_player_id": 3}, {"is_denounced_after": True}, risk="DIPLOMACY_HIGH_RISK"),
    RouteCase("respond_to_diplo_prompt", schemas.RespondDiploPromptResultDTO,
              {"response_action": "LEAVE", "target_player_id": 2},
              {"applied": True, "response_action": "LEAVE", "target_player_id": 2},
              {"response_action": "ACCEPT_DEAL"}),
    RouteCase("execute_city_state_action", schemas.CityStateActionResultDTO,
              {"minor_player_id": 22, "action_type": "PLEDGE_PROTECTION"},
              {"applied": True, "minor_player_id": 22, "action_type": "PLEDGE_PROTECTION",
               "influence_before": 11, "influence_after": 12, "influence_delta": 1},
              {"minor_player_id": 23}, {"influence_before": 11, "influence_after": 12, "influence_delta": 1}),
    RouteCase("manage_trade_unit", schemas.ManageTradeUnitResultDTO,
              {"operation": "ESTABLISH_ROUTE", "unit_id": 7, **_TARGET},
              {"applied": True, "operation": "ESTABLISH_ROUTE", "unit_id": 7, **_TARGET, "routes_used_after": 2,
               "blocking_after": "ENDTURN_BLOCKING_NONE"},
              {"unit_id": 8}, {"routes_used_after": 2}),
    RouteCase("manage_espionage", schemas.ManageEspionageResultDTO, {"operation": "STAGE_COUP", "agent_index": 0},
              {"applied": True, "operation": "STAGE_COUP", "agent_index": 0, "minor_ally_after": 1},
              {"agent_index": 1}, {"minor_ally_after": 1}, risk="ESPIONAGE_COUP"),
    RouteCase("execute_world_congress_action", schemas.WorldCongressActionResultDTO,
              {"operation": "PROPOSE_REPEAL", "resolution_id": 1},
              {"applied": True, "operation": "PROPOSE_REPEAL", "remaining_proposals_after": 0},
              {"timed_out": True}, {"remaining_proposals_after": 0}),
    RouteCase("manage_great_works", schemas.ManageGreatWorksResultDTO,
              {"operation": "SET_SWAPPABLE", "work_class": 1, "work_index": -1},
              {"applied": True, "operation": "SET_SWAPPABLE"}, {"operation": "SWAP"}),
)
_STEP = _ROUTES[0]
_HIGH_RISK = {case.risk: case for case in _ROUTES if case.risk is not None}


@pytest.fixture
async def execution(rig, monkeypatch):
    """沿用真实视野与解析器，仅截获写调用并按脚本提供协议回包。"""
    state, session, _ = rig
    turn = await state.synchronize()
    original_cache = state.require_cache()
    added = (
        EntityObservation(EntityKey(Kind.OUR_CITY, 1, 3), 4, 2),
        EntityObservation(EntityKey(Kind.CITY_STATE, 22, 22), 5, 2),
    )
    state.resolver.update(turn.game_id, turn.turn_number, (*original_cache.observations, *added))
    kernel = WriteConfirmationKernel(state)
    calls, replies = [], []
    read = session.call_tool

    async def call_tool(name, arguments, **options):
        """原样转交同步读调用，写调用记录参数和接收回执模型。"""
        if name not in WRITE_COMMAND_ROUTES:
            return await read(name, arguments, **options)
        calls.append((name, arguments.copy(), options.get("expected_model")))
        assert replies, "发生意外写入或重复调用"
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(session, "call_tool", call_tool)
    return state, session, kernel, CommandExecutionOperations(state, kernel), calls, replies


def _command(case, *, wrong_category=False):
    """使用正式指令 DTO 进入生产入口，必要时选取确实不匹配的分类。"""
    category = WRITE_COMMAND_ROUTES[case.tool].category
    if wrong_category:
        category = next(item for item in Category if item is not category)
    return AtomicGameCommandDTO(command_id="write-exec-test", category=category,
                                mcp_tool_name=case.tool, params=case.params)


def _ok(case, **updates):
    """保留原始载荷，并按该路预期 DTO 解包供 E3 再次严格核验。"""
    raw = case.payload | updates
    return McpToolCallOutcome(Outcome.OK, case.tool, raw, model=case.model.model_validate(raw))


def _challenge(case, *, token=_TOKEN):
    """构造对应 M2 风险类型的有限期挑战，令牌仅提供给内核验证。"""
    raw = {
        "requires_confirmation": True, "status": "CONFIRMATION_REQUIRED", "tool_name": case.tool,
        "risk_category": case.risk, "confirm_token": token, "expires_at_epoch": time() + 90,
        "ttl_sec": 90, "action_summary": token,
    }
    return McpToolCallOutcome(Outcome.CONFIRM_REQUIRED, case.tool, raw,
                              confirm_required=schemas.ConfirmRequiredDTO.model_validate(raw))


def _error(case, code):
    """构造结构化业务错误，验证首发与确认后使用不同结算语义。"""
    raw = {"ok": False, "code": code, "message": f"工具拒绝 confirm_token={_TOKEN}", "tool_name": case.tool}
    return McpToolCallOutcome(Outcome.BUSINESS_REJECTED, case.tool, raw, tool_error=schemas.ToolErrorDTO.model_validate(raw))


def _assert_rejected(receipt):
    """核对拒绝回执的三个布尔位及完全空的提交附带信息。"""
    assert (receipt.ok, receipt.side_effect_committed, receipt.confirm_token_auto_consumed) == (False, False, False)
    assert receipt.error_code and receipt.error_message
    assert (receipt.delta_observation, receipt.derived_pending_prompts, receipt.new_turn_seq) == ({}, [], None)


def test_layer2_write_exec_route_table():
    """确保参数化测试包含登记的每一路以及全部七个高危分类。"""
    assert len(_ROUTES) == len({case.tool for case in _ROUTES}) == 26
    assert {case.tool for case in _ROUTES} == WRITE_COMMAND_ROUTES.keys()
    assert _HIGH_RISK.keys() == {
        "DECLARE_WAR", "CITY_PURCHASE", "UNIT_MISSION_HIGH_RISK", "CITY_DESTRUCTIVE", "IDEOLOGY_REVOLUTION",
        "DIPLOMACY_HIGH_RISK", "ESPIONAGE_COUP",
    }


@pytest.mark.parametrize("case", _ROUTES, ids=lambda case: case.tool)
async def test_layer2_write_exec_commits(execution, case, caplog):
    """逐路核对正向回执、二发令牌增量及写入后的视野失效。"""
    state, _, kernel, operations, calls, replies = execution
    if case.risk:
        replies.append(_challenge(case))
    replies.append(_ok(case, turn_seq=777, diagnostic=_TOKEN))
    receipt = await operations.execute_command(_command(case))
    assert receipt.ok is True and receipt.side_effect_committed is True
    assert receipt.confirm_token_auto_consumed is bool(case.risk)
    assert any("\u4e00" <= char <= "\u9fff" for char in receipt.summary)
    assert receipt.delta_observation == case.delta
    assert receipt.derived_pending_prompts == list(case.prompts)
    assert receipt.new_turn_seq is None and receipt.error_code is None
    assert len(calls) == (2 if case.risk else 1) and replies == []
    first = calls[0]
    assert first[0] == case.tool and first[2] is case.model and "confirm_token" not in first[1]
    if case.risk:
        assert calls[1] == (case.tool, first[1] | {"confirm_token": _TOKEN}, case.model)
    assert _TOKEN not in receipt.model_dump_json() + caplog.text + repr(kernel.unresolved_writes)
    assert not kernel.is_isolated and state.require_turn().turn_number == 12
    with pytest.raises(ValueError):
        state.require_cache()


@pytest.mark.parametrize("case", _ROUTES, ids=lambda case: case.tool)
async def test_layer2_write_exec_category_precheck(execution, case):
    """每个工具配错类别都在本地前拒，保留原视野和未隔离状态。"""
    state, _, kernel, operations, calls, _ = execution
    cache = state.require_cache()
    receipt = await operations.execute_command(_command(case, wrong_category=True))
    _assert_rejected(receipt)
    assert receipt.error_code == "INVALID_PARAMS" and "类别" in receipt.error_message
    assert not calls and not kernel.is_isolated and state.require_cache() == cache


@pytest.mark.parametrize("case", _ROUTES, ids=lambda case: case.tool)
async def test_layer2_write_exec_conflict_isolates(execution, case):
    """领域回显、显式布尔位或结算超时冲突均阻止继续写入。"""
    state, _, kernel, operations, calls, replies = execution
    if case.risk:
        replies.append(_challenge(case))
    replies.append(_ok(case, **case.conflict))
    with pytest.raises(GameAdapterFaultError) as failure:
        await operations.execute_command(_command(case))
    expected = "WRITE_SETTLE_TIMED_OUT" if "timed_out" in case.conflict else "WRITE_DOMAIN_VALIDATION_FAILED"
    assert failure.value.fault.code == expected and failure.value.confirmation_sent is bool(case.risk)
    assert kernel.unresolved_writes[0].reason_code == expected
    with pytest.raises(ValueError):
        state.require_cache()
    with pytest.raises(GameAdapterFaultError) as isolated:
        await operations.execute_command(_command(case, wrong_category=True))
    assert isolated.value.fault.code == "UNRESOLVED_WRITE_ISOLATED"
    assert len(calls) == (2 if case.risk else 1) and not replies
    assert _TOKEN not in repr(kernel.unresolved_writes) + str(failure.value) + str(isolated.value)


@pytest.mark.parametrize("city_id", [None, 3], ids=["pending-capture", "explicit-city"])
async def test_layer2_write_exec_capture_city_after(execution, city_id):
    """待决弹窗可以定位城市，指定主体时后置城市编号仍须一致。"""
    _, _, kernel, operations, calls, replies = execution
    city_after = {"city_id": 3 if city_id is None else 4, "name": "Test City",
                  "x": 4, "y": 2, "pop": 2, "hp": 80}
    params = {"decision": "PUPPET"} if city_id is None else {"city_id": city_id, "decision": "PUPPET"}
    case = RouteCase("resolve_city_capture", schemas.ResolveCityCaptureResultDTO, params,
                     {"executed": True, "applied": True, "city_id": 3, "decision": "PUPPET",
                      "city_after": city_after}, {})
    replies.append(_ok(case))
    if city_id is None:
        receipt = await operations.execute_command(_command(case))
        assert receipt.ok and receipt.side_effect_committed and not kernel.is_isolated
        assert receipt.delta_observation["city_after"]["city_id"] == 3
        assert "city_id" not in calls[0][1]
    else:
        with pytest.raises(GameAdapterFaultError) as failure:
            await operations.execute_command(_command(case))
        assert failure.value.fault.code == "WRITE_DOMAIN_VALIDATION_FAILED"
        assert kernel.unresolved_writes[0].reason_code == "WRITE_DOMAIN_VALIDATION_FAILED"
        assert calls[0][1]["city_id"] == 3
    assert len(calls) == 1 and not replies


@pytest.mark.parametrize(("build_type_echo", "conflict"), [
    pytest.param({"build_type": "BUILD_FARM"}, False, id="uppercase"),
    pytest.param({"build_type": " build_farm "}, False, id="mixed-format"),
    pytest.param({}, False, id="missing"),
    pytest.param({"build_type": None}, False, id="null"),
    pytest.param({"build_type": ""}, False, id="empty"),
    pytest.param({"build_type": "   "}, False, id="blank"),
    pytest.param({"build_type": "BUILD_MINE"}, True, id="conflict"),
])
async def test_layer2_write_exec_build_improvement_echo(execution, build_type_echo, conflict):
    """建造回显可省略，提供有效标识时须与实际下发项目一致。"""
    _, _, kernel, operations, calls, replies = execution
    case = RouteCase("execute_unit_mission", schemas.UnitMissionResultDTO,
                     {"unit_id": 7, "mission_category": "BUILD_IMPROVEMENT", "build_type": "build_farm"},
                     {"unit_id": 7, "mission_category": "BUILD_IMPROVEMENT", "executed": True, "applied": True}, {})
    replies.append(_ok(case, **build_type_echo))
    if conflict:
        with pytest.raises(GameAdapterFaultError) as failure:
            await operations.execute_command(_command(case))
        assert failure.value.fault.code == "WRITE_DOMAIN_VALIDATION_FAILED"
        assert kernel.unresolved_writes[0].reason_code == "WRITE_DOMAIN_VALIDATION_FAILED"
    else:
        receipt = await operations.execute_command(_command(case))
        assert receipt.ok and receipt.side_effect_committed and not kernel.is_isolated
    assert len(calls) == 1 and not replies
    assert calls[0][1]["build_type"] == "build_farm"


@pytest.mark.parametrize(("tool", "field", "different"), [
    ("execute_unit_step", "action_type", "MOVE"),
    ("set_research_tech", "tech_id", 5),
    ("promote_unit", "promotion_id", 3),
    ("found_or_enhance_religion", "religion_id", 1),
    ("adopt_policy", "target_id", 1),
    ("respond_to_diplo_prompt", "target_player_id", 3),
    ("manage_espionage", "agent_index", 1),
])
@pytest.mark.parametrize("conflict", [False, True], ids=["null", "conflict"])
async def test_layer2_write_exec_nullable_echo(execution, tool, field, different, conflict):
    """有明确成功证据的回包可含空观测，非空冲突仍须隔离。"""
    _, _, kernel, operations, calls, replies = execution
    case = next(route for route in _ROUTES if route.tool == tool)
    if case.risk:
        replies.append(_challenge(case))
    replies.append(_ok(case, **{field: different if conflict else None}))
    if conflict:
        with pytest.raises(GameAdapterFaultError) as failure:
            await operations.execute_command(_command(case))
        assert failure.value.fault.code == "WRITE_DOMAIN_VALIDATION_FAILED"
        assert kernel.unresolved_writes[0].reason_code == "WRITE_DOMAIN_VALIDATION_FAILED"
    else:
        receipt = await operations.execute_command(_command(case))
        assert receipt.ok and receipt.side_effect_committed and not kernel.is_isolated
    assert len(calls) == (2 if case.risk else 1) and not replies


@pytest.mark.parametrize(("tool", "argument", "value", "echo"), [
    ("promote_unit", "promotion", "promotion_drill_1", {"promotion_type": "PROMOTION_DRILL_1"}),
    ("set_city_production", "item", "unit_archer", {"item_type": "UNIT_ARCHER"}),
    ("set_research_tech", "tech", "tech_pottery", {"tech_type": " TECH_POTTERY "}),
    ("adopt_policy", "target", "policy_tradition", {"target_type": "POLICY_TRADITION"}),
    ("found_pantheon", "belief", "belief_test", {"belief_type": "BELIEF_TEST"}),
    ("set_faith_purchase_preference", "item", "unit_missionary",
     {"purchase_type": "UNIT", "item_type": "UNIT_MISSIONARY"}),
    ("choose_ideology", "ideology", "policy_branch_freedom", {"ideology_branch_type": "POLICY_BRANCH_FREEDOM"}),
    ("choose_free_great_person", "unit_type", "unit_scientist", {"unit_type": "UNIT_SCIENTIST"}),
    ("manage_espionage", "tech", "tech_pottery", {"operation": "STEAL_TECH", "tech_type": "TECH_POTTERY"}),
])
async def test_layer2_write_exec_identifier_echo(execution, tool, argument, value, echo):
    """M2 规范化项目标识的大小写及空白后，仍可确认对应原命令。"""
    _, _, kernel, operations, calls, replies = execution
    case = next(route for route in _ROUTES if route.tool == tool)
    params = case.params | {argument: value}
    if tool == "set_faith_purchase_preference":
        params["purchase_type"] = "UNIT"
    if tool == "manage_espionage":
        params = {"operation": "STEAL_TECH", argument: value}
        case = replace(case, risk=None)
    if case.risk:
        replies.append(_challenge(case))
    replies.append(_ok(case, **echo))
    receipt = await operations.execute_command(_command(replace(case, params=params)))
    assert receipt.ok and receipt.side_effect_committed and not kernel.is_isolated
    assert len(calls) == (2 if case.risk else 1) and not replies
    assert calls[0][1][argument] == value


@pytest.mark.parametrize("unit_id", [7, 10])
@pytest.mark.parametrize("confirmed", [False, True])
@pytest.mark.parametrize("conflict", [False, True])
async def test_layer2_write_exec_upgrade(execution, unit_id, confirmed, conflict):
    """升级后再同步继承同号或换号短码，证据冲突记录正确的确认位。"""
    state, session, kernel, operations, calls, replies = execution
    unit = session.models[OVERVIEW].our_units[0].model_copy(
        update={"unit_id": unit_id, "unit_type": "UNIT_SWORDSMAN"},
    )
    case = RouteCase("execute_unit_mission", schemas.UnitMissionResultDTO,
                     {"unit_id": 7, "mission_category": "UPGRADE", "allow_declare_war": confirmed},
                     {"unit_id": 7, "mission_category": "UPGRADE", "executed": True, "applied": True,
                      "upgraded_unit_id": 99 if conflict else unit_id, "unit_after": unit.model_dump(mode="json")},
                     {}, risk="DECLARE_WAR" if confirmed else None)
    if confirmed:
        replies.append(_challenge(case))
    replies.append(_ok(case))
    if conflict:
        with pytest.raises(GameAdapterFaultError) as failure:
            await operations.execute_command(_command(case))
        assert failure.value.fault.code == "UPGRADE_EVIDENCE_CONFLICT"
        assert failure.value.confirmation_sent is confirmed and failure.value.fault.retryable is False
        assert kernel.unresolved_writes[0].confirmation_sent is confirmed
        with pytest.raises(GameAdapterFaultError) as isolated:
            await operations.execute_command(_command(case, wrong_category=True))
        assert isolated.value.fault.code == "UNRESOLVED_WRITE_ISOLATED"
    else:
        receipt = await operations.execute_command(_command(case))
        assert receipt.ok and receipt.side_effect_committed
        assert receipt.confirm_token_auto_consumed is confirmed
        assert receipt.delta_observation["upgraded_unit_id"] == unit_id
        assert receipt.delta_observation["unit_after"]["unit_type"] == "UNIT_SWORDSMAN"
        assert not state.resolve_entity("U1") and not kernel.is_isolated
        session.models[OVERVIEW].our_units = [unit]
        session.tiles = [_friendly(unit_id)]
        session.tiles[0].friendly_units[0].unit_type = unit.unit_type
        await state.synchronize()
        entry, raw_id = resolve_target(state, "1:7:WARRIOR", "UNIT")
        assert (entry.short_code, raw_id, entry.entity_id) == ("U1", unit_id, f"1:{unit_id}:WARRIOR->SWORDSMAN")
    assert len(calls) == 1 + confirmed and not replies


async def test_layer2_write_exec_upgrade_requires_source(execution, monkeypatch):
    """保留短码可解析性，去掉存活单位观测以命中升级专属前拒。"""
    state, _, kernel, operations, calls, _ = execution
    cache = replace(state.require_cache(), observations=())
    monkeypatch.setattr(state.perception, "_cache", cache)
    case = replace(_ROUTES[2], params={"unit_id": 7, "mission_category": "UPGRADE"})
    assert resolve_target(state, 7, "UNIT")[1] == 7
    receipt = await operations.execute_command(_command(case))
    _assert_rejected(receipt)
    assert receipt.error_code == "INVALID_PARAMS" and "原单位证据" in receipt.error_message
    assert not calls and not kernel.is_isolated and state.require_cache() == cache


@pytest.mark.parametrize("read_only", [False, True])
async def test_layer2_write_exec_first_rejection(execution, read_only):
    """首发明确零副作用时产生三假回执，确认链保持可用。"""
    state, _, kernel, operations, calls, replies = execution
    cache = state.require_cache()
    if read_only:
        raw = {"executed": False, "blocked_by": "READ_ONLY_MODE", "tool_name": _STEP.tool,
               "error_reason": "只读模式禁止当前写入"}
        replies.append(McpToolCallOutcome(Outcome.READ_ONLY_BLOCKED, _STEP.tool, raw,
                                          read_only_blocked=schemas.ReadOnlyBlockedDTO.model_validate(raw)))
    else:
        replies.append(_error(_STEP, "NO_MOVES_LEFT"))
    receipt = await operations.execute_command(_command(_STEP))
    _assert_rejected(receipt)
    assert receipt.error_code == ("READ_ONLY_MODE" if read_only else "NO_MOVES_LEFT")
    assert len(calls) == 1 and not kernel.is_isolated and state.require_cache() == cache


@pytest.mark.parametrize(("confirmed", "fault"), [
    (False, "lua"), (False, "disconnect"), (False, "timeout"),
    (True, "disconnect"), (True, "timeout"), (True, "challenge"), (True, "rejected"), (True, "hook"),
])
async def test_layer2_write_exec_fault_matrix(execution, monkeypatch, caplog, confirmed, fault):
    """确认前后故障保留真实发送位，重复挑战或后处理失败均不第三发。"""
    from civ5_agent_console.orchestrator.game_adapter import layer2_write_exec

    _, session, kernel, operations, calls, replies = execution
    case = _STEP
    if fault == "hook":
        unit = session.models[OVERVIEW].our_units[0].model_dump(mode="json")
        case = replace(_ROUTES[2], params={"unit_id": 7, "mission_category": "UPGRADE", "allow_declare_war": True},
                       payload={"unit_id": 7, "mission_category": "UPGRADE", "executed": True, "applied": True,
                                "upgraded_unit_id": 7, "unit_after": unit}, risk="DECLARE_WAR")

        async def broken_hook(_state, _source, _reply, *, confirmation_sent):
            """检验钩子已收到确认位后注入异常，验证 E3 负责隔离及脱敏。"""
            assert confirmation_sent is True
            raise RuntimeError(_TOKEN)

        monkeypatch.setattr(layer2_write_exec, "record_confirmed_upgrade", broken_hook)

    if confirmed:
        replies.append(_challenge(case))
    injected = {
        "lua": _error(case, "LUA_EXECUTION_ERROR"),
        "disconnect": ConnectionError(_TOKEN if confirmed else "连接断开"),
        "timeout": TimeoutError(_TOKEN if confirmed else "调用超时"),
        "challenge": _challenge(case, token="unexpected-second-confirmation-token"),
        "rejected": _error(case, "NO_MOVES_LEFT"),
        "hook": _ok(case),
    }[fault]
    replies.append(injected)
    with pytest.raises(GameAdapterFaultError) as failure:
        await operations.execute_command(_command(case))
    assert failure.value.confirmation_sent is confirmed and failure.value.fault.retryable is False
    assert len(calls) == 1 + confirmed and len(kernel.unresolved_writes) == 1 and not replies
    expected_code = {
        "lua": "LUA_EXECUTION_ERROR",
        "challenge": "CONFIRMATION_REPEATED_CHALLENGE",
        "rejected": "NO_MOVES_LEFT",
        "hook": "WRITE_POST_HOOK_FAILED",
    }.get(fault)
    if expected_code:
        assert failure.value.fault.code == expected_code
    if confirmed:
        assert calls[1][1] == calls[0][1] | {"confirm_token": _TOKEN}
    with pytest.raises(GameAdapterFaultError) as isolated:
        await operations.execute_command(_command(case, wrong_category=True))
    assert isolated.value.fault.code == "UNRESOLVED_WRITE_ISOLATED" and len(calls) == 1 + confirmed
    exposed = str(failure.value) + caplog.text + repr(kernel.unresolved_writes)
    assert _TOKEN not in exposed and "unexpected-second-confirmation-token" not in exposed


@pytest.mark.parametrize("wrong_yield", [False, True])
async def test_layer2_write_exec_purchase_item(execution, wrong_yield):
    """覆盖购地之外的信仰购兵结果，并核对可证明的支付类型冲突。"""
    _, _, kernel, operations, calls, replies = execution
    case = RouteCase("purchase_city_asset", schemas.PurchaseItemResultDTO,
                     {"city_id": 3, "asset_kind": "UNIT", "item": "unit_archer", "yield_type": "FAITH"},
                     {"purchased": True, "city_id": 3, "item_category": "UNIT", "item_type": "UNIT_ARCHER",
                      "yield_type": "FAITH", "spawned_unit_id": 33, "faith_before": 150, "faith_after": 50},
                     {}, risk="CITY_PURCHASE")
    replies.extend((_challenge(case), _ok(case, yield_type="GOLD" if wrong_yield else "FAITH")))
    if wrong_yield:
        with pytest.raises(GameAdapterFaultError) as failure:
            await operations.execute_command(_command(case))
        assert failure.value.fault.code == "WRITE_DOMAIN_VALIDATION_FAILED"
        assert failure.value.confirmation_sent and kernel.is_isolated and len(calls) == 2
        return
    receipt = await operations.execute_command(_command(case))
    assert receipt.confirm_token_auto_consumed and receipt.delta_observation == {
        "faith_before": 150, "faith_after": 50, "spawned_unit_id": 33,
    }
    assert len(calls) == 2 and not kernel.is_isolated

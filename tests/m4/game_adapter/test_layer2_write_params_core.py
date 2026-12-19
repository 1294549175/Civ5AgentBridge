"""验证 E4-1 写参数规则、实体来源合并及原生回执契约。"""

from types import MappingProxyType

import pytest

from civ5_agent_console.orchestrator.game_adapter.layer2_write_params_core import (
    CORE_WRITE_ROUTES,
    CommandPrecheckError,
    precheck_raw_command_params,
    require_positive_int,
    resolve_merged_coords,
    resolve_merged_our_city,
)
from civ5_agent_console.orchestrator.game_adapter.short_codes import EntityKey, EntityObservation
from civ5_agent_console.schemas import (
    ActionExecutionResultDTO,
    AdoptPolicyResultDTO,
    CityAttackResultDTO,
    ManageCityCitizensResultDTO,
    ManageCityQueueBuildingResultDTO,
    ManageCityStatusResultDTO,
    PromoteUnitResultDTO,
    PurchaseItemResultDTO,
    PurchasePlotResultDTO,
    ResolveCityCaptureResultDTO,
    SetProductionResultDTO,
    SetResearchResultDTO,
    UnitMissionResultDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum as Category,
    AtomicGameCommandDTO,
    ShortCodeEntityKindEnum as Kind,
)

from .test_layer2_shared import rig


@pytest.fixture
async def state(rig):
    """保留真实回合状态与索引，提供可控的多主体、迷雾和无坐标实体。"""
    adapter, session, _ = rig
    turn = await adapter.synchronize()
    adapter.resolver.update(turn.game_id, turn.turn_number, [
        EntityObservation(EntityKey(Kind.OUR_UNIT, 1, 7), 4, 5, unit_type="WARRIOR"),
        EntityObservation(EntityKey(Kind.OUR_UNIT, 1, 10), 5, 5, unit_type="ARCHER"),
        EntityObservation(EntityKey(Kind.OUR_CITY, 1, 3), 5, 6),
        EntityObservation(EntityKey(Kind.OUR_CITY, 1, 6), 7, 8),
        EntityObservation(EntityKey(Kind.OUR_UNIT, 2, 80), 1, 2, unit_type="ARCHER"),
        EntityObservation(EntityKey(Kind.OUR_CITY, 2, 81), 3, 4),
        EntityObservation(EntityKey(Kind.ENEMY_UNIT, 2, 90), 12, 16, unit_type="ARCHER"),
        EntityObservation(EntityKey(Kind.ENEMY_UNIT, 2, 91), 21, 22, "REVEALED_FOG", unit_type="ARCHER"),
        EntityObservation(EntityKey(Kind.ENEMY_CITY, 2, 92)),
    ])
    session.calls.clear()
    yield adapter
    assert session.calls == []


def _command(tool, params, **fields):
    """绕过 DTO 转换，直接验证写参数层面对原始类型的处理。"""
    return AtomicGameCommandDTO.model_construct(
        command_id="e4-1", category=CORE_WRITE_ROUTES[tool].category, mcp_tool_name=tool, params=params, **fields,
    )


def _build(state, tool, params, **fields):
    """沿调用方顺序完成纯 JSON 检查及路由构建。"""
    command = _command(tool, params, **fields)
    return CORE_WRITE_ROUTES[tool].builder(state, command, precheck_raw_command_params(command))


@pytest.mark.parametrize(
    "tool, category, params, fields, arguments, model, success, applied",
    [
        ("execute_unit_step", Category.UNIT_STEP, {"unit_id": "1:7", "action_type": "MOVE_STEP"},
         {"actor_ref": "u1", "target_ref": "2:90:ARCHER", "target_x": 12, "target_y": 16},
         {"unit_id": 7, "action_type": "MOVE_STEP", "target_x": 12, "target_y": 16, "allow_declare_war": False},
         ActionExecutionResultDTO, "executed", False),
        ("promote_unit", Category.UNIT_PROMOTE, {"unit_id": 7, "promotion": 2},
         {"actor_ref": "1:7:WARRIOR"}, {"unit_id": 7, "promotion": 2},
         PromoteUnitResultDTO, "promoted", False),
        ("execute_unit_mission", Category.UNIT_MISSION, {"mission_category": "UPGRADE", "settle_delay_sec": 2},
         {"actor_ref": "1:7"}, {"unit_id": 7, "mission_category": "UPGRADE", "allow_declare_war": False,
                               "settle_delay_sec": 2.0},
         UnitMissionResultDTO, "executed", True),
        ("set_city_production", Category.CITY_PRODUCTION, {"city_id": "1:3", "order_category": "UNIT", "item": "UNIT_ARCHER"},
         {"actor_ref": "1:3(?)"}, {"city_id": 3, "order_category": "UNIT", "item": "UNIT_ARCHER", "clear_queue": True},
         SetProductionResultDTO, "executed", False),
        ("purchase_city_asset", Category.CITY_PURCHASE, {"asset_kind": "PLOT"},
         {"actor_ref": "c1", "target_ref": "2:90"},
         {"city_id": 3, "asset_kind": "PLOT", "yield_type": "GOLD", "target_x": 12, "target_y": 16},
         PurchasePlotResultDTO, "purchased", False),
        ("execute_city_attack", Category.CITY_CITIZENS_AND_STATUS, {"city_id": 3, "allow_declare_war": True},
         {"target_x": 12, "target_y": 16}, {"city_id": 3, "target_x": 12, "target_y": 16, "allow_declare_war": True},
         CityAttackResultDTO, "executed", False),
        ("manage_city_status", Category.CITY_CITIZENS_AND_STATUS, {"action": "STOP_RAZE"},
         {"actor_ref": 3}, {"city_id": 3, "action": "STOP_RAZE"}, ManageCityStatusResultDTO, "executed", True),
        ("manage_city_citizens", Category.CITY_CITIZENS_AND_STATUS, {"operation": "SET_AVOID_GROWTH", "avoid_growth": False},
         {"actor_ref": "C1"}, {"city_id": 3, "operation": "SET_AVOID_GROWTH", "avoid_growth": False},
         ManageCityCitizensResultDTO, "executed", True),
        ("manage_city_queue_and_buildings", Category.CITY_CITIZENS_AND_STATUS,
         {"city_id": "1:3", "operation": "SWAP_QUEUE_ITEM", "queue_index": 0},
         {}, {"city_id": 3, "operation": "SWAP_QUEUE_ITEM", "queue_index": 0},
         ManageCityQueueBuildingResultDTO, "executed", True),
        ("resolve_city_capture", Category.CITY_CAPTURE_RESOLVE, {"decision": "PUPPET", "city_id": 3},
         {"actor_ref": "c1"}, {"city_id": 3, "decision": "PUPPET"}, ResolveCityCaptureResultDTO, "executed", True),
        ("set_research_tech", Category.TECH_AND_POLICY, {"tech": " TECH_PHILOSOPHY "},
         {}, {"tech": "TECH_PHILOSOPHY"}, SetResearchResultDTO, "executed", False),
        ("adopt_policy", Category.TECH_AND_POLICY, {"target": 0},
         {}, {"target": 0, "target_category": "POLICY"}, AdoptPolicyResultDTO, "adopted", False),
    ],
)
def test_layer2_write_params_core_routes(state, tool, category, params, fields, arguments, model, success, applied):
    """逐路核对工具名、类别、精确原生字典、回执类型和成功标志。"""
    spec = CORE_WRITE_ROUTES[tool]
    assert spec.tool_name == tool and spec.category is category
    prepared = _build(state, tool, params, **fields)
    assert (prepared.tool_name, prepared.category) == (tool, category)
    assert prepared.arguments == arguments
    assert all(type(prepared.arguments[key]) is type(value) for key, value in arguments.items())
    assert prepared.expected_model is model
    assert prepared.success_field == success and prepared.require_applied_true is applied
    assert prepared.upgrade_unit_short_code == ("U1" if tool == "execute_unit_mission" else None)


def test_layer2_write_params_core_route_table():
    """路由表封闭且只读，避免运行期出现未登记的写工具。"""
    assert type(CORE_WRITE_ROUTES) is MappingProxyType
    assert len(CORE_WRITE_ROUTES) == 12
    with pytest.raises(TypeError):
        CORE_WRITE_ROUTES["extra"] = None


@pytest.mark.parametrize("kind, item, currency", [("BUILDING", "BUILDING_GRANARY", "GOLD"), ("UNIT", 2, "FAITH")])
@pytest.mark.parametrize("coords", [{}, {"target_x": None, "target_y": None}], ids=["omitted", "null"])
def test_layer2_write_params_core_purchase_item(state, kind, item, currency, coords):
    """购买建筑和单位保留项目标识及货币类型，省略坐标空占位。"""
    supplied = {"asset_kind": kind, "item": item, "yield_type": currency}
    prepared = _build(state, "purchase_city_asset", {**supplied, **coords}, actor_ref=3)
    assert prepared.expected_model is PurchaseItemResultDTO
    assert prepared.arguments == {"city_id": 3, **supplied}
    assert prepared.success_field == "purchased" and not prepared.require_applied_true


def test_layer2_write_params_core_purchase_plot_with_null_item(state):
    """购买地块接受项目空占位，并在下发时省略该槽位。"""
    prepared = _build(
        state, "purchase_city_asset",
        {"asset_kind": "PLOT", "item": None, "target_x": 12, "target_y": 16},
        actor_ref=3,
    )
    assert prepared.expected_model is PurchasePlotResultDTO
    assert prepared.arguments == {
        "city_id": 3, "asset_kind": "PLOT", "yield_type": "GOLD", "target_x": 12, "target_y": 16,
    }


@pytest.mark.parametrize(
    "params, fields",
    [
        ({"asset_kind": "PLOT", "item": "UNIT_ARCHER", "target_x": 12, "target_y": 16}, {}),
        ({"asset_kind": "PLOT", "item": 0, "target_x": 12, "target_y": 16}, {}),
        ({"asset_kind": "PLOT", "yield_type": "FAITH", "target_x": 12, "target_y": 16}, {}),
        ({"asset_kind": "PLOT", "target_y": 16}, {}),
        ({"asset_kind": "UNIT", "item": 1}, {"target_ref": "2:90"}),
        ({"asset_kind": "UNIT", "item": 1}, {"target_x": 12, "target_y": 16}),
        ({"asset_kind": "BUILDING", "item": 1, "target_x": 12, "target_y": 16}, {}),
        ({"asset_kind": "BUILDING", "item": 1, "target_x": 0, "target_y": None}, {}),
        ({"asset_kind": "UNIT", "item": 1, "target_x": None, "target_y": 0}, {}),
        ({"asset_kind": "BUILDING"}, {}),
    ],
)
def test_layer2_write_params_core_purchase_rejects(state, params, fields):
    """购地与项目购买的专用参数不得互相混入。"""
    with pytest.raises(CommandPrecheckError):
        _build(state, "purchase_city_asset", params, actor_ref=3, **fields)


@pytest.mark.parametrize(
    "operation, supplied, fields, expected",
    [
        ("TOGGLE_PLOT", {"plot_index": 0}, {}, {"plot_index": 0}),
        ("TOGGLE_PLOT", {"x": 12, "y": 16}, {"target_ref": "2:90"}, {"x": 12, "y": 16}),
        ("TOGGLE_PLOT", {}, {"target_x": 12, "target_y": 16}, {"x": 12, "y": 16}),
        ("TOGGLE_PLOT", {}, {"target_ref": "2:90"}, {"x": 12, "y": 16}),
        ("ADD_SPECIALIST", {"building": 7}, {}, {"building": 7}),
        ("ADD_SPECIALIST", {"building": 0}, {}, {"building": 0}),
        ("REMOVE_SPECIALIST", {"building": 0}, {}, {"building": 0}),
        ("REMOVE_SPECIALIST", {"building": " BUILDING_WORKSHOP "}, {}, {"building": "BUILDING_WORKSHOP"}),
        ("REMOVE_SLACKER", {}, {}, {}),
        ("SET_FOCUS", {"focus_type": "CITY_AI_FOCUS_TYPE_PRODUCTION"}, {}, {"focus_type": "CITY_AI_FOCUS_TYPE_PRODUCTION"}),
        ("SET_FOCUS", {"focus_type": -1}, {}, {"focus_type": -1}),
        ("SET_AVOID_GROWTH", {"avoid_growth": True}, {}, {"avoid_growth": True}),
        ("SET_MANUAL_SPECIALISTS", {"enabled": False}, {}, {"enabled": False}),
        ("RESET_CITIZENS", {"avoid_growth": None, "building": None}, {}, {}),
    ],
)
def test_layer2_write_params_core_citizens(state, operation, supplied, fields, expected):
    """市民八类动作只下发自身所需字段，坐标统一至原生 x/y。"""
    params = {"operation": operation, **supplied}
    prepared = _build(state, "manage_city_citizens", params, actor_ref="c1", **fields)
    assert prepared.arguments == {"city_id": 3, "operation": operation, **expected}
    assert prepared.expected_model is ManageCityCitizensResultDTO and prepared.require_applied_true


@pytest.mark.parametrize(
    "operation, supplied, fields",
    [
        ("TOGGLE_PLOT", {}, {}),
        ("TOGGLE_PLOT", {"plot_index": 1, "x": 12, "y": 16}, {}),
        ("TOGGLE_PLOT", {"plot_index": 1}, {"target_ref": "2:90"}),
        ("TOGGLE_PLOT", {"plot_index": -1}, {}),
        ("TOGGLE_PLOT", {"plot_index": False}, {}),
        ("TOGGLE_PLOT", {"x": 12}, {"target_x": 12, "target_y": 16}),
        ("TOGGLE_PLOT", {"x": 11, "y": 16}, {"target_x": 12, "target_y": 16}),
        ("ADD_SPECIALIST", {}, {}),
        ("SET_FOCUS", {"focus_type": "  "}, {}),
        ("SET_AVOID_GROWTH", {"avoid_growth": 0}, {}),
        ("SET_MANUAL_SPECIALISTS", {}, {}),
        ("REMOVE_SLACKER", {"enabled": False}, {}),
        ("RESET_CITIZENS", {}, {"target_ref": "2:90"}),
    ],
)
def test_layer2_write_params_core_citizens_rejects(state, operation, supplied, fields):
    """阻断缺参、跨操作传参、坐标冲突和非布尔开关。"""
    with pytest.raises(CommandPrecheckError):
        _build(state, "manage_city_citizens", {"operation": operation, **supplied}, actor_ref=3, **fields)


@pytest.mark.parametrize(
    "params, expected",
    [
        ({"operation": "POP_QUEUE_ITEM", "queue_index": 0, "building": None},
         {"operation": "POP_QUEUE_ITEM", "queue_index": 0}),
        ({"operation": "SELL_BUILDING", "building": "BUILDING_GRANARY", "queue_index": None},
         {"operation": "SELL_BUILDING", "building": "BUILDING_GRANARY"}),
        ({"operation": "SELL_BUILDING", "building": 0}, {"operation": "SELL_BUILDING", "building": 0}),
    ],
)
def test_layer2_write_params_core_queue(state, params, expected):
    """队列与建筑操作保留当前操作参数，丢弃可选空占位。"""
    result = _build(state, "manage_city_queue_and_buildings", params, actor_ref="1:3")
    assert result.arguments == {"city_id": 3, **expected}
    assert result.expected_model is ManageCityQueueBuildingResultDTO and result.require_applied_true


@pytest.mark.parametrize(
    "params, fields",
    [
        ({"operation": "POP_QUEUE_ITEM"}, {}),
        ({"operation": "SWAP_QUEUE_ITEM", "queue_index": -1}, {}),
        ({"operation": "POP_QUEUE_ITEM", "queue_index": 0, "building": 1}, {}),
        ({"operation": "SELL_BUILDING"}, {}),
        ({"operation": "SELL_BUILDING", "building": 0, "queue_index": 0}, {}),
        ({"operation": "SELL_BUILDING", "building": 0}, {"target_ref": "C1"}),
    ],
)
def test_layer2_write_params_core_queue_rejects(state, params, fields):
    """缺少专用参数、混入另一分支参数或无落点顶层字段均前拒。"""
    with pytest.raises(CommandPrecheckError):
        _build(state, "manage_city_queue_and_buildings", params, actor_ref=3, **fields)


class _BuildingInt(int):
    """模拟能够通过 isinstance 检查的非原生建筑 ID。"""


class _BuildingStr(str):
    """模拟能够通过 isinstance 检查的非原生建筑类型。"""


@pytest.mark.parametrize(
    "tool, operation",
    [
        ("manage_city_citizens", "ADD_SPECIALIST"),
        ("manage_city_citizens", "REMOVE_SPECIALIST"),
        ("manage_city_queue_and_buildings", "SELL_BUILDING"),
    ],
)
@pytest.mark.parametrize(
    "building", [-1, True, False, "", " \t", _BuildingInt(1), _BuildingStr("BUILDING_GRANARY")],
    ids=["negative", "true", "false", "empty", "blank", "int-subclass", "str-subclass"],
)
def test_layer2_write_params_core_building_rejects(state, tool, operation, building):
    """直接核对构建层的建筑校验，避免 JSON 预检掩盖类型子类的回归。"""
    params = {"operation": operation, "building": building}
    command = _command(tool, params, actor_ref=3)
    with pytest.raises(CommandPrecheckError, match="building") as error:
        CORE_WRITE_ROUTES[tool].builder(state, command, params)
    assert error.value.error_code == "INVALID_PARAMS"


@pytest.mark.parametrize("mission", ["SWAP_UNITS", "REBASE", "AIR_SWEEP", "NUKE", "PARADROP", "AIRLIFT", "EMBARK"])
def test_layer2_write_params_core_directed_mission(state, mission):
    """每项定向任务均要求完整目标，并能从可见实体获取坐标。"""
    params = {"mission_category": mission}
    with pytest.raises(CommandPrecheckError):
        _build(state, "execute_unit_mission", params, actor_ref=7)
    result = _build(state, "execute_unit_mission", params, actor_ref=7, target_ref="2:90")
    assert result.arguments == {
        "unit_id": 7, "mission_category": mission, "target_x": 12, "target_y": 16, "allow_declare_war": False,
    }
    assert result.upgrade_unit_short_code is None


@pytest.mark.parametrize("build_type", [None, "", " ", 7, True])
def test_layer2_write_params_core_build_requires_blueprint(state, build_type):
    """改良任务必填非空字符串类型的建造标识。"""
    params = {"mission_category": "BUILD_IMPROVEMENT", "build_type": build_type}
    with pytest.raises(CommandPrecheckError):
        _build(state, "execute_unit_mission", params, actor_ref=7)


def test_layer2_write_params_core_build_without_coords(state):
    """改良任务接受建造标识，并从原生 JSON 中省略可选空字段。"""
    result = _build(state, "execute_unit_mission", {
        "mission_category": "BUILD_IMPROVEMENT", "build_type": " BUILD_FARM ",
        "target_x": None, "target_y": None, "settle_delay_sec": None,
    }, actor_ref="U1")
    assert result.arguments == {
        "unit_id": 7, "mission_category": "BUILD_IMPROVEMENT", "build_type": "BUILD_FARM", "allow_declare_war": False,
    }


@pytest.mark.parametrize("delay", [-1, 0.0, True, "0.5", float("nan"), float("inf"), float("-inf"), 10**400])
def test_layer2_write_params_core_mission_delay_rejects(state, delay):
    """结算等待时间必须可表示为有限正数，巨型整数的转换失败也应前拒。"""
    with pytest.raises(CommandPrecheckError):
        _build(state, "execute_unit_mission", {"mission_category": "UPGRADE", "settle_delay_sec": delay}, actor_ref="u1")


def test_layer2_write_params_core_capture_and_progression_without_cache(state, monkeypatch):
    """占城自动定位、科研和政策无需视野，显式城市必须重新取得有效缓存。"""
    state.invalidate()
    capture = {"decision": "ANNEX"}
    for params, fields in [({**capture, "city_id": 3}, {}), (capture, {"actor_ref": "c1"})]:
        with pytest.raises(CommandPrecheckError, match="视野"):
            _build(state, "resolve_city_capture", params, **fields)

    def fail_cache(_state):
        """探测本应跳过的缓存读取。"""
        pytest.fail("无实体路径读取了缓存")

    monkeypatch.setattr(type(state), "require_cache", fail_cache)
    assert _build(state, "resolve_city_capture", capture).arguments == capture
    assert _build(state, "resolve_city_capture", {**capture, "city_id": None}).arguments == capture
    assert _build(state, "set_research_tech", {"tech": 0}).arguments == {"tech": 0}
    branch = {"target": "POLICY_BRANCH_TRADITION", "target_category": "BRANCH"}
    assert _build(state, "adopt_policy", branch).arguments == branch


@pytest.mark.parametrize(
    "tool, params, fields",
    [
        ("promote_unit", {"unit_id": "c1", "promotion": "PROMOTION_SHOCK_1"}, {}),
        ("promote_unit", {"unit_id": "2:90", "promotion": 2}, {}),
        ("promote_unit", {"unit_id": "2:80", "promotion": 2}, {}),
        ("promote_unit", {"unit_id": True, "promotion": 2}, {}),
        ("promote_unit", {"promotion": 2}, {"actor_ref": False}),
        ("promote_unit", {"unit_id": 10, "promotion": 2}, {"actor_ref": "u1"}),
        ("promote_unit", {"unit_id": 7, "promotion": 2}, {"target_ref": "2:90"}),
        ("manage_city_status", {"city_id": "2:81", "action": "STOP_RAZE"}, {}),
        ("manage_city_status", {"city_id": "u1", "action": "STOP_RAZE"}, {}),
        ("manage_city_status", {"city_id": 6, "action": "STOP_RAZE"}, {"actor_ref": "1:3"}),
        ("set_city_production", {"city_id": 3, "order_category": "UNIT", "item": True}, {}),
        ("set_city_production", {"city_id": 3, "order_category": "unit", "item": 1}, {}),
        ("set_city_production", {"city_id": 3, "order_category": "UNIT", "item": 1, "clear_queue": None}, {}),
        ("execute_unit_step", {"unit_id": 7, "action_type": "MOVE_STEP", "target_x": True, "target_y": 16}, {}),
        ("execute_unit_step", {"unit_id": 7, "action_type": "MOVE_STEP"}, {"target_x": 12, "target_y": False}),
        ("execute_unit_step", {"unit_id": 7, "action_type": "MOVE_STEP", "target_y": 16}, {"target_x": 12}),
        ("execute_unit_step", {"unit_id": 7, "action_type": "MOVE_STEP"}, {"target_ref": "2:91"}),
        ("execute_unit_step", {"unit_id": 7, "action_type": "MOVE_STEP"}, {"target_ref": "2:92"}),
        ("execute_unit_step", {"unit_id": 7, "action_type": "MOVE_STEP"}, {"target_ref": "2:93"}),
        ("execute_unit_step", {"unit_id": 7, "action_type": "MOVE_STEP"}, {"target_ref": "2:90", "target_x": 11, "target_y": 16}),
        ("set_research_tech", {"tech": "TECH_PHILOSOPHY"}, {"actor_ref": "u1"}),
        ("set_research_tech", {"tech": "TECH_PHILOSOPHY"}, {"target_x": 0, "target_y": 0}),
        ("adopt_policy", {"target": 1}, {"target_ref": "c1"}),
        ("adopt_policy", {"target": " "}, {}),
    ],
)
def test_layer2_write_params_core_invalid_fields(state, tool, params, fields):
    """实体归属、类型、可见性、多来源冲突和无落点字段都应本地前拒。"""
    with pytest.raises(CommandPrecheckError) as error:
        _build(state, tool, params, **fields)
    assert error.value.error_code == "INVALID_PARAMS"


def test_layer2_write_params_core_shared_renaming_and_kind(state):
    """后续域可以指定城市引用槽、坐标槽名与实体类别。"""
    command = _command("manage_city_citizens", {}, target_ref="1:3(?)", target_x=5, target_y=6)
    city = resolve_merged_our_city(state, command, {"home_city": 3}, ref_slot="target", param_key="home_city")
    assert city is not None and city[1] == 3
    for x_key, y_key in [("plot_x", "plot_y"), ("city_x", "city_y")]:
        assert resolve_merged_coords(
            state, command, {x_key: 5, y_key: 6}, x_key=x_key, y_key=y_key,
            allow_target_ref_coord=True, target_ref_kind="CITY", target_ref_required_kind=Kind.OUR_CITY,
        ) == (5, 6)
    with pytest.raises(CommandPrecheckError):
        resolve_merged_coords(state, command, {}, allow_target_ref_coord=True, target_ref_required_kind=Kind.ENEMY_CITY)


def test_layer2_write_params_core_unknown_key_redacted(state):
    """未知字段的原始键和值均不应进入拒绝诊断。"""
    with pytest.raises(CommandPrecheckError) as error:
        _build(state, "set_research_tech", {"tech": 0, "private-key": "private-value"})
    assert error.value.message == str(error.value)
    assert "private-" not in error.value.message


@pytest.mark.parametrize(
    "params",
    [
        {"confirm_token": "private-value"},
        {"payload": [{"ConfirmToken": "private-value"}]},
        {"payload": {" CONFIRM_TOKEN ": "private-value"}},
    ],
)
def test_layer2_write_params_core_rejects_embedded_confirmation(params):
    """外带令牌优先在原始参数层前拒，禁止在错误中回显。"""
    with pytest.raises(CommandPrecheckError) as error:
        precheck_raw_command_params(_command("set_research_tech", params))
    assert error.value.error_code == "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN"
    assert "private-value" not in error.value.message


def test_layer2_write_params_core_pure_json_boundary(state):
    """拒绝恶意对象、容器子类和循环，浅拷贝仅隔离根字典变动。"""
    class HostileInt(int):
        """覆盖转换与比较，确保验证路径不会误调用。"""

        def __int__(self):
            pytest.fail("调用了外部整数转换")

        def __lt__(self, _other):
            pytest.fail("调用了外部整数比较")

    class HostileDict(dict):
        """覆盖迭代方法，确保顶层先做精确类型检查。"""

        def items(self):
            pytest.fail("调用了外部字典迭代")

    cycle = []
    cycle.append(cycle)
    for params in (HostileDict(), {"tech": HostileInt(1)}, {"payload": cycle}, {1: "value"}, {"value": (1,)}):
        with pytest.raises(CommandPrecheckError, match="JSON|原生字典"):
            precheck_raw_command_params(_command("set_research_tech", params))
    with pytest.raises(CommandPrecheckError):
        _build(state, "promote_unit", {"promotion": 1}, actor_ref=HostileInt(7))
    with pytest.raises(CommandPrecheckError):
        require_positive_int(HostileInt(1), "数量")
    assert require_positive_int(1, "数量") == 1
    base = {"list": [1]}
    copied = precheck_raw_command_params(_command("set_research_tech", base))
    assert copied == base and copied is not base and copied["list"] is base["list"]

"""验证 E6-2 的目录参数契约、当前可见实体约束和零 MCP 下行。"""

from copy import deepcopy
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from civ5_agent_console.orchestrator.game_adapter.config import GameAdapterTransportConfig, StdioTransportConfig
from civ5_agent_console.orchestrator.game_adapter.hex_geometry import MapGeometry
from civ5_agent_console.orchestrator.game_adapter.layer2_read_catalog import get_native_definition, native_definitions
from civ5_agent_console.orchestrator.game_adapter.layer2_read_params import (
    ReadParamValidationError,
    prepare_native_arguments,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState, TurnIdentity, TurnPerceptionCache
from civ5_agent_console.orchestrator.game_adapter.short_codes import EntityKey, EntityObservation, parse_entity_raw_id
from civ5_agent_console.schemas.game_state import EmpireIntelDTO, TurnOverviewDTO
from civ5_agent_console.schemas.orchestrator import ShortCodeEntityKindEnum as Kind
from civ5_agent_console.schemas.world_map import GameMetadataDTO

_PLAYER = 3
_UNIT = 11
_CITY = 21
_WINDOW_DEFAULTS = dict.fromkeys(("x1", "y1", "x2", "y2"))


def _observation(kind, owner, raw_id, *, visibility="VISIBLE"):
    """构造真实观察记录，让短码解析和可见性判断都使用生产逻辑。"""
    return EntityObservation(
        EntityKey(kind, owner, raw_id), x=1, y=2, visibility=visibility,
        unit_type="UNIT_WARRIOR" if kind in (Kind.OUR_UNIT, Kind.ENEMY_UNIT) else None,
        population=4 if kind is Kind.OUR_CITY else None,
        population_measured=kind is Kind.OUR_CITY,
    )


@pytest.fixture
def adapter_state(monkeypatch):
    """本地发布一份固定回合缓存，将会话和适配器下行设为失败哨兵。"""
    assets = SimpleNamespace(
        put_png=AsyncMock(), get_asset_meta=AsyncMock(), list_turn_assets=AsyncMock(),
        resolve_local_path=Mock(),
    )
    config = GameAdapterTransportConfig(stdio=StdioTransportConfig(command="unused"))
    state = AdapterState(config=config, asset_store=assets)
    state_call = AsyncMock(side_effect=AssertionError("参数校验不应下行"))
    session_call = AsyncMock(side_effect=AssertionError("参数校验不应下行"))
    monkeypatch.setattr(state, "call_tool", state_call)
    monkeypatch.setattr(state._session, "call_tool", session_call)
    observations = (
        _observation(Kind.OUR_UNIT, _PLAYER, _UNIT),
        _observation(Kind.OUR_CITY, _PLAYER, _CITY),
        _observation(Kind.ENEMY_UNIT, 4, 12),
        _observation(Kind.ENEMY_CITY, 4, 22),
        _observation(Kind.OUR_UNIT, _PLAYER, 13),
        _observation(Kind.ENEMY_UNIT, 4, 13),
        _observation(Kind.OUR_CITY, _PLAYER, 24),
        _observation(Kind.ENEMY_CITY, 4, 24),
        _observation(Kind.OUR_UNIT, _PLAYER, 14, visibility="REVEALED_FOG"),
        _observation(Kind.OUR_CITY, _PLAYER, 23, visibility="REVEALED_FOG"),
        _observation(Kind.OUR_UNIT, 4, 15),
        _observation(Kind.CITY_STATE, 5, 5),
    )
    state.resolver.update("game", 7, observations)
    state.perception._cache = TurnPerceptionCache(
        game_id="game", turn_number=7, turn_seq=9, geometry=MapGeometry(width=80, height=40),
        tiles={}, observations=observations, short_codes=tuple(state.resolver.list_active_entries()),
        overview=TurnOverviewDTO(turn_number=7, active_player_id=_PLAYER, player_civ="TEST"),
        intel=EmpireIntelDTO(),
        metadata=GameMetadataDTO(game_speed="TEST", handicap="TEST", current_era="TEST", current_turn=7),
        city_states=None, notifications=None,
    )
    state._turn = TurnIdentity(state._branch, "game", 7, 9)
    state._visible = True
    yield state
    state_call.assert_not_called()
    session_call.assert_not_called()


def _prepare(state, name, arguments):
    """按工具名取得目录定义，再调用与 E6-3 共用的公开入口。"""
    definition = get_native_definition(name)
    assert definition is not None
    return prepare_native_arguments(state, definition, arguments)


def _reject(state, name, arguments, code):
    """验证拒绝可供上层结构化处理，同时保留独立的修正建议。"""
    with pytest.raises(ReadParamValidationError) as caught:
        _prepare(state, name, arguments)
    err = caught.value
    assert isinstance(err, ValueError)
    assert err.error_code == code
    assert err.message and err.remediation
    assert str(err) == err.message
    return err


# 固定公开契约的输出，避免测试从同一目录计算预期值而掩盖默认值回归。
_VALID_CALLS = {
    "get_turn_overview": (None, {}),
    "get_unit_context_and_candidates": ({"unit_id": _UNIT}, {"unit_id": _UNIT, "radius": 3}),
    "get_bridge_status": ({}, {"include_end_turn_status": True}),
    "wait_for_next_turn": (None, {"timeout_sec": 1.0, "after_turn_seq": None, "interrupt_on_diplo_prompt": True}),
    "get_empire_intel": ({}, {"scope": "ALL", "include_details": False}),
    "get_city_detail": ({"city_id": _CITY}, {"city_id": _CITY, "include_purchasable": True}),
    "get_progression_options": ({}, {"scope": "ALL", "unit_id": None}),
    "get_city_production_options": ({"city_id": _CITY}, {"city_id": _CITY, "include_unavailable": True}),
    "get_city_citizens": ({"city_id": _CITY}, {"city_id": _CITY}),
    "get_pending_city_capture": (None, {}),
    "get_diplomacy_overview": ({}, {"include_tradeable": True, "include_current_deals": True}),
    "get_pending_diplo_prompt": (None, {}),
    "get_city_states_overview": (None, {}),
    "get_religion_overview": (None, {}),
    "get_ideology_and_special_choices": (None, {}),
    "get_trade_routes_overview": ({}, {"unit_id": None}),
    "get_espionage_overview": (None, {}),
    "get_world_congress_overview": (None, {}),
    "get_culture_and_tourism_overview": (None, {}),
    "get_victory_and_demographics": (None, {}),
    "get_game_metadata": (None, {}),
    "get_explored_map": ({}, {"page": 1, "page_size": 200, **_WINDOW_DEFAULTS, "only_visible": False}),
    "get_notifications": (None, {}),
    "get_tech_tree": (None, {}),
    "preview_unit_path": (
        {"unit_id": _UNIT, "targets": [{"target_x": 1, "target_y": 2}]},
        {"unit_id": _UNIT, "targets": [{"target_x": 1, "target_y": 2, "label": None}],
         "ignore_friendly_blocking": True},
    ),
}


def test_covers_entire_catalog():
    """确保正例逐一覆盖目录中的 25 项工具。"""
    assert tuple(_VALID_CALLS) == tuple(definition.name for definition in native_definitions())
    assert len(_VALID_CALLS) == 25


@pytest.mark.parametrize("name", _VALID_CALLS)
def test_valid_defaults_and_closed_object(adapter_state, name):
    """验证合法参数、默认值、输入不变及每项工具拒绝未知字段。"""
    arguments, expected = deepcopy(_VALID_CALLS[name])
    snapshot = deepcopy(arguments)
    prepared = _prepare(adapter_state, name, arguments)
    assert prepared == expected and prepared is not arguments
    assert arguments == snapshot
    if name == "wait_for_next_turn":
        assert type(prepared["timeout_sec"]) is float
        assert prepared["interrupt_on_diplo_prompt"] is True
    _reject(adapter_state, name, {**(arguments or {}), "unexpected": 1}, "UNKNOWN_PARAMETER")


@pytest.mark.parametrize(
    "name, field, required",
    [(d.name, rule.name, rule.required) for d in native_definitions() for rule in d.params],
)
def test_required_fields_and_wrong_types(adapter_state, name, field, required):
    """逐项验证声明字段的错型拒绝及所有必填字段的缺参拒绝。"""
    arguments = dict(_VALID_CALLS[name][0] or {})
    _reject(adapter_state, name, {**arguments, field: {}}, "INVALID_PARAMETER_TYPE")
    if required:
        arguments.pop(field)
        _reject(adapter_state, name, arguments, "MISSING_PARAMETER")


@pytest.mark.parametrize(
    "name, field, family, raw_id",
    [
        ("get_unit_context_and_candidates", "unit_id", "UNIT", _UNIT),
        ("get_city_detail", "city_id", "CITY", _CITY),
        ("get_progression_options", "unit_id", "UNIT", _UNIT),
        ("get_city_production_options", "city_id", "CITY", _CITY),
        ("get_city_citizens", "city_id", "CITY", _CITY),
        ("get_trade_routes_overview", "unit_id", "UNIT", _UNIT),
        ("preview_unit_path", "unit_id", "UNIT", _UNIT),
    ],
)
def test_all_seven_entity_slots_resolve_supported_forms(adapter_state, name, field, family, raw_id):
    """同一实体的原生编号、大小写短码、新旧语义串都应得到相同编号。"""
    entry = adapter_state.resolve_entity(raw_id, family)
    assert entry is not None
    legacy = f"{_PLAYER}:{raw_id}"
    assert legacy != entry.entity_id
    base = _VALID_CALLS[name][0]
    for ref in (raw_id, entry.short_code.upper(), entry.short_code.lower(), entry.entity_id, legacy):
        output = _prepare(adapter_state, name, {**base, field: ref})
        assert type(output[field]) is int
        assert output[field] == parse_entity_raw_id(entry) == raw_id


@pytest.mark.parametrize(
    "field, ref, code",
    [
        ("unit_id", "C1", "INVALID_ENTITY_REFERENCE"),
        ("city_id", "U1", "INVALID_ENTITY_REFERENCE"),
        ("unit_id", "E1", "INVALID_ENTITY_REFERENCE"),
        ("city_id", "X1", "INVALID_ENTITY_REFERENCE"),
        ("city_id", "S1", "INVALID_ENTITY_REFERENCE"),
        ("unit_id", 13, "INVALID_ENTITY_REFERENCE"),
        ("city_id", 24, "INVALID_ENTITY_REFERENCE"),
        ("unit_id", 14, "INVALID_ENTITY_REFERENCE"),
        ("city_id", 23, "INVALID_ENTITY_REFERENCE"),
        ("unit_id", 15, "INVALID_ENTITY_REFERENCE"),
        ("unit_id", "", "INVALID_ENTITY_REFERENCE"),
        ("unit_id", " \t", "INVALID_ENTITY_REFERENCE"),
        ("unit_id", "3:11:INVALID_SUFFIX", "INVALID_ENTITY_REFERENCE"),
        ("unit_id", True, "INVALID_PARAMETER_TYPE"),
        ("city_id", 21.0, "INVALID_PARAMETER_TYPE"),
        ("unit_id", -1, "INVALID_ENTITY_REFERENCE"),
        ("city_id", 2**80, "INVALID_ENTITY_REFERENCE"),
        ("unit_id", 999, "INVALID_ENTITY_REFERENCE"),
    ],
)
def test_rejects_invalid_entities(adapter_state, field, ref, code):
    """拒绝错类、敌方、跨归属同号、迷雾、未知编号及无效引用。"""
    name = "get_city_citizens" if field == "city_id" else "get_trade_routes_overview"
    _reject(adapter_state, name, {field: ref}, code)


def test_cache_is_required_only_for_non_null_entities(adapter_state):
    """失效和未同步缓存都应引导同步，可空槽省略或置空时无需缓存。"""
    adapter_state.invalidate()
    for after_advance in (False, True):
        if after_advance:
            adapter_state.invalidate(turn_advanced=True)
        err = _reject(adapter_state, "get_city_citizens", {"city_id": "C1"}, "READ_CACHE_REQUIRED")
        assert "同步回合上下文" in err.remediation
        _reject(adapter_state, "get_trade_routes_overview", {"unit_id": _UNIT}, "READ_CACHE_REQUIRED")
        assert _prepare(adapter_state, "get_trade_routes_overview", None) == {"unit_id": None}
        assert _prepare(adapter_state, "get_progression_options", {"unit_id": None})["unit_id"] is None


@pytest.mark.parametrize(
    "payload",
    [False, [], {1: None}, {"extra": {2: 3}}, {"extra": (1, 2)}, {"extra": object()}],
)
def test_rejects_non_json_payloads(adapter_state, payload):
    """即使非纯 JSON 出现在未知字段内，也先执行全树校验。"""
    _reject(adapter_state, "get_turn_overview", payload, "INVALID_PAYLOAD")


def test_mapping_input_returns_fresh_native_objects(adapter_state):
    """接收只读 Mapping，并重建目标列表与对象，避免输出污染调用方。"""
    target = {"target_x": 2, "target_y": 3, "label": "石油"}
    arguments = {"unit_id": "u1", "targets": [target]}
    before = deepcopy(arguments)
    prepared = _prepare(adapter_state, "preview_unit_path", MappingProxyType(arguments))
    assert prepared["unit_id"] == _UNIT and prepared["targets"] == [target]
    prepared["targets"][0]["label"] = "changed"
    prepared["targets"].append({})
    assert arguments == before


@pytest.mark.parametrize(
    "name, payload",
    [
        ("get_turn_overview", {"confirm_token": "secret-value"}),
        ("preview_unit_path", {"unit_id": _UNIT, "targets": [
            {"target_x": 1, "target_y": 2, " ConfirmToken ": "secret-value"},
        ]}),
        ("get_turn_overview", {"extra": [{"more": {"confirm_token": "secret-value"}}]}),
    ],
)
def test_confirm_token_rejected_without_echo(adapter_state, name, payload):
    """禁止嵌套或变体令牌字段，且结构化错误内容不暴露令牌值。"""
    err = _reject(adapter_state, name, payload, "FORBIDDEN_CONFIRM_TOKEN")
    assert "secret-value" not in err.message + err.remediation


@pytest.mark.parametrize(
    "field, value, code",
    [
        ("timeout_sec", float("nan"), "INVALID_PAYLOAD"),
        ("timeout_sec", float("inf"), "INVALID_PAYLOAD"),
        ("timeout_sec", -float("inf"), "INVALID_PAYLOAD"),
        ("timeout_sec", True, "INVALID_PARAMETER_TYPE"),
        ("timeout_sec", "1", "INVALID_PARAMETER_TYPE"),
        ("timeout_sec", 0, "OUT_OF_RANGE"),
        ("timeout_sec", -0.1, "OUT_OF_RANGE"),
        ("timeout_sec", 5.001, "OUT_OF_RANGE"),
        ("after_turn_seq", False, "INVALID_PARAMETER_TYPE"),
        ("after_turn_seq", 1.0, "INVALID_PARAMETER_TYPE"),
        ("after_turn_seq", -1, "OUT_OF_RANGE"),
        ("interrupt_on_diplo_prompt", 1, "INVALID_PARAMETER_TYPE"),
        ("interrupt_on_diplo_prompt", False, "INVALID_PARAMETER_VALUE"),
    ],
)
def test_wait_rejects_invalid_values(adapter_state, field, value, code):
    """校验等待时长上下限、严格回合序号以及必须开启外交中断。"""
    _reject(adapter_state, "wait_for_next_turn", {field: value}, code)


@pytest.mark.parametrize("timeout", [0.125, 5, 5.0])
def test_wait_accepts_bounded_json_number(adapter_state, timeout):
    """有限正整数和浮点数均可作为等待秒数，回合序号允许为零。"""
    result = _prepare(adapter_state, "wait_for_next_turn", {"timeout_sec": timeout, "after_turn_seq": 0})
    assert result == {"timeout_sec": timeout, "after_turn_seq": 0, "interrupt_on_diplo_prompt": True}


@pytest.mark.parametrize(
    "payload, code",
    [
        ({"x1": 79}, "INCOMPLETE_PARAMETER_GROUP"),
        ({"x1": 79, "y1": 2, "x2": 1, "y2": None}, "INCOMPLETE_PARAMETER_GROUP"),
        ({"x1": True}, "INVALID_PARAMETER_TYPE"),
        ({"y1": 1.0}, "INVALID_PARAMETER_TYPE"),
        ({"page": 0}, "OUT_OF_RANGE"),
        ({"page_size": 0}, "OUT_OF_RANGE"),
        ({"page_size": 401}, "OUT_OF_RANGE"),
        ({"only_visible": "true"}, "INVALID_PARAMETER_TYPE"),
    ],
)
def test_map_rejects_bad_page_and_window(adapter_state, payload, code):
    """拒绝无效分页、错型参数和部分坐标组合。"""
    _reject(adapter_state, "get_explored_map", payload, code)


def test_map_accepts_wrapped_window_and_null_coordinates(adapter_state):
    """验证页长边界及地图窗口可以跨越横向和纵向边界。"""
    window = {"x1": 79, "y1": 39, "x2": 1, "y2": 0}
    assert _prepare(adapter_state, "get_explored_map", {**window, "page_size": 400}) == {
        **window, "page": 1, "page_size": 400, "only_visible": False,
    }
    assert _prepare(adapter_state, "get_explored_map", {**_WINDOW_DEFAULTS, "page_size": 1}) == {
        **_WINDOW_DEFAULTS, "page": 1, "page_size": 1, "only_visible": False,
    }


def test_progression_requires_unit_only_for_promotions(adapter_state):
    """晋升查询必须指定己方单位，枚举严格按目录的大小写匹配。"""
    for params in ({"scope": "UNIT_PROMOTIONS"}, {"scope": "UNIT_PROMOTIONS", "unit_id": None}):
        _reject(adapter_state, "get_progression_options", params, "MISSING_PARAMETER")
    _reject(adapter_state, "get_progression_options", {"scope": "unit_promotions"}, "INVALID_PARAMETER_VALUE")
    _reject(adapter_state, "get_empire_intel", {"scope": "all"}, "INVALID_PARAMETER_VALUE")
    assert _prepare(adapter_state, "get_progression_options", {"scope": "UNIT_PROMOTIONS", "unit_id": "u1"}) == {
        "scope": "UNIT_PROMOTIONS", "unit_id": _UNIT,
    }


@pytest.mark.parametrize("count", [0, 1, 16, 17])
def test_path_target_count_order_duplicates_and_labels(adapter_state, count):
    """覆盖目标数量边界，并验证重复目标及原始顺序和标签都被保留。"""
    a = {"target_x": 3, "target_y": 2, "label": "河对岸"}
    b = {"target_x": -1, "target_y": 0, "label": ""}
    c = {"target_x": 1, "target_y": 4, "label": None}
    targets = ([a, b, a, c] * 5)[:count]
    params = {"unit_id": _UNIT, "targets": targets, "ignore_friendly_blocking": False}
    if count in (0, 17):
        _reject(adapter_state, "preview_unit_path", params, "OUT_OF_RANGE")
    else:
        result = _prepare(adapter_state, "preview_unit_path", params)
        assert result == params
        assert result["targets"] is not targets
        assert all(a is not b for a, b in zip(result["targets"], targets))


@pytest.mark.parametrize(
    "target, code",
    [
        ([1, 2], "INVALID_PARAMETER_TYPE"),
        ({"target_x": 1}, "MISSING_PARAMETER"),
        ({"target_y": 2}, "MISSING_PARAMETER"),
        ({"target_x": 1, "target_y": 2, "extra": 1}, "UNKNOWN_PARAMETER"),
        ({"target_x": True, "target_y": 2}, "INVALID_PARAMETER_TYPE"),
        ({"target_x": 1, "target_y": False}, "INVALID_PARAMETER_TYPE"),
        ({"target_x": 1, "target_y": 2.0}, "INVALID_PARAMETER_TYPE"),
        ({"target_x": 1, "target_y": 2, "label": 1}, "INVALID_PARAMETER_TYPE"),
        ({"target_x": 1, "target_y": 2, "label": float("nan")}, "INVALID_PAYLOAD"),
    ],
)
def test_path_targets_are_closed_strict_objects(adapter_state, target, code):
    """逐项验证目标结构、坐标和可空字符串标签。"""
    _reject(adapter_state, "preview_unit_path", {"unit_id": _UNIT, "targets": [target]}, code)


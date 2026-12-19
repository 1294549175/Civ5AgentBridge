"""验证 E7-2 外交询价规格、参数净化、实体解析与零下行前拒。"""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from types import MappingProxyType

import pytest
from jsonschema.validators import validator_for

from civ5_agent_console.orchestrator.game_adapter import layer2_deal_eval_params
from civ5_agent_console.orchestrator.game_adapter.layer2_deal_eval_params import (
    build_deal_evaluation_tool_spec,
    prepare_deal_evaluation_arguments,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_read_results import ReadToolRejected
from civ5_agent_console.orchestrator.game_adapter.short_codes import EntityKey, EntityObservation
from civ5_agent_console.schemas.orchestrator import ShortCodeEntityKindEnum as Kind

from .test_layer2_shared import rig


@pytest.fixture
async def deal_state(rig, monkeypatch):
    """同步真实离线状态并注册可见玩家、城市和单位，供询价参数前检使用。"""
    state, session, _ = rig
    turn = await state.synchronize()
    observations = (
        EntityObservation(EntityKey(Kind.OUR_UNIT, 1, 7), 3, 2, unit_type="WARRIOR"),
        EntityObservation(EntityKey(Kind.OUR_CITY, 1, 30), 5, 6, visibility="VISIBLE"),
        EntityObservation(EntityKey(Kind.ENEMY_CITY, 2, 50), 12, 16, visibility="VISIBLE"),
        EntityObservation(EntityKey(Kind.CITY_STATE, 22, 22), 18, 19),
    )
    state.resolver.update(turn.game_id, turn.turn_number, observations)
    cache = replace(state.require_cache(), observations=observations)
    monkeypatch.setattr(state.perception, "_cache", cache)
    session.calls.clear()
    return state, session


def _arguments(target=2):
    """提供一份包含玩家给价和对方城市的标准询价输入。"""
    return {
        "target_player_id": target,
        "deal_spec": {
            "from_us": [{"type": "GOLD", "amount": 15}],
            "from_them": [{"type": "CITY", "city_id": "2:50"}],
        },
    }


def _contains_confirm_token(value):
    """检查任意嵌套原生字典和序列中是否残留令牌键。"""
    if type(value) is dict:
        return any(
            key.casefold().replace("_", "") == "confirmtoken" or _contains_confirm_token(item)
            for key, item in value.items()
        )
    if type(value) is list or type(value) is tuple:
        return any(_contains_confirm_token(item) for item in value)
    return False


def test_layer2_e7_deal_params_closed_schema_and_isolated_specs():
    """核验询价规格参数封闭、默认值正确且调用方无法污染后续副本。"""
    first = build_deal_evaluation_tool_spec()
    second = build_deal_evaluation_tool_spec()
    schema = second.parameters_json_schema
    assert first.name == "evaluate_diplomatic_deal"
    assert schema["type"] == "object" and schema["additionalProperties"] is False
    assert set(schema["properties"]) == {
        "target_player_id", "deal_spec", "evaluate_mode", "is_peace_negotiation", "close_after",
    }
    assert "evaluate_only" not in schema["properties"]
    assert "confirm_token" not in schema["properties"]
    assert schema["required"] == ["target_player_id", "deal_spec"]
    assert schema["properties"]["evaluate_mode"]["default"] is None
    assert schema["properties"]["is_peace_negotiation"]["default"] is False
    assert schema["properties"]["close_after"]["default"] is True
    validator_class = validator_for(schema)
    validator_class.check_schema(schema)
    validator = validator_class(schema)
    assert validator.is_valid(_arguments())
    assert not validator.is_valid({**_arguments(), "evaluate_only": False})
    assert not validator.is_valid({**_arguments(), "extra": 1})

    first.parameters_json_schema["properties"]["deal_spec"]["properties"].clear()
    assert build_deal_evaluation_tool_spec() == second


@pytest.mark.parametrize("key, value", [("extra", 1), ("confirm_token", "secret"), ("evaluate_only", False)])
@pytest.mark.parametrize("path", [("deal_spec",), ("deal_spec", "from_us", 0), ("deal_spec", "from_them", 0)])
def test_layer2_e7_deal_params_rejects_unknown_nested_schema_keys(path, key, value):
    """核验报价单和双方交易条目都拒绝未知键和调用方控制字段。"""
    schema = build_deal_evaluation_tool_spec().parameters_json_schema
    validator = validator_for(schema)(schema)
    arguments = _arguments()
    nested = arguments
    for component in path:
        nested = nested[component]
    nested[key] = value

    error, = validator.iter_errors(arguments)
    assert tuple(error.path) == path
    assert error.validator == "additionalProperties"


def test_layer2_e7_deal_params_schema_keeps_e4_item_aliases():
    """封闭 Schema 时保留 E4 支持的交易条目别名与各字段类型。"""
    schema = build_deal_evaluation_tool_spec().parameters_json_schema
    assert set(schema["properties"]["deal_spec"]["properties"]) == {"from_us", "from_them"}
    item = schema["$defs"]["DealItemSpecDTO"]
    assert set(item["properties"]) == {
        "type", "item_type", "amount", "gold", "gpt", "gold_per_turn", "duration",
        "resource", "resource_type", "resource_id", "x", "city_x", "y", "city_y",
        "city_id", "third_party_player_id", "third_party_team",
    }
    validator = validator_for(schema)(schema)
    arguments = _arguments()
    arguments["deal_spec"]["from_us"] = [{"item_type": "GOLD", "gold": 15}]
    assert validator.is_valid(arguments)
    arguments["deal_spec"]["from_us"][0]["gold"] = "15"
    assert not validator.is_valid(arguments)
    arguments["deal_spec"]["from_us"] = [{"gold": 15}]
    assert not validator.is_valid(arguments)


class _CopyingSequence(Sequence):
    """模拟通过深拷贝把自定义序列转换为合法交易列表的输入。"""

    def __getitem__(self, index):
        """禁止净化过程读取自定义序列。"""
        raise AssertionError("不得读取自定义序列")

    def __len__(self):
        """禁止净化过程查询自定义序列的长度。"""
        raise AssertionError("不得读取自定义序列")

    def __deepcopy__(self, memo):
        """模拟深拷贝钩子在类型验证之前提供另一份交易列表。"""
        return [{"type": "GOLD", "amount": 1}]


class _TokenMapping(Mapping):
    """模拟读取映射时在异常中夹带令牌的自定义容器。"""

    def __getitem__(self, key):
        """模拟读取映射字段时抛出含令牌的异常。"""
        raise ValueError("confirm_token=secret-mapping-token")

    def __iter__(self):
        """模拟遍历映射键时抛出含令牌的断言异常。"""
        raise AssertionError("confirm_token=secret-mapping-token")

    def __len__(self):
        """模拟读取映射长度时抛出含令牌的异常。"""
        raise ValueError("confirm_token=secret-mapping-token")


async def test_layer2_e7_deal_params_rejects_custom_sequence(deal_state):
    """类型验证会拦截可通过深拷贝变成交易列表的自定义序列。"""
    state, session = deal_state
    arguments = _arguments()
    arguments["deal_spec"]["from_us"] = _CopyingSequence()

    with pytest.raises(ReadToolRejected, match="^外交询价参数无效或实体引用无法解析。$") as error:
        prepare_deal_evaluation_arguments(state, arguments)
    assert error.value.error_code == "INVALID_DEAL_EVALUATION_ARGUMENTS"
    assert session.calls == []


@pytest.mark.parametrize("arguments", [
    _TokenMapping(),
    MappingProxyType(_TokenMapping()),
    {**_arguments(), "deal_spec": _TokenMapping()},
    {**_arguments(), "confirm_token": _TokenMapping()},
], ids=["top-level", "proxy", "nested", "stripped-field"])
async def test_layer2_e7_deal_params_redacts_custom_mapping_rejection(deal_state, arguments):
    """自定义映射及其代理统一拒绝，错误和异常链均不携带令牌。"""
    state, session = deal_state
    with pytest.raises(ReadToolRejected, match="^外交询价参数无效或实体引用无法解析。$") as error:
        prepare_deal_evaluation_arguments(state, arguments)
    assert error.value.error_code == "INVALID_DEAL_EVALUATION_ARGUMENTS"
    assert "secret-mapping-token" not in error.value.remediation
    assert error.value.__context__ is None
    assert error.value.__cause__ is None
    assert session.calls == []


async def test_layer2_e7_deal_params_redacts_normalization_assertion(deal_state, monkeypatch):
    """规范化阶段的断言异常也转换为脱敏拒绝，并丢弃原异常链。"""
    state, session = deal_state

    def fail_normalization(*args, **kwargs):
        """模拟规范化过程中抛出含令牌的异常。"""
        raise AssertionError("confirm_token=secret-normalization-token")

    monkeypatch.setattr(layer2_deal_eval_params, "normalize_deal_spec", fail_normalization)
    with pytest.raises(ReadToolRejected, match="^外交询价参数无效或实体引用无法解析。$") as error:
        prepare_deal_evaluation_arguments(state, _arguments())
    assert error.value.error_code == "INVALID_DEAL_EVALUATION_ARGUMENTS"
    assert "secret-normalization-token" not in error.value.remediation
    assert error.value.__context__ is None
    assert error.value.__cause__ is None
    assert session.calls == []


async def test_layer2_e7_deal_params_strips_nested_controls_without_mutating_input(deal_state):
    """清除任意层控制注入后强制只询价，并保持原始嵌套输入完全不变。"""
    state, session = deal_state
    arguments = _arguments("S1")
    arguments["deal_spec"]["from_them"] = [{"type": "GOLD", "amount": 4}]
    arguments.update({
        "evaluate_only": False,
        "Confirm_Token": [{"level": ({"CONFIRMTOKEN": "secret-nested"},)}],
    })
    arguments["deal_spec"]["from_them"][0]["confirmToken"] = "secret-item"
    arguments["deal_spec"]["from_them"][0]["evaluate_only"] = False
    original = deepcopy(arguments)

    prepared = prepare_deal_evaluation_arguments(state, arguments)

    assert arguments == original
    assert prepared["evaluate_only"] is True
    assert prepared["target_player_id"] == 22
    assert prepared["deal_spec"]["from_them"] == [{"type": "GOLD", "amount": 4}]
    assert not _contains_confirm_token(prepared)
    assert "evaluate_only" not in prepared["deal_spec"]["from_them"][0]
    assert session.calls == []


@pytest.mark.parametrize("target", [2, "S1", "UNK:22(?)"])
async def test_layer2_e7_deal_params_resolves_player_forms_and_nested_entities(deal_state, target):
    """接受玩家整数、城邦短码和语义串，并复用 E4 规范化交易实体槽。"""
    state, session = deal_state
    arguments = _arguments(target)
    if target != 2:
        arguments["deal_spec"]["from_them"] = [{"type": "GOLD", "amount": 4}]
    prepared = prepare_deal_evaluation_arguments(state, arguments)
    expected_player = 2 if target == 2 else 22
    assert prepared["target_player_id"] == expected_player
    expected_from_them = [{"type": "CITY", "city_id": 50}] if target == 2 else [
        {"type": "GOLD", "amount": 4},
    ]
    assert prepared["deal_spec"] == {
        "from_us": [{"type": "GOLD", "amount": 15}], "from_them": expected_from_them,
    }
    assert prepared["evaluate_mode"] is None
    assert prepared["is_peace_negotiation"] is False
    assert prepared["close_after"] is True
    assert session.calls == []


@pytest.mark.parametrize("arguments", [
    {**_arguments(), "unexpected": 1},
    {**_arguments(), "target_player_id": True},
    {**_arguments(), "target_player_id": "C1"},
    {**_arguments(), "target_player_id": "U1"},
    {**_arguments(), "target_player_id": "S99"},
    {**_arguments(), "evaluate_mode": "ACCEPT"},
    {**_arguments(), "evaluate_mode": 1},
    {**_arguments(), "is_peace_negotiation": 1},
    {**_arguments(), "close_after": "false"},
    {**_arguments(), "deal_spec": {}},
    {**_arguments(), "deal_spec": {"from_us": [{"type": "GOLD", "amount": True}]}},
    {**_arguments(), "deal_spec": {"from_them": [{"type": "CITY", "city_id": "U1"}]}},
])
async def test_layer2_e7_deal_params_invalid_inputs_reject_before_mcp(deal_state, arguments):
    """各类未知、错型、错类实体及非法交易输入均以可纠偏拒绝零下行。"""
    state, session = deal_state
    with pytest.raises(ReadToolRejected) as error:
        prepare_deal_evaluation_arguments(state, arguments)
    assert error.value.error_code == "INVALID_DEAL_EVALUATION_ARGUMENTS"
    assert error.value.remediation
    assert session.calls == []


async def test_layer2_e7_deal_params_rejects_token_and_evaluate_only_variants(deal_state):
    """大小写及标点变化的控制字段会在白名单重建前一并剥离。"""
    state, session = deal_state
    arguments = _arguments()
    arguments["deal_spec"]["from_us"] = [{
        "type": "GOLD", "amount": 3,
        "Confirm-Token": "hidden-value", "EVALUATE_ONLY": False,
    }]
    prepared = prepare_deal_evaluation_arguments(state, arguments)
    assert prepared["evaluate_only"] is True
    assert prepared["deal_spec"]["from_us"] == [{"type": "GOLD", "amount": 3}]
    assert not _contains_confirm_token(prepared)
    assert session.calls == []

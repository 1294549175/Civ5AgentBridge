"""通过脚本传输与临时资产目录验证 B 通道局部图扩展和真实感知路径。"""

from __future__ import annotations

from base64 import b64encode
from dataclasses import replace
from unittest.mock import AsyncMock

from jsonschema.validators import validator_for
import pytest

from civ5_agent_console.orchestrator.game_adapter import layer2_state
from civ5_agent_console.orchestrator.game_adapter.layer2_local_map import InspectLocalMapExtension
from civ5_agent_console.orchestrator.game_adapter.layer2_read_results import ReadToolRejected
from civ5_agent_console.orchestrator.game_adapter.layer2_read_tools import ReadOnlyToolOperations
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState, TurnIdentity
from civ5_agent_console.orchestrator.game_adapter.perception import PerceptionServiceConfig
from civ5_agent_console.schemas.llm import ToolCallDTO, ToolSpecDTO
from civ5_agent_console.schemas.orchestrator import ImageRefDTO, TacticalOverlayEnum
from civ5_agent_console.schemas.world_map import ExploredTileCityDTO, ExploredTileYieldsDTO

from .test_layer0_session_unit import build_config
from .test_layer1_perception_unit import MAP, OVERVIEW, DiskStore, _map_args, _tile
from .test_layer2_shared import Script

_ROLES = ("TIER1_ADVISOR", "TIER2_CHIEF")
_CENTER = {"center_x": 3, "center_y": 2}


class _DealExtensionStub:
    """满足 E6 成对注册要求，任何误分发都会留下明确断言。"""

    name = "evaluate_diplomatic_deal"

    def build_spec(self):
        """提供有效空参数规格，让测试能够启动真实只读调度。"""
        return ToolSpecDTO(name=self.name, parameters_json_schema={"type": "object", "additionalProperties": False})

    async def invoke_in_operation(self, state, turn, arguments):
        """局部图调用不得分发到询价入口。"""
        raise AssertionError("局部图调用误入询价扩展")


@pytest.fixture
def map_session(monkeypatch, tmp_path):
    """以小页和可见单位、城市、迷雾地块支撑离线分页及视野反例。"""
    script = Script()
    script.tiles.extend([
        _tile(4, 2, city=ExploredTileCityDTO(city_id=10, owner_id=1, name="罗马", pop=4, hp=180)),
        _tile(2, 2, fog=True, city=ExploredTileCityDTO(city_id=11, owner_id=2, name="雾中城", pop=3)),
        _tile(3, 1, resource_type="RESOURCE_WHEAT", yields=ExploredTileYieldsDTO(food=2)),
    ])
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    store = DiskStore(tmp_path)
    state = AdapterState(
        config=build_config(), asset_store=store, perception_config=PerceptionServiceConfig(page_size=2),
    )
    return state, script, store


@pytest.fixture
async def synced_map(map_session):
    """完成实际同步后丢弃初始化计数，以便只记录局部图的下行。"""
    state, script, store = map_session
    await state.synchronize()
    script.calls.clear()
    return state, script, store


async def _invoke_extension(state, arguments):
    """按 E6 契约持同一把操作锁调用扩展，保留原始领域拒绝。"""
    async with state.operation():
        return await InspectLocalMapExtension().invoke_in_operation(state, state.require_turn(), arguments)


def test_layer2_e7_map_closed_schema_and_isolated_specs():
    """独立复核默认值、锚点互斥、二元数组限制及规格副本隔离。"""
    extension = InspectLocalMapExtension()
    first = extension.build_spec()
    second = extension.build_spec()
    schema = second.parameters_json_schema
    assert first == second
    assert first.name == "inspect_local_map" and schema["additionalProperties"] is False
    properties = schema["properties"]
    assert {key: rule["default"] for key, rule in properties.items() if "default" in rule} == {
        "radius": 6, "zoom_scale": 1.0, "overlays": [], "refresh_tiles": False, "focus_refs": [],
    }
    assert set(properties) == {
        "anchor_ref", "center_x", "center_y", "radius", "zoom_scale", "overlays", "refresh_tiles", "focus_refs",
        "threat_coords", "range_coords", "reachable_coords", "path_coords", "zoc_coords", "focus_coords",
    }
    assert properties["overlays"]["items"]["enum"] == [layer.value for layer in TacticalOverlayEnum]
    validator_cls = validator_for(schema)
    validator_cls.check_schema(schema)
    validator = validator_cls(schema)
    assert validator.is_valid(_CENTER)
    assert validator.is_valid({"anchor_ref": 7, "path_coords": [[0, 0], [1, 1]]})
    for invalid in (
        {}, {"center_x": 0}, {"anchor_ref": "U1", "center_y": 2}, {**_CENTER, "anchor_ref": "U1"},
        {**_CENTER, "extra": 1}, {**_CENTER, "path_coords": [[0, 0, 0]]}, {**_CENTER, "path_coords": [[True, 0]]},
    ):
        assert not validator.is_valid(invalid)
    first.parameters_json_schema["properties"]["overlays"]["items"]["enum"].clear()
    first.parameters_json_schema["properties"]["focus_refs"]["default"].append("U9")
    first.parameters_json_schema["oneOf"][0]["required"].clear()
    assert extension.build_spec() == second


@pytest.mark.parametrize(("arguments", "code"), [
    ({}, "INVALID_MAP_ANCHOR"),
    ({"center_x": 0}, "INVALID_MAP_ANCHOR"),
    ({"center_y": 0}, "INVALID_MAP_ANCHOR"),
    ({"anchor_ref": "U1", "center_x": 0}, "INVALID_MAP_ANCHOR"),
    ({**_CENTER, "anchor_ref": "U1"}, "INVALID_MAP_ANCHOR"),
    ({**_CENTER, "center_x": 9}, "OUT_OF_MAP_BOUNDS"),
    ({**_CENTER, "center_y": -1}, "OUT_OF_MAP_BOUNDS"),
    ({**_CENTER, "focus_coords": [[-1, 2]]}, "OUT_OF_MAP_BOUNDS"),
    ({**_CENTER, "path_coords": [[1, 2], [0, 6]]}, "OUT_OF_MAP_BOUNDS"),
    ({**_CENTER, "center_x": True}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "center_y": 2.0}, "INVALID_MAP_PARAMETER"),
    ({"anchor_ref": True}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "focus_refs": [True]}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "radius": True}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "radius": -1}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "zoom_scale": True}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "zoom_scale": 0}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "zoom_scale": -0.5}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "zoom_scale": float("nan")}, "INVALID_MAP_ARGUMENTS"),
    ({**_CENTER, "zoom_scale": float("inf")}, "INVALID_MAP_ARGUMENTS"),
    ({**_CENTER, "zoom_scale": 10**400}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "refresh_tiles": 1}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "overlays": ["BAD_LAYER"]}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "overlays": ["FOCUS_TARGETS", "FOCUS_TARGETS"]}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "range_coords": [[1]]}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "threat_coords": [[1, 2, 3]]}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "reachable_coords": [[1, False]]}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "zoc_coords": [[1.0, 2]]}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "focus_coords": None}, "INVALID_MAP_PARAMETER"),
    ({**_CENTER, "width_px": 128}, "UNKNOWN_PARAMETER"),
    ({**_CENTER, "confirm_token": "opaque-fixture-token"}, "FORBIDDEN_CONFIRM_TOKEN"),
    ({**_CENTER, "path_coords": [[{"ConfirmToken": "opaque-fixture-token"}]]}, "FORBIDDEN_CONFIRM_TOKEN"),
])
async def test_layer2_e7_map_invalid_arguments_never_fetch_or_render(synced_map, arguments, code):
    """即使调用方要求刷新，所有非法参数也在分页和资产写入前拒绝。"""
    state, script, store = synced_map
    with pytest.raises(ReadToolRejected) as error:
        await _invoke_extension(state, {"refresh_tiles": True, **arguments})
    assert error.value.error_code == code
    assert error.value.remediation
    assert "opaque-fixture-token" not in str(error.value) + error.value.remediation
    assert script.calls == [] and len(store.calls) == 1


async def test_layer2_e7_map_missing_cache_requires_sync_before_any_call(map_session):
    """冷启动时直接进入扩展也会先要求同步，禁止隐式取地图页。"""
    state, script, store = map_session
    async with state.operation():
        with pytest.raises(ReadToolRejected) as error:
            await InspectLocalMapExtension().invoke_in_operation(
                state, TurnIdentity(object(), "game-A", 12, 9), {**_CENTER, "refresh_tiles": True},
            )
    assert error.value.error_code == "READ_CACHE_REQUIRED"
    assert "sync_turn_context" in error.value.remediation
    assert script.calls == store.calls == []


@pytest.mark.parametrize("stale_cache", ["invalidated", "game_id", "turn_number", "turn_seq"])
async def test_layer2_e7_map_stale_cache_requires_sync(synced_map, monkeypatch, stale_cache):
    """拒绝写后撤销的视野和局号、回合号或序号不符的快照。"""
    state, script, store = synced_map
    if stale_cache == "invalidated":
        state.invalidate()
    else:
        cache = state.require_cache()
        stale = replace(cache, **{stale_cache: "game-B" if stale_cache == "game_id" else 0})
        monkeypatch.setattr(state, "require_cache", lambda: stale)
    with pytest.raises(ReadToolRejected) as error:
        await _invoke_extension(state, {"anchor_ref": "U1", "refresh_tiles": True})
    assert error.value.error_code == "READ_CACHE_REQUIRED"
    assert "sync_turn_context" in error.value.remediation
    assert script.calls == [] and len(store.calls) == 1


@pytest.mark.parametrize("ref", ["U999", "X1", 7])
@pytest.mark.parametrize("field", ["anchor_ref", "focus_refs"])
async def test_layer2_e7_map_rejects_unknown_fog_and_ambiguous_refs(synced_map, field, ref):
    """对锚点和焦点使用相同的当前视野与唯一性规则。"""
    state, script, store = synced_map
    script.tiles.append(_tile(4, 3, city=ExploredTileCityDTO(city_id=7, owner_id=1, name="新城", pop=2)))
    await state.synchronize()
    script.calls.clear()
    assert state.resolve_entity("U1").x == 3
    assert state.resolve_entity("X1").x == 2
    assert state.resolve_entity(7, "UNIT") and state.resolve_entity(7, "CITY")
    arguments = {field: ref} if field == "anchor_ref" else {**_CENTER, field: [ref]}
    with pytest.raises(ReadToolRejected) as error:
        await _invoke_extension(state, {**arguments, "refresh_tiles": True})
    assert error.value.error_code == "INVALID_ENTITY_REFERENCE" and field in str(error.value)
    assert script.calls == [] and len(store.calls) == 2


async def test_layer2_e7_map_rejects_retired_short_code_in_fresh_cache(synced_map):
    """重新同步后，定位请求应拒绝已撤下单位的预留短码。"""
    state, script, store = synced_map
    assert state.resolve_entity("U1") is not None
    script.tiles[0] = _tile(3, 2)
    script.models[OVERVIEW] = script.models[OVERVIEW].model_copy(update={"our_units": []})
    await state.synchronize()
    script.calls.clear()
    assert state.require_cache().tiles[(3, 2)].visibility == "VISIBLE"
    with pytest.raises(ReadToolRejected) as error:
        await _invoke_extension(state, {"anchor_ref": "U1", "refresh_tiles": True})
    assert error.value.error_code == "INVALID_ENTITY_REFERENCE"
    assert script.calls == [] and len(store.calls) == 2


async def test_layer2_e7_map_maps_all_overlays_in_sequence_and_only_returns_refs(synced_map, monkeypatch):
    """核对八图层、保序保重复的路径和短码焦点进入真实感知，PNG 只写入资产。"""
    state, script, store = synced_map
    inspect = AsyncMock(wraps=state.perception.inspect_local_map)
    monkeypatch.setattr(state.perception, "inspect_local_map", inspect)
    output = await _invoke_extension(state, {
        "anchor_ref": 7,
        "overlays": [layer.value for layer in TacticalOverlayEnum],
        "focus_refs": ["u1", "1:7:WARRIOR"],
        "threat_coords": [[4, 2]],
        "range_coords": [[3, 1]],
        "reachable_coords": [[3, 2]],
        "path_coords": [[4, 2], [3, 2], [3, 1], [3, 2]],
        "zoc_coords": [[3, 1]],
        "focus_coords": [[4, 2]],
    })
    assert script.calls == [] and len(store.calls) == 2
    viewport, = inspect.await_args.args
    assert (viewport.center_x, viewport.center_y, viewport.radius, viewport.zoom_scale) == (3, 2, 6, 1.0)
    assert viewport.overlays == list(TacticalOverlayEnum)
    assert inspect.await_args.kwargs["refresh_tiles"] is False
    overlay = inspect.await_args.kwargs["overlay_input"]
    assert overlay.focus_short_codes == ("U1",)
    assert overlay.path_coords == ((4, 2), (3, 2), (3, 1), (3, 2))
    assert overlay.threat_coords == ((4, 2),) and overlay.range_coords == ((3, 1),)
    assert overlay.reachable_coords == ((3, 2),) and overlay.zoc_coords == ((3, 1),)
    assert overlay.focus_coords == ((4, 2),)

    ref = output.new_image_ref
    assert ref is not None and ImageRefDTO.model_validate_json(ref.model_dump_json()) == ref
    stored_ref, stored_codes = await store.get_asset_meta(ref.image_ref_id)
    assert stored_ref == ref and tuple(stored_codes) == output.local_short_codes
    assert "U1" in {entry.short_code for entry in output.local_short_codes}
    assert "高亮焦点短码 U1" in output.content_text
    assert output.payload is None and output.turn_advanced_observed is False
    png = store.resolve_local_path(ref.image_ref_id).read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and ref.byte_size == len(png)
    assert b64encode(png[:48]).decode() not in repr(output)


async def test_layer2_e7_map_refresh_reads_each_page_and_replaces_window(synced_map):
    """显式刷新只查询窗口内地块，逐页收齐后才替换已发布缓存。"""
    state, script, store = synced_map
    previous = state.require_cache()
    script.tiles[2] = _tile(2, 2, fog=True)
    output = await _invoke_extension(state, {**_CENTER, "radius": 1, "refresh_tiles": True})
    assert script.calls == [_map_args(page, 2, (2, 1, 4, 3)) for page in (1, 2)]
    assert previous.tiles[(2, 2)].city is not None
    assert state.require_cache().tiles[(2, 2)].city is None
    assert output.new_image_ref is not None and len(store.calls) == 2


@pytest.mark.parametrize(("role", "arguments"), [
    (_ROLES[0], {"anchor_ref": "U1", "radius": 1}),
    (_ROLES[1], {**_CENTER, "radius": 1}),
])
async def test_layer2_e7_map_through_read_only_operations(synced_map, role, arguments):
    """双角色通过 E6 真实工具列举、调度和回执拿到相同契约的局部图。"""
    state, script, store = synced_map
    ops = ReadOnlyToolOperations(state, extensions=(InspectLocalMapExtension(), _DealExtensionStub()))
    lists = [ops.list_tool_specs(name) for name in _ROLES]
    assert lists[0] == lists[1] and len({spec.name for spec in lists[0]}) == 27
    spec = next(spec for spec in lists[0] if spec.name == "inspect_local_map")
    spec.parameters_json_schema["properties"]["radius"]["default"] = 0
    assert ops.list_tool_specs(role) == lists[1]
    turn = state.require_turn()
    tool_call = ToolCallDTO(
        call_id="e7-local-map", tool_name="inspect_local_map",
        arguments={**arguments, "overlays": ["SHORT_CODE_BADGES"]},
        raw_arguments_json='{"center_x": 99, "refresh_tiles": true}',
    )
    result = await ops.invoke_tool(role, tool_call, game_id=turn.game_id, turn_number=turn.turn_number)
    assert result.ok and not result.is_infra_fault and result.fault is None
    assert (result.call_id, result.tool_name) == ("e7-local-map", "inspect_local_map")
    assert "中心 (3, 2)" in result.content_text
    assert isinstance(result.new_image_ref, ImageRefDTO)
    assert result.new_image_ref.game_id == turn.game_id and result.new_image_ref.turn_number == turn.turn_number
    assert "U1" in {entry.short_code for entry in result.local_short_codes}
    png = store.resolve_local_path(result.new_image_ref.image_ref_id).read_bytes()
    assert b64encode(png[:48]).decode() not in result.model_dump_json()
    assert script.calls == [] and len(store.calls) == 2

    state.invalidate()
    rejected = await ops.invoke_tool(role, tool_call, game_id=turn.game_id, turn_number=turn.turn_number)
    assert not rejected.ok and not rejected.is_infra_fault and rejected.new_image_ref is None
    assert "READ_CACHE_REQUIRED" in rejected.content_text and "sync_turn_context" in rejected.content_text
    assert script.calls == [] and len(store.calls) == 2


async def test_layer2_e7_map_refresh_timeout_returns_sanitized_fault(synced_map):
    """刷新超时由 E6 统一返回脱敏故障，失败窗口不会发布资产或替换缓存。"""
    state, script, store = synced_map
    expected = state.require_cache()
    script.script[MAP] = TimeoutError("opaque-private-timeout-detail")
    ops = ReadOnlyToolOperations(state, extensions=(InspectLocalMapExtension(), _DealExtensionStub()))
    call = ToolCallDTO(
        call_id="e7-local-map-timeout", tool_name="inspect_local_map",
        arguments={**_CENTER, "radius": 1, "refresh_tiles": True},
    )
    result = await ops.invoke_tool(_ROLES[0], call, game_id=expected.game_id, turn_number=expected.turn_number)
    assert not result.ok and result.is_infra_fault and result.fault is not None
    assert (result.call_id, result.tool_name) == (call.call_id, call.tool_name)
    assert result.fault.code == "MCP_CALL_TIMEOUT" and result.fault.confirmation_sent is False
    assert "opaque-private-timeout-detail" not in result.model_dump_json()
    assert result.new_image_ref is None and result.local_short_codes == []
    assert script.calls == [_map_args(1, 2, (2, 1, 4, 3))]
    assert state.require_cache() == expected and len(store.calls) == 1

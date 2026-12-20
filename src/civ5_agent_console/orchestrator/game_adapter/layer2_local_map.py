"""为 B 通道校验局部图请求，并委托感知层渲染，只向上层交付图文引用。

依赖红线
禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
禁止动态导入、直接标准输出及直接依赖 PIL。通道 B 只读，零游戏写入，
不核销确认令牌，不发起签约或状态变更写操作，仅复用既有的参数校验、实体解析、地图几何计算与感知渲染只读辅助依赖。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from jsonschema import Draft202012Validator, validators

from civ5_agent_console.schemas.llm import ToolSpecDTO
from civ5_agent_console.schemas.orchestrator import MapViewportSpecDTO, ShortCodeEntryDTO, TacticalOverlayEnum

from .hex_geometry import Coord, MapGeometry, normalize_coord
from .layer2_entities import resolve_target
from .layer2_read_results import ReadToolOutput, ReadToolRejected
from .layer2_read_tools import ReadToolExtension
from .layer2_state import AdapterState, TurnIdentity
from .layer2_write_faults import assert_no_embedded_confirm_token, ensure_pure_json_payload
from .map_renderer import TacticalOverlayInput
from .perception import TurnPerceptionCache
from .short_codes import EntityKey

_COORD_FIELDS = (
    "threat_coords", "range_coords", "reachable_coords", "path_coords", "zoc_coords", "focus_coords",
)
_PARAMETERS = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "anchor_ref": {"type": ["string", "integer"]},
        "center_x": {"type": "integer"},
        "center_y": {"type": "integer"},
        "radius": {"type": "integer", "minimum": 0, "default": 6},
        "zoom_scale": {"type": "number", "exclusiveMinimum": 0, "default": 1.0},
        "overlays": {
            "type": "array",
            "items": {"type": "string", "enum": [layer.value for layer in TacticalOverlayEnum]},
            "uniqueItems": True,
            "default": [],
        },
        "refresh_tiles": {"type": "boolean", "default": False},
        "focus_refs": {"type": "array", "items": {"type": ["string", "integer"]}, "default": []},
        **{
            field: {
                "type": "array",
                "items": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
            }
            for field in _COORD_FIELDS
        },
    },
    "oneOf": [
        {
            "required": ["anchor_ref"],
            "not": {"anyOf": [{"required": ["center_x"]}, {"required": ["center_y"]}]},
        },
        {"required": ["center_x", "center_y"], "not": {"required": ["anchor_ref"]}},
    ],
}
_SYNC_HINT = "请先调用 sync_turn_context 获取当前回合上下文，再重试。"


def _is_strict_integer(_checker: object, value: object) -> bool:
    """将整数限制为原生整型，避免 JSON Schema 将 1.0 视为坐标或实体编号。"""
    return type(value) is int


_VALIDATOR = validators.extend(
    Draft202012Validator, type_checker=Draft202012Validator.TYPE_CHECKER.redefine("integer", _is_strict_integer),
)(_PARAMETERS)


def _prepare_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    """通过纯 JSON、令牌和工具规格校验后补齐默认值，错误提示只引用已声明的字段名。"""
    try:
        ensure_pure_json_payload(arguments)
    except ValueError as exc:
        raise ReadToolRejected(
            "INVALID_MAP_ARGUMENTS", "局部图参数包含非 JSON 值或非有限数值。",
            "请传入 JSON 对象，并使用有限的数值。",
        ) from exc
    if type(arguments) is not dict:
        raise ReadToolRejected("INVALID_MAP_ARGUMENTS", "局部图参数必须为对象。", "请传入 JSON 对象。")
    try:
        assert_no_embedded_confirm_token(arguments)
    except ValueError as exc:
        raise ReadToolRejected(
            "FORBIDDEN_CONFIRM_TOKEN", "局部图参数禁止包含 confirm_token。",
            "请移除所有层级的确认令牌字段。",
        ) from exc

    error = next(_VALIDATOR.iter_errors(arguments), None)
    if error is not None:
        if error.validator == "oneOf":
            raise ReadToolRejected(
                "INVALID_MAP_ANCHOR", "局部图必须在 anchor_ref 与完整中心坐标之间二选一。",
                "请只提供 anchor_ref，或同时提供 center_x 和 center_y。",
            )
        if error.validator == "additionalProperties":
            raise ReadToolRejected(
                "UNKNOWN_PARAMETER", "局部图参数包含未知字段。", "请仅传入工具规格声明的字段。",
            )
        raise ReadToolRejected(
            "INVALID_MAP_PARAMETER", f"{error.json_path} 的类型或取值不符合局部图规格。",
            "请按规格修正字段，坐标对请使用两个整数，图层请使用列出的枚举值。",
        )

    prepared = {
        field: deepcopy(rule["default"])
        for field, rule in _PARAMETERS["properties"].items()
        if "default" in rule and field not in arguments
    } | arguments
    try:
        prepared["zoom_scale"] = float(prepared["zoom_scale"])
    except OverflowError as exc:
        raise ReadToolRejected(
            "INVALID_MAP_PARAMETER", "zoom_scale 超出有限浮点数的表示范围。",
            "请提供较小的正有限缩放倍率。",
        ) from exc
    return prepared


def _require_current_cache(state: AdapterState, turn: TurnIdentity) -> TurnPerceptionCache:
    """在感知层刷新之前确认局号、回合和序号有效，避免用旧视野解析实体或发出分页请求。"""
    rejection = ReadToolRejected("READ_CACHE_REQUIRED", "当前回合的地图缓存缺失或已失效。", _SYNC_HINT)
    try:
        cache = state.require_cache()
    except ValueError as exc:
        raise rejection from exc
    if (cache.game_id, cache.turn_number, cache.turn_seq) != (turn.game_id, turn.turn_number, turn.turn_seq):
        raise rejection
    if (state.resolver.current_game_id, state.resolver.current_turn) != (turn.game_id, turn.turn_number):
        raise rejection
    return cache


def _visible_entry(
    state: AdapterState, cache: TurnPerceptionCache, ref: str | int, field: str,
) -> ShortCodeEntryDTO:
    """借助短码表唯一解析实体，并用同一缓存的观察和可见格验证其当前位置。"""
    rejection = ReadToolRejected(
        "INVALID_ENTITY_REFERENCE", f"{field} 无法解析为当前回合唯一可见且有坐标的实体。",
        "请使用当前回合实体索引中的可见实体短码，编号重复时请使用短码。",
    )
    try:
        entry, raw_id = resolve_target(state, ref, "ANY")
    except ValueError as exc:
        raise rejection from exc
    if entry.x is None or entry.y is None or entry.owner_player_id is None or entry not in cache.short_codes:
        raise rejection
    coord = (entry.x, entry.y)
    tile = cache.tiles.get(coord)
    key = EntityKey(entry.entity_kind, entry.owner_player_id, raw_id)
    if tile is None or tile.visibility != "VISIBLE" or not any(
        obs.key == key and obs.visibility == "VISIBLE" and (obs.x, obs.y) == coord for obs in cache.observations
    ):
        raise rejection
    return entry


def _checked_coord(x: int, y: int, geometry: MapGeometry, field: str) -> Coord:
    """只接收地图规范坐标，将跨接缝的视口计算留给感知层。"""
    coord = (x, y)
    if normalize_coord(coord, geometry) != coord:
        raise ReadToolRejected(
            "OUT_OF_MAP_BOUNDS", f"{field} 超出地图坐标范围。",
            f"请使用 x 为 0 至 {geometry.width - 1}、y 为 0 至 {geometry.height - 1} 的地图坐标。",
        )
    return coord


class InspectLocalMapExtension(ReadToolExtension):
    """提供局部地图的规格和只读入口，复用当前回合视野、资产端口和分页逻辑。"""

    name = "inspect_local_map"

    def build_spec(self) -> ToolSpecDTO:
        """返回独立的工具规格副本，避免列举方修改内部校验规则。"""
        return ToolSpecDTO(
            name=self.name,
            description="按可见实体或地图坐标查看局部态势图，可选战术图层和地块刷新。",
            parameters_json_schema=deepcopy(_PARAMETERS),
        )

    async def invoke_in_operation(
        self, state: AdapterState, turn: TurnIdentity, arguments: dict[str, Any],
    ) -> ReadToolOutput:
        """在共享锁内完成所有前置检查，再按需刷新并返回图像引用与可见短码。"""
        state.require_operation(self.name)
        args = _prepare_arguments(arguments)
        cache = _require_current_cache(state, turn)
        if "anchor_ref" in args:
            anchor = _visible_entry(state, cache, args["anchor_ref"], "anchor_ref")
            x, y = anchor.x, anchor.y
        else:
            x, y = args["center_x"], args["center_y"]
        center_x, center_y = _checked_coord(x, y, cache.geometry, "视口中心")
        coords = {
            field: tuple(
                _checked_coord(x, y, cache.geometry, f"{field}[{index}]")
                for index, (x, y) in enumerate(args[field])
            )
            for field in _COORD_FIELDS
            if field in args
        }
        focus_short_codes = tuple(
            _visible_entry(state, cache, ref, f"focus_refs[{index}]").short_code
            for index, ref in enumerate(args["focus_refs"])
        )
        viewport = MapViewportSpecDTO(
            center_x=center_x, center_y=center_y, radius=args["radius"], zoom_scale=args["zoom_scale"],
            overlays=[TacticalOverlayEnum(value) for value in args["overlays"]],
        )
        overlay = TacticalOverlayInput(focus_short_codes=focus_short_codes, **coords)
        picture = await state.perception.inspect_local_map(
            viewport, refresh_tiles=args["refresh_tiles"], overlay_input=overlay,
        )
        return ReadToolOutput(
            content_text=picture.view_description, new_image_ref=picture.image_ref,
            local_short_codes=tuple(picture.short_codes),
        )

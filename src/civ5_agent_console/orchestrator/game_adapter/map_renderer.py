"""把经战争迷雾净化的地图快照确定性绘成纯内存 PNG，并返回同源视图元数据。

安全授权先于全部绘制，关闭视觉迷雾不会恢复隐藏实体。字体、画布及 PNG
编码均在内存完成，本模块不接触资产存储、游戏连接或全局经济状态。
冻结接口不含当前玩家、城邦名册或升级绑定，单条无矛盾输入的角色及历史升级
绑定由上游 StickyShortCodeResolver 负责，本模块核对当前事实与全局角色一致性。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from io import BytesIO
import math
import re

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFont

from civ5_agent_console.schemas.orchestrator import (
    MapViewportSpecDTO,
    ShortCodeEntityKindEnum,
    ShortCodeEntryDTO,
    TacticalOverlayEnum,
)
from civ5_agent_console.schemas.world_map import ExploredTileDTO

from .hex_geometry import (
    Coord, MapGeometry, Point, Rect, ViewportTransform, build_viewport, hex_center,
    hex_vertices, normalize_coord, river_edge_segment, split_wrap_rect,
)
from .map_legend import BadgeShapeEnum, RenderedViewMetadata, VisualSpec, get_visual_spec
from .short_codes import parse_entity_raw_id


__all__ = ["TacticalOverlayInput", "RenderedMap", "render_map"]

_UNIT_KINDS = frozenset((ShortCodeEntityKindEnum.OUR_UNIT, ShortCodeEntityKindEnum.ENEMY_UNIT))
_UNIT_FIELDS = frozenset(("friendly_unit_id", "enemy_unit", "friendly_units", "enemy_units"))
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _sequence(value: object, name: str) -> tuple:
    """复制有序输入，拒绝字符串和无序集合，保持渲染的确定性。"""
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ValueError(f"{name} 必须是有序序列")
    return tuple(value)


def _coord(value: object) -> Coord:
    """复制严格二元整数坐标，避免布尔值及调用方可变列表混入。"""
    pair = _sequence(value, "坐标")
    if len(pair) != 2 or any(type(item) is not int for item in pair):
        raise ValueError("坐标必须包含两个非布尔整数")
    return pair[0], pair[1]


@dataclass(frozen=True)
class TacticalOverlayInput:
    """保存调用方明确提供的战术集合，区分未提供与已知空集并保留路径顺序。"""

    threat_coords: tuple[Coord, ...] | None = None
    range_coords: tuple[Coord, ...] | None = None
    reachable_coords: tuple[Coord, ...] | None = None
    path_coords: tuple[Coord, ...] | None = None
    zoc_coords: tuple[Coord, ...] | None = None
    focus_coords: tuple[Coord, ...] | None = None
    focus_short_codes: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        """冻结并校验全部输入，集合排序去重，路径原样保留有序重复节点。"""
        for name in ("threat_coords", "range_coords", "reachable_coords", "path_coords", "zoc_coords", "focus_coords"):
            value = getattr(self, name)
            if value is not None:
                coords = tuple(_coord(item) for item in _sequence(value, name))
                object.__setattr__(self, name, coords if name == "path_coords" else tuple(sorted(set(coords))))
        if self.focus_short_codes is not None:
            codes = _sequence(self.focus_short_codes, "focus_short_codes")
            if any(not isinstance(code, str) or not code or any(ch.isspace() for ch in code) for code in codes):
                raise ValueError("焦点短码必须为非空无空白字符串")
            object.__setattr__(self, "focus_short_codes", tuple(sorted({code.upper() for code in codes})))


def _entry_copy(entry: ShortCodeEntryDTO) -> ShortCodeEntryDTO:
    """重新校验并复制标准短码 DTO，隔离可变源对象及其子类。"""
    if not isinstance(entry, ShortCodeEntryDTO):
        raise ValueError("short_codes 只接受 ShortCodeEntryDTO")
    return ShortCodeEntryDTO.model_validate(entry.model_dump())


@dataclass(frozen=True)
class RenderedMap:
    """保存内部 PNG 字节、视图元数据与互相独立的安全短码快照。"""

    png_bytes: bytes
    metadata: RenderedViewMetadata
    short_codes: tuple[ShortCodeEntryDTO, ...]

    def __post_init__(self) -> None:
        """验证 PNG 头及短码同源关系，并复制元数据以阻断外部修改污染。"""
        if not isinstance(self.png_bytes, bytes) or not self.png_bytes.startswith(_PNG_SIGNATURE):
            raise ValueError("png_bytes 必须是含标准 PNG 魔数的 bytes")
        if not isinstance(self.metadata, RenderedViewMetadata):
            raise ValueError("metadata 必须是 RenderedViewMetadata")
        entries = tuple(_entry_copy(item) for item in _sequence(self.short_codes, "short_codes"))
        if entries != self.metadata.visible_short_codes:
            raise ValueError("short_codes 必须与 metadata.visible_short_codes 同源相等")
        object.__setattr__(self, "short_codes", entries)
        object.__setattr__(self, "metadata", replace(self.metadata))


@dataclass(frozen=True)
class _AuthorizedEntity:
    """绑定已通过地块事实核验的短码和绘制所需的最小公开属性。"""

    entry: ShortCodeEntryDTO
    is_combat: bool | None = None
    health_ratio: float | None = None


@dataclass(frozen=True)
class _Scene:
    """聚合单次绘制独立快照，所有后续画笔只能读取已净化的数据。"""

    view: ViewportTransform
    spec: VisualSpec
    tiles: dict[Coord, ExploredTileDTO]
    entities: tuple[_AuthorizedEntity, ...]
    coords: dict[str, tuple[Coord, ...]]
    paths: tuple[tuple[Coord, ...], ...]
    focus_codes: tuple[str, ...]


@dataclass(frozen=True)
class _BadgePatch:
    """保存固定布局后的单枚徽标裁片及其已授权实体。"""

    entity: _AuthorizedEntity
    image: Image.Image
    position: tuple[int, int]


def _view_and_tiles(
    tiles: Sequence[ExploredTileDTO], geometry: MapGeometry, viewport: MapViewportSpecDTO,
) -> tuple[ViewportTransform, dict[Coord, ExploredTileDTO], tuple[str, ...]]:
    """校验视口并在快照复制前抹除迷雾单位，保证恶意注入无法影响后续分支。"""
    if not isinstance(geometry, MapGeometry) or not isinstance(viewport, MapViewportSpecDTO):
        raise ValueError("geometry 与 viewport 必须使用指定类型")
    geometry = replace(geometry)
    for name in ("center_x", "center_y", "radius", "width_px", "height_px"):
        if type(getattr(viewport, name)) is not int:
            raise ValueError("视口坐标、半径及尺寸必须为非布尔整数")
    if type(viewport.is_full_overview) is not bool or type(viewport.zoom_scale) not in (int, float):
        raise ValueError("视口全景标志或缩放类型不合法")
    if any(not isinstance(item, TacticalOverlayEnum) for item in viewport.overlays):
        raise ValueError("overlays 必须使用 TacticalOverlayEnum")
    if len(set(viewport.overlays)) != len(viewport.overlays):
        raise ValueError("overlays 不允许重复图层")
    validated = MapViewportSpecDTO.model_validate(viewport.model_dump())
    zoom = min(1.0, validated.zoom_scale) if validated.is_full_overview else validated.zoom_scale
    notes = ("全景缩放已钳制至 1，以完整容纳地图边缘",) if zoom != validated.zoom_scale else ()
    try:
        view = build_viewport(
            geometry, center=(validated.center_x, validated.center_y), radius=validated.radius,
            is_full_overview=validated.is_full_overview, zoom_scale=zoom,
            width_px=validated.width_px, height_px=validated.height_px,
        )
        if not math.isfinite(view.hex_radius_px) or not 0 < view.hex_radius_px <= 1e6:
            raise ValueError("视口格径超出可绘安全范围")
        values = [view.origin_x_px, view.origin_y_px]
        for coord in view.canonical_to_unwrapped:
            values.extend(value for point in hex_vertices(coord, view) for value in point)
        if any(not math.isfinite(value) or abs(value) > 1e8 for value in values):
            raise ValueError("视口投影超出可绘安全范围")
    except OverflowError as exc:
        raise ValueError("视口缩放或投影超出可绘安全范围") from exc
    result: dict[Coord, ExploredTileDTO] = {}
    for tile in _sequence(tiles, "tiles"):
        if not isinstance(tile, ExploredTileDTO):
            raise ValueError("tiles 只接受 ExploredTileDTO")
        coord = _coord((tile.x, tile.y))
        if not (0 <= coord[0] < geometry.width and 0 <= coord[1] < geometry.height):
            raise ValueError("地块必须使用地图范围内的规范坐标")
        if coord in result:
            raise ValueError("地块归一化后出现重复坐标")
        # 排除字段再序列化，隐藏单位的非法值和哨兵文本也不会参与校验或错误消息。
        excluded = _UNIT_FIELDS if tile.visibility == "REVEALED_FOG" else frozenset()
        payload = tile.model_dump(exclude=excluded, exclude_unset=True)
        payload.update(x=coord[0], y=coord[1])
        result[coord] = ExploredTileDTO.model_validate(payload)
    return view, result, notes


def _interior(view: ViewportTransform) -> tuple[int, int, int, int]:
    """返回边框内侧的半开像素区间，和最终覆盖边距的整数取整保持一致。"""
    left, top = int(view.margin_left_px) + 1, int(view.margin_top_px) + 1
    return left, top, view.width_px - left, view.height_px - top


def _in_window(coord: Coord, view: ViewportTransform) -> bool:
    """用内框到格心的最短横纵距离检验尖顶六边形，排除仅外接框碰角的格。"""
    if coord not in view.canonical_to_unwrapped:
        return False
    if view.is_full_overview:
        return True
    left, top, right, bottom = _interior(view)
    if left >= right or top >= bottom:
        return False
    cx, cy = hex_center(coord, view)
    dx = max(left - cx, 0, cx - right)
    dy = max(top - cy, 0, cy - bottom)
    r = view.hex_radius_px
    return dx < math.sqrt(3) * r / 2 and dy + dx / math.sqrt(3) < r


def _rendered_extent(view: ViewportTransform) -> tuple[Rect, tuple[Rect, ...]]:
    """仅用已选展开副本计算裁后范围，不依赖探索数据，也不缩小上游刷新窗口。"""
    if view.is_full_overview:
        return view.unwrapped_bounds, view.canonical_rects
    cells = [u for c, u in view.canonical_to_unwrapped.items() if _in_window(c, view)]
    if not cells:
        # 微型画布可能完全被边框占满，保留中心锚点但不发布任何可见区间。
        return (*view.center, *view.center), ()
    xs, ys = zip(*cells)
    bounds = min(xs), min(ys), max(xs), max(ys)
    return bounds, split_wrap_rect(bounds, view.geometry)


def _raw_city_id(value: int | str, owner: int) -> int | None:
    """核验城市数字或归属复合标识，拒绝模糊后缀匹配造成的串城授权。"""
    if type(value) is int:
        return value if value >= 0 else None
    if not isinstance(value, str):
        return None
    parts = value.split(":")
    if len(parts) == 2 and parts[0] == str(owner):
        value = parts[1]
    if value.isascii() and value.isdigit():
        return int(value)
    return None


def _unit_entity(entry: ShortCodeEntryDTO, raw: int, tile: ExploredTileDTO) -> _AuthorizedEntity | None:
    """核对实时单位与升级格式，历史旧兵种绑定由上游解析器负责且允许模组兵种。"""
    if tile.visibility != "VISIBLE":
        return None
    owner = int(entry.entity_id.split(":", 1)[0])
    semantic_type = entry.entity_id.rsplit(":", 1)[-1]
    types = semantic_type.split("->")
    if len(types) > 1 and (len(types) != 2 or types[0] == types[1]
            or any(re.fullmatch(r"[A-Z][A-Z0-9_]*", token, flags=re.ASCII) is None
                                 for token in types)):
        return None
    unit_type = types[-1]
    if entry.entity_kind is ShortCodeEntityKindEnum.OUR_UNIT:
        for unit in tile.friendly_units or ():
            if unit.unit_id == raw and unit.unit_type.removeprefix("UNIT_") == unit_type:
                # 简表没有 owner_id，友军归属由显式友军列表证明，不能用领土归属代替。
                safe = entry.model_copy(update={"display_name": unit.name or unit_type})
                return _AuthorizedEntity(safe, unit.is_combat if "is_combat" in unit.model_fields_set else None)
        # 兼容整数 ID 没有兵种事实，不能单独证明外部语义串的真实性。
    else:
        units = list(tile.enemy_units or ())
        if tile.enemy_unit is not None:
            units.append(tile.enemy_unit)
        for unit in units:
            if (unit.enemy_id == f"{owner}:{raw}" and unit.owner_id == owner and not unit.enemy_killed
                    and unit.unit_type.removeprefix("UNIT_") == unit_type
                    and (unit.x, unit.y) == (tile.x, tile.y)):
                combat = (unit.combat_str > 0 or unit.ranged_str > 0)
                return _AuthorizedEntity(entry.model_copy(update={"display_name": unit_type}), combat)
    return None


def _city_entity(entry: ShortCodeEntryDTO, raw: int, tile: ExploredTileDTO) -> _AuthorizedEntity | None:
    """授权已知归属城市并从披露字段重建人口与名称，血条仅采用实时完整披露值。"""
    city = tile.city
    if city is None or city.owner_id < 0 or "owner_id" not in city.model_fields_set:
        return None
    if tile.owner_id >= 0 and tile.owner_id != city.owner_id:
        return None
    if entry.owner_player_id is not None and entry.owner_player_id != city.owner_id:
        return None
    if entry.entity_kind is ShortCodeEntityKindEnum.CITY_STATE:
        if raw != city.owner_id or entry.owner_player_id != raw:
            return None
        prefix = entry.entity_id.split(":", 1)[0]
        if prefix not in {"CUL", "MIL", "MAR", "MER", "REL", "UNK"}:
            return None
        stem = f"{prefix}:{raw}"
    else:
        owner = int(entry.entity_id.split(":", 1)[0])
        if owner != city.owner_id or raw != _raw_city_id(city.city_id, owner):
            return None
        stem = f"{owner}:{raw}"
    population = str(city.pop) if "pop" in city.model_fields_set else "?"
    safe = entry.model_copy(update={
        "entity_id": f"{stem}({population})",
        "display_name": city.name if "name" in city.model_fields_set else "",
        "owner_player_id": city.owner_id,
    })
    ratio = None
    if (tile.visibility == "VISIBLE" and {"hp", "max_hp"} <= city.model_fields_set and city.max_hp > 0):
        ratio = max(0.0, min(1.0, city.hp / city.max_hp))
    return _AuthorizedEntity(safe, health_ratio=ratio)


def _validate_roles(candidates: Sequence[_AuthorizedEntity], tiles: dict[Coord, ExploredTileDTO]) -> None:
    """拒绝同城多码和全局玩家角色矛盾，所有依据均来自迷雾净化后的当前事实。"""
    roles: dict[int, str] = {}
    own_players: set[int] = set()
    city_coords: set[Coord] = set()
    enemy_owners = {
        unit.owner_id for tile in tiles.values() if tile.visibility == "VISIBLE"
        for unit in (*tuple(tile.enemy_units or ()), *((tile.enemy_unit,) if tile.enemy_unit else ()))
        if "owner_id" in unit.model_fields_set and unit.owner_id >= 0 and not unit.enemy_killed
    }
    for candidate in candidates:
        entry = candidate.entry
        owner = (parse_entity_raw_id(entry) if entry.entity_kind is ShortCodeEntityKindEnum.CITY_STATE
                 else int(entry.entity_id.split(":", 1)[0]))
        if entry.entity_kind not in _UNIT_KINDS:
            coord = entry.x, entry.y
            if coord in city_coords:
                raise ValueError("同一地块城市存在多个匹配短码")
            city_coords.add(coord)
        if entry.entity_kind in (ShortCodeEntityKindEnum.OUR_UNIT, ShortCodeEntityKindEnum.OUR_CITY):
            role = "our"
            own_players.add(owner)
            if owner in enemy_owners:
                raise ValueError("我方短码归属与明确敌军归属冲突")
        else:
            role = "state" if entry.entity_kind is ShortCodeEntityKindEnum.CITY_STATE else "enemy"
        if owner in roles and roles[owner] != role:
            raise ValueError("同一玩家存在互相矛盾的实体角色")
        roles[owner] = role
    if len(own_players) > 1:
        raise ValueError("我方短码存在多个不同归属玩家")


def _authorize_entries(
    entries: Sequence[ShortCodeEntryDTO], tiles: dict[Coord, ExploredTileDTO], view: ViewportTransform,
    spec: VisualSpec,
) -> tuple[_AuthorizedEntity, ...]:
    """逐条核对净化事实并拒绝城市和玩家角色冲突，单条角色权威由上游解析器提供。"""
    candidates: list[_AuthorizedEntity] = []
    for original in _sequence(entries, "short_codes"):
        if not isinstance(original, ShortCodeEntryDTO):
            raise ValueError("short_codes 只接受 ShortCodeEntryDTO")
        if original.x is None or original.y is None:
            continue
        coord = normalize_coord(_coord((original.x, original.y)), view.geometry)
        tile = tiles.get(coord)
        if tile is None:
            continue
        if tile.visibility != "VISIBLE" and original.entity_kind in _UNIT_KINDS:
            continue
        entry = _entry_copy(original)
        code = entry.short_code.upper()
        if re.fullmatch(spec.badge_styles[entry.entity_kind].code_prefix + r"[0-9]+", code, flags=re.ASCII) is None:
            continue
        try:
            raw = parse_entity_raw_id(entry)
        except ValueError:
            continue
        entry = entry.model_copy(update={"short_code": code, "x": coord[0], "y": coord[1]})
        entity = _unit_entity(entry, raw, tile) if entry.entity_kind in _UNIT_KINDS else _city_entity(entry, raw, tile)
        if entity is not None:
            candidates.append(entity)
    candidates.sort(key=lambda item: (
        tuple(ShortCodeEntityKindEnum).index(item.entry.entity_kind),
        int(item.entry.short_code[1:]), item.entry.entity_id, item.entry.x, item.entry.y,
    ))
    _validate_roles(candidates, tiles)
    code_counts: dict[str, set[tuple]] = {}
    for item in candidates:
        e = item.entry
        code_counts.setdefault(e.short_code, set()).add((e.entity_kind, e.entity_id, e.x, e.y))
    result, seen = [], set()
    for item in candidates:
        e = item.entry
        identity = (e.entity_kind, e.entity_id, e.x, e.y)
        if len(code_counts[e.short_code]) != 1 or identity in seen:
            continue
        seen.add(identity)
        if _in_window((e.x, e.y), view):
            result.append(item)
    return tuple(result)


def _scene(
    view: ViewportTransform, spec: VisualSpec, tiles: dict[Coord, ExploredTileDTO],
    entries: Sequence[ShortCodeEntryDTO], overlay: TacticalOverlayInput,
    requested: tuple[TacticalOverlayEnum, ...],
) -> _Scene:
    """统一裁剪授权实体及战术坐标，路径遇到不可披露节点时断段且不记录被遮蔽原因。"""
    safe_tiles = {coord: tile for coord, tile in sorted(tiles.items()) if _in_window(coord, view)}
    entities = _authorize_entries(entries, tiles, view, spec)
    visible = {coord for coord, tile in safe_tiles.items() if tile.visibility == "VISIBLE"}
    coords: dict[str, tuple[Coord, ...]] = {}
    for name in ("threat_coords", "range_coords", "reachable_coords", "zoc_coords", "focus_coords"):
        normalized = (normalize_coord(coord, view.geometry) for coord in getattr(overlay, name) or ())
        coords[name] = tuple(sorted({coord for coord in normalized if coord in visible}))
    segments: list[tuple[Coord, ...]] = []
    current: list[Coord] = []
    for source in overlay.path_coords or ():
        coord = normalize_coord(source, view.geometry)
        if coord in visible:
            current.append(coord)
        else:
            if len(current) > 1:
                segments.append(tuple(current))
            current = []
    if len(current) > 1:
        segments.append(tuple(current))
    authorized = {e.entry.short_code: (e.entry.x, e.entry.y) for e in entities}
    focus_codes = tuple(code for code in overlay.focus_short_codes or ()
                        if code in authorized and authorized[code] in visible)
    if TacticalOverlayEnum.FOCUS_TARGETS in requested:
        coords["focus_coords"] = tuple(sorted(set(coords["focus_coords"]) | {authorized[code] for code in focus_codes}))
    else:
        coords["focus_coords"], focus_codes = (), ()
    return _Scene(view, spec, safe_tiles, entities, coords, tuple(segments), focus_codes)


def _font(scene: _Scene, *, small: bool = False) -> ImageFont.FreeTypeFont:
    """仅从 Pillow 内存默认字体取字，按格径和画布限幅以保持 ASCII 清晰。"""
    size = int(max(8.0, min(14.0 if small else 17.0, scene.view.hex_radius_px * (0.19 if small else 0.25))))
    return ImageFont.load_default(size=size)


def _text_box(draw: ImageDraw.ImageDraw, text: str, point: Point, font: ImageFont.FreeTypeFont) -> tuple:
    """用同一中心锚点计算文字包围盒，供徽标和格心坐标避让使用。"""
    return draw.textbbox(point, text, font=font, anchor="mm")


def _label(draw: ImageDraw.ImageDraw, point: Point, text: str, font: ImageFont.FreeTypeFont, color=(255, 255, 255)) -> None:
    """给 ASCII 标记绘深色细描边，保持浅色地形上的可读性。"""
    draw.text(point, text, font=font, anchor="mm", fill=color, stroke_width=1, stroke_fill=(12, 14, 20))


def _line(draw: ImageDraw.ImageDraw, a: Point, b: Point, color: tuple, width: int, dash: tuple | None = None) -> None:
    """绘制确定性的实线或断线，供破损道路与改良设施复用。"""
    if dash is None:
        draw.line((a, b), fill=color, width=width)
        return
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if length == 0:
        return
    step = max(1, sum(dash))
    for start in range(0, math.ceil(length), step):
        end = min(length, start + dash[0])
        draw.line(((a[0] + (b[0] - a[0]) * start / length, a[1] + (b[1] - a[1]) * start / length),
                   (a[0] + (b[0] - a[0]) * end / length, a[1] + (b[1] - a[1]) * end / length)),
                  fill=color, width=width)


def _landmarks(draw: ImageDraw.ImageDraw, coord: Coord, tile: ExploredTileDTO, scene: _Scene) -> None:
    """绘丘陵、山峰及规范色表地貌，使用局部纹理避免依赖外部图像资产。"""
    cx, cy = hex_center(coord, scene.view)
    r = scene.view.hex_radius_px
    palette = scene.spec.feature_palette
    if tile.is_hills:
        draw.line(((cx-r*.55, cy+r*.15), (cx-r*.25, cy-r*.15), (cx, cy+r*.1),
                   (cx+r*.25, cy-r*.2), (cx+r*.55, cy+r*.1)), fill=palette["HILLS"], width=max(1, int(r*.04)))
    if tile.is_mountain:
        draw.polygon(((cx-r*.5, cy+r*.25), (cx, cy-r*.65), (cx+r*.5, cy+r*.25)), fill=palette["MOUNTAIN"])
        draw.line(((cx-r*.18, cy-r*.3), (cx, cy-r*.65), (cx+r*.2, cy-r*.28)), fill=(85, 89, 94), width=1)
    if tile.feature:
        color = palette.get(tile.feature, palette["UNKNOWN"])
        for dx, dy in ((-.35, -.1), (.0, .15), (.35, -.1)):
            x, y = cx+dx*r, cy+dy*r
            if tile.feature in ("FEATURE_FOREST", "FEATURE_JUNGLE"):
                draw.polygon(((x-r*.13,y+r*.1), (x,y-r*.25), (x+r*.13,y+r*.1)), fill=color)
                draw.line(((x,y), (x,y+r*.2)), fill=color, width=1)
            else:
                draw.line(((x-r*.1,y+r*.05), (x,y-r*.1), (x+r*.1,y+r*.05)), fill=color, width=max(1,int(r*.04)))
    if tile.natural_wonder:
        draw.ellipse((cx-r*.17,cy-r*.17,cx+r*.17,cy+r*.17), outline=(255, 223, 117), width=max(1,int(r*.05)))


def _infrastructure(draw: ImageDraw.ImageDraw, coord: Coord, tile: ExploredTileDTO, scene: _Scene) -> None:
    """绘已披露改良与道路铁路，破损采用规范断线且不推测邻格道路连通。"""
    cx, cy = hex_center(coord, scene.view)
    r = scene.view.hex_radius_px
    dash = scene.spec.road_styles["PILLAGED"]["dash_pattern"]
    if tile.improvement or tile.has_goody_hut:
        points = ((cx-r*.16,cy+r*.35),(cx,cy+r*.18),(cx+r*.16,cy+r*.35),(cx,cy+r*.52),(cx-r*.16,cy+r*.35))
        for a, b in zip(points, points[1:]):
            _line(draw,a,b,(245,226,166),max(1,int(r*.04)),dash if tile.is_pillaged else None)
    if tile.route_type:
        key = tile.route_type.removeprefix("ROUTE_")
        style = scene.spec.road_styles.get(key)
        if style is None or key == "PILLAGED":
            return
        count = style["line_count"]
        offsets = (0,) if count == 1 else (-max(1,r*.04),max(1,r*.04))
        for offset in offsets:
            _line(draw,(cx-r*.65,cy+offset),(cx+r*.65,cy+offset),style["rgb"],max(1,int(r*.04)),
                  dash if tile.is_route_pillaged else None)


def _base_map(scene: _Scene) -> Image.Image:
    """按规范绘地形、地貌、河流与基础设施，未探明格始终只保留背景。"""
    view, spec = scene.view, scene.spec
    image = Image.new("RGBA", (view.width_px, view.height_px), (*spec.fog_styles["UNEXPLORED"]["rgb"],255))
    draw = ImageDraw.Draw(image)
    for coord, tile in scene.tiles.items():
        draw.polygon(hex_vertices(coord,view), fill=spec.terrain_palette.get(tile.terrain,spec.terrain_palette["UNKNOWN"]),
                     outline=(49,58,62))
    for coord, tile in scene.tiles.items():
        _landmarks(draw,coord,tile,scene)
    rivers = set()
    for coord, tile in scene.tiles.items():
        for edge in sorted(set(tile.river_edges)):
            segment = river_edge_segment(coord,edge,view)
            key = tuple(sorted(tuple(round(v,5) for v in p) for p in segment))
            if key not in rivers:
                draw.line(segment, fill=spec.river_rgb, width=max(1,int(view.hex_radius_px*.07)))
                rivers.add(key)
        if tile.has_river and not tile.river_edges:
            cx, cy = hex_center(coord,view)
            r = view.hex_radius_px
            draw.arc((cx-r*.25,cy-r*.12,cx+r*.25,cy+r*.12),20,160,fill=spec.river_rgb,width=1)
            draw.arc((cx-r*.18,cy+r*.06,cx+r*.18,cy+r*.26),200,340,fill=spec.river_rgb,width=1)
    for coord, tile in scene.tiles.items():
        _infrastructure(draw,coord,tile,scene)
    return image


def _tile_mask(scene: _Scene, *, visible_only: bool = False) -> Image.Image:
    """构造安全地块像素掩码，防止线段、纹理与焦点越过未探明区域。"""
    mask = Image.new("L", (scene.view.width_px,scene.view.height_px),0)
    draw = ImageDraw.Draw(mask)
    for coord, tile in scene.tiles.items():
        if not visible_only or tile.visibility == "VISIBLE":
            draw.polygon(hex_vertices(coord,scene.view),fill=255)
    return mask


def _path_lines(draw: ImageDraw.ImageDraw, scene: _Scene) -> None:
    """将有序节点以最近卷绕副本连线并绘方向箭头，遇净化断点绝不跨段连接。"""
    view = scene.view
    period_x = math.sqrt(3)*view.hex_radius_px*view.geometry.width
    period_y = 1.5*view.hex_radius_px*view.geometry.height
    xs = (-1,0,1) if view.geometry.is_wrap_x else (0,)
    ys = (-1,0,1) if view.geometry.is_wrap_y else (0,)
    width = max(2,int(view.hex_radius_px*.055))
    for path in scene.paths:
        for ca, cb in zip(path,path[1:]):
            a, original = hex_center(ca,view), hex_center(cb,view)
            if ca == cb:
                continue
            options = [(original[0]+dx*period_x,original[1]+dy*period_y) for dx in xs for dy in ys]
            b = min(options,key=lambda p: ((p[0]-a[0])**2+(p[1]-a[1])**2,p))
            length = math.hypot(b[0]-a[0],b[1]-a[1])
            if length < 1:
                continue
            ux, uy = (b[0]-a[0])/length,(b[1]-a[1])/length
            arrow = min(view.hex_radius_px*.25,length*.25)
            for dx in xs:
                for dy in ys:
                    start = a[0]+dx*period_x,a[1]+dy*period_y
                    end = b[0]+dx*period_x,b[1]+dy*period_y
                    draw.line((start,end),fill=(255,244,133,255),width=width)
                    tip = start[0]+(end[0]-start[0])*.72,start[1]+(end[1]-start[1])*.72
                    draw.polygon((tip,(tip[0]-ux*arrow-uy*arrow*.6,tip[1]-uy*arrow+ux*arrow*.6),
                                  (tip[0]-ux*arrow+uy*arrow*.6,tip[1]-uy*arrow-ux*arrow*.6)),fill=(255,244,133,255))


def _tactical_layer(image: Image.Image, layer: TacticalOverlayEnum, scene: _Scene) -> Image.Image:
    """绘显式威胁、射程、可达路径及控制区，并以实时可见像素遮罩裁剪。"""
    overlay = Image.new("RGBA",image.size,(0,0,0,0))
    draw = ImageDraw.Draw(overlay)
    view, r = scene.view, scene.view.hex_radius_px
    if layer is TacticalOverlayEnum.THREAT_AND_RANGE:
        for coord in scene.coords["threat_coords"]:
            draw.polygon(hex_vertices(coord,view),fill=(255,56,62,85))
        for coord in scene.coords["range_coords"]:
            points = hex_vertices(coord,view)
            draw.line((*points,points[0]),fill=(255,219,61,255),width=max(2,int(r*.07)))
    elif layer is TacticalOverlayEnum.MOVEMENT_AND_PATH:
        for coord in scene.coords["reachable_coords"]:
            draw.polygon(hex_vertices(coord,view),fill=(54,218,166,80))
        _path_lines(draw,scene)
    elif layer is TacticalOverlayEnum.ZOC_HIGHLIGHT:
        for coord in scene.coords["zoc_coords"]:
            # 仅在单格紧凑裁片内画斜线并掩码，避免每个 ZOC 都复制整幅画布。
            vertices = hex_vertices(coord,view)
            x0 = max(0,math.floor(min(point[0] for point in vertices)))
            y0 = max(0,math.floor(min(point[1] for point in vertices)))
            x1 = min(view.width_px,math.ceil(max(point[0] for point in vertices)) + 1)
            y1 = min(view.height_px,math.ceil(max(point[1] for point in vertices)) + 1)
            if x0 >= x1 or y0 >= y1:
                continue
            hatch = Image.new("RGBA",(x1-x0,y1-y0),(0,0,0,0))
            hd = ImageDraw.Draw(hatch)
            cx,cy = hex_center(coord,view)
            for offset in range(-2,3):
                hd.line(((cx-x0-r,cy-y0-r+offset*r*.4),(cx-x0+r,cy-y0+r+offset*r*.4)),
                        fill=(191,118,255,220),width=max(1,int(r*.035)))
            mask = Image.new("L",(x1-x0,y1-y0),0)
            ImageDraw.Draw(mask).polygon(tuple((px-x0,py-y0) for px,py in vertices),fill=255)
            hatch.putalpha(ImageChops.multiply(hatch.getchannel("A"),mask))
            overlay.alpha_composite(hatch,dest=(x0,y0))
    # 全部战术像素都限制在 VISIBLE 地块内，未知格不会被跨格线段着色。
    alpha = ImageChops.multiply(overlay.getchannel("A"),_tile_mask(scene,visible_only=True))
    overlay.putalpha(alpha)
    return Image.alpha_composite(image,overlay)


_FocusMasks = dict[Coord, tuple[tuple[int, int, int, int], Image.Image]]


def _focus_layer(scene: _Scene) -> tuple[Image.Image, _FocusMasks]:
    """逐靶标记录紧凑掩码，累加覆盖次数，区分同色靶线重叠和单独贡献的像素。"""
    view, r = scene.view, scene.view.hex_radius_px
    size = view.width_px, view.height_px
    counts = Image.new("L", size)
    scratch = Image.new("L", size)
    draw = ImageDraw.Draw(scratch)
    patches: _FocusMasks = {}
    for coord in scene.coords["focus_coords"]:
        cx, cy = hex_center(coord, view)
        # 复用画布坐标，避免离屏负坐标改为局部坐标后取整产生一像素偏移。
        x0, y0 = max(0, math.floor(cx - r) - 2), max(0, math.floor(cy - r) - 2)
        x1, y1 = min(size[0], math.ceil(cx + r) + 2), min(size[1], math.ceil(cy + r) + 2)
        box = x0, y0, x1, y1
        for factor in (.65, .8):
            d = r * factor
            draw.ellipse((cx - d, cy - d, cx + d, cy + d), outline=1, width=max(2, int(r * .055)))
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            draw.line(((cx + dx * r * .5, cy + dy * r * .5), (cx + dx * r * .9, cy + dy * r * .9)),
                      fill=1, width=max(1, int(r * .04)))
        mask = scratch.crop(box)
        scratch.paste(0, box)
        counts.paste(ImageChops.add(counts.crop(box), mask), box)
        patches[coord] = box, mask
    layer = Image.new("RGBA", size, (255, 246, 76, 0))
    visible = _tile_mask(scene, visible_only=True)
    layer.putalpha(ImageChops.multiply(counts.point(lambda n: 255 if n else 0), visible))
    unique = counts.point(lambda n: 255 if n == 1 else 0)
    for coord, (box, mask) in patches.items():
        patches[coord] = box, ImageChops.multiply(mask, unique.crop(box))
    return layer, patches


def _visible_focus(final: Image.Image, without: Image.Image, patches: _FocusMasks) -> tuple[Coord, ...]:
    """复用整层消融差分，只有经过迷雾、文字和边距覆盖仍改变最终 RGB 的独占笔画才算高亮。"""
    red, green, blue = ImageChops.difference(final, without).convert("RGB").split()
    changed = ImageChops.lighter(red, ImageChops.lighter(green, blue)).point(lambda n: 255 if n else 0)
    return tuple(coord for coord, (box, mask) in patches.items()
                 if ImageChops.multiply(changed.crop(box), mask).getbbox())


def _resource_yield_layer(image: Image.Image, layer: TacticalOverlayEnum, scene: _Scene) -> Image.Image:
    """按真实披露字段绘资源数量和六维 ASCII 产出，默认对象不作为测量结果。"""
    result = image.copy()
    draw, font = ImageDraw.Draw(result), _font(scene,small=True)
    r = scene.view.hex_radius_px
    for coord,tile in scene.tiles.items():
        cx,cy = hex_center(coord,scene.view)
        if layer is TacticalOverlayEnum.RESOURCE_MARKERS:
            if not tile.resource_type:
                continue
            text = scene.spec.resource_codes.get(tile.resource_type,scene.spec.resource_codes["UNKNOWN"])
            if tile.resource_count is not None and "resource_count" in tile.model_fields_set:
                text += f"{tile.resource_count}"
            _label(draw,(cx,cy-r*.48),text,font,(255,230,144))
        elif "yields" in tile.model_fields_set:
            values = [f"{code}{getattr(tile.yields,name)}" for name,code in scene.spec.yield_codes.items()
                      if name in tile.yields.model_fields_set]
            if not values:
                continue
            # 全景只排一行，局部两行保留六项披露，字号和密度不取决于经济标量。
            chunks = [values] if scene.view.is_full_overview else [values[:3],values[3:]]
            for index,chunk in enumerate(chunks):
                if chunk:
                    _label(draw,(cx,cy+r*(.26+index*.2))," ".join(chunk),font,(226,250,204))
    return Image.composite(result,image,_tile_mask(scene))


def _neighbors(coord: Coord) -> tuple[Coord, ...]:
    """按六条顶点边的顺序给出北上 odd-r 邻格，支持正确的国界比较。"""
    x,y = coord
    odd = y & 1
    return ((x+odd,y+1),(x+1,y),(x+odd,y-1),(x+odd-1,y-1),(x-1,y),(x+odd-1,y+1))


def _border_fog_layer(image: Image.Image, scene: _Scene) -> Image.Image:
    """缓存独立国界与灰色雾化遮罩，避免将前序可选层烘焙进本层而干扰贡献核验。"""
    result = Image.new("RGBA", image.size)
    mask = Image.new("L", image.size, 0)
    md = ImageDraw.Draw(mask)
    for coord, tile in scene.tiles.items():
        if tile.visibility == "REVEALED_FOG":
            md.polygon(hex_vertices(coord, scene.view), fill=255)
    style = scene.spec.fog_styles["REVEALED_FOG"]
    saturation = max(0.0, min(1.0, float(style["saturation_scale"])))
    brightness = max(0.0, min(1.0, float(style["brightness_scale"])))
    # 灰色半透明层保留底图纹理。其灰度依据固定底图，其他叠加层不会被复制进来。
    # 合成后底图颜色约为 brightness * (saturation * 原色 + (1-saturation) * 灰度)。
    opacity = 1.0 - brightness * saturation
    if opacity > 0:
        gray = ImageEnhance.Color(image).enhance(0)
        gray = ImageEnhance.Brightness(gray).enhance(brightness * (1.0-saturation) / opacity)
        alpha = round(opacity * 255)
        gray.putalpha(mask.point(tuple(round(value * alpha / 255) for value in range(256))))
        result = gray
    draw = ImageDraw.Draw(result)
    seen = set()
    for coord,tile in scene.tiles.items():
        if "owner_id" not in tile.model_fields_set or tile.owner_id < 0:
            continue
        vertices = hex_vertices(coord,scene.view)
        for index,neighbor in enumerate(_neighbors(coord)):
            canonical = normalize_coord(neighbor,scene.view.geometry)
            other = scene.tiles.get(canonical)
            if other is None or "owner_id" not in other.model_fields_set or other.owner_id == tile.owner_id:
                continue
            segment = (vertices[index],vertices[(index+1)%6])
            key = tuple(sorted(tuple(round(v,5) for v in p) for p in segment))
            if key not in seen:
                draw.line(segment,fill=(248,235,169),width=max(2,int(scene.view.hex_radius_px*.09)))
                seen.add(key)
    return result


def _overlap(a: tuple, b: tuple, pad: float = 2) -> bool:
    """判断带留白的文字或徽标包围盒是否相交，以支持可预测避让。"""
    return a[0] < b[2]+pad and a[2]+pad > b[0] and a[1] < b[3]+pad and a[3]+pad > b[1]


def _badge_shape(draw: ImageDraw.ImageDraw, box: tuple, shape: BadgeShapeEnum, fill: tuple, border: tuple, width: int) -> None:
    """按同源规范绘胶囊、菱形、星标、城标和盾徽五种可区分轮廓。"""
    x1,y1,x2,y2 = box
    cx,cy = (x1+x2)/2,(y1+y2)/2
    if shape is BadgeShapeEnum.ROUNDED_CAPSULE:
        draw.rounded_rectangle(box,radius=max(1,(y2-y1)/2),fill=fill,outline=border,width=width)
        return
    if shape is BadgeShapeEnum.DIAMOND:
        points = ((cx,y1),(x2,cy),(cx,y2),(x1,cy))
    elif shape is BadgeShapeEnum.STAR:
        points = tuple((cx+math.sin(i*math.pi/5)*(x2-x1)/2*(1 if i%2==0 else .6),
                        cy-math.cos(i*math.pi/5)*(y2-y1)/2*(1 if i%2==0 else .6)) for i in range(10))
    elif shape is BadgeShapeEnum.CITY_BANNER:
        points = ((x1,y2),(x1,y1),(x1+(x2-x1)*.2,y1),(x1+(x2-x1)*.2,y1+3),
                  (cx,y1+3),(cx,y1),(x2,y1),(x2,y2))
    else:
        points = ((x1,y1),(x2,y1),(x2,y1+(y2-y1)*.58),(cx,y2),(x1,y1+(y2-y1)*.58))
    draw.polygon(points,fill=fill)
    draw.line((*points,points[0]),fill=border,width=width,joint="curve")


def _health_bar(draw: ImageDraw.ImageDraw, bar: tuple[int, int, int, int], ratio: float) -> None:
    """按闭区间轨道的真实列数填充生命比例，零比例不会误画一列。"""
    left, top, right, bottom = bar
    draw.rectangle(bar, fill=(22, 22, 26))
    track_width = right - left + 1
    fill_cols = max(0, min(track_width, round(track_width * max(0.0, min(1.0, ratio)))))
    if fill_cols > 0:
        draw.rectangle((left, top, left + fill_cols - 1, bottom), fill=(81, 233, 111))


def _badge_layer(image: Image.Image, scene: _Scene) -> tuple[Image.Image, tuple[_BadgePatch, ...]]:
    """以紧凑裁片绘制徽标，保留固定布局供最终像素贡献裁剪使用。"""
    font = _font(scene)
    draw = ImageDraw.Draw(image)
    all_boxes: list[tuple] = []
    safe_mask, visible_mask = _tile_mask(scene), _tile_mask(scene,visible_only=True)
    patches: list[_BadgePatch] = []
    badge_layer = Image.new("RGBA", image.size)
    r = scene.view.hex_radius_px
    for entity in scene.entities:
        entry = entity.entry
        coord = entry.x,entry.y
        cx,cy = hex_center(coord,scene.view)
        # 明确按 is_combat 错位，不用兵种名猜测军民属性。
        if entry.entity_kind in _UNIT_KINDS:
            dx,dy = (-.27,-.25) if entity.is_combat else (.27,.26)
        else:
            dx,dy = 0,-.18
        point = cx+dx*r,cy+dy*r
        tb = _text_box(draw,entry.short_code,point,font)
        w,h = tb[2]-tb[0]+14,tb[3]-tb[1]+12
        if scene.spec.badge_styles[entry.entity_kind].shape in (BadgeShapeEnum.DIAMOND,BadgeShapeEnum.STAR):
            w,h = w*1.45,h*1.4
        # 先把候选框移入画布再检查碰撞，避免边缘钳制重新挤回上一枚徽标。
        positions = ((0,0),(0,1),(0,-1),(1,0),(-1,0),(1,1),(-1,-1),(1,-1),(-1,1))
        candidates = []
        for dx_slot,dy_slot in positions:
            px,py = point[0]+dx_slot*(w+5),point[1]+dy_slot*(h+10)
            x1,y1 = px-w/2,py-h/2
            x1 = max(scene.view.margin_left_px,min(x1,scene.view.width_px-scene.view.margin_right_px-w))
            y1 = max(scene.view.margin_top_px,min(y1,scene.view.height_px-scene.view.margin_bottom_px-h-5))
            candidate_box = (x1,y1,x1+w,y1+h)
            candidates.append(candidate_box)
            if not any(_overlap(candidate_box,old,4) for old in all_boxes):
                break
        box = candidates[-1]
        patch_left = max(0, math.floor(box[0]))
        patch_top = max(0, math.floor(box[1]))
        # 右下界采用 Pillow crop 的右开区间，并额外预留一列，避免奇数画布的
        # 半像素 box 经 round 后让血条轨道超出裁片。
        patch_right = min(image.width, math.ceil(box[2]) + 1)
        patch_bottom = min(image.height, math.ceil(box[3] + (7 if entity.health_ratio is not None else 2)))
        if patch_right <= patch_left or patch_bottom <= patch_top:
            continue
        candidate = Image.new("RGBA", (patch_right - patch_left, patch_bottom - patch_top))
        draw = ImageDraw.Draw(candidate)
        local_box = (box[0] - patch_left, box[1] - patch_top,
                     box[2] - patch_left, box[3] - patch_top)
        style = scene.spec.badge_styles[entry.entity_kind]
        _badge_shape(draw,local_box,style.shape,style.fill_rgb,style.border_rgb,2)
        draw.text(((local_box[0]+local_box[2])/2,(local_box[1]+local_box[3])/2),entry.short_code,font=font,anchor="mm",
                  fill=style.text_rgb,stroke_width=1,stroke_fill=style.outline_rgb)
        # 单位徽标只落在实时可见像素上，城市也不能覆盖未探明底色。
        mask = visible_mask if entry.entity_kind in _UNIT_KINDS else safe_mask
        local_mask = mask.crop((patch_left, patch_top, patch_right, patch_bottom))
        if entity.health_ratio is not None:
            # 只在裁片与安全地块遮罩均完整覆盖的轨道像素上画血条，避免
            # 实际可见轨道宽度与比例计算宽度不一致。
            # 按左右边界各自取整后形成半开区间，再转为闭区间绘制。这样
            # 奇数画布的半像素框仍保留两端各自的像素列，不会少列或多填。
            bar_left = max(0, min(candidate.width - 1, round(local_box[0])))
            bar_right = max(bar_left, min(candidate.width - 1, round(local_box[2]) - 1))
            bar_top = max(0, min(candidate.height - 1, round(local_box[3]) + 2))
            bar_bottom = max(bar_top, min(candidate.height - 1, bar_top + 3))
            mask_rows = [local_mask.crop((0, y, candidate.width, y + 1)).tobytes()
                         for y in range(bar_top, bar_bottom + 1)]
            valid = [all(row[x] > 0 for row in mask_rows) for x in range(bar_left, bar_right + 1)]
            runs: list[tuple[int, int]] = []
            start = None
            for offset, allowed in enumerate((*valid, False)):
                if allowed and start is None:
                    start = bar_left + offset
                elif not allowed and start is not None:
                    runs.append((start, bar_left + offset - 1))
                    start = None
            if runs:
                track_left, track_right = max(runs, key=lambda run: (run[1] - run[0], -run[0]))
                _health_bar(draw, (track_left, bar_top, track_right, bar_bottom), entity.health_ratio)
        candidate.putalpha(ImageChops.multiply(candidate.getchannel("A"), local_mask))
        bounds = candidate.getchannel("A").getbbox()
        if bounds is not None:
            all_boxes.append(box)
            patch = _BadgePatch(entity, candidate.crop(bounds), (patch_left + bounds[0], patch_top + bounds[1]))
            patches.append(patch)
            badge_layer.alpha_composite(patch.image, dest=patch.position)
    return badge_layer, tuple(patches)


def _cell_label_point(coord: Coord, view: ViewportTransform, occupied: Image.Image,
                      offsets: tuple[int, int, int, int]) -> tuple[int, int] | None:
    """先试原有锚点，再在所属格与内框的交集内寻找能放下整块描边的空位。"""
    # 先按底图的方式取整再平移，避免画布外的负坐标在局部栅格化时偏移一像素。
    vertices = [(int(x), int(y)) for x, y in hex_vertices(coord, view)]
    xs, ys = zip(*vertices)
    left, top, right, bottom = _interior(view)
    left, top = max(left, min(xs)), max(top, min(ys))
    right, bottom = min(right, max(xs) + 1), min(bottom, max(ys) + 1)
    dx, dy, x1, y1 = offsets
    width, height = x1 - dx, y1 - dy
    if right - left < width or bottom - top < height:
        return None

    blocked = Image.new("L", (right - left, bottom - top), 255)
    ImageDraw.Draw(blocked).polygon([(x - left, y - top) for x, y in vertices], fill=0)
    blocked = ImageChops.lighter(blocked, occupied.crop((left, top, right, bottom)))
    cx, cy = hex_center(coord, view)
    target_x = round(cx) + dx - left
    for shift in (.72, -.72, 0, .4, -.4):
        y = round(cy + view.hex_radius_px * shift) + dy - top
        if 0 <= target_x <= blocked.width - width and 0 <= y <= blocked.height - height:
            if not blocked.crop((target_x, y, target_x + width, y + height)).getbbox():
                return round(cx), top + y - dy

    # 以文字高度为窗口做列投影，只有整列无障碍才可用。按距格心的纵向距离
    # 逐行尝试，每行选横向最近的连续空段，避免在大格上逐像素试放矩形。
    target_y = round(cy) + dy - top
    for y in sorted(range(blocked.height - height + 1), key=lambda row: abs(row - target_y)):
        columns, _ = blocked.crop((0, y, blocked.width, y + height)).getprojection()
        starts = [max(run.start(), min(target_x, run.end() - width))
                  for run in re.finditer(b"\x00+", bytes(columns)) if run.end() - run.start() >= width]
        if starts:
            x = min(starts, key=lambda start: abs(start - target_x))
            return left + x - dx, top + y - dy
    return None


def _cell_labels(draw: ImageDraw.ImageDraw, scene: _Scene, font: ImageFont.FreeTypeFont,
                 patches: Sequence[_BadgePatch]) -> None:
    """以同一张占用图避开跨格徽标、血条及先前画出的坐标。"""
    view = scene.view
    occupied = Image.new("L", (view.width_px, view.height_px))

    def reserve(box: tuple[int, int, int, int]) -> None:
        """登记完整裁片或描边范围，四边保留两像素间距。"""
        x0, y0, x1, y1 = box
        occupied.paste(255, (x0 - 2, y0 - 2, x1 + 2, y1 + 2))

    for patch in patches:
        reserve(_patch_bbox(patch, occupied.size))
    for coord in scene.tiles:
        text = f"({coord[0]},{coord[1]})"
        offsets = draw.textbbox((0, 0), text, font=font, anchor="mm", stroke_width=1)
        point = _cell_label_point(coord, view, occupied, offsets)
        if point is not None:
            _label(draw, point, text, font, (234, 237, 241))
            x, y = point
            reserve((x + offsets[0], y + offsets[1], x + offsets[2], y + offsets[3]))


def _spatial_labels(image: Image.Image, scene: _Scene, patches: Sequence[_BadgePatch]) -> Image.Image:
    """绘局部格心坐标与画布边缘空间刻度，全部数字均为地图位置。"""
    result = image.copy()
    draw, font = ImageDraw.Draw(result),_font(scene,small=True)
    view,r = scene.view,scene.view.hex_radius_px
    if not view.is_full_overview and r >= 27:
        _cell_labels(draw, scene, font, patches)
    # 先恢复边距背景，再画边框和刻度，微型画布用整数界限避免反向矩形。
    left,top = int(view.margin_left_px),int(view.margin_top_px)
    right,bottom = view.width_px-1-left,view.height_px-1-top
    background = (*scene.spec.fog_styles["UNEXPLORED"]["rgb"],255)
    if top > 0:
        draw.rectangle((0,0,view.width_px-1,top-1),fill=background)
        draw.rectangle((0,bottom+1,view.width_px-1,view.height_px-1),fill=background)
    if left > 0:
        draw.rectangle((0,top,left-1,bottom),fill=background)
        draw.rectangle((right+1,top,view.width_px-1,bottom),fill=background)
    draw.rectangle((left,top,right,bottom),outline=(112,126,143),width=1)
    # 只取少量代表格，并用完整坐标对标注，避免全景刻度文字互相覆盖。
    cells = sorted(view.canonical_to_unwrapped,key=lambda c:(hex_center(c,view)[0],c))
    axis_boxes: list[tuple] = []
    if cells:
        indexes = sorted({0,len(cells)//4,len(cells)//2,3*len(cells)//4,len(cells)-1})
        for index in indexes:
            coord = cells[index]
            px,py = hex_center(coord,view)
            text = f"({coord[0]},{coord[1]})"
            for point in ((px,max(5,top/2)),(max(5,left/2),py)):
                tb = _text_box(draw,text,point,font)
                if (tb[0] >= 0 and tb[1] >= 0 and tb[2] < view.width_px and tb[3] < view.height_px
                        and not any(_overlap(tb,b,5) for b in axis_boxes)):
                    _label(draw,point,text,font,(207,218,232))
                    axis_boxes.append(tb)
    return result


def _compose(
    base: Image.Image, layers: dict[TacticalOverlayEnum, Image.Image], spatial: Image.Image,
    *, skip: TacticalOverlayEnum | None = None,
) -> Image.Image:
    """按缓存插入顺序合成最终画面，贡献核验只移除指定层且保持其余缓存不变。"""
    result = base.copy()
    for layer, image in layers.items():
        if layer is skip:
            continue
        result = Image.alpha_composite(result, image)
    return Image.alpha_composite(result, spatial)


def _patch_bbox(patch: _BadgePatch, size: tuple[int, int]) -> tuple[int, int, int, int]:
    """返回徽标裁片在画布中的闭开包围盒，供小窗口贡献比较复用。"""
    x, y = patch.position
    return x, y, min(size[0], x + patch.image.width), min(size[1], y + patch.image.height)


def _compose_badge_region(
    pre_badge: Image.Image, post_images: Sequence[Image.Image], patches: Sequence[_BadgePatch],
    active: set[int], bbox: tuple[int, int, int, int],
) -> Image.Image:
    """仅在紧凑徽标交叠窗口内按原顺序精确重建最终像素。"""
    x0, y0, x1, y1 = bbox
    result = pre_badge.crop(bbox)
    for index, patch in enumerate(patches):
        if index not in active:
            continue
        px0, py0, px1, py1 = _patch_bbox(patch, pre_badge.size)
        ix0, iy0, ix1, iy1 = max(x0, px0), max(y0, py0), min(x1, px1), min(y1, py1)
        if ix0 < ix1 and iy0 < iy1:
            local = patch.image.crop((ix0 - px0, iy0 - py0, ix1 - px0, iy1 - py0))
            result.alpha_composite(local, dest=(ix0 - x0, iy0 - y0))
    for layer in post_images:
        result = Image.alpha_composite(result, layer.crop(bbox))
    return result


def _minimal_badge_indices(
    final_image: Image.Image, without_badges: Image.Image, pre_badge: Image.Image,
    post_images: Sequence[Image.Image], patches: Sequence[_BadgePatch],
) -> set[int]:
    """逆序剔除冗余重叠徽标，确保每枚保留短码均有独立最终像素贡献。"""
    difference = ImageChops.difference(final_image, without_badges).convert("RGB").convert("L")
    active = set(range(len(patches)))
    # 用小型空间桶查找可能重叠的徽标，令常见互不相交布局保持近似线性。
    bucket_size = 64
    buckets: dict[tuple[int, int], set[int]] = {}
    bounds = [_patch_bbox(patch, final_image.size) for patch in patches]
    for index, (x0, y0, x1, y1) in enumerate(bounds):
        for by in range(y0 // bucket_size, (max(y0, y1 - 1)) // bucket_size + 1):
            for bx in range(x0 // bucket_size, (max(x0, x1 - 1)) // bucket_size + 1):
                buckets.setdefault((bx, by), set()).add(index)
    for index in range(len(patches) - 1, -1, -1):
        if index not in active:
            continue
        bbox = bounds[index]
        if difference.crop(bbox).getbbox() is None:
            active.remove(index)
            continue
        x0, y0, x1, y1 = bbox
        nearby: set[int] = set()
        for by in range(y0 // bucket_size, (max(y0, y1 - 1)) // bucket_size + 1):
            for bx in range(x0 // bucket_size, (max(x0, x1 - 1)) // bucket_size + 1):
                nearby.update(buckets.get((bx, by), ()))
        overlapping = {other for other in nearby if other != index and other in active
                       and x0 < bounds[other][2] and bounds[other][0] < x1
                       and y0 < bounds[other][3] and bounds[other][1] < y1}
        if not overlapping:
            continue
        without_index = active - {index}
        if (_compose_badge_region(pre_badge, post_images, patches, without_index, bbox).tobytes()
                == final_image.crop(bbox).tobytes()):
            active.remove(index)
    return active


def _unbadged_entries(scene: _Scene, spatial: Image.Image) -> tuple[ShortCodeEntryDTO, ...]:
    """未请求徽标时只发布仍有有效地块绘区的短码，排除被边框刻度占满的微型画布。"""
    uncovered = ImageChops.invert(spatial.getchannel("A"))
    available: set[Coord] = set()
    for coord in {(entity.entry.x, entity.entry.y) for entity in scene.entities}:
        mask = Image.new("L", spatial.size, 0)
        ImageDraw.Draw(mask).polygon(hex_vertices(coord, scene.view), fill=255)
        if ImageChops.multiply(mask, uncovered).getbbox() is not None:
            available.add(coord)
    return tuple(entity.entry for entity in scene.entities if (entity.entry.x, entity.entry.y) in available)


def _empty_reasons(overlay: TacticalOverlayInput) -> dict[TacticalOverlayEnum, str]:
    """区分未提供与明确空输入，过滤掉的战术事实统一使用无实体线索的安全说明。"""
    reasons = {
        TacticalOverlayEnum.RESOURCE_MARKERS: "当前安全视口无已揭示资源标记",
        TacticalOverlayEnum.YIELD_ICONS: "当前安全视口无实际披露的地块产出分项",
        TacticalOverlayEnum.BORDER_AND_FOG: "当前安全视口无可绘制的已知归属差或已探索迷雾",
        TacticalOverlayEnum.SHORT_CODE_BADGES: "当前安全视口无通过地块事实授权的短码徽标",
    }
    fields = {
        TacticalOverlayEnum.THREAT_AND_RANGE: ("threat_coords", "range_coords"),
        TacticalOverlayEnum.MOVEMENT_AND_PATH: ("reachable_coords", "path_coords"),
        TacticalOverlayEnum.ZOC_HIGHLIGHT: ("zoc_coords",),
        TacticalOverlayEnum.FOCUS_TARGETS: ("focus_coords", "focus_short_codes"),
    }
    for layer, names in fields.items():
        reasons[layer] = ("未提供对应战术叠加输入数据" if all(getattr(overlay, name) is None for name in names)
                          else "当前可见视口无可绘制的战术叠加数据（输入为空或未命中有效可见格）")
    return reasons


def render_map(
    tiles: Sequence[ExploredTileDTO], geometry: MapGeometry, viewport: MapViewportSpecDTO,
    short_codes: Sequence[ShortCodeEntryDTO], *, overlay_input: TacticalOverlayInput | None = None,
    spec: VisualSpec | None = None,
) -> RenderedMap:
    """净化授权事实并缓存八层，按最终像素贡献判定图层元数据，并在内存中编码 PNG。

    请求 `SHORT_CODE_BADGES` 徽标层时，按徽标对最终像素的贡献裁剪图例条目。
    未请求徽标层时，由 `_unbadged_entries` 发布可见视口内仍有有效地块绘区的条目。

    当前归属及兵种须与披露事实一致。接口没有玩家名册或历史升级绑定，单条无矛盾
    角色和格式合法的旧兵种由上游 StickyShortCodeResolver 保证其权威性。
    """
    if spec is not None and not isinstance(spec,VisualSpec):
        raise ValueError("spec 必须是 VisualSpec 或 None")
    if overlay_input is not None and not isinstance(overlay_input,TacticalOverlayInput):
        raise ValueError("overlay_input 必须是 TacticalOverlayInput 或 None")
    visual = get_visual_spec() if spec is None else replace(spec)
    overlay = TacticalOverlayInput() if overlay_input is None else replace(overlay_input)
    view,clean_tiles,initial_notes = _view_and_tiles(tiles,geometry,viewport)
    requested = tuple(layer for layer in TacticalOverlayEnum if layer in viewport.overlays)
    scene = _scene(view,visual,clean_tiles,short_codes,overlay,requested)
    base = _base_map(scene)
    transparent = Image.new("RGBA", base.size)
    layers: dict[TacticalOverlayEnum, Image.Image] = {}
    drawn,empty,notes = [],{},list(initial_notes)
    patches: tuple[_BadgePatch, ...] = ()
    focus_patches: _FocusMasks = {}
    focus_coords: tuple[Coord, ...] = ()
    order = (TacticalOverlayEnum.THREAT_AND_RANGE,TacticalOverlayEnum.MOVEMENT_AND_PATH,
             TacticalOverlayEnum.ZOC_HIGHLIGHT,TacticalOverlayEnum.RESOURCE_MARKERS,TacticalOverlayEnum.YIELD_ICONS,
             TacticalOverlayEnum.BORDER_AND_FOG,TacticalOverlayEnum.SHORT_CODE_BADGES,TacticalOverlayEnum.FOCUS_TARGETS)
    reasons = _empty_reasons(overlay)
    for layer in order:
        if layer not in requested:
            continue
        if layer in (TacticalOverlayEnum.RESOURCE_MARKERS,TacticalOverlayEnum.YIELD_ICONS):
            layers[layer] = _resource_yield_layer(transparent,layer,scene)
        elif layer is TacticalOverlayEnum.BORDER_AND_FOG:
            layers[layer] = _border_fog_layer(base,scene)
        elif layer is TacticalOverlayEnum.SHORT_CODE_BADGES:
            layers[layer],patches = _badge_layer(transparent,scene)
        elif layer is TacticalOverlayEnum.FOCUS_TARGETS:
            layers[layer], focus_patches = _focus_layer(scene)
        else:
            layers[layer] = _tactical_layer(transparent,layer,scene)
    spatial = _spatial_labels(transparent,scene,patches)
    image = _compose(base,layers,spatial)
    final_pixels = image.tobytes()
    for layer, cached in layers.items():
        without = _compose(base,layers,spatial,skip=layer)
        if without.tobytes() == final_pixels:
            empty[layer] = ("当前画布尺寸下该层被后续图层或边缘刻度完全覆盖"
                            if cached.getchannel("A").getbbox() is not None else reasons[layer])
        else:
            drawn.append(layer)
            if layer is TacticalOverlayEnum.FOCUS_TARGETS:
                focus_coords = _visible_focus(image, without, focus_patches)
    if TacticalOverlayEnum.SHORT_CODE_BADGES in requested:
        entries_list = []
        if TacticalOverlayEnum.SHORT_CODE_BADGES in drawn:
            without_badges = _compose(base,layers,spatial,skip=TacticalOverlayEnum.SHORT_CODE_BADGES)
            badge_order = tuple(layers)
            badge_index = badge_order.index(TacticalOverlayEnum.SHORT_CODE_BADGES)
            before = {key: value for key, value in layers.items() if badge_order.index(key) < badge_index}
            after = tuple(value for key, value in layers.items() if badge_order.index(key) > badge_index) + (spatial,)
            pre_badge = _compose(base, before, transparent)
            visible_indexes = _minimal_badge_indices(image, without_badges, pre_badge, after, patches)
            entries_list.extend(patch.entity.entry for index, patch in enumerate(patches) if index in visible_indexes)
            # 移除无独立贡献的重叠徽标，并重建缓存层。逆序裁剪只删除固定布局
            # 下移除后最终像素完全不变的项，因此最终 PNG 与初始合成保持逐像素一致。
            if len(visible_indexes) != len(patches):
                rebuilt = Image.new("RGBA", base.size)
                for index, patch in enumerate(patches):
                    if index in visible_indexes:
                        rebuilt.alpha_composite(patch.image, dest=patch.position)
                layers[TacticalOverlayEnum.SHORT_CODE_BADGES] = rebuilt
                if _compose(base, layers, spatial).tobytes() != final_pixels:
                    raise ValueError("徽标贡献裁剪改变了最终像素")
        entries = tuple(entries_list)
        if any(entry.entity_kind in _UNIT_KINDS for entry in entries):
            notes.append("地块单位摘要未披露生命上限，未绘制单位比例血条")
    else:
        entries = _unbadged_entries(scene,spatial)
    highlighted = set(focus_coords)
    focus_codes = {entry.short_code for entry in entries if (entry.x, entry.y) in highlighted}
    bounds, rects = _rendered_extent(view)
    metadata = RenderedViewMetadata(
        is_full_overview=view.is_full_overview,center=view.center,radius=view.radius,zoom_scale=view.zoom_scale,
        width_px=view.width_px,height_px=view.height_px,unwrapped_bounds=bounds,
        canonical_rects=rects,requested_overlays=requested,
        drawn_overlays=tuple(layer for layer in TacticalOverlayEnum if layer in drawn),empty_overlays=empty,
        visible_short_codes=entries,
        focus_coords=focus_coords,
        focus_short_codes=tuple(code for code in scene.focus_codes if code in focus_codes),
        missing_data_notes=tuple(notes),is_wrap_x=view.geometry.is_wrap_x,is_wrap_y=view.geometry.is_wrap_y,
        spec_version=visual.version,
    )
    buffer = BytesIO()
    image.save(buffer,format="PNG",optimize=False,compress_level=9)
    return RenderedMap(buffer.getvalue(),metadata,entries)

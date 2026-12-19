"""维护态势图的不可变视觉规范，并生成同源静态图例与单图动态说明。

本模块只处理纯数据。视野过滤由调用方完成，元数据额外阻断越权焦点短码，
避免提示词重新披露已经从图像中移除的单位。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
import math
from types import MappingProxyType
import unicodedata

from civ5_agent_console.schemas.orchestrator import (
    ShortCodeEntityKindEnum,
    ShortCodeEntryDTO,
    TacticalOverlayEnum,
)

from .hex_geometry import Coord, Rect


VISUAL_SPEC_VERSION: str = "m4-pkg1-s2-visual-spec-v1"

__all__ = (
    "VISUAL_SPEC_VERSION", "BadgeShapeEnum", "BadgeStyle", "VisualSpec",
    "RenderedViewMetadata", "get_visual_spec", "build_static_legend_prompt",
    "build_dynamic_view_description",
)


def _text(value: object, name: str) -> str:
    """拒绝空白或非字符串字段，保留原文本供稳定序列化。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 必须是非空字符串")
    return value


def _required_clean_text(value: object, name: str) -> str:
    """校验并保存清洗后的动态文本，确保展示时仍有内容。"""
    cleaned = _clean(_text(value, name))
    if not cleaned:
        raise ValueError(f"{name} 清洗后不能为空")
    return cleaned


def _sequence(value: object, name: str) -> tuple:
    """复制有序序列并拒绝无序集合和字符串，确保输出可复现。"""
    if not isinstance(value, (tuple, list)):
        raise ValueError(f"{name} 必须是 tuple 或 list")
    return tuple(value)


def _integer(value: object, name: str, minimum: int | None = None) -> int:
    """校验严格整数及可选下界，防止布尔值混入坐标或尺寸。"""
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError(f"{name} 必须是符合下界的整数且不能是 bool")
    return value


def _coord(value: object, name: str) -> Coord:
    """复制并校验整数坐标，隔离调用方列表的后续变更。"""
    items = _sequence(value, name)
    if len(items) != 2:
        raise ValueError(f"{name} 必须包含两个整数")
    return (_integer(items[0], name), _integer(items[1], name))


def _rect(value: object, name: str) -> Rect:
    """校验闭区间矩形，拒绝反向端点与非整数。"""
    items = _sequence(value, name)
    if len(items) != 4:
        raise ValueError(f"{name} 必须包含四个整数")
    result = tuple(_integer(item, name) for item in items)
    if result[0] > result[2] or result[1] > result[3]:
        raise ValueError(f"{name} 必须满足 x1 <= x2 且 y1 <= y2")
    return result


def _rgb(value: object, name: str) -> tuple[int, int, int]:
    """冻结并校验 RGB 三通道，供规范与渲染器共享。"""
    items = _sequence(value, name)
    if len(items) != 3 or any(type(v) is not int or not 0 <= v <= 255 for v in items):
        raise ValueError(f"{name} 必须是三个 0 至 255 的整数")
    return items


def _mapping(value: object, name: str) -> dict:
    """复制映射，避免只读代理仍引用调用方的可变原字典。"""
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} 必须是映射")
    return dict(value)


def _overlays(value: object, name: str) -> tuple[TacticalOverlayEnum, ...]:
    """校验图层枚举和重复项，拒绝字符串冒充已验证的图层。"""
    result = _sequence(value, name)
    if any(not isinstance(item, TacticalOverlayEnum) for item in result):
        raise ValueError(f"{name} 只接受 TacticalOverlayEnum")
    if len(set(result)) != len(result):
        raise ValueError(f"{name} 不允许重复图层")
    return result


def _freeze_style(value: object) -> object:
    """递归复制样式的基本数据，向渲染器提供可直接使用的颜色、线型和雾化参数。"""
    if isinstance(value, Mapping):
        return MappingProxyType({_text(key, "样式键"): _freeze_style(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_style(item) for item in value)
    if type(value) in (str, int, bool) or (type(value) is float and math.isfinite(value)):
        return value
    raise ValueError("样式只接受有限基本数值、字符串、有序序列及映射")


class BadgeShapeEnum(str, Enum):
    """定义五类可区分的徽标轮廓，使形状与颜色同时表达阵营和实体类别。"""

    ROUNDED_CAPSULE = "ROUNDED_CAPSULE"
    DIAMOND = "DIAMOND"
    STAR = "STAR"
    CITY_BANNER = "CITY_BANNER"
    SHIELD = "SHIELD"


@dataclass(frozen=True)
class BadgeStyle:
    """保存单类徽标的几何、颜色、锚点与语义编码，阻止图文规则分叉。"""

    kind: ShortCodeEntityKindEnum
    code_prefix: str
    shape: BadgeShapeEnum
    shape_desc: str
    color_desc: str
    fill_rgb: tuple[int, int, int]
    border_rgb: tuple[int, int, int]
    text_rgb: tuple[int, int, int]
    outline_rgb: tuple[int, int, int]
    anchor: str
    entity_id_rule: str

    def __post_init__(self) -> None:
        """校验枚举与文本并复制颜色元组，保证徽标内部没有可变容器。"""
        if not isinstance(self.kind, ShortCodeEntityKindEnum) or not isinstance(self.shape, BadgeShapeEnum):
            raise ValueError("徽标类别与形状必须使用对应枚举")
        expected = dict(zip(ShortCodeEntityKindEnum, ("U", "E", "C", "X", "S")))
        if self.code_prefix != expected[self.kind]:
            raise ValueError("徽标前缀与实体类别不一致")
        for name in ("shape_desc", "color_desc", "anchor", "entity_id_rule"):
            _text(getattr(self, name), name)
        for name in ("fill_rgb", "border_rgb", "text_rgb", "outline_rgb"):
            object.__setattr__(self, name, _rgb(getattr(self, name), name))


@dataclass(frozen=True)
class VisualSpec:
    """集中保存渲染与静态图例共享的深度不可变规范，所有映射均为独立只读快照。"""

    version: str
    coordinate_system_rule: str
    terrain_palette: Mapping[str, tuple[int, int, int]]
    terrain_descriptions: Mapping[str, str]
    feature_palette: Mapping[str, tuple[int, int, int]]
    feature_descriptions: Mapping[str, str]
    river_rgb: tuple[int, int, int]
    river_rule: str
    road_styles: Mapping[str, Mapping[str, object]]
    fog_styles: Mapping[str, Mapping[str, object]]
    badge_styles: Mapping[ShortCodeEntityKindEnum, BadgeStyle]
    city_state_trait_codes: Mapping[str, str]
    resource_codes: Mapping[str, str]
    yield_codes: Mapping[str, str]
    marker_symbols: Mapping[str, str]
    overlay_descriptions: Mapping[TacticalOverlayEnum, str]
    draw_order: tuple[str, ...]
    overview_density_rule: str
    local_density_rule: str

    def __post_init__(self) -> None:
        """逐字段冻结并校验完整类别表，确保公开构造也满足深度不可变约束。"""
        if self.version != VISUAL_SPEC_VERSION:
            raise ValueError("视觉规范版本必须等于 VISUAL_SPEC_VERSION")
        for name in ("version", "coordinate_system_rule", "river_rule", "overview_density_rule", "local_density_rule"):
            _text(getattr(self, name), name)
        object.__setattr__(self, "river_rgb", _rgb(self.river_rgb, "river_rgb"))
        for name in ("terrain_palette", "feature_palette"):
            palette = _mapping(getattr(self, name), name)
            object.__setattr__(self, name, MappingProxyType({
                _text(key, name): _rgb(value, name) for key, value in palette.items()
            }))
        for name in ("terrain_descriptions", "feature_descriptions",
                     "city_state_trait_codes", "resource_codes", "yield_codes", "marker_symbols"):
            values = _mapping(getattr(self, name), name)
            object.__setattr__(self, name, MappingProxyType({
                _text(key, name): _text(value, name) for key, value in values.items()
            }))
        for name in ("road_styles", "fog_styles"):
            styles = _mapping(getattr(self, name), name)
            for style in styles.values():
                _text(_mapping(style, name).get("description"), name)
            object.__setattr__(self, name, _freeze_style(styles))
        for palette, descriptions in ((self.terrain_palette, self.terrain_descriptions),
                                      (self.feature_palette, self.feature_descriptions)):
            if set(palette) != set(descriptions):
                raise ValueError("色表与说明必须具有相同键")
        badges = _mapping(self.badge_styles, "badge_styles")
        if (set(badges) != set(ShortCodeEntityKindEnum)
                or any(not isinstance(k, ShortCodeEntityKindEnum) or not isinstance(v, BadgeStyle)
                       or v.kind is not k for k, v in badges.items())):
            raise ValueError("徽标必须完整覆盖五类实体且键值类别一致")
        object.__setattr__(self, "badge_styles", MappingProxyType(badges))
        overlays = _mapping(self.overlay_descriptions, "overlay_descriptions")
        if set(overlays) != set(TacticalOverlayEnum) or any(not isinstance(k, TacticalOverlayEnum) for k in overlays):
            raise ValueError("图层说明必须完整覆盖八类枚举")
        object.__setattr__(self, "overlay_descriptions", MappingProxyType({
            key: _text(value, "overlay_descriptions") for key, value in overlays.items()
        }))
        if set(self.city_state_trait_codes) != {"CUL", "MIL", "MAR", "MER", "REL", "UNK"}:
            raise ValueError("城邦类型必须完整覆盖六种短码")
        if tuple(self.yield_codes.items()) != (
            ("food", "F"), ("production", "P"), ("gold", "G"),
            ("science", "S"), ("culture", "C"), ("faith", "R"),
        ):
            raise ValueError("产出简码及声明顺序必须固定")
        if any(not code.isascii() for code in self.resource_codes.values()) or self.resource_codes.get("UNKNOWN") != "?":
            raise ValueError("资源简码必须为 ASCII 且未知统一使用 ?")
        order = _sequence(self.draw_order, "draw_order")
        for item in order:
            _text(item, "draw_order")
        object.__setattr__(self, "draw_order", order)


@dataclass(frozen=True)
class RenderedViewMetadata:
    """记录单图真实视口与安全筛选后的实体，并强制校验图层三态与焦点授权。"""

    is_full_overview: bool
    center: Coord
    radius: int
    zoom_scale: float
    width_px: int
    height_px: int
    unwrapped_bounds: Rect
    canonical_rects: tuple[Rect, ...]
    requested_overlays: tuple[TacticalOverlayEnum, ...]
    drawn_overlays: tuple[TacticalOverlayEnum, ...]
    empty_overlays: Mapping[TacticalOverlayEnum, str]
    visible_short_codes: tuple[ShortCodeEntryDTO, ...]
    unrequested_overlays: tuple[TacticalOverlayEnum, ...] | None = None
    focus_coords: tuple[Coord, ...] = ()
    focus_short_codes: tuple[str, ...] = ()
    missing_data_notes: tuple[str, ...] = ()
    is_wrap_x: bool = False
    is_wrap_y: bool = False
    spec_version: str = VISUAL_SPEC_VERSION

    def __post_init__(self) -> None:
        """复制容器和标准短码 DTO，并校验数值、图层三态、焦点白名单与动态文本。"""
        for name in ("is_full_overview", "is_wrap_x", "is_wrap_y"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"{name} 必须为 bool")
        for name, minimum in (("radius", 0), ("width_px", 1), ("height_px", 1)):
            _integer(getattr(self, name), name, minimum)
        if (type(self.zoom_scale) not in (int, float) or self.zoom_scale <= 0):
            raise ValueError("zoom_scale 必须为正有限数且不能是 bool")
        try:
            zoom = float(self.zoom_scale)
        except (ValueError, OverflowError) as exc:
            raise ValueError("zoom_scale 必须为正有限数") from exc
        if not math.isfinite(zoom):
            raise ValueError("zoom_scale 必须为正有限数")
        object.__setattr__(self, "zoom_scale", zoom)
        _text(self.spec_version, "spec_version")
        object.__setattr__(self, "center", _coord(self.center, "center"))
        object.__setattr__(self, "unwrapped_bounds", _rect(self.unwrapped_bounds, "unwrapped_bounds"))
        object.__setattr__(self, "canonical_rects", tuple(
            _rect(item, "canonical_rects") for item in _sequence(self.canonical_rects, "canonical_rects")
        ))
        requested = _overlays(self.requested_overlays, "requested_overlays")
        drawn = _overlays(self.drawn_overlays, "drawn_overlays")
        unrequested = (
            tuple(item for item in TacticalOverlayEnum if item not in requested)
            if self.unrequested_overlays is None else _overlays(self.unrequested_overlays, "unrequested_overlays")
        )
        empty = _mapping(self.empty_overlays, "empty_overlays")
        for layer, reason in empty.items():
            if not isinstance(layer, TacticalOverlayEnum):
                raise ValueError("空层键必须为 TacticalOverlayEnum")
            empty[layer] = _required_clean_text(reason, "empty_overlays 原因")
        if (set(drawn) & set(empty) or set(drawn) | set(empty) != set(requested)
                or set(requested) & set(unrequested)
                or set(requested) | set(unrequested) != set(TacticalOverlayEnum)):
            raise ValueError("图层三态必须完备且互斥")
        for name, value in (("requested_overlays", requested), ("drawn_overlays", drawn),
                            ("unrequested_overlays", unrequested)):
            object.__setattr__(self, name, value)
        object.__setattr__(self, "empty_overlays", MappingProxyType(empty))
        entries = []
        seen = set()
        for entry in _sequence(self.visible_short_codes, "visible_short_codes"):
            if type(entry) is not ShortCodeEntryDTO:
                raise ValueError("visible_short_codes 只接受 ShortCodeEntryDTO")
            # 重新校验并复制标准 DTO，隔离源对象变更并保留 JSON 往返的值相等语义。
            snapshot = ShortCodeEntryDTO.model_validate(entry.model_dump())
            code = _text(snapshot.short_code, "short_code").strip().upper()
            if code in seen:
                raise ValueError("visible_short_codes 不允许重复短码")
            seen.add(code)
            entries.append(snapshot)
        object.__setattr__(self, "visible_short_codes", tuple(entries))
        focus = tuple(_text(code, "focus_short_codes").strip().upper()
                      for code in _sequence(self.focus_short_codes, "focus_short_codes"))
        if any(code not in seen for code in focus):
            raise ValueError("焦点短码必须存在于 visible_short_codes 白名单")
        object.__setattr__(self, "focus_short_codes", focus)
        object.__setattr__(self, "focus_coords", tuple(
            _coord(coord, "focus_coords") for coord in _sequence(self.focus_coords, "focus_coords")
        ))
        object.__setattr__(self, "missing_data_notes", tuple(
            _required_clean_text(note, "missing_data_notes 备注")
            for note in _sequence(self.missing_data_notes, "missing_data_notes")
        ))


def _make_visual_spec() -> VisualSpec:
    """集中构建唯一默认规范，所有读图文字均从该结构派生。"""
    unit_rule = ("owner_id:raw_id:Type，兵种仅去一个前导 UNIT_，保留类型内部下划线；"
                 "升级当回合 owner_id:raw_id:OldType->NewType，次回合收敛为 owner_id:raw_id:NewType")
    city_rule = "owner_id:city_id(人口)，未知人口用 owner_id:city_id(?)，不得将默认 0 当作实测人口"
    state_rule = "CUL/MIL/MAR/MER/REL/UNK:城邦ID(人口)，未知人口用 (?)，不与敌城 X* 重复编双号"
    anchor = "格心中心定位；同格军用单位向左上、民用单位向右下错位，按文字包围盒避让"
    badge_rows = (
        (ShortCodeEntityKindEnum.OUR_UNIT, "U", BadgeShapeEnum.ROUNDED_CAPSULE, "圆角胶囊", "蓝底青边白字", (30, 91, 177), (62, 224, 239), unit_rule),
        (ShortCodeEntityKindEnum.ENEMY_UNIT, "E", BadgeShapeEnum.DIAMOND, "菱形/尖角", "鲜红底亮边白字", (229, 39, 47), (255, 184, 166), unit_rule),
        (ShortCodeEntityKindEnum.OUR_CITY, "C", BadgeShapeEnum.STAR, "星标", "深蓝底金边白字", (24, 48, 104), (255, 210, 63), city_rule),
        (ShortCodeEntityKindEnum.ENEMY_CITY, "X", BadgeShapeEnum.CITY_BANNER, "城标", "红底黑框白字", (185, 38, 45), (10, 10, 14), city_rule),
        (ShortCodeEntityKindEnum.CITY_STATE, "S", BadgeShapeEnum.SHIELD, "盾徽", "紫底绿边白字", (116, 57, 157), (92, 225, 132), state_rule),
    )
    badges = {
        kind: BadgeStyle(kind, prefix, shape, desc, colors, fill, border, (255, 255, 255),
                         (12, 14, 20), anchor, rule)
        for kind, prefix, shape, desc, colors, fill, border, rule in badge_rows
    }
    terrain = {
        "TERRAIN_OCEAN": ((22, 49, 103), "深蓝海洋"),
        "TERRAIN_COAST": ((72, 155, 201), "浅蓝近海"),
        "TERRAIN_GRASS": ((99, 159, 83), "绿色草原"),
        "TERRAIN_PLAINS": ((183, 158, 92), "黄褐平原"),
        "TERRAIN_DESERT": ((222, 194, 122), "沙黄沙漠"),
        "TERRAIN_TUNDRA": ((176, 182, 176), "灰白冻土"),
        "TERRAIN_SNOW": ((232, 239, 244), "近白雪地"),
        "UNKNOWN": ((127, 127, 127), "未知中性灰"),
    }
    features = {
        "FEATURE_FOREST": ((32, 87, 48), "林地深绿纹理"),
        "FEATURE_JUNGLE": ((24, 74, 41), "丛林深绿密纹"),
        "HILLS": ((116, 99, 72), "丘陵折线"),
        "MOUNTAIN": ((245, 245, 240), "山地白峰"),
        "FEATURE_MARSH": ((79, 122, 111), "沼泽水草纹理"),
        "FEATURE_OASIS": ((72, 181, 178), "绿洲水点"),
        "FEATURE_ICE": ((205, 239, 247), "冰层浅青碎纹"),
        "FEATURE_FLOOD_PLAINS": ((121, 162, 95), "冲积平原浅绿纹理"),
        "FEATURE_FALLOUT": ((157, 166, 54), "辐射污染黄绿斑纹"),
        "UNKNOWN": ((127, 127, 127), "未知地貌中性灰"),
    }
    resources = {
        "IRON": "Fe", "HORSE": "Ho", "COAL": "Co", "OIL": "Oil", "ALUMINUM": "Al", "URANIUM": "Ur",
        "GOLD": "Au", "SILVER": "Ag", "GEMS": "Gem", "MARBLE": "Mrb", "IVORY": "Iv",
        "PEARLS": "Prl", "WHALE": "Wh", "COTTON": "Cot", "DYES": "Dye", "FURS": "Fur",
        "INCENSE": "Inc", "SILK": "Slk", "SPICES": "Spc", "SUGAR": "Sug", "WINE": "Win",
        "COPPER": "Cu", "SALT": "Salt", "CITRUS": "Cit", "TRUFFLES": "Trf", "CRAB": "Crb",
        "COCOA": "Coc", "JEWELRY": "Jwl", "PORCELAIN": "Por",
        "WHEAT": "Wht", "RICE": "Ric", "MAIZE": "Mai", "COW": "Cow", "SHEEP": "Shp",
        "DEER": "Deer", "FISH": "Fish", "BANANA": "Ban", "BISON": "Bis", "STONE": "Stn",
    }
    return VisualSpec(
        version=VISUAL_SPEC_VERSION,
        coordinate_system_rule="北上；odd-r 奇数行向东偏半格，y=0 最南，向北递增，屏幕 Y 轴反向；画布边缘 (x,y) 空间刻度，零全局数值 HUD，无顶部或底部经济状态栏",
        terrain_palette={k: v[0] for k, v in terrain.items()},
        terrain_descriptions={k: v[1] for k, v in terrain.items()},
        feature_palette={k: v[0] for k, v in features.items()},
        feature_descriptions={k: v[1] for k, v in features.items()},
        river_rgb=(49, 204, 222),
        river_rule="青蓝规范 E/SE/SW 三边河流，每条边只绘一次；仅有 has_river=True 且无具体河边时绘温和无方向水纹，不臆造方向",
        road_styles={
            "ROAD": {"description": "浅褐道路单线", "rgb": (190, 157, 113), "line_count": 1},
            "RAILROAD": {"description": "深灰双线铁路", "rgb": (65, 69, 75), "line_count": 2},
            "PILLAGED": {"description": "破损道路或铁路用断线", "dash_pattern": (4, 3)},
        },
        fog_styles={
            "REVEALED_FOG": {"description": "已探明迷雾降饱和加暗", "saturation_scale": 0.35, "brightness_scale": 0.55},
            "UNEXPLORED": {"description": "未探明用深色留空", "rgb": (22, 25, 33)},
            "SAFETY": {"description": "关闭 BORDER_AND_FOG 仍强制安全过滤，绝不绘 REVEALED_FOG 隐藏单位、旧短码、血条或可反推隐藏单位的焦点", "always_hide_fog_units": True},
        },
        badge_styles=badges,
        city_state_trait_codes={"CUL": "文化型", "MIL": "军事型", "MAR": "航海型", "MER": "商业型", "REL": "宗教型", "UNK": "未知类型"},
        resource_codes={**{f"RESOURCE_{key}": value for key, value in resources.items()}, "UNKNOWN": "?"},
        yield_codes={"food": "F", "production": "P", "gold": "G", "science": "S", "culture": "C", "faith": "R"},
        marker_symbols={"focus": "靶圈", "path": "有序路径方向线", "unknown": "?",
                        "health": "已知当前生命值和上限才绘简洁血条，比例为当前值/上限并限制在 0 至 1；未知不绘",
                        "stacking": anchor},
        overlay_descriptions={
            TacticalOverlayEnum.SHORT_CODE_BADGES: "仅以已授权短码、可见叠栈与城市事实关联绘五类徽标，已知血量才绘血条",
            TacticalOverlayEnum.THREAT_AND_RANGE: "仅以显式威胁格和射程集合绘透明威胁填色与射程轮廓，禁止由隐藏兵力外推",
            TacticalOverlayEnum.MOVEMENT_AND_PATH: "仅以显式可达格与有序路径绘可达填色和方向线，接缝用最近副本，禁止自行寻路",
            TacticalOverlayEnum.ZOC_HIGHLIGHT: "仅以显式控制区格集合绘独立纹理，邻格不默认视为控制区",
            TacticalOverlayEnum.RESOURCE_MARKERS: "仅以已揭示 resource_type 与已知 resource_count 绘资源简码和可用数量，禁止补全未揭示资源",
            TacticalOverlayEnum.YIELD_ICONS: "仅以实际披露的 yields 分项绘 ASCII 简码，缺省对象不充当实测",
            TacticalOverlayEnum.BORDER_AND_FOG: "仅以已揭示 owner_id、相邻归属与 visibility 绘边界和雾化；关闭只影响视觉样式，安全隔离始终生效",
            TacticalOverlayEnum.FOCUS_TARGETS: "仅以明示坐标或当前可见短码对应目标绘靶圈，裁至窗口，隐藏或无效引用不回显",
        },
        draw_order=("地形", "地貌", "规范 E/SE/SW 河边", "改良与道路", "战术填色/路径/资源产出",
                    "边界与迷雾安全遮罩", "五类徽标/简洁血条/军民错位", "画布边缘 (x, y) 空间刻度"),
        overview_density_rule="全景自适应容纳全部已探明地块，精简次要标签，优先可辨轮廓、短码与边缘刻度",
        local_density_rule="局部按中心与半径放大，显示格心坐标、已知血条及所选叠加层，按文字包围盒避让，防止遮挡与越界",
    )


_VISUAL_SPEC = _make_visual_spec()


def get_visual_spec() -> VisualSpec:
    """返回全局只读规范单例，使图像与读图提示共享同一套视觉定义。"""
    return _VISUAL_SPEC


def build_static_legend_prompt() -> str:
    """按固定声明顺序与换行生成静态图例，使跨局、跨回合与跨视口字节稳定。"""
    spec = get_visual_spec()
    lines = [f"态势图静态图例 {spec.version}", spec.coordinate_system_rule, "地形与地貌"]
    for palette, descriptions in ((spec.terrain_palette, spec.terrain_descriptions),
                                  (spec.feature_palette, spec.feature_descriptions)):
        lines.extend(f"{key} {descriptions[key]} RGB {rgb}" for key, rgb in palette.items())
    lines.append(f"{spec.river_rule}，RGB {spec.river_rgb}")
    for styles in (spec.road_styles, spec.fog_styles):
        for key, style in styles.items():
            lines.append(f"{key} {style['description']} " + "，".join(
                f"{name}={value}" for name, value in style.items() if name != "description"
            ))
    lines.append("五类徽标与 entity_id 语义编码")
    for kind in ShortCodeEntityKindEnum:
        badge = spec.badge_styles[kind]
        lines.append(f"{kind.value} {badge.code_prefix}* {badge.shape_desc}，{badge.color_desc}，"
                     f"填充 RGB {badge.fill_rgb}，边框 {badge.border_rgb}，文字 {badge.text_rgb}，轮廓 {badge.outline_rgb}；"
                     f"{badge.anchor}；entity_id {badge.entity_id_rule}")
    lines.append("城邦类型 " + " / ".join(f"{code} {desc}" for code, desc in spec.city_state_trait_codes.items()))
    lines.append("资源简码 " + " / ".join(f"{key}={code}" for key, code in spec.resource_codes.items()))
    lines.append("产出简码 " + " / ".join(f"{key}={code}" for key, code in spec.yield_codes.items()))
    lines.extend(f"{key} {value}" for key, value in spec.marker_symbols.items())
    lines.extend((spec.overview_density_rule, spec.local_density_rule, "绘制顺序 " + " → ".join(spec.draw_order), "可选图层"))
    lines.extend(f"{layer.value} {spec.overlay_descriptions[layer]}" for layer in TacticalOverlayEnum)
    return "\n".join(lines)


def _clean(value: str) -> str:
    """保留词间空格并清除控制符，防止动态文本干扰分栏和显示顺序。"""
    characters = []
    for char in value:
        if char.isspace():
            characters.append(" ")
        elif char in "|｜":
            characters.append("／")
        elif unicodedata.category(char) not in {"Cc", "Cf"}:
            characters.append(char)
    return " ".join("".join(characters).split())


def _entry_order(entry: ShortCodeEntryDTO) -> tuple:
    """按实体枚举、短码自然数和内容稳定排序，避免输入容器顺序改变动态说明。"""
    code = entry.short_code.strip().upper()
    suffix = code[1:]
    return (tuple(ShortCodeEntityKindEnum).index(entry.entity_kind),
            int(suffix) if suffix.isascii() and suffix.isdigit() else -1,
            code, entry.entity_id, entry.x if entry.x is not None else -1,
            entry.y if entry.y is not None else -1, entry.display_name)


def build_dynamic_view_description(view: RenderedViewMetadata) -> str:
    """仅从单图元数据生成动态说明，区分图层三态且只回显白名单内的局部实体。"""
    if not isinstance(view, RenderedViewMetadata):
        raise ValueError("view 必须为 RenderedViewMetadata")
    requested = set(view.requested_overlays)
    lines = [
        f"单图动态说明 {'全景' if view.is_full_overview else '局部'}，中心 {view.center}，半径 {view.radius}，"
        f"缩放 {view.zoom_scale:g}，画布 {view.width_px}x{view.height_px} 像素，规范 {_clean(view.spec_version)}",
        f"展开坐标区间 {view.unwrapped_bounds}",
        f"归一化合法区间 {list(view.canonical_rects)}",
        f"卷绕状态 X={'开启' if view.is_wrap_x else '关闭'}，Y={'开启' if view.is_wrap_y else '关闭'}；"
        f"{'跨接缝拆为多段' if len(view.canonical_rects) > 1 else '未跨接缝拆段'}",
        "已绘制 " + ("、".join(layer.value for layer in TacticalOverlayEnum if layer in view.drawn_overlays) or "无"),
        "已请求但空层 " + ("；".join(f"{layer.value}（{_clean(view.empty_overlays[layer]) or '无有效数据'}）"
                                    for layer in TacticalOverlayEnum if layer in view.empty_overlays) or "无"),
        "未请求 " + ("、".join(layer.value for layer in TacticalOverlayEnum if layer not in requested) or "无"),
        "迷雾安全注记 本图仅含经视野白名单过滤后的公开实体，即使 BORDER_AND_FOG 未启用亦不披露 REVEALED_FOG 迷雾隐藏单位或旧短码。",
        "本图局部短码清单",
    ]
    if view.visible_short_codes:
        for entry in sorted(view.visible_short_codes, key=_entry_order):
            coord = f"({entry.x}, {entry.y})" if entry.x is not None and entry.y is not None else "未知"
            lines.append(" | ".join((_clean(entry.short_code.strip().upper()), entry.entity_kind.value,
                                     _clean(entry.entity_id), _clean(entry.display_name) or "无名称", coord)))
    else:
        lines.append("无")
    lines.append("高亮焦点坐标 " + (str(list(view.focus_coords)) if view.focus_coords else "无"))
    lines.append("高亮焦点短码 " + ("、".join(_clean(code) for code in view.focus_short_codes) or "无"))
    cleaned_notes = map(_clean, view.missing_data_notes)
    lines.append("缺失数据与降级说明 " + ("；".join(filter(None, cleaned_notes)) or "无"))
    return "\n".join(lines)

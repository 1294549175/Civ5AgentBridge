"""S2-AC-04/05/06：仅用内存 DTO 与解码像素验证六边形地图、图例和迷雾边界。"""

from __future__ import annotations

import builtins
from dataclasses import FrozenInstanceError, replace
import inspect
import io
from itertools import combinations, product
import math
import os
import re

from PIL import Image, ImageChops, ImageDraw, ImageFont
import pytest

from civ5_agent_console.orchestrator.game_adapter.hex_geometry import (
    MapGeometry, build_viewport, hex_center, hex_distance, hex_vertices,
    normalize_coord, river_edge_segment, split_wrap_rect,
)
from civ5_agent_console.orchestrator.game_adapter.map_legend import (
    BadgeShapeEnum, RenderedViewMetadata, build_dynamic_view_description,
    build_static_legend_prompt, get_visual_spec,
)
from civ5_agent_console.orchestrator.game_adapter.map_renderer import (
    RenderedMap, TacticalOverlayInput, render_map,
)
from civ5_agent_console.schemas.game_state import EnemyUnitDTO
from civ5_agent_console.schemas.orchestrator import (
    MapViewportSpecDTO, ShortCodeEntityKindEnum as Kind, ShortCodeEntryDTO,
    TacticalOverlayEnum as Layer,
)
from civ5_agent_console.schemas.world_map import (
    ExploredTileCityDTO, ExploredTileDTO, ExploredTileUnitBriefDTO, ExploredTileYieldsDTO,
)


WORLD = MapGeometry(11, 9)
CENTER = (5, 4)
BADGES = Layer.SHORT_CODE_BADGES
BORDER = Layer.BORDER_AND_FOG
FOCUS = Layer.FOCUS_TARGETS
ALL = tuple(Layer)
GREEN = (81, 233, 111)
TRACK = (22, 22, 26)


def _viewport(layers=(), *, center=CENTER, radius=2, full=False, zoom=1.0, size=(800, 640)):
    """构造独立视口，默认保留足够大的格径以分离文字、边线和徽标。"""
    return MapViewportSpecDTO(
        center_x=center[0], center_y=center[1], radius=radius, is_full_overview=full,
        zoom_scale=zoom, overlays=list(layers), width_px=size[0], height_px=size[1],
    )


def _transform(viewport, geometry=WORLD):
    """通过公开投影接口定位采样区，避免把字体坐标或屏幕尺寸写死。"""
    return build_viewport(
        geometry, center=(viewport.center_x, viewport.center_y), radius=viewport.radius,
        is_full_overview=viewport.is_full_overview, zoom_scale=viewport.zoom_scale,
        width_px=viewport.width_px, height_px=viewport.height_px,
    )


def _tile(coord=CENTER, *, visibility="VISIBLE", terrain="TERRAIN_GRASS", **facts):
    """只传实测事实，保留嵌套 DTO 中默认值与显式零值的差异。"""
    return ExploredTileDTO(x=coord[0], y=coord[1], visibility=visibility, terrain=terrain, **facts)


def _entry(code, kind, entity_id, owner, coord=CENTER, name=""):
    """分开提供短码与地块事实，以便构造真实绑定和越权反例。"""
    return ShortCodeEntryDTO(
        short_code=code, entity_kind=kind, entity_id=entity_id, owner_player_id=owner,
        x=coord[0], y=coord[1], display_name=name,
    )


def _friendly(*, hp=37, name="先锋"):
    """创建明确披露军民类型、未披露生命上限的友军。"""
    return ExploredTileUnitBriefDTO(
        unit_id=41, unit_type="UNIT_WARRIOR", is_combat=True, hp=hp, name=name,
    )


def _enemy(coord, name="已遇文明"):
    """创建归属和坐标相符的敌军，使迷雾反例仅因视野过滤失效。"""
    return EnemyUnitDTO(
        enemy_id="2:52", owner_id=2, owner_name=name, unit_type="UNIT_ARCHER",
        x=coord[0], y=coord[1], hp=29, ranged_str=8,
    )


def _decode(result: RenderedMap, viewport: MapViewportSpecDTO) -> Image.Image:
    """完整读取 PNG 并持有独立 RGBA 像素，关闭解码器和内存流。"""
    assert result.png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    with io.BytesIO(result.png_bytes) as stream, Image.open(stream) as source:
        assert source.format == "PNG"
        source.load()
        assert source.size == (viewport.width_px, viewport.height_px)
        assert source.size == (result.metadata.width_px, result.metadata.height_px)
        return source.convert("RGBA")


def _draw(tiles, viewport, codes=(), overlay=None, *, geometry=WORLD):
    """一起返回解码图及原始结果，供同一请求的像素与元数据对账。"""
    result = render_map(tiles, geometry, viewport, codes, overlay_input=overlay)
    return _decode(result, viewport), result


def _box(point, radius):
    """用格径相对范围采样，容忍栅格化取整差异。"""
    x, y = point
    return (math.floor(x - radius), math.floor(y - radius),
            math.ceil(x + radius), math.ceil(y + radius))


def _count(image, rgb, box=None):
    """在指定区域按完整颜色计数，避免依赖压缩结果或单个字形像素。"""
    region = image.crop(box) if box else image
    colors = region.getcolors(maxcolors=region.width * region.height)
    return sum(n for n, value in colors if value[:3] == rgb)


def _diff(left, right):
    """在 RGB 通道检查可见差异，避免相同 alpha 使 RGBA 包围盒误为空。"""
    assert left.size == right.size
    return ImageChops.difference(left.convert("RGB"), right.convert("RGB"))


def _same(left, right):
    """逐字节比较解码后的四通道像素，失败时只报告差异所在范围。"""
    assert left.mode == right.mode == "RGBA"
    assert left.size == right.size
    if left.tobytes() != right.tobytes():
        pytest.fail(f"RGBA 像素不一致，RGB 差异范围为 {_diff(left, right).getbbox()}")


@pytest.mark.parametrize(("center", "neighbors", "outside"), [
    ((4, 4), ((5, 4), (4, 3), (3, 3), (3, 4), (3, 5), (4, 5)), ((5, 5), (5, 3), (4, 6))),
    ((4, 5), ((5, 5), (5, 4), (4, 4), (3, 5), (4, 6), (5, 6)), ((3, 4), (3, 6), (4, 3))),
])
def test_odd_r_neighborhood_and_metric(center, neighbors, outside):
    """手工邻接表独立校验偏移方向，并对局部样本穷举距离公理。"""
    geometry = MapGeometry(10, 10, is_wrap_x=False)
    points = (center, *neighbors, *outside)
    distances = {(a, b): hex_distance(a, b, geometry) for a, b in product(points, repeat=2)}
    for coord in neighbors:
        assert distances[center, coord] == 1
    for coord in outside:
        assert distances[center, coord] == 2
    for a, b in product(points, repeat=2):
        assert distances[a, b] == distances[b, a]
        assert (distances[a, b] == 0) == (a == b)
        for c in points:
            assert distances[a, c] <= distances[a, b] + distances[b, c]
    local = _transform(_viewport(center=center, radius=1), geometry)
    assert set(local.canonical_to_unwrapped) == {center, *neighbors}


def test_north_up_and_clockwise_pointy_vertices():
    """以南端和独立的三角函数采样锁定北向、行偏移和六顶点次序。"""
    view = _transform(_viewport(full=True))
    x0, south = hex_center((4, 0), view)
    spacing = hex_center((5, 0), view)[0] - x0
    assert spacing == pytest.approx(math.sqrt(3) * view.hex_radius_px)
    for row in range(WORLD.height):
        x, y = hex_center((4, row), view)
        assert x == pytest.approx(x0 + (row % 2) * spacing / 2)
        assert y == pytest.approx(south - 1.5 * row * view.hex_radius_px)
    vertices = hex_vertices(CENTER, view)
    assert len(vertices) == 6
    cx, cy = hex_center(CENTER, view)
    for i, point in enumerate(vertices):
        angle = math.radians(i * 60)
        assert point == pytest.approx((cx + view.hex_radius_px * math.sin(angle),
                                       cy - view.hex_radius_px * math.cos(angle)))


@pytest.mark.parametrize(("center", "adjacent"), [
    ((4, 4), ((5, 4), (4, 3), (3, 3))),
    ((4, 5), ((5, 5), (5, 4), (4, 4))),
])
def test_river_segments_match_both_tiles(center, adjacent):
    """逐端点验证河段与相邻格反向公共边重合，拒绝非规范方向。"""
    view = _transform(_viewport())
    vertices = hex_vertices(center, view)
    for i, (edge, other) in enumerate(zip(("E", "SE", "SW"), adjacent), 1):
        start, end = river_edge_segment(center, edge, view)
        assert (start, end) == (vertices[i], vertices[i + 1])
        opposite = hex_vertices(other, view)
        assert start == pytest.approx(opposite[(i + 4) % 6])
        assert end == pytest.approx(opposite[(i + 3) % 6])
    for edge in ("W", "NE", "NW", "e", ""):
        with pytest.raises(ValueError):
            river_edge_segment(center, edge, view)


def test_x_wrap_shortest_span_and_unique_viewport():
    """验证横向多圈归一化、最近副本以及大半径视口的一对一映射。"""
    assert hex_distance((0, 4), (10, 4), WORLD) == 1
    assert hex_distance((1, 4), (9, 4), WORLD) == 3
    assert hex_distance((9, 4), (1, 4), WORLD) == 3
    assert normalize_coord((-23, 4), WORLD) == (10, 4)
    flat = replace(WORLD, is_wrap_x=False)
    for coord in ((-1, 4), (11, 4), (3, -1), (3, 9)):
        assert normalize_coord(coord, flat) is None
    view = _transform(_viewport(center=(0, 4)))
    assert view.canonical_to_unwrapped[10, 4] == (-1, 4)
    assert hex_center((10, 4), view) == hex_center((-1, 4), view)
    assert math.dist(hex_center((10, 4), view), hex_center((0, 4), view)) == pytest.approx(
        math.sqrt(3) * view.hex_radius_px
    )
    wide = _transform(_viewport(center=(0, 4), radius=15))
    assert len(wide.unwrapped_to_canonical) == len(wide.canonical_to_unwrapped) == 99
    assert wide.canonical_rects == ((0, 0, 10, 8),)
    for source, target in wide.unwrapped_to_canonical.items():
        assert wide.canonical_to_unwrapped[target] == source


@pytest.mark.parametrize(("rect", "expected"), [
    ((-2, 2, 1, 6), ((9, 2, 10, 6), (0, 2, 1, 6))),
    ((9, -3, 12, 10), ((9, 0, 10, 8), (0, 0, 1, 8))),
    ((3, 4, 13, 4), ((0, 4, 10, 4),)),
    ((-25, 0, 25, 8), ((0, 0, 10, 8),)),
    ((0, 9, 10, 12), ()), ((5, 4, 3, 5), ()), ((3, 5, 4, 2), ()),
])
def test_split_wrap_rect_no_duplicates(rect, expected):
    """闭区间裁切不得生成逆序矩形或重复地块。"""
    parts = split_wrap_rect(rect, WORLD)
    assert parts == expected
    seen = set()
    for x1, y1, x2, y2 in parts:
        assert 0 <= x1 <= x2 < WORLD.width and 0 <= y1 <= y2 < WORLD.height
        cells = set(product(range(x1, x2 + 1), range(y1, y2 + 1)))
        assert seen.isdisjoint(cells)
        seen.update(cells)
    assert split_wrap_rect((-2, -1, 4, 3), replace(WORLD, is_wrap_x=False)) == ((0, 0, 4, 3),)


def test_odd_height_vertical_wrap_topology_only():
    """奇高纵卷绕只影响拓扑，纯矩形与坐标操作仍有定义。"""
    odd = replace(WORLD, is_wrap_y=True)
    assert normalize_coord((3, -1), odd) == (3, 8)
    assert split_wrap_rect((1, 8, 4, 10), odd) == ((1, 8, 4, 8), (1, 0, 4, 1))
    with pytest.raises(ValueError, match="奇数高度"):
        hex_distance((3, 0), (3, 8), odd)
    with pytest.raises(ValueError, match="奇数高度"):
        _transform(_viewport(), odd)
    even = replace(odd, height=8)
    assert hex_distance((3, 0), (3, 7), even) == 1
    assert _transform(_viewport(center=(3, 0)), even).canonical_to_unwrapped[3, 7] == (3, -1)


@pytest.mark.parametrize("invalid", [
    {"width": 0}, {"height": -1}, {"width": True}, {"height": False},
    {"is_wrap_x": 1}, {"is_wrap_y": 0}, {"offset_convention": "even-r"},
])
def test_geometry_rejects_invalid_types_and_dimensions(invalid):
    """拒绝布尔整数混用、无效边长和不支持的坐标约定。"""
    with pytest.raises(ValueError):
        replace(WORLD, **invalid)


@pytest.mark.parametrize("invalid", [
    {"width_px": 0}, {"height_px": -1}, {"width_px": True}, {"height_px": False},
    {"center": (True, 4)}, {"center": (3, -1)}, {"center": (11, 4)},
    {"radius": -1}, {"radius": False}, {"is_full_overview": 1},
    *({"zoom_scale": value} for value in (0, -1, True, math.nan, math.inf, -math.inf)),
])
def test_invalid_viewport_parameters(invalid):
    """直接调用几何层，防止 DTO 预校验掩盖入口缺陷。"""
    params = dict(center=CENTER, radius=2, is_full_overview=False, zoom_scale=1.0,
                  width_px=800, height_px=640)
    with pytest.raises(ValueError):
        build_viewport(replace(WORLD, is_wrap_x=False), **(params | invalid))


def test_extreme_finite_zoom_rejected_by_renderer():
    """有限倍率导致无穷投影时，由绘制入口在进入 Pillow 前明确拒绝。"""
    viewport = _viewport(zoom=1e308)
    with pytest.raises(ValueError, match="安全范围"):
        render_map([_tile()], WORLD, viewport, ())


def test_immutable_spec_and_static_legend_agree():
    """逐类别核对视觉语义及实际颜色，递归防止单例被某一张图污染。"""
    spec = get_visual_spec()
    prompt = build_static_legend_prompt()
    assert get_visual_spec() is spec
    with pytest.raises(FrozenInstanceError):
        spec.version = "污染"
    with pytest.raises(TypeError):
        spec.terrain_palette["UNKNOWN"] = (0, 0, 0)
    with pytest.raises(TypeError):
        spec.fog_styles["SAFETY"]["always_hide_fog_units"] = False
    with pytest.raises(FrozenInstanceError):
        spec.badge_styles[Kind.OUR_UNIT].shape = BadgeShapeEnum.STAR
    assert spec.coordinate_system_rule in prompt and spec.river_rule in prompt
    for term in ("odd-r", "奇数行向东偏半格", "y=0 最南", "向北递增", "屏幕 Y 轴反向", "北上"):
        assert term in spec.coordinate_system_rule
    assert "E/SE/SW" in spec.river_rule and str(spec.river_rgb) in prompt
    assert spec.fog_styles["SAFETY"]["always_hide_fog_units"] is True
    for key, style in spec.fog_styles.items():
        assert f"{key} {style['description']}" in prompt
    for palette, descriptions in ((spec.terrain_palette, spec.terrain_descriptions),
                                  (spec.feature_palette, spec.feature_descriptions)):
        for key, rgb in palette.items():
            assert f"{key} {descriptions[key]} RGB {rgb}" in prompt
    unit_rule = (
        "owner_id:raw_id:Type，兵种仅去一个前导 UNIT_，保留类型内部下划线；"
        "升级当回合 owner_id:raw_id:OldType->NewType，次回合收敛为 owner_id:raw_id:NewType"
    )
    city_rule = "owner_id:city_id(人口)，未知人口用 owner_id:city_id(?)，不得将默认 0 当作实测人口"
    state_rule = "CUL/MIL/MAR/MER/REL/UNK:城邦ID(人口)，未知人口用 (?)，不与敌城 X* 重复编双号"
    expected = {
        Kind.OUR_UNIT: ("U", BadgeShapeEnum.ROUNDED_CAPSULE, unit_rule),
        Kind.ENEMY_UNIT: ("E", BadgeShapeEnum.DIAMOND, unit_rule),
        Kind.OUR_CITY: ("C", BadgeShapeEnum.STAR, city_rule),
        Kind.ENEMY_CITY: ("X", BadgeShapeEnum.CITY_BANNER, city_rule),
        Kind.CITY_STATE: ("S", BadgeShapeEnum.SHIELD, state_rule),
    }
    assert set(expected) == set(spec.badge_styles) == set(Kind)
    for kind, (prefix, shape, expected_rule) in expected.items():
        style = spec.badge_styles[kind]
        assert (style.code_prefix, style.shape) == (prefix, shape)
        assert style.entity_id_rule == expected_rule
        line = next(line for line in prompt.splitlines() if line.startswith(f"{kind.value} {prefix}* "))
        for token in (style.shape_desc, style.color_desc, style.anchor, style.fill_rgb,
                      style.border_rgb, style.text_rgb, style.outline_rgb, f"entity_id {expected_rule}"):
            assert str(token) in line
    assert set(spec.city_state_trait_codes) == {"CUL", "MIL", "MAR", "MER", "REL", "UNK"}
    for code, description in spec.city_state_trait_codes.items():
        assert f"{code} {description}" in prompt
    assert len(ALL) == 8 and set(spec.overlay_descriptions) == set(ALL)
    for layer in ALL:
        assert f"{layer.value} {spec.overlay_descriptions[layer]}" in prompt


def test_static_prompt_stays_identical_across_turns_and_views():
    """让每回合哨兵真实进入动态说明，再核对静态 UTF-8 字节完全不变。"""
    baseline = build_static_legend_prompt().encode("utf-8")
    geometry = MapGeometry(25, 17)
    for turn in (817, 818):
        coord = (21, turn - 804)
        code, asset = f"U97{turn}", f"ASSET_SENTINEL_{turn}"
        unit = _friendly(name=asset)
        entry = _entry(code, Kind.OUR_UNIT, "1:41:WARRIOR", 1, coord)
        for full in (False, True):
            viewport = _viewport((BADGES,), center=coord, full=full, size=(1200, 880))
            assert build_static_legend_prompt().encode("utf-8") == baseline
            _, result = _draw([_tile(coord, friendly_units=[unit])], viewport, [entry], geometry=geometry)
            dynamic = build_dynamic_view_description(result.metadata)
            for sentinel in (str(coord), code, asset):
                assert sentinel in dynamic
                assert sentinel.encode("utf-8") not in baseline
            assert build_static_legend_prompt().encode("utf-8") == baseline


@pytest.fixture
def seam_metadata():
    """从跨接缝实图取得含已绘、空层、未请求和缺失说明的元数据。"""
    coord = (10, 4)
    viewport = _viewport((BADGES, FOCUS, Layer.YIELD_ICONS), center=(0, 4), zoom=1.1)
    entry = _entry("U41", Kind.OUR_UNIT, "1:41:WARRIOR", 1, coord)
    overlay = TacticalOverlayInput(focus_short_codes=("U41", "E999"))
    return render_map([_tile(coord, friendly_units=[_friendly()])], WORLD, viewport,
                      [entry], overlay_input=overlay).metadata


def test_dynamic_description_matches_real_view(seam_metadata):
    """对账展开坐标、规范分段、图层三态、授权实体和真实降级原因。"""
    meta = seam_metadata
    assert isinstance(meta, RenderedViewMetadata)
    assert meta.unwrapped_bounds == (-2, 2, 2, 6)
    assert meta.canonical_rects == ((9, 2, 10, 6), (0, 2, 2, 6))
    assert set(meta.requested_overlays) == {BADGES, FOCUS, Layer.YIELD_ICONS}
    assert set(meta.drawn_overlays) == {BADGES, FOCUS}
    assert set(meta.empty_overlays) == {Layer.YIELD_ICONS}
    assert set(meta.unrequested_overlays) == set(ALL) - set(meta.requested_overlays)
    assert meta.focus_coords == ((10, 4),) and meta.focus_short_codes == ("U41",)
    text = build_dynamic_view_description(meta)
    for token in ("局部", "中心 (0, 4)", "半径 2", "缩放 1.1", "800x640",
                  f"展开坐标区间 {meta.unwrapped_bounds}", f"归一化合法区间 {list(meta.canonical_rects)}",
                  "X=开启", "Y=关闭", "跨接缝拆为多段", "U41 | OUR_UNIT | 1:41:WARRIOR | 先锋 | (10, 4)",
                  "高亮焦点坐标 [(10, 4)]", "高亮焦点短码 U41", *meta.missing_data_notes):
        assert token in text
    assert meta.missing_data_notes and "E999" not in text
    states = {line.split(" ", 1)[0]: line for line in text.splitlines()
              if line.startswith(("已绘制 ", "已请求但空层 ", "未请求 "))}
    for layer in ALL:
        expected = ("已绘制" if layer in meta.drawn_overlays else
                    "已请求但空层" if layer in meta.empty_overlays else "未请求")
        assert [key for key, line in states.items() if layer.value in line] == [expected]
    assert meta.empty_overlays[Layer.YIELD_ICONS] in states["已请求但空层"]


@pytest.mark.parametrize("invalid", [
    {"drawn_overlays": (BADGES, FOCUS, Layer.YIELD_ICONS)},
    {"drawn_overlays": (BADGES,)}, {"unrequested_overlays": ALL},
    {"focus_short_codes": ("E999",)},
    *({"empty_overlays": {Layer.YIELD_ICONS: value}} for value in (" \t ", "\x00\u200b")),
    *({"missing_data_notes": (value,)} for value in (" \t ", "\x00\u200b")),
])
def test_metadata_rejects_conflicts_and_empty_explanations(seam_metadata, invalid):
    """拒绝图层状态冲突、虚构焦点和清洗后为空的理由。"""
    with pytest.raises(ValueError):
        replace(seam_metadata, **invalid)


def test_metadata_duplicate_codes_and_control_characters(seam_metadata):
    """大小写不能绕过短码去重，控制符不能伪造新的动态说明栏。"""
    entry, = seam_metadata.visible_short_codes
    with pytest.raises(ValueError, match="重复短码"):
        replace(seam_metadata, visible_short_codes=(entry, entry.model_copy(update={"short_code": "u41"})))
    clean = replace(seam_metadata, missing_data_notes=("测\x00量\n不足|降级\u200b",))
    assert clean.missing_data_notes == ("测量 不足／降级",)
    assert "测量 不足／降级" in build_dynamic_view_description(clean)


@pytest.mark.parametrize(("facts", "rgb"), [
    ({"terrain": "TERRAIN_DESERT"}, (222, 194, 122)),
    ({"is_hills": True}, (116, 99, 72)),
    ({"is_mountain": True}, (245, 245, 240)),
    ({"feature": "FEATURE_FOREST"}, (32, 87, 48)),
    ({"improvement": "IMPROVEMENT_FARM"}, (245, 226, 166)),
    ({"route_type": "ROUTE_ROAD"}, (190, 157, 113)),
    ({"route_type": "ROUTE_RAILROAD"}, (65, 69, 75)),
])
def test_single_base_fact_changes_local_pixels_only(facts, rgb):
    """每次只变一个事实，在目标格内验证新增颜色及周边像素的不变性。"""
    viewport = _viewport()
    view = _transform(viewport)
    reference = _tile((6, 4))
    before, _ = _draw([_tile(), reference], viewport)
    after, _ = _draw([_tile(**facts), reference], viewport)
    box = _box(hex_center(CENTER, view), view.hex_radius_px + 2)
    assert _count(before, rgb, box) == 0
    assert _count(after, rgb, box) > 10
    diff = _diff(before, after)
    assert diff.crop(box).getbbox() is not None
    diff.paste((0, 0, 0), box)
    assert diff.getbbox() is None


def _edge_box(view, edge):
    """在边中点取样，避免端点处另一条边的像素混入。"""
    a, b = river_edge_segment(CENTER, edge, view)
    return _box(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), view.hex_radius_px * .12)


def test_border_at_known_ownership_change():
    """只改变东邻归属，国界应精确出现于两格公共边。"""
    viewport = _viewport((BORDER,))
    view = _transform(viewport)
    tile = _tile(owner_id=1)
    before, baseline = _draw([tile, _tile((6, 4), owner_id=1)], viewport)
    after, changed = _draw([tile, _tile((6, 4), owner_id=2)], viewport)
    assert BORDER in baseline.metadata.empty_overlays
    assert changed.metadata.drawn_overlays == (BORDER,)
    diff = _diff(before, after)
    assert diff.crop(_edge_box(view, "E")).getbbox()
    assert diff.crop(_box(hex_center(CENTER, view), view.hex_radius_px * .6)).getbbox() is None


@pytest.mark.parametrize("edge", ("E", "SE", "SW"))
def test_river_known_edge_vs_unspecified_ripple(edge):
    """未知河向仅有格内小水纹，具体河段只命中指定边。"""
    viewport = _viewport()
    view = _transform(viewport)
    dry, _ = _draw([_tile()], viewport)
    ripple, _ = _draw([_tile(has_river=True, river_edges=[])], viewport)
    known, _ = _draw([_tile(has_river=True, river_edges=[edge])], viewport)
    rgb = get_visual_spec().river_rgb
    inner = _box(hex_center(CENTER, view), view.hex_radius_px * .35)
    assert _count(dry, rgb) == 0
    assert 0 < _count(ripple, rgb, inner) == _count(ripple, rgb) < _count(known, rgb)
    assert _count(known, rgb, inner) == 0
    diff = _diff(ripple, dry)
    diff.paste((0, 0, 0), inner)
    assert diff.getbbox() is None
    for candidate in ("E", "SE", "SW"):
        box = _edge_box(view, candidate)
        assert _count(ripple, rgb, box) == 0
        assert (_count(known, rgb, box) > 0) == (candidate == edge)


def test_local_zoom_scale_expands_rendered_hex_span_and_spacing():
    """同一局部视口改变 zoom_scale 时，实际 PNG 中的单格跨度、变化像素面积与邻格像素距按比例缩放。"""
    east = (CENTER[0] + 1, CENTER[1])
    base_tiles = [_tile(CENTER), _tile(east)]
    center_tiles = [_tile(CENTER, terrain="TERRAIN_DESERT"), _tile(east)]
    east_tiles = [_tile(CENTER), _tile(east, terrain="TERRAIN_SNOW")]
    measured = {}
    for zoom in (0.8, 1.0, 1.5):
        viewport = _viewport(radius=2, zoom=zoom, size=(960, 720))
        view = _transform(viewport)
        base_img, _ = _draw(base_tiles, viewport)
        center_img, _ = _draw(center_tiles, viewport)
        east_img, _ = _draw(east_tiles, viewport)
        # 通过相对草地基线的像素差异统计实际变化的非零 RGB 像素数、包围盒与中心距。
        center_diff = _diff(center_img, base_img)
        east_diff = _diff(east_img, base_img)
        cx1, cy1, cx2, cy2 = center_diff.getbbox()
        ex1, ey1, ex2, ey2 = east_diff.getbbox()
        region = center_diff.crop((cx1, cy1, cx2, cy2))
        colors = region.getcolors(maxcolors=region.width * region.height)
        assert colors is not None
        changed_area = sum(count for count, rgb in colors if any(rgb))
        # 实心六边形占其外接矩形约 75%，防止仅剩 1px 空心轮廓通过面积校验。
        assert changed_area > 0.60 * (cx2 - cx1) * (cy2 - cy1)
        measured[zoom] = (
            view.hex_radius_px,
            hex_center(east, view)[0] - hex_center(CENTER, view)[0],
            cx2 - cx1,
            cy2 - cy1,
            ((ex1 + ex2) - (cx1 + cx2)) / 2.0,
            changed_area,
        )
    r08, gd08, w08, h08, pd08, a08 = measured[0.8]
    r10, gd10, w10, h10, pd10, a10 = measured[1.0]
    r15, gd15, w15, h15, pd15, a15 = measured[1.5]
    assert r08 == pytest.approx(r10 * 0.8) and r15 == pytest.approx(r10 * 1.5)
    assert gd08 == pytest.approx(gd10 * 0.8) and gd15 == pytest.approx(gd10 * 1.5)
    assert w08 < w10 < w15 and h08 < h10 < h15 and pd08 < pd10 < pd15 and a08 < a10 < a15
    assert w08 / w10 == pytest.approx(0.8, rel=0.08) and w15 / w10 == pytest.approx(1.5, rel=0.08)
    assert h08 / h10 == pytest.approx(0.8, rel=0.08) and h15 / h10 == pytest.approx(1.5, rel=0.08)
    assert pd08 / pd10 == pytest.approx(0.8, rel=0.08) and pd15 / pd10 == pytest.approx(1.5, rel=0.08)
    assert a08 / a10 == pytest.approx(0.64, rel=0.08) and a15 / a10 == pytest.approx(2.25, rel=0.08)


def _rich_scene(origin=CENTER):
    """把各层有效输入分散到不同格，以便组合时每层仍有最终像素。"""
    x, y = origin
    east, west, north, south = (x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)
    tiles = [
        _tile(origin, friendly_units=[_friendly()]),
        _tile(east, resource_type="RESOURCE_IRON", resource_count=3),
        _tile(west, yields=ExploredTileYieldsDTO(food=2, production=1)),
        _tile(north), _tile(south), _tile((x - 1, y + 1), visibility="REVEALED_FOG"),
    ]
    codes = (_entry("U41", Kind.OUR_UNIT, "1:41:WARRIOR", 1, origin),)
    overlay = TacticalOverlayInput(
        threat_coords=(north,), range_coords=(west,), reachable_coords=(east,),
        path_coords=(origin, east), zoc_coords=(south,), focus_short_codes=("U41",),
    )
    return tiles, codes, overlay


@pytest.mark.parametrize("full", (True, False))
def test_all_layers_in_memory_without_file_access(monkeypatch, full):
    """在双视口全层合成期间拦截全部指定打开入口，解除后再解码。"""
    tiles, codes, overlay = _rich_scene()
    viewport = _viewport(ALL, full=full, size=(993, 719) if full else (801, 641))
    calls = []

    def deny_open(*args, **kwargs):
        """记录被底层捕获的文件访问尝试，防止静默回退漏报。"""
        calls.append((args, kwargs))
        raise AssertionError("渲染阶段禁止文件访问")

    with monkeypatch.context() as guard:
        for module in (builtins, io, os):
            guard.setattr(module, "open", deny_open)
        result = render_map(tiles, WORLD, viewport, codes, overlay_input=overlay)
    assert calls == []
    assert result.metadata.is_full_overview is full
    assert result.metadata.requested_overlays == result.metadata.drawn_overlays == ALL
    assert not result.metadata.empty_overlays and not result.metadata.unrequested_overlays
    assert _decode(result, viewport).getbbox() == (0, 0, viewport.width_px, viewport.height_px)


@pytest.mark.parametrize("layer", ALL)
def test_each_overlay_contributes_visible_pixels(layer):
    """每次改变一个图层开关，同时验证实图变化、元数据和动态说明。"""
    tiles, codes, overlay = _rich_scene()
    off, disabled = _draw(tiles, _viewport(), codes, overlay)
    on, enabled = _draw(tiles, _viewport([layer]), codes, overlay)
    assert layer in disabled.metadata.unrequested_overlays
    assert enabled.metadata.requested_overlays == enabled.metadata.drawn_overlays == (layer,)
    assert not enabled.metadata.empty_overlays
    assert f"已绘制 {layer.value}" in build_dynamic_view_description(enabled.metadata)
    assert _diff(off, on).crop((24, 24, 776, 616)).getbbox() is not None


EMPTY_REASONS = {
    BADGES: "短码徽标",
    Layer.RESOURCE_MARKERS: "资源标记",
    Layer.YIELD_ICONS: "产出分项",
    BORDER: "已知归属差或已探索迷雾",
}


@pytest.mark.parametrize("layer", ALL)
@pytest.mark.parametrize("scenario", ("absent", "empty", "outside"))
def test_each_overlay_empty_or_outside(layer, scenario):
    """战术字段分别传 None 和空元组，地块派生层分别用缺省与显式空事实。"""
    viewport = _viewport([layer], radius=1, size=(512, 432))
    tiles, codes, overlay = [_tile()], (), None
    if scenario == "empty":
        overlay = TacticalOverlayInput(
            threat_coords=(), range_coords=(), reachable_coords=(), path_coords=(),
            zoc_coords=(), focus_coords=(), focus_short_codes=(),
        )
        tiles = [_tile(resource_type=None, friendly_units=[], enemy_units=[],
                       yields=ExploredTileYieldsDTO(), owner_id=-1)]
    elif scenario == "outside":
        distant, codes, overlay = _rich_scene((1, 2))
        tiles.extend(distant)
        overlay = replace(overlay, focus_coords=((1, 2),))
    off, _ = _draw(tiles, _viewport(radius=1, size=(512, 432)), codes, overlay)
    on, result = _draw(tiles, viewport, codes, overlay)
    _same(off, on)
    meta = result.metadata
    assert meta.requested_overlays == (layer,) and not meta.drawn_overlays
    assert not result.short_codes and not meta.focus_short_codes and not meta.focus_coords
    assert set(meta.empty_overlays) == {layer}
    reason = meta.empty_overlays[layer]
    expected = EMPTY_REASONS.get(layer, "未提供" if scenario == "absent" else "输入为空或未命中")
    assert expected in reason
    assert f"已请求但空层 {layer.value}（{reason}）" in build_dynamic_view_description(meta)


def test_wrap_path_visible_on_both_ends_but_not_in_middle():
    """整行均可见，确保错误的跨图直线不可能被未知格遮罩掩盖。"""
    tiles = [_tile((x, 4)) for x in range(WORLD.width)]
    viewport = _viewport([Layer.MOVEMENT_AND_PATH], full=True, size=(1100, 800))
    view = _transform(viewport)
    overlay = TacticalOverlayInput(path_coords=((10, 4), (0, 4)))
    baseline, _ = _draw(tiles, viewport)
    actual, result = _draw(tiles, viewport, overlay=overlay)
    assert result.metadata.drawn_overlays == (Layer.MOVEMENT_AND_PATH,)
    diff = _diff(actual, baseline)
    for end in ((0, 4), (10, 4)):
        assert diff.crop(_box(hex_center(end, view), view.hex_radius_px * .75)).getbbox()
    left = round(hex_center((1, 4), view)[0])
    right = round(hex_center((9, 4), view)[0])
    assert diff.crop((left, 0, right, actual.height)).getbbox() is None


@pytest.fixture
def labels(monkeypatch):
    """旁听真实绘字调用以验证简码内容，像素检查仍取最终解码图。"""
    calls = []
    original = ImageDraw.ImageDraw.text

    def record(draw, xy, text, *args, **kwargs):
        """保留原有绘制过程，记录文本与锚点以区分刻度和格内标签。"""
        calls.append((xy, text))
        return original(draw, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    return calls


def test_measured_zero_yield_differs_from_unset(labels):
    """用同值 DTO 验证只有显式披露的零产出才绘制，其他分项不能补零。"""
    viewport = _viewport([Layer.YIELD_ICONS], radius=1)
    unknown = ExploredTileYieldsDTO()
    measured = ExploredTileYieldsDTO(food=0)
    assert unknown == measured and not unknown.model_fields_set and measured.model_fields_set == {"food"}
    blank, result = _draw([_tile(yields=unknown)], viewport)
    assert Layer.YIELD_ICONS in result.metadata.empty_overlays
    assert all(not text.startswith("F") for _, text in labels)
    labels.clear()
    actual, result = _draw([_tile(yields=measured)], viewport)
    assert result.metadata.drawn_overlays == (Layer.YIELD_ICONS,)
    assert [text for _, text in labels if not text.startswith("(")] == ["F0"]
    assert _diff(actual, blank).getbbox()


def test_ascii_resource_and_all_yield_codes(labels):
    """检查实测数量、未知资源回退及六类产出的 ASCII 排版。"""
    viewport = _viewport([Layer.RESOURCE_MARKERS, Layer.YIELD_ICONS], radius=1)
    yields = ExploredTileYieldsDTO(food=1, production=2, gold=3, science=4, culture=5, faith=6)
    tiles = [_tile(resource_type="RESOURCE_IRON", resource_count=7, yields=yields),
             _tile((6, 4), resource_type="RESOURCE_UNKNOWN_SENTINEL")]
    actual, result = _draw(tiles, viewport)
    assert set(result.metadata.drawn_overlays) == set(viewport.overlays)
    assert all(text.isascii() for _, text in labels)
    assert {"Fe7", "?", "F1 P2 G3", "S4 C5 R6"} <= {text for _, text in labels}
    assert _count(actual, (255, 230, 144)) and _count(actual, (226, 250, 204))


def _badge_mask(image, baseline, box):
    """从独立格内的最终 PNG 差异取紧包围盒，保留文字覆盖的徽标内部。"""
    delta = _diff(image.crop(box), baseline.crop(box))
    bbox = delta.getbbox()
    assert bbox is not None
    red, green, blue = delta.crop(bbox).split()
    return ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda v: 255 if v else 0)


def _check_badge_shape(kind, mask):
    """按相对行宽、顶角和凹陷辨认轮廓，避免绑定字体尺寸或绝对位置。"""
    w, h = mask.size
    rows = [mask.crop((0, y, w, y + 1)).tobytes() for y in range(h)]
    widths = [row.count(255) / w for row in rows]
    area = sum(widths) / h
    corners = [bool(row[x]) for row in (rows[0], rows[-1]) for x in (0, -1)]
    mid = h // 2
    if kind == Kind.ENEMY_CITY:
        # 城标四角完整，顶边有窄缺口，其余主体接近实心矩形。
        assert all(corners) and area > .93
        assert .6 < widths[0] < 1 and min(widths[h // 4:]) > .95
    elif kind == Kind.CITY_STATE:
        assert corners == [True, True, False, False]
        assert min(widths[:mid]) > .95 and widths[-1] < .2
        assert widths[mid:] == sorted(widths[mid:], reverse=True)
        assert .35 < widths[3 * h // 4] < .8
    else:
        assert not any(corners)
        if kind == Kind.OUR_UNIT:
            assert .78 < area < .92 and widths[mid] == 1
            assert .3 < widths[0] < .75 and widths[mid // 2] > .8
            assert rows == rows[::-1] and all(row == row[::-1] for row in rows)
        elif kind == Kind.ENEMY_UNIT:
            assert .44 < area < .61 and widths[mid] > .9
            assert max(widths[0], widths[-1]) < .2
            assert widths[:mid] == sorted(widths[:mid])
            assert widths[mid:] == sorted(widths[mid:], reverse=True)
            assert all(.35 < widths[y] < .68 for y in (h // 4, 3 * h // 4))
        else:
            assert kind == Kind.OUR_CITY
            # 星标上部双臂最宽，底部两尖之间必须存在明显的背景间隙。
            assert .4 < area < .65 and widths[0] < .2
            assert max(widths[h // 4:mid]) > .95 and widths[mid] < .9
            assert any(bytes(w // 5) in row.strip(b"\x00") for row in rows[-h // 5:])


def test_five_separated_badges_match_spec_and_local_entries():
    """分格检查五种配色、实际轮廓和图文条目，排除只靠颜色区分类别。"""
    viewport = _viewport([BADGES], size=(1152, 896))
    view = _transform(viewport)
    coords = [(x, 4) for x in range(3, 8)]
    tiles = [_tile(coords[0], friendly_units=[_friendly()]),
             _tile(coords[1], enemy_units=[_enemy(coords[1])])]
    codes = [_entry("U1", Kind.OUR_UNIT, "1:41:WARRIOR", 1, coords[0]),
             _entry("E2", Kind.ENEMY_UNIT, "2:52:ARCHER", 2, coords[1])]
    for coord, kind, code, owner, identity in (
        (coords[2], Kind.OUR_CITY, "C3", 1, "1:31(7)"),
        (coords[3], Kind.ENEMY_CITY, "X4", 2, "2:31(7)"),
        (coords[4], Kind.CITY_STATE, "S5", 24, "CUL:24(7)"),
    ):
        city = ExploredTileCityDTO(city_id=31, owner_id=owner, pop=7, name=f"城市{owner}")
        tiles.append(_tile(coord, city=city, owner_id=owner))
        codes.append(_entry(code, kind, identity, owner, coord))
    baseline, _ = _draw(tiles, _viewport(size=(1152, 896)), codes)
    image, result = _draw(tiles, viewport, codes)
    assert {e.short_code for e in result.short_codes} == {e.short_code for e in codes}
    assert result.short_codes == result.metadata.visible_short_codes
    styles = get_visual_spec().badge_styles
    assert len({style.fill_rgb for style in styles.values()}) == 5
    dynamic = build_dynamic_view_description(result.metadata)
    contours = {}
    for coord, entry in zip(coords, codes):
        box = _box(hex_center(coord, view), .72 * view.hex_radius_px)
        mask = _badge_mask(image, baseline, box)
        _check_badge_shape(entry.entity_kind, mask)
        contours[entry.entity_kind] = mask.resize((32, 32), Image.Resampling.NEAREST)
        style = styles[entry.entity_kind]
        assert _count(image, style.fill_rgb, box) > 10
        assert _count(image, style.border_rgb, box) > 10
        assert _count(baseline, style.fill_rgb, box) == 0
        for other in styles.values():
            if other != style:
                assert not _count(image, other.fill_rgb, box)
        line = next(line for line in dynamic.splitlines() if line.startswith(f"{entry.short_code} | "))
        assert entry.entity_id in line and str(coord) in line
    # 统一尺寸后逐对要求足够多的差异，忽略少量边缘取整噪声。
    assert len(contours) == 5
    for a, b in combinations(contours, 2):
        difference = ImageChops.difference(contours[a], contours[b])
        assert difference.histogram()[255] > .05 * 32 * 32, (a, b)


def test_combat_and_civilian_each_retain_their_own_pixels():
    """用两张单徽标图作对照，各象限必须完整保留对应军民徽标。"""
    viewport = _viewport([BADGES], radius=1)
    view = _transform(viewport)
    worker = ExploredTileUnitBriefDTO(unit_id=42, unit_type="UNIT_WORKER", is_combat=False, hp=18)
    tiles = [_tile(friendly_units=[_friendly(), worker])]
    military = _entry("U1", Kind.OUR_UNIT, "1:41:WARRIOR", 1)
    civilian = _entry("U2", Kind.OUR_UNIT, "1:42:WORKER", 1)
    both, result = _draw(tiles, viewport, [civilian, military])
    assert [e.short_code for e in result.short_codes] == ["U1", "U2"]
    x, y = hex_center(CENTER, view)
    r = view.hex_radius_px
    boxes = [(round(x - .7*r), round(y - .6*r), round(x), round(y)),
             (round(x), round(y), round(x + .7*r), round(y + .6*r))]
    fill = get_visual_spec().badge_styles[Kind.OUR_UNIT].fill_rgb
    for index, entry in enumerate((military, civilian)):
        single, _ = _draw(tiles, viewport, [entry])
        assert _count(single, fill, boxes[index]) > 10
        assert _count(single, fill, boxes[1 - index]) == 0
        _same(both.crop(boxes[index]), single.crop(boxes[index]))
        assert _diff(both, single).crop(boxes[1 - index]).getbbox()


def _city_image(viewport, *, visibility="VISIBLE", **health):
    """只传指定生命字段，避免把城市默认上限误当作真实观测。"""
    city = ExploredTileCityDTO(city_id=31, owner_id=1, pop=7, name="都城", **health)
    assert city.model_fields_set & {"hp", "max_hp"} == set(health)
    code = _entry("C3", Kind.OUR_CITY, "1:31(7)", 1)
    image, result = _draw([_tile(city=city, visibility=visibility)], viewport, [code])
    assert [e.short_code for e in result.short_codes] == ["C3"]
    return image


@pytest.mark.parametrize("size", ((800, 640), (801, 641)))
def test_city_health_fill_matches_number_of_track_columns(size):
    """直接数轨道实际列宽，覆盖 0/25/50/75/100% 五档比例、半像素取整及零血误填回归。"""
    viewport = _viewport([BADGES], radius=1, size=size)
    ratios = (0.0, 0.25, 0.5, 0.75, 1.0)
    samples = [_city_image(viewport, hp=int(200 * ratio), max_hp=200) for ratio in ratios]
    filled = [_count(image, GREEN) for image in samples]
    unfilled = [_count(image, TRACK) for image in samples]
    assert 0 == filled[0] < filled[1] < filled[2] < filled[3] < filled[4]
    assert unfilled[0] > unfilled[1] > unfilled[2] > unfilled[3] > unfilled[4] == 0
    assert all(green + dark == filled[-1] for green, dark in zip(filled, unfilled))
    # 由满血和零血实图差异测量轨道，独立于徽标字体及宽度计算。
    x1, y1, x2, y2 = _diff(samples[0], samples[-1]).getbbox()
    assert filled[-1] == (x2 - x1) * (y2 - y1)
    for image, green_count, ratio in zip(samples, filled, ratios):
        expected_cols = round((x2 - x1) * ratio)
        assert green_count == expected_cols * (y2 - y1)
        split = x1 + expected_cols
        for x in range(x1, x2):
            expected = GREEN if x < split else TRACK
            assert all(image.getpixel((x, y))[:3] == expected for y in range(y1, y2))


@pytest.mark.parametrize(("visibility", "facts"), [
    ("VISIBLE", {"hp": 100}), ("VISIBLE", {"max_hp": 200}),
    ("REVEALED_FOG", {"hp": 100, "max_hp": 200}),
])
def test_city_without_current_complete_health_has_no_bar(visibility, facts):
    """未披露任一生命字段或处于迷雾时，城市徽标可见但不绘轨道。"""
    viewport = _viewport([BADGES, BORDER], radius=1)
    baseline = _city_image(viewport, visibility=visibility)
    actual = _city_image(viewport, visibility=visibility, **facts)
    _same(actual, baseline)
    assert _count(actual, GREEN) == _count(actual, TRACK) == 0


@pytest.mark.parametrize("kind", (Kind.OUR_UNIT, Kind.ENEMY_UNIT))
def test_unit_hp_without_maximum_cannot_change_badge(kind):
    """只变更实时生命值，验证无上限的单位无血条且降级说明与保留徽标一致。"""
    assert "max_hp" not in ExploredTileUnitBriefDTO.model_fields
    viewport = _viewport([BADGES], radius=1)
    images = []
    for hp in (0, 50, 100):
        if kind == Kind.OUR_UNIT:
            tile = _tile(friendly_units=[_friendly(hp=hp)])
            entry = _entry("U1", kind, "1:41:WARRIOR", 1)
        else:
            tile = _tile(enemy_unit=_enemy(CENTER).model_copy(update={"hp": hp}))
            entry = _entry("E2", kind, "2:52:ARCHER", 2)
        image, result = _draw([tile], viewport, [entry])
        assert [e.short_code for e in result.short_codes] == [entry.short_code]
        assert _count(image, GREEN) == _count(image, TRACK) == 0
        note = "地块单位摘要未披露生命上限，未绘制单位比例血条"
        assert note in result.metadata.missing_data_notes
        assert note in build_dynamic_view_description(result.metadata)
        images.append(image)
    _same(images[0], images[1])
    _same(images[0], images[2])


def _terrain_extent(viewport, view):
    """分五次按格号换色，从 PNG 的差分位还原各像素所属格，独立测量裁后范围。"""
    cells = sorted(view.canonical_to_unwrapped)
    assert len(cells) == 19
    base, result = _draw([_tile(c) for c in cells], viewport)
    sources = Image.new("L", base.size)
    for bit in range(len(cells).bit_length()):
        tiles = [_tile(c, terrain="TERRAIN_DESERT") if i & (1 << bit) else _tile(c)
                 for i, c in enumerate(cells, 1)]
        changed, _ = _draw(tiles, viewport)
        mask = _diff(base, changed).getchannel("R").point(lambda v: (1 << bit) if v else 0)
        sources = ImageChops.add(sources, mask)
    counts = sources.histogram()
    assert not any(counts[len(cells) + 1:])
    actual = [view.canonical_to_unwrapped[c] for i, c in enumerate(cells, 1) if counts[i]]
    xs, ys = zip(*actual)
    return result.metadata, (min(xs), min(ys), max(xs), max(ys))


@pytest.mark.parametrize("x", [5, 0])
@pytest.mark.parametrize("zoom", [1, 1.96, 10])
def test_cropped_extent_matches_terrain_and_empty_map(x, zoom):
    """实图、空地图和说明共用裁后几何范围，原半径窗口仍供上游刷新。"""
    viewport = _viewport(center=(x, 4), zoom=zoom)
    view = _transform(viewport)
    assert view.unwrapped_bounds == (x - 2, 2, x + 2, 6)
    meta, bounds = _terrain_extent(viewport, view)
    assert bounds == {1: (x - 2, 2, x + 2, 6), 1.96: (x - 2, 2, x + 1, 6), 10: (x, 4, x, 4)}[zoom]
    rects = split_wrap_rect(bounds, WORLD)
    _, blank = _draw([], viewport)
    for actual in (meta, blank.metadata):
        assert actual.unwrapped_bounds == bounds and actual.canonical_rects == rects
        assert actual.zoom_scale == zoom
        text = build_dynamic_view_description(actual)
        assert f"展开坐标区间 {bounds}" in text and f"归一化合法区间 {list(rects)}" in text
        assert ("跨接缝拆为多段" in text) == (x == 0 and zoom != 10)


def test_cropped_corner_outside_hex_cannot_supply_badge():
    """东北格外接框碰到画角但斜边未入画，不能把徽标钳制到别的可见格上。"""
    viewport = _viewport([BADGES], zoom=3.5, size=(400, 640))
    view = _transform(viewport)
    coord = (6, 6)
    vertices = hex_vertices(coord, view)
    assert min(x for x, _ in vertices) < 375 and max(y for _, y in vertices) > 25
    assert all(y - (x - 375) / math.sqrt(3) < 25 for x, y in vertices)
    tiles = [_tile(c) for c in view.canonical_to_unwrapped if c != coord]
    code = _entry("U41", Kind.OUR_UNIT, "1:41:WARRIOR", 1, coord)
    before, _ = _draw(tiles, viewport)
    after, result = _draw([*tiles, _tile(coord, friendly_units=[_friendly()])], viewport, [code])
    _same(before, after)
    assert not result.short_codes


@pytest.mark.parametrize("x", [5, 0])
@pytest.mark.parametrize("zoom", [1, 1.96, 10])
def test_cropped_focus_individual_pixel_contributions(x, zoom):
    """逐个撤销焦点并保留普通徽标，核对最终像素贡献、坐标、短码和动态说明。"""
    viewport = _viewport([BADGES, FOCUS], center=(x, 4), zoom=zoom)
    people = {(x, 4): 41, (x, 6): 42, ((x - 2) % 11, 4): 43}
    codes = [_entry(f"U{i}", Kind.OUR_UNIT, f"1:{i}:WARRIOR", 1, c) for c, i in people.items()]
    tiles = [_tile(c, friendly_units=[_friendly().model_copy(update={"unit_id": people[c]})])
             if c in people else _tile(c) for c in _transform(viewport).canonical_to_unwrapped]
    focus = tuple(e.short_code for e in codes)
    image, result = _draw(tiles, viewport, codes, TacticalOverlayInput(focus_short_codes=focus))
    contributing = []
    for entry in codes:
        other = tuple(code for code in focus if code != entry.short_code)
        minus, _ = _draw(tiles, viewport, codes, TacticalOverlayInput(focus_short_codes=other))
        if _diff(image, minus).getbbox():
            contributing.append(entry)
    expected = tuple(e.short_code for e in contributing)
    coords = tuple(sorted((e.x, e.y) for e in contributing))
    assert expected == (focus if zoom == 1 else ("U41",))
    if zoom == 1.96:
        assert {e.short_code for e in result.short_codes} == {"U41", "U42"}
        no_north, _ = _draw(tiles, viewport, codes[:1], TacticalOverlayInput(focus_short_codes=focus))
        assert _diff(image, no_north).crop((320, 25, 400, 55)).getbbox()
    assert result.metadata.focus_coords == coords and result.metadata.focus_short_codes == expected
    lines = build_dynamic_view_description(result.metadata).splitlines()
    assert f"高亮焦点坐标 {list(coords)}" in lines and "高亮焦点短码 " + "、".join(expected) in lines


@pytest.mark.parametrize("x", [5, 0])
@pytest.mark.parametrize("zoom", [1, 1.96, 10])
def test_cropped_labels_complete_inside_frame(labels, x, zoom):
    """按实际锚点逐字串核对 PNG 的不透明笔画和描边，边框内不留残字。"""
    viewport = _viewport([BADGES, FOCUS], center=(x, 4), zoom=zoom)
    view = _transform(viewport)
    tiles = [_tile(c, friendly_units=[_friendly()]) if c == view.center else _tile(c)
             for c in view.canonical_to_unwrapped]
    code = _entry("U41", Kind.OUR_UNIT, "1:41:WARRIOR", 1, view.center)
    image, _ = _draw(tiles, viewport, [code], TacticalOverlayInput(focus_coords=(view.center,)))
    required = {f"({a},{b})" for a, b in view.canonical_to_unwrapped
                if 25 <= hex_center((a, b), view)[0] < 775 and 25 <= hex_center((a, b), view)[1] < 615}
    assert len(required) == {1: 19, 1.96: 7, 10: 1}[zoom]
    found = set()
    font = ImageFont.load_default(size=14)
    for (px, py), text in tuple(labels):
        if not text.startswith("(") or px == 12 or py == 12:
            continue
        ref = Image.new("RGBA", (80, 40))
        u, v = int(px) - 40, int(py) - 20
        ImageDraw.Draw(ref).text((px - u, py - v), text, anchor="mm", font=font, fill=(234, 237, 241),
                                 stroke_width=1, stroke_fill=(12, 14, 20))
        left, top, right, bottom = ref.getbbox()
        assert 25 <= u + left < u + right <= 775 and 25 <= v + top < v + bottom <= 615, text
        opaque = ref.getchannel("A").point(lambda a: 255 if a == 255 else 0)
        actual = image.crop((u, v, u + 80, v + 40))
        difference = Image.composite(_diff(actual, ref), Image.new("RGB", ref.size), opaque)
        assert opaque.getbbox() and not difference.getbbox(), (text, px, py)
        found.add(text)
    assert required <= found


@pytest.mark.parametrize(("x", "offset", "zoom", "size", "city"), [
    (5, (-2, 0), 1.45, (800, 640), False),
    (0, (-2, 0), 1.51, (800, 640), True),
    (5, (2, 0), 1.45, (800, 640), True),
    (0, (2, 0), 1.58, (801, 641), False),
    (5, (0, 2), 1.80, (800, 640), False),
    (0, (0, -2), 1.80, (800, 640), False),
    (5, (-2, 1), 2.55, (1024, 640), True),
    (0, (1, -1), 2.55, (1024, 640), True),
    (0, (-2, -1), 2.60, (1024, 640), False),
    (5, (1, 1), 2.60, (1024, 640), False),
])
def test_clipped_cell_coordinate_png(monkeypatch, x, offset, zoom, size, city):
    """从最终 PNG 差分反推锚点，逐像素复核完整描边、所属格及徽标血条避让。"""
    viewport = _viewport([BADGES] if city else (), center=(x, 4), zoom=zoom, size=size)
    view = _transform(viewport)
    coord = ((x + offset[0]) % WORLD.width, 4 + offset[1])
    tiles, codes = [_tile(coord)], []
    if city:
        town = ExploredTileCityDTO(city_id=31, owner_id=1, pop=7, name="都城", hp=100, max_hp=200)
        tiles = [_tile(coord, city=town)]
        codes = [_entry("C3", Kind.OUR_CITY, "1:31(7)", 1, coord)]
    image, _ = _draw(tiles, viewport, codes)
    color = (234, 237, 241)
    original = ImageDraw.ImageDraw.text

    def omit_cell_text(draw, xy, text, *args, **kwargs):
        """仅去掉格内坐标，保留边缘刻度、徽标和血条作为像素基准。"""
        if kwargs.get("fill") != color:
            return original(draw, xy, text, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(ImageDraw.ImageDraw, "text", omit_cell_text)
        baseline, _ = _draw(tiles, viewport, codes)
        if city:
            plain, _ = _draw(tiles, viewport)
    changed = _diff(image, baseline).getbbox()
    assert changed, (coord, hex_center(coord, view))
    text = f"({coord[0]},{coord[1]})"
    font = ImageFont.load_default(size=14)
    glyph = Image.new("RGBA", (80, 40))
    ImageDraw.Draw(glyph).text((40, 20), text, anchor="mm", font=font, fill=color,
                               stroke_width=1, stroke_fill=(12, 14, 20))
    left, top, _, _ = glyph.getbbox()
    origin = changed[0] - left, changed[1] - top
    expected = baseline.copy()
    expected.alpha_composite(glyph, dest=origin)
    _same(image, expected)
    point = origin[0] + 40, origin[1] + 20
    box = ImageDraw.Draw(glyph).textbbox(point, text, anchor="mm", font=font, stroke_width=1)
    assert 25 <= box[0] < box[2] <= size[0] - 25 and 25 <= box[1] < box[3] <= size[1] - 25
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).polygon(hex_vertices(coord, view), fill=255)
    assert mask.crop(box).getextrema() == (255, 255)
    if city:
        assert _count(baseline, GREEN) and _count(baseline, TRACK)
        badge = _diff(baseline, plain).getbbox()
        assert box[2] + 2 <= badge[0] or badge[2] + 2 <= box[0] or (
            box[3] + 2 <= badge[1] or badge[3] + 2 <= box[1])


def test_clipped_sliver_cannot_borrow_neighbor_pixels(labels):
    """左侧仅剩窄条，右侧同色已探索邻格不能为它补足文字宽度。"""
    viewport = _viewport(zoom=1.88)
    view = _transform(viewport)
    sliver, neighbor = (3, 4), (4, 4)
    assert 0 < max(x for x, _ in hex_vertices(sliver, view)) - 25 < 15
    image, _ = _draw([_tile(sliver), _tile(neighbor)], viewport)
    assert [s for (x, y), s in labels if x >= 25 and y >= 25] == ["(4,4)"]
    assert not _count(image, (234, 237, 241), (25, 25, 40, 615))


def test_coordinate_ticks_local_labels_and_no_global_hud(labels):
    """检查绘制接口、文字锚点和边缘像素，只允许地图坐标刻度。"""
    assert set(inspect.signature(render_map).parameters) == {
        "tiles", "geometry", "viewport", "short_codes", "overlay_input", "spec",
    }
    viewport = _viewport(radius=1)
    view = _transform(viewport)
    image, _ = _draw([_tile()], viewport)
    assert labels and all(re.fullmatch(r"\(\d+,\d+\)", text) for _, text in labels)
    cx, cy = hex_center(CENTER, view)
    assert any(text == "(5,4)" and math.dist(point, (cx, cy)) < view.hex_radius_px
               for point, text in labels)
    assert _count(image, (234, 237, 241), _box((cx, cy), view.hex_radius_px)) > 0
    top = int(view.margin_top_px)
    ticks = image.crop((0, 0, image.width, top))
    assert _count(ticks, (207, 218, 232)) > 0
    background = get_visual_spec().fog_styles["UNEXPLORED"]["rgb"]
    assert _count(ticks, background) > ticks.width * ticks.height * .8
    bottom = image.crop((0, image.height - top, image.width, image.height))
    assert _count(bottom, background) == bottom.width * bottom.height
    for field in ("gold", "science", "happiness"):
        with pytest.raises(TypeError):
            render_map([_tile()], WORLD, viewport, (), **{field: 987654})


def test_overview_fits_dense_grid_with_bounded_ticks(labels):
    """逐格检验全景自适应覆盖，密集地图仅保留有限且不重叠的坐标刻度。"""
    geometry = MapGeometry(31, 19)
    viewport = _viewport(full=True, zoom=3, size=(1024, 768))
    tiles = [_tile((x, y)) for x in range(31) for y in range(19)]
    actual, result = _draw(tiles, viewport, geometry=geometry)
    assert result.metadata.canonical_rects == ((0, 0, 30, 18),)
    assert result.metadata.zoom_scale == 1 and any("全景" in n for n in result.metadata.missing_data_notes)
    view = _transform(_viewport(full=True, size=actual.size), geometry)
    for tile in tiles:
        point = hex_center((tile.x, tile.y), view)
        assert actual.getpixel(tuple(map(round, point)))[:3] == get_visual_spec().terrain_palette[tile.terrain]
    assert 0 < len(labels) <= 10
    assert all(x < view.margin_left_px or y < view.margin_top_px for (x, y), _ in labels)
    assert not _count(actual, (234, 237, 241))
    # 小字号的笔画可能全部经过抗锯齿混色。逐个锚点核验亮度和间距，
    # 只取边距内部的窗口，排除边框或地形造成的假阳性。
    for index, ((x, y), text) in enumerate(labels):
        assert re.fullmatch(r"\(\d+,\d+\)", text)
        patch = actual.crop(_box((x, y), 9)).convert("L")
        assert patch.getextrema()[1] > 100
        assert all(math.dist((x, y), other) > 18 for other, _ in labels[:index])


@pytest.mark.parametrize(("code", "kind", "identity"), [
    ("C9", Kind.OUR_CITY, "1:31(7)"),
    ("X9", Kind.ENEMY_CITY, "1:31(7)"),
    ("S9", Kind.CITY_STATE, "MIL:1(7)"),
])
def test_one_city_cannot_be_authorized_under_two_codes(code, kind, identity):
    """同城多码及跨类别重绑必须在绘制前拒绝。"""
    tile = _tile(city=ExploredTileCityDTO(city_id=31, owner_id=1, pop=7))
    entries = [_entry("C3", Kind.OUR_CITY, "1:31(7)", 1), _entry(code, kind, identity, 1)]
    with pytest.raises(ValueError, match="城市存在多个匹配短码"):
        render_map([tile], WORLD, _viewport([BADGES]), entries)


@pytest.mark.parametrize(("tile", "forged"), [
    (_tile(friendly_unit_id=41), _entry("U41", Kind.OUR_UNIT, "1:41:WARRIOR", 1)),
    (_tile(friendly_units=[_friendly()]), _entry("C41", Kind.OUR_UNIT, "1:41:WARRIOR", 1)),
    (_tile(friendly_units=[_friendly()]), _entry("U41", Kind.OUR_UNIT, "1:41:WORKER", 1)),
    (_tile(enemy_unit=_enemy(CENTER)), _entry("E52", Kind.ENEMY_UNIT, "3:52:ARCHER", 3)),
])
def test_forged_entries_cannot_create_badges_or_focus(tile, forged):
    """兼容整数、错误前缀、兵种或归属均不能独立授权短码。"""
    viewport = _viewport([BADGES, FOCUS])
    overlay = TacticalOverlayInput(focus_short_codes=(forged.short_code,))
    clean, _ = _draw([tile], viewport, overlay=overlay)
    actual, result = _draw([tile], viewport, [forged], overlay)
    _same(clean, actual)
    assert result.short_codes == result.metadata.visible_short_codes == ()
    assert not result.metadata.focus_short_codes and not result.metadata.focus_coords
    assert not result.metadata.drawn_overlays and not result.metadata.missing_data_notes
    assert forged.short_code not in build_dynamic_view_description(result.metadata)


@pytest.mark.parametrize("show_fog", (False, True))
def test_hidden_units_never_change_pixels_snapshots_or_description(show_fog):
    """保留可见城市正对照，迷雾内恶意注入的完整敌我数据不得影响任何输出。"""
    hidden = (6, 4)
    sentinel = "未遇文明_SENTINEL_89271"
    layers = [layer for layer in ALL if show_fog or layer != BORDER]
    viewport = _viewport(layers)
    public = _tile(city=ExploredTileCityDTO(city_id=31, owner_id=1, name="都城", pop=7))
    city_code = _entry("C3", Kind.OUR_CITY, "1:31(7)", 1)
    fog = _tile(hidden, visibility="REVEALED_FOG")
    enemy = _enemy(hidden, name=sentinel)
    contaminated = _tile(
        hidden, visibility="REVEALED_FOG", friendly_unit_id=41, enemy_unit=enemy,
        friendly_units=[_friendly(hp=11, name=sentinel),
                        ExploredTileUnitBriefDTO(unit_id=42, unit_type="UNIT_WORKER",
                                                 name=sentinel, hp=93, is_combat=False)],
        enemy_units=[enemy, enemy.model_copy(update={"enemy_id": "2:53", "hp": 67})],
    )
    old_codes = [
        _entry("U9141", Kind.OUR_UNIT, "1:41:WARRIOR", 1, hidden, sentinel),
        _entry("U9142", Kind.OUR_UNIT, "1:42:WORKER", 1, hidden, sentinel),
        _entry("E9252", Kind.ENEMY_UNIT, "2:52:ARCHER", 2, hidden, sentinel),
        _entry("E9253", Kind.ENEMY_UNIT, "2:53:ARCHER", 2, hidden, sentinel),
    ]
    public_overlay = TacticalOverlayInput(focus_short_codes=("C3",), focus_coords=(CENTER,))
    injected_overlay = replace(
        public_overlay, focus_coords=(CENTER, hidden),
        focus_short_codes=("C3", *(entry.short_code for entry in old_codes)),
    )
    clean, control = _draw([public, fog], viewport, [city_code], public_overlay)
    actual, result = _draw([public, contaminated], viewport, [city_code, *old_codes], injected_overlay)
    _same(clean, actual)
    assert result.metadata == control.metadata
    assert (BORDER in result.metadata.drawn_overlays) is show_fog
    assert BADGES in result.metadata.drawn_overlays and FOCUS in result.metadata.drawn_overlays
    assert result.metadata.focus_short_codes == ("C3",) and result.metadata.focus_coords == (CENTER,)
    assert not result.metadata.missing_data_notes
    assert result.short_codes == control.short_codes == result.metadata.visible_short_codes
    assert [entry.short_code for entry in result.short_codes] == ["C3"]
    assert result.short_codes[0] is not result.metadata.visible_short_codes[0]
    description = build_dynamic_view_description(result.metadata)
    assert description == build_dynamic_view_description(control.metadata)
    assert "C3 | OUR_CITY | 1:31(7) | 都城 | (5, 4)" in description
    # 渲染层仅生成待持久化快照，直接检查其完整序列化内容，无需调用存储层。
    snapshots = [entry.model_dump_json() for entry in (*result.short_codes, *result.metadata.visible_short_codes)]
    for token in (sentinel, str(hidden), *(e.short_code for e in old_codes), *(e.entity_id for e in old_codes)):
        assert all(token not in text for text in [description, *snapshots])
    assert not _count(actual, GREEN) and not _count(actual, TRACK)
    # 同一组事实切换为实时可见后，四个旧码都有授权事实，避免无效输入造成假阳性。
    visible = contaminated.model_copy(update={"visibility": "VISIBLE"})
    positive, disclosed = _draw([public, visible], viewport, [city_code, *old_codes], injected_overlay)
    assert {entry.short_code for entry in disclosed.short_codes} == {"C3", *(e.short_code for e in old_codes)}
    assert _diff(positive, actual).crop(_box(hex_center(hidden, _transform(viewport)), 60)).getbbox()


@pytest.mark.parametrize("show_fog", (False, True))
@pytest.mark.parametrize("middle_mode", ("fog", "unexplored"))
def test_tactical_path_across_fog_and_unexplored_is_masked(show_fog, middle_mode):
    """可见端点间的战术路径穿过迷雾格或未探明格时，无论是否开启迷雾层都不得在中间格着色。"""
    west, east = (CENTER[0] - 1, CENTER[1]), (CENTER[0] + 1, CENTER[1])
    layers = [Layer.MOVEMENT_AND_PATH, Layer.THREAT_AND_RANGE, Layer.ZOC_HIGHLIGHT, *([BORDER] if show_fog else [])]
    viewport = _viewport(layers, radius=2)
    view = _transform(viewport)
    tiles = [_tile(west), _tile(east)]
    if middle_mode == "fog":
        tiles.append(_tile(CENTER, visibility="REVEALED_FOG"))
    baseline, _ = _draw(tiles, viewport)
    overlay = TacticalOverlayInput(
        path_coords=(west, east),
        threat_coords=(CENTER,),
        reachable_coords=(CENTER,),
        zoc_coords=(CENTER,),
    )
    actual, result = _draw(tiles, viewport, overlay=overlay)
    assert Layer.MOVEMENT_AND_PATH in result.metadata.drawn_overlays
    diff = _diff(actual, baseline)
    # 两个可见端点均真实绘制了路径像素，防止整层失效造成假通过。
    for endpoint in (west, east):
        assert diff.crop(_box(hex_center(endpoint, view), view.hex_radius_px * 0.5)).getbbox()
    # 中间迷雾格或未探明格（含精确格心与格内区域）必须与无路径对照 100% 逐像素一致。
    center_px = tuple(round(v) for v in hex_center(CENTER, view))
    assert actual.getpixel(center_px) == baseline.getpixel(center_px)
    mid_box = _box(hex_center(CENTER, view), view.hex_radius_px * 0.7)
    _same(actual.crop(mid_box), baseline.crop(mid_box))


@pytest.mark.parametrize("use_proxy", (False, True), ids=("dict", "mapping_proxy"))
def test_viewport_transform_freezes_mapping_copies(use_proxy):
    """直接构造后两份映射都只读，传入代理也会与外部底层字典隔离。"""
    from dataclasses import fields
    from types import MappingProxyType

    from civ5_agent_console.orchestrator.game_adapter.hex_geometry import ViewportTransform

    baseline = _transform(_viewport())
    kwargs = {field.name: getattr(baseline, field.name) for field in fields(baseline)}
    unwrapped = dict(baseline.unwrapped_to_canonical)
    canonical = dict(baseline.canonical_to_unwrapped)
    kwargs["unwrapped_to_canonical"] = MappingProxyType(unwrapped) if use_proxy else unwrapped
    kwargs["canonical_to_unwrapped"] = MappingProxyType(canonical) if use_proxy else canonical
    view = ViewportTransform(**kwargs)

    unwrapped[CENTER] = (0, 0)
    canonical.clear()
    assert view.unwrapped_to_canonical == baseline.unwrapped_to_canonical
    assert view.canonical_to_unwrapped == baseline.canonical_to_unwrapped
    assert isinstance(view.unwrapped_to_canonical, MappingProxyType)
    assert isinstance(view.canonical_to_unwrapped, MappingProxyType)
    with pytest.raises(TypeError):
        view.unwrapped_to_canonical[CENTER] = (0, 0)
    with pytest.raises(TypeError):
        view.canonical_to_unwrapped[CENTER] = (0, 0)


@pytest.mark.parametrize("field_name", ("unwrapped_to_canonical", "canonical_to_unwrapped"))
@pytest.mark.parametrize("invalid", ([((0, 0), (0, 0))], 7, None), ids=("pairs", "int", "none"))
def test_viewport_transform_rejects_non_mapping(field_name, invalid):
    """两个字段都拒绝非 Mapping，即使键值对列表可以直接转为字典。"""
    from dataclasses import fields

    from civ5_agent_console.orchestrator.game_adapter.hex_geometry import ViewportTransform

    baseline = _transform(_viewport())
    kwargs = {field.name: getattr(baseline, field.name) for field in fields(baseline)}
    kwargs[field_name] = invalid
    with pytest.raises(ValueError, match=field_name):
        ViewportTransform(**kwargs)


def test_build_viewport_preserves_wrapped_coordinate_mappings():
    """构建跨卷绕接缝的视口后仍能用只读映射双向查询接缝格。"""
    from types import MappingProxyType

    view = _transform(_viewport(center=(0, 4), radius=1))
    unwrapped = (-1, 4)
    canonical = (WORLD.width - 1, 4)
    assert isinstance(view.unwrapped_to_canonical, MappingProxyType)
    assert isinstance(view.canonical_to_unwrapped, MappingProxyType)
    assert view.unwrapped_to_canonical[unwrapped] == canonical
    assert view.canonical_to_unwrapped[canonical] == unwrapped

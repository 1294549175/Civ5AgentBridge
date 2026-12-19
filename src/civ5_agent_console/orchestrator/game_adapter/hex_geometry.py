"""提供 Civilization V odd-r 六边形地图的纯几何、卷绕与像素视口变换。"""

from __future__ import annotations

from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Literal, Mapping


Coord = tuple[int, int]
"""地图整数坐标对。"""
Point = tuple[float, float]
"""屏幕像素浮点坐标对。"""
Rect = tuple[int, int, int, int]
"""闭区间矩形 `(x1, y1, x2, y2)`。"""
Segment = tuple[Point, Point]
"""由两个像素端点组成的线段。"""


def _strict_int(value: object, name: str) -> int:
    """验证参数为严格整数，避免布尔值被 Python 当作整数接受。"""
    if type(value) is not int:
        raise ValueError(f"{name} 必须是严格整数")
    return value


def _coordinate(value: object, name: str) -> Coord:
    """验证坐标是恰含两个严格整数的元组，供所有几何入口共用。"""
    if not isinstance(value, tuple) or len(value) != 2:
        raise ValueError(f"{name} 必须是两个整数构成的坐标元组")
    return (_strict_int(value[0], f"{name}[0]"), _strict_int(value[1], f"{name}[1]"))


@dataclass(frozen=True)
class MapGeometry:
    """描述地图尺寸、卷绕轴和唯一支持的 odd-r 坐标约定。"""

    width: int
    height: int
    is_wrap_x: bool = True
    is_wrap_y: bool = False
    offset_convention: Literal["odd-r"] = "odd-r"

    def __post_init__(self) -> None:
        """拒绝无效尺寸与非严格布尔卷绕配置，避免后续拓扑含糊。"""
        if type(self.width) is not int or self.width <= 0:
            raise ValueError("width 必须是正严格整数")
        if type(self.height) is not int or self.height <= 0:
            raise ValueError("height 必须是正严格整数")
        if type(self.is_wrap_x) is not bool or type(self.is_wrap_y) is not bool:
            raise ValueError("is_wrap_x 与 is_wrap_y 必须是严格布尔值")
        if self.offset_convention != "odd-r":
            raise ValueError('offset_convention 必须为 "odd-r"')


@dataclass(frozen=True)
class ViewportTransform:
    """保存不可变地图视口参数、投影常量与展开/规范坐标双向映射。"""

    geometry: MapGeometry
    center: Coord
    radius: int
    is_full_overview: bool
    zoom_scale: float
    width_px: int
    height_px: int
    margin_left_px: float
    margin_top_px: float
    margin_right_px: float
    margin_bottom_px: float
    hex_radius_px: float
    origin_x_px: float
    origin_y_px: float
    unwrapped_bounds: Rect
    canonical_rects: tuple[Rect, ...]
    unwrapped_to_canonical: Mapping[Coord, Coord]
    canonical_to_unwrapped: Mapping[Coord, Coord]

    def __post_init__(self) -> None:
        """直接构造时校验并冻结两份映射，避免外部字典的后续修改影响视口。"""
        if not isinstance(self.unwrapped_to_canonical, Mapping):
            raise ValueError("unwrapped_to_canonical 必须是 Mapping")
        if not isinstance(self.canonical_to_unwrapped, Mapping):
            raise ValueError("canonical_to_unwrapped 必须是 Mapping")
        object.__setattr__(
            self, "unwrapped_to_canonical", MappingProxyType(dict(self.unwrapped_to_canonical))
        )
        object.__setattr__(
            self, "canonical_to_unwrapped", MappingProxyType(dict(self.canonical_to_unwrapped))
        )


def normalize_coord(coord: Coord, geometry: MapGeometry) -> Coord | None:
    """按地图卷绕规则归一化格坐标，越过非卷绕边界时返回空值。"""
    if not isinstance(geometry, MapGeometry):
        raise ValueError("geometry 必须是 MapGeometry")
    x, y = _coordinate(coord, "coord")
    if geometry.is_wrap_x:
        x %= geometry.width
    elif not 0 <= x < geometry.width:
        return None
    if geometry.is_wrap_y:
        y %= geometry.height
    elif not 0 <= y < geometry.height:
        return None
    return x, y


def _axial(coord: Coord) -> Coord:
    """将 odd-r 偏移坐标转为轴向坐标，供立方距离公式使用。"""
    x, y = coord
    return x - (y - (y & 1)) // 2, y


def _distance_unwrapped(a: Coord, b: Coord) -> int:
    """计算两个展开 odd-r 坐标的立方格距离。"""
    aq, ar = _axial(a)
    bq, br = _axial(b)
    dq, dr = aq - bq, ar - br
    return max(abs(dq), abs(dr), abs(dq + dr))


def hex_distance(a: Coord, b: Coord, geometry: MapGeometry) -> int:
    """计算含合法卷绕副本的最短六边形距离，奇高纵向环面因奇偶错位被拒绝。"""
    if not isinstance(geometry, MapGeometry):
        raise ValueError("geometry 必须是 MapGeometry")
    if geometry.is_wrap_y and geometry.height % 2:
        raise ValueError("odd-r 六边形拓扑不支持奇数高度的纵向卷绕")
    ac, bc = normalize_coord(a, geometry), normalize_coord(b, geometry)
    if ac is None or bc is None:
        raise ValueError("坐标越过非卷绕地图边界")
    x_offsets = (-1, 0, 1) if geometry.is_wrap_x else (0,)
    y_offsets = (-1, 0, 1) if geometry.is_wrap_y else (0,)
    return min(
        _distance_unwrapped(ac, (bc[0] + dx * geometry.width, bc[1] + dy * geometry.height))
        for dx in x_offsets
        for dy in y_offsets
    )


def _axis_intervals(lo: int, hi: int, dim: int, wraps: bool) -> tuple[tuple[int, int], ...]:
    """将单轴闭区间裁剪或拆分为规范区间，保留尾段优先顺序。"""
    if lo > hi:
        return ()
    if not wraps:
        start, end = max(lo, 0), min(hi, dim - 1)
        return ((start, end),) if start <= end else ()
    if hi - lo + 1 >= dim:
        return ((0, dim - 1),)
    start, end = lo % dim, hi % dim
    if start <= end:
        return ((start, end),)
    return ((start, dim - 1), (0, end))


def split_wrap_rect(rect: Rect, geometry: MapGeometry) -> tuple[Rect, ...]:
    """把展开闭区间裁剪到地图边界并拆成有序、合法的规范矩形。"""
    if not isinstance(geometry, MapGeometry):
        raise ValueError("geometry 必须是 MapGeometry")
    if not isinstance(rect, tuple) or len(rect) != 4:
        raise ValueError("rect 必须是四个严格整数构成的元组")
    x1, y1, x2, y2 = (_strict_int(item, f"rect[{index}]") for index, item in enumerate(rect))
    if x1 > x2 or y1 > y2:
        return ()
    xs = _axis_intervals(x1, x2, geometry.width, geometry.is_wrap_x)
    ys = _axis_intervals(y1, y2, geometry.height, geometry.is_wrap_y)
    result: list[Rect] = []
    for xa, xb in xs:
        for ya, yb in ys:
            candidate = (xa, ya, xb, yb)
            if candidate not in result:
                result.append(candidate)
    return tuple(result)


def _validate_viewport_parameters(
    geometry: MapGeometry,
    center: Coord,
    radius: int,
    is_full_overview: bool,
    zoom_scale: float,
    width_px: int,
    height_px: int,
) -> Coord:
    """校验视口输入并返回规范中心，集中保证构建过程的前置条件。"""
    if not isinstance(geometry, MapGeometry):
        raise ValueError("geometry 必须是 MapGeometry")
    if geometry.is_wrap_y and geometry.height % 2:
        raise ValueError("odd-r 六边形视口不支持奇数高度的纵向卷绕")
    radius = _strict_int(radius, "radius")
    if radius < 0:
        raise ValueError("radius 不得为负数")
    if type(is_full_overview) is not bool:
        raise ValueError("is_full_overview 必须是严格布尔值")
    if isinstance(zoom_scale, bool) or not isinstance(zoom_scale, (int, float)):
        raise ValueError("zoom_scale 必须是有限正数")
    if not math.isfinite(zoom_scale) or zoom_scale <= 0:
        raise ValueError("zoom_scale 必须是有限正数")
    _strict_int(width_px, "width_px")
    _strict_int(height_px, "height_px")
    if width_px <= 0 or height_px <= 0:
        raise ValueError("画布宽高必须是正严格整数")
    canonical_center = normalize_coord(center, geometry)
    if canonical_center is None:
        raise ValueError("center 越过非卷绕地图边界")
    return canonical_center


def _viewport_cells(
    geometry: MapGeometry, center: Coord, radius: int, full: bool
) -> dict[Coord, Coord]:
    """生成视口展开格到规范格的唯一映射，按距离和坐标稳定消除重复。"""
    if full:
        return {(x, y): (x, y) for y in range(geometry.height) for x in range(geometry.width)}
    cx, cy = center
    candidates: list[tuple[tuple[int, int, int, int, int], Coord, Coord]] = []
    for uy in range(cy - radius, cy + radius + 1):
        if not geometry.is_wrap_y and not 0 <= uy < geometry.height:
            continue
        for ux in range(cx - radius, cx + radius + 1):
            if not geometry.is_wrap_x and not 0 <= ux < geometry.width:
                continue
            distance = _distance_unwrapped(center, (ux, uy))
            if distance > radius:
                continue
            canonical = normalize_coord((ux, uy), geometry)
            if canonical is None:
                continue
            priority = (distance, abs(ux - cx), abs(uy - cy), uy, ux)
            candidates.append((priority, (ux, uy), canonical))
    candidates.sort(key=lambda item: item[0])
    chosen: dict[Coord, Coord] = {}
    for _priority, unwrapped, canonical in candidates:
        chosen.setdefault(canonical, unwrapped)
    return {unwrapped: canonical for canonical, unwrapped in chosen.items()}


def _pixel_bounds(cells: Mapping[Coord, Coord]) -> tuple[float, float, float, float]:
    """计算所选尖顶六边形集合在单位半径下的像素外接框。"""
    root3 = math.sqrt(3.0)
    centers_x = [root3 * (ux + (uy & 1) * 0.5) for ux, uy in cells]
    centers_y = [-1.5 * uy for _ux, uy in cells]
    return (
        min(centers_x) - root3 / 2.0,
        min(centers_y) - 1.0,
        max(centers_x) + root3 / 2.0,
        max(centers_y) + 1.0,
    )


def build_viewport(
    geometry: MapGeometry,
    *,
    center: Coord,
    radius: int,
    is_full_overview: bool,
    zoom_scale: float,
    width_px: int,
    height_px: int,
) -> ViewportTransform:
    """构建等比适配画布的全景或局部视口，并固定其接缝副本选择。"""
    center_canonical = _validate_viewport_parameters(
        geometry, center, radius, is_full_overview, zoom_scale, width_px, height_px
    )
    cells = _viewport_cells(geometry, center_canonical, radius, is_full_overview)
    if not cells:
        cells = {center_canonical: center_canonical}
    bounds = _pixel_bounds(cells)
    margin_x = min(24.0, width_px * 0.1)
    margin_y = min(24.0, height_px * 0.1)
    usable_width = max(width_px - 2.0 * margin_x, width_px * 0.5)
    usable_height = max(height_px - 2.0 * margin_y, height_px * 0.5)
    unit_width, unit_height = bounds[2] - bounds[0], bounds[3] - bounds[1]
    base_radius = min(usable_width / unit_width, usable_height / unit_height)
    hex_radius_px = base_radius * float(zoom_scale)
    origin_x = width_px / 2.0 - (bounds[0] + bounds[2]) * hex_radius_px / 2.0
    origin_y = height_px / 2.0 - (bounds[1] + bounds[3]) * hex_radius_px / 2.0
    unwrapped_xs = [coord[0] for coord in cells]
    unwrapped_ys = [coord[1] for coord in cells]
    unwrapped_bounds = (min(unwrapped_xs), min(unwrapped_ys), max(unwrapped_xs), max(unwrapped_ys))
    canonical_to_unwrapped = {canonical: unwrapped for unwrapped, canonical in cells.items()}
    return ViewportTransform(
        geometry=geometry,
        center=center_canonical,
        radius=radius,
        is_full_overview=is_full_overview,
        zoom_scale=float(zoom_scale),
        width_px=width_px,
        height_px=height_px,
        margin_left_px=margin_x,
        margin_top_px=margin_y,
        margin_right_px=margin_x,
        margin_bottom_px=margin_y,
        hex_radius_px=hex_radius_px,
        origin_x_px=origin_x,
        origin_y_px=origin_y,
        unwrapped_bounds=unwrapped_bounds,
        canonical_rects=split_wrap_rect(unwrapped_bounds, geometry),
        unwrapped_to_canonical=MappingProxyType(dict(cells)),
        canonical_to_unwrapped=MappingProxyType(canonical_to_unwrapped),
    )


def _nearest_unwrapped(canonical: Coord, view: ViewportTransform) -> Coord:
    """为视口中缺席的规范格选择相对视口中心最近且稳定的展开副本。"""
    geometry = view.geometry
    cx, cy = view.center
    x_copies = range(-2, 3) if geometry.is_wrap_x else (0,)
    y_copies = range(-2, 3) if geometry.is_wrap_y else (0,)
    options = [
        (canonical[0] + dx * geometry.width, canonical[1] + dy * geometry.height)
        for dx in x_copies
        for dy in y_copies
    ]
    return min(
        options,
        key=lambda coord: (
            _distance_unwrapped((cx, cy), coord),
            abs(coord[0] - cx),
            abs(coord[1] - cy),
            coord[1],
            coord[0],
        ),
    )


def hex_center(coord: Coord, view: ViewportTransform) -> Point:
    """投影格心并复用视口的规范副本选择，确保跨接缝位置连续。"""
    if not isinstance(view, ViewportTransform):
        raise ValueError("view 必须是 ViewportTransform")
    unwrapped_input = _coordinate(coord, "coord")
    canonical = normalize_coord(unwrapped_input, view.geometry)
    if canonical is None:
        raise ValueError("coord 越过非卷绕地图边界")
    unwrapped = view.canonical_to_unwrapped.get(canonical)
    if unwrapped is None:
        unwrapped = _nearest_unwrapped(canonical, view)
    ux, uy = unwrapped
    x = view.origin_x_px + math.sqrt(3.0) * view.hex_radius_px * (ux + (uy & 1) * 0.5)
    y = view.origin_y_px - 1.5 * view.hex_radius_px * uy
    return x, y


def hex_vertices(coord: Coord, view: ViewportTransform) -> tuple[Point, Point, Point, Point, Point, Point]:
    """返回格子的六个尖顶顶点，按正上方起顺时针排列以复用边索引。"""
    cx, cy = hex_center(coord, view)
    radius = view.hex_radius_px
    half_width = math.sqrt(3.0) * radius / 2.0
    half_height = radius / 2.0
    return (
        (cx, cy - radius),
        (cx + half_width, cy - half_height),
        (cx + half_width, cy + half_height),
        (cx, cy + radius),
        (cx - half_width, cy + half_height),
        (cx - half_width, cy - half_height),
    )


def river_edge_segment(coord: Coord, edge: Literal["E", "SE", "SW"], view: ViewportTransform) -> Segment:
    """返回东、东南或西南方向的六边形边界线段，非法边名明确报错。"""
    vertices = hex_vertices(coord, view)
    indices = {"E": (1, 2), "SE": (2, 3), "SW": (3, 4)}.get(edge)
    if indices is None:
        raise ValueError('edge 必须是 "E"、"SE" 或 "SW"')
    return vertices[indices[0]], vertices[indices[1]]

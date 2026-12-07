"""M4-P1 单单位理想路线共享 Python 规划器与一致性合并器（`civ5_agent_console.mcp_server.path_planner`）。

模块职责：
    为 LIVE 与 MOCK 双模式提供统一、纯同步、确定性的玩家视野路径规划与字段合并能力：
    1. 六角格几何与地图卷绕工具（严格对齐 Civ5 odd-r 奇偶行规则与 `E/SE/SW` 三边河流表示）；
    2. BNW 单步通行性、可见占位与整数原始移动点成本模型（对齐 `MOVE_DENOMINATOR = 60` 与
       探针 `#77`/`#78` 回合口径，覆盖地形/地貌、丘陵、跨河、道路/铁路、登船/下船及常见晋升）；
    3. 基于 `(turn, -remaining_raw_moves, step_count)` 的确定性状态 Dijkstra 全目标规划器，
       严格恪守战争迷雾红线（仅使用玩家已探索地块，黑雾目标返回 `UNKNOWN`，已探明目标仅在
       双侧均无法经黑雾边界连通或目标格硬不可进入时返回 `UNREACHABLE`）；
    4. 原生 `NATIVE` 字段与 Python 估算字段的逐项一致性合并器，核对起点、相邻性、首回合落点
       与回合口径，冲突时保留已证实原生字段、省略冲突估算段并给出原因，同时裁剪内部辅助字段。

依赖边界与关联红线（M2-R01 / M2-R02 / M4-R03）：
    - 仅允许依赖 Python 标准库与 `civ5_agent_console.schemas`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio`、`mock_sandbox`、`runtime`、
      `server`、`sqlite_ipc` 等运行时模块，严禁调用 `print()` 或产生任何 I/O 副作用。
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import heapq
import math
from typing import Any

from civ5_agent_console.schemas import (
    ExploredTileDTO,
    PathDestinationVisibilityLiteral,
    PathFieldSourceLiteral,
    PathPlotCoordDTO,
    PathPreviewFieldSourcesDTO,
    PathPreviewTargetSpecDTO,
    PathReachabilityLiteral,
    PathWaypointDTO,
    PreviewUnitPathResultDTO,
    UnitDomainLiteral,
    UnitPathTargetPreviewDTO,
    UnitSummaryDTO,
)

# =============================================================================
# 1. BNW 移动规则核心常量（以原始移动点 MOVE_DENOMINATOR=60 为基准）
# =============================================================================

DEFAULT_MOVE_DENOMINATOR: int = 60
"""BNW 默认移动力分母（1.0 移动点 = 60 原始点，整数计算杜绝浮点误差）。"""

BASE_FLAT_COST_UNITS: int = 1
"""常规平地移动消耗倍率（1 * denom）。"""

ROUGH_TERRAIN_COST_UNITS: int = 2
"""丘陵与崎岖地貌（森林/丛林/沼泽/辐射尘）移动消耗倍率（2 * denom）。"""

ROAD_BASE_RAW_COST: int = 30
"""BNW 基础道路移动消耗（0.5 移动点 = 30 原始点）。"""

ROAD_MACHINERY_RAW_COST: int = 20
"""BNW 机械科技后道路移动消耗（1/3 移动点 = 20 原始点）。"""

RAILROAD_RAW_COST: int = 6
"""BNW 铁路移动消耗（1/10 移动点 = 6 原始点，需起终点均具未掠夺铁路）。"""

ROUGH_FEATURES: frozenset[str] = frozenset(
    {
        "FEATURE_FOREST",
        "FEATURE_JUNGLE",
        "FEATURE_MARSH",
        "FEATURE_FALLOUT",
    }
)
"""常规情况下消耗 2 移动点的崎岖地貌集合。"""

WOODSMAN_FEATURES: frozenset[str] = frozenset(
    {
        "FEATURE_FOREST",
        "FEATURE_JUNGLE",
    }
)
"""受 `PROMOTION_WOODSMAN` 减免消耗的林地地貌集合。"""

IMPASSABLE_FEATURES: frozenset[str] = frozenset({"FEATURE_ICE"})
"""默认不可通行的阻塞地貌集合（冰川等）。"""

OCEAN_TERRAINS: frozenset[str] = frozenset({"TERRAIN_OCEAN"})
"""需要进洋能力（`can_enter_ocean`）方可进入的深海地形集合。"""

MOUNTAIN_TERRAINS: frozenset[str] = frozenset({"TERRAIN_MOUNTAIN"})
"""山脉地形集合（配合 `is_mountain` 双重判定）。"""

ROAD_ROUTE_TYPES: frozenset[str] = frozenset({"ROUTE_ROAD"})
RAILROAD_ROUTE_TYPES: frozenset[str] = frozenset({"ROUTE_RAILROAD"})

# 奇偶行相邻方向偏移表（严格对齐 Civ5 odd-r 坐标与 mock_sandbox.hex_neighbors）
# 注：Civ5 中 y=0 在地图最南侧、y 向上增大，因此 y-1 为东南/西南，y+1 为东北/西北。
_EVEN_ROW_DIRS: tuple[tuple[str, int, int], ...] = (
    ("E", 1, 0),
    ("W", -1, 0),
    ("SE", 0, -1),
    ("SW", -1, -1),
    ("NE", 0, 1),
    ("NW", -1, 1),
)
_ODD_ROW_DIRS: tuple[tuple[str, int, int], ...] = (
    ("E", 1, 0),
    ("W", -1, 0),
    ("SE", 1, -1),
    ("SW", 0, -1),
    ("NE", 1, 1),
    ("NW", 0, 1),
)


# =============================================================================
# 2. 规划器内部只读输入数据结构（不直接暴露为 MCP 对外字段）
# =============================================================================


def _trunc2(value: float) -> float:
    """按模块 1 统一口径截断至 2 位小数（与 Lua `trunc2` 对齐）。"""
    return math.floor(value * 100.0 + 1e-9) / 100.0


@dataclass(frozen=True)
class AdjacentStepLegality:
    """起点周围单个实时可见（`VISIBLE`）邻格的原生合法性信号。

    对应会话 2 `CAB_Collector.PreviewUnitPath` 回执中的 `adjacent_step_legality` 项。
    """

    x: int
    y: int
    can_move_through: bool = True
    has_same_class_friendly: bool = False
    has_visible_enemy: bool = False
    can_embark_onto: bool = False
    can_disembark_onto: bool = False

    @classmethod
    def from_raw(cls, raw: Mapping[str, Any]) -> AdjacentStepLegality:
        """从 Lua/JSON 原始字典构造 `AdjacentStepLegality` 实例。"""
        return cls(
            x=int(raw["x"]),
            y=int(raw["y"]),
            can_move_through=bool(raw.get("can_move_through", True)),
            has_same_class_friendly=bool(raw.get("has_same_class_friendly", False)),
            has_visible_enemy=bool(raw.get("has_visible_enemy", False)),
            can_embark_onto=bool(raw.get("can_embark_onto", False)),
            can_disembark_onto=bool(raw.get("can_disembark_onto", False)),
        )


@dataclass(frozen=True)
class UnitMovementProfile:
    """单单位权威移动能力画像（供 LIVE 消费 Lua 回执与 MOCK 沙盘共用）。

    为什么要独立封装画像：
        BNW 无安全无头多回合寻路 API，会话 2 采集的只读移动能力元数据全部汇聚于此，
        使 Python 规划器无需感知底层来自 LIVE SQLite 还是 MOCK 内存沙盘。
    """

    unit_type: str = "UNIT_UNKNOWN"
    domain: UnitDomainLiteral = "LAND"
    is_combat_unit: bool = True
    move_denominator: int = DEFAULT_MOVE_DENOMINATOR
    raw_moves_left: int = 120
    raw_max_moves: int = 120
    is_embarked: bool = False
    can_embark: bool = False
    can_enter_ocean: bool = False
    flat_movement_cost: bool = False
    ignore_terrain_cost: bool = False
    can_move_impassable: bool = False
    can_move_all_terrain: bool = False
    active_promotions: tuple[str, ...] = ()
    adjacent_step_legality: tuple[AdjacentStepLegality, ...] = ()

    @property
    def moves_left(self) -> float:
        """当前剩余移动力（浮点展示口径，截断至 2 位小数）。"""
        denom = max(1, self.move_denominator)
        return _trunc2(max(0, self.raw_moves_left) / denom)

    @property
    def max_moves(self) -> float:
        """每回合最大移动力（浮点展示口径，截断至 2 位小数）。"""
        denom = max(1, self.move_denominator)
        return _trunc2(max(0, self.raw_max_moves) / denom)

    def has_promotion(self, promotion_type: str) -> bool:
        """判断单位是否持有指定晋升类型标识。"""
        return promotion_type in self.active_promotions

    def adjacent_legality_map(self) -> dict[tuple[int, int], AdjacentStepLegality]:
        """构建按坐标索引的可见邻格原生合法性查找表。"""
        return {(item.x, item.y): item for item in self.adjacent_step_legality}

    @classmethod
    def from_raw_profile(cls, raw: Mapping[str, Any]) -> UnitMovementProfile:
        """从会话 2 `CAB_Collector.PreviewUnitPath` 回执中的 `unit_movement_profile` 构造画像。"""
        denom = max(1, int(raw.get("move_denominator", DEFAULT_MOVE_DENOMINATOR)))
        domain_raw = str(raw.get("domain", "LAND")).upper()
        domain: UnitDomainLiteral = (
            domain_raw if domain_raw in ("LAND", "AIR", "SEA") else "LAND"  # type: ignore[assignment]
        )

        raw_promos = raw.get("active_promotions")
        promotions: tuple[str, ...] = ()
        if isinstance(raw_promos, Sequence) and not isinstance(raw_promos, (str, bytes)):
            promotions = tuple(str(p) for p in raw_promos if isinstance(p, str))

        raw_adj = raw.get("adjacent_step_legality")
        adj_items: list[AdjacentStepLegality] = []
        if isinstance(raw_adj, Sequence) and not isinstance(raw_adj, (str, bytes)):
            for item in raw_adj:
                if isinstance(item, Mapping) and "x" in item and "y" in item:
                    adj_items.append(AdjacentStepLegality.from_raw(item))

        return cls(
            unit_type=str(raw.get("unit_type", "UNIT_UNKNOWN")),
            domain=domain,
            is_combat_unit=bool(raw.get("is_combat_unit", True)),
            move_denominator=denom,
            raw_moves_left=max(0, int(raw.get("raw_moves_left", 0))),
            raw_max_moves=max(0, int(raw.get("raw_max_moves", 0))),
            is_embarked=bool(raw.get("is_embarked", False)),
            can_embark=bool(raw.get("can_embark", False)),
            can_enter_ocean=bool(raw.get("can_enter_ocean", False)),
            flat_movement_cost=bool(raw.get("flat_movement_cost", False)),
            ignore_terrain_cost=bool(raw.get("ignore_terrain_cost", False)),
            can_move_impassable=bool(raw.get("can_move_impassable", False)),
            can_move_all_terrain=bool(raw.get("can_move_all_terrain", False)),
            active_promotions=promotions,
            adjacent_step_legality=tuple(adj_items),
        )

    @classmethod
    def from_unit_summary(
        cls,
        unit: UnitSummaryDTO,
        *,
        move_denominator: int = DEFAULT_MOVE_DENOMINATOR,
        is_embarked: bool = False,
        can_embark: bool = False,
        can_enter_ocean: bool = False,
        flat_movement_cost: bool = False,
        ignore_terrain_cost: bool = False,
        can_move_impassable: bool = False,
        can_move_all_terrain: bool = False,
        active_promotions: Sequence[str] = (),
        adjacent_step_legality: Sequence[AdjacentStepLegality] = (),
    ) -> UnitMovementProfile:
        """从 `UnitSummaryDTO` 构造移动能力画像（供 MOCK 沙盘与单元测试复用）。"""
        denom = max(1, move_denominator)
        is_combat = (unit.combat_str > 0) or (unit.ranged_str > 0)
        return cls(
            unit_type=unit.unit_type,
            domain=unit.domain,
            is_combat_unit=is_combat,
            move_denominator=denom,
            raw_moves_left=max(0, int(round(unit.moves_left * denom))),
            raw_max_moves=max(0, int(round(unit.max_moves * denom))),
            is_embarked=is_embarked,
            can_embark=can_embark,
            can_enter_ocean=can_enter_ocean,
            flat_movement_cost=flat_movement_cost,
            ignore_terrain_cost=ignore_terrain_cost,
            can_move_impassable=can_move_impassable,
            can_move_all_terrain=can_move_all_terrain,
            active_promotions=tuple(active_promotions),
            adjacent_step_legality=tuple(adjacent_step_legality),
        )


@dataclass(frozen=True)
class MapGridMeta:
    """地图尺寸、卷绕属性与全局移动规则开关。"""

    map_width: int
    map_height: int
    is_wrap_x: bool = False
    is_wrap_y: bool = False
    active_player_id: int | None = None
    road_raw_cost: int = ROAD_BASE_RAW_COST
    railroad_raw_cost: int = RAILROAD_RAW_COST
    has_river_bridge: bool = False
    impassable_owner_ids: frozenset[int] = frozenset()


@dataclass(frozen=True)
class PathPlannerInput:
    """单单位理想路线规划器的完整只读输入上下文。"""

    unit_id: int
    origin_x: int
    origin_y: int
    profile: UnitMovementProfile
    map_meta: MapGridMeta
    explored_tiles: Mapping[tuple[int, int], ExploredTileDTO]
    ignore_friendly_blocking: bool = True


# =============================================================================
# 3. 六角格几何、卷绕与三边河流判定函数
# =============================================================================


def is_in_bounds(x: int, y: int, map_meta: MapGridMeta) -> bool:
    """判断原始坐标 `(x, y)` 是否位于地图网格边界内（对齐 Lua `Map.GetPlot`）。"""
    if map_meta.map_width > 0 and not (0 <= x < map_meta.map_width):
        return False
    if map_meta.map_height > 0 and not (0 <= y < map_meta.map_height):
        return False
    return True


def normalize_plot_coord(x: int, y: int, map_meta: MapGridMeta) -> tuple[int, int] | None:
    """按地图 X/Y 轴卷绕规则将候选邻格坐标规范化至合法网格坐标，越界返回 `None`。"""
    nx = x
    ny = y
    if map_meta.map_width > 0:
        if map_meta.is_wrap_x:
            nx = nx % map_meta.map_width
        elif not (0 <= nx < map_meta.map_width):
            return None
    if map_meta.map_height > 0:
        if map_meta.is_wrap_y:
            ny = ny % map_meta.map_height
        elif not (0 <= ny < map_meta.map_height):
            return None
    return (nx, ny)


def hex_neighbors_with_dir(x: int, y: int, map_meta: MapGridMeta) -> list[tuple[str, int, int]]:
    """按 Civ5 odd-r 奇偶行规则返回 `(x, y)` 的全部合法相邻格及其方向标签。

    返回列表元素为 `(direction, nx, ny)`，其中 `direction` 取自
    `"E" | "W" | "SE" | "SW" | "NE" | "NW"`，自动处理 X/Y 卷绕并去重。
    """
    offsets = _EVEN_ROW_DIRS if (y & 1) == 0 else _ODD_ROW_DIRS
    result: list[tuple[str, int, int]] = []
    seen: set[tuple[int, int]] = set()
    for direction, dx, dy in offsets:
        norm = normalize_plot_coord(x + dx, y + dy, map_meta)
        if norm is None or norm == (x, y) or norm in seen:
            continue
        seen.add(norm)
        result.append((direction, norm[0], norm[1]))
    return result


def are_plots_adjacent(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    map_meta: MapGridMeta,
) -> bool:
    """判断两坐标在给定地图卷绕规则下是否严格相邻（距离为 1）。"""
    if (x1, y1) == (x2, y2):
        return False
    return any((nx, ny) == (x2, y2) for _, nx, ny in hex_neighbors_with_dir(x1, y1, map_meta))


def is_river_crossing(
    from_tile: ExploredTileDTO,
    to_tile: ExploredTileDTO,
    direction: str,
) -> bool:
    """根据 Civ5 无冗余三边河流表示（`E` / `SE` / `SW`）对称判定从 `from_tile` 走向 `to_tile` 是否跨河。

    原理：
        - 向东（`E`）、东南（`SE`）、西南（`SW`）移动时，共享边归属起点格的 `river_edges`；
        - 向西（`W`）、西北（`NW`）、东北（`NE`）移动时，共享边分别归属目标格的 `E`、`SE`、`SW`。
    """
    if direction == "E":
        return "E" in from_tile.river_edges
    if direction == "SE":
        return "SE" in from_tile.river_edges
    if direction == "SW":
        return "SW" in from_tile.river_edges
    if direction == "W":
        return "E" in to_tile.river_edges
    if direction == "NW":
        return "SE" in to_tile.river_edges
    if direction == "NE":
        return "SW" in to_tile.river_edges
    return False


# =============================================================================
# 4. 地块通行性、可见占位与单步移动成本模型
# =============================================================================


def _is_friendly_city(tile: ExploredTileDTO, active_player_id: int | None) -> bool:
    """判断地块上是否存在己方（非敌对）城市。"""
    if tile.city is None:
        return False
    if tile.city.is_hostile:
        return False
    if active_player_id is not None:
        return tile.city.owner_id == active_player_id
    return True


def _has_hostile_city(tile: ExploredTileDTO, active_player_id: int | None) -> bool:
    """判断地块上是否存在不可直接驶入的敌对或非己方城市。"""
    if tile.city is None:
        return False
    if tile.city.is_hostile:
        return True
    if active_player_id is not None and tile.city.owner_id != active_player_id:
        return True
    return False


def _has_visible_enemy_unit(tile: ExploredTileDTO) -> bool:
    """仅对实时可见（`VISIBLE`）地块检测是否存在可见敌军。"""
    if tile.visibility != "VISIBLE":
        return False
    if tile.enemy_unit is not None:
        return True
    return bool(tile.enemy_units)


def _has_visible_same_class_friendly(
    tile: ExploredTileDTO,
    is_combat_unit: bool,
    self_unit_id: int,
) -> bool:
    """仅对实时可见（`VISIBLE`）地块检测是否存在除自身外的同层友军（战斗 vs 平民）。"""
    if tile.visibility != "VISIBLE":
        return False
    if tile.friendly_units is not None:
        return any(
            u.unit_id != self_unit_id and u.is_combat == is_combat_unit
            for u in tile.friendly_units
        )
    # 兼容仅填充主单位 ID 的精简快照
    if tile.friendly_unit_id is not None and tile.friendly_unit_id != self_unit_id:
        return True
    return False


def _has_active_route(tile: ExploredTileDTO) -> str | None:
    """返回地块上当前可用的已知道路类型（`ROUTE_ROAD` / `ROUTE_RAILROAD`），掠夺或缺失返回 `None`。

    迷雾口径：
        - 若 `is_route_pillaged is True`（已证实被掠夺），道路失效返回 `None`；
        - 若 `is_route_pillaged is None`（`REVEALED_FOG` 中无法查实时掠夺态），在 `route_type`
          已揭盲的前提下沿用玩家上次可知道路。
    """
    if tile.is_water or tile.route_type is None:
        return None
    if tile.is_route_pillaged is True:
        return None
    if tile.route_type in ROAD_ROUTE_TYPES or tile.route_type in RAILROAD_ROUTE_TYPES:
        return tile.route_type
    return None


def check_tile_passability(
    tile: ExploredTileDTO,
    profile: UnitMovementProfile,
    map_meta: MapGridMeta,
    *,
    self_unit_id: int,
    is_destination: bool,
    ignore_friendly_blocking: bool,
) -> tuple[bool, str | None]:
    """判定指定已探索地块对单位的静态地形通行性与实时可见占位合法性。

    参数：
        tile: 目标已探索地块快照。
        profile: 单位权威移动能力画像。
        map_meta: 地图元数据与禁入文明集合。
        self_unit_id: 当前规划单位 ID（避免将自身误判为友军阻挡）。
        is_destination: 当前检查是否作为最终停留终点。
        ignore_friendly_blocking: 是否允许假设可让路友军腾位。

    返回：
        `(is_passable, blocked_reason)`。可进入时返回 `(True, None)`。
    """
    can_ignore_impassable = (
        profile.can_move_impassable
        or profile.can_move_all_terrain
        or profile.has_promotion("PROMOTION_HOVERING_UNIT")
        or profile.has_promotion("PROMOTION_CAN_MOVE_IMPASSABLE")
    )

    # 1. 不可通行地形与地貌（山脉、冰川等）
    if tile.is_mountain or tile.terrain in MOUNTAIN_TERRAINS:
        if not can_ignore_impassable:
            return (False, "IMPASSABLE_MOUNTAIN")
    if tile.feature in IMPASSABLE_FEATURES and not can_ignore_impassable:
        return (False, "IMPASSABLE_FEATURE")

    # 2. 外交领土封锁（仅在调用方明确提供无开放边界/敌对文明集合时启用）
    if (
        tile.owner_id >= 0
        and tile.owner_id != map_meta.active_player_id
        and tile.owner_id in map_meta.impassable_owner_ids
    ):
        return (False, "BLOCKED_BY_CLOSED_BORDERS")

    # 3. 作战域通行检查（LAND vs SEA；AIR 在外层按不支持规则统一处理）
    if profile.domain == "LAND":
        if tile.is_water:
            if not profile.can_embark and not profile.can_move_all_terrain:
                return (False, "CANNOT_EMBARK")
            if tile.terrain in OCEAN_TERRAINS and not profile.can_enter_ocean and not profile.can_move_all_terrain:
                return (False, "CANNOT_ENTER_OCEAN")
    elif profile.domain == "SEA":
        if not tile.is_water and not _is_friendly_city(tile, map_meta.active_player_id):
            return (False, "SEA_UNIT_CANNOT_ENTER_LAND")
        if tile.terrain in OCEAN_TERRAINS and not profile.can_enter_ocean:
            return (False, "CANNOT_ENTER_OCEAN")

    # 4. 敌方城市与实时可见敌军阻挡（理想移动路线不隐含发起攻击）
    if _has_hostile_city(tile, map_meta.active_player_id):
        return (False, "BLOCKED_BY_HOSTILE_CITY")
    if _has_visible_enemy_unit(tile):
        return (False, "BLOCKED_BY_VISIBLE_ENEMY")

    # 5. 实时可见同层友军占位：ignore_friendly_blocking=False 时终点不可停留
    if (
        is_destination
        and not ignore_friendly_blocking
        and _has_visible_same_class_friendly(tile, profile.is_combat_unit, self_unit_id)
    ):
        return (False, "BLOCKED_BY_FRIENDLY_UNIT")

    return (True, None)


def compute_step_transition(
    from_tile: ExploredTileDTO,
    to_tile: ExploredTileDTO,
    direction: str,
    cur_turn: int,
    cur_raw_moves: int,
    profile: UnitMovementProfile,
    map_meta: MapGridMeta,
    *,
    is_origin_step: bool,
    ignore_friendly_blocking: bool,
    adj_legality_map: Mapping[tuple[int, int], AdjacentStepLegality],
) -> tuple[int, int] | None:
    """计算从 `from_tile` 单步迈入 `to_tile` 后的 `(next_turn, next_raw_moves)` 状态。

    遵循 BNW 核心移动法则：
        - 若当前 `cur_raw_moves <= 0`，自动切换至 `cur_turn + 1` 并恢复 `raw_max_moves` 后再行进
          （严格对齐探针 `#77`/`#78`：零移动力单位首步落在 T2）；
        - 陆地与水域切换（登船/下船）消耗本回合全部剩余移动力；
        - 有效未掠夺道路/铁路仅在起终点均为陆地且双端皆具备道路时生效；
        - 无道路/桥梁时跨河消耗本回合全部剩余移动力（`PROMOTION_AMPHIBIOUS` 免疫）；
        - 最小可走一步规则：只要本步可用移动力 > 0，总可进入合法邻格，剩余移动力下限为 0。
    """
    if profile.raw_max_moves <= 0:
        return None

    # 原生通行判定可能依赖视野外单位，只采信已过滤的可见敌军标记。
    if is_origin_step:
        adj = adj_legality_map.get((to_tile.x, to_tile.y))
        if adj is not None and adj.has_visible_enemy:
            return None

    # 1. 回合推进与本步可用移动力
    if cur_raw_moves <= 0:
        turn_for_step = cur_turn + 1
        avail_moves = profile.raw_max_moves
    else:
        turn_for_step = cur_turn
        avail_moves = cur_raw_moves

    # 2. 陆军登船/下船：水陆切换消耗本回合全部剩余移动力
    if profile.domain == "LAND" and (from_tile.is_water != to_tile.is_water):
        return (turn_for_step, 0)

    denom = max(1, profile.move_denominator)

    # 3. 道路 / 铁路加速（仅陆地间且双端均有未掠夺道路/铁路时生效）
    from_route = _has_active_route(from_tile)
    to_route = _has_active_route(to_tile)
    has_connected_route = (from_route is not None) and (to_route is not None)
    crossing_river = (not from_tile.is_water) and (not to_tile.is_water) and is_river_crossing(
        from_tile, to_tile, direction
    )

    if has_connected_route:
        if crossing_river and not map_meta.has_river_bridge and not profile.has_promotion("PROMOTION_AMPHIBIOUS"):
            # 无工程学桥梁时跨河仍耗尽本回合剩余移动力
            return (turn_for_step, 0)
        if from_route in RAILROAD_ROUTE_TYPES and to_route in RAILROAD_ROUTE_TYPES:
            step_cost = max(1, map_meta.railroad_raw_cost)
        else:
            step_cost = max(1, map_meta.road_raw_cost)
        return (turn_for_step, max(0, avail_moves - step_cost))

    # 4. 非道路跨河惩罚（除非持有两栖晋升）
    if crossing_river and not profile.has_promotion("PROMOTION_AMPHIBIOUS"):
        return (turn_for_step, 0)

    # 5. 基础地形与地貌移动消耗（单位为整数原始移动点）
    if to_tile.is_water:
        step_cost = BASE_FLAT_COST_UNITS * denom
    elif profile.flat_movement_cost or profile.ignore_terrain_cost:
        step_cost = BASE_FLAT_COST_UNITS * denom
    else:
        is_rough_hill = to_tile.is_hills and not profile.has_promotion("PROMOTION_ALTITUDE_TRAINING")
        is_rough_feature = (
            to_tile.feature in ROUGH_FEATURES
            and not (to_tile.feature in WOODSMAN_FEATURES and profile.has_promotion("PROMOTION_WOODSMAN"))
        )
        cost_units = ROUGH_TERRAIN_COST_UNITS if (is_rough_hill or is_rough_feature) else BASE_FLAT_COST_UNITS
        step_cost = cost_units * denom

    return (turn_for_step, max(0, avail_moves - step_cost))


# =============================================================================
# 5. 确定性玩家视野 Dijkstra 规划器与双侧黑雾边界判定
# =============================================================================


_MovementState = tuple[int, int, int]  # x、y、剩余原始移动点


def _compute_origin_reachability(
    planner_input: PathPlannerInput,
) -> tuple[
    dict[tuple[int, int], _MovementState],
    dict[_MovementState, tuple[int, int]],
    dict[_MovementState, _MovementState],
    bool,
]:
    """按格和剩余移动力保留状态，允许在合法停靠格等候后穿越友军占位。"""
    origin = (planner_input.origin_x, planner_input.origin_y)
    profile = planner_input.profile
    map_meta = planner_input.map_meta
    tiles = planner_input.explored_tiles
    adj_map = profile.adjacent_legality_map()

    initial_state = (*origin, profile.raw_moves_left)
    arrivals = {initial_state: (1, 0)}
    best_state: dict[tuple[int, int], _MovementState] = {}
    parent_map: dict[_MovementState, _MovementState] = {}
    origin_touches_unexplored = False

    # 堆元素：(turn, -rem_raw_moves, step_count, y, x) —— 追加 (y, x) 确保完全确定性破平
    heap: list[tuple[int, int, int, int, int]] = [
        (1, -profile.raw_moves_left, 0, origin[1], origin[0])
    ]

    while heap:
        cur_turn, neg_rem, cur_steps, cy, cx = heapq.heappop(heap)
        cur_coord = (cx, cy)
        cur_rem = -neg_rem
        state = (cx, cy, cur_rem)
        if arrivals[state] != (cur_turn, cur_steps):
            continue
        if planner_input.ignore_friendly_blocking and cur_coord in best_state:
            continue
        best_state.setdefault(cur_coord, state)

        cur_tile = tiles.get(cur_coord)
        if cur_tile is None:
            continue

        # 满移动力无需再等待，零移动力由正常步进换回合。
        if (
            not planner_input.ignore_friendly_blocking
            and 0 < cur_rem < profile.raw_max_moves
            and not _has_visible_same_class_friendly(cur_tile, profile.is_combat_unit, planner_input.unit_id)
        ):
            rested = (cx, cy, profile.raw_max_moves)
            rested_arrival = (cur_turn + 1, cur_steps)
            if rested not in arrivals or rested_arrival < arrivals[rested]:
                arrivals[rested] = rested_arrival
                parent_map[rested] = state
                heapq.heappush(heap, (cur_turn + 1, -profile.raw_max_moves, cur_steps, cy, cx))

        for direction, nx, ny in hex_neighbors_with_dir(cx, cy, map_meta):
            next_coord = (nx, ny)
            next_tile = tiles.get(next_coord)
            if next_tile is None:
                # 起点可达连通分量接触到了未探索黑雾格
                origin_touches_unexplored = True
                continue

            passable, _ = check_tile_passability(
                next_tile,
                profile,
                map_meta,
                self_unit_id=planner_input.unit_id,
                is_destination=False,
                ignore_friendly_blocking=planner_input.ignore_friendly_blocking,
            )
            if not passable:
                continue

            transition = compute_step_transition(
                cur_tile,
                next_tile,
                direction,
                cur_turn,
                cur_rem,
                profile,
                map_meta,
                is_origin_step=(cur_coord == origin),
                ignore_friendly_blocking=planner_input.ignore_friendly_blocking,
                adj_legality_map=adj_map,
            )
            if transition is None:
                continue

            next_turn, next_rem = transition

            # 当 ignore_friendly_blocking=False 时，允许在仍有剩余移动力时穿越同层友军格，
            # 但禁止在同层友军格耗尽移动力结束回合
            if (
                not planner_input.ignore_friendly_blocking
                and next_rem == 0
                and _has_visible_same_class_friendly(next_tile, profile.is_combat_unit, planner_input.unit_id)
            ):
                continue

            next_state = (nx, ny, next_rem)
            arrival = (next_turn, cur_steps + 1)
            if next_state not in arrivals or arrival < arrivals[next_state]:
                arrivals[next_state] = arrival
                parent_map[next_state] = state
                heapq.heappush(heap, (next_turn, -next_rem, cur_steps + 1, ny, nx))

    return best_state, arrivals, parent_map, origin_touches_unexplored


def _target_touches_unexplored_frontier(
    target_coord: tuple[int, int],
    planner_input: PathPlannerInput,
) -> bool:
    """从不可达但自身可进入的已探明目标格做局部连通性 BFS，检测其连通分量是否接触黑雾边界。

    为什么要做双侧边界判定：
        依据《M4-P1工作计划》与《M4前置上下游整改方案》红线：已探明目标只有在证实完全封死
        （起点或目标任一侧连通分量不接触黑雾）时才返回 `UNREACHABLE`；若双侧均接触未探索黑雾，
        则未探明区域仍可能连接两者，必须返回 `UNKNOWN`。
    """
    tiles = planner_input.explored_tiles
    map_meta = planner_input.map_meta
    profile = planner_input.profile

    visited: set[tuple[int, int]] = {target_coord}
    queue: deque[tuple[int, int]] = deque([target_coord])

    while queue:
        cx, cy = queue.popleft()
        for _, nx, ny in hex_neighbors_with_dir(cx, cy, map_meta):
            nxt = (nx, ny)
            if nxt in visited:
                continue
            nxt_tile = tiles.get(nxt)
            if nxt_tile is None:
                return True
            passable, _ = check_tile_passability(
                nxt_tile,
                profile,
                map_meta,
                self_unit_id=planner_input.unit_id,
                is_destination=False,
                ignore_friendly_blocking=planner_input.ignore_friendly_blocking,
            )
            if not passable:
                continue
            visited.add(nxt)
            queue.append(nxt)

    return False


def _reconstruct_waypoints(
    target: _MovementState,
    arrivals: Mapping[_MovementState, tuple[int, int]],
    parent_map: Mapping[_MovementState, _MovementState],
) -> list[PathWaypointDTO]:
    """回溯实际移动的坐标与回合，等待状态不产生同格航点。"""
    waypoints: list[PathWaypointDTO] = []
    cur = target
    while cur in parent_map:
        prev = parent_map[cur]
        if cur[:2] != prev[:2]:
            waypoints.append(PathWaypointDTO(x=cur[0], y=cur[1], turn=arrivals[cur][0]))
        cur = prev
    waypoints.reverse()
    return waypoints


def _build_origin_same_tile_preview(
    origin_x: int,
    origin_y: int,
    target_spec: PathPreviewTargetSpecDTO,
    dest_visibility: PathDestinationVisibilityLiteral,
    source: PathFieldSourceLiteral,
) -> UnitPathTargetPreviewDTO:
    """构造原地同格目标的标准回执项（ETA=0、next_step=None、turn1_end=origin、waypoints=[]）。"""
    return UnitPathTargetPreviewDTO(
        target_x=target_spec.target_x,
        target_y=target_spec.target_y,
        label=target_spec.label,
        destination_visibility=dest_visibility,
        reachability="REACHABLE",
        next_step=None,
        turn1_end=PathPlotCoordDTO(x=origin_x, y=origin_y),
        estimated_turns=0,
        waypoints=[],
        blocked_reason=None,
        sources=PathPreviewFieldSourcesDTO(
            reachability=source,
            next_step=source,
            turn1_end=source,
            estimated_turns=source,
            waypoints=source,
        ),
    )


def plan_unit_paths(
    planner_input: PathPlannerInput,
    targets: Sequence[PathPreviewTargetSpecDTO],
    *,
    estimate_source: PathFieldSourceLiteral = "PYTHON_ESTIMATE",
) -> list[UnitPathTargetPreviewDTO]:
    """针对 1~16 个目标执行单单位玩家视野理想路线规划，严格按输入顺序返回结果。

    参数：
        planner_input: 规划器只读输入上下文（起点、单位移动画像、地图元数据与已探索地块表）。
        targets: 有序目标规格列表。
        estimate_source: 规划器产出字段的来源标签（默认 `"PYTHON_ESTIMATE"`）。

    返回：
        与 `targets` 一一对应且顺序完全一致的 `list[UnitPathTargetPreviewDTO]`。
    """
    origin = (planner_input.origin_x, planner_input.origin_y)
    profile = planner_input.profile
    map_meta = planner_input.map_meta
    tiles = planner_input.explored_tiles

    origin_tile = tiles.get(origin)
    unsupported_reason: str | None = None
    unsupported_reachability: PathReachabilityLiteral = "UNKNOWN"

    if profile.domain == "AIR":
        unsupported_reason = "UNSUPPORTED_AIR_DOMAIN"
        unsupported_reachability = "UNKNOWN"
    elif profile.raw_max_moves <= 0:
        unsupported_reason = "ZERO_MAX_MOVES"
        unsupported_reachability = "UNREACHABLE"
    elif origin_tile is None:
        unsupported_reason = "MISSING_ORIGIN_TILE"
        unsupported_reachability = "UNKNOWN"

    best_state: dict[tuple[int, int], _MovementState] = {}
    arrivals: dict[_MovementState, tuple[int, int]] = {}
    parent_map: dict[_MovementState, _MovementState] = {}
    origin_touches_unexplored = False

    if unsupported_reason is None:
        best_state, arrivals, parent_map, origin_touches_unexplored = _compute_origin_reachability(planner_input)

    results: list[UnitPathTargetPreviewDTO] = []
    for spec in targets:
        tx, ty = spec.target_x, spec.target_y

        # 1. 越界检查
        if not is_in_bounds(tx, ty, map_meta):
            results.append(
                UnitPathTargetPreviewDTO(
                    target_x=tx,
                    target_y=ty,
                    label=spec.label,
                    destination_visibility="UNEXPLORED",
                    reachability="UNREACHABLE",
                    blocked_reason="TARGET_OUT_OF_BOUNDS",
                    sources=PathPreviewFieldSourcesDTO(reachability=estimate_source),
                )
            )
            continue

        # 2. 未探索黑雾检查（绝不猜测黑雾内地形与可达性）
        target_tile = tiles.get((tx, ty))
        if target_tile is None:
            results.append(
                UnitPathTargetPreviewDTO(
                    target_x=tx,
                    target_y=ty,
                    label=spec.label,
                    destination_visibility="UNEXPLORED",
                    reachability="UNKNOWN",
                    blocked_reason="TARGET_UNEXPLORED",
                    sources=PathPreviewFieldSourcesDTO(reachability=estimate_source),
                )
            )
            continue

        dest_vis: PathDestinationVisibilityLiteral = target_tile.visibility

        # 3. 原地同格（无论域/移动力如何，原地恒为 REACHABLE 且 ETA=0）
        if (tx, ty) == origin:
            results.append(
                _build_origin_same_tile_preview(
                    origin[0], origin[1], spec, dest_vis, estimate_source
                )
            )
            continue

        # 4. 不支持逐格寻路或输入不完整降级
        if unsupported_reason is not None:
            turn1_end = PathPlotCoordDTO(x=origin[0], y=origin[1]) if profile.raw_moves_left <= 0 else None
            turn1_src: PathFieldSourceLiteral = estimate_source if turn1_end is not None else "UNKNOWN"
            results.append(
                UnitPathTargetPreviewDTO(
                    target_x=tx,
                    target_y=ty,
                    label=spec.label,
                    destination_visibility=dest_vis,
                    reachability=unsupported_reachability,
                    turn1_end=turn1_end,
                    blocked_reason=unsupported_reason,
                    sources=PathPreviewFieldSourcesDTO(
                        reachability=estimate_source if unsupported_reachability == "UNREACHABLE" else "UNKNOWN",
                        turn1_end=turn1_src,
                    ),
                )
            )
            continue

        # 5. 目标格作为最终停留终点的静态/占位合法性检查
        dest_passable, dest_block_reason = check_tile_passability(
            target_tile,
            profile,
            map_meta,
            self_unit_id=planner_input.unit_id,
            is_destination=True,
            ignore_friendly_blocking=planner_input.ignore_friendly_blocking,
        )
        if not dest_passable:
            turn1_end = PathPlotCoordDTO(x=origin[0], y=origin[1]) if profile.raw_moves_left <= 0 else None
            turn1_src = estimate_source if turn1_end is not None else "UNKNOWN"
            results.append(
                UnitPathTargetPreviewDTO(
                    target_x=tx,
                    target_y=ty,
                    label=spec.label,
                    destination_visibility=dest_vis,
                    reachability="UNREACHABLE",
                    turn1_end=turn1_end,
                    blocked_reason=dest_block_reason,
                    sources=PathPreviewFieldSourcesDTO(
                        reachability=estimate_source,
                        turn1_end=turn1_src,
                    ),
                )
            )
            continue

        # 6. 检查 Dijkstra 是否已到达目标格
        target_coord = (tx, ty)
        if target_coord in best_state:
            waypoints = _reconstruct_waypoints(best_state[target_coord], arrivals, parent_map)
            next_step = PathPlotCoordDTO(x=waypoints[0].x, y=waypoints[0].y) if waypoints else None
            # 首回合落点：取最后一个 turn == 1 的航点；若无（如 moves_left==0），首回合末停在起点
            t1_waypoints = [wp for wp in waypoints if wp.turn == 1]
            if t1_waypoints:
                turn1_end = PathPlotCoordDTO(x=t1_waypoints[-1].x, y=t1_waypoints[-1].y)
            else:
                turn1_end = PathPlotCoordDTO(x=origin[0], y=origin[1])
            eta = waypoints[-1].turn if waypoints else 0

            results.append(
                UnitPathTargetPreviewDTO(
                    target_x=tx,
                    target_y=ty,
                    label=spec.label,
                    destination_visibility=dest_vis,
                    reachability="REACHABLE",
                    next_step=next_step,
                    turn1_end=turn1_end,
                    estimated_turns=eta,
                    waypoints=waypoints,
                    blocked_reason=None,
                    sources=PathPreviewFieldSourcesDTO(
                        reachability=estimate_source,
                        next_step=estimate_source,
                        turn1_end=estimate_source,
                        estimated_turns=estimate_source,
                        waypoints=estimate_source,
                    ),
                )
            )
            continue

        # 7. 未在已探索图中到达：通过双侧黑雾边界判定 UNKNOWN vs UNREACHABLE
        may_connect_via_fog = origin_touches_unexplored and _target_touches_unexplored_frontier(
            target_coord, planner_input
        )
        reachability: PathReachabilityLiteral = "UNKNOWN" if may_connect_via_fog else "UNREACHABLE"
        blocked_reason = "UNEXPLORED_FRONTIER_MAY_CONNECT" if may_connect_via_fog else "NO_PASSABLE_ROUTE"
        turn1_end = PathPlotCoordDTO(x=origin[0], y=origin[1]) if profile.raw_moves_left <= 0 else None
        turn1_src = estimate_source if turn1_end is not None else "UNKNOWN"

        results.append(
            UnitPathTargetPreviewDTO(
                target_x=tx,
                target_y=ty,
                label=spec.label,
                destination_visibility=dest_vis,
                reachability=reachability,
                turn1_end=turn1_end,
                blocked_reason=blocked_reason,
                sources=PathPreviewFieldSourcesDTO(
                    reachability=estimate_source,
                    turn1_end=turn1_src,
                ),
            )
        )

    return results


# =============================================================================
# 6. 原生 NATIVE 字段与 Python 估算一致性合并器
# =============================================================================


def _coerce_target_dto(raw: Mapping[str, Any] | UnitPathTargetPreviewDTO) -> UnitPathTargetPreviewDTO:
    """将 Lua/dict 原生目标回执安全转换为 `UnitPathTargetPreviewDTO`（自动忽略内部辅助键）。"""
    if isinstance(raw, UnitPathTargetPreviewDTO):
        return raw
    payload = dict(raw)
    # 兼容 Lua 5.1 空表序列化为 `{}` 的场景（DEV-05）
    if isinstance(payload.get("waypoints"), Mapping) and not payload["waypoints"]:
        payload["waypoints"] = []
    return UnitPathTargetPreviewDTO.model_validate(payload)


def _validate_waypoints_geometry(
    origin_x: int,
    origin_y: int,
    target_x: int,
    target_y: int,
    waypoints: Sequence[PathWaypointDTO],
    map_meta: MapGridMeta,
) -> bool:
    """校验非空航点序列是否满足：首步与起点相邻、逐格相邻、末点等于目标格、回合单调非减。"""
    if not waypoints:
        return False
    prev_x, prev_y = origin_x, origin_y
    prev_turn = 1
    for idx, wp in enumerate(waypoints):
        if not are_plots_adjacent(prev_x, prev_y, wp.x, wp.y, map_meta):
            return False
        if idx > 0 and wp.turn < prev_turn:
            return False
        prev_x, prev_y = wp.x, wp.y
        prev_turn = wp.turn
    return (waypoints[-1].x, waypoints[-1].y) == (target_x, target_y)


def _expected_turn1_end_from_waypoints(
    origin_x: int,
    origin_y: int,
    waypoints: Sequence[PathWaypointDTO],
) -> PathPlotCoordDTO:
    """根据有序航点推导首回合末落点（无 turn==1 航点时为起点）。"""
    t1_wps = [wp for wp in waypoints if wp.turn == 1]
    if t1_wps:
        return PathPlotCoordDTO(x=t1_wps[-1].x, y=t1_wps[-1].y)
    return PathPlotCoordDTO(x=origin_x, y=origin_y)


def merge_native_and_estimated_target_preview(
    origin_x: int,
    origin_y: int,
    map_meta: MapGridMeta,
    native_raw: Mapping[str, Any] | UnitPathTargetPreviewDTO,
    estimated: UnitPathTargetPreviewDTO | None,
) -> UnitPathTargetPreviewDTO:
    """合并单目标的原生 `NATIVE` 字段与 Python 估算字段，并执行严格一致性核验。

    合并与冲突处理原则（对齐《M4-P1工作计划》）：
        1. 逐字段优先采用 `native.sources.<field> == "NATIVE"` 的已证实原生字段，
           其余字段回退至 `estimated`；
        2. 核对起点原地口径、相邻性、首步与航点一致性、首回合落点一致性与回合口径；
        3. 若估算字段与已证实原生字段或几何不变量冲突，**绝对保留原生字段**，
           省略冲突的估算段（可空字段置 `None`、`waypoints` 置 `[]`、对应来源降为 `"UNKNOWN"`）
           并在 `blocked_reason` 标注冲突原因码；
        4. 输出严格的 `UnitPathTargetPreviewDTO`，彻底裁剪 `target_known` 等内部字段。
    """
    native = _coerce_target_dto(native_raw)
    ns = native.sources
    es = estimated.sources if estimated is not None else PathPreviewFieldSourcesDTO()

    def _pick(
        field_name: str,
        native_val: Any,
        est_val: Any,
        native_src: PathFieldSourceLiteral,
        est_src: PathFieldSourceLiteral,
    ) -> tuple[Any, PathFieldSourceLiteral]:
        if native_src == "NATIVE":
            return native_val, "NATIVE"
        if estimated is not None and est_src != "UNKNOWN":
            return est_val, est_src
        return native_val, native_src

    reachability, src_reach = _pick(
        "reachability",
        native.reachability,
        estimated.reachability if estimated is not None else native.reachability,
        ns.reachability,
        es.reachability,
    )
    next_step, src_next = _pick(
        "next_step",
        native.next_step,
        estimated.next_step if estimated is not None else native.next_step,
        ns.next_step,
        es.next_step,
    )
    turn1_end, src_t1 = _pick(
        "turn1_end",
        native.turn1_end,
        estimated.turn1_end if estimated is not None else native.turn1_end,
        ns.turn1_end,
        es.turn1_end,
    )
    estimated_turns, src_eta = _pick(
        "estimated_turns",
        native.estimated_turns,
        estimated.estimated_turns if estimated is not None else native.estimated_turns,
        ns.estimated_turns,
        es.estimated_turns,
    )
    waypoints, src_wp = _pick(
        "waypoints",
        list(native.waypoints),
        list(estimated.waypoints) if estimated is not None else list(native.waypoints),
        ns.waypoints,
        es.waypoints,
    )

    # 初始 blocked_reason：若已成功补齐为 REACHABLE 则清空原生的 NATIVE_PATHFINDER_UNAVAILABLE
    blocked_reason: str | None
    if reachability == "REACHABLE":
        blocked_reason = None
    elif ns.reachability == "NATIVE" and native.blocked_reason is not None:
        blocked_reason = native.blocked_reason
    elif estimated is not None and estimated.blocked_reason is not None:
        blocked_reason = estimated.blocked_reason
    else:
        blocked_reason = native.blocked_reason

    conflicts: list[str] = []
    is_same_origin = (native.target_x == origin_x and native.target_y == origin_y)

    # --- 核验 1：非 REACHABLE 时不得保留估算路径段（保留原生 turn1_end） ---
    if reachability != "REACHABLE":
        if next_step is not None and src_next != "NATIVE":
            next_step, src_next = None, "UNKNOWN"
            conflicts.append("CONFLICT_NON_REACHABLE_NEXT_STEP")
        if estimated_turns is not None and src_eta != "NATIVE":
            estimated_turns, src_eta = None, "UNKNOWN"
            conflicts.append("CONFLICT_NON_REACHABLE_ETA")
        if waypoints and src_wp != "NATIVE":
            waypoints, src_wp = [], "UNKNOWN"
            conflicts.append("CONFLICT_NON_REACHABLE_WAYPOINTS")

    # --- 核验 2：原地同格口径 ---
    if is_same_origin and reachability == "REACHABLE":
        if next_step is not None and src_next != "NATIVE":
            next_step, src_next = None, "UNKNOWN"
            conflicts.append("CONFLICT_ORIGIN_NEXT_STEP")
        if waypoints and src_wp != "NATIVE":
            waypoints, src_wp = [], "UNKNOWN"
            conflicts.append("CONFLICT_ORIGIN_WAYPOINTS")
        if estimated_turns is not None and estimated_turns != 0 and src_eta != "NATIVE":
            estimated_turns, src_eta = None, "UNKNOWN"
            conflicts.append("CONFLICT_ORIGIN_ETA")

    # --- 核验 3：next_step 与起点严格相邻 ---
    if next_step is not None and not are_plots_adjacent(origin_x, origin_y, next_step.x, next_step.y, map_meta):
        if src_next != "NATIVE":
            next_step, src_next = None, "UNKNOWN"
        conflicts.append("CONFLICT_NEXT_STEP_NOT_ADJACENT")

    # --- 核验 4：waypoints 几何连续性与终点一致 ---
    if waypoints:
        if not _validate_waypoints_geometry(
            origin_x, origin_y, native.target_x, native.target_y, waypoints, map_meta
        ):
            if src_wp != "NATIVE":
                waypoints, src_wp = [], "UNKNOWN"
            conflicts.append("CONFLICT_WAYPOINTS_INVALID")

    # --- 核验 5：next_step 与 waypoints[0] 一致 ---
    if next_step is not None and waypoints:
        if (next_step.x, next_step.y) != (waypoints[0].x, waypoints[0].y):
            if src_next == "NATIVE" and src_wp != "NATIVE":
                waypoints, src_wp = [], "UNKNOWN"
            elif src_wp == "NATIVE" and src_next != "NATIVE":
                next_step, src_next = None, "UNKNOWN"
            else:
                waypoints, src_wp = [], "UNKNOWN"
            conflicts.append("CONFLICT_NEXT_STEP_WAYPOINTS_MISMATCH")

    # --- 核验 6：turn1_end 与 waypoints 首回合落点一致 ---
    if turn1_end is not None and waypoints:
        derived_t1 = _expected_turn1_end_from_waypoints(origin_x, origin_y, waypoints)
        if (turn1_end.x, turn1_end.y) != (derived_t1.x, derived_t1.y):
            if src_t1 == "NATIVE" and src_wp != "NATIVE":
                waypoints, src_wp = [], "UNKNOWN"
                # 若首步/ETA 也源自被省略的冲突估算路线，一并检查：
                # 当原生已证实本回合停在起点（moves_left==0）但估算航点落在 T1 时，ETA 同样冲突
                if src_eta != "NATIVE":
                    estimated_turns, src_eta = None, "UNKNOWN"
            elif src_wp == "NATIVE" and src_t1 != "NATIVE":
                turn1_end, src_t1 = None, "UNKNOWN"
            else:
                turn1_end, src_t1 = None, "UNKNOWN"
            conflicts.append("CONFLICT_TURN1_END_MISMATCH")

    # --- 核验 7：estimated_turns 与 waypoints 末航点回合一致 ---
    if estimated_turns is not None and waypoints:
        if estimated_turns != waypoints[-1].turn:
            if src_eta == "NATIVE" and src_wp != "NATIVE":
                waypoints, src_wp = [], "UNKNOWN"
            elif src_wp == "NATIVE" and src_eta != "NATIVE":
                estimated_turns, src_eta = None, "UNKNOWN"
            else:
                estimated_turns, src_eta = None, "UNKNOWN"
            conflicts.append("CONFLICT_ETA_MISMATCH")

    if conflicts:
        conflict_tag = ";".join(conflicts)
        blocked_reason = conflict_tag if blocked_reason is None else f"{blocked_reason};{conflict_tag}"

    return UnitPathTargetPreviewDTO(
        target_x=native.target_x,
        target_y=native.target_y,
        label=native.label,
        destination_visibility=native.destination_visibility,
        reachability=reachability,
        next_step=next_step,
        turn1_end=turn1_end,
        estimated_turns=estimated_turns,
        waypoints=waypoints,
        blocked_reason=blocked_reason,
        sources=PathPreviewFieldSourcesDTO(
            reachability=src_reach,
            next_step=src_next,
            turn1_end=src_t1,
            estimated_turns=src_eta,
            waypoints=src_wp,
        ),
    )


def merge_preview_unit_path_result(
    native_payload: Mapping[str, Any],
    planner_input: PathPlannerInput | None,
    targets: Sequence[PathPreviewTargetSpecDTO],
    *,
    estimate_source: PathFieldSourceLiteral = "PYTHON_ESTIMATE",
) -> PreviewUnitPathResultDTO:
    """顶层编排入口：消费原生 IPC 回执，按需调用 Python 规划器并合并输出标准 DTO。

    职责：
        - 当提供 `planner_input` 时，对目标执行一次批量规划，并逐目标与原生回执做一致性合并；
        - 当未提供 `planner_input`（例如纯原生场景）时，仅对原生回执做一致性核验与规范化；
        - 对外输出严格符合 `PreviewUnitPathResultDTO`，自动裁剪 `unit_movement_profile`
          与逐项 `target_known` 等内部辅助字段。
    """
    origin_x = int(native_payload["origin_x"])
    origin_y = int(native_payload["origin_y"])

    raw_results = native_payload.get("results")
    native_items: list[Mapping[str, Any]] = []
    if isinstance(raw_results, Sequence) and not isinstance(raw_results, (str, bytes)):
        native_items = [item for item in raw_results if isinstance(item, Mapping)]

    estimated_items: list[UnitPathTargetPreviewDTO] | None = None
    if planner_input is not None:
        estimated_items = plan_unit_paths(
            planner_input,
            targets,
            estimate_source=estimate_source,
        )

    map_meta = (
        planner_input.map_meta
        if planner_input is not None
        else MapGridMeta(map_width=0, map_height=0, is_wrap_x=False, is_wrap_y=False)
    )

    merged_results: list[UnitPathTargetPreviewDTO] = []
    for idx, native_item in enumerate(native_items):
        est_item = (
            estimated_items[idx]
            if (estimated_items is not None and idx < len(estimated_items))
            else None
        )
        merged_results.append(
            merge_native_and_estimated_target_preview(
                origin_x=origin_x,
                origin_y=origin_y,
                map_meta=map_meta,
                native_raw=native_item,
                estimated=est_item,
            )
        )

    return PreviewUnitPathResultDTO(
        unit_id=int(native_payload["unit_id"]),
        origin_x=origin_x,
        origin_y=origin_y,
        moves_left=float(native_payload.get("moves_left", 0.0)),
        max_moves=float(native_payload.get("max_moves", 0.0)),
        ignore_friendly_blocking=bool(native_payload.get("ignore_friendly_blocking", True)),
        results=merged_results,
    )


__all__ = [
    "AdjacentStepLegality",
    "BASE_FLAT_COST_UNITS",
    "DEFAULT_MOVE_DENOMINATOR",
    "IMPASSABLE_FEATURES",
    "MOUNTAIN_TERRAINS",
    "MapGridMeta",
    "OCEAN_TERRAINS",
    "PathPlannerInput",
    "RAILROAD_RAW_COST",
    "ROAD_BASE_RAW_COST",
    "ROAD_MACHINERY_RAW_COST",
    "ROUGH_FEATURES",
    "ROUGH_TERRAIN_COST_UNITS",
    "UnitMovementProfile",
    "are_plots_adjacent",
    "check_tile_passability",
    "compute_step_transition",
    "hex_neighbors_with_dir",
    "is_in_bounds",
    "is_river_crossing",
    "merge_native_and_estimated_target_preview",
    "merge_preview_unit_path_result",
    "normalize_plot_coord",
    "plan_unit_paths",
]

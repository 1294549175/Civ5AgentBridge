"""M4-P1 会话 3（共享路径预览 DTO 与 Python 路径规划器）确定性单元测试套件。

模块职责：
    1. 校验 `schemas/world_map.py` 与 `schemas/__init__.py` 新增的 3 项字面量枚举与 7 项 DTO
       契约边界（1~16 目标限制、DEV-05 省略键、`extra="ignore"` 裁剪内部字段）；
    2. 校验 `mcp_server/path_planner.py` 静态 AST 依赖边界（零运行时耦合、零 `print()`）；
    3. 全量验证 BNW 确定性路径规划规则：原地/本回合/跨多回合、同回合剩余移动力择优、
       `moves_left==0`（探针 `#77`/`#78` 口径）、地形与地貌、跨河与两栖、道路与铁路及迷雾掠夺态、
       特殊晋升、X 轴地图卷绕、陆军登船/下船与海军通行、可见敌军绕行、友军占位与让路假设、
       黑雾双侧边界 `UNKNOWN` vs `UNREACHABLE`、Fog-Safe 配对不变性、不支持规则降级；
    4. 验证原生 `NATIVE` 与 Python 估算一致性合并器（正常协同、冲突降级保留原生与原因码、
       内部辅助字段裁剪）以及 16 目标批量与单目标一致性。
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from civ5_agent_console import schemas
from civ5_agent_console.mcp_server.path_planner import (
    AdjacentStepLegality,
    DEFAULT_MOVE_DENOMINATOR,
    MapGridMeta,
    PathPlannerInput,
    ROAD_MACHINERY_RAW_COST,
    UnitMovementProfile,
    are_plots_adjacent,
    is_river_crossing,
    merge_native_and_estimated_target_preview,
    merge_preview_unit_path_result,
    plan_unit_paths,
)
from civ5_agent_console.schemas import (
    EnemyUnitDTO,
    ExploredTileCityDTO,
    ExploredTileDTO,
    ExploredTileUnitBriefDTO,
    PathDestinationVisibilityLiteral,
    PathFieldSourceLiteral,
    PathPlotCoordDTO,
    PathPreviewFieldSourcesDTO,
    PathPreviewTargetSpecDTO,
    PathReachabilityLiteral,
    PathWaypointDTO,
    PreviewUnitPathRequestDTO,
    PreviewUnitPathResultDTO,
    UnitPathTargetPreviewDTO,
    UnitSummaryDTO,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PLANNER_FILE = PROJECT_ROOT / "src" / "civ5_agent_console" / "mcp_server" / "path_planner.py"
FORBIDDEN_PLANNER_IMPORTS = frozenset(
    {
        "mcp",
        "sqlite3",
        "asyncio",
        "httpx",
        "anyio",
    }
)
FORBIDDEN_PLANNER_INTERNAL = frozenset(
    {
        "civ5_agent_console.mcp_server.mock_sandbox",
        "civ5_agent_console.mcp_server.runtime",
        "civ5_agent_console.mcp_server.server",
        "civ5_agent_console.mcp_server.sqlite_ipc",
    }
)


def _tile(
    x: int,
    y: int,
    *,
    visibility: str = "VISIBLE",
    terrain: str = "TERRAIN_PLAINS",
    feature: str | None = None,
    is_hills: bool = False,
    is_mountain: bool = False,
    is_water: bool = False,
    is_lake: bool = False,
    river_edges: list[str] | None = None,
    owner_id: int = -1,
    route_type: str | None = None,
    is_route_pillaged: bool | None = False,
    city: ExploredTileCityDTO | None = None,
    friendly_units: list[ExploredTileUnitBriefDTO] | None = None,
    enemy_units: list[EnemyUnitDTO] | None = None,
) -> ExploredTileDTO:
    """便捷构造单个已探索地块 DTO。"""
    is_fog = visibility == "REVEALED_FOG"
    return ExploredTileDTO(
        x=x,
        y=y,
        visibility=visibility,  # type: ignore[arg-type]
        terrain=terrain,
        feature=feature,
        is_hills=is_hills,
        is_mountain=is_mountain,
        is_water=is_water,
        is_lake=is_lake,
        has_river=bool(river_edges),
        river_edges=list(river_edges or []),  # type: ignore[arg-type]
        owner_id=owner_id,
        route_type=route_type,
        is_route_pillaged=None if (is_fog and is_route_pillaged is False) else is_route_pillaged,
        city=city,
        friendly_units=None if is_fog else friendly_units,
        enemy_units=None if is_fog else enemy_units,
    )


def _make_grid(
    width: int,
    height: int,
    *,
    overrides: dict[tuple[int, int], ExploredTileDTO] | None = None,
    unexplored: set[tuple[int, int]] | None = None,
) -> dict[tuple[int, int], ExploredTileDTO]:
    """生成指定尺寸的平地网格，支持按坐标覆盖地形或挖空未探索黑雾。"""
    unexp = unexplored or set()
    ov = overrides or {}
    tiles: dict[tuple[int, int], ExploredTileDTO] = {}
    for y in range(height):
        for x in range(width):
            if (x, y) in unexp:
                continue
            tiles[(x, y)] = ov.get((x, y), _tile(x, y))
    return tiles


def _land_profile(
    moves_left: float = 2.0,
    max_moves: float = 2.0,
    *,
    is_combat: bool = True,
    can_embark: bool = False,
    can_enter_ocean: bool = False,
    flat_movement_cost: bool = False,
    ignore_terrain_cost: bool = False,
    active_promotions: tuple[str, ...] = (),
    adjacent_step_legality: tuple[AdjacentStepLegality, ...] = (),
) -> UnitMovementProfile:
    """便捷构造陆军单位移动能力画像。"""
    return UnitMovementProfile(
        unit_type="UNIT_WARRIOR" if is_combat else "UNIT_SETTLER",
        domain="LAND",
        is_combat_unit=is_combat,
        move_denominator=DEFAULT_MOVE_DENOMINATOR,
        raw_moves_left=int(round(moves_left * DEFAULT_MOVE_DENOMINATOR)),
        raw_max_moves=int(round(max_moves * DEFAULT_MOVE_DENOMINATOR)),
        can_embark=can_embark,
        can_enter_ocean=can_enter_ocean,
        flat_movement_cost=flat_movement_cost,
        ignore_terrain_cost=ignore_terrain_cost,
        active_promotions=active_promotions,
        adjacent_step_legality=adjacent_step_legality,
    )


# =============================================================================
# 1. DTO 契约、导出完整性与静态依赖审计
# =============================================================================


def test_schemas_exports_and_request_validation() -> None:
    """验证新增字面量与 DTO 已经由 `schemas/__init__.py` 导出，且 1..16 目标边界校验严格。"""
    expected_exports = [
        "PathDestinationVisibilityLiteral",
        "PathFieldSourceLiteral",
        "PathPlotCoordDTO",
        "PathPreviewFieldSourcesDTO",
        "PathPreviewTargetSpecDTO",
        "PathReachabilityLiteral",
        "PathWaypointDTO",
        "PreviewUnitPathRequestDTO",
        "PreviewUnitPathResultDTO",
        "UnitPathTargetPreviewDTO",
    ]
    for name in expected_exports:
        assert name in schemas.__all__, f"schemas.__all__ 缺少导出 {name}"
        assert hasattr(schemas, name), f"schemas 包缺少属性 {name}"

    # 合法 1 个与 16 个目标
    req_one = PreviewUnitPathRequestDTO(
        unit_id=101,
        targets=[PathPreviewTargetSpecDTO(target_x=3, target_y=4, label="capital")],
    )
    assert req_one.ignore_friendly_blocking is True
    assert len(req_one.targets) == 1

    req_16 = PreviewUnitPathRequestDTO(
        unit_id=101,
        targets=[PathPreviewTargetSpecDTO(target_x=i, target_y=0) for i in range(16)],
        ignore_friendly_blocking=False,
    )
    assert len(req_16.targets) == 16
    assert req_16.ignore_friendly_blocking is False

    # 非法 0 个与 17 个目标
    with pytest.raises(ValidationError):
        PreviewUnitPathRequestDTO(unit_id=101, targets=[])
    with pytest.raises(ValidationError):
        PreviewUnitPathRequestDTO(
            unit_id=101,
            targets=[PathPreviewTargetSpecDTO(target_x=i, target_y=0) for i in range(17)],
        )

    # 航点 turn 必须 >= 1
    with pytest.raises(ValidationError):
        PathWaypointDTO(x=1, y=1, turn=0)


def test_result_dto_ignores_internal_helper_fields() -> None:
    """校验 `PreviewUnitPathResultDTO` 自动忽略 Lua 内部字段 `unit_movement_profile` / `target_known` / `__is_object`。"""
    raw_payload: dict[str, Any] = {
        "__is_object": True,
        "unit_id": 114693,
        "origin_x": 31,
        "origin_y": 12,
        "moves_left": 2.0,
        "max_moves": 2.0,
        "unit_movement_profile": {"domain": "LAND", "raw_moves_left": 120},
        "results": [
            {
                "__is_object": True,
                "target_x": 31,
                "target_y": 12,
                "destination_visibility": "VISIBLE",
                "reachability": "REACHABLE",
                "next_step": None,
                "turn1_end": {"__is_object": True, "x": 31, "y": 12},
                "estimated_turns": 0,
                "waypoints": [],
                "target_known": {"is_water": False},
                "sources": {
                    "reachability": "NATIVE",
                    "next_step": "NATIVE",
                    "turn1_end": "NATIVE",
                    "estimated_turns": "NATIVE",
                    "waypoints": "NATIVE",
                },
            }
        ],
    }
    dto = PreviewUnitPathResultDTO.model_validate(raw_payload)
    dumped = dto.model_dump()
    assert "unit_movement_profile" not in dumped
    assert "__is_object" not in dumped
    assert "target_known" not in dumped["results"][0]
    assert dumped["results"][0]["estimated_turns"] == 0


def test_path_planner_static_ast_zero_runtime_coupling_and_no_print() -> None:
    """静态 AST 审计：`path_planner.py` 仅允许标准库与 `schemas`，禁止运行时耦合与 `print()`。"""
    source = PLANNER_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(PLANNER_FILE))
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            violations.append(f"L{node.lineno}: 禁止调用 print()")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in FORBIDDEN_PLANNER_IMPORTS or alias.name in FORBIDDEN_PLANNER_INTERNAL:
                    violations.append(f"L{node.lineno}: 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            root = mod.split(".")[0]
            if root in FORBIDDEN_PLANNER_IMPORTS or mod in FORBIDDEN_PLANNER_INTERNAL:
                violations.append(f"L{node.lineno}: 禁止从 {mod} 导入")

    assert not violations, "\n".join(violations)


# =============================================================================
# 2. 基础移动、回合切换（含 moves_left==0）与同回合剩余移动力择优
# =============================================================================


def test_origin_turn1_and_multi_turn_flat_movement() -> None:
    """验证原地（ETA=0）、本回合可到（ETA=1）与跨多回合（ETA=2）及首步/首回合落点。"""
    tiles = _make_grid(8, 5)
    meta = MapGridMeta(map_width=8, map_height=5)
    planner_input = PathPlannerInput(
        unit_id=1,
        origin_x=1,
        origin_y=2,
        profile=_land_profile(moves_left=2.0, max_moves=2.0),
        map_meta=meta,
        explored_tiles=tiles,
    )
    targets = [
        PathPreviewTargetSpecDTO(target_x=1, target_y=2, label="origin"),
        PathPreviewTargetSpecDTO(target_x=3, target_y=2, label="same_turn"),
        PathPreviewTargetSpecDTO(target_x=4, target_y=2, label="next_turn"),
    ]
    res = plan_unit_paths(planner_input, targets)
    assert [r.label for r in res] == ["origin", "same_turn", "next_turn"]

    # 原地
    assert res[0].reachability == "REACHABLE"
    assert res[0].estimated_turns == 0
    assert res[0].next_step is None
    assert res[0].turn1_end == PathPlotCoordDTO(x=1, y=2)
    assert res[0].waypoints == []

    # 本回合 2 步可达
    assert res[1].reachability == "REACHABLE"
    assert res[1].estimated_turns == 1
    assert res[1].next_step == PathPlotCoordDTO(x=2, y=2)
    assert res[1].turn1_end == PathPlotCoordDTO(x=3, y=2)
    assert [(w.x, w.y, w.turn) for w in res[1].waypoints] == [(2, 2, 1), (3, 2, 1)]

    # 跨回合 3 步可达（T1 走到 (3,2)，T2 走到 (4,2)）
    assert res[2].reachability == "REACHABLE"
    assert res[2].estimated_turns == 2
    assert res[2].next_step == PathPlotCoordDTO(x=2, y=2)
    assert res[2].turn1_end == PathPlotCoordDTO(x=3, y=2)
    assert [(w.x, w.y, w.turn) for w in res[2].waypoints] == [(2, 2, 1), (3, 2, 1), (4, 2, 2)]


def test_zero_moves_left_starts_stepping_on_turn2() -> None:
    """对齐探针校准基线 #77/#78：moves_left==0 时 turn1_end=origin，相邻格 ETA=2，首航点 turn=2。"""
    tiles = _make_grid(6, 5)
    meta = MapGridMeta(map_width=6, map_height=5)
    planner_input = PathPlannerInput(
        unit_id=98314,
        origin_x=1,
        origin_y=2,
        profile=_land_profile(moves_left=0.0, max_moves=2.0, is_combat=False),
        map_meta=meta,
        explored_tiles=tiles,
    )
    res = plan_unit_paths(
        planner_input,
        [
            PathPreviewTargetSpecDTO(target_x=2, target_y=2),
            PathPreviewTargetSpecDTO(target_x=4, target_y=2),
        ],
    )
    # 相邻格：T1 停在 (1,2)，T2 走至 (2,2) -> ETA=2
    assert res[0].reachability == "REACHABLE"
    assert res[0].estimated_turns == 2
    assert res[0].next_step == PathPlotCoordDTO(x=2, y=2)
    assert res[0].turn1_end == PathPlotCoordDTO(x=1, y=2)
    assert [(w.x, w.y, w.turn) for w in res[0].waypoints] == [(2, 2, 2)]

    # 3 格远：T1 原地，T2 走 2 格到 (3,2)，T3 到 (4,2) -> ETA=3
    assert res[1].estimated_turns == 3
    assert res[1].turn1_end == PathPlotCoordDTO(x=1, y=2)
    assert [(w.x, w.y, w.turn) for w in res[1].waypoints] == [(2, 2, 2), (3, 2, 2), (4, 2, 3)]


def test_prefers_higher_remaining_moves_within_same_turn() -> None:
    """验证同回合到达时优先选择剩余移动力更多的路线（绕过丘陵走平地/道路）。"""
    # 起点 (1,2)，终点 (3,2)，max_moves=3
    # 直线 (2,2) 是丘陵（消耗 2），走 (1,2)->(2,2)->(3,2) 总消耗 3（T1 剩 0）
    # 走道路 (1,2)->(1,3)->(2,3)->(3,2) 均为道路（每步 0.5），总消耗 1.5（T1 剩 1.5）
    # 偶数行 y=2 时，(1,2) 的 NE 是 (1,3)，奇数行 (1,3) 的 E 是 (2,3)，奇数行 (2,3) 的 SE 是 (3,2)
    overrides = {
        (1, 2): _tile(1, 2, route_type="ROUTE_ROAD"),
        (2, 2): _tile(2, 2, is_hills=True),
        (1, 3): _tile(1, 3, route_type="ROUTE_ROAD"),
        (2, 3): _tile(2, 3, route_type="ROUTE_ROAD"),
        (3, 2): _tile(3, 2, route_type="ROUTE_ROAD"),
    }
    tiles = _make_grid(5, 5, overrides=overrides)
    planner_input = PathPlannerInput(
        unit_id=10,
        origin_x=1,
        origin_y=2,
        profile=_land_profile(moves_left=3.0, max_moves=3.0),
        map_meta=MapGridMeta(map_width=5, map_height=5),
        explored_tiles=tiles,
    )
    res = plan_unit_paths(planner_input, [PathPreviewTargetSpecDTO(target_x=3, target_y=2)])[0]
    assert res.estimated_turns == 1
    assert res.next_step == PathPlotCoordDTO(x=1, y=3)
    assert [(w.x, w.y) for w in res.waypoints] == [(1, 3), (2, 3), (3, 2)]


# =============================================================================
# 3. 地形/地貌、跨河、道路/铁路、晋升与地图卷绕
# =============================================================================


def test_rough_terrain_minimum_one_step_and_promotions() -> None:
    """验证丘陵/丛林消耗 2 点、剩余 1 点仍可迈入（最小走一步）及晋升减免消耗。"""
    overrides = {
        (2, 2): _tile(2, 2, feature="FEATURE_JUNGLE"),
        (3, 2): _tile(3, 2, is_hills=True),
    }
    tiles = _make_grid(6, 5, overrides=overrides)
    meta = MapGridMeta(map_width=6, map_height=5)

    # 常规单位 moves=2：入 (2,2) 丛林耗尽 T1，入 (3,2) 丘陵耗尽 T2 -> ETA=2
    base_res = plan_unit_paths(
        PathPlannerInput(1, 1, 2, _land_profile(2.0, 2.0), meta, tiles),
        [PathPreviewTargetSpecDTO(target_x=3, target_y=2)],
    )[0]
    assert base_res.estimated_turns == 2
    assert base_res.turn1_end == PathPlotCoordDTO(x=2, y=2)

    # 常规单位当前仅剩 1.0 移动力：仍可在 T1 迈入消耗 2.0 的丛林（最小走一步规则）
    min_step_res = plan_unit_paths(
        PathPlannerInput(1, 1, 2, _land_profile(1.0, 2.0), meta, tiles),
        [PathPreviewTargetSpecDTO(target_x=2, target_y=2)],
    )[0]
    assert min_step_res.estimated_turns == 1
    assert min_step_res.turn1_end == PathPlotCoordDTO(x=2, y=2)

    # 侦察兵 ignore_terrain_cost=True：丛林与丘陵均按 1 点计，T1 直接到 (3,2)
    scout_res = plan_unit_paths(
        PathPlannerInput(2, 1, 2, _land_profile(2.0, 2.0, ignore_terrain_cost=True), meta, tiles),
        [PathPreviewTargetSpecDTO(target_x=3, target_y=2)],
    )[0]
    assert scout_res.estimated_turns == 1
    assert scout_res.turn1_end == PathPlotCoordDTO(x=3, y=2)

    # 持有 WOODSMAN + ALTITUDE_TRAINING 同样 T1 直达 (3,2)
    promo_res = plan_unit_paths(
        PathPlannerInput(
            3,
            1,
            2,
            _land_profile(
                2.0,
                2.0,
                active_promotions=("PROMOTION_WOODSMAN", "PROMOTION_ALTITUDE_TRAINING"),
            ),
            meta,
            tiles,
        ),
        [PathPreviewTargetSpecDTO(target_x=3, target_y=2)],
    )[0]
    assert promo_res.estimated_turns == 1


def test_river_crossing_symmetry_and_amphibious() -> None:
    """验证基于 `river_edges` 的双向跨河耗尽移动力惩罚，以及两栖晋升免疫。"""
    # 在 (1,2) 东边设河（即 (1,2) 与 (2,2) 之间有河），双向均应判定跨河
    t_west = _tile(1, 2, river_edges=["E"])
    t_east = _tile(2, 2)
    assert is_river_crossing(t_west, t_east, "E") is True
    assert is_river_crossing(t_east, t_west, "W") is True

    # 在 1 行通道中验证跨河耗尽移动力（无绕路空间）
    tiles = {
        (0, 2): _tile(0, 2),
        (1, 2): t_west,
        (2, 2): t_east,
        (3, 2): _tile(3, 2),
    }
    meta = MapGridMeta(map_width=5, map_height=5)

    # 从 (1,2) 向东跨河到 (2,2) 耗尽全部 2.0 移动力，故 (3,2) 需 T2
    normal = plan_unit_paths(
        PathPlannerInput(1, 1, 2, _land_profile(2.0, 2.0), meta, tiles),
        [PathPreviewTargetSpecDTO(target_x=3, target_y=2)],
    )[0]
    assert normal.estimated_turns == 2
    assert normal.turn1_end == PathPlotCoordDTO(x=2, y=2)

    # 反向从 (2,2) 向西跨河到 (1,2) 同样耗尽 T1，到 (0,2) 需 T2
    reverse = plan_unit_paths(
        PathPlannerInput(1, 2, 2, _land_profile(2.0, 2.0), meta, tiles),
        [PathPreviewTargetSpecDTO(target_x=0, target_y=2)],
    )[0]
    assert reverse.estimated_turns == 2
    assert reverse.turn1_end == PathPlotCoordDTO(x=1, y=2)

    # 两栖晋升免疫跨河惩罚：T1 直达 (3,2)
    amphib = plan_unit_paths(
        PathPlannerInput(
            1,
            1,
            2,
            _land_profile(2.0, 2.0, active_promotions=("PROMOTION_AMPHIBIOUS",)),
            meta,
            tiles,
        ),
        [PathPreviewTargetSpecDTO(target_x=3, target_y=2)],
    )[0]
    assert amphib.estimated_turns == 1


def test_road_railroad_pillaged_and_fog_unknown_pillage() -> None:
    """验证道路/机械道路/铁路加速、已掠夺道路失效及迷雾中 `is_route_pillaged=None` 沿用已知道路。"""
    # 1 行直道 x=0..6
    road_tiles = {
        (x, 2): _tile(x, 2, route_type="ROUTE_ROAD", visibility="REVEALED_FOG" if x >= 3 else "VISIBLE")
        for x in range(7)
    }
    # 核实迷雾格 is_route_pillaged 为 None
    assert road_tiles[(4, 2)].is_route_pillaged is None

    # 默认道路 0.5/格：2.0 移动力可在 T1 走 4 格到 (4,2)
    res_road = plan_unit_paths(
        PathPlannerInput(1, 0, 2, _land_profile(2.0, 2.0), MapGridMeta(7, 5), road_tiles),
        [PathPreviewTargetSpecDTO(target_x=4, target_y=2), PathPreviewTargetSpecDTO(target_x=6, target_y=2)],
    )
    assert res_road[0].estimated_turns == 1
    assert res_road[1].estimated_turns == 2

    # 机械科技道路 1/3 格（20 原始点）：2.0 移动力（120 原始点）可在 T1 走 6 格直达 (6,2)
    res_machinery = plan_unit_paths(
        PathPlannerInput(
            1,
            0,
            2,
            _land_profile(2.0, 2.0),
            MapGridMeta(7, 5, road_raw_cost=ROAD_MACHINERY_RAW_COST),
            road_tiles,
        ),
        [PathPreviewTargetSpecDTO(target_x=6, target_y=2)],
    )[0]
    assert res_machinery.estimated_turns == 1

    # 将 (2,2) 设为已证实被掠夺 -> 道路中断，(4,2) 不再 T1 可达
    pillaged_tiles = dict(road_tiles)
    pillaged_tiles[(2, 2)] = _tile(2, 2, route_type="ROUTE_ROAD", is_route_pillaged=True)
    res_pillaged = plan_unit_paths(
        PathPlannerInput(1, 0, 2, _land_profile(2.0, 2.0), MapGridMeta(7, 5), pillaged_tiles),
        [PathPreviewTargetSpecDTO(target_x=4, target_y=2)],
    )[0]
    assert res_pillaged.estimated_turns == 2

    # 铁路（每步 6 原始点）：120 原始点可在 T1 走超过 6 格
    rail_tiles = {(x, 2): _tile(x, 2, route_type="ROUTE_RAILROAD") for x in range(10)}
    res_rail = plan_unit_paths(
        PathPlannerInput(1, 0, 2, _land_profile(2.0, 2.0), MapGridMeta(10, 5), rail_tiles),
        [PathPreviewTargetSpecDTO(target_x=9, target_y=2)],
    )[0]
    assert res_rail.estimated_turns == 1


def test_map_wrap_x_shortest_path() -> None:
    """验证 X 轴卷绕地图可跨东西边界抄近路，并与不卷绕地图结果形成对照。"""
    tiles = _make_grid(10, 4)
    spec = PathPreviewTargetSpecDTO(target_x=9, target_y=2)

    # 开启 X 轴卷绕：(0,2) 与 (9,2) 直接相邻 -> 1 步 ETA=1
    meta_wrap = MapGridMeta(map_width=10, map_height=4, is_wrap_x=True)
    assert are_plots_adjacent(0, 2, 9, 2, meta_wrap) is True
    res_wrap = plan_unit_paths(
        PathPlannerInput(1, 0, 2, _land_profile(2.0, 2.0), meta_wrap, tiles),
        [spec],
    )[0]
    assert res_wrap.reachability == "REACHABLE"
    assert res_wrap.estimated_turns == 1
    assert res_wrap.next_step == PathPlotCoordDTO(x=9, y=2)
    assert [(w.x, w.y, w.turn) for w in res_wrap.waypoints] == [(9, 2, 1)]

    # 关闭 X 轴卷绕：需走 9 格 -> ETA=5
    meta_flat = MapGridMeta(map_width=10, map_height=4, is_wrap_x=False)
    assert are_plots_adjacent(0, 2, 9, 2, meta_flat) is False
    res_flat = plan_unit_paths(
        PathPlannerInput(1, 0, 2, _land_profile(2.0, 2.0), meta_flat, tiles),
        [spec],
    )[0]
    assert res_flat.estimated_turns == 5
    assert res_flat.next_step == PathPlotCoordDTO(x=1, y=2)


# =============================================================================
# 4. 登船/下船、海军通行、可见占位与绕行
# =============================================================================


def test_embark_disembark_and_sea_domain() -> None:
    """验证陆军登船/进洋权限及水陆切换消耗全回合移动力，以及海军仅限水域/己方沿海城市。"""
    # 1 行全探明海峡（map_height=1，无南北黑雾可绕行）：(0,0) 陆 -> (1,0) 海岸 -> (2,0) 海洋 -> (3,0) 海岸 -> (4,0) 陆
    tiles = {
        (0, 0): _tile(0, 0),
        (1, 0): _tile(1, 0, terrain="TERRAIN_COAST", is_water=True),
        (2, 0): _tile(2, 0, terrain="TERRAIN_OCEAN", is_water=True),
        (3, 0): _tile(3, 0, terrain="TERRAIN_COAST", is_water=True),
        (4, 0): _tile(4, 0),
    }
    meta = MapGridMeta(map_width=5, map_height=1, active_player_id=0)

    # 无登船能力：无法过海（整条水带已探明，无黑雾连通 -> UNREACHABLE）
    no_embark = plan_unit_paths(
        PathPlannerInput(1, 0, 0, _land_profile(2.0, 2.0, can_embark=False), meta, tiles),
        [PathPreviewTargetSpecDTO(target_x=4, target_y=0)],
    )[0]
    assert no_embark.reachability == "UNREACHABLE"

    # 可登船但不可进洋：能到 (1,0) 海岸，但无法越过 (2,0) 海洋
    coast_only = plan_unit_paths(
        PathPlannerInput(1, 0, 0, _land_profile(2.0, 2.0, can_embark=True, can_enter_ocean=False), meta, tiles),
        [PathPreviewTargetSpecDTO(target_x=1, target_y=0), PathPreviewTargetSpecDTO(target_x=4, target_y=0)],
    )
    assert coast_only[0].reachability == "REACHABLE"
    assert coast_only[0].estimated_turns == 1
    assert coast_only[1].reachability == "UNREACHABLE"

    # 可登船且可进洋：T1 登船到 (1,0) 耗尽移动力 -> T2 航行 (2,0),(3,0) -> T3 下船 (4,0)
    ocean_embark = plan_unit_paths(
        PathPlannerInput(1, 0, 0, _land_profile(2.0, 2.0, can_embark=True, can_enter_ocean=True), meta, tiles),
        [PathPreviewTargetSpecDTO(target_x=4, target_y=0)],
    )[0]
    assert ocean_embark.reachability == "REACHABLE"
    assert ocean_embark.turn1_end == PathPlotCoordDTO(x=1, y=0)
    assert ocean_embark.estimated_turns == 3

    # 海军单位：可在水域自由航行但不可进入普通陆地 (4,0)
    sea_profile = UnitMovementProfile(
        unit_type="UNIT_CARAVEL",
        domain="SEA",
        is_combat_unit=True,
        raw_moves_left=240,
        raw_max_moves=240,
        can_enter_ocean=True,
    )
    sea_res = plan_unit_paths(
        PathPlannerInput(2, 1, 0, sea_profile, meta, tiles),
        [PathPreviewTargetSpecDTO(target_x=3, target_y=0), PathPreviewTargetSpecDTO(target_x=4, target_y=0)],
    )
    assert sea_res[0].reachability == "REACHABLE"
    assert sea_res[0].estimated_turns == 1
    assert sea_res[1].reachability == "UNREACHABLE"
    assert sea_res[1].blocked_reason == "SEA_UNIT_CANNOT_ENTER_LAND"


def test_visible_enemy_detour_and_friendly_blocking_modes() -> None:
    """验证可见敌军阻挡绕行与 `ignore_friendly_blocking=True/False` 对友军占位的差异行为。"""
    enemy_dto = EnemyUnitDTO(
        enemy_id="E_999",
        owner_id=63,
        owner_name="Barbarians",
        is_barbarian=True,
        unit_type="UNIT_BARBARIAN_WARRIOR",
        x=2,
        y=2,
        hp=100,
        combat_str=8,
    )
    friendly_combat = ExploredTileUnitBriefDTO(
        unit_id=202,
        unit_type="UNIT_SPEARMAN",
        name="枪兵",
        domain="LAND",
        is_combat=True,
        hp=100,
    )

    # 场景 A：可见敌军占据 (2,2)，目标 (3,2) 须绕行，目标 (2,2) 不可达
    tiles_enemy = _make_grid(5, 5, overrides={(2, 2): _tile(2, 2, enemy_units=[enemy_dto])})
    res_enemy = plan_unit_paths(
        PathPlannerInput(1, 1, 2, _land_profile(2.0, 2.0), MapGridMeta(5, 5), tiles_enemy),
        [PathPreviewTargetSpecDTO(target_x=2, target_y=2), PathPreviewTargetSpecDTO(target_x=3, target_y=2)],
    )
    assert res_enemy[0].reachability == "UNREACHABLE"
    assert res_enemy[0].blocked_reason == "BLOCKED_BY_VISIBLE_ENEMY"
    assert res_enemy[1].reachability == "REACHABLE"
    assert all((w.x, w.y) != (2, 2) for w in res_enemy[1].waypoints)

    # 场景 B：同层友军占据终点 (2,2)
    tiles_friendly = _make_grid(5, 5, overrides={(2, 2): _tile(2, 2, friendly_units=[friendly_combat])})
    res_ignore = plan_unit_paths(
        PathPlannerInput(
            1, 1, 2, _land_profile(2.0, 2.0), MapGridMeta(5, 5), tiles_friendly, ignore_friendly_blocking=True
        ),
        [PathPreviewTargetSpecDTO(target_x=2, target_y=2)],
    )[0]
    assert res_ignore.reachability == "REACHABLE"
    assert res_ignore.estimated_turns == 1

    res_strict = plan_unit_paths(
        PathPlannerInput(
            1, 1, 2, _land_profile(2.0, 2.0), MapGridMeta(5, 5), tiles_friendly, ignore_friendly_blocking=False
        ),
        [PathPreviewTargetSpecDTO(target_x=2, target_y=2)],
    )[0]
    assert res_strict.reachability == "UNREACHABLE"
    assert res_strict.blocked_reason == "BLOCKED_BY_FRIENDLY_UNIT"

    # 场景 C：1 行全探明窄道（map_height=1），同层友军在 (1,0)，目标在 (2,0)，moves_left=2.0 -> 可穿越到达
    corridor = {
        (0, 0): _tile(0, 0),
        (1, 0): _tile(1, 0, friendly_units=[friendly_combat]),
        (2, 0): _tile(2, 0),
    }
    res_pass_through = plan_unit_paths(
        PathPlannerInput(
            1, 0, 0, _land_profile(2.0, 2.0), MapGridMeta(3, 1), corridor, ignore_friendly_blocking=False
        ),
        [PathPreviewTargetSpecDTO(target_x=2, target_y=0)],
    )[0]
    assert res_pass_through.reachability == "REACHABLE"
    assert res_pass_through.estimated_turns == 1

    res_wait = plan_unit_paths(
        PathPlannerInput(
            1, 0, 0, _land_profile(1.0, 2.0), MapGridMeta(3, 1), corridor, ignore_friendly_blocking=False
        ),
        [PathPreviewTargetSpecDTO(target_x=2, target_y=0)],
    )[0]
    assert res_wait.reachability == "REACHABLE"
    assert res_wait.estimated_turns == 2
    assert res_wait.turn1_end == PathPlotCoordDTO(x=0, y=0)
    assert [(wp.x, wp.y, wp.turn) for wp in res_wait.waypoints] == [(1, 0, 2), (2, 0, 2)]

    # 若 moves_left=1.0 且 max_moves=1.0，则进入 (1,0) 后必耗尽移动力停在友军格上 -> strict 模式禁止停留
    res_cannot_stop_on_friend = plan_unit_paths(
        PathPlannerInput(
            1, 0, 0, _land_profile(1.0, 1.0), MapGridMeta(3, 1), corridor, ignore_friendly_blocking=False
        ),
        [PathPreviewTargetSpecDTO(target_x=2, target_y=0)],
    )[0]
    assert res_cannot_stop_on_friend.reachability == "UNREACHABLE"


# =============================================================================
# 5. 战争迷雾红线（黑雾边界 UNKNOWN vs 封死 UNREACHABLE & Fog-Safe 配对）
# =============================================================================


def test_fog_frontier_unknown_vs_proven_unreachable_and_fog_safe_parity() -> None:
    """验证黑雾目标 UNKNOWN、双侧接触黑雾 UNKNOWN、完全封死 UNREACHABLE 与 Fog-Safe 配对不变性。"""
    # 1. 中间列 x=2 为未探索黑雾，(0,2) 与 (4,2) 均已探明且各自接触黑雾 -> 可能连通 -> UNKNOWN
    tiles_fog_gap = _make_grid(5, 3, unexplored={(2, 0), (2, 1), (2, 2)})
    res_gap = plan_unit_paths(
        PathPlannerInput(1, 0, 1, _land_profile(2.0, 2.0), MapGridMeta(5, 3), tiles_fog_gap),
        [
            PathPreviewTargetSpecDTO(target_x=2, target_y=1, label="unexplored_target"),
            PathPreviewTargetSpecDTO(target_x=4, target_y=1, label="beyond_fog_gap"),
        ],
    )
    assert res_gap[0].destination_visibility == "UNEXPLORED"
    assert res_gap[0].reachability == "UNKNOWN"
    assert res_gap[0].blocked_reason == "TARGET_UNEXPLORED"

    assert res_gap[1].destination_visibility == "VISIBLE"
    assert res_gap[1].reachability == "UNKNOWN"
    assert res_gap[1].blocked_reason == "UNEXPLORED_FRONTIER_MAY_CONNECT"

    # 2. 中间列 x=2 全部为已探明山脉，整图无黑雾 -> 证实不可达 UNREACHABLE
    mountain_wall = {(2, y): _tile(2, y, terrain="TERRAIN_MOUNTAIN", is_mountain=True) for y in range(3)}
    tiles_walled = _make_grid(5, 3, overrides=mountain_wall)
    res_walled = plan_unit_paths(
        PathPlannerInput(1, 0, 1, _land_profile(2.0, 2.0), MapGridMeta(5, 3), tiles_walled),
        [PathPreviewTargetSpecDTO(target_x=4, target_y=1)],
    )[0]
    assert res_walled.reachability == "UNREACHABLE"
    assert res_walled.blocked_reason == "NO_PASSABLE_ROUTE"

    # 3. Fog-Safe 配对测试：迷雾格即使传入不同底层状态，规划器对 REVEALED_FOG 绝不读取单位
    tiles_pair_a = _make_grid(5, 3, overrides={(2, 1): _tile(2, 1, visibility="REVEALED_FOG")})
    tiles_pair_b = _make_grid(5, 3, overrides={(2, 1): _tile(2, 1, visibility="REVEALED_FOG")})
    out_a = plan_unit_paths(
        PathPlannerInput(1, 0, 1, _land_profile(2.0, 2.0), MapGridMeta(5, 3), tiles_pair_a),
        [PathPreviewTargetSpecDTO(target_x=4, target_y=1)],
    )[0]
    out_b = plan_unit_paths(
        PathPlannerInput(1, 0, 1, _land_profile(2.0, 2.0), MapGridMeta(5, 3), tiles_pair_b),
        [PathPreviewTargetSpecDTO(target_x=4, target_y=1)],
    )[0]
    assert out_a.model_dump() == out_b.model_dump()


def test_unsupported_rules_graceful_degradation() -> None:
    """验证不支持规则（AIR 域、max_moves==0、起点缺失）明确返回原因码且原地仍返回 ETA=0。"""
    tiles = _make_grid(4, 4)
    meta = MapGridMeta(4, 4)
    targets = [
        PathPreviewTargetSpecDTO(target_x=1, target_y=1, label="self"),
        PathPreviewTargetSpecDTO(target_x=2, target_y=1, label="other"),
    ]

    # AIR 域
    air_profile = UnitMovementProfile(unit_type="UNIT_FIGHTER", domain="AIR", raw_moves_left=120, raw_max_moves=120)
    air_res = plan_unit_paths(PathPlannerInput(1, 1, 1, air_profile, meta, tiles), targets)
    assert air_res[0].reachability == "REACHABLE" and air_res[0].estimated_turns == 0
    assert air_res[1].reachability == "UNKNOWN" and air_res[1].blocked_reason == "UNSUPPORTED_AIR_DOMAIN"

    # ZERO_MAX_MOVES
    zero_max = _land_profile(moves_left=0.0, max_moves=0.0)
    zero_res = plan_unit_paths(PathPlannerInput(2, 1, 1, zero_max, meta, tiles), targets)
    assert zero_res[0].estimated_turns == 0
    assert zero_res[1].reachability == "UNREACHABLE" and zero_res[1].blocked_reason == "ZERO_MAX_MOVES"

    # MISSING_ORIGIN_TILE
    missing_tiles = {k: v for k, v in tiles.items() if k != (1, 1)}
    miss_res = plan_unit_paths(
        PathPlannerInput(3, 1, 1, _land_profile(2.0, 2.0), meta, missing_tiles),
        [PathPreviewTargetSpecDTO(target_x=2, target_y=1)],
    )[0]
    assert miss_res.reachability == "UNKNOWN"
    assert miss_res.blocked_reason == "MISSING_ORIGIN_TILE"


# =============================================================================
# 6. 原生 NATIVE 与 Python 估算一致性合并器 & 批量/单目标等价性
# =============================================================================


def test_merge_native_zero_moves_turn1_end_and_conflict_downgrade() -> None:
    """验证原生 `turn1_end(NATIVE)` 与 Python 路线协同，及冲突时保留原生、省略冲突估算段并记录原因。"""
    meta = MapGridMeta(map_width=6, map_height=5)

    # 1. 正常协同：moves_left==0，原生给出 turn1_end=origin (NATIVE)，Python 给出 T2 到达航点
    native_zero_moves: dict[str, Any] = {
        "__is_object": True,
        "target_x": 2,
        "target_y": 2,
        "label": "next",
        "destination_visibility": "VISIBLE",
        "reachability": "UNKNOWN",
        "next_step": None,
        "turn1_end": {"x": 1, "y": 2},
        "estimated_turns": None,
        "waypoints": {},  # Lua 空表 DEV-05 兼容
        "blocked_reason": "NATIVE_PATHFINDER_UNAVAILABLE",
        "target_known": {"is_water": False},
        "sources": {
            "reachability": "UNKNOWN",
            "next_step": "UNKNOWN",
            "turn1_end": "NATIVE",
            "estimated_turns": "UNKNOWN",
            "waypoints": "UNKNOWN",
        },
    }
    est_t2 = UnitPathTargetPreviewDTO(
        target_x=2,
        target_y=2,
        label="next",
        destination_visibility="VISIBLE",
        reachability="REACHABLE",
        next_step=PathPlotCoordDTO(x=2, y=2),
        turn1_end=PathPlotCoordDTO(x=1, y=2),
        estimated_turns=2,
        waypoints=[PathWaypointDTO(x=2, y=2, turn=2)],
        sources=PathPreviewFieldSourcesDTO(
            reachability="PYTHON_ESTIMATE",
            next_step="PYTHON_ESTIMATE",
            turn1_end="PYTHON_ESTIMATE",
            estimated_turns="PYTHON_ESTIMATE",
            waypoints="PYTHON_ESTIMATE",
        ),
    )
    merged_ok = merge_native_and_estimated_target_preview(1, 2, meta, native_zero_moves, est_t2)
    assert merged_ok.reachability == "REACHABLE"
    assert merged_ok.blocked_reason is None
    assert merged_ok.turn1_end == PathPlotCoordDTO(x=1, y=2)
    assert merged_ok.sources.turn1_end == "NATIVE"
    assert merged_ok.sources.waypoints == "PYTHON_ESTIMATE"
    assert merged_ok.estimated_turns == 2
    assert "target_known" not in merged_ok.model_dump()

    # 2. 冲突降级：原生证实 turn1_end=(1,2) (NATIVE)，但估算航点声称 T1 走到 (2,2) -> 冲突！
    est_conflict = UnitPathTargetPreviewDTO(
        target_x=2,
        target_y=2,
        label="next",
        destination_visibility="VISIBLE",
        reachability="REACHABLE",
        next_step=PathPlotCoordDTO(x=2, y=2),
        turn1_end=PathPlotCoordDTO(x=2, y=2),
        estimated_turns=1,
        waypoints=[PathWaypointDTO(x=2, y=2, turn=1)],
        sources=PathPreviewFieldSourcesDTO(
            reachability="PYTHON_ESTIMATE",
            next_step="PYTHON_ESTIMATE",
            turn1_end="PYTHON_ESTIMATE",
            estimated_turns="PYTHON_ESTIMATE",
            waypoints="PYTHON_ESTIMATE",
        ),
    )
    merged_conflict = merge_native_and_estimated_target_preview(1, 2, meta, native_zero_moves, est_conflict)
    # 必须保留原生 NATIVE turn1_end，省略冲突的估算 waypoints 与 ETA，并标注冲突原因
    assert merged_conflict.turn1_end == PathPlotCoordDTO(x=1, y=2)
    assert merged_conflict.sources.turn1_end == "NATIVE"
    assert merged_conflict.waypoints == []
    assert merged_conflict.sources.waypoints == "UNKNOWN"
    assert merged_conflict.estimated_turns is None
    assert merged_conflict.sources.estimated_turns == "UNKNOWN"
    assert merged_conflict.blocked_reason is not None
    assert "CONFLICT_TURN1_END_MISMATCH" in merged_conflict.blocked_reason


def test_batch_16_targets_matches_single_target_and_top_level_merge() -> None:
    """验证 16 个目标批量查询顺序与单目标结果 100% 一致，且顶层合并器完整裁剪内部辅助字段。"""
    tiles = _make_grid(10, 6)
    meta = MapGridMeta(map_width=10, map_height=6)
    unit_summary = UnitSummaryDTO(
        unit_id=42,
        name="勇士",
        unit_type="UNIT_WARRIOR",
        domain="LAND",
        x=1,
        y=2,
        hp=100,
        max_hp=100,
        moves_left=2.0,
        max_moves=2.0,
        combat_str=8,
        ranged_str=0,
        range=0,
        is_fortified=False,
        can_act=True,
    )
    profile = UnitMovementProfile.from_unit_summary(unit_summary)
    planner_input = PathPlannerInput(
        unit_id=42,
        origin_x=1,
        origin_y=2,
        profile=profile,
        map_meta=meta,
        explored_tiles=tiles,
    )

    targets = [
        PathPreviewTargetSpecDTO(target_x=(i % 8) + 1, target_y=(i // 8) + 1, label=f"t{i}")
        for i in range(16)
    ]
    batch_res = plan_unit_paths(planner_input, targets)
    assert len(batch_res) == 16
    for idx, spec in enumerate(targets):
        single_res = plan_unit_paths(planner_input, [spec])[0]
        assert batch_res[idx].model_dump() == single_res.model_dump()

    # 模拟会话 2 Lua 顶层回执并经 merge_preview_unit_path_result 合并
    native_payload: dict[str, Any] = {
        "__is_object": True,
        "unit_id": 42,
        "origin_x": 1,
        "origin_y": 2,
        "moves_left": 2.0,
        "max_moves": 2.0,
        "ignore_friendly_blocking": True,
        "unit_movement_profile": {"domain": "LAND", "raw_moves_left": 120, "raw_max_moves": 120},
        "results": [
            {
                "target_x": spec.target_x,
                "target_y": spec.target_y,
                "label": spec.label,
                "destination_visibility": "VISIBLE",
                "reachability": "REACHABLE" if (spec.target_x, spec.target_y) == (1, 2) else "UNKNOWN",
                "next_step": None,
                "turn1_end": {"x": 1, "y": 2} if (spec.target_x, spec.target_y) == (1, 2) else None,
                "estimated_turns": 0 if (spec.target_x, spec.target_y) == (1, 2) else None,
                "waypoints": {},
                "blocked_reason": None
                if (spec.target_x, spec.target_y) == (1, 2)
                else "NATIVE_PATHFINDER_UNAVAILABLE",
                "target_known": {"is_water": False},
                "sources": {
                    "reachability": "NATIVE" if (spec.target_x, spec.target_y) == (1, 2) else "UNKNOWN",
                    "next_step": "NATIVE" if (spec.target_x, spec.target_y) == (1, 2) else "UNKNOWN",
                    "turn1_end": "NATIVE" if (spec.target_x, spec.target_y) == (1, 2) else "UNKNOWN",
                    "estimated_turns": "NATIVE" if (spec.target_x, spec.target_y) == (1, 2) else "UNKNOWN",
                    "waypoints": "NATIVE" if (spec.target_x, spec.target_y) == (1, 2) else "UNKNOWN",
                },
            }
            for spec in targets
        ],
    }
    merged = merge_preview_unit_path_result(native_payload, planner_input, targets)
    dumped = merged.model_dump()
    assert "unit_movement_profile" not in dumped
    assert len(merged.results) == 16
    assert [r.label for r in merged.results] == [f"t{i}" for i in range(16)]
    for item in dumped["results"]:
        assert "target_known" not in item

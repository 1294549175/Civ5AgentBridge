"""离线 MOCK 沙盘域扩展：全图探索、元数据、通知/科技树与全量单位任务（`M2V2-WPA`）。

模块职责：
    作为 `OfflineCiv5Sandbox` 的私有业务域协作模块，承接 `M2V2-WPA` 新增 5 项接口的
    同步内存沙盘模拟，确保 `MOCK` 与 `LIVE` 返回 100% 同构 DTO 且具备核心状态联动：
    1. `mock_get_game_metadata`：对局静态/半静态元数据与黄金时代进度；
    2. `mock_get_explored_map`：分页/矩形窗无状态已探索地图（含规范河流边位、已揭盲改良/道路/城市，严守 `M2-R02`）；
    3. `mock_get_notifications`：本回合右侧事件通知流；
    4. `mock_get_tech_tree`：基于当前科研状态合成一致的完整科技树 DAG；
    5. `mock_execute_unit_mission`：全量 31 类单位扩展任务轻量状态机（建城、改良、掠夺、
       升级、解散、休眠唤醒、相邻换位、空军/核爆宣战守卫及 13 类伟人/宗教消耗技能）。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R06）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas` 及同包 `.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio`、`pydantic`、
      `runtime`、`server`、`cli` 或 `_oracle_cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import copy
import math
from typing import Any

from civ5_agent_console.schemas import (
    CitySummaryDTO,
    CivTraitDTO,
    DeltaObservationDTO,
    EnemyUnitDTO,
    ExploredMapDTO,
    ExploredMapRectDTO,
    ExploredTileCityDTO,
    ExploredTileDTO,
    ExploredTileUnitBriefDTO,
    ExploredTileYieldsDTO,
    GameMetadataDTO,
    NotificationItemDTO,
    NotificationsDTO,
    PathPreviewTargetSpecDTO,
    PlotImprovementStateDTO,
    PreviewUnitPathResultDTO,
    RiverEdgeLiteral,
    TechTreeDTO,
    TechTreeNodeDTO,
    TechUnlocksDTO,
    UnitMissionCategoryLiteral,
    UnitMissionResultDTO,
    UnitSummaryDTO,
)

from .errors import LuaRpcError
from .path_planner import (
    MapGridMeta,
    PathPlannerInput,
    ROAD_BASE_RAW_COST,
    ROAD_MACHINERY_RAW_COST,
    UnitMovementProfile,
    plan_unit_paths,
)

_TARGETED_MISSIONS: frozenset[str] = frozenset(
    {
        "SWAP_UNITS",
        "REBASE",
        "AIR_SWEEP",
        "NUKE",
        "PARADROP",
        "AIRLIFT",
        "EMBARK",
    }
)

_ZERO_MOVES_ALLOWED_MISSIONS: frozenset[str] = frozenset(
    {
        "WAKE",
        "CANCEL_ORDER",
        "DELETE",
    }
)

_GREAT_PERSON_CONSUMABLE_MISSIONS: frozenset[str] = frozenset(
    {
        "GREAT_SCIENTIST_DISCOVER",
        "GREAT_ENGINEER_HURRY",
        "GREAT_MERCHANT_TRADE",
        "GREAT_ARTIST_GOLDEN_AGE",
        "GREAT_WRITER_TREATISE",
        "GREAT_MUSICIAN_TOUR",
        "CREATE_GREAT_WORK",
        "SPREAD_RELIGION",
        "REMOVE_HERESY",
        "FOUND_RELIGION_UNIT",
        "ENHANCE_RELIGION_UNIT",
        "BUY_CITY_STATE",
        "SELL_EXOTIC_GOODS",
    }
)

_BUILD_TO_IMPROVEMENT: dict[str, tuple[str | None, str | None]] = {
    "BUILD_FARM": ("IMPROVEMENT_FARM", None),
    "BUILD_MINE": ("IMPROVEMENT_MINE", None),
    "BUILD_TRADING_POST": ("IMPROVEMENT_TRADING_POST", None),
    "BUILD_LUMBERMILL": ("IMPROVEMENT_LUMBERMILL", None),
    "BUILD_PASTURE": ("IMPROVEMENT_PASTURE", None),
    "BUILD_CAMP": ("IMPROVEMENT_CAMP", None),
    "BUILD_PLANTATION": ("IMPROVEMENT_PLANTATION", None),
    "BUILD_QUARRY": ("IMPROVEMENT_QUARRY", None),
    "BUILD_FORT": ("IMPROVEMENT_FORT", None),
    "BUILD_ROAD": (None, "ROUTE_ROAD"),
    "BUILD_RAILROAD": (None, "ROUTE_RAILROAD"),
}

_UPGRADE_CHAIN: dict[str, tuple[str, int, int, int]] = {
    # 原单位类型 -> (进阶单位类型, 金币花费, 进阶近战力, 进阶远程力)
    "UNIT_WARRIOR": ("UNIT_SWORDSMAN", 80, 14, 0),
    "UNIT_SPEARMAN": ("UNIT_PIKEMAN", 100, 16, 0),
    "UNIT_ARCHER": ("UNIT_COMPOSITE_BOWMAN", 80, 7, 11),
    "UNIT_COMPOSITE_BOWMAN": ("UNIT_CROSSBOWMAN", 120, 13, 18),
    "UNIT_SCOUT": ("UNIT_ARCHER", 60, 5, 7),
}


def _hex_distance_odd_r(x1: int, y1: int, x2: int, y2: int) -> int:
    """计算 odd-r 六边形网格两点间最小格距（与 `mock_sandbox.hex_distance` 完全一致）。"""
    cx1 = x1 - (y1 - (y1 & 1)) // 2
    cz1 = y1
    cy1 = -cx1 - cz1

    cx2 = x2 - (y2 - (y2 & 1)) // 2
    cz2 = y2
    cy2 = -cx2 - cz2
    return max(abs(cx1 - cx2), abs(cy1 - cy2), abs(cz1 - cz2))


def _compute_mock_map_bounds(sandbox: Any) -> tuple[int, int]:
    """根据当前沙盘已知地块、单位与城市坐标推导合理的地图尺寸 `(width, height)`。"""
    max_x = 39
    max_y = 29
    for coord in sandbox._map_tiles:
        max_x = max(max_x, coord[0])
        max_y = max(max_y, coord[1])
    for coord in sandbox._revealed_coords:
        max_x = max(max_x, coord[0])
        max_y = max(max_y, coord[1])
    for unit in sandbox._our_units.values():
        max_x = max(max_x, unit.x)
        max_y = max(max_y, unit.y)
    for city in sandbox._our_cities.values():
        max_x = max(max_x, city.x)
        max_y = max(max_y, city.y)
    return max_x + 1, max_y + 1


def mock_get_game_metadata(sandbox: Any) -> GameMetadataDTO:
    """在离线沙盘中返回当前对局的静态与半静态元数据快照。

    为什么要这样做：
        优先尊重快照 `v2_extensions["game_metadata"]` 中预置的真值，缺失时依据当前沙盘
        回合数、文明名称与地图尺寸合成与 `CAB_Collector.GetGameMetadata` 100% 同构的 DTO。
    """
    ext_meta = sandbox._v2_extensions.get("game_metadata")
    if isinstance(ext_meta, dict):
        merged = copy.deepcopy(ext_meta)
        merged.setdefault("current_turn", sandbox._turn_number)
        return GameMetadataDTO.model_validate(merged)

    map_width, map_height = _compute_mock_map_bounds(sandbox)
    return GameMetadataDTO(
        game_speed="GAMESPEED_STANDARD",
        handicap="HANDICAP_PRINCE",
        current_era="ERA_CLASSICAL",
        current_era_id=1,
        current_turn=sandbox._turn_number,
        max_turns=500,
        map_width=map_width,
        map_height=map_height,
        is_wrap_x=True,
        is_wrap_y=False,
        enabled_victories=[
            "VICTORY_TIME",
            "VICTORY_SPACE",
            "VICTORY_DOMINATION",
            "VICTORY_CULTURAL",
            "VICTORY_DIPLOMATIC",
        ],
        civ_type="CIVILIZATION_CHINA",
        civ_name=sandbox._player_civ,
        leader_type="LEADER_WU_ZETIAN",
        leader_name="武则天",
        civ_traits=[
            CivTraitDTO(
                trait_type="TRAIT_ART_OF_WAR",
                short_description="孙子兵法",
                description="大将军战斗加成提升 15%，且大将军产生速率提升 50%。",
            )
        ],
        is_golden_age=bool(sandbox._v2_extensions.get("golden_age_turns_left", 0) > 0),
        golden_age_progress=int(sandbox._v2_extensions.get("golden_age_progress", 180)),
        golden_age_threshold=int(sandbox._v2_extensions.get("golden_age_threshold", 500)),
        golden_age_turns_left=int(sandbox._v2_extensions.get("golden_age_turns_left", 0)),
    )


_CANONICAL_RIVER_EDGES: tuple[RiverEdgeLiteral, ...] = ("E", "SE", "SW")


def _normalize_mock_river_edges(meta: dict[str, Any]) -> list[RiverEdgeLiteral]:
    """提取并规范化沙盘地块元数据中的六边形河流边列表。

    为什么要这样做：
        保证返回的 `river_edges` 严格按 `("E", "SE", "SW")` 规范顺序去重输出，
        与 `CAB_Collector_Tactical.lua` `collectRiverEdges` 行为完全同构。
    """
    raw_edges = meta.get("river_edges")
    if not isinstance(raw_edges, (list, tuple, set)):
        return []
    raw_set = {str(e).upper() for e in raw_edges if isinstance(e, str)}
    return [edge for edge in _CANONICAL_RIVER_EDGES if edge in raw_set]


def _build_mock_explored_tile_city(
    sandbox: Any,
    x: int,
    y: int,
    *,
    meta: dict[str, Any],
    is_vis: bool,
) -> ExploredTileCityDTO | None:
    """构造已探索地块上的城市摘要 DTO（支持己方城市、非己方城市及显式元数据覆盖）。

    为什么要这样做：
        人类玩家在迷雾（`REVEALED_FOG`）与可见格（`VISIBLE`）均可直接观察已探索城市，
        自动关联沙盘城市池可让单次 `get_explored_map` 无状态返回城市全貌。
    """
    raw_city = meta.get("city")
    if isinstance(raw_city, dict):
        payload = dict(raw_city)
        payload.setdefault("in_fog", not is_vis)
        return ExploredTileCityDTO.model_validate(payload)

    active_pid = int(getattr(sandbox, "_active_player_id", 0))
    for our_city in getattr(sandbox, "_our_cities", {}).values():
        if (our_city.x, our_city.y) == (x, y):
            detail = getattr(sandbox, "_city_details", {}).get(our_city.city_id)
            is_cap = bool(detail.city.is_capital) if detail is not None else False
            is_pup = bool(detail.city.is_puppet) if detail is not None else False
            return ExploredTileCityDTO(
                city_id=our_city.city_id,
                owner_id=active_pid,
                name=our_city.name,
                pop=our_city.pop,
                hp=our_city.hp,
                max_hp=our_city.max_hp,
                is_capital=is_cap,
                is_puppet=is_pup,
                is_hostile=False,
                in_fog=not is_vis,
            )

    war_teams: set[int] = getattr(sandbox, "_war_teams", set())
    for enemy_city in getattr(sandbox, "_enemy_cities", {}).values():
        if (enemy_city.x, enemy_city.y) == (x, y):
            owner_id = enemy_city.owner_id if enemy_city.owner_id is not None else -1
            is_hostile = bool(enemy_city.is_at_war) or (owner_id in war_teams)
            return ExploredTileCityDTO(
                city_id=enemy_city.city_id,
                owner_id=owner_id,
                name=enemy_city.name,
                pop=enemy_city.pop or 0,
                hp=enemy_city.hp,
                max_hp=200,
                is_capital=False,
                is_puppet=False,
                is_hostile=is_hostile,
                in_fog=not is_vis,
            )

    return None


def _collect_mock_visible_unit_stacks(
    sandbox: Any,
    x: int,
    y: int,
) -> tuple[list[ExploredTileUnitBriefDTO], list[EnemyUnitDTO]]:
    """收集实时可见地块上的全部存活友军简表与全部可见敌军列表。

    为什么要这样做：
        区分战斗兵力（`is_combat=True`）与工人/移民等平民单位（`is_combat=False`），
        完整保留同格军民叠栈信息，避免单值 `friendly_unit_id` 掩盖叠栈工人。
    """
    friendly_stack: list[ExploredTileUnitBriefDTO] = []
    for unit_id in sorted(getattr(sandbox, "_our_units", {})):
        u = sandbox._our_units[unit_id]
        if u.hp > 0 and (u.x, u.y) == (x, y):
            friendly_stack.append(
                ExploredTileUnitBriefDTO(
                    unit_id=u.unit_id,
                    unit_type=u.unit_type,
                    name=u.name,
                    domain=u.domain,
                    is_combat=(u.combat_str > 0 or u.ranged_str > 0),
                    hp=u.hp,
                )
            )

    enemy_stack: list[EnemyUnitDTO] = []
    for enemy_id in sorted(getattr(sandbox, "_all_truth_enemies", {})):
        e = sandbox._all_truth_enemies[enemy_id]
        if e.hp > 0 and not e.enemy_killed and (e.x, e.y) == (x, y):
            enemy_stack.append(e.model_copy(deep=True))

    return friendly_stack, enemy_stack


def mock_get_explored_map(
    sandbox: Any,
    *,
    page: int = 1,
    page_size: int = 200,
    x1: int | None = None,
    y1: int | None = None,
    x2: int | None = None,
    y2: int | None = None,
    only_visible: bool = False,
    for_path_preview: bool = False,
) -> ExploredMapDTO:
    """按分页与可选矩形窗口返回沙盘中已探索地块（严守战争迷雾红线 `M2-R02`）。

    为什么要这样做：
        1. 绝不导出未探索黑雾格（仅遍历 `sandbox._revealed_coords`）；
        2. 已探索格（`VISIBLE` 与 `REVEALED_FOG`）无状态直出地形、河流边位 `river_edges`、
           湖泊、已揭盲归属/改良/道路、掠夺态、古代遗迹及城市摘要；
        3. 迷雾格（`REVEALED_FOG`）绝不填充任何实时兵力或工人等单位信息；
        4. 与 `CAB_Collector.GetExploredMapSnapshot` 保持完全一致的分页与矩形归一化语义。
    """
    if page < 1:
        raise LuaRpcError("Invalid 'page': expected integer >= 1", code="INVALID_PARAMS")
    if page_size < 1:
        raise LuaRpcError("Invalid 'page_size': expected integer >= 1", code="INVALID_PARAMS")

    rect_args = (x1, y1, x2, y2)
    rect_dto: ExploredMapRectDTO | None = None
    if any(val is not None for val in rect_args):
        if not all(val is not None for val in rect_args):
            raise LuaRpcError(
                "Invalid rect bounds: x1, y1, x2, y2 must all be provided together",
                code="INVALID_PARAMS",
            )
        assert x1 is not None and y1 is not None and x2 is not None and y2 is not None
        rect_dto = ExploredMapRectDTO(
            x1=min(x1, x2),
            y1=min(y1, y2),
            x2=max(x1, x2),
            y2=max(y1, y2),
        )

    map_width, map_height = _compute_mock_map_bounds(sandbox)
    total_plots = map_width * map_height
    visible_coords: set[tuple[int, int]] = sandbox._compute_visible_coords()

    # 按 (y, x) 确定性排序遍历已探索格
    ordered_revealed = sorted(sandbox._revealed_coords, key=lambda c: (c[1], c[0]))

    revealed_total = 0
    matched_coords: list[tuple[tuple[int, int], bool]] = []
    for coord in ordered_revealed:
        cx, cy = coord
        if rect_dto is not None:
            if not (rect_dto.x1 <= cx <= rect_dto.x2 and rect_dto.y1 <= cy <= rect_dto.y2):
                continue
        revealed_total += 1
        is_vis = coord in visible_coords
        if only_visible and not is_vis:
            continue
        matched_coords.append((coord, is_vis))

    matched_total = len(matched_coords)
    total_pages = math.ceil(matched_total / page_size) if matched_total > 0 else 0
    start_idx = (page - 1) * page_size
    end_idx = start_idx + page_size
    has_more = end_idx < matched_total

    tiles: list[ExploredTileDTO] = []
    for (cx, cy), is_vis in matched_coords[start_idx:end_idx]:
        meta = sandbox._ensure_tile_meta(cx, cy)
        terrain = str(meta.get("terrain", "TERRAIN_GRASS"))
        path_fog = for_path_preview and not is_vis
        feature = None if path_fog else meta.get("feature")
        is_hills = bool(meta.get("is_hills", False))
        is_water = bool(meta.get("is_water", terrain in ("TERRAIN_COAST", "TERRAIN_OCEAN")))
        is_lake = bool(meta.get("is_lake", False))
        river_edges = _normalize_mock_river_edges(meta)
        has_river = bool(meta.get("has_river", False)) or bool(river_edges)
        raw_yields = meta.get("yields")
        yields_dto = (
            ExploredTileYieldsDTO.model_validate(raw_yields)
            if isinstance(raw_yields, dict)
            else ExploredTileYieldsDTO(
                food=1 if not is_hills and not is_water else (1 if is_water else 0),
                production=2 if is_hills else 1,
                gold=1 if has_river else 0,
            )
        )

        owner_raw = (
            meta.get("revealed_owner_id", -1 if path_fog else meta.get("owner_id", -1))
            if not is_vis
            else meta.get("owner_id", -1)
        )
        imp_raw = (
            meta.get("revealed_improvement", meta.get("improvement"))
            if not is_vis
            else meta.get("improvement")
        )
        imp_val = imp_raw if isinstance(imp_raw, str) else None
        route_raw = (
            meta.get("revealed_route_type", None if path_fog else meta.get("route_type"))
            if not is_vis
            else meta.get("route_type")
        )
        route_val = route_raw if isinstance(route_raw, str) else None
        city_dto = None if path_fog else _build_mock_explored_tile_city(
            sandbox,
            cx,
            cy,
            meta=meta,
            is_vis=is_vis,
        )

        tile_kwargs: dict[str, Any] = {
            "x": cx,
            "y": cy,
            "visibility": "VISIBLE" if is_vis else "REVEALED_FOG",
            "terrain": terrain,
            "feature": feature if isinstance(feature, str) else None,
            "natural_wonder": meta.get("natural_wonder")
            if isinstance(meta.get("natural_wonder"), str)
            else None,
            "is_hills": is_hills,
            "is_mountain": bool(meta.get("is_mountain", terrain == "TERRAIN_MOUNTAIN")),
            "is_water": is_water,
            "is_lake": is_lake,
            "is_fresh_water": bool(meta.get("is_fresh_water", has_river or is_lake)),
            "has_river": has_river,
            "river_edges": river_edges,
            "owner_id": int(owner_raw),
            "resource_type": meta.get("resource_type")
            if isinstance(meta.get("resource_type"), str)
            else None,
            "resource_count": int(meta["resource_count"])
            if isinstance(meta.get("resource_count"), int)
            else None,
            "yields": yields_dto,
            "improvement": imp_val,
            "is_pillaged": bool(meta.get("is_pillaged", False)) if imp_val is not None else False,
            "route_type": route_val,
            "is_route_pillaged": None if path_fog else (
                bool(meta.get("is_route_pillaged", False)) if route_val is not None else False
            ),
            "has_goody_hut": bool(meta.get("has_goody_hut", False)),
            "city": city_dto,
        }

        # 仅实时可见格导出兵力与工人等实时单位状态，迷雾格严格保持 None（M2-R02）
        if is_vis:
            friendly = sandbox._is_coord_occupied_by_friendly(cx, cy)
            enemy = sandbox._find_visible_enemy_at(cx, cy)
            friendly_stack, enemy_stack = _collect_mock_visible_unit_stacks(sandbox, cx, cy)
            tile_kwargs.update(
                {
                    "friendly_unit_id": friendly.unit_id if friendly is not None else None,
                    "enemy_unit": enemy.model_copy(deep=True) if enemy is not None else None,
                    "friendly_units": friendly_stack,
                    "enemy_units": enemy_stack,
                }
            )

        tiles.append(ExploredTileDTO(**tile_kwargs))

    return ExploredMapDTO(
        map_width=map_width,
        map_height=map_height,
        total_plots=total_plots,
        revealed_total=revealed_total,
        matched_total=matched_total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        has_more=has_more,
        rect=rect_dto,
        tiles=tiles,
    )


def mock_get_notifications(sandbox: Any) -> NotificationsDTO:
    """在离线沙盘中返回本回合右侧事件通知流快照。"""
    raw_notifs = sandbox._v2_extensions.get("notifications")
    items: list[NotificationItemDTO] = []
    if isinstance(raw_notifs, list):
        for idx, entry in enumerate(raw_notifs):
            if isinstance(entry, dict):
                copied = copy.deepcopy(entry)
                copied.setdefault("slot_index", idx)
                copied.setdefault("notif_index", idx)
                copied.setdefault("turn", sandbox._turn_number)
                items.append(NotificationItemDTO.model_validate(copied))
    else:
        # 若快照未显式预置通知，依据当前可见敌军生成一条确定性默认侦察告警通知
        visible_coords = sandbox._compute_visible_coords()
        for enemy_id in sorted(sandbox._all_truth_enemies):
            enemy = sandbox._all_truth_enemies[enemy_id]
            if enemy.hp > 0 and not enemy.enemy_killed and (enemy.x, enemy.y) in visible_coords:
                items.append(
                    NotificationItemDTO(
                        slot_index=0,
                        notif_index=100,
                        type_id=26,
                        type_name="NOTIFICATION_ENEMY_IN_TERRITORY",
                        summary="发现敌军单位",
                        message=f"在 ({enemy.x}, {enemy.y}) 附近发现 {enemy.unit_type}。",
                        x=enemy.x,
                        y=enemy.y,
                        turn=sandbox._turn_number,
                        is_dismissable=True,
                    )
                )
                break

    return NotificationsDTO(
        turn_number=sandbox._turn_number,
        count=len(items),
        notifications=items,
    )


def mock_get_tech_tree(sandbox: Any) -> TechTreeDTO:
    """在离线沙盘中返回与当前科研选项保持一致的完整科技树 DAG 快照。"""
    ext_tree = sandbox._v2_extensions.get("tech_tree")
    if isinstance(ext_tree, dict):
        return TechTreeDTO.model_validate(copy.deepcopy(ext_tree))

    ro = sandbox._research_options
    cur = ro.current_research
    current_id = cur.tech_id if cur is not None else -1
    current_type = cur.tech_type if cur is not None else None

    techs: list[TechTreeNodeDTO] = []
    existing_types: set[str] = set()
    existing_ids: set[int] = set()

    # 1. 已研发科技（优先使用快照中的 researched_techs）
    researched_list = list(ro.researched_techs) or [
        "TECH_AGRICULTURE",
        "TECH_POTTERY",
        "TECH_MINING",
    ]
    for idx, ttype in enumerate(researched_list):
        if ttype in existing_types:
            continue
        existing_types.add(ttype)
        existing_ids.add(idx)
        techs.append(
            TechTreeNodeDTO(
                tech_id=idx,
                tech_type=ttype,
                name=ttype,
                era="ERA_ANCIENT",
                cost=35,
                progress=35,
                turns_left=0,
                status="RESEARCHED",
                grid_x=0 if idx == 0 else 1,
                grid_y=idx % 8,
                prereqs=[] if idx == 0 else [researched_list[0]],
                unlocks=TechUnlocksDTO(),
            )
        )

    # 2. 当前研究科技
    if cur is not None and cur.tech_type not in existing_types:
        existing_types.add(cur.tech_type)
        existing_ids.add(cur.tech_id)
        techs.append(
            TechTreeNodeDTO(
                tech_id=cur.tech_id,
                tech_type=cur.tech_type,
                name=cur.name or cur.tech_type,
                era=cur.era or "ERA_CLASSICAL",
                cost=cur.cost,
                progress=cur.progress,
                turns_left=cur.turns_left,
                status="RESEARCHING",
                grid_x=2,
                grid_y=0,
                prereqs=[researched_list[-1]] if researched_list else [],
                unlocks=TechUnlocksDTO(),
            )
        )

    # 3. 当前可选科技
    for idx, opt in enumerate(ro.available_techs):
        if opt.tech_type in existing_types or opt.tech_id in existing_ids:
            continue
        existing_types.add(opt.tech_type)
        existing_ids.add(opt.tech_id)
        is_current = opt.tech_id == current_id
        techs.append(
            TechTreeNodeDTO(
                tech_id=opt.tech_id,
                tech_type=opt.tech_type,
                name=opt.name,
                era=opt.era or "ERA_CLASSICAL",
                cost=opt.cost,
                progress=opt.progress,
                turns_left=opt.turns_left,
                status="RESEARCHING" if is_current else "AVAILABLE",
                grid_x=2,
                grid_y=(idx + 1) % 8,
                prereqs=[researched_list[-1]] if researched_list else [],
                unlocks=TechUnlocksDTO(),
            )
        )

    # 4. 追加一个后续锁定节点以体现完整 DAG 拓扑
    if "TECH_EDUCATION" not in existing_types:
        techs.append(
            TechTreeNodeDTO(
                tech_id=99,
                tech_type="TECH_EDUCATION",
                name="教育学",
                era="ERA_MEDIEVAL",
                cost=485,
                progress=0,
                turns_left=max(1, math.ceil(485 / max(1, ro.science_per_turn or 1))),
                status="LOCKED",
                grid_x=5,
                grid_y=2,
                prereqs=["TECH_THEOLOGY", "TECH_CIVIL_SERVICE"],
                unlocks=TechUnlocksDTO(buildings=["BUILDING_UNIVERSITY"]),
            )
        )

    researched_count = sum(1 for t in techs if t.status == "RESEARCHED")
    return TechTreeDTO(
        current_research_id=current_id,
        current_research_type=current_type,
        science_per_turn=ro.science_per_turn,
        researched_count=researched_count,
        total_count=len(techs),
        techs=techs,
    )


def _snapshot_mock_plot_state(sandbox: Any, x: int, y: int) -> PlotImprovementStateDTO:
    """读取沙盘指定坐标的地块改良与道路状态快照。"""
    meta = sandbox._ensure_tile_meta(x, y)
    return PlotImprovementStateDTO(
        x=x,
        y=y,
        improvement=meta.get("improvement") if isinstance(meta.get("improvement"), str) else None,
        is_pillaged=bool(meta.get("is_pillaged", False)),
        route_type=meta.get("route_type") if isinstance(meta.get("route_type"), str) else None,
        is_route_pillaged=bool(meta.get("is_route_pillaged", False)),
    )


def _compute_delta_obs(
    sandbox: Any,
    before_revealed: set[tuple[int, int]],
    before_visible_enemy_ids: set[str],
    target_enemy_after: EnemyUnitDTO | None = None,
) -> DeltaObservationDTO:
    """刷新沙盘视野后计算新揭盲格数与新发现敌军列表。"""
    sandbox._refresh_visibility()
    after_revealed = set(sandbox._revealed_coords)
    newly_revealed = len(after_revealed - before_revealed)

    visible_coords = sandbox._compute_visible_coords()
    newly_spotted: list[EnemyUnitDTO] = []
    for enemy_id in sorted(sandbox._all_truth_enemies):
        enemy = sandbox._all_truth_enemies[enemy_id]
        if enemy.hp <= 0 or enemy.enemy_killed:
            continue
        if (enemy.x, enemy.y) in visible_coords and enemy_id not in before_visible_enemy_ids:
            newly_spotted.append(enemy.model_copy(deep=True))

    return DeltaObservationDTO(
        newly_revealed_tiles_count=newly_revealed,
        newly_spotted_enemies=newly_spotted,
        newly_spotted_count=len(newly_spotted),
        target_enemy_after=target_enemy_after.model_copy(deep=True)
        if target_enemy_after is not None
        else None,
    )


def mock_execute_unit_mission(
    sandbox: Any,
    *,
    unit_id: int,
    mission_category: UnitMissionCategoryLiteral,
    target_x: int | None = None,
    target_y: int | None = None,
    build_type: str | None = None,
    allow_declare_war: bool = False,
) -> UnitMissionResultDTO:
    """在离线沙盘中执行全量 31 类单位扩展任务并返回与 LIVE 同构的 `UnitMissionResultDTO`。"""
    unit = sandbox._get_alive_unit_or_raise(unit_id)
    cat = str(mission_category)

    if unit.moves_left <= 0 and cat not in _ZERO_MOVES_ALLOWED_MISSIONS:
        raise LuaRpcError(
            f"单位 {unit_id} 剩余移动力不足，无法执行任务 {cat}",
            code="NO_MOVES_LEFT",
            details={"unit_id": unit_id, "mission_category": cat},
        )

    ux, uy = unit.x, unit.y
    before_revealed = set(sandbox._revealed_coords)
    visible_before = sandbox._compute_visible_coords()
    before_visible_enemy_ids = {
        eid
        for eid, enemy in sandbox._all_truth_enemies.items()
        if enemy.hp > 0 and not enemy.enemy_killed and (enemy.x, enemy.y) in visible_before
    }

    # 1. 建城（FOUND_CITY）
    if cat == "FOUND_CITY":
        new_city_id = max([0, *sandbox._our_cities.keys()]) + 1
        new_city = CitySummaryDTO(
            city_id=new_city_id,
            name=f"新建城-{new_city_id}",
            x=ux,
            y=uy,
            pop=1,
            hp=200,
            max_hp=200,
            yields={"food": 2, "food_net": 2, "production": 2, "gold": 1, "science": 1, "culture": 1, "faith": 0},
        )
        sandbox._our_cities[new_city_id] = new_city
        sandbox._city_details[new_city_id] = sandbox._build_default_city_detail(new_city)
        del sandbox._our_units[unit_id]
        sandbox._unit_skipped_this_turn.discard(unit_id)
        delta_obs = _compute_delta_obs(sandbox, before_revealed, before_visible_enemy_ids)
        return UnitMissionResultDTO(
            executed=True,
            applied=True,
            mission_category=cat,
            unit_id=unit_id,
            unit_consumed=True,
            unit_after=None,
            target_x=ux,
            target_y=uy,
            founded_city_id=new_city_id,
            founded_city=new_city.model_copy(deep=True),
            delta_observation=delta_obs,
        )

    # 2. 工人改良建造（BUILD_IMPROVEMENT）
    if cat == "BUILD_IMPROVEMENT":
        if not build_type or not build_type.strip():
            raise LuaRpcError("BUILD_IMPROVEMENT 必须提供非空 build_type", code="INVALID_PARAMS")
        clean_build = build_type.strip()
        meta = copy.deepcopy(sandbox._ensure_tile_meta(ux, uy))
        sandbox._map_tiles[(ux, uy)] = meta
        imp_name, route_name = _BUILD_TO_IMPROVEMENT.get(clean_build, (clean_build, None))
        if imp_name is not None:
            meta["improvement"] = imp_name
            meta.pop("revealed_improvement", None)
            meta["is_pillaged"] = False
        if route_name is not None:
            meta["route_type"] = route_name
            meta.pop("revealed_route_type", None)
            meta["is_route_pillaged"] = False
        unit.moves_left = 0.0
        sandbox._unit_skipped_this_turn.add(unit_id)
        return UnitMissionResultDTO(
            executed=True,
            applied=True,
            mission_category=cat,
            unit_id=unit_id,
            unit_consumed=False,
            unit_after=unit.model_copy(deep=True),
            target_x=ux,
            target_y=uy,
            build_type=clean_build,
            plot_after=_snapshot_mock_plot_state(sandbox, ux, uy),
        )

    # 3. 掠夺（PILLAGE）
    if cat == "PILLAGE":
        meta = copy.deepcopy(sandbox._ensure_tile_meta(ux, uy))
        sandbox._map_tiles[(ux, uy)] = meta
        hp_before = unit.hp
        gold_before = sandbox._economy.gold
        meta["is_pillaged"] = True
        unit.hp = min(100, unit.hp + 25)
        unit.moves_left = max(0.0, unit.moves_left - 1.0)
        gold_gained = 15
        sandbox._economy.gold += gold_gained
        return UnitMissionResultDTO(
            executed=True,
            applied=True,
            mission_category=cat,
            unit_id=unit_id,
            unit_consumed=False,
            unit_after=unit.model_copy(deep=True),
            target_x=ux,
            target_y=uy,
            plot_after=_snapshot_mock_plot_state(sandbox, ux, uy),
            gold_before=gold_before,
            gold_after=sandbox._economy.gold,
            gold_gained=gold_gained,
            hp_before=hp_before,
            hp_after=unit.hp,
        )

    # 4. 升级（UPGRADE）
    if cat == "UPGRADE":
        upgrade_info = _UPGRADE_CHAIN.get(unit.unit_type)
        if upgrade_info is None:
            raise LuaRpcError(
                f"单位类型 {unit.unit_type} 当前不可升级",
                code="CANNOT_UPGRADE",
                details={"unit_id": unit_id, "unit_type": unit.unit_type},
            )
        new_type, cost, new_cs, new_rcs = upgrade_info
        if sandbox._economy.gold < cost:
            raise LuaRpcError(
                f"金币不足：升级 {unit.unit_type} -> {new_type} 需要 {cost}，当前 {sandbox._economy.gold}",
                code="INSUFFICIENT_GOLD",
                details={"required": cost, "current_gold": sandbox._economy.gold},
            )
        gold_before = sandbox._economy.gold
        sandbox._economy.gold -= cost
        unit.unit_type = new_type
        unit.combat_str = new_cs
        unit.ranged_str = new_rcs
        unit.moves_left = 0.0
        sandbox._unit_skipped_this_turn.add(unit_id)
        return UnitMissionResultDTO(
            executed=True,
            applied=True,
            mission_category=cat,
            unit_id=unit_id,
            unit_consumed=False,
            unit_after=unit.model_copy(deep=True),
            target_x=ux,
            target_y=uy,
            upgraded_unit_id=unit_id,
            gold_before=gold_before,
            gold_after=sandbox._economy.gold,
            gold_spent=cost,
        )

    # 5. 解散 / 赠送（DELETE / GIFT_UNIT）
    if cat in {"DELETE", "GIFT_UNIT"}:
        del sandbox._our_units[unit_id]
        sandbox._unit_skipped_this_turn.discard(unit_id)
        sandbox._refresh_visibility()
        return UnitMissionResultDTO(
            executed=True,
            applied=True,
            mission_category=cat,
            unit_id=unit_id,
            unit_consumed=True,
            unit_after=None,
            target_x=ux,
            target_y=uy,
        )

    # 6. 休眠 / 警戒 / 截击 / 唤醒 / 取消指令
    if cat in {"SLEEP", "ALERT", "AIR_PATROL"}:
        sandbox._unit_skipped_this_turn.add(unit_id)
        return UnitMissionResultDTO(
            executed=True,
            applied=True,
            mission_category=cat,
            unit_id=unit_id,
            unit_consumed=False,
            unit_after=unit.model_copy(deep=True),
            target_x=ux,
            target_y=uy,
        )

    if cat in {"WAKE", "CANCEL_ORDER"}:
        sandbox._unit_skipped_this_turn.discard(unit_id)
        return UnitMissionResultDTO(
            executed=True,
            applied=True,
            mission_category=cat,
            unit_id=unit_id,
            unit_consumed=False,
            unit_after=unit.model_copy(deep=True),
            target_x=ux,
            target_y=uy,
        )

    # 7. 定向坐标任务（SWAP_UNITS / REBASE / AIR_SWEEP / NUKE / PARADROP / AIRLIFT / EMBARK）
    if cat in _TARGETED_MISSIONS:
        if target_x is None or target_y is None:
            raise LuaRpcError(f"任务 {cat} 必须提供 target_x 与 target_y", code="INVALID_PARAMS")

        tx, ty = target_x, target_y
        if cat == "SWAP_UNITS":
            if _hex_distance_odd_r(ux, uy, tx, ty) != 1:
                raise LuaRpcError("SWAP_UNITS 要求目标格与当前格相邻（距离为 1）", code="INVALID_TARGET")
            other = sandbox._is_coord_occupied_by_friendly(tx, ty, exclude_unit_id=unit_id)
            if other is None:
                raise LuaRpcError("SWAP_UNITS 目标格无己方可互换单位", code="INVALID_TARGET")
            other.x, other.y = ux, uy
            unit.x, unit.y = tx, ty
            unit.moves_left = max(0.0, unit.moves_left - 1.0)
            delta_obs = _compute_delta_obs(sandbox, before_revealed, before_visible_enemy_ids)
            return UnitMissionResultDTO(
                executed=True,
                applied=True,
                mission_category=cat,
                unit_id=unit_id,
                unit_consumed=False,
                unit_after=unit.model_copy(deep=True),
                target_x=tx,
                target_y=ty,
                delta_observation=delta_obs,
            )

        if cat in {"REBASE", "PARADROP", "AIRLIFT", "EMBARK"}:
            if cat == "PARADROP" and (tx, ty) not in visible_before:
                raise LuaRpcError("PARADROP 目标格必须实时可见（严守迷雾红线）", code="INVALID_TARGET")
            unit.x, unit.y = tx, ty
            unit.moves_left = 0.0
            sandbox._unit_skipped_this_turn.add(unit_id)
            delta_obs = _compute_delta_obs(sandbox, before_revealed, before_visible_enemy_ids)
            return UnitMissionResultDTO(
                executed=True,
                applied=True,
                mission_category=cat,
                unit_id=unit_id,
                unit_consumed=False,
                unit_after=unit.model_copy(deep=True),
                target_x=tx,
                target_y=ty,
                delta_observation=delta_obs,
            )

        # AIR_SWEEP / NUKE：宣战护栏 + 目标区域伤害
        if cat == "AIR_SWEEP" and (tx, ty) not in visible_before:
            raise LuaRpcError("AIR_SWEEP 目标格必须实时可见（严守迷雾红线）", code="INVALID_TARGET")
        if cat == "NUKE" and (tx, ty) not in sandbox._revealed_coords:
            raise LuaRpcError("不能向未探索黑雾格发射核弹（严守迷雾红线）", code="INVALID_TARGET")

        war_declared = False
        declared_owner: int | None = None
        target_enemy_after: EnemyUnitDTO | None = None

        blast_radius = 2 if cat == "NUKE" else 0
        for enemy in sandbox._all_truth_enemies.values():
            if enemy.hp <= 0 or enemy.enemy_killed:
                continue
            if _hex_distance_odd_r(tx, ty, enemy.x, enemy.y) <= blast_radius:
                is_barb = enemy.owner_id == 63 or enemy.is_barbarian
                allowed, err_msg, d_owner = sandbox._check_war_guard(
                    owner_id=enemy.owner_id,
                    owner_name=f"Player {enemy.owner_id}",
                    is_barbarian=is_barb,
                    allow_declare_war=allow_declare_war,
                )
                if not allowed:
                    return UnitMissionResultDTO(
                        executed=False,
                        applied=False,
                        mission_category=cat,
                        unit_id=unit_id,
                        unit_consumed=False,
                        unit_after=unit.model_copy(deep=True),
                        target_x=tx,
                        target_y=ty,
                        error_reason=err_msg,
                    )
                if d_owner is not None:
                    war_declared = True
                    declared_owner = d_owner

        if cat == "NUKE":
            for enemy in sandbox._all_truth_enemies.values():
                if enemy.hp <= 0 or enemy.enemy_killed:
                    continue
                if _hex_distance_odd_r(tx, ty, enemy.x, enemy.y) <= 2:
                    enemy.hp = max(0, enemy.hp - 60)
                    if enemy.hp == 0:
                        enemy.enemy_killed = True
                    if (enemy.x, enemy.y) == (tx, ty):
                        target_enemy_after = enemy
            del sandbox._our_units[unit_id]
            sandbox._unit_skipped_this_turn.discard(unit_id)
            delta_obs = _compute_delta_obs(
                sandbox, before_revealed, before_visible_enemy_ids, target_enemy_after
            )
            return UnitMissionResultDTO(
                executed=True,
                applied=True,
                mission_category=cat,
                unit_id=unit_id,
                unit_consumed=True,
                unit_after=None,
                target_x=tx,
                target_y=ty,
                delta_observation=delta_obs,
                war_declared=war_declared,
                war_declared_target_player_id=declared_owner,
                war_declared_target_team_id=declared_owner,
            )

        # AIR_SWEEP
        unit.moves_left = 0.0
        sandbox._unit_skipped_this_turn.add(unit_id)
        delta_obs = _compute_delta_obs(sandbox, before_revealed, before_visible_enemy_ids)
        return UnitMissionResultDTO(
            executed=True,
            applied=True,
            mission_category=cat,
            unit_id=unit_id,
            unit_consumed=False,
            unit_after=unit.model_copy(deep=True),
            target_x=tx,
            target_y=ty,
            delta_observation=delta_obs,
            war_declared=war_declared,
            war_declared_target_player_id=declared_owner,
            war_declared_target_team_id=declared_owner,
        )

    # 8. 13 类伟人 / 宗教 / 特色消耗任务
    if cat in _GREAT_PERSON_CONSUMABLE_MISSIONS:
        gold_delta = 0
        culture_delta = 0
        faith_delta = 0
        ga_turns_after = int(sandbox._v2_extensions.get("golden_age_turns_left", 0))

        if cat in {"GREAT_MERCHANT_TRADE", "SELL_EXOTIC_GOODS"}:
            gold_delta = 350
            sandbox._economy.gold += gold_delta
        elif cat == "GREAT_WRITER_TREATISE":
            culture_delta = 200
        elif cat == "GREAT_ARTIST_GOLDEN_AGE":
            ga_turns_after += 8
            sandbox._v2_extensions["golden_age_turns_left"] = ga_turns_after

        del sandbox._our_units[unit_id]
        sandbox._unit_skipped_this_turn.discard(unit_id)
        sandbox._refresh_visibility()
        return UnitMissionResultDTO(
            executed=True,
            applied=True,
            mission_category=cat,
            unit_id=unit_id,
            unit_consumed=True,
            unit_after=None,
            target_x=ux,
            target_y=uy,
            gold_delta=gold_delta,
            culture_delta=culture_delta,
            faith_delta=faith_delta,
            golden_age_turns_after=ga_turns_after,
            end_turn_status=sandbox.get_end_turn_status(),
        )

    raise LuaRpcError(f"不支持的单位任务类别: {cat}", code="INVALID_PARAMS")


def _coerce_mock_preview_targets(
    targets: Sequence[PathPreviewTargetSpecDTO | Mapping[str, Any]],
) -> list[PathPreviewTargetSpecDTO]:
    """校验并规范化离线沙盘 `preview_unit_path` 的 1~16 个目标格规格。

    为什么要这样做：
        防止沙盘被直接调用（绕过运行时层）时出现空目标、超限目标或布尔坐标错配，
        确保 MOCK 与 LIVE 在参数契约边界上保持完全一致。
    """
    if isinstance(targets, (str, bytes, Mapping)) or not isinstance(targets, Sequence):
        raise LuaRpcError(
            "参数 targets 必须为包含 1~16 个目标对象的数组",
            code="INVALID_PARAMS",
            details={"param": "targets"},
        )
    if len(targets) < 1 or len(targets) > 16:
        raise LuaRpcError(
            f"参数 targets 长度必须位于 [1, 16]，收到 {len(targets)}",
            code="INVALID_PARAMS",
            details={"param": "targets", "count": len(targets)},
        )

    specs: list[PathPreviewTargetSpecDTO] = []
    for idx, item in enumerate(targets):
        if isinstance(item, PathPreviewTargetSpecDTO):
            specs.append(item)
            continue
        if not isinstance(item, Mapping):
            raise LuaRpcError(
                f"targets[{idx}] 必须为对象映射，收到 {type(item).__name__}",
                code="INVALID_PARAMS",
                details={"param": f"targets[{idx}]"},
            )
        tx = item.get("target_x")
        ty = item.get("target_y")
        label = item.get("label")
        if isinstance(tx, bool) or not isinstance(tx, int):
            raise LuaRpcError(
                f"targets[{idx}].target_x 必须为整数，收到 {tx!r}",
                code="INVALID_PARAMS",
                details={"param": f"targets[{idx}].target_x", "value": repr(tx)},
            )
        if isinstance(ty, bool) or not isinstance(ty, int):
            raise LuaRpcError(
                f"targets[{idx}].target_y 必须为整数，收到 {ty!r}",
                code="INVALID_PARAMS",
                details={"param": f"targets[{idx}].target_y", "value": repr(ty)},
            )
        if label is not None and not isinstance(label, str):
            raise LuaRpcError(
                f"targets[{idx}].label 必须为字符串或 None，收到 {type(label).__name__}",
                code="INVALID_PARAMS",
                details={"param": f"targets[{idx}].label", "value": repr(label)},
            )
        specs.append(PathPreviewTargetSpecDTO(target_x=tx, target_y=ty, label=label))
    return specs


def _build_mock_unit_movement_profile(sandbox: Any, unit: UnitSummaryDTO) -> UnitMovementProfile:
    """为离线沙盘单位构建权威移动能力画像（支持快照扩展覆写与默认科技/晋升推导）。

    为什么要这样做：
        既允许测试用例通过 `v2_extensions["unit_movement_profiles"]` 精确注入登船/进洋/
        平地消耗等复杂能力，也能对标准快照单位自动结合已研发科技与已有晋升构造合理画像。
    """
    ext_profiles = sandbox._v2_extensions.get("unit_movement_profiles")
    if isinstance(ext_profiles, Mapping):
        raw_override = ext_profiles.get(unit.unit_id)
        if raw_override is None:
            raw_override = ext_profiles.get(str(unit.unit_id))
        if isinstance(raw_override, Mapping):
            merged_raw = dict(raw_override)
            merged_raw.setdefault("unit_type", unit.unit_type)
            merged_raw.setdefault("domain", unit.domain)
            merged_raw.setdefault("is_combat_unit", unit.combat_str > 0 or unit.ranged_str > 0)
            denom = max(1, int(merged_raw.get("move_denominator", 60)))
            merged_raw.setdefault("raw_moves_left", max(0, int(round(unit.moves_left * denom))))
            merged_raw.setdefault("raw_max_moves", max(0, int(round(unit.max_moves * denom))))
            return UnitMovementProfile.from_raw_profile(merged_raw)

    promo_dto = getattr(sandbox, "_unit_promotions", {}).get(unit.unit_id)
    active_promos: list[str] = []
    if promo_dto is not None and hasattr(promo_dto, "current_promotions"):
        active_promos = [str(p) for p in promo_dto.current_promotions if isinstance(p, str)]

    researched_techs = set(getattr(sandbox._research_options, "researched_techs", ()))
    is_land = unit.domain == "LAND"
    can_embark = is_land and (
        "TECH_OPTICS" in researched_techs or "PROMOTION_EMBARKATION" in active_promos
    )
    can_enter_ocean = (
        "TECH_ASTRONOMY" in researched_techs
        or "PROMOTION_ALLWATER_EMBARKATION" in active_promos
        or "PROMOTION_OCEAN_IMPASSABLE" not in active_promos
        and unit.domain == "SEA"
        and "TECH_ASTRONOMY" in researched_techs
    )
    ignore_terrain = (
        unit.unit_type == "UNIT_SCOUT"
        or "PROMOTION_IGNORE_TERRAIN_COST" in active_promos
    )

    return UnitMovementProfile.from_unit_summary(
        unit,
        can_embark=can_embark,
        can_enter_ocean=can_enter_ocean,
        ignore_terrain_cost=ignore_terrain,
        active_promotions=active_promos,
    )


def mock_preview_unit_path(
    sandbox: Any,
    *,
    unit_id: int,
    targets: Sequence[PathPreviewTargetSpecDTO | Mapping[str, Any]],
    ignore_friendly_blocking: bool = True,
) -> PreviewUnitPathResultDTO:
    """在离线沙盘中预览单单位理想路线与到达回合数（M4-P1 双模同构实现）。

    为什么要这样做：
        严格复用 `mock_get_explored_map` 提供的玩家已知地块（严守战争迷雾红线），
        并直接调用共享规划器 `plan_unit_paths`；按《M4-P1工作计划》契约，MOCK 复用
        Python 规划器算出的字段来源仍标注为 `PYTHON_ESTIMATE`。
    """
    target_specs = _coerce_mock_preview_targets(targets)
    unit = sandbox._get_alive_unit_or_raise(unit_id)

    meta = mock_get_game_metadata(sandbox)
    total_revealed = max(1, len(sandbox._revealed_coords))
    explored_map = mock_get_explored_map(
        sandbox,
        page=1,
        page_size=total_revealed,
        only_visible=False,
        for_path_preview=True,
    )
    explored_tiles: dict[tuple[int, int], ExploredTileDTO] = {
        (tile.x, tile.y): tile for tile in explored_map.tiles
    }

    researched_techs = set(getattr(sandbox._research_options, "researched_techs", ()))
    road_cost = (
        ROAD_MACHINERY_RAW_COST
        if "TECH_MACHINERY" in researched_techs
        else ROAD_BASE_RAW_COST
    )
    has_river_bridge = "TECH_ENGINEERING" in researched_techs

    map_meta = MapGridMeta(
        map_width=meta.map_width,
        map_height=meta.map_height,
        is_wrap_x=meta.is_wrap_x,
        is_wrap_y=meta.is_wrap_y,
        active_player_id=int(getattr(sandbox, "_active_player_id", 0)),
        road_raw_cost=road_cost,
        has_river_bridge=has_river_bridge,
    )
    profile = _build_mock_unit_movement_profile(sandbox, unit)
    planner_input = PathPlannerInput(
        unit_id=unit.unit_id,
        origin_x=unit.x,
        origin_y=unit.y,
        profile=profile,
        map_meta=map_meta,
        explored_tiles=explored_tiles,
        ignore_friendly_blocking=bool(ignore_friendly_blocking),
    )

    results = plan_unit_paths(
        planner_input,
        target_specs,
        estimate_source="PYTHON_ESTIMATE",
    )
    return PreviewUnitPathResultDTO(
        unit_id=unit.unit_id,
        origin_x=unit.x,
        origin_y=unit.y,
        moves_left=unit.moves_left,
        max_moves=unit.max_moves,
        ignore_friendly_blocking=bool(ignore_friendly_blocking),
        results=results,
    )


__all__ = [
    "mock_execute_unit_mission",
    "mock_get_explored_map",
    "mock_get_game_metadata",
    "mock_get_notifications",
    "mock_get_tech_tree",
    "mock_preview_unit_path",
]

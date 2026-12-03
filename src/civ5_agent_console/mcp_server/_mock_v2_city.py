"""离线 MOCK 沙盘域扩展：完整城市治理、攻城占领弹窗与市民/专家微操（`M2V2-WPB`）。

模块职责：
    作为 `OfflineCiv5Sandbox` 的私有业务域协作模块，承接 `M2V2-WPB` 新增 7 项接口的
    同步内存沙盘模拟，确保 `MOCK` 与 `LIVE` 返回 100% 同构 DTO 且具备核心状态联动：
    1. `mock_get_city_production_options`：全量可生产建筑（含奇观标记）、单位、项目、进程与完整队列；
    2. `mock_get_city_citizens`：3 环已揭盲己方地块工作/锁定态、专家槽位与伟人点数进度（严守 `M2-R02`）；
    3. `mock_get_pending_city_capture`：挂起攻城占领弹窗上下文与四选一不快乐度预测；
    4. `mock_resolve_city_capture`：吞并 / 傀儡 / 焚城 / 解放状态演进与清空挂起态；
    5. `mock_manage_city_status`：傀儡转吞并 / 开始焚城 / 停止焚城状态演进；
    6. `mock_manage_city_citizens`：8 类市民与专家微操轻量状态机；
    7. `mock_manage_city_queue_and_buildings`：队列弹出/相邻交换与卖建筑返金（同回合限售校验）。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R06）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas` 及同包 `.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio`、`pydantic`、
      `runtime`、`server`、`cli` 或 `_oracle_cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

import copy
from typing import Any

from civ5_agent_console.schemas import (
    CityCaptureDecisionLiteral,
    CityCitizenOperationLiteral,
    CityCitizensDTO,
    CityProductionOptionsDTO,
    CityQueueBuildingOperationLiteral,
    CitySpecialistBuildingDTO,
    CityStatusActionLiteral,
    CitySummaryDTO,
    CityWorkedPlotDTO,
    CityWorkedPlotYieldsDTO,
    GreatPersonProgressDTO,
    ManageCityCitizensResultDTO,
    ManageCityQueueBuildingResultDTO,
    ManageCityStatusResultDTO,
    PendingCityCaptureDTO,
    ProducibleBuildingDTO,
    ProducibleProcessDTO,
    ProducibleProjectDTO,
    ProducibleUnitDTO,
    ProductionQueueItemDTO,
    ResolveCityCaptureResultDTO,
)

from .errors import LuaRpcError

# 聚焦简写别名 -> 原生 CityAIFocusTypes 规范枚举名（对齐 CAB_Executor_City.lua:947）
_CITY_FOCUS_ALIAS_MAP: dict[str, str] = {
    "DEFAULT": "CITY_AI_FOCUS_TYPE_DEFAULT",
    "FOOD": "CITY_AI_FOCUS_TYPE_FOOD",
    "PRODUCTION": "CITY_AI_FOCUS_TYPE_PRODUCTION",
    "GOLD": "CITY_AI_FOCUS_TYPE_GOLD",
    "SCIENCE": "CITY_AI_FOCUS_TYPE_SCIENCE",
    "CULTURE": "CITY_AI_FOCUS_TYPE_CULTURE",
    "FAITH": "CITY_AI_FOCUS_TYPE_FAITH",
    "GREAT_PEOPLE": "CITY_AI_FOCUS_TYPE_GREAT_PEOPLE",
    "PRODUCTION_GROWTH": "CITY_AI_FOCUS_TYPE_PRODUCTION_GROWTH",
    "GOLD_GROWTH": "CITY_AI_FOCUS_TYPE_GOLD_GROWTH",
}

_CITY_FOCUS_ID_MAP: dict[int, str] = {
    -1: "CITY_AI_FOCUS_TYPE_DEFAULT",
    0: "CITY_AI_FOCUS_TYPE_FOOD",
    1: "CITY_AI_FOCUS_TYPE_PRODUCTION",
    2: "CITY_AI_FOCUS_TYPE_GOLD",
    3: "CITY_AI_FOCUS_TYPE_SCIENCE",
    4: "CITY_AI_FOCUS_TYPE_CULTURE",
    5: "CITY_AI_FOCUS_TYPE_FAITH",
    6: "CITY_AI_FOCUS_TYPE_GREAT_PEOPLE",
    7: "CITY_AI_FOCUS_TYPE_PRODUCTION_GROWTH",
    8: "CITY_AI_FOCUS_TYPE_GOLD_GROWTH",
}

# 建筑类型 -> (专家类型, 专家ID, 伟人单位类别, 槽位数, 每槽伟人点数增速)
_BUILDING_SPECIALIST_SPECS: dict[str, tuple[str, int, str, int, int]] = {
    "BUILDING_UNIVERSITY": ("SPECIALIST_SCIENTIST", 3, "UNITCLASS_SCIENTIST", 2, 3),
    "BUILDING_PUBLIC_SCHOOL": ("SPECIALIST_SCIENTIST", 3, "UNITCLASS_SCIENTIST", 1, 3),
    "BUILDING_WORKSHOP": ("SPECIALIST_ENGINEER", 4, "UNITCLASS_ENGINEER", 1, 3),
    "BUILDING_FACTORY": ("SPECIALIST_ENGINEER", 4, "UNITCLASS_ENGINEER", 2, 3),
    "BUILDING_MARKET": ("SPECIALIST_MERCHANT", 5, "UNITCLASS_MERCHANT", 1, 3),
    "BUILDING_BANK": ("SPECIALIST_MERCHANT", 5, "UNITCLASS_MERCHANT", 1, 3),
    "BUILDING_WRITERS_GUILD": ("SPECIALIST_WRITER", 1, "UNITCLASS_WRITER", 2, 3),
    "BUILDING_ARTISTS_GUILD": ("SPECIALIST_ARTIST", 2, "UNITCLASS_ARTIST", 2, 3),
}

# 不可出售的奇观/宫殿类建筑集合
_UNSELLABLE_BUILDINGS: frozenset[str] = frozenset(
    {
        "BUILDING_PALACE",
        "BUILDING_GREAT_LIBRARY",
        "BUILDING_PYRAMID",
        "BUILDING_STONEHENGE",
        "BUILDING_NATIONAL_COLLEGE",
    }
)

# 默认可生产建筑目录（含普通建筑、世界奇观与国家奇观）
_DEFAULT_BUILDING_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "building_id": 10,
        "building_type": "BUILDING_MONUMENT",
        "name": "纪念碑",
        "production_cost": 40,
        "is_world_wonder": False,
        "is_national_wonder": False,
        "is_team_wonder": False,
    },
    {
        "building_id": 11,
        "building_type": "BUILDING_GRANARY",
        "name": "粮仓",
        "production_cost": 60,
        "is_world_wonder": False,
        "is_national_wonder": False,
        "is_team_wonder": False,
    },
    {
        "building_id": 12,
        "building_type": "BUILDING_LIBRARY",
        "name": "图书馆",
        "production_cost": 75,
        "is_world_wonder": False,
        "is_national_wonder": False,
        "is_team_wonder": False,
    },
    {
        "building_id": 13,
        "building_type": "BUILDING_MARKET",
        "name": "市场",
        "production_cost": 100,
        "is_world_wonder": False,
        "is_national_wonder": False,
        "is_team_wonder": False,
    },
    {
        "building_id": 14,
        "building_type": "BUILDING_WORKSHOP",
        "name": "工坊",
        "production_cost": 120,
        "is_world_wonder": False,
        "is_national_wonder": False,
        "is_team_wonder": False,
    },
    {
        "building_id": 15,
        "building_type": "BUILDING_UNIVERSITY",
        "name": "大学",
        "production_cost": 160,
        "is_world_wonder": False,
        "is_national_wonder": False,
        "is_team_wonder": False,
    },
    {
        "building_id": 90,
        "building_type": "BUILDING_GREAT_LIBRARY",
        "name": "大图书馆",
        "production_cost": 185,
        "is_world_wonder": True,
        "is_national_wonder": False,
        "is_team_wonder": False,
    },
    {
        "building_id": 91,
        "building_type": "BUILDING_NATIONAL_COLLEGE",
        "name": "国立学院",
        "production_cost": 125,
        "is_world_wonder": False,
        "is_national_wonder": True,
        "is_team_wonder": False,
    },
)

_DEFAULT_UNIT_CATALOG: tuple[dict[str, Any], ...] = (
    {"unit_type_id": 1, "unit_type": "UNIT_WORKER", "name": "工人", "production_cost": 70},
    {"unit_type_id": 2, "unit_type": "UNIT_SETTLER", "name": "开拓者", "production_cost": 106},
    {"unit_type_id": 10, "unit_type": "UNIT_ARCHER", "name": "弓箭手", "production_cost": 40},
    {"unit_type_id": 11, "unit_type": "UNIT_COMPOSITE_BOWMAN", "name": "复合弓手", "production_cost": 75},
    {"unit_type_id": 12, "unit_type": "UNIT_SPEARMAN", "name": "矛兵", "production_cost": 56},
)

_DEFAULT_PROJECT_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "project_id": 1,
        "project_type": "PROJECT_APOLLO_PROGRAM",
        "name": "阿波罗计划",
        "production_cost": 750,
        "can_build_now": False,
        "disabled_reason": "Requires Rocketry technology",
    },
)

_DEFAULT_PROCESS_CATALOG: tuple[dict[str, Any], ...] = (
    {"process_id": 1, "process_type": "PROCESS_WEALTH", "name": "财富转化"},
    {"process_id": 2, "process_type": "PROCESS_RESEARCH", "name": "科研转化"},
)


def _hex_distance(x1: int, y1: int, x2: int, y2: int) -> int:
    """计算 odd-r 偏移坐标下两格六边形步数距离。"""
    cx1 = x1 - (y1 - (y1 & 1)) // 2
    cz1 = y1
    cy1 = -cx1 - cz1
    cx2 = x2 - (y2 - (y2 & 1)) // 2
    cz2 = y2
    cy2 = -cx2 - cz2
    return max(abs(cx1 - cx2), abs(cy1 - cy2), abs(cz1 - cz2))


def _ensure_city_gov_store(sandbox: Any) -> dict[str, Any]:
    """确保 `sandbox._v2_extensions["city_gov"]` 字典结构存在并返回其引用。

    为什么要这样做：
        将所有 WP-B 城市治理演进态收口在 `_v2_extensions["city_gov"]`，使
        `export_snapshot` 与 `SnapshotStore` 无需额外字段即可无损持久化与恢复。
    """
    ext = sandbox._v2_extensions
    store = ext.get("city_gov")
    if not isinstance(store, dict):
        store = {}
        ext["city_gov"] = store
    store.setdefault("cities", {})
    store.setdefault("pending_capture", None)
    return store


def _get_city_and_detail(sandbox: Any, city_id: int) -> tuple[CitySummaryDTO, Any]:
    """校验 `city_id` 为己方有效城市，返回 `(CitySummaryDTO, CityDetailDTO)`。"""
    city = sandbox._our_cities.get(city_id)
    if city is None:
        raise LuaRpcError(
            f"City not found or not owned by active player: {city_id}",
            code="LUA_RPC_ERROR",
            details={"city_id": city_id},
        )
    detail = sandbox.get_city_detail(city_id, include_purchasable=False)
    return city, detail


def _ensure_city_state(sandbox: Any, city_id: int) -> dict[str, Any]:
    """懒初始化单座城市的 V2 治理演进态字典（队列、聚焦、锁地、专家、限售记录）。"""
    store = _ensure_city_gov_store(sandbox)
    cities_map = store["cities"]
    key = str(city_id)
    state = cities_map.get(key)
    city = sandbox._our_cities[city_id]
    if not isinstance(state, dict):
        initial_queue: list[dict[str, Any]] = []
        if city.current_production and city.current_production != "NONE":
            is_unit = city.current_production.startswith("UNIT_")
            is_project = city.current_production.startswith("PROJECT_")
            is_process = city.current_production.startswith("PROCESS_")
            cat = "UNIT" if is_unit else ("PROJECT" if is_project else ("PROCESS" if is_process else "BUILDING"))
            initial_queue.append(
                {
                    "order_category": cat,
                    "item_id": 100,
                    "item_type": city.current_production,
                    "name": city.current_production,
                    "production_stored": 20,
                    "production_needed": 75,
                    "turns_left": max(1, city.turns_left),
                }
            )
        state = {
            "focus_type": "CITY_AI_FOCUS_TYPE_DEFAULT",
            "avoid_growth": False,
            "no_auto_assign_specialists": False,
            "slacker_count": 0,
            "forced_plots": [],
            "specialist_assigned": {},
            "queue": initial_queue,
            "sold_building_turn": -1,
            "demanded_resource": "RESOURCE_SILK",
            "we_love_the_king_turns_left": 0,
        }
        cities_map[key] = state
    return state


def _check_city_domestic_writable(detail: Any) -> None:
    """校验城市不处于傀儡、占领抵抗或焚城受限状态（对齐 `checkCityDomesticWritable`）。"""
    if detail.city.is_puppet:
        raise LuaRpcError("Puppet city does not allow this domestic action", code="LUA_RPC_ERROR")
    if detail.city.is_in_resistance:
        raise LuaRpcError("City in resistance does not allow this domestic action", code="LUA_RPC_ERROR")
    if detail.city.is_razing:
        raise LuaRpcError("Razing city does not allow this domestic action", code="LUA_RPC_ERROR")


def _sync_city_head_production(sandbox: Any, city_id: int, queue: list[dict[str, Any]]) -> None:
    """将 V2 生产队列的队首变更同步回 `sandbox._our_cities` 与 `sandbox._city_details`。"""
    city = sandbox._our_cities.get(city_id)
    if city is None:
        return
    if queue:
        head = queue[0]
        cur_item = str(head.get("item_type") or head.get("name") or "NONE")
        turns_left = int(head.get("turns_left", 1))
    else:
        cur_item = "NONE"
        turns_left = 0
    sandbox._our_cities[city_id] = city.model_copy(
        update={"current_production": cur_item, "turns_left": max(0, turns_left)}
    )
    if city_id in sandbox._city_details:
        detail = sandbox._city_details[city_id]
        sandbox._city_details[city_id] = detail.model_copy(
            update={
                "production_state": detail.production_state.model_copy(
                    update={
                        "current_item": cur_item,
                        "order_queue_length": len(queue),
                        "turns_left": max(0, turns_left),
                    }
                )
            }
        )


def _resolve_focus_name(focus_type: str | int) -> str:
    """将简写、完整枚举名或整数聚焦枚举解析为规范 `CITY_AI_FOCUS_TYPE_*` 字符串。"""
    if isinstance(focus_type, bool):
        raise LuaRpcError(f"Unknown city focus_type: {focus_type!r}", code="LUA_RPC_ERROR")
    if isinstance(focus_type, int):
        resolved = _CITY_FOCUS_ID_MAP.get(focus_type)
        if resolved is None:
            raise LuaRpcError(f"Unknown city focus_type: {focus_type}", code="LUA_RPC_ERROR")
        return resolved
    if isinstance(focus_type, str) and focus_type.strip():
        upper = focus_type.strip().upper()
        if upper in _CITY_FOCUS_ALIAS_MAP:
            return _CITY_FOCUS_ALIAS_MAP[upper]
        if upper in _CITY_FOCUS_ALIAS_MAP.values():
            return upper
    raise LuaRpcError(f"Unknown city focus_type: {focus_type!r}", code="LUA_RPC_ERROR")


def _build_city_3ring_plots(sandbox: Any, city: CitySummaryDTO, state: dict[str, Any]) -> list[CityWorkedPlotDTO]:
    """采集城市 3 环内己方已揭盲地块工作与锁定态（严守 `M2-R02` 迷雾零泄露）。"""
    forced_set: set[tuple[int, int]] = {
        (int(pair[0]), int(pair[1])) for pair in state.get("forced_plots", []) if len(pair) == 2
    }
    candidates: list[tuple[int, tuple[int, int], dict[str, Any]]] = []
    # 市中心恒排在 plot_index == 0
    center_coord = (city.x, city.y)
    center_meta = sandbox._map_tiles.get(center_coord, {"terrain": "TERRAIN_GRASS"})
    candidates.append((0, center_coord, center_meta))

    other_coords: list[tuple[int, tuple[int, int], dict[str, Any]]] = []
    for coord in sorted(sandbox._revealed_coords):
        if coord == center_coord:
            continue
        dist = _hex_distance(city.x, city.y, coord[0], coord[1])
        if dist > 3:
            continue
        tile_meta = sandbox._map_tiles.get(coord, {})
        owner_id = tile_meta.get("owner_id", sandbox._active_player_id)
        if owner_id != sandbox._active_player_id:
            continue
        other_coords.append((dist, coord, tile_meta))

    other_coords.sort(key=lambda item: (item[0], item[1][0], item[1][1]))
    candidates.extend(other_coords)

    # 计算剩余可自动分配的市民数（总人口 - 已锁地数 - 已派专家数 - 空闲市民数）
    total_specialists = sum(int(v) for v in state.get("specialist_assigned", {}).values())
    slacker_count = int(state.get("slacker_count", 0))
    available_workers = max(0, city.pop - len(forced_set) - total_specialists - slacker_count)
    auto_assigned = 0

    worked_plots: list[CityWorkedPlotDTO] = []
    for idx, (_, (px, py), meta) in enumerate(candidates):
        is_center = idx == 0
        is_forced = (not is_center) and ((px, py) in forced_set)
        if is_center or is_forced:
            is_worked = True
        elif auto_assigned < available_workers:
            is_worked = True
            auto_assigned += 1
        else:
            is_worked = False

        terrain = str(meta.get("terrain", "TERRAIN_GRASS"))
        is_hills = bool(meta.get("is_hills", False))
        base_food = 2 if terrain == "TERRAIN_GRASS" else (1 if terrain == "TERRAIN_PLAINS" else 0)
        base_prod = 2 if is_hills else (1 if terrain == "TERRAIN_PLAINS" else 0)
        if is_center:
            base_food = max(2, base_food)
            base_prod = max(1, base_prod)

        worked_plots.append(
            CityWorkedPlotDTO(
                plot_index=idx,
                x=px,
                y=py,
                is_city_center=is_center,
                is_worked=is_worked,
                is_forced=is_forced,
                can_work=True,
                worked_by_other_city_id=None,
                terrain=terrain,
                feature=meta.get("feature"),
                is_hills=is_hills,
                improvement_type=meta.get("improvement"),
                is_pillaged=bool(meta.get("is_pillaged", False)),
                resource_type=meta.get("resource_type"),
                yields=CityWorkedPlotYieldsDTO(
                    food=base_food,
                    production=base_prod,
                    gold=1 if meta.get("resource_type") else 0,
                    science=0,
                    culture=0,
                    faith=0,
                ),
            )
        )
    return worked_plots


# ---------------------------------------------------------------------------
# 1 ~ 3. 只读查询接口（AI 回合白名单放行）
# ---------------------------------------------------------------------------


def mock_get_city_production_options(
    sandbox: Any,
    *,
    city_id: int,
    include_unavailable: bool = True,
) -> CityProductionOptionsDTO:
    """在 MOCK 沙盘中查询单座己方城市全量可生产清单与完整生产队列。"""
    city, detail = _get_city_and_detail(sandbox, city_id)
    state = _ensure_city_state(sandbox, city_id)
    prod_rate = max(1, detail.yields.production)
    built_types = {b.building_type for b in detail.built_buildings}
    restricted = detail.city.is_puppet or detail.city.is_in_resistance or detail.city.is_razing

    queue_items: list[ProductionQueueItemDTO] = []
    for idx, entry in enumerate(state["queue"]):
        stored = int(entry.get("production_stored", 0))
        needed = int(entry.get("production_needed", 0))
        pct = round(min(100.0, (stored / needed) * 100.0), 2) if needed > 0 else 0.0
        queue_items.append(
            ProductionQueueItemDTO(
                queue_index=idx,
                order_category=entry.get("order_category", "BUILDING"),
                item_id=int(entry.get("item_id", 0)),
                item_type=entry.get("item_type"),
                name=str(entry.get("name", "")),
                production_stored=stored,
                production_needed=needed,
                progress_pct=pct,
                turns_left=int(entry.get("turns_left", -1)),
            )
        )

    buildings: list[ProducibleBuildingDTO] = []
    for row in _DEFAULT_BUILDING_CATALOG:
        if row["building_type"] in built_types:
            continue
        can_now = not restricted
        reason: str | None = "City cannot produce while puppet, in resistance, or razing" if restricted else None
        if row["building_type"] == "BUILDING_NATIONAL_COLLEGE" and "BUILDING_LIBRARY" not in built_types:
            can_now = False
            reason = "Requires Library in all cities"
        if not can_now and not include_unavailable:
            continue
        turns = max(1, (row["production_cost"] + prod_rate - 1) // prod_rate) if can_now else -1
        buildings.append(
            ProducibleBuildingDTO(
                building_id=row["building_id"],
                building_type=row["building_type"],
                name=row["name"],
                production_cost=row["production_cost"],
                production_stored=0,
                turns_left=turns,
                can_build_now=can_now,
                disabled_reason=reason,
                is_world_wonder=row["is_world_wonder"],
                is_national_wonder=row["is_national_wonder"],
                is_team_wonder=row["is_team_wonder"],
            )
        )

    units: list[ProducibleUnitDTO] = []
    for row in _DEFAULT_UNIT_CATALOG:
        can_now = not restricted
        reason = "City cannot train units while restricted" if restricted else None
        if not can_now and not include_unavailable:
            continue
        turns = max(1, (row["production_cost"] + prod_rate - 1) // prod_rate) if can_now else -1
        units.append(
            ProducibleUnitDTO(
                unit_type_id=row["unit_type_id"],
                unit_type=row["unit_type"],
                name=row["name"],
                production_cost=row["production_cost"],
                production_stored=0,
                turns_left=turns,
                can_build_now=can_now,
                disabled_reason=reason,
            )
        )

    projects: list[ProducibleProjectDTO] = []
    for row in _DEFAULT_PROJECT_CATALOG:
        can_now = bool(row["can_build_now"]) and (not restricted)
        reason = row.get("disabled_reason") if not can_now else None
        if not can_now and not include_unavailable:
            continue
        projects.append(
            ProducibleProjectDTO(
                project_id=row["project_id"],
                project_type=row["project_type"],
                name=row["name"],
                production_cost=row["production_cost"],
                production_stored=0,
                turns_left=-1,
                can_build_now=can_now,
                disabled_reason=reason,
            )
        )

    processes: list[ProducibleProcessDTO] = []
    if not restricted:
        for row in _DEFAULT_PROCESS_CATALOG:
            processes.append(
                ProducibleProcessDTO(
                    process_id=row["process_id"],
                    process_type=row["process_type"],
                    name=row["name"],
                    can_build_now=True,
                )
            )

    return CityProductionOptionsDTO(
        city_id=city.city_id,
        city_name=city.name,
        is_puppet=detail.city.is_puppet,
        is_in_resistance=detail.city.is_in_resistance,
        is_razing=detail.city.is_razing,
        production_rate=prod_rate,
        production_queue=queue_items,
        producible_buildings=buildings,
        producible_units=units,
        producible_projects=projects,
        producible_processes=processes,
    )


def mock_get_city_citizens(sandbox: Any, *, city_id: int) -> CityCitizensDTO:
    """在 MOCK 沙盘中查询单座己方城市 3 环地块、专家槽位与伟人点数进度。"""
    city, detail = _get_city_and_detail(sandbox, city_id)
    state = _ensure_city_state(sandbox, city_id)

    worked_plots = _build_city_3ring_plots(sandbox, city, state)
    assigned_map: dict[str, int] = state["specialist_assigned"]

    specialist_buildings: list[CitySpecialistBuildingDTO] = []
    gp_progress_map: dict[str, GreatPersonProgressDTO] = {}

    for bld in detail.built_buildings:
        spec = _BUILDING_SPECIALIST_SPECS.get(bld.building_type)
        if spec is None:
            continue
        spec_type, spec_id, unit_class, slots_total, rate_each = spec
        assigned = min(slots_total, max(0, int(assigned_map.get(bld.building_type, 0))))
        specialist_buildings.append(
            CitySpecialistBuildingDTO(
                building_id=bld.building_id,
                building_type=bld.building_type,
                name=bld.name,
                specialist_type=spec_type,
                specialist_id=spec_id,
                slots_total=slots_total,
                slots_assigned=assigned,
                can_add_specialist=assigned < slots_total and city.pop > 1,
            )
        )
        if assigned > 0:
            prev = gp_progress_map.get(spec_type)
            if prev is None:
                gp_progress_map[spec_type] = GreatPersonProgressDTO(
                    specialist_id=spec_id,
                    specialist_type=spec_type,
                    unit_class=unit_class,
                    progress=assigned * 10,
                    threshold=100,
                    assigned_specialists=assigned,
                    base_rate_per_turn=assigned * rate_each,
                )
            else:
                gp_progress_map[spec_type] = prev.model_copy(
                    update={
                        "assigned_specialists": prev.assigned_specialists + assigned,
                        "base_rate_per_turn": prev.base_rate_per_turn + assigned * rate_each,
                    }
                )

    return CityCitizensDTO(
        city_id=city.city_id,
        city_name=city.name,
        population=city.pop,
        focus_type=str(state.get("focus_type", "CITY_AI_FOCUS_TYPE_DEFAULT")),
        avoid_growth=bool(state.get("avoid_growth", False)),
        no_auto_assign_specialists=bool(state.get("no_auto_assign_specialists", False)),
        slacker_count=int(state.get("slacker_count", 0)),
        is_connected_to_capital=not detail.city.is_capital,
        we_love_the_king_turns_left=int(state.get("we_love_the_king_turns_left", 0)),
        demanded_resource=state.get("demanded_resource"),
        worked_plots=worked_plots,
        specialist_buildings=specialist_buildings,
        great_person_progress=list(gp_progress_map.values()),
    )


def mock_get_pending_city_capture(sandbox: Any) -> PendingCityCaptureDTO:
    """在 MOCK 沙盘中查询当前挂起的攻城占领弹窗元数据与处置预测。"""
    store = _ensure_city_gov_store(sandbox)
    meta = store.get("pending_capture")
    if not isinstance(meta, dict) or not isinstance(meta.get("city_id"), int):
        return PendingCityCaptureDTO(has_pending_capture=False)

    city_id = int(meta["city_id"])
    city = sandbox._our_cities.get(city_id)
    if city is None:
        store["pending_capture"] = None
        return PendingCityCaptureDTO(has_pending_capture=False, stale=True)

    is_capital = bool(meta.get("is_original_capital", False))
    liberated_player_id = int(meta.get("liberated_player_id", -1))
    can_annex = bool(meta.get("can_annex", True))
    can_puppet = True
    can_raze = bool(meta.get("can_raze", not is_capital))
    can_liberate = liberated_player_id >= 0 and liberated_player_id != sandbox._active_player_id

    available: list[CityCaptureDecisionLiteral] = []
    if can_liberate:
        available.append("LIBERATE")
    if can_annex:
        available.append("ANNEX")
    if can_puppet:
        available.append("PUPPET")
    if can_raze:
        available.append("RAZE")

    return PendingCityCaptureDTO(
        has_pending_capture=True,
        city_id=city.city_id,
        city_name=city.name,
        x=city.x,
        y=city.y,
        pop=city.pop,
        capture_gold=int(meta.get("capture_gold", 45)),
        capture_culture=int(meta.get("capture_culture", 0)),
        capture_great_works=int(meta.get("capture_great_works", 0)),
        is_minor_civ_buyout=bool(meta.get("is_minor_civ_buyout", False)),
        is_conquest=bool(meta.get("is_conquest", True)),
        original_owner_id=int(meta.get("original_owner_id", 1)),
        previous_owner_id=int(meta.get("previous_owner_id", 1)),
        liberated_player_id=liberated_player_id,
        can_annex=can_annex,
        can_puppet=can_puppet,
        can_raze=can_raze,
        can_liberate=can_liberate,
        unhappiness_delta_annex=int(meta.get("unhappiness_delta_annex", 5 + city.pop)),
        unhappiness_delta_puppet=int(meta.get("unhappiness_delta_puppet", 3 + city.pop)),
        available_decisions=available,
    )


# ---------------------------------------------------------------------------
# 4 ~ 7. 城市治理写执行接口
# ---------------------------------------------------------------------------


def mock_resolve_city_capture(
    sandbox: Any,
    *,
    decision: CityCaptureDecisionLiteral,
    city_id: int | None = None,
) -> ResolveCityCaptureResultDTO:
    """在 MOCK 沙盘中处置攻城占领弹窗（ANNEX / PUPPET / RAZE / LIBERATE）。"""
    store = _ensure_city_gov_store(sandbox)
    meta = store.get("pending_capture")

    target_city_id = city_id
    if target_city_id is None:
        if isinstance(meta, dict) and isinstance(meta.get("city_id"), int):
            target_city_id = int(meta["city_id"])
        else:
            raise LuaRpcError(
                "Missing or invalid integer parameter: city_id (no pending city capture)",
                code="INVALID_PARAMS",
            )

    city, detail = _get_city_and_detail(sandbox, target_city_id)
    pending = mock_get_pending_city_capture(sandbox)

    if decision == "ANNEX":
        if pending.has_pending_capture and pending.city_id == target_city_id and not pending.can_annex:
            raise LuaRpcError("Active player is not allowed to annex cities (MayNotAnnex)", code="LUA_RPC_ERROR")
        sandbox._city_details[target_city_id] = detail.model_copy(
            update={
                "city": detail.city.model_copy(
                    update={"is_puppet": False, "is_occupied": True, "is_razing": False}
                )
            }
        )
    elif decision == "PUPPET":
        sandbox._city_details[target_city_id] = detail.model_copy(
            update={
                "city": detail.city.model_copy(
                    update={"is_puppet": True, "is_occupied": False, "is_razing": False}
                )
            }
        )
    elif decision == "RAZE":
        if detail.city.is_capital or (
            pending.has_pending_capture and pending.city_id == target_city_id and not pending.can_raze
        ):
            raise LuaRpcError("City cannot be razed (capital, holy city, or city-state)", code="LUA_RPC_ERROR")
        sandbox._city_details[target_city_id] = detail.model_copy(
            update={
                "city": detail.city.model_copy(
                    update={"is_puppet": False, "is_occupied": True, "is_razing": True}
                )
            }
        )
    elif decision == "LIBERATE":
        liberated_id = (
            int(meta.get("liberated_player_id", -1))
            if isinstance(meta, dict) and meta.get("city_id") == target_city_id
            else -1
        )
        if liberated_id < 0 or liberated_id == sandbox._active_player_id:
            raise LuaRpcError("City cannot be liberated (no valid original owner to liberate)", code="LUA_RPC_ERROR")
        sandbox._our_cities.pop(target_city_id, None)
        sandbox._city_details.pop(target_city_id, None)
    else:
        raise LuaRpcError(f"Unsupported city capture decision: {decision}", code="INVALID_PARAMS")

    if isinstance(meta, dict) and meta.get("city_id") == target_city_id:
        store["pending_capture"] = None

    city_after = (
        sandbox._our_cities[target_city_id].model_copy(deep=True)
        if target_city_id in sandbox._our_cities
        else None
    )
    return ResolveCityCaptureResultDTO(
        executed=True,
        applied=True,
        error_reason=None,
        city_id=target_city_id,
        decision=decision,
        city_after=city_after,
        settle_wait_ms=10,
        timed_out=False,
    )


def mock_manage_city_status(
    sandbox: Any,
    *,
    city_id: int,
    action: CityStatusActionLiteral,
) -> ManageCityStatusResultDTO:
    """在 MOCK 沙盘中变更既有己方城市状态（ANNEX_PUPPET / START_RAZE / STOP_RAZE）。"""
    _, detail = _get_city_and_detail(sandbox, city_id)

    if action == "ANNEX_PUPPET":
        if not detail.city.is_puppet:
            raise LuaRpcError("City is not a puppet city", code="LUA_RPC_ERROR")
        new_city_basic = detail.city.model_copy(update={"is_puppet": False, "is_occupied": True})
    elif action == "START_RAZE":
        if detail.city.is_razing:
            raise LuaRpcError("City is already being razed", code="LUA_RPC_ERROR")
        if detail.city.is_capital:
            raise LuaRpcError("City cannot be razed", code="LUA_RPC_ERROR")
        new_city_basic = detail.city.model_copy(update={"is_puppet": False, "is_razing": True})
    elif action == "STOP_RAZE":
        if not detail.city.is_razing:
            raise LuaRpcError("City is not currently being razed", code="LUA_RPC_ERROR")
        new_city_basic = detail.city.model_copy(update={"is_razing": False})
    else:
        raise LuaRpcError(f"Unsupported city status action: {action}", code="INVALID_PARAMS")

    sandbox._city_details[city_id] = detail.model_copy(update={"city": new_city_basic})
    return ManageCityStatusResultDTO(
        executed=True,
        applied=True,
        error_reason=None,
        city_id=city_id,
        action=action,
        city_after=sandbox._our_cities[city_id].model_copy(deep=True),
        settle_wait_ms=10,
        timed_out=False,
    )


def mock_manage_city_citizens(
    sandbox: Any,
    *,
    city_id: int,
    operation: CityCitizenOperationLiteral,
    plot_index: int | None = None,
    x: int | None = None,
    y: int | None = None,
    building: str | int | None = None,
    focus_type: str | int | None = None,
    avoid_growth: bool | None = None,
    enabled: bool | None = None,
) -> ManageCityCitizensResultDTO:
    """在 MOCK 沙盘中执行城市 8 类市民与专家微操。"""
    city, detail = _get_city_and_detail(sandbox, city_id)
    _check_city_domestic_writable(detail)
    state = _ensure_city_state(sandbox, city_id)

    if operation == "TOGGLE_PLOT":
        plots = _build_city_3ring_plots(sandbox, city, state)
        target_plot: CityWorkedPlotDTO | None = None
        if plot_index is not None:
            if plot_index == 0:
                raise LuaRpcError(
                    "Cannot toggle city center plot (use RESET_CITIZENS to reset all tiles)",
                    code="LUA_RPC_ERROR",
                )
            for p in plots:
                if p.plot_index == plot_index:
                    target_plot = p
                    break
        elif x is not None and y is not None:
            for p in plots:
                if p.x == x and p.y == y:
                    target_plot = p
                    break
            if target_plot is not None and target_plot.is_city_center:
                raise LuaRpcError(
                    "Cannot toggle city center plot (use RESET_CITIZENS to reset all tiles)",
                    code="LUA_RPC_ERROR",
                )
        if target_plot is None:
            raise LuaRpcError("Target plot is not within city 3-ring owned revealed plots", code="LUA_RPC_ERROR")

        coord_list: list[list[int]] = [list(item) for item in state.get("forced_plots", [])]
        pair = [target_plot.x, target_plot.y]
        if pair in coord_list:
            coord_list.remove(pair)
        else:
            coord_list.append(pair)
        state["forced_plots"] = coord_list

    elif operation == "RESET_CITIZENS":
        state["forced_plots"] = []

    elif operation in ("ADD_SPECIALIST", "REMOVE_SPECIALIST"):
        matched_bld = None
        for bld in detail.built_buildings:
            if isinstance(building, int) and bld.building_id == building:
                matched_bld = bld
                break
            if isinstance(building, str) and bld.building_type == building:
                matched_bld = bld
                break
        if matched_bld is None:
            raise LuaRpcError(f"City does not have building: {building}", code="LUA_RPC_ERROR")
        spec = _BUILDING_SPECIALIST_SPECS.get(matched_bld.building_type)
        if spec is None:
            raise LuaRpcError(
                f"Building does not provide specialist slots: {matched_bld.building_type}",
                code="LUA_RPC_ERROR",
            )
        slots_total = spec[3]
        assigned_map: dict[str, int] = state["specialist_assigned"]
        current = int(assigned_map.get(matched_bld.building_type, 0))
        if operation == "ADD_SPECIALIST":
            if current >= slots_total:
                raise LuaRpcError(
                    f"Cannot add specialist to building (slots full): {matched_bld.building_type}",
                    code="LUA_RPC_ERROR",
                )
            assigned_map[matched_bld.building_type] = current + 1
        else:
            if current <= 0:
                raise LuaRpcError(
                    f"No assigned specialist to remove in building: {matched_bld.building_type}",
                    code="LUA_RPC_ERROR",
                )
            assigned_map[matched_bld.building_type] = current - 1
        state["no_auto_assign_specialists"] = True

    elif operation == "SET_MANUAL_SPECIALISTS":
        if not isinstance(enabled, bool):
            raise LuaRpcError("Missing or invalid boolean parameter: enabled", code="INVALID_PARAMS")
        state["no_auto_assign_specialists"] = enabled

    elif operation == "SET_FOCUS":
        if focus_type is None:
            raise LuaRpcError("Missing parameter: focus_type", code="INVALID_PARAMS")
        state["focus_type"] = _resolve_focus_name(focus_type)

    elif operation == "SET_AVOID_GROWTH":
        if not isinstance(avoid_growth, bool):
            raise LuaRpcError("Missing or invalid boolean parameter: avoid_growth", code="INVALID_PARAMS")
        state["avoid_growth"] = avoid_growth

    elif operation == "REMOVE_SLACKER":
        slacker_before = int(state.get("slacker_count", 0))
        if slacker_before <= 0:
            raise LuaRpcError("City has no idle slacker citizen to remove", code="LUA_RPC_ERROR")
        state["slacker_count"] = slacker_before - 1

    else:
        raise LuaRpcError(f"Unsupported citizen operation: {operation}", code="INVALID_PARAMS")

    return ManageCityCitizensResultDTO(
        executed=True,
        applied=True,
        error_reason=None,
        city_id=city_id,
        operation=operation,
        avoid_growth=bool(state.get("avoid_growth", False)),
        no_auto_assign_specialists=bool(state.get("no_auto_assign_specialists", False)),
        city_after=sandbox._our_cities[city_id].model_copy(deep=True),
        settle_wait_ms=10,
        timed_out=False,
    )


def mock_manage_city_queue_and_buildings(
    sandbox: Any,
    *,
    city_id: int,
    operation: CityQueueBuildingOperationLiteral,
    queue_index: int | None = None,
    building: str | int | None = None,
) -> ManageCityQueueBuildingResultDTO:
    """在 MOCK 沙盘中执行城市生产队列编辑（POP/SWAP）或出售己方建筑（SELL_BUILDING）。"""
    _, detail = _get_city_and_detail(sandbox, city_id)
    _check_city_domestic_writable(detail)
    state = _ensure_city_state(sandbox, city_id)
    queue: list[dict[str, Any]] = state["queue"]

    if operation == "POP_QUEUE_ITEM":
        if queue_index is None or queue_index < 0 or queue_index >= len(queue):
            raise LuaRpcError(
                f"Invalid queue_index {queue_index} for queue length {len(queue)}",
                code="LUA_RPC_ERROR",
            )
        queue.pop(queue_index)
        _sync_city_head_production(sandbox, city_id, queue)
        return ManageCityQueueBuildingResultDTO(
            executed=True,
            applied=True,
            error_reason=None,
            city_id=city_id,
            operation=operation,
            queue_length_after=len(queue),
            city_after=sandbox._our_cities[city_id].model_copy(deep=True),
            settle_wait_ms=10,
            timed_out=False,
        )

    if operation == "SWAP_QUEUE_ITEM":
        if queue_index is None or queue_index < 0 or queue_index >= len(queue) - 1:
            raise LuaRpcError(
                f"Invalid swap queue_index {queue_index} for queue length {len(queue)}",
                code="LUA_RPC_ERROR",
            )
        queue[queue_index], queue[queue_index + 1] = queue[queue_index + 1], queue[queue_index]
        _sync_city_head_production(sandbox, city_id, queue)
        return ManageCityQueueBuildingResultDTO(
            executed=True,
            applied=True,
            error_reason=None,
            city_id=city_id,
            operation=operation,
            queue_length_after=len(queue),
            city_after=sandbox._our_cities[city_id].model_copy(deep=True),
            settle_wait_ms=10,
            timed_out=False,
        )

    if operation == "SELL_BUILDING":
        if int(state.get("sold_building_turn", -1)) == sandbox._turn_number:
            raise LuaRpcError(
                f"Building is not sellable (already sold a building this turn): {building}",
                code="LUA_RPC_ERROR",
            )
        matched_idx: int | None = None
        matched_bld = None
        for idx, bld in enumerate(detail.built_buildings):
            if (isinstance(building, int) and bld.building_id == building) or (
                isinstance(building, str) and bld.building_type == building
            ):
                matched_idx = idx
                matched_bld = bld
                break
        if matched_bld is None or matched_idx is None:
            raise LuaRpcError(f"City does not have building to sell: {building}", code="LUA_RPC_ERROR")
        if matched_bld.building_type in _UNSELLABLE_BUILDINGS:
            raise LuaRpcError(
                f"Building is not sellable (wonder or palace): {matched_bld.building_type}",
                code="LUA_RPC_ERROR",
            )

        new_buildings = copy.deepcopy(list(detail.built_buildings))
        new_buildings.pop(matched_idx)
        sandbox._city_details[city_id] = detail.model_copy(update={"built_buildings": new_buildings})
        state["specialist_assigned"].pop(matched_bld.building_type, None)
        state["sold_building_turn"] = sandbox._turn_number

        gold_before = sandbox._economy.gold
        refund = 15
        gold_after = gold_before + refund
        sandbox._economy = sandbox._economy.model_copy(update={"gold": gold_after})

        return ManageCityQueueBuildingResultDTO(
            executed=True,
            applied=True,
            error_reason=None,
            city_id=city_id,
            operation=operation,
            queue_length_after=len(queue),
            city_after=sandbox._our_cities[city_id].model_copy(deep=True),
            building_type=matched_bld.building_type,
            gold_before=gold_before,
            gold_after=gold_after,
            gold_refunded=refund,
            expected_refund=refund,
            settle_wait_ms=10,
            timed_out=False,
        )

    raise LuaRpcError(f"Unsupported queue/building operation: {operation}", code="INVALID_PARAMS")


__all__: list[str] = [
    "mock_get_city_citizens",
    "mock_get_city_production_options",
    "mock_get_pending_city_capture",
    "mock_manage_city_citizens",
    "mock_manage_city_queue_and_buildings",
    "mock_manage_city_status",
    "mock_resolve_city_capture",
]

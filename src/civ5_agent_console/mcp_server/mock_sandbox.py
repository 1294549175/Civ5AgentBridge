"""Civ5 MCP Server 全工具离线 MOCK 沙盘（`civ5_agent_console.mcp_server.mock_sandbox`）。

模块职责：
    提供脱离《文明5》游戏进程的同步内存离线沙盘 `OfflineCiv5Sandbox` 及标准 odd-r
    六边形网格工具函数（`hex_distance`、`hex_neighbors`），完整覆盖 WP2 + WP3 全量能力：
    1. 战争迷雾隔离引擎：严格区分实时可见（`VISIBLE`）、已探索迷雾（`REVEALED_FOG`）
       与未探索黑雾，绝不向任何查询接口或错误提示泄露未揭盲敌军或地形；
    2. 全部 9 项同步只读查询与诊断接口（D-02：缺失/阵亡实体抛出 LIVE 对齐 `LuaRpcError`）；
    3. 单位战术上下文（全 8 类 `ActionTypeLiteral` 候选动作）与确定性军事/城防写动作
       （`execute_unit_step`、`execute_city_attack`，含攻城占领、中立宣战守卫与增量视野反馈）；
    4. 全部 6 项内政与硬阻塞写动作（`purchase_city_item`、`purchase_city_plot`、
       `set_city_production`、`set_research_tech`、`adopt_policy`、`promote_unit`）；
    5. 动态回合阻塞重算、守卫式 `end_turn`、跨回合确定性 AI 敌军演进（`_advance_to_next_turn`）、
       `wait_for_next_turn` 时序同步及 `export_snapshot` 无损断点导出（D-03）。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04 / M2-R06 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas` 及同包 `.errors`、`.snapshot_store`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio`、`pydantic`（直接导入）
      或 `sqlite_ipc`、`normalizer`、`safety_guard`、`runtime`、`server`、`cli`；
    - 严禁包含任何 `print()` 调用、访问 `sys.stdout` 或向磁盘写入副作用文件；
    - 所有对外返回对象均返回深拷贝或新建 Pydantic v2 DTO 实例，防止外部修改污染沙盘内部状态。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import copy
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from civ5_agent_console.schemas import (
    ActionExecutionResultDTO,
    ActionTypeLiteral,
    AdoptPolicyResultDTO,
    BuiltBuildingDTO,
    CandidateActionDTO,
    ChooseArchaeologyResultDTO,
    ChooseGreatPersonResultDTO,
    ChooseIdeologyResultDTO,
    CityAttackResultDTO,
    CityBasicInfoDTO,
    CityCaptureDecisionLiteral,
    CityCitizenOperationLiteral,
    CityCitizensDTO,
    CityDetailDTO,
    CityDetailYieldsDTO,
    CityProductionOptionsDTO,
    CityQueueBuildingOperationLiteral,
    CityRangedTargetDTO,
    CityStateActionResultDTO,
    CityStatesOverviewDTO,
    CityStatusActionLiteral,
    CitySummaryDTO,
    CultureTourismOverviewDTO,
    DeltaObservationDTO,
    DiplomacyActionResultDTO,
    DiplomacyOverviewDTO,
    EarnedPromotionDTO,
    EconomyDTO,
    EndTurnResultDTO,
    EndTurnStatusDTO,
    EnemyCityDTO,
    EnemyUnitDTO,
    EspionageOverviewDTO,
    ExploredMapDTO,
    FoundOrEnhanceReligionResultDTO,
    FoundPantheonResultDTO,
    GameMetadataDTO,
    GreatPersonSourceLiteral,
    HeartbeatDTO,
    IdeologyAndSpecialChoicesDTO,
    ItemCategoryLiteral,
    ManageCityCitizensResultDTO,
    ManageCityQueueBuildingResultDTO,
    ManageCityStatusResultDTO,
    ManageEspionageResultDTO,
    ManageGreatWorksResultDTO,
    ManageTradeUnitResultDTO,
    NextTurnSyncResultDTO,
    NotificationsDTO,
    OrderCategoryLiteral,
    PathPreviewTargetSpecDTO,
    PendingCityCaptureDTO,
    PendingDiploPromptDTO,
    PolicyOptionsDTO,
    PolicyTargetCategoryLiteral,
    PreviewUnitPathResultDTO,
    ProductionStateDTO,
    PromoteUnitResultDTO,
    ProposeDealResultDTO,
    PurchasableBuildingDTO,
    PurchasablePlotDTO,
    PurchasableUnitDTO,
    PurchaseItemResultDTO,
    PurchasePlotResultDTO,
    ReligionActionModeLiteral,
    ReligionOverviewDTO,
    ResearchOptionsDTO,
    ResolveCityCaptureResultDTO,
    RespondDiploPromptResultDTO,
    SetFaithPurchasePrefResultDTO,
    SetProductionResultDTO,
    SetResearchResultDTO,
    SnapshotV2Document,
    TargetCityAfterDTO,
    TechTreeDTO,
    TileDTO,
    TradeRoutesOverviewDTO,
    TurnOverviewDTO,
    UnitDomainLiteral,
    UnitMissionCategoryLiteral,
    UnitMissionResultDTO,
    UnitPromotionsDTO,
    UnitSummaryDTO,
    UnitTacticalContextDTO,
    VictoryDemographicsDTO,
    VisibilitySummaryDTO,
    WorldCongressActionResultDTO,
    WorldCongressOverviewDTO,
    YieldTypeLiteral,
)

from ._mock_v2_city import (
    mock_get_city_citizens,
    mock_get_city_production_options,
    mock_get_pending_city_capture,
    mock_manage_city_citizens,
    mock_manage_city_queue_and_buildings,
    mock_manage_city_status,
    mock_resolve_city_capture,
)
from ._mock_v2_diplo import (
    execute_city_state_action as mock_execute_city_state_action,
    execute_diplomacy_action as mock_execute_diplomacy_action,
    get_city_states_overview as mock_get_city_states_overview,
    get_diplomacy_overview as mock_get_diplomacy_overview,
    get_pending_diplo_prompt as mock_get_pending_diplo_prompt,
    propose_or_execute_deal as mock_propose_or_execute_deal,
    respond_to_diplo_prompt as mock_respond_to_diplo_prompt,
)
from ._mock_v2_domestic import (
    get_pending_domestic_blocking,
    mock_choose_archaeology_action,
    mock_choose_free_great_person,
    mock_choose_ideology,
    mock_found_or_enhance_religion,
    mock_found_pantheon,
    mock_get_ideology_and_special_choices,
    mock_get_religion_overview,
    mock_set_faith_purchase_preference,
)
from ._mock_v2_world_sys import (
    get_pending_world_systems_blocking,
    mock_execute_world_congress_action,
    mock_get_culture_and_tourism_overview,
    mock_get_espionage_overview,
    mock_get_trade_routes_overview,
    mock_get_victory_and_demographics,
    mock_get_world_congress_overview,
    mock_manage_espionage,
    mock_manage_great_works,
    mock_manage_trade_unit,
)
from ._mock_v2_world_unit import (
    mock_execute_unit_mission,
    mock_get_explored_map,
    mock_get_game_metadata,
    mock_get_notifications,
    mock_get_tech_tree,
    mock_preview_unit_path,
)
from .errors import LuaRpcError
from .snapshot_store import SnapshotStore

logger = logging.getLogger(__name__)

_BARBARIAN_TEAM_ID = 63
_VALID_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "MOVE_STEP",
        "MELEE_ATTACK",
        "RANGE_ATTACK",
        "AIR_STRIKE",
        "SETUP_FOR_RANGED",
        "FORTIFY",
        "HEAL",
        "SKIP_TURN",
    }
)
_VALID_ITEM_CATEGORIES: frozenset[str] = frozenset({"BUILDING", "UNIT"})
_VALID_YIELD_TYPES: frozenset[str] = frozenset({"GOLD", "FAITH"})
_VALID_ORDER_CATEGORIES: frozenset[str] = frozenset({"BUILDING", "UNIT", "PROJECT", "PROCESS"})
_VALID_POLICY_CATEGORIES: frozenset[str] = frozenset({"BRANCH", "POLICY"})
_POLICY_COST_INCREMENT = 45

_UNIT_TEMPLATE_STATS: dict[str, tuple[UnitDomainLiteral, float, int, int, int]] = {
    "UNIT_ARCHER": ("LAND", 2.0, 5, 7, 2),
    "UNIT_COMPOSITE_BOWMAN": ("LAND", 2.0, 7, 11, 2),
    "UNIT_CROSSBOWMAN": ("LAND", 2.0, 13, 18, 2),
    "UNIT_WORKER": ("LAND", 2.0, 0, 0, 0),
    "UNIT_SETTLER": ("LAND", 2.0, 0, 0, 0),
    "UNIT_SCOUT": ("LAND", 2.0, 5, 0, 0),
    "UNIT_WARRIOR": ("LAND", 2.0, 8, 0, 0),
    "UNIT_SPEARMAN": ("LAND", 2.0, 11, 0, 0),
    "UNIT_SWORDSMAN": ("LAND", 2.0, 14, 0, 0),
    "UNIT_PIKEMAN": ("LAND", 2.0, 16, 0, 0),
    "UNIT_HORSEMAN": ("LAND", 4.0, 12, 0, 0),
    "UNIT_CATAPULT": ("LAND", 2.0, 7, 8, 2),
    "UNIT_MISSIONARY": ("LAND", 4.0, 0, 0, 0),
    "UNIT_INQUISITOR": ("LAND", 3.0, 0, 0, 0),
}


def hex_distance(x1: int, y1: int, x2: int, y2: int) -> int:
    """计算《文明5》标准 odd-r 水平偏移六边形网格上两点 `(x1, y1)` 与 `(x2, y2)` 的精确距离。

    为什么要这样做：
        保证离线沙盘中的单步移动、视野半径、城防炮击与远程射程判定和游戏内
        `Map.PlotDistance` 100% 一致。

    参数：
        x1: 起点横坐标。
        y1: 起点纵坐标。
        x2: 终点横坐标。
        y2: 终点纵坐标。

    返回：
        两点间的六边形步数距离（非负整数）。
    """
    cx1 = x1 - (y1 - (y1 & 1)) // 2
    cz1 = y1
    cy1 = -cx1 - cz1

    cx2 = x2 - (y2 - (y2 & 1)) // 2
    cz2 = y2
    cy2 = -cx2 - cz2

    return max(abs(cx1 - cx2), abs(cy1 - cy2), abs(cz1 - cz2))


def hex_neighbors(x: int, y: int) -> tuple[tuple[int, int], ...]:
    """按《文明5》odd-r 水平偏移奇偶行规则返回 `(x, y)` 精确 6 个相邻六边形坐标。

    参数：
        x: 中心格横坐标。
        y: 中心格纵坐标。

    返回：
        包含 6 个相邻 `(nx, ny)` 坐标的元组。
    """
    if (y & 1) == 0:
        return (
            (x + 1, y),
            (x - 1, y),
            (x, y - 1),
            (x - 1, y - 1),
            (x, y + 1),
            (x - 1, y + 1),
        )
    return (
        (x + 1, y),
        (x - 1, y),
        (x, y - 1),
        (x + 1, y - 1),
        (x, y + 1),
        (x + 1, y + 1),
    )


class OfflineCiv5Sandbox:
    """《文明5》全工具同步内存离线 MOCK 沙盘（完整支持迷雾、全只读、军事/内政写动作与跨回合演进）。

    为什么要这样做：
        在不启动《文明5》游戏进程的前提下，为上层 `runtime.py` 与测试套件提供与 LIVE
        端完全同构的 DTO 接口、战争迷雾零泄露边界、确定性战斗/内政/AI 结算与双轨异常契约（D-02 / D-03）。
    """

    def __init__(
        self,
        snapshot: SnapshotV2Document,
        *,
        snapshot_path: Path | str | None = None,
    ) -> None:
        """从强类型 `SnapshotV2Document` 初始化独立内存沙盘。

        参数：
            snapshot: 已通过校验的 `SnapshotV2Document` 实例（构造时全量深拷贝）。
            snapshot_path: 可选来源快照路径元数据。
        """
        doc = snapshot.model_copy(deep=True)
        overview = doc.initial_overview

        self._scenario_id: str = doc.scenario_id
        self._description: str = doc.description
        self._sight_radius: int = doc.sight_radius
        self._prev_handoff: dict[str, Any] | None = copy.deepcopy(doc.prev_handoff)
        self._v2_extensions: dict[str, Any] = copy.deepcopy(doc.v2_extensions)
        self._snapshot_path: Path | None = Path(snapshot_path) if snapshot_path is not None else None

        self._turn_number: int = overview.turn_number
        self._turn_seq: int = 1
        self._active_player_id: int = overview.active_player_id
        self._player_civ: str = overview.player_civ

        self._our_units: dict[int, UnitSummaryDTO] = {
            unit.unit_id: unit.model_copy(deep=True) for unit in overview.our_units
        }
        self._unit_setup_state: dict[int, bool] = {}
        self._unit_skipped_this_turn: set[int] = set()

        self._all_truth_enemies: dict[str, EnemyUnitDTO] = {}
        for enemy in overview.visible_enemies:
            self._all_truth_enemies[enemy.enemy_id] = enemy.model_copy(deep=True)
        for enemy in doc.hidden_fog_enemies:
            self._all_truth_enemies[enemy.enemy_id] = enemy.model_copy(deep=True)

        self._our_cities: dict[int, CitySummaryDTO] = {
            city.city_id: city.model_copy(deep=True) for city in overview.our_cities
        }
        self._enemy_cities: dict[str, EnemyCityDTO] = {
            city.city_id: city.model_copy(deep=True) for city in overview.visible_enemy_cities
        }

        self._war_teams: set[int] = set(doc.war_teams) | {_BARBARIAN_TEAM_ID}

        self._map_tiles: dict[tuple[int, int], dict[str, Any]] = {}
        self._revealed_coords: set[tuple[int, int]] = set()
        for raw_tile in doc.map_tiles:
            coord = (int(raw_tile["x"]), int(raw_tile["y"]))
            self._map_tiles[coord] = copy.deepcopy(raw_tile)
            if raw_tile.get("initially_revealed", False):
                self._revealed_coords.add(coord)

        if doc.economy is not None:
            self._economy: EconomyDTO = doc.economy.model_copy(deep=True)
        elif overview.yields:
            self._economy = EconomyDTO.model_validate(overview.yields)
        else:
            self._economy = EconomyDTO()

        self._city_details: dict[int, CityDetailDTO] = {
            cid: detail.model_copy(deep=True) for cid, detail in doc.city_details.items()
        }
        self._research_options: ResearchOptionsDTO = (
            doc.research_options.model_copy(deep=True)
            if doc.research_options is not None
            else ResearchOptionsDTO()
        )
        self._policy_options: PolicyOptionsDTO = (
            doc.policy_options.model_copy(deep=True)
            if doc.policy_options is not None
            else PolicyOptionsDTO()
        )
        self._unit_promotions: dict[int, UnitPromotionsDTO] = {
            uid: promo.model_copy(deep=True) for uid, promo in doc.unit_promotions.items()
        }

        self._next_spawn_unit_id: int = max([1000, *self._our_units.keys()]) + 1

        self._refresh_visibility()
        logger.debug(
            "OfflineCiv5Sandbox 已初始化：scenario=%s, turn=%d, units=%d",
            self._scenario_id,
            self._turn_number,
            len(self._our_units),
        )

    @classmethod
    def from_snapshot_path(
        cls,
        snapshot_path: str | Path,
        *,
        store: SnapshotStore | None = None,
    ) -> OfflineCiv5Sandbox:
        """经由 `SnapshotStore` 安全加载快照文件并构造 `OfflineCiv5Sandbox`。

        参数：
            snapshot_path: 相对 `snapshots_dir` 或位于允许根目录内的快照路径。
            store: 可选自定义 `SnapshotStore` 实例；默认新建标准 `SnapshotStore()`。

        返回：
            初始化完成的 `OfflineCiv5Sandbox` 实例。

        异常：
            SnapshotError: 路径越界、文件缺失、JSON 损坏或 Schema 校验失败时抛出。
        """
        active_store = store if store is not None else SnapshotStore()
        resolved = active_store.resolve_snapshot_path(snapshot_path)
        doc = active_store.load_snapshot(resolved)
        return cls(doc, snapshot_path=resolved)

    @property
    def turn_number(self) -> int:
        """返回当前沙盘回合数（只读）。"""
        return self._turn_number

    @property
    def turn_seq(self) -> int:
        """返回当前沙盘单调回合序列号（只读）。"""
        return self._turn_seq

    @property
    def scenario_id(self) -> str:
        """返回当前场景标识（只读）。"""
        return self._scenario_id

    @property
    def snapshot_path(self) -> Path | None:
        """返回加载来源快照路径（若直接由内存文档构造则为 `None`）。"""
        return self._snapshot_path

    @property
    def sight_radius(self) -> int:
        """返回己方单位基础视野半径（只读）。"""
        return self._sight_radius

    @property
    def war_teams(self) -> frozenset[int]:
        """返回当前处于交战状态的团队/阵营 ID 只读集合。"""
        return frozenset(self._war_teams)

    # -----------------------------------------------------------------------
    # 战争迷雾与内部状态辅助方法（严格落实 M2-R02）
    # -----------------------------------------------------------------------

    def _compute_visible_coords(self) -> set[tuple[int, int]]:
        """计算当前时刻对己方团队实时可见（`VISIBLE`）的全部格子坐标集合。"""
        candidate_coords: set[tuple[int, int]] = set(self._map_tiles.keys())
        for unit in self._our_units.values():
            if unit.hp > 0:
                candidate_coords.add((unit.x, unit.y))
        for enemy in self._all_truth_enemies.values():
            if enemy.hp > 0 and not enemy.enemy_killed:
                candidate_coords.add((enemy.x, enemy.y))
        for city in self._our_cities.values():
            candidate_coords.add((city.x, city.y))
        for enemy_city in self._enemy_cities.values():
            candidate_coords.add((enemy_city.x, enemy_city.y))

        visible: set[tuple[int, int]] = set()
        for unit in self._our_units.values():
            if unit.hp <= 0:
                continue
            for cx, cy in candidate_coords:
                if hex_distance(unit.x, unit.y, cx, cy) <= self._sight_radius:
                    visible.add((cx, cy))

        for city in self._our_cities.values():
            for cx, cy in candidate_coords:
                if hex_distance(city.x, city.y, cx, cy) <= self._sight_radius + 1:
                    visible.add((cx, cy))

        return visible

    def _refresh_visibility(self) -> tuple[set[tuple[int, int]], int]:
        """刷新实时可见集并将新看见地块并入已探索记忆，同时同步当前可见格的已揭盲快照状态。"""
        visible_now = self._compute_visible_coords()
        before_count = len(self._revealed_coords)
        self._revealed_coords.update(visible_now)
        for vcoord in visible_now:
            tmeta = self._map_tiles.get(vcoord)
            if isinstance(tmeta, dict):
                tmeta.pop("revealed_improvement", None)
                tmeta.pop("revealed_route_type", None)
                tmeta.pop("revealed_owner_id", None)
        newly_revealed = len(self._revealed_coords) - before_count
        return visible_now, newly_revealed

    def _get_currently_visible_enemies(self) -> dict[str, EnemyUnitDTO]:
        """仅返回当前存活且坐标处于实时可见集内的敌方/蛮族单位深拷贝字典。"""
        visible_coords = self._compute_visible_coords()
        result: dict[str, EnemyUnitDTO] = {}
        for enemy_id in sorted(self._all_truth_enemies):
            enemy = self._all_truth_enemies[enemy_id]
            if enemy.hp > 0 and not enemy.enemy_killed and (enemy.x, enemy.y) in visible_coords:
                result[enemy_id] = enemy.model_copy(deep=True)
        return result

    def _get_visible_enemy_cities(self) -> list[EnemyCityDTO]:
        """返回已探索或当前可见的非己方城市列表，并实时刷新 `in_fog` 与 `is_at_war`。"""
        visible_coords = self._compute_visible_coords()
        cities: list[EnemyCityDTO] = []
        for city_id in sorted(self._enemy_cities):
            city = self._enemy_cities[city_id]
            coord = (city.x, city.y)
            if coord not in self._revealed_coords and coord not in visible_coords:
                continue
            copied = city.model_copy(deep=True)
            copied.in_fog = coord not in visible_coords
            if copied.owner_id is not None:
                copied.is_at_war = copied.owner_id in self._war_teams
            cities.append(copied)
        return cities

    def _ensure_tile_meta(self, x: int, y: int) -> dict[str, Any]:
        """获取已知坐标的地块静态属性；若快照未显式配置则返回默认平原元数据。"""
        return self._map_tiles.get(
            (x, y),
            {
                "x": x,
                "y": y,
                "terrain": "TERRAIN_PLAINS",
                "feature": None,
                "is_hills": False,
                "has_river": False,
                "improvement": None,
            },
        )

    def _get_alive_unit_or_raise(self, unit_id: int) -> UnitSummaryDTO:
        """校验单位存在且存活，否则按 D-02 抛出 `LuaRpcError(code='UNIT_NOT_FOUND')`。"""
        unit = self._our_units.get(unit_id)
        if unit is None or unit.hp <= 0:
            raise LuaRpcError(
                f"己方单位 {unit_id} 不存在或已阵亡",
                code="UNIT_NOT_FOUND",
                details={"unit_id": unit_id},
            )
        return unit

    def _get_city_or_raise(self, city_id: int) -> CitySummaryDTO:
        """校验己方城市存在，否则按 D-02 抛出 `LuaRpcError(code='CITY_NOT_FOUND')`。"""
        city = self._our_cities.get(city_id)
        if city is None:
            raise LuaRpcError(
                f"己方城市 {city_id} 不存在",
                code="CITY_NOT_FOUND",
                details={"city_id": city_id},
            )
        return city

    def _is_coord_occupied_by_friendly(self, x: int, y: int, *, exclude_unit_id: int | None = None) -> UnitSummaryDTO | None:
        """检查指定坐标是否存在存活己方单位。"""
        for unit in self._our_units.values():
            if unit.hp > 0 and unit.unit_id != exclude_unit_id and (unit.x, unit.y) == (x, y):
                return unit
        return None

    def _find_visible_enemy_at(self, x: int, y: int) -> EnemyUnitDTO | None:
        """在当前实时可见集中查找位于 `(x, y)` 的存活敌军（引用底层对象以便更新）。"""
        visible_coords = self._compute_visible_coords()
        if (x, y) not in visible_coords:
            return None
        for enemy_id in sorted(self._all_truth_enemies):
            enemy = self._all_truth_enemies[enemy_id]
            if enemy.hp > 0 and not enemy.enemy_killed and (enemy.x, enemy.y) == (x, y):
                return enemy
        return None

    def _find_visible_enemy_city_at(self, x: int, y: int) -> EnemyCityDTO | None:
        """在当前实时可见集中查找位于 `(x, y)` 的非己方城市（引用底层对象以便更新）。"""
        visible_coords = self._compute_visible_coords()
        if (x, y) not in visible_coords:
            return None
        for city_id in sorted(self._enemy_cities):
            city = self._enemy_cities[city_id]
            if (city.x, city.y) == (x, y):
                return city
        return None

    def _find_any_truth_enemy_at(self, x: int, y: int) -> EnemyUnitDTO | None:
        """在底层全量真值池中查找位于 `(x, y)` 的存活敌军（仅用于物理碰撞校验，绝不直接泄露）。"""
        for enemy_id in sorted(self._all_truth_enemies):
            enemy = self._all_truth_enemies[enemy_id]
            if enemy.hp > 0 and not enemy.enemy_killed and (enemy.x, enemy.y) == (x, y):
                return enemy
        return None

    def _check_war_guard(
        self,
        *,
        owner_id: int | None,
        owner_name: str,
        is_barbarian: bool,
        allow_declare_war: bool,
    ) -> tuple[bool, str | None, int | None]:
        """校验目标归属是否需要宣战；返回 `(allowed, error_reason, declared_owner_id)`。"""
        if is_barbarian or owner_id is None or owner_id == _BARBARIAN_TEAM_ID:
            return True, None, None
        if owner_id in self._war_teams:
            return True, None, None
        if not allow_declare_war:
            return (
                False,
                f"WAR_DECLARATION_REQUIRED: 目标属于中立势力 {owner_name} (owner_id={owner_id})，"
                "需传入 allow_declare_war=True 显式宣战后方可执行攻击",
                None,
            )
        self._war_teams.add(owner_id)
        for enemy_city in self._enemy_cities.values():
            if enemy_city.owner_id == owner_id:
                enemy_city.is_at_war = True
        return True, None, owner_id

    def _build_default_city_detail(self, city: CitySummaryDTO) -> CityDetailDTO:
        """当快照未预置城市详情时，基于 `CitySummaryDTO` 构造只读兜底 `CityDetailDTO`。"""
        y_dict = city.yields or {}
        return CityDetailDTO(
            city=CityBasicInfoDTO(
                city_id=city.city_id,
                name=city.name,
                x=city.x,
                y=city.y,
                pop=city.pop,
                hp=city.hp,
                max_hp=city.max_hp,
                combat_str=max(10, 8 + city.pop),
            ),
            yields=CityDetailYieldsDTO(
                food=int(y_dict.get("food", 0)),
                food_net=int(y_dict.get("food_net", 0)),
                turns_to_growth=int(y_dict.get("turns_to_growth", -1)),
                production=int(y_dict.get("production", 0)),
                gold=int(y_dict.get("gold", 0)),
                science=int(y_dict.get("science", 0)),
                culture=int(y_dict.get("culture", 0)),
                faith=int(y_dict.get("faith", 0)),
            ),
            production_state=ProductionStateDTO(
                current_item=city.current_production or "NONE",
                order_queue_length=1 if city.current_production and city.current_production != "NONE" else 0,
                turns_left=city.turns_left,
            ),
            built_buildings=[],
            ranged_attack_targets=[],
            purchasable_buildings=[],
            purchasable_units=[],
            purchasable_plots=[],
        )

    def _build_default_unit_promotions(self, unit: UnitSummaryDTO) -> UnitPromotionsDTO:
        """当快照未预置单位晋升记录时，基于 `UnitSummaryDTO` 动态构造默认 `UnitPromotionsDTO`。"""
        return UnitPromotionsDTO(
            unit_id=unit.unit_id,
            unit_type=unit.unit_type,
            name=unit.name,
            hp=unit.hp,
            max_hp=unit.max_hp,
            level=1,
            experience=0,
            experience_needed=10,
            is_promotion_ready=False,
            can_promote=False,
            earned_promotions=[],
            available_promotions=[],
        )

    # -----------------------------------------------------------------------
    # 9 项同步只读查询与诊断接口（D-02：缺失/阵亡抛 LuaRpcError）
    # -----------------------------------------------------------------------

    def get_turn_overview(self) -> TurnOverviewDTO:
        """导出符合战争迷雾规则的当前全局可见态势（对齐 `get_turn_overview`）。"""
        visible_enemies = list(self._get_currently_visible_enemies().values())
        our_units = [
            self._our_units[uid].model_copy(deep=True)
            for uid in sorted(self._our_units)
            if self._our_units[uid].hp > 0
        ]
        our_cities = [self._our_cities[cid].model_copy(deep=True) for cid in sorted(self._our_cities)]
        yields_dict = self._economy.model_dump(mode="json")

        return TurnOverviewDTO(
            turn_number=self._turn_number,
            active_player_id=self._active_player_id,
            player_civ=self._player_civ,
            yields=yields_dict,
            our_units=our_units,
            visible_enemies=visible_enemies,
            our_cities=our_cities,
            visible_enemy_cities=self._get_visible_enemy_cities(),
            end_turn_status=self.get_end_turn_status(),
        )

    def get_empire_economy(self, *, include_details: bool = False) -> EconomyDTO:
        """返回当前帝国宏观经济与资源储量深拷贝（对齐 `get_empire_intel(ECONOMY)`）。

        为什么要这样做：
            默认 `include_details=False` 保持 V1 行为零变化；当 `include_details=True` 时，
            若快照未预置明细则基于当前沙盘城市/单位/资源状态动态合成 `gold_breakdown` 与
            `resource_details`（键名 100% 对齐 `CAB_Collector_Core.lua`），确保 `MOCK` 与 `LIVE` 同构。

        参数：
            include_details: 是否附带财政收支明细与完整资源账本（默认 `False`）。

        返回：
            深拷贝后的 `EconomyDTO`。
        """
        dto = self._economy.model_copy(deep=True)
        if not include_details:
            return dto

        if dto.gold_breakdown is None:
            city_gold = sum(
                int(city.yields.get("gold", 0))
                for city in self._our_cities.values()
                if city.yields
            )
            unit_maintenance = sum(1 for unit in self._our_units.values() if unit.hp > 0)
            building_maintenance = sum(
                len(detail.built_buildings) for detail in self._city_details.values()
            )
            total_expense = unit_maintenance + building_maintenance
            gross_gold = max(city_gold, dto.gold_per_turn + total_expense)
            dto.gold_breakdown = {
                "gross_gold": gross_gold,
                "city_gold": city_gold,
                "trade_route_gold": 0,
                "deal_gold_per_turn": 0,
                "city_state_gold": 0,
                "unit_maintenance": unit_maintenance,
                "unit_supply_cost": 0,
                "building_maintenance": building_maintenance,
                "improvement_maintenance": 0,
                "total_expense": total_expense,
            }

        if dto.resource_details is None:
            strategic_ledger = {
                res_name: {
                    "total": amount,
                    "available": amount,
                    "used": 0,
                    "imported": 0,
                    "exported": 0,
                }
                for res_name, amount in dto.strategic_resources.items()
            }
            luxury_ledger = {
                res_name: {
                    "total": amount,
                    "available": amount,
                    "used": 0,
                    "imported": 0,
                    "exported": 0,
                }
                for res_name, amount in dto.luxury_resources.items()
            }
            dto.resource_details = {
                "strategic": strategic_ledger,
                "luxury": luxury_ledger,
            }

        return dto

    def get_visibility_summary(self) -> VisibilitySummaryDTO:
        """返回当前实时可见敌军与已探索非己方城市汇总（对齐 `get_empire_intel(VISIBILITY)`）。"""
        return VisibilitySummaryDTO(
            visible_enemies=list(self._get_currently_visible_enemies().values()),
            visible_enemy_cities=self._get_visible_enemy_cities(),
        )

    def get_city_detail(self, city_id: int, include_purchasable: bool = True) -> CityDetailDTO:
        """返回指定己方城市的深度内政详情、实时城防射程目标与可购报价（对齐 `get_city_detail`）。

        参数：
            city_id: 己方城市 ID。
            include_purchasable: 是否包含可购买建筑/单位/地块清单；为 `False` 时三清单均返回 `[]`。

        返回：
            深拷贝后的 `CityDetailDTO`。

        异常：
            LuaRpcError: `city_id` 不存在时抛出 `code='CITY_NOT_FOUND'`。
        """
        city_summary = self._get_city_or_raise(city_id)
        base_detail = self._city_details.get(city_id)
        detail = (
            base_detail.model_copy(deep=True)
            if base_detail is not None
            else self._build_default_city_detail(city_summary)
        )

        # 同步最新城市生命、人口与生产状态
        detail.city.pop = city_summary.pop
        detail.city.hp = city_summary.hp
        detail.city.max_hp = city_summary.max_hp
        detail.production_state.current_item = city_summary.current_production or "NONE"
        detail.production_state.turns_left = city_summary.turns_left

        garrison = self._is_coord_occupied_by_friendly(city_summary.x, city_summary.y)
        detail.garrison_unit_id = garrison.unit_id if garrison is not None else None

        # M2-R02：城防可炮击目标仅包含当前实时可见集内且距离 1..2 的敌军
        visible_enemies = self._get_currently_visible_enemies().values()
        targets: list[CityRangedTargetDTO] = []
        for enemy in visible_enemies:
            dist = hex_distance(city_summary.x, city_summary.y, enemy.x, enemy.y)
            if 1 <= dist <= 2:
                targets.append(
                    CityRangedTargetDTO(
                        x=enemy.x,
                        y=enemy.y,
                        distance=dist,
                        enemy_id=enemy.enemy_id,
                        unit_type=enemy.unit_type,
                        hp=enemy.hp,
                        owner_id=enemy.owner_id,
                        owner_name=enemy.owner_name,
                        is_barbarian=enemy.is_barbarian,
                    )
                )
        targets.sort(key=lambda item: (item.distance, item.enemy_id))
        detail.ranged_attack_targets = targets

        if not include_purchasable:
            detail.purchasable_buildings = []
            detail.purchasable_units = []
            detail.purchasable_plots = []
        else:
            gold_now = self._economy.gold
            faith_now = self._economy.faith_total
            detail.purchasable_buildings = [
                PurchasableBuildingDTO(
                    building_id=b.building_id,
                    building_type=b.building_type,
                    name=b.name,
                    gold_cost=b.gold_cost,
                    faith_cost=b.faith_cost,
                    can_afford_gold_now=b.gold_cost > 0 and gold_now >= b.gold_cost,
                    can_afford_faith_now=b.faith_cost > 0 and faith_now >= b.faith_cost,
                )
                for b in detail.purchasable_buildings
            ]
            detail.purchasable_units = [
                PurchasableUnitDTO(
                    unit_type_id=u.unit_type_id,
                    unit_type=u.unit_type,
                    name=u.name,
                    gold_cost=u.gold_cost,
                    faith_cost=u.faith_cost,
                    can_afford_gold_now=u.gold_cost > 0 and gold_now >= u.gold_cost,
                    can_afford_faith_now=u.faith_cost > 0 and faith_now >= u.faith_cost,
                )
                for u in detail.purchasable_units
            ]
            detail.purchasable_plots = [
                PurchasablePlotDTO(
                    x=p.x,
                    y=p.y,
                    gold_cost=p.gold_cost,
                    can_afford_now=gold_now >= p.gold_cost,
                    terrain=p.terrain,
                    feature=p.feature,
                    is_hills=p.is_hills,
                    resource_type=p.resource_type,
                )
                for p in detail.purchasable_plots
            ]

        return detail

    def get_end_turn_status(self) -> EndTurnStatusDTO:
        """按真实阻塞优先级动态重算回合结束阻塞状态（对齐 `M2S1B-SYNC-06`）。

        优先级顺序：
            `PRODUCTION` > `RESEARCH` > `POLICY` > `UNIT_PROMOTION` > `UNITS` > `NO_BLOCKING`。
        """
        for cid in sorted(self._our_cities):
            city = self._our_cities[cid]
            if city.current_production in ("", "NONE"):
                return EndTurnStatusDTO(
                    is_turn_active=True,
                    can_end_turn_now=False,
                    blocking_type_id=2,
                    blocking_type_name="ENDTURN_BLOCKING_PRODUCTION",
                    blocking_unit_id=None,
                    blocking_city_id=cid,
                    notification_summary=f"城市 {city.name} 需要选择生产项目",
                )

        if not self._research_options.science_disabled and (
            self._research_options.is_free_tech_pending
            or (
                self._research_options.current_research is None
                and bool(self._research_options.available_techs)
            )
        ):
            return EndTurnStatusDTO(
                is_turn_active=True,
                can_end_turn_now=False,
                blocking_type_id=3,
                blocking_type_name="ENDTURN_BLOCKING_RESEARCH",
                blocking_unit_id=None,
                blocking_city_id=None,
                notification_summary="需要选择新的科研科技",
            )

        if (
            not self._policy_options.policies_disabled
            and self._policy_options.can_adopt_now
            and (
                bool(self._policy_options.unlockable_branches)
                or bool(self._policy_options.adoptable_policies)
            )
        ):
            return EndTurnStatusDTO(
                is_turn_active=True,
                can_end_turn_now=False,
                blocking_type_id=10,
                blocking_type_name="ENDTURN_BLOCKING_POLICY",
                blocking_unit_id=None,
                blocking_city_id=None,
                notification_summary="可开启社会政策分支或采纳新政策",
            )

        for uid in sorted(self._our_units):
            unit = self._our_units[uid]
            if unit.hp <= 0:
                continue
            promo = self._unit_promotions.get(uid)
            if promo is not None and promo.is_promotion_ready and promo.available_promotions:
                return EndTurnStatusDTO(
                    is_turn_active=True,
                    can_end_turn_now=False,
                    blocking_type_id=12,
                    blocking_type_name="ENDTURN_BLOCKING_UNIT_PROMOTION",
                    blocking_unit_id=uid,
                    blocking_city_id=None,
                    notification_summary=f"{unit.name} 有待选择的单位晋升",
                )

        for uid in sorted(self._our_units):
            unit = self._our_units[uid]
            if (
                unit.hp > 0
                and unit.can_act
                and unit.moves_left > 0
                and not unit.is_fortified
                and uid not in self._unit_skipped_this_turn
            ):
                return EndTurnStatusDTO(
                    is_turn_active=True,
                    can_end_turn_now=False,
                    blocking_type_id=1,
                    blocking_type_name="ENDTURN_BLOCKING_UNITS",
                    blocking_unit_id=uid,
                    blocking_city_id=None,
                    notification_summary=f"{unit.name}等待指令",
                )

        domestic_blocking = get_pending_domestic_blocking(self)
        if domestic_blocking is not None:
            b_id, b_name, b_summary = domestic_blocking
            return EndTurnStatusDTO(
                is_turn_active=True,
                can_end_turn_now=False,
                blocking_type_id=b_id,
                blocking_type_name=b_name,
                blocking_unit_id=None,
                blocking_city_id=None,
                notification_summary=b_summary,
            )

        world_sys_blocking = get_pending_world_systems_blocking(self)
        if world_sys_blocking is not None:
            b_id, b_name, b_summary = world_sys_blocking
            return EndTurnStatusDTO(
                is_turn_active=True,
                can_end_turn_now=False,
                blocking_type_id=b_id,
                blocking_type_name=b_name,
                blocking_unit_id=None,
                blocking_city_id=None,
                notification_summary=b_summary,
            )

        return EndTurnStatusDTO(
            is_turn_active=True,
            can_end_turn_now=True,
            blocking_type_id=-1,
            blocking_type_name="NO_BLOCKING",
            blocking_unit_id=None,
            blocking_city_id=None,
            notification_summary="所有单位与内政事项已处理完毕，可结束回合",
        )

    def get_research_options(self) -> ResearchOptionsDTO:
        """返回当前科研状态与可选科技列表深拷贝。"""
        return self._research_options.model_copy(deep=True)

    def get_policy_options(self) -> PolicyOptionsDTO:
        """返回当前社会政策余额、分支状态与可采纳清单深拷贝。"""
        return self._policy_options.model_copy(deep=True)

    def get_unit_promotions(self, unit_id: int) -> UnitPromotionsDTO:
        """返回指定己方存活单位的经验、等级与晋升选项。

        异常：
            LuaRpcError: 单位不存在或已阵亡时抛出 `code='UNIT_NOT_FOUND'`。
        """
        unit = self._get_alive_unit_or_raise(unit_id)
        stored = self._unit_promotions.get(unit_id)
        if stored is None:
            return self._build_default_unit_promotions(unit)
        copied = stored.model_copy(deep=True)
        copied.hp = unit.hp
        copied.max_hp = unit.max_hp
        return copied

    def get_heartbeat(self) -> HeartbeatDTO:
        """返回模拟 7 字段 `HeartbeatDTO` 心跳快照。"""
        return HeartbeatDTO(
            turn=self._turn_number,
            active_player=self._active_player_id,
            is_turn_active=True,
            status="MOCK_IDLE",
            turn_seq=self._turn_seq,
            last_req_id=0,
            clock_ms=int(time.monotonic() * 1000),
        )

    # -----------------------------------------------------------------------
    # 军事局部上下文与动作执行方法（3 项同步方法）
    # -----------------------------------------------------------------------

    def get_unit_context_and_candidates(
        self,
        unit_id: int,
        radius: int = 3,
    ) -> UnitTacticalContextDTO:
        """提取指定单位周边已探索地块与全部 8 类合法候选原子动作。

        为什么要这样做：
            仅返回 `_revealed_coords` 内的地块并抹除 `REVEALED_FOG` 地块的单位占用信息
            （落实 `M2-R02`）；同时为相邻 1 格未探索黑雾格提供中立 `MOVE_STEP` 探路候选，
            杜绝侧信道泄露未知地形或敌军。

        异常：
            LuaRpcError: `radius` 非法时抛 `code='INVALID_PARAMS'`；单位缺失/阵亡抛 `code='UNIT_NOT_FOUND'`。
        """
        if isinstance(radius, bool) or not isinstance(radius, int) or radius < 1:
            raise LuaRpcError(
                f"参数 radius 必须为大于等于 1 的整数，收到 {radius!r}",
                code="INVALID_PARAMS",
                details={"radius": radius},
            )

        unit = self._get_alive_unit_or_raise(unit_id).model_copy(deep=True)
        visible_coords = self._compute_visible_coords()
        visible_enemies_by_pos = {
            (enemy.x, enemy.y): enemy for enemy in self._get_currently_visible_enemies().values()
        }
        friendly_by_pos = {
            (u.x, u.y): u.unit_id for u in self._our_units.values() if u.hp > 0
        }
        our_cities_by_pos = {(c.x, c.y): c for c in self._our_cities.values()}
        enemy_cities_by_pos = {(c.x, c.y): c for c in self._enemy_cities.values()}

        tiles: list[TileDTO] = []
        scan_coords = sorted(
            (
                (px, py, hex_distance(unit.x, unit.y, px, py))
                for (px, py) in self._revealed_coords
                if hex_distance(unit.x, unit.y, px, py) <= radius
            ),
            key=lambda item: (item[2], item[0], item[1]),
        )

        for px, py, dist in scan_coords:
            is_vis = (px, py) in visible_coords
            meta = self._ensure_tile_meta(px, py)
            enemy_on_tile = visible_enemies_by_pos.get((px, py)) if is_vis else None
            friendly_id = friendly_by_pos.get((px, py)) if is_vis else None

            city_info: dict[str, Any] | None = None
            if (px, py) in our_cities_by_pos:
                oc = our_cities_by_pos[(px, py)]
                city_info = {
                    "city_id": oc.city_id,
                    "name": oc.name,
                    "is_friendly": True,
                    "hp": oc.hp,
                }
            elif (px, py) in enemy_cities_by_pos:
                ec = enemy_cities_by_pos[(px, py)]
                city_info = {
                    "city_id": ec.city_id,
                    "name": ec.name,
                    "is_friendly": False,
                    "owner_id": ec.owner_id,
                    "is_at_war": (ec.owner_id in self._war_teams) if ec.owner_id is not None else False,
                    "hp": ec.hp,
                    "in_fog": not is_vis,
                }

            raw_edges = meta.get("river_edges")
            river_edges = (
                [
                    edge
                    for edge in ("E", "SE", "SW")
                    if edge in {str(e).upper() for e in raw_edges if isinstance(e, str)}
                ]
                if isinstance(raw_edges, (list, tuple, set))
                else []
            )
            has_river = bool(meta.get("has_river", False)) or bool(river_edges)
            imp_raw = (
                meta.get("revealed_improvement", meta.get("improvement"))
                if not is_vis
                else meta.get("improvement")
            )
            route_raw = (
                meta.get("revealed_route_type", meta.get("route_type"))
                if not is_vis
                else meta.get("route_type")
            )

            tiles.append(
                TileDTO(
                    x=px,
                    y=py,
                    distance=dist,
                    visibility="VISIBLE" if is_vis else "REVEALED_FOG",
                    terrain=str(meta.get("terrain", "TERRAIN_PLAINS")),
                    feature=meta.get("feature"),
                    is_hills=bool(meta.get("is_hills", False)),
                    has_river=has_river,
                    river_edges=river_edges,  # type: ignore[arg-type]
                    improvement=imp_raw if isinstance(imp_raw, str) else None,
                    route_type=route_raw if isinstance(route_raw, str) else None,
                    friendly_unit_id=friendly_id,
                    enemy_unit=enemy_on_tile,
                    city=city_info,
                )
            )

        candidates: list[CandidateActionDTO] = []
        act_idx = 1

        def add_candidate(
            action_type: ActionTypeLiteral,
            tx: int,
            ty: int,
            cost: float,
            note: str,
            preview: dict[str, Any] | None = None,
        ) -> None:
            nonlocal act_idx
            candidates.append(
                CandidateActionDTO(
                    action_id=f"ACT_{act_idx:02d}",
                    action_type=action_type,
                    target_x=tx,
                    target_y=ty,
                    estimated_cost_moves=cost,
                    combat_preview=preview,
                    note=note,
                )
            )
            act_idx += 1

        if unit.moves_left > 0 and unit.can_act:
            # 1. 相邻 1 格移动（含未探索黑雾探路）与近战攻击
            for nx, ny in hex_neighbors(unit.x, unit.y):
                if nx < 0 or ny < 0:
                    continue
                is_vis = (nx, ny) in visible_coords
                is_revealed = (nx, ny) in self._revealed_coords
                enemy_on_tile = visible_enemies_by_pos.get((nx, ny)) if is_vis else None
                enemy_city = enemy_cities_by_pos.get((nx, ny)) if is_vis else None
                friendly_id = friendly_by_pos.get((nx, ny))

                if (
                    unit.domain != "AIR"
                    and unit.combat_str > 0
                    and unit.ranged_str == 0
                    and (enemy_on_tile is not None or enemy_city is not None)
                ):
                    if enemy_on_tile is not None:
                        meta = self._ensure_tile_meta(nx, ny)
                        add_candidate(
                            "MELEE_ATTACK",
                            nx,
                            ny,
                            1.0,
                            f"近战攻击 ({nx},{ny}) 的 {enemy_on_tile.unit_type} (HP={enemy_on_tile.hp})",
                            preview={
                                "target_enemy_type": enemy_on_tile.unit_type,
                                "target_hp_before": enemy_on_tile.hp,
                                "terrain_modifier_note": "HILL_DEFENSE" if meta.get("is_hills") else "OPEN_TERRAIN",
                            },
                        )
                    elif enemy_city is not None:
                        add_candidate(
                            "MELEE_ATTACK",
                            nx,
                            ny,
                            1.0,
                            f"近战攻城 ({nx},{ny}) {enemy_city.name} (HP={enemy_city.hp})",
                            preview={
                                "target_city_name": enemy_city.name,
                                "target_hp_before": enemy_city.hp,
                                "terrain_modifier_note": "CITY_SIEGE",
                            },
                        )
                elif (
                    unit.domain != "AIR"
                    and friendly_id is None
                    and enemy_on_tile is None
                    and enemy_city is None
                ):
                    if not is_revealed:
                        # M2-R02：未探索黑雾仅提示可向该格探路，严禁泄露任何地形/敌军信息
                        add_candidate(
                            "MOVE_STEP",
                            nx,
                            ny,
                            1.0,
                            f"向未探索迷雾格 ({nx},{ny}) 移动探路",
                        )
                    else:
                        meta = self._ensure_tile_meta(nx, ny)
                        terrain_tag = "丘陵" if meta.get("is_hills") else "平地"
                        add_candidate(
                            "MOVE_STEP",
                            nx,
                            ny,
                            1.0,
                            f"单步移动至相邻{terrain_tag} ({nx},{ny})",
                        )

            # 2. 射程内远程打击（RANGE_ATTACK）或空袭（AIR_STRIKE）
            if unit.range >= 1 and (unit.ranged_str > 0 or unit.domain == "AIR"):
                attack_type: ActionTypeLiteral = "AIR_STRIKE" if unit.domain == "AIR" else "RANGE_ATTACK"
                for (ex, ey), enemy in sorted(visible_enemies_by_pos.items()):
                    dist = hex_distance(unit.x, unit.y, ex, ey)
                    if 1 <= dist <= unit.range:
                        add_candidate(
                            attack_type,
                            ex,
                            ey,
                            unit.moves_left,
                            f"{'空袭' if attack_type == 'AIR_STRIKE' else '远程射击'} ({ex},{ey}) 的 {enemy.unit_type} (HP={enemy.hp})",
                            preview={
                                "target_enemy_type": enemy.unit_type,
                                "target_hp_before": enemy.hp,
                                "terrain_modifier_note": "AIR_STRIKE" if attack_type == "AIR_STRIKE" else "RANGED_NO_RETALIATION",
                            },
                        )
                for (cx, cy), enemy_city in sorted(enemy_cities_by_pos.items()):
                    if (cx, cy) not in visible_coords:
                        continue
                    dist = hex_distance(unit.x, unit.y, cx, cy)
                    if 1 <= dist <= unit.range:
                        add_candidate(
                            attack_type,
                            cx,
                            cy,
                            unit.moves_left,
                            f"{'空袭' if attack_type == 'AIR_STRIKE' else '远程炮击'}敌城 ({cx},{cy}) {enemy_city.name} (HP={enemy_city.hp})",
                            preview={
                                "target_city_name": enemy_city.name,
                                "target_hp_before": enemy_city.hp,
                                "terrain_modifier_note": "CITY_SIEGE",
                            },
                        )

            # 3. 远程架设（SETUP_FOR_RANGED）
            if (
                unit.domain != "AIR"
                and unit.ranged_str > 0
                and not self._unit_setup_state.get(unit_id, False)
            ):
                add_candidate(
                    "SETUP_FOR_RANGED",
                    unit.x,
                    unit.y,
                    min(unit.moves_left, 1.0),
                    f"在当前地块 ({unit.x},{unit.y}) 架设远程攻城阵地",
                )

            # 4. 驻扎 / 休整治疗 / 跳过本回合
            add_candidate(
                "FORTIFY",
                unit.x,
                unit.y,
                unit.moves_left,
                f"在当前地块 ({unit.x},{unit.y}) 就地驻扎防御",
            )
            if unit.hp < unit.max_hp:
                add_candidate(
                    "HEAL",
                    unit.x,
                    unit.y,
                    unit.moves_left,
                    f"在当前地块 ({unit.x},{unit.y}) 原地休整恢复生命",
                )
            add_candidate(
                "SKIP_TURN",
                unit.x,
                unit.y,
                0.0,
                f"保持当前位置 ({unit.x},{unit.y}) 结束本单位本回合行动",
            )

        return UnitTacticalContextDTO(
            unit=unit,
            surrounding_tiles=tiles,
            candidate_actions=candidates,
        )

    def execute_unit_step(
        self,
        unit_id: int,
        action_type: str,
        target_x: int,
        target_y: int,
        allow_declare_war: bool = False,
    ) -> ActionExecutionResultDTO:
        """在离线沙盘中执行单步单位战术动作（覆盖全部 8 种 `ActionTypeLiteral`）。

        异常：
            LuaRpcError: 当 `action_type` 为未知枚举值等顶层参数非法时抛 `code='INVALID_PARAMS'`。
        """
        if action_type not in _VALID_ACTION_TYPES:
            raise LuaRpcError(
                f"未知的单位动作类型：{action_type!r}",
                code="INVALID_PARAMS",
                details={"action_type": action_type},
            )

        unit = self._our_units.get(unit_id)
        if unit is None:
            return ActionExecutionResultDTO(
                executed=False,
                error_reason=f"单位 {unit_id} 不存在",
                action_type=action_type,
                target_x=target_x,
                target_y=target_y,
                delta_observation=DeltaObservationDTO(),
            )

        if unit.hp <= 0 or unit.moves_left <= 0 or not unit.can_act:
            return ActionExecutionResultDTO(
                executed=False,
                error_reason=f"单位 {unit_id} 无剩余移动力或已阵亡 (hp={unit.hp}, moves_left={unit.moves_left})",
                action_type=action_type,
                target_x=target_x,
                target_y=target_y,
                unit_died=(unit.hp <= 0),
                unit_after=unit.model_copy(deep=True),
                delta_observation=DeltaObservationDTO(),
            )

        baseline_enemies = self._get_currently_visible_enemies()
        dist = hex_distance(unit.x, unit.y, target_x, target_y)
        target_enemy_after: EnemyUnitDTO | None = None
        target_city_after: TargetCityAfterDTO | None = None
        war_declared = False
        declared_player_id: int | None = None

        if action_type == "MOVE_STEP":
            if unit.domain == "AIR":
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"空中单位 {unit_id} 不支持陆地 MOVE_STEP",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )
            if dist != 1 or target_x < 0 or target_y < 0:
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"MOVE_STEP 目标 ({target_x},{target_y}) 非合法相邻格 (dist={dist})",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )
            blocking_friendly = self._is_coord_occupied_by_friendly(
                target_x, target_y, exclude_unit_id=unit_id
            )
            if blocking_friendly is not None:
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=(
                        f"PATH_BLOCKED_1UPT: 目标格 ({target_x},{target_y}) 已被友军 "
                        f"{blocking_friendly.unit_id} 占用"
                    ),
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )
            blocking_enemy = self._find_any_truth_enemy_at(target_x, target_y)
            if blocking_enemy is not None:
                self._revealed_coords.add((target_x, target_y))
                _, newly_revealed = self._refresh_visibility()
                spotted = (
                    [blocking_enemy.model_copy(deep=True)]
                    if blocking_enemy.enemy_id not in baseline_enemies
                    else []
                )
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"目标格 ({target_x},{target_y}) 存在敌军阻挡",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(
                        newly_revealed_tiles_count=newly_revealed,
                        newly_spotted_enemies=spotted,
                        newly_spotted_count=len(spotted),
                    ),
                )
            blocking_enemy_city = next(
                (c for c in self._enemy_cities.values() if (c.x, c.y) == (target_x, target_y)),
                None,
            )
            if blocking_enemy_city is not None:
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"目标格 ({target_x},{target_y}) 存在敌方城市 {blocking_enemy_city.name} 阻挡",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )

            unit.x = target_x
            unit.y = target_y
            unit.is_fortified = False
            self._unit_setup_state[unit_id] = False
            unit.moves_left = max(0.0, round(unit.moves_left - 1.0, 2))
            unit.can_act = unit.moves_left > 0

        elif action_type in ("RANGE_ATTACK", "AIR_STRIKE"):
            if action_type == "AIR_STRIKE" and unit.domain != "AIR":
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"单位 {unit_id} (domain={unit.domain}) 无法执行 AIR_STRIKE",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )
            if action_type == "RANGE_ATTACK" and (unit.domain == "AIR" or unit.ranged_str <= 0):
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"单位 {unit_id} 不具备陆海远程攻击能力",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )
            if dist < 1 or dist > unit.range:
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"目标 ({target_x},{target_y}) 超出射程 (dist={dist}, range={unit.range})",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )

            # M2-R02：仅允许攻击当前实时可见集内的敌军或敌城，绝不侧信道探测迷雾
            target_enemy = self._find_visible_enemy_at(target_x, target_y)
            target_city = self._find_visible_enemy_city_at(target_x, target_y) if target_enemy is None else None

            if target_enemy is None and target_city is None:
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"目标格 ({target_x},{target_y}) 在当前视野内无有效攻击目标",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )

            atk_str = unit.ranged_str if unit.ranged_str > 0 else unit.combat_str
            if target_enemy is not None:
                allowed, err_msg, declared_id = self._check_war_guard(
                    owner_id=target_enemy.owner_id,
                    owner_name=target_enemy.owner_name,
                    is_barbarian=target_enemy.is_barbarian,
                    allow_declare_war=allow_declare_war,
                )
                if not allowed:
                    return ActionExecutionResultDTO(
                        executed=False,
                        error_reason=err_msg,
                        action_type=action_type,
                        target_x=target_x,
                        target_y=target_y,
                        unit_after=unit.model_copy(deep=True),
                        delta_observation=DeltaObservationDTO(),
                    )
                if declared_id is not None:
                    war_declared = True
                    declared_player_id = declared_id

                dmg = max(12, int(round(24 + (atk_str - target_enemy.combat_str) * 0.7)))
                target_enemy.hp = max(0, target_enemy.hp - dmg)
                if target_enemy.hp == 0:
                    target_enemy.enemy_killed = True
                target_enemy_after = target_enemy.model_copy(deep=True)
            else:
                assert target_city is not None
                allowed, err_msg, declared_id = self._check_war_guard(
                    owner_id=target_city.owner_id,
                    owner_name=target_city.owner_name,
                    is_barbarian=False,
                    allow_declare_war=allow_declare_war,
                )
                if not allowed:
                    return ActionExecutionResultDTO(
                        executed=False,
                        error_reason=err_msg,
                        action_type=action_type,
                        target_x=target_x,
                        target_y=target_y,
                        unit_after=unit.model_copy(deep=True),
                        delta_observation=DeltaObservationDTO(),
                    )
                if declared_id is not None:
                    war_declared = True
                    declared_player_id = declared_id

                dmg = max(12, int(round(20 + (atk_str - 10) * 0.7)))
                target_city.hp = max(1, target_city.hp - dmg)
                target_city_after = TargetCityAfterDTO(
                    city_id=target_city.city_id,
                    owner_id=target_city.owner_id if target_city.owner_id is not None else 0,
                    name=target_city.name,
                    x=target_city.x,
                    y=target_city.y,
                    hp=target_city.hp,
                    max_hp=200,
                    captured=False,
                    destroyed=False,
                )

            unit.is_fortified = False
            unit.moves_left = 0.0
            unit.can_act = False

        elif action_type == "MELEE_ATTACK":
            if unit.domain == "AIR" or unit.combat_str <= 0:
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"单位 {unit_id} 不具备近战攻击能力",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )
            if dist != 1:
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"近战攻击目标 ({target_x},{target_y}) 非相邻格 (dist={dist})",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )

            target_enemy = self._find_visible_enemy_at(target_x, target_y)
            target_city = self._find_visible_enemy_city_at(target_x, target_y) if target_enemy is None else None
            if target_enemy is None and target_city is None:
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"目标格 ({target_x},{target_y}) 在当前视野内无近战目标",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )

            if target_enemy is not None:
                allowed, err_msg, declared_id = self._check_war_guard(
                    owner_id=target_enemy.owner_id,
                    owner_name=target_enemy.owner_name,
                    is_barbarian=target_enemy.is_barbarian,
                    allow_declare_war=allow_declare_war,
                )
                if not allowed:
                    return ActionExecutionResultDTO(
                        executed=False,
                        error_reason=err_msg,
                        action_type=action_type,
                        target_x=target_x,
                        target_y=target_y,
                        unit_after=unit.model_copy(deep=True),
                        delta_observation=DeltaObservationDTO(),
                    )
                if declared_id is not None:
                    war_declared = True
                    declared_player_id = declared_id

                dealt = max(20, int(round(30 + (unit.combat_str - target_enemy.combat_str) * 2.2)))
                recoil = max(3, int(round(12 - (unit.combat_str - target_enemy.combat_str) * 1.1)))
                target_enemy.hp = max(0, target_enemy.hp - dealt)
                unit.hp = max(1, unit.hp - recoil)
                if target_enemy.hp == 0:
                    target_enemy.enemy_killed = True
                    unit.x = target_x
                    unit.y = target_y
                target_enemy_after = target_enemy.model_copy(deep=True)
            else:
                assert target_city is not None
                allowed, err_msg, declared_id = self._check_war_guard(
                    owner_id=target_city.owner_id,
                    owner_name=target_city.owner_name,
                    is_barbarian=False,
                    allow_declare_war=allow_declare_war,
                )
                if not allowed:
                    return ActionExecutionResultDTO(
                        executed=False,
                        error_reason=err_msg,
                        action_type=action_type,
                        target_x=target_x,
                        target_y=target_y,
                        unit_after=unit.model_copy(deep=True),
                        delta_observation=DeltaObservationDTO(),
                    )
                if declared_id is not None:
                    war_declared = True
                    declared_player_id = declared_id

                dealt = max(25, int(round(32 + (unit.combat_str - 10) * 2.0)))
                recoil = max(5, int(round(18 - (unit.combat_str - 10) * 0.8)))
                target_city.hp = max(0, target_city.hp - dealt)
                unit.hp = max(1, unit.hp - recoil)
                captured = target_city.hp == 0
                orig_owner_id = target_city.owner_id if target_city.owner_id is not None else 0
                if captured:
                    del self._enemy_cities[target_city.city_id]
                    new_cid = max([0, *self._our_cities.keys()]) + 1
                    self._our_cities[new_cid] = CitySummaryDTO(
                        city_id=new_cid,
                        name=target_city.name,
                        x=target_city.x,
                        y=target_city.y,
                        pop=max(1, (target_city.pop or 2) // 2),
                        hp=100,
                        max_hp=200,
                        current_production="",
                        turns_left=-1,
                        can_range_strike=True,
                        yields=None,
                    )
                    unit.x = target_x
                    unit.y = target_y
                target_city_after = TargetCityAfterDTO(
                    city_id=target_city.city_id,
                    owner_id=self._active_player_id if captured else orig_owner_id,
                    name=target_city.name,
                    x=target_city.x,
                    y=target_city.y,
                    hp=target_city.hp,
                    max_hp=200,
                    captured=captured,
                    destroyed=False,
                )

            unit.is_fortified = False
            self._unit_setup_state[unit_id] = False
            unit.moves_left = 0.0
            unit.can_act = False

        elif action_type == "SETUP_FOR_RANGED":
            if unit.domain == "AIR" or unit.ranged_str <= 0:
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"单位 {unit_id} 不需要或不支持 SETUP_FOR_RANGED",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )
            if self._unit_setup_state.get(unit_id, False):
                return ActionExecutionResultDTO(
                    executed=False,
                    error_reason=f"单位 {unit_id} 已处于远程架设状态",
                    action_type=action_type,
                    target_x=target_x,
                    target_y=target_y,
                    unit_after=unit.model_copy(deep=True),
                    delta_observation=DeltaObservationDTO(),
                )
            self._unit_setup_state[unit_id] = True
            unit.is_fortified = False
            unit.moves_left = max(0.0, round(unit.moves_left - 1.0, 2))
            unit.can_act = unit.moves_left > 0

        else:
            # FORTIFY / HEAL / SKIP_TURN
            if action_type == "FORTIFY":
                unit.is_fortified = True
            elif action_type == "HEAL":
                unit.is_fortified = False
                unit.hp = min(unit.max_hp, unit.hp + 10)
            else:
                unit.is_fortified = False
                self._unit_skipped_this_turn.add(unit_id)
            unit.moves_left = 0.0
            unit.can_act = False

        _, newly_revealed_tiles = self._refresh_visibility()
        after_enemies = self._get_currently_visible_enemies()
        newly_spotted = [
            enemy_dto
            for eid, enemy_dto in after_enemies.items()
            if eid not in baseline_enemies
        ]

        return ActionExecutionResultDTO(
            executed=True,
            action_type=action_type,
            target_x=target_x,
            target_y=target_y,
            unit_died=(unit.hp <= 0),
            unit_after=unit.model_copy(deep=True),
            war_declared=war_declared,
            war_declared_target_player_id=declared_player_id,
            war_declared_target_team_id=declared_player_id,
            delta_observation=DeltaObservationDTO(
                newly_revealed_tiles_count=newly_revealed_tiles,
                newly_spotted_enemies=newly_spotted,
                newly_spotted_count=len(newly_spotted),
                target_enemy_after=target_enemy_after,
                target_city_after=target_city_after,
            ),
        )

    def execute_city_attack(
        self,
        city_id: int,
        target_x: int,
        target_y: int,
        allow_declare_war: bool = False,
    ) -> CityAttackResultDTO:
        """执行己方城市城防远程炮击（射程 1~2，严格遵守迷雾隔离与中立宣战守卫）。"""
        city = self._our_cities.get(city_id)
        if city is None:
            return CityAttackResultDTO(
                executed=False,
                error_reason=f"己方城市 {city_id} 不存在",
                city_id=city_id,
                target_x=target_x,
                target_y=target_y,
                delta_observation=DeltaObservationDTO(),
            )

        if not city.can_range_strike:
            return CityAttackResultDTO(
                executed=False,
                error_reason=f"城市 {city.name} (city_id={city_id}) 本回合已消耗城防炮击次数或不可炮击",
                city_id=city_id,
                city_after=city.model_copy(deep=True),
                target_x=target_x,
                target_y=target_y,
                delta_observation=DeltaObservationDTO(),
            )

        dist = hex_distance(city.x, city.y, target_x, target_y)
        if dist < 1 or dist > 2:
            return CityAttackResultDTO(
                executed=False,
                error_reason=f"目标 ({target_x},{target_y}) 超出城市 {city.name} 炮击射程 (dist={dist})",
                city_id=city_id,
                city_after=city.model_copy(deep=True),
                target_x=target_x,
                target_y=target_y,
                delta_observation=DeltaObservationDTO(),
            )

        target_enemy = self._find_visible_enemy_at(target_x, target_y)
        if target_enemy is None:
            return CityAttackResultDTO(
                executed=False,
                error_reason=f"目标格 ({target_x},{target_y}) 在当前视野内无敌军可供城防炮击",
                city_id=city_id,
                city_after=city.model_copy(deep=True),
                target_x=target_x,
                target_y=target_y,
                delta_observation=DeltaObservationDTO(),
            )

        allowed, err_msg, declared_id = self._check_war_guard(
            owner_id=target_enemy.owner_id,
            owner_name=target_enemy.owner_name,
            is_barbarian=target_enemy.is_barbarian,
            allow_declare_war=allow_declare_war,
        )
        if not allowed:
            return CityAttackResultDTO(
                executed=False,
                error_reason=err_msg,
                city_id=city_id,
                city_after=city.model_copy(deep=True),
                target_x=target_x,
                target_y=target_y,
                delta_observation=DeltaObservationDTO(),
            )

        baseline_enemies = self._get_currently_visible_enemies()
        detail = self._city_details.get(city_id)
        city_combat_str = detail.city.combat_str if detail is not None else max(10, 8 + city.pop)
        dmg = max(15, int(round(26 + (city_combat_str - target_enemy.combat_str) * 0.8)))

        target_enemy.hp = max(0, target_enemy.hp - dmg)
        if target_enemy.hp == 0:
            target_enemy.enemy_killed = True
        city.can_range_strike = False

        _, newly_revealed_tiles = self._refresh_visibility()
        after_enemies = self._get_currently_visible_enemies()
        newly_spotted = [
            enemy_dto
            for eid, enemy_dto in after_enemies.items()
            if eid not in baseline_enemies
        ]

        return CityAttackResultDTO(
            executed=True,
            city_id=city_id,
            city_after=city.model_copy(deep=True),
            target_x=target_x,
            target_y=target_y,
            war_declared=(declared_id is not None),
            war_declared_target_player_id=declared_id,
            war_declared_target_team_id=declared_id,
            delta_observation=DeltaObservationDTO(
                newly_revealed_tiles_count=newly_revealed_tiles,
                newly_spotted_enemies=newly_spotted,
                newly_spotted_count=len(newly_spotted),
                target_enemy_after=target_enemy.model_copy(deep=True),
            ),
        )

    # -----------------------------------------------------------------------
    # 内政、硬阻塞写动作与跨回合推演辅助方法（WP3）
    # -----------------------------------------------------------------------

    def _recompute_policy_can_adopt(self) -> None:
        """按当前文化储量、免费政策与禁用标记重算政策与分支的可采纳状态。"""
        opts = self._policy_options
        can_adopt = (not opts.policies_disabled) and (
            opts.free_policies > 0
            or (opts.next_policy_cost > 0 and opts.culture >= opts.next_policy_cost)
        )
        opts.can_adopt_now = can_adopt
        for branch in opts.policy_branches:
            branch.can_unlock_now = (
                not branch.unlocked
                and not branch.blocked
                and branch.era_met
                and can_adopt
            )

    def _find_spawn_coord_for_city(self, city: CitySummaryDTO) -> tuple[int, int] | None:
        """为新购单位寻找城市落点：优先城格本身，若被占则取首个可用相邻空地。"""
        if self._is_coord_occupied_by_friendly(city.x, city.y) is None:
            return (city.x, city.y)
        enemy_city_coords = {(ec.x, ec.y) for ec in self._enemy_cities.values()}
        for nx, ny in hex_neighbors(city.x, city.y):
            if nx < 0 or ny < 0:
                continue
            if self._is_coord_occupied_by_friendly(nx, ny) is not None:
                continue
            if self._find_any_truth_enemy_at(nx, ny) is not None:
                continue
            if (nx, ny) in enemy_city_coords:
                continue
            return (nx, ny)
        return None

    # -----------------------------------------------------------------------
    # 6 项内政与硬阻塞写动作（D-02：顶层非法参数抛 LuaRpcError，业务失败返回 ResultDTO）
    # -----------------------------------------------------------------------

    def purchase_city_item(
        self,
        city_id: int,
        item_category: ItemCategoryLiteral,
        item: str | int,
        yield_type: YieldTypeLiteral = "GOLD",
    ) -> PurchaseItemResultDTO:
        """在指定己方城市使用金币或信仰购买建筑或单位。

        异常：
            LuaRpcError: `item_category`、`yield_type` 或 `item` 顶层类型/枚举非法时抛 `code='INVALID_PARAMS'`。
        """
        if (
            item_category not in _VALID_ITEM_CATEGORIES
            or yield_type not in _VALID_YIELD_TYPES
            or isinstance(item, bool)
            or not isinstance(item, (str, int))
            or (isinstance(item, str) and not item.strip())
        ):
            raise LuaRpcError(
                f"购买参数非法：item_category={item_category!r}, item={item!r}, yield_type={yield_type!r}",
                code="INVALID_PARAMS",
                details={
                    "item_category": item_category,
                    "item": item,
                    "yield_type": yield_type,
                },
            )

        gold_before = self._economy.gold
        faith_before = self._economy.faith_total
        item_label = item.strip() if isinstance(item, str) else str(item)

        city = self._our_cities.get(city_id)
        if city is None:
            return PurchaseItemResultDTO(
                purchased=False,
                error_reason=f"己方城市 {city_id} 不存在",
                city_id=city_id,
                item_category=item_category,
                item_type=item_label,
                yield_type=yield_type,
                gold_before=gold_before,
                gold_after=gold_before,
                faith_before=faith_before,
                faith_after=faith_before,
            )

        detail = self._city_details.get(city_id)
        if detail is None:
            detail = self._build_default_city_detail(city)
            self._city_details[city_id] = detail

        def _fail(reason: str, *, item_type: str = item_label, expected_cost: int = 0) -> PurchaseItemResultDTO:
            return PurchaseItemResultDTO(
                purchased=False,
                error_reason=reason,
                city_id=city_id,
                item_category=item_category,
                item_type=item_type,
                yield_type=yield_type,
                expected_cost=expected_cost,
                cost_paid=0,
                gold_before=gold_before,
                gold_after=self._economy.gold,
                faith_before=faith_before,
                faith_after=self._economy.faith_total,
                city_summary_after=city.model_copy(deep=True),
            )

        if item_category == "BUILDING":
            matched_b: PurchasableBuildingDTO | None = None
            for b in detail.purchasable_buildings:
                if (isinstance(item, int) and b.building_id == item) or (
                    isinstance(item, str) and b.building_type == item.strip()
                ):
                    matched_b = b
                    break
            if matched_b is None:
                return _fail(f"建筑 {item!r} 不在城市 {city.name} 可购买清单中")

            cost = matched_b.gold_cost if yield_type == "GOLD" else matched_b.faith_cost
            if cost <= 0:
                return _fail(
                    f"建筑 {matched_b.building_type} 不支持使用 {yield_type} 购买",
                    item_type=matched_b.building_type,
                    expected_cost=0,
                )
            balance = gold_before if yield_type == "GOLD" else faith_before
            if balance < cost:
                return _fail(
                    f"{yield_type} 余额不足（需要 {cost}，当前 {balance}）",
                    item_type=matched_b.building_type,
                    expected_cost=cost,
                )

            if yield_type == "GOLD":
                self._economy.gold -= cost
            else:
                self._economy.faith_total -= cost

            detail.built_buildings.append(
                BuiltBuildingDTO(
                    building_id=matched_b.building_id,
                    building_type=matched_b.building_type,
                    name=matched_b.name,
                    count=1,
                )
            )
            detail.purchasable_buildings = [
                b for b in detail.purchasable_buildings if b.building_id != matched_b.building_id
            ]
            return PurchaseItemResultDTO(
                purchased=True,
                city_id=city_id,
                item_category="BUILDING",
                item_type=matched_b.building_type,
                yield_type=yield_type,
                expected_cost=cost,
                cost_paid=cost,
                gold_before=gold_before,
                gold_after=self._economy.gold,
                faith_before=faith_before,
                faith_after=self._economy.faith_total,
                spawned_unit_id=None,
                city_summary_after=city.model_copy(deep=True),
            )

        matched_u: PurchasableUnitDTO | None = None
        for u in detail.purchasable_units:
            if (isinstance(item, int) and u.unit_type_id == item) or (
                isinstance(item, str) and u.unit_type == item.strip()
            ):
                matched_u = u
                break
        if matched_u is None:
            return _fail(f"单位 {item!r} 不在城市 {city.name} 可购买清单中")

        cost = matched_u.gold_cost if yield_type == "GOLD" else matched_u.faith_cost
        if cost <= 0:
            return _fail(
                f"单位 {matched_u.unit_type} 不支持使用 {yield_type} 购买",
                item_type=matched_u.unit_type,
                expected_cost=0,
            )
        balance = gold_before if yield_type == "GOLD" else faith_before
        if balance < cost:
            return _fail(
                f"{yield_type} 余额不足（需要 {cost}，当前 {balance}）",
                item_type=matched_u.unit_type,
                expected_cost=cost,
            )

        spawn_coord = self._find_spawn_coord_for_city(city)
        if spawn_coord is None:
            return _fail(
                f"城市 {city.name} 城格及相邻格均无空位部署新单位",
                item_type=matched_u.unit_type,
                expected_cost=cost,
            )

        if yield_type == "GOLD":
            self._economy.gold -= cost
        else:
            self._economy.faith_total -= cost

        spawned_id = self._next_spawn_unit_id
        self._next_spawn_unit_id += 1
        domain, max_moves, combat_str, ranged_str, rng = _UNIT_TEMPLATE_STATS.get(
            matched_u.unit_type, ("LAND", 2.0, 8, 0, 0)
        )
        new_unit = UnitSummaryDTO(
            unit_id=spawned_id,
            name=matched_u.name,
            unit_type=matched_u.unit_type,
            domain=domain,
            x=spawn_coord[0],
            y=spawn_coord[1],
            hp=100,
            max_hp=100,
            moves_left=0.0,
            max_moves=max_moves,
            combat_str=combat_str,
            ranged_str=ranged_str,
            range=rng,
            is_fortified=False,
            can_act=False,
        )
        self._our_units[spawned_id] = new_unit
        self._unit_promotions[spawned_id] = self._build_default_unit_promotions(new_unit)
        self._refresh_visibility()

        return PurchaseItemResultDTO(
            purchased=True,
            city_id=city_id,
            item_category="UNIT",
            item_type=matched_u.unit_type,
            yield_type=yield_type,
            expected_cost=cost,
            cost_paid=cost,
            gold_before=gold_before,
            gold_after=self._economy.gold,
            faith_before=faith_before,
            faith_after=self._economy.faith_total,
            spawned_unit_id=spawned_id,
            city_summary_after=city.model_copy(deep=True),
        )

    def purchase_city_plot(
        self,
        city_id: int,
        target_x: int,
        target_y: int,
    ) -> PurchasePlotResultDTO:
        """为指定己方城市购买周边可购领土地块并同步并入已探索领土集合。"""
        if (
            isinstance(target_x, bool)
            or not isinstance(target_x, int)
            or isinstance(target_y, bool)
            or not isinstance(target_y, int)
        ):
            raise LuaRpcError(
                f"地块坐标参数非法：target_x={target_x!r}, target_y={target_y!r}",
                code="INVALID_PARAMS",
                details={"target_x": target_x, "target_y": target_y},
            )

        gold_before = self._economy.gold
        city = self._our_cities.get(city_id)
        if city is None:
            return PurchasePlotResultDTO(
                purchased=False,
                error_reason=f"己方城市 {city_id} 不存在",
                city_id=city_id,
                x=target_x,
                y=target_y,
                gold_before=gold_before,
                gold_after=gold_before,
            )

        detail = self._city_details.get(city_id)
        if detail is None:
            detail = self._build_default_city_detail(city)
            self._city_details[city_id] = detail

        matched_plot: PurchasablePlotDTO | None = None
        for plot in detail.purchasable_plots:
            if (plot.x, plot.y) == (target_x, target_y):
                matched_plot = plot
                break

        if matched_plot is None:
            return PurchasePlotResultDTO(
                purchased=False,
                error_reason=f"地块 ({target_x},{target_y}) 不在城市 {city.name} 可购买清单中",
                city_id=city_id,
                x=target_x,
                y=target_y,
                gold_before=gold_before,
                gold_after=gold_before,
            )

        if gold_before < matched_plot.gold_cost:
            return PurchasePlotResultDTO(
                purchased=False,
                error_reason=f"金币不足（需要 {matched_plot.gold_cost}，当前 {gold_before}）",
                city_id=city_id,
                x=target_x,
                y=target_y,
                expected_cost=matched_plot.gold_cost,
                cost_paid=0,
                gold_before=gold_before,
                gold_after=gold_before,
            )

        self._economy.gold -= matched_plot.gold_cost
        detail.purchasable_plots = [
            p for p in detail.purchasable_plots if (p.x, p.y) != (target_x, target_y)
        ]

        coord = (target_x, target_y)
        self._revealed_coords.add(coord)
        existing_tile = dict(self._map_tiles.get(coord, {}))
        existing_tile.update(
            {
                "x": target_x,
                "y": target_y,
                "terrain": matched_plot.terrain,
                "feature": matched_plot.feature,
                "is_hills": matched_plot.is_hills,
                "has_river": bool(existing_tile.get("has_river", False)),
                "resource_type": matched_plot.resource_type,
                "owner_id": self._active_player_id,
                "initially_revealed": True,
            }
        )
        self._map_tiles[coord] = existing_tile

        return PurchasePlotResultDTO(
            purchased=True,
            city_id=city_id,
            x=target_x,
            y=target_y,
            expected_cost=matched_plot.gold_cost,
            cost_paid=matched_plot.gold_cost,
            gold_before=gold_before,
            gold_after=self._economy.gold,
            new_owner_id=self._active_player_id,
        )

    def set_city_production(
        self,
        city_id: int,
        order_category: OrderCategoryLiteral,
        item: str | int,
        clear_queue: bool = True,
    ) -> SetProductionResultDTO:
        """设置或追加指定己方城市的生产项目，并同步刷新回合结束阻塞状态。

        异常：
            LuaRpcError: `order_category` 非法或 `item` 为空/布尔值时抛 `code='INVALID_PARAMS'`。
        """
        if (
            order_category not in _VALID_ORDER_CATEGORIES
            or isinstance(item, bool)
            or not isinstance(item, (str, int))
            or (isinstance(item, str) and not item.strip())
        ):
            raise LuaRpcError(
                f"生产指令参数非法：order_category={order_category!r}, item={item!r}",
                code="INVALID_PARAMS",
                details={"order_category": order_category, "item": item},
            )

        item_label = item.strip() if isinstance(item, str) else f"{order_category}_{item}"
        city = self._our_cities.get(city_id)
        if city is None:
            return SetProductionResultDTO(
                executed=False,
                error_reason=f"己方城市 {city_id} 不存在",
                city_id=city_id,
                order_category=order_category,
                item_type=item_label,
                clear_queue=clear_queue,
            )

        detail = self._city_details.get(city_id)
        if detail is None:
            detail = self._build_default_city_detail(city)
            self._city_details[city_id] = detail

        resolved_type = item_label
        matched_gold_cost = 0
        if isinstance(item, int):
            for b in detail.purchasable_buildings:
                if b.building_id == item:
                    resolved_type = b.building_type
                    matched_gold_cost = b.gold_cost
                    break
            else:
                for b_built in detail.built_buildings:
                    if b_built.building_id == item:
                        resolved_type = b_built.building_type
                        break
                else:
                    for u in detail.purchasable_units:
                        if u.unit_type_id == item:
                            resolved_type = u.unit_type
                            matched_gold_cost = u.gold_cost
                            break
        else:
            for b in detail.purchasable_buildings:
                if b.building_type == resolved_type:
                    matched_gold_cost = b.gold_cost
                    break
            if matched_gold_cost == 0:
                for u in detail.purchasable_units:
                    if u.unit_type == resolved_type:
                        matched_gold_cost = u.gold_cost
                        break

        if order_category == "PROCESS":
            new_turns_left = -1
        else:
            prod_per_turn = max(1, detail.yields.production)
            prod_cost = max(40, matched_gold_cost // 4) if matched_gold_cost > 0 else 60
            new_turns_left = max(1, (prod_cost + prod_per_turn - 1) // prod_per_turn)

        if clear_queue or city.current_production in ("", "NONE"):
            city.current_production = resolved_type
            city.turns_left = new_turns_left
            detail.production_state.current_item = resolved_type
            detail.production_state.turns_left = new_turns_left
            detail.production_state.order_queue_length = 1
        else:
            detail.production_state.order_queue_length = max(
                1, detail.production_state.order_queue_length
            ) + 1

        return SetProductionResultDTO(
            executed=True,
            city_id=city_id,
            order_category=order_category,
            item_type=resolved_type,
            clear_queue=clear_queue,
            current_production=city.current_production,
            turns_left=city.turns_left,
            order_queue_length=detail.production_state.order_queue_length,
        )

    def set_research_tech(self, tech: str | int) -> SetResearchResultDTO:
        """切换当前正在研究的科技，或在免费科技待选状态下立即完成指定科技。

        异常：
            LuaRpcError: `tech` 为空字符串或非 `str | int` 时抛 `code='INVALID_PARAMS'`。
        """
        if (
            isinstance(tech, bool)
            or not isinstance(tech, (str, int))
            or (isinstance(tech, str) and not tech.strip())
        ):
            raise LuaRpcError(
                f"科研参数非法：{tech!r}",
                code="INVALID_PARAMS",
                details={"tech": tech},
            )

        ro = self._research_options
        free_before = ro.free_techs_available
        curr_id = ro.current_research.tech_id if ro.current_research is not None else None
        curr_type = ro.current_research.tech_type if ro.current_research is not None else None
        tech_label = tech.strip() if isinstance(tech, str) else str(tech)

        if ro.science_disabled:
            return SetResearchResultDTO(
                executed=False,
                error_reason="当前游戏已禁用科研系统",
                tech_type=tech_label,
                current_research_id=curr_id,
                current_research_type=curr_type,
                free_techs_before=free_before,
                free_techs_after=free_before,
            )

        matched = None
        for candidate in ro.available_techs:
            if (isinstance(tech, int) and candidate.tech_id == tech) or (
                isinstance(tech, str) and candidate.tech_type == tech.strip()
            ):
                matched = candidate
                break

        if matched is None:
            return SetResearchResultDTO(
                executed=False,
                error_reason=f"科技 {tech!r} 不在当前可选科研清单中",
                tech_type=tech_label,
                current_research_id=curr_id,
                current_research_type=curr_type,
                free_techs_before=free_before,
                free_techs_after=free_before,
            )

        if ro.is_free_tech_pending and free_before > 0:
            if matched.tech_type not in ro.researched_techs:
                ro.researched_techs.append(matched.tech_type)
            ro.available_techs = [t for t in ro.available_techs if t.tech_id != matched.tech_id]
            ro.free_techs_available = free_before - 1
            ro.is_free_tech_pending = ro.free_techs_available > 0
            if ro.current_research is not None and ro.current_research.tech_id == matched.tech_id:
                ro.current_research = None
            return SetResearchResultDTO(
                executed=True,
                tech_id=matched.tech_id,
                tech_type=matched.tech_type,
                is_free_tech=True,
                current_research_id=(
                    ro.current_research.tech_id if ro.current_research is not None else None
                ),
                current_research_type=(
                    ro.current_research.tech_type if ro.current_research is not None else None
                ),
                free_techs_before=free_before,
                free_techs_after=ro.free_techs_available,
                turns_left=0,
            )

        spt = max(1, self._economy.science_per_turn)
        chosen = None
        for candidate in ro.available_techs:
            candidate.is_current = candidate.tech_id == matched.tech_id
            if candidate.is_current:
                remaining = max(0, candidate.cost - candidate.progress)
                candidate.turns_left = 0 if remaining == 0 else max(1, (remaining + spt - 1) // spt)
                chosen = candidate.model_copy(deep=True)

        assert chosen is not None
        ro.current_research = chosen
        return SetResearchResultDTO(
            executed=True,
            tech_id=chosen.tech_id,
            tech_type=chosen.tech_type,
            is_free_tech=False,
            current_research_id=chosen.tech_id,
            current_research_type=chosen.tech_type,
            free_techs_before=free_before,
            free_techs_after=free_before,
            turns_left=chosen.turns_left,
        )

    def adopt_policy(
        self,
        target: str | int,
        target_category: PolicyTargetCategoryLiteral = "POLICY",
    ) -> AdoptPolicyResultDTO:
        """开启社会政策分支或采纳具体政策（优先消耗免费政策，否则消耗文化并上调下次成本）。

        异常：
            LuaRpcError: `target_category` 或 `target` 顶层参数非法时抛 `code='INVALID_PARAMS'`。
        """
        if (
            target_category not in _VALID_POLICY_CATEGORIES
            or isinstance(target, bool)
            or not isinstance(target, (str, int))
            or (isinstance(target, str) and not target.strip())
        ):
            raise LuaRpcError(
                f"政策参数非法：target_category={target_category!r}, target={target!r}",
                code="INVALID_PARAMS",
                details={"target_category": target_category, "target": target},
            )

        opts = self._policy_options
        culture_before = opts.culture
        free_before = opts.free_policies
        target_label = target.strip() if isinstance(target, str) else str(target)

        def _fail(reason: str, *, target_id: int | None = None, target_type: str = target_label) -> AdoptPolicyResultDTO:
            return AdoptPolicyResultDTO(
                adopted=False,
                error_reason=reason,
                target_category=target_category,
                target_id=target_id,
                target_type=target_type,
                culture_before=culture_before,
                culture_after=opts.culture,
                free_policies_before=free_before,
                free_policies_after=opts.free_policies,
                next_policy_cost_after=opts.next_policy_cost,
            )

        if opts.policies_disabled:
            return _fail("当前游戏已禁用社会政策系统")

        has_budget = opts.can_adopt_now or opts.free_policies > 0 or (
            opts.next_policy_cost > 0 and opts.culture >= opts.next_policy_cost
        )
        if not has_budget:
            return _fail(
                f"文化点数或免费政策不足（当前文化 {opts.culture}，下一政策需求 {opts.next_policy_cost}）"
            )

        if target_category == "BRANCH":
            matched_branch = None
            for b in opts.unlockable_branches:
                if (isinstance(target, int) and b.branch_id == target) or (
                    isinstance(target, str) and b.branch_type == target.strip()
                ):
                    matched_branch = b
                    break
            if matched_branch is None:
                return _fail(f"政策分支 {target!r} 不在可开启清单中")

            if opts.free_policies > 0:
                opts.free_policies -= 1
            else:
                opts.culture = max(0, opts.culture - opts.next_policy_cost)
                opts.next_policy_cost += _POLICY_COST_INCREMENT

            for pb in opts.policy_branches:
                if pb.branch_id == matched_branch.branch_id or pb.branch_type == matched_branch.branch_type:
                    pb.unlocked = True
                    pb.can_unlock_now = False
            opts.unlockable_branches = [
                b for b in opts.unlockable_branches if b.branch_id != matched_branch.branch_id
            ]
            opener_policy = matched_branch.branch_type.replace("POLICY_BRANCH_", "POLICY_")
            if opener_policy not in opts.adopted_policies:
                opts.adopted_policies.append(opener_policy)
            self._recompute_policy_can_adopt()

            return AdoptPolicyResultDTO(
                adopted=True,
                target_category="BRANCH",
                target_id=matched_branch.branch_id,
                target_type=matched_branch.branch_type,
                culture_before=culture_before,
                culture_after=opts.culture,
                free_policies_before=free_before,
                free_policies_after=opts.free_policies,
                next_policy_cost_after=opts.next_policy_cost,
            )

        matched_policy = None
        for p in opts.adoptable_policies:
            if (isinstance(target, int) and p.policy_id == target) or (
                isinstance(target, str) and p.policy_type == target.strip()
            ):
                matched_policy = p
                break
        if matched_policy is None:
            return _fail(f"社会政策 {target!r} 不在可采纳清单中")

        if opts.free_policies > 0:
            opts.free_policies -= 1
        else:
            opts.culture = max(0, opts.culture - opts.next_policy_cost)
            opts.next_policy_cost += _POLICY_COST_INCREMENT

        opts.adoptable_policies = [
            p for p in opts.adoptable_policies if p.policy_id != matched_policy.policy_id
        ]
        if matched_policy.policy_type not in opts.adopted_policies:
            opts.adopted_policies.append(matched_policy.policy_type)
        self._recompute_policy_can_adopt()

        return AdoptPolicyResultDTO(
            adopted=True,
            target_category="POLICY",
            target_id=matched_policy.policy_id,
            target_type=matched_policy.policy_type,
            culture_before=culture_before,
            culture_after=opts.culture,
            free_policies_before=free_before,
            free_policies_after=opts.free_policies,
            next_policy_cost_after=opts.next_policy_cost,
        )

    def promote_unit(self, unit_id: int, promotion: str | int) -> PromoteUnitResultDTO:
        """为指定存活单位执行常规晋升或立即治疗（`PROMOTION_INSTA_HEAL`）。

        异常：
            LuaRpcError: `promotion` 顶层类型/非空校验失败时抛 `code='INVALID_PARAMS'`。
        """
        if (
            isinstance(promotion, bool)
            or not isinstance(promotion, (str, int))
            or (isinstance(promotion, str) and not promotion.strip())
        ):
            raise LuaRpcError(
                f"晋升参数非法：{promotion!r}",
                code="INVALID_PARAMS",
                details={"promotion": promotion},
            )

        promo_label = promotion.strip() if isinstance(promotion, str) else str(promotion)
        unit = self._our_units.get(unit_id)
        if unit is None or unit.hp <= 0:
            return PromoteUnitResultDTO(
                promoted=False,
                error_reason=f"己方单位 {unit_id} 不存在或已阵亡",
                unit_id=unit_id,
                promotion_type=promo_label,
                unit_after=(unit.model_copy(deep=True) if unit is not None else None),
            )

        promo_state = self._unit_promotions.get(unit_id)
        if (
            promo_state is None
            or not promo_state.is_promotion_ready
            or not promo_state.available_promotions
        ):
            lvl = promo_state.level if promo_state is not None else 1
            return PromoteUnitResultDTO(
                promoted=False,
                error_reason=f"单位 {unit.name} (unit_id={unit_id}) 当前没有待选择的晋升",
                unit_id=unit_id,
                promotion_type=promo_label,
                level_before=lvl,
                level_after=lvl,
                is_promotion_ready_after=False,
                unit_after=unit.model_copy(deep=True),
            )

        matched = None
        for opt in promo_state.available_promotions:
            if (isinstance(promotion, int) and opt.promotion_id == promotion) or (
                isinstance(promotion, str) and opt.promotion_type == promotion.strip()
            ):
                matched = opt
                break

        if matched is None:
            return PromoteUnitResultDTO(
                promoted=False,
                error_reason=f"晋升 {promotion!r} 不在单位 {unit.name} 的可选晋升清单中",
                unit_id=unit_id,
                promotion_type=promo_label,
                level_before=promo_state.level,
                level_after=promo_state.level,
                is_promotion_ready_after=promo_state.is_promotion_ready,
                unit_after=unit.model_copy(deep=True),
            )

        level_before = promo_state.level
        if matched.is_insta_heal:
            unit.hp = min(unit.max_hp, unit.hp + 50)
            promo_state.hp = unit.hp
        else:
            promo_state.level += 1
            promo_state.experience_needed += 20
            promo_state.earned_promotions.append(
                EarnedPromotionDTO(
                    promotion_id=matched.promotion_id,
                    promotion_type=matched.promotion_type,
                    name=matched.name,
                    help=matched.help,
                )
            )

        promo_state.available_promotions = []
        promo_state.is_promotion_ready = False
        promo_state.can_promote = False

        return PromoteUnitResultDTO(
            promoted=True,
            unit_id=unit_id,
            promotion_id=matched.promotion_id,
            promotion_type=matched.promotion_type,
            is_insta_heal=matched.is_insta_heal,
            level_before=level_before,
            level_after=promo_state.level,
            is_promotion_ready_after=False,
            unit_after=unit.model_copy(deep=True),
        )

    # -----------------------------------------------------------------------
    # 回合推进、确定性简化 AI 敌军演进与无损快照导出（D-03 / S3-06 / S3-07）
    # -----------------------------------------------------------------------

    def _advance_to_next_turn(self) -> None:
        """执行 100% 确定性跨回合内政结算、简化 AI 敌军演进与己方全军重置。"""
        self._turn_number += 1
        self._turn_seq += 1

        # 1. 帝国经济与社会政策累加
        self._economy.gold += self._economy.gold_per_turn
        self._economy.faith_total += self._economy.faith_per_turn
        self._policy_options.culture += self._policy_options.culture_per_turn
        self._recompute_policy_can_adopt()

        # 2. 科研进度推进与完成判定
        ro = self._research_options
        if not ro.science_disabled and ro.current_research is not None:
            curr = ro.current_research
            spt = max(0, self._economy.science_per_turn)
            curr.progress += spt
            for avail in ro.available_techs:
                if avail.tech_id == curr.tech_id:
                    avail.progress = curr.progress
            if curr.progress >= curr.cost:
                ro.overflow_research = curr.progress - curr.cost
                if curr.tech_type not in ro.researched_techs:
                    ro.researched_techs.append(curr.tech_type)
                ro.available_techs = [t for t in ro.available_techs if t.tech_id != curr.tech_id]
                ro.current_research = None
            else:
                eff_spt = max(1, spt)
                remaining = curr.cost - curr.progress
                curr.turns_left = max(1, (remaining + eff_spt - 1) // eff_spt)
                for avail in ro.available_techs:
                    avail.is_current = avail.tech_id == curr.tech_id
                    if avail.is_current:
                        avail.turns_left = curr.turns_left

        # 3. 城市生产倒计时与城防炮击次数重置
        for cid, city in self._our_cities.items():
            city.can_range_strike = True
            detail = self._city_details.get(cid)
            if city.current_production not in ("", "NONE") and city.turns_left > 0:
                city.turns_left -= 1
                if city.turns_left == 0:
                    city.current_production = ""
                    city.turns_left = -1
                    if detail is not None:
                        detail.production_state.current_item = "NONE"
                        detail.production_state.order_queue_length = 0
                        detail.production_state.turns_left = -1
                elif detail is not None:
                    detail.production_state.current_item = city.current_production
                    detail.production_state.turns_left = city.turns_left

        # 4. 确定性简化 AI 敌军回合演进（仅针对与我方交战且处于可见集的存活敌军）
        visible_coords = self._compute_visible_coords()
        all_known_coords: list[tuple[int, int]] = [
            *self._map_tiles.keys(),
            *self._revealed_coords,
            *((u.x, u.y) for u in self._our_units.values() if u.hp > 0),
            *((e.x, e.y) for e in self._all_truth_enemies.values() if e.hp > 0 and not e.enemy_killed),
            *((c.x, c.y) for c in self._our_cities.values()),
            *((c.x, c.y) for c in self._enemy_cities.values()),
        ]
        if all_known_coords:
            min_x = max(0, min(c[0] for c in all_known_coords))
            max_x = max(c[0] for c in all_known_coords)
            min_y = max(0, min(c[1] for c in all_known_coords))
            max_y = max(c[1] for c in all_known_coords)
        else:
            min_x, max_x, min_y, max_y = 0, 0, 0, 0

        for enemy_id in sorted(self._all_truth_enemies):
            enemy = self._all_truth_enemies[enemy_id]
            if enemy.hp <= 0 or enemy.enemy_killed:
                continue
            if not (enemy.is_barbarian or enemy.owner_id in self._war_teams):
                continue
            if (enemy.x, enemy.y) not in visible_coords:
                continue

            enemy_range = 2 if enemy.ranged_str > 0 else 1
            in_range_units = [
                (hex_distance(enemy.x, enemy.y, u.x, u.y), u.hp, u.unit_id, u)
                for u in self._our_units.values()
                if u.hp > 0 and 1 <= hex_distance(enemy.x, enemy.y, u.x, u.y) <= enemy_range
            ]
            if in_range_units:
                in_range_units.sort(key=lambda item: (item[0], item[1], item[2]))
                target_unit = in_range_units[0][3]
                atk_str = enemy.ranged_str if enemy.ranged_str > 0 else enemy.combat_str
                dmg = max(10, int(round(20 + (atk_str - target_unit.combat_str) * 1.4)))
                target_unit.hp = max(0, target_unit.hp - dmg)
                if target_unit.hp == 0:
                    target_unit.can_act = False
                    target_unit.moves_left = 0.0
                if enemy.ranged_str == 0 and target_unit.hp > 0:
                    recoil = max(4, int(round(12 - (atk_str - target_unit.combat_str) * 0.9)))
                    enemy.hp = max(0, enemy.hp - recoil)
                    if enemy.hp == 0:
                        enemy.enemy_killed = True
                continue

            in_range_cities = [
                (hex_distance(enemy.x, enemy.y, c.x, c.y), c.hp, c.city_id, c)
                for c in self._our_cities.values()
                if 1 <= hex_distance(enemy.x, enemy.y, c.x, c.y) <= enemy_range
            ]
            if in_range_cities:
                in_range_cities.sort(key=lambda item: (item[0], item[1], item[2]))
                target_city = in_range_cities[0][3]
                atk_str = enemy.ranged_str if enemy.ranged_str > 0 else enemy.combat_str
                city_dmg = max(8, int(round(16 + (atk_str - 10) * 1.0)))
                target_city.hp = max(1, target_city.hp - city_dmg)
                continue

            targets: list[tuple[int, int]] = [
                *((u.x, u.y) for u in self._our_units.values() if u.hp > 0),
                *((c.x, c.y) for c in self._our_cities.values()),
            ]
            if not targets:
                continue

            nearest_target = min(
                targets,
                key=lambda pos: (hex_distance(enemy.x, enemy.y, pos[0], pos[1]), pos[0], pos[1]),
            )
            cur_dist = hex_distance(enemy.x, enemy.y, nearest_target[0], nearest_target[1])

            occupied_by_other_enemies = {
                (e.x, e.y)
                for eid, e in self._all_truth_enemies.items()
                if eid != enemy_id and e.hp > 0 and not e.enemy_killed
            }
            occupied_by_cities = {
                *((c.x, c.y) for c in self._our_cities.values()),
                *((c.x, c.y) for c in self._enemy_cities.values()),
            }

            step_candidates: list[tuple[int, int, int]] = []
            for nx, ny in hex_neighbors(enemy.x, enemy.y):
                if not (min_x <= nx <= max_x and min_y <= ny <= max_y):
                    continue
                if self._is_coord_occupied_by_friendly(nx, ny) is not None:
                    continue
                if (nx, ny) in occupied_by_other_enemies or (nx, ny) in occupied_by_cities:
                    continue
                ndist = hex_distance(nx, ny, nearest_target[0], nearest_target[1])
                if ndist < cur_dist:
                    step_candidates.append((ndist, nx, ny))

            if step_candidates:
                step_candidates.sort()
                _, best_nx, best_ny = step_candidates[0]
                enemy.x = best_nx
                enemy.y = best_ny

        # 5. 己方单位新回合行动力重置并刷新视野
        self._unit_skipped_this_turn.clear()
        for uid, unit in self._our_units.items():
            if unit.hp > 0:
                unit.moves_left = unit.max_moves
                unit.can_act = True
            else:
                unit.moves_left = 0.0
                unit.can_act = False
            promo = self._unit_promotions.get(uid)
            if promo is not None:
                promo.hp = unit.hp

        self._refresh_visibility()

    def end_turn(self, auto_skip_ready_units: bool = False) -> EndTurnResultDTO:
        """诊断回合阻塞并推进至下一回合（硬阻塞绝不自动跳过，仅单位阻塞按开关跳过）。"""
        status = self.get_end_turn_status()
        skipped_ids: list[int] = []

        if not status.can_end_turn_now:
            if status.blocking_type_name != "ENDTURN_BLOCKING_UNITS":
                return EndTurnResultDTO(
                    turn_ended=False,
                    ended_turn_number=self._turn_number,
                    auto_skipped_unit_ids=[],
                    status="BLOCKED",
                    blocking_info=status,
                )
            if not auto_skip_ready_units:
                return EndTurnResultDTO(
                    turn_ended=False,
                    ended_turn_number=self._turn_number,
                    auto_skipped_unit_ids=[],
                    status="BLOCKED",
                    blocking_info=status,
                )
            for uid in sorted(self._our_units):
                unit = self._our_units[uid]
                if (
                    unit.hp > 0
                    and unit.can_act
                    and unit.moves_left > 0
                    and not unit.is_fortified
                    and uid not in self._unit_skipped_this_turn
                ):
                    unit.moves_left = 0.0
                    unit.can_act = False
                    self._unit_skipped_this_turn.add(uid)
                    skipped_ids.append(uid)

            recheck = self.get_end_turn_status()
            if not recheck.can_end_turn_now:
                return EndTurnResultDTO(
                    turn_ended=False,
                    ended_turn_number=self._turn_number,
                    auto_skipped_unit_ids=skipped_ids,
                    status="BLOCKED",
                    blocking_info=recheck,
                )

        old_turn = self._turn_number
        self._advance_to_next_turn()
        return EndTurnResultDTO(
            turn_ended=True,
            ended_turn_number=old_turn,
            auto_skipped_unit_ids=skipped_ids,
            status="WAITING_NEXT_TURN",
            blocking_info=None,
        )

    def wait_for_next_turn(
        self,
        after_turn_seq: int | None = None,
        *,
        interrupt_on_diplo_prompt: bool = True,
    ) -> NextTurnSyncResultDTO:
        """同步检查回合序列号是否已推进；若开启弹窗唤醒且存在挂起 AI 弹窗则立即中断返回。"""
        if interrupt_on_diplo_prompt:
            prompt_dto = mock_get_pending_diplo_prompt(self)
            if prompt_dto.has_pending_prompt:
                return NextTurnSyncResultDTO(
                    synced=False,
                    runtime_mode="MOCK",
                    turn_seq=self._turn_seq,
                    waited_ms=0,
                    overview=None,
                    interrupted_by_diplo_prompt=True,
                    pending_diplo_prompt=prompt_dto,
                )
        synced = True if after_turn_seq is None else (self._turn_seq > after_turn_seq)
        return NextTurnSyncResultDTO(
            synced=synced,
            runtime_mode="MOCK",
            turn_seq=self._turn_seq,
            waited_ms=0,
            overview=self.get_turn_overview(),
        )

    def export_snapshot(self, tag: str = "") -> SnapshotV2Document:
        """导出当前沙盘全量内存态为 `civ5_snapshot_v2` 文档（支持 100% 无损断点续玩）。"""
        visible_coords = self._compute_visible_coords()
        visible_enemies: list[EnemyUnitDTO] = []
        hidden_fog_enemies: list[EnemyUnitDTO] = []
        for enemy_id in sorted(self._all_truth_enemies):
            enemy = self._all_truth_enemies[enemy_id]
            if enemy.hp <= 0 or enemy.enemy_killed:
                continue
            copied_enemy = enemy.model_copy(deep=True)
            if (copied_enemy.x, copied_enemy.y) in visible_coords:
                visible_enemies.append(copied_enemy)
            else:
                hidden_fog_enemies.append(copied_enemy)

        overview = self.get_turn_overview()
        overview.visible_enemies = visible_enemies

        all_tile_coords = sorted(set(self._map_tiles.keys()) | set(self._revealed_coords))
        exported_tiles: list[dict[str, Any]] = []
        for coord in all_tile_coords:
            tile_meta = copy.deepcopy(self._ensure_tile_meta(coord[0], coord[1]))
            tile_meta["x"] = coord[0]
            tile_meta["y"] = coord[1]
            tile_meta["initially_revealed"] = coord in self._revealed_coords
            exported_tiles.append(tile_meta)

        exported_city_details: dict[int, CityDetailDTO] = {}
        for cid in sorted(self._our_cities):
            exported_city_details[cid] = self.get_city_detail(cid, include_purchasable=True)

        exported_promotions: dict[int, UnitPromotionsDTO] = {}
        for uid in sorted(self._our_units):
            unit = self._our_units[uid]
            if unit.hp > 0:
                exported_promotions[uid] = self.get_unit_promotions(uid)

        clean_tag = tag.strip()
        desc = self._description
        if clean_tag:
            desc = f"{desc} [tag={clean_tag}]" if desc else f"[tag={clean_tag}]"

        return SnapshotV2Document(
            schema_version="civ5_snapshot_v2",
            scenario_id=self._scenario_id,
            description=desc,
            recorded_from_mode="MOCK",
            recorded_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            sight_radius=self._sight_radius,
            prev_handoff=copy.deepcopy(self._prev_handoff),
            initial_overview=overview,
            map_tiles=exported_tiles,
            hidden_fog_enemies=hidden_fog_enemies,
            economy=self._economy.model_copy(deep=True),
            city_details=exported_city_details,
            research_options=self._research_options.model_copy(deep=True),
            policy_options=self._policy_options.model_copy(deep=True),
            unit_promotions=exported_promotions,
            end_turn_status=overview.end_turn_status.model_copy(deep=True)
            if overview.end_turn_status is not None
            else None,
            unit_contexts={},
            war_teams=sorted(self._war_teams),
            v2_extensions=copy.deepcopy(self._v2_extensions),
        )

    # -----------------------------------------------------------------------
    # M2V2-WPA：全图探索、元数据、通知/科技树与全量单位任务（门面薄委托）
    # -----------------------------------------------------------------------

    def get_game_metadata(self) -> GameMetadataDTO:
        """查询对局静态与半静态元数据快照（委托 `_mock_v2_world_unit`）。"""
        return mock_get_game_metadata(self)

    def get_explored_map(
        self,
        *,
        page: int = 1,
        page_size: int = 200,
        x1: int | None = None,
        y1: int | None = None,
        x2: int | None = None,
        y2: int | None = None,
        only_visible: bool = False,
    ) -> ExploredMapDTO:
        """分页/矩形窗查询已探索地图快照（委托 `_mock_v2_world_unit`，严守迷雾红线）。"""
        return mock_get_explored_map(
            self,
            page=page,
            page_size=page_size,
            x1=x1,
            y1=y1,
            x2=x2,
            y2=y2,
            only_visible=only_visible,
        )

    def get_notifications(self) -> NotificationsDTO:
        """查询本回合右侧事件通知流（委托 `_mock_v2_world_unit`）。"""
        return mock_get_notifications(self)

    def get_tech_tree(self) -> TechTreeDTO:
        """查询完整科技树 DAG 快照（委托 `_mock_v2_world_unit`）。"""
        return mock_get_tech_tree(self)

    def execute_unit_mission(
        self,
        *,
        unit_id: int,
        mission_category: UnitMissionCategoryLiteral,
        target_x: int | None = None,
        target_y: int | None = None,
        build_type: str | None = None,
        allow_declare_war: bool = False,
    ) -> UnitMissionResultDTO:
        """执行全量 31 类单位扩展任务（委托 `_mock_v2_world_unit`）。"""
        return mock_execute_unit_mission(
            self,
            unit_id=unit_id,
            mission_category=mission_category,
            target_x=target_x,
            target_y=target_y,
            build_type=build_type,
            allow_declare_war=allow_declare_war,
        )

    def preview_unit_path(
        self,
        *,
        unit_id: int,
        targets: Sequence[PathPreviewTargetSpecDTO | Mapping[str, Any]],
        ignore_friendly_blocking: bool = True,
    ) -> PreviewUnitPathResultDTO:
        """预览单单位理想路线与到达回合数（委托 `_mock_v2_world_unit`，严守迷雾红线）。"""
        return mock_preview_unit_path(
            self,
            unit_id=unit_id,
            targets=targets,
            ignore_friendly_blocking=ignore_friendly_blocking,
        )

    # -----------------------------------------------------------------------
    # M2V2-WPB：完整城市治理、攻城占领弹窗与市民/专家微操（门面薄委托）
    # -----------------------------------------------------------------------

    def get_city_production_options(
        self,
        *,
        city_id: int,
        include_unavailable: bool = True,
    ) -> CityProductionOptionsDTO:
        """查询单座己方城市全量可生产清单与完整队列（委托 `_mock_v2_city`）。"""
        return mock_get_city_production_options(
            self,
            city_id=city_id,
            include_unavailable=include_unavailable,
        )

    def get_city_citizens(self, *, city_id: int) -> CityCitizensDTO:
        """查询单座己方城市 3 环地块、专家槽位与伟人进度（委托 `_mock_v2_city`）。"""
        return mock_get_city_citizens(self, city_id=city_id)

    def get_pending_city_capture(self) -> PendingCityCaptureDTO:
        """查询当前挂起攻城占领弹窗上下文与处置预测（委托 `_mock_v2_city`）。"""
        return mock_get_pending_city_capture(self)

    def resolve_city_capture(
        self,
        *,
        decision: CityCaptureDecisionLiteral,
        city_id: int | None = None,
    ) -> ResolveCityCaptureResultDTO:
        """处置攻城占领弹窗（委托 `_mock_v2_city`）。"""
        return mock_resolve_city_capture(self, decision=decision, city_id=city_id)

    def manage_city_status(
        self,
        *,
        city_id: int,
        action: CityStatusActionLiteral,
    ) -> ManageCityStatusResultDTO:
        """变更既有己方城市状态（委托 `_mock_v2_city`）。"""
        return mock_manage_city_status(self, city_id=city_id, action=action)

    def manage_city_citizens(
        self,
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
        """执行 8 类市民与专家微操（委托 `_mock_v2_city`）。"""
        return mock_manage_city_citizens(
            self,
            city_id=city_id,
            operation=operation,
            plot_index=plot_index,
            x=x,
            y=y,
            building=building,
            focus_type=focus_type,
            avoid_growth=avoid_growth,
            enabled=enabled,
        )

    def manage_city_queue_and_buildings(
        self,
        *,
        city_id: int,
        operation: CityQueueBuildingOperationLiteral,
        queue_index: int | None = None,
        building: str | int | None = None,
    ) -> ManageCityQueueBuildingResultDTO:
        """编辑城市生产队列或出售建筑（委托 `_mock_v2_city`）。"""
        return mock_manage_city_queue_and_buildings(
            self,
            city_id=city_id,
            operation=operation,
            queue_index=queue_index,
            building=building,
        )

    # -----------------------------------------------------------------------
    # M2V2-WPC：宗教全系统、意识形态与非议会类硬阻塞闭环（委托 `_mock_v2_domestic`）
    # -----------------------------------------------------------------------

    def get_religion_overview(self) -> ReligionOverviewDTO:
        """查询完整宗教态势、信仰分项、自动购买偏好、全球宗教与 5 类信条池（委托 `_mock_v2_domestic`）。"""
        return mock_get_religion_overview(self)

    def get_ideology_and_special_choices(self) -> IdeologyAndSpecialChoicesDTO:
        """查询意识形态首立/革命预测、三类伟人候选项与挂起考古抉择（委托 `_mock_v2_domestic`）。"""
        return mock_get_ideology_and_special_choices(self)

    def found_pantheon(self, *, belief: str | int) -> FoundPantheonResultDTO:
        """创立万神殿并自动解除对应阻塞（委托 `_mock_v2_domestic`）。"""
        return mock_found_pantheon(self, belief=belief)

    def found_or_enhance_religion(
        self,
        *,
        mode: ReligionActionModeLiteral,
        religion: str | int | None = None,
        custom_name: str | None = None,
        pantheon_belief: str | int | None = None,
        founder_belief: str | int | None = None,
        follower_belief: str | int | None = None,
        bonus_belief: str | int | None = None,
        enhancer_belief: str | int | None = None,
        reformation_belief: str | int | None = None,
        city_x: int | None = None,
        city_y: int | None = None,
    ) -> FoundOrEnhanceReligionResultDTO:
        """执行创立宗教 / 强化宗教 / 添加改革信条（委托 `_mock_v2_domestic`）。"""
        return mock_found_or_enhance_religion(
            self,
            mode=mode,
            religion=religion,
            custom_name=custom_name,
            pantheon_belief=pantheon_belief,
            founder_belief=founder_belief,
            follower_belief=follower_belief,
            bonus_belief=bonus_belief,
            enhancer_belief=enhancer_belief,
            reformation_belief=reformation_belief,
            city_x=city_x,
            city_y=city_y,
        )

    def set_faith_purchase_preference(
        self,
        *,
        purchase_type: str,
        item: str | int | None = None,
    ) -> SetFaithPurchasePrefResultDTO:
        """设置自动信仰购买偏好（委托 `_mock_v2_domestic`）。"""
        return mock_set_faith_purchase_preference(
            self,
            purchase_type=purchase_type,
            item=item,
        )

    def choose_ideology(
        self,
        *,
        ideology: str | int | None = None,
        is_revolution: bool = False,
    ) -> ChooseIdeologyResultDTO:
        """首次选择意识形态或在高不满度下革命切换意识形态（委托 `_mock_v2_domestic`）。"""
        return mock_choose_ideology(
            self,
            ideology=ideology,
            is_revolution=is_revolution,
        )

    def choose_free_great_person(
        self,
        *,
        unit_type: str | int,
        source_kind: GreatPersonSourceLiteral | None = None,
    ) -> ChooseGreatPersonResultDTO:
        """选择自由 / 信仰 / 玛雅伟人并在首都生成单位（委托 `_mock_v2_domestic`）。"""
        return mock_choose_free_great_person(
            self,
            unit_type=unit_type,
            source_kind=source_kind,
        )

    def choose_archaeology_action(
        self,
        *,
        choice: int | str,
        plot_x: int | None = None,
        plot_y: int | None = None,
        unit_id: int | None = None,
    ) -> ChooseArchaeologyResultDTO:
        """提交考古发掘抉择（1..5 或语义名）并解除阻塞（委托 `_mock_v2_domestic`）。"""
        return mock_choose_archaeology_action(
            self,
            choice=choice,
            plot_x=plot_x,
            plot_y=plot_y,
            unit_id=unit_id,
        )

    # -----------------------------------------------------------------------
    # M2V2-WPD：主外交、双边交易、AI 外交弹窗与城邦外交（委托 `_mock_v2_diplo`）
    # -----------------------------------------------------------------------

    def get_diplomacy_overview(
        self,
        *,
        include_tradeable: bool = True,
        include_current_deals: bool = True,
    ) -> DiplomacyOverviewDTO:
        """查询已遇主要文明完整外交态势、生效交易与可交易池（委托 `_mock_v2_diplo`）。"""
        return mock_get_diplomacy_overview(
            self,
            include_tradeable=include_tradeable,
            include_current_deals=include_current_deals,
        )

    def get_pending_diplo_prompt(self) -> PendingDiploPromptDTO:
        """查询当前挂起 AI 主动外交弹窗、实时报价单与合法回应枚举（委托 `_mock_v2_diplo`）。"""
        return mock_get_pending_diplo_prompt(self)

    def get_city_states_overview(self) -> CityStatesOverviewDTO:
        """查询已遇城邦完整外交态势、任务与可执行操作费用（委托 `_mock_v2_diplo`）。"""
        return mock_get_city_states_overview(self)

    def propose_or_execute_deal(
        self,
        *,
        target_player_id: int,
        deal_spec: dict[str, Any],
        evaluate_only: bool = False,
        evaluate_mode: str = "EQUALIZE",
        is_peace_negotiation: bool = False,
        close_after: bool = True,
    ) -> ProposeDealResultDTO:
        """离线同构执行双边交易询价或成交（委托 `_mock_v2_diplo`）。"""
        return mock_propose_or_execute_deal(
            self,
            target_player_id=target_player_id,
            deal_spec=deal_spec,
            evaluate_only=evaluate_only,
            evaluate_mode=evaluate_mode,
            is_peace_negotiation=is_peace_negotiation,
            close_after=close_after,
        )

    def execute_diplomacy_action(
        self,
        *,
        target_player_id: int,
        action_type: str,
        params: dict[str, Any] | None = None,
    ) -> DiplomacyActionResultDTO:
        """离线同构执行面向已遇主要文明的 10 类主动外交动作（委托 `_mock_v2_diplo`）。"""
        return mock_execute_diplomacy_action(
            self,
            target_player_id=target_player_id,
            action_type=action_type,
            params=params,
        )

    def respond_to_diplo_prompt(
        self,
        *,
        response_action: str,
        params: dict[str, Any] | None = None,
    ) -> RespondDiploPromptResultDTO:
        """离线同构响应 AI 主动外交弹窗并清理领袖界面态（委托 `_mock_v2_diplo`）。"""
        return mock_respond_to_diplo_prompt(
            self,
            response_action=response_action,
            params=params,
        )

    def execute_city_state_action(
        self,
        *,
        minor_player_id: int,
        action_type: str,
        params: dict[str, Any] | None = None,
    ) -> CityStateActionResultDTO:
        """离线同构执行城邦 10 类外交操作（委托 `_mock_v2_diplo`）。"""
        return mock_execute_city_state_action(
            self,
            minor_player_id=minor_player_id,
            action_type=action_type,
            params=params,
        )

    # -----------------------------------------------------------------------
    # M2V2-WPE：BNW 世界系统（商路 / 间谍 / 议会 / 文化巨作 / 统计胜利，委托 `_mock_v2_world_sys`）
    # -----------------------------------------------------------------------

    def get_trade_routes_overview(
        self,
        *,
        unit_id: int | None = None,
    ) -> TradeRoutesOverviewDTO:
        """离线同构查询商路总览与可选商路单位目标报价单（委托 `_mock_v2_world_sys`）。"""
        return mock_get_trade_routes_overview(self, unit_id=unit_id)

    def get_espionage_overview(self) -> EspionageOverviewDTO:
        """离线同构查询间谍/外交官态势、密谋与待偷科技池（委托 `_mock_v2_world_sys`）。"""
        return mock_get_espionage_overview(self)

    def get_world_congress_overview(self) -> WorldCongressOverviewDTO:
        """离线同构查询世界议会态势、生效决议、待表决提案与世界工程（委托 `_mock_v2_world_sys`）。"""
        return mock_get_world_congress_overview(self)

    def get_culture_and_tourism_overview(self) -> CultureTourismOverviewDTO:
        """离线同构查询文化旅游影响力矩阵、巨作槽位与全球可交换巨作（委托 `_mock_v2_world_sys`）。"""
        return mock_get_culture_and_tourism_overview(self)

    def get_victory_and_demographics(self) -> VictoryDemographicsDTO:
        """离线同构查询 F9 人口统计、各国得分榜与五大胜利进度（委托 `_mock_v2_world_sys`）。"""
        return mock_get_victory_and_demographics(self)

    def manage_trade_unit(
        self,
        *,
        unit_id: int,
        operation: str,
        params: dict[str, Any] | None = None,
    ) -> ManageTradeUnitResultDTO:
        """离线同构执行商路单位建立商路或更换母城（委托 `_mock_v2_world_sys`）。"""
        return mock_manage_trade_unit(
            self,
            unit_id=unit_id,
            operation=operation,
            params=params,
        )

    def manage_espionage(
        self,
        *,
        operation: str,
        params: dict[str, Any] | None = None,
    ) -> ManageEspionageResultDTO:
        """离线同构执行间谍调动、城邦政变、偷取科技或分享密谋（委托 `_mock_v2_world_sys`）。"""
        return mock_manage_espionage(self, operation=operation, params=params)

    def execute_world_congress_action(
        self,
        *,
        operation: str,
        params: dict[str, Any] | None = None,
    ) -> WorldCongressActionResultDTO:
        """离线同构执行世界议会提案、投票或外交胜利投票（委托 `_mock_v2_world_sys`）。"""
        return mock_execute_world_congress_action(self, operation=operation, params=params)

    def manage_great_works(
        self,
        *,
        operation: str,
        params: dict[str, Any] | None = None,
    ) -> ManageGreatWorksResultDTO:
        """离线同构执行巨作槽位移动、挂牌可交换或跨国交换（委托 `_mock_v2_world_sys`）。"""
        return mock_manage_great_works(self, operation=operation, params=params)


__all__: list[str] = [
    "OfflineCiv5Sandbox",
    "hex_distance",
    "hex_neighbors",
]

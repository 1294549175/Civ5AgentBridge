"""全图探索、游戏元数据、通知流、完整科技树与全量单位任务共享 DTO 契约层（`M2V2-WPA`）。

模块职责：
    严格对齐模块 1 M1-V2 `WP-A`（`CAB_Collector_Tactical.lua` L978-L1640 与
    `CAB_Executor_Unit.lua` L1390-L1459）全部 5 项 IPC 接口（`get_game_metadata`、
    `get_explored_map`、`get_notifications`、`get_tech_tree`、`execute_unit_mission`）
    的数据契约模型，为 M2~M6 提供强类型 Pydantic v2 DTO。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.common`、`.game_state`、`.actions`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
    - 严禁包含任何磁盘/网络 I/O、环境变量读取、全局可变运行态或业务逻辑；
    - 遵循 `DEV-05`：全部 Lua `nil` 可空键提供 `None` 或安全默认值，不做 `{}`/`[]` 隐式转换；
    - 严守战争迷雾红线（`M2-R02`）：未探索黑雾格绝不导出；已探索格（`VISIBLE` 与 `REVEALED_FOG`）
      无状态直出地形、河流边位、城市、已揭盲归属/改良/道路与科技过滤资源；仅 `VISIBLE` 格携带实时兵力与平民单位。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .actions import DeltaObservationDTO
from .common import (
    Civ5BaseDTO,
    RiverEdgeLiteral,
    TileVisibilityLiteral,
    UnitDomainLiteral,
    UnitMissionCategoryLiteral,
)
from .game_state import (
    CitySummaryDTO,
    EndTurnStatusDTO,
    EnemyUnitDTO,
    UnitSummaryDTO,
)

TechStatusLiteral = Literal["RESEARCHED", "RESEARCHING", "AVAILABLE", "LOCKED"]
"""完整科技树节点研究状态字面量（已研发 / 研发中 / 可直选 / 前置未满足）。"""


class CivTraitDTO(Civ5BaseDTO):
    """文明/领袖专属特性（UA）描述项（对齐 `CAB_Collector.GetGameMetadata`）。"""

    trait_type: str
    short_description: str = ""
    description: str = ""


class GameMetadataDTO(Civ5BaseDTO):
    """对局静态与半静态元数据快照 DTO（`get_game_metadata` 返回载荷）。

    契约来源：`CAB_Collector_Tactical.lua` `GetGameMetadata`（L978-L1076）。
    """

    game_speed: str
    handicap: str
    current_era: str
    current_era_id: int = 0
    current_turn: int = Field(ge=0)
    max_turns: int = Field(default=0, ge=0)
    map_width: int = Field(default=0, ge=0)
    map_height: int = Field(default=0, ge=0)
    is_wrap_x: bool = False
    is_wrap_y: bool = False
    enabled_victories: list[str] = Field(default_factory=list)
    civ_type: str = "UNKNOWN"
    civ_name: str = ""
    leader_type: str = "UNKNOWN"
    leader_name: str = ""
    civ_traits: list[CivTraitDTO] = Field(default_factory=list)
    is_golden_age: bool = False
    golden_age_progress: int = 0
    golden_age_threshold: int = 0
    golden_age_turns_left: int = 0


class ExploredTileYieldsDTO(Civ5BaseDTO):
    """已探索地块六维产出明细 DTO（对齐 `serializeExploredPlot.yields`）。"""

    food: int = 0
    production: int = 0
    gold: int = 0
    science: int = 0
    culture: int = 0
    faith: int = 0


class ExploredMapRectDTO(Civ5BaseDTO):
    """全图探索矩形窗口归一化边界 DTO（`x1 <= x2` 且 `y1 <= y2`）。"""

    x1: int
    y1: int
    x2: int
    y2: int


class ExploredTileCityDTO(Civ5BaseDTO):
    """已探索地块上的城市无状态快照 DTO（`VISIBLE` 与 `REVEALED_FOG` 均可见）。

    为什么要提供该模型：
        人类玩家在已探索迷雾中依然可以直接看见城市名称、归属、人口与首都标记。
        将城市摘要内嵌至地块快照后，上层模型无需跨接口拼接或自行维护缓存即可还原地图态势。
    """

    city_id: int | str
    owner_id: int
    name: str = ""
    pop: int = Field(default=0, ge=0)
    hp: int = Field(default=0, ge=0)
    max_hp: int = Field(default=200, ge=1)
    is_capital: bool = False
    is_puppet: bool = False
    is_hostile: bool = False
    in_fog: bool = False


class ExploredTileUnitBriefDTO(Civ5BaseDTO):
    """实时可见地块上的友军单位简表项 DTO（区分战斗兵力与工人/移民等平民单位）。"""

    unit_id: int
    unit_type: str
    name: str = ""
    domain: UnitDomainLiteral = "LAND"
    is_combat: bool = False
    hp: int = Field(default=100, ge=0)


class ExploredTileDTO(Civ5BaseDTO):
    """单个已探索地块快照 DTO（对齐 `serializeExploredPlot`，实现等价于人类玩家的无状态感知）。

    三层无状态视野语义（M2-R02）：
        1. 视野状态：未探索黑雾格绝不进入返回列表；已探索格明确标记 `VISIBLE`（有视野）或 `REVEALED_FOG`（迷雾无视野）；
        2. 地形/改良/城市（`VISIBLE` 与 `REVEALED_FOG` 均无状态直出）：包含地形、地貌、自然奇观、
           湖泊、河流规范边位 `river_edges`（`["E", "SE", "SW"]`）、已揭盲归属 `owner_id`、
           科技过滤后资源、已揭盲改良 `improvement` 与道路 `route_type`、掠夺态、古代遗迹及地块城市 `city`；
        3. 实时单位（仅 `VISIBLE` 有效，`REVEALED_FOG` 恒为 `None`）：包含主单位兼容字段
           `friendly_unit_id` / `enemy_unit`，以及完整叠栈列表 `friendly_units`（含 `is_combat` 区分兵力与工人）
           与 `enemy_units`（已过滤隐形敌军）。
    """

    x: int
    y: int
    visibility: TileVisibilityLiteral
    terrain: str
    feature: str | None = None
    natural_wonder: str | None = None
    is_hills: bool = False
    is_mountain: bool = False
    is_water: bool = False
    is_lake: bool = False
    is_fresh_water: bool = False
    has_river: bool = False
    river_edges: list[RiverEdgeLiteral] = Field(default_factory=list)
    owner_id: int = -1
    resource_type: str | None = None
    resource_count: int | None = None
    yields: ExploredTileYieldsDTO = Field(default_factory=ExploredTileYieldsDTO)

    # 已揭盲可见层（VISIBLE 与 REVEALED_FOG 均无状态返回，迷雾格取引擎已揭盲快照态）
    improvement: str | None = None
    is_pillaged: bool | None = False
    route_type: str | None = None
    is_route_pillaged: bool | None = False
    has_goody_hut: bool | None = False
    city: ExploredTileCityDTO | None = None

    # 仅实时可见格（VISIBLE）有效，迷雾格（REVEALED_FOG）恒为 None
    friendly_unit_id: int | None = None
    enemy_unit: EnemyUnitDTO | None = None
    friendly_units: list[ExploredTileUnitBriefDTO] | None = None
    enemy_units: list[EnemyUnitDTO] | None = None


class ExploredMapDTO(Civ5BaseDTO):
    """全图探索分页/矩形窗口快照 DTO（`get_explored_map` 返回载荷）。

    契约来源：`CAB_Collector_Tactical.lua` `GetExploredMapSnapshot`（L1304-L1426）。
    """

    map_width: int = Field(default=0, ge=0)
    map_height: int = Field(default=0, ge=0)
    total_plots: int = Field(default=0, ge=0)
    revealed_total: int = Field(default=0, ge=0)
    matched_total: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=200, ge=1)
    total_pages: int = Field(default=0, ge=0)
    has_more: bool = False
    rect: ExploredMapRectDTO | None = None
    tiles: list[ExploredTileDTO] = Field(default_factory=list)


class NotificationItemDTO(Civ5BaseDTO):
    """单条游戏右侧事件通知项 DTO（对齐 `CAB_Collector.GetNotifications`）。"""

    slot_index: int = Field(ge=0)
    notif_index: int
    type_id: int = -1
    type_name: str = "UNKNOWN"
    summary: str = ""
    message: str = ""
    x: int | None = None
    y: int | None = None
    turn: int = 0
    is_dismissable: bool = True


class NotificationsDTO(Civ5BaseDTO):
    """本回合右侧事件通知流汇总 DTO（`get_notifications` 返回载荷）。

    契约来源：`CAB_Collector_Tactical.lua` `GetNotifications`（L1436-L1481）。
    """

    turn_number: int = 0
    count: int = Field(default=0, ge=0)
    notifications: list[NotificationItemDTO] = Field(default_factory=list)


class TechUnlocksDTO(Civ5BaseDTO):
    """单个科技节点解锁的建筑/单位/改良/资源摘要 DTO。"""

    buildings: list[str] = Field(default_factory=list)
    units: list[str] = Field(default_factory=list)
    improvements: list[str] = Field(default_factory=list)
    resources: list[str] = Field(default_factory=list)


class TechTreeNodeDTO(Civ5BaseDTO):
    """完整科技树单个节点 DTO（含前置依赖边与解锁清单）。"""

    tech_id: int
    tech_type: str
    name: str = ""
    era: str = ""
    cost: int = 0
    progress: int = 0
    turns_left: int = 0
    status: TechStatusLiteral = "LOCKED"
    grid_x: int = 0
    grid_y: int = 0
    prereqs: list[str] = Field(default_factory=list)
    unlocks: TechUnlocksDTO = Field(default_factory=TechUnlocksDTO)


class TechTreeDTO(Civ5BaseDTO):
    """完整科技树 DAG 快照 DTO（`get_tech_tree` 返回载荷）。

    契约来源：`CAB_Collector_Tactical.lua` `GetTechTree`（L1491-L1640）。
    """

    current_research_id: int = -1
    current_research_type: str | None = None
    science_per_turn: int = 0
    researched_count: int = Field(default=0, ge=0)
    total_count: int = Field(default=0, ge=0)
    techs: list[TechTreeNodeDTO] = Field(default_factory=list)


class PlotImprovementStateDTO(Civ5BaseDTO):
    """改良建造或掠夺结算后的地块状态快照 DTO（对齐 `snapshotPlotImprovementState`）。"""

    x: int
    y: int
    improvement: str | None = None
    is_pillaged: bool = False
    route_type: str | None = None
    is_route_pillaged: bool = False


class UnitMissionResultDTO(Civ5BaseDTO):
    """全量 31 类单位扩展任务异步结算结果 DTO（`execute_unit_mission` 返回载荷）。

    契约来源：`CAB_Executor_Unit.lua` `UNIT_MISSION` 结算处理器（L1390-L1459）。
    """

    executed: bool
    applied: bool = False
    mission_category: UnitMissionCategoryLiteral | str
    unit_id: int
    unit_consumed: bool = False
    unit_after: UnitSummaryDTO | None = None
    target_x: int | None = None
    target_y: int | None = None
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False
    error_reason: str | None = None

    # 建城（FOUND_CITY）扩展字段
    founded_city_id: int | None = None
    founded_city: CitySummaryDTO | None = None

    # 升级（UPGRADE）扩展字段
    upgraded_unit_id: int | None = None
    gold_before: int | None = None
    gold_after: int | None = None
    gold_spent: int | None = None

    # 改良与掠夺（BUILD_IMPROVEMENT / PILLAGE）扩展字段
    plot_after: PlotImprovementStateDTO | None = None
    build_type: str | None = None
    gold_gained: int | None = None
    hp_before: int | None = None
    hp_after: int | None = None

    # 伟人 / 宗教 / 特色消耗任务扩展字段
    gold_delta: int | None = None
    culture_delta: int | None = None
    faith_delta: int | None = None
    golden_age_turns_after: int | None = None
    end_turn_status: EndTurnStatusDTO | None = None

    # 增量视野与宣战状态扩展字段
    delta_observation: DeltaObservationDTO | None = None
    war_declared: bool = False
    war_declared_target_player_id: int | None = None
    war_declared_target_team_id: int | None = None


PathDestinationVisibilityLiteral = Literal["VISIBLE", "REVEALED_FOG", "UNEXPLORED"]
"""单单位路径预览目标格的玩家可见性字面量（支持表达未探索黑雾或越界格）。"""

PathReachabilityLiteral = Literal["REACHABLE", "UNREACHABLE", "UNKNOWN"]
"""单单位路径预览可达性字面量（已确认可达 / 已证实不可达 / 迷雾或不支持规则导致的未知）。"""

PathFieldSourceLiteral = Literal["NATIVE", "PYTHON_ESTIMATE", "MOCK", "UNKNOWN"]
"""单单位路径预览核心输出字段的逐项数据来源字面量。"""


class PathPreviewTargetSpecDTO(Civ5BaseDTO):
    """`preview_unit_path` 单个目标格请求规格 DTO。

    契约来源：《M4-P1工作计划》与 `CAB_Collector.PreviewUnitPath`。
    """

    target_x: int
    target_y: int
    label: str | None = None


class PreviewUnitPathRequestDTO(Civ5BaseDTO):
    """`preview_unit_path` 批量路径预览请求入参 DTO（限制 1~16 个目标）。

    为什么要提供独立请求 DTO：
        统一约束 LIVE IPC、MOCK 沙盘与上层编排器的批量入参校验边界，
        防止空目标列表或超过 16 个目标的大批量查询拖慢单步决策。
    """

    unit_id: int
    targets: list[PathPreviewTargetSpecDTO] = Field(min_length=1, max_length=16)
    ignore_friendly_blocking: bool = True


class PathPlotCoordDTO(Civ5BaseDTO):
    """路径预览中的二维六边形格坐标 DTO（用于 `next_step` 与 `turn1_end`）。"""

    x: int
    y: int


class PathWaypointDTO(Civ5BaseDTO):
    """路径预览中的单个有序行进航点 DTO（不含起点，从首步开始排至目标格）。

    口径约定：
        - `turn` 以玩家移动回合计，本回合内落脚为 `1`，次回合为 `2`，依次递增；
        - 原地同格场景 `waypoints` 为空列表 `[]`，不生成 `turn=0` 航点。
    """

    x: int
    y: int
    turn: int = Field(ge=1)


class PathPreviewFieldSourcesDTO(Civ5BaseDTO):
    """单个目标路径预览结果中 5 项核心字段的逐项来源标注 DTO。"""

    reachability: PathFieldSourceLiteral = "UNKNOWN"
    next_step: PathFieldSourceLiteral = "UNKNOWN"
    turn1_end: PathFieldSourceLiteral = "UNKNOWN"
    estimated_turns: PathFieldSourceLiteral = "UNKNOWN"
    waypoints: PathFieldSourceLiteral = "UNKNOWN"


class UnitPathTargetPreviewDTO(Civ5BaseDTO):
    """单个目标格的对外公开路径预览结果 DTO（自动裁剪内部辅助字段 `target_known`）。

    口径约定（对齐《M4-P1工作计划》与 BNW 实机校准基线 `#77`/`#78`）：
        - 原地同格：`reachability="REACHABLE"`、`estimated_turns=0`、`next_step=None`、
          `turn1_end=起点`、`waypoints=[]`；
        - 非原地可达：`next_step` 与起点严格相邻，`waypoints` 按行进顺序从首步至目标格；
        - `moves_left == 0` 时本回合停在起点（`turn1_end=起点`），次步从 `turn=2` 起算；
        - 缺失的可空字段保留 `None`，缺失航点以 `[]` 表示。
    """

    target_x: int
    target_y: int
    label: str | None = None
    destination_visibility: PathDestinationVisibilityLiteral
    reachability: PathReachabilityLiteral
    next_step: PathPlotCoordDTO | None = None
    turn1_end: PathPlotCoordDTO | None = None
    estimated_turns: int | None = Field(default=None, ge=0)
    waypoints: list[PathWaypointDTO] = Field(default_factory=list)
    blocked_reason: str | None = None
    sources: PathPreviewFieldSourcesDTO = Field(default_factory=PathPreviewFieldSourcesDTO)


class PreviewUnitPathResultDTO(Civ5BaseDTO):
    """`preview_unit_path` 顶层对外公开回执 DTO（自动裁剪内部辅助字段 `unit_movement_profile`）。

    契约来源：`CAB_Collector.PreviewUnitPath` 与 `mcp_server/path_planner.py` 一致性合并输出。
    """

    unit_id: int
    origin_x: int
    origin_y: int
    moves_left: float = Field(ge=0.0)
    max_moves: float = Field(ge=0.0)
    ignore_friendly_blocking: bool = True
    results: list[UnitPathTargetPreviewDTO] = Field(default_factory=list)


__all__ = [
    "CivTraitDTO",
    "ExploredMapDTO",
    "ExploredMapRectDTO",
    "ExploredTileCityDTO",
    "ExploredTileDTO",
    "ExploredTileUnitBriefDTO",
    "ExploredTileYieldsDTO",
    "GameMetadataDTO",
    "NotificationItemDTO",
    "NotificationsDTO",
    "PathDestinationVisibilityLiteral",
    "PathFieldSourceLiteral",
    "PathPlotCoordDTO",
    "PathPreviewFieldSourcesDTO",
    "PathPreviewTargetSpecDTO",
    "PathReachabilityLiteral",
    "PathWaypointDTO",
    "PlotImprovementStateDTO",
    "PreviewUnitPathRequestDTO",
    "PreviewUnitPathResultDTO",
    "TechStatusLiteral",
    "TechTreeDTO",
    "TechTreeNodeDTO",
    "TechUnlocksDTO",
    "UnitMissionResultDTO",
    "UnitPathTargetPreviewDTO",
]

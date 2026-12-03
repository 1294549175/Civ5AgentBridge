"""全图探索、游戏元数据、通知流、完整科技树与全量单位任务共享 DTO 契约层（`M2V2-WPA`）。

模块职责：
    严格对齐模块 1 M1-V2 `WP-A`（`CAB_Collector_Tactical.lua` L860-L1403 与
    `CAB_Executor_Unit.lua` L1390-L1459）全部 5 项 IPC 接口（`get_game_metadata`、
    `get_explored_map`、`get_notifications`、`get_tech_tree`、`execute_unit_mission`）
    的数据契约模型，为 M2~M6 提供强类型 Pydantic v2 DTO。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.common`、`.game_state`、`.actions`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
    - 严禁包含任何磁盘/网络 I/O、环境变量读取、全局可变运行态或业务逻辑；
    - 遵循 `DEV-05`：全部 Lua `nil` 可空键提供 `None` 或安全默认值，不做 `{}`/`[]` 隐式转换；
    - 严守战争迷雾红线（`M2-R02`）：`ExploredTileDTO` 仅允许 `VISIBLE` 格携带动态单位与改良。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .actions import DeltaObservationDTO
from .common import (
    Civ5BaseDTO,
    TileVisibilityLiteral,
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

    契约来源：`CAB_Collector_Tactical.lua` `GetGameMetadata`（L860-L958）。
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


class ExploredTileDTO(Civ5BaseDTO):
    """单个已探索地块快照 DTO（对齐 `serializeExploredPlot`，严格区分迷雾与实时可见）。

    迷雾分层语义（M2-R02）：
        - `VISIBLE` 与 `REVEALED_FOG` 共有静态地形、科技过滤后资源、归属与产出；
        - 仅 `VISIBLE` 格填充 `improvement`、`is_pillaged`、`route_type`、`is_route_pillaged`、
          `has_goody_hut`、`friendly_unit_id` 与 `enemy_unit`；`REVEALED_FOG` 格上述动态键恒为 `None`。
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
    is_fresh_water: bool = False
    has_river: bool = False
    owner_id: int = -1
    resource_type: str | None = None
    resource_count: int | None = None
    yields: ExploredTileYieldsDTO = Field(default_factory=ExploredTileYieldsDTO)

    # 仅实时可见格（VISIBLE）有效，迷雾格（REVEALED_FOG）恒为 None
    improvement: str | None = None
    is_pillaged: bool | None = None
    route_type: str | None = None
    is_route_pillaged: bool | None = None
    has_goody_hut: bool | None = None
    friendly_unit_id: int | None = None
    enemy_unit: EnemyUnitDTO | None = None


class ExploredMapDTO(Civ5BaseDTO):
    """全图探索分页/矩形窗口快照 DTO（`get_explored_map` 返回载荷）。

    契约来源：`CAB_Collector_Tactical.lua` `GetExploredMapSnapshot`（L1067-L1188）。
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

    契约来源：`CAB_Collector_Tactical.lua` `GetNotifications`（L1198-L1243）。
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

    契约来源：`CAB_Collector_Tactical.lua` `GetTechTree`（L1253-L1402）。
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


__all__ = [
    "CivTraitDTO",
    "ExploredMapDTO",
    "ExploredMapRectDTO",
    "ExploredTileDTO",
    "ExploredTileYieldsDTO",
    "GameMetadataDTO",
    "NotificationItemDTO",
    "NotificationsDTO",
    "PlotImprovementStateDTO",
    "TechStatusLiteral",
    "TechTreeDTO",
    "TechTreeNodeDTO",
    "TechUnlocksDTO",
    "UnitMissionResultDTO",
]

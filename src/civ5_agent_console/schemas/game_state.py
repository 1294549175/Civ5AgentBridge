"""游戏只读态势、经济、视野、城市、单位与推进选项共享 DTO 契约层。

模块职责：
    严格对齐《03_接口设计说明书.md》§2.1~§2.2 与模块 1 `CAB_Collector` 全部
    10 项只读查询接口（`F1`~`F10`）的实际输出结构，为 M2~M6 提供强类型数据契约。

依赖边界与关联红线（M2-R01 / M2-R04 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）与同包 `.common`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
    - 严禁包含任何磁盘/网络 I/O、环境变量读取、全局可变运行态或业务逻辑；
    - 遵循 `DEV-05`：全部 Lua `nil` 可空键提供 `None` 或安全默认值，不做 `{}`/`[]` 隐式转换。
"""

from __future__ import annotations

from typing import Any

from pydantic import AliasChoices, Field

from .common import (
    Civ5BaseDTO,
    EmpireIntelScopeLiteral,
    ProgressionScopeLiteral,
    RiverEdgeLiteral,
    TileVisibilityLiteral,
    UnitCandidateActionTypeLiteral,
    UnitDomainLiteral,
)


class UnitSummaryDTO(Civ5BaseDTO):
    """己方存活单位摘要数据结构（对齐 `CAB_Collector.SerializeUnitSummary` [H1] 与《03》§2.1）。"""

    unit_id: int
    name: str
    unit_type: str
    domain: UnitDomainLiteral = "LAND"
    x: int
    y: int
    hp: int = Field(ge=0)
    max_hp: int = Field(default=100, ge=1)
    moves_left: float = Field(ge=0.0)
    max_moves: float = Field(ge=0.0)
    combat_str: int = Field(default=0, ge=0)
    ranged_str: int = Field(default=0, ge=0)
    range: int = Field(default=0, ge=0)
    is_fortified: bool = False
    can_act: bool = False


class EnemyUnitDTO(Civ5BaseDTO):
    """实时可见且未隐形的敌方或蛮族单位数据结构（对齐 `SerializeEnemyUnit` [H2] 与《03》§2.1）。"""

    enemy_id: str
    owner_id: int = 63
    owner_name: str
    is_barbarian: bool = False
    unit_type: str
    x: int
    y: int
    hp: int = Field(ge=0)
    combat_str: int = Field(default=0, ge=0)
    ranged_str: int = Field(default=0, ge=0)
    enemy_killed: bool = False


class CityYieldsDTO(Civ5BaseDTO):
    """己方城市产出概要数据结构（对齐 `CAB_Collector.SerializeCitySummary` [H3] 的 `yields` 字段）。"""

    food: int = 0
    food_net: int = 0
    production: int = 0
    gold: int = 0
    science: int = 0
    culture: int = 0
    faith: int = 0
    turns_to_growth: int | None = None


class CitySummaryDTO(Civ5BaseDTO):
    """己方城市摘要数据结构（对齐 `SerializeCitySummary` [H3] 与《03》§2.1）。"""

    city_id: int
    name: str
    x: int
    y: int
    pop: int = Field(ge=0)
    hp: int = Field(ge=0)
    max_hp: int = Field(default=200, ge=1)
    current_production: str = ""
    turns_left: int = -1
    can_range_strike: bool = False
    yields: dict[str, int] | None = None


class EnemyCityDTO(Civ5BaseDTO):
    """已探索或可见的非己方（敌方/城邦）城市摘要（对齐 `GetVisibilitySummary` [F2] 与《03》§2.1）。"""

    city_id: str
    owner_id: int | None = None
    owner_name: str
    name: str
    is_minor_civ: bool = False
    is_at_war: bool = False
    x: int
    y: int
    hp: int = Field(ge=0)
    pop: int | None = None
    in_fog: bool = True


class EndTurnStatusDTO(Civ5BaseDTO):
    """回合结束阻塞诊断数据结构（对齐 `CAB_Collector.GetEndTurnStatus` [F4]，覆盖 24 种阻塞枚举）。"""

    is_turn_active: bool
    can_end_turn_now: bool
    blocking_type_id: int = -1
    blocking_type_name: str = "NO_BLOCKING"
    blocking_unit_id: int | None = None
    blocking_city_id: int | None = None
    notification_summary: str | None = None


class TurnOverviewDTO(Civ5BaseDTO):
    """全局可见态势快照数据结构（对齐 `BuildTurnOverview` [F5] 与《03》§2.1）。"""

    turn_number: int = Field(ge=0)
    active_player_id: int = 0
    player_civ: str
    yields: dict[str, Any] = Field(default_factory=dict)
    our_units: list[UnitSummaryDTO] = Field(default_factory=list)
    visible_enemies: list[EnemyUnitDTO] = Field(default_factory=list)
    our_cities: list[CitySummaryDTO] = Field(default_factory=list)
    visible_enemy_cities: list[EnemyCityDTO] = Field(default_factory=list)
    end_turn_status: EndTurnStatusDTO | None = None


class TileDTO(Civ5BaseDTO):
    """单位周边局部六边形地块信息（仅含 `VISIBLE` 与 `REVEALED_FOG`，对齐 [F6] 与《03》§2.2）。

    说明：
        - `VISIBLE` 与 `REVEALED_FOG` 均无状态返回地形、河流规范边位 `river_edges`、
          已揭盲改良 `improvement`、道路 `route_type` 与城市 `city`；
        - 仅 `VISIBLE` 格填充实时单位 `friendly_unit_id` 与 `enemy_unit`。
    """

    x: int
    y: int
    distance: int = Field(ge=0)
    visibility: TileVisibilityLiteral
    terrain: str
    feature: str | None = None
    is_hills: bool = False
    has_river: bool = False
    river_edges: list[RiverEdgeLiteral] = Field(default_factory=list)
    improvement: str | None = None
    route_type: str | None = None
    friendly_unit_id: int | None = None
    enemy_unit: EnemyUnitDTO | None = None
    city: dict[str, Any] | None = None


class CandidateActionDTO(Civ5BaseDTO):
    """由底层引擎校验合法的单步原子与扩展候选动作（对齐 [F6] `CAB_Collector_Tactical.lua` 与《03》§2.2）。

    说明：
        - `action_type` 覆盖 V1 8 类战术动作与 M1-V2 31 类扩展单位任务（建城/改良/升级/核武/伟人技能等）；
        - `combat_preview` 在 M1-V2 中除目标摘要外，可附带精确战损预测字段：
          `predicted_attacker_damage`、`predicted_defender_damage`、
          `attacker_strength`、`defender_strength`、`modifiers`。
    """

    action_id: str
    action_type: UnitCandidateActionTypeLiteral
    target_x: int
    target_y: int
    estimated_cost_moves: float = Field(default=0.0, ge=0.0)
    combat_preview: dict[str, Any] | None = None
    note: str = ""
    mission_category: str | None = None
    build_type: str | None = None
    build_turns: int | None = None
    upgrade_unit_type: str | None = Field(
        default=None,
        validation_alias=AliasChoices("upgrade_unit_type", "upgrade_to_unit_type"),
    )
    upgrade_cost: int | None = None
    target_city_id: int | None = None


class UnitTacticalContextDTO(Civ5BaseDTO):
    """指定单位局部战场网格与合法候选动作集合（对齐 `BuildUnitContextAndCandidates` [F6]）。"""

    unit: UnitSummaryDTO
    surrounding_tiles: list[TileDTO] = Field(default_factory=list)
    candidate_actions: list[CandidateActionDTO] = Field(default_factory=list)


class EconomyDTO(Civ5BaseDTO):
    """帝国宏观经济与战略/奢侈资源储量数据结构（对齐 `CAB_Collector.GetEmpireEconomy` [F1]）。

    说明：
        当调用 `get_empire_intel(..., include_details=True)` 时，额外填充
        `gold_breakdown`（财政收支分项明细）与 `resource_details`（战略/奢侈资源完整账本）。
    """

    gold: int = 0
    gold_per_turn: int = 0
    science_per_turn: int = 0
    culture_per_turn: int = 0
    faith_per_turn: int = 0
    faith_total: int = 0
    happiness: int = 0
    is_golden_age: bool = False
    strategic_resources: dict[str, int] = Field(default_factory=dict)
    luxury_resources: dict[str, int] = Field(default_factory=dict)
    gold_breakdown: dict[str, Any] | None = None
    resource_details: dict[str, Any] | None = None


class VisibilitySummaryDTO(Civ5BaseDTO):
    """全图可见敌军与已探索非己方城市汇总（对齐 `CAB_Collector.GetVisibilitySummary` [F2]）。"""

    visible_enemies: list[EnemyUnitDTO] = Field(default_factory=list)
    visible_enemy_cities: list[EnemyCityDTO] = Field(default_factory=list)


class EmpireIntelDTO(Civ5BaseDTO):
    """MCP 工具 `get_empire_intel` 统一返回模型（按 `scope` 组合经济与视野）。"""

    scope: EmpireIntelScopeLiteral = "ALL"
    economy: EconomyDTO | None = None
    visibility: VisibilitySummaryDTO | None = None


class CityBasicInfoDTO(Civ5BaseDTO):
    """深度城市查询中的城市基础属性与状态标记（对齐 `GetCityDetail.city` [F7]）。"""

    city_id: int
    name: str
    x: int
    y: int
    pop: int = Field(ge=0)
    hp: int = Field(ge=0)
    max_hp: int = Field(default=200, ge=1)
    combat_str: int = Field(default=0, ge=0)
    is_capital: bool = False
    is_puppet: bool = False
    is_occupied: bool = False
    is_in_resistance: bool = False
    is_razing: bool = False


class CityDetailYieldsDTO(Civ5BaseDTO):
    """深度城市查询中的分项产出与人口增长回合（对齐 `GetCityDetail.yields` [F7]，停滞/饥荒为 -1）。"""

    food: int = 0
    food_net: int = 0
    turns_to_growth: int = -1
    production: int = 0
    gold: int = 0
    science: int = 0
    culture: int = 0
    faith: int = 0


class ProductionStateDTO(Civ5BaseDTO):
    """城市当前生产队列状态（对齐 `GetCityDetail.production_state` [F7]）。"""

    current_item: str = "NONE"
    order_queue_length: int = Field(default=0, ge=0)
    turns_left: int = -1


class BuiltBuildingDTO(Civ5BaseDTO):
    """城市已建成真实建筑条目（对齐 `GetCityDetail.built_buildings` [F7]）。"""

    building_id: int
    building_type: str
    name: str
    count: int = Field(default=1, ge=1)


class CityRangedTargetDTO(Civ5BaseDTO):
    """城防远程炮击合法目标条目（对齐 `GetCityDetail.ranged_attack_targets` [F7]）。"""

    x: int
    y: int
    distance: int = Field(ge=1)
    enemy_id: str
    unit_type: str
    hp: int = Field(ge=0)
    owner_id: int
    owner_name: str
    is_barbarian: bool = False


class PurchasableBuildingDTO(Civ5BaseDTO):
    """城市可购买建筑报价条目（对齐 `GetCityDetail.purchasable_buildings` [F7]）。"""

    building_id: int
    building_type: str
    name: str
    gold_cost: int = Field(default=0, ge=0)
    faith_cost: int = Field(default=0, ge=0)
    can_afford_gold_now: bool = False
    can_afford_faith_now: bool = False


class PurchasableUnitDTO(Civ5BaseDTO):
    """城市可购买单位报价条目（对齐 `GetCityDetail.purchasable_units` [F7]）。"""

    unit_type_id: int
    unit_type: str
    name: str
    gold_cost: int = Field(default=0, ge=0)
    faith_cost: int = Field(default=0, ge=0)
    can_afford_gold_now: bool = False
    can_afford_faith_now: bool = False


class PurchasablePlotDTO(Civ5BaseDTO):
    """城市可购买领土地块报价条目（对齐 `GetCityDetail.purchasable_plots` [F7]）。"""

    x: int
    y: int
    gold_cost: int = Field(default=0, ge=0)
    can_afford_now: bool = False
    terrain: str
    feature: str | None = None
    is_hills: bool = False
    resource_type: str | None = None


class CityDetailDTO(Civ5BaseDTO):
    """单座己方城市深度内政、城防目标与购买报价全量模型（对齐 `CAB_Collector.GetCityDetail` [F7]）。"""

    city: CityBasicInfoDTO
    yields: CityDetailYieldsDTO
    production_state: ProductionStateDTO
    garrison_unit_id: int | None = None
    built_buildings: list[BuiltBuildingDTO] = Field(default_factory=list)
    ranged_attack_targets: list[CityRangedTargetDTO] = Field(default_factory=list)
    purchasable_buildings: list[PurchasableBuildingDTO] = Field(default_factory=list)
    purchasable_units: list[PurchasableUnitDTO] = Field(default_factory=list)
    purchasable_plots: list[PurchasablePlotDTO] = Field(default_factory=list)


class TechOptionDTO(Civ5BaseDTO):
    """科研科技条目（兼容 `GetResearchOptions` [F8] 中 `current_research` 与 `available_techs`）。"""

    tech_id: int
    tech_type: str
    name: str
    era: str = ""
    cost: int = Field(default=0, ge=0)
    progress: int = Field(default=0, ge=0)
    turns_left: int = 0
    is_current: bool = False
    grid_x: int = 0
    grid_y: int = 0


class ResearchOptionsDTO(Civ5BaseDTO):
    """玩家当前科研状态与合法可选科技清单（对齐 `CAB_Collector.GetResearchOptions` [F8]）。"""

    science_disabled: bool = False
    science_per_turn: int = 0
    overflow_research: int = 0
    free_techs_available: int = Field(default=0, ge=0)
    is_free_tech_pending: bool = False
    current_research: TechOptionDTO | None = None
    available_techs: list[TechOptionDTO] = Field(default_factory=list)
    researched_techs: list[str] = Field(default_factory=list)


class PolicyBranchDTO(Civ5BaseDTO):
    """常规社会政策分支状态条目（对齐 `GetPolicyOptions.policy_branches` [F9]）。"""

    branch_id: int
    branch_type: str
    name: str
    era_prereq: str | None = None
    era_met: bool = True
    unlocked: bool = False
    finished: bool = False
    blocked: bool = False
    can_unlock_now: bool = False


class UnlockableBranchDTO(Civ5BaseDTO):
    """当前可开启的常规社会政策分支条目（对齐 `CAB_Collector.GetPolicyOptions` [F9] 实装）。"""

    branch_id: int
    branch_type: str
    name: str
    help: str = ""


class PolicyOptionDTO(Civ5BaseDTO):
    """当前可采纳的政策或意识形态信条条目（对齐 `GetPolicyOptions.adoptable_policies` [F9]）。"""

    policy_id: int
    policy_type: str
    name: str
    branch_type: str = ""
    is_tenet: bool = False
    level: int = Field(default=0, ge=0)
    help: str = ""


class PolicyOptionsDTO(Civ5BaseDTO):
    """社会政策文化余额、分支状态与可采纳清单（对齐 `CAB_Collector.GetPolicyOptions` [F9]）。"""

    policies_disabled: bool = False
    culture: int = 0
    culture_per_turn: int = 0
    next_policy_cost: int = Field(default=0, ge=0)
    free_policies: int = Field(default=0, ge=0)
    free_tenets: int = Field(default=0, ge=0)
    num_cities: int = Field(default=0, ge=0)
    can_adopt_now: bool = False
    ideology_branch_id: int | None = None
    ideology_branch_type: str | None = None
    policy_branches: list[PolicyBranchDTO] = Field(default_factory=list)
    unlockable_branches: list[UnlockableBranchDTO] = Field(default_factory=list)
    adoptable_policies: list[PolicyOptionDTO] = Field(default_factory=list)
    adopted_policies: list[str] = Field(default_factory=list)


class EarnedPromotionDTO(Civ5BaseDTO):
    """单位已获得晋升条目（对齐 `CAB_Collector.GetUnitPromotions.earned_promotions` [F10] 实装）。"""

    promotion_id: int
    promotion_type: str
    name: str
    help: str = ""


class PromotionOptionDTO(EarnedPromotionDTO):
    """单位当前可获取晋升选项条目（对齐 `GetUnitPromotions.available_promotions` [F10]）。"""

    is_insta_heal: bool = False


class UnitPromotionsDTO(Civ5BaseDTO):
    """指定己方单位经验、等级与晋升选项状态（对齐 `CAB_Collector.GetUnitPromotions` [F10]）。"""

    unit_id: int
    unit_type: str
    name: str
    hp: int = Field(ge=0)
    max_hp: int = Field(default=100, ge=1)
    level: int = Field(ge=1)
    experience: int = Field(ge=0)
    experience_needed: int = Field(ge=0)
    is_promotion_ready: bool = False
    can_promote: bool = False
    earned_promotions: list[EarnedPromotionDTO] = Field(default_factory=list)
    available_promotions: list[PromotionOptionDTO] = Field(default_factory=list)


class ProgressionOptionsDTO(Civ5BaseDTO):
    """MCP 工具 `get_progression_options` 统一返回模型（按 `scope` 聚合科研/政策/晋升）。"""

    scope: ProgressionScopeLiteral = "ALL"
    research: ResearchOptionsDTO | None = None
    policy: PolicyOptionsDTO | None = None
    unit_promotions: UnitPromotionsDTO | None = None


__all__ = [
    "BuiltBuildingDTO",
    "CandidateActionDTO",
    "CityBasicInfoDTO",
    "CityDetailDTO",
    "CityDetailYieldsDTO",
    "CityRangedTargetDTO",
    "CitySummaryDTO",
    "CityYieldsDTO",
    "EarnedPromotionDTO",
    "EconomyDTO",
    "EmpireIntelDTO",
    "EndTurnStatusDTO",
    "EnemyCityDTO",
    "EnemyUnitDTO",
    "PolicyBranchDTO",
    "PolicyOptionDTO",
    "PolicyOptionsDTO",
    "ProductionStateDTO",
    "ProgressionOptionsDTO",
    "PromotionOptionDTO",
    "PurchasableBuildingDTO",
    "PurchasablePlotDTO",
    "PurchasableUnitDTO",
    "ResearchOptionsDTO",
    "TechOptionDTO",
    "TileDTO",
    "TurnOverviewDTO",
    "UnitPromotionsDTO",
    "UnitSummaryDTO",
    "UnitTacticalContextDTO",
    "UnlockableBranchDTO",
    "VisibilitySummaryDTO",
]

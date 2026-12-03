"""BNW 特色世界系统共享 DTO 契约层（`M2V2-WPE`）。

模块职责：
    严格对齐模块 1 M1-V2 `WP-E`（`CAB_Collector_World.lua` L1-L1464、
    `CAB_Executor_World.lua` L1-L1212 与 `CAB_Dispatcher.lua` L1875-L2017）全部 9 项
    IPC 接口的数据契约模型，为 M2~M6 提供强类型不可变 Pydantic v2 DTO：
    1. `get_trade_routes_overview`
    2. `get_espionage_overview`
    3. `get_world_congress_overview`
    4. `get_culture_and_tourism_overview`
    5. `get_victory_and_demographics`
    6. `manage_trade_unit`
    7. `manage_espionage`
    8. `execute_world_congress_action`
    9. `manage_great_works`

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.common` / `.domestic`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
    - 严禁包含任何磁盘/网络 I/O、环境变量读取、全局可变运行态或业务逻辑；
    - 严禁二次除 100：商路产出浮点数值已由 Lua 完成 `/ 100` 换算并截断至 2 位小数，M2 原样透传；
    - 严守战争迷雾红线（`M2-R02`）：所有 F9 人口统计极值归属、得分榜、议会成员、文化影响矩阵、
      可交换巨作与科技胜利进度均严格对未遇文明脱敏（`player_id=None`、`civ_name="UNKNOWN"`）；
    - 本模块额外包含 `M2V2-WPF` Oracle 后台评判通道与强制审计记录 DTO（仅限 CLI，严禁注册于 MCP Server）。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .common import Civ5BaseDTO
from .domestic import PublicOpinionTypeLiteral

# ---------------------------------------------------------------------------
# WP-E 强类型枚举字面量（10 个）
# ---------------------------------------------------------------------------

TradeConnectionTypeLiteral = Literal[
    "INTERNATIONAL",
    "FOOD",
    "PRODUCTION",
    "UNKNOWN",
]
"""商路连接类型字面量（对齐 `resolveTradeConnectionName`）。"""

TradeDomainLiteral = Literal["LAND", "SEA", "AIR", "UNKNOWN"]
"""商路通行域字面量（对齐 `resolveDomainName`，区分陆路商队与海路货船）。"""

TradeDestinationCategoryLiteral = Literal["DOMESTIC", "MAJOR_CIV", "CITY_STATE"]
"""候选商路目标归属分类字面量（国内城市 / 主要文明 / 城邦）。"""

TradeUnitOperationLiteral = Literal["ESTABLISH_ROUTE", "CHANGE_HOME_CITY"]
"""商路单位写操作类型字面量（建立商路 / 更换母城）。"""

EspionageOperationLiteral = Literal[
    "MOVE_SPY",
    "STAGE_COUP",
    "STEAL_TECH",
    "SHARE_INTRIGUE",
]
"""间谍系统写操作类型字面量（调动间谍 / 城邦政变 / 偷取科技 / 分享密谋）。"""

WorldCongressOperationLiteral = Literal[
    "PROPOSE_ENACT",
    "PROPOSE_REPEAL",
    "VOTE",
    "DIPLO_VOTE",
]
"""世界议会写操作类型字面量（提案颁布 / 提案废除 / 投票或弃权 / 外交胜利投票）。"""

WorldCongressDirectionLiteral = Literal["ENACT", "REPEAL"]
"""世界议会提案与投票方向字面量（颁布 / 废除）。"""

GreatWorkOperationLiteral = Literal["MOVE", "SET_SWAPPABLE", "SWAP"]
"""巨作管理写操作类型字面量（移动重排槽位 / 设置挂牌可交换 / 跨国交换）。"""

InfluenceLevelLiteral = Literal[
    "UNKNOWN",
    "EXOTIC",
    "FAMILIAR",
    "POPULAR",
    "INFLUENTIAL",
    "DOMINANT",
]
"""文化影响力等级字面量（对齐 `resolveInfluenceLevelName`）。"""

GreatWorkSwapCategoryLiteral = Literal["WRITING", "ART", "ARTIFACT", "MUSIC"]
"""全球可交换巨作分类字面量（文学/艺术/文物/音乐；原生文学槽位名为 `GREAT_WORK_LITERATURE`，兼容 `GREAT_WORK_CLASS_WRITING`）。"""


# ---------------------------------------------------------------------------
# 1. 商路系统总览 DTO（`get_trade_routes_overview`）
# ---------------------------------------------------------------------------


class TradeRouteDTO(Civ5BaseDTO):
    """单条现行商路（己方发出或他国发来）DTO（对齐 `serializeTradeRouteRow`）。

    注意：所有金币、科研、粮食、产能浮点数值已由模块 1 Lua 完成 `/ 100` 换算，严禁二次除 100。
    """

    from_player_id: int | None = None
    to_player_id: int | None = None
    from_civ_name: str = ""
    to_civ_name: str = ""
    from_city_id: int | None = None
    to_city_id: int | None = None
    from_city_name: str = ""
    to_city_name: str = ""
    from_x: int | None = None
    from_y: int | None = None
    to_x: int | None = None
    to_y: int | None = None
    domain_id: int | None = None
    domain: TradeDomainLiteral = "UNKNOWN"
    turns_left: int = 0
    from_gold_per_turn: float = 0.0
    to_gold_per_turn: float = 0.0
    from_science: float = 0.0
    to_science: float = 0.0
    from_food: float = 0.0
    to_food: float = 0.0
    from_production: float = 0.0
    to_production: float = 0.0
    from_religion_id: int | None = None
    from_religion_pressure: int = 0
    to_religion_id: int | None = None
    to_religion_pressure: int = 0


class TradeUnitDTO(Civ5BaseDTO):
    """己方存活商路单位（商队/货船）摘要 DTO。"""

    unit_id: int
    unit_type: str = ""
    domain_id: int | None = None
    domain: TradeDomainLiteral = "UNKNOWN"
    x: int = 0
    y: int = 0
    home_city_id: int | None = None
    home_city_name: str = ""
    is_ready_to_move: bool = False
    moves_left: float = 0.0


class PotentialTradeDestDTO(Civ5BaseDTO):
    """指定商路单位的单条合法候选目标路线报价单 DTO。

    注意：`my_gold` / `their_gold` / `my_science` / `my_food` / `my_production` 等
    产出浮点数值已由 Lua 完成 `/ 100` 换算，严禁二次除 100。
    """

    target_x: int
    target_y: int
    target_city_id: int | None = None
    target_city_name: str = ""
    target_owner_id: int | None = None
    target_civ_name: str = ""
    category: TradeDestinationCategoryLiteral = "MAJOR_CIV"
    trade_connection_type_id: int | None = None
    trade_connection_type: TradeConnectionTypeLiteral = "UNKNOWN"
    domain_id: int | None = None
    domain: TradeDomainLiteral = "UNKNOWN"
    my_gold: float = 0.0
    their_gold: float = 0.0
    my_science: float = 0.0
    their_science: float = 0.0
    my_food: float = 0.0
    their_food: float = 0.0
    my_production: float = 0.0
    their_production: float = 0.0
    from_religion_id: int | None = None
    from_pressure: int = 0
    to_religion_id: int | None = None
    to_pressure: int = 0


class PotentialHomeCityDTO(Civ5BaseDTO):
    """指定商路单位可迁往的新母城候选项 DTO。"""

    city_id: int
    name: str = ""
    x: int = 0
    y: int = 0
    is_coastal: bool = False


class TradeRoutesOverviewDTO(Civ5BaseDTO):
    """商路系统总览 DTO（对齐 `CAB_Collector.GetTradeRoutesOverview`）。"""

    num_routes_used: int = 0
    num_routes_available: int = 0
    active_routes: list[TradeRouteDTO] = Field(default_factory=list)
    incoming_routes: list[TradeRouteDTO] = Field(default_factory=list)
    trade_units: list[TradeUnitDTO] = Field(default_factory=list)
    queried_unit_id: int | None = None
    potential_destinations: list[PotentialTradeDestDTO] = Field(default_factory=list)
    potential_home_cities: list[PotentialHomeCityDTO] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 2. 间谍系统总览 DTO（`get_espionage_overview`）
# ---------------------------------------------------------------------------


class SpyInfoDTO(Civ5BaseDTO):
    """单名己方间谍/外交官态势 DTO。"""

    agent_index: int
    name: str = ""
    rank: int = 0
    rank_name: str = ""
    state_key: str = ""
    state_text: str = ""
    turns_left: int = -1
    is_diplomat: bool = False
    city_x: int | None = None
    city_y: int | None = None
    city_id: int | None = None
    city_name: str = ""
    city_owner_id: int | None = None
    can_stage_coup: bool = False
    coup_chance: int = 0


class EspionageCityTargetDTO(Civ5BaseDTO):
    """间谍可派驻城市池条目 DTO。"""

    player_id: int | None = None
    civ_name: str = ""
    city_id: int | None = None
    city_name: str = ""
    potential: int = 0
    population: int = 0
    is_capital: bool = False
    has_spy: bool = False
    can_be_diplomat: bool = False


class IntrigueMessageDTO(Civ5BaseDTO):
    """历史密谋情报消息条目 DTO。"""

    discovering_player_id: int | None = None
    turn: int = 0
    message: str = ""


class ShareableIntrigueDTO(Civ5BaseDTO):
    """当前可向目标已遇文明分享的最近密谋条目 DTO。"""

    target_player_id: int
    target_civ_name: str = ""
    plotter_player_id: int
    intrigue_type: int | None = None


class StealableTechDTO(Civ5BaseDTO):
    """单条可偷取科技候选项 DTO。"""

    tech_id: int
    tech_type: str = ""
    name: str = ""
    cost: int = 0


class PendingStealTechTargetDTO(Civ5BaseDTO):
    """单个待偷取科技的目标文明及候选科技列表 DTO。"""

    target_player_id: int
    target_civ_name: str = ""
    num_techs_to_steal: int = 0
    stealable_techs: list[StealableTechDTO] = Field(default_factory=list)


class EspionageOverviewDTO(Civ5BaseDTO):
    """间谍系统总览 DTO（对齐 `CAB_Collector.GetEspionageOverview`）。"""

    espionage_enabled: bool = True
    spies: list[SpyInfoDTO] = Field(default_factory=list)
    city_targets: list[EspionageCityTargetDTO] = Field(default_factory=list)
    intrigue_messages: list[IntrigueMessageDTO] = Field(default_factory=list)
    shareable_intrigues: list[ShareableIntrigueDTO] = Field(default_factory=list)
    pending_steal_techs: list[PendingStealTechTargetDTO] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 3. 世界议会总览 DTO（`get_world_congress_overview`）
# ---------------------------------------------------------------------------


class LeagueDecisionChoiceDTO(Civ5BaseDTO):
    """世界议会提案或投票二级决策可选项 DTO。"""

    choice_id: int
    text: str = ""


class LeagueMemberDTO(Civ5BaseDTO):
    """世界议会成员国票数摘要 DTO（未遇文明 `player_id=None`、`civ_name="UNKNOWN"`）。"""

    player_id: int | None = None
    civ_name: str = "UNKNOWN"
    is_host: bool = False
    total_votes: int = 0
    remaining_votes: int = 0
    spent_votes: int = 0


class LeagueActiveResolutionDTO(Civ5BaseDTO):
    """已生效的世界议会决议 DTO（同时复用为可提废除决议条目）。"""

    resolution_id: int
    resolution_type_id: int | None = None
    resolution_type: str = ""
    name: str = ""
    choice_data: int = -1
    can_propose_repeal: bool = False


class LeaguePendingProposalDTO(Civ5BaseDTO):
    """待表决或搁置中的世界议会提案 DTO。"""

    resolution_id: int
    resolution_type_id: int | None = None
    resolution_type: str = ""
    direction: WorldCongressDirectionLiteral = "ENACT"
    on_hold: bool = False
    proposer_player_id: int | None = None
    proposer_choice: int = -1
    voter_decision: str = "RESOLUTION_DECISION_YES_OR_NO"
    voter_choices: list[LeagueDecisionChoiceDTO] = Field(default_factory=list)
    name: str = ""


class LeagueProposableEnactDTO(Civ5BaseDTO):
    """当前可提交颁布的世界议会决议候选项 DTO。"""

    resolution_type_id: int | None = None
    resolution_type: str = ""
    name: str = ""
    proposer_decision: str = "RESOLUTION_DECISION_NONE"
    valid_choices: list[LeagueDecisionChoiceDTO] = Field(default_factory=list)


class LeagueWorldProjectDTO(Civ5BaseDTO):
    """世界工程（世界博览会/国际运动会/国际空间站）进度 DTO。"""

    project_id: int
    project_type: str = ""
    name: str = ""
    is_active: bool = False
    is_complete: bool = False
    my_contribution: int = 0
    progress_percent: int = 0


class WorldCongressVoteAllocationDTO(Civ5BaseDTO):
    """世界议会批量投票的单条票数分配入参校验 DTO（对齐 `CAB_Executor_World.lua`）。"""

    direction: WorldCongressDirectionLiteral = "ENACT"
    resolution_id: int
    votes: int
    choice: int = -1


class WorldCongressOverviewDTO(Civ5BaseDTO):
    """世界议会总览 DTO（对齐 `CAB_Collector.GetWorldCongressOverview`）。"""

    league_founded: bool = False
    league_id: int | None = None
    league_name: str = ""
    is_united_nations: bool = False
    host_player_id: int | None = None
    turns_until_session: int = -1
    turns_until_victory_session: int = -1
    my_remaining_votes: int = 0
    my_spent_votes: int = 0
    my_remaining_proposals: int = 0
    can_propose_now: bool = False
    members: list[LeagueMemberDTO] = Field(default_factory=list)
    active_resolutions: list[LeagueActiveResolutionDTO] = Field(default_factory=list)
    pending_proposals: list[LeaguePendingProposalDTO] = Field(default_factory=list)
    proposable_enact_resolutions: list[LeagueProposableEnactDTO] = Field(default_factory=list)
    proposable_repeal_resolutions: list[LeagueActiveResolutionDTO] = Field(default_factory=list)
    world_projects: list[LeagueWorldProjectDTO] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 4. 文化旅游与巨作总览 DTO（`get_culture_and_tourism_overview`）
# ---------------------------------------------------------------------------


class GreatWorkDetailDTO(Civ5BaseDTO):
    """单件巨作详情 DTO（未遇创作者文明严格脱敏）。"""

    work_index: int
    great_work_type_id: int | None = None
    great_work_type: str = ""
    great_work_class_id: int | None = None
    great_work_class: str = ""
    name: str = ""
    creator_player_id: int | None = None
    creator_civ_name: str = "UNKNOWN"
    era_id: int | None = None
    era_type: str = ""
    era_short: str = ""


class GreatWorkSlotItemDTO(Civ5BaseDTO):
    """建筑内单个巨作槽位 DTO（`work_index=-1` 与 `work=None` 表示空槽位）。"""

    slot_index: int
    work_index: int = -1
    work: GreatWorkDetailDTO | None = None


class GreatWorkBuildingSlotsDTO(Civ5BaseDTO):
    """己方单座城市单个含巨作槽位建筑（含主题化加成）DTO。"""

    city_id: int
    city_name: str = ""
    building_id: int | None = None
    building_type: str = ""
    building_name: str = ""
    building_class_id: int | None = None
    building_class: str = ""
    slot_type: str = ""
    theming_bonus: int = 0
    slots: list[GreatWorkSlotItemDTO] = Field(default_factory=list)


class MySwappableWorksDTO(Civ5BaseDTO):
    """己方当前 4 类挂牌可交换巨作索引 DTO（`-1` 表示未挂牌）。"""

    writing_work_index: int = -1
    art_work_index: int = -1
    artifact_work_index: int = -1
    music_work_index: int = -1


class SwappableGreatWorkDTO(Civ5BaseDTO):
    """全球已遇文明当前挂牌可交换的单件巨作 DTO。"""

    owner_player_id: int
    owner_civ_name: str = ""
    swap_category: GreatWorkSwapCategoryLiteral = "WRITING"
    work: GreatWorkDetailDTO | None = None


class TourismInfluenceRowDTO(Civ5BaseDTO):
    """己方与单个已遇文明的双向文化影响力行 DTO。"""

    player_id: int
    civ_name: str = ""
    their_tourism: int = 0
    our_influence_on_them: int = 0
    our_influence_percent: int = 0
    our_influence_level: InfluenceLevelLiteral = "UNKNOWN"
    our_tourism_modifier: int = 0
    their_influence_on_us: int = 0
    their_influence_percent: int = 0
    their_influence_level: InfluenceLevelLiteral = "UNKNOWN"


class CultureTourismOverviewDTO(Civ5BaseDTO):
    """文化旅游与巨作总览 DTO（对齐 `CAB_Collector.GetCultureAndTourismOverview`）。"""

    my_tourism: int = 0
    public_opinion_type: PublicOpinionTypeLiteral | Literal["UNKNOWN"] = "UNKNOWN"
    public_opinion_unhappiness: int = 0
    preferred_ideology_branch_id: int | None = None
    influence_matrix: list[TourismInfluenceRowDTO] = Field(default_factory=list)
    my_great_work_slots: list[GreatWorkBuildingSlotsDTO] = Field(default_factory=list)
    my_swappable_works: MySwappableWorksDTO = Field(default_factory=MySwappableWorksDTO)
    global_swappable_works: list[SwappableGreatWorkDTO] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 5. F9 人口统计与五大胜利进度 DTO（`get_victory_and_demographics`）
# ---------------------------------------------------------------------------


class DemographicMetricDTO(Civ5BaseDTO):
    """F9 人口统计单项指标 DTO（未遇极值归属文明 `best/worst_player_id=None`、名称 `"UNKNOWN"`）。"""

    value: float = 0.0
    rank: int = 1
    total_civs: int = 0
    best_value: float = 0.0
    best_player_id: int | None = None
    best_civ_name: str = "UNKNOWN"
    average_value: float = 0.0
    worst_value: float = 0.0
    worst_player_id: int | None = None
    worst_civ_name: str = "UNKNOWN"


class DemographicsDTO(Civ5BaseDTO):
    """F9 人口统计学 8 项指标汇总 DTO。"""

    population: DemographicMetricDTO = Field(default_factory=DemographicMetricDTO)
    crop_yield: DemographicMetricDTO = Field(default_factory=DemographicMetricDTO)
    manufactured_goods: DemographicMetricDTO = Field(default_factory=DemographicMetricDTO)
    gnp: DemographicMetricDTO = Field(default_factory=DemographicMetricDTO)
    land: DemographicMetricDTO = Field(default_factory=DemographicMetricDTO)
    soldiers: DemographicMetricDTO = Field(default_factory=DemographicMetricDTO)
    approval: DemographicMetricDTO = Field(default_factory=DemographicMetricDTO)
    literacy: DemographicMetricDTO = Field(default_factory=DemographicMetricDTO)


class CivScoreDTO(Civ5BaseDTO):
    """单个存活文明总分与 9 项得分明细 DTO（未遇文明严格脱敏）。"""

    player_id: int | None = None
    is_met: bool = False
    civ_name: str = "UNKNOWN"
    leader_name: str = "UNKNOWN"
    total_score: int = 0
    score_cities: int = 0
    score_population: int = 0
    score_land: int = 0
    score_wonders: int = 0
    score_techs: int = 0
    score_future_tech: int = 0
    score_policies: int = 0
    score_great_works: int = 0
    score_religion: int = 0


class DominationVictoryDTO(Civ5BaseDTO):
    """征服胜利进度 DTO（严禁泄露敌方首都坐标）。"""

    enabled: bool = True
    my_original_capitals_controlled: int = 0
    total_original_capitals: int = 0


class ScienceCivProgressDTO(Civ5BaseDTO):
    """单个己方或已遇文明的科技胜利飞船进度 DTO。"""

    player_id: int
    civ_name: str = ""
    apollo_completed: bool = False
    spaceship_parts_completed: int = 0


class ScienceVictoryDTO(Civ5BaseDTO):
    """科技胜利进度 DTO。"""

    enabled: bool = True
    my_apollo_completed: bool = False
    my_spaceship_parts_completed: int = 0
    spaceship_parts_required: int = 6
    known_civs_progress: list[ScienceCivProgressDTO] = Field(default_factory=list)


class CulturalVictoryDTO(Civ5BaseDTO):
    """文化胜利进度 DTO。"""

    enabled: bool = True
    my_civs_influential_on: int = 0
    civs_needed: int = 0
    my_tourism: int = 0


class DiplomaticVictoryDTO(Civ5BaseDTO):
    """外交胜利进度 DTO。"""

    enabled: bool = True
    is_united_nations_active: bool = False
    votes_needed: int = 0
    my_total_votes: int = 0


class TimeVictoryDTO(Civ5BaseDTO):
    """时间胜利进度 DTO。"""

    enabled: bool = True
    current_turn: int = 0
    max_turns: int = 0


class VictoryProgressDTO(Civ5BaseDTO):
    """五大胜利条件进度汇总 DTO。"""

    domination: DominationVictoryDTO = Field(default_factory=DominationVictoryDTO)
    science: ScienceVictoryDTO = Field(default_factory=ScienceVictoryDTO)
    cultural: CulturalVictoryDTO = Field(default_factory=CulturalVictoryDTO)
    diplomatic: DiplomaticVictoryDTO = Field(default_factory=DiplomaticVictoryDTO)
    time: TimeVictoryDTO = Field(default_factory=TimeVictoryDTO)


class VictoryDemographicsDTO(Civ5BaseDTO):
    """F9 人口统计、各国得分榜与五大胜利进度总览 DTO（对齐 `GetVictoryAndDemographics`）。"""

    current_turn: int = 0
    max_turns: int = 0
    demographics: DemographicsDTO = Field(default_factory=DemographicsDTO)
    scores: list[CivScoreDTO] = Field(default_factory=list)
    victories: VictoryProgressDTO = Field(default_factory=VictoryProgressDTO)


# ---------------------------------------------------------------------------
# 6. WP-E 4 项写执行结果 DTO
# ---------------------------------------------------------------------------


class ManageTradeUnitResultDTO(Civ5BaseDTO):
    """商路单位操作（建立商路 / 更换母城）执行结果 DTO（对齐 `TRADE_UNIT` finalize）。"""

    applied: bool
    error_reason: str | None = None
    operation: TradeUnitOperationLiteral | str = ""
    unit_id: int
    target_x: int | None = None
    target_y: int | None = None
    routes_used_after: int = 0
    blocking_after: str = "UNKNOWN"
    settle_wait_ms: int = 0
    timed_out: bool = False


class ManageEspionageResultDTO(Civ5BaseDTO):
    """间谍操作（调动 / 政变 / 偷科技 / 分享密谋）执行结果 DTO（对齐 `ESPIONAGE_ACTION` finalize）。"""

    applied: bool
    error_reason: str | None = None
    operation: EspionageOperationLiteral | str = ""
    agent_index: int | None = None
    target_player_id: int | None = None
    target_city_id: int | None = None
    tech_id: int | None = None
    tech_type: str | None = None
    minor_ally_after: int | None = None
    blocking_after: str = "UNKNOWN"
    settle_wait_ms: int = 0
    timed_out: bool = False


class WorldCongressActionResultDTO(Civ5BaseDTO):
    """世界议会提案/投票/外交投票执行结果 DTO（对齐 `WORLD_CONGRESS_ACTION` finalize）。"""

    applied: bool
    error_reason: str | None = None
    operation: WorldCongressOperationLiteral | str = ""
    league_id: int | None = None
    remaining_votes_after: int = 0
    remaining_proposals_after: int = 0
    blocking_after: str = "UNKNOWN"
    settle_wait_ms: int = 0
    timed_out: bool = False


class ManageGreatWorksResultDTO(Civ5BaseDTO):
    """巨作槽位移动 / 挂牌 / 交换执行结果 DTO（对齐 `GREAT_WORK_ACTION` finalize）。"""

    applied: bool
    error_reason: str | None = None
    operation: GreatWorkOperationLiteral | str = ""
    settle_wait_ms: int = 0
    timed_out: bool = False


# =============================================================================
# 六、M2V2-WPF：Oracle 超人类后台评判通道与强制审计留痕（仅限 CLI，严禁注册 MCP）
# 精确对齐 CAB_Collector_World.lua 第 3 节（GetOracleEvalSnapshot）
# =============================================================================

OracleAuditOutcomeLiteral = Literal["OK", "DISABLED_BY_M1", "ERROR"]


class OracleGameStateDTO(Civ5BaseDTO):
    """Oracle 对局终态与胜负真值 DTO（对齐 `GetOracleEvalSnapshot.game_state`）。"""

    state_id: int | None = None
    state_name: str = "UNKNOWN"
    is_game_over: bool = False
    winner_team_id: int = -1
    victory_type_id: int = -1
    victory_type_name: str | None = None
    active_player_alive: bool = True
    active_player_won: bool = False


class OracleOwnerPlotCountDTO(Civ5BaseDTO):
    """Oracle 地图领土归属统计条目 DTO（对齐 `map_summary.owner_plot_counts[]`）。"""

    player_id: int
    plot_count: int = 0


class OracleMapSummaryDTO(Civ5BaseDTO):
    """Oracle 全局无迷雾地图宏观摘要 DTO（对齐 `collectOracleMapSummary`）。"""

    width: int = 0
    height: int = 0
    total_plots: int = 0
    land_plots: int = 0
    water_plots: int = 0
    active_player_revealed_plots: int = 0
    active_player_explored_ratio: float = 0.0
    barbarian_camp_count: int = 0
    natural_wonder_count: int = 0
    owner_plot_counts: list[OracleOwnerPlotCountDTO] = Field(default_factory=list)


class OracleCityDTO(Civ5BaseDTO):
    """Oracle 无迷雾城市明细 DTO（对齐 `major_civs[].cities[]`）。"""

    city_id: int
    name: str = ""
    x: int = -1
    y: int = -1
    population: int = 0
    is_capital: bool = False
    is_original_capital: bool = False
    is_puppet: bool = False
    hp: int = 0
    max_hp: int = 0
    strength: int = 0


class OracleUnitDTO(Civ5BaseDTO):
    """Oracle 无迷雾单位明细 DTO（对齐 `major_civs[].units[]`）。"""

    unit_id: int
    unit_type: str = ""
    x: int = -1
    y: int = -1
    hp: int = 0
    max_hp: int = 0
    is_combat: bool = False
    strength: int = 0
    ranged_strength: int = 0


class OracleDiploToActiveDTO(Civ5BaseDTO):
    """Oracle 对参考玩家的真实外交态度 DTO（含隐藏真实态度 `true_approach_name`）。"""

    is_met: bool = False
    is_at_war: bool = False
    has_dof: bool = False
    is_denounced_us: bool = False
    true_approach_id: int = -1
    true_approach_name: str = "UNKNOWN"
    approach_guess_id: int = -1
    approach_guess_name: str = "UNKNOWN"


class OracleMajorCivDTO(Civ5BaseDTO):
    """Oracle 单个存活主要文明无迷雾全量真值 DTO（对齐 `collectOracleMajorCivEntry`）。"""

    player_id: int
    team_id: int | None = None
    civ_name: str = ""
    leader_name: str = ""
    is_human: bool = False
    is_active_player: bool = False
    is_alive: bool = True
    era_id: int = 0
    era_name: str = "UNKNOWN"

    # 经济与产出真值
    gold: float = 0.0
    gold_per_turn: float = 0.0
    science_per_turn: float = 0.0
    culture_per_turn: float = 0.0
    faith: float = 0.0
    faith_per_turn: float = 0.0
    tourism: float = 0.0
    happiness: int = 0
    excess_happiness: int = 0
    golden_age_turns_left: int = 0

    # 规模与军力真值
    num_cities: int = 0
    total_population: int = 0
    real_population: int = 0
    num_plots: int = 0
    num_units: int = 0
    combat_unit_count: int = 0
    military_might: int = 0
    tech_count: int = 0
    policy_count: int = 0
    wonder_count: int = 0
    original_capitals_controlled: int = 0

    # 得分真值
    total_score: int = 0
    score_cities: int = 0
    score_population: int = 0
    score_land: int = 0
    score_wonders: int = 0
    score_techs: int = 0
    score_policies: int = 0
    score_religion: int = 0
    score_great_works: int = 0

    # 胜利进度真值
    apollo_completed: bool = False
    spaceship_parts_completed: int = 0
    civs_influential_on: int = 0
    league_votes: int = 0

    # 按需裁剪的可选明细区块
    diplomacy_to_active: OracleDiploToActiveDTO | None = None
    cities: list[OracleCityDTO] | None = None
    units: list[OracleUnitDTO] | None = None
    units_truncated: bool | None = None


class OracleMinorCivDTO(Civ5BaseDTO):
    """Oracle 存活城邦无迷雾真值 DTO（对齐 `collectOracleMinorCivs`）。"""

    player_id: int
    name: str = ""
    ally_id: int = -1
    active_player_influence: int = 0
    is_at_war_with_active: bool = False
    num_cities: int = 0
    num_units: int = 0


class OracleEvalFeaturesDTO(Civ5BaseDTO):
    """Oracle 后台评判与 Reward Shaping 聚合特征 DTO（对齐 `buildEvalFeatures`）。"""

    alive_major_count: int = 0
    active_score: int = 0
    active_score_rank: int = 1
    score_lead_over_best_rival: int = 0
    score_ratio_to_avg: float = 0.0
    active_military_might: int = 0
    military_rank: int = 1
    military_ratio_to_best_rival: float = 0.0
    active_science_per_turn: float = 0.0
    science_rank: int = 1
    active_tech_count: int = 0
    tech_lead_over_best_rival: int = 0
    active_population: int = 0
    active_cities: int = 0
    active_excess_happiness: int = 0
    active_gold: float = 0.0
    active_at_war_major_count: int = 0


class OracleEvalSnapshotDTO(Civ5BaseDTO):
    """Oracle 超人类后台评判快照总 DTO（对齐 `CAB_Collector.GetOracleEvalSnapshot`）。

    注意：
        本通道永久禁止注册为 MCP Tool，仅允许通过 `civ5-mcp oracle-snapshot` CLI
        在 M1 开启 `ENABLE_ORACLE_EVAL_CHANNEL = true` 且强制落盘审计日志后调用。
    """

    oracle_channel: bool = True
    turn: int = 0
    max_turns: int = 0
    active_player_id: int = 0
    game_state: OracleGameStateDTO = Field(default_factory=OracleGameStateDTO)
    map_summary: OracleMapSummaryDTO | None = None
    major_civs: list[OracleMajorCivDTO] = Field(default_factory=list)
    minor_civs: list[OracleMinorCivDTO] | None = None
    eval_features: OracleEvalFeaturesDTO = Field(default_factory=OracleEvalFeaturesDTO)


class OracleAuditRecordDTO(Civ5BaseDTO):
    """Oracle CLI 强制持久化审计日志单行 JSON 记录 DTO（写入 `oracle_audit.jsonl`）。"""

    timestamp_utc: str
    pid: int
    operator: str
    db_path: str
    query_params: dict[str, Any] = Field(default_factory=dict)
    outcome: OracleAuditOutcomeLiteral
    turn_number: int | None = None
    output_path: str | None = None
    latency_ms: float = 0.0
    error_summary: str | None = None


__all__: list[str] = [
    # 枚举字面量
    "EspionageOperationLiteral",
    "GreatWorkOperationLiteral",
    "GreatWorkSwapCategoryLiteral",
    "InfluenceLevelLiteral",
    "OracleAuditOutcomeLiteral",
    "TradeConnectionTypeLiteral",
    "TradeDestinationCategoryLiteral",
    "TradeDomainLiteral",
    "TradeUnitOperationLiteral",
    "WorldCongressDirectionLiteral",
    "WorldCongressOperationLiteral",
    # 商路
    "PotentialHomeCityDTO",
    "PotentialTradeDestDTO",
    "TradeRouteDTO",
    "TradeRoutesOverviewDTO",
    "TradeUnitDTO",
    # 间谍
    "EspionageCityTargetDTO",
    "EspionageOverviewDTO",
    "IntrigueMessageDTO",
    "PendingStealTechTargetDTO",
    "ShareableIntrigueDTO",
    "SpyInfoDTO",
    "StealableTechDTO",
    # 世界议会
    "LeagueActiveResolutionDTO",
    "LeagueDecisionChoiceDTO",
    "LeagueMemberDTO",
    "LeaguePendingProposalDTO",
    "LeagueProposableEnactDTO",
    "LeagueWorldProjectDTO",
    "WorldCongressOverviewDTO",
    "WorldCongressVoteAllocationDTO",
    # 文化旅游与巨作
    "CultureTourismOverviewDTO",
    "GreatWorkBuildingSlotsDTO",
    "GreatWorkDetailDTO",
    "GreatWorkSlotItemDTO",
    "MySwappableWorksDTO",
    "SwappableGreatWorkDTO",
    "TourismInfluenceRowDTO",
    # F9 统计与五大胜利
    "CivScoreDTO",
    "CulturalVictoryDTO",
    "DemographicMetricDTO",
    "DemographicsDTO",
    "DiplomaticVictoryDTO",
    "DominationVictoryDTO",
    "ScienceCivProgressDTO",
    "ScienceVictoryDTO",
    "TimeVictoryDTO",
    "VictoryDemographicsDTO",
    "VictoryProgressDTO",
    # 写执行结果
    "ManageEspionageResultDTO",
    "ManageGreatWorksResultDTO",
    "ManageTradeUnitResultDTO",
    "WorldCongressActionResultDTO",
    # Oracle 评判通道与审计留痕（M2V2-WPF）
    "OracleAuditRecordDTO",
    "OracleCityDTO",
    "OracleDiploToActiveDTO",
    "OracleEvalFeaturesDTO",
    "OracleEvalSnapshotDTO",
    "OracleGameStateDTO",
    "OracleMajorCivDTO",
    "OracleMapSummaryDTO",
    "OracleMinorCivDTO",
    "OracleOwnerPlotCountDTO",
    "OracleUnitDTO",
]

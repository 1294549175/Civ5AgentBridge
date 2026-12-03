"""宗教全系统、意识形态与非议会类硬阻塞共享 DTO 契约层（`M2V2-WPC`）。

模块职责：
    严格对齐模块 1 M1-V2 `WP-C`（`CAB_Collector_Domestic.lua` L540-L1546、
    `CAB_Executor_Domestic.lua` L500-L1581 与 `CAB_Dispatcher.lua` L1474-L1688）全部 8 项
    IPC 接口（`get_religion_overview`、`get_ideology_and_special_choices`、`found_pantheon`、
    `found_or_enhance_religion`、`set_faith_purchase_preference`、`choose_ideology`、
    `choose_free_great_person`、`choose_archaeology_action`）的数据契约模型，
    为 M2~M6 提供强类型 Pydantic v2 DTO。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.common`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
    - 严禁包含任何磁盘/网络 I/O、环境变量读取、全局可变运行态或业务逻辑；
    - 遵循 `DEV-05`：全部 Lua `nil` 可空键提供 `None` 或安全默认值，不做 `{}`/`[]` 隐式转换；
    - 严守战争迷雾红线（`M2-R02`）：`WorldReligionDTO` 对未遇文明匿名化（`founder_id=-1`、
      `founder_name="Unknown"`、`holy_city_x/y=None`）；`CityReligionDTO` 仅涵盖己方城市与当前
      视野可见他国城市；`AvailableIdeologyDTO.adopted_by_met_players` 仅暴露已遇文明 ID。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import Civ5BaseDTO

# ---------------------------------------------------------------------------
# WP-C 强类型枚举字面量（6 个）
# ---------------------------------------------------------------------------

BeliefCategoryLiteral = Literal[
    "PANTHEON",
    "FOUNDER",
    "FOLLOWER",
    "ENHANCER",
    "REFORMATION",
    "UNKNOWN",
]
"""宗教信条类别字面量（对齐 `resolveBeliefCategory`）。"""

ReligionActionModeLiteral = Literal["FOUND", "ENHANCE", "REFORMATION"]
"""创教 / 强化宗教 / 添加改革信条操作模式字面量（对齐 `FoundOrEnhanceReligion`）。"""

FaithPurchaseTypeLiteral = Literal["NONE", "SAVE_PROPHET", "UNIT", "BUILDING"]
"""自动信仰购买偏好简写类别字面量（对齐 `collectAvailableFaithPurchaseOptions`）。"""

PublicOpinionTypeLiteral = Literal[
    "CONTENT",
    "DISSIDENTS",
    "CIVIL_RESISTANCE",
    "REVOLUTIONARY_WAVE",
]
"""公众舆论意识形态倾向等级字面量（对齐 `resolvePublicOpinionName`）。"""

GreatPersonSourceLiteral = Literal["FREE", "FAITH", "MAYA"]
"""待选伟人来源类别字面量（自由伟人 / 信仰伟人 / 玛雅长计历）。"""

ArchaeologyChoiceNameLiteral = Literal[
    "LANDMARK",
    "ARTIFACT_PLAYER1",
    "ARTIFACT_PLAYER2",
    "CULTURAL_RENAISSANCE",
    "WRITTEN_ARTIFACT",
]
"""考古发掘 5 类抉择语义名称字面量（对齐 `ARCHAEOLOGY_NAME_BY_ID` 1..5）。"""


# ---------------------------------------------------------------------------
# 1. 宗教全系统总览 DTO（`get_religion_overview`）
# ---------------------------------------------------------------------------


class BeliefOptionDTO(Civ5BaseDTO):
    """单条宗教信条 DTO（用于已选信条与 5 类待选信条池，对齐 `serializeBeliefRow`）。"""

    belief_id: int
    belief_type: str
    category: BeliefCategoryLiteral = "UNKNOWN"
    name: str = ""
    description: str = ""


class HolyCitySummaryDTO(Civ5BaseDTO):
    """己方宗教圣城简要坐标与名称 DTO。"""

    city_id: int
    name: str = ""
    x: int
    y: int


class FaithPurchasePreferenceDTO(Civ5BaseDTO):
    """当前生效的自动信仰购买偏好 DTO（对齐 `GetReligionOverview` 第 3 节）。"""

    type_id: int = 0
    type_name: str = "NO_AUTOMATIC_FAITH_PURCHASE"
    item_id: int = 0
    item_type: str | None = None


class FaithPurchaseOptionDTO(Civ5BaseDTO):
    """当前可选的自动信仰购买条目 DTO（对齐 `collectAvailableFaithPurchaseOptions`）。"""

    purchase_type: FaithPurchaseTypeLiteral
    type_id: int
    item_id: int = 0
    item_type: str | None = None
    name: str = ""
    faith_cost: int = 0


class WorldReligionDTO(Civ5BaseDTO):
    """全球已创立宗教条目 DTO（迷雾红线：未遇文明匿名化，`founder_id=-1` 且圣城坐标为空）。"""

    religion_id: int
    religion_type: str | None = None
    name: str | None = None
    founder_id: int = -1
    founder_name: str = "Unknown"
    holy_city_name: str = "Unknown"
    holy_city_x: int | None = None
    holy_city_y: int | None = None
    num_cities_following: int = 0
    beliefs: list[BeliefOptionDTO] = Field(default_factory=list)


class AvailableReligionDTO(Civ5BaseDTO):
    """尚未被创立的可用宗教图标条目 DTO（已排除 `RELIGION_PANTHEON` 与已创宗教）。"""

    religion_id: int
    religion_type: str
    name: str = ""


class CityReligionFollowerDTO(Civ5BaseDTO):
    """单座城市中某一宗教的信徒人数与每回合宗教压力明细 DTO。"""

    religion_id: int
    religion_type: str | None = None
    religion_name: str | None = None
    followers: int = 0
    pressure_per_turn: int = 0
    trade_routes_adding_pressure: int = 0


class CityReligionDTO(Civ5BaseDTO):
    """单座己方城市或当前视野可见他国城市的宗教信徒分布 DTO（严守 `M2-R02`）。"""

    city_id: int
    owner_id: int
    name: str = ""
    x: int
    y: int
    population: int = 0
    is_holy_city: bool = False
    majority_religion_id: int | None = None
    majority_religion_type: str | None = None
    followers: list[CityReligionFollowerDTO] = Field(default_factory=list)


class PendingBeliefPoolsDTO(Civ5BaseDTO):
    """5 类当前可选信条池 DTO（万神殿 / 创教 / 信徒 / 强化 / 改革）。"""

    pantheon_beliefs: list[BeliefOptionDTO] = Field(default_factory=list)
    founder_beliefs: list[BeliefOptionDTO] = Field(default_factory=list)
    follower_beliefs: list[BeliefOptionDTO] = Field(default_factory=list)
    enhancer_beliefs: list[BeliefOptionDTO] = Field(default_factory=list)
    reformation_beliefs: list[BeliefOptionDTO] = Field(default_factory=list)


class ReligionOverviewDTO(Civ5BaseDTO):
    """完整宗教全系统态势总览 DTO（对齐 `CAB_Collector.GetReligionOverview`）。"""

    religion_disabled: bool = False
    faith: int = 0
    faith_per_turn: int = 0
    faith_from_cities: int = 0
    faith_from_minor_civs: int = 0
    faith_from_religion: int = 0
    min_faith_next_pantheon: int = 0
    min_faith_next_prophet: int = 0
    religions_still_to_found: int = 0
    can_create_pantheon_now: bool = False
    can_create_pantheon_ever: bool = False
    has_created_pantheon: bool = False
    pantheon_belief: BeliefOptionDTO | None = None
    has_created_religion: bool = False
    player_religion_id: int | None = None
    player_religion_type: str | None = None
    player_religion_name: str | None = None
    has_enhanced_religion: bool = False
    is_byzantine_bonus_belief: bool = False
    holy_city: HolyCitySummaryDTO | None = None
    player_beliefs: list[BeliefOptionDTO] = Field(default_factory=list)
    faith_purchase_preference: FaithPurchasePreferenceDTO = Field(
        default_factory=FaithPurchasePreferenceDTO
    )
    available_faith_purchase_options: list[FaithPurchaseOptionDTO] = Field(
        default_factory=list
    )
    world_religions: list[WorldReligionDTO] = Field(default_factory=list)
    available_religions: list[AvailableReligionDTO] = Field(default_factory=list)
    city_religions: list[CityReligionDTO] = Field(default_factory=list)
    pending_belief_pools: PendingBeliefPoolsDTO = Field(
        default_factory=PendingBeliefPoolsDTO
    )
    current_religion_blocking: str | None = None


# ---------------------------------------------------------------------------
# 2. 意识形态、三类伟人与考古发掘特殊抉择 DTO（`get_ideology_and_special_choices`）
# ---------------------------------------------------------------------------


class AvailableIdeologyDTO(Civ5BaseDTO):
    """可选意识形态条目 DTO（迷雾红线：`adopted_by_met_players` 仅列已遇文明 ID）。"""

    branch_id: int
    branch_type: str
    name: str = ""
    free_tenets_bonus: int = 0
    adopted_count: int = 0
    adopted_by_met_players: list[int] = Field(default_factory=list)


class IdeologyRevolutionDTO(Civ5BaseDTO):
    """意识形态革命切换态势与代价预测 DTO。"""

    can_revolution: bool = False
    public_opinion_type: PublicOpinionTypeLiteral = "CONTENT"
    public_opinion_unhappiness: int = 0
    preferred_ideology_id: int | None = None
    preferred_ideology_type: str | None = None
    preferred_ideology_name: str | None = None
    anarchy_turns: int = 2
    current_tenets_count: int = 0
    tenets_lost: int = 2


class IdeologyStatusDTO(Civ5BaseDTO):
    """玩家当前意识形态状态、首立候选清单与革命预测 DTO。"""

    current_ideology_id: int | None = None
    current_ideology_type: str | None = None
    current_ideology_name: str | None = None
    can_choose_ideology_now: bool = False
    available_ideologies: list[AvailableIdeologyDTO] = Field(default_factory=list)
    revolution: IdeologyRevolutionDTO = Field(default_factory=IdeologyRevolutionDTO)


class GreatPersonCandidateDTO(Civ5BaseDTO):
    """自由 / 信仰 / 玛雅伟人候选单位条目 DTO（含资格标记与不可选原因）。"""

    unit_id: int
    unit_type: str
    name: str = ""
    eligible: bool = True
    disabled_reason: str | None = None


class GreatPersonChoicesDTO(Civ5BaseDTO):
    """三类待选伟人计数与候选项汇总 DTO。"""

    pending_free_count: int = 0
    available_free_units: list[GreatPersonCandidateDTO] = Field(default_factory=list)
    pending_faith_count: int = 0
    available_faith_units: list[GreatPersonCandidateDTO] = Field(default_factory=list)
    pending_maya_count: int = 0
    is_free_maya_choice: bool = False
    available_maya_units: list[GreatPersonCandidateDTO] = Field(default_factory=list)


class ArchaeologyOptionDTO(Civ5BaseDTO):
    """考古挖掘单个合法抉择项 DTO（choice_id 1..5 与对应语义名）。"""

    choice_id: int = Field(ge=1, le=5)
    choice_name: ArchaeologyChoiceNameLiteral
    target_player_id: int | None = None


class ArchaeologyChoiceDTO(Civ5BaseDTO):
    """当前挂起考古发掘站点详情与合法抉择池 DTO。"""

    has_pending_dig: bool = False
    plot_x: int | None = None
    plot_y: int | None = None
    unit_id: int | None = None
    is_written_artifact: bool | None = None
    artifact_type_id: int | None = None
    artifact_type_name: str | None = None
    artifact_name: str | None = None
    artifact_era: str | None = None
    player1_id: int | None = None
    player2_id: int | None = None
    work_id: int | None = None
    written_culture_bonus: int | None = None
    has_art_slot: bool | None = None
    has_writing_slot: bool | None = None
    available_choices: list[ArchaeologyOptionDTO] = Field(default_factory=list)


class IdeologyAndSpecialChoicesDTO(Civ5BaseDTO):
    """意识形态、自由/信仰/玛雅伟人与考古发掘特殊抉择统一查询结果 DTO。"""

    blocking_type_name: str = "ENDTURN_BLOCKING_NONE"
    ideology: IdeologyStatusDTO = Field(default_factory=IdeologyStatusDTO)
    great_person_choices: GreatPersonChoicesDTO = Field(
        default_factory=GreatPersonChoicesDTO
    )
    archaeology: ArchaeologyChoiceDTO = Field(default_factory=ArchaeologyChoiceDTO)


# ---------------------------------------------------------------------------
# 3. WP-C 6 项写执行异步结算结果 DTO
# ---------------------------------------------------------------------------


class FoundPantheonResultDTO(Civ5BaseDTO):
    """创立万神殿结算结果 DTO（对齐 `FOUND_PANTHEON` 结算处理器）。"""

    applied: bool
    error_reason: str | None = None
    belief_id: int
    belief_type: str
    faith_before: int = 0
    faith_after: int = 0
    blocking_after: str = "UNKNOWN"
    settle_wait_ms: int = 0
    timed_out: bool = False


class FoundOrEnhanceReligionResultDTO(Civ5BaseDTO):
    """创立 / 强化宗教或添加改革信条结算结果 DTO（对齐 `RELIGION_ACTION` 结算处理器）。"""

    applied: bool
    error_reason: str | None = None
    mode: ReligionActionModeLiteral
    religion_id: int | None = None
    belief_count_before: int = 0
    belief_count_after: int = 0
    blocking_after: str = "UNKNOWN"
    settle_wait_ms: int = 0
    timed_out: bool = False


class SetFaithPurchasePrefResultDTO(Civ5BaseDTO):
    """设置自动信仰购买偏好结算结果 DTO（对齐 `FAITH_PURCHASE_PREF` 结算处理器）。"""

    applied: bool
    error_reason: str | None = None
    purchase_type: str
    item_id: int = 0
    item_type: str | None = None
    current_type_after: int = 0
    current_item_after: int = 0
    settle_wait_ms: int = 0
    timed_out: bool = False


class ChooseIdeologyResultDTO(Civ5BaseDTO):
    """首次选择或革命切换意识形态结算结果 DTO（对齐 `CHOOSE_IDEOLOGY` 结算处理器）。"""

    applied: bool
    error_reason: str | None = None
    is_revolution: bool = False
    ideology_branch_id: int | None = None
    ideology_branch_type: str | None = None
    free_tenets_after: int = 0
    blocking_after: str = "UNKNOWN"
    settle_wait_ms: int = 0
    timed_out: bool = False


class ChooseGreatPersonResultDTO(Civ5BaseDTO):
    """选择自由 / 信仰 / 玛雅伟人结算结果 DTO（对齐 `CHOOSE_GREAT_PERSON` 结算处理器）。"""

    applied: bool
    error_reason: str | None = None
    source_kind: GreatPersonSourceLiteral
    unit_id: int
    unit_type: str
    remaining_before: int = 0
    remaining_after: int = 0
    blocking_after: str = "UNKNOWN"
    settle_wait_ms: int = 0
    timed_out: bool = False


class ChooseArchaeologyResultDTO(Civ5BaseDTO):
    """提交考古发掘抉择结算结果 DTO（对齐 `CHOOSE_ARCHAEOLOGY` 结算处理器）。"""

    applied: bool
    error_reason: str | None = None
    choice_id: int = Field(ge=1, le=5)
    choice_name: ArchaeologyChoiceNameLiteral
    plot_x: int
    plot_y: int
    unit_id: int = -1
    blocking_after: str = "UNKNOWN"
    settle_wait_ms: int = 0
    timed_out: bool = False


__all__: list[str] = [
    "ArchaeologyChoiceDTO",
    "ArchaeologyChoiceNameLiteral",
    "ArchaeologyOptionDTO",
    "AvailableIdeologyDTO",
    "AvailableReligionDTO",
    "BeliefCategoryLiteral",
    "BeliefOptionDTO",
    "ChooseArchaeologyResultDTO",
    "ChooseGreatPersonResultDTO",
    "ChooseIdeologyResultDTO",
    "CityReligionDTO",
    "CityReligionFollowerDTO",
    "FaithPurchaseOptionDTO",
    "FaithPurchasePreferenceDTO",
    "FaithPurchaseTypeLiteral",
    "FoundOrEnhanceReligionResultDTO",
    "FoundPantheonResultDTO",
    "GreatPersonCandidateDTO",
    "GreatPersonChoicesDTO",
    "GreatPersonSourceLiteral",
    "HolyCitySummaryDTO",
    "IdeologyAndSpecialChoicesDTO",
    "IdeologyRevolutionDTO",
    "IdeologyStatusDTO",
    "PendingBeliefPoolsDTO",
    "PublicOpinionTypeLiteral",
    "ReligionActionModeLiteral",
    "ReligionOverviewDTO",
    "SetFaithPurchasePrefResultDTO",
    "WorldReligionDTO",
]

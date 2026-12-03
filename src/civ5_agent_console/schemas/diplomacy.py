"""主外交、双边交易、AI 外交弹窗与城邦外交共享纯 DTO 契约层（`M2V2-WPD`）。

模块职责：
    定义模块 2 V2 阶段 D（`M2V2-WPD`，对应模块 1 `CAB_Collector_Diplo.lua` 与
    `CAB_Executor_Diplo.lua`）新增 7 项标准 MCP 工具的共享输入/输出 Pydantic v2 强类型契约：
    1. `get_diplomacy_overview` -> `DiplomacyOverviewDTO`
    2. `get_pending_diplo_prompt` -> `PendingDiploPromptDTO`
    3. `get_city_states_overview` -> `CityStatesOverviewDTO`
    4. `propose_or_execute_deal` -> `ProposeDealResultDTO`（入参 `DealSpecDTO` / `DealItemSpecDTO`）
    5. `execute_diplomacy_action` -> `DiplomacyActionResultDTO`
    6. `respond_to_diplo_prompt` -> `RespondDiploPromptResultDTO`
    7. `execute_city_state_action` -> `CityStateActionResultDTO`

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.common`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
    - 严禁包含任何磁盘/网络 I/O、环境变量读取、全局可变运行态或业务逻辑；
    - 战争迷雾零泄露：未遇主要文明/城邦不导出，未遇主要文明盟友严格以 `ally_is_unmet=True`、
      `ally_name="UNMET"` 脱敏，未探索城邦首都或敌方城市坐标置为 `None`。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator

from .common import Civ5BaseDTO

# ---------------------------------------------------------------------------
# 1. 外交与城邦强类型枚举（100% 对齐 CAB_Executor_Diplo.lua 与 CAB_Collector_Diplo.lua）
# ---------------------------------------------------------------------------

DealItemTypeLiteral = Literal[
    "GOLD",
    "GPT",
    "GOLD_PER_TURN",
    "RESOURCE",
    "OPEN_BORDERS",
    "EMBASSY",
    "ALLOW_EMBASSY",
    "DEFENSIVE_PACT",
    "RESEARCH_AGREEMENT",
    "PEACE_TREATY",
    "CITY",
    "THIRD_PARTY_WAR",
    "THIRD_PARTY_PEACE",
]

DealEvaluateModeLiteral = Literal[
    "EQUALIZE",
    "WHAT_AI_WANTS",
    "WHAT_AI_GIVES",
]

DiplomacyActionTypeLiteral = Literal[
    "DECLARE_WAR",
    "MAKE_DOF",
    "DENOUNCE",
    "DEMAND",
    "COOP_WAR_OFFER",
    "SHARE_INTRIGUE",
    "DISCUSS_DONT_SETTLE",
    "DISCUSS_STOP_DIGGING",
    "DISCUSS_STOP_RELIGION",
    "DISCUSS_STOP_SPYING",
]

DiploPromptResponseActionLiteral = Literal[
    "ACCEPT_DEAL",
    "REJECT_DEAL",
    "COUNTER_DEAL",
    "EQUALIZE_DEAL",
    "REFUSE_DEMAND",
    "REFUSE_REQUEST",
    "DISCUSS_RESPONSE",
    "LEAVE",
]

CityStateActionTypeLiteral = Literal[
    "GIFT_GOLD",
    "GIFT_UNIT",
    "GIFT_TILE_IMPROVEMENT",
    "PLEDGE_PROTECTION",
    "REVOKE_PROTECTION",
    "BULLY_GOLD",
    "BULLY_UNIT",
    "BUYOUT",
    "MAKE_PEACE",
    "TOGGLE_UNIT_SPAWNING",
]

TradeResourceUsageLiteral = Literal["LUXURY", "STRATEGIC"]


# ---------------------------------------------------------------------------
# 2. 双边交易单输入与 ScratchDeal 快照契约
# ---------------------------------------------------------------------------


class DealItemSpecDTO(Civ5BaseDTO):
    """单条双边交易单输入项（严格对齐 `CAB_Executor_Diplo.lua:addSingleDealItem`）。

    说明：
        支持全部 11 类原生 Deal 条目及常见别名（`GPT`/`GOLD_PER_TURN`、`EMBASSY`/`ALLOW_EMBASSY`）。
        通过 `@model_validator` 在提交至 Lua 前严格拦截缺失字段或非法数值，避免脏交易单。
    """

    type: DealItemTypeLiteral
    amount: int | None = None
    duration: int | None = Field(default=None, ge=1)
    resource: str | int | None = None
    x: int | None = None
    y: int | None = None
    city_id: int | None = None
    third_party_player_id: int | None = None
    third_party_team: int | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalize_item_aliases(cls, data: Any) -> Any:
        """兼容 Lua 侧支持的字段别名（如 `item_type` / `gold` / `gpt` / `resource_type` / `city_x`）。"""
        if not isinstance(data, dict):
            return data
        copied = dict(data)
        raw_type = copied.get("type") or copied.get("item_type")
        if isinstance(raw_type, str) and raw_type.strip():
            copied["type"] = raw_type.strip().upper()
        if copied.get("amount") is None:
            for alt_key in ("gold", "gpt", "gold_per_turn"):
                if copied.get(alt_key) is not None:
                    copied["amount"] = copied[alt_key]
                    break
        if copied.get("resource") is None:
            for alt_key in ("resource_type", "resource_id"):
                if copied.get(alt_key) is not None:
                    copied["resource"] = copied[alt_key]
                    break
        if copied.get("x") is None and copied.get("city_x") is not None:
            copied["x"] = copied["city_x"]
        if copied.get("y") is None and copied.get("city_y") is not None:
            copied["y"] = copied["city_y"]
        return copied

    @model_validator(mode="after")
    def _validate_by_kind(self) -> DealItemSpecDTO:
        """按条目类型校验必填字段与正数边界。"""
        kind = self.type
        if kind in ("GOLD", "GPT", "GOLD_PER_TURN"):
            if self.amount is None or isinstance(self.amount, bool) or self.amount <= 0:
                raise ValueError(f"{kind} 条目必须提供正整数 amount")
        elif kind == "RESOURCE":
            if self.resource is None or (
                isinstance(self.resource, str) and not self.resource.strip()
            ):
                raise ValueError("RESOURCE 条目必须提供非空 resource 标识（类型名或 ID）")
            if isinstance(self.resource, bool) or (
                isinstance(self.resource, int) and self.resource < 0
            ):
                raise ValueError("RESOURCE 条目的 resource 整数 ID 必须 >= 0")
            if self.amount is not None and (isinstance(self.amount, bool) or self.amount <= 0):
                raise ValueError("RESOURCE 条目的 amount 必须为正整数")
        elif kind == "CITY":
            has_xy = (
                self.x is not None
                and self.y is not None
                and not isinstance(self.x, bool)
                and not isinstance(self.y, bool)
            )
            has_cid = self.city_id is not None and not isinstance(self.city_id, bool)
            if not has_xy and not has_cid:
                raise ValueError("CITY 条目必须提供有效 (x, y) 坐标或 city_id")
        elif kind in ("THIRD_PARTY_WAR", "THIRD_PARTY_PEACE"):
            has_pid = (
                self.third_party_player_id is not None
                and not isinstance(self.third_party_player_id, bool)
                and self.third_party_player_id >= 0
            )
            has_team = (
                self.third_party_team is not None
                and not isinstance(self.third_party_team, bool)
                and self.third_party_team >= 0
            )
            if not has_pid and not has_team:
                raise ValueError(f"{kind} 条目必须提供非负整数 third_party_player_id 或 third_party_team")
        return self


class DealSpecDTO(Civ5BaseDTO):
    """结构化双边交易报价单（严格对齐 `CAB_Executor_Diplo.lua:populateDealFromSpec`）。"""

    from_us: list[DealItemSpecDTO] = Field(default_factory=list)
    from_them: list[DealItemSpecDTO] = Field(default_factory=list)


class DealItemSnapshotDTO(Civ5BaseDTO):
    """Lua `serializeDealItems` / `snapshotScratchDealBrief` 输出的单条交易条目快照。"""

    item_type: int = -1
    item_type_name: str = ""
    from_player: int = -1
    duration: int = 0
    final_turn: int = 0
    data1: Any = None
    data2: Any = None
    data3: Any = None
    flag1: Any = None
    gold_amount: int | None = None
    gold_per_turn: int | None = None
    resource_id: int | None = None
    resource_type: str | None = None
    resource_amount: int | None = None
    city_x: int | None = None
    city_y: int | None = None
    city_name: str | None = None
    third_party_team: int | None = None


class ScratchDealSnapshotDTO(Civ5BaseDTO):
    """实时 `UI.GetScratchDeal()` 报价单只读快照。"""

    available: bool = False
    num_items: int = Field(default=0, ge=0)
    from_player: int = -1
    to_player: int = -1
    items: list[DealItemSnapshotDTO] = Field(default_factory=list)
    read_error: bool = False


# ---------------------------------------------------------------------------
# 3. 主外交全览契约（get_diplomacy_overview）
# ---------------------------------------------------------------------------


class TradeableResourceDTO(Civ5BaseDTO):
    """双边交易可交易池中的单条奢侈/战略资源。"""

    resource_id: int = Field(ge=0)
    resource_type: str
    usage: TradeResourceUsageLiteral
    available_quantity: int = Field(default=0, ge=0)


class TradeableCityDTO(Civ5BaseDTO):
    """双边交易可交易池中的单座非首都城市（未探索敌城坐标严格为 `None`）。"""

    city_id: int
    name: str = ""
    x: int | None = None
    y: int | None = None
    population: int = Field(default=0, ge=0)


class SideTradeablesDTO(Civ5BaseDTO):
    """单方（己方或对方）可向另一方提供的完整交易项清单。"""

    max_gold: int = Field(default=0, ge=0)
    max_gpt: int = Field(default=0, ge=0)
    can_trade_gold: bool = False
    can_trade_gpt: bool = False
    can_allow_embassy: bool = False
    can_open_borders: bool = False
    can_defensive_pact: bool = False
    can_research_agreement: bool = False
    can_peace_treaty: bool = False
    resources: list[TradeableResourceDTO] = Field(default_factory=list)
    tradeable_cities: list[TradeableCityDTO] = Field(default_factory=list)


class MajorCivDiploDTO(Civ5BaseDTO):
    """单个已遇存活主要文明的完整外交态势、观点修饰符、条约状态与可交易池。"""

    player_id: int = Field(ge=0)
    team_id: int = Field(ge=0)
    name: str = ""
    civ_type: str = ""
    leader_type: str = ""
    score: int = 0
    era_id: int = Field(default=0, ge=0)
    approach_guess: int = -1
    approach_guess_name: str = "UNKNOWN"
    opinion_modifiers: list[str] = Field(default_factory=list)
    is_at_war: bool = False
    can_declare_war: bool = False
    can_make_peace: bool = False
    peace_treaty_turns: int = Field(default=0, ge=0)
    is_dof: bool = False
    can_ask_dof: bool = False
    we_denounced_them: bool = False
    they_denounced_us: bool = False
    we_have_embassy_there: bool = False
    they_have_embassy_here: bool = False
    we_allow_open_borders: bool = False
    they_allow_open_borders: bool = False
    has_defensive_pact: bool = False
    has_research_agreement: bool = False
    tradeable_from_us: SideTradeablesDTO | None = None
    tradeable_from_them: SideTradeablesDTO | None = None


class CurrentDealDTO(Civ5BaseDTO):
    """当前生效中的双边持续交易条约摘要。"""

    deal_index: int = Field(default=0, ge=0)
    other_player_id: int = -1
    start_turn: int = Field(default=0, ge=0)
    duration: int = Field(default=0, ge=0)
    turns_remaining: int = Field(default=0, ge=0)
    items: list[DealItemSnapshotDTO] = Field(default_factory=list)


class DiplomacyOverviewDTO(Civ5BaseDTO):
    """MCP 工具 `get_diplomacy_overview` 返回的主外交全览载荷。"""

    turn: int = Field(default=0, ge=0)
    active_player: int = 0
    met_major_civ_count: int = Field(default=0, ge=0)
    major_civs: list[MajorCivDiploDTO] = Field(default_factory=list)
    current_deals: list[CurrentDealDTO] = Field(default_factory=list)
    scratch_deal_skipped_in_leader_view: bool = False


# ---------------------------------------------------------------------------
# 4. AI 主动外交弹窗查询契约（get_pending_diplo_prompt）
# ---------------------------------------------------------------------------


class DiploPromptDetailDTO(Civ5BaseDTO):
    """由 `Events.AILeaderMessage` 捕获的 AI 主动外交弹窗瞬态详情。"""

    from_player: int = -1
    from_name: str = "Unknown"
    civ_type: str | None = None
    diplo_ui_state: int | None = None
    diplo_ui_state_name: str = "UNKNOWN"
    message: str = ""
    anim_action: Any = None
    data1: Any = None
    received_turn: int | None = None
    context_tag: str | None = None


class AvailableDiploResponseDTO(Civ5BaseDTO):
    """针对当前 AI 外交弹窗推导出的单条合法回应动作说明。"""

    action: DiploPromptResponseActionLiteral
    button_id: int | None = None
    description: str = ""


class PendingDiploPromptDTO(Civ5BaseDTO):
    """MCP 工具 `get_pending_diplo_prompt` 返回的 AI 外交弹窗查询载荷。"""

    turn: int = Field(default=0, ge=0)
    active_player: int = 0
    in_leader_view: bool = False
    has_pending_prompt: bool = False
    prompt: DiploPromptDetailDTO | None = None
    scratch_deal_now: ScratchDealSnapshotDTO = Field(default_factory=ScratchDealSnapshotDTO)
    available_responses: list[AvailableDiploResponseDTO] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 5. 城邦外交全览契约（get_city_states_overview）
# ---------------------------------------------------------------------------


class CityStateResourceDTO(Civ5BaseDTO):
    """城邦领土内持有的单条奢侈或战略资源。"""

    resource_id: int = Field(ge=0)
    resource_type: str
    usage: TradeResourceUsageLiteral
    quantity: int = Field(default=0, ge=0)


class CityStateQuestDTO(Civ5BaseDTO):
    """城邦针对当前玩家生效中的单条任务。"""

    quest_type_id: int = Field(ge=0)
    quest_type_name: str
    data1: int = 0
    data2: int = 0
    turns_remaining: int = -1
    our_contest_score: int | None = None
    leader_contest_score: int | None = None


class CityStateGoldGiftTierDTO(Civ5BaseDTO):
    """城邦送金三档（250 / 500 / 1000 等）的影响力增量预测与支付能力。"""

    gold: int = Field(ge=0)
    predicted_influence: int = 0
    can_afford: bool = False


class CityStateImprovablePlotDTO(Civ5BaseDTO):
    """城邦内可由当前玩家资助改良的已探索资源地块。"""

    x: int
    y: int
    resource_type: str = ""


class CityStateInfoDTO(Civ5BaseDTO):
    """单个已遇存活城邦的完整外交态势、任务与可执行操作费用（严格遵守迷雾脱敏）。"""

    player_id: int = Field(ge=0)
    team_id: int = Field(ge=0)
    name: str = ""
    minor_civ_type: str = ""
    trait: str = "UNKNOWN"
    personality: str = "UNKNOWN"
    capital_x: int | None = None
    capital_y: int | None = None
    influence: int = 0
    friendship_level: int = 0
    influence_anchor: int = 0
    influence_delta_per_turn: float = 0.0
    is_at_war: bool = False
    can_make_peace: bool = False
    is_permanent_war: bool = False
    ally_player_id: int = -1
    ally_name: str | None = None
    ally_is_unmet: bool = False
    ally_influence: int | None = None
    is_protected_by_us: bool = False
    can_pledge_protection: bool = False
    can_revoke_protection: bool = False
    resources: list[CityStateResourceDTO] = Field(default_factory=list)
    active_quests: list[CityStateQuestDTO] = Field(default_factory=list)
    gold_gift_tiers: list[CityStateGoldGiftTierDTO] = Field(default_factory=list)
    can_gift_tile_improvement: bool = False
    gift_tile_improvement_cost: int = Field(default=0, ge=0)
    improvable_plots: list[CityStateImprovablePlotDTO] = Field(default_factory=list)
    can_bully_gold: bool = False
    bully_gold_amount: int = Field(default=0, ge=0)
    can_bully_unit: bool = False
    can_buyout: bool = False
    buyout_cost: int = Field(default=0, ge=0)
    unit_spawning_disabled: bool = False


class CityStatesOverviewDTO(Civ5BaseDTO):
    """MCP 工具 `get_city_states_overview` 返回的已遇城邦全览载荷。"""

    turn: int = Field(default=0, ge=0)
    active_player: int = 0
    met_city_state_count: int = Field(default=0, ge=0)
    city_states: list[CityStateInfoDTO] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 6. 外交与城邦 4 项写执行结算回执契约
# ---------------------------------------------------------------------------


class ProposeDealResultDTO(Civ5BaseDTO):
    """MCP 工具 `propose_or_execute_deal` 返回的 `DIPLO_DEAL` 结算回执。"""

    settlement_kind: str = "DIPLO_DEAL"
    target_player_id: int
    evaluate_only: bool = False
    evaluate_mode: str = "EQUALIZE"
    applied: bool = False
    gold_before: int = 0
    gold_after: int = 0
    gold_delta: int = 0
    is_at_war_before: bool = False
    is_at_war_after: bool = False
    open_borders_after: bool = False
    embassy_after: bool = False
    deal_snapshot: ScratchDealSnapshotDTO = Field(default_factory=ScratchDealSnapshotDTO)
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class DiplomacyActionResultDTO(Civ5BaseDTO):
    """MCP 工具 `execute_diplomacy_action` 返回的 `DIPLO_ACTION` 结算回执。"""

    settlement_kind: str = "DIPLO_ACTION"
    target_player_id: int
    action_type: str
    applied: bool = False
    is_at_war_after: bool = False
    is_dof_after: bool = False
    is_denounced_after: bool = False
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class RespondDiploPromptResultDTO(Civ5BaseDTO):
    """MCP 工具 `respond_to_diplo_prompt` 返回的 `DIPLO_RESPONSE` 结算回执。"""

    settlement_kind: str = "DIPLO_RESPONSE"
    target_player_id: int | None = None
    response_action: str
    leave_after: bool = True
    applied: bool = False
    scratch_deal_after: ScratchDealSnapshotDTO = Field(default_factory=ScratchDealSnapshotDTO)
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class CityStateActionResultDTO(Civ5BaseDTO):
    """MCP 工具 `execute_city_state_action` 返回的 `CITY_STATE_ACTION` 结算回执。"""

    settlement_kind: str = "CITY_STATE_ACTION"
    minor_player_id: int
    action_type: str
    applied: bool = False
    minor_alive_after: bool = True
    gold_before: int = 0
    gold_after: int = 0
    gold_delta: int = 0
    influence_before: int = 0
    influence_after: int = 0
    influence_delta: int = 0
    ally_before: int = -1
    ally_after: int = -1
    is_at_war_after: bool = False
    is_protected_after: bool = False
    unit_spawning_disabled_after: bool = False
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


__all__: list[str] = [
    "AvailableDiploResponseDTO",
    "CityStateActionResultDTO",
    "CityStateActionTypeLiteral",
    "CityStateGoldGiftTierDTO",
    "CityStateImprovablePlotDTO",
    "CityStateInfoDTO",
    "CityStateQuestDTO",
    "CityStateResourceDTO",
    "CityStatesOverviewDTO",
    "CurrentDealDTO",
    "DealEvaluateModeLiteral",
    "DealItemSnapshotDTO",
    "DealItemSpecDTO",
    "DealItemTypeLiteral",
    "DealSpecDTO",
    "DiploPromptDetailDTO",
    "DiploPromptResponseActionLiteral",
    "DiplomacyActionResultDTO",
    "DiplomacyActionTypeLiteral",
    "DiplomacyOverviewDTO",
    "MajorCivDiploDTO",
    "PendingDiploPromptDTO",
    "ProposeDealResultDTO",
    "RespondDiploPromptResultDTO",
    "ScratchDealSnapshotDTO",
    "SideTradeablesDTO",
    "TradeResourceUsageLiteral",
    "TradeableCityDTO",
    "TradeableResourceDTO",
]

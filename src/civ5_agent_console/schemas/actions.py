"""动作异步结算与回合结束共享 DTO 契约层。

模块职责：
    严格对齐《03_接口设计说明书.md》§2.3 与模块 1 `CAB_TaskExecutor.lua` 全部
    8 类异步动作结算（`UNIT_ACTION`、`CITY_ATTACK`、`PURCHASE_ITEM`、`BUY_PLOT`、
    `SET_PRODUCTION`、`SET_RESEARCH`、`ADOPT_POLICY`、`PROMOTE_UNIT`）以及
    `end_turn` 返回结构，为 M2~M6 提供强类型数据契约。

依赖边界与关联红线（M2-R01 / M2-R04 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.common`、`.game_state`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
    - 严禁包含任何磁盘/网络 I/O、环境变量读取、全局可变运行态或业务逻辑；
    - 遵循 `DEV-05`：全部 Lua `nil` 可空键提供 `None` 或安全默认值，不做 `{}`/`[]` 隐式转换。
"""

from __future__ import annotations

from typing import Literal

from pydantic import AliasChoices, Field

from .common import (
    Civ5BaseDTO,
    ItemCategoryLiteral,
    OrderCategoryLiteral,
    PolicyTargetCategoryLiteral,
    YieldTypeLiteral,
)
from .game_state import (
    CitySummaryDTO,
    EndTurnStatusDTO,
    EnemyUnitDTO,
    UnitSummaryDTO,
)


class TargetCityAfterDTO(Civ5BaseDTO):
    """攻城或城市炮击结算后的目标非己方城市状态快照（对齐 `CAB_TaskExecutor.buildTargetCityAfter`）。"""

    city_id: str
    owner_id: int
    name: str = ""
    x: int
    y: int
    hp: int = Field(ge=0)
    max_hp: int = Field(default=200, ge=0)
    captured: bool = False
    destroyed: bool = False


class DeltaObservationDTO(Civ5BaseDTO):
    """单步战术动作或城市炮击后的增量视野与受击目标反馈（对齐《03》§2.3 与 M1 扩展）。"""

    newly_revealed_tiles_count: int = Field(default=0, ge=0)
    newly_spotted_enemies: list[EnemyUnitDTO] = Field(default_factory=list)
    newly_spotted_count: int = Field(default=0, ge=0)
    target_enemy_after: EnemyUnitDTO | None = None
    target_city_after: TargetCityAfterDTO | None = None


class ActionExecutionResultDTO(Civ5BaseDTO):
    """单位原子战术动作（`UNIT_ACTION` / `execute_unit_step`）异步结算结果 DTO。"""

    executed: bool
    error_reason: str | None = None
    action_type: str | None = None
    target_x: int | None = None
    target_y: int | None = None
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False
    unit_died: bool = False
    unit_after: UnitSummaryDTO | None = None
    war_declared: bool = False
    war_declared_target_player_id: int | None = None
    war_declared_target_team_id: int | None = None
    delta_observation: DeltaObservationDTO = Field(default_factory=DeltaObservationDTO)


class CityAttackResultDTO(Civ5BaseDTO):
    """城防远程炮击（`CITY_ATTACK` / `execute_city_attack`）异步结算结果 DTO。"""

    executed: bool
    error_reason: str | None = None
    action_type: str = "CITY_RANGE_ATTACK"
    city_id: int
    city_after: CitySummaryDTO | None = None
    target_x: int | None = None
    target_y: int | None = None
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False
    war_declared: bool = False
    war_declared_target_player_id: int | None = None
    war_declared_target_team_id: int | None = None
    delta_observation: DeltaObservationDTO = Field(default_factory=DeltaObservationDTO)


class PurchaseItemResultDTO(Civ5BaseDTO):
    """城市购买建筑或单位（`PURCHASE_ITEM` / `purchase_city_item`）异步结算结果 DTO。"""

    purchased: bool
    error_reason: str | None = None
    city_id: int
    item_category: ItemCategoryLiteral
    item_type: str
    yield_type: YieldTypeLiteral = "GOLD"
    expected_cost: int = Field(default=0, ge=0)
    cost_paid: int = Field(default=0, ge=0)
    gold_before: int | None = None
    gold_after: int | None = None
    faith_before: int | None = None
    faith_after: int | None = None
    spawned_unit_id: int | None = None
    city_summary_after: CitySummaryDTO | None = None
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class PurchasePlotResultDTO(Civ5BaseDTO):
    """城市购买周边地块（`BUY_PLOT` / `purchase_city_plot`）异步结算结果 DTO。

    契约说明（M2S1A-SYNC-04）：
        `CAB_TaskExecutor.lua` 实装返回坐标键为 `x` / `y`，同时通过 `AliasChoices`
        向下兼容 `target_x` / `target_y` 输入。
    """

    purchased: bool
    error_reason: str | None = None
    city_id: int
    x: int = Field(validation_alias=AliasChoices("x", "target_x"))
    y: int = Field(validation_alias=AliasChoices("y", "target_y"))
    expected_cost: int = Field(default=0, ge=0)
    cost_paid: int = Field(default=0, ge=0)
    gold_before: int | None = None
    gold_after: int | None = None
    new_owner_id: int | None = None
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class SetProductionResultDTO(Civ5BaseDTO):
    """城市设置生产项目或队列（`SET_PRODUCTION` / `set_city_production`）异步结算结果 DTO。"""

    executed: bool
    error_reason: str | None = None
    city_id: int
    order_category: OrderCategoryLiteral
    item_type: str
    clear_queue: bool = True
    current_production: str = ""
    turns_left: int = -1
    order_queue_length: int = Field(default=0, ge=0)
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class SetResearchResultDTO(Civ5BaseDTO):
    """选择常规研究或免费科技（`SET_RESEARCH` / `set_research_tech`）异步结算结果 DTO。"""

    executed: bool
    error_reason: str | None = None
    tech_id: int | None = None
    tech_type: str
    is_free_tech: bool = False
    current_research_id: int | None = None
    current_research_type: str | None = None
    free_techs_before: int = Field(default=0, ge=0)
    free_techs_after: int = Field(default=0, ge=0)
    turns_left: int = -1
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class AdoptPolicyResultDTO(Civ5BaseDTO):
    """开启政策分支或采纳社会政策/意识形态信条（`ADOPT_POLICY` / `adopt_policy`）结算结果 DTO。"""

    adopted: bool
    error_reason: str | None = None
    target_category: PolicyTargetCategoryLiteral = "POLICY"
    target_id: int | None = None
    target_type: str
    culture_before: int = 0
    culture_after: int = 0
    free_policies_before: int = Field(default=0, ge=0)
    free_policies_after: int = Field(default=0, ge=0)
    next_policy_cost_after: int = Field(default=0, ge=0)
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class PromoteUnitResultDTO(Civ5BaseDTO):
    """单位执行晋升或立即治疗（`PROMOTE_UNIT` / `promote_unit`）异步结算结果 DTO。"""

    promoted: bool
    error_reason: str | None = None
    unit_id: int
    promotion_id: int | None = None
    promotion_type: str
    is_insta_heal: bool = False
    level_before: int = Field(default=1, ge=1)
    level_after: int = Field(default=1, ge=1)
    is_promotion_ready_after: bool = False
    unit_after: UnitSummaryDTO | None = None
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class EndTurnResultDTO(Civ5BaseDTO):
    """安全结束回合（`ExecuteEndTurn` / `end_turn`）返回结果 DTO。"""

    turn_ended: bool
    ended_turn_number: int = Field(ge=0)
    auto_skipped_unit_ids: list[int] = Field(default_factory=list)
    status: Literal["WAITING_NEXT_TURN", "BLOCKED"]
    blocking_info: EndTurnStatusDTO | None = None


__all__ = [
    "ActionExecutionResultDTO",
    "AdoptPolicyResultDTO",
    "CityAttackResultDTO",
    "DeltaObservationDTO",
    "EndTurnResultDTO",
    "PromoteUnitResultDTO",
    "PurchaseItemResultDTO",
    "PurchasePlotResultDTO",
    "SetProductionResultDTO",
    "SetResearchResultDTO",
    "TargetCityAfterDTO",
]

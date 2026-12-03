"""完整城市治理、攻城占领弹窗与市民/专家微操共享 DTO 契约层（`M2V2-WPB`）。

模块职责：
    严格对齐模块 1 M1-V2 `WP-B`（`CAB_Collector_City.lua` L360-L992、
    `CAB_Executor_City.lua` L942-L1799 与 `CAB_Dispatcher.lua` L1292-L1456）全部 7 项
    IPC 接口（`get_city_production_options`、`get_city_citizens`、`get_pending_city_capture`、
    `resolve_city_capture`、`manage_city_status`、`manage_city_citizens`、
    `manage_city_queue_and_buildings`）的数据契约模型，为 M2~M6 提供强类型 Pydantic v2 DTO。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.common`、`.game_state`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
    - 严禁包含任何磁盘/网络 I/O、环境变量读取、全局可变运行态或业务逻辑；
    - 遵循 `DEV-05`：全部 Lua `nil` 可空键提供 `None` 或安全默认值，不做 `{}`/`[]` 隐式转换；
    - 严守战争迷雾红线（`M2-R02`）：`CityWorkedPlotDTO` 仅涵盖已揭盲且归属己方的 3 环地块，
      资源字段须经己方科技过滤。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import Civ5BaseDTO
from .game_state import CitySummaryDTO

# ---------------------------------------------------------------------------
# WP-B 强类型枚举字面量（5 个）
# ---------------------------------------------------------------------------

CityCaptureDecisionLiteral = Literal["ANNEX", "PUPPET", "RAZE", "LIBERATE"]
"""攻城占领弹窗处置决策字面量（吞并 / 设为傀儡 / 焚城 / 解放）。"""

CityStatusActionLiteral = Literal["ANNEX_PUPPET", "START_RAZE", "STOP_RAZE"]
"""既有己方城市状态变更操作字面量（傀儡转吞并 / 开始焚城 / 停止焚城）。"""

CityCitizenOperationLiteral = Literal[
    "TOGGLE_PLOT",
    "ADD_SPECIALIST",
    "REMOVE_SPECIALIST",
    "REMOVE_SLACKER",
    "SET_FOCUS",
    "SET_AVOID_GROWTH",
    "SET_MANUAL_SPECIALISTS",
    "RESET_CITIZENS",
]
"""城市市民与专家 8 类微操字面量（对齐 `CAB_Executor_City.lua` `ManageCityCitizens`）。"""

CityQueueBuildingOperationLiteral = Literal[
    "POP_QUEUE_ITEM",
    "SWAP_QUEUE_ITEM",
    "SELL_BUILDING",
]
"""城市生产队列管理与卖建筑 3 类操作字面量（对齐 `CAB_Executor_City.lua` `ManageCityQueueAndBuildings`）。"""

ProductionQueueOrderCategoryLiteral = Literal[
    "UNIT",
    "BUILDING",
    "PROJECT",
    "PROCESS",
    "UNKNOWN",
]
"""城市生产队列订单类别字面量（对齐 `serializeProductionQueue`）。"""


# ---------------------------------------------------------------------------
# 1. 城市全量可生产清单与队列 DTO（`get_city_production_options`）
# ---------------------------------------------------------------------------


class ProductionQueueItemDTO(Civ5BaseDTO):
    """城市生产队列单条排产订单明细 DTO（0-based 索引，对齐 `serializeProductionQueue`）。"""

    queue_index: int = Field(ge=0)
    order_category: ProductionQueueOrderCategoryLiteral = "UNKNOWN"
    item_id: int
    item_type: str | None = None
    name: str = ""
    production_stored: int = 0
    production_needed: int = 0
    progress_pct: float = 0.0
    turns_left: int = -1


class ProducibleBuildingDTO(Civ5BaseDTO):
    """城市可建造建筑/奇观条目 DTO（含世界/国家/团队奇观标记与不可建原因）。"""

    building_id: int
    building_type: str
    name: str = ""
    production_cost: int = 0
    production_stored: int = 0
    turns_left: int = -1
    can_build_now: bool = False
    disabled_reason: str | None = None
    is_world_wonder: bool = False
    is_national_wonder: bool = False
    is_team_wonder: bool = False


class ProducibleUnitDTO(Civ5BaseDTO):
    """城市可训练单位条目 DTO（含产能进度、剩余回合与不可建原因）。"""

    unit_type_id: int
    unit_type: str
    name: str = ""
    production_cost: int = 0
    production_stored: int = 0
    turns_left: int = -1
    can_build_now: bool = False
    disabled_reason: str | None = None


class ProducibleProjectDTO(Civ5BaseDTO):
    """城市可创建项目条目 DTO（如阿波罗计划、曼哈顿计划、世界工程等）。"""

    project_id: int
    project_type: str
    name: str = ""
    production_cost: int = 0
    production_stored: int = 0
    turns_left: int = -1
    can_build_now: bool = False
    disabled_reason: str | None = None


class ProducibleProcessDTO(Civ5BaseDTO):
    """城市可维持进程转化条目 DTO（如财富/科研转化）。"""

    process_id: int
    process_type: str
    name: str = ""
    can_build_now: bool = True


class CityProductionOptionsDTO(Civ5BaseDTO):
    """单座己方城市全量可生产选项与完整队列快照 DTO（`get_city_production_options` 返回载荷）。

    契约来源：`CAB_Collector_City.lua` `GetCityProductionOptions`（L547-L714）。
    """

    city_id: int
    city_name: str = ""
    is_puppet: bool = False
    is_in_resistance: bool = False
    is_razing: bool = False
    production_rate: int = 0
    production_queue: list[ProductionQueueItemDTO] = Field(default_factory=list)
    producible_buildings: list[ProducibleBuildingDTO] = Field(default_factory=list)
    producible_units: list[ProducibleUnitDTO] = Field(default_factory=list)
    producible_projects: list[ProducibleProjectDTO] = Field(default_factory=list)
    producible_processes: list[ProducibleProcessDTO] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 2. 城市市民、3 环地块、专家槽位与伟人进度 DTO（`get_city_citizens`）
# ---------------------------------------------------------------------------


class CityWorkedPlotYieldsDTO(Civ5BaseDTO):
    """城市 3 环单格六维产出明细 DTO（对齐 `GetCityCitizens` `worked_plots[].yields`）。"""

    food: int = 0
    production: int = 0
    gold: int = 0
    science: int = 0
    culture: int = 0
    faith: int = 0


class CityWorkedPlotDTO(Civ5BaseDTO):
    """城市 3 环内己方已揭盲地块工作与锁定状态 DTO（对齐 `GetCityCitizens`）。"""

    plot_index: int = Field(ge=0)
    x: int
    y: int
    is_city_center: bool = False
    is_worked: bool = False
    is_forced: bool = False
    can_work: bool = False
    worked_by_other_city_id: int | None = None
    terrain: str = "UNKNOWN"
    feature: str | None = None
    is_hills: bool = False
    improvement_type: str | None = None
    is_pillaged: bool = False
    resource_type: str | None = None
    yields: CityWorkedPlotYieldsDTO = Field(default_factory=CityWorkedPlotYieldsDTO)


class CitySpecialistBuildingDTO(Civ5BaseDTO):
    """城市已建成建筑的专家槽位与当前指派状态 DTO（对齐 `GetCityCitizens`）。"""

    building_id: int
    building_type: str
    name: str = ""
    specialist_type: str | None = None
    specialist_id: int = -1
    slots_total: int = 0
    slots_assigned: int = 0
    can_add_specialist: bool = False


class GreatPersonProgressDTO(Civ5BaseDTO):
    """城市单项伟人点数进度与当前基础增速 DTO（对齐 `GetCityCitizens`）。"""

    specialist_id: int
    specialist_type: str
    unit_class: str
    progress: int = 0
    threshold: int = 0
    assigned_specialists: int = 0
    base_rate_per_turn: int = 0


class CityCitizensDTO(Civ5BaseDTO):
    """单座己方城市市民分配、专家槽位与伟人进度全量快照 DTO（`get_city_citizens` 返回载荷）。

    契约来源：`CAB_Collector_City.lua` `GetCityCitizens`（L727-L901）。
    """

    city_id: int
    city_name: str = ""
    population: int = 0
    focus_type: str = "CITY_AI_FOCUS_TYPE_DEFAULT"
    avoid_growth: bool = False
    no_auto_assign_specialists: bool = False
    slacker_count: int = 0
    is_connected_to_capital: bool = False
    we_love_the_king_turns_left: int = 0
    demanded_resource: str | None = None
    worked_plots: list[CityWorkedPlotDTO] = Field(default_factory=list)
    specialist_buildings: list[CitySpecialistBuildingDTO] = Field(default_factory=list)
    great_person_progress: list[GreatPersonProgressDTO] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 3. 攻城占领挂起弹窗查询 DTO（`get_pending_city_capture`）
# ---------------------------------------------------------------------------


class PendingCityCaptureDTO(Civ5BaseDTO):
    """当前挂起攻城占领弹窗上下文与处置预测 DTO（`get_pending_city_capture` 返回载荷）。

    契约来源：`CAB_Collector_City.lua` `GetPendingCityCapture`（L914-L991）。
    当 `has_pending_capture=False` 时，其余城市详情字段保持为 `None` 或默认值。
    """

    has_pending_capture: bool
    stale: bool | None = None
    city_id: int | None = None
    city_name: str | None = None
    x: int | None = None
    y: int | None = None
    pop: int | None = None
    capture_gold: int = 0
    capture_culture: int = 0
    capture_great_works: int = 0
    is_minor_civ_buyout: bool = False
    is_conquest: bool = False
    original_owner_id: int | None = None
    previous_owner_id: int | None = None
    liberated_player_id: int | None = None
    can_annex: bool = False
    can_puppet: bool = False
    can_raze: bool = False
    can_liberate: bool = False
    unhappiness_delta_annex: int | None = None
    unhappiness_delta_puppet: int | None = None
    available_decisions: list[CityCaptureDecisionLiteral] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 4. 4 项城市治理与攻城处置异步结算结果 DTO
# ---------------------------------------------------------------------------


class ResolveCityCaptureResultDTO(Civ5BaseDTO):
    """攻城占领处置结算结果 DTO（`resolve_city_capture` 返回载荷）。

    契约来源：`CAB_Executor_City.lua` `CITY_CAPTURE` finalize（L1589-L1612）。
    """

    executed: bool
    applied: bool
    error_reason: str | None = None
    city_id: int
    decision: CityCaptureDecisionLiteral
    city_after: CitySummaryDTO | None = None
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class ManageCityStatusResultDTO(Civ5BaseDTO):
    """既有己方城市状态变更结算结果 DTO（`manage_city_status` 返回载荷）。

    契约来源：`CAB_Executor_City.lua` `CITY_STATUS` finalize（L1639-L1660）。
    """

    executed: bool
    applied: bool
    error_reason: str | None = None
    city_id: int
    action: CityStatusActionLiteral
    city_after: CitySummaryDTO | None = None
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class ManageCityCitizensResultDTO(Civ5BaseDTO):
    """城市市民与专家微操结算结果 DTO（`manage_city_citizens` 返回载荷）。

    契约来源：`CAB_Executor_City.lua` `CITY_CITIZENS` finalize（L1706-L1729）。
    """

    executed: bool
    applied: bool
    error_reason: str | None = None
    city_id: int
    operation: CityCitizenOperationLiteral
    avoid_growth: bool = False
    no_auto_assign_specialists: bool = False
    city_after: CitySummaryDTO | None = None
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


class ManageCityQueueBuildingResultDTO(Civ5BaseDTO):
    """城市生产队列管理或卖建筑结算结果 DTO（`manage_city_queue_and_buildings` 返回载荷）。

    契约来源：`CAB_Executor_City.lua` `CITY_QUEUE_BUILDING` finalize（L1766-L1798）。
    当 `operation == "SELL_BUILDING"` 时额外填充 `building_type`、`gold_before`、`gold_after`、
    `gold_refunded` 与 `expected_refund`。
    """

    executed: bool
    applied: bool
    error_reason: str | None = None
    city_id: int
    operation: CityQueueBuildingOperationLiteral
    queue_length_after: int = Field(default=0, ge=0)
    city_after: CitySummaryDTO | None = None
    building_type: str | None = None
    gold_before: int | None = None
    gold_after: int | None = None
    gold_refunded: int | None = None
    expected_refund: int | None = None
    settle_wait_ms: int = Field(default=0, ge=0)
    timed_out: bool = False


__all__: list[str] = [
    "CityCaptureDecisionLiteral",
    "CityCitizenOperationLiteral",
    "CityCitizensDTO",
    "CityProductionOptionsDTO",
    "CityQueueBuildingOperationLiteral",
    "CitySpecialistBuildingDTO",
    "CityStatusActionLiteral",
    "CityWorkedPlotDTO",
    "CityWorkedPlotYieldsDTO",
    "GreatPersonProgressDTO",
    "ManageCityCitizensResultDTO",
    "ManageCityQueueBuildingResultDTO",
    "ManageCityStatusResultDTO",
    "PendingCityCaptureDTO",
    "ProducibleBuildingDTO",
    "ProducibleProcessDTO",
    "ProducibleProjectDTO",
    "ProducibleUnitDTO",
    "ProductionQueueItemDTO",
    "ProductionQueueOrderCategoryLiteral",
    "ResolveCityCaptureResultDTO",
]

"""共享基类、通用字面量枚举与写安全/错误 DTO 契约层。

模块职责：
    定义 `civ5_agent_console.schemas` 全局统一的 Pydantic v2 基类 `Civ5BaseDTO`、
    跨子模块共享的 `Literal` 枚举别名，以及写安全守卫与统一工具错误返回模型。

依赖边界与关联红线（M2-R01 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库与 `pydantic`（v2）；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
    - 严禁包含任何磁盘/网络 I/O、环境变量读取、全局可变运行态或业务逻辑。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Civ5BaseDTO(BaseModel):
    """Civ5 Agent Bridge 全量共享 DTO 统一基类。

    契约来源（D-03 / M2S1A-SYNC-02）：
        - `extra="ignore"`：自动忽略模块 1 Lua 诊断元标记（如 `__is_object`）或未来扩展键；
        - `populate_by_name=True`：支持按字段名与别名反序列化；
        - 保持默认可变模型语义，便于沙盘模拟与上层编排按需构造。
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


RuntimeMode = Literal["MOCK", "LIVE"]
"""运行时模式字面量：`MOCK`（离线快照沙盘）或 `LIVE`（《文明5》SQLite 实机）。"""

UnitDomainLiteral = Literal["LAND", "AIR", "SEA"]
"""单位所属作战域字面量，对应《03_接口设计说明书》§2.1 与 `DomainTypes`。"""

TileVisibilityLiteral = Literal["VISIBLE", "REVEALED_FOG"]
"""局部六边形地块可见性字面量（严格排除未探索黑雾，落实 `M2-R02`）。"""

RiverEdgeLiteral = Literal["E", "SE", "SW"]
"""六边形地块规范河流边字面量（东 / 东南 / 西南，对应 `IsWOfRiver` / `IsNWOfRiver` / `IsNEOfRiver`）。"""

ActionTypeLiteral = Literal[
    "MOVE_STEP",
    "MELEE_ATTACK",
    "RANGE_ATTACK",
    "AIR_STRIKE",
    "SETUP_FOR_RANGED",
    "FORTIFY",
    "HEAL",
    "SKIP_TURN",
]
"""单步单位原子候选动作类型字面量，覆盖《03》§2.2 与模块 1 全部 8 类基础战术动作。"""

UnitMissionCategoryLiteral = Literal[
    # A 类：无目标格即时任务（21 项，严格对齐 CAB_Executor_Unit.lua INSTANT_MISSION_ACTION_MAP）
    "FOUND_CITY",
    "PILLAGE",
    "UPGRADE",
    "DELETE",
    "SLEEP",
    "ALERT",
    "AIR_PATROL",
    "GIFT_UNIT",
    "GREAT_SCIENTIST_DISCOVER",
    "GREAT_ENGINEER_HURRY",
    "GREAT_MERCHANT_TRADE",
    "GREAT_ARTIST_GOLDEN_AGE",
    "GREAT_WRITER_TREATISE",
    "GREAT_MUSICIAN_TOUR",
    "CREATE_GREAT_WORK",
    "SPREAD_RELIGION",
    "REMOVE_HERESY",
    "FOUND_RELIGION_UNIT",
    "ENHANCE_RELIGION_UNIT",
    "BUY_CITY_STATE",
    "SELL_EXOTIC_GOODS",
    # 建造与唤醒/取消（3 项）
    "BUILD_IMPROVEMENT",
    "WAKE",
    "CANCEL_ORDER",
    # B 类：指定目标坐标格任务（7 项，严格对齐 TARGETED_MISSION_ENUM_MAP）
    "SWAP_UNITS",
    "REBASE",
    "AIR_SWEEP",
    "NUKE",
    "PARADROP",
    "AIRLIFT",
    "EMBARK",
]
"""模块 1 M1-V2 `execute_unit_mission` 支持的全量 31 项扩展单位任务类别字面量。"""

UnitCandidateActionTypeLiteral = ActionTypeLiteral | UnitMissionCategoryLiteral
"""`get_unit_context` 返回的单位候选动作联合字面量（8 类基础战术 + 31 类 V2 扩展任务）。"""

RiskCategoryLiteral = Literal[
    "DECLARE_WAR",
    "CITY_PURCHASE",
    "END_TURN",
    "UNIT_MISSION_HIGH_RISK",
    "CITY_DESTRUCTIVE",
    "IDEOLOGY_REVOLUTION",
    "DIPLOMACY_HIGH_RISK",
    "ESPIONAGE_COUP",
]
"""高危写操作二次确认风险分类字面量（覆盖 V1 3 类基线与 M2-V2 5 类扩展高危分类）。"""

ItemCategoryLiteral = Literal["BUILDING", "UNIT"]
"""城市购买实体分类字面量（`PURCHASE_ITEM` 底层 IPC 入参）。"""

AssetKindLiteral = Literal["BUILDING", "UNIT", "PLOT"]
"""MCP 工具 `purchase_city_asset` 的资产分类字面量。"""

YieldTypeLiteral = Literal["GOLD", "FAITH"]
"""城市购买消费货币类型字面量。"""

OrderCategoryLiteral = Literal["BUILDING", "UNIT", "PROJECT", "PROCESS"]
"""城市生产排产类别字面量，对应 `SET_PRODUCTION` 底层 IPC。"""

PolicyTargetCategoryLiteral = Literal["BRANCH", "POLICY"]
"""社会政策采纳目标类别字面量（开启政策分支 vs 采纳政策/信条）。"""

EmpireIntelScopeLiteral = Literal["ALL", "ECONOMY", "VISIBILITY"]
"""MCP 工具 `get_empire_intel` 查询范围字面量。"""

ProgressionScopeLiteral = Literal["ALL", "RESEARCH", "POLICY", "UNIT_PROMOTIONS"]
"""MCP 工具 `get_progression_options` 查询范围字面量。"""


class ConfirmRequiredDTO(Civ5BaseDTO):
    """高危写操作首次调用时返回的二次确认令牌清单。

    契约来源：《模块2内部接口设计.md》§2.3 & §5.2。
    """

    requires_confirmation: Literal[True] = True
    status: Literal["CONFIRMATION_REQUIRED"] = "CONFIRMATION_REQUIRED"
    tool_name: str
    risk_category: RiskCategoryLiteral
    confirm_token: str
    expires_at_epoch: float
    ttl_sec: float = Field(gt=0.0)
    action_summary: str
    preview_details: dict[str, Any] = Field(default_factory=dict)


class ReadOnlyBlockedDTO(Civ5BaseDTO):
    """只读模式（`--read-only`）拦截写工具调用时返回的标准拒绝载荷。

    契约来源：《模块2内部接口设计.md》§2.3 & §5.2。
    """

    executed: Literal[False] = False
    blocked_by: Literal["READ_ONLY_MODE"] = "READ_ONLY_MODE"
    tool_name: str
    error_reason: str


class ToolErrorDTO(Civ5BaseDTO):
    """MCP 工具或内部运行时结构化错误响应载荷。

    契约来源：《模块2内部接口设计.md》§2.2 & M2S1A 计划 §4.2。
    """

    ok: Literal[False] = False
    code: str
    message: str
    tool_name: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


__all__ = [
    "ActionTypeLiteral",
    "AssetKindLiteral",
    "Civ5BaseDTO",
    "ConfirmRequiredDTO",
    "EmpireIntelScopeLiteral",
    "ItemCategoryLiteral",
    "OrderCategoryLiteral",
    "PolicyTargetCategoryLiteral",
    "ProgressionScopeLiteral",
    "ReadOnlyBlockedDTO",
    "RiskCategoryLiteral",
    "RiverEdgeLiteral",
    "RuntimeMode",
    "TileVisibilityLiteral",
    "ToolErrorDTO",
    "UnitCandidateActionTypeLiteral",
    "UnitDomainLiteral",
    "UnitMissionCategoryLiteral",
    "YieldTypeLiteral",
]

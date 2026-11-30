# M2S1A（工程底座与共享 DTO 契约层 `schemas/`）工作计划

> [!IMPORTANT]
> 本计划针对 **模块 2：Civ5 MCP Server（`src/civ5_agent_console/`）** 中的 **子模块 1A：工程底座与共享 DTO 契约层（`src/civ5_agent_console/schemas/`）** 编制，以 `docs/M2/` 下三份上位设计文档（`模块2设计说明.md`、`模块2内部接口设计.md`、`模块2设计进度.md`）为唯一起点，面向多会话接力执行。
>
> **文档不可修改红线**：在 M2S1A 编码与验收全过程中，**严禁直接修改** `docs/M2/模块2设计说明.md`、`docs/M2/模块2内部接口设计.md`、`docs/M2/模块2设计进度.md`，亦严禁修改 `docs/M1/`、`mod/` 与 `docs/01~03`。全部成果、接口细化建议与偏离项统一先登记于《M2S1A工作进度.md》台账，最终沉淀至验收后的《M2S1A工作总结报告.md》，交由上级评审后再统一回写上位文档。

---

## 一、 子模块定位、前置可启动性评估与决策定稿

### 1.1 前置依赖与可启动性结论

对照《模块2设计说明.md》§2.2 拓扑图与《模块2设计进度.md》§三 拆分计划，对 M2S1A 的实际依赖核查如下：

| 关联模块/工作包 | 计划排布关系 | 实际代码依赖关系 | 是否阻塞 M2S1A 启动 |
| :--- | :---: | :--- | :---: |
| 模块 1（`mod/` & `docs/M1/`） | 已结项封版 | 仅只读参考其 20 项 IPC 实际返回字段与 `DEV-01~05` 偏离结论 | **不阻塞** |
| Python 工程底座（`pyproject.toml` / `.venv`） | 原合并于 `M2-S1` | `schemas/` 的 Pydantic v2 单测依赖独立 `.venv` 与 editable 安装 | **不阻塞**：由本子模块 WP1 先行交付 |
| 子模块 1B（`mcp_server/config.py`、`errors.py`） | 原合并于 `M2-S1` | 反向依赖 `schemas/`（如 `RuntimeMode`），本子模块不依赖它 | **不阻塞** |
| 子模块 2 ~ 5（IPC / 沙盘 / 归一化 / 安全守卫 / Server） | 后续 `M2-S2` ~ `M2-S5` | 全部单向依赖 `schemas/`，本子模块零反向依赖 | **不阻塞** |

**结论**：**M2S1A 当前无任何前序阻塞依赖，可在本工作计划确认后立即启动 WP1 编码与测试。**

### 1.2 经用户确认的关键设计决策定稿表（`D-01` ~ `D-04`）

| 决策编号 | 决策主题 | 确认结论 | 对上位三文档的影响（留待总结报告呈报） |
| :---: | :--- | :--- | :--- |
| **D-01** | 交付范围与 M2S1B 边界 | **最小工程底座 + 完整 `schemas/*`**：由 M2S1A 先行建好 `pyproject.toml`、独立 `.venv`、`.gitignore` 补齐（增加 `data/runtime/`）、`src/civ5_agent_console/__init__.py`、全部 `src/civ5_agent_console/schemas/*` 及独立单测；`mcp_server/config.py`、`mcp_server/errors.py` 与默认快照留给 **M2S1B**。 | 需在总结报告中建议将原 `M2-S1` 细化标注为 `M2S1A` + `M2S1B`（已记 `M2S1A-SYNC-01`） |
| **D-02** | `schemas/` 契约模块边界 | **严格限于模块 2 的 4 个文件**：仅实现 `common.py`、`game_state.py`、`actions.py`、`bridge.py`（及 `__init__.py`）；`SnapshotV2Document.prev_handoff` 暂以 `dict[str, Any] \| None = None` 兼容，**不提前迁入** M4/M5 的三层公文与 Jev DTO（待 M4/M5 启动时再增补）。 | 无（与《模块2设计说明.md》§2.1 完全一致） |
| **D-03** | Pydantic v2 基类严格度与 `DEV-05` 分工 | 定义统一基类 **`Civ5BaseDTO`**（`ConfigDict(extra="ignore", populate_by_name=True)`，默认可变），对全部 `DEV-05` Lua `nil` 可空键提供 `None` / 空容器安全默认值，并对关键数值边界加 `Field(ge=...)` 校验；**Lua 空表 `{}` 与 `[]` 的二义性清洗明确留给子模块 4A `normalizer.py` 处理**，不在 `schemas/` 内置耦合逻辑。 | 需在总结报告中建议补充 `Civ5BaseDTO` 约定至《模块2内部接口设计.md》§2.3 |
| **D-04** | 文档命名、隔离纪律与测试组织 | 沿用 `M1Sub1` 成熟范式：`docs/M2/M2S1A/` 下设 `M2S1A工作计划.md`、`M2S1A工作进度.md`（验收后补 `M2S1A工作总结报告.md`）；实施期严禁修改上位 M2 三文档；测试独立为 `tests/m2/test_schemas.py` + `.venv` 内 `pytest` 一键入口 `tests/run_m2s1a_tests.py`。 | 需在总结报告中说明测试文件分拆情况（待 `M2-S5` 汇入 `tests/run_m2_tests.py`） |

---

## 二、 工程约束、架构红线与契约基线

### 2.1 硬性架构约束

1. **纯净数据契约红线（对齐 `M2-R01`）**：
   * `src/civ5_agent_console/schemas/` 仅允许依赖 Python 标准库（`typing`、`enum` 等）与 `pydantic`（v2）；
   * **严禁导入** `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
   * 严禁包含任何磁盘 I/O、网络 I/O、环境变量读取、全局可变运行态或业务逻辑；
   * `src/civ5_agent_console/__init__.py` 仅导出 `__version__`（如 `"0.1.0"`）与必要包元数据，不导出任何 `mcp_server` 内部运行时符号。
2. **双模同构与《03》基线 100% 向下兼容（对齐 `M2-R04`）**：
   * 《03_接口设计说明书.md》§2.1 ~ §2.3 与 `tests/exp05/schemas.py` 中已固化的基线字段名与语义必须 **100% 保持原样兼容**（`TurnOverviewDTO`、`UnitTacticalContextDTO`、`ActionExecutionResultDTO`、`DeltaObservationDTO` 等）；
   * 模块 1 正式验收新增字段（全部 20 项 IPC 对应的查询与 8 类结算字段）全部准确建模并补齐安全默认值。
3. **独立 `.venv` 隔离与代码质量规范**：
   * 本机 Python 基线为 `Python 3.14.6`，所有依赖安装与测试执行均在 `Civ5AgentBridge/.venv` 内完成，严禁污染系统全局 Python 环境；
   * 每个 Python 文件头部须写明模块职责、依赖边界与关联红线编号；
   * 每个公开类与模型字段/辅助函数须具备完整 Python 3.14 类型注解（`from __future__ import annotations`）及清晰中文 docstring（说明**是什么**与**契约来源/用途**）。

### 2.2 `Civ5BaseDTO` 基类与 `DEV-05` 职责分工（D-03）

| 维度 | `schemas/`（子模块 1A）职责 | `normalizer.py`（子模块 4A）职责 |
| :--- | :--- | :--- |
| **未知/扩展键** | `model_config = ConfigDict(extra="ignore", populate_by_name=True)`，兼容未来 M1 新增诊断键不崩溃 | 负责清洗无关元标记（如 `__is_object`）与字段别名映射 |
| **`DEV-05` Lua `nil` 省略键** | 所有可空键声明 `T \| None = None`，集合/状态键提供安全默认值（`default_factory=list/dict`、`False`、`0`） | 对原始 Lua 字典按需补齐结构缺省与类型兜底后交由 DTO 校验 |
| **Lua 空表 `{}` vs `[]` 二义性** | **不处理**（保持纯强类型校验：`list` 拒绝 `dict`，`dict` 拒绝 `list`） | 显式将空数组 `[]` 转为 `{}`（字典字段）或将空对象 `{}` 转为 `[]`（列表字段） |
| **数值边界与枚举约束** | 通过 `Literal[...]` 与 `Field(ge=0)` / `Field(ge=0, le=100)` 等阻断明显非法值 | 保留 M1 实机特殊值（如 `turns_to_growth = -1`、`hp` 合法范围） |

---

## 三、 修改与产出文件清单（严格白名单与禁止清单）

### 3.1 M2S1A 永久产出与可修改文件白名单

| 文件路径（相对 `Civ5AgentBridge/`） | 操作类型 | 所属工作包 | 职责说明 |
| :--- | :---: | :---: | :--- |
| `docs/M2/M2S1A/M2S1A工作计划.md` | 新建 | 设计阶段（本会话） | 本计划文档（决策定稿、约束、DTO 契约明细、WP 拆分与验收标准） |
| `docs/M2/M2S1A/M2S1A工作进度.md` | 新建 & 持续更新 | 设计阶段 ~ WP4 | 多会话进度看板、决策登记、偏离台账与交接日志 |
| `docs/M2/M2S1A/M2S1A工作总结报告.md` | 新建 | WP4 | M2S1A 验收总结与上位文档回写建议报告 |
| `pyproject.toml` | 新建 | WP1 | 统一工程元数据（`src` 布局、`requires-python >= 3.14`、核心/开发依赖、`civ5-mcp` 入口声明） |
| `.gitignore` | 小幅增补 | WP1 | 在已有 `.venv/` 基础上补齐 `data/runtime/` 忽略规则 |
| `src/civ5_agent_console/__init__.py` | 新建 | WP1 | 顶层包初始化，仅暴露 `__version__` |
| `src/civ5_agent_console/schemas/__init__.py` | 新建 | WP1（WP2~3 补齐导出） | `schemas` 公共命名空间统一 `__all__` 重导出 |
| `src/civ5_agent_console/schemas/common.py` | 新建 | WP2 | 基类 `Civ5BaseDTO`、通用 `Literal` 枚举、二次确认/只读拒绝/错误 DTO |
| `src/civ5_agent_console/schemas/game_state.py` | 新建 | WP2 | 态势、经济、视野、城市、单位、科研、政策、晋升及聚合查询 DTO |
| `src/civ5_agent_console/schemas/actions.py` | 新建 | WP3 | 全部 8 类异步结算与 `end_turn` 结果 DTO（含 `DeltaObservationDTO`、`TargetCityAfterDTO`） |
| `src/civ5_agent_console/schemas/bridge.py` | 新建 | WP3 | 7 字段心跳、桥接状态、模式切换、跨回合同步与 `SnapshotV2Document` |
| `tests/m2/test_schemas.py` | 新建 | WP1 ~ WP3 | 覆盖全部 DTO 契约、《03》/EXP-05 向后兼容、`DEV-05` 省略键、边界校验与静态零耦合审计 |
| `tests/run_m2s1a_tests.py` | 新建 | WP1 | M2S1A 独立一键验收脚本（自动定位 `.venv` Python 运行 `pytest` + 静态导入检查） |

> [!NOTE]
> `Civ5AgentBridge/.venv/` 在 WP1 于本地创建并安装可编辑包（`pip install -e .[dev]`），已受 `.gitignore` 忽略，不纳入 Git 追踪。

### 3.2 严禁修改文件清单（绝对红线）

* `docs/M2/模块2设计说明.md`、`docs/M2/模块2内部接口设计.md`、`docs/M2/模块2设计进度.md`
* `docs/01_技术瓶颈与可行性试验清单.md`、`docs/02_软件总体设计说明书.md`、`docs/03_接口设计说明书.md`
* `docs/M1/` 与 `mod/` 下的任何文件
* `tests/exp05~07/`、`tests/m1sub1~4/` 与 `tests/run_m1sub*_tests.py`
* `src/civ5_agent_console/mcp_server/*`（归属 M2S1B 及后续子模块）与 `data/snapshots/*`（归属 M2S1B/M2S3）

---

## 四、 共享 DTO 契约明细与内部依赖拓扑

### 4.1 工程底座契约（`pyproject.toml` & `.venv`）

* **构建后端**：`setuptools>=75.0`（`build-backend = "setuptools.build_meta"`），采用标准 `src/` 布局（`[tool.setuptools.packages.find] where = ["src"]`）；
* **Python 与核心依赖**：
  * `requires-python = ">=3.14"`
  * `dependencies`：`mcp>=2.0`、`pydantic>=2.10`、`anyio>=4.0`
  * `[project.optional-dependencies] dev`：`pytest>=8.0`、`pytest-asyncio>=0.24`、`httpx>=0.27`
* **CLI 入口预声明**：`[project.scripts]` 中声明 `civ5-mcp = "civ5_agent_console.mcp_server.cli:main"`（供后续 `M2-S5` 直接生效，不阻塞 `schemas` 导入与单测）；
* **环境验真标准**：在 `.venv` 内 `pip install -e .[dev]` 成功，且可正常导入 `pydantic`（v2）、`pytest`、`mcp.server.mcpserver.MCPServer` 与 `civ5_agent_console.schemas`。

### 4.2 `schemas/common.py` 契约明细

| 符号名 | 类型 | 核心定义 / 字段契约 |
| :--- | :---: | :--- |
| `Civ5BaseDTO` | `BaseModel` 基类 | `model_config = ConfigDict(extra="ignore", populate_by_name=True)`，全 `schemas/` 统一基类 |
| `RuntimeMode` | `Literal` | `Literal["MOCK", "LIVE"]` |
| `UnitDomainLiteral` | `Literal` | `Literal["LAND", "AIR", "SEA"]` |
| `TileVisibilityLiteral` | `Literal` | `Literal["VISIBLE", "REVEALED_FOG"]` |
| `ActionTypeLiteral` | `Literal` | `Literal["MOVE_STEP", "MELEE_ATTACK", "RANGE_ATTACK", "AIR_STRIKE", "SETUP_FOR_RANGED", "FORTIFY", "HEAL", "SKIP_TURN"]` |
| `RiskCategoryLiteral` | `Literal` | `Literal["DECLARE_WAR", "CITY_PURCHASE", "END_TURN"]` |
| `ItemCategoryLiteral` / `AssetKindLiteral` | `Literal` | `Literal["BUILDING", "UNIT"]` / `Literal["BUILDING", "UNIT", "PLOT"]` |
| `YieldTypeLiteral` / `OrderCategoryLiteral` | `Literal` | `Literal["GOLD", "FAITH"]` / `Literal["BUILDING", "UNIT", "PROJECT", "PROCESS"]` |
| `PolicyTargetCategoryLiteral` | `Literal` | `Literal["BRANCH", "POLICY"]` |
| `EmpireIntelScopeLiteral` / `ProgressionScopeLiteral` | `Literal` | `Literal["ALL", "ECONOMY", "VISIBILITY"]` / `Literal["ALL", "RESEARCH", "POLICY", "UNIT_PROMOTIONS"]` |
| `ConfirmRequiredDTO` | `Civ5BaseDTO` | `requires_confirmation: Literal[True] = True`、`status: Literal["CONFIRMATION_REQUIRED"] = "CONFIRMATION_REQUIRED"`、`tool_name: str`、`risk_category: RiskCategoryLiteral`、`confirm_token: str`、`expires_at_epoch: float`、`ttl_sec: float = Field(gt=0.0)`、`action_summary: str`、`preview_details: dict[str, Any] = Field(default_factory=dict)` |
| `ReadOnlyBlockedDTO` | `Civ5BaseDTO` | `executed: Literal[False] = False`、`blocked_by: Literal["READ_ONLY_MODE"] = "READ_ONLY_MODE"`、`tool_name: str`、`error_reason: str` |
| `ToolErrorDTO` | `Civ5BaseDTO` | `ok: Literal[False] = False`、`code: str`、`message: str`、`tool_name: str \| None = None`、`details: dict[str, Any] = Field(default_factory=dict)` |

### 4.3 `schemas/game_state.py` 契约明细

严格对齐《03》§2.1~§2.2 及模块 1 `CAB_Collector` 全部 10 项只读接口（`F1`~`F10`）：

| DTO 类名 | 对应上游接口 | 核心字段与 `DEV-05` 默认值约定 |
| :--- | :--- | :--- |
| `UnitSummaryDTO` | `H1` / 《03》§2.1 | `unit_id: int`, `name: str`, `unit_type: str`, `domain: UnitDomainLiteral = "LAND"`, `x: int`, `y: int`, `hp: int = Field(ge=0)`, `max_hp: int = Field(default=100, ge=1)`, `moves_left: float = Field(ge=0.0)`, `max_moves: float = Field(ge=0.0)`, `combat_str: int = Field(default=0, ge=0)`, `ranged_str: int = Field(default=0, ge=0)`, `range: int = Field(default=0, ge=0)`, `is_fortified: bool = False`, `can_act: bool = False` |
| `EnemyUnitDTO` | `H2` / 《03》§2.1 | `enemy_id: str`, `owner_id: int = 63`, `owner_name: str`, `is_barbarian: bool = False`, `unit_type: str`, `x: int`, `y: int`, `hp: int = Field(ge=0)`, `combat_str: int = Field(default=0, ge=0)`, `ranged_str: int = Field(default=0, ge=0)`, `enemy_killed: bool = False` |
| `CityYieldsDTO` | `H3` 城市产出概要 | `food: int = 0`, `food_net: int = 0`, `production: int = 0`, `gold: int = 0`, `science: int = 0`, `culture: int = 0`, `faith: int = 0`（可选 `turns_to_growth: int \| None = None`） |
| `CitySummaryDTO` | `H3` / 《03》§2.1 | `city_id: int`, `name: str`, `x: int`, `y: int`, `pop: int = Field(ge=0)`, `hp: int = Field(ge=0)`, `max_hp: int = Field(default=200, ge=1)`, `current_production: str = ""`, `turns_left: int = -1`, `can_range_strike: bool = False`, `yields: dict[str, int] \| None = None` |
| `EnemyCityDTO` | `F2` / 《03》§2.1 | `city_id: str`, `owner_id: int \| None = None`, `owner_name: str`, `name: str`, `is_minor_civ: bool = False`, `is_at_war: bool = False`, `x: int`, `y: int`, `hp: int = Field(ge=0)`, `pop: int \| None = None`, `in_fog: bool = True` |
| `EndTurnStatusDTO` | `F4` `get_end_turn_status` | `is_turn_active: bool`, `can_end_turn_now: bool`, `blocking_type_id: int = -1`, `blocking_type_name: str = "NO_BLOCKING"`, `blocking_unit_id: int \| None = None`, `blocking_city_id: int \| None = None`, `notification_summary: str \| None = None` |
| `TurnOverviewDTO` | `F5` `get_turn_overview` | `turn_number: int = Field(ge=0)`, `active_player_id: int = 0`, `player_civ: str`, `yields: dict[str, Any] = Field(default_factory=dict)`, `our_units: list[UnitSummaryDTO] = Field(default_factory=list)`, `visible_enemies: list[EnemyUnitDTO] = Field(default_factory=list)`, `our_cities: list[CitySummaryDTO] = Field(default_factory=list)`, `visible_enemy_cities: list[EnemyCityDTO] = Field(default_factory=list)`, `end_turn_status: EndTurnStatusDTO \| None = None` |
| `TileDTO` | `F6` / 《03》§2.2 | `x: int`, `y: int`, `distance: int = Field(ge=0)`, `visibility: TileVisibilityLiteral`, `terrain: str`, `feature: str \| None = None`, `is_hills: bool = False`, `has_river: bool = False`, `improvement: str \| None = None`, `friendly_unit_id: int \| None = None`, `enemy_unit: EnemyUnitDTO \| None = None`, `city: dict[str, Any] \| None = None` |
| `CandidateActionDTO` | `F6` / 《03》§2.2 | `action_id: str`, `action_type: ActionTypeLiteral`, `target_x: int`, `target_y: int`, `estimated_cost_moves: float = Field(default=0.0, ge=0.0)`, `combat_preview: dict[str, Any] \| None = None`, `note: str = ""` |
| `UnitTacticalContextDTO` | `F6` `get_unit_context` | `unit: UnitSummaryDTO`, `surrounding_tiles: list[TileDTO] = Field(default_factory=list)`, `candidate_actions: list[CandidateActionDTO] = Field(default_factory=list)` |
| `EconomyDTO` | `F1` `get_empire_economy` | `gold: int = 0`, `gold_per_turn: int = 0`, `science_per_turn: int = 0`, `culture_per_turn: int = 0`, `faith_per_turn: int = 0`, `faith_total: int = 0`, `happiness: int = 0`, `is_golden_age: bool = False`, `strategic_resources: dict[str, int] = Field(default_factory=dict)`, `luxury_resources: dict[str, int] = Field(default_factory=dict)` |
| `VisibilitySummaryDTO` | `F2` `get_visibility_summary` | `visible_enemies: list[EnemyUnitDTO] = Field(default_factory=list)`, `visible_enemy_cities: list[EnemyCityDTO] = Field(default_factory=list)` |
| `EmpireIntelDTO` | MCP `get_empire_intel` | `scope: EmpireIntelScopeLiteral = "ALL"`, `economy: EconomyDTO \| None = None`, `visibility: VisibilitySummaryDTO \| None = None` |
| `CityBasicInfoDTO` / `CityDetailYieldsDTO` / `ProductionStateDTO` / `BuiltBuildingDTO` / `CityRangedTargetDTO` / `PurchasableBuildingDTO` / `PurchasableUnitDTO` / `PurchasablePlotDTO` / `CityDetailDTO` | `F7` `get_city_detail` | 严格覆盖 M1 `GetCityDetail` 全部 9 大段：`city`（含 `combat_str`、`is_capital`/`is_puppet`/`is_occupied`/`is_in_resistance`/`is_razing`）、`yields`（含 `turns_to_growth: int = -1`）、`production_state`（`current_item`/`order_queue_length`/`turns_left`）、`garrison_unit_id: int \| None = None`、`built_buildings`、`ranged_attack_targets`、`purchasable_buildings`、`purchasable_units`、`purchasable_plots`（含可空 `feature`/`resource_type`） |
| `TechOptionDTO` & `ResearchOptionsDTO` | `F8` `get_research_options` | `science_disabled: bool = False`, `science_per_turn: int = 0`, `overflow_research: int = 0`, `free_techs_available: int = 0`, `is_free_tech_pending: bool = False`, `current_research: TechOptionDTO \| None = None`, `available_techs: list[TechOptionDTO] = Field(default_factory=list)`, `researched_techs: list[str] = Field(default_factory=list)` |
| `PolicyBranchDTO` / `PolicyOptionDTO` / `PolicyOptionsDTO` | `F9` `get_policy_options` | `policies_disabled: bool = False`, `culture: int = 0`, `culture_per_turn: int = 0`, `next_policy_cost: int = 0`, `free_policies: int = 0`, `free_tenets: int = 0`, `num_cities: int = 0`, `can_adopt_now: bool = False`, `ideology_branch_id: int \| None = None`, `ideology_branch_type: str \| None = None`, `policy_branches`, `unlockable_branches`, `adoptable_policies`（含 `is_tenet`/`level`）, `adopted_policies: list[str]` |
| `PromotionOptionDTO` & `UnitPromotionsDTO` | `F10` `get_unit_promotions` | `unit_id: int`, `unit_type: str`, `name: str`, `hp: int = Field(ge=0)`, `max_hp: int = Field(default=100, ge=1)`, `level: int = Field(ge=1)`, `experience: int = Field(ge=0)`, `experience_needed: int = Field(ge=0)`, `is_promotion_ready: bool = False`, `can_promote: bool = False`, `earned_promotions: list[str]`, `available_promotions: list[PromotionOptionDTO]`（含 `is_insta_heal`） |
| `ProgressionOptionsDTO` | MCP `get_progression_options` | `scope: ProgressionScopeLiteral = "ALL"`, `research: ResearchOptionsDTO \| None = None`, `policy: PolicyOptionsDTO \| None = None`, `unit_promotions: UnitPromotionsDTO \| None = None` |

### 4.4 `schemas/actions.py` 契约明细

严格对齐《03》§2.3 及模块 1 全部 **8 类异步结算 + `end_turn`**：

| DTO 类名 | 对应上游接口 | 核心字段与 `DEV-05` 默认值约定 |
| :--- | :--- | :--- |
| `TargetCityAfterDTO` | `UNIT_ACTION` / `CITY_ATTACK` 攻城结果 | `city_id: str`, `owner_id: int`, `name: str = ""`, `x: int`, `y: int`, `hp: int = Field(ge=0)`, `max_hp: int = Field(default=200, ge=0)`, `captured: bool = False`, `destroyed: bool = False` |
| `DeltaObservationDTO` | 《03》§2.3 + M1 扩展 | `newly_revealed_tiles_count: int = Field(default=0, ge=0)`, `newly_spotted_enemies: list[EnemyUnitDTO] = Field(default_factory=list)`, `newly_spotted_count: int = Field(default=0, ge=0)`, `target_enemy_after: EnemyUnitDTO \| None = None`, `target_city_after: TargetCityAfterDTO \| None = None` |
| `ActionExecutionResultDTO` | `execute_unit_step` (`UNIT_ACTION`) | `executed: bool`, `error_reason: str \| None = None`, `action_type: str \| None = None`, `target_x: int \| None = None`, `target_y: int \| None = None`, `settle_wait_ms: int = Field(default=0, ge=0)`, `timed_out: bool = False`, `unit_died: bool = False`, `unit_after: UnitSummaryDTO \| None = None`, `war_declared: bool = False`, `war_declared_target_player_id: int \| None = None`, `war_declared_target_team_id: int \| None = None`, `delta_observation: DeltaObservationDTO = Field(default_factory=DeltaObservationDTO)` |
| `CityAttackResultDTO` | `execute_city_attack` (`CITY_ATTACK`) | `executed: bool`, `error_reason: str \| None = None`, `action_type: str = "CITY_RANGE_ATTACK"`, `city_id: int`, `city_after: CitySummaryDTO \| None = None`, `target_x: int \| None = None`, `target_y: int \| None = None`, `settle_wait_ms: int = Field(default=0, ge=0)`, `timed_out: bool = False`, `war_declared: bool = False`, `war_declared_target_player_id: int \| None = None`, `war_declared_target_team_id: int \| None = None`, `delta_observation: DeltaObservationDTO = Field(default_factory=DeltaObservationDTO)` |
| `PurchaseItemResultDTO` | `purchase_city_item` (`PURCHASE_ITEM`) | `purchased: bool`, `error_reason: str \| None = None`, `city_id: int`, `item_category: ItemCategoryLiteral`, `item_type: str`, `yield_type: YieldTypeLiteral = "GOLD"`, `expected_cost: int = Field(default=0, ge=0)`, `cost_paid: int = Field(default=0, ge=0)`, `gold_before: int \| None = None`, `gold_after: int \| None = None`, `faith_before: int \| None = None`, `faith_after: int \| None = None`, `spawned_unit_id: int \| None = None`, `city_summary_after: CitySummaryDTO \| None = None`, `settle_wait_ms: int = Field(default=0, ge=0)`, `timed_out: bool = False` |
| `PurchasePlotResultDTO` | `purchase_city_plot` (`BUY_PLOT`) | `purchased: bool`, `error_reason: str \| None = None`, `city_id: int`, `target_x: int`, `target_y: int`, `expected_cost: int = Field(default=0, ge=0)`, `cost_paid: int = Field(default=0, ge=0)`, `gold_before: int \| None = None`, `gold_after: int \| None = None`, `new_owner_id: int \| None = None`, `settle_wait_ms: int = Field(default=0, ge=0)`, `timed_out: bool = False` |
| `SetProductionResultDTO` | `set_city_production` (`SET_PRODUCTION`) | `executed: bool`, `error_reason: str \| None = None`, `city_id: int`, `order_category: OrderCategoryLiteral`, `item_type: str`, `clear_queue: bool = True`, `current_production: str = ""`, `turns_left: int = -1`, `order_queue_length: int = Field(default=0, ge=0)`, `settle_wait_ms: int = Field(default=0, ge=0)`, `timed_out: bool = False` |
| `SetResearchResultDTO` | `set_research_tech` (`SET_RESEARCH`) | `executed: bool`, `error_reason: str \| None = None`, `tech_id: int \| None = None`, `tech_type: str`, `is_free_tech: bool = False`, `current_research_id: int \| None = None`, `current_research_type: str \| None = None`, `free_techs_before: int = 0`, `free_techs_after: int = 0`, `turns_left: int = -1`, `settle_wait_ms: int = Field(default=0, ge=0)`, `timed_out: bool = False` |
| `AdoptPolicyResultDTO` | `adopt_policy` (`ADOPT_POLICY`) | `adopted: bool`, `error_reason: str \| None = None`, `target_category: PolicyTargetCategoryLiteral = "POLICY"`, `target_id: int \| None = None`, `target_type: str`, `culture_before: int = 0`, `culture_after: int = 0`, `free_policies_before: int = 0`, `free_policies_after: int = 0`, `next_policy_cost_after: int = 0`, `settle_wait_ms: int = Field(default=0, ge=0)`, `timed_out: bool = False` |
| `PromoteUnitResultDTO` | `promote_unit` (`PROMOTE_UNIT`) | `promoted: bool`, `error_reason: str \| None = None`, `unit_id: int`, `promotion_id: int \| None = None`, `promotion_type: str`, `is_insta_heal: bool = False`, `level_before: int = 1`, `level_after: int = 1`, `is_promotion_ready_after: bool = False`, `unit_after: UnitSummaryDTO \| None = None`, `settle_wait_ms: int = Field(default=0, ge=0)`, `timed_out: bool = False` |
| `EndTurnResultDTO` | `end_turn` | `turn_ended: bool`, `ended_turn_number: int = Field(ge=0)`, `auto_skipped_unit_ids: list[int] = Field(default_factory=list)`, `status: Literal["WAITING_NEXT_TURN", "BLOCKED"]`, `blocking_info: EndTurnStatusDTO \| None = None` |

### 4.5 `schemas/bridge.py` 契约明细

| DTO 类名 | 对应接口 / 用途 | 核心字段与默认值约定 |
| :--- | :--- | :--- |
| `HeartbeatDTO` | `bridge_heartbeat`（7 字段） | `turn: int = 0`, `active_player: int = 0`, `is_turn_active: bool = False`, `status: str = "IDLE"`, `turn_seq: int = 0`, `last_req_id: int = 0`, `clock_ms: int = 0` |
| `PingResultDTO` | `ping` IPC 响应（6 字段） | `pong: str`, `turn: int = 0`, `active_player: int = 0`, `is_turn_active: bool = False`, `status: str = "IDLE"`, `turn_seq: int = 0` |
| `BridgeStatusDTO` | MCP `get_bridge_status` | `runtime_mode: RuntimeMode`, `read_only: bool = False`, `connected: bool = False`, `active_session_id: str = ""`, `turn_overview_auto_seq: int = 0`, `db_path: str \| None = None`, `snapshot_path: str \| None = None`, `heartbeat: HeartbeatDTO \| None = None`, `ping: PingResultDTO \| None = None`, `end_turn_status: EndTurnStatusDTO \| None = None` |
| `LoadSnapshotResultDTO` | MCP `load_turn_snapshot` | `loaded: bool = True`, `runtime_mode: Literal["MOCK"] = "MOCK"`, `snapshot_path: str`, `overview: TurnOverviewDTO` |
| `SwitchModeResultDTO` | MCP `switch_to_live` | `switched: bool = True`, `runtime_mode: RuntimeMode = "LIVE"`, `db_path: str`, `ping: PingResultDTO \| None = None` |
| `NextTurnSyncResultDTO` | MCP `wait_for_next_turn` | `synced: bool = True`, `runtime_mode: RuntimeMode`, `turn_seq: int = 0`, `waited_ms: int = Field(default=0, ge=0)`, `overview: TurnOverviewDTO` |
| `SnapshotV2Document` | `civ5_snapshot_v2` 深度快照规范 | `schema_version: Literal["civ5_snapshot_v2"] = "civ5_snapshot_v2"`, `scenario_id: str = ""`, `description: str = ""`, `recorded_from_mode: RuntimeMode = "MOCK"`, `recorded_at: str = ""`, `sight_radius: int = Field(default=2, ge=1)`, `prev_handoff: dict[str, Any] \| None = None`, `initial_overview: TurnOverviewDTO`, `map_tiles: list[dict[str, Any]] = Field(default_factory=list)`, `hidden_fog_enemies: list[EnemyUnitDTO] = Field(default_factory=list)`, 扩展深度段：`economy: EconomyDTO \| None = None`, `city_details: dict[int, CityDetailDTO] = Field(default_factory=dict)`, `research_options: ResearchOptionsDTO \| None = None`, `policy_options: PolicyOptionsDTO \| None = None`, `unit_promotions: dict[int, UnitPromotionsDTO] = Field(default_factory=dict)`, `end_turn_status: EndTurnStatusDTO \| None = None`, `unit_contexts: dict[int, UnitTacticalContextDTO] = Field(default_factory=dict)`, `war_teams: list[int] = Field(default_factory=list)` |

### 4.6 `schemas/` 内部单向依赖拓扑图

```mermaid
flowchart TD
    Common["schemas/common.py<br/>(Civ5BaseDTO + 全部 Literal 枚举 + 安全/错误 DTO)"]
    GameState["schemas/game_state.py<br/>(态势 / 经济 / 视野 / 城市 / 单位 / 科研 / 政策 / 晋升 DTO)"]
    Actions["schemas/actions.py<br/>(8 类异步结算 + end_turn DTO)"]
    Bridge["schemas/bridge.py<br/>(Heartbeat / BridgeStatus / 模式切换 / SnapshotV2Document)"]
    Init["schemas/__init__.py<br/>(统一 __all__ 公共导出)"]

    Common --> GameState
    Common --> Actions
    Common --> Bridge
    GameState --> Actions
    GameState --> Bridge
    Common --> Init
    GameState --> Init
    Actions --> Init
    Bridge --> Init
```

---

## 五、 多会话工作包拆分与依赖顺序（`WP1` ~ `WP4`）

为保证每步均可独立验证并留有清晰交接点，将 M2S1A 划分为 **4 个串行工作包**：

```mermaid
flowchart LR
    WP1["WP1<br/>最小工程底座 + .venv + 测试入口"] --> WP2["WP2<br/>common.py + game_state.py + 契约单测"]
    WP2 --> WP3["WP3<br/>actions.py + bridge.py + __init__.py + 契约单测"]
    WP3 --> WP4["WP4<br/>全量回归 + 零耦合审计 + 工作总结报告"]
```

| 工作包 | 核心目标 | 涉及文件 | 独立完成标准（Done Criteria） | 建议会话数 |
| :---: | :--- | :--- | :--- | :---: |
| **WP1** | **最小工程底座、独立 `.venv` 与测试运行器** | 新建 `pyproject.toml`<br>更新 `.gitignore`<br>新建 `src/civ5_agent_console/__init__.py`<br>新建 `src/civ5_agent_console/schemas/__init__.py`<br>新建 `tests/run_m2s1a_tests.py`<br>新建 `tests/m2/test_schemas.py`（底座自检用例） | 1. 本地创建 `Civ5AgentBridge/.venv`（Python 3.14），`pip install -e .[dev]` 零报错完成；<br>2. `.venv` 可成功导入 `mcp.server.mcpserver.MCPServer`、`pydantic`（v2）、`pytest`、`civ5_agent_console`；<br>3. `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 退出码 `0` 通过底座自检，`.gitignore` 已忽略 `.venv/` 与 `data/runtime/`。 | 1 会话 |
| **WP2** | **`common.py` 与 `game_state.py` 全部 DTO 及契约单测** | 新建 `src/civ5_agent_console/schemas/common.py`<br>新建 `src/civ5_agent_console/schemas/game_state.py`<br>更新 `src/civ5_agent_console/schemas/__init__.py`<br>扩充 `tests/m2/test_schemas.py` | 1. 完成 §4.2 与 §4.3 全部枚举与 DTO 定义；<br>2. 单测覆盖《03》§2.1~§2.2 最小基线兼容、EXP-05 伏击快照 `initial_overview` 无损反序列化、全部 `DEV-05` 省略键补齐、`extra="ignore"` 向前兼容与数值边界负向拦截；<br>3. `run_m2s1a_tests.py` 100% 绿灯。 | 1 会话 |
| **WP3** | **`actions.py`、`bridge.py` 与统一重导出及契约单测** | 新建 `src/civ5_agent_console/schemas/actions.py`<br>新建 `src/civ5_agent_console/schemas/bridge.py`<br>完善 `src/civ5_agent_console/schemas/__init__.py`<br>扩充 `tests/m2/test_schemas.py` | 1. 完成 §4.4 与 §4.5 全部 DTO 及 `schemas/__init__.py` 完整 `__all__` 导出；<br>2. 单测覆盖全部 8 类异步结算结果（含 `timed_out=True`、`war_declared=True`、`target_city_after`）、`end_turn`（`BLOCKED` + `WAITING_NEXT_TURN`）、7 字段心跳、模式切换、跨回合同步与 `SnapshotV2Document` JSON 往返无损序列化；<br>3. `run_m2s1a_tests.py` 100% 绿灯。 | 1 会话 |
| **WP4** | **全量验收审计、隔离核验与工作总结报告** | 新建 `docs/M2/M2S1A/M2S1A工作总结报告.md`<br>更新 `docs/M2/M2S1A/M2S1A工作进度.md` | 1. 复跑 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 退出码 `0` 全绿；<br>2. 静态 AST / 导入审计确认 `schemas/` 零 `mcp`/`sqlite3`/`asyncio`/`mcp_server` 依赖且 `civ5_agent_console/__init__.py` 零运行时泄露；<br>3. `git status` 确认严格遵守文件白名单且上位三文档与 `mod/` 零修改；<br>4. 产出《M2S1A工作总结报告.md》闭环交付。 | 1 会话 |

---

## 六、 验收标准清单（`A-01` ~ `A-08`）与风险防护

### 6.1 验收标准矩阵

| 验收项 | 验收内容 | 判定标准 | 验证手段 |
| :---: | :--- | :--- | :--- |
| **A-01** | 独立 `.venv` 与依赖就绪 | `Civ5AgentBridge/.venv` 基于 Python 3.14，`pip install -e .[dev]` 成功，`mcp.server.mcpserver.MCPServer`、`pydantic>=2.10`、`pytest` 均可正常导入。 | WP1 环境验真 + `run_m2s1a_tests.py` |
| **A-02** | 零副作用与零非法依赖红线 | AST 静态扫描 `src/civ5_agent_console/schemas/*.py` 仅导入标准库与 `pydantic`；严禁出现 `mcp`、`sqlite3`、`asyncio`、`httpx`、`mcp_server` 或 `print()`。 | `test_schemas.py` 静态 AST 审计用例 |
| **A-03** | 《03》基线与 EXP-05 向后兼容 | 仅含《03》§2.1~§2.3 原始最小键集的 JSON，以及 `tests/exp05/snapshots/turn45_ambush_snapshot.json` 的 `initial_overview` 均能直接通过对应 DTO 校验。 | 向下兼容专项用例 |
| **A-04** | 模块 1 全量 20 项 IPC 契约覆盖 | 全部只读查询（经济/视野/城详/阻塞/科研/政策/晋升）、8 类异步结算、`end_turn` 与 7 字段心跳/`ping` 均有精确匹配字段的 DTO 且 JSON 往返无损。 | 全量 DTO 契约与往返用例 |
| **A-05** | `DEV-05` 可空键与 `extra="ignore"` 行为 | 模拟 Lua 5.1 省略全部可空键（`feature`/`improvement`/`unit_after`/`blocking_unit_id`/`garrison_unit_id` 等）均可无报错构造并补齐 `None`；额外未知键自动忽略；但 `{}` vs `[]` 类型错配正确抛出 `ValidationError`。 | `DEV-05` 与负向校验用例 |
| **A-06** | 写安全与高危确认 DTO 契约 | `ConfirmRequiredDTO`、`ReadOnlyBlockedDTO`、`ToolErrorDTO` 字段与字面量约束精确对齐《模块2内部接口设计.md》§2.3。 | 安全契约用例 |
| **A-07** | `SnapshotV2Document` 完整性 | 支持无损表达 EXP-05 战场字段 + 深度内政/科研/政策/晋升/单兵上下文扩展段，`prev_handoff` 兼容 `dict` 与 `None`。 | 快照契约往返用例 |
| **A-08** | 隔离纪律与总结交付 | `git status` 仅包含白名单文件；上位 M2 三文档、`docs/M1/`、`mod/` 零改动；完成《M2S1A工作总结报告.md》与进度闭环。 | `git status` + 文档审阅 |

### 6.2 已知风险与防护措施

1. **Windows 环境下 Python 3.14 安装 `mcp>=2.0` 编译/轮子兼容风险**：若某些间接依赖在 Python 3.14 上缺少预编译 wheel，应在 WP1 第一时间核实实际解析版本并将实证可用版本范围记录至 `M2S1A-SYNC-*` 台账（不阻塞后续会话）。
2. **字段名与模块 1 实装细微漂移风险**：编写 `game_state.py` 与 `actions.py` 时，若发现上位文档与 `mod/Lua/CAB_InfoCollector.lua` / `CAB_TaskExecutor.lua` 存在字段细微差异，以模块 1 正式实装代码（`docs/M1/模块1内部接口设计.md` + `mod/Lua/` 只读核对）为准，并在台账中登记差异供评审。
3. **跨会话上下文漂移风险**：每完成一个 WP 立即更新《M2S1A工作进度.md》的状态表、实测摘要与下一会话接力提示。

---

## 七、 多会话接力执行规程

1. **新会话启动必读顺序**：
   1. `Civ5AgentBridge/docs/M2/M2S1A/M2S1A工作进度.md`（定位当前待执行 WP、已确认决策 `D-01`~`D-04` 与上一会话交接事项）；
   2. `Civ5AgentBridge/docs/M2/M2S1A/M2S1A工作计划.md`（本文档，核对当前 WP 的文件清单、DTO 字段契约与完成标准）；
   3. 按需只读查阅 `Civ5AgentBridge/docs/M2/模块2内部接口设计.md` §二、`docs/03_接口设计说明书.md` §2 或 `mod/Lua/` 实装字段。
2. **会话结束必做动作**：
   1. 运行 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 并记录通过/失败/跳过数；
   2. 核对 `git -C Civ5AgentBridge status --short`，确认未触碰禁止清单中的任何文件；
   3. 更新 `Civ5AgentBridge/docs/M2/M2S1A/M2S1A工作进度.md` 中的进度表、台账与交接日志。

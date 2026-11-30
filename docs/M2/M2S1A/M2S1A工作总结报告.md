# M2S1A（工程底座与共享 DTO 契约层 `schemas/`）工作总结报告

> [!IMPORTANT]
> 本报告为 **模块 2：Civ5 MCP Server（`src/civ5_agent_console/`）** 下属 **子模块 1A：工程底座与共享 DTO 契约层（`pyproject.toml` + `.venv` + `src/civ5_agent_console/schemas/`）** 的正式结项与验收呈报文档，供模块 2（M2）上级评审会话开展子模块验收及上位设计文档同步回写使用。
>
> **隔离红线执行声明**：在 M2S1A 规划、编码、测试与审计全过程中，严格执行决策 `D-01`、`D-04` 与验收项 `A-08`，**未对 `docs/M2/` 下三份上位设计文档（`模块2设计说明.md`、`模块2内部接口设计.md`、`模块2设计进度.md`）以及 `docs/M1/`、`mod/`、`docs/01~03`、历史测试文件做任何修改**。全部接口增补、细化与契约偏离建议均集中汇总于本报告第六章（`M2S1A-SYNC-01` ~ `M2S1A-SYNC-04`）。

---

## 一、 子模块建设总览与验收结论

### 1.1 子模块职责定位与建设范围

`M2S1A` 负责交付模块 2 ~ 模块 6 所需的**最小 Python 工程底座**与**纯净强类型共享 DTO 契约层（`civ5_agent_console.schemas`）**：

* **工程底座**：建立 `pyproject.toml`（标准 `src/` 布局、`requires-python >= 3.14`）、独立虚拟环境 `Civ5AgentBridge/.venv`、补齐 `.gitignore`（新增 `data/runtime/` 忽略规则）与顶层包 `src/civ5_agent_console/__init__.py`；
* **共享 DTO 契约层**：严格限于模块 2 设计的 4 个契约文件（`common.py`、`game_state.py`、`actions.py`、`bridge.py`）及统一重导出入口 `schemas/__init__.py`，完整建模《03_接口设计说明书.md》§2.1 ~ §2.3、EXP-05 快照以及模块 1 全量 20 项 IPC 对应的查询、8 类异步结算、`end_turn`、7 字段心跳 / `ping`、模式切换与 `SnapshotV2Document` 数据契约；
* **离线验收套件**：交付独立单元测试 `tests/m2/test_schemas.py` 与双阶段一键验收脚本 `tests/run_m2s1a_tests.py`。

对照《M2S1A工作计划.md》，本子模块分设的 **规划阶段（`Plan`）+ 4 个串行工作包（`WP1` ~ `WP4`）** 已全部按期闭环：

| 阶段 / 工作包 | 核心交付目标 | 完成状态 | 完成日期 |
| :---: | :--- | :---: | :---: |
| **Plan** | 前置可启动性核查、4 项关键设计决策（`D-01` ~ `D-04`）拍板、工作计划与进度看板编制 | ✅ 已完成 | 2026-11-29 |
| **WP1** | `pyproject.toml`、`.gitignore` 补齐、`.venv` 搭建、顶层/契约 `__init__.py`、`run_m2s1a_tests.py` 与底座/AST 守卫用例 | ✅ 已完成 | 2026-11-29 |
| **WP2** | `schemas/common.py`（16 符号）与 `schemas/game_state.py`（32 符号）及《03》/EXP-05/F1~F10/`DEV-05` 契约单测 | ✅ 已完成 | 2026-11-29 |
| **WP3** | `schemas/actions.py`（11 符号）、`schemas/bridge.py`（7 符号）、`schemas/__init__.py` 完整导出与全量契约单测 | ✅ 已完成 | 2026-11-29 |
| **WP4** | 全量回归复跑、零耦合静态审计、`git status` 白名单核验、进度收口与本总结报告编制 | ✅ 已完成 | 2026-11-29 |

### 1.2 总体自评结论

* **工程底座与依赖就绪**：`Civ5AgentBridge/.venv` 基于 `Python 3.14.6` 构建，可编辑安装 `pip install -e ".[dev]"` 成功，`mcp==2.3.0`（`mcp.server.mcpserver.MCPServer`）、`pydantic==2.14.4`、`anyio==4.16.0`、`pytest==9.2.0`、`pytest-asyncio==1.5.0`、`httpx==0.29.0` 与 `civ5_agent_console==0.1.0` 均可正常导入。
* **契约完备度与向后兼容**：`civ5_agent_console.schemas` 共导出 **66 个公开符号**，100% 向下兼容《03_接口设计说明书.md》§2.1 ~ §2.3 最小基线与 EXP-05 `turn45_ambush_snapshot.json`，并严格对齐模块 1 实装的 20 项 IPC 契约与写安全/确认模型。
* **自动化验收与零耦合审计**：`python Civ5AgentBridge/tests/run_m2s1a_tests.py` 退出码 `0`——阶段 1（环境依赖与 `A-02` AST 静态零耦合/零 `print()` 审计，扫描 6 个文件）**`9/9` 通过**，阶段 2（`pytest`）**`18/18` 通过**。
* **验收建议**：**`A-01` ~ `A-08` 全部 8 项验收指标均已达成，申请 M2 上级评审予以正式验收通过。**

---

## 二、 交付物清单与文件隔离边界核验

### 2.1 永久交付与修改文件清单（严格落于白名单内）

| 文件路径（相对 `Civ5AgentBridge/`） | 操作类型 | 规模（行数） | 核心交付内容与职责 |
| :--- | :---: | :---: | :--- |
| `pyproject.toml` | 新建 | 31 行 | 工程元数据（包名 `civ5-agent-console`、`version = "0.1.0"`、`src` 布局、`requires-python >= 3.14`、核心/开发依赖、`civ5-mcp` 脚本入口、`pytest` 配置） |
| `.gitignore` | 小幅增补 | 24 行 | 仅在测试产物段新增 `data/runtime/` 忽略规则（`.venv/` 原已受忽略） |
| `src/civ5_agent_console/__init__.py` | 新建 | 15 行 | 顶层包初始化，仅暴露 `__version__ = "0.1.0"` 与 `__all__ = ["__version__"]`，零运行时依赖 |
| `src/civ5_agent_console/schemas/__init__.py` | 新建 | 161 行 | `schemas` 公共命名空间，统一重导出四大子模块共 66 个公开符号（`__all__`） |
| `src/civ5_agent_console/schemas/common.py` | 新建 | 137 行 | 基类 `Civ5BaseDTO`、12 个通用 `Literal` 类型别名及 `ConfirmRequiredDTO`、`ReadOnlyBlockedDTO`、`ToolErrorDTO` |
| `src/civ5_agent_console/schemas/game_state.py` | 新建 | 473 行 | 态势、经济、视野、城市详情（9 大段）、单位上下文、科研、政策、晋升及 MCP 聚合查询共 32 个 DTO |
| `src/civ5_agent_console/schemas/actions.py` | 新建 | 229 行 | 全部 8 类异步结算与 `end_turn` 结果共 11 个 DTO（含 `DeltaObservationDTO`、`TargetCityAfterDTO`） |
| `src/civ5_agent_console/schemas/bridge.py` | 新建 | 141 行 | 7 字段心跳、`ping`、桥接状态、模式切换、跨回合同步与 `SnapshotV2Document` 共 7 个 DTO |
| `tests/m2/test_schemas.py` | 新建 | 1,400 行 | 18 项契约与静态审计单测（底座、`A-02` AST 审计、《03》/EXP-05 兼容、F1~F10、8 类结算、`bridge`、`DEV-05` 与负向拦截） |
| `tests/run_m2s1a_tests.py` | 新建 | 263 行 | M2S1A 独立一键验收入口（自动切换 `.venv` Python、阶段 1 环境与 AST 检查、阶段 2 `pytest`、支持 `--filter`） |
| `docs/M2/M2S1A/M2S1A工作计划.md` | 新建 | 257 行 | M2S1A 约束红线、决策定稿（`D-01`~`D-04`）、DTO 契约明细、WP1~WP4 拆分与 `A-01`~`A-08` 验收矩阵 |
| `docs/M2/M2S1A/M2S1A工作进度.md` | 新建并闭环 | 111 行 | 多会话进度看板、待回写偏离台账（`M2S1A-SYNC-01`~`04`）与 `Session 0` ~ `Session 4` 完整交接日志 |
| `docs/M2/M2S1A/M2S1A工作总结报告.md` | 新建 | 本文档 | M2S1A 正式结项验收报告与上位文档回写建议书 |

> [!NOTE]
> 本地虚拟环境 `Civ5AgentBridge/.venv/` 已按 `.gitignore` 规则忽略，不纳入 Git 版本追踪。

### 2.2 红线文件零污染核验（`D-01` / `D-04` / `A-08`）

经 `git -C Civ5AgentBridge status --short --untracked-files=all` 与 `git -C Civ5AgentBridge diff .gitignore` 复核：

* 工作区仅包含上述白名单内的文件（及规划阶段已存在的 `docs/M2/` 上位三文档未追踪状态）；
* `.gitignore` 的变更严格限于增加 `data/runtime/` 一行；
* **严禁修改清单零触碰**：`docs/M2/模块2设计说明.md`、`docs/M2/模块2内部接口设计.md`、`docs/M2/模块2设计进度.md`、`docs/01~03_*.md`、`docs/M1/`、`mod/`、`tests/exp05~07/`、`tests/m1sub1~4/`、`tests/run_m1sub*_tests.py`、`src/civ5_agent_console/mcp_server/*` 与 `data/snapshots/*` 均保持零修改。

---

## 三、 工程底座与共享 DTO 契约层实现明细

### 3.1 工程底座与 `.venv` 实测环境（`pyproject.toml`）

* **构建系统**：`setuptools>=75.0`（`setuptools.build_meta`），`[tool.setuptools.packages.find] where = ["src"]`；
* **Python 与依赖实测版本**：
  * `Python`: `3.14.6`（满足 `requires-python = ">=3.14"`）
  * 核心依赖：`mcp==2.3.0`（`>=2.0`）、`pydantic==2.14.4`（`>=2.10`）、`anyio==4.16.0`（`>=4.0`）
  * 开发依赖：`pytest==9.2.0`（`>=8.0`）、`pytest-asyncio==1.5.0`（`>=0.24`）、`httpx==0.29.0`（`>=0.27`）
* **入口与测试配置**：预声明 `[project.scripts] civ5-mcp = "civ5_agent_console.mcp_server.cli:main"`（供后续 `M2-S5` 使用，不影响 `schemas` 纯净导入）；`[tool.pytest.ini_options]` 配置 `testpaths = ["tests/m2"]`、`asyncio_mode = "auto"`。

### 3.2 四大契约子模块实现矩阵（共 66 个公开导出符号）

| 子模块文件 | 导出数量 | 核心导出符号清单 | 契约覆盖范围 |
| :--- | :---: | :--- | :--- |
| `schemas/common.py` | 16 | `Civ5BaseDTO`、12 个 `Literal`（`RuntimeMode`、`UnitDomainLiteral`、`TileVisibilityLiteral`、`ActionTypeLiteral`、`RiskCategoryLiteral`、`ItemCategoryLiteral`、`AssetKindLiteral`、`YieldTypeLiteral`、`OrderCategoryLiteral`、`PolicyTargetCategoryLiteral`、`EmpireIntelScopeLiteral`、`ProgressionScopeLiteral`）、`ConfirmRequiredDTO`、`ReadOnlyBlockedDTO`、`ToolErrorDTO` | 统一基类、枚举字面量、二次确认、只读拒绝与标准错误响应 |
| `schemas/game_state.py` | 32 | `UnitSummaryDTO`、`EnemyUnitDTO`、`CityYieldsDTO`、`CitySummaryDTO`、`EnemyCityDTO`、`EndTurnStatusDTO`、`TurnOverviewDTO`、`TileDTO`、`CandidateActionDTO`、`UnitTacticalContextDTO`、`EconomyDTO`、`VisibilitySummaryDTO`、`EmpireIntelDTO`、`CityBasicInfoDTO`、`CityDetailYieldsDTO`、`ProductionStateDTO`、`BuiltBuildingDTO`、`CityRangedTargetDTO`、`PurchasableBuildingDTO`、`PurchasableUnitDTO`、`PurchasablePlotDTO`、`CityDetailDTO`、`TechOptionDTO`、`ResearchOptionsDTO`、`PolicyBranchDTO`、`UnlockableBranchDTO`、`PolicyOptionDTO`、`PolicyOptionsDTO`、`EarnedPromotionDTO`、`PromotionOptionDTO`、`UnitPromotionsDTO`、`ProgressionOptionsDTO` | 《03》§2.1~§2.2 + 模块 1 只读接口 `F1`~`F10` + MCP 聚合查询 |
| `schemas/actions.py` | 11 | `TargetCityAfterDTO`、`DeltaObservationDTO`、`ActionExecutionResultDTO`、`CityAttackResultDTO`、`PurchaseItemResultDTO`、`PurchasePlotResultDTO`、`SetProductionResultDTO`、`SetResearchResultDTO`、`AdoptPolicyResultDTO`、`PromoteUnitResultDTO`、`EndTurnResultDTO` | 《03》§2.3 + 模块 1 全部 8 类异步结算与 `end_turn` |
| `schemas/bridge.py` | 7 | `HeartbeatDTO`、`PingResultDTO`、`BridgeStatusDTO`、`LoadSnapshotResultDTO`、`SwitchModeResultDTO`、`NextTurnSyncResultDTO`、`SnapshotV2Document` | 7 字段心跳、`ping`、桥接状态、模式切换、跨回合同步与 `civ5_snapshot_v2` |

### 3.3 `Civ5BaseDTO` 基类约定与 `DEV-05` 职责分工（`D-03`）

* **统一基类**：全 `schemas/` 模型均继承自 `Civ5BaseDTO`（`ConfigDict(extra="ignore", populate_by_name=True)`，默认可变），支持未来扩展字段无损忽略与字段别名兼容（如 `PurchasePlotResultDTO` 对 `x`/`y` 与 `target_x`/`target_y` 的 `AliasChoices` 兼容）。
* **`DEV-05` 边界分工**：
  * `schemas/`（子模块 1A）：对 Lua 5.1 `nil` 省略键提供 `None` / 空容器 / 安全标量默认值，并通过 `Literal[...]` 与 `Field(ge=...)` / `Field(gt=...)` 阻断非法类型或明显越界数值；**保持纯粹强类型校验**（拒绝 `dict` 与 `list` 混用）。
  * `normalizer.py`（子模块 4A）：负责将 Lua 空表 `{}` 与空数组 `[]` 的二义性按目标字段类型显式清洗后再交由 DTO 校验，不在 `schemas/` 内置耦合转换逻辑。

---

## 四、 自动化验收测试与零耦合静态审计结果

执行命令：`python Civ5AgentBridge/tests/run_m2s1a_tests.py`（运行环境：`Civ5AgentBridge/.venv/Scripts/python.exe`，`Python 3.14.6`）

### 4.1 阶段 1：环境依赖与静态零耦合检查（`9/9` 通过，失败 `0` 项）

1. `Python >= 3.14` 校验（实测 `3.14.6`）；
2. 导入 `pydantic`（实测 `2.14.4`）；
3. 导入 `mcp.server.mcpserver.MCPServer`；
4. 导入 `anyio`（实测 `4.16.0`）；
5. 导入 `pytest`（实测 `9.2.0`）；
6. 导入 `civ5_agent_console`（`__version__=0.1.0`）；
7. 导入 `civ5_agent_console.schemas`；
8. `A-02` 静态 AST 零耦合与零 `print()` 审计（扫描 `src/civ5_agent_console/__init__.py`、`schemas/__init__.py`、`common.py`、`game_state.py`、`actions.py`、`bridge.py` 共 6 个文件，确认仅导入标准库与 `pydantic` 及 `schemas` 内部相对模块，禁止模块与 `print()` 均为 `0`）；
9. `.gitignore` 忽略规则检查（已覆盖 `.venv/` 与 `data/runtime/`）。

### 4.2 阶段 2：`pytest` 契约单测（`18/18` 通过，退出码 `0`）

| 所属阶段 | 用例名称 | 验证覆盖点 | 结果 |
| :---: | :--- | :--- | :---: |
| WP1 | `test_python_version_and_core_dependencies` | Python 3.14+、`mcp`、`pydantic`、`anyio`、`pytest` 版本与导入可用性 | PASSED |
| WP1 | `test_top_level_package_metadata_and_isolation` | `civ5_agent_console.__version__` 导出与零运行时符号泄露 | PASSED |
| WP1 | `test_schemas_package_importable` | `civ5_agent_console.schemas` 可独立导入 | PASSED |
| WP1 | `test_schemas_static_ast_zero_coupling_and_no_print` | AST 扫描 `schemas/*.py` 零非法依赖（`mcp`/`sqlite3`/`asyncio`/`httpx`/`anyio`/`mcp_server`）与零 `print()` | PASSED |
| WP1 | `test_top_level_init_static_ast_no_runtime_leak` | AST 扫描顶层 `__init__.py` 零运行时导入与零 `print()` | PASSED |
| WP1 | `test_gitignore_covers_venv_and_runtime` | `.gitignore` 规则覆盖 `.venv/` 与 `data/runtime/` | PASSED |
| WP2 | `test_schemas_wp2_public_exports_completeness` | `common` 与 `game_state` 共 48 个符号完整导出 | PASSED |
| WP2 | `test_safety_and_error_dtos_a06_contract` | `ConfirmRequiredDTO`、`ReadOnlyBlockedDTO`、`ToolErrorDTO` 字段与字面量约束（`A-06`） | PASSED |
| WP2 | `test_baseline_03_turn_overview_and_unit_context_compatibility` | 《03》§2.1~§2.2 最小基线 JSON 兼容（`A-03`） | PASSED |
| WP2 | `test_exp05_snapshot_initial_overview_roundtrip` | `tests/exp05/snapshots/turn45_ambush_snapshot.json` 的 `initial_overview` 往返无损（`A-03`） | PASSED |
| WP2 | `test_m1_readonly_f1_to_f10_contracts_and_roundtrip` | 模块 1 `F1`~`F10` 与 MCP 聚合 DTO 契约及 JSON 往返（`A-04`） | PASSED |
| WP2 | `test_dev05_omitted_nullable_keys_and_extra_ignore` | `DEV-05` 全量可空键省略补齐 `None` 与 `extra="ignore"` 兼容（`A-05`） | PASSED |
| WP2 | `test_negative_validation_type_mismatch_and_numeric_bounds` | `{}` vs `[]` 类型错配及负向数值边界 `ValidationError` 拦截（`A-05`） | PASSED |
| WP3 | `test_schemas_wp3_full_public_exports_completeness` | 四大子模块全量 66 个符号 `__all__` 完整导出 | PASSED |
| WP3 | `test_baseline_03_action_execution_result_compatibility` | 《03》§2.3 `ActionExecutionResultDTO` 最小基线兼容（`A-03`） | PASSED |
| WP3 | `test_all_8_async_settlement_and_end_turn_dtos_roundtrip` | 全部 8 类异步结算（含 `timed_out`、`war_declared`、`target_city_after`、`x`/`y` 别名）与 `end_turn`（`BLOCKED`/`WAITING_NEXT_TURN`）往返（`A-04`） | PASSED |
| WP3 | `test_bridge_dtos_and_snapshot_v2_roundtrip` | 7 字段心跳（含 `active_player=-1`）、`PingResultDTO`、`BridgeStatusDTO`、模式切换、跨回合同步与 `SnapshotV2Document` 往返（`A-04`、`A-07`） | PASSED |
| WP3 | `test_wp3_negative_validation_bounds_enums_and_container_types` | `actions` 与 `bridge` 负向数值边界、枚举与 `{}` vs `[]` 拦截（`A-05`） | PASSED |

---

## 五、 验收标准矩阵逐项对账表（`A-01` ~ `A-08`）

| 验收项 | 验收内容 | 计划判定标准 | 实测验证证据 | 验收结论 |
| :---: | :--- | :--- | :--- | :---: |
| **A-01** | 独立 `.venv` 与依赖就绪 | `Civ5AgentBridge/.venv` 基于 Python 3.14，`pip install -e .[dev]` 成功，`MCPServer`、`pydantic>=2.10`、`pytest` 可导入 | `run_m2s1a_tests.py` 阶段 1 全部通过（`Python 3.14.6`、`pydantic 2.14.4`、`mcp 2.3.0`、`pytest 9.2.0`） | ✅ **通过** |
| **A-02** | 零副作用与零非法依赖红线 | AST 静态扫描 `schemas/*.py` 仅导入标准库与 `pydantic`；严禁 `mcp`/`sqlite3`/`asyncio`/`httpx`/`mcp_server` 或 `print()` | 阶段 1 AST 审计扫描 6 文件通过 + `test_schemas_static_ast_zero_coupling_and_no_print`、`test_top_level_init_static_ast_no_runtime_leak` 通过 | ✅ **通过** |
| **A-03** | 《03》基线与 EXP-05 向后兼容 | 《03》§2.1~§2.3 最小键集 JSON 与 EXP-05 `turn45_ambush_snapshot.json` 的 `initial_overview` 直接通过校验 | `test_baseline_03_turn_overview_and_unit_context_compatibility`、`test_exp05_snapshot_initial_overview_roundtrip`、`test_baseline_03_action_execution_result_compatibility` 通过 | ✅ **通过** |
| **A-04** | 模块 1 全量 20 项 IPC 契约覆盖 | 只读查询、8 类异步结算、`end_turn`、7 字段心跳/`ping` 均有精确匹配 DTO 且 JSON 往返无损 | `test_m1_readonly_f1_to_f10_contracts_and_roundtrip`、`test_all_8_async_settlement_and_end_turn_dtos_roundtrip`、`test_bridge_dtos_and_snapshot_v2_roundtrip` 通过 | ✅ **通过** |
| **A-05** | `DEV-05` 可空键与 `extra="ignore"` | 省略全部可空键正常构造并补 `None`；未知键自动忽略；`{}` vs `[]` 错配抛 `ValidationError` | `test_dev05_omitted_nullable_keys_and_extra_ignore`、`test_negative_validation_type_mismatch_and_numeric_bounds`、`test_wp3_negative_validation_bounds_enums_and_container_types` 通过 | ✅ **通过** |
| **A-06** | 写安全与高危确认 DTO 契约 | `ConfirmRequiredDTO`、`ReadOnlyBlockedDTO`、`ToolErrorDTO` 字段与字面量约束对齐《模块2内部接口设计.md》§2.3 | `test_safety_and_error_dtos_a06_contract` 通过 | ✅ **通过** |
| **A-07** | `SnapshotV2Document` 完整性 | 无损表达 EXP-05 战场字段 + 深度内政/科研/政策/晋升/单兵上下文扩展段，`prev_handoff` 兼容 `dict` 与 `None` | `test_bridge_dtos_and_snapshot_v2_roundtrip` 通过 | ✅ **通过** |
| **A-08** | 隔离纪律与总结交付 | `git status` 仅包含白名单文件；上位 M2 三文档、`docs/M1/`、`mod/` 零改动；完成总结报告与进度闭环 | `git status --short` 与 `git diff .gitignore` 核验仅含白名单文件，本报告与《M2S1A工作进度.md》已闭环 | ✅ **通过** |

---

## 六、 上位设计文档回写建议清单（`M2S1A-SYNC-01` ~ `M2S1A-SYNC-04`）

以下为 M2S1A 实施期间形成并登记于《M2S1A工作进度.md》第四章的 **上位文档同步建议台账**，提请 M2 上级评审在验收通过后统一回写至 `docs/M2/` 对应文档：

### `M2S1A-SYNC-01`：将原 `M2-S1` 细分为 `M2S1A` 与 `M2S1B`（对应决策 `D-01`、`D-04`）
* **目标文档与章节**：`docs/M2/模块2设计进度.md` §三「模块 2 开发任务拆分计划」
* **变更类型**：任务包拆分与进度状态更新
* **建议回写内容**：
  * 将原 `M2-S1`（工程底座 + 子模块 1A + 子模块 1B）细分为两个独立子模块任务包：
    1. **`M2S1A`**（最小工程底座 `pyproject.toml`/`.venv`/`.gitignore` + `src/civ5_agent_console/schemas/*` + 独立验收测试 `tests/m2/test_schemas.py` 与 `tests/run_m2s1a_tests.py`）——标记为 **`✅ 已完成`**；
    2. **`M2S1B`**（`mcp_server/config.py`、`mcp_server/errors.py`、默认离线快照与配置单测）——作为后续待执行包，并注明 `M2-S5` 收口时将 `test_schemas.py` 汇入统一的 `tests/run_m2_tests.py`。

### `M2S1A-SYNC-02`：补充 `Civ5BaseDTO` 基类约定与 `DEV-05` 职责分工边界（对应决策 `D-03`）
* **目标文档与章节**：`docs/M2/模块2内部接口设计.md` §2.3「共享数据契约模型」
* **变更类型**：增补架构约束与契约规范
* **建议回写内容**：
  * 明确 `schemas/` 统一采用基类 `Civ5BaseDTO`（`ConfigDict(extra="ignore", populate_by_name=True)`，默认可变）；
  * 明确 `DEV-05` 分工边界：`schemas/` 负责可空字段 `None`/空容器安全默认值及基础 `Literal`/数值边界校验，而 **Lua 5.1 空表 `{}` 与 `[]` 的二义性清洗明确归属子模块 4A `normalizer.py`**，不在 `schemas/` 内置耦合转换。

### `M2S1A-SYNC-03`：对齐 `CAB_InfoCollector.lua` 实装细化 `F9` / `F10` 两处嵌套 DTO
* **目标文档与章节**：`docs/M2/模块2内部接口设计.md` §2.3（及同步参考《M2S1A工作计划.md》§4.3）
* **变更类型**：实装对齐细化
* **建议回写内容**：
  * `PolicyOptionsDTO.unlockable_branches` 采用独立对象模型 `UnlockableBranchDTO`（`branch_id`、`branch_type`、`name`、`help`）；
  * `UnitPromotionsDTO.earned_promotions` 采用对象模型 `EarnedPromotionDTO`（`promotion_id`、`promotion_type`、`name`、`help`），而非早先草案中的 `list[str]`。

### `M2S1A-SYNC-04`：对齐 `CAB_TaskExecutor.lua` 与 `CAB_ExternalIO.lua` 实装细化两处字段契约
* **目标文档与章节**：`docs/M2/模块2内部接口设计.md` §2.3（及同步参考《M2S1A工作计划.md》§4.4~§4.5）
* **变更类型**：实装对齐细化
* **建议回写内容**：
  * `PurchasePlotResultDTO` 主坐标字段对齐 M1 实装 `x` / `y`，并通过 Pydantic `AliasChoices("x", "target_x")` / `AliasChoices("y", "target_y")` 向下兼容 `target_x` / `target_y`；
  * `HeartbeatDTO` 与 `PingResultDTO` 的 `active_player` 允许 `-1`（引擎未就绪时的回退值），不施加 `ge=0` 约束。

---

## 七、 后续子模块开发衔接建议

1. **面向 M2S1B（`mcp_server/config.py`、`mcp_server/errors.py` 与默认快照）**：
   * 可直接基于当前已就绪的 `Civ5AgentBridge/.venv` 与 `civ5_agent_console.schemas` 启动开发；
   * `config.py` 可直接导入 `RuntimeMode`；`errors.py` 可直接复用 `ToolErrorDTO` 与 `ReadOnlyBlockedDTO` 进行结构化错误封装。
2. **面向 M2-S2 ~ M2-S5（IPC / 沙盘 / 归一化 / 安全守卫 / MCP Server）**：
   * **子模块 4A `normalizer.py`**：须严格承接 `DEV-05` 空表 `{}` vs `[]` 二义性清洗职责（如将 `[]` 转为 `{}` 以匹配 `dict` 字段，将 `{}` 转为 `[]` 以匹配 `list` 字段）后再实例化 `schemas` 中的 DTO；
   * **子模块 5 `M2-S5` 集成**：`pyproject.toml` 已预声明 `civ5-mcp = "civ5_agent_console.mcp_server.cli:main"`，待 `cli.py` 落地后即可直接激活 CLI 入口，并将 `tests/m2/test_schemas.py` 汇入全局 `tests/run_m2_tests.py`。
3. **面向 M4 / M5（多智能体协同与交接公文）**：
   * 当前 `SnapshotV2Document.prev_handoff` 按决策 `D-02` 暂以 `dict[str, Any] | None = None` 兼容，待 M4/M5 启动时再增补三层公文与 Jev DTO 并升级该字段类型，不影响现有 M2 契约稳定性。

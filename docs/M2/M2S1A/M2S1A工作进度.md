# M2S1A（工程底座与共享 DTO 契约层 `schemas/`）工作进度与多会话交接记录

> [!NOTE]
> 本文档用于跨会话追踪 **M2S1A：工程底座与共享 DTO 契约层（`pyproject.toml` + `.venv` + `src/civ5_agent_console/schemas/`）** 的计划确认、分包编码、离线验收进度及交接上下文。每次新会话开始前应首先阅读本文档，完成后就地更新对应状态与交接日志。
>
> **红线提醒**：本子模块全过程**严禁直接修改**上位三文档（`docs/M2/模块2设计说明.md`、`模块2内部接口设计.md`、`模块2设计进度.md`）以及 `docs/M1/`、`mod/` 与 `docs/01~03`。全部需要同步回写上位文档的变更建议，统一先登记于本文档「四、待上级评审回写的文档偏离与增补台账」，最终汇总进《M2S1A工作总结报告.md》。

---

## 一、 当前总览看板

| 项目 | 当前状态 |
| :--- | :--- |
| **所属上级模块** | 模块 2：Civ5 MCP Server（`src/civ5_agent_console/`） |
| **本子模块范围** | 子模块 1A：最小 Python 工程底座（`pyproject.toml` + `.venv` + `.gitignore` + 顶层 `__init__.py`）+ 共享 DTO 契约层（`schemas/{__init__,common,game_state,actions,bridge}.py`）+ 独立单测 |
| **前置可启动性评估** | ✅ **可立即启动**（无前序模块 2 子模块依赖，模块 1 已封版可供只读核对） |
| **总体阶段** | ✅ **已完成（WP1 ~ WP4 全部闭环，待上级 M2 评审验收）** |
| **当前待执行工作包** | **无**（已交付《M2S1A工作总结报告.md》） |
| **最近一次测试结果** | ✅ **WP4 复跑全绿**：`python Civ5AgentBridge/tests/run_m2s1a_tests.py` 退出码 `0`（阶段 1 检查 `9/9` 通过、扫描 6 个文件，阶段 2 `pytest` `18/18` 通过） |

---

## 二、 决策确认登记表（来自 2026-11-29 `/grill-me` 设计对齐）

| 编号 | 决策要点 | 已确认方案 | 状态 |
| :---: | :--- | :--- | :---: |
| **D-01** | 交付范围与 M2S1B 边界 | 由 M2S1A 先行建好最小工程底座（`pyproject.toml`、独立 `.venv`、`.gitignore` 补齐 `data/runtime/`、`src/civ5_agent_console/__init__.py`）+ 完整 `schemas/*` 与独立单测；`mcp_server/config.py`、`errors.py` 及默认快照留给 **M2S1B** | ✅ 已确认 |
| **D-02** | `schemas/` 契约范围 | 严格限于模块 2 设计的 4 个文件（`common.py`、`game_state.py`、`actions.py`、`bridge.py` + `__init__.py`）；`SnapshotV2Document.prev_handoff` 暂以 `dict[str, Any] \| None` 兼容，M4/M5 的公文与 Jev 契约待对应模块启动后再增补 | ✅ 已确认 |
| **D-03** | Pydantic v2 基类与 `DEV-05` 分工 | 定义统一基类 `Civ5BaseDTO`（`extra="ignore"`、`populate_by_name=True`、默认可变、全量 `DEV-05` 可空键提供 `None`/空容器安全默认值、关键数值边界加 `Field(ge=...)`）；Lua 空表 `{}` vs `[]` 二义性清洗明确留给子模块 4A `normalizer.py` | ✅ 已确认 |
| **D-04** | 文档命名、隔离纪律与测试组织 | 沿用 M1Sub1 范式：`docs/M2/M2S1A/` 下设 `M2S1A工作计划.md`、`M2S1A工作进度.md`（验收后补 `M2S1A工作总结报告.md`）；实施期严禁修改上位 M2 三文档；测试独立为 `tests/m2/test_schemas.py` + `.venv` 内 `pytest` 一键入口 `tests/run_m2s1a_tests.py` | ✅ 已确认 |

---

## 三、 工作包进度追踪表（`WP1` ~ `WP4`）

| 编号 | 工作包名称 | 计划涉及文件 | 状态 | 实测摘要（通过/失败/静态审计） | 完成日期 |
| :---: | :--- | :--- | :---: | :--- | :---: |
| **Plan** | 编制 M2S1A 工作计划与进度文档 | `docs/M2/M2S1A/M2S1A工作计划.md`<br>`docs/M2/M2S1A/M2S1A工作进度.md` | ✅ 已完成 | 已通过 `/grill-me` 逐项拍板确认 `D-01` ~ `D-04` 并完成计划与进度文档编写 | 2026-11-29 |
| **WP1** | 最小工程底座、独立 `.venv` 与测试运行器 | `pyproject.toml`<br>`.gitignore`<br>`src/civ5_agent_console/__init__.py`<br>`src/civ5_agent_console/schemas/__init__.py`<br>`tests/run_m2s1a_tests.py`<br>`tests/m2/test_schemas.py` | ✅ 已完成 | 阶段 1（环境与 AST 审计）`9/9` 通过；阶段 2（`pytest`）`6/6` 通过；`--filter` 过滤通过；`git status` 严格符合白名单 | 2026-11-29 |
| **WP2** | `common.py` 与 `game_state.py` 全部 DTO 及契约单测 | `src/civ5_agent_console/schemas/common.py`<br>`src/civ5_agent_console/schemas/game_state.py`<br>`src/civ5_agent_console/schemas/__init__.py`<br>`tests/m2/test_schemas.py` | ✅ 已完成 | 阶段 1（环境与 4 文件 AST 审计）`9/9` 通过；阶段 2（`pytest`）`13/13` 通过；覆盖《03》最小基线、EXP-05 快照、F1~F10 全量契约、`DEV-05`、`A-06` 与负向拦截 | 2026-11-29 |
| **WP3** | `actions.py`、`bridge.py` 与统一重导出及契约单测 | `src/civ5_agent_console/schemas/actions.py`<br>`src/civ5_agent_console/schemas/bridge.py`<br>`src/civ5_agent_console/schemas/__init__.py`<br>`tests/m2/test_schemas.py` | ✅ 已完成 | 阶段 1（环境与 6 文件 AST 审计）`9/9` 通过；阶段 2（`pytest`）`18/18` 通过；覆盖全部 8 类异步结算、`end_turn`、7 字段心跳/`ping`、模式切换、跨回合同步、`SnapshotV2Document` 往返与负向拦截 | 2026-11-29 |
| **WP4** | 全量回归、零耦合静态审计与工作总结报告 | `docs/M2/M2S1A/M2S1A工作总结报告.md`<br>`docs/M2/M2S1A/M2S1A工作进度.md` | ✅ 已完成 | 阶段 1（环境与 6 文件 AST 审计）`9/9` 通过；阶段 2（`pytest`）`18/18` 通过；`git status` 白名单核验零污染；已交付《M2S1A工作总结报告.md》 | 2026-11-29 |

---

## 四、 待上级评审回写的文档偏离与增补台账

> 本台账记录实施期间相对 `docs/M2/` 三份上位文档的**增补项、细化项与偏离项**，严禁直接修改上位文档，待 WP4 汇总至《M2S1A工作总结报告.md》由上级评审拍板后统一更新：

| 台账编号 | 涉及上位文档与章节 | 类型 | 内容摘要 | 对应决策 |
| :---: | :--- | :---: | :--- | :---: |
| **M2S1A-SYNC-01** | `模块2设计进度.md` §三 | 细分 | 原 `M2-S1`（工程底座 + 子模块 1A + 子模块 1B）细分为独立子模块任务包：**`M2S1A`**（最小工程底座 + `schemas/*` + 独立测试 `test_schemas.py` / `run_m2s1a_tests.py`）与 **`M2S1B`**（`mcp_server/config.py`、`errors.py`、默认快照与配置单测）。 | D-01、D-04 |
| **M2S1A-SYNC-02** | `模块2内部接口设计.md` §2.3 | 增补/细化 | 在 `schemas/common.py` 中确立统一基类 `Civ5BaseDTO`（`ConfigDict(extra="ignore", populate_by_name=True)`）与 `DEV-05` 职责分工边界（`schemas/` 仅补齐可空默认值与基础数值边界，Lua `{}` vs `[]` 二义性清洗明确归子模块 4A `normalizer.py`）。 | D-03 |
| **M2S1A-SYNC-03** | `模块2内部接口设计.md` §2.3 & `M2S1A工作计划.md` §4.3 | 实装对齐细化 | 对照 `mod/Lua/CAB_InfoCollector.lua`（`F9`、`F10`）实装细化 2 处 DTO 契约：`PolicyOptionsDTO.unlockable_branches` 采用独立 `UnlockableBranchDTO`（`branch_id`、`branch_type`、`name`、`help`）；`UnitPromotionsDTO.earned_promotions` 采用对象模型 `EarnedPromotionDTO`（`promotion_id`、`promotion_type`、`name`、`help`）而非计划草案中的 `list[str]`。 | — |
| **M2S1A-SYNC-04** | `模块2内部接口设计.md` §2.3 & `M2S1A工作计划.md` §4.4~4.5 | 实装对齐细化 | 对照 `mod/Lua/CAB_TaskExecutor.lua` 与 `mod/Lua/CAB_ExternalIO.lua` 实装细化 2 处契约：① `PurchasePlotResultDTO` 主坐标字段对齐 M1 实装 `x`/`y`（并经 `AliasChoices` 兼容 `target_x`/`target_y`）；② `HeartbeatDTO` 与 `PingResultDTO` 的 `active_player` 允许 `-1`（引擎未就绪回退值），不施加 `ge=0`。 | — |

---

## 五、 跨会话交接日志（Session Log）

### Session 0 — 2026-11-29（规划与 `/grill-me` 决策对齐会话）
* **完成工作**：
  1. 完整研读 `docs/M2/` 三份上位设计文档（`模块2设计说明.md`、`模块2内部接口设计.md`、`模块2设计进度.md`），交叉核对 `docs/03_接口设计说明书.md` §2、`tests/exp05/schemas.py`、`docs/M1/模块1工作总结报告.md` 与 `docs/M1/模块1内部接口设计.md` 全量 20 项 IPC 实际输出字段，并参照 `docs/M1/M1Sub1/` 成熟文档范式；
  2. 核查仓库现状：确认本机全局 Python 为 `3.14.6`，仓库根目录下尚未创建 `pyproject.toml`、`.venv/` 与 `src/`，`.gitignore` 已忽略 `.venv/` 但尚未包含 `data/runtime/`；
  3. 通过 `/grill-me` 逐分支与用户拍板确认全部 4 项核心决策（`D-01` ~ `D-04`）；
  4. 创建 `docs/M2/M2S1A/` 目录并完成 `M2S1A工作计划.md` 与 `M2S1A工作进度.md` 编写（未修改任何上位文档与代码文件）。
* **交接给下一会话（WP1 接力提示）**：
  * 立即启动 **WP1（最小工程底座、独立 `.venv` 与测试运行器）**：
    1. 在 `Civ5AgentBridge/` 根目录新建 `pyproject.toml`（`src` 布局、`requires-python >= 3.14`、核心依赖 `mcp>=2.0` / `pydantic>=2.10` / `anyio>=4.0`、开发依赖 `pytest>=8.0` / `pytest-asyncio>=0.24` / `httpx>=0.27`、预声明 `[project.scripts] civ5-mcp = "civ5_agent_console.mcp_server.cli:main"`），并在 `.gitignore` 补齐 `data/runtime/`；
    2. 创建仓库本地独立虚拟环境 `Civ5AgentBridge/.venv`（`python -m venv Civ5AgentBridge/.venv`），在 `.venv` 中执行 `pip install -e .[dev]`，核验 `mcp.server.mcpserver.MCPServer`、`pydantic`（v2）、`pytest` 均可正常导入（若 Python 3.14 下 `mcp` 版本解析有特殊情况，登记至 `M2S1A-SYNC-*` 台账）；
    3. 创建 `src/civ5_agent_console/__init__.py`、`src/civ5_agent_console/schemas/__init__.py`、`tests/run_m2s1a_tests.py` 与 `tests/m2/test_schemas.py` 底座自检用例，确认 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 退出码 `0` 全绿并更新本文档进度。

### Session 1 — 2026-11-29（WP1 实施与验收）
* **完成工作**：
  1. 在 `/grill-me` 补充对齐 WP1 3 项细节（包名 `civ5-agent-console` + `[tool.pytest.ini_options]`、两阶段报告风格 `run_m2s1a_tests.py`、WP1 即落地 `A-02` 静态 AST 零耦合守卫）；
  2. 新建 `pyproject.toml` 并在 `.gitignore` 中补齐 `data/runtime/`；
  3. 创建 `src/civ5_agent_console/__init__.py`（仅导出 `__version__ = "0.1.0"`）与 `src/civ5_agent_console/schemas/__init__.py`（`__all__ = []` 占位）；
  4. 创建 `Civ5AgentBridge/.venv`（Python `3.14.6`），执行 `pip install -e ".[dev]"` 成功安装可编辑包与全部依赖（实测版本：`mcp==2.3.0`、`pydantic==2.14.4`、`anyio==4.16.0`、`pytest==9.2.0`、`pytest-asyncio==1.5.0`、`httpx==0.29.0`）；
  5. 新建 `tests/m2/test_schemas.py`（6 项底座自检与 `A-02` AST 零耦合/零 `print()` 守卫）与 `tests/run_m2s1a_tests.py`（支持自动切入 `.venv`、两阶段检查与 `--filter`）；
  6. 运行 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 退出码 `0`（阶段 1 `9/9` 通过，阶段 2 `6/6` 通过），`--filter ast` 过滤实测 `2 passed, 4 deselected`；`git -C Civ5AgentBridge status --short` 确认仅改动白名单文件。
* **交接给下一会话（WP2 接力提示）**：
  * 立即启动 **WP2（`common.py` 与 `game_state.py` 全部 DTO 及契约单测）**：
    1. 核对 `docs/M2/M2S1A/M2S1A工作计划.md` §4.2、§4.3 与 `docs/M1/模块1内部接口设计.md`、`mod/Lua/CAB_InfoCollector.lua`（只读），创建 `src/civ5_agent_console/schemas/common.py` 与 `src/civ5_agent_console/schemas/game_state.py`；
    2. 在 `src/civ5_agent_console/schemas/__init__.py` 补齐 `common` 与 `game_state` 的 `__all__` 导出；
    3. 在 `tests/m2/test_schemas.py` 扩充《03》§2.1~§2.2 最小基线兼容、EXP-05 快照 `initial_overview` 反序列化、`DEV-05` 省略键补齐、`extra="ignore"` 与数值边界负向拦截用例，并运行 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 验收。

### Session 2 — 2026-11-29（WP2 实施与验收）
* **完成工作**：
  1. 只读核对 `docs/M2/模块2内部接口设计.md` §2.3、`tests/exp05/schemas.py`、`tests/exp05/snapshots/turn45_ambush_snapshot.json` 与 `mod/Lua/CAB_InfoCollector.lua`（`F1`~`F10`）；
  2. 新建 `src/civ5_agent_console/schemas/common.py`：实现 `Civ5BaseDTO`、12 个 `Literal` 类型别名及 `ConfirmRequiredDTO`、`ReadOnlyBlockedDTO`、`ToolErrorDTO`；
  3. 新建 `src/civ5_agent_console/schemas/game_state.py`：实现涵盖《03》§2.1~§2.2 与模块 1 `F1`~`F10` 全部只读接口及 MCP 聚合接口的 32 个 Pydantic v2 DTO（其中 `UnlockableBranchDTO` 与 `EarnedPromotionDTO` 严格对齐 `CAB_InfoCollector.lua` 实装并记入台账 `M2S1A-SYNC-03`）；
  4. 更新 `src/civ5_agent_console/schemas/__init__.py` 补齐 `common` 与 `game_state` 共 48 个公开符号导出；
  5. 扩充 `tests/m2/test_schemas.py` 至 13 项测试，运行 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 退出码 `0`（阶段 1 `9/9` 通过、扫描 4 个文件；阶段 2 `13/13` 通过），`git -C Civ5AgentBridge status --short` 确认严格遵守文件白名单。
* **交接给下一会话（WP3 接力提示）**：
  * 立即启动 **WP3（`actions.py`、`bridge.py` 与统一重导出及契约单测）**：
    1. 核对 `docs/M2/M2S1A/M2S1A工作计划.md` §4.4、§4.5 与 `mod/Lua/CAB_TaskExecutor.lua`、`mod/Lua/CAB_Bridge.lua`（只读），创建 `src/civ5_agent_console/schemas/actions.py` 与 `src/civ5_agent_console/schemas/bridge.py`；
    2. 在 `src/civ5_agent_console/schemas/__init__.py` 补齐 `actions` 与 `bridge` 全部符号导出；
    3. 在 `tests/m2/test_schemas.py` 扩充 8 类异步结算结果、`end_turn`、7 字段心跳、`BridgeStatusDTO`、模式切换、跨回合同步与 `SnapshotV2Document` JSON 往返测试，并运行 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 验收。

### Session 3 — 2026-11-29（WP3 实施与验收）
* **完成工作**：
  1. 只读核对 `mod/Lua/CAB_TaskExecutor.lua`（`FinalizeActionSettlement` 8 类结算与 `ExecuteEndTurn`）、`mod/Lua/CAB_Dispatcher.lua`（`ping`）、`mod/Lua/CAB_ExternalIO.lua`（`WriteHeartbeat` 7 字段）及 `docs/M1/模块1内部接口设计.md` §5.6；
  2. 新建 `src/civ5_agent_console/schemas/actions.py`：实现涵盖全部 8 类异步结算与 `end_turn` 的 11 个 Pydantic v2 DTO（其中 `PurchasePlotResultDTO` 对齐 M1 实装 `x`/`y` 并经 `AliasChoices` 兼容 `target_x`/`target_y`）；
  3. 新建 `src/civ5_agent_console/schemas/bridge.py`：实现 `HeartbeatDTO`、`PingResultDTO`、`BridgeStatusDTO`、`LoadSnapshotResultDTO`、`SwitchModeResultDTO`、`NextTurnSyncResultDTO` 与 `SnapshotV2Document` 共 7 个 DTO（记入台账 `M2S1A-SYNC-04`）；
  4. 更新 `src/civ5_agent_console/schemas/__init__.py` 补齐 `actions` 与 `bridge` 导出，四大子模块共 66 个公开符号全部就位；
  5. 扩充 `tests/m2/test_schemas.py` 至 18 项测试，运行 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 退出码 `0`（阶段 1 `9/9` 通过、扫描 6 个文件；阶段 2 `18/18` 通过）；`git -C Civ5AgentBridge status --short` 确认严格遵守文件白名单。
* **交接给下一会话（WP4 接力提示）**：
  * 立即启动 **WP4（全量回归、零耦合静态审计与工作总结报告）**：
    1. 复跑 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 确认退出码 `0` 全绿；
    2. 核查 `git -C Civ5AgentBridge status --short` 确认严格遵守文件白名单、上位 M2 三文档与 `mod/` 零修改；
    3. 编写 `docs/M2/M2S1A/M2S1A工作总结报告.md`（汇总 `A-01`~`A-08` 验收结论及 `M2S1A-SYNC-01`~`04` 回写建议）并更新本文档收口。

### Session 4 — 2026-11-29（WP4 全量验收审计与结项总结）
* **完成工作**：
  1. 复跑全量验收脚本 `python Civ5AgentBridge/tests/run_m2s1a_tests.py`，退出码 `0`（阶段 1 环境与 6 文件 AST 零耦合审计 `9/9` 通过，阶段 2 `pytest` `18/18` 通过）；
  2. 核查 `git -C Civ5AgentBridge status --short --untracked-files=all` 与 `git -C Civ5AgentBridge diff .gitignore`，确认严格遵守文件白名单，上位 M2 三文档、`docs/M1/`、`mod/` 与 `docs/01~03` 均零修改；
  3. 编制并交付正式结项报告 `docs/M2/M2S1A/M2S1A工作总结报告.md`（完整汇总 `A-01` ~ `A-08` 逐项验收证据与 `M2S1A-SYNC-01` ~ `M2S1A-SYNC-04` 上位文档回写建议）；
  4. 更新本文档总览看板、WP4 进度表与结项交接日志，M2S1A 全部工作包闭环收口。
* **交接给后续会话（M2 上级评审 / M2S1B 接力提示）**：
  * 提请 **M2 上级评审** 审阅《M2S1A工作总结报告.md》，验收通过后统一回写 `M2S1A-SYNC-01` ~ `M2S1A-SYNC-04` 至上位三文档；
  * 可基于已就绪的 `Civ5AgentBridge/.venv` 与 `civ5_agent_console.schemas` 立即启动 **M2S1B**（`mcp_server/config.py`、`mcp_server/errors.py`、默认离线快照与配置单测）。

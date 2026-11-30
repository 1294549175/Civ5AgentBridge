# M2S1B（配置层、异常基座与默认离线快照）工作进度与多会话交接记录

> [!NOTE]
> 本文档用于跨会话追踪 **M2S1B：配置层、异常基座与默认离线快照（`mcp_server/{__init__,config,errors}.py` + `data/snapshots/default_turn45_ambush.json`）** 的计划确认、分包编码、离线验收进度及交接上下文。每次新会话开始前应首先阅读本文档，完成后就地更新对应状态与交接日志。
>
> **红线提醒**：本子模块全过程**严禁直接修改**上位三文档（`docs/M2/模块2设计说明.md`、`模块2内部接口设计.md`、`模块2设计进度.md`）以及 `docs/M1/`、`mod/`、`docs/01~03` 和 M2S1A 已封版的 `src/civ5_agent_console/schemas/*`、`tests/m2/test_schemas.py`、`tests/run_m2s1a_tests.py`。全部需要同步回写上位文档的变更建议，统一先登记于本文档「四、待上级评审回写的文档偏离与增补台账」，最终汇总进《M2S1B工作总结报告.md》。

---

## 一、 当前总览看板

| 项目 | 当前状态 |
| :--- | :--- |
| **所属上级模块** | 模块 2：Civ5 MCP Server（`src/civ5_agent_console/mcp_server/`） |
| **本子模块范围** | 子模块 1B：集中配置层（`config.py`）+ 分层异常基座（`errors.py`）+ 包初始化（`mcp_server/__init__.py`）+ 默认完整 `civ5_snapshot_v2` 离线快照（`data/snapshots/default_turn45_ambush.json`）+ 独立单测与两阶段验收脚本 |
| **前置可启动性评估** | ✅ **可立即启动**（M2S1A 工程底座 `.venv` 与 `schemas/` 66 个公开符号已正式验收就绪） |
| **总体阶段** | ✅ **WP1 ~ WP4 全部完成，待 M2 上级评审验收** |
| **当前待执行工作包** | **无（已闭环，详见《M2S1B工作总结报告.md》）** |
| **最近一次测试结果** | ✅ `run_m2s1b_tests.py` 退出码 `0`（阶段 1：`12/12` 通过；阶段 2：`40 passed`，零警告）；`run_m2s1a_tests.py` 退出码 `0`（阶段 1：`9/9` 通过；阶段 2：`18 passed`，零警告）；`pytest tests/m2` 联合探测 `57 passed, 1 failed`（封版 `test_schemas.py` 同进程 `sys.modules` 顺序冲突，已记入 `M2S1B-SYNC-07`） |

---

## 二、 决策确认登记表（来自 2026-11-29 `/grill-me` 设计对齐）

| 编号 | 决策要点 | 已确认方案 | 状态 |
| :---: | :--- | :--- | :---: |
| **D-01** | 默认离线示例快照内容深度 | `data/snapshots/default_turn45_ambush.json` 升级为完整 **`civ5_snapshot_v2`**：保留 EXP-05 第 45 回合北河伏击全部战场/地形/迷雾真值敌军/`prev_handoff`，并补齐合理的内政深度段（`economy`、`city_details`、`research_options`、`policy_options`、`unit_promotions`、`end_turn_status`、`war_teams`），直接通过 `SnapshotV2Document` 强校验。 | ✅ 已确认 |
| **D-02** | 配置钳制与报错边界 | 严格对齐上位文档 §2.1：仅对点名的 3 项阈值（`confirm_token_ttl_sec` `[5.0, 600.0]`、`rpc_timeout_sec` `[1.0, 120.0]`、`chunk_size_bytes` `>= 4`）执行静默钳制；其余全部字段（含 `rpc_poll_interval_sec`、`sqlite_busy_retries`、`end_turn_skip_retry_delay_sec`、`port`、非法枚举、非法布尔环境变量、不可解析数字及互斥冲突）越界或非法一律抛 `ConfigValidationError`。 | ✅ 已确认 |
| **D-03** | 异常基座 DTO 转换与包导出边界 | `Civ5McpError` 提供 `to_tool_error_dto(tool_name=None) -> ToolErrorDTO`，`ReadOnlyViolationError` 额外提供 `to_read_only_blocked_dto(tool_name) -> ReadOnlyBlockedDTO`；`mcp_server/__init__.py` 仅轻量导出配置与异常符号，严禁隐式导入未实现子模块或引入运行时副作用。 | ✅ 已确认 |
| **D-04** | 验收脚本与 `pyproject.toml` 警告清理 | 沿用 M2S1A 范式：新建 `tests/run_m2s1b_tests.py`（阶段 1：`.venv` 环境 + `mcp_server` 零 `print()`/零非法依赖 AST 审计 + 默认快照校验；阶段 2：`pytest tests/m2/test_config_and_errors.py`）；并顺手在 `pyproject.toml` 补上 `asyncio_default_fixture_loop_scope = "function"` 消除 `pytest-asyncio` 警告。 | ✅ 已确认 |

---

## 三、 工作包进度追踪表（`WP1` ~ `WP4`）

| 编号 | 工作包名称 | 计划涉及文件 | 状态 | 实测摘要（通过/失败/静态审计） | 完成日期 |
| :---: | :--- | :--- | :---: | :--- | :---: |
| **Plan** | 编制 M2S1B 工作计划与进度文档 | `docs/M2/M2S1B/M2S1B工作计划.md`<br>`docs/M2/M2S1B/M2S1B工作进度.md` | ✅ 已完成 | 已通过 `/grill-me` 逐项拍板确认 `D-01` ~ `D-04` 并完成计划与进度文档编写 | 2026-11-29 |
| **WP1** | 异常基座、包初始化、`pyproject.toml` 警告清理与测试运行器 | `pyproject.toml`（仅增 1 行）<br>`src/civ5_agent_console/mcp_server/errors.py`<br>`src/civ5_agent_console/mcp_server/__init__.py`<br>`tests/run_m2s1b_tests.py`<br>`tests/m2/test_config_and_errors.py` | ✅ 已完成 | 阶段 1（8 通过 / 0 失败，AST 审计 3 文件 0 违规）+ 阶段 2 `12 passed` + M2S1A 回归 `18 passed`（双脚本零警告） | 2026-11-29 |
| **WP2** | 集中配置层 `McpServerConfig` 与全量配置单测 | `src/civ5_agent_console/mcp_server/config.py`<br>`src/civ5_agent_console/mcp_server/__init__.py`<br>`tests/m2/test_config_and_errors.py` | ✅ 已完成 | 阶段 1（9 通过 / 0 失败，AST 审计 4 文件 0 违规）+ 阶段 2 `37 passed` + M2S1A 回归 `18 passed`（双脚本零警告） | 2026-11-29 |
| **WP3** | 默认离线示例快照 `default_turn45_ambush.json` 与端到端校验 | `data/snapshots/default_turn45_ambush.json`<br>`tests/run_m2s1b_tests.py`<br>`tests/m2/test_config_and_errors.py` | ✅ 已完成 | 阶段 1（12 通过 / 0 失败，AST 审计 4 文件 0 违规 + 快照强校验/迷雾零泄露/经济一致）+ 阶段 2 `40 passed` + M2S1A 回归 `18 passed`（双脚本零警告） | 2026-11-29 |
| **WP4** | 全量回归验收、隔离核验与工作总结报告 | `docs/M2/M2S1B/M2S1B工作总结报告.md`<br>`docs/M2/M2S1B/M2S1B工作进度.md` | ✅ 已完成 | 双验收脚本全绿零警告（M2S1B `12+40` / M2S1A `9+18`）、`tests/m2` 联合探测发现并登记 `M2S1B-SYNC-07`、`git status` 白名单核验通过、总结报告定稿闭环 | 2026-11-29 |

---

## 四、 待上级评审回写的文档偏离与增补台账

> 本台账记录实施期间相对 `docs/M2/` 三份上位文档的**增补项、细化项与偏离项**，严禁直接修改上位文档，待 WP4 汇总至《M2S1B工作总结报告.md》由上级评审拍板后统一更新：

| 台账编号 | 涉及上位文档与章节 | 类型 | 内容摘要 | 对应决策 |
| :---: | :--- | :---: | :--- | :---: |
| **M2S1B-SYNC-01** | `模块2内部接口设计.md` §2.1 | 细化 | 明确非钳制数值配置项的严格校验边界（`rpc_poll_interval_sec` `[0.001, 5.0]`、`sqlite_busy_retries` `[0, 200]`、`end_turn_skip_retry_delay_sec` `[0.0, 10.0]`、`port` `[1, 65535]`）以及布尔环境变量白名单解析，越界或非法统一抛 `ConfigValidationError`。 | D-02 |
| **M2S1B-SYNC-02** | `模块2内部接口设计.md` §2.2 | 增补 | 在 `Civ5McpError` 基类增补 `to_tool_error_dto(tool_name: str \| None = None) -> ToolErrorDTO`，在 `ReadOnlyViolationError` 增补 `to_read_only_blocked_dto(tool_name: str) -> ReadOnlyBlockedDTO`，便于后续 `runtime.py` / `server.py` 统一结构化错误输出。 | D-03 |
| **M2S1B-SYNC-03** | `模块2设计说明.md` §2.1 & `模块2设计进度.md` §三、§五 | 增补/销项 | 新增独立验收脚本 `tests/run_m2s1b_tests.py`（待 `M2-S5` 汇入 `tests/run_m2_tests.py`）；同步在 `pyproject.toml` 补充 `asyncio_default_fixture_loop_scope = "function"` 销项 M2S1A 交接备忘中的 `PytestDeprecationWarning`。 | D-04 |
| **M2S1B-SYNC-04** | `模块2内部接口设计.md` §2.2 & §3.3 | 细化/纠偏 | 6 个异常子类构造签名统一为 `(message: str, *, code: str \| None = None, details: Mapping[str, Any] \| None = None)`（均要求显式传入 `message`），`Civ5McpError` 对空/纯空白 `code` 抛 `ValueError`；建议同步修正 §3.3（line 141）伪代码 `LuaRpcError(code, resp["error"], details=...)` 为关键字传参 `LuaRpcError(resp["error"], code=code, details=...)` 供后续 M2-S2 对齐调用。 | WP1 `/grill-me` |
| **M2S1B-SYNC-05** | `模块2内部接口设计.md` §2.1 & §4.1 | 细化 | `McpServerConfig.from_env_and_args` 严格拦截未知 CLI 键及别名/规范名同时传入冲突，并将全部解析失败与 Pydantic `ValidationError` 统一转为 `ConfigValidationError`（直接构造 `McpServerConfig(...)` 保留 Pydantic 原生 `ValidationError` 与 3 项钳制）；显式传入的相对 `mock_snapshot_path` 原样保留为 `Path(raw)`，由后续 `M2-S3 SnapshotStore.resolve_snapshot_path` 统一处理基准目录解析与防 `..` 越界校验。 | WP2 `/grill-me` |
| **M2S1B-SYNC-06** | `模块2设计说明.md` §5.2 & `模块2内部接口设计.md` §2.3 & §4.2 | 细化 | 明确 `default_turn45_ambush.json` 内政可操作性与 `end_turn_status` 策略：`policy_options.can_adopt_now = true`、单位 `103` 设为晋升就绪（含 `PROMOTION_INSTA_HEAL`），静态 `end_turn_status` 保持 `ENDTURN_BLOCKING_UNITS`（`blocking_unit_id = 101`）交由后续 M2-S3 沙盘加载后动态重算阻塞优先级；`unit_contexts` 保持 `{}` 由 M2-S3 按需计算。 | WP3 `/grill-me` |
| **M2S1B-SYNC-07** | `模块2设计进度.md` §三（`M2-S5` 验收要点） | 增补/风险提示 | 单进程联合运行 `pytest tests/m2` 时，字母序先执行的 `test_config_and_errors.py` 会将 `civ5_agent_console.mcp_server` 载入 `sys.modules`，触发封版 `test_schemas.py::test_top_level_package_metadata_and_isolation` 假失败（独立运行均全绿）；建议 `M2-S5` 汇入 `run_m2_tests.py` 时对 `test_schemas.py` 做子进程隔离或经评审升级该断言。 | WP4 联合测试实测 |

---

## 五、 跨会话交接日志（Session Log）

### Session 0 — 2026-11-29（规划与 `/grill-me` 决策对齐会话）
* **完成工作**：
  1. 完整研读 `docs/M2/` 三份上位设计文档（`模块2设计说明.md`、`模块2内部接口设计.md`、`模块2设计进度.md`），交叉核对 `docs/M2/M2S1A/` 成熟范式、`pyproject.toml`、`src/civ5_agent_console/schemas/{common,bridge}.py` 与 `tests/exp05/snapshots/turn45_ambush_snapshot.json`；
  2. 核查仓库现状：确认 `data/` 与 `src/civ5_agent_console/mcp_server/` 尚未创建，M2S1A 的 `.venv` 与 `schemas/` 已完整就绪；
  3. 通过 `/grill-me` 逐分支与用户拍板确认全部 4 项核心决策（`D-01` ~ `D-04`）；
  4. 创建 `docs/M2/M2S1B/` 目录并完成 `M2S1B工作计划.md` 与 `M2S1B工作进度.md` 编写（未修改任何上位文档与代码文件）。
* **交接给下一会话（WP1 接力提示）**：
  * 立即启动 **WP1（异常基座、包初始化、`pyproject.toml` 警告清理与测试运行器）**：
    1. 在 `pyproject.toml` 的 `[tool.pytest.ini_options]` 中增加 `asyncio_default_fixture_loop_scope = "function"`；
    2. 新建 `src/civ5_agent_console/mcp_server/errors.py`（实现 `Civ5McpError` 与 6 个子类 + `to_tool_error_dto` / `to_read_only_blocked_dto`）及 `src/civ5_agent_console/mcp_server/__init__.py`（轻量导出异常符号，无副作用、无 `print()`）；
    3. 新建 `tests/run_m2s1b_tests.py`（参考 `tests/run_m2s1a_tests.py` 两阶段风格：阶段 1 环境 + `mcp_server` AST 零 `print()`/零非法依赖审计，预留 WP3 快照强校验钩子；阶段 2 运行 `pytest tests/m2/test_config_and_errors.py`）；
    4. 新建 `tests/m2/test_config_and_errors.py`（覆盖全部异常类、错误码、`details` 拷贝隔离、DTO 转换与 AST 静态审计），运行 `python Civ5AgentBridge/tests/run_m2s1b_tests.py` 验收全绿并更新本文档。

### Session 1 — 2026-11-29（WP1 完成与验收入库）
* **完成工作**：
  1. 在 `pyproject.toml` 的 `[tool.pytest.ini_options]` 补充 `asyncio_default_fixture_loop_scope = "function"`，彻底消除 `pytest-asyncio` 弃用警告；
  2. 新建 `src/civ5_agent_console/mcp_server/errors.py`，实现 `Civ5McpError`（含 `code` 非空校验、`details` 浅拷贝隔离与 `to_tool_error_dto`）及 6 个统一构造签名子类（`ConfigValidationError`、`BridgeConnectionError`、`BridgeTimeoutError`、`LuaRpcError`、`ReadOnlyViolationError` 含 `to_read_only_blocked_dto`、`SnapshotError`）；
  3. 新建 `src/civ5_agent_console/mcp_server/__init__.py`，轻量重导出全部 7 个异常类，无任何运行时副作用；
  4. 新建 `tests/run_m2s1b_tests.py`（含阶段 1 环境/依赖/AST 零 `print()` 零 `sys.stdout` 零非法导入审计 + WP3 快照校验钩子，及阶段 2 pytest）与 `tests/m2/test_config_and_errors.py`（12 项 WP1 用例）；
  5. 运行 `python Civ5AgentBridge/tests/run_m2s1b_tests.py`（阶段 1：8 通过/0 失败，阶段 2：`12 passed`）与 `python Civ5AgentBridge/tests/run_m2s1a_tests.py`（阶段 1：9 通过/0 失败，阶段 2：`18 passed`），均退出码 `0` 且零警告；登记 `M2S1B-SYNC-04`。
* **交接给下一会话（WP2 接力提示）**：
  * 启动 **WP2（集中配置层 `McpServerConfig` 与全量配置单测）**：
    1. 新建 `src/civ5_agent_console/mcp_server/config.py`，实现 `resolve_repo_root`、`resolve_default_live_db_path`、`resolve_default_snapshots_dir`、`resolve_default_mock_snapshot_path` 与 `McpServerConfig(BaseModel)`（`frozen=True, extra="forbid"`、`from_env_and_args`、3 项钳制与其余严格校验、6 级 `runtime_mode` 判定及互斥拦截）；
    2. 更新 `src/civ5_agent_console/mcp_server/__init__.py` 补齐配置类与路径推导函数导出；
    3. 扩充 `tests/m2/test_config_and_errors.py` 覆盖全量配置单测并复跑 `run_m2s1b_tests.py`。

### Session 2 — 2026-11-29（WP2 完成与验收入库）
* **完成工作**：
  1. 通过 `/grill-me` 对齐 WP2 三项实现细节（CLI 未知键/别名冲突严格拦截、直接构造 `McpServerConfig(...)` vs `from_env_and_args(...)` 异常边界、显式相对 `mock_snapshot_path` 原样保留）；
  2. 新建 `src/civ5_agent_console/mcp_server/config.py`，实现 `resolve_repo_root`、`resolve_default_live_db_path`、`resolve_default_snapshots_dir`、`resolve_default_mock_snapshot_path` 与冻结模型 `McpServerConfig`（全量 15 项字段、`CLI > Env > Default`、`from_env_and_args`、3 项阈值静默钳制、其余严格边界校验、6 级 `runtime_mode` 判定顺序及互斥冲突拦截）；
  3. 更新 `src/civ5_agent_console/mcp_server/__init__.py` 补齐 5 个配置/路径符号导出（总计 12 个轻量公开符号）；
  4. 扩充 `tests/m2/test_config_and_errors.py`（新增 25 项 WP2 用例，覆盖 `B-03`/`B-04`/`B-05`），复跑 `python Civ5AgentBridge/tests/run_m2s1b_tests.py`（阶段 1：9 通过/0 失败，AST 审计 4 文件 0 违规；阶段 2：`37 passed`）与 `python Civ5AgentBridge/tests/run_m2s1a_tests.py`（阶段 1：9 通过/0 失败；阶段 2：`18 passed`），均退出码 `0` 且零警告；登记 `M2S1B-SYNC-05`。
* **交接给下一会话（WP3 接力提示）**：
  * 启动 **WP3（默认离线示例快照 `default_turn45_ambush.json` 与端到端校验）**：
    1. 基于只读资产 `tests/exp05/snapshots/turn45_ambush_snapshot.json` 新建完整 `civ5_snapshot_v2` 快照 `data/snapshots/default_turn45_ambush.json`（保留 EXP-05 战场/地形/迷雾真值并补齐全部内政深度段，`hidden_fog_enemies` 严禁泄露至 `visible_enemies`）；
    2. 扩充 `tests/m2/test_config_and_errors.py` 校验 `McpServerConfig().mock_snapshot_path` 存在、通过 `SnapshotV2Document.model_validate_json` 强校验与 JSON 往返无损、整型字典键解析、`economy` 与 `initial_overview.yields` 数值一致及迷雾零泄露；
    3. 复跑 `run_m2s1b_tests.py` 验证阶段 1 默认快照强校验钩子由 `[跳过]` 转为 `[通过]` 且全量测试零警告通过。

### Session 3 — 2026-11-29（WP3 完成与验收入库）
* **完成工作**：
  1. 通过 `/grill-me` 对齐 WP3 两项实现细节（`policy_options.can_adopt_now=true` 与单位 `103` 晋升就绪并保留静态 `ENDTURN_BLOCKING_UNITS` 交由 M2-S3 动态重算；`unit_contexts` 保持 `{}` 且 `run_m2s1b_tests.py` 阶段 1 升级为严格失败 + 迷雾/经济核验）；
  2. 新建完整 `civ5_snapshot_v2` 默认离线快照 `data/snapshots/default_turn45_ambush.json`（100% 继承 EXP-05 战场/地形/迷雾真值与 `prev_handoff`，补齐 `economy`、北京 `city_details["1"]`、`research_options`、`policy_options`、`unit_promotions`、`end_turn_status`、`war_teams`）；
  3. 升级 `tests/run_m2s1b_tests.py` 阶段 1：默认快照缺失从 `[跳过]` 改为 `[失败]`，并新增迷雾零泄露核验与 `economy` / `initial_overview.yields` 数值一致核验；
  4. 扩充 `tests/m2/test_config_and_errors.py`（新增 3 项 WP3 专项用例，覆盖默认配置路径、JSON 往返、EXP-05 真值继承、迷雾零泄露、整型字典键反序列化与内政深度段完整性）；
  5. 复跑 `python Civ5AgentBridge/tests/run_m2s1b_tests.py`（阶段 1：12 通过 / 0 失败；阶段 2：`40 passed`）与 `python Civ5AgentBridge/tests/run_m2s1a_tests.py`（阶段 1：9 通过 / 0 失败；阶段 2：`18 passed`），均退出码 `0` 且零警告；`git status --short` 确认严守白名单；登记 `M2S1B-SYNC-06`。
* **交接给下一会话（WP4 接力提示）**：
  * 启动 **WP4（全量回归验收、隔离核验与工作总结报告）**：
    1. 复跑 `python Civ5AgentBridge/tests/run_m2s1b_tests.py` 与 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 核验全量通过且零 `PytestDeprecationWarning`；
    2. 核对 `git -C Civ5AgentBridge status --short` 与 `git diff`，确认严格遵守文件白名单；
    3. 编写 `docs/M2/M2S1B/M2S1B工作总结报告.md`，汇总 `B-01` ~ `B-08` 验收证据与 `M2S1B-SYNC-01` ~ `M2S1B-SYNC-06` 上位文档回写建议并更新本文档闭环。

### Session 4 — 2026-11-29（WP4 全量回归验收、隔离核验与结项闭环）
* **完成工作**：
  1. 通过 `/grill-me` 确认《M2S1B工作总结报告.md》沿用 M2S1A 7 章正式验收模板、补充 `tests/m2` 全量联合 pytest 探测，且保持工作区不执行 `git commit`；
  2. 复跑 `python Civ5AgentBridge/tests/run_m2s1b_tests.py`（阶段 1：`12/12` 通过；阶段 2：`40 passed`，零警告）与 `python Civ5AgentBridge/tests/run_m2s1a_tests.py`（阶段 1：`9/9` 通过；阶段 2：`18 passed`，零警告），双脚本均退出码 `0`；
  3. 执行 `.venv/Scripts/python.exe -m pytest Civ5AgentBridge/tests/m2 -v` 联合探测（`57 passed, 1 failed`），定位唯一失败系封版 `test_schemas.py::test_top_level_package_metadata_and_isolation` 与 `test_config_and_errors.py` 同进程 `sys.modules` 顺序冲突而非代码耦合，严守封版红线不改动测试并登记为 `M2S1B-SYNC-07` 提示后续 `M2-S5` 处理；
  4. 核验 `git -C Civ5AgentBridge status --short --untracked-files=all` 与 `git diff .gitignore`，确认严格遵守文件白名单且上位三文档、`docs/M1/`、`mod/`、`schemas/*` 零触碰；
  5. 编写定稿 `docs/M2/M2S1B/M2S1B工作总结报告.md`（完整对账 `B-01` ~ `B-08` 与 `M2S1B-SYNC-01` ~ `M2S1B-SYNC-07`）并更新本文档闭环。
* **结项状态**：M2S1B 全部 4 个工作包（`WP1` ~ `WP4`）已验收闭环，可正式呈报 M2 上级评审并衔接启动 `M2-S2`（SQLite 实时 IPC 传输层）。

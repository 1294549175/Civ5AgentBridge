# M2S1B（配置层、异常基座与默认离线快照）工作总结报告

> [!IMPORTANT]
> 本报告为 **模块 2：Civ5 MCP Server（`src/civ5_agent_console/mcp_server/`）** 下属 **子模块 1B：配置层、异常基座与默认离线快照（`mcp_server/{__init__,config,errors}.py` + `data/snapshots/default_turn45_ambush.json`）** 的正式结项与验收呈报文档，供模块 2（M2）上级评审会话开展子模块验收及上位设计文档同步回写使用。
>
> **隔离红线执行声明**：在 M2S1B 规划、编码、测试与审计全过程中，严格执行决策 `D-01` ~ `D-04` 与验收项 `B-08`，**未对 `docs/M2/` 下三份上位设计文档（`模块2设计说明.md`、`模块2内部接口设计.md`、`模块2设计进度.md`）以及 `docs/M2/M2S1A/*`、`docs/M1/`、`mod/`、`docs/01~03`、M2S1A 已封版的 `src/civ5_agent_console/__init__.py`、`src/civ5_agent_console/schemas/*`、`tests/m2/test_schemas.py`、`tests/run_m2s1a_tests.py` 和历史测试文件做任何修改**。全部接口增补、细化与跨套件整合建议均集中汇总于本报告第六章（`M2S1B-SYNC-01` ~ `M2S1B-SYNC-07`）。

---

## 一、 子模块建设总览与验收结论

### 1.1 子模块职责定位与建设范围

`M2S1B` 在 M2S1A 已封版的 `.venv` 工程底座与 66 符号 `civ5_agent_console.schemas` 之上，交付模块 2 全部后续子模块（`M2-S2` ~ `M2-S5`）共同依赖的**集中配置层**、**统一分层异常基座**与**完整 `civ5_snapshot_v2` 默认离线示例快照**：

* **分层异常基座（`mcp_server/errors.py`）**：定义 `Civ5McpError` 基类与 6 个领域子类（`ConfigValidationError`、`BridgeConnectionError`、`BridgeTimeoutError`、`LuaRpcError`、`ReadOnlyViolationError`、`SnapshotError`），提供 `to_tool_error_dto()` 与 `to_read_only_blocked_dto()` 结构化 DTO 转换，并实施 `details` 浅拷贝隔离与 `code` 非空校验；
* **集中配置层（`mcp_server/config.py`）**：实现冻结模型 `McpServerConfig`（全量 15 项字段、`frozen=True, extra="forbid"`）、`from_env_and_args()`（严格 `CLI > Env > Default` 优先级、6 级 `runtime_mode` 判定、互斥参数拦截、3 项静默钳制与其余严格报错）以及去硬编码动态路径推导函数（`resolve_repo_root`、`resolve_default_live_db_path`、`resolve_default_snapshots_dir`、`resolve_default_mock_snapshot_path`）；
* **轻量命名空间导出（`mcp_server/__init__.py`）**：零副作用重导出全部 12 个基础公开符号（7 个异常类 + `McpServerConfig` + 4 个路径推导函数），严禁导入未实现同级模块或产生任何 I/O；
* **默认离线示例快照（`data/snapshots/default_turn45_ambush.json`）**：基于只读历史资产 EXP-05 第 45 回合北河伏击升级为完整 `civ5_snapshot_v2` 文档，100% 保留战场/地形/迷雾真值与 `prev_handoff`，并补齐 7 大内政与系统深度段，严格满足 `M2-R02` 战争迷雾零泄露；
* **警告销项与离线验收套件**：在 `pyproject.toml` 仅增 1 行 `asyncio_default_fixture_loop_scope = "function"` 消除 `pytest-asyncio` 弃用警告，交付 `tests/m2/test_config_and_errors.py`（40 项单测）与双阶段一键验收脚本 `tests/run_m2s1b_tests.py`。

对照《M2S1B工作计划.md》，本子模块分设的 **规划阶段（`Plan`）+ 4 个串行工作包（`WP1` ~ `WP4`）** 已全部按期闭环：

| 阶段 / 工作包 | 核心交付目标 | 完成状态 | 完成日期 |
| :---: | :--- | :---: | :---: |
| **Plan** | 前置可启动性核查、4 项关键设计决策（`D-01` ~ `D-04`）拍板、工作计划与进度看板编制 | ✅ 已完成 | 2026-11-29 |
| **WP1** | `pyproject.toml` 警告清理、`errors.py`（7 异常类 + DTO 转换）、`mcp_server/__init__.py`、`run_m2s1b_tests.py` 与异常/AST 审计首批单测 | ✅ 已完成 | 2026-11-29 |
| **WP2** | `config.py`（`McpServerConfig` 15 项字段 + 4 个路径推导函数 + 优先级/互斥/钳制/严格校验）、补齐 `__init__.py` 导出与全量配置单测 | ✅ 已完成 | 2026-11-29 |
| **WP3** | 完整 `civ5_snapshot_v2` 默认离线快照 `default_turn45_ambush.json`、阶段 1 快照/迷雾/经济强核验激活与端到端单测 | ✅ 已完成 | 2026-11-29 |
| **WP4** | 双脚本回归与 `tests/m2` 联合核验、AST 审计、`git status` 白名单核验、进度收口与本总结报告编制 | ✅ 已完成 | 2026-11-29 |

### 1.2 总体自评结论

* **单向依赖与 `stdio` 零污染**：`mcp_server/{__init__,config,errors}.py` 与顶层 `civ5_agent_console/__init__.py` 共 4 个文件经 AST 静态审计，确认零 `print()`、零 `sys.stdout` 写入、零非法外部依赖（无 `mcp`/`sqlite3`/`asyncio`/`httpx`/`anyio` 或未实现同级子模块导入），严格落实 `M2-R01` 与 `M2-R06`。
* **契约完备与默认快照就绪**：`McpServerConfig` 15 项字段、6 级 `runtime_mode` 判定、3 项钳制与其余越界严格报错 100% 落实 `D-02`；`default_turn45_ambush.json` 直接通过 `SnapshotV2Document.model_validate_json()` 强校验与 JSON 往返无损，`hidden_fog_enemies`（3 支匈奴军团）与 `visible_enemies`（1 支蛮族弓手）零交集。
* **自动化验收与零警告回归**：`python Civ5AgentBridge/tests/run_m2s1b_tests.py` 退出码 `0`（阶段 1：`12/12` 通过，阶段 2：`40/40` 通过，零 `PytestDeprecationWarning`）；`python Civ5AgentBridge/tests/run_m2s1a_tests.py` 退出码 `0`（阶段 1：`9/9` 通过，阶段 2：`18/18` 通过，零 `PytestDeprecationWarning`）。
* **验收建议**：**`B-01` ~ `B-08` 全部 8 项验收指标均已达成，申请 M2 上级评审予以正式验收通过。**

---

## 二、 交付物清单与文件隔离边界核验

### 2.1 永久交付与修改文件清单（严格落于白名单内）

| 文件路径（相对 `Civ5AgentBridge/`） | 操作类型 | 规模（行数） | 核心交付内容与职责 |
| :--- | :---: | :---: | :--- |
| `pyproject.toml` | 仅增 1 行 | 32 行 | 在 `[tool.pytest.ini_options]` 下补充 `asyncio_default_fixture_loop_scope = "function"`，消除 `pytest-asyncio` 弃用警告 |
| `src/civ5_agent_console/mcp_server/__init__.py` | 新建 | 46 行 | `mcp_server` 包轻量初始化，无副作用重导出全部 12 个基础公开符号（`__all__`） |
| `src/civ5_agent_console/mcp_server/errors.py` | 新建 | 141 行 | `Civ5McpError` 基类与 6 个领域异常子类、`details` 拷贝隔离、`to_tool_error_dto` 与 `to_read_only_blocked_dto` |
| `src/civ5_agent_console/mcp_server/config.py` | 新建 | 770 行 | 冻结配置模型 `McpServerConfig`（15 字段、`from_env_and_args`、6 级模式判定、互斥拦截、3 项钳制与严格校验）及 4 个动态路径推导函数 |
| `data/snapshots/default_turn45_ambush.json` | 新建 | 608 行 | 基于 EXP-05 升级的完整 `civ5_snapshot_v2` 默认离线示例快照（含 7 大内政与系统深度段及迷雾隔离） |
| `tests/m2/test_config_and_errors.py` | 新建 | 880 行 | 40 项单元测试（分层异常、DTO 转换、AST 审计、15 字段优先级、互斥冲突、动态路径推导、钳制/越界校验、默认快照完整性与迷雾零泄露） |
| `tests/run_m2s1b_tests.py` | 新建 | 366 行 | M2S1B 独立双阶段一键验收脚本（自动切入 `.venv`、阶段 1 环境/AST/快照/迷雾/经济核验、阶段 2 `pytest`、支持 `--filter`/`-k`） |
| `docs/M2/M2S1B/M2S1B工作计划.md` | 新建 | 246 行 | M2S1B 决策定稿（`D-01`~`D-04`）、约束红线、接口契约、WP1~WP4 拆分与 `B-01`~`B-08` 验收矩阵 |
| `docs/M2/M2S1B/M2S1B工作进度.md` | 新建并闭环 | — | 多会话进度看板、待回写台账（`M2S1B-SYNC-01`~`07`）与 `Session 0` ~ `Session 4` 完整交接日志 |
| `docs/M2/M2S1B/M2S1B工作总结报告.md` | 新建 | 本文档 | M2S1B 正式结项验收报告与上位文档回写建议书 |

### 2.2 红线文件零污染核验（`B-08`）

经 `git -C Civ5AgentBridge status --short --untracked-files=all` 与 `git -C Civ5AgentBridge diff .gitignore` 复核：

* 工作区中 M2S1B 产生与变更的文件严格落于上述白名单内（`.gitignore` 的单行变更系前序 M2S1A 既有修改，M2S1B 零触碰）；
* **严禁修改清单零触碰**：`docs/M2/模块2设计说明.md`、`docs/M2/模块2内部接口设计.md`、`docs/M2/模块2设计进度.md`、`docs/M2/M2S1A/*`、`docs/01~03_*.md`、`docs/M1/`、`mod/`、`src/civ5_agent_console/__init__.py`、`src/civ5_agent_console/schemas/*`、`tests/m2/test_schemas.py`、`tests/run_m2s1a_tests.py`、`tests/exp05~07/*`、`tests/m1sub1~4/*` 均保持零改动；
* 仓库内不存在任何属于后续子模块（`M2-S2` ~ `M2-S5`）的未授权文件（如 `sqlite_ipc.py`、`snapshot_store.py`、`mock_sandbox.py`、`normalizer.py`、`safety_guard.py`、`runtime.py`、`server.py`、`cli.py`、`__main__.py`）。

---

## 三、 异常基座、配置层与默认快照实现明细

### 3.1 分层异常基座（`mcp_server/errors.py`，7 个公开类）

* **基类 `Civ5McpError(Exception)`**：
  * 构造签名：`__init__(self, code: str, message: str, details: Mapping[str, Any] | None = None) -> None`，对空串或纯空白 `code` 显式抛出 `ValueError`；
  * `self.details = dict(details) if details is not None else {}` 浅拷贝隔离，防止外部字典篡改影响异常实例；`super().__init__(f"[{self.code}] {self.message}")`；
  * 提供 `to_tool_error_dto(self, tool_name: str | None = None) -> ToolErrorDTO`（返回 `ToolErrorDTO` 且内部 `details` 再次浅拷贝隔离）。
* **6 个统一构造签名领域子类**（签名统一为 `(self, message: str, *, code: str | None = None, details: Mapping[str, Any] | None = None)`，均要求显式传入 `message`）：
  * `ConfigValidationError`（默认 `code = "CONFIG_INVALID"`）
  * `BridgeConnectionError`（默认 `code = "BRIDGE_UNAVAILABLE"`）
  * `BridgeTimeoutError`（默认 `code = "RPC_TIMEOUT"`）
  * `LuaRpcError`（默认 `code = "LUA_RPC_ERROR"`，支持通过关键字 `code=` 透传模块 1 上游细分错误码如 `AI_TURN_LOCKED`）
  * `ReadOnlyViolationError`（默认 `code = "READ_ONLY_MODE"`，额外提供 `to_read_only_blocked_dto(self, tool_name: str) -> ReadOnlyBlockedDTO`）
  * `SnapshotError`（默认 `code = "SNAPSHOT_INVALID"`）

### 3.2 集中配置层与动态路径推导（`mcp_server/config.py`，5 个公开符号）

* **4 个去硬编码路径推导函数**：
  * `resolve_repo_root() -> Path`：基于 `config.py` 向上定位包含 `pyproject.toml` 或 `src/civ5_agent_console` 的 `Civ5AgentBridge` 仓库根目录；
  * `resolve_default_live_db_path() -> Path`：优先检测 `resolve_repo_root().parent` 是否为 `Sid Meier's Civilization 5` 目录或包含 `ModUserData`，推导 `<Civ5用户目录>/ModUserData/Civ5AgentBridge-1.db`；非标准目录时安全回退至 `Path.home() / "Documents" / "My Games" / "Sid Meier's Civilization 5" / "ModUserData" / "Civ5AgentBridge-1.db"`；
  * `resolve_default_snapshots_dir() -> Path`：返回 `resolve_repo_root() / "data" / "snapshots"`；
  * `resolve_default_mock_snapshot_path(snapshots_dir: Path | None = None) -> Path`：返回 `(snapshots_dir or resolve_default_snapshots_dir()) / "default_turn45_ambush.json"`。
* **冻结模型 `McpServerConfig(BaseModel)`**（`ConfigDict(frozen=True, extra="forbid")`）：
  * 全量覆盖 15 项配置字段（`runtime_mode`、`live_db_path`、`mock_snapshot_path`、`snapshots_dir`、`read_only`、`confirm_token_ttl_sec`、`rpc_timeout_sec`、`rpc_poll_interval_sec`、`chunk_size_bytes`、`sqlite_busy_retries`、`end_turn_skip_retry_delay_sec`、`transport`、`host`、`port`、`log_level`）；
  * `from_env_and_args(cli_overrides=None, env=None)` 严格执行 `CLI（非 None） > Env（非空串） > Default` 优先级、未知 CLI 键与别名/规范名重复传入拦截、6 级 `runtime_mode` 判定顺序、CLI 路径互斥冲突（`mock_snapshot` vs `live_db`）与路径/模式矛盾拦截；
  * 严格落实决策 `D-02`：仅对 `confirm_token_ttl_sec`（`[5.0, 600.0]`）、`rpc_timeout_sec`（`[1.0, 120.0]`）、`chunk_size_bytes`（`>= 4`）执行静默钳制；其余数值字段（`rpc_poll_interval_sec` `[0.001, 5.0]`、`sqlite_busy_retries` `[0, 200]`、`end_turn_skip_retry_delay_sec` `[0.0, 10.0]`、`port` `[1, 65535]`）、非空 `host`、布尔环境变量白名单（`1/true/yes/on` vs `0/false/no/off`）、枚举及 NaN/Inf/不可解析值一律在 `from_env_and_args` 中统一转为 `ConfigValidationError`；直接调用 `McpServerConfig(...)` 保留 Pydantic 原生 `ValidationError` 与 3 项钳制行为；
  * 显式传入的相对 `mock_snapshot_path` 保持原样 `Path(raw)`，留交后续 `M2-S3 SnapshotStore.resolve_snapshot_path()` 统一执行基准目录拼接与防 `..` 路径逃逸校验。

### 3.3 默认离线示例快照（`data/snapshots/default_turn45_ambush.json`）

* **元信息**：`schema_version = "civ5_snapshot_v2"`、`scenario_id = "DEFAULT_TURN45_NORTH_RIVER_AMBUSH"`、`recorded_from_mode = "MOCK"`、`recorded_at = "2026-11-29T00:00:00Z"`、`sight_radius = 2`。
* **EXP-05 战场真值 100% 继承与迷雾隔离**：第 45 回合中国（`active_player_id = 0`）、3 支己方单位（`101 UNIT_SCOUT`、`102 UNIT_COMPOSITE_BOWMAN`、`103 UNIT_SPEARMAN`）、北京（`city_id = 1`, `can_range_strike = true`）、20 格 `map_tiles`（含 4 格未探索 `initially_revealed = false`）、完整保留 `prev_handoff`；`visible_enemies` 仅含 1 支蛮族弓手 `63:501`，`hidden_fog_enemies` 完整保留 3 支未揭盲匈奴军团（`2:901`、`2:902`、`2:903`），零泄露。
* **完整 7 大内政与系统深度段**：
  * `economy`：与 `initial_overview.yields` 数值完全一致（金币 `265`、回合金 `15`、科研 `42`、文化 `18`、信仰 `6`、总信仰 `95`、快乐度 `7`、马 `4`/铁 `2`、丝绸 `1`/香料 `1`）；
  * `city_details`：北京（`"1"`，反序列化为整型键 `1`）完整 9 段详情；
  * `research_options`：当前研发 `TECH_CONSTRUCTION`（建筑学，剩 2 回合）、3 个可选科技、9 个已研科技；
  * `policy_options`：文化 `120`、下个政策花费 `105`、`can_adopt_now = true`（开箱支持 `adopt_policy` 测试）；
  * `unit_promotions`：`101`/`102`/`103` 三支单位完整晋升态（反序列化为整型键），其中 `103` 设为 `is_promotion_ready = true` 并含 `PROMOTION_INSTA_HEAL`、`PROMOTION_SHOCK_1`、`PROMOTION_DRILL_1`（开箱支持 `promote_unit` 测试）；
  * `end_turn_status`：`is_turn_active = true`、`can_end_turn_now = false`、`blocking_type_name = "ENDTURN_BLOCKING_UNITS"`、`blocking_unit_id = 101`；
  * `war_teams`：`[63]`（蛮族阵营），`unit_contexts = {}`（由 `M2-S3` 按需动态计算）。

---

## 四、 自动化验收测试与静态审计结果

运行环境：`Civ5AgentBridge/.venv/Scripts/python.exe`（`Python 3.14.6`、`pydantic 2.14.4`、`pytest 9.2.0`、`pytest-asyncio 1.5.0`、`anyio 4.16.0`）

### 4.1 M2S1B 独立双阶段验收（`python Civ5AgentBridge/tests/run_m2s1b_tests.py`）

* **退出码**：`0`（全程零 `PytestDeprecationWarning`）
* **阶段 1：环境依赖、静态 AST 审计与快照强校验（`12/12` 通过，失败 `0` 项）**：
  1. `Python >= 3.14` 校验（实测 `3.14.6`）；
  2. 导入 `pydantic`（`2.14.4`）；
  3. 导入 `pytest`（`9.2.0`）；
  4. 导入 `civ5_agent_console`（`__version__=0.1.0`）；
  5. 导入 `civ5_agent_console.schemas`；
  6. 导入 `civ5_agent_console.mcp_server`；
  7. 导入 `civ5_agent_console.mcp_server.errors`；
  8. 导入 `civ5_agent_console.mcp_server.config`；
  9. `B-01` 静态 AST 审计（扫描 `civ5_agent_console/__init__.py`、`mcp_server/__init__.py`、`mcp_server/errors.py`、`mcp_server/config.py` 共 4 文件：零 `print()`、零 `sys.stdout` 写入、零非法外部/未实现子模块依赖）；
  10. 默认离线快照 `SnapshotV2Document` 强校验（`scenario_id=DEFAULT_TURN45_NORTH_RIVER_AMBUSH`）；
  11. 默认离线快照迷雾零泄露核验（`hidden=3, visible=1, overlap=0`）；
  12. 默认离线快照经济与态势数值一致核验（`gold=265, gpt=15`）。
* **阶段 2：`pytest tests/m2/test_config_and_errors.py`（`40/40` 通过，耗时 `0.26s`）**：

| 所属阶段 | 用例名称（含参数化展开计数） | 验证覆盖点 | 结果 |
| :---: | :--- | :--- | :---: |
| WP1 | `test_civ5_mcp_error_base_behavior_and_details_isolation` | `Civ5McpError` 字符串格式、`code` 非空校验、`details` 浅拷贝隔离（`B-02`） | PASSED |
| WP1 | `test_to_tool_error_dto_conversion_and_isolation` | `to_tool_error_dto` 输出合法 `ToolErrorDTO` 及 `details` 隔离（`B-02`） | PASSED |
| WP1 | `test_all_error_subclasses_defaults_and_overrides`（×6） | 6 个异常子类默认错误码、关键字覆盖与继承关系（`B-02`） | PASSED |
| WP1 | `test_lua_rpc_error_keyword_code_override` | `LuaRpcError` 关键字透传上游模块 1 细分错误码（`B-02`） | PASSED |
| WP1 | `test_read_only_violation_error_to_read_only_blocked_dto` | `ReadOnlyViolationError.to_read_only_blocked_dto` 输出 `ReadOnlyBlockedDTO`（`B-02`） | PASSED |
| WP1 | `test_mcp_server_init_exports_and_top_level_isolation` | `mcp_server/__init__.py` 12 符号导出与顶层 `__init__.py` 隔离（`B-01`） | PASSED |
| WP1 | `test_ast_no_print_no_stdout_and_strict_import_boundary` | AST 审计 4 文件零 `print()`、零 `sys.stdout`、零非法依赖（`B-01`） | PASSED |
| WP2 | `test_config_defaults_immutability_and_extra_forbid` | 15 项默认值、`frozen=True` 不可变性与 `extra="forbid"`（`B-05`） | PASSED |
| WP2 | `test_dynamic_path_resolution_and_non_standard_fallback` | 标准 Civ5 目录动态路径推导与非标准目录 `Path.home()` 回退（`B-04`） | PASSED |
| WP2 | `test_cli_over_env_over_default_all_15_fields` | 全部 15 字段 `CLI > Env > Default` 三层覆盖与环境变量空串回退（`B-03`） | PASSED |
| WP2 | `test_relative_mock_snapshot_preserved_and_snapshots_dir_derivation` | 相对 `mock_snapshot_path` 原样保留与 `snapshots_dir` 联动推导（`B-04`） | PASSED |
| WP2 | `test_runtime_mode_6_level_precedence_and_mutex_conflicts` | 6 级 `runtime_mode` 判定顺序、CLI 互斥与模式/路径矛盾拦截（`B-03`） | PASSED |
| WP2 | `test_cli_unknown_keys_duplicate_aliases_and_blank_paths_rejected` | 未知 CLI 键、别名与规范名重复传参、空白路径拦截（`B-03`） | PASSED |
| WP2 | `test_three_clamped_thresholds_and_invalid_numeric_rejection` | 3 项阈值静默钳制及 NaN/Inf/不可解析数字抛 `ConfigValidationError`（`B-05`） | PASSED |
| WP2 | `test_strict_validation_rejects_out_of_range_and_illegal_values`（×17） | 非钳制数值越界、非法布尔/枚举/空 `host` 等 17 组负向用例（`B-05`） | PASSED |
| WP2 | `test_direct_init_preserves_pydantic_validation_error_and_boundary_values` | 直接构造 `McpServerConfig(...)` 保留 `ValidationError` 与精确边界值（`B-05`） | PASSED |
| WP3 | `test_default_config_mock_snapshot_exists_and_roundtrips_v2` | 默认 `mock_snapshot_path` 存在、`SnapshotV2Document` 强校验与 JSON 往返无损（`B-04`/`B-06`） | PASSED |
| WP3 | `test_default_snapshot_preserves_exp05_truth_and_zero_fog_leakage` | EXP-05 战场/地形/`prev_handoff` 真值继承与迷雾零泄露（`B-06`） | PASSED |
| WP3 | `test_default_snapshot_domestic_depth_int_keys_and_consistency` | 7 大内政深度段完整、整型字典键反序列化与经济/态势数值一致（`B-06`） | PASSED |

### 4.2 M2S1A 零破坏回归与 `tests/m2` 联合测试核验

1. **M2S1A 独立回归（`python Civ5AgentBridge/tests/run_m2s1a_tests.py`）**：退出码 `0`——阶段 1 `9/9` 通过，阶段 2 `18/18` 通过，**零 `PytestDeprecationWarning`**（确认 `pyproject.toml` 补齐 `asyncio_default_fixture_loop_scope = "function"` 已彻底销项 M2S1A 交接备忘）。
2. **`tests/m2` 全量联合 `pytest` 探测（`.venv/Scripts/python.exe -m pytest Civ5AgentBridge/tests/m2 -v`）**：共收集 `58` 项用例，`57 passed, 1 failed`（零警告）。唯一失败项为 M2S1A 已封版文件 `tests/m2/test_schemas.py::test_top_level_package_metadata_and_isolation` 第 78 行 `assert "civ5_agent_console.mcp_server" not in sys.modules`：
   * **根因定位**：pytest 按文件名字母序先执行 `test_config_and_errors.py`，已将 `civ5_agent_console.mcp_server` 载入同一 Python 进程的 `sys.modules`，导致后执行的 `test_schemas.py` 误判。该现象**并非**顶层包泄露（`civ5_agent_console/__init__.py` 零改动，独立运行 `run_m2s1a_tests.py` 与 `test_schemas.py` 均 100% 通过）；
   * **处置**：严守 M2S1B 禁止修改 `tests/m2/test_schemas.py` 红线，不在本子模块改动封版测试，已登记为 **`M2S1B-SYNC-07`** 交由 `M2-S5` 汇总 `tests/run_m2_tests.py` 时通过子进程隔离断言解决。

---

## 五、 验收标准矩阵逐项对账表（`B-01` ~ `B-08`）

| 验收项 | 验收内容 | 计划判定标准 | 实测验证证据 | 验收结论 |
| :---: | :--- | :--- | :--- | :---: |
| **B-01** | 零 `print()` 与单向依赖 AST 审计 | AST 静态扫描 `mcp_server/{__init__,config,errors}.py` 零 `print()`、零 `sys.stdout` 写入、零非法依赖；`civ5_agent_console/__init__.py` 零改动 | `run_m2s1b_tests.py` 阶段 1 AST 审计（扫描 4 文件）通过 + `test_ast_no_print_no_stdout_and_strict_import_boundary`、`test_mcp_server_init_exports_and_top_level_isolation` 通过 | ✅ **通过** |
| **B-02** | 分层异常体系与 DTO 结构化转换 | `Civ5McpError` 与 6 个子类错误码 100% 对齐 §2.2；`to_tool_error_dto` / `to_read_only_blocked_dto` 输出合法 DTO；`details` 拷贝隔离 | `test_config_and_errors.py` 10 项异常专项用例全部 PASSED | ✅ **通过** |
| **B-03** | `CLI > Env > Default` 与互斥冲突拦截 | 全部 15 字段验证三层覆盖；CLI 同时传 `mock_snapshot` 与 `live_db` 或模式与路径矛盾抛 `ConfigValidationError`；6 级 `runtime_mode` 准确 | `test_cli_over_env_over_default_all_15_fields`、`test_runtime_mode_6_level_precedence_and_mutex_conflicts`、`test_cli_unknown_keys_duplicate_aliases_and_blank_paths_rejected` 全部 PASSED | ✅ **通过** |
| **B-04** | 动态路径推导与去硬编码 | 默认 `live_db_path` 动态推导无硬编码用户名；非标准目录回退 `Path.home()/Documents/...`；默认 `mock_snapshot_path` 指向存在的正式快照 | `test_dynamic_path_resolution_and_non_standard_fallback`、`test_relative_mock_snapshot_preserved_and_snapshots_dir_derivation`、`test_default_config_mock_snapshot_exists_and_roundtrips_v2` 全部 PASSED | ✅ **通过** |
| **B-05** | 严格区分“3 项钳制”与“其余越界报错”（`D-02`） | 3 项阈值静默钳制；其余非钳制数值/布尔/枚举/不可解析值一律抛 `ConfigValidationError`；`frozen=True` 禁止属性篡改 | `test_config_defaults_immutability_and_extra_forbid`、`test_three_clamped_thresholds_and_invalid_numeric_rejection`、`test_strict_validation_rejects_out_of_range_and_illegal_values`（×17）、`test_direct_init_preserves_pydantic_validation_error_and_boundary_values` 全部 PASSED | ✅ **通过** |
| **B-06** | 默认示例快照 `civ5_snapshot_v2` 完整性与迷雾合规 | 通过 `SnapshotV2Document` 强校验且 JSON 往返无损；7 大内政深度段完整；`hidden_fog_enemies` 与 `visible_enemies` 零交集 | `run_m2s1b_tests.py` 阶段 1 三项快照核验通过 + WP3 3 项快照单测全部 PASSED | ✅ **通过** |
| **B-07** | 无警告回归与 M2S1A 零破坏 | `run_m2s1b_tests.py` 与 `run_m2s1a_tests.py` 均退出码 `0` 全绿且零 `PytestDeprecationWarning` | 双脚本实测均退出码 `0`（40 passed + 18 passed），全程零警告 | ✅ **通过** |
| **B-08** | 隔离纪律与总结交付 | `git status` 仅包含白名单文件；上位三文档、`docs/M1/`、`mod/`、`schemas/*` 零改动；完成总结报告与进度闭环 | `git status --short --untracked-files=all` 与 `git diff .gitignore` 核验严格合规；本报告与《M2S1B工作进度.md》已闭环 | ✅ **通过** |

---

## 六、 上位设计文档回写建议清单（`M2S1B-SYNC-01` ~ `M2S1B-SYNC-07`）

以下为 M2S1B 实施期间形成并登记于《M2S1B工作进度.md》第四章的 **上位文档同步建议台账**，提请 M2 上级评审在验收通过后统一回写至 `docs/M2/` 对应文档：

### `M2S1B-SYNC-01`：明确非钳制数值配置项边界与布尔环境变量白名单（对应决策 `D-02`）
* **目标文档与章节**：`docs/M2/模块2内部接口设计.md` §2.1
* **变更类型**：细化
* **建议回写内容**：补充除 3 项静默钳制阈值外的非钳制字段合法边界：`rpc_poll_interval_sec` `[0.001, 5.0]`、`sqlite_busy_retries` `[0, 200]`、`end_turn_skip_retry_delay_sec` `[0.0, 10.0]`、`port` `[1, 65535]`、`host` 非空去空白，以及布尔环境变量白名单（`1/true/yes/on` vs `0/false/no/off`，大小写不敏感）；越界或非法统一抛出 `ConfigValidationError`。

### `M2S1B-SYNC-02`：补充异常基座结构化 DTO 转换方法签名（对应决策 `D-03`）
* **目标文档与章节**：`docs/M2/模块2内部接口设计.md` §2.2
* **变更类型**：增补
* **建议回写内容**：在 `Civ5McpError` 基类补充 `to_tool_error_dto(tool_name: str | None = None) -> ToolErrorDTO`，在 `ReadOnlyViolationError` 补充 `to_read_only_blocked_dto(tool_name: str) -> ReadOnlyBlockedDTO`，便于 `runtime.py` / `server.py` 统一结构化错误输出。

### `M2S1B-SYNC-03`：登记独立验收脚本 `run_m2s1b_tests.py` 与 `pyproject.toml` 警告销项（对应决策 `D-04`）
* **目标文档与章节**：`docs/M2/模块2设计说明.md` §2.1 & `docs/M2/模块2设计进度.md` §三、§五
* **变更类型**：增补 / 销项
* **建议回写内容**：将 `M2S1B` 标记为 `✅ 已完成`，登记独立验收脚本 `tests/run_m2s1b_tests.py`（待 `M2-S5` 汇入 `tests/run_m2_tests.py`），并销项 M2S1A 遗留的 `pytest-asyncio` 弃用警告（`pyproject.toml` 已补充 `asyncio_default_fixture_loop_scope = "function"`）。

### `M2S1B-SYNC-04`：统一 6 个异常子类构造签名并修正 §3.3 伪代码调用（对应 WP1 `/grill-me`）
* **目标文档与章节**：`docs/M2/模块2内部接口设计.md` §2.2 & §3.3
* **变更类型**：细化 / 纠偏
* **建议回写内容**：明确 6 个异常子类构造签名统一为 `(message: str, *, code: str | None = None, details: Mapping[str, Any] | None = None)`，`Civ5McpError` 对空/纯空白 `code` 抛 `ValueError`；同步修正 §3.3（line 141）伪代码 `LuaRpcError(code, resp["error"], details=...)` 为关键字传参 `LuaRpcError(resp["error"], code=code, details=...)`，避免后续 `M2-S2` 位置参数误用。

### `M2S1B-SYNC-05`：明确 `from_env_and_args` 与直接构造的异常边界及相对快照路径职责分工（对应 WP2 `/grill-me`）
* **目标文档与章节**：`docs/M2/模块2内部接口设计.md` §2.1 & §4.1
* **变更类型**：细化
* **建议回写内容**：明确 `McpServerConfig.from_env_and_args` 严格拦截未知 CLI 键与别名/规范名重复传入冲突，并将全部解析错误及 Pydantic `ValidationError` 统一转为 `ConfigValidationError`（直接调用 `McpServerConfig(...)` 保留 Pydantic 原生 `ValidationError` 与 3 项钳制）；显式传入的相对 `mock_snapshot_path` 原样保留为 `Path(raw)`，由后续 `M2-S3 SnapshotStore.resolve_snapshot_path` 统一处理基准目录解析与防 `..` 越界校验。

### `M2S1B-SYNC-06`：明确默认示例快照的内政可操作性、`end_turn_status` 动态重算与 `unit_contexts` 策略（对应 WP3 `/grill-me`）
* **目标文档与章节**：`docs/M2/模块2设计说明.md` §5.2 & `docs/M2/模块2内部接口设计.md` §2.3 & §4.2
* **变更类型**：细化
* **建议回写内容**：明确 `data/snapshots/default_turn45_ambush.json` 已升级为完整 `civ5_snapshot_v2`，其中 `policy_options.can_adopt_now = true`、单位 `103` 设为晋升就绪（含 `PROMOTION_INSTA_HEAL`），静态 `end_turn_status` 保持 `ENDTURN_BLOCKING_UNITS`（`blocking_unit_id = 101`）交由 `M2-S3` 沙盘加载后动态重算阻塞优先级；`unit_contexts` 保持 `{}` 由 `M2-S3` 按需计算。

### `M2S1B-SYNC-07`：提示 `M2-S5` 合并 `tests/m2` 联合回归时处理 `test_schemas.py` 跨文件 `sys.modules` 隔离（对应 WP4 联合测试实测）
* **目标文档与章节**：`docs/M2/模块2设计进度.md` §三（`M2-S5` 验收要点）
* **变更类型**：增补 / 风险提示
* **建议回写内容**：实测单进程运行 `pytest tests/m2` 时，因字母序先执行 `test_config_and_errors.py` 已导入 `civ5_agent_console.mcp_server`，导致 M2S1A 封版用例 `tests/m2/test_schemas.py::test_top_level_package_metadata_and_isolation` 断言 `assert "civ5_agent_console.mcp_server" not in sys.modules` 触发假失败。建议 `M2-S5` 在编写 `tests/run_m2_tests.py` 时将 `test_schemas.py` 的纯净导入检查置于独立子进程，或经评审授权将该单条断言升级为 `subprocess` 洁净环境检查。

---

## 七、 后续子模块开发衔接建议

1. **面向 `M2-S2`（SQLite 实时 IPC 传输层 `sqlite_ipc.py`）**：
   * 直接复用 `McpServerConfig` 中的 `live_db_path`、`rpc_timeout_sec`、`rpc_poll_interval_sec`、`chunk_size_bytes`、`sqlite_busy_retries` 及异常类 `BridgeConnectionError`、`BridgeTimeoutError`、`LuaRpcError`；
   * 特别注意 `M2S1B-SYNC-04`：抛出 `LuaRpcError` 时须使用关键字传参 `LuaRpcError(err_msg, code=err_code, details=...)`。
2. **面向 `M2-S3`（快照仓库与离线沙盘 `snapshot_store.py` / `mock_sandbox.py`）**：
   * 默认快照 `McpServerConfig().mock_snapshot_path` 已指向就绪的 `data/snapshots/default_turn45_ambush.json`（完整 `civ5_snapshot_v2`），原 `tests/exp05/snapshots/turn45_ambush_snapshot.json` 保持未改，可直接用于验证 v1 兼容水合；
   * `SnapshotStore.resolve_snapshot_path` 需承接相对路径基于 `config.snapshots_dir` 的拼接及防 `..` 越界校验（失败抛 `SnapshotError`）；`MockSandbox` 加载快照后按需计算 `unit_contexts` 并动态重算 `end_turn_status` 阻塞优先级。
3. **面向 `M2-S4` & `M2-S5`（归一化/安全守卫/运行时/MCP Server 与 CLI）**：
   * `safety_guard.py` 拦截只读模式写操作时直接抛出 `ReadOnlyViolationError`，由 `runtime.py` / `server.py` 统一调用 `to_read_only_blocked_dto(tool_name)` 或 `Civ5McpError.to_tool_error_dto(tool_name)` 输出契约化响应；
   * `cli.py` 解析命令行参数后直接交由 `McpServerConfig.from_env_and_args(cli_overrides=...)` 统一完成优先级合并、互斥拦截与配置校验；
   * `M2-S5` 汇入 `tests/run_m2_tests.py` 时请参考 `M2S1B-SYNC-07` 处理 `test_schemas.py` 的进程级 `sys.modules` 隔离。

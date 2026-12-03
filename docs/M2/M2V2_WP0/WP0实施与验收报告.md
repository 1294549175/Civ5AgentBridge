# M2V2-WP0 实施与验收报告（底座兼容修复、横向拆分骨架与配置/守卫/快照升级）

> **完成时间**：2026-12-02  
> **所属阶段**：模块 2 V2（`M2-V2`）第 0 工作包（`M2V2-WP0`）  
> **对应总纲**：[M2_V2整改与能力补齐总纲.md](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/docs/M2/M2_V2整改与能力补齐总纲.md)

---

## 一、 核心交付清单

### 1. 共享纯 DTO 契约层（`src/civ5_agent_console/schemas/`）
* [common.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/common.py)：
  * 保留 `ActionTypeLiteral`（8 值）零改动；
  * 新增 `UnitMissionCategoryLiteral`（严格对齐 `CAB_Executor_Unit.lua` 全量 31 项扩展单位任务）与封闭联合 `UnitCandidateActionTypeLiteral = ActionTypeLiteral | UnitMissionCategoryLiteral`（39 项合法枚举，持续严格拒绝非法字符串）；
  * 扩展 `RiskCategoryLiteral` 至 8 类高危风险分类（新增 `UNIT_MISSION_HIGH_RISK`、`CITY_DESTRUCTIVE`、`IDEOLOGY_REVOLUTION`、`DIPLOMACY_HIGH_RISK`、`ESPIONAGE_COUP`）。
* [game_state.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/game_state.py)：
  * 拓宽 `CandidateActionDTO.action_type` 为 `UnitCandidateActionTypeLiteral`，补齐 `mission_category`、`build_type`、`build_turns`、`upgrade_unit_type`（兼容别名 `upgrade_to_unit_type`）、`upgrade_cost`、`target_city_id`，彻底根除 M1-V2 开拓者/工人/升级/核武/伟人候选归一化崩溃缺陷；
  * 为 `EconomyDTO` 新增可选 `gold_breakdown` 与 `resource_details` 字段。
* [bridge.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/bridge.py)：
  * `NextTurnSyncResultDTO` 新增 `interrupted_by_diplo_prompt`、`pending_diplo_prompt`，并将 `overview` 放宽为 `TurnOverviewDTO | None = None` 以支撑 `WPD` AI 外交弹窗唤醒；
  * `SnapshotV2Document` 支持 `schema_version: Literal["civ5_snapshot_v2", "civ5_snapshot_v3"]` 与可选 `v2_extensions: dict[str, Any]`。
* [__init__.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/__init__.py)：完整保留既有 79 个导出符号，追加导出 `UnitMissionCategoryLiteral`、`UnitCandidateActionTypeLiteral`（总计 81 个导出符号）。

### 2. 配置、快照存储与离线沙盘底座（`config.py` / `snapshot_store.py` / `mock_sandbox.py` / `safety_guard.py`）
* [config.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/config.py)：
  * 新增 `resolve_default_oracle_audit_log_path()`（默认 `<repo_root>/data/runtime/oracle_audit.jsonl`）；
  * `McpServerConfig` 新增 3 个冻结字段：`oracle_audit_log_path`（Env `CIV5_MCP_ORACLE_AUDIT_LOG_PATH` / CLI 别名 `oracle_audit_log`）、`diplo_prompt_poll_interval_sec`（默认 `0.5`，静默钳制 `[0.1, 5.0]`）、`explored_map_max_page_size`（默认 `400`，严格校验 `[1, 800]`）。
* [snapshot_store.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/snapshot_store.py)：`_hydrate_snapshot_dict` 原生识别 `civ5_snapshot_v3` 与 `civ5_snapshot_v2`。
* [mock_sandbox.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/mock_sandbox.py)：保存并无损导出 `v2_extensions`；`get_empire_economy(include_details=True)` 动态合成对齐 `CAB_Collector_Core.lua` 的 `gold_breakdown` 与 `resource_details`。
* [safety_guard.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/safety_guard.py)：同步文档契约说明覆盖 V2 全量 8 类高危风险分类及人在环/无人值守双模兼容定位。

### 3. 双模运行时门面与 MCP 服务层（`runtime.py` / `server.py`）
* [runtime.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/runtime.py)：
  * 新增可复用参数校验辅助函数（`_require_optional_strict_int`、`_require_non_empty_str`、`_require_bool`）；
  * 新增统一写安全双层护栏辅助方法 `_guard_write_action(...)`，供后续 `WPA`~`WPE` 零重复复用；
  * 升级 `get_empire_intel(scope="ALL", include_details=False)` 与 `_get_empire_economy(include_details=False)`，在 `LIVE`/`MOCK` 双模式下透传财政与资源明细。
* [server.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/server.py)：
  * `get_empire_intel` 工具新增可选参数 `include_details: bool = False`；
  * 预留 `_register_v2_domain_tools(server, runtime)` 域装配入口（严禁注册或引用任何 Oracle 工具），同步升级 `SERVER_INSTRUCTIONS`。

---

## 二、 自动化验收结果

| 验收套件 | 命令 | 结果 |
| :--- | :--- | :--- |
| **M2 全量离线回归** | `python Civ5AgentBridge/tests/run_m2_tests.py` | ✅ 全绿（阶段 1：5/5 子进程通过；阶段 2：9/9 AST 与 18 工具契约通过；阶段 3：12/12 E2E 通过） |
| **M2V2-WP0 专项单测** | `Civ5AgentBridge\.venv\Scripts\python.exe -m pytest Civ5AgentBridge/tests/m2/test_m2v2_wp0_foundation.py -v` | ✅ `6 passed`（覆盖 31 类扩展单位候选、双模 `include_details`、8 类风险与 `_guard_write_action`、3 项配置校验、`civ5_snapshot_v3` 往返与零 Oracle 暴露） |
| **M3 共享契约兼容性回归** | `python Civ5AgentBridge/tests/run_m3_tests.py` | ✅ 全绿（阶段 1：4/4 子进程通过；阶段 2：4/4 AST 与轻量导入通过；阶段 3：15/15 单元通过） |

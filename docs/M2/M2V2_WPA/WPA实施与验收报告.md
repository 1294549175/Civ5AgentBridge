# M2V2-WPA 实施与验收报告（全图探索、元数据、通知/科技树与全量单位任务）

> **完成时间**：2026-12-03  
> **所属阶段**：模块 2 V2（`M2-V2`）阶段 A（`M2V2-WPA`，+5 标准 MCP Tools，累计 23 Tools）  
> **对应总纲**：[M2_V2整改与能力补齐总纲.md](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/docs/M2/M2_V2整改与能力补齐总纲.md)

---

## 一、 核心交付清单

### 1. 共享纯 DTO 契约层（`src/civ5_agent_console/schemas/`）
* [world_map.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/world_map.py)（NEW）：
  * 精准对齐模块 1 `CAB_Collector_Tactical.lua`（L860-L1403）与 `CAB_Executor_Unit.lua`（L1390-L1459），新增 `TechStatusLiteral` 与 13 个强类型 Pydantic v2 DTO：`CivTraitDTO`、`GameMetadataDTO`、`ExploredTileYieldsDTO`、`ExploredMapRectDTO`、`ExploredTileDTO`（严格迷雾分层）、`ExploredMapDTO`、`NotificationItemDTO`、`NotificationsDTO`、`TechUnlocksDTO`、`TechTreeNodeDTO`、`TechTreeDTO`、`PlotImprovementStateDTO`、`UnitMissionResultDTO`。
* [__init__.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/__init__.py)：零破坏保留既有 81 个符号，追加导出 14 个新符号（累计 95 个）。

### 2. LIVE 载荷归一化、离线 MOCK 沙盘、双模运行时与 MCP 工具层（`src/civ5_agent_console/mcp_server/`）
* [normalizer.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/normalizer.py)：新增 5 个不可变 `DEV-05` 归一化方法（`normalize_game_metadata`、`normalize_explored_map`、`normalize_notifications`、`normalize_tech_tree`、`normalize_unit_mission_result`）。
* [_mock_v2_world_unit.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_mock_v2_world_unit.py)（NEW）与 [mock_sandbox.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/mock_sandbox.py)：
  * 横向拆分私有域子模块，实现 4 项只读查询（含严格战争迷雾 `M2-R02` 分层剥离、分页与矩形窗归一化、科技树 DAG 合成）与全量 31 类单位任务轻量状态机（建城、改良、掠夺、升级、解散、休眠唤醒、换位、空军/核爆宣战守卫及 13 类伟人/宗教消耗技能）。
* [_runtime_v2_world_unit.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_runtime_v2_world_unit.py)（NEW）与 [runtime.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/runtime.py)：
  * 实现严格前置参数校验（`page_size` 上限安全阀、矩形窗四参数齐备、`BUILD_IMPROVEMENT` 必填 `build_type`、7 类定向任务必填坐标）、复用 `_guard_write_action` 对 `FOUND_CITY`/`DELETE`/`NUKE`/`GIFT_UNIT` 与 `allow_declare_war=True` 执行两步 `confirm_token` 护栏（附 best-effort 单位预览）。
* [_tools_v2_world_unit.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_tools_v2_world_unit.py)（NEW）与 [server.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/server.py)：
  * 挂载 5 个清晰具名标准 MCP Tools（`get_game_metadata`、`get_explored_map`、`get_notifications`、`get_tech_tree`、`execute_unit_mission`），累计 23 Tools，永久零 Oracle 暴露。

### 3. 双进程模拟 Lua 桩、专项测试与 AST 审计同步
* [simulated_lua_worker.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/simulated_lua_worker.py)：增补 4 项 `AI_TURN_READONLY_WHITELIST` 与 5 项 IPC 模拟（含 30 节点大载荷科技树触发 UTF-8 自动分片拼装）。
* [test_m2v2_wpa_world_unit.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/test_m2v2_wpa_world_unit.py)（NEW）：覆盖 `DEV-05` 归一化、迷雾隔离、31 类单位任务状态机、双层写安全、双进程分片 IPC 与 23 工具契约。
* [run_m2s3_tests.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/run_m2s3_tests.py)、[run_m2s4_tests.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/run_m2s4_tests.py)、[run_m2_tests.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/run_m2_tests.py)、[test_mcp_server_e2e.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/test_mcp_server_e2e.py)：同步放行 `_mock_v2_*` / `_runtime_v2_*` / `_tools_v2_*` 私有域子模块并纳入 AST 静态审计与零 Oracle 暴露硬审计。

---

## 二、 自动化验收结果

| 验收套件 | 命令 | 结果 |
| :--- | :--- | :--- |
| **M2V2-WPA + WP0 专项单测** | `Civ5AgentBridge\.venv\Scripts\python.exe -m pytest Civ5AgentBridge/tests/m2/test_m2v2_wpa_world_unit.py Civ5AgentBridge/tests/m2/test_m2v2_wp0_foundation.py -v` | ✅ `11 passed`（WPA 5/5 + WP0 6/6 全绿） |
| **M2 全量离线回归** | `python Civ5AgentBridge/tests/run_m2_tests.py` | ✅ 全绿（阶段 1：5/5 子进程通过；阶段 2：9/9 AST 与 23/23 工具契约及零 Oracle 审计通过；阶段 3：12/12 双传输与 CLI E2E 通过） |
| **M3 共享契约兼容性回归** | `python Civ5AgentBridge/tests/run_m3_tests.py` | ✅ 全绿（阶段 1：4/4 子进程通过；阶段 2：4/4 AST 与轻量导入通过；阶段 3：15/15 单元通过） |

# `M2V2-WPB` 实施与验收报告：完整城市治理、攻城占领弹窗与市民/专家微操（+7 MCP Tools）

> **工作包编号**：`M2V2-WPB`（P0）
> **完成日期**：2026-12-03
> **上位基准**：[M2_V2整改与能力补齐总纲.md](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/docs/M2/M2_V2整改与能力补齐总纲.md)
> **模块 1 对齐源码**：`CAB_Collector_City.lua`（L360-L992）、`CAB_Executor_City.lua`（L942-L1799）、`CAB_Dispatcher.lua`（L1292-L1456）

---

## 一、 交付成果总览

本工作包在严格保持模块 1（`mod/`）与模块 3（`llm_gateway/`）零改动、严守五大子模块单向依赖与横向拆分红线的前提下，完整交付模块 1 `WP-B` 全部 **7 项城市治理与攻城占领 IPC** 的双模（`LIVE` + `MOCK`）支持与标准 MCP Tools 暴露（累计 **30 个标准 MCP Tools**，永久零暴露 Oracle）：

| 层次 | 改动文件 | 核心内容 |
| :--- | :--- | :--- |
| **共享契约层** | [city_gov.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/city_gov.py) `[NEW]`<br>[__init__.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/__init__.py) `[MODIFY]` | 新增 5 个 `Literal` 枚举 + 16 个强类型 Pydantic v2 DTO；`schemas.__all__` 累计导出 116 个符号（兼容全部前序 95 符号） |
| **载荷归一化层** | [normalizer.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/normalizer.py) `[MODIFY]` | 新增 7 项 `DEV-05` 不可变递归归一化方法，完整处理 Lua `{}` $\leftrightarrow$ `[]`、`nil` 省略键及 `applied=False` / `timed_out=True` 业务态保真 |
| **同构 MOCK 沙盘** | [_mock_v2_city.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_mock_v2_city.py) `[NEW]`<br>[mock_sandbox.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/mock_sandbox.py) `[MODIFY]` | 实现 7 项城市治理同步内存状态机（3 环已揭盲地块迷雾隔离、8 类市民/专家微操、队列弹出/交换、卖建筑返金与同回合限售、攻城弹窗四选一及 `v2_extensions["city_gov"]` 快照持久化） |
| **双模运行时层** | [_runtime_v2_city.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_runtime_v2_city.py) `[NEW]`<br>[runtime.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/runtime.py) `[MODIFY]` | 严格前置参数校验、自动映射 `building` $\rightarrow$ `building_type` / `building_id`、统一经 `_guard_write_action` 实现 `--read-only` 拦截与高危项 `CITY_DESTRUCTIVE` 两步 `confirm_token` 确认 |
| **MCP 工具层** | [_tools_v2_city.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_tools_v2_city.py) `[NEW]`<br>[server.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/server.py) `[MODIFY]` | 注册 7 个清晰具名标准 MCP Tools（累计 30 Tools），零 Oracle 引用 |
| **双进程测试与契约** | [simulated_lua_worker.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/simulated_lua_worker.py) `[MODIFY]`<br>[test_m2v2_wpb_city_gov.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/test_m2v2_wpb_city_gov.py) `[NEW]`<br>[test_mcp_server_e2e.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/test_mcp_server_e2e.py) `[MODIFY]`<br>[run_m2_tests.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/run_m2_tests.py) `[MODIFY]` | 扩展模拟 Lua 工人（+3 项 AI 回合白名单 + 7 项 WP-B IPC）、新增 WPB 全维度验收测试并更新 30 工具契约审计 |

---

## 二、 与模块 1 真实源码对齐记录

1. **`manage_city_citizens`**：地块定位对齐 `resolveCityPlotIndex` 使用 `plot_index` 或 `(x, y)` 二选一；手动专家管理开关对齐使用 `enabled`；建筑参数对外保持直观的 `building: str | int`，在 runtime 层自动映射为 M1 真实键名 `building_type` / `building_id`。
2. **`manage_city_queue_and_buildings`**：队列操作对齐 `GAMEMESSAGE_POP_ORDER` / `GAMEMESSAGE_SWAP_ORDER(idx)` 统一使用单个 0-based `queue_index`（`SWAP_QUEUE_ITEM` 交换 `queue_index` 与 `queue_index + 1`）；`SELL_BUILDING` 自动映射 `building` $\rightarrow$ `building_type` / `building_id`。
3. **`get_city_production_options`**：队列字段严格对齐 `production_queue`，四类可生产项拆分为 `ProducibleBuildingDTO`（含 3 类奇观标记）、`ProducibleUnitDTO`、`ProducibleProjectDTO`、`ProducibleProcessDTO`。

---

## 三、 自动化验证结果

| 验证套件 | 命令 | 结果 |
| :--- | :--- | :--- |
| **WP0 + WPA + WPB 专项测试集** | `pytest tests/m2/test_m2v2_wpb_city_gov.py tests/m2/test_m2v2_wpa_world_unit.py tests/m2/test_m2v2_wp0_foundation.py -v` | ✅ **16 passed**（5.26s） |
| **模块 2 全量三阶段总回归** | `python Civ5AgentBridge/tests/run_m2_tests.py` | ✅ **阶段 1：5/5 子进程全绿；阶段 2：9/9 AST 与 30/30 工具契约（零 Oracle 暴露）全绿；阶段 3：12/12 E2E 全绿** |
| **模块 3 共享契约回归** | `python Civ5AgentBridge/tests/run_m3_tests.py` | ✅ **全阶段通过（exit=0）** |

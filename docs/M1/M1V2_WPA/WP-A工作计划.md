# M1-V2 `WP-A` 工作计划：全图探索传感器、通知/科技树与全量单位动作

> [!NOTE]
> 本计划已于 2026-12-02 经用户审查批准，作为 `WP-A` 编码与验收的正式基准文档。

## 一、 目标与约束
1. **100% 向后兼容 V1 基线**：既有 20 项 SQLite IPC、既有 8 种 `execute_unit_action` 动作、`CAB_Config.lua` 12 键契约及 4 套离线回归测试（`130/130`）与 `WP-0B`（`5/5`）保持零破坏兼容。
2. **严守战争迷雾 6 条红线（F-01 ~ F-06）**：黑雾格绝不导出；迷雾格不暴露动态单位/改良/遗迹/道路；资源经 `GetResourceType(activeTeam)` 按己方科技过滤；空军扫荡/空降等目标探测严禁探测普通迷雾与黑雾。
3. **严守实机环境约束**：生产 Lua 文件中严禁索引 `_G`（Civ5 UI 沙箱中 `_G == nil`）；所有外部入参执行有限整数/非空字符串校验；临时切换 UI 选区须在 `pcall` 保护下无条件恢复。

## 二、 关键设计决策（已批准）
1. **`GetEmpireEconomy(activePlayerID, includeDetails)`**：新增可选参数 `includeDetails`（默认 `false` 保持 V1 精确 11 键，确保 `M1Sub1` `T-14` 零修改通过；传 `include_details=true` 时附带 `gold_breakdown` 与 `resource_details`）。
2. **既有测试导出数量断言演进**：将 `test_collector.lua`（`T-00`）、`test_executor.lua`（`A-01`）与 `test_wp0b.lua`（`WP0B-01`）中写死导出个数（17/12）的 3 处断言调整为校验“必须包含 V1 既有全部导出函数且全部导出项均为 `function`”。
3. **全量单位动作入口**：保留 `execute_unit_action`（`StartUnitAction`）100% 不变；新增统一入口 `execute_unit_mission`（`ExecuteUnitMission`）并注册独立异步结算处理器 `"UNIT_MISSION"`，覆盖全部 28 种扩展任务。
4. **安全护栏边界**：`NUKE`（含 2 格溅射半径中立势力检查）与 `AIR_SWEEP` 复用 `allow_declare_war` 宣战护栏；`DELETE` 明确传入即校验执行。

## 三、 模块清单与接口契约
* **`CAB_Collector_Core.lua`**：新增 `safeCallMethod`、`resolveNotificationTypeName`、`collectGoldBreakdown`、`collectResourceDetails`；增强 `GetEmpireEconomy(activePlayerID, includeDetails)`。
* **`CAB_Collector_Tactical.lua`**：新增 `GetGameMetadata`、`GetExploredMapSnapshot`（分页/矩形窗口 + 迷雾分层）、`GetNotifications`、`GetTechTree`；增强 `BuildUnitContextAndCandidates`（`EnemyUnitPanel` 同源精确战损预测 + 全量扩展候选动作枚举）。
* **`CAB_Executor_Unit.lua`**：新增 `ExecuteUnitMission(activePlayerID, unitID, missionCategory, params)` 与 `"UNIT_MISSION"` 异步结算处理器（支持 `FOUND_CITY` 新生城市定位、`UPGRADE` 新单位与扣费回读、`BUILD_IMPROVEMENT`/`PILLAGE` 地块态回读、伟人技能消耗与目标格位移/军事任务增量观测）。
* **`CAB_Dispatcher.lua`**：`AI_TURN_READONLY_WHITELIST` 新增 4 项（`get_game_metadata`、`get_explored_map`、`get_notifications`、`get_tech_tree`）；`RPC_HANDLERS` 新增 5 项路由并增强 `get_empire_economy`。

## 四、 验收标准
* 离线回归全绿：`run_m1sub1_tests.py` ~ `run_m1sub4_tests.py` + `run_m1v2_wp0b_tests.py` + `run_m1v2_wpa_tests.py` 全部退出码 `0`，红线违规 `0` 次，未实现桩方法 `0` 次；
* 原生 BNW v1.0.3.279 + IGE 实机烟测全部通过，`Logs/Lua.log` 零语法/运行时错误。

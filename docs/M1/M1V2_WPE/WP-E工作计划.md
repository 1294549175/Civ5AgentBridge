# M1-V2 `WP-E` 工作计划：BNW 特色系统（商路、间谍、世界议会、文化巨作、统计与胜利）

> [!NOTE]
> 本计划已于 2026-12-02 经用户审查批准，作为 `WP-E` 编码与验收的正式基准文档。

## 一、 目标与约束
1. **100% 向后兼容 V1、WP-A、WP-B、WP-C 与 WP-D**：既有 47 项 SQLite IPC、双入口点架构、`Civ5AgentBridge.modinfo` 26 文件装配清单与 9 套离线回归测试（`170/170`）保持零破坏兼容。
2. **补齐 BNW 五大特色系统**：在既有预留的 `CAB_Collector_World.lua` 与 `CAB_Executor_World.lua` 中完成商路、间谍、世界议会、文化巨作、F9 人口统计与五大胜利进度的完整查询与写执行，彻底闭环 `ENDTURN_BLOCKING_STEAL_TECH`、`ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS`、`ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES` 及兼容 `ENDTURN_BLOCKING_DIPLO_VOTE` 硬阻塞。
3. **严守实机与战争迷雾铁律**：生产 Lua 零全局环境表索引；采集层 100% 纯只读零状态；F9 极值与分数榜、文化影响矩阵与巨作交换池对未遇文明强制脱敏；商路百倍整数数值按官方源码统一 `/ 100` 换算。

## 二、 模块清单与接口契约
* **`CAB_Collector_World.lua`**：新增 `GetTradeRoutesOverview`、`GetEspionageOverview`、`GetWorldCongressOverview`、`GetCultureAndTourismOverview`、`GetVictoryAndDemographics` 5 项公开只读接口。
* **`CAB_Executor_World.lua`**：新增 `ManageTradeUnit`、`ManageEspionage`、`ExecuteWorldCongressAction`、`ManageGreatWorks` 4 项公开写执行接口，并向核心注册 `TRADE_UNIT` / `ESPIONAGE_ACTION` / `WORLD_CONGRESS_ACTION` / `GREAT_WORK_ACTION` 4 类短延迟（`0.10s`）异步结算处理器。
* **`CAB_Dispatcher.lua`**：`AI_TURN_READONLY_WHITELIST` 扩充至 27 项，`REQUIRED_COLLECTOR_FUNCS` 扩充至 27 项，`REQUIRED_EXECUTOR_FUNCS` 扩充至 31 项，新增 9 项 RPC 路由（总计 47 → 56 项）。

## 三、 验收标准
* 全部 10 套离线回归测试（9 套既有 + `run_m1v2_wpe_tests.py`）退出码 `0`，红线违规 `0` 次，未实现桩方法 `0` 次；
* 经 `deploy_mod.ps1 -ForceCopy -ClearCache` 部署并在原生 BNW v1.0.3.279 + IGE 下实机烟测全部通过，`Logs/Lua.log` 零语法与运行时错误。

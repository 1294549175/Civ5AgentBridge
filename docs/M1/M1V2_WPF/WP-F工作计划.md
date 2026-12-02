# M1-V2 `WP-F` 工作计划：超人类后台评判与训练特权通道（Oracle Eval Channel）

> [!NOTE]
> 本计划已于 2026-12-02 经用户审查批准，作为 `WP-F` 编码与验收的正式基准文档。

## 一、 目标与约束
1. **默认关闭、物理隔离（Fail-Closed）**：在 `CAB_Config.lua` 新增总闸门 `ENABLE_ORACLE_EVAL_CHANNEL = false`。凡该键未显式为 `true`，任何 Oracle 请求第一时间拒绝并返回 `ok = false, error = "Oracle eval channel is disabled"`，且零触发无迷雾引擎 API 调用。
2. **常规通道零污染**：即使在评判/训练采集环境中将 `ENABLE_ORACLE_EVAL_CHANNEL` 显式设为 `true`，既有全部常规采集接口依然 100% 严守战争迷雾 6 红线，未遇文明继续脱敏。
3. **100% 向后兼容与零 `.modinfo` 变更**：保持既有 56 项 SQLite IPC、双入口点架构、`Civ5AgentBridge.modinfo` 26 文件装配清单与全部 10 套离线回归测试（`178/178`）零破坏兼容；生产 Lua 严禁索引 `_G`，采集层 100% 纯只读零状态缓存。

## 二、 模块清单与接口契约
* **`CAB_Config.lua`**：新增 `ENABLE_ORACLE_EVAL_CHANNEL = false`（第 13 个静态字面量只读键），同步更新 `tests/m1sub1/test_collector.lua` 中 `T-01` 契约断言（12 键 → 13 键）。
* **`CAB_Collector_World.lua`（独立隔离区块）**：新增 `CAB_Collector.GetOracleEvalSnapshot(activePlayerID, options)`，受总闸门严格门控，支持按需裁剪全图宏观摘要（`include_map_summary`）、全存活主要文明无迷雾真值与外交倾向（`include_diplomacy_matrix`）、可选城市/单位/城邦明细（`include_cities` / `include_units` / `include_minor_civs` / `max_units_per_player`）、游戏终态胜负特征（`game_state`）与外部 Reward/评判聚合特征（`eval_features`）。
* **`CAB_Dispatcher.lua`**：`AI_TURN_READONLY_WHITELIST` 扩充至 28 项、`REQUIRED_COLLECTOR_FUNCS` 扩充至 28 项，新增第 57 项 RPC 路由 `get_oracle_eval_snapshot`（含调度层前置总闸门检查与可选入参类型校验）。

## 三、 验收标准
* 全部 11 套离线回归测试（10 套既有 + `run_m1v2_wpf_tests.py`）退出码 `0`，红线违规 `0` 次，未实现桩方法 `0` 次；
* 经 `deploy_mod.ps1 -ForceCopy -ClearCache` 部署并在原生 BNW v1.0.3.279 + IGE 下完成默认关闭态（及可选开启态）实机烟测，`Logs/Lua.log` 零语法与运行时错误，最终封板保持默认 `ENABLE_ORACLE_EVAL_CHANNEL = false`。

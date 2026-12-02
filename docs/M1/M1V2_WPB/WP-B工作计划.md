# M1-V2 `WP-B` 工作计划：完整城市治理、攻城占领弹窗处置与市民/专家微操

> [!NOTE]
> 本计划已于 2026-12-02 经用户审查批准，作为 `WP-B` 编码与验收的正式基准文档。

## 一、 目标与约束
1. **100% 向后兼容 V1 与 WP-A**：既有 25 项 SQLite IPC、`CAB_Config.lua` 12 键契约、`Civ5AgentBridge.modinfo` 22 文件清单及 6 套离线回归测试（`144/144`）保持零破坏兼容。
2. **严守战争迷雾红线（F-01 ~ F-06）**：`GetCityCitizens` 仅导出已揭盲且归属本玩家的地块，资源严格经 `pPlot:GetResourceType(activeTeam)` 按己方科技过滤。
3. **严守实机环境与分层约束**：生产 Lua 零 `_G` 索引；`CAB_Collector` 保持 100% 纯只读零状态（攻城弹窗瞬态由 `CAB_Dispatcher` 私有托管）；`Civ5AgentBridgeUI` 保持纯事件转发壳层；临时城市选区切换须在 `pcall` 保护下无条件 `UI.ClearSelectedCities()`。

## 二、 关键设计决策（已批准）
1. **攻城占领弹窗瞬态归属**：`Civ5AgentBridgeUI.lua` 转发 `Events.SerialEventGameMessagePopup` 与 `Events.SerialEventGameMessagePopupProcessed` 至 `CAB_Dispatcher.OnGameMessagePopup` / `OnGameMessagePopupProcessed`；`CAB_Dispatcher` 私有变量 `s_PendingCityCapture` 托管弹窗负载并在关窗/切回合/初始化时自动清理。
2. **`test_dispatcher.lua`（`A-01`）断言演进**：将 `A-01` 从写死导出函数个数 `== 7` 演进为校验“必须包含 V1 基线全部 7 个公开函数且所有导出项均为 `function`”。
3. **白名单与结算注册**：新增 3 项零选区副作用查询纳入 `AI_TURN_READONLY_WHITELIST`（14 → 17 项）；新增 4 项写接口全部通过 `CAB_Executor_Core.RegisterSettlementHandler` 注册短延迟（`0.10s`）异步结算处理器（`CITY_CAPTURE` / `CITY_STATUS` / `CITY_CITIZENS` / `CITY_QUEUE_BUILDING`）。

## 三、 模块清单与接口契约
* **`CAB_Collector_City.lua`**：新增 `GetCityProductionOptions(activePlayerID, cityID, includeUnavailable)`、`GetCityCitizens(activePlayerID, cityID)`、`GetPendingCityCapture(activePlayerID, capturePopupMeta)`。
* **`CAB_Executor_Core.lua`**：将 `safeCallBool(obj, methodName, ...)` 升级支持透传变长参数（100% 向下兼容）。
* **`CAB_Executor_City.lua`**：新增 `ResolveCityCapture`、`ManageCityStatus`、`ManageCityCitizens`、`ManageCityQueueAndBuildings` 及 `CITY_CAPTURE` / `CITY_STATUS` / `CITY_CITIZENS` / `CITY_QUEUE_BUILDING` 四类异步结算处理器。
* **`CAB_Dispatcher.lua`**：新增 `OnGameMessagePopup` / `OnGameMessagePopupProcessed`、`s_PendingCityCapture` 与 7 项新 RPC 路由（总计 32 项）。
* **`Civ5AgentBridgeUI.lua`**：在 `CAB_RegisterHostHooks` 增加 `SerialEventGameMessagePopup` / `SerialEventGameMessagePopupProcessed` 薄转发注册。

## 四、 验收标准
* 全部 7 套离线回归测试（`152/152`）退出码 `0`，红线违规 `0` 次，未实现桩方法 `0` 次；
* 经 `deploy_mod.ps1 -ForceCopy -ClearCache` 部署并在原生 BNW v1.0.3.279 + IGE 下实机烟测全部通过，`Logs/Lua.log` 零语法与运行时错误。

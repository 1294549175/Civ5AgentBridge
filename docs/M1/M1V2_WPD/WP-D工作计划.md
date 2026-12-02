# M1-V2 `WP-D` 工作计划：主外交、双边交易、AI 外交弹窗接管与城邦外交

> [!NOTE]
> 本计划已于 2026-12-02 经用户审查批准，作为 `WP-D` 编码与验收的正式基准文档。

## 一、 目标与约束
1. **100% 向后兼容 V1、WP-A、WP-B 与 WP-C**：既有 40 项 SQLite IPC、`CAB_Config.lua` 12 键契约、`CAB_ExternalIO` 8 公开接口与 8 套离线回归测试（`160/160`）保持零破坏兼容。
2. **双入口点全外交保活**：新增 `DiplomacyUIAddin` 轻量伴生壳层（`Lua/Civ5AgentBridgeDiploLoader.{lua,xml}` 与 `Lua/Civ5AgentBridgeDiploUI.{lua,xml}`，`.modinfo` 22 → 26 文件），在 `Events.AILeaderMessage` 时按 `iDiploUIState` 动态 `ContextPtr:ChangeParent` 至栈顶（`/LeaderHeadRoot/DiploTrade` | `/LeaderHeadRoot/DiscussionDialog` | `/LeaderHeadRoot`）保活，离开时归位休眠。
3. **跨上下文防重放水位线同步**：在 `CAB_ExternalIO.lua` 的 `Initialize` 与 `PollIncomingRequest` 中增补 SQLite 共享水位线 `rpc_last_processed_session_id` / `rpc_last_processed_req_id`，彻底避免 `InGameUIAddin` 与 `DiplomacyUIAddin` 双 VM 切换时重复消费同一 `req_id`。
4. **严守实机与迷雾铁律**：生产 Lua 零 `_G` 索引；`CAB_Collector_Diplo` 保持 100% 纯只读零状态；未遇文明与未遇城邦严格不导出；城邦盟友若为未遇主要文明强制脱敏；领袖界面态下 `GetDiplomacyOverview` 不改写 `ScratchDeal`。

## 二、 模块清单与接口契约
* **`CAB_ExternalIO.lua`**：增补跨上下文共享水位线同步，对外 8 公开接口签名不变。
* **`CAB_Collector_Diplo.lua`**：新增 `GetDiplomacyOverview(activePlayerID, options)`、`GetPendingDiploPrompt(activePlayerID, promptMeta, inLeaderView)`、`GetCityStatesOverview(activePlayerID)`。
* **`CAB_Executor_Diplo.lua`**：新增 `ProposeOrExecuteDeal`、`ExecuteDiplomacyAction`、`RespondToDiploPrompt`、`ExecuteCityStateAction`，注册 `DIPLO_DEAL` / `DIPLO_ACTION` / `DIPLO_RESPONSE` / `CITY_STATE_ACTION` 4 类短延迟（`0.10s`）异步结算处理器。
* **`CAB_Dispatcher.lua`**：新增 `s_ContextRole` / `s_InLeaderView` / `s_PendingDiploPrompt`，扩展 `Initialize(cb, options)`、`GetRuntimeState()`，新增 `OnAILeaderMessage` / `OnLeavingLeaderViewMode`，白名单增至 22 项，AI 外交待应答态特批放行 `respond_to_diplo_prompt`，新增 7 项 RPC 路由（总计 40 → 47 项）。
* **UI 壳层与 `.modinfo`**：`Civ5AgentBridgeUI.lua` 增补外交事件薄转发；新增 `Civ5AgentBridgeDiploLoader.{lua,xml}` 与 `Civ5AgentBridgeDiploUI.{lua,xml}`；更新 `Civ5AgentBridge.modinfo` 为 26 文件 + 双入口点。

## 三、 验收标准
* 全部 9 套离线回归测试（8 套既有 + `run_m1v2_wpd_tests.py`）退出码 `0`，红线违规 `0` 次，未实现桩方法 `0` 次；
* 经 `deploy_mod.ps1 -ForceCopy -ClearCache` 部署并在原生 BNW v1.0.3.279 + IGE 下实机烟测全部通过，`Logs/Lua.log` 零语法与运行时错误。

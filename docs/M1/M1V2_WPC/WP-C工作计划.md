# M1-V2 `WP-C` 工作计划：宗教全系统、意识形态与非议会类硬阻塞闭环

> [!NOTE]
> 本计划已于 2026-12-02 经用户审查批准，作为 `WP-C` 编码与验收的正式基准文档。

## 一、 目标与约束
1. **100% 向后兼容 V1、WP-A 与 WP-B**：既有 32 项 SQLite IPC、`CAB_Config.lua` 12 键契约、`Civ5AgentBridge.modinfo` 22 文件清单及 7 套离线回归测试（`152/152`）保持零破坏兼容。
2. **闭环 9 类非议会回合硬阻塞**：创立万神殿、创立宗教、强化宗教、添加宗教改革信条、首次选择意识形态、自由伟人、信仰伟人、玛雅长计历伟人、考古挖掘抉择，并补齐自动信仰购买偏好设置与高不满度革命切换意识形态。
3. **严守实机与迷雾铁律**：生产 Lua 零 `_G` 索引；`CAB_Collector` 保持 100% 纯只读零状态（弹窗瞬态由 `CAB_Dispatcher` 私有托管）；未遇文明隐藏宗教创始人/圣城与意识形态采纳者身份；他国城市信徒与宗教压力仅在 `pPlot:IsVisible(activeTeam) == true` 时导出。

## 二、 关键设计决策（已批准）
1. **弹窗瞬态元数据归属**：`CAB_Dispatcher` 新增私有 `s_PendingArchaeology`（捕获 `BUTTONPOPUP_CHOOSE_ARCHAEOLOGY.Data2`）与 `s_PendingReligionPopup`（捕获 `BUTTONPOPUP_FOUND_RELIGION` 的 `Data1/Data2/Option1`），在 `Initialize` / 回合切换 / `OnGameMessagePopupProcessed` 自动清理；执行层同时具备引擎实时兜底定位（`GetNextDigCompletePlot` 扫考古学家、大预言家/首都坐标兜底）。
2. **原生弹窗自动关窗保护**：发包后检查对应原生弹窗控件可见性，若处于打开状态则安全执行 `UIManager:DequeuePopup`，防止模态信号量残留阻塞 `end_turn`。
3. **原生 BNW 避坑固化**：枚举可选宗教遍历 `GameInfo.Religions()`（排除 `RELIGION_PANTHEON`）并过滤已创立宗教集合；添加宗教改革信条严格复用 `Network.SendFoundPantheon(playerID, beliefID)`。
4. **白名单与结算注册**：新增 2 项零选区副作用查询纳入 `AI_TURN_READONLY_WHITELIST`（17 → 19 项）；新增 6 项写执行接口通过 `CAB_Executor_Core.RegisterSettlementHandler` 注册 6 类短延迟（`0.10s`）异步结算处理器（`FOUND_PANTHEON` / `RELIGION_ACTION` / `FAITH_PURCHASE_PREF` / `CHOOSE_IDEOLOGY` / `CHOOSE_GREAT_PERSON` / `CHOOSE_ARCHAEOLOGY`）。

## 三、 模块清单与接口契约
* **`CAB_Collector_Domestic.lua`**：新增 `GetReligionOverview(activePlayerID)`、`GetIdeologyAndSpecialChoices(activePlayerID, popupMeta)`。
* **`CAB_Executor_Domestic.lua`**：新增 `FoundPantheon`、`FoundOrEnhanceReligion`、`SetFaithPurchasePreference`、`ChooseIdeology`、`ChooseFreeGreatPerson`、`ChooseArchaeologyAction` 及 6 类异步结算处理器。
* **`CAB_Dispatcher.lua`**：新增 `s_PendingArchaeology` / `s_PendingReligionPopup`、扩展 `OnGameMessagePopup` / `OnGameMessagePopupProcessed`，并新增 8 项新 RPC 路由（总计 32 → 40 项）。

## 四、 验收标准
* 全部 8 套离线回归测试（7 套既有 + `run_m1v2_wpc_tests.py`）退出码 `0`，红线违规 `0` 次，未实现桩方法 `0` 次；
* 经 `deploy_mod.ps1 -ForceCopy -ClearCache` 部署并在原生 BNW v1.0.3.279 + IGE 下实机烟测全部通过，`Logs/Lua.log` 零语法与运行时错误。

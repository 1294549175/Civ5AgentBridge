# 原生《文明5：BNW v1.0.3.279》官方 Lua API 核实手册（WP-0 阶段 A 成果）

> [!IMPORTANT]
> 本手册由 `WP-0` 阶段 A 对本机原生《文明5：美丽新世界（BNW v1.0.3.279）》官方源码目录（`E:\SteamLibrary\steamapps\common\Sid Meier's Civilization V\Assets\DLC\Expansion2\UI\` 及 `Assets\UI\`）逐行核实产出。
> 后续全部 M1-V2 工作包（`WP-A` ~ `WP-F`）必须严格以本手册核实的**精确函数名、参数顺序、事件流与信号量配对**为唯一权威依据，严禁凭记忆猜写引擎 API。

---

## 一、 AI 外交弹窗、领袖视图架构与主动双边交易（`EXP-V2-01` & `EXP-V2-03`）

### 1.1 重大架构发现：原生 `DiplomacyUIAddin` 入口点
* **出处**：`Expansion2/UI/InGame/LeaderHead/LeaderHeadRoot.lua:311-321`
* **核心机制**：`LeaderHeadRoot.lua` 底部原生遍历 `Modding.GetActivatedModEntryPoints("DiplomacyUIAddin")` 并经 `ContextPtr:LoadNewContext(path)` 挂载到领袖外交主上下文。
* **工程意义**：当单人模式 AI 回合切入全屏领袖界面时，如果常规 `InGameUIAddin` 的帧回调被隐藏或降频，可通过新增极轻量 `DiplomacyUIAddin` 空壳装配器直接挂入 `LeaderHeadRoot` 上下文，保障领袖界面打开期间 `ContextPtr:SetUpdate` 与 SQLite 轮询 100% 持续存活（待 `EXP-V2-01` 实机确认 `InGameUIAddin` 与 `DiplomacyUIAddin` 双侧行为）。

### 1.2 领袖外交生命周期与事件流
* **核心事件**：
  * `Events.AILeaderMessage(iPlayer, iDiploUIState, szLeaderMessage, iAnimationAction, iData1)`（出处：`LeaderHeadRoot.lua:28,108`、`DiscussionDialog.lua:37,544`、`DiploTrade.lua:5`）
  * `Events.LeavingLeaderViewMode()`（出处：`LeaderHeadRoot.lua:125,132`、`DiscussionDialog.lua:1357`、`DiploTrade.lua:22`）
* **主动打开某 AI 领袖会话**（出处：`DiploList.lua:156-160`）：
  1. `UI.SetRepeatActionPlayer(ePlayer)`
  2. `UI.ChangeStartDiploRepeatCount(1)`
  3. `Players[ePlayer]:DoBeginDiploWithHuman()`
* **干净退出领袖界面**（出处：`LeaderHeadRoot.lua:114-119`、`DiscussionDialog.lua:550-558`、`TradeLogic.lua:390-432`）：
  * 若处于交易态需先 `Players[g_iThem]:DoTradeScreenClosed(g_bAIMakingOffer)` + `UI.SetOfferTradeRepeatCount(0)`；
  * 通用退出：`UI.SetLeaderHeadRootUp(false)` + `UI.RequestLeaveLeader()`（会触发各面板 `OnLeavingLeader` 执行 `UIManager:DequeuePopup`）。

### 1.3 讨论类 AI 弹窗应答与主动外交表态（`Game.DoFromUIDiploEvent`）
* **出处**：`LeaderHeadRoot.lua:236,273`、`DiscussionDialog.lua:664-1380`
* **签名**：`Game.DoFromUIDiploEvent(eEvent, iAIPlayer, iData1, iData2)`
* **核心主动外交指令**：
  * 发起讨论：`FROM_UI_DIPLO_EVENT_HUMAN_WANTS_DISCUSSION, iAIPlayer, 0, 0`
  * 议和谈判入口：`FROM_UI_DIPLO_EVENT_HUMAN_NEGOTIATE_PEACE, iAIPlayer, 0, 0`
  * 宣友（DoF）：`FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_WORK_WITH_US, iAIPlayer, 0, 0`（前置：`not pAI:IsDoF(iUs) and not pAI:IsDoFMessageTooSoon(iUs)`）
  * 谴责：`FROM_UI_DIPLO_EVENT_DENOUNCE, iAIPlayer, 0, 0`（前置：`not pUs:IsDenouncedPlayer(iAIPlayer)`）
  * 邀请共同对第三方宣战：`FROM_UI_DIPLO_EVENT_COOP_WAR_OFFER, iAIPlayer, iThirdPartyPlayer, -1`
  * 分享间谍密谋：`FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_SHARE_INTRIGUE, iAIPlayer, iIntriguePlotter, iIntrigueType`（由 `pUs:GetRecentIntrigueInfo(iAIPlayer)` 获取）
  * 要求勿靠近建城/勿传教/勿偷科技/勿挖文物：`FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_DONT_SETTLE` / `STOP_SPREADING_RELIGION` / `STOP_SPYING` / `STOP_DIGGING`
  * 主动宣战：`Teams[usTeam]:DeclareWar(aiTeam)`（无弹窗直宣，模块 1 V1 已验证）或会话内 `FROM_UI_DIPLO_EVENT_HUMAN_DECLARES_WAR, iAIPlayer, 1, 0`
* **核心被动 AI 弹窗应答（`iButtonID = 1/2/3/4`）**：
  * 边境屯兵质问（`DIPLO_UI_STATE_DISCUSS_AGGRESSIVE_MILITARY_WARNING`）：`FROM_UI_DIPLO_EVENT_AGGRESSIVE_MILITARY_WARNING_RESPONSE, iAI, 1(无害)/2(开战), 0`
  * AI 攻击/勒索我保护城邦：`FROM_UI_DIPLO_EVENT_I_ATTACKED_YOUR_MINOR_CIV_RESPONSE` / `I_BULLIED_YOUR_MINOR_CIV_RESPONSE, iAI, 1(原谅)/2(算账), iMinor`
  * AI 警告我扩张/买地/攻城邦/勒索城邦：`EXPANSION_WARNING_RESPONSE` / `PLOT_BUYING_WARNING_RESPONSE` / `ATTACKED_MINOR_RESPONSE` / `BULLIED_MINOR_RESPONSE`
  * AI 邀宣友/邀谴责/邀共战/邀立即开战：`WORK_WITH_US_RESPONSE` / `AI_REQUEST_DENOUNCE_RESPONSE` / `COOP_WAR_RESPONSE(1拒/2怒拒/3十回合后/4立即)` / `COOP_WAR_NOW_RESPONSE`
  * 间谍被抓/传教抗议/考古抗议：`CAUGHT_YOUR_SPY_RESPONSE` / `KILLED_MY_SPY_RESPONSE` / `STOP_CONVERSIONS` / `STOP_DIGGING`
  * 纯宣言/AI 宣战（`DIPLO_UI_STATE_AI_DECLARED_WAR` / `BLANK_DISCUSSION_MEAN_*`）：直接 `UI.RequestLeaveLeader()` 退出。

### 1.4 双边交易（`UI.GetScratchDeal()`）与 AI 询价/成交
* **出处**：`Expansion2/UI/InGame/WorldView/TradeLogic.lua:23, 144-145, 365-386, 827-915, 1053-1607, 1873-2630`、`LeaderHeadRoot.lua:243-262`
* **进入交易与索贡上下文**：
  * 交易：`Players[iAI]:DoTradeScreenOpened()` → `UI.OnHumanOpenedTradeScreen(iAI)`
  * 索贡：`UI.OnHumanDemand(iAI)` → 填入想要项后调用 `UI.DoDemand()`
* **获取与读写临时交易单**：`local deal = UI.GetScratchDeal()`
  * 复位与绑定双方：`deal:ClearItems()`、`deal:SetFromPlayer(iUs)`、`deal:SetToPlayer(iThem)`
  * 遍历当前交易项：`deal:ResetIterator()` 循环 `itemType, duration, finalTurn, data1, data2, data3, flag1, fromPlayer = deal:GetNextItem()`
  * 合法性预检：`deal:IsPossibleToTradeItem(iFrom, iTo, TradeableItems.TRADE_ITEM_*, ...)`；查询可交易现金 `deal:GetGoldAvailable(iPlayer, -1)`；查询可交易资源数 `deal:GetNumResource(iPlayer, resID)`
  * 添加条目常用方法：`deal:AddPeaceTreaty(iPlayer, GameDefines.PEACE_TREATY_LENGTH)`、`deal:AddGoldTrade(iPlayer, amount)`、`deal:AddGoldPerTurnTrade(iPlayer, amount, duration)`、`deal:AddResourceTrade(iPlayer, resID, amount, duration)`、`deal:AddAllowEmbassy(iPlayer)`、`deal:AddOpenBorders(iPlayer, duration)`、`deal:AddDefensivePact(iPlayer, duration)`、`deal:AddResearchAgreement(iPlayer, duration)`、`deal:AddCityTrade(iPlayer, cityX, cityY)`、`deal:AddThirdPartyWar(iPlayer, iThirdTeam)`、`deal:AddThirdPartyPeace(iPlayer, iThirdTeam)`、`deal:AddVoteCommitment(...)`
* **询价、提交与拒绝 AI 索贡/请求**：
  * 提交交易/接受 AI 报价：`UI.DoProposeDeal()`（触发 `Events.AILeaderMessage` 返回 `DIPLO_UI_STATE_TRADE_AI_ACCEPTS_OFFER` 或 `REJECTS_OFFER`）
  * 询问 AI 平衡条件：`UI.DoEqualizeDealWithHuman()` / `UI.DoWhatDoesAIWant()` / `UI.DoWhatWillAIGive()`（均经 `Events.AILeaderMessage` 回填 `deal` 并回调）
  * 拒绝 AI 索贡/无偿请求：
    * `DIPLO_UI_STATE_TRADE_AI_MAKES_DEMAND` → `Game.DoFromUIDiploEvent(FROM_UI_DIPLO_EVENT_DEMAND_HUMAN_REFUSAL, iThem, 0, 0)`
    * `DIPLO_UI_STATE_TRADE_AI_MAKES_REQUEST` → `Game.DoFromUIDiploEvent(FROM_UI_DIPLO_EVENT_REQUEST_HUMAN_REFUSAL, iThem, pUs:GetDealMyValue(deal), 0)`

---

## 二、 攻城占领弹窗与完整城市治理（`EXP-V2-02` & `WP-B`）

### 2.1 攻城占领弹窗（`BUTTONPOPUP_CITY_CAPTURED`）
* **出处**：`Expansion2/UI/InGame/PopupsGeneric/PuppetCityPopup.lua:4-109`、`Assets/UI/InGame/Popups/GenericPopup.lua:19-26, 97-114`
* **事件捕获**：监听 `Events.SerialEventGameMessagePopup(popupInfo)`，过滤 `popupInfo.Type == ButtonPopupTypes.BUTTONPOPUP_CITY_CAPTURED`：
  * `cityID = popupInfo.Data1`
  * `iCaptureGold = popupInfo.Data2`、`iCaptureCulture = popupInfo.Data3`、`iCaptureGreatWorks = popupInfo.Data4`
  * `iLiberatedPlayer = popupInfo.Data5`（`~= -1` 时允许解放）
  * `bMinorCivBuyout = popupInfo.Option1`、`bConquest = popupInfo.Option2`
* **4 种处置精确 API**：
  1. **解放（Liberate）**：`Network.SendLiberateMinor(iLiberatedPlayer, cityID)`（前提 `iLiberatedPlayer ~= -1`，城邦与主要文明均用此接口）
  2. **吞并（Annex）**：`Network.SendDoTask(cityID, TaskTypes.TASK_ANNEX_PUPPET, -1, -1, false, false, false, false)` + `pCity:ChooseProduction()`（前提 `not pPlayer:MayNotAnnex()`）
  3. **傀儡（Puppet）**：`Network.SendDoTask(cityID, TaskTypes.TASK_CREATE_PUPPET, -1, -1, false, false, false, false)`
  4. **焚城（Raze）**：`Network.SendDoTask(cityID, TaskTypes.TASK_RAZE, -1, -1, false, false, false, false)`（前提 `pPlayer:CanRaze(pCity)`）
* **不快乐度预测查询**：`pPlayer:GetUnhappinessForecast(pCity, nil)`（吞并预测）与 `pPlayer:GetUnhappinessForecast(nil, pCity)`（傀儡预测）。
* **弹窗释放注意（`EXP-V2-02` 重点实测）**：`GenericPopup.lua:20-26` 关闭弹窗时执行 `UIManager:DequeuePopup(ContextPtr)` 与 `Events.SerialEventGameMessagePopupProcessed.CallImmediate(ButtonPopupTypes.BUTTONPOPUP_CITY_CAPTURED, 0)`。实机需确认外部未点按钮直接 `SendDoTask` 时，原生 `GenericPopup` 是否残留遮挡或需补发 `SerialEventGameMessagePopupProcessed` / 关闭层处理。

### 2.2 市民分配、专家管理、队列删改、卖建筑与停止焚城
* **出处**：`Expansion2/UI/InGame/CityView/CityView.lua:241, 680, 1968-2003, 2217-2375, 2494-2695`、`ProductionPopup.lua:133-145`
* **市民与工作格**：
  * 切换锁/解工作地块：`Network.SendDoTask(cityID, TaskTypes.TASK_CHANGE_WORKING_PLOT, iPlotIndex, -1, false, false, false, false)`（`iPlotIndex` 为 `0..GetNumCityPlots()-1`；**传 `iPlotIndex = 0` 即重置全城手动锁格市民**，`CityView.lua:2619`）
  * 同步刷新市民：`Network.SendUpdateCityCitizens(cityID)`
  * 切换城市聚焦：`Network.SendSetCityAIFocus(cityID, focusType)`（`CityAIFocusTypes.*`）
  * 切换避免人口增长：`Network.SendSetCityAvoidGrowth(cityID, bAvoid)`
  * 移除空闲市民（Slacker）：`Network.SendDoTask(cityID, TaskTypes.TASK_REMOVE_SLACKER, 0, -1, false, false, false, false)`
* **专家增减（需先选中城市 `UI.SelectCity(pCity)`，完毕 `UI.ClearSelectedCities()`）**：
  * 先关闭自动指派专家（若尚未关闭 `not pCity:IsNoAutoAssignSpecialists()`）：
    `Game.SelectedCitiesGameNetMessage(GameMessageTypes.GAMEMESSAGE_DO_TASK, TaskTypes.TASK_NO_AUTO_ASSIGN_SPECIALISTS, -1, -1, true)`
  * 增加专家（校验 `pCity:IsCanAddSpecialistToBuilding(buildingID)`）：
    `Game.SelectedCitiesGameNetMessage(GameMessageTypes.GAMEMESSAGE_DO_TASK, TaskTypes.TASK_ADD_SPECIALIST, iSpecialistID, buildingID)`
  * 减少专家：`Game.SelectedCitiesGameNetMessage(GameMessageTypes.GAMEMESSAGE_DO_TASK, TaskTypes.TASK_REMOVE_SPECIALIST, iSpecialistID, buildingID)`
* **生产队列查询与删改 / 买项目 / 卖建筑 / 停止焚城**：
  * 队列明细查询：`queuedOrderType, queuedData1, queuedData2, queuedSave, queuedRush = pCity:GetOrderFromQueue(idx)`（`0 .. GetOrderQueueLength()-1`）
  * 弹出队列项：`Game.SelectedCitiesGameNetMessage(GameMessageTypes.GAMEMESSAGE_POP_ORDER, queueIdx)`（`CityView.lua:2217`）
  * 交换队列相邻项：`Game.SelectedCitiesGameNetMessage(GameMessageTypes.GAMEMESSAGE_SWAP_ORDER, queueIdx)`（`CityView.lua:2236`）
  * 购买项目：`Game.CityPurchaseProject(pCity, projectID, eYield)`（`ProductionPopup.lua:145`）
  * 出售建筑：`Network.SendSellBuilding(cityID, buildingID)`（`CityView.lua:2695`）
  * 停止焚城：`Network.SendDoTask(cityID, TaskTypes.TASK_UNRAZE, -1, -1, false, false, false, false)`（`CityView.lua:2494`）

---

## 三、 13 类剩余回合硬阻塞与 BNW 特色系统原生 API（`EXP-V2-04` & `WP-C/D/E`）

| 阻塞类型 / 系统功能 | 官方源码出处 | 精确调用 API 与参数顺序 | 关键注意点 |
| :--- | :--- | :--- | :--- |
| **创立万神殿** (`ENDTURN_BLOCKING_FOUND_PANTHEON`) | `ChoosePantheonPopup.lua:163` | `Network.SendFoundPantheon(playerID, beliefID)` | 候选项来自 `Game.GetAvailablePantheonBeliefs()` |
| **添加宗教改革信条** (`ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF`) | `ChoosePantheonPopup.lua:103,163` | **`Network.SendFoundPantheon(playerID, beliefID)`**（与万神殿复用同一发包函数！） | 候选项来自 `Game.GetAvailableReformationBeliefs()` |
| **创立宗教** (`ENDTURN_BLOCKING_FOUND_RELIGION`) | `ChooseReligionPopup.lua:620` | `Network.SendFoundReligion(playerID, religionID, customName, belief1, belief2, belief3, belief4, cityX, cityY)` | `belief1..4` 按序传创始人/追随者/拜占庭额外信条，未用槽传 `-1`；`customName` 可为 `""` |
| **强化宗教** (`ENDTURN_BLOCKING_ENHANCE_RELIGION`) | `ChooseReligionPopup.lua:622` | `Network.SendEnhanceReligion(playerID, religionID, customName, belief4, belief5, cityX, cityY)` | `belief4`=第2追随者信条，`belief5`=强化信条 |
| **设置信仰自动购买** | `ReligionOverview.lua:425` | `Network.SendFaithPurchase(playerID, faithPurchaseType, itemID)` | 如 `FaithPurchaseTypes.FAITH_PURCHASE_UNIT / BUILDING / SAVE_PROPHET` |
| **首次选择意识形态** (`ENDTURN_BLOCKING_CHOOSE_IDEOLOGY`) | `ChooseIdeologyPopup.lua:263` | `Network.SendIdeologyChoice(playerID, policyBranchID)` | `policyBranchID` 为自由/秩序/独裁的 `PolicyBranchTypes` ID |
| **革命切换意识形态** | `SocialPolicyPopup.lua:1264` | `Network.SendChangeIdeology()` | 无参，触发向当前最具压力的优选意识形态革命 |
| **自由伟人** (`ENDTURN_BLOCKING_FREE_ITEMS`) | `ChooseFreeItem.lua:100` | `Network.SendGreatPersonChoice(playerID, unitTypeID)` | `unitTypeID` 为 `GameInfo.Units[...].ID` |
| **信仰选伟人** (`ENDTURN_BLOCKING_FAITH_GREAT_PERSON`) | `ChooseFaithGreatPerson.lua:128` | `Network.SendFaithGreatPersonChoice(playerID, unitTypeID)` | 工业时代后信仰购伟人触发 |
| **玛雅长计历选伟人** (`ENDTURN_BLOCKING_MAYA_LONG_COUNT`) | `ChooseMayaBonus.lua:105` | `Network.SendMayaBonusChoice(playerID, unitTypeID)` | 仅玛雅文明长计历周期触发 |
| **考古挖掘选择** (`ENDTURN_BLOCKING_CHOOSE_ARCHAEOLOGY`) | `ChooseArchaeologyPopup.lua:44,179,212,245,286,298,359` | `Network.SendArchaeologyChoice(playerID, unitIndex, choiceID)` | `unitIndex` 来自 `popupInfo.Data2`（或当前考古单位 ID）；`choiceID`：`1`=地标、`2`=玩家1文物、`3`=玩家2文物、`4`=文化复兴（书面遗址）、`5`=书面文物 |
| **间谍偷科技** (`ENDTURN_BLOCKING_STEAL_TECH`) | `TechPopup.lua:51`、`TechTree.lua:440` | `Network.SendResearch(techID, 0, stealingTechTargetPlayerID, false)` | 第 2 参 `0`，第 3 参传被偷目标玩家 ID（区别于普通科研传 `-1`） |
| **世界议会提案** (`ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS`) | `LeagueOverview.lua:1565-1567` | `Network.SendLeagueProposeEnact(leagueID, resolutionTypeID, playerID, choiceData)`<br>`Network.SendLeagueProposeRepeal(leagueID, resolutionID, playerID)` | `leagueID = Game.GetActiveLeague():GetID()` |
| **世界议会投票** (`ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES`) | `LeagueOverview.lua:1131-1139` | `Network.SendLeagueVoteEnact(leagueID, resolutionID, playerID, votes, choice)`<br>`Network.SendLeagueVoteRepeal(leagueID, resolutionID, playerID, votes, choice)`<br>`Network.SendLeagueVoteAbstain(leagueID, playerID, votes)` | 若为世界领袖/东道主选举，`choice` 传目标文明 ID |
| **旧版外交投票** (`ENDTURN_BLOCKING_DIPLO_VOTE`) | `DiploVotePopup.lua:12` | `Network.SendDiploVote(votePlayerID)` | 兼容保留 |
| **间谍/外交官调动与政变** | `EspionageOverview.lua:335,756,1096,1415` | `Network.SendMoveSpy(playerID, agentIndex, targetPlayerID, targetCityID, bIsDiplomat)`<br>`Network.SendStageCoup(playerID, agentIndex)` | 撤回藏身处时 `targetPlayerID = -1, targetCityID = -1` |
| **文化巨作移动与交换** | `CultureOverview.lua:1105,1393,1456` | `Network.SendMoveGreatWorks(playerID, fromCityID, fromBldClassID, fromSlot, toCityID, toBldClassID, toSlot)`<br>`Network.SendSetSwappableGreatWork(playerID, workClassID, workIndex)`<br>`Network.SendSwapGreatWorks(playerID, yourWorkIdx, partnerID, theirWorkIdx)` | 需先挂牌或选定已挂牌槽位 |
| **城邦外交全套操作** | `CityStateDiploPopup.lua:631-1080` | `Game.DoMinorGoldGift(minorID, goldAmount)`<br>`Game.DoMinorPledgeProtection(usID, minorID, bPledge)`<br>`Game.DoMinorBullyGold(usID, minorID)` / `Game.DoMinorBullyUnit(usID, minorID)`<br>`Game.DoMinorBuyout(usID, minorID)`（奥地利 UA）<br>`Network.SendMinorNoUnitSpawning(minorID, bDisable)`<br>`Network.SendChangeWar(minorTeamID, false)`（对城邦停战） | 宣称/撤销保护、送金、勒索、买断均走 `Game.DoMinor*`，停战走 `Network.SendChangeWar(teamID, false)` |

> **关键发现（弹窗与回合信号量）**：所有 `Choose*Popup` 只有在原生弹窗被打开时才会 `UI.incTurnTimerSemaphore()`，关闭时 `UI.decTurnTimerSemaphore()` + `Events.SerialEventGameMessagePopupProcessed`。若智能体直接在不打开原生弹窗的情况下调用 `Network.Send*`，不会引入额外信号量失衡；唯独**引擎主动弹出的弹窗**（如攻城占领 `BUTTONPOPUP_CITY_CAPTURED`、考古 `BUTTONPOPUP_CHOOSE_ARCHAEOLOGY`）须在 `EXP-V2-02` / `EXP-V2-04` 实机核实原生弹窗清理行为。

---

## 四、 全量单位动作、贸易路线与精确战斗伤害预测（`EXP-V2-05` & `WP-A/E`）

### 4.1 单位动作两大官方分发机制
1. **无目标格即时动作 / 工人改良 / 伟人技能 / 升级解散**（出处：`UnitPanel.lua:206, 231, 892, 1005-1298`）：
   * 选中目标单位（`UI.SelectUnit(pUnit)`），遍历 `GameInfoActions` 找到对应 `action.Type`（或 `BuildType`）：
     * 合法性双检：`Game.CanHandleAction(iAction, 0, 1)` 且 `Game.CanHandleAction(iAction)`；
     * 执行：`Game.HandleAction(iAction)`；
   * 覆盖动作包括：`MISSION_FOUND`（建城）、全部 `BUILD_*`（工人/工作船改良、修路、铁路、砍树、清沼泽、修修复、考古挖掘）、`MISSION_PILLAGE`（掠夺）、`COMMAND_UPGRADE`（升级）、`COMMAND_DELETE`（解散）、`COMMAND_CANCEL` / `COMMAND_WAKE` / `COMMAND_STOP_AUTOMATION`、`MISSION_SLEEP`、`MISSION_ALERT`、`MISSION_AIRPATROL`（截击）、`MISSION_GIFT`、`MISSION_DISCOVER`（大科）、`MISSION_HURRY`（大工）、`MISSION_TRADE`（大商）、`MISSION_GOLDEN_AGE`（大艺）、`MISSION_GIVE_POLICIES`（大文）、`MISSION_ONE_SHOT_TOURISM`（大音）、`MISSION_CREATE_GREAT_WORK`（创巨作）、`MISSION_SPREAD_RELIGION`（传教）、`MISSION_REMOVE_HERESY`（清异端）、`MISSION_SELL_EXOTIC_GOODS`（葡萄牙商船）、`MISSION_BUY_CITY_STATE`（威尼斯商人）。
2. **指定目标坐标格的任务（转场/空降/空运/核弹/扫荡/商路/登船）**（出处：`WorldView.lua:366-428, 553`、`ChooseInternationalTradeRoutePopup.lua:374`、`ChooseTradeUnitNewHome.lua:167`）：
   * 选中单位后调用 `Game.SelectionListGameNetMessage(GameMessageTypes.GAMEMESSAGE_PUSH_MISSION, eMission, data1, data2, 0, false, false)`：
     * 空军转场：`MissionTypes.MISSION_REBASE, targetX, targetY`
     * 制空扫荡：`MissionTypes.MISSION_AIR_SWEEP, targetX, targetY`
     * 伞兵/XCOM 空降：`MissionTypes.MISSION_PARADROP, targetX, targetY`
     * 机场空运：`MissionTypes.MISSION_AIRLIFT, targetX, targetY`
     * 核武打击：`MissionTypes.MISSION_NUKE, targetX, targetY`
     * 显式登船：`MissionTypes.MISSION_EMBARK, targetX, targetY`
     * 单位相邻换位：`MissionTypes.MISSION_SWAP_UNITS, targetX, targetY`（或 `SelectionListMove` 到友军相邻格，实机在 `EXP-V2-05` 确认）
     * **建立商路**：`MissionTypes.MISSION_ESTABLISH_TRADE_ROUTE, targetPlot:GetPlotIndex(), eTradeConnectionType`（`TradeConnectionType`：`TRADE_CONNECTION_INTERNATIONAL` / `TRADE_CONNECTION_FOOD` / `TRADE_CONNECTION_PRODUCTION`）
     * **更换商队母城**：`MissionTypes.MISSION_CHANGE_TRADE_UNIT_HOME_CITY, targetCityX, targetCityY`

### 4.2 原生精确战斗伤害预测 API（与鼠标悬停 100% 同源）
* **出处**：`Expansion2/UI/InGame/WorldView/EnemyUnitPanel.lua:305-343, 660-707`
* **单位打单位**：
  * 远程/空军：
    * 我方对敌预测伤：`pMyUnit:GetRangeCombatDamage(pTheirUnit, nil, false)`
    * 若为空袭，敌方防空对我预测伤：`pTheirUnit:GetAirStrikeDefenseDamage(pMyUnit, false)`
  * 近战：
    * 双方有效战力：`iMyStr = pMyUnit:GetMaxAttackStrength(pFromPlot, pToPlot, pTheirUnit)`、`iTheirStr = pTheirUnit:GetMaxDefenseStrength(pToPlot, pMyUnit)`
    * 我方对敌预测伤：`pMyUnit:GetCombatDamage(iMyStr, iTheirStr, pMyUnit:GetDamage() + iFireSupportDmg, false, false, false)`
    * 敌方对我反击伤：`pTheirUnit:GetCombatDamage(iTheirStr, iMyStr, pTheirUnit:GetDamage(), false, false, false)`
* **单位攻城**：
  * 远程/空军：
    * 我方对城预测伤：`pMyUnit:GetRangeCombatDamage(nil, pCity, false)`
    * 空袭时城市防空伤：`pCity:GetAirStrikeDefenseDamage(pMyUnit, false)`
  * 近战：
    * `iMyStr = pMyUnit:GetMaxAttackStrength(pFromPlot, pToPlot, nil)`、`iTheirStr = pCity:GetStrengthValue()`
    * 我方对城预测伤：`pMyUnit:GetCombatDamage(iMyStr, iTheirStr, pMyUnit:GetDamage(), false, true, false)`
    * 城防对我反击伤：`pMyUnit:GetCombatDamage(iTheirStr, iMyStr, pCity:GetDamage(), false, false, true)`

---

## 五、 阶段 A 结论与转入阶段 B（实机验证）要点

* **阶段 A 静态核实 100% 闭环，阶段 B 实机验证已全部封板（详见 [WP0技术验证总结报告.md](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/docs/M1/M1V2_WP0/WP0技术验证总结报告.md)）**。
* **实机新增 2 条强制避坑补充**：
  1. **屏蔽攻城/弱打强顾问弹窗（`AdvisorModal.lua:83-102`）**：初始化调用 `Game.SetAdvisorCityAttackInterrupt(false)` + `Game.SetAdvisorBadAttackInterrupt(false)`，每次近战攻击前兜底调用 `Game.SetCombatWarned(true)`；
  2. **可用宗教列表查询**：原生引擎**不存在** `Game.GetAvailableReligions()`，须遍历 `GameInfo.Religions()`（排除 `RELIGION_PANTHEON`）结合已创立宗教集合过滤；
  3. **全外交子界面保活机制**：须通过 `DiplomacyUIAddin` 并在 `Events.AILeaderMessage` 时按 `iDiploUIState` 动态 `ContextPtr:ChangeParent` 至 `/LeaderHeadRoot/DiploTrade` / `DiscussionDialog` / `/LeaderHeadRoot`，退出时归位 `/LeaderHeadRoot`。

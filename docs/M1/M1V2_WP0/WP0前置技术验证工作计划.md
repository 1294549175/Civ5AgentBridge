# WP-0：M1-V2 前置技术验证工作计划（EXP-V2-01 ~ EXP-V2-06）

> [!IMPORTANT]
> 本计划隶属于 [M1_V2整改与能力补齐总纲.md](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/docs/M1/M1_V2整改与能力补齐总纲.md) §三，目标是在任何正式业务代码编写前，通过**官方脚本静态查证 + 原生 BNW v1.0.3.279 最小实机探针（PoC）**，逐项消除 6 大核心技术不确定性，产出可信的原生 API 签名手册、实机量化证据与兜底定论。

---

## 一、 验证分期策略（先静后动、按风险降序）

为最大限度减少反复启动《文明5》的成本，将 `WP-0` 划分为 **阶段 A（零游戏启动）** 与 **阶段 B（集中实机验证）** 两步执行：

| 阶段 | 包含验证项 | 是否需启动游戏 | 核心产出物 |
| :---: | :--- | :---: | :--- |
| **阶段 A：官方脚本查证与离线基线** | `EXP-V2-01`~`05` 官方 UI 源码查证 + `EXP-V2-06` 离线拆分设计审定 | 否 | `docs/M1/M1V2_WP0/原生BNW_API核实手册.md`（精确函数签名、参数顺序、事件名、弹窗枚举、信号量逻辑） |
| **阶段 B：集中实机 PoC 验证** | `EXP-V2-01` → `02` → `03` → `04` → `05` → `06` 实机逐项验真 | 是（原生 BNW + IGE） | `docs/M1/M1V2_WP0/WP0技术验证总结报告.md` + `tests/m1v2_wp0/` 实机探针与日志证据 |

---

## 二、 阶段 A：官方 UI Lua 脚本静态核查清单

基于本机原生《文明5：BNW v1.0.3.279》官方目录（`Assets/DLC/Expansion2/UI/` 及 `Assets/UI/`），逐项核实以下源文件并记录精确行号与调用序列：

1. **AI 外交弹窗与主动双边交易（对应 `EXP-V2-01`、`EXP-V2-03`）**：
   * `LeaderHeadRoot.lua` / `DiscussionDialog.lua` / `DiploTrade.lua` / `TradeLogic.lua` / `InGame.lua`
   * 重点核实：`Events.AILeaderMessage`、`Events.LeavingLeaderViewMode`、`UI.RequestLeaveLeader`、`UI.GetScratchDeal()`、`Deal` 方法集、`Game.DoFromUIDiploEvent(FromUIDiploEventTypes.*)`、`UI.DoFinalizeDeal` 或 `DoEqualizeDealWithAI` 的确切用法，以及领袖视图打开时父级 `Context` 是否隐藏或暂停 `SetUpdate`。
2. **攻城占领弹窗与城市市民/队列管理（对应 `EXP-V2-02`）**：
   * `PuppetCityPopup.lua` / `GenericPopup.lua` / `CityView.lua` / `ProductionPopup.lua`
   * 重点核实：`ButtonPopupTypes.BUTTONPOPUP_CITY_CAPTURED` 参数布局、解放判定与调用 API、`Network.SendDoTask`（`TASK_ANNEX_PUPPET` / `TASK_CREATE_PUPPET` / `TASK_RAZE` / `TASK_UNRAZE` / `TASK_CHANGE_WORKING_PLOT` / `TASK_CHANGE_SPECIALIST` 等）、`Network.SendSellBuilding`、`Events.SerialEventGameMessagePopupProcessed` 与 `UI.incTurnTimerSemaphore` / `UI.decTurnTimerSemaphore` 配对关系。
3. **13 类剩余回合硬阻塞（对应 `EXP-V2-04`）**：
   * `ActionInfoPanel.lua`、`ChoosePantheonPopup.lua`、`ChooseReligionPopup.lua`、`ChooseIdeologyPopup.lua`、`ChooseFreeItem.lua`、`ChooseMayaBonus.lua`、`ChooseArchaeologyPopup.lua`、`LeagueOverview.lua`、`EspionageOverview.lua`、`CultureOverview.lua`、`CityStateDiploPopup.lua`
   * 重点核实：每一类阻塞对应的精确 `Network.Send*` 函数名、参数类型与顺序、合法候选项过滤函数及是否走异步队列。
4. **全量单位动作与战损预测（对应 `EXP-V2-05`）**：
   * `UnitPanel.lua`、`EnemyUnitPanel.lua`、`WorldView.lua`、`TradeRouteChooser.lua`
   * 重点核实：建城、工人 `MISSION_BUILD`、掠夺、升级、解散、换位、空军转场/截击/扫荡、核弹、空降、空运、商路建立与改母城、伟人技能的触发接口，以及精确战斗伤害预测公式/C++ 导出函数。

---

## 三、 阶段 B：实机最小探针设计与验收矩阵

为不污染正式 `MODS/Civ5AgentBridge/`，实机验证采用**隔离探针模式**（仅在验证期间部署最小只读/可控探针，或经受控测试方法挂载并在验证完成后 100% 恢复正式态），通过独立 Python 驱动脚本 `tests/m1v2_wp0/run_wp0_live_probes.py` 逐项采样并落盘证据。

### 3.1 六项实机探针核心变量、入口与输入输出概要

1. **探针 P1（`EXP-V2-01`：AI 外交弹窗存活与应答）**：
   * **监听事件**：`Events.AILeaderMessage`、`Events.LeavingLeaderViewMode`、`ContextPtr:SetUpdate`；
   * **状态变量**：`s_DiploPromptSnapshot`（记录来访 `fromPlayer`、`diploUIState`、`message`、`scratchDealSummary`、`capturedClockMs`）、`s_DiploHeartbeatTicks`（领袖视图打开期间帧更新计数）；
   * **测试动作**：外部通过 SQLite 查询 `wp0_get_diplo_probe`，确认领袖视图内帧心跳递增且抓取到 AI 开价后，下发 `wp0_respond_diplo` 调用 `Game.DoFromUIDiploEvent` 并验证领袖界面自动关闭与进入下一玩家回合。
2. **探针 P2（`EXP-V2-02`：攻城占领弹窗闭环）**：
   * **监听事件**：`Events.SerialEventGameMessagePopup`（过滤 `ButtonPopupTypes.BUTTONPOPUP_CITY_CAPTURED`）；
   * **状态变量**：`s_CapturedCityPopup`（记录 `cityID`、`plotX/Y`、`canLiberate`、`originalOwner`）；
   * **测试动作**：用 IGE 布置残血敌城与被占城邦，攻城后依次实测吞并、傀儡、焚城、解放 4 路径，随后执行 `end_turn` 验证无残留模态阻塞。
3. **探针 P3（`EXP-V2-03`：主动双边交易与静默议和）**：
   * **测试入口**：`wp0_test_active_deal(targetPlayerID, dealMode)`；
   * **验证内容**：实测 `UI.GetScratchDeal()` 构造“买奢侈/签开放边界/议和停战”交易并经官方 `TradeLogic.lua` 路径评估与提交，记录成交前后资源/金币/外交态变化及是否弹出 3D 领袖画面。
4. **探针 P4（`EXP-V2-04`：代表性回合硬阻塞实机解除）**：
   * **测试入口**：`wp0_test_blocking_resolve(blockingKind, params)`；
   * **验证内容**：借助 IGE 构造万神殿、创教、首次意识形态、自由伟人、考古发掘、世界议会投票、间谍偷科技 7 个高代表性阻塞场景，实测发包 → 跨帧等待 → `GetEndTurnBlockingType()` 归零。
5. **探针 P5（`EXP-V2-05`：全量单位动作与战损预测）**：
   * **测试入口**：`wp0_test_unit_mission(unitID, missionKind, params)` 与 `wp0_test_combat_preview(unitID, tx, ty)`；
   * **验证内容**：实测开拓者建城、工人造农田/修路、单位掠夺/升级/解散/换位、战斗机转场/扫荡/截击、商队建商路、大科烧科技，并对比 Lua 预测伤害与游戏内悬停 UI 显示值。
6. **探针 P6（`EXP-V2-06`：全图扫描压测与 VFS 横向拆分验证）**：
   * **测试入口**：`wp0_bench_explored_map(pageSize)`；
   * **验证内容**：在全开图存档中测量全图遍历 + JSON 编码毫秒耗时及 SQLite 分片往返 RTT，确定 `CAB_Config` 推荐单页上限；同步验证横向拆分子文件在 Civ5 VFS 加载与现有 `130/130` 离线回归零异常。

---

## 四、 WP-0 完成判据（Exit Criteria）

1. `docs/M1/M1V2_WP0/原生BNW_API核实手册.md` 落盘，6 大领域全部原生 API 均附带本机官方脚本出处行号与参数签名；
2. `EXP-V2-01` ~ `EXP-V2-06` 全部给出明确“✅ 通过”或“⚠️ 触发兜底方案并已验证可行”的实机定论，无悬而未决的黑盒；
3. `Logs/Lua.log` 全程零未捕获异常，探针结束后恢复 `MODS/Civ5AgentBridge/` 洁净基线（或直接转入经验证的横向拆分骨架）；
4. 回写 [M1_V2整改与能力补齐总纲.md](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/docs/M1/M1_V2整改与能力补齐总纲.md) 看板与交接日志，解锁下游 `WP-A` ~ `WP-F`。

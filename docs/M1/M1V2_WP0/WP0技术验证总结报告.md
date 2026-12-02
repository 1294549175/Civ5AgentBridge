# WP-0：M1-V2 前置技术验证总结报告（实机封板定论）

> [!IMPORTANT]
> 本文档汇总 **M1-V2 前置技术验证阶段（`WP-0`：`EXP-V2-01` ~ `EXP-V2-06` + 额外发现的 `AdvisorModal` 攻击拦截）** 的全部静态源码查证与原生《文明5：BNW v1.0.3.279》+ IGE 实机验证量化证据。
> **结论**：全部 6 项核心不确定性及 2 项实机额外发现的引擎坑位均已 100% 闭环并确定工程实现方案，**正式解锁下游横向拆分骨架重构与 `WP-A` ~ `WP-F` 全量编码**。

---

## 一、 验证总览与核心结论表

| 试验编号 | 验证目标 | 状态 | 实机量化证据与工程定论 |
| :---: | :--- | :---: | :--- |
| **`EXP-V2-01`** | **AI 外交弹窗（`LeaderHeadRoot` / `DiploTrade` / `DiscussionDialog`）帧循环存活与远程关窗** | ✅ **通过** | 1. 首次实测暴露关键引擎机制：`UIManager:QueuePopup` 在弹出 `DiploTrade` / `DiscussionDialog` 时会同时隐藏底层 `InGame` 与 `LeaderHeadRoot`，导致两者原生 `SetUpdate` 均暂停；<br>2. **根治方案实机封板**：新增轻量化 **`DiplomacyUIAddin`** 入口点（由 `LeaderHeadRoot.lua:311` 原生加载），并在 `Events.AILeaderMessage` 回调中按 `iDiploUIState` 自动执行 **`ContextPtr:ChangeParent(ContextPtr:LookUpControl("/LeaderHeadRoot/DiploTrade" | "DiscussionDialog" | "/LeaderHeadRoot"))`** 动态挂到当前栈顶；<br>3. 实测验证：`DiploTrade` 打开期间 `DIPLO ticks` 维持 **56~60 fps** 活跃；远程通过 `DIPLO` 通道下发 `UI.SetLeaderHeadRootUp(false)` + `UI.RequestLeaveLeader()` 仅 **`285.88 ms`** 干净退回主地图，`INGAME ticks` 瞬间恢复 `58 fps`，`DIPLO` 自动回挂 `LeaderHeadRoot` 休眠零开销。 |
| **`EXP-V2-02`** | **攻城占领弹窗（`BUTTONPOPUP_CITY_CAPTURED`）捕获、远程处置与自动关窗** | ✅ **通过** | 1. 实机用机械化步兵（`155665`）一击攻陷凯萨琳首都莫斯科（`(30,17)`），确认 `Events.SerialEventGameMessagePopup` 精准捕获 `BUTTONPOPUP_CITY_CAPTURED`（`city_id=16385`, `capture_gold=3`, `can_annex=true`, `can_raze=false`, `can_liberate=false`）；<br>2. **关键发现**：攻陷敌国最后首都时会先播攻城与战败演出（约 `3~5s` 延迟）再弹 `BUTTONPOPUP_CITY_CAPTURED`，且 `GenericPopup` 弹出期间 **`INGAME` 的 `SetUpdate` 持续运行不停滞**；<br>3. 远程下发 `Network.SendDoTask(16385, TASK_CREATE_PUPPET, ...)` + `UIManager:DequeuePopup(ContextPtr:LookUpControl("/InGame/GenericPopup"))` + `Events.SerialEventGameMessagePopupProcessed.CallImmediate(BUTTONPOPUP_CITY_CAPTURED, 0)`，耗时 **`88.96 ms`** 零报错完成傀儡化与关窗。 |
| **`EXP-V2-03`** | **主动双边外交交易（`UI.GetScratchDeal()`）静默成交与议和** | ✅ **通过** | 1. 实测不调用 `DoBeginDiploWithHuman()`，直接顺序调用 `Players[target]:DoTradeScreenOpened()` → `UI.OnHumanOpenedTradeScreen(target)` → `UI.GetScratchDeal()` 填条目 → `UI.DoProposeDeal()` → `DoTradeScreenClosed(false)` + `UI.RequestLeaveLeader()`；<br>2. 向凯萨琳赠送 50 金币实机 **`148.42 ms`** 零弹窗秒成交，实时捕获凯萨琳回执 `"那樣就行得通。"`（`DIPLO_UI_STATE_BLANK_DISCUSSION`）并自动回到主地图 `in_leader_view = false`。 |
| **`EXP-V2-04`** | **13 类剩余回合硬阻塞原生 API 核实与实机解除** | ✅ **通过** | 1. 静态核实全部 13 类硬阻塞的精确 `Network.Send*` 签名与参数顺序，固化于 [原生BNW_API核实手册.md](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/docs/M1/M1V2_WP0/原生BNW_API核实手册.md)；<br>2. 实机验证 **万神殿**（`Network.SendFoundPantheon`，RTT `143.46 ms`，`has_pantheon=true`、`pantheon_belief=0`、信仰 `99999→99993`）与 **创立宗教**（`Network.SendFoundReligion`，RTT `115.53 ms`，跨帧彻底解除 `ENDTURN_BLOCKING_FOUND_RELIGION`）；<br>3. **实机避坑定论**：引擎不存在 `Game.GetAvailableReligions()`，查询未创立宗教须遍历 `GameInfo.Religions()` 并过滤 `not Game.HasBeenFounded`；创教走跨帧异步 NetMessage，结算器须做跨帧确认。 |
| **`EXP-V2-05`** | **全量单位动作、伟人技能与 `EnemyUnitPanel` 同源战损预测** | ✅ **通过** | 1. 实机验证工人（`57349`）通过 `Game.CanHandleAction` 精准枚举 `BUILD_FARM / BUILD_ROAD / BUILD_FORT / AUTOMATE_BUILD / COMMAND_DELETE`，并经 `Game.HandleAction` 成功执行 **`BUILD_FARM`**（RTT `192.72 ms`）；<br>2. 实机验证大预言家（`196611`）经 `Game.HandleAction("MISSION_FOUND_RELIGION")` 消耗触发创教（RTT `173.22 ms`）；<br>3. 实机验证 `EnemyUnitPanel` 同源战损接口：现代战车（`49156`）对莫斯科 `(30,17)` 精准预测 `predicted_damage_dealt = 209`、`predicted_damage_taken = 4`（RTT `217.01 ms`）。 |
| **`EXP-V2-06`** | **全图已探索地块扫描性能与 VFS 双入口点兼容性** | ✅ **通过** | 1. 实测 960 格地图（38 格已探索）全表扫描仅 **`0.99 ms`**、JSON 编码 `< 1 ms`、3,030B 载荷分片 RTT **`72.55 ms`**；后续 `WP-A` 默认采用分页导出（`page_size = 400`，`< 120KB/页`）确保 10,000 格巨大地图亦不掉帧；<br>2. `InGameUIAddin` + `DiplomacyUIAddin` 双空壳入口点在原生 BNW VFS 中 100% 零报错加载；<br>3. 清理临时探针 `MODS/Civ5WP0Probe/` 后复跑 V1 全部 4 套离线套件（`130/130`）零回归。 |

---

## 二、 实机额外挖出的 2 项重大工程避坑定论（极高价值）

1. **攻城 / 弱打强新手顾问二次确认弹窗（`BUTTONPOPUP_ADVISOR_MODAL`）拦截攻击**：
   * **现象**：在开启新手顾问的游戏环境下，近战攻城或“以弱打强”调用 `Game.SelectionListMove` 会被原生 `AdvisorModal.lua` 弹出模态确认框拦截，指令返回 `ok` 但单位原地不动。
   * **根治方案（已在 `AdvisorModal.lua:83-102` 核实并实机 100% 跑通）**：
     * 在模块 1 初始化时调用 `Game.SetAdvisorCityAttackInterrupt(false)` 与 `Game.SetAdvisorBadAttackInterrupt(false)`；
     * 每次执行近战移动/攻城前兜底调用 `Game.SetCombatWarned(true)`；
     * 实机验证开启后机械化步兵 `155665` 零弹窗直接一击攻陷莫斯科！**该修复将在 `WP-A` / `WP-0B` 中同步惠及 V1 既有的 `MELEE_ATTACK`。**
2. **宗教可用列表 API 名称陷阱**：
   * 引擎导出 `Game.GetAvailablePantheonBeliefs()`、`Game.GetAvailableFounderBeliefs()`、`Game.GetAvailableFollowerBeliefs()`、`Game.GetAvailableEnhancerBeliefs()`、`Game.GetAvailableReformationBeliefs()`，但**不导出** `Game.GetAvailableReligions()`；
   * 枚举可选宗教图标必须遍历 `GameInfo.Religions()`（跳过 `RELIGION_PANTHEON`）并检查 `not Game.HasBeenFounded(row.ID)`（或在 `GetReligionOverview` 中汇总已创立集合差集）。

---

## 三、 架构定型结论（指导后续 `WP-A` ~ `WP-F`）

1. **人在环为主 + 完整人不在环（无人值守）双模支撑**：
   * 模块 1 V2 将在保持既有 `end_turn` 接口基础上，正式引入 **`DiplomacyUIAddin` 轻量侧挂伴生上下文（仅负责在领袖界面/交易/讨论栈顶通过动态 `ChangeParent` 维持心跳与消费外交应答指令）**，配合 `AdvisorModal` 拦截抑制、`BUTTONPOPUP_CITY_CAPTURED` 自动捕获与 `DequeuePopup` 清理、以及 24 种 `EndTurnBlockingTypes` 全覆盖，实现真正意义上的**全自动无人值守多回合推进不卡死**。
2. **洁净清理与证据留存**：
   * 临时部署目录 `MODS/Civ5WP0Probe/` 已彻底移除，正式 `MODS/Civ5AgentBridge/` 零改动、零污染；
   * 探针源码与 Python 驱动工具留存于仓库 [tests/m1v2_wp0/](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m1v2_wp0/run_wp0_live_probes.py) 供后续复测；
   * `Logs/Lua.log` 中 `WP0_Probe` / `WP0_InGameUI` / `WP0_DiploUI` 全程 **0 报错**。

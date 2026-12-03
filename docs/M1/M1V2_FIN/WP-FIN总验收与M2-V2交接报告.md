# M1-V2 `WP-FIN` 全量总验收与下游 `M2-V2` 交接报告

> [!IMPORTANT]
> 本文档为 **Civ5 Agent Command（《文明5》智能体指挥系统）** 中 **模块 1（游戏端纯 Lua 桥接 Mod，`Civ5AgentBridge` / `MODS/Civ5AgentBridge/`）** 从 **V1 基线（20 项 IPC）** 全面升级至 **M1-V2 完整态（57 项 IPC + 双入口点 + 12 域横向拆分 + 27 类异步结算 + Oracle 隔离通道）** 的最终总验收报告与面向下游 **模块 2（`M2-V2` MCP Server 适配）** 的正式交接契约清单。

---

## 一、 M1-V2 总验收结论（2026-12-02 正式通过）

对照 [M1_V2整改与能力补齐总纲.md](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/docs/M1/M1_V2整改与能力补齐总纲.md) §1.2 核心运行定位（**“人在环为主 + 完整人不在环推进任意多回合能力”**）与五条工程铁律，模块 1 M1-V2 全部 9 个工作包（`WP-0`、`WP-0B`、`WP-A`、`WP-B`、`WP-C`、`WP-D`、`WP-E`、`WP-F`、`WP-FIN`）均已完成编码、离线回归与原生实机验真，**正式判定为验收通过并结项**：

| 验收维度 | 验收指标 | 实测结果 | 判定 |
| :--- | :--- | :--- | :---: |
| **离线全量回归** | 11 套离线测试套件（`M1Sub1`~`M1Sub4` + `WP-0B` + `WP-A`~`WP-F`） | **11/11 退出码 `0`，合计 `184/184` 用例全绿**，红线违规 `0` 次、未实现桩方法 `0` 次 | ✅ PASS |
| **静态安全与架构审计** | 零 `_G` 索引扫描、路由/白名单/结算注册表、`.modinfo`、`CAB_Config` | `_G` 违规 `0`；`RPC=57/57`、`Whitelist=28/28`、`Settlements=27/27`；`.modinfo` 26 文件+双入口点；`ENABLE_ORACLE_EVAL_CHANNEL=false` | ✅ PASS |
| **正式部署镜像一致性** | `Civ5AgentBridge/mod/` vs `MODS/Civ5AgentBridge/` | **28/28 文件 SHA256 100% 一致**，总计 `21,342` 行，`AffectsSavedGames = 0` | ✅ PASS |
| **WP-FIN 实机全景验收** | 原生 BNW v1.0.3.279 + IGE 正式部署态（零临时垫片） | **`29/29 PASS / 0 SKIP / 0 FAIL`**，16,414B 繁/简中文+Emoji 分片 `0` 错，Oracle 闭锁态严格拒绝，`Logs/Lua.log` 桥接错误 `0` | ✅ PASS |
| **各域写动作实机实证** | `WP-A`~`WP-F` 实机写闭环（建城/攻城弹窗/创教/双边交易/城邦/商路/间谍/巨作/Oracle双态） | 全部实机落地且 `Logs/Lua.log` 零语法/运行时错误 | ✅ PASS |
| **遗留阻塞缺陷** | P0 / P1 阻塞项 | **`0` 项** | ✅ PASS |

---

## 二、 量化验收证据归档

### 2.1 离线全量总审计证据（`run_m1v2_fin_acceptance.py`）
* 执行命令：`python Civ5AgentBridge/tests/run_m1v2_fin_acceptance.py`
* 退出码：`0`（`ALL PASS (100% 合规)`）
* 分套件明细：
  * `M1Sub1`（`40/40`）、`M1Sub2`（`38/38`）、`M1Sub3`（`29/29`）、`M1Sub4`（`23/23` + `.modinfo` `10/10`）—— V1 基线 `130/130` 零破坏回归；
  * `WP-0B`（`5/5`）—— 横向 12 域拆分装配、异步结算注册表、`AdvisorModal` 加固与 P3 修复；
  * `WP-A`（`9/9`）—— 元数据、全图分页/矩形窗口探索、通知流、科技树、精确战损预测与 28 类单位任务；
  * `WP-B`（`8/8`）—— 可生产全表、市民/专家微操、攻城占领弹窗捕获与 `DequeuePopup` 自动关窗；
  * `WP-C`（`8/8`）—— 宗教全系统、意识形态首立/革命、自由/信仰/玛雅伟人与考古抉择；
  * `WP-D`（`10/10`）—— 双独立 Lua VM 共享真实 SQLite3 防重放、主外交、双边交易、AI 外交弹窗接管与 10 类城邦操作；
  * `WP-E`（`8/8`）—— 商路、间谍/政变/偷科技、世界议会提案投票、文化巨作与 F9 统计/胜利；
  * `WP-F`（`6/6`）—— Oracle 默认 Fail-Closed 物理隔离、无迷雾真值采集与常规通道零污染。

### 2.2 原生 BNW 实机全景总验收证据（`run_m1v2_live_acceptance.py`）
* 执行命令：`python Civ5AgentBridge/tests/m1v2_fin/run_m1v2_live_acceptance.py --timeout 10.0`
* 运行环境：原生《文明5：BNW v1.0.3.279》（繁体中文 DX11）+ IGE，`MODS/Civ5AgentBridge/` 正式部署态（`ENABLE_ORACLE_EVAL_CHANNEL = false`）
* 结果汇总：**`PASS=29, SKIP=0, FAIL=0, LuaErr=0`**
  * 22 项无实体 ID 只读/诊断查询全绿（RTT `104.8ms ~ 297.5ms`，含 `get_tech_tree` 全量 81 科技多片重组、`get_explored_map` 分页、`get_religion_overview`、`get_diplomacy_overview`、`get_world_congress_overview`、`get_culture_and_tourism_overview` 等）；
  * 5 项实体上下文查询全绿（自动拾取北京 `city_id=8192` 验证 `get_city_detail`/`get_city_production_options`/`get_city_citizens`，拾取单位 `unit_id=24576` 验证 `get_unit_context`/`get_unit_promotions`）；
  * `get_oracle_eval_snapshot` 默认安全拒绝（`215.0ms`，`ok=False, error="Oracle eval channel is disabled"`）；
  * `test_large_payload` 16,414B 繁/简中文 + 4 字节 Emoji 分片无损回环（`293.2ms`，`rx=16414B, tx=16414B`）；
  * `Logs/Lua.log` 桥接相关错误：`0` 条。

### 2.3 `WP-A` ~ `WP-F` 实机写操作与弹窗闭环实证索引
* **`WP-A`**：实机开拓者 `FOUND_CITY`（`561.4ms` 建首都北京 `city_id=8192`）、单位 `SLEEP`/`WAKE`；
* **`WP-B`**：实机市民聚焦/避涨/重置、生产队列追加/交换/弹出、机械化步兵攻陷敌都阿姆斯特丹捕获 `BUTTONPOPUP_CITY_CAPTURED` → `resolve_city_capture(PUPPET)` 自动关窗 → `manage_city_status(ANNEX_PUPPET)`；
* **`WP-C`**：实机 `set_faith_purchase_preference`、大预言家 `FOUND_RELIGION_UNIT` → `found_or_enhance_religion(FOUND, RELIGION_TAOISM)` 一次性创立道教并生效 3 信条；
* **`WP-D`**：实机 `propose_or_execute_deal(GPT=1)` 静默成交并经 `DIPLO` 伴生上下文延迟 `0.20s` 优雅退出 3D 领袖视图、`execute_city_state_action(PLEDGE_PROTECTION / GIFT_GOLD 250G)`；
* **`WP-E`**：实机 `manage_trade_unit(ESTABLISH_ROUTE)`、`manage_espionage(MOVE_SPY)`、`manage_great_works(SET_SWAPPABLE/CLEAR/MOVE)` 跨城移动巨作；
* **`WP-F`**：实机双态（默认闭锁 `ok=false` vs 临时开启读出 960 格无迷雾全图与隐藏 AI 外交态度 + 常规接口零污染），验毕恢复默认闭锁封板。

---

## 三、 人类玩家等价性整改核查矩阵

对照 V1 验收复盘列出的 4 大实质性缺项，M1-V2 整改闭环情况如下：

| V1 复盘缺项 | M1-V2 整改交付 | 闭环状态 |
| :--- | :--- | :---: |
| **1. 无法开局发育** | `WP-A` 补齐开拓者建城、工人/工作船全部改良与修路/砍伐/修复、`get_explored_map` 全图分页/矩形窗口探索、`get_notifications`、`get_tech_tree` 与精确战损预测；`WP-B` 补齐 `get_city_production_options`（含世界/国家奇观、项目与进程） | ✅ 100% 闭环 |
| **2. 无法无卡死跑完完整对局（13 类回合硬阻塞）** | `WP-C` 闭环万神殿、创教、强教、改革信条、首立/革命意识形态、自由/信仰/玛雅伟人、考古抉择；`WP-E` 闭环间谍偷科技、世界议会提案/投票/外交胜利投票；`WP-0B` 根治 `AdvisorModal` 攻城/弱打强中断弹窗；**官方全部 24 类 `EndTurnBlockingTypes` 100% 闭环** | ✅ 100% 闭环 |
| **3. 攻城与外交弹窗必挂起** | `WP-B` 接管 `BUTTONPOPUP_CITY_CAPTURED` 实现吞并/傀儡/焚城/解放 + `DequeuePopup` 自动关窗；`WP-D` 通过 `DiplomacyUIAddin` 双入口点 + `ChangeParent` 栈顶保活接管 AI 主动外交弹窗与静默双边交易/议和，彻底消除黑屏与 3D 领袖场景卡死 | ✅ 100% 闭环 |
| **4. 缺少 BNW 特色系统与后台评判通道** | `WP-E` 补齐商路、间谍政变、世界议会、文化旅游/巨作主题化、F9 统计与五大胜利进度；`WP-F` 交付独立开关（默认 `false`）物理隔离的 `get_oracle_eval_snapshot` 超人类后台评判通道 | ✅ 100% 闭环 |

---

## 四、 面向下游 `M2-V2`（MCP Server 适配）交接契约清单

模块 1 V1 的 20 项 IPC 保持 **100% 零破坏向下兼容**，模块 2 现有 18 个 MCP Tools 无需改动即可直接连通 M1-V2。下游启动 **`M2-V2`** 时，只需增量适配以下 **37 项 V2 新增 IPC**（按业务域分组，共 6 批）：

### 4.1 V2 新增 37 项 IPC 分组与 `M2-V2` 封装建议

| 批次 | 业务域 | 新增只读 IPC（18 项，全为 AI 回合白名单） | 新增写执行 IPC（19 项，均需活动回合，除 `respond_to_diplo_prompt` 特批放行） | 建议 `M2-V2` 高危 `confirm_token` 护栏 |
| :---: | :--- | :--- | :--- | :--- |
| **Batch A** | 全图/通知/科技树与全量单位动作（`WP-A`） | `get_game_metadata`<br>`get_explored_map`<br>`get_notifications`<br>`get_tech_tree` | `execute_unit_mission`（28 类任务） | 当 `mission_category` 为 `FOUND_CITY` / `DELETE` / `NUKE` / `GIFT_UNIT` 或触发 `allow_declare_war=true` 时触发二次确认 |
| **Batch B** | 城市治理、占领弹窗与市民微操（`WP-B`） | `get_city_production_options`<br>`get_city_citizens`<br>`get_pending_city_capture` | `resolve_city_capture`<br>`manage_city_status`<br>`manage_city_citizens`<br>`manage_city_queue_and_buildings` | `resolve_city_capture(RAZE/LIBERATE)`、`manage_city_status(START_RAZE/ANNEX_PUPPET)` 与 `SELL_BUILDING` 建议强制二次确认 |
| **Batch C** | 宗教、意识形态与特殊硬阻塞（`WP-C`） | `get_religion_overview`<br>`get_ideology_and_special_choices` | `found_pantheon`<br>`found_or_enhance_religion`<br>`set_faith_purchase_preference`<br>`choose_ideology`<br>`choose_free_great_person`<br>`choose_archaeology_action` | `choose_ideology(is_revolution=true)` 建议二次确认；其余为不可逆战略决策可按需配置 |
| **Batch D** | 主外交、双边交易、AI 弹窗与城邦（`WP-D`） | `get_diplomacy_overview`<br>`get_pending_diplo_prompt`<br>`get_city_states_overview` | `propose_or_execute_deal`<br>`execute_diplomacy_action`<br>`respond_to_diplo_prompt`<br>`execute_city_state_action` | **强烈建议强制二次确认**：正式提交交易（`evaluate_only=false`）、宣战/谴责、城邦送金/勒索/买断 |
| **Batch E** | 商路、间谍、世界议会、巨作与统计（`WP-E`） | `get_trade_routes_overview`<br>`get_espionage_overview`<br>`get_world_congress_overview`<br>`get_culture_and_tourism_overview`<br>`get_victory_and_demographics` | `manage_trade_unit`<br>`manage_espionage`<br>`execute_world_congress_action`<br>`manage_great_works` | `manage_espionage(STAGE_COUP)` 建议二次确认 |
| **Batch F** | 超人类后台评判通道（`WP-F`） | `get_oracle_eval_snapshot`（默认闭锁，生产决策不可用） | 无（纯只读） | **严禁暴露给常规对局决策 Agent**；仅在独立评判器/训练采集客户端启用 |

### 4.2 `M2-V2` 联调必读 6 条真机工程避坑清单
1. **双入口点跨 VM 防重放已由 Lua 侧透明处理**：`CAB_ExternalIO` 已通过 `rpc_last_processed_session_id` / `rpc_last_processed_req_id` 在 `InGameUIAddin` 与 `DiplomacyUIAddin` 之间自动同步水位线；Python 侧继续严格遵守单 `BEGIN IMMEDIATE` 事务写 `rpc_session_id` + `rpc_request_req_id` 即可。
2. **AI 回合主动外交弹窗轮询**：在 `end_turn` 切入 `AI_TURN_LOCKED` 等待下一回合期间，若 `bridge_heartbeat` 或周期性调用 `get_pending_diplo_prompt` 返回 `has_pending_prompt == true`，外部编排器应立即调用 `respond_to_diplo_prompt` 应答（调度器对此方法在领袖弹窗挂起态特批放行），否则 AI 回合将持续等待领袖弹窗关闭。
3. **静默双边交易的异步自动关窗**：`propose_or_execute_deal` 成交后，Lua 侧经 `cab_auto_close_diplo` 交由 `DIPLO` 伴生上下文延迟 `0.20s` 优雅退出 3D 领袖视图，因此实机单次成交 RTT 约为 `500~600ms`，属正常安全设计，勿调低超时阈值。
4. **原生 BNW 枚举与百倍数值规范**：
   * 商路产出在 `get_trade_routes_overview` 中已由 Lua 统一完成 `/ 100` 换算，Python 侧直接使用浮点数即可，勿二次除 100；
   * 文学巨作槽位/类型原名为 `GREAT_WORK_LITERATURE`（Lua 已兼容 `GREAT_WORK_CLASS_WRITING` 别名）；
   * `DEV-05` 仍适用：Lua 序列化时 `nil` 省略键、空表 `{}` 可能编码为 `{}`，模块 2 `LivePayloadNormalizer` 需覆盖新增 37 项载荷做空列表与可选字段归一化。
5. **全图探索分页参数**：调用 `get_explored_map` 时推荐使用 `page_size <= 400` 或矩形窗口 `(min_x, min_y, max_x, max_y)`，避免超大地图单次传输过大分片。
6. **Oracle 通道生产安全红线**：`CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL` 默认永久保持 `false`；常规对局与对战评测切勿开启。

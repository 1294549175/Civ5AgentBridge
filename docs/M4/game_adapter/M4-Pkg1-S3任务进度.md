# M4-Pkg1-S3 双通道详细设计与任务进度

## 一、审批边界

2026-12-14，Plan 已获批准并冻结，当前为 E1 待启动，签收记录见 §六。基线 da30e4e7ba0defa2b3b6ac2d376a94c8331e35c6。按[模块进度](../docs/模块4设计进度.md)的依赖与 M4-SYNC-04、[包计划](M4-Pkg1任务进度.md) §四 4.3 和 Session 3、[S2 交接](M4-Pkg1-S2任务进度.md) Session 8 承接已完成的 S1/S2。总表仍列待启动，仅 S5 校正。[包验收 v1.1](M4-Pkg1验收要求.md)优先，[专项验收](M4-Pkg1-S3验收要求.md)细化其 AC-01 至 AC-10。S2-E0 六文件和 S2-V1 四文件特批均已关闭。

规划用 Codex / gpt-6.3-astra high，执行用 Codex / gpt-6.3-astra medium。Plan 和 V1 两个阶段均须由 Codex / GPT-6.2-Astra、CodeBuddy / deepseek-V4.1-Flash 各开新会话，只读、独立、同版全量复核，均须 PASS。不得分摊条款、沿用旧票或使用 AGY。打回由执行方修复，重新固化候选并重开两路全审。Plan 双 PASS 后交用户明确批准，开发前以本台账记录获批版本、验收原文 SHA-256 和冻结时间，不改验收正文。审批后只追加证据和更新进度，保留获批设计快照。执行会话自主安排包内步骤、验证及必要拆分，不规定包内 L1/L2、私有文件、类或锁实现。每包聚焦一组交付，按依赖就绪调度，共享文件串行交接。

以下为本轮已获批准的设计选择，尤其是工厂与扩展签名、城打归类、阻塞上提表、只读等待上限和续等边界。发现跨包接口缺口、必须改封版文件、风险升高需换模型或扩范围、无法证明零写或防重发、冻结条款冲突时先停受影响项，报证据、影响、替代方案并请示。上下文紧张先报告并留交接，禁止静默压缩。契约变更循包计划 §六书面审批，未经授权不改基线。

## 二、会话安排

| 包 | 硬前置 | 交付与职责排除 | 离场验证 | 状态 |
|---|---|---|---|---|
| Plan | S1、S2 交接 | 本设计与专项验收要求，不编码 | 逐符号与清单对账、双审、用户审批和冻结 | 已完成，双 PASS、用户批准并冻结 |
| E1 | Plan 冻结 | 共享生命周期、快照、实体边界，不实现业务路由 | 首次并发、关闭、故障重连、读档隔离与升级绑定 | 待启动 |
| E2 | E1 | A 同步、战术、当前阻塞与占领，不执行清障 | 对照图文、0/1/16/17 目标、逐类阻塞 | 待启动 |
| E3 | E1 | 通用写确认与故障归一，不铺领域路由 | 四种底层结果、两阶段故障及零重放计数 | 待启动 |
| E4 | E2、E3 | 26 路写参数与领域回执、升级衔接，不结束回合 | 逐入口成功、错类、歧义、结算不明 | 待启动 |
| E5 | E2、E3、E4 | 结束与续等、外交补读，不代答 | 四态、并发重入、真实超时与未决隔离 | 待启动 |
| E6 | E1、E2 | 双角色目录与原生只读调用，不接写核销 | 25 项规格逐名比对、拒绝越权、状态投影 | 待启动 |
| E7 | E4、E5、E6 | 局部图、询价、公开工厂与惰性导出，不接编排工具 | 十方法反射、图像引用、恶意询价及共享实例 | 待启动 |
| T1 | E1 至 E7 | 补齐离线契约、故障和反例矩阵，不以桩替代实机协议 | 逐条关联测试节点和调用轨迹，缺口退回责任包 | 待启动 |
| T2 | T1 | 真实双模式 MOCK、runner 完整登记与清理，不接 LIVE | 两进程证据、严格模式和正负筛选 | 待启动 |
| V1 | T1、T2 通过 | 唯一 S3 全量验收、双审、结论及交接，不代签 S4/S5 | 专项全量与历史审计，双 PASS 后回写 | 待启动 |

E 包随实现提供最小可运行测试，每新增模块同步登记 runner。T1/T2 补齐矩阵与实证，V1 集中判定。未通过保留失败记录，退回原包修复后重跑受影响测试和全量门禁。V1 先拟包级进度差异及《M4-Pkg1功能与调用接口说明书》阶段稿，纳入双审。通过后在包计划看板、阶段行、清单、§七同步 S3 结论、审查索引与 S4 待启动，说明书标明阶段稿，覆盖配置、签名、异常、短码、视口、写与查询表、调用示例及未决边界。S4-A 重验专项，S4-B 负责全仓及选定基线审计，S5 定稿与模块回写。S3 不填包验收签收表。

## 三、装配、快照与感知

### 3.1 公开边界

下列为 game_adapter 包级公开契约。GameAdapterBundle 提供 game_port: DeterministicGameAdapter、readonly_tools_port: AgentReadOnlyToolsAdapter、shortcode_port: ShortCodeResolverPort。保留既有惰性导出，补齐工厂、容器、两实现类。方法按 [ports.py](../../../src/civ5_agent_console/orchestrator/ports.py) 所属端口分组，注解与默认值以原声明为准。

config 和 asset_store 均为业务必需依赖。签名以 None 表示未提供，工厂在创建资源前统一校验，漏传或显式传 None 均抛 OrchestratorConfigError。perception_config 允许省略或传 None，使用默认感知配置。

```python
def create_game_adapter(*, config: GameAdapterTransportConfig | None = None, asset_store: MediaAssetStorePort | None = None, perception_config: PerceptionServiceConfig | None = None) -> GameAdapterBundle

# ShortCodeResolverPort
def resolve_entity(self, ref: str | int, expected_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"] = "ANY") -> ShortCodeEntryDTO | None
def format_index_markdown(self) -> str
# DeterministicGamePort
async def sync_turn_context(self, game_id_override: str | None = None) -> TurnSyncContextDTO
async def get_tactical_candidates(self, unit_ref: str | int, *, target_coords: Sequence[tuple[int, int]] = ()) -> UnitTacticalSnapshotDTO
async def aclose(self) -> None
async def execute_command(self, command: AtomicGameCommandDTO) -> CommandExecReceiptDTO
async def scan_turn_blockers(self) -> list[TurnBlockerSummaryDTO]
async def end_turn_and_wait_sync(self, after_turn_seq: int | None, *, auto_skip_ready_units: bool = True, wait_timeout_sec: float = 60.0) -> TailSyncOutcomeDTO
# AgentReadOnlyToolsPort
def list_tool_specs(self, role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"]) -> list[ToolSpecDTO]
async def invoke_tool(self, role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"], tool_call: ToolCallDTO, *, game_id: str, turn_number: int) -> ReadOnlyToolResultDTO
# 仅 A 具体类的测试扩展
async def save_turn_snapshot(self, tag: str) -> str
async def load_turn_snapshot(self, snapshot_path: str) -> LoadSnapshotResultDTO
```

构造验证配置、传输、URL、正有限超时、异步资产端口，非法抛 OrchestratorConfigError。每套实例共用一个 McpSessionManager、PerceptionService、StickyShortCodeResolver 和注入存储。导入、构造、列目录与查本地索引均不启进程，首次 MCP 请求经 call_tool 惰性启动。Owner Task 串行单请求，复合操作另保证读档、同步、写确认、结束与其他操作不交错污染。同一事件循环可跨 Task 并发。A.aclose 统一关闭，先拒新请求，妥善完成或标记在途未决，幂等回收。关闭后 A 远程调用快速故障，B 调用返回故障，索引停止暴露旧实体。FAULTED 只允许受控显式恢复（外层关闭重建并重新同步，未决写先对账），禁止透明重试或复活 CLOSED。

保存按 M2 同名工具传 tag，允许标量字符串路径，空串失败。加载传 snapshot_path，校验 loaded、MOCK 与 overview。加载前隔离在途读写，成功或结果不明均调用 invalidate_cache 并撤销旧实体可见性、旧局收尾资格，重新同步前拒绝依赖缓存的调用。仅失效缓存会保留注册表，故对外解析与索引须同步屏蔽失效代次，重新同步同局保留编号，不同局换 game_id。回放分支用独立局标识，禁止复用旧分支的未决授权。保存不改变局态，路径仅供 A 测试使用。

### 3.2 实体和战术

按字段指定 UNIT、CITY、PLAYER、ANY，先 resolve_entity 再 parse_entity_raw_id(entry)，禁对 entity_id 直接转整数或拆串猜测。支持大小写短码、当前和旧语义、M2 复合串与严格整数，过滤所属方、类型、可见性及唯一性。U/E 用 owner:raw:Type，C/X 用 owner:id(人口)，S 用 CUL/MIL/MAR/MER/REL/UNK 与城邦 ID、人口，未知写 (?)。玩家整数可按 M2 玩家域传递，S 只映射城邦，禁止将城或单位 ID 冒充玩家。无注册短码的原生整数槽按 M2 合法域核验，歧义拒绝。bool、未知、迷雾、错属均不得误写。写成功或不明撤销旧视野，依赖实体时须先刷新；保留同局粘性与消亡编号。

UPGRADE 以确认成功的 unit_after、upgraded_unit_id 和原单位核对。同 ID 由重新观测识别，换 ID 用同局同回合同类同归属 UpgradeBinding 经 record_unit_upgrade 在新实体分号前继承。证据缺失先重取，禁止凭坐标猜关联；冲突隔离并报故障，绝不重发。升级回合 OldType->NewType，下一回合 NewType，旧串仍仅解向当前可见唯一实体。

同步委托 PerceptionService.sync_turn_context(game_id_override)，原样交付局、回合、序号、图引用、短码表、摘要与存活快照。战术查询限定我方存活单位，调用 get_unit_context_and_candidates，填 unit_ref、resolved_unit_id、short_code、unit_context_payload（完整合法候选和战损）、visible_enemy_count。空目标不预览，1..16 对严格整数坐标一次 preview_unit_path，转 targets 的 target_x/target_y，path_previews 保序保重复，保留 ETA、路点、可达性及来源，未知不估造。超限、非坐标、布尔值在发令前拒绝，结果缺项或串号为协议故障。A 无拒绝 DTO 的查询参数错误抛 ValueError，底层不可恢复错误抛 GameAdapterFaultError。

### 3.3 当前阻塞

按 mod/Lua/CAB_Collector_Core.lua 的 ENDTURN_BLOCKING_ENUM_NAMES 逐样本映射。每次读 get_bridge_status(include_end_turn_status=True) 的 end_turn_status，必要时取最新 get_turn_overview 补查，另查 get_pending_city_capture。M2 每次只报当前一类，清除后重扫，不假造并发全集。保留完整名称、notification_summary 或可读说明，单位或城 ID 对应 entity_ref，缺失留空。上提标志只指路由建议，不代行决策。

| 样本 | blocker_type | requires_human_or_tier1 |
|---|---|---|
| 1 | `ENDTURN_BLOCKING_UNITS` | false，常规战术 |
| 2 | `ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS` | false，常规战术 |
| 3 | `ENDTURN_BLOCKING_UNIT_PROMOTION` | true，需上提 |
| 4 | `ENDTURN_BLOCKING_STACKED_UNITS` | false，常规战术 |
| 5 | `ENDTURN_BLOCKING_RESEARCH` | true，需上提 |
| 6 | `ENDTURN_BLOCKING_FREE_TECH` | true，需上提 |
| 7 | `ENDTURN_BLOCKING_PRODUCTION` | true，需上提 |
| 8 | `ENDTURN_BLOCKING_POLICY` | true，需上提 |
| 9 | `ENDTURN_BLOCKING_FREE_POLICY` | true，需上提 |
| 10 | `ENDTURN_BLOCKING_DIPLO_VOTE` | true，需上提 |
| 11 | `ENDTURN_BLOCKING_MINOR_QUEST` | true，需上提 |
| 12 | `ENDTURN_BLOCKING_CITY_RANGE_ATTACK` | false，常规战术 |
| 13 | `ENDTURN_BLOCKING_FOUND_PANTHEON` | true，需上提 |
| 14 | `ENDTURN_BLOCKING_FOUND_RELIGION` | true，需上提 |
| 15 | `ENDTURN_BLOCKING_ENHANCE_RELIGION` | true，需上提 |
| 16 | `ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF` | true，需上提 |
| 17 | `ENDTURN_BLOCKING_FAITH_GREAT_PERSON` | true，需上提 |
| 18 | `ENDTURN_BLOCKING_STEAL_TECH` | true，需上提 |
| 19 | `ENDTURN_BLOCKING_MAYA_LONG_COUNT` | true，需上提 |
| 20 | `ENDTURN_BLOCKING_FREE_ITEMS` | true，需上提 |
| 21 | `ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS` | true，需上提 |
| 22 | `ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES` | true，需上提 |
| 23 | `ENDTURN_BLOCKING_CHOOSE_ARCHAEOLOGY` | true，需上提 |
| 24 | `ENDTURN_BLOCKING_CHOOSE_IDEOLOGY` | true，需上提 |
| 25 | PENDING_CITY_CAPTURE | true，占领决策 |

有效 has_pending_capture 且非 stale 时独立追加城市，可与当前阻塞并存，同类同实体去重。stale 重查仍矛盾则故障。NO_BLOCKING 且可结束、无占领才返回空；未知阻塞保留原名并上提，缺失状态或不可结束又无原因时补查，仍无法判定则故障。禁止在扫描中自动清障。

## 四、A 写与收尾

### 4.1 路由与领域判据

仅接 AtomicGameCommandDTO。按 category 与 mcp_tool_name 精确配对，表中 ID/坐标列为原生字段提示，必选性、枚举、嵌套参数及默认值逐项对照 mcp_server/server.py 及 _tools_v2_*.py 的注册函数和 schemas 下同域结果 DTO。城打归城市状态动作，队列与建筑管理随其管理入口归类，特殊选择随 domestic 域。end_turn 独占收尾，快照及切 LIVE 均不入表。

| 分类 | M2 入口 | 顶层 ID 或坐标 | 成功字段 |
|---|---|---|---|
| UNIT_STEP | `execute_unit_step` | unit_id、target_x、target_y | executed |
| CITY_CITIZENS_AND_STATUS | `execute_city_attack` | city_id、target_x、target_y | executed |
| CITY_PURCHASE | `purchase_city_asset` | city_id、target_x、target_y | purchased |
| CITY_PRODUCTION | `set_city_production` | city_id | executed |
| TECH_AND_POLICY | `set_research_tech` | 无顶层实体槽 | executed |
| TECH_AND_POLICY | `adopt_policy` | 无顶层实体槽 | adopted |
| UNIT_PROMOTE | `promote_unit` | unit_id | promoted |
| CITY_CAPTURE_RESOLVE | `resolve_city_capture` | city_id | executed |
| CITY_CITIZENS_AND_STATUS | `manage_city_status` | city_id | executed |
| CITY_CITIZENS_AND_STATUS | `manage_city_citizens` | city_id | executed |
| CITY_CITIZENS_AND_STATUS | `manage_city_queue_and_buildings` | city_id | executed |
| DIPLOMACY_DEAL_AND_ACTION | `propose_or_execute_deal` | target_player_id | applied |
| DIPLOMACY_DEAL_AND_ACTION | `execute_diplomacy_action` | target_player_id | applied |
| DIPLO_PROMPT_RESPONSE | `respond_to_diplo_prompt` | target_player_id | applied |
| CITY_STATE_ACTION | `execute_city_state_action` | minor_player_id、unit_id、plot_x、plot_y | applied |
| RELIGION_AND_IDEOLOGY | `found_pantheon` | 无顶层实体槽 | applied |
| RELIGION_AND_IDEOLOGY | `found_or_enhance_religion` | city_x、city_y | applied |
| RELIGION_AND_IDEOLOGY | `set_faith_purchase_preference` | 无顶层实体槽 | applied |
| RELIGION_AND_IDEOLOGY | `choose_ideology` | 无顶层实体槽 | applied |
| RELIGION_AND_IDEOLOGY | `choose_free_great_person` | 无顶层实体槽 | applied |
| RELIGION_AND_IDEOLOGY | `choose_archaeology_action` | plot_x、plot_y、unit_id | applied |
| WORLD_SYSTEMS | `manage_trade_unit` | unit_id、target_city_id、target_x、target_y | applied |
| WORLD_SYSTEMS | `manage_espionage` | agent_index、target_player_id、target_city_id、plotter_player_id | applied |
| WORLD_SYSTEMS | `execute_world_congress_action` | resolution_id、target_player_id | applied |
| WORLD_SYSTEMS | `manage_great_works` | from_city_id、to_city_id、partner_player_id | applied |
| UNIT_MISSION | `execute_unit_mission` | unit_id、target_x、target_y | executed |

actor_ref 绑定主单位或城市，双城转移对应 from_city_id/to_city_id，target_ref 按目标城、玩家、城邦或可见目标坐标映射。仅有一个玩家目标时由 target_ref 给出。target_x/y 成对，按入口换成 x/y、plot_x/y 或 city_x/y。params 补充其余原生字段，嵌套交易等按已知实体槽递归处理。重复来源规范化后必须相等，多义槽须显式原生键，未知键、无落点引用、冲突或外带 confirm_token 均前拒。科技、物品、索引等非实体值保留原类型。A 交易限实际提交，拒绝 evaluate_only=True。

### 4.2 确认与回执

1. 无授权参数、风险判定、额度记账、预览漂移比对或人审。首次 call_tool 不带令牌，confirmation_sent=False。仅未知、错类、参数、短码、READ_ONLY_BLOCKED、INVALID_PARAMS 和明确零副作用规则拒绝返回原 command_id、ok=False、side_effect_committed=False、confirm_token_auto_consumed=False 及可读 error_code/error_message。
2. CONFIRM_REQUIRED 且令牌有效立即原工具原参数附该令牌调用一次，发起时即置 confirmation_sent=True。禁止再次核销、外传或落日志。八域为 DECLARE_WAR、CITY_PURCHASE、END_TURN、UNIT_MISSION_HIGH_RISK、CITY_DESTRUCTIVE、IDEOLOGY_REVOLUTION、DIPLOMACY_HIGH_RISK、ESPIONAGE_COUP，按服务响应触发。
3. OK 仍须按表校验结果类型、动作对象、成功位和结算一致性。明确成功返回 ok 与 side_effect_committed 均真，confirm_token_auto_consumed 仅确认成功为真。使用原 command_id 和可读 summary，delta_observation 取实测差异，derived_pending_prompts 仅列证实事件，new_turn_seq 仅填实际序号，无证据分别留空字典、空列表、None。
4. 首发故障为 GameAdapterFaultError(fault.confirmation_sent=False)，不能据此断言未写。二发起任何异常、不明、重复索令、拒绝或后处理失败均为同类故障且位真。超时、EOF、损坏、缺字段、timed_out 结算不明、失败位无零副作用证明不得伪造成功或前拒。取消也保留未决事实。隔离未决指令，交上游复核，零自动重放。消息、details、回执、日志递归脱敏，保留工具名、错误码及故障位。

### 4.3 结束与续等

以局、已同步回合与提交前序号关联一次收尾。after_turn_seq=None 时先取可信当前序号，显式旧序号不得结束新回合。校验正有限预算与参数后以 auto_skip_ready_units 调 end_turn，沿用确认内核。仅明确 turn_ended=True 且 WAITING_NEXT_TURN 才进入等待。以总预算限时调用 wait_for_next_turn(after_turn_seq=原基线, interrupt_on_diplo_prompt=True, timeout_sec=剩余片长)，传输预算留出返回余量。

| 证据 | TailSyncOutcomeDTO 与后续 |
|---|---|
| BLOCKED 且未结束 | BLOCKED_NOT_ENDED，合并 blocking_info 与重扫，remaining_blockers 非空，不等待，清障并重新核实后方可再次结束 |
| 未同步且外交中断 | DIPLO_PROMPT_INTERRUPTED，必补 get_pending_diplo_prompt。核实 has_pending_prompt、prompt.from_player 与详情，按局、回合、来访者和事件内容生成稳定非空 prompt_id，映射状态名、诉求、available_responses.action 和脱敏 raw_detail。缺失或冲突报故障 |
| synced=True、无中断、有 overview 且序号和回合推进 | NEXT_TURN_READY，填 new_turn_number、new_turn_seq，撤销旧缓存，重新同步后开放新回合 |
| 合法 synced=False、无中断且未推进 | 未到期只续等，预算耗尽返回 WAIT_HEARTBEAT_TIMEOUT，保留原基线 |

外交应答由上游经 A 执行。中断、业务等待耗尽、并发重复调用、应答后重入均只续等或复用确定结果。未决时禁止第二次结束，断连或重建先查证并由外层对账。真实 BridgeTimeoutError、RPC_TIMEOUT、传输超时、非法组合或补读失败走故障通道，保留本次收尾是否已发确认。NextTurnSyncResultDTO 无 timed_out 字段，不能靠构造该字段模拟；上位 AC-04 的业务超时示意按真实合法业务载荷验证，若需改动上位解释先请示。

## 五、B 只读工具

### 5.1 原生目录

TIER1_ADVISOR 与 TIER2_CHIEF 共享以下 25 项及 §5.2 两项，共 27 项。每次列出独立 ToolSpecDTO 副本，非法角色列举抛 ValueError，调用则给自愈回执。表列 M2 注册工具的参数清单（按名称传参）与来源，位于 src/civ5_agent_console/mcp_server。由注册签名、Literal、schemas 同域 DTO 与真实 tools/list 对账，生产不导入服务端也不动态放权。每项 description 含用途和限制，parameters_json_schema 为封闭对象，逐键保留必填、可空、类型、范围、默认与嵌套约束，调用使用同一规则复验。

| 序 | 原生名与参数 | Schema 来源 | 用途 |
|---|---|---|---|
| 1 | `get_turn_overview()` | server.py | 回合态势、己方与可见敌军 |
| 2 | `get_unit_context_and_candidates(unit_id: int, radius: int = 3)` | server.py | 单位合法行动和战损 |
| 3 | `get_bridge_status(include_end_turn_status: bool = True)` | server.py | 仅回合序号与结束阻塞 |
| 4 | `wait_for_next_turn(timeout_sec: float = 60.0, after_turn_seq: int \| None = None, interrupt_on_diplo_prompt: bool = True)` | server.py | 只监听下一回合或来访 |
| 5 | `get_empire_intel(scope: EmpireIntelScopeLiteral = "ALL", include_details: bool = False)` | server.py | 帝国分域情报 |
| 6 | `get_city_detail(city_id: int, include_purchasable: bool = True)` | server.py | 城市产出与可购物 |
| 7 | `get_progression_options(scope: ProgressionScopeLiteral = "ALL", unit_id: int \| None = None)` | server.py | 科技政策及晋升选项 |
| 8 | `get_city_production_options(city_id: int, include_unavailable: bool = True)` | _tools_v2_city.py | 生产候选与不可用原因 |
| 9 | `get_city_citizens(city_id: int)` | _tools_v2_city.py | 市民与地块分配 |
| 10 | `get_pending_city_capture()` | _tools_v2_city.py | 待决占领 |
| 11 | `get_diplomacy_overview(include_tradeable: bool = True, include_current_deals: bool = True)` | _tools_v2_diplo.py | 外交关系与交易 |
| 12 | `get_pending_diplo_prompt()` | _tools_v2_diplo.py | 来访弹窗与回应选项 |
| 13 | `get_city_states_overview()` | _tools_v2_diplo.py | 城邦关系 |
| 14 | `get_religion_overview()` | _tools_v2_domestic.py | 宗教信仰 |
| 15 | `get_ideology_and_special_choices()` | _tools_v2_domestic.py | 意识形态和特殊选择 |
| 16 | `get_trade_routes_overview(unit_id: int \| None = None)` | _tools_v2_world_sys.py | 商路与商队 |
| 17 | `get_espionage_overview()` | _tools_v2_world_sys.py | 间谍态势 |
| 18 | `get_world_congress_overview()` | _tools_v2_world_sys.py | 议会提案及表决 |
| 19 | `get_culture_and_tourism_overview()` | _tools_v2_world_sys.py | 文化旅游 |
| 20 | `get_victory_and_demographics()` | _tools_v2_world_sys.py | 胜利进度与人口统计 |
| 21 | `get_game_metadata()` | _tools_v2_world_unit.py | 地图与游戏元数据 |
| 22 | `get_explored_map(page: int = 1, page_size: int = 200, x1: int \| None = None, y1: int \| None = None, x2: int \| None = None, y2: int \| None = None, only_visible: bool = False)` | _tools_v2_world_unit.py | 分页地块与视野 |
| 23 | `get_notifications()` | _tools_v2_world_unit.py | 通知 |
| 24 | `get_tech_tree()` | _tools_v2_world_unit.py | 科技依赖 |
| 25 | `preview_unit_path(unit_id: int, targets: list[dict[str, Any]], ignore_friendly_blocking: bool = True)` | _tools_v2_world_unit.py | 目标路线及 ETA |

覆盖仅限实体 ID 槽增加短码与语义串并按 §3.2 转原生整数，保留可选 null。preview_unit_path 采用 PreviewUnitPathRequestDTO 的 1..16 及 label 约束，地图 page 从 1 起、page_size 为 1..400。get_bridge_status 只输出 turn_overview_auto_seq 与按需 end_turn_status，剔除路径、运行模式、会话、ping、心跳和运维信息。wait_for_next_turn 的 B 规格改为 timeout_sec 默认 1.0、范围 (0,5]，强制 interrupt_on_diplo_prompt=True，拒绝 false，仅输出同步、序号、耗时和可见游戏内容，无结束权、无确认、无权消费 A 收尾进度。观察到跨回合即隔离旧缓存。

### 5.2 两项新增工具

以下工具参数采用 JSON Schema 类型和默认值表示，枚举数组以元素类型加 `[]` 简记。

- inspect_local_map(anchor_ref?: str | int, center_x?: int, center_y?: int, radius: int=6, zoom_scale: number=1.0, overlays: TacticalOverlayEnum[]=[], refresh_tiles: bool=false, focus_refs: (str | int)[]=[], threat_coords?: [int,int][], range_coords?: [int,int][], reachable_coords?: [int,int][], path_coords?: [int,int][], zoc_coords?: [int,int][], focus_coords?: [int,int][])。锚点与完整坐标二选一，半径非负、缩放正有限，按同局同回合可见坐标构造 MapViewportSpecDTO 和 TacticalOverlayInput，focus_refs 转 focus_short_codes。支持八层，保留有序路径。委托 PerceptionService.inspect_local_map，默认使用缓存，刷新经分页。返回 view_description、new_image_ref 和 local_short_codes，缺缓存提示先同步，禁止原图字节。
- evaluate_diplomatic_deal(target_player_id: int | str, deal_spec: DealSpecDTO, evaluate_mode: DealEvaluateModeLiteral | null=null, is_peace_negotiation: bool=false, close_after: bool=true)。独立工具名，仅路由 propose_or_execute_deal。规格不列 evaluate_only、confirm_token。调用从 arguments 副本先剥离所有层令牌与伪造控制值，再按白名单重建，转发最后强制 evaluate_only=True，不合并 raw_arguments_json。只接受明确询价且 applied=False 的 ProposeDealResultDTO，不核销、不降级签约。只读进程先行拦截时返回可读拒绝，可写 MOCK 证明无对局写入。

两角色逐次验证名称、role、game_id、turn_number 和字段。无通配转发，禁原生写名、快照、switch_to_live、submit_*、request_*、read_handoff_history。结果保留 call_id、tool_name，成功 ok=True、is_infra_fault=False，content_text 为脱敏可读内容。违规、参数、短码和明确业务拒绝双假并附纠偏；不可恢复断连、超时、协议冲突为 ok=False、is_infra_fault=True 且 fault 非空，禁止泄漏凭据或向图抛未捕获异常。

## 六、交接与证据台账

每窗独立追加日期、执行模型、输入与输出 SHA/工作树哈希、变更路径、命令与退出码、节点及证据路径、失败与复测、未决风险、下一包入口。审批及双审记录含轮次、两路会话标识、同版指纹、逐项结论和修复对应关系。不得把运行证据写入冻结验收文件。

### Plan 交接窗口

2026-12-14，用户批准本轮设计与专项验收要求。冻结时间为 `2026-12-14T21:47:13.2548202+08:00`，版本为 S3 Plan v1.0。以 `da30e4e` 为开发前基线，以 `ee0f488` 保存两份获批原文。规划及编写模型见 §一。下列哈希对应回填本台账前的文件，后续进度记录不改变设计快照。

- 任务进度原文 SHA-256 为 `5AB8DB25D60A2FD0E951350BF3748E8BB0CDEC873998B046F8B092F33FB3D805`。
- 专项验收原文 SHA-256 为 `81F4082E9E2E097B9350688F4A77A26C860B506EA02237444489F6A8E0F12527`。验收文件保持原文，冻结状态以本窗口为准。
- 批准城打归入 `CITY_CITIZENS_AND_STATUS`，24 类阻塞中 20 类建议上提，由上层决策。B 只读等待默认 1 秒，最长 5 秒。合法未推进按 `synced=False` 处理，真实传输超时归基础设施故障。

| 轮次及两份 SHA-256 前缀（任务 / 验收） | Codex GPT-6.2-Astra | CodeBuddy deepseek-V4.1-Flash | 处理结果 |
|---|---|---|---|
| 1 · 18F5A21E / 48A70BA5 | [REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A57fab261-1c3a-40f3-86b2-63395fc7ad10%3Adelegate-task%3A4cb132d7-98f2-41d7-850e-ba03faa29bff) | [PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A57fab261-1c3a-40f3-86b2-63395fc7ad10%3Adelegate-task%3A1b7e7802-9500-43b5-b444-9972e8a625ff) | 修正缺参判定与 Git 命令退出码检查，旧票作废。 |
| 2 · 6BE66891 / B1C38827 | [REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A13336175-6536-4cbe-a94f-9d5a38a9fc07%3Adelegate-task%3Ae3a48ef6-eb15-4e18-abed-5aec3a2b9ec7) | [REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A13336175-6536-4cbe-a94f-9d5a38a9fc07%3Adelegate-task%3Aa07fcd7c-65f5-42f6-8676-732bddd9eef3) | 统一缺依赖领域异常，补齐数据哈希、封版路径与全仓忽略项。审查中发生改版，重新固定候选并双审。 |
| 3 · 5AB8DB25 / 81F4082E | [PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A5014c5be-9a1a-4fc3-87ad-8e38f445866a%3Adelegate-task%3A387b47fb-0f2b-4b60-9234-f7d0a6a6a90c) | [PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A5014c5be-9a1a-4fc3-87ad-8e38f445866a%3Adelegate-task%3Ac2c81c8a-cbe5-4d12-9da2-94369413312e) | 两路独立全量复核同版通过，无阻塞项。 |

核验两份原文的 Get-FileHash 和两段 PowerShell 语法解析均退出 0。仅签收 Plan，未运行开发测试。正式取证前需确认环境可完整读取 .venv 及 data/runtime 下的测试目录，缺证不得签收。下一会话从 E1 开始。

### E1 交接窗口

待认领。承接 Plan 冻结。交接时附首次并发、关闭、故障重连、读档隔离与升级绑定的实测记录。

### E2 交接窗口

待认领。承接 E1。交接时附对照图文、0/1/16/17 目标、逐类阻塞的实测记录。

### E3 交接窗口

待认领。承接 E1。交接时附四种底层结果、两阶段故障及零重放计数的实测记录。

### E4 交接窗口

待认领。承接 E2、E3。交接时附逐入口成功、错类、歧义、结算不明的实测记录。

### E5 交接窗口

待认领。承接 E2、E3、E4。交接时附四态、并发重入、真实超时与未决隔离的实测记录。

### E6 交接窗口

待认领。承接 E1、E2。交接时附25 项规格逐名比对、拒绝越权、状态投影的实测记录。

### E7 交接窗口

待认领。承接 E4、E5、E6。交接时附十方法反射、图像引用、恶意询价及共享实例的实测记录。

### T1 交接窗口

待认领。承接 E1 至 E7。交接时附逐条关联测试节点和调用轨迹，缺口退回责任包的实测记录。

### T2 交接窗口

待认领。承接 T1。交接时附两进程证据、严格模式和正负筛选的实测记录。

### V1 交接窗口

待认领。承接 T1、T2 通过。交接时附专项全量与历史审计，双 PASS 后回写的实测记录。

### V1 专项签收索引

| 条款 | 状态 | 测试节点、证据、反例、两路结论与日期 |
|---|---|---|
| S3-AC-01 | 待验 | 待登记 |
| S3-AC-02 | 待验 | 待登记 |
| S3-AC-03 | 待验 | 待登记 |
| S3-AC-04 | 待验 | 待登记 |
| S3-AC-05 | 待验 | 待登记 |
| S3-AC-06 | 待验 | 待登记 |
| S3-AC-07 | 待验 | 待登记 |
| S3-AC-08 | 待验 | 待登记 |
| S3-AC-09 | 待验 | 待登记 |
| S3-AC-10 | 待验 | 待登记 |

# M4-Pkg1-S3 双通道详细设计与任务进度

## 一、审批边界

2026-12-14，Plan 已获批准并冻结，2026-12-15 E1 已完成双路验收、E2 与 E3 已分别完成三段异构验收，2026-12-16 E4 已完成四段双路联合异构验收、E5 已完成四段独立异构验收、E6 已完成五段独立异构验收、E7 已完成七段独立异构验收，2026-12-17 T1 已完成九个子段验收（T1-1 至 T1-5 双路联合异构验收 PASS，T1-6a/6b 与 T1-7a/7b 经用户确认由 Codex 独立验收 PASS）与离场全量门禁，T2 已完成五段双模式真 MOCK 集成实现、跨厂商独立异构验收（Claude Opus 5.5）与离场全量门禁。2026-12-18，V1 已完成专项验收要求受控升版至 v1.1 并重新冻结，完成接口说明书阶段稿与 V1-7-fix 进程守卫整改。V1-7 R2 两路联合独立全量终审均为 PASS，S3 十项已签结，签收记录见 §六。基线 da30e4e7ba0defa2b3b6ac2d376a94c8331e35c6。按[模块进度](../docs/模块4设计进度.md)的依赖与 M4-SYNC-04、[包计划](M4-Pkg1任务进度.md) §四 4.3 和 Session 3、[S2 交接](M4-Pkg1-S2任务进度.md) Session 8 承接已完成的 S1/S2。总表仍列待启动，仅 S5 校正。[包验收 v1.1](M4-Pkg1验收要求.md)优先，[专项验收](M4-Pkg1-S3验收要求.md)细化其 AC-01 至 AC-10。S2-E0 六文件和 S2-V1 四文件特批均已关闭；2026-12-15 针对 E3 阶段 S1 封版文件 `protocol.py` 框架前拒同构冲突获用户书面特批 `E3-protocol`（方案 C 最小增量：保持 `McpToolCallOutcome` 严格原 8 公开字段、仅增 `weakref_slot=True` 与弱引用凭证注册表及只读校验函数 `is_verified_framework_precheck_outcome`，详见 §六 E3 交接窗口），本特批仅限上述范围并随 E3 签结关闭；2026-12-16 针对 E7 阶段 M2 MOCK 文件 `_mock_v2_diplo.py` 询价分支硬编码返回 `applied=True` 及回写外交暂存态与冻结 AC-09 冲突获用户书面特批 `E7-mock-diplo`（最小修复 `propose_or_execute_deal` 询价零副作用并返回 `applied=False` 及补齐 `test_m2v2_wpd_diplomacy.py` 回归断言，详见 §六 E7 交接窗口），本特批仅限上述范围并随 E7 签结关闭。

执行会话自主安排包内步骤、验证及必要拆分，不规定包内 L1/L2、私有文件、类或锁实现。每包聚焦一组交付，按依赖就绪调度，共享文件串行交接。

以下为本轮已获批准的设计选择，尤其是工厂与扩展签名、城打归类、阻塞上提表、只读等待上限和续等边界。发现跨包接口缺口、必须改封版文件、风险升高需换模型或扩范围、无法证明零写或防重发、冻结条款冲突时先停受影响项，报证据、影响、替代方案并请示。上下文紧张先报告并留交接，禁止静默压缩。契约变更循包计划 §六书面审批，未经授权不改基线。

## 二、会话安排

| 包 | 硬前置 | 交付与职责排除 | 离场验证 | 状态 |
|---|---|---|---|---|
| Plan | S1、S2 交接 | 本设计与专项验收要求，不编码 | 逐符号与清单对账、双审、用户审批和冻结 | 已完成，双 PASS、用户批准并冻结 |
| E1 | Plan 冻结 | 共享生命周期、快照、实体边界，不实现业务路由 | 首次并发、关闭、故障重连、读档隔离与升级绑定 | 已完成，第十五轮双 PASS |
| E2 | E1 | A 同步、战术、当前阻塞与占领，不执行清障 | 对照图文、0/1/16/17 目标、逐类阻塞 | 已完成，三段异构验收 PASS |
| E3 | E1 | 通用写确认与故障归一，不铺领域路由 | 四种底层结果、两阶段故障及零重放计数 | 已完成，三段异构验收 PASS |
| E4 | E2、E3 | 26 路写参数与领域回执、升级衔接，不结束回合 | 逐入口成功、错类、歧义、结算不明 | 已完成，四段双路联合异构验收 PASS |
| E5 | E2、E3、E4 | 结束与续等、外交补读，不代答 | 四态、并发重入、真实超时与未决隔离 | 已完成，四段异构验收 PASS |
| E6 | E1、E2 | 双角色目录与原生只读调用，不接写核销 | 25 项规格逐名比对、拒绝越权、状态投影 | 已完成，五段独立异构验收 PASS |
| E7 | E4、E5、E6 | 局部图、询价、公开工厂与惰性导出，不接编排工具 | 十方法反射、图像引用、恶意询价及共享实例 | 已完成，七段独立异构验收 PASS |
| T1 | E1 至 E7 | 补齐离线契约、故障和反例矩阵，不以桩替代实机协议 | 逐条关联测试节点和调用轨迹，缺口退回责任包 | 已完成，九子段验收 PASS（含 E1/E2/E3 脱敏闭环） |
| T2 | T1 | 真实双模式 MOCK、runner 完整登记与清理，不接 LIVE | 两进程证据、严格模式和正负筛选 | 已完成，五段异构验收 PASS 与离场全量门禁通过 |
| V1 | T1、T2 通过 | 唯一 S3 全量验收、双审、结论及交接，不代签 S4/S5 | 专项全量与历史审计，双 PASS 后回写 | 已完成，R2 双路联合独立终审 PASS（Codex gpt-6.3-astra + Claude Opus 5.5） |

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

2026-12-14，E1 实现待审。任务指定 Codex / GPT-6.3-Astra medium。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，初始 git status --short 为空。Windows，仓库 .venv Python 3.14.6。任务进度输入 SHA-256 为 `F8AB953415826DDBEF2DAAE4C8F5A6F929A51CAD10C0D2ADFB9513943C0227A3`，专项验收与 Plan 冻结哈希一致，default_turn45_ambush.json 为 `5C2908A95A0388E90992A72A0DFFF151789D438A784E5114B8CD33B8EF082EB5`。

工作树输出 SHA-256 如下，源码相对 src/civ5_agent_console/orchestrator/game_adapter，本台账不自哈希。

| 文件 | SHA-256 |
|---|---|
| layer2_state.py | B7C1B97D432CD3F91F0075FDD4F48D1024814ED14C91973064B55A71B2E94918 |
| layer2_snapshots.py | 1550E7CFD69FD391F7C0AEDBFE6B322A9EB9ADFC0C288D42D7819A1640CF812C |
| layer2_entities.py | 84264D294E848BDD69FB38DF6F93112018E9CBE1FEB525027DDB5BA68AAA77E6 |
| tests/m4/game_adapter/test_layer2_shared.py | E434D07340853699216FA4EB6507A0BFF8EEF0C549494DC5D908A6DE51839C70 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

证据在 `%LOCALAPPDATA%\Temp\<目录>\log.txt`，每轮独立 TEMP、TMP。前两轮 pytest 路径转义异常，仓内缓存移存见下文，后续 basetemp 和缓存均独立置于临时目录。先运行 `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all -k layer2`，再运行 `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m4/game_adapter`。

| 命令与轮次 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner 1 | 2，路径误替换装饰器导致收集失败，已修复 | cab-e1-runner1-7be23d0e | BD34E0E29DBA99327DCD9C09C46AB578668A886F22AC1BDC5F6C9DC428BE83D5 |
| runner 2 | 1，PYTEST_ADDOPTS 反斜杠被转义，17 个夹具错误，改用正斜杠 | cab-e1-runner2-d8f9ed93 | E808E05D138936DFFC9E145A2FA94FD4F0A867E96A38190F57DE394027A53F16 |
| runner 3 | 0，17 passed, 1004 deselected in 3.94s | cab-e1-runner3-5cab6c75 | 51F168D7FFB0A229E28DE4A1C16ACDC91A1549EB0E98475436BFE89904931C07 |
| runner 4 | 0，补重建与落图竞争后 19 passed, 1004 deselected in 4.15s | cab-e1-runner4-575140c1 | 741040D52A8C8C4F95F35719D6B9EF7375A172D4E4A70A2E541447C4AF8D551F |
| pytest 全量 | 0，1023 passed in 58.64s | cab-e1-full1-eccfb35a | 0A85432C1CA66323D281E570EA95546DF4C6A2578B23D74245FA07E09645A0A1 |

节点均在 test_layer2_shared.py，前缀 test_layer2_。first_calls_and_fault_rebuild 使用真实 Owner 与内存传输，两代各 8 个首调响应按 tag 匹配，每代仅启动一次，断开后无追加请求。close_drain、rebuild_requires_sync 验证关闭拒新、取消等待者和重新同步。load_waits_for_image、load_isolation 验证落图串行、读档一次、取消及异常载荷屏蔽、排队请求拦截与同号旧收尾失效。entities、upgrade、upgrade_conflict 验证五类、同号歧义、同局继承、回合收敛、补读至多一次及零任务重放。

E2 直接委托 AdapterState.synchronize，其他复合操作在最外层进入 operation，内部使用 require_cache 和 resolve_target。E3 成功或结果不明调用 invalidate。E4 在同一操作内先 prepare_upgrade，确认成功后 record_confirmed_upgrade。E5 用 require_turn 返回的完整 TurnIdentity 区分不同分支，推进时 invalidate(turn_advanced=True)。回放需调用方传独立 game_id_override，外层重建前仍须对账。E7 将 AdapterState 作为短码端口，共用 SnapshotOperations，禁止直接暴露内部 resolver。E1 离线证据与既有 S1/S2 集成回归不替代 T2 的双模式实证。旧 data/runtime/46a1906340/pytest-of-Chen 读取风险留 V1，未改权限，未作全仓签收。

#### E1 首轮修复，待复审

2026-12-15，任务指定 Codex / GPT-6.3-Astra medium。首轮 [Codex REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af2950536-92c3-4cfa-bb8e-782ba061ec1b%3Adelegate-task%3A11598847-3a6c-498e-83de-77234996b36f) 与 [CodeBuddy REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af2950536-92c3-4cfa-bb8e-782ba061ec1b%3Adelegate-task%3Af59ff5b5-6f88-416f-a3a5-c3d466652166)。输入沿用上表工作树及 HEAD，台账输入 SHA-256 为 BFD8D8311DC19CF0E6E506A1323ED5AD57F21B69C60A78781297308A5BCF94DC。

| 来源 | 修复 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 1 | 已同步局标识独立于收尾资格，换局时拦截旧请求 | queued_after_advance |
| Codex 2 | 关闭超时后继续拒新，显式重入共用新回收任务 | close_timeout_retry |
| Codex 3 | 补读前检查已有单位生命、编号与兵种，死亡证据禁止覆盖 | dead_upgrade_no_reread |
| Codex 4 | 严格校验原始协议载荷及路径，绝对路径完整匹配，相对路径核对全部末尾分量 | load_raw |
| CodeBuddy | 空白标签发令前拒绝，原始会话改为私有，故障后撤销缓存与收尾并封闭实例 | blank_tag、fault_latched |

E2 至 E7 通过同一 Task 的 operation 内 state.call_tool 单次调用，感知也走该入口。不得直接重连底层会话。相对快照路径的服务端根目录与符号链接归属由 M2 核验。首轮 runner 1、2 在仓根生成的 `UsersChenAppDataLocalTempcab-e1-runner1-7be23d0e` 和 `UsersChenAppDataLocalTempcab-e1-runner2-d8f9ed93` 已核对绝对路径、无重解析点及仅含 pytest 缓存，原沙箱身份移至 `%LOCALAPPDATA%\Temp\cab-e1-preserved-335960e0` 原名保留，未改 ACL。

本轮同路径输出 SHA-256，runner 登记未变。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | CC1F99B8489CC9AB53657F302623AD3AA39CFBC28D749EB9B1D9954E43899BD2 |
| layer2_snapshots.py | 4FF684AF8B7159BE767BA7FB39EE6C5EC4FF1D689DE8EBADF4F8B56E7AF83559 |
| layer2_state.py | 181A4BE5E2835481EE1C89CE06D3683ACC62F169A775D10AB627E20CC83355EF |
| test_layer2_shared.py | 1717F4467AAA7E3CACFC8D6D5D70607B96396857E0652D30EBA556432E43A28E |

沿用上述两条命令与日志路径，未签收。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 1，1 failed, 33 passed，升级缺证测试在操作外被拦截，已改为持锁并保留一次补读断言 | cab-e1-strict-50733729 | 9A240FC520820DFF9A37F3123F74DF18FA8654CB08104852FCECAB5AB66AE2D4 |
| runner | 0，34 passed, 1004 deselected in 4.48s | cab-e1-strict-bbfcd63a | 10D128E3E9197A797D11DC807A624ED5261D7D01ABE00C8795474CD2745183B4 |
| pytest 全量 | 0，1038 passed in 55.10s | cab-e1-full-b60bd43a | 169B4AA80CDF5DAF46E22B1567DE6583E11DA02CC61DFC7777FD70793157E210 |

#### E1 二审整改，待复审

2026-12-15，任务指定 Codex / GPT-6.3-Astra high。[Codex 二审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af2950536-92c3-4cfa-bb8e-782ba061ec1b%3Adelegate-task%3Aaf9daab4-3d6b-4af1-b820-7f73a424a3b1) 与 [CodeBuddy 二审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af2950536-92c3-4cfa-bb8e-782ba061ec1b%3Adelegate-task%3A04d11caf-694b-4216-9c50-37d4bbe699c9)。据二审交接，CodeBuddy 首次复跑因临时目录路径错误出现 34 项 setup error，已清理，随后严格筛选三次各 34 项通过、全量 1038 项通过。上述旧票作废，本轮待重新验收。输入 HEAD 沿用 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `714F25589EFA1D9CE1ED3A977C8BFB8E48D0859EAFF10ADBE13279FDEC97CD85`。

| 来源 | 修复及核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 1 | 同步入场即遮蔽旧索引，失败或取消在解锁前切换分支。A 到 B 状态已返回、概览中断时，排队保存零下行，重新同步 B 后可发起新保存 | failed_sync_queue |
| Codex 2 | 确认回执和补读概览分别严格校验原始字典、工具来源和模型一致性，拒绝布尔等伪编号。冲突后重新同步，1 号获 U2，未继承 7 号的 U1 | upgrade_raw、upgrade、upgrade_conflict、dead_upgrade_no_reread |
| Codex 3 | 故障、故障锁定及操作外拒绝均保留工具名和调用方确认位，零下行 | early_fault_confirmation |
| Codex 4 | 按服务端 Windows 或 POSIX 语法仅对绝对请求折叠路径分量，再比较完整路径。相对路径含 `..`、响应含 `..` 或串档均拒绝 | load_raw |
| CodeBuddy 建议 | 写入绑定或补读之前检查同一 Task 的操作归属，锁外完整与缺证回执均保留 OUTSIDE_OPERATION 和确认位 | upgrade_outside_operation |

E4 在同一 operation 内调用 `record_confirmed_upgrade(state, source, reply)`，须传递确认阶段的完整 `McpToolCallOutcome[UnitMissionResultDTO]`，不可从已转换 DTO 重造原始证据。核对 M2 的 `server._serialize_dto` 使用 `model_dump(mode="json")`，MOCK 升级返回同号单位。离线用例覆盖完整与省略未设置字段的回执、同号、换号和一次补读。同步失败时即便仍在同局也保守撤销排队资格，保留注册表编号。绝对路径仅做词法核对，不访问客户端文件系统，符号链接与允许根目录仍由 M2 校验。

本轮仅改三个 Layer 2 模块、共享测试和本台账，runner 沿用原工作树。五项输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 5D6469C616CCBFD7D9F09A46BACB5D0DC7677A1B8E0D5A59D72E24C21F1A7326 |
| layer2_snapshots.py | 7378AA80BB8A775DA151248AC5247B2C33605DB700A6D78055B3F52AA0253898 |
| layer2_state.py | CA0C7CD77D1056AAF8ABB174D00AADC0FB6CF1632A892E4E6F5649712B98FABF |
| tests/m4/game_adapter/test_layer2_shared.py | 4355A37FFD3FC226B5122B4A31A02352389CC1E1F0F9EA4AE8F1D4BB650B0B5E |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 两条命令，日志路径为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。每轮独立设置 TEMP、TMP、pytest basetemp 及缓存，均为正斜杠绝对路径。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，71 passed, 1004 deselected in 8.70s | cab-e1-r2-strict-d3f272e3 | 2364FD7E1E07AD52CAC4AD6974E918DFC81C164D0336C74BBAD87E88F4265DE9 |
| pytest 全量 | 0，1075 passed in 51.25s | cab-e1-r2-full-dc2cd0e9 | 059488597CAD3505689A498E98D3623B75CA145DD674BA36D89CE7CB60419C35 |

#### E1 三审整改，待复审

2026-12-15，[Codex 三审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A23a96321-8505-424c-82f9-90ff2a744016%3Adelegate-task%3Aee378311-1f51-4508-bd8d-2c08efac4740) 与 [CodeBuddy 三审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A23a96321-8505-424c-82f9-90ff2a744016%3Adelegate-task%3A0c2d3aed-3725-459a-aa1b-9ab9030b2e21)。据三审交接，CodeBuddy 独立严格筛选 71 项通过，全量首轮遇既有 S1 的 `process_tree_pids` 问题，疑似 PID 复用误报，单测复跑及全量 1075 项复跑通过，原因未证实，留 V1 观察。上述旧票失效，本轮待重新验收。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `4F66F9BB770590D12E6AA9F0D03E6B75D9C7F133610B168E3F8D0BAB5B46396D`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 1 | 同号和换号升级仅在候选副本预检，首次观察必须匹配。原 7 号 WARRIOR 确认升级为 10 号 SWORDSMAN 后，若重读为 ARCHER 则拒绝落图和发布，永久表仍为旧编号，仅允许只读重试。覆盖同回合重扫、旧号重现、失败、取消、换局、读档及跨回合首读 | upgrade_first_observation、upgrade_old_reappears、upgrade_delayed_observation、upgrade_branch、upgrade、upgrade_conflict |
| Codex 2 | `close_timeout_sec` 约束每个等待者的总等待时间，超时仍拒新，后台保留唯一回收任务并接收异常。落图持锁、超时 0.05 秒时，两个外部等待者均在 0.5 秒内收到故障，第三个取消不影响回收。释放后自动关闭一次，显式重入可续收 | close_blocked_image、close_drain、close_timeout_retry |
| Codex 3 | 对照 M2 的 `OfflineCiv5Sandbox.get_turn_overview` 及序列化结果，要求原始概览显式给出回合、玩家编号和文明名。拒绝缺失、布尔及负编号和空白文明名，允许真实 0 号玩家 | load_raw、upgrade_branch |

E4 继续传完整确认回执。S2 公开的 `record_unit_upgrade` 会立即修改注册表，Layer 2 因此通过感知子类复用 `_fork` 的候选副本及 `_picture` 的落图前检查点。未修改 S2，未直接写入解析器私有状态，后续 S2 变更须回归这两个内部方法的调用顺序。首次核验缺少目标时保守报故障，普通同步失败保留待核证据，读档结束或成功换局清除。关闭超时仅表示等待到期，持锁操作退出后才能完成后台回收。

仅修改三个 Layer 2 模块、共享测试及本台账。五项输出 SHA-256 如下，runner 沿用已登记版本。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 73A2FB5E78BFD4C858C916C3E89AD34D5AD1DEC5658D92A56B0AC5221933E5E4 |
| layer2_snapshots.py | 62AC84F25FF6DD41BC6BC3E01E6CCA1808BB4D9EED953F4816A24A9741FA8F20 |
| layer2_state.py | C4049C1ABF8E9736C222B1B1982F8277E072D40C31206D615D0D204945C846C6 |
| tests/m4/game_adapter/test_layer2_shared.py | 7E4FEE6D18518FA8082C3EA0F76E6538F660951945EC4B617CC057784CA5AB04 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 的严格筛选和目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 与缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，95 passed, 1004 deselected in 11.67s | cab-e1-r3-strict-59606218 | 6DB7EC20C66E454381B2018B42DB719B309B36008285A6507152818E38AB7A7D |
| pytest 全量 | 0，1099 passed in 53.53s | cab-e1-r3-full-85318760 | FC0987FD1F36FDA50C827A507F65CA1314DB675A083B6C7F80EDA2E0715FADB0 |

#### E1 四审整改，待复审

2026-12-15，[Codex 四审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A78a57c65-297d-4fa7-b94e-422f3f7ede99%3Adelegate-task%3A7cc9f54d-f575-4b8e-ada8-2edac55debe3) 与 [CodeBuddy 四审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A78a57c65-297d-4fa7-b94e-422f3f7ede99%3Adelegate-task%3A5bb9f7e1-fb1d-47a0-8e5f-a3d29623616e)。据四审交接，CodeBuddy 已逐项核实严格筛选 95 项、静态审计 9 项及目录全量 1099 项通过。旧票作废，整改后待重新验收。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `CBDA209761B7823FD82C53F549B2340611CCCA6413736E38CA9D3D3F3C4991F3`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 四审 | 7 号 WARRIOR 确认升级至 10 号 SWORDSMAN，地块只有新号，但概览仍有存活旧号，或概览中 10 号为异坐标 ARCHER。先核对未裁剪概览与全部可见地块，拒绝两种冲突，返回 UPGRADE_EVIDENCE_CONFLICT 且 confirmation_sent=True、不可重试。重复读取冲突不新增资产，永久表保持原值，缓存和索引不可见，零任务重发 | upgrade_uncropped 的 old_alive、other_type_off_tile |
| 相邻反例 | 首次继承要求概览与地块各有唯一同格存活目标，核验归属、编号、兵种与原始类型。拒绝单侧缺失、重复、假编号、异坐标、同号及跨回合首次核验冲突。纠正证据后仅用原只读调用恢复 | upgrade_uncropped、upgrade_first_observation、upgrade_delayed_observation |
| 分页与兼容 | 保留跨页重复记录，跳过雾中单位。完整叠栈与主编号不重复计数，旧版仅提供主编号时从同格概览核对兵种。已核验后允许双方均无目标。核对失败和恢复调用轨迹，无新增请求 | upgrade_page_evidence |

本次在 Layer 2 的 `call_tool` 截取完整同步已有回包，仅为待核或同回合已核升级收集临时证据。同步退出时清除该次概览和地块证据，未成功的绑定仍待只读核对。保留三审的候选表和落图前检查，未修改 S2。仅变更 `layer2_state.py`、共享测试和本台账。五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 73A2FB5E78BFD4C858C916C3E89AD34D5AD1DEC5658D92A56B0AC5221933E5E4 |
| layer2_snapshots.py | 62AC84F25FF6DD41BC6BC3E01E6CCA1808BB4D9EED953F4816A24A9741FA8F20 |
| layer2_state.py | F1C0E0071737683D0A7E0FECEC64CF69BFA5D77DF32A7B66F14A5006218FBDF6 |
| tests/m4/game_adapter/test_layer2_shared.py | CD3F0506B8E661A7F5BACC1A9110C92B40D032860ABBFA27E914993090C1C3C1 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，113 passed, 1004 deselected in 15.06s | cab-e1-r4-strict-06d15dd3 | 45DDD0462EA541F2ABB97F6B052632E1725A90F31AA378FC0481CCD246F22433 |
| pytest 全量 | 0，1117 passed in 58.28s | cab-e1-r4-full-06ae68fe | 9225FFA500F6AEC50135372529418D11E4F2623A9714F5B5D84C6C26735D2F1B |

#### E1 五审整改，待复审

2026-12-15，[Codex 五审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A31e30b8f-a926-4db7-9c86-f1ca5a78b6e3%3Adelegate-task%3Aebabd670-d66c-471c-9e8e-2426299a8c01) 与 [CodeBuddy 五审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A31e30b8f-a926-4db7-9c86-f1ca5a78b6e3%3Adelegate-task%3Ac5404246-1e6e-49c7-9567-931b78e95407)。据五审交接，CodeBuddy 核验严格筛选 113 项、静态审计 9 项及目录全量 1117 项通过。旧票作废，整改后待重新验收。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `6690D5511DC5123AF32F60D9EBDC9D656C791577BC19B9FE4CA7003572D69C02`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 五审 | 同回合 7 号 WARRIOR 换号 10 SWORDSMAN 并同步，继续换号 11 LONGSWORDSMAN。原始概览异格复现存活 7 号或可见地块复现 7 号时，连续两次只读核验均报 UPGRADE_EVIDENCE_CONFLICT，确认位为真，禁止重发。资产保持两张，原注册表未改，缓存与索引不可见。纠正证据后按原请求序列恢复 U1 | upgrade_chain 的 False-7-overview 与 False-7-tile |
| 长链及独立链 | 同回合按完整实体键分别核验当前目标和全部退役号。换号、同号混合长链逐一重现 7、10、11 号，已成功同步后重扫仍检查。独立链交替升级不互相覆盖，敌方 2:7 不误伤我方升级 | upgrade_chain、upgrade_independent_chains |
| 分支边界 | 已确认的历史仅在同局同回合有效。切局、读档、跨回合不沿用旧核验记录，最近一次待核升级跨回合首次读取仍验证 | upgrade_chain_boundary、upgrade_delayed_observation、upgrade_uncropped |

本轮仅变更 `layer2_state.py`、共享测试和本台账。保留每段已核验绑定，成功同步才更新历史。失败时保留待核回执供只读恢复，未增加下行请求。五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 73A2FB5E78BFD4C858C916C3E89AD34D5AD1DEC5658D92A56B0AC5221933E5E4 |
| layer2_snapshots.py | 62AC84F25FF6DD41BC6BC3E01E6CCA1808BB4D9EED953F4816A24A9741FA8F20 |
| layer2_state.py | C293D95D57F1C0EBAC36D9890121F450201D2FC15BF89F2B2E697BD583C04799 |
| tests/m4/game_adapter/test_layer2_shared.py | 9382D7FC96A3F37F8528C66FE79B9E73B84DA8EBEE1889C9B966F8618E274F57 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，125 passed, 1004 deselected in 19.02s | cab-e1-r5-strict-fe997623 | 39CCBA6CB20573A3A0E3D7ECCC5D6D291F95BB3E99B4F208857E11CD27868634 |
| pytest 全量 | 0，1129 passed in 64.86s | cab-e1-r5-full-ccc9ebbd | D38D2E29EE0DE062C4775F0D724D7D65957CB504BF4834A046962ACF91AF9FA5 |

#### E1 六审整改，待复审

2026-12-15，[Codex 六审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A31e30b8f-a926-4db7-9c86-f1ca5a78b6e3%3Adelegate-task%3A431f87a1-5614-4173-9525-a1ba24e68883) 与 [CodeBuddy 六审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A31e30b8f-a926-4db7-9c86-f1ca5a78b6e3%3Adelegate-task%3A9fefd0d4-46e9-40b9-90fd-1ac21b87eadc)。据六审交接，CodeBuddy 核验严格筛选 125 项、静态审计 9 项及目录全量 1129 项通过。旧票作废，整改后待重新验收。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `B7C8AE3051DC1DED18B49FC1674B442729811C43533CD414DFACD733A74C240B`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 1 | 每段升级单独保存二次确认位，操作归属、回执、补读、登记与观察冲突均沿用实际值。混合链中退役号归属淘汰该号的操作，目标冲突归属产生当前目标的操作，同号及独立单位分别核对。普通同步读取故障保留原故障码和确认位 | upgrade_confirmation_required、upgrade_reread_fault、upgrade_segment_confirmation、upgrade_conflict、upgrade_raw、upgrade_outside_operation |
| Codex 2 | 同步完成才发布原始概览和可见友军事实，感知失效时一并撤销。发令前核对所属、编号、同格、兵种、唯一性和存活状态。概览 7 号 ARCHER 与地块 WARRIOR 矛盾时拒绝升级。覆盖缺项、重复、宽松转换、旧版主编号、叠栈与其他可核验单位，发令前零额外下行 | upgrade_source_evidence、upgrade_uncropped、upgrade_page_evidence |

E4 接线以本轮为准。在同一 operation 内先 `prepare_upgrade`，成功结算后调用 `record_confirmed_upgrade(state, source, reply, confirmation_sent=sent)`。reply 为完整成功回包，sent 为必传布尔关键字，首发直接成功传 False，实际发出二次确认传 True。升级证据冲突均不可重复提交。若整份原始证据缺失而无法定位单个单位，优先归属本次待核操作，否则取最后一个需核对的目标。未涉及升级时，缺证只拒绝依赖该证据的升级准备。普通同步失败或取消不发布新证据。

本轮仅变更 `layer2_state.py`、`layer2_entities.py`、共享测试和本台账。五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 9EF834D6C321665B157620DCD33DAD919537DF6D5404EBDE093E635DCD32E981 |
| layer2_snapshots.py | 62AC84F25FF6DD41BC6BC3E01E6CCA1808BB4D9EED953F4816A24A9741FA8F20 |
| layer2_state.py | 03092AE2DC9C6397809193A74B74CF8FC7AF27804CAF9F84084F6BA4E369F52B |
| tests/m4/game_adapter/test_layer2_shared.py | 65AC674FB507EAD3D7C3F97F4D23135084005BB966AD5BF4AD239F9293900F85 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner 1 | 1，175 passed，1 failed，missing_owner 恢复时城邦夹具仍指向 0 号玩家，已修正恢复逻辑 | cab-e1-r6-strict-235d6a90 | 4729FDCF6C6A434063FE00CF75C6800AF6C6035FA50512609C1C2A3A6C64BDDC |
| runner 2 | 0，静态阶段 9 项通过，176 passed, 1004 deselected in 29.64s | cab-e1-r6-strict-d526c1e2 | CECC42B13B957EB2069F249ADAF50781E75765C54A70E16A175B749208077EF2 |
| pytest 全量 | 0，1180 passed in 84.96s | cab-e1-r6-full-0eb2e203 | 81DF5B3DFE32927F45475FEFE8FAF389F365B6E332ABD25A60C8354D5D047C76 |

#### E1 七审整改，待复审

2026-12-15，[Codex 七审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A31e30b8f-a926-4db7-9c86-f1ca5a78b6e3%3Adelegate-task%3A3ed8bccc-c519-4859-a143-fc25523e8ad5) 与 [CodeBuddy 七审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A31e30b8f-a926-4db7-9c86-f1ca5a78b6e3%3Adelegate-task%3A481a4c23-45ca-4b42-ba16-523a30b2680e)。本轮已整改，待两路重新验收。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `EF564014684CF517C4BA14D1119A53F11F2BCCFE91C0C52D00F4EEC49D940D87`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| 两路共同意见 | 7→10、20→21 分别同步后，10 同号升级。概览原始载荷缺失或缺 active_player_id 时，有待核段优先归属该段，已完成同步则逆序查找同局同回合最近确认段。确认位正反组合均不再使用 21 号的确认位。冲突保留原表、屏蔽索引，修正后只读恢复 | upgrade_missing_chronology |
| Codex 局部隔离 | 同页有 7、20 两单位，20 号原始主编号为字符串而叠栈为整数时，7 号可准备升级，20 号拒绝。覆盖概览、坐标、叠栈、同格、旧版主编号。坏单位涉及待核、已核或退役号时保留对应升级段的确认位，无关坏单位不连带拦截健康目标 | upgrade_isolate_source、upgrade_isolate_segment |

整份缺证的归属以本轮为准，独立于目标字典的键顺序。可定位异常只标记涉及的编号，原始值与模型指向不同编号时两者均隔离。宽松转换仅用于拒绝，不能证明升级合法。无法定位或整份结构损坏时仍停用该份证据。E4 沿用六审必传确认位要求。本轮仅变更 `layer2_state.py`、共享测试和本台账。五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 9EF834D6C321665B157620DCD33DAD919537DF6D5404EBDE093E635DCD32E981 |
| layer2_snapshots.py | 62AC84F25FF6DD41BC6BC3E01E6CCA1808BB4D9EED953F4816A24A9741FA8F20 |
| layer2_state.py | 27846199B9AF14802AE60E31CF6264039C8A81DCB9EEBCE78471AC56F714010D |
| tests/m4/game_adapter/test_layer2_shared.py | FEE0C976194F1E7F9FA0007D3EF3224C357FDA29442B5A0AE01F2728AB2CD451 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，206 passed, 1004 deselected in 36.22s | cab-e1-r7-strict-d7a92be4 | 16EE18F481D5EFA113EAB974A1AF43A1EE778CD6EDE9F8BC4286819C003C5C13 |
| pytest 全量 | 0，1210 passed in 92.26s | cab-e1-r7-full-4eb60058 | E4E25B9FEC5D5A4D575915CB320C4FFBC4D43666F294530F859A7F621F29C19C |

#### E1 八审整改，待复审

2026-12-15，[Codex 八审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A25f56dfd-93d1-4b5d-b21b-18b129dd21d5%3Adelegate-task%3A0b0f8e31-7373-4845-83f1-995e8f1fe492) 与 [CodeBuddy 八审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A25f56dfd-93d1-4b5d-b21b-18b129dd21d5%3Adelegate-task%3A77072ef3-44aa-4fef-a8f7-e824f0cfe450)。旧票作废，本轮已整改，待两路重新验收。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `2E032B605B06D070018F51569AF0822E9ACFF547876686EF4728873B0D51ED03`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 1 | 7 号 U1 升级为 10 号但回执缺 unit_after 时，补读沿用同步的逐单位原始概览核验。20 号 hp=True 或原始回包与模型不符只隔离 20 号。唯一健康 10 号仍继承 U1，修正后只读同步保持 20 号 U2 | upgrade_reread_isolation 的 other_bad_hp、other_mismatch、old_dead_other_bad |
| Codex 2 | 补读与同步共用退役号规则。7 号仍在概览但 hp 为可信整数 0 时允许继承，旧号仍存活、布尔伪死亡或原始与模型冲突时拒绝 | upgrade_reread_isolation 的 old_dead、old_live、old_bool、old_mismatch |
| 相邻反例 | 覆盖同号、仅有 unit_after、目标类型异常、死亡、重复及模型不符。两种确认位均核对补读参数，冲突保留实际确认位并禁止重试写。每个缺证用例只补读一次，回到完整同步时无任务重放，证据可信才继承 | upgrade_reread_isolation、upgrade_raw、upgrade_reread_fault |

补读使用独立的单次概览证据，不替换已发布感知。回执冲突不登记绑定，后续完整同步不猜测关联。E4 沿用六审必传确认位要求。本轮变更 `layer2_entities.py`、`layer2_state.py`、共享测试和本台账。五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 166AEA3DEE8A091ADB4218D83703248669DCBE5024D0C0697992A19FC7F8F95C |
| layer2_snapshots.py | 62AC84F25FF6DD41BC6BC3E01E6CCA1808BB4D9EED953F4816A24A9741FA8F20 |
| layer2_state.py | 04361C8124FBA30839AA5227E5D0BA6F3AD52A00DE8864F38E51C1AC953C19AC |
| tests/m4/game_adapter/test_layer2_shared.py | 71A51F8345DE549FB80C194B8A77646786BBD29CE15489442E57EF9680539835 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，232 passed, 1004 deselected in 42.35s | cab-e1-r8-strict-b70fc374 | 7249529EFE789A0AA09F886C4D701CC7154E73C5ACA6F2CD0FAB816C67C61531 |
| pytest 全量 | 0，1236 passed in 96.56s | cab-e1-r8-full-4adaba7d | 8DC41A2358C5BDEAFC825F55F75F813EFA3F0BAA12E0F18FF17EDC0531D40BB1 |

#### E1 九审整改，待复审

2026-12-15，[Codex 九审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A25f56dfd-93d1-4b5d-b21b-18b129dd21d5%3Adelegate-task%3A063cf8cb-c9da-4cbb-bb32-bfe74e34e254) 与 [CodeBuddy 九审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A25f56dfd-93d1-4b5d-b21b-18b129dd21d5%3Adelegate-task%3Ab5f7e871-a6d9-4828-803d-bacc9546941f)。据九审交接，CodeBuddy 首次路径参数错误，随后独立复跑严格筛选 232 项、静态审计 9 项与目录全量 1236 项通过。补读故障码归一留 V1 观察。旧票作废，本轮待两路复审。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `7757DC20D6B693F71778DE7EFB4782AEB9028AF2180B5CE79C924982349AF338`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 1 | 原始地图页头 has_more=True、total_pages=2 与模型 False、1 错配时拒绝发布。剔除 tiles 后严格校验原始页头和模型，要求显式分页字段，核对成功才允许判定末页，页码和总数算术仍由 S2 验证。覆盖同源正常单页、多页、缺项与宽松转换 | upgrade_page_header、upgrade_page_evidence、upgrade |
| Codex 2 | 原始概览 [30,10,20] 与模型 [10,20] 只隔离 30。概览与可见友军叠栈按可信编号分别分组，保留每侧数量。覆盖单侧插删、重排、重复、目标缺失、退役号和无法定位的记录。健康 10 号继承 U1，相关冲突保留真实确认位，原表未改，禁止重发 | upgrade_grouped_wire、upgrade_isolate_segment、upgrade_reread_isolation |

上述两条精确错配均由测试人工构造原始载荷与模型差异，正常 M2 同源解包不会产生这些差异。对缺项和宽松转换则从同一载荷构造模型进行核验。保留旧版主编号、迷雾隔离和只读恢复。仅修改 `layer2_state.py`、共享测试及本台账。五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 166AEA3DEE8A091ADB4218D83703248669DCBE5024D0C0697992A19FC7F8F95C |
| layer2_snapshots.py | 62AC84F25FF6DD41BC6BC3E01E6CCA1808BB4D9EED953F4816A24A9741FA8F20 |
| layer2_state.py | BF844233D8B3E960F171F78C2686A1DEB11C22201C3836C4D821EF5FE5F63EDC |
| tests/m4/game_adapter/test_layer2_shared.py | FE82730A89C354D235C50473A386E1B5556C5B41BAA5A8AAE74DFB61B2A04B42 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，282 passed, 1004 deselected in 51.28s | cab-e1-r9-strict-98d47fce | D62A1AD478711ACC5479C99376119494AD6148FA3A8BECD332CB546626000804 |
| pytest 全量 | 0，1286 passed in 106.23s | cab-e1-r9-full-c4f01832 | FF0ABD61A14D0C80F3131C5EA9DAEEC76B7BA9E1AA465C09962FB2AE8FF9C42B |

#### E1 十审整改，待复审

2026-12-15，[Codex 十审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A4ae4974f-7566-4544-8cc5-4399c928acbc%3Adelegate-task%3A02b4c1e7-e54d-44a3-9edc-4ccfb588ead6) 与 [CodeBuddy 十审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A4ae4974f-7566-4544-8cc5-4399c928acbc%3Adelegate-task%3A3700f292-810e-43aa-8ccb-21efa91654db)。据十审交接，CodeBuddy 独立复跑严格筛选 282 项、静态审计 9 项与目录全量 1286 项通过。旧票作废，整改后待两路重新复审。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `BC50BF1CD2FBEC378BDAFF51CE243CEF9B79EDF312D098F4CC4ED90B17E0BF98`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 十审 | 普通 Windows 请求按文件名尾点和尾空格折叠后比较，中间目录仅处理单个尾点。绝对路径保留盘符和全部目录，相对路径仍核对完整分量。拒绝目录不同、盘符不同、文件名不同和相对路径逃逸，POSIX、扩展和设备路径不启用新折叠规则 | load_raw |
| M2 兼容 | 使用临时目录中的 default_turn45_ambush.json 副本，真实 stdio MOCK 同一进程依次加载相对和绝对路径末尾加点、相对末尾空格加点及绝对末尾双点加空格。四次均回显规范路径和第 45 回合，逐次捕获原样请求，每次仅一次 load_turn_snapshot | real_mock_windows_paths |

仅调整客户端请求路径的词法核对，原始请求原样下发。服务端仍负责真实路径、允许根目录和文件存在校验。仅修改 `layer2_snapshots.py`、共享测试及本台账。五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 166AEA3DEE8A091ADB4218D83703248669DCBE5024D0C0697992A19FC7F8F95C |
| layer2_snapshots.py | 2BB38B38BD0BD8FA315615A9D08C72658E86F7AEFB6D2521BB291B0D5C9AC34D |
| layer2_state.py | BF844233D8B3E960F171F78C2686A1DEB11C22201C3836C4D821EF5FE5F63EDC |
| tests/m4/game_adapter/test_layer2_shared.py | B3BF2E09C793E7442ED4B66C99E856B424DDFE13F2594AB988C28CE937144113 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，302 passed, 1004 deselected in 53.19s | cab-e1-r10-strict-3e692b4f | 684779CF87E43CD0E478CF34D7E42D3B6BAF149BDEA162FE3079638875924407 |
| pytest 全量 | 0，1306 passed in 106.00s | cab-e1-r10-full-c16f8e3a | 28E8D72CF1539DC811C5141465A43A90BF9C3F2E56AB268301AEEA8500991F5A |

#### E1 十一审整改，待复审

2026-12-15，[Codex 十一审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af45cd380-24c8-4209-b03a-3882fcb18454%3Adelegate-task%3A22fabd5e-b55f-45a6-a2ff-e0a4d956969c) 与 [CodeBuddy 十一审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af45cd380-24c8-4209-b03a-3882fcb18454%3Adelegate-task%3A5b91aba9-b3a7-4e5a-b483-c68d489b3531)。据十一审交接，CodeBuddy 核验严格筛选 302 项、静态审计 9 项与目录全量 1306 项通过。旧票作废，整改后待两路重新复审。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `013F7C7D2CDE90F6AC9B9D18F807879CD0AB59E865F3C7EB96345127B1B2B5FD`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 十一审 | Windows 请求仅含单个根分隔符且无盘符时，要求回显为普通盘符绝对路径，以服务端回显盘符为准，从盘根核对全部分量。拒绝仅后缀相同、异目录、异文件、含 `..`、多重根分隔符及带盘符相对路径。保留 POSIX 大小写和绝对路径规则，不向 UNC、扩展或设备回显借用根 | load_raw |
| 真实 M2 兼容 | 经同一真实 stdio MOCK 进程，加载临时目录中的 default_turn45_ambush.json 副本。将绝对路径去掉盘符，分别保留反斜杠根及改用正斜杠根。两次均返回第 45 回合及相同的规范绝对路径，逐次核验请求原样下发且仅调用一次，同时保留十审四种尾字符回归 | real_mock_windows_paths |

仅修改 `layer2_snapshots.py`、共享测试和本台账。客户端不访问服务端文件系统，服务端仍负责允许根和实际文件校验。五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 166AEA3DEE8A091ADB4218D83703248669DCBE5024D0C0697992A19FC7F8F95C |
| layer2_snapshots.py | 66D0103D81089D11F7ECF5E593304626ACC96A132AC2D4E8DA74C7EE62FBF793 |
| layer2_state.py | BF844233D8B3E960F171F78C2686A1DEB11C22201C3836C4D821EF5FE5F63EDC |
| tests/m4/game_adapter/test_layer2_shared.py | 6904027275FCDBF3FA07FC4BBA3F3628A8B1B888F3F723EECDF7DFE8A86FFF1E |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，317 passed, 1004 deselected in 54.44s | cab-e1-r11-strict-3227b63a | 7C167E098CC310C101532ACBC5EB9B6A300C710F2C771FB4198C23BB29EC6ADF |
| pytest 全量 | 0，1321 passed in 106.43s | cab-e1-r11-full-ca0b6df3 | E4DA2100CB7423088A744D9AD59275FD6EC5E327A096B3F8AA8C1D7933376266 |

#### E1 十二审整改，待复审

2026-12-15，[Codex 十二审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af45cd380-24c8-4209-b03a-3882fcb18454%3Adelegate-task%3A831a2ad9-7eaf-4dfa-97b4-31a4ba400fc2) 与 [CodeBuddy 十二审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af45cd380-24c8-4209-b03a-3882fcb18454%3Adelegate-task%3Ac25eb91d-5c84-42df-95a3-c473fb32ca13)。据十二审交接，CodeBuddy 核验严格筛选 317 项、静态审计 9 项与目录全量 1321 项通过。旧票作废，整改后待两路重新复审。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `653C3DE65AC08393DA5CDEAC88EECCD32A3B11A2B1989C691D80D0A98C546F0C`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 十二审 | 普通路径词法匹配失败后，仅在已验证配置为本地 stdio 时按回显路径逐段查询 Windows 真实 8.3 别名。仓内默认快照的 DEFAUL~1.JSO 相对名和绝对名均匹配，DEFAUL~2.JSO 拒绝。真实 MOCK 加载隔离副本，五种相对、绝对和长短混用路径均回显同一第 45 回合快照，每次一条请求 | real_mock_short_paths |
| 查询边界 | HTTP、UNC、设备、扩展、保留名及 POSIX 路径不查询。无别名或别名不同拒绝，串档和目录不同仍拒绝。保留已有单根和尾字符验证 | short_name_no_probe、short_name_no_guess、real_mock_windows_paths、load_raw |

本轮仅在可信本机 stdio 普通盘符回显的别名核对中读取 Windows 文件元数据。先检查盘符类型、各级重解析点和文件属性，再通过 FindFirstFileW 精确核对不一致分量的备用名。整条路径 GetShortPathNameW 在本机 Documents 祖先目录遇访问拒绝，逐段查询可独立验证实际可访问的文件名。无法证明别名时拒绝，不按前缀推断，不追加 MCP 请求。仅修改 `layer2_snapshots.py`、共享测试和本台账。五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 166AEA3DEE8A091ADB4218D83703248669DCBE5024D0C0697992A19FC7F8F95C |
| layer2_snapshots.py | AA66BD13571FFE205595276EFA7613C1C4E3A30E421776D0291786325B3B86BA |
| layer2_state.py | BF844233D8B3E960F171F78C2686A1DEB11C22201C3836C4D821EF5FE5F63EDC |
| tests/m4/game_adapter/test_layer2_shared.py | 89317C0E73C616B71D00FDFA5F5294C27A5B4E91A48AA8464B543219CBEE39D4 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，326 passed, 1004 deselected in 58.05s | cab-e1-r12-strict-9cfdc6d0 | 746BA62BECA494DA15E00C7E762529667593881F3F310EAEE36F764FA06E4E1A |
| pytest 全量 | 0，1330 passed in 108.39s | cab-e1-r12-full-cd50a10e | 212E09EBE5D72F25C99881ADA9F7F8FFD91B4528014BA11FE65C97FCC88542BB |

#### E1 十三审整改，待复审

2026-12-15，[Codex 十三审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af45cd380-24c8-4209-b03a-3882fcb18454%3Adelegate-task%3A8be3497d-d61f-42f2-b33e-fc8d9ce3de96) 与 [CodeBuddy 十三审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af45cd380-24c8-4209-b03a-3882fcb18454%3Adelegate-task%3Ab888ef30-a901-4ad2-a481-11ceec84e62d)。据十三审交接，CodeBuddy 核验严格筛选 326 项、静态审计 9 项与目录全量 1330 项通过。旧票作废，本轮整改待两路重新复审。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `15976F58B50366182F77F4673D6C84F4FBEF32B55A2C2149A9377BF30BD7C232`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 十三审 | Windows 普通路径仅对末尾未命名数据流 `::$DATA` 做大小写不敏感的词法核对。真实 stdio MOCK 使用隔离副本验证相对、绝对和单根请求、大小写变化及后缀尾点空格。四种新增写法均回显同一规范路径和第 45 回合，原始参数不改，每次仅下行一次 | real_mock_windows_paths |
| 相邻反例 | 命名流、单冒号、重复流后缀、文件名与流分隔符之间多余的点或空格、目录分量附流、异目录及异文件均拒绝。保留 POSIX 和扩展路径语义。HTTP、UNC、设备路径附默认流也不探测本地短名 | load_raw、short_name_no_probe |

仅修改 `layer2_snapshots.py`、共享测试和本台账。两份 E1 编译缓存的内嵌源路径均指向本仓本任务新增模块，生成于 2026-12-15 10:39:31，介于十一审测试结束和十二审编辑之间。核对未跟踪、非重解析点和哈希后，仅把这两份文件移存于 `C:/Users/Chen/AppData/Local/Temp/cab-e1-r13-pyc-314d9651`，移存前后 SHA-256 一致，其他缓存未动。

| 缓存 | SHA-256 |
|---|---|
| layer2_snapshots.cpython-314.pyc | 4ED24B6532D8EEB93D6A1DA7E330849AC2C8D7CE707AD2A1BC27308CAF9DC878 |
| layer2_state.cpython-314.pyc | 44CD4B107D377B8175E564D1414499F85D32876958C56E6C873DBE70B5442F04 |

五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 166AEA3DEE8A091ADB4218D83703248669DCBE5024D0C0697992A19FC7F8F95C |
| layer2_snapshots.py | 51B6728C43DC7C30F8B82BD7BF89670FEBDDCDCF373BA0FECC7E09E94F28A4CF |
| layer2_state.py | BF844233D8B3E960F171F78C2686A1DEB11C22201C3836C4D821EF5FE5F63EDC |
| tests/m4/game_adapter/test_layer2_shared.py | 79593E29D027B980A35CF705074B807D084581C43276ACD05E882AFBC057DD47 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，350 passed, 1004 deselected in 58.85s | cab-e1-r13-strict-314d9651 | 9442A4015159BAF10966D51B35CEED57219575096F73D6AB125599FF8FBF63FF |
| pytest 全量 | 0，1354 passed in 109.39s | cab-e1-r13-full-91ad6292 | 5B19064C4057D4B11AC3B6C81F114FEA56E1E510F38A01150DDB5B973ACD9B35 |

#### E1 十四审整改，待复审

2026-12-15，[Codex 十四审 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af45cd380-24c8-4209-b03a-3882fcb18454%3Adelegate-task%3A0e4c8e52-c978-4f88-953f-b09296f745d0) 与 [CodeBuddy 十四审 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af45cd380-24c8-4209-b03a-3882fcb18454%3Adelegate-task%3A403adac8-b130-4e16-a67e-c233c80b3f3b)。据十四审交接，CodeBuddy 核验严格筛选 350 项、静态审计 9 项与目录全量 1354 项通过。旧票作废，本轮整改待两路重新复审。输入 HEAD 为 `1956ad7107585755d2c30ff6b4c8f42800e915da`，台账输入 SHA-256 为 `1F3C5A1FE59352EF7579321422089E3E5B70EB874D71FD4F1229EB39744C3B73`。

| 来源 | 整改与核验 | test_layer2_shared.py 节点，统一前缀 test_layer2_ |
|---|---|---|
| Codex 十四审 | 对 `\\.\` 后接 ASCII 盘符绝对路径的请求，仅与普通盘符回显核对规范全路径。真实 Windows stdio MOCK 加载隔离副本，反斜杠、正斜杠、尾点、默认流和含父目录分量五种请求均回显同一普通路径和第 45 回合，每次原样下行一次，无短名查询 | real_mock_windows_paths |
| 相邻边界 | 新增 20 个参数化用例。拒绝异盘、异目录、异文件、盘符相对路径、非法盘符、命名流、短名猜测、保留名和其他设备名。UNC、扩展路径及 POSIX 回显不能替代普通盘符回显。设备路径成功和失败均不探测本机短名，保留原有 HTTP 与设备回显反例 | device_drive_no_probe、load_raw、short_name_no_probe |

仅修改 `layer2_snapshots.py`、共享测试和本台账。五项工作树输出 SHA-256 如下。

| 文件 | SHA-256 |
|---|---|
| layer2_entities.py | 166AEA3DEE8A091ADB4218D83703248669DCBE5024D0C0697992A19FC7F8F95C |
| layer2_snapshots.py | 607043964C7F56C9459DF593347F15E773DB81BFFC769E88161894428577FD64 |
| layer2_state.py | BF844233D8B3E960F171F78C2686A1DEB11C22201C3836C4D821EF5FE5F63EDC |
| tests/m4/game_adapter/test_layer2_shared.py | 11ED5D603D396895086BFBDF83D8EED49F32E6EB8324D635D5D9BE82B71A9BE4 |
| tests/run_m4pkg1_tests.py | B6796307C391AD0DA8A4F06750084BB0CE563CB91B4418D55035A8F6E347FFA5 |

沿用 E1 严格筛选与目录全量两条命令，分轮独立设置 TEMP、TMP、pytest basetemp 和缓存，日志位置为 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`。未执行上游历史回归或 T2 双模式实证。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| runner | 0，静态阶段 9 项通过，370 passed, 1004 deselected in 60.41s | cab-e1-r14-strict-4cda16f1 | 11F5D2F63603BFDED2BB413C074A8D1B7E40A264F2D03B69D663FDB1F50BDF8C |
| pytest 全量 | 0，1374 passed in 110.40s | cab-e1-r14-full-7204de96 | 5C61E855560A4A070787A2A0E7EA4DAD4F5285F22663B9CC4E58DB610361D2C0 |

#### E1 第十五轮双路签收

2026-12-15，基线 `1956ad7`，签收前台账 SHA-256 为 `5C6BEDF8CE21587B23CAFFF5A24A0ED9FD0378861015B42E0C98403CB873D124`。两路分别核对上表五项完整指纹及两份原始日志，同版通过。签收后仅回填进度和本记录。

- [Codex GPT-6.2-Astra PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ad491e24e-4735-4e9b-9a65-2f15ab1c6404%3Adelegate-task%3Aaa2e9222-f646-4181-85bd-a64259a807b5) 独立复跑真实 stdio MOCK 的五种设备前缀路径，均加载第 45 回合，最终会话关闭。
- [CodeBuddy deepseek-V4.1-Flash PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ad491e24e-4735-4e9b-9a65-2f15ab1c6404%3Adelegate-task%3A88532610-e3db-40fe-aa04-70d116950e0d) 独立复跑静态审计 9 项、严格筛选 370 项和适配器目录 1374 项，全部通过。

双路均核实首次并发、关闭与故障重建、快照隔离、实体解析与升级继承、零重放、变更范围及前十四轮反例，无 E1 阻断。E2、E3 可按依赖启动。E4 登记升级须传完整回包与实际确认位。S2 内部方法 `_fork`、`_picture` 调用顺序变更时须回归升级发布时序。

T2 仍须完成双模式实证。V1 复核既有受限目录、忽略缓存、进程树 PID 复用及补读故障码归一，另做上游历史回归。本次仅签收 E1。

### E2 交接窗口

2026-12-15，E2 已完成实现、三段独立 Codex 异构验收（`gpt-6.2-sol medium`）及离场全量门禁。主调度模型 `Antigravity / gemini-4-neon (medium)`，规划器 `Antigravity / gemini-4-neon (high)`，E2-1/E2-2 主实现 `Antigravity / gemini-4-neon (medium)`，E2-3 集成与定向修复 `Claude_DeepSeek / deepseek-flash[1m]`。输入 HEAD 为 `c76989595d57e8265cb3f9c3fd89f17b001d2fb6`，初始 `git status --short` 为空。台账输入 SHA-256 为 `AF320524970D46D172819DE2F5CD864C81292987DA736FAD3A6476340D72132B`，专项验收与 Plan 冻结哈希一致，`default_turn45_ambush.json` 为 `5C2908A95A0388E90992A72A0DFFF151789D438A784E5114B8CD33B8EF082EB5`。

#### E2 分段签结记录（适配 258K 异构验收窗口）

| 分段 | 交付范围 | 最终异构验收（Codex `gpt-6.2-sol medium`） | 关键核验结论 |
|---|---|---|---|
| E2-1 | `layer2_tactical.py`、`test_layer2_tactical.py`、`run_m4pkg1_tests.py` 登记 | [第 7 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A9dd1a9eb-2fcd-4379-a5c0-37437fa3964a%3Adelegate-task%3Am4-pkg1-s3-e2-1-review-07) | 103 passed，静态 9/9 通过。覆盖同步原样委托、0/1/16/17 批测、迷雾友军/敌军红线、迭代上限防谎报 `__len__`、显式栈纯 JSON 校验（独立布尔栈帧、全 `is` 判断、深度上限、无不受信任 `__name__` 读取）及模型比较异常隔离。 |
| E2-2 | `layer2_blockers.py`、`test_layer2_blockers.py`、`run_m4pkg1_tests.py` 登记 | [第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A44b10e58-7b53-4694-b751-6b20322890b8%3Adelegate-task%3Am4-pkg1-s3-e2-2-review-02) | 118 passed，静态 9/9 通过。覆盖 Lua 24 类枚举 100% 逐项对账、逐样本阻塞、待决占领共存/去重/`stale` 单次重查、`get_turn_overview` 单次补查与矛盾故障、未知阻塞上提、故障详情安全归一化及全程零写。 |
| E2-3 | `test_layer2_e2_integration.py`、`run_m4pkg1_tests.py` 登记 | [第 4 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A84ccc1e8-afce-425e-97df-ce27c452e8d8%3Adelegate-task%3Am4-pkg1-s3-e2-3-review-04) | 正筛选 223 passed（含 2 项真实 stdio MOCK 用例），负筛选 `--filter __s3_nonexistent_case__` 退出码 1（预期）。覆盖对照图文（PNG 魔数/PIL/短码与血量）、固定坐标 1/16 目标逐字段比对、派生快照直启零写轨迹（含关闭全过程）与 `finally` 进程树退出兜底。 |

#### E2 工作树输出 SHA-256（源码相对 `src/civ5_agent_console/orchestrator/game_adapter`，本台账不自哈希）

| 文件 | SHA-256 |
|---|---|
| layer2_tactical.py | 0CDDD42ECA76CEAB6BA892AB4BC98C7BD205E94A96D0E8AA66CF779EC6DA82DB |
| layer2_blockers.py | D4CF57CC58BAEBEA5A6652656CC8FDCD8F89699597933F5D1AEDF9F0B72B4F92 |
| tests/m4/game_adapter/test_layer2_tactical.py | B1B34A4AACB7572DCC9C3907C6203C50856F09E64292EF552FF2CF3A486CD98A |
| tests/m4/game_adapter/test_layer2_blockers.py | 524871AA553F46A358CAE68D2383E7DC62CEDFA3FD1B610E27A1449C541593F6 |
| tests/m4/game_adapter/test_layer2_e2_integration.py | 924A7920E4045C90F5C4BF41B93B735C14C9668BE8B38CC8BCDB00920A8CB0AE |
| tests/run_m4pkg1_tests.py | 4E0C033A57137D0A5AC7CACBFF97D61E99C086960952DBF11EA340EF444E5D70 |

#### E2 离场全量门禁实测证据

日志位于 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`，每轮独立设置 `TEMP`、`TMP`、pytest `basetemp` 与 `cache_dir`（正斜杠路径）及 `PYTHONDONTWRITEBYTECODE=1`，未在仓内残留新缓存。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all -k layer2` | 0，静态阶段 9/9 通过，593 passed, 1004 deselected in 75.64s | cab-e2-final-strict-20261215144122 | F3C7A78DDB91496ADE510B460147505BB0192789F60CD98D364504CA276D0467 |
| `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m4/game_adapter` | 0，1597 passed in 120.42s | cab-e2-final-full-20261215144122 | ADAC68EF0D143F0E7FDB258A1965EA5F10068C73788E41F006E887DB5ACFE670 |

#### E2 下游交接说明与未决事项

- **不触碰封版文件**：未修改任何 S1/S2/E1 源码与测试、未触碰 `game_adapter/__init__.py`（归 E7）及 `data/`。
- **下游复用入口**：
  - E5（`end_turn_and_wait_sync`）可直接复用 `layer2_blockers.py` 导出的纯辅助函数 `resolve_blocker_entity_ref`、`build_end_turn_blocker`、`build_pending_capture_blocker`、`deduplicate_blockers` 及 `BlockerScanOperations(state).scan_turn_blockers()` 合并 `blocking_info` 与重扫结果；
  - E7（公开工厂与适配器装配）组合 `TacticalQueryOperations(state)` 与 `BlockerScanOperations(state)` 暴露 `sync_turn_context`、`get_tactical_candidates`、`scan_turn_blockers`。
- **未决事项**：本包未运行 `--with-regression` 上游全量历史回归与 streamable-http 双模式实证，仍留 T2/V1 统一收口。下一包可按依赖推进 E3（并行已就绪）或 E6（依赖 E1、E2）。

### E3 交接窗口

2026-12-15，E3 已完成实现、三段独立 Codex 异构验收（`gpt-6.2-sol medium`）及离场全量门禁。主调度模型 `Antigravity / gemini-4-neon (high / medium)`，规划器 `Antigravity / gemini-4-neon (high)`，E3-1/E3-2 主实现与 E3-3 L2 熔断收口 `Antigravity / gemini-4-neon (medium)`，E3-3 初始集成实现 `Claude_DeepSeek / deepseek-flash[1m]`。输入 HEAD 为 `0d8c101144593bbd7c3be9b66b0f560f1ae2a01e`，初始 `git status --short` 为空。台账输入 SHA-256 为 `6465557FB67852F04A39845B1B5766A97C9C76108DE3B274E7A9324B72FAD411`，专项验收与 Plan 冻结哈希一致（`81F4082E9E2E097B9350688F4A77A26C860B506EA02237444489F6A8E0F12527`），`default_turn45_ambush.json` 为 `5C2908A95A0388E90992A72A0DFFF151789D438A784E5114B8CD33B8EF082EB5`。

#### E3 书面特批登记（`E3-protocol` · 方案 C）

- **批准时间与起因**：2026-12-15 20:59，用户书面批准方案 C。E3-2 第 7/8 轮独立 Codex 验收发现 S1 封版文件 `protocol.py` 在截断并脱敏真实框架前拒长载荷时，产出的 `McpToolCallOutcome` 与手工构造的单占位符伪造回包在 8 个公开字段上逐字节同构，数学上无法不改 `protocol.py` 同时实现“放行真实解包 + 拦截手工伪造”。
- **特批范围（最小增量）**：仅修改 `src/civ5_agent_console/orchestrator/game_adapter/protocol.py`；保持 `McpToolCallOutcome` 严格原 8 个公开 dataclass 字段（`fields()`、`asdict()`、`__match_args__`、`inspect.signature()` 长度均为 8），仅启用 `weakref_slot=True`；新增锁保护弱引用凭证注册表 `_FRAMEWORK_PROOF_REGISTRY`（防 ABA 竞态与 GC 清理）、精确 JSON 类型标签指纹 `_build_exact_raw_payload_fingerprint`（显式迭代栈 + 活动容器集合防循环引用 + 拒绝 `list -> tuple`/`int -> float`/`int -> bool`/子类/`-0.0`/`NaN`/`Inf` 原地篡改）与只读校验函数 `is_verified_framework_precheck_outcome`（全程零 `isinstance`）。本特批随 E3 签结关闭，未触碰其他封版文件或冻结验收原文。

#### E3 分段签结记录（适配 258K 异构验收窗口）

| 分段 | 交付范围 | 最终异构验收（Codex `gpt-6.2-sol medium`） | 关键核验结论 |
|---|---|---|---|
| E3-1 | `layer2_write_faults.py`、`test_layer2_write_faults.py`、`run_m4pkg1_tests.py` 登记 | [第 14 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A2775cbef-7d4f-4685-92ea-5068847a3c90%3Adelegate-task%3Am4-pkg1-s3-e3-1-review-14) | 38 passed，静态 9/9 通过，独立对抗探针 30/30 通过。覆盖纯 JSON 迭代栈校验、外带 `confirm_token` 拦截、全模块零 `isinstance`、八域确认与严格 `OK` 核验、标准评估器工厂、文本/结构化同源线性脱敏与 `_WriteAdapterFaultError` 绕过旧跨行正则二次误伤。 |
| E3-2 | `layer2_write_confirm.py`、`test_layer2_write_confirm.py`、特批 `protocol.py`、`run_m4pkg1_tests.py` 登记 | [第 11 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A6650ce2e-fd54-44b9-8c8d-54823916fedc%3Adelegate-task%3Am4-pkg1-s3-e3-2-review-11) | 487 passed（`layer0 or layer2_write`），静态 9/9 通过。覆盖方案 C 八字段公开契约与精确 JSON 指纹防原地篡改、唯一一次带令牌二发、四种底层结果、两阶段故障位二分、未决写隔离与只读对账、默认参数 `state.invalidate()`、异常链断链、全返回路径脱敏及 E4/E5 扩展契约。 |
| E3-3 | `test_layer2_e3_integration.py`、`run_m4pkg1_tests.py` 登记 | [第 3 轮补派 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ad866443d-745a-4508-a90b-652c5932a755%3Adelegate-task%3Am4-pkg1-s3-e3-3-review-03b) | 5 passed，静态 9/9 通过，负筛选退出码 1（预期）。覆盖真实可写 stdio MOCK 直接写与缓存失效、北京买地自动核销令牌（2 次下行、金币 `265 -> 200`、完整结果与 `caplog` 零令牌泄漏）、真实 `--read-only` 零副作用拦截、真 stdio 透明包装器核对 JSON-RPC `2.0`/`tools/call`/请求 ID/令牌哈希后强杀内层子进程（非零退出码实证、`confirmation_sent=True`、`FAULTED` 断连零下行）、健康在线进程触发 `POST_PROCESS` 未决隔离（只读对账正常、实际写入口 `kernel.execute` 严格抛出 `UNRESOLVED_WRITE_ISOLATED` 零新增下行）及 `finally` 进程树退出兜底。 |

#### E3 工作树输出 SHA-256（源码相对 `src/civ5_agent_console/orchestrator/game_adapter`，本台账不自哈希）

| 文件 | SHA-256 |
|---|---|
| protocol.py（特批 `E3-protocol`） | C6EFD02B7A2DB55BAE8AC917632140AB27A9F6EC5889841BA896C90415555009 |
| layer2_write_faults.py | D0BF4ABE0AF258B5610D3C9ACCDE7E756D5B25429856416D9D505C0EA3952651 |
| layer2_write_confirm.py | AEAFF8E8580F90902175C31DC015DAD7E21E60118E64F1431AB548F8DBB8B945 |
| tests/m4/game_adapter/test_layer2_write_faults.py | D325FD56B05296CDA60AA35280FC269DEDAA5C189E0D4714DA8BFA94C6B2D958 |
| tests/m4/game_adapter/test_layer2_write_confirm.py | 5D8171F842CFE70D0834AA4E54100E0062853D5DBD19B2C6C09C9E3CE91F4BB3 |
| tests/m4/game_adapter/test_layer2_e3_integration.py | B43392F050D39D35C6FF68262E7A62197E0D2865A5AB83E667E4641F0E0DB657 |
| tests/run_m4pkg1_tests.py | EE253DE3931297100A5E9CB7DC87C911EDE5933E07B5AAE42FAC1F159F634EE8 |

#### E3 离场全量门禁实测证据

日志位于 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`，每轮独立设置 `TEMP`、`TMP`、pytest `basetemp` 与 `cache_dir`（正斜杠路径）及 `PYTHONDONTWRITEBYTECODE=1`，未在仓内残留新缓存。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all -k layer2` | 0，静态阶段 9/9 通过，710 passed, 1004 deselected in 80.15s | cab-e3-final-strict-20261215214004 | FEB9F706B727469F5644639C138CC558D442A06678D38A37EAB0B3F795E31BA7 |
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --filter __s3_nonexistent_case__` | 1（预期，pytest 5 归一化为 1），静态阶段 9/9 通过，1714 deselected in 1.66s | cab-e3-final-neg-20261215214004 | B69F9E26CFE472329E7784A1B1E2D004F3A8B462492E981E677EA98DE39398D3 |
| `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m4/game_adapter` | 0，1714 passed in 120.77s | cab-e3-final-full-20261215214004 | 7E0F3C9509A8271BB3874B8B2D432A3793CB050BCDAF926108A5E5D3785C0E65 |

#### E3 下游交接说明与未决事项

- **封版边界与零副作用口径**：除书面特批的 `protocol.py` 外，未修改任何 S1/S2/E1/E2 源码与测试、未触碰 `game_adapter/__init__.py`（归 E7）及 `data/`。`ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES` 严格收录 8 个可证明零副作用前置拒绝码（`INVALID_PARAMS`、`UNKNOWN_TOOL`、`UNIT_NOT_FOUND`、`CITY_NOT_FOUND`、`NO_MOVES_LEFT`、`INSUFFICIENT_GOLD`、`CANNOT_UPGRADE`、`INVALID_TARGET`），显式排除 `LUA_EXECUTION_ERROR` 与 `LUA_RPC_ERROR`。E3 写成功与非传输未决时仅调默认 `state.invalidate()`（不传 `turn_advanced`/`new_branch`），未决写由内核自身门卫阻断后续写下行而不锁死只读对账。
- **下游复用入口**：
  - E4（26 路写参数与领域回执）：在同一 `WriteConfirmationKernel(state)` 上按工具构造 `WriteDispatchRequest` 与 `layer2_write_faults.py` 导出的标准评估器工厂，UPGRADE 场景通过 `post_confirm_hook(reply, confirmation_sent)` 在同一 `AdapterState.operation()` 内直接向 E1 `record_confirmed_upgrade` 传递完整原始回包与确认位；
  - E5（结束回合与续等）：与 E4 共享同一 `WriteConfirmationKernel` 实例，调用 `end_turn` 时启用 `allow_post_confirm_controlled_result=True` 以承接确认后 `BLOCKED` 受控未提交结果；
  - E7（公开工厂与适配器装配）：每套 `GameAdapterBundle` 仅装配并共享一个 `WriteConfirmationKernel(state)`，保证跨写路由与收尾通道的未决写隔离一致。
- **未决事项**：本包未运行 `--with-regression` 上游全量历史回归与 streamable-http 双模式实证，仍留 T2/V1 统一收口；V1/S4-B 历史审计需核验本窗口登记的 `E3-protocol` 书面特批。下一包可按依赖推进 E4（依赖 E2、E3，已就绪）或 E6（依赖 E1、E2，已就绪）。

### E4 交接窗口

2026-12-16，E4 已完成实现、四段双路联合异构验收（`Codex / gpt-6.3-astra medium` + `CodebuddyCli / deepseek-v4.1-flash`；原指定 `Claude_DeepSeek / deepseek-flash[1m]` 因本机 Claude Agent CLI 启动受限，按可用 DeepSeek 实例承接）及离场全量门禁。主调度模型 `Antigravity / gemini-4-neon (medium)`，规划器 `Antigravity / gemini-4-neon (high)`，全部四段 L2 实现与修复均由 `Codex / gpt-6.2-sol (high)` 执行（禁用 L1，严格按 258K 窗口拆分为 4 段，零静默压缩）。输入 HEAD 为 `811aaaf6228c9d206dee108b96f81a70fd38bcd5`，初始 `git status --short` 为空。台账输入 SHA-256 为 `89C763321E6C2958506FE2BEC0BE9475EB36948077472D2782AA308EF28A4F3B`，未触碰任何 S1/S2/E1/E2/E3 封版文件、`game_adapter/__init__.py`、`ports.py`、`schemas/*`、`mcp_server/*`、冻结验收原文与 `data/`。

#### E4 分段签结记录（适配 258K 窗口，四段双路联合异构验收）

| 分段 | 交付范围 | 最终双路联合异构验收 | 关键核验结论 |
|---|---|---|---|
| E4-1 | `layer2_write_params_core.py`、`test_layer2_write_params_core.py`、`run_m4pkg1_tests.py` 登记 | [Codex 第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af8dd8695-d57c-41d3-919b-00faa41bd86c%3Adelegate-task%3Am4-pkg1-s3-e4-1-review-codex-02) + [Codebuddy 第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af8dd8695-d57c-41d3-919b-00faa41bd86c%3Adelegate-task%3Am4-pkg1-s3-e4-1-review-cb-02) | 137 passed，静态 9/9 通过。落地写参数校验底座与前半域 12 路路由（单位/城市/科技政策）；首轮闭环三类建筑负 ID 拦截与 `purchase_city_asset` 显式 `None` 占位跨分支互斥；前拒 `PLOT` 走 `FAITH` 购地；参数构建阶段零 MCP 下行。 |
| E4-2 | `layer2_write_params_domains.py`、`test_layer2_write_params_domains.py`、`run_m4pkg1_tests.py` 登记 | [Codex 第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ab7373a05-e7da-4797-baf7-331a82c4bfc0%3Adelegate-task%3Am4-pkg1-s3-e4-2-review-codex-02) + [Codebuddy 第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ab7373a05-e7da-4797-baf7-331a82c4bfc0%3Adelegate-task%3Am4-pkg1-s3-e4-2-review-cb-02) | 249 passed（core+domains），静态 9/9 通过。落地后半域 14 路路由、嵌套 `deal_spec`/`counter_deal_spec`/`extra_params`/`allocations` 递归校验、多义槽强拒 `target_ref` 与 26 路 `WRITE_COMMAND_ROUTES`（导入期自检 26 路覆盖 13 类、排除 `end_turn`/快照/运维）；首轮闭环 `_read_deal_aliases` 显式 `None` 占位与资源 ID `0` 保留。 |
| E4-3 | `layer2_write_exec.py`、`test_layer2_write_exec.py`、`run_m4pkg1_tests.py` 登记 | [Codex 第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A278cf3f3-e9a1-471c-b126-b2e66301e140%3Adelegate-task%3Am4-pkg1-s3-e4-3-review-codex-02) + [Codebuddy 第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A278cf3f3-e9a1-471c-b126-b2e66301e140%3Adelegate-task%3Am4-pkg1-s3-e4-3-review-cb-02) | 381 passed（params+exec），静态 9/9 通过。落地 26 路领域评估器、`delta_observation` / `derived_pending_prompts` 实证提取、`new_turn_seq=None`、`CommandExecutionOperations.execute_command` 编排（先 `assert_not_isolated` 再本地预检）及 `UPGRADE` 经 E3 `post_confirm_hook` 联动 E1 `prepare_upgrade`/`record_confirmed_upgrade`；首轮闭环占城省 `city_id`、建造 `build_type` 回显核对、26 路可空观测区分及非实体字符串标识 `.strip().upper()` 规范化比对。 |
| E4-4 | `test_layer2_e4_integration.py`、`run_m4pkg1_tests.py` 登记 | [Codex 第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af43e3281-bc98-4aa5-add6-eed44d47d04d%3Adelegate-task%3Am4-pkg1-s3-e4-4-review-codex-01) + [Codebuddy 第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Af43e3281-bc98-4aa5-add6-eed44d47d04d%3Adelegate-task%3Am4-pkg1-s3-e4-4-review-cb-01) | 4 passed（真 stdio MOCK 集成），静态 9/9 通过，负筛选退出码 1（预期），`-W error` 零告警。实证 `U1`/`C1` 真可写直接写、北京购地自动核销 `confirm_token`（2 次下行、金币 `265 -> 200`、零令牌泄漏）、`U1` 真 `UPGRADE` 闭环（重同步语义更新为 `0:101:SCOUT->ARCHER` 且仍唯一解析至 `101`）、真 `--read-only` 零副作用拦截 + 本地前拒零下行，以及 `finally` 进程树退出兜底。 |

#### E4 工作树输出 SHA-256（源码相对 `src/civ5_agent_console/orchestrator/game_adapter`，本台账不自哈希）

| 文件 | SHA-256 |
|---|---|
| layer2_write_params_core.py | BA7BDDDA711E805B3380DD3E85C547FEA00CC033242519170F9C5AE265AF919B |
| layer2_write_params_domains.py | AD2486C09DE17C3EA3DF70ACC79A28A49EFB39F5044318E25C5000B9FA63B708 |
| layer2_write_exec.py | 973EC4E38BC2B84BDCAC75DE5507B516335A9DB9ED733ED09F23D21C990E9FC9 |
| tests/m4/game_adapter/test_layer2_write_params_core.py | E86E4F23FC9813C8C75C08AF726D0862BC4FE83F5A8ECF55117E0FDAD33F4FBC |
| tests/m4/game_adapter/test_layer2_write_params_domains.py | CA6F0C5B8F7C81EFF877AC0C6329C0CB506CD6D749A9BA914EE1515352562F54 |
| tests/m4/game_adapter/test_layer2_write_exec.py | 5EF336B4B3E216BFF640DAECCE9F0DD545C3FBC95E9D670227033ADD29E40A3E |
| tests/m4/game_adapter/test_layer2_e4_integration.py | 84A1DAD212C831CB7FC5598C4A1EBFBEA94E29691F99EACDDD6E3AC28EDC7D99 |
| tests/run_m4pkg1_tests.py | BBEB5E667D7D3F96C23E9A6E541A9FCB88E28A1C5E07200C729A066FB123DD85 |

#### E4 离场全量门禁实测证据

日志位于 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`，每轮独立设置 `TEMP`、`TMP`、pytest `basetemp` 与 `cache_dir`（正斜杠路径）及 `PYTHONDONTWRITEBYTECODE=1`，未在仓内残留新缓存。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all -k layer2` | 0，静态阶段 9/9 通过，1095 passed, 1004 deselected in 103.93s | cab-e4-final-strict-20261216100847 | 51CAA4170705D56F114C84E162AF527FD35031CF086DCB801999B0C315E91F36 |
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --filter __s3_nonexistent_case__` | 1（预期，pytest 5 归一化为 1），静态阶段 9/9 通过，2099 deselected in 1.85s | cab-e4-final-neg-20261216100847 | 9514E4ABE0B8BC0F82266116108CF54BBF7112A760869112FA3810FD8ECF8F41 |
| `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m4/game_adapter` | 0，2099 passed in 145.96s | cab-e4-final-full-20261216100847 | C9D28AC946BEFFC852FA5BCA28623F19888798E03BB9FC5C29B147B8A086E483 |

#### E4 下游交接说明与未决事项

- **不触碰封版文件**：未修改任何 S1/S2/E1/E2/E3 源码与测试、未触碰 `game_adapter/__init__.py`（归 E7）及 `data/`。
- **下游复用入口**：
  - E5（结束回合与续等）：与 E4 共享同一 `AdapterState` 与 `WriteConfirmationKernel` 实例，复用 E4/E3 未决写隔离状态与 E2 阻塞扫描能力，`end_turn` 独占 E5 收尾通道（已从 E4 26 路写路由表显式排除）；
  - E7（公开工厂与适配器装配）：组合 `CommandExecutionOperations(state, kernel)` 暴露 `DeterministicGamePort.execute_command`。
- **未决事项**：本包未运行 `--with-regression` 上游全量历史回归与 streamable-http 双模式实证，仍留 T2/V1 统一收口；`deal_spec.from_them[].city_id` 当前严格要求命中当前视野已登记 `ENEMY_CITY`（防迷雾/未知实体误写），如后续实机需要支持未探索 `tradeable_cities` 整数 ID 交易，需显式重规划确认。下一包可按依赖推进 E5（依赖 E2、E3、E4，已就绪）或 E6（依赖 E1、E2，已就绪）。

### E5 交接窗口

2026-12-16，E5 已完成实现、四段独立异构验收（`Codex / gpt-6.3-astra medium`）及离场全量门禁。主调度模型 `Antigravity / gemini-4-neon (medium)`，规划器 `Codex / gpt-6.3-astra (high)`，全部四段 L2 实现与修复均由 `Codex / gpt-6.2-sol (high)` 执行（禁用 L1，严格按 258K 窗口拆分为 4 段，零静默压缩）。输入 HEAD 为 `b4549d2c1cbfb5a229cb8d63ab456d4bae275d9e`，初始 `git status --short` 为空。台账输入 SHA-256 为 `5F8D9592D74C7E4F28A1CCCFACFB71BE2C354B4E990540495F9FABDA6566C0D2`，专项验收与 Plan 冻结哈希一致（`81F4082E9E2E097B9350688F4A77A26C860B506EA02237444489F6A8E0F12527`），未触碰任何 S1/S2/E1/E2/E3/E4 封版文件、`game_adapter/__init__.py`、`ports.py`、`schemas/*`、`mcp_server/*`、冻结验收原文与 `data/`。

#### E5 分段签结记录（适配 258K 窗口，四段独立异构验收）

| 分段 | 交付范围 | 最终异构验收（Codex `gpt-6.3-astra medium`） | 关键核验结论 |
|---|---|---|---|
| E5-1 | `layer2_tail_payloads.py`、`test_layer2_tail_payloads.py`、`run_m4pkg1_tests.py` 登记 | [第 5 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A86c8f3a3-a5a6-42df-88f7-2d488e81950f%3Adelegate-task%3Am4-pkg1-s3-e5-1-review-05) | 209 passed，静态 9/9 通过。落地参数校验、结束回合三分评估器、等待四态分类与外交上下文映射（规范 JSON 的稳定 SHA-256 `prompt_id`、重复 `action` 原序保留、跨载荷脱敏）；多轮闭环内嵌/补读 `turn`/`active_player`/`in_leader_view` 冲突、扩展键污染 `raw_detail`、脱敏破坏结构键触发 `DIPLO_PROMPT_REDACTION_CONFLICT`、未中断伴随 `has_pending_prompt` 错型或为真、回合倒退及缺省可选字段合法字典规范化。 |
| E5-2 | `layer2_tail_reads.py`、`test_layer2_tail_reads.py`、`run_m4pkg1_tests.py` 登记 | [第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Aed8c090b-9060-4a01-a480-70b0ccbb215d%3Adelegate-task%3Am4-pkg1-s3-e5-2-review-02) | 328 passed（payloads+reads，单测 119 passed），静态 9/9 通过。落地锁内只读基线读取、复用 E2 纯函数的锁内阻塞重扫与合并、预留传输余量的单次等待查询及外交必补读一次；首轮闭环矛盾 `EndTurnResultDTO` 拒收与损坏嵌套对象统一归一化为脱敏 `GameAdapterFaultError` 并保留真实 `confirmation_sent`。 |
| E5-3 | `layer2_tail_sync.py`、`test_layer2_tail_sync.py`、`run_m4pkg1_tests.py` 登记 | [第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A3ce66c86-0eae-4097-8685-d468d41f8152%3Adelegate-task%3Am4-pkg1-s3-e5-3-review-02) | 380 passed（payloads+reads+sync，单测 52 passed），静态 9/9 通过。落地 `TailSyncOperations` 四态状态机、按完整 `TurnIdentity` 并发去重、排队防误结束新回合、`READY` 深副本复用、外交/心跳/取消后沿原基线续等、跨 E4/E5 共享未决写隔离与真超时不降级；首轮闭环 `BLOCKED` 清障后序号漂移触发 `TAIL_BASELINE_MISMATCH` 零重发及确认后 `BLOCKED` 重扫/基线/隔离故障保留 `confirmation_sent=True`。 |
| E5-4 | `test_layer2_e5_integration.py`、`run_m4pkg1_tests.py` 登记 | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A8db00c20-8c43-4595-9fc1-178544adb928%3Adelegate-task%3Am4-pkg1-s3-e5-4-review-01) | 6 passed（真 stdio MOCK 集成），正筛选 386 passed，负筛选退出码 1（预期），静态 9/9 通过。实证真可写 READY（2 次 `end_turn` + 1 次等待、零令牌泄漏、旧索引失效重同步）、BLOCKED（零等待零重发）、DIPLO + 上游 E4 `LEAVE` 应答后沿原基线续等（`prompt_id` 稳定、E5 零代答、`end_turn` 总计 2 次）、真 `--read-only` 拒绝、二发透明包装器强杀子进程（`confirmation_sent=True`、`FAULTED` 与共享内核未决隔离）、真 MOCK 同序号未推进载荷佐证（完整心跳耗尽按 AC-07 由 E5-3 离线可控时钟覆盖）及 `finally` 进程树退出兜底。 |

#### E5 工作树输出 SHA-256（源码相对 `src/civ5_agent_console/orchestrator/game_adapter`，本台账不自哈希）

| 文件 | SHA-256 |
|---|---|
| layer2_tail_payloads.py | D7EAA6B53E4CE12DE38FC4AC5ED4EC35773C635C25BECD83D2F28DCA3D0FE6E8 |
| layer2_tail_reads.py | 5C521D11615383F29F9C4DBD04EAB2947A84B8197AB47CAB76F829C7F12B3D04 |
| layer2_tail_sync.py | B57FC929E0BC9799A33B241D82D1630D6B23DA40DE8D44A76053EA4439DC8C34 |
| tests/m4/game_adapter/test_layer2_tail_payloads.py | 8F87B1CF859C6ABA71CA0482294B701C3F7A8CA5048952C05D9DA9BDAB2D5E5C |
| tests/m4/game_adapter/test_layer2_tail_reads.py | 288F527C618E94662BC18B60F70F35B3B719AE8DC05484E4BA4B8F9CD7FCF630 |
| tests/m4/game_adapter/test_layer2_tail_sync.py | 9E41FB07DA82D2724DFB24CCB38417BD4C66CDBE8CD8F01F2E9713AF5E8EDC68 |
| tests/m4/game_adapter/test_layer2_e5_integration.py | E51FFB6AC382569C4617D332EDEA99A1BE904AA4BC9272FEFEF05CAD03270AB3 |
| tests/run_m4pkg1_tests.py | 2260ADD12A55C4ED3384FFEF886ECAFF3810B5D79CF4F2AE21FFA3BB2EF17214 |

#### E5 离场全量门禁实测证据

日志位于 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`，每轮独立设置 `TEMP`、`TMP`、`TMPDIR`、pytest `basetemp`（正斜杠路径）、`-p no:cacheprovider` 及 `PYTHONDONTWRITEBYTECODE=1`，未在仓内残留新缓存。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all -k layer2` | 0，静态阶段 9/9 通过，1481 passed, 1004 deselected in 126.51s | cab-e5-final-strict-20261216-123143419751 | B38B466D0B25895A4314C2C04BEA0C67154021C8792F606A566079D74506A715 |
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --filter __s3_nonexistent_case__` | 1（预期，pytest 5 归一化为 1），静态阶段 9/9 通过，2485 deselected in 2.26s | cab-e5-final-neg-20261216-123355128487 | 28EB483A51BF8BC26158851A3A29BEF3D47B2B6C732D9DECFFAD6498516704AF |
| `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m4/game_adapter` | 0，2485 passed in 174.90s | cab-e5-final-full-20261216-123402541571 | E25F1EAD6932CC081A207A3BDCF7238DF6CEF0F6B1A8D15CFEC6ECFBA6A9AE25 |

#### E5 下游交接说明与未决事项

- **不触碰封版文件**：未修改任何 S1/S2/E1/E2/E3/E4 源码与测试、未触碰 `game_adapter/__init__.py`（归 E7）、`ports.py`、`schemas/*`、`mcp_server/*`、冻结验收原文及 `data/`。
- **下游复用入口**：
  - E7（公开工厂与适配器装配）：每套 `GameAdapterBundle` 在共享同一 `AdapterState` 与 `WriteConfirmationKernel` 实例上装配唯一一个 `TailSyncOperations(state, kernel)`，对外暴露 `DeterministicGamePort.end_turn_and_wait_sync`。
- **未决事项**：本包未运行 `--with-regression` 上游全量历史回归与 streamable-http 双模式实证，仍留 T2/V1 统一收口；完整 `WAIT_HEARTBEAT_TIMEOUT` 耗尽路径按冻结专项 AC-07 由 E5-3 离线可控时钟举证，真 MOCK 已独立佐证同序号合法未推进载荷。下一包可按依赖推进 E6（依赖 E1、E2，已就绪），E6 完成后即可推进 E7（依赖 E4、E5、E6）。

### E6 交接窗口

2026-12-16，E6 已完成实现、五段独立异构验收（`Codex / gpt-6.3-astra medium`）及离场全量门禁。主调度模型 `Antigravity / gemini-4-neon (medium)`，规划器 `Codex / gpt-6.3-astra (high)`（[E6 阶段分段架构规划](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ac3787d81-d35e-44bc-a800-6368e1b84377%3Adelegate-task%3Am4-pkg1-s3-e6-plan-01)），全部五段 L2 实现与修复均由 `Codex / gpt-6.2-sol (high)` 执行（禁用 L1，严格按 258K 窗口拆分为 5 段，零静默压缩）。输入 HEAD 为 `d01168e6139aff07c66bdf16e8026851e3bb1981`，初始 `git status --short` 为空。台账输入 SHA-256 为 `BD29DC63B20A50756C6EAC71124920A18ADFAF1C23FD46EFE3D419DC93FC8856`，专项验收与 Plan 冻结哈希一致（`81F4082E9E2E097B9350688F4A77A26C860B506EA02237444489F6A8E0F12527`），未触碰任何 S1/S2/E1/E2/E3/E4/E5 封版文件、`game_adapter/__init__.py`、`ports.py`、`schemas/*`、`mcp_server/*`、冻结验收原文与 `data/`。

#### E6 分段签结记录（适配 258K 窗口，五段独立异构验收）

| 分段 | 交付范围 | 最终异构验收（Codex `gpt-6.3-astra medium`） | 关键核验结论 |
|---|---|---|---|
| E6-1 | `layer2_read_catalog.py`、`test_layer2_read_catalog.py`、`run_m4pkg1_tests.py` 登记 | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A3919faed-5bf4-407c-8b26-b924ebbce266%3Adelegate-task%3Am4-pkg1-s3-e6-1-review-01) | 32 passed，静态 9/9 通过。按 §5.1 精确顺序定义 25 项原生只读工具，单一不可变规则源同步驱动封闭 JSON Schema 与参数校验，覆盖 7 个实体槽（单位 4、城市 3）、独立深副本隔离、零子进程启动与生产代码零导入 `mcp_server`。 |
| E6-2 | `layer2_read_params.py`、`test_layer2_read_params.py`、`run_m4pkg1_tests.py` 登记 | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A01eb78fc-14ab-457e-b38e-4b8f7a5fb511%3Adelegate-task%3Am4-pkg1-s3-e6-2-review-01) | 161 passed（单测 129 + E6-1 32），静态 9/9 通过。落地 25 项逐字段校验、`wait_for_next_turn` 显式补齐 `timeout_sec=1.0` 与 `interrupt_on_diplo_prompt=True`、地图四坐标全有/全无与跨卷绕放行、晋升条件必填、路径目标 1..16 保序保重复保 `label`、嵌套 `confirm_token` 拦截及 7 实体槽短码/语义串/整数等价解析，全程零 MCP 下行。 |
| E6-3a | `layer2_read_results.py`、`layer2_read_payloads.py`、`test_layer2_read_payloads.py`、`run_m4pkg1_tests.py` 登记 | [第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Adff555d3-3488-47df-a1b0-a57fbae5167b%3Adelegate-task%3Am4-pkg1-s3-e6-3a-review-02) | 211 passed（单测 50 + 前序 161），静态 9/9 通过。落地四态 `Outcome` 归一（`CONFIRM_REQUIRED` 零核销且脱敏故障）、请求关联核对、`get_bridge_status` 白名单裁剪（原始序号防默认 0 掩盖）、`wait_for_next_turn` 独立白名单投影与显式回合跨回合检测；首轮闭环 `build_fault_result` 原样重抛 `asyncio.CancelledError` 与嵌套敏感键值收集纳入全局脱敏集合防普通键重复泄漏。 |
| E6-3b | `layer2_read_tools.py`、`test_layer2_read_tools.py`、`run_m4pkg1_tests.py` 登记 | [第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ab98a1ae8-b9e2-43d6-980d-44532fd70ba9%3Adelegate-task%3Am4-pkg1-s3-e6-3b-review-02) | 265 passed（单测 54 + 前序 211），静态 9/9 通过。落地与 `AgentReadOnlyToolsPort` 同签名的 `ReadOnlyToolOperations` 及供 E7 构造期成对注册的受限 `ReadToolExtension` 契约、双角色鉴权与越权零下行、跨回合 `state.invalidate()` 保留 A `WAITING` 续等且零二次 `end_turn`；首轮闭环按共享 `AdapterState` 的弱键字典跨实例共享过期回合身份标记。 |
| E6-4 | `test_layer2_e6_integration.py`、`run_m4pkg1_tests.py` 登记 | [第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A78b4a96f-992d-4e2d-bae3-54422434d4ca%3Adelegate-task%3Am4-pkg1-s3-e6-4-review-02) | 2 passed（真 `--read-only` stdio MOCK 集成），联合筛选 267 passed，负筛选退出码 1（预期），静态 9/9 通过。首轮闭环独立 `ClientSession.list_tools()` 完整 Schema 对账（区分原生声明与 B 侧允许覆盖）、动态提取全部非只读原生工具叠加未注册编排/扩展工具的双角色逐名零下行拒绝、双角色 50 次真实调用逐项关键领域字段与类型断言、状态零写入及 `aclose()` 后快速故障与进程树彻底退出。 |

#### E6 工作树输出 SHA-256（源码相对 `src/civ5_agent_console/orchestrator/game_adapter`，本台账不自哈希）

| 文件 | SHA-256 |
|---|---|
| layer2_read_catalog.py | F14961C96074E71353746A525FA92F888220E52860984CC8B8D1DD546EF00307 |
| layer2_read_params.py | 32F6D48C7ADB5BAB926BCA27FF361D08D03CB130170A7552AB4230ACABBFEEC1 |
| layer2_read_results.py | EEE656C585E596A7998048FEF15B4C1769F59D4FD67B1A05C31E987790E0C08B |
| layer2_read_payloads.py | 5265EE16AA01AA2A1053DA13C6EBDAC7A1313490CD801236DDB1BA4CCBBEE0FB |
| layer2_read_tools.py | 566315E682A4188C2FE56A424340FB7040D26BF6874C41341F1E526628F7D91D |
| tests/m4/game_adapter/test_layer2_read_catalog.py | 49BA6F93F9B70197665DB602784217AAEEF7AB928E97BB975D094677DAD892B5 |
| tests/m4/game_adapter/test_layer2_read_params.py | DFCCCD3C5E653318F3F6502AF28385D59EAFBDDD591FD01AFD45C974364B0B40 |
| tests/m4/game_adapter/test_layer2_read_payloads.py | D4EF0BD6400AEB01A29AA7A2BBD46404467D0ECBC7000017C8BB62788FDA0238 |
| tests/m4/game_adapter/test_layer2_read_tools.py | 4DFB5E7C2EE77BBB58E19C99DDC017C5EF1F862447F6A097C510CA270FE0CD03 |
| tests/m4/game_adapter/test_layer2_e6_integration.py | 6D8B5E1A2BBE9CAF591B12ADD5D2A5300940D3805130C0FFE4E6A202C9390D4E |
| tests/run_m4pkg1_tests.py | 65E787CB88FA0372605B6338CEC956982FD79F7AE0F3D80DDB6321AE97A743AD |

#### E6 离场全量门禁实测证据

日志位于 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`，每轮独立设置 `TEMP`、`TMP`、`TMPDIR`、pytest `basetemp`（正斜杠路径）、`-p no:cacheprovider` 及 `PYTHONDONTWRITEBYTECODE=1`，未在仓内残留新缓存。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all -k layer2` | 0，静态阶段 9/9 通过，1748 passed, 1004 deselected in 134.66s | cab-e6-final-strict-20261216-152719191185 | 280A70731C987D0165EAF1FECD248191C38038F6793A4211164F4282C9FEFF68 |
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --filter __s3_nonexistent_case__` | 1（预期，pytest 5 归一化为 1），静态阶段 9/9 通过，2752 deselected in 2.38s | cab-e6-final-neg-20261216-152719191185 | C730372B457B6AC07A12C01A3462CF2B944B7DFDF7ADE0C2B7ECDCD34D2660B5 |
| `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m4/game_adapter` | 0，2752 passed in 176.17s | cab-e6-final-full-20261216-152719191185 | 401F55957B8C30D685D7814A003598E695BA4832A901263A00B9CA51EA0AA910 |

#### E6 下游交接说明与未决事项

- **不触碰封版文件**：未修改任何 S1/S2/E1/E2/E3/E4/E5 源码与测试、未触碰 `game_adapter/__init__.py`（归 E7）、`ports.py`、`schemas/*`、`mcp_server/*`、冻结验收原文及 `data/`。
- **下游复用入口（E7 无侵入挂接）**：
  - E7 无需修改任何 E6 封版文件，只需实现 `inspect_local_map` 与 `evaluate_diplomatic_deal` 两个 `ReadToolExtension`，构造 `ReadOnlyToolOperations(state, extensions=(inspect_ext, deal_ext))` 并由公开 `AgentReadOnlyToolsAdapter` 委托对外暴露 27 项只读工具；扩展处理器在操作锁内直接收到原始 `arguments` 副本（不被原生规则提前截断 `confirm_token`，便于 `evaluate_diplomatic_deal` 递归剥离伪造控制值与令牌），返回 `ReadToolOutput`（含可选 `new_image_ref` 与 `local_short_codes`）后由 E6 统一脱敏与构造 `ReadOnlyToolResultDTO`。
- **未决事项与跨包边界说明**：
  1. **跨包 Schema 标识边界（留 V1 / 契约复核）**：封版 `ToolCallDTO`（`schemas/llm.py`）仅对 `call_id`/`tool_name` 去首尾空白，而封版 `ReadOnlyToolResultDTO`（`schemas/orchestrator.py`）额外禁止内部空白。E6 不得伪造标识或使用 `model_construct` 绕过校验，因此在 `invoke_tool` 入口将含内部空白的 `call_id`/`tool_name` 明确作为前置参数违约抛 `ValueError`，正常无内部空白标识路径（含所有合法与非法工具名）均严格返回 `ReadOnlyToolResultDTO`；如上游需放开或统一收紧两份 DTO 约束，留后续契约审批处理。
  2. 本包未运行 `--with-regression` 上游全量历史回归与 `streamable-http` 双模式实证，仍留 T2/V1 统一收口。下一包 **E7**（依赖 E4、E5、E6）前置已全部就绪。

### E7 交接窗口

2026-12-16，E7 已完成实现、七段独立异构验收（L1/L2 分段由 `Codex / gpt-6.3-astra medium` 验收，L3 分段由跨厂商 `Antigravity / gemini-4-neon high` 验收）及离场全量门禁。主调度模型 `Antigravity / gemini-4-neon (medium)`，规划器 `Codex / gpt-6.3-astra (high)`（[E7 阶段只读架构规划](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ae9e732d3-90f8-4d91-9aab-57f52adfb586%3Adelegate-task%3Am4-pkg1-s3-e7-plan-01)），严格按 258K 窗口拆分为 7 段（E7-0 至 E7-6），零静默压缩。经用户书面特批 `E7-mock-diplo` 最小修复 M2 MOCK 询价语义，并获批允许 E7-3/E7-6 升级 L3（`Codex / gpt-6.3-astra high`），E7-5 使用 L1（`Claude_DeepSeek / deepseek-v4.1-flash-1214`），其余分段使用 L2（`Codex / gpt-6.2-sol high`）。输入 HEAD 为 `8d59baab1d93ffe8db1bc162de9c394ac9ea2dbf`，初始 `git status --short` 为空。台账输入 SHA-256 为 `493D2216B2EB1ADA3F1E6BB80234BED35B2E42515A17090CE0608C253BB10B24`，专项验收与 Plan 冻结哈希一致（`81F4082E9E2E097B9350688F4A77A26C860B506EA02237444489F6A8E0F12527`），除用户书面特批 `E7-mock-diplo` 范围内两文件及 E7 专属 `game_adapter/__init__.py`、`tests/run_m4pkg1_tests.py` 登记外，未触碰任何 S1/S2/E1/E2/E3/E4/E5/E6 封版文件、`ports.py`、`schemas/*`、冻结验收原文与 `data/`。

#### E7 分段签结记录（适配 258K 窗口，七段独立异构验收）

| 分段 | 交付范围与执行等级 | 最终异构验收 | 关键核验结论 |
|---|---|---|---|
| E7-0 | `mcp_server/_mock_v2_diplo.py`、`tests/m2/test_m2v2_wpd_diplomacy.py`（特批 `E7-mock-diplo`，L2） | [第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A187e185f-8112-41d7-94fd-4b563ce4eccb%3Adelegate-task%3Am4-pkg1-s3-e7-0-review-02)（Codex `gpt-6.3-astra medium`） | 5 passed，退出码 0。首轮闭环 `ensure_diplomacy_state` 在询价分支中原地替换映射与回写未初始化状态的问题；引入 `_read_diplomacy_state_for_eval` 在深拷贝上规范化键，`evaluate_only=True` 严格返回 `applied=False` 且零副作用（含两种 `close_after`、字符串键及未初始化场景）。 |
| E7-1 | `layer2_local_map.py`、`test_layer2_e7_map.py`、`run_m4pkg1_tests.py` 登记（L2） | [第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A1752a9af-72ce-4528-b4d6-fb4e19402aac%3Adelegate-task%3Am4-pkg1-s3-e7-1-review-02)（Codex `gpt-6.3-astra medium`） | 50 passed，静态 9/9 通过。实现 `InspectLocalMapExtension`，严格校验锚点与完整坐标互斥、越界、8 种图层、有序路径、`focus_refs` 转短码、默认缓存重绘零下行、`refresh_tiles=True` 分页刷新与回执零原图字节。 |
| E7-2 | `layer2_deal_eval_params.py`、`test_layer2_e7_deal_params.py`、`run_m4pkg1_tests.py` 登记（L2） | [第 3 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Abb8f53a2-3028-4b05-a20c-3ca2903a2da4%3Adelegate-task%3Am4-pkg1-s3-e7-2-review-03)（Codex `gpt-6.3-astra medium`） | 34 passed，静态 9/9 通过。首轮闭环 `deal_spec` 与交易条目嵌套 JSON Schema 封闭（三层 `additionalProperties: False`）及原生容器强校验与异常脱敏；递归剥离任意层级 `confirm_token` 与伪造 `evaluate_only`，末尾强制 `evaluate_only=True`，输入不可变，零下行。 |
| E7-3 | `layer2_deal_eval.py`、`test_layer2_e7_deal_invoke.py`、`run_m4pkg1_tests.py` 登记（L3） | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A504aa3e6-8e2e-45c2-bd2c-55efcbfadccd%3Adelegate-task%3Am4-pkg1-s3-e7-3-review-01)（Antigravity `gemini-4-neon high`） | 103 passed，静态 9/9 通过。实现 `EvaluateDiplomaticDealExtension`，锁内至多单次下行 `propose_or_execute_deal`、零核销零重发零降级签约、四态分流、`raw_payload` 与 `ProposeDealResultDTO` 双重精确类型校验（`evaluate_only is True`、`applied is False`、`timed_out is False`）、脱敏故障与 `CancelledError` 透传。 |
| E7-4 | `layer2_adapter.py`、`test_layer2_e7_factory.py`、`run_m4pkg1_tests.py` 登记（L2） | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A7e2d3810-e526-4f96-9ad9-d431b2b0e174%3Adelegate-task%3Am4-pkg1-s3-e7-4-review-01)（Codex `gpt-6.3-astra medium`） | 24 passed，静态 9/9 通过。实现 `create_game_adapter`、`GameAdapterBundle`、`DeterministicGameAdapter`、`AgentReadOnlyToolsAdapter`；逐符号核对三端口十方法（3 同步 + 7 异步）及两异步快照扩展、依赖前校验、共享 `AdapterState`/`WriteConfirmationKernel`/感知/解析器/资产存储、B 端 27 工具副本隔离、构造零拉起与幂等 `aclose()`。 |
| E7-5 | `game_adapter/__init__.py`、`test_layer2_e7_exports.py`、`run_m4pkg1_tests.py` 登记（L1） | [第 2 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A5e70a278-dfbd-4c93-880e-c11a4895f5a8%3Adelegate-task%3Am4-pkg1-s3-e7-5-review-02)（Codex `gpt-6.3-astra medium`） | 6 passed（含封版 `test_public_export_contract`），静态 9/9 通过。在 `__getattr__` 与 `TYPE_CHECKING` 增 4 个 Layer 2 惰性导出并缓存，按用户确认保留原 `__all__`(11)/`LAYER_1_PUBLIC_EXPORTS`(32)/`__dir__()`(43) 零冲突；干净子进程证纯包导入与 `dir()` 零加载 `layer2_*`/`PIL`/禁导包。 |
| E7-6 | `test_layer2_e7_integration.py`、`run_m4pkg1_tests.py` 登记（L3） | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A6e882be3-156a-49b1-a525-491a24285666%3Adelegate-task%3Am4-pkg1-s3-e7-6-review-01)（Antigravity `gemini-4-neon high`） | 4 passed（真 stdio MOCK 集成），静态 9/9 通过。经包级公开工厂实证十方法反射、共享实例、单进程惰性拉起与 `aclose()` 进程树清理；真 `--read-only` MOCK 双角色短码/坐标局部图、多页刷新、PNG 落盘、反例零下行与只读守卫先拦截；真可写 MOCK 透明管道抓包实证双角色恶意注入下恰一次无令牌 `propose_or_execute_deal`、`evaluate_only=True`/`applied=False` 且游戏态零变更。 |

#### E7 工作树输出 SHA-256（`game_adapter` 源码相对 `src/civ5_agent_console/orchestrator/game_adapter`，本台账不自哈希）

| 文件 | SHA-256 |
|---|---|
| `src/civ5_agent_console/mcp_server/_mock_v2_diplo.py` | 3078000DA6952F552A67B0C72C26243841EB0E868CDE444F798366461F81CA2B |
| `tests/m2/test_m2v2_wpd_diplomacy.py` | E89C7CEBCC7201593E81FCF951A68596209F5CB7977964EBA1DD53430626DB2C |
| layer2_local_map.py | 91EF92D8A2842627A1E213A841DEF56F3C6B437E0F4D14C0AB3D511AE5F7E973 |
| layer2_deal_eval_params.py | 0F3AA986CB06D1F33D37C18DE947039ABA2BCA82252DED548891ED8CA84EAE93 |
| layer2_deal_eval.py | C7939CE746624C304B5564B2F30CF2673588E6282D393726FBC2979563576C7A |
| layer2_adapter.py | 9A52B0E1AE7616EED09ECD78E3E8D3BB455612083189E3CFD108A87DD544EB9F |
| `__init__.py` | D1299CD708D6409F4EB99774E49315ED51E70A6AE9082C9B86736A351EE6E011 |
| tests/m4/game_adapter/test_layer2_e7_map.py | C47DC696466606F4A36D7D3019E7899C69892CFF6304EE2F32D7DA6F3A617704 |
| tests/m4/game_adapter/test_layer2_e7_deal_params.py | 08D4DDC1A6E41DE962D0BC1495385A1CB69B6915EC22D90016521AB26069222A |
| tests/m4/game_adapter/test_layer2_e7_deal_invoke.py | AD4E1F26F67C8D6D644F1134AD910C9264028C889783F54B2ECDFBB6F93F2FE7 |
| tests/m4/game_adapter/test_layer2_e7_factory.py | D59E4DE9D944DF085775AB86266136BD20E3B3CF84F4F98CC13EBC4B7862CC31 |
| tests/m4/game_adapter/test_layer2_e7_exports.py | E95571439B7C26DDDAE6EA19E6A7107E46864E84E20159B327E9D32E15C81E43 |
| tests/m4/game_adapter/test_layer2_e7_integration.py | A16ECEF4049B937FC874C25743E22F16ADCF53DF30EA71F0A9327D5177ED473F |
| tests/run_m4pkg1_tests.py | 21767718E9FF0BE1D18881FCCEC42D5E18EA66347F6AB7ECB7CD22DD02BC7E1D |

#### E7 离场全量门禁实测证据

日志位于 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`，每轮独立设置 `TEMP`、`TMP`、`TMPDIR`、pytest `basetemp`（正斜杠路径）、`-p no:cacheprovider` 及 `PYTHONDONTWRITEBYTECODE=1`，未在仓内残留新缓存。

| 命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m2/test_m2v2_wpd_diplomacy.py` | 0，5 passed in 1.86s | cab-e7-final-A | B74BA0F67480CDD741C3BF5466A35BE17EEE4E73545C629ABAB479888EE62B2A |
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all -k layer2` | 0，静态阶段 9/9 通过，1968 passed, 1004 deselected in 169.10s | cab-e7-final-B | DC40441B231F47685E9F2654F39911734DB8D4F7CEAC18643509B522A2D3FB51 |
| `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --filter __s3_nonexistent_case__` | 1（预期，pytest 5 归一化为 1），静态阶段 9/9 通过，2972 deselected in 2.83s | cab-e7-final-C | B29C942CF5A1D82A7F6D01480CA28A79D14A60A6A66E76600A3EC2884942B48C |
| `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m4/game_adapter` | 0，2972 passed in 208.79s | cab-e7-final-D | CD8C2F903323A6A3A30BE6E14894AFA2DCC2B2CBFF6D851818FFCB73D38772B4 |

#### E7 下游交接说明与未决事项

- **不触碰封版文件与特批闭环**：`E7-mock-diplo` 特批仅限 `_mock_v2_diplo.py` 与 `test_m2v2_wpd_diplomacy.py`，随 E7 签结关闭；未修改任何 S1/S2/E1/E2/E3/E4/E5/E6 封版文件、`ports.py`、`schemas/*`、冻结验收原文与 `data/`。
- **下游复用入口（T1 / T2 / V1 就绪）**：
  - `civ5_agent_console.orchestrator.game_adapter` 现已通过 `__getattr__` 完整惰性导出 `create_game_adapter`、`GameAdapterBundle`、`DeterministicGameAdapter`、`AgentReadOnlyToolsAdapter`（保留既有 11/32/43 `__all__`/`LAYER_1_PUBLIC_EXPORTS`/`__dir__()` 契约零冲突），E1 至 E7 全部实现已齐备。
- **未决事项**：
  1. **LIVE/Lua 侧询价 `applied` 语义同步核对（留后续 LIVE 集成/实机阶段）**：本次 `E7-mock-diplo` 仅按最小范围修复了 M2 MOCK 的 `propose_or_execute_deal(..., evaluate_only=True)` 返回 `applied=False` 与零副作用；实机 Lua 侧询价结算此前同样设置 `applied=true`，接 LIVE 实机联调前须同步对齐该契约。
  2. 本包未运行 `--with-regression` 上游全量历史回归与 `streamable-http` 双模式实证，仍留 T1/T2/V1 统一收口。下一包 **T1**（依赖 E1 至 E7）前置已全部就绪。

### T1 交接窗口

2026-12-16 至 2026-12-17，T1 已完成离线契约、故障与反例矩阵补齐、两处真实脱敏缺口退回责任包（E2 故障细节脱敏 + E1/E3 纯 Layer 2 会话级与操作级 SDK 日志脱敏闭环）、九个子段独立验收及离场全量门禁。主调度模型 `Antigravity / gemini-4-neon (high)`，只读盘点 L1（[Part A](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A6f4cc6af-a17d-4584-872b-cf706b22a135%3Adelegate-task%3Am4-pkg1-s3-t1-discover-a-01)、[Part B](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A6f4cc6af-a17d-4584-872b-cf706b22a135%3Adelegate-task%3Am4-pkg1-s3-t1-discover-b-01)），架构规划与两轮动态重规划均由 `Codex / gpt-6.3-astra (high)` 完成（[总规划](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A12d44200-c27e-44a0-b1e0-7dfd0536134a%3Adelegate-task%3Am4-pkg1-s3-t1-plan-01)、[E3 日志泄漏 R1 裁定](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A7dc202dc-f755-4857-963a-2cc5788427b9%3Adelegate-task%3Am4-pkg1-s3-t1-replan-e3-leak-01)、[E1+E3 会话级脱敏 R2 裁定](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A9dbac1b9-4746-4f14-b4bb-0aab5a22e35b%3Adelegate-task%3Am4-pkg1-s3-t1-replan-e3-leak-02)）。执行器方面，T1-2/T1-4/T1-5 由 L1（`Claude_DeepSeek / deepseek-v4.1-flash-1214`）执行，T1-1/T1-3 及 L1 渠道故障后经用户确认替代执行的 T1-6a/T1-6b/T1-7a/T1-7b 由 L2（`Codex / gpt-6.2-sol high`）按单测试文件粒度执行（严控 258K 上下文窗口，零静默压缩）。验收器方面，T1-1 至 T1-5 经 `Codex / gpt-6.3-astra medium` 与 `Claude_DeepSeek / deepseek-v4.1-flash-1214` 双路联合独立验收全 PASS；L1 渠道故障后经用户书面确认，T1-6a/T1-6b/T1-7a/T1-7b 由 `Codex / gpt-6.3-astra medium` 独立验收 PASS 签结。输入 HEAD 为 `a91910ad659cef66868efa23bcd36428763efdc4`，初始 `git status --short` 为空；台账输入 SHA-256 为 `C747FFE9CE1CEEDCB1AC98C2F3AA6E28E5A2B8A34FE243D3E2E05ABD08581730`，冻结专项验收 SHA-256 与 Plan 冻结原文一致（`81F4082E9E2E097B9350688F4A77A26C860B506EA02237444489F6A8E0F12527`）。全程零触碰任何 S1/S2 封版文件、`ports.py`、`schemas/*`、`mcp_server/*`、`mod/*`、冻结验收原文与 `data/`。

#### T1 分段签结记录（适配 258K 窗口，12 份新增离线矩阵 + E1/E2/E3 纯 Layer 2 脱敏闭环）

| 分段 | 交付范围与执行等级 | 最终验收签结 | 关键核验结论 |
|---|---|---|---|
| T1-1 | `layer2_tactical.py`、`layer2_blockers.py`（退回 E2 脱敏修复）、`test_layer2_t1_e2_redaction.py`、`run_m4pkg1_tests.py` 登记（L2） | [Codex R2 洁净复核 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A63b69e66-9255-4184-a115-6153b1e0bc73%3Adelegate-task%3Am4-pkg1-s3-t1-1-review-codex-03) + [DeepSeek R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ab64d6a0b-6717-467a-b656-aeee95670bbb%3Adelegate-task%3Am4-pkg1-s3-t1-1-review-ds-02) | 红测 65 节点检出 49 项明文泄漏；修复后 G1 + E5 关联 5 文件 460 passed，AST `(12, 0, [])`。R1 闭环：固定协议标识（`preview_unit_path` / `BRIDGE_STATUS_INVALID`）抗凭据子串碰撞，及 `layer2_blockers.py` 跨 E5 复用辅助函数 `secret_values=()` 向后兼容。 |
| T1-2 | `test_layer2_e7_factory.py`（修复坏 URL 空转用例）、`test_layer2_t1_boundaries_factory.py`、`run_m4pkg1_tests.py` 登记（L1） | [Codex R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A6fbdae17-fe7e-4bcd-9d77-66f254044941%3Adelegate-task%3Am4-pkg1-s3-t1-2-review-codex-02) + [DeepSeek R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A6fbdae17-fe7e-4bcd-9d77-66f254044941%3Adelegate-task%3Am4-pkg1-s3-t1-2-review-ds-02) | G2 三文件 109 passed，AST `(12, 0, [])`。完整构造配置单字段篡改 URL 真正命中 `field=url` 校验；补齐真实三层模块表/测试顺序表精确对齐、静态输出红线、工厂签名反射、全量反例矩阵及 userinfo URL 离线 `MockTransport` 实证生产 DEBUG 日志脱敏（后续 T1-7a 顺带改走公开保存入口并经复核 PASS）。 |
| T1-3 | `test_layer2_t1_bundle_lifecycle.py`、`test_layer2_t1_bundle_snapshots.py`、`run_m4pkg1_tests.py` 登记（L2） | [Codex R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A61c1d75a-d16e-4b57-97d7-1a121cf176a0%3Adelegate-task%3Am4-pkg1-s3-t1-3-review-codex-02) + [DeepSeek R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A61c1d75a-d16e-4b57-97d7-1a121cf176a0%3Adelegate-task%3Am4-pkg1-s3-t1-3-review-ds-02) | G3 + shared 离线 462 passed，AST `(12, 0, [])`。保留真实 `McpSessionManager` + 内存双向流，验证公开三端口零启动、R1 闭环冷启动 `initialize` 握手期并发单 Owner/单代次、A/B 并发匹配、事件屏障交错、跨 Task 重复关闭与 7 远程方法快速故障、跨局/同回合/异常快照隔离。 |
| T1-4 | `test_layer2_t1_bundle_entities.py`、`test_layer2_t1_bundle_visual.py`、`run_m4pkg1_tests.py` 登记（L1） | [Codex R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Aa96ecb3a-3068-431d-b73a-0549e8394fa6%3Adelegate-task%3Am4-pkg1-s3-t1-4-review-codex-02) + [DeepSeek R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Aa96ecb3a-3068-431d-b73a-0549e8394fa6%3Adelegate-task%3Am4-pkg1-s3-t1-4-review-ds-02) | G4 四文件 161 passed，AST `(12, 0, [])`。覆盖五类六城邦前缀、跨回合与升级编号前后表、下行原值与 `parse_entity_raw_id` 对照、真实 `MediaAssetStore` 旧整数 `.meta.json` 零改写抛 `MediaAssetNotFoundError`、全景/局部 PIL 解码、8 层叠加与河边像素差分；R1 闭环 `bool`/失效缓存写零下行、迷雾格城邦徽标对照及刷新失败前置页注入变更原子性。 |
| T1-5 | `test_layer2_t1_public_queries.py`、`test_layer2_t1_public_tail.py`、`run_m4pkg1_tests.py` 登记（L1） | [Codex R1 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Afcf16e6b-ac89-4278-aaaa-f1508690e824%3Adelegate-task%3Am4-pkg1-s3-t1-5-review-codex-01) + [DeepSeek R1 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Afcf16e6b-ac89-4278-aaaa-f1508690e824%3Adelegate-task%3Am4-pkg1-s3-t1-5-review-ds-01) | G5 六文件 588 passed，AST `(12, 0, [])`，首轮双 PASS。覆盖公开战术 0/1/16/17 与 ETA 原值保留、Lua 24 阻塞逐项单样本零写、收尾四态、`NextTurnSyncResultDTO` 无 `timed_out` 与结算超时解包对照、尾读非 OK 三态、公开 `execute_command(respond_to_diplo_prompt)` 外交应答续等及真实 HTTP 生产日志脱敏。 |
| T1-6a | `test_layer2_t1_public_write_routes.py`、`run_m4pkg1_tests.py` 登记（L2） | [Codex R1 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Aea9034ac-11c4-4f7f-afbd-41433392e488%3Adelegate-task%3Am4-pkg1-s3-t1-6a-review-codex-01) | 四文件 425 passed（新增 101 项），AST `(12, 0, [])`。离线构造 `create_civ5_mcp_server` 独立核对 55 注册工具（26 写 + 25 读 + 4 控制）、13 类 26 写入口双轨参数等价、无实体入口原因标注、逐入口错类与本地前拒原 `command_id`/三假/零下行，及 AST 无 `HighRiskGrantDTO`/漂移检查断言。 |
| T1-6b | `layer2_state.py`、`layer2_write_confirm.py`（退回 E1/E3 纯 Layer 2 修正版路线 A 日志脱敏闭环）、`test_layer2_t1_public_write_confirmation.py`、`run_m4pkg1_tests.py` 登记（L2） | [Codex R1 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A68e62074-8131-4490-b87b-5c3597233bd9%3Adelegate-task%3Am4-pkg1-s3-t1-6b-review-codex-01) + [终版 +3 行 GC 预清理复核 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A280d59d7-999a-424d-9a4d-914f69da469c%3Adelegate-task%3Am4-pkg1-s3-t1-6b-review-codex-02) | 44 新增 + 关联回归合计 1271 passed，AST `(12, 0, [])` 零环路。实测检出 MCP SDK `streamable_http:191/635` DEBUG 日志与取消后迟到 SSE 竞态泄漏确认令牌，经规划器两轮裁定采用纯 Layer 2 依赖倒置方案（E1 会话级白名单重构绑定至 Owner 真正终止 + E3 操作级弱引用动态令牌精确脱敏，零持久化、零封版修改），完整闭环八域确认、首发/二发故障二分、共享未决隔离、迟到 SSE/延迟出站、无键名随机令牌与双实例交错关闭。 |
| T1-7a | `test_layer2_t1_public_read_catalog.py`、`test_layer2_t1_boundaries_factory.py`（userinfo 改走公开保存入口）、`run_m4pkg1_tests.py` 登记（L2） | [Codex R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ae1d36199-36ee-4bd6-ad32-b9904121a24f%3Adelegate-task%3Am4-pkg1-s3-t1-7a-review-codex-02) | 四文件顺序联跑 287 passed，AST `(12, 0, [])`。独立对照真实注册表核验双角色 27 项规格与副本隔离、非法角色拒绝、动态 30 非只读原生工具 + 12 编排禁入名双角色 84 节点零启动零下行；R1 闭环补齐 27 项用途/限制关键词表（1,458/1,458 变异全部拦截）。 |
| T1-7b | `test_layer2_t1_public_read_invoke.py`、`run_m4pkg1_tests.py` 登记（L2） | [Codex R1 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ac6bc7c85-c538-4e7a-86ab-aaedbf5dc98a%3Adelegate-task%3Am4-pkg1-s3-t1-7b-review-codex-01) | G7 九文件严格顺序 725 passed，AST `(12, 0, [])`。覆盖双角色 27 项公开调用、A/B 续等基线隔离、错局/错回合/嵌套自定义 Mapping 拒绝、局部图双锚点/越界/刷新分页、询价恶意注入/异常索令零核销/防签约、五类基础设施故障及 B 原生/局部图/询价三链路真实 HTTP 日志脱敏。 |

#### T1 工作树输出 SHA-256（`game_adapter` 源码相对 `src/civ5_agent_console/orchestrator/game_adapter`，本台账不自哈希）

| 文件 | SHA-256 |
|---|---|
| layer2_state.py | F369D24F45644DC673332270C179916505BFFB82ABC427BA2C55876540816183 |
| layer2_tactical.py | D9BDEBB737FB8523933D1E73DB52892C014AC2BBCD28DB6DB38046D7F6787104 |
| layer2_blockers.py | 586548BEDD8777203C12A037A7905E7358F87541783C5BF02D6768FBE5EEF55C |
| layer2_write_confirm.py | D404560CDBEB0F74DCF209B42F441450E29246724E7AE81ED65A46E5D7D3017D |
| tests/m4/game_adapter/test_layer2_e7_factory.py | 6BDA16EA6690FD1F8ECA59D76A2E95F86F781068A1A3B7EFC73A31F80A318818 |
| tests/m4/game_adapter/test_layer2_t1_e2_redaction.py | CAA0AA8C61CE0A3A5EFD67BCC0EAB710F2A1A7430141AC2591E459ECF3D72223 |
| tests/m4/game_adapter/test_layer2_t1_boundaries_factory.py | 4F7280C95AA978C30EC089053BF4DCAA1169117645F2FB73A58D53B011229219 |
| tests/m4/game_adapter/test_layer2_t1_bundle_lifecycle.py | E749073E5800418CDEA576642E0DA5E38AA62665125B16628D88CD0A1422E0E9 |
| tests/m4/game_adapter/test_layer2_t1_bundle_snapshots.py | 5CC3795743BDCB7A82104B88E150BD7FCE0A96E24E20EE533D576F3A675BA374 |
| tests/m4/game_adapter/test_layer2_t1_bundle_entities.py | 1AA227769F7766C60A403B0B776BA8FA1E3C951132F77260AC582C88D3E7DDC7 |
| tests/m4/game_adapter/test_layer2_t1_bundle_visual.py | EFBBA57461CAF56425ABC99C740A137AB6027093E40B77E9AA756183D8C72A2D |
| tests/m4/game_adapter/test_layer2_t1_public_queries.py | 56CE4016D60B6EF03B0677210D65C97F6CE0E41588B3274D2A094B5E6A9D6E4F |
| tests/m4/game_adapter/test_layer2_t1_public_tail.py | 212980BA3438B4C3A3FB815D92254D3AD062C7E7D85B88EC579EC0BCE426F608 |
| tests/m4/game_adapter/test_layer2_t1_public_write_routes.py | ED183F748AAB64796986779E50B3D1178C3DDBA5897A913B4F4AF4635C02D22C |
| tests/m4/game_adapter/test_layer2_t1_public_write_confirmation.py | 33A7240C62E71BE9562F51DD697066821C0C4702E648248B69849EAB999C8105 |
| tests/m4/game_adapter/test_layer2_t1_public_read_catalog.py | 71CC363B729342928229F5FFADCD3E7E8F2E1F72B90329FE5BEE6A45B2D2AE37 |
| tests/m4/game_adapter/test_layer2_t1_public_read_invoke.py | AC1169E1B3532734CE3EC770B76A3EFFE819B0E92AE18DF9FBA78B62F99262DD |
| tests/run_m4pkg1_tests.py | 533CD71FFAB7C791B4D0970BC3858F54B6DE63A97543A68DC532E5EC6FCC290C |

#### T1 离场全量门禁实测证据（含首轮失败记录与整改复跑）

日志位于 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`，每轮独立设置 `TEMP`、`TMP`、`TMPDIR`、pytest `basetemp`（正斜杠路径）、`-p no:cacheprovider` 及 `PYTHONDONTWRITEBYTECODE=1`，未在仓内残留新缓存。

| 命令与轮次 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| R1 `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all -k layer2` | 0，静态阶段 9/9 通过，2697 passed, 1004 deselected in 246.65s | cab-t1-final-strict-20261217-133324 | 0B60DC34EAA1AF218A5214EE03791E341426051502ABB4F249A0D642FBF3FFEB |
| R1 `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --filter __s3_nonexistent_case__` | 1（预期），静态阶段 9/9 通过，3701 deselected in 4.15s | cab-t1-final-neg-20261217-133324 | D0EE694103F6788271B618F8BAA0185B516FC84C1B0D68BAFB452CF32725B353 |
| R1 `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m4/game_adapter` | 1，2 failed, 3699 passed in 308.98s（`gc_and_record_fields` 遇前序未关闭夹具 GC 清理导致基线偏差，已补 `gc.collect()` 预清理；`test_layer2_e2_mock_blockers_and_cleanup` 遇既有 S1 Windows `process_tree_pids` PID 复用误报，同轮 `--strict-all -k layer2` 已过） | cab-t1-final-full-20261217-133324 | 0FD58E682C0F9A09FC424006A660B961721C71986002F1084F63E97ED478D269 |
| R2 `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all -k layer2` | 0，静态阶段 9/9 通过，2697 passed, 1004 deselected in 255.83s | cab-t1-final2-strict-20261217-134408 | 66766FB84A7C427D68FC610D77C96F66A8995D8A23AFE76A153C1A78C81D1252 |
| R2 `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --filter __s3_nonexistent_case__` | 1（预期，pytest 5 归一化为 1），静态阶段 9/9 通过，3701 deselected in 4.32s | cab-t1-final2-neg-20261217-134408 | 29CB9CDE9FE834E77D01E10CC30231EDF42708828CE670F8A1DF3175C0D6125C |
| R2 `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m4/game_adapter` | 0，3701 passed in 309.46s（0 skipped/failed/error，零告警） | cab-t1-final2-full-20261217-134408 | 147725D6C2702E515640DA9D8756191EE809C8617B4B854E3362E3ED05A0301B |

#### T1 下游交接说明与未决事项

- **不触碰封版文件**：全程零修改任何 S1/S2 封版源码与测试、`ports.py`、`schemas/*`、`mcp_server/*`、`mod/*`、冻结验收原文（SHA-256 保持 `81F4082E...`）及 `data/`；所有 4 处生产脱敏修复均位于 `da30e4e` 后 Layer 2 责任包内（E1 `layer2_state.py`、E2 `layer2_tactical.py`/`layer2_blockers.py`、E3 `layer2_write_confirm.py`）。
- **下游 T2 待实证清单（T1 不以桩替代实机协议）**：
  1. 真实双模式（`stdio` + `streamable-http`）MOCK 进程集成证据、`--strict-all` 全量（含 Layer 0/1/2 真进程）、正负筛选、独立进程树 PID 清理与 `data/` 前后清零实证归 **T2**；
  2. 上游六套历史回归（`--with-regression`）与全仓联动审计留 **V1 / S4-B**；
  3. 历史观察项继续留 V1 跟踪：既有 S1 `test_layer0_integration.py::assert_process_tree_exited` 在 Windows 高频子进程创建下偶发 PID 复用误报（E1 三审与 T1 离场首轮均出现，复跑通过）；旧 `data/runtime/46a1906340/pytest-of-Chen` 目录读取权限限制留 V1 核查。下一包 **T2**（硬前置 T1）现已全部就绪。

### T2 交接窗口

2026-12-17，T2 已完成五个双模式（`stdio` + `streamable-http`）真 MOCK 集成测试分段（共新增 38 个节点，全部经包入口公开工厂 `create_game_adapter` 与真实子进程取证，不接 LIVE）、五段跨厂商独立异构验收（`Claude_JBB / claude-opus-5-5 high` 首轮全 PASS）及离场全量门禁（C0–C4）与清零核验。主调度模型 `Antigravity / gemini-4-neon (medium)`，只读盘点 L1（[T2-0 L1 只读探查](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A53293c53-21ee-49bf-a139-f5bfa21d5042%3Adelegate-task%3A27a1cadb-1b66-4bae-90dc-d19c39956133)），架构规划由 `Codex / gpt-6.3-astra (high)` 完成（[T2-P1 细粒度分段规划](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A2c3782f2-5246-416b-bc26-554c2cda96bd%3Adelegate-task%3A777e8d45-45fa-42cf-82cf-21a8019e18fe)），全部五段执行由 L2（`Codex / gpt-6.2-sol high`）按单测试文件粒度执行（严控 258K 上下文窗口，零静默压缩），离场全量门禁由 L1（[T2 离场全量门禁与清零取证](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A4a3bb960-f279-48a6-985b-82526e5f76ac%3Adelegate-task%3A84867dc5-d0a4-4781-af27-05fa78d37c02)）执行。输入 HEAD 为 `98abc0bde2ab3de2eaf2eb52445eb126480a706b`，初始 `git status --short` 为空；台账输入 SHA-256 为 `6607BF110AA8B87FB31D5E727FBC8189AF31A7C226780C913F43B9A685560B23`，冻结专项验收 SHA-256 与 Plan 冻结原文一致（`81F4082E9E2E097B9350688F4A77A26C860B506EA02237444489F6A8E0F12527`），`default_turn45_ambush.json` SHA-256 为 `5C2908A95A0388E90992A72A0DFFF151789D438A784E5114B8CD33B8EF082EB5`。全程零触碰任何生产源码（`src/`）、S1/S2/E1–E7/T1 封版测试、`ports.py`、`schemas/*`、`mcp_server/*`、`mod/*`、冻结验收原文与 `data/`。

#### T2 分段签结记录（适配 258K 窗口，5 个单文件双模式真 MOCK 集成段，跨厂商首轮全 PASS）

| 分段 | 交付范围与执行等级 | 最终异构验收（Claude Opus 5.5） | 关键核验结论 |
|---|---|---|---|
| T2-1 | `test_layer2_t2_dual_factory.py`、`run_m4pkg1_tests.py` 登记（L2） | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A67994f52-7611-4c91-978d-629f9e1b2c06%3Adelegate-task%3A23401df7-bae0-4a70-8784-c63e3276bea4) | 3 passed（双模式同活），静态 9/9 通过。同一输入快照下 `stdio` 与 `streamable-http` 两个独立真 MOCK 服务同时存活（不同根 PID、进程树不相交），经公开工厂验证零连接惰性、并发首调单 Owner、同步/战术/0-1-16-17 路径预览/分页/PNG 解码与资产落盘业务同构、跨 Task 重复 `aclose()` 零 `CancelScope` 异常与双进程树彻底退出。 |
| T2-2 | `test_layer2_t2_fault_rebuild.py`、`run_m4pkg1_tests.py` 登记（L2） | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A1d4c9ea1-fe68-4dcf-ab0f-541401bc8e55%3Adelegate-task%3Aaab16603-d325-4ec8-9f4f-d4cac2b5372b) | 9 passed，静态 9/9 通过。双模式在真实请求写入管道/套接字后经确定性事件屏障触发首发故障（`confirmation_sent=False`）与二发确认故障（`confirmation_sent=True`、零第三次调用、零重放、零静默重启），验证两代独立进程显式重建对账、未决写不重发，以及 HTTP 5 项合成凭据叠加真实 `confirm_token` 在正常/真超时/断连与 B 端断连下的全链路日志/异常/details/DTO 递归脱敏。 |
| T2-3 | `test_layer2_t2_snapshot_switch.py`、`run_m4pkg1_tests.py` 登记（L2） | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A3105c4f0-d589-493f-97cd-2da12292c1f6%3Adelegate-task%3A7022ea8d-9d95-4b9a-9bf2-a0fb3bdc0d84) | 10 passed，静态 9/9 通过。双模式临时目录保存状态 A（金币 265）、经公开写购地形成状态 B（金币 200）并保存、依次加载 A/B 核对规范化路径/`loaded`/MOCK/`overview` 及重同步真实差异；覆盖同回合/跨局实体（`101 -> 901`）旧缓存/旧索引/旧图引用屏蔽；事件屏障交错在途旧图与加载线性化次序，以及加载下行后强杀真服务屏蔽旧缓存并显式重建恢复，默认 `data/snapshots/` 零写入。 |
| T2-4 | `test_layer2_t2_write_tail.py`、`run_m4pkg1_tests.py` 登记（L2） | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Ab781d483-a633-4bff-a94e-813910ab18b7%3Adelegate-task%3A4a57ed76-1c0a-46c6-b30f-7c443b4d188e) | 6 passed，静态 9/9 通过。双模式核验直接写 1 次下行与购地 2 次自动核销（仅 `confirm_token` 差异）、真实坐标/金币/归属变化与令牌脱敏；关闭 `auto_skip_ready_units` 真得 `BLOCKED_NOT_ENDED` 且清障前重入零新 `end_turn`/零等待、公开 A 写清障并用 `scan_turn_blockers()` 证清后允许新结束推进至 `NEXT_TURN_READY`；覆盖 `--read-only` 前拒、本地非法参数零下行、旧基线防重及真实外交中断补读+公开应答+原基线续等。 |
| T2-5 | `test_layer2_t2_read_isolation.py`、`run_m4pkg1_tests.py` 登记（L2） | [第 1 轮 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A4a3bb960-f279-48a6-985b-82526e5f76ac%3Adelegate-task%3A0d18372b-6f93-4fa5-8cbd-98e5521148d8) | 10 passed，静态 9/9 通过。双模式离线列两角色 27 项目录零启动与真实 `tools/list` 对账；真 `--read-only` 下 2 传输×2 角色×25 项合计 100 次成功下行与领域字段校验、`get_bridge_status` 字段裁剪、`wait_for_next_turn` 限时且不推进 A、禁入写/运维名零下行；短码/坐标局部图分页刷新与 PNG 校验；可写真服务两角色恶意注入下恰 1 次 `propose_or_execute_deal(evaluate_only=True)`、零令牌、`applied=False` 且游戏态零变更，另验 `--read-only` 守卫先拦截。 |

#### T2 工作树输出 SHA-256（仅 5 个新增测试文件与 runner 登记，本台账不自哈希）

| 文件 | SHA-256 |
|---|---|
| `tests/m4/game_adapter/test_layer2_t2_dual_factory.py` | 0F46AD936ACA6D0E1AAAAF46E33B8EE2F0DE4CD75A50FAE89A6161E629F9DA81 |
| `tests/m4/game_adapter/test_layer2_t2_fault_rebuild.py` | C4CF409F19E3D979E9F83FC5BD40B6CBB4213CEB94CC8F7939191C3B9F663C7F |
| `tests/m4/game_adapter/test_layer2_t2_snapshot_switch.py` | 02869F835E742DA0D28F2C19DDDA7B3A6499F49CCC8C5B4A8229D3B3EE49FCBE |
| `tests/m4/game_adapter/test_layer2_t2_write_tail.py` | 2F89ECA1B4BE8B3BF38354CF19CFB8EC1F9466505F9756C9B370AC93B627528B |
| `tests/m4/game_adapter/test_layer2_t2_read_isolation.py` | B16E1B03DF35BDFF8673A56DEFF3167F5EEFC7E7A427E058DB91E8104A840796 |
| `tests/run_m4pkg1_tests.py` | B81EE4D0728DC7DD4C5431630076BB5897AABE1AA2352D637BE0D5FD8606DD33 |

#### T2 离场全量门禁与清零实测证据（C0–C4，含 C4 首轮失败记录与复跑）

日志位于 `C:/Users/Chen/AppData/Local/Temp/<目录>/log.txt`，每组独立设置 `TEMP`、`TMP`、`TMPDIR`、`--basetemp`（正斜杠路径）、`-p no:cacheprovider`、`PYTHONDONTWRITEBYTECODE=1` 及 `NO_PROXY=127.0.0.1,localhost,::1`，未在仓内残留新缓存。源码模块登记表（31：L0=3、L1=6、L2=22）与测试登记表（50，无重复）均与磁盘零双向差集。

| 门禁与命令 | 退出码及结果 | 目录 | 日志 SHA-256 |
|---|---|---|---|
| C0 基线采集与登记表对账 | 0，HEAD `1a49874`（`ai/m4-s3-t2`），Python 3.14.6，冻结验收哈希一致，`data/snapshots/` 17 文件基线就绪 | cab-t2-final-c0-20261217-165525 | 1A7EB766EEA8DE1D18F1D0379AFA4318AB892959DF559A6814D772D3A5BE656A |
| C1 `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py` | 0，静态阶段 9/9 通过，3739 passed in 497.04s（0 failed/skipped/warning） | cab-t2-final-c1-default-20261217-165525 | 48EDD917077278ABC6631EC8766CEE9E37E81B088EB88340F9A65F20362D79AD |
| C2 `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all` | 0，静态阶段 9/9 通过，3739 passed in 508.51s（`-W error` 零告警，含 L0/L1/L2 双模式，T2 命中 38 节点） | cab-t2-final-c2-strict-20261217-165525 | 136556B0074C301D7119ABBEF0223D43F5F436375C1AE244BBD0768EF02B41D7 |
| C3+ `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --strict-all -k layer2` | 0，静态阶段 9/9 通过，2735 passed, 1004 deselected in 430.94s（T2 命中 38 节点） | cab-t2-final-c3pos-layer2-20261217-165525 | 0350AD038090AE6BF9263736E31D96DC9F255A1B52858B069E6C838A5CBC5E84 |
| C3− `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py --filter __s3_nonexistent_case__` | 1（预期，pytest 5 零匹配归一化为 1），静态阶段 9/9 通过，3739 deselected | cab-t2-final-c3neg-nonexistent-20261217-165525 | 75403A51A965AD9691DE214F307E3ECF4D144DB1A2D9C4A720BFE46F6E01EF8B |
| C4 首轮 `.\.venv\Scripts\python.exe -m pytest -v -W error -p no:cacheprovider tests/m4/game_adapter` | 1，1 failed, 3738 passed in 515.54s（`test_layer2_t2_snapshot_switch_inflight[streamable-http]` 主体无异常，清理阶段命中封版 S1 `test_layer0_integration.py` `OpenProcess` WinError 5 PID 退出/复用竞态，同轮无残留进程；该节点在 C1/C2/C3+ 均通过） | cab-t2-final-c4-pytest-20261217-165525 | C15A83FEDF59EF88F01B175F9A3147F7018A0119454D67FA0C3516EAC636906C |
| C4 复跑-单节点 `... test_layer2_t2_snapshot_switch.py::test_layer2_t2_snapshot_switch_inflight` | 0，2 passed in 6.97s | cab-t2-final2-c4-node-20261217-173431 | 2D100ACAAB1A684E33F13B52CCD37EFEAAFBF5EA89DFD33795BC9A62F87ED99E |
| C4 复跑-全量 `.\.venv\Scripts\python.exe -m pytest -v -W error -p no:cacheprovider tests/m4/game_adapter` | 0，3739 passed in 482.84s（0 failed/error/skipped/warning，与 C2 3739 节点集合双向差集为 0） | cab-t2-final2-c4-pytest-20261217-173431 | E7294A26AB855CC9D1A429F361FA03134964900EA33836F317EB4247D56275F1 |
| 收尾清零核验 | 0，`data/snapshots/` 17 文件前后 SHA-256 逐行零变化，`git status` 干净，0 个残留 `civ5_agent_console.mcp_server` 进程 | cab-t2-final-verify-20261217-165525 | A88A8F40E7ED007EB7547878692A8A01983901FB2EE4B612EB5194D8F616CD56（`snapshot_compare.txt`: 3494098A6E17EDF483C4342323092044A2CB34FDA415FF9F00C0AC8B42CCD7FB） |

#### T2 下游交接说明与未决事项（V1 就绪）

- **不触碰封版文件**：全程零修改任何生产源码、S1/S2/E1–E7/T1 封版测试、`ports.py`、`schemas/*`、`mcp_server/*`、`mod/*`、冻结验收原文（SHA-256 保持 `81F4082E...`）及 `data/`。
- **V1 重点关注事项**：
  1. **既有 `data/runtime/` 权限受限目录（H1 签收前提）**：`data/runtime/` 下 5 个历史遗留目录（`46a1906340/pytest-of-Chen`、`633762d6c4/pytest-of-Chen`、`8efd17cdff/pytest-of-Chen`、`m4p2-stage5/p2-accept-dcea9deb/pytest-of-Chen`、`m4p2-stage5/p2-accept-f2362b93/pytest-of-Chen`）存在 Windows `Access is denied`（非 T2 产生，T2 未改权限亦未删除）。V1 正式执行冻结验收 §三 C0 与 §四 H1 全量 `data/` 枚举前须先在具备完整读权限的环境处理或协调基线，严禁跳过拒绝访问项。
  2. **既有 S1 `test_layer0_integration.py` Windows 进程清理竞态（历史观察项）**：C4 首轮 `test_layer2_t2_snapshot_switch_inflight[streamable-http]` 清理阶段再次触发封版 S1 `test_layer0_integration.py` `OpenProcess` WinError 5 竞态（与 E1 三审、T1 离场首轮同类，复跑全量通过，零残留进程），继续留 V1 跟踪。
  3. **上游历史回归与全仓审计**：T2 未运行 `--with-regression` 上游六套历史回归与全仓联动审计，仍按包计划留 **V1 / S4-B** 执行。下一包 **V1**（硬前置 T1、T2）现已全部就绪。

### V1 交接窗口

2026-12-18，V1 已签结。V1-7 R2 两路独立全量终审均通过 `ef8af26`，S3-AC-01 至 S3-AC-10 全部 PASS，已交接至 S4-A（待启动）。执行侧实测以 V1-5 R3b 为准，前轮记录保留供追溯。

#### V1-1 / V1-2 受控升版 v1.1 双审与再冻结登记（2026-12-17）

- 依据用户书面批准的方案 2B，专项验收要求受控升版至 **v1.1**，仅纳入已随 E3/E7 签结关闭的 `P1-CR-02` / `E3-protocol`（`2d1c52d`）与 `P1-CR-03` / `E7-mock-diplo`（`eb0386f`）之 H1 精确审计口径，§二（`S3-AC-01`~`S3-AC-10`）与 §三（C0~C4）原文逐字节未变；上位 `M4-Pkg1验收要求.md` 及 `$e0` 六份再冻结文件零改动。
- v1.0 冻结 SHA-256：`81F4082E9E2E097B9350688F4A77A26C860B506EA02237444489F6A8E0F12527`。
- **v1.1 正式再冻结 SHA-256**：`23DC8B72F508E9B5AC73DF285B82128B4FCFF5831AA2D1BC32560C70F7E0A33B`（锚点提交 `4a09686`，再冻结时间 `2026-12-17T18:22+08:00`，此后严格只读）。
- 变更文件限 `M4-Pkg1-S3验收要求.md`（§一、§四）、`M4-Pkg1任务进度.md`（§六特批追溯）、`M4-Pkg1-S3任务进度.md`（§六 V1 交接窗口）。
- **V1-2 两路独立只读复审结论（同版 `@4a09686`）**：
  - Codex 路（`gpt-6.2-astra high`）：[PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Aed090908-9d92-4675-a36c-e7add659f123%3Adelegate-task%3Am4-pkg1-s3-v1-2-review-codex-01)（0×P0/0×P1/0×P2，核验 §二/§三字节一致、PowerShell 解析 0 错、H1 Git/封版/特批断言全退出 0）
  - CodeBuddy 路（`deepseek-v4.1-flash`）：[PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3Aed090908-9d92-4675-a36c-e7add659f123%3Adelegate-task%3Am4-pkg1-s3-v1-2-review-cb-01)（0×P0/0×P1/0×P2，核验 §二/§三字节一致、PowerShell 解析 0 错、H1 Git/封版/特批断言全退出 0）

#### V1-4 验收证据映射与待回填矩阵

映射以 [专项验收 v1.1](M4-Pkg1-S3验收要求.md) §二至四为准。文件名相对 `tests/m4/game_adapter/`，节点用同文件内的函数名末段定位。E1–E7 与 T1/T2 交接记录用于定位证据。T1 提供离线契约与故障注入，T2 复验真实 `civ5-mcp` MOCK 的 `stdio` 和 `streamable-http`。纯静态项由 runner 与 H1 取证。

命令按冻结原文执行。C1 为 `.\.venv\Scripts\python.exe tests/run_m4pkg1_tests.py` 默认入口，C2 在同入口加 `--strict-all`，C3+ 加 `-k layer2`，C3− 加 `--filter __s3_nonexistent_case__`。C4 为 `.\.venv\Scripts\python.exe -m pytest -v -W error tests/m4/game_adapter`。H1 为 §四历史与范围审计，与 C0 在同一 PowerShell 会话内取得前后清单。C3− 须留「无匹配」非零退出证据，C2 与 C4 须逐节点对账并含真双模式。

每行的「门禁与双审」均待回填。V1-5 登记同版 HEAD、适用命令退出码、收集与实跑节点数和脱敏日志 SHA-256，静态项附检查数，H1 附审计退出码与清单。V1-7 登记 Codex / GPT-6.2-Astra 与 CodeBuddy / deepseek-V4.1-Flash 两个独立只读会话对同版的逐项证据、异议、结论、日期及索引。

| 条款 | 门禁 | T1 离线契约、E1–E7 与上游回归锚点 | T2 真双模式 MOCK 锚点 | V1-5 / V1-7 待回填 |
|---|---|---|---|---|
| S3-AC-01 依赖边界 | C1、C2、C4、H1 | T1-2 `test_layer2_t1_boundaries_factory.py` 的 `registry_modules_match_disk_exactly`、`registry_test_order_matches_disk_exactly`、`registry_no_shared_fakes_directory`、`audit_accepts_compliant_control_package` 与 `audit_detects_output_redline_counterexamples`。S1 `test_layer0_config_protocol.py` 的 `audit_detects_counterexample`、`audit_detects_layer0_reverse_dependency`，E7 `test_layer2_e7_exports.py` 的 `plain_import_stays_lazy`。 | T2-1 `test_layer2_t2_dual_factory.py` 的 `dual_factory_identity` 验真实工厂惰性。静态禁导与干净解释器导入差集由 C1/C2/C4/H1 核验。 | 门禁与双审。附三层登记与源码差集、AST 诊断位置、临时漏登记/反向依赖/动态禁导样本结果、三个独立导入子进程的加载差集。 |
| S3-AC-02 工厂和签名 | C2、C3、C4 | E7/T1-2 `test_layer2_e7_factory.py`、`test_layer2_t1_boundaries_factory.py` 的 `factory_package_entry_signature`、`factory_bundle_reflects_three_ports_and_extensions`、`factory_propagates_perception_config_and_invokes_asset_store`。`factory_rejects_*_before_state` 覆盖缺项/显式 None、同步冒充存储协程、空或非法传输、坏 URL、非正/非有限超时。 | T2-1 `test_layer2_t2_dual_factory.py` 的 `dual_factory_identity`、`dual_factory_parity` 验公开构造、惰性启动和两种传输的业务一致。 | 门禁与双审。附工厂、三端口、十方法与两快照扩展反射表，三同步七异步、快照另两异步，共享对象身份与注入存储调用，配置拒绝矩阵。 |
| S3-AC-03 生命周期 | C1–C4 | E1/T1-3 `test_layer2_shared.py`、`test_layer2_t1_bundle_lifecycle.py` 的 `lazy_start_and_concurrent_response_matching`、`shared_lock_event_interleaving`、`cross_task_close_drains_once`、`fault_latches_until_explicit_rebuild`。S1 `test_layer0_integration.py` 回归并发、故障重建与进程回收。 | T2-1 `test_layer2_t2_dual_factory.py` 的 `dual_factory_identity` / `dual_factory_close`。T2-2 `test_layer2_t2_fault_rebuild.py` 的 `fault_rebuild_explicit`。T2-3 `test_layer2_t2_snapshot_switch.py` 的 `snapshot_switch_inflight` / `snapshot_switch_inflight_unknown_load`。 | 门禁与双审。附零启动、Owner 数、并发响应 ID、同步/读档/确认/关闭事件顺序与超时上界、PID 与子树前后清单、故障至显式重建的请求计数。 |
| S3-AC-04 协议和脱敏 | C2–C4 | S1 `test_layer0_config_protocol.py` 核验 OK、CONFIRM_REQUIRED、READ_ONLY_BLOCKED、BUSINESS_REJECTED，含 `legal_business_dtos_stay_ok_under_is_error_false`、`timed_out_unit_action_validates_against_real_dto`、`corrupted_or_unexpected_payloads_fail_closed`。E2/T1-1 `test_layer2_t1_e2_redaction.py` 的 `protocol_fault_redaction`，E3/T1-6b `test_layer2_t1_public_write_confirmation.py` 的 `fault_matrix` / `http_redaction*`，E5/T1-5 `test_layer2_t1_public_tail.py` 的 `protocol_timed_out_contract` / `real_timeout_faults`。 | T2-2 `test_layer2_t2_fault_rebuild.py` 的 `first_send` / `confirmed` / `redaction` 实证首发与二发断连、HTTP 真超时及 A/B 递归脱敏。T2-4 `test_layer2_t2_write_tail.py` 的 `direct_confirm` / `guard` 对照确认成功、只读守卫与业务结果。 | 门禁与双审。附业务 DTO 类型与故障位、`INVALID_PARAMS`/规则前拒及 EOF/`BRIDGE_UNAVAILABLE`/`RPC_TIMEOUT`/坏 JSON/错型各注入结果、异常与嵌套 details/文本/日志的凭据和令牌零泄漏扫描。 |
| S3-AC-05 实体 | C2–C4 | E1/E4/T1-4 `test_layer2_t1_bundle_entities.py` 的 `five_kinds_and_forms_matrix`、`write_downlink_equals_parsed_raw_id`、`cross_turn_n_n1_n2_rescan_and_switch`、`fog_retreat_and_reappear`、`death_never_reused`、`same_id_upgrade_arrow_only_current_turn`、`changed_id_upgrade_inheritance`。`upgrade_conflict_never_rebinds`、`counterexamples_rejected_zero_write`、`legacy_integer_metadata_rejected_without_migration` 验冲突、非法实体与旧资产拒绝。 | T2-1 `test_layer2_t2_dual_factory.py` 的 `parity` 验短码与整数双轨同构。T2-3 `test_layer2_t2_snapshot_switch.py` 的 `identity` / `inflight_unknown_load` 验同回合及跨局旧索引、缓存和图引用屏蔽。 | 门禁与双审。附 U/E/C/X/S、六城邦前缀、未知人口及旧/M2 复合串对照，编号和索引前后表、下行原值与 `parse_entity_raw_id` 对照，旧资产无迁移证据。 |
| S3-AC-06 视觉 | C2–C4 | S2 Layer 1 视觉回归，E2/E7/T1-4 `test_layer2_t1_bundle_visual.py` 的 `overview_and_local_png_metadata_match`、`multipage_overview_covers_all_tiles`、`river_edges_change_pixels`、`each_tactical_overlay_changes_pixels`；`local_refresh_second_page_failure_is_atomic`、`wrap_seam_second_window_failure_is_atomic`、`fog_hidden_enemy_and_badge_never_leak`、`no_global_numeric_hud`、`digest_health_snapshot_isolation_and_no_png_bytes` 验刷新回滚、遮罩、摘要同源、返回副本与 DTO 边界。 | T2-1 `test_layer2_t2_dual_factory.py` 的 `parity`，T2-5 `test_layer2_t2_read_isolation.py` 的 `map`，验真分页、全景/局部解码与短码、坐标刷新。 | 门禁与双审。附页轨迹（每页 ≤400、无漏格）、视口/短码/图引用及 PNG 魔数与解码尺寸，E/SE/SW 河边、八种叠加、迷雾及无 HUD 像素反例。 |
| S3-AC-07 A 查询、收尾和快照 | C2–C4 | E2/E5/T1-5 `test_layer2_t1_public_queries.py` 的 `tactical_target_batch_matrix` / `tactical_*_response_defects_fault`、`blockers_lua_enum_list_independent` / `blockers_all_24_enums_single_blocker_scan`，连同占领、重扫和未知阻塞反例。`test_layer2_t1_public_tail.py` 核验四态、确认一次、超时/倒退/缺弹窗、外交续等与重建防重。E1/T1-3 `test_layer2_t1_bundle_snapshots.py` 核验保存与加载、旧图交错和未知回执隔离。 | T2-1 `test_layer2_t2_dual_factory.py` 的 `parity` 实证完整同步与路径预览。T2-4 `test_layer2_t2_write_tail.py` 的 `blocked_clear` / `guard` 实证阻塞、推进、外交中断与续等。预算耗尽的 `WAIT_HEARTBEAT_TIMEOUT` 由 T1 `wait_heartbeat_timeout_and_resume` 取证。T2-3 `test_layer2_t2_snapshot_switch.py` 的 `roundtrip` / `identity` / `inflight` / `inflight_unknown_load` 实证临时快照 A/B、切换与未知加载。 | 门禁与双审。附 0/1/16/17 目标、Lua 24 单阻塞及占领计数，四态的离线/真进程来源、原始调用顺序/次数/序号与 DTO 摘要，清障前后、快照路径、loaded、overview 与旧视图屏蔽证据。 |
| S3-AC-08 A 写 | C2–C4 | E3/E4/T1-6a `test_layer2_t1_public_write_routes.py` 的 `registered_contract`、`direct_success`、`false_domain_success`、`wrong_category` / `precheck_matrix`；E5/T1-5 的 end_turn 补齐收尾域。T1-6b `test_layer2_t1_public_write_confirmation.py` 的 `all_domains`、`first_rejection`、`fault_matrix`、`cancellation` / `shared_isolation` 核验八域确认、确认位、未决隔离与零重放。 | T2-4 `test_layer2_t2_write_tail.py` 的 `direct_confirm` / `guard` 验单次直接写、两次购地核销、真实游戏态变化与前拒零下行。T2-2 `test_layer2_t2_fault_rebuild.py` 的 `first_send` / `confirmed` / `explicit` 验双模式首发/二发故障、零第三次调用及重建不重发。 | 门禁与双审。附独立注册 13 类/26 入口与八域覆盖、实体双轨/参数差集、回执三位与领域状态前后、`confirmation_sent`、故障阶段和精确下行次数。 |
| S3-AC-09 B 隔离 | C2–C4 | E6/E7/T1-7a `test_layer2_t1_public_read_catalog.py` 的 `names_and_role_parity`、`schema_matches_contract`、`deep_copy`、`invalid_role` / `forbidden_tool`；T1-7b `test_layer2_t1_public_read_invoke.py` 的 `all_tools`、`wait_preserves_a_tail_baseline`、`rejects_wrong_context` / `rejects_invalid_arguments`、`local_map_*`、`deal_never_applies_or_confirms` / `fault_matrix`。 | T2-5 `test_layer2_t2_read_isolation.py` 的 `catalog` / `native` / `map` / `deal` 对照真 `tools/list`、双传输双角色各 25 原生只读调用、局部图及可写服务强制询价。T2-2 `test_layer2_t2_fault_rebuild.py` 的 `redaction` 含 B 端断连。 | 门禁与双审。附 27 项规格、100 次合法下行及结果、禁入零下行和双假/基础设施故障位，A 进度隔离，局部图分页及恶意询价下行一次、无令牌、`applied=False` 与游戏态对照。 |
| S3-AC-10 可维护性与门禁 | C1–C4、H1 | `tests/run_m4pkg1_tests.py` 的 `docstring_coverage` / `runner_docstring` 与 T1-2 `test_layer2_t1_boundaries_factory.py` 的 `registry_test_order_matches_disk_exactly`。复核包计划 §七 Plan/S1/S2、S3 Plan 批准和冻结先于编码，按 H1 对三锚点与两项已关闭特批逐提交审计。 | T2 五文件在 runner 完整登记。正式复验核对 C2/C4 覆盖、C3+ 命中 Layer 2 及 C3− 仅因无匹配退出。参照 T2 离场记录复核真双模式节点、前后清单及进程清理。 | 门禁与双审。附 docstring AST 分母/分子/遗漏名单及职责与原因抽查、C2/C4 节点差集、C3− 退出原因、H1 封版与例外补丁、C0/H1 全仓及 data 清单。 |

- 《[M4-Pkg1功能与调用接口说明书](M4-Pkg1功能与调用接口说明书.md)》为 1660 行阶段稿，V1-3a / V1-3b 异构验收已通过。编制提交 `1186217`，SHA-256 `720DE11ED95F90CCC990D7C18DFE145EE4E3B10EA5C2EE3984F9194791A84B07`。
- 仓外包级进度差异草案位于 `C:\Users\Chen\AppData\Local\Temp\cab-v1-4-draft\pkg1_progress_diff.md`，SHA-256 `C5488561A2CDAEBD292F5FF024D1CA371DD60B3F6C4FBFCD13A3FC0007451EA9`。V1-8 已按下方 R2 候审锚点所列新版草案核销占位符并回写。

#### V1-5 / V1-6 全量实测、失败复跑与 H1 审计证据（待双审）

**V1-5 R1 首轮实测与失败保留（2026-12-17）**

- 实测 HEAD `08f219e67ed895b4e77a877e57136e8d556dbb3f`，Python 3.14.6、PowerShell 7.6.9，会话 PID `14540`。下表日志路径相对 `C:\Users\Chen\AppData\Local\Temp\cab-v1-5-evidence`。
- C0 基线采集成功。C1 默认入口、C2 严格全量各通过 3739 节点。C3+ 的 Layer 2 筛选通过 2735 节点，取消选中 1004 节点。C3- 的空匹配反例退出 1，3739 节点全部取消选中，符合预期。
- C4 退出 1，结果为 `3738 passed, 1 failed`。失败节点为 `test_layer0_integration.py::test_real_snapshot_and_business_outcomes`，当轮复验在 C4 停止。R1 原始失败日志与取证文件按原哈希保留。

| 阶段 | 退出码 | 耗时（秒） | 结果 | 日志路径 | SHA-256 |
|---|---:|---:|---|---|---|
| C0 | 0 | 1.564 | 基线采集 | `c0_baseline.log` | `377AC4F3F40D20D9773CF3124A4002BA7599064A8359694D77600219D57254AE` |
| C1 | 0 | 521.538 | 3739 通过 | `c1_default.log` | `83A52B92AF1DCF265E39D52F763BE637F5C2418FFE2DEFF3839A404694644AA7` |
| C2 | 0 | 518.055 | 3739 通过 | `c2_strict_all.log` | `6C48C48CBB56F3A31D8709D58671B8000A5B9A10B835E0E0C729112CF583E5E4` |
| C3+ | 0 | 437.736 | 2735 通过，1004 取消选中 | `c3_pos_layer2.log` | `3F015D579844B9BF085CA408AD11CC976B202176D4256BF2FEFDFCF1EF4C11CA` |
| C3- | 1 | 21.672 | 0 选中，3739 取消选中（预期） | `c3_neg_nonexistent.log` | `BB0453040D470E4391C053FB6E34AB1F6A9932735D59941D17FBC67DC9A34A3E` |
| C4 | 1 | 482.687 | 3738 通过，1 失败 | `c4_pytest.log` | `E9D4C0CC4659F9DBE000738E32915589E5ECB9A962EE49C05C9DD6DDB8C4E768` |

- 进程根因见 R1 的 `c4_failure_processes.json` 和 R2 的 `r1_pid_identity.json`。两份取证记录显示 `civ5_agent_console.mcp_server` 残留为 0，失败报出的 17 个 PID 全部匹配 `msedge.exe`（17/17，100%）。该 Edge 进程树最早于北京时间 13:22:27 启动，17 个匹配进程的创建时间最晚为 20:48:08。Windows 将 Edge 进程树的旧父 PID `22684` 复用给单测子进程，封版 S1 测试按 PID 识别进程树时未校验 `CreationDate`，触发 PID 复用假阳性。

| 取证文件 | 所在轮次 | SHA-256 |
|---|---|---|
| `summary.md` | R1 | `E1EFCB7C4109B26E93B746598D063701282221F082D514C900362588724E9F22` |
| `driver_error.log` | R1 | `FD135827104610FFFB07DB62A3034E48085DD120EDF5FDBC1391A4BD77D81514` |
| `c4_failure_processes.json` | R1 | `A74AAA0DB054DD128AAA20B8396D7315E875020EF8D259FADFC9735721B7ABA2` |
| `c4_first_failure_seen_processes.json` | R1 | `2DAC4348AB488344FAC87EE8BBF1285E321F6F26D117800DAD6F91CC719CE6E9` |
| `r1_pid_identity.json` | R2 | `E114D68A3D2E164517957C4152FD0296445B1A5788E588E4DBF951876704EDCE` |
| `r1_preservation.json` | R2 | `CC84415FE2699A56D8B5B930BDA93D6E215C04EE1322FD7820CD82C72C07A008` |

**V1-5 R2 同会话复跑与 H1 审计（2026-12-17）**

- 单节点复跑、C0 至 C4 与 H1 均在 PowerShell 7.6.9 同一会话（PID `18848`）中执行，使用 Python 3.14.6。执行前后 HEAD 均为 `08f219e67ed895b4e77a877e57136e8d556dbb3f`。冻结验收要求 v1.1 前后 SHA-256 均为 `23DC8B72F508E9B5AC73DF285B82128B4FCFF5831AA2D1BC32560C70F7E0A33B`，实测快照 SHA-256 为 `5C2908A95A0388E90992A72A0DFFF151789D438A784E5114B8CD33B8EF082EB5`。
- 单节点复跑复验 R1 的失败节点。C1、C2、C3+、C3- 的 runner 静态阶段均为 9/9。C3- 的 `__s3_nonexistent_case__` 零匹配按预期退出 1。下表日志路径和后续 R2 证据文件路径相对 `C:\Users\Chen\AppData\Local\Temp\cab-v1-5-r2-evidence`。

| 阶段 / R2 证据编号 | 退出码 | 耗时（秒） | 通过 | 选中 | 收集 | 取消选中 | 日志路径 | SHA-256 |
|---|---:|---:|---:|---:|---:|---:|---|---|
| R2 单节点 / `R2-NODE` | 0 | 8.187 | 1 | 1 | 29 | 28 | `r2_node_check.log` | `1D7D0901339CF636751B72C1FF34B179B3EE34DF054E4024434E36A5F86D1361` |
| C0 / `R2-C0` | 0 | 1.286 | — | — | — | — | `c0_baseline.log` | `076DF6AA2E7F5BEC8D59F266CB93C1D7EEF0E391E932465CA75171FF317A7496` |
| C1 / `R2-C1` | 0 | 511.832 | 3739 | 3739 | 3739 | 0 | `c1_default.log` | `1D3225569C35C690B2D149B1FCC0254DF01ADBC41D991D44DB79453EC37962DE` |
| C2 / `R2-C2` | 0 | 527.605 | 3739 | 3739 | 3739 | 0 | `c2_strict_all.log` | `7948938BE3D2BEA7EDD337410A41F073CAA85AB82728782BE69C889B55A3FF1B` |
| C3+ / `R2-C3+` | 0 | 458.451 | 2735 | 2735 | 3739 | 1004 | `c3_pos_layer2.log` | `E3330726169B931C5C42F1D297DCFC358B31223F9CFB0FC11DC51768FDFD0207` |
| C3- / `R2-C3-` | 1 | 22.161 | 0 | 0 | 3739 | 3739 | `c3_neg_nonexistent.log` | `8FA6865A37DFF8DC50F81186E3BB80C0B3AB5A7D9914B8EEAA992EF440304EF8` |
| C4 / `R2-C4` | 0 | 505.093 | 3739 | 3739 | 3739 | 0 | `c4_pytest.log` | `2FD1934ADDA6EF016B3215EB1519A25460A5F69AC1FE7C132B02AA766EA6A0A6` |
| H1 / `R2-H1` | 0 | 2.166 | — | — | — | — | `h1_audit.log` | `83E0C969231160092A254DC6436943F0D2E0B45B70826ED76B33FE902B853E2B` |

- `R2-C2` 与 `R2-C4` 各通过 3739 个节点。节点清单双向差集均为 0，两边各含真实 MOCK `stdio` 12 个、`streamable-http` 12 个、双传输工厂 3 个 T2 节点。对账见 `c2_vs_c4_nodes.json`（SHA-256 `C2C763B62410081322031366BB94B69A9126E52CDAC1750E79D1C05889D40CC2`）。`c2_nodes.txt` 与 `c4_nodes.txt` 的 SHA-256 均为 `7F831DC1B45F7FB6EB52F5C8932D87CD25A3449EC9FBAE6554B45AE6139B79F5`。
- `R2-H1` 的全量 Git、封版、3 个特批文件补丁和 `$e0` 六文件断言均通过。审计锚点为 `$base=8ec5f08`、`$start=da30e4e`、`$e0=beee221774cdb4ee64fe922a2c7eb39eca65ab66`。`h1_scope.json` 登记包级 46 个、S3 级 28 个含路径的提交，工作区状态项为 0，包级历史、S3 历史和工作区越界均为 0。
- `R2-C0` 与 `R2-H1` 的 `$beforeRepo` 和 `$afterRepo` 差集为 0（`c0_repo_before.txt`、`h1_repo_after.txt` 的 SHA-256 均为 `D5BD656BC473DB11F18AF10970AE8E0EA12E8F90CF98D664EF354D0BB1189DFF`）。`$beforeData` 和 `$afterData` 差集为 0（`c0_data_before.txt`、`h1_data_after.txt` 的 SHA-256 均为 `AF9F6BABA4E82AE1C9B89E80185E6E431572C501AA9BD3E52C5C7D068E4E9AC4`）。
- 单节点复跑前、C0 基线与收尾的 `civ5_agent_console.mcp_server` 残留进程计数均为 0。对 30 个证据文件扫描 140 个合成凭据值，泄漏命中为 0，另有 65 行同名路径或节点 ID 已按字段复核。

| H1 审计及汇总文件 | SHA-256 |
|---|---|
| `h1_scope.json` | `A7965BF98CAAE4884410B5806838C5FB50B517BD98C28B92745829B488B85460` |
| `h1_scope.log` | `45C2B13F078C1DA3B74BD73395897F668F7C7338C0E9F37786E51E95BDE59570` |
| `h1_scope_history.tsv` | `14E7A178EB272A08987565D1093EFA481E8C011E168DFC8DC00CC252280CD64E` |
| `h1_e0_schema_patch.txt` | `D39F2BCFF2F5C9D0EAD2BDEADAD532FD2AFEA841465CA965D8F80250DF0F0C1B` |
| `h1_e3_protocol_patch.txt` | `ABE3594FEB69F7C687261EB3AE341E5F413741BEDE587C0357DFBCE1035C18CB` |
| `h1_e7_diplo_patch.txt` | `A6907882EC2F048C81C9071AD26A533D6F00FE557DB3FB48C0E01B00DEDF4338` |
| `end_processes.json` | `25A5C633DDDAE169F70818DCFBB266F4438B92DA759935DA4462CB47CD79AE44` |
| `summary.json` | `8A651CAD676AF650CFD61858ADA6D37B55B5E0FBAAFA3B61EAA6B424ED6D117D` |
| `summary.md` | `EF42C89C1F89B6DB00FBC2D4FB2E253384CD2AA9538E00D5B9B01F5DE9D46280` |

**V1-7 R1 两路独立只读复审候审锚点（历史）**

| 候审对象 | 版本或路径 | SHA-256 |
|---|---|---|
| 冻结验收要求 | `M4-Pkg1-S3验收要求.md` v1.1（`4a09686`） | `23DC8B72F508E9B5AC73DF285B82128B4FCFF5831AA2D1BC32560C70F7E0A33B` |
| 接口说明书阶段稿 | `M4-Pkg1功能与调用接口说明书.md`（1660 行，`1186217`） | `720DE11ED95F90CCC990D7C18DFE145EE4E3B10EA5C2EE3984F9194791A84B07` |
| 仓外包级进度差异草案 | `C:\Users\Chen\AppData\Local\Temp\cab-v1-4-draft\pkg1_progress_diff.md` | `C5488561A2CDAEBD292F5FF024D1CA371DD60B3F6C4FBFCD13A3FC0007451EA9` |

V1-7 由 Codex 与 CodeBuddy 分别基于同一 V1-6 归档提交、上表三项锚点和 R1/R2 证据独立复审。逐条证据、异议、结论及日期待两路回填。

#### V1-7 R1 打回整改（V1-7-fix）与 V1-5 R3b 全量复跑证据（2026-12-17 ~ 2026-12-18，待 R2 双审）

**V1-7 R1 审查记录**

Codex 路（`gpt-6.2-astra high`）对 `@e77335d` 给出 [Codex R1 REJECT](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A63449c7f-6b55-495f-b6b0-dd07edcfa7df%3Adelegate-task%3Am4-pkg1-s3-v1-7-review-codex-01)，共 0×P0、1×P1、0×P2。唯一 P1 出现在 C2 的 `test_layer2_t2_write_tail_guard[stdio]`。该节点触发 Windows 进程退出断言，T2 清理还复用了 S1 仅按 PID 终止进程的函数，Windows 复用 PID 时可能误报残留或误杀无关进程。

**V1-7-fix 整改与联合验收 PASS**

- `5be90d8` 新增 `tests/m4/game_adapter/_layer2_process_guard.py`。守卫在同一句柄上用 `GetProcessTimes` 核对 `creation_time_100ns` 并执行终止，消除本次检查与终止之间的竞态（TOCTOU）。广度优先遍历（BFS）只沿 `child_creation >= parent_creation` 的父子关系展开，排除父 PID 复用前已存在的进程，消除该路径的误杀与误报。同目录新增 `test_layer2_process_guard.py`，6 项单测已登记到 `tests/run_m4pkg1_tests.py`。
- `c9a86ab` 迁移全部 5 个 T2 测试文件，`2f0f501` 迁移 4 个 E 系列集成测试文件。Layer 2 对旧进程清理接口的引用清零，封版 S1 与 `src/` 均无改动。
- 因额度限制，用户书面指定后续执行器为 `codex / gpt-6.3-astra`，联合验收器为 `Claude_JBB / claude-opus-5-5` 与 `Claude_DeepSeek / deepseek-v4.1-flash-1214`。两路对 `@2f0f501` 独立验收整改，首轮均通过，见 [Opus 5.5 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A2f00ae93-ce7e-4f2d-919f-fce19157c422%3Adelegate-task%3Am4-pkg1-s3-v1-7-fix-review-opus-01) 与 [DeepSeek PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A2f00ae93-ce7e-4f2d-919f-fce19157c422%3Adelegate-task%3Am4-pkg1-s3-v1-7-fix-review-ds-01)。该结论仅覆盖 V1-7-fix。

**V1-5 R3b 全量实测证据**

2026-12-18 08:40:26 至 09:03:32（UTC+08:00），同一 PowerShell 7.6.9 会话（PID `4168`）使用 Python 3.14.6 执行 C0 至 H1，耗时 1385.507 秒。实测 HEAD 为 `d8a25586220e213c39ce0ceff56cf6dbd49d97d1`（`d8a2558`）。下表及汇总文件均位于 `C:/Users/Chen/AppData/Local/Temp/cab-v1-5-r3b-evidence/`，命令见 V1-4 矩阵。

| 证据编号 | 退出码 | 耗时（秒） | 收集 | 通过 | 取消选中 | 告警 | 日志 | SHA-256 |
|---|---:|---:|---:|---:|---:|---:|---|---|
| `R3b-C0` | 0 | 0.74 | — | — | — | — | `c0_baseline.log` | `861AB53E54272B3E0E88D48D5DC610BD04BEF9E1908EB5EB390A5F3FD03302A6` |
| `R3b-C1` | 0 | 353.341 | 3745 | 3745 | 0 | 0 | `c1_default.log` | `8B5C0C9C29A2524297C1A2B030FE65BBFDD14ECE2357EAAEB0977EDD4C9C455F` |
| `R3b-C2` | 0 | 356.314 | 3745 | 3745 | 0 | 0 | `c2_strict_all.log` | `8F285C142C580C8C066C43A5D6380436446BC92CDAEF9144C9E8819A633F95C9` |
| `R3b-C3+` | 0 | 316.696 | 3745 | 2741 | 1004 | 0 | `c3_pos_layer2.log` | `9186EE68D00D0F9DAFDC295337E0BC93982901827F36CD2EEE33F607C62B47A0` |
| `R3b-C3-` | 1 | 6.99 | 3745 | 0 | 3745 | 0 | `c3_neg_nonexistent.log` | `9BD946AE7EDA57CE6AC9F2200531097FCC97CD5479D1C5E74B7B62768C9451C8` |
| `R3b-C4` | 0 | 349.416 | 3745 | 3745 | 0 | 0 | `c4_pytest.log` | `B152ED04196AD276E1C30FCCBEFD78D1CD5398EA2A2DC32A3D8CAD08395EC70C` |
| `R3b-H1` | 0 | 1.941 | — | — | — | — | `h1_audit.log` | `F8FE1AF664F00A37601ED187E3A63BBC628DA80AB2422115D6BDEB46F06B4A20` |

- C1、C2、C4 各通过 3745 个节点。C1 与 C2 对称差集为 0，C2 与 C4 双向差集均为 0（`c2_vs_c4_nodes.json`）。按 C2 节点名筛选 `layer2` 得到 2741 项，与 C3+ 实跑数一致。C3− 仅因 `__s3_nonexistent_case__` 零匹配退出 1，符合预期。
- C0 与 H1 对账时，全仓清单前后各 13,479 行，`data/` 清单前后各 620 行，两组差集均为 0。H1 逐提交核验包级 50 个、S3 级 32 个提交，按已签结的整改范围纳入专项测试辅助文件 `_layer2_process_guard.py`，无越界，待核查项为空。
- C0 与 H1 独立查询的 MCP 服务进程均为 0。运行中按 450 ms 抽样，可能漏采短时进程。对 21 份取证文件使用通用规则及 148 个合成值扫描，凭据泄漏命中 0 处。

| R3b 汇总文件 | SHA-256 |
|---|---|
| `summary.json` | `CCA843B15E9B885FEAB6BE2604EBD16CEE244556A9B85BB2773C6BE5529B77BA` |
| `summary.md` | `928AF14CBA1DCE7B952ED08171F2D429E666CE7327EDA9609A080B186C1D825A` |

**V1-7 R2 候审锚点**

以本次 V1-6 R2 归档提交为两路共同候审版本。其父提交 `7d03e28` 与实测提交 `d8a2558` 文件树一致，本次仓内仅更新本台账 §六。下表草案哈希取代 V1-4 与 V1-7 R1 记录中的历史值。

| 候审对象 | 版本或路径 | SHA-256 |
|---|---|---|
| 冻结验收要求 | `M4-Pkg1-S3验收要求.md` v1.1（`4a09686`） | `23DC8B72F508E9B5AC73DF285B82128B4FCFF5831AA2D1BC32560C70F7E0A33B` |
| 接口说明书阶段稿 | `M4-Pkg1功能与调用接口说明书.md`（1660 行，`1186217`） | `720DE11ED95F90CCC990D7C18DFE145EE4E3B10EA5C2EE3984F9194791A84B07` |
| 仓外包级进度差异草案 | `C:/Users/Chen/AppData/Local/Temp/cab-v1-4-draft/pkg1_progress_diff.md` | `F74FE895102C239909F08CE98D35C28821BB8A24DF4996E83A6B45094BD22475` |

#### V1-7 R2 最终联合全量双审双 PASS 签结与 S4-A 交接（2026-12-18）

经用户 2026-12-18 书面授权，联合验收组合调整为 `Codex / gpt-6.3-astra high` 与 `Claude_JBB / claude-opus-5-5`。两路均以 `ai/m4-s3-v1` 的 `ef8af26` 为共同受审提交，各自在同一 PowerShell 会话内独立跑完 `C0 → C1 → C2 → C3+ → C3− → C4 → H1`，并逐项复核 S3-AC-01 至 S3-AC-10。与 R3b 实测提交 `d8a2558` 相比，`ef8af26` 仅更新本台账。双审结论登记于 `0d9533d`。

两路各自的 C0、C1、C2、C3+、C4、H1 均退出 0。C1、C2、C4 各通过 3745/3745 项，零告警，C2 与 C4 节点双向差集为 0。C3+ 通过 2741 项，C3− 仅因零匹配退出 1。两路全仓及 `data/` 前后清单差集均为 0，MCP 进程残留均为 0。

| 独立终审与线程 | 十项复核结论与异议 | 独立证据目录及核验结果 | SHA-256 |
|---|---|---|---|
| `codex / gpt-6.3-astra high` · [Codex R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A440220d9-9e1c-441c-b7ac-17198bedd43f%3Adelegate-task%3Am4-pkg1-s3-v1-7-r2-review-codex-01) | `VERDICT: PASS @ef8af26`，10/10 PASS，0×P0/0×P1/0×P2 | `C:/Users/Chen/AppData/Local/Temp/cab-v1-7-r2-codex/`，全仓 13479 项、`data/` 620 项，64 份证据未发现凭据泄漏 | `SHA256SUMS.txt` 全值 `6F043A0F7C4CC72FADB75976CC8F853BFB773430D2ACAC027834F21C4686CE5C` |
| `Claude_JBB / claude-opus-5-5` · [Opus 5.5 R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A5ca23e81-041c-4d7d-a989-cddbbc92f3c2%3Adelegate-task%3Am4-pkg1-s3-v1-7-r2-review-opus-03) | `VERDICT: PASS @ef8af26`，10/10 PASS，0×P0/0×P1/0×P2 | `C:/Users/Chen/AppData/Local/Temp/cab-v1-7-r2-opus3/`，9 份日志未发现凭据泄漏 | `SUMMARY` 前缀 `fd67d120...` |

**S4-A 已就绪，待启动。** [包级进度 §七](M4-Pkg1任务进度.md) 已登记 S3 结项，S4-A 按包验收 v1.1 复核专项和契约。本次仅签结 S3，未代签 S4/S5，未填写包验收签收表或回写模块总表，接口说明书保留阶段稿。

### V1 专项签收索引

下列证据编号对应上方 V1-5 R3b 日志表（全量 3745 节点）。各项两路结论与日期列于第三列，独立终审报告及指纹见上节。

| 条款 | 状态 | 测试节点、证据、反例、两路结论与日期 |
|---|---|---|
| S3-AC-01 | PASS | `test_layer2_t1_boundaries_factory.py` 的模块/测试登记、合规包及漏登记/反向依赖/动态禁导反例，`test_layer0_config_protocol.py` 的边界反例，`test_layer2_e7_exports.py` 惰性导入和 `test_layer2_t2_dual_factory.py` 真实工厂惰性。`R3b-C1`、`R3b-C2`、`R3b-C4`、`R3b-H1`。Codex gpt-6.3-astra PASS + Claude Opus 5.5 PASS（@ef8af26，2026-12-18） |
| S3-AC-02 | PASS | `test_layer2_e7_factory.py` 与 `test_layer2_t1_boundaries_factory.py` 的公开签名、三端口和快照扩展、依赖注入与 `factory_rejects_*_before_state`，`test_layer2_t2_dual_factory.py` 的 `identity` / `parity`。`R3b-C2`、`R3b-C3+`、`R3b-C3-`（筛选零匹配）、`R3b-C4`。Codex gpt-6.3-astra PASS + Claude Opus 5.5 PASS（@ef8af26，2026-12-18） |
| S3-AC-03 | PASS | `test_layer2_shared.py`、`test_layer2_t1_bundle_lifecycle.py` 的惰性启动、并发、关闭及故障锁存，`test_layer0_integration.py` 的真实快照和回收，T2 `dual_factory` / `fault_rebuild` / `snapshot_switch` 的真实关闭、故障显式重建与在途隔离。`test_layer2_process_guard.py` 的 6 项守卫单测及 `R3b-C0`、`R3b-C1`、`R3b-C2`、`R3b-C3+`、`R3b-C3-`（筛选零匹配）、`R3b-C4`、`R3b-H1`（进程清理）。Codex gpt-6.3-astra PASS + Claude Opus 5.5 PASS（@ef8af26，2026-12-18） |
| S3-AC-04 | PASS | `test_layer0_config_protocol.py` 的业务 DTO 和损坏/错型反例，T1 `e2_redaction` / `public_write_confirmation` / `public_tail` 的递归脱敏与超时注入，T2 `fault_rebuild` / `write_tail` 的真断连、超时、确认和守卫。`R3b-C2`、`R3b-C3+`、`R3b-C3-`（筛选零匹配）、`R3b-C4`、R3b 凭据扫描（`credential_scan.json`）。Codex gpt-6.3-astra PASS + Claude Opus 5.5 PASS（@ef8af26，2026-12-18） |
| S3-AC-05 | PASS | `test_layer2_t1_bundle_entities.py` 的五类实体、跨回合重扫、下行原值、升级继承与冲突/非法实体/旧资产拒绝，T2 `dual_factory` / `snapshot_switch` 的双轨同构与旧视图隔离。`R3b-C2`、`R3b-C3+`、`R3b-C3-`（筛选零匹配）、`R3b-C4`。Codex gpt-6.3-astra PASS + Claude Opus 5.5 PASS（@ef8af26，2026-12-18） |
| S3-AC-06 | PASS | S2 视觉回归与 `test_layer2_t1_bundle_visual.py` 的全景、局部、分页、河流与叠加像素、分页/跨缝失败回滚、迷雾及无 HUD，T2 `dual_factory` / `read_isolation` 的真分页与地图解码。`R3b-C2`、`R3b-C3+`、`R3b-C3-`（筛选零匹配）、`R3b-C4`。Codex gpt-6.3-astra PASS + Claude Opus 5.5 PASS（@ef8af26，2026-12-18） |
| S3-AC-07 | PASS | T1 `public_queries` / `public_tail` / `bundle_snapshots` 的战术查询、24 类阻塞、四态续等、超时和异常回执隔离，T2 `dual_factory` / `write_tail` / `snapshot_switch` 的同步、路径预览、清障、外交与快照 A/B 正反例。`R3b-C2`、`R3b-C3+`、`R3b-C3-`（筛选零匹配）、`R3b-C4`。Codex gpt-6.3-astra PASS + Claude Opus 5.5 PASS（@ef8af26，2026-12-18） |
| S3-AC-08 | PASS | T1 `public_write_routes` / `public_write_confirmation` / `public_tail` 的注册范围、八域确认、分类与参数前拒、取消及零重放，T2 `write_tail`（含 `test_layer2_t2_write_tail_guard[stdio]`）/ `fault_rebuild` 的直接写、二次购地确认、零下行守卫、首发/二发故障和重建。`R3b-C2`、`R3b-C3+`、`R3b-C3-`（筛选零匹配）、`R3b-C4`。Codex gpt-6.3-astra PASS + Claude Opus 5.5 PASS（@ef8af26，2026-12-18） |
| S3-AC-09 | PASS | T1 `public_read_catalog` / `public_read_invoke` 的 27 项规格、合法下行、非法角色/上下文/参数、A 进度隔离与恶意询价，T2 `read_isolation` / `fault_rebuild` 的真目录、双角色只读、地图、强制询价及 B 端断连脱敏。`R3b-C2`、`R3b-C3+`、`R3b-C3-`（筛选零匹配）、`R3b-C4`。Codex gpt-6.3-astra PASS + Claude Opus 5.5 PASS（@ef8af26，2026-12-18） |
| S3-AC-10 | PASS | runner 的 `docstring_coverage` / `runner_docstring`、`test_layer2_t1_boundaries_factory.py` 的测试登记对账，Layer 2 正筛选与零匹配反例、全量节点双向对账（`c2_vs_c4_nodes.json`）、历史范围/特批及前后清单。`R3b-C0`、`R3b-C1`、`R3b-C2`、`R3b-C3+`、`R3b-C3-`、`R3b-C4`、`R3b-H1`。Codex gpt-6.3-astra PASS + Claude Opus 5.5 PASS（@ef8af26，2026-12-18） |

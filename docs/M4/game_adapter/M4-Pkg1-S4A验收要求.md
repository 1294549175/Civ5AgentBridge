# M4-Pkg1-S4A（阶段 ④ 上篇：专项全量验收与契约对账）冻结验收要求

---

## 一、 冻结锁定声明

> [!CAUTION]
> **【整文件冻结锁定声明 · 严禁在正文填写实测证据或签收状态】**
> 本文档为 **`M4-Pkg1-S4A`（阶段 ④ 上篇：专项全量验收与契约对账）** 的刚性验收基准，当前处于 **`Plan` 候审稿**状态；经独立复审 `PASS` 且获用户书面批准后，由 `Plan` 阶段在 [`M4-Pkg1-S4A任务进度.md`](M4-Pkg1-S4A任务进度.md) 状态总览卡登记正式冻结版本号与整文件 `SHA-256`（记为 `$s4aFrozenSha256`），自冻结刻起本文档实行**整文件绝对冻结**。
> 1. **整文件零漂移**：自 `Plan` 冻结完成至 `Z1` 终审签结全程，本文档必须相对 `$s4aCand` 保持整文件零差异，且实时 `SHA-256` 100% 等于 `$s4aFrozenSha256`（由 `H1` 与 `H1Z` 守卫强制核验）；
> 2. **正文严禁填报证据与状态**：本文档刻意**不设任何“签收状态”填写栏或实测证据填报区**。`E1` ~ `Z1` 全部实测命令、计数、脱敏日志位置、`V1` 逐条 `PASS` / `REJECT` 判定与 `Z1` 最终签结记录，统一登记于 [`M4-Pkg1-S4A任务进度.md`](M4-Pkg1-S4A任务进度.md) §四、§五、§六、§七；
> 3. **严禁迎合实现降标**：若验收中发现任一条款不通过，必须依 §五 受控返工规则修复或补齐证据，严禁擅自删减、放宽、改写或弱化任一条款；
> 4. **唯一受控修订通道**：任何对本文档的后续修改（包括在 §七 受控修订审批记录表中新增条目本身）均构成受控修订，必须先在进度文档登记原因、客观反例与备选方案并暂停受影响项，取得用户显式书面批准、完成独立复审后重新整文件冻结，并同步刷新 `H1` / `H1Z` 校验基线 `$s4aFrozenSha256`。

---

## 二、 验收基准、`$e0` 再冻结保护、写权限边界与阶段排除边界

### 2.1 全局硬锚点与上位基准
* **工作区根目录**：`C:\Users\Chen\Documents\My Games\Sid Meier's Civilization 5`
* **仓库子目录**：`Civ5AgentBridge`
* **上位规范依据**：
  * 包级冻结验收基准：[`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)（`v1.1`，再冻结锚点 `$e0 = beee221`）
  * 包级任务进度与顶层决策：[`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md)（`P1-D1` ~ `P1-D6`、§六历史特批台账）
  * 本阶段任务进度与已锁定决策：[`M4-Pkg1-S4A任务进度.md`](M4-Pkg1-S4A任务进度.md)（`S4A-D1` ~ `S4A-D5`）
* **五大历史基线与特批锚点（40 位完整 SHA）**：
  * `$s4aBase`（S3 结项基线）：`41a54bf49e13302acb56f773f04b319aae61d7af`（`41a54bf`）
  * `$e0`（S2-E0 再冻结基线）：`beee221774cdb4ee64fe922a2c7eb39eca65ab66`（`beee221`）
  * `$planBase`（Plan 历史起始基线）：`8ec5f084fc40b884898d559258fe5d430f49cb41`（`8ec5f08`）
  * `P1-CR-02`（白名单内特批，改 `src/civ5_agent_console/orchestrator/game_adapter/protocol.py`，不冲突）：`2d1c52d501553c88e63ba504456da89c1c953eea`（`2d1c52d`）
  * `P1-CR-03`（双重冲突特批，改封版 `src/civ5_agent_console/mcp_server/_mock_v2_diplo.py` 与白名单外 `tests/m2/test_m2v2_wpd_diplomacy.py`）：`eb0386f51931fc4d962b3fa69c21c41da82c8fe3`（`eb0386f`）
* **候选版锚点 `$s4aCand`**：`⏳ 待 E1 冻结填写`（由 `E1` 实测并首次冻结产生，Plan 阶段严禁预填虚构 SHA）。
* **历史基线测试计数**：`3745` 项测试、`51` 个测试文件（位于 `Civ5AgentBridge/tests/m4/game_adapter/` 下）。
* **固定状态字样**：`✅ 通过`、`🔶 S4-A 分项通过（待 S4-B）`、`⏳ 待验收`、`PASS`、`REJECT`。
* **通道 A 写指令精确术语**：全文统一表述为 **“13 类 `AtomicCommandCategoryEnum` 原子写指令 / 26 个动作路由入口 / 8 类 M2 高危域写确认”**（26 个入口代码出处：`layer2_write_params_core.py` `CORE_WRITE_ROUTES` 12 路 + `layer2_write_params_domains.py` `DOMAIN_WRITE_ROUTES` 14 路 = `WRITE_COMMAND_ROUTES` 26 路，`layer2_write_exec.py` 校验 `_CONTRACTS.keys() == WRITE_COMMAND_ROUTES.keys()`）。

### 2.2 `$e0` 再冻结保护边界
1. **`$e0StrictRefreeze` 5 文件全程零改动**：以下 5 份文件在 `S4-A` 全周期（`E1` ~ `Z1` / `H1Z`）必须相对 `$e0`（`beee221774cdb4ee64fe922a2c7eb39eca65ab66`）保持整文件零净差异且无任何后续提交历史：
   * `src/civ5_agent_console/schemas/orchestrator.py`
   * `tests/m4/test_m4c0_orchestrator_schemas.py`
   * `tests/m4/foundation/test_media_asset_store.py`
   * `docs/M4/docs/模块4内部接口说明.md`
   * `docs/M4/docs/模块4设计进度.md`
2. **包级验收文档 `docs/M4/game_adapter/M4-Pkg1验收要求.md` 分阶段保护**：
   * `E1` ~ `V1` 期间相对 `$e0` 整文件零净差异且无后续提交历史；
   * 仅允许 `Z1` 在 `V1` 全量 `PASS` 后按 `S4A-D5` 回写 §四 授权单元格；冻结声明、§一、§二条款正文、§三与 §五 永久零改动。

### 2.3 候选版范围与写权限边界
* **候选版 `$s4aCand` 受审范围**：S4-A 全部源码、测试、验收运行器以及整文件冻结的 `docs/M4/game_adapter/M4-Pkg1-S4A验收要求.md`。任何受审文件改动均导致原 `$s4aCand` 失效，必须回退 `E1` 重新冻结并重跑受影响阶段与 `E7`、`V1`。
* **`M4-Pkg1-S4A任务进度.md` 获准写权限**：不计入候选版受审文件；`E2` ~ `Z1` 仅允许更新获准记录区域（阶段状态、签收表、问题/差异/返工台账、证据索引、交接日志与回写状态），状态总览卡中的冻结锚点记录段零改动，不触发重建 `$s4aCand`。
* **`Z1` 授权回写范围**：仅在 `V1` 全量 `PASS` 后额外放行 `docs/M4/game_adapter/M4-Pkg1验收要求.md` §四 授权单元格与 `docs/M4/game_adapter/M4-Pkg1任务进度.md` 看板/S4-A 阶段行/检查清单/§七 追加交接窗口，不触发重建 `$s4aCand`，且必须通过 `H1Z` 守卫逐文档核查。

### 2.4 阶段排除边界（严禁越界提前完成或代签）
* **明确排除 `S4-B`**：上游 6 套历史回归脚本实跑、`run_m4pkg1_tests.py --with-regression` 真子进程联跑、仓库根目录默认 `pytest` 全仓实跑、基于 `8ec5f08` 的全周期封版/白名单最终审计与 `P1-CR-03` 双重冲突最终裁决，均归 `S4-B`；严禁将 `S4-B` 事项写入 `S4-A` 已完成记录。
* **明确排除 `S5`**：《`M4-Pkg1功能与调用接口说明书`》终版定稿与跨模型复审、上位 `docs/M4/docs/模块4设计进度.md` 回写 `M4-Pkg1 ✅` 与结项会话日志、包级 `AC-12` 签收与最终结项报告，均归 `S5`；严禁将 `S5` 事项写入 `S4-A` 已完成记录，严禁提前签结 `AC-12`。

---

## 三、 刚性验收条款（`S4A-AC-01` ~ `S4A-AC-13`）

> 通用裁定原则：每条条款均要求正例、反例与独立可复验原始证据；不得以跳过（`skip`）、预期失败（`xfail`）、零收集、仅看总数、口头推论或测试桩替代指定真实子进程。任一失败、缺证、越权改动或守卫不通过，对应条款即判 `REJECT`。

---

### `S4A-AC-01`：静态 AST 红线、层间单向垂直栈依赖、零 `fakes/` 与零急切加载
* **上位映射**：包级 `AC-01`（`S4-A` 专项部分）
* **主责阶段**：`E1`
* **核验范围**：`src/civ5_agent_console/orchestrator/game_adapter/**/*.py`（含 `__init__.py` 与全部 Layer 0/1/2 模块）、`tests/run_m4pkg1_tests.py` 阶段 1 静态审计与干净子进程探针、`tests/m4/game_adapter/` 全部 `51` 个测试文件登记对账。
* **必须证明**：
  1. 全包源码无直接、相对、别名或动态（`__import__` / `importlib.import_module`）导入 `civ5_agent_console.mcp_server.*`、`civ5_agent_console.llm_gateway.*`、`langgraph`、`textual`、`cli_console.*` 或兄弟子包 `orchestrator.{foundation,agent_graph,control_plane}.*`；无任何形式调用 `civ5-mcp oracle-snapshot`；无 `print()` 与直接访问 `sys.stdout`；
  2. `LAYER_0_MODULES`、`LAYER_1_MODULES`、`LAYER_2_MODULES` 与实际源码文件零差集；严格满足单向垂直栈 `Layer 2 → Layer 1 → Layer 0`（`Layer 0` 严禁导入 `Layer 1`/`Layer 2` 或 `PIL`；`Layer 1` 严禁导入 `Layer 2`；三层零循环导入）；
  3. 仓库内不存在 `tests/m4/fakes/` 目录；`tests/m4/game_adapter/` 下 `51` 个既有测试文件完整登记且零漏收；
  4. 在独立干净子进程（普通模式与优化模式）分别导入 `civ5_agent_console`、`civ5_agent_console.orchestrator`、`civ5_agent_console.orchestrator.ports`，验证 `sys.modules` 均零急切加载 `mcp`、`PIL`、`langgraph`、`llm_gateway`（以及 `httpx2`）。
* **必须留存**：`C1`/`C2` 阶段 1 静态审计摘要、源码分层登记清单与实际文件比对结果、`51` 个测试文件登记清单、三目标干净子进程 `sys.modules` 零命中实证与关联单测节点清单。
* **失败条件**：存在任一禁导/动态绕过/`print`/`sys.stdout`/`oracle-snapshot` 违规；存在未归层源码文件或反向/循环依赖；出现 `tests/m4/fakes/`；任一干净子进程探针命中禁用模块；或 `51` 文件基线被擅自增删改名。
* **专项判定口径**：上述全部必证项在固定 `$s4aCand` 上通过且零缺证，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`🔶 S4-A 分项通过（待 S4-B）`

---

### `S4A-AC-02`：三大对外端口逐符号签名对齐、通道 A 快照扩展与非法配置校验
* **上位映射**：包级 `AC-02`
* **主责阶段**：`E1`
* **核验范围**：`orchestrator/game_adapter/__init__.py` 公开装配工厂与导出类、已封版 `orchestrator/ports.py`（3 个抽象端口：`ShortCodeResolverPort`、`DeterministicGamePort`、`AgentReadOnlyToolsPort`）、通道 A 快照扩展方法及构造配置校验。
* **必须证明**：
  1. 公开实现类及工厂产出的三端口实例均满足 `isinstance(..., Port)`；以 `inspect.signature` + `inspect.iscoroutinefunction` 逐符号核对全部 **3 个同步方法 + 7 个异步方法**（`ShortCodeResolverPort` 2 同步：`resolve_entity`、`format_index_markdown`；`DeterministicGamePort` 6 异步：`sync_turn_context`、`get_tactical_candidates`、`execute_command`、`scan_turn_blockers`、`end_turn_and_wait_sync`、`aclose`；`AgentReadOnlyToolsPort` 1 同步 `list_tool_specs` + 1 异步 `invoke_tool`），参数顺序、名称、种类、默认值、注解与协程属性与 `ports.py` 精确一致；
  2. 通道 A 具体实现类额外提供的 **2 个快照公开扩展方法**（`save_turn_snapshot`、`load_turn_snapshot`）为异步方法、不破坏 `DeterministicGamePort` 6 方法签名对齐，且三端口共享同一底层会话、短码注册表与感知服务；`orchestrator/ports.py` 保持 100% 零改动；
  3. 非法构造配置矩阵（空/未知传输模式、非法 URL、非正或非有限超时、缺失或 `None` 的必需 `config`/`asset_store`、以同步函数冒充异步 `MediaAssetStorePort` 方法等）均确定性抛出 `OrchestratorConfigError`。
* **必须留存**：三端口 10 方法 + 2 扩展方法的逐符号反射对账记录、共享实例身份证明、非法配置反例矩阵及对应测试节点清单。
* **失败条件**：任一方法签名/协程属性偏离 `ports.py`；篡改 `ports.py`；三端口未共享底层会话或短码表；或任一非法配置未确定性抛出 `OrchestratorConfigError`。
* **专项判定口径**：三端口 3 同步+7 异步+2 扩展全部精确对齐、配置矩阵全覆盖且 `ports.py` 零改动，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`✅ 通过`

---

### `S4A-AC-03`：Layer 0 — MCP 双传输单协程独占会话生命周期与并发健壮性
* **上位映射**：包级 `AC-03`
* **主责阶段**：`E2`
* **核验范围**：Layer 0 `McpSessionManager`（`mcp_session.py`）与双传输配置（`config.py`），覆盖默认 `stdio` 真实 `civ5-mcp --mock-snapshot` 子进程与 `streamable-http` 同构接入。
* **必须证明**：
  1. 双传输（`stdio` 与 `streamable-http`）统一收口于同一单协程 Owner Task 串行请求队列；构造、列目录、查本地索引均零拉起子进程，并发首调仅创建一个 Owner Task；
  2. 多业务协程并发发起查询调用时在单协程 Owner Task 内有序串行执行，响应与请求精确匹配，无状态竞争、无错配、无事件循环卡死；
  3. 从任意外部协程（含并发重复调用与幂等重调）调用 `aclose()` 均由 Owner Task 自身安全退出 `anyio` CancelScope 并关闭底层会话，零 `RuntimeError: Attempted to exit cancel scope in a different task`，实测关闭后零残留 `civ5-mcp` 孤儿进程；
  4. 关闭后继续发起任何远程调用均明确快速失败；故障态（`FAULTED`）严禁静默重启，须由外层显式受控重建。
* **必须留存**：`stdio` 真 MOCK 与 `streamable-http` 双传输测试节点清单、并发串行匹配证据、关闭前后进程 PID 清单（零孤儿）与关闭后快速失败断言记录。
* **失败条件**：任一传输未收口单协程 Owner Task；出现跨 Task CancelScope 异常或并发响应错配；关闭后残留子进程；关闭后仍可调用或故障态静默重启。
* **专项判定口径**：双传输、并发串行、跨 Task 幂等关闭、关闭后快速失败与零孤儿全部实证实绿，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`✅ 通过`

---

### `S4A-AC-04`：Layer 0 — M2 响应强类型解包、业务态/自愈/故障分层与凭证脱敏
* **上位映射**：包级 `AC-04`（依 `S4A-D2` 书面确认沿用 `S1-CLARIFY-01` 等价口径，包级正文保持冻结不动）
* **主责阶段**：`E2`
* **核验范围**：Layer 0 协议解包与错误翻译模块（`protocol.py`）及其单测（含 `S4A-D3` 预授权补证项 ②）。
* **必须证明**：
  1. **正常业务 DTO + 全部四类受控业务门控态无损解包（绝不误判为底层通道崩溃）**，必须逐项覆盖下表全部类别与样本（第四类 3 项真实合法样本缺一不可）：

  | 序号 | 门控态类别 | 真实合法样本与 Layer 0 必证行为 | 跨层归属说明（遵循 `S4A-D2`） |
  | :---: | :--- | :--- | :--- |
  | 0 | 正常业务 DTO | 常规 M2 成功载荷无损解包为 `McpOutcomeKind.OK` 与对应强类型/结构化载荷 | 归 `S4A-AC-04`（Layer 0） |
  | 1 | `ConfirmRequiredDTO` | 识别并无损解包为 `CONFIRM_REQUIRED`，绝不判基础设施故障 | 归 `S4A-AC-04`（Layer 0） |
  | 2 | `ReadOnlyBlockedDTO` | 识别并无损解包为 `READ_ONLY_BLOCKED`，绝不判基础设施故障 | 归 `S4A-AC-04`（Layer 0） |
  | 3 | `EndTurnResultDTO(status="BLOCKED")` | 按业务 DTO 无损解包（`OK`），保留完整阻塞详情，绝不判崩溃 | 归 `S4A-AC-04`（Layer 0） |
  | 4 | 包级原文 `NextTurnSyncResultDTO(timed_out=True)` 对应真实等价三样本（缺一不可） | ① `NextTurnSyncResultDTO(synced=False, interrupted_by_diplo_prompt=False, runtime_mode='MOCK')`（无外交中断合法未推进样本，`S4A-D3` ② 补证）；<br>② `NextTurnSyncResultDTO(synced=False, interrupted_by_diplo_prompt=True, pending_diplo_prompt=...)`（外交弹窗中断唤醒样本）；<br>③ `ActionExecutionResultDTO(executed=False, timed_out=True)` 在 **Layer 0** 按 `McpOutcomeKind.OK` 无损解包透传，严禁为 `NextTurnSyncResultDTO` 虚构 `timed_out` 字段 | Layer 0 透传归 `S4A-AC-04`；<br>Layer 2 写确认链路上 `execute_command` 二次确认后出现 `ActionExecutionResultDTO(executed=True, timed_out=True)` 判结算不明故障（`confirmation_sent=True`）迁入 **`S4A-AC-08`**；<br>Layer 2 跨回合 `end_turn_and_wait_sync` 等待心跳超时收敛为 `WAIT_HEARTBEAT_TIMEOUT` 归 **`S4A-AC-07`** |

  2. **业务自愈与基础设施故障严格分层**：`INVALID_PARAMS` 与明确游戏规则前置拒绝归类为可自愈业务错误结果并附可读中文纠偏提示；子进程意外强杀、管道 EOF、`BRIDGE_UNAVAILABLE`、`RPC_TIMEOUT`、损坏 JSON 或错型协议载荷统一转化为结构化 `GameAdapterFaultDTO` / `GameAdapterFaultError`（未知错误码 Fail-Closed）；
  3. **100% 凭证脱敏**：注入含 `sk-...`、`Bearer ...`、`api_key=...`、敏感 HTTP 请求头或确认令牌的异常上下文时，产出的 `GameAdapterFaultError`、`GameAdapterFaultDTO`、嵌套 `details` 与文本日志 100% 经 `redact_orchestrator_secrets` 脱敏，零明文凭据泄露。
* **必须留存**：正常 DTO 与四类门控态（含第四类 ①②③ 完整节点 ID 与断言摘要）、自愈/故障分类矩阵及敏感文本泄漏扫描记录。
* **失败条件**：为 `NextTurnSyncResultDTO` 添加不存在的 `timed_out` 字段；第四类 3 项真实合法样本任缺其一；将 Layer 2 的 `executed=True, timed_out=True` 误归入 `AC-04`；将 `RPC_TIMEOUT` 误当业务等待态；或脱敏扫描发现任一明文凭据残留。
* **专项判定口径**：正常 DTO、四类门控态（含第四类 3 样本）、错误分层与脱敏全部实证通过且严守 `S4A-D2` 跨层切分，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`✅ 通过`

---

### `S4A-AC-05`：Layer 1 — 整局永久粘性短码双向解析、类型过滤与迷雾合规
* **上位映射**：包级 `AC-05`
* **主责阶段**：`E3`
* **核验范围**：Layer 1 短码注册表（`short_codes.py`）、`parse_entity_raw_id`、升级语义绑定、`MediaAssetNotFoundError` 旧资产拒绝以及 `S4A-D1` 新增 `ShortCode` 契约测试覆盖归属。
* **必须证明**：
  1. **五类短码与语义编码全覆盖**：覆盖 `OUR_UNIT`（`U*`）、`ENEMY_UNIT`（`E*`）、`OUR_CITY`（`C*`）、`ENEMY_CITY`（`X*`）、`CITY_STATE`（`S*`）；城邦类型短码完整覆盖 `CUL` / `MIL` / `MAR` / `MER` / `REL` / `UNK` 六种前缀；单位升级当回合编码为 `owner_id:raw_id:OldType->NewType`、次回合收敛为 `owner_id:raw_id:NewType`；城市与城邦未知人口编码为 `(?)`（严禁将默认 `0` 当作实测人口）；
  2. **五类非法 `entity_id` 严格拒绝**：拒绝 `int`、`bool`、`bytes`、空串、含空白值（统一抛 `ValueError`）；
  3. **双向解析与类型过滤**：`resolve_entity(ref: str | int, expected_kind=...)` 兼容大小写短码、当前/历史语义串、M2 原生复合串与真实整数 `raw_id` 反查；严格执行 `expected_kind` 类型过滤，错类、跨归属歧义或未命中均返回 `None`；`parse_entity_raw_id(entry) -> int` 对五类编码精确反解底层真实整数 ID；
  4. **同局粘性与跨局重置（`P1-D3`）**：同一 `game_id` 跨回合（Turn `N` → `N+1` → `N+2`）与同回合重扫时已分配短码永久粘性锁定不变；阵亡或退入迷雾的实体原短码绝不回收复用，新发现实体在前缀尾部单调递增追加；切换不同 `game_id` 时完整重置注册表；
  5. **迷雾/未遇文明保密与旧整数资产拒绝**：`format_index_markdown()` 与注册表严格一致，`REVEALED_FOG` 格绝不注册或暴露隐藏敌我单位，未遇文明绝不泄露隐藏真名；旧整数 `entity_id` 的 `.meta.json` 校验失败必须触发 `MediaAssetNotFoundError`，且旧资产原件保持不变（零静默迁移或改写）；
  6. **`S4A-D1` 覆盖归属登记**：明确登记 `E1` 按 `S4A-D1` 新增的 `ShortCode` 契约测试节点清单及其对应的增量短码契约覆盖项，证明其具备真实契约覆盖而非空壳占位测试。
* **必须留存**：五类编码/六种城邦前缀/升级箭头/未知人口/五类非法输入/跨回合粘性与跨局重置/迷雾反例/旧资产原件哈希不变证据，以及 `S4A-D1` 新增测试节点覆盖归属表。
* **失败条件**：任一编码/前缀/非法值反例缺失；出现旧号复用或跨局串扰；迷雾格注册单位或泄露未遇文明真名；旧整数资产被静默迁移；或 `S4A-D1` 新增测试无真实短码契约增量覆盖。
* **专项判定口径**：上述全部 6 项必证内容实证实绿且 `S4A-D1` 覆盖归属明确，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`✅ 通过`

---

### `S4A-AC-06`：Layer 1 — 分页感知、纯内存离屏六边形渲染、零全局 HUD、迷雾遮罩与资产落盘
* **上位映射**：包级 `AC-06`
* **主责阶段**：`E3`
* **核验范围**：Layer 1 感知聚合（`perception.py`）、摘要提取（`digest.py`）、六边形几何与图例渲染（`hex_geometry.py`、`map_legend.py`、`map_renderer.py`）及 `MediaAssetStorePort` 局部 Mock 落盘链路。
* **必须证明**：
  1. **全量分页拉取无截断**：对接真 MOCK 或 >400 格大地图桩时，严格遵守 M2 `get_explored_map` 单页上限 `<= 400`，循环分页拉全全部已探明地块，无静默截断丢格；
  2. **双视口合法 PNG 与全要素渲染**：同时覆盖全景自适应视口与局部中心+半径缩放视口；输出具备标准 PNG 魔数（`b"\x89PNG\r\n\x1a\n"`）且经 `PIL.Image.open` 无错解码，尺寸符合 `MapViewportSpecDTO`；覆盖全部 8 类 `TacticalOverlayEnum` 叠加层无错渲染与 `E/SE/SW` 规范 3 边河流绘制；
  3. **零全局 HUD 与迷雾遮罩红线**：图内严禁绘制顶部/底部全局数值状态栏（标量信息统一归 `scalar_digest`）；`REVEALED_FOG` 格严禁绘制任何不可见单位图标或敌军短码徽标；
  4. **资产外置落盘与存活快照**：全景与局部图 100% 经构造期注入的 `MediaAssetStorePort.put_png` 落盘换取不可变 `ImageRefDTO`（匹配视口与关联短码快照），所有对外返回 DTO 零 PNG 二进制字节与零 Base64 字符串；`survival_snapshot` 准确反映当前回合我方存活单位与血量。
* **必须留存**：分页轨迹（单页 `<=400` 且全量无遗漏）、双视口 PNG 魔数/解码尺寸、8 类叠加层与 3 边河流、零 HUD/迷雾遮罩反例、`put_png` 调用实证及 `survival_snapshot` 核对记录。
* **失败条件**：单页超 400 或存在静默截断；任一叠加层/河流/双视口渲染失败；图内出现数值 HUD 或迷雾格泄露单位；对外 DTO 夹带 PNG/Base64；或存活快照失真。
* **专项判定口径**：分页、双视口、8 叠加层、3 边河流、零 HUD、迷雾遮罩、资产落盘与存活快照全部实证实绿，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`✅ 通过`

---

### `S4A-AC-07`：Layer 2 通道 A — 态势同步、战术候选、清障扫描、跨回合四态收尾与快照扩展
* **上位映射**：包级 `AC-07`
* **主责阶段**：`E4`
* **核验范围**：Layer 2 通道 A 非写查询、清障扫描、跨回合收尾与快照扩展模块（`layer2_state.py`、`layer2_snapshots.py`、`layer2_entities.py`、`layer2_tactical.py`、`layer2_blockers.py`、`layer2_tail_payloads.py`、`layer2_tail_reads.py`、`layer2_tail_sync.py`）。
* **必须证明**：
  1. **真 MOCK 态势同步**：对接真实 `civ5-mcp` `MOCK` 子进程测通 `sync_turn_context`，返回完整 `TurnSyncContextDTO`（非空 `overview_image_ref`、`short_code_table_md`、`scalar_digest`、`survival_snapshot` 且彼此一致）；
  2. **战术候选与路径边界**：`get_tactical_candidates` 同时支持短码与整数 `unit_id`，聚合原生候选动作/战损预测；严格验证 `target_coords` **0 / 1 / 16 / 17** 边界（0 目标零预览、1 与 16 合法保序保重复批量 `preview_unit_path` 且 ETA 与原生一致、17 及非法坐标/布尔值发令前明确拒绝）；
  3. **24 类阻塞与占领扫描**：`scan_turn_blockers` 逐样本覆盖全部 24 类 `EndTurnBlockingTypes` 与 `get_pending_city_capture` 待决占领弹窗，准确标注 `requires_human_or_tier1`，零自动清障写操作；
  4. **`END_TURN` 两步确认与四态收敛**：`end_turn_and_wait_sync` 内部自动完成 `END_TURN` 两步 `confirm_token` 确认与 `wait_for_next_turn(interrupt_on_diplo_prompt=True)` 监听，完整覆盖四态确定性收敛：`NEXT_TURN_READY`、`DIPLO_PROMPT_INTERRUPTED`（必带非空 `diplo_prompt: DiploPromptContextDTO`）、`BLOCKED_NOT_ENDED`（必带非空 `remaining_blockers`）、`WAIT_HEARTBEAT_TIMEOUT`（承接 `S4A-D2` 跨回合等待心跳超时收敛语义），确认后断连/序号倒退等异常严格抛故障且不重复结束回合；
  5. **临时快照扩展零污染**：通道 A 快照保存/加载公开扩展方法对接真 MOCK 完成保存与加载切换，加载后失效旧缓存并隔离旧实体/旧图，且全部保存至临时测试目录，对仓库默认 `data/snapshots/` 零污染。
* **必须留存**：真 MOCK 同步与快照切换轨迹、0/1/16/17 路径边界测试节点、24 类阻塞+占领逐样本矩阵、四态收敛（标明真进程/离线来源）及临时快照目录清理记录。
* **失败条件**：真 MOCK 同步缺项；路径 0/1/16/17 任一边界失守；24 类阻塞或占领遗漏/写副作用；四态收敛任缺一态或重复结束回合；或写入污染默认快照目录。
* **专项判定口径**：全部 5 项必证内容实证实绿且 `WAIT_HEARTBEAT_TIMEOUT` 归属清晰，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`✅ 通过`

---

### `S4A-AC-08`：Layer 2 通道 A — `execute_command` 零授权耦合、无条件自动核销 `confirm_token` 与两阶段故障二分
* **上位映射**：包级 `AC-08`（同时承接 `S4A-D2` 由 `AC-04` 迁入的 Layer 2 二次确认后结算不明故障）
* **主责阶段**：`E4`
* **核验范围**：Layer 2 通道 A 写路由与两阶段确认内核（`layer2_write_params_core.py`、`layer2_write_params_domains.py`、`layer2_write_exec.py`、`layer2_write_confirm.py`、`layer2_write_faults.py`）。
* **必须证明**：
  1. **精确指令规模与零授权耦合**：覆盖 **13 类 `AtomicCommandCategoryEnum` 原子写指令 / 26 个动作路由入口 / 8 类 M2 高危域写确认**（实核 `layer2_write_params_core.py` `CORE_WRITE_ROUTES` 12 路 + `layer2_write_params_domains.py` `DOMAIN_WRITE_ROUTES` 14 路 = `WRITE_COMMAND_ROUTES` 26 路，且 `layer2_write_exec.py` 校验 `_CONTRACTS.keys() == WRITE_COMMAND_ROUTES.keys()`）；`execute_command` 仅接收 `AtomicGameCommandDTO`，零 `HighRiskGrantDTO` 参数、零授权记账、零令牌预览漂移比对；目标实体参数双轨兼容短码与整数 ID；
  2. **无条件自动核销一次**：命中 8 类 M2 高危域返回 `ConfirmRequiredDTO` 时，内部无条件自动携带 `confirm_token` 发起恰一次二次确认调用完成闭环，返回 `CommandExecReceiptDTO(ok=True, side_effect_committed=True, confirm_token_auto_consumed=True, ...)` 与准确 `delta_observation` / `derived_pending_prompts` / `new_turn_seq`（真可写 MOCK 至少实证直接写与自动核销各一次并比对游戏前后状态）；
  3. **前置拒绝零副作用（二次确认发出前）**：未知命令/分类不匹配、短码未命中、`ReadOnlyBlockedDTO`、`INVALID_PARAMS` 及明确游戏规则前置拒绝一律返回 `CommandExecReceiptDTO(ok=False, side_effect_committed=False, confirm_token_auto_consumed=False)`（不抛异常）；
  4. **首发阶段故障**：首次发令阶段遇 MCP 断连、超时、载荷损坏或协议故障，抛出 `GameAdapterFaultError` 且强制断言 `fault.confirmation_sent is False`，不作前置拒绝亦不自动重试；
  5. **二次确认起任何故障（含 `AC-04` 迁入项）与零重放**：自收到 `ConfirmRequiredDTO` 并发起携带 `confirm_token` 的第二次确认调用起，期间或之后发生的**任何故障**——必须覆盖超时、断连/EOF、载荷损坏、再次索要令牌、异常拒绝、后处理异常，以及由 `AC-04` 按 `S4A-D2` 迁入的 **`ActionExecutionResultDTO(executed=True, timed_out=True)` 结算不明故障**——一律抛出 `GameAdapterFaultError` 且强制断言 `fault.confirmation_sent is True`，严格零第三次调用、零自动重放。
* **必须留存**：13 类/26 路/8 域与 `_CONTRACTS` 键集一致对账表、真可写 MOCK 直接写与自动核销实证、前拒/首发故障/二发全类故障（含 `executed=True, timed_out=True` 迁入样本）测试节点清单与总调用次数/防重放断言记录。
* **失败条件**：路由/类别/高危域数量对账失配；引入 `HighRiskGrantDTO` 或预览漂移比对；改变 `confirmation_sent` 两阶段语义；二次确认后 `ActionExecutionResultDTO(executed=True, timed_out=True)` 未判 `GameAdapterFaultError(confirmation_sent=True)`；或发生任何自动重放/第三次调用。
* **专项判定口径**：13 类/26 路/8 域、零授权耦合、自动核销一次、前拒与两阶段故障二分（含迁入项）及零重放全部实证实绿，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`✅ 通过`

---

### `S4A-AC-09`：Layer 2 通道 B — `AgentReadOnlyToolsPort` 共享全量白名单、100% 零写隔离与自愈回执
* **上位映射**：包级 `AC-09`
* **主责阶段**：`E5`
* **核验范围**：Layer 2 通道 B 目录与调用执行模块（`layer2_read_catalog.py`、`layer2_read_params.py`、`layer2_deal_eval_params.py` 等通道 B 模块）及真 `--read-only` / 可写双模式 MOCK 集成测试。
* **必须证明**：
  1. **双角色共享 27 项白名单与物理隔离**：`list_tool_specs("TIER1_ADVISOR")` 与 `list_tool_specs("TIER2_CHIEF")` 返回完全一致的 **27 项**纯游戏域只读工具（25 项 M2 原生查询薄包装 + 1 项局部缩放/战术高亮看图工具 + 1 项外交询价只读工具）；传入非法 `role` 明确拦截拒绝；物理排除全部游戏写工具、3 个快照/运维切换工具、`submit_*` / `request_*` 编排虚拟工具及 `read_handoff_history`（逐类尝试调用证实零下行发令）；
  2. **真实 `--read-only` 子进程零拦截实证**：连接以 `--read-only` 模式启动的真实 `civ5-mcp` 子进程，对两角色分别逐名调用全部 **25 项**原生只读查询工具及局部看图底层查询（不含底层为双模写/询价入口的 `propose_or_execute_deal`），验证 100% 合法返回且 **零 `ReadOnlyBlockedDTO` 拦截**；
  3. **可写 MOCK 外交询价恶意入参实际下行抓包隔离**：在常规可写 `MOCK` 真实子进程下构造恶意 `ToolCallDTO`（强行传 `evaluate_only=False`、夹带顶层/嵌套 `confirm_token` 等），通过**实际下行抓包**证实转发至 M2 的参数强制覆盖 `evaluate_only=True` 且剥离全部 `confirm_token`，返回结果无写应用，且调用前后同局同回合对局状态（金币、交易、外交、战争、序号）零写变更；
  4. **局部看图与自愈/故障回执**：局部缩放/战术高亮看图支持短码与坐标锚定，返回 `ReadOnlyToolResultDTO(ok=True, is_infra_fault=False)` 及合法 `new_image_ref: ImageRefDTO` 与 `local_short_codes`；未授权工具/非法参数/未知短码/越权角色返回 `ReadOnlyToolResultDTO(ok=False, is_infra_fault=False)` 及自愈纠偏提示；底层不可自愈断连/超时返回 `ReadOnlyToolResultDTO(ok=False, is_infra_fault=True, fault=<非空脱敏 GameAdapterFaultDTO>)`。
* **必须留存**：27 项工具规格双角色一致清单、越权工具零下行反例矩阵、25 项真 `--read-only` 逐名实证记录、恶意 `ToolCallDTO` 实际下行抓包与前后对局状态对比记录、局部看图与自愈/故障回执测试节点清单。
* **失败条件**：双角色白名单不一致或工具数偏离 27 项；包含任一写/运维/编排工具；25 项在 `--read-only` 下出现拦截或未实际执行；外交询价未抓包证明 `evaluate_only=True` 与 `confirm_token` 剥离或引发对局状态变更；或错误/故障回执字段不符契约。
* **专项判定口径**：上述全部 4 项必证内容实证实绿，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`✅ 通过`

---

### `S4A-AC-10`：代码可读性、100% 中文文档注释规范与阶段评审闭环追溯
* **上位映射**：包级 `AC-10`
* **主责阶段**：`E6`
* **核验范围**：全部 `src/civ5_agent_console/orchestrator/game_adapter/**/*.py` 源码、`tests/run_m4pkg1_tests.py` 运行器，以及 `M4-Pkg1任务进度.md` §七与 `S1`/`S2`/`S3` 专项台账中的设计审批与评审记录。
* **必须证明**：
  1. **100% AST 中文 docstring 覆盖率**：全部 `orchestrator/game_adapter/**/*.py` 模块与 `tests/run_m4pkg1_tests.py` 均含模块级中文 docstring（说明职责与依赖红线），全部公开类、公开方法、公开函数与数据类 100% 具备有效中文 docstring（提供 AST 统计分母、分子与零遗漏清单）；
  2. **人工语义审阅（严禁空壳注释）**：抽样并复核关键公开接口与核心模块中文 docstring，确认实质阐明了**做了什么**、**原因**及**依赖红线**，无敷衍复述符号名的空壳注释；
  3. **历史评审闭环全链路可追溯**：逐一核对 `Plan`、`S1`（Layer 0）、`S2`（Layer 1）、`S3`（Layer 2）的“层内详细设计审批 → 编码 → 独立跨模型只读评审 / 整改 → `PASS`”记录在 `M4-Pkg1任务进度.md` §七及各阶段子台账中完整闭环、锚点可追溯。
* **必须留存**：AST docstring 覆盖率分母/分子统计报告、人工语义审阅抽检清单与结论、`Plan`/`S1`/`S2`/`S3` 四阶段设计审批与跨模型 `PASS` 追溯索引表。
* **失败条件**：AST 中文 docstring 覆盖率低于 100%；存在空壳注释或缺少职责/原因/红线说明；或 `Plan`/`S1`/`S2`/`S3` 任一阶段评审闭环记录断链。
* **专项判定口径**：100% AST 覆盖 + 语义审阅无空壳 + 四阶段评审闭环完整可追溯，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`✅ 通过`

---

### `S4A-AC-11`：独立一键验收脚本（全模式实测、`3745 + N` 零差集与模拟六子进程回归汇总）
* **上位映射**：包级 `AC-11`（`S4-A` 专项部分，不含 `S4-B` 实跑 6 套上游回归与仓库根默认 `pytest`）
* **主责阶段**：`E7`
* **核验范围**：`Civ5AgentBridge/tests/run_m4pkg1_tests.py`（`.venv` 自动切入、默认、`--strict-all`、`-k / --filter` 正负向、模拟 `--with-regression` 六子进程汇总）与 `tests/m4/game_adapter/` 全量测试集（固定 `$s4aCand`）。
* **必须证明**：
  1. **原样 `python` 自动切入 `.venv`**：在工作区根目录同一 PowerShell 会话按 §四 `C0` 记录父进程 `python` 与 `.venv\Scripts\python.exe` 路径差异，按 §四 原样执行 `C1` ~ `C4` 证实运行器自举切入 `Civ5AgentBridge\.venv`；
  2. **`C1` / `C2` / `C4` 全绿与节点零差集**：`C1`（默认模式）、`C2`（`--strict-all`）、`C4`（`pytest -v -W error`）全部退出码 `0`、零失败、零警告，三者收集并执行的测试节点双向差集为 `0`，总数严格等于 **`3745 + N`**（原 `3745` 项基线零变更，新增条目数 `N > 0` 与 `E1` 登记台账 100% 吻合）；
  3. **`C3+` 实质命中与 `C3-` 归一化非零退出**：`C3+`（`-k "ShortCode"`）退出码 `0` 且实质命中并执行 `>= N > 0` 项短码契约测试；`C3-`（`--filter "__nonexistent_case_should_fail__"`）返回非零退出码（当前运行器将 pytest 退出码 `5` 归一化为 `1` 为观测预期），且日志证明非零退出仅由 pytest 零匹配产生（严禁将 `C3-` 非零退出误判为测试失败）；
  4. **模拟六子进程回归汇总（`S4A-D3` ③ 补证）**：以单测/模拟子进程方式完整验证 `--with-regression` 的 6 套上游脚本调用顺序、精确 CLI 参数、全成功归 `0`、任一套失败汇总结算非零、脚本缺失处置、阶段 1/阶段 2 失败主入口短路约定与退出码汇总语义（不实跑 `S4-B` 真上游套件）；
  5. **零残留**：同会话执行 `H1` 守卫证实测试执行后 `data/` 零新增残留、受审范围零未跟踪文件。
* **必须留存**：同一 PowerShell 会话完整 `C0` → `C1`/`C2`/`C3+`/`C3-`/`C4` → `H1` 脱敏执行日志、退出码与计数汇总、`C1`/`C2`/`C4` 节点双向差集核对记录（`3745 + N`）、`C3+` 命中节点清单、`C3-` 零匹配日志与模拟六子进程回归汇总测试节点清单。
* **失败条件**：原样 `python` 未切入 `.venv`；`C1`/`C2`/`C4` 任一非零或出现告警或存在节点差集；`N <= 0` 或 `C3+` 零命中；将 `C3-` 非零退出误解释为失败或 `C3-` 返回 `0`；模拟六子进程汇总 7 项场景任缺其一；或存在测试残留。
* **专项判定口径**：上述全部 5 项在固定 `$s4aCand` 同会话实证实绿且证据完整锁定，判专项 `PASS`；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：`🔶 S4-A 分项通过（待 S4-B）`

---

### `S4A-AC-12`：S4-A 局部基线保护、受审零漂移、`V1` 独立全量重验与 `P1-CR-02`/`P1-CR-03` 审计准备
* **上位映射**：包级 `AC-12`（**仅核验 S4-A 局部保护与审计准备，严禁代签包级 `AC-12`**）
* **主责阶段**：`V1`
* **核验范围**：固定 `$s4aCand` 上全套 `C0` ~ `H1` 独立只读重验、`$e0StrictRefreeze` 5 文件、包级 `M4-Pkg1验收要求.md`、整文件冻结的 `M4-Pkg1-S4A验收要求.md`、`M4-Pkg1-S4A任务进度.md` 获准写区、`S4A-D3` 全部授权差异以及 `P1-CR-02`/`P1-CR-03` 历史特批审计材料。
* **必须证明**：
  1. 在同一固定 `$s4aCand` SHA 上独立只读完整重验 `C0` → `C1`/`C2`/`C3+`/`C3-`/`C4` → `H1`，复核全部 `S4A-AC-01` ~ `S4A-AC-11` 达标且 `S4A-AC-13` 前置条件满足；
  2. `H1` 全部守卫通过：`$e0StrictRefreeze` 5 文件相对 `$e0` 零净差异且无后续提交；包级 `M4-Pkg1验收要求.md` 相对 `$e0` 整文件零净差异且无后续提交；受审范围相对 `$s4aCand` 零差异且无 `??` 未跟踪条目；`M4-Pkg1-S4A验收要求.md` 整文件零差异且 `SHA-256` 等于 `$s4aFrozenSha256`；`data/` 零新增残留；
  3. 逐段核查全部 `S4A-D3` 授权差异均未触犯 6 项绝对禁止、未越出 3 项预授权边界、业务源码与封版契约零擅改；逐段核查 `M4-Pkg1-S4A任务进度.md` 仅改动获准记录区域、冻结锚点记录段零改动；
  4. 核实 `P1-CR-02`（`2d1c52d`，白名单内 `protocol.py`，不冲突）与 `P1-CR-03`（`eb0386f`，封版 `mcp_server/_mock_v2_diplo.py` + 白名单外 `tests/m2/test_m2v2_wpd_diplomacy.py`，双重冲突）的完整差异清单与说明材料已备齐，且明确未将 `P1-CR-03` 判定为 `S4-A` 已解决、未代签包级 `AC-12`。
* **必须留存**：`V1` 独立只读重验的 `C0` ~ `H1` 原始退出码与摘要、逐条 `S4A-AC-01` ~ `S4A-AC-12` 判定表（`PASS` / `REJECT`）及 `S4A-AC-13` 前置核验结论、`S4A-D3` 差异逐段审阅记录、进度文档获准区审阅记录与 `P1-CR-02`/`P1-CR-03` 核查摘要。
* **失败条件**：未在同一固定 `$s4aCand` 上独立完整重验；任一 `H1` 守卫失败或出现受审范围 `??` 未跟踪条目；任一 `S4A-D3` 差异越界或触犯 6 项绝对禁止；进度文档冻结锚点段被改动；将 `P1-CR-03` 判为已解决；或提前签结包级 `AC-12`。
* **专项判定口径**：上述全部 4 项均实证通过，判专项 `PASS`；否则 `REJECT`（退回 `E1` 受控返工）。
* **上位包级 §四 映射目标状态**：`⏳ 待验收`（**严禁代签包级 `AC-12`**，留待 `S4-B` 与 `S5` 承接）

---

### `S4A-AC-13`：总结签收、授权回写包级文档、`H1Z` 回写后终审守卫与 `S4-B` 交接闭环
* **上位映射**：无上位映射（`S4-A` 专项闭环条款）
* **主责阶段**：`Z1`（前置条件由 `V1` 核验，`Z1` 执行回写与 `H1Z` 守卫后最终签结）
* **核验范围**：候选版 `$s4aCand` 零漂移状态、三份获准回写文档（`M4-Pkg1-S4A任务进度.md`、`M4-Pkg1任务进度.md`、`M4-Pkg1验收要求.md`）、`H1Z` 回写后守卫、`S4-B` 交接包与 `P1-CR-03` 双重冲突说明。
* **必须证明**：
  1. 承接 `V1` 针对 `S4A-AC-01` ~ `S4A-AC-12` 全部 `PASS` 结论与 `S4A-AC-13` 前置核验确认，且 `$s4aCand` 受审范围无漂移；
  2. 完成三份文档的精确授权回写：
     * `M4-Pkg1-S4A任务进度.md`：仅更新获准记录区域（§二阶段状态、§四终版签收与回写状态、§六证据索引与 §七 `Z1` 交接窗口），冻结锚点段零改动；
     * `M4-Pkg1验收要求.md`：仅回写 §四 授权单元格——`AC-01`、`AC-11` 填 `🔶 S4-A 分项通过（待 S4-B）`，`AC-02` ~ `AC-10` 填 `✅ 通过`，`AC-12` 保持 `⏳ 待验收`；冻结声明、§一~§三、§五 100% 零改动；
     * `M4-Pkg1任务进度.md`：仅更新 §一 状态看板、§三 `S4-A` 阶段行、§五 `S4-A` 检查清单与 §七 追加的 `S4-A` 交接窗口，不改动 `S4-B`/`S5` 待启动状态或既有历史记录；
  3. 执行 §四 **`H1Z` 回写后守卫** 100% 通过（含 `H1` 公共块、排除三文档外受审区零差异且无 `??` 未跟踪、`M4-Pkg1-S4A验收要求.md` 整文件与 `SHA-256` 持续锁定、三份获准回写文档按各自法定基线逐段核查零越界）；
  4. 正式交付 `S4-B` 交接包及书面 **`P1-CR-03` 双重冲突说明**（明确 `P1-CR-02` `2d1c52d` 不冲突、`P1-CR-03` `eb0386f` 须在 `S4-B` 启动前取得用户书面裁定作为硬前置）。
* **必须留存**：三份获准回写文档各自法定基线的 `git diff` 逐段审阅结论、`H1Z` 完整执行输出与退出码、`S4-B` 交接包与 `P1-CR-03` 双重冲突说明全文位置及 `Z1` 终审签结记录。
* **失败条件**：在 `V1` 未全量 `PASS` 时提前回写；包级 §四 任一单元格回写偏离 `S4A-D5` 目标字样（含误签 `AC-12`）；包级文档冻结区或 `S4-B`/`S5` 状态被越权改动；`H1Z` 任一守卫失败；或缺失 `P1-CR-03` 双重冲突说明与 `S4-B` 硬前置声明。
* **专项判定口径**：上述全部 4 项及 `H1Z` 100% 通过后，由 `Z1` 最终签结本条 `PASS`，宣告 `M4-Pkg1-S4A` 正式闭环；否则 `REJECT`。
* **上位包级 §四 映射目标状态**：无上位映射（仅在 `M4-Pkg1-S4A任务进度.md` §四 签结）

---

## 四、 正式命令矩阵与 H1 / H1Z 守卫

> [!TIP]
> 以下 PowerShell 命令均以工作区根目录 `C:\Users\Chen\Documents\My Games\Sid Meier's Civilization 5` 为当前工作目录执行；`E7` 与 `V1` 必须在**同一 PowerShell 会话**内连续执行 `C0` → `C1`/`C2`/`C3+`/`C3-`/`C4` → `H1`。

### 4.1 `C0` 环境与基线取证（只读）
```powershell
# C0.1 记录父进程 python 与项目 .venv python 解释器身份（验证后续原样 python 自举落入 Civ5AgentBridge\.venv）
python -c "import sys; print('PARENT_EXE=', sys.executable); print('PARENT_PREFIX=', sys.prefix)"
& "Civ5AgentBridge\.venv\Scripts\python.exe" -c "import sys; print('VENV_EXE=', sys.executable); print('VENV_PREFIX=', sys.prefix)"

# C0.2 记录仓库 HEAD、工作区状态、data/ 基线清单、MCP 相关进程快照与冻结验收文档 SHA-256（禁用 core.quotepath 防止 Windows Git 将中文路径八进制转义导致白名单比对误报）
git -C "Civ5AgentBridge" rev-parse HEAD
git -c core.quotepath=false -C "Civ5AgentBridge" status --short --ignored=matching
git -c core.quotepath=false -C "Civ5AgentBridge" status --short --ignored --untracked-files=all -- data
Get-ChildItem -LiteralPath "Civ5AgentBridge\data" -Recurse -Force -ErrorAction SilentlyContinue | Select-Object FullName, Length, LastWriteTime
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'civ5-mcp|mcp_server' } | Select-Object ProcessId, Name, CommandLine
Get-FileHash -LiteralPath "Civ5AgentBridge\docs\M4\game_adapter\M4-Pkg1-S4A验收要求.md" -Algorithm SHA256
```

### 4.2 `C1` ~ `C4` 正式执行命令（逐字沿用包级 `M4-Pkg1验收要求.md` §三原文）
```powershell
# 1. 运行 M4-Pkg1 默认模式与严格全量模式（AST红线 + 层间单向依赖 + 零急切加载 + 中文docstring + 全部 game_adapter 单测）
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py"
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --strict-all

# 2. 验证 -k / --filter 筛选模式（命中返回 0，无匹配返回非零退出码）
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" -k "ShortCode"
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --filter "__nonexistent_case_should_fail__"  # 预期非零退出码

# 3. 单独以严格告警转错模式复核全部 M4-Pkg1 测试文件
& "Civ5AgentBridge\.venv\Scripts\pytest.exe" -v -W error "Civ5AgentBridge\tests\m4\game_adapter"
```

| 命令编号 | 对应命令 | 预期退出码 | 刚性判定口径 |
| :---: | :--- | :---: | :--- |
| **`C1`** | `python "Civ5AgentBridge\tests\run_m4pkg1_tests.py"` | `0` | 原样 `python` 自动切入 `.venv`；阶段 1 静态审计与阶段 2 全量测试零失败、零警告；节点数严格为 `3745 + N`（`N > 0`）且与 `C2`/`C4` 双向零差集 |
| **`C2`** | `python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --strict-all` | `0` | 全量严格模式零失败、零警告；节点集合与 `C1`/`C4` 双向零差集（总数 `3745 + N`） |
| **`C3+`** | `python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" -k "ShortCode"` | `0` | 实质命中并执行 `>= N > 0` 项 `ShortCode` 契约测试，零失败、零警告（严禁零命中） |
| **`C3-`** | `python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --filter "__nonexistent_case_should_fail__"` | **非零**（当前运行器将 pytest 退出码 `5` 归一化为 `1`） | 正式判据为**非零退出码**且日志证明仅因 pytest 零匹配产生；严禁把 `C3-` 非零退出解释为测试失败 |
| **`C4`** | `& "Civ5AgentBridge\.venv\Scripts\pytest.exe" -v -W error "Civ5AgentBridge\tests\m4\game_adapter"` | `0` | `-W error` 严格告警转错零警告、零失败；节点集合与 `C1`/`C2` 双向零差集（总数 `3745 + N`） |

### 4.3 `H1` / `H1Z` 完整只读守卫命令块

#### A. `H1` 公共块（`E1` ~ `V1` 及 `H1Z` 均必须执行）
```powershell
$repo = 'Civ5AgentBridge'
$e0 = 'beee221774cdb4ee64fe922a2c7eb39eca65ab66'
$e0StrictRefreeze = @(
  'src/civ5_agent_console/schemas/orchestrator.py',
  'tests/m4/test_m4c0_orchestrator_schemas.py',
  'tests/m4/foundation/test_media_asset_store.py',
  'docs/M4/docs/模块4内部接口说明.md',
  'docs/M4/docs/模块4设计进度.md'
)

# 禁用 core.quotepath 防止 Windows Git 将中文路径八进制转义导致白名单比对误报
git -c core.quotepath=false -C $repo diff --stat 8ec5f08
if ($LASTEXITCODE -ne 0) { throw 'H1 失败：diff --stat 8ec5f08 执行失败' }

git -c core.quotepath=false -C $repo status --short --ignored=matching
if ($LASTEXITCODE -ne 0) { throw 'H1 失败：status 检查执行失败' }
# 判定规则：受审范围内不得出现任何 `??` 未跟踪条目，出现即 H1 不通过；`data/` 须零新增残留

git -c core.quotepath=false -C $repo diff --exit-code $e0 -- @e0StrictRefreeze
if ($LASTEXITCODE -ne 0) { throw 'H1 失败：$e0StrictRefreeze 5 文件存在净差异' }

$e0History = @(git -c core.quotepath=false -C $repo log --oneline "$e0..HEAD" -- @e0StrictRefreeze)
if ($LASTEXITCODE -ne 0) { throw 'H1 失败：$e0StrictRefreeze 历史审计命令失败' }
if (@($e0History | Where-Object { $_.Trim() -ne '' }).Count -gt 0) {
  $e0History
  throw 'H1 失败：$e0StrictRefreeze 存在 $e0 之后的提交历史'
}
```

#### B. `E1` ~ `V1` 包级验收守卫（`Z1` 回写前必须执行）
```powershell
$pkgAcceptance = 'docs/M4/game_adapter/M4-Pkg1验收要求.md'

git -c core.quotepath=false -C $repo diff --exit-code $e0 -- $pkgAcceptance
if ($LASTEXITCODE -ne 0) { throw 'H1 失败：E1~V1 期间包级验收要求相对 $e0 存在净差异' }

$pkgAccHistory = @(git -c core.quotepath=false -C $repo log --oneline "$e0..HEAD" -- $pkgAcceptance)
if ($LASTEXITCODE -ne 0) { throw 'H1 失败：包级验收要求历史审计命令失败' }
if (@($pkgAccHistory | Where-Object { $_.Trim() -ne '' }).Count -gt 0) {
  $pkgAccHistory
  throw 'H1 失败：E1~V1 期间包级验收要求存在 $e0 之后的提交历史'
}
```

#### C. `E7` / `V1` 候选版守卫（`Z1` 回写前必须执行）
```powershell
# 从 M4-Pkg1-S4A任务进度.md 状态总览卡填入 E1 冻结的 $s4aCand 与 Plan 冻结的 $s4aFrozenSha256
$s4aCand = '<填入 E1 冻结的 40 位 $s4aCand SHA>'
$s4aFrozenSha256 = '<填入 Plan 冻结的 M4-Pkg1-S4A验收要求.md SHA-256>'
$s4aProgress = 'docs/M4/game_adapter/M4-Pkg1-S4A任务进度.md'
$s4aAcceptance = 'docs/M4/game_adapter/M4-Pkg1-S4A验收要求.md'

git -c core.quotepath=false -C $repo diff --exit-code $s4aCand -- . ":(exclude)$s4aProgress"
if ($LASTEXITCODE -ne 0) { throw 'H1 失败：候选版受审范围相对 $s4aCand 存在未授权漂移' }

# 禁用 core.quotepath 防止 Windows Git 将中文路径八进制转义导致白名单比对误报
$candCommits = @(git -c core.quotepath=false -C $repo diff --name-only "$s4aCand..HEAD")
if ($LASTEXITCODE -ne 0) { throw 'H1 失败：候选版提交范围检查失败' }
$illegalCandCommits = @($candCommits | Where-Object { $_.Trim() -ne '' -and $_.Trim() -ne $s4aProgress })
if ($illegalCandCommits.Count -gt 0) {
  $illegalCandCommits
  throw 'H1 失败：$s4aCand..HEAD 存在专项进度文档之外的提交改动'
}

git -c core.quotepath=false -C $repo diff --exit-code $s4aCand -- $s4aAcceptance
if ($LASTEXITCODE -ne 0) { throw 'H1 失败：M4-Pkg1-S4A验收要求.md 相对 $s4aCand 存在漂移' }

$actualHash = (Get-FileHash -LiteralPath "$repo\$s4aAcceptance" -Algorithm SHA256).Hash
if ($actualHash -ne $s4aFrozenSha256) {
  throw "H1 失败：M4-Pkg1-S4A验收要求.md SHA-256 漂移（实际=$actualHash，预期=$s4aFrozenSha256）"
}

# 人工/V1 逐段审阅专项进度文档差异，确认仅改获准记录区域、冻结锚点记录段零改动
git -c core.quotepath=false -C $repo diff $s4aCand -- $s4aProgress
```

#### D. `H1Z` 回写后终审守卫（`Z1` 完成三文档授权回写后必须执行；执行前须同步运行上述 A 公共块）
```powershell
$s4aCand = '<填入 E1 冻结的 40 位 $s4aCand SHA>'
$s4aFrozenSha256 = '<填入 Plan 冻结的 M4-Pkg1-S4A验收要求.md SHA-256>'
$s4aProgress = 'docs/M4/game_adapter/M4-Pkg1-S4A任务进度.md'
$s4aAcceptance = 'docs/M4/game_adapter/M4-Pkg1-S4A验收要求.md'
$pkgProgress = 'docs/M4/game_adapter/M4-Pkg1任务进度.md'
$pkgAcceptance = 'docs/M4/game_adapter/M4-Pkg1验收要求.md'
$allowedZ1Docs = @($s4aProgress, $pkgProgress, $pkgAcceptance)

# 1. 工作区除三份获准回写文档外相对 $s4aCand 100% 零净差异
git -c core.quotepath=false -C $repo diff --exit-code $s4aCand -- . ":(exclude)$s4aProgress" ":(exclude)$pkgProgress" ":(exclude)$pkgAcceptance"
if ($LASTEXITCODE -ne 0) { throw 'H1Z 失败：三份获准回写文档之外存在漂移' }

# 2. $s4aCand..HEAD 提交改动文件须为三份获准回写文档的子集或为空（禁用 core.quotepath 防止 Windows Git 将中文路径八进制转义导致白名单比对误报）
$z1Files = @(git -c core.quotepath=false -C $repo diff --name-only "$s4aCand..HEAD")
if ($LASTEXITCODE -ne 0) { throw 'H1Z 失败：提交范围检查失败' }
$illegalZ1 = @($z1Files | Where-Object { $_.Trim() -ne '' -and ($allowedZ1Docs -notcontains $_.Trim()) })
if ($illegalZ1.Count -gt 0) {
  $illegalZ1
  throw 'H1Z 失败：$s4aCand..HEAD 包含获准三文档之外的改动'
}

# 3. M4-Pkg1-S4A验收要求.md 整文件与 SHA-256 持续绝对锁定
git -c core.quotepath=false -C $repo diff --exit-code $s4aCand -- $s4aAcceptance
if ($LASTEXITCODE -ne 0) { throw 'H1Z 失败：M4-Pkg1-S4A验收要求.md 相对 $s4aCand 发生漂移' }
$actualHash = (Get-FileHash -LiteralPath "$repo\$s4aAcceptance" -Algorithm SHA256).Hash
if ($actualHash -ne $s4aFrozenSha256) {
  throw "H1Z 失败：M4-Pkg1-S4A验收要求.md SHA-256 漂移（实际=$actualHash，预期=$s4aFrozenSha256）"
}

# 4. 逐段审查三份获准回写文档（严格按各自法定比较基线）
git -c core.quotepath=false -C $repo diff $s4aCand -- $s4aProgress
git -c core.quotepath=false -C $repo diff $s4aCand -- $pkgProgress
git -c core.quotepath=false -C $repo diff $e0 -- $pkgAcceptance
```

### 4.4 `H1` / `H1Z` 统一判定规则
1. **未跟踪文件与残留铁律**：执行 `git -c core.quotepath=false -C "Civ5AgentBridge" status --short --ignored=matching` 时（禁用 `core.quotepath` 防止 Windows Git 将中文路径八进制转义导致白名单比对误报），**受审范围内不得出现任何 `??` 未跟踪条目，出现即 `H1` / `H1Z` 直接判不通过**；且 `Civ5AgentBridge/data/` 必须相对 `C0` 零新增或变更残留。
2. **三份获准回写文档的法定比较基线与逐段审查口径（`H1Z` 必核）**：
   * **`M4-Pkg1-S4A任务进度.md`**：以 **`$s4aCand`** 为比较基线（`git -c core.quotepath=false -C "Civ5AgentBridge" diff $s4aCand -- $s4aProgress`），逐段确认差异仅位于签收表、台账、证据索引、交接日志与回写状态等获准记录区域，状态总览卡中的冻结锚点段零改动；
   * **`M4-Pkg1任务进度.md`**：以 **`$s4aCand`** 为比较基线（`git -c core.quotepath=false -C "Civ5AgentBridge" diff $s4aCand -- $pkgProgress`），逐段确认差异仅位于 §一 状态看板、§三 `S4-A` 阶段行、§五 `S4-A` 检查清单与 §七 追加的 `S4-A` 交接窗口，绝不改动 `S4-B`/`S5` 待启动状态或既有历史记录；
   * **`M4-Pkg1验收要求.md`**：**始终以 `$e0`**（`beee221774cdb4ee64fe922a2c7eb39eca65ab66`）为比较基线（`git -c core.quotepath=false -C "Civ5AgentBridge" diff $e0 -- $pkgAcceptance`），逐段确认全部差异 100% 严格位于 §四 授权单元格（`AC-01`/`AC-11` → `🔶 S4-A 分项通过（待 S4-B）`、`AC-02`~`AC-10` → `✅ 通过`、`AC-12` 保持 `⏳ 待验收`），冻结声明、§一~§三、§五 100% 零改动。

---

## 五、 受控返工与 `S4A-D3` 预授权红线

### 5.1 改动分级授权与返工控制矩阵

| 改动类别 | 是否预授权 | 适用范围与限制 | 必经审批与复核要求 | 触发动作 |
| :--- | :---: | :--- | :--- | :--- |
| **`S4A-D3` 预授权补证（仅限 3 项）** | ✅ 计划冻结预授权 | 仅限下述 3 项最小测试/运行器补证，严守 6 项绝对禁止与收集集合定义 | 全部登记于进度文档 §五 表 5.2，须经 `V1` 逐段代码核查 | 在 `E1` 完成后首次冻结 `$s4aCand`；若 `E2`~`V1` 阶段触发修改则重建 `$s4aCand` 并重跑受影响阶段及 `E7`/`V1` |
| **进度文档获准记录区更新** | ✅ 阶段内授权 | 仅限 `M4-Pkg1-S4A任务进度.md` 获准记录区，冻结锚点记录段零改动 | `V1` 与 `H1Z` 核对 `diff $s4aCand -- $s4aProgress` | 不重建 `$s4aCand` |
| **`Z1` 包级文档授权回写** | ✅ 仅 `V1` 全量 `PASS` 后授权 | 仅限 `M4-Pkg1验收要求.md` §四 授权单元格与 `M4-Pkg1任务进度.md` 指定四区 | 执行 `H1Z` 并按三文档各自法定基线逐段审阅 | 不重建 `$s4aCand` |
| **业务源码改动（`orchestrator/game_adapter/**/*.py`）** | ❌ 严禁擅改 | 不在 `S4A-D3` 预授权范围内 | 暂停受影响项，逐项向用户提交书面报批，获批后实施并经 `V1` 复核 | 原 `$s4aCand` 立即失效，退回 `E1` 重新冻结并全量重跑受影响阶段与 `E7`/`V1` |
| **封版目录、上位契约、冻结验收要求或 `S4A-D3` 6 项禁区改动** | ❌ 绝对禁止（除非书面特批） | 包括 `$e0StrictRefreeze` 5 文件、封版上游目录、本文档与 6 项禁区 | 必须暂停全部相关项并取得用户书面特批；如涉验收文档则须受控升版、独立复审并重新整文件冻结 | 重新锁定所有受影响基线并重跑全链路验收 |

### 5.2 “收集集合”定义、3 项预授权与 6 项绝对禁止
* **“收集集合”明确定义**：专指 `Civ5AgentBridge/tests/m4/game_adapter/` 目录下 `51` 个既有测试文件的发现集合、文件路径与 pytest/运行器发现规则保持不变；在既有文件内按 `S4A-D1` / `S4A-D3` 新增测试条目使总数为 `3745 + N`（原 `3745` 项零变更且 `N > 0`），不算篡改收集集合。
* **3 项预授权最小测试/运行器补证修补**：
  1. `S4A-D1`：在既有测试文件内新增具备实际增量覆盖的 `ShortCode` 契约测试；
  2. `AC-04`：补证无外交中断合法未推进样本（`NextTurnSyncResultDTO(synced=False, interrupted_by_diplo_prompt=False, runtime_mode='MOCK')`）；
  3. `AC-11`：补证模拟六子进程回归汇总测试（顺序、参数、全成功、任一失败、缺脚本、主入口短路、退出码汇总）。
* **6 项绝对禁止**：
  1. 改变退出码语义；
  2. 改变测试收集集合或发现规则；
  3. 改变 `-W error`；
  4. 改变严格模式；
  5. 改变或删除既有断言；
  6. 修改既有测试文件名。

### 5.3 12 条禁忌项（红线原文，严禁违反或缩略）
1. 不得把 `NextTurnSyncResultDTO` 增加 `timed_out` 字段。
2. 不得把 Layer 2 的 `executed=True, timed_out=True` 归入 AC-04。
3. 不得改变 `confirmation_sent` 两阶段语义。
4. 不得自动重放二次确认后的不明请求。
5. 不得把 C3- 的非零退出解释为测试失败。
6. 不得修改测试文件名。
7. 不得改变原有 3745 项基线口径。
8. 不得扩大 S4A-D3 预授权范围。
9. 不得把 `P1-CR-03` 判定为 S4-A 已解决。
10. 不得提前签结 `AC-12`。
11. 不得将 S4-B 或 S5 工作写入 S4-A 已完成事项。
12. 不得把 V1 的内部调度形式写成强制单路、双路或固定模型组合。

---

## 六、 `V1` 独立验收与 `Z1` 签收 / 交接 `S4-B` 规则

### 6.1 `V1` 独立只读全量验收规则（落实 `S4A-D4`）
1. **固定锚点与只读重验**：`V1` 必须以 `E7` 锁定的同一 `$s4aCand` 40 位 SHA 为唯一验收对象，独立完整重跑 `C0` → `C1`/`C2`/`C3+`/`C3-`/`C4` → `H1`，严禁直接沿用 `E1` ~ `E7` 自测日志代替独立执行，亦严禁在 `V1` 阶段直接修改代码或测试文件。
2. **逐项裁定与差异逐段核查**：`V1` 必须对 `S4A-AC-01` ~ `S4A-AC-12` 逐条给出 `PASS` 或 `REJECT` 结论及可复验证据，同时核验 `S4A-AC-13` 前置条件、逐段核查 §五 全部 `S4A-D3` 授权差异并核验 `M4-Pkg1-S4A任务进度.md` 冻结锚点记录段零改动。
3. **自主组织原则**：本规范仅强制 `V1` 的验收范围、必跑命令、核验深度与门禁标准，**绝不强制约束 `V1` 或其他子会话内部采用单路/双路形式、具体执行器或模型组合**，由各会话自主组织调度。
4. **返工门禁**：`S4A-AC-01` ~ `S4A-AC-12` 任一条款或 `S4A-AC-13` 前置条件未获 `PASS`，均不得进入 `Z1`，须完整留痕 `REJECT` 意见并退回 `E1` 按 §五 受控返工规则处置。

### 6.2 `Z1` 签收、授权回写与 `S4-B` 交接规则（落实 `S4A-D5`）
1. **授权回写精确范围**：仅在 `V1` 全部 `PASS` 且确认 `$s4aCand` 零漂移后，`Z1` 方可执行三份获准文档回写：
   * `M4-Pkg1验收要求.md` §四 授权单元格：`AC-01`、`AC-11` → `🔶 S4-A 分项通过（待 S4-B）`（阶段过渡状态，不改变包级 L277 全部 12 项均 `✅ 通过` 方可结项的最终判据，由 `S4-B` 翻转）；`AC-02` ~ `AC-10` → `✅ 通过`；`AC-12` 保持 `⏳ 待验收`（绝不代签）；
   * `M4-Pkg1任务进度.md`：仅更新 §一 看板、§三 `S4-A` 阶段行、§五 `S4-A` 检查清单与 §七 追加的 `S4-A` 交接窗口，不改动 `S4-B`/`S5` 待启动状态或既有历史记录；
   * `M4-Pkg1-S4A任务进度.md`：仅更新获准记录区域与 `Z1` 交接窗口，冻结锚点段零改动。
2. **`H1Z` 终审必过与 `S4A-AC-13` 最终签结**：三文档回写完毕后必须执行 §四 `H1Z` 守卫（含 `H1` 公共块与三文档各自法定基线逐段审查），全绿无误后由 `Z1` 最终签结 `S4A-AC-13`。
3. **历史特批清单与 `P1-CR-03` 双重冲突说明（`S4-B` 硬前置）**：
   * `Z1` 交接包必须明确列出两项 S3 期间历史特批提交及其审计定性：
     * **`P1-CR-02`**（`2d1c52d501553c88e63ba504456da89c1c953eea` / `2d1c52d`）：仅改动白名单内文件 `src/civ5_agent_console/orchestrator/game_adapter/protocol.py`，与包级白名单及封版边界**不冲突**；
     * **`P1-CR-03`**（`eb0386f51931fc4d962b3fa69c21c41da82c8fe3` / `eb0386f`）：同时改动已封版目录文件 `src/civ5_agent_console/mcp_server/_mock_v2_diplo.py` 与白名单外文件 `tests/m2/test_m2v2_wpd_diplomacy.py`，构成**封版保护与目录白名单双重冲突**；
   * **`S4-B` 硬前置声明**：`S4-A` 仅负责如实提交上述双重冲突说明与证据清单，**严禁将 `P1-CR-03` 判定为 `S4-A` 已解决**；必须在 `S4-B` 启动前就 `P1-CR-03` 取得用户书面裁定（明确其在基于 `8ec5f08` 审计中的正式豁免或处置口径），方可启动 `S4-B`。

---

## 七、 受控修订审批记录表

> [!WARNING]
> **受控修订留痕硬规则**：本文档一经 `Plan` 正式冻结即整文件锁定。**任何后续在本表中新增修订登记的行为本身即构成对本文档的受控修订**，必须事先取得用户显式书面批准、经独立复审 `PASS` 后重新整文件冻结，并同步刷新 `M4-Pkg1-S4A任务进度.md` 状态总览卡及 `H1` / `H1Z` 守卫所使用的 `$s4aFrozenSha256` 基线。

| 修订版本 | 批准日期 | 关联变更申请编号 | 修订摘要 | 审批与复审依据 |
| :---: | :---: | :---: | :--- | :--- |
| `v0.9`（候审稿） | `⏳ 待批准` | 初始编制 | `S4-A` 阶段初始编制，固化 `S4A-D1`~`S4A-D5`、12 条禁忌项、`S4A-AC-01`~`S4A-AC-13`、包级 §三 原样 `C1`~`C4`、`H1`/`H1Z` 守卫与 `S4-B` 交接红线 | 待独立复审 `PASS` 与用户书面批准后升版 `v1.0` 并登记整文件冻结 `SHA-256` |

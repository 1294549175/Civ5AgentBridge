# M4-Pkg1（游戏适配器子包 `orchestrator/game_adapter`）冻结验收要求

> [!CAUTION]
> **【冻结锁定声明 · 计划阶段定稿，开发阶段严禁擅自修改】**
> 本文档已完成 Codex `gpt-6.2-sol`（`medium`）第 2 轮全量复审 `VERDICT: PASS` 并经用户确认正式冻结（**冻结基线版本 `v1.0`，正式锁定日期 `2026-12-12`**）。
> **`v1.1` 受控升版与再冻结**（`2026-12-13`）经用户书面批准 `P1-CR-01` / `M4-SYNC-04`，仅在 `S2-E0` 窗口一次性受控修订本次特批项并立即重新冻结。修订范围仅限本次获批契约与配套审计口径，其余条款 100% 不变，后续继续严格锁定。`S2-E0` 完工提交锚点记为 `$e0`，后续分层锁定规则见 §一与 `AC-12.1`。
> **`v1.2` 受控升版与再冻结**（批准日期 `2026-12-25`，落地日期 `2026-12-26`）经用户书面裁定批准 `P1-CR-03` 两单文件受控升版 `v1.2`，于 `S4-B E0` 窗口一次性落盘 `P1-CR-03` 精确豁免及 `19b9f90`/`a6fc638`（`M4-S1工作计划.md`）合并拓扑历史事实审计口径澄清（非业务豁免），仅修订顶部冻结声明、§一、`AC-12.1`、§三 `S4-B` 审计脚本与 §五记录表共五处获批区域，其余条款（含 `AC-01` ~ `AC-11`、`AC-12.2` 与 §四签收表）100% 不变并立即重新冻结。本次升版提交确立的新自锁比较基线记为 `$e0v12`（动态锚点统一登记于专项台账 [`M4-Pkg1-S4B任务进度.md`](M4-Pkg1-S4B任务进度.md) 状态总览 B 区及 §五，本文档内不自填提交 SHA），`v1.2` 自锁三规则见 §一与 `AC-12.1`。
> 1. 在后续所有开发阶段（`S1` ~ `S3`）、独立全量验收测试阶段（`S4-A` / `S4-B`）与结项文档阶段（`S5`）中，**严禁任何会话私自删减、改写、降级或放宽本文档中的任一验收条款（`AC-01` ~ `AC-12`）**；
> 2. 若验收测试发现任一条款未通过，**必须修复代码或补齐测试直至 100% 满足条款**，绝不允许为迎合当前实现而修改验收要求；
> 3. **唯一例外变更通道**：仅当遇到客观不可抗力（如上游第三方库破坏性变更或与上位架构裁定存在真实冲突）时，执行会话须先在 [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md) §六「待审批验收/契约变更申请台账」中登记原因与备选方案，**暂停变更并等待用户显式书面批准**；获批后方可在本文档 §五「受控修订审批记录表」留痕并受控更新；
> 4. 在 `S4` / `S5` 阶段，除本次经用户书面裁定的一次性 `S4-B E0` 受控升版 `v1.2` 例外外，仅允许按既定授权填写 §四「分会话验收证据签收表」中的**验收状态、实测输出摘要与签收会话/日期**（`S4-B Z1` 及 `S5` 均须严格遵循 §一与 `AC-12.1` 确立的 `v1.2` 自锁三规则），不得改动 §二 中的验收条款正文。
>
> **颗粒度边界说明（四锁四不锁）**：本文档刚性锁定**架构红线、对外端口与 DTO 不变量、业务安全铁律及工程回归门禁**；显式不锁死 `Layer 0` / `Layer 1` / `Layer 2` 内部的私有 `.py` 文件拆分、内部辅助类名、渲染像素配色细节及自愈纠偏提示词措辞，留待各层专项详细设计会话自主决策。

---

## 一、 验收基准来源与目录级交付白名单

* **Plan 起始基线提交**：`Civ5AgentBridge` 仓库 `HEAD = 8ec5f08`
* **上位依据**：
  * [`模块4设计说明.md`](../docs/模块4设计说明.md)（八大跨包红线 `M4-R01` ~ `M4-R08` 与 §4.2 包 1 职责及排除边界）
  * [`模块4内部接口说明.md`](../docs/模块4内部接口说明.md)（§2 DTO 契约、§3.2 `game_adapter` 三大抽象端口、§4 供需矩阵、§5.2 任务 1 单协程 Owner Task 契约）
  * [`模块4设计进度.md`](../docs/模块4设计进度.md)（7 项顶层锁定决策与 `M4-SYNC-01`~`M4-SYNC-03` 基线，以及经用户书面批准的 `M4-SYNC-04` / `P1-CR-01` 受控变更依据）
  * [`模块2功能与调用接口说明书.md`](../../M2/模块2功能与调用接口说明书.md)（M2 55 项标准 MCP Tools 契约、`LIVE`/`MOCK` 模式与 8 类高危 `confirm_token` 协议）
  * [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md)（已用户拍板的 6 项 `M4-Pkg1` 专项决策 `P1-D1` ~ `P1-D6`）
* **验收覆盖对象（`M4-Pkg1` 目录级交付白名单，遵循 `P1-D6`）**：
  * `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/**/*.py`（含包入口 `__init__.py` 及 `Layer 0` / `Layer 1` / `Layer 2` 全部源码模块）
  * `Civ5AgentBridge/tests/m4/game_adapter/**/*.py`（含 `__init__.py`、各层单元测试与包内局部 Mock 夹具）
  * `Civ5AgentBridge/tests/run_m4pkg1_tests.py`（独立两阶段一键验收脚本）
  * `Civ5AgentBridge/docs/M4/game_adapter/*.md`（含 `M4-Pkg1任务进度.md`、`M4-Pkg1验收要求.md`、各层详细设计记录及 `S5` 交付的 `M4-Pkg1功能与调用接口说明书.md`）
  * `Civ5AgentBridge/docs/M4/docs/模块4设计进度.md`（仅 `S5` 回写 `M4-Pkg1` 完成状态、结项会话日志及按需登记的 `M4-SYNC-*`；若无跨包契约文字澄清则 `模块4内部接口说明.md` 与 `模块4设计说明.md` 保持零改动）
* **`S2-E0` 一次性获批受控例外（`P1-CR-01` / `M4-SYNC-04`）**。仅允许在该窗口修订以下 6 份文件，路径均相对 `Civ5AgentBridge/`。`S2-E0` 完工后立即以 `$e0` 再冻结，`S2-E1` ~ `S2-V1` 期间全部 6 份 `$e0Refreeze` 必须相对 `$e0` 整文件零净差异且无后续提交历史。
  * **全周期永久再冻结 4 文件（`$e0PermanentRefreeze`）**。`src/civ5_agent_console/schemas/orchestrator.py`（仅 `ShortCodeEntryDTO.entity_id` 契约、对应校验与中文注释）、`tests/m4/test_m4c0_orchestrator_schemas.py`、`tests/m4/foundation/test_media_asset_store.py`、`docs/M4/docs/模块4内部接口说明.md`，自 `$e0` 至 `S5` 结束始终整文件零净差异、零后续提交历史。
  * **分阶段受控锁定文件 `docs/M4/docs/模块4设计进度.md`**。`S2-E0` 仅登记 §4.3 `M4-SYNC-04`，`S2-E1` ~ `S4-B` 期间相对 `$e0` 整文件零净差异、零后续提交历史。仅在 `S5` 结项阶段允许回写 `M4-Pkg1` 完成状态与结项日志，严禁改动 §4.3 `M4-SYNC-04` 及之前既有记录。上列既有 `S5` 回写权限受此边界约束。
  * **分阶段受控锁定文件 `docs/M4/game_adapter/M4-Pkg1验收要求.md`（`v1.2` 自锁三规则）**。`S2-E0` 受控升版至 `v1.1`（`$e0 = beee221`），`S2-E1` ~ `S3` 期间相对 `$e0` 整文件零净差异、零后续提交历史；`S4-A` 按授权完成 §四分项签收。经用户 2026-12-25 书面裁定于 `S4-B E0` 一次性受控升版至 `v1.2`（确立新自锁比较基线 `$e0v12`，动态锚点统一登记于 [`M4-Pkg1-S4B任务进度.md`](M4-Pkg1-S4B任务进度.md) 状态总览 B 区及 §五），此后严格执行 **`v1.2` 自锁三规则**：① `$e0`（`beee221`）`..$e0v12` 对本文档仅含既有 `S4-A` §四签收（`beee221..$s4bStart`）与 `S4-B E0` 五处获批修订（`$s4bStart..$e0v12`）；② `$e0v12..HEAD` 在 `S4-B Z1` 前保持整文件零净差异、零非空修改提交，`Z1` 仅允许修改 §四 `AC-01`、`AC-11`、`AC-12` 三行第 4～6 列（前两项翻转为 `✅ 通过`，`AC-12` 置为过渡态 `🔶 S4-B 审计通过（待 S5）`），冻结声明、§一、§二条款正文、§三及§五永久锁定；③ `S5` 继续沿用 `$e0v12` 作为比较基线，保留原 `S5` 说明书定稿、上位回写与最终签收责任（`AC-12` 最终翻转为 `✅ 通过` 归属 `S5`）。
  * `docs/M4/game_adapter/M4-Pkg1任务进度.md` 按既定台账权限在 `S2-E0` 与各阶段结项回写，不属于上述 6 份特批再冻结文件。`模块4设计说明.md` 仍保持零改动，本例外不得扩展至其他封版路径。
* **`P1-CR-03` 两单文件精确例外（经用户 2026-12-25 书面裁定，于 `S4-B E0` 随 `v1.2` 落地）**：仅精确豁免 `src/civ5_agent_console/mcp_server/_mock_v2_diplo.py` 与 `tests/m2/test_m2v2_wpd_diplomacy.py` 两单文件（严禁放宽至所属目录）。要求 `8ec5f08..HEAD` 对该两文件的非合并修改提交集合严格等于 `{eb0386f51931fc4d962b3fa69c21c41da82c8fe3}`，`8ec5f08..eb0386f^` 与 `eb0386f..HEAD` 对两文件净差异均为零，且 `eb0386f` 对两文件的修改仅限 MOCK 询价零副作用（`applied=False`）修复与对应回归断言（`eb0386f` 其余 12 个文件按原 `P1-D6` 目录级交付白名单审计）。另注：`P1-CR-02`（`2d1c52d501553c88e63ba504456da89c1c953eea`）属白名单内历史特批，无需新增例外。
* **Git 合并拓扑历史事实审计口径澄清（非业务豁免）**：提交 `19b9f90d7fec1157269003036d9f0f372ed912fe` 的第一父并入预基线提交 `a6fc638dea39ee75b1f7fa46f9ef6af641e1f574`（且 `8ec5f08` 为 `19b9f90^2` 的祖先），致使 `8ec5f08..HEAD` 双点历史较 `--ancestry-path 8ec5f08..HEAD` 多出唯一额外路径 `docs/M4/docs/M4-S1工作计划.md`。该文件相对 `a6fc638` 必须同时满足**零净差异、零非合并修改提交（`--no-merges` 为空）、零组合差异路径（`--diff-merges=combined` 为空）**，审计时配合 `--ancestry-path` 核验 `P1-D6` 白名单，不扩大任何业务交付范围。

---

## 二、 刚性验收条款（`AC-01` ~ `AC-12`）

### `AC-01`：静态 AST 红线审计、层间单向垂直栈依赖与零急切加载（`M4-R01` / `M4-R02` / `M4-R08` / `P1-D2`）
* **验收标准**：
  1. **全包静态依赖红线（含 `__init__.py` 与全部子模块）**：
     * `orchestrator/game_adapter/**/*.py` 严禁直接、相对或动态（`__import__` / `importlib.import_module`）导入 `civ5_agent_console.mcp_server.*`、`civ5_agent_console.llm_gateway.*`、`langgraph`、`textual`、`cli_console.*` 或兄弟子包 `orchestrator.{foundation,agent_graph,control_plane}.*`；
     * 严禁以任何形式（含子进程命令拼装）调用后台评判 CLI `civ5-mcp oracle-snapshot`；
     * 严禁调用 `print()` 或直接访问 `sys.stdout`；
  2. **层间严格单向无环垂直栈（`P1-D2`）**：
     * 通过 AST 静态审计验证：`Layer 0` 严禁导入 `Layer 1` 或 `Layer 2`（且 `Layer 0` 严禁导入 `PIL`）；`Layer 1` 严禁导入 `Layer 2`；三层之间零循环导入；
  3. **零共享 `fakes/` 与干净子进程零急切加载**：
     * 仓库内不存在 `tests/m4/fakes/`（单测均在 `tests/m4/game_adapter/` 内局部构造 `MediaAssetStorePort` 等桩对象）；
     * 在独立干净子进程中分别导入 `civ5_agent_console`、`civ5_agent_console.orchestrator`、`civ5_agent_console.orchestrator.ports`，验证 `sys.modules` 均零急切加载 `mcp`、`PIL`、`langgraph`、`llm_gateway`。
* **对应验收批次**：`S4-A` + `S4-B`。

---

### `AC-02`：三大对外端口逐符号签名契约对齐与配置边界校验（`P1-D1` / `P1-D6`）
* **验收标准**：
  1. `orchestrator/game_adapter` 公开实现类（或经装配工厂产出的端口实例）通过 `isinstance(..., Port)` 以及 `inspect.signature` + `inspect.iscoroutinefunction` 与已封版 `orchestrator/ports.py` 中全部 3 个抽象端口精确逐符号对齐：
     * `ShortCodeResolverPort`（2 个同步方法：`resolve_entity`、`format_index_markdown`）；
     * `DeterministicGamePort`（6 个异步方法：`sync_turn_context`、`get_tactical_candidates`、`execute_command`、`scan_turn_blockers`、`end_turn_and_wait_sync`、`aclose`）；
     * `AgentReadOnlyToolsPort`（1 个同步方法 `list_tool_specs` + 1 个异步方法 `invoke_tool`）；
  2. 通道 A 具体实现类额外提供的快照保存/加载公开扩展方法（`P1-D1`）不得破坏上述 `DeterministicGamePort` 6 个方法的签名对齐，且 `orchestrator/ports.py` 保持 100% 零改动；
  3. 非法构造配置（如空/非法传输模式、非法 URL、非正超时参数或缺失必需依赖）均确定性抛出 `OrchestratorConfigError`。
* **对应验收批次**：`S4-A`。

---

### `AC-03`：Layer 0 — MCP 双传输单协程独占会话生命周期与并发健壮性（`P1-D1` / §5.2 任务 1）
* **验收标准**：
  1. **双传输同构接入（`P1-D1`）**：支持默认 `stdio` 子进程模式（对接真实 `civ5-mcp --mock-snapshot` 子进程）与可选 `streamable-http` URL 接入模式，两者统一收口于同一单协程 Owner Task 串行请求队列；
  2. **多协程并发串行化**：多个业务协程并发向会话发起只读/状态查询调用时，在单协程 Owner Task 内有序串行执行，无状态竞争、无消息错配、无事件循环卡死；
  3. **跨 Task 安全关闭与零孤儿进程**：从任意外部协程调用 `aclose()`（含并发重复调用、幂等重调）均由 Owner Task 自身有序退出 `anyio` CancelScope 并关闭底层会话；实测验证关闭后零残留 `civ5-mcp` 孤儿进程、零 `RuntimeError: Attempted to exit cancel scope in a different task`；关闭后继续发起任何调用均明确快速失败。
* **对应验收批次**：`S4-A`。

---

### `AC-04`：Layer 0 — M2 响应强类型解包、业务态/自愈分层与凭证脱敏（`M4-R06` / `P1-D5`）
* **验收标准**：
  1. **受控业务态精确识别**：准确识别并无损解包 M2 正常业务 DTO 以及四类受控业务门控态——`ConfirmRequiredDTO`、`ReadOnlyBlockedDTO`、`EndTurnResultDTO(status="BLOCKED")`、`NextTurnSyncResultDTO(timed_out=True)`，绝不将其误判为底层通道崩溃；
  2. **参数/规则拒绝与传输故障严格分层**：
     * 参数错误（`INVALID_PARAMS`）及明确的游戏规则前置拒绝被归类为可自愈业务错误结果（携带模型/调用方可读纠偏信息）；
     * 底层子进程意外强杀、管道 EOF、`BRIDGE_UNAVAILABLE`、`RPC_TIMEOUT` 或畸形不可解析协议载荷统一转化为结构化 `GameAdapterFaultDTO` / `GameAdapterFaultError`；
  3. **强制凭证脱敏**：注入含 `sk-...`、`Bearer ...`、`api_key=...` 等敏感文本的错误上下文或 HTTP 请求头故障时，产出的 `GameAdapterFaultError` / `GameAdapterFaultDTO` 100% 经 `redact_orchestrator_secrets` 脱敏，零明文凭据泄露。
* **对应验收批次**：`S4-A`。

---

### `AC-05`：Layer 1 — 整局永久粘性短码双向解析、类型过滤与迷雾合规（`P1-D3`）
* **验收标准**：
  1. **五类实体全覆盖与类型过滤**。完整覆盖 `OUR_UNIT`（`U*`）、`ENEMY_UNIT`（`E*`）、`OUR_CITY`（`C*`）、`ENEMY_CITY`（`X*`）、`CITY_STATE`（`S*`）五类 `ShortCodeEntityKindEnum`，支持短码字符串（大小写规范化）与真实整数 ID 双向精确解析，并严格校验 `expected_kind`（如将城市短码按 `UNIT` 解析返回 `None`），未命中返回 `None`。
     * 按 `P1-CR-01` / `M4-SYNC-04`，`ShortCodeEntryDTO.entity_id` 为严格非空且不含任何空白的语义化字符串 `str`，拒绝 `int` / `bool` / `bytes` / 空串 / 含空白值。单位（`U*` / `E*`）编码为 `owner_id:raw_id:Type`，`Type` 去除 `UNIT_` 前缀，升级当回合为 `owner_id:raw_id:OldType->NewType`，次回合收敛为 `owner_id:raw_id:NewType`。我城/敌城（`C*` / `X*`）为 `owner_id:city_id(人口)`，迷雾未知人口为 `owner_id:city_id(?)`；城邦（`S*`）为 `城邦类型短码:城邦ID(人口)`，未知人口为 `城邦类型短码:城邦ID(?)`（如 `MAR:23(?)`），类型短码完整覆盖 `CUL` / `MIL` / `MAR` / `MER` / `REL` / `UNK`。城市与城邦在未知人口时均严禁将默认 `0` 当作实测人口。
     * `resolve_entity(ref: str | int, expected_kind=...)` 保持 `orchestrator/ports.py` 方法签名 100% 零改动，兼容短码、当前/旧语义串（含升级或人口变化前的历史串）、M2 原生复合串及真实整数 `raw_id` 反查。仅对当前可见且在 `expected_kind` 下唯一命中的实体返回条目，类型不匹配或跨归属歧义返回 `None`。MCP 底层真实数字 ID 由 Layer 1 `parse_entity_raw_id(entry) -> int` 对五类编码精确反解。
     * 旧整数 `entity_id` 的 `.meta.json` 校验失败必须触发 `MediaAssetNotFoundError`，不得静默迁移或改写旧资产。
  2. **跨整局永久粘性单调递增不重置（`P1-D3`）**：
     * 同一 `game_id` 跨多回合连续同步（如 Turn `N` → Turn `N+1` → Turn `N+2`）或同回合重扫时，已分配实体的短码永久锁定不变（仅刷新最新已知坐标与状态）；
     * 实体阵亡或退入战争迷雾后，其原短码**绝不回收复用给新发现实体**；新揭盲/新生产的实体在对应前缀尾部单调递增追加新编号；
     * 切换至不同 `game_id` 时重置注册表，无跨局状态串扰；
  3. **索引一致性与战争迷雾铁律**：`format_index_markdown()` 与当前短码注册表严格一致；`REVEALED_FOG` 地块绝不注册或暴露任何隐藏敌我单位短码，未遇文明绝不泄露隐藏真名。
* **对应验收批次**：`S4-A`。

---

### `AC-06`：Layer 1 — 分页感知、纯内存离屏六边形渲染、零全局 HUD、迷雾遮罩与资产落盘（`M4-R04` / `P1-D2`）
* **验收标准**：
  1. **全量地图分页拉取（`P1-D2`）**：对接真实 `civ5-mcp` `MOCK` 子进程（或 >200 格大地图桩）时，自动按 M2 `get_explored_map` 单页上限（`<= 400`）循环分页拉全全部已探明地块，无静默截断丢格；
  2. **合法 PNG 与多视口/全叠加层渲染**：
     * 渲染输出具备标准 PNG 魔数（`b"\x89PNG\r\n\x1a\n"`）且可经 `PIL.Image.open` 无错解码，图像尺寸符合 `MapViewportSpecDTO` 契约；
     * 同时覆盖全景自适应视口与局部中心+半径缩放视口，支持 `TacticalOverlayEnum` 全部 8 类叠加层开关无错渲染及 `E/SE/SW` 规范三边河流绘制；
  3. **视觉红线刚性验证**：
     * **零全局数值 HUD**：图内严禁绘制顶部/底部全局数值状态栏（金币/科研/幸福度等标量信息统一输出至紧凑文本 `scalar_digest`）；
     * **战争迷雾遮罩安全**：`REVEALED_FOG` 格严禁绘制任何不可见单位图标或敌军短码徽标；
  4. **资产外置落盘（`M4-R04`）**：全景与局部渲染结果 100% 通过构造期注入的 `MediaAssetStorePort.put_png` 落盘换取不可变 `ImageRefDTO`（传入匹配视口与关联短码快照），所有对外返回 DTO 严禁夹带 PNG 二进制字节或 Base64 字符串；`survival_snapshot` 准确反映当前回合我方存活单位与血量。
* **对应验收批次**：`S4-A`。

---

### `AC-07`：Layer 2 通道 A — 态势同步、战术候选、清障扫描、跨回合/外交四态收尾与快照扩展（`P1-D1`）
* **验收标准**：
  1. 对接真实 `civ5-mcp` `MOCK` 子进程测通 `sync_turn_context`（返回完整 `TurnSyncContextDTO`，含非空 `overview_image_ref`、`short_code_table_md`、`scalar_digest`、`survival_snapshot`）；
  2. `get_tactical_candidates` 同时支持短码字符串与整数 `unit_id`，准确聚合原生合法候选动作/战损预测及可选 `preview_unit_path`（1~16 目标坐标）路径与 ETA 预演数据；
  3. `scan_turn_blockers` 完整扫描 24 类 `EndTurnBlockingTypes` 与 `get_pending_city_capture` 待决占领弹窗，准确标注 `requires_human_or_tier1`；
  4. `end_turn_and_wait_sync` 内部自动完成 `END_TURN` 两步 `confirm_token` 确认，并在单测/真子进程测试中 100% 覆盖四种确定性收敛态：`NEXT_TURN_READY`、`DIPLO_PROMPT_INTERRUPTED`（必带非空 `diplo_prompt: DiploPromptContextDTO`）、`BLOCKED_NOT_ENDED`（必带非空 `remaining_blockers`）、`WAIT_HEARTBEAT_TIMEOUT`；
  5. **快照测试扩展验证（`P1-D1`）**：通道 A 实现类开放的快照保存/加载公开扩展方法可对接 `civ5-mcp` 正常完成 `MOCK` 快照保存与加载切换，且保存至临时测试路径后无仓库默认快照污染。
* **对应验收批次**：`S4-A`。

---

### `AC-08`：Layer 2 通道 A — `execute_command` 零授权耦合、无条件自动核销 `confirm_token` 与三态回执语义（`M4-R03` 决策 5 / `P1-D5`）
* **验收标准**：
  1. **零授权耦合与全指令覆盖**：`execute_command` 仅接收 `AtomicGameCommandDTO`（零 `HighRiskGrantDTO` 参数、零令牌预览漂移比对）；覆盖 `AtomicCommandCategoryEnum` 全部 13 类指令路由，所有目标实体参数均同时兼容短码与真实整数 ID；
  2. **高危两步 `confirm_token` 内部无条件自动核销**：针对命中 M2 8 类高危门控返回 `ConfirmRequiredDTO(requires_confirmation=True, confirm_token=...)` 的写指令，适配器内部无条件自动携带 `confirm_token` 发起二次确认调用完成闭环，返回 `CommandExecReceiptDTO(ok=True, side_effect_committed=True, confirm_token_auto_consumed=True, ...)` 及准确 `delta_observation` / `derived_pending_prompts` / `new_turn_seq`；
  3. **三态对账故障二分必测项（`P1-D5`）**：
     * **二次确认调用发出前**：未知命令/分类不匹配、短码未命中、`ReadOnlyBlockedDTO`、`INVALID_PARAMS` 及明确的游戏规则前置拒绝，一律返回 `CommandExecReceiptDTO(ok=False, side_effect_committed=False)`（不抛异常）；
     * **首次发令阶段**：遇 MCP 断连/超时/载荷损坏等基础设施或协议故障，抛出 `GameAdapterFaultError` 且强制断言 `fault.confirmation_sent is False`；
     * **二次确认阶段故障注入必测**：自收到 `ConfirmRequiredDTO` 并发起携带 `confirm_token` 的第二次确认调用起，期间或之后发生的**任何故障**（须在单测中覆盖超时、通道断连、载荷损坏及其他结果不明异常响应），一律抛出 `GameAdapterFaultError` 且强制断言 `fault.confirmation_sent is True`（供下游 `Tier3ExecutorNode` 冻结高危授权防双花）。
* **对应验收批次**：`S4-A`。

---

### `AC-09`：Layer 2 通道 B — `AgentReadOnlyToolsPort` 100% 零写隔离、共享全量白名单与自愈回执（`M4-R03` 决策 4 / `P1-D4`）
* **验收标准**：
  1. **共享全量纯游戏域只读白名单与物理写隔离（`P1-D4`）**：
     * `list_tool_specs("TIER1_ADVISOR")` 与 `list_tool_specs("TIER2_CHIEF")` 返回相同全量纯游戏域只读工具集合，严禁包含任何 M2 游戏写工具、3 个快照/运维切换工具、编排虚拟工具（`submit_*`/`request_*`）及 `read_handoff_history`；传入非法 `role` 时明确拦截拒绝；
     * **服务端 `--read-only` 真实子进程实证（原生只读工具全集）**：连接以 `--read-only` 模式启动的真实 `civ5-mcp` 子进程，依次调用通道 B 暴露的全部原生只读查询工具（含局部看图底层地图查询，不含底层为 M2 双模写/询价入口的 `propose_or_execute_deal`），验证 **100% 零 `ReadOnlyBlockedDTO` 拦截**；
  2. **外交询价强制锁死 `evaluate_only=True` 与零写副作用实证**：因已封版 M2 `propose_or_execute_deal` 在校验 `evaluate_only` 前即执行服务端 `--read-only` 守卫，外交询价工具在常规可写 `MOCK` 真实子进程下验收——单测显式构造恶意 `ToolCallDTO`（入参强行传 `evaluate_only=False` 或夹带 `confirm_token`），验证适配器在转发前强制覆写 `evaluate_only=True` 并剥离 `confirm_token`，且调用前后对局状态零写变更（绝不执行真实外交签约）；
  3. **局部看图与自愈/故障回执契约**：
     * 局部缩放/战术高亮看图工具支持短码与坐标锚定，返回 `ReadOnlyToolResultDTO(ok=True, is_infra_fault=False)` 且携带合法 `new_image_ref: ImageRefDTO` 与 `local_short_codes`；
     * 调用未授权工具名、非法参数或未知短码均返回 `ReadOnlyToolResultDTO(ok=False, is_infra_fault=False)` 及模型可读自愈纠偏提示（不抛出未捕获异常中断子图）；
     * 底层 MCP 不可自愈断连/超时时，返回 `ReadOnlyToolResultDTO(ok=False, is_infra_fault=True, fault=<非空脱敏 GameAdapterFaultDTO>)`。
* **对应验收批次**：`S4-A`。

---

### `AC-10`：代码可读性、100% 中文文档注释规范与阶段评审闭环（`P1-D6`）
* **验收标准**：
  1. 全部 `orchestrator/game_adapter/**/*.py` 模块与 `tests/run_m4pkg1_tests.py` 均包含模块级中文 docstring（说明层职责与依赖红线）；
  2. `orchestrator/game_adapter/**/*.py` 中所有公开类、公开方法、公开函数与数据类均具备有效中文 docstring（解释**做了什么**及**原因**），AST 自动化抽检覆盖率达到 **100%**；
  3. 顶层计划（`Plan`）以及 `S1`（Layer 0）、`S2`（Layer 1）、`S3`（Layer 2）各层均遵守“先出具层内详细设计获用户审批、再编码、编码完工经独立跨模型只读评审 `PASS`”闭环，全部评审记录可追溯于 [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md) §七交接日志。
* **对应验收批次**：`S4-A`。

---

### `AC-11`：独立一键验收脚本（全运行模式）与全仓上游零回归验收
* **验收标准**：
  1. `Civ5AgentBridge/tests/run_m4pkg1_tests.py` 支持自动切入 `.venv`、默认模式、`-k / --filter` 筛选（匹配用例通过返回 `0`，无匹配返回非零退出码）、`--strict-all` 与 `--with-regression` 模式；默认及 `--strict-all` 退出码严格为 `0`（阶段 1 AST 红线/层间单向依赖/零急切加载/100% 中文 docstring 审计全通 + 阶段 2 `tests/m4/game_adapter/` 全量 pytest 通过，零失败、零警告）；
  2. 上游全部 6 套历史验收套件 100% 零回归通过（退出码均为 `0`）：
     * `python Civ5AgentBridge/tests/run_m2_tests.py`
     * `python Civ5AgentBridge/tests/run_m3_tests.py`
     * `python Civ5AgentBridge/tests/run_m4p1_tests.py`
     * `python Civ5AgentBridge/tests/run_m4p2_tests.py`
     * `python Civ5AgentBridge/tests/run_m4c0_tests.py --strict-all`
     * `python Civ5AgentBridge/tests/run_m4pkg4_tests.py --strict-all`
     * `python Civ5AgentBridge/tests/run_m4pkg1_tests.py --with-regression`
  3. 在 `Civ5AgentBridge` 根目录执行 `.venv\Scripts\pytest.exe`（自动覆盖 `tests/m2`、`tests/m3`、`tests/m4` 全量），退出码 `0`、零失败。
* **对应验收批次**：`S4-A`（`run_m4pkg1_tests.py` 各模式）+ `S4-B`（全仓上游零回归与根 `pytest`）。

---

### `AC-12`：基于基线 `8ec5f08` 的目录白名单、封版零侵入与 `S5` 结项交付验收
* **验收标准**：
  1. **基线提交历史与封版零侵入审计（`S4-B`）**：以 `Plan` 起始基线提交 **`8ec5f08`** 为锚点，同时执行 `git -C Civ5AgentBridge log --name-status 8ec5f08..HEAD`、`git -C Civ5AgentBridge diff --stat 8ec5f08` 与 `git -C Civ5AgentBridge status --short --ignored=matching`：
     * 已封版目录与上游契约 `mod/`、`src/civ5_agent_console/mcp_server/`、`src/civ5_agent_console/llm_gateway/`、`src/civ5_agent_console/orchestrator/foundation/`、既有 `src/civ5_agent_console/schemas/`、`src/civ5_agent_console/orchestrator/__init__.py`、`src/civ5_agent_console/orchestrator/ports.py` 及 `pyproject.toml` 相对 `8ec5f08` **100% 零改动且无非合并修改提交历史**。仅精确排除两单文件：`S2-E0` 获批契约特例 `src/civ5_agent_console/schemas/orchestrator.py`（`$e0 = beee221`）与 `P1-CR-03` 获批特例 `src/civ5_agent_console/mcp_server/_mock_v2_diplo.py`（`$cr03 = eb0386f`），严禁排除整个 `schemas/` 或 `mcp_server/`。其中 `schemas/orchestrator.py` 在 `8ec5f08..$e0` 的非合并修改提交仅 `{$e0}` 且差异仅限 `ShortCodeEntryDTO.entity_id` 契约修订（含对应校验与中文注释）。
     * 自 `8ec5f08` 起全部新增与修改文件严格限定于 §一 目录级交付白名单、`S2-E0` 六文件一次性受控例外与 `P1-CR-03` 两单文件精确例外内，例外不得扩大到其他文件或其他变更内容：`src/civ5_agent_console/mcp_server/_mock_v2_diplo.py` 与 `tests/m2/test_m2v2_wpd_diplomacy.py` 在 `8ec5f08..HEAD` 的非合并修改提交集合严格等于 `{eb0386f51931fc4d962b3fa69c21c41da82c8fe3}`，`8ec5f08..eb0386f^` 与 `eb0386f..HEAD` 净差异均为零，且 `eb0386f` 对该两文件的修改仅限 MOCK 询价零副作用（`applied=False`）修复与对应回归断言。同时按 §一合并拓扑历史事实审计口径配合 `--ancestry-path 8ec5f08..HEAD` 审计 `P1-D6` 白名单 ∪ `$e0` 六文件 ∪ `$cr03` 两文件，双点唯一额外路径 `docs/M4/docs/M4-S1工作计划.md`（源自 `19b9f90^1 == a6fc638`，`8ec5f08` 为 `19b9f90^2` 祖先）相对 `a6fc638` 必须满足零净差异、零非合并修改提交（`--no-merges` 为空）、零组合差异路径（`--diff-merges=combined` 为空）。
     * `$e0` 为从 `M4-Pkg1-S2任务进度.md` 交接日志取得的 `S2-E0` 再冻结提交 SHA。`S2-E1` ~ `S2-V1` 按已冻结 `M4-Pkg1-S2验收要求.md` §三 4.1 对全部 6 份 `$e0Refreeze` 执行相对 `$e0` 整文件零净差异、零后续提交历史审计。
     * 全周期至 `S4-B` / `S5`，§一明确列出的 4 份 `$e0PermanentRefreeze` 自 `$e0` 至 `S5` 结束始终整文件零净差异、零后续非合并提交历史。`docs/M4/docs/模块4设计进度.md` 在 `S2-E1` ~ `S4-B` 期间同样相对 `$e0` 整文件零净差异、零后续非合并提交历史，仅 `S5` 可按授权回写完成状态与结项日志，§4.3 `M4-SYNC-04` 及之前既有记录永久不变。`docs/M4/game_adapter/M4-Pkg1验收要求.md` 自 `S4-B E0` 升版 `v1.2` 起按 **`v1.2` 自锁三规则** 审计（比较基线 `$e0v12` 从专项台账 [`M4-Pkg1-S4B任务进度.md`](M4-Pkg1-S4B任务进度.md) 状态总览 B 区/§五 读取）：`$e0..$e0v12` 仅含既有 `S4-A` §四签收（`beee221..$s4bStart`）与 `S4-B E0` 五处获批修订（`$s4bStart..$e0v12`）；`$e0v12..HEAD` 在 `Z1` 前零净差异、零非空修改提交，`Z1` 仅允许改 §四 `AC-01`、`AC-11`、`AC-12` 三行第 4～6 列（冻结声明、§一、§二条款正文、§三及§五永久零改动）；`S5` 继续沿用 `$e0v12` 为比较基线完成最终签收。
     * 核实运行全部测试后 `Civ5AgentBridge/data/`（含 `data/snapshots/`、`data/m4_foundation/` 等）零未跟踪或被忽略的测试残留污染文件；
  2. **`S5` 结项文档与上位台账交付（`S5`）**：
     * 交付 `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1功能与调用接口说明书.md`，完整涵盖三层架构与排除边界、MCP 双传输与超时配置、三大对外端口与通道 A 快照扩展方法签名/入参/返回值/异常契约、整局粘性短码与空间渲染视口/图层规范、13 类原子写指令与全量只读工具速查及面向 `agent_graph`/`control_plane`/`M6-Lite` 的标准调用指引，并通过独立跨模型复审 `PASS`；
     * 核查上位 [`模块4设计进度.md`](../docs/模块4设计进度.md) 已将 `M4-Pkg1` 状态回写为 `✅ 已完成` 并追加结项会话日志；
     * 核查 [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md) 中 `Plan` 与 `S1` ~ `S4` 全部标记 `✅ 已完成`、本文档 §四 `AC-01` ~ `AC-11` 全部签收 `✅ 通过` 且各会话交接日志完整，随后签收本条 `AC-12`、将 `S5` 置为 `✅ 已完成` 并向用户出具正式结项结论报告。
* **对应验收批次**：`S4-B`（基线审计）+ `S5`（结项交付）。

---

## 三、 `S4` 全量验收测试执行命令清单（分批次）

> [!TIP]
> 除非显式标注 `Push-Location "Civ5AgentBridge"`，以下 PowerShell 命令均以工作区根目录 `C:\Users\Chen\Documents\My Games\Sid Meier's Civilization 5` 为当前工作目录执行。

### 批次 `S4-A`：`M4-Pkg1` 专项全量静态审计、多模式运行与契约对账（覆盖 `AC-01` ~ `AC-10`、`AC-11` 部分）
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

### 批次 `S4-B`：全仓上游零回归与基于 `8ec5f08` 的白名单/封版审计（覆盖 `AC-01`、`AC-11`、`AC-12` 审计部分）
```powershell
# 1. 依次执行上游全部 6 套验收回归脚本与 Pkg1 回归联动模式（全部须退出码 0）
python "Civ5AgentBridge\tests\run_m2_tests.py"
python "Civ5AgentBridge\tests\run_m3_tests.py"
python "Civ5AgentBridge\tests\run_m4p1_tests.py"
python "Civ5AgentBridge\tests\run_m4p2_tests.py"
python "Civ5AgentBridge\tests\run_m4c0_tests.py" --strict-all
python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" --strict-all
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --with-regression

# 2. 在仓库根目录运行默认 pytest（覆盖 tests/m2 + tests/m3 + tests/m4 全量）
Push-Location "Civ5AgentBridge"
& ".\.venv\Scripts\pytest.exe"
Pop-Location

# 3. 以 Plan 起始基线 8ec5f08 与 v1.2 自锁基线 $e0v12 为锚点执行全周期白名单、封版零侵入与 v1.2 自锁审计（非交互式，支持从工作区根目录或仓库根目录运行）
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$OutputEncoding = [Text.UTF8Encoding]::new($false)
$env:PYTHONIOENCODING = 'utf-8'

function Resolve-S4BAnchors {
    <#
    .SYNOPSIS
    从专项台账 T 的状态总览 B 区解析 S4-B 动态锚点，并按阶段窗口契约执行唯一事实源、残留变量冲突与 Git 对象存在性校验。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet(
            'E0-A', 'E0-B-Pre', 'E0-B-Post', 'E1-Pre', 'E1-Post', 'E2',
            'E3-A-Pre', 'E3-A-Post', 'E3-B-Pre', 'E3-B-Post',
            'V1-Pre', 'V1-Post', 'Z1-Pre', 'Z1-Post'
        )]
        [string]$Phase,
        [hashtable]$StepAnchors = @{},
        [string]$LedgerPath = 'docs/M4/game_adapter/M4-Pkg1-S4B任务进度.md',
        [string]$LedgerContent = $null,
        [hashtable]$CallerAnchors = $null,
        [switch]$SkipGitVerify
    )

    $anchorNames = @('s4bStart', 'e0v12', 'e0Reg', 's4bCand', 's4bCandReg')

    # 在任何局部同名变量赋值前，捕获调用方会话中非空的同名残留变量
    if ($null -eq $CallerAnchors) {
        $CallerAnchors = @{}
        foreach ($aName in $anchorNames) {
            $v = Get-Variable -Name $aName -ErrorAction SilentlyContinue
            if ($null -ne $v -and $null -ne $v.Value -and ([string]$v.Value).Trim() -ne '') {
                $CallerAnchors[$aName] = [string]$v.Value
            }
        }
    }

    if ($null -eq $StepAnchors) { $StepAnchors = @{} }
    foreach ($k in $StepAnchors.Keys) {
        if ($anchorNames -cnotcontains [string]$k) {
            throw "非法的 -StepAnchors 锚点键名：$k"
        }
    }

    if ($null -eq $LedgerContent) {
        if (-not (Test-Path -LiteralPath $LedgerPath)) {
            throw "未找到专项台账文件：$LedgerPath"
        }
        $LedgerContent = Get-Content -LiteralPath $LedgerPath -Raw -Encoding UTF8
    }

    # 严格按行定位 B、C 标题行（区分大小写，各恰好出现 1 次且 B 在 C 前）
    $lines = $LedgerContent -split '\r?\n'
    $headerB = '### B. 阶段产出锚点登记区（审计唯一事实源，仅限对应登记窗口写入）'
    $headerC = '### C. 动态运行状态区（E0～Z1 获准更新）'
    $bIndices = @()
    $cIndices = @()
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -ceq $headerB) { $bIndices += $i }
        if ($lines[$i] -ceq $headerC) { $cIndices += $i }
    }
    if ($bIndices.Count -ne 1) {
        throw "台账 B 区标题缺失或重复（期望恰好 1 次，实测 $($bIndices.Count) 次）"
    }
    if ($cIndices.Count -ne 1) {
        throw "台账 C 区标题缺失或重复（期望恰好 1 次，实测 $($cIndices.Count) 次）"
    }
    if ($bIndices[0] -ge $cIndices[0]) {
        throw "台账 B/C 区标题顺序错误（B 行号 $($bIndices[0]) 必须小于 C 行号 $($cIndices[0])）"
    }
    $bLines = @()
    if ($cIndices[0] -gt ($bIndices[0] + 1)) {
        $bLines = @($lines[($bIndices[0] + 1)..($cIndices[0] - 1)])
    }

    # 仅在 B 区内逐锚点精确提取第 2 列反引号内完整值，并校验合法 40 位小写 SHA 或白名单占位文字
    $candPendingToken = '<S4B_CAND_SHA_' + 'PENDING>'
    $validPlaceholders = @{
        's4bStart'   = @('待 E0-B 登记')
        'e0v12'      = @('待 E0-B 登记')
        'e0Reg'      = @('待 E1 登记')
        's4bCand'    = @('待 E3 登记', $candPendingToken)
        's4bCandReg' = @('待 V1 登记')
    }

    $bParsed = @{}
    foreach ($aName in $anchorNames) {
        $rowHeadPattern = '^\|[ \t]*`\$' + [regex]::Escape($aName) + '`[ \t]*\|'
        $matchedRows = @($bLines | Where-Object { $_ -cmatch $rowHeadPattern })
        if ($matchedRows.Count -ne 1) {
            throw "台账 B 区锚点 `$$aName 匹配行数异常（期望恰好 1 行，实测 $($matchedRows.Count) 行）"
        }
        $valPattern = '^\|[ \t]*`\$' + [regex]::Escape($aName) + '`[ \t]*\|[ \t]*`([^`|\r\n]+)`[ \t]*\|'
        $m = [regex]::Match($matchedRows[0], $valPattern)
        if (-not $m.Success) {
            throw "台账 B 区锚点 `$$aName 第 2 列格式非法或缺少反引号包裹：$($matchedRows[0])"
        }
        $rawVal = $m.Groups[1].Value
        if ($rawVal -cmatch '\A[0-9a-f]{40}\z') {
            $bParsed[$aName] = @{ State = 'Registered'; Value = $rawVal }
        } elseif ($validPlaceholders[$aName] -ccontains $rawVal) {
            if ($aName -ceq 's4bCand' -and $rawVal -ceq $candPendingToken -and @('E3-A-Post', 'E3-B-Pre') -cnotcontains $Phase) {
                throw "台账 B 区锚点 `$s4bCand 的候选专用占位符仅允许在 E3-A-Post / E3-B-Pre 窗口出现（当前阶段：$Phase）"
            }
            $bParsed[$aName] = @{ State = 'Placeholder'; Value = $rawVal }
        } else {
            throw "台账 B 区锚点 `$$aName 含非法登记值或非法占位文字：$rawVal"
        }
    }

    # 按阶段窗口契约裁定各锚点来源并拦截任何冲突或越阶段注入
    $phaseRules = @{
        'E0-A'      = @{ MustReg = @();                                                      StepExplicit = @('s4bStart', 'e0v12'); PlaceholderOnly = @('e0Reg', 's4bCand', 's4bCandReg') }
        'E0-B-Pre'  = @{ MustReg = @('s4bStart', 'e0v12');                                   StepExplicit = @();                    PlaceholderOnly = @('e0Reg', 's4bCand', 's4bCandReg') }
        'E0-B-Post' = @{ MustReg = @('s4bStart', 'e0v12');                                   StepExplicit = @('e0Reg');             PlaceholderOnly = @('s4bCand', 's4bCandReg') }
        'E1-Pre'    = @{ MustReg = @('s4bStart', 'e0v12');                                   StepExplicit = @('e0Reg');             PlaceholderOnly = @('s4bCand', 's4bCandReg') }
        'E1-Post'   = @{ MustReg = @('s4bStart', 'e0v12', 'e0Reg');                          StepExplicit = @();                    PlaceholderOnly = @('s4bCand', 's4bCandReg') }
        'E2'        = @{ MustReg = @('s4bStart', 'e0v12', 'e0Reg');                          StepExplicit = @();                    PlaceholderOnly = @('s4bCand', 's4bCandReg') }
        'E3-A-Pre'  = @{ MustReg = @('s4bStart', 'e0v12', 'e0Reg');                          StepExplicit = @();                    PlaceholderOnly = @('s4bCand', 's4bCandReg') }
        'E3-A-Post' = @{ MustReg = @('s4bStart', 'e0v12', 'e0Reg');                          StepExplicit = @('s4bCand');           PlaceholderOnly = @('s4bCandReg') }
        'E3-B-Pre'  = @{ MustReg = @('s4bStart', 'e0v12', 'e0Reg');                          StepExplicit = @('s4bCand');           PlaceholderOnly = @('s4bCandReg') }
        'E3-B-Post' = @{ MustReg = @('s4bStart', 'e0v12', 'e0Reg', 's4bCand');               StepExplicit = @('s4bCandReg');        PlaceholderOnly = @() }
        'V1-Pre'    = @{ MustReg = @('s4bStart', 'e0v12', 'e0Reg', 's4bCand');               StepExplicit = @('s4bCandReg');        PlaceholderOnly = @() }
        'V1-Post'   = @{ MustReg = @('s4bStart', 'e0v12', 'e0Reg', 's4bCand', 's4bCandReg'); StepExplicit = @();                    PlaceholderOnly = @() }
        'Z1-Pre'    = @{ MustReg = @('s4bStart', 'e0v12', 'e0Reg', 's4bCand', 's4bCandReg'); StepExplicit = @();                    PlaceholderOnly = @() }
        'Z1-Post'   = @{ MustReg = @('s4bStart', 'e0v12', 'e0Reg', 's4bCand', 's4bCandReg'); StepExplicit = @();                    PlaceholderOnly = @() }
    }
    $rule = $phaseRules[$Phase]

    $resolved = @{}
    foreach ($aName in $anchorNames) {
        $entry = $bParsed[$aName]
        $hasStep = $StepAnchors.ContainsKey($aName) -and $null -ne $StepAnchors[$aName] -and ([string]$StepAnchors[$aName]).Trim() -ne ''
        $stepVal = if ($hasStep) { [string]$StepAnchors[$aName] } else { $null }
        $hasCaller = $CallerAnchors.ContainsKey($aName)
        $callerVal = if ($hasCaller) { [string]$CallerAnchors[$aName] } else { $null }

        if ($rule.MustReg -ccontains $aName) {
            if ($entry.State -cne 'Registered') {
                throw "阶段 $Phase 要求台账 B 区必须已登记 `$$aName，当前仍为占位：$($entry.Value)"
            }
            $sha = $entry.Value
            if ($hasCaller -and ($callerVal -cne $sha)) {
                throw "锚点 `$$aName 冲突：调用方会话残留值（$callerVal）与台账 B 区登记值（$sha）不一致"
            }
            if ($hasStep -and ($stepVal -cne $sha)) {
                throw "锚点 `$$aName 冲突：-StepAnchors 显式传入值（$stepVal）与台账 B 区登记值（$sha）不一致"
            }
            $resolved[$aName] = $sha
        } elseif ($rule.StepExplicit -ccontains $aName) {
            if ($entry.State -ceq 'Registered') {
                $sha = $entry.Value
                if ($hasCaller -and ($callerVal -cne $sha)) {
                    throw "锚点 `$$aName 冲突：调用方会话残留值（$callerVal）与台账 B 区登记值（$sha）不一致"
                }
                if ($hasStep -and ($stepVal -cne $sha)) {
                    throw "锚点 `$$aName 冲突：-StepAnchors 显式传入值（$stepVal）与台账 B 区登记值（$sha）不一致"
                }
                $resolved[$aName] = $sha
            } else {
                if (-not $hasStep) {
                    throw "阶段 $Phase 中台账 B 区 `$$aName 尚未登记，必须通过 -StepAnchors 显式提供合法 40 位小写 SHA（禁止依赖会话残留变量）"
                }
                if ($stepVal -cnotmatch '\A[0-9a-f]{40}\z') {
                    throw "阶段 $Phase 的 -StepAnchors['$aName'] 不是合法 40 位小写 SHA：$stepVal"
                }
                if ($hasCaller -and ($callerVal -cne $stepVal)) {
                    throw "锚点 `$$aName 冲突：调用方会话残留值（$callerVal）与 -StepAnchors 显式传入值（$stepVal）不一致"
                }
                $resolved[$aName] = $stepVal
            }
        } else {
            if ($hasStep) {
                throw "阶段 $Phase 禁止越阶段通过 -StepAnchors 注入未来锚点 `$$aName"
            }
            if ($entry.State -ceq 'Registered') {
                throw "阶段 $Phase 中未来锚点 `$$aName 不应提前在台账 B 区登记：$($entry.Value)"
            }
            $resolved[$aName] = $null
        }
    }

    if ($resolved['s4bStart'] -ceq $resolved['e0v12']) {
        throw "违规：`$s4bStart 与 `$e0v12 不能相同（$($resolved['s4bStart'])），禁止五区比较退化为空"
    }

    # 校验实际使用的每个动态锚点对应的 Git commit 对象存在
    if (-not $SkipGitVerify) {
        foreach ($aName in $anchorNames) {
            $sha = $resolved[$aName]
            if ($null -ne $sha) {
                $verified = (git -c core.quotepath=false rev-parse --verify "${sha}^{commit}")
                if ($LASTEXITCODE -ne 0 -or ([string]$verified).Trim() -cne $sha) {
                    throw "锚点 `$$aName 对应的 Git commit 对象不存在或校验失败：$sha"
                }
            }
        }
    }

    return $resolved
}

function Get-S4BAllowedExactPaths {
    <#
    .SYNOPSIS
    构建 P1-D6 精确文件白名单集合（区分大小写 Ordinal），并按需从台账 T §五 提取已获批登记的精确 R 附录文件名。
    #>
    [CmdletBinding()]
    param(
        [string]$LedgerContent = ''
    )

    $allowed = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
    $exactList = @(
        # 包内运行器
        'tests/run_m4pkg1_tests.py',
        # 包级主文档（3 份）
        'docs/M4/game_adapter/M4-Pkg1任务进度.md',
        'docs/M4/game_adapter/M4-Pkg1验收要求.md',
        'docs/M4/game_adapter/M4-Pkg1功能与调用接口说明书.md',
        # 阶段进度与验收文档（10 份）
        'docs/M4/game_adapter/M4-Pkg1-S1任务进度.md',
        'docs/M4/game_adapter/M4-Pkg1-S1验收要求.md',
        'docs/M4/game_adapter/M4-Pkg1-S2任务进度.md',
        'docs/M4/game_adapter/M4-Pkg1-S2验收要求.md',
        'docs/M4/game_adapter/M4-Pkg1-S3任务进度.md',
        'docs/M4/game_adapter/M4-Pkg1-S3验收要求.md',
        'docs/M4/game_adapter/M4-Pkg1-S4A任务进度.md',
        'docs/M4/game_adapter/M4-Pkg1-S4A验收要求.md',
        'docs/M4/game_adapter/M4-Pkg1-S4B任务进度.md',
        'docs/M4/game_adapter/M4-Pkg1-S4B验收要求.md',
        # S4-A E6 交接与闭环计划文档（9 份）
        'docs/M4/game_adapter/M4-Pkg1-S4A-E6-F1交接.md',
        'docs/M4/game_adapter/M4-Pkg1-S4A-E6-F1交接附录.md',
        'docs/M4/game_adapter/M4-Pkg1-S4A-E6-F2交接.md',
        'docs/M4/game_adapter/M4-Pkg1-S4A-E6-F2交接附录.md',
        'docs/M4/game_adapter/M4-Pkg1-S4A-E6-F3交接.md',
        'docs/M4/game_adapter/M4-Pkg1-S4A-E6-F3交接附录.md',
        'docs/M4/game_adapter/M4-Pkg1-S4A-E6-F4交接.md',
        'docs/M4/game_adapter/M4-Pkg1-S4A-E6-F4交接附录.md',
        'docs/M4/game_adapter/M4-Pkg1-S4A-E6问题闭环计划.md',
        # S4-B 常规阶段固定附录（T §四 L81，6 份）
        'docs/M4/game_adapter/M4-Pkg1-S4B-附录-E0-受控升版v1.2.md',
        'docs/M4/game_adapter/M4-Pkg1-S4B-附录-E1-上游回归与联跑.md',
        'docs/M4/game_adapter/M4-Pkg1-S4B-附录-E2-全仓默认Pytest.md',
        'docs/M4/game_adapter/M4-Pkg1-S4B-附录-E3-基线与封版审计.md',
        'docs/M4/game_adapter/M4-Pkg1-S4B-附录-V1-独立验收报告.md',
        'docs/M4/game_adapter/M4-Pkg1-S4B-附录-Z1-总结与回写审计.md',
        # S2-E0 六文件受控例外（其中 M4-Pkg1验收要求.md 已含于上）
        'src/civ5_agent_console/schemas/orchestrator.py',
        'tests/m4/test_m4c0_orchestrator_schemas.py',
        'tests/m4/foundation/test_media_asset_store.py',
        'docs/M4/docs/模块4内部接口说明.md',
        'docs/M4/docs/模块4设计进度.md',
        # P1-CR-03 两单文件受控升版
        'src/civ5_agent_console/mcp_server/_mock_v2_diplo.py',
        'tests/m2/test_m2v2_wpd_diplomacy.py'
    )
    foreach ($item in $exactList) { $null = $allowed.Add($item) }

    # 仅解析台账 T §五 表格数据行中已获批登记的精确 R 附录文件名（拒绝通配符与说明行示例）
    if (-not [string]::IsNullOrEmpty($LedgerContent)) {
        $lines = $LedgerContent -split '\r?\n'
        $inSec5 = $false
        foreach ($line in $lines) {
            if ($line -cmatch '^## 五、') { $inSec5 = $true; continue }
            if ($inSec5 -and $line -cmatch '^## 六、') { break }
            if ($inSec5 -and $line -cmatch '^\|' -and $line -cnotmatch '^\|\s*编号\s*\|' -and $line -cnotmatch '^\|\s*:?-+') {
                $rMatches = [regex]::Matches($line, '`(M4-Pkg1-S4B-附录-R[0-9A-Za-z]+-[^`|\\/<>\r\n*?\s]+\.md)`')
                foreach ($rm in $rMatches) {
                    $null = $allowed.Add('docs/M4/game_adapter/' + $rm.Groups[1].Value)
                }
            }
        }
    }

    return $allowed
}

function Test-P1D6AllowedPath {
    <#
    .SYNOPSIS
    区分大小写判定单个仓库相对路径是否落入 P1-D6 白名单 ∪ $e0 六文件 ∪ $cr03 两文件。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [System.Collections.Generic.HashSet[string]]$AllowedExactSet
    )

    if ($Path -cmatch '\Asrc/civ5_agent_console/orchestrator/game_adapter/.+\.py\z') { return $true }
    if ($Path -cmatch '\Atests/m4/game_adapter/.+\.py\z') { return $true }
    return $AllowedExactSet.Contains($Path)
}

function Assert-S4BPathAudit {
    <#
    .SYNOPSIS
    自动断言 --ancestry-path 白名单零违规，且双点全历史相对祖先链的唯一额外路径仅为 docs/M4/docs/M4-S1工作计划.md。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [string[]]$AncestryPaths,
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [string[]]$AllPaths,
        [Parameter(Mandatory = $true)]
        [System.Collections.Generic.HashSet[string]]$AllowedExactSet
    )

    $ancSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
    foreach ($p in $AncestryPaths) {
        if ($null -ne $p -and $p.Trim() -ne '') { $null = $ancSet.Add($p.Trim()) }
    }
    $allSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
    foreach ($p in $AllPaths) {
        if ($null -ne $p -and $p.Trim() -ne '') { $null = $allSet.Add($p.Trim()) }
    }

    $violations = @($ancSet | Where-Object { -not (Test-P1D6AllowedPath -Path $_ -AllowedExactSet $AllowedExactSet) })
    if ($violations.Count -gt 0) {
        $violations
        throw "违规：--ancestry-path 存在白名单外路径（共 $($violations.Count) 条）"
    }

    if (-not $ancSet.IsSubsetOf($allSet)) {
        throw '违规：--ancestry-path 路径集合不是双点全历史路径集合的子集'
    }

    $extraSet = New-Object 'System.Collections.Generic.HashSet[string]' ($allSet, [System.StringComparer]::Ordinal)
    $extraSet.ExceptWith($ancSet)
    if ($extraSet.Count -ne 1 -or -not $extraSet.Contains('docs/M4/docs/M4-S1工作计划.md')) {
        @($extraSet)
        throw "违规：双点全历史相对 --ancestry-path 的额外路径集合不严格等于 {docs/M4/docs/M4-S1工作计划.md}（实测 $($extraSet.Count) 条）"
    }
}

function Assert-S2SixFileHistory {
    <#
    .SYNOPSIS
    断言 beee221..da30e4e 窗口内 S2 六文件非合并历史命令成功且结果为空。
    #>
    [CmdletBinding()]
    param(
        [AllowEmptyCollection()]
        [string[]]$HistoryLines,
        [Parameter(Mandatory = $true)]
        [int]$ExitCode
    )

    if ($ExitCode -ne 0) {
        throw 'beee221..da30e4e 六文件非合并历史审计失败'
    }
    $nonEmpty = @($HistoryLines | Where-Object { $null -ne $_ -and $_.Trim() -ne '' })
    if ($nonEmpty.Count -gt 0) {
        $nonEmpty
        throw '违规：beee221..da30e4e 六文件存在非合并修改提交'
    }
}

function Invoke-S4BGitAudit {
    <#
    .SYNOPSIS
    执行 S4-B 全周期白名单、封版零侵入、S2 再冻结、CR-03、合并拓扑与 A/P 自锁审计。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet(
            'E0-A', 'E0-B-Pre', 'E0-B-Post', 'E1-Pre', 'E1-Post', 'E2',
            'E3-A-Pre', 'E3-A-Post', 'E3-B-Pre', 'E3-B-Post',
            'V1-Pre', 'V1-Post', 'Z1-Pre', 'Z1-Post'
        )]
        [string]$Phase,
        [hashtable]$StepAnchors = @{},
        [string]$LedgerContent = $null
    )

    # 先捕获调用方作用域中的非空同名残留变量（防止静默覆盖或遮蔽）
    $callerAnchors = @{}
    foreach ($aName in @('s4bStart', 'e0v12', 'e0Reg', 's4bCand', 's4bCandReg')) {
        $v = Get-Variable -Name $aName -ErrorAction SilentlyContinue
        if ($null -ne $v -and $null -ne $v.Value -and ([string]$v.Value).Trim() -ne '') {
            $callerAnchors[$aName] = [string]$v.Value
        }
    }

    $pushed = $false
    if (Test-Path -LiteralPath 'Civ5AgentBridge\.git') {
        Push-Location -LiteralPath 'Civ5AgentBridge'
        $pushed = $true
    } elseif (-not (Test-Path -LiteralPath '.git')) {
        throw '请在工作区根目录或 Civ5AgentBridge 仓库根目录执行本审计脚本'
    }

    try {
        # 固定历史锚点（与 M4-Pkg1-S4B验收要求.md §二一致）
        $planBase  = '8ec5f084fc40b884898d559258fe5d430f49cb41'
        $e0        = 'beee221774cdb4ee64fe922a2c7eb39eca65ab66'
        $s2v1      = 'da30e4e7ba0defa2b3b6ac2d376a94c8331e35c6'
        $cr02      = '2d1c52d501553c88e63ba504456da89c1c953eea'
        $cr03      = 'eb0386f51931fc4d962b3fa69c21c41da82c8fe3'
        $s4aCand   = 'fe8d791651514ad649ff053ffb525a371a3206e1'
        $s4aDone   = 'f2dd481c0a9f0da3e55151ecdee0a1adb4e9a785'
        $topoBase  = 'a6fc638dea39ee75b1f7fa46f9ef6af641e1f574'
        $topoMerge = '19b9f90d7fec1157269003036d9f0f372ed912fe'

        # 从专项台账 T 状态总览 B 区解析动态锚点（唯一事实源，冲突即阻断）
        $tPath = 'docs/M4/game_adapter/M4-Pkg1-S4B任务进度.md'
        $effectiveLedger = if ($null -ne $LedgerContent) { $LedgerContent } else { Get-Content -LiteralPath $tPath -Raw -Encoding UTF8 }
        $anchors = Resolve-S4BAnchors -Phase $Phase -StepAnchors $StepAnchors -LedgerContent $effectiveLedger -CallerAnchors $callerAnchors

        # G-01：校验固定锚点与已产生动态锚点之间的祖先拓扑序
        $chain = New-Object 'System.Collections.Generic.List[string]'
        foreach ($fixedSha in @($planBase, $e0, $s2v1, $cr02, $cr03, $s4aCand, $s4aDone)) {
            $chain.Add($fixedSha)
        }
        foreach ($dynName in @('s4bStart', 'e0v12', 'e0Reg', 's4bCand', 's4bCandReg')) {
            if ($null -ne $anchors[$dynName]) { $chain.Add($anchors[$dynName]) }
        }
        $chain.Add('HEAD')
        for ($i = 0; $i -lt ($chain.Count - 1); $i++) {
            git -c core.quotepath=false merge-base --is-ancestor $chain[$i] $chain[$i + 1]
            if ($LASTEXITCODE -ne 0) {
                throw "违规（G-01）：$($chain[$i]) 不是 $($chain[$i + 1]) 的祖先"
            }
        }

        # 3.1 AC-12.1 全周期必查输出留存（逐提交历史、净差异统计、工作区状态）
        git -c core.quotepath=false log --name-status --format="=== %h %s ===" "$planBase..HEAD"
        if ($LASTEXITCODE -ne 0) { throw 'AC-12.1 全周期提交历史输出命令失败' }
        git -c core.quotepath=false diff --stat $planBase
        if ($LASTEXITCODE -ne 0) { throw 'AC-12.1 全周期 diff --stat 命令失败' }
        git -c core.quotepath=false status --short --ignored=matching
        if ($LASTEXITCODE -ne 0) { throw 'AC-12.1 工作区状态核查命令失败' }

        # 3.2 封版路径双精确排除（仅 schemas/orchestrator.py 与 _mock_v2_diplo.py）零净差异且无非合并历史（G-07）
        $sealedArgs = @(
            'mod/',
            'src/civ5_agent_console/mcp_server/',
            'src/civ5_agent_console/llm_gateway/',
            'src/civ5_agent_console/orchestrator/foundation/',
            'src/civ5_agent_console/schemas/',
            'src/civ5_agent_console/orchestrator/__init__.py',
            'src/civ5_agent_console/orchestrator/ports.py',
            'pyproject.toml',
            ':(exclude)src/civ5_agent_console/schemas/orchestrator.py',
            ':(exclude)src/civ5_agent_console/mcp_server/_mock_v2_diplo.py'
        )
        git -c core.quotepath=false diff --exit-code $planBase HEAD -- @sealedArgs
        if ($LASTEXITCODE -ne 0) { throw '违规：相对 8ec5f08 的封版路径存在净差异或审计命令失败' }
        $sealedHistory = @(git -c core.quotepath=false log --full-history --no-merges --format=%H "$planBase..HEAD" -- @sealedArgs)
        if ($LASTEXITCODE -ne 0) { throw '封版路径非合并提交历史审计命令失败' }
        if (@($sealedHistory | Where-Object { $_.Trim() -ne '' }).Count -gt 0) { $sealedHistory; throw '违规：封版路径存在后续非合并提交历史' }

        # 3.3 S2 再冻结体系：五文件严格再冻结（含模块4设计进度.md）+ 8ec5f08..$e0 契约核验 + $e0..$s2v1 六文件窗口双零（G-08）
        $null = git -c core.quotepath=false rev-parse --verify "${e0}^{commit}"
        if ($LASTEXITCODE -ne 0) { throw '无效的 S2-E0 再冻结提交 SHA' }
        $orchLog = @(git -c core.quotepath=false log --full-history --no-merges --format=%H "$planBase..$e0" -- 'src/civ5_agent_console/schemas/orchestrator.py')
        if ($LASTEXITCODE -ne 0) { throw 'S2-E0 schemas/orchestrator.py 提交历史审计失败' }
        $orchCommits = @($orchLog | Where-Object { $_.Trim() -ne '' })
        if ($orchCommits.Count -ne 1 -or $orchCommits[0].Trim() -cne $e0) { $orchCommits; throw '违规：8ec5f08..$e0 对 schemas/orchestrator.py 的非合并提交集合不等于 {$e0}' }
        # 必须人工/评审逐块确认差异仅限 ShortCodeEntryDTO.entity_id 契约、对应校验与中文注释
        git -c core.quotepath=false diff --unified=0 "$planBase" "$e0" -- 'src/civ5_agent_console/schemas/orchestrator.py'
        if ($LASTEXITCODE -ne 0) { throw 'S2-E0 唯一获批契约差异审计命令失败' }

        $e0PermanentRefreeze = @(
            'src/civ5_agent_console/schemas/orchestrator.py',
            'tests/m4/test_m4c0_orchestrator_schemas.py',
            'tests/m4/foundation/test_media_asset_store.py',
            'docs/M4/docs/模块4内部接口说明.md'
        )
        $e0S4BStrictRefreeze = @($e0PermanentRefreeze) + @('docs/M4/docs/模块4设计进度.md')
        git -c core.quotepath=false diff --exit-code $e0 HEAD -- @e0S4BStrictRefreeze
        if ($LASTEXITCODE -ne 0) { throw '违规：S4-B 严格再冻结 5 文件相对 S2-E0 存在净差异或审计命令失败' }
        $e0AfterHistory = @(git -c core.quotepath=false log --full-history --no-merges --format=%H "$e0..HEAD" -- @e0S4BStrictRefreeze)
        if ($LASTEXITCODE -ne 0) { throw 'S4-B 严格再冻结 5 文件后续提交历史审计命令失败' }
        if (@($e0AfterHistory | Where-Object { $_.Trim() -ne '' }).Count -gt 0) { $e0AfterHistory; throw '违规：S4-B 严格再冻结 5 文件在 S2-E0 后存在非合并提交历史' }
        $e0S2SixFiles = @($e0S4BStrictRefreeze) + @('docs/M4/game_adapter/M4-Pkg1验收要求.md')
        git -c core.quotepath=false diff --exit-code $e0 $s2v1 -- @e0S2SixFiles
        if ($LASTEXITCODE -ne 0) { throw '违规：beee221..da30e4e 窗口内 S2 六文件存在净差异' }
        $sixHistory = @(git -c core.quotepath=false log --full-history --no-merges --format=%H "$e0..$s2v1" -- @e0S2SixFiles)
        Assert-S2SixFileHistory -HistoryLines $sixHistory -ExitCode $LASTEXITCODE

        # 3.4 P1-CR-03 两单文件唯一提交 {$cr03} 与前后零差异审计（G-09）
        $cr03Files = @(
            'src/civ5_agent_console/mcp_server/_mock_v2_diplo.py',
            'tests/m2/test_m2v2_wpd_diplomacy.py'
        )
        $cr03Log = @(git -c core.quotepath=false log --full-history --no-merges --format=%H "$planBase..HEAD" -- @cr03Files)
        if ($LASTEXITCODE -ne 0) { throw 'P1-CR-03 两单文件提交历史审计命令失败' }
        $cr03Commits = @($cr03Log | Where-Object { $_.Trim() -ne '' })
        if ($cr03Commits.Count -ne 1 -or $cr03Commits[0].Trim() -cne $cr03) { $cr03Commits; throw '违规：P1-CR-03 两单文件非合并提交集合不严格等于 {$cr03}' }
        git -c core.quotepath=false diff --exit-code "$planBase" "${cr03}^" -- @cr03Files
        if ($LASTEXITCODE -ne 0) { throw '违规：8ec5f08..eb0386f^ 对 P1-CR-03 两文件存在净差异' }
        git -c core.quotepath=false diff --exit-code "$cr03" HEAD -- @cr03Files
        if ($LASTEXITCODE -ne 0) { throw '违规：eb0386f..HEAD 对 P1-CR-03 两文件存在净差异' }
        # 人工/评审确认 eb0386f 对两文件修改仅限 MOCK 询价零副作用（applied=False）修复与对应回归断言
        git -c core.quotepath=false diff --unified=0 "${cr03}^" "$cr03" -- @cr03Files
        if ($LASTEXITCODE -ne 0) { throw 'P1-CR-03 差异展示命令失败' }

        # 3.5 合并拓扑（19b9f90^1 == a6fc638，M4-S1工作计划.md 三零约束）与 --ancestry-path 白名单自动断言（G-10）
        $p1 = (git -c core.quotepath=false rev-parse "${topoMerge}^1").Trim()
        if ($LASTEXITCODE -ne 0 -or $p1 -cne $topoBase) { throw "违规：合并拓扑第一父不等于 $topoBase（实测 $p1）" }
        git -c core.quotepath=false merge-base --is-ancestor $planBase "${topoMerge}^2"
        if ($LASTEXITCODE -ne 0) { throw '违规：8ec5f08 不是 19b9f90^2 的祖先' }
        $topoDoc = 'docs/M4/docs/M4-S1工作计划.md'
        git -c core.quotepath=false diff --exit-code $topoBase HEAD -- $topoDoc
        if ($LASTEXITCODE -ne 0) { throw '违规：M4-S1工作计划.md 相对 a6fc638 存在净差异' }
        $topoNoMerge = @(git -c core.quotepath=false log --no-merges --format=%H "$topoBase..HEAD" -- $topoDoc)
        if ($LASTEXITCODE -ne 0) { throw 'M4-S1工作计划.md --no-merges 审计失败' }
        if (@($topoNoMerge | Where-Object { $_.Trim() -ne '' }).Count -gt 0) { $topoNoMerge; throw '违规：M4-S1工作计划.md 存在非合并修改提交' }
        $topoComb = @(git -c core.quotepath=false log --diff-merges=combined --no-renames --format="" --name-only "$topoBase..HEAD" -- $topoDoc)
        if ($LASTEXITCODE -ne 0) { throw 'M4-S1工作计划.md --diff-merges=combined 审计失败' }
        if (@($topoComb | Where-Object { $_.Trim() -ne '' }).Count -gt 0) { $topoComb; throw '违规：M4-S1工作计划.md 存在组合差异路径' }

        $ancRaw = @(git -c core.quotepath=false log --diff-merges=combined --no-renames --format="" --name-only --ancestry-path "$planBase..HEAD")
        if ($LASTEXITCODE -ne 0) { throw '--ancestry-path 路径审计命令失败' }
        $allRaw = @(git -c core.quotepath=false log --diff-merges=combined --no-renames --format="" --name-only "$planBase..HEAD")
        if ($LASTEXITCODE -ne 0) { throw '8ec5f08..HEAD 双点全历史路径审计命令失败' }
        $allowedExactSet = Get-S4BAllowedExactPaths -LedgerContent $effectiveLedger
        Assert-S4BPathAudit -AncestryPaths $ancRaw -AllPaths $allRaw -AllowedExactSet $allowedExactSet

        # 3.6 包内代码/测试/运行器/说明书相对 S4-A 候选 fe8d791 零漂移（G-06）
        $pkgPaths = @(
            'src/civ5_agent_console/orchestrator/game_adapter/',
            'tests/m4/game_adapter/',
            'tests/run_m4pkg1_tests.py',
            'docs/M4/game_adapter/M4-Pkg1功能与调用接口说明书.md'
        )
        git -c core.quotepath=false diff --exit-code $s4aCand HEAD -- @pkgPaths
        if ($LASTEXITCODE -ne 0) { throw '违规：包内代码/测试/运行器/说明书相对 fe8d791 存在净差异' }
        $pkgLog = @(git -c core.quotepath=false log --full-history --no-merges --format=%H "$s4aCand..HEAD" -- @pkgPaths)
        if ($LASTEXITCODE -ne 0) { throw '包内路径非合并历史审计命令失败' }
        if (@($pkgLog | Where-Object { $_.Trim() -ne '' }).Count -gt 0) { $pkgLog; throw '违规：包内代码/测试/运行器/说明书相对 fe8d791 存在非合并修改提交' }

        # 3.7 本文档 A（及已登记 $e0Reg 后的 P）v1.2 自锁三规则检查（G-11 / G-12 / G-14）
        $docA = 'docs/M4/game_adapter/M4-Pkg1验收要求.md'
        $docP = 'docs/M4/game_adapter/M4-Pkg1任务进度.md'
        $startSha = $anchors['s4bStart']
        $v12Sha   = $anchors['e0v12']
        $regSha   = $anchors['e0Reg']

        git -c core.quotepath=false diff --unified=0 $e0 $startSha -- $docA
        if ($LASTEXITCODE -ne 0) { throw 'beee221..$s4bStart 区间 A 差异审计命令失败' }
        git -c core.quotepath=false diff --unified=0 $startSha $v12Sha -- $docA
        if ($LASTEXITCODE -ne 0) { throw '$s4bStart..$e0v12 区间 A 差异审计命令失败' }

        if ($Phase -ceq 'Z1-Post') {
            # Z1 终审与 S5 切换为 G-14 逐块核验模式（人工/复核确认 A 仅改 §四三行第 4～6 列、P 仅改四处获准区）
            git -c core.quotepath=false diff --unified=0 $v12Sha HEAD -- $docA
            if ($LASTEXITCODE -ne 0) { throw 'G-14：$e0v12..HEAD 区间 A 差异展示命令失败' }
            git -c core.quotepath=false diff --unified=0 $regSha HEAD -- $docP
            if ($LASTEXITCODE -ne 0) { throw 'G-14：$e0Reg..HEAD 区间 P 差异展示命令失败' }
        } else {
            # Z1 回写前（含 Z1-Pre）：A 相对 $e0v12 严格零净差异且无非合并提交历史
            git -c core.quotepath=false diff --exit-code $v12Sha HEAD -- $docA
            if ($LASTEXITCODE -ne 0) { throw '违规：$e0v12..HEAD 对 A 存在净差异（Z1 回写前禁止）' }
            $aAfter = @(git -c core.quotepath=false log --full-history --no-merges --format=%H "$v12Sha..HEAD" -- $docA)
            if ($LASTEXITCODE -ne 0) { throw '$e0v12..HEAD 对 A 历史审计命令失败' }
            if (@($aAfter | Where-Object { $_.Trim() -ne '' }).Count -gt 0) { $aAfter; throw '违规：$e0v12..HEAD 对 A 存在非合并修改提交（Z1 回写前禁止）' }

            # 若 $e0Reg 已产生（E0-B-Post 及之后至 Z1-Pre），同步锁定 P 相对 $e0Reg 零净差异且无非合并提交历史
            if ($null -ne $regSha) {
                git -c core.quotepath=false diff --exit-code $regSha HEAD -- $docP
                if ($LASTEXITCODE -ne 0) { throw '违规：$e0Reg..HEAD 对 P 存在净差异（Z1 回写前禁止）' }
                $pAfter = @(git -c core.quotepath=false log --full-history --no-merges --format=%H "$regSha..HEAD" -- $docP)
                if ($LASTEXITCODE -ne 0) { throw '$e0Reg..HEAD 对 P 历史审计命令失败' }
                if (@($pAfter | Where-Object { $_.Trim() -ne '' }).Count -gt 0) { $pAfter; throw '违规：$e0Reg..HEAD 对 P 存在非合并修改提交（Z1 回写前禁止）' }
            }
        }
        # S5 继续沿用 $e0v12 为比较基线，并对 $e0PermanentRefreeze 保持零净差异、零非合并历史检查
    } finally {
        if ($pushed) { Pop-Location }
    }
}

# 调用示例（按当前阶段选择 -Phase，待登记窗口须通过 -StepAnchors 显式传入当步 40 位小写 SHA）：
# Invoke-S4BGitAudit -Phase 'E0-A' -StepAnchors @{ s4bStart = '<40位SHA>'; e0v12 = '<40位SHA>' }
# Invoke-S4BGitAudit -Phase 'E2'
# Invoke-S4BGitAudit -Phase 'V1-Post'
# Invoke-S4BGitAudit -Phase 'Z1-Post'
```

---

## 四、 分会话验收证据签收表（`S4` / `S5` 阶段填写）

> 开发阶段（`S1` ~ `S3`）保持本表为 `⏳ 待验收`；进入 `S4-A` / `S4-B` / `S5` 后逐条实测填写，所有 12 项均达到 `✅ 通过` 方可宣告 `M4-Pkg1` 正式结项。

| 验收编号 | 验收条款概要 | 所属验收批次 | 验收状态 | 实测命令与证据摘要 | 签收会话 / 日期 |
| :---: | :--- | :---: | :---: | :--- | :---: |
| **`AC-01`** | 静态 AST 红线、层间单向垂直栈依赖、零 `fakes/` 与零急切加载 | `S4-A` / `S4-B` | `🔶 S4-A 分项通过（待 S4-B）` | — | — |
| **`AC-02`** | 三大对外端口逐符号签名对齐、通道 A 快照扩展与非法配置校验 | `S4-A` | `✅ 通过` | — | — |
| **`AC-03`** | Layer 0：MCP 双传输单协程独占会话、并发串行化与零孤儿回收 | `S4-A` | `✅ 通过` | — | — |
| **`AC-04`** | Layer 0：M2 响应强类型解包、业务态/自愈/故障分层与凭证脱敏 | `S4-A` | `✅ 通过` | — | — |
| **`AC-05`** | Layer 1：同局永久粘性短码双向解析、类型过滤与迷雾合规 | `S4-A` | `✅ 通过` | — | — |
| **`AC-06`** | Layer 1：分页拉图、纯内存六边形渲染、零 HUD、迷雾遮罩与资产落盘 | `S4-A` | `✅ 通过` | — | — |
| **`AC-07`** | Layer 2 通道 A：态势同步、战术候选、清障、跨回合/外交四态与快照扩展 | `S4-A` | `✅ 通过` | — | — |
| **`AC-08`** | Layer 2 通道 A：`execute_command` 零授权、`confirm_token` 自动核销与三态二分 | `S4-A` | `✅ 通过` | — | — |
| **`AC-09`** | Layer 2 通道 B：共享白名单、100% 零写隔离（`--read-only`）、`evaluate_only=True` 与自愈 | `S4-A` | `✅ 通过` | — | — |
| **`AC-10`** | 代码可读性、100% 中文 docstring 覆盖率与各层详细设计/跨模型评审闭环 | `S4-A` | `✅ 通过` | — | — |
| **`AC-11`** | 独立一键验收脚本（全运行模式）与全仓 6 套上游回归 + 根 `pytest` 全绿 | `S4-A` / `S4-B` | `🔶 S4-A 分项通过（待 S4-B）` | — | — |
| **`AC-12`** | 基线 `8ec5f08` 目录白名单/封版零侵入审计与 `S5` 说明书/上位台账结项 | `S4-B` / `S5` | `⏳ 待验收` | — | — |

---

## 五、 受控修订审批记录表（仅经用户书面批准后留痕）

| 修订版本 | 批准日期 | 关联变更申请编号 | 修订摘要 | 审批依据 |
| :---: | :---: | :---: | :--- | :--- |
| `v0.9` | 2026-12-12 | 初始草案 | `Plan` 阶段初始编制，经 Codex `gpt-6.2-sol`（`medium`）R1（2×P1/1×P2 全修）→ R2 全量复审 `VERDICT: PASS` | `Session 0` `/grill-me` 锁定 `P1-D1`~`P1-D6` |
| `v1.0` | 2026-12-12 | 正式冻结 | 经用户确认无异议，正式冻结锁定 `AC-01` ~ `AC-12` 为 `M4-Pkg1` 开发与验收刚性基线 | 用户书面确认冻结（基线 `8ec5f08`） |
| `v1.1` | 2026-12-13 | `P1-CR-01` / `M4-SYNC-04` | `S2-E0` 一次性同步 `ShortCodeEntryDTO.entity_id: str` 语义契约、兼容解析与旧资产拒绝规则，明确六文件再冻结及全周期分层锁定审计，其余条款与 §四签收表不变，完工立即再冻结 | 用户书面批准 `P1-CR-01` / `M4-SYNC-04`（2026-12-13，`S2-E0` 受控修订授权） |
| `v1.2` | 2026-12-25 | `P1-CR-03` / 拓扑口径澄清 | `2026-12-26` 于 `S4-B E0` 落地：精确豁免 `P1-CR-03` 两单文件（唯一提交 `eb0386f`）、落盘 `19b9f90`/`a6fc638`（`M4-S1工作计划.md`）合并拓扑历史事实审计口径澄清（非业务豁免）、确立 `v1.2` 自锁三规则（`$e0v12` 供 `S4-B`/`S5` 共用，锚点登记于 `T` 状态总览 B 区）并升级 §三 `S4-B` 审计脚本（仅改五处获批区域，未触碰 §四）；消除 `v1.1` 封版口径与 `eb0386f`/`19b9f90` 历史事实的审计冲突，同时完整保留 `v1.1` 全部冻结与零回归义务 | 用户书面裁定（2026-12-25，`S4-B E0` `2026-12-26` 落地）与 `M4-Pkg1-S4B` 冻结规划（`T` / `F v1.0`，`$s4bStart=5509244`） |

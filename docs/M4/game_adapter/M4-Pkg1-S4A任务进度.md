# M4-Pkg1-S4A（阶段 ④ 上篇：专项全量验收与契约对账）多会话任务进度、阶段分解指导与交接台账

> [!IMPORTANT]
> 本文档用于跨会话统筹与追踪 **`M4-Pkg1-S4A`**（模块 4 游戏适配器子包 `src/civ5_agent_console/orchestrator/game_adapter/` 阶段 ④ 上篇：专项全量验收与契约对账）的**锁定决策、阶段分解与主责映射、候选版冻结规则、受控返工边界、逐项签收台账、证据索引与会话交接窗口**。
>
> **新会话接力必读规程**：
> 1. 启动新会话时，先核对本文档开头**状态总览卡**、**§一（锁定决策）**、**§二（阶段追踪表）**及**§七（最新交接窗口）**，明确本会话认领阶段与硬前置；
> 2. 同步只读对照整文件冻结的专项验收基准 [`M4-Pkg1-S4A验收要求.md`](M4-Pkg1-S4A验收要求.md) 与上位包级冻结基准 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)（`v1.1`）；**严禁在任何执行或验收阶段私自改动冻结验收要求正文，亦严禁将实测证据或签收状态写入 `M4-Pkg1-S4A验收要求.md`**；
> 3. **本文档写权限边界**：`E2` ~ `Z1` 仅允许更新本文档获准记录区域（§二阶段状态、§四签收表、§五台账、§六证据索引、§七交接日志与回写状态），**开头状态总览卡中的「冻结锚点记录段」与 §一/§三已锁定规则严禁擅自改动**（`$s4aCand` 仅在 `E1` 首次冻结或受控返工重建候选版时登记，专项验收文档冻结哈希仅在 `Plan` 正式冻结或获批受控升版时登记）；
> 4. **禁止静默压缩上下文**：上下文紧张须提前停在自然检查点、完整写入交接窗口并向主调报告；严禁越权改动白名单外文件或提前承接 `S4-B` / `S5` 工作。

---

## 状态总览卡（含冻结锚点记录段）

> [!CAUTION]
> **冻结锚点记录段保护声明**：下表标注为 `【冻结锚点】` 的历史基线提交、历史特批锚点、历史基线计数与已冻结文档哈希在 `E2` ~ `Z1` 期间保持零改动；`V1` 与 `H1Z` 必须逐项核对，任何未经书面审批的漂移即判守卫不通过。

| 项目 | 当前值 / 状态 |
| :--- | :--- |
| **工作单元** | `M4-Pkg1-S4A`（阶段 ④ 上篇：`M4-Pkg1` 专项全量验收与契约对账） |
| **工作区根目录** | `C:\Users\Chen\Documents\My Games\Sid Meier's Civilization 5` |
| **仓库子目录** | `Civ5AgentBridge` |
| **`$s4aBase`（S3 结项基线）`【冻结锚点】`** | `41a54bf49e13302acb56f773f04b319aae61d7af`（`41a54bf`） |
| **`$e0`（S2-E0 再冻结基线）`【冻结锚点】`** | `beee221774cdb4ee64fe922a2c7eb39eca65ab66`（`beee221`） |
| **`$planBase`（Plan 历史起始基线）`【冻结锚点】`** | `8ec5f084fc40b884898d559258fe5d430f49cb41`（`8ec5f08`） |
| **历史特批 `P1-CR-02` `【冻结锚点】`** | `2d1c52d501553c88e63ba504456da89c1c953eea`（`2d1c52d`）——白名单内特批，改 `src/civ5_agent_console/orchestrator/game_adapter/protocol.py`，不冲突 |
| **历史特批 `P1-CR-03` `【冻结锚点】`** | `eb0386f51931fc4d962b3fa69c21c41da82c8fe3`（`eb0386f`）——双重冲突特批，改封版 `src/civ5_agent_console/mcp_server/_mock_v2_diplo.py` 与白名单外 `tests/m2/test_m2v2_wpd_diplomacy.py`（`S4-A` 不得判定已解决，须作为 `S4-B` 启动前用户书面裁定硬前置） |
| **历史基线测试计数 `【冻结锚点】`** | `3745` 项测试、`51` 个测试文件（位于 `Civ5AgentBridge/tests/m4/game_adapter/` 下） |
| **`$s4aCand`（S4-A 候选版提交 SHA）** | `fe8d791651514ad649ff053ffb525a371a3206e1`（`fe8d791`，由 `7eda3dc51394eb7ed6a832b946a7b2787e4417f2` 经 2026-12-23 用户书面特批 `V1-R1` 受控返工重冻，详见 §五 表 5.2/5.3） |
| **专项验收文档冻结锚点（`M4-Pkg1-S4A验收要求.md`）** | `v1.0`（正式冻结，冻结提交 `9c1b020a2bc7d6e0058a69ef81453832584dd15d` / `9c1b020`，内容基准 `de9134b`，整文件 `SHA-256` = `4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`） |
| **总体进度** | `Plan` 已复审通过并书面冻结；`E1` 已完成，`E2` 待启动，`E3` ~ `E7`、`V1`、`Z1` 待启动 |
| **当前阶段** | `E2`（Layer 0 协议与生命周期专项核验） |
| **明确排除范围** | 1. **`S4-B` 全部工作**：上游 6 套历史回归脚本实跑、`run_m4pkg1_tests.py --with-regression` 真子进程联跑、仓库根目录默认 `pytest` 全仓实跑、基于 `8ec5f08` 的全周期封版/白名单最终裁定与 `P1-CR-03` 双重冲突最终裁决；<br>2. **`S5` 全部工作**：《`M4-Pkg1功能与调用接口说明书`》终版定稿与跨模型复审、上位 [`模块4设计进度.md`](../docs/模块4设计进度.md) 回写 `M4-Pkg1 ✅` 与结项会话日志、包级 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) 最终结项签收及 `AC-12` 签结。 |

---

## 一、 审批边界、基线保护与 5 项锁定决策（`S4A-D1` ~ `S4A-D5`）

### 1.1 审批边界与基线保护原则
* **上位依据**：严格承接包级冻结版 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)（`v1.1`，锚点 `beee221`）、包级 [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md)（§二 `P1-D1`~`P1-D6`、§四 4.4、§六历史变更台账、§七 S3 交接记录）与 S1/S2/S3 既有专项验收及交接记录。
* **核心术语统一口径**：两份 S4-A 文档及全部证据记录对通道 A 写指令规模统一表述为 **“13 类 `AtomicCommandCategoryEnum` 原子写指令 / 26 个动作路由入口 / 8 类 M2 高危域写确认”**（26 个入口代码出处：`layer2_write_params_core.py` `CORE_WRITE_ROUTES` 12 路 + `layer2_write_params_domains.py` `DOMAIN_WRITE_ROUTES` 14 路 = `WRITE_COMMAND_ROUTES` 26 路，`layer2_write_exec.py` 校验 `_CONTRACTS.keys() == WRITE_COMMAND_ROUTES.keys()`）。
* **`$e0` 再冻结保护边界**：`E1` ~ `Z1` 全程确保 `$e0StrictRefreeze` 5 份文件（`src/civ5_agent_console/schemas/orchestrator.py`、`tests/m4/test_m4c0_orchestrator_schemas.py`、`tests/m4/foundation/test_media_asset_store.py`、`docs/M4/docs/模块4内部接口说明.md`、`docs/M4/docs/模块4设计进度.md`）相对 `$e0`（`beee221774cdb4ee64fe922a2c7eb39eca65ab66`）保持零净差异且无后续提交历史；包级 `M4-Pkg1验收要求.md` 在 `E1` ~ `V1` 相对 `$e0` 整文件零改动，仅在 `Z1` 获准回写 §四 授权单元格。
* **固定状态字样规范**：全文与签收/回写统一仅使用以下固定字样——`✅ 通过`、`🔶 S4-A 分项通过（待 S4-B）`、`⏳ 待验收`、`PASS`、`REJECT`。

### 1.2 已用户拍板锁定的 5 项专项决策（`S4A-D1` ~ `S4A-D5`）

| 决策编号 | 决策主题 | 已锁定方案（所有 S4-A 会话必须 100% 遵守） | 关联条款 / 阶段 |
| :---: | :--- | :--- | :---: |
| **`S4A-D1`** | C3+ `-k "ShortCode"` 零命中处置 | 当前基线 `3745` 项测试对 `-k "ShortCode"` 零命中。授权 `E1` 在既有测试文件内新增一组具备实际增量覆盖的 `ShortCode` 契约测试（保持原 `3745` 项测试零变更、不改测试文件名、如实登记新增测试节点与总数增量 `3745 + N`，且 `N > 0`），由 `S4A-AC-05`（短码契约覆盖归属）与 `S4A-AC-11`（C3+ 实质命中与总数对账）共同承载。 | `S4A-AC-05`、`S4A-AC-11` / `E1`、`E3`、`E7`、`V1` |
| **`S4A-D2`** | `AC-04` 真实 DTO 映射与跨层分流 | 包级原文提及的 `NextTurnSyncResultDTO(timed_out=True)` 因真实 `schemas/bridge.py` 中 `NextTurnSyncResultDTO` 无 `timed_out` 字段，书面确认沿用 `S1-CLARIFY-01` 等价口径，包级正文保持冻结不动。<br>1. **`S4A-AC-04`（Layer 0）**：覆盖正常 DTO + 全部四类受控业务门控态，其中第四类由 3 项真实合法样本联合等价覆盖、缺一不可（① `NextTurnSyncResultDTO(synced=False, interrupted_by_diplo_prompt=False, runtime_mode='MOCK')` 无外交中断合法未推进样本；② `NextTurnSyncResultDTO(synced=False, interrupted_by_diplo_prompt=True, pending_diplo_prompt=...)` 外交弹窗中断唤醒样本；③ `ActionExecutionResultDTO(executed=False, timed_out=True)` 在 Layer 0 按 `McpOutcomeKind.OK` 无损解包透传）；<br>2. **`S4A-AC-08`（Layer 2 写确认）**：`execute_command` 二次确认后出现 `ActionExecutionResultDTO(executed=True, timed_out=True)` 判结算不明故障（`GameAdapterFaultError`，强制 `confirmation_sent=True`）迁入 `S4A-AC-08`；<br>3. **`S4A-AC-07`（Layer 2 跨回合收尾）**：`end_turn_and_wait_sync` 等待心跳超时收敛为 `WAIT_HEARTBEAT_TIMEOUT` 归 `S4A-AC-07`。 | `S4A-AC-04`、`S4A-AC-07`、`S4A-AC-08` / `E1`、`E2`、`E4`、`V1` |
| **`S4A-D3`** | 受控返工与预授权硬红线 | 计划冻结时仅预授权 **3 项最小测试/运行器补证修补**：① `S4A-D1` 新增 `ShortCode` 契约测试；② `AC-04` 无外交中断合法未推进样本补证；③ `AC-11` 模拟六子进程回归汇总补证。<br>明确定义**“收集集合”**专指 `tests/m4/game_adapter/` 下 `51` 个测试文件的发现集合、路径与发现规则不变——在既有文件内按 `S4A-D1` / `S4A-D3` 新增测试条目使总数为 `3745 + N` 不算篡改收集集合。<br>**6 项绝对禁止**：① 改变退出码语义；② 改变测试收集集合或发现规则；③ 改变 `-W error`；④ 改变严格模式；⑤ 改变或删除既有断言；⑥ 修改既有测试文件名。<br>每处授权差异须经 `V1` 逐段核查；业务源码与封版契约任何改动仍须逐项书面报批。 | 全条款 / `E1` ~ `V1` |
| **`S4A-D4`** | `V1` 独立验收与各子会话自主组织原则 | 计划阶段仅明确各阶段的职责范围、必跑命令、核验深度与签结门禁（`V1` 须在同一 `$s4aCand` SHA 上独立只读完整重验 `C0` ~ `H1`，逐项判定 `S4A-AC-01` ~ `S4A-AC-12` 及 `S4A-AC-13` 前置条件与全部授权差异），**绝不强制约束各子会话内部采用单路/双路形式、具体执行器或模型组合**，由各会话自主组织调度。§二阶段追踪表中的「预估工作量」和「可选升级提示」均明标为**非约束性参考**。 | `S4A-AC-12` / `E1` ~ `Z1` |
| **`S4A-D5`** | 历史特批双重冲突说明、`S4-B` 衔接及包级 §四 回写目标 | `S4-A` 仅在 `Z1` 交付双重冲突说明：`P1-CR-02`（`2d1c52d`）改 `protocol.py` 在白名单内不冲突；`P1-CR-03`（`eb0386f`）涉及封版 `mcp_server/_mock_v2_diplo.py` 与白名单外 `tests/m2/test_m2v2_wpd_diplomacy.py`，`S4-A` 不得判定已解决，须在 `S4-B` 启动前取得用户书面裁定，作为 `S4-B` 硬前置。<br>包级 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) §四 固定回写目标：`AC-01` 与 `AC-11` 填 `🔶 S4-A 分项通过（待 S4-B）`（阶段过渡状态，不改变包级 L277 全部 12 项均 `✅ 通过` 方可结项的最终判据，由 `S4-B` 翻转）；`AC-02` ~ `AC-10` 填 `✅ 通过`；`AC-12` 保持 `⏳ 待验收`（专项 `S4A-AC-12` 仅核验 S4-A 局部保护与审计准备，不代签包级 `AC-12`）。 | `S4A-AC-12`、`S4A-AC-13` / `E1`、`V1`、`Z1` |

---

## 二、 S4-A 总体流程与阶段分解

### 2.1 阶段拓扑图（箭头与阶段追踪表硬前置 100% 一一对应）

```mermaid
flowchart LR
    Plan["Plan：指导文档编制与冻结"] --> E1["E1：基线/补证/AC-01~02/冻结$s4aCand"]
    E1 --> E2["E2：Layer 0 (AC-03~04)"]
    E2 --> E3["E3：Layer 1 (AC-05~06)"]
    E3 --> E4["E4：通道 A (AC-07~08)"]
    E4 --> E5["E5：通道 B (AC-09)"]
    E5 --> E6["E6：注释与评审追溯 (AC-10)"]
    E6 --> E7["E7：五命令汇总与候审包 (AC-11)"]
    E7 --> V1["V1：独立全量验收 (AC-12)"]
    V1 -.->|"返工"| E1
    V1 --> Z1["Z1：总结签收与交接 (AC-13)"]
    Z1 --> H1Z["H1Z：回写后终审守卫"]
```

### 2.2 10 阶段任务进度追踪表

> [!NOTE]
> **非约束性参考声明（遵循 `S4A-D4`）**：下表中的「预估工作量（非约束性参考）」与「可选升级提示（非约束性参考）」仅供调度排期参考，**不构成任何强制要求**；本计划绝不强制约束各子会话（含 `V1`）内部采用单路或双路形式、具体执行器或模型组合，各会话在满足硬前置、必跑命令、核验深度与签结门禁的前提下自主组织调度。

| 阶段 | 阶段名称 | 硬前置 | 唯一主责 AC | 核心职责、必核内容与退出门禁 | 预估工作量（非约束性参考） | 可选升级提示（非约束性参考） | 当前状态 |
| :---: | :--- | :---: | :---: | :--- | :---: | :--- | :---: |
| **`Plan`** | **指导文档编制与冻结** | `S3 ✅`（`$s4aBase = 41a54bf`） | 无（文档冻结前置） | 编制 `M4-Pkg1-S4A任务进度.md` 与 `M4-Pkg1-S4A验收要求.md`，锁定 `S4A-D1`~`S4A-D5` 与 12 条禁忌项；完成独立复审 `PASS` 与用户书面批准后登记冻结 SHA-256 并整文件冻结验收要求 | 轻量（1 轮编制+复审） | 跨条款一致性与命令守卫核查遇疑难时可自行升配复核 | `✅ 已完成冻结（9c1b020）` |
| **`E1`** | **基线取证、预授权补证、`AC-01~02` 与首次冻结 `$s4aCand`** | `Plan` 冻结 | **`S4A-AC-01`**<br>**`S4A-AC-02`** | 执行 `C0` 环境取证；核对 `51` 个测试文件登记清单；按 `S4A-D1`/`S4A-D3` 完成全部 3 项预授权补证（① 新增 `ShortCode` 契约测试、② `AC-04` 无外交中断样本、③ `AC-11` 模拟六子进程回归汇总）；核验 AST 红线、层间单向依赖、零急切加载与三端口 3 同步 + 7 异步 + 2 快照扩展 + 非法配置；整理 `P1-CR-02`/`P1-CR-03` 清单；登记 `$s4aCand = 44d0d63` 并通过 `H1` 守卫 | 中等（含 3 项补证与首次冻结） | 若补证触及复杂夹具或测试隔离边界，可自主增加代码审阅环节 | `✅ 通过` |
| **`E2`** | **Layer 0 协议与生命周期专项核验** | `E1` | **`S4A-AC-03`**<br>**`S4A-AC-04`** | 核验 Layer 0 双传输（`stdio` + `streamable-http`）单协程 Owner Task、并发串行化、跨 Task 幂等关闭、关闭后快速失败、零孤儿进程；核验正常 DTO + 全部四类受控业务门控态无损解包（含第四类 3 项真实合法样本）、业务自愈/基础设施故障分层与凭证脱敏 | 中等 | 若排查跨 Task CancelScope 或 Windows 子进程回收疑难，可自主加深复核 | `✅ 通过` |
| **`E3`** | **Layer 1 短码与视觉渲染专项核验** | `E2` | **`S4A-AC-05`**<br>**`S4A-AC-06`** | 核验五类短码、六种城邦前缀、升级箭头、未知人口 `(?)`、五类非法 `entity_id`、同局粘性不复用、跨 `game_id` 重置、迷雾与未遇文明保密、旧整数资产拒绝且原件不变、登记 `S4A-D1` 新增短码测试覆盖归属；核验分页 `<=400`、双视口 PNG、8 叠加层、3 边河流、零 HUD、迷雾遮罩、资产外置落盘与存活快照 | 中等 | 若像素遮罩或分页边界出现回归线索，可自主补充针对性证据对照 | `✅ 通过` |
| **`E4`** | **Layer 2 通道 A 全链路专项核验** | `E3` | **`S4A-AC-07`**<br>**`S4A-AC-08`** | 核验通道 A 真 MOCK 同步、战术候选与 0/1/16/17 路径边界、24 类阻塞与占领、`END_TURN` 两步确认与四态收敛（含 `WAIT_HEARTBEAT_TIMEOUT`）、临时快照零污染；核验 **13 类 `AtomicCommandCategoryEnum` 原子写指令 / 26 个动作路由入口 / 8 类 M2 高危域写确认**、零授权耦合、自动核销一次、前拒无副作用、首发故障 `confirmation_sent=False`、二发起任何故障 `confirmation_sent=True`（含由 `AC-04` 迁入的 `ActionExecutionResultDTO(executed=True, timed_out=True)` 结算不明故障）、零重放 | 偏重（26 路路由与两阶段故障矩阵） | 路由逐入口核对与两阶段故障注入证据繁密，可自主拆组核验 | `✅ 通过` |
| **`E5`** | **Layer 2 通道 B 只读隔离专项核验** | `E4` | **`S4A-AC-09`** | 核验双角色共享 27 项白名单、非法角色拦截、物理排除写工具 / 3 快照运维工具 / `submit_*` / `request_*` / `read_handoff_history`；核验 25 项原生查询与局部图底层查询在真实 `--read-only` 子进程下零拦截；核验可写 MOCK 下恶意 `ToolCallDTO` 实际下行抓包证实 `evaluate_only=True` 且剥离全部 `confirm_token` 且调用前后对局状态零变化；核验局部图、自愈与基础设施故障回执 | 中等 | 涉及 `--read-only` 与可写双真进程抓包，可自主加强载荷对比核查 | `✅ 通过` |
| **`E6`** | **中文注释规范与历史评审闭环审计** | `E5` | **`S4A-AC-10`** | 核验全部 `orchestrator/game_adapter/**/*.py` 源码与 `tests/run_m4pkg1_tests.py` 100% AST 中文 docstring 覆盖率 + 人工语义审阅（职责、原因、依赖红线，禁空壳注释）；核验 `Plan` / `S1` / `S2` / `S3` 审批与独立跨模型评审/整改 `PASS` 全链路可追溯证据 | 轻量~中等 | 语义抽检空壳注释时可自主扩样覆检 | `✅ 通过` |
| **`E7`** | **五命令同会话总跑与候审包锁定** | `E6` | **`S4A-AC-11`** | 在固定 `$s4aCand` 上同一 PowerShell 会话依次执行 `C0` → `C1`/`C2`/`C3+`/`C3-`/`C4` → `H1`；验证原样 `python` 自动切入 `.venv`、`C1`/`C2`/`C4` 节点零差集（总数 `3745 + N`）、`C3+` 实质命中并执行 `>= N > 0` 项、`C3-` 非零退出仅由 pytest 退出码 5 零匹配归一化、模拟六子进程回归汇总（顺序/参数/全成功/任一失败/缺脚本/主入口短路/退出码汇总）、零警告与零残留；汇总 §六 证据索引并锁定候审包交付 `V1` | 中等 | 全量证据交叉对账需零误差，可自主增加汇总自检轮次 | `✅ 通过` |
| **`V1`** | **独立只读全量验收** | `E7` | **`S4A-AC-12`** | 在固定 `$s4aCand` SHA 上独立只读完整重验 `C0` ~ `H1`，逐项复核 `S4A-AC-01` ~ `S4A-AC-12` 及 `S4A-AC-13` 前置条件、全部 `S4A-D3` 授权差异、写权限边界（含核对本进度文档仅改获准记录区域、冻结锚点段零改动）及 `P1-CR-02`/`P1-CR-03` 审计材料，输出逐条 `PASS` / `REJECT`（遵循 `S4A-D4` 自主组织）；任一 `REJECT` 按受控返工回退 `E1` | 偏重（全量重验与逐条裁定） | 遵循 `S4A-D4`，由验收会话自主决定是否引入多视角或独立交叉复核 | `✅ 通过`（新候选 `$s4aCand = fe8d791651514ad649ff053ffb525a371a3206e1` 独立同会话 PID `34540` 五命令重跑与全条款核验全部 `PASS`；`S4A-AC-01~12` 全 `PASS`，`S4A-AC-13` 前置满足，允许进入 `Z1`） |
| **`Z1`** | **总结签收、授权回写、`H1Z` 守卫与交接 `S4-B`** | `V1`（全量 `PASS`） | **`S4A-AC-13`** | 确认候选版无漂移，完成 `S4-A` 专项签收、包级 `M4-Pkg1验收要求.md` §四 授权单元格回写、包级 `M4-Pkg1任务进度.md` 看板/阶段行/清单/§七 交接窗口更新；执行 **`H1Z` 回写后守卫**；最终签结 `S4A-AC-13`（无上位映射，专项闭环条款）；交付 `S4-B` 交接包与 `P1-CR-03` 双重冲突说明 | 轻量~中等 | 回写包级文档后务必逐行核验 `H1Z` 三文档差异基线，防止误改冻结区 | `✅ 通过`（候选版 `$s4aCand = fe8d791651514ad649ff053ffb525a371a3206e1` 零漂移，三份获准文档按 `S4A-D5` 完成精确回写，`H1Z` 回写后终审守卫 `PASS`，`S4A-AC-13` 最终签结 `PASS`，`S4-B` 交接包与 `P1-CR-03` 双重冲突说明已交付，`S4-B` 启动前须取得用户书面裁定） |

---

## 三、 候选版冻结、受控返工硬规则与 12 条禁忌项

### 3.1 候选版 `$s4aCand` 范围与文档分级写权限
1. **候选版受审范围**：`$s4aCand` 的受审对象为 S4-A 全部源码、测试、验收运行器以及整文件冻结的 [`M4-Pkg1-S4A验收要求.md`](M4-Pkg1-S4A验收要求.md)。
2. **本进度文档不触发候选版重建**：`M4-Pkg1-S4A任务进度.md` 不计入候选版受审文件。`E2` ~ `Z1` 仅允许更新获准记录区域（§二阶段状态、§四签收表、§五台账、§六证据索引、§七交接日志与回写状态），**开头状态总览卡中的冻结锚点记录段零改动**；此类合规记录不触发重建 `$s4aCand`。
3. **`Z1` 授权回写不触发候选版重建**：`Z1` 在 `V1` 全量 `PASS` 后，额外获准回写包级 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) §四 授权单元格与 [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md) 指定区域（看板、S4-A 阶段行、检查清单、§七 追加 S4-A 交接窗口），亦不触发重建 `$s4aCand`，但必须通过 `H1Z` 回写后守卫逐文档核查。
4. **候选版失效与重建门禁**：一旦受审范围内的任意文件（源码、测试、运行器或专项验收要求）发生改动，原 `$s4aCand` 立即失效，必须按受控返工流程退回 `E1` 重新冻结并登记新 `$s4aCand` SHA，在 §五 表 5.3 留痕，并完整重跑受影响阶段及 `E7` 与 `V1`。

### 3.2 受控返工与 `S4A-D3` 预授权硬红线
* **“收集集合”明确定义**：专指 `Civ5AgentBridge/tests/m4/game_adapter/` 目录下 `51` 个既有测试文件的发现集合、文件路径与 pytest/运行器发现规则保持不变；在既有测试文件内按 `S4A-D1` / `S4A-D3` 新增测试条目使总数为 `3745 + N`（原 `3745` 项零变更且 `N > 0`），不构成篡改收集集合。
* **计划冻结时仅预授权 3 项最小测试/运行器补证修补**：
  1. `S4A-D1`：在既有测试文件内新增具备实际增量覆盖的 `ShortCode` 契约测试（确保 `C3+` `-k "ShortCode"` 实质命中并执行 `>= N > 0` 项）；
  2. `AC-04`：补证第四类受控业务门控态中的无外交中断合法未推进样本（`NextTurnSyncResultDTO(synced=False, interrupted_by_diplo_prompt=False, runtime_mode='MOCK')`）；
  3. `AC-11`：补证运行器 `--with-regression` 模拟六子进程回归汇总测试（覆盖顺序、参数、全成功、任一失败、缺脚本、主入口短路、退出码汇总）。
* **6 项绝对禁止（触犯任一项即一票否决）**：
  1. 改变退出码语义；
  2. 改变测试收集集合或发现规则；
  3. 改变 `-W error`；
  4. 改变严格模式；
  5. 改变或删除既有断言；
  6. 修改既有测试文件名。
* **差异与越权审批门禁**：上述 3 项预授权范围内的每一处差异须在 §五 表 5.2 逐项登记并经 `V1` 逐段代码核查；任何业务源码（`src/civ5_agent_console/orchestrator/game_adapter/**/*.py`）、封版目录或契约文件的改动均不在预授权范围内，必须先暂停受影响项并逐项向用户提交书面报批，获批后方可实施。

### 3.3 12 条禁忌项（红线原文，严禁违反或缩略）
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

## 四、 `S4A-AC-01` ~ `S4A-AC-13` 签收表与包级 §四 回写目标表

### 4.1 S4-A 专项验收签收台账（`S4A-AC-01` ~ `S4A-AC-13`）

> 所有实际签收结论与证据编号均登记于本表；[`M4-Pkg1-S4A验收要求.md`](M4-Pkg1-S4A验收要求.md) 整文件冻结，不设签收状态填写栏。
> 新候选 `fe8d791` 已完成 `V1` 独立全量验收（`AC-01~12` 全部 `PASS`、`AC-13` 前置满足并放行 `Z1`，见 `Session 11` 与 `EV-V1R-4`、`EV-V1R-5`）。原候选 `7eda3dc` 首轮 `AC-01~10` `PASS`、`AC-11~12` `REJECT`，见 `Session 9` 和 `EV-V1-1` 至 `EV-V1-5`。 Z1 已完成三文档授权回写、H1Z 终审守卫 PASS 与 S4A-AC-01~13 全部终审签结（见 Session 12 与 EV-Z1-PRE、EV-Z1-WB、EV-Z1-H1Z）。

| 专项编号 | 验收条款概要 | 上位映射 | 唯一主责阶段 | E 阶段自测状态 | V1 独立判定（`PASS` / `REJECT`） | Z1 最终签结 | 证据索引 ID |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`S4A-AC-01`** | AST 静态红线、层间单向依赖、零 `fakes/` 与零急切加载 | `AC-01`（S4-A 部分） | `E1` | `✅ 通过` | `PASS` | `PASS` | `EV-E1-AC01`、`EV-V1-2`、`EV-R1-2`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-02`** | 三大对外端口逐符号对齐（3 同步+7 异步）、2 快照扩展与非法配置 | `AC-02` | `E1` | `✅ 通过` | `PASS` | `PASS` | `EV-E1-AC02`、`EV-V1-2`、`EV-R1-2`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-03`** | Layer 0 双传输单协程 Owner Task、并发串行、跨 Task 幂等关闭与零孤儿 | `AC-03` | `E2` | `✅ 通过` | `PASS` | `PASS` | `EV-E2-AC03-UNIT, EV-E2-AC03-REAL`、`EV-V1-2`、`EV-R1-1`、`EV-R1-2`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-04`** | Layer 0 正常 DTO + 四类受控业务门控态（含第四类 3 样本）、自愈/故障分层与脱敏 | `AC-04` | `E2` | `✅ 通过` | `PASS` | `PASS` | `EV-E2-AC04-DTO, EV-E2-AC04-FAULT, EV-E2-AC04-REDACT`、`EV-V1-2`、`EV-R1-2`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-05`** | Layer 1 五类短码、六种城邦前缀、升级箭头、未知人口、粘性、迷雾、旧资产拒绝与 D1 覆盖 | `AC-05` | `E3` | `✅ 通过` | `PASS` | `PASS` | `EV-E3-AC05-CODE, EV-E3-AC05-D1, EV-E3-AC05-FOG, EV-E3-AC05-LEGACY`、`EV-V1-2`、`EV-R1-1`、`EV-R1-2`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-06`** | Layer 1 分页 `<=400`、双视口 PNG、8 叠加层、3 边河流、零 HUD、迷雾遮罩、落盘与存活快照 | `AC-06` | `E3` | `✅ 通过` | `PASS` | `PASS` | `EV-E3-AC06-PAGE, EV-E3-AC06-RENDER, EV-E3-AC06-MASK, EV-E3-AC06-ASSET, EV-E3-AC06-SURVIVAL, EV-E3-AC06-REAL`、`EV-V1-2`、`EV-R1-2`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-07`** | Layer 2 通道 A 真 MOCK 同步、战术 0/1/16/17 边界、24 类阻塞与占领、四态收尾与快照零污染 | `AC-07` | `E4` | `✅ 通过` | `PASS` | `PASS` | `EV-E4-AC07-SNAPSHOT, EV-E4-AC07-SYNC, EV-E4-AC07-TACTICAL, EV-E4-AC07-BLOCKERS, EV-E4-AC07-TAIL-PAYLOAD, EV-E4-AC07-FOUR-STATES, EV-E4-AC07-ENDTURN, EV-E4-ENTITY-ISOLATION`、`EV-V1-3`、`EV-R1-2`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-08`** | Layer 2 通道 A 13 类/26 路/8 域写确认、零授权耦合、两阶段故障（含 `AC-04` 迁入项）与零重放 | `AC-08` | `E4` | `✅ 通过` | `PASS` | `PASS` | `EV-E4-AC08-ROUTES, EV-E4-AC08-PRECHECK, EV-E4-AC08-CONFIRM, EV-E4-AC08-FAULT-FIRST, EV-E4-AC08-FAULT-SECOND, EV-E4-AC08-MIGRATED, EV-E4-AC08-REAL, EV-E4-AC08-RECEIPTS`、`EV-V1-3`、`EV-R1-2`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-09`** | Layer 2 通道 B 双角色共享 27 项白名单、25 项真 `--read-only`、恶意询价抓包隔离与自愈回执 | `AC-09` | `E5` | `✅ 通过` | `PASS` | `PASS` | `EV-E5-CATALOG, EV-E5-BOUNDARY, EV-E5-DEAL-MEMORY, EV-E5-READONLY, EV-E5-REAL-DEAL-MAP, EV-E5-MAP-RECEIPTS, EV-E5-CROSS`、`EV-V1-3`、`EV-R1-2`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-10`** | 全源码与运行器 100% AST 中文 docstring + 语义审阅、Plan/S1/S2/S3 评审闭环可追溯 | `AC-10` | `E6` | `✅ 通过` | `PASS` | `PASS` | `EV-E6-AST, EV-E6-SEM-L0, EV-E6-SEM-L1, EV-E6-SEM-L2A, EV-E6-SEM-L2B, EV-E6-SEM-L2C, EV-E6-HISTORY`、`EV-V1-4`、`EV-R1-2`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-11`** | `.venv` 自举、C1~C4 五命令同会话实测、`3745 + N` 零差集、C3+/C3- 与模拟六子进程回归汇总 | `AC-11`（S4-A 部分） | `E7` | `✅ 通过` | `PASS` | `PASS` | `EV-E7-C0, EV-E7-MATRIX, EV-E7-NODES, EV-E7-FILTER, EV-E7-MOCK, EV-E7-H1`、`EV-V1-1, EV-V1-2, EV-V1-4`、`EV-R1-1`、`EV-R1-3A`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-12`** | S4-A 局部基线保护（`$e0StrictRefreeze`/受审零漂移/零 `??`/零残留）与 `P1-CR-02`/`P1-CR-03` 审计准备 | `AC-12`（仅局部准备，**严禁代签**） | `V1` | —（由 V1 主责） | `PASS` | `PASS` | `EV-V1-2, EV-V1-4, EV-V1-5`、`EV-R1-1`、`EV-R1-2`、`EV-R1-3A`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-WB`、`EV-Z1-H1Z` |
| **`S4A-AC-13`** | S4-A 候选版零漂移确认、授权回写包级文档、`H1Z` 回写后守卫与 `S4-B` 交接闭环 | 无上位映射（专项闭环条款） | `Z1` | —（V1 验前置） | `⏳ 待验收`（前置条件已全部满足，允许进入 `Z1`，不代签 `AC-13`） | `PASS` | `EV-V1-4`、`EV-R1-3A`、`EV-V1R-4`、`EV-V1R-5`、`EV-Z1-PRE`、`EV-Z1-WB`、`EV-Z1-H1Z` |

### 4.2 包级 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) §四 12 条固定回写目标表（仅 `Z1` 执行）

> [!NOTE]
> **阶段过渡状态与 `AC-12` 不代签声明（遵循 `S4A-D5`）**：
> * `🔶 S4-A 分项通过（待 S4-B）` 为 `AC-01`、`AC-11` 在 `S4-A` 结项后的阶段过渡状态，**不改变**包级 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) 第 277 行“所有 12 项均达到 `✅ 通过` 方可宣告 `M4-Pkg1` 正式结项”的最终判据；该两项须待 `S4-B` 完成全仓零回归与基线 `8ec5f08` 审计后再翻转为 `✅ 通过`。
> * 专项 `S4A-AC-12` 仅核验 S4-A 局部保护与 `P1-CR-02`/`P1-CR-03` 审计材料准备，**绝不代签包级 `AC-12`**；包级 `AC-12` 在 `S4-A` 完成后必须保持 `⏳ 待验收`。
> * `S4A-AC-13` 为 S4-A 专项闭环条款，无上位包级条款映射，仅在本进度文档 §四 表 4.1 签结。

| 包级验收编号 | 所属验收批次 | 关联 S4-A 条款 | `Z1` 固定回写目标状态 | 回写状态与校验备注 |
| :---: | :---: | :---: | :---: | :--- |
| **`AC-01`** | `S4-A` / `S4-B` | `S4A-AC-01` | `🔶 S4-A 分项通过（待 S4-B）` | `✅ 通过`（Z1 已按 `S4A-D5` 回写阶段过渡状态 `🔶 S4-A 分项通过（待 S4-B）`，经 `Z1-1` 与 `H1Z` 校验零越界，待 `S4-B` 翻转 `✅ 通过`） |
| **`AC-02`** | `S4-A` | `S4A-AC-02` | `✅ 通过` | `✅ 通过`（Z1 已按 `S4A-D5` 回写 `✅ 通过`，经 `Z1-1` 与 `H1Z` 校验零越界） |
| **`AC-03`** | `S4-A` | `S4A-AC-03` | `✅ 通过` | `✅ 通过`（Z1 已按 `S4A-D5` 回写 `✅ 通过`，经 `Z1-1` 与 `H1Z` 校验零越界） |
| **`AC-04`** | `S4-A` | `S4A-AC-04` | `✅ 通过` | `✅ 通过`（Z1 已按 `S4A-D5` 回写 `✅ 通过`，经 `Z1-1` 与 `H1Z` 校验零越界） |
| **`AC-05`** | `S4-A` | `S4A-AC-05` | `✅ 通过` | `✅ 通过`（Z1 已按 `S4A-D5` 回写 `✅ 通过`，经 `Z1-1` 与 `H1Z` 校验零越界） |
| **`AC-06`** | `S4-A` | `S4A-AC-06` | `✅ 通过` | `✅ 通过`（Z1 已按 `S4A-D5` 回写 `✅ 通过`，经 `Z1-1` 与 `H1Z` 校验零越界） |
| **`AC-07`** | `S4-A` | `S4A-AC-07` | `✅ 通过` | `✅ 通过`（Z1 已按 `S4A-D5` 回写 `✅ 通过`，经 `Z1-1` 与 `H1Z` 校验零越界） |
| **`AC-08`** | `S4-A` | `S4A-AC-08` | `✅ 通过` | `✅ 通过`（Z1 已按 `S4A-D5` 回写 `✅ 通过`，经 `Z1-1` 与 `H1Z` 校验零越界） |
| **`AC-09`** | `S4-A` | `S4A-AC-09` | `✅ 通过` | `✅ 通过`（Z1 已按 `S4A-D5` 回写 `✅ 通过`，经 `Z1-1` 与 `H1Z` 校验零越界） |
| **`AC-10`** | `S4-A` | `S4A-AC-10` | `✅ 通过` | `✅ 通过`（Z1 已按 `S4A-D5` 回写 `✅ 通过`，经 `Z1-1` 与 `H1Z` 校验零越界） |
| **`AC-11`** | `S4-A` / `S4-B` | `S4A-AC-11` | `🔶 S4-A 分项通过（待 S4-B）` | `✅ 通过`（Z1 已按 `S4A-D5` 回写阶段过渡状态 `🔶 S4-A 分项通过（待 S4-B）`，经 `Z1-1` 与 `H1Z` 校验零越界，待 `S4-B` 翻转 `✅ 通过`） |
| **`AC-12`** | `S4-B` / `S5` | `S4A-AC-12`（仅局部准备） | `⏳ 待验收` | 保持 `⏳ 待验收` 原样不动（经 `Z1-1` 与 `H1Z` 校验零改动，`S4-A` 严禁代签 `AC-12`） |

---

## 五、 问题、受控差异与返工台账

### 5.1 问题发现与处置台账

| 问题编号 | 发现阶段 / 日期 | 关联条款 | 严重级别（`P0`/`P1`/`P2`） | 现象与复现证据 | 处置方案与报批依据 | 关闭状态与复验记录 |
| :---: | :---: | :---: | :---: | :--- | :--- | :---: |
| `E3-OBS-01` | `E3-5` / 2026-12-19 | `S4A-AC-06`（跨包 `M4-Pkg4`） | `P2` | 补充探针强造两个完整值不同但前 12 位 hex 相同的 UUID 时，已封版基座 `orchestrator/foundation/media_asset_store.py:311`（`uuid4().hex[:12]` + `os.replace` 覆盖写）无碰撞重试会覆盖原 PNG/元数据；`M4-Pkg1` 侧端口注入、副本隔离及全部 108 项单测与真实存储集成均通过 | 归属已封版 `M4-Pkg4`（位于 `M4-Pkg1` 白名单外），不修改 `M4-Pkg1` 候选版；留待 `M4-Pkg4` 自身跟踪处置 | 非阻断留痕（`E3-5` 双审 `c4fb2db` / `99e15fd` 一致裁定非阻断 `PASS`） |
| `E3-OBS-02` | `E3-6` / 2026-12-19 | `S4A-AC-06` | `P2` | `test_real_mock_perception_end_to_end[turn2-border]` 的 `_assert_process_tree_exited`（15s 单调上限）在双审并行冷启动高负载下（22.26s）偶发超时 1 次，正常负载（~7.0s）3 连跑及 Verify-A 复跑均稳定全绿 | 环境性 teardown 计时裕度观察，非产品行为缺陷；严禁放宽断言或改候选版，后续可作为抗负载裕度参考 | 非阻断留痕（`E3-6` 双审 `6f76d31` / `cdf96b4` 一致裁定 `PASS`） |
| `E6-OBS-01` | `E6-2` / 2026-12-19 | `S4A-AC-10` | `P2` | Layer 0 语义审阅发现 2 处 docstring 承诺表述偏宽/边缘防御偏差：① `config.py:6` 声称任何非法输入统一抛 `OrchestratorConfigError`，实际 `StdioTransportConfig(args=None/1)` 在 L579 抛 `TypeError`；② `protocol.py:1192` 声称所有对外文本均已脱敏，与 L186 成功路径 `raw_payload` 无损保留约定表述偏宽（5 文件 100% AST 覆盖、0 空壳、0 禁导） | 按用户书面裁定（`@b88dae0`）归入 P2 非阻断问题单，保持 `$s4aCand` 零改动继续推进；留待整理完全部问题后新启会话评估修复方式与计划并执行回归测试 | 非阻断留痕（`E6-2` 验审 `edb4c51` 检出，用户裁定 `@b88dae0` 不阻断） |
| `E6-OBS-02` | `E6-3` / 2026-12-19 | `S4A-AC-10` | `P2` | Layer 1 6 文件语义审阅发现 5 处表述/边缘偏差：① `hex_geometry.py:59` `ViewportTransform` 公开构造未冻结 `Mapping` 字段；② `short_codes.py:594` 永久编号间隙可间接反映历史分配；③ `map_renderer.py:1064` `render_map` 未限定无徽标 `_unbadged_entries` 分支；④ `perception.py:502` 未明确 `put_png` 外部资产副作用边界；⑤ `perception.py:720` `inspect_local_map` “默认零往返”未限定为游戏会话往返（仍调 `put_png`） | 同 `E6-OBS-01`，按用户书面裁定归入 P2 非阻断问题单，保持 `$s4aCand` 零改动，留待后续新启会话统一评估修复与回归 | 非阻断留痕（`E6-3` 验审 `28aff85` `PASS` 核实成立） |
| `E6-OBS-03` | `E6-4A` / 2026-12-19 | `S4A-AC-10` | `P2` | Layer 2 通道 A 非写 9 文件语义审阅发现 8 处表述/边缘偏差：① 9 文件模块 docstring 未逐项列明禁导清单（AST 实际 0 禁导）；② `layer2_entities.py:99` 升级缺字段时补读概览；③ `layer2_blockers.py:425` 捕获 `GameAdapterFaultError` 回退原生编号与“绝不静默吞错”不符；④ `layer2_blockers.py:589` 去重仅隔离列表未说明 DTO 引用共享；⑤ `layer2_snapshots.py:200`/`layer2_tail_sync.py:104` 切档后排队请求遇 `STALE_BRANCH` 仍可能返回旧 `READY` 深副本；⑥ `layer2_tail_sync.py:135` 阻塞存在时延后核对 `after_turn_seq`；⑦ `layer2_tail_payloads.py:45`/`layer2_tail_reads.py:272` 极大有限超时计算余量可能溢出抛 `ValueError`；⑧ `layer2_tail_payloads.py:343`/`layer2_tail_reads.py:111` 外交弹窗“原基线”取值来源歧义 | 同 `E6-OBS-01`，按用户书面裁定归入 P2 非阻断问题单，保持 `$s4aCand` 零改动，留待后续新启会话统一评估修复与回归 | 非阻断留痕（`E6-4A` 验审 `5d6b64e` `PASS` 核实成立） |
| `E6-OBS-04` | `E6-4B` / 2026-12-19 | `S4A-AC-10` | `P2` | Layer 2 通道 A 写路由与确认故障 5 文件语义审阅发现 6 处表述/边缘偏差：① 5 文件模块 docstring 未逐项列明禁导清单且前 3 文件边界较简略（AST 实际 0 禁导、0 `HighRiskGrantDTO`）；② `layer2_write_confirm.py:114` `WriteDispatchRequest` 仅浅层冻结 `arguments` 可变；③ `layer2_write_faults.py:131` `WriteSettlementVerdict.delta_observation` 可变；④ `layer2_write_faults.py:38` 模块内无 8 类高危域基数断言（单测 L222 已有断言）；⑤ `layer2_write_confirm.py:135` `WriteExecutionResult` 正常返回仅两态（未决故障走异常）；⑥ `layer2_write_faults.py:1269` `collect_state_secrets` 过滤纯空白串与“所有非空”措辞偏宽 | 同 `E6-OBS-01`，按用户书面裁定归入 P2 非阻断问题单，保持 `$s4aCand` 零改动，留待后续新启会话统一评估修复与回归 | 非阻断留痕（`E6-4B` 验审 `d5256ae` `PASS` 核实成立） |
| `E6-OBS-05` | `E6-5` / 2026-12-19 | `S4A-AC-10` | `P2` | Layer 2 通道 B 8 文件语义审阅发现 7 处表述/边缘偏差：① 8 文件模块 docstring 未展开禁导清单及辅助依赖边界（AST 直接导入 103 条、0 禁导）；② `layer2_deal_eval_params.py:1` “写入前净化”措辞易生歧义（实际固定 `evaluate_only=True`）；③ `layer2_read_tools.py:119` 未说明无扩展 25 项 / 成对扩展 27 项构造条件；④ `layer2_read_tools.py:190` `invoke_tool` 先 `deepcopy` 后原生容器检查的顺序边界；⑤ `layer2_read_payloads.py:210` `OK` 分支依赖协议层一致性未再排冲突字段；⑥ `layer2_read_payloads.py:138` `_strip_operational_keys` 仅用于桥接/等待内嵌 DTO；⑦ `layer2_read_tools.py:175` 标识校验在 `try` 块外抛 `ValueError` 未在公开 docstring 注明 | 同 `E6-OBS-01`，按用户书面裁定归入 P2 非阻断问题单，保持 `$s4aCand` 零改动，留待后续新启会话统一评估修复与回归 | 非阻断留痕（`E6-5` 验审 `c3f110d` `PASS` 核实成立） |
| `E6-CLOSE` | `F1~F3` / 2026-12-22 | `S4A-AC-10` | `P2` | E6 五组共 28 项 P2 观察全部完成闭环，改代码并补测 6 项、改文档 21 项、豁免并微调 1 项，累计 `N_fix = 50` | 按用户批准的 E6 闭环计划完成源码/测试与文档处置，候选版受控返工重冻后经 F1~F3 全部复验 | `F1~F3` 全部闭环，后续 F4 同会话总跑全绿 |
| `V1-BLOCK-01` | `V1` / 2026-12-23 | `S4A-AC-11/12` | `P1`（唯一阻断） | `F4-1A` `889e362` 删除 `test_layer1_integration.py` 旧 `_process_tree_pids` 的 `assert root_pid in parents`。`_layer2_process_guard.py:196/237` 无法取得根进程创建时间时返回空集，退出检查静默通过。`EV-V1-2` 的 `guard_case.json` 模拟运行中进程复现，实跑未见残留 | 2026-12-23 获用户书面特批，`V1-R1`（`f128899` / `fe8d791`）完成四文件 Fail-Closed 修复与 8 项纯尾部追加反例单测 | `✅ 通过`。`V1-R1` 修复 `@f128899` / 验审 `@fe8d791`，`R1-4`（`@e46a4c0` / `@13ec999`）与 `R1-5`（`@4e6f1fb` / `@d2aacf1`）独立复验 `PASS`，14/14 进程守卫单测与 8/8 L0/L1 防历史掩盖探针通过，阻断闭环 |

非阻断观察（`EV-V1-4`）：`AC-10` 广义 AST 为 `824/831`，其余 7 处为 S3 历史内部嵌套定义或私有构造器，不计入公开口径，不构成缺陷。

### 5.2 `S4A-D3` 预授权及特批受控差异台账（每处差异须经 `V1` 逐段核查）

| 差异编号 | 授权来源（`S4A-D3①~③` / 书面特批） | 涉及文件路径（相对 `Civ5AgentBridge/`） | 变更摘要与新增测试节点清单 | 6 项绝对禁止核查 | 提交 SHA | V1 逐段核查结论 |
| :---: | :---: | :--- | :--- | :---: | :---: | :---: |
| `D3-01` | `S4A-D1` / `S4A-D3①` | `tests/m4/game_adapter/test_layer1_short_codes_digest.py` | 末尾纯追加 `TestShortCodeContractIncremental` 的 3 项：`test_ShortCode_namespaces_stay_sticky_across_kinds_and_reset_per_game`、`test_ShortCode_fog_blocks_all_live_aliases_and_keeps_old_snapshot_independent`、`test_ShortCode_legacy_integer_asset_rejection_preserves_input`；`N_short = 3` | 复核未触犯 6 项绝对禁止；待 `V1` 逐段核查 | `639cb641fa91006d2b8c3c27d85ad2c4c53e65fd`（`639cb64`） | 双审 `PASS`（`ccb143a` + `39b2f2d`）；V1 `PASS` |
| `D3-02` | `S4A-D2` / `S4A-D3②` | `tests/m4/game_adapter/test_layer0_config_protocol.py` | 末尾纯追加 `test_unsynced_without_diplo_interrupt_validates_against_real_dto`，验证 `NextTurnSyncResultDTO(synced=False, interrupted_by_diplo_prompt=False, pending_diplo_prompt=None, runtime_mode="MOCK")` 经 Layer 0 按 `McpOutcomeKind.OK` 无损透传；`N_ac04 = 1` | 复核未触犯 6 项绝对禁止；待 `V1` 逐段核查 | `9617f7b6343f2a896e5c9cbe02a0b28bde175995`（`9617f7b`） | 双审 `PASS`（`3d52e4f` + `7e446e4`）；V1 `PASS` |
| `D3-03` | `S4A-D3③` | `tests/m4/game_adapter/test_layer1_short_codes_digest.py` | 末尾纯追加 `TestRunnerWithRegressionMocked` 7 项：`test_stage_three_launches_six_in_order`、`test_main_summarizes_regression_success`、`test_failed_child_is_reported_and_later_scripts_run`、`test_missing_script_is_reported_and_later_scripts_run`、`test_main_short_circuits_before_regression[stage_one_failure]`、`test_main_short_circuits_before_regression[stage_two_usage_error]`、`test_main_runs_regression_after_stage_two_test_failure`，覆盖模拟六子进程 7 项场景；`N_ac11 = 7` | 复核未触犯 6 项绝对禁止；待 `V1` 逐段核查 | `44d0d63dc5583fade1c84500dfae0cc45e48d3c2`（`44d0d63`） | 双审 `PASS`（`da2c6e8` + `d54e749`）；V1 `PASS` |
| `F4-01` | 2026-12-20 用户书面特批：`M4-Pkg1-S4A-E6问题闭环计划.md` 28 项改动 | `F1` `1bb42a0`、`F2` `3478b4e`、`F3` `27882c9` | 批准 E6 五组 28 项源码/测试改动，分别为 `N_F1=16`、`N_F2=4`、`N_F3=30` | 按特批范围执行，既有冻结约束与验收断言保持有效 | `1bb42a0` / `3478b4e` / `27882c9` | F1~F3 复验通过，V1 逐段核查 `F1`、`F2`、`F3` 各 `PASS` |
| `F4-1A` | 2026-12-22 用户特批方案 A | `tests/m4/game_adapter/test_layer0_integration.py`、`tests/m4/game_adapter/test_layer1_integration.py` | 提升进程树身份守卫，消除 Windows PID 复用误判；既有断言零删改，保持 `51` 文件与 `3806` 节点 | 仅加固进程树身份判断，未触及业务逻辑、既有断言或禁止范围 | `889e362` | F4 同会话总跑与 H1 全绿，V1 `REJECT`，原登记“既有断言零删改”与源码实测不符，见 `V1-BLOCK-01` |
| `F4-1B` | `F4` 特批方案 A 配套交接 | `docs/M4/game_adapter/M4-Pkg1-S4A-E6-F4交接.md`、`M4-Pkg1-S4A-E6-F4交接附录.md`（同目录） | 仅刷新交接材料，无新增节点 | 无源码或测试变更 | `8fb7c3c` | V1 `PASS`（材料范围，旧断言描述以 `V1-BLOCK-01` 为准） |
| `V1-R1` | 2026-12-23 用户书面特批（`ef73f2e`） | `tests/m4/game_adapter/` 下 `_layer2_process_guard.py`、`test_layer0_integration.py`、`test_layer1_integration.py`、`test_layer2_process_guard.py` | L0/L1 恢复根 PID 存在性校验，根身份不可得或退出检查身份集为空时明确失败，保留创建时间防复用。末文件纯尾部追加 `N_r1 = 8`（两次快照各缺根、打开失败两类、创建时间不可得、根已退出、空身份集、子 PID 复用）。预计与实测均为 `3806 + 8 = 3814`，仍为 `51` 文件 | 保留 `F4-1A` 历史 `REJECT`，按特批核查根断言恢复与两处身份退出断言等价性。既有断言无删弱，退出码、收集规则、`-W error`、严格模式及文件名不变 | `f128899` / 验审 `fe8d791` | `PASS`（按 2026-12-23 用户书面 5 项特批完成受控纠偏审计，确认原 `F4-1A` 阻断闭环、退出断言替换等价且更强、`test_layer2_process_guard.py` 严格纯尾部追加 `N_r1=8`、`3814/51` 全绿） |

### 5.3 候选版重建与受控返工台账

| 轮次 | 触发阶段与原因 | 失效原 `$s4aCand` | 新冻结 `$s4aCand` | 受影响并已重跑的阶段清单 | E7 / V1 复验结果 | 记录日期 |
| :---: | :--- | :---: | :---: | :--- | :---: | :---: |
| `F4-REFREEZE` | `F4` / 受控返工重冻：旧裸 PID 助手碰撞宿主机进程未放行 | `44d0d63dc5583fade1c84500dfae0cc45e48d3c2` | 过渡候选 `bf4d138742ad2d72e82af48fe02adc8b21348e2c` 因旧裸 PID 助手碰撞宿主机进程未放行，最终新候选 `7eda3dc51394eb7ed6a832b946a7b2787e4417f2` | `F1~F4` 受影响复验完成，同会话 `C0~C4` 与 `H1 A/B/C` 全绿 | F4 同会话全绿，`V1` 待独立完整重跑 | 2026-12-22 |
| `V1-R1` | `V1` `REJECT`，`V1-BLOCK-01`（`F4-1A` `889e362`） | `7eda3dc51394eb7ed6a832b946a7b2787e4417f2` | `fe8d791651514ad649ff053ffb525a371a3206e1` | `R1-1` 修复及定向复验、`R1-2` 受影响 `E1~E6` 回归、`R1-3A` 同会话 `E7` 总跑、`R1-4` 独立 V1 单会话全量重跑、`R1-5` 整改后异构复验均 `PASS` | `✅ 通过`（`fe8d791` 已获独立 `V1 PASS` 签结，放行 `Z1`） | 2026-12-23 |

---

## 六、 证据索引区（8 列标准模板）

| 证据编号 | 关联阶段 / AC | 候审 SHA | 执行命令与关键参数 | 退出码与关键计数 | 核心结论摘要 | 脱敏留痕位置 / SHA-256 | V1 复核状态 |
| :---: | :---: | :---: | :--- | :---: | :--- | :--- | :---: |
| `EV-E1-C0` | `E1` / `C0` | `44d0d63` | 父 `C:\Python314\python.exe` 与 `.venv\Scripts\python.exe` 环境取证；冻结文档 SHA-256；`data/` 文件清单；MCP 进程；仓库状态 | `PASS`；冻结 SHA 精确匹配，`data/` 263 文件，独立 MCP 进程 0，工作区干净 | C0 环境与基线取证完成 | E1-5a 会话记录 | `⏳ 待验收` |
| `EV-E1-AC01` | `E1` / `S4A-AC-01` | `44d0d63` | C1/C2 阶段 1、AST 12 项、层登记与磁盘双向差集、51 个测试文件与运行器登记、普通及 `-O` 干净子进程导入检查、相关单测 | `PASS`；C1/C2 均 9 通过/0 失败；AST 12 通过/0 违规；Layer 0/1/2 为 3/6/22 加 `__init__.py` 共 32 文件、双向差集 0/0；零反向/循环依赖、无 `tests/m4/fakes/`；登记双向差集 0/0；6/6 组子进程零急切加载；86 passed | `S4A-AC-01` 自测通过 | E1-5a 会话记录 | `⏳ 待验收` |
| `EV-E1-AC02` | `E1` / `S4A-AC-02` | `44d0d63` | 三端口实例检查；3 同步 + 7 异步 + 2 快照扩展逐符号 `inspect.signature` 与协程检查；共享对象 `id()`；与 `$e0` 接口文件差异；非法配置矩阵 | `PASS`；端口实例及签名/协程属性一致；共享会话、短码表、感知服务对象 ID 相等；`orchestrator/ports.py` 零差异；302 passed（218 + 22 + 62） | `S4A-AC-02` 自测通过 | E1-5a 会话记录 | `⏳ 待验收` |
| `EV-E1-MATRIX` | `E1` / `S4A-AC-11` | `44d0d63` | 同一 PowerShell 会话依次执行 `C0` → `C1`/`C2`/`C3+`/`C3-`/`C4` → `H1` | `PASS`；C1 3756 passed/624.69s，C2 3756/617.56s，C3+ 3 passed/3753 deselected/23.81s，C3- 零匹配退出码 5 归一为 1/23.22s，C4 3756 passed、`-W error` 零警告/536.46s；C1↔C2、C1↔C4、C2↔C4 差集均 0/0 | `N_short=3`、`N_ac04=1`、`N_ac11=7`，`N_total=11`，总数 `3745+11=3756` | E1-5a 会话记录 | `⏳ 待验收` |
| `EV-E1-H1` | `E1` / `H1` | `44d0d63` | H1 公共块、包级验收守卫、候选版守卫；提交前候选版守卫复核 | `PASS`；三段守卫全绿；`data/` 263→263 且内容/清单差集 0/0；MCP 进程 0→0；受审范围 `??` 为 0；当前登记提交前复核三段退出码 0 | 候选版与专项验收文档冻结锚点匹配 | E1-5a 会话记录及本次执行记录 | `⏳ 待验收` |
| `EV-E1-CR` | `E1` / `P1-CR-02`、`P1-CR-03` | `44d0d63` | 历史特批提交与改动文件审计 | `PASS`；`P1-CR-02`（`2d1c52d`）同批 7 文件含白名单内 `protocol.py`，不冲突；`P1-CR-03`（`eb0386f`）同批 14 文件涉及封版文件及白名单外测试，双重冲突，未判已解决并保留为 `S4-B` 启动前用户书面裁定硬前置 | 审计清单已登记，`P1-CR-03` 保持未解决 | E1-5a 会话记录 | `⏳ 待验收` |
| `EV-E2-C0` | `E2` / `C0` | `44d0d63` | `C0` 环境取证（父 `C:\Python314\python.exe` 与 `.venv\Scripts\python.exe`）；冻结文档 SHA-256；H1 A/B/C | H1 退出码 `0/0/0`；冻结 SHA 精确匹配 `4B38C376…726D54A`；`data/` 263 文件（3,655,475 字节）；独立 MCP 进程 0 | 按 `Session 0b` 批准口径恢复磁盘 LF 后，消除 `autocrlf` 引起的哈希漂移，守卫稳定通过 | `E2-1`（`@c412b56`，双审 `397dbbe` / `0de85e9`） | `⏳ 待验收` |
| `EV-E2-AC03-UNIT` | `E2` / `S4A-AC-03` | `44d0d63` | `pytest -p no:cacheprovider -v -W error` 执行 `test_layer0_session_unit.py` 与 2 项跨层辅助节点 `test_layer2_bundle_lazy_start_and_concurrent_response_matching`、`test_catalog_import_and_listing_start_no_process_or_server` | 退出码 `0/0`；23+2=25 passed / 0 failed / 0 skipped / 0 warnings | 覆盖 `IDLE` 惰性启动、12 路并发 `seq` 匹配及 `overlap_count == 0`、背压、超时、EOF、故障排空、显式恢复、跨 Task 幂等关闭及关闭后快速失败 | `E2-1`（`@c412b56`，双审 `397dbbe` / `0de85e9`） | `⏳ 待验收` |
| `EV-E2-AC03-REAL` | `E2` / `S4A-AC-03` | `44d0d63` | `pytest -p no:cacheprovider -v -W error test_layer0_integration.py`；真实 `stdio` 与 `streamable-http` 纯内存只读探针（各 3 工具×4=12 路并发） | 退出码 `0`；29 passed / 0 warnings（37.55s）；独立 MCP 进程 `0→0`；`data/` 零残留 | 双传输均为 `distinct_owner_task_ids_count=1`、`generation=1`、`max_in_flight=1`、`overlap_count=0`；工具名与 DTO 逐项匹配，关闭后 1s 内返回 `MCP_SESSION_CLOSED` | `E2-2`（`@1f2771d`，双审 `ba86d17` / `00ab6d1`） | `⏳ 待验收` |
| `EV-E2-AC04-DTO` | `E2` / `S4A-AC-04` | `44d0d63` | `pytest -p no:cacheprovider -v -W error test_layer0_config_protocol.py`；`D3-02`（`9617f7b`）diff 复核；非空 `blocking_info` 与非空 `pending_diplo_prompt` 纯内存只读探针 | 退出码 `0`；324 passed / 0 warnings（1.19s）；第四类 3 样本全通过；`D3-02` 仅在文件末尾追加（30+/0-） | 双探针均为 `McpOutcomeKind.OK`，嵌套字段无损；`NextTurnSyncResultDTO` 无 `timed_out` 字段；`executed=True,timed_out=True` 归 `S4A-AC-08`，心跳超时归 `S4A-AC-07`，均留待 `E4` | `E2-3`（`@2ca19f0`，双审 `f332fc4` / `b605b8d`） | `⏳ 待验收` |
| `EV-E2-AC04-FAULT` | `E2` / `S4A-AC-04` | `44d0d63` | `pytest -p no:cacheprovider -v -W error` 定向执行 3 组：`test_layer0_config_protocol.py -k "..."`（56 项）、`test_layer0_session_unit.py -k "..."`（9 项）、`test_layer2_t1_e2_redaction.py::test_layer2_e2_protocol_fault_redaction`（54 项）；双审去掉 `-k` 全量复跑（324+23+54） | 退出码均为 `0`；定向 119 passed（56+9+54，7.25s），全量 401 passed；0 failed / 0 skipped / 0 warnings | `INVALID_PARAMS` 与规则拒绝均归 `BUSINESS_REJECTED`（含中文纠偏提示）；基础设施故障结构化，未知码 Fail-Closed；`confirmation_sent` 保持原语义 | `E2-4`（`@befde85`，双审 `ec67a78` / `e85a699`） | `⏳ 待验收` |
| `EV-E2-AC04-REDACT` | `E2` / `S4A-AC-04` | `44d0d63` | 6 类合成凭证（`sk-...`、Bearer、`api_key`、敏感 HTTP 头、URL 凭证、确认令牌）纯内存脱敏扫描；54 项跨层脱敏单测；引用 `E2-2` 真实 HTTP 故障 `caplog` 核查 | 故障、异常、嵌套 `details`、`to_dict()`、`last_fault` 及日志出口明文命中均为 `0` | 合法 `CONFIRM_REQUIRED` 业务 DTO 保留可核销的 `confirm_token` | `E2-4`（`@befde85`，双审 `ec67a78` / `e85a699`） | `⏳ 待验收` |
| `EV-E2-H1` | `E2` / `H1` | `44d0d63` | 阶段末复跑 H1 A（公共块）、H1 B（包级验收守卫）、H1 C（候选版守卫），并核查 `data/` 零残留 | 退出码 `0/0/0`；冻结 SHA-256 精确匹配；独立 MCP 进程 `0`；受审范围 `??` 为 `0` | `data/` 恒为 263 文件、3,655,475 字节，最新修改时间 `2026-12-11T08:29:19`，E2 窗口（2026-12-18 至 19 日）零写入 | `E2-4`（`@befde85`，双审 `ec67a78` / `e85a699`） | `⏳ 待验收` |
| `EV-E3-C0` | `E3` / `C0` | `44d0d63` | 工作区根目录逐字执行冻结版 §4.1 `C0` 与 §4.3 `H1 A/B/C`（对齐 `feat/m4-langgraph` `@6426ef9` 解阻 `E3-BLOCK-01`）；核对父/虚拟解释器、`git ls-files --eol`、`data/` 基线与独立 MCP 进程 | 退出码 `0/0/0`；父 `C:\Python314\python.exe`、项目 `.venv\Scripts\python.exe`；冻结 SHA-256 精确匹配 `4B38C376…726D54A`（`i/lf w/lf`）；`data/` 263 文件；独立 MCP 进程 `0` | 段首 `C0` 与 `H1 A/B/C` 三段守卫全绿，基线与冻结锚点一致 | `E3-1`（`@ef93cbd`，双审 `8bee90b` / `d196c32`） | `⏳ 待验收` |
| `EV-E3-AC05-CODE` | `E3` / `S4A-AC-05` | `44d0d63` | 隔离临时目录 `pytest -p no:cacheprovider -v -W error` 跑 `test_layer1_short_codes_digest.py -k "<Q1 完整表达式>"`；纯内存探针验证 5 类非法 `entity_id` 与 5 类 Markdown 索引/整数反解 | 退出码 `0`；`88 passed / 136 deselected / 0 warnings`；内存探针退出码 `0`（5/5 非法输入 `ValueError`/`ValidationError` `loc=('entity_id',)`；5/5 索引逐行匹配与 `type(raw_id) is int`） | 覆盖 `U/E/C/X/S` 五类短码、6 种城邦前缀（19 参数）、未知人口 `(?)`（15 参数）、同/换 ID 升级箭头与次回合收敛、四类 `expected_kind` 过滤、同局永久占号与跨 `game_id` 重置 | `E3-1`（`@ef93cbd`，双审 `8bee90b` / `d196c32`） | `⏳ 待验收` |
| `EV-E3-AC05-D1` | `E3` / `S4A-AC-05` | `44d0d63` | 隔离临时目录 `pytest -p no:cacheprovider -v -W error` 跑 `test_layer1_short_codes_digest.py -k "ShortCode"`；`git show --numstat 639cb64` 与 AST/前缀逐字节比对 | 退出码 `0`；`3 passed / 221 deselected / 0 warnings`；`639cb64` 单文件纯尾部追加 `87+/0-`；全仓收集 `51` 文件、`3756 = 3745 + 11` | `TestShortCodeContractIncremental` 3 节点具备实质断言增量（13/7/3 条 assert），归属 `N_short = 3`，历史 `3745` 基线与 51 文件口径零变更，不触犯 S4A-D3 六项绝对禁止 | `E3-1`（`@ef93cbd`，双审 `8bee90b` / `d196c32`） | `⏳ 待验收` |
| `EV-E3-AC05-FOG` | `E3` / `S4A-AC-05` | `44d0d63` | 隔离临时目录 `pytest -p no:cacheprovider -v -W error` 跑 `test_layer1_perception_unit.py -k "enemy_city_owner_disclosure or minor_name_disclosure or mock_ally_disclosure or self_ally_disclosure or fog_and_unmet_ally_do_not_leak"`，并补充 2 项历史短码退雾再现节点 | 退出码 `0/0`；`52 passed / 206 deselected` + `2 passed`（0 failed / 0 skipped / 0 warnings） | 开关 `BORDER_AND_FOG` 视觉层下隐藏敌我单位、未遇文明真名、历史短码、动态说明与资产元数据均零泄露，全景/局部逐像素一致，退雾再现保原号不复用 | `E3-2`（`@b7ab197`，双审 `9b1074a` / `71e59a5`） | `⏳ 待验收` |
| `EV-E3-AC05-LEGACY` | `E3` / `S4A-AC-05` | `44d0d63` | 隔离临时目录 `pytest -p no:cacheprovider -v -W error` 跑 `test_layer2_t1_bundle_entities.py::test_layer2_t1_bundle_entities_legacy_integer_metadata_rejected_without_migration`；隔离临时目录 P1 探针构造旧整数 `entity_id=7` `.meta.json` 并核对前后 SHA-256 | 退出码 `0/0`；`1 passed / 0 warnings`；P1 触发 `MediaAssetNotFoundError`（`reason=meta_file_corrupted`、`__cause__=ValidationError`）、`list_turn_assets=[]`、`TREE_DIFF=0`、`TEMP_CLEAN=True` | 真实旧整数 `.meta.json` 严格拒绝、零静默迁移，PNG（`57FC…4840`）与 `.meta.json`（`7AF4…3599`）及 3 文件目录树前后哈希完全不变 | `E3-2`（`@b7ab197`，双审 `9b1074a` / `71e59a5`） | `⏳ 待验收` |
| `EV-E3-AC06-PAGE` | `E3` / `S4A-AC-06` | `44d0d63` | 隔离临时目录 `pytest -p no:cacheprovider -v -W error` 跑 `test_layer1_perception_unit.py -k "invalid_page_size or complete_pagination or invalid_page_stops_immediately or invalid_local_page or local_requires_current_cache or local_refresh_replaces_rectangle_and_clips_hexagon or wrap_x_windows_are_atomic or invalidation_preserves_sticky_numbers_until_new_game"`；隔离 P2 探针测 `40×21` 地图 400/401/801 格 | 退出码 `0/0`；`45 passed / 213 deselected / 0 warnings`；P2 轨迹 `400→[400]`、`401→[400,1]`、`801→[400,400,1]`，三组坐标双向差集 `DIFF=0`，`only_visible=False` 全命中，`TEMP_CLEAN=True` | 单页上限 `<=400` 且全量无静默截断，异常页立即止损零部分发布，`wrap_x` 双段窗口原子提交，缓存失效保留粘性直至新 `game_id` 重置 | `E3-3`（`@9ac998b`，双审 `a3c5f64` / `ff7a821`） | `⏳ 待验收` |
| `EV-E3-AC06-RENDER` | `E3` / `S4A-AC-06` | `44d0d63` | 隔离临时目录 `pytest -p no:cacheprovider -v -W error` 跑 `test_layer1_renderer_legend.py` 全量 | 退出码 `0`；`153 passed / 0 failed / 0 skipped / 0 warnings`（11.04s）；`TEMP_CLEAN=True` | 全景自适应与局部中心/半径/缩放双视口（`993×719` / `801×641`）纯内存零文件打开（`builtins/io/os.open` 调用 0）、合法 PNG 魔数与 PIL 解码、8 类 `TacticalOverlayEnum`（`SHORT_CODE_BADGES / THREAT_AND_RANGE / MOVEMENT_AND_PATH / ZOC_HIGHLIGHT / RESOURCE_MARKERS / YIELD_ICONS / BORDER_AND_FOG / FOCUS_TARGETS`）真实像素贡献 + 24 反例及 `E/SE/SW` 三边河流全通过 | `E3-4`（`@01f96a2`，双审 `c75d444` / `3a42024`） | `⏳ 待验收` |
| `EV-E3-AC06-MASK` | `E3` / `S4A-AC-06` | `44d0d63` | 隔离临时目录 `pytest -p no:cacheprovider -v -W error` 跑 `test_layer1_perception_unit.py -k "no_global_numeric_hud"`，联合 `test_layer1_renderer_legend.py` 坐标刻度、隐藏单位与路径遮罩节点 | 退出码 `0`；`7 passed / 251 deselected / 0 warnings`（联合渲染套隐藏单位双态 2/2、路径遮罩 4/4） | 7 个经济标量变化仅改摘要而全景 `384×256` RGBA（393,216 字节）逐字节恒等，顶底零全局数值 HUD；开关迷雾图层均不绘隐藏单位与敌徽标（含可见正对照）；路径不穿透迷雾及未探明格 | `E3-4`（`@01f96a2`，双审 `c75d444` / `3a42024`） | `⏳ 待验收` |
| `EV-E3-AC06-ASSET` | `E3` / `S4A-AC-06` | `44d0d63` | 隔离临时目录 `pytest -p no:cacheprovider -v -W error` 跑 `test_layer1_perception_unit.py -k "<Q5 组 1>"` 与 `test_layer2_t1_bundle_visual.py`；隔离 P3 探针核对双视口落盘、魔数、尺寸、SHA-256、副本隔离与公开载荷扫描 | 退出码 `0/0/0`；`50 passed / 208 deselected` + `18 passed`（0 warnings）；P3 `PUT_COUNT=2`、`asset-0001/asset-0002`、`89504e470d0a1a0a`、`384×256`、`COPY_ISOLATION=True`、`PUBLIC_SCAN=True`、`TEMP_CLEAN=True` | 构造期注入 `MediaAssetStorePort.put_png` 落盘，双视口 `ImageRefDTO`/磁盘/元数据/PIL/入参五方对账一致，修改副本不污染存储，对外 DTO 零 PNG/Base64/data URL；另记录跨包 `M4-Pkg4` 非阻断观察 `E3-OBS-01` | `E3-5`（`@d5c12d0`，双审 `c4fb2db` / `99e15fd`） | `⏳ 待验收` |
| `EV-E3-AC06-SURVIVAL` | `E3` / `S4A-AC-06` | `44d0d63` | 隔离临时目录 `pytest -p no:cacheprovider -v -W error` 跑 `test_layer1_short_codes_digest.py -k "<Q5 组 2>"`；联合 `test_layer2_t1_bundle_visual.py` 与 P3 探针 | 退出码 `0`；`40 passed / 184 deselected / 0 warnings`；P3 `SURVIVAL=[(7, 73, 100, True)]` | 标量摘要与 `survival_snapshot` 同源于当回合我方单位事实（真实存储集成核对 `7→73/100`、`11→41/100` 及短码坐标），升级短码归属准确，摘要对未遇盟友统一替换为「未遇文明」零泄露 | `E3-5`（`@d5c12d0`，双审 `c4fb2db` / `99e15fd`） | `⏳ 待验收` |
| `EV-E3-AC06-REAL` | `E3` / `S4A-AC-06` | `44d0d63` | 隔离临时目录 `pytest -p no:cacheprovider -v -W error` 跑 `test_layer1_integration.py`（4 节点真 MOCK stdio 端到端闭环） | 退出码 `0`；`4 passed / 0 failed / 0 skipped / 0 warnings`（7.01s；`test_forbidden_payload_scan`、`turn45-border`、`turn45-no-border`、`turn2-border`） | 真 MOCK `read_only=True` stdio 下 Turn45（17 格/2 页/3 我方/1 可见敌，开关迷雾双态）与 Turn2（68 格/7 页/12 我方/2 可见敌/接缝刷新）双视口 `1920×1200` / `960×720@1.15` 解码、落盘、零 PNG/Base64、快照哈希不变与自然退出码 0 零孤儿全通过；另记录环境抖动观察 `E3-OBS-02` | `E3-6`（`@fbc3e14`，双审 `6f76d31` / `cdf96b4`） | `⏳ 待验收` |
| `EV-E3-H1` | `E3` / `H1` | `44d0d63` | 阶段末逐字复跑冻结版 §4.3 `H1 A`（公共块）、`H1 B`（包级验收守卫）、`H1 C`（候选版守卫），并核查 `data/` 与 `civ5-mcp` 进程零残留 | 退出码 `0/0/0`；冻结 SHA-256 精确匹配 `4B38C376…726D54A`（`i/lf w/lf`）；`civ5-mcp(.exe)` `0→0`；受审范围 `??` 为 `0` | `$e0StrictRefreeze` 5 文件与包级验收要求零差异/零后续提交；`data/` 恒为 263 文件、3,655,475 字节，最新修改时间 `2026-12-11T00:29:19.8545507Z`（+08:00 `08:29:19`），E3 全程零写入 | `E3-6`（`@fbc3e14`，双审 `6f76d31` / `cdf96b4`） | `⏳ 待验收` |
| `EV-E4-C0` | `E4` / `C0` | `44d0d63` | 工作区根目录逐字执行冻结版 §4.1 `C0.1`/`C0.2`（基于 `ai/s4a-e3` `@aa959a9` 切出 `ai/s4a-e4`）；核对父/虚拟解释器、HEAD、仓库状态、`data/` 基线与独立 MCP 进程 | 退出码 `0/0`；父 `C:\Python314\python.exe`、虚拟 `.venv\Scripts\python.exe`；`data/` 263 文件、3,655,475 字节（最新 `2026-12-11T00:29:19.8545507Z`）；独立 MCP 进程 `0` | 段首 `C0` 环境与基线取证完成，与前序锚点完全一致 | `E4-1`（`@a40fc5d`，双审 `725c8c2` / `6992349`） | `⏳ 待验收` |
| `EV-E4-H1-START` | `E4` / `H1` | `44d0d63` | 段首逐字执行冻结版 §4.3 `H1 A`、`H1 B`、`H1 C` 守卫（填入 `$s4aCand` 与 `$s4aFrozenSha256`） | 退出码 `0/0/0`；冻结 SHA-256 精确匹配 `4B38C376…726D54A`；受审范围 `??` 为 `0` | 段首三段守卫全绿，`$e0StrictRefreeze` 5 文件、包级验收要求与受审候选版零漂移 | `E4-1`（`@a40fc5d`，双审 `725c8c2` / `6992349`） | `⏳ 待验收` |
| `EV-E4-AC07-SNAPSHOT` | `E4` / `S4A-AC-07` | `44d0d63` | 仓外 `--basetemp` 顺序跑 7 组 pytest（`-p no:cacheprovider -v -W error`）：`shared -k "not upgrade"`（135）、`t1_bundle_lifecycle`（7）、`t1_bundle_snapshots`（12）、`t1_bundle_visual`（18）、`t2_snapshot_switch`（10）、`t2_dual_factory`（3）、`process_guard`（6） | 退出码全 `0`；`191 passed / 0 failed / 0 skipped / 0 warnings`（Windows 8.3 `test_layer2_real_mock_short_paths` 实跑通过）；`TEMP_CLEAN=True` | 真 MOCK `stdio`/`streamable-http` 公开保存/加载与同回合/跨局切换通过；旧实体与旧图缓存失效、在途旧图与未知加载结果隔离（`STALE_BRANCH`、零重放）；默认 `data/snapshots/` 零污染 | `E4-1`（`@a40fc5d`，双审 `725c8c2` / `6992349`） | `⏳ 待验收` |
| `EV-E4-AC07-SYNC` | `E4` / `S4A-AC-07` | `44d0d63` | 仓外 `--basetemp` 跑 `test_layer2_e2_integration.py`（2）与 `test_layer2_t1_public_queries.py`（74）、`test_layer2_t1_e2_redaction.py`（68） | 退出码全 `0`；`2 + 74 + 68 = 144 passed / 0 failed / 0 skipped / 0 warnings`；`TEMP_CLEAN=True` | 真 MOCK stdio `sync_turn_context` 返回非空 `overview_image_ref`、`short_code_table_md`、`scalar_digest`、`survival_snapshot` 且逐单位对账一致 | `E4-2`（`@6d730f7`，双审 `a6f6586` / `7e5a085`） | `⏳ 待验收` |
| `EV-E4-AC07-TACTICAL` | `E4` / `S4A-AC-07` | `44d0d63` | 仓外 `--basetemp` 跑 `test_layer2_tactical.py`（103）并联合 `test_layer2_t1_public_queries.py` 路径批量矩阵 | 退出码 `0`；`103 passed / 0 failed / 0 skipped / 0 warnings`；`TEMP_CLEAN=True` | 短码/整数双轨 `unit_id`、原生候选动作与战损预测全覆盖；`target_coords` 0/1/16/17 边界（0 零预览、1/16 保序保重复批量 `preview_unit_path` 与 ETA 一致、17 与非法/布尔坐标发令前拒绝零下行）全绿 | `E4-2`（`@6d730f7`，双审 `a6f6586` / `7e5a085`） | `⏳ 待验收` |
| `EV-E4-AC07-BLOCKERS` | `E4` / `S4A-AC-07` | `44d0d63` | 仓外 `--basetemp` 跑 `test_layer2_blockers.py`（118），含 Lua 采集层 24 类交叉校验与 `get_pending_city_capture` 待决占领扫描 | 退出码 `0`；`118 passed / 0 failed / 0 skipped / 0 warnings`；`TEMP_CLEAN=True` | 24 类 `EndTurnBlockingTypes`（4 战术 + 20 上提）× 3 缓存态逐样本覆盖并含待决占领四态，`requires_human_or_tier1` 准确，调用序列严格限于只读白名单、零自动清障写操作 | `E4-2`（`@6d730f7`，双审 `a6f6586` / `7e5a085`） | `⏳ 待验收` |
| `EV-E4-AC07-TAIL-PAYLOAD` | `E4` / `S4A-AC-07` | `44d0d63` | 仓外 `--basetemp` 顺序跑 3 组：`tail_payloads -k "not diplo"`（126）、`tail_payloads -k "diplo"`（83）、`tail_reads`（119） | 退出码全 `0`；`126 + 83 + 119 = 328 passed / 0 failed / 0 skipped / 0 warnings`（`126+83=209` 全量无遗漏）；`TEMP_CLEAN=True` | 外交弹窗非空 `DiploPromptContextDTO`、阻塞补扫与陈旧占领单次重查、原始类型与序号倒退校验、固定等待参数 `interrupt_on_diplo_prompt=True`、真实传输故障保留 `confirmation_sent` 语义全通过 | `E4-3`（`@9b106a3`，双审 `03f6ade` / `3257af1`） | `⏳ 待验收` |
| `EV-E4-AC07-FOUR-STATES` | `E4` / `S4A-AC-07` | `44d0d63` | 仓外 `--basetemp` 顺序跑 `tail_sync`（52）、`t1_public_tail`（59）、`e5_integration`（6，真 MOCK）、`t2_write_tail`（6，真 MOCK） | 退出码全 `0`；`52 + 59 + 6 + 6 = 123 passed / 0 failed / 0 skipped / 0 warnings`；`TEMP_CLEAN=True` | 四态收敛逐项标明来源：真 MOCK 实证 `NEXT_TURN_READY`、`DIPLO_PROMPT_INTERRUPTED`（非空 `DiploPromptContextDTO`）、`BLOCKED_NOT_ENDED`（非空 `remaining_blockers`）与合法同序号未推进载荷；完整 `WAIT_HEARTBEAT_TIMEOUT`（承接 `S4A-D2`）与预算耗尽续等由离线受控单调时钟实证 | `E4-4`（`@5ff450f`，双审 `4fb706d` / `768e399`） | `⏳ 待验收` |
| `EV-E4-AC07-ENDTURN` | `E4` / `S4A-AC-07` | `44d0d63` | 同 `E4-4` 4 组 123 节点（重点核查两步 `confirm_token` 自动确认、断连/序号倒退/重复索令故障与零重复结束回合） | 退出码全 `0`；`123 passed / 0 failed / 0 skipped / 0 warnings`；`END` 恰 2 次、令牌零回显 | `END_TURN` 两步自动核销一次、`wait_for_next_turn(interrupt_on_diplo_prompt=True)`、确认后断连/序号倒退等异常严格抛故障并隔离后续请求，严格零重复结束回合 | `E4-4`（`@5ff450f`，双审 `4fb706d` / `768e399`） | `⏳ 待验收` |
| `EV-E4-AC08-ROUTES` | `E4` / `S4A-AC-08` | `44d0d63` | 仓外 `--basetemp` 顺序跑 `write_params_core`（137）、`write_params_domains`（112）、`t1_public_write_routes`（101）；另执行 P1 纯内存路由与 AST 零授权耦合探针（`python -B -`） | 退出码全 `0`；`350 passed / 0 failed / 0 skipped / 0 warnings`；P1 探针 `CORE=12 / DOMAIN=14 / 交集=0 / TOTAL=26 / 类别=13 / 高危域=8 / AST违规=0` | 精确对账 **13 类 `AtomicCommandCategoryEnum` / 26 个动作路由入口（12+14，`_CONTRACTS.keys()==WRITE_COMMAND_ROUTES.keys()`） / 8 类 M2 高危域**；`execute_command` 仅收 `AtomicGameCommandDTO`，全包 32 模块 AST 零 `HighRiskGrantDTO`、零授权记账、零预览漂移比对；目标实体短码与整数 ID 双轨等价 | `E4-5`（`@f205083`，双审 `0865303` / `2bb0233`） | `⏳ 待验收` |
| `EV-E4-AC08-PRECHECK` | `E4` / `S4A-AC-08` | `44d0d63` | 同 `E4-5` 3 组 350 节点（重点核查未知命令、分类不匹配、短码未命中/来源冲突、非法参数四类前置拒绝） | 退出码全 `0`；前拒断言 `ok=False, side_effect_committed=False, confirm_token_auto_consumed=False`、`calls==[]` | 前置拒绝一律返回三假 `CommandExecReceiptDTO`（不抛异常），下行调用为 0，状态缓存与短码索引零副作用 | `E4-5`（`@f205083`，双审 `0865303` / `2bb0233`） | `⏳ 待验收` |
| `EV-E4-AC08-CONFIRM` | `E4` / `S4A-AC-08` | `44d0d63` | 仓外 `--basetemp` 顺序跑 `write_faults`（38）、`write_confirm`（74）、`t1_public_write_confirmation`（44） | 退出码全 `0`；`38 + 74 + 44 = 156 passed / 0 failed / 0 skipped / 0 warnings`；`TEMP_CLEAN=True` | 全部 8 类 `HighRiskDomainEnum`（`DECLARE_WAR`/`CITY_PURCHASE`/`END_TURN`/`UNIT_MISSION_HIGH_RISK`/`CITY_DESTRUCTIVE`/`IDEOLOGY_REVOLUTION`/`DIPLOMACY_HIGH_RISK`/`ESPIONAGE_COUP`）命中 `ConfirmRequiredDTO` 时无条件自动核销恰一次（`call_count==2`，二发严格仅增顶层 `confirm_token`，令牌零泄露） | `E4-6`（`@626ddd7`，双审 `a2b7020` / `aeb1932`） | `⏳ 待验收` |
| `EV-E4-AC08-FAULT-FIRST` | `E4` / `S4A-AC-08` | `44d0d63` | 同 `E4-6` 确认/故障套（10 类首发故障参数化）并区分留存 `t1_public_tail` 真实 `ActionExecutionResultDTO` 首发超时节点 | 退出码 `0`；10/10 首发场景均抛 `GameAdapterFaultError`、`confirmation_sent is False`、`call_count==1` | 首发阶段遇断连/EOF/超时/RPC 超时/桥不可用/坏载荷/结算不明/评估器或后处理异常均抛 `GameAdapterFaultError(confirmation_sent=False)`，不作前拒亦不自动重试 | `E4-6`（`@626ddd7`，双审 `a2b7020` / `aeb1932`） | `⏳ 待验收` |
| `EV-E4-AC08-FAULT-SECOND` | `E4` / `S4A-AC-08` | `44d0d63` | 同 `E4-6` 确认/故障套（覆盖超时、断连/EOF、载荷损坏、再次索令 `CONFIRMATION_REPEATED_CHALLENGE`、异常拒绝、后处理异常及 `_DummyWriteDTO` 结算不明） | 退出码 `0`；二发全类故障均 `confirmation_sent is True`、`retryable is False`、`call_count==2` | 自发起携带 `confirm_token` 二次确认起任何故障均抛 `GameAdapterFaultError(confirmation_sent=True)`，严格零第三次调用、零自动重放，双令牌全脱敏 | `E4-6`（`@626ddd7`，双审 `a2b7020` / `aeb1932`） | `⏳ 待验收` |
| `EV-E4-AC08-MIGRATED` | `E4` / `S4A-AC-08` | `44d0d63` | 仓外临时目录 P2 探针（`python -B -`，保留真实公开入口 `bundle.game_port.execute_command`、协议解包、确认内核与结算器，调 `execute_unit_step`：首发 `ConfirmRequiredDTO` → 二发真实 `ActionExecutionResultDTO(executed=True, timed_out=True)`） | 退出码 `0`；抛 `GameAdapterFaultError(code="WRITE_SETTLE_TIMED_OUT", confirmation_sent=True, retryable=False)`、`calls==2`、后续写 `UNRESOLVED_WRITE_ISOLATED` 且 `calls` 仍为 `2`、`TEMP_CLEAN=True` | 完整实证由 `AC-04` 按 `S4A-D2` 迁入的 Layer 2 二次确认后真实 `ActionExecutionResultDTO(executed=True, timed_out=True)` 结算不明故障及防重放隔离（并与既有 `_DummyWriteDTO` 及首发 `confirmation_sent=False` 样本严格区分） | `E4-6`（`@626ddd7`，双审 `a2b7020` / `aeb1932`） | `⏳ 待验收` |
| `EV-E4-AC08-REAL` | `E4` / `S4A-AC-08` | `44d0d63` | 仓外 `--basetemp` 顺序跑真可写 MOCK 集成套：`e3_integration`（5）、`e4_integration`（4）、`t2_fault_rebuild`（9） | 退出码全 `0`；`5 + 4 + 9 = 18 passed / 0 failed / 0 skipped / 0 warnings`；独立 MCP 进程 `0→0`；`TEMP_CLEAN=True` | 真可写 MOCK 实证直接写（设研究 `TECH_PHILOSOPHY` ID 19，单次下行零令牌）与自动核销写（购地 `(12,16)` 金币 `265→200` 归属玩家 0，缓存与回执一致），及故障态隔离与显式重建恢复 | `E4-6`（`@626ddd7`，双审 `a2b7020` / `aeb1932`） | `⏳ 待验收` |
| `EV-E4-ENTITY-ISOLATION` | `E4` / `S4A-AC-07` | `44d0d63` | 仓外 `--basetemp` 顺序跑 `shared -k "$U"`（97）、`shared -k "$V"`（138）、`t1_bundle_entities`（18） | 退出码全 `0`；`97 + 138 + 18 = 253 passed / 0 failed / 0 skipped / 0 warnings`（联合 E4-1 `not upgrade` 135 恰 `370` 全覆盖 `shared`）；`TEMP_CLEAN=True` | 跨回合短码稳定、切局后旧实体不可解析、迷雾退隐与重现、死亡编号不复用、单位升级同/换号继承与冲突隔离全通过 | `E4-7`（`@802cda1`，双审 `ec0976f` / `64ee9eb`） | `⏳ 待验收` |
| `EV-E4-AC08-RECEIPTS` | `E4` / `S4A-AC-08` | `44d0d63` | 仓外 `--basetemp` 跑 `test_layer2_write_exec.py`（132） | 退出码 `0`；`132 passed / 0 failed / 0 skipped / 0 warnings`；`TEMP_CLEAN=True` | 全部 26 路逐一核对成功回执、`delta_observation`、`derived_pending_prompts`、`new_turn_seq` 与写后视野缓存失效；二发后处理异常保留 `confirmation_sent=True`（`WRITE_POST_HOOK_FAILED`）且隔离后零重放 | `E4-7`（`@802cda1`，双审 `ec0976f` / `64ee9eb`） | `⏳ 待验收` |
| `EV-E4-H1` | `E4` / `H1` | `44d0d63` | 阶段末逐字复跑冻结版 §4.3 `H1 A`（公共块）、`H1 B`（包级验收守卫）、`H1 C`（候选版守卫），并核查 `data/` 与 `civ5-mcp` 进程零残留 | 退出码 `0/0/0`；冻结 SHA-256 精确匹配 `4B38C376…726D54A`；`civ5-mcp(.exe)` `0→0`；受审范围 `??` 为 `0` | `$e0StrictRefreeze` 5 文件、包级验收要求与受审候选版零漂移；`data/` 恒为 263 文件、3,655,475 字节，最新修改时间 `2026-12-11T00:29:19.8545507Z`，E4 全程零写入 | `E4-7`（`@802cda1`，双审 `ec0976f` / `64ee9eb`） | `⏳ 待验收` |
| `EV-E5-C0` | `E5` / `C0` | `44d0d63` | 工作区根目录逐字执行冻结版 §4.1 `C0`（基于 `ai/s4a-e4` `@6e6ef48` 切出 `ai/s4a-e5`）；核对父/虚拟解释器、HEAD、仓库状态、`data/` 基线、冻结 SHA-256 与独立 MCP 进程 | 退出码 `0`；父 `C:\Python314\python.exe`、虚拟 `.venv\Scripts\python.exe`；`data/` 263 文件、3,655,475 字节（最新 `2026-12-11T08:29:19.8545507+08:00`）；冻结 SHA-256 精确匹配；独立 MCP 进程 `0` | 段首 `C0` 环境与基线取证完成，与前序锚点完全一致 | `E5-1`（`@6eb1d0b`，验审 `6b7ae99`） | `⏳ 待验收` |
| `EV-E5-H1-START` | `E5` / `H1` | `44d0d63` | 段首逐字执行冻结版 §4.3 `H1 A`、`H1 B`、`H1 C` 守卫（填入 `$s4aCand` 与 `$s4aFrozenSha256`） | 退出码 `0/0/0`；冻结 SHA-256 精确匹配 `4B38C376…726D54A`；受审范围 `??` 为 `0` | 段首三段守卫全绿，`$e0StrictRefreeze` 5 文件、包级验收要求与受审候选版零漂移 | `E5-1`（`@6eb1d0b`，验审 `6b7ae99`） | `⏳ 待验收` |
| `EV-E5-CATALOG` | `E5` / `S4A-AC-09` | `44d0d63` | 仓外 `--basetemp` 跑原生读核心 4 文件（`-p no:cacheprovider -v -W error`）：`read_catalog`（32）、`read_params`（129）、`read_payloads`（50）、`read_tools`（54） | 退出码 `0`；`265 passed / 0 failed / 0 skipped / 0 warnings`（4.56s）；`TEMP_CLEAN=True` | 原生 25 项目录、参数封闭结构、结果载荷投影、双角色基础调用与故障归一全通过 | `E5-1`（`@6eb1d0b`，验审 `6b7ae99`） | `⏳ 待验收` |
| `EV-E5-BOUNDARY` | `E5` / `S4A-AC-09` | `44d0d63` | 仓外 `--basetemp` 跑公开 B 端口边界 3 文件（`-p no:cacheprovider -v -W error`）：`t1_public_read_catalog`（146）、`e7_factory`（29）、`e7_exports`（5） | 退出码 `0`；`180 passed / 0 failed / 0 skipped / 0 warnings`（10.36s）；`TEMP_CLEAN=True` | `TIER1_ADVISOR` / `TIER2_CHIEF` 双角色共享一致 27 项白名单、非法角色拦截、物理排除写工具 / 3 快照运维工具 / `submit_*` / `request_*` / `read_handoff_history`（零下行发令）与惰性导出全通过 | `E5-2`（`@1919fd1`，验审 `a93ab3c`） | `⏳ 待验收` |
| `EV-E5-DEAL-MEMORY` | `E5` / `S4A-AC-09` | `44d0d63` | 仓外 `--basetemp` 跑外交询价与回执契约 3 文件（`-p no:cacheprovider -v -W error`）：`t1_public_read_invoke`（102）、`e7_deal_invoke`（103）、`e7_deal_params`（34） | 退出码 `0`；`239 passed / 0 failed / 0 skipped / 0 warnings`（20.45s）；`TEMP_CLEAN=True` | 强制覆盖 `evaluate_only=True`、顶层/嵌套 `confirm_token` 剥离与脱敏、业务拒绝（`is_infra_fault=False` + 纠偏提示）与基础设施故障（`is_infra_fault=True` + 脱敏 `fault`）回执契约全通过 | `E5-3`（`@632774e`，验审 `cf2f112`） | `⏳ 待验收` |
| `EV-E5-READONLY` | `E5` / `S4A-AC-09` | `44d0d63` | 仓外 `--basetemp` 跑真实 `--read-only` 子进程集成套 `test_layer2_e6_integration.py`（2 节点） | 退出码 `0`；`2 passed / 0 failed / 0 skipped / 0 warnings`（3.65s）；独立 MCP 进程 `0`；`TEMP_CLEAN=True` | 真实 `--read-only` stdio MOCK 下双角色逐名执行全部 25 项原生查询（2×25=50 次真实下行），零 `ReadOnlyBlockedDTO` 拦截、零令牌/确认、快照不变且进程正常回收 | `E5-4`（`@0d01826`，验审 `b29f9b8`） | `⏳ 待验收` |
| `EV-E5-REAL-DEAL-MAP` | `E5` / `S4A-AC-09` | `44d0d63` | 仓外 `--basetemp` 跑真实子进程扩展与隔离套：`test_layer2_e7_integration.py`（4）、`test_layer2_t2_read_isolation.py`（10） | 退出码 `0`；`14 passed / 0 failed / 0 skipped / 0 warnings`（28.03s）；独立 MCP 进程 `0`；`TEMP_CLEAN=True` | 常规可写 MOCK 真实子进程恶意 `ToolCallDTO` 实际下行抓包证实强制覆盖 `evaluate_only=True`、顶层与嵌套 `confirm_token` 均剥离、`applied=False` 且调用前后对局状态零写变更；真子进程局部看图返回合法 `ImageRefDTO` 与 `local_short_codes` | `E5-4`（`@0d01826`，验审 `b29f9b8`） | `⏳ 待验收` |
| `EV-E5-MAP-RECEIPTS` | `E5` / `S4A-AC-09` | `44d0d63` | 仓外 `--basetemp` 跑 `test_layer2_e7_map.py`（50 节点）；另在仓外隔离临时目录执行独立探针 P1（`zoom_scale=1.5` + `MOVEMENT_AND_PATH`/`FOCUS_TARGETS` 双锚点）与 P2（注入 `TimeoutError` 故障回执） | 退出码全 `0`；`50 passed / 0 failed / 0 skipped / 0 warnings`（6.35s）；P1 短码/坐标双锚点均 `zoom_scale=1.5` 且含 `U1`；P2 `ok=False, is_infra_fault=True, MCP_CALL_TIMEOUT`，已脱敏且无图/无短码/新资产 `0`；`TEMP_CLEAN=True` | 局部图缩放、双锚点与战术叠加、业务自愈（`is_infra_fault=False`）及底层超时基础设施故障回执契约（`is_infra_fault=True`、脱敏 `fault`、零落盘）全通过 | `E5-5`（`@4fdd466`，验审 `e19b888`） | `⏳ 待验收` |
| `EV-E5-CROSS` | `E5` / `S4A-AC-09` | `44d0d63` | 仓外 `--basetemp` 跑 6 个交叉支持回归文件：`t1_bundle_lifecycle`（7）、`t1_bundle_entities`（18）、`t1_bundle_visual`（18）、`t1_bundle_snapshots`（12）、`t2_dual_factory`（3）、`t2_snapshot_switch`（10） | 退出码 `0`；`68 passed / 0 failed / 0 skipped / 0 warnings`（50.36s）；独立 MCP 进程 `0`；`TEMP_CLEAN=True` | 双传输、换局、快照分支与公开端口实体/视觉/生命周期在通道 B 隔离下无回归、零仓库残留 | `E5-5`（`@4fdd466`，验审 `e19b888`） | `⏳ 待验收` |
| `EV-E5-H1` | `E5` / `H1` | `44d0d63` | 阶段末逐字复跑冻结版 §4.3 `H1 A`（公共块）、`H1 B`（包级验收守卫）、`H1 C`（候选版守卫），并核查 `data/` 与独立 `civ5-mcp` 进程零残留 | 退出码 `0/0/0`；冻结 SHA-256 精确匹配 `4B38C376…726D54A`；独立 `civ5-mcp|mcp_server` 进程 `0`；受审范围 `??` 为 `0` | `$e0StrictRefreeze` 5 文件、包级验收要求与受审候选版零漂移；`data/` 恒为 263 文件、3,655,475 字节，最新修改时间 `2026-12-11T00:29:19.8545507Z`，E5 全程零写入 | `E5-5`（`@4fdd466`，验审 `e19b888`） | `⏳ 待验收` |
| `EV-E6-C0` | `E6` / `C0` | `44d0d63` | 工作区根目录逐字执行冻结版 §4.1 `C0`（基于 `ai/s4a-e5` `@e6e15b1` 切出 `ai/s4a-e6`）；核对父/虚拟解释器、HEAD、仓库状态、`data/` 基线、冻结 SHA-256 与独立 MCP 进程 | 退出码 `0`；父 `C:\Python314\python.exe`、虚拟 `.venv\Scripts\python.exe`；`data/` 263 文件、3,655,475 字节（最新 `2026-12-11 08:29:19 +08:00`）；冻结 SHA-256 精确匹配；独立 MCP 进程 `0` | 段首 `C0` 环境与基线取证完成，与前序锚点完全一致 | `E6-1`（`@15c2151`，验审 `2b84d01`） | `⏳ 待验收` |
| `EV-E6-H1-START` | `E6` / `H1` | `44d0d63` | 段首逐字执行冻结版 §4.3 `H1 A`、`H1 B`、`H1 C` 守卫（填入 `$s4aCand` 与 `$s4aFrozenSha256`） | 退出码 `0/0/0`；冻结 SHA-256 精确匹配 `4B38C376…726D54A`；受审范围 `??` 为 `0` | 段首三段守卫全绿，`$e0StrictRefreeze` 5 文件、包级验收要求与受审候选版零漂移 | `E6-1`（`@15c2151`，验审 `2b84d01`） | `⏳ 待验收` |
| `EV-E6-AST` | `E6` / `S4A-AC-10` | `44d0d63` | 纯内存 `python -B -` 调用 `_audit_game_adapter_ast()` 并扫描全部 33 文件（32 源码 + `tests/run_m4pkg1_tests.py`）AST 中文 docstring 覆盖率（交叉核对双口径） | 退出码 `0`；`_audit_game_adapter_ast()` 12 通过 / 0 失败 / 0 违规；模块 `33/33`；运行器公开符号口径 `222/222`（57 类/90 方法/75 函数）；广义口径 `268/268`（57 类/125 方法/86 函数）；遗漏 `0` | 全部 33 文件模块级与公开符号中文 docstring 覆盖率 100%，零遗漏 | `E6-1`（`@15c2151`，验审 `2b84d01`） | `⏳ 待验收` |
| `EV-E6-SEM-L0` | `E6` / `S4A-AC-10` | `44d0d63` | 纯内存 AST 提取入口、Layer 0 与运行器 5 文件（`__init__.py`、`config.py`、`protocol.py`、`mcp_session.py`、`run_m4pkg1_tests.py`）全量 docstring 逐条人工语义审阅并抽核实现 | 5 模块 + 26 公开符号 100% 覆盖；空壳注释 `0`、依赖红线缺失 `0`；检出 2 项表述/边缘偏差 | 0 空壳、0 禁导；2 项 P2 偏差经用户裁定（`@b88dae0`）登记为 `E6-OBS-01` 不阻断推进 | `E6-2`（`@486827f`，验审 `edb4c51`→裁定 `b88dae0`） | `⏳ 待验收` |
| `EV-E6-SEM-L1` | `E6` / `S4A-AC-10` | `44d0d63` | 纯内存 AST 提取 Layer 1 全部 6 文件（`short_codes`/`digest`/`hex_geometry`/`map_legend`/`map_renderer`/`perception`）全量 docstring 逐条人工语义审阅并抽核实现 | 6 模块 + 44 公开符号（补审 15 特殊方法）100% 覆盖；P0/P1 空壳或红线缺失 `0`；核实 5 项 P2 观察 | 0 项 P0/P1 阻断问题；5 项 P2 观察登记为 `E6-OBS-02` | `E6-3`（`@42407b0`，验审 `28aff85`） | `⏳ 待验收` |
| `EV-E6-SEM-L2A` | `E6` / `S4A-AC-10` | `44d0d63` | 纯内存 AST 提取 Layer 2 通道 A 非写 9 文件（`adapter`/`state`/`snapshots`/`entities`/`tactical`/`blockers`/`tail_payloads`/`tail_reads`/`tail_sync`）全量 docstring 逐条人工语义审阅并抽核实现 | 9 模块 + 59 公开符号 100% 覆盖；P0/P1 空壳或缺失 `0`；禁导 `0`；核实 8 项 P2 观察 | 0 项 P0/P1 阻断问题；8 项 P2 观察登记为 `E6-OBS-03` | `E6-4A`（`@ac168d3`，验审 `5d6b64e`） | `⏳ 待验收` |
| `EV-E6-SEM-L2B` | `E6` / `S4A-AC-10` | `44d0d63` | 纯内存 AST 提取 Layer 2 通道 A 写路由与确认故障 5 文件（`write_params_core`/`write_params_domains`/`write_exec`/`write_confirm`/`write_faults`）全量 docstring 逐条人工语义审阅并抽核实现 | 5 模块 + 49 公开符号 100% 覆盖；P0/P1 空壳或缺失 `0`；禁导 `0`、`HighRiskGrantDTO` `0`；核实 6 项 P2 观察 | 0 项 P0/P1 阻断问题；6 项 P2 观察登记为 `E6-OBS-04` | `E6-4B`（`@ffadb63`，验审 `d5256ae`） | `⏳ 待验收` |
| `EV-E6-SEM-L2C` | `E6` / `S4A-AC-10` | `44d0d63` | 纯内存 AST 提取 Layer 2 通道 B 全部 8 文件（`read_catalog`/`read_params`/`read_payloads`/`read_results`/`read_tools`/`local_map`/`deal_eval_params`/`deal_eval`）全量 docstring 逐条人工语义审阅并抽核实现 | 8 模块 + 33 公开符号（含 3 构造器，补查 38 私有符号）100% 覆盖；P0/P1 空壳或缺失 `0`；直接导入 103 条、禁导 `0`；核实 7 项 P2 观察 | 0 项 P0/P1 阻断问题；7 项 P2 观察登记为 `E6-OBS-05` | `E6-5`（`@97bb36a`，验审 `c3f110d`） | `⏳ 待验收` |
| `EV-E6-HISTORY` | `E6` / `S4A-AC-10` | `44d0d63` | 审计 `M4-Pkg1任务进度.md` 与 `S1`/`S2`/`S3` 专项进度台账，并以 `git cat-file -t` 逐一核验关键设计冻结/编码/复审/结项锚点（`bebfae0`/`8ec5f08`/`2e5a143`/`c35c908`/`a39a3fd`/`beee221`/`da30e4e`/`ee0f488`/`1956ad7`/`ef8af26`/`41a54bf`） | 四阶段闭环完整；关键提交锚点全部解析为真实 `commit`；断链 `0`（P0=0、P1=0） | `Plan`/`S1`/`S2`/`S3` 设计审批 → 编码 → 独立跨模型评审/整改 → `PASS` 全链路完整可追溯 | `E6-6`（`@a8c2b25`，验审 `a5e96db`） | `⏳ 待验收` |
| `EV-E6-H1` | `E6` / `H1` | `44d0d63` | 阶段末逐字复跑冻结版 §4.3 `H1 A`（公共块）、`H1 B`（包级验收守卫）、`H1 C`（候选版守卫），并核查 `data/` 与独立 `civ5-mcp` 进程零残留 | 退出码 `0/0/0`；冻结 SHA-256 精确匹配 `4B38C376…726D54A`；独立 `civ5-mcp|mcp_server` 进程 `0`；受审范围 `??` 为 `0` | `$e0StrictRefreeze` 5 文件、包级验收要求与受审候选版零漂移；`data/` 恒为 263 文件、3,655,475 字节，E6 全程零写入 | `E6-6`（`@a8c2b25`，验审 `a5e96db`） | `⏳ 待验收` |
| `EV-E7-C0` | `E7` / `C0` | `44d0d63` | 同一 `pwsh` 会话 PID `19744` 取证，核对父解释器 `C:\Python314\python.exe` 与项目 `.venv\Scripts\python.exe`、冻结 SHA-256、`data/` 263 文件及独立 MCP 0；仓外 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-E7-20261219-200236\e7_1_summary.json` 哈希 `7994CA7D65084312C3DE4061527A4F51B06D688254A425492F6A04FEE66A7293`，`SHA256SUMS.txt` 哈希 `4890D47C725D82FF12E129F270849C7856F1779DEF4CC51CD781DC932A5DFAEF` | `C0` 退出码 `0`；PID、分支 `ai/s4a-e7`、候选 `44d0d63` 与 `.venv` 自举均一致；`data/` `263→263`，MCP `0→0` | 段首环境、解释器、冻结哈希、数据基线与 MCP 进程均与 E7 锚点一致 | `E7-1` `@c7fac80`，独立验收 `bc28cbe`，证据目录与哈希至少保留至 `V1` 完成交接 | `⏳ 待验收` |
| `EV-E7-MATRIX` | `E7` / `S4A-AC-11` | `44d0d63` | 同一 PID `19744` 会话依次实跑 `C1`/`C2`/`C3+`/`C3-`/`C4`，确认原样 `python` 自动切入 `.venv`，附 E7-1 摘要与校验清单路径和哈希 | `C1=0`（`386.309s`，`3756 passed`）、`C2=0`（`388.047s`，`3756 passed`）、`C3+=0`（`7.330s`，`3 passed`）、`C3-=1`（`7.240s`，零匹配归一化）、`C4=0`（`388.550s`，`3756 passed`）；五命令零警告 | `C1`/`C2`/`C4` 均为 `3756 passed` 且无失败、错误或警告；`C3+`/`C3-` 行为与冻结命令矩阵一致 | `E7-1` `@c7fac80`，独立验收 `bc28cbe`，`e7_1_summary.json` 哈希 `7994CA7D65084312C3DE4061527A4F51B06D688254A425492F6A04FEE66A7293`，`SHA256SUMS.txt` 哈希 `4890D47C725D82FF12E129F270849C7856F1779DEF4CC51CD781DC932A5DFAEF` | `⏳ 待验收` |
| `EV-E7-NODES` | `E7` / `S4A-AC-11` | `44d0d63` | 以 E7-2 独立脚本核对 `C1`/`C2`/`C4` 3756 唯一节点六方向差集、51 文件集合与候选基线差异，并对账新增测试计数 | 六方向差集全部 `0/0`；三次均为 51 文件集合一致；`41a54bf..44d0d63` 纯追加 `30/0` 与 `254/0`；`N_short=3`、`N_ac04=1`、`N_ac11=7`、`N_total=11`，`3745+11=3756` | C1/C2/C4 节点集合完全一致，新增测试只在候选版尾部追加且无删除或运行器差异 | E7-2 `@6f357e0`，独立验收 `1672345`，仓外 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-E7-2-20261219-203549\e7_2_summary.json` 哈希 `6491EA7D07E99E3FB2968142907E61E474E0707EE90BDBF8C8BE308E25CCEDB3`，`SHA256SUMS.txt` 哈希 `61A268603676C529B1344D144A81D45987BEC61F84F193114DE6E3C0196E76C6` | `⏳ 待验收` |
| `EV-E7-FILTER` | `E7` / `S4A-AC-11` | `44d0d63` | 复核 `C3+` 的 `-k "ShortCode"` 实质命中与 `C3-` 零匹配路径，并核对运行器归一化逻辑及阶段 1 静态检查 | `C3+` 执行 `3` 项 `TestShortCodeContractIncremental`，`3753` 项 deselected；`C3-` `3756` 项 deselected 且运行器将 pytest 退出码 `5` 归一化为 `1`；阶段 1 `9/0`，无其他失败 | 过滤正向命中、负向零匹配与 `.venv` 自举均符合冻结要求，非零仅来自预期零匹配归一化 | `E7-2` `@6f357e0`，独立验收 `1672345`，`shortcode-3.txt` 与 E7-2 摘要交叉核验 | `⏳ 待验收` |
| `EV-E7-MOCK` | `E7` / `S4A-AC-11` | `44d0d63` | 复核 `D3-03` `TestRunnerWithRegressionMocked` 的六子进程模拟，逐项核对 6 个脚本顺序、参数、cwd/env 与失败短路路径，确认 `subprocess.run` 替身拦截 | 7 场景全部 `PASSED`，包括六脚本顺序参数、成功汇总、子进程失败后续脚本继续、缺脚本、阶段 1 失败短路、阶段 2 用法错误短路、阶段 2 测试失败仍运行回归并汇总退出码；零真实回归调用 | 模拟回归汇总覆盖顺序、参数、成功、失败、缺脚本、主入口短路与退出码汇总全矩阵 | `E7-2` `@6f357e0`，独立验收 `1672345`，`mock-regression-7.txt` 与 E7-2 摘要交叉核验 | `⏳ 待验收` |
| `EV-E7-H1` | `E7` / `H1` | `44d0d63` | E7-1 同会话复核 `H1 A/B/C`，并在 E7-3 回写后再次执行三段守卫，核查 `data/`、独立 MCP、受审范围与 §六 证据表结构 | E7-1 与回写后复跑均为 `H1 A/B/C` 全通过；`data/` `263→263` 零残留；独立 MCP `0→0`；受审 `??=0`；§六 既有 `64` 行加新增 `6` 行共 `70` 行，证据 ID 零重复 | 冻结 SHA-256 精确匹配 `4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`，回写仅落在获准记录区 | `E7-1` `@c7fac80` / 验审 `bc28cbe`，E7-2 `@6f357e0` / 验审 `1672345`，E7-3 回写后复跑记录 | `⏳ 待验收` |
| `EV-F4-C0` | `F4` / `C0` | `7eda3dc` | 同一 `pwsh` 会话 PID `28752`（2026-12-22 22:15:48–22:35:48 UTC+8）执行 `C0` 环境基线取证 | `rc=0`，`1.060s`；HEAD `7eda3dc`，51 测试文件，`data/` `263→263`，独立 MCP `0→0` | C0 环境、解释器、冻结哈希与数据基线全部符合要求 | `F4-2` `@7b1fb4b`，仓外 `C:\Users\Chen\AppData\Local\Temp\civ5-f4-2-final-1ba5276a-896d-44ba-b2ea-062259da7c82\c0.log`，SHA-256 `1CE1BE9A6D9BF3EBACEEBFE0BC5F098028A1769C84B2E5AECCAC5DCF9BC66BF3` | 独立复跑 `PASS`（`EV-V1-1`），候选因 `F4-1A` 整体 `REJECT` |
| `EV-F4-C1` | `F4` / `C1` | `7eda3dc` | 同一 PID `28752` 会话执行 `python "Civ5AgentBridge\tests\run_m4pkg1_tests.py"` | `rc=0`，`390.018s`，`3806 passed`，AST `12/12`，阶段一 `9/9`，模拟回归 `7/7`，`0 warn` | 全量运行器与静态审计通过，零失败、零警告 | `F4-2` `@7b1fb4b`，仓外 `c1.log`，SHA-256 `B1243A5C7DC32D71B5BEFA119AA028FBED6DB700356506EEC032B57FA1817985` | 独立复跑 `PASS`（`EV-V1-1`），候选因 `F4-1A` 整体 `REJECT` |
| `EV-F4-C2` | `F4` / `C2` | `7eda3dc` | 同一 PID `28752` 会话执行 `python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --strict-all` | `rc=0`，`390.830s`，`3806 passed`，AST `12/12`，阶段一 `9/9`，模拟回归 `7/7`，`0 warn` | 严格全量模式通过，零失败、零警告 | `F4-2` `@7b1fb4b`，仓外 `c2.log`，SHA-256 `271F8AD34F489DF24D70FAA5C3A8906A5C7BC70586423B36ADC466BD3CE0EF53` | 独立复跑 `PASS`（`EV-V1-1`），候选因 `F4-1A` 整体 `REJECT` |
| `EV-F4-C3` | `F4` / `C3+`、`C3-` | `7eda3dc` | 同一 PID `28752` 会话依次执行 `C3+`（`-k "ShortCode"`）与 `C3-`（`--filter "__nonexistent_case_should_fail__"`） | `C3+ rc=0`（`7.301s`，`3 passed / 3803 deselected`）；`C3- rc=1`（`7.263s`，`3806 deselected`，pytest `5→1`） | 过滤正向命中与负向零匹配退出码归一化均符合要求 | `F4-2` `@7b1fb4b`，仓外 `c3_pos.log`（`14A2775063143FFD460B8619D0135B37C75FE97EC4230144E7DEB8EFD85FFC6A`）、`c3_neg.log`（`2337ADA9BC20451F5FFE49471E21779AC0ECEFAAEA4B63C1FF1D24486CEA6C00`） | 独立复跑 `PASS`（`EV-V1-1`），候选因 `F4-1A` 整体 `REJECT` |
| `EV-F4-C4` | `F4` / `C4` | `7eda3dc` | 同一 PID `28752` 会话执行 `& "Civ5AgentBridge\.venv\Scripts\pytest.exe" -v -W error "Civ5AgentBridge\tests\m4\game_adapter"` | `rc=0`，`402.861s`，`3806 passed`，`0 warn`，模拟回归 `7/7` | 原生 pytest 零警告全量通过 | `F4-2` `@7b1fb4b`，仓外 `c4.log`，SHA-256 `ED0991E3C7D51B055D39EEB2687F5B90F1C3A3695A870DC9AAC66020CA31944C` | 独立复跑 `PASS`（`EV-V1-1`），候选因 `F4-1A` 整体 `REJECT` |
| `EV-F4-DIFF6` | `F4` / `S4A-AC-11` | `7eda3dc` | 对账 `C1`/`C2`/`C4` 唯一节点（`3806 = 3756 + 50`）与 `51` 文件六方向集合差集 | `rc=0`，执行节点、PASSED 节点与 51 文件六方向差集全为 `0` | C1/C2/C4 节点与文件集合严格零差集 | `F4-2` `@7b1fb4b`，仓外 `diff6.log`，SHA-256 `A5AE4E0B1D09C317480A8121B044FEF3AB8DF3E1E50AFB1BAFE37971622ED0D7` | 独立复跑 `PASS`（`EV-V1-1`），候选因 `F4-1A` 整体 `REJECT` |
| `EV-F4-H1` | `F4` / `H1` | `7eda3dc` | 同会话执行 `H1 A/B/C` 与 `Post` 环境洁净核验，并在 `F4-3` 回写后再次复跑完整 `H1 A/B/C` | `H1 A/B/C` 与 `Post` 全部 `rc=0`；冻结 SHA-256 精确匹配 `4B38C376…726D54A`；`data/` `263→263`；独立 MCP `0→0`；`??=0` | 候审基线与冻结文档零漂移，环境洁净，回写仅落获准区 | `F4-2` `@7b1fb4b`，仓外 `h1.log`（`47011A3D9AAF5C788B508925CB7405FC9D15077B5B82106150E1E7BE226720A9`）、`post.log`（`8C2EA9C306E1F09A8B35971117E736883989E9C613A90FD6BD1FF5F442C9DA27`）、`SHA256.txt`（`4BCD3B3159D235F6AAC3C0A2CA341A54959D216180B9A262282F8113E4F20573`） | 独立复跑 `PASS`（`EV-V1-1`），候选因 `F4-1A` 整体 `REJECT` |
| `EV-V1-1` | `V1` / AC-11/12 | `7eda3dc` | 同一 pwsh PID `24664`，`C0→C1→C2→C3+→C3-→C4`，模拟回归及 `H1 A/B/C` | `0/0/0/0/1/0`，模拟 7 项，H1 `0/0/0` | 51 文件、3806 节点六方向零差集，正筛 3 项，负筛零匹配由 5 归一为 1 | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-V1-20261223\V1-1\v1_1_summary.json`，SHA-256 `A5986D4BA997A31DC369A53F6F71162F00465DAE201A0F12D230008365AAAFDD` | `PASS`（命令） |
| `EV-V1-2` | `V1` / AC-01~06、11/12 | `7eda3dc` | 逐条审计 `D3-01/02`、`F1`，模拟根身份不可得 | 6 项 `PASS`，1 个反例 | 空集退出检查未抛异常，见 `V1-BLOCK-01` | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-V1-20261223\V1-2\v1_2_summary.json`，SHA-256 `018AA4EAC943CABF5C45C33D07B8185E5BF65CC0C77250A1F3E7C34C5C2A9FEB`，同目录 `guard_case.json` `B13B3D31A2DCB6C74AA3B739700DE4202C9AAE39EA696F8238DFDC6EEABB53CF` | `AC-01~06` `PASS`，`F4-1A` `REJECT` |
| `EV-V1-3` | `V1` / AC-07~09 | `7eda3dc` | `python -m pytest -p no:cacheprovider -v -W error` 定向复跑，逐段复核 `F2/F3` | `rc=0`，1313 项 | 通道 A/B 与两项授权差异均符合要求 | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-V1-20261223\V1-3\v1_3_summary.json`，SHA-256 `926E87A8953FE0DDF3568B5E5AA7F5BA96569F0960C5C74035A6892E7ADDAA70` | `PASS` |
| `EV-V1-4` | `V1` / AC-10~12、13 前置 | `7eda3dc` | AST 与历史审阅、D3 全量审计、H1 和综合裁定 | 10 项 `PASS`、2 项 `REJECT`，H1 `0/0/0` | 唯一阻断为 `F4-1A`，禁入 `Z1` | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-V1-20261223\V1-4\verdict.json`，SHA-256 `78FEE1B4BFE49B0F3D70BD6B952798BF7ED6DDD758C40C6074AF52D4E0FD99B3`，同目录 `d3_audit.json` `7CDD72FA3921AE61BB2EE51C2227AEA080C893173B29D3F9743F8278E8C20356`、`h1.json` `B62FC8259CFF9E5FF6954F66516C165B86BD422FCC00F8D43B0207DE4B722C5E` | `REJECT` |
| `EV-V1-5` | `V1` / AC-12 | `7eda3dc` | 登记后按 §4.3 执行 `H1 A/B/C`，核查获准区和证据列数 | `0/0/0`，独立 MCP 0，`data/` 零写入 | 冻结锚点无漂移，原始日志见同目录 `h1_a.log`、`h1_b.log`、`h1_c.log` 与 `SHA256SUMS.txt` | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-V1-20261223\V1-5\v1_5_check.json`，SHA-256 `BDE1A45B5D3167D35E56D3A04F6FF90630E5CC49420A79390AE88E3C734FE329` | 守卫 `PASS`，候选 `REJECT` |
| `EV-R1-1` | `R1-1` / AC-03、05、11、12 | `fe8d791` | pytest 定向测试与 `--collect-only` | `61 passed`，收集 `3814` 项 | `f128899` 修复及追加 8 项反例，`fe8d791` 验审 `PASS` | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-R1-20261223\R1-1` 下 `target.log` SHA-256 `81AC627C561C55FEC9C67E9F6BE93099CFE17F46B6F5941F23F7921917C7F1D7`、`collect.log` SHA-256 `49FA1EFD61678FF18DFFDB6100ABA895DCC3BFF3B167D8ECB0BAF0564A1CD15C`（原目录无摘要及清单） | `PASS` |
| `EV-R1-2` | `R1-2` / E1~E6、AC-12 | `fe8d791` | pytest 全部 15 份守卫调用方回归、收集、AST 与 `H1 A/B/C` | `478 passed`，AST `12/12`，中文注释模块 `33/33`、公开符号 `222/222`，`3814` 项 / `51` 文件，H1 `0/0/0` | `5b792f8` / `b6c5e4b` `PASS`，源码与运行器零差异，`data/` 263 文件零写入，独立 MCP 0 | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-R1-20261223\R1-2` 下 `r1_2_summary.json` SHA-256 `00204C9017511A1117396FBC7A72EEDA4FC832129A6B414FB644E28731AC5B79`、`SHA256SUMS.txt` SHA-256 `24DE69AAE24124983144B9434DB2F51CF580A5233385EB3DC795998375D1192D` | `PASS` |
| `EV-R1-3A` | `R1-3A` / E7、AC-11~13 前置 | `fe8d791` | `pwsh` PID `30872`，`C0 → C1 → C2 → C3+ → C3- → C4 → H1 A/B/C` | 依次 `0/0/0/0/1/0/0/0/0`。C1/C2/C4 各 `3814 passed` / 51 文件，六方向零差集。C3+ `3 passed`，C3- 零匹配 `5→1` | `f040057` / `5140ae8` `PASS`，零警告，`data/` 263 文件零写入，独立 MCP 0 | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-R1-20261223\R1-3A` 下 `r1_3a_summary.json` SHA-256 `BFCE8AF5438E6BA10E26652C5B7B6F90F5128848227B0F36E7DF28C74EE73F0B`、`SHA256SUMS.txt` SHA-256 `C138411D107E4383430A75803316F3F3ACD6E8A652EA82533550E722492ECE41` | `PASS` |
| `EV-V1R-4` | `R1-4` / `V1` / AC-01~12 全量重跑及 AC-13 前置取证 | `fe8d791` | 独立 V1 单会话 PID `34540`，按五命令矩阵完成 `C0 → C1 → C2 → C3+ → C3- → C4`，并执行 `H1 A/B/C` | 退出码依次 `0/0/0/0/1/0`。C1/C2/C4 各 `3814 passed`，51 文件，六方向零差集；C3+ `3 passed`；C3- 零匹配 `5→1`；H1 `0/0/0` | `e46a4c0` / `13ec999` `PASS`，零警告，逐条裁定见 `EV-V1R-5`，`data/` 263 文件零写入，独立 MCP 0 | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-R1-20261223\R1-4`；`r1_4_summary.json` SHA-256 `5E960D2D8D54AD0D48755A53CA402F4117A3302D1DA880FF43342D750DCF2813`；`SHA256SUMS.txt` SHA-256 `79593481DF03B75B98A11E6D0186B767827A83E6C33B7D88094E9B1422524155` | `PASS` |
| `EV-V1R-5` | `R1-5` / `V1` / AC-01~12 与 AC-13 前置 | `fe8d791` | `R1-5` 整改执行与异构复验，14 项进程守卫探针、8 项 L0/L1 防历史掩盖探针及后置 `H1 A/B/C` | `PASS`；`S4A-AC-01~12` 全 `PASS`，`AC-13` 前置满足；14/14、8/8 全绿；H1 `0/0/0` | `119aca7` / `eb6001e` `REJECT`，补齐证据后 `4e6f1fb` / `d2aacf1` `PASS`；`P1-CR-03` 保持未解决，未代签 `AC-13`、`Z1` 或包级 `AC-12` | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-R1-20261223\R1-5`；`r1_5_verdict.json` SHA-256 `D4F03CF20969411F376051332D035E05B5209CCEC2838CE332B1062ECEB4C6DA`；`r1_5_remediation_audit.json` SHA-256 `EC68990CDE44643A66872C0819F9ABAFB1580BED52A675E8C9F88288CC5B0F30`；`SHA256SUMS.txt` SHA-256 `FEE0BAB8EE96443D5ECF54F10ED3EF49BAB599787B93AA365527DF7214D17718` | `PASS` |
| `EV-Z1-PRE` | `Z1-1` / `S4A-AC-13` 前置 | `fe8d791` | `C0.2`、`H1 A/B/C` 回写前取证与前置锚点封存 | `0/0/0`，`data/` 基线 263 文件，独立 MCP 0 | 初始执行提交 `7733e73` 的守卫与证据锚点已锁定 | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-Z1-20261223\Z1-1` 下 `pre_capture_anchor.json` SHA-256 `4416C9D8A84A245340E99F69922CC1F499546737E210B722B080BE919FACD2BE`、`SHA256SUMS.txt` SHA-256 `07A05067CF0248EA8B14912F8788655B96B9940B9ABBF207911735383068F4F7` | `PASS` |
| `EV-Z1-WB` | `Z1-1` / `S4A-D5` 包级回写 | `fe8d791` | 包级验收要求与任务进度按各自基线核验，校验回写与清单完备性 | 包级 11 项授权状态回写，`AC-12` 零改动，`P9` 通过 | 执行提交 `9e03851`，验收签结 `d5ad535` | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-Z1-20261223\Z1-1` 下 `z1_1_writeback_audit.json` SHA-256 `CD8B91588C1BC530DFAE98831EEDA4BE46A75C74DC1D39D0B124C8A563DC1C2A`、`SHA256SUMS.txt` SHA-256 `07A05067CF0248EA8B14912F8788655B96B9940B9ABBF207911735383068F4F7` | `PASS` |
| `EV-Z1-H1Z` | `Z1-2` / `S4A-AC-01~13` 终审 | `fe8d791` | 提交后干净工作区执行 `H1 A + H1Z`、`P1`～`P9` | `H1 A / H1Z` 退出码 `0/0`，三份文档净增删行三方一致 | 专项 13 条最终签结，证据提交追溯见 `Session 12` | `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-Z1-20261223\Z1-2` 下 `h1_a.log/.exit`、`h1z.log/.exit`、`z1_2_h1z_audit.json` 与 `SHA256SUMS.txt` | `PASS` |

---

## 七、 各会话交接日志窗口区（Session Log）

### 7.1 会话交接总表

| 会话窗口 | 日期 | 认领阶段 | 候审 / 基准 SHA | 阶段结论 | 下一推荐接力阶段 |
| :---: | :---: | :---: | :---: | :--- | :---: |
| `Session 0` | 2026-12-18 | `Plan` | `$s4aBase = 41a54bf` | 候审稿编制完成，待独立复审 `PASS` 与用户书面批准冻结 | `Plan` 复审冻结 → `E1` |
| `Session 1` | 2026-12-18 | `E1` | `$s4aCand = 44d0d63` | `E1` 取证、自测、受控差异登记与首次冻结完成；H1 三段守卫通过 | `E2` |
| `Session 2` | 2026-12-19 | `E2` | `$s4aCand = 44d0d63` | `E2` Layer 0 专项核验（`S4A-AC-03`/`S4A-AC-04`）自测通过，7 项 `EV-E2-*` 已登记，H1 三段守卫通过 | `E3` |
| `Session 3` | 2026-12-19 | `E3` | `$s4aCand = 44d0d63` | `E3` Layer 1 专项核验（`S4A-AC-05`/`S4A-AC-06`）自测通过，12 项 `EV-E3-*` 与 2 项非阻断 P2 观察已登记，H1 三段守卫通过 | `E4` |
| `Session 4` | 2026-12-19 | `E4` | `$s4aCand = 44d0d63` | `E4` Layer 2 通道 A 专项核验（`S4A-AC-07`/`S4A-AC-08`）自测通过，19 项 `EV-E4-*` 与 2 项独立探针（P1/P2）已登记，H1 三段守卫通过 | `E5` |
| `Session 5` | 2026-12-19 | `E5` | `$s4aCand = 44d0d63` | `E5` Layer 2 通道 B 只读隔离专项核验（`S4A-AC-09`）自测通过，10 项 `EV-E5-*` 与 2 项独立探针（P1/P2）已登记，H1 三段守卫通过 | `E6` |
| `Session 6` | 2026-12-19 | `E6` | `$s4aCand = 44d0d63` | `E6` 中文注释规范与历史评审闭环审计（`S4A-AC-10`）自测通过，33 文件 100% AST 覆盖与全量语义审阅零 P0/P1、四阶段评审闭环零断链，10 项 `EV-E6-*` 与 5 组（28 项）P2 非阻断问题单已登记，H1 三段守卫通过 | `E7` |
| `Session 7` | 2026-12-19 | `E7` | `$s4aCand = 44d0d63` | `E7` 五命令同会话总跑、独立节点与回归模拟核验通过，6 项 `EV-E7-*` 已登记，候审包锁定交接 `V1` | `V1` |

---

### 交接窗口 `Session 0` — 2026-12-18（`Plan`：`M4-Pkg1-S4A` 指导性计划与验收要求候审稿编制）
* **认领阶段**：`Plan`（编制 [`M4-Pkg1-S4A任务进度.md`](M4-Pkg1-S4A任务进度.md) 与 [`M4-Pkg1-S4A验收要求.md`](M4-Pkg1-S4A验收要求.md) 候审稿）
* **锚定基线与特批清单（40 位完整 SHA）**：
  * `$s4aBase`（S3 结项基线）：`41a54bf49e13302acb56f773f04b319aae61d7af`（`41a54bf`）
  * `$e0`（S2-E0 再冻结基线）：`beee221774cdb4ee64fe922a2c7eb39eca65ab66`（`beee221`）
  * `$planBase`（Plan 历史起始基线）：`8ec5f084fc40b884898d559258fe5d430f49cb41`（`8ec5f08`）
  * `P1-CR-02`（白名单内，改 `src/civ5_agent_console/orchestrator/game_adapter/protocol.py`，不冲突）：`2d1c52d501553c88e63ba504456da89c1c953eea`（`2d1c52d`）
  * `P1-CR-03`（双重冲突，改封版 `src/civ5_agent_console/mcp_server/_mock_v2_diplo.py` 与白名单外 `tests/m2/test_m2v2_wpd_diplomacy.py`）：`eb0386f51931fc4d962b3fa69c21c41da82c8fe3`（`eb0386f`）
  * 历史基线计数：`3745` 项测试、`51` 个测试文件（位于 `tests/m4/game_adapter/` 下）
  * `$s4aCand`：`⏳ 待 E1 冻结填写`
* **已完成事项**：
  1. 完整落实用户已拍板锁定的 5 项决策（`S4A-D1` ~ `S4A-D5`）与 12 条禁忌项原文；
  2. 建立 `Plan` + `E1` ~ `E7` + `V1` + `Z1` 10 阶段分解与 `S4A-AC-01` ~ `S4A-AC-13` 唯一主责映射，Mermaid 拓扑箭头与阶段追踪表硬前置 100% 一一对应；
  3. 完整固化候选版范围、文档分级写权限、`C0` ~ `C4`（逐字沿用包级 §三原文）与 `H1` / `H1Z` 只读守卫命令块（含受审范围禁止 `??` 未跟踪拦截及三文档各自比较基线审查口径）；
  4. 明确包级 `M4-Pkg1验收要求.md` §四 12 条固定回写目标、过渡态声明、`AC-12` 不代签红线与 `P1-CR-03` 作为 `S4-B` 硬前置的双重冲突说明义务。
* **本会话新增文件清单（严格遵守两文件白名单，其余文件零改动）**：
  * `[NEW]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S4A任务进度.md`
  * `[NEW]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S4A验收要求.md`
* **冻结前置门禁与交接给下一阶段（`E1`）的接力起手指令**：
  1. **冻结前置**：两份候审稿须先经独立复审 `PASS` 并获用户书面批准冻结，随后在状态总览卡登记 `M4-Pkg1-S4A验收要求.md` 的冻结版本号与整文件 `SHA-256`，自此 `M4-Pkg1-S4A验收要求.md` 整文件永久冻结；
  2. **`E1` 起手指令（待 `Plan` 冻结后启动）**：
     * 只读核对本文档状态总览卡、§一~§四与冻结版 [`M4-Pkg1-S4A验收要求.md`](M4-Pkg1-S4A验收要求.md)（重点 `S4A-AC-01`、`S4A-AC-02`、§四 `C0` 与 `H1`、§五 `S4A-D3` 红线）；
     * 在工作区根目录 PowerShell 中执行 `C0` 环境取证，记录父进程 `python` 与 `.venv\Scripts\python.exe` 的 `sys.executable`/`sys.prefix`、仓库状态、`data/` 基线清单、MCP 进程身份与冻结文件 `SHA-256`；
     * 对账 `tests/m4/game_adapter/` 全部 `51` 个测试文件与 `3745` 项历史基线；按 `S4A-D1`/`S4A-D3` 严格在预授权范围内完成 3 项最小补证（严守 6 项绝对禁止，并在 §五 表 5.2 逐项登记变更与新增节点数 `N > 0`）；
     * 完成 `S4A-AC-01` 与 `S4A-AC-02` 全部核验，整理 `P1-CR-02`/`P1-CR-03` 审计清单，执行 `H1` 公共块与包级验收守卫，提交并首次冻结 `$s4aCand` 完整 40 位 SHA 写入本文档状态总览卡、§六证据索引与 §七交接窗口，交接至 `E2`。

### 交接窗口 `Session 0b` — 2026-12-18（`Plan` 冻结补登与 `E1` 前置裁定）
* **认领阶段**：`Plan` 冻结补登与 `E1` 启动前置裁定。
* **专项验收文档冻结锚点**：`M4-Pkg1-S4A验收要求.md` 已按 `v1.0` 正式冻结，冻结提交 `9c1b020a2bc7d6e0058a69ef81453832584dd15d`（`9c1b020`），内容基准 `de9134b`，整文件 `SHA-256` 为 `4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。用户书面批准将磁盘文件恢复为冻结 Git 对象的原始 LF 字节，以消除 Windows `autocrlf` 对 `Get-FileHash` 的影响；Git 对象、正文与守卫零改动。
* **用户书面裁定——新增测试计数口径**：分别登记 `N_total = N_short + N_ac04 + N_ac11`；全量测试按 `3745 + N_total` 对账；`C3+`（`-k "ShortCode"`）按实质短码契约节点 `>= N_short > 0` 对账。保持 `M4-Pkg1-S4A验收要求.md` 冻结正文零改动，严禁给无关测试添加 `ShortCode` 命名凑数。
* **交接至 `E1`**：依冻结版验收要求执行基线取证与三项预授权补证，按上述口径分别记录 `N_short`、`N_ac04`、`N_ac11` 与 `N_total`。

### 交接窗口 `Session 1` — 2026-12-18（`E1`：基线取证、预授权补证、`AC-01~02` 与首次冻结）
* **认领阶段与冻结候选版**：`E1` 已完成，`$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`；`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。
* **完成事项与新增计数**：完成 C0 环境取证、`S4A-AC-01`/`S4A-AC-02` 自测及 H1；三项预授权差异已登记 §五表 5.2 并有独立双审 `PASS`。新增测试为 `N_short = 3`、`N_ac04 = 1`、`N_ac11 = 7`、`N_total = 11`，总测试数 `3745 + 11 = 3756`，51 个测试文件零增删改名。
* **守卫与状态边界**：H1 公共块、包级验收守卫、候选版守卫均通过。`S4A-AC-01`/`S4A-AC-02` 仅登记 E 阶段自测通过，V1 独立判定与 Z1 最终签结仍待验收。`P1-CR-03` 保持未解决，作为 `S4-B` 启动前用户书面裁定硬前置；`S4-B`、`S5` 与包级 `AC-12` 均未签结。
* **下一阶段 `E2` 起手指令**：
  1. 只读核对本文档状态总览卡、§一~§四、§五既有受控差异与 §六证据索引，以及冻结版 [`M4-Pkg1-S4A验收要求.md`](M4-Pkg1-S4A验收要求.md) 中 `S4A-AC-03`、`S4A-AC-04`、对应命令与验收要求；不得修改候选版受审文件或冻结锚点。
  2. 以 `$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2` 为固定基线，执行 `C0` 并复核 H1 公共块与包级验收守卫；启动 Layer 0 双传输单协程 Owner Task、并发串行、跨 Task 幂等关闭、关闭后快速失败及零孤儿核验。
  3. 按 `S4A-AC-04` 核验正常 DTO 与四类受控业务门控态（含第四类 3 项真实合法样本）、业务自愈/基础设施故障分层及凭证脱敏；使用 `D3-02` 新增样本核对无外交中断 DTO 的透传，不扩大授权差异范围。
  4. 记录 `EV-E2-*` 证据并更新本文档获准记录区；独立完成后再交接至 `E3`。保持 `P1-CR-03` 未解决，且不得提前签结包级 `AC-12`。

### 交接窗口 `Session 2` — 2026-12-19（`E2`：Layer 0 协议与生命周期专项核验）

* **认领阶段与冻结锚点**为 `E2`，`$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`，`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。
* **核验与双审记录**如下。
  1. `E2-1`（`@c412b56`，`397dbbe` / `0de85e9` 双审 `PASS`）完成 `C0`、冻结哈希与 H1 复核及 25 项生命周期和跨层辅助测试。
  2. `E2-2`（`@1f2771d`，`ba86d17` / `00ab6d1` 双审 `PASS`）完成 29 项集成测试及真实双传输并发探针，证实单 Owner Task 严格串行、关闭后快速失败及零孤儿进程。
  3. `E2-3`（`@2ca19f0`，`f332fc4` / `b605b8d` 双审 `PASS`）完成 324 项协议测试、`D3-02` 差异复核与两项非空嵌套 DTO 探针，覆盖四类受控业务门控态。
  4. `E2-4`（`@befde85`，`ec67a78` / `e85a699` 双审 `PASS`）完成故障分层与脱敏核验（定向 119 项，双审全量复跑 401 项），阶段末 H1 A/B/C 均通过。
* **签收与交接边界**。`S4A-AC-03`、`S4A-AC-04` 已登记 E 阶段自测通过，V1 独立判定与 Z1 最终签结均待验收。状态总览卡按 E2 保守写权限保持原样。`P1-CR-03` 保持未解决，须在 `S4-B` 启动前取得用户书面裁定。`S4-B`、`S5` 与包级 `AC-12` 均未签结。
* **冻结文件换行核对**。Windows `core.autocrlf=true` 曾在切分支等操作时将 `M4-Pkg1-S4A验收要求.md` 的磁盘副本转为 CRLF。已按 `Session 0b` 的既有批准维持冻结 Git 对象原始 LF 字节。后续阶段在切分支后及 H1 检查时持续核对磁盘 SHA-256。
* **下一阶段 `E3` 起手指令**。

  1. 认领 Layer 1 短码与视觉渲染专项核验（`S4A-AC-05`、`S4A-AC-06`）。只读对照 §一锁定决策、§二表 2.2、§五表 5.2（重点 `D3-01`）、本交接窗口，以及冻结版 [M4-Pkg1-S4A验收要求.md](M4-Pkg1-S4A验收要求.md) 对应两项条款。
  2. 沿用本窗口的 `$s4aCand` 与 `$s4aFrozenSha256`。从工作区根目录按冻结版 §4.1 执行 `C0`，记录解释器身份、仓库状态、`data/` 基线、MCP 进程和磁盘文档 SHA-256，再按 §4.3 执行 H1 A/B/C。
  3. 使用项目 `.venv`，以 `pytest -p no:cacheprovider -v -W error` 核验 `S4A-AC-05`。对照五类短码、六种城邦前缀、升级箭头、未知人口 `(?)`、五类非法 `entity_id`、双向解析与类型过滤、同局粘性和跨局重置、迷雾及未遇文明保密、旧整数资产拒绝及原件哈希，逐项登记 `D3-01` 的 3 项 `ShortCode` 契约节点与覆盖归属。
  4. 核验 `S4A-AC-06`，记录分页轨迹（每页 `<=400` 且全量无遗漏）、双视口 PNG 魔数及解码尺寸、8 类叠加层与 `E/SE/SW` 三边河流、零全局 HUD 和迷雾遮罩反例、`MediaAssetStorePort.put_png` 落盘及 `ImageRefDTO` 回执、对外 DTO 零 PNG/Base64 和 `survival_snapshot` 对账。落盘探针使用隔离的临时目录。
  5. 阶段末复跑 H1 A/B/C，核对 `data/` 与 MCP 进程基线和受审范围 `??`。在进度文档获准记录区登记 `EV-E3-*`、E 阶段自测状态及 `E4` 交接，V1/Z1 保持待验收。候选版与冻结文件继续按既有授权边界保护。

### 交接窗口 `Session 3` — 2026-12-19（`E3`：Layer 1 短码与视觉渲染专项核验）

* **认领阶段与冻结锚点**：`E3`，`$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`，`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。
* **前置基线解阻说明（`E3-BLOCK-01`）**：启动时 `main`（`@19b9f90`）因合并带入了 `a6fc638` 的无关文档 `docs/M4/docs/M4-S1工作计划.md`，会触发冻结守卫 `H1 C` 退出码 `1`。为严格遵守冻结守卫且不改动原分支或其他任务文档，本会话基于已验通过的 E2 结项点 `feat/m4-langgraph`（`@6426ef9`）建立临时分支 `ai/s4a-e3`（`[plan:E3-0]` `@38b16e7`），使 `H1 A/B/C` 原文全绿。**后续 `E4` ~ `Z1` 在 `H1Z` 结项前须继续基于 `feat/m4-langgraph` / 前序 S4-A 结项链切出临时分支，勿从含 `M4-S1工作计划.md` 的 `main` 分叉。**
* **核验与双审记录**（共定向实跑 `458` 个不同 pytest 节点 + `2` 项历史退雾补充节点，外加 `4` 项独立探针，全部 0 failed / 0 skipped / 0 warnings）：
  1. `E3-1`（`@ef93cbd`，双审 `8bee90b` / `d196c32` `PASS`）：完成 `C0`、`H1 A/B/C`、`S4A-AC-05` 短码核心（88 passed）、`-k "ShortCode"`（3 passed）、`D3-01`（`639cb64` 单文件纯尾部追加 `87+/0-`、`N_short = 3`、`3745` 基线与 51 文件口径零变更）与 5 类非法输入/5 行索引/真实 `int` 反解内存探针。
  2. `E3-2`（`@b7ab197`，双审 `9b1074a` / `71e59a5` `PASS`）：完成迷雾与未遇文明保密（52 passed + 2 项历史短码退雾再现补充节点）、真实旧整数 `.meta.json` 拒绝（1 passed）及 P1 隔离临时目录哈希探针（`MediaAssetNotFoundError`、`reason=meta_file_corrupted`、`__cause__=ValidationError`、`TREE_DIFF=0`）。
  3. `E3-3`（`@9ac998b`，双审 `a3c5f64` / `ff7a821` `PASS`）：完成大地图分页/异常页零部分发布/局部刷新/`wrap_x` 原子窗口与跨局重置（45 passed）及 P2 探针（`40×21` 地图 400/401/801 格逐页轨迹 `[400]` / `[400,1]` / `[400,400,1]`、`DIFF=0`、`only_visible=False`）。
  4. `E3-4`（`@01f96a2`，双审 `c75d444` / `3a42024` `PASS`）：完成纯内存渲染与图例（153 passed）及 7 经济字段零 HUD 反例（7 passed），逐名核对全部 8 类 `TacticalOverlayEnum` 与 24 反例、`E/SE/SW` 三边河流、双视口 `993×719`/`801×641` 零文件打开、迷雾隐藏单位双态（含可见正对照）与路径遮罩 4 态。
  5. `E3-5`（`@d5c12d0`，双审 `c4fb2db` / `99e15fd` `PASS`）：完成构造期注入 `MediaAssetStorePort.put_png` 落盘、不可变副本隔离、零 PNG/Base64、标量摘要与 `survival_snapshot`（50+40+18=108 passed）及 P3 双视口探针；另登记跨包 `M4-Pkg4` 非阻断 P2 观察 `E3-OBS-01`。
  6. `E3-6`（`@fbc3e14`，双审 `6f76d31` / `cdf96b4` `PASS`）：完成真 MOCK `read_only=True` stdio 端到端闭环（4 passed：payload 扫描、Turn45 开关迷雾双态、Turn2 7 页与接缝刷新，自然退出码 0 零孤儿）及阶段末完整 `H1 A/B/C` 守卫全绿；另登记并发冷启动 15s 进程树回收环境抖动观察 `E3-OBS-02`。
* **签收与交接边界**：`S4A-AC-05`、`S4A-AC-06` 仅登记 E 阶段自测 `✅ 通过`，`V1` 独立判定与 `Z1` 最终签结均保持 `⏳ 待验收`；§五 表 5.2 `D3-01` 不代签 `V1`。状态总览卡按 E2/E3 保守写权限保持原样。`P1-CR-03` 保持未解决，须在 `S4-B` 启动前取得用户书面裁定；`S4-B`、`S5` 与包级 `AC-12` 均未签结；遵循 `S4A-D4` 不强制约束 `V1` 内部调度形式。
* **下一阶段 `E4` 起手指令**：
  1. 认领 Layer 2 通道 A 全链路专项核验（`S4A-AC-07`、`S4A-AC-08`）。只读对照 §一锁定决策（重点 `S4A-D2` 跨层分流与 13 类/26 路/8 域统一口径）、§二表 2.2、§三 12 条禁忌项、本交接窗口，以及冻结版 [`M4-Pkg1-S4A验收要求.md`](M4-Pkg1-S4A验收要求.md) 对应两项条款。
  2. 从 `feat/m4-langgraph` / 本阶段结项链切出临时分支（避免混入 `main` 上无关文档触发 `H1 C`），沿用 `$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2` 与 `$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`，切分支后立即核对冻结文件磁盘 SHA-256（防 Windows `autocrlf` 漂移），从工作区根目录执行 `C0` 与 `H1 A/B/C`。
  3. 使用项目 `.venv` 以 `pytest -p no:cacheprovider -v -W error` 核验 `S4A-AC-07`：真 MOCK 态势同步、战术候选与 0/1/16/17 路径边界、24 类阻塞与占领、`END_TURN` 两步确认与四态收敛（含由 `S4A-D2` 归属 `S4A-AC-07` 的 `WAIT_HEARTBEAT_TIMEOUT`）、以及临时快照与切换零污染。
  4. 核验 `S4A-AC-08`：**13 类 `AtomicCommandCategoryEnum` 原子写指令 / 26 个动作路由入口 / 8 类 M2 高危域写确认**（逐入口对账 `CORE_WRITE_ROUTES` 12 + `DOMAIN_WRITE_ROUTES` 14 = 26）、零授权耦合、自动核销一次、前拒无副作用、首发故障 `confirmation_sent=False`、二发起任何故障 `confirmation_sent=True`（重点含由 `AC-04` 迁入的 `ActionExecutionResultDTO(executed=True, timed_out=True)` 结算不明故障 `GameAdapterFaultError`）、以及二次确认后严禁自动重放。
  5. 阶段末复跑完整 `H1 A/B/C`，核对 `data/`、独立 `civ5-mcp` 进程与受审范围 `??`。仅在本文档获准记录区登记 `EV-E4-*`、E 阶段自测状态及 `E5` 交接，V1/Z1 保持 `⏳ 待验收`，候选版与冻结锚点继续零改动。

### 交接窗口 `Session 4` — 2026-12-19（`E4`：Layer 2 通道 A 全链路专项核验）

* **认领阶段与冻结锚点**：`E4`，`$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`，`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。本会话基于前序 `E3` 结项分支 `ai/s4a-e3`（`@aa959a9`）切出临时分支 `ai/s4a-e4`（`[plan:E4-0]` `@423d730`），避开 `main` 上无关文档，全程冻结文档与受审文件零漂移。
* **核验与双审记录**（覆盖 `29` 个通道 A 主要测试文件共 `1,916` 个不重复 pytest 节点，外加 P1 纯内存路由/AST 探针与 P2 真实 `ActionExecutionResultDTO` 二发超时探针，全部 0 failed / 0 skipped / 0 warnings，双审均 0xP0/0xP1/0xP2）：
  1. `E4-1`（`@a40fc5d`，双审 `725c8c2` / `6992349` `PASS`）：完成段首 `C0`、`H1 A/B/C`（退出码 `0/0/0`）及 `AC-07⑤` 快照/同步基础 7 组 191 节点（含 Windows 8.3 短路径节点实跑通过），真 MOCK 双传输公开保存/加载、同回合与跨局切换、旧实体/旧图失效与默认 `data/snapshots/` 零污染全通过。
  2. `E4-2`（`@6d730f7`，双审 `a6f6586`（异议复核闭环） / `7e5a085` `PASS`）：完成 `AC-07①②③` 5 组 365 节点（`tactical` 103、`blockers` 118、`t1_public_queries` 74、`t1_e2_redaction` 68、`e2_integration` 2），实证真 MOCK 同步 4 项一致、短码/整数双轨与路径 0/1/16/17 边界、24 类阻塞 + 待决占领逐样本零清障写入。
  3. `E4-3`（`@9b106a3`，双审 `03f6ade` / `3257af1` `PASS`）：完成 `AC-07④` 载荷与尾读边界 3 组 328 节点（`tail_payloads` 126+83=209、`tail_reads` 119），实证外交非空 `DiploPromptContextDTO`、阻塞补扫、原始类型/序号校验、`interrupt_on_diplo_prompt=True` 与传输故障保留 `confirmation_sent` 语义。
  4. `E4-4`（`@5ff450f`，双审 `4fb706d` / `768e399` `PASS`）：完成 `AC-07④` `END_TURN` 两步确认与四态收敛 4 组 123 节点（`tail_sync` 52、`t1_public_tail` 59、`e5_integration` 6、`t2_write_tail` 6），逐态标明真进程/离线来源（含离线受控时钟 `WAIT_HEARTBEAT_TIMEOUT` 承接 `S4A-D2`）及零重复结束回合。
  5. `E4-5`（`@f205083`，双审 `0865303` / `2bb0233` `PASS`）：完成 `AC-08①③` 3 组 350 节点（`write_params_core` 137、`write_params_domains` 112、`t1_public_write_routes` 101）及 P1 纯内存路由与 AST 零授权耦合探针，精确对账 **13 类 `AtomicCommandCategoryEnum` / 26 路（12+14，`_CONTRACTS` 键集一致） / 8 类 M2 高危域**、全包 32 模块零 `HighRiskGrantDTO` 及四类前拒三假零下行。
  6. `E4-6`（`@626ddd7`，双审 `a2b7020` / `aeb1932` `PASS`）：完成 `AC-08②③④⑤` 6 组 174 节点（`write_faults` 38、`write_confirm` 74、`t1_public_write_confirmation` 44、`e3_integration` 5、`e4_integration` 4、`t2_fault_rebuild` 9）及 P2 真实 `ActionExecutionResultDTO(executed=True, timed_out=True)` 二发结算不明探针（公开 `execute_command` 调 `execute_unit_step` → `WRITE_SETTLE_TIMED_OUT`、`confirmation_sent=True`、`retryable=False`、`calls=2`、后续写 `UNRESOLVED_WRITE_ISOLATED` 零重放），真可写 MOCK 直接写与自动核销前后状态一致。
  7. `E4-7`（`@802cda1`，双审 `ec0976f` / `64ee9eb` `PASS`）：完成实体隔离与 AC-08 逐路回执/后处理 4 组 385 节点（`shared U` 97、`shared V` 138、`t1_bundle_entities` 18、`write_exec` 132）及阶段末完整 `H1 A/B/C` 守卫（退出码 `0/0/0`，`data/` 263 文件零写入，独立 `civ5-mcp` 进程 0）。
* **签收与交接边界**：`S4A-AC-07`、`S4A-AC-08` 仅登记 E 阶段自测 `✅ 通过`，`V1` 独立判定与 `Z1` 最终签结均保持 `⏳ 待验收`。状态总览卡按 E2/E3/E4 保守写权限保持原样。`P1-CR-03` 保持未解决，须在 `S4-B` 启动前取得用户书面裁定；`S4-B`、`S5` 与包级 `AC-12` 均未签结；遵循 `S4A-D4` 不强制约束 `V1` 内部调度形式。
* **下一阶段 `E5` 起手指令**：
  1. 认领 Layer 2 通道 B 只读隔离专项核验（`S4A-AC-09`）。只读对照 §一锁定决策、§二表 2.2、§三 12 条禁忌项、本交接窗口，以及冻结版 [`M4-Pkg1-S4A验收要求.md`](M4-Pkg1-S4A验收要求.md) `S4A-AC-09` 全部 4 项必证内容。
  2. 基于 `ai/s4a-e4` 结项链切出临时分支（避免从含 `M4-S1工作计划.md` 的 `main` 分叉），沿用 `$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2` 与 `$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`，切分支后立即核对冻结文件磁盘 SHA-256（防 Windows `autocrlf` 漂移），从工作区根目录执行 `C0` 与 `H1 A/B/C`。
  3. 使用项目 `.venv` 以 `pytest -c "Civ5AgentBridge\pyproject.toml" -p no:cacheprovider -v -W error` 搭配仓外独立 `--basetemp` 核验 `S4A-AC-09`：双角色（`TIER1_ADVISOR` / `TIER2_CHIEF`）共享 **27 项**白名单一致、非法角色拦截与物理排除写/3 快照运维/`submit_*`/`request_*`/`read_handoff_history`（零下行发令）；真实 `--read-only` 子进程下两角色逐名实证全部 **25 项**原生查询与局部看图底层查询零 `ReadOnlyBlockedDTO` 拦截；常规可写 `MOCK` 真实子进程下构造恶意 `ToolCallDTO`（`evaluate_only=False` + 顶层/嵌套 `confirm_token`）并经**实际下行抓包**证实强制覆盖 `evaluate_only=True`、剥离全部 `confirm_token` 且调用前后对局状态零写变更；局部缩放/战术高亮看图（短码与坐标锚定、`new_image_ref` 与 `local_short_codes`）及业务自愈/基础设施故障回执字段契约。
  4. 阶段末复跑完整 `H1 A/B/C`，核对 `data/`、独立 `civ5-mcp` 进程与受审范围 `??`。仅在本文档获准记录区登记 `EV-E5-*`、E 阶段自测状态及 `E6` 交接，V1/Z1 保持 `⏳ 待验收`，候选版与冻结锚点继续零改动。

### 交接窗口 `Session 5` — 2026-12-19（`E5`：Layer 2 通道 B 只读隔离专项核验）

* **认领阶段与冻结锚点**：`E5`，`$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`，`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。本会话基于前序 `E4` 结项分支 `ai/s4a-e4`（`@6e6ef48`）切出临时分支 `ai/s4a-e5`（`[plan:E5-0]` `@1661329`），避开 `main` 上无关文档，全程冻结文档与受审文件零漂移。
* **核验与独立验收记录**（覆盖 `14` 个通道 B 直接测试文件 `750` 节点 + `6` 个交叉支持文件 `68` 节点 = 共 `20` 文件 `818` 个不重复 pytest 节点，外加 P1/P2 独立探针，全部 0 failed / 0 skipped / 0 warnings，全部由 Codex / GPT-6.3-Astra High 独立验收 `PASS`）：
  1. `E5-1`（`@6eb1d0b`，验审 `6b7ae99` `PASS`）：完成段首 `C0`、`H1 A/B/C`（退出码 `0/0/0`）及原生读核心 4 文件 265 节点（`read_catalog` 32、`read_params` 129、`read_payloads` 50、`read_tools` 54）。
  2. `E5-2`（`@1919fd1`，验审 `a93ab3c` `PASS`）：完成公开 B 端口边界 3 文件 180 节点（`t1_public_read_catalog` 146、`e7_factory` 29、`e7_exports` 5），实证 `TIER1_ADVISOR`/`TIER2_CHIEF` 共享一致 27 项白名单、非法角色拦截与物理排除写/3 快照运维/`submit_*`/`request_*`/`read_handoff_history`（零下行发令）。
  3. `E5-3`（`@632774e`，验审 `cf2f112` `PASS`）：完成外交询价纯内存净化与回执契约 3 文件 239 节点（`t1_public_read_invoke` 102、`e7_deal_invoke` 103、`e7_deal_params` 34），实证 `evaluate_only=True` 强制覆盖、顶层/嵌套 `confirm_token` 剥离脱敏及业务/基建故障分层回执。
  4. `E5-4`（`@0d01826`，验审 `b29f9b8` `PASS`）：完成真子进程端到端隔离 3 文件 16 节点（`e6_integration` 2、`e7_integration` 4、`t2_read_isolation` 10），实证真实 `--read-only` 下双角色 2×25=50 次原生查询零 `ReadOnlyBlockedDTO`、常规可写 MOCK 恶意 `ToolCallDTO` 实际下行抓包强制 `evaluate_only=True` 且剥离顶层/嵌套 `confirm_token`（`applied=False` 且对局状态零写变更）以及真子进程局部看图通过，独立 MCP 进程 `0`。
  5. `E5-5`（`@4fdd466`，验审 `e19b888` `PASS`）：完成局部图自愈/缩放/故障契约 `e7_map`（50 节点）、P1 探针（`zoom_scale=1.5` + `MOVEMENT_AND_PATH`/`FOCUS_TARGETS` 短码与坐标双锚点均含 `U1`）、P2 探针（注入 `TimeoutError` → `ok=False`, `is_infra_fault=True`, `MCP_CALL_TIMEOUT`, 已脱敏且无图/无短码/新资产 0）、6 交叉支持文件回归（68 节点）及阶段末完整 `H1 A/B/C` 守卫（退出码 `0/0/0`，`data/` 263 文件零写入，独立 MCP 进程 `0`）。
* **签收与交接边界**：`S4A-AC-09` 仅登记 E 阶段自测 `✅ 通过`，`V1` 独立判定与 `Z1` 最终签结均保持 `⏳ 待验收`。状态总览卡按 E2/E3/E4/E5 保守写权限保持原样。`P1-CR-03` 保持未解决，须在 `S4-B` 启动前取得用户书面裁定；`S4-B`、`S5` 与包级 `AC-12` 均未签结；遵循 `S4A-D4` 不强制约束 `V1` 内部调度形式。
* **下一阶段 `E6` 起手指令**：
  1. 认领中文注释规范与历史评审闭环审计（`S4A-AC-10`）。只读对照 §一锁定决策、§二表 2.2、§三 12 条禁忌项、本交接窗口，以及冻结版 [`M4-Pkg1-S4A验收要求.md`](M4-Pkg1-S4A验收要求.md) `S4A-AC-10` 全部必证内容。
  2. 基于 `ai/s4a-e5` 结项链切出临时分支（避免从含 `M4-S1工作计划.md` 的 `main` 分叉），沿用 `$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2` 与 `$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`，切分支后立即核对冻结文件磁盘 SHA-256（防 Windows `autocrlf` 漂移），从工作区根目录执行 `C0` 与 `H1 A/B/C`。
  3. 核验全部 `src/civ5_agent_console/orchestrator/game_adapter/**/*.py`（32 文件）与 `tests/run_m4pkg1_tests.py` 的 100% AST 中文 docstring 覆盖率（模块/类/函数/方法）+ 人工语义审阅（职责、原因、依赖红线，禁空壳注释），并核验 `Plan` / `S1` / `S2` / `S3` 审批与独立跨模型评审/整改 `PASS` 全链路可追溯证据。
  4. 阶段末复跑完整 `H1 A/B/C`，核对 `data/`、独立 `civ5-mcp` 进程与受审范围 `??`。仅在本文档获准记录区登记 `EV-E6-*`、E 阶段自测状态及 `E7` 交接，V1/Z1 保持 `⏳ 待验收`，候选版与冻结锚点继续零改动。

### 交接窗口 `Session 6` — 2026-12-19（`E6`：中文注释规范与历史评审闭环审计）

* **认领阶段与冻结锚点**：`E6`，`$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`，`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。本会话基于前序 `E5` 结项分支 `ai/s4a-e5`（`@e6e15b1`）切出临时分支 `ai/s4a-e6`（`[plan:E6-0]` `@ca19d74`），避开 `main` 上无关文档，全程冻结文档与受审文件零漂移。
* **核验与独立验收记录**（覆盖全部 32 个 `orchestrator/game_adapter/**/*.py` 源码文件 + `tests/run_m4pkg1_tests.py` 共 33 文件 100% AST 统计与全量逐条人工语义审阅，及 `Plan`/`S1`/`S2`/`S3` 四阶段历史评审闭环审计，全部由 Codex / GPT-6.3-Astra High 独立验收）：
  1. `E6-1`（`@15c2151`，验审 `2b84d01` `PASS`）：完成段首 `C0`、`H1 A/B/C`（退出码 `0/0/0`）、`_audit_game_adapter_ast()`（12 通过/0 失败/0 违规）与 33 文件 AST 中文 docstring 覆盖率双口径核对（模块 `33/33`，运行器公开符号口径 `222/222`，广义口径 `268/268`，零遗漏）。
  2. `E6-2`（`@486827f`，验审 `edb4c51` `REJECT` → 用户裁定 `@b88dae0` 归入 P2 非阻断问题单 `E6-OBS-01`）：完成入口、Layer 0 与运行器 5 文件（5 模块 + 26 公开符号）全量语义审阅，0 空壳、0 禁导；检出 2 处表述偏宽/边缘防御偏差（`config.py:6` 与 `protocol.py:1192`），经用户书面裁定记入问题单、不阻断后续测试，留待整理完全部问题后新启会话统一评估修复与回归。
  3. `E6-3`（`@42407b0`，验审 `28aff85` `PASS`）：完成 Layer 1 全部 6 文件（6 模块 + 44 公开符号，补审 15 特殊方法）全量语义审阅，0 项 P0/P1，核实 5 项 P2 观察登记为 `E6-OBS-02`。
  4. `E6-4A`（`@ac168d3`，验审 `5d6b64e` `PASS`）：完成 Layer 2 通道 A 非写 9 文件（9 模块 + 59 公开符号）全量语义审阅，0 项 P0/P1、0 禁导，核实 8 项 P2 观察登记为 `E6-OBS-03`。
  5. `E6-4B`（`@ffadb63`，验审 `d5256ae` `PASS`）：完成 Layer 2 通道 A 写路由与确认故障 5 文件（5 模块 + 49 公开符号）全量语义审阅，0 项 P0/P1、0 禁导、0 `HighRiskGrantDTO`，核实 6 项 P2 观察登记为 `E6-OBS-04`。
  6. `E6-5`（`@97bb36a`，验审 `c3f110d` `PASS`）：完成 Layer 2 通道 B 全部 8 文件（8 模块 + 33 公开符号，补查 38 私有符号）全量语义审阅，0 项 P0/P1、103 条直接导入 0 禁导，核实 7 项 P2 观察登记为 `E6-OBS-05`。
  7. `E6-6`（`@a8c2b25`，验审 `a5e96db` `PASS`）：完成 `Plan`/`S1`/`S2`/`S3` 历史评审闭环全链路审计（关键提交锚点 `bebfae0`/`8ec5f08`/`2e5a143`/`c35c908`/`a39a3fd`/`beee221`/`da30e4e`/`ee0f488`/`1956ad7`/`ef8af26`/`41a54bf` 均经 `git cat-file -t` 实证存在，断链 `0`）及阶段末完整 `H1 A/B/C` 守卫（退出码 `0/0/0`，`data/` 263 文件零写入，独立 MCP 进程 `0`）。
* **P2 非阻断问题单汇总与后续计划**：本次 E6 累计整理 5 组共 **28 项** P2 非阻断观察（`E6-OBS-01` ~ `E6-OBS-05`），均不构成 `S4A-AC-10` 阻断项且不影响后续测试；已按用户裁定全部登记至 §五 表 5.1，保持 `$s4aCand` 零改动，留待全部问题整理完成后新启会话统一评估修复方式、计划与回归测试。
* **签收与交接边界**：`S4A-AC-10` 仅登记 E 阶段自测 `✅ 通过`，`V1` 独立判定与 `Z1` 最终签结均保持 `⏳ 待验收`。状态总览卡按 E2~E6 保守写权限保持原样。`P1-CR-03` 保持未解决，须在 `S4-B` 启动前取得用户书面裁定；`S4-B`、`S5` 与包级 `AC-12` 均未签结；遵循 `S4A-D4` 不强制约束 `V1` 内部调度形式。
* **下一阶段 `E7` 起手指令**：
  1. 认领五命令同会话总跑与候审包锁定（`S4A-AC-11`）。只读对照 §一锁定决策（重点 `S4A-D1` / `S4A-D3` 及 `Session 0b` 新增测试计数口径 `N_total = N_short(3) + N_ac04(1) + N_ac11(7) = 11`、`3745 + 11 = 3756`）、§二表 2.2、§三 12 条禁忌项、本交接窗口，以及冻结版 [`M4-Pkg1-S4A验收要求.md`](M4-Pkg1-S4A验收要求.md) `S4A-AC-11` 与 §四命令矩阵。
  2. 基于 `ai/s4a-e6` 结项链切出临时分支（避免从含 `M4-S1工作计划.md` 的 `main` 分叉），沿用 `$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2` 与 `$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`，切分支后立即核对冻结文件磁盘 SHA-256（防 Windows `autocrlf` 漂移）。
  3. 在工作区根目录**同一 PowerShell 会话**内依次原样执行 `C0` → `C1` / `C2` / `C3+` / `C3-` / `C4` → `H1 A/B/C`：验证原样 `python` 自动切入 `.venv`、`C1`/`C2`/`C4` 节点零差集（总数严格 `3756`）、`C3+` 实质命中 `3` 项短码契约测试、`C3-` 非零退出仅由 pytest 退出码 5 零匹配归一化、模拟六子进程回归汇总 7 项场景（`D3-03`）、零警告与零残留（`data/` 263 文件、独立 MCP 进程 0、受审范围 `??` 为 0）。
  4. 仅在本文档获准记录区登记 `EV-E7-*`、`S4A-AC-11` E 阶段自测状态及 `V1` 交接窗口，锁定候审包交付 `V1`；V1/Z1 保持 `⏳ 待验收`，候选版与冻结锚点继续零改动。

### 交接窗口 `Session 7` — 2026-12-19（`E7`：五命令同会话总跑与候审包锁定）

* **认领阶段与冻结锚点**：`E7`，`$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`，`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。分支 `ai/s4a-e7` 基于 `ai/s4a-e6` `@61e809c` 切出，计划锚点 `[plan:E7-0]` 为 `@747ec4e`，全程保持候选版与冻结文档锚点不变。
* **`E7-1` 核验与独立验收**：同一 `pwsh` 会话 PID `19744` 完成 `C0` → `C1`/`C2`/`C3+`/`C3-`/`C4` → `H1 A/B/C`。`C0` 退出码 `0`，父解释器为 `C:\Python314\python.exe`，运行器自动切入项目 `.venv`；`C1`、`C2`、`C4` 均为 `3756 passed` 且零警告，`C3+` 命中并通过 3 项短码契约测试，`C3-` 零匹配并按 pytest 退出码 5 归一化为 1，H1 三段守卫全通过。执行提交为 `@c7fac80`，独立验收提交为 `bc28cbe`。仓外证据目录 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-E7-20261219-200236`，其中 `e7_1_summary.json` 哈希为 `7994CA7D65084312C3DE4061527A4F51B06D688254A425492F6A04FEE66A7293`，`SHA256SUMS.txt` 哈希为 `4890D47C725D82FF12E129F270849C7856F1779DEF4CC51CD781DC932A5DFAEF`。
* **`E7-2` 核验与独立验收**：独立脚本对 `C1`/`C2`/`C4` 3756 唯一节点、六方向差集、51 文件集合、候选基线差异、新增测试计数与 `D3-03` 模拟回归矩阵完成全量对账，全部检查通过。执行提交为 `@6f357e0`，独立验收提交为 `1672345`。仓外证据目录 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-E7-2-20261219-203549`，其中 `e7_2_summary.json` 哈希为 `6491EA7D07E99E3FB2968142907E61E474E0707EE90BDBF8C8BE308E25CCEDB3`，`SHA256SUMS.txt` 哈希为 `61A268603676C529B1344D144A81D45987BEC61F84F193114DE6E3C0196E76C6`。两份仓外证据至少保留至 `V1` 完成交接。
* **候审包锁定状态**：`S4A-AC-01` ~ `S4A-AC-11` 全部完成 E 阶段自测 `✅ 通过`，其中本阶段 `S4A-AC-11` 的 `V1` 独立判定与 `Z1` 最终签结继续保持 `⏳ 待验收`。状态总览卡保持原样，`P1-CR-03` 保持未解决，`S4-B`、`S5` 与包级 `AC-12` 均未签结。
* **下一阶段 `V1` 起手指令**：
  1. 基于 `ai/s4a-e7` 结项链切出临时分支，避免混入 `main` 无关文档；切分支后核对冻结文档磁盘 SHA-256，防止 Windows `autocrlf` 漂移。
  2. 在同一 `$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2` 上独立只读完整重验 `C0` → `C1`/`C2`/`C3+`/`C3-`/`C4` → `H1 A/B/C`。
  3. 逐条裁定 `S4A-AC-01` ~ `S4A-AC-12` 与 `S4A-AC-13` 前置条件，逐段核查 `D3-01` ~ `D3-03` 及本进度文档冻结锚点零改动，并核查 `P1-CR-02`/`P1-CR-03` 审计材料。
  4. 严格遵守 `S4A-D4` 与禁忌项 12。V1 不预设内部单路或双路形式，不规定执行器或模型组合。

### 交接窗口 `Session 8` — 2026-12-22（`F4`：E6 闭环、特批加固与新候选版重冻）

* **认领阶段与新候选版**：`F4`，`$s4aCand = 7eda3dc51394eb7ed6a832b946a7b2787e4417f2`。原候选 `44d0d63dc5583fade1c84500dfae0cc45e48d3c2` 经用户特批受控返工重冻，过渡候选 `bf4d138742ad2d72e82af48fe02adc8b21348e2c` 因旧裸 PID 助手碰撞宿主机进程未放行，最终以 `7eda3dc` 作为新候选版。
* **闭环与特批范围**：E6 五组 `28` 项 P2 观察已在 `F1~F3` 全部闭环，累计 `N_fix = 50`。`F4-1A` 按 2026-12-22 用户特批方案 A 仅加固 `test_layer0_integration.py` 与 `test_layer1_integration.py` 进程树身份守卫，既有断言零删改，保持 `51` 文件与 `3806` 节点。
* **同会话证据**：同一 PID `28752` 会话完成 `C0` → `C1` / `C2` / `C3+` / `C3-` / `C4`，并完成 `H1 A/B/C` 与 `Post` 环境洁净核验。五命令、六方向零差集、H1 与环境哈希均已登记 §六，全部符合 F4 记录要求。
* **下一阶段 `V1` 起手指令**：在新 `$s4aCand` 上独立完整重跑 `C0` ~ `H1`，逐条裁定 `S4A-AC-01` ~ `S4A-AC-12`、`S4A-AC-13` 前置条件及全部授权差异，明确本窗口仅提供 F4 自测与证据，`V1` 仍待独立完整重跑。

### 交接窗口 Session 9 — 2026-12-23（V1：候选版 7eda3dc 独立全量验收 — REJECT 退回受控返工）

* **认领阶段**：`V1` 独立全量验收与登记。`$s4aCand = 7eda3dc51394eb7ed6a832b946a7b2787e4417f2`，`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。
* **提交链**（执行 → 异构验收）：`V1-0` 规划 `047b0d8`，`V1-1` `6e34a9d → 5f02d8d`，`V1-2` `734d045 → a2c94c4`，`V1-0R` 续推 `ec416d7`，`V1-3` `00bd8ce → c5fb3cf`，`V1-4` `bbd277a → f44131e`。`V1-5` 执行为本次登记提交，异构验收 `⏳ 待验收`，用 `git log --oneline --grep=':V1-5]' f44131e..HEAD` 追溯两者。
* **独立裁定**：`AC-01~10` `PASS`，`AC-11~12` `REJECT`，`AC-13` 前置不满足，禁入 `Z1`。唯一阻断 `V1-BLOCK-01`（`F4-1A` `889e362`）删除根 PID 存在断言，节点集合一致不能证明原 3745 项断言未变。详见 §五及 `EV-V1-1` 至 `EV-V1-5`。
* **交接边界**：`P1-CR-02` 无冲突，`P1-CR-03` 双重冲突未解决，用户书面裁定仍为 `S4-B` 启动硬前置。`S4-B`、`S5`、包级 `AC-12` 均未签结，未执行 `H1Z`。
* **下一步**：退回 `E1`，先规划并报批 `F4-1A` 最小受控返工。恢复根 PID 存在校验，根身份不可得时明确失败（Fail-Closed），保留创建时间防 PID 复用机制，补齐根缺失、身份不可得及 PID 复用反例测试。获批后实施，重冻新 `$s4aCand`，重跑受影响阶段和 `E7`，再交 `V1` 独立全量复验。

### 交接窗口 Session 10 — 2026-12-23（V1-R1：F4-1A 受控返工、新候选 fe8d791 重冻与 E7 同会话总跑）

**五项书面特批**（`R1-0`，`ef73f2e`，从 `95e142a` 派生 `ai/s4a-v1-r1`）

1. 仅在表 5.2 `V1-R1` 四文件内恢复根 PID 存在性和身份校验，退出检查拒绝空身份集，保留创建时间防 PID 复用。
2. 仅在 `test_layer2_process_guard.py` 尾部追加 8 项反例，保留既有 3806 节点和 51 文件集合。
3. 保留 `889e362` 原始差异与首轮 `REJECT`。独立复验须核实根存在性断言已实质恢复、两处身份退出断言与原裸 PID 退出断言保障等价。
4. 原候选 `7eda3dc` 失效，修复验审后重冻 `$s4aCand = fe8d791651514ad649ff053ffb525a371a3206e1`。总览卡仅改此项，差异与返工见表 5.2、5.3。
5. 按修复与验审、受影响阶段复验、E7 同会话总跑、V1 独立完整重验的顺序分段交接，V1 全部 `PASS` 后方可进入 Z1。

**执行与验审记录**

* `R1-1` `f128899 → fe8d791`，定向 `61 passed`，收集 `3814` 项。`C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-R1-20261223\R1-1` 下 `target.log` SHA-256 `81AC627C561C55FEC9C67E9F6BE93099CFE17F46B6F5941F23F7921917C7F1D7`、`collect.log` SHA-256 `49FA1EFD61678FF18DFFDB6100ABA895DCC3BFF3B167D8ECB0BAF0564A1CD15C`。
* `R1-2` `5b792f8 → b6c5e4b`，受影响 E1~E6 与全部 15 份调用方回归 `478 passed`，AST `12/12`，中文注释 `33/33`、`222/222`，H1 `0/0/0`。`C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-R1-20261223\R1-2` 下 `r1_2_summary.json` SHA-256 `00204C9017511A1117396FBC7A72EEDA4FC832129A6B414FB644E28731AC5B79`、`SHA256SUMS.txt` SHA-256 `24DE69AAE24124983144B9434DB2F51CF580A5233385EB3DC795998375D1192D`。
* `R1-3A` `f040057 → 5140ae8`，同一 `pwsh` PID `30872` 完成 C0、五命令和 H1。C1/C2/C4 各 `3814 passed`（`3745 + 11 + 50 + 8`），51 文件，六方向零差集。C3+ `3 passed`，C3- 零匹配 `5→1`，H1 `0/0/0`，`data/` 263 文件零写入，独立 MCP 0。`C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-R1-20261223\R1-3A` 下 `r1_3a_summary.json` SHA-256 `BFCE8AF5438E6BA10E26652C5B7B6F90F5128848227B0F36E7DF28C74EE73F0B`、`SHA256SUMS.txt` SHA-256 `C138411D107E4383430A75803316F3F3ACD6E8A652EA82533550E722492ECE41`。
* `R1-3B` 登记与验审提交用 `git log --oneline --grep=':R1-3B]' 5140ae8..HEAD` 追溯。

**新候选 V1 起手清单**

1. 核对 `fe8d791`、冻结文档磁盘 SHA-256 与总览卡锚点。另开独立 `pwsh` 会话，在工作区根目录同一新会话内原样重跑 `C0 → C1 → C2 → C3+ → C3- → C4 → H1 A/B/C`，独立留证，严禁沿用 `R1-3A` PID `30872` 的日志。
2. 复核 3814 节点、51 文件、六方向差集、短码命中、负例退出码、零警告与零残留。逐段审查表 5.2 全部授权差异、文档写权限和 `V1-BLOCK-01`，逐项裁定 `S4A-AC-01~12` 及 `S4A-AC-13` 前置条件。
3. `V1`、`Z1`、`H1Z` 与包级 `AC-12` 均为 `⏳ 待验收`。`P1-CR-02` 无冲突，`P1-CR-03` 双重冲突未解决，须在 `S4-B` 启动前取得用户书面裁定。

### 交接窗口 Session 11 — 2026-12-23（V1：新候选 fe8d791 独立全量验收 — PASS 签结并交接 Z1）

* **认领阶段与冻结锚点**：`V1` 独立全量验收，`$s4aCand = fe8d791651514ad649ff053ffb525a371a3206e1`，`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`，分支 `ai/s4a-v1-r1`。
* **执行与异构验收提交链**
  1. `R1-0` 规划 `ef73f2e`，`R1-1` 修复与重冻 `f128899 → fe8d791`，`R1-2` 受影响阶段回归 `5b792f8 → b6c5e4b`。
  2. `R1-3A` 同会话 E7 总跑 `f040057 → 5140ae8`，`R1-3B` 登记 `4000b20 → 8e8917a`，`R1-4` 独立 V1 重跑 `e46a4c0 → 13ec999`，均为 `PASS`。
  3. `R1-5` 首次 `119aca7 → eb6001e` `REJECT`。补齐探针节点、逐条证据哈希及后置守卫与环境快照后，整改复验 `4e6f1fb → d2aacf1` `PASS`。
  4. 用 `git log --oneline --grep=':R1-6]' d2aacf1..HEAD` 追溯本段执行与验收提交。
* **V1 独立签结**：新候选在独立同会话 PID `34540` 完成五命令重跑，经 R1-5 逐条核验，`S4A-AC-01` ~ `S4A-AC-12` 全部 `PASS`，`S4A-AC-13` 前置条件全部满足，`V1-BLOCK-01` 闭环，允许进入 `Z1`。`P1-CR-02` 不冲突，`P1-CR-03` 保持未解决，作为 `S4-B` 启动前用户书面裁定硬前置；`S4-B`、`S5` 与包级 `AC-12` 未签结。
* **证据与守卫**：`R1-4`/`R1-5` 独立证据已登记为 `EV-V1R-4`/`EV-V1R-5`，分别覆盖 `3814/51` 六方向零差集、14/14 进程守卫探针、8/8 L0/L1 防历史掩盖探针及后置 `H1 A/B/C` `0/0/0`。本段仅在获准记录区追加登记，未代签 `S4A-AC-13`、`Z1` 终审列或包级 `AC-12`。
* **`Z1` 起手指令**：核对 `$s4aCand = fe8d791651514ad649ff053ffb525a371a3206e1` 与全部 `V1 PASS` 证据，回写前执行 `H1 A/B/C` 确认无漂移。按 `S4A-D5` 在包级 `M4-Pkg1验收要求.md` §四 仅回写获准单元格：`AC-01`/`AC-11` 填 `🔶 S4-A 分项通过（待 S4-B）`，`AC-02`~`AC-10` 填 `✅ 通过`，`AC-12` 保持 `⏳ 待验收`。仅更新包级 `M4-Pkg1任务进度.md` 看板、S4-A 阶段行、检查清单及 §七 追加交接窗口。交付 `P1-CR-02`/`P1-CR-03` 双重冲突说明与 `S4-B` 交接清单，完成后执行 `H1Z` 回写后终审守卫。

### 交接窗口 Session 12 — 2026-12-23（Z1：总结签收、三文档授权回写、H1Z 终审守卫与交接 S4-B）

开头状态总览卡 L1~L36 依 `S4A-AC-13` L275 获准区域定义及 `E2`~`V1` 保守写权限惯例保持原样零改动；`M4-Pkg1-S4A` 全阶段结项终态以 §二 表 2.2、§四 表 4.1/4.2 及本交接窗口为准。

1. **S4-B 启动硬前置**　`P1-CR-03`（`eb0386f51931fc4d962b3fa69c21c41da82c8fe3`，`eb0386f`，2026-12-16 获书面特批）同批涉及 14 份文件。其中 `src/civ5_agent_console/mcp_server/_mock_v2_diplo.py` 触及包级 `AC-12.1` 的已封版目录，`tests/m2/test_m2v2_wpd_diplomacy.py` 超出交付白名单及 `S2-E0` 受控例外，构成封版与白名单双重冲突，在 `S4-A` / `Z1` 保持未解决。启动 `S4-B` 前须取得用户书面裁定，明确基于 `8ec5f08` 的审计豁免口径、受控升版或回退处置。取得裁定前，`S4-B` 保持待启动，包级 `AC-12.1` 审计命令保持原样。
2. **历史特批与锁定锚点**　`P1-CR-02`（`2d1c52d501553c88e63ba504456da89c1c953eea`，`2d1c52d`，2026-12-15 获书面特批）的 `src/civ5_agent_console/orchestrator/game_adapter/protocol.py` 与同批其余文件共 7 份，全部位于 `P1-D6` 白名单内，与包级封版审计无冲突。`$planBase = 8ec5f084fc40b884898d559258fe5d430f49cb41`，`$e0 = beee221774cdb4ee64fe922a2c7eb39eca65ab66`，`$s4aBase = 41a54bf49e13302acb56f773f04b319aae61d7af`，`$s4aCand = fe8d791651514ad649ff053ffb525a371a3206e1`，`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。
3. **测试账本**　`tests/m4/game_adapter/` 始终为 51 个测试文件。`3745 + 11 + 50 + 8 = 3814`，依次为 `S3` 基线、`E1` `S4A-D3` 预授权（`3 + 1 + 7`）、`E6` `F1~F3` 书面特批（`16 + 4 + 30`）与 `V1-R1` 书面特批（`8`）。独立 `V1` 实测 `C1`、`C2`、`C4` 各 `3814 passed`，六方向零差集。`C3+`（`-k "ShortCode"`）命中 3 项，`C3-` 零匹配由 pytest 退出码 `5` 归一化为 `1`，符合契约预期。
4. **专项终审与包级衔接**　`Z1-1` 执行 `9e03851`、验收 `d5ad535`。`Z1-2` 执行 `H1 A + H1Z`（退出码 `0/0`），`S4A-AC-01`～`S4A-AC-13` 最终签结 `PASS`。包级 `AC-02`～`AC-10` 为 `✅ 通过`，`AC-01`、`AC-11` 为 `🔶 S4-A 分项通过（待 S4-B）`，待 `S4-B` 完成全仓零回归与 `8ec5f08` 审计后翻转为 `✅ 通过`。包级 `AC-12` 保持 `⏳ 待验收`，基线审计与结项交付分别由 `S4-B` 和 `S5` 承接。执行与验收提交用 `git log --oneline --grep=':Z1-2]' d5ad535..HEAD` 追溯。
5. **仓外证据保留至 S4-B / S5 结项**
   * 首轮 `V1` 目录 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-V1-20261223\`（`V1-1`～`V1-5`）。
   * `V1-R1` 重冻及独立 `V1 PASS` 目录 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-R1-20261223\`（`R1-1`～`R1-6`）。`R1-4\r1_4_summary.json` SHA-256 `5E960D2D8D54AD0D48755A53CA402F4117A3302D1DA880FF43342D750DCF2813`，`R1-5\r1_5_verdict.json` SHA-256 `D4F03CF20969411F376051332D035E05B5209CCEC2838CE332B1062ECEB4C6DA`。
   * `Z1` 目录 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-Z1-20261223\`（`Z1-1`、`Z1-2`），见 `EV-Z1-PRE`、`EV-Z1-WB`、`EV-Z1-H1Z`。
6. **S4-B 获书面裁定后的接力顺序**　按 [包级验收要求](M4-Pkg1验收要求.md) §三执行以下命令和审计。
   1. 运行上游验收脚本 `run_m2_tests.py`、`run_m3_tests.py`、`run_m4p1_tests.py`、`run_m4p2_tests.py`、`run_m4c0_tests.py --strict-all`、`run_m4pkg4_tests.py --strict-all`，并执行 `run_m4pkg1_tests.py --with-regression` 真子进程联跑。
   2. 在仓库根目录执行 `.\.venv\Scripts\pytest.exe` 全仓默认测试，覆盖 `tests/m2`、`tests/m3`、`tests/m4`。运行 M2 WP-E `test_wpe_mock_fog_of_war_state_machine_and_snapshot_roundtrip` 时，核查 `data/snapshots/` 临时快照是否留下未跟踪文件，并比对 `S4-B` 前后 `data/` 快照及 Git 未跟踪状态。
   3. 按 `8ec5f08` 与 `beee221` 审计封版路径、交付白名单、`schemas/orchestrator.py` 唯一契约差异、5 份 `$e0S4BStrictRefreeze` 的零差异与零后续提交历史，以及包级验收文档 §四的受控差异。按用户对 `P1-CR-03` 的书面裁定核验相关路径。

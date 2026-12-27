# M4-Pkg1（游戏适配器子包 `orchestrator/game_adapter`）多会话任务进度、五阶段分解指导与交接台账

> [!IMPORTANT]
> 本文档用于跨会话追踪模块 4 游戏适配器子包 **`M4-Pkg1`（`src/civ5_agent_console/orchestrator/game_adapter/`）** 的**五阶段顶层划分、三层宏观边界指导、当前推进状态、阶段检查清单及各会话接力交接日志**。
>
> **两级分层规划与颗粒度边界声明**：
> * 本顶层计划**仅界定 `Layer 0`、`Layer 1`、`Layer 2` 的主要功能、职责、排除边界、消费与提供的接口、前置依赖项、涉及的契约/文件边界与阶段门禁**；
> * **不在此过分深入或限制各层内部详细设计**（如层内 `.py` 文件拆分、私有辅助类/函数、渲染配色像素参数、自愈文案模板、单层内部子步骤拆解等）——上述内容留待进入 `S1`（Layer 0）、`S2`（Layer 1）、`S3`（Layer 2）各自专项会话时，**先出具该层内部详细设计计划交用户审批确认后再实施编码**。
>
> **新会话接力必读规程**：
> 1. 启动新会话时，**首先阅读本文档 §一（总览看板）、§三（五阶段追踪表）与 §七（最新一条交接日志）**，明确本会话认领阶段与接力起手指令；
> 2. 同时阅读冻结版 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) 及上位 [`模块4内部接口说明.md`](../docs/模块4内部接口说明.md)、[`模块4设计说明.md`](../docs/模块4设计说明.md)、[`模块4设计进度.md`](../docs/模块4设计进度.md)；**严禁在开发或验收阶段私自修改 `M4-Pkg1验收要求.md` 中的验收条款**；
> 3. **阶段评审门禁**：本顶层计划及 `S1`～`S3` 每个编码子阶段完成后，均须执行独立异构跨模型只读评审（如 Codex `gpt-6.2-sol`）；暴露的问题由执行会话修复，直至全量复审 `PASS`（或全部异议经用户书面确认不采纳）方可标记阶段完成；
> 4. 本会话结束前，必须就地更新本文档 §一、§三、§五，并在 §七 追加本会话交接窗口卡片。

---

## 一、 当前状态总览看板

| 项目 | 当前状态 |
| :--- | :--- |
| **所属上级模块** | 模块 4：基于 LangGraph 的三层指挥链编排引擎（[`模块4设计进度.md`](../docs/模块4设计进度.md)） |
| **本工作单元范围** | `M4-Pkg1`（包 1：游戏适配器子包 `orchestrator/game_adapter/`）：① 协议与翻译底座层（Layer 0）→ ② 感知与纯内存视觉层（Layer 1）→ ③ 对外双通道层（Layer 2）→ ④ 全量验收测试（`S4-A` / `S4-B`）→ ⑤ 结项结论、更新上位文档与《`M4-Pkg1功能与调用接口说明书`》 |
| **Plan 起始基线提交** | `Civ5AgentBridge` 仓库 `HEAD = 8ec5f08`（`S4-B` 白名单与封版零侵入审计以本提交为基准） |
| **前置依赖就绪度** | ✅ **已就绪**（硬前置 `M4-C0` 已全量签收，`M4-Pkg4` `foundation` 已结项签收，已封版 M2 `civ5-mcp` 与 `Pillow>=11.0` 已就绪；上位 `模块4设计进度.md` §4.2 当前无指向 `game_adapter` 的 `OPEN` 工单） |
| **验收基线状态** | [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)（**`v1.3` 已受控升版并重新自锁**，2026-12-26 依用户书面批准的 `P1-CR-04` 方案 A，唯一提交 `7d72733` 修复两份 M2 测试，`F v1.1` 于 `fb28f2d` 冻结，`P` 于 `14ed649` 登记申请，`A v1.3` 经 `Claude_JBB / Claude Opus 5.5 High` 独立异构验收 `PASS`，新自锁锚点 `38988e8`（`38988e80aa87dcfcff6fd4d0a4c3d01d2e0da995`）供 `S4-B` / `S5` 共用。历次基线沿革如下。**`v1.2` 已受控升版并重新自锁**，2026-12-26 于 `S4-B E0` 依 2026-12-25 用户书面裁定及 `M4-Pkg1-S4B` 冻结规划，落实 `P1-CR-03` / `eb0386f` 两单文件豁免、`19b9f90` / `a6fc638` 合并拓扑历史事实审计口径澄清与 `v1.2` 自锁三规则。`Claude_JBB / Claude Opus 5.5 High` 独立异构验收 `PASS`，当时自锁锚点 `28b38b2`（`28b38b208d83a7f91f61b75001d8253cde1407b4`）供 `S4-B` / `S5` 共用。**`v1.1` 受控升版并已重新冻结**，2026-12-13 依用户书面批准的 `P1-CR-01` / `M4-SYNC-04` 于 `S2-E0` 定点同步 `ShortCodeEntryDTO.entity_id: str` 契约与分层再冻结审计并经 `AGY / Gemini 4 Neon (medium)` 独立跨 Provider 终审 `VERDICT: PASS`，锚点 `beee221`；原 `v1.0` 基线为 2026-12-12 `8ec5f08`） |
| **总体完成进度** | `Plan ✅`、`S1 ✅`、`S2 ✅`、`S3 ✅`、`S4-A ✅`、`S4-B ✅`，`S5` 待启动。 |
| **当前所处阶段** | `S4-B` 已完成全仓回归、双层审计、V1 独立重验与 Z1 回写总结。独立终审签结后移交，下一阶段 `S5` 待启动。 |
| **下一推荐接力动作** | 进入 `S5`，沿用 `$cr04v13 = 38988e80aa87dcfcff6fd4d0a4c3d01d2e0da995` 为 A 比较基线，交付《M4-Pkg1功能与调用接口说明书》，更新 [模块4设计进度.md](../docs/模块4设计进度.md)，终版签收 `AC-12`。 |
| **最近一次实测摘要** | 2026-12-27，S4-B V1 独立重验 `06b5afe`（交叉复核 `43973ab`）。静态 9/9，联跑 51 文件 3814 项及上游 699 项，根默认 pytest 84 文件 4513 passed，零警告、零污染。Z1 终审自检核对 A 三行、P 四处与 T 八个锚点，`data/` 263 文件零差集，MCP 进程 0，见 [XZ1](M4-Pkg1-S4B-附录-Z1-总结与回写审计.md)。 |

---

## 二、 已用户拍板锁定的 M4-Pkg1 专项决策（`P1-D1` ~ `P1-D6`）

以下 6 项顶层决策在 2026-12-12 `/grill-me` 访谈中经用户逐项拍板确认，后续 `S1` ~ `S5` 所有会话必须严格遵守：

| 决策编号 | 决策主题 | 已锁定方案 | 关联验收项 |
| :---: | :--- | :--- | :---: |
| **`P1-D1`** | Layer 0 传输接入范围与 M2 运维切换工具边界 | **双传输同构支持**：默认托管 `civ5-mcp` `stdio` 子进程，同时支持按配置接入 `streamable-http` 端点，两者统一收口于单协程 Owner Task 串行请求队列。M2 的 3 个运维切换工具中，严禁向通道 B（`AgentReadOnlyToolsPort`）或常规 `AtomicGameCommandDTO` 暴露；**在通道 A 具体实现类上额外开放快照保存/加载公开扩展方法**（对应 `save_turn_snapshot` / `load_turn_snapshot`，不改动已封版 `ports.py` 的 `DeterministicGamePort` Protocol）供外层测试控制，`switch_to_live` 仅限会话初始化/受控运维夹具使用。 | `AC-02`、`AC-03`、`AC-07`、`AC-09`、`AC-12` |
| **`P1-D2`** | Layer 1 跨层切线与层间单向依赖栈 | 采用**严格单向垂直依赖栈 `Layer 2 → Layer 1 → Layer 0`**（`Layer 2` 亦直接调用 `Layer 0` 完成写指令、战术候选、清障、跨回合同步、快照扩展及非视觉只读查询）。**`Layer 1` 直接单向依赖 `Layer 0` 与构造期注入的 `MediaAssetStorePort`**，包揽从 MCP 分页拉图与态势获取、短码刷新、纯内存 `Pillow` 尖顶六边形离屏渲染到调用 `MediaAssetStorePort.put_png` 落盘换取 `ImageRefDTO` 的完整感知与视觉链路（含全景同步与局部缩放/战术高亮看图）。严禁 `Layer 0` 反向导入 `Layer 1`/`Layer 2`，严禁 `Layer 1` 反向导入 `Layer 2`，严禁全包静态导入 `orchestrator.foundation`。 | `AC-01`、`AC-05`、`AC-06` |
| **`P1-D3`** | 短码注册表（`ShortCodeResolverPort`）跨回合粘性策略 | **同 `game_id` 跨整局永久粘性单调递增不重置**：在同一 `game_id` 会话生命周期内，五类短码（`U*` 我方单位、`E*` 可见敌军、`C*` 我方城市、`X*` 敌城、`S*` 城邦）一旦分配给某真实实体 ID 便跨回合永久粘性锁定不变（阵亡或退入迷雾不回收复用旧号给其他实体，仅刷新最新已知坐标/状态），新发现实体在对应前缀尾部单调递增追加；仅在切换至不同 `game_id` 时重置注册表。 | `AC-05`、`AC-07` |
| **`P1-D4`** | 通道 B（`AgentReadOnlyToolsPort`）工具构成与角色白名单策略 | 采用 **“M2 原生只读工具短码兼容薄包装 + 局部缩放/战术高亮看图工具 + 服务端强制锁死 `evaluate_only=True` 的外交询价只读工具”**，且 **`TIER1_ADVISOR` 与 `TIER2_CHIEF` 共享完全相同的全量纯游戏域只读工具白名单**（不做角色差异裁剪，但仍严格校验 `role` 合法性、拦截非法角色调用；100% 零游戏写操作、零编排虚拟工具 `submit_*`/`request_*`、零 `read_handoff_history`，外交询价强制覆盖 `evaluate_only=True` 且剥离任何 `confirm_token`）。具体工具命名与 Schema 描述留待 `S3` 详细设计定稿。 | `AC-09` |
| **`P1-D5`** | 通道 A `execute_command` 零副作用业务拒绝与基础设施故障二分准则 | **严格二分**：① **返回 `CommandExecReceiptDTO(ok=False, side_effect_committed=False)`（不抛异常，仅限二次确认调用发出前）**：未知命令/分类不匹配、短码未命中、`ReadOnlyBlockedDTO`、`INVALID_PARAMS` 及明确的游戏规则前置拒绝（如移动力/金币不足、非玩家回合、科技未解锁等 `LUA_RPC_ERROR`）；② **抛出 `GameAdapterFaultError`**：首次发令阶段的 MCP 子进程退出/管道断开/EOF、`BRIDGE_UNAVAILABLE`、`RPC_TIMEOUT`、载荷损坏（标注 `confirmation_sent=False`），以及获取 `confirm_token` 后发起二次确认调用期间或之后发生的**任何故障**（含超时、断连、载荷损坏及其他结果不明异常响应，强制标注 `confirmation_sent=True`）。 | `AC-04`、`AC-08` |
| **`P1-D6`** | 交付白名单粒度、`ports.py` 保护边界与分层阶段门禁 | 以 `Plan` 起始基线 `HEAD = 8ec5f08` 为锚点，采用**目录级交付白名单**（`src/civ5_agent_console/orchestrator/game_adapter/**/*.py`、`tests/m4/game_adapter/**/*.py`、`tests/run_m4pkg1_tests.py`、`docs/M4/game_adapter/*.md` 及 `S5` 同步的 `docs/M4/docs/` 相关文档），硬性审计封版目录（`mod/`、`mcp_server/`、`llm_gateway/`、`orchestrator/foundation/`、既有 `schemas/*.py`、`orchestrator/{__init__,ports}.py`、`pyproject.toml`）100% 零改动。进入 `S1`/`S2`/`S3` 编码前，各层须先在专项会话出具该层内部详细设计并获用户审批；每层完工须通过 `run_m4pkg1_tests.py` 与跨模型只读评审 `PASS`；`S4` 支持拆分为 `S4-A`（专项全量验收）与 `S4-B`（全仓零回归与基线 `8ec5f08` 审计）。 | `AC-01`、`AC-10`、`AC-11`、`AC-12` |

---

## 三、 五阶段任务进度追踪表（`Plan` + `S1` ~ `S5`）

```mermaid
flowchart LR
    Plan["Plan（已完成）<br/>五阶段顶层划分 + 验收冻结 v1.0<br/>+ 跨模型评审 PASS"] --> S1["S1（阶段 ①）<br/>Layer 0：协议与翻译底座层<br/>+ run_m4pkg1_tests.py 底座"]
    S1 --> S2["S2（阶段 ②）<br/>Layer 1：感知与纯内存视觉层<br/>(ShortCodeResolverPort + Pillow + 分页/落盘)"]
    S2 --> S3["S3（阶段 ③）<br/>Layer 2：对外双通道层<br/>(DeterministicGamePort + AgentReadOnlyToolsPort)"]
    S3 --> S4A["S4-A（阶段 ④ 上篇）<br/>M4-Pkg1 专项全量验收"]
    S4A --> S4B["S4-B（阶段 ④ 下篇）<br/>全仓零回归与 8ec5f08 审计"]
    S4B --> S5["S5（阶段 ⑤）<br/>结项结论 + 更新上位文档<br/>+ M4-Pkg1功能与调用接口说明书"]
```

| 阶段编号 | 阶段名称 | 进入前置条件 | 阶段交付边界（目录/产物） | 阶段退出门禁 | 当前状态 | 实测与评审摘要 | 完成日期 |
| :---: | :--- | :--- | :--- | :--- | :---: | :--- | :---: |
| **`Plan`** | **M4-Pkg1 五阶段顶层分解与验收基线冻结** | `M4-C0 ✅` | `docs/M4/game_adapter/M4-Pkg1任务进度.md`<br>`docs/M4/game_adapter/M4-Pkg1验收要求.md` | 6 项决策 `P1-D1`~`P1-D6` 锁定；三层宏观边界清晰且不越界限制层内详细设计；跨模型只读评审 `PASS` 且经用户确认正式冻结 `M4-Pkg1验收要求.md` 为 `v1.0`；源码零改动 | `✅ 已完成` | Codex `gpt-6.2-sol medium` R1 `REJECT`（2×P1/1×P2 全修）→ R2 全量复审 `VERDICT: PASS`（基线 `8ec5f08`），用户已确认正式冻结 `v1.0` | 2026-12-12 |
| **`S1`** | **阶段 ①：协议与翻译底座层（`Layer 0`）** | `Plan ✅`（验收要求冻结 `v1.0`） | `src/civ5_agent_console/orchestrator/game_adapter/`（`__init__.py` 渐进导出 + Layer 0 模块）<br>`tests/m4/game_adapter/`（Layer 0 单测）<br>`tests/run_m4pkg1_tests.py`（两阶段验收入口底座）<br>`docs/M4/game_adapter/`（S1 层内详细设计记录） | S1 内部详细设计获用户审批；`AC-01`（静态 AST 基线）、`AC-03`、`AC-04` 全绿；`run_m4pkg1_tests.py` 退出码 `0`；跨模型阶段评审 `PASS` | `✅ 已完成` | 详情见 [`M4-Pkg1-S1任务进度.md`](M4-Pkg1-S1任务进度.md) 与 [`M4-Pkg1-S1验收要求.md`](M4-Pkg1-S1验收要求.md)：`S1-Plan`~`S1-V1` 全闭环，`run_m4pkg1_tests.py --strict-all` `375 passed`（`AST: 12/0` 零告警）、`--with-regression` 6 套上游回归全 `exit=0`（`1044 passed`），`Codex / gpt-6.3-astra high` 源码 R3 + 测试 R4 独立复审均 `VERDICT: PASS`（`0/0/0`），`S1-AC-01`~`S1-AC-08` 全签收 | 2026-12-13 |
| **`S2`** | **阶段 ②：感知与纯内存视觉层（`Layer 1`）** | `S1 ✅` | `src/civ5_agent_console/orchestrator/game_adapter/`（Layer 1 模块与渐进导出）<br>`tests/m4/game_adapter/`（Layer 1 单测）<br>`docs/M4/game_adapter/`（S2 层内详细设计记录） | S2 内部详细设计获用户审批；`ShortCodeResolverPort` 逐符号对齐；`AC-01`、`AC-05`、`AC-06` 全绿；`run_m4pkg1_tests.py` 退出码 `0`；跨模型阶段评审 `PASS` | `✅ 已完成` | [专项验收](M4-Pkg1-S2验收要求.md) 9/9 通过，逐段评审及双路技术终审 `PASS` | 2026-12-14 |
| **`S3`** | **阶段 ③：对外双通道层（`Layer 2`）** | `S1 ✅`、`S2 ✅` | `src/civ5_agent_console/orchestrator/game_adapter/`（Layer 2 模块与 `__init__.py` 终版导出）<br>`tests/m4/game_adapter/`（Layer 2 通道 A/B 单测与真子进程集成测试）<br>`docs/M4/game_adapter/`（S3 层内详细设计记录） | S3 内部详细设计获用户审批；三大对外端口逐符号对齐；`AC-01`~`AC-10` 专项全绿；`run_m4pkg1_tests.py --strict-all` 退出码 `0`；跨模型阶段评审 `PASS` | `✅ 已完成` | 见 [S3 专项台账 §六](M4-Pkg1-S3任务进度.md)。`ef8af26` 的 S3-AC-01 至 S3-AC-10 均 PASS。C1/C2/C4 各 3745 项、C3+ 2741 项通过，均退出 0，零告警。C3− 零匹配退出 1，C2/C4 节点差集为 0，H1 退出 0。[Codex R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A440220d9-9e1c-441c-b7ac-17198bedd43f%3Adelegate-task%3Am4-pkg1-s3-v1-7-r2-review-codex-01)、[Opus 5.5 R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A5ca23e81-041c-4d7d-a989-cddbbc92f3c2%3Adelegate-task%3Am4-pkg1-s3-v1-7-r2-review-opus-03) | 2026-12-18 |
| **`S4-A`** | **阶段 ④（上篇）：`M4-Pkg1` 专项全量验收与契约对账** | `S1`~`S3` 全部 `✅` | 对照 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) 核验 `AC-01` ~ `AC-10`（及 `AC-11` Pkg1 部分） | `run_m4pkg1_tests.py` 默认、`--strict-all` 及命中型 `-k` 筛选全绿退出码 `0`（零警告），且负向无匹配 `--filter` 按契约返回非零退出码；`pytest -v -W error tests/m4/game_adapter` 全绿；三端口 `inspect.signature` 逐符号对账与 100% 中文 docstring 签收 `✅` | `✅ 已完成` | 候选版 `fe8d791` 经 `V1` 独立重验（`EV-V1R-4`、`EV-V1R-5`）通过，`3814/51` 且六方向零差集。`C3-` 零匹配由 pytest 退出码 `5` 归一化为 `1`，符合契约预期。`Z1-1` 完成 `H1 A/B/C`（`0/0/0`）和包级回写，`Z1-2` 执行 `H1Z` 终审。`AC-02`～`AC-10` 为 `✅ 通过`，`AC-01`、`AC-11` 为 `🔶 S4-A 分项通过（待 S4-B）`，`AC-12` 保持 `⏳ 待验收`。见 [专项台账](M4-Pkg1-S4A任务进度.md)。 | 2026-12-23 |
| **`S4-B`** | **阶段 ④（下篇）：全仓上游零回归与基线 `8ec5f08` 审计** | `S4-A ✅` | 对照 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) 核验 `AC-01`、`AC-11`、`AC-12`（审计部分） | 上游 6 套验收脚本、`run_m4pkg1_tests.py --with-regression` 与根目录默认 `pytest` 全部退出码 `0`；基于 `8ec5f08` 逐提交历史与净差异核验封版目录 100% 零改动且 `data/` 无残留 | `✅ 已完成` | P1-CR-04 已闭环，联跑 3814+699、全仓 4513 全绿零污染，双层审计与 V1 独立重验 `PASS @06b5afe`。S5 沿用 `$cr04v13=38988e8`，详见 [M4-Pkg1-S4B任务进度.md](M4-Pkg1-S4B任务进度.md) 与 [XZ1](M4-Pkg1-S4B-附录-Z1-总结与回写审计.md)。 | 2026-12-27 |
| **`S5`** | **阶段 ⑤：结项结论、上位文档更新与《`M4-Pkg1功能与调用接口说明书`》** | `S4-A ✅`、`S4-B ✅` | `docs/M4/game_adapter/M4-Pkg1功能与调用接口说明书.md`<br>`docs/M4/game_adapter/M4-Pkg1验收要求.md`（终版签收）<br>`docs/M4/game_adapter/M4-Pkg1任务进度.md`（结项更新）<br>`docs/M4/docs/模块4设计进度.md`（回写 `M4-Pkg1 ✅` 与会话日志；如涉跨包文字澄清按需登记 `M4-SYNC-*`） | `AC-12` 全量签收；说明书经跨模型复审 `PASS`；出具正式结项结论报告 | `⏳ 待启动` | — | — |

---

## 四、 M4-Pkg1 三层宏观架构指导与各阶段边界要求

> [!NOTE]
> **颗粒度约束**：本节仅规定 `Layer 0`、`Layer 1`、`Layer 2` 的**职责切线、排除边界、消费与提供的接口锚点、前置依赖与涉及文件边界**，**严禁在顶层锁死各层内部的私有模块命名、内部辅助类字段、渲染配色像素细节或单层子步骤排期**。进入 `S1` / `S2` / `S3` 时，由对应会话先编制该层内部详细设计文档交用户审查批准。

### 4.0 包级单向依赖拓扑与全局红线

```mermaid
flowchart TB
    subgraph Upstream["上游只读契约与封版基线（100% 零改动）"]
        Schemas["schemas/*.py<br/>(orchestrator, llm, common 及 M2 域 DTO)"]
        Ports["orchestrator/ports.py<br/>(3 个对外 Port + MediaAssetStorePort + 异常体系)"]
        M2Subproc["已封版 M2 civ5-mcp<br/>(标准 MCP 协议：stdio 子进程 / streamable-http)"]
    end

    subgraph GameAdapter["orchestrator/game_adapter/（严格单向无环垂直栈）"]
        L2["S3 · Layer 2：对外双通道层<br/>实现 DeterministicGamePort (+ 快照扩展) & AgentReadOnlyToolsPort<br/>（自动核销 confirm_token · 共享只读白名单 · 故障二分）"]
        L1["S2 · Layer 1：感知与纯内存视觉层<br/>实现 ShortCodeResolverPort + MCP 分页拉图/态势聚合 +<br/>Pillow 纯内存六边形渲染 + MediaAssetStorePort 落盘"]
        L0["S1 · Layer 0：协议与翻译底座层<br/>MCP 单协程独占 Owner Task 会话 (stdio + http) +<br/>M2 响应强类型解包与业务态/自愈/故障分层"]
    end

    L2 -->|"态势同步 / 局部看图 / 短码解析"| L1
    L2 -->|"写指令 / 战术候选 / 清障 / 跨回合 / 只读透传 / 快照扩展"| L0
    L1 -->|"MCP 分页拉图与态势查询"| L0
    L1 -->|"put_png 落盘换取 ImageRefDTO"| Ports
    L0 -->|"标准 MCP 协议通信"| M2Subproc
    L0 --> Ports
    L2 --> Ports
    Ports --> Schemas
```

* **全包静态依赖红线（`M4-R01` / `M4-R02` / `M4-R08`）**：
  1. 严禁直接、相对或动态导入 `civ5_agent_console.mcp_server.*`、`civ5_agent_console.llm_gateway.*`、`langgraph`、`textual`、`cli_console.*` 或兄弟子包 `orchestrator.{foundation,agent_graph,control_plane}.*`；
  2. 严禁以任何方式调用后台评判 CLI `civ5-mcp oracle-snapshot`；
  3. 严禁调用 `print()` 或直接访问 `sys.stdout`；
  4. 层间单向无环：`Layer 0` 严禁导入 `Layer 1` 或 `Layer 2`（且 `Layer 0` 不依赖 `PIL`）；`Layer 1` 严禁导入 `Layer 2`；
  5. 保持 `civ5_agent_console`、`orchestrator`、`orchestrator.ports` 顶层导入零急切加载 `mcp` 与 `PIL`。

---

### 4.1 阶段 `S1`（阶段 ①）：协议与翻译底座层（`Layer 0`）

* **定位与主要功能职责**：
  1. **MCP 单协程独占会话托管（Owner Task）**：按 `P1-D1` 同构支持 `stdio`（默认托管 `civ5-mcp` 子进程）与 `streamable-http`（可选配置 URL），在单一常驻后台 Owner Task 内独占持有 MCP `ClientSession` 生命周期并通过内部异步队列串行化所有并发 Tool 调用；关闭时由 Owner Task 自身安全退出 `anyio` CancelScope 并完整回收子进程，杜绝跨 Task 取消异常与僵尸进程。
  2. **M2 响应强类型解包与错误/自愈分层翻译**：统一解析 MCP `CallToolResult`，准确识别 M2 正常业务载荷与受控业务态（`ConfirmRequiredDTO`、`ReadOnlyBlockedDTO`、`EndTurnResultDTO(status="BLOCKED")`、`NextTurnSyncResultDTO(timed_out=True)`），将参数/前置业务拒绝翻译为结构化可自愈业务错误结果，将进程退出、管道 EOF、`BRIDGE_UNAVAILABLE`、`RPC_TIMEOUT`、载荷损坏等不可自愈传输故障翻译为脱敏的 `GameAdapterFaultDTO` / `GameAdapterFaultError`。
* **明确排除边界**：
  * 不负责短码（`U*/E*/C*/X*/S*`）分配与解析、`Pillow` 图像渲染、`MediaAssetStorePort` 调用；
  * 不负责高危两步 `confirm_token` 的自动二次确认业务编排与通道 B 角色白名单裁剪（归 `Layer 2`）；
  * 不得进程内导入 `mcp_server.*` 或调用 `oracle-snapshot`。
* **用到的接口（Consumed）**：
  * 标准 `mcp` Python SDK 客户端接口（`stdio` 与 `streamable-http`）；
  * `schemas/{common,bridge,game_state,actions,world_map,city_gov,domestic,diplomacy,world_systems,orchestrator}.py` 中的只读 DTO；
  * `orchestrator/ports.py` 中的 `GameAdapterFaultError`、`OrchestratorConfigError`、`redact_orchestrator_secrets`。
* **需要提供的接口（Provided，面向 `Layer 1` 与 `Layer 2` 的跨层内部契约）**：
  * 会话生命周期控制接口（启动、健康/关闭态查询、幂等异步 `aclose()`）；
  * 串行化 Tool 调用接口：接收工具名、参数字典与可选超时，返回统一跨层解包结果（区分正常载荷、`ConfirmRequiredDTO`、`ReadOnlyBlockedDTO`、可自愈业务拒绝与纠偏提示），不可自愈传输/协议故障则抛出脱敏 `GameAdapterFaultError`。
  * *（具体类名、内部数据结构、重试/超时默认值与详细错误翻译表留待 S1 专项会话详细设计确定。）*
* **前置依赖项**：硬前置 `M4-C0 ✅`、已封版 M2 `civ5-mcp`（及 `data/snapshots/` 离线快照）、`mcp>=2.0`、`anyio>=4.0`；零其他子包依赖。
* **涉及的头文件/契约锚点与目录边界**：
  * 只读契约锚点：`orchestrator/ports.py`、`schemas/*.py`、`docs/M2/模块2功能与调用接口说明书.md`；
  * 交付目录边界：`src/civ5_agent_console/orchestrator/game_adapter/`（包 `__init__.py` + Layer 0 模块）、`tests/m4/game_adapter/`（Layer 0 测试）、`tests/run_m4pkg1_tests.py`（搭建两阶段静态审计与 pytest 验收入口底座）。

---

### 4.2 阶段 `S2`（阶段 ②）：感知与纯内存视觉层（`Layer 1`）

* **定位与主要功能职责（遵循 `P1-D2` 与 `P1-D3`）**：
  1. **实体短码双向注册表（实现对外 `ShortCodeResolverPort`）**：覆盖五类实体（`U*` 我方单位、`E*` 可见敌军、`C*` 我方城市、`X*` 敌城、`S*` 城邦）；按 `P1-CR-01` / `M4-SYNC-04`，`ShortCodeEntryDTO.entity_id` 为严格非空无空白语义化字符串 `str`（单位含升级箭头、城市/城邦含未知人口 `(?)` 且禁填默认 `0`、城邦覆盖 `CUL/MIL/MAR/MER/REL/UNK` 六码），MCP 底层真实整数 ID 由 Layer 1 `parse_entity_raw_id(entry) -> int` 反解；`resolve_entity(ref: str | int, ...)` 保持 `ports.py` 零改动，兼容短码（大小写规范化）、当前/历史语义串、M2 原生复合串及真实整数 `raw_id` 查询、严格执行 `expected_kind` 类型过滤（歧义或错配返回 `None`）及紧凑 Markdown 索引表输出；**严格执行 `P1-D3` 同 `game_id` 跨整局永久粘性单调递增不重置**（阵亡或退雾不回收复用旧号，仅切换 `game_id` 时重置），并严守迷雾合规（`REVEALED_FOG` 格绝不注册隐藏敌我单位）。
  2. **MCP 分页态势感知与聚合**：经 `Layer 0` 自动分页拉取全量已探明地图（遵守 M2 `get_explored_map` 单页上限 `<= 400`）与全局经济/概览/元数据态势，提炼紧凑全局标量文本摘要 `scalar_digest`（与无 HUD 空间图互补）以及当前回合我方存活单位快照 `list[UnitSurvivalSnapshotDTO]`。
  3. **`Pillow` 纯内存尖顶六边形离屏渲染与资产落盘**：在纯内存中将地块地形地貌、`E/SE/SW` 规范三边河流、改良道路、国界、战争迷雾遮罩、可选 `TacticalOverlayEnum`（全部 8 类叠加层）与短码徽标绘制为合法 PNG 字节流（**严禁绘制全局数值 HUD 状态栏，迷雾格严禁泄露不可见单位**），并经构造期注入的 `MediaAssetStorePort.put_png` 落盘换取不可变 `ImageRefDTO`（支撑全景态势图与局部缩放/战术高亮看图）。
* **明确排除边界**：
  * 不负责任何游戏写指令执行、`confirm_token` 核销、清障/跨回合推进或通道 B 工具白名单分发（归 `Layer 2`）；
  * 不负责《文明 5》18/14 维 `Kev` 战术特征提取、规则快通道或高危动作分类（归 `agent_graph`）；
  * 严禁静态导入 `orchestrator.foundation`（仅面向 `ports.py` 的 `MediaAssetStorePort` 抽象编程，单测采用包内局部临时目录桩）。
* **用到的接口（Consumed）**：
  * `Layer 0` 提供的串行化只读 MCP 调用接口；
  * `orchestrator/ports.py` 中的 `MediaAssetStorePort`（构造期注入，单测局部 Mock）、`OrchestratorConfigError`；
  * `schemas/{orchestrator,world_map,game_state,common}.py` 中的地图、视口、叠加层、短码与存活快照 DTO；
  * `Pillow`（`PIL`）。
* **需要提供的接口（Provided）**：
  * **对外正式端口（锚定 `orchestrator/ports.py`）**：
    * `ShortCodeResolverPort.resolve_entity(ref: str | int, expected_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"] = "ANY") -> ShortCodeEntryDTO | None`（`ports.py` 零改动；兼容短码、语义串、M2 复合串及真实整数 `raw_id` 反查）
    * `ShortCodeResolverPort.format_index_markdown() -> str`
    * 模块辅助反解函数 `parse_entity_raw_id(entry: ShortCodeEntryDTO) -> int`（从五类语义串精确还原 MCP 底层真实整数 ID）
  * **面向 `Layer 2` 的跨层内部感知与看图接口**：
    * 全景态势同步感知接口：输入可选 `game_id_override`，完成分页拉图、短码刷新、标量摘要与存活快照提取、全景 PNG 渲染并经 `MediaAssetStorePort` 落盘，返回完整 `TurnSyncContextDTO`；
    * 局部缩放/战术高亮看图接口：输入 `game_id`、`turn_number`、视口规格 `MapViewportSpecDTO`（含叠加层开关及可选目标/路径高亮数据），完成局部渲染与落盘，返回 `(ImageRefDTO, list[ShortCodeEntryDTO])` 及可读视口摘要。
  * *（具体渲染几何尺寸、RGB 配色、字体/图标造型、缓存策略与层内子模块拆分留待 S2 专项会话详细设计确定。）*
* **前置依赖项**：硬前置 `S1（Layer 0）✅`、`M4-C0 ✅`、`Pillow>=11.0`；软依赖 `MediaAssetStorePort`（包内单测局部 Mock）。
* **涉及的头文件/契约锚点与目录边界**：
  * 只读契约锚点：`orchestrator/ports.py`（`ShortCodeResolverPort`、`MediaAssetStorePort`，100% 零改动）、`schemas/orchestrator.py`（注：仅在获批的 `S2-E0` 窗口完成 `P1-CR-01` / `M4-SYNC-04` 一次性受控修订，已于锚点 `beee221` 立即重新冻结，后续 `S2-E1`~`S5` 全周期零改动）、`schemas/world_map.py`、`schemas/game_state.py`；
  * 交付目录边界：`src/civ5_agent_console/orchestrator/game_adapter/`（Layer 1 模块与渐进导出）、`tests/m4/game_adapter/`（Layer 1 渲染/短码/分页单测）。

---

### 4.3 阶段 `S3`（阶段 ③）：对外双通道层（`Layer 2`）

* **定位与主要功能职责（遵循 `P1-D1`、`P1-D4`、`P1-D5` 及 `M4-R03` 决策 5）**：
  1. **通道 A —— 节点直调确定性游戏服务（实现对外 `DeterministicGamePort` + 快照扩展）**：
     * `sync_turn_context`：委托 `Layer 1` 执行完整全景同步感知与落盘，返回 `TurnSyncContextDTO`；
     * `get_tactical_candidates`：支持短码或整数 `unit_id`，经 `Layer 0` 聚合原生合法候选战损与可选批量 `preview_unit_path` 路径 ETA 预演，返回 `UnitTacticalSnapshotDTO`；
     * `execute_command`：覆盖全部 13 类 `AtomicCommandCategoryEnum` 写指令映射与短码/数字 ID 双兼容解引；**严格遵守 `M4-R03` 用户显式裁定——无条件信任 `agent_graph`，不接收 `HighRiskGrantDTO`，不做令牌预览漂移二次比对，一旦 M2 返回 `ConfirmRequiredDTO` 立即在内部无条件自动携带 `confirm_token` 完成二次确认核销闭环**；按 `P1-D5` 严格区分零副作用前置拒绝回执与 `GameAdapterFaultError`（精确标注 `confirmation_sent`）；
     * `scan_turn_blockers`：经 `Layer 0` 聚合扫描 24 类 `EndTurnBlockingTypes` 与待决攻城占领弹窗，返回 `list[TurnBlockerSummaryDTO]`；
     * `end_turn_and_wait_sync`：自动完成 `end_turn` 两步 `confirm_token` 确认与 `wait_for_next_turn(interrupt_on_diplo_prompt=True)` 监听（捕获外交弹窗时联动读取 `get_pending_diplo_prompt`），确定性收敛为四态 `TailSyncOutcomeDTO`；
     * `aclose`：有序关闭底层 `Layer 0` MCP 会话；
     * **快照测试扩展方法（`P1-D1`）**：在通道 A 具体实现类上额外提供快照保存/加载公开扩展方法（对应 M2 `save_turn_snapshot` / `load_turn_snapshot`）供外层测试与回放控制，**不改动已封版 `ports.py` 的 `DeterministicGamePort` Protocol**。
  2. **通道 B —— 模型受限纯游戏域只读工具集（实现对外 `AgentReadOnlyToolsPort`）**：
     * 按 `P1-D4` 向 `TIER1_ADVISOR` 与 `TIER2_CHIEF` 共享提供全量纯游戏域只读工具白名单（M2 原生只读工具短码兼容薄包装 + 委托 `Layer 1` 的局部缩放/战术高亮看图工具 + 服务端强制锁死 `evaluate_only=True` 的外交询价只读工具），保留 `role` 合法性校验；
     * 100% 物理隔离一切游戏写工具、快照/运维工具、编排虚拟工具（`submit_*`/`request_*`）与 `read_handoff_history`；
     * 将参数/短码/越权角色错误转化为 `ReadOnlyToolResultDTO(ok=False, is_infra_fault=False)` 可读自愈提示，底层不可自愈断连转化为 `ReadOnlyToolResultDTO(ok=False, is_infra_fault=True, fault=...)` 供子图收束至 `HumanGateNode`。
  3. **统一装配与包入口导出**：在 `orchestrator/game_adapter/__init__.py` 导出公开实现类与装配入口，确保三个对外端口共享同一底层 `Layer 0` 会话与 `Layer 1` 短码注册表。
* **明确排除边界**：
  * 不负责高危动作分类规则、`WorkDirective.high_risk_grants` 授权核验与三态消费记账（全归 `agent_graph`）；
  * 不负责编排虚拟提交/请示工具与 `read_handoff_history`（归 `agent_graph`）；
  * 不修改 `orchestrator/ports.py` 或任何已封版上游代码。
* **用到的接口（Consumed）**：
  * `Layer 0` 串行化 MCP 调用与会话管理接口；
  * `Layer 1` 全景/局部看图感知接口与 `ShortCodeResolverPort`；
  * `orchestrator/ports.py` 与 `schemas/{orchestrator,llm}.py`。
* **需要提供的接口（Provided，锚定 `orchestrator/ports.py`）**：
  * `DeterministicGamePort`（全部 6 个异步方法）+ 通道 A 实现类快照保存/加载公开扩展方法；
  * `AgentReadOnlyToolsPort`（`list_tool_specs`、`invoke_tool`）；
  * （连同 `Layer 1` 的 `ShortCodeResolverPort` 构成 `M4-Pkg1` 完整三大对外端口）。
  * *（具体指令分发路由表组织、只读工具精确命名/Schema 描述文案与装配工厂签名留待 S3 专项会话详细设计确定。）*
* **前置依赖项**：硬前置 `S1（Layer 0）✅`、`S2（Layer 1）✅`、`M4-C0 ✅`；软依赖 `MediaAssetStorePort`（单测局部 Mock）。
* **涉及的头文件/契约锚点与目录边界**：
  * 只读契约锚点：`orchestrator/ports.py`（`DeterministicGamePort`、`AgentReadOnlyToolsPort`、`ShortCodeResolverPort`）、`schemas/orchestrator.py`、`schemas/llm.py`；
  * 交付目录边界：`src/civ5_agent_console/orchestrator/game_adapter/`（Layer 2 模块与 `__init__.py` 终版导出）、`tests/m4/game_adapter/`（双通道单测与真实 `civ5-mcp` `MOCK` 子进程集成验收测试）。

---

### 4.4 阶段 `S4`（阶段 ④：全量验收测试）与阶段 `S5`（阶段 ⑤：结项与说明书）

* **阶段 `S4`（支持拆分为 `S4-A` 与 `S4-B`）**：
  * `S4-A`：运行 `tests/run_m4pkg1_tests.py`（默认、`--strict-all`、`-k/--filter`）与 `pytest -v -W error tests/m4/game_adapter`，核验 `AC-01` ~ `AC-10`（静态 AST 红线、层间单向依赖、三端口 `inspect.signature` 逐符号对账、100% 中文 docstring、真实 `civ5-mcp` `MOCK` 子进程双通道契约）；
  * `S4-B`：依次运行上游 6 套回归脚本、`run_m4pkg1_tests.py --with-regression` 与仓库根默认 `pytest`，并以 `8ec5f08` 为锚点执行逐提交历史与净差异封版零侵入审计，签收 `AC-01`、`AC-11`、`AC-12`（审计部分）。
* **阶段 `S5`（结项交付）**：
  * 编制并交付 `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1功能与调用接口说明书.md`（覆盖三层架构、MCP 双传输与超时配置、三大对外端口与快照扩展契约、整局粘性短码与空间渲染规范、13 类原子写指令与全量只读工具速查及面向下游子包的集成调用示例）；
  * 更新上位 [`模块4设计进度.md`](../docs/模块4设计进度.md)（将 `M4-Pkg1` 置为 `✅ 已完成` 并追加结项会话日志），完成 `M4-Pkg1验收要求.md` 全部 `AC-01`~`AC-12` 签收并出具正式结项结论。

---

## 五、 分阶段执行检查清单（Checklist）

### `Plan`：顶层五阶段分解与验收基线冻结
- [x] 阅读上位《模块4设计进度.md》《模块4设计说明.md》《模块4内部接口说明.md》与 `ports.py` / M2 接口说明书
- [x] 通过 `/grill-me` 逐分支与用户拍板锁定 `P1-D1` ~ `P1-D6` 六项顶层专项决策
- [x] 创建 `docs/M4/game_adapter/M4-Pkg1任务进度.md`（含五阶段划分、三层宏观边界指导与交接日志窗口区）
- [x] 创建 `docs/M4/game_adapter/M4-Pkg1验收要求.md`（制定 `AC-01` ~ `AC-12` 刚性验收条款）
- [x] 完成跨模型只读评审 `PASS`（或全部异议经用户确认）并经用户确认正式冻结验收要求 `v1.0`

### `S1`（阶段 ①）：协议与翻译底座层（`Layer 0`）
- [x] 在专项会话出具 `Layer 0` 内部详细设计计划（无实现代码）并获用户审批
- [x] 落地 `Layer 0` 代码（双传输 `stdio` + `streamable-http` 单协程 Owner Task 会话、M2 强类型解包与自愈/故障分层）
- [x] 搭建 `tests/run_m4pkg1_tests.py` 两阶段验收入口（AST 静态审计 + pytest）及 `Layer 0` 单元测试
- [x] 通过 `run_m4pkg1_tests.py` 全绿与阶段跨模型只读评审 `PASS`

### `S2`（阶段 ②）：感知与纯内存视觉层（`Layer 1`）
- [x] 在专项会话出具 `Layer 1` 内部详细设计计划（无实现代码）并获用户审批
- [x] 落地 `Layer 1` 代码（整局粘性 `ShortCodeResolverPort`、MCP 分页态势拉取、`Pillow` 尖顶六边形离屏渲染、无 HUD/迷雾合规、`MediaAssetStorePort` 落盘与标量/存活快照）
- [x] 补齐 `Layer 1` 单元测试（含离线快照渲染、8 类叠加层、跨回合短码粘性与局部 Mock 落盘）
- [x] 通过 `run_m4pkg1_tests.py` 全绿与阶段跨模型只读评审 `PASS`

### `S3`（阶段 ③）：对外双通道层（`Layer 2`）
- [x] 在专项会话出具 `Layer 2` 内部详细设计计划（无实现代码）并获用户审批
- [x] 落地 `Layer 2` 代码（通道 A `DeterministicGamePort` + 快照扩展、13 类写指令与 `confirm_token` 自动核销、严格故障二分、清障与四态跨回合同步；通道 B 共享白名单 `AgentReadOnlyToolsPort` 与 `evaluate_only=True` 锁死；包入口终版导出）
- [x] 补齐 `Layer 2` 双通道单元测试与真实 `civ5-mcp` `MOCK` 子进程（含 `--read-only` 实证）集成测试
- [x] 通过 `run_m4pkg1_tests.py --strict-all` 全绿与阶段跨模型只读评审 `PASS`

### `S4`（阶段 ④）：全量验收测试（`S4-A` / `S4-B`）
- [x] `S4-A`：完成 `run_m4pkg1_tests.py` 全模式、`pytest -v -W error`、三端口逐符号签名对账、100% 中文 docstring 审计并签收 `AC-01` ~ `AC-10`（按 `S4A-D5`，包级 `AC-02` ~ `AC-10` 已回写 `✅ 通过`，`AC-01` 与 `AC-11` 已回写阶段过渡状态 `🔶 S4-A 分项通过（待 S4-B）`，`AC-12` 保持 `⏳ 待验收`，详见 [专项台账](M4-Pkg1-S4A任务进度.md)）
- [x] `S4-B`：完成上游 6 套回归脚本、`--with-regression`、根目录默认 `pytest` 及基于 `8ec5f08` 的历史路径/封版零侵入审计并签收 `AC-01`、`AC-11`、`AC-12`（审计部分）。`AC-01`、`AC-11` 已通过，`AC-12` 为 `🔶 S4-B 审计通过（待 S5）`。

### `S5`（阶段 ⑤）：结项结论、上位文档更新与功能/调用接口说明书
- [ ] 交付 `docs/M4/game_adapter/M4-Pkg1功能与调用接口说明书.md` 并通过跨模型复审 `PASS`
- [ ] 更新上位 `docs/M4/docs/模块4设计进度.md`（回写 `M4-Pkg1 ✅` 与结项会话日志）
- [ ] 终版签收 `M4-Pkg1验收要求.md` `AC-01` ~ `AC-12`，更新本文档结项状态并向用户出具正式结项结论

---

## 六、 待审批验收/契约变更申请台账（仅特殊例外时使用）

> [!CAUTION]
> 开发与验收阶段严禁私自修改 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) 或已封版 `orchestrator/ports.py` / `schemas/*.py`。如遇客观不可抗力确需调整，必须先在本表登记原因与备选方案，**暂停修改并等待用户显式书面审批**后方可生效。

| 申请编号 | 提出日期 / 会话 | 涉及文档或契约条款 | 变更原因与客观证据 | 建议方案 | 审批状态 |
| :---: | :---: | :--- | :--- | :--- | :---: |
| **`P1-CR-01`**<br>（关联 `M4-SYNC-04`） | 2026-12-13 / `S2-Plan`（落地于 `S2-E0`） | `schemas/orchestrator.py`（仅 `ShortCodeEntryDTO.entity_id`）、`tests/m4/test_m4c0_orchestrator_schemas.py`、`tests/m4/foundation/test_media_asset_store.py`、`M4-Pkg1验收要求.md`（升版 `v1.1`）、`模块4设计进度.md`（§4.3）、`模块4内部接口说明.md`（§2.3/§3.2.1） | 纯整数 `entity_id` 无法独立表达实体归属、兵种升级演变、城市/城邦未知人口与城邦类型短码，直接削弱多模态态势与短码表的语义锚定能力；同时 `ports.py` 已有 `resolve_entity(ref: str \| int)` 且 `media_asset_store.py` 已有 Pydantic 校验失败转 `MediaAssetNotFoundError` 链路，无需改动端口或存储实现 | 仅在 `S2-E0` 窗口将 `ShortCodeEntryDTO.entity_id` 改为严格非空无空白 `str`（拒绝 `int`/`bool`/`bytes`/`None`/空串及空白，统一抛 `ValueError`），旧整数 `.meta.json` 触发 `MediaAssetNotFoundError` 且零静默迁移；同步两份单测与四份上位文档，上位验收升版 `v1.1` 并于完工提交 `beee221` 立即重新冻结（`ports.py` 与 `foundation/` 100% 零改动） | ✅ 已批准并落地再冻结（2026-12-13 用户书面批准；`S2-E0` 锚点 `beee221`；`AGY / Gemini 4 Neon medium` 跨 Provider 终审 `PASS`） |
| **`P1-CR-02`**<br>（关联 `E3-protocol`） | 2026-12-15 / E3 | `src/civ5_agent_console/orchestrator/game_adapter/protocol.py` | 框架前拒长载荷经截断与脱敏后，真实回包与手工伪造回包在 8 个公开字段上可能同构 | 保持 `McpToolCallOutcome` 严格原 8 个公开字段，仅增 `weakref_slot=True`、弱引用凭证注册表及 `is_verified_framework_precheck_outcome` 核验所需最小实现 | ✅ 2026-12-15 用户书面特批，锚点 `2d1c52d`，随 E3 签结关闭 |
| **`P1-CR-03`**<br>（关联 `E7-mock-diplo`） | 2026-12-16 / E7 | `src/civ5_agent_console/mcp_server/_mock_v2_diplo.py`、`tests/m2/test_m2v2_wpd_diplomacy.py` | MOCK 询价回写外交暂存态并返回 `applied=True`，与 S3 AC-09 冲突 | 仅修复 `propose_or_execute_deal` 询价零副作用并返回 `applied=False`，补齐对应回归断言 | ✅ 2026-12-16 用户书面特批，锚点 `eb0386f`，随 E7 签结关闭。依 2026-12-25 用户书面裁定，2026-12-26 于 `S4-B E0` 将两单文件豁免及自锁三规则写入上位 `v1.2`（`28b38b2`） |
| **P1-CR-04**<br>（关联 S4B-E2-logging） | 2026-12-26 / S4-B E2 熔断 | `tests/m2/test_m2v2_human_gui_parity_e2e.py`、`tests/m2/test_m2v2_wpf_oracle_cli.py`、`M4-Pkg1-S4B验收要求.md`（升版 `v1.1`）、`M4-Pkg1验收要求.md`（待 `CR04-A` 升版 `v1.3`） | `S4-B` 首轮 `E2`（`066664c`，拒绝 `f3e0009`）单进程全仓 `pytest` 4513 收集 / 4495 通过 / 18 失败且伴随 222 次关闭流异常；根因为 M2 两测试 5 函数 9 处同进程调用 `cli_main` 触发 `mcp_server/cli.py` `_configure_logging()` 永久将父 logger `mcp` 设为 `WARNING` 并绑定 `capsys` 已关闭流至 root handler，屏蔽后续 M4 测试真实 MCP SDK DEBUG 日志（`M4-Pkg1` 生产代码与业务断言零缺陷） | 采用**方案 A**（备选方案 B 为新增 `tests/m2/conftest.py` 日志隔离 fixture）：仅将上述 2 份 M2 测试中 9 处 `cli_main` 调用迁移为 `python -m civ5_agent_console.mcp_server` 独立 CLI 子进程，零改动生产源码、`G-07` 封版目录及 `fe8d791` 包内路径，收口于唯一提交 `$cr04`（`7d72733`）并受控升版 `F v1.1`/`A v1.3` 后重跑 `E1-R2` 与 `E2` | ✅ 2026-12-26 用户书面批准方案 A 与受控升版；唯一修复提交 7d72733 已获 Opus 5.5 High 独立验收 PASS，F v1.1（fb28f2d）已冻结，申请已登记（14ed649），A v1.3（38988e8）独立异构验收 PASS，已落地自锁，CR04-B 待独立复核 |

2026-12-17，用户书面批准方案 2B，将 `M4-Pkg1-S3验收要求.md` 受控升版至 v1.1 候审稿，在 H1 纳入上述两项已闭环特批的精确审计口径。上位 `M4-Pkg1验收要求.md` 零改动。 依 2026-12-25 用户书面裁定，2026-12-26 于 `S4-B E0` 将 `P1-CR-03` 精确豁免正式写入上位 `M4-Pkg1验收要求.md` `v1.2`（锚点 `28b38b2`），并确立自锁三规则。 2026-12-26，依用户书面批准的 `P1-CR-04` 方案 A，`A v1.3` 已落地，`S4-B` 与 `S5` 共用自锁锚点 `38988e8`，`P` 自 `CR04-B` 登记提交起锁定。

---

## 七、 各会话交接日志窗口区（Session Log）

### 交接窗口 `Session 0` — 2026-12-12（`Plan`：`M4-Pkg1` 五阶段顶层分解与验收基线草案制定）
* **认领阶段**：`Plan`（M4-Pkg1 顶层五阶段分解、宏观边界指导与验收基线制定）
* **阶段结果**：`✅ Plan 已完成（Codex gpt-6.2-sol medium R2 全量复审 VERDICT: PASS，0×P0 / 0×P1 / 0×P2，基线 8ec5f08；用户已确认正式冻结 M4-Pkg1验收要求.md v1.0），下一阶段进入 S1`
* **实测与评审记录**：
  * R1 异构只读评审（`Codex / gpt-6.2-sol medium`）：`REJECT`（2×P1 + 1×P2：修正 `AC-09` 中封版 M2 `propose_or_execute_deal` 与 `--read-only` 守卫的实证分工、收紧 `AC-08` & `P1-D5` 二次确认起全故障抛 `GameAdapterFaultError(confirmation_sent=True)`、对齐 `S4-A` 负向 `--filter` 非零退出码门禁），全部 3 项 100% 采纳修复；
  * R2 异构只读全量复审（`Codex / gpt-6.2-sol medium`）：**`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，基线 `8ec5f08`，核验除两份新增文档外其余文件零改动）。
* **完成事项**：
  1. 查阅上位《模块4设计进度.md》《模块4设计说明.md》《模块4内部接口说明.md》、`orchestrator/ports.py`（基线 `HEAD = 8ec5f08`）及 M2 接口说明书，核实 `M4-C0` 与 `M4-Pkg4` 均已结项且无指向 `game_adapter` 的 `OPEN` 工单；
  2. 调用升级后的规划器 `AGY / Gemini 4 Carbon (medium)` 完成只读顶层分析，并通过 `/grill-me` 与用户逐项拍板锁定全部 6 项专项决策：
     * `P1-D1`：Layer 0 双传输同构（`stdio` + `streamable-http`），快照保存/加载作为通道 A 实现类公开扩展方法开放（不改 `ports.py`），运维工具严禁暴露给通道 B；
     * `P1-D2`：采用严格单向垂直依赖栈 `Layer 2 → Layer 1 → Layer 0`，`Layer 1` 直接单向依赖 `Layer 0` 与 `MediaAssetStorePort`，包揽分页拉图 → 短码刷新 → 纯内存 Pillow 渲染 → `put_png` 落盘全链路；
     * `P1-D3`：同 `game_id` 跨整局永久粘性单调递增不重置短码（仅切换 `game_id` 重置）；
     * `P1-D4`：通道 B `TIER1_ADVISOR` 与 `TIER2_CHIEF` 共享全量纯游戏域只读工具白名单（保留 `role` 校验、100% 零写操作、外交询价强制锁死 `evaluate_only=True`）；
     * `P1-D5`：`execute_command` 确定性前置拒绝返回 `CommandExecReceiptDTO(ok=False, side_effect_committed=False)`，传输/超时/载荷损坏及二次 `confirm_token` 阶段故障抛 `GameAdapterFaultError`（精确标注 `confirmation_sent`）；
     * `P1-D6`：目录级交付白名单 + `ports.py`/封版目录 100% 零改动 + 进入 `S1`/`S2`/`S3` 前各层先出内部详细设计审批 + 每层阶段跨模型评审门禁 + `S4-A`/`S4-B` 分批全量验收；
  3. 创建 `M4-Pkg1任务进度.md` 与 `M4-Pkg1验收要求.md`（严守“不越界限制 Layer 0/1/2 内部详细设计”原则）。
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1任务进度.md`
  * `[NEW]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1验收要求.md`
* **交接给下一会话的接力起手指令（待 `Plan` 评审冻结后认领 `S1`）**：
  1. 先读本文档 §一～§四（`S1` Layer 0 边界要求）与冻结版 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)（重点 `AC-01`、`AC-03`、`AC-04`、`AC-10`）；
  2. **先规划后编码**：针对 `Layer 0` 出具内部详细设计（列明模块拆分、配置/状态变量、会话 Owner Task 状态机、跨层接口签名与错误分类伪码，不列具体实现代码），交用户审批确认；
  3. 获批后编码落地 `Layer 0`、`tests/run_m4pkg1_tests.py`（两阶段验收入口底座）与 `Layer 0` 单测，经跨模型只读评审 `PASS` 后更新本文档并交接至 `S2`。

---

### 交接窗口 `Session 1` — 2026-12-13（`S1` 结项：`Layer 0` 协议与翻译底座层全量验收签收与交接至 `S2`）
* **认领阶段**：`S1`（阶段 ①：协议与翻译底座层 `Layer 0` + `tests/run_m4pkg1_tests.py` 两阶段验收入口底座，详见子台账 [`M4-Pkg1-S1任务进度.md`](M4-Pkg1-S1任务进度.md) `Session 0` ~ `Session 6`）
* **阶段结果**：`✅ S1 已完成并正式结项（S1-AC-01 ~ S1-AC-08 全量签收通过，Codex gpt-6.3-astra high 终版源码 R3 + 测试 R4 独立复审均 VERDICT: PASS 0×P0/0×P1/0×P2，下一阶段进入 S2）`
* **交付产物清单（相对 `Civ5AgentBridge/`，100% 落入 `P1-D6` 白名单）**：
  * **Layer 0 源码（11 项公开导出，零 `PIL` 依赖，100% 中文 docstring）**：
    * `src/civ5_agent_console/orchestrator/game_adapter/__init__.py`
    * `src/civ5_agent_console/orchestrator/game_adapter/config.py`（双传输不可变配置、≥29 类反例 + HTTP Header/URL/`env` 控制字符与 `=` 强校验、RFC 9110 `HTAB` 与 `Bearer\t` 兼容、全链路敏感配置防泄漏）
    * `src/civ5_agent_console/orchestrator/game_adapter/protocol.py`（M2 双路径强类型解包、四态 `McpToolCallOutcome`、四类受控业务态零误判、`save_turn_snapshot` 标量兼容、四级错误分类含未知码 Fail-Closed、100% 凭证脱敏与中文 `remediation_hint`）
    * `src/civ5_agent_console/orchestrator/game_adapter/mcp_session.py`（单协程 Owner Task 双传输 `stdio`/`streamable-http` 同构会话、串行队列与背压限流、`FAULTED` 在途雪崩排空与严禁静默重启、显式 `reconnect()` 清理旧代重建、跨 Task 并发幂等 `aclose()` 与 Windows 进程回收）
  * **两阶段验收入口与 Layer 0 测试套件（共 `375` 例）**：
    * `tests/run_m4pkg1_tests.py`（`.venv` 自举、AST 红线/单向依赖/100% 中文 docstring/干净子进程零急切加载、`--strict-all`、`-k/--filter` 零匹配归一 `1`、`--with-regression` 联动 6 套上游回归）
    * `tests/m4/game_adapter/__init__.py`
    * `tests/m4/game_adapter/test_layer0_config_protocol.py`（`323` 例）
    * `tests/m4/game_adapter/test_layer0_session_unit.py`（`23` 例）
    * `tests/m4/game_adapter/test_layer0_integration.py`（`29` 例，真实 `civ5-mcp` `MOCK` `stdio` + `127.0.0.1 streamable-http` 双传输、Windows OS 级 PID 树回收与 `WinError 5/87` 竞态回归）
  * **S1 专项规划与签收台账**：
    * `docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`、`docs/M4/game_adapter/M4-Pkg1-S1验收要求.md`（`S1-AC-01`~`S1-AC-08` 全签收）
* **终版实测与审计证据**：
  * `run_m4pkg1_tests.py` 默认（`375 passed`, `exit=0`）、`--strict-all`（`375 passed`, `-W error` 零告警, `exit=0`）、`-k "test_layer0"`（`375 passed`, `exit=0`）、负向 `--filter "__nonexistent_s1_case__"`（`exit=1`）、`--with-regression`（阶段 1 `4/0`、阶段 2 `375 passed`、阶段 3 6 套上游回归 `M2`/`M3`/`M4-P1`/`M4-P2`/`M4-C0`/`M4-Pkg4` 全 `exit=0`，合计 **`1044 passed`**）；
  * 双锚点零侵入：`8ec5f08` 保护目录与封版契约（含 `ports.py`/`schemas/`/`mcp_server/`/`llm_gateway/`/`foundation/`/`mod/`/`pyproject.toml`）净差异 `= 0`；冻结版 `M4-Pkg1验收要求.md` 净差异 `= 0`；无 `tests/m4/fakes/`；零 `civ5-mcp` 孤儿进程；`data/` 零残留（注：联测期间封版上游 M2 WP-E `test_wpe_mock_fog_of_war_state_machine_and_snapshot_roundtrip` 会向 `data/snapshots/` 落盘 1 份未跟踪临时快照，S1 自身写入为 `0`，已在验证未跟踪属性后清理且未触碰任何已跟踪文件或封版测试）。
* **交接给下一会话的接力起手指令（认领 `S2`：阶段 ② 感知与纯内存视觉层 `Layer 1`）**：
  1. 阅读本文档 §一、§二（重点 `P1-D2`、`P1-D3`）、§三、§4.2，冻结版 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)（重点 `AC-01`、`AC-05`、`AC-06`、`AC-10`），以及 `S1` 已交付的 Layer 0 公开接口（`McpSessionManager`、`McpToolCallOutcome`、`McpOutcomeKind`）与只读锚点 `orchestrator/ports.py`（`ShortCodeResolverPort`、`MediaAssetStorePort`）；
  2. **先规划后编码**：在 `S2` 专项规划会话出具 `Layer 1` 内部详细设计（模块拆分、整局粘性短码注册表数据结构、分页拉图聚合流程、`Pillow` 尖顶六边形纯内存渲染与 8 类叠加层设计、面向 `Layer 2` 的跨层感知/局部看图签名，零具体实现代码）及 `S2` 专项验收要求，经评审与用户审批冻结后再进入 `S2` 编码；
  3. 同步规划 `tests/run_m4pkg1_tests.py` 的 `LAYER_1_MODULES` 登记与阶段 1 导入边界更新（允许 `Layer 1` 导入 `PIL` 与 `Layer 0`，保持 `Layer 0` 零 `PIL`、顶层包零急切加载 `PIL`、`Layer 1` 零导入 `Layer 2` 与 `orchestrator.foundation`）。

---

### 交接窗口 `Session 2` — 2026-12-13（`S2-E0`：前置受控契约变更 `P1-CR-01` / `M4-SYNC-04` 落地与 `v1.1` 再冻结）
* **认领阶段**：`S2-E0`（`S2` 前置受控契约变更窗口，详见子台账 [`M4-Pkg1-S2任务进度.md`](M4-Pkg1-S2任务进度.md) `Session 1`；`S2` 整体仍在进行中，尚未结项）
* **阶段结果**：`✅ S2-E0 已完成并立即重新冻结（再冻结锚点 Commit A = beee221 / beee221774cdb4ee64fe922a2c7eb39eca65ab66；AGY / Gemini 4 Neon medium 独立跨 Provider 只读终审 VERDICT: PASS 0×P0/0×P1/0×P2），下一阶段进入 S2-E1`
* **审批与特批差异审计**：
  * 依据 2026-12-13 用户书面批准的 `P1-CR-01` / `M4-SYNC-04`，严格仅在 Commit A（`beee221`）定点修订 6 份再冻结文件（`+172/-19`）：
    1. `src/civ5_agent_console/schemas/orchestrator.py`（仅 `ShortCodeEntryDTO.entity_id: str` 契约、独立 `mode="before"` 严格非空无空白校验抛 `ValueError` 与中文 docstring；共享 `_validate_non_blank_str` 及其他 DTO 零改动）；
    2. `tests/m4/test_m4c0_orchestrator_schemas.py`（同步样本、JSON Schema、五类语义串含升级箭头与城市/城邦未知人口、18 类非法值与嵌套 DTO 往返）；
    3. `tests/m4/foundation/test_media_asset_store.py`（同步样本、冷启动与落盘 JSON 核验、新增旧整数 `.meta.json` 冷启动触发 `MediaAssetNotFoundError(reason="meta_file_corrupted")` + `ValidationError` 异常链 + `list_turn_assets` 跳过 + 磁盘字节零改写回归测试）；
    4. `docs/M4/game_adapter/M4-Pkg1验收要求.md`（受控升版 `v1.1`：冻结声明、§一、`AC-05.1`、`AC-12.1`、§三 `S4-B` 分层再冻结审计与 §五留痕，其余条款与 §四签收表 100% 零改动）；
    5. `docs/M4/docs/模块4内部接口说明.md`（§2.3 与 §3.2.1 同步语义串、整数反解与旧资产拒绝规则，端口签名不变）；
    6. `docs/M4/docs/模块4设计进度.md`（§4.3 追加 `M4-SYNC-04`）。
  * `orchestrator/ports.py`、`orchestrator/foundation/`、`orchestrator/game_adapter/`、其他 `schemas/*.py`、冻结版 `M4-Pkg1-S2验收要求.md` 及 `data/` 100% 零改动。
* **实测与评审证据**：
  * `python Civ5AgentBridge\tests\run_m4c0_tests.py --strict-all`：exit `0`（阶段 1 通过 10 项，`103 passed`）；
  * `python Civ5AgentBridge\tests\run_m4pkg4_tests.py --strict-all`：exit `0`（阶段 1 通过 5 项，`207 passed`）；
  * `python Civ5AgentBridge\tests\run_m4pkg1_tests.py` 默认 & `--strict-all`：exit `0`（阶段 1 通过 4 项，`375 passed`，`-W error` 零告警）；
  * 内部子段评审（`Codex / gpt-6.2-sol medium`）：`E0-A` `PASS`、`E0-B` `PASS`（复跑 105 passed）、`E0-C` R1 `REJECT`（1×P2 补齐城邦未知人口 `MAR:23(?)` 及禁填默认 `0`，已修复闭环）；
  * 终版跨 Provider 异构只读评审（`AGY / Gemini 4 Neon medium`）：**`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，6 项门禁全通，准予 Commit A 再冻结与 Commit B 登记真实 SHA `beee221`）。
* **下一接力指引**：继续 `S2` 子台账 [`M4-Pkg1-S2任务进度.md`](M4-Pkg1-S2任务进度.md)，开启新会话认领 **`S2-E1`（粘性短码注册表、五类语义串与摘要）**，严守 `beee221` 六文件再冻结约束。

### 交接窗口 `Session 3` — 2026-12-14（`S2` 结项与交接）

* `S2 ✅`。用户特批的四文件修复已再冻结，上位契约与验收基线无变化。实测及技术终审见[专项台账](M4-Pkg1-S2任务进度.md) `Session 8`。
* `S3` 待启动。先按 §4.3 提交双通道详细设计，获批后编码。

### 交接窗口 `Session 3` — 2026-12-18（S3 结项与交接至 S4-A）

* **S3 专项签收**　详见 [S3 专项台账 §六](M4-Pkg1-S3任务进度.md)「V1 专项签收索引」。专项验收 v1.1 冻结 SHA-256 为 `23DC8B72F508E9B5AC73DF285B82128B4FCFF5831AA2D1BC32560C70F7E0A33B`。2026-12-18，两路就同一受审提交 `ef8af26` 逐项签收 S3-AC-01 至 S3-AC-10，10/10 PASS。
* **V1-7-fix 进程清理整改**　`5be90d8` 新增 `tests/m4/game_adapter/_layer2_process_guard.py`，用同一进程句柄核对创建时间并按创建时间过滤进程树。`test_layer2_process_guard.py` 新增 6 项单测并登记至 `tests/run_m4pkg1_tests.py`。5 个 T2 测试文件（`c9a86ab`）和 4 个 E 系列集成测试文件（`2f0f501`）已迁移，整改联合验收通过。
* **实测与审计**　2026-12-18 V1-5 R3b（`d8a2558`）C0/C1/C2/C3+/C4/H1 均退出 0。C1/C2/C4 各收集并通过 3745 项，C2 与 C4 节点差集为 0。C3+ 通过 2741 项，取消选中 1004 项。C3− 仅因 3745 项均无匹配退出 1。各轮测试零告警，全仓及 `data/` 清单差集均为 0，MCP 进程前后均为 0，凭据扫描零命中。C3+ 与 C3− 各收集 3745 项，分别实跑 2741 项和 0 项。C2/C4 实跑 stdio 与 streamable-http 双模式真 MOCK。H1 已核对历史与净差异及 E3-protocol、E7-mock-diplo 两项特批。各门禁脱敏日志 SHA-256 见 [S3 专项台账 §六](M4-Pkg1-S3任务进度.md) 的 `R3b-C0` 至 `R3b-H1` 日志表。候审版相对 R3b 仅更新该台账。
* **独立只读终审**　经用户 2026-12-18 书面授权调整联合验收组合，`Codex / gpt-6.3-astra high`（[Codex R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A440220d9-9e1c-441c-b7ac-17198bedd43f%3Adelegate-task%3Am4-pkg1-s3-v1-7-r2-review-codex-01)）与 `Claude_JBB / claude-opus-5-5`（[Opus 5.5 R2 PASS](t3-thread://v2/aa69c521-be69-425e-97df-ce27c452e8d8/thread:delegated-task:command%3Amcp%3A5ca23e81-041c-4d7d-a989-cddbbc92f3c2%3Adelegate-task%3Am4-pkg1-s3-v1-7-r2-review-opus-03)）于当日各自独立跑完 C0 至 H1 并复核十项 AC，均为 `VERDICT: PASS @ef8af26`，各 0×P0/0×P1/0×P2。逐项证据、独立实测及指纹见 [S3 专项台账 §六](M4-Pkg1-S3任务进度.md) 的 V1-7 R2 签结记录和专项签收索引。
* **接口交接**　[M4-Pkg1 功能与调用接口说明书](M4-Pkg1功能与调用接口说明书.md)为阶段稿，1660 行。V1-3a / V1-3b 异构阶段验收已通过，编制提交 `1186217`，SHA-256 `720DE11ED95F90CCC990D7C18DFE145EE4E3B10EA5C2EE3984F9194791A84B07`。
* **下一接力**　`S4-A` 待启动。按包验收 v1.1 与 §4.4 重验包级专项和契约。全仓联动及六套上游回归归 `S4-B`，说明书定稿和上位进度回写归 `S5`。

### 交接窗口 Session 4 — 2026-12-23（S4-A 结项：专项全量验收签收、包级授权回写与交接至 S4-B）

* **`S4-B` 启动硬前置**　`P1-CR-03`（`eb0386f`）的封版与白名单双重冲突在 `S4-A` 及 `Z1` 未解决。启动 `S4-B` 前须取得用户显式书面裁定，确认基于 `8ec5f08` 审计的正式豁免口径、受控升版审计脚本或回退处置方案。取得裁定前，`S4-B` 保持待启动，包级 `AC-12.1` 封版审计命令保持冻结。
* **历史特批与边界**
  * `P1-CR-02`（`E3-protocol`）于 2026-12-15 获用户书面特批。提交 `2d1c52d501553c88e63ba504456da89c1c953eea`（`2d1c52d`，`2026-12-15 21:44:52 +0800`，`feat(game-adapter): 实现 E3 通用写确认内核、故障归一与真 stdio 集成实证`）涉及 7 份文件，包括 `src/civ5_agent_console/orchestrator/game_adapter/protocol.py`、`layer2_write_confirm.py`、`layer2_write_faults.py`、3 份 `tests/m4/game_adapter/test_layer2_*` 单测或集成测试及 `tests/run_m4pkg1_tests.py`。全部落入 `P1-D6` 白名单，与封版边界无冲突，`S4-B` 无需另行豁免。
  * `P1-CR-03`（`E7-mock-diplo`）于 2026-12-16 获用户书面特批。提交 `eb0386f51931fc4d962b3fa69c21c41da82c8fe3`（`eb0386f`，`2026-12-16 18:21:57 +0800`，`feat(game-adapter): 实现 E7 局部图、询价隔离、公开工厂与惰性导出及真 stdio 集成实证`）涉及 14 份文件。除 12 份白名单内源码、单测及运行器之外，`src/civ5_agent_console/mcp_server/_mock_v2_diplo.py`（`+25/-7`）修复 MOCK 询价写入暂存态且返回 `applied=True` 的缺陷，触及包级 `AC-12.1` 和 §三 `S4-B` 的封版目录。`tests/m2/test_m2v2_wpd_diplomacy.py`（`+44/-1`）补齐对应回归断言，位于包级 §一白名单与 `S2-E0` 六文件受控例外之外。原审计命令将拦截相关净差异及后续历史。
* **锁定锚点**　`$planBase = 8ec5f084fc40b884898d559258fe5d430f49cb41`、`$e0 = beee221774cdb4ee64fe922a2c7eb39eca65ab66`、`$s4aBase = 41a54bf49e13302acb56f773f04b319aae61d7af`、`$s4aCand = fe8d791651514ad649ff053ffb525a371a3206e1`、`$s4aFrozenSha256 = 4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`。两项历史特批锚点见上。
* **测试账本**　`3745 + 11 + 50 + 8 = 3814`，测试文件集合始终为 `tests/m4/game_adapter/` 下的 51 份文件。`3745` 为 S3 基线，`11` 为 `E1` `S4A-D3` 预授权（`3 + 1 + 7`），`50` 为 `E6` `F1`～`F3` 书面特批（`16 + 4 + 30`），`8` 为 `V1-R1` 书面特批。`V1` 独立同会话 PID `34540` 复验 `C0`～`C4`，`C1`、`C2`、`C4` 各 `3814 passed` 且六方向零差集，零警告。`C3+`（`-k "ShortCode"`）`3 passed`，`C3-` 零匹配由 pytest 退出码 `5` 归一化为 `1`，符合契约预期。`H1 A/B/C` `0/0/0`，14/14 进程守卫探针与 8/8 防历史掩盖探针通过，`data/` 零残留且独立 MCP 进程为 0。`S4A-AC-01`～`S4A-AC-12` 通过 `V1`，`S4A-AC-13` 前置满足，专项最终签结以 `Z1-2` 的 `H1Z` 实测及专项台账为准。
* **包级验收衔接**　`AC-02`～`AC-10` 已回写 `✅ 通过`。`AC-01`、`AC-11` 为 `🔶 S4-A 分项通过（待 S4-B）`，在 `S4-B` 完成回归与基线审计后翻转。`AC-12` 保持 `⏳ 待验收`，由 `S4-B` 负责基线审计、`S5` 负责结项交付。仍以 §四全 12 项 `✅ 通过` 为包级结项判据。
* **仓外证据**　以下证据保留至 `S4-B` 与 `S5` 结项，详见 [专项台账 §六](M4-Pkg1-S4A任务进度.md)。
  * 首轮 `V1`　`C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-V1-20261223\`（`V1-1`～`V1-5`）。
  * `V1-R1` 及独立复验　`C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-R1-20261223\`（`R1-1`～`R1-6`）。`EV-V1R-4` 为 `R1-4\r1_4_summary.json`，SHA-256 `5E960D2D8D54AD0D48755A53CA402F4117A3302D1DA880FF43342D750DCF2813`。`EV-V1R-5` 为 `R1-5\r1_5_verdict.json`，SHA-256 `D4F03CF20969411F376051332D035E05B5209CCEC2838CE332B1062ECEB4C6DA`。
  * `Z1`　`C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4A-Z1-20261223\`（`Z1-1` 的回写前守卫、两份回写补丁与审计，以及 `Z1-2` 的专项签结与 `H1Z` 取证）。
* **`S4-B` 执行清单**　书面裁定后，按 [包级验收 §三](M4-Pkg1验收要求.md) 依次执行。
  1. 实跑 `run_m2_tests.py`、`run_m3_tests.py`、`run_m4p1_tests.py`、`run_m4p2_tests.py`、`run_m4c0_tests.py --strict-all`、`run_m4pkg4_tests.py --strict-all`，随后实跑 `run_m4pkg1_tests.py --with-regression` 的真实子进程联跑。
  2. 从仓库根目录实跑 `.\.venv\Scripts\pytest.exe` 默认全仓测试，覆盖 `tests/m2`、`tests/m3`、`tests/m4`。
  3. 按用户书面裁定，以 `8ec5f08` 与 `beee221` 为双基线审计封版路径、交付白名单、`schemas/orchestrator.py` 唯一契约差异、5 份 `$e0S4BStrictRefreeze` 的零净差异及零历史，以及包级验收 §四受控差异。
  4. 做好 `data/` 的前后快照及未跟踪属性核查。上游 M2 WP-E 的 `test_wpe_mock_fog_of_war_state_machine_and_snapshot_roundtrip` 历史上曾在 `data/snapshots/` 生成一份未跟踪临时快照。

### 交接窗口 Session 5 — 2026-12-27（S4-B 结项与 S5 接力）

* **回归与审计**　E0 落实 P1-CR-03（`eb0386f`）。首轮 E2 熔断后，P1-CR-04（`7d72733`）隔离 9 处 CLI 调用，F v1.1 冻结于 `fb28f2d`。E1-R2（`cedbf5e`）六套独跑 699、联跑 3814+699，E2（`98d7903`）全仓 4513 通过。E3 双层审计锁定候选 `7ddc242`，登记 `a46e8f8`。
* **签收**　V1 `06b5afe` 独立重验通过，交叉复核 `43973ab`，合并 `8c1034e`。Z1 已回写 AC-01、AC-11 通过及 AC-12 审计过渡态，详见 [XZ1](M4-Pkg1-S4B-附录-Z1-总结与回写审计.md)。
* **历史注记（CR04-B P2-1）**　§六 P1-CR-04 第 3 列“待 `CR04-A` 升版 `v1.3`”保留申请时措辞，实际已于 `38988e8` 落地，登记于 `1c3052f`。
* **S5 起手指令**　确认 Z1 独立终审签结后，先读本表 §一、§三、§七与包级验收 §四。S5 沿用 `$cr04v13 = 38988e80aa87dcfcff6fd4d0a4c3d01d2e0da995` 为 A 比较基线，P 对照 `$cr04Reg=1c3052f`。交付《M4-Pkg1功能与调用接口说明书》并完成跨模型复审，回写《模块4设计进度》及本台账，核齐 AC-12 后终签并出具结项结论。

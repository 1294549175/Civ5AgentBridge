# M4-Pkg4（基础支撑子包 `orchestrator/foundation`）多会话任务进度、详细设计计划与交接台账

> [!IMPORTANT]
> 本文档用于跨会话追踪模块 4 基础支撑子包 **`M4-Pkg4`（`src/civ5_agent_console/orchestrator/foundation/`）** 的**详细设计计划、六阶段任务划分、当前推进状态、细粒度执行检查清单及各会话接力交接日志**。
>
> **新会话接力必读规程**：
> 1. 启动新会话时，**首先阅读本文档 §一（总览看板）、§三（六阶段追踪表）与 §七（最新一条交接日志）**，立即明确本会话认领阶段与接力起手指令；
> 2. 同时阅读冻结版 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md) 及上位 [`模块4内部接口说明.md`](../docs/模块4内部接口说明.md)、[`模块4设计说明.md`](../docs/模块4设计说明.md)、[`模块4设计进度.md`](../docs/模块4设计进度.md)；**严禁在开发或验收阶段私自修改 `M4-Pkg4验收要求.md` 中的验收条款**；
> 3. **跨模型评审门禁**：本计划及 `S1`~`S4` 每个编码子阶段完成后，均须调用 Codex `gpt-6.2-sol`（`medium`）执行只读评审；暴露的问题由执行会话修复（若认为问题不存在，须先向用户解释并获确认），修复后由 Codex 重新全量复审，直至 Codex 全量评审 `PASS`（或全部异议经用户确认不采纳）方可标记阶段完成；
> 4. 本会话结束前，必须就地更新本文档 §一（当前阶段与最新实测结果）、§三（阶段状态）、§五（勾选完成项）并在 §七 追加本会话交接窗口卡片。

---

## 一、 当前状态总览看板

| 项目 | 当前状态 |
| :--- | :--- |
| **所属上级模块** | 模块 4：基于 LangGraph 的三层指挥链编排引擎（[`模块4设计进度.md`](../docs/模块4设计进度.md)） |
| **本工作单元范围** | `M4-Pkg4`（包 4：基础支撑子包 `orchestrator/foundation/`）：共享存储底座 `_storage.py` + ① `MediaAssetStore` + ② `HandoffStore` + ③ `TrajectoryLogger` + ④ `ModelFactory`（依赖 ①）+ 包导出 `__init__.py` + ⑤ 全量验收测试 + ⑥ 结论、上位文档更新与功能/调用接口说明书 |
| **Plan 起始基线提交** | `Civ5AgentBridge` 仓库 `HEAD = c820b24`（`S5-B` 白名单与封版零侵入审计以本提交为基准） |
| **前置依赖就绪度** | ✅ **已就绪**（硬前置 `M4-C0` 已全量签收，封版 `llm_gateway`［`M4-P2`］已就绪；`docs/M4/docs/模块4设计进度.md` §4.2 当前无指向 `foundation` 的 `OPEN` 工单） |
| **验收基线状态** | [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md)（**`v1.0` 正式冻结锁定**，2026-12-11 经 Codex 第 12 轮全量复审 `PASS` 且经用户确认正式冻结，共 `AC-01` ~ `AC-12` 项） |
| **总体完成进度** | `Plan`、`S1`～`S4`、`S5-A`、`S5-B`、`S6` 全部已完成，`AC-01`～`AC-12` 全量签收。 |
| **当前所处阶段** | `✅ 全部 6 阶段完成，M4-Pkg4 正式结项` |
| **下一推荐接力动作** | `M4-Pkg4` 已正式结项；可按上位 [`模块4设计进度.md`](../docs/模块4设计进度.md) 启动后续无头子包（`M4-Pkg1` `game_adapter` / `M4-Pkg3` `agent_graph` / `M4-Pkg2` `control_plane`）。 |
| **最近一次实测摘要** | 2026-12-12 `Session 8`（`S6` 结项交付与全量签收）。交付《`M4-Pkg4功能与调用接口说明书.md`》并按 `M4-SYNC-03` 同步上位三件套，经 Codex `gpt-6.2-sol`（`high`）第 3 轮异构全量复审 `VERDICT: PASS`（`0×P0 / 0×P1 / 0×P2`，基线 `70a61f1`，30 项定向单测通过）；沿用 `Session 7` 全仓验收实测（静态审计 `5/5`、专项 `206 passed`、五套上游回归全绿、根 pytest `669 passed in 402.41s`），`AC-01`～`AC-12` 全部签收 `✅ 通过`。 |

---

## 二、 已用户拍板锁定的 M4-Pkg4 专项决策（`P4-D1` ~ `P4-D5`）

以下 5 项决策在 2026-12-11 `/grill-me` 访谈中经用户逐项拍板确认，后续 `S1` ~ `S6` 所有会话必须严格遵守：

| 决策编号 | 决策主题 | 已锁定方案 | 关联验收项 |
| :---: | :--- | :--- | :---: |
| **`P4-D1`** | 物理存储目录布局与共享原子落盘底座 | 统一默认落盘于 `<repo_root>/data/m4_foundation/`（下设 `media/`、`handoffs/`、`trajectories/` 三子目录，且各 Store 构造函数均支持显式传入 `root_dir` 供测试隔离）；通过包内共享模块 `orchestrator/foundation/_storage.py` 统一实现 Windows/POSIX 安全路径校验（含非法设备名/尾点/重解析点拦截）、严格整数校验、UTC ISO-8601 时间戳生成、同目录临时文件+`os.replace` 原子写盘及受管持锁异步 I/O 调度（单根目录单写者模型）。 | `AC-01`、`AC-02`、`AC-03`、`AC-04`、`AC-05` |
| **`P4-D2`** | `HandoffStore` 记忆窗口边界与账本更新语义 | `load_turn_memory(game_id, current_turn, recent_window=4)` 中，`last_turn_handoff` 取 `from_turn < current_turn` 的最新 1 条完整交接文书；`recent_turn_summaries` 取紧接其前的最多 `recent_window` 个更早回合（不与 `last_turn_handoff` 重复，按回合升序排列），采用确定性零 LLM 模板格式化；`commit_turn_handoff` 传入非空 `ledger_patch` 时对 `StrategicLedgerDTO` 执行**整表原子替换**（不执行隐式字段级合并，消除脏残留歧义）。 | `AC-04` |
| **`P4-D3`** | `TrajectoryLogger` 单文件存储、`N+1` 回填与人类纠偏语义 | `jev_traj_v1` 样本按 `game_id` 维护单文件存储（`<trajectories_root>/<game_dir>/jev_samples.jsonl`，其中 `<game_dir> = encode_game_dir_name(game_id)`），全部 JSONL 写入/回填/打标均在受管 per-game 锁下经原子重写落盘防半行与重复；`backfill_turn_outcomes` 针对 `turn_number == current_turn - 1` 且 `survived_next_turn is None` 的记录幂等回填（优先按稳定整数 `unit_id` 匹配，仅无整数 ID 时兼容 `short_code`，存活给 `round(0.5 + 0.5 * (hp / max_hp), 4)`，缺失或阵亡给 `-1.0`，严格零《文明 5》规则耦合）；`log_human_override` 先原子回写匹配 `record_id`/`trace_id` 的 `human_override_label`，再原子落盘 `overrides.jsonl` 审计日志。 | `AC-05`、`AC-02` |
| **`P4-D4`** | `ModelFactory` 的 `evaluate_kev` 双模路由与超预算 LLM 摘要折叠 | `evaluate_kev` 采用双模路由：入口通过 `gateway.router.resolve("JEV_COLDSTART")` 一次性解析独立路由目标副本 `(profile, resolved_target)` 并立即提取字段至冻结请求；当 `profile.provider_type == "mock"` 时，走内置零《文明 5》规则耦合的通用确定性特征评估桩（溢出安全归一化 + 字典序稳态破平）；指向真实 LLM / 本地 `vLLM` 时先经公开 `await gateway.__aenter__()` 校验网关未关闭，再直接通过公开组合接口 `gateway.registry.get_or_create(profile, gateway.config)` 与冻结 `LLMGenerateRequest(response_model=KevEvalResultDTO)` 执行结构化解析（零二次路由解析，对单/双段 Profile 与并发热切 100% 一致，异常校验失败统一抛 `StructuredOutputError`）。`generate_step` 超上下文安全预算且存在安全可折叠前序时，触发**一次性额外调用 LLM 生成前序摘要**（同样受 `LlmCancelScope` 取消保护与严格快速失败约束），将早期消息压缩为单条摘要消息并保留尾部完整 `assistant(tool_calls) → tool(tool_call_id)` 配对链作为 `folded_messages` 返回并用于本次主调用。 | `AC-06`、`AC-07`、`AC-08` |
| **`P4-D5`** | 测试入口、Codex 阶段评审门禁与 `S5`/`S6` 结项规程 | 设立 `tests/m4/foundation/` 单元测试目录与独立两阶段一键验收脚本 `tests/run_m4pkg4_tests.py`（阶段 1 AST 红线/零游戏规则耦合/零 UI 耦合/100% 中文 docstring 审计，阶段 2 `tests/m4/foundation/` 全量 pytest，支持默认、`-k`/`--filter`、`--strict-all` 与 `--with-regression`）；`S1`~`S4` 每个编码子阶段完成后均须通过 Codex `gpt-6.2-sol`（`medium`）评审闭环；`S5` 支持分会话接力拆为 `S5-A`（`M4-Pkg4` 专项全量验收）与 `S5-B`（全仓零回归与白名单审计）；`S6` 出具结项结论、更新上位文档（含 `M4-SYNC-03`）并交付《`M4-Pkg4功能与调用接口说明书.md`》。 | `AC-01`、`AC-02`、`AC-09`、`AC-10`、`AC-11`、`AC-12` |

---

## 三、 六阶段任务进度追踪表（`S1` ~ `S6`）

```mermaid
flowchart LR
    Plan["Plan（已完成）<br/>计划分解 + 验收冻结 v1.0<br/>+ Codex 复审 PASS"] --> S1["S1（阶段①）<br/>_storage.py +<br/>MediaAssetStore +<br/>run_m4pkg4_tests.py"]
    S1 --> S2["S2（阶段②）<br/>HandoffStore"]
    S2 --> S3["S3（阶段③）<br/>TrajectoryLogger"]
    S3 --> S4["S4（阶段④ · 依赖①）<br/>ModelFactory +<br/>foundation/__init__.py"]
    S4 --> S5A["S5-A（阶段⑤上篇）<br/>Pkg4专项全量验收"]
    S5A --> S5B["S5-B（阶段⑤下篇）<br/>全仓零回归与白名单审计"]
    S5B --> S6["S6（阶段⑥）<br/>结项结论 + 更新上位文档<br/>+ 功能与调用接口说明书"]
```

| 阶段编号 | 阶段名称 | 进入前置条件 | 计划涉及文件 / 产物 | 阶段退出门禁 | 当前状态 | 实测与评审摘要 | 完成日期 |
| :---: | :--- | :--- | :--- | :--- | :---: | :--- | :---: |
| **`Plan`** | **详细设计计划、验收基线冻结与 Codex 评审** | `M4-C0 ✅` | `docs/M4/foundation/M4-Pkg4任务进度.md`<br>`docs/M4/foundation/M4-Pkg4验收要求.md` | 5 项决策锁定；详细计划（无具体实现代码）与验收基线落盘；Codex `gpt-6.2-sol`（`medium`）全量复审 `PASS`（或全部异议经用户书面裁定不采纳）；经用户确认将验收要求正式冻结为 `v1.0` 且源码零改动 | `✅ 已完成` | Codex 第 12 轮全量复审 `VERDICT: PASS`（零遗留、零新缺陷），经用户确认正式冻结为 `v1.0` | 2026-12-11 |
| **`S1`** | **阶段 ①：`MediaAssetStore` 与共享存储/验收底座** | `Plan ✅`（评审闭环且验收要求已正式冻结 `v1.0`） | `src/civ5_agent_console/orchestrator/foundation/__init__.py`（渐进导出）<br>`src/civ5_agent_console/orchestrator/foundation/_storage.py`<br>`src/civ5_agent_console/orchestrator/foundation/media_asset_store.py`<br>`tests/m4/foundation/__init__.py`<br>`tests/m4/foundation/test_media_asset_store.py`<br>`tests/run_m4pkg4_tests.py` | `AC-01`、`AC-02`（阶段 1 AST 基线）、`AC-03` 全绿；`run_m4pkg4_tests.py` 退出码 `0`；Codex `gpt-6.2-sol`（`medium`）评审 `PASS` | `✅ 已完成` | `run_m4pkg4_tests.py --strict-all` 退出码 `0`（静态审计 `5/5`、`104 passed`）；Codex 第 2 轮全量复审 `VERDICT: PASS`（0×P0/0×P1/0×P2） | 2026-12-11 |
| **`S2`** | **阶段 ②：`HandoffStore`** | `S1 ✅` | `src/civ5_agent_console/orchestrator/foundation/handoff_store.py`<br>`src/civ5_agent_console/orchestrator/foundation/__init__.py`<br>`tests/m4/foundation/test_handoff_store.py` | `AC-04` 全绿；`run_m4pkg4_tests.py` 退出码 `0`；Codex `gpt-6.2-sol`（`medium`）评审 `PASS` | `✅ 已完成` | `run_m4pkg4_tests.py --strict-all` 退出码 `0`（静态审计 `5/5`、`136 passed`，专项 `32 passed`）；Codex 第 2 轮全量复审 `VERDICT: PASS`（0×P0/0×P1/0×P2） | 2026-12-11 |
| **`S3`** | **阶段 ③：`TrajectoryLogger`** | `S2 ✅` | `src/civ5_agent_console/orchestrator/foundation/trajectory_logger.py`<br>`src/civ5_agent_console/orchestrator/foundation/__init__.py`<br>`tests/m4/foundation/test_trajectory_logger.py` | `AC-05` 全绿；`run_m4pkg4_tests.py` 退出码 `0`；Codex `gpt-6.2-sol`（`medium`）评审 `PASS` | `✅ 已完成` | `run_m4pkg4_tests.py --strict-all` 退出码 `0`（静态审计 `5/5`、`157 passed`，专项 `21 passed`）；Codex 第 1 轮全量评审 `VERDICT: PASS`（0×P0/0×P1/0×P2） | 2026-12-11 |
| **`S4`** | **阶段 ④：`ModelFactory`（依赖 ① `MediaAssetStore`）** | `S1 ✅`、`S3 ✅` | `src/civ5_agent_console/orchestrator/foundation/model_factory.py`<br>`src/civ5_agent_console/orchestrator/foundation/__init__.py`<br>`tests/m4/foundation/test_model_factory.py` | `AC-06`、`AC-07`、`AC-08` 全绿；`run_m4pkg4_tests.py --strict-all` 退出码 `0`；Codex `gpt-6.2-sol`（`medium`）评审 `PASS` | `✅ 已完成` | `run_m4pkg4_tests.py --strict-all` 退出码 `0`（静态审计 `5/5`、`206 passed`，专项 `49 passed` 零警告）；Codex `gpt-6.2-sol`（`high`）S4-1 R2 `PASS` + S4-2 全量 R1 `PASS`（0×P0/0×P1/0×P2） | 2026-12-11 |
| **`S5-A`** | **阶段 ⑤（上篇）：`M4-Pkg4` 专项全量验收与契约对账** | `S1`~`S4` 全部 `✅` | 对照 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md) 核验 `AC-01` ~ `AC-09`（及 `AC-10` Pkg4 部分） | `run_m4pkg4_tests.py`（默认/`--strict-all`/`-k` 模式）全绿零警告；`pytest -v -W error` 复核全部 `tests/m4/foundation/`；100% 中文 docstring 与 `ports.py` `inspect.signature` 逐符号对账签收 `✅` | `✅ 已完成` | 默认 `206 passed`；严格模式 `206 passed`、阶段 1 `5/5`；`-k MediaAssetStore` `29 passed`；无匹配退出 `1`；独立 pytest `206 passed`；端口签名逐符号对账通过 | 2026-12-11 |
| **`S5-B`** | **阶段 ⑤（下篇）：全仓零回归与白名单/封版审计** | `S5-A ✅` | 对照 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md) 核验 `AC-02`、`AC-10`、`AC-11` | `run_m2_tests.py`、`run_m3_tests.py`、`run_m4p1_tests.py`、`run_m4p2_tests.py`、`run_m4c0_tests.py --strict-all`、`run_m4pkg4_tests.py --with-regression` 与根目录默认 `pytest` 全绿退出码 `0`；自 `c820b24` 起封版目录 100% 零改动 | `✅ 已完成` | 七个验收入口全部退出 `0`。联动静态审计 `5/5`、专项 `206 passed`、五套上游回归通过，根默认 pytest `669 passed`。`AC-02`、`AC-10`、`AC-11` 已签收。 | 2026-12-11 |
| **`S6`** | **阶段 ⑥：结项结论、上位文档更新与功能/调用接口说明书** | `S5-A ✅`、`S5-B ✅` | `docs/M4/foundation/M4-Pkg4功能与调用接口说明书.md`<br>`docs/M4/foundation/M4-Pkg4验收要求.md`（终版签收）<br>`docs/M4/foundation/M4-Pkg4任务进度.md`（结项更新）<br>`docs/M4/docs/模块4设计进度.md`（回写 `M4-Pkg4 ✅`、会话日志与 `M4-SYNC-03`）<br>`docs/M4/docs/模块4内部接口说明.md`（按 `M4-SYNC-03` 同步 §3.1.3 在途标记清除时序、§3.1.4 取消传播语义对齐 §5.2 及 `cached_tokens` 兼容占位说明）<br>`docs/M4/docs/模块4设计说明.md`（按 `M4-SYNC-03` 同步 §4.4 L212 / §5.3 L343 在途标记清除时序及 §4.5 L232 `cached_tokens` 兼容占位说明） | `AC-12` 全部签收；出具清晰结项结论、完整《`M4-Pkg4功能与调用接口说明书.md`》并同步更新上位三件套台账 | `✅ 已完成` | 交付说明书与上位三件套 `M4-SYNC-03` 同步；Codex `gpt-6.2-sol`（`high`）第 3 轮异构全量复审 `VERDICT: PASS`（`0×P0 / 0×P1 / 0×P2`，基线 `70a61f1`，30 项定向单测通过）；`AC-12` 已签收 | 2026-12-12 |

---

## 四、 M4-Pkg4 详细设计计划（变量、类、函数签名、委托、异步任务与伪码逻辑）

> [!NOTE]
> 严格遵循计划阶段规范：本节完整列明各子阶段拟新增/修改的模块、关键配置/状态变量、类与方法签名、回调委托、异步任务及主要工作流伪码逻辑，**不列出具体实现代码**。

### 4.0 包内模块拓扑、写者范围与共享依赖约束

```text
src/civ5_agent_console/orchestrator/foundation/
├── __init__.py            # 包统一导出入口（仅导出 foundation 公开实现类与配置类，严禁急切导入无关重依赖）
├── _storage.py            # 【S1】包内私有共享存储与安全底座（路径/Windows设备名防穿越、严格整数校验、原子写盘、受管持锁异步 I/O 调度）
├── media_asset_store.py   # 【S1】MediaAssetStore（实现 MediaAssetStorePort）
├── handoff_store.py       # 【S2】HandoffStore（实现 HandoffStorePort）
├── trajectory_logger.py   # 【S3】TrajectoryLogger（实现 TrajectoryLoggerPort + aclose）
└── model_factory.py       # 【S4】ModelFactory（实现 ModelFactoryPort，依赖 MediaAssetStorePort 与 llm_gateway）
```

* **单根目录写者范围与可信目录边界（`P4-D1`）**：
  * 每个物理存储根目录（`root_dir`）假定为**可信本地目录**，且在运行期由**单一 Store 实例独占写入**（允许同进程或外部组件如 `M6-Lite` 并发只读访问；多写者进程/多独立写实例并发写同一 `root_dir` 不在单机无头引擎支持范围内）。
  * 对所有基于外部输入或目录扫描得到的实际读写路径，在打开前均强制核验非符号链接/非重解析点（`not path.is_symlink()` 且各父段不逃逸出可信 `root_dir`）并经 `ensure_contained_path` 校验。
* **静态依赖红线（`M4-R01` / `M4-R02` / `M4-R08`）**：
  * `foundation/__init__.py`、`foundation/_storage.py`、`foundation/media_asset_store.py`、`foundation/handoff_store.py`、`foundation/trajectory_logger.py`：仅允许导入 Python 标准库、`pydantic`、`civ5_agent_console.schemas.*`、`civ5_agent_console.orchestrator.ports` 及同包模块（`__init__.py` 仅重导出本包公开类，严禁直接/相对/动态导入 `mcp`/`langgraph`/`PIL`/`textual`/`cli_console` 或兄弟子包）。
  * `foundation/model_factory.py`：除上述依赖外，允许薄封装导入已封版的 `civ5_agent_console.llm_gateway.*`（`LLMGateway`、`create_default_gateway`、`Civ5LlmError`、`StructuredOutputError`、`redact_secrets` 等）。
  * **全包禁令**：严禁直接、相对或动态（`__import__` / `importlib.import_module`）导入 `mcp`、`mcp_server.*`、`langgraph`、`PIL`、`textual`、`cli_console.*`、`orchestrator.{game_adapter,agent_graph,control_plane}.*`；严禁调用 `print()` 或直接访问 `sys.stdout`；严禁写入任何《文明 5》兵种/地形/战斗/外交硬编码业务规则。

---

### 4.1 阶段 S1：共享存储底座（`_storage.py`）与 ① `MediaAssetStore`（`media_asset_store.py`）

#### A. `_storage.py`（包内私有共享工具模块）
* **主要常量与校验集合**：
  * `DEFAULT_FOUNDATION_DATA_SUBDIR: Path = Path("data") / "m4_foundation"`：默认基础支撑数据相对目录。
  * `_WINDOWS_RESERVED_DEVICE_NAMES: frozenset[str]`：`CON`、`PRN`、`AUX`、`NUL`、`COM1`~`COM9`、`LPT1`~`LPT9`。
  * `_SAFE_GAME_ID_PATTERN: re.Pattern[str]`：仅允许 `[A-Za-z0-9][A-Za-z0-9._-]{0,95}`，且禁止尾点（`.`）、尾空格、`..` 连续点段与 Windows 保留设备名（去除扩展名段后不区分大小写比对）。
* **主要函数与类签名及职责**：
  1. `resolve_foundation_root(root_dir: Path | str | None = None, *, subdir: str | None = None) -> Path`
     * **逻辑**：若传入 `root_dir`，**先在任何归一化之前拦截包含 `".."` 路径段或 Windows 盘符相对路径（即 `bool(raw_path.drive) and not raw_path.is_absolute()`，如 `D:store`，一律抛 `OrchestratorConfigError`）**；仅对无盘符相对路径按 `Path.cwd() / raw_path` 拼接而不调用 `os.path.abspath()` 或 `Path.resolve()`（保证结果必满足 `is_absolute() == True` 且完整保留原始路径段与所有祖先链接信息）；否则向上探测含 `pyproject.toml` 或 `src/civ5_agent_console` 的仓库根目录并拼接 `data/m4_foundation`；若指定 `subdir` 则拼入对应子目录返回。
  2. `validate_strict_int(value: Any, field_label: str, *, min_value: int = 0) -> int`
     * **逻辑**：严格要求 `isinstance(value, int) and not isinstance(value, bool)`（同时彻底拦截 `bool` 与正浮点数如 `1.0`/`1.5`），且校验 `value >= min_value`；非法统一抛 `OrchestratorConfigError`。
  3. `validate_safe_game_id(game_id: str) -> str`、`encode_game_dir_name(game_id: str) -> str` 与 `validate_safe_turn_number(turn_number: int) -> int`
     * **逻辑**：拦截非 `str`、空白、长度超限（`> 96`）、含 `/`/`\`/`:`/`<>:"|?*`/控制字符、尾点、`..` 及 Windows 保留设备名的 `game_id`；为彻底消除 Windows 大小写不敏感文件系统下的别名冲突与任何截断哈希碰撞，`encode_game_dir_name(game_id)` 采用**100% 可逆无碰撞的纯小写 Base32 编码**：`f"g_{base64.b32encode(game_id.encode('ascii')).decode('ascii').rstrip('=').lower()}"`（下文统一以 `<game_dir>` 指代该编码目录名；其字符集仅限 `[a-z2-7]` 与前缀 `g_`，数学上与原始 `game_id` 严格双射零碰撞，最大单路径段长度 `2 + ceil(96 * 8 / 5) = 156 <= 255`，永不以点结尾或命中 Windows 保留设备名，且与原始精确 `game_id` 锁键 1:1 严格对齐）；`turn_number` 委托 `validate_strict_int(..., min_value=0)`。
  4. `assert_not_reparse_point(path: Path) -> None` 与 `ensure_contained_path(base_dir: Path, target_path: Path) -> Path`
     * **逻辑**：先拒绝 `base_dir` 或 `target_path` 原始路径段中包含 `".."`；**在执行 `resolve()` 之前**，自文件系统根目录/盘符起逐级向下检查 `base_dir` 的全部已存在祖先路径段与 `base_dir` 本身，以及自 `base_dir` 向下的每一级已存在目标路径段，均调用 `assert_not_reparse_point`（POSIX 校验 `not p.is_symlink()`；Windows 使用不跟随链接的 `os.lstat(p).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT` 同时拦截 Symbolic Link 与目录 Junction），扫描目录前先对扫描目录自身执行该校验；全部通过后再对 `base_dir` 与 `target_path` 执行 `resolve()` 并校验 `resolved.is_relative_to(base_resolved)`；任何越界、`".."`、符号链接或重解析点均抛 `OrchestratorConfigError`。
  5. `utc_now_iso() -> str`
     * **逻辑**：返回标准 UTC ISO-8601 时间戳字符串（形如 `"2026-12-11T03:00:00Z"`）。
  6. `atomic_write_bytes(target_path: Path, data: bytes) -> None`、`atomic_write_text(target_path: Path, content: str, *, encoding: str = "utf-8") -> None` 与 `atomic_write_json(target_path: Path, payload: Any) -> None`
     * **逻辑**：自动创建父目录 → 在 `target_path.parent` 创建唯一临时文件写入、`flush()` + `os.fsync()` 并**显式关闭文件句柄** → 调用 `os.replace(tmp_path, target_path)` 原子替换（若目标被占用抛出 `OSError` 时，保持原目标文件完好无损）→ 异常时 `finally` 尽力删除残留临时文件。
  7. `class ManagedLockedIoExecutor`
     * **核心方法**：
       * `async def run_locked(self, key: str, func: Callable[[], T], *, check_open: Callable[[], None] | None = None) -> T`
       * `async def aclose_and_drain(self, mark_closed: Callable[[], None]) -> None`
     * **并发与取消安全逻辑**：
       1. 在同一同步边界内执行 `check_open()` 并创建内部受管 `asyncio.Task` 登记至 `_active_tasks`；
       2. 内部受管 Task 负责获取按 `key` 隔离的 `asyncio.Lock` 并在锁内 `await asyncio.to_thread(func)`，**锁的释放严格绑定到工作线程实际返回之后**；
       3. 外层调用方使用 `await asyncio.shield(managed_task)` 等待结果——即使外层等待协程被取消，内部受管 Task 仍持锁完成正在运行的原子写盘后再释放锁，彻底杜绝“外层取消提前放锁、后台线程继续写盘导致后续重写覆盖损坏”；
       4. `aclose_and_drain` 在同步临界区内先执行 `mark_closed()` 阻断所有新写入，并懒创建/复用共享排空任务 `_close_task`（并发重复调用共享同一可等待关闭任务）；排空任务内部以 `while self._active_tasks:` 循环调用 `await asyncio.gather(*tuple(self._active_tasks), return_exceptions=True)` 消费并隔离每条受管写盘任务的异常终态（单条写盘抛 `OSError` 等异常仅由其原调用方接收，排空循环绝不提前中止，继续等待全部其余在途与排队写入任务彻底完成后正常返回 `None`）；外层调用方对 `_close_task` 使用 `await asyncio.shield(_close_task)` 等待，**绝不因关闭等待者被取消而取消正在运行的工作线程受管任务**（等待者取消时重抛 `CancelledError` 并在后台继续完成排空，后续重新调用 `aclose_and_drain` 可安全汇合等待排空完成）。

#### B. `media_asset_store.py`（`MediaAssetStore`，实现 `MediaAssetStorePort`）
* **发布权威与磁盘布局**：
  * 目录结构：`<media_root>/<game_dir>/turn_{turn_number:04d}/{image_ref_id}.png`、同级 `{image_ref_id}.meta.json` 以及全局权威发布索引 `<media_root>/_index.json`（其中 `<game_dir> = encode_game_dir_name(game_id)`）。
  * **发布权威原则**：以 `_index.json` 为资产可见性权威；`put_png` 严格按 **写 PNG → 写 `.meta.json` → 原子更新 `_index.json`** 三步提交，前两步或提交失败时尽力清理未提交孤儿文件，杜绝 `list_turn_assets` 暴露无法解析的半成品引用。
* **主要实例变量**：
  * `_root_dir: Path`（默认 `<repo_root>/data/m4_foundation/media`）
  * `_index_path: Path`（`<root_dir>/_index.json`）
  * `_index_cache: dict[str, dict[str, Any]]`（内存热索引缓存）
  * `_io: ManagedLockedIoExecutor`（受管持锁异步写盘执行器）
* **公开构造与端口方法签名**：
  1. `__init__(self, root_dir: Path | str | None = None) -> None`
  2. `async def put_png(self, game_id: str, turn_number: int, png_bytes: bytes, viewport: MapViewportSpecDTO, short_codes: Sequence[ShortCodeEntryDTO]) -> ImageRefDTO`
     * **逻辑伪码**：
       1. 校验 `game_id`、`turn_number`，校验 `png_bytes` 为非空 `bytes` 且以标准 PNG 魔数 `b"\x89PNG\r\n\x1a\n"` 开头（非法抛 `OrchestratorConfigError`）；
       2. 校验 `viewport` 为 `MapViewportSpecDTO`，将 `short_codes` 校验转换为 `list[ShortCodeEntryDTO]`；
       3. 计算 `sha256`（64 个小写十六进制字符）、`byte_size = len(png_bytes)`、`created_at_iso = utc_now_iso()`；
       4. 生成全局唯一不可变 ID：`f"img_t{turn_number:04d}_{uuid4().hex[:12]}"`，构造 `ImageRefDTO`；
       5. 经 `_io.run_locked("__media_index__", ...)` 依次原子写入 PNG、`.meta.json` 并原子更新 `_index.json` 与 `_index_cache`（失败时清理未提交的孤儿 PNG/meta）；
       6. 返回 `ImageRefDTO`。
  3. `def resolve_local_path(self, image_ref_id: str) -> Path`
     * **逻辑伪码**：
       1. 若 `image_ref_id` 非字符串、为空/全空白或格式非法（含路径分隔符/控制字符/`..`），使用安全非空占位符 `"<invalid_image_ref_id>"` 抛出 `MediaAssetNotFoundError("<invalid_image_ref_id>", message="态势图引用 ID 格式非法", details={"reason": "invalid_image_ref_id"})`（绝不触发构造器 `ValueError`）；
       2. 先查 `_index_cache`，未命中则从磁盘重读 `_index.json` 刷新缓存（支撑全新实例冷启动）；仍未命中抛 `MediaAssetNotFoundError(image_ref_id)`；
       3. 拼接并经 `ensure_contained_path` 校验绝对路径，确认磁盘 PNG 文件真实存在（缺失同样抛 `MediaAssetNotFoundError(image_ref_id)`），返回绝对 `Path`。
  4. `async def get_asset_meta(self, image_ref_id: str) -> tuple[ImageRefDTO, list[ShortCodeEntryDTO]]`
     * **逻辑伪码**：先调用 `resolve_local_path(image_ref_id)` 确认索引与 PNG 实体均有效（若元数据存在但 PNG 已丢失，同样抛 `MediaAssetNotFoundError(image_ref_id)`），再经 `ensure_contained_path` 校验并读取对应 `.meta.json`（缺失抛 `MediaAssetNotFoundError(image_ref_id)`），反序列化返回 `(ImageRefDTO, list[ShortCodeEntryDTO])`。
  5. `async def list_turn_assets(self, game_id: str, turn_number: int) -> list[ImageRefDTO]`
     * **逻辑伪码**：校验 `game_id`、`turn_number`，基于权威 `_index.json` 筛选匹配 `(game_id, turn_number)` 的条目，核验对应 PNG 与 `.meta.json` 均完好存在（自动跳过已损坏或 PNG 丢失的异常条目），反序列化后按 `(created_at_iso, image_ref_id)` 升序返回 `list[ImageRefDTO]`（无记录返回 `[]`）。

---

### 4.2 阶段 S2：② `HandoffStore`（`handoff_store.py`，实现 `HandoffStorePort`）

* **磁盘布局与部分失败语义（`<game_dir> = encode_game_dir_name(game_id)`）**：
  * `<handoffs_root>/<game_dir>/ledger.json`（最新 `StrategicLedgerDTO`）
  * `<handoffs_root>/<game_dir>/turns/turn_{from_turn:04d}.json`（每回合终版 `HandoffDocumentDTO`）
  * **部分失败语义**：`commit_turn_handoff` 先原子写入 `turns/turn_{from_turn:04d}.json`，再按需原子写入 `ledger.json`；若第二步写账本失败则向上抛出 I/O 异常，既有旧账本因原子替换保持完好未损坏，已落盘的交接文书支持调用方幂等重调 `commit_turn_handoff` 覆盖补齐。
* **主要实例变量**：
  * `_root_dir: Path`（默认 `<repo_root>/data/m4_foundation/handoffs`）
  * `_io: ManagedLockedIoExecutor`（按 `game_id` 隔离的受管持锁异步写盘执行器）
* **公开构造、端口方法与内部辅助签名**：
  1. `__init__(self, root_dir: Path | str | None = None) -> None`
  2. `async def commit_turn_handoff(self, game_id: str, final_handoff: HandoffDocumentDTO, ledger_patch: StrategicLedgerDTO | None = None) -> Path`
     * **逻辑伪码**：
       1. 校验 `game_id`，校验 `final_handoff` 为 `HandoffDocumentDTO` 且 `final_handoff.game_id == game_id`（不一致抛 `OrchestratorConfigError`）；若提供 `ledger_patch`，校验为 `StrategicLedgerDTO` 且 `ledger_patch.game_id == game_id`；
       2. 若 `final_handoff.finalized_at_iso` 为空，通过 `model_copy(update={"finalized_at_iso": utc_now_iso()})` 补齐落盘时间；
       3. 经 `_io.run_locked(game_id, ...)` 校验目标路径在 `root_dir` 内后，原子写入 `turns/turn_{from_turn:04d}.json`；若 `ledger_patch is not None`，按 `P4-D2` 整表原子替换写入 `ledger.json`；
       4. 返回交接文书落盘绝对 `Path`。
  3. `async def load_turn_memory(self, game_id: str, current_turn: int, recent_window: int = 4) -> TurnMemoryBundleDTO`
     * **逻辑伪码**：
       1. 校验 `game_id`、`current_turn = validate_strict_int(current_turn, ..., min_value=0)`、`recent_window = validate_strict_int(recent_window, ..., min_value=0)`；
       2. 在 `game_id` 受管锁内读取 `ledger.json`（存在则解析为 `strategic_ledger`——包括仅存在账本或 `updated_turn >= current_turn` 时均按最新生效账本原样返回；不存在则为 `None`）；
       3. 扫描 `turns/turn_*.json`（逐个经 `ensure_contained_path` 校验），加载所有 `from_turn < current_turn` 的历史交接文档并按 `from_turn` 降序排列；
       4. 若无满足 `from_turn < current_turn` 的文档，返回 `TurnMemoryBundleDTO(strategic_ledger=strategic_ledger, last_turn_handoff=None, recent_turn_summaries=[])`；
       5. 否则取第 0 条为 `last_turn_handoff`，取 `docs[1 : 1 + recent_window]`（严格不与 `last_turn_handoff` 重复，遵循 `P4-D2`），按 `from_turn` 升序排列后经确定性零 LLM 模板函数 `_format_compact_handoff_summary(doc)` 生成 `recent_turn_summaries: list[str]`；返回 `TurnMemoryBundleDTO`。
  4. `async def query_handoff_history(self, game_id: str, start_turn: int | None = None, end_turn: int | None = None, keyword: str | None = None, limit: int = 5) -> list[HandoffDocumentDTO]`
     * **逻辑伪码**：
       1. 校验 `game_id`、`start_turn`/`end_turn`（非 None 时执行 `validate_strict_int(..., min_value=0)`，两者均非 None 时须 `start_turn <= end_turn`）、`limit = validate_strict_int(limit, ..., min_value=1)`；
       2. 读取该 `game_id` 全部历史交接文档，按 `[start_turn, end_turn]` 闭区间过滤；
       3. 若 `keyword` 去除空白后非空，则对以下明确字段集合执行大小写不敏感子串匹配：`long_term_strategy`、`active_operations[*]`、`unresolved_threats[*]`、`chief_tactical_notes`、`tier3_execution_summary`、`diplo_records[*].prompt_summary`、`diplo_records[*].decision_action`、`diplo_records[*].decision_reason`；
       4. 按 `from_turn` 降序截断前 `limit` 条返回。
  5. `_format_compact_handoff_summary(doc: HandoffDocumentDTO) -> str`
     * **逻辑**：零 LLM 拼接 `f"Turn {doc.from_turn}: 战略={...} | 执行={...} | 行动数={...} | 威胁数={...} | 外交={...}"`（超长字段按安全字符上限截断加省略号）。

---

### 4.3 阶段 S3：③ `TrajectoryLogger`（`trajectory_logger.py`，实现 `TrajectoryLoggerPort`）

* **磁盘布局、JSONL 原子重写与在途标记清除边界（遵循 `P4-D3` 与 `M4-R07`，`<game_dir> = encode_game_dir_name(game_id)`）**：
  * `<trajectories_root>/<game_dir>/jev_samples.jsonl`（单文件存储全部 `JevStepTrajectoryDTO`）
  * `<trajectories_root>/<game_dir>/tier2_traces.jsonl`（单文件存储全部 `Tier2TraceRecordDTO`）
  * `<trajectories_root>/<game_dir>/overrides.jsonl`（单文件存储人类纠偏审计记录）
  * `<trajectories_root>/<game_dir>/step_logs/turn_{turn_number:04d}_{step_log_ref_id}.json`（外置 Tier 3 步进过程明细）
  * `<trajectories_root>/<game_dir>/inflight/turn_{turn_number:04d}.inflight.json`（轻量执行期在途标记）
  * **JSONL 原子重写与幂等去重保留协议**：全部对 `jev_samples.jsonl`、`tier2_traces.jsonl`、`overrides.jsonl` 的写入均在 per-game 受管锁内先读取既有有效行、按主键（`record_id` / `trace_id` / `override_id`）幂等去重合并，再经 `atomic_write_text`（临时文件 + `os.replace`）整文件原子落盘，彻底杜绝崩溃半行/半批与重试重复写入；**重复提交重试时必须保留已落盘记录的派生字段**——`jev_samples.jsonl` 保留已有非空的 `survived_next_turn`、`next_turn_hp_delta`、`outcome_score`、`human_override_label`，`tier2_traces.jsonl` 保留已有非空的 `human_override_label`，防止重放原始提交擦除已完成的回填或人类纠偏标注。
  * **【关键跨包时序约束 · `M4-SYNC-03`】在途标记清除边界**：为彻底消除“`persist_tier3_run` 返回后、LangGraph 退出 Checkpoint 落盘前进程崩溃导致旧队列重放”的时间窗，**`persist_tier3_run` 仅负责外置落盘步进明细与持久化 `jev_samples`，绝不提前删除在途标记**；在途标记的清除（`clear_tier3_inflight`）须由掌握持久化 Checkpoint 边界的调用方（后续 `M4-Pkg3` `agent_graph` / `M4-Pkg2` `GraphRunner` 在退出 Checkpoint 持久确认后或崩溃重扫结果持久化收敛后）显式调用；`S6` 将该跨包时序与交接门禁同步登记至 `M4-SYNC-03` 并统一修订《模块4内部接口说明.md》§3.1.3 与《模块4设计说明.md》§4.4（L212）/ §5.3（L343），在 `M4-Pkg3` / `M4-Int` 联调阶段补齐真实 Checkpoint 崩溃时间窗端到端用例。
* **主要实例变量**：
  * `_root_dir: Path`（默认 `<repo_root>/data/m4_foundation/trajectories`）
  * `_io: ManagedLockedIoExecutor`（按 `game_id` 隔离的受管持锁异步写盘执行器，与 `_closed` 共享同步登记边界）
  * `_closed: bool`
* **公开构造、端口方法与生命周期签名**：
  1. `__init__(self, root_dir: Path | str | None = None) -> None`
  2. `async def enter_tier3_inflight(self, marker: Tier3InFlightMarkerDTO) -> Tier3InFlightMarkerDTO | None`
     * **逻辑伪码**：校验未关闭及 `marker` 为 `Tier3InFlightMarkerDTO` → 经 `_io.run_locked(marker.game_id, ...)` 检查 `inflight/turn_{turn:04d}.inflight.json` 是否存在：若存在，反序列化并返回该**已有未封口旧标记**（绝不覆盖）；若不存在，原子写入 `marker` 并返回 `None`。
  3. `async def clear_tier3_inflight(self, game_id: str, turn_number: int) -> None`
     * **逻辑伪码**：校验未关闭、`game_id`、`turn_number` → 经 `_io.run_locked(game_id, ...)` 幂等删除 `inflight/turn_{turn_number:04d}.inflight.json`（不存在则静默跳过）。
  4. `async def persist_tier3_run(self, game_id: str, turn_number: int, step_details: Sequence[dict[str, Any]], jev_samples: Sequence[JevStepTrajectoryDTO]) -> str`
     * **逻辑伪码**：
       1. 校验未关闭、`game_id`、`turn_number`，校验所有 `jev_samples` 均为 `JevStepTrajectoryDTO` 且 `sample.game_id == game_id`、`sample.turn_number == turn_number`（不一致抛 `OrchestratorConfigError`）；
       2. 生成唯一 `step_log_ref_id = f"t3log_t{turn_number:04d}_{uuid4().hex[:12]}"`；
       3. 经 `_io.run_locked(game_id, ...)` 依次完成：① 原子写入 `step_logs/turn_{turn_number:04d}_{step_log_ref_id}.json`；② 若 `jev_samples` 非空，读取既有 `jev_samples.jsonl`、按 `record_id` 幂等去重合并后整文件原子重写 `jev_samples.jsonl`；③ **保留** `(game_id, turn_number)` 在途标记不动（由调用方在退出 Checkpoint 持久边界后显式调 `clear_tier3_inflight`）；
       4. 返回 `step_log_ref_id`。
  5. `async def log_tier2_trace(self, trace: Tier2TraceRecordDTO) -> str`
     * **逻辑伪码**：校验未关闭与 `trace` 为 `Tier2TraceRecordDTO` → 经 `_io.run_locked(trace.game_id, ...)` 读入 `tier2_traces.jsonl`、按 `trace_id` 幂等去重合并后原子重写 → 返回 `trace.trace_id`。
  6. `async def backfill_turn_outcomes(self, game_id: str, current_turn: int, survival_snapshot: Sequence[UnitSurvivalSnapshotDTO]) -> int`
     * **逻辑伪码（遵循 `P4-D3`、`M4-R08` 零规则耦合与防跨回合短码漂移）**：
       1. 校验未关闭、`game_id`、`current_turn = validate_strict_int(current_turn, ..., min_value=0)`；若 `current_turn == 0` 直接返回 `0`；
       2. 构造快照索引：`by_unit_id: dict[int, UnitSurvivalSnapshotDTO]`（按 `unit_id` 精确映射）与 `by_short_code: dict[str, list[UnitSurvivalSnapshotDTO]]`（按非空 `short_code` 分组以便检测歧义）；
       3. 经 `_io.run_locked(game_id, ...)` 读取 `jev_samples.jsonl`（不存在则返回 `0`），逐行反序列化为 `JevStepTrajectoryDTO`；
       4. 仅针对 `sample.turn_number == current_turn - 1` 且 `sample.survived_next_turn is None` 的未回填记录（保证幂等）：
          * **稳定实体解析优先级（防短码跨回合重分配误写）**：① 若 `sample.unit_ref` 为非布尔 `int`，或 `sample.state_features.get("unit_id")` 为非布尔 `int`，强制按 `by_unit_id` 精确查找；② 仅当无整数 `unit_id` 且 `sample.unit_ref` 为字符串时，才回退查 `by_short_code`——若命中多条歧义快照则记录脱敏 warning 并跳过该条（不误写），若唯一命中则采用该快照，若未命中则视为阵亡；
          * 命中且 `snap.alive is True`：`survived_next_turn = True`、`outcome_score = round(0.5 + 0.5 * (snap.hp / snap.max_hp), 4)`；若 `prev_hp = sample.state_features.get("unit_hp")` 为非布尔 `int`，直接做任意精度整数差 `next_turn_hp_delta = snap.hp - prev_hp`（不调 `math.isfinite`，免疫 `10**400` 抛 `OverflowError`），若为 `float` 则先校验 `math.isfinite(prev_hp)` 后计算 `snap.hp - int(round(prev_hp))`；
          * 未命中（非歧义跳过）或 `snap.alive is False`：`survived_next_turn = False`、`outcome_score = -1.0`、`next_turn_hp_delta = None`；
          * 计数器 `updated_count += 1`；
       5. 若 `updated_count > 0`，整文件原子重写 `jev_samples.jsonl`；返回 `updated_count`。
  7. `async def log_human_override(self, game_id: str, turn_number: int, target_record_ids: Sequence[str], override_reason: str, replacement_summary: str) -> None`
     * **逻辑伪码（遵循 `P4-D3` 幂等双写）**：
       1. 校验未关闭、`game_id`、`turn_number`、`override_reason` 非空及 `target_record_ids` 各项非空去重集合；
       2. 构造结构化标签字符串 `label = f"{override_reason.strip()}: {replacement_summary.strip()}"` 与确定性幂等审计 ID（基于 `(game_id, turn_number, sorted(target_ids), override_reason, replacement_summary)` 的 SHA-256 前 16 位）；
       3. 经 `_io.run_locked(game_id, ...)` 按**先回写标签、后提交审计**顺序执行：① 扫描 `jev_samples.jsonl` 与 `tier2_traces.jsonl`，凡 `record_id` 或 `trace_id` 命中 `target_record_ids` 的记录更新 `human_override_label = label` 并分别原子重写；② 读入 `overrides.jsonl`、按确定性 `override_id` 幂等去重合并后原子重写（重试安全且不会出现审计已落盘但标签未回写的半提交状态）。
  8. `async def aclose(self) -> None`
     * **逻辑**：委托 `_io.aclose_and_drain(mark_closed=...)` 在同一同步边界置 `_closed = True` 阻断新请求，并循环排空全部在途与排队写入任务（幂等可重复调用）。

---

### 4.4 阶段 S4：④ `ModelFactory`（`model_factory.py`，依赖 ① `MediaAssetStorePort`，实现 `ModelFactoryPort`）

* **主要配置与内部类型**：
  1. `@dataclass(frozen=True, slots=True) class ModelFactoryConfig`
     * `context_char_budget: int = 48_000`（触发一次性 LLM 摘要折叠的估算字符预算阈值，校验为正整数）
     * `fold_keep_tail_messages: int = 4`（折叠时至少保留的尾部消息条数，校验为正整数）
     * `fold_summary_timeout_sec: float = 30.0`（摘要折叠调用超时秒数，校验为正有限实数）
     * `kev_eval_timeout_sec: float = 20.0`（真实模型 `evaluate_kev` 调用超时秒数，校验为正有限实数）
  2. `class ManagedLlmCancelScope`（实现 `@runtime_checkable` `LlmCancelScopePort`）
     * 持有所属事件循环 `_loop: asyncio.AbstractEventLoop`、线程锁 `_lock: threading.Lock`、`_cancelled: bool`、`_cancel_reason: str | None`、`_bound_task: asyncio.Task[Any] | None` 及**统一取消派发状态 `_task_cancel_dispatched: bool`**；
     * **线程安全边界**：`cancel(reason)` 与只读属性 `is_cancelled`/`cancel_reason` 支持任意外部线程安全调用；`bind_task(task)`、`clear_task()` 与 `request_task_cancel_once(task)` **仅允许在所属事件循环线程内调用**（实现中在 `try ... except RuntimeError:` 内调用 `asyncio.get_running_loop()`——无论无运行循环抛出 `RuntimeError` 还是当前运行循环不是 `self._loop`，均统一转换为并抛出 `OrchestratorConfigError`）；
     * `request_task_cancel_once(task)`（或经 `call_soon_threadsafe` 排队的同源回调）：在 `self._lock` 内原子校验 `self._bound_task is task and not self._task_cancel_dispatched and not task.done()`，仅满足条件时置 `self._task_cancel_dispatched = True` 并调用一次 `task.cancel()`——确保**无论是作用域先取消后外层取消，还是外层先取消后作用域取消（含跨线程排队回调），对同一底层 `gen_task` 合计绝对只派发一次 `cancel()`**；
     * `cancel(reason="URGENT_HUMAN_INTERJECTION")`：线程安全加锁——若尚未取消则原子置 `_cancelled = True`、锁定首次 `_cancel_reason`（后续重复 `cancel()` 幂等不覆写首次原因），若 `_bound_task` 非空、未完成且 `not _task_cancel_dispatched`，则直接通过 `_loop.call_soon_threadsafe(self.request_task_cancel_once, _bound_task)` 非阻塞派发（跨线程回调、预取消绑定与外层取消三路径统一复用 `request_task_cancel_once` 入口）；
     * `bind_task(task)`：先校验所属事件循环线程，再在锁内绑定 `_bound_task = task`、复位 `_task_cancel_dispatched = False` 并记录 `should_cancel = self._cancelled`；**释放 `self._lock` 后**，若 `should_cancel` 为 `True`，再调用 `self.request_task_cancel_once(task)`（在锁内复核任务身份与派发状态后安全派发一次取消，彻底杜绝非重入锁死锁）；
     * `clear_task()`：校验所属事件循环线程后在锁内安全解绑 `_bound_task = None` 并复位 `_task_cancel_dispatched = False`。
  3. 角色映射常量：`_M4_TO_GATEWAY_ROLE: dict[M4ModelRoleEnum, RoleTier]`：
     * `TIER1_ADVISOR -> "TIER1_ADVISOR"`
     * `TIER2_CHIEF -> "TIER2_CHIEF"`
     * `KEV_JUDGE -> "JEV_COLDSTART"`
* **主要实例变量**：
  * `_gateway: LLMGateway`（组合复用已封版 `llm_gateway`；**所有权约束**：注入 `ModelFactory` 的 `LLMGateway` 生命周期由 `ModelFactory` 独占托管，外部不得并发直接调用 `gateway.aclose()`）
  * `_media_store: MediaAssetStorePort`（依赖 ①，用于出站前 `ImageRef` 延迟解析本地路径）
  * `_runtime_ctrl: RuntimeControlPort | None`（可选注入，登记/清空 `LlmCancelScope`）
  * `_event_sink: OrchestratorEventSinkPort | None`（可选注入，转发流式 `LLM_STREAM_CHUNK` 事件）
  * `_config: ModelFactoryConfig`
  * `_event_seq_counter: int`（实例内单调递增事件封套序号，从 `0` 起递增，避免将每次请求从 0 重置的 `StreamEvent.seq` 当作会话级封套序号）
  * `_active_step_scope: ManagedLlmCancelScope | None`、`_active_step_task: asyncio.Task[Any] | None`、`_active_kev_calls: set[_ManagedKevCall]`（每条封装 `task` 与单次取消派发保护 `cancel_once()`，仅在任务彻底清理退出后移出集合）与 `_close_task: asyncio.Task[None] | None`（实施**单活 `generate_step` 约束**，同时追踪所有真实分支在途 `evaluate_kev` 调用与共享关闭任务，确保 `aclose()` 在关闭底层网关前收束全部在途请求）
  * `_closed: bool`
* **公开构造、端口方法与核心内部逻辑**：
  1. `__init__(self, *, media_store: MediaAssetStorePort, gateway: LLMGateway | None = None, runtime_ctrl: RuntimeControlPort | None = None, event_sink: OrchestratorEventSinkPort | None = None, config: ModelFactoryConfig | None = None) -> None`
     * 校验 `config` 参数合法性；未传 `gateway` 时调用 `create_default_gateway()` 装配默认网关。
  * **受管双路径可取消调用助手 `_run_cancellable_gateway_call(scope, coro)`（摘要折叠与主推理共用）**：
    * 创建子任务 `gen_task = asyncio.create_task(coro)` 并通过 `scope.bind_task(gen_task)` 绑定；
    * 在 `while not gen_task.done():` 循环中以 `await asyncio.shield(gen_task)` 等待并**先完整收集 `gen_task` 终态，再按取消来源决定结果**：① 若捕获外层 `asyncio.CancelledError`（`current_task.cancelling() > 0`），记下 `outer_cancelled = True` 并消费本次外层中断，调用 `scope.request_task_cancel_once(gen_task)`（与 `scope.cancel()` 共享同步保护的一次性派发状态：无论先作用域后外层还是先外层后作用域，均绝不二次取消中断 Provider 清理），继续 `shield` 等待直至 `gen_task` 彻底完成；② 若等待期间 `gen_task` 在清理期抛出普通异常，先捕获保存在 `task_exc` 中等待 `gen_task.done()` 完成并在 `finally` 中调用 `scope.clear_task()`；
    * **终态裁决优先级**：① 若 `outer_cancelled` 为 `True`，记录清理期 `task_exc`（如有，脱敏 warning）后**优先原样重抛 `asyncio.CancelledError`**（绝不被 Provider 清理异常覆盖，严格对齐上位《模块4内部接口说明.md》§5.2）；② 否则若 `scope.is_cancelled` 为 `True`，记录清理期 `task_exc`（如有，脱敏 warning）后收敛返回取消哨兵（转 `ModelStepOutcomeDTO(cancelled=True, cancel_reason=scope.cancel_reason, ...)`）；③ 否则若 `task_exc` 非空则原样重抛（`Civ5LlmError` 严格快速失败），无异常则返回 `gen_task.result()`。
  2. `async def generate_step(self, role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"], static_prefix_blocks: Sequence[str], memory_block: str, messages: Sequence[GraphMessageRecordDTO], tools: Sequence[ToolSpecDTO], *, workspace_scope: str, task_id: str, timeout_sec: float | None = None) -> ModelStepOutcomeDTO`
     * **逻辑伪码**：
       1. 校验未关闭、`role` 合法（仅 `TIER1_ADVISOR` / `TIER2_CHIEF`）、`messages` 非空且无并发在途 `generate_step`（违者抛 `OrchestratorConfigError`）；
       2. **前缀顺序锁定（`M4-R04`）**：将 `static_prefix_blocks` 按原序以固定分隔符拼装为不可变 `system_prompt`；
       3. 创建独占 `scope = ManagedLlmCancelScope(loop=asyncio.get_running_loop())`，登记 `_active_step_scope = scope`，在 `try ... finally` 中调用 `_runtime_ctrl.bind_llm_cancel_scope(scope)`（`finally` 仅当当前仍是本 `scope` 时清空 `_active_step_scope = None` 并调用 `_runtime_ctrl.bind_llm_cancel_scope(None)`）；
       4. **超上下文预算一次性 LLM 摘要折叠（`P4-D4`）**：
          * 按实际出站结构（`system_prompt` + `memory_block` + `messages` 序列化 + `tools` JSON Schema）估算字符总长度；
          * 仅当超出 `_config.context_char_budget` 时，调用 `_compute_safe_fold_split(messages, keep_tail)`：从尾部至少保留 `fold_keep_tail_messages` 条消息，并按 `tool_call_id` / `call_id` 完整配对集合向前对齐，确保不截断任何多工具调用的 `assistant(tool_calls) → tool(tool_call_id)` 链，也不将孤儿 `tool` 消息拆离其上下文；
          * **边界 1（无安全切点）**：仅当可折叠前序 `head_msgs` 为空（例如总消息数不足或受保护尾链覆盖全部消息）时跳过折叠（`folded_messages = None`，记录脱敏 warning），直接进入主推理；
          * **边界 2（执行一次性摘要）**：只要总估算超出预算且 `head_msgs` 非空（即使不可折叠部分本身已超预算，仍执行恰好一次摘要尽量压缩前序），将 `head_msgs` 格式化为纯文本（其 `image_ref_ids` 转为文本占位 `[历史图像引用: <id>]`，不附带图片二进制），先检查 `scope.is_cancelled`（已取消则直接返回 `cancelled=True` 不出站），否则通过**统一助手 `_run_cancellable_gateway_call`** 调用 `_gateway.generate(role_tier=gateway_role, prompt=formatted_head, system_prompt=FOLD_SUMMARY_PROMPT, allow_mcp_tools=False, force_disable_mcp=True, workspace_scope=workspace_scope, task_id=task_id, timeout_sec=self._config.fold_summary_timeout_sec, call_tag=f"{role}:fold_summary")` 生成摘要（严格共享与主推理一致的双路径取消、清理保护与快速失败语义），合成 `folded_messages = [GraphMessageRecordDTO(role="user", content=f"[历史对话摘要]\n{summary}"), *tail_msgs]` 替换本次出站消息轨；
          * **边界 3（折叠后仍超预算）**：严禁二次循环折叠，记录脱敏 warning 后继续以 `folded_messages` 执行本次主推理；
       5. **`ImageRef` 出站前延迟读盘（`M4-R04`）**：
          * 在进入主调用前再次检查 `scope.is_cancelled`（若摘要与主推理间隙收到取消，直接返回 `ModelStepOutcomeDTO(cancelled=True, cancel_reason=scope.cancel_reason, folded_messages=folded_messages)` 不出站）；
          * 组装出站 `list[LLMMessageDTO]`：若 `memory_block` 非空则置顶插入单条 `LLMMessageDTO(role="user", content=memory_block)`（同回合内字节恒定）；随后逐条将实际出站的 `active_messages` 转为 `LLMMessageDTO`（完整保留 `role`、`content`、`tool_calls`、`tool_call_id`、`tool_name`），仅在此处遍历 `msg.image_ref_ids` 调用 `_media_store.resolve_local_path(ref_id)` 构造 `ImageAttachmentDTO(image_id=ref_id, mime_type="image/png", local_path=str(local_path))`（任一缺失立即抛 `MediaAssetNotFoundError`，绝不触达主 LLM 调用）；
       6. **流式事件转发回调**：若 `_event_sink is not None`，构造异步回调将 `StreamEvent` 包装为真实 `OrchestratorEventDTO(event_id=..., seq=next_event_seq(), event_type=OrchestratorEventTypeEnum.LLM_STREAM_CHUNK, timestamp_iso=utc_now_iso(), is_critical_control=False, payload=LlmStreamChunkPayloadDTO(role=M4ModelRoleEnum(role), chunk_type=ev.chunk_type, content=ev.content, provider_id=ev.provider_id, chunk_seq=ev.seq))` 并调用 `await _event_sink.emit_event(dto)`（捕获一切 `Exception` 记脱敏 warning 不中断流）；
       7. **可取消主推理任务执行**：
          * 通过**统一助手 `_run_cancellable_gateway_call`** 执行 `_gateway.generate_step(role_tier=gateway_role, messages=outbound_messages, system_prompt=system_prompt, tools=tools, on_stream_event=stream_cb, allow_mcp_tools=False, force_disable_mcp=True, workspace_scope=workspace_scope, task_id=task_id, timeout_sec=timeout_sec)`（保护 Provider 异步清理不被双重取消二次中断，确保仅向底层派发一次取消；外层取消在清理完成后原样 `raise`，作用域取消返回 `ModelStepOutcomeDTO(cancelled=True, cancel_reason=scope.cancel_reason, folded_messages=folded_messages)`，底层 `Civ5LlmError` 严格快速失败原样 `raise`）；
       8. **明确响应字段映射**：将 `LLMResponse` 映射为 `ModelStepOutcomeDTO`：`response.text -> content`、`response.thinking_log -> thinking_content`、`response.tool_calls -> tool_calls`、`response.stop_reason -> stop_reason`、`folded_messages -> folded_messages`、`response.meta.usage -> usage`、`cached_tokens = 0`（**兼容占位裁定**：已封版 `LLMResponseMeta`/`TokenUsageDTO` 当前无缓存命中计数字段，在不修改封版上游前提下以 `0` 作为未上报兼容占位，不代表真实零命中；该口径纳入 `S6` `M4-SYNC-03` 同步上位两处文档）、`response.meta.profile_id -> provider_id`、`response.latency_ms -> latency_ms`。
  3. `async def evaluate_kev(self, request: KevEvalRequestDTO) -> KevEvalResultDTO`
     * **逻辑伪码（遵循 `P4-D4`、`M4-R08` 与完整路由快照一致性）**：
       1. 校验未关闭与 `request` 为 `KevEvalRequestDTO`；记录起始单调时钟；
       2. 一次性解析独立路由目标副本 `profile, resolved_target = _gateway.router.resolve("JEV_COLDSTART")`（单次调用仅解析一次，并立即提取 `profile_id`、`model_override`、`effort`、`enable_thinking` 至冻结请求，免疫并发热切撕裂）；
       3. **分支 A（`profile.provider_type == "mock"` → 零规则耦合通用确定性特征评估桩）**：
          * 统一溢出安全标量归一化助手 `_normalize_numeric_feature(val)`：排除 `bool`；对 `int` 在浮点转换前先按 `[-1_000_000, 1_000_000]` 饱和截断再转 `float`（彻底免疫 `10**400` / `-10**400` 触发 `OverflowError`）；对有限 `float` 直接取 `math.tanh(val / 100.0)` 映射到 `(-1.0, 1.0)`；无数值特征时均值取 `0.0`；
          * `ACTION_RANK`：对每个候选 `features` 求安全归一化均值，按 `(score 降序, candidate_id 升序)` 稳定破平排序，确定性映射四档 `ActionRankTierEnum`（`>= 0.5: OPTIMAL`、`>= 0.0: VIABLE`、`>= -0.5: RISKY`、`< -0.5: FORBIDDEN`）与 `[0.5, 0.95]` 置信度；选取首个非 `FORBIDDEN` 候选为 `selected_candidate_id`（全 `FORBIDDEN` 时置 `None`）；
          * `STEP_ESCALATION`：复用同一溢出安全标量归一化助手对 `escalation_features` 数值均值与布尔告警比例执行确定性阈值映射 `LEVEL_0` / `LEVEL_1` / `LEVEL_2`；
          * 返回 `KevEvalResultDTO(..., backend_used="kev_deterministic_stub", latency_ms=elapsed_ms)`；
       4. **分支 B（非 `mock` → 基于入口独立路由副本直接经公开 `LLMGateway` 组件执行结构化判别）**：
          * **零二次路由解析 + 公开网关关闭校验**：先通过公开协议探针 `await _gateway.__aenter__()` 核验底层网关未关闭（已关闭时立即抛 `ProviderUnavailableError` 且绝不触发 `registry.get_or_create`）；再直接通过公开组合接口 `provider = _gateway.registry.get_or_create(profile, _gateway.config)` 获取与入口副本 `profile` 精确对应的 `BaseLLMProvider`；
          * 构造不可变冻结 `LLMGenerateRequest(role_tier="JEV_COLDSTART", prompt=request.model_dump_json(), system_prompt=KEV_EVAL_SYSTEM_PROMPT, response_model=KevEvalResultDTO, effort=resolved_target.effort or "low", enable_thinking=bool(resolved_target.enable_thinking), allow_mcp_tools=False, force_disable_mcp=True, timeout_sec=self._config.kev_eval_timeout_sec, call_tag=f"kev:{request.task_type.value}", model_override=resolved_target.model_override)`；
          * 将 `provider.generate(llm_req, on_stream_event=None)` 包装为 `_ManagedKevCall` 登记至 `_active_kev_calls`，调用方采用与主推理一致的 **`while not kev_task.done(): await asyncio.shield(kev_task)` + 共享单次取消派发 `cancel_once()` + 终态先收集后裁决**（无论调用方先取消后 `aclose()` 还是 `aclose()` 先取消后调用方取消，对同一底层 `kev_task` 合计只派发一次 `cancel()`，绝不二次中断 Provider 异步清理；若已收到外层取消且 Provider 清理期抛出普通异常，记脱敏 warning 并在清理完成后仍优先传播 `asyncio.CancelledError`；仅在 `kev_task` 彻底清理结束后才从 `_active_kev_calls` 移除）；
          * 严格校验 `response.parsed_model` 非空且 `parsed_model.task_type == request.task_type`：
            * 当 `request.task_type == ACTION_RANK` 时，校验 `scored_actions` 非空且所有 `candidate_id` 与可选 `selected_candidate_id` 均为请求合法候选子集；
            * 当 `request.task_type == STEP_ESCALATION` 时，校验 `scored_actions == []` 且 `selected_candidate_id is None`（严禁携带任何候选评分或选中候选 ID）；
            * 任一校验不通过时统一抛出 `StructuredOutputError`（继承 `Civ5LlmError`，供上游节点统一收束至 `HumanGateNode`）；
          * 回填真实 `backend_used` 与 `latency_ms` 返回。
  4. `def switch_role_model(self, role: M4ModelRoleEnum, target_spec: str, *, validate_env: bool = True) -> RouteTargetDTO`
     * 校验 `role` 为合法 `M4ModelRoleEnum`（非法抛 `OrchestratorConfigError`），映射至 `RoleTier` 转发 `_gateway.switch_tier_model(...)` 并返回生效 `RouteTargetDTO`。
  5. `def get_routing_snapshot(self) -> dict[M4ModelRoleEnum, RouteTargetDTO]`
     * 读取 `_gateway.get_routing_snapshot()` 并映射构造仅含 M4 三角色（`TIER1_ADVISOR`、`TIER2_CHIEF`、`KEV_JUDGE`）的只读快照副本字典。
  6. `async def aclose(self) -> None`
     * 幂等标记 `_closed = True` 阻断新请求，并懒创建/复用共享关闭任务 `_close_task`；外层调用方通过 **`await asyncio.shield(_close_task)`** 等待（任一等待者被取消时仅向该等待者重抛 `CancelledError`，绝不取消共享 `_close_task` 也不中断在途请求清理，其余等待者与后续重调 `aclose()` 均可安全汇合）；`_close_task` 内部在 `try ... finally` 中依次执行：① 若存在在途 `generate_step`，先触发 `scope.cancel("FACTORY_CLOSED")` 并等待其清理退出及解绑取消作用域（捕获并隔离其 `CancelledError` / 清理异常记脱敏 warning）；② 以 `while self._active_kev_calls:` 循环对全部在途 Kev 条目调用 `entry.cancel_once()` 并逐一等待任务彻底退出与移出集合（显式捕获隔离单条任务的 `CancelledError` 与清理期 `Exception` 记脱敏 warning，绝不中断其余在途 Kev 排空）；③ `finally` 中必执行 `await _gateway.aclose()` 确保底层网关一定关闭。

#### C. 跨边界委托与异步任务清单
| 类别 | 名称 | 宿主模块 | 生命周期与并发/异常约束 |
| :--- | :--- | :---: | :--- |
| **委托回调** | `StreamEventCallback` 桥接闭包 | `model_factory.py` | 接收 `llm_gateway` 0-based `StreamEvent`，转为完整 `OrchestratorEventDTO(LLM_STREAM_CHUNK)`（含单调封套 `seq` 与 `chunk_seq=ev.seq`）投递至 `OrchestratorEventSinkPort`；捕获一切 `Exception` 记脱敏警告，绝不中断底层流。 |
| **取消委托** | `ManagedLlmCancelScope.cancel` | `model_factory.py` | 线程/协程安全非阻塞触发（通过 `loop.call_soon_threadsafe`）；锁定首次取消原因，100ms 内唤醒并取消在途生成 Task（覆盖折叠摘要与主推理两阶段）。 |
| **异步任务 1** | 受管持锁磁盘 I/O 任务（`ManagedLockedIoExecutor`） | `_storage.py`（供 ①②③ 共用） | 内部受管 Task 持锁至工作线程 `asyncio.to_thread` 实际返回后才放锁；外层 `shield` 等待取消不破坏原子落盘与锁序；`TrajectoryLogger.aclose()` 循环排空全部在途与排队写入。 |
| **异步任务 2** | 可取消单步 LLM 生成任务 | `model_factory.py` | 单活短生命周期 `asyncio.Task`；严格区分 `scope` 主动取消（等 Provider 清理完返回 `cancelled=True` DTO）与外层取消（先清理再原样重抛 `CancelledError`），`finally` 必解绑取消作用域。 |

---

## 五、 各阶段细粒度执行检查清单（Checklist）

### 阶段 Plan：详细设计计划、验收基线与 Codex 评审闭环
- [x] 阅读上位三件套、`M4-C0` 契约源码及 `llm_gateway` 接口实现，记录起始基线提交 `c820b24`。
- [x] 完成 `/grill-me` 逐项访谈并锁定 5 项专项决策（`P4-D1` ~ `P4-D5`）。
- [x] 创建 `docs/M4/foundation/M4-Pkg4任务进度.md` 与 `docs/M4/foundation/M4-Pkg4验收要求.md`，完成前十一轮 Codex 评审问题全量修复。
- [x] 完成 Codex `gpt-6.2-sol`（`medium`）第 12 轮全量复审 `PASS`（0×P0 / 0×P1 / 0×P2，零遗留、零新缺陷）。
- [x] 经用户最终回复确认批准计划并将 `M4-Pkg4验收要求.md` 正式冻结为 `v1.0`，正式标记 `Plan` 完成。

### 阶段 S1：阶段 ① `MediaAssetStore` 与共享存储/验收底座
- [x] 新建 `src/civ5_agent_console/orchestrator/foundation/_storage.py`（Windows 设备名/尾点/符号链接防穿越、严格整数校验、UTC 时间戳、句柄关闭后 `os.replace` 原子写盘、`ManagedLockedIoExecutor`，100% 中文 docstring）。
- [x] 新建 `src/civ5_agent_console/orchestrator/foundation/media_asset_store.py`（实现 `MediaAssetStorePort`，PNG 魔数校验、`_index.json` 发布权威、冷启动解析、非法 ID 安全占位抛 `MediaAssetNotFoundError`，100% 中文 docstring）。
- [x] 新建 `src/civ5_agent_console/orchestrator/foundation/__init__.py`（渐进导出 `MediaAssetStore`）。
- [x] 新建 `tests/m4/foundation/__init__.py`、`tests/m4/foundation/test_media_asset_store.py` 与独立验收脚本 `tests/run_m4pkg4_tests.py`（阶段 1 AST 红线/禁止动态导入/零耦合/100% 中文注释审计 + 阶段 2 pytest，支持默认、`-k`/`--filter`、`--strict-all` 与 `--with-regression`）。
- [x] 跑通 `python Civ5AgentBridge\tests\run_m4pkg4_tests.py` 退出码 `0`，完成 Codex `gpt-6.2-sol`（`medium`）评审 `PASS`，更新进度台账与交接窗口。

### 阶段 S2：阶段 ② `HandoffStore`
- [x] 新建 `src/civ5_agent_console/orchestrator/foundation/handoff_store.py`（实现 `HandoffStorePort`，遵循 `P4-D2` 记忆窗口边界、仅有账本保留语义、确定性零 LLM 摘要、`ledger_patch` 整表原子替换、8 域关键词检索与跨对局隔离，100% 中文 docstring）。
- [x] 更新 `src/civ5_agent_console/orchestrator/foundation/__init__.py` 追加导出 `HandoffStore`。
- [x] 新建 `tests/m4/foundation/test_handoff_store.py` 完整覆盖 `AC-04`。
- [x] 跑通 `python Civ5AgentBridge\tests\run_m4pkg4_tests.py` 退出码 `0`，完成 Codex `gpt-6.2-sol`（`medium`）评审 `PASS`，更新进度台账与交接窗口。

### 阶段 S3：阶段 ③ `TrajectoryLogger`
- [x] 新建 `src/civ5_agent_console/orchestrator/foundation/trajectory_logger.py`（实现 `TrajectoryLoggerPort` + `aclose()`，遵循 `P4-D3` 单文件原子重写去重、稳定整数 `unit_id` 优先回填防短码漂移、`persist_tier3_run` 不提前清在途标记、`log_human_override` 先标签后审计幂等双写、零文明 5 规则耦合，100% 中文 docstring）。
- [x] 更新 `src/civ5_agent_console/orchestrator/foundation/__init__.py` 追加导出 `TrajectoryLogger`。
- [x] 新建 `tests/m4/foundation/test_trajectory_logger.py` 完整覆盖 `AC-05`（含崩溃时间窗故障注入与取消写入/关闭排空测试）。
- [x] 跑通 `python Civ5AgentBridge\tests\run_m4pkg4_tests.py` 退出码 `0`，完成 Codex `gpt-6.2-sol`（`medium`）评审 `PASS`，更新进度台账与交接窗口。

### 阶段 S4：阶段 ④ `ModelFactory`（依赖 ① `MediaAssetStore`）
- [x] 新建 `src/civ5_agent_console/orchestrator/foundation/model_factory.py`（实现 `ModelFactoryPort`、`ModelFactoryConfig`、`ManagedLlmCancelScope`，落地 KV-Cache 前缀锚定、超预算一次性 LLM 摘要折叠与多工具配对链保护、`ImageRef` 延迟读盘、跨线程安全取消与单活保护、完整事件封套转发、`allow_mcp_tools=False`/`force_disable_mcp=True`、严格快速失败、`evaluate_kev` 溢出安全确定性桩与真实分支 `StructuredOutputError` 及热切一致性，100% 中文 docstring）。
- [x] 更新 `src/civ5_agent_console/orchestrator/foundation/__init__.py` 完整导出四大实现类与配置类。
- [x] 新建 `tests/m4/foundation/test_model_factory.py` 完整覆盖 `AC-06`、`AC-07`、`AC-08`（局部 Mock `RuntimeControlPort`、`OrchestratorEventSinkPort` 与自定义测试网关/Provider，不设跨包 `tests/m4/fakes/`）。
- [x] 跑通 `python Civ5AgentBridge\tests\run_m4pkg4_tests.py --strict-all` 退出码 `0`，完成 Codex `gpt-6.2-sol`（`high`）全量异构评审 `PASS`，更新进度台账与交接窗口。

### 阶段 S5：阶段 ⑤ 独立全量验收测试阶段（支持分会话接力）
- [x] **批次 S5-A（`M4-Pkg4` 专项全量验收与契约对账）**：
  - [x] 执行 `run_m4pkg4_tests.py`（默认、`--strict-all`、`-k` 命中与无匹配退出码核验）；
  - [x] 执行 `pytest -v -W error` 复核 `tests/m4/foundation/` 全部测试文件；
  - [x] 完成 `AC-01` ~ `AC-09`（及 `AC-10` Pkg4 部分）逐项实测签收于 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md) §四。
- [x] **批次 S5-B（全仓上游零回归与白名单/封版审计）**：
  - [x] 执行五个独立上游回归脚本及根目录默认 pytest，全部退出 `0`，根 pytest 为 `669 passed`。
  - [x] `run_m4pkg4_tests.py --with-regression` 复跑退出 `0`，静态审计 `5/5`、专项 `206 passed`、五套上游回归通过，已签收 `AC-10`。
  - [x] 以 `c820b24` 为基线审计逐提交历史、净差异、工作区和忽略项，核验封版零改动及数据目录零残留。已签收 `AC-02`、`AC-11`。

### 阶段 S6：阶段 ⑥ 出结论、更新上位文档与功能/调用接口说明书
- [x] 编制并交付 `docs/M4/foundation/M4-Pkg4功能与调用接口说明书.md`（覆盖四大组件职责边界、单写者与磁盘目录规范、完整方法签名/参数/返回值/异常说明、调用示例与并发/`aclose()` 生命周期注意事项）。
- [x] 更新上位 [`模块4设计进度.md`](../docs/模块4设计进度.md)（将 `M4-Pkg4` 状态置为 `✅ 已完成`、追加会话日志并在 §4.3 登记 `M4-SYNC-03`）、[`模块4内部接口说明.md`](../docs/模块4内部接口说明.md)（按 `M4-SYNC-03` 同步 §3.1.3 在途标记清除时机、§3.1.4 取消传播双路径对齐 §5.2 及 `cached_tokens` 兼容占位说明）及 [`模块4设计说明.md`](../docs/模块4设计说明.md)（按 `M4-SYNC-03` 同步 §4.4 L212 / §5.3 L343 在途标记清除时序及 §4.5 L232 `cached_tokens` 兼容占位说明）。
- [x] 完成 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md) §四 `AC-12` 终版签收与本文档结项更新，向用户出具正式验收结论。

---

## 六、 待审批验收/契约变更申请台账

> [!NOTE]
> 常规开发期间本表应保持为空。若开发或验收会话遇到客观不可抗力确需调整 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md) 或跨包契约，必须先在此登记并**等待用户显式书面批准**后再执行。

| 申请编号 | 提出会话 / 日期 | 涉及条款或契约文件 | 变更原因与影响评估 | 建议修订方案 | 审批状态 |
| :---: | :---: | :--- | :--- | :--- | :---: |
| `P4-CR-01` | `Session 6 / 2026-12-11` | `AC-10`、`AC-11`。涉及 `tests/m3/test_agy_provider.py` 与 `tests/m4/test_p2_stage3_agy_cli.py` | 联动回归三轮均出现 M3 限时试验缺少 PID 文件，短临时路径复跑另出现 M4-P2 两项 PID 等待超时。 | 仅修改这两个历史测试文件，使用有界启动就绪同步验证实际伪 CLI PID，保留超时、取消、关闭及零孤儿断言。继续使用冻结验收命令。 | 用户于 2026-12-11 明确批准 |

---

## 七、 各会话交接日志窗口区（Session Handoff Window）

> **填写规范**：每个工作会话结束前，按时间顺序在下方追加一张完整交接卡片，严禁覆盖历史卡片；卡片中必须写明“修改文件清单”“实测与评审结果”及面向下一会话的“接力起手指令”。

---

### 交接窗口 `Session 0` — 2026-12-11（`Plan`：任务分解、`/grill-me` 决策锁定、验收基线编制与 Codex 评审闭环）
* **认领阶段**：`Plan`（规划与冻结验收基线制定）
* **阶段结果**：`✅ Plan 已完成（Codex 第 12 轮全量复审 PASS，验收要求已正式冻结为 v1.0），下一阶段进入 S1`
* **完成事项**：
  1. 完整研读上位 [`模块4设计进度.md`](../docs/模块4设计进度.md)、[`模块4设计说明.md`](../docs/模块4设计说明.md)、[`模块4内部接口说明.md`](../docs/模块4内部接口说明.md) 与 `M4-C0`（`ports.py`、`schemas/{orchestrator,jev,events}.py`）、`llm_gateway` 源码，锁定起始基线提交 `c820b24`；
  2. 通过 `/grill-me` 与用户逐一拍板锁定全部 5 项 `M4-Pkg4` 专项决策（`P4-D1` ~ `P4-D5`）；
  3. 编制 [`M4-Pkg4任务进度.md`](M4-Pkg4任务进度.md) 与 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md)（`v1.0-rc1`）；
  4. 调用 Codex `gpt-6.2-sol`（`medium`）执行第 1 轮只读评审，捕获 2×P0（在途标记过早清除窗口、`AC-07.2` 100ms 指标与 `agy` 清理耗时冲突）+ 10×P1（取消作用域竞态与跨线程安全、取消等待者提前放锁、多文件失败边界与 JSONL 原子重写、Windows 设备名/符号链接/正浮点校验、超预算折叠边界与缺图检查范围、网关/事件字段映射与封套序号、Kev 数值防溢出/失败异常/热切一致性、回填短码漂移、非法媒体 ID 构造器冲突、基线提交审计与 `__init__.py` 覆盖）+ 3×P2（候选冻结标识与自指消除、S5 全运行模式验证、边界细节对齐），全部 15 项 100% 采纳修复升级至 `v1.0-rc2`，准备发起第 2 轮全量复审。
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4任务进度.md`
  * `[NEW]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4验收要求.md`
* **实测与评审记录**：
  * 第 1 轮 Codex `gpt-6.2-sol`（`medium`）评审：`NEEDS_REVISION`（2×P0 + 10×P1 + 3×P2，第 2 轮核验已 100% 闭环）；
  * 第 2 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：`NEEDS_REVISION`（新增 2×P1：区分三类出站调用上下文参数透传、`ManagedLlmCancelScope.bind_task/clear_task` 所属事件循环线程约束，均已采纳修复升级至 `v1.0-rc3`）；
  * 第 3 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：`NEEDS_REVISION`（3×P1：`AC-08` 分支 B 补齐 `timeout_sec` 断言、`bind_task`/`clear_task` 捕获无循环 `RuntimeError` 转 `OrchestratorConfigError` 并覆盖两类非所属线程用例、明确外层取消传播对齐上位 §5.2 并纳入 `M4-SYNC-03` 同步 §3.1.4；均已采纳修复升级至 `v1.0-rc4`）；
  * 第 4 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：`NEEDS_REVISION`（0×P0 + 8×P1 + 2×P2：`evaluate_kev` 完整路由参数与载荷序列化、摘要与主推理共用受管取消助手且保护 Provider 清理、双 `aclose()` 共享排空与在途 Kev 收束、Windows 重解析点/Junction 检测、`game_id` 大小写无碰撞目录映射、`M4-SYNC-03` 同步《模块4设计说明.md》两处与 `cached_tokens` 兼容占位裁定、Kev 大整数 `10**400` 饱和截断、`AC-06.5` 补齐 `tool_calls`/`stop_reason` 断言、统一 Plan 退出与 S1 进入冻结口径；全部 10 项已采纳修复升级至 `v1.0-rc5`）；
  * 第 5 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：`NEEDS_REVISION`（4×P1 + 2×P2：`encode_game_dir_name` 改用 100% 可逆无碰撞纯小写 Base32 编码消灭 32 位哈希碰撞、统一 `_task_cancel_dispatched` 同步状态封堵“外层先取消→作用域后取消”二次中断、`ModelFactory.aclose()` 共享任务加 `asyncio.shield` 保护、明确兼容封版 `parse_target_spec` 的单/双段 Profile ID 路由透传边界、统一物理目录符号 `<game_dir>` 及 `AC-08.3` 补齐 `system_prompt`/`response_model` 断言；全部 6 项已采纳修复升级至 `v1.0-rc6`）；
  * 第 6 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：`NEEDS_REVISION`（0×P0 + 0×P1 + 1×P2：§二 `P4-D3` 残余一处 `<game_id>` 物理路径表述未改为 `<game_dir>`，经全文扫描确认无其他残留，已修复升级至 `v1.0-rc7`）；
  * 第 7 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：`NEEDS_REVISION`（0×P0 + 1×P1 + 0×P2：单段 Profile + `model_override` 走 `profile_override=None` 会因 `gateway.generate` 二次查表在热切窗口形成混合配置；已改为基于入口冻结快照直接通过公开 `gateway.registry.get_or_create(profile, gateway.config)` + 冻结 `LLMGenerateRequest` 执行，零二次路由解析、100% 兼容单/双段 Profile 且零侵入封版网关，同步在 `AC-08.3` 增补确定性屏障热切用例，升级至 `v1.0-rc8`）；
  * 第 8 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：`NEEDS_REVISION`（0×P0 + 6×P1 + 2×P2：Kev 直调通过 `await gateway.__aenter__()` 执行公开关闭检查并明确网关独占所有权、Kev 共享 `shield` 与单次取消派发并在清理彻底完成后移出登记、`STEP_ESCALATION` 严格拒绝任何候选输出、`resolve_foundation_root` 使用 `os.path.abspath` 保留原始链接供 `lstat` 检测、`AC-04.3` 明确账本与历史独立取值、轨迹去重重试保留已落盘派生字段、`AC-08.3` 显式断言 `router.resolve` 调用次数 == 1 与修正“独立路由目标副本”表述、回填 `unit_hp` 按类型分支计算免 `10**400` 溢出；全部 8 项已采纳修复升级至 `v1.0-rc9`）；
  * 第 9 / 9-R 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：第 9 轮偶发流断连，补跑第 9-R 轮返回 `NEEDS_REVISION`（0×P0 + 2×P1 + 2×P2：归一化前拦截 `..` 并自盘符起逐级检查显式 `root_dir` 祖先段重解析点、`ModelFactory.aclose()` 排空隔离单条在途任务 `CancelledError`/清理异常并在 `finally` 必关网关、`AC-05.5` 补齐 `next_turn_hp_delta == snap.hp - 10**400` 精确落盘断言、统一摘要折叠跳过条件并覆盖“不可折叠部分超预算且前序非空”用例；全部 4 项已采纳修复升级至 `v1.0-rc10`）；
  * 第 10 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：`NEEDS_REVISION`（0×P0 + 2×P1 + 0×P2：`bind_task` 释放非重入锁后再调用 `request_task_cancel_once` 消除死锁、`resolve_foundation_root` 显式拦截 Windows 盘符相对路径如 `D:store`；均已采纳修复升级至 `v1.0-rc11`）；
  * 第 11 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：`NEEDS_REVISION`（0×P0 + 3×P1 + 2×P2：`AC-07.2` 死锁回归用例改用独立子进程 + 父进程墙钟超时、主推理/摘要/Kev 等待路径先收集终态防外层取消被清理异常覆盖、`ManagedLockedIoExecutor.aclose_and_drain` 用 `return_exceptions=True` 隔离单条写盘失败继续排空、`cancel()` 跨线程回调统一复用 `request_task_cancel_once`、`AC-11` 补齐 `git log --name-status c820b24..HEAD` 逐提交路径审计；全部 5 项已采纳修复升级至 `v1.0-rc12`）；
  * 第 12 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：**`VERDICT: PASS`**（0×P0 / 0×P1 / 0×P2，确认前 11 轮全部整改项 100% 闭环且零新缺陷，两份文档版本、条款、阶段计划与命令清单完全自洽，具备提交用户确认冻结并进入 `S1` 的条件）。
* **交接给下一会话的接力起手指令（认领阶段 `S1`）**：
  1. 阅读本文档 §一~§五（`S1` 清单）与冻结版 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md)（重点 `AC-01`、`AC-02`、`AC-03`、`AC-09`）；
  2. 新建 `orchestrator/foundation/_storage.py`、`media_asset_store.py`、`__init__.py`、`tests/m4/foundation/test_media_asset_store.py` 与 `tests/run_m4pkg4_tests.py`；
  3. 跑通 `python Civ5AgentBridge\tests\run_m4pkg4_tests.py` 并通过 Codex `gpt-6.2-sol`（`medium`）评审 `PASS` 后，更新本文档并追加 `Session 1` 交接卡片。

---

### 交接窗口 `Session 1` — 2026-12-11（`S1`：共享存储底座 `_storage.py`、`MediaAssetStore` 与两阶段验收脚本 `run_m4pkg4_tests.py`）
* **认领阶段**：`S1`（阶段 ①：`MediaAssetStore` 与共享存储/验收底座）
* **阶段结果**：`✅ S1 已完成（Codex 第 2 轮全量复审 PASS，0×P0 / 0×P1 / 0×P2），下一阶段进入 S2`
* **完成事项**：
  1. 实现共享存储与安全底座 `orchestrator/foundation/_storage.py`：默认数据目录探测、Windows 盘符相对路径与无盘符根相对路径拦截、祖先/根/子段重解析点（Symlink/Junction）与词法前置包含校验、纯小写 Base32 无碰撞 `encode_game_dir_name`、严格整数校验、句柄关闭后 `os.replace` 原子写盘及 `ManagedLockedIoExecutor`（外层取消不提前放锁、`aclose_and_drain` 异常隔离与等待者取消保护）；
  2. 实现 `orchestrator/foundation/media_asset_store.py`（`MediaAssetStore`，与 `MediaAssetStorePort` 四方法逐符号对齐）与渐进导出 `orchestrator/foundation/__init__.py`：PNG 魔数校验、`_index.json` 发布权威与跨线程 `RLock` 同步、冷启动解析、非法 `image_ref_id` 安全占位异常、`list_turn_assets` PNG 魔数/`byte_size`/SHA-256 完整性校验、`.meta.json` 必需 `short_codes` 列表校验及孤儿文件清理；
  3. 实现两阶段一键验收脚本 `tests/run_m4pkg4_tests.py`（支持自动切入 `.venv`、默认/`--strict-all`/`-k`/`--filter`/`--with-regression`；阶段 1 覆盖白名单+黑名单 AST 依赖审计、导入别名解析、全标识符规则词扫描、100% 中文 docstring 审计、模块-单测配对核验与干净子进程零急切加载）与完整单测 `tests/m4/foundation/test_media_asset_store.py`（含 9 组 AST 反例/正例测试）；
  4. 历经 2 轮 Codex `gpt-6.2-sol`（`medium`）异构只读评审闭环，全部整改项 100% 落地并通过第 2 轮全量复审 `VERDICT: PASS`。
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/__init__.py`
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/_storage.py`
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/media_asset_store.py`
  * `[NEW]` `Civ5AgentBridge/tests/m4/foundation/__init__.py`
  * `[NEW]` `Civ5AgentBridge/tests/m4/foundation/test_media_asset_store.py`
  * `[NEW]` `Civ5AgentBridge/tests/run_m4pkg4_tests.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4任务进度.md`
* **实测与评审记录**：
  * 第 1 轮 Codex `gpt-6.2-sol`（`medium`）评审：`NEEDS_REVISION`（0×P0 / 2×P1 / 1×P2：`list_turn_assets` 补齐 PNG 完整性校验、`run_m4pkg4_tests.py` AST 门禁补齐别名解析与规则标识符扫描及反例单测、元数据解析要求 `short_codes` 为必需列表字段；全部 3 项已采纳修复并补测）；
  * 第 2 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：**`VERDICT: PASS`**（0×P0 / 0×P1 / 0×P2，确认前轮 3 项 100% 闭环且零新缺陷）；
  * 实测命令：`python "Civ5AgentBridge\tests\run_m4pkg4_tests.py"`、`--strict-all`、`-k "MediaAssetStore"`、`--filter "__nonexistent_case_should_fail__"`（预期退出码 `1`）与 `.venv\Scripts\pytest.exe -v -W error "Civ5AgentBridge\tests\m4\foundation"` 全部达标（阶段 1 `5/5` 通过，阶段 2 **`104 passed`**，零告警）；
  * 封版与残留核验：相对基线 `c820b24` 封版目录 `git diff --stat` 为空，`Test-Path "Civ5AgentBridge\data\m4_foundation"` 为 `False`。
* **交接给下一会话的接力起手指令（认领阶段 `S2`）**：
  1. 阅读本文档 §一~§五（重点 §4.2 `HandoffStore` 详细设计与 `S2` 清单）及冻结版 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md)（重点 `AC-04`、`AC-02`、`AC-09`）；
  2. 复用 `_storage.py` 新建 `orchestrator/foundation/handoff_store.py`（实现 `HandoffStorePort`），更新 `orchestrator/foundation/__init__.py` 追加导出 `HandoffStore`，新建 `tests/m4/foundation/test_handoff_store.py` 完整覆盖 `AC-04`；
  3. 跑通 `python Civ5AgentBridge\tests\run_m4pkg4_tests.py --strict-all` 并通过 Codex `gpt-6.2-sol`（`medium`）评审 `PASS` 后，更新本文档并追加 `Session 2` 交接卡片。

---

### 交接窗口 `Session 2` — 2026-12-11（`S2`：`HandoffStore` 与单元测试 `test_handoff_store.py`）
* **认领阶段**：`S2`（阶段 ②：`HandoffStore`）
* **阶段结果**：`✅ S2 已完成（Codex 第 2 轮全量复审 PASS，0×P0 / 0×P1 / 0×P2，基线 396c737），下一阶段进入 S3`
* **完成事项**：
  1. 复用 `_storage.py` 新建 `orchestrator/foundation/handoff_store.py`（`HandoffStore`，与 `HandoffStorePort` 全部 3 个异步方法逐符号精确对齐）：
     * 按原始 `game_id` 经 `ManagedLockedIoExecutor.run_locked` 串行化读写，物理路径采用 `encode_game_dir_name(game_id)` 与全链路 `ensure_contained_path` + `atomic_write_json`；
     * `commit_turn_handoff` 校验 `game_id` 一致性、自动补齐空 `finalized_at_iso`（不修改入参）、先写 `turns/turn_NNNN.json` 再按需整表原子替换 `ledger.json`（保留写账本失败向上抛 `OSError` 与旧账本完好重试幂等语义）；
     * `load_turn_memory` 实现账本与历史独立取值、严格过滤 `from_turn < current_turn`、`last_turn_handoff` 与 `recent_turn_summaries`（升序、`recent_window=0` 边界）零重复及确定性零 LLM 摘要模板 `_format_compact_handoff_summary`；
     * `query_handoff_history` 实现 `[start_turn, end_turn]` 闭区间、8 域大小写不敏感子串检索、降序 `limit` 截断及严格整数校验；
     * 补齐构造期 `root_dir` 及运行期 `game_dir`/`turns_dir`/`ledger.json`/`turn_NNNN.json` 异常文件/目录错位占位防护，统一转为 `OrchestratorConfigError`；
  2. 更新 `orchestrator/foundation/__init__.py` 追加导出 `HandoffStore` 并同步更新模块级中文 docstring；
  3. 新建 `tests/m4/foundation/test_handoff_store.py`（共 32 个用例，全量隔离于 `tmp_path`），完整覆盖 `AC-04.1`~`AC-04.4` 及 `AC-01` 路径安全、Windows 大小写变体并发/重启物理隔离与目录/文件错位占位边界；
  4. 历经 2 轮 Codex `gpt-6.2-sol`（`medium`）异构只读评审闭环，第 1 轮唯一 P1 100% 整改并补测，第 2 轮全量复审 `VERDICT: PASS`。
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/handoff_store.py`
  * `[MOD]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/__init__.py`
  * `[NEW]` `Civ5AgentBridge/tests/m4/foundation/test_handoff_store.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4任务进度.md`
* **实测与评审记录**：
  * 第 1 轮 Codex `gpt-6.2-sol`（`medium`）评审：`REJECT`（0×P0 / 1×P1 / 0×P2：对局目录或 `turns` 目录被异常普通文件占用、根目录为普通文件时未转为 `OrchestratorConfigError` 且缺少对应单测覆盖；已 100% 修复并补齐 3 个错位占位单测，保留写账本 `OSError` 传播语义）；
  * 第 2 轮 Codex `gpt-6.2-sol`（`medium`）全量复审：**`VERDICT: PASS`**（0×P0 / 0×P1 / 0×P2，基线 `396c737`，确认前轮 P1 彻底闭环且零新缺陷）；
  * 实测命令：`python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" --strict-all`（阶段 1 `5/5` 通过，阶段 2 **`136 passed`**，退出码 `0`）、`python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" -k "HandoffStore"`（`32 passed`，退出码 `0`）、`.venv\Scripts\pytest.exe -v -W error "Civ5AgentBridge\tests\m4\foundation\test_handoff_store.py"`（**`32 passed`**，零告警，退出码 `0`）；
  * 封版与残留核验：相对基线 `c820b24` 封版目录 `git diff --stat` 为空，`Test-Path "Civ5AgentBridge\data\m4_foundation"` 为 `False`。
* **交接给下一会话的接力起手指令（认领阶段 `S3`）**：
  1. 阅读本文档 §一~§五（重点 §4.3 `TrajectoryLogger` 详细设计与 `S3` 清单）及冻结版 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md)（重点 `AC-05`、`AC-01`、`AC-02`、`AC-09`）；
  2. 复用 `_storage.py` 新建 `orchestrator/foundation/trajectory_logger.py`（实现 `TrajectoryLoggerPort` + `aclose()`），更新 `orchestrator/foundation/__init__.py` 追加导出 `TrajectoryLogger`，新建 `tests/m4/foundation/test_trajectory_logger.py` 完整覆盖 `AC-05`（含崩溃在途时间窗故障注入、`unit_id` 优先回填防短码漂移、`10**400` 任意精度整数差与 `aclose()` 排空隔离）；
  3. 跑通 `python Civ5AgentBridge\tests\run_m4pkg4_tests.py --strict-all` 并通过 Codex `gpt-6.2-sol`（`medium`）评审 `PASS` 后，更新本文档并追加 `Session 3` 交接卡片。

---

### 交接窗口 `Session 3` — 2026-12-11（`S3`：`TrajectoryLogger` 与单元测试 `test_trajectory_logger.py`）
* **认领阶段**：`S3`（阶段 ③：`TrajectoryLogger`）
* **阶段结果**：`✅ S3 已完成（Codex 第 1 轮全量评审 PASS，0×P0 / 0×P1 / 0×P2，基线 6883590），下一阶段进入 S4`
* **完成事项**：
  1. 复用 `_storage.py` 新建 `orchestrator/foundation/trajectory_logger.py`（`TrajectoryLogger`，与 `TrajectoryLoggerPort` 全部 6 个异步方法逐符号精确对齐，并实现 `aclose()`）：
     * 按原始 `game_id` 经 `ManagedLockedIoExecutor.run_locked(..., check_open=self._ensure_open)` 串行化读写，物理路径采用 `encode_game_dir_name(game_id)` 与全链路 `ensure_contained_path` + 构造期/运行期目录与文件错位占位防护；
     * `enter_tier3_inflight` / `clear_tier3_inflight` / `persist_tier3_run` 严格遵守 `M4-SYNC-03` 在途标记边界：`enter_tier3_inflight` 不覆写已有未封口旧标记、`persist_tier3_run` 仅原子落盘步进明细与 `jev_samples.jsonl` 绝不提前清除在途标记、`clear_tier3_inflight` 幂等删除；
     * `jev_samples.jsonl`、`tier2_traces.jsonl`、`overrides.jsonl` 全部采用受管 per-game 锁下读取既有行、按主键幂等去重合并并整文件原子替换，重放原始记录时严密保留既有非空派生字段（`survived_next_turn`、`next_turn_hp_delta`、`outcome_score`、`human_override_label`）；
     * `backfill_turn_outcomes` 实现 `current_turn == 0` 校验后返回 `0`、稳定整数 `unit_id` 优先（不回退 `short_code` 防跨回合短码漂移）、无整数 ID 时 `short_code` 唯一命中与多条歧义脱敏告警跳过、未知/阵亡判 `-1.0`、`unit_hp = 10**400` 任意精度整数差免疫 `OverflowError` 及严格零《文明 5》规则耦合；
     * `log_human_override` 按先原子回写 `jev_samples.jsonl`/`tier2_traces.jsonl` 命中标签、再按规范 JSON SHA-256 前 16 位确定性 `override_id` 幂等落盘 `overrides.jsonl` 执行双写；
     * `aclose()` 委托 `ManagedLockedIoExecutor.aclose_and_drain` 同步置闭并排空在途与排队写入，隔离单条 `OSError`、保护关闭等待者取消与外层写入取消锁序，关闭后拒绝全部写入/回填/在途操作；
  2. 更新 `orchestrator/foundation/__init__.py` 追加导出 `TrajectoryLogger` 并同步更新模块级中文 docstring 与 `__all__`；
  3. 新建 `tests/m4/foundation/test_trajectory_logger.py`（共 21 个用例，全量隔离于 `tmp_path`），完整覆盖 `AC-05.1`~`AC-05.7`、`AC-01` 路径与错位占位安全、崩溃在途时间窗故障注入、`10**400` 任意精度整数差落盘重读断言及 Windows 大小写变体并发/重启物理隔离；
  4. 经 Codex `gpt-6.2-sol`（`medium`）第 1 轮异构只读评审一次 `VERDICT: PASS`（0×P0 / 0×P1 / 0×P2）。
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/trajectory_logger.py`
  * `[MOD]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/__init__.py`
  * `[NEW]` `Civ5AgentBridge/tests/m4/foundation/test_trajectory_logger.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4任务进度.md`
* **实测与评审记录**：
  * 第 1 轮 Codex `gpt-6.2-sol`（`medium`）异构只读评审：**`VERDICT: PASS`**（0×P0 / 0×P1 / 0×P2，基线 `6883590`，独立复跑 `pytest -q -W error` `21 passed` 与 `run_m4pkg4_tests.py --strict-all` `157 passed`、阶段 1 静态审计 `5/5`）；
  * 实测命令：`python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" --strict-all`（阶段 1 `5/5` 通过，阶段 2 **`157 passed`**，退出码 `0`）、`python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" -k "TrajectoryLogger"`（`21 passed, 136 deselected`，退出码 `0`）、`.venv\Scripts\pytest.exe -v -W error "Civ5AgentBridge\tests\m4\foundation\test_trajectory_logger.py"`（**`21 passed`**，零告警，退出码 `0`）；
  * 封版与残留核验：相对基线 `c820b24` 封版目录 `git diff --stat` 为空，`Test-Path "Civ5AgentBridge\data\m4_foundation"` 为 `False`。
* **交接给下一会话的接力起手指令（认领阶段 `S4`）**：
  1. 阅读本文档 §一~§五（重点 §4.4 `ModelFactory` 详细设计与 `S4` 清单）及冻结版 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md)（重点 `AC-06`、`AC-07`、`AC-08`、`AC-02`、`AC-09`）；
  2. 新建 `orchestrator/foundation/model_factory.py`（实现 `ModelFactoryPort`、`ModelFactoryConfig`、`ManagedLlmCancelScope`，依赖 `MediaAssetStorePort` 与已封版 `llm_gateway`），更新 `orchestrator/foundation/__init__.py` 完整导出四大实现类与配置类，新建 `tests/m4/foundation/test_model_factory.py` 完整覆盖 `AC-06`、`AC-07`、`AC-08`；
  3. 跑通 `python Civ5AgentBridge\tests\run_m4pkg4_tests.py --strict-all` 并通过 Codex `gpt-6.2-sol`（`medium`）评审 `PASS` 后，更新本文档并追加 `Session 4` 交接卡片。

---

### 交接窗口 `Session 4` — 2026-12-11（`S4`：`ModelFactory`、完整包导出与单元测试 `test_model_factory.py`）
* **认领阶段**：`S4`（阶段 ④：`ModelFactory`，依赖 ① `MediaAssetStore`）
* **阶段结果**：`✅ S4 已完成（Codex gpt-6.2-sol high 分段 S4-1 R2 PASS + S4-2 全量 R1 PASS，0×P0 / 0×P1 / 0×P2，基线 70a61f1），下一阶段进入 S5-A`
* **完成事项**：
  1. 新建 `orchestrator/foundation/model_factory.py`（实现 `ModelFactoryConfig`、`ManagedLlmCancelScope`、`ModelFactory`，与 `ModelFactoryPort` 5 个方法及 `LlmCancelScopePort` 3 个成员逐符号精确对齐，100% 中文 docstring）：
     * `ManagedLlmCancelScope`：跨线程安全 `cancel()`/`is_cancelled`/`cancel_reason` 锁定首次原因；`bind_task`/`clear_task`/`request_task_cancel_once` 严格校验所属事件循环线程（捕获 `RuntimeError` 或异循环均抛 `OrchestratorConfigError`）；`bind_task` 释放非重入锁后再触发 `request_task_cancel_once` 防预取消死锁；三路径共享 `_task_cancel_dispatched` 保证单次取消派发；
     * `generate_step`：单活并发保护与 `runtime_ctrl.bind_llm_cancel_scope` 异常安全清理；静态前缀原序锚定与 `memory_block` 置顶；超上下文预算按 `call_id`/`tool_call_id` 完整配对链回溯执行恰好一次纯文本摘要折叠（图像纯文本占位不读盘，空前序跳过，折叠后仍超预算记脱敏 warning 不二次折叠）；摘要与主推理共用基于 `done_event` 的受管取消等待助手（免疫调用方残留 `cancelling()` 误判，杜绝 `asyncio.shield` 经事件循环异常处理器泄露未脱敏 Provider 清理异常，严格按外层取消 > 作用域取消 > 任务异常优先级裁决）；摘要与主推理间隙复检取消后仅对实际出站消息经 `MediaAssetStorePort.resolve_local_path` 延迟读盘；流式回调封装真实 `OrchestratorEventDTO(LLM_STREAM_CHUNK)`（单调递增 `seq` 与 `chunk_seq=ev.seq`）并异常隔离；响应完整映射且 `cached_tokens=0` 兼容占位；
     * `evaluate_kev`：入口单次 `router.resolve("JEV_COLDSTART")` 锁定独立副本防并发热切撕裂；`mock` 分支采用零《文明 5》规则耦合的溢出安全确定性特征评估桩（`10**400` 饱和截断 + 字典序破平）；真实分支先经公开 `await _gateway.__aenter__()` 校验网关未关闭再直调 `registry.get_or_create` + 冻结 `LLMGenerateRequest`，登记 `_ManagedKevCall` 共享单次取消与 `done_event` 清理保护，严格校验 `parsed_model`（含 `STEP_ESCALATION` 严禁携带非空 `scored_actions`/`selected_candidate_id`），违规抛 `StructuredOutputError`；
     * `switch_role_model` / `get_routing_snapshot` / `aclose()`：三角色精确映射、热切原子转发与三角色只读副本；`aclose()` 同步置闭并采用共享 `_close_task` + `_close_done_event` 等待，先收束在途 `generate_step` 与全部 `_active_kev_calls`（隔离单条取消/清理异常），`finally` 必关闭底层 `_gateway`；
  2. 更新 `orchestrator/foundation/__init__.py` 完整导出四大实现类与配置/作用域类（`MediaAssetStore`、`HandoffStore`、`TrajectoryLogger`、`ModelFactory`、`ModelFactoryConfig`、`ManagedLlmCancelScope`）并同步更新模块级中文 docstring 与 `__all__`；
  3. 新建 `tests/m4/foundation/test_model_factory.py`（共 49 项用例，全部局部替身且数据隔离于 `tmp_path`，无 `tests/m4/fakes/`），完整覆盖 `AC-06`、`AC-07`、`AC-08`（含独立子进程预取消死锁回归、`fold`/`main`/`kev` 双向对称双重取消与清理期脱敏异常零泄露、真实 `LLMGateway` 同步屏障热切断言 `router.resolve` 调用次数 == 1、`10**400` 溢出安全及全部 7 类 `StructuredOutputError` 失败契约）；
  4. 按 `$t3-orch` 分段执行与独立异构验收闭环：`S4-1` 经 Codex `gpt-6.2-sol`（`high`）2 轮评审 `PASS`，`S4-2` 暨 S4 全阶段经 Codex `gpt-6.2-sol`（`high`）第 1 轮评审一次 `PASS`。
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/model_factory.py`
  * `[MOD]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/__init__.py`
  * `[NEW]` `Civ5AgentBridge/tests/m4/foundation/test_model_factory.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4任务进度.md`
* **实测与评审记录**：
  * `S4-1` 第 1 轮 Codex `gpt-6.2-sol`（`high`）异构只读评审：`REJECT`（0×P0 / 3×P1 / 1×P2：`bind_llm_cancel_scope` 移入 `try/finally` 防绑定异常污染状态、放弃 `cancelling() > 0` 与 `asyncio.shield` 改用 `done_event` 等待模式消除残留取消计数误判与事件循环异常泄露、不可哈希 `role` 统一抛 `OrchestratorConfigError`；全部 4 项 100% 采纳修复）；
  * `S4-1` 第 2 轮 Codex `gpt-6.2-sol`（`high`）异构只读复审：**`VERDICT: PASS`**（0×P0 / 0×P1 / 0×P2，基线 `70a61f1`）；
  * `S4-2`（暨 S4 全阶段）第 1 轮 Codex `gpt-6.2-sol`（`high`）异构只读评审：**`VERDICT: PASS`**（0×P0 / 0×P1 / 0×P2，基线 `70a61f1`，独立复跑全绿零告警）；
  * 实测命令：`python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" --strict-all`（阶段 1 `5/5` 通过，阶段 2 **`206 passed`**，退出码 `0`）、`python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" -k "ModelFactory"`（`49 passed, 157 deselected`，退出码 `0`）、`.venv\Scripts\pytest.exe -v -W error "Civ5AgentBridge\tests\m4\foundation\test_model_factory.py"`（**`49 passed`**，零告警，退出码 `0`）；
  * 封版与残留核验：相对基线 `c820b24` 封版目录零改动，`Test-Path "Civ5AgentBridge\data\m4_foundation"` 为 `False`，无 `tests/m4/fakes/`。
* **交接给下一会话的接力起手指令（认领阶段 `S5-A`）**：
  1. 阅读本文档 §一~§五（`S5-A` 清单）及冻结版 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md) §二~§四（`AC-01` ~ `AC-10` 与 `S5-A` 命令清单）；
  2. 按 §三 `批次 S5-A` 依次执行 `run_m4pkg4_tests.py`（默认、`--strict-all`、`-k "MediaAssetStore"`、`--filter "__nonexistent_case_should_fail__"` 预期非零退出码）与 `.venv\Scripts\pytest.exe -v -W error "Civ5AgentBridge\tests\m4\foundation"`，并核验 `ports.py` `inspect.signature` 逐符号对账与 100% 中文 docstring 覆盖；
  3. 在 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md) §四签收 `AC-01` ~ `AC-09`（及 `AC-10` Pkg4 部分）后，更新本文档 `S5-A` 状态并追加 `Session 5` 交接卡片（推进 `S5-B`）。

---

### 交接窗口 `Session 5` — 2026-12-11（`S5-A`：`M4-Pkg4` 专项全量验收与契约对账）
* **认领阶段**：`S5-A`（阶段 ⑤ 上篇：专项全量验收）
* **阶段结果**：`✅ S5-A 已完成，下一阶段进入 S5-B`
* **完成事项**：
  1. 读取并对照冻结版 `M4-Pkg4验收要求.md`，未修改验收条款正文。
  2. 执行默认 `run_m4pkg4_tests.py`。在仓库内可写临时目录 `TEMP/TMP` 下阶段 1 静态审计 `5/5`、阶段 2 `206 passed`、退出码 `0`。
  3. 执行严格模式 `run_m4pkg4_tests.py --strict-all -o cache_dir=.codex_pytest_cache_strict`，阶段 1 `5/5`、阶段 2 `206 passed`、退出码 `0`，零告警。
  4. 执行 `run_m4pkg4_tests.py -k MediaAssetStore`，`29 passed, 177 deselected`、退出码 `0`；执行无匹配过滤 `--filter __nonexistent_case_should_fail__`，按契约退出码 `1`。
  5. 执行 `.venv\\Scripts\\pytest.exe -v -W error tests/m4/foundation -o cache_dir=.codex_pytest_cache_standalone`，`206 passed`、退出码 `0`。
  6. 对 `MediaAssetStorePort`、`HandoffStorePort`、`TrajectoryLoggerPort`、`ModelFactoryPort` 与实现类执行 `inspect.signature` 及 `inspect.iscoroutinefunction` 逐符号核验，结果与端口契约一致；阶段 1 同时核验 6 个源码文件、51 个公开符号中文 docstring `100%` 覆盖及零共享 `tests/m4/fakes/`。
  7. 在 `M4-Pkg4验收要求.md` §四签收 `AC-01` ~ `AC-09`，并签收 `AC-10` 的 S5-A 部分；`AC-02`、`AC-10` 的 S5-B 部分继续由下一阶段完成。
* **本会话新增/修改文件清单**：
  * `[MOD]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4任务进度.md`
  * `[MOD]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4验收要求.md`
* **实测与评审记录**：
  * 默认与严格模式均通过，严格模式使用独立 pytest cache 目录以避开宿主 `.pytest_cache` 权限/目录竞争；独立 foundation pytest 全量通过。
  * 首次默认运行曾因宿主 `C:\Users\\Chen\\AppData\\Local\\Temp\\pytest-of-Chen` 无权限而出现环境错误，切换到仓库内临时目录后复跑全绿。该环境处理未修改源码或测试。
* **交接给下一会话的接力起手指令（认领阶段 `S5-B`）**：
  1. 依照冻结版 `M4-Pkg4验收要求.md` §三运行 `run_m2_tests.py`、`run_m3_tests.py`、`run_m4p1_tests.py`、`run_m4p2_tests.py`、`run_m4c0_tests.py --strict-all`、`run_m4pkg4_tests.py --with-regression` 与根目录默认 pytest。
  2. 以基线 `c820b24` 执行提交历史、`git diff --stat`、`git status --short --ignored=matching`、封版目录零改动及 `data/m4_foundation` 零残留审计，完成 `AC-02`、`AC-10`、`AC-11` 的 S5-B 签收。

---

### 交接窗口 `Session 6`（2026-12-11，S5-B 全量回归和封版审计）

* **阶段结果**。全量验收已执行。`AC-02`、`AC-11` 已签收，`AC-10` 待联动回归通过，`S6` 待启动。
* **独立回归与默认 pytest**。M2 为五套子回归通过、静态审计 `9/9`、集成测试 `54 passed`。M3 为 `93 passed`，M4-P1 为 `21 passed`，M4-P2 为 `56 passed`，M4-C0 严格模式为静态审计 `10/10`、`74 passed`。根目录默认 pytest 覆盖 `tests/m2`、`tests/m3`、`tests/m4`，缩短临时路径后为 `669 passed in 413.36s`。以上命令均退出 `0`。
* **联动回归**。`run_m4pkg4_tests.py --with-regression` 三轮的静态审计均为 `5/5`，foundation 均为 `206 passed`。三轮均因 M3 的 `test_timeout_cancel_and_aclose_leave_zero_orphan_pids` 在 `0.5s` 请求超时后读取 `pid_timeout.txt` 得到 `FileNotFoundError`，令整个命令退出 `1`。该用例独立 `-W error` 复测连续通过三次。第三轮另有 M4-P2 的 `test_stdin_block_cancel_and_timeout_cleanup_all_resources_and_keep_cursor` 和 `test_concurrent_shared_probe_one_waiter_cancel_does_not_abort_other_and_aclose_cleans_hanging_probe` 等待 PID 文件超时。涉及的 M3 与 M4-P2 测试文件和 AGY 驱动相对基线均无变更。
* **环境处理**。宿主默认临时目录和 pytest 缓存出现权限错误。根 pytest 首轮采用过深的替代临时目录，出现 8 项临时文件创建失败（`661 passed`）。改用工作区内短路径 `.ai/t` 作为进程级 `TEMP/TMP`，以 `PYTEST_ADDOPTS` 指向独立缓存，根目录默认用例全量通过。原始日志保存在外层工作区 `.ai/s5b-validation-20261211/`。
* **封版审计**。`c820b24..70a61f1` 共 5 个提交，已核对提交历史、净差异、未跟踪文件及忽略项。14 个变更路径均在 18 项交付白名单内，封版目录、`ports.py` 和 `pyproject.toml` 的历史与净差异为空，`data/m4_foundation/` 无测试残留。
* **本会话修改文件**。仅更新本进度台账与《M4-Pkg4验收要求.md》§四验收证据签收表。
* **接力条件**。按 §六 `P4-CR-01` 确认白名单外的两份历史测试文件可修改后，定位并修复启动时序，复跑独立回归、`--with-regression` 与根目录默认 pytest。联动回归退出 `0` 且基线审计符合获批范围后签收 `AC-10`，再进入 `S6`。

---

### 交接窗口 `Session 7`（2026-12-11，P4-CR-01 修复与 S5-B 复验）

* 用户明确批准 `P4-CR-01`。仅在 `tests/m3/test_agy_provider.py` 与 `tests/m4/test_p2_stage3_agy_cli.py` 调整启动就绪和 PID 验证时序。M3 在真实伪 CLI 写入 PID 后验证超时与进程回收。M4-P2 以伪 CLI 记录中的解释器 PID 识别业务进程和合并探针，验证 stdin 存在积压后取消，并验证等待者超时后关闭仍能回收探针。三个定向用例以 `-W error` 通过。
* `run_m2_tests.py` 的五套子回归及 54 项端到端测试通过。M3 通过 93 项，M4-P1 通过 21 项，M4-P2 通过 56 项。批跑误给 M4-C0 传入单独的 `-`，改用原命令 `run_m4c0_tests.py --strict-all` 复跑，静态审计 `10/10`、`74 passed`。
* `run_m4pkg4_tests.py --with-regression` 退出 `0`，静态审计 `5/5`、专项 `206 passed`、五套上游回归均通过。根默认 pytest 为 `669 passed in 402.41s`，退出 `0`。使用工作区短临时路径与独立缓存，日志位于外层工作区 `.ai/s5b-cr01/`。
* 复核 `c820b24..70a61f1` 的 5 个提交以及净差异、未跟踪文件和忽略项，14 个路径符合原白名单，2 个路径符合 `P4-CR-01`。封版源码及 `pyproject.toml` 零差异，`data/m4_foundation/` 无残留。清理本轮测试生成的 3 个快照。
* `AC-02`、`AC-10`、`AC-11` 已签收。S5-B 完成，`S6` 待启动。

---

### 交接窗口 `Session 8` — 2026-12-12（`S6`：功能与调用接口说明书交付、上位三件套 `M4-SYNC-03` 同步与 `M4-Pkg4` 正式结项）
* **认领阶段**：`S6`（阶段 ⑥：结项结论、上位文档更新与功能/调用接口说明书）
* **阶段结果**：`✅ S6 已完成（Codex gpt-6.2-sol high 第 3 轮异构全量复审 PASS，0×P0 / 0×P1 / 0×P2，基线 70a61f1），AC-01 ~ AC-12 全部签收，M4-Pkg4 正式结项`
* **完成事项**：
  1. 按 `$t3-orch` 编排流程执行只读规划与拆段，并行派发 L2 执行器完成 `S6-1`（新建《[`M4-Pkg4功能与调用接口说明书.md`](M4-Pkg4功能与调用接口说明书.md)》，逐符号对齐 `orchestrator/foundation` 全部 6 个导出符号、4 项 `ModelFactoryConfig` 配置、30 个公开构造/方法/属性签名、物理存储与路径安全、异常契约、`M4-SYNC-03` 跨包边界、并发/`aclose()` 生命周期及面向 `game_adapter`/`agent_graph`/`control_plane`/`M6-Lite`/`M5` 的调用指引）与 `S6-2`（按 `M4-SYNC-03` 精准同步上位 [`模块4内部接口说明.md`](../docs/模块4内部接口说明.md) §3.1.3/§3.1.4 与 [`模块4设计说明.md`](../docs/模块4设计说明.md) §4.4/§4.5/§5.3）；
  2. 历经 3 轮独立线程 `Codex / gpt-6.2-sol`（`high`）异构全量复审闭环：
     * 第 1 轮 `REJECT`（`0×P0 / 4×P1 / 4×P2`）：崩溃恢复清标补“结果持久化收敛后”、删去 `ModelFactory.aclose()` 不实重入防死锁描述、厘清 `resolve_local_path`/`get_asset_meta` 与 `list_turn_assets` 完整性校验及 `OrchestratorConfigError` 分支、厘清单文件原子替换与去重范围，及 4 项 P2 细节；全部 100% 修复；
     * 第 2 轮 `REJECT`（`0×P0 / 3×P1 / 3×P2`）：细化 `list_turn_assets` 相对路径预过滤与异常表、修正 `persist_tier3_run` 步骤引用错位并补 §1.1 单文件边界、统一 `aclose()` 对在途 `generate_step`（`FACTORY_CLOSED` 作用域取消）与 `evaluate_kev`（可传播 `CancelledError`）停机终态区分，及 3 项 P2（Kev 请求字段、`model_copy()` 独立副本、源码导航改为仓库相对路径）；全部 100% 修复；
     * 第 3 轮全量复审 **`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，基线 `70a61f1`，并独立复跑 30 项定向单测全绿）；
  3. 由主调度亲自收口三份台账文档：回写上位 [`模块4设计进度.md`](../docs/模块4设计进度.md)（`M4-Pkg4 ✅`、§4.3 登记 `M4-SYNC-03`、§5.2 追加结项日志）、在 [`M4-Pkg4验收要求.md`](M4-Pkg4验收要求.md) §四签收 `AC-12`（零改动 §二 冻结条款正文）、更新本文档总览看板/追踪表/Checklist 并追加本结项交接卡片。
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4功能与调用接口说明书.md`
  * `[MOD]` `Civ5AgentBridge/docs/M4/docs/模块4内部接口说明.md`
  * `[MOD]` `Civ5AgentBridge/docs/M4/docs/模块4设计说明.md`
  * `[MOD]` `Civ5AgentBridge/docs/M4/docs/模块4设计进度.md`
  * `[MOD]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4验收要求.md`
  * `[MOD]` `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4任务进度.md`
* **实测与评审记录**：
  * 异构复审：Codex `gpt-6.2-sol`（`high`）R1 `REJECT` → R2 `REJECT` → R3 **`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，基线 `70a61f1`，并复跑 `ModelFactory` 19 项 + `MediaAssetStore` 6 项 + `TrajectoryLogger` 5 项共 30 项定向单测全部通过）；
  * 源码与白名单核验：本阶段零源码/零测试修改，全部 6 份文档改动严格位于 `M4-Pkg4验收要求.md` §一交付白名单内，封版目录、`ports.py`、`pyproject.toml` 相对 `c820b24` 100% 零改动，`data/m4_foundation/` 无残留。
* **结项结论与后续衔接建议**：
  * **`M4-Pkg4`（`orchestrator/foundation`）`AC-01` ~ `AC-12` 全部签收 `✅ 通过`，正式结项。**
  * 后续会话可依据上位 [`模块4设计进度.md`](../docs/模块4设计进度.md) 及《[`M4-Pkg4功能与调用接口说明书.md`](M4-Pkg4功能与调用接口说明书.md)》按需启动 `M4-Pkg1`（`game_adapter`）、`M4-Pkg3`（`agent_graph`）或 `M4-Pkg2`（`control_plane`）。

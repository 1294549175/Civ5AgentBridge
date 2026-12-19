# M4-Pkg1-S1（Layer 0：协议与翻译底座层）详细设计、六阶段任务进度与交接台账

> [!IMPORTANT]
> 本文档用于跨会话追踪模块 4 游戏适配器子包 **`M4-Pkg1` 阶段 ①（`S1` · Layer 0：协议与翻译底座层）** 的**详细设计规格（变量、数据结构、函数签名、委托、异步任务与状态机伪码，零具体实现代码）、6 阶段任务拆解、执行编排白名单、当前推进状态及各会话交接日志**。
>
> **新会话接力必读规程**：
> 1. 启动新会话时，**首先阅读本文档 §一（总览看板）、§三（六阶段进度追踪表）与 §七（最新一条交接日志）**，确认当前认领的子阶段、精确文件白名单与禁止触碰范围；
> 2. 同时阅读同目录 [`M4-Pkg1-S1验收要求.md`](M4-Pkg1-S1验收要求.md) 及上位冻结版 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)（`v1.0`）、[`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md)；**严禁在开发或验收阶段擅自修改任一验收要求文档中的条款正文**；
> 3. **多 Agent 编排与异构验收门禁（`$t3-orch`）**：按 §三 表格逐段派发对应等级执行器（`L1`/`L2`），每段完工须经独立新开线程的异构只读验收（默认 `Codex / gpt-6.2-sol medium`）签结 `PASS` 方可推进下一段；命中动态重规划条件须先暂停并回唤规划器（必要时向用户确认）；
> 4. 本会话结束前，必须就地更新本文档 §一、§三、§五，并在 §七 追加本会话交接窗口卡片。

---

## 一、 当前状态总览看板

| 项目 | 当前状态 |
| :--- | :--- |
| **所属上级任务** | `M4-Pkg1`（游戏适配器子包 `orchestrator/game_adapter` · [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md)） |
| **本阶段目标范围** | `M4-Pkg1-S1`（Layer 0：协议与翻译底座层 + `tests/run_m4pkg1_tests.py` 两阶段验收入口底座 + 离线单测 + 真实 `civ5-mcp` 双传输集成测试 + 全量验收与上位文档更新） |
| **基线提交锚点** | 上位 `M4-Pkg1` 冻结基线 `HEAD = 8ec5f08`；本阶段 `S1-Plan` 起始 `HEAD = bebfae0` |
| **本次规划器配置** | **已按用户要求升级为 `AGY / Gemini 4 Carbon (medium)`**（`antigravity / gemini-4-carbon`，`thought_level=medium`，只读规划完成） |
| **前置依赖与环境核实** | ✅ **已就绪**（`M4-Pkg1 Plan ✅`、`M4-C0 ✅`、`M4-Pkg4 ✅`；`.venv` 实测 `mcp == 2.3.0`、`anyio == 4.16.0`、`httpx2` 已安装；`CallToolResult` 蛇形字段 `is_error`/`content`/`structured_content`、`stdio_client` 与 `streamable_http_client` 均返回 2-tuple `(read_stream, write_stream)`） |
| **S1 验收基线状态** | [`M4-Pkg1-S1验收要求.md`](M4-Pkg1-S1验收要求.md)（**`v1.0` 正式冻结锁定**，2026-12-12 经 Codex `gpt-6.2-sol medium` R2 全量复审 `VERDICT: PASS` 且经用户书面确认正式冻结，共 `S1-AC-01` ~ `S1-AC-08` 项） |
| **总体完成进度** | `S1-Plan ✅`、`S1-E1 ✅`、`S1-E2 ✅`、`S1-E3 ✅`、`S1-T1 ✅`、`S1-T2 ✅`、`S1-V1 ✅`（**`M4-Pkg1-S1` 全 6 阶段结项签收**：S1 测试套件 `375 passed` 零告警、`--with-regression` 联动全部 6 套上游回归全 `exit=0` 合计 `1044 passed`、`Codex / gpt-6.3-astra high` 源码 R3 + 测试 R4 独立全量复审均 `VERDICT: PASS`（`0×P0 / 0×P1 / 0×P2`）、`S1-AC-01` ~ `S1-AC-08` 全签收且已回写上位 `M4-Pkg1任务进度.md`） |
| **当前所处阶段** | `✅ 已结项（M4-Pkg1-S1 全量签收完成，已交接至上位 M4-Pkg1 阶段 S2）` |
| **下一推荐接力动作** | 开启新会话认领上位 [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md) **`S2`（阶段 ②：感知与纯内存视觉层 Layer 1）**，先出具 Layer 1 内部详细设计（零实现代码）交用户审批确认后再实施编码与单测。 |
| **最近一次实测摘要** | 2026-12-13 `Session 6`（`S1-V1`）：按用户指定由 `Codex / gpt-6.3-astra (high)` 拆分三路独立只读验收与评审，R1 检出 `config.py` 1×P1 + 2×P2（HTTP Header/URL/`env` 控制字符与 `=` 校验）及 `test_layer0_integration.py` 2×P2（自然退出断言前移与失败路径清理），主调度全量采纳并细粒度调度 `Codex / gpt-6.3-astra (high)` 定向修补与多轮独立复审（含 R2 `HTAB`/`Bearer\t` 兼容修补、R3 `conhost.exe` 退出竞态 `WinError 5` 根治与 10/10 连续压测）；最终 `Codex / gpt-6.3-astra (high)` 源码 R3 `VERDICT: PASS`（`0/0/0`）、测试 R4 `VERDICT: PASS`（`0/0/0`）、独享全模式验收 R2 全绿（默认/`--strict-all`/`-k "test_layer0"` 均 `375 passed`、负向 `--filter` 返 `1`、`--with-regression` 6 套上游回归全 `exit=0` 合计 `1044 passed`）；主调度实况复核 `--strict-all` `375 passed in 18.65s`（`AST: 12/0`, `STAGE1: 4/0`, `exit=0`）、负向 `--filter` `exit=1`、双锚点 `8ec5f08`/`bebfae0` 保护路径与冻结文档零差异、无 `tests/m4/fakes/`、无 `civ5-mcp` 孤儿进程、`data/` 零残留（同步清理了封版上游 M2 WP-E 回归运行产生的 3 份未跟踪临时快照，未触碰任何已跟踪文件）。 |

---

## 二、 已用户拍板锁定的 M4-Pkg1-S1 专项决策（`S1-D1` ~ `S1-D4`）

以下 4 项 S1 专项决策在 2026-12-12 `/grill-me` 访谈中经用户逐项拍板锁定，与上位 `P1-D1` ~ `P1-D6` 严格一致，后续 `S1-E1` ~ `S1-V1` 必须严格遵守：

| 决策编号 | 决策主题 | 已锁定方案 | 关联 S1 验收项 |
| :---: | :--- | :--- | :---: |
| **`S1-D1`** | Layer 0 内部模块拆分与渐进导出 | 在 `src/civ5_agent_console/orchestrator/game_adapter/` 下按职责拆分为 3 个模块：`config.py`（双传输配置与校验）、`protocol.py`（M2 响应强类型解包、业务态/自愈/故障分层与脱敏）、`mcp_session.py`（单协程 Owner Task 双传输会话与串行队列），配 `__init__.py` 渐进导出（S1 导出 11 项 Layer 0 公开符号，零 `PIL` 依赖）。 | `S1-AC-01`、`S1-AC-02`、`S1-AC-08` |
| **`S1-D2`** | 会话生命周期、故障态雪崩与重连边界 | `mcp_session.py` 同时支持显式 `await start()` 与首次 `await call_tool()` 惰性拉起；一旦发生传输断连/子进程退出/单次传输超时失步，立即将当前及队列中全部在途请求快速失败并抛脱敏 `GameAdapterFaultError`，会话置 `FAULTED` 态（**严禁在 `call_tool` 内静默自动重启**），仅允许经显式 `await reconnect()` 清理旧代后重建；`aclose()` 支持跨 Task 并发与重复幂等关闭并回收子进程。 | `S1-AC-03`、`S1-AC-04`、`S1-AC-05` |
| **`S1-D3`** | 面向 Layer 1/2 的统一调用返回契约 | `call_tool(...)` 返回统一强类型 `McpToolCallOutcome`（四态枚举 `OK` / `CONFIRM_REQUIRED` / `READ_ONLY_BLOCKED` / `BUSINESS_REJECTED`，支持可选 `expected_model` 自动反序列化，可自愈拒绝附带中文 `remediation_hint`）；`EndTurnResultDTO(status="BLOCKED")`、`NextTurnSyncResultDTO`（真实字段 `synced=False` / `interrupted_by_diplo_prompt=True`）及其他携带 `timed_out=True` 字段的 M2 合法业务结果 DTO 在 `is_error=False` 下均作为 `OK` 受控业务态无损透传；不可自愈传输/超时/载荷损坏故障直接抛出脱敏 `GameAdapterFaultError`（精确透传当前请求的 `confirmation_sent`）。 | `S1-AC-06`、`S1-AC-07` |
| **`S1-D4`** | S1 内部六阶段任务拆解粒度 | 划分为 **3 个执行阶段 + 2 个测试阶段 + 1 个验收与上位文档更新阶段**：`S1-E1`（配置+协议翻译）→ `S1-E2`（双传输 Owner Task 会话）→ `S1-E3`（`run_m4pkg1_tests.py` 两阶段验收入口底座）→ `S1-T1`（Layer 0 离线纯单元测试）→ `S1-T2`（真实 `civ5-mcp` `MOCK` `stdio` + 本地 `streamable-http` 集成测试）→ `S1-V1`（全模式验收 + 异构评审 `PASS` + 出具结论并更新上位文档）。 | `S1-AC-01` ~ `S1-AC-08` |

---

## 三、 六阶段任务进度与 `$t3-orch` 执行编排追踪表（`S1-Plan` + `S1-E1` ~ `S1-V1`）

```mermaid
flowchart LR
    Plan["S1-Plan（已完成）<br/>/grill-me + Carbon 规划<br/>+ S1 验收冻结 v1.0"] --> E1["S1-E1（执行 1 · L1）<br/>config.py + protocol.py<br/>+ __init__.py 骨架"]
    E1 --> E2["S1-E2（执行 2 · L2）<br/>mcp_session.py 双传输<br/>Owner Task + S1 导出"]
    E2 --> E3["S1-E3（执行 3 · L1）<br/>tests/run_m4pkg1_tests.py<br/>两阶段静态审计底座"]
    E3 --> T1["S1-T1（测试 1 · L1）<br/>Layer 0 离线纯单元测试<br/>+ 审计器反例单测"]
    T1 --> T2["S1-T2（测试 2 · L2）<br/>真实 civ5-mcp MOCK<br/>stdio + http 集成测试"]
    T2 --> V1["S1-V1（验收与收尾 · L2）<br/>全模式/回归 + 异构评审 PASS<br/>+ 结论与上位文档更新"]
```

> **全局硬禁区（`S1-E1` ~ `S1-V1` 全程严禁触碰）**：
> `mod/`、`src/civ5_agent_console/mcp_server/`、`src/civ5_agent_console/llm_gateway/`、`src/civ5_agent_console/orchestrator/foundation/`、`src/civ5_agent_console/schemas/`、`src/civ5_agent_console/orchestrator/__init__.py`、`src/civ5_agent_console/orchestrator/ports.py`、`pyproject.toml`、冻结版 `docs/M4/game_adapter/M4-Pkg1验收要求.md`、`tests/m4/fakes/`（严禁创建）及 `data/` 下任何既有文件。

| 阶段编号 | 阶段名称与核心范围 | 精确写入文件白名单（相对 `Civ5AgentBridge/`） | 本段额外禁止触碰范围 | 确定性自检与阶段退出门禁 | 推荐执行等级 | 动态重规划唤醒条件（命中即暂停上报） | 当前状态 |
| :---: | :--- | :--- | :--- | :--- | :---: | :--- | :---: |
| **`S1-Plan`** | **Layer 0 详细设计与六阶段任务分解** | `docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`<br>`docs/M4/game_adapter/M4-Pkg1-S1验收要求.md` | 全部源码与测试文件 | 4 项决策 `S1-D1`~`S1-D4` 锁定；升级规划器 `Carbon (medium)` 产出完整详细设计（零实现代码）；用户审批通过并确认冻结 `M4-Pkg1-S1验收要求.md` 为 `v1.0` | 主调 + 规划器 `Carbon` | — | `✅ 已完成` |
| **`S1-E1`** | **执行阶段 1：配置校验与 M2 协议解包翻译层** | `src/civ5_agent_console/orchestrator/game_adapter/__init__.py`<br>`src/civ5_agent_console/orchestrator/game_adapter/config.py`<br>`src/civ5_agent_console/orchestrator/game_adapter/protocol.py` | 全局硬禁区 + `tests/` + `docs/` + `mcp_session.py` | 干净子进程导入校验零急切加载 `mcp`/`PIL`；配置反例抛 `OrchestratorConfigError`；`protocol` 解包受控态/标量/脱敏冒烟退出码 `0`；异构评审 `PASS` | **`L1`** | 发现封版 `schemas/*.py` 字段与解包指纹存在冲突，或需修改 `ports.py` | `✅ 已完成` |
| **`S1-E2`** | **执行阶段 2：单协程 Owner Task 双传输会话层** | `src/civ5_agent_console/orchestrator/game_adapter/mcp_session.py`<br>`src/civ5_agent_console/orchestrator/game_adapter/__init__.py` | 全局硬禁区 + `tests/` + `docs/`（非衔接修补不改 `config.py`/`protocol.py`） | 内存流异步冒烟验证显式/惰性拉起、多协程并发串行、故障置 `FAULTED` 雪崩排空、`reconnect()` 恢复与跨 Task `aclose()` 零异常，退出码 `0`；异构评审 `PASS` | **`L2`** | Windows 下 `mcp 2.3.0` / `anyio 4.16.0` 上下文栈出现无法经单 Task `AsyncExitStack` 消除的跨 Task 取消异常 | `✅ 已完成` |
| **`S1-E3`** | **执行阶段 3：两阶段一键验收运行器底座** | `tests/run_m4pkg1_tests.py`<br>`tests/m4/game_adapter/__init__.py` | 全局硬禁区 + `src/` + `docs/` | 独立调用阶段 1 AST 审计与干净子进程零急切加载探针，核验已落地 4 个源码文件 `0` 违规、`100%` 中文 docstring 通过；异构评审 `PASS` | **`L1`** | 阶段 1 静态审计暴露 Layer 0 源码存在结构性违规依赖需重切模块 | `✅ 已完成` |
| **`S1-T1`** | **测试阶段 1：Layer 0 离线纯单元测试** | `tests/m4/game_adapter/test_layer0_config_protocol.py`<br>`tests/m4/game_adapter/test_layer0_session_unit.py`<br>*（发现源码/脚本缺陷时允许最小化定向修补白名单内 `game_adapter/*.py` 与 `run_m4pkg1_tests.py`）* | 全局硬禁区 + `docs/` | `python Civ5AgentBridge/tests/run_m4pkg1_tests.py --strict-all` 阶段 1 + 阶段 2 `0` 失败、`0` 警告、退出码 `0`；负向 `--filter "__nonexistent__"` 返回非 `0`；异构评审 `PASS` | **`L1`（修补用 `L2`）** | 单测暴露 `S1-D1`~`S1-D3` 锁定契约存在逻辑冲突需改公开接口签名 | `✅ 已完成` |
| **`S1-T2`** | **测试阶段 2：真实 `civ5-mcp` `MOCK` 双传输集成测试** | `tests/m4/game_adapter/test_layer0_integration.py`<br>*（发现集成边界缺陷时允许最小化定向修补 `mcp_session.py`/`protocol.py`）* | 全局硬禁区 + `docs/` + `data/snapshots/`（临时快照强制放 `tmp_path`） | 真实 `civ5-mcp` `MOCK` 下 `stdio` 与本地 `127.0.0.1` `streamable-http` 全绿（含 `>=10` 并发、强杀子进程置 `FAULTED`、显式 `reconnect()`、跨 Task `aclose()` 与 Windows 零孤儿进程）；`run_m4pkg1_tests.py --strict-all` 退出码 `0`；`data/` 零残留；异构评审 `PASS` | **`L2`** | Windows 下真实 `civ5-mcp` 子进程连续 2 次 `aclose()` 后出现残留孤儿进程或管道死锁 | `✅ 已完成` |
| **`S1-V1`** | **验收、结项结论与上位文档更新阶段** | `docs/M4/game_adapter/M4-Pkg1-S1验收要求.md`（仅填签收表）<br>`docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`<br>`docs/M4/game_adapter/M4-Pkg1任务进度.md`<br>*（评审修补期允许定向修复白名单内源码或测试）* | 全局硬禁区（**严禁改动冻结版 `M4-Pkg1验收要求.md`**） | `run_m4pkg1_tests.py` 全模式（默认、`--strict-all`、命中 `-k`、负向 `--filter`、`--with-regression`）全合契约；基线 `8ec5f08` 封版代码/契约零改动且基线 `bebfae0` 冻结版 `M4-Pkg1验收要求.md` 零改动；最终全量跨模型异构只读评审 `VERDICT: PASS`；签收 `S1-AC-01`~`S1-AC-08` 并回写上位 `M4-Pkg1任务进度.md` `S1 ✅` | **`L2`** | 异构评审提出涉及跨层契约或上位 `P1-D1`~`P1-D6` 变更的阻塞项 | `✅ 已完成` |

---

## 四、 Layer 0 详细设计清单（交用户审查 · 零具体实现代码）

### 4.1 `src/civ5_agent_console/orchestrator/game_adapter/config.py`（双传输配置与校验）

* **模块职责与依赖边界**：承载 `stdio` 与 `streamable-http` 双传输不可变配置、运行期边界强校验及敏感凭据提取；**仅依赖 Python 标准库与 `civ5_agent_console.orchestrator.ports`（`OrchestratorConfigError`、`REDACTED_PLACEHOLDER`、`redact_orchestrator_secrets`），零 `mcp`/`httpx2`/`anyio`/`PIL` 导入**。
* **主要常量与类型别名**：
  * `McpTransportModeLiteral: TypeAlias = Literal["stdio", "streamable-http"]`
  * `DEFAULT_CONNECT_TIMEOUT_SEC: float = 15.0`
  * `DEFAULT_CALL_TIMEOUT_SEC: float = 30.0`
  * `DEFAULT_CLOSE_TIMEOUT_SEC: float = 5.0`
  * `DEFAULT_HTTP_TIMEOUT_SEC: float = 30.0`
  * `DEFAULT_SSE_READ_TIMEOUT_SEC: float = 300.0`
  * `DEFAULT_MAX_SSE_EVENT_SIZE: int = 1_048_576`
  * `DEFAULT_MAX_PENDING_REQUESTS: int = 128`
  * `FORBIDDEN_STDIO_TOKENS: frozenset[str] = frozenset({"oracle-snapshot", "oracle_snapshot"})`（运行期阻断任何尝试拼装后台评判 CLI 命令）
* **核心数据类、状态字段与方法签名**：
  1. `@dataclass(frozen=True, slots=True) class StdioTransportConfig`
     * **字段**：`command: str`、`args: tuple[str, ...] = ()`、`env: Mapping[str, str] | None = None`、`cwd: Path | None = None`、`encoding: str = "utf-8"`、`encoding_error_handler: Literal["strict", "ignore", "replace"] = "replace"`。
     * `__post_init__(self) -> None`：校验 `command` 非空且无 `\x00`；校验 `args` 各元素为无 `\x00` 字符串且未命中 `FORBIDDEN_STDIO_TOKENS`（命中即抛 `OrchestratorConfigError`）；将 `args` 冻结为元组、`env` 复制为不可变映射副本（非 `str` 键值抛错）、`cwd` 规范化为 `Path | None`；校验 `encoding_error_handler` 取值合法。
     * `@classmethod def for_civ5_mcp(cls, *, python_executable: str | Path | None = None, mock_snapshot_path: str | Path | None = None, live_db_path: str | Path | None = None, snapshots_dir: str | Path | None = None, read_only: bool = False, extra_args: Sequence[str] = (), env: Mapping[str, str] | None = None, cwd: str | Path | None = None) -> StdioTransportConfig`
       * **主要工作与输入输出**：校验 `mock_snapshot_path` 与 `live_db_path` 互斥（同时提供抛 `OrchestratorConfigError`）且 `read_only` 为纯 `bool`；组装 `("-m", "civ5_agent_console.mcp_server", "serve", "--transport", "stdio", ...)` 参数并返回不可变 `StdioTransportConfig`。
     * `def collect_secret_values(self) -> tuple[str, ...]`：提取 `env` 中敏感键名（`API_KEY`/`TOKEN`/`SECRET`/`PASSWORD`/`AUTHORIZATION` 等）对应的非空明文值元组。
  2. `@dataclass(frozen=True, slots=True) class StreamableHttpTransportConfig`
     * **字段**：`url: str`、`headers: Mapping[str, str] = field(default_factory=dict)`、`http_timeout_sec: float = DEFAULT_HTTP_TIMEOUT_SEC`、`sse_read_timeout_sec: float = DEFAULT_SSE_READ_TIMEOUT_SEC`、`terminate_on_close: bool = True`、`max_sse_event_size: int = DEFAULT_MAX_SSE_EVENT_SIZE`。
     * `__post_init__(self) -> None`：经 `urllib.parse.urlsplit` 校验 `url` 为合法 `http`/`https` URL 且 `hostname` 非空；校验 `headers` 键值均为 `str` 并冻结只读副本；校验 `http_timeout_sec`/`sse_read_timeout_sec` 为非 `bool` 正有限浮点数、`terminate_on_close` 为纯 `bool`、`max_sse_event_size` 为非 `bool` 整数且 `>= 1024`；失败抛出已脱敏的 `OrchestratorConfigError`。
     * `def collect_secret_values(self) -> tuple[str, ...]`：收集 URL 口令、URL query 敏感参数值、以及 `headers` 敏感键对应的原值与剥离 `Bearer ` 前缀后的裸凭据子串。
     * `def __repr__(self) -> str`：自定义安全文本表示，将 URL 口令与敏感 Header 值遮蔽为 `REDACTED_PLACEHOLDER`。
  3. `@dataclass(frozen=True, slots=True) class GameAdapterTransportConfig`
     * **字段**：`transport: McpTransportModeLiteral = "stdio"`、`stdio: StdioTransportConfig | None = None`、`streamable_http: StreamableHttpTransportConfig | None = None`、`connect_timeout_sec: float = DEFAULT_CONNECT_TIMEOUT_SEC`、`default_call_timeout_sec: float = DEFAULT_CALL_TIMEOUT_SEC`、`close_timeout_sec: float = DEFAULT_CLOSE_TIMEOUT_SEC`、`max_pending_requests: int = DEFAULT_MAX_PENDING_REQUESTS`、`extra_secret_values: tuple[str, ...] = ()`。
     * `__post_init__(self) -> None`：校验 `transport` 合法性及对应子配置非空；校验三个超时秒数为非 `bool` 正有限浮点数、`max_pending_requests` 为非 `bool` 正整数 `>= 1`；任一失败抛脱敏 `OrchestratorConfigError`。
     * `def collect_secret_values(self) -> tuple[str, ...]`：汇总并去重 `stdio`、`streamable_http` 与 `extra_secret_values` 全部运行期敏感明文，注入 `protocol.py` 与 `mcp_session.py` 全链路脱敏。

### 4.2 `src/civ5_agent_console/orchestrator/game_adapter/protocol.py`（M2 响应强类型解包、分层与脱敏）

* **模块职责与依赖边界**：按 `S1-D3` 统一解包 `mcp 2.3.0` `CallToolResult`，识别受控业务态、可自愈业务拒绝与不可自愈基础设施/协议故障并强制脱敏；**仅依赖标准库、`pydantic`、`mcp.types`、`civ5_agent_console.schemas.*` 与 `civ5_agent_console.orchestrator.ports`**。
* **主要常量与类型变量**：
  * `TModel = TypeVar("TModel", bound=BaseModel)`
  * `SCALAR_STRING_TOOLS: frozenset[str] = frozenset({"save_turn_snapshot"})`
  * `RECOVERABLE_BUSINESS_ERROR_CODES: frozenset[str] = frozenset({"INVALID_PARAMS", "LUA_RPC_ERROR", "LUA_EXECUTION_ERROR", "UNIT_NOT_FOUND", "CITY_NOT_FOUND", "NO_MOVES_LEFT", "INSUFFICIENT_GOLD", "CANNOT_UPGRADE", "INVALID_TARGET", "UNKNOWN_TOOL"})`
  * `INFRA_FAULT_ERROR_CODES: frozenset[str] = frozenset({"BRIDGE_UNAVAILABLE", "RPC_TIMEOUT", "INVALID_LUA_PAYLOAD", "INTERNAL_ERROR", "CONFIG_INVALID", "SNAPSHOT_INVALID"})`
* **核心数据结构与枚举**：
  * `class McpOutcomeKind(StrEnum)`：`OK`、`CONFIRM_REQUIRED`、`READ_ONLY_BLOCKED`、`BUSINESS_REJECTED`。
  * `@dataclass(frozen=True, slots=True) class McpToolCallOutcome(Generic[TModel])`：字段含 `kind: McpOutcomeKind`、`tool_name: str`、`raw_payload: dict[str, Any] | str | None`、`model: TModel | None = None`、`confirm_required: ConfirmRequiredDTO | None = None`、`read_only_blocked: ReadOnlyBlockedDTO | None = None`、`tool_error: ToolErrorDTO | None = None`、`remediation_hint: str = ""`。
* **核心函数签名与伪码逻辑**：
  1. `def build_adapter_fault_error(*, code: str, message: str, tool_name: str | None = None, retryable: bool = True, confirmation_sent: bool = False, details: Mapping[str, Any] | None = None, secret_values: Iterable[str] = ()) -> GameAdapterFaultError`
     * **主要工作与输入输出**：先对字段调用 `redact_orchestrator_secrets` 构造 `GameAdapterFaultDTO`，再构造并返回 `GameAdapterFaultError(..., secret_values=secret_values)`，保证 `fault`/`details`/`str(err)`/`to_dict()` 100% 零明文凭据。
  2. `def build_remediation_hint(tool_name: str, error_code: str, error_message: str, details: Mapping[str, Any] | None = None, *, secret_values: Iterable[str] = ()) -> str`
     * **主要工作与输入输出**：依据 `error_code`（`INVALID_PARAMS`/`UNKNOWN_TOOL`/`READ_ONLY_MODE`/`LUA_RPC_ERROR` 及细分游戏规则拒绝码）生成脱敏中文纠偏提示，供 `Layer 2` 直接反馈给模型或节点。
  3. `def unpack_mcp_tool_result(tool_name: str, result: Any, *, expected_model: type[TModel] | None = None, allow_scalar_str: bool = False, confirmation_sent: bool = False, secret_values: Iterable[str] = ()) -> McpToolCallOutcome[TModel]`
     * **主要工作与伪码逻辑**：
       1. **容器校验**：核查 `result` 具备 `is_error`、`content`、`structured_content` 属性且非交互挂起结果（`InputRequiredResult`），否则抛 `GameAdapterFaultError(code="MCP_PROTOCOL_PAYLOAD_CORRUPTED", confirmation_sent=confirmation_sent)`；
       2. **`is_error is True` 错误分支（严格四级分类优先级）**：提取 `structured_content` 或首个 `TextContent.text` → 若解析为 `ToolErrorDTO` JSON，严格按以下优先级路由：
          * ① `code == "READ_ONLY_MODE"` → 转 `McpOutcomeKind.READ_ONLY_BLOCKED`；
          * ② 命中已知可自愈业务拒绝白名单 `RECOVERABLE_BUSINESS_ERROR_CODES` → 返回脱敏 `McpOutcomeKind.BUSINESS_REJECTED`（含 `remediation_hint`）；
          * ③ 命中已知基础设施故障白名单 `INFRA_FAULT_ERROR_CODES` → 抛脱敏 `GameAdapterFaultError(confirmation_sent=confirmation_sent)`；
          * ④ **未知错误码兜底（Fail-Closed）**：未命中上述两张白名单的未知 `code` 默认视为不可自愈故障，抛脱敏 `GameAdapterFaultError(code=dto.code, retryable=True, confirmation_sent=confirmation_sent)`（避免未知底层故障被静默吞为可自愈业务错，并要求 `S1-T1` 专项单测覆盖）；
          * 若非 JSON，仅当匹配 `MCPServer` 框架前置拦截特征（`"Unknown tool:"` 或 `"validation error for"` + `"Arguments"`）时合成 `UNKNOWN_TOOL` / `INVALID_PARAMS` 的 `BUSINESS_REJECTED`，否则抛 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`；
       3. **`is_error is False` 双路径载荷提取**：`effective_scalar = allow_scalar_str or (tool_name in SCALAR_STRING_TOOLS)`；优先读 `structured_content`（字典直接采用，标量字符串仅 `effective_scalar` 放行），为空回退读 `TextContent.text` 并 `json.loads`：解析为 `dict` 进入步骤 4；解析为 `str` 或 `JSONDecodeError` 且文本非空时，**仅当 `effective_scalar` 为真**放行标量 `str`（若同时传了 `expected_model` 仍抛 `MCP_RESPONSE_SCHEMA_INVALID`），其余全部抛 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`；
       4. **受控门控态与合法业务态识别**：指纹命中 `ConfirmRequiredDTO` 返回 `CONFIRM_REQUIRED`（优先于 `expected_model`）；命中 `ReadOnlyBlockedDTO` 返回 `READ_ONLY_BLOCKED`；防御性识别错误透传的 `ToolErrorDTO`；**`EndTurnResultDTO(status="BLOCKED")`、`NextTurnSyncResultDTO`（真实字段 `synced=False`、`interrupted_by_diplo_prompt=True`，契约中无 `timed_out` 字段）以及其他包含 `timed_out=True` 字段的 M2 合法业务结果 DTO（如写动作结果 DTO）在 `is_error=False` 下绝不误判为故障，一律直通步骤 5**；
       5. **强类型校验**：若传入 `expected_model` 则执行 `expected_model.model_validate(payload)`（`ValidationError` 转脱敏 `GameAdapterFaultError(code="MCP_RESPONSE_SCHEMA_INVALID", confirmation_sent=confirmation_sent)`），返回 `McpToolCallOutcome(kind=OK, ...)`。

### 4.3 `src/civ5_agent_console/orchestrator/game_adapter/mcp_session.py`（单协程 Owner Task 双传输会话）

* **模块职责与依赖边界**：按 `S1-D1` / `S1-D2` 实现双传输（`stdio` + `streamable-http`）同构单协程独占 Owner Task 会话托管与串行请求队列；**依赖标准库、`anyio`、`httpx2`、`mcp`（`ClientSession`、`StdioServerParameters`、`stdio_client`、`streamable_http_client`、`create_mcp_http_client`）、`orchestrator.ports` 及同包 `.config`、`.protocol`，零 `PIL`/`Layer 1`/`Layer 2` 导入**。
* **状态枚举、测试委托与内部队列对象**：
  * `class McpSessionStateEnum(StrEnum)`：`IDLE`、`STARTING`、`READY`、`FAULTED`、`CLOSING`、`CLOSED`。
  * `_TransportStreamPair: TypeAlias = tuple[Any, Any]`
  * `_TransportContextFactory: TypeAlias = Callable[[GameAdapterTransportConfig], AbstractAsyncContextManager[_TransportStreamPair]]`（仅用于 `S1-T1` 离线内存流与故障注入单测的可选私有委托，默认 `None` 走真实双传输栈）
  * `@dataclass(slots=True) class _QueuedToolRequest`：`tool_name`、`arguments`、`timeout_sec`、`confirmation_sent`、`response_future`
  * `@dataclass(slots=True) class _ShutdownSentinel`：`reason`、`ack_future`
* **主类 `McpSessionManager` 主要状态变量与公开签名**：
  * **状态变量**：`_config`、`_secret_values`、`_state`（初始 `IDLE`）、`_lifecycle_lock: asyncio.Lock`、`_request_queue: asyncio.Queue | None`、`_owner_task: asyncio.Task[None] | None`、`_last_fault: GameAdapterFaultDTO | None`（仅存会话级脱敏根因，不复用跨请求 `tool_name`/`confirmation_sent`）、`_generation_id: int`。
  * **构造与只读属性**：
    * `def __init__(self, config: GameAdapterTransportConfig, *, _transport_factory: _TransportContextFactory | None = None) -> None`
    * `@property def config(self) -> GameAdapterTransportConfig`
    * `@property def state(self) -> McpSessionStateEnum`
    * `@property def is_ready(self) -> bool`
    * `@property def is_closed(self) -> bool`
    * `@property def last_fault(self) -> GameAdapterFaultDTO | None`（返回深拷贝）
  * **公开异步方法**：
    1. `async def start(self) -> None`：持 `_lifecycle_lock`；`READY` 幂等返回；`CLOSING`/`CLOSED` 抛 `MCP_SESSION_CLOSED`；`FAULTED` 拒绝静默拉起并抛 `MCP_SESSION_FAULTED`；`IDLE` 推进 `_generation_id`、置 `STARTING`、拉起 `_owner_loop` 并在 `connect_timeout_sec` 内等待握手完成（超时发关闭哨兵回收子进程、置 `FAULTED` 并抛脱敏 `GameAdapterFaultError`）。
    2. `async def reconnect(self) -> None`：`S1-D2` 唯一合法故障恢复入口。持 `_lifecycle_lock`；`CLOSING`/`CLOSED` 抛 `MCP_SESSION_CLOSED`；先发关闭哨兵等待旧代 `_owner_task` 完整退栈回收资源、排空队列、清 `_last_fault` 并重置 `IDLE`，再立即拉起新一代 `_owner_loop` 握手进入 `READY`。
    3. `async def call_tool(self, tool_name: str, arguments: Mapping[str, Any] | None = None, *, expected_model: type[TModel] | None = None, timeout_sec: float | None = None, confirmation_sent: bool = False, allow_scalar_str: bool = False) -> McpToolCallOutcome[TModel]`：校验 `tool_name` 与 `timeout_sec`；`IDLE` 时自动 `await self.start()` 惰性拉起；`FAULTED`/`CLOSING`/`CLOSED` 态绝不静默重启，立即按**当前请求的 `tool_name` 与 `confirmation_sent`** 独立构造并抛脱敏 `GameAdapterFaultError`；正常入队等待 `response_future` 后交 `unpack_mcp_tool_result` 返回 `McpToolCallOutcome`。
    4. `async def aclose(self) -> None`：跨任意外部协程幂等并发安全关闭；持 `_lifecycle_lock`，`CLOSED` 直接返回；置 `CLOSING`，排空未执行队列请求（按各自 `tool_name`/`confirmation_sent` 注入 `MCP_SESSION_CLOSED`），投递 `_ShutdownSentinel` 并在 `close_timeout_sec` 内等待 `_owner_task` 自身退出 `AsyncExitStack`（常规路径严禁调用 `_owner_task.cancel()`，防止击穿 `stdio_client` 的 Windows Job Object 回收护栏），完成后置 `CLOSED`。
* **核心异步任务 `_owner_loop` 状态机与逻辑**：
  ```mermaid
  stateDiagram-v2
      [*] --> IDLE
      IDLE --> STARTING : start() / 首次 call_tool() 惰性拉起
      STARTING --> READY : 建连 + ClientSession.initialize() 成功
      STARTING --> FAULTED : 建连失败 / 握手超时 / 子进程秒退
      READY --> READY : 串行处理请求 (OK / CONFIRM_REQUIRED / READ_ONLY_BLOCKED / BUSINESS_REJECTED)
      READY --> FAULTED : 管道 EOF / 子进程强杀 / HTTP 断连 / 传输超时失步 (立即雪崩排空全部在途队列并退栈)
      FAULTED --> STARTING : 仅显式 reconnect() 清理旧代后重建
      IDLE --> CLOSED : aclose()
      READY --> CLOSING : aclose() 投递 _ShutdownSentinel
      FAULTED --> CLOSING : aclose()
      CLOSING --> CLOSED : Owner Task 自身退出 AsyncExitStack 回收子进程/连接
  ```
  * **`_owner_loop` 关键规避点**：
    * 全生命周期（传输建连、`ClientSession`、`initialize()`、请求循环与退栈）100% 绑定在同一 Owner Task 的 `contextlib.AsyncExitStack` 内；
    * `stdio` 模式启动前探测 `sys.stderr.fileno()`，若在 `pytest` 捕获流下不可用，则在 `exit_stack` 内托管打开 `os.devnull` 文本句柄作为 `errlog`；
    * `streamable-http` 模式经 `create_mcp_http_client(headers=..., timeout=httpx2.Timeout(http_timeout_sec, read=sse_read_timeout_sec))` 创建客户端压入 `exit_stack`，再进入 `streamable_http_client(...)`；
    * 串行处理请求遇传输/超时/协议异常（`TimeoutError`/`anyio.EndOfStream`/`BrokenResourceError`/`ClosedResourceError`/`OSError`/`httpx2.HTTPError`/`McpError`/`BaseExceptionGroup`）时，写入脱敏 `_last_fault`、置 `FAULTED`、对当前请求及队列中全部排队请求**逐条按各自的 `tool_name` 与 `confirmation_sent`** 注入脱敏 `GameAdapterFaultError`，随即跳出循环在 `finally` 中由本 Task 自身安全执行 `await exit_stack.aclose()`。

### 4.4 `src/civ5_agent_console/orchestrator/game_adapter/__init__.py`（S1 渐进导出）

* 包含完整模块级中文 docstring（声明三层架构职责与 `M4-R01`/`M4-R02`/`M4-R08` 红线），在 `S1` 阶段导出 11 个公开符号（`__all__`）：
  * `config.py`：`GameAdapterTransportConfig`、`McpTransportModeLiteral`、`StdioTransportConfig`、`StreamableHttpTransportConfig`
  * `protocol.py`：`McpOutcomeKind`、`McpToolCallOutcome`、`build_adapter_fault_error`、`build_remediation_hint`、`unpack_mcp_tool_result`
  * `mcp_session.py`：`McpSessionManager`、`McpSessionStateEnum`

### 4.5 `tests/run_m4pkg1_tests.py`（两阶段静态审计与 pytest 验收入口底座）

* 参照 `tests/run_m4pkg4_tests.py` 实现 `.venv` 自举切换、默认 / `-k|--filter` / `--strict-all` / `--with-regression` 四种模式及 `0 / 1 / 2` 标准退出码。
* **核心模块级配置与函数签名**：
  * `LAYER_0_MODULES = frozenset({"config.py", "protocol.py", "mcp_session.py"})`（预留 `LAYER_1_MODULES`/`LAYER_2_MODULES`，未登记层级的新 `.py` 文件默认审计失败防漏审）；
  * `REGRESSION_RUNNERS`：收录上位 `AC-11.2` 要求的全部 6 套上游验收脚本（`run_m2_tests.py`、`run_m3_tests.py`、`run_m4p1_tests.py`、`run_m4p2_tests.py`、`run_m4c0_tests.py --strict-all`、`run_m4pkg4_tests.py --strict-all`）；
  * `_audit_game_adapter_ast(adapter_dir: Path | None = None, *, check_runner_docstring: bool = True) -> tuple[int, int, list[str]]`：支持注入临时目录以供 `S1-T1` 编写反例单测；检查全包禁导红线、动态导入、`print`/`sys.stdout`、`oracle-snapshot` 字符串字面量、三层严格单向依赖与 DFS 零环路（含 Layer 0 零 `PIL`）、100% 中文 docstring；
  * `_run_stage1_static_and_subprocess_audit() -> tuple[int, int]`：核验无 `tests/m4/fakes/`、执行 AST 审计、执行干净子进程零急切加载探针（核验顶层包/`orchestrator`/`orchestrator.ports` 零加载 `mcp`/`PIL`/`httpx2`/`langgraph`/`llm_gateway`，以及 `orchestrator.game_adapter` 零加载禁导包且在 S1 阶段零加载 `PIL`）；
  * `_run_stage2_pytest(filter_expr: str | None, extra_args: list[str], strict_all: bool) -> tuple[int, float]`：有序运行 `tests/m4/game_adapter/test_*.py`，`--strict-all` 启用 `-W error`，零匹配用例（pytest exit code 5）归一化返回 `1`；
  * `_run_stage3_regression() -> tuple[int, float]` 与 `main(argv: list[str] | None = None) -> int`。

---

## 五、 分阶段执行检查清单（Checklist）

### `S1-Plan`：Layer 0 详细设计与六阶段任务分解
- [x] 阅读上位《模块4设计进度.md》《M4-Pkg1任务进度.md》《M4-Pkg1验收要求.md》《ports.py》《M2 接口说明书》并核实 `.venv` 中 `mcp 2.3.0` / `anyio 4.16.0` / `httpx2` 实际签名
- [x] 通过 `/grill-me` 逐分支与用户拍板锁定 `S1-D1` ~ `S1-D4` 四项 S1 专项决策
- [x] 调起升级规划器 `AGY / Gemini 4 Carbon (medium)` 完成 Layer 0 只读详细设计与 6 阶段白名单编排
- [x] 创建 `M4-Pkg1-S1任务进度.md` 与 `M4-Pkg1-S1验收要求.md`（零实现代码）
- [x] 获得用户审查批准详细设计并确认冻结 `M4-Pkg1-S1验收要求.md` 为 `v1.0`

### `S1-E1`：配置校验与 M2 协议解包翻译层（`L1`）
- [x] 落地 `config.py`、`protocol.py` 与 `__init__.py` 初始导出（100% 中文 docstring）
- [x] 通过干净子进程零急切加载、配置反例与响应解包/脱敏冒烟自检
- [x] 通过独立跨模型异构只读评审 `PASS`

### `S1-E2`：单协程 Owner Task 双传输会话层（`L2`）
- [x] 落地 `mcp_session.py`（`stdio` + `streamable-http` 同构 Owner Task、队列串行化、`FAULTED` 雪崩排空、显式 `reconnect()`、跨 Task 幂等 `aclose()`）并补齐 `__init__.py` S1 全量 11 项导出
- [x] 通过内存流并发/故障/重连/跨 Task 关闭异步冒烟自检
- [x] 通过独立跨模型异构只读评审 `PASS`

### `S1-E3`：两阶段一键验收运行器底座（`L1`）
- [x] 落地 `tests/run_m4pkg1_tests.py` 与 `tests/m4/game_adapter/__init__.py`
- [x] 阶段 1 AST 红线、层间单向依赖、100% 中文 docstring 与干净子进程零急切加载全部通过
- [x] 通过独立跨模型异构只读评审 `PASS`

### `S1-T1`：Layer 0 离线纯单元测试（`L1`，缺陷修补使用 `L2`）
- [x] 落地 `tests/m4/game_adapter/test_layer0_config_protocol.py` 与 `test_layer0_session_unit.py`（覆盖配置反例、双路径解包、四类受控态、错误二分、脱敏、`confirmation_sent` 双值透传、内存流状态机及静态审计器反例）
- [x] `run_m4pkg1_tests.py --strict-all` 全绿退出码 `0`（零警告）且负向 `--filter` 返回非零退出码
- [x] 通过独立跨模型异构只读评审 `PASS`

### `S1-T2`：真实 `civ5-mcp` `MOCK` 双传输集成测试（`L2`）
- [x] 落地 `tests/m4/game_adapter/test_layer0_integration.py`（真实 `civ5-mcp` `MOCK` `stdio` 与本地 `127.0.0.1` `streamable-http` 双传输、`>=10` 并发、强杀子进程置 `FAULTED`、显式 `reconnect()`、跨 Task `aclose()` 与 Windows 零孤儿进程、`tmp_path` 临时快照）
- [x] `run_m4pkg1_tests.py --strict-all` 全绿退出码 `0` 且 `data/` 零残留
- [x] 通过独立跨模型异构只读评审 `PASS`

### `S1-V1`：执行验收、出具结论与更新上位文档（`L2`）
- [x] 执行 `run_m4pkg1_tests.py` 全模式（默认、`--strict-all`、命中 `-k`、负向 `--filter`、`--with-regression`）与基线 `8ec5f08` 封版零侵入审计
- [x] 完成 S1 终版全量独立跨模型异构只读评审 `VERDICT: PASS`
- [x] 签收 `M4-Pkg1-S1验收要求.md` 全部 `S1-AC-01` ~ `S1-AC-08`
- [x] 更新本文档与上位 `M4-Pkg1任务进度.md`（将 `S1` 置为 `✅ 已完成` 并记录交接至 `S2`），向用户出具 S1 正式结项结论

---

## 六、 待审批验收/契约变更申请台账（仅特殊例外时使用）

> [!CAUTION]
> 开发与验收阶段严禁私自修改 [`M4-Pkg1-S1验收要求.md`](M4-Pkg1-S1验收要求.md)、冻结版 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) 或已封版 `orchestrator/ports.py` / `schemas/*.py`。确需变更时必须先在此登记原因与备选方案，**暂停修改并等待用户显式书面审批**。

| 申请编号 | 提出日期 / 会话 | 涉及文档或契约条款 | 变更原因与客观证据 | 建议方案 | 审批状态 |
| :---: | :---: | :--- | :--- | :--- | :---: |
| **`S1-CLARIFY-01`** | 2026-12-12 / `Session 0`（R1 评审） | 上位冻结 `M4-Pkg1验收要求.md` `AC-04.1` 表述澄清（不修改冻结文档） | 经核查 `schemas/bridge.py` L96-L111，`NextTurnSyncResultDTO` 实际字段为 `synced`、`runtime_mode`、`turn_seq`、`waited_ms`、`overview`、`interrupted_by_diplo_prompt`、`pending_diplo_prompt`，不含 `timed_out` 字段（`timed_out` 存在于 `schemas/actions.py` 等结果 DTO，且 `TailSyncOutcomeDTO` 使用 `status` 枚举表达超时） | 不修改上位冻结文档；在 `S1` 详细设计与 `S1-AC-06` 中严格按真实 DTO 契约验收 `NextTurnSyncResultDTO(synced=False / interrupted_by_diplo_prompt=True)` 及含 `timed_out=True` 的合法业务结果 DTO（全部按 `McpOutcomeKind.OK` 无损透传，绝不虚构不存在字段） | `✅ 纯契约对齐澄清（零改动冻结文档）` |

---

## 七、 各会话交接日志窗口区（Session Log）

### 交接窗口 `Session 0` — 2026-12-12（`S1-Plan`：Layer 0 详细设计与六阶段分解规划）
* **认领阶段**：`S1-Plan`（M4-Pkg1-S1 Layer 0 协议与翻译底座层详细设计、6 阶段分解与 S1 验收要求制定）
* **阶段结果**：`✅ S1-Plan 已完成（Codex gpt-6.2-sol medium R2 全量复审 VERDICT: PASS，0×P0 / 0×P1 / 0×P2，基线 bebfae0；用户已书面确认正式冻结 M4-Pkg1-S1验收要求.md v1.0），零源码改动，下一阶段进入 S1-E1`
* **规划器与评审记录**：
  * 只读核查基线提交 `8ec5f08` / 当前 `HEAD = bebfae0`、`orchestrator/ports.py`、`schemas/{orchestrator,common}.py`、`mcp_server/server.py`、`tests/run_m4pkg4_tests.py` 以及 `.venv` 真实依赖版本（`mcp == 2.3.0`、`anyio == 4.16.0`、`httpx2 == 2.16.2`）；
  * 通过 `/grill-me` 与用户逐分支拍板锁定 `S1-D1` ~ `S1-D4` 四项 S1 专项决策；
  * 调用升级规划器 **`AGY / Gemini 4 Carbon (medium)`**（`antigravity / gemini-4-carbon`，`thought_level=medium`）完成只读详细设计与 6 阶段白名单编排，并经主调复核修正 `.venv` HTTP 客户端依赖为 `httpx2`；
  * **R1 异构只读评审（`Codex / gpt-6.2-sol medium`）**：`REJECT`（2×P1 + 1×P2：① 修正 `NextTurnSyncResultDTO` 契约表述对齐 `schemas/bridge.py` 真实字段并登记 `S1-CLARIFY-01`；② 将审计基线拆分为 `8ec5f08` 核封版代码/契约 + `bebfae0` 核冻结版 `M4-Pkg1验收要求.md` 与 S1 白名单；③ 明确 `protocol.py` 四级错误码分类优先级与未知错误码 Fail-Closed 单测要求），全部 3 项 100% 采纳修复；
  * **R2 异构只读全量复审（`Codex / gpt-6.2-sol medium`）**：**`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，基线 `bebfae0`，核验全部 R1 问题已闭环且仅新增两份 S1 文档、零越权修改）；
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`
  * `[NEW]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S1验收要求.md`
* **交接给下一会话的接力起手指令（认领 `S1-E1`）**：
  1. 先读本文档 §一～§四（`S1-E1` 白名单与 `config.py`/`protocol.py` 详细设计）与冻结版 [`M4-Pkg1-S1验收要求.md`](M4-Pkg1-S1验收要求.md)（`v1.0`）；
  2. 按 §三 `S1-E1` 白名单派发 `L1` 执行器落地 `config.py`、`protocol.py` 与 `__init__.py` 骨架，执行冒烟自检后新开独立 `Codex / gpt-6.2-sol medium` 线程进行只读异构验收，获 `PASS` 后推进 `S1-E2`。

---

### 交接窗口 `Session 1` — 2026-12-12（`S1-E1`：配置校验与 M2 协议解包翻译层）
* **认领阶段**：`S1-E1`（执行阶段 1：`config.py` + `protocol.py` + `__init__.py` 初始 9 项导出骨架）
* **阶段结果**：`✅ S1-E1 已完成（Codex gpt-6.2-sol medium R2 独立只读复审 VERDICT: PASS，0×P0 / 0×P1 / 0×P2，基线 2e5a143），下一阶段进入 S1-E2`
* **执行与异构评审记录**：
  * **执行器（`L1`：`CodebuddyCli / deepseek-v4.1-flash`）**：按 §四 4.1 / 4.2 / 4.4 落地 `config.py`（双传输不可变配置、≥22 类反例校验、`FORBIDDEN_STDIO_TOKENS` 无禁用字面量直出、`repr()` 与异常消息全脱敏）、`protocol.py`（零急切加载 `mcp` 鸭子类型容器校验、四级错误分类含未知码 Fail-Closed、双路径载荷提取、`ConfirmRequiredDTO`/`ReadOnlyBlockedDTO` 门控与 `EndTurnResultDTO(BLOCKED)`/`NextTurnSyncResultDTO(synced=False)`/`timed_out=True` 合法业务态直通 `OK`、`save_turn_snapshot` 标量兼容、`confirmation_sent` 双值透传）及 `__init__.py`（模块级红线 docstring + 9 项初始 `__all__` 导出）；
  * **R1 异构只读评审（`Codex / gpt-6.2-sol medium`）**：`VERDICT: REJECT`（`0×P0 / 2×P1 / 0×P2`）：① `StdioTransportConfig.args` 含凭据（如 `("--token", "plaintext-secret")`）可经 `repr()` 泄露且 `collect_secret_values()` 未提取；② 受控拒绝结果（`READ_ONLY_MODE` / `BUSINESS_REJECTED` 等）的 `raw_payload` 未执行递归脱敏；
  * **R1 定向修补与主调复测**：`L1` 执行器在 `config.py` 补齐 `args` 敏感参数（双参数/`--key=value`/`Bearer`/`sk-...`/URL 口令）识别、提取与遮蔽及 `GameAdapterTransportConfig.__repr__` 兜底脱敏，并在 `protocol.py` 全部受控拒绝及 `CONFIRM_REQUIRED` 出口对 `raw_payload` 执行递归脱敏；主调复跑 92 项自检断言（含 4 路干净子进程零急切加载、22 类配置反例、AST 100% 中文 docstring 与红线审计、22 项 R1 回归断言）及 `python -W error -c "import civ5_agent_console.orchestrator.game_adapter"` 全部退出码 `0`；
  * **R2 异构只读复审（`Codex / gpt-6.2-sol medium`）**：**`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，基线 `2e5a143`，确认 R1 两项 P1 彻底闭环、白名单零越权）；
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/__init__.py`
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/config.py`
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/protocol.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`（主调度更新进度看板、追踪表、Checklist 与本交接日志）
* **交接给下一会话的接力起手指令（认领 `S1-E2`）**：
  1. 先读本文档 §一～§四（重点 §三 `S1-E2` 白名单与 §四 4.3 `mcp_session.py` / 4.4 `__init__.py` 11 项全量导出）与冻结版 [`M4-Pkg1-S1验收要求.md`](M4-Pkg1-S1验收要求.md)（`S1-AC-03`、`S1-AC-04`、`S1-AC-05`）；
  2. 按 §三 `S1-E2` 白名单派发 `L2` 执行器落地 `mcp_session.py` 并补齐 `__init__.py` 导出（加入 `McpSessionManager` 与 `McpSessionStateEnum` 达 11 项），执行内存流并发/故障置 `FAULTED` 雪崩排空/`reconnect()` 恢复/跨 Task 幂等 `aclose()` 冒烟自检后，新开独立 `Codex / gpt-6.2-sol medium` 线程进行只读异构验收，获 `PASS` 后推进 `S1-E3`。

---

### 交接窗口 `Session 2` — 2026-12-12 ~ 2026-12-13（`S1-E2`：单协程 Owner Task 双传输会话层与 S1 11 项全量导出）
* **认领阶段**：`S1-E2`（执行阶段 2：`mcp_session.py` 单协程 Owner Task 双传输会话层 + `__init__.py` S1 全部 11 项公开导出）
* **阶段结果**：`✅ S1-E2 已完成（Codex gpt-6.2-sol medium R3 独立只读全量复审 VERDICT: PASS，0×P0 / 0×P1 / 0×P2，基线 64dd1bb），下一阶段进入 S1-E3`
* **执行与异构评审记录**：
  * **执行器（`L2`：`AGY / gemini-4-neon medium`）**：核实 `.venv` 真实依赖签名（`mcp == 2.3.0`、`anyio == 4.16.0`、`httpx2 == 2.16.2`）后，落地 `mcp_session.py`（`McpSessionStateEnum` 6 态枚举与 `McpSessionManager`，单协程 `_owner_loop` + `AsyncExitStack` 托管 `stdio`/`streamable-http` 双传输及 `_transport_factory` 注入、队列串行化与 `MCP_REQUEST_QUEUE_FULL` 限流、显式 `start()` 与惰性 `call_tool()`、故障雪崩排空与 `FAULTED` 严禁静默重启、显式 `reconnect()` 恢复、跨 Task 并发幂等 `aclose()`）并补齐 `__init__.py` S1 全部 11 项 `__all__` 导出；
  * **R1 异构只读评审（`Codex / gpt-6.2-sol medium`）**：`VERDICT: REJECT`（`0×P0 / 3×P1 / 0×P2`）：① `unpack_mcp_tool_result()` 在调用方协程执行，解包/Schema 校验故障未触发会话 `FAULTED` 与队列雪崩；② Owner Task 空闲期仅等 `queue.get()`，底层传输 EOF 无法立即触发 `FAULTED`；③ `_stop_owner_locked()` 在关闭超时后清空仍存活的 `_owner_task`，可能提前置 `CLOSED` 或允许旧代未回收即重建；
  * **R1 定向修补**：将 `unpack_mcp_tool_result()` 纳入 Owner Task 串行循环统一故障转移与雪崩排空；新增 `_EofMonitoringReadStream` 透传代理并在空闲期并发等待 `queue.get()` 与 `transport_eof_event`；改造 `_stop_owner_locked()` 严格在 `owner_task.done()` 为真时才清空引用，超时或调用方取消保留存活 `_owner_task`、挂载幂等 `done_callback` 并分别抛出 `MCP_CLOSE_TIMEOUT` / `MCP_RECONNECT_CLEANUP_TIMEOUT`；
  * **R2 异构只读全量复审（`Codex / gpt-6.2-sol medium`）**：确认 R1 P1-1/P1-3 闭环、P1-2 内存流闭环，新发现 4 项深层边界问题（`VERDICT: REJECT`，`0×P0 / 4×P1 / 0×P2`）：① 建连超时后迟到握手覆写 `READY` 致后续调用挂起；② `queue.get()` 已出队但未发送的请求在 `aclose()` 竞态窗口漏发；③ 真实 `streamable_http_client` 后台 GET SSE 持续断连重试耗尽未关闭内部读流致未进 `FAULTED`；④ HTTP 退栈 `DELETE` 终止请求异常经 `mcp.client.streamable_http` 写 `WARNING` 日志泄露明文凭据；
  * **R2 定向修补**：握手发布 `READY` 前严格校验代次、`STARTING`、`ready_future` 与 `shutdown_event`，并在 `_transition_to_faulted` 保护既有根因；出队后发送前增加二次状态/代次/关闭信号校验与 `FIRST_COMPLETED` 回收；新增 `_MonitoringHttpTransport` / `_MonitoringAsyncByteStream` 监控 GET SSE 连续断连达 `MAX_RECONNECTION_ATTEMPTS` 自动触发 `FAULTED` 且不误伤 `405`；新增 `_SecretRedactingLogFilter`（经 LIFO `exit_stack` 托管并自动卸载）+ 传输异常源头脱敏实现日志零明文泄露；
  * **R3 异构只读全量复审（`Codex / gpt-6.2-sol medium`）**：**`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，基线 `64dd1bb`，确认 R2 4 项 P1 全部闭环、R1 历史项零回退、白名单与 AST/docstring/零急切加载全部通过）；
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/mcp_session.py`
  * `[MOD]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/__init__.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`（主调度更新进度看板、追踪表、Checklist 与本交接日志）
* **交接给下一会话的接力起手指令（认领 `S1-E3`）**：
  1. 先读本文档 §一～§四（重点 §三 `S1-E3` 白名单与 §四 4.5 `tests/run_m4pkg1_tests.py` 两阶段静态审计与 pytest 验收入口底座）与冻结版 [`M4-Pkg1-S1验收要求.md`](M4-Pkg1-S1验收要求.md)（`S1-AC-01`、`S1-AC-08`）；
  2. 按 §三 `S1-E3` 白名单派发 `L1` 执行器落地 `tests/run_m4pkg1_tests.py` 与 `tests/m4/game_adapter/__init__.py`，独立运行阶段 1 AST 红线/层间单向依赖/100% 中文 docstring 审计与干净子进程零急切加载探针（核验已落地 4 个源码文件 `0` 违规），新开独立 `Codex / gpt-6.2-sol medium` 线程进行只读异构验收，获 `PASS` 后推进 `S1-T1`。
  3. **给 `S1-T1` 的提示**：`mcp 2.3.0` 的 `ClientSession.call_tool` 在收到 `structuredContent` 时会自动发起 `tools/list` 核对 `outputSchema`，离线内存流 Mock JSON-RPC 服务端需响应 `tools/list` 请求。

---

### 交接窗口 `Session 3` — 2026-12-13（`S1-E3`：两阶段一键验收运行器底座）
* **认领阶段**：`S1-E3`（执行阶段 3：`tests/run_m4pkg1_tests.py` 两阶段静态审计底座 + `tests/m4/game_adapter/__init__.py`）
* **阶段结果**：`✅ S1-E3 已完成（Codex gpt-6.2-sol medium R2 独立只读全量复审 VERDICT: PASS，0×P0 / 0×P1 / 0×P2，基线 2f59b6a），下一阶段进入 S1-T1`
* **执行与异构评审记录**：
  * **执行器（`L1`：`CodebuddyCli / deepseek-v4.1-flash`）**：参照 `tests/run_m4pkg4_tests.py` 落地 `tests/m4/game_adapter/__init__.py`（包级中文 docstring）与 `tests/run_m4pkg1_tests.py`（`.venv` 自举切换、默认/`-k|--filter`/`--strict-all`/`--with-regression` 四模式与 `0/1/2` 退出码、`LAYER_0/1/2_MODULES` 层级登记表、6 套上游 `REGRESSION_RUNNERS`、支持临时目录注入的 `_audit_game_adapter_ast`、`_run_stage1_static_and_subprocess_audit`、`_run_stage2_pytest`、`_run_stage3_regression` 与 `main`）；
  * **R1 异构只读评审（`Codex / gpt-6.2-sol medium`）**：`VERDICT: REJECT`（`0×P0 / 6×P1 / 2×P2`）：
    * `P1-1` 核心包探针共用同一子进程且使用 `assert`（`PYTHONOPTIMIZE=1` 可关闭）；
    * `P1-2` 阶段 1 失败后仍继续执行阶段 2/3；
    * `P1-3` 子目录相对导入（`from ...foundation`）及根 `__init__.py`/子目录依赖图存在漏报与自环误报；
    * `P1-4` 动态导入与 `print`/`sys.stdout` 缺少作用域绑定追踪（`emit = print`、`load = __import__`、跨作用域同名导入覆盖）；
    * `P1-5` 禁令字面量遗漏可静态求值的 `JoinedStr` / 常量拼接；
    * `P1-6` 中文 docstring 自检遗漏嵌套类、`async` 方法、条件块内公开定义及 `_visit`/`_record` 辅助函数；
    * `P2-1` 阶段 2 pytest 用法错误（`exit=4`）被回归失败覆盖；
    * `P2-2` `.venv` 自举缺少重入保护；
  * **R1 定向修补与主调复核**：`L1` 执行器一次性彻底闭环全部 8 项问题并跑通 25/25 项反例验证；主调度独立复核 `AST: 12/0`、`STAGE1: 4/0`（3 个核心包逐目标独立子进程零命中 + `game_adapter` 隔离零命中）、`--help=0`、`--filter "__nonexistent_s1_case__"` 自动切入 `.venv` 且归一化返回 `1`，`git status` 仅见白名单 2 文件；
  * **R2 异构只读全量复审（`Codex / gpt-6.2-sol medium`）**：**`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，基线 `2f59b6a`，确认全部 8 项 R1 问题闭环、零回归、零越权）；
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/tests/run_m4pkg1_tests.py`
  * `[NEW]` `Civ5AgentBridge/tests/m4/game_adapter/__init__.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`（主调度更新进度看板、追踪表、Checklist 与本交接日志）
* **交接给下一会话的接力起手指令（认领 `S1-T1`）**：
  1. 先读本文档 §一～§四（重点 §三 `S1-T1` 白名单与 §4.1~§4.5 契约）与冻结版 [`M4-Pkg1-S1验收要求.md`](M4-Pkg1-S1验收要求.md)（`S1-AC-01`、`S1-AC-02`、`S1-AC-04`、`S1-AC-05`、`S1-AC-06`、`S1-AC-07`、`S1-AC-08`）；
  2. 按 §三 `S1-T1` 白名单派发 `L1` 执行器落地 `tests/m4/game_adapter/test_layer0_config_protocol.py` 与 `tests/m4/game_adapter/test_layer0_session_unit.py`（覆盖配置 ≥10 类反例、双路径解包、四类受控态、错误二分含未知码 Fail-Closed、凭证脱敏、`confirmation_sent` 双值透传、内存流状态机含 `tools/list` 响应、以及调用 `_audit_game_adapter_ast(tmp_path)` 的静态审计器反例单测）；
  3. 执行 `python Civ5AgentBridge/tests/run_m4pkg1_tests.py --strict-all`（退出码 `0`、零警告）及负向 `--filter "__nonexistent__"`（非零退出码），新开独立 `Codex / gpt-6.2-sol medium` 线程只读评审获 `PASS` 后推进 `S1-T2`。

---

### 交接窗口 `Session 4` — 2026-12-13（`S1-T1`：Layer 0 离线纯单元测试与静态审计器反例单测）
* **认领阶段**：`S1-T1`（测试阶段 1：`tests/m4/game_adapter/test_layer0_config_protocol.py` + `tests/m4/game_adapter/test_layer0_session_unit.py`）
* **阶段结果**：`✅ S1-T1 已完成（AGY / Gemini 4 Neon medium R2 独立跨模型异构只读全量复审 VERDICT: PASS，0×P0 / 0×P1 / 0×P2，基线 7a11356），下一阶段进入 S1-T2`
* **编排配置变更备忘（用户指令）**：自本会话起，**L2 执行器指定修改为 `Codex / gpt-6.2-sol (high)`**；低难度测试可使用 L1 执行器，但暴露问题的修复须改用 L2 执行器完成；当 L2（Codex）执行或修补后，异构只读评审优先选用 `AGY / Gemini 4 Neon (medium)` 以保持跨模型异构。
* **执行与异构评审记录**：
  * **执行器（`L1`：`CodebuddyCli / deepseek-v4.1-flash`）**：按 `S1-T1` 白名单落地 `test_layer0_config_protocol.py`（170 例：29 类配置反例 + 5×8 超时矩阵 + 三类配置脱敏、双路径解包与 `expected_model`、四类受控态、`EndTurnResultDTO(BLOCKED)`/`NextTurnSyncResultDTO(synced=False, interrupted_by_diplo_prompt=True)`/`ActionExecutionResultDTO(timed_out=True)` 判 `OK`、`save_turn_snapshot` 标量兼容、四级错误分类与未知错误码 Fail-Closed、`confirmation_sent` 双值透传、七出口全脱敏、调用 `_audit_game_adapter_ast` 的 20 类静态审计反例与逆向依赖/缺失目录）与 `test_layer0_session_unit.py`（23 例：基于 `anyio` 内存流的 JSON-RPC Mock 服务端含 `tools/list` 响应、11 项公开导出、显式/惰性/上下文启动、12 并发严格串行、队列背压、受控态保活、断连/超时/空闲 EOF/解包损坏/设施码/建连失败与超时进 `FAULTED`、禁静默重启与显式 `reconnect()` 恢复、跨 Task 幂等 `aclose()` 及会话层脱敏）；未发现 `src/` 与运行器真实缺陷；
  * **R1 异构只读评审（`Codex / gpt-6.2-sol medium`）**：`VERDICT: REJECT`（`0×P0 / 2×P1 / 0×P2`）：
    * `P1-1`：`S1-AC-05` 未覆盖 `FAULTED` 态独立外部 `asyncio.Task` + 多协程并发幂等 `aclose()`；
    * `P1-2`：故障雪崩排空及 `FAULTED`/`CLOSED` 态“立即/快速失败”缺少单调时钟（`time.monotonic()`）与 `asyncio.wait_for` 时间上限断言；
  * **R1 定向修补（`L2`：`Codex / gpt-6.2-sol high`）与主调复核**：仅修改 `test_layer0_session_unit.py`，补齐 `IDLE`/`READY`/`FAULTED`/`CLOSED` 四态跨 Task 并发幂等关闭，以及断连雪崩（`< 1.5s`）、超时失步雪崩（`< 1.5s`）、`FAULTED` 入口快败（`< 0.5s`）、`CLOSED` 三入口快败（`< 0.5s`）的单调时钟 + `asyncio.wait_for` 双重上限断言；主调度复核 `AST: 12/0`、`STAGE1: 4/0`、`193 passed in 2.08s`、`--strict-all=0`、`--filter=1`、`git status` 仅见白名单 2 文件；
  * **R2 独立跨模型异构只读全量复审（`AGY / Gemini 4 Neon medium`）**：**`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，基线 `7a11356`，确认 R1 两项 P1 彻底闭环、全量离线条款覆盖无降标无竞态、白名单与双锚点零侵入全部通过）；
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/tests/m4/game_adapter/test_layer0_config_protocol.py`
  * `[NEW]` `Civ5AgentBridge/tests/m4/game_adapter/test_layer0_session_unit.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`（主调度更新进度看板、追踪表、Checklist 与本交接日志）
* **交接给下一会话的接力起手指令（认领 `S1-T2`）**：
  1. 先读本文档 §一～§四（重点 §三 `S1-T2` 白名单与 §四 4.3 `mcp_session.py` 双传输实现）与冻结版 [`M4-Pkg1-S1验收要求.md`](M4-Pkg1-S1验收要求.md)（`S1-AC-03`、`S1-AC-04`、`S1-AC-05`、`S1-AC-06`、`S1-AC-07` 集成部分）；
  2. 按用户指定由 **L2 执行器（`Codex / gpt-6.2-sol high`）** 落地 `tests/m4/game_adapter/test_layer0_integration.py`（真实 `civ5-mcp` `MOCK` 下 `stdio` 与本地 `127.0.0.1` `streamable-http` 双传输、`>=10` 并发串行、强杀子进程置 `FAULTED`、显式 `reconnect()`、跨 Task `aclose()` 与 Windows 零孤儿进程、`save_turn_snapshot` 写 `tmp_path`、HTTP GET SSE 断连/日志脱敏等）；
  3. 执行 `python Civ5AgentBridge/tests/run_m4pkg1_tests.py --strict-all`（退出码 `0`、零警告）并核验 `data/` 零残留后，新开独立异构 **`AGY / Gemini 4 Neon (medium)`** 只读评审线程签结 `PASS`，获批后推进 `S1-V1`。

---

### 交接窗口 `Session 5` — 2026-12-13（`S1-T2`：真实 `civ5-mcp` `MOCK` 双传输集成测试）
* **认领阶段**：`S1-T2`（测试阶段 2：`tests/m4/game_adapter/test_layer0_integration.py`）
* **阶段结果**：`✅ S1-T2 已完成（AGY / Gemini 4 Neon medium R2 独立跨模型异构只读全量复审 VERDICT: PASS，0×P0 / 0×P1 / 1×P2 非阻断建议，基线 dd17063），下一阶段进入 S1-V1`
* **执行与异构评审记录**：
  * **执行器（`L2`：`Codex / gpt-6.2-sol high`）**：按 `S1-T2` 白名单落地 `test_layer0_integration.py`（8 例真实 `civ5-mcp` `MOCK` 集成测试，覆盖 `stdio` + 本地动态端口 `127.0.0.1` `streamable-http` 显式/惰性双路径与 12 协程并发串行、`confirmation_sent` 双值透传、强杀子进程与 HTTP 断连雪崩快败、禁静默重启与显式 `reconnect()` 恢复、独立外部 Task 并发幂等 `aclose()` 与 `CLOSED` 快败、`save_turn_snapshot` 写 `tmp_path` 标量兼容、`read_only=True`/`CONFIRM_REQUIRED`/`BUSINESS_REJECTED` 受控态及 HTTP 敏感凭据异常与日志零泄露）；未发现需要修补的 Layer 0 源码缺陷，未触碰 `src/`；
  * **R1 异构只读评审（`AGY / Gemini 4 Neon medium`）**：`VERDICT: REJECT`（`0×P0 / 3×P1 / 3×P2`）：
    * `P1-1`：`S1-AC-05` 判据 2 缺少非自杀型故障退栈自动回收存活子进程验证及 Windows OS 级 PID 存活核验；
    * `P1-2`：全部 `stdio` 用例均绕过 `StdioTransportConfig.for_civ5_mcp()` 默认路径；
    * `P1-3`：`test_real_fault_and_explicit_reconnect` 存在 `await asyncio.sleep(0.2)` 盲等与 `finally` Windows 重复 `kill()` 竞态；
    * `P2-1` ~ `P2-3`：HTTP 重连前补查 `manager.last_fault` 脱敏、预构造协程改 `lambda` 延迟创建、统一 LF 换行符与折行；
  * **R1 定向修补（`L2`：`Codex / gpt-6.2-sol high`）与主调复核**：仅修改 `test_layer0_integration.py`，一次性闭环全部 6 项（新增 `CreateToolhelp32Snapshot` + `OpenProcess` + `WaitForSingleObject` 进程树 OS 级核验且 `finally` 必关句柄；在 `aclose()` 前断言 `MCP_RESPONSE_SCHEMA_INVALID` 触发 `FAULTED` 并自动回收存活进程树；常规 `stdio` 用例恢复走 `for_civ5_mcp()` 默认 `python_executable=None, env=None`，仅故障注入直起基础解释器并附中文说明；`2.0s` 上限 `10ms` 短轮询 + 安全判活容错清理；补查 `manager.last_fault`、`lambda` 延迟协程、全文件 LF）；主调度复核 `AST: 12/0`、`STAGE1: 4/0`、`201 passed in 14.35s`、`--strict-all=0`、`--filter=1`、`Win32_Process` 零残留、`data/` 零改动；
  * **R2 独立跨模型异构只读全量复审（`AGY / Gemini 4 Neon medium`）**：**`VERDICT: PASS`**（`0×P0 / 0×P1 / 1×P2`，基线 `dd17063`，确认 R1 全部 6 项彻底闭环、双锚点 `8ec5f08`/`bebfae0` 零侵入、独立复跑 `test_layer0_integration` `8 passed in 12.78s` 零告警零孤儿进程；1 项非阻断 P2 建议：可将 `test_real_concurrent_calls` 与 `test_real_fault_and_explicit_reconnect` 内层 `finally` 中的退出断言前移至兜底 `kill()` 之前，可在 `S1-V1` 顺手决定是否优化或留档）；
* **本会话新增/修改文件清单**：
  * `[NEW]` `Civ5AgentBridge/tests/m4/game_adapter/test_layer0_integration.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`（主调度更新进度看板、追踪表、Checklist 与本交接日志）
* **交接给下一会话的接力起手指令（认领 `S1-V1`）**：
  1. 先读本文档 §一、§三（`S1-V1` 白名单与退出门禁）及冻结版 [`M4-Pkg1-S1验收要求.md`](M4-Pkg1-S1验收要求.md)（§三 `S1-V1` 验收执行命令清单与 §四 签收表）；
  2. 执行 `tests/run_m4pkg1_tests.py` 全部 5 种验收命令（默认、`--strict-all`、命中 `-k "test_layer0"`、负向 `--filter "__nonexistent_s1_case__"`、`--with-regression` 联动全部 6 套上游回归脚本），并执行双锚点（`8ec5f08` 与 `bebfae0`）零侵入与白名单审计；
  3. 发起 S1 终版全量独立跨模型异构只读评审获 `VERDICT: PASS` 后，填写 `M4-Pkg1-S1验收要求.md` §四 全部 `S1-AC-01` ~ `S1-AC-08` 签收证据，更新本文档与上位 `M4-Pkg1任务进度.md`（回写 `S1 ✅` 与交接至 `S2`），向用户出具 `M4-Pkg1-S1` 正式结项结论。

---

### 交接窗口 `Session 6` — 2026-12-13（`S1-V1`：全模式验收、终版评审闭环、结项结论与上位文档更新）
* **认领阶段**：`S1-V1`（`M4-Pkg1-S1` 全模式验收、双锚点零侵入审计、终版独立评审、条款签收与上位文档更新）
* **阶段结果**：`✅ S1-V1 已完成，M4-Pkg1-S1 正式结项（Codex gpt-6.3-astra high 源码 R3 + 测试 R4 独立复审均 VERDICT: PASS 0×P0/0×P1/0×P2；全模式验收与 6 套上游回归 100% exit=0，合计 1044 passed；S1-AC-01 ~ S1-AC-08 全量签收；已回写上位 M4-Pkg1任务进度.md S1 ✅ 并交接至 S2）`
* **细粒度调度、评审与修复闭环记录（全部验收/评审/修复均由 `Codex / gpt-6.3-astra high` 分片执行，主调度仅在 Codex 确认零问题后复核实况）**：
  * **R1 三路并行只读验收与评审（基线 `60651dc`）**：
    1. **源码与运行器只读评审**：`REJECT`（`0×P0 / 1×P1 / 2×P2`）：`config.py` HTTP Header 未拒 CR/LF 与控制字符（请求头注入风险）、URL 未拒 NUL/控制字符、`env` 键名未拒 `=`；
    2. **测试套件与条款覆盖只读评审**：`PASS`（`0×P0 / 0×P1 / 2×P2`）：确认 `S1-AC-01`~`S1-AC-07` 覆盖充分无降标，提出 `test_layer0_integration.py` 两处自然退出断言前移至兜底 `kill()` 之前及 `stdio_processes` fixture 失败路径 teardown 兜底；
    3. **运行验收与双锚点审计**：S1 4 项命令与双锚点零侵入均通过，但并发高负载下 `--with-regression` 中上游 `M4-P2` 偶发退出码 `1`（单跑 `0`）且 `data/snapshots/` 出现 2 份未跟踪快照；经专项只读根因排查确认：2 份快照源自封版上游 M2 WP-E `test_wpe_mock_fog_of_war_state_machine_and_snapshot_roundtrip` 默认落盘（与 S1 无关，严禁触碰封版 M2），`M4-P2` 失败细节因外层仅截末尾 50 行而丢失。
  * **定向修复与多轮独立复审闭环（全部合理问题 100% 采纳，零未获批驳回项）**：
    * **配置边界修复（`config.py` + `test_layer0_config_protocol.py`）**：补齐 HTTP Header token 校验、Header 值/URL/`env` 键名控制字符与 `=` 强校验及脱敏回归测试 → R2 复审检出 1×P2（误拒 RFC 9110 合法 `HTAB`）→ 定向修补允许 Header 值 `HTAB` 并补齐 `Bearer\t` 裸凭证提取 → **源码 R3 独立复审 `VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，`323 passed`）；
    * **集成测试清理加固（`test_layer0_integration.py`）**：将正常路径退出断言前移至兜底 `kill()` 之前并补充 fixture teardown → R2 复审指出 2×P2（失败路径保护主体原始异常、PID 树与流/句柄兜底回收）→ 修补后 R3 复审压测检出 1×P1 + 1×P2（退出中 `conhost.exe` 触发 `TerminateProcess` `WinError 5` 竞态、`test_real_faulted_close_from_external_tasks` 缺 PID 树清零断言）→ 根治 `WinError 5/87` 有界等待复查判活并补齐 16 组参数化用例及外部 Task PID 树断言（10/10 连续压测全通）→ **测试 R4 独立复审 `VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，`29 passed` 两次零告警、真实后代回收额外 5/5 全通、28 关联 PID 零残留）。
  * **R2 独享全模式运行验收与双锚点审计（`Codex / gpt-6.3-astra high` 独享执行，`Tee-Object` 完整落盘日志至 `%TEMP%`）**：
    * `run_m4pkg1_tests.py`（默认）：阶段 1 `4/0`（AST `12/0`）、阶段 2 **`375 passed in 18.08s`**（`exit=0`, `19.44s`）；
    * `run_m4pkg1_tests.py --strict-all`：阶段 1 `4/0`、阶段 2 **`375 passed in 19.90s`**（`exit=0`, `21.31s`，`-W error` 零告警）；
    * `run_m4pkg1_tests.py -k "test_layer0"`：阶段 1 `4/0`、阶段 2 **`375 passed in 19.99s`**（`exit=0`, `21.39s`）；
    * `run_m4pkg1_tests.py --filter "__nonexistent_s1_case__"`：阶段 1 `4/0`、阶段 2 `375 deselected`，归一化返回 **`exit=1`**（`2.20s`）；
    * `run_m4pkg1_tests.py --with-regression`：阶段 1 `4/0`、阶段 2 **`375 passed in 19.49s`**（`exit=0`）、阶段 3 **`exit=0 (126.28s)`**，6 套上游回归全部通过：`M2`（`exit=0`, 219 passed + 9 项静态）、`M3`（`exit=0`, 93 passed + 4 项静态）、`M4-P1`（`exit=0`, 21 passed）、`M4-P2`（`exit=0`, 56 passed + 6 项静态）、`M4-C0 --strict-all`（`exit=0`, 74 passed + 10 项静态）、`M4-Pkg4 --strict-all`（`exit=0`, 206 passed + 5 项静态），总计 **`1044 passed / 0 failed`**；
    * S1 自身 4 项命令 `data/` 新增/修改为 `0`；`--with-regression` 中上游 M2 WP-E 新增 1 份未跟踪临时快照（由主调度核验未跟踪属性后统一清理，未触碰任何已跟踪文件）。
  * **主调度最终实况复核**：清理 3 份未跟踪上游 M2 WP-E pytest 临时快照后实跑 `run_m4pkg1_tests.py --strict-all`（`375 passed in 18.65s`, `exit=0`, AST `12/0`, Stage 1 `4/0`）与负向 `--filter`（`exit=1`），核验双锚点 `8ec5f08` 保护路径与 `bebfae0` 冻结版 `M4-Pkg1验收要求.md` 均零差异、`data/` 零差异与零残留、无 `tests/m4/fakes/`、无 `civ5-mcp` 孤儿进程。
* **本会话修改文件清单（100% 严格落入 `S1` 白名单）**：
  * `[MOD]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/config.py`
  * `[MOD]` `Civ5AgentBridge/tests/m4/game_adapter/test_layer0_config_protocol.py`
  * `[MOD]` `Civ5AgentBridge/tests/m4/game_adapter/test_layer0_integration.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S1验收要求.md`（仅填 §四 签收表，§二 条款正文零改动）
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1任务进度.md`（回写 `S1 ✅` 与 `S2` 交接日志）
* **交接给下一会话的接力起手指令（认领 `M4-Pkg1` 阶段 `S2`：Layer 1 感知与纯内存视觉层）**：
  1. 转入上位 [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md) §一、§三、§4.2 与冻结版 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)（重点 `AC-01`、`AC-05`、`AC-06`、`AC-10`）；
  2. 遵循 `P1-D2`（严格单向栈 `Layer 1 → Layer 0 + MediaAssetStorePort`，零静态导入 `orchestrator.foundation`）与 `P1-D3`（同 `game_id` 跨整局永久粘性单调递增短码），先出具 `S2` 内部详细设计计划（零具体实现代码）交用户审批确认并冻结 `S2` 验收基线后再启动编码。

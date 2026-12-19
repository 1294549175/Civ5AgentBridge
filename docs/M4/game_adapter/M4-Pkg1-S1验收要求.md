# M4-Pkg1-S1（Layer 0：协议与翻译底座层）刚性验收要求

> [!CAUTION]
> **【冻结锁定声明 · 计划阶段定稿，开发阶段严禁擅自修改】**
> 本文档已完成 Codex `gpt-6.2-sol`（`medium`）第 2 轮全量复审 `VERDICT: PASS` 并经用户确认正式冻结（**冻结基线版本 `v1.0`，正式锁定日期 `2026-12-12`**）。
> 1. 在后续 `S1-E1` ~ `S1-E3`（执行阶段）、`S1-T1` ~ `S1-T2`（测试阶段）与 `S1-V1`（验收与上位文档更新阶段）中，**严禁任何会话私自删减、改写、降级或放宽本文档中的任一验收条款（`S1-AC-01` ~ `S1-AC-08`）**；
> 2. 若测试或验收发现任一条款未通过，**必须修复源码或补齐测试直至 100% 满足条款**，绝不允许为迎合当前实现而修改验收要求；
> 3. **唯一例外变更通道**：仅当遇到客观不可抗力（如上游第三方库破坏性变更或与上位架构裁定存在真实冲突）时，执行会话须先在 [`M4-Pkg1-S1任务进度.md`](M4-Pkg1-S1任务进度.md) §六「待审批验收/契约变更申请台账」登记原因与备选方案，**暂停修改并等待用户显式书面审批**；获批后方可在本文档 §五留痕并受控更新；
> 4. 在 `S1-V1` 验收阶段，仅允许填写 §四「S1 验收证据签收表」中的**验收状态、实测输出摘要与签收会话/日期**，不得改动 §二 验收条款正文。

---

## 一、 验收基准来源与 S1 交付白名单

* **基线提交锚点**：上位 `M4-Pkg1` 冻结基线 `HEAD = 8ec5f08`；`S1-Plan` 起始 `HEAD = bebfae0`
* **上位与同级依据**：
  * [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)（`v1.0` 冻结基线，重点对应 `AC-01`、`AC-02.3`、`AC-03`、`AC-04`、`AC-07.5`、`AC-08.3`、`AC-10`、`AC-11.1`、`AC-12.1`）
  * [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md)（`P1-D1` ~ `P1-D6` 与 §4.1 Layer 0 宏观边界）
  * [`M4-Pkg1-S1任务进度.md`](M4-Pkg1-S1任务进度.md)（`S1-D1` ~ `S1-D4` 与 §四 Layer 0 详细设计）
  * [`orchestrator/ports.py`](../../../src/civ5_agent_console/orchestrator/ports.py)（`GameAdapterFaultError`、`OrchestratorConfigError`、`redact_orchestrator_secrets`）
* **S1 阶段合法写入文件白名单（相对 `Civ5AgentBridge/`）**：
  * `src/civ5_agent_console/orchestrator/game_adapter/__init__.py`
  * `src/civ5_agent_console/orchestrator/game_adapter/config.py`
  * `src/civ5_agent_console/orchestrator/game_adapter/protocol.py`
  * `src/civ5_agent_console/orchestrator/game_adapter/mcp_session.py`
  * `tests/run_m4pkg1_tests.py`
  * `tests/m4/game_adapter/__init__.py`
  * `tests/m4/game_adapter/test_layer0_config_protocol.py`
  * `tests/m4/game_adapter/test_layer0_session_unit.py`
  * `tests/m4/game_adapter/test_layer0_integration.py`
  * `docs/M4/game_adapter/M4-Pkg1-S1任务进度.md`
  * `docs/M4/game_adapter/M4-Pkg1-S1验收要求.md`（仅允许 `S1-V1` 填写签收表）
  * `docs/M4/game_adapter/M4-Pkg1任务进度.md`（仅允许 `S1-V1` 回写 `S1 ✅` 与交接日志）

---

## 二、 S1 专项刚性验收条款（`S1-AC-01` ~ `S1-AC-08`）

### `S1-AC-01`：静态 AST 红线、Layer 0 纯净依赖与干净子进程零急切加载
* **上位映射**：`AC-01`（全包红线、层间单向垂直栈、零 `fakes/`、零急切加载）
* **量化通过判据**：
  1. `src/civ5_agent_console/orchestrator/game_adapter/*.py` AST 扫描违规数 **`= 0`**：零直接/相对/别名/动态导入 `mcp_server.*`、`llm_gateway.*`、`langgraph`、`textual`、`cli_console.*` 或兄弟子包 `orchestrator.{foundation,agent_graph,control_plane}.*`；零 `print()`、零 `sys.stdout`/`sys.__stdout__` 访问、零 `__import__`/`importlib` 动态导入、零 `"oracle-snapshot"`/`"oracle_snapshot"` 字符串字面量；
  2. 层间单向无环：`Layer 0`（`config.py`、`protocol.py`、`mcp_session.py`）零导入 `PIL`、零导入 `Layer 1`/`Layer 2`、包内导入图 DFS 环数 **`= 0`**；且 `config.py` 零导入 `mcp`/`httpx2`/`anyio`；
  3. 仓库内不存在 `tests/m4/fakes/`；
  4. 独立干净子进程分别导入 `civ5_agent_console`、`civ5_agent_console.orchestrator`、`civ5_agent_console.orchestrator.ports` 后，`sys.modules` 中 `mcp`、`PIL`、`httpx2`、`langgraph`、`llm_gateway` 命中数 **`= 0`**；导入 `civ5_agent_console.orchestrator.game_adapter` 后，禁导包与 `PIL` 命中数 **`= 0`**。

---

### `S1-AC-02`：双传输配置强校验与敏感配置防泄漏
* **上位映射**：`AC-02.3`（非法配置抛 `OrchestratorConfigError`）、`AC-01.1`、`AC-04.3`
* **量化通过判据**：
  1. 以下 **≥ 10 类非法配置反例** 100% 确定性抛出 `OrchestratorConfigError`：非法 `transport` 值、缺失对应 `stdio` 或 `streamable_http` 子配置、空/纯空白或含 `\x00` 的 `command`、含 `oracle-snapshot`/`oracle_snapshot` 的 `args`、`for_civ5_mcp` 同时传入 `mock_snapshot_path` 与 `live_db_path`、非 `bool` 的 `read_only`/`terminate_on_close`、非法 HTTP scheme（如 `ftp://`）或空 `hostname`、非 `str` 键值 `headers`/`env`、传入 `bool`/`<= 0`/`NaN`/`Inf` 的任意超时秒数、传入 `bool`/`< 1` 的 `max_pending_requests` 或 `< 1024` 的 `max_sse_event_size`；
  2. `repr(StreamableHttpTransportConfig)`、`repr(GameAdapterTransportConfig)` 及配置校验异常消息中，敏感 Header 值与 URL 口令明文残留数 **`= 0`**。

---

### `S1-AC-03`：单协程 Owner Task 双传输同构连通与高并发串行化
* **上位映射**：`AC-03.1`（`stdio` + `streamable-http` 同构）、`AC-03.2`（多协程并发串行化）
* **量化通过判据**：
  1. 对接真实 `civ5-mcp` `MOCK` 服务，`stdio` 子进程模式与本地 `127.0.0.1` `streamable-http`（`/mcp`）模式均 **100% 握手成功**并完成真实工具调用（如 `get_turn_overview`、`get_bridge_status`、`get_game_metadata`）；
  2. 显式 `await session.start()` 与首次 `await session.call_tool(...)` 惰性拉起双路径均 100% 通过；
  3. 单会话实例下，**≥ 10 个并发协程**通过 `asyncio.gather` 混合调用多个只读/状态查询工具时，100% 无异常返回、**0 响应错配**、**0 事件循环挂死**。

---

### `S1-AC-04`：`FAULTED` 在途雪崩快速失败、严禁静默重启与显式 `reconnect()` 恢复
* **上位映射**：`AC-03`、`AC-04.2`、`AC-08.3`（底座契约）及 `S1-D2`
* **量化通过判据**：
  1. 底层子进程被强杀、管道 EOF、HTTP 断连或单次传输超时失步时，当前执行中请求与队列中 **≥ 3 个排队请求**在超时上限内 **100% 快速失败**并抛出脱敏 `GameAdapterFaultError`，会话 `state` 精确跃迁为 `McpSessionStateEnum.FAULTED` 且 `last_fault` 非空；
  2. `FAULTED` 态下继续调用 `call_tool()` 或 `start()` **100% 立即抛出 `GameAdapterFaultError`**，严禁静默重启（底层新子进程/新传输建连派生次数严格 **`= 0`**）；
  3. 显式调用 `await session.reconnect()` 后，旧代资源完整回收、会话恢复 `READY` 且 `last_fault is None`，随后执行 `call_tool("get_turn_overview")` 100% 正常返回。

---

### `S1-AC-05`：跨 Task 幂等安全 `aclose()` 与 Windows 零孤儿进程
* **上位映射**：`AC-03.3`（跨 Task 关闭、零 `CancelScope` 异常、零孤儿进程、关闭后快速失败）
* **量化通过判据**：
  1. 在独立于启动协程的外部 `asyncio.Task` 中调用 `aclose()`、多协程并发同时调用 `aclose()`，以及在 `IDLE` / `READY` / `FAULTED` / `CLOSED` 态重复调用 `aclose()` 均 **100% 零异常返回**，`RuntimeError: Attempted to exit cancel scope in a different task` 出现次数 **`= 0`**；
  2. `stdio` 真实子进程集成测试采集托管的 `civ5-mcp` 子进程 PID，在 `aclose()` 正常关闭及故障退栈两种路径下均实测验证 Windows 进程已终止（存活孤儿进程数 **`= 0`**）；
  3. `CLOSED` 态下继续调用 `call_tool()`、`start()` 或 `reconnect()`，100% 立即快速失败抛出 `GameAdapterFaultError(code="MCP_SESSION_CLOSED", retryable=False)`。

---

### `S1-AC-06`：M2 双路径强类型解包、四类受控业务态零误判与标量返回兼容
* **上位映射**：`AC-04.1`（受控业务态精确识别）、`AC-07.5`（快照路径返回底座）及 `S1-D3`
* **量化通过判据**：
  1. `CallToolResult.structured_content` 字典路径与 `CallToolResult.content[0].text` JSON 路径均 100% 无损解包，且在传入 `expected_model` 时自动完成 Pydantic 强类型反序列化；
  2. `ConfirmRequiredDTO` 100% 识别为 `McpOutcomeKind.CONFIRM_REQUIRED`（`confirm_required` 非空，优先于 `expected_model`）；`ReadOnlyBlockedDTO` 100% 识别为 `McpOutcomeKind.READ_ONLY_BLOCKED`（`read_only_blocked` 非空且含中文 `remediation_hint`）；
  3. `EndTurnResultDTO(status="BLOCKED")`、`NextTurnSyncResultDTO`（真实契约字段 `synced=False`、`interrupted_by_diplo_prompt=True`，无虚构 `timed_out` 字段）以及其他包含 `timed_out=True` 字段的 M2 合法业务结果 DTO（如写动作结果 DTO）在 `is_error=False` 下 **100% 返回 `McpOutcomeKind.OK`**，误判故障次数 **`= 0`**；
  4. `save_turn_snapshot` 返回的裸绝对路径字符串（含真实 `civ5-mcp` `MOCK` 写入 `tmp_path` 实测）100% 解包为 `McpOutcomeKind.OK` 且 `isinstance(outcome.raw_payload, str)`；若误传 `expected_model` 仍确定性抛 `MCP_RESPONSE_SCHEMA_INVALID`。

---

### `S1-AC-07`：业务拒绝 vs 基础设施故障严格二分、`confirmation_sent` 精确透传与 100% 凭证脱敏
* **上位映射**：`AC-04.2`（分层）、`AC-04.3`（强制凭证脱敏）、`AC-08.3`（`confirmation_sent` 底座）及 `S1-D3`
* **量化通过判据**：
  1. M2 返回 `is_error=True` 的 `INVALID_PARAMS`、`LUA_RPC_ERROR` 等规则前置拒绝，以及 `MCPServer` 框架层拦截的未知工具/参数类型校验纯文本，**100% 返回 `McpOutcomeKind.BUSINESS_REJECTED`**（`tool_error` 非空、中文 `remediation_hint` 非空，且会话保持 `READY`）；
  2. `BRIDGE_UNAVAILABLE`、`RPC_TIMEOUT`、`INVALID_LUA_PAYLOAD`、`INTERNAL_ERROR`、`CONFIG_INVALID`、`SNAPSHOT_INVALID`、**未命中业务/设施白名单的未知错误码（Fail-Closed 默认归类，须有专项单测覆盖）**、截断畸形 JSON、空内容块、`expected_model` 反序列化失败及底层传输断连，**100% 抛出 `GameAdapterFaultError`**；并发/排队与单次调用场景下 `confirmation_sent=False` 与 `confirmation_sent=True` 双分支均 **100% 精确透传**（零跨请求串扰）；
  3. 注入 `sk-...`、`Bearer ...`、`api_key=...`、自定义鉴权 Header（如 `X-Bridge-Auth`）与 URL 内嵌口令的故障与错误用例中，`str(err)`、`err.message`、`err.details`、`err.fault`、`err.to_dict()` 及 `remediation_hint` 明文凭据泄露数 **`= 0`**。

---

### `S1-AC-08`：两阶段运行器全模式契约、100% 中文 docstring、封版零侵入与异构评审 `PASS`
* **上位映射**：`AC-10`（中文注释与评审闭环）、`AC-11.1`、`AC-12.1`
* **量化通过判据**：
  1. `orchestrator/game_adapter/*.py` 与 `tests/run_m4pkg1_tests.py` 模块级及全部公开类/数据类/方法/函数中文 docstring AST 抽检覆盖率 **`= 100%`**；
  2. `tests/run_m4pkg1_tests.py` 支持自动切入 `.venv`：默认模式、`--strict-all`（`-W error` 零警告）、命中型 `-k`、以及 `--with-regression`（联动全部 6 套上游回归脚本）退出码均为 **`0`**；无匹配 `--filter` 返回**非零退出码**；
  3. 双锚点零侵入与白名单审计：
     * 相对上位基线 **`8ec5f08`**：核验全部封版代码与契约路径（`mod/`、`src/civ5_agent_console/mcp_server/`、`src/civ5_agent_console/llm_gateway/`、`src/civ5_agent_console/orchestrator/foundation/`、`src/civ5_agent_console/schemas/`、`src/civ5_agent_console/orchestrator/__init__.py`、`src/civ5_agent_console/orchestrator/ports.py`、`pyproject.toml`）净差异 **`= 0`**；
     * 相对本阶段起始基线 **`bebfae0`**：核验冻结版 `docs/M4/game_adapter/M4-Pkg1验收要求.md` 净差异 **`= 0`**，自 `bebfae0` 起全部新增/修改文件严格限定于 §一 S1 白名单内，且 `data/` 下测试残留文件 **`= 0`**；
  4. `S1-E1` ~ `S1-T2` 逐段及 `S1-V1` 终版全量独立跨模型异构只读评审均达成 **`VERDICT: PASS`**，并完成上位 [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md) `S1 ✅` 回写与交接日志更新。

---

## 三、 `S1-V1` 验收执行命令清单

> 除非显式标注，以下命令均在工作区根目录 `C:\Users\Chen\Documents\My Games\Sid Meier's Civilization 5` 的 `pwsh` 中执行。

```powershell
# 1. 运行 M4-Pkg1 两阶段一键验收（默认模式与严格告警转错模式）
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py"
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --strict-all

# 2. 验证 -k / --filter 筛选模式（命中返回 0，无匹配返回非零退出码）
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" -k "test_layer0"
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --filter "__nonexistent_s1_case__"  # 预期非零退出码

# 3. 验证上游 6 套回归套件联动零回归
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --with-regression

# 4. 双锚点零侵入与白名单审计（8ec5f08 核封版代码/契约；bebfae0 核 S1 阶段变更与冻结 M4-Pkg1 验收要求）
git -C "Civ5AgentBridge" diff --stat 8ec5f08 -- mod/ src/civ5_agent_console/mcp_server/ src/civ5_agent_console/llm_gateway/ src/civ5_agent_console/orchestrator/foundation/ src/civ5_agent_console/schemas/ src/civ5_agent_console/orchestrator/__init__.py src/civ5_agent_console/orchestrator/ports.py pyproject.toml
git -C "Civ5AgentBridge" diff --stat bebfae0 -- docs/M4/game_adapter/M4-Pkg1验收要求.md
git -C "Civ5AgentBridge" log --name-status --format="=== %h %s ===" bebfae0..HEAD
git -C "Civ5AgentBridge" status --short --ignored=matching
```

---

## 四、 S1 验收证据签收表（`S1-V1` 阶段填写）

> 开发与测试阶段（`S1-E1` ~ `S1-T2`）保持本表为 `⏳ 待验收`；进入 `S1-V1` 后逐条实测填写，全部 8 项达到 `✅ 通过` 方可宣告 `M4-Pkg1-S1` 结项。

| 验收编号 | 验收条款概要 | 上位映射 | 验收状态 | 实测命令与证据摘要 | 签收会话 / 日期 |
| :---: | :--- | :---: | :---: | :--- | :---: |
| **`S1-AC-01`** | 静态 AST 红线、Layer 0 纯净依赖与干净子进程零急切加载 | `AC-01` | `✅ 通过` | `run_m4pkg1_tests.py --strict-all` 阶段 1 `4/4` 全通（AST `12/0` 零违规、4 源码文件层间无环且 `config.py` 零 `mcp`/`httpx2`/`anyio`、零 `tests/m4/fakes/`、3 个核心包逐目标独立子进程零急切加载、`game_adapter` 隔离零命中）；`test_layer0_config_protocol.py` 20 类 AST 审计反例全绿 | `Session 6 (S1-V1)` / 2026-12-13 |
| **`S1-AC-02`** | 双传输配置强校验（≥10 类反例）与敏感配置防泄漏 | `AC-02.3` / `AC-04.3` | `✅ 通过` | `test_layer0_config_protocol.py`（`323 passed`）：覆盖 29 类非法配置 + 5×8 超时矩阵 + HTTP Header/URL/`env` 控制字符与 `=` 校验 + RFC 9110 `HTAB`/`Bearer\t` 兼容，全部确定性抛 `OrchestratorConfigError`；`repr()` 与异常消息明文泄露 `= 0` | `Session 6 (S1-V1)` / 2026-12-13 |
| **`S1-AC-03`** | 单协程 Owner Task 双传输同构连通与 ≥10 协程并发串行化 | `AC-03.1` / `AC-03.2` | `✅ 通过` | `test_layer0_session_unit.py`（`23 passed`）验证 12 并发严格串行无重叠；`test_layer0_integration.py`（`29 passed`）对接真实 `civ5-mcp` `MOCK` 完成 `stdio` + 本地 `127.0.0.1` `streamable-http` 显式/惰性双路径握手与 12 并发调用，0 错配、0 挂死 | `Session 6 (S1-V1)` / 2026-12-13 |
| **`S1-AC-04`** | `FAULTED` 在途雪崩快败、禁止静默重启与显式 `reconnect()` 恢复 | `AC-03` / `AC-04.2` | `✅ 通过` | 单测与真实双传输集成测试验证子进程强杀/EOF/HTTP 断连/超时失步时当前与排队请求（≥3/5 排队）在上限内雪崩快败、`state=FAULTED` 且 `last_fault` 非空、`FAULTED` 下禁静默重启（派生次数 `= 0`）、显式 `reconnect()` 清理旧代并恢复 `READY` 正常调用 | `Session 6 (S1-V1)` / 2026-12-13 |
| **`S1-AC-05`** | 跨 Task 幂等安全 `aclose()`、Windows 零孤儿进程与 `CLOSED` 快败 | `AC-03.3` | `✅ 通过` | 单测验证 `IDLE`/`READY`/`FAULTED`/`CLOSED` 四态跨 Task 并发幂等 `aclose()` 零 `CancelScope` 异常与 `CLOSED` 三入口 `MCP_SESSION_CLOSED` 快败；集成测试正常关闭与故障退栈双路径在兜底前先经 Windows OS 级 PID 树断言清零，测试后 `Win32_Process` `civ5-mcp` 孤儿进程 `= 0` | `Session 6 (S1-V1)` / 2026-12-13 |
| **`S1-AC-06`** | M2 双路径强类型解包、四类受控业务态零误判与 `save_turn_snapshot` 标量兼容 | `AC-04.1` / `AC-07.5` | `✅ 通过` | 单测覆盖 `structured_content` / `content[0].text` 双路径与 `expected_model` 强类型反序列化、`CONFIRM_REQUIRED`/`READ_ONLY_BLOCKED` 优先识别、`EndTurnResultDTO(BLOCKED)`/`NextTurnSyncResultDTO(synced=False, interrupted_by_diplo_prompt=True)`/含 `timed_out=True` DTO 100% 判 `OK`；真实 `civ5-mcp` `save_turn_snapshot` 写 `tmp_path` 标量返回与误传 `expected_model` 抛 `MCP_RESPONSE_SCHEMA_INVALID` 全绿 | `Session 6 (S1-V1)` / 2026-12-13 |
| **`S1-AC-07`** | 业务拒绝 vs 基础设施故障严格二分、`confirmation_sent` 透传与 100% 脱敏 | `AC-04.2` / `AC-04.3` / `AC-08.3` | `✅ 通过` | 单测与集成测试验证 `INVALID_PARAMS`/`LUA_RPC_ERROR`/框架拦截纯文本返 `BUSINESS_REJECTED`（中文 `remediation_hint` 且保 `READY`）；设施码、未知码（Fail-Closed 专项单测）、畸形载荷抛 `GameAdapterFaultError`；并发/单次 `confirmation_sent=False/True` 精确透传无串扰；七类异常与日志出口明文泄露 `= 0` | `Session 6 (S1-V1)` / 2026-12-13 |
| **`S1-AC-08`** | 运行器全模式契约、100% 中文 docstring、封版零侵入与异构评审 `PASS` | `AC-10` / `AC-11.1` / `AC-12.1` | `✅ 通过` | 100% 中文 docstring AST 审计 `12/0`；`run_m4pkg1_tests.py` 默认（`375 passed`, `exit=0`）、`--strict-all`（`375 passed`, `-W error` 零告警, `exit=0`）、`-k "test_layer0"`（`375 passed`, `exit=0`）、负向 `--filter`（`exit=1`）、`--with-regression`（6 套上游回归全 `exit=0`，合计 `1044 passed`）；双锚点 `8ec5f08`/`bebfae0` 保护路径与冻结文档零差异、`data/` 零残留；`Codex / gpt-6.3-astra high` 源码 R3 与测试 R4 全量独立复审均 `VERDICT: PASS`（`0/0/0`） | `Session 6 (S1-V1)` / 2026-12-13 |

---

## 五、 受控修订审批记录表（仅经用户书面批准后留痕）

| 修订版本 | 批准日期 | 关联变更申请编号 | 修订摘要 | 审批依据 |
| :---: | :---: | :---: | :--- | :--- |
| `v0.9` | 2026-12-12 | 初始定稿 | `S1-Plan` 阶段经 `/grill-me` 锁定 `S1-D1`~`S1-D4` 并由升级规划器 `AGY / Gemini 4 Carbon (medium)` 协同编制；经 Codex `gpt-6.2-sol (medium)` R1（2×P1 + 1×P2 全修）→ R2 全量复审 **`VERDICT: PASS`**（基线 `bebfae0`） | `Session 0` `S1-Plan` |
| `v1.0` | 2026-12-12 | 正式冻结 | 经用户书面确认无异议，正式冻结锁定 `S1-AC-01` ~ `S1-AC-08` 为 `M4-Pkg1-S1` 开发、测试与验收刚性基线 | 用户书面确认冻结（基线 `bebfae0`） |

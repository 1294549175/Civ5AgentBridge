# M2V2-WPF 实施与验收报告（Oracle 仅限 CLI 评判通道与强制审计留痕）

> **日期**：2026-12-03
> **对应工作包**：`M2V2-WPF`（对接模块 1 M1-V2 第 57 项 IPC `get_oracle_eval_snapshot`）
> **MCP Tool 增量**：`+0`（永久固定 **54 个标准 MCP Tools**，严禁注册任何 Oracle Tool）

---

## 一、 核心交付清单

### 1. 共享 DTO 契约与 `DEV-05` 归一化
* **[world_systems.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/world_systems.py)** & **[__init__.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/__init__.py)**：
  * 精确对齐 `CAB_Collector_World.lua:L1647-L2224` 实际键名，新增 `OracleAuditOutcomeLiteral`（`"OK" | "DISABLED_BY_M1" | "ERROR"`）及 11 个强类型 DTO：`OracleGameStateDTO`、`OracleOwnerPlotCountDTO`、`OracleMapSummaryDTO`、`OracleCityDTO`、`OracleUnitDTO`、`OracleDiploToActiveDTO`、`OracleMajorCivDTO`、`OracleMinorCivDTO`、`OracleEvalFeaturesDTO`、`OracleEvalSnapshotDTO`、`OracleAuditRecordDTO`；
  * `schemas/__init__.py` 累计导出符号增至 **239 个**（既有符号 100% 零破坏兼容）。
* **[normalizer.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/normalizer.py)**：
  * 新增 `LivePayloadNormalizer.normalize_oracle_eval_snapshot(raw)`，对第 57 项 IPC 原始载荷执行不可变递归 `DEV-05` 清洗（处理 Lua 5.1 空表 `{}` $\rightarrow$ `[]` 与 `nil` 省略键）。

### 2. 四重防作弊隔离与独立 CLI 审计通道
* **[_oracle_cli.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_oracle_cli.py)**（新增）：
  * 严格单向依赖边界（仅导入 stdlib、`schemas`、`.errors`、`.normalizer`、`.sqlite_ipc`，零 `print()`、零 `sys.stdout`）；
  * 实现 `fetch_oracle_eval_snapshot_audited(...)`：
    1. 严格校验 5 个布尔开关与 `max_units_per_player >= 1`（精确对齐 `CAB_Dispatcher.lua:L2026-L2045`）；
    2. **Fail-Closed 审计预检**：发起任何 SQLite IPC 前强制校验审计路径非目录且可追加写入，不可写立即抛出 `ORACLE_AUDIT_UNWRITABLE` 拒绝调用；
    3. 按需通过同目录临时文件 + `os.replace` 原子写入 `--output` JSON 快照；
    4. `finally` 块无条件追加单行 `OracleAuditRecordDTO` 至 `oracle_audit.jsonl` 并向 `sys.stderr` 输出显式 `[ORACLE_AUDIT]` 提示，精确区分 `OK` / `DISABLED_BY_M1`（匹配 `"Oracle eval channel is disabled"`）/ `ERROR`。
* **[cli.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/cli.py)**：
  * 新增 `oracle-snapshot` 子命令（支持 `--live-db`、`--output`、`--audit-log`、`--include-map-summary` / `--no-include-map-summary`、`--include-cities` / `--no-include-cities`、`--include-units` / `--no-include-units`、`--include-minor-civs` / `--no-include-minor-civs`、`--include-diplomacy-matrix` / `--no-include-diplomacy-matrix`、`--max-units-per-player`、`--rpc-timeout`、`--json`、`--log-level`）。

### 3. AST 防作弊审计加固与双进程模拟桩扩展
* **[run_m2_tests.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/run_m2_tests.py)** & **[test_mcp_server_e2e.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/test_mcp_server_e2e.py)**：
  * 将 `_oracle_cli.py` 纳入 AST 静态白名单与零 `print()` / 零 `sys.stdout` 审计；
  * 补强防作弊红线：除 `server.py` 与 `_tools_v2_*.py` 全文扫描外，新增对 `runtime.py` 与 `_runtime_v2_*.py` 的 AST 级禁止引用 `get_oracle_eval_snapshot` / `_oracle_cli` 检查，且 `mcp_server/__init__.py` 严禁重导出 `_oracle_cli`；
  * 永久锁定 MCP Server 54 Tools 契约且零 Oracle 暴露。
* **[simulated_lua_worker.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/simulated_lua_worker.py)**：
  * 新增 `enable_oracle_channel: bool = False` / `--enable-oracle-channel` 双态开关（默认闭锁）及 `get_oracle_eval_snapshot` 完整模拟实现（AI 回合特批放行，不破坏前序 `test_sqlite_ipc.py` 冻结白名单测试）。
* **[test_m2v2_wpf_oracle_cli.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/test_m2v2_wpf_oracle_cli.py)**（新增 6 项专项测试）：
  * 覆盖 Schema/DEV-05 归一化、54 Tools 零 Oracle 暴露、Fail-Closed 不可写审计目录阻断、非法参数拦截、双进程 M1 闭锁拒绝（`DISABLED_BY_M1`）、双进程放行全量与裁剪/截断/原子落盘（`OK`）以及缺失 DB 传输异常留痕（`ERROR`）。

---

## 二、 自动化验收结果

| 验收项 | 执行命令 | 结果 |
| :--- | :--- | :---: |
| WP-F 专项测试 | `pytest tests/m2/test_m2v2_wpf_oracle_cli.py -v` | ✅ `6 passed` |
| WP0 ~ WPF 累计专项回归 | `pytest tests/m2/test_m2v2_wp0..wpf*.py -q` | ✅ `38 passed` |
| M2 全量总回归（含前序 5 子进程 + AST 防作弊审计 + 54 Tools 契约 + 12 E2E） | `python Civ5AgentBridge/tests/run_m2_tests.py` | ✅ 全绿（5/5 + 9/9 + 12/12，exit=0） |
| M3 共享契约兼容性总回归 | `python Civ5AgentBridge/tests/run_m3_tests.py` | ✅ 全绿（exit=0） |
| CLI 帮助核验 | `civ5-mcp oracle-snapshot --help` | ✅ exit=0 |

---

## 三、 下一步入口

M2-V2 全部 57 项 IPC 已实现 100% 覆盖（54 标准 MCP Tools + 1 独立隔离 Oracle CLI 通道 + 2 运维诊断基线）。下一会话可直接启动收官工作包 **`M2V2-FIN`**（全量总验收、实机 BNW 烟测、`agy` 宿主联调与权威文档闭环）。

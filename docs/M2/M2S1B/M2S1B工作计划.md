# M2S1B（配置层、异常基座与默认离线快照）工作计划

> [!IMPORTANT]
> 本计划针对 **模块 2：Civ5 MCP Server（`src/civ5_agent_console/mcp_server/`）** 中的 **子模块 1B：配置层、异常基座与默认离线快照（`config.py` + `errors.py` + `data/snapshots/default_turn45_ambush.json`）** 编制，以 `docs/M2/` 下三份上位设计文档（`模块2设计说明.md`、`模块2内部接口设计.md`、`模块2设计进度.md`）及已完成验收的 **M2S1A（工程底座与 `schemas/`）** 为起点，面向多会话接力执行。
>
> **文档不可修改红线**：在 M2S1B 编码与验收全过程中，**严禁直接修改** `docs/M2/模块2设计说明.md`、`docs/M2/模块2内部接口设计.md`、`docs/M2/模块2设计进度.md`，亦严禁修改 `docs/M1/`、`mod/`、`docs/01~03` 以及 M2S1A 已封版的 `src/civ5_agent_console/schemas/*`、`tests/m2/test_schemas.py`、`tests/run_m2s1a_tests.py`。全部成果、接口细化建议与偏离项统一先登记于《M2S1B工作进度.md》台账，最终沉淀至验收后的《M2S1B工作总结报告.md》，交由上级评审后再统一回写上位文档。

---

## 一、 子模块定位、前置可启动性评估与决策定稿

### 1.1 前置依赖与可启动性结论

对照《模块2设计说明.md》§2.2 拓扑图与《模块2设计进度.md》§三 拆分计划，对 M2S1B 的实际依赖核查如下：

| 关联模块/工作包 | 计划排布关系 | 实际代码依赖关系 | 是否阻塞 M2S1B 启动 |
| :--- | :---: | :--- | :---: |
| **M2S1A（工程底座 + `schemas/`）** | 前序依赖（已完成验收） | 提供 `.venv`（Python 3.14.6 + `pydantic 2.14.4` + `mcp 2.3.0` + `pytest 9.2.0`）及共享契约 `RuntimeMode`、`ToolErrorDTO`、`ReadOnlyBlockedDTO`、`SnapshotV2Document` 等 66 个公开符号 | **不阻塞（已就绪）** |
| **模块 1（`mod/` & `docs/M1/`）** | 已结项封版 | 仅只读参考默认 `ModUserData/Civ5AgentBridge-1.db` 命名与 `CAB_Config.CHUNK_SIZE_BYTES = 3000` 基线 | **不阻塞** |
| **EXP-05 遗留快照（`tests/exp05/snapshots/`）** | 只读历史资产 | 作为 `default_turn45_ambush.json` 升级 `civ5_snapshot_v2` 的战场真值来源 | **不阻塞** |
| **子模块 2 ~ 5（IPC / 沙盘 / 运行时 / Server）** | 后续 `M2-S2` ~ `M2-S5` | 全部单向依赖本子模块的 `McpServerConfig` 与分层异常体系，本子模块零反向依赖 | **不阻塞** |

**结论**：**M2S1B 全部前置依赖均已就绪，可在本工作计划确认后立即启动 WP1 编码与测试。**

### 1.2 经用户确认的关键设计决策定稿表（`D-01` ~ `D-04`）

| 决策编号 | 决策主题 | 确认结论 | 对上位三文档的影响（留待总结报告呈报） |
| :---: | :--- | :--- | :--- |
| **D-01** | 默认离线示例快照内容深度 | **`data/snapshots/default_turn45_ambush.json` 升级为完整 `civ5_snapshot_v2`**：完整保留 EXP-05 第 45 回合北河伏击的全部战场单位、地形、`hidden_fog_enemies` 与 `prev_handoff`，同时补齐合理的 `economy`、`city_details`（北京）、`research_options`、`policy_options`、`unit_promotions`、`end_turn_status`、`war_teams` 深度段，并确保直接通过 `SnapshotV2Document` 强校验（不修改原 `tests/exp05/snapshots/turn45_ambush_snapshot.json`，保留其供 M2-S3 验证 v1 兼容水合）。 | 无冲突；可在总结报告中注明默认示例快照已升级为完整 v2 |
| **D-02** | `McpServerConfig` 静默钳制与严格报错边界 | **严格对齐上位文档 §2.1**：仅对上位文档明确点名的 3 项阈值执行静默钳制——`confirm_token_ttl_sec` 钳制至 `[5.0, 600.0]`、`rpc_timeout_sec` 钳制至 `[1.0, 120.0]`、`chunk_size_bytes` 最小 `4`（默认 `3000`）；对其余全部配置项（包括 `rpc_poll_interval_sec`、`sqlite_busy_retries`、`end_turn_skip_retry_delay_sec`、`port`、非法枚举 `runtime_mode` / `transport` / `log_level`、非法布尔环境变量、不可解析数字及 `--mock-snapshot` 与 `--live-db` 互斥冲突），越界或非法时**一律抛出 `ConfigValidationError`**。 | 需在总结报告中建议补充各非钳制字段合法边界明细至《模块2内部接口设计.md》§2.1（记入 `M2S1B-SYNC-*`） |
| **D-03** | 异常基座 DTO 转换方法与包导出边界 | `Civ5McpError` 基类直接提供 `to_tool_error_dto(tool_name: str \| None = None) -> ToolErrorDTO`，`ReadOnlyViolationError` 额外提供 `to_read_only_blocked_dto(tool_name: str) -> ReadOnlyBlockedDTO`；`src/civ5_agent_console/mcp_server/__init__.py` 仅轻量导出 `McpServerConfig`、路径推导函数及全部异常类，严禁隐式导入未实现的 `sqlite_ipc`/`runtime`/`server` 或产生任何运行时副作用。 | 需在总结报告中建议补充 `to_tool_error_dto` / `to_read_only_blocked_dto` 签名至《模块2内部接口设计.md》§2.2 |
| **D-04** | 验收脚本组织与 `pyproject.toml` 警告清理 | 沿用 M2S1A 成熟范式：新建 `tests/run_m2s1b_tests.py` 两阶段验收入口（阶段 1：`.venv` 环境 + `mcp_server/{__init__,config,errors}.py` 零 `print()` / 零非法依赖静态 AST 审计 + 默认快照 `SnapshotV2Document` 强校验；阶段 2：`pytest tests/m2/test_config_and_errors.py`）；同时在 `pyproject.toml` 的 `[tool.pytest.ini_options]` 中顺手补充 `asyncio_default_fixture_loop_scope = "function"`，消除 M2S1A 交接备忘中的 `PytestDeprecationWarning`。 | 需在总结报告中说明新增 `run_m2s1b_tests.py`（待 `M2-S5` 汇入 `run_m2_tests.py`）及 `pyproject.toml` 警告已消除 |

---

## 二、 工程约束、架构红线与质量基线

1. **单向依赖与零副作用边界（对齐 `M2-R01`）**：
   * `mcp_server/errors.py` 仅允许依赖 Python 标准库与 `civ5_agent_console.schemas`（`ToolErrorDTO`、`ReadOnlyBlockedDTO`）；
   * `mcp_server/config.py` 仅允许依赖 Python 标准库、`pydantic`（v2）、`civ5_agent_console.schemas`（`RuntimeMode`）与同包 `.errors`（`ConfigValidationError`）；
   * `mcp_server/__init__.py` 仅做轻量命名空间导出，不得触发文件读写、环境变量解析、网络或数据库 I/O；
   * 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或尚未实现的同级子模块；
   * 严禁反向修改 `src/civ5_agent_console/__init__.py` 暴露任何 `mcp_server` 符号。
2. **`stdio` 零污染红线（对齐 `M2-R06`）**：
   * `src/civ5_agent_console/mcp_server/{__init__,config,errors}.py` 全文件**严禁出现任何 `print()` 调用**或向 `sys.stdout` 写入；由 WP1 静态 AST 审计用例强制守卫。
3. **跨平台/消除硬编码路径基线（对齐《模块2设计说明.md》§3.1）**：
   * `resolve_default_live_db_path()` 严禁硬编码 `C:\Users\Admin` 等特定用户名路径；必须优先基于包/仓库所在路径动态向上定位 `<Civ5 用户目录>/ModUserData/Civ5AgentBridge-1.db`，若仓库不位于标准游戏目录下则安全回退至 `Path.home() / "Documents" / "My Games" / "Sid Meier's Civilization 5" / "ModUserData" / "Civ5AgentBridge-1.db"`。
4. **战争迷雾合规基线（对齐 `M2-R02`）**：
   * `data/snapshots/default_turn45_ambush.json` 必须严格遵守战争迷雾隔离：`hidden_fog_enemies` 中的 3 支匈奴军团严禁出现在 `initial_overview.visible_enemies` 中，且 `map_tiles` 中未探索地块保持 `initially_revealed: false`。
5. **代码注释与类型标注规范**：
   * 每个 Python 文件头部须写明模块职责、依赖边界与关联红线编号；
   * 所有公开类、方法与函数须具备完整 Python 3.14 类型注解（`from __future__ import annotations`）及清晰中文 docstring（说明**做什么**、**为什么这么做**、参数与返回值）。

---

## 三、 修改与产出文件清单（严格白名单与禁止清单）

### 3.1 M2S1B 永久产出与可修改文件白名单

| 文件路径（相对 `Civ5AgentBridge/`） | 操作类型 | 所属工作包 | 职责说明 |
| :--- | :---: | :---: | :--- |
| `docs/M2/M2S1B/M2S1B工作计划.md` | 新建 | 设计阶段（本会话） | 本计划文档（决策定稿、接口契约、参数边界、WP 拆分与验收标准） |
| `docs/M2/M2S1B/M2S1B工作进度.md` | 新建 & 持续更新 | 设计阶段 ~ WP4 | 多会话进度看板、决策登记、偏离台账与交接日志 |
| `docs/M2/M2S1B/M2S1B工作总结报告.md` | 新建 | WP4 | M2S1B 验收总结与上位文档回写建议报告 |
| `pyproject.toml` | 仅增 1 行 | WP1 | 在 `[tool.pytest.ini_options]` 下补充 `asyncio_default_fixture_loop_scope = "function"` 消除 `pytest-asyncio` 弃用警告 |
| `src/civ5_agent_console/mcp_server/__init__.py` | 新建 | WP1（WP2 补齐配置导出） | `mcp_server` 包初始化与轻量基础符号 `__all__` 导出 |
| `src/civ5_agent_console/mcp_server/errors.py` | 新建 | WP1 | 统一分层异常基座（`Civ5McpError` 及 6 个子类 + DTO 转换方法） |
| `src/civ5_agent_console/mcp_server/config.py` | 新建 | WP2 | `McpServerConfig`（冻结模型、`CLI > Env > Default` 优先级、路径动态推导、边界钳制与严格校验） |
| `data/snapshots/default_turn45_ambush.json` | 新建 | WP3 | 默认离线示例快照（基于 EXP-05 升级的完整 `civ5_snapshot_v2` 文档） |
| `tests/m2/test_config_and_errors.py` | 新建 | WP1 ~ WP3 | 覆盖分层异常、DTO 转换、配置优先级、互斥拦截、路径推导、钳制/越界报错、默认快照校验与 AST 审计 |
| `tests/run_m2s1b_tests.py` | 新建 | WP1 | M2S1B 独立两阶段一键验收脚本（自动切入 `.venv`，支持 `--filter` / `-k`） |

### 3.2 严禁修改文件清单（绝对红线）

* `docs/M2/模块2设计说明.md`、`docs/M2/模块2内部接口设计.md`、`docs/M2/模块2设计进度.md`
* `docs/M2/M2S1A/*`
* `docs/01_技术瓶颈与可行性试验清单.md`、`docs/02_软件总体设计说明书.md`、`docs/03_接口设计说明书.md`
* `docs/M1/` 与 `mod/` 下的任何文件
* `src/civ5_agent_console/__init__.py` 与 `src/civ5_agent_console/schemas/*`（M2S1A 已验收封版）
* `tests/m2/test_schemas.py`、`tests/run_m2s1a_tests.py`、`tests/exp05~07/*`、`tests/m1sub1~4/*`
* 任何属于后续子模块的文件（`sqlite_ipc.py`、`snapshot_store.py`、`mock_sandbox.py`、`normalizer.py`、`safety_guard.py`、`runtime.py`、`server.py`、`cli.py`、`__main__.py`）

---

## 四、 内部接口契约与实现细节规范

### 4.1 分层异常体系契约（`src/civ5_agent_console/mcp_server/errors.py`）

严格对齐《模块2内部接口设计.md》§2.2 及决策 **D-03**：

| 异常类名 | 继承关系 | 默认错误码 (`code`) | 典型触发场景 | 结构化转换方法 |
| :--- | :--- | :---: | :--- | :--- |
| **`Civ5McpError`** | `Exception` | 必传 `code: str` | 模块 2 全部领域异常基类；持有 `code: str`、`message: str`、`details: dict[str, Any]`（浅拷贝防御外部篡改，默认 `{}`）；`super().__init__(f"[{code}] {message}")` | `to_tool_error_dto(tool_name: str \| None = None) -> ToolErrorDTO` |
| **`ConfigValidationError`** | `Civ5McpError` | `"CONFIG_INVALID"` | `--mock-snapshot` 与 `--live-db` 互斥冲突、非法枚举、非法布尔环境变量、非钳制数值越界或不可解析 | 继承 `to_tool_error_dto` |
| **`BridgeConnectionError`** | `Civ5McpError` | `"BRIDGE_UNAVAILABLE"` | SQLite DB 缺失、表不可访问、分片缺失或 `ping` 验活失败 | 继承 `to_tool_error_dto` |
| **`BridgeTimeoutError`** | `Civ5McpError` | `"RPC_TIMEOUT"` | SQLite RPC 轮询 `rpc_response_req_id` 超时或 `wait_for_next_turn` 超时 | 继承 `to_tool_error_dto` |
| **`LuaRpcError`** | `Civ5McpError` | `"LUA_RPC_ERROR"` | 模块 1 明确返回 `ok = false`（支持自定义子类/上游错误码覆盖 `code`，默认 `"LUA_RPC_ERROR"`） | 继承 `to_tool_error_dto` |
| **`ReadOnlyViolationError`** | `Civ5McpError` | `"READ_ONLY_MODE"` | `--read-only` 模式下尝试执行写工具 | 额外提供 `to_read_only_blocked_dto(tool_name: str) -> ReadOnlyBlockedDTO`（同时保留 `to_tool_error_dto`） |
| **`SnapshotError`** | `Civ5McpError` | `"SNAPSHOT_INVALID"` | 快照文件不存在、JSON 损坏、路径越界逃逸或 Schema 校验失败 | 继承 `to_tool_error_dto` |

* **构造签名约定**：
  * `Civ5McpError.__init__(self, code: str, message: str, details: Mapping[str, Any] | None = None) -> None`
  * 各子类（`ConfigValidationError`、`BridgeConnectionError`、`BridgeTimeoutError`、`ReadOnlyViolationError`、`SnapshotError`）提供便捷构造 `def __init__(self, message: str, *, details: Mapping[str, Any] | None = None, code: str = DEFAULT_CODE) -> None`，既支持 `ConfigValidationError("msg")` 简洁调用，也允许按需透传细分 `code` 与 `details`；
  * `LuaRpcError.__init__(self, message: str, *, code: str = "LUA_RPC_ERROR", details: Mapping[str, Any] | None = None) -> None`，支持透传模块 1 返回的具体错误码（如 `AI_TURN_LOCKED`、`INVALID_PARAMS`）。

### 4.2 集中配置层契约（`src/civ5_agent_console/mcp_server/config.py`）

严格对齐《模块2设计说明.md》§4.1、《模块2内部接口设计.md》§2.1 及决策 **D-02**：

#### 4.2.1 公开函数与方法签名
* `resolve_repo_root() -> Path`：基于 `config.py` 向上定位 `Civ5AgentBridge` 仓库根目录（验证存在 `pyproject.toml` 或 `src/civ5_agent_console`）。
* `resolve_default_live_db_path() -> Path`：
  1. 优先从 `resolve_repo_root().parent` 定位 `<Civ5用户目录>/ModUserData/Civ5AgentBridge-1.db`（检测父目录名是否为 `Sid Meier's Civilization 5` 或其下存在 `ModUserData` 目录）；
  2. 若仓库位于非标准目录，回退至 `Path.home() / "Documents" / "My Games" / "Sid Meier's Civilization 5" / "ModUserData" / "Civ5AgentBridge-1.db"`。
* `resolve_default_snapshots_dir() -> Path`：返回 `resolve_repo_root() / "data" / "snapshots"`。
* `resolve_default_mock_snapshot_path(snapshots_dir: Path | None = None) -> Path`：返回 `(snapshots_dir or resolve_default_snapshots_dir()) / "default_turn45_ambush.json"`；若该文件不存在且 `tests/exp05/snapshots/turn45_ambush_snapshot.json` 存在，则在配置默认推导阶段仍以 `default_turn45_ambush.json` 为主路径（或提供辅助回退路径常量，确保在 `default_turn45_ambush.json` 落盘后默认始终命中正式快照）。
* `McpServerConfig(BaseModel)`（`model_config = ConfigDict(frozen=True, extra="forbid")`）：
  * 类方法 `McpServerConfig.from_env_and_args(cli_overrides: Mapping[str, Any] | None = None, env: Mapping[str, str] | None = None) -> McpServerConfig`

#### 4.2.2 全量 15 项配置字段、环境变量、钳制与校验规则表（D-02）

| 字段名 | 对应环境变量 | 类型 | 默认值 | CLI 覆盖键名 | 边界处理策略（严格落实 D-02） |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `runtime_mode` | `CIV5_BRIDGE_MODE` | `RuntimeMode` (`"MOCK" \| "LIVE"`) | `"MOCK"`（见下节判定优先级） | `runtime_mode` | 大小写不敏感规范化；非 `"MOCK"`/`"LIVE"` 抛 `ConfigValidationError` |
| `live_db_path` | `CIV5_LIVE_DB` | `Path` | `resolve_default_live_db_path()` | `live_db` / `live_db_path` | 空字符串视作未设置（若显式传入纯空白 CLI 值抛错） |
| `mock_snapshot_path` | `CIV5_MOCK_SNAPSHOT` | `Path` | `<snapshots_dir>/default_turn45_ambush.json` | `mock_snapshot` / `mock_snapshot_path` | 支持相对路径或绝对路径，统一转为 `Path` |
| `snapshots_dir` | `CIV5_SNAPSHOTS_DIR` | `Path` | `resolve_default_snapshots_dir()` | `snapshots_dir` | 转为 `Path`；影响未显式指定时的默认 `mock_snapshot_path` 推导 |
| `read_only` | `CIV5_READ_ONLY` | `bool` | `False` | `read_only` | 环境变量仅接受 `"1","true","yes","on"` / `"0","false","no","off"`（大小写不敏感）；其余抛 `ConfigValidationError` |
| `confirm_token_ttl_sec` | `CIV5_CONFIRM_TTL_SEC` | `float` | `60.0` | `confirm_ttl` / `confirm_token_ttl_sec` | **静默钳制至 `[5.0, 600.0]`**（不可解析为数字或 NaN/Inf 抛 `ConfigValidationError`） |
| `rpc_timeout_sec` | `CIV5_RPC_TIMEOUT` | `float` | `12.0` | `rpc_timeout` / `rpc_timeout_sec` | **静默钳制至 `[1.0, 120.0]`**（不可解析或 NaN/Inf 抛 `ConfigValidationError`） |
| `rpc_poll_interval_sec` | `CIV5_RPC_POLL_INTERVAL` | `float` | `0.025` | `rpc_poll_interval` / `rpc_poll_interval_sec` | **严格校验**：必须满足 `0.001 <= v <= 5.0`，越界抛 `ConfigValidationError` |
| `chunk_size_bytes` | `CIV5_CHUNK_SIZE_BYTES` | `int` | `3000` | `chunk_size_bytes` | **静默钳制至 `>= 4`**（小于 `4` 钳制为 `4`；不可解析为整数抛 `ConfigValidationError`） |
| `sqlite_busy_retries` | `CIV5_SQLITE_BUSY_RETRIES` | `int` | `20` | `sqlite_busy_retries` | **严格校验**：必须满足 `0 <= v <= 200`，越界抛 `ConfigValidationError` |
| `end_turn_skip_retry_delay_sec` | `CIV5_END_TURN_RETRY_DELAY` | `float` | `0.20` | `end_turn_skip_retry_delay_sec` | **严格校验**：必须满足 `0.0 <= v <= 10.0`，越界抛 `ConfigValidationError` |
| `transport` | `CIV5_MCP_TRANSPORT` | `Literal["stdio", "streamable-http"]` | `"stdio"` | `transport` | 大小写不敏感规范化；非法值抛 `ConfigValidationError` |
| `host` | `CIV5_MCP_HOST` | `str` | `"127.0.0.1"` | `host` | 去除首尾空白；非空字符串，空串抛 `ConfigValidationError` |
| `port` | `CIV5_MCP_PORT` | `int` | `8765` | `port` | **严格校验**：必须满足 `1 <= v <= 65535`，越界抛 `ConfigValidationError` |
| `log_level` | `CIV5_LOG_LEVEL` | `Literal["DEBUG", "INFO", "WARNING", "ERROR"]` | `"WARNING"` | `log_level` | 大写规范化；非四者之一抛 `ConfigValidationError` |

#### 4.2.3 互斥参数拦截与 `runtime_mode` 判定顺序
1. **互斥拦截**：若 `cli_overrides` 同时提供了非空的 `mock_snapshot`（或 `mock_snapshot_path`）与 `live_db`（或 `live_db_path`），**立即抛出 `ConfigValidationError`**（`details` 记录冲突键名）；
2. **模式判定优先级**（由高到低）：
   1. CLI 显式指定 `live_db` / `live_db_path` $\rightarrow$ `"LIVE"`（若同时 CLI 显式传 `runtime_mode="MOCK"` 则判冲突抛 `ConfigValidationError`）；
   2. CLI 显式指定 `mock_snapshot` / `mock_snapshot_path` $\rightarrow$ `"MOCK"`（若同时 CLI 显式传 `runtime_mode="LIVE"` 则判冲突抛 `ConfigValidationError`）；
   3. CLI 显式指定 `runtime_mode` $\rightarrow$ 取其规范化值；
   4. 环境变量 `CIV5_BRIDGE_MODE` 非空 $\rightarrow$ 取其规范化值；
   5. 仅配置环境变量 `CIV5_LIVE_DB` 且未配置 `CIV5_MOCK_SNAPSHOT` $\rightarrow$ `"LIVE"`；
   6. 其余情况默认 $\rightarrow$ `"MOCK"`。
3. **优先级总则**：所有参数均严格遵循 `CLI（显式非 None 值） > 环境变量（非空字符串） > 默认值`。

### 4.3 默认离线示例快照规范（`data/snapshots/default_turn45_ambush.json`）

严格对齐决策 **D-01** 与 `schemas/bridge.py` 中 `SnapshotV2Document` 契约：
* **基础元信息**：
  * `schema_version`: `"civ5_snapshot_v2"`
  * `scenario_id`: `"DEFAULT_TURN45_NORTH_RIVER_AMBUSH"`
  * `recorded_from_mode`: `"MOCK"`
  * `recorded_at`: `"2026-11-29T00:00:00Z"`
  * `sight_radius`: `2`
* **战场真值（100% 继承 EXP-05）**：
  * `prev_handoff`、`initial_overview`（第 45 回合中国、3 支己方单位 101/102/103、1 支可见蛮族弓手 `63:501`、北京 `city_id=1`；增补 `active_player_id=0` 与北京 `can_range_strike=True` 及内政摘要 `end_turn_status`）；
  * `map_tiles`（完整保留原 EXP-05 网格地形与 `initially_revealed` 标记）；
  * `hidden_fog_enemies`（完整保留 3 支未揭盲匈奴军团，**严禁泄露至 `initial_overview.visible_enemies`**）。
* **完整内政与系统深度段（支撑 M2-S3 全 18 Tools 开箱即用）**：
  * `economy`：`EconomyDTO`（与 `initial_overview.yields` 数值一致：金币 `265`、回合金 `15`、科研 `42`、文化 `18`、信仰 `6`、总信仰 `95`、快乐度 `7`、马 `4`/铁 `2`、奢侈品如丝绸/香料）；
  * `city_details`：`{1: CityDetailDTO}`（北京完整 9 段：基础信息、产出、当前生产复合弓剩 2 回合、已建建筑如宫殿/粮仓/纪念碑、可购建筑如图书馆/城墙、可购单位如弓箭手/工人、可购地块 2~3 格）；
  * `research_options`：`ResearchOptionsDTO`（当前研发如 `TECH_CONSTRUCTION`、2~3 个可选科技、已研科技列表）；
  * `policy_options`：`PolicyOptionsDTO`（文化值、下个政策花费、传统/自主分支、`unlockable_branches` 使用 `UnlockableBranchDTO` 对象模型、可采纳政策列表）；
  * `unit_promotions`：`{101: ..., 102: ..., 103: ...}`（3 支单位晋升态，含至少 1 支 `is_promotion_ready=True` 且含 `PROMOTION_INSTA_HEAL` 与 1~2 项常规晋升选项，供测试 `promote_unit`；`earned_promotions` 使用 `EarnedPromotionDTO` 对象模型）；
  * `end_turn_status`：`EndTurnStatusDTO`（`is_turn_active=True`、`can_end_turn_now=False`、`blocking_type_name="ENDTURN_BLOCKING_UNITS"`、`blocking_unit_id=101`）；
  * `war_teams`：包含蛮族阵营（如 `[63]`），与匈奴保持中立/未交战或可演示外交宣战。

### 4.4 `M2S1B` 内部单向依赖拓扑图

```mermaid
flowchart TD
    Schemas["civ5_agent_console.schemas<br/>(M2S1A 已封版: RuntimeMode / ToolErrorDTO /<br/>ReadOnlyBlockedDTO / SnapshotV2Document)"]
    Errors["mcp_server/errors.py<br/>(Civ5McpError + 6 子类 + to_*_dto)"]
    Config["mcp_server/config.py<br/>(McpServerConfig + 动态路径推导 + 钳制/校验)"]
    Init["mcp_server/__init__.py<br/>(轻量公共符号重导出)"]
    Snapshot["data/snapshots/<br/>default_turn45_ambush.json<br/>(完整 civ5_snapshot_v2)"]

    Schemas --> Errors
    Schemas --> Config
    Errors --> Config
    Errors --> Init
    Config --> Init
    Schemas -.校验.-> Snapshot
    Config -.默认路径指向.-> Snapshot
```

---

## 五、 多会话工作包拆分与依赖顺序（`WP1` ~ `WP4`）

为保证每步均可独立验证并留有清晰交接点，将 M2S1B 划分为 **4 个串行工作包**：

```mermaid
flowchart LR
    WP1["WP1<br/>errors.py + __init__.py +<br/>pyproject 警告清理 + 测试运行器"] --> WP2["WP2<br/>config.py + 优先级/钳制/校验全量单测"]
    WP2 --> WP3["WP3<br/>default_turn45_ambush.json (v2) +<br/>强校验与配置对齐测试"]
    WP3 --> WP4["WP4<br/>全量回归 + AST 审计 +<br/>M2S1B 工作总结报告"]
```

| 工作包 | 核心目标 | 涉及文件 | 独立完成标准（Done Criteria） | 建议会话数 |
| :---: | :--- | :--- | :--- | :---: |
| **WP1** | **异常基座、包初始化、`pyproject.toml` 警告清理与测试运行器** | 修改 `pyproject.toml`（仅增 1 行）<br>新建 `src/civ5_agent_console/mcp_server/errors.py`<br>新建 `src/civ5_agent_console/mcp_server/__init__.py`<br>新建 `tests/run_m2s1b_tests.py`<br>新建 `tests/m2/test_config_and_errors.py`（异常与 AST 审计首批用例） | 1. 完成 `Civ5McpError` 与 6 个子类及 `to_tool_error_dto` / `to_read_only_blocked_dto`；<br>2. `pyproject.toml` 补齐 `asyncio_default_fixture_loop_scope = "function"`，`pytest` 运行零 `PytestDeprecationWarning`；<br>3. `python Civ5AgentBridge/tests/run_m2s1b_tests.py` 退出码 `0` 通过（阶段 1 AST 零 `print()` / 零非法依赖审计 + 阶段 2 异常单测全绿）。 | 1 会话 |
| **WP2** | **集中配置层 `McpServerConfig` 与全量配置单测** | 新建 `src/civ5_agent_console/mcp_server/config.py`<br>更新 `src/civ5_agent_console/mcp_server/__init__.py`<br>扩充 `tests/m2/test_config_and_errors.py` | 1. 完成 `McpServerConfig`（`frozen=True`、`from_env_and_args`）、`resolve_repo_root`、`resolve_default_live_db_path`、`resolve_default_snapshots_dir`；<br>2. 单测 100% 覆盖 `CLI > Env > Default` 优先级、`--mock-snapshot` 与 `--live-db` 互斥冲突拦截、6 级 `runtime_mode` 判定顺序、动态路径推导与非标准目录回退、3 项阈值钳制与其余非钳制项严格抛 `ConfigValidationError`、冻结不可变性；<br>3. `run_m2s1b_tests.py` 退出码 `0` 全绿。 | 1 会话 |
| **WP3** | **默认离线示例快照 `default_turn45_ambush.json` 与端到端校验** | 新建 `data/snapshots/default_turn45_ambush.json`<br>更新 `tests/run_m2s1b_tests.py`（阶段 1 激活默认快照强校验）<br>扩充 `tests/m2/test_config_and_errors.py` | 1. 交付完整 `civ5_snapshot_v2` 默认快照（保留 EXP-05 战场/迷雾真值并补齐全部内政深度段）；<br>2. 单测验证默认 `McpServerConfig().mock_snapshot_path` 精确指向该文件且存在、经 `SnapshotV2Document.model_validate_json()` 强校验与 JSON 往返无损、迷雾 0 泄露（`hidden_fog_enemies` 与 `visible_enemies` 零交集）、`economy` 与 `initial_overview.yields` 数值一致；<br>3. `run_m2s1b_tests.py` 退出码 `0` 全绿。 | 1 会话 |
| **WP4** | **全量回归验收、隔离核验与工作总结报告** | 新建 `docs/M2/M2S1B/M2S1B工作总结报告.md`<br>更新 `docs/M2/M2S1B/M2S1B工作进度.md` | 1. 复跑 `python Civ5AgentBridge/tests/run_m2s1b_tests.py` 与 `python Civ5AgentBridge/tests/run_m2s1a_tests.py` 均退出码 `0` 全绿且零 `PytestDeprecationWarning`；<br>2. `git status` 确认严格遵守文件白名单，上位三文档、`docs/M1/`、`mod/` 与 `schemas/*` 零修改；<br>3. 产出《M2S1B工作总结报告.md》汇总 `B-01` ~ `B-08` 验收证据与 `M2S1B-SYNC-*` 台账闭环交付。 | 1 会话 |

---

## 六、 验收标准清单（`B-01` ~ `B-08`）与风险防护

### 6.1 验收标准矩阵

| 验收项 | 验收内容 | 判定标准 | 验证手段 |
| :---: | :--- | :--- | :--- |
| **B-01** | 零 `print()` 与单向依赖 AST 审计 | AST 静态扫描 `mcp_server/{__init__,config,errors}.py` 零 `print()`、零 `sys.stdout` 写入，且严禁导入 `mcp`/`sqlite3`/`asyncio`/`httpx`/`anyio` 或未实现子模块；`civ5_agent_console/__init__.py` 零改动。 | `run_m2s1b_tests.py` 阶段 1 + `test_config_and_errors.py` |
| **B-02** | 分层异常体系与 DTO 结构化转换 | `Civ5McpError` 与 6 个子类错误码 100% 对齐《模块2内部接口设计.md》§2.2；`to_tool_error_dto` 输出合法 `ToolErrorDTO`、`ReadOnlyViolationError.to_read_only_blocked_dto` 输出合法 `ReadOnlyBlockedDTO`、`details` 拷贝隔离无共享可变字典隐患。 | 异常专项单测 |
| **B-03** | `CLI > Env > Default` 与互斥冲突拦截 | 全部 15 个配置项均验证三层覆盖优先级；CLI 同时传 `mock_snapshot` 与 `live_db`、或 CLI 显式模式与路径矛盾时稳定抛出 `ConfigValidationError`；6 级 `runtime_mode` 判定顺序 100% 准确。 | 配置优先级与冲突专项单测 |
| **B-04** | 动态路径推导与去硬编码 | 默认 `live_db_path` 在标准目录动态推导指向 `<Civ5用户目录>/ModUserData/Civ5AgentBridge-1.db`（零硬编码用户名）；模拟非标准目录时正确回退至 `Path.home() / "Documents" / ...`；默认 `mock_snapshot_path` 指向存在的 `data/snapshots/default_turn45_ambush.json`。 | 路径推导与 monkeypatch 回退单测 |
| **B-05** | 严格区分“3 项钳制”与“其余越界报错”（D-02） | `confirm_token_ttl_sec`（`[5.0, 600.0]`）、`rpc_timeout_sec`（`[1.0, 120.0]`）、`chunk_size_bytes`（`>= 4`）越界时静默钳制；`rpc_poll_interval_sec`、`sqlite_busy_retries`、`end_turn_skip_retry_delay_sec`、`port`、非法布尔/枚举/不可解析数字一律抛 `ConfigValidationError`；模型 `frozen=True` 禁止属性篡改。 | 边界钳制与负向校验单测 |
| **B-06** | 默认示例快照 `civ5_snapshot_v2` 完整性与迷雾合规 | `data/snapshots/default_turn45_ambush.json` 通过 `SnapshotV2Document` 强校验且 JSON 往返无损；内政 7 大深度段完整填充；`hidden_fog_enemies` 与 `initial_overview.visible_enemies` 零交集（`M2-R02`）。 | `run_m2s1b_tests.py` 阶段 1 + 快照校验单测 |
| **B-07** | 无警告回归与 M2S1A 零破坏 | `run_m2s1b_tests.py` 与 `run_m2s1a_tests.py` 均退出码 `0` 全绿，且 `pytest` 输出零 `PytestDeprecationWarning`。 | 双回归脚本实测 |
| **B-08** | 隔离纪律与总结交付 | `git status` 仅包含白名单文件；上位 M2 三文档、`docs/M1/`、`mod/`、`schemas/*` 零改动；完成《M2S1B工作总结报告.md》与进度闭环。 | `git status` + 文档审阅 |

### 6.2 已知风险与防护措施

1. **环境变量空串与布尔字符串歧义风险**：Windows PowerShell/Shell 常出现 `CIV5_LIVE_DB=""` 或 `CIV5_READ_ONLY="True"` / `"yes"`；`config.py` 必须显式区分“未设置或空串（忽略回退下一层）”与“非空非法布尔值（抛 `ConfigValidationError`）”。
2. **默认快照中字典整型键 JSON 序列化细节**：`SnapshotV2Document` 中 `city_details: dict[int, CityDetailDTO]` 与 `unit_promotions: dict[int, UnitPromotionsDTO]` 在 JSON 文件中键为字符串（如 `"1"`、`"101"`），Pydantic v2 会自动强转为 `int`；WP3 需在单测中显式验证 `model_validate_json` 后的键类型为 `int` 且可通过 `doc.city_details[1]`、`doc.unit_promotions[101]` 访问。
3. **跨会话上下文漂移风险**：每完成一个 WP 立即更新《M2S1B工作进度.md》的状态表、实测摘要与下一会话接力提示。

---

## 七、 多会话接力执行规程

1. **新会话启动必读顺序**：
   1. `Civ5AgentBridge/docs/M2/M2S1B/M2S1B工作进度.md`（定位当前待执行 WP、已确认决策 `D-01`~`D-04` 与上一会话交接事项）；
   2. `Civ5AgentBridge/docs/M2/M2S1B/M2S1B工作计划.md`（本文档，核对当前 WP 的文件清单、接口契约与完成标准）；
   3. 按需只读查阅 `Civ5AgentBridge/docs/M2/模块2内部接口设计.md` §二、`src/civ5_agent_console/schemas/` 或 `tests/exp05/snapshots/turn45_ambush_snapshot.json`。
2. **会话结束必做动作**：
   1. 运行 `python Civ5AgentBridge/tests/run_m2s1b_tests.py` 并记录通过/失败/跳过数及零警告状态；
   2. 核对 `git -C Civ5AgentBridge status --short`，确认未触碰禁止清单中的任何文件；
   3. 更新 `Civ5AgentBridge/docs/M2/M2S1B/M2S1B工作进度.md` 中的进度表、台账与交接日志。

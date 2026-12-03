# `M2V2-WPD` 实施与验收报告

> **工作包**：`M2V2-WPD` — 主外交、双边交易、AI 外交弹窗唤醒与城邦外交（+7 MCP Tools，累计 45 Tools）  
> **完成日期**：2026-12-03  
> **基准总纲**：[M2_V2整改与能力补齐总纲.md](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/docs/M2/M2_V2整改与能力补齐总纲.md)

---

## 一、 交付物清单与源码对齐要点

### 1. 共享纯 DTO 契约层（`schemas/`）
* **新增** [diplomacy.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/diplomacy.py)：定义 6 个强类型枚举与 23 个 Pydantic v2 DTO（合计 29 个公开导出符号），100% 对齐模块 1 [CAB_Collector_Diplo.lua](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/mod/Lua/CAB_Collector_Diplo.lua) 与 [CAB_Executor_Diplo.lua](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/mod/Lua/CAB_Executor_Diplo.lua)：
  * `DealSpecDTO` / `DealItemSpecDTO` 严格对齐 Lua `populateDealFromSpec` 的 `{from_us: [...], from_them: [...]}` 条目数组结构，覆盖 11 类原生交易项与常见别名，前置拦截非法报价单；
* **修改** [bridge.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/bridge.py)：`NextTurnSyncResultDTO.pending_diplo_prompt` 升级为 `PendingDiploPromptDTO | dict[str, Any] | None = None`；
* **修改** [__init__.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/__init__.py)：累计导出 **175 个公开符号**（100% 向下兼容 V1 与 M3 基线）。

### 2. 归一化层与离线同构沙盘层
* **修改** [normalizer.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/normalizer.py)：新增 7 项 `DEV-05` 不可变归一化方法（自动处理 Lua 5.1 空表 `{}` $\rightarrow$ `[]` 与 `nil` 省略键补齐）；
* **新增** [_mock_v2_diplo.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_mock_v2_diplo.py) 与 **修改** [mock_sandbox.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/mock_sandbox.py)：
  * 实现未遇主要文明/未遇城邦迷雾零泄露、未遇主要文明盟友强制脱敏（`ally_is_unmet=True`, `ally_name="UNMET"`）、未探索首都坐标置 `None`；
  * 实现双边交易询价/成交/议和、10 类主动外交动作、AI 弹窗应答、10 类城邦操作以及 `v2_extensions["diplomacy"]` 快照无损往返；
  * 升级 `OfflineCiv5Sandbox.wait_for_next_turn(interrupt_on_diplo_prompt=True)` 支持挂起 AI 弹窗即时中断返回。

### 3. 双模运行时、`wait_for_next_turn` 升级与 MCP 工具注册层
* **新增** [_runtime_v2_diplo.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_runtime_v2_diplo.py) 与 **修改** [runtime.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/runtime.py)：
  * 实现 7 项接口严格前置校验、`--read-only` 一级拦截（含 `evaluate_only=True` 与 `respond_to_diplo_prompt`）、高危写动作两步 `confirm_token` 守卫（正式成交、`DECLARE_WAR`/`DENOUNCE`/`DEMAND`、`ACCEPT_DEAL`/`COUNTER_DEAL`、城邦送金/送兵/勒索/买断）；
  * 精确对齐 Lua 键名：`execute_diplomacy_action` 扁平展开 `extra_params`、`respond_to_diplo_prompt` 将 `response_index` 映射为 `button_id` 且绝不基于 `is_turn_active == False` 拦截、`execute_city_state_action` 补齐 `disable` 可选参数；
  * 升级 `wait_for_next_turn(timeout_sec=60.0, after_turn_seq=None, interrupt_on_diplo_prompt=True)`：在 `LIVE` 模式下无锁按 `config.diplo_prompt_poll_interval_sec` 节流探测 `get_pending_diplo_prompt`，遇 AI 主动外交弹窗即刻唤醒返回 `interrupted_by_diplo_prompt=True`，彻底根除总纲 §1.1 缺陷 3。
* **新增** [_tools_v2_diplo.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_tools_v2_diplo.py) 与 **修改** [server.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/server.py)：
  * 注册 7 个清晰具名外交/城邦标准 MCP Tools（累计 **45 Tools**，永久零 Oracle 暴露），并同步为 `wait_for_next_turn` 工具透传 `interrupt_on_diplo_prompt=True`。

---

## 二、 自动化验收结果

| 验收套件 | 命令 | 结果 | 关键指标 |
| :--- | :--- | :---: | :--- |
| WP0 ~ WPD 专项回归 | `.venv/Scripts/python.exe -m pytest tests/m2/test_m2v2_wp{0,a,b,c,d}_*.py -v` | ✅ 通过 | `27 passed`（含双进程 AI 弹窗唤醒 $\rightarrow$ 应答 $\rightarrow$ 跨回合全闭环） |
| 模块 2 总验收与 AST 审计 | `.venv/Scripts/python.exe tests/run_m2_tests.py` | ✅ 通过 | 5/5 子进程 + 9/9 AST 与 `45/45` 工具契约（零 Oracle、零 `print`/`stdout`）+ 12/12 双传输与 CLI E2E |
| 模块 3 零破坏回归 | `.venv/Scripts/python.exe tests/run_m3_tests.py` | ✅ 通过 | 4/4 子进程 + 4/4 静态审计与轻量导入 + 15/15 单测全绿 |

---

## 三、 下一步交接入口

* 下一工作包：**`M2V2-WPE`**（BNW 特色世界系统：商路、间谍政变、世界议会、文化巨作与 F9 胜利统计，+9 MCP Tools，累计达到完整态 54 Tools）。

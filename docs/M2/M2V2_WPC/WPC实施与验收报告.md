# `M2V2-WPC` 实施与验收报告：宗教全系统、意识形态与非议会类硬阻塞闭环（+8 MCP Tools）

> **工作包编号**：`M2V2-WPC`（P0）
> **完成日期**：2026-12-03
> **上位基准**：[M2_V2整改与能力补齐总纲.md](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/docs/M2/M2_V2整改与能力补齐总纲.md)
> **模块 1 对齐源码**：`CAB_Collector_Domestic.lua`（L540-L1546）、`CAB_Executor_Domestic.lua`（L500-L1581）、`CAB_Dispatcher.lua`（L1474-L1688）

---

## 一、 交付成果总览

本工作包在严格保持模块 1（`mod/`）与模块 3（`llm_gateway/`）零改动、严守五大子模块单向依赖与横向拆分红线的前提下，完整交付模块 1 `WP-C` 全部 **8 项宗教、意识形态、三类伟人与考古发掘 IPC** 的双模（`LIVE` + `MOCK`）支持与标准 MCP Tools 暴露（累计 **38 个标准 MCP Tools**，永久零暴露 Oracle）：

| 层次 | 改动文件 | 核心内容 |
| :--- | :--- | :--- |
| **共享契约层** | [domestic.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/domestic.py) `[NEW]`<br>[__init__.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/schemas/__init__.py) `[MODIFY]` | 新增 6 个 `Literal` 枚举 + 24 个强类型 Pydantic v2 DTO；`schemas.__all__` 累计导出 146 个符号（100% 兼容前序 116 符号） |
| **载荷归一化层** | [normalizer.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/normalizer.py) `[MODIFY]` | 新增 8 项 `DEV-05` 不可变递归归一化方法，完整处理 Lua `{}` $\leftrightarrow$ `[]`、`nil` 省略键及 `applied=False`/`timed_out=True` 业务态保真 |
| **同构 MOCK 沙盘** | [_mock_v2_domestic.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_mock_v2_domestic.py) `[NEW]`<br>[mock_sandbox.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/mock_sandbox.py) `[MODIFY]` | 实现 8 项宗教/意识形态/伟人/考古同步内存状态机（未遇文明迷雾匿名化、万神殿/创教/强教/改革、自动信仰购买偏好、意识形态首立与革命、三类伟人生成单位、考古 1..5 抉择、`v2_extensions["domestic"]` 快照往返及 `get_end_turn_status` 解阻联动） |
| **双模运行时层** | [_runtime_v2_domestic.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_runtime_v2_domestic.py) `[NEW]`<br>[runtime.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/runtime.py) `[MODIFY]` | 严格前置参数校验、自动兼容自动信仰购买偏好简写与引擎全称、`--read-only` 一级拦截以及 `choose_ideology(is_revolution=True)` 的 `IDEOLOGY_REVOLUTION` 两步 `confirm_token` 守卫（含公众舆论与无政府代价预览） |
| **MCP 工具层** | [_tools_v2_domestic.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/_tools_v2_domestic.py) `[NEW]`<br>[server.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/src/civ5_agent_console/mcp_server/server.py) `[MODIFY]` | 注册 8 个清晰具名标准 MCP Tools（累计 38 Tools），零 Oracle 引用 |
| **双进程测试与契约** | [simulated_lua_worker.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/simulated_lua_worker.py) `[MODIFY]`<br>[test_m2v2_wpc_domestic.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/test_m2v2_wpc_domestic.py) `[NEW]`<br>[test_mcp_server_e2e.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/m2/test_mcp_server_e2e.py) `[MODIFY]`<br>[run_m2_tests.py](file:///c:/Users/Chen/Documents/My%20Games/Sid%20Meier's%20Civilization%205/Civ5AgentBridge/tests/run_m2_tests.py) `[MODIFY]` | 扩展模拟 Lua 工人（+2 项 AI 回合只读白名单 + 8 项 WP-C IPC）、新增 WPC 全维度验收测试并更新 38 工具契约审计 |

---

## 二、 与模块 1 真实源码对齐记录

1. **`found_or_enhance_religion`**：严格对齐 `CAB_Executor_Domestic.lua:L747-L931`，采用 M1 真实具名参数 `mode`、`religion`、`custom_name`、`pantheon_belief`（未创万神殿时必填）、`founder_belief`、`follower_belief`、`bonus_belief`（拜占庭 UA 必填）、`enhancer_belief`、`reformation_belief` 及可选 `city_x`/`city_y`（移除了草案中 Lua 不识别的 `follower_belief_2` 与 `belief1..4`）。
2. **`choose_ideology`**：`is_revolution=False` 时强制校验 `ideology` 非空并直通解阻；`is_revolution=True` 时预检 `get_ideology_and_special_choices` 拼接革命代价预览（当前/首选意识形态、无政府回合数、损失信条数、公众舆论不满度），走 `IDEOLOGY_REVOLUTION` 两步 `confirm_token` 确认。
3. **战争迷雾零泄露（`M2-R02`）**：`WorldReligionDTO` 对未遇文明匿名化（`founder_id=-1`、`founder_name="Unknown"`、`holy_city_x/y=None`），`CityReligionDTO` 仅导出己方城市与视野可见他国城市，`AvailableIdeologyDTO.adopted_by_met_players` 仅包含已遇文明 ID。

---

## 三、 自动化验证结果

| 验证套件 | 命令 | 结果 |
| :--- | :--- | :--- |
| **WP0 + WPA + WPB + WPC 专项测试集** | `pytest tests/m2/test_m2v2_wpc_domestic.py tests/m2/test_m2v2_wpb_city_gov.py tests/m2/test_m2v2_wpa_world_unit.py tests/m2/test_m2v2_wp0_foundation.py -v` | ✅ **22 passed**（7.25s） |
| **模块 2 全量三阶段总回归** | `python Civ5AgentBridge/tests/run_m2_tests.py` | ✅ **阶段 1：5/5 子进程全绿；阶段 2：9/9 AST 与 38/38 工具契约（零 Oracle 暴露）全绿；阶段 3：12/12 E2E 全绿** |
| **模块 3 共享契约回归** | `python Civ5AgentBridge/tests/run_m3_tests.py` | ✅ **全阶段通过（exit=0）** |

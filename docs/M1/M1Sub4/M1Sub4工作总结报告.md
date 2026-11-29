# M1Sub4（外部交互子模块 `CAB_ExternalIO` + `CAB_Json` 与最终壳层合龙）工作总结报告

> [!IMPORTANT]
> 本报告为 **模块 1：游戏端纯 Lua 桥接 Mod（`Civ5AgentBridge`）** 下属 **子模块 4：外部交互子模块（`CAB_ExternalIO` + `CAB_Json`）** 及 **模块 1 最终壳层合龙（`Civ5AgentBridgeUI.lua` 精简重构、`Civ5AgentBridge.modinfo` 正式装配、`Civ5AgentBridgeCore.lua` 退役收口与正式部署态真机全链路验收）** 的正式结项验收报告，供模块 1（M1）上级评审开展子模块验收、上位文档统一回写以及后续 `M1-S6`（模块 1 全量总验收与顶层《02》《03》文档回写）衔接使用。
>
> **隔离红线与部署态声明（`D-01` / `D-06` / `A-09` / `A-10`）**：
> 1. 在 M1Sub4 规划、编码、四套件离线回归与正式部署态真机全链路实证全过程中，**未对 `docs/M1/` 下三份上位设计文档（`模块设计说明.md`、`模块内部接口设计.md`、`模块设计进度.md`）、顶层《01》《02》《03》设计文档、已结项的 `docs/M1/M1Sub1~3/*`、已验收的核心业务源码（`CAB_Config.lua`、`CAB_InfoCollector.lua`、`CAB_TaskExecutor.lua`、`CAB_Dispatcher.lua`）、前序三套测试（`tests/run_m1sub1~3_tests.py`、`tests/m1sub1~3/*`）、既有 UI/Loader XML 与部署脚本（`Civ5AgentBridgeUI.xml`、`Civ5AgentBridgeLoader.lua/.xml`、`scripts/deploy_mod.ps1`）以及历史实验目录（`tests/exp05~07/*`）做任何修改**；
> 2. WP4 真机验收**零临时垫片、零修改 `mod/`**，直接在正式部署的 `MODS/Civ5AgentBridge/` 上跑通全部 **26 项实机用例（覆盖全部 20 项 SQLite IPC 方法）**，验收通过后按 `D-06` **完整保留正式部署态不回滚**；
> 3. 全部需同步回写上位文档的事项统一汇总于本报告第六章（`SYNC-M4-01` ~ `SYNC-M4-03`），供上级评审确认后统一落盘。

---

## 一、 子模块建设总览与验收结论

### 1.1 子模块职责定位与建设范围

`M1Sub4` 承担 **模块 1 的通信防腐层收口与最终五层模块化壳层合龙**，运行于原生《文明5：美丽新世界（BNW v1.0.3.279）》客户端的 Lua 5.1 UI 沙箱内：
1. **JSON 底座生产加固（`mod/Lua/Civ5AgentBridgeJson.lua`）**：100% 保留旧全局符号（`CAB_JsonEncode`、`CAB_JsonDecode`、`CAB_JSON_NULL`）向下兼容，新增统一命名空间 `CAB_Json = { Encode, Decode, NULL }`，落地 4 项生产边界防护（尾随垃圾拦截、严格 `\uXXXX` 与 UTF-16 代理对转 4 字节 UTF-8、`Encode` 循环引用与深度 `64` 防爆栈、非法字面量与未转义控制字符拦截）；
2. **外部交互防腐层（`mod/Lua/CAB_ExternalIO.lua`）**：作为模块 1 **唯一持有 `Modding.OpenUserData` SQLite 句柄**的通信层，精确导出 8 项公开接口（`X1`~`X8`），落地 UTF-8 首字节边界对齐 3KB 分片（含向前推进防死循环守卫）、原子发布屏障严格写序、单调水位线防重放与严格非空 `rpc_session_id` 会话重置、全链路 `pcall` 异常隔离与纯只读诊断快照；
3. **最终壳层合龙与旧单体退役**：精简重构 `mod/Lua/Civ5AgentBridgeUI.lua` 为纯事件转发壳层（自底向上守卫式按需加载 6 个 Lua 模块、初始化成功才挂载 4 项宿主回调且防重入、失败降级提示不挂帧循环）；正式更新 `mod/Civ5AgentBridge.modinfo` 为 10 文件全 `import="1"` 正斜杠清单（移除旧单体 `Civ5AgentBridgeCore.lua`）；将 `mod/Lua/Civ5AgentBridgeCore.lua` 替换为纯注释合法 Lua 5.1 退役存根，确保前序全部回归脚本零改动全绿；完成正式镜像部署至 `MODS/Civ5AgentBridge/`。

对照《M1Sub4工作计划.md》，本子模块规划的 **规划阶段（`Plan`）+ 4 个串行工作包（`WP1` ~ `WP4`）** 已全部按期闭环：

| 阶段 / 工作包 | 核心交付目标 | 完成状态 | 完成日期 |
| :---: | :--- | :---: | :---: |
| **Plan** | 前置依赖核查、6 项关键决策（`D-01`~`D-06`）访谈对齐、工作计划与进度看板编制 | ✅ 已完成 | 2026-11-27 |
| **WP1** | 离线跨语言真实 `sqlite3` 测试底座 + `Civ5AgentBridgeJson.lua`（`CAB_Json`）升级加固与专项单测（`T-00`~`T-06`） | ✅ 已完成 | 2026-11-28 |
| **WP2** | `mod/Lua/CAB_ExternalIO.lua` 全量实现（`X1`~`X8`）与跨语言 UTF-8 分片/屏障/会话/异常隔离测试（`T-07`~`T-15`） | ✅ 已完成 | 2026-11-28 |
| **WP3** | 最终壳层合龙（`UI.lua` + `.modinfo` + `Core` 退役存根）、五模块全栈离线联调（`T-16`~`T-22`）、四套件总回归与正式镜像部署 | ✅ 已完成 | 2026-11-28 |
| **WP4** | `tests/m1sub4/live_smoke_client.py` 交付、正式部署态原生 BNW+IGE 26 项全链路真机实证（覆盖全部 20 项 IPC、不回滚）、四套件回归与结项文档闭环 | ✅ 已完成 | 2026-11-28 |

### 1.2 总体自评结论

* **功能与契约完备度**：
  * `CAB_Json` 完整导出 `{ Encode, Decode, NULL }` 并 100% 兼容既有全局符号；`CAB_ExternalIO` 精确导出 `X1`~`X8` 共 8 个公开接口；`Civ5AgentBridgeUI.lua` 零全局变量导出、零直调 SQLite/JSON/游戏写接口；`.modinfo` 精确登记 10 个正式 VFS 文件；
  * 已验收前序业务模块（`CAB_Config`、`CAB_InfoCollector`、`CAB_TaskExecutor`、`CAB_Dispatcher`）**零修改实现无缝五层合龙**。
* **第一层：四套件离线自动化总回归（`Python + lupa.lua51 + 真实 sqlite3`）**：
  * 四套测试套件全部退出码 **`0`**，合计 **`130/130` 桩用例 100% 通过**（`M1Sub1` `40/40` + `M1Sub2` `38/38` + `M1Sub3` `29/29` + `M1Sub4` `23/23`），Lua 5.1 语法与负向自检全绿，`.modinfo` 校验 `10/10` 通过，全部红线违规与未实现桩方法均为 **`0`**。
* **第二层：正式部署态原生 BNW v1.0.3.279（繁体中文 DX11）+ IGE 全链路真机实证**：
  * 零临时垫片直接运行正式部署的 `MODS/Civ5AgentBridge/`，通过 `tests/m1sub4/live_smoke_client.py` 实跑 **P1 ~ P9 共 26 项实机用例（`L-01` ~ `L-26`）：`26/26 PASS / 0 FAIL / 0 SKIP`**；
  * **100% 覆盖模块 1 全部 20 项对外 SQLite IPC 方法**（11 项只读/诊断 + 9 项写动作，全部 8 类异步结算 `0` 超时）；
  * 繁体中文大包 `get_policy_options`（`3,940B / 2` 分片）与 36KB+ 双向大载荷 `test_large_payload`（入站 `5,683B` 含繁/简中文及 4 字节 UTF-8 表情，出站 `36,955B / 13` 分片）在 `text_factory = bytes` 无损拼接与 `text_factory = str` 逐片严格 UTF-8 解码双通道下均达成 **`0` 次 `OperationalError`**；
  * 右上角 `Agent: Turn 0 Synced` 状态栏实机视觉核验清晰正常，人工点击手动同步按钮成功触发 `TURN_SYNCED` 刷新且 **`turn_seq` 严格保持 `1 → 1` 不变（`S-05`）**；
  * 成功实证 `end_turn` `BLOCKED` 保真（`ENDTURN_BLOCKING_PRODUCTION`）→ 纯 RPC 自动补排生产 → 提交下一回合切入 `AI_TURN_LOCKED` → AI 回合门控拦截写/选区接口并放行只读白名单 → 顺利推进 **`Turn 0 → Turn 1`（`turn_seq 1 → 2`）** 自动推送；
  * `Logs/Lua.log` 累计 **761 行**（含 `Civ5AgentBridgeUI initialized (modular 5-layer bridge active)` 及 63 条 `[CAB_*]`/`[Civ5AgentBridge]` 运行日志），**`0` 条语法错误、`0` 条运行时错误、`0` 条堆栈报错、`0` 条 `[ERROR]`**。
* **验收建议**：**`A-01` ~ `A-10` 全部 10 项验收标准均已 100% 达成，申请 M1 上级评审予以正式验收通过，并同步推进 `M1-S6`（模块 1 总验收与顶层《02》《03》文档同步）**。

---

## 二、 永久交付物清单、部署态留存与文件隔离审计

### 2.1 M1Sub4 永久交付与修改文件清单（严格落于 `D-01` 白名单）

| 文件路径（相对 `Civ5AgentBridge/`） | 操作类型 | 所属工作包 | 规模（行数） | 核心交付内容与职责 |
| :--- | :---: | :---: | :---: | :--- |
| `mod/Lua/Civ5AgentBridgeJson.lua` | 升级加固 | WP1 | 520 行 | 新增 `CAB_Json = { Encode, Decode, NULL }`（100% 兼容旧全局函数），落实 D-03 全部 4 项生产边界加固 |
| `mod/Lua/CAB_ExternalIO.lua` | 新建 | WP2 | 779 行 | 唯一持有 `Modding.OpenUserData` 句柄的外部交互防腐层，精确导出 `X1`~`X8` 共 8 个公开接口，落实 `I-01`~`I-06` 红线 |
| `mod/Lua/Civ5AgentBridgeUI.lua` | 精简重构 | WP3 | 145 行 | 纯 UI 壳层与引擎事件挂载点：自底向上守卫式加载 6 模块，初始化成功才挂 4 项回调（`s_HooksRegistered` 防重入），失败降级提示 |
| `mod/Civ5AgentBridge.modinfo` | 正式更新 | WP3 | 43 行 | 登记全部 10 个正式 VFS 文件（全 `import="1"`、正斜杠 `/`、移除 `Core`），保持 UUID、BNW `1.0.3.279` 依赖、`AffectsSavedGames=0` 与空壳 Loader 入口 |
| `mod/Lua/Civ5AgentBridgeCore.lua` | 退役存根 | WP3 | 17 行 | 按 `D-02` 替换为纯注释合法 Lua 5.1 退役说明存根，清除旧单体代码与遗留禁令符号，保障前序回归脚本零改动全绿 |
| `tests/run_m1sub4_tests.py` | 新建 | WP1~WP3 | 717 行 | 四阶段离线自动化验收入口：13 文件 Lua 5.1 编译 + 3 负向自检 + `.modinfo` 10 项校验 + 真实 `sqlite3` 单测（`T-00`~`T-15`）+ 五模块全栈联调（`T-16`~`T-22`） |
| `tests/m1sub4/db_stubs.lua` | 新建 | WP1~WP2 | 534 行 | 对接 Python 真实 `sqlite3` `SimpleValues` 的 `Modding.OpenUserData` 桩、写序审计钩子、故障注入与红线扫描助手 |
| `tests/m1sub4/test_external_io.lua` | 新建 | WP1~WP2 | 1,325 行 | `T-00` ~ `T-15` 共 16 组专项单测，覆盖 `CAB_Json` 加固与 `CAB_ExternalIO` 全量 8 接口/UTF-8 分片/屏障/会话/故障隔离 |
| `tests/m1sub4/fullstack_stubs.lua` | 新建 | WP3 | 539 行 | 只读复用 `tests/m1sub3/engine_stubs.lua` 并叠加真实 `sqlite3` 与 Civ5 UI 宿主桩（`Controls`/`Mouse`/`Events`/`ContextPtr`） |
| `tests/m1sub4/test_fullstack.lua` | 新建 | WP3 | 656 行 | `T-16` ~ `T-22` 共 7 组五模块 + UI 壳层真实 SQLite3 全栈端到端联调用例 |
| `tests/m1sub4/live_smoke_client.py` | 新建 | WP4 | — | 正式部署态真机全链路验收驱动客户端：双通道分片读取（`text_factory=bytes` 无损拼接 + `str` 逐片严检）、`rpc_session_id` 握手重置与 26 项全链路实机用例 |
| `docs/M1/M1Sub4/M1Sub4工作计划.md` | 新建 | Plan | 223 行 | M1Sub4 计划、决策 `D-01`~`D-06`、红线 `I-01`~`I-06`、详设与验收矩阵 |
| `docs/M1/M1Sub4/M1Sub4工作进度.md` | 持续闭环 | Plan~WP4 | — | 跨会话进度看板、决策表、`SYNC-M4-*` 台账与 `Session 0` ~ `Session 4` 完整日志 |
| `docs/M1/M1Sub4/M1Sub4工作总结报告.md` | 新建 | WP4 | 本文档 | M1Sub4 结项验收报告与上位文档回写建议书 |

### 2.2 正式部署态保留与 `D-01` 隔离白名单审计（`A-09` / `A-10`）

1. **正式部署态完整保留（不回滚）**：
   * 经逐文件 SHA256 比对，`Civ5AgentBridge/mod/` 与 `MODS/Civ5AgentBridge/` 全部 **12/12 文件 100% 一致（`mismatch = []`）**；
   * 真机测试后保留正式部署态不回滚，游戏内随时启用即可直接进入模块 1 正式运行态及后续 `M1-S6` 验收。
2. **`git -C Civ5AgentBridge status --short` 隔离审计**：
   * 全部已提交（`b9bd1f9`、`93117b1`）与本会话新增/修改文件（`tests/m1sub4/live_smoke_client.py`、`docs/M1/M1Sub4/M1Sub4工作总结报告.md`、`docs/M1/M1Sub4/M1Sub4工作进度.md`）100% 严格落在 `D-01` 白名单内；
   * `docs/M1/` 三份上位设计文档、顶层《01~03》文档、`docs/M1/M1Sub1~3/*`、已验收业务 4 模块（`CAB_Config`、`CAB_InfoCollector`、`CAB_TaskExecutor`、`CAB_Dispatcher`）、前序测试套件（`tests/run_m1sub1~3_tests.py`、`tests/m1sub1~3/*`）、`Civ5AgentBridgeUI.xml`、`Civ5AgentBridgeLoader.lua/.xml`、`scripts/deploy_mod.ps1` 与 `tests/exp05~07/*` 均为**零修改**。

---

## 三、 核心技术实现与安全红线落实明细

### 3.1 `Civ5AgentBridgeJson.lua`（`CAB_Json`）生产加固（`D-03`）

| 加固维度 | 实现机制与边界防线 | 验证证据 |
| :--- | :--- | :--- |
| **命名空间与向后兼容** | 完整保留 `CAB_JsonEncode`、`CAB_JsonDecode`、`CAB_JSON_NULL` 全局导出，新增 `CAB_Json = { Encode, Decode, NULL }` 命名空间，零多余全局泄露 | `T-00`、`T-02` |
| **尾随垃圾与深嵌套拦截** | `Decode` 在根值解析完成后跳过空白并校验 `nextIdx <= #str`，拦截任何尾随字符；引入 `MAX_DECODE_DEPTH = 64` 防止恶意超深嵌套爆栈 | `T-04`、`L-11` |
| **严格 `\uXXXX` 与代理对** | 强校验 4 位十六进制；高代理（`0xD800..0xDBFF`）必须配对低代理（`0xDC00..0xDFFF`）并转标准 4 字节 UTF-8；拦截孤立代理、非法转义与未转义 ASCII 控制字符（`< 0x20`） | `T-03`、`T-04` |
| **编码环检测与深度上限** | 维护递归访问栈 `visiting[tbl]`（退出回溯清除以放行合法 DAG 共享子表）与 `MAX_ENCODE_DEPTH = 64`；`NaN`/`±inf` 规范输出 `"null"`；`__is_object = true` 强制输出 `{}` 并省略标记键 | `T-01`、`T-05` |

### 3.2 `CAB_ExternalIO.lua` 8 项公开接口与红线矩阵（`X1`~`X8` / `I-01`~`I-06`）

| 编号 | 公开接口 | 核心机制与红线落实 |
| :---: | :--- | :--- |
| **X1** | `Initialize(onMessageCallback)` | 校验 `CAB_Config`/`CAB_Json`/`Modding.OpenUserData`/回调入参；`pcall` 打开数据库并读取库内既有 `rpc_request_req_id` 与 `rpc_session_id` 对齐水位线，杜绝读档/热重载重放历史指令（`I-04`/`I-05`）。 |
| **X2** | `WritePayload(key, strValue, forceChunked)` | 单分片上限 `CHUNK_SIZE_BYTES = 3000`（下限兜底 `4`）；若切片右边界下一字节处于 UTF-8 续字节 `0x80..0xBF`，自动向前回退最多 3 步对齐至完整字符首字节，并带 `endIdx < startIdx` 向前推进防死循环守卫（`I-02`/`R-02`）；兼容原生 Civ5 C++ `SetValue` 成功返回 `nil`。 |
| **X3** | `ReadPayload(key)` | 优先读 `<key>#chunk_count` 重组 `<key>#chunk_1..N`；任一预期分片缺失或异常安全返回 `nil` 不拼残片。 |
| **X4** | `PushTurnOverview(overviewTable, turnSeq)` | 严格执行红线 `I-03` 写入顺序：`turn_overview_auto` 全分片落盘 → `turn_overview_auto_seq` 原子序号屏障 → `WriteHeartbeat("TURN_SYNCED", seq)`；前置失败绝不推进屏障。 |
| **X5** | `WriteHeartbeat(statusStr, turnSeq)` | 只读采集 `turn`/`active_player`/`is_turn_active`/`status`/`turn_seq`/`last_req_id`/`clock_ms` 7 项标量编码写入 `bridge_heartbeat`（`I-01`/`I-05`）。 |
| **X6** | `SendRpcResponse(reqId, ok, dataTable, errMsg, forceChunked)` | 先完整写入 `rpc_response` 分片，最后一步写入 `rpc_response_req_id` 发布屏障（`I-03`）；若 `dataTable` 编码意外失败（如循环引用），自动降级写回 `ok = false` 错返防止外部超时死等（`I-05`）。 |
| **X7** | `PollIncomingRequest()` | 空轮询仅执行 2 次轻量 `GetValue`（`rpc_session_id` + `rpc_request_req_id`）；仅当 `rpc_session_id` 变更为新非空值时重置 `s_LastProcessedReqId = 0`（兼容 SQLite NUMERIC 亲和性，绝不对旧客户端低 `req_id` 盲猜重置，`I-04`）；发现新请求立即推进水位线防坏包重试；对空载荷、坏 JSON、非对象 JSON（`[]`/`null`/标量）及回调抛错全部 `pcall` 隔离并就地回写 `ok = false`（`I-05`）。 |
| **X8** | `GetRuntimeState()` | 返回纯只读浅拷贝标量诊断快照（6 字段 + `__is_object = true`），零 DB 句柄与回调闭包泄露（`I-06`）。 |

### 3.3 最终壳层合龙（`Civ5AgentBridgeUI.lua` + `.modinfo` + `Core` 退役存根）

* `Civ5AgentBridgeUI.lua`（145 行）：顶部严格自底向上守卫式按需加载 6 个正式 Lua 模块（`CAB_Config` → `Civ5AgentBridgeJson` → `CAB_ExternalIO` → `CAB_InfoCollector` → `CAB_TaskExecutor` → `CAB_Dispatcher`）；通过 `pcall(CAB_Dispatcher.Initialize, CAB_UpdateStatusLabel)` 启动，仅返回 `true` 时一次性注册 4 项宿主回调（`s_HooksRegistered` 防重入）；失败时显示 `"Agent Bridge: Init Failed"` 且绝不挂载 `ContextPtr:SetUpdate`。
* `Civ5AgentBridge.modinfo`（43 行）：登记精确 10 个正式 VFS 文件（全 `import="1"`、全正斜杠 `/`、移除 `Civ5AgentBridgeCore.lua`），保持 UUID、BNW `1.0.3.279` 依赖、`AffectsSavedGames=0` 与空壳 `Lua/Civ5AgentBridgeLoader.lua` 入口。

---

## 四、 双层验收测试量化结果

### 4.1 第一层：四套件离线自动化总回归（`Python + lupa.lua51 + 真实 sqlite3`）

| 测试套件 | Lua 5.1 语法编译 | 负向自检 | 结构校验 / 引擎桩用例 | 红线违规 / 桩未实现 | 关键审计计数 | 退出码 |
| :--- | :---: | :---: | :---: | :---: | :--- | :---: |
| `tests/run_m1sub1_tests.py` | **8/8 通过** | **3/3 通过** | **`40/40` 通过**（`T-00`~`T-39`） | **0 / 0** | 只读违规 `0` 次 | **`0`** |
| `tests/run_m1sub2_tests.py` | **9/9 通过** | **3/3 通过** | **`38/38` 通过**（`T-00`~`T-37`） | **0 / 0** | 有效写操作 `76` 次 | **`0`** |
| `tests/run_m1sub3_tests.py` | **10/10 通过** | **3/3 通过** | **`29/29` 通过**（`T-00`~`T-28`） | **0 / 0** | 写操作 `51`；态势 `67`/心跳 `89`/RPC `126`/轮询 `42` | **`0`** |
| `tests/run_m1sub4_tests.py` | **13/13 通过** | **3/3 通过** | `.modinfo` **`10/10`** + 用例 **`23/23`**（单测 `16/16` + 全栈 `7/7`） | **0 / 0** | 单测 DB 开 `15`/写 `183`/读 `196`；全栈 DB 开 `8`/写 `86`/读 `57` | **`0`** |
| **四套件合计** | **全绿** | **12/12 通过** | **`130/130` 全部通过** | **0 / 0** | **零回归、零红线违规** | **`0`** |

### 4.2 第二层：正式部署态原生 BNW v1.0.3.279 + IGE 全链路真机实证（`26/26 PASS`）

* **实测环境**：Windows 本机原生 `Sid Meier's Civilization V (DX11)` 繁体中文 BNW `v1.0.3.279`（`1920x1080` 窗口态，`Lua 5.1.4`），正式启用 `Civ5 Agent Command Bridge (智能体指挥桥接)`（零临时垫片）与 `Ingame Editor (v 39)`。
* **实机开局布置**：单人局 Player 0（中國，首都北京 `city_id=8192`，勇士 `unit_id=16385`），游戏右上角实机视觉确认呈现 `Agent: Turn 0 Synced`；通过 IGE 注入金币至 `20000`、文化至 `500`、勇士经验至待三连升并在首都 1 格外刷 1 个蛮族战士 `(17,15)`，全程通过 `tests/m1sub4/live_smoke_client.py` 直连 `ModUserData/Civ5AgentBridge-1.db` 自动完成 **26 项用例（覆盖全部 20 项 IPC）**。

| 阶段 | 用例编号 | 验收内容与实测调用 | 端到端 RTT | 实机量化回读证据（`ModUserData/Civ5AgentBridge-1.db`） | 结论 |
| :---: | :---: | :--- | :---: | :--- | :---: |
| **P1** | `L-01` | 正式 Mod 心跳 7 字段与活动回合态 | — | `turn=0, active_player=0, is_turn_active=true, status="IDLE", turn_seq=1, clock_ms=224348` | ✅ PASS |
| **P1** | `L-02` | 首帧自动推送与原子序号屏障严检 | — | `turn_overview_auto`（`turn=0, civ=中國, bytes=897, chunks=0`），`turn_overview_auto_seq=1 == turn_seq`，逐片严检 `0` 错 | ✅ PASS |
| **P2** | `L-03` | 新会话握手（Session A `req_id=1,2`） | `198.7ms` | `session=wp4-sessA-0eadc8`，`req_id=1..2` 全部 `pong` 成功 | ✅ PASS |
| **P2** | `L-04` | 跨会话重置与同会话低水位防重放（`I-04`） | `190.8ms` | 切换 `wp4-sessB-69e37e` 后 `req_id=1` 立即生效；同会话陈旧低 `req_id=1` 严格忽略；`req_id=3` 恢复响应 | ✅ PASS |
| **P3** | `L-05` | 36KB+ 双向分片（繁/简中文 + 4B 表情） | `193.5ms` | 入站 `5,683B` 分片经 Lua `ReadPayload` 精准还原（`received_len=5683`）；出站 `36,955B / 13` 分片，逐片 `str` 严检 **`0` 错** | ✅ PASS |
| **P3** | `L-06` | `get_policy_options` 繁体中文大包分片（`I-02`） | `93.5ms` | `bytes=3940, chunks=2, branches=9, culture=500/15, can_adopt=true`，`bytes` 拼接与逐片 `str` 严检 **`0` 错** | ✅ PASS |
| **P3** | `L-07` | `get_turn_overview` 实时快照双通道严检 | `185.1ms` | `turn=0, civ=中國, cities=1(北京), units=1, bytes=1232, chunks=0`，严检 `0` 错 | ✅ PASS |
| **P4** | `L-08` | 全局只读四联查（`economy`/`visibility`/`end_turn_status`/`research`） | `170.7ms` / `208.2ms` | Turn 0 `gold=20000, avail_techs=4`；Turn 1 复查 `gold=19772, vis_enemies=1, blocking=ENDTURN_BLOCKING_UNITS, avail_techs=4` | ✅ PASS |
| **P4** | `L-09` | 实体只读三联查（`city_detail`/`unit_promotions`/`unit_context`） | `222.1ms` / `212.6ms` | 北京 `city_id=8192`（`buy_plots=12→14`）；勇士 `16385`（`level=1→4`, `tiles=24`, `cands=8`） | ✅ PASS |
| **P4** | `L-10` | 未知方法 / 缺参 / 越界实体错返 | `191.3ms` | 均返回 `ok=false` 结构化错返（`Unknown RPC method` / `missing 'city_id'` / `City not found`） | ✅ PASS |
| **P5** | `L-11` | 损坏 JSON 语法错返隔离与自愈（`I-05`） | `72.1ms` | `CAB_Json.Decode` 拦截返 `JSON decode error`；紧随 `ping` 正常自愈 | ✅ PASS |
| **P5** | `L-12` | 非对象 JSON（`[1,2,3]` 与 `null`）直接拦截 | `195.6ms` | `CAB_ExternalIO` 直接拦截返 `Invalid RPC request: expected JSON object` | ✅ PASS |
| **P5** | `L-13` | 空 RPC 请求载荷隔离回错（`I-05`） | `198.7ms` | 直接拦截返 `Empty RPC request payload`；紧随 `ping` 正常自愈 | ✅ PASS |
| **P6** | `L-14` | 右上角手动同步按钮点击与序号隔离（`S-05`） | — | 点击右上角按钮触发 `TURN_SYNCED`（`clock 254389→344290`，快照刷新至 `1,202B`），**`turn_seq` 严格保持 `1 → 1` 不变** | ✅ PASS |
| **P7** | `L-15` | `set_research_tech`（`SET_RESEARCH`） | `307.2ms` | `TECH_POTTERY`（製陶術），`settle_wait_ms=110, turns_left=7, timed_out=false` | ✅ PASS |
| **P7** | `L-16` | `set_city_production`（`SET_PRODUCTION`） | `296.6ms` | 北京 `8192` 排产 `BUILDING_MONUMENT`，`queue_len=1, settle_wait_ms=109, timed_out=false` | ✅ PASS |
| **P7** | `L-17` | `purchase_city_item`（`PURCHASE_ITEM`） | `309.0ms` | 北京 `8192` 金币秒买 `BUILDING_MONUMENT`（`200G`），`gold 20000→19800, settle_wait_ms=125, timed_out=false` | ✅ PASS |
| **P7** | `L-18` | `purchase_city_plot`（`BUY_PLOT`） | `307.6ms` | 北京 `8192` 购地 `(20,14)`（`30G`），`settle_wait_ms=109, timed_out=false` | ✅ PASS |
| **P7** | `L-19` | `adopt_policy`（`ADOPT_POLICY`） | `280.7ms` | 连续开启传统分支并采纳 5 项政策（共 6 次，`109~110ms/次`），文化 `500 → 70/235`，`timed_out=false` | ✅ PASS |
| **P7** | `L-20` | `promote_unit`（`PROMOTE_UNIT`） | `326.9ms` | 勇士 `16385` 三连升 `SHOCK_1 → SHOCK_2 → SHOCK_3`（`Lv1 → Lv4`, `109~110ms/次`），`timed_out=false` | ✅ PASS |
| **P7** | `L-21` | `execute_unit_action`（`UNIT_ACTION`） | `528.5ms` | 勇士 `16385` `MOVE_STEP → (18,16)`，`settle_wait_ms=359, newly_revealed=2, timed_out=false` | ✅ PASS |
| **P7** | `L-22` | `execute_city_attack`（`CITY_ATTACK`） | `537.4ms` | 北京 `8192` 实机远程炮击 `(17,15) UNIT_BARBARIAN_WARRIOR`，`settle_wait_ms=359, timed_out=false` | ✅ PASS |
| **P8** | `L-23` | `end_turn` 阻塞保真与自动解阻提交 | `186.3ms` | 实证 `BLOCKED` 保真（`ENDTURN_BLOCKING_PRODUCTION`, `ok=true, turn_ended=false`）→ 自动补排 `UNIT_WARRIOR` → 提交 `WAITING_NEXT_TURN, turn_ended=true` | ✅ PASS |
| **P8** | `L-24` | AI 回合门控矩阵实证（`S-02`） | `223.8ms` | 拦截 `get_unit_context` 与 `set_research_tech`（`Player turn is not active (AI turn in progress)`）；放行 `ping`（`status="AI_TURN_LOCKED"`）与 `get_empire_economy` | ✅ PASS |
| **P8** | `L-25` | `Turn 0 → Turn 1` 跨回合自动推送 | `1,412.5ms` | 自动推进至 **Turn 1**，`turn_seq 1 → 2`，`turn_overview_auto_seq=2`，快照 `1,084B`，严检 `0` 错 | ✅ PASS |
| **P9** | `L-26` | `Logs/Lua.log` 全程零错误审计 | — | `total_lines=761`，`cab_logs=63`，`ui_initialized=true`，语法/运行时/堆栈/`[ERROR]` 全部为 **`0`** | ✅ PASS |

> **终态数据库证据（`ModUserData/Civ5AgentBridge-1.db`）**：`bridge_heartbeat = {"clock_ms":532295,"is_turn_active":true,"last_req_id":11,"status":"IDLE","turn_seq":2,"active_player":0,"turn":1}`、`turn_overview_auto_seq = 2`、`rpc_session_id = "m1sub4-wp4-fc3d0b52"`、`rpc_request_req_id = 11`、`rpc_response_req_id = 11`。

---

## 五、 验收标准矩阵逐项对账表（`A-01` ~ `A-10`）

| 验收项 | 验收内容 | 实测验证证据 | 验收结论 |
| :---: | :--- | :--- | :---: |
| **A-01** | Lua 5.1 语法与静态红线洁净 | `run_m1sub4_tests.py` 阶段 1 `13/13` + 负向 `3/3` 全过；`T-00`/`T-07`/`T-16` 验证 `CAB_ExternalIO` 精确 8 接口、`CAB_Json` 命名空间兼容及 `I-01` 违规 `0` 次 | ✅ **通过** |
| **A-02** | `CAB_Json` 编解码与边界加固（`D-03`） | `T-01`~`T-05` 全面验证 `__is_object`、`CAB_JSON_NULL`、中文直通、`\uXXXX` 与代理对 4 字节 UTF-8、尾随垃圾、控制字符、循环引用与 64 层深度防护，并与 Python `json.loads` 交叉校验全绿 | ✅ **通过** |
| **A-03** | UTF-8 多字节 3KB 分片跨语言无损（`I-02`） | 离线 `T-09`/`T-19` 真实 `sqlite3` 压测 + 实机 `L-05`（双向 `5,683B / 36,955B / 13` 片）与 `L-06`（繁体 `get_policy_options` `3,940B / 2` 片），`text_factory=bytes` 拼接与 `text_factory=str` 逐片严检均为 `0` 错 | ✅ **通过** |
| **A-04** | 原子发布屏障顺序与推送/心跳契约（`I-03`） | 离线 `T-11`/`T-12` 写序审计与故障注入验证分片严格先于屏障，前置失败不推进屏障 + 实机 `L-01`/`L-02`/`L-25` 校验 7 字段心跳与 `turn_overview_auto_seq` 屏障一致 | ✅ **通过** |
| **A-05** | 水位线防重放、严格会话重置与异常隔离（`I-04`/`I-05`） | 离线 `T-08`/`T-13`~`T-15` + 实机 `L-03`/`L-04`/`L-11`~`L-13` 实证会话切换重置、同会话低 `req_id` 防重放、坏 JSON/非对象/空载荷全隔离及 `GetRuntimeState()` 零引用泄露（`I-06`） | ✅ **通过** |
| **A-06** | 最终壳层合龙与 `.modinfo` 装配规范（`D-02`/`D-05`） | `run_m1sub4_tests.py` 阶段 2 `.modinfo` 校验 `10/10` + `T-16`~`T-18` 验证纯转发壳层、初始化失败降级与零代码退役存根；`MODS/Civ5AgentBridge/` 12/12 SHA256 镜像一致 | ✅ **通过** |
| **A-07** | 五模块 + UI 壳层离线全栈闭环 | `run_m1sub4_tests.py` 阶段 4 `T-16`~`T-22` 共 `7/7` 全绿（真实 `sqlite3` 驱动全 6 模块完成只读、大包、异步结算、异常隔离、手动同步与跨回合推送） | ✅ **通过** |
| **A-08** | 前序三套件零回归 | 零修改前序测试，最终复跑 `run_m1sub1_tests.py`（`40/40`）、`run_m1sub2_tests.py`（`38/38`）、`run_m1sub3_tests.py`（`29/29`）与 `run_m1sub4_tests.py`（`23/23`）全部退出码 `0`（合计 `130/130`） | ✅ **通过** |
| **A-09** | 正式部署态原生 BNW+IGE 真机全链路验收 | 零临时垫片直接实跑正式部署 Mod，`live_smoke_client.py` `L-01`~`L-26` 全覆盖 20 项 IPC 达成 **`26/26 PASS / 0 FAIL / 0 SKIP`**，`Logs/Lua.log` 761 行 `0` 报错，验收后保留正式部署态不回滚 | ✅ **通过** |
| **A-10** | 文件隔离纪律与结项文档闭环 | `git -C Civ5AgentBridge status --short` 确认严守 `D-01` 白名单（零触碰上位三文档、顶层《01~03》、前序业务 4 模块及 `exp05~07`）；进度表与本总结报告（含 `SYNC-M4-01`~`SYNC-M4-03`）闭环齐备 | ✅ **通过** |

---

## 六、 上位设计文档回写建议清单（`SYNC-M4-01` ~ `SYNC-M4-03`）

以下为 M1Sub4 全过程（WP1 ~ WP4）形成的**上位文档同步回写建议书**，提请上级 M1 评审验收通过后统一回写至 `docs/M1/` 下对应文档：

### `SYNC-M4-01`：`CAB_Json` 命名空间兼容与 4 项生产边界加固（对应 `D-03`）
* **目标文档与章节**：`docs/M1/模块内部接口设计.md` §3.1 `CAB_Json`
* **变更类型**：加固 / 增补
* **建议回写内容**：
  1. 明确 `Civ5AgentBridgeJson.lua` 完整保留既有全局函数 `CAB_JsonEncode`、`CAB_JsonDecode` 与哨兵 `CAB_JSON_NULL`，并导出统一命名空间 `CAB_Json = { Encode, Decode, NULL }`；
  2. 登记 4 项生产级编解码加固细则：① `Decode` 拦截根值后的非法尾随字符并设最大嵌套深度 `64`；② 严格校验 `\uXXXX` 四位十六进制并支持 UTF-16 代理对转标准 4 字节 UTF-8，拦截孤立代理、非法转义符与未转义 ASCII 控制字符（`< 0x20`）；③ `Encode` 增补循环引用检测（允许合法 DAG 共享子表）与最大深度 `64` 限制防 Lua 5.1 爆栈；④ 严格校验 RFC 8259 数字与 `true`/`false`/`null` 字面量分隔边界，维持 `NaN`/`±inf` 编码为 `"null"` 及 `__is_object` 契约。

### `SYNC-M4-02`：`CAB_ExternalIO` 第 8 项诊断接口、原子序号屏障与严格会话/分片加固（对应 `D-04`）
* **目标文档与章节**：`docs/M1/模块内部接口设计.md` §3.2 ~ §3.6、`docs/M1/模块设计说明.md` §3.4 / §4.2
* **变更类型**：加固 / 增补
* **建议回写内容**：
  1. 登记第 8 个纯只读诊断接口 `CAB_ExternalIO.GetRuntimeState() -> table`，返回 6 项基础标量浅拷贝快照（`initialized`、`db_connected`、`last_processed_req_id`、`active_session_id`、`has_callback`、`chunk_size_bytes`），严禁泄露数据库句柄或回调闭包（`I-06`）；
  2. 在 `PushTurnOverview` 契约中固化三步原子写序：`turn_overview_auto` 全分片 → `turn_overview_auto_seq` 原子发布序号屏障 → `WriteHeartbeat("TURN_SYNCED", turnSeq)`，前置写失败绝不推进屏障（`I-03`）；
  3. 明确 `PollIncomingRequest` 的严格会话重置策略：仅当 `rpc_session_id` 变更为新的非空值时才重置 `s_LastProcessedReqId = 0`（兼容 SQLite `VARIANT` 数值亲和性，绝不对同会话低 `req_id` 盲猜重置），并在 `CAB_ExternalIO` 层直接拦截空载荷、损坏 JSON 与非对象 JSON（`[]`/`null`/标量）写回 `ok = false` 协议错返（`I-04`/`I-05`）；
  4. 补充 `WritePayload` UTF-8 首字节边界对齐切片的向前推进兜底守卫（最多回退 3 步，`endIdx < startIdx` 时回退硬切防死循环，`R-02`）以及兼容原生 Civ5 C++ `SetValue` 返回 `nil` 的特性说明。

### `SYNC-M4-03`：最终 10 文件 `.modinfo` 装配清单、旧单体退役方案与模块 1 进度闭环（对应 `D-01` / `D-02` / `D-05`）
* **目标文档与章节**：`docs/M1/模块设计说明.md` §2.1、`docs/M1/模块设计进度.md` §二 决策项 1 & §三 `M1-S1` / `M1-S5`
* **变更类型**：进度与装配同步
* **建议回写内容**：
  1. 闭环《模块设计进度.md》§二 决策项 1：登记 `mod/Civ5AgentBridge.modinfo` 最终 10 文件正式 VFS 清单（`CAB_Config.lua`、`Civ5AgentBridgeJson.lua`、`CAB_ExternalIO.lua`、`CAB_InfoCollector.lua`、`CAB_TaskExecutor.lua`、`CAB_Dispatcher.lua`、`Civ5AgentBridgeUI.xml`、`Civ5AgentBridgeUI.lua`、`Civ5AgentBridgeLoader.lua`、`Civ5AgentBridgeLoader.xml`，全 `import="1"`、正斜杠、卸载旧单体），源码侧保留 `Civ5AgentBridgeCore.lua` 纯注释合法 Lua 5.1 退役存根以保持前序回归脚本零改动全绿；
  2. 登记 `Civ5AgentBridgeUI.lua` 纯转发壳层架构（自底向上守卫加载 6 模块、初始化成功才一次性挂载 4 项回调、失败降级提示不挂帧循环）；
  3. 同步标记 `M1-S1` 与 `M1-S5` 全部验收完成，模块 1 五层纯 Lua 桥接 Mod 工程合龙正式就绪，直接进入 `M1-S6` 收尾。

---

## 七、 面向 `M1-S6`（模块 1 全量总验收与顶层文档同步）的衔接指引

1. **游戏端 Mod 已处于正式部署态**：`MODS/Civ5AgentBridge/` 12 文件已通过全量 20 项 IPC 实机验证且保留不回滚，`M1-S6` 可直接以当前部署态作为实机被测件，无需再次修改或重部署 Mod；
2. **跨进程协议客户端参考实现就绪**：`tests/m1sub4/live_smoke_client.py` 已完整实证 `text_factory = bytes` 拼接解码 + `text_factory = str` 逐片严检 + UTF-8 对齐分片写请求 + `rpc_session_id` 握手重置与瞬态锁冲突重试，后续 `M1-S6` 编写 `tests/run_m1_full_acceptance.py` 及模块 2 升级正式 MCP `sqlite_bridge.py` 时可直接复用该协议实现；
3. **顶层《02》《03》文档同步基线齐备**：待上级评审回写 `SYNC-M4-01` ~ `SYNC-M4-03` 至 `docs/M1/` 后，模块 1 全部 20 项 IPC 方法、8 类异步结算 DTO、UTF-8 分片边界与 `rpc_session_id` 协议即可一次性同步回写至 `docs/02_软件总体设计说明书.md` 与 `docs/03_接口设计说明书.md`，为模块 2（Python MCP Server）研发提供零歧义契约基线。

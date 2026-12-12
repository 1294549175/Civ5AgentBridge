# M4-Pkg4（基础支撑子包 `orchestrator/foundation`）冻结验收要求

> [!CAUTION]
> **【冻结锁定声明 · 计划阶段定稿，严禁擅自修改】**
> 本文档已完成 Codex `gpt-6.2-sol`（`medium`）第 12 轮全量复审 `VERDICT: PASS` 并经用户确认正式冻结（**冻结基线版本 `v1.0`，正式锁定日期 `2026-12-11`**）。
> 1. 在后续所有开发阶段（`S1` ~ `S4`）、独立全量验收测试阶段（`S5-A` / `S5-B`）与结项文档阶段（`S6`）中，**严禁任何会话私自删减、改写、降级或放宽本文档中的任一验收条款（`AC-01` ~ `AC-12`）**；
> 2. 若验收测试发现任一条款未通过，**必须修复代码或补齐测试直至 100% 满足条款**，绝不允许为迎合当前实现而修改验收要求；
> 3. **唯一例外变更通道**：仅当遇到客观不可抗力（如上游第三方库破坏性变更或与上位架构裁定存在真实冲突）时，执行会话须先在 [`M4-Pkg4任务进度.md`](M4-Pkg4任务进度.md) §六「待审批验收/契约变更申请台账」中登记原因与备选方案，**暂停变更并等待用户显式书面批准**；获批后方可在本文档 §五「受控修订审批记录表」留痕并受控更新；
> 4. 在 `S5` / `S6` 阶段，仅允许填写 §四「分会话验收证据签收表」中的**验收状态、实测输出摘要与签收会话/日期**，不得改动 §二 中的验收条款正文。

---

## 一、 验收基准来源与交付白名单

* **Plan 起始基线提交**：`Civ5AgentBridge` 仓库 `HEAD = c820b24`
* **上位依据**：
  * [`模块4设计说明.md`](../docs/模块4设计说明.md)（八大跨包红线 `M4-R01` ~ `M4-R08` 与 §4.5 包 4 职责及排除边界）
  * [`模块4内部接口说明.md`](../docs/模块4内部接口说明.md)（§3.1 `foundation` 四大抽象端口签名、§4 供需矩阵、§5 委托与异步任务契约）
  * [`模块4设计进度.md`](../docs/模块4设计进度.md)（7 项顶层锁定决策与 `M4-SYNC-01`/`M4-SYNC-02` 基线）
  * [`M4-Pkg4任务进度.md`](M4-Pkg4任务进度.md)（已用户拍板的 5 项 `M4-Pkg4` 专项决策 `P4-D1` ~ `P4-D5`）
* **验收覆盖对象（`M4-Pkg4` 交付白名单）**：
  * `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/__init__.py`
  * `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/_storage.py`
  * `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/media_asset_store.py`
  * `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/handoff_store.py`
  * `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/trajectory_logger.py`
  * `Civ5AgentBridge/src/civ5_agent_console/orchestrator/foundation/model_factory.py`
  * `Civ5AgentBridge/tests/m4/foundation/__init__.py`
  * `Civ5AgentBridge/tests/m4/foundation/test_media_asset_store.py`
  * `Civ5AgentBridge/tests/m4/foundation/test_handoff_store.py`
  * `Civ5AgentBridge/tests/m4/foundation/test_trajectory_logger.py`
  * `Civ5AgentBridge/tests/m4/foundation/test_model_factory.py`
  * `Civ5AgentBridge/tests/run_m4pkg4_tests.py`
  * `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4任务进度.md`
  * `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4验收要求.md`
  * `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4功能与调用接口说明书.md`（`S6` 新增）
  * `Civ5AgentBridge/docs/M4/docs/模块4设计进度.md`（仅 `S6` 回写 `M4-Pkg4` 状态、会话日志及 `M4-SYNC-03` 同步台账）
  * `Civ5AgentBridge/docs/M4/docs/模块4内部接口说明.md`（仅 `S6` 按 `M4-SYNC-03` 同步 §3.1.3 在途标记清除时序、§3.1.4 取消传播语义对齐 §5.2 及 `cached_tokens` 兼容占位说明）
  * `Civ5AgentBridge/docs/M4/docs/模块4设计说明.md`（仅 `S6` 按 `M4-SYNC-03` 同步 §4.4 L212 / §5.3 L343 在途标记清除时序及 §4.5 L232 `cached_tokens` 兼容占位说明）

---

## 二、 刚性验收条款（`AC-01` ~ `AC-12`）

### `AC-01`：物理存储底座、Windows/POSIX 路径安全、严格整数校验与受管原子落盘（`P4-D1`）
* **验收标准**：
  1. `orchestrator/foundation/_storage.py` 实现默认数据目录解析 `<repo_root>/data/m4_foundation/{media,handoffs,trajectories}`，且 `MediaAssetStore`、`HandoffStore`、`TrajectoryLogger` 均支持构造期显式注入独立 `root_dir`（单根目录单写者模型）；
  2. **路径、重解析点与可逆零碰撞目录隔离安全校验**：严格拦截非法 `game_id`（空串、空白、超长、含 `/`/`\`/`:`/`<>:"|?*`/控制字符、`..`、尾点、尾空格及 Windows 保留设备名 `CON`/`PRN`/`AUX`/`NUL`/`COM1`~`COM9`/`LPT1`~`LPT9`），一律抛 `OrchestratorConfigError`；`encode_game_dir_name(game_id)` 采用 100% 可逆无碰撞纯小写 Base32 编码（`<game_dir> = f"g_{b32lower}"`，单段长度 `<= 156 <= 255`），确保 Windows 下 `GameA`/`gamea` 与 `AbcdefghIJklMnOpQrStuvWX`/`AbCDEFGHiJkLMNopqRStUvwx` 等任意大小写变体并发读写及重启后 100% 物理隔离且与原始锁键严格 1:1 对齐；`resolve_foundation_root` 在归一化前拦截原始 `".."` 路径段与 **Windows 盘符相对路径（如 `D:store`，`bool(drive) and not is_absolute()`）**且不预调 `abspath()`/`resolve()`，确保放行路径必为绝对路径并完整保留原始路径段；`ensure_contained_path` 在 `resolve()` 前自盘符/根目录逐级向下对显式 `root_dir` 全部已存在祖先段、`base_dir` 本身、待扫描目录及目标各子路径段执行非符号链接/非 Windows 重解析点检查（使用 `os.lstat` `FILE_ATTRIBUTE_REPARSE_POINT`，单测覆盖**显式 `root_dir` 含 `..`、Windows 盘符相对路径如 `D:store`、显式 `root_dir` 祖先目录为 Junction/符号链接、显式 `root_dir` 本身为 Junction/符号链接**、指向根内的 Junction、指向根外的符号链接及扫描目录自身为重解析点），随后再校验 `resolve().is_relative_to(base_dir)`；
  3. **严格整数校验**：`turn_number`、`current_turn`、`recent_window`、`start_turn`、`end_turn`、`limit` 等整数入参严格拒绝 `bool`、正/负浮点数（如 `1.0`/`1.5`）与越界负值，一律抛 `OrchestratorConfigError`；
  4. **Windows 原子替换与受管持锁调度**：写盘统一采用同目录临时文件写入、`flush()` + 显式关闭句柄后 `os.replace` 原子替换（单测覆盖目标文件被占用时旧文件保持完好且临时文件被自动清理）；异步写盘经 `ManagedLockedIoExecutor` 持锁至工作线程实际返回后放锁（单测覆盖取消外层等待协程后立即触发后续重写，前序线程不覆盖损坏后续结果）。
* **对应验收批次**：`S5-A`。

---

### `AC-02`：静态 AST 红线审计、零游戏规则耦合、零 UI 耦合与零共享 `fakes/`（`M4-R01` / `M4-R02` / `M4-R08`）
* **验收标准**：
  1. **静态 AST 依赖审计（全覆盖含 `__init__.py`）**：
     * `foundation/{__init__,_storage,media_asset_store,handoff_store,trajectory_logger}.py` 仅允许导入 Python 标准库、`pydantic`、`civ5_agent_console.schemas.*`、`civ5_agent_console.orchestrator.ports` 及同包模块，**严禁直接、相对或动态（`__import__` / `importlib`）导入** `llm_gateway.*`、`mcp`、`mcp_server.*`、`langgraph`、`PIL`、`textual`、`cli_console.*` 或 `orchestrator.{game_adapter,agent_graph,control_plane}.*`（注：`__init__.py` 仅允许导入本包内模块，若导入 `model_factory` 须核验不引入上述除 `llm_gateway` 外的任何禁止依赖）；
     * `foundation/model_factory.py` 额外仅允许薄封装导入已封版 `civ5_agent_console.llm_gateway.*`，严禁直接、相对或动态导入 `mcp`、`mcp_server.*`、`langgraph`、`PIL`、`textual`、`cli_console.*` 或 `orchestrator.{game_adapter,agent_graph,control_plane}.*`；
     * 全部 `foundation/*.py` 严禁调用 `print()` 或直接访问 `sys.stdout`；
  2. **零《文明 5》游戏规则耦合（`M4-R08`）**：`foundation/*.py` 不含任何文明 5 兵种/地形/战斗公式/外交策略硬编码特征提取或规则快通道逻辑；
  3. **零共享 `fakes/` 与干净子进程零急切加载**：仓库内不存在 `tests/m4/fakes/`；干净子进程导入 `civ5_agent_console`、`civ5_agent_console.orchestrator`、`civ5_agent_console.orchestrator.ports` 仍严格保持零急切加载 `langgraph`/`llm_gateway`/`mcp`/`PIL`。
* **对应验收批次**：`S5-A` + `S5-B`。

---

### `AC-03`：阶段 ① `MediaAssetStore` 契约、发布权威与冷启动解析验收
* **验收标准**：
  1. `MediaAssetStore` 通过 `inspect.signature` + `inspect.iscoroutinefunction` 与 `MediaAssetStorePort` 全部 4 个方法精确逐符号对齐（`isinstance(store, MediaAssetStorePort)` 为 `True`）；
  2. `put_png` 校验非空且具备标准 PNG 魔数（非法字节流抛 `OrchestratorConfigError`），按「写 PNG → 写 `.meta.json` → 原子更新 `_index.json`」三步发布权威提交至 `<media_root>/<game_dir>/turn_NNNN/`（`<game_dir> = encode_game_dir_name(game_id)`，失败清理未提交孤儿文件），返回含 64 个小写十六进制字符 `sha256`、`byte_size`、`created_at_iso` 及合法不可变 `image_ref_id` 的轻量 `ImageRefDTO`（零字节/Base64 混入）；
  3. `resolve_local_path` 同步返回磁盘真实存在的绝对 `Path`；在**全新重建的 `MediaAssetStore(root_dir=...)` 实例（模拟进程重启冷启动）**下仍可准确解析已持久化资产；当 `image_ref_id` 不存在、为空/纯空白/非字符串/含非法路径字符（以安全非空占位符构造异常，不泄露裸 `ValueError`）或底层 PNG 文件已被外部删除时，一律抛出 `MediaAssetNotFoundError`；
  4. `get_asset_meta` 完整无损还原 `(ImageRefDTO, list[ShortCodeEntryDTO])`（不存在或底层 PNG 已丢失时均抛 `MediaAssetNotFoundError`）；`list_turn_assets` 仅返回已在权威索引注册且 PNG/元数据均完好的资产（自动跳过孤儿或缺失 PNG 的损坏项），严格按 `(game_id, turn_number)` 隔离升序返回（含 `GameA`/`gamea` 及 `AbcdefghIJklMnOpQrStuvWX`/`AbCDEFGHiJkLMNopqRStUvwx` 并发与重启隔离），无资产回合优雅返回 `[]`；并发多次 `put_png` 无索引丢失或竞争损坏。
* **对应验收批次**：`S5-A`。

---

### `AC-04`：阶段 ② `HandoffStore` 契约与行为验收（`P4-D2`）
* **验收标准**：
  1. `HandoffStore` 通过 `inspect.signature` + `inspect.iscoroutinefunction` 与 `HandoffStorePort` 全部 3 个方法精确逐符号对齐（`isinstance(store, HandoffStorePort)` 为 `True`）；
  2. `commit_turn_handoff` 校验 `final_handoff.game_id == game_id`（及可选 `ledger_patch.game_id == game_id`），不一致抛 `OrchestratorConfigError`；自动补齐空 `finalized_at_iso`；先原子落盘交接文书并返回绝对 `Path`，传入 `ledger_patch` 时对 `StrategicLedgerDTO` 执行**整表原子替换**（未传时不破坏既有账本；单测覆盖写账本失败时既有旧账本完好且重试可幂等补齐）；
  3. `load_turn_memory(game_id, current_turn, recent_window=4)`（`strategic_ledger` 与历史交接窗口彼此独立取值）：
     * 账本取值：`ledger.json` 存在即返回（包括 `updated_turn >= current_turn` 时仍返回最新生效账本），不存在则返回 `None`；
     * 历史窗口取值：独立扫描 `from_turn < current_turn` 的历史交接——无满足条件文档时 `last_turn_handoff=None`、`recent_turn_summaries=[]`；存在多回合历史时，`last_turn_handoff` 精确取最新 1 条完整交接，`recent_turn_summaries` 取紧接其前的最多 `recent_window` 个更早回合（不与 `last_turn_handoff` 重复，按回合升序），通过确定性零 LLM 模板生成可读摘要（单测显式覆盖“开局全空”“仅有账本无历史”以及“较新账本 `updated_turn >= current_turn` 与有效历史 `from_turn < current_turn` 并存时同时返回两者”）；
     * 严格排除 `from_turn >= current_turn` 的未来/同回合交接文档，且跨 `game_id`（含 Windows 下 `GameA`/`gamea` 及 `AbcdefghIJklMnOpQrStuvWX`/`AbCDEFGHiJkLMNopqRStUvwx` 并发及重启场景）100% 物理隔离；
  4. `query_handoff_history` 支持 `[start_turn, end_turn]` 闭区间过滤、`limit` 降序截断与大小写不敏感 `keyword` 匹配（明确覆盖字段：`long_term_strategy`、`active_operations[*]`、`unresolved_threats[*]`、`chief_tactical_notes`、`tier3_execution_summary`、`diplo_records[*].{prompt_summary, decision_action, decision_reason}`）；非法区间（`start_turn > end_turn`）、非整数或 `limit < 1` 抛 `OrchestratorConfigError`。
* **对应验收批次**：`S5-A`。

---

### `AC-05`：阶段 ③ `TrajectoryLogger` 契约、单文件原子重写回填与崩溃在途标记验收（`P4-D3` / `M4-R07`）
* **验收标准**：
  1. `TrajectoryLogger` 通过 `inspect.signature` + `inspect.iscoroutinefunction` 与 `TrajectoryLoggerPort` 全部 6 个方法精确逐符号对齐（`isinstance(logger, TrajectoryLoggerPort)` 为 `True`），并提供幂等异步 `aclose()`；
  2. **崩溃防重放在途标记与时间窗保护**：
     * `enter_tier3_inflight(marker)` 首次调用原子落盘并返回 `None`；未清除前再次调用（含全新重建 `TrajectoryLogger` 实例模拟进程崩溃重启）必须**原样返回已有未封口旧标记且不覆写磁盘旧标记**；
     * **时间窗故障注入必测项**：调用 `persist_tier3_run` 完成后（尚未调用 `clear_tier3_inflight`），模拟进程崩溃重建 `TrajectoryLogger` 实例再次调用 `enter_tier3_inflight`，**必须仍返回未封口旧标记**（证明 `persist_tier3_run` 绝不提前清除在途标记）；仅在调用方显式调用 `clear_tier3_inflight` 后方可重新登记；
  3. `persist_tier3_run` 校验全部 `jev_samples` 的 `(game_id, turn_number)` 一致性，原子外置落盘 `step_details` JSON 并返回非空 `step_log_ref_id`，按 `record_id` 幂等去重原子重写 `<trajectories_root>/<game_dir>/jev_samples.jsonl`（`<game_dir> = encode_game_dir_name(game_id)`，重试不产生重复记录且保留已落盘的 `survived_next_turn`/`next_turn_hp_delta`/`outcome_score`/`human_override_label` 派生字段；单测覆盖“追加 → 回填/纠偏 → 重放原始提交”回归场景）；
  4. `log_tier2_trace` 按 `trace_id` 幂等去重原子重写 `tier2_traces.jsonl` 并返回 `trace.trace_id`（重放原始提交保留已落盘 `human_override_label` 且零重复行）；
  5. **`backfill_turn_outcomes`（Turn `N+1` 幂等回填、防短码漂移与零规则耦合）**：
     * 针对 `jev_samples.jsonl` 中 `turn_number == current_turn - 1` 且 `survived_next_turn is None` 的记录，优先按稳定整数 `unit_id`（`sample.unit_ref` 为 `int` 或 `state_features["unit_id"]` 为 `int`）精确匹配，仅无整数 ID 时回退 `short_code`（单测覆盖：短码跨回合重分配给另一单位时按整数 `unit_id` 准确回填不误写、快照短码歧义跳过不误写、未知引用判定阵亡）；
     * 存活记录回填 `survived_next_turn=True`、`outcome_score = round(0.5 + 0.5 * (hp / max_hp), 4)`；`unit_hp` 为非布尔 `int` 时直接做任意精度整数差（单测覆盖 `unit_hp = 10**400` 不抛 `OverflowError` 且重读 JSONL 后精确断言 `next_turn_hp_delta == snap.hp - 10**400`），为 `float` 时先验有限性再计算 `next_turn_hp_delta`；缺失或 `alive=False` 记录回填 `survived_next_turn=False`、`outcome_score = -1.0`；整文件原子重写且不损坏其他回合样本；重复调用返回 `0`（严格幂等）；
  6. **`log_human_override` 幂等双写验收**：先原子回写 `jev_samples.jsonl` 与 `tier2_traces.jsonl` 中匹配 `target_record_ids` 的 `human_override_label`，再按确定性 `override_id` 幂等原子写入 `overrides.jsonl`（单测覆盖重复调用零重复行）；
  7. **关闭排空、等待者取消、单条失败隔离与大小写隔离**：`aclose()` 幂等可重复调用且并发共享同一排空任务，采用 `return_exceptions=True` 消费隔离单条写盘异常并继续排空全部在途与排队写入后正常返回（单测覆盖关闭时仍有排队写入、**首条写入抛 `OSError` 失败且后续写入仍在排队时 `aclose()` 完成后后续写入已成功落盘**、取消 `aclose()` 等待者后不中断持锁写盘且重新调用 `aclose()` 安全汇合、取消外层写入后立即重写，以及 `GameA`/`gamea` 与 `AbcdefghIJklMnOpQrStuvWX`/`AbCDEFGHiJkLMNopqRStUvwx` 并发与重启隔离）；关闭后再次写入抛 `OrchestratorConfigError`。
* **对应验收批次**：`S5-A`。

---

### `AC-06`：阶段 ④ `ModelFactory` 前缀锚定、延迟读图、LLM 摘要折叠与事件转发验收（`M4-R03` / `M4-R04` / `P4-D4`）
* **验收标准**：
  1. `ModelFactory` 通过 `inspect.signature` + `inspect.iscoroutinefunction` 与 `ModelFactoryPort` 全部 5 个方法精确逐符号对齐（`isinstance(factory, ModelFactoryPort)` 为 `True`）；
  2. **KV-Cache 前缀顺序锁定、MCP 隔离与按调用类型透传上下文（`M4-R03` / `M4-R04`）**：`static_prefix_blocks` 严格按原序置顶为 `system_prompt`；`memory_block` 作为固定首条记忆块置顶于出站 `messages` 之前，完整保留 `tool_calls`/`tool_call_id`/`tool_name` 且不原地改写历史；所有对 `LLMGateway` 的出站调用（主推理、摘要折叠、`evaluate_kev`）均显式锁定 `allow_mcp_tools=False` 与 `force_disable_mcp=True`；其中**主推理与摘要折叠**透传 `generate_step` 收到的 `workspace_scope` 与 `task_id`（主推理透传 `timeout_sec`，摘要折叠传 `config.fold_summary_timeout_sec`），**`evaluate_kev` 真实分支**按其端口契约传 `timeout_sec=config.kev_eval_timeout_sec`（不强求端口签名未定义的 `workspace_scope`）；
  3. **`ImageRef` 出站前延迟读盘**：仅在主推理发往 `LLMGateway` 前通过 `MediaAssetStorePort.resolve_local_path` 将实际出站消息（未折叠为全量消息、折叠后为保留尾段）中的 `image_ref_ids` 转为 `ImageAttachmentDTO(local_path=...)`；任一缺失立即抛 `MediaAssetNotFoundError` 且绝不触达主 LLM 调用；
  4. **超上下文预算一次性 LLM 摘要折叠边界（`P4-D4`）**：
     * 未超预算时 `folded_messages is None` 且不触发额外摘要调用；
     * 超预算且可折叠安全前序 `head_msgs` 非空时，触发**恰好一次**额外 LLM 摘要调用（被折叠段图像以纯文本占位，不附带图片二进制），按 `call_id` / `tool_call_id` 完整保护多工具调用配对链不被截断，产出 `folded_messages` 返回并用于主调用（单测额外覆盖“不可折叠部分已超预算且前序非空 → 触发恰好 1 次摘要调用，折叠后仍超预算严禁二次循环折叠”）；
     * 仅当可折叠前序 `head_msgs` 为空（如消息条数不足或受保护尾部配对链已覆盖全部消息）时，跳过折叠不触发摘要调用、`folded_messages is None` 直接进入主调用；
  5. **完整响应映射与真实事件封套转发**：
     * 使用真实 `LLMResponse`（含 `stop_reason == "TOOL_CALLS"` 与非空 `tool_calls`）精确验证 `text -> content`、`thinking_log -> thinking_content`、`tool_calls -> tool_calls`、`stop_reason -> stop_reason`、`meta.usage -> usage`、`meta.profile_id -> provider_id`、`cached_tokens == 0`（明确为封版上游未上报时的兼容占位值，非真实零命中）与 `latency_ms` 映射无损；
     * 注入 `OrchestratorEventSinkPort` 时，验证收到真实合法 `OrchestratorEventDTO`（含非空 `event_id`、实例单调递增封套 `seq`、UTC `timestamp_iso`、`event_type == LLM_STREAM_CHUNK`、`is_critical_control is False` 及 `payload.chunk_seq == StreamEvent.seq`）；当 `event_sink.emit_event` 抛异常时安全隔离记脱敏警告，不中断主生成流程；未注入时安全退化为空操作。
* **对应验收批次**：`S5-A`。

---

### `AC-07`：阶段 ④ `ModelFactory` 可取消作用域、竞态防护、严格快速失败与生命周期验收
* **验收标准**：
  1. **取消句柄绑定、单活约束与必清空**：每次 `generate_step` 登记 `ManagedLlmCancelScope` 并于 `finally` 必解绑为 `None`；同一实例并发重入 `generate_step` 抛 `OrchestratorConfigError` 防句柄互相覆盖；
  2. **取消时效与 Provider 清理两阶段验收**：
     * **派发/唤醒时效**：调用 `scope.cancel("URGENT_HUMAN_INTERJECTION")`（含跨线程调用 `call_soon_threadsafe`）后，**100ms 内**完成取消信号派发并唤醒底层在途 Task 取消；
     * **清理完成后收敛**：在模拟慢速 Provider 延迟清理（如 150ms~300ms 清理退出，模拟 `agy` 子进程回收）后，返回结构化 `ModelStepOutcomeDTO(cancelled=True, cancel_reason="URGENT_HUMAN_INTERJECTION")` 且完成 `bind_llm_cancel_scope(None)` 解绑与资源回收；
     * **时序屏障竞态、两阶段对称双路径取消与线程边界必测项**：覆盖“绑定前已取消（在**可终止独立子进程**内运行并由父进程施加墙钟超时，验证无锁重入死锁、及时返回且底层 `Task.cancel()` 恰好调用一次）”“摘要折叠与主推理间隙取消（阻止主推理出站）”“重复取消保留首次原因”；在**摘要折叠与主推理两个阶段分别用屏障**验收上位《模块4内部接口说明.md》§5.2 双路径取消契约——① 作用域主动取消返回 `cancelled=True`（不抛 `CancelledError`）、② 纯外层 `task.cancel()` 清理后重抛 `CancelledError`、③ **对称双重取消（「作用域先取消 → Provider 清理中 → 外层再取消」与「外层先取消 → Provider 清理中 → 作用域再取消」）均保证对同一底层 Task 合计只派发一次 `cancel()`、绝不二次中断 Provider 清理，待清理完成后向调用方重抛 `CancelledError`**、④ **取消后清理抛错保护（摘要与主推理在收到外层取消后 Provider 清理抛出普通异常时，记脱敏警告且清理完成后仍优先传播 `CancelledError`）**；覆盖“无运行事件循环的外部线程调用 `bind_task`/`clear_task`（捕获 `RuntimeError` 转 `OrchestratorConfigError`）”“运行另一事件循环的外部线程调用 `bind_task`/`clear_task`（抛 `OrchestratorConfigError`）”以及“跨线程调用 `cancel()` 经 `call_soon_threadsafe(request_task_cancel_once, ...)` 安全生效”；
  3. **严格快速失败**：底层 `LLMGateway` 抛出任意 `Civ5LlmError` 子类（覆盖主推理与摘要折叠两阶段）时，原样向上透传，绝不吞掉异常或静默降级至 `mock`；
  4. **`aclose()` 有序关闭、等待者取消保护、排空异常隔离与已关闭网关拦截**：`aclose()` 幂等且并发共享同一受 `asyncio.shield` 保护的关闭任务；存在在途 `generate_step` 或真实分支在途 `evaluate_kev` 请求时，先经单次取消派发并等待全部在途请求彻底清理退出（隔离单条任务的 `CancelledError` 与清理期异常，绝不中断其余请求排空、登记移除与 `finally` 中底层 `LLMGateway.aclose()` 执行）；单测须覆盖：① 主推理与真实 Kev 在途时并发调用多个 `aclose()` 并取消其中一个等待者，验证共享关闭继续完成清理后关闭网关、其余等待者及后续重调 `aclose()` 均可安全汇合；② **Kev 对称取消屏障与清理抛错保护**（“调用方先取消 Kev → Provider 清理中 → `aclose()` 再触发”、“`aclose()` 先取消 Kev → Provider 清理中 → 调用方再取消”，以及“Kev 收到外层取消后 Provider 清理抛普通异常时记脱敏警告并仍优先传播 `CancelledError`”，均保证底层 Provider 仅收到一次取消且清理完整后网关才关闭）；③ **排空异常隔离**（某在途 Kev 清理失败抛异常时，其余在途请求仍正常排空且底层网关仍完成关闭）；④ **已关闭注入网关拦截**（传入已提前 `aclose()` 的注入 `LLMGateway` 调用 `evaluate_kev` 真实分支，断言抛 `ProviderUnavailableError` 且 Provider 工厂调用次数为 `0`）；关闭后拒绝任何新请求。
* **对应验收批次**：`S5-A`。

---

### `AC-08`：阶段 ④ `ModelFactory` 的 `evaluate_kev` 双模路由与角色热切换验收（`P4-D4`）
* **验收标准**：
  1. **角色映射与热切换**：`M4ModelRoleEnum` 精确映射（`TIER1_ADVISOR -> "TIER1_ADVISOR"`、`TIER2_CHIEF -> "TIER2_CHIEF"`、`KEV_JUDGE -> "JEV_COLDSTART"`）；`switch_role_model` 支持运行期原子热切并返回生效 `RouteTargetDTO`，非法角色抛 `OrchestratorConfigError`，非法目标规格透传网关异常且保持原路由零污染；`get_routing_snapshot()` 返回仅含 M4 三角色的只读快照副本；
  2. **`evaluate_kev` 分支 A（`mock` 确定性特征评估桩）**：
     * 针对 `ACTION_RANK` 与 `STEP_ESCALATION` 均返回 100% 合法 `KevEvalResultDTO`（`backend_used="kev_deterministic_stub"`、`confidence` 在 `[0.0, 1.0]`、零《文明 5》硬编码规则键依赖）；
     * 对业务输出字段（`scored_actions`、`selected_candidate_id`、`escalation_level`、`confidence`、`backend_used`，排除实时 `latency_ms`）断言同输入 100% 确定性；
     * 极端数值安全必测项：对 **`ACTION_RANK` 与 `STEP_ESCALATION` 两种任务**均覆盖纯非数值（`str`/`bool`）特征、超出浮点范围的正负大整数（如 `10**400`、`-10**400`，验证先饱和截断不抛 `OverflowError`）、极大有限浮点（`1e308`、`-1e308`）、混合特征输入及多候选同分按 `candidate_id` 字典序稳定破平；
  3. **`evaluate_kev` 分支 B（非 `mock` 网关结构化调用与完整路由快照一致性）**：
     * 使用真实 `LLMGateway` 与捕获完整 `LLMGenerateRequest` 的自定义测试 Provider，覆盖单段 Profile（无/有 `model_override`）、双段 Profile、含冒号模型名（如 `api:ollama:qwen3:8b`）场景；通过确定性同步屏障强制在入口 `router.resolve("JEV_COLDSTART")` 完成后、实际发起 `provider.generate()` 前通过真实路由器执行热切（并断言新路由已生效），显式断言单次 `evaluate_kev` 对 `router.resolve("JEV_COLDSTART")` 的调用次数严格为 `1`，且实际出站命中的 Provider Profile、`model_override`、`effort`、`enable_thinking` 100% 锁定为入口独立副本（无混合配置），以及 `system_prompt == KEV_EVAL_SYSTEM_PROMPT`、`response_model is KevEvalResultDTO`、`timeout_sec == config.kev_eval_timeout_sec`、`allow_mcp_tools is False`、`force_disable_mcp is True` 与 `ACTION_RANK` / `STEP_ESCALATION` 两类任务的请求序列化载荷完整无损；
     * 失败契约必测项：当 `parsed_model is None`、`task_type` 不一致、`ACTION_RANK` 下 `scored_actions` 或 `selected_candidate_id` 含请求外越界 `candidate_id`、或 **`STEP_ESCALATION` 下携带非空 `scored_actions` 或非空 `selected_candidate_id`** 时，一律抛出 `StructuredOutputError`（属于 `Civ5LlmError`）；底层网关异常原样透传。
* **对应验收批次**：`S5-A`。

---

### `AC-09`：代码可读性、100% 中文文档注释规范与 Codex 阶段评审闭环验收（`P4-D5`）
* **验收标准**：
  1. 全部 `orchestrator/foundation/*.py` 模块与 `tests/run_m4pkg4_tests.py` 均包含模块级中文 docstring（说明职责与依赖红线）；
  2. `orchestrator/foundation/*.py` 中所有公开类、公开方法、公开函数与数据类均具备有效中文 docstring（解释**做了什么**及**原因**），AST 自动化抽检覆盖率达到 **100%**；
  3. 计划阶段（`Plan`）及 `S1`~`S4` 每个编码子阶段均已完成 Codex `gpt-6.2-sol`（`medium`）评审闭环（全部评审记录可追溯于 [`M4-Pkg4任务进度.md`](M4-Pkg4任务进度.md) §七交接日志）。
* **对应验收批次**：`S5-A`。

---

### `AC-10`：独立一键验收脚本（全运行模式）与全仓上游零回归验收
* **验收标准**：
  1. `Civ5AgentBridge/tests/run_m4pkg4_tests.py` 支持自动切入 `.venv`、默认模式、`-k / --filter` 筛选（匹配用例通过返回 `0`，无匹配返回非零退出码）、`--strict-all` 与 `--with-regression` 模式；默认及 `--strict-all` 退出码严格为 `0`（阶段 1 AST 红线/禁止动态导入/零耦合/中文 docstring 审计全通 + 阶段 2 `tests/m4/foundation/` 全部 pytest 通过，零失败、零警告）；
  2. 上游全部历史验收套件 100% 零回归通过（退出码均为 `0`）：
     * `python Civ5AgentBridge/tests/run_m2_tests.py`
     * `python Civ5AgentBridge/tests/run_m3_tests.py`
     * `python Civ5AgentBridge/tests/run_m4p1_tests.py`
     * `python Civ5AgentBridge/tests/run_m4p2_tests.py`
     * `python Civ5AgentBridge/tests/run_m4c0_tests.py --strict-all`
     * `python Civ5AgentBridge/tests/run_m4pkg4_tests.py --with-regression`
  3. 在 `Civ5AgentBridge` 根目录执行 `.venv\Scripts\pytest.exe`（自动覆盖 `tests/m2`、`tests/m3`、`tests/m4` 含 `tests/m4/foundation`），全量退出码 `0`、零失败。
* **对应验收批次**：`S5-A`（`run_m4pkg4_tests.py` 各模式）+ `S5-B`（全仓上游零回归与根 `pytest`）。

---

### `AC-11`：基于起始基线提交的文件白名单与封版零侵入验收
* **验收标准**：
  1. 以 `Plan` 起始基线提交 **`c820b24`** 为锚点，同时执行 **`git -C Civ5AgentBridge log --name-status c820b24..HEAD`**（逐提交历史路径审计，防范中间提交先改后还原绕过）、`git -C Civ5AgentBridge diff --stat c820b24`（净差异审计）与 `git -C Civ5AgentBridge status --short --ignored=matching`（工作区与忽略残留审计）：
     * 已封版目录 `mod/`、`src/civ5_agent_console/mcp_server/`、`src/civ5_agent_console/llm_gateway/`、既有 `schemas/*.py` 与 `orchestrator/ports.py` **100% 零改动**（除非经用户显式批准变更申请并留痕）；
     * `pyproject.toml` 零非必要改动；
     * 自 `c820b24` 起全部新增与修改文件严格限定于 §一 交付白名单内；
  2. 核实运行全部测试后仓库 `Civ5AgentBridge/data/m4_foundation/` 无未跟踪或被忽略的测试污染残留文件。
* **对应验收批次**：`S5-B`。

---

### `AC-12`：阶段 ⑥ 结项结论、上位文档同步与《M4-Pkg4功能与调用接口说明书》交付验收
* **验收标准**：
  1. 交付 `Civ5AgentBridge/docs/M4/foundation/M4-Pkg4功能与调用接口说明书.md`，完整涵盖四大组件定位与排除边界、单写者与磁盘目录/配置项规范、全部公开类与方法签名/入参/返回值/异常契约、并发与 `aclose()` 生命周期注意事项及面向 `game_adapter`/`agent_graph`/`control_plane`/`M6-Lite`/`M5` 的标准调用指引；
  2. 核查上位 [`模块4设计进度.md`](../docs/模块4设计进度.md) 已将 `M4-Pkg4` 状态回写为 `✅ 已完成`、追加结项会话日志并在 §4.3 登记 `M4-SYNC-03`；核查 [`模块4内部接口说明.md`](../docs/模块4内部接口说明.md)（§3.1.3 在途标记清除边界、§3.1.4 取消传播对齐 §5.2 与 `cached_tokens` 兼容占位）与 [`模块4设计说明.md`](../docs/模块4设计说明.md)（§4.4 L212 / §5.3 L343 在途标记清除时序与 §4.5 L232 `cached_tokens` 兼容占位）已按 `M4-SYNC-03` 同步；
  3. 核查 [`M4-Pkg4任务进度.md`](M4-Pkg4任务进度.md) 中 `Plan` 与 `S1` ~ `S5` 全部标记 `✅ 已完成`、本文档 §四 `AC-01` ~ `AC-11` 全部签收 `✅ 通过` 且各会话交接日志完整，随后一次性签收本条 `AC-12`、将 `S6` 置为 `✅ 已完成` 并向用户出具正式结项结论报告。
* **对应验收批次**：`S6`。

---

## 三、 S5 全量验收测试执行命令清单（分批次）

> [!TIP]
> 除非显式标注 `Push-Location "Civ5AgentBridge"`，以下 PowerShell 命令均以工作区根目录 `C:\Users\Chen\Documents\My Games\Sid Meier's Civilization 5` 为当前工作目录执行。

### 批次 S5-A：`M4-Pkg4` 专项全量静态审计、多模式运行与契约对账（覆盖 `AC-01` ~ `AC-09`、`AC-10` 部分）
```powershell
# 1. 运行 M4-Pkg4 默认模式与严格全量模式（AST红线 + 禁止动态导入 + 零耦合 + 中文docstring + 全部foundation单测）
python "Civ5AgentBridge\tests\run_m4pkg4_tests.py"
python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" --strict-all

# 2. 验证 -k / --filter 筛选模式（命中返回 0，无匹配返回非零退出码）
python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" -k "MediaAssetStore"
python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" --filter "__nonexistent_case_should_fail__"  # 预期非零退出码

# 3. 单独以严格告警转错模式复核全部 M4-Pkg4 测试文件
& "Civ5AgentBridge\.venv\Scripts\pytest.exe" -v -W error "Civ5AgentBridge\tests\m4\foundation"
```

### 批次 S5-B：全仓上游零回归与基于 `c820b24` 的白名单/封版审计（覆盖 `AC-02`、`AC-10`、`AC-11`）
```powershell
# 1. 依次执行上游全量验收回归脚本与 Pkg4 回归联动模式（全部须退出码 0）
python "Civ5AgentBridge\tests\run_m2_tests.py"
python "Civ5AgentBridge\tests\run_m3_tests.py"
python "Civ5AgentBridge\tests\run_m4p1_tests.py"
python "Civ5AgentBridge\tests\run_m4p2_tests.py"
python "Civ5AgentBridge\tests\run_m4c0_tests.py" --strict-all
python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" --with-regression

# 2. 在仓库根目录运行默认 pytest（覆盖 tests/m2 + tests/m3 + tests/m4 全量）
Push-Location "Civ5AgentBridge"
& ".\.venv\Scripts\pytest.exe"
Pop-Location

# 3. 以 Plan 起始基线 c820b24 为锚点核查逐提交历史路径、净差异白名单、封版零改动与数据目录零测试残留
git -C "Civ5AgentBridge" log --name-status --format="=== %h %s ===" c820b24..HEAD
git -C "Civ5AgentBridge" diff --stat c820b24
git -C "Civ5AgentBridge" diff --stat c820b24 -- mod/ src/civ5_agent_console/mcp_server/ src/civ5_agent_console/llm_gateway/ src/civ5_agent_console/schemas/ src/civ5_agent_console/orchestrator/ports.py
git -C "Civ5AgentBridge" status --short --ignored=matching
```

---

## 四、 分会话验收证据签收表（`S5` / `S6` 阶段填写）

> 开发阶段（`S1` ~ `S4`）保持本表为 `⏳ 待验收`；进入 `S5-A` / `S5-B` / `S6` 后逐条实测填写，所有 12 项均达到 `✅ 通过` 方可宣告 `M4-Pkg4` 正式结项。

| 验收编号 | 验收条款概要 | 所属验收批次 | 验收状态 | 实测命令与证据摘要 | 签收会话 / 日期 |
| :---: | :--- | :---: | :---: | :--- | :---: |
| **`AC-01`** | 物理存储底座、Windows 路径安全、严格整数校验与受管原子落盘 | `S5-A` | `✅ 通过` | `run_m4pkg4_tests.py --strict-all -o cache_dir=.codex_pytest_cache_strict`：阶段 1 `5/5`，阶段 2 `206 passed`；覆盖路径、重解析点、整数、原子写入与持锁调度。 | `Session 5 / 2026-12-11` |
| **`AC-02`** | 静态 AST 红线审计（含 `__init__.py`）、零规则/UI 耦合与零 `fakes/` | `S5-A` / `S5-B` | `✅ 通过` | 两批次阶段 1 审计均为 `5/5`，扫描 6 个源码文件并以干净子进程核验核心包与 foundation 导入隔离。仓库内无 `tests/m4/fakes/`。 | `Session 5–7 / 2026-12-11` |
| **`AC-03`** | 阶段 ① `MediaAssetStore` 逐符号契约、发布权威与冷启动解析 | `S5-A` | `✅ 通过` | 严格全量 `206 passed`；`-k MediaAssetStore` 为 `29 passed, 177 deselected`；端口签名与异步属性逐符号对账通过。 | `Session 5 / 2026-12-11` |
| **`AC-04`** | 阶段 ② `HandoffStore` 记忆窗口、账本语义、整表替换与 8 域检索 | `S5-A` | `✅ 通过` | 严格全量 `206 passed`，覆盖账本、历史窗口、整表替换、关键词检索与隔离。 | `Session 5 / 2026-12-11` |
| **`AC-05`** | 阶段 ③ `TrajectoryLogger` 单文件原子重写、防短码漂移与在途时间窗 | `S5-A` | `✅ 通过` | 严格全量 `206 passed`，覆盖 JSONL 原子重写、N+1 回填、在途标记、纠偏双写、关闭排空与取消竞态。 | `Session 5 / 2026-12-11` |
| **`AC-06`** | 阶段 ④ `ModelFactory` 前缀锚定、延迟读图、LLM 摘要折叠与事件封套 | `S5-A` | `✅ 通过` | 严格全量 `206 passed`，覆盖前缀/记忆顺序、延迟读图、一次性摘要折叠、MCP 隔离、响应映射与事件封套。 | `Session 5 / 2026-12-11` |
| **`AC-07`** | 阶段 ④ `ModelFactory` 跨线程取消、两阶段时效、竞态防护与快速失败 | `S5-A` | `✅ 通过` | 严格全量 `206 passed`，覆盖跨线程取消、双路径取消屏障、100ms 派发、双重取消、快速失败与 `aclose()` 排空。 | `Session 5 / 2026-12-11` |
| **`AC-08`** | 阶段 ④ `ModelFactory` 的 `evaluate_kev` 溢出安全桩、失败异常与热切 | `S5-A` | `✅ 通过` | 严格全量 `206 passed`，覆盖 mock 桩溢出安全、结构化输出异常、路由快照、单次解析与热切一致性。 | `Session 5 / 2026-12-11` |
| **`AC-09`** | 100% 中文文档注释规范与 Codex 阶段评审闭环 | `S5-A` | `✅ 通过` | 阶段 1 审计核验 6 个源码文件、51 个公开符号，中文 docstring `100%`；Plan 与 S1~S4 评审闭环记录已存在。 | `Session 5 / 2026-12-11` |
| **`AC-10`** | 独立 `run_m4pkg4_tests.py`（全模式）与全仓上游/根 `pytest` 零回归 | `S5-A` / `S5-B` | `✅ 通过` | S5-A 默认与严格模式各 `206 passed`，命中过滤退出 `0`、无匹配退出 `1`。P4-CR-01 修复后，S5-B 五个独立上游脚本、`--with-regression` 与根默认 pytest 均退出 `0`。联动静态审计 `5/5`、专项 `206 passed`、五套上游回归通过，根 pytest `669 passed`。 | `Session 5–7 / 2026-12-11` |
| **`AC-11`** | 基于 `c820b24` 的文件白名单、封版零侵入与数据目录零污染 | `S5-B` | `✅ 通过` | 审计 `c820b24..70a61f1` 的 5 个提交、净差异、未跟踪文件及忽略项。14 个路径落在原交付白名单，另外 2 个历史测试文件经 P4-CR-01 批准。封版目录、`ports.py` 和 `pyproject.toml` 历史及净差异为空，`data/m4_foundation/` 无测试残留。 | `Session 6–7 / 2026-12-11` |
| **`AC-12`** | 阶段 ⑥ 结项结论、上位文档与 `M4-SYNC-03` 同步及说明书交付 | `S6` | `✅ 通过` | 已交付《`M4-Pkg4功能与调用接口说明书.md`》并按 `M4-SYNC-03` 同步《模块4内部接口说明.md》与《模块4设计说明.md》，经 Codex `gpt-6.2-sol`（`high`）第 3 轮异构全量复审 `VERDICT: PASS`（`0×P0 / 0×P1 / 0×P2`，基线 `70a61f1`，并复跑 30 项定向单测通过）；已同步更新上位《模块4设计进度.md》（`M4-Pkg4 ✅`、`M4-SYNC-03` 与结项日志）、《M4-Pkg4任务进度.md》（`S6 ✅` 与 `Session 8` 交接卡片）并出具正式结项结论。 | `Session 8 / 2026-12-12` |

---

## 五、 受控修订审批记录表

| 版本 | 日期 | 变更来源与用户审批依据 | 修订摘要 |
| :---: | :---: | :--- | :--- |
| **`v1.0-rc1`** | 2026-12-11 | 计划阶段 `/grill-me`（`P4-D1` ~ `P4-D5`）初稿编制 | 初始候选基线，`AC-01` ~ `AC-12` 及 `S5-A`/`S5-B`/`S6` 验收流程 |
| **`v1.0-rc2`** | 2026-12-11 | 采纳第 1 轮 Codex `gpt-6.2-sol`（`medium`）评审全部 15 项意见（2×P0 + 10×P1 + 3×P2） | 修正 `persist_tier3_run` 在途标记清除边界（增补 `M4-SYNC-03` 与故障注入）、拆分 `AC-07.2` 取消派发 100ms 与 Provider 延迟清理指标、补全跨线程取消/单活约束/受管持锁 I/O/Windows 路径与严格整数校验/折叠边界与配对链/网关与事件封套映射/Kev 溢出安全与 `StructuredOutputError`/回填防短码漂移/非法媒体 ID 占位异常/基线提交 `c820b24` 审计与 `S5` 全运行模式清单 |
| **`v1.0-rc3`** | 2026-12-11 | 采纳第 2 轮 Codex `gpt-6.2-sol`（`medium`）全量复审 2 项 P1 | 明确区分主推理/摘要折叠（透传 `workspace_scope`/`task_id` 与对应 `timeout_sec`）与 `evaluate_kev`（按端口契约传 `timeout_sec`）的出站上下文参数；明确 `ManagedLlmCancelScope.bind_task`/`clear_task` 仅限所属事件循环线程调用并增补线程边界校验与验收用例 |
| **`v1.0-rc4`** | 2026-12-11 | 采纳第 3 轮 Codex `gpt-6.2-sol`（`medium`）全量复审 3 项 P1 | `AC-08` 分支 B 补齐 `timeout_sec == config.kev_eval_timeout_sec` 显式断言；`ManagedLlmCancelScope.bind_task`/`clear_task` 明确捕获 `get_running_loop()` `RuntimeError` 转 `OrchestratorConfigError` 并覆盖无运行循环与另一循环两类非所属线程用例；明确双路径取消对齐上位《模块4内部接口说明.md》§5.2 并纳入 `S6` `M4-SYNC-03` 同步 §3.1.4 |
| **`v1.0-rc5`** | 2026-12-11 | 采纳第 4 轮 Codex `gpt-6.2-sol`（`medium`）全量复审 8×P1 + 2×P2 | `evaluate_kev` 完整传递 `model_override`/`effort`/`enable_thinking` 与序列化载荷并用真实网关验真；摘要与主推理共用 `_run_cancellable_gateway_call` 保护 Provider 清理不被双重取消中断；双 `aclose()` 共享排空并收束在途 Kev；Windows 重解析点/Junction 检测与 `encode_game_dir_name` 大小写无碰撞隔离；`M4-SYNC-03` 扩展同步《模块4设计说明.md》与 `cached_tokens` 兼容占位裁定；Kev 桩增加 `10**400` 饱和截断；`AC-06.5` 补齐 `tool_calls`/`stop_reason` 断言并统一 Plan 退出与 S1 进入冻结口径 |
| **`v1.0-rc6`** | 2026-12-11 | 采纳第 5 轮 Codex `gpt-6.2-sol`（`medium`）全量复审 4×P1 + 2×P2 | `encode_game_dir_name` 改用 100% 可逆零碰撞纯小写 Base32 编码（统一 `<game_dir>` 表述）并在三 Store 增补实测碰撞对隔离验收；`ManagedLlmCancelScope` 增设同步 `_task_cancel_dispatched` 封堵“外层先取消→作用域后取消”二次中断；`ModelFactory.aclose()` 共享任务增加 `asyncio.shield` 等待者取消保护；明确兼容封版 `parse_target_spec` 的单/双段 Profile ID 路由透传边界并在 `AC-08.3` 补齐 `system_prompt`、`response_model` 与单/双段/含冒号模型名用例 |
| **`v1.0-rc7`** | 2026-12-11 | 采纳第 6 轮 Codex `gpt-6.2-sol`（`medium`）全量复审唯一 P2 | 统一清理 `M4-Pkg4任务进度.md` §二 `P4-D3` 中最后 1 处 `<game_id>` 物理路径表述为 `<game_dir>`，全文零残留 |
| **`v1.0-rc8`** | 2026-12-11 | 采纳第 7 轮 Codex `gpt-6.2-sol`（`medium`）全量复审唯一 P1 | `evaluate_kev` 真实分支改为基于入口冻结快照直接通过公开 `gateway.registry.get_or_create(profile, gateway.config)` + 冻结 `LLMGenerateRequest` 执行（零二次路由解析、零侵入封版网关、彻底消除单段 Profile + `model_override` 并发热切混合配置），并在 `AC-08.3` 增补确定性屏障热切验收用例 |
| **`v1.0-rc9`** | 2026-12-11 | 采纳第 8 轮 Codex `gpt-6.2-sol`（`medium`）全量复审 6×P1 + 2×P2 | Kev 直调前经 `await gateway.__aenter__()` 校验关闭并明确网关独占所有权；Kev 共享 `shield` 与单次取消派发并在清理彻底完成后移出登记；`STEP_ESCALATION` 严格拒绝任何候选输出；`resolve_foundation_root` 仅词法绝对化保留原始链接供 `lstat` 检测；`AC-04.3` 明确账本与历史独立取值；轨迹去重重试保留已落盘派生字段；`AC-08.3` 显式断言 `router.resolve` 仅调用 1 次并修正“独立路由目标副本”表述；回填 `unit_hp` 按类型分支计算免 `10**400` 溢出 |
| **`v1.0-rc10`** | 2026-12-11 | 采纳第 9-R 轮 Codex `gpt-6.2-sol`（`medium`）全量复审 2×P1 + 2×P2 | 归一化前拦截显式 `root_dir` 含 `..` 且自盘符起逐级检查祖先段重解析点；`ModelFactory.aclose()` 排空隔离单条在途任务 `CancelledError`/清理异常并在 `finally` 必关网关；`AC-05.5` 补齐 `next_turn_hp_delta == snap.hp - 10**400` 精确落盘断言；统一摘要折叠跳过条件并覆盖“不可折叠部分超预算且前序非空”用例 |
| **`v1.0-rc11`** | 2026-12-11 | 采纳第 10 轮 Codex `gpt-6.2-sol`（`medium`）全量复审 2×P1 | `ManagedLlmCancelScope.bind_task` 释放非重入 `self._lock` 后再调用 `request_task_cancel_once(task)` 彻底消除“绑定前已取消”死锁（`AC-07.2` 增补有界超时断言）；`resolve_foundation_root` 显式拒绝 Windows 盘符相对路径如 `D:store`（`AC-01.2` 增补负向用例） |
| **`v1.0-rc12`** | 2026-12-11 | 采纳第 11 轮 Codex `gpt-6.2-sol`（`medium`）全量复审 3×P1 + 2×P2，并通过第 12 轮全量复审 `VERDICT: PASS` | `AC-07.2` 死锁回归用例改用可终止独立子进程 + 父进程墙钟超时；主推理/摘要/Kev 取消等待统一先收集终态防外层取消被清理异常覆盖；`ManagedLockedIoExecutor.aclose_and_drain` 用 `return_exceptions=True` 隔离单条写盘失败继续排空；`cancel()` 跨线程回调统一复用 `request_task_cancel_once`；`AC-11` 与 `S5-B` 增补 `git log --name-status c820b24..HEAD` 逐提交路径审计 |
| **`v1.0`** | 2026-12-11 | Codex `gpt-6.2-sol`（`medium`）第 12 轮全量复审 `PASS` + 用户显式书面确认正式冻结 | 基于 `v1.0-rc12` 正式冻结生效，锁定 `AC-01` ~ `AC-12` 全部刚性验收条款及 `S5-A`/`S5-B`/`S6` 验收结项流程，后续开发与验收阶段严禁擅自修改 |
| **`v1.0 / P4-CR-01`** | 2026-12-11 | 用户明确批准 `P4-CR-01` 并要求复跑验收 | `AC-11` 路径审计纳入本次两个已批准的测试文件 `tests/m3/test_agy_provider.py` 和 `tests/m4/test_p2_stage3_agy_cli.py`。仅修复伪 CLI 的启动就绪与 PID 时序。沿用冻结条款正文及原验收命令。 |

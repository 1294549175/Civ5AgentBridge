# M4-Pkg1-S4A E6/E7 遗留 P2 问题回归与闭环计划

> **定位**：跨会话闭环执行指导书（高密度精简版）。业务源码与测试路径均相对 `Civ5AgentBridge/`，简写 `GA` = `src/civ5_agent_console/orchestrator/game_adapter`，`GT` = `tests/m4/game_adapter`。

---

## 一、 范围、原则与治理硬前置

* **一句话目标**：以最小受控改动闭环 `M4-Pkg1-S4A` `E6` 阶段留痕的全部 **5 组 28 项** P2 非阻断观察（`E7` 阶段零 P2 新增），在零破坏既有 `3745 + 11` 个测试项/节点与 12 条禁忌项的前提下，重冻 `$s4aCand` 并通过全量五命令及 `H1` 守卫后交接 `V1`。
* **明确排除**：`E3-OBS-01`（跨包已封版 `M4-Pkg4`）、`E3-OBS-02`（并发冷启动 teardown 环境抖动）均非 `E6/E7` 产物且属白名单外/非产品缺陷，不纳入本计划。
* **处置原则**：① 仅对真实边缘防御缺口改代码并补测（6 项）；② 对已被既有单测锁定的设计行为只精确化 docstring、绝不逆改实现（21 项）；③ 无收益的导入期硬编码断言做合理豁免+注释微调（1 项）。
* **治理审批结论（已于 2026-12-20 获用户批准，可直接启动 `F1`）**：
  1. **源码改动与 `$s4aCand` 重建（已批准）**：已批准按本计划修改 `GA/*.py` 与 `GT/*.py`（超出 `S4A-D3` 预授权范围），并按 [`M4-Pkg1-S4A任务进度.md`](M4-Pkg1-S4A任务进度.md) §3.1/§3.2 走受控返工重建 `$s4aCand`（记入 §五 表 5.2/5.3）。
  2. **计划/交接文档与 `H1 C` 边界（已裁定：纳入新 `$s4aCand` 仓内基线）**：本计划与 `F1~F4` 交接/附录文档统一在 `F4` 重冻新 `$s4aCand` 前提交进仓并纳入新候选版基线；严禁在重冻后滞留未跟踪/漂移文件触发 `H1 C` 失败（`H1 C` 仅排除 `M4-Pkg1-S4A任务进度.md`）。

---

## 二、 E6/E7 P2 问题台账与处置评估（共 28 项；E7 = 0 项）

> 处置类型缩写：`改代码+补测`（6 项）｜`改文档`（21 项，仅改源码 docstring）｜`豁免+微调`（1 项）。所有原编号引自 `M4-Pkg1-S4A任务进度.md` §5.1。

| 编号 / 出处 | 位置（相对 `GA/`） | 核心现象 | 核实根因 | 处置类型 | 最小闭环要点 | 归属包 | 验收标准 |
| :--- | :--- | :--- | :--- | :---: | :--- | :---: | :--- |
| `E6-OBS-01.1`<br>(`E6-2`) | `config.py:6,573-579` | `StdioTransportConfig(args=None/1)` 抛 `TypeError` 而非 `OrchestratorConfigError` | 仅拦 `str/bytes`，未拦非 `Sequence`/不可迭代对象 | `改代码+补测` | 拦截 `not isinstance(args, Sequence)` 统一转 `OrchestratorConfigError`；`test_layer0_config_protocol.py` 尾部补测 | `F1` | `args=None/1/{}` 均抛 `OrchestratorConfigError(field="args")`；L0 全绿 |
| `E6-OBS-01.2`<br>(`E6-2`) | `protocol.py:1192` | 称“所有对外文本已脱敏”，与 L186 成功 `raw_payload` 无损保留冲突 | 成功载荷无损与 `CONFIRM_REQUIRED` 保留令牌为 `AC-04` 硬契约，仅措辞偏宽 | `改文档` | 收紧 L1192 明确脱敏范围为错误/拒绝/故障及诊断出口，标注成功载荷与合法令牌例外 | `F1` | docstring 与 L186/`AC-04` 一致，行为零变化 |
| `E6-OBS-02.1`<br>(`E6-3`) | `hex_geometry.py:59` | `ViewportTransform` 直接构造未冻结两张 `Mapping` | 仅 `build_viewport` 包装了 `MappingProxyType`，类缺 `__post_init__` | `改代码+补测` | 增 `__post_init__` 校验 `Mapping` 并以 `MappingProxyType(dict(...))` 冻结；`test_layer1_renderer_legend.py` 尾部补测 | `F1` | 直接传可变 `dict` 构造后原地改原字典不影响实例，对 `MappingProxyType` 映射做原地写入抛 `TypeError` |
| `E6-OBS-02.2`<br>(`E6-3`) | `short_codes.py:594` | 永久占号间隙可间接反映历史分配，与“历史占号不泄露”字面有歧义 | 同局永久占号不复用为 `AC-05` 刚性需求，本意指不输出隐藏/退场条目 | `改文档` | 精确化为“仅输出当前活跃实体，不输出隐藏/退场条目；粘性占号间隙属契约预期” | `F1` | 表述准确无歧义；L1 短码测试零回归 |
| `E6-OBS-02.3`<br>(`E6-3`) | `map_renderer.py:1064` | `render_map` 未说明未请求徽标层时走 `_unbadged_entries` | L1114-1139 按是否请求 `SHORT_CODE_BADGES` 分流，注释概括过简 | `改文档` | 补明请求徽标层按像素贡献裁剪、未请求时按可见视口发布 `_unbadged_entries` | `F1` | docstring 与 L1114-1139 分支 1:1 对齐 |
| `E6-OBS-02.4`<br>(`E6-3`) | `perception.py:502` | 类注释未说明 `put_png` 外部资产写入副作用边界 | `_picture` 在提交缓存前调用注入的 `put_png`，取消/故障不发布但可能已写外置 PNG | `改文档` | 补明通过 `MediaAssetStorePort.put_png` 落盘的外部副作用边界 | `F1` | 准确界定“不发布半成品缓存”与“外部存储写入”边界 |
| `E6-OBS-02.5`<br>(`E6-3`) | `perception.py:720` | `inspect_local_map` “默认零往返”未限定仅指游戏会话往返 | `refresh_tiles=False` 零 MCP 往返，但仍调用 `put_png` 落盘 | `改文档` | 改为“默认零 MCP 游戏会话往返（复用缓存重绘并落盘新局部图）” | `F1` | docstring 与 L738-742 实际调用一致 |
| `E6-OBS-03.1`<br>(`E6-4A`) | 通道 A 非写 9 文件模块头 | 9 模块 docstring 未逐项列明禁导清单（AST 实际 0 禁导） | S3 仅写职责摘要，未统一附 Layer 2 依赖边界说明 | `改文档` | 为 9 文件模块头统一补充精炼“依赖红线”段（与 AST 审计口径一致） | `F2` | 9 文件均含职责+依赖红线；AST 审计 12/12 通过 |
| `E6-OBS-03.2`<br>(`E6-4A`) | `layer2_entities.py:99` | 声称“仅凭确认回执继承”，实际缺字段时补读一次概览 | L122-123 在缺 `unit_after`/`upgraded_unit_id` 时单次只读补读 `get_turn_overview` | `改文档` | 明确“以确认回执为准；仅缺目标字段时允许单次只读补读概览填空，冲突即抛故障” | `F2` | docstring 与 L115-135 逻辑一致 |
| `E6-OBS-03.3`<br>(`E6-4A`) | `layer2_blockers.py:425,454` | 捕获全部 `GameAdapterFaultError` 回退原生编号，与“绝不静默吞错”不符 | `require_cache` 仅在关闭/故障时抛 `ADAPTER_UNAVAILABLE`（需兼容关闭期在途收尾），宽捕获过大 | `改代码+补测` | 仅对 `ValueError` 及 `ADAPTER_UNAVAILABLE` 回落 `raw_id`，其余 `GameAdapterFaultError` 透传；更新 L425 注释并在 `test_layer2_blockers.py` 补测 | `F2` | `ADAPTER_UNAVAILABLE` 回落 `raw_id`，其他故障码原样抛出；既有阻塞套全绿 |
| `E6-OBS-03.4`<br>(`E6-4A`) | `layer2_blockers.py:589` | `deduplicate_blockers` 称“返回隔离的新列表”，未说明元素引用共享 | `TurnBlockerSummaryDTO` 非 frozen，L604 仅浅拷贝外层 `list`；上层发布已做深拷贝 | `改文档` | 明确“返回全新外层列表（浅拷贝），元素沿用原 DTO 引用” | `F2` | docstring 诚实反映浅拷贝语义，无性能/兼容回归 |
| `E6-OBS-03.5`<br>(`E6-4A`) | `layer2_snapshots.py:200`<br>`layer2_tail_sync.py:104` | 切档后排队请求遇 `STALE_BRANCH` 仍可能返回旧 `READY` 深副本 | **既有测试锁定设计**（`test_layer2_tail_sync.py:283` 明确断言旧分支已 `READY` 重复请求取深副本，严禁改行为） | `改文档` | 两处同步注明“切分支拒绝未决排队请求入场；若原回合已先达 `READY`，同基线排队重复请求仅返回既有 `READY` 深副本、零新下行” | `F2` | 与 `test_layer2_tail_sync.py:283/318/343` 断言 100% 一致 |
| `E6-OBS-03.6`<br>(`E6-4A`) | `layer2_tail_sync.py:135` | `BLOCKED` 重入时先重扫阻塞，有阻塞则延后核对 `after_turn_seq` | **既有测试锁定轨迹**（`test_layer2_tail_sync.py:389-404` 锁定先 `*scan` 再核对基线，严禁改顺序） | `改文档` | 在 `_run_in_operation` 与 `_recheck_blocked_baseline_in_operation` 注明“阻塞态重入先只读重扫，清障后再核对基线与 `after_turn_seq`” | `F2` | 调用轨迹零变更，docstring 完整交代时序 |
| `E6-OBS-03.7`<br>(`E6-4A`) | `layer2_tail_payloads.py:45`<br>`layer2_tail_reads.py:272` | 极大有限超时（如 `sys.float_info.max`）通过入口校验，但在等待层加余量溢出抛 `ValueError` | 入口 `validate_tail_arguments` 未预检传输余量有限性，可能拖到 `end_turn` 提交后逃逸 `ValueError` | `改代码+补测` | 将 `_TRANSPORT_TIMEOUT_MARGIN_SEC` 单源共享至入口校验，预检 `max(timeout + margin, nextafter(timeout, inf))` 有限；`test_layer2_tail_payloads.py` 尾部补测 | `F2` | `sys.float_info.max` 在入锁与写提交前即抛 `ValueError`，合法大超时不受影响 |
| `E6-OBS-03.8`<br>(`E6-4A`) | `layer2_tail_payloads.py:313,346`<br>`layer2_tail_reads.py:111` | 外交弹窗“原基线”与收尾提交基线术语歧义 | L346 用同步回合身份 `turn.turn_seq` 生成稳定 `prompt_id`，L111 读桥接现时 `turn_overview_auto_seq` | `改文档` | L313 改称“当前已同步回合身份（`game_id/turn_number/turn_seq`）”，与 L112“桥接显式收尾基线序号”区分 | `F2` | 两处术语界限清晰，逻辑零变化 |
| `E6-OBS-04.1`<br>(`E6-4B`) | 通道 A 写路由/确认/故障 5 文件模块头 | 5 模块未逐项列明禁导清单，前 3 文件仅 1 行（AST 0 禁导、0 `HighRiskGrantDTO`） | S3 写通道模块头未统一补全依赖边界红线 | `改文档` | 为 5 文件模块头统一补齐职责与依赖红线（含禁 `HighRiskGrantDTO`/禁授权耦合） | `F2` | 5 文件均含职责+红线；AST 零违规 |
| `E6-OBS-04.2`<br>(`E6-4B`) | `layer2_write_confirm.py:114` | `WriteDispatchRequest` 称“不可变”，但 `arguments` 浅冻结可变 | `ensure_pure_json_payload` 要求严格原生 `dict`（不可改 `MappingProxyType`），且内核执行前会深拷贝并支持本地前拒非法入参 | `改文档` | 明确“顶层字段浅冻结；`arguments` 按严格原生 `dict` 契约传递，内核执行期深拷贝隔离” | `F2` | 不破坏 `ensure_pure_json_payload` 与本地前拒测试 |
| `E6-OBS-04.3`<br>(`E6-4B`) | `layer2_write_faults.py:131` | `WriteSettlementVerdict.delta_observation` 为可变 `dict` | `redact_write_data` 仅展开严格原生 `dict`（将 `MappingProxyType` 视为未知对象占位），严禁改代理类型 | `改文档` | 明确“顶层浅冻结；`delta_observation` 为严格原生纯 JSON `dict`，出站时由内核递归脱敏并生成新副本” | `F2` | 不破坏 `redact_write_data` 契约 |
| `E6-OBS-04.4`<br>(`E6-4B`) | `layer2_write_faults.py:38` | 模块内无 8 类高危域基数断言 | 常量动态源自 `HighRiskDomainEnum`，`test_layer2_write_faults.py:222` 已锁定 `== 8`；且 `-O` 会剥离 `assert` | `豁免+微调` | 豁免模块导入期硬编码断言；L39 注释微调为“与 `HighRiskDomainEnum` 1:1 对应（当前 8 类，基数由单测锁定）” | `F2` | 注释准确，既有 L222 断言保持有效 |
| `E6-OBS-04.5`<br>(`E6-4B`) | `layer2_write_confirm.py:135` | `WriteExecutionResult` 称“记录结算三态”，实际正常返回仅两态 | `AMBIGUOUS_FAULT` 统一抛 `GameAdapterFaultError`（Fail-Closed），不返回本结构 | `改文档` | 明确“正常返回仅承载 `COMMITTED`/`ZERO_SIDE_EFFECT_REJECTED` 两态；`AMBIGUOUS_FAULT` 统一抛故障异常” | `F2` | docstring 与内核返回契约一致 |
| `E6-OBS-04.6`<br>(`E6-4B`) | `layer2_write_faults.py:1269` | `collect_state_secrets` 称“所有非空”，实际过滤纯空白串 | `_normalize_secrets` 过滤纯空白串以防误替换普通空格，属正确设计 | `改文档` | 将“非空字符串凭据”改为“非空白字符串凭据（忽略空串与纯空白串）” | `F2` | docstring 与 `_normalize_secrets` 一致 |
| `E6-OBS-05.1`<br>(`E6-5`) | 通道 B 8 文件模块头 | 8 模块仅 1 行，未展开禁导清单及辅助依赖边界（AST 103 导入、0 禁导） | S3 通道 B 模块头过于简略 | `改文档` | 为 8 文件模块头统一补齐只读零写职责与依赖/禁导红线 | `F3` | 8 文件均含职责+红线；AST 审计通过 |
| `E6-OBS-05.2`<br>(`E6-5`) | `layer2_deal_eval_params.py:1` | “并在写入前净化其参数”措辞易误解为写操作 | 该模块仅服务只读外交询价，强制 `evaluate_only=True` | `改文档` | 改为“并在下行发往只读外交询价前净化参数（强制 `evaluate_only=True`、剥离 `confirm_token`，绝不签约写入）” | `F3` | 消除“写入”歧义 |
| `E6-OBS-05.3`<br>(`E6-5`) | `layer2_read_tools.py:119` | `__init__` 未说明无扩展 25 项 / 成对扩展 27 项构造条件 | L83-84 强制扩展为空或成对注册，注释未写明 | `改文档` | 补明空 `extensions` 暴露 25 项原生查询；非空须成对注册 `inspect_local_map` + `evaluate_diplomatic_deal` 构成 27 项 | `F3` | docstring 与 `_register_extensions` 规则一致 |
| `E6-OBS-05.4`<br>(`E6-5`) | `layer2_read_tools.py:190` | `invoke_tool` 先 `deepcopy(dict(arguments))` 后做原生容器检查 | `deepcopy` 可触发自定义 `__deepcopy__` 绕过（如自定义序列变 `list`）或使不可拷贝对象误归 `READ_TOOL_FAILED`(`is_infra_fault=True`) | `改代码+补测` | 新增严格纯 JSON 原生克隆助手 `_clone_native_read_arguments` 替代 `deepcopy`（对齐 `ensure_pure_json_payload`：统一拒绝 `tuple`、嵌套 `MappingProxyType`、非有限浮点、非原生对象/非字符串键/环引用/超深嵌套，保留合法 DAG 共享引用）；`test_layer2_read_tools.py` 尾部补测 | `F3` | 自定义 `__deepcopy__`/不可拷贝对象/`tuple`（原生与扩展一致）/嵌套 `MappingProxyType`/环引用/超深嵌套/非有限浮点均返回 `INVALID_PAYLOAD`（`is_infra_fault=False`）且不触发 `__deepcopy__`，合法 DAG 共享引用独立克隆通过；通道 B 全绿 |
| `E6-OBS-05.5`<br>(`E6-5`) | `layer2_read_payloads.py:210,228` | `project_native_result` 的 `OK` 分支未再排除冲突字段 | 直接信任协议层输出，未防御手工构造 `kind=OK` 同时带 `confirm_required`/`read_only_blocked`/`tool_error` | `改代码+补测` | L228 补互斥检查，任一冲突字段非 `None` 即抛 `_protocol_fault`；`test_layer2_read_payloads.py` 尾部补测 | `F3` | `OK` 携任一冲突字段均抛协议故障；通道 B 全绿 |
| `E6-OBS-05.6`<br>(`E6-5`) | `layer2_read_payloads.py:138` | `_strip_operational_keys` 未限定仅用于桥接/等待内嵌 DTO | 仅被 `_project_optional_dto` 调用，其余 23 项由纯游戏 DTO 约束无运维键 | `改文档` | 补明仅用于 `_project_optional_dto` 裁剪 `get_bridge_status`/`wait_for_next_turn` 内嵌 DTO 运维键 | `F3` | docstring 与调用点一致 |
| `E6-OBS-05.7`<br>(`E6-5`) | `layer2_read_tools.py:175` | 标识校验在 `try` 外抛 `ValueError` 未在 `invoke_tool` docstring 注明 | **既有测试锁定行为**（`test_layer2_read_tools.py:268`，无合法 `call_id/tool_name` 无法建回执，严禁吞错） | `改文档` | 在 L174 注明“回执前校验 `tool_call` 与非空无空白 `call_id/tool_name`，非法直接抛 `ValueError`；其余业务/故障均封装回执，`CancelledError` 透传” | `F3` | 与 `test_layer2_read_tools.py:268` 一致 |

### 2.1 预计修改/新增代码符号规格（仅 6 项改代码条目，供审批审查）

| 条目 | 目标模块与符号签名 | 主要工作与输入输出契约 |
| :--- | :--- | :--- |
| `01.1` | `config.py`：`StdioTransportConfig.__post_init__(self) -> None`（修改） | 在迭代 `self.args` 前增加 `isinstance(self.args, (str, bytes, bytearray)) or not isinstance(self.args, Sequence)` 校验，命中即抛脱敏 `OrchestratorConfigError(details={"field": "args"})`；合法 `Sequence[str]` 行为不变。 |
| `02.1` | `hex_geometry.py`：`ViewportTransform.__post_init__(self) -> None`（新增） | 校验 `unwrapped_to_canonical` 与 `canonical_to_unwrapped` 均为 `Mapping`（否则抛 `ValueError`），以 `object.__setattr__` 各自浅复制并包装为 `MappingProxyType(dict(...))`，彻底切断外部字典别名。 |
| `03.3` | `layer2_blockers.py`：`resolve_blocker_entity_ref(...) -> str \| int \| None`（修改） | 将 L454 `except (ValueError, GameAdapterFaultError)` 拆分为：`ValueError` 回落 `raw_id`；`GameAdapterFaultError` 仅在 `exc.fault.code == "ADAPTER_UNAVAILABLE"` 时回落 `raw_id`，其余故障码原样重抛。 |
| `03.7` | `layer2_tail_payloads.py`：`TAIL_WAIT_TRANSPORT_MARGIN_SEC: float = 2.0`（**F2 实施注意**：须将 `layer2_tail_reads.py:39` 现有 `_TRANSPORT_TIMEOUT_MARGIN_SEC` 改为直接导入复用本常量，真正合并为单一来源，严禁并存两份 `= 2.0`）；`validate_tail_arguments(...) -> float`（修改） | 入口将 `timeout = float(wait_timeout_sec)` 后，同步校验 `math.isfinite(max(timeout + margin, math.nextafter(timeout, math.inf)))`；非有限即抛 `ValueError`，确保极端超时在入锁和 `end_turn` 提交前快速失败。 |
| `05.4` | `layer2_read_tools.py`：`_clone_native_read_arguments(arguments: Mapping[str, Any], *, max_depth: int = 128) -> dict[str, Any]`（新增私有函数，替换 L190 `deepcopy`） | 对齐 `ensure_pure_json_payload` 纯 JSON 契约：顶层仅接受原生 `dict` 或 `MappingProxyType`（非此两类直接拒绝；顶层 `MappingProxyType` 遍历异常转 `INVALID_PAYLOAD` 并 `from None` 防泄密）；内部采用显式迭代栈 + 进/出栈 `active_ids`，仅克隆严格原生 `dict`（严格 `str` 键）、`list` 与纯 JSON 标量（`str`/`int`/有限 `float`/`bool`/`None`），**统一拒绝 `tuple`、嵌套 `MappingProxyType`、非有限浮点、非原生对象、环引用及 `depth >= max_depth`**（同时允许非环共享引用 DAG 并克隆为独立副本）；违规统一抛 `ReadToolRejected("INVALID_PAYLOAD", ..., "请使用字符串键和纯 JSON 值，数值必须有限。")`，全程绝不触发 `__deepcopy__`。单测须覆盖原生/扩展对 `tuple` 一致拒绝、嵌套 `MappingProxyType`、合法 DAG 共享引用、环引用与超深嵌套边界。 |
| `05.5` | `layer2_read_payloads.py`：`project_native_result(...) -> ProjectedNativeRead`（修改） | 在 `outcome.kind is McpOutcomeKind.OK` 校验通过后、L228 前新增断言：若 `outcome.confirm_required`、`outcome.read_only_blocked` 或 `outcome.tool_error` 任一非 `None`，立即抛 `_protocol_fault(name, "原生只读 OK 回包不得携带冲突门控或错误字段。")`。 |

---

## 三、 后续会话包拆分与回归执行顺序

```mermaid
flowchart LR
    Gate["审批前置（已获批）：28项清单 + 纳入新基线"] --> F1["F1：L0+L1 闭环 (7项)"]
    F1 --> F2["F2：L2 通道 A 闭环 (14项)"]
    F2 --> F3["F3：L2 通道 B 闭环 (7项)"]
    F3 --> F4["F4：重冻 $s4aCand + 受影响复验 + E7 五命令总跑"]
    F4 --> V1["V1：独立只读全量验收"]
```

| 会话包 | 硬前置 | 输入范围（改动白名单） | 输出产物 | 确定性回归与门禁命令（工作区根目录执行） |
| :---: | :--- | :--- | :--- | :--- |
| **`F1`** | 已获用户批准 + 基于 `ai/s4a-e7` 切闭环分支 | `GA/{config,protocol,hex_geometry,short_codes,map_renderer,perception}.py`；尾部纯追加 `GT/{test_layer0_config_protocol,test_layer1_renderer_legend}.py` | `F1` 提交 + `F1` 交接/附录（记 `N_F1`） | 1. `$t = "Civ5AgentBridge\tests\m4\game_adapter"; & "Civ5AgentBridge\.venv\Scripts\pytest.exe" -p no:cacheprovider -v -W error @(Get-ChildItem "$t\test_layer0_*.py","$t\test_layer1_*.py" | Sort-Object Name | ForEach-Object FullName)`（展开为 7 文件：`test_layer0_{config_protocol,integration,session_unit}.py`、`test_layer1_{integration,perception_unit,renderer_legend,short_codes_digest}.py`）<br>2. AST 100% 中文 docstring 审计零遗漏<br>3. `git diff` 核验原测试零删改 |
| **`F2`** | `F1` 门禁全绿 | 通道 A 全部 14 个 `GA/layer2_*.py`；尾部纯追加 `GT/{test_layer2_blockers,test_layer2_tail_payloads}.py` | `F2` 提交 + `F2` 交接/附录（记 `N_F2`） | 1. `$t = "Civ5AgentBridge\tests\m4\game_adapter"; & "Civ5AgentBridge\.venv\Scripts\pytest.exe" -p no:cacheprovider -v -W error @(Get-ChildItem "$t\test_layer2_blockers.py","$t\test_layer2_tail_*.py","$t\test_layer2_t1_public_tail.py","$t\test_layer2_write_*.py","$t\test_layer2_t1_public_write_*.py","$t\test_layer2_t2_snapshot_switch.py","$t\test_layer2_t1_bundle_entities.py" | Sort-Object Name | ForEach-Object FullName)`（14 文件；注：docstring-only 文件由 AST 审计承载，无需全跑其单测）<br>2. AST 审计零遗漏 + `git diff` 核验零删改既有断言 |
| **`F3`** | `F2` 门禁全绿 | 通道 B 全部 8 个 `GA/layer2_*.py`；尾部纯追加 `GT/{test_layer2_read_tools,test_layer2_read_payloads}.py` | `F3` 提交 + `F3` 交接/附录（记 `N_F3`） | 1. `$t = "Civ5AgentBridge\tests\m4\game_adapter"; & "Civ5AgentBridge\.venv\Scripts\pytest.exe" -p no:cacheprovider -v -W error @(Get-ChildItem "$t\test_layer2_read_*.py","$t\test_layer2_e6_*.py","$t\test_layer2_e7_*.py","$t\test_layer2_t1_public_read_*.py","$t\test_layer2_t2_read_isolation.py" | Sort-Object Name | ForEach-Object FullName)`（14 文件）<br>2. AST 审计零遗漏 + `git diff` 核验零删改既有断言 |
| **`F4`** | `F3` 门禁全绿 + 本计划及 `F1~F4` 交接/附录在重冻前提交进仓 | 按受控返工回 `E1` 节点冻结新 `$s4aCand`；仅更新 `M4-Pkg1-S4A任务进度.md` 获准区（状态总览卡新 `$s4aCand`、§五 表 5.1/5.2/5.3、§六新证据、§七新交接窗口），冻结锚点段零改动 | 新 `$s4aCand` + `F4` 交接/附录 + 锁定交付 `V1` | 同一 `pwsh` 会话逐字按 `M4-Pkg1-S4A验收要求.md` §四 执行：<br>`C0` → `C1` → `C2` → `C3+` → `C3-` → `C4` → `H1 A/B/C`（用新 `$s4aCand`）。<br>刚性判据：`C1/C2/C4` 六方向零差集且总数严格等于 `3756 + N_fix`（51 文件不变）、`C3+` 命中 `>=3`、`C3-` 退出码 5 归一为 1、零警告、`data/` 263 文件零残留、独立 MCP 进程 `0`、冻结验收文档 SHA-256 精确匹配 `4B38C376…726D54A`。 |

> **关键防呆**：① 切分支后须先复核 `M4-Pkg1-S4A验收要求.md` 磁盘 SHA-256（防 Windows `autocrlf` 转 CRLF）；② 全程保持 `tests/m4/game_adapter/` 为原 51 个测试文件、严守 `S4A-D3` 6 项绝对禁止；③ 任何测试执行须用仓外 `--basetemp` 或清理临时产物，杜绝受审区出现 `??`。

---

## 四、 附带模板 1：后续会话包交接文档模板（精简正文版）

> **使用硬规范**：本交接文档正文**严禁**粘贴完整文件路径清单、40 位 commit 列表、大段测试日志或代码 diff；一切支撑证据一律写入配套附录，正文仅留关键结论与 `详见附录 §A1~§A4` 索引，目标控制在 **<= 60 行**。

```markdown
# M4-Pkg1-S4A-E6 闭环交接 — 会话包 <F1|F2|F3|F4>

* **包状态**：`<✅ 通过 | ⚠️ 阻塞 | 🔄 返工>`｜**基准/产出基线**：详见附录 §A1
* **本包目标**：<一句话说明本包承接的问题编号范围，如：闭环 E6-OBS-01（2 项）与 E6-OBS-02（5 项）>

## 1. 结论与变更摘要
* **覆盖统计**：完成 `<X/X>` 项（改代码+补测 `<a 项>` / 改文档 `<b 项>` / 豁免 `<c 项>`）；新增单测 `N_<包> = <k>`（既有断言零删改）。
* **关键决策与变更要点**（仅列影响下游或偏离预期的核心点，完整文件与符号清单详见附录 §A2）：
  1. `<问题编号>`：<一句话核心改法与生效边界>
  2. ...

## 2. 门禁结果摘要（命令原文与原始计数详见附录 §A3）
* **定向/全量单测**：`<PASS / FAIL>`（通过 `<M>` / 失败 `0` / 警告 `0`）
* **AST 与红线检查**：`<PASS / FAIL>`（docstring 覆盖 `100%` / 禁导 `0` / 51 文件不变）
* **守卫与环境洁净**：`H1` `<PASS / 不适用>`｜`data/` `<零写入 / 不适用（注明依据）>`｜独立 MCP 进程 `<0 / 不适用（注明依据）>`｜受审区 `??` = `0`

## 3. 遗留风险与下一包入口
* **遗留/需关注点**：`<无 / 简述风险与排查索引，详见附录 §A4>`
* **下一包（`<F2|F3|F4|V1>`）起手清单**：
  1. 基于 `main` 最新提交（已合入上一包结项成果，详见附录 §A1）切出临时工作分支继续执行，每个会话完成后均提交并合并回 `main`；
  2. 核对 `M4-Pkg1-S4A验收要求.md` 磁盘 SHA-256 防 `autocrlf` 漂移；
  3. 仅在需要追溯明细时按需读取本包附录 §A1~§A4，优先对照闭环计划 §二~§三推进。
```

---

## 五、 附带模板 2：后续会话包交接附录模板（按需检索版）

> **使用硬规范**：附录仅作证据归档与按需溯源，**非必要不整篇注入下一会话上下文**。各节编号 `§A1` ~ `§A4` 与模板 1 索引严格一一对应。

```markdown
# M4-Pkg1-S4A-E6 闭环交接附录 — 会话包 <F1|F2|F3|F4>

## 索引目录
| 章节 | 内容概要 | 对应交接正文引用 |
| :---: | :--- | :--- |
| **§A1** | 关键提交哈希、分支、版本基线与 `$s4aCand` 锚点 | 头部基线 / §3 下一包入口 |
| **§A2** | 变更文件清单、符号级改动摘要与新增测试节点名 | §1 变更摘要 |
| **§A3** | 回归命令原文、退出码、计数明细与仓外证据路径/SHA-256 | §2 门禁结果摘要 |
| **§A4** | 边缘场景排查记录、异议复核与补充说明 | §3 遗留风险 |

---

## §A1 关键哈希与版本基线
* **工作分支**：`<branch>`（分叉自 `<base_sha>`）
* **本包提交链**：`<sha1> <subject>`；`<sha2> <subject>`（结项 HEAD：`<head_40_sha>`）
* **候选版锚点**：原 `$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`｜新 `$s4aCand = <F4 填写或写"待 F4 重冻">`
* **冻结验收文档 SHA-256 核对**：`4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`（匹配 `YES`）

## §A2 变更文件与符号清单
| 文件路径（相对 `Civ5AgentBridge/`） | 变更类型 | 对应问题编号 | 修改/新增符号与行数概要（`+X/-Y`） |
| :--- | :---: | :---: | :--- |
| `<path>` | `改代码/改文档/补测` | `<E6-OBS-XX.Y>` | `<symbol> (+X/-Y)` |

* **新增测试节点清单（共 `N_<包> = <k>` 项，纯尾部追加）**：
  * `<test_file>::<test_node_id>`

## §A3 回归命令与证据摘要
| 序号 | 门禁项 | 执行命令（关键参数） | 退出码 | 关键计数 / 耗时 | 仓外日志路径或 SHA-256 |
| :---: | :--- | :--- | :---: | :--- | :--- |
| 1 | `<定向单测 / C1~C4 / H1>` | `<command>` | `0` | `<M passed, 0 warn, Xs>` | `<path / sha256 / 无>` |

* **环境洁净复核**：`data/` `<263→263（3,655,475 B，最新 2026-12-11） / 不适用（注明依据）>`；独立 `civ5-mcp|mcp_server` 进程 `<0→0 / 不适用（注明依据）>`；受审区 `??` = `0`。

## §A4 细节排查与补充说明
* **排查项 1（`<问题编号>`）**：<仅记录实际遇到的边界现象、验证方式与排除依据；若无则填"本包无额外异常排查项">
```

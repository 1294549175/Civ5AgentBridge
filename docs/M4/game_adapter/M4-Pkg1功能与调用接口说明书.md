# M4-Pkg1 游戏适配器子包（`orchestrator.game_adapter`）功能与调用接口说明书

> [!WARNING]
> **S3 阶段稿 · 待 S4 复验与 S5 定稿**
>
> 本文档当前为 **`M4-Pkg1-S3 V1` 阶段稿（第 1–4 章）**，对应基线 `da30e4e` 之后 S1 + S2 + S3 全量实现（含 E1–E7、T1、T2 及两批已签结特批 `E3-protocol` / `E7-mock-diplo`）。本稿供 S4-A 专项复验、S4-B 全仓审计及 S5 正式定稿与上位模块总表回写使用，尚未经 S4/S5 签收，**不得视为最终封版接口文档**。第 5–8 章为 V1-3b 续写占位，文中未决事项统一留待第 8 章收口。

## 文档控制信息

| 项目 | 内容 |
| :--- | :--- |
| 文档名称 | `M4-Pkg1功能与调用接口说明书`（阶段稿第 1–4 章） |
| 文档状态 | **S3 阶段稿 · 待 S4 复验与 S5 定稿** |
| 编写窗口 | `M4-Pkg1-S3 V1-3a`（L1 执行器） |
| 代码基线 | `da30e4e` 后 S1 + S2 + S3 全量实现；包内模块登记 31 个（Layer 0 = 3、Layer 1 = 6、Layer 2 = 22） |
| 依据文档 | [M4-Pkg1-S3任务进度.md](M4-Pkg1-S3任务进度.md) §三至§五（获批设计）、[M4-Pkg1-S3验收要求.md](M4-Pkg1-S3验收要求.md)（v1.1 再冻结）、[M4-Pkg1验收要求.md](M4-Pkg1验收要求.md)（v1.1） |
| 核验方式 | `.venv\Scripts\python.exe` 经 `inspect.signature`、`inspect.iscoroutinefunction`、`dataclasses.fields` 对公开导出、字段默认值与方法签名逐符号实测核对 |
| 章节范围 | 第 1–4 章（本次）；第 5–8 章（V1-3b 续写占位） |

---

## 1. 适用范围、阶段稿声明与架构边界

### 1.1 阶段稿声明

1. **本稿性质**：本文档是 `M4-Pkg1-S3 V1` 阶段产出的《M4-Pkg1功能与调用接口说明书》**阶段稿第 1–4 章**，文首及本节醒目标注「**S3 阶段稿 · 待 S4 复验与 S5 定稿**」。按 [M4-Pkg1-S3任务进度.md](M4-Pkg1-S3任务进度.md) §二，说明书标明阶段稿，覆盖配置、签名、异常、短码、视口、写与查询表、调用示例及未决边界；S4-A 重验专项，S4-B 负责全仓及选定基线审计，**S5 定稿与模块回写**，S3 不填包验收签收表、不代签 S4/S5。
2. **对应实现**：本稿描述的是开发基线 `da30e4e`（`fix(m4-pkg1-s2)`）之后完成的 S3 全量实现，即 E1–E7 全部 Layer 2 模块、T1 离线契约/故障/反例矩阵、T2 双模式（`stdio` + `streamable-http`）真 MOCK 集成，以及两项已随各自阶段签结关闭并经 v1.1 验收要求纳入 H1 精确审计的用户书面特批：
   - `P1-CR-02` / `E3-protocol`（`protocol.py` 最小增量：`McpToolCallOutcome` 保持原 8 个公开字段、仅增 `weakref_slot=True` 以及框架前拒弱引用凭据注册表与只读校验函数 `is_verified_framework_precheck_outcome`）；
   - `P1-CR-03` / `E7-mock-diplo`（`mcp_server/_mock_v2_diplo.py` 询价分支 `evaluate_only=True` 零副作用且返回 `applied=False`）。
3. **权威来源**：本文档所有配置字段、默认值、方法签名、异常与编码规则均以 `src/civ5_agent_console/orchestrator/game_adapter/` 真实源码、`src/civ5_agent_console/orchestrator/ports.py` 与 `src/civ5_agent_console/schemas/` 所属 DTO 声明为准；若正文与源码出现歧义，以源码与 [M4-Pkg1-S3任务进度.md](M4-Pkg1-S3任务进度.md) §三至§五获批设计为准，并须在 S4 复验或 S5 定稿时修正本文档。
4. **不含运行证据**：按台账纪律，本文档不承载测试运行日志、哈希指纹等运行证据；证据统一见 [M4-Pkg1-S3任务进度.md](M4-Pkg1-S3任务进度.md) §六交接台账。

### 1.2 适用范围

本说明书面向 `civ5_agent_console.orchestrator.game_adapter`（下称 `game_adapter` 包，M4-Pkg1）的所有公开契约与调用边界，涵盖：

- 包级公开导出：S1 冻结的 11 项 Layer 0 符号（`__all__`）、S2 的 32 项 Layer 1 符号（`LAYER_1_PUBLIC_EXPORTS`），以及 S3（E7）的 4 项 Layer 2 公开符号（`create_game_adapter`、`GameAdapterBundle`、`DeterministicGameAdapter`、`AgentReadOnlyToolsAdapter`）；
- 三大对外端口及其具体实现类：`ShortCodeResolverPort`（来自 `orchestrator.ports`，具体实现经 `GameAdapterBundle.shortcode_port` 暴露）、`DeterministicGamePort`（`DeterministicGameAdapter`）、`AgentReadOnlyToolsPort`（`AgentReadOnlyToolsAdapter`）；
- 装配工厂 `create_game_adapter`、配置数据类 `GameAdapterTransportConfig` / `StdioTransportConfig` / `StreamableHttpTransportConfig` / `PerceptionServiceConfig` 与 `DigestLimits`；
- 实体短码注册表、空间感知与分页、纯内存六边形渲染、视口与资产落盘规范；
- 通道 A 具体类测试扩展 `save_turn_snapshot` / `load_turn_snapshot`。

包级公开符号的访问方式（实测）：

| 访问面 | 数量 | 说明 |
| :--- | :---: | :--- |
| `game_adapter.__all__` | 11 | S1 冻结：`config` 4 项 + `protocol` 5 项 + `mcp_session` 2 项，导入包即急切可用，`from civ5_agent_console.orchestrator.game_adapter import *` 行为不变 |
| `game_adapter.LAYER_1_PUBLIC_EXPORTS` | 32 | S2：`short_codes` 5 项 + `digest` 3 项 + `hex_geometry` 9 项 + `map_legend` 8 项 + `map_renderer` 3 项 + `perception` 4 项 |
| `game_adapter.__dir__()` | 43 | `sorted(set(__all__) ∪ LAYER_1_PUBLIC_EXPORTS)`，不含 Layer 2 四项；列出补全不触发 `PIL` 与 `layer2_*` 加载 |
| `game_adapter.__getattr__` 惰性导出 | 4（Layer 2）+ 32（Layer 1） | `create_game_adapter`、`GameAdapterBundle`、`DeterministicGameAdapter`、`AgentReadOnlyToolsAdapter` 首次访问时才加载 `layer2_adapter` 子模块并缓存到模块全局；未知名称抛 `AttributeError` |
| `civ5_agent_console.orchestrator.ports.ShortCodeResolverPort` | — | 三个端口 Protocol 均定义于 `orchestrator/ports.py`（不是 `game_adapter` 的导出成员，`hasattr(game_adapter, "ShortCodeResolverPort") is False`），运行时 `isinstance` 对 `@runtime_checkable` Protocol 为真 |

> 说明：`Layer 2` 四项按用户确认保留原 `__all__`（11）/ `LAYER_1_PUBLIC_EXPORTS`（32）/ `__dir__()`（43）零冲突，通过显式 `from civ5_agent_console.orchestrator.game_adapter import create_game_adapter, GameAdapterBundle, DeterministicGameAdapter, AgentReadOnlyToolsAdapter` 或属性访问获取。

### 1.3 三层单向垂直依赖栈（`Layer 2 → Layer 1 → Layer 0`）

`game_adapter` 内部采用严格单向垂直依赖栈（决策 `P1-D2`）：**`Layer 2` 可依赖 `Layer 1` 与 `Layer 0`；`Layer 1` 可依赖 `Layer 0` 与构造期注入的 `MediaAssetStorePort`；`Layer 0` 只依赖 Python 标准库、第三方传输库与 `orchestrator.ports` / `schemas`**。任何反向依赖、跨层跳跃或环依赖均被 `tests/run_m4pkg1_tests.py` 静态 AST 审计拒绝。

| 层 | 模块（相对 `src/civ5_agent_console/orchestrator/game_adapter/`） | 数量 | 职责摘要 |
| :--- | :--- | :---: | :--- |
| **Layer 0** 协议与翻译底座层 | `config.py`、`protocol.py`、`mcp_session.py` | 3 | 双传输不可变配置与脱敏清单（`config`）；`CallToolResult` 强类型解包、四类受控业务态分层与故障构造（`protocol`）；单协程 Owner Task 串行队列会话托管、状态机、`FAULTED` 排空与幂等 `aclose()`（`mcp_session`） |
| **Layer 1** 感知与纯内存视觉层 | `short_codes.py`、`digest.py`、`hex_geometry.py`、`map_legend.py`、`map_renderer.py`、`perception.py` | 6 | 整局粘性短码注册表与升级继承（`short_codes`）；有界标量摘要与存活快照（`digest`）；odd-r 六边形几何与卷绕视口（`hex_geometry`）；视觉规范与静态图例/动态说明（`map_legend`）；纯内存 Pillow 渲染（`map_renderer`，全包唯一允许导入 `PIL` 的模块）；聚合只读回合感知、分页、缓存与资产落盘（`perception`） |
| **Layer 2** 对外双通道层 | `layer2_state.py`、`layer2_entities.py`、`layer2_snapshots.py`、`layer2_tactical.py`、`layer2_blockers.py`、`layer2_write_faults.py`、`layer2_write_confirm.py`、`layer2_write_params_core.py`、`layer2_write_params_domains.py`、`layer2_write_exec.py`、`layer2_tail_payloads.py`、`layer2_tail_reads.py`、`layer2_tail_sync.py`、`layer2_read_catalog.py`、`layer2_read_params.py`、`layer2_read_results.py`、`layer2_read_payloads.py`、`layer2_read_tools.py`、`layer2_local_map.py`、`layer2_deal_eval_params.py`、`layer2_deal_eval.py`、`layer2_adapter.py` | 22 | 共享操作边界与视野发布（`layer2_state`）；实体双轨解析（`layer2_entities`）；A 快照扩展（`layer2_snapshots`）；A 同步委托与战术候选（`layer2_tactical`）；24 类硬阻塞与待决占领扫描（`layer2_blockers`）；通用写确认内核与故障归一（`layer2_write_*`）；结束回合与四态续等（`layer2_tail_*`）；B 只读目录/参数/投影/调度（`layer2_read_*`）；局部图与外交询价两项扩展（`layer2_local_map`、`layer2_deal_eval*`）；公开工厂与三端口装配（`layer2_adapter`） |

层间规则：

- **`Layer 0`**：不得导入 `Layer 1` / `Layer 2` 任何模块与 `PIL`；各层内部直接引用具体子模块，不绕经 `game_adapter` 包入口（避免触发 `__getattr__` 跨层惰性加载与循环导入）。
- **`Layer 1`**：不得导入 `Layer 2` 任何模块；`perception.py` 单向依赖 `Layer 0` 的 `mcp_session.py`、`protocol.py` 及同层模块；`short_codes.py` 实现 `orchestrator.ports.ShortCodeResolverPort`。
- **`Layer 2`**：唯一允许同时依赖 `Layer 1` 与 `Layer 0` 的层；所有 Layer 2 模块以 `layer2_` 前缀命名并按模块文件名登记在 `tests/run_m4pkg1_tests.py` 的 `LAYER_2_MODULES`（22 个）。
- **包入口 `__init__.py`**：由既有 runner 规则单独审计，保留 S1 11 项 `__all__`、S2 32 项 `LAYER_1_PUBLIC_EXPORTS` 与 `__getattr__` 惰性导出，不引入第三方依赖。

### 1.4 依赖红线与职责排除边界

#### 1.4.1 禁导入清单

全包（`src/civ5_agent_console/orchestrator/game_adapter/**/*.py`）经静态 AST（覆盖直接导入、相对导入、别名与动态导入）审计，**严禁导入**：

| 类别 | 禁止目标 | 说明 |
| :--- | :--- | :--- |
| 服务端实现与内部包 | `mcp_server.*`（含 `civ5_agent_console.mcp_server`） | 生产代码只经标准 MCP 协议子进程/HTTP 访问 `civ5-mcp`，不导入服务端注册表，不动态放权 |
| 模型与编排兄弟子包 | `llm_gateway.*`、`foundation`（`orchestrator.foundation`）、`agent_graph`、`control_plane` | 跨包只经 `orchestrator.ports` 抽象端口与 `schemas` DTO 交互；`MediaAssetStorePort` 以构造期注入方式获得 |
| 重型交互/图引擎 | `langgraph`、`textual`、`cli_console.*` | 与游戏适配器无关 |
| 渲染库越界 | `PIL`（`map_renderer.py` 之外） | 仅 `map_renderer.py` 允许直接导入 `PIL`；枚举与规格公开名称不得触发渲染依赖 |
| 层内反向依赖 | Layer 0 → Layer 1/2；Layer 1 → Layer 2；任何循环导入 | 由 `LAYER_0_MODULES` / `LAYER_1_MODULES` / `LAYER_2_MODULES` 实际源码双向差集与依赖图检查 |

各层第三方库白名单（与模块 docstring 一致）：

- `config.py`、`protocol.py`：仅 Python 标准库、`pydantic`、`civ5_agent_console.schemas.*`、`civ5_agent_console.orchestrator.ports`；`protocol.py` 对 `CallToolResult` 全程鸭子类型判断（`is_error` / `content` / `structured_content`），运行期零导入 `mcp`。
- `mcp_session.py`：仅 Python 标准库、`anyio`、`httpx2`、`mcp`、`pydantic`、`schemas.orchestrator`、`orchestrator.ports` 及同包 `.config`、`.protocol`。
- `Layer 1`：标准库、`pydantic`、`schemas.*`、`orchestrator.ports`；仅 `map_renderer.py` 导入 `PIL`。
- `Layer 2`：标准库、`pydantic`、`jsonschema`（`layer2_read_tools.py` 用于扩展 JSON Schema 校验）、`orchestrator.ports`、`schemas.*` 及同包 `Layer 0/1/2` 具体子模块。

#### 1.4.2 零急切加载红线

- **上游零拉起**：在三个独立干净子进程中分别导入 `civ5_agent_console`、`civ5_agent_console.orchestrator` 与 `civ5_agent_console.orchestrator.ports`，`sys.modules` 中 `mcp`、`PIL`、`langgraph`、`llm_gateway` 命中数均为 0（实测：导入 `civ5_agent_console` 与 `civ5_agent_console.orchestrator` 后四者均为空）。
- **包入口惰性**：导入 `civ5_agent_console.orchestrator.game_adapter` 只急切加载 S1 冻结的 `config`、`protocol`、`mcp_session`（经 `mcp_session.py` 加载 `mcp`、`anyio`、`httpx2`，属 S1 既有契约）；`PIL` 与全部 `layer2_*` 模块在导入包及调用 `dir(game_adapter)` 后均**未加载**（实测 `any(k.startswith("civ5_agent_console.orchestrator.game_adapter.layer2") ...)` 为 `False`，`'PIL' in sys.modules` 为 `False`）。
- **渲染与感知惰性**：Layer 1 的 32 项符号与 Layer 2 的 4 项符号均通过包级 `__getattr__` 按需加载对应子模块；由于 `perception.py` 在模块级导入 `map_renderer`、`map_renderer.py` 在模块级导入 `PIL`，`PIL` 会在首次导入 `perception` 或 `map_renderer` 时即行加载——具体包括首次访问 Layer 2 全部 4 项符号，或首次访问 Layer 1 中来自 `map_renderer` 的 `TacticalOverlayInput` / `RenderedMap` / `render_map` 以及来自 `perception` 的 `TurnPerceptionCache` / `LocalMapResult` / `PerceptionServiceConfig` / `PerceptionService`（共 7 项）；仅导入 `game_adapter` 包、调用 `dir(game_adapter)` 或访问其余 25 项 Layer 1 符号（来自 `short_codes` / `digest` / `hex_geometry` / `map_legend`）均不加载 `PIL`。

#### 1.4.3 零 `oracle-snapshot` 红线

后台评判快照 CLI（`oracle-snapshot` / `oracle_snapshot`）与游戏适配器物理隔离，不得以任何方式拼装或传导：

- `config.py` 定义 `FORBIDDEN_STDIO_TOKENS: frozenset[str] = frozenset({"oracle-snapshot", "oracle_snapshot"})`（源码中以拼接方式构造，静态 AST 字面量审计零命中）；
- `StdioTransportConfig.__post_init__` 对 `args` 逐项做 `strip().lower()` 后子串匹配，命中任一禁止令牌即抛 `OrchestratorConfigError`（`details={"field": "args", "index": i}`）；
- `orchestrator.game_adapter` 不导入、不调用、不暴露任何 cli_console / 评判快照入口；`switch_to_live` 不属于任何公开端口方法或 `AtomicGameCommandDTO` 路由。

#### 1.4.4 零 `print` / `sys.stdout` 红线

- 全包源码严禁调用 `print()`、直接访问 `sys.stdout` / `sys.__stdout__`，严禁使用 `__import__` 或 `importlib` 动态导入；
- 诊断信息一律经 `logging`（如 `perception.py` 的 `_LOG`）输出脱敏文本，或经脱敏的 `GameAdapterFaultError` 返回；`config.py` 等无需日志。
- `mcp_session.py` 虽导入 `sys`（标准流与子进程环境处理），但不向 `sys.stdout` 写出协议外文本。

#### 1.4.5 脱敏红线

- 全链路（配置 `repr` 与校验异常、`McpToolCallOutcome` 拒绝载荷、`GameAdapterFaultError` 的 `message` / `details` / `to_dict()`、写回执、只读回执、日志记录）强制递归脱敏，敏感明文来源为 `GameAdapterTransportConfig.collect_secret_values()`（`stdio.env` 敏感键值与 `args` 内嵌凭据、`streamable_http` URL 口令 / query 敏感参数 / 敏感 Header 及裸 Bearer 凭证、`extra_secret_values`）；
- `confirmation_sent` 为 `True` 的写确认路径另有操作级弱引用动态令牌精确脱敏（E3/T1-6b 闭环），令牌本身不得外传或落日志；
- SDK 日志（`mcp.client.*`、`httpx2`、`httpcore2.*` 等）由会话级/操作级白名单过滤器覆盖，不改变第三方库行为。

#### 1.4.6 职责排除边界

`game_adapter` 只做「协议翻译 + 感知渲染 + 确定性执行/只读服务」，**明确不承担**以下职责（归属 `agent_graph` / `control_plane` / `foundation`）：

| 排除项 | 说明 |
| :--- | :--- |
| 授权核验与高危审批 | 不接收、不解析、不校验任何 `HighRiskGrantDTO` 或授权形参；不进行风险判定、额度记账、预览漂移比对、人审放行或三态核销账本；`execute_command` 签名仅接收 `AtomicGameCommandDTO` |
| 编排虚拟工具 | 不提供 `submit_*`、`request_*`、`read_handoff_history` 等编排侧虚拟工具；不向通道 B 暴露任何写工具、快照工具或 `switch_to_live` |
| 规则快通道 | 不实现「零敌情规则快通道」或任何决策路由、策略评分、`evaluate_kev` 判别；只提供确定性事实与候选，由上层 `Tier3ExecutorNode` 决策（`UnitTacticalSnapshotDTO.visible_enemy_count` 仅提供计数输入） |
| 外交代答与清障决策 | 只返回外交弹窗上下文/阻塞清单与既有结果，不替上层选择回应动作，不在阻塞扫描中自动清障；`end_turn_and_wait_sync` 清障后只允许重新提交 |
| 实际写内容决策 | `execute_command` 只做参数规范化、实体短码解析、本地前拒、确认令牌闭环与领域回执核对，不生成 LLM 决策 |
| 直接文件系统访问（快照） | 快照保存/加载路径只做词法核对后原样下发，不访问客户端文件系统；符号链接与允许根目录由 M2 服务端校验（仅可信本机 `stdio` 回显时允许逐段查询 Windows 真实 8.3 别名） |
| LIVE 实机切换 | `switch_to_live` 不属于 `AtomicGameCommandDTO` 13 类写路由，也不是任何公开端口方法 |

---

## 2. 装配工厂、配置参数与会话生命周期

### 2.1 工厂 `create_game_adapter`

**精确签名**（实测 `inspect.signature` 与 `inspect.iscoroutinefunction`）：

```python
def create_game_adapter(
    *,
    config: GameAdapterTransportConfig | None = None,
    asset_store: MediaAssetStorePort | None = None,
    perception_config: PerceptionServiceConfig | None = None,
) -> GameAdapterBundle
```

- 同步普通函数（非协程，`inspect.iscoroutinefunction` 为 `False`），全部参数为关键字专用（`*` 之后），默认值均为 `None`；返回 `GameAdapterBundle`。
- 位于 `src/civ5_agent_console/orchestrator/game_adapter/layer2_adapter.py:221`，经包入口 `__getattr__` 惰性导出。

**依赖校验顺序与异常**（全部抛 `OrchestratorConfigError`，错误码 `ORCHESTRATOR_CONFIG_INVALID`，`retryable=False`）：

| 顺序 | 依赖 | 校验规则 | 失败消息（实测） |
| :---: | :--- | :--- | :--- |
| 1 | `config` | 必须是 `GameAdapterTransportConfig` 实例；随后对其及对应子配置（`stdio` 或 `streamable_http`）执行 `dataclasses.replace` 复验，捕获 `AttributeError` / `TypeError` / `ValueError` 转为 `OrchestratorConfigError` | `必须提供有效的 GameAdapterTransportConfig` / `传输配置无效` |
| 2 | `asset_store` | 必须是 `MediaAssetStorePort`（`@runtime_checkable`）实例，且 `resolve_local_path` 必须可调用且**不是**协程函数，`put_png`、`get_asset_meta`、`list_turn_assets` 必须均可调用且为协程函数（`inspect.iscoroutinefunction`） | `必须提供实现 MediaAssetStorePort 的资产存储` / `资产端口的异步方法或同步路径解析不合法` |
| 3 | `perception_config` | `None` 时使用 `PerceptionServiceConfig()` 默认配置；否则须为 `PerceptionServiceConfig` 实例并 `replace` 复验（捕获异常转 `感知配置无效`） | `感知配置类型不合法` / `感知配置无效` |

- **漏传与显式 `None` 等价**：因 `config` 与 `asset_store` 默认值均为 `None` 且校验先于任何资源创建，省略 `config`、省略 `asset_store`、两者同时省略、或任一/两项显式传 `None`，均在校验阶段确定性抛出 `OrchestratorConfigError`，不发生半装配、不创建会话、不启动子进程。校验按上表 1 → 2 → 3 顺序短路，故同时缺少 `config` 与 `asset_store` 时首先报 `config` 缺失。
- **已知边界**：`config` 校验失败时优先于 `asset_store`；空或未知 `transport`、坏 URL、非正或非有限超时在 `GameAdapterTransportConfig` / 子配置构造期即抛 `OrchestratorConfigError`；`asset_store` 任一异步方法以同步函数冒充（`resolve_local_path` 保持同步属正常）在工厂第 2 步即被拦截。

### 2.2 `GameAdapterBundle` 容器与共享实例语义

```python
@dataclass(frozen=True, slots=True)
class GameAdapterBundle:
    game_port: DeterministicGameAdapter
    readonly_tools_port: AgentReadOnlyToolsAdapter
    shortcode_port: ShortCodeResolverPort
```

| 字段 | 运行时具体类型 | 说明 |
| :--- | :--- | :--- |
| `game_port` | `DeterministicGameAdapter` | 实现 `DeterministicGamePort`（`isinstance` 为真），另含两项测试快照扩展方法，以及 `aclose()` |
| `readonly_tools_port` | `AgentReadOnlyToolsAdapter` | 实现 `AgentReadOnlyToolsPort`（`isinstance` 为真），对外暴露固定 27 项只读工具（25 原生 + 2 扩展） |
| `shortcode_port` | `_ShortCodeResolverAdapter`（模块私有薄委托类） | 实现 `ShortCodeResolverPort`（`isinstance` 为真）；只把 `resolve_entity` / `format_index_markdown` 委托给共享 `AdapterState`，**不直接暴露内部 `StickyShortCodeResolver`**，从而在关闭、故障或缓存失效时同步屏蔽旧实体 |

**共享实例语义**（实测身份一致）：一次 `create_game_adapter` 调用装配且仅装配以下共享对象，三端口必须来自同一 bundle，不得跨 bundle 混用：

| 共享对象 | 装配位置 | 共享范围 |
| :--- | :--- | :--- |
| `AdapterState`（含唯一 `McpSessionManager`） | `layer2_adapter.create_game_adapter` → `AdapterState(config, asset_store, perception_config)` | 三端口全部委托同一 `AdapterState`；`_ShortCodeResolverAdapter._state`、`DeterministicGameAdapter._state`、`ReadOnlyToolOperations._state` 为同一对象 |
| `WriteConfirmationKernel` | 每套 bundle 仅构造一个，注入 `CommandExecutionOperations(state, kernel)` 与 `TailSyncOperations(state, kernel)` | 写路由（26 路）与 `end_turn` 收尾共享同一未决写隔离台账 |
| `PerceptionService`（内部为 `_UpgradePerception` 子类）与 `StickyShortCodeResolver` | `AdapterState.__init__` 创建；`state.perception`、`state.resolver` | 同步、局部图、写确认升级衔接共享同一缓存与注册表；`perception.resolver` 与 `state.resolver` 同一实例 |
| 注入的 `MediaAssetStorePort` | `AdapterState` → `_UpgradePerception` | 全景同步与局部图重绘共用同一资产存储 |
| `SnapshotOperations` | `DeterministicGameAdapter._snapshots` | 快照保存/加载与其他复合操作共用同一 `AdapterState.operation()` 锁 |

- **单事件循环约束**：`AdapterState` 文档明确「同一事件循环共用一个实例」，其 `asyncio.Lock` 与 Owner Task 绑定创建时的事件循环；不可跨线程/跨事件循环共享同一 bundle。
- **非法配置不落地**：工厂校验全部通过后才构造 `AdapterState`、`WriteConfirmationKernel`、各操作对象与扩展（`InspectLocalMapExtension()`、`EvaluateDiplomaticDealExtension()`）。

### 2.3 传输配置 `GameAdapterTransportConfig` 与子配置

#### 2.3.1 模块常量（`config.py`）

| 常量 | 值 | 含义 |
| :--- | :---: | :--- |
| `DEFAULT_CONNECT_TIMEOUT_SEC` | `15.0` | 默认建连与 MCP 协议握手总超时秒数 |
| `DEFAULT_CALL_TIMEOUT_SEC` | `30.0` | 默认单次工具调用等待超时秒数 |
| `DEFAULT_CLOSE_TIMEOUT_SEC` | `5.0` | 默认 Owner Task 退栈与子进程回收等待超时秒数 |
| `DEFAULT_HTTP_TIMEOUT_SEC` | `30.0` | 默认 `streamable-http` 客户端整体连接/读写超时秒数 |
| `DEFAULT_SSE_READ_TIMEOUT_SEC` | `300.0` | 默认 SSE 长读超时秒数 |
| `DEFAULT_MAX_SSE_EVENT_SIZE` | `1_048_576` | 默认单个 SSE 事件最大字节数上限（1 MiB） |
| `DEFAULT_MAX_PENDING_REQUESTS` | `128` | 默认单会话允许排队的最大在途工具调用请求数 |
| `FORBIDDEN_STDIO_TOKENS` | `frozenset({"oracle-snapshot", "oracle_snapshot"})` | 禁止出现在 stdio `args` 中的后台评判快照 CLI 令牌 |

`config.py` 的 `__all__` 共 12 项：上述 8 个常量 + `McpTransportModeLiteral`、`GameAdapterTransportConfig`、`StdioTransportConfig`、`StreamableHttpTransportConfig`。其中包入口 `__all__` 只重导出后 4 个公开符号（不含常量，常量可经 `from civ5_agent_console.orchestrator.game_adapter.config import ...` 获取）。

#### 2.3.2 `GameAdapterTransportConfig`

`@dataclass(frozen=True, slots=True, repr=False)`；`McpTransportModeLiteral: TypeAlias = Literal["stdio", "streamable-http"]`。

| 字段 | 类型 | 默认值 | 校验规则（非法一律抛 `OrchestratorConfigError`，`details.details["field"]` 标字段） |
| :--- | :--- | :--- | :--- |
| `transport` | `McpTransportModeLiteral` | `"stdio"` | 必须为 `str` 且属于 `{"stdio", "streamable-http"}` |
| `stdio` | `StdioTransportConfig \| None` | `None` | `transport == "stdio"` 时必须为 `StdioTransportConfig` 实例；否则无论是否提供均可（校验仅要求对应模式子配置） |
| `streamable_http` | `StreamableHttpTransportConfig \| None` | `None` | `transport == "streamable-http"` 时必须为 `StreamableHttpTransportConfig` 实例 |
| `connect_timeout_sec` | `float` | `15.0` | 正有限实数：拒绝 `bool`、非数值、`NaN`/`Inf`、`<= 0`；归一化为 `float` |
| `default_call_timeout_sec` | `float` | `30.0` | 同正有限实数 |
| `close_timeout_sec` | `float` | `5.0` | 同正有限实数 |
| `max_pending_requests` | `int` | `128` | 严格 `int`（拒绝 `bool`、`float`）且 `>= 1` |
| `extra_secret_values` | `tuple[str, ...]` | `()` | 拒绝单个 `str`/`bytes`；逐项必须为 `str`；规范化为 `tuple` |

- 方法 `collect_secret_values(self) -> tuple[str, ...]`：合并 `stdio.collect_secret_values()`、`streamable_http.collect_secret_values()` 与 `extra_secret_values`，按首次出现顺序去重。
- `repr()` 自定义：仅显示 `extra_secret_values_count`（不打出明文条目），整段文本再按汇总清单脱敏。

#### 2.3.3 `StdioTransportConfig`

`@dataclass(frozen=True, slots=True, repr=False)`。

| 字段 | 类型 | 默认值 | 校验规则 |
| :--- | :--- | :--- | :--- |
| `command` | `str` | 必填 | 必须为 `str`；`strip()` 后非空、不含 NUL 字符；存归一化后的 `command` |
| `args` | `tuple[str, ...]` | `()` | 拒绝单个 `str`/`bytes`；逐项 `str`、不含 NUL；逐项 `strip().lower()` 不得包含任一 `FORBIDDEN_STDIO_TOKENS`（否则 `details={"field": "args", "index": i}`）；规范化为 `tuple` |
| `env` | `Mapping[str, str] \| None` | `None` | `None` 保留；否则转为 `MappingProxyType` 只读副本：键非空 `str`、不含 `=` 或 ASCII 控制字符（`[\x00-\x1f\x7f]`）；值 `str`、不含 NUL |
| `cwd` | `Path \| None` | `None` | `None`、`str` 或 `Path`；`str(cwd).strip()` 非空后转 `Path` |
| `encoding` | `str` | `"utf-8"` | 非空 `str`（`strip()` 后非空） |
| `encoding_error_handler` | `Literal["strict", "ignore", "replace"]` | `"replace"` | 属于 `{"strict", "ignore", "replace"}` |

- 类方法 `for_civ5_mcp`：

```python
@classmethod
def for_civ5_mcp(
    cls,
    *,
    python_executable: str | Path | None = None,
    mock_snapshot_path: str | Path | None = None,
    live_db_path: str | Path | None = None,
    snapshots_dir: str | Path | None = None,
    read_only: bool = False,
    extra_args: Sequence[str] = (),
    env: Mapping[str, str] | None = None,
    cwd: str | Path | None = None,
) -> StdioTransportConfig
```

  - `mock_snapshot_path` 与 `live_db_path` 互斥，同时提供抛 `OrchestratorConfigError`；`read_only` 必须为纯 `bool`；`python_executable` 缺省使用 `sys.executable`（`str`/`Path`/`None`，非空）；路径入参接受 `str`/`Path`，`strip()` 后非空且无 NUL；`extra_args` 拒绝单个 `str`/`bytes`，逐项须为 `str`。
  - 参数拼装顺序：`["-m", "civ5_agent_console.mcp_server", "serve", "--transport", "stdio"]`，随后按需追加 `["--mock-snapshot", <path>]`、`["--live-db", <path>]`、`["--snapshots-dir", <path>]`、`["--read-only"]`，最后追加 `extra_args`（原样，经 `StdioTransportConfig.__post_init__` 禁止令牌检查）；返回 `cls(command=resolved_executable, args=tuple(assembled), env=env, cwd=cwd)`（`encoding` 与 `encoding_error_handler` 使用默认值）。
- 方法 `collect_secret_values(self) -> tuple[str, ...]`：收集命中敏感键关键词（`AUTH`、`API_KEY`、`APIKEY`、`TOKEN`、`SECRET`、`PASSWORD`、`PASSWD`、`CREDENTIAL`、`PRIVATE_KEY`、`COOKIE`、`SESSION`，大小写不敏感、`-`/`.` 归一为 `_` 后子串匹配）的非空 `env` 值，以及 `args` 中识别的 `--token <value>`、`--api-key=<value>`、内嵌 `sk-...`、`Bearer <token>` 裸令牌与 URL 口令；顺序去重。
- `repr()` 遮蔽 `env` 敏感键值与 `args` 敏感开关/赋值/内嵌凭据。

#### 2.3.4 `StreamableHttpTransportConfig`

`@dataclass(frozen=True, slots=True, repr=False)`。

| 字段 | 类型 | 默认值 | 校验规则 |
| :--- | :--- | :--- | :--- |
| `url` | `str` | 必填 | 必须为非空 `str`；**原始输入**不得含 ASCII 控制字符（`[\x00-\x1f\x7f]`）；`strip()` 后 `urlsplit` 可解析，`scheme` 仅允许 `http` / `https`，`hostname` 非空；保留 `strip()` 后的 `url` |
| `headers` | `Mapping[str, str]` | `field(default_factory=dict)` | `None` 归一为 `MappingProxyType({})`；否则只读副本：键须完整匹配 HTTP token 语法 `[A-Za-z0-9!#$%&'*+.^_`|`~-]+`；值 `str`，不得含除水平制表符外的 ASCII 控制字符（`[\x00-\x08\x0a-\x1f\x7f]`） |
| `http_timeout_sec` | `float` | `30.0` | 正有限实数（拒绝 `bool`/`NaN`/`Inf`/`<=0`） |
| `sse_read_timeout_sec` | `float` | `300.0` | 正有限实数 |
| `terminate_on_close` | `bool` | `True` | 纯 `bool`（拒绝 `0`/`1`/字符串） |
| `max_sse_event_size` | `int` | `1_048_576` | 严格 `int`（拒绝 `bool`/`float`）且 `>= 1024` |

- 方法 `collect_secret_values(self) -> tuple[str, ...]`：收集 URL userinfo 口令、query 中键名命中敏感令牌的参数值、敏感 Header 值，以及敏感 Header 值以 `Bearer ` + 空格/水平制表符开头的裸凭证；顺序去重。
- `repr()` 自定义并双重兜底脱敏（userinfo 整体替换为占位符、query 敏感值遮蔽、敏感 Header 遮蔽）。

#### 2.3.5 双传输模式（`stdio` / `streamable-http`）校验边界小结

| 边界项 | `stdio` 模式 | `streamable-http` 模式 |
| :--- | :--- | :--- |
| 必需子配置 | `stdio` 必须是 `StdioTransportConfig` | `streamable_http` 必须是 `StreamableHttpTransportConfig` |
| 空/未知传输 | `transport` 只能取 `"stdio"` 或 `"streamable-http"`；`""`、`None`、`"STDIO"`、其它字符串均抛 `OrchestratorConfigError` | 同左 |
| 非法命令/参数 | 空白 `command`、含 NUL、`args` 内 `oracle-snapshot`/`oracle_snapshot` 令牌、非字符串项 → `OrchestratorConfigError` | 不适用 |
| 非法 URL | 不适用 | 非 `http`/`https` scheme、空 hostname、不可解析 URL、原始串含控制字符 → `OrchestratorConfigError` |
| 非法 Header | `env` 按环境变量规则（禁 `=` 与控制字符、值禁 NUL） | Header 名须符合 HTTP token 语法，值禁除 HTAB 外 ASCII 控制字符 |
| 超时 | `connect_timeout_sec` / `default_call_timeout_sec` / `close_timeout_sec` 必为正有限实数 | 另加 `http_timeout_sec` / `sse_read_timeout_sec` 正有限实数 |
| 队列/上限 | `max_pending_requests` 严格整数 `>= 1`；`max_sse_event_size` 严格整数 `>= 1024`（仅 HTTP 子配置） | 同左 |
| 故障模型 | 统一状态机 `IDLE/STARTING/READY/FAULTED/CLOSING/CLOSED`；断连 / EOF / 超时 → `FAULTED`，零静默重启；仅显式重建 | 同左（T2 已在两模式实证同构） |

### 2.4 感知配置 `PerceptionServiceConfig`

`@dataclass(frozen=True)`（无 `slots=True`），位于 `perception.py:79`；非法值在构造期抛 `OrchestratorConfigError`。

| 字段 | 类型 | 默认值 | 校验规则 |
| :--- | :--- | :--- | :--- |
| `page_size` | `int` | `200` | 非布尔整数（`type is int` 语义，拒绝 `bool`、非整数）且 `1 <= page_size <= 400`；否则 `page_size 必须为 1 至 400 的非布尔整数` |
| `overview_viewport` | `MapViewportSpecDTO` | `MapViewportSpecDTO(center_x=0, center_y=0, radius=6, is_full_overview=True, zoom_scale=1.0, overlays=[TacticalOverlayEnum.BORDER_AND_FOG, TacticalOverlayEnum.SHORT_CODE_BADGES], width_px=1280, height_px=720)` | 必须为 `MapViewportSpecDTO`；`is_full_overview` 必须为 `True`；`overlays` 不得重复；以 `model_validate(dict(value), strict=True)` 严格复验尺寸、缩放、半径与图层 |
| `digest_limits` | `DigestLimits` | `DigestLimits(max_total_chars=3500, max_cities=12, max_units=16, max_city_states=12, max_notifications=10, max_item_text_chars=120)` | 必须为 `DigestLimits` 实例，并 `replace` 复制为不可变独立副本 |

- 工厂中 `perception_config=None` 时等价于 `PerceptionServiceConfig()`；`page_size` 是 `get_explored_map` 分页请求的页大小上限配置（每页不超过 400），并驱动同步时的全量分页拉取。
- 默认 `overview_viewport.overlays` 顺序为 `[BORDER_AND_FOG, SHORT_CODE_BADGES]`（实测默认实例）。

### 2.5 会话生命周期（惰性启动、串行队列、隔离、关闭与故障重建）

#### 2.5.1 状态机

`McpSessionStateEnum(StrEnum)`：`IDLE`、`STARTING`、`READY`、`FAULTED`、`CLOSING`、`CLOSED`。

- 工厂返回的新 bundle 会话状态为 `IDLE`（实测构造后 `state == McpSessionStateEnum.IDLE`，未创建任何进程/连接）。

#### 2.5.2 惰性启动

- 导入包、`create_game_adapter(...)` 构造、`list_tool_specs(role)` 列目录、`resolve_entity` 查短码、`format_index_markdown` 查索引，**均不启动 MCP 进程或 HTTP 连接**（列目录与查索引完全离线）。
- 首次 MCP 请求经 `McpSessionManager.call_tool` 惰性拉起；并发首次调用在 `_lifecycle_lock` 下共享同一次启动握手，**只启动一个 Owner Task、只派发一个代次（generation）**。
- T2 已在 `stdio` 与 `streamable-http` 两种真实 MOCK 模式下实证：构造零连接、并发首调单 Owner、双模式同活时进程树不相交。

#### 2.5.3 单协程 Owner Task 串行队列

- 每个会话由唯一 Owner Task 主持 `AsyncExitStack`（`anyio` CancelScope / TaskGroup 的入栈与退栈 100% 绑定同一协程，杜绝跨 Task 退栈崩溃），按 FIFO 串行执行队列中的单次请求。
- 每条请求随队列携带各自的 `tool_name`、`arguments`、`timeout_sec`、`confirmation_sent`、`expected_model`、`allow_scalar_str` 与 `response_future`，故障排空时逐条按各自标识构造脱敏 `GameAdapterFaultError`，**不串扰**。
- 并发上限由 `config.max_pending_requests`（默认 128）约束；超限时 `call_tool` 抛 `MCP_REQUEST_QUEUE_FULL`（`retryable=True`），会话保持 `READY`。
- 同一事件循环内允许任意多协程/多 Task 并发调用三端口；不同标识的并发读响应一一匹配（不依赖共享可变游标）。

#### 2.5.4 复合操作隔离

- `AdapterState.operation()` 是最外层异步上下文管理器：先 `_check_open()`（关闭/故障立即抛 `ADAPTER_UNAVAILABLE`），记录进入时 `_branch`，再获取共享 `asyncio.Lock` 串行化读档、同步、写确认、结束回合、战术查询、阻塞扫描、只读调用等复合操作，使它们不交错污染。
- 入场后校验分支未变（排队期间若读档/切局导致 `_branch` 更换，抛 `STALE_BRANCH`）；锁内将 `_operator` 置为当前 `asyncio.Task`，退出时清空。
- 所有远程调用必须经 `AdapterState.call_tool` 在操作归属 Task 内发起；绕开操作锁直接调用会抛 `OUTSIDE_OPERATION`（保留 `tool_name` 与 `confirmation_sent`）。
- 同步（`sync_turn_context`）在锁内先置 `_visible = False` 遮蔽旧索引；若同步失败或取消，在释锁前 `invalidate(new_branch=True)` 撤销所有旧排队请求的资格。读档（`load_turn_snapshot`）发出前即 `invalidate(turn_advanced=True)`，`finally` 中无论成功/取消/异常均 `invalidate(new_branch=True)` 并 `clear_upgrades()`。
- `call_tool` 只转发单次请求，**不暴露底层 `reconnect()` 能力**。

#### 2.5.5 `aclose()` 幂等跨 Task 安全关闭

- `DeterministicGameAdapter.aclose() -> None`（异步）委托 `AdapterState.aclose()`：
  1. 若已有回收任务 `_close_task` 且未完成/未失败，则复用同一任务；否则先 `perception.invalidate_cache()`，再 `asyncio.create_task(_drain())` 并附加 `_observe_close` 回调接收后台异常（「最后一个等待者离开后也接收后台异常」）。
  2. 每个调用方以 `asyncio.wait({task}, timeout=self._close_timeout)`（`_close_timeout = config.close_timeout_sec`，默认 5.0s）**各自有界等待**同一回收任务；超时抛 `GameAdapterFaultError(code="ADAPTER_CLOSE_TIMEOUT", retryable=True)`，后台回收任务继续运行，后续再次 `aclose()` 无缝接续等待。
  3. 回收任务 `_drain()` 在共享操作锁内 `invalidate(new_branch=True)` 后调用会话 `_session.aclose()`：拒绝新请求、排空队列（按各自标识注入 `MCP_SESSION_CLOSED`）、向 Owner Task 投递关闭哨兵并在 `close_timeout_sec` 内等待其自行退出 `AsyncExitStack`；仅当 Owner 真正 `done()` 后才置 `CLOSED`。
- **幂等**：`CLOSED` 后重复调用（含跨 Task 并发调用）直接返回；不取消持锁操作，不产生跨 CancelScope 异常；子进程及进程树由 `stdio_client` 正常回收（T1-3、T2-1 实证双模式跨 Task 重复关闭与进程树彻底退出）。
- **关闭后行为**：
  - `resolve_entity` 返回 `None`，`format_index_markdown` 返回空串 `""`（索引停止暴露旧实体）；
  - 通道 A 远程方法（`sync_turn_context`、`get_tactical_candidates`、`execute_command`、`scan_turn_blockers`、`end_turn_and_wait_sync`、`save_turn_snapshot`、`load_turn_snapshot`）快速故障：抛 `GameAdapterFaultError(code="ADAPTER_UNAVAILABLE", retryable=False)`（或入锁前同类快速故障），零 MCP 下行；
  - 通道 B `invoke_tool` 不抛未捕获异常，返回 `ReadOnlyToolResultDTO(ok=False, is_infra_fault=True, fault=<脱敏 GameAdapterFaultDTO>)`；
  - `aclose()` 自身仍幂等返回 `None`。

#### 2.5.6 `FAULTED` 受控显式重建与未决写先对账铁律

- **故障判定**：传输断连、EOF、协议损坏、超时失步、子进程崩溃等在 Owner Task 内触发会话置 `FAULTED` 并雪崩排空当前与排队请求（逐条脱敏故障，保留各自的 `tool_name` 与 `confirmation_sent`）；`AdapterState` 在每次 `call_tool` 收尾与 `_available()` 同步检测被动断连，发现 `FAULTED` 立即 `invalidate(new_branch=True)` 并封闭实例。
- **禁止透明重试或复活**：`FAULTED` 下任何端口调用快速抛故障（`ADAPTER_UNAVAILABLE` 或会话级 `MCP_SESSION_FAULTED`），**不静默重启、不透明重试**；`CLOSED` 不可复活（`McpSessionManager.start()` / `reconnect()` 对 `CLOSED` 抛 `MCP_SESSION_CLOSED`，但适配器层不暴露 `reconnect()`）。
- **唯一受控恢复路径**：外层调用方对旧 bundle 执行 `await old_bundle.game_port.aclose()`（回收旧代进程），随后显式 `create_game_adapter(...)` 重建新 bundle，并调用 `await new_bundle.game_port.sync_turn_context(...)` 重新同步后才能开放读写（`ADAPTER_UNAVAILABLE` 消息即「会话已关闭或故障，请对账后重建并同步」）。
- **未决写先对账铁律**：
  1. 任何 `execute_command` / `end_turn` 首发故障记 `confirmation_sent=False`（不能据此断言未写）；第二次带 `confirm_token` 调用发起后及之后发生的任何异常、不明、重复索令、拒绝或后处理失败，均为 `GameAdapterFaultError` 且 `fault.confirmation_sent=True`；
  2. 未决写被共享 `WriteConfirmationKernel` 隔离记录（`unresolved_writes()` / `is_isolated()`），后续任何实际写入口在隔离未解除时抛 `GameAdapterFaultError(code="UNRESOLVED_WRITE_ISOLATED")`，**零自动重放、零第三次调用**；
  3. 未决隔离不锁死只读对账：只读查询/同步仍可用于核对游戏态；取消同样保留未决事实；重建新 bundle 前必须由外层先对账（查证原写是否结算），禁止带着未决写直接重发；
  4. 已确认后的补读故障保留真实 `confirmation_sent=True`（不会降级为 `False`）。
- **只读跨回合观测**：`invoke_tool` 观察到跨回合推进时调用 `state.invalidate()`（仅撤销视野，不清除 A 通道 `WAITING` 续等所需的 `TurnIdentity`），并在同状态共享的弱键字典中记录过期回合身份，迫使 B 侧在同回合重试时返回 `TURN_STALE_RESYNC_REQUIRED` 提示重新同步，同时零二次 `end_turn`。

#### 2.5.7 生命周期主要故障码速查

| 故障码 | 来源 | 典型语义 / `retryable` |
| :--- | :--- | :--- |
| `ADAPTER_UNAVAILABLE` | `layer2_state` | 适配器已关闭或故障；`retryable=False`；需外层对账重建并同步 |
| `ADAPTER_CLOSE_TIMEOUT` | `layer2_state` | `aclose()` 等待回收超时，后台仍回收；`retryable=True`；可再次 `aclose()` 续收 |
| `OUTSIDE_OPERATION` | `layer2_state` | 未在共享 `operation()` 内发起请求；`retryable=False` |
| `STALE_BRANCH` | `layer2_state` | 排队期间已切换分支（读档/换局），拒绝旧请求；`retryable=False` |
| `SYNC_MISMATCH` | `layer2_state` | 同步返回局标识与索引不一致；`retryable=False` |
| `MCP_SESSION_NOT_READY` / `MCP_SESSION_FAULTED` / `MCP_SESSION_CLOSED` | `mcp_session` | 会话未就绪 / 已故障拒绝静默重启 / 已关闭 |
| `MCP_REQUEST_QUEUE_FULL` | `mcp_session` | 在途排队超 `max_pending_requests`；`retryable=True`，会话保持 `READY` |
| `MCP_TRANSPORT_EOF` / `MCP_TRANSPORT_ERROR` / `MCP_CONNECT_TIMEOUT` / `MCP_CONNECT_CANCELLED` | `mcp_session` | 传输断开、连接失败、握手超时或取消，触发故障态 |
| `MCP_CLOSE_TIMEOUT` | `mcp_session` | 底层会话关闭等待 Owner 退栈超时；`retryable=True` |
| `MCP_SESSION_RECONNECTING` / `MCP_RECONNECT_CLEANUP_TIMEOUT` / `MCP_RECONNECT_CANCELLED` / `MCP_PREVIOUS_OWNER_STILL_RUNNING` | `mcp_session` | 仅 Layer 0 显式 `reconnect()` 路径（适配器层不暴露） |
| `UNRESOLVED_WRITE_ISOLATED` | `layer2_write_confirm` | 存在未决写隔离，禁止新写下行，须先只读对账 |

> 协议解包层另有 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`、`MCP_RESPONSE_SCHEMA_INVALID` 及 `RECOVERABLE_BUSINESS_ERROR_CODES`（可自愈业务拒绝）与 `INFRA_FAULT_ERROR_CODES`（不可自愈故障）分类，详见第 5–8 章及 `protocol.py`。

---

## 3. 三大对外端口逐符号签名与快照扩展契约

三个端口 Protocol 定义于 `src/civ5_agent_console/orchestrator/ports.py`（`@runtime_checkable`），自 `ShortCodeResolverPort`（行 821）、`DeterministicGamePort`（行 846）、`AgentReadOnlyToolsPort`（行 901）起；具体实现类位于 `layer2_adapter.py`。经 `inspect.signature` 实测，三端口 Protocol 与对应具体类同名方法的签名（参数顺序、名称、种类、关键字限制、默认值、注解与返回注解）**逐字符串相等**，同步/异步属性一一对应。

### 3.1 方法总览与数量核对

| 端口 | 具体实现类 | 同步方法 | 异步方法 | 合计 |
| :--- | :--- | :---: | :---: | :---: |
| `ShortCodeResolverPort` | `_ShortCodeResolverAdapter`（经 `bundle.shortcode_port`） | 2 | 0 | 2 |
| `DeterministicGamePort` | `DeterministicGameAdapter`（`bundle.game_port`） | 0 | 6 | 6 |
| `AgentReadOnlyToolsPort` | `AgentReadOnlyToolsAdapter`（`bundle.readonly_tools_port`） | 1 | 1 | 2 |
| **三端口小计** | — | **3** | **7** | **10** |
| 通道 A 具体类测试扩展（不改 `ports.py`） | `DeterministicGameAdapter` | 0 | 2 | 2 |
| **总计** | — | **3** | **9** | **12** |

约束声明：`DeterministicGamePort` 及其具体类**严禁**出现任何授权形参（如 `HighRiskGrantDTO`），`execute_command` 只接收 `AtomicGameCommandDTO`；`save_turn_snapshot` / `load_turn_snapshot` **仅**挂在具体类 `DeterministicGameAdapter` 上，不进入 `DeterministicGamePort` Protocol，也不对通道 B 暴露。

### 3.2 `ShortCodeResolverPort`（2 个同步方法）

| # | 方法名 | 同步/异步 | 精确签名（含默认值，实测） | 返回值 | 主要异常 | 职责 |
| :---: | :--- | :---: | :--- | :--- | :--- | :--- |
| 1 | `resolve_entity` | 同步 | `def resolve_entity(self, ref: str \| int, expected_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"] = "ANY") -> ShortCodeEntryDTO \| None` | `ShortCodeEntryDTO \| None`（深拷贝；未命中为 `None`） | 正常路径不抛异常；非法 `ref` 类型/`bool`/含空白字符串/非法 `expected_kind`/负整数均返回 `None` | 在**当前有效可见视野**内把短码（`U1`/`E2`/`C1`/`X1`/`S1`，大小写不敏感）、当前或旧语义串、M2 复合串或严格整数解析为唯一活跃实体；按 `expected_kind` 过滤（`UNIT`=我方+敌军单位、`CITY`=我城+敌城、`PLAYER`=城邦、`ANY`=全部）；多候选歧义返回 `None`；关闭/故障/缓存失效/未同步时直接返回 `None` |
| 2 | `format_index_markdown` | 同步 | `def format_index_markdown(self) -> str` | `str`（Markdown 表格；无活跃实体时含「当前无活跃实体」占位行） | 不抛异常；关闭/故障/失效时返回 `""` | 输出与当前全景态势图短码徽标一一对应的紧凑 Markdown 索引表（列：短码、类别、实体标识、名称、坐标、按 `U/E/C/X/S` 前缀与数字序号排序）；表头固定、单元格转义 `\`、换行、`|` 与 HTML 特殊字符；隐藏单位与历史占号不出现在表中 |

### 3.3 `DeterministicGamePort`（6 个异步方法，`DeterministicGameAdapter`）

| # | 方法名 | 同步/异步 | 精确签名（含默认值，实测） | 返回值 | 主要异常 | 职责 |
| :---: | :--- | :---: | :--- | :--- | :--- | :--- |
| 3 | `sync_turn_context` | 异步 | `async def sync_turn_context(self, game_id_override: str \| None = None) -> TurnSyncContextDTO` | `TurnSyncContextDTO`（`game_id`、`turn_number`、`turn_seq`、`overview_image_ref: ImageRefDTO`、`short_code_table_md`、`short_codes: list[ShortCodeEntryDTO]`、`scalar_digest`、`survival_snapshot: list[UnitSurvivalSnapshotDTO]`） | `OrchestratorConfigError`（`game_id_override` 非空且不含内部空白/控制字符，不得以 `data:` 开头）；`GameAdapterFaultError`（`PERCEPTION_INVALID` 分页/几何/序号异常、`UPGRADE_EVIDENCE_CONFLICT`、`ADAPTER_UNAVAILABLE`、`STALE_BRANCH`、`SYNC_MISMATCH`、MCP 传输/协议故障） | 委托 `PerceptionService.sync_turn_context(game_id_override)`：串行拉取桥接状态/回合概览/帝国情报/地图元数据、按 `page_size` 全量分页拉图、城邦概览与通知（增强工具业务拒绝可降级），净化战争迷雾、刷新粘性短码注册表、在途渲染全景图并 `put_png` 落盘，原子提交后返回完整同步上下文。同步成功后发布可见索引；失败/取消在释锁前切换分支屏蔽旧请求 |
| 4 | `get_tactical_candidates` | 异步 | `async def get_tactical_candidates(self, unit_ref: str \| int, *, target_coords: Sequence[tuple[int, int]] = ()) -> UnitTacticalSnapshotDTO` | `UnitTacticalSnapshotDTO`（`unit_ref`、`resolved_unit_id`、`short_code`、`unit_context_payload: dict`、`path_previews: list[dict]`、`visible_enemy_count: int`） | `ValueError`（`unit_ref` 非严格整数或非空无空白字符串；`target_coords` 非序列/含 `str`/`Mapping`/超 16 项（含谎报 `__len__`）/元素非二元 `tuple`/坐标分量非严格 `int`（拒绝 `bool`/`float`）；缓存未同步或视野已失效；单位非当前视野唯一存活己方单位；目标坐标非法）；`GameAdapterFaultError`（`ADAPTER_UNAVAILABLE`、`STALE_BRANCH`、战术/路径回包缺项、串号、类型不符或底层不可恢复故障；`fault.confirmation_sent=False`） | 在共享操作锁内限定**我方存活单位**：先解析短码/语义串/整数并复核缓存观察与概览一致，再调用 `get_unit_context_and_candidates(unit_id)` 填完整候选与战损；当 `target_coords` 非空（1..16）时一次调用 `preview_unit_path` 批量预演，逐项转成 `target_x`/`target_y` 并保序、保重复、保留 ETA/路点/可达性/来源；空目标零预览；`visible_enemy_count` 仅计周边可见地块中未阵亡且 `hp > 0` 的去重敌军；本地参数错误零 MCP 下行 |
| 5 | `execute_command` | 异步 | `async def execute_command(self, command: AtomicGameCommandDTO) -> CommandExecReceiptDTO` | `CommandExecReceiptDTO`（`ok`、`side_effect_committed`、`confirm_token_auto_consumed`、原 `command_id`、`summary`、`delta_observation`、`derived_pending_prompts`、`new_turn_seq` 等，按 DTO 字段） | `ValueError`（`command` 非 `AtomicGameCommandDTO` 子类）；`GameAdapterFaultError`（`UNRESOLVED_WRITE_ISOLATED`、`ADAPTER_UNAVAILABLE`、`STALE_BRANCH`、`UPGRADE_EVIDENCE_CONFLICT`，以及首发故障 `confirmation_sent=False` 与二发确认期间/之后任何故障 `confirmation_sent=True`）；未知/错类/参数/短码/`READ_ONLY_BLOCKED`/`INVALID_PARAMS`/明确零副作用业务拒绝**不抛异常**，返回 `ok=False`、`side_effect_committed=False`、`confirm_token_auto_consumed=False` 的回执 | 仅接 `AtomicGameCommandDTO`，按 `category` 与 `mcp_tool_name` 精确配对到 13 类 26 路写入口（排除 `end_turn`、快照与运维）；先 `assert_not_isolated` 再离线前检（含短码/语义串/原生整数严格解析与嵌套交易实体槽校验）零下行；首次 `call_tool` 不带令牌（`confirmation_sent=False`）；若服务端返回 `CONFIRM_REQUIRED` 且令牌有效，原工具原参数附令牌**只调用一次**（发起即置 `confirmation_sent=True`，禁止再次核销、外传或落日志）；`OK` 按领域评估器核对成功位与结算一致性；`UPGRADE` 经 `post_confirm_hook` 在同一操作内联动 `prepare_upgrade` / `record_confirmed_upgrade`；返回脱敏回执 |
| 6 | `scan_turn_blockers` | 异步 | `async def scan_turn_blockers(self) -> list[TurnBlockerSummaryDTO]` | `list[TurnBlockerSummaryDTO]`（0..2 项：至多一条当前回合阻塞 + 至多一条待决占领） | `GameAdapterFaultError`（`BRIDGE_STATUS_*`、`TURN_OVERVIEW_*`、`END_TURN_STATUS_MISSING`、`END_TURN_STATUS_UNRESOLVED`、`PENDING_CAPTURE_INVALID`、`ADAPTER_UNAVAILABLE`、`STALE_BRANCH`、MCP 故障；`confirmation_sent=False`） | 严格零写扫描：锁内调 `get_bridge_status(include_end_turn_status=True)`，必要时取最新 `get_turn_overview` 补查一次；另查 `get_pending_city_capture`（`stale=True` 至多原样重查一次，二次仍 `stale` 报故障）。按 Lua `ENDTURN_BLOCKING_ENUM_NAMES` 24 类逐样本映射 `blocker_type` 与 `requires_human_or_tier1`（仅路由建议，不代行决策），有效且非 `stale` 的 `has_pending_capture` 独立追加 `PENDING_CITY_CAPTURE` 并与回合阻塞同类同实体去重；`NO_BLOCKING` 且可结束且无占领才返回空；未知阻塞保留原名并上提；禁止自动清障 |
| 7 | `end_turn_and_wait_sync` | 异步 | `async def end_turn_and_wait_sync(self, after_turn_seq: int \| None, *, auto_skip_ready_units: bool = True, wait_timeout_sec: float = 60.0) -> TailSyncOutcomeDTO` | `TailSyncOutcomeDTO`（`status: TailSyncStatusEnum` 四态之一：`NEXT_TURN_READY` / `DIPLO_PROMPT_INTERRUPTED` / `BLOCKED_NOT_ENDED` / `WAIT_HEARTBEAT_TIMEOUT`；`new_turn_number`、`new_turn_seq`、`diplo_prompt: DiploPromptContextDTO \| None`、`remaining_blockers: list[TurnBlockerSummaryDTO]`、`message`） | `ValueError`（`after_turn_seq` 非 `None` 时须为非负严格整数；`auto_skip_ready_units` 非纯 `bool`；`wait_timeout_sec` 非正、非有限或 `bool`）；`GameAdapterFaultError`（`STALE_TAIL_TURN`、`TAIL_BASELINE_MISMATCH`、`UNRESOLVED_WRITE_ISOLATED`、`END_TURN_BLOCKED`、`END_TURN_PAYLOAD_INVALID`、`WAIT_NEXT_TURN_PAYLOAD_INVALID`、`DIPLO_PROMPT_PAYLOAD_INVALID`、`DIPLO_PROMPT_REDACTION_CONFLICT`、`TAIL_READ_*`、`END_TURN_STATUS_*`、`END_TURN_RECEIPT_INVALID`、`END_TURN_BLOCKERS_MISSING`、`PENDING_CAPTURE_INVALID` 及传输/超时故障；确认真实 `confirmation_sent` 位） | 以「局 + 已同步回合 + 提交前 `turn_seq`」关联一次收尾：`after_turn_seq=None` 时先取可信当前序号，显式旧序号不得结束新回合；校验参数与基线后以 `auto_skip_ready_units` 经共享确认内核调 `end_turn`（沿用确认闭环）；仅明确 `turn_ended=True` 且进入等待才以总预算分段调用 `wait_for_next_turn(after_turn_seq=原基线, interrupt_on_diplo_prompt=True, timeout_sec=剩余片长)`。四态：`BLOCKED` 且未结束 → 合并阻塞并重扫返回 `BLOCKED_NOT_ENDED`（零等待，清障核实后方可重入）；外交中断 → 必补读 `get_pending_diplo_prompt` 一次并生成稳定非空 `prompt_id` 返回 `DIPLO_PROMPT_INTERRUPTED`；`synced=True` 且序号回合推进 → `NEXT_TURN_READY` 并撤销旧缓存；合法未推进且未到期续等，预算耗尽返回 `WAIT_HEARTBEAT_TIMEOUT`。并发重复调用、应答后重入只续等或复用确定结果，禁止重复结束；`NextTurnSyncResultDTO` 无 `timed_out` 字段，真实传输超时走故障通道 |
| 8 | `aclose` | 异步 | `async def aclose(self) -> None` | `None` | `GameAdapterFaultError`（`ADAPTER_CLOSE_TIMEOUT`，`retryable=True`，仅当等待回收超过 `close_timeout_sec` 时；后台回收继续，可重入续收） | 统一关闭三端口共享的 `AdapterState`：先遮蔽索引与旧视野、拒绝新请求，统一关闭底层会话并回收 Owner Task 与子进程；幂等、跨 Task 并发安全、每个等待者有界；关闭后 A 远程调用快速故障、B 返回故障回执、短码端口停止暴露旧实体 |

### 3.4 `AgentReadOnlyToolsPort`（1 同步 + 1 异步，`AgentReadOnlyToolsAdapter`）

| # | 方法名 | 同步/异步 | 精确签名（含默认值，实测） | 返回值 | 主要异常 | 职责 |
| :---: | :--- | :---: | :--- | :--- | :--- | :--- |
| 9 | `list_tool_specs` | 同步 | `def list_tool_specs(self, role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"]) -> list[ToolSpecDTO]` | `list[ToolSpecDTO]`：27 项（25 项原生只读 + `inspect_local_map` + `evaluate_diplomatic_deal`），两角色内容相同，每次返回独立深副本（副本修改不污染目录，实测两次调用列表元素非同一对象） | `ValueError`（角色非 `TIER1_ADVISOR`/`TIER2_CHIEF`，消息「角色无权列举只读工具。」）；不抛其它异常，不启动 MCP 进程 | 从本地静态目录生成封闭 JSON Schema 的 `ToolSpecDTO`（`parameters_json_schema` 顶层含 `additionalProperties: False`，逐键保留必填、可空、类型、范围、默认与嵌套约束）；两角色共享全量 27 项白名单；纯本地、零下行 |
| 10 | `invoke_tool` | 异步 | `async def invoke_tool(self, role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"], tool_call: ToolCallDTO, *, game_id: str, turn_number: int) -> ReadOnlyToolResultDTO` | `ReadOnlyToolResultDTO`（`call_id`、`tool_name`、`ok`、`content_text`、`new_image_ref: ImageRefDTO \| None`、`local_short_codes: list[ShortCodeEntryDTO]`、`is_infra_fault: bool`、`fault: GameAdapterFaultDTO \| None`） | **仅两种抛出**：`ValueError`（`tool_call` 非 `ToolCallDTO`，或其 `call_id`/`tool_name` 含空白/为空——`ReadOnlyToolResultDTO` 标识禁止内部空白的跨包边界前置拦截）；`asyncio.CancelledError` 原样透传。其余全部业务拒绝/参数错误/越权/未知工具/跨局/错回合返回 `ok=False`、`is_infra_fault=False` 且附纠偏提示；不可恢复断连/超时/协议冲突/会话关闭返回 `ok=False`、`is_infra_fault=True` 且 `fault` 非空（脱敏）；绝不向调用方泄漏凭据 | 逐次验证角色、工具名（仅 27 项白名单；原生写名、`end_turn`、快照、`switch_to_live`、`submit_*`、`request_*`、`read_handoff_history` 等一律拒绝且零下行）、`game_id`/`turn_number` 与已同步回合身份（`TURN_SYNC_REQUIRED`/`TURN_CONTEXT_MISMATCH`/`TURN_STALE_RESYNC_REQUIRED`）、`arguments` 映射与封闭 Schema；在共享操作锁内执行单次只读调用（原生 25 项含 7 个实体槽短码/语义串/整数等价解析；`get_bridge_status` 白名单裁剪仅留 `turn_overview_auto_seq` 与 `end_turn_status`；`wait_for_next_turn` 默认 `timeout_sec=1.0`、范围 `(0,5]`、强制 `interrupt_on_diplo_prompt=True`、拒绝 `false`、无权消费 A 收尾进度）；扩展 `inspect_local_map` 默认零往返缓存重绘、`refresh_tiles=True` 分页刷新；扩展 `evaluate_diplomatic_deal` 递归剥离任意层 `confirm_token` 与伪造控制值后强制 `evaluate_only=True`，仅接受 `applied=False` 的询价结果，零核销、零签约；观察到跨回合即隔离旧视野 |

> 说明：`AgentReadOnlyToolsAdapter.invoke_tool` 对「非法角色」不抛异常，而是返回自愈拒绝回执（`ok=False`、`is_infra_fault=False`），与 `list_tool_specs` 抛 `ValueError` 形成有意区分（设计 §5.1：「非法角色列举抛 ValueError，调用则给自愈回执」）。

### 3.5 通道 A 具体类测试扩展（2 个异步方法）

仅定义在 `DeterministicGameAdapter`（`layer2_adapter.py:184`、`:188`），委托 `SnapshotOperations(state)`；**不修改** `ports.py` 的 `DeterministicGamePort`，路径仅供通道 A 测试使用。

| # | 方法名 | 同步/异步 | 精确签名（含默认值，实测） | 返回值 | 主要异常 | 职责 |
| :---: | :--- | :---: | :--- | :--- | :--- | :--- |
| 11 | `save_turn_snapshot` | 异步 | `async def save_turn_snapshot(self, tag: str) -> str` | `str`：M2 `save_turn_snapshot` 返回的标量路径原文（`allow_scalar_str=True` 解包） | `ValueError`（`tag` 非字符串或空白/纯空白，发令前拒绝零下行）；`GameAdapterFaultError`（`SNAPSHOT_SAVE_FAILED`——回包非 `OK`、工具名不符、路径非非空字符串；`ADAPTER_UNAVAILABLE`、`STALE_BRANCH`、MCP 传输/协议故障；`confirmation_sent=False`） | 共享操作锁内按 M2 同名工具传 `{"tag": tag}`，保存测试快照并返回路径；不改变当前对局态、不做本地文件系统访问；与其他复合操作串行不交错 |
| 12 | `load_turn_snapshot` | 异步 | `async def load_turn_snapshot(self, snapshot_path: str) -> LoadSnapshotResultDTO` | `LoadSnapshotResultDTO`（`loaded: bool`、`runtime_mode: Literal["MOCK"]`、`snapshot_path: str`、`overview: TurnOverviewDTO`） | `ValueError`（`snapshot_path` 非字符串或空白，发令前拒绝零下行）；`GameAdapterFaultError`（`SNAPSHOT_LOAD_FAILED`——未证实有效 MOCK 快照：原始载荷须为字典且 `loaded is True`、`runtime_mode == "MOCK"`、`overview` 为含 `turn_number`/`active_player_id`/`player_civ` 的字典、严格模型校验一致、`active_player_id >= 0`、`player_civ` 非空白，且回显 `snapshot_path` 经词法核对与请求匹配；`ADAPTER_UNAVAILABLE`、`STALE_BRANCH`、MCP 传输/协议故障） | 共享操作锁内先 `invalidate(turn_advanced=True)` 遮蔽旧索引，再以 `{"snapshot_path": snapshot_path}` 单次调用 `load_turn_snapshot`（绝不重发）；成功或结果不明/取消均在 `finally` 中 `clear_upgrades()` 并 `invalidate(new_branch=True)`，撤销旧实体可见性、旧视野与旧局收尾资格，并切断所有排队旧局请求；重新同步前依赖缓存的调用一律被拒；回放分支需调用方传独立 `game_id_override`（供 `sync_turn_context`），禁止复用旧分支未决授权；路径只做词法核对（HTTP/UNC/设备/扩展/POSIX 等只做纯路径比较；仅可信本地 `stdio` 普通盘符回显时允许逐段查询 Windows 真实 8.3 别名），不访问客户端文件系统，符号链接与允许根由 M2 服务端校验 |

### 3.6 异常契约速查（三端口共用）

| 异常类型 | 基类 | 关键属性 | 使用场景 |
| :--- | :--- | :--- | :--- |
| `OrchestratorConfigError` | `Civ5OrchestratorError` | `code`（默认 `ORCHESTRATOR_CONFIG_INVALID`）、`message`、`retryable=False`、`details`、`to_dict()` | 工厂依赖缺失/非法、传输配置与感知配置非法、`sync_turn_context(game_id_override=...)` 非法局标识 |
| `GameAdapterFaultError` | `Civ5OrchestratorError` | `fault: GameAdapterFaultDTO`（`code`、`message`、`tool_name`、`retryable`、`confirmation_sent`、`details` 的脱敏独立拷贝）、`confirmation_sent: bool`、`code`、`message`、`retryable`、`details`、`to_dict()`；`details` 恒含 `confirmation_sent`，有工具名时含 `tool_name` | 所有不可自愈故障：传输断连/超时/协议损坏/越权拒绝/未决写隔离/生命周期不可用；异常构造期与属性读取期双重脱敏 |
| `MediaAssetNotFoundError` | `Civ5OrchestratorError` | `image_ref_id`（只读脱敏）、`details`（含 `image_ref_id` 与 `reason` 等）、`code`（默认 `MEDIA_ASSET_NOT_FOUND`）、`__cause__` | `MediaAssetStorePort.get_asset_meta` / `resolve_local_path` 找不到资产或 `.meta.json` 损坏（含旧整数 `entity_id` 遗留 `.meta.json`） |
| 内置 `ValueError` | — | — | 端口入口参数违约（非法 `unit_ref`/`target_coords`/`after_turn_seq`/`wait_timeout_sec`/空白 `tag`/`snapshot_path`、`invoke_tool` 标识非法、`list_tool_specs` 非法角色、缓存未同步等本地前置拒绝） |
| `asyncio.CancelledError` | `BaseException` | — | 原样透传，不吞取消；取消同样保留未决写事实且不触发自动重放 |

---

## 4. 实体短码注册表、空间感知、视口与资产落盘规范

### 4.1 实体短码注册表（`short_codes.py` / `StickyShortCodeResolver`）

#### 4.1.1 五类短码与永久粘性

| 类别（`ShortCodeEntityKindEnum`） | 前缀 | `entity_id` 语义编码（精确） | `parse_entity_raw_id` 反解正则（ASCII） |
| :--- | :---: | :--- | :--- |
| `OUR_UNIT`（我方单位） | `U` | `{owner_player_id}:{raw_id}:{TYPE}`；升级回合为 `{owner}:{raw}:{OldType}->{NewType}`，下一回合恢复 `{NewType}` | `([0-9]+):([0-9]+):([A-Z][A-Z0-9_]*)(?:->([A-Z][A-Z0-9_]*))?` |
| `ENEMY_UNIT`（可见敌军单位） | `E` | `{owner_player_id}:{raw_id}:{TYPE}`（同上，可带单箭头 `OldType->NewType`） | 同上 |
| `OUR_CITY`（我方城市） | `C` | `{owner_player_id}:{city_id}({population})`，未知人口写 `(?)` | `([0-9]+):([0-9]+)\(([0-9]+|\?)\)` |
| `ENEMY_CITY`（敌方城市） | `X` | `{owner_player_id}:{city_id}({population})`，未知人口写 `(?)` | 同上 |
| `CITY_STATE`（城邦） | `S` | `{TRAIT}:{city_state_id}({population})`，未知人口写 `(?)` | `(CUL\|MIL\|MAR\|MER\|REL\|UNK):([0-9]+)\(([0-9]+|\?)\)` |

编码与分配规则：

1. **编号格式**：短码匹配 `^[UECXS][0-9]+$`（ASCII），每类前缀各自从 `1` 起单调递增（`U1, U2, ...`、`E1, ...`、`C1, ...`、`X1, ...`、`S1, ...`）。
2. **同 `game_id` 永久粘性**：同一 `game_id` 生命周期内，`EntityKey(kind, owner_player_id, raw_id)` 一经注册即永久锁定对应短码，跨回合不改变、不回收、不复用；阵亡、退入迷雾、移出当前活跃表后旧号仍被保留，新实体只在对应前缀尾部追加；仅当 `update()` 收到不同 `game_id` 时整体重置注册表（全部前缀从 1 重新计数）。
3. **注册表写入**：`StickyShortCodeResolver.update(game_id, turn_number, observations)` 原子提交一批 `EntityObservation`：拒绝 `turn_number` 回退；校验批次内同 `EntityKey` 冲突观察；拒绝字符串/字节/非序列；先检查整条升级链的可见冲突再选取有当前键可见证据的单位；单位仅接受 `visibility == "VISIBLE"` 的观察，迷雾（`REVEALED_FOG`）单位不进入活跃表；已登记或本批出现的城邦不再同时占用 `ENEMY_CITY` 编号；`active` 表按 `(前缀顺序 U,E,C,X,S → owner_player_id → raw_id)` 排序。
4. **别名与查询**：每个实体同时登记原始 ID 字符串、`{owner}:{raw}`、短码、普通语义串与当前 `entity_id` 作为别名（原文与全大写两种拼写）；`resolve_entity(ref, expected_kind)` 支持大小写短码、当前与旧语义串、M2 复合串（如 `{owner}:{raw}`）及严格整数（非 `bool`、非负），仅在**当前活跃表**中按 `expected_kind` 过滤并沿已生效升级链定位，候选唯一才返回深拷贝，否则返回 `None`；`bool`、含空白字符串、非法 `expected_kind`、负数、类型不符均返回 `None`。
5. **M2 下行值**：上层必须**先 `resolve_entity` 再 `parse_entity_raw_id(entry)`** 得到原生整数，严禁对 `entity_id` 直接 `int()` 或拆串猜测；写路由/只读参数按字段指定 `UNIT`/`CITY`/`PLAYER`/`ANY` 期望类别，过滤所属方、类型、可见性与唯一性；玩家域允许原生整数直接按 M2 玩家域传递，字符串只能映射城邦（`S*`），禁止将城市或单位 ID 冒充玩家。

#### 4.1.2 城邦特质前缀与未知人口

- 城邦特质代码映射（`_TRAIT_CODES`，输入 `strip().upper()` 后匹配）：

| 公开代码 | 含义（`city_state_trait_codes`） | 可接受输入 |
| :---: | :--- | :--- |
| `CUL` | 文化型 | `MINOR_CIV_TRAIT_CULTURED`、`CULTURED`、`TRAIT_0` |
| `MIL` | 军事型 | `MINOR_CIV_TRAIT_MILITARISTIC`、`MILITARISTIC`、`TRAIT_1` |
| `MAR` | 航海型 | `MINOR_CIV_TRAIT_MARITIME`、`MARITIME`、`TRAIT_2` |
| `MER` | 商业型 | `MINOR_CIV_TRAIT_MERCANTILE`、`MERCANTILE`、`TRAIT_3` |
| `REL` | 宗教型 | `MINOR_CIV_TRAIT_RELIGIOUS`、`RELIGIOUS`、`TRAIT_4` |
| `UNK` | 未知类型 | `None`、非字符串或其它任何未识别值（统一回退 `UNK`） |

- **未知人口 `(?)`**：城市/城邦的 `entity_id` 仅在 `population_measured is True` 且 `population is not None` 时写入实测人口数字；否则一律写作 `(?)`，默认值永不冒充实测数据。感知层对 `pop` 缺失或 `pop == 0`（占位零值）统一视作未实测，由注册表编码为 `(?)`。
- `EntityKey` 约束：`CITY_STATE` 的 `owner_player_id` 必须等于 `raw_id`（城邦玩家 ID 即城邦 ID）；`kind` 必须为 `ShortCodeEntityKindEnum`；`owner_player_id`/`raw_id` 为非负严格整数（拒绝 `bool`）。
- 单位兵种规范化：`strip().upper()` 后仅删除**一个**前导 `UNIT_`，结果须匹配 `^[A-Z][A-Z0-9_]*$`（`_UNIT_PATTERN`）。

#### 4.1.3 `parse_entity_raw_id(entry)`

```python
def parse_entity_raw_id(entry: ShortCodeEntryDTO) -> int
```

- 按 `entry.entity_kind` 选择上表正则严格全匹配（`re.ASCII`）；解析出 `raw` 后核对 `entry.owner_player_id`：单位/城市须等于 `entity_id` 中 `owner`，城邦须等于 `raw`（若 `owner_player_id` 非 `None`）。
- 单位/敌军的 `entity_id` 允许至多一个 `->` 箭头（`OldType->NewType`），箭头两侧均为合法兵种或模组兵种标识。
- 异常：`ValueError`——`entry` 非 `ShortCodeEntryDTO`、单位/城市/城邦类别各自格式不合法、归属与 `owner_player_id` 不一致、未知实体类别。

#### 4.1.4 升级绑定 `UpgradeBinding` 与同回合箭头

```python
@dataclass(frozen=True)
class UpgradeBinding:
    game_id: str
    turn_number: int
    old_key: EntityKey
    new_key: EntityKey
    old_unit_type: str
    new_unit_type: str
    inherited_short_code: str | None = None
```

字段校验（`__post_init__` 抛 `ValueError`）：

- `game_id` 非空字符串（`strip()` 规范化）；`turn_number` 非负严格整数；
- `old_key`、`new_key` 均为 `EntityKey` 且均属单位类别（`OUR_UNIT`/`ENEMY_UNIT`）；两端必须**同类别且同归属玩家**（禁止跨类别或跨归属）；
- `old_unit_type`、`new_unit_type` 经单位兵种规范化（去一个 `UNIT_` 前缀并大写）；
- `inherited_short_code` 为 `None` 或合法短码（`^[UECXS][0-9]+$`，大写规范化）。

绑定语义（`StickyShortCodeResolver.record_unit_upgrade(binding)`）：

1. **同 ID 升级**：不发 `record_unit_upgrade`，由重新观测（`update`）识别——同一 `EntityKey` 的兵种从 `OldType` 变为 `NewType` 时记录当回合箭头 `_UnitUpgradeArrow`；`entity_id` 在升级回合显示 `OldType->NewType`，下一回合只显示 `NewType`；绑定回合重扫到已淘汰旧兵种或与显式目标矛盾时 `update` 抛 `ValueError`。
2. **换 ID 升级**：确认成功后以 `unit_after`、`upgraded_unit_id` 和原单位核对，同局同回合同类同归属构造 `UpgradeBinding` 经 `record_unit_upgrade` 在新实体分号前（写入 `active` 表前）继承旧短码：校验 `old_key` 已注册且未重定向、`inherited_short_code` 非空时须等于旧实体当前短码、`new_key` 未被其他短码占用且无既有重定向、`turn_number` 不早于当前回合与旧箭头生效回合、`old_key != new_key`。
3. **迁移与别名**：`permanent[new_key] = old_code`，`redirects[old_key] = (turn, new_key)`，`arrows[new_key]` 记录 `(origin_type, bound_new_type, retired_old_types)`；若绑定回合即当前回合，立即将旧活跃条目迁移到 `new_key`（新条目沿用旧条目坐标/名称，兵种为 `new_unit_type`）；旧号别名保留在原始键上并沿升级链迁移，**旧串仍仅解向当前可见唯一实体**。
4. **证据与冲突**：证据缺失先重取（同步/补读至多一次独立 `get_turn_overview` 证据），禁止凭坐标猜关联；概览或地块复现退役旧号存活、异坐标/异兵种/布尔伪值/单侧缺失/重复编号等均隔离并抛 `UPGRADE_EVIDENCE_CONFLICT`（保留对应升级段的真实 `confirmation_sent`），绝不重发；已确认的历史仅在同局同回合有效，切局/读档/跨回合不沿用。

#### 4.1.5 旧整数 `.meta.json` 遗留资产边界（S2-E0）

- `ShortCodeEntryDTO.entity_id: str`（含禁止空白校验）为包验收 `P1-CR-01` / `M4-SYNC-04`（S2-E0）封版契约；旧版资产中若 `.meta.json` 的 `short_codes[].entity_id` 为整数（例如 `7`），反序列化 `ShortCodeEntryDTO.model_validate` 抛出 `ValidationError`。
- 真实 `MediaAssetStore` 行为（T1-4 节点 `test_layer2_t1_bundle_entities` 实证）：
  - `await store.get_asset_meta(image_ref_id)` 捕获 `(OSError, ValueError, ValidationError)` 后抛出 `MediaAssetNotFoundError`：`image_ref_id` 为请求资产 ID，`details["reason"] == "meta_file_corrupted"`，`__cause__` 为 `ValidationError`；
  - `await store.list_turn_assets(game_id, turn_number)` 跳过该类旧资产（返回不含旧资产，同回合仅有旧资产时返回 `[]`）；
  - **不迁移、不改写**：旧 `.meta.json` 字节与目录文件 SHA-256 前后 100% 不变；同一存储注入新 bundle 正常同步可落盘新资产且旧资产保持原样。

### 4.2 空间感知与地图分页

#### 4.2.1 地图几何 `MapGeometry`（`hex_geometry.py`）

| 字段 | 类型 | 默认值 | 约束 |
| :--- | :--- | :--- | :--- |
| `width` | `int` | 必填 | 正严格整数（`bool` 拒绝） |
| `height` | `int` | 必填 | 正严格整数（`bool` 拒绝） |
| `is_wrap_x` | `bool` | `True` | 严格 `bool` |
| `is_wrap_y` | `bool` | `False` | 严格 `bool`；`is_wrap_y=True` 时要求 `height` 为偶数（odd-r 六边形拓扑不支持奇数高度纵向卷绕） |
| `offset_convention` | `Literal["odd-r"]` | `"odd-r"` | 仅支持 `"odd-r"` |

- 坐标系：**北上**；odd-r 奇数行向东偏半格；`y=0` 最南，向北递增，屏幕 Y 轴反向；轴向投影 `x_axial = x - (y - (y & 1)) // 2`；格心 `(origin_x + √3·r·(ux + (uy & 1)/2), origin_y - 1.5·r·uy)`，顶点自正上方起顺时针 6 点。
- 卷绕：`normalize_coord` 在卷绕轴取模、非卷绕越界返回 `None`；`hex_distance` 取含合法卷绕副本的立方距离最小值；`split_wrap_rect` 把跨接缝矩形拆为规范区间；`build_viewport` / `hex_center` / `hex_vertices` / `river_edge_segment` 为同层公开几何函数。

#### 4.2.2 地图分页（`PerceptionService._pages` / `_validate_page`）

| 规则 | 内容 |
| :--- | :--- |
| 页大小上限 | `page_size` 来自 `PerceptionServiceConfig.page_size`（默认 200，合法范围 `1..400`，非布尔整数）；**单页不超过 400**；同步与局部刷新均按此页大小分页请求 `get_explored_map` |
| 页码与参数 | 请求从 `page=1` 递增，参数 `{"page", "page_size", "only_visible": False}`；局部刷新窗口附加 `x1, y1, x2, y2` |
| 单页校验 | 原始 `page_size`、`total_pages`、`matched_total`、`page`、`map_width`、`map_height` 为非负/正自然数；`1 <= data.page_size <= requested`；`data.page == page`；`(map_width, map_height)` 与 `MapGeometry` 一致；`tiles` 为列表；`rect` 存在时须为 `ExploredMapRectDTO` 且与请求闭区间一致（局部请求缺 `rect` 报故障） |
| 总数算术 | `matched_total == 0` 时仅允许 `page == 1`、`tiles == []`、`total_pages ∈ {0, 1}`、`has_more is False`；`matched_total > 0` 时要求 `matched_total <= 面积`、`total_pages == ceil(matched_total / page_size)`、`page <= total_pages`、`has_more is (page < total_pages)`、`len(tiles) == min(page_size, matched_total - (page-1)*page_size)` |
| 跨页一致 | 首屏记录 `(page_size, total_pages, matched_total)` 基线与 `rect is None` 状态，后续页漂移抛 `PERCEPTION_INVALID`（`get_explored_map`） |
| 地块校验 | 每格须为 `ExploredTileDTO`、坐标非负且 `< width/height`（局部窗口须在窗口闭区间内）、不得越界或重复；全部页合并后 `len(tiles) == matched_total` |
| 净化（`_sanitize`） | `visibility != "VISIBLE"` 的地块剔除全部单位字段（`friendly_unit_id`/`friendly_units`/`enemy_unit`/`enemy_units`）；`enemy_unit.enemy_killed` 置 `None`、`enemy_units` 过滤阵亡项；敌军 `owner_name` 清空为空串（当前接口无遇见状态）；`city.pop == 0` 占位视为未实测并移除字段；以 `model_validate(deepcopy(payload), strict=True)` 重建 |
| 失败原子性 | 任一页失败/取消不提交候选缓存与注册表；刷新失败时前置页注入变更保持原子性（旧缓存不受污染） |

- 感知同步的必选与增强数据：`get_bridge_status(include_end_turn_status=True)`、`get_turn_overview`、`get_empire_intel(scope="ALL", include_details=False)`、`get_game_metadata`、`get_explored_map` 全量分页、`get_city_states_overview`、`get_notifications`；增强工具（城邦概览/通知）在 `BUSINESS_REJECTED` 时可降级为 `None` 并记录告警，其它情况非 `OK` 均抛 `PERCEPTION_INVALID`。回合序号 `turn_seq` 仅采信显式披露值（`heartbeat.turn`/`turn_seq`/`active_player` 与 `turn_overview_auto_seq` 须一致），缺失或冲突报故障；`get_game_metadata.current_turn` 必须等于 `overview.turn_number`。

### 4.3 纯内存 `Pillow` 六边形渲染与八类战术图层

#### 4.3.1 渲染入口与不变量

```python
def render_map(
    tiles: Sequence[ExploredTileDTO], geometry: MapGeometry, viewport: MapViewportSpecDTO,
    short_codes: Sequence[ShortCodeEntryDTO], *, overlay_input: TacticalOverlayInput | None = None,
    spec: VisualSpec | None = None,
) -> RenderedMap
```

- `RenderedMap`（`@dataclass(frozen=True)`）：`png_bytes: bytes`（须以 PNG 魔数 `\x89PNG\r\n\x1a\n` 开头）、`metadata: RenderedViewMetadata`、`short_codes: tuple[ShortCodeEntryDTO, ...]`（须与 `metadata.visible_short_codes` 同源相等）。
- **纯内存渲染**：`map_renderer.py` 是包内唯一导入 `PIL`（`Image`/`ImageChops`/`ImageDraw`/`ImageEnhance`/`ImageFont`）的模块；字体、画布、PNG 编码均在内存完成（`BytesIO`），渲染器不接触资产存储、游戏连接或全局经济状态；`PerceptionService._picture` 通过 `asyncio.to_thread(render_map, ...)` 避免阻塞事件循环。
- **确定性**：视觉规范 `VISUAL_SPEC_VERSION = "m4-pkg1-s2-visual-spec-v1"` 单例（`get_visual_spec()`）；同一输入产生确定性输出；`build_static_legend_prompt()` 字节稳定（图中与提示共享单源）；`build_dynamic_view_description(metadata)` 仅从单图元数据生成说明，区分图层三态（已绘制/已请求但空层/未请求）并仅回显白名单局部实体。
- **输入净化**：进入场景前对 `tiles` 再做一次排除字段重建（`REVEALED_FOG` 地块剔除单位字段），拒绝 `bool` 坐标/尺寸、重复图层、越界/重复坐标；`short_codes` 重新校验复制；渲染角色与历史升级绑定由上游 `StickyShortCodeResolver` 保证，渲染器核对当前归属与兵种事实一致。
- **绘制顺序**（`draw_order`）：地形 → 地貌 → 规范 E/SE/SW 河边 → 改良与道路 → 战术填色/路径/资源产出 → 边界与迷雾安全遮罩 → 五类徽标/简洁血条/军民错位 → 画布边缘 `(x, y)` 空间刻度。

#### 4.3.2 河流、迷雾与零全局数值 HUD 红线

- **河流**：`river_rule` = 「青蓝规范 E/SE/SW 三边河流，每条边只绘一次；仅有 `has_river=True` 且无具体河边时绘温和无方向水纹，不臆造方向」；`river_rgb = (49, 204, 222)`；`river_edge_segment(coord, edge, view)` 仅接受 `"E"`（顶点 1→2）、`"SE"`（2→3）、`"SW"`（3→4），其它边名抛 `ValueError`。每条河只在规范 E/SE/SW 边绘制一次，消除相邻六边形双边重绘。
- **战争迷雾遮罩红线**：
  - 视觉规范 `fog_styles["SAFETY"] = {"description": ..., "always_hide_fog_units": True}`：「关闭 `BORDER_AND_FOG` 仍强制安全过滤，绝不绘 `REVEALED_FOG` 隐藏单位、旧短码、血条或可反推隐藏单位的焦点」；
  - `BORDER_AND_FOG` 图层仅控制边界与雾化**视觉样式**，关闭只影响视觉，安全隔离始终生效；
  - 迷雾（`REVEALED_FOG`）隐藏单位/旧短码/敌方徽标/可反推焦点永不进入渲染输入或 `metadata.visible_short_codes`；`FOCUS_TARGETS` 仅以明示坐标或当前可见短码对应目标绘靶圈，裁至窗口，隐藏或无效引用不回显；
  - `REVEALED_FOG` 视觉样式：已探明迷雾降饱和加暗（`saturation_scale=0.35`、`brightness_scale=0.55`）；`UNEXPLORED` 深色留空 `(22, 25, 33)`。
- **零全局数值 HUD 红线**：`coordinate_system_rule` 明确「北上；odd-r 奇数行向东偏半格，y=0 最南，向北递增，屏幕 Y 轴反向；画布边缘 `(x,y)` 空间刻度，**零全局数值 HUD，无顶部或底部经济状态栏**」。图像不得绘制金币/科研/文化/信仰/回合数等全局数值栏或 HUD，仅允许画布边缘 `(x, y)` 空间刻度、图内徽标/血条/资源产出简码等已授权局部信息。
- **徽标体系**（`BadgeShapeEnum` 五种形状）：`OUR_UNIT` → `U` / `ROUNDED_CAPSULE`；`ENEMY_UNIT` → `E` / `DIAMOND`；`OUR_CITY` → `C` / `STAR`；`ENEMY_CITY` → `X` / `CITY_BANNER`；`CITY_STATE` → `S` / `SHIELD`。`BadgeStyle` 字段：`kind`、`code_prefix`、`shape`、`shape_desc`、`color_desc`、`fill_rgb`、`border_rgb`、`text_rgb`、`outline_rgb`、`anchor`、`entity_id_rule`。

#### 4.3.3 八类战术叠加图层 `TacticalOverlayEnum`

按枚举声明顺序（实测）：

| 序 | 枚举值 | 语义（`overlay_descriptions` 摘要） |
| :---: | :--- | :--- |
| 1 | `SHORT_CODE_BADGES` | 仅以已授权短码、可见叠栈与城市事实关联绘五类徽标，已知血量才绘血条 |
| 2 | `THREAT_AND_RANGE` | 仅以显式威胁格和射程集合绘透明威胁填色与射程轮廓，禁止由隐藏兵力外推 |
| 3 | `MOVEMENT_AND_PATH` | 仅以显式可达格与有序路径绘可达填色和方向线，接缝用最近副本，禁止自行寻路 |
| 4 | `ZOC_HIGHLIGHT` | 仅以显式控制区格集合绘独立纹理，邻格不默认视为控制区 |
| 5 | `RESOURCE_MARKERS` | 仅以已揭示 `resource_type` 与已知 `resource_count` 绘资源简码和可用数量，禁止补全未揭示资源 |
| 6 | `YIELD_ICONS` | 仅以实际披露的 `yields` 分项绘 ASCII 简码，缺省对象不充当实测 |
| 7 | `BORDER_AND_FOG` | 仅以已揭示 `owner_id`、相邻归属与 `visibility` 绘边界和雾化；关闭只影响视觉样式，安全隔离始终生效 |
| 8 | `FOCUS_TARGETS` | 仅以明示坐标或当前可见短码对应目标绘靶圈，裁至窗口，隐藏或无效引用不回显 |

- 附加简码：产出 `food→F`、`production→P`、`gold→G`、`science→S`、`culture→C`、`faith→R`；资源简码为 ASCII 缩写且未知统一 `?`；道路样式 `ROAD`（浅褐单线）、`RAILROAD`（深灰双线）、`PILLAGED`（断线）。
- `TacticalOverlayInput`（`@dataclass(frozen=True)`）：字段 `threat_coords`、`range_coords`、`reachable_coords`、`path_coords`、`zoc_coords`、`focus_coords` 均为 `tuple[Coord, ...] | None = None`，`focus_short_codes: tuple[str, ...] | None = None`；除 `path_coords` 外坐标集合排序去重，`path_coords` 原样保留顺序与重复节点；`focus_short_codes` 去空白校验后大写排序去重；`None` 区分「未提供」与「已知空集」。

### 4.4 视口 `MapViewportSpecDTO` 规范

| 字段 | 类型 | 默认值 | 约束 |
| :--- | :--- | :--- | :--- |
| `center_x` | `int` | `0` | 严格整数（拒绝 `bool`） |
| `center_y` | `int` | `0` | 严格整数（拒绝 `bool`） |
| `radius` | `int` | `6` | 严格整数（拒绝 `bool`）且 `>= 0` |
| `is_full_overview` | `bool` | `False` | 纯 `bool`；`PerceptionServiceConfig.overview_viewport` 强制为 `True` |
| `zoom_scale` | `float` | `1.0` | 正有限浮点数（`> 0.0` 且 `math.isfinite`） |
| `overlays` | `list[TacticalOverlayEnum]` | `[]` | 元素须为 `TacticalOverlayEnum`，不得重复；配置与渲染均校验 |
| `width_px` | `int` | `1280` | 严格整数（拒绝 `bool`）且 `> 0` |
| `height_px` | `int` | `720` | 严格整数（拒绝 `bool`）且 `> 0` |

- **全景模式**（`is_full_overview=True`）：`PerceptionService._viewport(..., full=True)` 强制全景、图层不重复、严格复验；`render_map` 中全景缩放按 `zoom = min(1.0, zoom_scale)` 钳制以完整容纳地图边缘（若被钳制，`RenderedViewMetadata.missing_data_notes` 记录「全景缩放已钳制至 1，以完整容纳地图边缘」）；`overview_density_rule`：全景自适应容纳全部已探明地块，精简次要标签，优先可辨轮廓、短码与边缘刻度。
- **局部模式**（`is_full_overview=False`，经 `inspect_local_map` 工具/`PerceptionService.inspect_local_map`）：中心坐标须经 `normalize_coord` 落在地图内否则抛 `OrchestratorConfigError`；视口按中心与半径放大，`local_density_rule`：显示格心坐标、已知血条及所选叠加层，按文字包围盒避让防止遮挡与越界；`refresh_tiles=True` 时才按跨接缝拆分矩形分页刷新；默认使用同局同回合缓存重绘（零 MCP 下行），缺缓存提示先 `sync_turn_context`。
- `RenderedViewMetadata` 记录真实视口与安全筛选结果：`is_full_overview`、`center`、`radius`、`zoom_scale`、`width_px`、`height_px`、`unwrapped_bounds`、`canonical_rects`、`requested_overlays`、`drawn_overlays`、`empty_overlays`、`visible_short_codes`、`unrequested_overlays`、`focus_coords`、`focus_short_codes`、`missing_data_notes`、`is_wrap_x`、`is_wrap_y`、`spec_version`。
- 渲染前的视口安全校验：`center_x/center_y/radius/width_px/height_px` 必须为非布尔整数，`is_full_overview` 必须为纯 `bool`，`zoom_scale` 为 `int`/`float`，`overlays` 均为 `TacticalOverlayEnum` 且不重复；`hex_radius_px` 须有限且 `0 < r <= 1e6`，投影坐标绝对值不超过 `1e8`，否则拒绝渲染。

### 4.5 资产落盘与 `ImageRefDTO` 引用规范

#### 4.5.1 落盘链路（`PerceptionService._picture` → `MediaAssetStorePort.put_png`）

1. 在共享操作锁与解析器锁保护下读取已净化的 `TurnPerceptionCache` 与候选注册表；
2. `asyncio.to_thread(render_map, tiles, geometry, viewport, render_entries, overlay_input=...)` 纯内存渲染得到 `RenderedMap`，同源生成 `view_description = build_dynamic_view_description(rendered.metadata)`；
3. 主协程在 `put_png` 前复核生成代次与缓存基准未变（否则 `PERCEPTION_INVALID` 提示重新同步）；
4. 调用注入的资产存储端口 **`await asset_store.put_png(game_id, turn_number, rendered.png_bytes, viewport, short_codes)`**（`MediaAssetStorePort.put_png` 精确签名：`(self, game_id: str, turn_number: int, png_bytes: bytes, viewport: MapViewportSpecDTO, short_codes: Sequence[ShortCodeEntryDTO]) -> ImageRefDTO`）；
5. 对返回的 `ImageRefDTO` 做严格复验：`isinstance(ref, ImageRefDTO)` 且 `viewport` 为 `MapViewportSpecDTO`、`ImageRefDTO.model_validate(..., strict=True)` 一致、`ref.game_id == cache.game_id`、`ref.turn_number == cache.turn_number`、`ref.viewport == viewport`，不符抛 `PERCEPTION_INVALID`（「资产引用与当前局、回合或视口不一致」），不发布缓存；
6. 返回 `LocalMapResult(image_ref: ImageRefDTO, short_codes: list[ShortCodeEntryDTO], view_description: str)`；同步时写入 `TurnSyncContextDTO.overview_image_ref`、`scalar_digest`（标量摘要 + 换行拼接动态说明）与 `short_codes`；局部图时写入 `ReadOnlyToolResultDTO.new_image_ref` 与 `local_short_codes`。

`MediaAssetStorePort`（`orchestrator/ports.py:627`，由 `foundation.MediaAssetStore` 实现）方法速查：

| 方法 | 同步/异步 | 签名 | 职责（括号内为缺失/损坏时的错误） |
| :--- | :---: | :--- | :--- |
| `put_png` | 异步 | `(self, game_id: str, turn_number: int, png_bytes: bytes, viewport: MapViewportSpecDTO, short_codes: Sequence[ShortCodeEntryDTO]) -> ImageRefDTO` | 落盘 PNG 与 `.meta.json` 并原子更新索引，返回全局唯一不可变 `ImageRefDTO` |
| `resolve_local_path` | 同步 | `(self, image_ref_id: str) -> Path` | 校验并解析本地 PNG 绝对路径（缺失/非法抛 `MediaAssetNotFoundError`） |
| `get_asset_meta` | 异步 | `(self, image_ref_id: str) -> tuple[ImageRefDTO, list[ShortCodeEntryDTO]]` | 读取 `ImageRefDTO` 与锚定短码索引快照（旧整数 `entity_id` 的 `.meta.json` 抛 `MediaAssetNotFoundError`，`details["reason"]="meta_file_corrupted"`） |
| `list_turn_assets` | 异步 | `(self, game_id: str, turn_number: int) -> list[ImageRefDTO]` | 列出指定局与回合完好资产（跳过损坏/旧版元数据项，不迁移不改写） |

#### 4.5.2 `ImageRefDTO` 轻量引用与禁止夹带 PNG 字节/Base64 红线

- `ImageRefDTO` 字段：`image_ref_id: str`（必填非空）、`game_id: str`（非空、无内部空白、不得以 `data:` 开头）、`turn_number: int`（`>= 0`，拒绝 `bool`）、`viewport: MapViewportSpecDTO`、`sha256: str = ""`（非空时须为 64 位十六进制 SHA-256，小写归一）、`byte_size: int = 0`（`>= 0`，拒绝 `bool`）、`created_at_iso: str = ""`。
- `image_ref_id` 安全校验：拒绝 `data:image/`、Base64 形态载荷、空白与路径分隔符，仅接受安全引用 ID。
- **禁止对外夹带图像二进制/Base64**：`ImageRefDTO` 是 LangGraph State 与 Checkpointer 中唯一合法的图像载体；`TurnSyncContextDTO`、`UnitTacticalSnapshotDTO`、`ReadOnlyToolResultDTO`、`LocalMapResult` 等一切对外 DTO/结果仅携带 `ImageRefDTO` 与文本，不得包含 PNG 字节、Base64 或 `data:` URL；`inspect_local_map` 回执仅返回 `new_image_ref` 与说明文本，原图字节只写入 `MediaAssetStorePort`，离屏读取由 `ModelFactory` 经 `resolve_local_path` 按需延迟完成。
- **副本隔离与不可变性**：`TurnPerceptionCache` 对外返回深拷贝；`get_asset_meta` 返回副本，外部修改返回副本不影响缓存或已存资产；渲染后的 `RenderedMap.short_codes` 与 `metadata.visible_short_codes` 同源相等并独立复制。

---

## 5. 通道 A 写指令路由、确认闭环与收尾速查（待 V1-3b 续写）

> 本章为 V1-3b 占位。计划覆盖：13 类 26 路 `AtomicGameCommandDTO` 路由与成功字段对照表、`actor_ref`/`target_ref`/`params` 双轨解析与嵌套交易规则、确认令牌一次核销与八域高危域、`CommandExecReceiptDTO` 字段与本地前拒/直接成功/确认成功/首发故障/二发故障矩阵、四态 `TailSyncOutcomeDTO` 与外交应答续等、24 类阻塞与 `requires_human_or_tier1` 完整对照表。

## 6. 通道 B 全量只读工具目录、参数 Schema 与隔离边界（待 V1-3b 续写）

> 本章为 V1-3b 占位。计划覆盖：`TIER1_ADVISOR` / `TIER2_CHIEF` 共享 27 项工具（25 原生 + `inspect_local_map` + `evaluate_diplomatic_deal`）逐名参数、默认值、Schema 来源与用途；`get_bridge_status` 裁剪与 `wait_for_next_turn` 只读限时规格；`inspect_local_map` 八层叠加与刷新分页；`evaluate_diplomatic_deal` 令牌剥离与强制 `evaluate_only=True`；越权拒绝清单与 `ReadOnlyToolResultDTO` 回执语义。

## 7. 异常矩阵、故障脱敏与面向下游子包的标准调用示例（待 V1-3b 续写）

> 本章为 V1-3b 占位。计划覆盖：`McpToolCallOutcome` 四类受控态（`OK` / `CONFIRM_REQUIRED` / `READ_ONLY_BLOCKED` / `BUSINESS_REJECTED`）与 `INFRA_FAULT_ERROR_CODES` / `RECOVERABLE_BUSINESS_ERROR_CODES` / `ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES` 速查；完整故障码与脱敏边界；面向 `agent_graph`（`DeterministicGamePort` / `AgentReadOnlyToolsPort` / `ShortCodeResolverPort`）、`control_plane`（装配、关闭、故障重建对账）与 `M6-Lite`（只读媒体看图）的标准调用示例与禁止事项。

## 8. 未决边界、跨包约束与 S4/S5 交接清单（待 V1-3b 续写）

> 本章为 V1-3b 占位。计划覆盖：已知未决事项与风险（如 `deal_spec.from_them[].city_id` 仅接受当前视野已登记 `ENEMY_CITY`、`evaluate_diplomatic_deal` 询价 `applied` 语义的实机 Lua 侧同步核对留 LIVE 阶段、`ToolCallDTO` 与 `ReadOnlyToolResultDTO` 标识空白校验的跨包边界、既有 `data/runtime/` 权限受限目录与 S1 Windows 进程清理竞态的历史观察项）、特批闭环记录、S4-A / S4-B 复验要点与 S5 定稿回写清单（含本阶段稿标注的移除与上位模块总表更新）。

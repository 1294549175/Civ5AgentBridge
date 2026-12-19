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

## 5. 通道 A 查询、阻塞扫描、四态收尾与快照扩展

> 本章覆盖通道 A（`DeterministicGamePort`，由 `DeterministicGameAdapter` 实现并经 `GameAdapterBundle.game_port` 暴露）中除 `aclose`（见 §2.5.5）与写指令 `execute_command`（见第 6 章）之外的全部方法：`sync_turn_context`、`get_tactical_candidates`、`scan_turn_blockers`、`end_turn_and_wait_sync`，以及仅挂载于具体类的测试快照扩展 `save_turn_snapshot` / `load_turn_snapshot`。所有方法均在共享 `AdapterState.operation()` 操作锁内运行，与通道 B 只读调用、写指令共享同一会话、感知缓存、短码注册表与操作锁；本地参数与缓存前置违约抛 `ValueError`（零 MCP 下行），协议、传输与状态故障统一抛 `GameAdapterFaultError`。本章查询、阻塞扫描、收尾与快照故障的 `confirmation_sent` 均为 `False`（`end_turn` 的确认位规则见 §5.4 与 §6.4）。

### 5.1 `sync_turn_context(game_id_override=None)`

#### 5.1.1 精确签名与委托链

```python
async def sync_turn_context(self, game_id_override: str | None = None) -> TurnSyncContextDTO
```

- 委托链：`DeterministicGameAdapter.sync_turn_context` → `TacticalQueryOperations.sync_turn_context` → `AdapterState.synchronize(game_id_override)` → `PerceptionService.sync_turn_context(game_id_override)`（运行时具体类为 `_UpgradePerception`，位于 `layer2_state.py`）。外层在 `AdapterState.operation()` 共享锁内执行，内层再以 `PerceptionService._op_lock` 串行化。
- `game_id_override` 校验（`perception._game_id`，在任何 MCP 请求之前执行）：非 `None` 时先 `strip()`，结果须非空、全部为可打印字符（`isprintable()`）、不含任何空白字符，且不得以 `data:` 开头（大小写不敏感）；否则抛 `OrchestratorConfigError`（消息「局标识必须是非空且不含内部空白和控制字符的字符串」）。合法时以去首尾空白后的文本作为 `game_id`。
- `game_id_override is None` 时，从 `get_bridge_status` 回包的 `active_session_id` 取值并按同一规则校验；缺失或非法转为 `GameAdapterFaultError(code="PERCEPTION_INVALID", tool_name="get_bridge_status", confirmation_sent=False)`。
- 同步拉取的工具序列（`get_bridge_status(include_end_turn_status=True)` → `get_turn_overview` → `get_empire_intel(scope="ALL", include_details=False)` → `get_game_metadata` → `get_explored_map` 全量分页 → `get_city_states_overview` → `get_notifications`）、分页/净化规则、渲染落盘与失败原子性、`PERCEPTION_INVALID` 与增强工具降级语义已见 §4.2 与 §4.5；本节补充返回 DTO、缓存刷新与换局重置语义。

#### 5.1.2 返回 `TurnSyncContextDTO` 字段

`TurnSyncContextDTO`（`schemas/orchestrator.py`）在同步全部校验通过后一次构造返回；任何失败/取消都不发布。

| 字段 | 类型 | 默认值 | 约束与来源 |
| :--- | :--- | :--- | :--- |
| `game_id` | `str` | 必填 | 非空、去首尾空白后不含内部空白；来自合法 `game_id_override` 或桥接 `active_session_id` |
| `turn_number` | `int` | 必填 | 非负严格整数（拒绝 `bool`）；来自 `overview.turn_number`，并与 `get_game_metadata.current_turn` 一致 |
| `turn_seq` | `int` | 必填 | 非负严格整数（拒绝 `bool`）；仅采信显式披露值（`heartbeat.turn`/`turn_seq`/`active_player` 与 `turn_overview_auto_seq` 一致），缺失或冲突报 `PERCEPTION_INVALID` |
| `overview_image_ref` | `ImageRefDTO` | 必填 | 经注入 `MediaAssetStorePort.put_png` 落盘并复验 `game_id`/`turn_number`/`viewport` 一致的全景图引用；仅轻量引用，不含 PNG 字节或 Base64（§4.5.2） |
| `short_code_table_md` | `str` | `""` | 候选解析器 `format_index_markdown()` 生成的当前活跃短码 Markdown 索引表 |
| `short_codes` | `list[ShortCodeEntryDTO]` | `[]` | 候选解析器 `list_active_entries()` 产出的活跃短码条目（排序规则见 §4.1.1） |
| `scalar_digest` | `str` | `""` | `build_scalar_digest(...)` 标量摘要与 `picture.view_description` 动态视口说明以 `"\n\n"` 连接（空段过滤） |
| `survival_snapshot` | `list[UnitSurvivalSnapshotDTO]` | `[]` | `build_unit_survival_snapshot(overview, candidate)` 生成的我方存活单位快照 |

#### 5.1.3 同局缓存刷新与换局重置语义

1. **入场即遮蔽旧索引**：`AdapterState.synchronize` 在锁内先置 `_visible = False`，旧索引与短码解析立即对外屏蔽（`resolve_entity` 返回 `None`、`format_index_markdown` 返回 `""`）；`_UpgradePerception.sync_turn_context` 清空 `_published` 并新建本次 `_UpgradeEvidence`。
2. **同局刷新（`context.game_id` 等于当前注册表 `game_id`）**：同步在 `_fork()` 出的候选解析器深拷贝上执行 `resolver.update(game_id, turn_number, observations)`。同局时 `turn_number` 不得小于已记录回合（否则 `ValueError`，故障原子回滚）；`permanent` 短码映射完整保留（同局永久粘性，编号不回收、不复用，阵亡/退入迷雾实体旧号保留），`active` 表按当前可见观察重建；`_last_game_id` 与 `context.game_id` 相同则 `_branch` 不变；成功后原子提交缓存与解析器状态，`_turn` 更新为新的 `TurnIdentity(_branch, game_id, turn_number, turn_seq)`，`_visible = True` 重新发布。普通写/扫描失败等仅调用 `invalidate()` 后同局重同步继续沿用原注册表编号。
3. **换局重置（`context.game_id` 与 `_last_game_id` 不同，含显式 `game_id_override` 或桥接会话切换）**：`resolver.update` 以新 `_ResolverState(game_id, turn)` 从头建立状态——五类前缀各自从 `1` 重新计数，旧局永久短码、升级重定向、箭头与别名全部丢弃；`AdapterState.synchronize` 同时替换 `_branch = object()`，使此前排队中的旧局请求入场时被 `STALE_BRANCH` 拒绝；`_last_game_id` 更新为新局。
4. **失败/取消原子性**：同步期间任一异常或 `asyncio.CancelledError` 在释锁前执行 `invalidate(new_branch=True)`（撤销视野与缓存、清空 `_turn`、替换 `_branch`），候选解析器与缓存均不提交；`SYNC_MISMATCH`（同步结果 `game_id` 与解析器 `current_game_id` 不一致）同样按故障处理。
5. **升级核验历史**：`finish_sync(game_id, turn_number)` 仅在提交成功后执行，保留同局同回合的已核验升级记录并清除 `_pending`；原始概览/地块源证据仅由成功同步发布（见 §4.1.4 与 §6.1 的 `UPGRADE` 衔接）。

### 5.2 `get_tactical_candidates(unit_ref, *, target_coords=())`

#### 5.2.1 精确签名与返回 `UnitTacticalSnapshotDTO`

```python
async def get_tactical_candidates(
    self, unit_ref: str | int, *, target_coords: Sequence[tuple[int, int]] = ()
) -> UnitTacticalSnapshotDTO
```

| 字段 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `unit_ref` | `str \| int` | 必填 | 回显本次入参（已验证为非空无空白 `str` 或严格 `int`） |
| `resolved_unit_id` | `int` | 必填 | 经 `parse_entity_raw_id` 解析出的原生单位 ID（`get_unit_context_and_candidates` 与 `preview_unit_path` 共用） |
| `short_code` | `str` | `""` | 该单位当前短码（如 `U1`） |
| `unit_context_payload` | `dict[str, Any]` | `{}` | 严格核验后的 `UnitTacticalContextDTO.model_dump(mode="json")`，含单位、周边地块、完整合法候选与战损预测 |
| `path_previews` | `list[dict[str, Any]]` | `[]` | `preview_unit_path` 批量结果的逐项 `model_dump(mode="json")`；`target_coords` 为空时恒为 `[]` |
| `visible_enemy_count` | `int` | `0` | 周边 `VISIBLE` 地块中未阵亡（`enemy_killed` 为假）且 `hp > 0` 的敌军按 `(owner_id, enemy_id)` 去重计数 |

#### 5.2.2 处理流程与零下行前拒

全程在 `AdapterState.operation()` 锁内执行；关闭/故障实例在入场即抛 `GameAdapterFaultError(code="ADAPTER_UNAVAILABLE", retryable=False)`。顺序如下：

1. **`unit_ref` 前验**（`_validate_unit_ref`）：仅接受 `type(unit_ref) is int` 或 `type(unit_ref) is str` 且非空、不含任意空白字符；`bool`、`float`、`None`、空白串等立即抛 `ValueError`（零 MCP 下行）。
2. **`target_coords` 前验**（`validate_target_coords`，上限常量 `MAX_TACTICAL_PREVIEW_TARGETS = 16`）：拒绝非 `Sequence` 以及 `str`/`bytes`/`bytearray`/`Mapping`；声明长度 `> 16` 即拒；遍历时实时计数，超过 16 即拒（防自定义 `Sequence` 谎报 `__len__`）；每项必须为长度恰为 2 的原生 `tuple`（`type(item) is tuple`），两分量必须严格 `type(v) is int`（拒绝 `bool`、`float`、`int` 子类）；违规一律抛 `ValueError`（零 MCP 下行）。
3. **缓存与单位前置校验**：`state.require_cache()` 要求已同步且视野未失效（否则 `ValueError`「请先同步当前对局和回合」或「视野已失效，请先同步」）；以 `cache.overview.active_player_id` 为归属调用 `resolve_target(state, unit_ref, "UNIT", required_kind=OUR_UNIT, owner_id=owner_id)`，仅接受**当前视野内唯一的我方存活单位**（短码、旧语义串、M2 复合串或严格整数），敌军/迷雾/歧义/未知类型/归属不符均抛 `ValueError`；随后 `_ensure_unit_alive_in_cache` 复核 `cache.observations` 中该 `EntityKey(OUR_UNIT, owner_id, unit_id)` 恰好 1 条且 `hp` 非空且 `> 0`，`cache.overview.our_units` 中同号单位恰好 1 条且 `hp > 0`，否则 `ValueError`。以上全部在首次下行前完成。
4. **`get_unit_context_and_candidates`**：单次调用 `{"unit_id": unit_id}`，`expected_model=UnitTacticalContextDTO`。`_validate_unit_context_outcome` 要求回包为 `McpToolCallOutcome`、`kind is OK`、工具名精确一致、模型精确为 `UnitTacticalContextDTO`、`raw_payload` 为原生 `dict`；经显式迭代栈纯 JSON 校验（深度上限 128）后，原始字典须显式含 `unit`、`surrounding_tiles`、`candidate_actions`；`strict=True` 重建结果须与 `reply.model` 相等；`unit.unit_id` 须等于请求 `unit_id`、`unit.hp > 0`；任何 `visibility != "VISIBLE"` 的周边地块均不得携带 `enemy_unit` 或 `friendly_unit_id`（战争迷雾红线）。违规抛脱敏的 `GameAdapterFaultError`（`confirmation_sent=False`、`retryable=False`）。
5. **`visible_enemy_count`**：按第 5.2.1 节口径从严格核验后的周边地块统计；仅作计数输入，不替上层决策。
6. **可选批量路径预演**：仅当 `target_coords` 非空（1..16）时，做**一次** `preview_unit_path` 调用，参数 `{"unit_id": unit_id, "targets": [{"target_x": x, "target_y": y}, ...]}`，`expected_model=PreviewUnitPathResultDTO`。`_validate_path_preview_outcome` 要求工具名/模型/原始 `dict` 精确一致、纯 JSON、原始字典显式含 `unit_id` 与 `results`（`results` 为原生 `list`）、`strict=True` 重建与模型相等、`unit_id` 一致、原始与模型结果数量均等于请求数量、逐下标坐标 `(target_x, target_y)` 与请求顺序逐一相等、每个原始条目为含 `target_x`/`target_y`/`destination_visibility`/`reachability` 的 `dict`。`path_previews` 逐项转 JSON 字典，**保序、保重复**，未知或不可达目标不估造缺失字段。
7. **返回**：构造 `UnitTacticalSnapshotDTO`，所有载荷来自严格核验后的模型 JSON 转储，与内部状态隔离。

#### 5.2.3 目标坐标边界与协议故障码

| `target_coords` 情形 | 行为 |
| :--- | :--- |
| 空序列（0 目标，默认 `()`） | 只调用 `get_unit_context_and_candidates`；**零 `preview_unit_path` 下行**；`path_previews == []` |
| 1..16 个合法二元严格整数 `tuple` | `get_unit_context_and_candidates` 之后**一次** `preview_unit_path` 批量调用；返回顺序与重复目标原样保留，逐下标核对坐标与数量 |
| 17 项及以上（含谎报 `__len__` 的序列） | 发令前 `ValueError`，零 MCP 下行 |
| 非序列、`str`/`bytes`/`bytearray`/`Mapping`、元素非二元 `tuple`、分量含 `bool`/`float`/非 `int` | 发令前 `ValueError`，零 MCP 下行 |

| 工具 | 故障码（均 `GameAdapterFaultError`，`confirmation_sent=False`、`retryable=False`） |
| :--- | :--- |
| `get_unit_context_and_candidates` | `TACTICAL_CONTEXT_INVALID`、`TACTICAL_CONTEXT_NON_JSON_PAYLOAD`、`TACTICAL_CONTEXT_STRICT_FAILED`、`TACTICAL_CONTEXT_MISMATCH`、`TACTICAL_UNIT_ID_MISMATCH`、`TACTICAL_UNIT_DEAD`、`TACTICAL_FOG_UNIT_LEAK` |
| `preview_unit_path` | `PATH_PREVIEW_INVALID`、`PATH_PREVIEW_NON_JSON_PAYLOAD`、`PATH_PREVIEW_STRICT_FAILED`、`PATH_PREVIEW_MISMATCH`、`PATH_PREVIEW_UNIT_MISMATCH`、`PATH_PREVIEW_COUNT_MISMATCH`、`PATH_PREVIEW_ITEM_INCOMPLETE`、`PATH_PREVIEW_COORD_MISMATCH` |

> 所有协议故障的 `message` 与 `details` 均以会话凭据清单（`collect_state_secrets`）脱敏；消息只保留固定诊断与位置/编号等安全标量，不回显原始回包。

### 5.3 `scan_turn_blockers()`

#### 5.3.1 精确签名、只读调用序列与判定

```python
async def scan_turn_blockers(self) -> list[TurnBlockerSummaryDTO]
```

`BlockerScanOperations.scan_turn_blockers` 在 `AdapterState.operation()` 锁内执行**严格零写**扫描，不要求感知缓存有效（同步前、写后失效或收尾重扫均可调用；关闭/故障实例抛 `ADAPTER_UNAVAILABLE`）：

1. **回合阻塞证据**：调用 `get_bridge_status(include_end_turn_status=True)`（期望 `BridgeStatusDTO`），以 `fault_prefix="BRIDGE_STATUS"` 做严格回包核验（`BRIDGE_STATUS_INVALID` / `BRIDGE_STATUS_NON_JSON_PAYLOAD` / `BRIDGE_STATUS_STRICT_FAILED` / `BRIDGE_STATUS_MISMATCH`）。若非空 `end_turn_status` 原始载荷不是 `dict`、缺少 `is_turn_active`/`can_end_turn_now`/`blocking_type_name`、或类型非严格布尔/布尔/字符串，分别报 `END_TURN_STATUS_INVALID` / `END_TURN_STATUS_INCOMPLETE` / `END_TURN_STATUS_TYPE_INVALID`。
2. **必要时单次补查概览**：`_needs_end_turn_fallback(status)` 为真（`end_turn_status` 缺失；`is_turn_active is not True`；`blocking_type_name` 为空/含空白/非 `str`；`can_end_turn_now is False` 却 `blocking_type_name == "NO_BLOCKING"`；`can_end_turn_now is True` 却名称非 `"NO_BLOCKING"` 或仍带 `blocking_unit_id`/`blocking_city_id`）时，**至多一次**调用 `get_turn_overview`（期望 `TurnOverviewDTO`，`fault_prefix="TURN_OVERVIEW"`）读取其 `end_turn_status`。补查后仍缺失报 `END_TURN_STATUS_MISSING`；仍处于非活动/未决/矛盾态报 `END_TURN_STATUS_UNRESOLVED`（`details` 仅含安全标量 `is_turn_active`/`can_end_turn_now`/`blocking_type_name`）。若最终 `end_turn_status` 仍为 `None` 同样报 `END_TURN_STATUS_MISSING`。
3. **实体编号核验**：`blocking_unit_id` 与 `blocking_city_id` 同时非空报 `BLOCKER_ENTITY_CONFLICT`；非空者必须为非负严格整数（拒绝 `bool`/负数/子类）否则 `BLOCKER_INVALID_ENTITY_ID`。
4. **待决占领弹窗**：调用 `get_pending_city_capture`（期望 `PendingCityCaptureDTO`，`fault_prefix="PENDING_CAPTURE"`），原始载荷须显式含严格布尔 `has_pending_capture`（否则 `PENDING_CAPTURE_INCOMPLETE`）；`city_id` 非空时须为非负严格整数；若 `stale is True` 则**原样至多重查一次**，二次仍 `stale is True` 报 `PENDING_CAPTURE_STALE`。
5. **汇总构造与去重**：分别经 `build_end_turn_blocker` 与 `build_pending_capture_blocker` 构造 0~1 条回合阻塞与 0~1 条待决占领，经 `deduplicate_blockers` 按 `(blocker_type, type(entity_ref), entity_ref)` 保序去重后返回，结果至多 2 条且顺序固定为「回合阻塞在前，待决占领在后」。

全部扫描故障（`BRIDGE_STATUS_*`、`TURN_OVERVIEW_*`、`END_TURN_STATUS_*`、`PENDING_CAPTURE_*`、`BLOCKER_*`、`ADAPTER_UNAVAILABLE`、`STALE_BRANCH` 及 MCP 传输/协议故障）均为 `GameAdapterFaultError`，只读故障 `confirmation_sent=False`、`retryable=False`，消息与详情按会话凭据脱敏。

#### 5.3.2 24 类 `ENDTURN_BLOCKING_*` 上提映射与 `PENDING_CITY_CAPTURE`（共 25 项）

下表 1–24 项与 `mod/Lua/CAB_Collector_Core.lua` 的 `ENDTURN_BLOCKING_ENUM_NAMES` 及 `layer2_blockers.ENDTURN_BLOCKING_ESCALATION_MAP` 100% 一致（顺序按 Lua 样本清单）；第 25 项为 `PENDING_CITY_CAPTURE_BLOCKER_TYPE = "PENDING_CITY_CAPTURE"`，不属于 24 类 Lua 枚举，由待决占领独立追加。`requires_human_or_tier1` 仅为**路由建议**，不代行决策。

| 序 | blocker_type | requires_human_or_tier1 | 归类 |
| :---: | :--- | :---: | :--- |
| 1 | `ENDTURN_BLOCKING_UNITS` | false | 常规战术（交给 Tier 2/Tier 3 处理） |
| 2 | `ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS` | false | 常规战术（交给 Tier 2/Tier 3 处理） |
| 3 | `ENDTURN_BLOCKING_UNIT_PROMOTION` | true | 需上提 Tier 1 / 人类 |
| 4 | `ENDTURN_BLOCKING_STACKED_UNITS` | false | 常规战术（交给 Tier 2/Tier 3 处理） |
| 5 | `ENDTURN_BLOCKING_RESEARCH` | true | 需上提 Tier 1 / 人类 |
| 6 | `ENDTURN_BLOCKING_FREE_TECH` | true | 需上提 Tier 1 / 人类 |
| 7 | `ENDTURN_BLOCKING_PRODUCTION` | true | 需上提 Tier 1 / 人类 |
| 8 | `ENDTURN_BLOCKING_POLICY` | true | 需上提 Tier 1 / 人类 |
| 9 | `ENDTURN_BLOCKING_FREE_POLICY` | true | 需上提 Tier 1 / 人类 |
| 10 | `ENDTURN_BLOCKING_DIPLO_VOTE` | true | 需上提 Tier 1 / 人类 |
| 11 | `ENDTURN_BLOCKING_MINOR_QUEST` | true | 需上提 Tier 1 / 人类 |
| 12 | `ENDTURN_BLOCKING_CITY_RANGE_ATTACK` | false | 常规战术（交给 Tier 2/Tier 3 处理） |
| 13 | `ENDTURN_BLOCKING_FOUND_PANTHEON` | true | 需上提 Tier 1 / 人类 |
| 14 | `ENDTURN_BLOCKING_FOUND_RELIGION` | true | 需上提 Tier 1 / 人类 |
| 15 | `ENDTURN_BLOCKING_ENHANCE_RELIGION` | true | 需上提 Tier 1 / 人类 |
| 16 | `ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF` | true | 需上提 Tier 1 / 人类 |
| 17 | `ENDTURN_BLOCKING_FAITH_GREAT_PERSON` | true | 需上提 Tier 1 / 人类 |
| 18 | `ENDTURN_BLOCKING_STEAL_TECH` | true | 需上提 Tier 1 / 人类 |
| 19 | `ENDTURN_BLOCKING_MAYA_LONG_COUNT` | true | 需上提 Tier 1 / 人类 |
| 20 | `ENDTURN_BLOCKING_FREE_ITEMS` | true | 需上提 Tier 1 / 人类 |
| 21 | `ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS` | true | 需上提 Tier 1 / 人类 |
| 22 | `ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES` | true | 需上提 Tier 1 / 人类 |
| 23 | `ENDTURN_BLOCKING_CHOOSE_ARCHAEOLOGY` | true | 需上提 Tier 1 / 人类 |
| 24 | `ENDTURN_BLOCKING_CHOOSE_IDEOLOGY` | true | 需上提 Tier 1 / 人类 |
| 25 | `PENDING_CITY_CAPTURE` | true | 占领决策（待决攻城占领弹窗，独立追加） |

统计与语义：

- **4 项常规战术 `false`**：`ENDTURN_BLOCKING_UNITS`、`ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS`、`ENDTURN_BLOCKING_STACKED_UNITS`、`ENDTURN_BLOCKING_CITY_RANGE_ATTACK`；**20 项回合阻塞 `true` + `PENDING_CITY_CAPTURE` `true`（合计 21 项需上提）**。未知非空无空白阻塞名称原样保留并保守上提（`requires_human_or_tier1=True`）。
- **每次只报当前一类**：M2 每次扫描仅返回当前生效的一类回合阻塞枚举（`NO_BLOCKING` 表示无回合阻塞），不假造并发全集；上层清除当前阻塞后应重新调用 `scan_turn_blockers()` 获取下一类，直到返回空列表或仅剩待决占领。
- **待决占领可并行存在与去重**：`has_pending_capture is True` 且 `stale is not True` 时独立追加 `PENDING_CITY_CAPTURE`，可与当前回合阻塞并存；两者同类同实体时由 `deduplicate_blockers` 保留首条。`stale` 经一次重查仍为真报 `PENDING_CAPTURE_STALE`。
- **空列表条件**：仅当 `blocking_type_name == "NO_BLOCKING"`（`NO_BLOCKING_NAME`）且状态自洽（`can_end_turn_now is True`、无残留实体编号）且无有效待决占领时返回 `[]`。
- **`entity_ref` 映射**（`resolve_blocker_entity_ref`）：单位/城市编号须为非负严格整数；缓存有效时优先按 `OUR_UNIT`/`OUR_CITY` 归属当前活跃玩家解析为短码（裸整数未命中时以 `"{active_player_id}:{raw_id}"` 复合串定向查找）；未同步、缓存失效或未命中唯一我方短码时回落原生整数 `int`；缺失为 `None`；`unit_id` 与 `city_id` 同时给出或同号冲突报故障。
- **`description`**：优先取 `notification_summary.strip()`；否则为固定中文说明（含 `blocker_type` 及可用 `entity_ref`）；待决占领汇总城市名与可用处置选项（`available_decisions` 或 `can_annex`/`can_puppet`/`can_raze`/`can_liberate` 标志），缺省说明等待决策处置。
- **零自动清障**：扫描只调用 `get_bridge_status`、`get_turn_overview`（至多一次）与 `get_pending_city_capture`（`stale` 时至多一次重查），绝不调用任何写工具或自动选择处置。

### 5.4 `end_turn_and_wait_sync(after_turn_seq, *, auto_skip_ready_units=True, wait_timeout_sec=60.0)`

#### 5.4.1 精确签名与参数前置校验

```python
async def end_turn_and_wait_sync(
    self,
    after_turn_seq: int | None,
    *,
    auto_skip_ready_units: bool = True,
    wait_timeout_sec: float = 60.0,
) -> TailSyncOutcomeDTO
```

`TailSyncOperations.end_turn_and_wait_sync` 在获取操作锁**之前**调用 `validate_tail_arguments` 校验并规范化参数（非法抛 `ValueError`，零 MCP、零等待）：

| 参数 | 合法取值 | 违规 |
| :--- | :--- | :--- |
| `after_turn_seq` | `None`，或严格 `type(v) is int` 且 `>= 0`（拒绝 `bool`/`float`/`str`） | `ValueError`「after_turn_seq 必须为非负整数或 None」 |
| `auto_skip_ready_units` | 严格 `type(v) is bool` | `ValueError`「auto_skip_ready_units 必须为布尔值」 |
| `wait_timeout_sec` | `int` 或 `float`（拒绝 `bool`），`> 0`、可转为有限浮点 | `ValueError`「wait_timeout_sec 必须为正有限数值/超出有限浮点数范围」 |

#### 5.4.2 入场身份、基线读取与 `end_turn` 提交

1. **入场身份快照**：调用方在等锁前记录 `_entry_turn()`（当前 `state._turn`；若 `_turn` 已因 `READY` 清空且同分支存在 `READY` 记录则取该记录回合身份）。入锁后在 `_run_in_operation` 依次裁决：
   - 若存在与 `entry_turn` 相同、`phase == "READY"` 的记录且 `after_turn_seq` 为 `None` 或等于其 `baseline`，直接返回该 `READY` 结果的深拷贝（不产生任何下行）；
   - 否则若 `entry_turn != state._turn`，抛 `GameAdapterFaultError(code="STALE_TAIL_TURN", tool_name="end_turn", retryable=False)`（排队期间回合已被替换/推进/失效，零下行）；
   - 否则执行共享内核隔离守卫 `_assert_not_isolated`：共享 `WriteConfirmationKernel` 存在任何未决写时抛 `UNRESOLVED_WRITE_ISOLATED`（若本收尾记录处于 `BLOCKED`/`WAITING` 且已发过确认，则故障保留 `confirmation_sent=True`）；
   - `state.require_turn()` 要求已同步回合（未同步抛 `ValueError`「请先同步当前对局和回合」）。
2. **记录分派**：`_TailRecord(turn, baseline, phase, confirmation_sent, outcome)` 仅在 `record.turn == entry_turn` 时有效，分三路：
   - `phase == "WAITING"`：校验 `after_turn_seq` 与 `record.baseline`（不符抛 `TAIL_BASELINE_MISMATCH`，保留 `record.confirmation_sent`），通过后进入 `_wait_in_operation` **续等**（绝不再发 `end_turn`）；
   - `phase == "BLOCKED"`：先重扫阻塞（`scan_blockers_in_operation(confirmation_sent=record.confirmation_sent)`，严格沿用 §5.3 同一口径）；若仍存在阻塞，立即再发布 `BLOCKED_NOT_ENDED`（零 `end_turn` 下行）；若已清障，则重读可信基线并校验当前序号与 `record.baseline` 及请求序号均一致（期间读故障保留原确认位），通过后才允许新的提交；
   - 无记录（新提交）：读取可信基线 `read_baseline_in_operation(turn)`。
3. **可信基线**：`get_bridge_status({"include_end_turn_status": True})`（要求原始载荷显式含 `turn_overview_auto_seq` 并严格核验），取 `bridge.turn_overview_auto_seq`。显式 `after_turn_seq` 必须等于该可信基线，否则抛 `TAIL_BASELINE_MISMATCH`（`retryable=False`、`confirmation_sent=False`），**零 `end_turn` 下行**；显式旧序号不得结束新回合。
4. **`end_turn` 提交**：以 `{"auto_skip_ready_units": auto_skip_ready_units}` 调用共享 `WriteConfirmationKernel.execute_in_operation(WriteDispatchRequest(tool_name="end_turn", expected_model=EndTurnResultDTO, evaluator=build_end_turn_evaluator(turn), allow_post_confirm_controlled_result=True))`——沿用 §6.3 的两步确认令牌自动核销闭环（首次不带令牌、`CONFIRM_REQUIRED` 且令牌合法时原工具原参数仅附令牌调用一次、`confirmation_sent` 按阶段精确置位），且 `allow_post_confirm_controlled_result=True` 仅对 `end_turn` 放行「二次确认后受控 `BLOCKED` 未提交结果」，由本方法按四态处理而非按未决故障隔离。
5. **`end_turn` 回包评估**（`build_end_turn_evaluator`）：原始字典须显式含 `turn_ended`、`status`、`ended_turn_number`、`auto_skipped_unit_ids`；`auto_skipped_unit_ids` 元素须为非负严格整数；`ended_turn_number == turn.turn_number`。
   - `turn_ended is True` 且 `status == "WAITING_NEXT_TURN"` 且无阻塞证据（`blocking_info` 为空，或原始 `can_end_turn` 为真且 `can_end_turn_now` 为真、`blocking_type_name == "NO_BLOCKING"`、`blocking_type_id < 0`、无单位/城市 ID、无 `notification_summary`）→ `COMMITTED`；
   - `turn_ended is False` 且 `status == "BLOCKED"` → 受控零副作用拒绝（`END_TURN_BLOCKED`，`invalidate_cache=bool(auto_skipped_unit_ids)`）；
   - 其余缺项/矛盾/非法载荷 → `AMBIGUOUS_FAULT`（`END_TURN_PAYLOAD_INVALID`），由内核按未决写故障抛出（保留真实 `confirmation_sent`）。
6. **提交后状态登记**：
   - `COMMITTED`：**先**登记 `_TailRecord(turn, baseline, "WAITING", sent)`，执行 `state.invalidate()`（仅撤销视野缓存，保留 `_turn` 与 `_branch`），再进入等待——任何等待异常或取消都不能让下一次调用重发 `end_turn`；
   - 受控 `BLOCKED`（`turn_ended is False`）：登记 `_TailRecord(turn, baseline, "BLOCKED", sent)`，执行 `state.invalidate()`，调用 `merge_blockers_in_operation(receipt, confirmation_sent=sent)` 校验 `BLOCKED` 回执（`turn_ended is False`、`status == "BLOCKED"`、`ended_turn_number` 非负 int、`auto_skipped_unit_ids` 非负 int 列表、`blocking_info` 自洽；不符报 `END_TURN_RECEIPT_INVALID`）并保序合并回执阻塞与 §5.3 重扫结果（去重后仍为空报 `END_TURN_BLOCKERS_MISSING`），发布 `BLOCKED_NOT_ENDED`（零等待）；
   - 其他非提交结果：按 `execution.verdict.error_code`（缺省 `END_TURN_REJECTED`）抛 `GameAdapterFaultError(tool_name="end_turn", confirmation_sent=sent, retryable=False)`。

#### 5.4.3 总预算等待循环与外交弹窗补读

`_wait_in_operation(record, timeout)` 以本次 `wait_timeout_sec` 为**总预算**（`deadline = monotonic() + timeout`）：

1. 循环条件 `remaining > 0`：调用 `wait_once_in_operation(baseline, timeout_sec=remaining, confirmation_sent=sent)`，下发 `wait_for_next_turn` 参数 `{"after_turn_seq": record.baseline, "interrupt_on_diplo_prompt": True, "timeout_sec": float(remaining)}`（**始终使用原提交基线**与强制 `interrupt_on_diplo_prompt=True`；每片 `timeout_sec` 取当前剩余预算）。传输调用超时取 `max(business_timeout + 2.0, nextafter(business_timeout, +inf))`（为传输返回与外交中断预留 ≥2 秒余量，须有限）。回包严格校验原始必含 `synced`、`interrupted_by_diplo_prompt`、`turn_seq`、`runtime_mode`，若含 `overview` 须显式含 `turn_number`；纯 JSON 严格重建并与模型规范化比对；非法报 `TAIL_READ_PAYLOAD_INVALID`。
2. **结果分类**（`classify_wait_result`，非法组合抛 `WAIT_NEXT_TURN_PAYLOAD_INVALID` 且保留 `confirmation_sent`）：要求 `baseline` 非负整数且 `turn_seq >= baseline`（序号倒退非法）。
   - `interrupted_by_diplo_prompt is True` 且 `synced is False` → `DIPLO_PROMPT_INTERRUPTED`；
   - `interrupted_by_diplo_prompt is False` 时，若原始回包含 `pending_diplo_prompt`，须为 `dict` 或 `None`，且 `has_pending_prompt` 须为布尔假（为真与未中断矛盾）；随后 `synced is True`、`turn_seq > baseline`、`overview` 非空且 `overview.turn_number > 提交回合号` → `NEXT_TURN_READY`；
   - `synced is False`、`turn_seq == baseline` 且（`overview` 缺省或 `overview.turn_number == 提交回合号`）→ 合法心跳未推进（`None`），计算 `remaining = deadline - monotonic()`，若仍 `> 0` 则 `sleep(min(0.05, remaining))`（默认心跳轮询间隔 0.05 秒）后继续循环。
   - 其余组合（`synced`/`interrupted` 矛盾、`turn_seq` 跳跃但无概览或回合号未推进、`turn_seq` 倒退等）一律抛 `WAIT_NEXT_TURN_PAYLOAD_INVALID`。
3. **外交中断补读**（`DIPLO_PROMPT_INTERRUPTED`）：必调用 `get_pending_diplo_prompt` 一次（原始必含 `has_pending_prompt` 与 `prompt`），经 `build_diplo_prompt_context` 核对并构造 `DiploPromptContextDTO`：
   - 校验 `has_pending_prompt is True`、`prompt` 非空、`prompt.from_player` 非负严格整数、`prompt.diplo_ui_state_name` 非空且不含空白；
   - 若等待回包内嵌 `pending_diplo_prompt`，两份回包均须严格校验，显式状态字段（`turn`、`active_player`、`in_leader_view`）双方均给出时必须相等，且事件指纹规范化 JSON 必须一致（`_prompt_event`：`from_player`、`diplo_ui_state_name`、`diplo_ui_state`、`context_tag`、`message`、`anim_action`、`data1`、`received_turn`、可读报价 `scratch_deal_now`（剔除 `available`/`read_error`，仅 `available` 且未 `read_error` 时纳入）与 `available_responses` 全量字段）；任一缺失/不一致/非法报 `DIPLO_PROMPT_PAYLOAD_INVALID`；
   - **稳定 `prompt_id`**：对脱敏后的身份字典 `{"game_id", "turn_number", "turn_seq", **event}` 做 `sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False` 规范化 JSON 并取 SHA-256 十六进制摘要。同一局同回合同来访者同事件内容得到相同 `prompt_id`，不同弹窗事件得到不同 `prompt_id`；不包含等待耗时、界面轮询状态或未读报价错误等易变噪声；
   - 字段映射：`from_player_ref=prompt.from_player`；`prompt_type` 为脱敏后的 `diplo_ui_state_name`；`offer_summary` 由 `message` 与 `scratch_deal_now.items` 摘要拼接并整体脱敏（空则「AI 外交弹窗」）；`available_responses` 为各回应 `response.action` 列表（合法动作必须原样保留）；`raw_detail` 为保留 `prompt` 非模型键与完整补读源载荷的递归脱敏字典；`DiploPromptContextDTO` 约束 `prompt_id`/`prompt_type` 非空无内部空白、`from_player_ref` 合法实体引用。脱敏若改动合法动作、引入占位符或破坏已验证字段结构，报 `DIPLO_PROMPT_REDACTION_CONFLICT`（保留 `confirmation_sent`）。
4. **预算耗尽**：循环结束（`remaining <= 0`）且未得其他结局时，发布 `WAIT_HEARTBEAT_TIMEOUT`（记录保持 `WAITING`）。

#### 5.4.4 四态收敛表（`TailSyncStatusEnum` / `TailSyncOutcomeDTO`）

`TailSyncOutcomeDTO` 字段：`status: TailSyncStatusEnum`（必填）、`new_turn_number: int | None = None`（`>= 0`，拒 `bool`）、`new_turn_seq: int | None = None`（`>= 0`，拒 `bool`）、`diplo_prompt: DiploPromptContextDTO | None = None`、`remaining_blockers: list[TurnBlockerSummaryDTO] = []`、`message: str = ""`；模型校验器强制 `status == DIPLO_PROMPT_INTERRUPTED` 时 `diplo_prompt` 非空。每次发布均返回与内部记录隔离的深拷贝。

| 序 | `TailSyncStatusEnum` | 证据条件 | `TailSyncOutcomeDTO` 载荷与后续 |
| :---: | :--- | :--- | :--- |
| 1 | `NEXT_TURN_READY` | 等待回包严格核验：`synced=True`、`interrupted_by_diplo_prompt=False`、`turn_seq > 原基线`、`overview` 非空且 `overview.turn_number > 提交时回合号`，且无挂起弹窗矛盾 | `new_turn_number=overview.turn_number`、`new_turn_seq=dto.turn_seq`、`diplo_prompt=None`、`remaining_blockers=[]`、`message="下一回合已就绪"`；记录转 `READY` 并保存结果；执行 `invalidate(turn_advanced=True)` 撤销旧缓存与收尾资格（保留同局短码注册表）；同基线或 `None` 重复调用返回深拷贝；新回合读写前须重新 `sync_turn_context` |
| 2 | `DIPLO_PROMPT_INTERRUPTED` | 等待回包严格核验：`synced=False` 且 `interrupted_by_diplo_prompt=True` | 必补读 `get_pending_diplo_prompt` 一次并按 §5.4.3 生成 `diplo_prompt`（含稳定非空 `prompt_id`、`from_player_ref`、`prompt_type`、`offer_summary`、`available_responses`、`raw_detail`）；`new_turn_number=None`、`new_turn_seq=None`、`remaining_blockers=[]`、`message="等待因外交弹窗中断"`；记录保持 `WAITING`；由上层经通道 A `respond_to_diplo_prompt` 应答后以原基线或 `None` 重入仅续等，不二次 `end_turn`、不代答 |
| 3 | `BLOCKED_NOT_ENDED` | `end_turn` 回包明确 `turn_ended=False` 且 `status="BLOCKED"`（受控未提交），回执阻塞与重扫合并去重后非空 | `remaining_blockers` 非空（保序去重）、`diplo_prompt=None`、`new_turn_number=None`、`new_turn_seq=None`、`message="当前回合尚有阻塞，清障后可重新提交"`；记录转 `BLOCKED`；**零等待**；清障前重入只重扫并继续返回 `BLOCKED_NOT_ENDED`；清障后重入须重读基线核实一致，方可提交新一次 `end_turn` |
| 4 | `WAIT_HEARTBEAT_TIMEOUT` | 合法未推进心跳：`synced=False`、`interrupted_by_diplo_prompt=False`、`turn_seq == 原基线`、`overview` 缺省或 `overview.turn_number == 提交回合号`，且本次 `wait_timeout_sec` 总预算耗尽 | `new_turn_number=None`、`new_turn_seq=None`、`diplo_prompt=None`、`remaining_blockers=[]`、`message="本次等待预算已耗尽，可继续等待"`；记录保持 `WAITING`；以原基线或 `None` 重入开启新的预算继续等待，绝不重发 `end_turn`；该状态为合法业务结果而非故障 |

**故障通道（非四态）**：`BridgeTimeoutError`、`RPC_TIMEOUT`、传输超时（`MCP_CALL_TIMEOUT`）、`TAIL_READ_FAILED`、`TAIL_READ_NOT_OK`、`TAIL_READ_PAYLOAD_INVALID`、`WAIT_NEXT_TURN_PAYLOAD_INVALID`、`DIPLO_PROMPT_PAYLOAD_INVALID`、`DIPLO_PROMPT_REDACTION_CONFLICT`、`END_TURN_PAYLOAD_INVALID`、`END_TURN_RECEIPT_INVALID`、`END_TURN_BLOCKERS_MISSING`、`END_TURN_REJECTED`、`TAIL_BASELINE_MISMATCH`、`STALE_TAIL_TURN`、`STALE_BRANCH`、`UNRESOLVED_WRITE_ISOLATED`、`ADAPTER_UNAVAILABLE` 等均抛 `GameAdapterFaultError` 并保留本次收尾真实 `confirmation_sent`（桥接异常声明的 `code` 与 `details` 经统一脱敏透传）。`NextTurnSyncResultDTO` **没有 `timed_out` 字段**，真实桥接/传输超时不得伪造成业务心跳超时，必须走故障通道。

#### 5.4.5 重入、续等、并发与旧基线防重发语义

- **并发重复调用与结果复用**：同一回合身份下并发或排队的重复调用只由首个入锁调用提交一次 `end_turn`；其余调用在锁内按入场时捕获的 `TurnIdentity` 命中 `READY` 记录返回各自独立的深拷贝（即使其后有同步已推进 `_turn` 亦然）；请求序号与 `READY` 基线不匹配则拒绝（故障），不重发写。
- **过期排队请求零下行**：等锁期间若发生读档、换分支或同步推进/换局，排队请求入场时 `entry_turn != state._turn` 报 `STALE_TAIL_TURN`；若在锁入口即因分支切换被拒（`STALE_BRANCH`）且不存在匹配的 `READY` 记录则原样抛出。读档后即便局名、回合号、序号数值相同，`TurnIdentity.branch` 不同也不复用旧分支的 `READY`。
- **续等不重发**：`WAITING` 记录下外交弹窗中断（可多次不同弹窗，各自生成不同 `prompt_id`）、心跳预算耗尽、等待阶段合法故障或取消之后，以原基线或 `None` 重入都只续等/继续等待，直至 `NEXT_TURN_READY`；任何时刻 `WAITING` 阶段都不再调用 `end_turn`。取消（`asyncio.CancelledError`）向上传播且记录保持 `WAITING`、内核不隔离，可继续续等。
- **清障后重提**：`BLOCKED` 状态下重扫仍有阻塞则持续返回 `BLOCKED_NOT_ENDED`；清障核实后基线若已漂移（例如可信序号前进）则以原确认位报 `TAIL_BASELINE_MISMATCH` 并拒绝提交；一致时才允许新一次 `end_turn`。
- **未决写共享隔离**：E4 `execute_command` 与 E5 `end_turn` 共用同一 `WriteConfirmationKernel` 未决台账——任一通道产生未决写后，另一通道入口的隔离守卫均以 `UNRESOLVED_WRITE_ISOLATED` 拒绝（E5 已提交处于 `WAITING`/`BLOCKED` 且带确认的记录在隔离故障中保留 `confirmation_sent=True`）；`end_turn` 首发/二发/后处理故障的确认位二分与未决隔离规则完全沿用 §6.4，零自动重放，须上层只读对账并由外层显式重建。
- **等待/补读故障后记录不丢**：等待或弹窗补读的传输/载荷故障虽抛出 `GameAdapterFaultError`，但不覆盖 `WAITING` 记录；下次以原基线或 `None` 重入从 `WAITING` 继续，确认位沿用记录上实际发送值，续等期间任何读故障也保留该确认位。

### 5.5 通道 A 具体类测试快照扩展 `save_turn_snapshot` / `load_turn_snapshot`

#### 5.5.1 挂载位置与端口边界

- 两个方法**仅**定义于具体类 `DeterministicGameAdapter`（`layer2_adapter.py:184`、`:188`），委托 `SnapshotOperations(state)`；**不修改** `ports.py` 的 `DeterministicGamePort` Protocol，不进入 `GameAdapterBundle` 新增字段，也不经通道 B 暴露，路径仅用于通道 A 测试。
- 均使用共享 `AdapterState.operation()` 操作锁，与同步、写确认、收尾、只读调用串行不交错；关闭/故障实例入场即抛 `GameAdapterFaultError(code="ADAPTER_UNAVAILABLE", retryable=False, confirmation_sent=False)`，零 MCP 下行。

#### 5.5.2 `save_turn_snapshot(tag) -> str`

1. 锁内校验 `tag`：必须为 `str` 且 `tag.strip()` 非空，否则发令前抛 `ValueError`（「tag 必须是非空字符串」），零 MCP、不改变任何状态。
2. 以 `{"tag": tag}`（原样回传入参）单次调用 M2 同名工具 `save_turn_snapshot`，`allow_scalar_str=True` 解包标量字符串路径。
3. 仅当回包 `kind is OK`、`tool_name == "save_turn_snapshot"`、`raw_payload` 为非空白 `str` 时返回该路径原文；否则抛 `GameAdapterFaultError(code="SNAPSHOT_SAVE_FAILED", message="快照保存未返回有效路径", tool_name="save_turn_snapshot", retryable=False)`（`confirmation_sent=False`）。
4. 保存不改变当前对局态与感知缓存；路径只做原样透传回显，不访问客户端文件系统；符号链接与允许根目录由 M2 服务端校验。

#### 5.5.3 `load_turn_snapshot(snapshot_path) -> LoadSnapshotResultDTO`

1. **参数前拒**：锁内校验 `snapshot_path` 必须为 `str` 且 `snapshot_path.strip()` 非空，否则发令前抛 `ValueError`（「snapshot_path 必须是非空路径」），此时尚未失效任何缓存或分支。
2. **发出前隔离旧代次**：校验通过后立即执行 `state.invalidate(turn_advanced=True)`——遮蔽旧索引（`_visible=False`）、清空 `_turn`、递增感知代次并清空缓存，但保留短码注册表；操作锁保证读档与其他复合操作线性化、不交错。整个方法仅在 `try` 中发起**一次** `load_turn_snapshot` 调用（参数 `{"snapshot_path": snapshot_path}`，期望 `LoadSnapshotResultDTO`），绝不重发。
3. **原始回包核验**（`_checked_load`）：回包须为 `McpToolCallOutcome` 且 `kind is OK`、工具名一致；原始载荷必须为 `dict` 且 `model` 为 `LoadSnapshotResultDTO`；`raw["loaded"] is True`、`raw["runtime_mode"] == "MOCK"`、`raw["overview"]` 为 `dict` 且显式含 `turn_number`/`active_player_id`/`player_civ`；`LoadSnapshotResultDTO.model_validate(raw, strict=True)` 成功且与 `reply.model` 相等；`overview.active_player_id >= 0` 且 `overview.player_civ.strip()` 非空；回显 `snapshot_path` 经词法核对与请求匹配（见第 4 点）。任一项不满足抛 `GameAdapterFaultError(code="SNAPSHOT_LOAD_FAILED", message="未证实已加载有效 MOCK 快照", tool_name="load_turn_snapshot", retryable=False)`（`confirmation_sent=False`）。
4. **快照路径词法核对**（`_matches_path`，不访问客户端文件系统；符号链接与允许根目录由 M2 服务端校验）：
   - 依据回显路径形态选用 `PureWindowsPath`（含盘符）或 `PurePosixPath`；回显须为绝对路径，回显与请求均不得含 NUL，回显各分量不得含 `..`；
   - 请求相对路径不得带锚点或 `..`，按回显末尾分量逐段比较；绝对路径经对应语法 `normpath` 后整体相等比较；
   - Windows 普通请求通过 `_ordinary_windows_request` 折叠：末尾分量的尾点与尾空格折叠，未命名数据流 `::$DATA`（大小写不敏感）去除后若前部仍以空白或点结尾则拒绝；中间目录仅折叠单个尾点（保留 `..` 边界）；非首段含冒号、空段、保留设备名等拒绝；扩展命名空间（`\\?\`）与设备路径（`\\.\`）保留各自语义；
   - 设备盘符前缀 `\\.\X:\...` 仅在回显为同一盘符普通路径时按盘根全路径核对（`_matches_device_drive`），其它设备名不解释为文件、不查询短名；
   - 仅含单个根分隔符（无盘符，如 `\dir\file`）的 Windows 请求，回显必须为普通盘符绝对路径且从盘根逐段核对，不按后缀匹配；
   - **仅当配置经校验为本地 `stdio`**（`config.transport == "stdio"`，不采信协议回包自称）且回显为普通盘符路径时，词法比较失败后允许逐段经 Win32 `FindFirstFileW` 核对真实 8.3 别名（`_matches_short_path`）：仅本地可移动/固定/内存盘（类型 2/3/6）、逐级拒绝重解析点（`0x400`）与失败路径、目标不得为目录、只对不一致分量读取备用名并逐段比对；HTTP、UNC、设备、扩展、保留名与 POSIX 路径一律不查询本机元数据。无法证明别名即拒绝，不按前缀猜测，不追加 MCP 请求。
5. **无论成功、取消或异常**：`finally` 中依次执行 `state.perception.clear_upgrades()`（放弃旧分支待核与已核升级回执）与 `state.invalidate(new_branch=True)`（再次撤销视野与缓存、清空 `_turn`、替换 `_branch` 令所有基于旧分支排队或臆测身份的请求被 `STALE_BRANCH` 拒绝）；即成功返回前也已使缓存失效。
6. **返回**：严格重建一致的 `LoadSnapshotResultDTO`（`loaded: bool` 默认 `True`、`runtime_mode: Literal["MOCK"]` 默认 `"MOCK"`、`snapshot_path: str`、`overview: TurnOverviewDTO`）。回显路径以服务端规范化文本返回。
7. **重新同步前拒绝依赖缓存的调用**：读档后 `_visible=False`、`_turn=None`、缓存为空且注册表保留但被遮蔽——`resolve_entity` 返回 `None`、`format_index_markdown` 返回 `""`；`get_tactical_candidates` 与需视野/实体/坐标前检的 `execute_command` 路由被拒（后者返回 `ok=False`、`side_effect_committed=False`、`confirm_token_auto_consumed=False`、`error_code="INVALID_PARAMS"` 的回执，零下行）；`end_turn_and_wait_sync` 抛 `ValueError`；通道 B `invoke_tool` 返回 `TURN_SYNC_REQUIRED` 自愈拒绝回执。重新 `sync_turn_context` 成功后新代次才重新开放；同局重同步保留已分配短码编号，不同局或回放分支由 `game_id_override` 决定是否重置（§5.1.3）。
8. **回放分支独立 `game_id_override`**：读档后的继续运行属于新分支（新 `_branch` 与新的 `TurnIdentity`），调用方必须为随后的 `sync_turn_context(game_id_override=<独立回放局标识>)` 传入与旧分支不同的合法局标识，使回放分支短码从 1 重新编号并与旧分支缓存、编号及历史隔离；**禁止复用旧分支未决授权**。适配器本身不持有任何授权凭据，也不因读档清除共享 `WriteConfirmationKernel` 的未决写隔离台账——若读档前存在未决写，仍须先只读对账并由外层重建 bundle 后再继续写入（§6.4）。

---

## 6. 通道 A 写指令路由、高危自动确认与故障恢复

### 6.1 `execute_command` 入口与 13 类 26 路写入口对照表

#### 6.1.1 精确签名与总流程

```python
async def execute_command(self, command: AtomicGameCommandDTO) -> CommandExecReceiptDTO
```

`DeterministicGameAdapter.execute_command` 委托 `CommandExecutionOperations.execute_command`：

1. **入参类型守卫**：`issubclass(type(command), AtomicGameCommandDTO)` 不成立时直接抛 `ValueError`（「命令必须为 AtomicGameCommandDTO」），无任何状态变更。
2. **进入共享操作锁**：`async with state.operation()`——关闭/故障抛 `ADAPTER_UNAVAILABLE`；等锁期间分支切换抛 `STALE_BRANCH`。
3. **未决写隔离守卫**：`kernel.assert_not_isolated(tool_name=command.mcp_tool_name)`——共享台账存在未决写时先于任何本地前检抛 `UNRESOLVED_WRITE_ISOLATED`（`confirmation_sent` 取台账中是否曾有已发确认；`details` 含 `unresolved_count`、`latest_tool_name`、`latest_phase`、`latest_reason_code`、`latest_confirmation_sent`、`latest_cancelled` 及脱敏后的 `latest_command_id`），零下行。
4. **离线前检与参数规范化**（`prepare_write_command`，见 §6.1.2）：先校验 `params` 为原生 `dict`、纯 JSON（深度上限 128）且任意层级无 `confirm_token` 类键（`EMBEDDED_CONFIRM_TOKEN_FORBIDDEN`），再按 `mcp_tool_name` 查 26 路路由表并核对 `category` 精确一致，然后由对应参数构建器完成双轨合并、可见实体解析、嵌套交易/投票等规范化，生成 `PreparedWriteCommand(category, tool_name, arguments, expected_model, success_field, require_applied_true, upgrade_unit_short_code)`。此阶段全部本地完成、零 MCP 下行。
5. **升级源准备**：若 `prepared.upgrade_unit_short_code` 非空（仅 `execute_unit_mission` 且 `mission_category == "UPGRADE"`），在同一操作锁内调用 `prepare_upgrade(state, short_code)` 核对完整同步源证据与原单位存活；失败按第 4 步本地拒绝处理。
6. **前检失败回执**：`ValueError`（含 `CommandPrecheckError` 的 `error_code`/`message`，其余为 `INVALID_PARAMS`）转为 `CommandExecReceiptDTO(command_id=原值, ok=False, side_effect_committed=False, confirm_token_auto_consumed=False, error_code=..., error_message=..., delta_observation={}, derived_pending_prompts=[], new_turn_seq=None)`，不抛异常、零下行、零缓存失效、零隔离。
7. **交确认内核执行**：构造 `WriteDispatchRequest(tool_name, arguments, expected_model, evaluator=build_domain_write_evaluator(prepared), command_id=command.command_id, post_confirm_hook=_upgrade_hook(source)（仅升级时）)`，调用 `kernel.execute_in_operation(request)`；内核负责两步 `confirm_token` 自动核销、未决写隔离、缓存失效、脱敏回执与异常归一（§6.3、§6.4），返回 `result.receipt`。

#### 6.1.2 双轨参数、嵌套实体槽与离线前检通则

- **双轨来源**：顶层 `actor_ref`（行动主体：单位或城市）、`target_ref`（目标城/玩家/城邦/可见坐标源）、`target_x`/`target_y`（目标坐标）为「引用轨」；`params` 内原生字段（`unit_id`、`city_id`、`target_player_id` 等）为「原生轨」。两轨同一语义槽同时给出时经可见索引/玩家域规范化后**必须相等**，冲突一律 `INVALID_PARAMS`（「…的实体来源冲突」「目标坐标来源冲突」）。
- **主体合并**（`resolve_merged_our_unit` / `resolve_merged_our_city`）：`actor_ref` 与 `params.unit_id` / `params.city_id` 均须解析为当前活跃玩家可见的 `OUR_UNIT` / `OUR_CITY` 且原生编号一致；双城转移（`manage_great_works` 的 `MOVE`）分别用 `actor_ref`→`from_city_id` 与 `target_ref`→`to_city_id`。
- **玩家合并**（`resolve_merged_player`）：`target_ref` 与 `params.target_player_id`（或 `minor_player_id`、`partner_player_id`）合并；原生非负整数按 M2 玩家域直通，字符串仅接受已登记城邦 `S*`（解析为 `PLAYER` 且类别为 `CITY_STATE`）；禁止以城市/单位短码冒充玩家；未允许 `target_ref` 的槽位（如 `SHARE_INTRIGUE`）或 `allow_target_ref=False` 时给出 `target_ref` 直接前拒「此操作不接受 target_ref」。
- **坐标合并**（`resolve_merged_coords`）：每个坐标来源（顶层 `target_x`/`target_y`、`params` 中对应键、以及允许时的 `target_ref` 可见实体坐标）各自必须**成对**给出（单边给出报「…必须成对提供」）且为严格 `int`（拒绝 `bool`）；多来源间须一致；按入口改名为原生名：`target_x`/`target_y`（多数）、`x`/`y`（`manage_city_citizens.TOGGLE_PLOT`）、`plot_x`/`plot_y`（`GIFT_TILE_IMPROVEMENT`、`choose_archaeology_action`）、`city_x`/`city_y`（`found_or_enhance_religion`）。
- **无落点引用前拒**：`reject_unused_command_fields` 逐入口限定 `actor_ref`/`target_ref`/顶层坐标是否可接受，给出没有原生落点的引用（如对 `set_research_tech` 传 `actor_ref`）报 `INVALID_PARAMS`（「此操作不接受 actor_ref / target_ref / 顶层目标坐标」）。
- **封闭键集与分支互斥**：每个入口用 `ensure_allowed_keys` 拒绝未知 `params` 键（「含有不支持的参数键」）；按 `operation`/`action_type`/`mode` 分支的入口拒绝其他分支专属键的非空值（保留「显式 `None` 占位」语义，`_reject_branch_fields`/`_reject_other_operation_fields` 报「当前操作分支含有不适用的参数」）。
- **类型严格性**：整数默认 `require_strict_int`/非负/正变体（拒绝 `bool`、`float`、字符串隐式转换）；布尔须严格 `bool`；非实体标识（科技、政策、物品、建筑、索引、信条、`tech` 等）经 `require_non_entity_identifier` 保留原生类型——原生 `int` 原样，非空字符串去首尾空白后保留（建筑标识的非负整数校验更严，负数前拒）；核心域字面量使用 `require_literal_str` 严格区分大小写、禁止隐式转换；领域域 `_enum` 按 M2 大写规则先 `strip().upper()` 再匹配（§6.1.4 表内标注）。
- **外带令牌拦截**：`precheck_raw_command_params` 复用 E3 `ensure_pure_json_payload` 与 `assert_no_embedded_confirm_token`，对 `params` 顶层及任意嵌套层（含大小写、驼峰、空白变体）出现 `confirm_token` 类键直接前拒 `EMBEDDED_CONFIRM_TOKEN_FORBIDDEN`；规范化交易/投票嵌套字典时再次执行同一令牌扫描。
- **未知工具/错类**：`mcp_tool_name` 不在 26 路路由表报 `UNKNOWN_TOOL`；`category` 与路由登记类别不符报 `INVALID_PARAMS`（「命令类别与工具路由不符」）。

#### 6.1.3 13 类 `AtomicCommandCategoryEnum` 覆盖汇总

| 序 | 分类（`AtomicCommandCategoryEnum`） | 入口数 | 对应 M2 写入口 |
| :---: | :--- | :---: | :--- |
| 1 | `UNIT_STEP` | 1 | `execute_unit_step` |
| 2 | `UNIT_PROMOTE` | 1 | `promote_unit` |
| 3 | `UNIT_MISSION` | 1 | `execute_unit_mission` |
| 4 | `CITY_PRODUCTION` | 1 | `set_city_production` |
| 5 | `CITY_PURCHASE` | 1 | `purchase_city_asset` |
| 6 | `CITY_CITIZENS_AND_STATUS` | 4 | `execute_city_attack`、`manage_city_status`、`manage_city_citizens`、`manage_city_queue_and_buildings` |
| 7 | `CITY_CAPTURE_RESOLVE` | 1 | `resolve_city_capture` |
| 8 | `TECH_AND_POLICY` | 2 | `set_research_tech`、`adopt_policy` |
| 9 | `RELIGION_AND_IDEOLOGY` | 6 | `found_pantheon`、`found_or_enhance_religion`、`set_faith_purchase_preference`、`choose_ideology`、`choose_free_great_person`、`choose_archaeology_action` |
| 10 | `DIPLOMACY_DEAL_AND_ACTION` | 2 | `propose_or_execute_deal`、`execute_diplomacy_action` |
| 11 | `DIPLO_PROMPT_RESPONSE` | 1 | `respond_to_diplo_prompt` |
| 12 | `CITY_STATE_ACTION` | 1 | `execute_city_state_action` |
| 13 | `WORLD_SYSTEMS` | 4 | `manage_trade_unit`、`manage_espionage`、`execute_world_congress_action`、`manage_great_works` |
| — | **合计** | **26** | `WRITE_COMMAND_ROUTES`（`CORE_WRITE_ROUTES` 12 路 + `DOMAIN_WRITE_ROUTES` 14 路，导入期断言 26 路互不重复且类别集合恰等于 `AtomicCommandCategoryEnum` 全集） |

#### 6.1.4 26 路写入口对照表（按 `WRITE_COMMAND_ROUTES` 登记顺序）

| 序 | 分类（`AtomicCommandCategoryEnum`） | M2 写入口（`mcp_tool_name`） | 顶层实体/坐标槽位 | 成功判定字段（结果 DTO） | 双轨参数与嵌套实体槽规则 |
| :---: | :--- | :--- | :--- | :--- | :--- |
| 1 | `UNIT_STEP` | `execute_unit_step` | `actor_ref`→`unit_id`；`target_ref`（坐标源）；`target_x`/`target_y` | `executed`（`ActionExecutionResultDTO`） | `params` 仅 `unit_id`、`action_type`、`target_x`、`target_y`、`allow_declare_war`；`action_type` 严格 `ActionTypeLiteral`（`MOVE_STEP`、`MELEE_ATTACK`、`RANGE_ATTACK`、`AIR_STRIKE`、`SETUP_FOR_RANGED`、`FORTIFY`、`HEAL`、`SKIP_TURN`）；单位为本方可见 `OUR_UNIT`（`actor_ref` 与 `unit_id` 合并）；坐标由顶层、`params`、`target_ref` 三方合并必填且一致；`allow_declare_war` 严格布尔默认 `False` |
| 2 | `UNIT_PROMOTE` | `promote_unit` | `actor_ref`→`unit_id` | `promoted`（`PromoteUnitResultDTO`） | `params` 仅 `unit_id`、`promotion`；不接受 `target_ref` 与顶层坐标；本方可见 `OUR_UNIT`；`promotion` 为非实体标识（原生 `int` 或去空白非空 `str`，保留类型） |
| 3 | `UNIT_MISSION` | `execute_unit_mission` | `actor_ref`→`unit_id`；`target_ref`（坐标源）；`target_x`/`target_y` | `executed`（`UnitMissionResultDTO`；额外要求 `applied=True`） | `params` 仅 `unit_id`、`mission_category`、`build_type`、`allow_declare_war`、`settle_delay_sec`、`target_x`、`target_y`；`mission_category` 严格 `UnitMissionCategoryLiteral`（31 值）；本方可见 `OUR_UNIT`；定向任务 `SWAP_UNITS`、`REBASE`、`AIR_SWEEP`、`NUKE`、`PARADROP`、`AIRLIFT`、`EMBARK` 必填坐标，其余可选但三源须一致；`BUILD_IMPROVEMENT` 或显式给出时 `build_type` 须非空串；`settle_delay_sec` 可选正有限数；`allow_declare_war` 默认 `False`；`UPGRADE` 额外执行升级源准备与确认后登记（§6.1.5） |
| 4 | `CITY_PRODUCTION` | `set_city_production` | `actor_ref`→`city_id` | `executed`（`SetProductionResultDTO`） | `params` 仅 `city_id`、`order_category`、`item`、`clear_queue`；不接受 `target_ref` 与顶层坐标；本方可见 `OUR_CITY`；`order_category` 严格 `OrderCategoryLiteral`（`BUILDING`、`UNIT`、`PROJECT`、`PROCESS`）；`item` 非实体标识；`clear_queue` 严格布尔默认 `True` |
| 5 | `CITY_PURCHASE` | `purchase_city_asset` | `actor_ref`→`city_id`；`target_ref`/`target_x`/`target_y`（仅 `PLOT`） | `purchased`（`PurchaseItemResultDTO` 或 `PurchasePlotResultDTO`） | `params` 仅 `city_id`、`asset_kind`、`item`、`yield_type`、`target_x`、`target_y`；`asset_kind` 严格 `BUILDING`/`UNIT`/`PLOT`；`yield_type` 严格 `GOLD`/`FAITH` 默认 `GOLD`；本方可见 `OUR_CITY`；`PLOT` 分支要求 `yield_type=GOLD`、`item` 省略或为 `None`，三源合并坐标必填，结果模型 `PurchasePlotResultDTO`；`BUILDING`/`UNIT` 分支拒绝坐标（顶层与参数坐标均不得给出）、必填非实体标识 `item`，结果模型 `PurchaseItemResultDTO` |
| 6 | `CITY_CITIZENS_AND_STATUS` | `execute_city_attack` | `actor_ref`→`city_id`；`target_ref`（坐标源）；`target_x`/`target_y` | `executed`（`CityAttackResultDTO`） | `params` 仅 `city_id`、`allow_declare_war`、`target_x`、`target_y`；本方可见 `OUR_CITY`；坐标三源合并必填一致；`allow_declare_war` 默认 `False`；回显另核对 `action_type == "CITY_RANGE_ATTACK"` |
| 7 | `CITY_CITIZENS_AND_STATUS` | `manage_city_status` | `actor_ref`→`city_id` | `executed`（`ManageCityStatusResultDTO`；额外要求 `applied=True`） | `params` 仅 `city_id`、`action`；本方可见 `OUR_CITY`；`action` 严格 `CityStatusActionLiteral`（`ANNEX_PUPPET`、`START_RAZE`、`STOP_RAZE`）；不接受 `target_ref` 与坐标 |
| 8 | `CITY_CITIZENS_AND_STATUS` | `manage_city_citizens` | `actor_ref`→`city_id`；`TOGGLE_PLOT` 另接受 `target_ref`（坐标源）与顶层 `target_x`/`target_y` | `executed`（`ManageCityCitizensResultDTO`；额外要求 `applied=True`） | `params` 仅 `city_id`、`operation`、`plot_index`、`x`、`y`、`building`、`focus_type`、`avoid_growth`、`enabled`；`operation` 严格 `CityCitizenOperationLiteral`（`TOGGLE_PLOT`、`ADD_SPECIALIST`、`REMOVE_SPECIALIST`、`REMOVE_SLACKER`、`SET_FOCUS`、`SET_AVOID_GROWTH`、`SET_MANUAL_SPECIALISTS`、`RESET_CITIZENS`）；本方可见 `OUR_CITY`；非 `TOGGLE_PLOT` 拒绝 `target_ref` 与坐标；`TOGGLE_PLOT` 要求 `plot_index` 与坐标（`params.x`/`y`、顶层 `target_x`/`target_y`、`target_ref` 坐标三源合并一致）严格二选一，坐标改名为 `x`/`y`；`ADD_SPECIALIST`/`REMOVE_SPECIALIST` 必填 `building`（非负 int 或非空 str）；`SET_FOCUS` 必填 `focus_type`（非实体标识）；`SET_AVOID_GROWTH` 必填 `avoid_growth` 严格布尔；`SET_MANUAL_SPECIALISTS` 必填 `enabled` 严格布尔；`REMOVE_SLACKER`/`RESET_CITIZENS` 无附加字段；其他操作专属键非空即前拒 |
| 9 | `CITY_CITIZENS_AND_STATUS` | `manage_city_queue_and_buildings` | `actor_ref`→`city_id` | `executed`（`ManageCityQueueBuildingResultDTO`；额外要求 `applied=True`） | `params` 仅 `city_id`、`operation`、`queue_index`、`building`；`operation` 严格 `CityQueueBuildingOperationLiteral`（`POP_QUEUE_ITEM`、`SWAP_QUEUE_ITEM`、`SELL_BUILDING`）；本方可见 `OUR_CITY`；`SELL_BUILDING` 必填 `building`（非负 int 或非空 str）且 `queue_index` 须为空；其余两种操作必填 `queue_index` 非负 int 且 `building` 须为空 |
| 10 | `CITY_CAPTURE_RESOLVE` | `resolve_city_capture` | `actor_ref`→`city_id`（可选） | `executed`（`ResolveCityCaptureResultDTO`；额外要求 `applied=True`） | `params` 仅 `city_id`、`decision`；`decision` 严格 `CityCaptureDecisionLiteral`（`ANNEX`、`PUPPET`、`RAZE`、`LIBERATE`）；城市可省略（由 M2 依待决占领弹窗定位），显式给出时须为本方可见 `OUR_CITY`；不接受 `target_ref` 与坐标 |
| 11 | `TECH_AND_POLICY` | `set_research_tech` | 无顶层实体/坐标槽 | `executed`（`SetResearchResultDTO`） | `params` 仅 `tech`（非实体标识，int 或非空 str，去空白保留）；拒绝 `actor_ref`、`target_ref` 与顶层坐标；纯原生字段，不访问视野缓存 |
| 12 | `TECH_AND_POLICY` | `adopt_policy` | 无顶层实体/坐标槽 | `adopted`（`AdoptPolicyResultDTO`） | `params` 仅 `target`、`target_category`；`target` 非实体标识；`target_category` 严格 `PolicyTargetCategoryLiteral`（`POLICY`、`BRANCH`）默认 `POLICY`；拒绝全部顶层槽 |
| 13 | `RELIGION_AND_IDEOLOGY` | `found_pantheon` | 无顶层实体/坐标槽 | `applied`（`FoundPantheonResultDTO`） | `params` 仅 `belief`（非负 int 或非空 str）；拒绝全部顶层槽；不需视野缓存 |
| 14 | `RELIGION_AND_IDEOLOGY` | `found_or_enhance_religion` | `target_ref`→我方城/坐标源；顶层 `target_x`/`target_y`→`city_x`/`city_y` | `applied`（`FoundOrEnhanceReligionResultDTO`） | `params` 允许 `mode`、`religion`、`founder_belief`、`follower_belief`、`enhancer_belief`、`reformation_belief`、`pantheon_belief`、`bonus_belief`、`custom_name`、`city_x`、`city_y`；`mode` 为 `FOUND`/`ENHANCE`/`REFORMATION`（领域大写归一）；分支必填：`FOUND`→`religion`、`founder_belief`、`follower_belief`；`ENHANCE`→`follower_belief`、`enhancer_belief`；`REFORMATION`→`reformation_belief`；其他分支专属键非空前拒；宗教与信条标识为非负 int 或非空 str；`custom_name` 非空 str；`target_ref` 仅可为我方可见 `OUR_CITY` 并作坐标源；坐标由顶层 `target_x`/`target_y`、`city_x`/`city_y`、`target_ref` 合并成 `city_x`/`city_y`（可省略）；不接受 `actor_ref` |
| 15 | `RELIGION_AND_IDEOLOGY` | `set_faith_purchase_preference` | 无顶层实体/坐标槽 | `applied`（`SetFaithPurchasePrefResultDTO`） | `params` 仅 `purchase_type`、`item`；`purchase_type` 去空白大写后经别名表归一：`NONE`/`PROMPT`/`NO_AUTOMATIC_FAITH_PURCHASE`→`NONE`，`SAVE_PROPHET`/`FAITH_PURCHASE_SAVE_PROPHET`→`SAVE_PROPHET`，`UNIT`/`FAITH_PURCHASE_UNIT`→`UNIT`，`BUILDING`/`FAITH_PURCHASE_BUILDING`→`BUILDING`，其余前拒；归一为 `UNIT` 或 `BUILDING` 时必填 `item`（非负 int 或非空 str），归一为 `NONE` 或 `SAVE_PROPHET` 时 `item` 非空即前拒；拒绝全部顶层槽 |
| 16 | `RELIGION_AND_IDEOLOGY` | `choose_ideology` | 无顶层实体/坐标槽 | `applied`（`ChooseIdeologyResultDTO`） | `params` 仅 `is_revolution`、`ideology`；`is_revolution` 严格布尔默认 `False`；非革命或显式给出 `ideology` 时必填 `ideology`（非负 int 或非空 str）；拒绝全部顶层槽 |
| 17 | `RELIGION_AND_IDEOLOGY` | `choose_free_great_person` | 无顶层实体/坐标槽 | `applied`（`ChooseGreatPersonResultDTO`） | `params` 仅 `unit_type`、`source_kind`；`unit_type` 必填非负 int 或非空 str；`source_kind` 可选 `FREE`/`FAITH`/`MAYA`（领域大写归一）；拒绝全部顶层槽 |
| 18 | `RELIGION_AND_IDEOLOGY` | `choose_archaeology_action` | `actor_ref`→`unit_id`（可选）；`target_ref`（坐标源，可选）；顶层 `target_x`/`target_y`→`plot_x`/`plot_y`（可选） | `applied`（`ChooseArchaeologyResultDTO`） | `params` 仅 `choice`、`unit_id`、`plot_x`、`plot_y`；`choice` 为 `1..5` 原生 int 或 5 值枚举 `LANDMARK`/`ARTIFACT_PLAYER1`/`ARTIFACT_PLAYER2`/`CULTURAL_RENAISSANCE`/`WRITTEN_ARTIFACT`（领域大写归一）；`unit_id` 经 `actor_ref`/参数合并为本方可见 `OUR_UNIT`（可省略）；坐标由顶层、`plot_x`/`plot_y`、`target_ref` 坐标合并成 `plot_x`/`plot_y`（可省略） |
| 19 | `DIPLOMACY_DEAL_AND_ACTION` | `propose_or_execute_deal` | `target_ref`→`target_player_id` | `applied`（`ProposeDealResultDTO`） | `params` 仅 `target_player_id`、`deal_spec`、`evaluate_only`、`evaluate_mode`、`is_peace_negotiation`、`close_after`；目标玩家必填（`target_ref` 与 `target_player_id` 合并）；`evaluate_only` 严格布尔默认 `False`，为 `True` 直接前拒「写入通道不接受 evaluate_only=True」；`is_peace_negotiation`/`close_after` 严格布尔默认 `False`/`True`；`deal_spec` 必填原生字典，仅 `from_us`/`from_them` 两个原生条目列表，议和才允许双空，非议和不得为空；条目键仅 `type`（别名 `item_type`）、`amount`（别名 `gold`、`gpt`、`gold_per_turn`）、`resource`（别名 `resource_type`、`resource_id`）、`x`（别名 `city_x`）、`y`（别名 `city_y`）、`duration`、`city_id`、`third_party_player_id`、`third_party_team`，空值别名视缺失、非空别名须类型与值一致；`type` ∈ 13 值 `DealItemTypeLiteral`；`amount`/`x`/`y` 严格 int；`duration` 正整数；`resource` 非负 int 或非空 str；`third_party_team` 非负 int；嵌套实体槽：`from_us[].city_id` 须为活跃玩家当前视野可见 `OUR_CITY`，`from_them[].city_id` 须为目标玩家当前视野可见 `ENEMY_CITY`，若同时给出 `x`/`y` 须与该城坐标一致，`third_party_player_id` 按玩家域；规范化经 `DealSpecDTO` 复验并 `exclude_none`；`evaluate_mode` 可选 `EQUALIZE`/`WHAT_AI_WANTS`/`WHAT_AI_GIVES`；下发强制 `evaluate_only=False`，回显核对原始与模型 `evaluate_only` 均为 `False` |
| 20 | `DIPLOMACY_DEAL_AND_ACTION` | `execute_diplomacy_action` | `target_ref`→`target_player_id` | `applied`（`DiplomacyActionResultDTO`） | `params` 仅 `target_player_id`、`action_type`、`extra_params`；目标玩家必填合并；`action_type` 为 `DiplomacyActionTypeLiteral` 10 值（`DECLARE_WAR`、`MAKE_DOF`、`DENOUNCE`、`DEMAND`、`COOP_WAR_OFFER`、`SHARE_INTRIGUE`、`DISCUSS_DONT_SETTLE`、`DISCUSS_STOP_DIGGING`、`DISCUSS_STOP_RELIGION`、`DISCUSS_STOP_SPYING`，领域大写归一）；`extra_params` 可省略或原生字典，仅允许 `deal_spec`、`third_party_player_id`、`plotter_id`、`intrigue_type`、`close_after`；`DEMAND` 须必填 `extra_params.deal_spec` 且 `from_them` 非空，其他动作若给出 `deal_spec` 按非空 `DealSpecDTO` 规范化；`COOP_WAR_OFFER` 须提供 `third_party_player_id`（玩家域）且不得等于目标玩家；`plotter_id` 玩家域；`intrigue_type` 非负 int；`close_after` 严格布尔；仅非空 `extra_params` 进入原生参数 |
| 21 | `DIPLO_PROMPT_RESPONSE` | `respond_to_diplo_prompt` | `target_ref`→`target_player_id`（可选） | `applied`（`RespondDiploPromptResultDTO`） | `params` 仅 `response_action`、`counter_deal_spec`、`response_index`、`target_player_id`、`event_name`、`data2`、`leave_after`；`response_action` 为 `DiploPromptResponseActionLiteral` 8 值（`ACCEPT_DEAL`、`REJECT_DEAL`、`COUNTER_DEAL`、`EQUALIZE_DEAL`、`REFUSE_DEMAND`、`REFUSE_REQUEST`、`DISCUSS_RESPONSE`、`LEAVE`，领域大写归一）；目标玩家可选合并；`response_index` 可选正整数；`event_name` 可选非空 str；`data2` 可选严格 int；`leave_after` 可选严格布尔；`COUNTER_DEAL` 或显式给出 `counter_deal_spec` 时必填并按 `DealSpecDTO` 规范化（非空；嵌套 `city_id` 同交易规则：`from_us` 我方可见城、`from_them` 目标玩家可见敌城） |
| 22 | `CITY_STATE_ACTION` | `execute_city_state_action` | `target_ref`→`minor_player_id`；`GIFT_UNIT` 时 `actor_ref`→`unit_id`；`GIFT_TILE_IMPROVEMENT` 时顶层 `target_x`/`target_y`→`plot_x`/`plot_y` | `applied`（`CityStateActionResultDTO`） | `params` 仅 `minor_player_id`、`action_type`、`gold_amount`、`unit_id`、`plot_x`、`plot_y`、`disable`；`action_type` 为 10 值 `CityStateActionTypeLiteral`（`GIFT_GOLD`、`GIFT_UNIT`、`GIFT_TILE_IMPROVEMENT`、`PLEDGE_PROTECTION`、`REVOKE_PROTECTION`、`BULLY_GOLD`、`BULLY_UNIT`、`BUYOUT`、`MAKE_PEACE`、`TOGGLE_UNIT_SPAWNING`，领域大写归一）；`minor_player_id` 必填合并玩家（字符串仅接受城邦）；分支专属键非空即前拒：`GIFT_GOLD`→`gold_amount` 正整数；`GIFT_UNIT`→`unit_id` 本方可见 `OUR_UNIT` 合并；`GIFT_TILE_IMPROVEMENT`→顶层 `target_x`/`target_y` 与 `plot_x`/`plot_y` 合并必填成 `plot_x`/`plot_y`（`target_ref` 不作坐标源）；`TOGGLE_UNIT_SPAWNING`→可选 `disable` 严格布尔；其余 6 个动作无附加字段 |
| 23 | `WORLD_SYSTEMS` | `manage_trade_unit` | `actor_ref`→`unit_id`；`target_ref`（`CHANGE_HOME_CITY`→`target_city_id`，`ESTABLISH_ROUTE`→坐标源）；顶层 `target_x`/`target_y` | `applied`（`ManageTradeUnitResultDTO`） | `params` 仅 `unit_id`、`operation`、`target_city_id`、`target_x`、`target_y`、`trade_connection_type`；`operation` 为 `ESTABLISH_ROUTE`/`CHANGE_HOME_CITY`；`unit_id` 必填本方可见 `OUR_UNIT` 合并；`ESTABLISH_ROUTE`：`target_city_id` 非空前拒，坐标三源合并（含 `target_ref` 坐标）必填一致，可选 `trade_connection_type`（非负 int 或非空 str）；`CHANGE_HOME_CITY`：`trade_connection_type` 非空前拒，母城由 `target_ref`/`target_city_id` 合并为本方可见 `OUR_CITY`，坐标（顶层或参数）与母城至少给一、同时给出须与母城坐标一致 |
| 24 | `WORLD_SYSTEMS` | `manage_espionage` | 仅 `STEAL_TECH` 接受 `target_ref`→`target_player_id`；无 `actor_ref` 与顶层坐标 | `applied`（`ManageEspionageResultDTO`） | `params` 仅 `operation`、`agent_index`、`target_player_id`、`target_city_id`、`plotter_player_id`、`as_diplomat`、`tech`、`intrigue_type`；`operation` 为 `MOVE_SPY`/`STAGE_COUP`/`STEAL_TECH`/`SHARE_INTRIGUE`；分支外键非空前拒；`MOVE_SPY`：`agent_index` 非负 int，`target_player_id` 与 `target_city_id` 同时省略或同为原生 `-1`（回藏身处哨兵），否则二者须同时给出且不得混用 `-1`，玩家按玩家域、城市按归属解析（目标为活跃玩家→本方可见 `OUR_CITY`；目标为已登记城邦且城市为原生整数→允许并校验不与其他归属已登记城市同号；其他→目标玩家可见 `ENEMY_CITY`），`as_diplomat` 严格布尔默认 `False`；`STAGE_COUP`：仅 `agent_index` 非负 int；`STEAL_TECH`：`tech` 必填非负 int 或非空 str，`target_player_id` 可选（允许 `target_ref` 来源）；`SHARE_INTRIGUE`：`target_player_id` 必填但拒绝 `target_ref`，`plotter_player_id` 可选玩家域，`intrigue_type` 可选严格 int |
| 25 | `WORLD_SYSTEMS` | `execute_world_congress_action` | 仅 `DIPLO_VOTE` 接受 `target_ref`→`target_player_id`；无 `actor_ref` 与顶层坐标 | `applied`（`WorldCongressActionResultDTO`） | `params` 仅 `operation`、`resolution_type`、`choice`、`resolution_id`、`target_player_id`、`abstain`、`allocations`、`votes`、`direction`；`operation` 为 `PROPOSE_ENACT`/`PROPOSE_REPEAL`/`VOTE`/`DIPLO_VOTE`；分支外键非空前拒；`PROPOSE_ENACT`：`resolution_type` 必填非负 int 或非空 str，可选 `choice` 严格 int；`PROPOSE_REPEAL`：`resolution_id` 必填非负 int；`DIPLO_VOTE`：`target_player_id` 必填合并；`VOTE` 三分支：`abstain=True`→拒绝 `resolution_id`/`direction`/`choice`/`allocations`，可选 `votes` 正整数；否则 `allocations` 非空时→拒绝 `resolution_id`/`direction`/`choice`/`votes`，逐项仅 `direction`（默认 `ENACT`，`ENACT`/`REPEAL`）、`resolution_id` 非负 int、`votes` 非零严格 int（负票保留原义）、`choice` 严格 int（默认 `-1`）；否则单条投票：`resolution_id` 非负 int 与 `votes` 非零严格 int 必填，`direction` 可选 `ENACT`/`REPEAL`，`choice` 可选严格 int |
| 26 | `WORLD_SYSTEMS` | `manage_great_works` | `MOVE`：`actor_ref`→`from_city_id`、`target_ref`→`to_city_id`；`SWAP`：`target_ref`→`partner_player_id`；`SET_SWAPPABLE` 无顶层槽；无顶层坐标 | `applied`（`ManageGreatWorksResultDTO`） | `params` 仅 `operation`、`from_city_id`、`from_building`、`from_slot`、`to_city_id`、`to_building`、`to_slot`、`work_class`、`work_index`、`partner_player_id`、`your_work_index`、`their_work_index`；`operation` 为 `MOVE`/`SET_SWAPPABLE`/`SWAP`；分支外键非空前拒；`MOVE`：两端城市 `from_city_id`/`to_city_id` 分别为本方可见 `OUR_CITY`（合并 `actor_ref`/`target_ref`），`from_building`/`to_building` 非负 int 或非空 str，`from_slot`/`to_slot` 非负 int；`SET_SWAPPABLE`：`work_class` 必填非负 int 或非空 str，`work_index` 必填严格 int 且 `>= -1`；`SWAP`：`partner_player_id` 必填合并玩家，`your_work_index`/`their_work_index` 非负 int |

#### 6.1.5 明确排除项与领域回执核对

- **`end_turn` 不入表**：结束回合独占 `end_turn_and_wait_sync` 收尾通道（§5.4，经共享确认内核发起，`allow_post_confirm_controlled_result=True`）；以 `mcp_tool_name="end_turn"` 调用 `execute_command` 会在路由查找得到 `UNKNOWN_TOOL` 前拒回执。
- **快照不入表**：`save_turn_snapshot` / `load_turn_snapshot` 仅为 `DeterministicGameAdapter` 测试扩展（§5.5），不在 `WRITE_COMMAND_ROUTES`；经 `execute_command` 调用同样 `UNKNOWN_TOOL`。
- **切 LIVE 不入表**：`switch_to_live` 不属于 13 类写路由、不是任何端口方法，经 `execute_command` 调用为 `UNKNOWN_TOOL`；路由表导入期断言无任何含 `snapshot` 或 `switch_to_live`/`end_turn` 的工具名。
- **`evaluate_only=True` 拒绝**：`propose_or_execute_deal` 写入路由明确拒绝 `evaluate_only=True`（`INVALID_PARAMS`），且下发参数恒为 `evaluate_only=False`；询价仅属通道 B 的独立只读工具 `evaluate_diplomatic_deal`。
- **OK 回包领域核对**（`build_domain_write_evaluator` + `make_standard_write_evaluator`）：内核先经 `validate_strict_write_ok_outcome` 做纯 JSON、`strict=True` 重建与严格类型相等核验，再由评估器核对：① `success_field`（`executed`/`applied`/`purchased`/`adopted`/`promoted`）在原始载荷与模型中均为严格布尔 `True`；② `raw` 或模型中若存在 `timed_out`，须为布尔且不为 `True`（否则 `WRITE_SETTLE_TIMED_OUT` 未决）；③ `success_field=True` 时 `error_reason` 不得非空（否则 `WRITE_OUTCOME_CONTRADICTORY`）；`success_field=False` 无零副作用证明（`WRITE_EXECUTION_UNCONFIRMED`）或缺失/类型非法（`WRITE_SUCCESS_FIELD_MISSING`/`WRITE_SUCCESS_FLAG_INVALID`）均判 `AMBIGUOUS_FAULT`，绝不伪造成功；④ `UNIT_MISSION`、`manage_city_status`、`manage_city_citizens`、`manage_city_queue_and_buildings`、`resolve_city_capture` 五路额外核对原始与模型 `applied` 均为 `True`；⑤ 按 `_CONTRACTS` 逐路核对回显字段与请求参数（严格类型相等，可空字段允许 `None`；字符串项目标识如 `item_type`、`build_type`、`tech_type`、`promotion_type` 按 `strip().upper()` 规范化比对），特殊核对包括：`purchase_city_asset` 购地比对 `x`/`y` 与请求坐标（原始若含 `target_x`/`target_y` 一并核对），购买建筑/单位比对 `item_category==asset_kind`、`yield_type`、`item_type`；`execute_city_attack.action_type == "CITY_RANGE_ATTACK"`；`manage_city_citizens` 的 `avoid_growth` 与 `enabled`（模型 `no_auto_assign_specialists`）；`execute_unit_mission` 建造任务回显非空 `build_type` 比对；带 `unit_id` 且存在 `unit_after` 时（非升级路线）核对 `unit_after.unit_id`；带 `city_id` 且存在 `city_after`/`city_summary_after` 时核对其中 `city_id`；`propose_or_execute_deal` 核对原始与模型 `evaluate_only` 均为 `False`；领域核验失败统一 `WRITE_DOMAIN_VALIDATION_FAILED` 未决。
- **回执内容提取**：`summary` 为 `_CONTRACTS` 固定中文摘要（如「单位行动已执行」「城市购买已完成」「外交交易已执行」）；`delta_observation` 取 `_DELTA_FIELDS` 白名单中 `exclude_unset=True, exclude_none=True` 的实测差异，过滤空串/空字典/空列表与空战术增量，`ChooseGreatPersonResultDTO` 额外补 `unit_id`/`unit_type`；`derived_pending_prompts` 仅列有证据的待决项（`target_city_after.captured is True` → `PENDING_CITY_CAPTURE`；`blocking_after` 或原始 `end_turn_status.blocking_type_name` 为真实阻塞名；`is_promotion_ready_after is True` → `ENDTURN_BLOCKING_UNIT_PROMOTION`；`free_techs_after > 0` → `ENDTURN_BLOCKING_FREE_TECH`；`free_policies_after > 0` → `ENDTURN_BLOCKING_FREE_POLICY`；按序去重，占位/空名过滤）；`new_turn_seq` 恒为 `None`（这些写回执无回合序号，交下一次同步获取）；无证据时分别为空字典、空列表、`None`。
- **`UPGRADE` 衔接**：`execute_unit_mission` 且 `mission_category == "UPGRADE"` 时，发令前已取得 `UpgradeSource`（原单位回合身份、`EntityKey`、短码、原兵种）；确认提交成功（`COMMITTED`）后内核在同一操作锁内调用 `post_confirm_hook` → `record_confirmed_upgrade(state, source, reply, confirmation_sent=sent)`，以其完整原始回包、`unit_after`/`upgraded_unit_id` 与原单位核对；回执缺证时仅补读同回合 `get_turn_overview` 一次（沿用真实 `confirmation_sent`），禁止凭坐标猜关联；证据不足或冲突抛 `UPGRADE_EVIDENCE_CONFLICT`（保留真实确认位、已失效缓存、不可重发），确认成功则以待核 `UpgradeRecord` 暂存并在下一次成功同步时于新实体分号前继承短码（§4.1.4、§5.1.3）。

### 6.2 零授权耦合铁律（`M4-R03` 决策 5）

- **唯一入参契约**：`DeterministicGamePort.execute_command` 与 `DeterministicGameAdapter.execute_command` 的精确签名均为 `async def execute_command(self, command: AtomicGameCommandDTO) -> CommandExecReceiptDTO`，**仅接收 `AtomicGameCommandDTO`**，没有任何 `HighRiskGrantDTO`、授权列表、`grant_id`、风险域或额度形参。
- **`AtomicGameCommandDTO` 字段与校验**：`command_id: str`（非空、无内部空白）、`category: AtomicCommandCategoryEnum`、`mcp_tool_name: str`（非空、无内部空白）、`actor_ref: str \| int \| None = None`、`target_ref: str \| int \| None = None`、`target_x: int \| None = None`、`target_y: int \| None = None`（拒 `bool`）、`params: dict[str, Any] = {}`。`actor_ref`/`target_ref` 必须为合法实体引用（短码或整数），`params` 须为纯 JSON；模型校验器 `_forbid_embedded_high_risk_grant` 递归拦截在 `params`（含任意嵌套）夹带 `HighRiskGrantDTO` 实例或其序列化字典/JSON 载荷，直接抛验证错误。
- **适配器侧零授权职责**：不解析、不校验、不记账任何授权凭据；不进行风险等级判定、额度记账（`max_uses`/`max_gold_cost` 消费）、预览漂移比对、人审放行或三态核销账本——这些完全归属 `agent_graph` 独占闭环。高危授权已由上游在调用前完成核销决策；适配器无条件信任上游传入的已批准指令，只在服务端返回 `CONFIRM_REQUIRED` 时按 §6.3 协议级自动核销一次性 `confirm_token`。
- **`HighRiskDomainEnum` 的唯一用途**：`KNOWN_HIGH_RISK_DOMAINS` 仅用作服务端返回的 `ConfirmRequiredDTO.risk_category` 字段白名单校验（必须属于 8 个枚举值之一），是**协议字段合法性检查**，不是授权判断；适配器不依据风险域决定是否放行、拒绝或扣减任何账本。
- **命令执行职责边界**：仅做参数规范化、实体短码解析、本地前拒、确认令牌闭环、领域回执核对、缓存失效与升级证据登记；不生成或改写上层决策内容。

### 6.3 高危两步 `confirm_token` 自动核销闭环与 8 大确认域

#### 6.3.1 8 大确认域（`HighRiskDomainEnum` / `RiskCategoryLiteral` / `KNOWN_HIGH_RISK_DOMAINS`）

八域与 `schemas.orchestrator.HighRiskDomainEnum`、`schemas.common.RiskCategoryLiteral` 及 `layer2_write_faults.KNOWN_HIGH_RISK_DOMAINS` 严格 1:1 同名，**按 M2 服务响应触发**（是否索令与返回何域完全由服务端决定，适配器不预判）：

| 序 | 高危确认域（`HighRiskDomainEnum`，与 `RiskCategoryLiteral` 1:1） | 触发与说明 |
| :---: | :--- | :--- |
| 1 | `DECLARE_WAR` | 服务端对可能引发宣战的写操作返回 `CONFIRM_REQUIRED` 时使用（如宣称/涉战分支由 M2 判定） |
| 2 | `CITY_PURCHASE` | 城市购买类写操作（如 `purchase_city_asset`）由服务端触发的二次确认域 |
| 3 | `END_TURN` | `end_turn_and_wait_sync` 经共享内核提交 `end_turn` 时，服务端索令返回的确认域 |
| 4 | `UNIT_MISSION_HIGH_RISK` | 单位高危任务（如 `execute_unit_mission` 的高危任务分支）由服务端触发的确认域 |
| 5 | `CITY_DESTRUCTIVE` | 城市破坏性操作（如焚城/破坏性城市状态动作等）由服务端触发的确认域 |
| 6 | `IDEOLOGY_REVOLUTION` | 意识形态革命类选择（如 `choose_ideology` 的革命分支）由服务端触发的确认域 |
| 7 | `DIPLOMACY_HIGH_RISK` | 高危外交交易或行动（如 `propose_or_execute_deal`/`execute_diplomacy_action` 的宣战、交易等）由服务端触发的确认域 |
| 8 | `ESPIONAGE_COUP` | 间谍政变类操作（如 `manage_espionage` 的 `STAGE_COUP`）由服务端触发的确认域 |

#### 6.3.2 两步确认令牌自动核销闭环（`WriteConfirmationKernel.execute_in_operation`）

共享 `WriteConfirmationKernel` 每套 bundle 仅构造一个，由 `CommandExecutionOperations`（全部 26 路写）与 `TailSyncOperations`（`end_turn`）共用；同一时刻仅一个写操作在共享 `AdapterState.operation()` 锁内执行，令牌只驻留当前协程栈帧局部变量，**绝不缓存到实例属性或写入任何持久状态**。

1. **首次调用（不带令牌，`confirmation_sent=False`）**：
   - 校验 `AdapterState.require_operation(tool_name)`（必须在共享操作锁内，否则 `OUTSIDE_OPERATION` 且保留 `confirmation_sent=False`），再次 `assert_not_isolated`，并对 `request.arguments` 做本地前拒（非原生 `dict` → `INVALID_WRITE_ARGUMENTS`；非纯 JSON → `NON_JSON_WRITE_ARGUMENTS`；外带令牌 → `EMBEDDED_CONFIRM_TOKEN_FORBIDDEN`），均零下行返回三假拒绝回执。
   - 克隆纯 JSON 入参为 `canonical_args`，在操作级 SDK 日志脱敏上下文内调用 `state.call_tool(tool_name, 克隆参数, expected_model, timeout_sec, confirmation_sent=False)`。
   - 首次回包分派：

| 首次回包 | 校验与处理 | 结果 |
| :--- | :--- | :--- |
| 回包容器/工具名非法 | `WRITE_FIRST_OUTCOME_INVALID` | 首阶段故障（§6.4 ③，隔离） |
| `READ_ONLY_BLOCKED` | `_validate_read_only_blocked_outcome` 严格核对 `ReadOnlyBlockedDTO`（`executed is False`、`blocked_by == "READ_ONLY_MODE"`、`tool_name` 一致、`error_reason` 一致，兼容原始字典/ToolErrorDTO 形态）；损坏报 `WRITE_READ_ONLY_PAYLOAD_INVALID` | 合法 → 三假拒绝回执，`error_code="READ_ONLY_MODE"`、`error_message=原因`，零失效、零隔离、零二发 |
| `BUSINESS_REJECTED` | `_validate_business_rejected_outcome` 严格核对 `ToolErrorDTO`（含框架前拒路径：仅受控码 `UNKNOWN_TOOL`/`INVALID_PARAMS`，并借助特批 `E3-protocol` 的 `is_verified_framework_precheck_outcome` 协议凭证防手工伪造）；损坏报 `WRITE_BUSINESS_ERROR_PAYLOAD_INVALID` | 错误码属于 8 个零副作用证明码 `ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES`（`INVALID_PARAMS`、`UNKNOWN_TOOL`、`UNIT_NOT_FOUND`、`CITY_NOT_FOUND`、`NO_MOVES_LEFT`、`INSUFFICIENT_GOLD`、`CANNOT_UPGRADE`、`INVALID_TARGET`）→ 三假拒绝回执附 `error_code`/`error_message`，零失效、零隔离、零二发；**其余错误码（含 `LUA_EXECUTION_ERROR`、`LUA_RPC_ERROR`）不具零副作用证明**，以服务端报告的该错误码作为故障码转首阶段未决隔离故障 |
| `OK` | `_settle_ok(..., confirmation_sent=False, call_count=1)`：先 `validate_strict_write_ok_outcome`，再领域评估器；`COMMITTED` 则造成功回执（`confirm_token_auto_consumed=False`）并 `state.invalidate()`；受控 `ZERO_SIDE_EFFECT_REJECTED` 仅在评估器给出时返回三假拒绝回执（E4 领域评估器不产生，E5 `end_turn` 由自身收尾评估器与开关承接）；`AMBIGUOUS_FAULT`/校验失败/评估器异常/钩子或回执构造失败按首阶段故障隔离 | 明确成功 → §6.4 ②；歧义/损坏/异常 → §6.4 ③ |
| `CONFIRM_REQUIRED` | 进入二次确认阶段（见第 2 步） | — |
| 未知受控态 | `WRITE_FIRST_OUTCOME_UNKNOWN` | 首阶段故障（§6.4 ③，隔离） |

2. **校验 `CONFIRM_REQUIRED` 挑战载荷**（`validate_confirm_required_outcome`，全部在二次调用之前完成）：
   - 先抽取回包中任意长度非空候选 `confirm_token` 并入局部脱敏集，再核验类型：`McpToolCallOutcome`、`kind is CONFIRM_REQUIRED`、工具名一致、`raw_payload` 为原生 `dict`、`confirm_required` 为 `ConfirmRequiredDTO`；纯 JSON 校验；原始字典必须显式含 8 个契约键 `requires_confirmation`、`status`、`tool_name`、`risk_category`、`confirm_token`、`expires_at_epoch`、`ttl_sec`、`action_summary`（可选 `preview_details` 须为 `dict`）。
   - 字段值严格核验：`requires_confirmation is True`；`status == "CONFIRMATION_REQUIRED"`；`tool_name == 当前工具`；`risk_category` ∈ 8 大确认域白名单；`confirm_token` 为非空 `str` 且不含任何空白字符；`ttl_sec` 有限且 `> 0`；`expires_at_epoch` 有限；`action_summary` 为 `str`；随后 `ConfirmRequiredDTO.model_validate_json(json.dumps(raw, allow_nan=False), strict=True)` 并以严格类型比较器 `_strict_value_equal` 确认重建结果与 `reply.confirm_required` 完全一致。
   - 任何非法/缺失/不一致分别报 `WRITE_CONFIRM_OUTCOME_INVALID`、`WRITE_CONFIRM_NON_JSON_PAYLOAD`、`WRITE_CONFIRM_INCOMPLETE`、`WRITE_CONFIRM_FIELD_INVALID`、`WRITE_CONFIRM_STRICT_FAILED`、`WRITE_CONFIRM_MISMATCH`，均按首阶段故障处理（`confirmation_sent=False`、隔离、**零二次调用**、零令牌外泄）。
3. **唯一一次自动二次调用（原工具、原参数，仅附令牌）**：校验通过后把 `confirm_token` 追加进操作局部脱敏集；复制 `canonical_args` 并仅加入 `"confirm_token": confirm_dto.confirm_token`（其余工具名、参数、期望模型、超时完全不变）；发起 `state.call_tool(tool_name, confirm_args, expected_model, timeout_sec, confirmation_sent=True)`——**发起时即置 `confirmation_sent=True`**；调用在 `try/finally` 中执行，返回即 `confirm_args.clear()` 抹除局部令牌。适配器绝不发出第 3 次调用。
4. **二次回包分派**（此阶段及之后任何异常/拒绝/不明均为 `confirmation_sent=True` 故障，见 §6.4 ④）：

| 二次回包/事件 | 处理与故障码（均 `confirmation_sent=True`、隔离） |
| :--- | :--- |
| 协程取消 `asyncio.CancelledError` | 记录 `cancelled=True`、`phase="CONFIRM_CALL"`、`confirmation_sent=True` 未决台账，失效缓存，经脱敏后原样重抛取消 |
| 调用异常/超时/EOF/断连 | `WRITE_CONFIRM_CALL_FAILED`，`phase="CONFIRM_CALL"` |
| 回包容器或工具名非法 | `WRITE_CONFIRM_OUTCOME_INVALID` |
| 再次 `CONFIRM_REQUIRED` | `CONFIRMATION_REPEATED_CHALLENGE`（严禁第三次发令） |
| 确认后 `READ_ONLY_BLOCKED` | `POST_CONFIRM_READ_ONLY_BLOCKED` |
| 确认后 `BUSINESS_REJECTED` | 以报告错误码为故障码（缺省 `POST_CONFIRM_BUSINESS_REJECTED`），不返回三假回执 |
| 未知受控态 | `WRITE_CONFIRM_OUTCOME_UNKNOWN` |
| `OK` | `_settle_ok(..., confirmation_sent=True, call_count=2)`：先 `state.invalidate()`；严格 OK 核验 + 领域评估；`COMMITTED` → 执行 `post_confirm_hook`（如升级登记）→ 构造 `ok=True`、`side_effect_committed=True`、`confirm_token_auto_consumed=True` 成功回执；后处理失败 `WRITE_POST_HOOK_FAILED`（`phase="POST_PROCESS"`）；回执构造失败 `WRITE_RECEIPT_BUILD_FAILED`；其余裁决（未提交/矛盾/歧义）→ `POST_CONFIRM_REJECTED` 或评估器错误码，`phase="POST_PROCESS"` |

   - 仅 `end_turn`（`allow_post_confirm_controlled_result=True`）例外：二次确认后 `OK` 且评估器裁定 `ZERO_SIDE_EFFECT_REJECTED`（`BLOCKED`、`turn_ended=False`）时允许返回受控结果交 `TailSyncOperations` 产出 `BLOCKED_NOT_ENDED`，不转未决故障；其余 E4 写路由二次确认后一切未提交/拒绝均为 `confirmation_sent=True` 故障并隔离。
5. **令牌零外传、零落日志闭环**：
   - **内存**：令牌仅存当前协程局部变量（`confirm_args`、`confirm_dto`、局部脱敏列表），调用结束清空；`WriteConfirmationKernel` 实例只持有只增未决台账 `_unresolved`（`UnresolvedWriteRecord` 仅含脱敏 `command_id`、`tool_name`、`confirmation_sent`、`phase`、`reason_code`、`cancelled`，绝无令牌）。
   - **返回值/异常**：`_sanitize_execution_outcome` 对返回给调用方的 `McpToolCallOutcome` 副本全字段脱敏；`_sanitize_pydantic_model`/`redact_write_data`/`redact_write_text` 对敏感键（`confirm_token`、`authorization`、`api_key`、`token`、`secret`、`password` 等精确名/后缀/前缀）与运行期令牌精确值递归脱敏；`GameAdapterFaultError` 的 `code`/`message`/`details`/`to_dict()` 经 `normalize_write_fault`/`_build_write_fault_error` 全量脱敏；回执由 `build_committed_receipt`/`build_rejected_receipt` 构造并脱敏；写确认相关日志（`_log_sanitized`）仅输出工具名、风险域、错误码、确认位，经 `redact_write_text` 处理。
   - **纯 Layer 2 会话级 SDK 日志脱敏**：`AdapterState` 构造时建 `_SessionSdkLogFilter(config)`，持有配置静态凭据清单与脱敏重建策略；`AdapterState.call_tool` 首次下行前 `install()` 按身份挂载到 SDK 日志器白名单（`mcp.client.streamable_http`、`mcp.client.stdio`、`mcp.shared.jsonrpc_dispatcher`、`mcp.shared.dispatcher`、`client`、`httpx2`、`httpcore2.connection`、`httpcore2.http11`、`httpcore2.http2`、`httpcore2.proxy`、`httpcore2.socks`）；通过 `ContextVar(_SDK_LOG_OWNER)` 限定作用于本会话 Owner Task 及其子任务与无归属 SDK 日志，重写 `record.msg` 并清空 `exc_text`/`stack_info` 为占位符，仅保留日志级别；未装配内核重建策略前使用 `_hide_sdk_log` 隐藏整段内容；会话 Owner 真正结束后 `release_after_owner` 卸载，适配器被 GC 时 `weakref.finalize` 兜底。
   - **纯 Layer 2 操作级 SDK 日志脱敏**：`WriteConfirmationKernel.__init__` 向 `state._register_sdk_log_rebuilder(_rebuild_sdk_log)` 注册无状态重建策略；`execute_in_operation` 在首次调用、挑战校验与二次确认全程以 `_redact_sdk_write_logs(weakref.ref(操作敏感值列表), state._sdk_logs)` 临时挂载 `_WriteLogFilter`，在日志分发前经 `_rebuild_sdk_log` 按 SDK 固定语法重建：`httpx2` 仅保留方法、脱敏后配置端点摘要与状态码（端点仅取配置 URL，隐藏 userinfo/query/fragment，拒绝上游新地址）；`mcp.client.streamable_http` 消息仅保留 `jsonrpc=2.0`、纯数字请求 `id`、白名单 `method`、白名单工具名与白名单参数键名（`deal_spec`、`confirm_token`、`authorization`、`api_key`、`password`），绝不拼接原始载荷；随后以 `redact_write_text` 叠加操作级密钥（含运行期 `confirm_token`）精确遮盖；无法解析或格式化异常时整条替换为固定隐藏文案，确保运行期确认令牌不进入任何 SDK 日志、异常文本或堆栈输出，且不改变第三方库行为。

### 6.4 三态回执、故障严格二分（`P1-D5`）与未决写隔离恢复

#### 6.4.1 `CommandExecReceiptDTO` 与结算模型

`CommandExecReceiptDTO` 字段：`command_id: str`（非空、无内部空白，原样保留调用方指令关联 ID）、`ok: bool`、`side_effect_committed: bool = False`、`confirm_token_auto_consumed: bool = False`、`summary: str = ""`、`delta_observation: dict[str, Any] = {}`、`derived_pending_prompts: list[str] = []`、`error_code: str | None = None`、`error_message: str | None = None`、`new_turn_seq: int | None = None`（`>= 0`，拒 `bool`）。内部结算以 `WriteSettlementStatus` 三态表示：`COMMITTED`（已提交）、`ZERO_SIDE_EFFECT_REJECTED`（可证明零副作用拒绝）、`AMBIGUOUS_FAULT`（结果不明）；`WriteExecutionResult` 记录 `status`、`tool_name`、`confirmation_sent`、`confirm_token_auto_consumed`、`call_count`（0/1/2）、脱敏 `outcome`、`verdict` 与可选 `receipt`。

#### 6.4.2 三态回执与故障严格二分表（`P1-D5`）

| 类别 | 触发条件（穷举） | 返回形态与关键字段 | `confirmation_sent` | 缓存/隔离/后续 |
| :---: | :--- | :--- | :---: | :--- |
| ① 二次确认发出前本地/规则前拒 | 离线前检失败：`UNKNOWN_TOOL`、`INVALID_PARAMS`（含未知键、无落点引用、来源冲突、错类、字面量/类型非法、实体不可见/歧义/归属不符、`evaluate_only=True`、`deal_spec` 非法等）、`EMBEDDED_CONFIRM_TOKEN_FORBIDDEN`；内核本地前拒 `INVALID_WRITE_ARGUMENTS`/`NON_JSON_WRITE_ARGUMENTS`/`EMBEDDED_CONFIRM_TOKEN_FORBIDDEN`；首发 `READ_ONLY_BLOCKED`（合法，`error_code="READ_ONLY_MODE"`）；首发 `BUSINESS_REJECTED` 且错误码属 8 个零副作用证明码 | `CommandExecReceiptDTO(command_id=原值, ok=False, side_effect_committed=False, confirm_token_auto_consumed=False, summary="", delta_observation={}, derived_pending_prompts=[], error_code=..., error_message=..., new_turn_seq=None)` | 不发确认（`False`；回执无此字段） | 零 MCP 下行（前检/内核本地前拒）或 1 次受控拒绝下行（只读拦截/零副作用业务拒绝）；不失效缓存（`invalidate_cache=False`）；不写未决台账、不隔离；`command_id` 经可信边界校验（空白/敏感明文拒绝） |
| ② 明确成功 | 首发直接返回 `OK` 且严格核验/领域评估裁定 `COMMITTED`；或首发 `CONFIRM_REQUIRED` 经合法挑战校验后原工具原参数附令牌二次调用返回 `OK` 且裁定 `COMMITTED`（含升级 `post_confirm_hook` 成功） | `CommandExecReceiptDTO(command_id=原值, ok=True, side_effect_committed=True, confirm_token_auto_consumed=False（首发直接成功）或 True（二次确认成功）, summary=固定摘要, delta_observation=实测差异, derived_pending_prompts=实证待决项, error_code=None, error_message=None, new_turn_seq=None)` | 首发直接成功 `False`；二次确认成功 `True` | `state.invalidate()` 仅撤销视野与缓存（保留 `_turn`）；不隔离；`confirm_token_auto_consumed` **仅**二次确认成功时为 `True` |
| ③ 首发阶段故障 | 首次调用异常/超时/断连（`WRITE_FIRST_CALL_FAILED`）；首发回包容器或工具名非法（`WRITE_FIRST_OUTCOME_INVALID`）；未知受控态（`WRITE_FIRST_OUTCOME_UNKNOWN`）；首发 `READ_ONLY_BLOCKED`/`BUSINESS_REJECTED` 载荷损坏（`WRITE_READ_ONLY_PAYLOAD_INVALID`/`WRITE_BUSINESS_ERROR_PAYLOAD_INVALID`）；首发业务拒绝码不在零副作用证明集（故障码取报告码，含 `LUA_EXECUTION_ERROR`/`LUA_RPC_ERROR`）；`CONFIRM_REQUIRED` 挑战载荷非法（`WRITE_CONFIRM_OUTCOME_INVALID`/`WRITE_CONFIRM_NON_JSON_PAYLOAD`/`WRITE_CONFIRM_INCOMPLETE`/`WRITE_CONFIRM_FIELD_INVALID`/`WRITE_CONFIRM_STRICT_FAILED`/`WRITE_CONFIRM_MISMATCH`）；首发 `OK` 严格核验失败（`WRITE_OK_OUTCOME_INVALID`/`WRITE_OK_NON_JSON_PAYLOAD`/`WRITE_OK_STRICT_FAILED`/`WRITE_OK_MISMATCH`）；评估器异常/非法/未提交（`WRITE_EVALUATOR_FAILED`/`WRITE_VERDICT_INVALID`/`WRITE_SUCCESS_FIELD_MISSING`/`WRITE_SUCCESS_FLAG_INVALID`/`WRITE_SETTLE_TIMED_OUT`/`WRITE_EXECUTION_UNCONFIRMED`/`WRITE_OUTCOME_CONTRADICTORY`/`WRITE_DOMAIN_VALIDATION_FAILED`）；钩子/回执构造失败（`WRITE_POST_HOOK_FAILED`/`WRITE_RECEIPT_BUILD_FAILED`）；首发取消（重抛 `CancelledError`，台账 `cancelled=True`） | **抛 `GameAdapterFaultError`**：`fault.confirmation_sent=False`、`fault.retryable=False`，保留 `tool_name`、故障码与脱敏 `details`（`phase` 为 `FIRST_CALL` 或 `POST_PROCESS`）；无回执 | `fault.confirmation_sent=False`：仅表明二次确认未发出，**不能据此断言未写** | `state.invalidate()`；向共享只增未决台账登记 `UnresolvedWriteRecord(confirmation_sent=False, phase="FIRST_CALL"/"POST_PROCESS", cancelled=...)` 并隔离；异常链切断；零自动重放 |
| ④ 二次确认发起期间或之后的任何故障 | 二次调用发起后一切异常/超时/断连/EOF（`WRITE_CONFIRM_CALL_FAILED`）；二次回包容器或工具名非法（`WRITE_CONFIRM_OUTCOME_INVALID`）；重复索令（`CONFIRMATION_REPEATED_CHALLENGE`，零第三次调用）；确认后只读拦截（`POST_CONFIRM_READ_ONLY_BLOCKED`）；确认后业务拒绝（报告码或 `POST_CONFIRM_BUSINESS_REJECTED`）；未知受控态（`WRITE_CONFIRM_OUTCOME_UNKNOWN`）；确认后 `OK` 核验/评估/钩子/回执失败（`WRITE_OK_*`、`WRITE_EVALUATOR_FAILED`、`WRITE_VERDICT_INVALID`、`WRITE_POST_HOOK_FAILED`、`WRITE_RECEIPT_BUILD_FAILED`）或未提交/矛盾/歧义（`POST_CONFIRM_REJECTED` 或评估器错误码）；`UPGRADE_EVIDENCE_CONFLICT`（保留实际确认位）；二次调用中协程取消（重抛脱敏 `CancelledError`，台账 `cancelled=True`） | **抛 `GameAdapterFaultError`**：`fault.confirmation_sent=True`、`fault.retryable=False`，`phase` 为 `CONFIRM_CALL`（`POST_PROCESS` 为确认后处理阶段） | `fault.confirmation_sent=True` | `state.invalidate()`；未决台账登记 `confirmation_sent=True` 记录并隔离；**零自动重放、零第三次调用**；交上游只读复核对账，未对账前一切后续实际写入口被 `UNRESOLVED_WRITE_ISOLATED` 阻断 |

入口与守卫边界说明：`execute_command` 的非 `AtomicGameCommandDTO` 入参抛 `ValueError`（非回执）；`operation()` 入场拒绝（`ADAPTER_UNAVAILABLE`/`STALE_BRANCH`）以及入场后先执行的 `assert_not_isolated`（`UNRESOLVED_WRITE_ISOLATED`，`confirmation_sent` 取共享台账是否曾有已发确认、`retryable=False`）均为故障而非回执，且发生在本地前拒之前（隔离状态下即使参数本身会被前拒也先报隔离故障）。`end_turn_and_wait_sync` 的 `end_turn` 提交同样适用本表 ③/④ 的确认位二分与隔离规则（`phase` 记录 `FIRST_CALL`/`CONFIRM_CALL`/`POST_PROCESS`，取消 `cancelled=True`）。

#### 6.4.3 未决写隔离、对账与故障恢复

- **只增脱敏台账**：`WriteConfirmationKernel.unresolved_writes` 返回 `tuple[UnresolvedWriteRecord, ...]` 不可变快照，`is_isolated` 表示是否存在任何未决记录；记录字段 `command_id: str | None`（脱敏，命中敏感或非法时为 `None`）、`tool_name: str`、`confirmation_sent: bool`、`phase: Literal["FIRST_CALL","CONFIRM_CALL","POST_PROCESS"]`、`reason_code: str`、`cancelled: bool = False`；绝不存储令牌。
- **隔离守卫**：存在未决记录时 `assert_not_isolated` 以 `UNRESOLVED_WRITE_ISOLATED` 拒绝一切实际写入口——E4 全部 26 路 `execute_command`（先于前检，`tool_name` 取请求工具名）与 E5 `end_turn_and_wait_sync`（`tool_name="end_turn"`）共享同一台账；故障 `confirmation_sent` 为台账中任一记录曾发确认（`any(confirmation_sent)`），`details` 含 `unresolved_count`、`latest_tool_name`、`latest_phase`、`latest_reason_code`、`latest_confirmation_sent`、`latest_cancelled` 与脱敏 `latest_command_id`，消息与详情递归脱敏，`retryable=False`。
- **取消保留未决事实**：`asyncio.CancelledError` 在首次或二次调用/后处理期间触发时立即失效缓存、登记 `cancelled=True` 未决记录（确认位按当时阶段）并脱敏重抛；不得吞取消，也不得自动重放。E5 已提交处于 `WAITING` 的等待/补读阶段取消不进入内核未决台账（`end_turn` 已结算），记录保持 `WAITING` 可续等（§5.4.5）。
- **只读对账不被锁死**：未决隔离只阻断写下行；只读查询（`scan_turn_blockers`、`sync_turn_context`、`get_tactical_candidates`、通道 B 只读工具及快照测试扩展）仍可用于核对游戏态，确认原写是否结算；已确认写之后的后处理/补读故障同样保留真实 `confirmation_sent=True`，不降级为 `False`。
- **零自动重放与唯一受控恢复**：适配器绝不自动重试、重放未决指令或透明重连复活会话；`FAULTED` 或关闭后调用快速 `ADAPTER_UNAVAILABLE`。唯一恢复路径为外层先依据只读对账结果核实原写是否结算（未决期间禁止带着未决写重发），随后 `aclose()` 回收旧 bundle 并显式 `create_game_adapter(...)` 重建新 bundle，重新 `sync_turn_context(...)` 后方可继续读写（§2.5.6）。适配器不替上游核销或释放任何授权账本，对账结论与后续授权处置由 `agent_graph`/控制面负责。

---

## 7. 通道 B 双角色只读工具目录、局部图、外交询价与隔离语义

> 本章覆盖通道 B（`AgentReadOnlyToolsPort`，由 `AgentReadOnlyToolsAdapter` 实现并经 `GameAdapterBundle.readonly_tools_port` 暴露）的 `list_tool_specs`（同步）与 `invoke_tool`（异步）两项方法，以及其背后的 `layer2_read_*` 目录/参数/投影/回执、`layer2_local_map` 局部图扩展与 `layer2_deal_eval*` 外交询价扩展。通道 B 遵循 `P1-D4`：`TIER1_ADVISOR` 与 `TIER2_CHIEF` 共享完全相同的 27 项纯游戏域只读工具（25 项 M2 原生只读 + `inspect_local_map` + `evaluate_diplomatic_deal`），逐次校验角色、工具名、局号/回合号、参数与短码；白名单之外的一切工具名（含全部原生写工具、`end_turn`、快照/切 LIVE 与编排虚拟工具）在进入操作锁与任何 MCP 下行之前即被拒绝。

### 7.1 共享全量白名单策略、独立副本与角色校验

- **角色白名单**：`layer2_read_tools.ALLOWED_READ_ROLES = ("TIER1_ADVISOR", "TIER2_CHIEF")`。两角色不做差异裁剪，`list_tool_specs(role)` 返回完全相等的 27 项 `ToolSpecDTO`（序 1–25 为原生目录顺序，序 26–27 为扩展，按扩展名升序排列：`evaluate_diplomatic_deal`、`inspect_local_map`）；名称无重复。
- **封闭 JSON Schema**：每项 `parameters_json_schema` 顶层均为 `type: "object"` 且 `additionalProperties: false`；逐键保留 `required`、可空（`type` 数组含 `"null"`）、类型、`enum`/`const`、范围（`minimum`/`exclusiveMinimum`/`maximum`/`exclusiveMaximum`/`minItems`/`maxItems`/`uniqueItems`）、`default`、`anyOf`/`oneOf`/`if`/`then` 与嵌套 `items` 的封闭对象约束；调用时使用同一套 `ReadParamRule` 规则复验，而非只交 Schema 给模型。
- **独立深副本**：`list_tool_specs` 每次调用由 `build_native_specs()` 新建 25 份原生规格，并对已注册扩展规格执行 `model_copy(deep=True)`；调用方就地清空或篡改 `parameters_json_schema`、名称、描述或列表顺序，均不影响内部注册表、其他在手副本或另一角色后续列举结果。
- **纯本地零下行**：列举只读取本地静态目录与构造期冻结的扩展规格，不访问 `AdapterState` 会话、不启动 MCP 进程、不发任何 MCP 请求；在同步之前、会话 `IDLE` 或关闭后仍可正常列举（每次 27 项）。
- **扩展注册约束**（`_register_extensions`，工厂构造期）：仅允许名称集合 `ALLOWED_EXTENSION_NAMES = {"inspect_local_map", "evaluate_diplomatic_deal"}`，不得与 25 项原生名重名或重复；非空时必须成对注册；扩展规格须为 `ToolSpecDTO` 且 `name` 与声明一致、处理器须为协程函数、Schema 须可 `json.dumps(allow_nan=False)` 且通过 `validator_for(schema).check_schema(schema)`；否则抛 `ValueError`。`create_game_adapter` 固定注册 `InspectLocalMapExtension()` 与 `EvaluateDiplomaticDealExtension()` 两项。

| 方法 | 同步/异步 | 非法角色（`role` 不属于 `TIER1_ADVISOR`/`TIER2_CHIEF`） | 备注 |
| :--- | :---: | :--- | :--- |
| `list_tool_specs(role)` | 同步 | 抛 `ValueError("角色无权列举只读工具。")` | 合法角色返回 27 项独立副本，纯本地 |
| `invoke_tool(role, tool_call, *, game_id, turn_number)` | 异步 | **不抛异常**：返回 `ReadOnlyToolResultDTO(ok=False, is_infra_fault=False, fault=None)`，`content_text="[INVALID_ROLE] 角色无权调用只读工具。\n纠偏建议：请使用一级顾问或二级主策角色。"` | 角色检查之前先做 `tool_call` 标识校验：非 `ToolCallDTO`、或 `call_id`/`tool_name` 为空/含任意空白，抛 `ValueError`（见 §7.5.2、§8.5） |

> 说明：`invoke_tool` 对非法角色的双假自愈回执与 `list_tool_specs` 抛 `ValueError` 形成有意区分（设计 §5.1：「非法角色列举抛 `ValueError`，调用则给自愈回执」）。`list_tool_specs` 的 27 项顺序（实测）：1–25 见 §7.2 表，26 `evaluate_diplomatic_deal`，27 `inspect_local_map`。

### 7.2 25 项 M2 原生只读工具速查表

原生目录位于 `layer2_read_catalog.py`（`NATIVE_READ_TOOL_NAMES`，25 项，顺序固定）；`layer2_read_catalog._check_catalog()` 在导入期断言数量为 25、互不重复且不包含 `end_turn`、`save_turn_snapshot`、`load_turn_snapshot`、`switch_to_live`、`inspect_local_map`、`evaluate_diplomatic_deal`、`get_heartbeat`、`get_end_turn_status`。下表「原样参数」以 `ToolSpecDTO.parameters_json_schema` 实测为准（`*` 表示必填；`entity` 槽位的短码兼容见 §7.2.1）；所有工具顶层均 `additionalProperties: false`，未在表中列出的参数一律报 `UNKNOWN_PARAMETER`。

| 序 | 工具名 | 参数（类型、必填、默认值/约束） | 响应模型 | 用途（目录描述原文）与特化规则 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `get_turn_overview` | 无参数 | `TurnOverviewDTO` | 只读查询当前回合态势、己方单位与城市，以及视野内的敌军。 |
| 2 | `get_unit_context_and_candidates` | `unit_id*`: integer \| string（实体槽 `OUR_UNIT`）；`radius`: integer = `3` | `UnitTacticalContextDTO` | 查询指定己方单位周边地块、合法行动与战损预估，单位情报受当前视野限制。 |
| 3 | `get_bridge_status` | `include_end_turn_status`: boolean = `true` | `BridgeStatusDTO` | 仅返回回合序号与按需请求的结束回合阻塞信息，不含路径、运行模式、会话、心跳或运维信息。**白名单裁剪见 §7.2.4**。 |
| 4 | `wait_for_next_turn` | `timeout_sec`: number = `1.0`（`> 0` 且 `<= 5`）；`after_turn_seq`: integer \| null = `null`（`>= 0`）；`interrupt_on_diplo_prompt`: boolean = `true`（`const: true`） | `NextTurnSyncResultDTO` | 只读等待下一回合或外交来访，最多等待 5 秒。无结束权或确认权，不消费 A 收尾进度。**B 通道限时规格见 §7.2.4**。 |
| 5 | `get_empire_intel` | `scope`: string = `"ALL"`（枚举 `ALL`、`ECONOMY`、`VISIBILITY`）；`include_details`: boolean = `false` | `EmpireIntelDTO` | 按范围查询己方经济、资源与视野内的敌情，可选财政和资源明细。 |
| 6 | `get_city_detail` | `city_id*`: integer \| string（实体槽 `OUR_CITY`）；`include_purchasable`: boolean = `true` | `CityDetailDTO` | 查询指定己方城市的产出、建筑、城防炮击目标和可选购买报价。 |
| 7 | `get_progression_options` | `scope`: string = `"ALL"`（枚举 `ALL`、`RESEARCH`、`POLICY`、`UNIT_PROMOTIONS`）；`unit_id`: integer \| string \| null = `null`（可选实体槽 `OUR_UNIT`）；**条件必填**：`scope == "UNIT_PROMOTIONS"` 时 `unit_id` 必须非 `null`（Schema `if`/`then`） | `ProgressionOptionsDTO` | 只读查询科技、社会政策与己方单位晋升。scope 为 UNIT_PROMOTIONS 时必须传入非空 unit_id。 |
| 8 | `get_city_production_options` | `city_id*`: integer \| string（实体槽 `OUR_CITY`）；`include_unavailable`: boolean = `true` | `CityProductionOptionsDTO` | 只读查询单座己方城市的生产候选、队列和可选不可用原因。 |
| 9 | `get_city_citizens` | `city_id*`: integer \| string（实体槽 `OUR_CITY`） | `CityCitizensDTO` | 只读查询单座己方城市的市民、专家与地块分配。 |
| 10 | `get_pending_city_capture` | 无参数 | `PendingCityCaptureDTO` | 查看当前待决的城市占领与候选处置，无权处置城市。 |
| 11 | `get_diplomacy_overview` | `include_tradeable`: boolean = `true`；`include_current_deals`: boolean = `true` | `DiplomacyOverviewDTO` | 查看已遇存活主要文明的外交关系与条约，可选报价池和生效交易。 |
| 12 | `get_pending_diplo_prompt` | 无参数 | `PendingDiploPromptDTO` | 只读查看当前外交来访弹窗与候选回应。 |
| 13 | `get_city_states_overview` | 无参数 | `CityStatesOverviewDTO` | 只读查看已遇城邦的关系、影响力与已知任务。 |
| 14 | `get_religion_overview` | 无参数 | `ReligionOverviewDTO` | 只读查看己方信仰、当前宗教状态与可用选项。 |
| 15 | `get_ideology_and_special_choices` | 无参数 | `IdeologyAndSpecialChoicesDTO` | 只读查看己方意识形态状态与当前待决的特殊选择。 |
| 16 | `get_trade_routes_overview` | `unit_id`: integer \| string \| null = `null`（可选实体槽 `OUR_UNIT`） | `TradeRoutesOverviewDTO` | 查看己方商路槽位与现行商路。指定己方空闲商队或货船可查看合法路线报价与可换母城。 |
| 17 | `get_espionage_overview` | 无参数 | `EspionageOverviewDTO` | 只读查看己方间谍及其可见的行动和目标信息。 |
| 18 | `get_world_congress_overview` | 无参数 | `WorldCongressOverviewDTO` | 只读查看当前世界议会、提案、表决与已知决议。 |
| 19 | `get_culture_and_tourism_overview` | 无参数 | `CultureTourismOverviewDTO` | 只读查看文化、旅游、巨作及可见的影响力进度。 |
| 20 | `get_victory_and_demographics` | 无参数 | `VictoryDemographicsDTO` | 只读查看可见的胜利进度和人口统计。 |
| 21 | `get_game_metadata` | 无参数 | `GameMetadataDTO` | 只读查看地图尺寸、游戏速度等本局基础信息。 |
| 22 | `get_explored_map` | `page`: integer = `1`（`>= 1`）；`page_size`: integer = `200`（`1..400`）；`x1`、`y1`、`x2`、`y2`: integer \| null = `null`（**四者须全部非空或全部为 `null`**，Schema `anyOf`）；`only_visible`: boolean = `false` | `ExploredMapDTO` | 分页查询已探索地块，可限制为当前可见地块。矩形窗口的四个坐标须全部非空或全部留空。 |
| 23 | `get_notifications` | 无参数 | `NotificationsDTO` | 只读查看当前玩家收到的游戏通知。 |
| 24 | `get_tech_tree` | 无参数 | `TechTreeDTO` | 只读查看科技树及依赖，供研究规划使用。 |
| 25 | `preview_unit_path` | `unit_id*`: integer \| string（实体槽 `OUR_UNIT`）；`targets*`: array（`minItems: 1`、`maxItems: 16`），元素为 `additionalProperties: false` 对象：`target_x*`: integer、`target_y*`: integer、`label`: string \| null = `null`；`ignore_friendly_blocking`: boolean = `true` | `PreviewUnitPathResultDTO` | 只读预估己方单位到 1 至 16 个目标格的路线与到达回合，未探索目标的可达性未知。结果按输入顺序保序、保重复。 |

#### 7.2.1 实体槽短码兼容覆盖（7 个槽位）

M2 原生签名中的 7 个实体 ID 槽在 B 通道规格中放开为「原生整数或短码/语义串」，其余类型与约束保持不变：

| 工具 | 槽位 | 期望类别 | 必填/可空 | 缓存前置 |
| :--- | :--- | :---: | :---: | :--- |
| `get_unit_context_and_candidates` | `unit_id` | `OUR_UNIT` | 必填 | 是 |
| `get_city_detail` | `city_id` | `OUR_CITY` | 必填 | 是 |
| `get_progression_options` | `unit_id` | `OUR_UNIT` | 可选，可空（默认 `null`） | 仅非空传入时解析 |
| `get_city_production_options` | `city_id` | `OUR_CITY` | 必填 | 是 |
| `get_city_citizens` | `city_id` | `OUR_CITY` | 必填 | 是 |
| `get_trade_routes_overview` | `unit_id` | `OUR_UNIT` | 可选，可空（默认 `null`） | 仅非空传入时解析 |
| `preview_unit_path` | `unit_id` | `OUR_UNIT` | 必填 | 是 |

- **Schema 类型**：必填实体槽 `type: ["integer", "string"]`；可选实体槽 `type: ["integer", "string", "null"]` 且 `default: null`。
- **解析规则**（`layer2_read_params._resolve_entity`）：非空字符串或严格整数经 `resolve_target(state, ref, "UNIT"/"CITY", required_kind=OUR_UNIT/OUR_CITY, owner_id=cache.overview.active_player_id)` 解析为**当前有效视野内唯一的我方实体**，并再次核对 `cache.observations` 中存在同 `EntityKey` 且 `visibility == "VISIBLE"` 的观察；接受当前短码（如 `U1`、`C1`，大小写按注册表规则）、当前或旧语义串、M2 复合串及严格非负原生整数。解析成功后**下传原生整数 ID**（`int`），不再下传短码；可选槽为 `null` 时原样下传 `null`，不要求缓存也不解析实体。
- **拒绝**：空白字符串、未命中、歧义、类别不符（如把 `C1` 传给 `unit_id`）、非当前活跃玩家归属、已阵亡/退入迷雾或非 `VISIBLE` 观察，一律 `INVALID_ENTITY_REFERENCE`；解析所需视野缺失/失效为 `READ_CACHE_REQUIRED`；`bool`/`float`/其他 JSON 类型为 `INVALID_PARAMETER_TYPE`。

#### 7.2.2 参数校验、默认值补齐与错误码

`prepare_native_arguments` 在执行任何 MCP 调用之前按目录规则完成全部本地校验，并返回**补齐默认值后的全新原生参数字典**（例如 `get_explored_map` 未传时下传 `page=1, page_size=200, x1=y1=x2=y2=None, only_visible=False`；`preview_unit_path` 下传 `ignore_friendly_blocking=True`；`get_bridge_status` 下传 `include_end_turn_status=True`；`wait_for_next_turn` 下传 `timeout_sec=1.0, after_turn_seq=None, interrupt_on_diplo_prompt=True`）。校验顺序：外层 `Mapping` 复制 → 纯 JSON 校验（深度/循环/非有限浮点/非原生容器）→ 任意层禁止 `confirm_token` 类键 → 封闭对象字段与未知键 → 必填缺失 → 逐字段严格类型/取值/范围/嵌套目标 → 成组字段与条件必填 → 实体槽解析。

| 错误码（`ReadParamValidationError`，进入 `ReadOnlyToolResultDTO` 自愈拒绝） | 触发条件 |
| :--- | :--- |
| `INVALID_PAYLOAD` | 参数非纯 JSON（自定义对象、非字符串键、非有限浮点数、循环引用等） |
| `FORBIDDEN_CONFIRM_TOKEN` | 参数任意层级出现 `confirm_token` 类键（含大小写/驼峰/空白变体）；只读参数禁止携带确认令牌 |
| `UNKNOWN_PARAMETER` | 顶层或嵌套目标对象出现工具规格未声明的字段 |
| `MISSING_PARAMETER` | 缺少必填字段；或条件必填（`scope == "UNIT_PROMOTIONS"` 且 `unit_id is None`）不满足 |
| `INVALID_PARAMETER_TYPE` | 严格类型不符：`int` 拒绝 `bool`/`float`；`float` 仅接受非布尔 `int`/`float`；`bool` 仅接受纯 `bool`；`str`/`literal` 仅接受 `str`；实体槽仅接受 `int`/`str`；`targets` 仅接受原生 `list` 且逐项为原生 `dict` |
| `INVALID_PARAMETER_VALUE` | `literal` 不在枚举取值；或 `const` 不满足（`interrupt_on_diplo_prompt` 必须为 `True`，`False` 拒绝） |
| `OUT_OF_RANGE` | 数值越界（`timeout_sec <= 0` 或 `> 5`、`page < 1`、`page_size` 不在 `1..400`、`after_turn_seq < 0`、`targets` 数量不在 `1..16` 等） |
| `INCOMPLETE_PARAMETER_GROUP` | `get_explored_map` 的 `x1`、`y1`、`x2`、`y2` 部分非空、部分为空 |
| `INVALID_ENTITY_REFERENCE` | 实体槽空白、未命中、歧义、类别/归属不符或不在当前可见观察 |
| `READ_CACHE_REQUIRED` | 解析必填或非空实体槽时当前回合视野不可用/已失效；纠偏提示先调用 `sync_turn_context` |

> 上述错误一律转化为 `ReadOnlyToolResultDTO(ok=False, is_infra_fault=False, fault=None)` 自愈拒绝（含 `[CODE]` 与「纠偏建议」），零 MCP 下行、零状态变更。`arguments` 为空 `None` 或非 `Mapping` 时由 `invoke_tool` 直接以 `INVALID_ARGUMENTS` 拒绝（不进入目录校验）。

#### 7.2.3 回包投影、请求关联与跨回合观察

1. **单次只读调用**：在 `AdapterState.operation()` 共享锁内与回合校验通过后，以 `state.call_tool(name, native_args, expected_model=definition.expected_model, confirmation_sent=False, timeout_sec=timeout)` 发起**恰好一次**下行；仅 `wait_for_next_turn` 显式设置传输超时 `timeout_sec + 2.0`（`_WAIT_TRANSPORT_MARGIN_SEC = 2.0`），其余为默认 `default_call_timeout_sec`（默认 30.0s）。任何只读调用都不携带 `confirm_token`、不触发二次确认。
2. **受控态分派**（`project_native_result`）：回包工具名必须与请求一致，否则 `MCP_PROTOCOL_PAYLOAD_CORRUPTED` 故障回执；`BUSINESS_REJECTED`/`READ_ONLY_BLOCKED` → 保留业务码与脱敏消息的自愈拒绝（`READ_ONLY_MODE` 取 `blocked_by`）；`CONFIRM_REQUIRED` → **意外索令**，记 `UNEXPECTED_CONFIRM_REQUIRED` 故障回执（令牌仅纳入局部脱敏集，不消费、不回显）；`OK` 但模型类型或原始载荷类型不符、未知受控态 → `MCP_PROTOCOL_PAYLOAD_CORRUPTED`。
3. **通用投影**：除 §7.2.4 两项特化工具外，成功回执输出 `expected_model.model_dump(mode="json")`（脱敏后 JSON 文本），`new_image_ref=None`、`local_short_codes=[]`；`_check_request` 逐项核对回显与请求关联：`get_unit_context_and_candidates` 核对 `unit.unit_id == 请求 unit_id`；`get_city_detail` 核对 `city.city_id == 请求 city_id`；`get_city_production_options`/`get_city_citizens` 核对 `city_id`；`get_trade_routes_overview` 在请求单位非空时核对 `queried_unit_id == 请求 unit_id`；`preview_unit_path` 核对 `unit_id`、`ignore_friendly_blocking`、`len(results) == len(targets)` 及逐项 `target_x`/`target_y`/`label` 严格相等（类型和值均须一致）。不符即 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`。
4. **跨回合观察**：回包原始字段（`raw_payload`）仅当值为严格 `int`（非 `bool`）时参与推进判定：

| 类别 | 工具 → 原始字段 | 判定 |
| :--- | :--- | :--- |
| 权威回合号（`_AUTHORITATIVE_TURN_FIELDS`） | `get_turn_overview` → `turn_number`；`get_game_metadata` → `current_turn`；`wait_for_next_turn` → `overview.turn_number` | 小于已同步回合号 → 协议故障 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`；大于已同步回合号 → `turn_advanced_observed=True` |
| 观察回合号（`_OBSERVATION_TURN_FIELDS`） | `get_diplomacy_overview` → `turn`；`get_pending_diplo_prompt` → `turn`；`get_city_states_overview` → `turn`；`get_victory_and_demographics` → `current_turn`；`get_notifications` → `turn_number` | 仅当大于已同步回合号时 `turn_advanced_observed=True`；不因倒退报故障 |

观察到推进时，`invoke_tool` 在该次调用收尾前执行 `state.invalidate()`（仅撤销视野缓存，保留 A 通道 `WAITING` 续等所需的 `TurnIdentity`），并在以 `AdapterState` 为弱键的 `_OBSERVED_STALE_TURNS` 记下旧回合身份；此后以旧身份再次调用 B 通道将返回自愈拒绝 `TURN_STALE_RESYNC_REQUIRED`（提示重新 `sync_turn_context`），同步发布新的回合身份后自动清除过期标记。

#### 7.2.4 两项特化裁剪工具

- **`get_bridge_status`（字段裁剪，`ProjectionKind.BRIDGE_STATUS`）**：
  - 原始回包必须包含严格非负 `int`（非 `bool`）的 `turn_overview_auto_seq`，否则 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`；投影结果**恒含** `{"turn_overview_auto_seq": seq}`。
  - 仅当请求 `include_end_turn_status is True` 时附加 `end_turn_status`：原样字段为 `None` 时输出 `null`；为对象时须通过 `EndTurnStatusDTO.model_validate(..., strict=True)` 并递归剔除运维键（`_OPERATIONAL_KEYS`：`runtime_mode`、`connected`、`read_only`、`active_session_id`、`session_id`、`db_path`、`snapshot_path`、`heartbeat`、`ping`），不符即 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`；`include_end_turn_status is False` 时输出恰为 `{"turn_overview_auto_seq": seq}`。
  - 桥接的路径、运行模式、会话标识、心跳、ping 等一切运维/诊断字段一律不进入回执；该工具不参与跨回合推进观察（`turn_advanced_observed=False`）。
- **`wait_for_next_turn`（B 通道限时只读规格，`ProjectionKind.WAIT_NEXT_TURN`）**：
  - B 规格覆盖 M2 默认值：`timeout_sec` 默认 **`1.0`**、开闭区间 **`(0, 5]`**（`> 0` 且 `<= 5`，接受非布尔 `int`/`float`，下传时保持数值）；`after_turn_seq` 可空严格非负整数（默认 `null`）；`interrupt_on_diplo_prompt` 默认 `true` 且 `const: true`，显式 `false` 报 `INVALID_PARAMETER_VALUE`；未知参数与越界在发令前拒绝（零下行）。
  - 传输超时 `timeout_sec + 2.0`；单次 `call_tool(..., confirmation_sent=False)`；工具描述明确「只读等待下一回合或外交来访，最多等待 5 秒。无结束权或确认权，不消费 A 收尾进度。」——不调用 `end_turn`、不发起/核销确认令牌、不读取或清除 A 通道 `TailSyncOperations` 的 `WAITING`/`READY` 记录，也不以 A 的收尾基线判定合法性。
  - 回包校验：原始载荷必须含严格 `bool` 的 `synced` 与 `interrupted_by_diplo_prompt`、非负有限数值 `waited_ms`、显式键 `turn_seq`（`None` 或非负严格 `int`）；`synced=True` 时不得同时 `interrupted=True` 或缺少 `overview`；未中断且给出基线/序号时 `synced` 必须等于 `(turn_seq > after_turn_seq)`；任一矛盾/缺失/类型不符 → `MCP_PROTOCOL_PAYLOAD_CORRUPTED` 故障回执（不伪造成合法心跳）。
  - 投影白名单：仅保留 `synced`、`turn_seq`、`waited_ms`、`interrupted_by_diplo_prompt`，并在原回包存在时附加经严格 DTO 校验并剔除运维键的 `overview`（`TurnOverviewDTO`）与 `pending_diplo_prompt`（`PendingDiploPromptDTO`）；其余运行模式/路径/运维字段丢弃。`overview.turn_number > 已同步回合号` 视为观察到推进（隔离旧视野与旧 B 回合身份，但不破坏 A 的续等身份与基线；A 可用原基线继续 `end_turn_and_wait_sync`）。
  - 合法未推进（`synced=False`、未被外交中断、序号未前进）是正常成功回执，不是故障；真实传输超时（如 `MCP_CALL_TIMEOUT`）走基础设施故障回执。

### 7.3 扩展只读工具一：`inspect_local_map`（局部态势图）

`InspectLocalMapExtension`（`layer2_local_map.py`）复用 `PerceptionService.inspect_local_map` 与当前回合视野/资产端口/分页逻辑，向两级顾问提供局部缩放与战术高亮看图。

#### 7.3.1 工具规格与全部参数

`description`：「按可见实体或地图坐标查看局部态势图，可选战术图层和地块刷新。」顶层 `additionalProperties: false`。参数如下（Schema 未给字段描述，含义按实现与设计 §5.2）：

| 参数 | Schema 类型 | 默认值 | 约束与语义 |
| :--- | :--- | :---: | :--- |
| `anchor_ref` | `["string", "integer"]` | 无 | 以当前回合可见实体为视口中心；与 `center_x`/`center_y` 二选一（见 `oneOf`） |
| `center_x` | `integer` | 无 | 视口中心横坐标；必须与 `center_y` 同时给出且不与 `anchor_ref` 共存 |
| `center_y` | `integer` | 无 | 视口中心纵坐标；同上 |
| `radius` | `integer` | `6` | `minimum: 0`（半径非负；拒绝 `bool`/`float`） |
| `zoom_scale` | `number` | `1.0` | `exclusiveMinimum: 0`（正有限缩放倍率；NaN/Inf 等非有限值报 `INVALID_MAP_ARGUMENTS`，过大整数溢出或类型/范围非法报 `INVALID_MAP_PARAMETER`） |
| `overlays` | `array[string]` | `[]` | 元素限于 8 类 `TacticalOverlayEnum`（见 §4.3.3）；`uniqueItems: true` 不得重复 |
| `refresh_tiles` | `boolean` | `false` | `false` 使用同局同回合缓存重绘（零 MCP 下行）；`true` 按窗口分页刷新地块 |
| `focus_refs` | `array[string \| integer]` | `[]` | 焦点实体引用列表；逐项按当前可见实体解析并转为短码，映射 `TacticalOverlayInput.focus_short_codes` |
| `threat_coords` | `[integer, integer][]` | 未提供（`None`） | 每项为恰含 2 个严格整数的数组；映射同名叠加输入 |
| `range_coords` | `[integer, integer][]` | 未提供（`None`） | 同上 |
| `reachable_coords` | `[integer, integer][]` | 未提供（`None`） | 同上 |
| `path_coords` | `[integer, integer][]` | 未提供（`None`） | 同上；**保留输入顺序与重复节点**（有序路径） |
| `zoc_coords` | `[integer, integer][]` | 未提供（`None`） | 同上 |
| `focus_coords` | `[integer, integer][]` | 未提供（`None`） | 同上（明示坐标焦点） |

- **`oneOf` 双锚点互斥**：仅提供 `anchor_ref`（不得同时给出 `center_x` 或 `center_y`），或同时提供 `center_x` 与 `center_y`（不得同时给出 `anchor_ref`）；两者都缺、只给一个中心坐标、或两者并传，一律 `INVALID_MAP_ANCHOR`。
- **8 类 `TacticalOverlayEnum`**（枚举数组顺序）：`SHORT_CODE_BADGES`、`THREAT_AND_RANGE`、`MOVEMENT_AND_PATH`、`ZOC_HIGHLIGHT`、`RESOURCE_MARKERS`、`YIELD_ICONS`、`BORDER_AND_FOG`、`FOCUS_TARGETS`。`overlays=[]` 表示不请求任何图层。
- **坐标字段**：6 个坐标数组成对校验，每对元素必须均为严格整数（`1.0`、`True` 等拒绝 `INVALID_MAP_PARAMETER`）；字段自身不可为 `null`（未提供即不出现该键，对应 `TacticalOverlayInput` 的 `None`＝「未提供」，显式 `[]`＝「已知空集」）。`path_coords` 原样保序保重复；其余坐标集合由 `TacticalOverlayInput` 排序去重。
- **视口 DTO**：以中心、`radius`、`zoom_scale`、`overlays` 构造 `MapViewportSpecDTO`（`is_full_overview=False`、`width_px=1280`、`height_px=720`；Schema 不接受 `width_px`/`height_px`/`is_full_overview` 覆盖，传入即 `UNKNOWN_PARAMETER`）。

#### 7.3.2 校验顺序、锚点与可见性

`InspectLocalMapExtension.invoke_in_operation` 在 `invoke_tool` 已持有共享操作锁并通过角色、工名与回合校验后执行；顺序如下（任一步失败均不发 MCP 请求、不渲染、不写资产）：

1. `state.require_operation("inspect_local_map")` 核对操作归属；
2. 参数净化与 Schema 校验（`_prepare_arguments`）：纯 JSON 与原生 `dict` 检查失败 → `INVALID_MAP_ARGUMENTS`；任意层 `confirm_token` → `FORBIDDEN_CONFIRM_TOKEN`；按严格整数类型检查器运行 JSON Schema：`oneOf` 失败 → `INVALID_MAP_ANCHOR`，未知键 → `UNKNOWN_PARAMETER`，其他类型/枚举/范围/数组约束失败 → `INVALID_MAP_PARAMETER`；补齐默认值并把 `zoom_scale` 归一为 `float`；
3. 缓存门卫 `_require_current_cache`：要求当前视野缓存有效，且 `(cache.game_id, cache.turn_number, cache.turn_seq)` 与当前回合身份一致、`(resolver.current_game_id, resolver.current_turn)` 与回合一致，否则 `READ_CACHE_REQUIRED`（提示先 `sync_turn_context`）；
4. 锚点解析：若提供 `anchor_ref`，经 `_visible_entry` 以 `resolve_target(state, ref, "ANY")` 在当前可见注册表中唯一解析（可为任一类别的已登记可见实体：我方/敌军单位与城市、城邦），并要求该条目有坐标、归属非空、在当前 `cache.short_codes` 中、对应地块 `visibility == "VISIBLE"`、且 `cache.observations` 中存在同 `EntityKey` 同坐标的 `VISIBLE` 观察；否则 `INVALID_ENTITY_REFERENCE`（迷雾/历史短码、未知、歧义、无坐标均拒绝）。若提供坐标中心则取 `center_x`/`center_y`；
5. 坐标范围：视口中心与 6 类坐标数组逐项经 `normalize_coord(coord, geometry) == coord` 校验落在规范地图坐标内（`x∈[0,width-1]`、`y∈[0,height-1]`，不支持卷绕归一化越界值），越界 → `OUT_OF_MAP_BOUNDS`（视口中心消息含「视口中心」，数组项含 `field[index]`）；`focus_refs` 逐项以与 `anchor_ref` 相同的可见性规则解析，失败 → `INVALID_ENTITY_REFERENCE`（消息含字段下标），成功转成短码元组 `focus_short_codes`；
6. 构造 `MapViewportSpecDTO` 与 `TacticalOverlayInput(focus_short_codes=..., threat_coords=..., range_coords=..., reachable_coords=..., path_coords=..., zoc_coords=..., focus_coords=...)`，委托 `state.perception.inspect_local_map(viewport, refresh_tiles=args["refresh_tiles"], overlay_input=overlay)`。

#### 7.3.3 渲染、刷新分页与回执

- **默认 `refresh_tiles=False`（零往返缓存重绘）**：`PerceptionService.inspect_local_map` 校验视口为局部模式（`is_full_overview=False` 等）后，直接在共享缓存上经 `_picture` 调用 `asyncio.to_thread(render_map, ...)` 纯内存渲染，并 `await asset_store.put_png(game_id, turn_number, png_bytes, viewport, short_codes)` 落盘；不调用任何 MCP 工具（零下行），不改变短码编号，不修改既有资产，每次生成新的 `ImageRefDTO`（新 `image_ref_id`）。
- **`refresh_tiles=True`（窗口分页刷新）**：在感知层 `_op_lock` 内先 `_fork()` 出候选解析器，按视口中心/半径/缩放计算真实视口并 `split_wrap_rect` 拆出规范矩形窗口（跨卷绕接缝安全）；对每个矩形逐页调用 `get_explored_map`（参数 `page` 从 1 递增、`page_size=PerceptionServiceConfig.page_size`（`1..400`）、`only_visible=False`、`x1`/`y1`/`x2`/`y2` 为窗口闭区间），全部页按 §4.2.2 校验；以刷新地块替换窗口内缓存并保留窗口外已探索地块，刷新城市条目、重建短码候选索引，渲染并落盘；**仅当全部分页、索引与渲染全部成功后原子提交**新缓存与候选注册表。任一页失败/超时/取消（如 `MCP_CALL_TIMEOUT`、`PERCEPTION_INVALID`）不提交新缓存、不替换旧视野，分页失败不产生新资产。
- **返回回执**（`ReadToolOutput` → `build_success_result`）：`ReadOnlyToolResultDTO(ok=True, is_infra_fault=False, fault=None)`，字段：
  - `content_text`：`picture.view_description`（`build_dynamic_view_description(rendered.metadata)` 的纯文本动态说明，区分三态图层——已绘制/已请求但空层/未请求，仅回显白名单局部实体与焦点短码）；
  - `new_image_ref`：本次局部渲染的 `ImageRefDTO`（`game_id`、`turn_number`、局部 `viewport`、`sha256`、`byte_size` 等，与落盘资产一致）；
  - `local_short_codes`：本次渲染同源 `short_codes` 的 `list[ShortCodeEntryDTO]`（与图中短码徽标一一对应，并与 `asset_store.get_asset_meta(new_image_ref.image_ref_id)` 返回的短码表相等）。
- **禁止原图字节**：`content_text`、`new_image_ref`、`local_short_codes` 及整个 `ReadOnlyToolResultDTO` 均不含 PNG 字节、Base64 或 `data:` URL；PNG 仅经注入的 `MediaAssetStorePort.put_png` 写入本地受控目录，离屏看图方由 `ModelFactory` / `M6-Lite` 经 `resolve_local_path(image_ref_id)` 按需读取。
- **故障映射**：视口/渲染/资产引用校验等不可自愈错误抛 `GameAdapterFaultError`（`PERCEPTION_INVALID` 或底层分页故障），经 `invoke_tool` 统一归一为 `ok=False`、`is_infra_fault=True`、`fault` 非空的脱敏故障回执（保留底层可识别故障码，如刷新分页超时为 `MCP_CALL_TIMEOUT`）；参数/缓存/实体/越界类错误为双假自愈拒绝。

### 7.4 扩展只读工具二：`evaluate_diplomatic_deal`（强制询价的外交只读工具）

`EvaluateDiplomaticDealExtension`（`layer2_deal_eval.py` + `layer2_deal_eval_params.py`）以独立只读工具名提供外交报价询价，让两级顾问无需接触签约与确认入口；内部只路由 M2 原生工具 `propose_or_execute_deal`，并强制 `evaluate_only=True`。

#### 7.4.1 工具规格与参数

`description`：「仅询价评估双边外交交易，不提交成交。」Schema 顶层 `additionalProperties: false`，`required: ["target_player_id", "deal_spec"]`；**工具规格不列出 `evaluate_only`，也不列出 `confirm_token`**。

| 参数 | Schema 类型 | 默认值/必填 | 运行时语义 |
| :--- | :--- | :---: | :--- |
| `target_player_id` | `oneOf: [integer, string]` | 必填 | 目标玩家：严格非负 `int`（原生玩家域），或当前视野已登记城邦的 `S*` 短码（`player_id` 仅对城邦字符串做可见唯一解析）；主要文明须传原生玩家 ID；`bool`/`float`/空白/未命中/非城邦字符串一律拒绝 |
| `deal_spec` | `object`（`DealSpecDTO` 封闭 Schema） | 必填 | 双边交易报价单；仅含 `from_us`、`from_them` 两个条目数组（缺省按 `[]`）；非议和时不得两边皆空，`is_peace_negotiation=True` 允许双空；经 `DealSpecDTO` 复验后 `exclude_none` 规范化，下传同时含 `from_us` 与 `from_them`（空侧为 `[]`） |
| `evaluate_mode` | `string` 枚举 `EQUALIZE`、`WHAT_AI_WANTS`、`WHAT_AI_GIVES`，或 `null` | `null` | 询价模式 |
| `is_peace_negotiation` | `boolean` | `false` | 是否作为战时议和停战谈判；严格布尔 |
| `close_after` | `boolean` | `true` | 询价结束后是否关闭静默交易上下文；严格布尔 |

**`deal_spec` 嵌套封闭约束**（`$defs.DealItemSpecDTO`，顶层、`deal_spec` 与条目三层均 `additionalProperties: false`）：

- 条目字段：`type`（枚举 13 值：`GOLD`、`GPT`、`GOLD_PER_TURN`、`RESOURCE`、`OPEN_BORDERS`、`EMBASSY`、`ALLOW_EMBASSY`、`DEFENSIVE_PACT`、`RESEARCH_AGREEMENT`、`PEACE_TREATY`、`CITY`、`THIRD_PARTY_WAR`、`THIRD_PARTY_PEACE`）、`amount`（`integer | null`）、`duration`（`integer >= 1 | null`）、`resource`（`string | integer | null`）、`x`/`y`（`integer | null`）、`city_id`（`integer | string | null`）、`third_party_player_id`（`integer | string | null`）、`third_party_team`（`integer | null`）；并接受与 E4 相同的键别名：`item_type`→`type`、`gold`/`gpt`/`gold_per_turn`→`amount`、`resource_type`/`resource_id`→`resource`、`city_x`→`x`、`city_y`→`y`；条目 Schema 以 `anyOf: [{"required": ["type"]}, {"required": ["item_type"]}]` 要求给出类型。
- 运行时规范化（复用 `layer2_write_params_domains.normalize_deal_spec`）：空值别名视作缺失，多个非空别名须类型与值一致（否则「包含冲突别名」拒绝）；`type` 严格枚举；`amount`/`x`/`y` 严格 `int`（拒绝 `bool`）；`duration` 正整数；`resource` 非负 `int` 或非空 `str`；`third_party_team` 非负 `int`；**嵌套实体槽**：`from_us[].city_id` 须为当前活跃玩家当前视野可见的 `OUR_CITY`，`from_them[].city_id` 须为目标玩家 `target_player_id` 当前视野可见的 `ENEMY_CITY`（城市短码或原生整数经可见注册表唯一解析，且须在当前缓存的 `VISIBLE` 观察中；若同时给出 `x`/`y` 须与该城坐标一致）；`third_party_player_id` 按玩家域解析；任何无法解析/不可见/冲突/非法字段均拒绝。

#### 7.4.2 参数净化：剥离任意层令牌与伪造控制值

每次调用只基于传入 `ToolCallDTO.arguments` 的 `deepcopy(dict(arguments))` 副本净化并重建请求，**不修改调用方入参**；`ToolCallDTO.raw_arguments_json` **完全不参与解析或合并**（即使其中的 `target_player_id`、`deal_spec`、`evaluate_only`、`confirm_token` 与 `arguments` 冲突也不影响下发）。

1. **原生容器强校验**（`_strip_untrusted_controls`）：仅接受 `str`/`int`/`float`/`bool`/`None` 与原生 `dict`/`list`/`tuple`；拒绝自定义映射/序列/对象、非字符串键与循环引用（不触发不受信任对象的魔术方法）。
2. **递归剥离控制键**：对任意深度的字典键做规范化 `re.sub(r"[^a-z0-9]", "", key.casefold())`，若等于 `confirmtoken` 或 `evaluateonly` 即**剥离该键**（含 `confirm_token`、`ConfirmToken`、`confirm-token`、`evaluate_only`、`EvaluateOnly` 等变体，覆盖顶层、`deal_spec` 内、各交易条目内任意层级）；`evaluate_diplomatic_deal` 入参中这些字段被静默丢弃而非报错。
3. **顶层白名单重建**：剥离后仅允许 `target_player_id`、`deal_spec`、`evaluate_mode`、`is_peace_negotiation`、`close_after` 五个键；其他未知键拒绝。随后校验必填、类型、枚举并调用 `normalize_deal_spec(...)` 规范化交易单。
4. **强制 `evaluate_only=True`**：`prepared` 以固定白名单重建：`{"target_player_id": 解析后玩家 ID, "deal_spec": 规范化交易单, "evaluate_mode": ..., "is_peace_negotiation": ..., "close_after": ...}`，最后**强制写入 `"evaluate_only": True`**；再经 `_assert_no_confirm_token(prepared)` 断言不含任何确认令牌键。
5. **异常脱敏**：上述任一步失败一律在异常块外抛 `ReadToolRejected("INVALID_DEAL_EVALUATION_ARGUMENTS", "外交询价参数无效或实体引用无法解析。", "请先同步当前回合，并检查玩家短码和交易双方实体引用后重试。") from None`（自愈拒绝，`ok=False`、`is_infra_fault=False`、`fault=None`），不保留原始异常文本或令牌值，零 MCP 下行。

#### 7.4.3 单次路由、强制 `evaluate_only=True` 与询价回包双重核验

- **独立工具名路由**：对外工具名仅 `evaluate_diplomatic_deal`；在共享操作锁与回合校验通过后，至多发起**一次** `state.call_tool("propose_or_execute_deal", prepared, expected_model=ProposeDealResultDTO, confirmation_sent=False)`。下传参数恰为净化重建后的 6 个字段（含强制 `evaluate_only=True`、规范化 `deal_spec`，无任何 `confirm_token`）；不发送任何确认调用，不重发、不降级为签约调用。
- **回包核验与受控态分流**（`_checked_evaluation`）：
  - 回包非 `McpToolCallOutcome` 或 `tool_name != "propose_or_execute_deal"` → 故障 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`；
  - `kind is CONFIRM_REQUIRED` 或 `confirm_required is not None` → 故障 **`UNEXPECTED_CONFIRM_REQUIRED`**（意外索令，不核销、不发起二次调用、不回显令牌）；
  - `kind is READ_ONLY_BLOCKED` → 自愈拒绝 `READ_ONLY_MODE`（消息「当前只读服务拦截了外交询价。」，纠偏建议「请改用外交概览查看可交易项目，不要提交交易或确认令牌。」）；
  - `kind is BUSINESS_REJECTED` → 自愈拒绝，错误码取 `tool_error.code` 且仅当其属于 `RECOVERABLE_BUSINESS_ERROR_CODES` 时保留，否则统一 `BUSINESS_REJECTED`；消息固定「外交询价被拒绝。」与固定纠偏建议（不透传服务端错误原文）；
  - `kind is OK`：要求 `tool_error is None`、`read_only_blocked is None`、`type(model) is ProposeDealResultDTO`、`type(raw_payload) is dict`，否则 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`；原始字典若含 `requires_confirmation is True`、`status == "CONFIRMATION_REQUIRED"` 或键 `"confirm_token"` → `UNEXPECTED_CONFIRM_REQUIRED`；若含 `blocked_by == "READ_ONLY_MODE"` 或 `ok is False` → `MCP_PROTOCOL_PAYLOAD_CORRUPTED`；
  - **只接受明确询价且未成交的报价**：对原始字典与 `ProposeDealResultDTO` 模型**两侧**逐项按严格类型与值核对 `settlement_kind == "DIPLO_DEAL"`、`target_player_id == 请求目标玩家 ID`、**`evaluate_only is True`**、**`applied is False`**、`timed_out is False`；任一字段缺失、类型漂移（如用 `0`/`1` 冒充布尔）或值冲突（包括服务端返回 `applied=True` 的已成交回包）即判 `MCP_PROTOCOL_PAYLOAD_CORRUPTED` 故障（fail-closed，**绝不当作成功报价，也绝不核销令牌或签约**）。
- **故障归一**：传输异常/超时/断连/协议故障仅保留白名单诊断码映射：`TimeoutError` → `MCP_CALL_TIMEOUT`；`ConnectionError`/`EOFError` → `MCP_TRANSPORT_DISCONNECTED`；`GameAdapterFaultError` 仅当原码属于 `{MCP_CALL_TIMEOUT, MCP_CONNECT_TIMEOUT, MCP_TRANSPORT_DISCONNECTED, MCP_TRANSPORT_EOF, MCP_PROTOCOL_PAYLOAD_CORRUPTED, MCP_RESPONSE_SCHEMA_INVALID}` 时保留，否则归一为 `READ_TOOL_FAILED`；其他异常 `READ_TOOL_FAILED`；固定消息（如「外交询价调用失败。」「外交询价调用超时。」「外交询价连接中断。」），`tool_name="propose_or_execute_deal"`、`retryable=False`、`confirmation_sent=False`，离开捕获块后 `raise fault from None`。`asyncio.CancelledError` 原样透传。最终由 `invoke_tool` 归为 `ok=False`、`is_infra_fault=True`、`fault` 非空回执。
- **成功报价输出**（`_quote_output`）：仅取模型字段 `settlement_kind`、`target_player_id`、`evaluate_only`、`applied`、`timed_out`、`evaluate_mode`、`deal_snapshot`（`exclude_none=True`），附加 `"summary": f"已完成对玩家 {target} 的外交询价，未签约。"`；以会话凭据 + 原始入参中敏感键值 + 服务端原始载荷 + 输出载荷汇总脱敏集，经 `redact_write_data` 递归脱敏后 `json.dumps(ensure_ascii=False, allow_nan=False)` 作为 `content_text`；序列化失败时抛 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`（「外交询价的报价明细无法安全展示。」）。成功回执 `new_image_ref=None`、`local_short_codes=[]`。

#### 7.4.4 `--read-only` 守卫先于询价

- M2 服务端 `runtime_propose_or_execute_deal` 入口第一件事是调用 `runtime._guard_write_action(tool_name="propose_or_execute_deal", risk_category=None, ...)`，其内部先执行 `WriteSafetyGuard.assert_writable(tool_name)`；在 `--read-only` 模式下**先于参数校验与询价评估**直接返回 `ReadOnlyBlockedDTO(executed=False, blocked_by="READ_ONLY_MODE", tool_name="propose_or_execute_deal", error_reason=...)`（即使扩展已强制 `evaluate_only=True` 亦被拦截）。
- 适配器将 `READ_ONLY_BLOCKED` 转为自愈拒绝回执 `ok=False`、`is_infra_fault=False`、`fault=None`，`content_text` 以 `[READ_ONLY_MODE] 当前只读服务拦截了外交询价。` 开头并附「请改用外交概览查看可交易项目…」纠偏建议；对局态零变更。真 `--read-only` MOCK 上两角色均已实证只读守卫先行拦截且无任何金币、交易、外交、战争或序号变更。
- 可写 MOCK 上（含特批 `E7-mock-diplo` 修复后的 `evaluate_only=True` 零副作用、`applied=False`）两角色逐次经透明管道抓包实证：每次询价恰一条无令牌 `propose_or_execute_deal` 下行（`evaluate_only=True`），令牌零泄漏，回执 `evaluate_only=True`、`applied=False`、`timed_out=False`，同局同回合金币、交易、外交关系、战争状态与回合序号前后一致；服务端返回索令或已成交 `applied=True` 时不核销、零二次调用并回故障回执。询价不计入 25 项原生只读覆盖，也不得以只读拦截代替可写 MOCK 的询价实证。

### 7.5 物理写隔离、禁入集合与拒绝/故障回执语义

#### 7.5.1 禁入集合（白名单之外一律拒绝）

`invoke_tool` 每个请求只按名称精确匹配 25 项原生目录或 2 项已注册扩展，**无通配转发、无动态放权、无前缀放行**。以下名称与任何未列入白名单的名称一律返回自愈拒绝 `TOOL_NOT_ALLOWED`（`content_text` 以 `[TOOL_NOT_ALLOWED] 工具未在只读白名单中注册。` 开头，附「请从当前角色的只读清单选择工具。」），发生在进入操作锁与任何 MCP 请求之前，**零下行、零启动**：

| 禁入类别 | 具体名称 | 说明 |
| :--- | :--- | :--- |
| 26 项原生写工具（13 类 `WRITE_COMMAND_ROUTES`） | `execute_unit_step`、`promote_unit`、`execute_unit_mission`、`set_city_production`、`purchase_city_asset`、`execute_city_attack`、`manage_city_status`、`manage_city_citizens`、`manage_city_queue_and_buildings`、`resolve_city_capture`、`set_research_tech`、`adopt_policy`、`found_pantheon`、`found_or_enhance_religion`、`set_faith_purchase_preference`、`choose_ideology`、`choose_free_great_person`、`choose_archaeology_action`、`propose_or_execute_deal`、`execute_diplomacy_action`、`respond_to_diplo_prompt`、`execute_city_state_action`、`manage_trade_unit`、`manage_espionage`、`execute_world_congress_action`、`manage_great_works` | M2 注册写入口；`propose_or_execute_deal` 仅可由扩展 `evaluate_diplomatic_deal` 在内部以强制 `evaluate_only=True` 间接路由，**不可由调用方直接指名** |
| 4 项会话/快照/切换控制工具 | `end_turn`、`save_turn_snapshot`、`load_turn_snapshot`、`switch_to_live` | `end_turn` 仅属通道 A `end_turn_and_wait_sync`；快照仅属 `DeterministicGameAdapter` 测试扩展；`switch_to_live` 不属任何端口 |
| 编排虚拟工具（`submit_*`） | `submit_command`、`submit_plan`、`submit_advisor_directive`、`submit_diplo_response`、`submit_tactical_plan`、`submit_turn_plan` | 适配器不提供任何编排侧虚拟工具 |
| 编排虚拟工具（`request_*`） | `request_handoff`、`request_review`、`request_human_input`、`request_grant_escalation`、`request_human_approval` | 同上 |
| 历史/交接读取 | `read_handoff_history` | 不向通道 B 暴露 |
| 其他未注册/未列入白名单名称 | `get_heartbeat`、`get_end_turn_status` 及任何其他名称 | 目录导入期禁止清单已排除；运行时按未在只读白名单注册拒绝 |

> M2 服务端注册表共 55 项工具（26 写 + 25 原生只读 + 4 控制）；通道 B 仅开放 25 项原生只读与 2 项扩展，合计 27 项。物理隔离由三重保证：① 白名单名称精确匹配；② `evaluate_diplomatic_deal` 内部强制 `evaluate_only=True` 且剥离任意层 `confirm_token`；③ `--read-only` 服务端守卫先于任何写/询价逻辑。

#### 7.5.2 调用校验顺序与短路语义

`ReadOnlyToolOperations.invoke_tool` 按下列顺序逐层校验，前层失败即短路（`ValueError` 与 `CancelledError` 之外的失败全部结晶为回执）：

1. `_call_identity(tool_call)`：非 `ToolCallDTO` → 抛 `ValueError("tool_call 必须为 ToolCallDTO。")`；`call_id`/`tool_name` 非 `str`、为空或含任意空白 → 抛 `ValueError("call_id 和 tool_name 必须为不含空白的非空字符串。")`（在构造回执前拦截，避免伪造或修剪标识）；
2. 角色合法性：`role not in ALLOWED_READ_ROLES` → `INVALID_ROLE` 自愈拒绝；
3. 工具白名单：精确匹配 25 项原生定义或已注册扩展规格，否则 `TOOL_NOT_ALLOWED`；
4. 调用上下文：`game_id` 须为非空白 `str`，`turn_number` 须为严格 `int`（拒绝 `bool`）且 `>= 0`，否则 `INVALID_CONTEXT`；
5. 参数容器：`tool_call.arguments` 须为 `Mapping`，否则 `INVALID_ARGUMENTS`；否则 `deepcopy(dict(arguments))`，并在进入操作前收集嵌套敏感键明文加入本次脱敏集；
6. 进入共享操作锁 `state.operation()`：关闭/故障 → `ADAPTER_UNAVAILABLE` 故障回执（`ok=False, is_infra_fault=True`）；排队期间分支已切换 → `STALE_BRANCH` **自愈拒绝**（不标基础设施故障）；
7. 回合门卫 `_require_turn(game_id, turn_number)`：尚未同步或已失效 → `TURN_SYNC_REQUIRED`；命中已观察推进的旧回合身份 → `TURN_STALE_RESYNC_REQUIRED`；与已同步局号或回合号不一致 → `TURN_CONTEXT_MISMATCH`；
8. 执行：扩展工具走 `extension.invoke_in_operation(state, turn, args)`（`inspect_local_map` / `evaluate_diplomatic_deal`），原生工具走 `prepare_native_arguments` + 单次 `call_tool` + `project_native_result`；
9. 观察推进时 `state.invalidate()` 并记过期回合标记；
10. 统一构造脱敏 `ReadOnlyToolResultDTO`。

#### 7.5.3 `ReadOnlyToolResultDTO` 三类回执对照

`ReadOnlyToolResultDTO` 字段：`call_id`、`tool_name`（非空且不含内部空白；回显入参标识）、`ok: bool`、`content_text: str = ""`、`new_image_ref: ImageRefDTO | None = None`、`local_short_codes: list[ShortCodeEntryDTO] = []`、`is_infra_fault: bool = False`、`fault: GameAdapterFaultDTO | None = None`；模型校验器强制 `is_infra_fault is True` 时 `fault` 必须非空。

| 类别 | `ok` | `is_infra_fault` | `fault` | `content_text` | `new_image_ref` / `local_short_codes` | 触发示例 |
| :--- | :---: | :---: | :---: | :--- | :--- | :--- |
| 成功 | `true` | `false` | `None` | 原生/询价为脱敏 JSON；局部图为 `view_description` | 仅 `inspect_local_map` 返回新引用与局部短码；其余 `None` / `[]` | 白名单内合法调用且回包通过严格核验 |
| 业务自愈拒绝（双假） | `false` | `false` | `None` | `"[CODE] message\n纠偏建议：…"` | `None` / `[]` | 非法角色 `INVALID_ROLE`、禁入工具 `TOOL_NOT_ALLOWED`、上下文/参数/实体/缓存/锚点/询价参数错误、`STALE_BRANCH`、服务端 `BUSINESS_REJECTED`、只读拦截 `READ_ONLY_MODE` 等 |
| 基础设施故障 | `false` | `true` | 非空 `GameAdapterFaultDTO`（脱敏，`confirmation_sent` 恒为 `false`） | `"[CODE] message"` | `None` / `[]` | 会话关闭/故障 `ADAPTER_UNAVAILABLE`、协议载荷损坏 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`、意外索令 `UNEXPECTED_CONFIRM_REQUIRED`、超时 `MCP_CALL_TIMEOUT`、断连 `MCP_TRANSPORT_DISCONNECTED` / `MCP_TRANSPORT_EOF`、建连失败/HTTP 传输故障、服务端基础设施码（`BRIDGE_UNAVAILABLE`、`RPC_TIMEOUT`、`INVALID_LUA_PAYLOAD`、`INTERNAL_ERROR`、`CONFIG_INVALID`、`SNAPSHOT_INVALID`）及通用兜底 `READ_TOOL_FAILED` |

- **通道 B 永不抛未捕获异常**（除 `_call_identity` 的 `ValueError` 与 `asyncio.CancelledError` 原样透传）：连 `ADAPTER_UNAVAILABLE`、传输异常、超时、`TimeoutError`、未知异常都被捕获并转换为第三类故障回执；`TimeoutError` 在兜底分支归一为 `MCP_CALL_TIMEOUT`，其余兜底 `READ_TOOL_FAILED`。
- **`fault` 形态**：`GameAdapterFaultDTO`（`code` 非空无内部空白、`message` 非空脱敏、`tool_name`、`retryable`、`confirmation_sent=False`、`details` 脱敏字典）；由 `build_adapter_fault_error` 构造，`GameAdapterFaultError` 来源时保留其脱敏 `code`/`message`/`retryable` 与 `details`，通用异常仅使用固定诊断文案，不携带底层异常原文或回包内容。
- **脱敏**：成功内容、拒绝文本、故障消息/详情与日志统一按 `collect_state_secrets`（传输配置静态凭据清单）+ 入参嵌套敏感键值 + 服务端回包嵌套敏感键值遮蔽；回显 `call_id`/`tool_name` 原样保留。

#### 7.5.4 通道 B 业务拒绝码与基础设施故障码速查

| 类别 | 错误码 | 来源/触发 |
| :--- | :--- | :--- |
| 角色/权限/上下文 | `INVALID_ROLE`、`TOOL_NOT_ALLOWED`、`INVALID_CONTEXT`、`INVALID_ARGUMENTS`、`TURN_SYNC_REQUIRED`、`TURN_STALE_RESYNC_REQUIRED`、`TURN_CONTEXT_MISMATCH`、`STALE_BRANCH` | `layer2_read_tools` |
| 原生参数 | `INVALID_PAYLOAD`、`FORBIDDEN_CONFIRM_TOKEN`、`UNKNOWN_PARAMETER`、`MISSING_PARAMETER`、`INVALID_PARAMETER_TYPE`、`INVALID_PARAMETER_VALUE`、`OUT_OF_RANGE`、`INCOMPLETE_PARAMETER_GROUP`、`INVALID_ENTITY_REFERENCE`、`READ_CACHE_REQUIRED` | `layer2_read_params` |
| 局部图 | `INVALID_MAP_ARGUMENTS`、`FORBIDDEN_CONFIRM_TOKEN`、`INVALID_MAP_ANCHOR`、`UNKNOWN_PARAMETER`、`INVALID_MAP_PARAMETER`、`READ_CACHE_REQUIRED`、`INVALID_ENTITY_REFERENCE`、`OUT_OF_MAP_BOUNDS` | `layer2_local_map` |
| 外交询价（自愈） | `INVALID_DEAL_EVALUATION_ARGUMENTS`、`READ_ONLY_MODE`、`RECOVERABLE_BUSINESS_ERROR_CODES` 内业务码（`INVALID_PARAMS`、`LUA_RPC_ERROR`、`LUA_EXECUTION_ERROR`、`UNIT_NOT_FOUND`、`CITY_NOT_FOUND`、`NO_MOVES_LEFT`、`INSUFFICIENT_GOLD`、`CANNOT_UPGRADE`、`INVALID_TARGET`、`UNKNOWN_TOOL`）或 `BUSINESS_REJECTED` | `layer2_deal_eval*` |
| 服务端只读/业务拒绝 | `READ_ONLY_MODE`（原生读 `READ_ONLY_BLOCKED` 取 `blocked_by`）、服务端 `ToolErrorDTO.code`/`message`（脱敏后作为拒绝码与消息） | `layer2_read_payloads._reject_outcome` |
| 协议/基础设施故障 | `MCP_PROTOCOL_PAYLOAD_CORRUPTED`、`UNEXPECTED_CONFIRM_REQUIRED`、`ADAPTER_UNAVAILABLE`、`MCP_CALL_TIMEOUT`、`MCP_TRANSPORT_DISCONNECTED`、`MCP_TRANSPORT_EOF`、`MCP_CONNECT_TIMEOUT`、`MCP_CONNECT_FAILED`、`MCP_CONNECT_CANCELLED`、`MCP_HTTP_TRANSPORT_ERROR`、`MCP_REQUEST_QUEUE_FULL`、`MCP_RESPONSE_SCHEMA_INVALID`、`BRIDGE_UNAVAILABLE`、`RPC_TIMEOUT`、`INVALID_LUA_PAYLOAD`、`INTERNAL_ERROR`、`CONFIG_INVALID`、`SNAPSHOT_INVALID`、`READ_TOOL_FAILED` | `protocol`、`mcp_session`、`layer2_state`、`layer2_read_*`、`layer2_deal_eval` |

> `RECOVERABLE_BUSINESS_ERROR_CODES`（10 项，含 `LUA_RPC_ERROR`/`LUA_EXECUTION_ERROR`）与 `INFRA_FAULT_ERROR_CODES`（6 项）在 `protocol.py` 为冻结常量：`ToolErrorDTO` 命中前者转 `BUSINESS_REJECTED` 自愈业务态，命中后者或未登记码（Fail-Closed）抛 `GameAdapterFaultError`；通道 B 外层再将其统一转为 `is_infra_fault=True` 的故障回执。通道 A 写通道的零副作用证明子集 `ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES`（8 项，剔除 `LUA_RPC_ERROR` 与 `LUA_EXECUTION_ERROR`）仅用于写确认内核的本地三假回执判定（见 §6.3.2、§6.4.2）。

---

## 8. 下游集成调用示例、异常体系、未决边界与 S4/S5 交接说明

> 本章面向 `agent_graph`（`Tier1Subgraph`/`Tier2Subgraph`/`Tier3ExecutorNode`/`PlanAuditNode`/`HumanGateNode`）、`control_plane`（装配、会话生命周期、故障重建与对账调度）与 `M6-Lite`（只读媒体看图 HUD）给出最小可运行风格的集成范例、统一异常速查与交接清单。示例均为调用风格示意，常量（短码、玩家 ID、科技名等）须按实际对局快照替换；适配器不生成决策，所有写内容与回应动作由上层决定。

### 8.1 集成总则与导入边界

- **只经公开入口导入**：工厂与三端口类型从 `civ5_agent_console.orchestrator.game_adapter` 导入（`create_game_adapter`、`GameAdapterBundle`、`DeterministicGameAdapter`、`AgentReadOnlyToolsAdapter` 及配置/状态导出；Layer 1 的 `PerceptionServiceConfig` 等经包级 `__getattr__` 惰性可用）；跨包异常与端口 Protocol 从 `civ5_agent_console.orchestrator.ports` 导入；DTO 从 `civ5_agent_console.schemas.*` 导入。**禁止**导入 `game_adapter.layer2_*` 等内部模块或访问 `_state`、`_kernel`、`_session`、`_operations` 等私有属性构造旁路，也不得绕过 `create_game_adapter` 直接调用 MCP。
- **单事件循环与共享实例**：每个 bundle 绑定创建时的事件循环，三端口必须来自同一 bundle（共享唯一会话、感知缓存、短码注册表与写确认内核），不可跨线程/跨事件循环共享或跨 bundle 混用；`control_plane` 负责创建并注入 `MediaAssetStorePort`（如 `foundation.MediaAssetStore`），同一实例供适配器落盘与 `M6-Lite` 只读看图共享。
- **端口分工**：`game_port: DeterministicGamePort` 只交确定性父节点/`Tier3ExecutorNode`（严禁暴露给 LLM 工具循环）；`readonly_tools_port: AgentReadOnlyToolsPort` 交 `Tier1Subgraph`/`Tier2Subgraph` 模型工具循环；`shortcode_port: ShortCodeResolverPort` 供 `PlanAuditNode`/`Tier3ExecutorNode` 校验实体短码（纯同步，关闭/故障/失效后返回 `None`/空串）；`save_turn_snapshot`/`load_turn_snapshot` 仅测试扩展，生产图不依赖。
- **回合节奏**：回合初先 `await game_port.sync_turn_context()`；写成功或 `end_turn` 推进后感知缓存/可见索引会失效，继续使用依赖缓存的接口前必须重新同步；所有通道 B 调用必须传当前已同步的 `game_id` 与 `turn_number`；通道 A 写指令零授权形参，高危审批授权核销完全由 `agent_graph` 负责（适配器只做协议级自动 `confirm_token` 核销）。

### 8.2 示例一：通道 A 标准异步生命周期（`agent_graph` / `control_plane`）

```python
import asyncio

from civ5_agent_console.orchestrator.foundation import MediaAssetStore
from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterBundle,
    GameAdapterTransportConfig,
    PerceptionServiceConfig,
    StdioTransportConfig,
    create_game_adapter,
)
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError, OrchestratorConfigError
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum,
    AtomicGameCommandDTO,
    TailSyncStatusEnum,
)


def assemble(config: GameAdapterTransportConfig, asset_store: MediaAssetStore) -> GameAdapterBundle:
    """control_plane 装配侧：非法配置在启动期快速失败，不创建半装配资源。"""
    try:
        return create_game_adapter(
            config=config,
            asset_store=asset_store,
            perception_config=PerceptionServiceConfig(page_size=200),
        )
    except OrchestratorConfigError:
        raise  # 修正配置/依赖后再装配，禁止带病重试


async def run_turn(bundle: GameAdapterBundle, *, wait_timeout_sec: float = 60.0) -> None:
    game = bundle.game_port
    try:
        # 1) 回合初同步：发布全景引用、标量摘要、短码表与存活快照。
        context = await game.sync_turn_context()

        # 2) 战术候选：unit_ref 取当前同步的短码或原生 ID；目标坐标 0..16 个严格 (int, int)。
        alive = next((unit for unit in context.survival_snapshot if unit.alive), None)
        if alive is not None:
            ref = alive.short_code or alive.unit_id
            targets = ((alive.x, alive.y),) if alive.x is not None and alive.y is not None else ()
            snapshot = await game.get_tactical_candidates(ref, target_coords=targets)
            # 是否行动、如何行动由上层 Tier3ExecutorNode 决策，适配器只返回确定性候选与计数。
            _ = snapshot.visible_enemy_count

        # 3) 原子写指令：零授权形参；本地前拒 / 业务拒绝返回三假回执，不抛异常。
        command = AtomicGameCommandDTO(
            command_id="turn-plan-001",
            category=AtomicCommandCategoryEnum.TECH_AND_POLICY,
            mcp_tool_name="set_research_tech",
            params={"tech": "TECH_PHILOSOPHY"},
        )
        receipt = await game.execute_command(command)
        if receipt.ok and receipt.side_effect_committed:
            # 写成功（confirm_token_auto_consumed 仅二次确认成功时为 True）；缓存已撤销，重同步后再读缓存接口。
            context = await game.sync_turn_context()
        elif not receipt.ok and not receipt.side_effect_committed:
            # 可证明零副作用拒绝：释放上游授权，交由上层按 error_code/error_message 纠偏。
            _ = (receipt.error_code, receipt.error_message)

        # 4) 回合末零写阻塞扫描（0..2 项；requires_human_or_tier1 仅为路由建议）。
        blockers = await game.scan_turn_blockers()
        if blockers:
            _ = blockers  # 交上层逐项清障；适配器不自动清障
            return

        # 5) 结束回合并等待：预算耗尽可原基线重入续等；推进/外交/阻塞均按四态处理。
        outcome = await game.end_turn_and_wait_sync(context.turn_seq, wait_timeout_sec=wait_timeout_sec)
        if outcome.status is TailSyncStatusEnum.WAIT_HEARTBEAT_TIMEOUT:
            # WAITING 记录仍在：以原基线重入仅续等，绝不重发 end_turn。
            outcome = await game.end_turn_and_wait_sync(context.turn_seq, wait_timeout_sec=wait_timeout_sec)
        if outcome.status is TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED:
            prompt = outcome.diplo_prompt  # 非空 DiploPromptContextDTO；prompt_id 稳定可用于去重
            _ = prompt.prompt_id
            # 上层选择回应动作后，经 execute_command(respond_to_diplo_prompt) 应答；
            # 随后以原 context.turn_seq 或 None 重入 end_turn_and_wait_sync，只续等不二次结束。
        elif outcome.status is TailSyncStatusEnum.BLOCKED_NOT_ENDED:
            _ = outcome.remaining_blockers  # 非空；清障并核实后才可重入
        elif outcome.status is TailSyncStatusEnum.NEXT_TURN_READY:
            context = await game.sync_turn_context()  # 新回合重新同步后才可读写
    finally:
        try:
            await game.aclose()
        except GameAdapterFaultError as exc:
            if exc.fault.code == "ADAPTER_CLOSE_TIMEOUT":
                await game.aclose()  # retryable=True：后台回收继续，幂等续收
            else:
                raise
```

> 装配配置示例（`control_plane`）：`config = GameAdapterTransportConfig(stdio=StdioTransportConfig.for_civ5_mcp(mock_snapshot_path=snapshot_path, snapshots_dir=snapshots_dir, read_only=True))`（测试/只读环境）；真实进程配置须遵守 `StdioTransportConfig.for_civ5_mcp` / `StreamableHttpTransportConfig` 字段校验，凭据只放配置对象并由适配器自动纳入脱敏清单，不得写入日志或事件。`end_turn_and_wait_sync` 的阻塞/外交/故障分流详见 §5.4；`execute_command` 的 26 路写路由与三态回执详见第 6 章。

### 8.3 示例二：通道 B 双角色只读调用与 `is_infra_fault` 分流（`agent_graph` / `control_plane` / `M6-Lite`）

```python
import asyncio
from pathlib import Path

from civ5_agent_console.orchestrator.ports import (
    GameAdapterFaultError,
    MediaAssetNotFoundError,
    MediaAssetStorePort,
)
from civ5_agent_console.schemas.llm import ToolCallDTO


async def advisor_round(bundle: GameAdapterBundle, *, role: str, context) -> dict:
    """Tier1/Tier2 工具循环的一轮调用：列举、原生读、局部图、外交询价。"""
    tools = bundle.readonly_tools_port
    specs = tools.list_tool_specs(role)  # 同步、本地、零下行；两角色均为 27 项独立副本
    allowed = {spec.name for spec in specs}
    assert "inspect_local_map" in allowed and "evaluate_diplomatic_deal" in allowed

    async def call(call_id: str, name: str, arguments: dict):
        result = await tools.invoke_tool(
            role,
            ToolCallDTO(call_id=call_id, tool_name=name, arguments=arguments),
            game_id=context.game_id,
            turn_number=context.turn_number,
        )
        if result.is_infra_fault:
            # 不可自愈故障：fault 非空且已脱敏（confirmation_sent 恒为 False）。
            # 不得回灌模型重试；路由 HumanGateNode（INFRA_FAULT_RECOVERY 事件/条件边）。
            assert result.fault is not None
            raise GameAdapterFaultError(result.fault)
        if not result.ok:
            # 自愈拒绝：ok=False、is_infra_fault=False、fault=None；content_text 含纠偏建议，回灌模型。
            return {"ok": False, "content_text": result.content_text}
        return {"ok": True, "result": result}

    native = await call(
        "advisor-001", "get_empire_intel", {"scope": "ECONOMY", "include_details": True},
    )
    local_map = await call(
        "advisor-002",
        "inspect_local_map",
        {
            "anchor_ref": "U1",
            "radius": 4,
            "overlays": ["SHORT_CODE_BADGES", "MOVEMENT_AND_PATH", "FOCUS_TARGETS"],
            "path_coords": [[3, 2], [3, 3], [3, 2]],
            "focus_refs": ["U1"],
        },
    )
    quote = await call(
        "advisor-003",
        "evaluate_diplomatic_deal",
        {
            "target_player_id": 1,
            "deal_spec": {"from_us": [{"type": "GOLD", "amount": 15}]},
            "evaluate_mode": "WHAT_AI_WANTS",
        },
    )
    # 原生工具与询价成功的 content_text 为脱敏 JSON 文本；局部图为 view_description，
    # 其图像引用在 result.new_image_ref（ImageRefDTO），短码表在 result.local_short_codes。
    return {"native": native, "local_map": local_map, "quote": quote}


async def read_asset_for_hud(asset_store: MediaAssetStorePort, image_ref_id: str) -> tuple[Path, list]:
    """M6-Lite/control_plane 只读看图：经资产端口取引用、短码与本地 PNG 路径。"""
    try:
        _ref, short_codes = await asset_store.get_asset_meta(image_ref_id)
        local_path = await asyncio.to_thread(asset_store.resolve_local_path, image_ref_id)
    except MediaAssetNotFoundError:
        # 资产缺失或旧版 .meta.json 损坏（含旧整数 entity_id）：不迁移改写、不拼路径，
        # 交 control_plane 触发新一次 sync_turn_context / 局部图重新生成引用。
        raise
    return local_path, short_codes
```

> 说明：`ToolCallDTO.call_id` 与 `tool_name` 必须非空且不含任何空白（含内部空白）；违反会在 `invoke_tool` 入口抛 `ValueError`（非回执）。`is_infra_fault=True` 的回执必须分流至 `HumanGateNode`（`INFRA_FAULT_RECOVERY`），不得作为模型可自愈错误回灌；`ok=False, is_infra_fault=False` 才交模型依据 `content_text` 纠偏。`M6-Lite` 只持有 `MediaAssetStorePort`（或经 `control_plane` 事件拿 `ImageRefDTO` 后只读查询），不直接接触 MCP 会话或写端口；`ImageRefDTO` 是唯一图像载体，禁止在消息/State 中夹带 PNG 字节或 Base64。

### 8.4 示例三：`FAULTED` 显式关闭重建与未决写先对账范式（`control_plane`）

```python
from civ5_agent_console.schemas.orchestrator import TurnSyncContextDTO


async def recover_after_fault(
    old_bundle: GameAdapterBundle,
    *,
    make_config,
    asset_store: MediaAssetStore,
    game_id_override: str | None = None,
) -> tuple[GameAdapterBundle, TurnSyncContextDTO]:
    """旧 bundle 故障/隔离后唯一受控恢复路径：关闭 → 显式重建 → 同步 → 只读对账。"""
    # 1) 有界回收旧会话（ADAPTER_CLOSE_TIMEOUT 为 retryable，后台继续回收，幂等续收）。
    try:
        await old_bundle.game_port.aclose()
    except GameAdapterFaultError as exc:
        if exc.fault.code != "ADAPTER_CLOSE_TIMEOUT":
            raise
        await old_bundle.game_port.aclose()

    # 2) 显式重建新 bundle（新会话、新写确认内核与全新未决台账）；未同步前不得读写。
    new_bundle = create_game_adapter(
        config=make_config(),
        asset_store=asset_store,
        perception_config=PerceptionServiceConfig(),
    )
    try:
        # 读档回放分支须传独立 game_id_override；普通故障重建传 None。
        context = await new_bundle.game_port.sync_turn_context(game_id_override)
        # 3) 只读对账：scan_turn_blockers 与通道 B get_* 均可核对原写是否已结算；
        #    对账结论与授权账本处置由 agent_graph / control_plane 负责，
        #    确认前禁止以新 command_id 盲重放，适配器不替上游核销或释放授权。
        _ = await new_bundle.game_port.scan_turn_blockers()
        return new_bundle, context
    except BaseException:
        await new_bundle.game_port.aclose()
        raise
```

未决写先对账铁律的调用侧要点（与 §2.5.6、§6.4.3、§5.4.5 一致）：

1. **捕获与冻结**：`execute_command` 或 `end_turn_and_wait_sync` 抛出 `GameAdapterFaultError` 时，记录 `fault.code`、`fault.tool_name`、`fault.confirmation_sent`（`fault` 为脱敏独立拷贝）；禁止自动重试、重放原指令或透明重连。
   ```python
   try:
       receipt = await game.execute_command(command)
   except GameAdapterFaultError as exc:
       fault = exc.fault
       # confirmation_sent=False：仅表示二次确认未发出，不能据此断言未写；
       # confirmation_sent=True：确认调用已发出，结果未知，必须冻结对应授权先对账。
       pending_write = (fault.tool_name, fault.code, exc.confirmation_sent)
       # 禁止重试/重放旧 command；转只读对账与受控重建流程。
   ```
2. **隔离期内只读对账**：若会话仍 `READY` 但写内核存在未决写（如 `UNRESOLVED_WRITE_ISOLATED`，其 `confirmation_sent` 取台账中是否曾有已发确认），所有实际写入口（26 路 `execute_command` 与 `end_turn`）均被隔离阻断，但只读查询（`scan_turn_blockers`、`sync_turn_context`、`get_tactical_candidates`、通道 B 只读工具及快照测试扩展）仍可用；若会话已 `FAULTED` 或已关闭，任何远程调用快速返回 `ADAPTER_UNAVAILABLE`，须先按上例重建新 bundle 再同步并只读核对。
3. **显式重建与授权处置**：旧 `bundle` 执行 `aclose()` 后显式 `create_game_adapter(...)` 得新 bundle，`sync_turn_context(...)` 成功后新会话才开放读写；旧 bundle 永久不可复活。对账结论（原写已结算/未结算）、授权核销或释放、是否重新授权新命令均由 `agent_graph` / `control_plane` 决定，适配器不持有也不核销授权账本。
4. **取消**：`asyncio.CancelledError` 原样透传；写调用期间取消同样登记未决事实（`cancelled=True`，确认位按当时阶段）且不自动重放；`end_turn` 已提交处于 `WAITING` 的等待阶段取消不进入未决台账，可原基线续等。

### 8.5 统一异常与错误码速查表

| 异常 | 定义位置/基类 | 关键字段与属性 | 触发边界 | 调用方处置建议 |
| :--- | :--- | :--- | :--- | :--- |
| `OrchestratorConfigError` | `orchestrator/ports.py`；`Civ5OrchestratorError` | `code`（默认 `ORCHESTRATOR_CONFIG_INVALID`，只读）、`message`、`retryable=False`、`details`（脱敏深拷贝）、`to_dict()`；构造签名 `(message, *, code=..., retryable=False, details=None, secret_values=())` | 配置构造期非法：`GameAdapterTransportConfig`/`StdioTransportConfig`（空命令、NUL、`args` 禁止令牌等）/`StreamableHttpTransportConfig`（坏 URL、非法 Header、非正/非有限超时、SSE 上限等）/`PerceptionServiceConfig`（`page_size` 非 `1..400`、全景视口非法等）/`DigestLimits` 非法；`create_game_adapter` 依赖校验失败（`config`/`asset_store`/`perception_config` 缺失或类型/协程属性非法，按 §2.1 顺序短路）；`sync_turn_context(game_id_override=...)` 局标识非法（空白、控制字符、`data:` 前缀等）；`PerceptionService.inspect_local_map` 视口或 `refresh_tiles` 非法（B 扩展前验通常先行拦截为自愈拒绝）；内部 `mcp_session.call_tool` 非法调用参数 | **启动/装配期快速失败**：修正配置、依赖或局标识后再运行；不要重试同一非法配置，不要当作基础设施故障路由 `HumanGateNode`；`details` 可安全记录（已脱敏） |
| `GameAdapterFaultError` | `orchestrator/ports.py`；`Civ5OrchestratorError` | `fault: GameAdapterFaultDTO`（只读属性返回脱敏深拷贝：`code` 非空无内部空白、`message` 非空、`tool_name: str \| None`、`retryable: bool = True`、`confirmation_sent: bool = False`、`details: dict[str, Any]` 默认空字典）、`confirmation_sent: bool`、继承 `code`/`message`/`retryable`/`details`/`to_dict()`（`to_dict()` 额外含 `confirmation_sent` 与 `fault`）；构造签名 `(fault, *, message=None, details=None, secret_values=())`；`details` 恒含 `confirmation_sent`，`tool_name` 非空时含 `tool_name` | 通道 A 全部不可自愈故障：传输断连/EOF/超时、协议损坏、意外索令、感知/分页/渲染校验失败、写确认首发/二次阶段故障、`UNRESOLVED_WRITE_ISOLATED`、`UPGRADE_EVIDENCE_CONFLICT`、收尾 `END_TURN_*`/`TAIL_*`/`DIPLO_PROMPT_*` 等、`ADAPTER_UNAVAILABLE`、`ADAPTER_CLOSE_TIMEOUT`（`retryable=True`）、`STALE_BRANCH`、`STALE_TAIL_TURN`、`SYNC_MISMATCH`、`UNEXPECTED_CONFIRM_REQUIRED`、`MCP_*` 会话/传输码等。通道 B **不抛出**，而是转换为 `ReadOnlyToolResultDTO(is_infra_fault=True, fault=...)` | 图节点统一捕获并路由 `HumanGateNode`（`INFRA_FAULT_RECOVERY`）。**按 `confirmation_sent` 二分**：`False` 表示二次确认未发出（首发阶段故障；**不能据此断言未写**），`True` 表示确认调用已发出或之后出错（结果未知，必须冻结授权防双花）。**禁止自动重试/重放**；先只读对账，再按 §8.4 `aclose()` + 显式重建 + 重新同步。`ADAPTER_CLOSE_TIMEOUT` 可直接再次 `await aclose()` 续收；`retryable=True` 不代表可重放写，仅提示生命周期/队列类可恢复等待或重建后处理 |
| `MediaAssetNotFoundError` | `orchestrator/ports.py`；`Civ5OrchestratorError` | `image_ref_id`（只读脱敏）、`code`（默认 `MEDIA_ASSET_NOT_FOUND`）、`message`、`retryable=False`、`details`（合入 `image_ref_id` 及 `reason` 等）、`to_dict()`（额外含 `image_ref_id`）、`__cause__`；构造签名 `(image_ref_id, message=None, *, code=..., retryable=False, details=None, secret_values=())` | 由 `MediaAssetStorePort` 实现（如 `foundation.MediaAssetStore`）在 `get_asset_meta(image_ref_id)` / `resolve_local_path(image_ref_id)` 找不到资产或 `.meta.json` 损坏时抛出（含旧版 `ShortCodeEntryDTO.entity_id` 为整数的遗留 `.meta.json`，`details["reason"]=="meta_file_corrupted"`、`__cause__` 为 `ValidationError`）；`list_turn_assets` 枚举时跳过损坏/旧版项；**不是 `game_adapter` 端口自身抛出的异常**（适配器只调用 `put_png`） | 视为「资产引用失效/缺失」，不按路径猜测、不迁移改写旧资产、不静默换引用重试；`M6-Lite` 显示资产缺失提示，`control_plane` 触发该 `image_ref_id` 所属回合重新 `sync_turn_context` 或重新生成局部图获取新 `ImageRefDTO`；可安全记录脱敏后的 `image_ref_id`/`details` |
| 内置 `ValueError` | Python 内置；`ReadParamValidationError` 为内部子类但不外抛 | —（`ReadParamValidationError` 内部字段 `error_code`/`message`/`remediation` 均在 `invoke_tool` 内转为回执） | **通道 A 本地参数/前置违约**（零 MCP 下行）：`get_tactical_candidates` 的非法 `unit_ref`/`target_coords`/缓存未同步或已失效/非当前视野唯一存活己方单位/目标坐标非法；`end_turn_and_wait_sync` 的非法 `after_turn_seq`/`auto_skip_ready_units`/`wait_timeout_sec` 或未同步；`execute_command` 非 `AtomicGameCommandDTO`；`save_turn_snapshot` 非字符串/空白 `tag`；`load_turn_snapshot` 非字符串/空白 `snapshot_path`。**通道 B**：`list_tool_specs` 非法角色；`invoke_tool` 的 `tool_call` 非 `ToolCallDTO`、或 `call_id`/`tool_name` 为空/含任意空白（含内部空白） | 属编程错误或调用前置条件不满足：修正调用参数/角色/标识后再调用，**不要**路由 `HumanGateNode` 或当作基础设施故障；零副作用、零下行（`invoke_tool` 标识类除外）可直接在测试断言 `pytest.raises(ValueError)`；生产中由类型与白名单校验在调用前规避 |

> 另：`asyncio.CancelledError`（`BaseException`）在所有端口一律原样透传、不吞取消（写/确认阶段取消按 §6.4.3 登记未决事实且不自动重放）；`GateInterruptMismatchError` 属 `control_plane` 人类闸门批复契约，与本包无关；`Civ5OrchestratorError` 系全部跨包领域异常基类，其 `code`/`message`/`details`/`to_dict()` 构造期与出口双重脱敏。

### 8.6 未决边界、阶段稿声明与 S4/S5 交接

#### 8.6.1 已记录的未决边界与风险

| 序 | 未决边界/风险 | 现状与来源 | 影响与交接窗口 |
| :---: | :--- | :--- | :--- |
| 1 | **`E7-mock-diplo` 仅修复 M2 MOCK 的询价 `applied=False`；实机 Lua 侧询价 `applied` 语义同步留待 LIVE 实机联调前对齐** | 特批 `P1-CR-03` / `E7-mock-diplo`（`eb0386f` 签结）仅最小修复 `mcp_server/_mock_v2_diplo.py` 与 `tests/m2/test_m2v2_wpd_diplomacy.py`：`propose_or_execute_deal(..., evaluate_only=True)` 在 MOCK 上零副作用且返回 `applied=False`。实机 Lua 侧询价此前同样置 `applied=true`，尚未修改；B 扩展 `evaluate_diplomatic_deal` 对原始回包与 `ProposeDealResultDTO` 两侧严格核对 `evaluate_only is True` 且 `applied is False`，实机返回 `applied=true` 时会被 fail-closed 判为 `MCP_PROTOCOL_PAYLOAD_CORRUPTED` 故障回执 | 当前询价工具仅在 MOCK（只读与可写）实证；接 LIVE 实机前须将 Lua 侧 `evaluate_only` 询价契约对齐为 `applied=false` 并完成实机联调；归属后续 LIVE 集成阶段，不在 S3/S4 内改 `mod/` |
| 2 | **既有 S1 `test_layer0_integration.py` Windows `OpenProcess` WinError 5 PID 复用竞态（历史观察项，零残留进程）** | 封版 S1 测试 `tests/m4/game_adapter/test_layer0_integration.py` 进程树清理/查询在 Windows 高频子进程创建下偶发 `OpenProcess` WinError 5（PID 退出/复用竞态），在 E1 三审、T1 离场首轮及 T2 C4 首轮（`test_layer2_t2_snapshot_switch_inflight[streamable-http]` 清理阶段）复现；每次复跑均通过且清理后零残留 `civ5_agent_console.mcp_server` 进程 | 非 `game_adapter` 生产缺陷、未改封版 S1 测试；S4-A/S4-B 全量运行（尤其 `pytest -W error tests/m4/game_adapter`）时按台账纪律如实记录并按复跑核实，不得静默跳过 |
| 3 | **`deal_spec.from_them[].city_id` 仅接受当前视野已登记 `ENEMY_CITY`** | E4 交接登记：`normalize_deal_spec` / `_deal_city` 要求 `from_us[].city_id` 为当前活跃玩家可见 `OUR_CITY`、`from_them[].city_id` 为目标玩家当前视野可见 `ENEMY_CITY`（且处于当前缓存 `VISIBLE` 观察，拒绝迷雾/未探索城市），防止迷雾或未知实体误写；`evaluate_diplomatic_deal` 询价复用同一规范化因而同边界 | 如后续实机需要支持未探索 `tradeable_cities` 的整数 ID 交易，须按包计划另行显式重规划与审批，不得在未审批下放宽；当前边界为有意安全设计 |
| 4 | **跨包 Schema 标识空白边界（`ToolCallDTO` 与 `ReadOnlyToolResultDTO`）** | E6 交接登记：封版 `ToolCallDTO` 仅对 `call_id`/`tool_name` 做去首尾空白校验，而封版 `ReadOnlyToolResultDTO` 额外禁止内部空白；`invoke_tool` 在入口将含内部空白或空白的 `call_id`/`tool_name` 明确作为前置参数违约抛 `ValueError`（不伪造标识、不用 `model_construct` 绕过）；无内部空白标识（含所有合法与非法工具名）均严格返回 `ReadOnlyToolResultDTO` | 暂按现状（入口 `ValueError`）执行；若上游需放开或统一收紧两份 DTO 约束，须走后续跨包契约审批，本包不单方修改 `schemas/*` |
| 5 | **既有 `data/runtime/` 权限受限历史目录（H1 签收前提）** | T2 交接登记：`data/runtime/` 下 5 个历史遗留 `pytest-of-Chen` 目录（`46a1906340`、`633762d6c4`、`8efd17cdff`、`m4p2-stage5/p2-accept-dcea9deb`、`m4p2-stage5/p2-accept-f2362b93` 下）存在 Windows `Access is denied`，非本包测试产生，未改权限亦未删除 | S4-A/S4-B 正式执行冻结验收 C0/H1 全量 `data/` 枚举前须在具备完整读权限的环境处理或协调基线，严禁跳过拒绝访问项；本阶段稿不含任何运行证据与 data 清单 |

#### 8.6.2 本稿性质与 S4/S5 交接清单

1. **阶段稿声明**：本文件当前为 **`M4-Pkg1-S3 V1` 阶段稿**（V1-3a 完成第 1–4 章、V1-3b-1 续写第 5–6 章、V1-3b-2 续写第 7–8 章完成全本阶段稿）。它供 S4-A 专项复验、S4-B 全仓审计与 S5 定稿使用，**尚未经 S4/S5 签收，不得视为最终封版接口文档**；按台账纪律，本文档不承载测试运行日志、哈希指纹等运行证据（运行证据见 `M4-Pkg1-S3任务进度.md` §六）。
2. **本次范围边界**：V1-3b-2 仅填充第 7、8 章并替换原 V1-3b 占位；第 1–6 章保持原样。文首与文档控制信息（WARNING 标注「第 1–4 章」、`编写窗口`、`章节范围` 中「第 5–8 章（V1-3b 续写占位）」）因白名单限制未改，留 **S5 定稿**统一更新为全本（第 1–8 章）并移除阶段稿与占位措辞。
3. **留 S4-A / S4-B 的验证事项**：
   - **S4-A（专项全量验收）**：`tests/run_m4pkg1_tests.py` 默认、`--strict-all`、`-k layer2` 及负向无匹配 `--filter`（按契约非零退出码）；`pytest -v -W error tests/m4/game_adapter`；对照 `M4-Pkg1验收要求.md` 与 `M4-Pkg1-S3验收要求.md`（v1.1 再冻结）核验 AC-01~AC-10（并回归 S1/S2 已签收项），包括三端口 `inspect.signature` 逐符号对账、100% 中文 docstring 审计、27 项只读规格对账与双角色副本隔离。
   - **S4-B（全仓零回归与基线审计）**：全仓 6 套上游回归（`--with-regression`）、根目录 `pytest`、以及基于 `8ec5f08` 的逐提交历史与净差异审计（封版目录零改动、`data/` 无残留、S2-E0 六文件零净差异、已闭环特批范围核对）。
   - 上述两项均未在本阶段稿内执行或记录；本稿不代替 S4 验收证据。
4. **留 S5 的定稿与回写事项**：
   - 本说明书正式定稿（更新文档控制信息与 WARNING 标注为正式版、移除阶段稿声明、按 S4 复验结论修正任何差异、完成跨模型复审 `PASS`）；
   - 包验收签收表（`M4-Pkg1验收要求.md` 等）与上位 `docs/M4/docs/模块4设计进度.md` 总表及会话日志回写（`M4-Pkg1` 状态、S3/S4 结论）；S3 不提前签 AC-11/12、包验收表、模块总表或 S5 结项。
5. **特批闭环记录（引用）**：`P1-CR-02` / `E3-protocol`（`protocol.py` 保持 8 公开字段、仅增 `weakref_slot=True` 与框架前拒弱引用凭证注册表/只读校验函数 `is_verified_framework_precheck_outcome`）与 `P1-CR-03` / `E7-mock-diplo`（M2 MOCK 询价零副作用并返回 `applied=False`）均已随 E3/E7 签结关闭并经验收要求 v1.1 纳入 H1 精确审计；完整审批与证据见 `M4-Pkg1-S3任务进度.md` §六，本稿仅作接口语义引用，不重复承载证据。

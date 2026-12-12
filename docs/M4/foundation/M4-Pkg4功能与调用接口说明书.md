# 模块 4 基础支撑子包（`orchestrator.foundation` / M4-Pkg4）功能与调用接口说明书

> **定位**：面向模块 4 下游子包（`game_adapter`、`agent_graph`、`control_plane`）、交互外壳（`M6-Lite` / 未来 `M6 TUI`）与离线蒸馏管线（未来 `M5`）的权威功能与调用接口说明书。本文档 100% 对齐 `civ5_agent_console.orchestrator.foundation` 已落地源码，所有构造签名、方法签名、参数默认值、异常类型、配置约束与目录布局均经逐行核对。
> **核心源码**：
> - [`__init__.py`](../../../src/civ5_agent_console/orchestrator/foundation/__init__.py)
> - [`_storage.py`](../../../src/civ5_agent_console/orchestrator/foundation/_storage.py)
> - [`media_asset_store.py`](../../../src/civ5_agent_console/orchestrator/foundation/media_asset_store.py)
> - [`handoff_store.py`](../../../src/civ5_agent_console/orchestrator/foundation/handoff_store.py)
> - [`trajectory_logger.py`](../../../src/civ5_agent_console/orchestrator/foundation/trajectory_logger.py)
> - [`model_factory.py`](../../../src/civ5_agent_console/orchestrator/foundation/model_factory.py)
> - 抽象端口与异常基类：[`ports.py`](../../../src/civ5_agent_console/orchestrator/ports.py)

---

## 1. 定位、能力边界与架构红线

### 1.1 四大组件定位与排除边界

| 组件 | 实现端口 | 核心职责 | 明确排除边界（不做什么） |
| :--- | :--- | :--- | :--- |
| **`MediaAssetStore`** | `MediaAssetStorePort` | 不可变态势图 PNG 实体、`.meta.json` 视口/短码元数据与全局权威发布索引 `_index.json` 的安全落盘、冷启动路径延迟解析、元数据还原与按回合完好资产列举。 | 不负责离屏渲染与图像处理（零 `PIL` 依赖）；不将 PNG 二进制或 Base64 混入 `ImageRefDTO`；不承担过期资产自动 GC。 |
| **`HandoffStore`** | `HandoffStorePort` | 按 `game_id` 隔离持久化跨回合终版交接文书（`HandoffDocumentDTO`）与长期战略账本（`StrategicLedgerDTO`）；提供账本/历史独立加载、零 LLM 确定性近窗摘要与多字段历史检索。 | 不调用任何大模型生成摘要（零 `llm_gateway` 依赖）；不做账本字段级增量 Merge（`ledger_patch` 为整表原子替换）；不感知回合编排状态机或 Checkpoint。 |
| **`TrajectoryLogger`** | `TrajectoryLoggerPort` (+ `aclose()`) | 在线蒸馏轨迹采集（`jev_samples.jsonl`、`tier2_traces.jsonl`）、Tier 3 步进明细外置（`step_logs/`）、崩溃防重放在途标记管理（`inflight/`）、Turn `N+1` 单位存活回填与人类纠偏幂等两步提交（`overrides.jsonl`）；持久化采用**单文件原子替换**（跨文件无事务原子性）。 | 不负责模型训练/样本导出（属 `M5`）；`persist_tier3_run` **绝不**提前清除在途标记；不硬编码《文明 5》战斗/单位规则。 |
| **`ModelFactory`** (+ `ManagedLlmCancelScope`) | `ModelFactoryPort` (+ `LlmCancelScopePort`) | 薄封装已封版 `llm_gateway`，提供 KV-Cache 前缀顺序锁定、`ImageRef` 出站延迟读盘、超预算一次性安全摘要折叠、跨线程双路径取消、`LLM_STREAM_CHUNK` 事件封套转发、`evaluate_kev` 双模判别、角色路由原子热切与优雅排空关闭。 | 不执行 MCP 工具调用（强制 `allow_mcp_tools=False`、`force_disable_mcp=True`）；不做多轮循环压缩；不吞掉底层网关业务异常；不内置《文明 5》规则打分快通道。 |

### 1.2 架构红线（`M4-R01` / `M4-R02` / `M4-R04` / `M4-R08`）

1. **零 UI 与零编排/协议重依赖（`M4-R01` / `M4-R02`）**：
   - 全包严禁直接、相对或动态（`__import__` / `importlib`）导入 `mcp`、`mcp_server.*`、`langgraph`、`PIL`、`textual`、`cli_console.*` 或兄弟编排子包（`game_adapter`、`agent_graph`、`control_plane`）。
   - 仅 `model_factory.py` 允许薄封装导入已封版 `civ5_agent_console.llm_gateway`；其余实现模块（`_storage.py`、`media_asset_store.py`、`handoff_store.py`、`trajectory_logger.py`）均不直接导入 `llm_gateway`（`__init__.py` 因重导出 `ModelFactory` 会在包初始化时加载 `model_factory`）。
   - 严禁调用 `print()` 或直接访问 `sys.stdout`（避免污染 MCP `stdio` 通道）；内部告警均经标准 `logging` 并通过 `redact_orchestrator_secrets` 脱敏。
2. **态势图二进制与状态轨物理隔离（`M4-R04`）**：
   - `MediaAssetStore.put_png` 签发的 `ImageRefDTO` 仅包含轻量元数据（ID、对局、回合、视口、SHA-256、字节大小、时间戳），绝不夹带 PNG 字节或 Base64。
   - 仅在 `ModelFactory.generate_step` 实际构建出站 `LLMMessageDTO` 时通过 `media_store.resolve_local_path` 延迟物化 `ImageAttachmentDTO(local_path=...)`；摘要折叠阶段绝不读盘，仅转为 `[历史图像引用: <id>]` 文本占位。
3. **100% 零《文明 5》规则耦合（`M4-R08`）**：
   - `HandoffStore` 摘要模板、`TrajectoryLogger.backfill_turn_outcomes` 通用存活回填公式与 `ModelFactory.evaluate_kev` 离线 `mock` 确定性评估桩均严格面向通用开放特征字典，零游戏特定兵种、地形或规则硬编码。
4. **单根目录单写者模型**：
   - 同一存储根目录（`media` / `handoffs` / `trajectories`）在进程内外均遵循**单写者实例**约束，内部经 `ManagedLockedIoExecutor` 按逻辑锁键串行化写入；允许外部进程/组件（如 `M6-Lite`）并发只读消费已原子发布的 PNG、`.meta.json`、`_index.json` 或 JSONL 文件。

---

## 2. 物理存储规范、路径安全与配置项

### 2.1 默认目录布局与 `root_dir` 注入规则

所有三大存储组件均支持构造期可选 `root_dir: Path | str | None = None`：
- **未传 `root_dir`（默认）**：向上探测包含 `pyproject.toml` 或 `src/civ5_agent_console` 目录的仓库根目录（若未命中则回退 `Path.cwd()`），拼接 `data/m4_foundation/<subdir>`（`DEFAULT_FOUNDATION_DATA_SUBDIR = Path("data") / "m4_foundation"`）。
- **显式传入 `root_dir`**：直接以该目录作为对应组件的存储根目录（**不再**自动追加 `media`/`handoffs`/`trajectories` 子目录），并在构造期即刻完成路径合法性与重解析点审计。

默认目录树与落盘文件布局如下：

```text
<repo_root>/data/m4_foundation/
├── media/                                              # MediaAssetStore 默认根目录
│   ├── _index.json                                     # 全局权威发布索引 {"version": 1, "assets": {...}}
│   └── <game_dir>/                                     # encode_game_dir_name(game_id)
│       └── turn_{turn_number:04d}/
│           ├── {image_ref_id}.png                      # 不可变 PNG 实体（img_t{turn:04d}_{uuid12}）
│           └── {image_ref_id}.meta.json                # {"image_ref": ..., "short_codes": [...]}
├── handoffs/                                           # HandoffStore 默认根目录
│   └── <game_dir>/
│       ├── ledger.json                                 # StrategicLedgerDTO（整表原子替换）
│       └── turns/
│           └── turn_{from_turn:04d}.json               # HandoffDocumentDTO
└── trajectories/                                       # TrajectoryLogger 默认根目录
    └── <game_dir>/
        ├── jev_samples.jsonl                           # JevStepTrajectoryDTO（按 record_id 原子重写去重）
        ├── tier2_traces.jsonl                          # Tier2TraceRecordDTO（按 trace_id 原子重写去重）
        ├── overrides.jsonl                             # 人类纠偏审计日志（按 override_id 幂等去重）
        ├── step_logs/
        │   └── turn_{turn_number:04d}_{step_log_ref_id}.json  # Tier 3 步进明细外置文件（t3log_t{turn:04d}_{uuid12}）
        └── inflight/
            └── turn_{turn_number:04d}.inflight.json    # Tier3InFlightMarkerDTO（崩溃防重放在途标记）
```

### 2.2 对局目录编码（`encode_game_dir_name`）与 `game_id` 校验

* **`validate_safe_game_id(game_id)` 校验规则**（违规均抛 `OrchestratorConfigError`）：
  - 必须为非空、非纯空白 `str`，总长度 `1 <= len(game_id) <= 96`；
  - 正则严格匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$`（仅允许 ASCII 字母/数字开头，后续仅限字母、数字、`.`、`_`、`-`，自动拦截 `/`、`\`、控制字符及非 ASCII）；
  - 禁止以点号 `.` 或空格结尾，禁止包含连续点段 `..`；
  - 去除首个点号后的扩展名段并转大写后，禁止命中 Windows 保留设备名：`CON`、`PRN`、`AUX`、`NUL`、`COM1`~`COM9`、`LPT1`~`LPT9`。
* **`encode_game_dir_name(game_id)` 编码规则**：
  - 公式：`f"g_{base64.b32encode(game_id.encode('ascii')).decode('ascii').rstrip('=').lower()}"`。
  - 特性：100% 可逆、无碰撞、纯小写 ASCII，最大长度 `2 + ceil(96 * 8 / 5) = 156 <= 255`，在 Windows NTFS 大小写不敏感文件系统上彻底隔离如 `GameA` 与 `gamea` 的目录别名碰撞，并与按原始精确 `game_id` 划分的内存锁键保持 1:1 严格对齐。

### 2.3 安全路径校验、严格整数校验与原子写盘机制

1. **词法前置拦截（`resolve_foundation_root`）**：
   - 显式 `root_dir` 在任何路径拼接或归一化之前，拒绝非 `Path | str | None`、空/纯空白、控制字符（`ord < 32` 或 `127`）、原始 `..` 路径段，以及半锚定相对路径（Windows 盘符相对路径如 `D:store` / `C:foo\bar`、Windows 无盘符根相对路径如 `\store` 或 `/store`——注：`/store` 在 Windows 上无盘符故作为半锚定相对路径拦截，而在 POSIX 上为合法绝对路径）。
   - 无盘符相对路径仅执行 `Path.cwd() / raw_path`，**绝不**提前调用 `os.path.abspath()` 或 `Path.resolve()`，以保留祖先与自身重解析点供后续检测。
2. **重解析点与目录包含性校验（`assert_not_reparse_point` & `ensure_contained_path`）**：
   - 对 `base_dir` 自文件系统根/盘符逐级向下执行不跟随链接的 `os.lstat`，同时拦截 POSIX 符号链接（`stat.S_ISLNK`）与 Windows 重解析点/目录 Junction（`FILE_ATTRIBUTE_REPARSE_POINT`）。
   - 在探测 `target_path` 子段前，先对未解析路径执行 `abs_target.is_relative_to(abs_base)` 词法越界预检，越界立即抛 `OrchestratorConfigError`，不向根目录之外泄露 `os.lstat` 探测。
   - 再对 `abs_base` 向下的每个已存在子段执行 `assert_not_reparse_point`，全部通过后执行 `resolve()` 并二次验证 `target_resolved.is_relative_to(base_resolved)`。
   - `HandoffStore` 与 `TrajectoryLogger` 每次读写前额外拦截“目录路径被普通文件占用”或“文件路径被目录占用”的错位占位异常。
3. **严格整数校验（`validate_strict_int` / `validate_safe_turn_number`）**：
   - 拒绝 `bool`（Python 中 `bool` 是 `int` 子类）、`float`（即使如 `1.0`）及其他非 `int` 类型，并检查 `value >= min_value`（回合号 `min_value=0`），违规统一抛 `OrchestratorConfigError`。
4. **原子写盘协议（`atomic_write_bytes` / `atomic_write_text` / `atomic_write_json`）**：
   - 自动 `mkdir(parents=True, exist_ok=True)`，在同一目标目录下创建唯一临时文件（前缀 `.{target_path.name}.`，后缀 `.tmp`），写入数据并执行 `flush()` + `os.fsync(fileno)`；
   - 退出 `with` 块**显式关闭文件句柄**后再执行 `os.replace(tmp_path, target_path)`（规避 Windows 打开句柄共享冲突）；
   - 若写入或替换失败，在 `finally` 中尽力 `unlink(missing_ok=True)` 清理残留临时文件，确保目标旧文件完好无损、JSON/JSONL 零半行。

### 2.4 `ModelFactoryConfig` 配置项约束表

`ModelFactoryConfig` 为 `@dataclass(frozen=True, slots=True)` 不可变配置类，构造期在 `__post_init__` 中强制校验全部 4 个字段，任一非法即抛 `OrchestratorConfigError`：

| 字段名 | 类型 | 默认值 | 校验约束 | 用途说明 |
| :--- | :---: | :---: | :--- | :--- |
| `context_char_budget` | `int` | `48_000` | 严格整数（拒绝 `bool` / `float`），`>= 1` | 单步出站请求估算字符数阈值，超过时触发一次性安全摘要折叠。 |
| `fold_keep_tail_messages` | `int` | `4` | 严格整数（拒绝 `bool` / `float`），`>= 1` | 摘要折叠时尾部最少保留的消息条数（遇未闭合工具配对链会自动向前扩展）。 |
| `fold_summary_timeout_sec` | `float` | `30.0` | 非布尔 `int` 或 `float` 且为大于 0 的有限实数（拒绝 `bool`、其他非数值类型、`<= 0`、`NaN`、`±Inf`、溢出大整数） | 一次性历史摘要折叠调用 `gateway.generate` 的超时时间（秒）。 |
| `kev_eval_timeout_sec` | `float` | `20.0` | 非布尔 `int` 或 `float` 且为大于 0 的有限实数（拒绝 `bool`、其他非数值类型、`<= 0`、`NaN`、`±Inf`、溢出大整数） | `evaluate_kev` 真实模型分支调用 `provider.generate` 的超时时间（秒）。 |

---

## 3. 包导出总览与公开符号速查表

`civ5_agent_console.orchestrator.foundation.__all__` 严格导出以下 **6 个公开符号**：

| 导出符号 | 类型 | 实现的抽象端口（`orchestrator.ports`） | 所在模块 |
| :--- | :---: | :--- | :--- |
| `MediaAssetStore` | 实现类 | `MediaAssetStorePort` | `foundation.media_asset_store` |
| `HandoffStore` | 实现类 | `HandoffStorePort` | `foundation.handoff_store` |
| `TrajectoryLogger` | 实现类 | `TrajectoryLoggerPort`（外加幂等 `aclose()`） | `foundation.trajectory_logger` |
| `ModelFactory` | 实现类 | `ModelFactoryPort` | `foundation.model_factory` |
| `ModelFactoryConfig` | 冻结配置类 | —（构造 `ModelFactory` 的配置 DTO） | `foundation.model_factory` |
| `ManagedLlmCancelScope` | 实现类 | `LlmCancelScopePort` | `foundation.model_factory` |

> **注**：`foundation._storage` 为包内私有共享底座（前导下划线），不从 `foundation.__all__` 对外暴露；下游子包应始终通过 `civ5_agent_console.orchestrator.ports` 的抽象端口类型进行依赖注入，仅在顶层装配根导入上述公开实现类。

---

## 4. 四大组件公开接口与异常契约详述

### 4.1 `MediaAssetStore`（实现 `MediaAssetStorePort`）

#### 构造签名
```python
class MediaAssetStore:
    def __init__(self, root_dir: Path | str | None = None) -> None: ...
```
- `root_dir` 为 `None` 时默认解析为 `<repo_root>/data/m4_foundation/media`；构造期立即执行路径合法性与重解析点校验。

#### 公开方法详述

| 方法精确签名 | 返回值 | 关键语义与边界行为 |
| :--- | :--- | :--- |
| `async def put_png(self, game_id: str, turn_number: int, png_bytes: bytes, viewport: MapViewportSpecDTO, short_codes: Sequence[ShortCodeEntryDTO]) -> ImageRefDTO` | `ImageRefDTO` | 1. 严格校验 `game_id`、`turn_number`、`png_bytes`（非空 `bytes` 且以标准 8 字节 PNG 魔数 `b"\x89PNG\r\n\x1a\n"` 开头）、`viewport`（`MapViewportSpecDTO`）与 `short_codes`（非文本/字节序列，逐项为 `ShortCodeEntryDTO` 并深拷贝）。<br>2. 生成 `image_ref_id = f"img_t{turn:04d}_{uuid4().hex[:12]}"`、64 位小写 `sha256`、`byte_size` 与 UTC `created_at_iso`。<br>3. 在全局索引锁 `__media_index__` 下严格按 **① 原子写 PNG → ② 原子写 `.meta.json` → ③ 原子更新 `_index.json` 并刷新热缓存** 三步发布；任一步失败均在 `except BaseException` 中尽力删除未提交的 `.meta.json` 与 `.png` 孤儿文件。 |
| `def resolve_local_path(self, image_ref_id: str) -> Path` | `Path`（绝对路径） | **同步方法**。1. 拦截非法 `image_ref_id`（非 `str`、空/含空白、长度 `>128`、含 `..`/控制字符/路径分隔符或 Windows 非法字符 `/ \ : \x00 < > " \| ? *`），以安全非空占位符 `'<invalid_image_ref_id>'` 构造并抛 `MediaAssetNotFoundError`（绝不泄露底层 `ValueError`）。<br>2. 优先查内存热缓存 `_index_cache`，未命中时在 `threading.RLock` 保护下从磁盘重读 `_index.json`（原生支持进程重启冷启动）。<br>3. 校验索引中 `png_rel_path` 为无锚点纯相对路径，经 `ensure_contained_path` 检查重解析点并**仅确认磁盘 PNG 文件存在（不校验 PNG 魔数或 SHA-256）**。 |
| `async def get_asset_meta(self, image_ref_id: str) -> tuple[ImageRefDTO, list[ShortCodeEntryDTO]]` | `(ImageRefDTO, list[ShortCodeEntryDTO])` | 在工作线程内复用单次索引查找 `_resolve_entry_and_png_sync`（消除先查路径再查缓存的 TOCTOU 窗口），确认磁盘 PNG 文件存在（**不校验 PNG 魔数或 SHA-256**），且 `.meta.json` 存在、通过 Pydantic 校验及 `.meta.json` 内 `image_ref.image_ref_id == image_ref_id`；否则抛 `MediaAssetNotFoundError`。 |
| `async def list_turn_assets(self, game_id: str, turn_number: int) -> list[ImageRefDTO]` | `list[ImageRefDTO]` | 校验 `game_id`、`turn_number` 及目录安全边界；刷新 `_index.json` 快照，按精确 `game_id` 与非布尔 `turn_number` 筛选条目：<br>1. 先经 `_is_safe_index_rel_path` 对索引记录的相对路径做基础校验，**自动跳过绝对路径、含 `..` 等未通过基础相对路径校验的条目**；<br>2. 通过基础校验后，调用 `ensure_contained_path` 审计路径安全性，**若指向符号链接/重解析点或目录越界则直接抛出 `OrchestratorConfigError`**；<br>3. 再核验 PNG 与 `.meta.json` 实存、元数据反序列化与三元组匹配，以及 **PNG 字节完整性校验（非空、PNG 魔数、`len == byte_size`、`sha256` 一致，仅在本方法执行）**，自动跳过文件缺失、元数据损坏或 PNG 魔数/长度/SHA-256 不匹配的条目；最终按 `(created_at_iso, image_ref_id)` 升序返回。 |

#### `MediaAssetStore` 抛出异常契约

| 异常类型 | 触发条件 |
| :--- | :--- |
| `OrchestratorConfigError` | 构造期 `root_dir` 非法/含重解析点；`put_png`/`list_turn_assets` 的 `game_id`/`turn_number`/`png_bytes`/`viewport`/`short_codes` 校验失败；磁盘 `_index.json` 损坏或 JSON 根节点/`assets` 结构非法；索引或资产路径命中符号链接/Junction 或目录越界。 |
| `MediaAssetNotFoundError` | `resolve_local_path` 或 `get_asset_meta` 收到非法格式 `image_ref_id`（`image_ref_id` 属性为 `'<invalid_image_ref_id>'`）；索引未命中；索引相对路径非法；PNG 文件缺失，或 `.meta.json` 文件缺失/损坏（注：`resolve_local_path` 与 `get_asset_meta` 仅确认 PNG 文件存在，不校验 PNG 字节内容；PNG 内容损坏仅在 `list_turn_assets` 中检出并跳过）；`.meta.json` 内 `image_ref_id` 与请求不一致。 |
| `OSError` | 底层磁盘写入/替换阶段发生系统 I/O 错误（如磁盘满、权限拒绝等）原样透传。 |

---

### 4.2 `HandoffStore`（实现 `HandoffStorePort`）

#### 构造签名
```python
class HandoffStore:
    def __init__(self, root_dir: Path | str | None = None) -> None: ...
```
- `root_dir` 为 `None` 时默认解析为 `<repo_root>/data/m4_foundation/handoffs`；构造期校验路径安全且未被非目录文件占用。

#### 公开方法详述

| 方法精确签名 | 返回值 | 关键语义与边界行为 |
| :--- | :--- | :--- |
| `async def load_turn_memory(self, game_id: str, current_turn: int, recent_window: int = 4) -> TurnMemoryBundleDTO` | `TurnMemoryBundleDTO` | 1. 严格校验 `game_id`、`current_turn >= 0`、`recent_window >= 0`。<br>2. 在按 `game_id` 隔离的互斥锁内**独立加载** `ledger.json`（存在即原样返回，即使尚无早于 `current_turn` 的历史交接也不受过滤影响）。<br>3. 独立扫描 `turns/turn_*.json`，仅保留 `from_turn < current_turn` 的交接文书并按 `from_turn` 降序排列：<br>&nbsp;&nbsp;- 无历史时 `last_turn_handoff=None, recent_turn_summaries=[]`；<br>&nbsp;&nbsp;- 否则 `prior_docs[0]` 作为 `last_turn_handoff`，其余取前 `recent_window` 条（`prior_docs[1 : 1 + recent_window]`）反转为 **`from_turn` 升序**，经零 LLM 确定性模板格式化为 `recent_turn_summaries`（**与 `last_turn_handoff` 严格零重复**；`recent_window=0` 时返回空列表）。<br>4. 确定性单行摘要模板：`[Turn {from_turn}] 战略={≤80字符} \| 执行={≤80字符或'无'} \| 行动={n}项 \| 威胁={n}项 \| 外交={n}条`。 |
| `async def query_handoff_history(self, game_id: str, start_turn: int \| None = None, end_turn: int \| None = None, keyword: str \| None = None, limit: int = 5) -> list[HandoffDocumentDTO]` | `list[HandoffDocumentDTO]` | 1. 严格校验 `game_id`、`start_turn >= 0`、`end_turn >= 0`（两者皆非 `None` 时要求 `start_turn <= end_turn`）、`limit >= 1`、`keyword` 为 `str \| None`（纯空白等效不过滤）。<br>2. 在按 `game_id` 隔离的互斥锁内按 `[start_turn, end_turn]` **闭区间**过滤，并对去除首尾空白后的 `keyword` 执行 **8 域大小写不敏感（`casefold()`）子串匹配**：`long_term_strategy`、`chief_tactical_notes`、`tier3_execution_summary`、`active_operations[*]`、`unresolved_threats[*]`，以及每条 `diplo_records[*]` 的 `prompt_summary`、`decision_action`、`decision_reason`。<br>3. 按 `from_turn` 降序截断前 `limit` 条返回。 |
| `async def commit_turn_handoff(self, game_id: str, final_handoff: HandoffDocumentDTO, ledger_patch: StrategicLedgerDTO \| None = None) -> Path` | `Path`（交接文书绝对路径） | 1. 校验 `game_id`、`final_handoff` 类型及 `final_handoff.game_id == game_id`、`from_turn >= 0`；若传入 `ledger_patch`，校验其类型、`ledger_patch.game_id == game_id` 及 `updated_turn >= 0`。<br>2. 若 `final_handoff.finalized_at_iso.strip()` 为空，通过 `model_copy(deep=True, update=...)` 自动补齐 UTC 时间戳（**绝不原地修改调用方入参**）。<br>3. 按 `game_id` 持锁两步原子写入：**① 原子写 `turns/turn_{from_turn:04d}.json` → ② 若 `ledger_patch is not None`，整表原子替换 `ledger.json`**（未传 `ledger_patch` 时不破坏既有账本）。若第 ② 步失败，旧 `ledger.json` 保持完好，调用方原参数重试可幂等补齐。 |

#### `HandoffStore` 抛出异常契约

| 异常类型 | 触发条件 |
| :--- | :--- |
| `OrchestratorConfigError` | 构造期 `root_dir` 非法/被非目录占用/含重解析点；任意入参类型或范围非法（含 `start_turn > end_turn`、`limit < 1`、`game_id` 不匹配）；磁盘目录/文件错位占位；既有 `ledger.json` 或 `turn_*.json` JSON 损坏、Schema 校验失败或内部 `game_id` 与目标对局不一致；创建 `turns/` 目录遇占位/权限错误。 |
| `OSError` | `atomic_write_json` 实际落盘阶段发生底层磁盘 I/O 错误原样透传。 |

---

### 4.3 `TrajectoryLogger`（实现 `TrajectoryLoggerPort` + `aclose()`）

#### 构造签名
```python
class TrajectoryLogger:
    def __init__(self, root_dir: Path | str | None = None) -> None: ...
```
- `root_dir` 为 `None` 时默认解析为 `<repo_root>/data/m4_foundation/trajectories`；构造期校验路径安全且未被非目录文件占用。

#### 公开方法详述

| 方法精确签名 | 返回值 | 关键语义与边界行为 |
| :--- | :--- | :--- |
| `async def enter_tier3_inflight(self, marker: Tier3InFlightMarkerDTO) -> Tier3InFlightMarkerDTO \| None` | `Tier3InFlightMarkerDTO \| None` | 校验实例未关闭与 `marker` 类型/路径安全；按 `marker.game_id` 持锁检查 `inflight/turn_{turn_number:04d}.inflight.json`：<br>- **已存在旧标记**：反序列化校验 `(game_id, turn_number)` 一致后**原样返回旧标记且绝不覆写磁盘**（通知上游触发崩溃残局重扫）；<br>- **不存在旧标记**：原子落盘新标记并返回 `None`。 |
| `async def clear_tier3_inflight(self, game_id: str, turn_number: int) -> None` | `None` | 校验实例未关闭、`game_id` 与 `turn_number`；按 `game_id` 持锁幂等删除 `inflight/turn_{turn_number:04d}.inflight.json`（文件不存在时静默成功）。 |
| `async def persist_tier3_run(self, game_id: str, turn_number: int, step_details: Sequence[dict[str, Any]], jev_samples: Sequence[JevStepTrajectoryDTO]) -> str` | `str`（`step_log_ref_id`） | 1. 校验实例未关闭、`step_details` 为可严格 JSON 序列化（`allow_nan=False`）的映射序列、`jev_samples` 各项 `(game_id, turn_number)` 与入参一致。<br>2. 采用**单文件原子替换**顺序两步写入（跨文件无事务原子性）：先生成 `step_log_ref_id = f"t3log_t{turn:04d}_{uuid4().hex[:12]}"` 并原子写入 `step_logs/turn_{turn:04d}_{step_log_ref_id}.json`。<br>3. 再在 `jev_samples` 非空时，读取既有 `jev_samples.jsonl`，按 `record_id` 保持首次出现顺序幂等去重合并并整文件原子重写；**重放同 `record_id` 时保留旧记录的全部既有非空派生字段**（`survived_next_turn`、`next_turn_hp_delta`、`outcome_score`、`human_override_label`）。注：若第 3 步（写 `jev_samples.jsonl`）失败，第 2 步已写入的步进 JSON 仍会保留；重试会生成新的 `step_log_ref_id`，`record_id` 幂等去重仅覆盖 `jev_samples.jsonl`。<br>4. **严格遵守 `M4-SYNC-03`：绝不提前删除在途标记**。 |
| `async def log_tier2_trace(self, trace: Tier2TraceRecordDTO) -> str` | `str`（`trace.trace_id`） | 校验实例未关闭及 `trace` 类型；按 `trace.game_id` 持锁读取 `tier2_traces.jsonl`，按 `trace_id` 幂等去重合并（**重放时保留既有非空 `human_override_label`**）并整文件原子重写，返回 `trace.trace_id`。 |
| `async def backfill_turn_outcomes(self, game_id: str, current_turn: int, survival_snapshot: Sequence[UnitSurvivalSnapshotDTO]) -> int` | `int`（本次回填条数） | 1. 校验实例未关闭、`game_id`、`current_turn >= 0` 及 `survival_snapshot` 各项类型；`current_turn == 0` 直接返回 `0`。<br>2. 仅处理 `turn_number == current_turn - 1` 且 `survived_next_turn is None` 的样本（天然幂等）。<br>3. **防短码漂移匹配优先级**：① 优先读取 `sample.unit_ref`（若为非布尔 `int` 则直接使用，**即使 `state_features["unit_id"]` 同时为非布尔 `int` 且值不同亦以 `sample.unit_ref` 为准**）；仅当 `sample.unit_ref` 不是非布尔 `int` 时，才回退读取 `state_features["unit_id"]`（非布尔 `int`）；一旦解析出整数 ID 即**仅查 `by_unit_id`（绝不回退短码）**；② 仅当两处均无非布尔整数 ID 且 `sample.unit_ref` 为 `str` 时才回退查 `by_short_code`，若命中多条歧义快照则记录脱敏警告并跳过该样本。<br>4. **结果回填与大整数安全**：<br>&nbsp;&nbsp;- 命中且 `alive=True`：`survived_next_turn=True`，`outcome_score=round(0.5 + 0.5 * (hp / max_hp), 4)`，`next_turn_hp_delta` 对非布尔 `int` 直接做任意精度整数差 `current_hp - prev_hp`（免疫如 `10**400` 溢出），对有限 `float` 做 `current_hp - int(round(prev_hp))`，其余填 `None`；<br>&nbsp;&nbsp;- 未命中或 `alive=False`：`survived_next_turn=False`、`next_turn_hp_delta=None`、`outcome_score=-1.0`。<br>5. 有变更时整文件原子重写 `jev_samples.jsonl` 并返回更新条数。 |
| `async def log_human_override(self, game_id: str, turn_number: int, target_record_ids: Sequence[str], override_reason: str, replacement_summary: str) -> None` | `None` | 1. 校验实例未关闭、`override_reason` 非空 `str`、`replacement_summary` 为 `str`、`target_record_ids` 为非空字符串序列（逐项非空去重）。<br>2. 组装标签 `f"{override_reason.strip()}: {replacement_summary.strip()}"` 与确定性审计 ID `override_id = f"ovr_{sha256(canonical_json)[:16]}"`。<br>3. 按 `game_id` 持锁执行**单文件原子替换 + 先标签后审计的幂等两步提交**（跨文件无事务原子性，后一步失败时前一步已生效，调用方可原参数安全重试）：① 分别原子更新 `jev_samples.jsonl`（按 `record_id`）与 `tier2_traces.jsonl`（按 `trace_id`）命中记录的 `human_override_label`；② 最后若 `overrides.jsonl` 尚未包含该 `override_id`，追加审计记录并整文件原子重写（重复调用零重复审计行）。 |
| `async def aclose(self) -> None` | `None` | 委托 `ManagedLockedIoExecutor.aclose_and_drain` 同步置闭（后续新调用立即抛 `OrchestratorConfigError(code="TRAJECTORY_LOGGER_CLOSED")`），共享排空全部在途与排队写盘任务；幂等且支持并发调用与等待者取消保护。 |

#### `TrajectoryLogger` 抛出异常契约

| 异常类型 | 触发条件 |
| :--- | :--- |
| `OrchestratorConfigError` | 实例已关闭（`code="TRAJECTORY_LOGGER_CLOSED"`）；构造期 `root_dir` 非法/占位/含重解析点；任意入参类型、范围、`(game_id, turn_number)` 一致性或 `step_details` JSON 序列化（含 `NaN`/`Inf`）校验失败；既有 JSONL/在途标记文件损坏、校验失败或 `game_id`/`turn_number` 不一致；目录/文件错位占位或创建目录遇占位/权限错误。 |
| `OSError` | 底层 `atomic_write_json` / `atomic_write_text` 写盘阶段或 `unlink` 发生系统 I/O 错误原样透传。 |

---

### 4.4 `ModelFactory` 与 `ManagedLlmCancelScope`

#### 4.4.1 `ManagedLlmCancelScope`（实现 `LlmCancelScopePort`）

```python
class ManagedLlmCancelScope:
    def __init__(self, *, loop: asyncio.AbstractEventLoop) -> None: ...
    @property
    def is_cancelled(self) -> bool: ...
    @property
    def cancel_reason(self) -> str | None: ...
    def cancel(self, reason: str = "URGENT_HUMAN_INTERJECTION") -> None: ...
    def request_task_cancel_once(self, task: asyncio.Task[Any]) -> bool: ...
    def bind_task(self, task: asyncio.Task[Any]) -> None: ...
    def clear_task(self) -> None: ...
```

* **线程安全与事件循环边界**：
  - **跨线程安全**：`is_cancelled`、`cancel_reason` 与 `cancel(reason=...)` 均可在任意外部线程安全、非阻塞调用。`cancel()` 首次调用锁定原因（非字符串或空白回退为 `"URGENT_HUMAN_INTERJECTION"`，后续重调不覆写首次原因），若已绑定未完成且未派发取消的底层任务，通过 `loop.call_soon_threadsafe(self.request_task_cancel_once, target_task)` 派发（循环已关闭时静默吞 `RuntimeError`，状态已安全保留）。
  - **严格限定所属事件循环线程与入参校验**：`bind_task(task)`、`clear_task()`、`request_task_cancel_once(task)` 均先执行 `_assert_owner_loop_thread`，在非所属事件循环线程或无运行中事件循环时立即抛 `OrchestratorConfigError`；此外 `bind_task(task)` 对非 `asyncio.Task` 参数亦抛出 `OrchestratorConfigError`。
  - **防锁重入死锁与单次取消保证**：`bind_task` 在释放非重入 `threading.Lock` 之后再派发预取消（防“绑定前已取消”场景自锁死锁）；`request_task_cancel_once` 以 `_task_cancel_dispatched` 标志原子确保同一底层 `Task` 合计**最多仅派发一次 `task.cancel()`**。

#### 4.4.2 `ModelFactory`（实现 `ModelFactoryPort`）

#### 构造签名
```python
class ModelFactory:
    def __init__(
        self,
        *,
        media_store: MediaAssetStorePort,
        gateway: LLMGateway | None = None,
        runtime_ctrl: RuntimeControlPort | None = None,
        event_sink: OrchestratorEventSinkPort | None = None,
        config: ModelFactoryConfig | None = None,
    ) -> None: ...
```
- 全部参数均为关键字参数；构造期以 `@runtime_checkable` `isinstance` 严格校验协议与类型，`gateway` 未传时自动调用 `create_default_gateway()`，`config` 未传时使用 `ModelFactoryConfig()`。

#### 模块 4 三角色到网关四角色映射表

| `M4ModelRoleEnum` | 底层 `llm_gateway` `RoleTier` | 支持的调用方法 |
| :--- | :--- | :--- |
| `M4ModelRoleEnum.TIER1_ADVISOR` | `"TIER1_ADVISOR"` | `generate_step`、`switch_role_model`、`get_routing_snapshot` |
| `M4ModelRoleEnum.TIER2_CHIEF` | `"TIER2_CHIEF"` | `generate_step`、`switch_role_model`、`get_routing_snapshot` |
| `M4ModelRoleEnum.KEV_JUDGE` | `"JEV_COLDSTART"` | `evaluate_kev`、`switch_role_model`、`get_routing_snapshot` |

#### 公开方法详述

| 方法精确签名 | 返回值 | 关键语义与边界行为 |
| :--- | :--- | :--- |
| `async def generate_step(self, role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"], static_prefix_blocks: Sequence[str], memory_block: str, messages: Sequence[GraphMessageRecordDTO], tools: Sequence[ToolSpecDTO], *, workspace_scope: str, task_id: str, timeout_sec: float \| None = None) -> ModelStepOutcomeDTO` | `ModelStepOutcomeDTO` | 1. **入口校验与单活约束**：检查未关闭、`role` 在 `{"TIER1_ADVISOR", "TIER2_CHIEF"}`、`messages` 非空、`timeout_sec`（若非 `None`）为正有限实数，且当前无在途 `generate_step`（单活约束）。<br>2. **KV-Cache 前缀锁定**：`system_prompt = "\n\n---\n\n".join(static_prefix_blocks)`（常量 `STATIC_PREFIX_SEPARATOR`），出站消息中若 `memory_block` 非空则始终置顶为首条 `role="user"` 消息。<br>3. **强制禁 MCP 与上下文透传**：摘要折叠与主推理均硬编码 `allow_mcp_tools=False, force_disable_mcp=True` 并透传 `workspace_scope`、`task_id`（摘要折叠使用 `timeout_sec=config.fold_summary_timeout_sec`，主推理使用调用方传入的 `timeout_sec`）。<br>4. **超预算一次性摘要折叠**：当出站估算字符数 `> config.context_char_budget` 时，经 `_compute_safe_fold_split` 至少保留尾部 `fold_keep_tail_messages` 条并向前扩展保护完整 `assistant(tool_calls) -> tool` 多工具配对链及孤儿 `tool` 消息；若 `head_msgs` 为空则跳过并打告警日志；否则执行**恰好一次**纯文本 `gateway.generate(..., system_prompt=FOLD_SUMMARY_PROMPT, workspace_scope=workspace_scope, task_id=task_id, timeout_sec=config.fold_summary_timeout_sec, call_tag=f"{role}:fold_summary")`（历史图像仅占位 `[历史图像引用: <id>]`，绝不读盘），生成 `folded_messages = [GraphMessageRecordDTO(role="user", content=f"[历史对话摘要]\n{summary_text}"), *tail_msgs]`；折叠后若仍超预算仅记警告，**严禁二次循环**。<br>5. **`ImageRef` 延迟读盘**：仅在主推理前对实际出站 `active_messages` 调用 `media_store.resolve_local_path` 构造 `ImageAttachmentDTO(mime_type="image/png", local_path=...)`；任一引用缺失立即抛 `MediaAssetNotFoundError` 且绝不触达主 LLM。<br>6. **事件封套转发与异常隔离**：若注入 `event_sink`，将 `StreamEvent` 封装为 `OrchestratorEventDTO(event_type=LLM_STREAM_CHUNK, is_critical_control=False, seq=实例单调递增, payload=LlmStreamChunkPayloadDTO(..., chunk_seq=ev.seq))`；`emit_event` 抛错时仅记录脱敏警告，绝不中断流式输出。<br>7. **严格快速失败与字段映射**：底层网关异常原样透传；成功时映射 `content`、`thinking_content`、`tool_calls`、`stop_reason`、`folded_messages`、`usage`、`cached_tokens=0`、`provider_id=main_resp.meta.profile_id`、`latency_ms`。<br>8. **`finally` 必解绑**：清空 `_active_step_*`、向 `runtime_ctrl.bind_llm_cancel_scope(None)` 解绑并置位 `done_event`。 |
| `async def evaluate_kev(self, request: KevEvalRequestDTO) -> KevEvalResultDTO` | `KevEvalResultDTO` | 1. 校验未关闭与 `request` 为 `KevEvalRequestDTO`。<br>2. **单次路由快照解析**：入口一次性调用 `profile, resolved_target = _gateway.router.resolve("JEV_COLDSTART")`，全程锁定独立副本免疫并发热切撕裂。<br>3. **`mock` 分支（`profile.provider_type == "mock"`）**：走零规则耦合确定性评估桩，整数特征先按 `[-1_000_000, 1_000_000]` 饱和截断再 `tanh(x / 100.0)`（免疫 `10**400` 溢出）；`ACTION_RANK` 按 `(score 降序, candidate_id 升序)` 稳定排序并映射四档评级（`>=0.5 OPTIMAL` / `>=0.0 VIABLE` / `>=-0.5 RISKY` / 其余 `FORBIDDEN`）；`STEP_ESCALATION` 结合布尔告警比例与数值均值映射 `LEVEL_0`/`LEVEL_1`/`LEVEL_2`；`backend_used="kev_deterministic_stub"`。<br>4. **真实模型分支（非 `mock`）**：先执行 `await self._gateway.__aenter__()` 公开关闭探针（已关闭网关直接抛 `ProviderUnavailableError`，绝不触达 `registry.get_or_create`），再获取 provider 并经 `_run_cancellable_kev_call` 发送冻结 `LLMGenerateRequest(role_tier="JEV_COLDSTART", prompt=request.model_dump_json(), system_prompt=KEV_EVAL_SYSTEM_PROMPT, response_model=KevEvalResultDTO, effort=resolved_target.effort or "low", enable_thinking=bool(resolved_target.enable_thinking), allow_mcp_tools=False, force_disable_mcp=True, timeout_sec=config.kev_eval_timeout_sec, call_tag=f"kev:{request.task_type.value}", model_override=resolved_target.model_override)`；严格校验返回 `parsed_model`（缺省、`task_type` 错配、`ACTION_RANK` 空列表或越界 `candidate_id`/`selected_candidate_id`、`STEP_ESCALATION` 夹带候选或缺失 `escalation_level` 均抛 `StructuredOutputError`），回填真实 `backend_used` 与 `latency_ms`。 |
| `def switch_role_model(self, role: M4ModelRoleEnum, target_spec: str, *, validate_env: bool = True) -> RouteTargetDTO` | `RouteTargetDTO` | 校验未关闭及 `role` 为 `M4ModelRoleEnum`，映射至网关 `RoleTier` 后转发 `_gateway.switch_tier_model(..., validate_env=validate_env)`；底层网关异常原样透传且原路由零污染。 |
| `def get_routing_snapshot(self) -> dict[M4ModelRoleEnum, RouteTargetDTO]` | `dict[M4ModelRoleEnum, RouteTargetDTO]` | 从 `_gateway.get_routing_snapshot()` 仅提取并通过 `RouteTargetDTO.model_copy()` 构造 M4 三角色（`TIER1_ADVISOR`、`TIER2_CHIEF`、`KEV_JUDGE`）的独立只读快照副本字典返回（当前字段均为标量，屏蔽模块 4 未使用角色并防止外部改写污染内部状态）。 |
| `async def aclose(self) -> None` | `None` | 同步置 `_closed = True` 阻断新请求，懒创建并共享 `_close_task`：对在途 `generate_step` 触发作用域取消（原因 `"FACTORY_CLOSED"`）并等待清理退出，对全部在途真实 `evaluate_kev` 触发单次任务取消并等待退出（单条任务异常隔离），最后在 `finally` 中必执行 `await self._gateway.aclose()`。 |

#### `ModelFactory` & `ManagedLlmCancelScope` 抛出异常契约

| 异常类型 | 触发条件 |
| :--- | :--- |
| `OrchestratorConfigError` | `ModelFactoryConfig` 任意字段非法；`ModelFactory` 构造期协议/类型校验失败；工厂已关闭后调用 `generate_step` / `evaluate_kev` / `switch_role_model`；`generate_step` 角色非法、`messages` 为空、`timeout_sec` 非法或违反单活并发约束；`evaluate_kev` / `switch_role_model` 入参类型非法；`ManagedLlmCancelScope` 构造期 `loop` 非法、`bind_task` 收到非 `asyncio.Task` 参数或跨线程误调 `bind_task`/`clear_task`/`request_task_cancel_once`。 |
| `MediaAssetNotFoundError` | `generate_step` 出站延迟解析 `image_ref_ids` 时目标媒体资产缺失或非法（在主 LLM 调用之前快速失败）。 |
| `StructuredOutputError` | `evaluate_kev` 真实模型分支返回的结构化结果缺失 `parsed_model`、`task_type` 错配、`ACTION_RANK` 下 `scored_actions` 为空或包含越界候选 ID（含 `selected_candidate_id` 越界），或 `STEP_ESCALATION` 夹带候选/缺失 `escalation_level`。 |
| `asyncio.CancelledError` | `generate_step` 收到**外层协程取消**时，等待底层 Provider 清理完毕后原样重抛；真实分支 `evaluate_kev` 在被**外层任务取消**或 **`ModelFactory.aclose()` 停机取消**时，等待底层清理后亦可向调用方传播 `asyncio.CancelledError`。 |
| 底层 `llm_gateway` 异常（如 `ProviderUnavailableError`、`ModelSwitchError` 等） | 严格快速失败原样透传，不做静默降级或吞错。 |

---

## 5. 跨包契约对齐要点（`M4-SYNC-03`）

### 5.1 在途标记清除边界（`TrajectoryLogger` ↔ `agent_graph`）

* `TrajectoryLogger.persist_tier3_run` **绝不**提前删除 `inflight/turn_{turn_number:04d}.inflight.json`。
* **唯一合法清除时机**：必须由掌握 LangGraph SQLite Checkpoint 持久化边界的调用方（`agent_graph` / `GraphRunner`）在以下任一确认点之后显式调用 `await trajectory_logger.clear_tier3_inflight(game_id, turn_number)`：
  1. Tier 3 正常执行完成、完成 `persist_tier3_run` **且退出 Checkpoint 已持久落盘确认之后**；
  2. 进程崩溃重启后，由 `enter_tier3_inflight` 检出未封口旧标记并完成残局只读重扫，**且崩溃重扫结果持久化收敛之后**。
* 如此可彻底消除“`persist_tier3_run` 完成 → 退出 Checkpoint 落盘前崩溃 → 重启盲目重放高危写队列”的时间窗。

### 5.2 `ModelFactory.generate_step` 双路径取消传播（对齐《模块4内部接口说明.md》§5.2）

`ModelFactory._run_cancellable_gateway_call` 采用 `done_event.wait()` 循环等待底层 Provider 清理并按严格优先级裁决终态：

| 取消路径 | 触发源 | 底层清理保障 | 最终行为 |
| :--- | :--- | :--- | :--- |
| **作用域取消** | 外部控制线程/协程调用 `scope.cancel(reason)`（例如紧急人类插入或 `aclose()`） | 经 `request_task_cancel_once` 派发单次取消并等待底层 Provider 清理完成（清理期异常脱敏记录并收敛） | 正常返回 `ModelStepOutcomeDTO(cancelled=True, cancel_reason=scope.cancel_reason, folded_messages=...)`（折叠阶段取消时 `folded_messages=None`；主推理阶段取消时保留已完成的 `folded_messages`）。 |
| **外层取消** | 调用方直接对 `generate_step` 协程所属任务执行 `task.cancel()` | 捕获 `CancelledError` 后经 `request_task_cancel_once` 派发单次取消并等待底层 Provider 清理完成（清理期异常脱敏记录并隔离） | **原样重抛捕获到的 `asyncio.CancelledError`**（外层取消优先级严格高于作用域取消与清理期异常）。 |
| **对称双重取消** | 作用域取消与外层取消几乎同时并发触发 | `_task_cancel_dispatched` 原子锁确保对同一底层 `gen_task` **合计仅调用一次 `task.cancel()`**，绝不二次中断 Provider 资源回收 | 按优先级外层取消胜出，等待清理完毕后原样重抛 `asyncio.CancelledError`。 |

* **停机（`ModelFactory.aclose()`）终态区分**：
  - 对在途 `generate_step`：`aclose()` 触发的是**作用域取消** `scope.cancel("FACTORY_CLOSED")`，等待清理后返回 `ModelStepOutcomeDTO(cancelled=True, cancel_reason="FACTORY_CLOSED", ...)`；区别于外部直接 `task.cancel()` 的外层取消（后者在清理后重抛 `asyncio.CancelledError`）。
  - 对在途真实分支 `evaluate_kev`：`aclose()` 经 `_ManagedKevCall.cancel_once()` 触发单次任务取消，等待底层退出后可向调用方传播 `asyncio.CancelledError`。

### 5.3 `cached_tokens = 0` 兼容占位口径

* 已封版上游 `llm_gateway` 当前响应元数据（`LLMResponse.meta.usage`）未上报 Provider 侧真实 KV-Cache 命中 Token 计数。
* `ModelFactory.generate_step` 在构造 `ModelStepOutcomeDTO` 时固定填充 `cached_tokens=0` 作为**未上报兼容占位值**，**不代表真实 KV-Cache 零命中**；上游指标统计与 UI 展示层不得将 `cached_tokens == 0` 误判为前缀缓存失效告警。

---

## 6. 并发模型、`aclose()` 生命周期与所有权注意事项

### 6.1 `ManagedLockedIoExecutor` 单根目录单写者与外层取消保护

* `MediaAssetStore`（全局锁键 `"__media_index__"`）、`HandoffStore`（按原始 `game_id` 分锁）与 `TrajectoryLogger`（按原始 `game_id` 分锁）均通过 `ManagedLockedIoExecutor.run_locked` 调度线程池磁盘写入。
* **外层取消不提前放锁**：受管 `managed_task` 持锁直至 `asyncio.to_thread(func)` 工作线程真正返回后才释放 `asyncio.Lock`，外层通过 `await asyncio.shield(managed_task)` 等待。即使外层协程被取消，底层写盘仍会持锁安全跑完，杜绝新旧写盘乱序覆盖损坏文件。
* **并发只读兼容**：因所有写盘均遵循“同目录临时文件 + `fsync` + 显式关句柄 + `os.replace`”原子替换协议，外部只读消费者（如 `M6-Lite`）可安全并发读取，绝不读到半截文件。

### 6.2 `ModelFactory` 单活约束与 `LLMGateway` 独占所有权

* **单活 `generate_step`**：同一 `ModelFactory` 实例任意时刻仅允许存在 **1 个**在途 `generate_step` 调用，并发重入将立即抛 `OrchestratorConfigError`。
* **并发 `evaluate_kev`**：允许多个 `evaluate_kev` 同时在途，真实模型分支调用统一登记至 `_active_kev_calls`（每项绑定 `_ManagedKevCall` 单次取消保护），由 `aclose()` 统一排空。
* **注入 `LLMGateway` 的独占所有权**：若调用方在构造 `ModelFactory(media_store=..., gateway=gw)` 时显式注入了 `LLMGateway` 实例，**该 `gateway` 的关闭生命周期即由 `ModelFactory` 独占托管**——外部代码在 `ModelFactory.aclose()` 完成前，**严禁**并发直接调用 `gw.aclose()`，否则可能导致在途推理或 Kev 请求触发不可预期的连接池关闭竞争。

### 6.3 `aclose()` 幂等、共享排空与等待者取消保护

| 维度 | `TrajectoryLogger.aclose()` | `ModelFactory.aclose()` |
| :--- | :--- | :--- |
| **关闭后拒新请求** | 在首个 `await` 前同步置 `_closed = True`，新请求在 `check_open` 同步边界立即抛 `OrchestratorConfigError(code="TRAJECTORY_LOGGER_CLOSED")`。 | 在首个 `await` 前同步置 `_closed = True`，新 `generate_step` / `evaluate_kev` / `switch_role_model` 立即抛 `OrchestratorConfigError`。 |
| **幂等与并发汇合** | 懒创建并复用唯一 `_close_task`，多次或并发调用安全汇合同一排空流程。 | 懒创建并复用唯一 `_close_task` 与 `_close_done_event`，多次或并发调用安全汇合；若 `_gateway.aclose()` 抛错，各等待者均一致观测到该异常。 |
| **等待者取消保护** | 外层经 `await asyncio.shield(self._close_task)` 等待，任一等待者被取消不中断在途写盘排空。 | 外层经 `await self._close_done_event.wait()` 等待，任一等待者被取消不中断在途推理/Kev 清理与 `_gateway.aclose()`。 |
| **异常隔离与调用约束** | 排空循环使用 `asyncio.gather(..., return_exceptions=True)` 隔离单条写盘异常。 | 在独立 `_close_task` 中对在途 `generate_step` 触发作用域取消 `scope.cancel("FACTORY_CLOSED")`（调用方收敛返回 `cancelled=True, cancel_reason="FACTORY_CLOSED"`），对全部 `_active_kev_calls` 触发单次任务取消（可向调用方传播 `asyncio.CancelledError`，排空侧单条异常脱敏隔离），`finally` 必关闭底层 `_gateway`；**控制平面必须从独立于在途 `generate_step` 任务的外部协程发起 `aclose()`，避免因在途生成任务自等 `aclose()` 造成死锁**。 |

---

## 7. 面向下游子包的标准调用指引

### 7.1 面向 `game_adapter`（`MediaAssetStorePort`）

* **典型流程**：离屏渲染生成标准 PNG 字节流 → 调用 `image_ref = await media_store.put_png(game_id, turn_number, png_bytes, viewport, short_codes)` → 仅将轻量 `image_ref`（及 `image_ref.image_ref_id`）写入 `TurnSyncContextDTO` 或 `ReadOnlyToolResultDTO`。
* **注意事项**：
  - 传入的 `png_bytes` 必须以标准 8 字节 PNG 魔数开头且非空；
  - `put_png` 成功后资产即通过 `_index.json` 原子发布并可被冷启动与只读端立即可见，无需额外刷盘。

### 7.2 面向 `agent_graph`（`HandoffStorePort` / `TrajectoryLoggerPort` / `ModelFactoryPort`）

* **回合初（`TurnInitNode`）**：
  1. `memory = await handoff_store.load_turn_memory(game_id, current_turn, recent_window=4)`，基于 `memory.strategic_ledger`、`memory.last_turn_handoff` 与 `memory.recent_turn_summaries` 拼装静态 `memory_block`（同回合内保持字节恒定以命中 KV-Cache）；
  2. `await trajectory_logger.backfill_turn_outcomes(game_id, current_turn, survival_snapshot)` 回填上一回合存活奖励。
* **推理节点（`Tier1AdvisorNode` / `Tier2ChiefNode`）**：
  1. 调用 `outcome = await model_factory.generate_step(role=..., static_prefix_blocks=..., memory_block=..., messages=..., tools=..., workspace_scope=..., task_id=...)`；
  2. 若 `outcome.folded_messages is not None`，用其替换图状态中的活跃消息轨；
  3. 若 `outcome.cancelled` 为 `True`，按 `outcome.cancel_reason` 路由至紧急插入或暂停分支（严禁当作模型错误重试）；
  4. 参谋长拆单完成后调用 `await trajectory_logger.log_tier2_trace(trace)`。
* **Tier 3 执行与崩溃防重放（`Tier3ExecutorNode` + `GraphRunner` 边界）**：
  1. 进入前：`existing_marker = await trajectory_logger.enter_tier3_inflight(marker)`；若返回非 `None`，**立即中止队列执行并转入只读残局重扫**；
  2. 执行中：逐项调用 `await model_factory.evaluate_kev(kev_req)` 评估候选动作与步后中断等级；
  3. 退出持久化：`step_log_ref_id = await trajectory_logger.persist_tier3_run(game_id, turn_number, step_details, jev_samples)`，仅将轻量 `step_log_ref_id` 写入图状态；
  4. **Checkpoint 确认后清标**：待图引擎确认退出 Checkpoint 已持久落盘（或崩溃重扫结果持久化收敛）后，再显式调用 `await trajectory_logger.clear_tier3_inflight(game_id, turn_number)`。
* **回合尾与历史查询（`TurnTailSyncNode` / `read_handoff_history`）**：
  - 翻阅历史：`await handoff_store.query_handoff_history(game_id, start_turn=..., end_turn=..., keyword=..., limit=5)`；
  - 回合封口：`await handoff_store.commit_turn_handoff(game_id, final_handoff, ledger_patch=updated_ledger)`（若本回合未改账本传 `ledger_patch=None`）；
  - 人类驳回/纠偏：`await trajectory_logger.log_human_override(game_id, turn_number, target_record_ids, override_reason, replacement_summary)`。

### 7.3 面向 `control_plane`（依赖装配、路由热切与停机顺序）

* **依赖注入**：
  - 将实现了 `RuntimeControlPort` 与 `OrchestratorEventSinkPort` 的控制平面组件注入 `ModelFactory(..., runtime_ctrl=runtime_ctrl, event_sink=event_sink)`；
  - 当人类提交紧急插入时，`control_plane` 仅需在任意线程调用当前已绑定作用域的 `scope.cancel("URGENT_HUMAN_INTERJECTION")`，无需直接触碰底层任务。
* **路由热切与状态快照**：
  - 热切角色模型：`model_factory.switch_role_model(M4ModelRoleEnum.TIER2_CHIEF, target_spec, validate_env=True)`；
  - 查询路由快照：`model_factory.get_routing_snapshot()`（直接返回 M4 三角色独立副本）。
* **进程退出 `aclose()` 推荐顺序**：
  1. 先取消/停止上层编排循环，再调用 `await model_factory.aclose()`（自动取消并排空在途 `generate_step` 与 `evaluate_kev`，并独占关闭 `LLMGateway`）；
  2. 最后调用 `await trajectory_logger.aclose()`，确保所有已提交轨迹与纠偏日志排空落盘。

### 7.4 面向 `M6-Lite`（只读媒体渲染看图）

* 通过只读注入的 `MediaAssetStorePort`（指向同一 `media` 根目录）消费态势图：
  - 按回合列出完好资产：`refs = await media_store.list_turn_assets(game_id, turn_number)`；
  - 读取实体本地路径：`png_path = media_store.resolve_local_path(image_ref_id)`（支持跨进程冷启动直读 `_index.json`）；
  - 读取视口与短码锚点：`image_ref, short_codes = await media_store.get_asset_meta(image_ref_id)`；
  - 捕获 `MediaAssetNotFoundError` 时展示“资产已不可用”占位态；同时需防御性捕获 `OrchestratorConfigError`（如 `_index.json` 损坏、目录命中重解析点/路径越界或非法参数）并给出降级提示，严禁仅捕获 `MediaAssetNotFoundError`；严禁在只读壳中调用 `put_png`。

### 7.5 面向未来 `M5`（离线蒸馏与评估数据消费）

* 按 `<trajectories_root>/<encode_game_dir_name(game_id)>/` 读取对应对局的结构化轨迹资产：
  - `jev_samples.jsonl`：每行一条 `JevStepTrajectoryDTO`（单行紧凑 UTF-8 JSON，已按 `record_id` 去重，包含 Turn `N+1` 回填字段 `survived_next_turn`/`next_turn_hp_delta`/`outcome_score` 及纠偏标签 `human_override_label`）；
  - `tier2_traces.jsonl`：每行一条 `Tier2TraceRecordDTO`（已按 `trace_id` 去重，包含 `human_override_label`）；
  - `overrides.jsonl`：每行一条确定性 `override_id` 去重后的人类纠偏审计记录（含 `target_record_ids`、`override_reason`、`replacement_summary`、`human_override_label`、`recorded_at_iso`）；
  - `step_logs/turn_{turn:04d}_{step_log_ref_id}.json`：按需展开对应 Tier 3 批次的完整步进明细。
* 离线消费方应以只读方式读取，并在解析 `next_turn_hp_delta` 等整数字段时兼容 Python 任意精度整数。

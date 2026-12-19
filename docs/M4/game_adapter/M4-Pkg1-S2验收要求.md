# M4-Pkg1-S2（Layer 1：游戏适配与视觉态势层）刚性验收要求

> [!CAUTION]
> **【冻结锁定声明 · 计划阶段定稿，开发阶段严禁擅自修改】**
> 本文档已完成 `AGY / Gemini 4 Neon (medium)` 第 2 轮独立异构只读全量复审 `VERDICT: PASS`（`0×P0 / 0×P1 / 0×P2`，基线 `c35c908`）并经用户书面确认正式冻结（**冻结基线版本 `v1.0`，正式锁定日期 `2026-12-13`**）。
> 1. 在后续 `S2-E0` ~ `S2-V1` 全周期严禁擅自删减、改写、降级或放宽任一验收条款（`S2-AC-01` ~ `S2-AC-09`）。任一条款未通过时必须修复源码或补齐测试，直至满足基线。
> 2. 唯一例外通道须先在 [`M4-Pkg1-S2任务进度.md`](M4-Pkg1-S2任务进度.md) §六登记并获用户书面审批，获批后方可于本文档 §五留痕并受控修订。
> 3. `S2-V1` 仅允许填写 §四签收表中的验收状态、实测证据摘要与签收会话/日期，严禁改动 §二条款正文。

---

## 一、 验收基准来源与 S2 精确交付白名单

* **多基线提交锚点**：上位冻结基线 `8ec5f08`；S1 起始基线 `bebfae0`；本阶段 `S2-Plan` 起始基线 `c35c908`；`S2-E0` 完工后再冻结锚点 `<E0完工提交SHA>`（于 `S2-E0` 结项时填入 `M4-Pkg1-S2任务进度.md` 交接日志，供 `S2-V1` 审计）。
* **上位与同级依据**：[`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)（计划于 `S2-E0` 受控升版为 `v1.1`）；[`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md)；[`M4-Pkg1-S2任务进度.md`](M4-Pkg1-S2任务进度.md)；[`orchestrator/ports.py`](../../../src/civ5_agent_console/orchestrator/ports.py)；[`模块4内部接口说明.md`](../docs/模块4内部接口说明.md)；[`模块4设计进度.md`](../docs/模块4设计进度.md)。
* **S2 阶段合法写入文件白名单（相对 `Civ5AgentBridge/`）**：
  * **仅限 `S2-E0` 特批受控变更文件**（`P1-CR-01` / `M4-SYNC-04`，`S2-E0` 完工后立即重新冻结，`S2-E1` ~ `S2-V1` 零改动）：
    * `src/civ5_agent_console/schemas/orchestrator.py`（仅 `ShortCodeEntryDTO.entity_id: str` 契约、对应校验与中文注释）
    * `tests/m4/test_m4c0_orchestrator_schemas.py`
    * `tests/m4/foundation/test_media_asset_store.py`
    * `docs/M4/game_adapter/M4-Pkg1验收要求.md`（受控升版至 `v1.1`）
    * `docs/M4/docs/模块4设计进度.md`（§4.3 登记 `M4-SYNC-04`）
    * `docs/M4/docs/模块4内部接口说明.md`（§2、§3.2.1 同步 `entity_id: str` 说明）
  * **`S2-E1` ~ `S2-E3` Layer 1 源码与运行器白名单**：
    * `src/civ5_agent_console/orchestrator/game_adapter/short_codes.py`
    * `src/civ5_agent_console/orchestrator/game_adapter/digest.py`
    * `src/civ5_agent_console/orchestrator/game_adapter/hex_geometry.py`
    * `src/civ5_agent_console/orchestrator/game_adapter/map_legend.py`
    * `src/civ5_agent_console/orchestrator/game_adapter/map_renderer.py`
    * `src/civ5_agent_console/orchestrator/game_adapter/perception.py`
    * `src/civ5_agent_console/orchestrator/game_adapter/__init__.py`
    * `tests/run_m4pkg1_tests.py`
  * **`S2-T1` ~ `S2-T2` Layer 1 测试白名单**：
    * `tests/m4/game_adapter/test_layer1_short_codes_digest.py`
    * `tests/m4/game_adapter/test_layer1_renderer_legend.py`
    * `tests/m4/game_adapter/test_layer1_perception_unit.py`
    * `tests/m4/game_adapter/test_layer1_integration.py`
  * **S2 进度与上位回写白名单**：
    * `docs/M4/game_adapter/M4-Pkg1-S2任务进度.md`
    * `docs/M4/game_adapter/M4-Pkg1-S2验收要求.md`（冻结后仅允许 `S2-V1` 填写 §四签收表）
    * `docs/M4/game_adapter/M4-Pkg1任务进度.md`（`S2-E0` 登记 `P1-CR-01` 并更新 §4.2；`S2-V1` 回写 `S2 ✅` 与交接日志）
* **全周期绝对禁区**：`mod/`、`mcp_server/`、`llm_gateway/`、`orchestrator/foundation/`、`orchestrator/__init__.py`、`orchestrator/ports.py`、除 `orchestrator.py` 外全部 `schemas/*.py`、`pyproject.toml`、`docs/M4/docs/模块4设计说明.md`、S1 Layer 0 源码 `config.py` / `protocol.py` / `mcp_session.py` 及 `test_layer0_*.py`、`M4-Pkg1-S1*.md`、`tests/m4/fakes/`、`data/` 下任何原始快照或残留文件。除明确列出的 `S2-E0` 特批文件及分阶段白名单外，不得创建、修改、删除其他文件。

---

## 二、 S2 专项刚性验收条款（`S2-AC-01` ~ `S2-AC-09`）

### `S2-AC-01`：静态 AST 红线、Layer 1 单向依赖与三核心包零急切加载
* **上位映射**：`AC-01`
* **量化通过判据**：
  1. 全部 6 个 Layer 1 模块 100% 登记入 `LAYER_1_MODULES`；全包禁导红线、动态导入、`print()` / `sys.stdout`、Oracle CLI 字面量、包内 DFS 环路及共享 `tests/m4/fakes/` 违规数均为 `0`。
  2. Layer 0 仍 100% 零 `PIL` 与零 Layer 1/2 依赖；Layer 1 仅 `map_renderer.py` 允许导入 `PIL`；全层零 Layer 2 依赖、零 `orchestrator.foundation` 静态导入。
  3. 独立干净子进程（含 `PYTHONOPTIMIZE=1` 无 `assert` 探针）分别导入 `civ5_agent_console`、`civ5_agent_console.orchestrator`、`civ5_agent_console.orchestrator.ports`，`PIL` / `mcp` / `httpx2` / `langgraph` / `llm_gateway` 命中数均为 `0`；新增 Layer 1 跨层及违规反例 AST 审计检出率 `100%`。

### `S2-AC-02`：受控契约变更、端口逐符号对账与配置校验
* **上位映射**：`AC-02`、`AC-05`、`AC-11`、`AC-12`
* **量化通过判据**：
  1. `P1-CR-01` 与 `M4-SYNC-04` 的审批、修订（含 `M4-Pkg1验收要求.md` `v1.1`）、单测及 `S2-E0` 提交锚点完整齐全。
  2. `ShortCodeEntryDTO.entity_id` 严格为非空且无内部空白的纯 `str`，拒绝 `int` / `bool` / `bytes` / 空串 / 含空白值；五类语义串与嵌套 DTO JSON 无损往返。旧整数 `.meta.json` 触发 `MediaAssetNotFoundError`，兼容性说明已登记且无静默改写。
  3. `ShortCodeResolverPort` 全部 2 个同步方法（`resolve_entity`、`format_index_markdown`）经 `isinstance`、`inspect.signature` 与 `inspect.iscoroutinefunction` 100% 逐符号对齐；`orchestrator/ports.py` 改动数 `= 0`；非法 Layer 1 配置确定性抛出 `OrchestratorConfigError`；`run_m4c0_tests.py --strict-all` 与 `run_m4pkg4_tests.py --strict-all` 退出码均为 `0`。

### `S2-AC-03`：语义化实体编码、整局永久粘性短码、双轨升级演化与迷雾合规
* **上位映射**：`AC-02`、`AC-05`
* **量化通过判据**：
  1. 严格覆盖五类 `ShortCodeEntityKindEnum`（`U*` / `E*` / `C*` / `X*` / `S*`）及精确语义编码：单位（`U*` / `E*`）为 `owner_id:raw_id:Type`，去除 `UNIT_` 前缀；升级当回合为 `owner_id:raw_id:OldType->NewType`，次回合自动收敛为 `owner_id:raw_id:NewType`。我城/敌城（`C*` / `X*`）为 `owner_id:city_id(人口)`，迷雾未知人口为 `owner_id:city_id(?)`，不得把默认 `0` 当作实测人口。城邦（`S*`）为 `城邦类型短码:城邦ID(人口)`，完整覆盖 `CUL` / `MIL` / `MAR` / `MER` / `REL` / `UNK` 六码，且不与敌城 `X*` 重复编双号。
  2. `parse_entity_raw_id(entry) -> int` 对五类编码 100% 精确还原原始整数 ID。`resolve_entity` 同时兼容短码（大小写规范化）、当前语义串、升级/人口变化前旧语义串、M2 原生复合串（如 `"63:501"`）及整数 `raw_id`；严格核验 `expected_kind`（`UNIT` / `CITY` / `PLAYER` / `ANY`），类型不匹配或跨归属歧义一律返回 `None`。
  3. 同一 `game_id` 至少连续 3 回合并同回合重扫，验证旧号永久锁定；退雾/阵亡绝不回收复用，重新可见恢复原号，新实体按前缀尾部单调递增，切换 `game_id` 彻底重置。覆盖同 `raw_id` 自动升级检测（MOCK）与显式 `record_unit_upgrade(...)` 换 ID 继承（LIVE）双轨，禁止无依据猜测继承。退雾/隐藏单位不得出现在公开解析、别名解析或 `format_index_markdown()`；未遇文明真名泄露数 `= 0`。

### `S2-AC-04`：纯内存尖顶六边形几何、三边河流与全 8 类战术叠加渲染
* **上位映射**：`AC-06.2`
* **量化通过判据**：
  1. 尖顶六边形 odd-r 奇偶行邻接（`y=0` 最南、向北递增）、格心投影、六顶点、横向卷绕 `is_wrap_x` 最小跨度与跨接缝拆为两段矩形、规范 `E` / `SE` / `SW` 三边河流定位 100% 校验通过。`has_river=True` 且 `river_edges=[]` 时不得臆造具体河边。
  2. 地形、丘陵、山脉、林地、改良设施、道路、国界与画布边缘 `(x,y)` 空间刻度均有确定性渲染验证。
  3. 全部 8 类 `TacticalOverlayEnum` 逐项开关及组合验证通过。具备数据时产生可区分像素变化，缺数据时安全降为空层且不报错。全景与局部双视口 100% 输出标准 PNG 魔数 `b"\x89PNG\r\n\x1a\n"`，经 `PIL.Image.open` 无错解码且尺寸精确匹配 `MapViewportSpecDTO`。渲染模块直接磁盘文件写入次数 `= 0`。

### `S2-AC-05`：视觉安全铁律——零全局数值 HUD 与战争迷雾零泄露
* **上位映射**：`AC-05.3`、`AC-06.3`
* **量化通过判据**：
  1. 图内全局数值 HUD（金币、科研、文化、信仰、幸福度等）绘制次数 `= 0`。仅改变经济/科研/幸福度等标量且空间输入不变时，渲染解码像素 100% 一致。
  2. 向 `REVEALED_FOG` 迷雾格恶意注入隐藏敌我单位、徽标或未遇文明哨兵名称，渲染像素、短码索引、局部短码列表、动态视图说明及落盘元数据泄露数均为 `0`。显式关闭 `TacticalOverlayEnum.BORDER_AND_FOG` 时，迷雾安全遮罩与零单位隔离仍 100% 强制生效。

### `S2-AC-06`：多模态视觉表达与同源双层图例/动态视图提示词一致性
* **上位映射**：`AC-05.3`、`AC-06.2`、`AC-06.3` 及用户 S2 专项要求 1
* **量化通过判据**：
  1. 五类短码徽标具有可区分几何框与高对比配色；血条比例准确；同格军民双单位错位且无遮挡；画布边缘 `(x,y)` 坐标刻度可定位；ASCII 简码无缺失字形方块。全景自适应容纳全部已探明地块并降低密集标签拥挤度；局部缩放按中心与半径放大，清晰呈现格心坐标及叠加层。
  2. `build_static_legend_prompt()` 跨回合、跨视口字节 100% 稳定，以供 KV-Cache 静态前缀使用；且与 `get_visual_spec()` 单源定义的五类徽标形状/配色、坐标系方向、三边河流、迷雾规则、`entity_id` 语义编码及全部 8 类叠加层含义 100% 逐项一致，动态视口内容污染数 `= 0`。
  3. `build_dynamic_view_description(...)` 精确反映当前视口坐标范围、卷绕区间、实际启用叠加层、局部实体短码/坐标、高亮焦点及缺失数据说明；虚构图层、过期短码及图文描述冲突数均为 `0`。

### `S2-AC-07`：MCP 分页态势感知、降级增强、缓存刷新与资产外置落盘
* **上位映射**：`AC-01`、`AC-06.1`、`AC-06.4`
* **量化通过判据**：
  1. 完整覆盖核心 5 项必选 MCP 工具。任一必选工具失败或传输故障时绝不发布半成品缓存。2 项增强工具仅在 `BUSINESS_REJECTED` 时优雅降级并留温和告警；传输故障与非法载荷按 Layer 0 契约上抛。
  2. `get_explored_map` 严格满足 `1 <= page_size <= 400`。测试覆盖空集、400、401 及以上多页尾页与异常分页（空页却声明 `has_more=True`、重复页、总数漂移），全部确定性失败；合并后唯一坐标数严格等于 `matched_total`，截断、重复及死循环数均为 `0`。
  3. 默认局部看图命中当回合缓存，MCP 往返次数 `= 0`；切局隔离、跨回合失效。`refresh_tiles=True` 仅替换矩形窗口内旧地块，跨 `is_wrap_x` 接缝拆成两段合法矩形。失败或取消均不得污染已提交缓存。
  4. 全景及局部 PNG 100% 经构造期注入的 `MediaAssetStorePort.put_png` 落盘，换取不可变 `ImageRefDTO`（传入匹配视口及关联短码快照）；所有对外 DTO 均不含 PNG 二进制/Base64。`scalar_digest` 与 `survival_snapshot`（存活单位、短码、血量、坐标）逐项精确对账。

### `S2-AC-08`：真实 `civ5-mcp` MOCK 子进程与双快照端到端集成验收
* **上位映射**：`AC-05`、`AC-06`、`AC-11.1`
* **量化通过判据**：
  1. 对接真实 `civ5-mcp` `MOCK` 子进程，分别加载 `default_turn45_ambush.json`（17 探索格，含 3 个隐藏迷雾敌军）及至少 1 份已跟踪 `turn2_live_smoke_*.json`（68 探索格、12 我军/2 敌军），完成端到端全景同步、缩小 `page_size`（如 `<=25`）实证跨页分页、全景与局部缩放高亮渲染、隐藏迷雾敌军零泄露，以及基于 `tmp_path` 局部桩 `MediaAssetStorePort` 的落盘读回。
  2. LIVE 依赖、原始快照修改、`civ5-mcp` 孤儿进程及 `data/` 测试残留数均为 `0`。

### `S2-AC-09`：运行器全模式、100% 中文 docstring、多锚点白名单审计与异构评审闭环
* **上位映射**：`AC-10`、`AC-11`、`AC-12.1`
* **量化通过判据**：
  1. `orchestrator/game_adapter/**/*.py`（含 6 个新增 Layer 1 模块及 `__init__.py`）与 `tests/run_m4pkg1_tests.py` 的模块级及全部公开类/方法/函数中文 docstring AST 覆盖率 `= 100%`。
  2. `tests/run_m4pkg1_tests.py` 默认、`--strict-all`（`-W error` 零警告）、命中 `-k "test_layer1"`、`--with-regression`（6 套上游回归全绿）退出码均为 `0`；负向 `--filter` 归一化返回 `1`；原有阶段 1/2/3 短路契约零破坏；仓库根 `.venv\Scripts\pytest.exe` 全量通过且零失败。
  3. 以 `8ec5f08`、`bebfae0`、`c35c908` 及 `S2-E0` 完工 SHA 多锚点历史与净差异审计。除 `S2-E0` 获批特例且已再冻结文件外，全部封版代码/契约/S1 既有源码及测试 100% 零改动；无越权路径、无 `tests/m4/fakes/`、`data/` 零残留。
  4. `S2-E0` ~ `S2-T2` 逐段及 `S2-V1` 终版全量独立跨模型异构只读评审均达成 `VERDICT: PASS`；完成 §四 9 项签收及上位 `M4-Pkg1任务进度.md` 的 `S2 ✅` 回写。

---

## 三、 `S2-V1` 验收执行命令清单

> 除非显式标注，以下 `pwsh` 命令均在工作区根目录 `C:\Users\Chen\Documents\My Games\Sid Meier's Civilization 5` 执行。根 `pytest` 命令在 `Civ5AgentBridge` 仓库目录执行。

```powershell
# 1. M4-Pkg1 全模式验收与 Layer 1 命中筛选
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py"
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --strict-all
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" -k "test_layer1"
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --filter "__nonexistent_s2_case__" # 预期归一化返回 1
python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --with-regression

# 2. 六套既有回归与契约特批相关严格测试
python "Civ5AgentBridge\tests\run_m2_tests.py"
python "Civ5AgentBridge\tests\run_m3_tests.py"
python "Civ5AgentBridge\tests\run_m4p1_tests.py"
python "Civ5AgentBridge\tests\run_m4p2_tests.py"
python "Civ5AgentBridge\tests\run_m4c0_tests.py" --strict-all
python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" --strict-all

# 3. 仓库根目录全量 pytest
Push-Location "Civ5AgentBridge"
& ".\.venv\Scripts\pytest.exe"
Pop-Location

# 4. 三锚点与 E0 再冻结锚点逐提交历史、净差异、再冻结与 S1 既有文件零侵入审计
$repo = "Civ5AgentBridge"
$e0 = "<S2-E0交接日志记录的完工提交SHA>"
foreach ($base in @('8ec5f08', 'bebfae0', 'c35c908', $e0)) {
  git -C $repo -c core.quotepath=false log --name-status --format="=== %h %s ===" "$base..HEAD"
  git -C $repo -c core.quotepath=false diff --stat $base
}

# 4.1 核验 S2-E0 六份特批受控变更文件在 E0 完工后已完全重新冻结（净差异与后续提交历史均为空）
$e0Refreeze = @(
  'src/civ5_agent_console/schemas/orchestrator.py',
  'tests/m4/test_m4c0_orchestrator_schemas.py',
  'tests/m4/foundation/test_media_asset_store.py',
  'docs/M4/game_adapter/M4-Pkg1验收要求.md',
  'docs/M4/docs/模块4设计进度.md',
  'docs/M4/docs/模块4内部接口说明.md'
)
git -C $repo -c core.quotepath=false diff --exit-code $e0 -- @e0Refreeze
if ($LASTEXITCODE -ne 0) { throw '违规：S2-E0 特批再冻结文件在 E0 后存在净差异' }
$e0AfterHistory = @(git -C $repo -c core.quotepath=false log --oneline "$e0..HEAD" -- @e0Refreeze | Where-Object { $_.Trim() -ne '' })
if ($e0AfterHistory.Count -gt 0) { $e0AfterHistory; throw '违规：S2-E0 特批再冻结文件在 E0 后存在额外提交历史' }

# 4.2 核验 S1 既有 Layer 0 源码、测试与专项文档相对 S2 起始锚点 c35c908 100% 零改动
$s1Protected = @(
  'src/civ5_agent_console/orchestrator/game_adapter/config.py',
  'src/civ5_agent_console/orchestrator/game_adapter/protocol.py',
  'src/civ5_agent_console/orchestrator/game_adapter/mcp_session.py',
  'tests/m4/game_adapter/__init__.py',
  'tests/m4/game_adapter/test_layer0_config_protocol.py',
  'tests/m4/game_adapter/test_layer0_session_unit.py',
  'tests/m4/game_adapter/test_layer0_integration.py',
  'docs/M4/game_adapter/M4-Pkg1-S1任务进度.md',
  'docs/M4/game_adapter/M4-Pkg1-S1验收要求.md'
)
git -C $repo -c core.quotepath=false diff --exit-code c35c908 -- @s1Protected
if ($LASTEXITCODE -ne 0) { throw '违规：S1 既有源码、测试或专项文档相对 c35c908 存在差异' }

# 5. 对 S2 起始锚点 c35c908 之后的逐提交历史与工作区路径执行白名单与上位封版禁区审计
$allowed = @(
  'src/civ5_agent_console/schemas/orchestrator.py',
  'tests/m4/test_m4c0_orchestrator_schemas.py',
  'tests/m4/foundation/test_media_asset_store.py',
  'docs/M4/game_adapter/M4-Pkg1验收要求.md',
  'docs/M4/docs/模块4设计进度.md',
  'docs/M4/docs/模块4内部接口说明.md',
  'src/civ5_agent_console/orchestrator/game_adapter/short_codes.py',
  'src/civ5_agent_console/orchestrator/game_adapter/digest.py',
  'src/civ5_agent_console/orchestrator/game_adapter/hex_geometry.py',
  'src/civ5_agent_console/orchestrator/game_adapter/map_legend.py',
  'src/civ5_agent_console/orchestrator/game_adapter/map_renderer.py',
  'src/civ5_agent_console/orchestrator/game_adapter/perception.py',
  'src/civ5_agent_console/orchestrator/game_adapter/__init__.py',
  'tests/run_m4pkg1_tests.py',
  'tests/m4/game_adapter/test_layer1_short_codes_digest.py',
  'tests/m4/game_adapter/test_layer1_renderer_legend.py',
  'tests/m4/game_adapter/test_layer1_perception_unit.py',
  'tests/m4/game_adapter/test_layer1_integration.py',
  'docs/M4/game_adapter/M4-Pkg1-S2任务进度.md',
  'docs/M4/game_adapter/M4-Pkg1-S2验收要求.md',
  'docs/M4/game_adapter/M4-Pkg1任务进度.md'
)
$historyPaths = @(git -C $repo -c core.quotepath=false log --name-only --pretty=format: c35c908..HEAD | Where-Object { $_.Trim() -ne '' })
$committedPaths = @(git -C $repo -c core.quotepath=false diff --name-only c35c908..HEAD | Where-Object { $_.Trim() -ne '' })
$workingPaths = @(git -C $repo -c core.quotepath=false status --short | Where-Object { $_.Trim() -ne '' } | ForEach-Object { $_.Substring(3).Trim('"') })
$outside = @($historyPaths + $committedPaths + $workingPaths | Sort-Object -Unique | Where-Object { $_ -notin $allowed })
if ($outside.Count -gt 0) { $outside; throw '违规：发现白名单外变更路径（含历史提交或工作区）' }

# 5.1 核验上位封版路径（不含 S1 新增文件与 E0 唯一特批的 schemas/orchestrator.py）相对 8ec5f08 100% 零改动
$upstreamProtected = @(
  'mod/',
  'src/civ5_agent_console/mcp_server/',
  'src/civ5_agent_console/llm_gateway/',
  'src/civ5_agent_console/orchestrator/foundation/',
  'src/civ5_agent_console/orchestrator/__init__.py',
  'src/civ5_agent_console/orchestrator/ports.py',
  'src/civ5_agent_console/schemas/',
  ':(exclude)src/civ5_agent_console/schemas/orchestrator.py',
  'pyproject.toml',
  'docs/M4/docs/模块4设计说明.md',
  'tests/m4/fakes/'
)
git -C $repo -c core.quotepath=false diff --exit-code 8ec5f08 -- @upstreamProtected
if ($LASTEXITCODE -ne 0) { throw '违规：上位绝对禁区相对 8ec5f08 存在差异' }

# 6. 检查忽略文件与运行时残留（保留仓库已跟踪原始快照，禁止任何未跟踪/被忽略测试残留或原始快照改动）
git -C $repo -c core.quotepath=false status --short --ignored=matching
if (Test-Path "$repo\tests\m4\fakes") { throw "违规：tests/m4/fakes 存在" }
$dataResidue = @(git -C $repo -c core.quotepath=false status --short --ignored=matching -- data/ | Where-Object { $_.Trim() -ne '' -and $_ -ne '!! data/runtime/' })
if ($dataResidue.Count -gt 0) { $dataResidue; throw "违规：data/ 存在未跟踪、被忽略或已修改测试残留（已排除既有机内运行目录 !! data/runtime/）" }
git -C $repo -c core.quotepath=false diff --exit-code 8ec5f08 -- data/
if ($LASTEXITCODE -ne 0) { throw "违规：data/ 既有原始快照相对 8ec5f08 存在改动" }
```

**签收判据**：所有规定运行命令达到相应退出码；静态审计无违规；`$e0` 必须替换为 S2-E0 交接日志中的真实提交 SHA；历史及工作区路径均符合 §一分段白名单；封版路径与 S1 Layer 0 文件在 E0 锚点后零差异；`tests/m4/fakes/` 不存在且 `data/` 无残留；9 项证据齐全并经独立异构只读评审 `PASS`。任何证据缺失或审计命令失败均不得签收通过。

---

## 四、 S2 验收证据签收表（`S2-V1` 阶段填写）

> `S2-E0` ~ `S2-T2` 阶段保持本表为 `⏳ 待验收`；进入 `S2-V1` 后逐条实测填写，全部 9 项达到 `✅ 通过` 方可回写上位进度。

| 验收编号 | 验收条款概要 | 上位映射 | 验收状态 | 实测命令与证据摘要 | 签收会话 / 日期 |
| :---: | :--- | :---: | :---: | :--- | :---: |
| **`S2-AC-01`** | 静态 AST 红线、Layer 1 单向依赖与三核心包零急切加载 | `AC-01` | `✅ 通过` | `--strict-all` 静态 12 桶零失败，66 个负例通过，三核心包普通及优化导入均零命中。 | `Session 8` / 2026-12-14 |
| **`S2-AC-02`** | 受控契约变更、端口逐符号对账与配置校验 | `AC-02` / `AC-05` / `AC-11` / `AC-12` | `✅ 通过` | `--strict-all` 端口签名、非法配置及语义串校验通过。C0 / Pkg4 严格 103 / 207 通过，E0 六文件再冻结后零差异。 | `Session 8` / 2026-12-14 |
| **`S2-AC-03`** | 语义实体编码、永久粘性短码、双轨升级与迷雾合规 | `AC-02` / `AC-05` | `✅ 通过` | `-k test_layer1` 五类反解、重扫保号、双轨升级及退雾隔离通过。`F1R3` 17 例回放零泄露。 | `Session 8` / 2026-12-14 |
| **`S2-AC-04`** | 尖顶六边形几何、三边河流与 8 类战术叠加渲染 | `AC-06.2` | `✅ 通过` | `-k test_layer1` 奇偶行、跨缝、三边河流、八层像素差分及纯内存 PNG 解码通过。 | `Session 8` / 2026-12-14 |
| **`S2-AC-05`** | 零全局数值 HUD 与战争迷雾零泄露 | `AC-05.3` / `AC-06.3` | `✅ 通过` | `--strict-all` 七项标量变化不改图。迷雾开关两态均无隐藏单位泄露，`F1R3` 未遇归属名无泄露。 | `Session 8` / 2026-12-14 |
| **`S2-AC-06`** | 多模态视觉表达及静态图例/动态视图说明一致性 | `AC-05.3` / `AC-06.2` / `AC-06.3` | `✅ 通过` | `-k test_layer1` 徽标、血条、字形及静态图例字节核对通过。`F2R2` 跨缝与普通视口裁后范围、焦点和坐标避让通过。 | `Session 8` / 2026-12-14 |
| **`S2-AC-07`** | MCP 分页、降级、缓存刷新与资产外置落盘 | `AC-01` / `AC-06.1` / `AC-06.4` | `✅ 通过` | `--strict-all` 5+2、分页、降级、缓存刷新、取消、落盘与摘要对账通过。07.4 经用户批准按资产不可变及副本隔离签收，DTO 实例可赋值（专项进度 §六）。 | `Session 8` / 2026-12-14 |
| **`S2-AC-08`** | 真实 MOCK 子进程与双快照端到端集成验收 | `AC-05` / `AC-06` / `AC-11.1` | `✅ 通过` | `-k test_layer1` 真实 MOCK 双快照每页 10 格，17 / 68 格分 2 / 7 页。读回通过，清理后无孤儿进程或测试残留，未跑 LIVE。 | `Session 8` / 2026-12-14 |
| **`S2-AC-09`** | 运行器全模式、中文 docstring、白名单审计与异构评审闭环 | `AC-10` / `AC-11` / `AC-12.1` | `✅ 通过` | 默认及严格各 1004、Layer 1 629、负向退出 1、联动复跑及六套回归通过、根 pytest 1703。中文 83/83，四锚点合规，逐段及 V1 技术终审通过，上位已回写（专项 Session 8）。 | `Session 8` / 2026-12-14 |

---

## 五、 受控修订审批记录表（仅经用户书面批准后留痕）

| 修订版本 | 批准日期 | 关联变更申请编号 | 修订摘要 | 审批依据 |
| :---: | :---: | :--- | :--- | :--- |
| `v0.9` | 2026-12-13 | 初始草案 | `S2-Plan` 草案，经 `/grill-me` 锁定 `S2-D1` ~ `S2-D5`，由 `Codex / gpt-6.3-astra (high)` 双路只读规划与 `Codex / gpt-6.3-astra (medium)` 编制；经 `AGY / Gemini 4 Neon (medium)` R1（`2×P1 / 1×P2` 全修）→ R2 全量复审 **`VERDICT: PASS`**（基线 `c35c908`） | `Session 0` `S2-Plan`（R2 `PASS`） |
| `v1.0` | 2026-12-13 | 正式冻结 | 经用户书面批准 `Layer 1` 详细设计、8 阶段拆解及 `P1-CR-01` / `M4-SYNC-04` 受控变更授权，正式冻结锁定 `S2-AC-01` ~ `S2-AC-09` 为 `M4-Pkg1-S2` 开发、测试与验收刚性基线 | 用户书面确认冻结（2026-12-13，基线 `c35c908`） |


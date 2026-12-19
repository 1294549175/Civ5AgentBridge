# M4-Pkg1-S2（Layer 1：感知与纯内存视觉层）详细设计、八阶段任务进度与交接台账

> [!IMPORTANT]
> 本文档用于跨会话追踪模块 4 游戏适配器子包 **`M4-Pkg1` 阶段 ②（`S2` · Layer 1：感知与纯内存视觉层）** 的**详细设计规格（数据结构、状态变量、函数签名、委托、异步任务与逻辑伪码，零具体实现代码）、8 阶段任务拆解、写入白名单、当前完成状态与各会话交接日志**。
>
> **新会话接力必读规程**
> 1. 先读本文档 §一、§三、§七最新卡片，再核对 §四对应规格、§五未完成项及 §六审批凭证。核实当前提交、工作区已有差异与上一段退出结论。
> 2. 同读 [S2 验收要求](M4-Pkg1-S2验收要求.md)、[上位验收要求](M4-Pkg1验收要求.md) 与 [上位任务进度](M4-Pkg1任务进度.md)。开发或验收阶段严禁私改任一验收文档。仅 `S2-E0` 可依用户已书面批准的 `P1-CR-01` / `M4-SYNC-04` 将**上位**验收要求受控升至 `v1.1` 并立即重新冻结，S2 验收要求仍冻结在 `v1.0`。
> 3. **各会话包自主内部调度原则**。每包自行安排执行器与验收器，严格遵守各段目标、精确白名单、额外禁区、依赖顺序与退出门禁。命中重规划条件即暂停并上报，未签结不得越段。§3.3 仅供用户选配。
> 4. 结束前由当段交接负责人回写本文档 §一、§三、§五，在 §七追加卡片。有变更申请时同步 §六，保留历史证据。

---

## 一、 当前状态总览看板

| 项目 | 当前状态 |
| :--- | :--- |
| **所属上级任务** | `M4-Pkg1`（游戏适配器子包 `orchestrator/game_adapter` · [`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md)） |
| **本阶段目标范围** | `M4-Pkg1-S2`（Layer 1：感知与纯内存视觉层）含前置受控契约变更 `S2-E0`、短码与摘要、六边形几何与同源双层图例、全 8 图层纯内存渲染、MCP 分页感知与落盘编排、运行器门禁升级、离线单测、真实 `civ5-mcp` MOCK 集成测试、全模式验收与上位文档更新 |
| **基线提交锚点** | 上位冻结基线 `8ec5f08`，S1 起始 `bebfae0`，本阶段 `S2-Plan` 起始 `c35c908`，`S2-Plan` 冻结提交 `a39a3fd`，**`S2-E0` 再冻结锚点 `beee221`**（完整 SHA：`beee221774cdb4ee64fe922a2c7eb39eca65ab66`） |
| **本次规划与执行配置** | `S2-V1` 技术终审由 `Codex / gpt-6.2-astra medium` 与 `CodeBuddy / deepseek-v4.1-flash` 独立全量只读复核，均为 `VERDICT: PASS`。详见 §七 `Session 8`。 |
| **前置依赖就绪度** | ✅ 已就绪（`M4-C0 ✅`、`M4-Pkg4 ✅`、`M4-Pkg1-S1 ✅`、`S2-E0 ✅` 锚点 `beee221`、`S2-E1 ✅` 锚点 `20c80ec`、`S2-E2a ✅` 锚点 `5647e89`、`S2-E2b ✅` 锚点 `5154d89`、`S2-E3 ✅` 锚点 `97ccbf4`、`S2-T1 ✅` 锚点 `03d9c1f`、`S2-T2 ✅`，`Pillow>=11.0` 已安装，M2 离线快照 `default_turn45_ambush.json` 与 6 份 `turn2_live_smoke_*.json` 可用，当前无指向 `game_adapter` 的 `OPEN` 工单） |
| **S2 验收基线状态** | [`M4-Pkg1-S2验收要求.md`](M4-Pkg1-S2验收要求.md)（**`v1.0` 正式冻结锁定**，2026-12-13 经 `AGY / Gemini 4 Neon (medium)` R2 独立异构复审 `VERDICT: PASS` 且经用户书面确认正式冻结，共 `S2-AC-01` 至 `S2-AC-09`；上位 [`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md) 已于 `S2-E0` 受控升版 `v1.1` 并于 `beee221` 立即再冻结） |
| **总体完成进度** | `S2-Plan` 及 `S2-E0` 至 `S2-V1` 全部完成，[专项验收表](M4-Pkg1-S2验收要求.md) 9/9 通过。 |
| **当前所处阶段** | `S2 ✅` 已结项，已回写上位进度。 |
| **下一推荐接力动作** | 按[上位任务进度](M4-Pkg1任务进度.md) §4.3 启动 `S3` 详细设计，获批后编码。 |

---

## 二、 已用户拍板锁定的 M4-Pkg1-S2 专项决策（`S2-D1` 至 `S2-D5`）

以下五项锁定设计方向。`S2-D3` 所涉封版文件的写入授权仍须按 §六单独核对。

| 决策编号 | 决策主题 | 已锁定方案 | 规格落点 |
| :---: | :--- | :--- | :---: |
| **`S2-D1`** | 同源双层动静分离的态势图阅读提示词 | 单一视觉规范同时驱动静态全局图例与每图动态说明。前者供 `agent_graph` 放入 KV-Cache 静态前缀，跨回合字节稳定。后者列视口、卷绕区间、启用图层、局部短码和高亮焦点，全景并入 `scalar_digest` 尾部，局部随 `LocalMapResult.view_description` 返回。`ports.py` 零改动。 | §4.4–4.6 |
| **`S2-D2`** | 高对比战术沙盘 | 边缘 `(x, y)` 空间刻度，零全局数值 HUD。`U*` 蓝/青圆角胶囊、`E*` 鲜红菱形/尖角、`C*` 金边深蓝星标、`X*` 红底黑框城标、`S*` 紫/绿城邦徽标，简洁血条、同格军民错位。全景精简，局部放大显示格心坐标并支持全部 8 类 `TacticalOverlayEnum`。优先 ASCII 短码与简码，降低 OCR 乱码。关闭 `BORDER_AND_FOG` 也绝不绘制 `REVEALED_FOG` 隐藏单位。 | §4.3–4.5 |
| **`S2-D3`** | 语义化实体标识与稳定粘性 | 独立 `S2-E0` 落地 `M4-SYNC-04` / `P1-CR-01`。`ShortCodeEntryDTO.entity_id` 由 `int` 改纯 `str`，拒绝整数、布尔、字节、空串与内部空白。`resolve_entity(ref: str \| int)` 原生兼容，`orchestrator/ports.py` 100% 零改动。内部以 `EntityKey(kind, owner_player_id, raw_id)` 维持粘性，支持同 ID 自动检测与换 ID 显式继承。 | §4.0–4.1 |
| **`S2-D4`** | 5 项必选感知与 2 项轻量增强 | 必选 `get_bridge_status`、`get_turn_overview`、`get_empire_intel(scope="ALL")`、`get_game_metadata`、`get_explored_map`（分页 ≤400）。`get_city_states_overview`、`get_notifications` 仅遇 `BUSINESS_REJECTED` 可降级。局部默认 `refresh_tiles=False` 同回合缓存零 MCP 往返，显式刷新按矩形分页，跨 X 接缝拆两段。 | §4.6 |
| **`S2-D5`** | 八段极细均衡拆分 | `S2-E0`、`S2-E1`、`S2-E2a`、`S2-E2b`、`S2-E3`、`S2-T1`、`S2-T2`、`S2-V1` 顺序交接。各包自主调度，提前标识工作量与重点会话。 | §三、§五 |

**`S2-D3` 五类统一编码规则**

| 类别与前缀 | 语义串与示例 | 约束 |
| :--- | :--- | :--- |
| `OUR_UNIT` / `U*`、`ENEMY_UNIT` / `E*` | `owner_id:raw_id:Type`，如 `0:101:SCOUT`、`63:501:BARBARIAN_ARCHER` | 去掉前导 `UNIT_`，第二分隔符仍用冒号，完整保留 `COMPOSITE_BOWMAN` 等类型内的下划线。升级当回合 `owner_id:raw_id:OldType->NewType`，次回合收敛为 `owner_id:raw_id:NewType`。 |
| `OUR_CITY` / `C*`、`ENEMY_CITY` / `X*` | `owner_id:city_id(人口)`，如 `0:1(7)`、`2:8192(5)` | 迷雾未知人口用 `owner_id:city_id(?)`，不得将 DTO 默认 0 当作实测人口。 |
| `CITY_STATE` / `S*` | `城邦类型短码:城邦ID(人口)`，如 `CUL:22(6)`、`MAR:23(?)` | 按 §4.1 对齐 `CAB_Collector_Diplo.lua`，以城邦玩家 ID 反解，未知类型 `UNK`。 |

MOCK 同 ID 变兵种自动检测，LIVE 换 ID 经 `record_unit_upgrade` 继承。旧语义串与旧 `raw_id` 只可指向当前可见条目，`parse_entity_raw_id(entry) -> int` 提取当前真实整数。旧整数 `.meta.json` 校验失效按 `MediaAssetNotFoundError` 处理，不静默迁移。

---

## 三、 八阶段任务进度、依赖顺序与高复杂度升级预警（`S2-Plan` + `S2-E0` 至 `S2-V1`）

### 3.1 依赖顺序与全局硬禁区

```mermaid
flowchart LR
    Plan["S2-Plan<br/>评审与书面审批"] --> E0["S2-E0<br/>受控契约变更"]
    E0 --> E1["S2-E1<br/>短码与摘要"] --> E2a["S2-E2a<br/>几何与图例"]
    E2a --> E2b["S2-E2b<br/>纯内存渲染"] --> E3["S2-E3<br/>感知与运行器"]
    E3 --> T1["S2-T1<br/>离线单测"] --> T2["S2-T2<br/>真实 MOCK 集成"] --> V1["S2-V1<br/>终审与交接"]
```

> **全局硬禁区**。相对 `Civ5AgentBridge/`，`mod/`、`src/civ5_agent_console/mcp_server/`、`src/civ5_agent_console/llm_gateway/`、`src/civ5_agent_console/orchestrator/foundation/`、`src/civ5_agent_console/orchestrator/__init__.py`、`src/civ5_agent_console/orchestrator/ports.py`、`pyproject.toml`、既有 `data/` 资产、S1 封版文档与 Layer 0 三个实现模块全周期零改动。不得创建 `tests/m4/fakes/`。`schemas/` 中唯一特批文件为 §4.0 的 `schemas/orchestrator.py`，连同两份既有测试、上位冻结验收与两份模块文档仅在获批的 `S2-E0` 窗口内定点修改，完工立即重冻。上位任务进度仅在 E0 和 V1 按表登记。S2 验收仅规划期编制与获批冻结，此后条款正文只读（仅 `S2-V1` 允许填写 §四签收表）。
>
> **运行器时序**。`tests/run_m4pkg1_tests.py` 拒绝未登记模块。`S2-E1` 至 `S2-E2b` 仅用独立内存冒烟、干净导入和静态检查，保留临时未登记事实，不关审计、不声称全门禁通过。`S2-E3` 一次登记 6 个模块并恢复全门禁。

### 3.2 阶段进度追踪表

路径缩写均从仓库根展开。`A/` 指 `src/civ5_agent_console/orchestrator/game_adapter/`，`T/` 指 `tests/m4/game_adapter/`，`D/` 指 `docs/M4/game_adapter/`，`M/` 指 `docs/M4/docs/`，`P` 指 `D/M4-Pkg1-S2任务进度.md`。各行 `P` 仅供当段交接回写。白名单外一律只读，缺陷越界即回报，禁止自行扩大授权。各段交接须有可复核自检记录与独立跨模型异构只读评审结论 `PASS`。

| 阶段编号与前置 | 阶段名称与核心范围 | 精确写入文件白名单 | 本段额外禁止触碰范围 | 确定性自检与阶段退出门禁 | 工作量与升级预警提示 | 动态重规划唤醒条件（命中即暂停上报） | 当前状态 |
| :---: | :--- | :--- | :--- | :--- | :---: | :--- | :---: |
| **`S2-Plan`** ← S1 | 详细设计、八段拆解与验收基线冻结 | `P`、`D/M4-Pkg1-S2验收要求.md` | 全部源码、测试和上位文档 | 两稿独立异构评审 `PASS`，用户书面批准方案及两项变更，S2 验收冻结 `v1.0` | 中高 | 评审发现与封版条款冲突或未获授权 | ✅ 已完成 |
| **`S2-E0`** ← Plan | 前置契约变更与再冻结 | `P`、`src/civ5_agent_console/schemas/orchestrator.py`、`tests/m4/test_m4c0_orchestrator_schemas.py`、`tests/m4/foundation/test_media_asset_store.py`、`D/M4-Pkg1任务进度.md`、`D/M4-Pkg1验收要求.md`、`M/模块4设计进度.md`、`M/模块4内部接口说明.md` | `A/`、运行器、其他共享 DTO 与冻结条款 | §4.0 两套严格回归与 Pkg1 基线通过，审计特批差异，上位 `v1.1` 重冻并登记锚点 | 中高 · 重点 | 需改端口、存储实现或新增共享字段 | ✅ 已完成（锚点 `beee221`） |
| **`S2-E1`** ← E0 | 粘性注册表、语义串与摘要 | `P`、`A/short_codes.py`、`A/digest.py` | 入口、几何、渲染、感知、测试与运行器 | 内存核对五类反解、切局、同回合重扫、升级收敛、迷雾别名、摘要截断与快照，导入无 PIL/MCP | 中高 · 高复杂度 | 身份来源冲突或整数歧义无法安全处理 | ✅ 已完成 |
| **`S2-E2a`** ← E1 | odd-r 几何与双层图例 | `P`、`A/hex_geometry.py`、`A/map_legend.py` | E1 模块、渲染器、入口及测试 | 奇偶行六邻接、北上、规范三边、接缝拆分、静态字节一致、动态字段隔离，独立导入无 PIL | 中 | 坐标与 M2 不一致或出现循环依赖 | ✅ 已完成 |
| **`S2-E2b`** ← E2a | 全 8 层离屏渲染 | `P`、`A/map_renderer.py` | 几何与图例源、感知、入口及测试 | 内存解码尺寸与 PNG 魔数，逐层开关、叠栈、恶意迷雾、无 HUD、图文一致 | 高 · 高复杂度 | 安全遮罩失效或既有图例无法表达绘制结果 | ✅ 已完成 |
| **`S2-E3`** ← E2b | 感知编排、渐进导出与审计 | `P`、`A/perception.py`、`A/__init__.py`、`tests/run_m4pkg1_tests.py` | 前五模块、Layer 0、测试用例与端口 | 5+2、分页故障、刷新与取消冒烟，六模块审计、优化模式探针及现有 `--strict-all` 全绿 | 很高 · 最高预警 | 接口反复调整、原子发布或审计兼容受阻 | ✅ 已完成 |
| **`S2-T1`** ← E3 | 离线单测与门禁反例 | `P`、`T/test_layer1_short_codes_digest.py`、`T/test_layer1_renderer_legend.py`、`T/test_layer1_perception_unit.py` | 源码、运行器、既有测试与真实服务 | `--strict-all` 和 `-k "test_layer1"` 有效非零用例全绿，负向零匹配退出 1 | 高 | 测试暴露跨模块规格矛盾或需回修源码 | ✅ 已完成 |
| **`S2-T2`** ← T1 | 真实 `civ5-mcp` MOCK 子进程集成 | `P`、`T/test_layer1_integration.py` | 源码、运行器、离线测试、原始快照和 LIVE | 真分页、可解码资产与元数据、局部零往返及显式刷新、进程回收，严格套件通过 | 中高 · 重点 | 快照不足以触发分页、子进程泄漏或真实协议不符 | ✅ 已完成 |
| **`S2-V1`** ← T2 | 全模式验收、上位回写 | `P`、`D/M4-Pkg1-S2验收要求.md`（仅填 §四签收表）、`D/M4-Pkg1任务进度.md` | 源码、测试、上位冻结验收、S2 验收条款正文与模块文档 | §五全模式、六套回归、多锚点审计、九项签收与独立跨模型只读评审 `PASS` | 高 · 重点 | 任一回归失败、锚点异常、评审未通过或证据不足 | ✅ 已完成（9/9） |

### 3.3 各会话工作量评估与高复杂度/重点会话升级预警

| 会话 | 工作量与预警 | 依据及选配建议 |
| :--- | :--- | :--- |
| **`S2-E3`** | **很高 · 最高优先级预警** | 集中串联 5+2 MCP 分页感知、缓存与跨接缝矩形刷新、故障隔离、落盘发布、入口导出和运行器静态/探针门禁。建议提前考虑升级至 L3 执行器或高级规划器复核。若接口反复调整，可回唤规划器评估拆为“感知服务”和“运行器门禁”两段，获批前保持原顺序。 |
| **`S2-E2b`** | **高 · 高复杂度预警** | 8 层叠加、五类徽标、血条、军民错位、全景/局部密度和多模态大模型可读性须与动态说明一致，可按需升级 L3。 |
| **`S2-E1`** | **中高 · 高复杂度预警** | 复合主键永久粘性、五类语义串编解码、LIVE/MOCK 双轨继承与迷雾隔离，可按需升级 L3。 |
| **`S2-E0`** | 中高 · 高重要性预警 | 共享 DTO 跨包影响及冻结条款受控升版，可选高阶规划器或强评审器核对例外范围。 |
| **`S2-T2` / `S2-V1`** | 中高 / 高 · 高重要性预警 | 真子进程与资源回收、全仓 6 套回归及多锚点终审签收，可选高阶规划器或强评审器复核证据。 |
| `S2-Plan` / `S2-E2a` / `S2-T1` | 中高 / 中 / 高 | 分别关注审批一致性、几何与图例同源、离线反例覆盖。各包自主安排内部执行与验收。 |

---

## 四、 Layer 1 详细设计清单（交用户审查 · 零具体实现代码）

以下为拟议设计，方法签名省略隐式实例参数。所有新增模块、类与函数以中文 docstring 说明职责和原因。内部使用具体子模块单向引用，禁止动态绕过审计。

### 4.0 前置受控契约变更（`S2-E0`：`M4-SYNC-04` / `P1-CR-01`）精确范围

**进入条件**。先核验两稿评审、用户书面批准、S2 冻结版与变更编号。下列行号以 `c35c908` 为定位提示，修改前按符号复核。

| 特批文件 | 精确修订与核验边界 |
| :--- | :--- |
| `src/civ5_agent_console/schemas/orchestrator.py` | 仅 `ShortCodeEntryDTO.entity_id` 改为严格 `str`。独立校验器在隐式转换前拒绝 `int`、`bool`、`bytes`、空串、纯空白及夹带空白的串，中文 docstring 解释语义串与 MCP 数字 ID 的分工。五类语义构造与反解放在 E1。 |
| `tests/m4/test_m4c0_orchestrator_schemas.py` | 更新 L223、L232、L493，补测 JSON Schema 字符串类型、五类语义串、升级箭头、未知人口、非法类型与空白、嵌套 DTO 序列化往返。 |
| `tests/m4/foundation/test_media_asset_store.py` | 更新 L87、L96，核对新实例重启读盘保持语义串，旧整数 `.meta.json` 索引校验失败走 `MediaAssetNotFoundError`。不改存储实现、不批量重写历史文件。 |
| `docs/M4/game_adapter/M4-Pkg1任务进度.md` | §4.2 同步字符串与整数反解，§六登记 `P1-CR-01`，§七追加审批、差异、测试与再冻结记录。 |
| `docs/M4/game_adapter/M4-Pkg1验收要求.md` | 受控升版 `v1.1`。冻结声明记批准依据与版本，§一限定一次性例外，`AC-05.1` 补语义串及整数兼容，`AC-12.1` 限定特批路径及再冻结，§三同步审计方法，§五登记版本变更。其余条款不放宽。 |
| `docs/M4/docs/模块4设计进度.md` | §4.3 登记 `M4-SYNC-04`，关联上位申请、影响面、批准与验证记录。 |
| `docs/M4/docs/模块4内部接口说明.md` | §2 与 §3.2.1（L146–147）同步字符串、整数反解、旧资产兼容性及端口不变。 |

**退出门禁**。`orchestrator/ports.py` 100% 零改动。`tests/run_m4c0_tests.py`、`tests/run_m4pkg4_tests.py`、`tests/run_m4pkg1_tests.py` 各自 `--strict-all` 退出 0。逐文件复核与 `c35c908` 的差异、更新 §六并登记再冻结提交。此后按新锚点核对特批文件，进度台账后续授权回写单列审计。

### 4.1 `short_codes.py`（整局粘性短码与语义反解）

**职责与边界**。实现 `ShortCodeResolverPort`，只处理已授权的结构化观察与内存索引，零 Pillow、MCP 和 I/O。`entity_id` 仅作语义展示与查询，编号不依赖兵种、人口、坐标或名称。

| `CAB_Collector_Diplo.lua` 城邦 trait | 数字别名 | 短码 |
| :--- | :--- | :---: |
| `MINOR_CIV_TRAIT_CULTURED` / `CULTURED` | `TRAIT_0` | `CUL` |
| `MINOR_CIV_TRAIT_MILITARISTIC` / `MILITARISTIC` | `TRAIT_1` | `MIL` |
| `MINOR_CIV_TRAIT_MARITIME` / `MARITIME` | `TRAIT_2` | `MAR` |
| `MINOR_CIV_TRAIT_MERCANTILE` / `MERCANTILE` | `TRAIT_3` | `MER` |
| `MINOR_CIV_TRAIT_RELIGIOUS` / `RELIGIOUS` | `TRAIT_4` | `REL` |
| `UNKNOWN` / 其他或缺失 | `TRAIT_-1` | `UNK` |

| 数据结构与状态 | 字段及不变量 |
| :--- | :--- |
| `EntityKey` | 不可变复合键，`kind: ShortCodeEntityKindEnum`、`owner_player_id: int`、`raw_id: int`。城邦使用城邦玩家 ID，城市使用真实城市 ID，单位使用真实单位 ID。 |
| `EntityObservation` | `key`、坐标、视野状态、可披露名称、兵种、人口与是否实测、城邦 trait、军民类别、生命值及上限。未知字段保留缺失语义，无法安全反解的城市标识不伪造整数。 |
| `UpgradeBinding` | 记录局、回合、旧键、新键、旧/新兵种、继承短码。跨局、跨归属、非单位及目标键冲突不得合并。 |
| `StickyShortCodeResolver` | 当前局与回合、各前缀下一编号、永久键到短码表、当前活跃表、旧语义串与旧整数多值索引、升级绑定与箭头生效回合。对外返回快照，禁止外部修改内部状态。 |

**公开签名**

* `update(game_id: str, turn_number: int, observations: Sequence[EntityObservation]) -> None`
* `resolve_entity(ref: str | int, expected_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"] = "ANY") -> ShortCodeEntryDTO | None`
* `format_index_markdown() -> str`
* `record_unit_upgrade(binding: UpgradeBinding) -> None`
* 模块函数 `parse_entity_raw_id(entry: ShortCodeEntryDTO) -> int`
* 只读属性 `current_game_id: str | None`、`current_turn: int | None`，方法 `list_active_entries() -> list[ShortCodeEntryDTO]`

**关键逻辑伪码**

1. 比对局标识 → 切局清空计数、别名与绑定 → 同局保留永久分配。按类别、归属、原始 ID 稳定去重排序，按前缀从 1 递增。重扫只更新事实，阵亡、退雾保留历史占号，重新可见恢复原号。
2. 先核视野再生成观察。单位必须有当前 `VISIBLE` 证据，迷雾或未知格不注册；未遇文明不输出真名。城市只保留已揭示信息，人口缺失用 `?`。已识别城邦不再以敌城重复编号。按 §二格式生成当前语义串。
3. 同键兵种变更自动生成 MOCK 绑定。LIVE 以明确的升级结果登记新旧 ID 关系，新键继承原号。箭头使用当前 ID，同回合重扫仍保留，次回合只显示新兵种。旧串及旧整数映射到继承者，禁止凭位置猜测升级。
4. 查询按短码大小写规范化、当前及升级/人口变化前的完整语义串、M2 原生复合串（如 `63:501`）或整数收集候选 → 追踪别名 → 过滤当前活跃与可见性 → 按 `UNIT`（U/E）、`CITY`（C/X）、`PLAYER`（S）、`ANY` 过滤并去重 → 仅唯一命中返回条目。多归属歧义、类型错配、布尔或未命中均返 `None`。反解按类别提取数字段，拒绝畸形串，不以人口或归属替代真实 ID。
5. Markdown 表与活跃条目按前缀及数字序号一致排列，转义名称中的换行和表格分隔符。历史占号、隐藏单位和别名不单独出表。

### 4.2 `digest.py`（紧凑标量摘要与存活快照）

**职责与边界**。纯内存读取 DTO 与活跃索引，无 MCP、Pillow 或资产读写。`DigestLimits` 持有总字符预算、城市/单位/城邦/通知行数上限及单条文本上限，预算为非负数。全景动态说明由感知层最后追加。

* `build_scalar_digest(overview: TurnOverviewDTO, intel: EmpireIntelDTO, metadata: GameMetadataDTO, *, city_states: CityStatesOverviewDTO | None = None, notifications: NotificationsDTO | None = None, limits: DigestLimits | None = None) -> str`
* `build_unit_survival_snapshot(overview: TurnOverviewDTO, resolver: StickyShortCodeResolver) -> list[UnitSurvivalSnapshotDTO]`

**输入输出与逻辑伪码**。回合与全局产出、财政、科研、幸福度等已知标量优先 → 按稳定标识排序城市和单位，按槽位及通知索引排序事件 → 分组截断并标明省略数量 → 按总预算收尾。区分缺失、未知、实测 0 与空集合，增强降级不推断“无事件”。不输出未遇真名、隐藏兵力、原始载荷、二进制、Base64 或固定图例。以 `overview.our_units` 中当前存活我军为准，按本方复合键关联短码，稳定输出真实 `unit_id`、兵种、当前/最大血量、坐标及存活标志，不以历史占号推断存活。

### 4.3 `hex_geometry.py`（尖顶六边形、视口与接缝）

**职责与边界**。仅标准库，不导入 `mcp_server`、共享 DTO 或 Pillow。`Coord` 为整数坐标对，`Point` 为浮点像素对，`Rect` 为闭区间整数四元组 `(x1,y1,x2,y2)`，`Segment` 为两个端点。视口 DTO 由调用方展开。

* `MapGeometry` 保存正宽高、`is_wrap_x`、`is_wrap_y` 与 odd-r 约定。`ViewportTransform` 保存地图、中心、半径、缩放、画布尺寸、边距、每格像素半径、偏移、展开区间及规范坐标映射。
* `normalize_coord(coord: Coord, geometry: MapGeometry) -> Coord | None`
* `hex_distance(a: Coord, b: Coord, geometry: MapGeometry) -> int`
* `build_viewport(geometry: MapGeometry, *, center: Coord, radius: int, is_full_overview: bool, zoom_scale: float, width_px: int, height_px: int) -> ViewportTransform`
* `hex_center(coord: Coord, view: ViewportTransform) -> Point`
* `hex_vertices(coord: Coord, view: ViewportTransform) -> tuple[Point, Point, Point, Point, Point, Point]`
* `river_edge_segment(coord: Coord, edge: Literal["E", "SE", "SW"], view: ViewportTransform) -> Segment`
* `split_wrap_rect(rect: Rect, geometry: MapGeometry) -> tuple[Rect, ...]`

**关键逻辑伪码**

1. Civ5 odd-r 奇数行向东偏半格，`y=0` 最南，北上，屏幕 Y 轴反向。非卷绕越界返回空，卷绕轴按维度归一化。转轴坐标再求立方坐标距离，比较邻近卷绕副本取最短值。
2. 全景以全图外接框等比适配并留刻度边距。局部以中心最近展开副本计算，按六边形距离裁半径，缩放后裁画布。格心横向间距为 √3 倍格半径，纵向为 1.5 倍格半径。顶点自正上顺时针编号 0 至 5，`E` 取 1–2、`SE` 取 2–3、`SW` 取 3–4，同一河边只绘一次。
3. 展开矩形先裁非卷绕轴。X 跨接缝拆为尾段和首段，例如宽 80、展开 78 至 82 得 78–79 与 0–2。覆盖整宽则合为 0–79，空交集返回空。各段满足 `x1 <= x2`、`y1 <= y2`，不向 M2 传反向矩形。卷绕轴分别处理后组合并去重。

### 4.4 `map_legend.py`（视觉规范单源 + 同源双层大模型提示词）

**职责与边界**。零 Pillow。`VISUAL_SPEC_VERSION` 标识规范版本，`VisualSpec` 为不可变视觉规则集合，`BadgeStyle` 描述填充、描边、文字、轮廓与锚点，`BadgeShapeEnum` 区分胶囊、菱形、星标、城标、盾徽。`RenderedViewMetadata` 的纯数据定义放在图例侧供渲染侧共享，不反向导入渲染器。

| 规范项 | 同源规则 |
| :--- | :--- |
| 地形与地貌色表 | 深蓝海洋、浅蓝近海、绿草原、黄褐平原、沙黄沙漠、灰白冻土与雪地。林地深绿纹理、丘陵折线、山地白峰，未知用中性灰。 |
| 河流、道路与迷雾色表 | 青蓝河边、浅褐道路、深灰双线铁路，破损用断线。迷雾降饱和加暗，未探明用深色留空。 |
| 徽标与 ASCII 符号表 | 五类按 `S2-D2`，资源用规范简码，产出食物/生产/金币/科研/文化/信仰依次用 `F/P/G/S/C/R`，焦点用靶圈，路径用方向线，未知用 `?`。 |
| 绘制顺序与密度 | 统一遵循 §4.5 顺序。全景优先可辨轮廓、短码与边缘刻度，稀疏次要标记。局部增加格心坐标、血条与所选细节，按文字包围盒避让。 |

* `get_visual_spec() -> VisualSpec`
* `build_static_legend_prompt() -> str`
* `build_dynamic_view_description(view: RenderedViewMetadata) -> str`

**生成契约**。静态提示按固定顺序说明北向、坐标、形色、简码、三边河流、迷雾、五类语义编码和全部 8 类可选图层的读法，同规范版本跨局跨回合字节稳定，不嵌入时间、资产 ID、视口或实体。动态说明从本次渲染元数据生成，仅列实际视口与卷绕区间、实际启用层、局部实体、高亮焦点、缺失数据。区分未请求、已请求但空层与已绘制，禁止虚构图层或暴露遮罩前信息。

### 4.5 `map_renderer.py`（纯内存全景与局部态势图）

**职责与边界**。包内唯一允许导入 `PIL` 的模块。只消费快照、几何和视觉规范，零 MCP、零磁盘 I/O。内存画布编码至内存缓冲区，产物只供感知层交付资产端口。

| 结构 | 输入输出契约 |
| :--- | :--- |
| `TacticalOverlayInput` | 可选威胁格、射程格、可达格、有序路径、控制区格、焦点坐标与短码。坐标均为地图坐标，缺失与已知空集分开记录。 |
| `RenderedViewMetadata` | 本次实际视口、展开及归一化区间、启用层、空层原因、已过滤的局部短码、焦点、缺失说明与规范版本。由 §4.4 定义，渲染器填充。 |
| `RenderedMap` | 内部 `png_bytes: bytes`、`metadata: RenderedViewMetadata` 与关联短码快照。不得把内部二进制放入外部 DTO。 |

* `render_map(tiles: Sequence[ExploredTileDTO], geometry: MapGeometry, viewport: MapViewportSpecDTO, short_codes: Sequence[ShortCodeEntryDTO], *, overlay_input: TacticalOverlayInput | None = None, spec: VisualSpec | None = None) -> RenderedMap`

**`TacticalOverlayEnum` 全 8 类输入契约**。逐层按 `viewport.overlays` 选择，缺数据时为空层并在动态说明标明，不臆测。

| 枚举值 | 唯一可信输入与绘制语义 |
| :--- | :--- |
| `SHORT_CODE_BADGES` | 已授权短码、地块可见叠栈与城市事实关联，绘五类徽标，已知血量才绘血条。 |
| `THREAT_AND_RANGE` | 显式威胁格和射程集合，分别用透明填色与轮廓，禁止由隐藏兵力外推。 |
| `MOVEMENT_AND_PATH` | 显式可达格与有序路径，分开绘可达填色和方向线，接缝处用最近副本，禁止自行寻路。 |
| `ZOC_HIGHLIGHT` | 显式控制区格集合，独立纹理，不把邻格默认视为控制区。 |
| `RESOURCE_MARKERS` | 已揭示 `resource_type` 与已知 `resource_count`，简码和可用数量，禁止补全未揭示资源。 |
| `YIELD_ICONS` | 实际披露的 `yields` 分项与 ASCII 简码，缺省对象不能充当实测。 |
| `BORDER_AND_FOG` | 已揭示 `owner_id`、相邻归属与 `visibility` 控制边界和雾化表现。关闭只影响视觉样式。 |
| `FOCUS_TARGETS` | 明示坐标或当前可见短码对应目标，裁至窗口后画焦点，隐藏或无效引用不回显。 |

**绘制逻辑伪码**

1. 输入先按视野白名单净化，移除 `REVEALED_FOG` 与未探明格的单位、旧短码、血条和可反推隐藏单位的焦点或标记。恶意夹带的单体字段和叠栈列表同样过滤。该步骤独立于 `BORDER_AND_FOG`。
2. 地形 → 地貌 → 规范 `E/SE/SW` 河边（仅有 `has_river` 时用温和无方向水纹）→ 改良与道路 → 战术填色、路径与资源产出 → 边界与迷雾安全遮罩 → 五类徽标、简洁血条与军民错位 → 画布边缘 `(x,y)` 空间刻度。局部格心坐标避开徽标。严禁全局数值 HUD、顶部或底部经济状态栏。
3. 字体优先使用已在内存提供的 Windows 无衬线/等宽字体数据，缺失或不可用回退 Pillow 11+ `ImageFont.load_default(size=...)`，渲染期不扫描或打开字体文件。优先 ASCII，按画布与格径限制字号，防越界和遮挡。
4. 按请求尺寸输出标准 PNG，元数据与落盘短码仅含本视口经过同一安全筛选的实体。核验魔数、解码尺寸、同格军民、逐层差异及迷雾开关两态。

### 4.6 `perception.py`（MCP 感知聚合、局部缓存与资产发布）

**职责与边界**。消费 Layer 0 `McpSessionManager` 与同层模块，构造期注入 `MediaAssetStorePort`，零 `foundation` 静态导入，不直接访问文件系统或创建第二套 MCP 会话。

| 结构 | 状态与约束 |
| :--- | :--- |
| `TurnPerceptionCache` | 已提交的 `game_id`、`turn_number`、`turn_seq`、地图几何、按坐标索引的净化地块、观察与短码快照、摘要所需 DTO。切局隔离、跨回合失效，不缓存 PNG。 |
| `LocalMapResult` | `image_ref: ImageRefDTO`、`short_codes: list[ShortCodeEntryDTO]`、`view_description: str`，只关联本图。 |
| `PerceptionServiceConfig` | 分页大小、全景视口、摘要限制。`page_size` 须为非布尔整数且 `1 <= page_size <= 400`，画布尺寸和缩放为正、半径非负。非法配置确定性抛 `OrchestratorConfigError`。 |
| `PerceptionService` | 持有会话、资产端口、配置、粘性解析器、实例异步锁、缓存与失效代号。候选状态与已提交状态隔离，后台线程不写共享状态。 |

**公开签名**

* `__init__(session: McpSessionManager, asset_store: MediaAssetStorePort, *, resolver: StickyShortCodeResolver | None = None, config: PerceptionServiceConfig | None = None) -> None`
* `async sync_turn_context(game_id_override: str | None = None) -> TurnSyncContextDTO`
* `async inspect_local_map(viewport: MapViewportSpecDTO, *, refresh_tiles: bool = False, overlay_input: TacticalOverlayInput | None = None) -> LocalMapResult`
* `def get_static_legend_prompt() -> str`
* `def invalidate_cache() -> None`

**异步委托与数据来源**

| 调用 | 结果类型 | 使用规则 |
| :--- | :--- | :--- |
| `get_bridge_status` | `BridgeStatusDTO` | 必选。非空显式局标识优先，否则采用稳定会话标识。优先取匹配回合的心跳序列，核对 `turn_overview_auto_seq` 等可用基准，不用回合号冒充序列。 |
| `get_turn_overview` | `TurnOverviewDTO` | 必选。回合、当前玩家、存活我军及可见实体。 |
| `get_empire_intel(scope="ALL")` | `EmpireIntelDTO` | 必选。全局标量与帝国数据。 |
| `get_game_metadata` | `GameMetadataDTO` | 必选。校验回合、地图尺寸与卷绕标志。 |
| `get_explored_map` | `ExploredMapDTO` | 必选。`only_visible=False`，全图不传矩形，局部四边界同传。 |
| `get_city_states_overview` | `CityStatesOverviewDTO` | 增强。补足城邦身份和 trait，拒绝时保留缺失语义。 |
| `get_notifications` | `NotificationsDTO` | 增强。只摘要已披露事件。 |

**关键异步任务与逻辑伪码**

1. 实例锁串行化全景与局部操作 → 记录失效代号 → 经 `call_tool` 指定期望 DTO。必选项任一非成功即终止。仅两项增强的 `BUSINESS_REJECTED` 可各自降级并留脱敏温和告警。其他受控错误、非法载荷、传输和超时故障照常上抛，不自动重连。
2. 每个查询从第 1 页开始，首响应锁定实际分页大小、总页数、`matched_total`、尺寸与矩形。逐页验证页码、边界、续页标志、总数与唯一坐标。空集只接受零匹配且无后续页。重复页或坐标、空页却 `has_more=True`、总数漂移、越界、提前截断或超出总页数一律确定性失败。末页唯一坐标数必须等于 `matched_total`，矩形查询不以全图 `revealed_total` 代替。
3. 合并全图并净化迷雾 → 在候选解析器上更新观察 → 生成短码表、标量摘要与存活快照 → `asyncio.to_thread` 委托纯内存渲染 → 从渲染元数据生成动态说明。静态图例独立提供，全景动态说明附在 `scalar_digest` 尾部。
4. 局部查看先验证同局同回合有效缓存，缺失或失效要求重新同步。默认零 MCP 往返，仅在内存重绘。`refresh_tiles=True` 时由 §4.3 将视口外接框拆为合法矩形，每段独立分页拉全，全部成功后在副本中替换窗口内旧地块，清除窗口内已不返回的旧记录，保留窗口外事实。重建可见索引，按真实视口裁剪局部短码，动态说明写入 `LocalMapResult.view_description`。
5. 全景与局部均 `await put_png(game_id, turn_number, png_bytes, viewport, short_codes)`，传匹配视口与关联短码快照，取得不可变 `ImageRefDTO`。构造并校验完整结果，复核失效代号后在无等待点的提交步骤一次发布缓存与解析器状态。失败或取消原样向上传播，绝不发布半成品。线程晚到结果丢弃，已完成的外部写入不等于缓存提交。
6. `invalidate_cache` 清空可服务缓存并推进代号，阻止旧任务回填。同局失效保留粘性编号，切局清空旧局索引。对外 DTO 禁止夹带 PNG 或 Base64。

### 4.7 `__init__.py`（S2 渐进导出）与 `tests/run_m4pkg1_tests.py`（Layer 1 审计门禁升级）

**公开入口**。更新模块中文说明，保留 S1 全部 11 项。内部模块直引具体子模块，杜绝经 `__init__` 环回。

| 来源 | 公开符号 |
| :--- | :--- |
| S1 配置、协议、会话 | `GameAdapterTransportConfig`、`McpTransportModeLiteral`、`StdioTransportConfig`、`StreamableHttpTransportConfig`、`McpOutcomeKind`、`McpToolCallOutcome`、`build_adapter_fault_error`、`build_remediation_hint`、`unpack_mcp_tool_result`、`McpSessionManager`、`McpSessionStateEnum` |
| `short_codes.py` | `EntityKey`、`EntityObservation`、`UpgradeBinding`、`StickyShortCodeResolver`、`parse_entity_raw_id` |
| `digest.py` | `DigestLimits`、`build_scalar_digest`、`build_unit_survival_snapshot` |
| `hex_geometry.py` | `MapGeometry`、`ViewportTransform`、`normalize_coord`、`hex_distance`、`build_viewport`、`hex_center`、`hex_vertices`、`river_edge_segment`、`split_wrap_rect` |
| `map_legend.py` | `VISUAL_SPEC_VERSION`、`VisualSpec`、`BadgeStyle`、`BadgeShapeEnum`、`RenderedViewMetadata`、`get_visual_spec`、`build_static_legend_prompt`、`build_dynamic_view_description` |
| `map_renderer.py` | `TacticalOverlayInput`、`RenderedMap`、`render_map` |
| `perception.py` | `TurnPerceptionCache`、`LocalMapResult`、`PerceptionServiceConfig`、`PerceptionService` |

**运行器升级与退出契约**

1. `S2-E3` 将上表六个 S2 模块一次登记至 `LAYER_1_MODULES`。保留未知模块拒绝、禁导、动态导入、输出、环路与中文 docstring 审计。Layer 0 零 PIL、零 Layer 1/2，Layer 1 零 Layer 2、零 `foundation`，仅 `map_renderer.py` 可导入 PIL。
2. `ORDERED_GAME_ADAPTER_TEST_NAMES` 在 S1 三文件后依次登记 `test_layer1_short_codes_digest.py`、`test_layer1_renderer_legend.py`、`test_layer1_perception_unit.py`、`test_layer1_integration.py`。按实际落地文件运行，T2 后四份须齐全，严禁误将未落地用例计为通过。
3. 保留 `AC-01.3` 三核心包 `civ5_agent_console`、`civ5_agent_console.orchestrator`、`civ5_agent_console.orchestrator.ports` 各自独立干净子进程探针，零急切加载 `PIL`、`mcp`、`httpx2`、`langgraph`、`llm_gateway`。优化模式 `PYTHONOPTIMIZE=1` 同样以显式退出判定，不使用 `assert`。区分核心包探针与主动加载渲染模块。
4. 阶段 1 审计失败返回 1 并短路阶段 2/3。阶段 2 pytest 零匹配归一为 1，用法错误 4 映射为 2 并跳过阶段 3。其余情形按 `--with-regression` 决定是否运行阶段 3，测试失败或上游非零返回 1，其余环境/中断异常按原规则返回 2，全部成功返回 0。保留严格模式 `-W error`。

---

## 五、 分阶段执行检查清单（Checklist）

### `S2-Plan`：详细设计与八阶段分解

- [x] 锁定 `S2-D1` 至 `S2-D5`，完成两路只读规划和现有接口核对。
- [x] 编制零实现代码规格、逐段白名单、工作量预警与变更申请草案。
- [x] 两份规划文档完成独立异构只读评审，问题闭环并取得 `VERDICT: PASS`（`AGY / Gemini 4 Neon (medium)` R1 `2×P1 / 1×P2` 全量修复 → R2 全量复审 `VERDICT: PASS`，`0×P0 / 0×P1 / 0×P2`，基线 `c35c908`）。
- [x] 取得用户书面批准（含 `P1-CR-01` / `M4-SYNC-04` 变更授权），正式冻结 S2 验收要求为 `v1.0`（2026-12-13），登记审批凭证并交接 `S2-E0`。

### `S2-E0`：受控契约变更

- [x] 核对授权，按 §4.0 定点修改共享 DTO、两份测试及四份文档，端口零差异。
- [x] 通过三套严格检查，复核旧资产行为与特批路径，上位 `v1.1` 再冻结，登记 SHA（`beee221`）与独立评审结论（`AGY / Gemini 4 Neon medium` `VERDICT: PASS`）。

### `S2-E1`：短码与摘要

- [x] 验证五类编码、六种城邦简码、旧串与原生复合串、整数歧义、三回合粘性、双轨升级及迷雾隔离。
- [x] 核对摘要、存活快照与端口两同步方法，完成独立导入、内存自检及评审。

### `S2-E2a`：几何与同源图例

- [x] 核对奇偶行六邻接、北向、六顶点、规范河边与跨缝矩形。
- [x] 验证静态图例字节稳定、动态说明不虚构、无 PIL 或循环导入，完成评审。

### `S2-E2b`：全 8 图层纯内存渲染

- [x] 验证双视口 PNG、五类徽标、血条比例、军民错位、坐标、字体回退及逐层开关像素变化。
- [x] 只改经济标量时像素不变，恶意迷雾输入在开关两态均不泄露，零直接磁盘写入，完成评审。

### `S2-E3`：感知、导出与运行器

- [x] 验证 5+2 调用、分页异常、局部缓存和刷新、并发取消、落盘失败不发布与图文一致。
- [x] 登记六模块与测试顺序，核对 S1 导出、三核心探针、阶段短路与严格模式，完成评审。

### `S2-T1`：离线单测

- [x] 落地三份离线测试，以 `isinstance`、`inspect.signature`、`inspect.iscoroutinefunction` 核对两个端口方法，补齐配置、渲染与静态门禁反例。
- [x] 覆盖 0、400、401 及更多格、重复页、空页续页、总数漂移、缓存取消与故障。严格模式、命中过滤及负向过滤符合预期，完成评审。

### `S2-T2`：真实 MOCK 集成

- [x] 真实 `civ5-mcp` MOCK 子进程分别加载 `default_turn45_ambush.json`（17 格，3 个隐藏迷雾敌军）及至少一份已跟踪 `turn2_live_smoke_*.json`（68 格，12 我军、2 敌军）。缩小分页大小至如 25，实证跨页、全景和局部高亮。
- [x] 经 `tmp_path` 局部资产端口桩落盘读回，核对零泄露、刷新与清理。零 LIVE 依赖、零快照改动、零孤儿进程与残留，完成评审。

### `S2-V1`：全模式验收与签收

- [x] `tests/run_m4pkg1_tests.py` 默认、`--strict-all`、`-k "test_layer1"`、`--with-regression` 均退出 0，负向 `--filter "__nonexistent__"` 退出 1。M2、M3、M4-P1、M4-P2、M4-C0、M4-Pkg4 六套回归全绿，仓库根 `.venv\Scripts\pytest.exe` 全量零失败。
- [x] 审计 `8ec5f08` 封版路径、`bebfae0` 上位冻结历史、`c35c908` S1 与 S2 增量、E0 完工 SHA 后再冻结文件。核对提交历史与净差异，排除特批外越权改动，核实中文 docstring 100%、无 `tests/m4/fakes/` 及 `data/` 残留。
- [x] 汇总逐段与终版独立跨模型只读评审 `PASS`，逐条记录 `S2-AC-01` 至 `S2-AC-09` 证据与签收结论到交接台账，回写上位 `S2 ✅` 并交接 S3，冻结验收正文零改动。

---

## 六、 待审批验收/契约变更申请台账

| 申请编号 | 变更原因与批准范围 | 影响、验证与再冻结 | 当前状态 |
| :--- | :--- | :--- | :--- |
| **`P1-CR-01` / `M4-SYNC-04`** | 整数无法独立表达归属、兵种演变、城邦类型与人口。批准仅在 `S2-E0` 按 §4.0 变更 `ShortCodeEntryDTO.entity_id`、两份测试和四份上位文档，保留整数反查及端口签名。 | 旧整数元数据失效按 `MediaAssetNotFoundError` 处理，不静默迁移。核验五类往返、重启读盘、三套严格检查与特批差异，上位升版 `v1.1` 后重冻。**`S2-E0` 再冻结锚点已登记为 `beee221`（完整 SHA：`beee221774cdb4ee64fe922a2c7eb39eca65ab66`）**，`AGY / Gemini 4 Neon (medium)` 独立跨 Provider 终审 `VERDICT: PASS`。 | ✅ 已批准并完成落地再冻结（2026-12-13 `S2-E0` 锚点 `beee221`，后续 `S2-E1`~`S2-V1` 严格锁定 6 份再冻结文件） |
| `S2-V1` F1 / F2 | 为防归属名泄露及修正裁后图文偏差，用户一次性批准仅改 `A/perception.py`、`T/test_layer1_perception_unit.py`、`A/map_renderer.py`、`T/test_layer1_renderer_legend.py`。 | 按左列顺序以 blob `1cfcf00`、`248122a`、`fc4cd18`、`4901dd8` 再冻结。契约与验收条款不变。 | ✅ 2026-12-14 已再冻结 |
| `S2-AC-07.4` | 用户批准按落盘资产不可变、返回副本隔离签收。 | `ImageRefDTO` 可赋值，修改副本不影响缓存和已存资产。 | 2026-12-14 已批准（Session 8） |

---

## 七、 各会话交接日志窗口区（Session Log）

**标准卡片模板**。按序追加“交接窗口 `Session N` — 日期（阶段编号与主题）”。逐卡记录认领阶段、起止基线、阶段结果、实际新增/修改文件、检查命令与退出码、独立评审结论及问题闭环、审批与未决风险、下一会话起手指令。未执行项明确标为待办，不覆盖旧卡片。

### 交接窗口 `Session 0` — 2026-12-13（`S2-Plan`：Layer 1 详细设计、八阶段分解与 `v1.0` 正式冻结）

* **认领阶段**　`S2-Plan`，起始基线 `HEAD = c35c908`，上位冻结基线 `8ec5f08`，S1 起始 `bebfae0`。
* **阶段结果**　✅ **`S2-Plan` 已完成并正式冻结 `v1.0`**（独立异构复审 R2 `VERDICT: PASS`，`0×P0 / 0×P1 / 0×P2`；2026-12-13 获用户书面批准 `Layer 1` 详细设计、8 阶段拆解与 `P1-CR-01` / `M4-SYNC-04` 受控变更授权，并正式冻结 `M4-Pkg1-S2验收要求.md` 为 `v1.0`），下一阶段进入 **`S2-E0`**。
* **规划器与评审记录**
  * 规划器 `Codex / gpt-6.3-astra (high)` 完成两路只读规划，执行器 `Codex / gpt-6.3-astra (medium)` 并行落地两份规划文档。已核对 S1 交接风格、上位契约、现有端口、DTO、M2 分页与运行器。
  * R1 独立异构只读评审（`AGY / Gemini 4 Neon (medium)`）：`VERDICT: REJECT`（`0×P0 / 2×P1 / 1×P2`：修复 `M4-Pkg1-S2验收要求.md` §三 PowerShell 多锚点/再冻结/`data/` 审计脚本与 §一 2 处相对路径死链，对齐 `M4-Pkg1-S2任务进度.md` 中 `S2-V1` 填写签收表白名单），全部 3 项 100% 采纳修复并在当前仓库实测审计脚本全绿；
  * R2 独立异构只读全量复审（`AGY / Gemini 4 Neon (medium)`）：**`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，基线 `c35c908`，实证 7 处相对路径全部有效且仅存在两份目标新增文档）。
  * 用户已于 2026-12-13 书面批准规划方案、`P1-CR-01` / `M4-SYNC-04` 受控变更授权并正式冻结 `M4-Pkg1-S2验收要求.md` 为 `v1.0`；`S2-E0` 再冻结锚点待 `S2-E0` 完工后登记。
* **本会话新增/修改文件清单**
  * `[NEW]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S2任务进度.md`
  * `[NEW]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S2验收要求.md`
* **交接给下一会话的接力起手指令（认领 `S2-E0`：前置受控契约变更）**
  1. 先读本文档 §一、§二（`S2-D3`）、§三、§4.0、§六（已获批 `P1-CR-01` / `M4-SYNC-04`）及冻结版 [M4-Pkg1-S2验收要求.md](M4-Pkg1-S2验收要求.md)（`v1.0`）。
  2. 按 §4.0 精确白名单定点落地 `ShortCodeEntryDTO.entity_id: str` 契约、同步两份既有测试与四份上位文档（上位 `M4-Pkg1验收要求.md` 受控升版 `v1.1` 并重冻），确保 `orchestrator/ports.py` 100% 零改动，跑通 `run_m4c0_tests.py --strict-all`、`run_m4pkg4_tests.py --strict-all` 与 `run_m4pkg1_tests.py`，经独立跨模型评审 `PASS` 后登记 `S2-E0` 完工提交 SHA 并交接 `S2-E1`。

---

### 交接窗口 `Session 1` — 2026-12-13（`S2-E0`：前置受控契约变更 `P1-CR-01` / `M4-SYNC-04` 与再冻结锚点 `beee221`）

* **认领阶段**　`S2-E0`，起始基线 `HEAD = a39a3fd`（`S2-Plan` 起始 `c35c908`，上位冻结基线 `8ec5f08`）；再冻结锚点提交（Commit A）为 **`beee221`**（完整 SHA：`beee221774cdb4ee64fe922a2c7eb39eca65ab66`），本台账与上位台账登记由紧随其后的 Commit B 完成（严禁在 Commit A 后触碰任何 6 份再冻结文件）。
* **阶段结果**　✅ **`S2-E0` 已完成并立即重新冻结**（`AGY / Gemini 4 Neon (medium)` 跨 Provider 独立只读终审 **`VERDICT: PASS`**，`0×P0 / 0×P1 / 0×P2`；三套严格验收脚本全部退出码 `0`），下一阶段进入 **`S2-E1`**。
* **调度、执行与评审闭环记录**
  * **只读规划器**（`Codex / gpt-6.3-astra (medium)`）：完成全仓 `ShortCodeEntryDTO` / `entity_id` 影响面检索，确认未命中任何重规划条件（`orchestrator/ports.py` 与 `orchestrator/foundation/media_asset_store.py` 零改动兼容，且强调 `mode="before"` 校验器须抛 `ValueError` 以确保下游 Pydantic `ValidationError` 稳定转为 `MediaAssetNotFoundError`），拆分为 `E0-A` / `E0-B` / `E0-C` 执行段与主调度 `E0-D` 签结段，设计双提交（Commit A 精确 6 文件再冻结 + Commit B 仅登记两份进度台账）方案以彻底避免 SHA 自引用。
  * **`E0-A`（L2 `Codex / gpt-6.3-astra medium`）**：修改 `schemas/orchestrator.py` 与 `tests/m4/test_m4c0_orchestrator_schemas.py`；独立评审（`Codex / gpt-6.2-sol medium`）签结 **`VERDICT: PASS`**（基线 `a39a3fd`）。
  * **`E0-B`（L2 `Codex / gpt-6.3-astra medium`）**：修改 `tests/m4/foundation/test_media_asset_store.py`，新增冷启动磁盘 JSON 核验与旧整数 `.meta.json` 拒绝/跳过/零改写回归测试；独立评审（`Codex / gpt-6.2-sol medium`）复跑 `105 passed` 并签结 **`VERDICT: PASS`**。
  * **`E0-C`（L3 `Codex / gpt-6.3-astra high`）**：执行前精准识别并上报 `S2` 六文件全冻与 `S4/S5` 填写签收表/回写结项日志的潜在审计冲突，经主调度裁定分层审计口径（`S2` 内 6 文件全冻；全周期至 `S4-B`/`S5` 中 4 文件永久再冻结、`模块4设计进度.md` 至 `S4-B` 零差异仅 `S5` 结项回写、`M4-Pkg1验收要求.md` 仅 `S4`/`S5` 填写 §四签收表）后落地 `M4-Pkg1验收要求.md`（`v1.1`）与 `模块4内部接口说明.md`；独立评审（`Codex / gpt-6.2-sol medium`）指出 1 项 P2（两处补齐城邦未知人口 `城邦类型短码:城邦ID(?)` 如 `MAR:23(?)` 且城市/城邦未知人口禁填默认 `0`），已当场修复闭环。
  * **`E0-D` 主调度收口与终审**：主调度在 `docs/M4/docs/模块4设计进度.md` §4.3 登记 `M4-SYNC-04` 并实跑全部四套检查，随后派发独立跨 Provider 异构只读终审器 **`AGY / Gemini 4 Neon (medium)`** 对精确 6 份 Commit A 文件全量复核，达成 **`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，6 项门禁全通）。
* **本会话修改文件清单（严格 100% 落入 `S2-E0` 白名单，冻结版 `M4-Pkg1-S2验收要求.md` 与 `orchestrator/ports.py` 零改动）**
  * **Commit A（`$e0 = beee221`，精确 6 份 `$e0Refreeze` 再冻结文件，`+172/-19`）**：
    * `[MOD]` `Civ5AgentBridge/src/civ5_agent_console/schemas/orchestrator.py`
    * `[MOD]` `Civ5AgentBridge/tests/m4/test_m4c0_orchestrator_schemas.py`
    * `[MOD]` `Civ5AgentBridge/tests/m4/foundation/test_media_asset_store.py`
    * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1验收要求.md`（受控升版 `v1.1`）
    * `[MOD]` `Civ5AgentBridge/docs/M4/docs/模块4内部接口说明.md`
    * `[MOD]` `Civ5AgentBridge/docs/M4/docs/模块4设计进度.md`
  * **Commit B（仅台账 SHA 登记与交接日志，零触碰上述 6 份再冻结文件）**：
    * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1任务进度.md`
    * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S2任务进度.md`
* **实测命令与真实退出码**
  * `python "Civ5AgentBridge\tests\run_m4c0_tests.py" --strict-all` → `exit=0`（阶段 1 通过 10 项，`103 passed`）
  * `python "Civ5AgentBridge\tests\run_m4pkg4_tests.py" --strict-all` → `exit=0`（阶段 1 通过 5 项，`207 passed`）
  * `python "Civ5AgentBridge\tests\run_m4pkg1_tests.py"` → `exit=0`（阶段 1 通过 4 项，`375 passed`）
  * `python "Civ5AgentBridge\tests\run_m4pkg1_tests.py" --strict-all` → `exit=0`（阶段 1 通过 4 项，`375 passed`，`-W error` 零告警）
  * 多锚点与 `$e0 = beee221` 再冻结审计（`8ec5f08`、`bebfae0`、`c35c908`、`beee221`，含 4.1 六文件再冻结零净差异/零后续历史、4.2 S1 文件零改动、5 白名单、5.1 上位禁区、6 `data/` 零残留）：全部退出码 `0`。
* **未决风险与注意事项**
  * 自 `beee221` 起，上述 6 份 `$e0Refreeze` 文件已彻底重新冻结，`S2-E1` ~ `S2-V1` 任何提交严禁再次触碰（即便先改再还原也会触发 `git log "$e0..HEAD"` 历史审计失败）。
  * `S2-E1` 至 `S2-E2b` 阶段请遵守 §3.1 运行器时序：暂不登记 `tests/run_m4pkg1_tests.py` 或 `A/__init__.py`，统一待 `S2-E3` 一次登记 6 个模块。
* **交接给下一会话的接力起手指令（认领 `S2-E1`：粘性注册表、语义串与摘要）**
  1. 先读本文档 §一、§二（`S2-D3` 五类编码规则）、§三（`S2-E1` 白名单与禁区）、§4.1–§4.2 规格及冻结版 [`M4-Pkg1-S2验收要求.md`](M4-Pkg1-S2验收要求.md)（重点 `S2-AC-02`、`S2-AC-03`、`S2-AC-05`）。
  2. 仅在白名单 `src/civ5_agent_console/orchestrator/game_adapter/short_codes.py` 与 `digest.py` 落地粘性注册表、五类语义串编解码、`parse_entity_raw_id`、双轨升级继承、迷雾隔离、紧凑摘要与存活快照（零 `PIL`、零 MCP、零磁盘 I/O、100% 中文 docstring），严禁触碰 `A/__init__.py`、几何/渲染/感知模块、运行器及 `beee221` 六份再冻结文件。
  3. 完成内存冒烟与独立干净无 `PIL`/MCP 导入自检，经独立跨模型异构只读评审 `VERDICT: PASS` 后回写本文档并交接 `S2-E2a`。

---

### 交接窗口 `Session 2` — 2026-12-13（`S2-E1`：粘性注册表、五类语义串编解码与紧凑摘要）

* **认领阶段**　`S2-E1`，起始基线 `HEAD = f2d5c83`（`S2-E0` 再冻结锚点 `beee221`，`S2-Plan` 起始 `c35c908`，上位冻结基线 `8ec5f08`）。
* **阶段结果**　✅ **`S2-E1` 已完成并通过跨 Provider 独立异构只读终审**（`AGY / Gemini 4 Neon (medium)` 终审 **`VERDICT: PASS`**，`0×P0 / 0×P1 / 0×P2`，6 项门禁全通），下一阶段进入 **`S2-E2a`**。
* **调度、执行与多轮异构评审闭环记录**
  * **只读规划器**（`Codex / gpt-6.3-astra medium`）：核对 `ports.py`、`schemas/orchestrator.py`、`game_state.py`、`world_map.py`、`diplomacy.py`、`CAB_Collector_Diplo.lua`/核心采集器与两类离线快照结构，确认未命中任何重规划条件；明确 `OrchestratorConfigError` 源自 `orchestrator.ports`、城市人口采用显式 `population_measured` 标志（杜绝默认 `0` 误判实测）、`EnemyUnitDTO`/`EnemyCityDTO` 无 `is_met` 禁输出 `owner_name`，并拆分为 `E1-A`（L3）与 `E1-B`（L2）两段顺序落地。
  * **`E1-A`（`short_codes.py`）**：
    * L3 执行器（`Codex / gpt-6.3-astra high`）初版落地；
    * R1 独立评审（`Codex / gpt-6.2-sol medium`）检出 1×P0（升级旧 ID 观察绕过新键迷雾与重定向后冲突观察）、3×P1（LIVE 连升丢链首/未来回合绑定箭头提前泄露、已发布箭头语义串次回合丢失、并发读写 torn read 与回滚覆盖）、1×P2（不可哈希 `expected_kind`）及既有 `game_adapter/__init__.py` 急切导入观察 → L3 定点修复闭环（引入 `RLock` + 不可变快照写时复制原子发布、禁止已退休旧键绕过迷雾）；
    * R2 复审（`Codex / gpt-6.2-sol medium`）确认 R1 全 5 项闭环，另检出 1×P1（绑定回合重扫旧兵种产生自箭头 `SCOUT->SCOUT`）与 1×P2（不可哈希 `str` 子类）→ L2（`Codex / gpt-6.3-astra medium`）精准修复；
    * R3 复审（`Codex / gpt-6.2-sol medium`）确认 R2 两项通过，另检出 1×P1（连续显式升级链重扫中间已淘汰旧兵种未拦截）→ L2 引入 `retired_old_types: frozenset[str]` 根治任意长度显式升级链；
    * R4 复审（`Codex / gpt-6.2-sol medium`）16 组连续显式升级探针 + `-O` 复核后签结 **`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`）。
  * **`E1-B`（`digest.py`）**：
    * L2 执行器（`Codex / gpt-6.3-astra medium`）初版落地；
    * R1 独立评审（`Codex / gpt-6.2-sol medium`）检出 1×P1（四组列表同主键换序结果变化）与 2×P2（全角分隔符 `｜` 未清洗、`DigestLimits.__init__` 缺少显式中文 docstring）→ L2 补齐四组多级决胜排序键（未遇盟友真名不入排序防侧信道）、同步清洗 `|`/`｜`、显式定义 `DigestLimits.__init__` 中文 docstring 并保留 `frozen=True`；
    * R2 复审（`Codex / gpt-6.2-sol medium`）确认全部 3 项源码修复与内存回归/导入探针/单文件 AST 审计通过（因按 §3.1 暂未登记至运行器且尚未提交，程序性提示交由终审整体签结）。
  * **主调度联合验证与跨 Provider 终审**：主调度跑通 10 项普通/`-O` 干净导入探针、单文件与内存模拟登记 AST 审计（无环路）、端口逐符号签名对齐与两份真实离线快照联合冒烟、`beee221`/`c35c908` 再冻结与保护审计；随后由 **`AGY / Gemini 4 Neon (medium)`** 执行独立跨 Provider 只读全量终审，6 项门禁全通并签结 **`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`）。
* **本会话新增/修改文件清单（严格 100% 落入 `S2-E1` 精确白名单）**
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/short_codes.py`
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/digest.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S2任务进度.md`（仅阶段交接回写）
* **实测命令与真实退出码（均在 `Civ5AgentBridge` 仓库根以 `.venv\Scripts\python.exe -B -W error` 内存执行）**
  * 三核心包标准导入（普通与 `-O` 共 6 探针）+ 隔离父包 `game_adapter.__init__` 后的 `short_codes` / `digest` 导入（普通与 `-O` 共 4 探针）→ `exit=0`（`PROBES_OK: 10/10`，重依赖命中数 `0`）
  * 单文件 `_collect_file_findings`（2 文件）+ 内存模拟登记 `LAYER_1_MODULES` 执行 `_audit_game_adapter_ast(check_runner_docstring=True)` → `exit=0`（`passed=12, failed=0`，100% 中文 docstring，单向依赖 `digest -> short_codes` 零环路）
  * 联合内存冒烟（`ShortCodeResolverPort` `isinstance`/`signature`/`iscoroutinefunction`、五类编码与反解、双轨/连续显式升级、迷雾与未遇哨兵零泄露、摘要预算与四组同主键换序、存活快照与 `default_turn45_ambush.json`（3 单位）/`turn2_live_smoke_cli_20261203_131816.json`（12 单位）对账）→ `exit=0`（`ALL_JOINT_MEMORY_CHECKS_PASS`）
  * 多锚点与再冻结审计（`beee221` 6 份再冻结文件零净差异/零后续历史、`c35c908` S1 保护文件零差异、`8ec5f08` 上位禁区零差异、`orchestrator/ports.py` 零差异、`tests/m4/fakes` 不存在、`data/` 零残留）→ `exit=0`（`MULTIANCHOR_REFREEZE_OK`）
* **未决风险与注意事项**
  * **运行器临时未登记（符合 §3.1 既定时序）**：`short_codes.py` 与 `digest.py` 暂未登记至 `tests/run_m4pkg1_tests.py` 的 `LAYER_1_MODULES` 与 `game_adapter/__init__.py`，因此当前不声称 `run_m4pkg1_tests.py --strict-all` 全门禁通过；统一待 `S2-E3` 一次登记全部 6 个 Layer 1 模块并恢复全门禁。
  * **既有 `game_adapter/__init__.py` 急切导入提醒（供 `S2-E3` 关注）**：S1 既有的 `game_adapter/__init__.py:32` 直接 `from .mcp_session import ...`，导致外部直接 `import civ5_agent_console.orchestrator.game_adapter.<submod>` 时会先触发父包加载 `mcp`/`httpx2`/`anyio`；`S2-AC-01` 三核心包探针不受影响（均 0 命中），`S2-E1` 严守白名单未动 `__init__.py`，供 `S2-E3` 调整入口导出时知悉评估。
  * `beee221` 的 6 份 `$e0Refreeze` 文件与 `S2-E1` 已签结的 `short_codes.py`/`digest.py` 在 `S2-E2a` 期间继续严格只读。
* **交接给下一会话的接力起手指令（认领 `S2-E2a`：odd-r 几何与同源双层图例）**
  1. 先读本文档 §一、§二（`S2-D1`、`S2-D2`）、§三（`S2-E2a` 白名单与禁区）、§4.3–§4.4 规格及冻结版 [`M4-Pkg1-S2验收要求.md`](M4-Pkg1-S2验收要求.md)（重点 `S2-AC-01`、`S2-AC-04`、`S2-AC-06`、`S2-AC-09`）。
  2. 仅在白名单 `src/civ5_agent_console/orchestrator/game_adapter/hex_geometry.py` 与 `map_legend.py` 落地尖顶六边形 odd-r 几何/视口/规范 `E`/`SE`/`SW` 河边/跨接缝矩形拆分、单源视觉规范 `VisualSpec`、`RenderedViewMetadata`、`build_static_legend_prompt()` 与 `build_dynamic_view_description(...)`（零 `PIL`、零 MCP、零循环导入、100% 中文 docstring），严禁触碰 `S2-E1` 模块、`map_renderer.py`、`A/__init__.py`、`tests/run_m4pkg1_tests.py` 及 `beee221` 6 份再冻结文件。
  3. 完成奇偶行六邻接/北上/接缝拆分/静态字节稳定/动态字段隔离内存冒烟、三核心包与隔离父包无 `PIL` 导入探针、单文件与内存模拟登记 AST 审计，经独立跨模型异构只读评审 `VERDICT: PASS` 后回写本文档并交接 `S2-E2b`。

---

### 交接窗口 `Session 3` — 2026-12-13（`S2-E2a`：odd-r 六边形几何与同源双层图例）

* **认领阶段**　`S2-E2a`，起始基线 `HEAD = 20c80ec`（`S2-E0` 再冻结锚点 `beee221`，`S2-Plan` 起始 `c35c908`，上位冻结基线 `8ec5f08`）。
* **阶段结果**　✅ **`S2-E2a` 已完成并通过跨 Provider 独立异构只读全量终审**（`AGY / Gemini 4 Neon (medium)` 终审 **`VERDICT: PASS`**，`0×P0 / 0×P1 / 0×P2`，6 项终审门禁全通），下一阶段进入 **`S2-E2b`**。
* **调度、执行与多轮异构评审闭环记录**
  * **只读规划器**（`Codex / gpt-6.3-astra medium`）：核对 M2 `_hex_distance_odd_r`、`CAB_Collector_Tactical.lua` 河边映射（`IsWOfRiver/IsNWOfRiver/IsNEOfRiver -> E/SE/SW`）、`schemas/orchestrator.py`、`short_codes.py` 与 `tests/run_m4pkg1_tests.py` AST 规则，确认无阻塞性重规划触发；明确两项关键边界裁定：① `hex_geometry.py` 严守仅标准库，非法几何参数确定性抛 `ValueError`（配置边界转换留由 `S2-E3`）；② `is_wrap_y=True` 且地图高度为奇数时 odd-r 周期为 2 无法维持无扭曲环面与距离对称性，由 `hex_distance`/`build_viewport` 确定性抛 `ValueError` 而纯网格 `normalize_coord`/`split_wrap_rect` 保持可用。拆分为 `E2a-A`（L3）与 `E2a-B`（L2）两段顺序落地。
  * **`E2a-A`（`hex_geometry.py`）**：
    * L3 执行器（`Codex / gpt-6.3-astra high`）初版落地（仅标准库，9 公开符号齐全，`MappingProxyType` + `frozen=True` 深度不可变，odd-r 奇偶行邻接、北上屏幕 Y 轴反转、正上顺时针六顶点、`E`/`SE`/`SW` 规范河边、横向与偶高纵向卷绕距离、全景边距与跨 X 接缝局部视口、`split_wrap_rect` 全边界）；
    * R1 独立评审（`Codex / gpt-6.2-sol medium`）完成邻接、与 M2 距离对齐、三边公共边重合、卷绕对称/三角不等式、跨缝投影、AST 11 分桶及独立无重依赖导入复核，一次性签结 **`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，blob `c6aca0daadaaa908729897e9efb7f9a8d80d4cf3`）。
  * **`E2a-B`（`map_legend.py`）**：
    * L2 执行器（`Codex / gpt-6.3-astra medium`）初版落地（8 公开符号齐全，单向依赖 `.hex_geometry` 与 `schemas.orchestrator`，零 `PIL`/MCP/`short_codes`）；
    * R1 独立评审（`Codex / gpt-6.2-sol medium`）检出 1×P1（私有只读 `ShortCodeEntryDTO` 子类破坏 DTO 值相等与 JSON/资产读回相等）与 1×P2（动态文本清洗遗漏全角管道 `｜` 与 `Cc`/`Cf` 控制字符）→ L2（`Codex / gpt-6.3-astra medium`）移除私有子类改为标准 `ShortCodeEntryDTO` 独立深拷贝，并引入 `unicodedata` 清洗全角管道与控制符；
    * R2 复审（`Codex / gpt-6.2-sol medium`）确认 `P1-01` 彻底闭环（`0×P0 / 0×P1`），检出 1×P2 边界（纯控制符作为空层原因或缺失备注绕过非空检验导致动态输出 `（）` 或孤立 `；`）→ L2 在构造期基于清洗结果拒绝纯控制符/纯空白原因与备注，并在渲染端增加 `无有效数据`/`无` 双保险兜底；
    * R3 复审（`Codex / gpt-6.2-sol medium`）在普通与 `-O` 模式验证双保险闭环、DTO 双向相等/JSON 往返、静态图例字节稳定（`6,543` 字节）与 AST 11 分桶全空，签结 **`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`）。
  * **主调度联合验证与跨 Provider 终审**：主调度跑通 10 项普通/`-O` 干净导入探针、单文件与内存模拟登记 4 个 Layer 1 模块的 AST 全量审计（`passed=12, failed=0`，零环路）、跨 X 接缝几何→图例端到端联合内存冒烟（普通与 `-O`）、多锚点与 `beee221` 再冻结审计；随后由 **`AGY / Gemini 4 Neon (medium)`** 执行独立跨 Provider 只读全量终审，6 项门禁全通并签结 **`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`）。
* **本会话新增/修改文件清单（严格 100% 落入 `S2-E2a` 精确白名单）**
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/hex_geometry.py`
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/map_legend.py`
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S2任务进度.md`（仅阶段交接回写）
* **实测命令与真实退出码（均在 `Civ5AgentBridge` 仓库根以 `.venv\Scripts\python.exe -B -W error` 内存执行）**
  * 三核心包标准导入（普通与 `-O` 共 6 探针）+ 隔离父包 `game_adapter.__init__` 后的 `hex_geometry` / `map_legend` 导入（普通与 `-O` 共 4 探针）→ `exit=0`（`PROBES_OK: 10/10`，重依赖命中数 `0`）
  * 单文件 `_collect_file_findings`（`hex_geometry.py` 9 公开符号、`map_legend.py` 7 公开符号 + `VISUAL_SPEC_VERSION`，11 分桶 0 违规）+ 内存模拟登记 4 个 Layer 1 模块执行 `_audit_game_adapter_ast(check_runner_docstring=True)` → `exit=0`（`SIM_AST_AUDIT_OK: passed=12, failed=0`，100% 中文 docstring，单向依赖零环路）
  * 几何→图例端到端联合内存冒烟（普通与 `-O` 模式：跨 X 接缝 `center=(79,10), radius=3` 拆两段 `canonical_rects`、接缝投影连续性、直接驱动 `RenderedViewMetadata` 与 `build_dynamic_view_description`、`ShortCodeEntryDTO` 双向相等、静态图例 UTF-8 字节稳定性 `6,543` 字节 / SHA-256 `6d0a9ff7357d695c00858077edb606fc02786cf66d69a9a39f302351753520cd`）→ `exit=0`（`JOINT_SMOKE_OK`）
  * 多锚点与再冻结审计（`beee221` 6 份再冻结文件零净差异/零后续历史、`c35c908` S1 保护文件零差异、`8ec5f08` 上位禁区零差异、`20c80ec` 既有已跟踪文件零改动、`orchestrator/ports.py` 零差异、`tests/m4/fakes` 不存在、`data/` 零残留）→ `exit=0`（`MULTIANCHOR_REFREEZE_OK`）
* **未决风险与注意事项**
  * **运行器临时未登记（符合 §3.1 既定时序）**：`hex_geometry.py` 与 `map_legend.py` 连同 `S2-E1` 两模块暂未登记至 `tests/run_m4pkg1_tests.py` 的 `LAYER_1_MODULES` 与 `game_adapter/__init__.py`，统一待 `S2-E3` 一次登记全部 6 个 Layer 1 模块并恢复全门禁。
  * **纵向奇数高度卷绕保护（供 `S2-E2b`/`S2-T1` 知悉）**：odd-r 纵向卷绕要求 `height % 2 == 0`，当 `is_wrap_y=True` 且 `height` 为奇数时 `hex_distance` 与 `build_viewport` 确定性抛出 `ValueError`（`normalize_coord` 与 `split_wrap_rect` 不受影响）。
  * **既有 `game_adapter/__init__.py` 急切导入提醒（延续至 `S2-E3`）**：S1 既有 `game_adapter/__init__.py` 直接导入 `mcp_session` 会在原生导入子模块时加载 `mcp`/`httpx2`；`S2-AC-01` 三核心包探针不受影响，待 `S2-E3` 处理入口导出时一并评估。
  * `beee221` 的 6 份 `$e0Refreeze` 文件与 `S2-E1`/`S2-E2a` 已签结的四份模块在 `S2-E2b` 期间严格只读。
* **交接给下一会话的接力起手指令（认领 `S2-E2b`：全 8 图层纯内存离屏渲染）**
  1. 先读本文档 §一、§二（`S2-D1`、`S2-D2`）、§三（`S2-E2b` 白名单、禁区与高复杂度 L3 升级预警）、§4.5 规格及冻结版 [`M4-Pkg1-S2验收要求.md`](M4-Pkg1-S2验收要求.md)（重点 `S2-AC-01`、`S2-AC-04`、`S2-AC-05`、`S2-AC-06`、`S2-AC-09`）。
  2. 仅在白名单 `src/civ5_agent_console/orchestrator/game_adapter/map_renderer.py` 落地全 8 类 `TacticalOverlayEnum` 纯内存离屏渲染器（消费 `hex_geometry.py` 与 `map_legend.py` 的 `get_visual_spec()` / `RenderedViewMetadata`；包内唯一允许导入 `PIL`；零 MCP、零直接磁盘写入、零扫描系统字体文件，字体缺省回退 Pillow 11+ `ImageFont.load_default(size=...)`；独立于 `BORDER_AND_FOG` 强制净化 `REVEALED_FOG` 与未探明格隐藏单位/旧短码/焦点；零全局数值 HUD；100% 中文 docstring），严禁触碰 `S2-E1`/`S2-E2a` 模块、`perception.py`、`A/__init__.py`、`tests/run_m4pkg1_tests.py` 及 `beee221` 6 份再冻结文件。
  3. 完成全景/局部双视口 PNG 魔数与解码尺寸、五类徽标/血条/同格军民错位、逐层开关像素差异、只改经济标量像素 100% 一致、恶意迷雾输入在开关两态零泄露与 AST 审计自检，经独立跨模型异构只读评审 `VERDICT: PASS` 后回写本文档并交接 `S2-E3`。

---

### 交接窗口 `Session 4` — 2026-12-13（`S2-E2b`：全 8 图层纯内存离屏渲染）

* **认领阶段**　`S2-E2b`，起始基线 `HEAD = 5647e89`（`S2-E0` 再冻结锚点 `beee221`，`S2-Plan` 起始 `c35c908`，上位冻结基线 `8ec5f08`）。
* **阶段结果**　✅ **`S2-E2b` 已完成并通过跨 Provider 独立异构只读全量终审**（`Codex / gpt-6.2-sol medium` R4 复审 **`VERDICT: PASS`** + `AGY / Gemini 4 Neon medium` 跨 Provider 终审 **`VERDICT: PASS`**，`0×P0 / 0×P1 / 0×P2`，6 项终审门禁全通），下一阶段进入 **`S2-E3`**。
* **调度、执行与多轮异构评审闭环记录**
  * **只读规划器**（`Codex / gpt-6.3-astra medium`）：核对 `hex_geometry.py`、`map_legend.py`、`short_codes.py`、`schemas/orchestrator.py`、`schemas/world_map.py`、`tests/run_m4pkg1_tests.py`、Pillow 13.0.0（`ImageFont.load_default(size=...)` 返回 `FreeTypeFont`、零磁盘字体扫描）及离线快照字段，确认未命中任何重规划条件；明确 `ExploredTileDTO.visibility` 仅含 `VISIBLE`/`REVEALED_FOG`（未探明以地块缺失表达）、以 `model_fields_set` 区分实测披露与 DTO 默认值、全景缩放钳制至 `<=1.0` 并留降级说明，建议由 L3 一次性高内聚落地并按底座与完整闭环两检查点自检。
  * **主调度关键设计裁定**：执行器前置核对发现冻结 `ExploredTileUnitBriefDTO` / `EnemyUnitDTO` 仅披露 `hp` 无 `max_hp`，而 `ExploredTileCityDTO` 具备 `hp`/`max_hp`；主调度依据 `map_legend.py:402`（“已知当前生命值和上限才绘简洁血条，比例为当前值/上限并限制在 0 至 1；未知不绘”）正式裁定：维持单文件白名单不扩参、不臆造单位 `max_hp`，仅当最终保留可见单位徽标 > 0 时追加通用降级备注；`VISIBLE` 城市结合 `model_fields_set` 精确绘制比例血条，未披露或迷雾城不绘。
  * **L3 执行器初版与 R1–R4 异构评审闭环**（执行器 `Codex / gpt-6.3-astra high`；R1–R4 独立评审 `Codex / gpt-6.2-sol medium`）：
    * 初版落地 `map_renderer.py`（blob `804f967d`），检查点 1/2 及禁文件 I/O 自检全通。
    * **R1（`VERDICT: REJECT`，`1×P0 / 2×P1 / 3×P2`）**：检出同城冲突短码劫持（伪造 `S99` 静默替换 `X1`）、兼容 `friendly_unit_id` 无详表授权与角色一致性不足、小画布图层状态与短码基于中间像素、`None` 与显式空集 `()` 空层原因未区分、血条闭区间多算 1 列、卷绕地图非规范地块坐标未拒与 `zoom_scale=1e308` 触发 `OverflowError` → L3 全部 6 项定点修复（blob `789afa41`）。
    * **R2（`VERDICT: REJECT`，`0×P0 / 2×P1 / 0×P2` + 性能观测）**：确认 R1 全 6 项闭环，新检出单字符兵种 token（如 `UNIT_B`、`0:1:A->B`）过严未对齐 `short_codes.py`、16×16 协同遮挡下 `SHORT_CODE_BADGES` 记已绘但 `visible_short_codes` 为空，并观测 600 徽标 1280×720 耗时 10.1s → L3 对齐上游兵种 token 规则、改用紧凑局部裁片与像素归属追踪将 600 徽标优化至 ~0.48s（blob `b21cc4b0`）。
    * **R3（`VERDICT: REJECT`，`0×P0 / 2×P1 / 0×P2`）**：确认 R2-P1-1 与 600 徽标性能通过，精准定位出奇数画布宽度（`419×320`）城市血条裁片截断少 1 列导致填色偏高 1 列、以及 `owners` 粗粒度归属导致 38/3,844 次固定布局单徽标移除像素无变化 → L3 修复血条裁片预留余量并按实际遮罩可见轨道列数计算比例、改用徽标前后合成图 + 紧凑 `bbox` 逆序极小贡献集裁剪 + ZOC 单格裁片优化（blob `8c395bc7`，600 徽标单层 ~0.30s、全 8 层 ~0.65–0.72s）。
    * **R4（`VERDICT: PASS`，`0×P0 / 0×P1 / 0×P2`）**：普通与 `-O` 模式分别复核 625 个随机渲染案例（125 种子含 `seed=31`/`seed=124` × 5 尺寸）、2,454 枚发布徽标逐枚独立移除 **0 违例**、2,368 次已绘图层整体移除 100% 改变像素、`419×320`/`420×320`/`421×319` 城市血条 `0/10/50/80/100%` 精确匹配、600 徽标全 8 层 `0.632–0.681s`、各 7,755 项断言全绿与 AST `12/12` 通过。
  * **主调度联合验证与跨 Provider 终审**：主调度独立补测未披露城市 `max_hp` 不绘血条、迷雾两态零差异、封禁 `builtins.open`/`io.open`/`os.open` 全景 8 层 PNG 解码、模拟 5 模块 AST 审计（`12/12`）、8 项独立导入探针与多锚点再冻结审计；随后派发独立跨 Provider 只读终审器 **`AGY / Gemini 4 Neon (medium)`**（首轮遇偶发网络断开，新开独立线程复审），6 项终审门禁全通并签结 **`VERDICT: PASS`**（`0×P0 / 0×P1 / 0×P2`，blob `8c395bc7`）。
* **本会话新增/修改文件清单（严格 100% 落入 `S2-E2b` 精确白名单）**
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/map_renderer.py`（blob `8c395bc70cbaef008ae1452ec2e5b5ebeb5b5535`）
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S2任务进度.md`（仅阶段交接回写）
* **实测命令与真实退出码（均在 `Civ5AgentBridge` 仓库根以 `.venv\Scripts\python.exe -B -W error` 及 `-O` 纯内存 stdin 执行）**
  * 主调度联合内存验证（公开符号与 §4.5 精确签名、未披露城市 `max_hp` 不绘 vs 实测披露 `hp+max_hp` 比例可区分、迷雾城市禁绘血条与隐藏单位在 `BORDER_AND_FOG` 开关两态下像素/短码/元数据/动态说明 100% 零差异、封禁 `builtins.open`/`io.open`/`os.open` 下全景 8 层渲染与 PNG 魔数/尺寸 `512×384` 解码、静态图例稳定、模拟登记 5 模块执行 `_audit_game_adapter_ast(check_runner_docstring=True)`）→ 普通与 `-O` 均 `exit=0`（`SIM_AST_AUDIT_OK: passed=12, failed=0`，`JOINT_VERIFY_OK optimize=0/1`）
  * 独立干净导入探针（三核心包普通/`-O` 共 6 探针零重依赖 + 隔离父包导入 `map_renderer` 普通/`-O` 共 2 探针仅加载 `PIL` 零 `mcp`/`httpx2`/`langgraph`/`llm_gateway`/`foundation`）→ `exit=0`（`PROBES_OK: 8/8`）
  * 多锚点与再冻结审计（`beee221` 6 份再冻结文件零净差异/零后续历史、`c35c908` 9 份 S1 保护文件零差异、`8ec5f08` 上位禁区与 `data/` 原始快照零差异、`5647e89` 既有已跟踪文件零改动、`orchestrator/ports.py` 零差异、`tests/m4/fakes` 不存在、`data/` 零残留）→ `exit=0`（`MULTIANCHOR_REFREEZE_OK`）
  * R4 与跨 Provider 终审独立复核（625 案例 / 2,454 徽标独立移除 0 违例 / 奇数偶数宽度城市血条精确列数 / 600 徽标全 8 层 ~0.65s / 普通与 `-O` 全量核心断言全绿）→ 均 `exit=0` 且 `VERDICT: PASS`
* **未决风险与注意事项（供 `S2-E3` / `S2-T1` 重点关注）**
  * **运行器临时未登记（符合 §3.1 既定时序）**：`short_codes.py`、`digest.py`、`hex_geometry.py`、`map_legend.py`、`map_renderer.py` 共 5 个模块暂未登记至 `tests/run_m4pkg1_tests.py` 的 `LAYER_1_MODULES` 与 `game_adapter/__init__.py`，统一待 `S2-E3` 连同 `perception.py` 一次登记全部 6 个 Layer 1 模块并恢复全门禁。
  * **既有 `game_adapter/__init__.py` 急切导入提醒（`S2-E3` 落地时核查）**：S1 既有 `game_adapter/__init__.py` 直接导入 `mcp_session`，且 `S2-E3` 新增导出 `map_renderer`（导入 `PIL`）时需特别注意 `S2-AC-01` 三核心包探针（`civ5_agent_console`、`civ5_agent_console.orchestrator`、`civ5_agent_console.orchestrator.ports`）仍必须 100% 零加载 `PIL`/`mcp`/`httpx2`/`langgraph`/`llm_gateway`，且 `tests/run_m4pkg1_tests.py` 需确保仅 `map_renderer.py` 允许导入 `PIL`。
  * **已锁定的血条与角色边界（供 `S2-E3` / `S2-T1` 对齐）**：① 冻结 `world_map.py` 单位摘要 DTO 无 `max_hp`，渲染器按 `map_legend.py` 规范不臆造单位上限，仅在最终保留可见单位徽标 > 0 时追加通用降级备注；`VISIBLE` 城市结合 `model_fields_set` 精确绘制比例血条；② 单次无矛盾角色及升级 `OldType` 历史权威由上游 `StickyShortCodeResolver` 保证，`map_renderer.py` 负责阻断同城多短码/跨类别冲突、全局角色冲突与无 `friendly_units` 详表的兼容 `friendly_unit_id`。
  * `beee221` 6 份 `$e0Refreeze` 文件与 `S2-E1`/`S2-E2a`/`S2-E2b` 已签结的五份模块在 `S2-E3` 期间继续严格只读。
* **交接给下一会话的接力起手指令（认领 `S2-E3`：感知编排、渐进导出与运行器审计门禁升级）**
  1. 先读本文档 §一、§二（`S2-D1`–`S2-D4`）、§三（`S2-E3` 白名单、禁区与**很高工作量最高优先级预警**）、§4.6–§4.7 规格、Session 2–4 未决注意事项及冻结版 [`M4-Pkg1-S2验收要求.md`](M4-Pkg1-S2验收要求.md)（重点 `S2-AC-01`、`S2-AC-02`、`S2-AC-06`、`S2-AC-07`、`S2-AC-09`）。
  2. 仅在白名单 `A/perception.py`、`A/__init__.py`、`tests/run_m4pkg1_tests.py` 落地 `PerceptionService`（5+2 MCP 分页感知、`1<=page_size<=400` 异常检测、迷雾净化与 `asyncio.to_thread` 渲染、同回合缓存与跨 X 接缝 `refresh_tiles=True` 局部刷新、构造期注入 `MediaAssetStorePort.put_png` 落盘与无等待点原子发布、`invalidate_cache` 防旧任务回填）、S2 渐进导出（保留 S1 全部 11 项并新增 §4.7 六模块公开符号），以及 `tests/run_m4pkg1_tests.py` 一次登记全部 6 个 Layer 1 模块、唯一 `map_renderer.py` `PIL` 许可、测试顺序表与三核心包普通/`PYTHONOPTIMIZE=1` 无 `assert` 探针。
  3. 严禁触碰 `S2-E1`/`S2-E2a`/`S2-E2b` 五份已签结源码、Layer 0 文件、既有测试用例及 `beee221` 6 份再冻结文件；完成 5+2/分页故障/局部缓存与取消冒烟及 `tests/run_m4pkg1_tests.py --strict-all` 全绿，经独立跨模型异构只读评审 `VERDICT: PASS` 后回写本文档并交接 `S2-T1`。

---

### 交接窗口 `Session 5` — 2026-12-14（`S2-E3`：感知编排、渐进导出与运行器审计门禁升级）

* **认领阶段**　`S2-E3`，起始基线 `HEAD = 5154d89`（`S2-E0` 再冻结锚点 `beee221`，`S2-Plan` 起始 `c35c908`，上位冻结基线 `8ec5f08`）。
* **阶段结果**　✅ **`S2-E3` 已完成并通过三路联合完整全量只读终审**（R5 三路并行全量验收：`Codex / gpt-6.2-sol (medium)` **`VERDICT: PASS`** + `CodeBuddy / deepseek-v4.1-flash` **`VERDICT: PASS`** + `CodeBuddy / hy4` **`VERDICT: PASS`**，全部 `0×P0 / 0×P1 / 0×P2`；全包 6 个 Layer 1 模块已一次登记入运行器并恢复全门禁），下一阶段进入 **`S2-T1`**。
* **调度、规划裁决、执行与五轮联合评审闭环记录**
  * **只读规划器**（`Codex / gpt-6.3-astra medium`）：全面核查 Layer 0/1 源码、M2 5+2 工具签名、`__init__.py`、`tests/run_m4pkg1_tests.py` 与 S1 冻结测试，精准识别两项关键边界并由主调度在现有 `S2-E3` 白名单内裁决落地（零修改冻结测试与已签结模块）：
    1. **`game_adapter/__init__.py` 导出兼容裁决**：S1 冻结测试 `test_layer0_session_unit.py:505` 硬断言 `len(game_adapter.__all__) == 11` 且不可改动，而 §4.7 全量导出为 S1 11 项 + S2 六模块 32 项（共 43 项）。裁定保持 `__all__` 为 S1 冻结 11 项，新增 32 项通过 `if TYPE_CHECKING:` + `LAYER_1_PUBLIC_EXPORTS` + PEP 562 `__getattr__`（纯函数内静态相对导入，零 `importlib`/`__import__`、顶层零急切加载 `PIL`）+ `__dir__()` 完整暴露于包顶层。
    2. **`StickyShortCodeResolver` 事务原子发布裁决**：在不改动只读 `short_codes.py` 前提下，于同包内通过锁内捕获 `_state` 基准快照构造隔离候选解析器执行 `update`/摘要/存活快照/渲染，锁绝不跨 `await`，在存图前与提交/返回前复核失效代际、缓存对象身份及基准 `_state` 身份后再一次无 `await` 提交；并遵循 §4.6 第 5 条（“已完成的外部写入不等于缓存提交”，封版 `MediaAssetStorePort` 无单资产回滚接口）。
  * **两段串行实现**：
    * **`E3-A`（L3 `Codex / gpt-6.3-astra high`）**：落地 `perception.py`（`TurnPerceptionCache`、`LocalMapResult`、`PerceptionServiceConfig`、`PerceptionService`），实现 5+2 MCP 分页感知与异常矩阵、迷雾与未遇文明净化、同包写时复制候选事务、全景/局部渲染及跨 X 接缝 `refresh_tiles=True` 拆分刷新，557 项内存自检与两份离线快照内存沙箱核对全通。
    * **`E3-B`（L3 `Codex / gpt-6.3-astra high`）**：落地 `__init__.py`（43 项公开导出、顶层零 `PIL`）与 `tests/run_m4pkg1_tests.py`（一次登记全部 6 个 Layer 1 模块、仅 `map_renderer.py` 允许 `PIL`、`__init__.py` 永久禁直接导 `PIL`、补齐 4 份 S2 测试顺序表且未落地测试明确标注不计通过、三核心包普通与 `PYTHONOPTIMIZE=1` 共 6 个无 `assert` 独立干净子进程探针、保持原有 11 个 `AUDIT_CHECKS` 键及阶段短路契约）。
  * **R1–R5 三路联合全量验收闭环**（联合验收器：`Codex / gpt-6.2-sol medium` + `CodeBuddy / deepseek-v4.1-flash` + `CodeBuddy / hy4`；定点修复：`Codex / gpt-6.3-astra medium`）：
    * **R1**：B/C 均 `PASS`；A 检出 2 项真实 P1（`run_m4pkg1_tests.py` 经 `__init__.py` 间接导入上层符号漏检、`perception.py` 公开 `cache.city_states` 对 `ally_is_unmet=True` 的真名脱敏净化）→ 定点闭环。
    * **R2**：B/C 均 `PASS`；A 检出 `tests/run_m4pkg1_tests.py:467` 1 项 P1（仅保留 `__getattr__` 惰性 `match name` 分支且用 `as value` 别名返回时未映射公开分支名）→ 定点闭环（新增 `__getattr__` `match`/`if` 分支绑定与 `globals()` 写入解析）。
    * **R3**：A 检出 `perception.py:689` 1 项 P1（`inspect_local_map(refresh_tiles=False)` 在等待渲染/`put_png` 期间外部切局或改写 `resolver` 时仍返回旧图）→ 定点闭环（三条感知路径统一在存图前与返回/提交前锁内复核解析器状态、缓存代际及对象身份，锁不跨 `await`）。
    * **R4**：B/C 均 `PASS`；A 确认 R3-P1 18 个并发用例行为全部生效，另检出 `tests/run_m4pkg1_tests.py:477` 1 项语法等价边界（`if "Shadow" == name` 反向比较与 `case "Shadow" as matched` 的 `ast.MatchAs` 解包）→ 定点闭环（对称支持双向 `==`/`is`/`in`/递归 `or` 及嵌套 `MatchAs`/`MatchOr`）。
    * **R5（终审）**：三路全新独立线程完整全量实测，**A（`Codex / gpt-6.2-sol medium`）、B（`CodeBuddy / deepseek-v4.1-flash`）、C（`CodeBuddy / hy4`）3/3 全票签结 `VERDICT: PASS`**（全部 `0×P0 / 0×P1 / 0×P2`，三文件 blob SHA 逐字节核验一致）。
* **本会话新增/修改文件清单（严格 100% 落入 `S2-E3` 精确白名单）**
  * `[NEW]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/perception.py`（blob `d2e868f5e1260c438b26b603ad0355f658b81ccc`）
  * `[MOD]` `Civ5AgentBridge/src/civ5_agent_console/orchestrator/game_adapter/__init__.py`（blob `10e65b7abbefd32f20a89e85f269a302f50867ba`）
  * `[MOD]` `Civ5AgentBridge/tests/run_m4pkg1_tests.py`（blob `3245dd82d472ed56f46061e064b704283e7c6eff`）
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S2任务进度.md`（仅阶段交接回写）
* **主调度与三路终审实测命令与真实退出码**
  * 主调度多锚点再冻结审计（`beee221` 6 文件净差异/历史、`c35c908` 9 项 S1 保护文件、`8ec5f08` 上位禁区、`tests/m4/fakes/` 不存在、`data/` 排除 `!! data/runtime/` 零残留与零 diff）→ `exit=0`（`MULTIANCHOR_REFREEZE_OK`）
  * 主调度终版运行器复核：`.venv\Scripts\python.exe -B tests/run_m4pkg1_tests.py --strict-all -p no:cacheprovider` → `exit=0`（阶段 1 `9/9`、AST `12/12` 审计 10 个源码文件零违规、三核心包普通与 `PYTHONOPTIMIZE=1` 6 探针全 0 命中、`game_adapter` 12 项禁导探针 0 命中、`375 passed in 28.40s`、`-W error` 零告警；4 份待落地 Layer 1 测试明确提示未计入）
  * 三路 R5 终审独立复核（`--strict-all`、负向 `--filter` exit=1、阶段短路、R4-P1 6 类惰性重导出反例、43 符号身份与顶层零 `PIL`、5+2 契约/增强降级、0/400/401+ 与异常分页矩阵、迷雾与 `city_states` 未遇盟友脱敏、18 并发与 6 取消/失败场景、默认局部 0 MCP 与跨 X 接缝刷新）：三路均 `exit=0` 且 **`VERDICT: PASS`**
* **未决风险与注意事项（供 `S2-T1` / `S2-T2` 重点关注）**
  * **S1 冻结测试与 `__init__.__all__` 边界**：`game_adapter.__all__` 固定保留 S1 的 11 项以兼容冻结测试 `test_layer0_session_unit.py:505`；S2 全部 32 项公开符号可通过 `from civ5_agent_console.orchestrator.game_adapter import ...`、`getattr`、`__dir__()` 及 `LAYER_1_PUBLIC_EXPORTS` 访问，且顶层导入包不加载 `PIL`（`S2-T1` 可直接编写覆盖断言）。
  * **既有 `game_adapter/__init__.py` 对 `mcp_session` 的直接导入**：S1 既有契约直接导出 `McpSessionManager` 等符号，因此直接导入 `game_adapter` 会加载 `mcp`/`httpx2`（`PIL` 为 0）；`S2-AC-01.3` 三核心包普通与 `PYTHONOPTIMIZE=1` 六探针均 0 命中全部重依赖。
  * **MOCK 模式 `active_session_id` 为空**：离线 MOCK 场景下 `BridgeStatusDTO.active_session_id` 为空字符串，`S2-T1` / `S2-T2` 调用 `sync_turn_context(...)` 时应显式传入 `game_id_override`（或覆盖测试显式/缺省两种路径）。
  * **外部写入孤立资产边界**：按 §4.6 第 5 条，渲染期干扰在 `put_png` 前拦截（`put_png=0`），`await put_png(...)` 进入后若并发发生外部状态变更，感知层抛出 `GameAdapterFaultError` 并保证已提交缓存与解析器零污染（已完成的外部写入不等于缓存提交）。
  * `beee221` 6 份 `$e0Refreeze` 文件、全部 6 个 Layer 1 源码模块、`__init__.py`、Layer 0 三文件与 `tests/run_m4pkg1_tests.py` 在 `S2-T1` 期间严格只读。
* **交接给下一会话的接力起手指令（认领 `S2-T1`：离线单测与门禁反例）**
  1. 先读本文档 §一、§二、§三（`S2-T1` 精确白名单与禁区）、§四、§五及冻结版 [`M4-Pkg1-S2验收要求.md`](M4-Pkg1-S2验收要求.md)（重点 `S2-AC-01` ~ `S2-AC-07`、`S2-AC-09`）。
  2. 仅在白名单 `tests/m4/game_adapter/test_layer1_short_codes_digest.py`、`test_layer1_renderer_legend.py`、`test_layer1_perception_unit.py` 落地完整离线单元测试与静态审计反例（严禁触碰源码、运行器、既有 Layer 0 测试、真实 `civ5-mcp` 子进程及 `beee221` 6 份再冻结文件；严禁创建 `tests/m4/fakes/`）。
  3. 跑通 `tests/run_m4pkg1_tests.py --strict-all`、`-k "test_layer1"`（有效非零用例全绿）与负向 `--filter` 退出 `1`，经独立评审 `VERDICT: PASS` 后回写本文档并交接 `S2-T2`。

---

### 交接窗口 `Session 6` — 2026-12-14（`S2-T1`：Layer 1 全量离线单测与静态门禁反例）

* **认领阶段**　`S2-T1`，起始基线 `HEAD = 97ccbf4`（`S2-E0` 再冻结锚点 `beee221`，`S2-Plan` 起始 `c35c908`，上位冻结基线 `8ec5f08`）。
* **阶段结果**　✅ **`S2-T1` 已完成并通过多轮突变验证与独立全量终审**（三份白名单纯离线测试共落地 **545 条**高强度用例；`--strict-all` 全量 **920 passed** `exit=0`、`-k "test_layer1"` **545 passed** `exit=0`、负向 `--filter` 归一返回 `exit=1`；R11 双路终审 `Codex / gpt-6.2-sol medium` + `CodeBuddy / deepseek-v4.1-flash` **2/2 全票 `VERDICT: PASS`**，叠加 `CodeBuddy / hy4std` R1–R7 连续 7 轮 `PASS` 记录，全部 `0×P0 / 0×P1 / 0×P2`），下一阶段进入 **`S2-T2`**。
* **调度、边界裁定与 R1–R11 突变验收闭环记录**
  * **只读规划器**（`Codex / gpt-6.3-astra medium`）：审阅全部 6 个 Layer 1 模块、`__init__.py`、`ports.py`、`tests/run_m4pkg1_tests.py` 与 Layer 0 测试，确认无跨模块规格矛盾（未命中源码重规划条件），拆分为三个独占单文件的并行执行段 `T1-A` / `T1-B` / `T1-C`（均采用经用户提前批准的 L3 `Codex / gpt-6.3-astra high`），并将运行器 AST/PEP 562/干净导入反例归入 `T1-A`。
  * **主调度冻结边界裁定（零触碰已冻结源码）**：
    1. **`zoom_scale=1e308` 投影溢出防护归属**：`hex_geometry.py` 维持 `S2-E2a` 只读并仅测其自身参数校验，`zoom_scale=1e308` 投影安全范围防护（抛 `ValueError`、无 `OverflowError`）按 `S2-E2b` 契约于 `map_renderer.render_map` 入口验证；
    2. **`ImageRefDTO` 不可变语义**：`schemas/orchestrator.py` 为 `beee221` 永久再冻结文件（无 Python `frozen=True`），按资产不可变与副本/磁盘隔离语义强断言（篡改返回 DTO 不污染缓存与落盘 `.meta.json`，后续写入不覆盖既有资产）；
    3. **离线执行口径**：新增三份 `test_layer1_*.py` 100% 纯离线零真实 `civ5-mcp` 子进程，阶段终检仍按 `S2-T1` 退出门禁完整执行 `--strict-all`、`-k "test_layer1"` 与负向 `--filter`。
  * **三段并行落地**：`T1-A`（`test_layer1_short_codes_digest.py`）、`T1-B`（`test_layer1_renderer_legend.py`）、`T1-C`（`test_layer1_perception_unit.py`，blob `3146cca7` 全 11 轮零缺陷一次性通过）均一次跑通 `-W error` 零告警。
  * **R1–R11 突变闭环与终审签结**（R1–R7 三路联合：`Codex / gpt-6.2-sol medium` + `CodeBuddy / deepseek-v4.1-flash` + `CodeBuddy / hy4std`；R8 起 `hy4std` 触发 `429 Quota exceeded` 预计 22:10 重置，经用户书面批准 R9–R11 改由 `GPT-6.2-Sol` + `DeepSeek-V4.1-Flash` 双路终审并叠加 `hy4std` R1–R7 连续 7 轮 `PASS` 证据）：
    * **R1 → R2**：闭环 `P1-1`（五类徽标最终 PNG 轮廓几何提取与 20 种两两合并突变击杀）及 `P1-2`（先初版透传探针 → R2 升级为唯一执行导入的**同一子进程**直接写出 `sys.flags.optimize` 并以双突变自证必失败）；
    * **R3 → R4**：闭环 `R3-P2`（`test_main_short_circuit` 补 `(0, 1, 1)`）→ R4 扩展为全 6 组运行器退出码矩阵（含 `(0, 0, 1, 1)` 阶段 3 回归失败与 `(0, 2, 0, 2)` 阶段 2 中断）及城市血条 `0/25/50/75/100%` 五档逐列比例精确断言；
    * **R5 → R6**：补齐 `test_local_zoom_scale_expands_rendered_hex_span_and_spacing`（`0.8/1.0/1.5` 局部缩放 PNG 实测跨度与中心距）→ R6 升级为差分图实际非零 RGB 变化像素总数（实心占比 `>60%` + `0.64 / 2.25` 平方缩放，击杀 1px 空心轮廓与锁死 `1.0` 双突变）；
    * **R7**：补齐 `test_tactical_path_across_fog_and_unexplored_is_masked`（`show_fog=False/True` × `fog/unexplored` 4 组，击杀 `_tile_mask` 忽略 `visible_only=True` 突变）；
    * **R8 → R10**：将静态图例五类 `entity_id_rule` 升级为完整规则逐字精确断言（击杀城邦规则缩减与「保留前导 `UNIT_`」反义词突变），并补齐 `test_unit_type_strips_only_single_leading_unit_prefix`（我军/敌军 `UNIT_UNIT_ARCHER` 仅剥离单个前导及升级收敛，击杀递归去前缀突变）；
    * **R11（终审）**：**`Codex / gpt-6.2-sol (medium)` 与 `CodeBuddy / deepseek-v4.1-flash` 双路 2/2 全票 `VERDICT: PASS`（`0×P0 / 0×P1 / 0×P2`）**，三文件终版 blob SHA-1 逐字节核验一致。
* **本会话新增/修改文件清单（严格 100% 落入 `S2-T1` 精确白名单，零触碰源码、运行器、Layer 0 测试与 `beee221` 6 份再冻结文件）**
  * `[NEW]` `Civ5AgentBridge/tests/m4/game_adapter/test_layer1_short_codes_digest.py`（blob `11aaf2fcf351decd813b86586bc70b8cbf13131e`，950 行，214 例）
  * `[NEW]` `Civ5AgentBridge/tests/m4/game_adapter/test_layer1_renderer_legend.py`（blob `6b5852b4b0ef0c0e164c0b039e9883ecd1a43c06`，1033 行，123 例）
  * `[NEW]` `Civ5AgentBridge/tests/m4/game_adapter/test_layer1_perception_unit.py`（blob `3146cca702876c08d59f7992ec091932355f2305`，1146 行，208 例）
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S2任务进度.md`（仅阶段交接回写）
* **主调度与 R11 终审实测命令与真实退出码（均在 `Civ5AgentBridge` 目录执行）**
  * `.venv\Scripts\python.exe -B tests/run_m4pkg1_tests.py --strict-all -k "test_layer1" -p no:cacheprovider` → `exit=0`（阶段 1 `9/9`、AST `12/12` 审计 10 源码文件零违规、三核心包普通与 `PYTHONOPTIMIZE=1` 6 探针全 0 命中、`545 passed, 375 deselected`、`-W error` 零告警）
  * `.venv\Scripts\python.exe -B tests/run_m4pkg1_tests.py --strict-all -p no:cacheprovider` → `exit=0`（阶段 1 `9/9`、**`920 passed`**（375 既有 + 545 新增）、`-W error` 零告警；`test_layer1_integration.py` 明确标注待后续阶段落地未计入）
  * `.venv\Scripts\python.exe -B tests/run_m4pkg1_tests.py --filter "__nonexistent_s2_case__" -p no:cacheprovider` → `exit=1`（`920 deselected`，pytest 退出码 5 归一返回 1）
  * 多锚点与再冻结审计（`beee221` 6 份再冻结文件零净差异/零后续历史、`c35c908` 9 份 S1 保护文件零差异、`8ec5f08` 上位禁区零差异、`97ccbf4` 既有已跟踪文件零改动、`tests/m4/fakes/` 不存在、`data/` 排除 `!! data/runtime/` 零残留与零 diff）→ `exit=0`
* **未决风险与注意事项（供 `S2-T2` / `S2-V1` 关注）**
  * **S1 既有集成测试偶发 Windows PID 树超时观察（非 S2 缺陷）**：R8-B 首轮全量并发跑既有只读 S1 文件 `test_layer0_integration.py::test_real_concurrent_calls[False-stdio]` 时偶发 1 次 Windows 5s `CreateToolhelp32Snapshot` PID 存活超时，随后隔离 4/4 与全量连续复跑均 100% 通过。`S2-T2` 与 `S2-V1` 正式签收时建议注意子进程回收隔离并在高负载结束后复跑留证。
  * **`test_layer1_integration.py` 仍待 `S2-T2` 落地**：运行器已将其登记在顺序表中但正确排除于当前通过计数之外。
  * `beee221` 6 份 `$e0Refreeze` 文件、全部源码、运行器、Layer 0 测试及本阶段已签结的三份 Layer 1 离线测试在 `S2-T2` 期间继续严格只读。
* **交接给下一会话的接力起手指令（认领 `S2-T2`：真实 `civ5-mcp` MOCK 子进程集成）**
  1. 先读本文档 §一、§二、§三（`S2-T2` 精确白名单与禁区）、§四、§五及冻结版 [`M4-Pkg1-S2验收要求.md`](M4-Pkg1-S2验收要求.md)（重点 `S2-AC-07`、`S2-AC-08`、`S2-AC-09`）。
  2. 仅在白名单 `tests/m4/game_adapter/test_layer1_integration.py` 落地真实 `civ5-mcp` MOCK 子进程端到端集成测试：分别加载 `default_turn45_ambush.json`（17 探索格，含 3 个隐藏迷雾敌军）与至少 1 份已跟踪 `turn2_live_smoke_*.json`（68 探索格、12 我军、2 敌军），缩小 `page_size`（如 `<=25`）实证跨页分页、全景与局部高亮渲染、迷雾隐藏敌军零泄露、经 `tmp_path` 局部 `MediaAssetStorePort` 桩落盘读回、局部缓存 0 MCP 与显式刷新，以及 `aclose()` 后进程树 0 孤儿回收（注意 MOCK 模式下 `BridgeStatusDTO.active_session_id` 为空，需显式传 `game_id_override`）。
  3. 严禁触碰源码、运行器、既有 Layer 0/1 离线测试、原始快照、LIVE 服务及 `beee221` 6 份再冻结文件，严禁创建 `tests/m4/fakes/` 或在 `data/` 遗留文件；跑通 `tests/run_m4pkg1_tests.py --strict-all`、`-k "test_layer1"` 与负向 `--filter` 退出 1，经独立评审 `VERDICT: PASS` 后回写本文档并交接 `S2-V1`。

---

### 交接窗口 `Session 7` — 2026-12-14（`S2-T2`：真实 `civ5-mcp` MOCK 子进程端到端集成）

* **认领阶段**　`S2-T2`，起始基线 `HEAD = 03d9c1f`（`S2-E0` 再冻结锚点 `beee221`，`S2-Plan` 起始 `c35c908`，上位冻结基线 `8ec5f08`）。
* **阶段结果**　✅ **`S2-T2` 已完成并通过 R1–R5 双路联合全量只读终审**（白名单新建 `tests/m4/game_adapter/test_layer1_integration.py` 共 4 例高强度真实子进程集成与载荷扫描反例测试；`--strict-all` 全量 **924 passed** `exit=0`、`-k "test_layer1"` **549 passed** `exit=0`、负向 `--filter` 归一返回 `exit=1`；R5 双路终审 `Codex / gpt-6.2-astra medium` **`VERDICT: PASS`** `0×P0 / 0×P1 / 0×P2` + `CodeBuddy / deepseek-v4.1-flash high` **`VERDICT: PASS`** `0×P0 / 0×P1 / 1×P2` 非阻断冗余变量观察，共同核验终版 blob `6f804be2294c1e73923376b123dfbd8d6c18c9a3`），下一阶段进入 **`S2-V1`**。
* **调度、规划、执行与 R1–R5 联合评审闭环记录**
  * **只读规划器**（`Codex / gpt-6.3-astra high`）：实测核对 `default_turn45_ambush.json`（17 探索格，3 隐藏未探索敌军 `2:901/902/903`）与选定 `turn2_live_smoke_mcp_20261203_132147.json`（68 探索格、12 我军 / 2 可见敌军，含跨阵营共享 `raw_id=16385` 及同格双我军），锁定 `page_size=10`（实证 Turn 45 2 页 / Turn 2 7 页跨页）、第 2 回合非空跨 X 接缝双段矩形 `(29,2,39,24)`（19 格 / 2 页）+ `(0,2,11,24)`（6 格 / 1 页）、局部 `tmp_path` `_DiskAssetStore`（符合 `MediaAssetStorePort` 协议）与透明 `_RecordingMcpSession` 代理，确认无源码或白名单阻塞。
  * **L3 首版落地**（`Codex / gpt-6.3-astra high`）：单段落地 `test_layer1_integration.py`（532 行，3 组参数化端到端实例：`turn45-border`、`turn45-no-border`、`turn2-border`），一次跑通 `--strict-all` 与 `-k "test_layer1"`。
  * **R1–R5 双路联合全量只读评审与闭环**（验收器 A：`Codex / gpt-6.2-astra medium`；验收器 B：`CodeBuddy / deepseek-v4.1-flash high`；定点修复：L2 `Codex / gpt-6.3-astra medium` + R4 主调度 2 处极小断言修补）：
    * **R1 → R2**：闭环 A 的 `4×P1 / 3×P2` 与 B 的 `2×P2`（补齐刷新后窗口外逐格不变与完整接缝请求轨迹、结构化迷雾与双格式坐标 token `"(17, 17)"`/`"17,17"` 及逐次渲染即时缓存核查、SDK 强杀计数 `== 0` 与全部进程自然退出、`data/` 运行前后完整文件/目录/不可访问路径清单比对、`survival_snapshot` 逐项精确对账、全景资产短码精确全量对账 Turn 45=5 / Turn 2=15 及末次重读旧资产不可变、焦点邻域像素变化与动态说明绘制状态核对）；R2 B 签结 **`PASS`**。
    * **R2 → R3**：闭环 A 的 `1×P1 / 4×P2`（补齐对外载荷任意位置 `data:image/` 与 PNG Base64 及映射键递归扫描并新增 `test_forbidden_payload_scan` 1×1 PNG 反例、刷新期望脱离生产 `_sanitize` 独立构造、5 类真实 MCP 响应独立对账 `scalar_digest` 与可见敌军统计、Win32 进程枚举仅接受 `ERROR_NO_MORE_FILES(18)` 与关闭前根 PID 核验、空 `active_session_id` 故障精确指向 `get_bridge_status` 且唯一调用）；R3 B 签结 **`PASS`**。
    * **R3 → R4**：闭环 A 的 `1×P1 / 2×P2`（载荷扫描兼顾对象 `__dict__` 额外属性与循环引用并补 `LocalMapResult` 子类 `preview` 反例、常规与跨接缝刷新前在窗口内注入 `STALE_IMPROVEMENT_SENTINEL` 实证真实响应覆盖缓存、`scalar_digest` 标量段与尾部全景动态说明段分别对账）；R4 B 签结 **`PASS`**。
    * **R4 → R5（终审）**：闭环 A 最后 `2×P2`（`focus_path` 与 `plain_path` 双图同做三隐藏坐标 `UNEXPLORED` 雾色像素断言、最终资产清单与磁盘 `*.png`/`*.meta.json`/`iterdir()` 精确 ID 集合对账），**R5 双路 2/2 全票签结 `VERDICT: PASS`**（A：`0×P0 / 0×P1 / 0×P2`；B：`0×P0 / 0×P1 / 1×P2` 非阻断 `refresh_start` 冗余变量观察）。
* **本会话新增/修改文件清单（严格 100% 落入 `S2-T2` 精确白名单，零触碰源码、运行器、既有测试、原始快照与 `beee221` 6 份再冻结文件）**
  * `[NEW]` `Civ5AgentBridge/tests/m4/game_adapter/test_layer1_integration.py`（blob `6f804be2294c1e73923376b123dfbd8d6c18c9a3`，874 行，4 例，AST 中文 docstring 39/39 覆盖率 100%）
  * `[MOD]` `Civ5AgentBridge/docs/M4/game_adapter/M4-Pkg1-S2任务进度.md`（仅阶段交接回写）
* **主调度与 R5 终审实测命令与真实退出码（均在 `Civ5AgentBridge` 目录执行）**
  * `.venv\Scripts\python.exe -B -m pytest tests/m4/game_adapter/test_layer1_integration.py -v -W error -p no:cacheprovider` → `exit=0`（`4 passed in 6.49s`）
  * `.venv\Scripts\python.exe -B tests/run_m4pkg1_tests.py --strict-all -p no:cacheprovider` → `exit=0`（阶段 1 `9/9`、AST `12/12` 审计 10 源码文件零违规、三核心包普通与 `PYTHONOPTIMIZE=1` 6 探针 0 命中、全部 7 份测试文件正式收集齐全、**`924 passed in 41.90s`**、`-W error` 零告警）
  * `.venv\Scripts\python.exe -B tests/run_m4pkg1_tests.py -k "test_layer1" -p no:cacheprovider` → `exit=0`（`549 passed, 375 deselected`）
  * `.venv\Scripts\python.exe -B tests/run_m4pkg1_tests.py --filter "__nonexistent_s2_case__" -p no:cacheprovider` → `exit=1`（`924 deselected`，pytest 退出码 5 归一返回 1）
  * 多锚点与再冻结审计（`beee221` 6 份再冻结文件零净差异/零后续历史、`8ec5f08` `data/` 零差异、`tests/m4/fakes/` 不存在、`data/` 前后清单与快照 SHA-256 一致）→ `exit=0`（`MULTIANCHOR_REFREEZE_OK`）
* **未决风险与注意事项（供 `S2-V1` 关注）**
  * 本阶段全部 7 份 `game_adapter` 测试文件（Layer 0 三份 + Layer 1 四份）均已齐全落盘并纳入 `tests/run_m4pkg1_tests.py` 全门禁。
  * 本机既有 `data/runtime/` 含已忽略文件及少量权限受限目录，属环境既有机内运行态，审计时按冻结验收要求排除 `!! data/runtime/` 即可。
  * `S2-V1` 期间严禁修改任何源码、测试、上位冻结验收文档或 `M4-Pkg1-S2验收要求.md` §二条款正文（仅允许填写 §四签收表）。
* **交接给下一会话的接力起手指令（认领 `S2-V1`：全模式验收、六套回归与上位回写）**
  1. 先读本文档 §一、§三、§五及冻结版 [`M4-Pkg1-S2验收要求.md`](M4-Pkg1-S2验收要求.md) §二–§四。
  2. 严格按 `M4-Pkg1-S2验收要求.md` §三清单依次执行：`run_m4pkg1_tests.py` 默认、`--strict-all`、`-k "test_layer1"`、负向 `--filter`（退 1）、`--with-regression`；M2 / M3 / M4-P1 / M4-P2 / M4-C0（`--strict-all`）/ M4-Pkg4（`--strict-all`）六套回归；仓库根 `.venv\Scripts\pytest.exe` 全量回归；四锚点（`8ec5f08` / `bebfae0` / `c35c908` / `beee221`）历史与净差异审计。
  3. 汇总 `S2-E0` ~ `S2-T2` 与 `S2-V1` 独立跨模型只读终审 `VERDICT: PASS` 证据，在白名单内填写 `M4-Pkg1-S2验收要求.md` §四 9 项签收表、回写上位 `M4-Pkg1任务进度.md`（`S2 ✅`）与本文档，完成 `M4-Pkg1-S2` 结项并交接 `S3`。

### 交接窗口 `Session 8` — 2026-12-14（`S2-V1` 全量验收与签收）

* `HEAD 065a346` 加 §六四文件。证据根为 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S2-V1-603d7851-65d8-44b1-a700-87a7e0ee4913`。`FinalC/matrix.md` 按编号列出 01.1 至 09.3 及 09.4 逐段评审，09.4 后续终审与回写见本卡。
* `F1R3` 双路 `PASS`。过滤未遇归属名，外方盟友隐名，己方名称冲突时可隐名。MCP 5+2 不变。
* `F2R2` 双路 `PASS`。按裁后画面报告范围与焦点，坐标避让，空间不足时省略文字。刷新窗口不变。
* `FinalA` 中 `run_m4pkg1_tests.py` 默认及 `--strict-all` 各 1004 通过，`-k test_layer1` 629 通过，两个负向 `--filter` 均退出 1。`--with-regression` 首次退出 1，缩短 `TEMP/TMP` 并调整缓存路径后同版本复跑退出 0。
* `FinalB` 中 M2、M3、M4-P1、M4-P2、M4-C0、M4-Pkg4 分别通过 219、93、21、56、103、207 例，仓库根 `pytest` 1703 通过。以上正向终版命令均退出 0。未跑 LIVE。
* `FinalC` 四锚点历史与净差异合规，公开中文 docstring 含构造器 83/83。沙箱权限受限项经授权在沙箱外复核通过。临时快照已移出，17 份原件未变，无孤儿进程或测试残留。终审首轮因 07.4 口径缺授权退回，用户已批准按 §六签收。
* `S2-E0` 至 `S2-T2` 逐段评审均通过。`V1-C/R` 两路技术终审均为 `VERDICT: PASS`，无 P0/P1。`V1-D` 填写[验收要求](M4-Pkg1-S2验收要求.md) §四 9/9，更新本台账及[上位进度](M4-Pkg1任务进度.md) `Session 3`。`S2 ✅`，交接 `S3` 详细设计，待启动。

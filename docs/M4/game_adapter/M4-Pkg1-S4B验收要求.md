# M4-Pkg1-S4B（全仓上游零回归与基线审计）冻结验收要求

## 一、 整文件冻结声明
> [!CAUTION]
> 本文档（`F`）正式冻结为 `v1.1`。用户于 2026-12-26 书面批准 `P1-CR-04` 方案 A，仅 `CR04-Plan` 可升版。自 `$s4bStartV11` 起整文件再次永久只读，无签收或证据填写栏。执行记录、锚点与结论写入专项台账 [`T`](M4-Pkg1-S4B任务进度.md) 及对应附录。
> 每阶段按 `G-02` 校验两代冻结提交及各自区间。`$s4bStart..$s4bStartV11^` 锁定 `v1.0` 的 `FrozenBlobOID`，`$s4bStartV11..HEAD` 与当前工作树锁定 `v1.1` 的 `FrozenBlobOIDV11`。两段均要求零净差异、零修改历史，任一不符立即终止签收。
> 分别以两代冻结提交为 `$ref` 执行 `git -c core.quotepath=false rev-parse "${ref}:docs/M4/game_adapter/M4-Pkg1-S4B验收要求.md"`，逐一比对 `T` A 区对应 Blob。工作树执行 `git -c core.quotepath=false -c core.autocrlf=true hash-object --path="docs/M4/game_adapter/M4-Pkg1-S4B验收要求.md" -- "docs/M4/game_adapter/M4-Pkg1-S4B验收要求.md"`，字节 SHA-256 仅作参考。

## 二、 双层锚点与唯一事实源定义
| 锚点变量 | 锁定值或唯一事实源（动态锚点一律从 `T` 状态总览 B 区及 §五 读取，禁止用 `--diff-filter=A` 推断） | 审计用途 |
| :--- | :--- | :--- |
| `$planBase` | `8ec5f084fc40b884898d559258fe5d430f49cb41`（`8ec5f08`） | 包级全周期封版零侵入与 `P1-D6` 白名单起点 |
| `$e0` / `$s2v1` | `beee221774cdb4ee64fe922a2c7eb39eca65ab66` / `da30e4e7ba0defa2b3b6ac2d376a94c8331e35c6` | `S2-E0` 六文件受控例外、五文件严格再冻结与 `S2-V1` 窗口 |
| `$cr02` | `2d1c52d501553c88e63ba504456da89c1c953eea`（`2d1c52d`） | `P1-D6` 白名单内 `protocol.py` 历史已闭环特批 |
| `$cr03` | `eb0386f51931fc4d962b3fa69c21c41da82c8fe3`（`eb0386f`） | `P1-CR-03` 两单文件在 `8ec5f08..HEAD` 的唯一特批提交 |
| `$s4aCand` / `$s4aDone` | `fe8d791651514ad649ff053ffb525a371a3206e1` / `f2dd481c0a9f0da3e55151ecdee0a1adb4e9a785` | 包内代码/测试/运行器/说明书零漂移基线 / `S4-A` 完工点 |
| `$topoBase` / `$topoMerge` | `a6fc638dea39ee75b1f7fa46f9ef6af641e1f574` / `19b9f90d7fec1157269003036d9f0f372ed912fe` | `M4-S1工作计划.md` 预基线来源与合并拓扑核验锚点 |
| `$s4bFrozenBlob` | `T` 状态总览 `FrozenBlobOID`（40 位 Git Blob OID） | `F` 整文件抗 CRLF 内容冻结刚性指纹 |
| `$s4bStart` | `T` 状态总览登记值（`E0-B` 写入）：Plan 最后一次修改 `F` 的冻结提交 | `S4-B` 专项全仓写白名单审计起点（允许前序多轮 Plan 修订） |
| `$e0v12` | `T` 状态总览登记值（`E0-B` 写入）：`E0-A` 升版包级验收要求 `A` 至 `v1.2` 的提交 | 包级验收要求 `A` 新自锁比较基线（`S4-B` 与 `S5` 共用） |
| `$e0Reg` | `T` 状态总览登记值（`E1` 写入）：`E0-B` 台账登记提交 | 包级任务进度 `P` 在 `E1`～`V1` 零改动起点与 `Z1` 回写比较基线 |
| `$oldE1` | `b6a291e451d79288f27c8a4e5260ba0ecdeb3d16` | 首轮 `E1`，`XE1` 封存 |
| `$halt` | `f3e0009ab1197f498171e8941d061caac35e68fa` | 首轮 `E2` 熔断 |
| `$cr04` | `7d727334fd4c62c0ff0c4a62f02e39d018832f07` | `P1-CR-04` 两份 M2 测试唯一修复提交 |
| `$s4bFrozenBlobV11` | `T` A 区 `FrozenBlobOIDV11`（40 位 Git Blob OID） | `F v1.1` 刚性指纹 |
| `$s4bStartV11` | `T` B 区（`CR04-B` 写入） | `CR04-Plan` 冻结 `F v1.1` 与切换 `T` 只读区的提交 |
| `$cr04Req` | `CR04-Req` 在 `P` §六登记申请的提交，由 `CR04-B` 登记于 `T` §五并与 `A v1.3` 固定值互验 | `P` 两段历史自锁分界 |
| `$cr04v13` | `T` B 区（`CR04-B` 写入） | `CR04-A` 升版 `A` 至 `v1.3`，接替 `$e0v12` 为 `S4-B`/`S5` 共用自锁基线 |
| `$cr04Reg` | `T` B 区（`E1-R2` 写入） | `CR04-B` 落地提交，接替 `$e0Reg` 为 `P` 新自锁基线 |
| `$s4bCand` | `T` 状态总览登记值（`E3-B` 替换占位符写入）：`E3-A` 候选锁定提交 | `V1` 独立全量重验固定目标基线 |
| `$s4bCandReg` | `T` 状态总览登记值（`V1` 写入）：`E3-B` 纯占位符→SHA 替换提交 | 候选登记边界核验与 `V1` 阶段写范围起点 |
> 上表 `$e0v12`、`$e0Reg` 的用途保留 `v1.0` 历史口径，过渡及后续按 `G-11`～`G-14`。`GUI`=`tests/m2/test_m2v2_human_gui_parity_e2e.py`，`WPF`=`tests/m2/test_m2v2_wpf_oracle_cli.py`。
> **拓扑解耦与文档代号**：**`A`**=[`M4-Pkg1验收要求.md`](M4-Pkg1验收要求.md)，**`P`**=[`M4-Pkg1任务进度.md`](M4-Pkg1任务进度.md)，**`T`**=[`M4-Pkg1-S4B任务进度.md`](M4-Pkg1-S4B任务进度.md)，**`F`**=本文件，**`XE0`～`XZ1`**=六份固定阶段附录（均位于 `docs/M4/game_adapter/`）。读取 `T` 登记锚点后仅校验拓扑祖先序与区间授权文件集；放行 `[plan:]`/`[verify:]` 等空提交及组合 diff 为空的合并提交，不要求紧邻父子单提交或 `HEAD` 等于某登记提交。

## 三、 刚性验收判据（S4B-AC-01 ～ S4B-AC-09）
| 编号 | 主责 | 上位映射 | 必须同时满足的刚性判据（任一缺证、跳过、非零退出或越界即判 `REJECT`） |
| :---: | :---: | :---: | :--- |
| **`S4B-AC-01`** | `E0`/`CR04` | `AC-12.1` 前置 | 落地 `P1-CR-03`（`eb0386f`）两文件受控升版 `v1.2`（**已获用户书面裁定（2026-12-25），`E0` 已落地**）与 `19b9f90`/`a6fc638`（`M4-S1工作计划.md`）合并拓扑（历史事实审计口径澄清（非业务豁免），随本次规划确认或于 `E0` 一并落盘）；`E0-A`（`$e0v12`）仅改 `A` 五处获批区域（顶部声明、§一、`AC-12.1`、§三 `S4-B` 块、§五 `v1.2` 行），确立 `v1.2` 自锁三规则；`E0-B`（`$e0Reg`）仅改 `P` §一基线状态与 §六 `P1-CR-03` 落地注记（禁碰 §三/§五/§七）、`T` 获准区与 `XE0`；经独立只读复核 `PASS`（返工须再批重锁）。`CR04` 修复独立验收通过后，逐段复核 `CR04-Plan`（`F v1.1`、`T`）→ `CR04-Req`（`P` §六）→ `CR04-A`（`$cr04v13`，`A v1.3`）→ `CR04-B`（`$cr04Reg`，`P`、`T`、`R1`），全部 `PASS` 后方可重跑。 |
| **`S4B-AC-02`** | `E1-R2`（`V1` 重验） | `AC-01` | `run_m4pkg1_tests.py --with-regression` 阶段 1 全部静态检查通过（禁导红线、单向依赖、100% 中文 docstring、无 `tests/m4/fakes/`、普通/优化双模式干净子进程零急切加载）；包内全代码白名单（`orchestrator/game_adapter/`、`tests/m4/game_adapter/`、`tests/run_m4pkg1_tests.py`）相对 `fe8d791` 零净差异且零非空修改提交。 |
| **`S4B-AC-03`** | `E1-R2` | `AC-11.2` | 按序独立实跑 §4.1 前 6 套上游验收脚本（`run_m2`、`run_m3`、`run_m4p1`、`run_m4p2`、`run_m4c0 --strict-all`、`run_m4pkg4 --strict-all`），全部退出码 `0`、零失败。 |
| **`S4B-AC-04`** | `E1-R2`（`V1` 重验） | `AC-01` / `AC-11.1~2` | 原样 `python` 启动 `run_m4pkg1_tests.py --with-regression` 并证实自举切入 `.venv`；阶段 1 全绿、阶段 2 为 `3814` 项（`51` 文件）全通过零警告、阶段 3 真实子进程按序联跑 6 套上游脚本全部退出码 `0`。 |
| **`S4B-AC-05`** | `E2`（`V1` 重验） | `AC-11.3` | 在 `Civ5AgentBridge` 根目录执行 `.\.venv\Scripts\pytest.exe` 单进程统一收集运行 `tests/m2`、`m3`、`m4` 全量，退出码 `0`、零失败、零跨包状态污染，实测总数如实登记于附录 `§A2`。根目录默认 `pytest` 必须零关闭流异常。首轮未建 `XE2`，重跑直接建 `XE2`。 |
| **`S4B-AC-06`** | `E3`（`V1` 重验） | `AC-12.1` | 通过 §4.3 全部双层 Git 审计：`$s4bStart` 专项写白名单合规且 `G-02`/`G-05` 两代 `F`/`T` 保护通过；`8ec5f08` 封版路径排除 2 特批单文件后零差异零历史；`S2` 五份严格再冻结文件（含 `模块4设计进度.md`）零漂移；`CR-03` 两文件提交集合严格等于 `{$cr03}`；合并拓扑与 `P1-D6` 合规；说明书相对 `fe8d791` 零漂移；`G-09b` 两份 M2 测试各自的提交集合严格等于 `{$cr04}`；`$cr04v13..$s4bCand` 对 `A` 零差异。 |
| **`S4B-AC-07`** | `E1`/`E2` 实跑<br>`E3` 静态复核 | `AC-12.1` | `E1`（含 `E1-R2`）、`E2`（及 `V1` 重跑）每轮测试前后按 §4.2 核验 `data/` 全量递归清单（相对路径+字节数+`SHA-256`）零差集、工作区零 `??`、跑后残留 `civ5-mcp` 进程为 `0`；`E3` 不跑测试，静态复核已跟踪快照相对 `8ec5f08` 零差异、无 `data/m4_foundation/`、零 `??`、零残留进程及 `XE1`/`R2`/`XE2` `§A3` 完整性。`E2` 重跑直接建首轮未建的 `XE2`，根目录默认 `pytest` 单进程零失败、零跨包污染、零关闭流异常。 |
| **`S4B-AC-08`** | `V1` | 独立质量门禁 | 锚定 `$s4bCand` 独立重跑 §4.1 第 7、8 条命令、§4.2 环境守卫与 §4.3 全套审计（独立实现或独立复核审计脚本）；复核全部历史与新证据（`XE0`/`XE1`/`R1`/`R2`/`XE2`/`XE3`）及 `E3-B` 纯占位符→SHA 替换边界；逐条裁定 `S4B-AC-01`～`08` `PASS` 且确认 `S4B-AC-09` 前置满足。 |
| **`S4B-AC-09`** | `Z1` | 总结与 `S5` 移交 | `V1` 全 `PASS` 后分别以 `$cr04v13`/`$cr04Reg` 比较 `A`/`P` 并精确回写：`A` 仅改 §四 `AC-01`/`11`（→ `✅ 通过`）与 `AC-12`（→ `🔶 S4-B 审计通过（待 S5）`）三行第 4～6 列；`P` 仅改 §一/§三 `S4-B` 行/§五 `S4-B` 项/§七交接卡；禁碰 `模块4设计进度.md` 与说明书；通过 `H1Z-S4B` 终审并明确 `S5` 沿用 `$cr04v13`。 |
> `S4B-AC-02`～`04` 共用证据规则：`P1-CR-04` 修改两份 M2 测试后，`XE1` 仅供历史只读。`E1-R2` 须按 §4.1 原序全量重跑前 7 条命令，`R2` 为当前有效回归证据。
> **自动化脚本自理声明**：具体自动化审计辅助脚本由各阶段会话自理并置于仓外临时目录，在当阶段附录 `§A4` 登记绝对路径与 `SHA-256`；`V1` 须独立实现或独立逐行复核脚本逻辑后执行。

## 四、 标准校验命令、环境守卫与 Git 审计契约
> 以下全部命令均以仓库根目录 **`Civ5AgentBridge`** 为当前工作目录（PowerShell），禁用交互式 `Read-Host`（锚点统一从 `T` 读取，尚未到达下一阶段登记窗口的当步自检直接由非交互变量赋值）。

### 4.1 回归与联跑标准测试命令（8 条，退出码均须为 0）
```powershell
python tests/run_m2_tests.py                                  # [1] E1: M2 独立回归
python tests/run_m3_tests.py                                  # [2] E1: M3 独立回归
python tests/run_m4p1_tests.py                                # [3] E1: M4-P1 独立回归
python tests/run_m4p2_tests.py                                # [4] E1: M4-P2 独立回归
python tests/run_m4c0_tests.py --strict-all                   # [5] E1: M4-C0 严格全量回归
python tests/run_m4pkg4_tests.py --strict-all                 # [6] E1: M4-Pkg4 严格全量回归
python tests/run_m4pkg1_tests.py --with-regression            # [7] E1 & V1: Pkg1 三阶段真子进程联跑
& .\.venv\Scripts\pytest.exe                                  # [8] E2 & V1: 根目录默认 pytest 全仓单进程
```

### 4.2 环境守卫契约与 UTF-8 / data 清单参考
1. **编码初始化（强制）**：所有 PowerShell 会话与自理脚本开头必须同时设置 `[Console]::OutputEncoding` 与 `$OutputEncoding` 为无 BOM UTF-8（见下框），配合 `$env:PYTHONIOENCODING='utf-8'` 与 `git -c core.quotepath=false`，严防中文路径乱码或转义误判；自理 `.ps1` 脚本须以 `pwsh`（PowerShell 7+）执行，或保存为 UTF-8 with BOM（Windows PowerShell 5.1），避免中文路径乱码。
2. **跑前守卫（`E1`/`E2`/`V1` 每轮测试前）**：① 先在未产生未提交文档前核验 `git -c core.quotepath=false status --porcelain=v1 -uall` 为空、`data/m4_foundation` 不存在、`git -c core.quotepath=false diff --exit-code 8ec5f08 -- data/snapshots/` 为 `0`；② 检查系统 `civ5-mcp` 进程（含 `civ5-mcp(.exe)` 及命令行含 `civ5-mcp` 或 `civ5_agent_console[./\\]mcp_server` 的 `python`/`py`/`uv` 进程）：若跑前已存在外部合法进程，须先确认无冲突后停止并在附录 `§A3` 登记 PID 与原因，确认归零后再采样 `$before = Get-S4BDataMap`。
3. **跑后守卫（含 `try/finally` 异常路径）**：① 跑后立即核验 `civ5-mcp` 相关进程数严格为 `0`（残留即判泄漏失败，禁止静默强杀掩盖）且无 `data/m4_foundation`；② 采样 `$after = Get-S4BDataMap` 计算差集：任何既有文件（含 `data/runtime/` 与已跟踪快照）被删改一律判失败；③ 仅当新增文件确认为本轮生成、来源明确且属未跟踪 `?? data/snapshots/<name>.json` 普通文件（非目录/重解析点）时，允许逐文件受控删除并在 `§A3` 记录路径、字节数、`SHA-256` 与来源证据，删除后复算 `Get-S4BDataMap` 必须与 `$before` **严格零差集**（`data/runtime/` 被 `.gitignore` 忽略而不触发 `??`，其任何增删改均由 `Get-S4BDataMap` 零差集兜底拦截；`E1`/`E3` 须在 `§A3` 注明 `data/runtime/` 为早于 `8ec5f08` 的既有忽略基线（附首次采样数量与时间），非本轮残留）。
4. **跨阶段数量记录**：`data/` 文件总数不写死在契约中，每阶段在 `§A3` 如实记录基线数量；若会话间隙因正常使用导致基线数量较前阶段变化，须先在 `T` §五 登记说明。
```powershell
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$OutputEncoding = [Text.UTF8Encoding]::new($false)
$env:PYTHONIOENCODING = 'utf-8'
function Get-S4BDataMap {
    $map = @{}; $root = (Resolve-Path -LiteralPath '.').Path
    foreach ($f in Get-ChildItem -LiteralPath 'data' -Recurse -Force -File) {
        $rel = $f.FullName.Substring($root.Length + 1).Replace('\', '/')
        $sha = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
        $map[$rel] = "$($f.Length) $sha"
    }
    return $map
}
```

### 4.3 Git 审计断言契约表
> 空提交与组合 diff 为空的合并提交自动放行；各阶段按适用范围执行并在附录 `§A2` 留存命令输出摘要与逐块核验结论。
| 断言项 | 核心单行命令（均在 `Civ5AgentBridge` 根目录执行，统一启用 `git -c core.quotepath=false`） | 刚性期望结果 |
| :--- | :--- | :--- |
| **G-01 锚点拓扑序** | `git -c core.quotepath=false merge-base --is-ancestor <前序锚点> <后继锚点>`（动态锚点从 `T` 读取） | `8ec5f08 → beee221 → da30e4e → 2d1c52d → eb0386f → fe8d791 → f2dd481 → $s4bStart → $e0v12 → $e0Reg → $oldE1 → $halt → $cr04 → $s4bStartV11 → $cr04Req → $cr04v13 → $cr04Reg → $s4bCand → $s4bCandReg → HEAD`（至当阶段）全为 `0` |
| **G-02 `F` 冻结指纹** | 按 §一执行 `rev-parse` 与 `hash-object`，分段核验 `git diff`、`git log --full-history --no-merges` 与组合差异 | `$s4bStart..$s4bStartV11^` 严格锁定 `FrozenBlobOID`；仅 `$s4bStartV11^..$s4bStartV11` 获批升版；`$s4bStartV11..HEAD` 及工作树严格锁定 `FrozenBlobOIDV11`。两代各自零差异、零修改历史 |
| **G-03 Plan、`E0` 与 `CR04` 分段边界** | 按正常路径或 `T` §五 返工锚点分段执行 `git -c core.quotepath=false log --diff-merges=combined --no-renames --format="" --name-only <区间>`（正常路径：① `"f2dd481..$s4bStart"`；② `"$s4bStart..$e0v12^"`；③ `"$e0v12^..$e0v12"`；有 `E0` 返工时改按 `T` §五 的 `$e0First` 与历次旧锚点分段） | **正常路径（无 `E0` 返工）**：① `f2dd481..$s4bStart` `⊆ {T, F}`；② `$s4bStart..$e0v12^` `⊆ {T}`（放行空提交）；③ `$e0v12^..$e0v12` `== {A}`。**获批 `E0` 返工路径（含 `E0` 内部或 `V1` 跨阶段驳回重锁新 `$e0v12`，禁止笼统放宽整个 `$s4bStart..新$e0v12^`）**：按 `T` §五 永久保留的首次 `$e0First` 及历次旧锚点分段审计——① `f2dd481..$s4bStart` `⊆ {T, F}`；② `$s4bStart..$e0First^` `⊆ {T}`；③ `$e0First^..旧锚点` 既有执行各子区间严格按原阶段白名单核验；④ 获批返工重锁区间（`旧锚点..新$e0Reg`，多轮逐轮核验）仅允许本轮获批文件（`旧锚点..新$e0v12^` `⊆ {T}`，新 `$e0v12` 提交本身 `新$e0v12^..新$e0v12` `== {A}`，登记提交区间 `新$e0v12..新$e0Reg` `⊆ {P, T, 本轮获批返工附录}`，仅原 `XE0` 未建时可为 `XE0`）。本轮实链按下列九段及续段逐段核验，空集指无非空路径 |
| **G-03 历史九段** | 同上，`[i]` 依次取 `291f87c`、`33ddd76`、`298260e`、`28b38b2`（见 `T` §五） | ① `f2dd481..$s4bStart ⊆ {T,F}`；② `$s4bStart..291f87c^ ⊆ {T}`；③⑤⑦⑨ 各 `[i]^..[i] == {A}`；④⑥⑧ 各 `[i]..[i+1]^ == ∅` |
| **G-03 续段** | 同上，严格逐段比对 | `$e0v12..$e0Reg == {P,T,XE0}`；`$e0Reg..$oldE1 ⊆ {T,XE1}`；`$oldE1..$halt == ∅`；`$halt..$cr04^ == ∅`；`$cr04^..$cr04 == {GUI,WPF}`；`$cr04..$s4bStartV11^ == ∅`；`$s4bStartV11^..$s4bStartV11 == {F,T}`；`$s4bStartV11..$cr04Req^ == ∅`；`$cr04Req^..$cr04Req == {P}`；`$cr04Req..$cr04v13^ == ∅`；`$cr04v13^..$cr04v13 == {A}`；`$cr04v13..$cr04Reg^ == ∅`；`$cr04Reg^..$cr04Reg == {P,T,R1}` |
| **G-04 专项写白名单** | `git -c core.quotepath=false log --diff-merges=combined --no-renames --format="" --name-only "$s4bStart..HEAD"`（配合 `git diff --name-only`） | 按 `G-03` 仅 `$cr04` 放行 `GUI`/`WPF`，仅 `$s4bStartV11` 放行 `F`。其余非空路径 `⊆ {T, A, P, XE0..XZ1}` ∪ `T` §五 获批精确附录（仅 `R1`、`R2`），仍受阶段白名单约束，禁通配，其他代码/测试/运行器零出现 |
| **G-05 `T` 只读区保护** | 逐提交执行 `git -c core.quotepath=false show "${ref}:docs/M4/game_adapter/M4-Pkg1-S4B任务进度.md"`，统一 LF，比对顶部、A 区（含 `<!-- S4B-FIXED-BEGIN/END -->`）、§一、§四 | `5509244..$s4bStartV11^` 相对 `5509244:T` 逐字零变化；仅 `$s4bStartV11^..$s4bStartV11` 可切换（§四不变）；`$s4bStartV11..HEAD` 及当前工作树相对 `$s4bStartV11:T` 逐字零变化。基线不随返工漂移，`V1`/`Z1` 的 `diff --unified=0` 仅限获准区 |
| **G-06 包内代码零漂移** | `git -c core.quotepath=false diff --exit-code fe8d791 HEAD -- src/civ5_agent_console/orchestrator/game_adapter/ tests/m4/game_adapter/ tests/run_m4pkg1_tests.py docs/M4/game_adapter/M4-Pkg1功能与调用接口说明书.md` | `diff` 退出码 `0`，且同路径 `fe8d791..HEAD` 的 `--full-history --no-merges` 提交集合为空 |
| **G-07 封版路径零侵入** | `git -c core.quotepath=false diff --exit-code 8ec5f08 HEAD -- mod/ src/civ5_agent_console/mcp_server/ src/civ5_agent_console/llm_gateway/ src/civ5_agent_console/orchestrator/foundation/ src/civ5_agent_console/schemas/ src/civ5_agent_console/orchestrator/__init__.py src/civ5_agent_console/orchestrator/ports.py pyproject.toml ":(exclude)src/civ5_agent_console/schemas/orchestrator.py" ":(exclude)src/civ5_agent_console/mcp_server/_mock_v2_diplo.py"` | `diff` 退出码 `0`，且同 pathspec 在 `8ec5f08..HEAD` 的 `git log --full-history --no-merges --format=%H` 输出为空 |
| **G-08 `S2` 再冻结体系** | `git -c core.quotepath=false diff --exit-code beee221 HEAD -- src/civ5_agent_console/schemas/orchestrator.py tests/m4/test_m4c0_orchestrator_schemas.py tests/m4/foundation/test_media_asset_store.py docs/M4/docs/模块4内部接口说明.md docs/M4/docs/模块4设计进度.md` 及 `git -c core.quotepath=false diff --unified=0 8ec5f08 beee221 -- src/civ5_agent_console/schemas/orchestrator.py`（含 `log --full-history --no-merges 8ec5f08..beee221`） | 5 文件 `diff` 退出码 `0` 且 `beee221..HEAD` 无非合并提交；`8ec5f08..beee221` 对 `schemas/orchestrator.py` 的非合并修改提交仅 `{beee221}` 且净差异仅改 `ShortCodeEntryDTO.entity_id`（`beee221^..beee221` 仅含 5 文件+`A`）；`beee221..da30e4e` 6 文件零改动 |
| **G-09 `CR-03` 唯一提交** | `git -c core.quotepath=false log --full-history --no-merges --format=%H 8ec5f08..HEAD -- src/civ5_agent_console/mcp_server/_mock_v2_diplo.py tests/m2/test_m2v2_wpd_diplomacy.py` | 输出集合严格等于 `{eb0386f51931fc4d962b3fa69c21c41da82c8fe3}`；`8ec5f08..eb0386f^` 与 `eb0386f..HEAD` 对两文件 `diff --exit-code` 均为 `0`，`eb0386f` 仅限询价零副作用修复与断言 |
| **G-09b `CR-04` 唯一提交** | 对 `tests/m2/test_m2v2_human_gui_parity_e2e.py` 与 `tests/m2/test_m2v2_wpf_oracle_cli.py` 分别执行 `git -c core.quotepath=false log --full-history --no-merges --format=%H 8ec5f08..HEAD -- <单文件>`，分段查 `diff --exit-code` 与 `log --diff-merges=combined --no-renames --format="" --name-only` | 各集合严格等于 `{$cr04}`（`7d727334fd4c62c0ff0c4a62f02e39d018832f07`）；`8ec5f08..$cr04^` 与 `$cr04..HEAD` 两文件零净差异、零越权组合差异；`$cr04^..$cr04` 全仓修改集合严格等于 `{GUI,WPF}`，逐块仅含 9 处 Oracle CLI 子进程隔离改造与等价断言 |
| **G-10 合并拓扑、`P1-D6` 与 `AC-12.1` 必查** | `git -c core.quotepath=false log --diff-merges=combined --no-renames --format="" --name-only --ancestry-path 8ec5f08..HEAD`、`git -c core.quotepath=false diff --exit-code a6fc638 HEAD -- docs/M4/docs/M4-S1工作计划.md`（及 `a6fc638..HEAD` 同路径 `--no-merges` 与 `--diff-merges=combined --format="" --name-only`）；并执行包级 `AC-12.1` 全周期必查输出留存：`git -c core.quotepath=false log --name-status --format="=== %h %s ===" 8ec5f08..HEAD`、`git -c core.quotepath=false diff --stat 8ec5f08`、`git -c core.quotepath=false status --short --ignored=matching` | `A v1.3` 除获批例外外完整继承 `v1.2` 及原 `v1.1` 全部审计义务：祖先链路径全属 `P1-D6` 白名单 ∪ `$e0` 六文件 ∪ `$cr03` 两文件 ∪ `$cr04` 两单文件（仅 `GUI`/`WPF`，严格受 `G-09b` 约束，禁通配 `tests/m2/`）；双点唯一额外路径 `M4-S1工作计划.md` 源自 `19b9f90^1 == a6fc638`（`8ec5f08` 为 `19b9f90^2` 祖先），相对 `a6fc638` **零净差异、零非合并修改提交（`--no-merges` 为空）、零组合差异路径（`--diff-merges=combined` 为空）**；上述 `AC-12.1` 三条全周期必查输出完整留存且无越界 |
| **G-11 `E0` 升版与登记** | `git -c core.quotepath=false diff --unified=0 $s4bStart $e0v12 -- docs/M4/game_adapter/M4-Pkg1验收要求.md` 及 `diff --unified=0 $s4bStart $e0Reg -- docs/M4/game_adapter/M4-Pkg1任务进度.md`（取当前有效 `$e0v12` / `$e0Reg`） | 始终核验 `$s4bStart..当前有效$e0v12` 对 `A` 的净差异仅限 5 处获批区域（`beee221..$s4bStart` 仅 `S4-A` §四签收），以及 `$s4bStart..当前有效$e0Reg` 对 `P` 仅限 §一基线状态与 §六 `P1-CR-03` 注记；当前有效 `$e0v12..$e0Reg` 仅碰 `{P, T, XE0}`（返工重锁时为本轮获批返工附录，仅原 `XE0` 未建时为 `XE0`）并在该附录 `§A2` 留痕。另以 `diff --unified=0` 逐提交复核 `G-03` 续段：`$cr04Req` 仅 `P` §六申请，`$cr04v13` 仅 `A v1.3` 获批修订并固定 `$cr04Req`，`$cr04Reg` 仅 `P` 获批落地、`T` 登记及 `R1`，证据见 `R1` §A2 |
| **G-12 两代 `A`/`P` 自锁** | 按右列逐段逐文件执行 `git -c core.quotepath=false diff --exit-code <起点> <终点> -- <文件>`、`log --full-history --no-merges` 及组合差异检查，未达下一窗口时查至当步 `HEAD` | `A` 锁 `$e0v12..$cr04v13^`，`P` 锁 `$e0Reg..$cr04Req^` 与 `$cr04Req..$cr04Reg^`。`Z1` 前 `A` 锁 `$cr04v13..HEAD`、`P` 锁 `$cr04Reg..HEAD`。各段零净差异、零修改提交、零组合差异；若有跨阶段 `E0` 返工，须同步按 `T` §五 旧锚点分段核验旧执行区间（`旧$e0v12..旧阶段终点` 对 `A`、`旧$e0Reg..旧阶段终点` 对 `P`）的 `A`/`P` 锁定零改动 |
| **G-13 `E3-B` 与 `V1` 守卫** | `git -c core.quotepath=false diff --word-diff $s4bCand $s4bCandReg` 及 `diff --exit-code $s4bCandReg HEAD -- docs/M4/game_adapter/M4-Pkg1-S4B-附录-E3-基线与封版审计.md`（返工重建候选见 §五.4 由本轮 `R` 附录替代） | `$s4bCand..$s4bCandReg` 非空路径仅 `{T, XE3}` 且 `--word-diff` 仅见 4 处占位符 `<S4B_CAND_SHA_PENDING>` → `$s4bCand` SHA 替换（`T` 静态说明文字不出现该字面量，仅 `E3-A` 写入 4 处）；`XE3` 自 `$s4bCandReg` 起零改动（返工重建候选见 §五.4 由本轮 `R` 附录替代）；`Z1` 前 `$s4bCandReg..HEAD` 非空路径 `⊆ {T, XV1}`（后续重验同理见 §五.4）。`XE0`/`XE1`/`R1`/`R2` 分别自 `$e0Reg`/`$oldE1`/`$cr04Reg`/`E1-R2` 产出提交起永久只读，逐份核验零净差异、零修改历史 |
| **G-14 `H1Z-S4B` 终审** | `git -c core.quotepath=false diff --unified=0 $cr04v13 HEAD -- docs/M4/game_adapter/M4-Pkg1验收要求.md` 及 `diff --unified=0 $cr04Reg HEAD -- docs/M4/game_adapter/M4-Pkg1任务进度.md` | 逐块核验并在 `XZ1` `§A2` 留痕：`A` 相对 `$cr04v13` 严格仅改 §四 `AC-01`/`11`（`✅ 通过`）与 `AC-12`（`🔶 S4-B 审计通过（待 S5）`）三行第 4～6 列；`P` 相对 `$cr04Reg` 仅改 §一/§三 `S4-B` 行/§五 `S4-B` 项/§七交接卡；`git status --porcelain=v1 -uall` 为空。`Z1Post` 复查 `G-13` 候选登记前后边界，`$s4bCandReg..HEAD` 仅允许 `V1` 的 `{T,XV1}` 与 `Z1` 的 `{A,P,T,XZ1}` 分段写入（返工按 §五.4）；`Z1` 与 `S5` 均沿用 `$cr04v13`/`$cr04Reg` 比较 `A`/`P` |

## 五、 异常与受控返工规则
1. **零降标铁律**：任一测试失败、审计越界、缺证或环境残留均立即暂停签收，严禁通过删改 `F` 或放宽判据消除失败。
2. **`E0` 升版返工（含 `E0` 内部及 `V1` 跨阶段驳回重锁）**：若已提交的 `$e0v12` 未通过独立只读复核，或 `V1` 跨阶段驳回涉及重锁新 `$e0v12`，均须重新报用户书面批准并按需登记获批精确返工附录名（原 `XE0` 一经创建即永久只读，禁改旧附录）。重锁时保留旧提交历史，在 `T` §五 永久保留首次升版锚点 `$e0First`、历次旧 `$e0v12` / 旧 `$e0Reg`（及跨阶段返工前的旧阶段终点与失效下游锚点）与审批依据，并更新 `T` 状态总览 B 区为重锁后的新 `$e0v12` 与新 `$e0Reg`（跨阶段返工须按 §五.4 重跑受影响阶段与 `E3` 更新后续锚点）。审计时**禁止笼统放宽整个 `$s4bStart..新$e0v12^` 区间**，必须按 `G-03` 分段审计（① `f2dd481..$s4bStart` `⊆ {T, F}`；② `$s4bStart..$e0First^` `⊆ {T}`；③ `$e0First^..旧锚点` 既有执行区间严格按原阶段白名单核验；④ 获批返工重锁区间至新 `$e0v12` / 新 `$e0Reg` 仅允许本轮获批文件——`旧锚点..新$e0v12^` `⊆ {T}`，新 `$e0v12` 提交本身仅 `{A}`，登记提交仅 `{P, T, 本轮获批返工附录}`（仅原 `XE0` 未建时可为 `XE0`）），同时由 `G-11` / `G-12` 按当前有效锚点（含跨阶段旧区间 `A`/`P` 锁定分段）闭环核验。
3. **`E1`/`E2` 回归失败与代码修复禁令**：未经用户书面批准，严禁修改包内源码、测试、运行器或封版上游；若获批修复代码/测试导致偏离 `fe8d791` 或 `$s4bStart` 文档白名单，必须由用户书面明确新豁免边界并另行升版冻结规则后方可继续。
4. **`V1` 驳回、受影响阶段返工与候选重建**：`V1` 发现受审问题即判 `REJECT`；按授权返工后（若涉及重锁 `$e0v12` 须同步执行 §五.2 分段审计）须重新执行受影响阶段与 `E3` 双提交，在 `T` §五 登记失效旧锚点、新 `$s4bCand` / `$s4bCandReg` 及获批返工附录**精确文件名** `M4-Pkg1-S4B-附录-R<轮次>-<主题>.md`（禁通配符盲放）。**统一附录替代规则**：任意受影响阶段（含 `E0`、`E1`、`E2`、`E3`、`V1`）获批返工重跑时，均以获批并登记于 `T` §五 精确文件名的对应本轮 `R` 附录替代该阶段已封存的原附录（`XE0`/`XE1`/`XE2`/`XE3`/`XV1`；仅对应原附录尚未创建时可建原附录），同步适用于该阶段写白名单（含 `T` §二 各阶段写白名单及 `E3-A`/`E3-B`）、证据引用、候选重建 `F` §4.3 `G-13` 核验（路径、4 处占位符替换与零改动检查）及后续 `V1` 重验；所有已封存原附录与失效候选证据永久只读，保持 `F` 不变并由 `V1` 重验。
5. **环境异常拦截**：`data/` 既有文件增删改、来源不明未跟踪文件或跑后残留 `civ5-mcp` 进程一律判失败并在 `§A3` 与 `T` §五 留痕，严禁静默清理。
6. **`P1-CR-04` 获批过渡段**：2026-12-26 用户书面批准方案 A。仅 `$cr04` 按 `G-09b` 隔离两份测试，仅 `CR04-Plan` 切换 `F v1.1`/`T`，再依次完成申请、`A v1.3` 升版及登记。`XE0`/`XE1` 永久封存；`CR04-B` 以 `R1`（`M4-Pkg1-S4B-附录-R1-CR04升版与修复.md`）承接本次修复与升版证据，保留 `XE0` 的历史效力；`E1-R2` 以 `R2`（`M4-Pkg1-S4B-附录-R2-E1重跑回归.md`）替代 `XE1` 作为现行回归证据。`R1`/`R2` 封存后永久只读，`E2` 重跑直接建 `XE2`。本次授权不延伸至其他返工。

## 六、 受控修订审批记录表
| 版本 | 日期 | 变更摘要 | 审批与冻结依据 |
| :---: | :---: | :--- | :--- |
| `v1.0` | `2026-12-26` | `M4-Pkg1-S4B` 专项验收要求候选冻结稿（纳入 2026-12-25 已获书面裁定的 `P1-CR-03` 升版 `v1.2` 口径与 `19b9f90`/`a6fc638` 历史事实审计口径澄清；不自填提交 SHA 与本文件 Blob OID，统一由 `T` 登记） | 候选冻结稿（待双路异构验收 `PASS` 及用户确认后正式冻结；锚点 `$s4bStart` / `FrozenBlobOID` 见 `T` 状态总览） |
| `v1.1` | `2026-12-26` | `P1-CR-04` 方案 A，限定两份 M2 测试唯一修复、双代冻结与自锁、回归重跑及证据替代 | 用户书面批准受控升版，`CR04-Plan` 正式冻结，提交与指纹仅由 `T` 登记 |

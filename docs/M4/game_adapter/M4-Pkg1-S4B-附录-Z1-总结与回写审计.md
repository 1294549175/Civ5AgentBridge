# M4-Pkg1-S4B 附录 XZ1 — 总结与回写审计

| 字段 | 记录 |
| :--- | :--- |
| 所属阶段 / 日期 | Z1 / 2026-12-27 |
| 起始 HEAD | `4723db4bf3de7426129c505fd8b652ba954b19d9`（`ai/s4b-z1-20261227`） |
| 产出或核验目标 SHA | `V1=06b5afe / main=8c1034e / A基线=$cr04v13=38988e8 / P基线=$cr04Reg=1c3052f` |
| 关联专项条款 | S4B-AC-01～08 汇总，S4B-AC-09 主责，包级 AC-01、AC-11、AC-12 |
| 阶段结论摘要 | H1Z-S4B 静态自检通过。AC-01、AC-11 通过，AC-12 仅审计通过。S4B-AC-09 待独立终审签结后移交 S5。 |

## §A1 执行命令、退出码与耗时汇总表

在仓库根执行。`$Z1` 指 §A4 中 audit.py 所在目录。仅提取纯审计段用于提交后验证，未执行 A §三的八条业务命令。

| 命令 | 退出码 | 耗时 | 核验内容 |
| :--- | ---: | ---: | :--- |
| `python -X utf8 "$Z1\audit.py"` | 0 | 11.568 s | G-05、G-14、逐提交对象、封存指纹、环境与 `git diff --check`，完整差异见 audit.log |

清单生成后以 `python -X utf8 "$Z1\audit.py" check` 复算四文件编码与 §A4；结果输出到终端，避免日志自引用。提交后在干净工作树执行 A §三 `Z1Post`，证据单存 `Z1\postcommit\`，不追改本附录。

## §A2 关键计数、审计判据与差异核验明细

### G-14（H1Z-S4B）逐块核验

执行 `git -c core.quotepath=false diff --unified=0 38988e8 -- docs/M4/game_adapter/M4-Pkg1验收要求.md` 与 `git -c core.quotepath=false diff --unified=0 1c3052f -- docs/M4/game_adapter/M4-Pkg1任务进度.md`。按 Git 原始块坐标复核，另逐行比对基线及保留列。

| 文件与块 | 核验结果 |
| :--- | :--- |
| A `@@ -607 +607 @@` | §四 AC-01 仅第 4～6 列，✅ 通过，补静态 9/9、零急切加载、零漂移与签收日期。 |
| A `@@ -617,2 +617,2 @@` | AC-11、AC-12 各仅第 4～6 列，分别为 ✅ 通过、🔶 S4-B 审计通过（待 S5），附实测来源与日期。三行前 3 列及全文其余行一致，含 §三 360 行脚本。 |
| P `@@ -27,4 +27,4 @@` | §一仅总体进度、当前阶段、下一动作、最近实测的值列。前四行与验收基线状态不变。 |
| P `@@ -68 +68 @@` | §三仅 S4-B 第 6～8 列，更新完成状态、评审摘要及日期。 |
| P `@@ -244 +244 @@` | §五仅勾选 S4-B 并补包级签收状态。 |
| P `@@ -375,0 +376,7 @@` | §七仅末尾追加 Session 5，保留历史交接卡。§二、§四、§六零差异。 |

**CR04A-P2-NOTE**　以起始 HEAD 作为本次单提交的 `HEAD^`。逐提交比对 `git ls-tree` 对象及 `git log --full-history --no-merges`，`$cr04v13..HEAD^` 的 23 个提交对 A 零修改，`$cr04Reg..HEAD^` 的 21 个提交对 P 零修改。自升版起 P 仅 `1c3052f` 登记。至 `HEAD^`（含）XZ1 无文件、无历史。提交后应仅有 Z1 一次修改 A、P 并新建 XZ1。

**CR04-B P2-1**　P §六 P1-CR-04 第 3 列“待 `CR04-A` 升版 `v1.3`”为申请时历史措辞，已于 `38988e8` 落地。仅在 §七附注，保留 §六原文。

**G-05**　`fb28f2d` 后 27 个提交及工作树 T 的顶部、A 区、§一、§四与冻结稿逐字一致。对照 `8c1034e`，仅 C 区 47～49、§二 75～76 状态与附录、§三 83～91 签结及末行证据、§六 144～148 追加卡变化。B 区 8 行、V1 判定列及既有卡片不变，全文 148 行。F 的 Git Blob 为 `1f668befb84e4d6143e1ab7a4372a7f35ec2115b`。

### 全阶段锚点与证据

| 阶段 | 锚点 | 核验结论 |
| :--- | :--- | :--- |
| 包级与 S4-A | `8ec5f08`、`beee221`、`da30e4e`、`2d1c52d`、`fe8d791`、`f2dd481` | 封版、再冻结、S2 签收、CR-02 特批、包内零漂移与 S4-A 完工。 |
| Plan / E0 | `5509244`、`28b38b2`、`2fb7092` | XE0 落实 CR-03 唯一提交 `eb0386f` 与 `a6fc638` / `19b9f90` 拓扑澄清。 |
| E1 / 首轮 E2 / CR04 | `b6a291e`、`f3e0009`、`7d72733` | XE1 封存。首轮 E2 熔断，R1 记录两份 M2 测试 9 处 CLI 隔离的唯一修复。 |
| CR04-Plan / Req / A / B | `fb28f2d`、`14ed649`、`38988e8`、`1c3052f` | F v1.1 冻结、登记申请、A v1.3 自锁、P 登记。 |
| E1-R2 / E2 | `cedbf5e`、`98d7903` | R2 六套独跑 699，静态 9/9，联跑 3814+699。XE2 根默认 pytest 84 文件 4513 passed，零警告、零污染。 |
| E3-A / B | `7ddc242`、`a46e8f8` | XE3 专项白名单及包级双层审计通过。封版排除 schemas/orchestrator.py 与 mcp_server/_mock_v2_diplo.py 后净差异与非合并修改历史均为空，两例外单审。 |
| V1 / 交叉复核 / 合并 | `06b5afe`、`43973ab`、`8c1034e` | XV1 独立重跑 [7]、[8] 全绿，G-01～G-13 通过，AC-01～08 PASS，AC-09 前置满足。 |
| Z1 | 起始 `4723db4` | 仅 A、P、T、XZ1。说明书和上位台账留待 S5。 |

**S5 沿用 `$cr04v13 = 38988e80aa87dcfcff6fd4d0a4c3d01d2e0da995` 为 A 比较基线**，P 沿用 `$cr04Reg = 1c3052f0d1639ae4ac693579cddbfae892b6e81b`。交付说明书并完成跨模型复审、上位进度及包级台账回写后终签 AC-12。

## §A3 环境洁净度核验

静态递归比对 `data/` 与 V1 `08-pytest/final.json`，263 项相对路径、字节数与 SHA-256 全同，增删改均为 0。`git diff --exit-code 8ec5f08 -- data/snapshots/` 返回 0，无 `data/m4_foundation`。CIM 核查直接进程及 python、py、uv 命令行，`civ5-mcp` 为 0。未清理或写入数据。

## §A4 仓外原始日志与自理脚本路径及 SHA-256 清单

Z1 提交前 2 项，另补录 V1 提交后全部 9 项，保留至 S5 结项。XV1 保持封存。

| 绝对路径 | 字节数 | SHA-256 |
| :--- | ---: | :--- |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\Z1\audit.log` | 19365 | `490AF28C1D142A8CF00F4092AC36453F0643BC1C48F36054B6E5F0E898B5F3C9` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\Z1\audit.py` | 4949 | `A75F3170790611262B45887D344DE38C37B8E86089A87247E29098D56DC93996` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\postcommit\powershell-repo.console.log` | 273 | `3616860BE650DBDEAE18A82E43D3465A182792EC1AA62EB9851043561A17967B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\postcommit\powershell-repo.log` | 207748 | `040D994B09272B54CADB89834D2A5AE1C1BA62E460C72CB3F43A8D250BD0BC10` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\postcommit\powershell-workspace.console.log` | 241 | `E6CE0455ECDBFC7CE39C2119B6BBB57E1BB000DD08D3EA97A6E9761616714681` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\postcommit\powershell-workspace.log` | 207748 | `040D994B09272B54CADB89834D2A5AE1C1BA62E460C72CB3F43A8D250BD0BC10` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\postcommit\pwsh-repo.console.log` | 264 | `DB349009BC2EE045816ADF9C5FB70E3C45AA5E21454AFCA5A99020A2E9EA3360` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\postcommit\pwsh-repo.log` | 207748 | `040D994B09272B54CADB89834D2A5AE1C1BA62E460C72CB3F43A8D250BD0BC10` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\postcommit\pwsh-workspace.console.log` | 232 | `4DD98FBCFB3BDA33278B82971948BC22016158849405DD94AFBBE8CA70E4E2DF` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\postcommit\pwsh-workspace.log` | 207748 | `040D994B09272B54CADB89834D2A5AE1C1BA62E460C72CB3F43A8D250BD0BC10` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\postcommit\results.log` | 1273 | `3E649CDC7B2742E7B933F1AFA230675DAC5B438A301DB00BD4AC9E79DA4C01EB` |

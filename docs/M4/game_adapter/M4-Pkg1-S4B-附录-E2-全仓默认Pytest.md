# M4-Pkg1-S4B 附录 XE2 — 全仓默认 pytest

| 字段 | 记录 |
| :--- | :--- |
| 所属阶段 / 日期 | `E2` 重跑 / 2026-12-27（UTC+08:00） |
| 起始 HEAD | `ffcb35be59fbb6b48f4c0ef108fb29d445314d32`（`ffcb35b`） |
| 产出或核验目标 SHA | 受测基线 `main=e26c638c2bbaaf8e6d2604e94649f35bdd313471`，与起始 HEAD 同树 |
| 关联专项条款 | `S4B-AC-05`、`S4B-AC-07`（实跑守卫） |
| 阶段结论摘要 | 🔶 自测通过，待独立异构复核。单进程 4513 项全部通过，零关闭流异常，核销后环境零差异。 |

## §A1 执行命令、退出码与耗时汇总表

在 `C:\Users\Chen\Documents\My Games\Sid Meier's Civilization 5\Civ5AgentBridge` 按 `F v1.1` §4.1 [8] 执行。PowerShell 双输出编码均为 UTF-8 无 BOM，`PYTHONIOENCODING=utf-8`、`PYTHONUNBUFFERED=1`，未设置 `PYTEST_ADDOPTS`。虚拟环境 Python 3.14.6、pytest 9.2.0。起止时间取本机时区，墙钟耗时不含守卫。

| 命令 | 开始 | 结束 | 墙钟秒 | pytest 秒 | 原生退出码 |
| :--- | :--- | :--- | ---: | ---: | ---: |
| `& .\.venv\Scripts\pytest.exe` | `2026-12-27T10:29:23.9086003+08:00` | `2026-12-27T10:36:49.9838171+08:00` | 446.0752168 | 442.42 | 0 |

## §A2 关键计数、审计判据与差异核验明细

首轮 `E2`（`f3e0009`）和本轮均收集 4513 项。复查 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2\08-pytest` 与本轮 `08-pytest` 下的 stdout、stderr，按原始字节分别统计两类异常，两列计数不相加。

| 默认 pytest | 通过 | 失败 | `Logging error` | `I/O operation on closed file` |
| :--- | ---: | ---: | ---: | ---: |
| 首轮 | 4495 | 18 | 222 | 222 |
| `P1-CR-04` 修复后 | 4513 | 0 | 0 | 0 |

首轮 18 项失败分布在 `test_layer2_t1_public_read_invoke.py`（首轮失败 3 项，本轮 102 项全过）、`test_layer2_t1_public_write_confirmation.py`（首轮失败 12 项，本轮 44 项全过）、`test_layer2_t2_fault_rebuild.py`（首轮失败 3 项，本轮 9 项全过）。

本轮使用 `pyproject.toml` 默认 testpaths，单个 pytest 会话统一收集 `tests/m2`、`tests/m3`、`tests/m4`。84 个文件的进度标记全部为通过点，收集数与通过数相等，0 failed、0 error、0 skipped、0 warning，stderr 为 0 字节。按文件对照 [R2](M4-Pkg1-S4B-附录-R2-E1重跑回归.md) 的 [7] 联跑节点及 [1]～[6] 独立节点，逐文件计数一致，本轮未复现跨包污染。

| 直接父目录（子目录另列） | 文件数 | E2 通过 | E1-R2 通过 | R2 对照 |
| :--- | ---: | ---: | ---: | :--- |
| `tests/m2` | 14 | 219 | 219 | [1] |
| `tests/m3` | 5 | 93 | 93 | [2] |
| `tests/m4` | 10 | 180 | 180 | [3]～[5]，21 + 56 + 103 |
| `tests/m4/foundation` | 4 | 207 | 207 | [6] |
| `tests/m4/game_adapter` | 51 | 3814 | 3814 | [7] 阶段 2 |
| 合计 | 84 | 4513 | 4513 | 上游 699 + Pkg1 3814 |

- `F` 在 `fb28f2d` 的 Blob 与按路径归一化的工作树指纹均为 `1f668befb84e4d6143e1ab7a4372a7f35ec2115b`。`G-06` 相对 `fe8d791` 的源码、适配器测试、运行器、说明书零漂移。`G-12` 两代 A/P 各锁定区间净差、非合并修改、组合差异均为空。
- `G-09b` 两份 M2 测试各自唯一修改为 `7d72733`，GUI、WPF 分别隔离 2、7 处 CLI 调用，前后锁定段均零漂移。`1c3052f..cedbf5e` 仅涉及 T、R2，R2 自 `cedbf5e` 至起始 HEAD 无修改提交。

## §A3 环境洁净度核验

1. 跑前 `git status --porcelain=v1 -uall` 为空，已跟踪快照相对 `8ec5f08` 差异为零。`2026-12-27T10:29:23.9002789+08:00` 递归采样 263 文件，其中 `data/runtime/` 246 个既有忽略文件最新修改于 `2026-12-08T14:14:07.9916107+08:00`，早于 `8ec5f08`。跑前、结束后及核销后 CIM 检查均为 0 个 civ5-mcp 相关进程，均无 `data/m4_foundation`。
2. `finally` 在核销前保存 `after.json`（264 文件）。逐路径、字节及 SHA-256 对照，原有文件无删改，唯一新增与 Git 唯一 `??` 路径均为 `data/snapshots/turn45_C_Users_Chen_AppData_Local_Temp_pytest-of-Chen_p_20261227_022950.json`。
3. 该普通文件及父目录均无重解析点。文件 33114 字节，SHA-256 `CA5207A472E1F445FE47C9720109EF9F94935B0B864D2744FC0C95D7D3A0D189`，创建 `2026-12-27T10:29:50.0095848+08:00`，末写 `2026-12-27T10:29:50.0095848+08:00`，均在命令窗口内。
4. `wpe.json` 留存 JSON 来源字段 `MOCK`、`DEFAULT_TURN45_NORTH_RIVER_AMBUSH`、回合 45、记录时间 `2026-12-27T02:29:50Z` 和标签 `C:\Users\Chen\AppData\Local\Temp\pytest-of-Chen\pytest-1101\test_wpe_mock_fog_of_war_state0\wpe_roundtrip.json`。stdout 中 `tests/m2/test_m2v2_wpe_world_systems.py` 五点全过，临时目录为本轮创建。
5. 全绿后复核唯一未跟踪路径、属性、时间及指纹，以 `Remove-Item -LiteralPath` 仅核销该文件。`final.json` 与 `before.json` 均为 263 文件，SHA-256 同为 `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A`，零差集。快照 diff 退出 0，Git 状态恢复为空。

## §A4 仓外原始日志与自理脚本路径及 SHA-256 清单

前 20 项为 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun` 提交前全部产物，末 5 项补录 `E1-R2-retry\postcommit`（P2-2），保留已封存 R2 原文。本轮提交后四组纯审计与汇总另存 `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\postcommit`，留待后续阶段补录。仓外证据保留至 S5 结项。

| 绝对路径 | 字节 | SHA-256 |
| :--- | ---: | :--- |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\08-pytest\after.json` | 47592 | `AFA9035FB617A21BF36390B950ADCE5E11261B51DF9A3CAD074867AF90B206D9` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\08-pytest\counts.json` | 4803 | `1C4DDB889B7EB7879E8016A9AE7E925AE75C9BF038FD0FF239AA748A22034389` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\08-pytest\counts.log` | 277 | `C80292BBE822382DAE499A903B4B784F6E84459A7B22BDC1453B99B5349163BE` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\08-pytest\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\08-pytest\guard.log` | 1575 | `D4069E8EF1F42EE7F13A49353F64C934BCF4A6AB84F2D0B4A439D023C1CB7524` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\08-pytest\run.json` | 282 | `10CBFF4482FEC4298A7B9492F367136FFBEE8A19C13E4E3E296C44D3C0C831C8` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\08-pytest\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\08-pytest\stdout.log` | 13222 | `95D9D437D09A6F707BC56E143FF26DF493CA71852EF999EBA9F61CFB926A2391` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\08-pytest\wpe.json` | 970 | `1091E3BFC919C49612952991C891197DCCCC080E4AF540D7D8DFAFEA94580608` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\preflight\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\preflight\gates.log` | 1253 | `E10B14C46C2CC52983FB32F6C486C81CC7C8C2361CF08065F0CAC30503146A6B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\preflight\guard.log` | 1071 | `8B148C3BD34119E9D4B5A40BB0EF9A409A62851917E25D79A0621602E308CBB9` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\preflight\version.log` | 29 | `698FEC655E642B0CDEA69ABFF8A2D0BD24D2E8CD1C44FE91E0B728C70AA67E41` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\scripts\audit.ps1` | 1041 | `580AF49EE419CDAA8878C03B42591F59B26F397E9DBE8228032D5ED94637CEE1` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\scripts\count.py` | 1593 | `16E8F9BD1B46EA5F5D6265BA72E18A433C0A7EDB0832C0F201A75B51AC7C6AED` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\scripts\gates.py` | 2561 | `94F28C575D16CB8661E75D081471C1F174FA1A62846086DB4CCC1434A00DDF2B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\scripts\post.py` | 1692 | `A9A80AA3B8EA9678F11A32608D103ECD96C30DCB325983206D9C0D71A017B56F` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\scripts\report.py` | 12148 | `7F5B2294CDE21E3A8DBFBCE98C435A7CB80A46C9FB8AFB14D8F5C27AA48B7398` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\scripts\run.ps1` | 6100 | `5D28B051DEB71E99708ADC77BA6D5F69C21EF813D412B37EC5B3FBC72F1E20DB` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\scripts\verify.py` | 3413 | `24C14573F569206434193376980C471492C6962928F0DC6FE21274D20C48C176` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\postcommit\powershell-repo.log` | 198952 | `6E308415A4BAABC1A615F76BF7ECF9CC4F43EC11FD374B1253533A2203B422A5` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\postcommit\powershell-workspace.log` | 198952 | `6E308415A4BAABC1A615F76BF7ECF9CC4F43EC11FD374B1253533A2203B422A5` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\postcommit\pwsh-repo.log` | 198952 | `6E308415A4BAABC1A615F76BF7ECF9CC4F43EC11FD374B1253533A2203B422A5` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\postcommit\pwsh-workspace.log` | 198952 | `6E308415A4BAABC1A615F76BF7ECF9CC4F43EC11FD374B1253533A2203B422A5` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\postcommit\results.log` | 1289 | `860B7108161099E87D534BE10A1DAF4A6036335CB41C62F547CBD0821E87D753` |

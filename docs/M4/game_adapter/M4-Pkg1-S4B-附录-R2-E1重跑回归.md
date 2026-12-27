# M4-Pkg1-S4B 附录 R2 — E1 重跑回归

| 字段 | 记录 |
| :--- | :--- |
| 所属阶段 / 日期 | `E1-R2` / 2026-12-27（UTC+08:00，沿用 2026-12-26 任务批次） |
| 起始 HEAD | `07e9d0a58f43ff8d6454252ef09ba9e2132c9663` |
| 产出或核验目标 SHA | 受测基线 `main=89ce1d585b89b96e0a5e69ec80d527e07f5fd7a8`，与起始 HEAD 同树。`$cr04Reg=1c3052f0d1639ae4ac693579cddbfae892b6e81b` |
| 关联专项条款 | `S4B-AC-02`、`03`、`04`、`07`（本阶段实跑守卫） |
| 阶段结论摘要 | 自测通过，待独立异构复核。按 `P1-CR-04` 重跑前七条，R2 为当前有效证据，[XE1](M4-Pkg1-S4B-附录-E1-上游回归与联跑.md) 封存供历史对照。 |

## §A1 执行命令、退出码与耗时汇总表

在 `Civ5AgentBridge` 根目录按 `F v1.1` §4.1 串行执行。耗时取 `run.json` 的命令起止差，不含守卫。第 8 条留给 `E2`。

| 序号 | 命令 | 退出码 | 秒 | pytest 通过项 | §A4 子目录 |
| :--- | :--- | ---: | ---: | ---: | :--- |
| [1] | `python tests/run_m2_tests.py` | 0 | 81.145 | 219 | `01-m2` |
| [2] | `python tests/run_m3_tests.py` | 0 | 65.347 | 93 | `02-m3` |
| [3] | `python tests/run_m4p1_tests.py` | 0 | 11.071 | 21 | `03-m4p1` |
| [4] | `python tests/run_m4p2_tests.py` | 0 | 23.214 | 56 | `04-m4p2` |
| [5] | `python tests/run_m4c0_tests.py --strict-all` | 0 | 8.687 | 103 | `05-m4c0` |
| [6] | `python tests/run_m4pkg4_tests.py --strict-all` | 0 | 12.678 | 207 | `06-pkg4` |
| [7] | `python tests/run_m4pkg1_tests.py --with-regression` | 0 | 511.023 | 3814 + 上游 699 | `07-pkg1` |

## §A2 关键计数、审计判据与差异核验明细

- `S4B-AC-03`。M2 各会话 18+40+25+44+38+54，M3 为 15+37+14+12+15，另四套依次 21、56、103、207。独立运行共 699 项。七轮 stderr 均为 0 字节，pytest 零失败、零跳过、零警告。M3 可选实机冒烟、部分脚本的可选嵌套回归按标准参数默认关闭。
- `S4B-AC-02`。`[7]` 阶段 1 通过 9/9。无 `tests/m4/fakes/`，32 个源码文件的 AST 12 项全过，覆盖禁导、层间单向依赖和 100% 中文 docstring。三个核心包普通及优化模式共六次检查、适配器干净子进程导入均零命中。
- `S4B-AC-04`。`preflight/python.log` 记录外部 `C:\Python314\python.exe`（3.14.6），`sys.prefix=sys.base_prefix=C:\Python314`，未预置 `M4PKG1_RUNNER_REEXEC`。`[7]` 使用默认 python，运行器第 1629–1652 行自举，`07-pkg1/process.json` 实测父进程 20792 启动虚拟环境子进程 26472，`07-pkg1/stdout.log` 入口及 pytest 平台行均显示仓库 `.venv\Scripts\python.exe`。阶段 2 收集 51 文件，按 PASSED 节点复核 51 个不同文件，3814 passed，零警告，exit=0（352.84 秒）。
- 阶段 3 用时 145.59 秒。运行器第 1590–1603 行用 `subprocess.run` 启动并读取退出码，日志六对启动与返回记录依次为 M2、M3、M4-P1、M4-P2、M4-C0、M4-Pkg4，逐套 exit=0，15 个 pytest 会话计数逐一与独立回归相同。`07-pkg1/children.jsonl` 按启动顺序记录六个直接子进程 PID（26360、9164、19752、26664、12120、27460），末两套均带 `--strict-all`。
- `preflight/guard.log` 中 `F` 的 `fb28f2d` blob 与工作树按路径归一化指纹均为 `1f668befb84e4d6143e1ab7a4372a7f35ec2115b`。`G-06` 的适配器源码、测试、运行器和说明书相对 `fe8d791` 以及 `G-12` 的 `A` 相对 `38988e8`、`P` 相对 `1c3052f`，均无净差异、非合并修改或组合差异。`G-09b` 的 GUI、WPF 两文件自 `8ec5f08` 起各自唯一非合并修改为 `7d727334fd4c62c0ff0c4a62f02e39d018832f07`，修复前后分段净差均为零。
- `preflight/gates-utf8.log` 复核 `G-02`、`G-05` 两代冻结区、`G-06`、`G-09b` 和 `G-12` 各锁定区间。首份 `gates.log` 中文路径显示异常，已用 UTF-8 重跑纯审计。`7d72733` 仅改 GUI、WPF 两文件，分别隔离 2、7 处 CLI 调用，保留退出码及输出断言。

## §A3 环境洁净度核验

前次联跑因主机重启中断（启动时间 2026-12-27 10:01:46，UTC+08:00）。原日志止于阶段 3 的 M2 最后一组 54 项通过，未记录 M2 返回码，未计入本轮结果。`halt-cleanup/` 留存的 264 文件清单与原 `interrupted.json` 一致。唯一未跟踪普通文件 `data/snapshots/turn45_C_Users_Chen_AppData_Local_Temp_pytest-of-Chen_p_20261226_160951.json`（33114 字节，SHA-256 `4CFA712DDA61AC4F77B1D45CD493D088B343971FE93A5D828539F7360688DE9B`）非重解析点，写入时间 00:09:51 位于 M2 启动后，内容为 `MOCK` 第 45 回合，标签 `wpe_roundtrip.json`，原日志对应 WPE roundtrip 用例通过，核销前后 MCP 进程为 0 且无 `data/m4_foundation`。核对证据后按字面路径删除，复算与原 `preflight/baseline.json` 严格零差集，工作树洁净，MCP 进程为 0。

本轮从 [1] 重新执行，首次基线采样 `2026-12-27T10:08:34.9874233+08:00` 共 263 文件。`data/runtime/` 的 246 个忽略文件为早于 `8ec5f08` 的既有基线，最新修改为 2026-12-08 14:14:07 +08:00，基线提交于 2026-12-12 19:03:26 +08:00。七轮均在跑前和 finally 中以 CIM 核对进程，`data/m4_foundation` 始终不存在。每轮跑前及核销后 `git status --porcelain=v1 -uall` 为空，快照相对 `8ec5f08` 差异检查退出码为 0。

| 序号 | 本地时间（12 月 27 日） | data 跑前 → 跑后 → 复算 | 既有删改 | 核销 | MCP 前 → 后 |
| :--- | :--- | :--- | ---: | ---: | :--- |
| [1] | 10:08:35–10:09:56 | 263 → 264 → 263 | 0 | 1 | 0 → 0 |
| [2] | 10:09:57–10:11:02 | 263 → 263 → 263 | 0 | 0 | 0 → 0 |
| [3] | 10:11:03–10:11:14 | 263 → 263 → 263 | 0 | 0 | 0 → 0 |
| [4] | 10:11:14–10:11:38 | 263 → 263 → 263 | 0 | 0 | 0 → 0 |
| [5] | 10:11:38–10:11:47 | 263 → 263 → 263 | 0 | 0 | 0 → 0 |
| [6] | 10:11:47–10:12:00 | 263 → 263 → 263 | 0 | 0 | 0 → 0 |
| [7] | 10:12:01–10:20:32 | 263 → 264 → 263 | 0 | 1 | 0 → 0 |

仅下列普通文件为本轮测试新增，Git 状态逐项为 `??`。`guard.log` 记录非重解析点属性、轮内写入时间、`MOCK`、第 45 回合、`wpe_roundtrip.json` 标签及 `test_m2v2_wpe_world_systems.py::test_wpe_mock_fog_of_war_state_machine_and_snapshot_roundtrip PASSED`。逐文件复核长度和哈希后精确删除。每轮 `before.json`、`final.json` 与首采清单按相对路径、字节和 SHA-256 比对，差集均为空。

| 序号 | 核销路径 | 字节 | SHA-256 |
| :--- | :--- | ---: | :--- |
| [1] | `data/snapshots/turn45_C_Users_Chen_AppData_Local_Temp_pytest-of-Chen_p_20261227_020937.json` | 33114 | `7BE9A47F33B492D16E1903395F26562A34F552152DD9AFA8A178342FFADF5C9B` |
| [7] | `data/snapshots/turn45_C_Users_Chen_AppData_Local_Temp_pytest-of-Chen_p_20261227_021921.json` | 33114 | `AE930A3B4CE5E083A1F62BC6BD6969667CEA93D1C7CC57EF76AEACADABDA451C` |

## §A4 仓外原始日志与自理脚本路径及 SHA-256 清单

共 76 个文件，保留至 S5 结项。先列 `E1-R2-retry` 提交前全部文件、原 `E1-R2\07-pkg1` 的两份中断记录，再补录 `CR04-B\postcommit` 七份文件，仅补录索引，已封存的 [R1](M4-Pkg1-S4B-附录-R1-CR04升版与修复.md) 保持不变。`E1-R2-retry\postcommit` 在本次提交后生成，留待后续补录。

| 绝对路径 | 字节 | SHA-256 |
| :--- | ---: | :--- |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\01-m2\after.json` | 47592 | `1C80B7A182A2D5C6B3480FDB12AB938AE01E87E67714B3D24125E1AE557784B0` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\01-m2\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\01-m2\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\01-m2\guard.log` | 1853 | `35BE462ECCFF66D5FC2D0C72409E0AB69B9A4D23D5C23CBFDD9926A2609DE5F3` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\01-m2\run.json` | 183 | `7C80F419A5D790FE40B9743931866ECED571D3A1B6C607F04596E4FC6C6D5E2C` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\01-m2\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\01-m2\stdout.log` | 35290 | `B64B60327161E7DFC3BC39CA752C5921BAB2AEB848EA7F77163BB7D2058B0364` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\02-m3\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\02-m3\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\02-m3\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\02-m3\guard.log` | 621 | `633E1B61869B0DF17BA504FD81DC710090DCE9A5538708D41C74F2DD691C8758` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\02-m3\run.json` | 183 | `CC6BF732C4468D6B7B2B711030D3E050EDC13510F58798E488C291341D196426` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\02-m3\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\02-m3\stdout.log` | 18905 | `3554A7ECD9F4966C23F287CE1CED21AF5143857254F898C8538C73B8233F391E` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\03-m4p1\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\03-m4p1\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\03-m4p1\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\03-m4p1\guard.log` | 621 | `BE0094C4CE137D2177F0C4354446F5EAC31652CA06C735DEF78CF53735290AF4` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\03-m4p1\run.json` | 184 | `26915EE9C4E648AC11630923D370BF497788ED4845F120BE5299BA1FE07A471F` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\03-m4p1\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\03-m4p1\stdout.log` | 3116 | `9C678C05989B497DE3F98EF69FD6E14EE5D1AD6D3282339B87D22758044F6E0D` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\04-m4p2\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\04-m4p2\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\04-m4p2\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\04-m4p2\guard.log` | 621 | `0ACEA211078A20149962FBFB053EEDD590FFC46D966E6D0AB0C6D5B02930C855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\04-m4p2\run.json` | 185 | `6C4D5A23FD8A32FE889F750F20D4D735319935EDF879CCAF323F7B699DE66D8F` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\04-m4p2\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\04-m4p2\stdout.log` | 9857 | `6E00A611BB9BEE6744388C3E5D0FEC59D147A8A0DAAC84CD8B0DFD8DF7D58B86` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\05-m4c0\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\05-m4c0\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\05-m4c0\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\05-m4c0\guard.log` | 621 | `38F2B0207D8B6E60DD246767A42AA719EDC7FEA93ABE1B1084E1645BD7D5D14B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\05-m4c0\run.json` | 197 | `186F4E767215FA4EF3800E0D6E34F3EA7510891CFDE6D476B895F122E3F6E93A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\05-m4c0\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\05-m4c0\stdout.log` | 14768 | `2F1A820ED4D2D3D10AD698109D8400D8F06C6E49BD8D91E87F344E56F8158F7C` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\06-pkg4\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\06-pkg4\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\06-pkg4\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\06-pkg4\guard.log` | 621 | `200D4B8BEBD34F84427366D1B619B8DE5E69E8F86535D2AB656C602ECEFA7B5E` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\06-pkg4\run.json` | 200 | `DC19E4EA5420B783BD2A4F623B2AC140BBDBF89C0603D0AF4507E0A03F8F45FA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\06-pkg4\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\06-pkg4\stdout.log` | 34943 | `0136FC1FEC942F6E2BAFEF814B3B2CC1ADEA03DBF41292D50CA20C3FEEB76248` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\07-pkg1\after.json` | 47592 | `7950676887C8559861FEC5D784CFC6A456C0A55A6A4EBC8A2D9F6657646358DC` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\07-pkg1\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\07-pkg1\children.jsonl` | 2039 | `9FFB1F6E4006D96E746EAF4DFE6A6CBD7DC208B453ACE8FBE86E755A50510C74` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\07-pkg1\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\07-pkg1\guard.log` | 1853 | `A71AC4A387BBFDD89269A787D0DAC69EB16BD1BEDC413B2BC5B404D03E74CB1F` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\07-pkg1\process.json` | 1248 | `70E42337E8C8933D74A14BC123EDB41656F5046815B105AD321EF28AC9CFB3B9` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\07-pkg1\run.json` | 206 | `82906F4F0AEF91A003E3853E18F8FC363A1B9F2409CE9CFD1851562E244C71B3` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\07-pkg1\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\07-pkg1\stdout.log` | 637851 | `96247E3340882BDF9FB6C0B626093A3153F9534B75AA1029648634AB6412DA49` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\halt-cleanup\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\halt-cleanup\guard.log` | 1562 | `7D70E72274FE1240529BF4CF6ECB863BC50A95ED05CA1EC534C3542EF7168BA8` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\halt-cleanup\interrupted.json` | 47592 | `4119742FF1A97BED533B4382EC2D002CBB2E3B60016DF41940EC1462FE4A8B7E` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\preflight\baseline.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\preflight\gates-utf8.log` | 1252 | `6147F416BFC4E3B28F04EC24899AA48F317B0AA9E71B31E63D9C666270CDF9B9` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\preflight\gates.log` | 1326 | `0565A85E8C6484923A5FA13606524B7F973D3A4550EE7DF443E7E270081FA69E` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\preflight\guard.log` | 4469 | `03559F5792EA566AC4487E6B8F53E3C7B8A8C95402596D1EF6E16A6BFD69F41D` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\preflight\python.log` | 515 | `9D77B3A09500A4AB5360D787CD7A2AA6ADC3FDCE031CFE93B83C74182A4C3CDA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\scripts\audit.ps1` | 1041 | `580AF49EE419CDAA8878C03B42591F59B26F397E9DBE8228032D5ED94637CEE1` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\scripts\cleanup.ps1` | 4309 | `B8A7AB9D59FFE6F8D261243A9A5F912BE170E9866D881F6350C31D0CDEA70063` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\scripts\gates.py` | 2561 | `94F28C575D16CB8661E75D081471C1F174FA1A62846086DB4CCC1434A00DDF2B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\scripts\observe.ps1` | 1216 | `E096B306AA23139F1498C886899A945E2823FB90DA56B5EBEE969A7543CA5497` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\scripts\post.py` | 1686 | `9130D50D5F9B224055492C137BBA92DBF60E6073AF6D59C0B3BE1DE053C635FA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\scripts\report.py` | 15761 | `325EBAF360B15574248A49F52CF8E132EDF04518DBACEFE74A8C7A6D912F3B8D` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\scripts\run.ps1` | 7463 | `6510C369E936D331A78B8AD8D8E6F529F66E257AED375DD2B8E420275C1826DF` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2-retry\scripts\verify.py` | 2558 | `73FBD6B973BAE926BE755318A32697FAFB81B04C15E1D9177B2177FDA6460D1A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2\07-pkg1\interruption.log` | 1976 | `CA1EA6D7ADD209001E5258C7CA200684C9AEBC960BA98DE42ED3D102ADBEA31D` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1-R2\07-pkg1\interrupted.json` | 47592 | `4119742FF1A97BED533B4382EC2D002CBB2E3B60016DF41940EC1462FE4A8B7E` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-B\postcommit\check.py` | 1651 | `74A5D85E6EF80F2A14C058285DC675A9C5EFC2546B4588679AED46D73BE72701` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-B\postcommit\powershell-repo.log` | 198099 | `40B92D40952FBC03B706F843E41B376573DE19307694FF5777680D5F0DB47589` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-B\postcommit\powershell-workspace.log` | 198099 | `40B92D40952FBC03B706F843E41B376573DE19307694FF5777680D5F0DB47589` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-B\postcommit\pwsh-repo.log` | 198099 | `40B92D40952FBC03B706F843E41B376573DE19307694FF5777680D5F0DB47589` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-B\postcommit\pwsh-workspace.log` | 198099 | `40B92D40952FBC03B706F843E41B376573DE19307694FF5777680D5F0DB47589` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-B\postcommit\results.log` | 1655 | `2F93D854ED7D6BAEA49953A1B17ECAFB37C94A54C14EF694FC326057CBF13B67` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-B\postcommit\run.ps1` | 1349 | `52B1D49F691FBABC29C55A16F4CDC04EA66DD9DF289184EB9B475A3FC47152AD` |

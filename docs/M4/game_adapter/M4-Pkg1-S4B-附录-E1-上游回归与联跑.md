# M4-Pkg1-S4B 附录 E1 上游回归与联跑

| 字段 | 值 |
| --- | --- |
| 所属阶段 / 日期 | E1 / 2026-12-26 |
| 起始 HEAD | `208a83b7bcc58ce0f9e351ac39e56466664dbe2a`（空计划提交） |
| 产出或核验目标 SHA | 受测基线 `c2cb20506fe4bdfafb31771498087610a8787da6`，`$e0Reg=2fb70924a20d22f90a58eb16f75cdf0e14d45d87` |
| 关联专项条款 | S4B-AC-02、03、04、07（E1 实跑部分） |
| 阶段结论摘要 | 7 条命令均返回 0，逐轮复算零差集。自测通过，待独立异构复核。 |

## §A1 执行命令、退出码与耗时汇总表

仓库根目录串行执行，时间均为 2026-12-26（UTC+08:00）。计数按各 pytest 摘要相加，独立和联跑分开统计。

| 序号 | 原命令 | 开始 | 结束 | 秒 | 退出码 | 通过项 |
| --- | --- | --- | --- | ---: | ---: | --- |
| 1 | `python tests/run_m2_tests.py` | 17:13:34.7100512 | 17:14:44.7093839 | 69.9993327 | 0 | 219 |
| 2 | `python tests/run_m3_tests.py` | 17:14:45.4571817 | 17:15:04.7081966 | 19.2510149 | 0 | 93 |
| 3 | `python tests/run_m4p1_tests.py` | 17:15:05.2835568 | 17:15:12.3132327 | 7.0296759 | 0 | 21 |
| 4 | `python tests/run_m4p2_tests.py` | 17:15:12.8962919 | 17:15:31.1291712 | 18.2328793 | 0 | 56 |
| 5 | `python tests/run_m4c0_tests.py --strict-all` | 17:15:31.7117499 | 17:15:36.4845133 | 4.7727634 | 0 | 103 |
| 6 | `python tests/run_m4pkg4_tests.py --strict-all` | 17:15:37.0515677 | 17:15:45.8532616 | 8.8016939 | 0 | 207 |
| 7 | `python tests/run_m4pkg1_tests.py --with-regression` | 17:15:46.4403554 | 17:24:21.7234785 | 515.2831231 | 0 | 3814 + 上游 699 |

[7] 阶段 3 子进程依次使用仓内解释器。启动与结束标记取自 stdout，参数由运行器 `REGRESSION_RUNNERS` 与第 1589–1602 行的 `subprocess.run([sys.executable, str(script_path), *extra_flags], …)` 核对。运行器仅报告阶段总耗时，未单列子进程墙钟时间。

| 顺序 | 脚本及参数 | 启动标记 | 结束标记 | 独立与联跑各自通过项（逐组相同） |
| --- | --- | --- | --- | --- |
| 1 | `tests/run_m2_tests.py` | `>>> 启动上游回归：M2 (Schemas + MCP Server) (run_m2_tests.py)` | `<<< 上游回归 M2 (Schemas + MCP Server) [通过]（exit=0）` | 18 + 40 + 25 + 44 + 38 + 54 = 219 |
| 2 | `tests/run_m3_tests.py` | `>>> 启动上游回归：M3 (LLM Gateway) (run_m3_tests.py)` | `<<< 上游回归 M3 (LLM Gateway) [通过]（exit=0）` | 15 + 37 + 14 + 12 + 15 = 93 |
| 3 | `tests/run_m4p1_tests.py` | `>>> 启动上游回归：M4-P1 (Path Preview) (run_m4p1_tests.py)` | `<<< 上游回归 M4-P1 (Path Preview) [通过]（exit=0）` | 21 = 21 |
| 4 | `tests/run_m4p2_tests.py` | `>>> 启动上游回归：M4-P2 (Multimodal & Dual-Track Tools) (run_m4p2_tests.py)` | `<<< 上游回归 M4-P2 (Multimodal & Dual-Track Tools) [通过]（exit=0）` | 56 = 56 |
| 5 | `tests/run_m4c0_tests.py --strict-all` | `>>> 启动上游回归：M4-C0 (Contracts & Env Baseline) (run_m4c0_tests.py)` | `<<< 上游回归 M4-C0 (Contracts & Env Baseline) [通过]（exit=0）` | 103 = 103 |
| 6 | `tests/run_m4pkg4_tests.py --strict-all` | `>>> 启动上游回归：M4-Pkg4 (Foundation Support) (run_m4pkg4_tests.py)` | `<<< 上游回归 M4-Pkg4 (Foundation Support) [通过]（exit=0）` | 207 = 207 |

## §A2 关键计数、审计判据与差异核验明细

- 自举。Get-Command python 命中 `C:\Python314\python.exe`，sys.prefix 与 sys.base_prefix 同为 `C:\Python314`，M4PKG1_RUNNER_REEXEC 未设置。外部及仓内 Python 均为 3.14.6。[7] 首行实录为 `M4-Pkg1 游戏适配器一键验收入口（Python: C:\Users\Chen\Documents\My Games\Sid Meier's Civilization 5\Civ5AgentBridge\.venv\Scripts\python.exe）`，pytest 平台行亦指向同一仓内解释器。
- 阶段 1（静态 AST 红线、中文 docstring 与零急切加载）：通过 9 项，失败 0 项。未发现 tests/m4/fakes/。32 个源码文件的 AST 分项 12 通过、0 失败，禁导、单向依赖、环路与 100% 中文 docstring 检查零违规。civ5_agent_console、其 orchestrator 和 orchestrator.ports 分别在普通与 PYTHONOPTIMIZE=1 模式下执行，6 次各查 7 项，命中均为 0。另在干净进程导入 game_adapter，12 项禁用清单命中 0。
- 阶段 2（game_adapter pytest 套件）：exit=0 (387.64s)。按阶段边界截取，51 个不同测试文件，`collected 3814 items`，3814 条 PASSED，`3814 passed`，零警告，stderr 为空。
- 阶段 3（上游全量历史回归）：exit=0 (123.78s)。6 对启动及通过标记见 §A1，计数依次为 219、93、21、56、103、207，共 699 项，与独立运行逐组相同。M3 默认离线，未启用可选实机冒烟。
- G-01。逐对 merge-base --is-ancestor 全部返回 0，顺序为 `8ec5f08 → beee221 → da30e4e → 2d1c52d → eb0386f → fe8d791 → f2dd481 → 5509244 → 28b38b2 → 2fb7092 → 208a83b`。
- G-02。5509244 的 F Blob 与 core.autocrlf=true 下按路径 hash-object 均为 `154b526cb1ba5b3e9767e35d942555d20682c816`。F 自冻结起净差与非合并修改历史均为空。
- G-04。5509244 至起始 HEAD 的组合差异历史和净差路径均仅 A、P、T、XE0。E1 待提交差异仅 M T、A XE1。
- G-05。统一 LF 后逐字比较 5509244、起始 HEAD 与更新后的 T，顶部声明及 A 区、§一、§四均无变化。
- G-06。相对 fe8d791，game_adapter 源码与测试目录、Pkg1 运行器、功能与调用接口说明书四路径 diff 退出码 0，full-history --no-merges 为空。
- G-12。A 相对 28b38b2、P 相对 2fb7092 分别核验，diff 均为 0，full-history --no-merges 均为空。c2cb205 与起始 HEAD 整树无差异。

## §A3 环境洁净度核验

首次采样于 2026-12-26T17:13:34.2721548+08:00。data/ 全量 263 个文件，含 .gitignore 第 13 行忽略的 data/runtime/ 246 个，最近写入 2026-12-08T14:14:07.9916107+08:00，早于 8ec5f08（2026-12-12T19:03:26+08:00），属既有基线，非本轮残留。

各列为当日 UTC+08:00 时间与文件数。每轮用 Get-CimInstance Win32_Process 检查 civ5-mcp(.exe) 和命令行匹配服务入口的 python、py、uv 进程。跑前与 finally 中均无 data/m4_foundation。每轮跑前及复算后 git status --porcelain=v1 -uall 为空，快照相对 8ec5f08 的 diff --exit-code 均为 0。

| 序号 | 跑前 | 跑后原始 | 最终复算 | MCP 前后 | Git 跑前与最终 |
| --- | --- | --- | --- | --- | --- |
| 1 | 17:13:34.7044561 / 263 | 17:14:44.9081859 / 264 | 17:14:45.1383198 / 263 | 0 → 0 | 空 → 空 |
| 2 | 17:14:45.4549567 / 263 | 17:15:04.8729549 / 263 | 17:15:05.0006277 / 263 | 0 → 0 | 空 → 空 |
| 3 | 17:15:05.2807577 / 263 | 17:15:12.4731042 / 263 | 17:15:12.5977778 / 263 | 0 → 0 | 空 → 空 |
| 4 | 17:15:12.8943557 / 263 | 17:15:31.2935826 / 263 | 17:15:31.4201213 / 263 | 0 → 0 | 空 → 空 |
| 5 | 17:15:31.7095971 / 263 | 17:15:36.6445574 / 263 | 17:15:36.7689346 / 263 | 0 → 0 | 空 → 空 |
| 6 | 17:15:37.0496316 / 263 | 17:15:46.0148775 / 263 | 17:15:46.1426462 / 263 | 0 → 0 | 空 → 空 |
| 7 | 17:15:46.4385120 / 263 | 17:24:21.8809908 / 264 | 17:24:22.0439898 / 263 | 0 → 0 | 空 → 空 |

跑后仅以下两次各新增一个文件，原文件删除、修改均为 0。逐项确认跑前不存在、Git 单路径为未跟踪、非目录且无重解析点、写入时间在命令区间内，核对 JSON、通过节点并重验哈希后按 LiteralPath 单独删除。随即复算相对路径、字节数、SHA-256，七轮最终清单均与首次及各自跑前清单逐字节一致。

- [1] `?? data/snapshots/turn45_C_Users_Chen_AppData_Local_Temp_pytest-of-Chen_p_20261226_091435.json`，33114 字节，SHA-256 `8504B7B2EBE542A5A30AE70277B232DEDBB24E25615AFE4EE65D7E986CB31CF4`。普通文件 `Archive`，最后写入 `2026-12-26T17:14:35.6538210+08:00`。description 末尾及来源记录为 `[tag=C:\Users\Chen\AppData\Local\Temp\pytest-of-Chen\pytest-1028\test_wpe_mock_fog_of_war_state0\wpe_roundtrip.json] MOCK 2026-12-26T09:14:35Z tests/m2/test_m2v2_wpe_world_systems.py::test_wpe_mock_fog_of_war_state_machine_and_snapshot_roundtrip PASSED [ 77%]`。
- [7] `?? data/snapshots/turn45_C_Users_Chen_AppData_Local_Temp_pytest-of-Chen_p_20261226_092316.json`，33114 字节，SHA-256 `B7CCD6431F79BB6CD8D8B6C5644AC592BDCE1B4CDCF243242F6151C1CEE8AF94`。普通文件 `Archive`，最后写入 `2026-12-26T17:23:16.0627297+08:00`。description 末尾及来源记录为 `[tag=C:\Users\Chen\AppData\Local\Temp\pytest-of-Chen\pytest-1042\test_wpe_mock_fog_of_war_state0\wpe_roundtrip.json] MOCK 2026-12-26T09:23:16Z tests/m2/test_m2v2_wpe_world_systems.py::test_wpe_mock_fog_of_war_state_machine_and_snapshot_roundtrip PASSED [ 77%]`。

## §A4 仓外原始日志与自理脚本路径及 SHA-256 清单

以下证据保留至 S5 结项。提交后审计输出另存 E1\postcommit，由交接回报提供指纹。

| 绝对路径 | 字节数 | SHA-256 |
| --- | ---: | --- |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\01-m2\after.json` | 47592 | `7D2080DB4500EFBC239816D3A9158CE49C20634E3681E37B66714E7D84234F7C` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\01-m2\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\01-m2\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\01-m2\guard.log` | 1853 | `20FC3512C2528B3847DC5CA8E3C3F753176F958DD885CDB295AA29F011C073A0` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\01-m2\run.json` | 183 | `F4F66D2A8E75CA6A688EF7B0997C3C5936187A96F0AD6C7946AF3C3174FC1862` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\01-m2\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\01-m2\stdout.log` | 35290 | `9575B3E8FDD7FD2C64DF4D8E823AE2092326E88D75081F13BBCE30DF194C10E8` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\02-m3\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\02-m3\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\02-m3\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\02-m3\guard.log` | 621 | `5750F7E2691C255D90AC5557FB47122CEAE28AE1B4B232AB620FB6CB319C1225` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\02-m3\run.json` | 183 | `F75C7877BEB30D4D1A9C7EFB2EBF973B5E5C5ACCF1638DE2F8D51D6A5E5E7920` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\02-m3\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\02-m3\stdout.log` | 18903 | `9B06FA7F644A34192B83D45091FAC81177C8DDB35A7D879AB33F067DAF2C9A24` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\03-m4p1\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\03-m4p1\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\03-m4p1\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\03-m4p1\guard.log` | 621 | `1D59F59261ADBB856BFC3356E7D20F5B698A0EABAE71F965C86A9DE0BA3DF887` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\03-m4p1\run.json` | 184 | `7CAA7569632EF9B8AC1D44EDDC80F48BFC1347F6602BD9345C0CD1BBA933E627` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\03-m4p1\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\03-m4p1\stdout.log` | 3116 | `24BFDB2B52133E4047782181D03C03A965A4281DA49CAA47A7D14BCFAC7C8E7F` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\04-m4p2\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\04-m4p2\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\04-m4p2\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\04-m4p2\guard.log` | 621 | `D1DB44E31B933E26D98834277998C905E90CEC06B2D82D01129C5F6E57484C7C` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\04-m4p2\run.json` | 185 | `3B0F79DE11B63779C96D4ADAB534AF6D3453888A930C12E914D7B9F75C7EEF55` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\04-m4p2\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\04-m4p2\stdout.log` | 9857 | `21FDD8D3AA698D36E679402A7FC5765EB2B384F2BA187DE261258722D1939E09` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\05-m4c0\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\05-m4c0\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\05-m4c0\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\05-m4c0\guard.log` | 621 | `4CDC3BF6011E3FF5C97D7079831CEB324D48C7A287D7CA7B69E7CC2E62B6D53E` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\05-m4c0\run.json` | 197 | `8FFD01D8DE91AEE3D1CE98814862A37F7CF5B0586F30F5952F833A586686EF73` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\05-m4c0\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\05-m4c0\stdout.log` | 14768 | `6F1F75FC608B9A45FA2616C0FE1A8BB21B355E4A7769E27E5B1D5D5EEC7883FE` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\06-pkg4\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\06-pkg4\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\06-pkg4\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\06-pkg4\guard.log` | 621 | `CC3DEB5955EDE2614CEB6042E10C531A10CF582831CAE2746A9B04EE1FEE5721` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\06-pkg4\run.json` | 199 | `E3041D17CDD3BD233F447418194C1FFB35A5D1A0637D489792820CA6AFA939B2` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\06-pkg4\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\06-pkg4\stdout.log` | 34943 | `184E215D805026A6A998112D7D45C5B43624BFB8BF1A568697D4A36505B64F40` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\07-pkg1\after.json` | 47592 | `C85AEEA623180ED5767DB0AF100271064D276D000C98834E660705C318CA6B71` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\07-pkg1\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\07-pkg1\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\07-pkg1\guard.log` | 1853 | `75131D2FD691B42EA3FCD806551DC2A9833456424407E964BFA2ADB7831AABFB` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\07-pkg1\run.json` | 206 | `5387ABDE0B0C74BDA86925FCBE16889C095AC1A40411CA64F3B7E413EABA9821` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\07-pkg1\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\07-pkg1\stdout.log` | 637851 | `1E24B7B455D7AE0F8D083AE9348FEC88F9E13CB06991D113362921951ECA6972` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\preflight\baseline.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\preflight\guard.log` | 2206 | `9A0EB41AFBFB9771C2FC05D488F07B8467A8A723B3FF09C3AD38B5A328FBE436` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\preflight\python.log` | 515 | `9D77B3A09500A4AB5360D787CD7A2AA6ADC3FDCE031CFE93B83C74182A4C3CDA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\scripts\post.py` | 2397 | `EDA68E958ADD7AB2549E3B459ED40B61A87EDFF0BFB646C5AB8E356DC5F682C4` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\scripts\report.py` | 13300 | `C1D9A8F39012AC03DED473C2BF7606749C350DB5625EDD2CDC83A41FD9DA7FD7` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\scripts\run.ps1` | 6392 | `24D4B60D780B68D6C6F99EFD9E780E1E206ED89FBB2C06EA008AC6AF02437FBE` |

E0-B nit 2 只补充索引，原已封存 XE0 保持零改动。

| 绝对路径 | 字节数 | SHA-256 |
| --- | ---: | --- |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\post.py` | 4384 | `0B58A788E3B48E58E6C283628FA7FBDDA598A7025E7708D54A6BC1A11FB539E5` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\post.log` | 2387 | `29D0773372E85443A5B3B7F5447071D2CE651C71DC320CAC1060E27A937A1530` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\original.ps1` | 37596 | `846112B0F2D0526F648EC6BD5B31AE2B1D3CDE25831396D576A626CFC8CFDB9A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\powershell-repo-pass.log` | 123010 | `5578978E4CC1FC481095165D7E047D6BCB7C71388EF862860A385D035E4EBEC1` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\powershell-repo-reject.log` | 69 | `A3023E8BDCC5F31EAEDFD555F838EC46E6D3B519A6870140B83DBA172F90599A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\powershell-workspace-pass.log` | 123010 | `5578978E4CC1FC481095165D7E047D6BCB7C71388EF862860A385D035E4EBEC1` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\powershell-workspace-reject.log` | 69 | `A3023E8BDCC5F31EAEDFD555F838EC46E6D3B519A6870140B83DBA172F90599A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\pwsh-repo-pass.log` | 123010 | `5578978E4CC1FC481095165D7E047D6BCB7C71388EF862860A385D035E4EBEC1` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\pwsh-repo-reject.log` | 69 | `A3023E8BDCC5F31EAEDFD555F838EC46E6D3B519A6870140B83DBA172F90599A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\pwsh-workspace-pass.log` | 123010 | `5578978E4CC1FC481095165D7E047D6BCB7C71388EF862860A385D035E4EBEC1` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E0\E0-B\pwsh-workspace-reject.log` | 69 | `A3023E8BDCC5F31EAEDFD555F838EC46E6D3B519A6870140B83DBA172F90599A` |

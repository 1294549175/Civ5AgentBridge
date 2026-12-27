# M4-Pkg1-S4B 附录 XV1 — 独立验收报告

| 字段 | 记录 |
| :--- | :--- |
| 所属阶段 / 日期 | V1（Claude Opus 5.5 High 独立异构质量门禁）/ 2026-12-27（UTC+08:00） |
| 起始 HEAD | `cc481787a4467f0042cd1bbd16848e35bc28cb1b`（分支 `ai/s4b-v1-20261227`，`main=a7213d0bd44ada0a166b9d552b6d4e271bfb1b54`） |
| 产出或核验目标 SHA | 受验 `$s4bCand=7ddc242616401abe5b2c3ff567b9f589b995c185`；登记 `$s4bCandReg=a46e8f87d7d31ab55c06c38eeae278cd4c3ff0c3` |
| 关联专项条款 | S4B-AC-01～S4B-AC-09（AC-08 主责，AC-09 仅确认前置） |
| 阶段结论摘要 | 🔶 独立重验全 PASS（待交叉复核）：[7]、[8] exit=0，两轮各核销 1 份 WPE 后 263 文件零差集，独立审计全过；AC-01～08 PASS，AC-09 前置满足。 |

## §A1 执行命令、退出码与耗时汇总表

均在仓库根执行。[7]、[8] 由 `scripts/run.ps1` 以 pwsh 7.6.9 原样调用，未加任何参数；审计与复核脚本见 §A4。

| 执行段 | 命令 | 退出码 | 秒 | 结果 |
| :--- | :--- | ---: | ---: | :--- |
| 跑前守卫 | `pwsh -File scripts/preflight.ps1` | 0 | — | 工作树空、快照零差、s4bCand 后仅 T/XE3、自举前环境与 263 基线 |
| [7] Pkg1 联跑 | `python tests/run_m4pkg1_tests.py --with-regression` | 0 | 518.827 | 静态 9/9，51 文件 3814 passed，六套联跑 exit=0 |
| [8] 根默认 pytest | `& .\.venv\Scripts\pytest.exe` | 0 | 434.535 | 84 文件 4513 passed，零失败、错误、跳过、警告 |
| 计数解析 | `count7.py` / `count8.py` | 0 / 0 | — | 计数逐项断言通过 |
| 独立 Git 审计 | `python audit/audit.py` | 0 | 24.080 | G-01～G-13（含 G-09b）、封存与 CR04A-P2-NOTE 全过 |
| 前序证据复核 | `python audit/evidence.py` | 0 | — | 6 份附录 §A4 共 222 项指纹吻合，E3 postcommit-a/b 结论复核 |

[7] 起止 2026-12-27T11:04:52.9810103+08:00 至 2026-12-27T11:13:31.8077766+08:00；[8] 起止 2026-12-27T11:15:36.0596086+08:00 至 2026-12-27T11:22:50.5945109+08:00。

## §A2 关键计数、审计判据与差异核验明细

**逐条裁定**

| 条款 | V1 判定 | 依据 |
| :---: | :---: | :--- |
| S4B-AC-01 | ✅ PASS | G-03 历史九段与 13 续段、G-11 逐块：A 在 s4bStart→e0v12 仅顶部、§一、AC-12、§三 S4-B 块、§五；P 仅 §一/§六；CR04-Req/A/B 各仅获批区域 |
| S4B-AC-02 | ✅ PASS | [7] 阶段 1 静态 9/9；G-06 包内四路径相对 fe8d791 零净差异、零非合并提交、零组合差异 |
| S4B-AC-03 | ✅ PASS | R2 §A1 六套独立回归证据经 evidence.py 指纹复核；[7] 阶段 3 真子进程重证六套全部 exit=0 |
| S4B-AC-04 | ✅ PASS | 外部 `C:\Python314\python.exe` 启动后经 `.venv` 启动器重入（M4PKG1_RUNNER_REEXEC=1）；阶段 2 51 文件 3814 passed 零警告；阶段 3 六套按序 exit=0 |
| S4B-AC-05 | ✅ PASS | [8] 单进程 testpaths m2/m3/m4，84 文件 4513 passed；双流 0 Logging error、0 I/O operation on closed file |
| S4B-AC-06 | ✅ PASS | 独立审计 G-01～G-13 全过，含 `$cr04v13..$s4bCand` 及至 HEAD 对 A 零差异 |
| S4B-AC-07 | ✅ PASS | V1 两轮守卫零差集、MCP 0；前序 XE1/R2/XE2 共 16 份 final.json 与 V1 263 基线逐项相等 |
| S4B-AC-08 | ✅ PASS | 本附录全部；E3-B word-diff 纯替换边界核验通过 |
| S4B-AC-09 | 前置满足 | AC-01～08 全 PASS；A/P 自锁至 HEAD 零改动、无 XZ1，Z1 可按 G-14 执行 |

**[7] 实测** 首行解释器为 `.venv\Scripts\python.exe`；进程采样见外层默认 python → `.venv` 重入（M4PKG1_RUNNER_REEXEC）→ 内层父进程。阶段 2 汇总 `3814 passed`，阶段 3 汇总：M2 219、M3 93、M4-P1 21、M4-P2 56、M4-C0 103、M4-Pkg4 207，合计 699，均 `[通过]（exit=0）`。stderr 0 字节，无 failed/error/skipped/warning 汇总行。

**[8] 实测** `collected 4513 items`，唯一汇总 `4513 passed`；按点阵逐文件累计 tests/m2 219、tests/m3 93、tests/m4 180、tests/m4/foundation 207、tests/m4/game_adapter 3814，84 文件，仅含 `.`。stderr 0 字节，无 warnings summary。

**独立 Git 审计（V1 自编 audit.py，非复用前序脚本）**
- G-01 主链 19 对 + E0 返工链 3 对 + R2/XE2 封存点 3 对祖先断言，用时 1.082s。
- G-02 v1.0 27 份提交 F Blob `154b526…`，v1.1 24 份及工作树 `1f668be…`，F 修改提交集合仅 `fb28f2d`。
- G-03/G-04 28 段逐段（等于或子集）核验，含 R2、XE2、E3-A `== {T,XE3}`、E3-B `== {T,XE3}`、`$s4bCandReg..HEAD ⊆ {T,XV1}`；专项全路径 12 项均在白名单。
- G-05 两代基线分别逐提交 27、24 份 T 三只读区统一 LF 逐字一致，跨代 §四不变；工作树同。
- G-06～G-08 包内零漂移；封版 8 路径排除 2 特批零差异零历史；S2 五文件自 beee221 冻结，schema 仅 beee221 修改 entity_id。
- G-09/G-09b CR-03 两文件集合 `{eb0386f}`；GUI、WPF 各 `{7d72733}`，该提交全仓仅两文件，删除 cli_main 调用 2+7=9 处。
- G-10 ancestry-path 123 路径全在白名单；双点唯一额外 M4-S1工作计划.md，19b9f90^1=a6fc638，三零成立；AC-12.1 三输出 341 提交、124 文件、23 条忽略项。
- G-11/G-12 逐块标题归属见 g11.json；五段自锁零净差异、零非合并提交、零组合差异。
- **CR04A-P2-NOTE** 逐提交比对 Blob：A 自 `38988e8` 起 19 份、P 自 `1c3052f` 起 17 份全部相同，含合并提交零修改；`git log --all` 与工作树均无 XZ1。
- G-13 `--word-diff` 恰 4 处候选占位符 → `7ddc242…`（T 3、XE3 1），登记后各提交无占位符；`a46e8f8..HEAD` 仅空提交与零差合并。XE0、XE1、R1、R2、XE2、XE3 分别自 2fb7092、b6a291e、1c3052f、cedbf5e、98d7903、a46e8f8 起逐提交 Blob 不变。

**前序证据复核** XE0 2、XE1 66、R1 36、R2 76、XE2 25、XE3 17 项 §A4 登记逐项存在且字节、SHA-256 吻合。E3/postcommit-a 缺参 4/4 拒绝、传参 4/4 PASS；postcommit-b 缺 s4bCandReg 4/4 拒绝、传参 4/4 PASS，输出各自一致。

## §A3 环境洁净度核验

跑前守卫首次采样 2026-12-27T11:03:46.5829165+08:00（pwsh 7.6.9），写文档前状态为空、`git diff --exit-code 8ec5f08 -- data/snapshots/` 为 0，无 data/m4_foundation。外部 python 为 `C:\Python314\python.exe`，sys.prefix 与 base_prefix 同为 `C:\Python314`，M4PKG1_RUNNER_REEXEC 与 PYTEST_ADDOPTS 均未设置，PYTEST*/PYTHONPATH 等无预置。CIM 检查 civ5-mcp 及 python/py/uv 承载 mcp_server 进程，跑前、跑后、核销前、终态均 0。

data/ 共 263 文件，data/runtime/ 246 文件全部被 .gitignore:13 忽略，最新写入 2026-12-08 14:14:07.991611，早于 8ec5f08（2026-12-12 19:03:26），属既有基线，与 E2-rerun before.json 逐项相等。

| 轮次 | before | after | 唯一新增（WPE，MOCK，turn 45） | 字节 | SHA-256 | final |
| :--- | ---: | ---: | :--- | ---: | :--- | ---: |
| [7] | 263 | 264 | `data/snapshots/turn45_C_Users_Chen_AppData_Local_Temp_pytest-of-Chen_p_20261227_031219.json` | 33114 | `22052CD3D34F8B3D007B4ADFD71BC23EA26E1DA1D74E17B5085C4D94F7517F60` | 263 |
| [8] | 263 | 264 | `data/snapshots/turn45_C_Users_Chen_AppData_Local_Temp_pytest-of-Chen_p_20261227_031600.json` | 33114 | `B16210E40732FD560373920A3FBDD55F4F0B890A275171BD506C2A77357F3AF5` | 263 |

两份新增均为未跟踪普通文件，无重解析点，创建与写入时间在本轮起止内，recorded_from_mode 为 MOCK，description 标签指向本轮 `pytest-of-Chen\pytest-1107` 与 `pytest-1116` 下的 `test_wpe_mock_fog_of_war_state0\wpe_roundtrip.json`。二次指纹一致后逐文件删除。两轮 final.json 与 before.json 及跑前基线 SHA-256 均为 `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A`，零差集，状态恢复为空，既有文件零删改。

## §A4 仓外原始日志与自理脚本路径及 SHA-256 清单

保留至 S5 结项。下表含 V1 提交前全部脚本与日志，末尾补录 E3/postcommit-a 与 E3/postcommit-b 全部文件（XE3 已封存，保持原样）。V1 提交后输出另存 V1\postcommit，交下阶段索引。

| 绝对路径 | 字节 | SHA-256 |
| :--- | ---: | :--- |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\07-pkg1\after.json` | 47592 | `F7AE6C1F798DC9A152BB2111886967C62CC24C0F7ECEA0FAEA4E7F9365A587A2` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\07-pkg1\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\07-pkg1\children.jsonl` | 314689 | `3DF3F4657260F2B44083DB5CF4159EDCA0084A910E2D7A36E8828DC5748730B7` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\07-pkg1\counts.log` | 1252 | `8516A499636080E1273DD4ECDD20C09E02E21D85E2BA76B0942D97B0D4709341` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\07-pkg1\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\07-pkg1\guard.log` | 1814 | `679CF30A89927DEEBBC9C9F5C1475B69ABBF46ABBB45A0F45767BA1489F77E71` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\07-pkg1\run.json` | 301 | `3F8504A6B164DEE1BBDF7EADF84A9582B5AD4B2720BD055F219CC1A259404AAD` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\07-pkg1\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\07-pkg1\stdout.log` | 637851 | `E89162D7BF511A3DCA0194C3B5ACBFDA90652C4486ECD59869FFFD97B4B62B39` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\07-pkg1\wpe.json` | 1107 | `8E2BB21F1B0CC5EC68BE6B0DC4E5AE72C6E5C4423FB6EE1DEBD45BBC6B853152` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\after.json` | 47592 | `A641D3A2A6C9EC19E224A60B0E6C9B4976D31D8AEC9FC07E0C9B5B3D61B7094E` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\children.jsonl` | 352782 | `527F51293641EB59095369BFC3E461291AB969D37D6141885714E18777E95419` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\counts.json` | 4719 | `8FAB902F32F51E4DFEB97EBB05BCAB46EA357F7613A20FD43BA9F6EE3442DC19` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\counts.log` | 281 | `3AE654FFC8D0B44449FEA35F99E1C80A12F31F16DBE58B587CE4BAA00E1CCC0F` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\guard.log` | 1727 | `4F0C9D7562020E46BA65104F03CBD86FA0C1A75069C8442FC2871E5848715E43` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\run.json` | 282 | `44E00954E91BC87E0E9FCB09624E7C44E298F914EF2024BCF7CB4C95FE574F53` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\stdout.log` | 13222 | `E245561F54BC559FC391DD8A0E780084AADE258794B3118403F4826DFEDE36C4` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\08-pytest\wpe.json` | 1136 | `31ABC289025A1D3F0BE5453591215293F2BDD811FF3B9665280BBF04958DE6E9` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\audit\audit.py` | 17296 | `4C420A0A9F068750AF1E30CC2962B6024DBFF56F0D90365B97526972EF9B9427` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\audit\evidence.log` | 934 | `A59E125B1A22AC650839735BEC37484B1B3B02997900E8EEC5C1E480A3A3F683` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\audit\evidence.py` | 3327 | `2E73DFA80A561768725E2D533B9B8BE842B3C4AC2BD710C9FEA44940B0EC22BC` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\audit\g11.json` | 4373 | `112DC1978CB96368E800794B92A5F7D8EE89DB7E8A8D52E65D86AC33144D6DE6` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\audit\git.log` | 628329 | `842D386D820E234EABB0F8892A5BB60F39285D47C25F19E5ECC4C93EFFD3303C` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\audit\history.log` | 54806 | `E9B804F35690C3C3CFAD15EE677D6B7CA2CFB393219F4B4DF3CEE0E7106264C0` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\audit\ignored.log` | 784 | `E55F99BA90D579D1BB875110A8C09496678776AB5489187943441FD5E7BC4DAA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\audit\result.json` | 4011 | `604D36D411A1E2D474A9D9E85AEEBBF9333320CE449B3011B8788B1C562FE7FB` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\audit\result.log` | 2625 | `EEE2D70AEEDDF5B23DAA30067130155822A295DD466B1B4483A4FD0C62BBFEA1` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\audit\stat.log` | 8117 | `7480AC6D104BEF9ACD6ED92379425A071F35AC3DC2675749324D25DDA1036FB0` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\console-08.log` | 2009 | `0FE07D6F559132AAC973EE45C14B50F930B7497DC53DC4074E30C21FDF7E3F6B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\preflight\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\preflight\guard.log` | 1730 | `08C31153420201394D72C0B1E3D4AF5F0ED367D3BC96DBC0CFC0DC05C287509B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\preflight\version.log` | 29 | `698FEC655E642B0CDEA69ABFF8A2D0BD24D2E8CD1C44FE91E0B728C70AA67E41` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\scripts\count7.py` | 2979 | `5538E4C6B3CB89C2C2FB800536498CC4EDA8CB66714D5CEFE3746246F104E14A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\scripts\count8.py` | 2144 | `B04AA636DAEE2B75869B740FE42A44A04C2C9962E22C37C9EE71351C493BB7B0` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\scripts\edit_t.py` | 3872 | `89EF870562A347C62037AC65BD9EBC96BE59DE40F2431EFB0B61896C343F0DEE` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\scripts\gen_xv1.py` | 9159 | `EBC6525E9FDC5E99370A9A5DEE7096BDBDEC5FEA1A12D820AD4D1CEB8A294A6B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\scripts\guard.ps1` | 2442 | `3EAB06F40D22A3F463DEC5653A6C86215BABB541B67FAABCDCA6416266765F31` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\scripts\matrix.ps1` | 1442 | `109DA7C9593B5E16C01E75BFAD2C7C41FB273F99B4B444DE7DA9509F2A60BEA7` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\scripts\post.py` | 2091 | `3646286541A9487B3BB97482792C3190B92360EBA63DA64E5E96107F859D36A0` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\scripts\preflight.ps1` | 3205 | `F0AC3E7B553A3B367C35B8E311B3B1C09AC31EEF962BE205A274B0D631831CBE` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\scripts\run.ps1` | 5663 | `66AA8D9E6A2D756B25CB8DEB2B53CFE32F610E683BA79458485EE304CE431E74` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\V1\scripts\verify.py` | 5379 | `B5C9C02855A0761E51E13C5C281EC17607C26D0176C60475A9D09DA260AA1A63` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-a\powershell-repo-pass.log` | 200761 | `E524ABFCA086191CB61F50FB06388C24243A8B7D172A78B1FF95EF4D928530DA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-a\powershell-repo-reject.log` | 26 | `537C534A531623180205832463004EFC0B6598A850B7801E6C7288AB65B4B993` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-a\powershell-workspace-pass.log` | 200761 | `E524ABFCA086191CB61F50FB06388C24243A8B7D172A78B1FF95EF4D928530DA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-a\powershell-workspace-reject.log` | 26 | `537C534A531623180205832463004EFC0B6598A850B7801E6C7288AB65B4B993` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-a\pwsh-repo-pass.log` | 200761 | `E524ABFCA086191CB61F50FB06388C24243A8B7D172A78B1FF95EF4D928530DA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-a\pwsh-repo-reject.log` | 26 | `537C534A531623180205832463004EFC0B6598A850B7801E6C7288AB65B4B993` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-a\pwsh-workspace-pass.log` | 200761 | `E524ABFCA086191CB61F50FB06388C24243A8B7D172A78B1FF95EF4D928530DA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-a\pwsh-workspace-reject.log` | 26 | `537C534A531623180205832463004EFC0B6598A850B7801E6C7288AB65B4B993` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-a\results.log` | 1889 | `D7B20A10979E436B3C7E1D9CCC969F10552F7CCE4B86764B24A9ED8A3FB5D9E8` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\audit.txt` | 31697 | `22EF229D6AE75800F44DBE9E31430A37F3418F822705EF0C5F29F85B56F855DD` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-repo-anchor.cwd.log` | 170 | `3B583321CA321701441714F9FF1110B6B98CB81C21DFCDC518F75CAEC4478CC9` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-repo-anchor.stderr.log` | 616 | `AA4C6B5187E8A52A4B02316C91EB0C7A4CFDCE4CDEA9B9D7ECFE2FAA1D97CCE4` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-repo-anchor.stdout.log` | 204634 | `AE3285CA61D2B40B10FA118D2D2D151A7FE5F0BA275E3D979AAFC7E55CE7B5CF` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-repo-missing.cwd.log` | 170 | `3B583321CA321701441714F9FF1110B6B98CB81C21DFCDC518F75CAEC4478CC9` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-repo-missing.stderr.log` | 647 | `3A80E4D50B7F2FBCB980C6BE5EF16858B9F0B14425C9E0E78F480AFC2E9DFA2B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-repo-missing.stdout.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-workspace-anchor.cwd.log` | 138 | `079A169103138548AFF19CD6EAB248061C07E85F59CB0F45623D71B545B014C6` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-workspace-anchor.stderr.log` | 616 | `AA4C6B5187E8A52A4B02316C91EB0C7A4CFDCE4CDEA9B9D7ECFE2FAA1D97CCE4` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-workspace-anchor.stdout.log` | 204634 | `AE3285CA61D2B40B10FA118D2D2D151A7FE5F0BA275E3D979AAFC7E55CE7B5CF` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-workspace-missing.cwd.log` | 138 | `079A169103138548AFF19CD6EAB248061C07E85F59CB0F45623D71B545B014C6` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-workspace-missing.stderr.log` | 647 | `3A80E4D50B7F2FBCB980C6BE5EF16858B9F0B14425C9E0E78F480AFC2E9DFA2B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\powershell-workspace-missing.stdout.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-repo-anchor.cwd.log` | 161 | `89F966E933CF5E16835C93EF5DE4FB2CB15E3E427F0E84EBF470EBDBEBB19C56` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-repo-anchor.stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-repo-anchor.stdout.log` | 204634 | `AE3285CA61D2B40B10FA118D2D2D151A7FE5F0BA275E3D979AAFC7E55CE7B5CF` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-repo-missing.cwd.log` | 161 | `89F966E933CF5E16835C93EF5DE4FB2CB15E3E427F0E84EBF470EBDBEBB19C56` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-repo-missing.stderr.log` | 31 | `ACEC7B7F4C6DFE63E17D9E027C54C7F9035DD9A554717148F766F6E54FC8F4C7` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-repo-missing.stdout.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-workspace-anchor.cwd.log` | 129 | `4F5FD72E69B83EF3B974E081B658B5BEAE8676A799E4BE452C237F7E55C5F33A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-workspace-anchor.stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-workspace-anchor.stdout.log` | 204634 | `AE3285CA61D2B40B10FA118D2D2D151A7FE5F0BA275E3D979AAFC7E55CE7B5CF` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-workspace-missing.cwd.log` | 129 | `4F5FD72E69B83EF3B974E081B658B5BEAE8676A799E4BE452C237F7E55C5F33A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-workspace-missing.stderr.log` | 31 | `ACEC7B7F4C6DFE63E17D9E027C54C7F9035DD9A554717148F766F6E54FC8F4C7` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\postcommit-b\pwsh-workspace-missing.stdout.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |

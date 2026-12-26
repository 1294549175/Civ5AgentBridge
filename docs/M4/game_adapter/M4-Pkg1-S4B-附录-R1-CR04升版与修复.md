# M4-Pkg1-S4B 附录 R1　CR04 升版与修复

| 字段 | 内容 |
| :--- | :--- |
| 所属阶段 / 日期 | 步骤 0 至 CR04-B / 2026-12-26 |
| 起始 HEAD | 步骤 0 `c8e62bd`，CR04-B `f176b17a550b66f86e7204ff3ed21bea01fb958e` |
| 产出或核验目标 SHA | `$cr04v13=38988e80aa87dcfcff6fd4d0a4c3d01d2e0da995`，`$cr04Reg` 由 E1-R2 登记 |
| 关联专项条款 | S4B-AC-01，关联 S4B-AC-05/06/07 |
| 阶段结论摘要 | CR04 至 CR04-A 已签结。CR04-B 提交前自测通过，待独立异构复核。本阶段未运行 E1/E2 业务测试。 |

## §A1 执行命令、退出码与耗时汇总表

| 阶段 | 命令或操作 | 退出码或结论 | 耗时 |
| :--- | :--- | :--- | :--- |
| 步骤 0 | 对照 E2 跑前清单，核销唯一 WPE 快照并复算 | Git 检查 0，零差集 | 未单计 |
| CR04 提交前 / 后 | `.\.venv\Scripts\pytest.exe -vv -rA --show-capture=all -p cr04_probe $g $w @nodes`，参数见 run.ps1 | 0 / 0，各 28/28 | pytest 29.37 s / 29.41 s |
| CR04-Plan | `git rev-parse` 与 `git hash-object` 核验 F，切换 T 冻结区 | PASS（43b2f31） | 未单计 |
| CR04-Req | `git diff --unified=0 14ed649^ 14ed649` 核对 P §六申请 | PASS（34d0d42） | 未单计 |
| CR04-A | 双版本沙盒及真实仓库两目录运行 A §三纯审计 | 86/86、4/4 PASS（f176b17） | 未单计 |
| CR04-B | 仓库根运行 `python <CR04-B目录>\prepare.py`，用 `verify` 参数只读复核 | 自检 0，见 preflight.log | 未单计 |

## §A2 关键计数、审计判据与差异核验明细

- 首轮 E2 在 `066664c` 收集 4513 项，4495 通过、18 失败，关闭流异常 222 次，于 `f3e0009` 熔断。用户书面批准方案 A（`c8e62bd`）。
- `$cr04=7d727334fd4c62c0ff0c4a62f02e39d018832f07`（验收 `8c22ee6`）。GUI/WPF 共 5 个函数中 2+7 处同进程 cli_main 改为 Oracle CLI 子进程，等价检查退出码及输出，隔离父进程 logging。每轮同进程依次运行 GUI 4、WPF 6、原失败节点 18（读 3、写确认 12、故障重建 3）。每项前后纯观察，每轮 56 条采样，六个 logger 均为 `NOTSET=0`，异常采样、logging 错误及关闭流错误均为 0。
- `$s4bStartV11=fb28f2d1d20205fbbd531feb74311a92bdff2d7e` 仅切换 F/T，`FrozenBlobOIDV11=1f668befb84e4d6143e1ab7a4372a7f35ec2115b`。`$cr04Req=14ed649fc56c0fb3dec2652d5026afb10ac0fb6e` 仅登记 P §六申请。随后 A 单文件升至 v1.3，S4-B 与 S5 共用上表自锁锚点。CR04-A 真实仓库未传参数时均拒绝，补齐当步两项后输出一致。
- CR04-B 以 `14ed649` 为基准仅改 P §一验收基线状态、§六审批列及表后落地注记。T 相对 `fb28f2d` 顶部、A 区、§一、§四逐字不变，B 区八行只填两项。G-02 双代指纹、G-05 只读区、G-06 包内路径及 G-09b 两文件逐一核验。A、XE0、XE1 无改动。
- 按 CR04-A 验收意见，V1/Z1 须补核 `$cr04v13..HEAD` 的 A/P/XZ1 逐提交历史，防止 Z1Post 漏检中间修改。磁盘 T 非法 UTF-8 可能直接抛解码异常，本次按严格 UTF-8 检查。登记提交产生后再用当步参数核验，结果留在仓外 postcommit 目录。

## §A3 环境洁净度核验

- 步骤 0 对照 `E2\preflight\before.json`，原 263 文件不变，唯一新增 `data/snapshots/turn45_C_Users_Chen_AppData_Local_Temp_pytest-of-Chen_p_20261226_094058.json`（33114 B，SHA-256 `D806A65DDAAE22069382577FCD4983D08E2A17BF4BEE614F251FEE00758703F7`）来自 WPE MOCK 往返测试。受控核销后 final.json 与基线复算 263 项零差集，MCP 残留 0，快照目录 Git 差异为空。
- CR04 两轮各自跑前跑后清单一致。CR04-B 仅作文档与静态核验，未写 data/，未重跑业务命令。三份文档均为 UTF-8 无 BOM、工作树 CRLF。

## §A4 仓外原始日志与自理脚本路径及 SHA-256 清单

以下逐文件实测，保留至 S5 结项。E1/postcommit 的 10 项仅补录索引（E1 P2-1），已封存 XE1 零改动。

| 绝对路径 | 字节数 | SHA-256 |
| :--- | ---: | :--- |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2\preflight\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-halt\evidence.json` | 1663 | `8E56F8AE7D024AF0FB7C4449E743DFECBE0334DD4645596BC6A63BB22013EA28` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-halt\cleanup.log` | 2400 | `62562E275D329C2B2D9EEA4F7403EDF5349CC3A2521EC2B70C2F95E371F73973` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-halt\final.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\run.ps1` | 3229 | `E1147134B29528B8C4773A587A2A161DD29A1AD0EA14E6298AB0D86019CC8A91` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\cr04_probe.py` | 1082 | `D9A2B748042437CAC49310BB9FFF850CBCDA0623A50DAAF16A5648E5D0776C52` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\post\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\post\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\post\cleanup.log` | 974 | `D2F7EE002BD067203E30491C1408F8181B6DEEF61BEE3019356DBA5113BDEC5C` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\post\nodes.txt` | 2479 | `B6FDCAC6DF2F7C8CF705E615ECABBB16332C3DB3765AE8C9582B41E3D100604A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\post\probe.jsonl` | 27826 | `271D2F84E9A3DF81B30BAF3D1E8CAD3FAF13A23C3804464082C5846B9B10626A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\post\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\post\stdout.log` | 82222 | `39E95ED11A7AA1584C506CC705769F72172D133228D5ECBBAFF6088E46BD37C3` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\post\summary.json` | 273 | `BB9E18997919C48B1F7E2274321A8702BD114A7CF517FBCF5FD225EC68DF651B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\pre\after.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\pre\before.json` | 47420 | `AD36DDB3DE99BEB9777D578375E8CFFCDCD1C06BD978365E8CADF9ED480D023A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\pre\cleanup.log` | 1288 | `2FE8D507D90CF0DFE07A2475AA783B94F3741E95186B7D877191D38FFE25382A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\pre\nodes.txt` | 2479 | `B6FDCAC6DF2F7C8CF705E615ECABBB16332C3DB3765AE8C9582B41E3D100604A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\pre\probe.jsonl` | 27826 | `25DEEFD2B34378D5EBE9E2CE4515A37C0CD1E9947C75106D3A2B4ADCDE56647A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\pre\stderr.log` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\pre\stdout.log` | 82222 | `806F0ED16B57DF33E6A390BE08F37D047C34D94E4A12817091A18C59C13EDE29` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04\pre\summary.json` | 273 | `7CB6E0B66707210F9191A0E19BC31537A83A9451907E108D492B1558B052A0D2` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-A\full.log` | 15034 | `CA3697865975B6AB3A998B56B6F9BAC76002882228330FF04F724876EF4B21F0` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-A\real-results.log` | 1344 | `2274C55F848DF2EA16D179A959C042226076CC1B974C5F601282DA15CE2C216A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\postcommit\original.ps1` | 37596 | `846112B0F2D0526F648EC6BD5B31AE2B1D3CDE25831396D576A626CFC8CFDB9A` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\postcommit\post.log` | 1087 | `D02D6A055FAACF27D6D51000CD6E0DBB2C688645A855E924FFFF7113022AF865` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\postcommit\powershell-repo.err` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\postcommit\powershell-repo.log` | 123767 | `8EC2945FA003E72013789DF116365301F14AE55909D1739E20515EDC593F3285` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\postcommit\powershell-workspace.err` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\postcommit\powershell-workspace.log` | 123767 | `8EC2945FA003E72013789DF116365301F14AE55909D1739E20515EDC593F3285` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\postcommit\pwsh-repo.err` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\postcommit\pwsh-repo.log` | 123767 | `8EC2945FA003E72013789DF116365301F14AE55909D1739E20515EDC593F3285` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\postcommit\pwsh-workspace.err` | 0 | `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E1\postcommit\pwsh-workspace.log` | 123767 | `8EC2945FA003E72013789DF116365301F14AE55909D1739E20515EDC593F3285` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-B\prepare.py` | 12399 | `51CD3A51335A34DF646B5783BD0B89D3C1F5DE69BE63A24EEED71A9F07255130` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\CR04-B\preflight.log` | 7241 | `AEF7DB75CD3B8ACA057F4C11285AB314DACC48736F872BBE1345C3AA5764A80F` |

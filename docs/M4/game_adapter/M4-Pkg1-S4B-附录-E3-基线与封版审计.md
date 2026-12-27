# M4-Pkg1-S4B 附录 XE3 — 基线与封版审计

| 字段 | 记录 |
| :--- | :--- |
| 所属阶段 / 日期 | E3-A / 2026-12-27（UTC+08:00） |
| 起始 HEAD | `1174d85ddf9dc9576896f151bb0357f3152e54ef` |
| 产出或核验目标 SHA | `7ddc242616401abe5b2c3ff567b9f589b995c185` |
| 关联专项条款 | S4B-AC-06、S4B-AC-07（静态复核），对应 AC-12.1 |
| 阶段结论摘要 | 🔶 双层审计与静态环境复核自测通过，待独立复核和 E3-B 登记。未执行业务测试。 |

## §A1 执行命令、退出码与耗时汇总表

仓库根执行 `python "$E/audit.py"` 与 `python -B "$E/environment.py"`。E 为 §A4 所列 E3 目录。下表按脚本内计时分段，Git 原始命令与结果见 git.log。

| 执行段 | 退出码 | 秒 | 结果 |
| :--- | ---: | ---: | :--- |
| audit.py 祖先链、冻结指纹 | 0 | 1.936 | G-01～02 通过 |
| 分段路径、专项白名单与逐提交只读区 | 0 | 3.820 | G-03～05 通过 |
| 包内、封版、S2 与两项特批 | 0 | 2.618 | G-06～09b 通过 |
| 合并拓扑、P1-D6 与三输出 | 0 | 0.935 | G-10 通过 |
| 升版、自锁、封存与逐提交补验 | 0 | 6.042 | G-11～12 通过 |
| environment.py 现场与前序记录 | 0 | 0.911 | 15 轮有效清单全部吻合 |

## §A2 关键计数、审计判据与差异核验明细

- **G-01～02** 从 8ec5f08 经 S2、CR-03、fe8d791、f2dd481、两代冻结与登记、R2、E2 至起始 HEAD，24 对祖先断言通过。5509244 至 fb28f2d^ 的 F 为 `154b526cb1ba5b3e9767e35d942555d20682c816`，fb28f2d 起至 HEAD 及工作树为 `1f668befb84e4d6143e1ab7a4372a7f35ec2115b`。仅切换提交改 F。
- **G-03～04** 历史九段逐段通过。Plan 限 T/F，首版前限 T，291f87c、33ddd76、298260e、28b38b2 各仅 A，三处间隔为空。续段依序核对 2fb7092（P/T/XE0）、b6a291e（T/XE1）、熔断空段、7d72733（GUI/WPF）、fb28f2d（F/T）、14ed649（P）、38988e8（A）、1c3052f（P/T/R1），各冻结切换前空段均无路径。其后仅 T/R2、T/XE2，98d7903 后至起始 HEAD 为空。专项净差异及组合历史均无越界。
- **G-05** 从 5509244 与 fb28f2d 分别含起点核对 27、18 份 T，统一 LF 后顶部、A 区、§一、§四均与各代基线一致，跨代 §四未变。工作树复核见 check.py。
- **G-06～08** 相对 fe8d791 的包内源码、测试、运行器、说明书零漂移。8ec5f08 封版范围仅排除 schemas/orchestrator.py 和 mcp_server/_mock_v2_diplo.py 两个指定文件。两组净差异、非合并历史与组合差异均空。beee221 仅六文件，至 da30e4e 六文件无变，此后五文件仍冻结。schema 唯一修改为 beee221 的 ShortCodeEntryDTO.entity_id 类型、校验与注释。
- **G-09 / G-09b** CR-03 两个例外文件仅 eb0386f 修改，询价读取副本、仅成交回写，断言覆盖映射引用、草稿与资金。GUI、WPF 逐文件均仅 7d72733 修改，该提交仅此两文件，分别 2、7 处 cli_main 改为 Oracle CLI 子进程，保留退出码、输出及审计断言。两项特批前后均无额外修改。
- **G-10** 祖先链 122 路径符合 P1-D6 与受控例外。双点仅多 M4-S1工作计划.md，19b9f90 第一父为 a6fc638，第二父包含 8ec5f08。该计划相对第一父净差异、非合并历史、组合差异均为零。AC-12.1 的 log --name-status、diff --stat、status --short --ignored=matching 分别见 history.log、stat.log、ignored.log（335 条提交、123 文件、仅忽略项）。
- **G-11～12** 零上下文差异核对 A 旧段仅 S4-A §四签收，v1.2 仅版本声明、例外、AC-12、审计脚本及审批记录，P 仅 §一与 §六。14ed649 仅 P §六申请，38988e8 仅 A v1.3 并固定申请 SHA，1c3052f 仅 P 落地、T 登记及 R1。A 在 28b38b2..38988e8^、38988e8..HEAD，P 在 2fb7092..14ed649^、14ed649..1c3052f^、1c3052f..HEAD 均三项为零。
- **封存与补验** XE0、XE1、R1、R2、XE2 分别自 2fb7092、b6a291e、1c3052f、cedbf5e、98d7903 起净差异与修改历史均空。1c3052f..cedbf5e 仅 T/R2。按 CR04A-P2-NOTE 逐提交复查 38988e8 后 A、1c3052f 后 P 无改动，38988e8 后无 XZ1。以上 HEAD 均指起始 HEAD。
- **G-13 交接** 候选专用占位符在 T 三处、本附录一处。提交后由 post.py 调用 matrix.ps1 原样截取 A §三第 3 段，在双版本与双目录验证缺参拒绝及传参通过。独立复核后 E3-B 仅替换四处，须用 word-diff 复核。V1 登记并独立重验。

## §A3 环境洁净度核验

首次采样于 2026-12-27 10:46:56.705241（UTC+08:00）。写文档前 Git 状态为空，含零未跟踪项，data/snapshots/ 相对 8ec5f08 的 diff 退出 0，未见 data/m4_foundation/。CIM 检查 civ5-mcp 及 Python、py、uv 服务入口，命中 0。

递归采样 data/ 共 263 文件。data/runtime/ 的 246 文件全部由 Git 忽略，最新写入 2026-12-08 14:14:07.991611，早于 8ec5f08（2026-12-12 19:03:26，同一时区），属既有基线。按路径、字节及 SHA-256 与下表每轮 before、final 比对均无增删改。另核对中断批次 E1-R2 的七份跑前清单，亦无差异，中断批次不计入有效轮次。

| §A3 来源 | 有效轮次 | 跑后原始清单与 WPE 核销 | 最终与 MCP |
| :--- | ---: | :--- | :--- |
| XE1 / E1 | 7 | 第 1、7 轮各 264，其余 263，核销 2 份 | 各 263，前后 0 |
| R2 / E1-R2-retry | 7 | 第 1、7 轮各 264，其余 263，核销 2 份 | 各 263，前后 0 |
| XE2 / E2-rerun | 1 | 264，核销 1 份 | 263，前后 0 |

逐轮核对 guard.log、after 与附录 §A3。五份新增快照各 33114 字节，均有未跟踪路径、轮内时间、普通文件属性、WPE 第 45 回合 MOCK 来源和核销记录，路径与 SHA-256 逐项吻合，既有文件无删改。E3 仅读取证据，未清理文件或终止进程。

## §A4 仓外原始日志与自理脚本路径及 SHA-256 清单

保留至 S5 结项。下表含 E3 提交前脚本与日志，末尾补录 E2-rerun/postcommit 全部五份文件，闭环 E2 P2，已封存 XE2 保持原样。E3 提交后输出另存同级子目录 postcommit-a，交下阶段索引。

| 绝对路径 | 字节 | SHA-256 |
| :--- | ---: | :--- |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\audit.py` | 7605 | `8D5D2931E9BFF563DE5691D80BD1605AE0D8ED369E26E966241EAEFE58DECB53` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\check.py` | 1299 | `A8A74D84A493792E52883F63559030C88466FCC958C89B22321935985B91EF5F` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\data.json` | 47466 | `DF5AFC8523C1049A65AFB56638AD0DC5327AD48887BF3F499EB03CE415F14CBA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\environment.log` | 3546 | `8E0CE505C56D9DCCAF5DF88DB02F639AE467591CEDDBB6E683C22F11EF4D553B` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\environment.py` | 2720 | `E5BE27566AD9DC23DDA6F75738078379664746BBFE7077F360462900F620462E` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\git.log` | 1280024 | `4848F448B3BD28C76CDDEE590B92610E5A59564D4A78DEA56EDF8F15C50F9ABA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\history.log` | 53560 | `00099BEADCAF008F03C3BD90B5EBD70AA321BD8ECA3F7163E805B3286D140217` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\ignored.log` | 784 | `E55F99BA90D579D1BB875110A8C09496678776AB5489187943441FD5E7BC4DAA` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\matrix.ps1` | 1281 | `50252DEAED1302EDE3BAC9CD631F83A000658A71CA918774D91E20EFD9FB1502` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\post.py` | 1406 | `2B9A614506DF3AC6BCACB0595901CA68508684F1CFCA6249FA2D356871030F05` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\result.log` | 144 | `B0C802C90080832E0E6E4857260782590A17B4BF89F845110968614018BC82FE` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E3\stat.log` | 8047 | `7ED394316169D65DD4F717C312FB96CB775049477895B858933F05D90D0134E3` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\postcommit\powershell-repo.log` | 199866 | `18FD335FE6082A603144AD0441BEECCD3144FC28EF5869C15E6A817E9BC97B81` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\postcommit\powershell-workspace.log` | 199866 | `18FD335FE6082A603144AD0441BEECCD3144FC28EF5869C15E6A817E9BC97B81` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\postcommit\pwsh-repo.log` | 199866 | `18FD335FE6082A603144AD0441BEECCD3144FC28EF5869C15E6A817E9BC97B81` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\postcommit\pwsh-workspace.log` | 199866 | `18FD335FE6082A603144AD0441BEECCD3144FC28EF5869C15E6A817E9BC97B81` |
| `C:\Users\Chen\AppData\Local\Temp\Civ5AgentBridge-S4B-20261226\E2-rerun\postcommit\results.log` | 1293 | `406462A9B73B14B825DDC8CFC8FCE7EFEA256D6C7812C5AE6285F05A39C024BA` |

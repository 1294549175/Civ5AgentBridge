# M4-Pkg1-S3 专项验收要求

## 一、冻结和判定

v1.1 受控升版候审稿，适用基线 `da30e4e`。原 v1.0 冻结 SHA-256 为 `81F4082E9E2E097B9350688F4A77A26C860B506EA02237444489F6A8E0F12527`。依据 2026-12-17 用户书面批准的方案 2B，本次只将两项已获用户书面批准并随各自阶段签结关闭的最小特批纳入 H1 精确审计，分别为 `P1-CR-02` / `E3-protocol` 和 `P1-CR-03` / `E7-mock-diplo`。§二 `S3-AC-01` 至 `S3-AC-10` 与 §三复验命令沿用 v1.0 冻结原文。依[包验收 v1.1](M4-Pkg1验收要求.md)及[详细设计与台账](M4-Pkg1-S3任务进度.md) §三至五执行，获批设计的签名、分类、阻塞、只读清单及参数表按同版快照逐行纳入验收。审批与冻结状态以台账 §六为准。候审稿须经两路独立只读复审和用户明确批准后登记原文 SHA-256 与版本并重新冻结，严禁擅改、放宽、删项或把证据填入本文。遇真实冲突暂停相关项，按包计划 §六提交范围、反例、影响和替代方案，先获书面批准再受控升版，重新双审冻结。

E 包自测，T1 提供离线契约与故障样本，T2 提供真进程与 runner 证据，V1 是唯一 S3 全量判定窗口。下列同号条款分别映射上位 AC-01 至 AC-10。每项均需正例、反例和独立可复验记录。不得靠跳过、预期失败、零收集、仅看总数、模型口头判断或桩替代指定真进程。失败、缺证、环境阻塞任一出现不得 PASS。每项在任务进度记录命令编号、实际参数、退出码、测试节点与样本 ID、预期和实际、脱敏日志位置及哈希、审查意见、整改与复跑。所有路径以仓库根为准。

## 二、逐项验收

### S3-AC-01 依赖边界

C1、C2、C4、H1。核对 LAYER_0_MODULES、LAYER_1_MODULES、LAYER_2_MODULES 和实际源码差集，新增 Layer 2 全部按模块文件名登记，包入口按现有 runner 规则审计。AST 覆盖直接、相对、别名与动态导入，拒绝 mcp_server、llm_gateway、langgraph、textual、cli_console、foundation、agent_graph、control_plane，拒绝 oracle-snapshot、print 和 sys.stdout。禁止 0 导入 1/2 或 PIL、1 导入 2 及循环。不存在 tests/m4/fakes/。分别在三个干净子进程导入 civ5_agent_console、其 orchestrator 和 orchestrator.ports，均未加载 mcp、PIL、langgraph、llm_gateway。以临时样本验证漏登记、反向依赖和动态禁导确实被拒，不改生产文件。留模块清单、错误定位和加载差集。

### S3-AC-02 工厂和签名

C2、C3、C4。自包入口构造 create_game_adapter，按设计 §3.1 对工厂、三端口实例、十方法和两扩展逐符号核对。isinstance 对应 Protocol 为真，inspect.signature 同为未绑定或同为绑定口径，逐项核对参数顺序、名称、种类、关键字限制、默认、注解和返回值，inspect.iscoroutinefunction 为三同步七异步，快照另两异步。核验共享 session、resolver、perception 身份及注入存储调用。分别省略 config、asset_store、同时省略、任一项显式传 None、存储端口的 put_png、get_asset_meta 或 list_turn_assets 以同步函数冒充协程（resolve_local_path 保持同步）、空或未知传输、坏 URL、非正或非有限超时均为 OrchestratorConfigError。留反射对照及非法配置矩阵，禁止靠修改 ports.py 过关。

### S3-AC-03 生命周期

C1 至 C4。回归 S1 的 stdio 真 MOCK 和 streamable-http 同构接口。构造、列目录、查索引零拉起，并发首调只启动一个 Owner Task，带不同标识的并发读响应一一匹配。交错同步、读档、确认与关闭，旧请求不得在新局发布。跨 Task 重复关闭均结束，零跨 CancelScope 异常，PID 和子树退出。关闭后快速失败，故障无静默重启，外层显式重建后重新同步，未决写不重试。留事件次序、超时上界、进程前后清单。

### S3-AC-04 协议和脱敏

C2 至 C4。逐类验证 McpToolCallOutcome 的 OK、CONFIRM_REQUIRED、READ_ONLY_BLOCKED、BUSINESS_REJECTED。BLOCKED、合法未同步和外交中断仍按业务 DTO 解包。对照 schemas/bridge.py 与 mcp_server/runtime.py，NextTurnSyncResultDTO 无 timed_out，使用 synced=False 且无中断的合法样本验证未推进，另以真实带 timed_out 的结算 DTO 验证解包。不得添加假字段或将 RPC_TIMEOUT 当业务等待。注入 INVALID_PARAMS、规则前拒、强杀真子进程、EOF、BRIDGE_UNAVAILABLE、RPC_TIMEOUT、损坏 JSON 和错型结果。分别断言自愈和故障，检查异常、嵌套 details、文本、日志不含注入的 sk-、Bearer、api_key、HTTP 头值或确认令牌。留类型、错误码、故障位与泄漏扫描结果。

### S3-AC-05 实体

C2 至 C4。回归五类 U/E/C/X/S，六种城邦前缀、未知人口 (?)、真实整数、大小写、旧语义与 M2 复合串。捕获下行值与 parse_entity_raw_id(entry) 比较。覆盖回合同步 N、N+1、N+2、同回合重扫、换局、迷雾退入再现、死亡不复用、同 ID 升级和换 ID 显式继承。验证升级箭头仅当回合、旧串仍可解析，冲突证据不误绑。反例包括 bool、空白、跨归属同号、错类、隐藏真名、失效缓存、旧整数元数据。应拒绝错误实体，旧资产按 S2-E0 报 MediaAssetNotFoundError 且无迁移。保留编号前后表、索引和下行参数。

### S3-AC-06 视觉

C2 至 C4。回归超过一页的地图、单页不超过 400、无漏格，含接缝和局部刷新失败。全景与局部 PNG 校验魔数、PIL 解码、尺寸、E/SE/SW 河边和八种 TacticalOverlayEnum。断言图内无数值 HUD，迷雾无隐藏单位或敌方徽标，摘要与存活血量同源。put_png 的视口、短码和图引用对应，外部 DTO 无 PNG/Base64。改返回副本不影响缓存和已存资产。留页轨迹、图引用、解码尺寸和遮罩反例。

### S3-AC-07 A 查询、收尾和快照

C2 至 C4，逐组留原始调用顺序、次数、序号和 DTO 摘要。

1. 真 MOCK 同步得到完整 TurnSyncContextDTO，选有存活单位的快照，overview_image_ref、short_code_table_md、scalar_digest、survival_snapshot 非空且一致。用同一单位短码和整数核对候选、战损和敌人数。0 目标零预览，1、16 各一批且路径、顺序、重复点、不可达、未知和 ETA 与原生一致。17、错维、布尔值拒绝，响应缺项不静默截断。
2. 按设计 §3.3 从 Lua 名单独立取集合校验，24 个单独当前阻塞样本逐个核对名称、实体、说明与上提布尔值。另测单独占领、共存、重复、过期、清障后再扫、无阻塞、未知、空缺矛盾。零写，禁止一次塞入 24 项假响应。
3. 真 MOCK 验证 end_turn 首调和一次确认、等待基线与 interrupt_on_diplo_prompt=True。离线逐项覆盖 NEXT_TURN_READY 的推进序号和回合、DIPLO_PROMPT_INTERRUPTED 的补读与非空上下文、BLOCKED_NOT_ENDED 的非空 remaining_blockers 和零等待、WAIT_HEARTBEAT_TIMEOUT 的合法未推进与预算耗尽。真进程覆盖可复现分支并逐态标明来源。缺弹窗、序号倒退、确认后断连、真实超时必须故障。并发、旧基线、外交应答后续等、等待耗尽再入和重建对账均不得重复结束。仅证实未结束并清障后可重新提交。
4. 真 MOCK 以临时快照目录保存、加载并切换两个状态，校验路径、loaded、overview；加载前后核对跨局、同回合不同快照、在途旧图及旧短码屏蔽，重同步后数据匹配。加载结果不明不得继续读旧缓存。不得写默认快照目录。

### S3-AC-08 A 写

C2 至 C4。独立对照 AtomicCommandCategoryEnum 和注册函数生成预期集合，按设计 §4.1 验证 13 类、26 个不同入口，排除 end_turn 与运维。每入口记录正确分类、参数、实体双轨、返回 DTO、领域成功位、错类拒绝，覆盖购买物品和地块、双城、外交嵌套及升级。禁止 HighRiskGrantDTO、授权记账和预览漂移检查。

| 注入位置 | 必查断言 |
|---|---|
| 未知、错类、外带令牌、歧义、冲突、非法参数 | 本地前拒零发令，原 command_id，ok、side_effect_committed、confirm_token_auto_consumed 全假 |
| 首次只读拦截、明确规则拒绝 | 一次调用、同上三假，含可读原因 |
| 直接成功及八域确认成功 | 直接一次，确认两次且仅令牌不同。按 §4.2 八域各一例，END_TURN 经收尾。普通写核对成功、提交、自动核销位、摘要、差异、事件及序号 |
| 首发断连、超时、坏包、无证据失败、结算不明 | GameAdapterFaultError 且 fault.confirmation_sent=False，不作前拒或重试 |
| 发起二次调用期间或之后 | 超时、EOF、坏包、再索令、拒绝、结果冲突、后处理异常逐项为 GameAdapterFaultError 且 fault.confirmation_sent=True，零第三次调用 |
| 取消、并发与重新连接 | 不串令牌，不清除未决事实，不自动重放；已确认后的补读故障保留真位 |

保留脱敏逐次参数差集、总调用数和回执字段对照。真可写 MOCK 至少实证一次直接写和一次自动核销，核对游戏态前后，不能以 MCP 返回 OK 代替领域判据。

### S3-AC-09 B 隔离

C2 至 C4。核对设计 §5.1 注册来源与真实 tools/list，逐项比对名称、用途、必填、默认、类型、Literal、范围、嵌套、可空和允许的覆盖。两角色各 25 原生加 inspect_local_map、evaluate_diplomatic_deal 共 27 项，规格相等，无重复，修改副本不污染。非法角色列举拒绝，调用双假。逐个尝试原生写名、end_turn、保存、加载、切 LIVE、虚拟提交请示及历史读取，零下行。错误角色、未知名、跨局、错回合、非法参数、短码未命中返回原 call_id、tool_name、双假与纠偏。断连和超时返回 ok=False、is_infra_fault=True、非空脱敏 fault。

- 真 --read-only MOCK 对两角色各逐名调用 25 项，逐项给合法参数、下行名、结果关键字段及零 ReadOnlyBlockedDTO 证据。不能以拒绝或未执行计覆盖。桥接状态只见授权游戏字段，等待限时、无结束调用且不改变 A 进度。另以短码和坐标分别看图，至少一次 refresh_tiles=True，验证底层分页、战术高亮和合法 new_image_ref、local_short_codes。反例含两种锚点并传、越界和旧图。
- 真可写 MOCK 验两角色询价。注入 evaluate_only=False、顶层及嵌套 confirm_token、冲突 raw_arguments_json。捕获下行恰一次 propose_or_execute_deal，evaluate_only=True、令牌全无，结果 evaluate_only=True、applied=False。比对同局同回合前后金币、交易、外交、战争与序号无变更，排除耗时噪声。异常索令零核销。M2 只读守卫先于询价，询价不计入上述 25 项，不得因此漏测可写隔离。

### S3-AC-10 可维护性与门禁

C1 至 C4、H1。源码和 runner 模块中文 docstring 覆盖职责与红线，公开类、方法、函数、数据类中文 docstring 解释做什么及原因，AST 分母、分子和遗漏名单证明 100%，抽查空壳注释不得通过。查包计划 §七 Plan/S1/S2 记录及 S3 获批、冻结先于编码的证据。Plan 与 V1 各由 Codex / GPT-6.2-Astra 和 CodeBuddy / deepseek-V4.1-Flash 两个全新独立只读会话对同一版全量审查，逐条给证据、异议、结论。Plan 审查文档与命令可行性，V1 复验全部实测。两路均 PASS 才放行，打回修复后重开两路，不使用 AGY。V1 结论、包计划与说明书阶段稿交接 S4，禁止提前签 AC-11/12、包验收表、模块总表或 S5 结项。

## 三、复验命令

在仓库根 PowerShell 运行。先记 HEAD、环境、快照输入哈希和 data 清单。测试沿用现有子进程夹具，临时目录隔离快照、资产和输出，记录脱敏启动参数、PID、模式和清理结果。新增测试节点名含 layer2 以便筛选。两路分开取证。以下每次失败即停该组并记录真实退出码。

```powershell
$py = '.\.venv\Scripts\python.exe'
$runner = 'tests/run_m4pkg1_tests.py'
git rev-parse HEAD
if ($LASTEXITCODE -ne 0) { throw '基线读取失败' }
# 在仓库根目录采集全仓状态，避免只看 data 漏掉其他目录的测试产物。
function Get-S3RepositoryStatus {
    $report = @(git status --short --ignored --untracked-files=all 2>&1)
    if ($LASTEXITCODE -ne 0 -or ($report | Where-Object { $_ -is [System.Management.Automation.ErrorRecord] -or $_ -match '^(warning|error|fatal):' })) {
        Write-Output $report
        throw '全仓状态不完整，停止签收'
    }
    'S3 repository status'
    $report
}
$beforeRepo = @(Get-S3RepositoryStatus)
Write-Output $beforeRepo
Write-Output 'C0 测试前 data 清单，归入本路 V1 证据 C0，空输出也记录'
git status --short --ignored --untracked-files=all -- data
if ($LASTEXITCODE -ne 0) { throw '测试前 data 清单读取失败' }
# 同一 PowerShell 会话贯穿 C0 和 H1。覆盖隐藏、忽略和未跟踪文件，无法读取时停止，记为缺证。
function Get-S3DataManifest {
    $root = Get-Item -LiteralPath './data' -Force -ErrorAction Stop
    if (!$root.PSIsContainer -or ($root.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'data 根目录不可核验' }
    'data/'
    foreach ($item in (Get-ChildItem -LiteralPath $root.FullName -Recurse -Force -ErrorAction Stop)) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw '需单独核验重解析点' }
        $name = $item.FullName.Substring($root.FullName.Length + 1)
        if ($item.PSIsContainer) { "D $name" }
        else {
            $digest = Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256 -ErrorAction Stop
            if (!$digest.Hash) { throw '文件哈希缺失' }
            "F $($digest.Hash) $name"
        }
    }
}
$beforeData = @(Get-S3DataManifest)
Write-Output $beforeData
# C1 默认
& $py $runner
if ($LASTEXITCODE -ne 0) { throw 'C1' }
# C2 全包严格
& $py $runner --strict-all
if ($LASTEXITCODE -ne 0) { throw 'C2' }
# C3 命中及无匹配
& $py $runner -k layer2
if ($LASTEXITCODE -ne 0) { throw 'C3 未命中' }
& $py $runner --filter __s3_nonexistent_case__
if ($LASTEXITCODE -eq 0) { throw 'C3 空筛选假绿' }
# C4 逐节点严格复核
& $py -m pytest -v -W error tests/m4/game_adapter
if ($LASTEXITCODE -ne 0) { throw 'C4' }
```

C1、C2、C3 正向、C4 均退出 0，零告警，有实际收集及执行。C3 负向须非零且日志证明仅因无匹配，解析失败不算。C2 与 C4 对照收集节点，含真实双模式，不能仅跑 layer2。全仓联动和六套上游回归仍按包验收 §三在 S4-B 执行。

## 四、H1 历史和范围审计

执行前后均查工作区、索引、未跟踪与忽略项。逐提交查改后还原、删改和重命名，逐块核实例外内容。仅净差异为空不足以通过。任一 Git 命令报错即停止判定。 C0、H1 各留一份完整清单。无法枚举或读取任何子项（包括 data/runtime）、哈希缺失或前置清单丢失，均记缺证，禁止签收。先在有读取权限且数据稳定的环境重取基线再重跑，严禁跳过拒绝访问项。

```powershell
$base = '8ec5f08'
$start = 'da30e4e'
$e0 = 'beee221774cdb4ee64fe922a2c7eb39eca65ab66'
foreach ($rev in @($base,$e0,$start)) {
    git merge-base --is-ancestor $rev HEAD
    if ($LASTEXITCODE -ne 0) { throw $rev }
    git log --full-history -m --name-status --no-renames --format='%H %s' "$rev..HEAD"
    if ($LASTEXITCODE -ne 0) { throw '历史读取失败' }
    git diff --name-status --no-renames $rev
    if ($LASTEXITCODE -ne 0) { throw '净差异读取失败' }
}
$sealed = @('mod','src/civ5_agent_console/mcp_server','src/civ5_agent_console/llm_gateway',
 'src/civ5_agent_console/orchestrator/foundation','src/civ5_agent_console/schemas',
 'src/civ5_agent_console/orchestrator/__init__.py','src/civ5_agent_console/orchestrator/ports.py',
 'pyproject.toml','docs/M4/docs/模块4设计说明.md',':(exclude)src/civ5_agent_console/schemas/orchestrator.py',
 ':(exclude)src/civ5_agent_console/mcp_server/_mock_v2_diplo.py')
$frozen = @('src/civ5_agent_console/schemas/orchestrator.py',
 'tests/m4/test_m4c0_orchestrator_schemas.py','tests/m4/foundation/test_media_asset_store.py',
 'docs/M4/docs/模块4内部接口说明.md','docs/M4/docs/模块4设计进度.md',
 'docs/M4/game_adapter/M4-Pkg1验收要求.md')
git diff "$base..$e0" -- @frozen
if ($LASTEXITCODE -ne 0) { throw '特批差异读取失败' }
function Assert-S3FrozenPaths([string]$anchor,[string[]]$paths) {
    git diff --exit-code $anchor -- @paths
    if ($LASTEXITCODE -ne 0) { throw '封版净差异' }
    $changes = @(git log --full-history -m --format='%H' "$anchor..HEAD" -- @paths)
    if ($LASTEXITCODE -ne 0 -or $changes.Count -ne 0) { throw '封版历史非空或读取失败' }
}
Assert-S3FrozenPaths $base $sealed
Assert-S3FrozenPaths $e0 $frozen

# 逐文件锁定获批提交和后续状态，避免封版例外变成持续修改许可。
function Assert-S3ApprovedPath([string]$path,[string]$approved,[string[]]$anchors) {
    git merge-base --is-ancestor $approved HEAD
    if ($LASTEXITCODE -ne 0) { throw "特批提交不是 HEAD 祖先或核验失败 $approved" }
    foreach ($anchor in $anchors) {
        $changes = @(git log --full-history -m --format='%H' "$anchor..HEAD" -- $path)
        if ($LASTEXITCODE -ne 0 -or $changes.Count -ne 1 -or $changes[0] -cne $approved) {
            throw "特批路径历史不符或读取失败 $anchor..HEAD $path"
        }
    }
    $later = @(git log --full-history -m --format='%H' "$approved..HEAD" -- $path)
    if ($LASTEXITCODE -ne 0 -or $later.Count -ne 0) { throw "特批路径存在后续历史或读取失败 $path" }
    git diff --exit-code "$approved..HEAD" -- $path
    if ($LASTEXITCODE -ne 0) { throw "特批路径存在后续净差异或读取失败 $path" }
    git diff --cached --exit-code $approved -- $path
    if ($LASTEXITCODE -ne 0) { throw "特批路径存在索引差异或读取失败 $path" }
    git diff --exit-code $approved -- $path
    if ($LASTEXITCODE -ne 0) { throw "特批路径存在工作区差异或读取失败 $path" }
    git show --no-renames $approved -- $path
    if ($LASTEXITCODE -ne 0) { throw "特批补丁读取失败 $path" }
}
$e3Protocol = '2d1c52d501553c88e63ba504456da89c1c953eea'
$e7MockDiplo = 'eb0386f51931fc4d962b3fa69c21c41da82c8fe3'
Assert-S3ApprovedPath -path 'src/civ5_agent_console/orchestrator/game_adapter/protocol.py' -approved $e3Protocol -anchors @($start)
Assert-S3ApprovedPath -path 'src/civ5_agent_console/mcp_server/_mock_v2_diplo.py' -approved $e7MockDiplo -anchors @($base)
# 实测测试文件在 S3 起点前无变更，因此同时锁定包基线和 S3 基线。
Assert-S3ApprovedPath -path 'tests/m2/test_m2v2_wpd_diplomacy.py' -approved $e7MockDiplo -anchors @($start,$base)
git diff --cached --name-status
if ($LASTEXITCODE -ne 0) { throw '索引读取失败' }
git diff --name-status
if ($LASTEXITCODE -ne 0) { throw '工作区差异读取失败' }
git status --short --untracked-files=all
if ($LASTEXITCODE -ne 0) { throw '未跟踪项读取失败' }
$afterRepo = @(Get-S3RepositoryStatus)
Write-Output $afterRepo
# 将全仓差异附在 H1，逐项说明来源。未解释的变动、越界改动或测试残留均阻断签收。
Compare-Object -ReferenceObject $beforeRepo -DifferenceObject $afterRepo -CaseSensitive -ErrorAction Stop
Write-Output 'H1 测试后 data 清单，归入本路 V1 证据 H1，与 C0 逐项核对'
git status --short --ignored --untracked-files=all -- data
if ($LASTEXITCODE -ne 0) { throw '测试后 data 清单读取失败' }
$afterData = @(Get-S3DataManifest)
Write-Output $afterData
$delta = @(Compare-Object -ReferenceObject $beforeData -DifferenceObject $afterData -CaseSensitive -ErrorAction Stop)
if ($delta.Count) { Write-Output $delta; throw 'data 路径或内容改变' }
git diff --exit-code $start -- data
if ($LASTEXITCODE -ne 0) { throw '原始数据差异' }
Get-FileHash -Algorithm SHA256 docs/M4/game_adapter/M4-Pkg1-S3*.md
```

- 8ec5f08 起只认包验收 §一白名单。S2-E0 六份例外仅限获批内容，唯一 schema 改动限 ShortCodeEntryDTO.entity_id 及校验注释，禁止排除整个 schemas。六份自 beee221 到 S3 结束均零净差异、零后续历史。S2-V1 既有特批不得沿用。
- 除下列两项已闭环特批，da30e4e 起仅允许新增 src/civ5_agent_console/orchestrator/game_adapter 下 Layer 2 Python 文件及调整该包 __init__.py、tests/m4/game_adapter 下新增专项 Python 测试、tests/run_m4pkg1_tests.py 必要登记、本文和配套台账，V1 另允许同目录 M4-Pkg1任务进度.md 与 M4-Pkg1功能与调用接口说明书.md 阶段稿。逐提交及工作区核对既有 S1/S2 源码、测试、文档不变。计划窗口仅两份新增文档。冻结后逐次复核验收哈希，已批准设计不得随台账更新漂移。
- `P1-CR-02` / `E3-protocol` 仅限 `src/civ5_agent_console/orchestrator/game_adapter/protocol.py` 在 `da30e4e..HEAD` 中的唯一获批提交 `2d1c52d501553c88e63ba504456da89c1c953eea`。保持 `McpToolCallOutcome` 原 8 个公开字段，仅增 `weakref_slot=True`、框架前拒弱引用凭证注册表及 `is_verified_framework_precheck_outcome` 核验所需最小实现。特批随 E3 签结关闭。
- `P1-CR-03` / `E7-mock-diplo` 仅限 `src/civ5_agent_console/mcp_server/_mock_v2_diplo.py` 与 `tests/m2/test_m2v2_wpd_diplomacy.py` 的唯一获批提交 `eb0386f51931fc4d962b3fa69c21c41da82c8fe3`。实现仅限 `propose_or_execute_deal` 询价零副作用并返回 `applied=False`，以及对应的回归断言。封版目录仅精确排除上述 MOCK 单文件，其余路径继续执行封版审计。特批随 E7 签结关闭。
- 两项特批均须核对获批提交的逐文件补丁及其后零历史、零净差异，严禁扩大例外至其他文件、提交或行为。
- 对照测试前后 data 全量清单及跟踪文件差异，未跟踪和忽略项均不得有测试残留。外置证据不得包含凭据。发现越界、漏审或清理失败均记录阻塞，禁止自行删除用户数据。

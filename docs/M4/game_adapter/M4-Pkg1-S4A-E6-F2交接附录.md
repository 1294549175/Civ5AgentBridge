# M4-Pkg1-S4A-E6 闭环交接附录 — 会话包 F2

## 索引目录

| 章节 | 内容概要 | 对应交接正文引用 |
| :---: | :--- | :--- |
| **§A1** | 关键提交哈希、分支、版本基线与 `$s4aCand` 锚点 | 头部基线 / §3 下一包入口 |
| **§A2** | 变更文件清单、符号级改动摘要与新增测试节点名 | §1 变更摘要 |
| **§A3** | 回归命令原文、退出码、计数明细与仓外证据路径/SHA-256 | §2 门禁结果摘要 |
| **§A4** | 边缘场景排查记录、异议复核与补充说明 | §3 遗留风险 |

---

## §A1 关键哈希与版本基线

* **工作分支**：`ai/s4a-e6-f2`（分叉自 `main` 的 `7d7903c7ba71b0a4d0606b87924b0f95191d8971`）。
* **本包已落盘提交链**（F2-3 复核基线 HEAD 为 `09e0048caa5b3ede4d3590f7e8dbe37b161500a0`）：
  * `dbbb8e6 [plan:F2-0] 拆分为3段(F2-1 通道A非写8项, F2-2 通道A写通道6项, F2-3 汇总门禁与交接文档)，均由codex/gpt-6.3-astra medium执行+异构只读验收`
  * `30feb92 [exec-L2:F2-1] 闭环E6-OBS-03.1~03.8通道A非写8项并补齐单测`
  * `2f445e2 [verify:F2-1] PASS @30feb92`
  * `41afc7e [exec-L2:F2-2] 闭环E6-OBS-04.1~04.6通道A写通道6项文档与注释精确化`
  * `09e0048 [verify:F2-2] PASS @41afc7e`
* **结项提交取值**：F2-3 交接与验收提交以签结后 `git log --oneline 7d7903c..HEAD` 为准，主调验收后合并回 `main`。
* **候选版锚点**：原 `$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`｜新 `$s4aCand = 待 F4 重冻`。
* **冻结验收文档 SHA-256 核对**：`4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`（匹配 `YES`）。

## §A2 变更文件与符号清单

`7d7903c..09e0048` 共 16 文件（14 源码 + 2 测试），合计 `+218/-28`。各源码行的 03.1 或 04.1 均指模块头职责与依赖红线。

| 文件路径（相对 `Civ5AgentBridge/`） | 变更类型 | 对应问题编号 | 修改/新增符号与行数概要（`+X/-Y`） |
| :--- | :---: | :---: | :--- |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_adapter.py` | 改文档 | `E6-OBS-03.1` | 工厂与三端口装配的模块依赖红线（`+6/-0`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_blockers.py` | 改代码及文档 | `E6-OBS-03.1`、`E6-OBS-03.3`、`E6-OBS-03.4` | `resolve_blocker_entity_ref` 缩小回退范围，`deduplicate_blockers` 说明浅拷贝（`+14/-3`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_entities.py` | 改文档 | `E6-OBS-03.1`、`E6-OBS-03.2` | `record_confirmed_upgrade` 说明缺 `unit_after` 或 `upgraded_unit_id` 时单次补读（`+13/-2`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_snapshots.py` | 改文档 | `E6-OBS-03.1`、`E6-OBS-03.5` | `SnapshotOperations.load_turn_snapshot` 说明切分支与既有 READY 回执例外（`+13/-2`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_state.py` | 改文档 | `E6-OBS-03.1` | 共享操作边界、对局身份与短码发布权限的依赖红线（`+8/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_tactical.py` | 改文档 | `E6-OBS-03.1` | 同步委托、战术候选与路径预演的依赖红线（`+6/-0`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_tail_payloads.py` | 改代码及文档 | `E6-OBS-03.1`、`E6-OBS-03.7`、`E6-OBS-03.8` | 新增 `TAIL_WAIT_TRANSPORT_MARGIN_SEC`，`validate_tail_arguments` 预检余量，`build_diplo_prompt_context` 说明标识来源（`+19/-2`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_tail_reads.py` | 改代码及文档 | `E6-OBS-03.1`、`E6-OBS-03.7`、`E6-OBS-03.8` | `wait_once_in_operation` 导入复用共享余量，`read_baseline_in_operation` 标明 `turn_overview_auto_seq`（`+16/-5`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_tail_sync.py` | 改文档 | `E6-OBS-03.1`、`E6-OBS-03.5`、`E6-OBS-03.6` | `end_turn_and_wait_sync` 说明重复请求，`_run_in_operation` 和 `_recheck_blocked_baseline_in_operation` 说明重扫顺序（`+21/-4`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_write_confirm.py` | 改文档 | `E6-OBS-04.1`、`E6-OBS-04.2`、`E6-OBS-04.5` | `WriteDispatchRequest` 说明入参隔离，`WriteExecutionResult` 区分两种返回值与故障异常（`+14/-2`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_write_exec.py` | 改文档 | `E6-OBS-04.1` | 原子写回执、实际观测与两阶段确认编排的依赖红线（`+9/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_write_faults.py` | 改文档及注释 | `E6-OBS-04.1`、`E6-OBS-04.3`、`E6-OBS-04.4`、`E6-OBS-04.6` | `WriteSettlementVerdict` 说明出站副本，`KNOWN_HIGH_RISK_DOMAINS` 注释标明基数，`collect_state_secrets` 明确过滤空白（`+13/-4`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_write_params_core.py` | 改文档 | `E6-OBS-04.1` | 单位、城市与科技政策参数离线核对的依赖红线（`+9/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_write_params_domains.py` | 改文档 | `E6-OBS-04.1` | 宗教、外交与世界系统参数分发的依赖红线（`+9/-1`） |
| `tests/m4/game_adapter/test_layer2_blockers.py` | 尾部补测 | `E6-OBS-03.3` | 覆盖不可用时回退原生编号和其他故障对象原样透传（`+27/-0`） |
| `tests/m4/game_adapter/test_layer2_tail_payloads.py` | 尾部补测 | `E6-OBS-03.7` | 覆盖最大有限值拒绝与其前驱值接受（`+21/-0`） |

* **新增测试节点清单（共 `N_F2 = 4` 项，纯尾部追加）**：
  * `tests/m4/game_adapter/test_layer2_blockers.py::test_blocker_entity_ref_unavailable_returns_raw_id`
  * `tests/m4/game_adapter/test_layer2_blockers.py::test_blocker_entity_ref_propagates_other_cache_fault`
  * `tests/m4/game_adapter/test_layer2_tail_payloads.py::test_validate_tail_arguments_rejects_max_float_before_submission`
  * `tests/m4/game_adapter/test_layer2_tail_payloads.py::test_validate_tail_arguments_accepts_max_float_predecessor`

## §A3 回归命令与证据摘要

仓外日志根目录为 `C:\Users\Chen\AppData\Local\Temp\civ5-f2-3-a33b0dd952b748a9b55026facc768057`。表内文件名均相对此目录，哈希算法为 SHA-256。

| 序号 | 门禁项 | 执行命令（关键参数） | 退出码 | 关键计数 / 耗时 | 仓外日志及 SHA-256 |
| :---: | :--- | :--- | :---: | :--- | :--- |
| 1 | 通道 A 14 文件回归 | `pytest -p no:cacheprovider -v -W error` | 0 | `1227 passed / 0 failed / 0 warnings`，122.52 s | `pytest.log`<br>`DB3F1E5A26DF7B0884DA61A20E8B22B84E764701CBFFCCBCFEFDF60C59584BE7` |
| 2 | 当前收集 | `pytest --collect-only -q` | 0 | 1227 节点，1.25 s | `collect.log`<br>`9BF2403A823A89C3A91660FC87B059945EED383D813A34A4AD60FF508117ABD2` |
| 3 | 基线收集 | `git archive 7d7903c` 后在仓外对相同 14 文件执行收集 | 0 | 1223 节点，3.61 s | `base.log`<br>`51FE4E4D2FFBC8076E85A5F9A1326DF46B32ABD51E15676ED9F0FDDEE25B852E` |
| 4 | 节点对账 | `Compare-Object -CaseSensitive` | 0 | 仅新增 4，移除 0，`1227 = 1223 + 4` | `nodes.log`<br>`282DAC8E645EA2DA876A98EF8798EB4B84C62A7516AB4DB99C156F1DB3456D8F` |
| 5 | AST、前缀及模块头 | `_audit_game_adapter_ast(check_runner_docstring=True)`、`startswith`、`ast.dump` | 0 | `(12, 0, [])`，前缀 2/2，模块头 14/14，写模块可执行 AST 一致 5/5 | `audit.log`<br>`7D8A9F7318A524B0B54FC6D30211C8A119E1D46566B752C8D346666E75A2DFA2` |
| 6 | 回归前快照 | 冻结哈希、文件数、进程、工作区 | 0 | 51 个测试文件，工作区 0 条 | `before.log`<br>`293050BE17ABCFC674CA80B7DE51F0C55ACF1D9683FD4AA4A61DAC0D98C378C0` |
| 7 | 回归后快照与 Git 核验 | 同上，另查 `diff --check`、`diff --numstat`、`log` | 0 | 无空白错误，16 文件，5 提交，工作区 0 条 | `after.log`<br>`B9E63C6C250FC73660244A1EAE7A36FEC25224C385A13BDD15722E236A28D3D1` |

以下命令从仓库根目录执行。复跑时将 `$Evidence` 换成新的仓外目录，保留本次证据。

```powershell
$ErrorActionPreference = 'Stop'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$Evidence = 'C:\Users\Chen\AppData\Local\Temp\civ5-f2-3-a33b0dd952b748a9b55026facc768057'
$t = 'tests/m4/game_adapter'
$py = (Resolve-Path .venv/Scripts/python.exe).Path
$Files = @(Get-ChildItem "$t/test_layer2_blockers.py","$t/test_layer2_tail_*.py","$t/test_layer2_t1_public_tail.py","$t/test_layer2_write_*.py","$t/test_layer2_t1_public_write_*.py","$t/test_layer2_t2_snapshot_switch.py","$t/test_layer2_t1_bundle_entities.py" | Sort-Object Name | ForEach-Object { "$t/$($_.Name)" })
if ($Files.Count -ne 14) { throw 'file count' }

New-Item -ItemType Directory $Evidence | Out-Null
& {
$items = Get-ChildItem data -Recurse -File -Force
$items.Count
($items | Measure-Object Length -Sum).Sum
($items | Sort-Object LastWriteTime -Descending)[0].LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss zzz')
(Get-ChildItem "$t/test_*.py").Count
(Get-FileHash docs/M4/game_adapter/M4-Pkg1-S4A验收要求.md -Algorithm SHA256).Hash
Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and ($_.Name + ' ' + $_.CommandLine) -match 'civ5-mcp|mcp_server' } | Select-Object ProcessId,Name,@{n='Matches';e={ [regex]::Matches($_.CommandLine,'.{0,18}(?:civ5-mcp|mcp_server).{0,12}').Value -join ',' }} | Format-List
git status --short --untracked-files=all
} > "$Evidence/before.log"
& $py -B -m pytest -p no:cacheprovider -v -W error "--basetemp=$Evidence/pytest-temp" @Files *> "$Evidence/pytest.log"
$LASTEXITCODE
& $py -B -m pytest -p no:cacheprovider --collect-only -q "--basetemp=$Evidence/collect-temp" @Files *> "$Evidence/collect.log"
$LASTEXITCODE

git archive --format=zip --output="$Evidence/base.zip" 7d7903c src tests pyproject.toml
& $py -B -m zipfile -e "$Evidence/base.zip" "$Evidence/base"
Push-Location "$Evidence/base"
$oldPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = "$PWD/src"
    & $py -B -m pytest -p no:cacheprovider --collect-only -q "--basetemp=$Evidence/base-temp" @Files *> "$Evidence/base.log"
    $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $oldPath
    Pop-Location
}

@'
import ast, runpy, subprocess
from pathlib import Path
audit = runpy.run_path("tests/run_m4pkg1_tests.py")["_audit_game_adapter_ast"]
result = audit(check_runner_docstring=True)
print(result)
assert result == (12, 0, [])
def git(*args):
    return subprocess.check_output(["git", *args])
for stem in ("blockers", "tail_payloads"):
    name = f"tests/m4/game_adapter/test_layer2_{stem}.py"
    old = git("cat-file", "--filters", f"7d7903c:{name}")
    new = Path(name).read_bytes()
    assert new.startswith(old)
    assert git("show", f"HEAD:{name}").startswith(git("show", f"7d7903c:{name}"))
    print(name, len(old), len(new), len(new)-len(old))
def executable(source):
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(node) is not None:
            node.body.pop(0)
    return ast.dump(tree)
paths = git("diff", "--name-only", "7d7903c", "--", "src").decode().splitlines()
writes = [p for p in paths if "/layer2_write_" in p]
assert len(paths) == 14 and len(writes) == 5
for p in paths:
    source = Path(p).read_bytes()
    header = ast.get_docstring(ast.parse(source))
    print(Path(p).name, header.splitlines()[0])
    assert "依赖红线" in header
    if p in writes:
        assert "HighRiskGrantDTO" in header
        assert executable(source) == executable(git("show", f"7d7903c:{p}"))
'@ | & $py -B - *> "$Evidence/audit.log"
$LASTEXITCODE

$old = @(Get-Content "$Evidence/base.log" | Where-Object { $_ -like 'tests/*::*' })
$new = @(Get-Content "$Evidence/collect.log" | Where-Object { $_ -like 'tests/*::*' })
Compare-Object $old $new -CaseSensitive | ForEach-Object { "$($_.SideIndicator) $($_.InputObject)" } > "$Evidence/nodes.log"
& {
$items = Get-ChildItem data -Recurse -File -Force
$items.Count
($items | Measure-Object Length -Sum).Sum
($items | Sort-Object LastWriteTime -Descending)[0].LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss zzz')
(Get-ChildItem "$t/test_*.py").Count
(Get-FileHash docs/M4/game_adapter/M4-Pkg1-S4A验收要求.md -Algorithm SHA256).Hash
Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and ($_.Name + ' ' + $_.CommandLine) -match 'civ5-mcp|mcp_server' } | Select-Object ProcessId,Name,@{n='Matches';e={ [regex]::Matches($_.CommandLine,'.{0,18}(?:civ5-mcp|mcp_server).{0,12}').Value -join ',' }} | Format-List
git status --short --untracked-files=all
git diff --check 7d7903c
$LASTEXITCODE
git diff --numstat 7d7903c
$LASTEXITCODE
git log --oneline 7d7903c..HEAD
$LASTEXITCODE
git status --short --untracked-files=all
$LASTEXITCODE
} > "$Evidence/after.log"
Get-FileHash "$Evidence/*.log" -Algorithm SHA256 | ForEach-Object { "$($_.Hash) $(Split-Path $_.Path -Leaf)" }
```

* **环境洁净复核**：`data/` 前后均为 263 文件、3,655,475 B，最新修改时间均为 `2026-12-11 08:29:19 +08:00`。冻结文档磁盘哈希前后均匹配 §A1，测试文件 51→51，独立 MCP 进程 0→0，交接落盘前受审区 `??` = `0`。`H1` 留待 F4 重冻新 `$s4aCand` 后执行。

## §A4 细节排查与补充说明

* **入口校验（03.7）**：`TailSyncOperations.__init__` 也通过 `validate_tail_arguments` 初始化 `heartbeat_poll_interval_sec`，故同样拒绝无法预留有限余量的极端轮询间隔。入口和等待层共用 2 秒余量，取加余量结果与朝正无穷的下一个浮点数中的较大值。`sys.float_info.max` 被拒绝，其前驱仍可用。两条新增用例直接覆盖校验函数，初始化路径经调用点复核。
* **豁免与 AST（04.4）**：`KNOWN_HIGH_RISK_DOMAINS` 仍从 `HighRiskDomainEnum` 生成，仅补注释。既有 `test_layer2_write_faults_constants_and_unresolved_record` 同时核对集合和基数 8，未新增导入期断言。剔除 docstring、忽略行列位置后，5 个写模块相对基线的可执行 AST 零变化。
* **模块头人工复核（03.1、04.1）**：逐一核对 9 个非写与 5 个写模块的职责、禁导清单以及动态导入、标准输出和 PIL 限制。5 个写模块还明确禁止引入 `HighRiskGrantDTO`，并禁止耦合授权记账或确认预览漂移比对。
* **字节前缀**：`core.autocrlf=true`，按检出过滤规则对比磁盘字节，阻塞测试由 40,941 B 增至 42,164 B（+1,223 B），收尾载荷测试由 29,298 B 增至 30,237 B（+939 B）。另以 Git 对象原始字节独立核对，均为纯尾部追加。
* **进程复核**：两次宽匹配均仅命中 `codex.exe`（PID 24100）的 `mcp_servers.codex_app` 配置字段，无独立 `civ5-mcp` 或 `mcp_server` 服务入口。

# M4-Pkg1-S4A-E6 闭环交接附录 — 会话包 F3

## 索引目录

| 章节 | 内容概要 | 对应交接正文引用 |
| :---: | :--- | :--- |
| **§A1** | 关键提交哈希、分支、版本基线与 `$s4aCand` 锚点 | 头部基线 / §3 下一包入口 |
| **§A2** | 变更文件清单、符号级改动摘要与新增测试节点名 | §1 变更摘要 |
| **§A3** | 回归命令原文、退出码、计数明细与仓外证据路径/SHA-256 | §2 门禁结果摘要 |
| **§A4** | 边缘场景排查记录、异议复核与补充说明 | §3 遗留风险 |

---

## §A1 关键哈希与版本基线

* **工作分支**：`ai/s4a-e6-f3`（分叉自 `main` 的 `3478b4ef62428711c9505b0b986c231961a30a2c`）。
* **本包已落盘提交链**（F3-3 复核基线 HEAD 为 `e96db4a4e21ea985edf7a3ed3dabe2df99cf3c13`）：
  * `673d402 [plan:F3-0] 拆分为3段(F3-1 核心2项改代码补测及2文件文档, F3-2 其余6文件模块头与文档, F3-3 14文件汇总门禁与交接文档)，均由codex/gpt-6.3-astra medium执行+异构只读验收`
  * `54b14eb [exec-L2:F3-1] 闭环E6-OBS-05.3`05.7及2文件模块头并补齐通道B单测`
  * `ba203a2 [verify:F3-1] PASS @54b14eb`
  * `986fc9e [exec-L2:F3-2] 闭环E6-OBS-05.1剩余6文件模块头与05.2只读询价措辞`
  * `e96db4a [verify:F3-2] PASS @986fc9e`
* **结项提交取值**：F3-3 交接与验收提交以签结后 `git log --oneline 3478b4e..HEAD` 为准，主调验收后合并回 `main`。
* **候选版锚点**：原 `$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`｜新 `$s4aCand = 待 F4 重冻`。
* **冻结验收文档 SHA-256 核对**：`4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`（匹配 `YES`）。

## §A2 变更文件与符号清单

`3478b4e..e96db4a` 共 10 文件（8 源码 + 2 测试），合计 `+270/-13`。05.1 均指模块头的只读职责与依赖红线。

| 文件路径（相对 `Civ5AgentBridge/`） | 变更类型 | 对应问题编号 | 修改/新增符号与行数概要（`+X/-Y`） |
| :--- | :---: | :---: | :--- |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_deal_eval.py` | 改文档 | `E6-OBS-05.1` | 单次询价与只读结算核验（`+9/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_deal_eval_params.py` | 改文档 | `E6-OBS-05.1`、`E6-OBS-05.2` | 下行前强制只询价并剥离确认令牌（`+9/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_local_map.py` | 改文档 | `E6-OBS-05.1` | 局部图校验与感知层渲染委托（`+9/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_read_catalog.py` | 改文档 | `E6-OBS-05.1` | 原生工具目录与参数规则（`+9/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_read_params.py` | 改文档 | `E6-OBS-05.1` | 参数校验与己方实体解析（`+9/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_read_payloads.py` | 改代码及文档 | `E6-OBS-05.1`、`E6-OBS-05.5`、`E6-OBS-05.6` | `project_native_result` 拒绝冲突字段，限定 `_strip_operational_keys` 用途（`+17/-2`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_read_results.py` | 改文档 | `E6-OBS-05.1` | 回执构造与出站脱敏（`+9/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/layer2_read_tools.py` | 改代码及文档 | `E6-OBS-05.1`、`E6-OBS-05.3`、`E6-OBS-05.4`、`E6-OBS-05.7` | 新增 `_clone_native_read_arguments`，`ReadOnlyToolOperations.invoke_tool` 入锁前克隆并说明异常边界，`__init__` 标明扩展条件（`+86/-5`） |
| `tests/m4/game_adapter/test_layer2_read_payloads.py` | 尾部补测 | `E6-OBS-05.5` | `test_ok_rejects_conflicting_fields` 覆盖三种假值冲突（`+8/-0`） |
| `tests/m4/game_adapter/test_layer2_read_tools.py` | 尾部补测 | `E6-OBS-05.4` | `_assert_invalid_read_payload` 及参数化用例覆盖拷贝钩子、容器、深度与共享引用（`+105/-0`） |

* **新增测试节点清单（共 `N_F3 = 30` 项，纯尾部追加）**：
  * `tests/m4/game_adapter/test_layer2_read_payloads.py::test_ok_rejects_conflicting_fields[confirm_required]`
  * `tests/m4/game_adapter/test_layer2_read_payloads.py::test_ok_rejects_conflicting_fields[read_only_blocked]`
  * `tests/m4/game_adapter/test_layer2_read_payloads.py::test_ok_rejects_conflicting_fields[tool_error]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_never_calls_deepcopy[converts]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_never_calls_deepcopy[uncopyable]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_tuple_before_dispatch[get_turn_overview]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_tuple_before_dispatch[evaluate_diplomatic_deal]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_tuple_before_dispatch[inspect_local_map]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[proxy]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[nan]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[inf]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[-inf]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[key]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[cycle]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[depth]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[mapping]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[root_dict]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[dict]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[list]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[str]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[int]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[float]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[str_key]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_rejects_non_json[broken_proxy]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_clones_proxy_dag_at_depth_limit`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_validates_depth_limit[True]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_validates_depth_limit[False]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_validates_depth_limit[-1]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_validates_depth_limit[1.5]`
  * `tests/m4/game_adapter/test_layer2_read_tools.py::test_read_payload_validates_depth_limit[None]`

## §A3 回归命令与证据摘要

仓外日志根目录为 `C:\Users\Chen\AppData\Local\Temp\civ5-f3-3-1a49d6825c054018a2d47433acd531cd`。表内文件名均相对此目录，哈希算法为 SHA-256。

| 序号 | 门禁项 | 执行命令（关键参数） | 退出码 | 关键计数 / 耗时 | 仓外日志及 SHA-256 |
| :---: | :--- | :--- | :---: | :--- | :--- |
| 1 | 通道 B 14 文件回归 | `pytest -p no:cacheprovider -v -W error` | 0 | 780 passed / 0 failed / 0 warnings，93.74 s | `pytest.log`<br>`AFEBFF04E0A1B6FC11B90B6F5FDFA98B89BA0AFF42358A3CD89B130DDCBA8454` |
| 2 | 当前收集 | `pytest --collect-only -q` | 0 | 780 节点，1.25 s | `collect.log`<br>`D2EB650D8A71BF8B064E430D73D06CAD935248D7E7261CBDFE5DB0026AFF51A8` |
| 3 | 基线收集 | `git archive 3478b4e 后在仓外收集` | 0 | 750 节点，3.73 s | `base.log`<br>`A8765C1CD3171E47768A4C6D8CD7003BF5A3EF03B1627A03186CA0465F2A1305` |
| 4 | 节点对账 | `Compare-Object -CaseSensitive` | 0 | 同一组 14 文件，移除 0，新增 27 + 3，780 = 750 + 30 | `nodes.log`<br>`4ECAD496B8B2747807B0578E37500654EAB39E022E6742B292E77C600E142DA2` |
| 5 | AST 与字节前缀 | `_audit_game_adapter_ast(check_runner_docstring=True)、startswith、ast.dump` | 0 | (12, 0, [])，前缀 2/2，模块头 8/8，仅改模块头 6/6 | `audit.log`<br>`438997394098BB1ADCAD280B25BA2FBD10C702BADE76617DCAB1664300E68581` |
| 6 | 回归前快照 | `Get-F3Snapshot` | 0 | 测试文件 51，工作区 0 条 | `before.log`<br>`293050BE17ABCFC674CA80B7DE51F0C55ACF1D9683FD4AA4A61DAC0D98C378C0` |
| 7 | 回归后快照与 Git 核验 | `Get-F3Snapshot、git diff、git log、git status` | 0 | 无空白错误，10 文件，5 提交，工作区 0 条 | `after.log`<br>`0A25B7B8912D28A69FA1951B9EFE0385E7ADDD87DF738C1F19DA230FBE3056E0` |

以下命令从仓库根目录执行。按复跑顺序汇列，复跑自动创建新的仓外证据目录。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$Evidence = Join-Path $env:TEMP ("civ5-f3-3-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $Evidence | Out-Null
$Evidence
$t = 'tests/m4/game_adapter'
$py = (Resolve-Path .venv/Scripts/python.exe).Path
$Files = @(Get-ChildItem "$t/test_layer2_read_*.py","$t/test_layer2_e6_*.py","$t/test_layer2_e7_*.py","$t/test_layer2_t1_public_read_*.py","$t/test_layer2_t2_read_isolation.py" | Sort-Object Name | ForEach-Object { "$t/$($_.Name)" })
if ($Files.Count -ne 14) { throw 'file count' }
$Files
function Get-F3Snapshot {
    $items = Get-ChildItem data -Recurse -File -Force
    $items.Count
    ($items | Measure-Object Length -Sum).Sum
    ($items | Sort-Object LastWriteTime -Descending)[0].LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss zzz')
    (Get-ChildItem "$t/test_*.py").Count
    (Get-FileHash docs/M4/game_adapter/M4-Pkg1-S4A验收要求.md -Algorithm SHA256).Hash
    Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and ($_.Name + ' ' + $_.CommandLine) -match 'civ5-mcp|mcp_server' } | Select-Object ProcessId,Name,@{n='Matches';e={ [regex]::Matches($_.CommandLine,'.{0,18}(?:civ5-mcp|mcp_server).{0,12}').Value -join ',' }} | Format-List
    git status --short --untracked-files=all
}
Get-F3Snapshot > "$Evidence/before.log"
Get-Content "$Evidence/before.log"
& $py -B -m pytest -p no:cacheprovider -v -W error "--basetemp=$Evidence/pytest-temp" @Files *> "$Evidence/pytest.log"
$LASTEXITCODE
& $py -B -m pytest -p no:cacheprovider --collect-only -q "--basetemp=$Evidence/collect-temp" @Files *> "$Evidence/collect.log"
$LASTEXITCODE
git archive --format=zip --output="$Evidence/base.zip" 3478b4e src tests pyproject.toml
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
for stem in ("read_tools", "read_payloads"):
    name = f"tests/m4/game_adapter/test_layer2_{stem}.py"
    old = git("cat-file", "--filters", f"3478b4e:{name}")
    new = Path(name).read_bytes()
    assert new.startswith(old)
    assert git("show", f"HEAD:{name}").startswith(git("show", f"3478b4e:{name}"))
    print(name, len(old), len(new), len(new)-len(old))
paths = git("diff", "--name-only", "3478b4e", "--", "src").decode().splitlines()
assert len(paths) == 8
for p in paths:
    tree = ast.parse(Path(p).read_bytes())
    header = ast.get_docstring(tree)
    assert "依赖红线" in header and "零游戏写入" in header
    print(Path(p).name, header.splitlines()[0])
    if Path(p).stem not in ("layer2_read_tools", "layer2_read_payloads"):
        old_tree = ast.parse(git("show", f"3478b4e:{p}"))
        assert ast.dump(tree.body[0]) != ast.dump(old_tree.body[0])
        tree.body.pop(0)
        old_tree.body.pop(0)
        assert ast.dump(tree) == ast.dump(old_tree)
'@ | & $py -B - *> "$Evidence/audit.log"
$LASTEXITCODE

$old = @(Get-Content "$Evidence/base.log" | Where-Object { $_ -like 'tests/*::*' })
$new = @(Get-Content "$Evidence/collect.log" | Where-Object { $_ -like 'tests/*::*' })
foreach ($set in @($old,$new)) {
    $paths = @($set | ForEach-Object { ($_ -split '::')[0] } | Sort-Object -Unique)
    if (Compare-Object $Files $paths -CaseSensitive) { throw 'file mismatch' }
}
$delta = @(Compare-Object $old $new -CaseSensitive)
$delta | ForEach-Object { "$($_.SideIndicator) $($_.InputObject)" } > "$Evidence/nodes.log"
if ($delta.Count -ne 30 -or ($delta | Where-Object { $_.SideIndicator -ne '=>' -or $_.InputObject -cnotmatch '^tests/m4/game_adapter/test_layer2_read_(tools|payloads)\.py::' })) { throw 'node mismatch' }
$old.Count
$new.Count
& {
    Get-F3Snapshot
    git diff --check 3478b4e
    $LASTEXITCODE
    git diff --numstat 3478b4e
    $LASTEXITCODE
    git log --oneline 3478b4e..HEAD
    $LASTEXITCODE
    git status --short --untracked-files=all
    $LASTEXITCODE
} > "$Evidence/after.log"
Get-FileHash "$Evidence/*.log" -Algorithm SHA256 | ForEach-Object { "$($_.Hash) $(Split-Path $_.Path -Leaf)" }
```

* **环境洁净复核**：`data/` 前后均为 263 文件、3,655,475 B，最新修改时间均为 `2026-12-11 08:29:19 +08:00`。冻结文档磁盘哈希前后均匹配 §A1，测试文件 51→51，独立 MCP 进程 0→0，交接落盘前受审区 `??` = `0`。`H1` 留待 F4 重冻新 `$s4aCand` 后执行。

## §A4 细节排查与补充说明

* **深度与克隆（05.4）**：与 `ensure_pure_json_payload` 的容器深度判据一致。根深度 0，默认上限 128，第 127 层容器可含第 128 层标量，第 128 层容器拒绝。仅根映射允许 `MappingProxyType`。当前路径上的重复容器判环，合法 DAG 的共享字典和列表按出现位置独立克隆并保持顺序。
* **拒绝边界（05.4）**：`get_turn_overview` 与两项扩展均在入锁和下行前拒绝 `tuple`。自定义 `__deepcopy__` 无论能转换还是会抛错都未触发。非法载荷返回 `INVALID_PAYLOAD`，`is_infra_fault=False`。
* **假值防御（05.5）**：在完整 `OK` 载荷上分别置 `confirm_required`、`read_only_blocked`、`tool_error` 为 `False`。三例均由 `is not None` 判为协议故障。
* **字节前缀**：`core.autocrlf=true`。按检出过滤规则核对，工具测试 25,815→30,565 B（+4,750 B），载荷测试 22,526→22,925 B（+399 B）。Git 对象原始字节也逐一核对，均仅尾部追加。
* **进程复核**：前后宽匹配均仅命中 `codex.exe`（PID 24100）的 `mcp_servers.codex_app` 配置字段，无独立服务入口。
* **F4 计数基准**：`N_F1 = 16`、`N_F2 = 4`、`N_F3 = 30`，累计 `N_fix = 50`。51 文件预期 `3756 + 16 + 4 + N_F3 = 3776 + N_F3 = 3806`，由 F4 核验 C1/C2/C4 六方向零差集。

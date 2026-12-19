# M4-Pkg1-S4A-E6 闭环交接附录 — 会话包 F1

## 索引目录

| 章节 | 内容概要 | 对应交接正文引用 |
| :---: | :--- | :--- |
| **§A1** | 关键提交哈希、分支、版本基线与 `$s4aCand` 锚点 | 头部基线 / §3 下一包入口 |
| **§A2** | 变更文件清单、符号级改动摘要与新增测试节点名 | §1 变更摘要 |
| **§A3** | 回归命令原文、退出码、计数明细与仓外证据路径/SHA-256 | §2 门禁结果摘要 |
| **§A4** | 边缘场景排查记录、异议复核与补充说明 | §3 遗留风险 |

---

## §A1 关键哈希与版本基线

* **工作分支**：`ai/s4a-e6-fix`（分叉自 `835c0ddbdf680e0f2927a6d3fdb3539f7184b7b1`）。
* **本包已落盘提交链**（F1-3 复核基线 HEAD 为 `4985058c113695182338a3a64ca0c8611c84230a`）：
  * `a35065a [plan:F1-0] 拆分为3段(F1-1 L0两项, F1-2 L1五项, F1-3 交接文档与附录)，均由L2执行+异构验收`
  * `d63bf31 [exec-L2:F1-1] 闭环E6-OBS-01.1参数校验与01.2协议脱敏文档并补齐L0单测`
  * `aef583a [verify:F1-1] PASS @d63bf31`
  * `68bb97b [exec-L2:F1-2] 闭环E6-OBS-02.1视口映射冻结与02.2-02.5文档精确化并补齐L1单测`
  * `4985058 [verify:F1-2] PASS @68bb97b`
* **结项提交取值**：编写本附录时，F1-3 交接文档提交和 `[verify:F1-3]` 签结提交尚未生成，提交后以 `git log --oneline 835c0dd..HEAD` 实值为准。
* **候选版锚点**：原 `$s4aCand = 44d0d63dc5583fade1c84500dfae0cc45e48d3c2`｜新 `$s4aCand = 待 F4 重冻`。
* **冻结验收文档 SHA-256 核对**：`4B38C376E686075E254818829409E175D0B62B4F77E401F7E4C0380BF726D54A`（匹配 `YES`）。

## §A2 变更文件与符号清单

| 文件路径（相对 `Civ5AgentBridge/`） | 变更类型 | 对应问题编号 | 修改/新增符号与行数概要（`+X/-Y`） |
| :--- | :---: | :---: | :--- |
| `src/civ5_agent_console/orchestrator/game_adapter/config.py` | 改代码 | `E6-OBS-01.1` | `StdioTransportConfig.__post_init__` 校验 `args` 容器（`+3/-2`） |
| `src/civ5_agent_console/orchestrator/game_adapter/protocol.py` | 改文档 | `E6-OBS-01.2` | `unpack_mcp_tool_result` 说明脱敏与保留边界（`+3/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/hex_geometry.py` | 改代码 | `E6-OBS-02.1` | `ViewportTransform.__post_init__` 校验、复制并冻结两张映射（`+13/-0`） |
| `src/civ5_agent_console/orchestrator/game_adapter/short_codes.py` | 改文档 | `E6-OBS-02.2` | `StickyShortCodeResolver.format_index_markdown` 说明活跃索引和永久占号间隙（`+4/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/map_renderer.py` | 改文档 | `E6-OBS-02.3` | `render_map` 说明徽标像素贡献和 `_unbadged_entries` 两个发布分支（`+4/-1`） |
| `src/civ5_agent_console/orchestrator/game_adapter/perception.py` | 改文档 | `E6-OBS-02.4`、`E6-OBS-02.5` | `PerceptionService` 说明 `_picture` 的 `put_png` 副作用，`inspect_local_map` 说明默认零游戏会话往返与资产写入（`+9/-2`） |
| `tests/m4/game_adapter/test_layer0_config_protocol.py` | 尾部补测 | `E6-OBS-01.1` | `test_stdio_rejects_invalid_args_container_without_leaking_values`、`test_stdio_freezes_string_sequences_as_args_tuple`（`+37/-0`） |
| `tests/m4/game_adapter/test_layer1_renderer_legend.py` | 尾部补测 | `E6-OBS-02.1` | `test_viewport_transform_freezes_mapping_copies`、`test_viewport_transform_rejects_non_mapping`、`test_build_viewport_preserves_wrapped_coordinate_mappings`（`+56/-0`） |
| `docs/M4/game_adapter/M4-Pkg1-S4A-E6-F1交接.md` | 新建交接 | `E6-OBS-01.1~01.2`、`E6-OBS-02.1~02.5` | 覆盖、门禁和 F2 入口（`+30/-0`） |
| `docs/M4/game_adapter/M4-Pkg1-S4A-E6-F1交接附录.md` | 新建附录 | `E6-OBS-01.1~01.2`、`E6-OBS-02.1~02.5` | §A1~§A4 证据和排查记录（`+115/-0`） |

* **新增测试节点清单（共 `N_F1 = 16` 项，纯尾部追加）**：
  * `tests/m4/game_adapter/test_layer0_config_protocol.py::test_stdio_rejects_invalid_args_container_without_leaking_values[none]`
  * `tests/m4/game_adapter/test_layer0_config_protocol.py::test_stdio_rejects_invalid_args_container_without_leaking_values[integer]`
  * `tests/m4/game_adapter/test_layer0_config_protocol.py::test_stdio_rejects_invalid_args_container_without_leaking_values[empty-mapping]`
  * `tests/m4/game_adapter/test_layer0_config_protocol.py::test_stdio_rejects_invalid_args_container_without_leaking_values[mapping-with-secret]`
  * `tests/m4/game_adapter/test_layer0_config_protocol.py::test_stdio_rejects_invalid_args_container_without_leaking_values[bytearray]`
  * `tests/m4/game_adapter/test_layer0_config_protocol.py::test_stdio_freezes_string_sequences_as_args_tuple[list]`
  * `tests/m4/game_adapter/test_layer0_config_protocol.py::test_stdio_freezes_string_sequences_as_args_tuple[tuple]`
  * `tests/m4/game_adapter/test_layer1_renderer_legend.py::test_viewport_transform_freezes_mapping_copies[dict]`
  * `tests/m4/game_adapter/test_layer1_renderer_legend.py::test_viewport_transform_freezes_mapping_copies[mapping_proxy]`
  * `tests/m4/game_adapter/test_layer1_renderer_legend.py::test_viewport_transform_rejects_non_mapping[pairs-unwrapped_to_canonical]`
  * `tests/m4/game_adapter/test_layer1_renderer_legend.py::test_viewport_transform_rejects_non_mapping[pairs-canonical_to_unwrapped]`
  * `tests/m4/game_adapter/test_layer1_renderer_legend.py::test_viewport_transform_rejects_non_mapping[int-unwrapped_to_canonical]`
  * `tests/m4/game_adapter/test_layer1_renderer_legend.py::test_viewport_transform_rejects_non_mapping[int-canonical_to_unwrapped]`
  * `tests/m4/game_adapter/test_layer1_renderer_legend.py::test_viewport_transform_rejects_non_mapping[none-unwrapped_to_canonical]`
  * `tests/m4/game_adapter/test_layer1_renderer_legend.py::test_viewport_transform_rejects_non_mapping[none-canonical_to_unwrapped]`
  * `tests/m4/game_adapter/test_layer1_renderer_legend.py::test_build_viewport_preserves_wrapped_coordinate_mappings`

## §A3 回归命令与证据摘要

| 序号 | 门禁项 | 执行命令（关键参数） | 退出码 | 关键计数 / 耗时 | 仓外日志路径及 SHA-256 |
| :---: | :--- | :--- | :---: | :--- | :--- |
| 1 | L0 + L1 七文件定向回归 | `python.exe -B -m pytest -p no:cacheprovider -v -W error "--basetemp=$Evidence/pytest-temp" @Files` | `0` | `1031 passed / 0 failed / 0 warnings`，48.25 s | `C:\Users\Chen\AppData\Local\Temp\civ5-e6-f1-3-d1a5fe8b6578493daddbd4d854fc1cb9\pytest.log`<br>`1851419E15DAD5E8BE9F1832CF46B56E21009F0BE015C32936CA54DD00B71333` |
| 2 | 七文件收集 | `python.exe -B -m pytest -p no:cacheprovider --collect-only -q "--basetemp=$Evidence/collect-temp" @Files` | `0` | `1031 collected = 1015 + 16`，1.03 s | `C:\Users\Chen\AppData\Local\Temp\civ5-e6-f1-3-d1a5fe8b6578493daddbd4d854fc1cb9\collect.log`<br>`B22E281C6B326FA031B1E8F7774A7EEA90C44BD8728EF73EDACC52BEF9ED7076` |
| 3 | 现成 AST 审计 | `_audit_game_adapter_ast(check_runner_docstring=True)`，由虚拟环境 `python.exe -B -` 执行 | `0` | `12 passed / 0 failed / 0 violations`，495 ms | `C:\Users\Chen\AppData\Local\Temp\civ5-e6-f1-3-d1a5fe8b6578493daddbd4d854fc1cb9\ast.log`<br>`D2D9D605ED5C1F848A710F97380450DB49A921CEFA0124DB31B0E6223831C606` |
| 4 | 原测试纯尾部追加 | `git cat-file --filters 835c0dd:<path>`，以 `Path(path).read_bytes().startswith(baseline)` 比对 | `0` | 两份基线前缀完整，L0 追加 `1,370 B`，L1 追加 `2,763 B`，112 ms | `C:\Users\Chen\AppData\Local\Temp\civ5-e6-f1-3-d1a5fe8b6578493daddbd4d854fc1cb9\prefix.log`<br>`639EE8A315A27F17487E9531BB116D8E99871707930B94EDB348B4AA2162B7E1` |
| 5 | 冻结 SHA-256、测试文件数、基线净差和环境快照 | `Get-FileHash -Algorithm SHA256`、`Get-ChildItem tests/m4/game_adapter/test_*.py`、`git diff --numstat 835c0dd..4985058`、`Get-CimInstance Win32_Process`、`git status --short --untracked-files=all` | `0` | 冻结 SHA-256 匹配，51 个测试文件，基线净差 8 文件，工作区 0 条；443 ms，进程宽匹配详见第 6 项及 §A4 | `C:\Users\Chen\AppData\Local\Temp\civ5-e6-f1-3-d1a5fe8b6578493daddbd4d854fc1cb9\environment.log`<br>`F070A826482F6F81511890B2C0F9A674EE49EEDB494C56D0585137430DB5051C` |
| 6 | 环境与进程复核 | `Get-ChildItem -LiteralPath data -Recurse -File -Force`、`Get-CimInstance Win32_Process`，核对入口与进程参数 | `0` | `data/` 263 文件、3,655,475 B，独立 Civ5 MCP 服务进程 0 | `C:\Users\Chen\AppData\Local\Temp\civ5-e6-f1-3-d1a5fe8b6578493daddbd4d854fc1cb9\environment-recheck.log`<br>`0E023B7EEAB284C4CD4260B91B7EDB909E4AA4D7BC29F32BD78BBFD3AC1ED819`<br>`C:\Users\Chen\AppData\Local\Temp\civ5-e6-f1-3-d1a5fe8b6578493daddbd4d854fc1cb9\process-details.log`<br>`B3EE2BA9E90313C124FF3895D32E53951FE8315CFE6488BA4EFD5AA0C45BEBDE` |

定向测试与收集均从仓库根目录执行，使用同一组文件和仓外临时目录：

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$Evidence = 'C:\Users\Chen\AppData\Local\Temp\civ5-e6-f1-3-d1a5fe8b6578493daddbd4d854fc1cb9'
$t = 'tests/m4/game_adapter'
$Files = @(Get-ChildItem "$t/test_layer0_*.py","$t/test_layer1_*.py" | Sort-Object Name | ForEach-Object FullName)
& .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v -W error "--basetemp=$Evidence/pytest-temp" @Files *> "$Evidence/pytest.log"
& .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --collect-only -q "--basetemp=$Evidence/collect-temp" @Files *> "$Evidence/collect.log"
```

AST 审计与原测试前缀检查分别将以下脚本传给 `.\.venv\Scripts\python.exe -B -`，原始输出分别记入 `ast.log` 和 `prefix.log`。

```python
import runpy
m = runpy.run_path("tests/run_m4pkg1_tests.py", run_name="f1_ast_audit")
passed, failed, messages = m["_audit_game_adapter_ast"](check_runner_docstring=True)
print(f"passed={passed} failed={failed} violations={len(messages)}")
for message in messages:
    print(message)
raise SystemExit(1 if failed or messages else 0)
```

```python
from pathlib import Path
import subprocess
for name in (
    "tests/m4/game_adapter/test_layer0_config_protocol.py",
    "tests/m4/game_adapter/test_layer1_renderer_legend.py",
):
    baseline = subprocess.check_output(["git", "cat-file", "--filters", f"835c0dd:{name}"])
    current = Path(name).read_bytes()
    if not current.startswith(baseline):
        raise SystemExit(f"原测试发生非尾部变更 {name}")
    print(f"原测试前缀完整 {name} 新增字节={len(current)-len(baseline)}")
```

* **环境洁净复核**：终验后 `data/` 存在，263 文件、3,655,475 B，与闭环计划留存基线的文件数和字节数一致，最新文件修改时间为 `2026-12-11 08:29:19 +08:00`。独立 `civ5-mcp` / `mcp_server` 服务进程为 `0`，受审区 `??` = `0`。`H1` 留待 F4 重冻新 `$s4aCand` 后执行。

## §A4 细节排查与补充说明

* **CRLF 工作区的前缀校验**：本机 `core.autocrlf=true`。`git cat-file --filters 835c0dd:<path>` 按检出过滤规则导出基线，再与工作区文件的原始字节比较前缀，避免将 Git 对象的 LF 与工作区的 CRLF 混比。两份原测试均通过，和 `git diff --numstat` 的 `+37/-0`、`+56/-0` 一致。
* **进程宽匹配复核**：初始日志的 `independent_mcp_processes=1` 与二次快照的 `independent_civ5_mcp_servers=1` 均为分类完成前的命令行候选数。唯一候选 `codex.exe`（PID 12552）由 `ChatGPT.exe` 启动，含 `app-server` 参数及 `mcp_servers.*` 配置，无 `civ5-mcp` 或 `civ5_agent_console.mcp_server` 入口。复核后独立 Civ5 MCP 服务数为 `0`。
* **其余排查**：无其他未决异常。

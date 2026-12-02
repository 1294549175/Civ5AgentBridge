#!/usr/bin/env python3
"""
M1-V2 WP-0B（横向拆分骨架重构 + 异步结算注册表 + V1 遗留 P3/AdvisorModal 加固）
离线专项验收脚本。
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from lupa.lua51 import LuaRuntime

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STUB_FILE = "tests/m1sub2/engine_stubs.lua"
CASE_FILE = "tests/m1v2_wp0b/test_wp0b.lua"

WP0B_LUA_FILES = [
    "mod/Lua/CAB_Collector_Core.lua",
    "mod/Lua/CAB_Collector_Tactical.lua",
    "mod/Lua/CAB_Collector_City.lua",
    "mod/Lua/CAB_Collector_Domestic.lua",
    "mod/Lua/CAB_Collector_Diplo.lua",
    "mod/Lua/CAB_Collector_World.lua",
    "mod/Lua/CAB_InfoCollector.lua",
    "mod/Lua/CAB_Executor_Core.lua",
    "mod/Lua/CAB_Executor_Unit.lua",
    "mod/Lua/CAB_Executor_City.lua",
    "mod/Lua/CAB_Executor_Domestic.lua",
    "mod/Lua/CAB_Executor_Diplo.lua",
    "mod/Lua/CAB_Executor_World.lua",
    "mod/Lua/CAB_TaskExecutor.lua",
    CASE_FILE,
]


def _configure_stdio() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
        elif stream is not None and hasattr(stream, "buffer"):
            setattr(sys, name, io.TextIOWrapper(stream.buffer, encoding="utf-8", errors="replace"))


def read_project_text(relpath: str) -> tuple[str | None, str | None]:
    target = PROJECT_ROOT / relpath
    if not target.is_file():
        return None, f"文件不存在：{relpath}"
    try:
        return target.read_text(encoding="utf-8-sig"), None
    except Exception as exc:
        return None, f"读取失败：{exc}"


def main() -> int:
    _configure_stdio()
    lua = LuaRuntime(unpack_returned_tuples=True)
    compile_lua = lua.execute("return function(src, name) local f, e = loadstring(src, name) return f, e end")

    print("—— 阶段 1：WP-0B 14 个拆分文件 + 专项用例 Lua 5.1 语法检查 ——")
    syn_failed = 0
    for relpath in WP0B_LUA_FILES:
        src, err = read_project_text(relpath)
        if src is None:
            print(f"  [失败] {relpath}: {err}")
            syn_failed += 1
            continue
        fn, cerr = compile_lua(src, f"@{relpath}")
        if fn is None:
            print(f"  [失败] {relpath}: {cerr}")
            syn_failed += 1
        else:
            print(f"  [通过] {relpath}")

    if syn_failed > 0:
        print(f"语法检查存在 {syn_failed} 项失败，中止。")
        return 1

    print("—— 阶段 2：WP-0B 专项离线验收用例 ——")
    lua.globals().__py_read_file = read_project_text

    stub_src, err = read_project_text(STUB_FILE)
    if stub_src is None:
        print(f"加载桩文件失败：{err}")
        return 1
    stub_fn, cerr = compile_lua(stub_src, f"@{STUB_FILE}")
    if stub_fn is None:
        print(f"编译桩文件失败：{cerr}")
        return 1
    stub_fn()

    case_src, err = read_project_text(CASE_FILE)
    if case_src is None:
        print(f"加载用例文件失败：{err}")
        return 1
    case_fn, cerr = compile_lua(case_src, f"@{CASE_FILE}")
    if case_fn is None:
        print(f"编译用例文件失败：{cerr}")
        return 1
    summary = case_fn()

    for idx in range(1, len(summary.results) + 1):
        item = summary.results[idx]
        if item.status == "PASS":
            print(f"  [通过] {item.id}  {item.title}")
        else:
            print(f"  [失败] {item.id}  {item.title}")
            for line in str(item.message).splitlines():
                print(f"          {line}")

    total_failed = int(summary.failed) + int(summary.violations) + int(summary.unimplemented)
    print("—— 汇总 ——")
    print(f"语法检查：通过 {len(WP0B_LUA_FILES)}，失败 {syn_failed}")
    print(f"专项用例：通过 {summary.passed}，失败 {summary.failed}，跳过 {summary.skipped}")
    print(f"守卫审计：红线违规 {summary.violations} 次，桩未实现方法 {summary.unimplemented} 次")
    print("结果：全部通过" if total_failed == 0 else f"结果：存在失败（{total_failed}）")
    return 0 if total_failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

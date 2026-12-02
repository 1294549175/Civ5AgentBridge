#!/usr/bin/env python3
"""
M1-V2 WP-C（宗教全系统、意识形态与非议会类硬阻塞闭环）
离线专项验收脚本。
"""

from __future__ import annotations

import io
import re
import sys
from pathlib import Path

from lupa.lua51 import LuaRuntime

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STUB_FILE = "tests/m1sub3/engine_stubs.lua"
CASE_FILE = "tests/m1v2_wpc/test_wpc.lua"

WPC_PROD_FILES = [
    "mod/Lua/CAB_Collector_Domestic.lua",
    "mod/Lua/CAB_Executor_Domestic.lua",
    "mod/Lua/CAB_Dispatcher.lua",
]

WPC_LUA_FILES = [
    "mod/Lua/CAB_Config.lua",
    "mod/Lua/CAB_Collector_Core.lua",
    "mod/Lua/CAB_Collector_Domestic.lua",
    "mod/Lua/CAB_InfoCollector.lua",
    "mod/Lua/CAB_Executor_Core.lua",
    "mod/Lua/CAB_Executor_Domestic.lua",
    "mod/Lua/CAB_TaskExecutor.lua",
    "mod/Lua/CAB_Dispatcher.lua",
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


def check_no_global_g_access() -> int:
    """静态检查生产 Lua 代码中零 _G 索引（Civ5 UI 沙箱 _G == nil）。"""
    violations = 0
    pattern = re.compile(r"(?<![A-Za-z0-9_])_G(?![A-Za-z0-9_])")
    for relpath in WPC_PROD_FILES:
        src, err = read_project_text(relpath)
        if src is None:
            print(f"  [失败] 无法读取 {relpath}: {err}")
            violations += 1
            continue
        for lineno, line in enumerate(src.splitlines(), start=1):
            code_part = line.split("--", 1)[0]
            if pattern.search(code_part):
                print(f"  [红线违规] {relpath}:{lineno} 检测到禁用 _G 索引: {line.strip()}")
                violations += 1
    return violations


def main() -> int:
    _configure_stdio()
    lua = LuaRuntime(unpack_returned_tuples=True)
    compile_lua = lua.execute("return function(src, name) local f, e = loadstring(src, name) return f, e end")

    print("—— 阶段 1：WP-C 变更文件 + 专项用例 Lua 5.1 语法检查 ——")
    syn_failed = 0
    for relpath in WPC_LUA_FILES:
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

    print("—— 阶段 2：零 _G 索引静态红线检查 ——")
    g_violations = check_no_global_g_access()
    if g_violations > 0:
        print(f"静态红线检查存在 {g_violations} 项违规，中止。")
        return 1
    print("  [通过] 全部 WP-C 生产文件零 _G 索引")

    print("—— 阶段 3：WP-C 专项离线验收用例 ——")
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

    passed = int(summary["passed"])
    failed = int(summary["failed"])
    for idx in range(1, passed + failed + 1):
        item = summary["results"][idx]
        mark = "通过" if item["status"] == "PASS" else "失败"
        extra = f" — {item['message']}" if item["message"] else ""
        print(f"  [{mark}] {item['id']} {item['title']}{extra}")

    print(f"—— WP-C 专项汇总：通过 {passed} / 失败 {failed} ——")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

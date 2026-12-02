#!/usr/bin/env python3
"""
M1-V2 WP-F（超人类后台评判与训练特权通道 Oracle Eval Channel）
离线专项验收脚本：
  1. Lua 5.1 语法检查（WP-F 全部变更生产文件 + 测试用例）；
  2. 静态安全红线检查（零 _G 索引）；
  3. WP-F 专项有状态桩验收用例（WPF-01 ~ WPF-06）。
"""

from __future__ import annotations

import io
import re
import sys
from pathlib import Path

from lupa.lua51 import LuaRuntime

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STUB_FILE = "tests/m1sub3/engine_stubs.lua"
CASE_FILE = "tests/m1v2_wpf/test_wpf.lua"

WPF_PROD_FILES = [
    "mod/Lua/CAB_Config.lua",
    "mod/Lua/CAB_Collector_World.lua",
    "mod/Lua/CAB_Dispatcher.lua",
]

WPF_LUA_FILES = [
    "mod/Lua/CAB_Config.lua",
    "mod/Lua/Civ5AgentBridgeJson.lua",
    "mod/Lua/CAB_ExternalIO.lua",
    "mod/Lua/CAB_Collector_Core.lua",
    "mod/Lua/CAB_Collector_World.lua",
    "mod/Lua/CAB_InfoCollector.lua",
    "mod/Lua/CAB_Executor_Core.lua",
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
    violations = 0
    pattern = re.compile(r"(?<![A-Za-z0-9_])_G(?![A-Za-z0-9_])")
    for relpath in WPF_PROD_FILES:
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


def _lua_loadstring(lua: LuaRuntime, src: str, chunk_name: str):
    res = lua.globals().loadstring(src, chunk_name)
    if isinstance(res, tuple):
        return res[0], res[1] if len(res) > 1 else None
    return res, None


def run_syntax_checks(lua: LuaRuntime) -> int:
    failures = 0
    for relpath in WPF_LUA_FILES:
        src, err = read_project_text(relpath)
        if src is None:
            print(f"  [失败] {relpath}: {err}")
            failures += 1
            continue
        fn, syn_err = _lua_loadstring(lua, src, "@" + relpath)
        if fn is None:
            print(f"  [语法错误] {relpath}: {syn_err}")
            failures += 1
        else:
            print(f"  [通过] {relpath}")
    return failures


def install_vfs_include(lua: LuaRuntime) -> None:
    lua_dir = PROJECT_ROOT / "mod" / "Lua"

    def py_include(mod_name: str) -> None:
        name = str(mod_name)
        if not name.endswith(".lua"):
            name += ".lua"
        target = lua_dir / name
        if not target.is_file():
            raise FileNotFoundError(f"VFS include target not found: {target}")
        src = target.read_text(encoding="utf-8-sig")
        fn, err = _lua_loadstring(lua, src, "@" + str(target.relative_to(PROJECT_ROOT)))
        if fn is None:
            raise SyntaxError(str(err))
        fn()

    lua.globals()["include"] = py_include


def main() -> int:
    _configure_stdio()
    print("=== M1-V2 WP-F 离线专项验收 ===")
    lua = LuaRuntime(unpack_returned_tuples=True)

    print("\n[1/3] Lua 5.1 语法检查")
    syn_fail = run_syntax_checks(lua)
    if syn_fail > 0:
        print(f"语法检查失败：{syn_fail} 处")
        return 1

    print("\n[2/3] 静态红线检查（零 _G 索引）")
    g_violations = check_no_global_g_access()
    if g_violations > 0:
        print(f"静态红线检查失败：{g_violations} 处")
        return 1
    print("  [通过] WP-F 生产 Lua 零 _G 索引")

    print("\n[3/3] 运行 WP-F 有状态桩验收用例（WPF-01 ~ WPF-06）")
    lua.globals()["__py_read_file"] = read_project_text
    install_vfs_include(lua)
    for relpath in (STUB_FILE, CASE_FILE):
        src, err = read_project_text(relpath)
        if src is None:
            print(f"  [失败] {relpath}: {err}")
            return 1
        fn, load_err = _lua_loadstring(lua, src, "@" + relpath)
        if fn is None:
            print(f"  [加载失败] {relpath}: {load_err}")
            return 1
        fn()

    summary = lua.globals()["runAllTests"]()
    passed = int(summary["passed"])
    failed = int(summary["failed"])
    results = summary["results"]
    for idx in range(1, passed + failed + 1):
        item = results[idx]
        status = "PASS" if item["ok"] else "FAIL"
        line = f"  [{status}] {item['id']} {item['title']}"
        if not item["ok"]:
            line += f" -> {item['err']}"
        print(line)

    stubs = lua.globals()["CAB_TEST_STUBS"]
    guard_v = int(stubs["guardViolations"] or 0)
    unimpl_v = int(stubs["unimplementedCalls"] or 0)
    print(f"\nWP-F 汇总：通过 {passed}/{passed + failed}，红线违规 {guard_v} 次，未实现桩方法 {unimpl_v} 次")
    return 0 if (failed == 0 and guard_v == 0 and unimpl_v == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())

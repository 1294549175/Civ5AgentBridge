#!/usr/bin/env python3
"""
M1-V2 WP-D（主外交、双边交易、AI 外交弹窗接管与城邦外交）
离线专项验收脚本：
  1. Lua 5.1 语法检查（WP-D 全部新增/变更生产文件 + 测试用例）；
  2. 静态安全红线检查（零 _G 索引）；
  3. WP-D 专项有状态桩验收用例（WPD-01 ~ WPD-09）；
  4. 双独立 Lua VM 共享真实 SQLite3 跨上下文防重放验收（WPD-10）。
"""

from __future__ import annotations

import io
import json
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

from lupa.lua51 import LuaRuntime

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STUB_FILE = "tests/m1sub3/engine_stubs.lua"
CASE_FILE = "tests/m1v2_wpd/test_wpd.lua"

WPD_PROD_FILES = [
    "mod/Lua/CAB_ExternalIO.lua",
    "mod/Lua/CAB_Collector_Diplo.lua",
    "mod/Lua/CAB_Executor_Diplo.lua",
    "mod/Lua/CAB_Dispatcher.lua",
    "mod/Lua/Civ5AgentBridgeUI.lua",
    "mod/Lua/Civ5AgentBridgeDiploLoader.lua",
    "mod/Lua/Civ5AgentBridgeDiploUI.lua",
]

WPD_LUA_FILES = [
    "mod/Lua/CAB_Config.lua",
    "mod/Lua/Civ5AgentBridgeJson.lua",
    "mod/Lua/CAB_ExternalIO.lua",
    "mod/Lua/CAB_Collector_Core.lua",
    "mod/Lua/CAB_Collector_Diplo.lua",
    "mod/Lua/CAB_InfoCollector.lua",
    "mod/Lua/CAB_Executor_Core.lua",
    "mod/Lua/CAB_Executor_Diplo.lua",
    "mod/Lua/CAB_TaskExecutor.lua",
    "mod/Lua/CAB_Dispatcher.lua",
    "mod/Lua/Civ5AgentBridgeUI.lua",
    "mod/Lua/Civ5AgentBridgeDiploLoader.lua",
    "mod/Lua/Civ5AgentBridgeDiploUI.lua",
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
    for relpath in WPD_PROD_FILES:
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


def run_dual_vm_watermark_test() -> tuple[bool, str]:
    """WPD-10：两个完全独立的 Lua 5.1 VM 共享同一 SQLite3 DB，交替轮询验证零重复消费。"""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "dual_vm.db"
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS SimpleValues (Name TEXT PRIMARY KEY, Value TEXT)")
            conn.commit()

            def make_vm(tag: str) -> tuple[LuaRuntime, list[int]]:
                lua = LuaRuntime(unpack_returned_tuples=True)
                handled: list[int] = []

                def db_get(key: str):
                    row = conn.execute("SELECT Value FROM SimpleValues WHERE Name=?", (str(key),)).fetchone()
                    return row[0] if row is not None else None

                def db_set(key: str, val):
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        (str(key), "" if val is None else str(val)),
                    )
                    conn.commit()

                lua.globals().__py_db_get = db_get
                lua.globals().__py_db_set = db_set
                lua.execute(
                    """
                    Modding = {
                        OpenUserData = function(_name, _ver)
                            return {
                                GetValue = function(k) return __py_db_get(k) end,
                                SetValue = function(k, v) __py_db_set(k, v) end,
                            }
                        end,
                    }
                    """
                )

                def py_include(mod_name: str):
                    name = str(mod_name)
                    if not name.endswith(".lua"):
                        name += ".lua"
                    src, err = read_project_text(f"mod/Lua/{name}")
                    if src is None:
                        raise RuntimeError(err)
                    lua.execute(src)

                lua.globals().include = py_include
                lua.execute('include("CAB_Config"); include("Civ5AgentBridgeJson"); include("CAB_ExternalIO")')

                def on_msg(req_obj):
                    rid = int(req_obj["req_id"])
                    handled.append(rid)
                    lua.globals().CAB_ExternalIO.SendRpcResponse(rid, True, lua.table_from({"vm": tag}), None, False)

                lua.globals().__py_on_msg = on_msg
                ok_init, err_init = lua.eval("CAB_ExternalIO.Initialize(function(req) __py_on_msg(req) end)")
                if not ok_init:
                    raise RuntimeError(f"VM {tag} init failed: {err_init}")
                return lua, handled

            vm_ingame, handled_ig = make_vm("INGAME")
            vm_diplo, handled_dp = make_vm("DIPLO")

            def push_req(session_id: str, req_id: int, method: str) -> None:
                payload = json.dumps({"req_id": req_id, "method": method, "params": {}}, ensure_ascii=False)
                conn.execute("INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)", ("rpc_session_id", session_id))
                conn.execute("INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)", ("rpc_request", payload))
                conn.execute("INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)", ("rpc_request#chunk_count", "0"))
                conn.execute("INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)", ("rpc_request_req_id", str(req_id)))
                conn.commit()

            # 1. InGame 消费 req 1
            push_req("sess_wpd", 1, "ping")
            assert vm_ingame.globals().CAB_ExternalIO.PollIncomingRequest() is True
            # 2. 切到 Diplo VM 轮询：绝不可重复消费 req 1
            assert vm_diplo.globals().CAB_ExternalIO.PollIncomingRequest() is False
            # 3. Diplo VM 消费 req 2（如 respond_to_diplo_prompt）
            push_req("sess_wpd", 2, "respond_to_diplo_prompt")
            assert vm_diplo.globals().CAB_ExternalIO.PollIncomingRequest() is True
            # 4. 退回主地图，InGame 恢复轮询：绝不可重复消费 req 2
            assert vm_ingame.globals().CAB_ExternalIO.PollIncomingRequest() is False
            # 5. InGame 正常消费 req 3
            push_req("sess_wpd", 3, "ping")
            assert vm_ingame.globals().CAB_ExternalIO.PollIncomingRequest() is True

            if handled_ig != [1, 3] or handled_dp != [2]:
                return False, f"unexpected handled split: ingame={handled_ig}, diplo={handled_dp}"
            return True, "ingame=[1,3], diplo=[2], 零重复消费"
        finally:
            conn.close()


def main() -> int:
    _configure_stdio()
    lua = LuaRuntime(unpack_returned_tuples=True)

    print("—— 阶段 1：WP-D 变更与新增文件 Lua 5.1 语法检查 ——")
    syn_failed = 0
    load_fn = lua.eval("function(code, name) local fn, err = loadstring(code, name); return fn ~= nil, err end")
    for relpath in WPD_LUA_FILES:
        src, err = read_project_text(relpath)
        if src is None:
            print(f"  [失败] {relpath}: {err}")
            syn_failed += 1
            continue
        ok_syn, syn_err = load_fn(src, f"@{relpath}")
        if not ok_syn:
            print(f"  [失败] {relpath}: {syn_err}")
            syn_failed += 1
        else:
            print(f"  [通过] {relpath}")

    print("—— 阶段 2：零 _G 索引静态红线检查 ——")
    g_violations = check_no_global_g_access()
    if g_violations == 0:
        print("  [通过] 全部 WP-D 生产文件零 _G 索引")

    print("—— 阶段 3：WP-D 专项离线验收用例（WPD-01 ~ WPD-09） ——")
    lua_run = LuaRuntime(unpack_returned_tuples=True)

    def py_read_file(relpath: str):
        src, err = read_project_text(str(relpath))
        return src, err

    lua_run.globals().__py_read_file = py_read_file
    stub_src, err_s = read_project_text(STUB_FILE)
    assert stub_src is not None, err_s
    lua_run.execute(stub_src)

    case_src, err_c = read_project_text(CASE_FILE)
    assert case_src is not None, err_c
    summary = lua_run.execute(case_src)

    passed = int(summary["passed"])
    failed = int(summary["failed"])
    guard_v = int(summary["guardViolations"])
    unimpl_v = int(summary["unimplementedCalls"])

    results = summary["results"]
    for i in range(1, len(results) + 1):
        row = results[i]
        if row["passed"]:
            print(f"  [通过] {row['id']}  {row['name']}")
        else:
            print(f"  [失败] {row['id']}  {row['name']} -> {row['error']}")

    print("—— 阶段 4：双独立 Lua VM 跨上下文共享 SQLite 防重放验收（WPD-10） ——")
    ok_dual, dual_msg = run_dual_vm_watermark_test()
    if ok_dual:
        passed += 1
        print(f"  [通过] WPD-10  双 VM 跨上下文共享水位线防重放：{dual_msg}")
    else:
        failed += 1
        print(f"  [失败] WPD-10  双 VM 跨上下文共享水位线防重放：{dual_msg}")

    print(f"—— WP-D 专项汇总：通过 {passed} / 失败 {failed}（语法失败 {syn_failed}，_G 违规 {g_violations}，红线违规 {guard_v}，未实现桩 {unimpl_v}） ——")
    if syn_failed > 0 or g_violations > 0 or failed > 0 or guard_v > 0 or unimpl_v > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

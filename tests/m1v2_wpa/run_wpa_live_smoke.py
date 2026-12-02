#!/usr/bin/env python3
"""
M1-V2 WP-A 原生《文明5：BNW v1.0.3.279》+ IGE 实机烟测驱动脚本。

复用 tests/m1sub4/live_smoke_client.py 的双通道分片 LiveSqliteBridgeClient，
验证 WP-A 新增的 5 项 RPC 路由、1 项经济明细增强及精确战损预测/扩展候选动作，
并审计 Logs/Lua.log 确认零语法与运行时错误。
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

TESTS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TESTS_DIR / "m1sub4"))

from live_smoke_client import (  # noqa: E402
    DEFAULT_DB_PATH,
    DEFAULT_LUA_LOG_PATH,
    LiveSqliteBridgeClient,
    _configure_stdio,
)


def audit_lua_log(log_path: Path) -> list[str]:
    """扫描 Logs/Lua.log 中与 Civ5AgentBridge / CAB_ 相关的语法或运行时错误行。"""
    if not log_path.is_file():
        return [f"Lua.log 不存在：{log_path}"]
    errors: list[str] = []
    text = log_path.read_text(encoding="utf-8", errors="replace")
    for lineno, line in enumerate(text.splitlines(), 1):
        low = line.lower()
        if ("cab_" in low or "civ5agentbridge" in low) and (
            "runtime error" in low or "syntax error" in low or "[error]" in low
        ):
            errors.append(f"L{lineno}: {line}")
    return errors


def main() -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="M1-V2 WP-A 实机烟测驱动")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--lua-log", type=Path, default=DEFAULT_LUA_LOG_PATH)
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument(
        "--run-mission",
        action="store_true",
        help="若局内存在可执行扩展任务的单位，自动实机验证一次 execute_unit_mission（默认优先无破坏的 SLEEP->WAKE 或工人改良）",
    )
    args = parser.parse_args()

    client = LiveSqliteBridgeClient(db_path=args.db)
    client.start_new_session()

    failures: list[str] = []

    def check(label: str, method: str, params: dict | None = None):
        res = client.send_rpc(method, params or {}, timeout_sec=args.timeout)
        if not res.ok:
            msg = f"{label} ({method}) 失败: {res.error}"
            failures.append(msg)
            print(f"  [失败] {msg}")
            return None
        if res.payload.strict_chunk_errors:
            msg = f"{label} 分片严检失败: {res.payload.strict_chunk_errors}"
            failures.append(msg)
            print(f"  [失败] {msg}")
            return None
        print(f"  [通过] {label} ({method})  RTT={res.rtt_ms:.1f}ms  chunks={res.payload.chunk_count}")
        return res.data

    print("—— 阶段 1：WP-A 实机只读传感器烟测 ——")
    check("心跳连通", "ping", {"echo": "wp_a_smoke"})
    meta = check("对局元数据", "get_game_metadata")
    if isinstance(meta, dict):
        print(
            f"          civ={meta.get('civ_type')} era={meta.get('current_era')} "
            f"map={meta.get('map_width')}x{meta.get('map_height')} victories={len(meta.get('enabled_victories', []))}"
        )

    map_page = check("全图探索分页", "get_explored_map", {"page": 1, "page_size": 200})
    if isinstance(map_page, dict):
        print(
            f"          revealed={map_page.get('revealed_total')}/{map_page.get('total_plots')} "
            f"returned={len(map_page.get('tiles', []))} pages={map_page.get('total_pages')}"
        )
        tiles = map_page.get("tiles") or []
        if tiles:
            x0, y0 = tiles[0]["x"], tiles[0]["y"]
            check("全图探索矩形窗口", "get_explored_map", {"x1": x0 - 2, "y1": y0 - 2, "x2": x0 + 2, "y2": y0 + 2})

    notifs = check("通知流", "get_notifications")
    if isinstance(notifs, dict):
        print(f"          notifications_count={notifs.get('count')}")

    tech_tree = check("完整科技树", "get_tech_tree")
    if isinstance(tech_tree, dict):
        print(
            f"          current={tech_tree.get('current_research_type')} "
            f"researched={tech_tree.get('researched_count')}/{tech_tree.get('total_count')}"
        )

    econ = check("帝国经济明细", "get_empire_economy", {"include_details": True})
    if isinstance(econ, dict):
        gb = econ.get("gold_breakdown") or {}
        print(f"          gold={econ.get('gold')} gross={gb.get('gross_gold')} expense={gb.get('total_expense')}")

    ov = check("回合概览", "get_turn_overview")
    test_unit_id = None
    unit_ctx = None
    if isinstance(ov, dict):
        for u in ov.get("our_units") or []:
            if u.get("can_act"):
                test_unit_id = u.get("unit_id")
                break
        if test_unit_id is None and (ov.get("our_units") or []):
            test_unit_id = ov["our_units"][0].get("unit_id")

    if test_unit_id is not None:
        unit_ctx = check(f"单位上下文(unit={test_unit_id})", "get_unit_context", {"unit_id": test_unit_id, "radius": 3})
        if isinstance(unit_ctx, dict):
            acts = [a.get("action_type") for a in (unit_ctx.get("candidate_actions") or [])]
            print(f"          candidate_actions({len(acts)})={sorted(set(acts))}")

    if args.run_mission and test_unit_id is not None and isinstance(unit_ctx, dict):
        print("—— 阶段 2：WP-A 实机 execute_unit_mission 异步结算烟测 ——")
        acts = unit_ctx.get("candidate_actions") or []
        act_types = {a.get("action_type"): a for a in acts}
        if "BUILD_IMPROVEMENT" in act_types and act_types["BUILD_IMPROVEMENT"].get("build_type"):
            btype = act_types["BUILD_IMPROVEMENT"]["build_type"]
            m_res = check(
                f"工人改良({btype})",
                "execute_unit_mission",
                {"unit_id": test_unit_id, "mission_category": "BUILD_IMPROVEMENT", "build_type": btype},
            )
            if isinstance(m_res, dict):
                print(f"          applied={m_res.get('applied')} wait_ms={m_res.get('settle_wait_ms')}")
        elif "SLEEP" in act_types:
            m1 = check("单位休眠(SLEEP)", "execute_unit_mission", {"unit_id": test_unit_id, "mission_category": "SLEEP"})
            if isinstance(m1, dict):
                print(f"          SLEEP applied={m1.get('applied')} wait_ms={m1.get('settle_wait_ms')}")
            m2 = check("单位唤醒(WAKE)", "execute_unit_mission", {"unit_id": test_unit_id, "mission_category": "WAKE"})
            if isinstance(m2, dict):
                print(f"          WAKE applied={m2.get('applied')} wait_ms={m2.get('settle_wait_ms')}")
        else:
            print("  [提示] 当前首个单位无可自动烟测的 BUILD_IMPROVEMENT / SLEEP 候选，跳过写烟测。")

    print("—— 阶段 3：Logs/Lua.log 零报错审计 ——")
    log_errs = audit_lua_log(args.lua_log)
    if log_errs:
        for e in log_errs[:10]:
            print(f"  [失败] {e}")
        failures.append(f"Lua.log 检出 {len(log_errs)} 条错误")
    else:
        print("  [通过] Logs/Lua.log 中 Civ5AgentBridge / CAB_ 零语法与运行时错误")

    print("—— 汇总 ——")
    if failures:
        print(f"结果：存在 {len(failures)} 项失败")
        return 1
    print("结果：WP-A 实机烟测全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

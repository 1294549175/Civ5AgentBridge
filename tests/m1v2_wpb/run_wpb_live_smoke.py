#!/usr/bin/env python3
"""
M1-V2 WP-B（完整城市治理、攻城占领弹窗处置与市民/专家微操）
原生《文明5：BNW v1.0.3.279》+ IGE 实机烟测驱动脚本。

用法：
  python Civ5AgentBridge/tests/m1v2_wpb/run_wpb_live_smoke.py
  python Civ5AgentBridge/tests/m1v2_wpb/run_wpb_live_smoke.py --run-write-ops
  python Civ5AgentBridge/tests/m1v2_wpb/run_wpb_live_smoke.py --resolve-capture PUPPET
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
    parser = argparse.ArgumentParser(description="M1-V2 WP-B 实机烟测驱动")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--lua-log", type=Path, default=DEFAULT_LUA_LOG_PATH)
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument(
        "--run-write-ops",
        action="store_true",
        help="对首座非傀儡己方城市执行无破坏写操作闭环（聚焦切换+还原、避涨切换+还原、队列追加+交换+弹出）",
    )
    parser.add_argument(
        "--resolve-capture",
        type=str,
        default=None,
        choices=["ANNEX", "PUPPET", "RAZE", "LIBERATE"],
        help="若当前存在挂起攻城占领弹窗，自动下发指定决策完成关窗闭环",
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

    print("—— 阶段 1：WP-B 实机只读城市治理烟测 ——")
    check("心跳连通", "ping", {"echo": "wp_b_smoke"})
    overview = check("回合概览", "get_turn_overview")
    cap_info = check("待处置攻城查询", "get_pending_city_capture")
    if isinstance(cap_info, dict):
        print(f"          has_pending_capture={cap_info.get('has_pending_capture')} city_id={cap_info.get('city_id')}")

    cities = (overview or {}).get("our_cities") if isinstance(overview, dict) else []
    target_city = None
    for c in cities or []:
        if not c.get("is_puppet") and not c.get("is_in_resistance") and not c.get("is_razing"):
            target_city = c
            break

    if target_city is None:
        print("  [提示] 当前存档尚无非受限己方城市，跳过单城生产/市民测试。")
    else:
        cid = target_city["city_id"]
        cname = target_city.get("name", cid)
        print(f"  [定位] 目标己方城市：{cname} (city_id={cid})")

        prod = check("城市可生产清单", "get_city_production_options", {"city_id": cid, "include_unavailable": True})
        if isinstance(prod, dict):
            print(
                f"          queue={len(prod.get('production_queue', []))} "
                f"buildings={len(prod.get('producible_buildings', []))} "
                f"units={len(prod.get('producible_units', []))} "
                f"projects={len(prod.get('producible_projects', []))} "
                f"processes={len(prod.get('producible_processes', []))}"
            )

        citizens = check("城市市民与专家态势", "get_city_citizens", {"city_id": cid})
        if isinstance(citizens, dict):
            print(
                f"          pop={citizens.get('population')} focus={citizens.get('focus_type')} "
                f"avoid_growth={citizens.get('avoid_growth')} plots={len(citizens.get('worked_plots', []))} "
                f"spec_buildings={len(citizens.get('specialist_buildings', []))}"
            )

        if args.run_write_ops and isinstance(citizens, dict):
            print("—— 阶段 2：WP-B 实机城市微操无破坏写闭环 ——")
            orig_focus = citizens.get("focus_type", "CITY_AI_FOCUS_TYPE_DEFAULT")
            orig_avoid = bool(citizens.get("avoid_growth", False))

            check("切换产能聚焦", "manage_city_citizens", {"city_id": cid, "operation": "SET_FOCUS", "focus_type": "PRODUCTION"})
            check("恢复原始聚焦", "manage_city_citizens", {"city_id": cid, "operation": "SET_FOCUS", "focus_type": orig_focus})
            check("切换避涨人口", "manage_city_citizens", {"city_id": cid, "operation": "SET_AVOID_GROWTH", "avoid_growth": not orig_avoid})
            check("恢复原始避涨", "manage_city_citizens", {"city_id": cid, "operation": "SET_AVOID_GROWTH", "avoid_growth": orig_avoid})
            check("重置市民分配", "manage_city_citizens", {"city_id": cid, "operation": "RESET_CITIZENS"})

            # 若有至少 2 个当前可建造单位/建筑，做一次队列追加 -> 交换 -> 弹出清理
            avail_units = [u for u in (prod or {}).get("producible_units", []) if u.get("can_build_now")]
            if avail_units:
                u0 = avail_units[0]["unit_type"]
                q_before = len((prod or {}).get("production_queue", []))
                check("追加生产队列项", "set_city_production", {
                    "city_id": cid,
                    "order_category": "UNIT",
                    "item": u0,
                    "clear_queue": False,
                })
                prod_after = check("复查队列长度", "get_city_production_options", {"city_id": cid, "include_unavailable": False})
                q_after = len((prod_after or {}).get("production_queue", []))
                if q_after >= 2:
                    check("交换队列相邻项", "manage_city_queue_and_buildings", {
                        "city_id": cid,
                        "operation": "SWAP_QUEUE_ITEM",
                        "queue_index": q_after - 2,
                    })
                    check("还原队列顺序", "manage_city_queue_and_buildings", {
                        "city_id": cid,
                        "operation": "SWAP_QUEUE_ITEM",
                        "queue_index": q_after - 2,
                    })
                if q_after > q_before:
                    check("弹出测试队列项", "manage_city_queue_and_buildings", {
                        "city_id": cid,
                        "operation": "POP_QUEUE_ITEM",
                        "queue_index": q_after - 1,
                    })

    if args.resolve_capture and isinstance(cap_info, dict) and cap_info.get("has_pending_capture"):
        print("—— 阶段 3：WP-B 实机攻城占领弹窗处置闭环 ——")
        check("处置攻城占领弹窗", "resolve_city_capture", {"decision": args.resolve_capture})
        check("复查攻城弹窗已清空", "get_pending_city_capture")

    print("—— 阶段 4：Logs/Lua.log 零报错审计 ——")
    log_errors = audit_lua_log(args.lua_log)
    if log_errors:
        for e in log_errors[:10]:
            print(f"  [失败] {e}")
        failures.extend(log_errors[:10])
    else:
        print("  [通过] Logs/Lua.log 无 Civ5AgentBridge/CAB_ 语法或运行时错误")

    print("—— 汇总 ——")
    if failures:
        print(f"实机烟测失败：{len(failures)} 项")
        return 1
    print("实机烟测全部通过！")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

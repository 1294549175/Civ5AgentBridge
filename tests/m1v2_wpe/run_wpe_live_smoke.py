#!/usr/bin/env python3
"""
M1-V2 WP-E（BNW 特色系统：商路、间谍、世界议会、文化巨作、统计与胜利）
原生《文明5：BNW v1.0.3.279》+ IGE 实机烟测驱动脚本。

用法：
  python Civ5AgentBridge/tests/m1v2_wpe/run_wpe_live_smoke.py
  python Civ5AgentBridge/tests/m1v2_wpe/run_wpe_live_smoke.py --run-write-ops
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
    parser = argparse.ArgumentParser(description="M1-V2 WP-E 实机烟测驱动")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--lua-log", type=Path, default=DEFAULT_LUA_LOG_PATH)
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument(
        "--run-write-ops",
        action="store_true",
        help="根据当前盘面自动探测并执行安全写操作（商路/间谍/议会/巨作）",
    )
    args = parser.parse_args()

    client = LiveSqliteBridgeClient(db_path=args.db)
    client.start_new_session()

    failures: list[str] = []

    def check(label: str, method: str, params: dict | None = None):
        res = client.send_rpc(method, params or {}, timeout_sec=args.timeout)
        rtt = getattr(res, "rtt_ms", getattr(res, "elapsed_ms", 0.0))
        chunks = getattr(res, "chunk_count", getattr(res, "chunks", 0))
        if not res.ok:
            msg = f"{label} ({method}) 失败: {res.error}"
            failures.append(msg)
            print(f"  [失败] {msg} ({rtt:.1f}ms)")
            return None
        print(f"  [通过] {label} ({method}) ok=true ({rtt:.1f}ms, chunks={chunks})")
        return res.data

    print("—— 阶段 1：基础连通与 WP-E 五项只读查询实机校验 ——")
    ping_data = check("连通性检查", "ping", {"echo": "wpe_live"})
    if ping_data:
        print(
            f"         turn={ping_data.get('turn')}, active_player={ping_data.get('active_player')}, status={ping_data.get('status')}"
        )

    trade_data = check("商路态势全览", "get_trade_routes_overview", {})
    queried_trade_unit = None
    trade_dests = []
    if trade_data:
        units = trade_data.get("trade_units") or []
        print(
            f"         商路槽={trade_data.get('num_routes_used')}/{trade_data.get('num_routes_available')}, "
            f"活跃商路={len(trade_data.get('active_routes') or [])}, 待命商队={len(units)}"
        )
        if units:
            uid = units[0].get("unit_id")
            if uid is not None:
                queried_trade_unit = uid
                td2 = check(f"商队 #{uid} 潜在路线报价单", "get_trade_routes_overview", {"unit_id": uid})
                if td2:
                    trade_dests = td2.get("potential_destinations") or []
                    print(
                        f"         合法目标路线={len(trade_dests)}, 可换母城={len(td2.get('potential_home_cities') or [])}"
                    )

    esp_data = check("间谍态势全览", "get_espionage_overview", {})
    if esp_data:
        print(
            f"         启用={esp_data.get('espionage_enabled')}, 间谍数={len(esp_data.get('spies') or [])}, "
            f"可派驻城={len(esp_data.get('city_targets') or [])}, 待偷科技={len(esp_data.get('pending_steal_techs') or [])}"
        )

    wc_data = check("世界议会态势全览", "get_world_congress_overview", {})
    if wc_data:
        print(
            f"         已成立={wc_data.get('league_founded')}, 东道主={wc_data.get('host_player_id')}, "
            f"剩余票={wc_data.get('my_remaining_votes')}, 待表决提案={len(wc_data.get('pending_proposals') or [])}"
        )

    cult_data = check("文化旅游与巨作全览", "get_culture_and_tourism_overview", {})
    if cult_data:
        print(
            f"         己方旅游={cult_data.get('my_tourism')}, 舆论={cult_data.get('public_opinion_type')}, "
            f"影响矩阵={len(cult_data.get('influence_matrix') or [])}, 巨作建筑={len(cult_data.get('my_great_work_slots') or [])}"
        )

    demo_data = check("人口统计与五大胜利进度", "get_victory_and_demographics", {})
    if demo_data:
        pop = (demo_data.get("demographics") or {}).get("population") or {}
        scores = demo_data.get("scores") or []
        print(
            f"         人口={pop.get('value')} (排名 {pop.get('rank')}/{pop.get('total_civs')}, "
            f"世界第一={pop.get('best_value')} [{pop.get('best_civ_name')}]), 得分榜文明数={len(scores)}"
        )

    if args.run_write_ops:
        print("\n—— 阶段 2：WP-E 写操作实机闭环（按当前盘面自动探测） ——")
        write_executed = 0

        if queried_trade_unit is not None and trade_dests:
            dest = trade_dests[0]
            r_tr = check(
                f"建立商路至 {dest.get('target_city_name')} ({dest.get('target_x')},{dest.get('target_y')})",
                "manage_trade_unit",
                {
                    "unit_id": queried_trade_unit,
                    "operation": "ESTABLISH_ROUTE",
                    "target_x": dest.get("target_x"),
                    "target_y": dest.get("target_y"),
                    "trade_connection_type": dest.get("trade_connection_type"),
                },
            )
            if r_tr:
                print(f"         applied={r_tr.get('applied')}, routes_used_after={r_tr.get('routes_used_after')}")
                write_executed += 1

        if esp_data and (esp_data.get("spies") or []):
            spy0 = esp_data["spies"][0]
            agent_idx = spy0.get("agent_index")
            targets = esp_data.get("city_targets") or []
            if spy0.get("city_id") is not None:
                r_sp = check(
                    f"撤回间谍 #{agent_idx} 至藏身处",
                    "manage_espionage",
                    {
                        "operation": "MOVE_SPY",
                        "agent_index": agent_idx,
                        "target_player_id": -1,
                        "target_city_id": -1,
                    },
                )
                if r_sp:
                    print(f"         applied={r_sp.get('applied')}")
                    write_executed += 1
            elif targets:
                t0 = targets[0]
                r_sp = check(
                    f"派驻间谍 #{agent_idx} 至 {t0.get('city_name')}",
                    "manage_espionage",
                    {
                        "operation": "MOVE_SPY",
                        "agent_index": agent_idx,
                        "target_player_id": t0.get("player_id"),
                        "target_city_id": t0.get("city_id"),
                        "as_diplomat": False,
                    },
                )
                if r_sp:
                    print(f"         applied={r_sp.get('applied')}")
                    write_executed += 1

        if cult_data and (cult_data.get("my_great_work_slots") or []):
            # 查找第一件己方巨作并执行 SET_SWAPPABLE 验证
            found_work = None
            for bld in cult_data["my_great_work_slots"]:
                for sl in bld.get("slots") or []:
                    w = sl.get("work")
                    if isinstance(w, dict) and w.get("work_index", -1) >= 0:
                        found_work = w
                        break
                if found_work:
                    break
            if found_work:
                r_gw = check(
                    f"挂牌巨作 {found_work.get('name')} ({found_work.get('great_work_class')})",
                    "manage_great_works",
                    {
                        "operation": "SET_SWAPPABLE",
                        "work_class": found_work.get("great_work_class") or "WRITING",
                        "work_index": found_work.get("work_index"),
                    },
                )
                if r_gw:
                    print(f"         applied={r_gw.get('applied')}")
                    write_executed += 1

        if write_executed == 0:
            print("  [提示] 当前盘面暂无待命商队、间谍或巨作，跳过写操作探测（可用 IGE 生成后重跑 --run-write-ops）。")

    print("\n—— 阶段 3：Logs/Lua.log 零错误审计 ——")
    log_errs = audit_lua_log(args.lua_log)
    if log_errs:
        for e in log_errs[:10]:
            print(f"  [日志错误] {e}")
        failures.append(f"Lua.log 检出 {len(log_errs)} 条异常")
    else:
        print("  [通过] Logs/Lua.log 零语法与运行时错误")

    print(f"\n=== WP-E 实机烟测汇总：失败 {len(failures)} 项 ===")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

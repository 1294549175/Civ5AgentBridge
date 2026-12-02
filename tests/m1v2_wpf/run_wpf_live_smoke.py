#!/usr/bin/env python3
"""
M1-V2 WP-F（超人类后台评判与训练特权通道 Oracle Eval Channel）
原生《文明5：BNW v1.0.3.279》+ IGE 实机烟测驱动脚本。

用法：
  # 默认模式：验真生产默认闭锁态（ENABLE_ORACLE_EVAL_CHANNEL = false）
  python Civ5AgentBridge/tests/m1v2_wpf/run_wpf_live_smoke.py

  # 开启态模式：当已临时将部署目录 CAB_Config.lua 的 ENABLE_ORACLE_EVAL_CHANNEL 置 true 并重进存档后，
  # 验真无迷雾真值采集、可选明细与常规通道迷雾脱敏零污染
  python Civ5AgentBridge/tests/m1v2_wpf/run_wpf_live_smoke.py --expect-enabled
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
    parser = argparse.ArgumentParser(description="M1-V2 WP-F 实机烟测驱动")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--lua-log", type=Path, default=DEFAULT_LUA_LOG_PATH)
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument(
        "--expect-enabled",
        action="store_true",
        help="期望当前游戏端已开启 ENABLE_ORACLE_EVAL_CHANNEL = true，验证全量真值采集",
    )
    args = parser.parse_args()

    client = LiveSqliteBridgeClient(db_path=args.db)
    client.start_new_session()

    failures: list[str] = []

    # 1. ping 连通性验证
    resp_ping = client.send_rpc("ping", {"echo": "wpf_live"}, timeout_sec=args.timeout)
    ping_rtt = getattr(resp_ping, "rtt_ms", getattr(resp_ping, "elapsed_ms", 0.0))
    if not resp_ping.ok:
        failures.append(f"ping 失败: {resp_ping.error}")
    else:
        print(f"[PASS] ping ({ping_rtt:.1f}ms)")

    # 2. 按模式验真 get_oracle_eval_snapshot
    if not args.expect_enabled:
        resp_oracle = client.send_rpc("get_oracle_eval_snapshot", {}, timeout_sec=args.timeout)
        ora_rtt = getattr(resp_oracle, "rtt_ms", getattr(resp_oracle, "elapsed_ms", 0.0))
        if resp_oracle.ok:
            failures.append("默认安全态下 get_oracle_eval_snapshot 不应放行！")
        elif resp_oracle.error != "Oracle eval channel is disabled":
            failures.append(f"默认关闭态错误文案不匹配: {resp_oracle.error}")
        else:
            print(
                f"[PASS] get_oracle_eval_snapshot 默认闭锁态验证通过 "
                f"({ora_rtt:.1f}ms, error='{resp_oracle.error}')"
            )
    else:
        resp_oracle = client.send_rpc(
            "get_oracle_eval_snapshot",
            {
                "include_map_summary": True,
                "include_cities": True,
                "include_units": True,
                "include_minor_civs": True,
                "max_units_per_player": 50,
            },
            timeout_sec=args.timeout,
        )
        ora_rtt = getattr(resp_oracle, "rtt_ms", getattr(resp_oracle, "elapsed_ms", 0.0))
        if not resp_oracle.ok or not isinstance(resp_oracle.data, dict):
            failures.append(f"开启态 get_oracle_eval_snapshot 失败: {resp_oracle.error}")
        else:
            d = resp_oracle.data
            majors = d.get("major_civs") or []
            ms = d.get("map_summary") or {}
            ef = d.get("eval_features") or {}
            gs = d.get("game_state") or {}
            if d.get("oracle_channel") is not True or len(majors) < 1:
                failures.append("开启态返回数据缺少 oracle_channel=true 或 major_civs")
            else:
                print(
                    f"[PASS] get_oracle_eval_snapshot 开启态通过 ({ora_rtt:.1f}ms) | "
                    f"turn={d.get('turn')} majors={len(majors)} minors={len(d.get('minor_civs') or [])} "
                    f"plots={ms.get('total_plots')} explored={ms.get('active_player_explored_ratio')} "
                    f"score_rank={ef.get('active_score_rank')} game_over={gs.get('is_game_over')}"
                )
                for idx, mc in enumerate(majors[:5], 1):
                    diplo = mc.get("diplomacy_to_active") or {}
                    print(
                        f"       #{idx} pid={mc.get('player_id')} {mc.get('civ_name')}({mc.get('leader_name')}) "
                        f"score={mc.get('total_score')} might={mc.get('military_might')} "
                        f"techs={mc.get('tech_count')} cities={mc.get('num_cities')} units={mc.get('num_units')} "
                        f"met={diplo.get('is_met')} true_approach={diplo.get('true_approach_name')}"
                    )

        # 顺带验证开启态下常规通道依然可用
        resp_vic = client.send_rpc("get_victory_and_demographics", {}, timeout_sec=args.timeout)
        vic_rtt = getattr(resp_vic, "rtt_ms", getattr(resp_vic, "elapsed_ms", 0.0))
        if not resp_vic.ok:
            failures.append(f"开启态下常规 get_victory_and_demographics 失败: {resp_vic.error}")
        else:
            print(f"[PASS] get_victory_and_demographics 常规通道零污染 ({vic_rtt:.1f}ms)")

    # 3. 审计 Lua.log
    log_errs = audit_lua_log(args.lua_log)
    if log_errs:
        failures.append(f"Lua.log 发现 {len(log_errs)} 条异常：\n  " + "\n  ".join(log_errs[:10]))
    else:
        print(f"[PASS] Lua.log 审计零错误 ({args.lua_log})")

    if failures:
        print("\n=== WP-F 实机烟测失败 ===")
        for f in failures:
            print(f"  [FAIL] {f}")
        return 1

    print("\n=== WP-F 实机烟测全部通过 ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""
M1-V2 WP-D（主外交、双边交易、AI 外交弹窗接管与城邦外交）
原生《文明5：BNW v1.0.3.279》+ IGE 实机烟测驱动脚本。

用法：
  python Civ5AgentBridge/tests/m1v2_wpd/run_wpd_live_smoke.py
  python Civ5AgentBridge/tests/m1v2_wpd/run_wpd_live_smoke.py --run-write-ops
  python Civ5AgentBridge/tests/m1v2_wpd/run_wpd_live_smoke.py --respond-prompt LEAVE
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
    parser = argparse.ArgumentParser(description="M1-V2 WP-D 实机烟测驱动")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--lua-log", type=Path, default=DEFAULT_LUA_LOG_PATH)
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument(
        "--run-write-ops",
        action="store_true",
        help="执行安全写操作（对首个已遇非交战主要文明静默赠金 10G，对首个已遇非交战城邦宣称保护）",
    )
    parser.add_argument(
        "--respond-prompt",
        type=str,
        default=None,
        help="若当前正处于领袖外交弹窗，远程下发指定应答动作（如 LEAVE / REJECT_DEAL / ACCEPT_DEAL）",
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

    print("—— 阶段 1：基础连通与 WP-D 三项只读查询实机校验 ——")
    ping_data = check("连通性检查", "ping", {"echo": "wpd_live"})
    if ping_data:
        print(f"         turn={ping_data.get('turn')}, active_player={ping_data.get('active_player')}, status={ping_data.get('status')}")

    diplo_data = check("主外交态势全览", "get_diplomacy_overview", {"include_tradeable": True, "include_current_deals": True})
    if diplo_data:
        civs = diplo_data.get("major_civs") or []
        print(f"         已遇主要文明={len(civs)}, 生效交易={len(diplo_data.get('current_deals') or [])}")
        for c in civs[:3]:
            print(
                f"           - [{c.get('player_id')}] {c.get('name')} ({c.get('civ_type')}) "
                f"approach={c.get('approach_guess_name')} at_war={c.get('is_at_war')} opinions={len(c.get('opinion_modifiers') or [])}"
            )

    prompt_data = check("待处理 AI 外交弹窗查询", "get_pending_diplo_prompt", {})
    if prompt_data:
        print(
            f"         in_leader_view={prompt_data.get('in_leader_view')}, "
            f"has_pending_prompt={prompt_data.get('has_pending_prompt')}"
        )

    cs_data = check("城邦态势全览", "get_city_states_overview", {})
    if cs_data:
        css = cs_data.get("city_states") or []
        print(f"         已遇城邦={len(css)}")
        for cs in css[:3]:
            print(
                f"           - [{cs.get('player_id')}] {cs.get('name')} ({cs.get('trait')}) "
                f"inf={cs.get('influence')} ally={cs.get('ally_name')} protected={cs.get('is_protected_by_us')}"
            )

    if args.respond_prompt:
        print(f"—— 阶段 2A：远程应答领袖外交弹窗 ({args.respond_prompt}) ——")
        r_resp = check(
            f"应答外交弹窗 {args.respond_prompt}",
            "respond_to_diplo_prompt",
            {"response_action": args.respond_prompt},
        )
        if r_resp:
            print(f"         applied={r_resp.get('applied')}, leave_after={r_resp.get('leave_after')}")

    if args.run_write_ops:
        print("—— 阶段 2B：WP-D 实机安全写操作校验 ——")
        # 1. 对首个已遇非交战主要文明执行静默赠予 GPT=1（BNW 无宣友首回合即可合法成交）
        civs = (diplo_data or {}).get("major_civs") or []
        peaceful_civ = next((c for c in civs if not c.get("is_at_war")), None)
        if peaceful_civ:
            tid = peaceful_civ["player_id"]
            r_deal = check(
                f"静默双边交易（赠予 1 回合金给 {peaceful_civ.get('name')}）",
                "propose_or_execute_deal",
                {
                    "target_player_id": tid,
                    "evaluate_only": False,
                    "deal_spec": {"from_us": [{"type": "GPT", "amount": 1}]},
                },
            )
            if r_deal:
                print(f"         applied={r_deal.get('applied')}, settle_wait_ms={r_deal.get('settle_wait_ms')}")
        else:
            print("  [跳过] 当前存档无已遇非交战主要文明，跳过静默双边交易写测")

        # 2. 对首个已遇非交战城邦执行宣称保护（若尚未保护）或送金 250G（若金币足够）
        css = (cs_data or {}).get("city_states") or []
        peaceful_cs = next((cs for cs in css if not cs.get("is_at_war")), None)
        if peaceful_cs:
            mid = peaceful_cs["player_id"]
            if peaceful_cs.get("can_pledge_protection"):
                r_prot = check(
                    f"城邦宣称保护（{peaceful_cs.get('name')}）",
                    "execute_city_state_action",
                    {"minor_player_id": mid, "action_type": "PLEDGE_PROTECTION"},
                )
                if r_prot:
                    print(f"         applied={r_prot.get('applied')}, is_protected_after={r_prot.get('is_protected_after')}")
            elif (peaceful_cs.get("gold_gift_tiers") or [{}])[0].get("can_afford"):
                r_gift = check(
                    f"城邦送金 250G（{peaceful_cs.get('name')}）",
                    "execute_city_state_action",
                    {"minor_player_id": mid, "action_type": "GIFT_GOLD", "gold_amount": 250},
                )
                if r_gift:
                    print(f"         applied={r_gift.get('applied')}, influence_delta={r_gift.get('influence_delta')}")
            else:
                print("  [跳过] 首个已遇城邦已保护且金币不足 250G，跳过城邦写测")
        else:
            print("  [跳过] 当前存档无已遇非交战城邦，跳过城邦写测")

    print("—— 阶段 3：Logs/Lua.log 零报错审计 ——")
    log_errors = audit_lua_log(args.lua_log)
    if log_errors:
        for e in log_errors[:10]:
            print(f"  [报错] {e}")
        failures.append(f"Lua.log 发现 {len(log_errors)} 处报错")
    else:
        print("  [通过] Logs/Lua.log 零语法与运行时错误")

    print(f"—— WP-D 实机烟测汇总：失败 {len(failures)} 项 ——")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

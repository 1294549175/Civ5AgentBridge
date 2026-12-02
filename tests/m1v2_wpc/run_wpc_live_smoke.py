#!/usr/bin/env python3
"""
M1-V2 WP-C（宗教全系统、意识形态与非议会类硬阻塞闭环）
原生《文明5：BNW v1.0.3.279》+ IGE 实机烟测驱动脚本。

用法：
  python Civ5AgentBridge/tests/m1v2_wpc/run_wpc_live_smoke.py
  python Civ5AgentBridge/tests/m1v2_wpc/run_wpc_live_smoke.py --run-write-ops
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
    parser = argparse.ArgumentParser(description="M1-V2 WP-C 实机烟测驱动")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--lua-log", type=Path, default=DEFAULT_LUA_LOG_PATH)
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument(
        "--run-write-ops",
        action="store_true",
        help="执行自动信仰购买偏好切换，并自动解除当前存档中已就绪的宗教/意识形态/伟人/考古硬阻塞",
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

    print("—— 阶段 1：WP-C 实机只读宗教/意识形态/特殊抉择烟测 ——")
    check("心跳连通", "ping", {"echo": "wp_c_smoke"})
    rel = check("宗教全系统总览", "get_religion_overview")
    spec = check("意识形态与特殊抉择", "get_ideology_and_special_choices")
    end_st = check("回合阻塞状态", "get_end_turn_status")

    if isinstance(rel, dict):
        print(
            f"    宗教摘要: faith={rel.get('faith')} (+{rel.get('faith_per_turn')}/t), "
            f"pantheon={rel.get('has_created_pantheon')}, religion={rel.get('has_created_religion')}, "
            f"world_religions={len(rel.get('world_religions') or [])}, "
            f"available_religions={len(rel.get('available_religions') or [])}, "
            f"city_religions={len(rel.get('city_religions') or [])}, "
            f"blocking={rel.get('current_religion_blocking')}"
        )
    if isinstance(spec, dict):
        ideo = spec.get("ideology") or {}
        gp = spec.get("great_person_choices") or {}
        arch = spec.get("archaeology") or {}
        print(
            f"    意识形态/特殊摘要: blocking={spec.get('blocking_type_name')}, "
            f"ideology={ideo.get('current_ideology_type')}, can_choose_ideo={ideo.get('can_choose_ideology_now')}, "
            f"free_gp={gp.get('pending_free_count')}, faith_gp={gp.get('pending_faith_count')}, "
            f"maya_gp={gp.get('pending_maya_count')}, pending_dig={arch.get('has_pending_dig')}"
        )
    if isinstance(end_st, dict):
        print(f"    回合状态: can_end={end_st.get('can_end_turn_now')}, blocking={end_st.get('blocking_type_name')}")

    if args.run_write_ops and isinstance(rel, dict) and isinstance(spec, dict):
        print("—— 阶段 2：WP-C 实机写操作与就绪硬阻塞解除闭环 ——")
        # 1) 自动信仰购买偏好无破坏往返
        avail_prefs = rel.get("available_faith_purchase_options") or []
        if any(o.get("purchase_type") == "SAVE_PROPHET" for o in avail_prefs):
            r_pref1 = check("设置自动存大预言家", "set_faith_purchase_preference", {"purchase_type": "SAVE_PROPHET"})
            if isinstance(r_pref1, dict) and not r_pref1.get("applied"):
                failures.append(f"SAVE_PROPHET 未落地: {r_pref1}")
        r_pref0 = check("重置自动信仰购买为 NONE", "set_faith_purchase_preference", {"purchase_type": "NONE"})
        if isinstance(r_pref0, dict) and not r_pref0.get("applied"):
            failures.append(f"NONE 未落地: {r_pref0}")

        # 2) 若当前可创立万神殿，自动解除
        pools = rel.get("pending_belief_pools") or {}
        if rel.get("can_create_pantheon_now") and (pools.get("pantheon_beliefs") or []):
            first_pan = pools["pantheon_beliefs"][0]["belief_type"]
            r_pan = check(f"创立万神殿 ({first_pan})", "found_pantheon", {"belief": first_pan})
            if isinstance(r_pan, dict) and not r_pan.get("applied"):
                failures.append(f"found_pantheon 未落地: {r_pan}")

        # 3) 若当前处于创教 / 强教 / 改革阻塞，自动解除
        rel_blk = rel.get("current_religion_blocking")
        if rel_blk == "ENDTURN_BLOCKING_FOUND_RELIGION":
            avail_rels = rel.get("available_religions") or []
            founders = pools.get("founder_beliefs") or []
            followers = pools.get("follower_beliefs") or []
            if avail_rels and founders and followers:
                params = {
                    "mode": "FOUND",
                    "religion": avail_rels[0]["religion_type"],
                    "founder_belief": founders[0]["belief_type"],
                    "follower_belief": followers[0]["belief_type"],
                }
                if not rel.get("has_created_pantheon") and (pools.get("pantheon_beliefs") or []):
                    params["pantheon_belief"] = pools["pantheon_beliefs"][0]["belief_type"]
                if rel.get("is_byzantine_bonus_belief") and len(followers) > 1:
                    params["bonus_belief"] = followers[1]["belief_type"]
                r_f = check(f"创立宗教 ({params['religion']})", "found_or_enhance_religion", params)
                if isinstance(r_f, dict) and not r_f.get("applied"):
                    failures.append(f"FOUND 未落地: {r_f}")
        elif rel_blk == "ENDTURN_BLOCKING_ENHANCE_RELIGION":
            followers = pools.get("follower_beliefs") or []
            enhancers = pools.get("enhancer_beliefs") or []
            if followers and enhancers:
                r_e = check(
                    "强化宗教",
                    "found_or_enhance_religion",
                    {
                        "mode": "ENHANCE",
                        "follower_belief": followers[0]["belief_type"],
                        "enhancer_belief": enhancers[0]["belief_type"],
                    },
                )
                if isinstance(r_e, dict) and not r_e.get("applied"):
                    failures.append(f"ENHANCE 未落地: {r_e}")
        elif rel_blk == "ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF":
            refs = pools.get("reformation_beliefs") or []
            if refs:
                r_r = check(
                    f"添加改革信条 ({refs[0]['belief_type']})",
                    "found_or_enhance_religion",
                    {"mode": "REFORMATION", "reformation_belief": refs[0]["belief_type"]},
                )
                if isinstance(r_r, dict) and not r_r.get("applied"):
                    failures.append(f"REFORMATION 未落地: {r_r}")

        # 4) 若当前处于首次选择意识形态阻塞，自动选择自由
        ideo = spec.get("ideology") or {}
        if ideo.get("can_choose_ideology_now"):
            r_id = check("首次选择意识形态 (FREEDOM)", "choose_ideology", {"ideology": "POLICY_BRANCH_FREEDOM"})
            if isinstance(r_id, dict) and not r_id.get("applied"):
                failures.append(f"choose_ideology 未落地: {r_id}")

        # 5) 若当前有待选自由/信仰/玛雅伟人，自动选择首个合法伟人
        gp = spec.get("great_person_choices") or {}
        for cnt_key, list_key, src_kind in (
            ("pending_free_count", "available_free_units", "FREE"),
            ("pending_faith_count", "available_faith_units", "FAITH"),
            ("pending_maya_count", "available_maya_units", "MAYA"),
        ):
            if (gp.get(cnt_key) or 0) > 0:
                eligible = [u for u in (gp.get(list_key) or []) if u.get("eligible")]
                if eligible:
                    u_type = eligible[0]["unit_type"]
                    r_gp = check(
                        f"选择 {src_kind} 伟人 ({u_type})",
                        "choose_free_great_person",
                        {"unit_type": u_type, "source_kind": src_kind},
                    )
                    if isinstance(r_gp, dict) and not r_gp.get("applied"):
                        failures.append(f"choose_free_great_person({src_kind}) 未落地: {r_gp}")

        # 6) 若当前有待抉择考古遗址，自动选择首个合法项
        arch = spec.get("archaeology") or {}
        if arch.get("has_pending_dig") and (arch.get("available_choices") or []):
            first_choice = arch["available_choices"][0]["choice_name"]
            r_arch = check(
                f"考古抉择 ({first_choice})",
                "choose_archaeology_action",
                {"choice": first_choice, "plot_x": arch.get("plot_x"), "plot_y": arch.get("plot_y")},
            )
            if isinstance(r_arch, dict) and not r_arch.get("applied"):
                failures.append(f"choose_archaeology_action 未落地: {r_arch}")

    print("—— 阶段 3：Logs/Lua.log 错误审计 ——")
    log_errors = audit_lua_log(args.lua_log)
    if log_errors:
        for line in log_errors[:20]:
            print(f"  [Lua.log 错误] {line}")
        failures.append(f"Lua.log 发现 {len(log_errors)} 条 CAB 相关错误")
    else:
        print("  [通过] Logs/Lua.log 零语法与运行时错误")

    if failures:
        print(f"—— WP-C 实机烟测失败（{len(failures)} 项）——")
        for f in failures:
            print(f"  * {f}")
        return 1

    print("—— WP-C 实机烟测全部通过 ——")
    return 0


if __name__ == "__main__":
    sys.exit(main())

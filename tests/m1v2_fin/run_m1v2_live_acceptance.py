#!/usr/bin/env python3
"""
M1-V2 WP-FIN 原生《文明5：BNW v1.0.3.279》+ IGE 实机全景总验收驱动脚本。

职责：
  在正式部署态（零临时垫片、CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL = false）下，
  一次性完成 M1-V2 全量只读/诊断查询全景验真、动态实体上下文查询验真、
  16KB 繁/简中文与 4 字节 Emoji 大载荷分片回环压测、Oracle 默认闭锁安全验真、
  可选跨回合推进闭环（--run-turn-loop）以及 Logs/Lua.log 零错误审计。

用法：
  # 默认模式（零存档写副作用）：全量只读全景 + 分片压测 + Oracle 闭锁 + Lua.log 审计
  python Civ5AgentBridge/tests/m1v2_fin/run_m1v2_live_acceptance.py

  # 附带跨回合推进联调（会在当前存档尝试执行一次 end_turn 并等待下一回合自动推送）
  python Civ5AgentBridge/tests/m1v2_fin/run_m1v2_live_acceptance.py --run-turn-loop
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

TESTS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TESTS_DIR / "m1sub4"))

from live_smoke_client import (  # noqa: E402
    DEFAULT_DB_PATH,
    DEFAULT_LUA_LOG_PATH,
    LiveSqliteBridgeClient,
    _configure_stdio,
)

# 无需实体 ID 的全量无状态/默认参数只读查询清单（22 项，覆盖 V1 + WP-A ~ WP-E 全域）
STATELESS_READONLY_METHODS: list[tuple[str, dict, tuple[str, ...]]] = [
    ("ping", {"echo": "m1v2_fin_live"}, ("pong", "turn", "status")),
    ("get_turn_overview", {}, ("turn_number", "player_civ", "end_turn_status")),
    ("get_empire_economy", {"include_details": True}, ("gold", "gold_breakdown", "resource_details")),
    ("get_visibility_summary", {}, ("visible_enemies", "visible_enemy_cities")),
    ("get_end_turn_status", {}, ("can_end_turn_now", "blocking_type_name")),
    ("get_research_options", {}, ("science_per_turn", "available_techs")),
    ("get_policy_options", {}, ("culture", "policy_branches")),
    ("get_game_metadata", {}, ("game_speed", "map_width", "map_height")),
    ("get_explored_map", {"page": 1, "page_size": 200}, ("revealed_total", "tiles")),
    ("get_notifications", {}, ("count", "notifications")),
    ("get_tech_tree", {}, ("total_count", "techs")),
    ("get_pending_city_capture", {}, ("has_pending_capture",)),
    ("get_religion_overview", {}, ("faith", "world_religions")),
    ("get_ideology_and_special_choices", {}, ("ideology", "great_person_choices")),
    ("get_diplomacy_overview", {}, ("major_civs", "met_major_civ_count")),
    ("get_pending_diplo_prompt", {}, ("has_pending_prompt", "in_leader_view")),
    ("get_city_states_overview", {}, ("city_states", "met_city_state_count")),
    ("get_trade_routes_overview", {}, ("num_routes_available", "active_routes")),
    ("get_espionage_overview", {}, ("spies",)),
    ("get_world_congress_overview", {}, ("league_founded",)),
    ("get_culture_and_tourism_overview", {}, ("my_tourism", "my_great_work_slots")),
    ("get_victory_and_demographics", {}, ("demographics", "victories")),
]

# 大载荷 UTF-8 分片压测目标规模（16KB，跨越至少 6 个 3KB SQLite 分片）
DEFAULT_CHUNK_TEST_BYTES = 16384


def _rtt_ms(resp) -> float:
    """兼容不同版本 LiveSqliteBridgeClient 响应对象的耗时字段。"""
    return float(getattr(resp, "rtt_ms", getattr(resp, "elapsed_ms", 0.0)))


def run_stateless_readonly_sweep(
    client: LiveSqliteBridgeClient,
    timeout_sec: float,
) -> tuple[list[dict], dict | None]:
    """
    依次调用全部 22 项无实体 ID 只读/诊断查询，校验 ok=True 及核心顶层键完整。

    为什么：在真实 BNW 引擎内端到端验证全部 V1 与 V2 领域采集器零崩溃、分片完整。
    输入：client（已建会话的 SQLite 桥接客户端）、timeout_sec（单次超时秒数）
    输出：(结果列表, get_turn_overview 返回的 data 字典或 None)
    """
    results: list[dict] = []
    overview_data: dict | None = None

    for method, params, required_keys in STATELESS_READONLY_METHODS:
        resp = client.send_rpc(method, params, timeout_sec=timeout_sec)
        rtt = _rtt_ms(resp)
        ok = bool(resp.ok)
        missing_keys: list[str] = []
        if ok and isinstance(resp.data, dict):
            missing_keys = [k for k in required_keys if k not in resp.data]
            if missing_keys:
                ok = False
        elif ok:
            ok = False
            missing_keys = list(required_keys)

        if method == "get_turn_overview" and ok and isinstance(resp.data, dict):
            overview_data = resp.data

        detail = (
            f"missing_keys={missing_keys}"
            if missing_keys
            else (str(resp.error) if not resp.ok else "ok")
        )
        results.append(
            {
                "category": "stateless_readonly",
                "method": method,
                "status": "PASS" if ok else "FAIL",
                "rtt_ms": round(rtt, 1),
                "detail": detail,
            }
        )
    return results, overview_data


def run_entity_context_sweep(
    client: LiveSqliteBridgeClient,
    overview_data: dict | None,
    timeout_sec: float,
) -> list[dict]:
    """
    基于 get_turn_overview 自动提取首个己方城市与单位 ID，验证 5 项实体上下文查询。

    为什么：覆盖 get_city_detail / get_city_production_options / get_city_citizens /
            get_unit_context / get_unit_promotions 等需要有效实体 ID 的接口。
    输入：client、overview_data（态势概览数据）、timeout_sec
    输出：实体级只读查询验收结果列表
    """
    results: list[dict] = []
    cities = (overview_data or {}).get("our_cities") or []
    units = (overview_data or {}).get("our_units") or []

    city_checks: list[tuple[str, dict, tuple[str, ...]]] = [
        ("get_city_detail", {"include_purchasable": True}, ("city", "yields", "production_state")),
        ("get_city_production_options", {}, ("city_id", "producible_units")),
        ("get_city_citizens", {}, ("city_id", "worked_plots", "specialist_buildings")),
    ]
    if cities and isinstance(cities[0], dict) and "city_id" in cities[0]:
        cid = cities[0]["city_id"]
        for method, extra, req_keys in city_checks:
            params = {"city_id": cid, **extra}
            resp = client.send_rpc(method, params, timeout_sec=timeout_sec)
            ok = bool(resp.ok) and isinstance(resp.data, dict) and all(k in resp.data for k in req_keys)
            results.append(
                {
                    "category": "entity_context",
                    "method": method,
                    "status": "PASS" if ok else "FAIL",
                    "rtt_ms": round(_rtt_ms(resp), 1),
                    "detail": f"city_id={cid}" if ok else f"city_id={cid}, err={resp.error}",
                }
            )
    else:
        for method, _, _ in city_checks:
            results.append(
                {
                    "category": "entity_context",
                    "method": method,
                    "status": "SKIP",
                    "rtt_ms": 0.0,
                    "detail": "当前存档尚无己方城市（如 Turn 0 未建城）",
                }
            )

    unit_checks: list[tuple[str, dict, tuple[str, ...]]] = [
        ("get_unit_context", {"radius": 2}, ("unit", "surrounding_tiles", "candidate_actions")),
        ("get_unit_promotions", {}, ("unit_id", "available_promotions")),
    ]
    if units and isinstance(units[0], dict) and "unit_id" in units[0]:
        uid = units[0]["unit_id"]
        for method, extra, req_keys in unit_checks:
            params = {"unit_id": uid, **extra}
            resp = client.send_rpc(method, params, timeout_sec=timeout_sec)
            ok = bool(resp.ok) and isinstance(resp.data, dict) and all(k in resp.data for k in req_keys)
            results.append(
                {
                    "category": "entity_context",
                    "method": method,
                    "status": "PASS" if ok else "FAIL",
                    "rtt_ms": round(_rtt_ms(resp), 1),
                    "detail": f"unit_id={uid}" if ok else f"unit_id={uid}, err={resp.error}",
                }
            )
    else:
        for method, _, _ in unit_checks:
            results.append(
                {
                    "category": "entity_context",
                    "method": method,
                    "status": "SKIP",
                    "rtt_ms": 0.0,
                    "detail": "当前存档尚无己方单位",
                }
            )

    return results


def run_security_and_chunk_checks(
    client: LiveSqliteBridgeClient,
    timeout_sec: float,
) -> list[dict]:
    """
    验证 WP-F Oracle 通道生产默认闭锁态以及 16KB UTF-8（繁/简中文+Emoji）分片无损回环。

    为什么：确保生产环境默认物理隔离超人类通道，且 SQLite 3KB UTF-8 分片边界零乱码。
    输入：client、timeout_sec
    输出：2 项专项验证结果列表
    """
    results: list[dict] = []

    # 1. Oracle 默认安全拒绝
    resp_ora = client.send_rpc("get_oracle_eval_snapshot", {}, timeout_sec=timeout_sec)
    ora_ok = (not resp_ora.ok) and (resp_ora.error == "Oracle eval channel is disabled")
    results.append(
        {
            "category": "security_and_chunk",
            "method": "get_oracle_eval_snapshot(default_disabled)",
            "status": "PASS" if ora_ok else "FAIL",
            "rtt_ms": round(_rtt_ms(resp_ora), 1),
            "detail": f"ok={resp_ora.ok}, error={resp_ora.error}",
        }
    )

    # 2. 16KB UTF-8（简体/繁体/4字节Emoji）大载荷分片压测
    unit_sample = "文明5智能体指揮系統🚀⚔️🏛️繁體測試-"
    repeat_cnt = max(1, DEFAULT_CHUNK_TEST_BYTES // len(unit_sample.encode("utf-8")) + 1)
    payload_str = unit_sample * repeat_cnt
    payload_bytes = len(payload_str.encode("utf-8"))
    resp_chunk = client.send_rpc(
        "test_large_payload",
        {"payload": payload_str, "target_bytes": payload_bytes, "use_chunk": True},
        timeout_sec=max(timeout_sec, 10.0),
    )
    chunk_ok = (
        bool(resp_chunk.ok)
        and isinstance(resp_chunk.data, dict)
        and resp_chunk.data.get("received_len") == payload_bytes
        and int(resp_chunk.data.get("generated_len", 0)) >= payload_bytes
    )
    results.append(
        {
            "category": "security_and_chunk",
            "method": f"test_large_payload({payload_bytes}B_UTF8)",
            "status": "PASS" if chunk_ok else "FAIL",
            "rtt_ms": round(_rtt_ms(resp_chunk), 1),
            "detail": (
                f"rx={resp_chunk.data.get('received_len')}B, tx={resp_chunk.data.get('generated_len')}B"
                if isinstance(resp_chunk.data, dict)
                else str(resp_chunk.error)
            ),
        }
    )

    return results


def run_optional_turn_loop(
    client: LiveSqliteBridgeClient,
    overview_data: dict | None,
    timeout_sec: float,
) -> list[dict]:
    """
    可选跨回合推进联调：调用 end_turn(auto_skip_ready_units=True) 并监听新回合自动推送。

    为什么：验证 M1-V2 无人值守推进回合、跨帧 MISSION_SKIP 吸收与 turn_overview_auto_seq 递增。
    输入：client、overview_data、timeout_sec
    输出：跨回合推进验证结果列表
    """
    results: list[dict] = []
    turn_before = (overview_data or {}).get("turn_number")
    hb_before = client.send_rpc("ping", {"echo": "before_end_turn"}, timeout_sec=timeout_sec)
    seq_before = (hb_before.data or {}).get("turn_seq", 0) if isinstance(hb_before.data, dict) else 0

    resp = client.send_rpc("end_turn", {"auto_skip_ready_units": True}, timeout_sec=timeout_sec)
    # 吸收原生 MISSION_SKIP 跨 1 帧落地
    if (
        resp.ok
        and isinstance(resp.data, dict)
        and resp.data.get("status") == "BLOCKED"
        and resp.data.get("auto_skipped_unit_ids")
    ):
        time.sleep(0.25)
        resp = client.send_rpc("end_turn", {"auto_skip_ready_units": True}, timeout_sec=timeout_sec)

    if not resp.ok or not isinstance(resp.data, dict):
        results.append(
            {
                "category": "turn_loop",
                "method": "end_turn(auto_skip_ready_units=true)",
                "status": "FAIL",
                "rtt_ms": round(_rtt_ms(resp), 1),
                "detail": f"error={resp.error}",
            }
        )
        return results

    st = resp.data.get("status")
    if st == "BLOCKED":
        blocking = (resp.data.get("blocking_info") or {}).get("blocking_type_name")
        results.append(
            {
                "category": "turn_loop",
                "method": "end_turn(auto_skip_ready_units=true)",
                "status": "SKIP",
                "rtt_ms": round(_rtt_ms(resp), 1),
                "detail": f"存在硬阻塞 {blocking}（需先决策该硬阻塞再切回合）",
            }
        )
        return results

    results.append(
        {
            "category": "turn_loop",
            "method": "end_turn(auto_skip_ready_units=true)",
            "status": "PASS" if st == "WAITING_NEXT_TURN" else "FAIL",
            "rtt_ms": round(_rtt_ms(resp), 1),
            "detail": f"status={st}, turn_before={turn_before}, seq_before={seq_before}",
        }
    )

    # 轮询等待下一回合自动推送（最多 30s）
    t_start = time.perf_counter()
    new_turn = None
    new_seq = seq_before
    while time.perf_counter() - t_start < 30.0:
        time.sleep(0.5)
        p = client.send_rpc("ping", {"echo": "wait_next_turn"}, timeout_sec=timeout_sec)
        if p.ok and isinstance(p.data, dict):
            cur_seq = p.data.get("turn_seq", 0)
            cur_turn = p.data.get("turn")
            if p.data.get("is_turn_active") and (cur_seq > seq_before or (turn_before is not None and cur_turn != turn_before)):
                new_turn = cur_turn
                new_seq = cur_seq
                break

    results.append(
        {
            "category": "turn_loop",
            "method": "wait_next_turn_sync",
            "status": "PASS" if new_turn is not None else "FAIL",
            "rtt_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
            "detail": f"turn: {turn_before}->{new_turn}, turn_seq: {seq_before}->{new_seq}",
        }
    )
    return results


def audit_lua_log(log_path: Path) -> list[str]:
    """
    扫描 Logs/Lua.log 中与 Civ5AgentBridge / CAB_ 相关的语法或运行时错误行。

    输入：log_path（Logs/Lua.log 路径）
    输出：匹配到的错误行列表（空列表表示零错误）
    """
    if not log_path.is_file():
        return [f"Lua.log 不存在: {log_path}"]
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
    """CLI 主入口：执行 M1-V2 全景实机总验收并打印结构化结果汇总。"""
    _configure_stdio()
    parser = argparse.ArgumentParser(description="M1-V2 WP-FIN 原生 BNW 实机全景总验收")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--lua-log", type=Path, default=DEFAULT_LUA_LOG_PATH)
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--run-turn-loop", action="store_true", help="可选：附带执行一次跨回合推进验证")
    parser.add_argument("--json-report", type=Path, default=None, help="可选：保存实机验收 JSON 报告")
    args = parser.parse_args()

    print("=" * 76)
    print("M1-V2 WP-FIN 原生 BNW 实机全景总验收")
    print("=" * 76)

    client = LiveSqliteBridgeClient(db_path=args.db)
    client.start_new_session()

    all_results: list[dict] = []

    stateless_res, overview_data = run_stateless_readonly_sweep(client, args.timeout)
    all_results.extend(stateless_res)

    entity_res = run_entity_context_sweep(client, overview_data, args.timeout)
    all_results.extend(entity_res)

    sec_res = run_security_and_chunk_checks(client, args.timeout)
    all_results.extend(sec_res)

    if args.run_turn_loop:
        turn_res = run_optional_turn_loop(client, overview_data, args.timeout)
        all_results.extend(turn_res)

    for item in all_results:
        print(
            f"  [{item['status']:4s}] {item['method']:<42} "
            f"({item['rtt_ms']:6.1f}ms) | {item['detail']}"
        )

    lua_errors = audit_lua_log(args.lua_log)
    print(f"\n[Lua.log] 桥接相关错误数: {len(lua_errors)}")
    for err in lua_errors[:10]:
        print(f"  [LUA_ERR] {err}")

    pass_cnt = sum(1 for r in all_results if r["status"] == "PASS")
    skip_cnt = sum(1 for r in all_results if r["status"] == "SKIP")
    fail_cnt = sum(1 for r in all_results if r["status"] == "FAIL")
    overall_ok = (fail_cnt == 0) and (len(lua_errors) == 0)

    if args.json_report is not None:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(
            json.dumps(
                {
                    "overall_ok": overall_ok,
                    "pass": pass_cnt,
                    "skip": skip_cnt,
                    "fail": fail_cnt,
                    "lua_log_errors": lua_errors,
                    "results": all_results,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    print("\n" + "=" * 76)
    print(
        f"WP-FIN 实机全景总验收结论: {'PASS' if overall_ok else 'FAIL'} "
        f"(PASS={pass_cnt}, SKIP={skip_cnt}, FAIL={fail_cnt}, LuaErr={len(lua_errors)})"
    )
    print("=" * 76)
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

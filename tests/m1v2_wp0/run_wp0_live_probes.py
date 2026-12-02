# -*- coding: utf-8 -*-
"""
模块名称：tests/m1v2_wp0/run_wp0_live_probes.py
职责说明：
    M1-V2 WP-0 前置技术验证实机探针驱动客户端。
    独立对接 ModUserData/Civ5WP0Probe-1.db（支持 wp0_ingame 与 wp0_diplo 双通道），
    覆盖 EXP-V2-01 ~ EXP-V2-06 全部实机关键点与 Logs/Lua.log 审计。

常用示例：
    python Civ5AgentBridge/tests/m1v2_wp0/run_wp0_live_probes.py status
    python Civ5AgentBridge/tests/m1v2_wp0/run_wp0_live_probes.py exp01-monitor --seconds 8
    python Civ5AgentBridge/tests/m1v2_wp0/run_wp0_live_probes.py exp01-respond --channel diplo --mode leave
    python Civ5AgentBridge/tests/m1v2_wp0/run_wp0_live_probes.py exp02-capture --decision puppet --dismiss-popup
    python Civ5AgentBridge/tests/m1v2_wp0/run_wp0_live_probes.py exp03-deal --target 1 --mode open_borders --action equalize --close-after
    python Civ5AgentBridge/tests/m1v2_wp0/run_wp0_live_probes.py exp04-blocking --kind pantheon
    python Civ5AgentBridge/tests/m1v2_wp0/run_wp0_live_probes.py exp05-unit --unit-id 8192 --action list_actions
    python Civ5AgentBridge/tests/m1v2_wp0/run_wp0_live_probes.py exp06-map --page-size 400 --include-tiles
    python Civ5AgentBridge/tests/m1v2_wp0/run_wp0_live_probes.py audit-log
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys
import time
from typing import Any
import uuid

CIV5_USER_DIR = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = CIV5_USER_DIR / "ModUserData" / "Civ5WP0Probe-1.db"
DEFAULT_LUA_LOG_PATH = CIV5_USER_DIR / "Logs" / "Lua.log"
CHUNK_BYTES = 3000


def _configure_stdio() -> None:
    """在非 TTY 管道下切至 UTF-8，防止中文输出触发 Windows GBK 异常。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            is_utf8 = (stream.encoding or "").lower().replace("-", "") == "utf8"
            if not stream.isatty() and not is_utf8:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _split_utf8_chunks(text: str, max_bytes: int = CHUNK_BYTES) -> list[str]:
    """按 UTF-8 字符边界切分字符串，避免分片截断多字节字符。"""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return [text]
    chunks: list[str] = []
    pos = 0
    n = len(raw)
    while pos < n:
        end = min(pos + max_bytes, n)
        if end < n:
            while end > pos and (raw[end] & 0xC0) == 0x80:
                end -= 1
            if end == pos:
                end = min(pos + max_bytes, n)
        chunks.append(raw[pos:end].decode("utf-8"))
        pos = end
    return chunks


def _read_chunked(db_path: Path, key: str) -> str | None:
    """以短连接 + text_factory=bytes 无损读取 SimpleValues 载荷。"""
    if not db_path.exists():
        return None
    for attempt in range(8):
        conn = None
        try:
            conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=5.0)
            conn.text_factory = bytes
            cur = conn.cursor()
            cur.execute("SELECT Value FROM SimpleValues WHERE Name = ?", (f"{key}#chunk_count",))
            row_cnt = cur.fetchone()
            cnt = 0
            if row_cnt and row_cnt[0] is not None:
                try:
                    cnt = int(row_cnt[0].decode("utf-8") if isinstance(row_cnt[0], bytes) else str(row_cnt[0]))
                except ValueError:
                    cnt = 0
            if cnt > 0:
                buf = bytearray()
                for i in range(1, cnt + 1):
                    cur.execute("SELECT Value FROM SimpleValues WHERE Name = ?", (f"{key}#chunk_{i}",))
                    r = cur.fetchone()
                    if not r or r[0] is None:
                        return None
                    piece = r[0] if isinstance(r[0], bytes) else str(r[0]).encode("utf-8")
                    buf.extend(piece)
                return buf.decode("utf-8", errors="replace")
            cur.execute("SELECT Value FROM SimpleValues WHERE Name = ?", (key,))
            row = cur.fetchone()
            if not row or row[0] is None:
                return None
            return row[0].decode("utf-8", errors="replace") if isinstance(row[0], bytes) else str(row[0])
        except sqlite3.OperationalError:
            time.sleep(0.05 * (attempt + 1))
        finally:
            if conn is not None:
                conn.close()
    return None


def _read_json(db_path: Path, key: str) -> Any:
    """读取并解码 JSON 键。"""
    raw = _read_chunked(db_path, key)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw_text": raw}


def call_probe_rpc(
    db_path: Path,
    channel: str,
    method: str,
    params: dict[str, Any] | None = None,
    timeout_sec: float = 8.0,
) -> dict[str, Any]:
    """向指定探针通道（ingame 或 diplo）发送原子 RPC 并等待回执。"""
    if not db_path.exists():
        raise FileNotFoundError(f"未找到 WP-0 探针数据库: {db_path}（请确认已启用 Civ5 WP-0 Technical Probe 并进图）")
    prefix = "wp0_diplo" if channel == "diplo" else "wp0_ingame"
    session_id = f"wp0_{uuid.uuid4().hex[:10]}"
    req_id = 1
    payload = json.dumps({"method": method, "params": params or {}}, ensure_ascii=False)
    chunks = _split_utf8_chunks(payload)

    t0 = time.perf_counter()
    for attempt in range(10):
        conn = None
        try:
            conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            cur.execute("INSERT OR REPLACE INTO SimpleValues(Name, Value) VALUES (?, ?)", (f"{prefix}_resp_id", "0"))
            cur.execute("INSERT OR REPLACE INTO SimpleValues(Name, Value) VALUES (?, ?)", (f"{prefix}_session_id", session_id))
            if len(chunks) == 1:
                cur.execute("INSERT OR REPLACE INTO SimpleValues(Name, Value) VALUES (?, ?)", (f"{prefix}_request#chunk_count", "0"))
                cur.execute("INSERT OR REPLACE INTO SimpleValues(Name, Value) VALUES (?, ?)", (f"{prefix}_request", chunks[0]))
            else:
                for idx, piece in enumerate(chunks, start=1):
                    cur.execute(
                        "INSERT OR REPLACE INTO SimpleValues(Name, Value) VALUES (?, ?)",
                        (f"{prefix}_request#chunk_{idx}", piece),
                    )
                cur.execute(
                    "INSERT OR REPLACE INTO SimpleValues(Name, Value) VALUES (?, ?)",
                    (f"{prefix}_request#chunk_count", str(len(chunks))),
                )
                cur.execute(
                    "INSERT OR REPLACE INTO SimpleValues(Name, Value) VALUES (?, ?)",
                    (f"{prefix}_request", f"__CHUNKED__:{len(payload.encode('utf-8'))}"),
                )
            cur.execute("INSERT OR REPLACE INTO SimpleValues(Name, Value) VALUES (?, ?)", (f"{prefix}_req_id", str(req_id)))
            cur.execute("COMMIT")
            break
        except sqlite3.OperationalError:
            if conn is not None:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            time.sleep(0.08 * (attempt + 1))
        finally:
            if conn is not None:
                conn.close()
    else:
        raise TimeoutError("写入探针 RPC 请求持续遇锁超时")

    deadline = time.perf_counter() + timeout_sec
    while time.perf_counter() < deadline:
        resp_id_str = _read_chunked(db_path, f"{prefix}_resp_id")
        if resp_id_str and resp_id_str.strip() == str(req_id):
            resp = _read_json(db_path, f"{prefix}_response") or {}
            resp["_rtt_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            resp["_channel"] = channel
            return resp
        time.sleep(0.05)

    raise TimeoutError(f"通道 [{channel}] 调用 {method} 超时（>{timeout_sec}s），可能该上下文 SetUpdate 当前被暂停")


def cmd_status(db_path: Path) -> None:
    """打印 InGame 与 Diplo 双上下文心跳快照。"""
    out = {
        "db_exists": db_path.exists(),
        "ingame_hb": _read_json(db_path, "wp0_ingame_hb"),
        "diplo_hb": _read_json(db_path, "wp0_diplo_hb"),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_exp01_monitor(db_path: Path, seconds: float) -> None:
    """持续采样双上下文 ticks 增量，实证领袖界面期间哪条 SetUpdate 保持存活。"""
    print(f"开始监控双上下文帧计数（共 {seconds:.1f}s，请在游戏内打开或触发 AI 领袖外交界面）...")
    t_end = time.perf_counter() + seconds
    prev_in, prev_dp = None, None
    while time.perf_counter() < t_end:
        in_hb = _read_json(db_path, "wp0_ingame_hb") or {}
        dp_hb = _read_json(db_path, "wp0_diplo_hb") or {}
        in_t = in_hb.get("ticks")
        dp_t = dp_hb.get("ticks")
        d_in = (in_t - prev_in) if (in_t is not None and prev_in is not None) else 0
        d_dp = (dp_t - prev_dp) if (dp_t is not None and prev_dp is not None) else 0
        prev_in, prev_dp = in_t, dp_t
        print(
            f"[t={time.strftime('%H:%M:%S')}] "
            f"INGAME ticks={in_t} (+{d_in}, leader={in_hb.get('in_leader_view')}, stage={in_hb.get('stage')}) | "
            f"DIPLO ticks={dp_t} (+{d_dp}, leader={dp_hb.get('in_leader_view')}, stage={dp_hb.get('stage')})"
        )
        time.sleep(0.8)


def cmd_audit_log(log_path: Path) -> None:
    """审计 Logs/Lua.log 中的 WP0 输出与 Runtime Error。"""
    if not log_path.exists():
        print(f"未找到日志文件: {log_path}")
        return
    text = log_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    err_lines = [ln for ln in lines if "Runtime Error" in ln or "Syntax Error" in ln or "WP0_Probe" in ln]
    print(f"Lua.log 总行数: {len(lines)}, 匹配错误/WP0 行数: {len(err_lines)}")
    for ln in err_lines[-40:]:
        print("  ", ln)


def main() -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="M1-V2 WP-0 实机技术验证驱动工具")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="查看双上下文心跳快照")
    p_rstat = sub.add_parser("rpc-status", help="通过 RPC 查询完整探针状态（含单位与敌城）")
    p_rstat.add_argument("--channel", choices=["ingame", "diplo"], default="ingame")

    p_mon = sub.add_parser("exp01-monitor", help="监控 InGame 与 Diplo 帧循环存活度")
    p_mon.add_argument("--seconds", type=float, default=8.0)

    p_resp = sub.add_parser("exp01-respond", help="响应外交弹窗并退出领袖界面")
    p_resp.add_argument("--channel", choices=["ingame", "diplo"], default="diplo")
    p_resp.add_argument("--mode", default="leave", help="leave|propose|equalize|refuse_demand|refuse_request|diplo_event")
    p_resp.add_argument("--target-player", type=int, default=None)
    p_resp.add_argument("--event-name", default="")
    p_resp.add_argument("--data1", type=int, default=0)
    p_resp.add_argument("--data2", type=int, default=0)
    p_resp.add_argument("--also-leave", action="store_true")

    p_cap = sub.add_parser("exp02-capture", help="处置攻城占领弹窗")
    p_cap.add_argument("--city-id", type=int, default=None)
    p_cap.add_argument("--decision", choices=["annex", "puppet", "raze", "liberate"], default="puppet")
    p_cap.add_argument("--liberated-player", type=int, default=None)
    p_cap.add_argument("--dismiss-popup", action="store_true")

    p_deal = sub.add_parser("exp03-deal", help="测试主动双边外交交易与议和")
    p_deal.add_argument("--target", type=int, required=True)
    p_deal.add_argument("--mode", choices=["open_borders", "embassy", "gold_gift", "peace"], default="open_borders")
    p_deal.add_argument("--action", choices=["equalize", "propose", "none"], default="equalize")
    p_deal.add_argument("--gold", type=int, default=10)
    p_deal.add_argument("--open-leader", action="store_true")
    p_deal.add_argument("--close-after", action="store_true")

    p_blk = sub.add_parser("exp04-blocking", help="测试解除回合硬阻塞")
    p_blk.add_argument("--kind", required=True, help="pantheon|religion|reformation|ideology|free_gp|faith_gp|maya|archaeology|steal_tech|league_abstain")
    p_blk.add_argument("--belief-id", type=int, default=None)
    p_blk.add_argument("--religion-id", type=int, default=None)
    p_blk.add_argument("--branch-id", type=int, default=None)
    p_blk.add_argument("--unit-type-id", type=int, default=None)
    p_blk.add_argument("--unit-index", type=int, default=None)
    p_blk.add_argument("--choice", type=int, default=1)
    p_blk.add_argument("--tech-id", type=int, default=None)
    p_blk.add_argument("--target-player", type=int, default=None)

    p_unit = sub.add_parser("exp05-unit", help="测试单位特殊任务与精确战损预测")
    p_unit.add_argument("--unit-id", type=int, required=True)
    p_unit.add_argument("--action", choices=["list_actions", "combat_preview", "handle_action", "push_mission"], default="list_actions")
    p_unit.add_argument("--action-type", default="")
    p_unit.add_argument("--mission-type", default="")
    p_unit.add_argument("--target-x", type=int, default=None)
    p_unit.add_argument("--target-y", type=int, default=None)
    p_unit.add_argument("--data1", type=int, default=0)
    p_unit.add_argument("--data2", type=int, default=0)
    p_unit.add_argument("--declare-war-player", type=int, default=None)

    p_map = sub.add_parser("exp06-map", help="大地图已探索地块扫描耗时与分片压测")
    p_map.add_argument("--page", type=int, default=1)
    p_map.add_argument("--page-size", type=int, default=400)
    p_map.add_argument("--include-tiles", action="store_true")

    sub.add_parser("audit-log", help="审计 Logs/Lua.log 错误")

    args = parser.parse_args()
    if args.cmd == "status":
        cmd_status(args.db)
        return 0
    if args.cmd == "exp01-monitor":
        cmd_exp01_monitor(args.db, args.seconds)
        return 0
    if args.cmd == "audit-log":
        cmd_audit_log(DEFAULT_LUA_LOG_PATH)
        return 0

    if args.cmd == "rpc-status":
        res = call_probe_rpc(args.db, args.channel, "probe_status", {})
    elif args.cmd == "exp01-respond":
        res = call_probe_rpc(
            args.db,
            args.channel,
            "probe_diplo_respond",
            {
                "mode": args.mode,
                "target_player": args.target_player,
                "event_name": args.event_name,
                "data1": args.data1,
                "data2": args.data2,
                "also_leave": args.also_leave,
            },
        )
    elif args.cmd == "exp02-capture":
        res = call_probe_rpc(
            args.db,
            "ingame",
            "probe_city_capture_resolve",
            {
                "city_id": args.city_id,
                "decision": args.decision,
                "liberated_player": args.liberated_player,
                "dismiss_popup": args.dismiss_popup,
            },
        )
    elif args.cmd == "exp03-deal":
        res = call_probe_rpc(
            args.db,
            "ingame",
            "probe_active_deal",
            {
                "target_player": args.target,
                "mode": args.mode,
                "action": args.action,
                "gold": args.gold,
                "open_leader": args.open_leader,
                "close_after": args.close_after,
            },
        )
    elif args.cmd == "exp04-blocking":
        res = call_probe_rpc(
            args.db,
            "ingame",
            "probe_blocking_resolve",
            {
                "kind": args.kind,
                "belief_id": args.belief_id,
                "religion_id": args.religion_id,
                "branch_id": args.branch_id,
                "unit_type_id": args.unit_type_id,
                "unit_index": args.unit_index,
                "choice": args.choice,
                "tech_id": args.tech_id,
                "target_player": args.target_player,
            },
        )
    elif args.cmd == "exp05-unit":
        res = call_probe_rpc(
            args.db,
            "ingame",
            "probe_unit_and_combat",
            {
                "unit_id": args.unit_id,
                "action": args.action,
                "action_type": args.action_type,
                "mission_type": args.mission_type,
                "target_x": args.target_x,
                "target_y": args.target_y,
                "data1": args.data1,
                "data2": args.data2,
                "declare_war_player": args.declare_war_player,
            },
        )
    elif args.cmd == "exp06-map":
        res = call_probe_rpc(
            args.db,
            "ingame",
            "probe_map_bench",
            {
                "page": args.page,
                "page_size": args.page_size,
                "include_tiles": args.include_tiles,
            },
        )
    else:
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())

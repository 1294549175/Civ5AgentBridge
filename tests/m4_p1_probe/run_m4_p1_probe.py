# -*- coding: utf-8 -*-
"""
模块名称：tests/m4_p1_probe/run_m4_p1_probe.py
职责说明：
    M4-P1 会话 1（BNW 原生寻路探针）Python 驱动客户端与证据归档工具。
    独立对接 ModUserData/Civ5M4P1Probe-1.db，支持：
      - status / ping：检查探针心跳与游戏状态
      - api-surface：反射核验 Unit/Plot/UI/Map 寻路方法存在性与类型
      - units：列出活动玩家存活单位
      - probe-path：核验 GeneratePath / GetPathEndTurnPlot / MovementCost 签名、
                    副作用，并自动与 Events.UIPathFinderUpdate 原版 UI 路径对照
      - probe-cache：跨单位交错查询，验证寻路缓存归属与选区/命令队列零副作用
      - ui-log：读取、轮询监听或清空原版 UI 路径捕获缓冲
      - fog-pair / fog-diff：战争迷雾防泄露配对快照采集与自动化差异判定
      - audit-log：扫描 Logs/Lua.log 核查探针运行期零 Runtime Error
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
import time
from typing import Any
import uuid

CIV5_USER_DIR = Path(__file__).resolve().parents[3]
PROBE_DIR = Path(__file__).resolve().parent
RESULTS_DIR = PROBE_DIR / "results"
DEFAULT_DB_PATH = CIV5_USER_DIR / "ModUserData" / "Civ5M4P1Probe-1.db"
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
    method: str,
    params: dict[str, Any] | None = None,
    timeout_sec: float = 8.0,
) -> dict[str, Any]:
    """向 Civ5M4P1Probe 通道发送原子 RPC 请求并等待回执。"""
    if not db_path.exists():
        raise FileNotFoundError(
            f"未找到探针数据库: {db_path}（请确认已启用 Civ5 M4-P1 Path Probe 并进入游戏地图）"
        )
    prefix = "m4p1"
    session_id = f"m4p1_{uuid.uuid4().hex[:10]}"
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
            if isinstance(resp, dict):
                resp["_rtt_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            return resp
        time.sleep(0.05)

    raise TimeoutError(f"调用探针方法 {method} 超时（>{timeout_sec}s），请确认游戏处于局内且未卡在菜单")


def _save_result(name: str, data: Any, explicit_path: str | None = None) -> Path:
    """将探针 JSON 结果落盘至 results/ 目录或指定路径。"""
    if explicit_path:
        out_path = Path(explicit_path)
    else:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = RESULTS_DIR / f"{name}_{stamp}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def _parse_targets_arg(raw_targets: list[str]) -> list[dict[str, Any]]:
    """解析形如 x,y 或 x,y:label 的命令行目标坐标参数。"""
    parsed: list[dict[str, Any]] = []
    for item in raw_targets:
        label = ""
        coord_part = item
        if ":" in item:
            coord_part, label = item.split(":", 1)
        parts = coord_part.split(",")
        if len(parts) != 2:
            raise ValueError(f"目标格式应为 x,y 或 x,y:label，收到: {item}")
        parsed.append({
            "target_x": int(parts[0].strip()),
            "target_y": int(parts[1].strip()),
            "label": label.strip(),
        })
    return parsed


def compare_fog_snapshots(baseline: dict[str, Any], variant: dict[str, Any]) -> dict[str, Any]:
    """
    对两份迷雾配对快照执行机器级严格比对。
    做什么：先核查两份快照的玩家可见视野指纹是否 100% 一致，再逐目标比较
            GeneratePath、GetPathEndTurnPlot、邻边 MovementCost 及 UIPathFinderUpdate。
    为什么：只有玩家可见输入完全一致时，原生寻路输出差异才构成确凿的迷雾泄露证据。
    输入：baseline（基线快照字典）、variant（隐藏敌军/ZOC 变更后的快照字典）。
    输出：包含 visible_input_identical、fog_leak_detected 与明细差异的判定字典。
    """
    base_vis = baseline.get("player_visible_fingerprint", [])
    var_vis = variant.get("player_visible_fingerprint", [])
    vis_diffs: list[dict[str, Any]] = []
    base_map = {(t.get("x"), t.get("y")): t for t in base_vis if isinstance(t, dict)}
    var_map = {(t.get("x"), t.get("y")): t for t in var_vis if isinstance(t, dict)}
    for coord in sorted(set(base_map.keys()) | set(var_map.keys())):
        if base_map.get(coord) != var_map.get(coord):
            vis_diffs.append({
                "coord": list(coord),
                "baseline": base_map.get(coord),
                "variant": var_map.get(coord),
            })

    target_diffs: list[dict[str, Any]] = []
    base_targets = baseline.get("target_probes", [])
    var_targets = variant.get("target_probes", [])
    for idx in range(max(len(base_targets), len(var_targets))):
        bt = base_targets[idx] if idx < len(base_targets) else None
        vt = var_targets[idx] if idx < len(var_targets) else None
        if bt is None or vt is None:
            target_diffs.append({"index": idx, "reason": "target_count_mismatch"})
            continue
        diffs_for_target: dict[str, Any] = {}
        for field in ("generate_result", "end_turn_plot"):
            if bt.get(field) != vt.get(field):
                diffs_for_target[field] = {"baseline": bt.get(field), "variant": vt.get(field)}
        # 比较 UI 路径核心字段（忽略 seq/tick 差异）
        b_ui = bt.get("latest_ui_path")
        v_ui = vt.get("latest_ui_path")
        if isinstance(b_ui, dict) and isinstance(v_ui, dict):
            ui_core_fields = ("next_step", "turn1_end", "eta_turns", "nodes")
            b_core = {k: b_ui.get(k) for k in ui_core_fields}
            v_core = {k: v_ui.get(k) for k in ui_core_fields}
            if b_core != v_core:
                diffs_for_target["ui_path"] = {"baseline": b_core, "variant": v_core}
        if diffs_for_target:
            target_diffs.append({
                "index": idx,
                "label": bt.get("label") or vt.get("label") or "",
                "target": [bt.get("target_x"), bt.get("target_y")],
                "diffs": diffs_for_target,
            })

    # 比较起点邻边 MovementCost（忽略 plot 中非可见单位字段，聚焦 movement_cost_calls）
    adj_diffs: list[dict[str, Any]] = []
    b_adj = {a.get("dir"): a.get("movement_cost_calls") for a in baseline.get("adjacent_movement_costs", []) if isinstance(a, dict)}
    v_adj = {a.get("dir"): a.get("movement_cost_calls") for a in variant.get("adjacent_movement_costs", []) if isinstance(a, dict)}
    for d in sorted(set(b_adj.keys()) | set(v_adj.keys())):
        if b_adj.get(d) != v_adj.get(d):
            adj_diffs.append({"dir": d, "baseline": b_adj.get(d), "variant": v_adj.get(d)})

    visible_identical = len(vis_diffs) == 0
    leak_detected = len(target_diffs) > 0 or len(adj_diffs) > 0
    return {
        "visible_input_identical": visible_identical,
        "visible_input_diff_count": len(vis_diffs),
        "visible_input_diffs": vis_diffs[:10],
        "fog_leak_detected": leak_detected,
        "target_diff_count": len(target_diffs),
        "target_diffs": target_diffs,
        "adjacent_cost_diff_count": len(adj_diffs),
        "adjacent_cost_diffs": adj_diffs,
        "verdict": (
            "INVALID_PAIR_VISIBLE_INPUT_CHANGED"
            if not visible_identical
            else ("FOG_LEAK_DETECTED_FALLBACK_TO_PYTHON" if leak_detected else "FOG_SAFE_MATCH")
        ),
    }


def cmd_status(args: argparse.Namespace) -> None:
    """打印探针心跳并尝试执行一次 ping。"""
    db_path = Path(args.db)
    out: dict[str, Any] = {
        "db_exists": db_path.exists(),
        "heartbeat": _read_json(db_path, "m4p1_hb"),
    }
    if db_path.exists() and not args.hb_only:
        try:
            out["ping"] = call_probe_rpc(db_path, "ping", {}, timeout_sec=args.timeout)
        except Exception as exc:  # noqa: BLE001
            out["ping_error"] = str(exc)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_api_surface(args: argparse.Namespace) -> None:
    """执行 API 反射检查并保存结果。"""
    params = {"unit_id": args.unit_id} if args.unit_id is not None else {}
    resp = call_probe_rpc(Path(args.db), "inspect_api_surface", params, timeout_sec=args.timeout)
    saved = _save_result("api_surface", resp, args.out)
    print(json.dumps(resp, ensure_ascii=False, indent=2))
    print(f"\n[已保存] {saved}", file=sys.stderr)


def cmd_units(args: argparse.Namespace) -> None:
    """列出当前活动玩家全部存活单位。"""
    resp = call_probe_rpc(Path(args.db), "list_units", {}, timeout_sec=args.timeout)
    print(json.dumps(resp, ensure_ascii=False, indent=2))


def cmd_probe_path(args: argparse.Namespace) -> None:
    """对目标执行原生寻路探针，并自动匹配同单位同目标的原版 UI 路径事件。"""
    db_path = Path(args.db)
    targets = _parse_targets_arg(args.targets)
    flag_variants = [int(x.strip()) for x in args.flags.split(",") if x.strip()]

    ui_resp = call_probe_rpc(db_path, "get_ui_path_log", {"unit_id": args.unit_id}, timeout_sec=args.timeout)
    ui_events = ui_resp.get("events", []) if isinstance(ui_resp, dict) else []

    entries: list[dict[str, Any]] = []
    for t in targets:
        probe_resp = call_probe_rpc(
            db_path,
            "probe_unit_path",
            {
                "unit_id": args.unit_id,
                "target_x": t["target_x"],
                "target_y": t["target_y"],
                "mode": args.mode,
                "flag_variants": flag_variants,
            },
            timeout_sec=args.timeout,
        )
        # 匹配最近一条同目标的 UIPathFinderUpdate 事件
        matched_ui = None
        for ev in reversed(ui_events):
            dest = ev.get("destination")
            if isinstance(dest, dict) and dest.get("x") == t["target_x"] and dest.get("y") == t["target_y"]:
                matched_ui = ev
                break
        entries.append({
            "label": t["label"],
            "target_x": t["target_x"],
            "target_y": t["target_y"],
            "native_probe": probe_resp,
            "matched_ui_path": matched_ui,
        })

    bundle = {
        "unit_id": args.unit_id,
        "flag_variants": flag_variants,
        "scenario_count": len(entries),
        "entries": entries,
    }
    saved = _save_result(f"probe_path_u{args.unit_id}", bundle, args.out)
    print(json.dumps(bundle, ensure_ascii=False, indent=2))
    print(f"\n[已保存] {saved}", file=sys.stderr)


def cmd_probe_cache(args: argparse.Namespace) -> None:
    """执行跨单位交错寻路缓存与选区/命令队列副作用验证。"""
    queries: list[dict[str, Any]] = []
    for item in args.queries:
        # 格式：unit_id:x,y 或 unit_id:x,y:flags
        parts = item.split(":")
        if len(parts) < 2:
            raise ValueError(f"查询格式应为 unit_id:x,y[:flags]，收到: {item}")
        uid = int(parts[0].strip())
        xy = parts[1].split(",")
        if len(xy) != 2:
            raise ValueError(f"坐标格式应为 x,y，收到: {parts[1]}")
        fl = int(parts[2].strip()) if len(parts) >= 3 and parts[2].strip() else 0
        queries.append({
            "unit_id": uid,
            "target_x": int(xy[0].strip()),
            "target_y": int(xy[1].strip()),
            "flags": fl,
        })
    resp = call_probe_rpc(
        Path(args.db),
        "probe_multi_unit_cache",
        {"queries": queries, "arg_mode": args.arg_mode},
        timeout_sec=args.timeout,
    )
    saved = _save_result("probe_cache", resp, args.out)
    print(json.dumps(resp, ensure_ascii=False, indent=2))
    print(f"\n[已保存] {saved}", file=sys.stderr)


def cmd_ui_log(args: argparse.Namespace) -> None:
    """读取、清空或持续监听原版 UIPathFinderUpdate 捕获记录。"""
    db_path = Path(args.db)
    if args.clear:
        resp = call_probe_rpc(db_path, "clear_ui_path_log", {}, timeout_sec=args.timeout)
        print(json.dumps(resp, ensure_ascii=False, indent=2))
        return

    if not args.watch:
        params: dict[str, Any] = {"since_seq": args.since_seq}
        if args.unit_id is not None:
            params["unit_id"] = args.unit_id
        resp = call_probe_rpc(db_path, "get_ui_path_log", params, timeout_sec=args.timeout)
        print(json.dumps(resp, ensure_ascii=False, indent=2))
        return

    since_seq = args.since_seq
    deadline = time.perf_counter() + args.seconds
    print(f"[监听 UIPathFinderUpdate] 持续 {args.seconds}s，请在游戏内选中单位并预览移动路线...", flush=True)
    while time.perf_counter() < deadline:
        resp = call_probe_rpc(db_path, "get_ui_path_log", {"since_seq": since_seq}, timeout_sec=args.timeout)
        for ev in resp.get("events", []):
            since_seq = max(since_seq, int(ev.get("seq", since_seq)))
            su = ev.get("selected_unit") or {}
            dest = ev.get("destination") or {}
            t1 = ev.get("turn1_end") or {}
            ns = ev.get("next_step") or {}
            print(
                f"  #{ev.get('seq')} U={su.get('unit_id')}({su.get('unit_type')}) "
                f"from=({su.get('x')},{su.get('y')}) -> dest=({dest.get('x')},{dest.get('y')}) "
                f"next=({ns.get('x')},{ns.get('y')}) t1_end=({t1.get('x')},{t1.get('y')}) "
                f"ETA={ev.get('eta_turns')} nodes={ev.get('node_count')}",
                flush=True,
            )
        time.sleep(0.4)


def cmd_fog_pair(args: argparse.Namespace) -> None:
    """采集迷雾配对实验快照并落盘。"""
    targets = _parse_targets_arg(args.targets)
    resp = call_probe_rpc(
        Path(args.db),
        "probe_fog_pair_snapshot",
        {
            "unit_id": args.unit_id,
            "targets": targets,
            "scan_radius": args.scan_radius,
            "flags": args.flags,
            "arg_mode": args.arg_mode,
            "skip_generate": args.skip_generate,
        },
        timeout_sec=args.timeout,
    )
    resp["_pair_label"] = args.label
    saved = _save_result(f"fog_pair_{args.label}", resp, args.out)
    print(json.dumps({
        "ok": resp.get("ok"),
        "label": args.label,
        "saved": str(saved),
        "visible_tiles_count": len(resp.get("player_visible_fingerprint", [])),
        "target_probes": resp.get("target_probes", []),
    }, ensure_ascii=False, indent=2))


def cmd_fog_diff(args: argparse.Namespace) -> None:
    """对两份迷雾配对快照 JSON 执行严格 diff 并输出合规判定。"""
    baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    variant = json.loads(Path(args.variant).read_text(encoding="utf-8"))
    report = compare_fog_snapshots(baseline, variant)
    if args.out:
        saved = _save_result("fog_diff", report, args.out)
        print(f"[已保存] {saved}", file=sys.stderr)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def cmd_audit_log(args: argparse.Namespace) -> None:
    """检查 Logs/Lua.log 中是否存在 M4P1 探针相关 Runtime Error。"""
    log_path = Path(args.lua_log)
    if not log_path.exists():
        print(json.dumps({"log_exists": False, "path": str(log_path)}, ensure_ascii=False, indent=2))
        return
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    hits = [
        {"line_no": i + 1, "text": line}
        for i, line in enumerate(lines)
        if ("M4P1" in line or "Runtime Error" in line)
    ]
    probe_errors = [h for h in hits if "M4P1" in h["text"] and "Runtime Error" in h["text"]]
    print(json.dumps({
        "log_exists": True,
        "total_lines": len(lines),
        "probe_runtime_error_count": len(probe_errors),
        "probe_runtime_errors": probe_errors[-20:],
        "recent_relevant_lines": hits[-30:],
    }, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。"""
    parser = argparse.ArgumentParser(description="M4-P1 BNW 原生寻路探针驱动客户端")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="探针 SQLite 数据库路径")
    parser.add_argument("--timeout", type=float, default=8.0, help="单次 RPC 等待超时秒数")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_status = sub.add_parser("status", help="检查探针心跳与 ping")
    p_status.add_argument("--hb-only", action="store_true", help="仅读取心跳不发起 RPC")
    p_status.set_defaults(func=cmd_status)

    p_api = sub.add_parser("api-surface", help="反射检查 Unit/Plot/UI/Map 寻路方法")
    p_api.add_argument("--unit-id", type=int, default=None, help="指定抽样单位 ID")
    p_api.add_argument("--out", default=None, help="指定输出 JSON 路径")
    p_api.set_defaults(func=cmd_api_surface)

    p_units = sub.add_parser("units", help="列出当前活动玩家存活单位")
    p_units.set_defaults(func=cmd_units)

    p_path = sub.add_parser("probe-path", help="对指定单位与目标执行原生寻路探针并匹配 UI 路径")
    p_path.add_argument("--unit-id", type=int, required=True, help="单位 ID")
    p_path.add_argument("--targets", nargs="+", required=True, help="目标列表，格式 x,y 或 x,y:label")
    p_path.add_argument("--mode", choices=["generate_plot", "end_turn_only", "generate_xy", "movement_cost_only"], default="generate_plot", help="单次隔离探针模式")
    p_path.add_argument("--flags", default="0", help="逗号分隔的 GeneratePath flags 列表")
    p_path.add_argument("--out", default=None, help="指定输出 JSON 路径")
    p_path.set_defaults(func=cmd_probe_path)

    p_cache = sub.add_parser("probe-cache", help="跨单位交错查询，验证寻路缓存与副作用")
    p_cache.add_argument("--queries", nargs="+", required=True, help="查询列表，格式 unit_id:x,y[:flags]")
    p_cache.add_argument("--arg-mode", choices=["plot", "xy"], default="plot", help="GeneratePath 传参模式")
    p_cache.add_argument("--out", default=None, help="指定输出 JSON 路径")
    p_cache.set_defaults(func=cmd_probe_cache)

    p_ui = sub.add_parser("ui-log", help="读取、监听或清空 UIPathFinderUpdate 捕获记录")
    p_ui.add_argument("--clear", action="store_true", help="清空缓冲区")
    p_ui.add_argument("--watch", action="store_true", help="持续轮询打印新捕获事件")
    p_ui.add_argument("--seconds", type=float, default=20.0, help="watch 模式监听秒数")
    p_ui.add_argument("--since-seq", type=int, default=0, help="仅读取大于该序号的事件")
    p_ui.add_argument("--unit-id", type=int, default=None, help="按选中单位 ID 过滤")
    p_ui.set_defaults(func=cmd_ui_log)

    p_fog = sub.add_parser("fog-pair", help="采集迷雾配对实验快照")
    p_fog.add_argument("--label", required=True, help="快照标签（如 baseline / hidden_enemy）")
    p_fog.add_argument("--unit-id", type=int, required=True, help="单位 ID")
    p_fog.add_argument("--targets", nargs="+", required=True, help="目标列表，格式 x,y 或 x,y:label")
    p_fog.add_argument("--scan-radius", type=int, default=6, help="玩家可见指纹扫描半径")
    p_fog.add_argument("--flags", type=int, default=0, help="GeneratePath flags")
    p_fog.add_argument("--arg-mode", choices=["plot", "xy"], default="plot", help="GeneratePath 传参模式")
    p_fog.add_argument("--skip-generate", action="store_true", help="跳过 GeneratePath 仅采集视野与 UI 路径")
    p_fog.add_argument("--out", default=None, help="指定输出 JSON 路径")
    p_fog.set_defaults(func=cmd_fog_pair)

    p_diff = sub.add_parser("fog-diff", help="比对两份迷雾配对快照 JSON 并输出合规判定")
    p_diff.add_argument("--baseline", required=True, help="基线快照 JSON 路径")
    p_diff.add_argument("--variant", required=True, help="隐藏敌军/ZOC 变更后的快照 JSON 路径")
    p_diff.add_argument("--out", default=None, help="可选输出判定 JSON 路径")
    p_diff.set_defaults(func=cmd_fog_diff)

    p_audit = sub.add_parser("audit-log", help="检查 Logs/Lua.log 中的探针异常")
    p_audit.add_argument("--lua-log", default=str(DEFAULT_LUA_LOG_PATH), help="Lua.log 路径")
    p_audit.set_defaults(func=cmd_audit_log)

    return parser


def main() -> None:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

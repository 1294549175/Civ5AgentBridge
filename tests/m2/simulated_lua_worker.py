"""M2S2 全协议模拟 Lua 子进程桩（`tests/m2/simulated_lua_worker.py`）。

模块职责：
    作为独立可运行的标准库子进程桩，忠实模拟《文明5》模块 1 `CAB_ExternalIO.lua` 与
    `CAB_Dispatcher.lua` 的完整 SQLite `SimpleValues` 协议：
    - 独立 CLI 启动（`--db-path`、`--poll-interval`、`--heartbeat-interval`、
      `--auto-advance-delay`、`--chunk-size`、`--initial-turn`、`--first-skip-blocked`、
      `--inject-busy-ms`、`--stop-file`）；
    - `SimulatedLuaWorkerProcess` 上下文管理器（支持 `with` 与 `async with` 安全启停）；
    - 单次连接原子读取 `rpc_session_id` 与 `rpc_request_req_id`（防 TOCTOU 竞态）；
    - 严格非空会话切换重置与单调 `req_id` 水位线防重放（I-04）；
    - 双向 UTF-8 3000B 首字节边界对齐分片读写与原子发布屏障（I-02 / I-03）；
    - 7 字段 `bridge_heartbeat`、全部 20 项 IPC 方法与 10 项 `AI_TURN_LOCKED` 白名单门控；
    - `end_turn` 触发 `AI_TURN_LOCKED` 并在延迟后推进 `turn_number`、`turn_overview_auto` 与
      `turn_overview_auto_seq`。

依赖边界：
    仅使用 Python 标准库，不依赖 `civ5_agent_console` 包或任何第三方库，确保可在无额外
    `PYTHONPATH` 的子进程环境下直接启动并被 `M2-S2` / `M2-S4` / `M2-S5` 复用。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import json
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
from typing import Any, TypeVar

_T = TypeVar("_T")

DEFAULT_CHUNK_SIZE_BYTES = 3000
MIN_CHUNK_SIZE_BYTES = 4
CHUNKED_PREFIX = "__CHUNKED__:"
WORKER_STOP_SIGNAL_KEY = "worker_stop_signal"

AI_TURN_READONLY_WHITELIST: frozenset[str] = frozenset(
    {
        "ping",
        "test_large_payload",
        "get_turn_overview",
        "get_empire_economy",
        "get_visibility_summary",
        "get_city_detail",
        "get_end_turn_status",
        "get_research_options",
        "get_policy_options",
        "get_unit_promotions",
    }
)

ALL_20_IPC_METHODS: tuple[str, ...] = (
    "ping",
    "test_large_payload",
    "get_turn_overview",
    "get_empire_economy",
    "get_visibility_summary",
    "get_city_detail",
    "get_end_turn_status",
    "get_unit_context",
    "execute_unit_action",
    "execute_city_attack",
    "purchase_city_item",
    "purchase_city_plot",
    "set_city_production",
    "get_research_options",
    "set_research_tech",
    "get_policy_options",
    "adopt_policy",
    "get_unit_promotions",
    "promote_unit",
    "end_turn",
)


def _split_utf8_bytes_aligned(
    raw: bytes,
    chunk_size: int = DEFAULT_CHUNK_SIZE_BYTES,
) -> list[bytes]:
    """按 UTF-8 首字节边界对齐切分字节流（与 `CAB_ExternalIO.WritePayload` 严格对称）。"""
    csize = max(MIN_CHUNK_SIZE_BYTES, int(chunk_size))
    total = len(raw)
    if total == 0:
        return [b""]

    parts: list[bytes] = []
    start = 0
    while start < total:
        end = min(start + csize, total)
        if end < total:
            back = 0
            while end > start and back < 3 and (0x80 <= raw[end] <= 0xBF):
                end -= 1
                back += 1
            if end <= start:
                end = min(start + csize, total)
        parts.append(raw[start:end])
        start = end
    return parts


def _build_exact_utf8_blob(target_bytes: int) -> str:
    """生成含繁体/简体中文与 4 字节表情且 UTF-8 字节长度精确等于 `target_bytes` 的文本。"""
    if target_bytes <= 0:
        return ""
    seed = "秦始皇嬴政-長安守軍-🛡️⚔️🔥-"
    seed_bytes = len(seed.encode("utf-8"))
    repeats, _ = divmod(target_bytes, seed_bytes)
    parts: list[str] = [seed * repeats] if repeats > 0 else []
    acc = repeats * seed_bytes
    for ch in seed:
        ch_len = len(ch.encode("utf-8"))
        if acc + ch_len <= target_bytes:
            parts.append(ch)
            acc += ch_len
        else:
            break
    if acc < target_bytes:
        parts.append("X" * (target_bytes - acc))
    return "".join(parts)


def _decode_cell(val: Any) -> str:
    """将 SQLite 读取单元格解码为 UTF-8 字符串。"""
    if isinstance(val, (bytes, bytearray)):
        return bytes(val).decode("utf-8")
    return str(val)


def _is_int_strict(val: Any) -> bool:
    """判断是否为非布尔整型。"""
    return isinstance(val, int) and not isinstance(val, bool)


class SimulatedLuaWorker:
    """模拟模块 1 Lua 帧循环与 SQLite `SimpleValues` IPC 状态机。"""

    def __init__(
        self,
        db_path: Path | str,
        *,
        poll_interval: float = 0.01,
        heartbeat_interval: float = 0.2,
        auto_advance_delay: float = 0.15,
        chunk_size: int = DEFAULT_CHUNK_SIZE_BYTES,
        initial_turn: int = 45,
        first_skip_blocked: bool = False,
        inject_busy_ms: int = 0,
        stop_file: Path | str | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.poll_interval = max(0.001, float(poll_interval))
        self.heartbeat_interval = max(0.01, float(heartbeat_interval))
        self.auto_advance_delay = max(0.01, float(auto_advance_delay))
        self.chunk_size = max(MIN_CHUNK_SIZE_BYTES, int(chunk_size))
        self.current_turn = int(initial_turn)
        self.first_skip_blocked = bool(first_skip_blocked)
        self.inject_busy_ms = max(0, int(inject_busy_ms))
        self.stop_file = Path(stop_file) if stop_file is not None else None

        self.active_player = 0
        self.is_turn_active = True
        self.status = "IDLE"
        self.turn_seq = 1
        self.active_session_id = ""
        self.last_processed_req_id = 0
        self._skip_blocked_pending = self.first_skip_blocked
        self._advance_at: float | None = None
        self._last_heartbeat_at = 0.0
        self._stop_requested = False

    def request_stop(self) -> None:
        """请求主循环优雅退出。"""
        self._stop_requested = True

    def _connect(self, *, text_factory: type[bytes] | type[str] = bytes) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.text_factory = text_factory
        return conn

    def _run_with_retry(self, op: Callable[[], _T], retries: int = 25) -> _T:
        for attempt in range(retries + 1):
            try:
                return op()
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if ("locked" in msg or "busy" in msg) and attempt < retries:
                    time.sleep(min(0.01 * (attempt + 1), 0.1))
                    continue
                raise
        raise RuntimeError("SQLite retry exhausted in worker")

    def _build_turn_overview(self) -> dict[str, Any]:
        """构造与 `default_turn45_ambush.json` 兼容的回合态势快照。"""
        return {
            "turn_number": self.current_turn,
            "active_player_id": self.active_player,
            "player_civ": "中国",
            "yields": {
                "gold": 265,
                "gold_per_turn": 15,
                "science_per_turn": 42,
                "culture_per_turn": 18,
                "faith_per_turn": 6,
                "faith_total": 95,
                "happiness": 7,
            },
            "our_units": [
                {
                    "unit_id": 101,
                    "name": "第1侦察队",
                    "unit_type": "UNIT_SCOUT",
                    "x": 14,
                    "y": 18,
                    "hp": 100,
                    "moves_left": 2.0,
                },
                {
                    "unit_id": 102,
                    "name": "禁卫复合弓营",
                    "unit_type": "UNIT_COMPOSITE_BOWMAN",
                    "x": 13,
                    "y": 17,
                    "hp": 100,
                    "moves_left": 2.0,
                },
            ],
            "visible_enemies": [
                {
                    "enemy_id": "63:501",
                    "owner_id": 63,
                    "unit_type": "UNIT_BARBARIAN_ARCHER",
                    "x": 14,
                    "y": 17,
                    "hp": 35,
                }
            ],
            "our_cities": [
                {
                    "city_id": 1,
                    "name": "北京",
                    "x": 11,
                    "y": 15,
                    "pop": 7,
                }
            ],
        }

    def _write_payload_and_barrier(
        self,
        key: str,
        payload_obj: dict[str, Any],
        barrier_key: str,
        barrier_value: str,
        *,
        force_chunked: bool = False,
        extra_kv: tuple[tuple[str, str], ...] = (),
    ) -> None:
        raw = json.dumps(payload_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        def _op() -> None:
            conn = self._connect(text_factory=bytes)
            try:
                conn.execute("BEGIN IMMEDIATE")
                if force_chunked or len(raw) > self.chunk_size:
                    parts = _split_utf8_bytes_aligned(raw, self.chunk_size)
                    for idx, part in enumerate(parts, start=1):
                        conn.execute(
                            "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, CAST(? AS TEXT))",
                            (f"{key}#chunk_{idx}", part),
                        )
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        (f"{key}#chunk_count", str(len(parts))),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        (key, f"{CHUNKED_PREFIX}{len(raw)}"),
                    )
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        (f"{key}#chunk_count", "0"),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, CAST(? AS TEXT))",
                        (key, raw),
                    )

                conn.execute(
                    "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                    (barrier_key, barrier_value),
                )
                for ek, ev in extra_kv:
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        (ek, ev),
                    )
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        self._run_with_retry(_op)

    def _build_heartbeat_json(self, status_override: str | None = None) -> str:
        hb = {
            "turn": self.current_turn,
            "active_player": self.active_player,
            "is_turn_active": self.is_turn_active,
            "status": status_override if status_override is not None else self.status,
            "turn_seq": self.turn_seq,
            "last_req_id": self.last_processed_req_id,
            "clock_ms": int(time.monotonic() * 1000),
        }
        return json.dumps(hb, ensure_ascii=False, separators=(",", ":"))

    def _write_heartbeat(self, status_override: str | None = None) -> None:
        encoded = self._build_heartbeat_json(status_override=status_override)

        def _op() -> None:
            conn = self._connect(text_factory=bytes)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES ('bridge_heartbeat', CAST(? AS TEXT))",
                    (encoded.encode("utf-8"),),
                )
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        self._run_with_retry(_op)
        self._last_heartbeat_at = time.monotonic()

    def initialize_db(self) -> None:
        """初始化 SQLite 数据库、建表并落盘初始态势与 7 字段心跳。"""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        def _init_table() -> None:
            conn = self._connect(text_factory=bytes)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS SimpleValues(Name TEXT Primary Key, Value VARIANT)"
                )
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        self._run_with_retry(_init_table)
        hb_json = self._build_heartbeat_json()
        self._write_payload_and_barrier(
            "turn_overview_auto",
            self._build_turn_overview(),
            "turn_overview_auto_seq",
            str(self.turn_seq),
            extra_kv=(("bridge_heartbeat", hb_json),),
        )
        self._last_heartbeat_at = time.monotonic()

    def _read_control_barriers(self) -> tuple[str, str | None, bool]:
        """单次连接原子读取 `rpc_session_id`、`rpc_request_req_id` 与停止信号。"""

        def _op() -> tuple[str, str | None, bool]:
            conn = self._connect(text_factory=bytes)
            try:
                rows = conn.execute(
                    "SELECT Name, Value FROM SimpleValues WHERE Name IN (?, ?, ?)",
                    ("rpc_session_id", "rpc_request_req_id", WORKER_STOP_SIGNAL_KEY),
                ).fetchall()
            finally:
                conn.close()

            kv: dict[str, str] = {}
            for raw_k, raw_v in rows:
                if raw_v is None:
                    continue
                kv[_decode_cell(raw_k)] = _decode_cell(raw_v)

            sid = kv.get("rpc_session_id", "").strip()
            req_raw = kv.get("rpc_request_req_id")
            stop_flag = kv.get(WORKER_STOP_SIGNAL_KEY) == "1"
            return sid, req_raw, stop_flag

        return self._run_with_retry(_op)

    def _read_request_payload(self) -> dict[str, Any]:
        """读取并重组 `rpc_request`（`text_factory=bytes`）。"""

        def _op() -> dict[str, Any]:
            conn = self._connect(text_factory=bytes)
            try:
                cnt_row = conn.execute(
                    "SELECT Value FROM SimpleValues WHERE Name = 'rpc_request#chunk_count'"
                ).fetchone()
                chunk_count = 0
                if cnt_row is not None and cnt_row[0] is not None:
                    cnt_str = _decode_cell(cnt_row[0]).strip()
                    if cnt_str.isdigit() and int(cnt_str) >= 1:
                        chunk_count = int(cnt_str)

                if chunk_count > 0:
                    parts: list[bytes] = []
                    for idx in range(1, chunk_count + 1):
                        row = conn.execute(
                            "SELECT Value FROM SimpleValues WHERE Name = ?",
                            (f"rpc_request#chunk_{idx}",),
                        ).fetchone()
                        if row is None or row[0] is None:
                            raise ValueError(f"missing rpc_request#chunk_{idx}")
                        val = row[0]
                        parts.append(
                            bytes(val)
                            if isinstance(val, (bytes, bytearray))
                            else str(val).encode("utf-8")
                        )
                    text = b"".join(parts).decode("utf-8")
                else:
                    row = conn.execute(
                        "SELECT Value FROM SimpleValues WHERE Name = 'rpc_request'"
                    ).fetchone()
                    if row is None or row[0] is None:
                        raise ValueError("missing rpc_request")
                    text = _decode_cell(row[0])
            finally:
                conn.close()

            obj = json.loads(text)
            if not isinstance(obj, dict):
                raise ValueError("rpc_request must be JSON object")
            return obj

        return self._run_with_retry(_op)

    def _send_rpc_response(
        self,
        req_id: int,
        *,
        ok: bool,
        data: Any = None,
        error: str | None = None,
        force_chunked: bool = False,
    ) -> None:
        envelope: dict[str, Any] = {"req_id": req_id, "ok": ok}
        if ok:
            envelope["data"] = data
        else:
            envelope["error"] = error or "LUA_RPC_ERROR: unknown error"
        self._write_payload_and_barrier(
            "rpc_response",
            envelope,
            "rpc_response_req_id",
            str(req_id),
            force_chunked=force_chunked,
        )

    def _dispatch_rpc(self, req_id: int, method: str, params: dict[str, Any]) -> None:
        if self.status == "AI_TURN_LOCKED" and method not in AI_TURN_READONLY_WHITELIST:
            self._send_rpc_response(
                req_id,
                ok=False,
                error="AI_TURN_LOCKED: 非玩家活动回合禁止调用该方法",
            )
            return

        if method == "ping":
            echo = str(params.get("echo", "pong"))
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "pong": echo,
                    "turn": self.current_turn,
                    "active_player": self.active_player,
                    "is_turn_active": self.is_turn_active,
                    "status": self.status,
                    "turn_seq": self.turn_seq,
                },
            )
            return

        if method == "test_large_payload":
            raw_target = params.get("target_bytes", 32768)
            if not _is_int_strict(raw_target) or raw_target < 0:
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: target_bytes must be non-negative integer",
                )
                return
            target_bytes = min(raw_target, 524288)
            use_chunk = bool(params.get("use_chunk", False))
            incoming_payload = params.get("payload")
            incoming_bytes = (
                str(incoming_payload).encode("utf-8") if incoming_payload is not None else b""
            )
            blob = _build_exact_utf8_blob(target_bytes)
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "received_len": len(incoming_bytes),
                    "generated_len": len(blob.encode("utf-8")),
                    "payload_blob": blob,
                },
                force_chunked=use_chunk,
            )
            return

        if method == "get_turn_overview":
            self._send_rpc_response(req_id, ok=True, data=self._build_turn_overview())
            return

        if method == "get_empire_economy":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "turn_number": self.current_turn,
                    "gold": 265,
                    "gold_per_turn": 15,
                    "science_per_turn": 42,
                    "culture_per_turn": 18,
                    "happiness": 7,
                },
            )
            return

        if method == "get_visibility_summary":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "turn_number": self.current_turn,
                    "revealed_plot_count": 64,
                    "visible_enemy_count": 1,
                },
            )
            return

        if method == "get_city_detail":
            city_id = params.get("city_id")
            if not _is_int_strict(city_id):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: city_id must be integer",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "city_id": city_id,
                    "name": "北京",
                    "pop": 7,
                    "current_production": "UNIT_SETTLER",
                },
            )
            return

        if method == "get_end_turn_status":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "can_end_turn": self.is_turn_active,
                    "blocking_reasons": [],
                },
            )
            return

        if method == "get_unit_context":
            unit_id = params.get("unit_id")
            if not _is_int_strict(unit_id):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: unit_id must be integer",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "unit_id": unit_id,
                    "x": 14,
                    "y": 18,
                    "moves_left": 2.0,
                    "candidates": [{"action_type": "MOVE", "target_x": 15, "target_y": 18}],
                },
            )
            return

        if method == "execute_unit_action":
            unit_id = params.get("unit_id")
            action_type = params.get("action_type")
            if not _is_int_strict(unit_id) or not isinstance(action_type, str) or not action_type:
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: unit_id and action_type are required",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "status": "SETTLED",
                    "unit_id": unit_id,
                    "action_type": action_type,
                    "timed_out": False,
                },
            )
            return

        if method == "execute_city_attack":
            city_id = params.get("city_id")
            if not _is_int_strict(city_id):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: city_id must be integer",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={"status": "SETTLED", "city_id": city_id, "damage": 24},
            )
            return

        if method == "purchase_city_item":
            city_id = params.get("city_id")
            item_type = params.get("item_type")
            if not _is_int_strict(city_id) or not isinstance(item_type, str) or not item_type:
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: city_id and item_type are required",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={"status": "SETTLED", "city_id": city_id, "item_type": item_type},
            )
            return

        if method == "purchase_city_plot":
            city_id = params.get("city_id")
            if not _is_int_strict(city_id):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: city_id must be integer",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={"status": "SETTLED", "city_id": city_id, "plot_bought": True},
            )
            return

        if method == "set_city_production":
            city_id = params.get("city_id")
            item_type = params.get("item_type")
            if not _is_int_strict(city_id) or not isinstance(item_type, str) or not item_type:
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: city_id and item_type are required",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={"status": "SETTLED", "city_id": city_id, "item_type": item_type},
            )
            return

        if method == "get_research_options":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "current_tech": "TECH_BRONZE_WORKING",
                    "available_techs": ["TECH_WRITING", "TECH_CALENDAR"],
                },
            )
            return

        if method == "set_research_tech":
            tech = params.get("tech") or params.get("tech_type") or params.get("tech_id")
            if not (isinstance(tech, str) and tech) and not _is_int_strict(tech):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: tech is required",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={"status": "SETTLED", "tech": tech},
            )
            return

        if method == "get_policy_options":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "culture": 18,
                    "can_adopt": True,
                    "available_policies": ["POLICY_LIBERTY", "POLICY_TRADITION"],
                },
            )
            return

        if method == "adopt_policy":
            target = params.get("target") or params.get("policy") or params.get("branch")
            if not (isinstance(target, str) and target) and not _is_int_strict(target):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: target is required",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={"status": "SETTLED", "target": target},
            )
            return

        if method == "get_unit_promotions":
            unit_id = params.get("unit_id")
            if not _is_int_strict(unit_id):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: unit_id must be integer",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={"unit_id": unit_id, "available_promotions": ["PROMOTION_SHOCK_1"]},
            )
            return

        if method == "promote_unit":
            unit_id = params.get("unit_id")
            promo = (
                params.get("promotion")
                or params.get("promotion_type")
                or params.get("promotion_id")
            )
            if not _is_int_strict(unit_id) or (
                not (isinstance(promo, str) and promo) and not _is_int_strict(promo)
            ):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: unit_id and promotion are required",
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={"status": "SETTLED", "unit_id": unit_id, "promotion": promo},
            )
            return

        if method == "end_turn":
            auto_skip = bool(params.get("auto_skip_ready_units", False))
            if auto_skip and self._skip_blocked_pending:
                self._skip_blocked_pending = False
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "status": "BLOCKED",
                        "turn_ended": False,
                        "turn_number": self.current_turn,
                        "auto_skipped_unit_ids": [101],
                    },
                )
                return

            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "status": "WAITING_NEXT_TURN",
                    "turn_ended": True,
                    "turn_number": self.current_turn,
                    "auto_skipped_unit_ids": [101] if auto_skip else [],
                },
            )
            self.status = "AI_TURN_LOCKED"
            self.is_turn_active = False
            self._advance_at = time.monotonic() + self.auto_advance_delay
            self._write_heartbeat()
            return

        self._send_rpc_response(
            req_id,
            ok=False,
            error=f"UNKNOWN_METHOD: 未知方法 {method}",
        )

    def _maybe_advance_turn(self) -> None:
        if self._advance_at is None or time.monotonic() < self._advance_at:
            return
        self._advance_at = None
        self.current_turn += 1
        self.turn_seq += 1
        self.is_turn_active = True
        self.status = "IDLE"
        hb_json = self._build_heartbeat_json(status_override="TURN_SYNCED")
        self._write_payload_and_barrier(
            "turn_overview_auto",
            self._build_turn_overview(),
            "turn_overview_auto_seq",
            str(self.turn_seq),
            extra_kv=(("bridge_heartbeat", hb_json),),
        )
        self._last_heartbeat_at = time.monotonic()

    def _maybe_inject_busy(self) -> None:
        if self.inject_busy_ms <= 0:
            return
        conn = sqlite3.connect(str(self.db_path), timeout=0.05, isolation_level=None)
        try:
            conn.execute("BEGIN IMMEDIATE")
            time.sleep(self.inject_busy_ms / 1000.0)
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        except sqlite3.OperationalError:
            pass
        finally:
            conn.close()

    def step_once(self) -> bool:
        """执行单次轮询、跨回合推进与周期心跳；返回是否继续运行。"""
        if self._stop_requested:
            return False
        if self.stop_file is not None and self.stop_file.exists():
            return False

        self._maybe_advance_turn()

        sid, req_raw, stop_flag = self._read_control_barriers()
        if stop_flag:
            return False

        if sid and req_raw is not None and req_raw.isdigit():
            req_id = int(req_raw)
            if sid != self.active_session_id:
                self.active_session_id = sid
                self.last_processed_req_id = 0
            if req_id > self.last_processed_req_id:
                self.last_processed_req_id = req_id
                try:
                    req_obj = self._read_request_payload()
                    method = str(req_obj.get("method", ""))
                    raw_params = req_obj.get("params")
                    params = dict(raw_params) if isinstance(raw_params, dict) else {}
                    self._dispatch_rpc(req_id, method, params)
                except Exception as exc:
                    self._send_rpc_response(
                        req_id,
                        ok=False,
                        error=f"MALFORMED_REQUEST: {exc}",
                    )

        if time.monotonic() - self._last_heartbeat_at >= self.heartbeat_interval:
            self._write_heartbeat()

        self._maybe_inject_busy()
        return True

    def run_forever(self) -> None:
        """初始化数据库并运行轮询主循环直至收到停止信号。"""
        self.initialize_db()
        while self.step_once():
            time.sleep(self.poll_interval)


class SimulatedLuaWorkerProcess:
    """`simulated_lua_worker.py` 子进程生命周期上下文管理器（支持 `with` / `async with`）。"""

    def __init__(
        self,
        db_path: Path | str,
        *,
        poll_interval: float = 0.01,
        heartbeat_interval: float = 0.2,
        auto_advance_delay: float = 0.15,
        chunk_size: int = DEFAULT_CHUNK_SIZE_BYTES,
        initial_turn: int = 45,
        first_skip_blocked: bool = False,
        inject_busy_ms: int = 0,
        stop_file: Path | str | None = None,
        ready_timeout: float = 5.0,
    ) -> None:
        self.db_path = Path(db_path)
        self.poll_interval = poll_interval
        self.heartbeat_interval = heartbeat_interval
        self.auto_advance_delay = auto_advance_delay
        self.chunk_size = chunk_size
        self.initial_turn = initial_turn
        self.first_skip_blocked = first_skip_blocked
        self.inject_busy_ms = inject_busy_ms
        self.stop_file = Path(stop_file) if stop_file is not None else self.db_path.with_suffix(".stop")
        self.ready_timeout = ready_timeout
        self.process: subprocess.Popen[str] | None = None

    def start(self) -> SimulatedLuaWorkerProcess:
        """启动模拟 Lua 子进程并等待 `bridge_heartbeat` 就绪。"""
        if self.stop_file.exists():
            self.stop_file.unlink()

        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--db-path",
            str(self.db_path),
            "--poll-interval",
            str(self.poll_interval),
            "--heartbeat-interval",
            str(self.heartbeat_interval),
            "--auto-advance-delay",
            str(self.auto_advance_delay),
            "--chunk-size",
            str(self.chunk_size),
            "--initial-turn",
            str(self.initial_turn),
            "--inject-busy-ms",
            str(self.inject_busy_ms),
            "--stop-file",
            str(self.stop_file),
        ]
        if self.first_skip_blocked:
            cmd.append("--first-skip-blocked")

        self.process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        deadline = time.monotonic() + self.ready_timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                _, stderr_text = self.process.communicate()
                self._close_pipes()
                raise RuntimeError(
                    f"simulated_lua_worker exited prematurely ({self.process.returncode}): {stderr_text}"
                )
            if self.db_path.is_file():
                try:
                    conn = sqlite3.connect(
                        f"{self.db_path.resolve().as_uri()}?mode=ro",
                        timeout=0.5,
                        uri=True,
                    )
                    try:
                        row = conn.execute(
                            "SELECT Value FROM SimpleValues WHERE Name = 'bridge_heartbeat'"
                        ).fetchone()
                        if row is not None and row[0] is not None:
                            return self
                    finally:
                        conn.close()
                except sqlite3.Error:
                    pass
            time.sleep(0.02)

        self.stop()
        raise RuntimeError(f"simulated_lua_worker did not become ready within {self.ready_timeout}s")

    def _close_pipes(self) -> None:
        if self.process is None:
            return
        for pipe in (self.process.stdout, self.process.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass

    def stop(self, timeout: float = 3.0) -> None:
        """优雅通知子进程退出，超时后依次 `terminate()` 与 `kill()` 兜底回收。"""
        proc = self.process
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    self.stop_file.parent.mkdir(parents=True, exist_ok=True)
                    self.stop_file.write_text("stop", encoding="utf-8")
                except OSError:
                    pass

                if self.db_path.is_file():
                    try:
                        conn = sqlite3.connect(str(self.db_path), timeout=0.5)
                        try:
                            conn.execute(
                                "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, '1')",
                                (WORKER_STOP_SIGNAL_KEY,),
                            )
                            conn.commit()
                        finally:
                            conn.close()
                    except sqlite3.Error:
                        pass

                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.5)
        finally:
            self._close_pipes()
            if self.stop_file.exists():
                try:
                    self.stop_file.unlink()
                except OSError:
                    pass

    def __enter__(self) -> SimulatedLuaWorkerProcess:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    async def __aenter__(self) -> SimulatedLuaWorkerProcess:
        return self.start()

    async def __aexit__(self, *_exc: object) -> None:
        self.stop()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Simulated Civ5 Lua Bridge Worker for SQLite IPC testing",
    )
    parser.add_argument("--db-path", required=True, help="Target Civ5AgentBridge-1.db path")
    parser.add_argument("--poll-interval", type=float, default=0.01)
    parser.add_argument("--heartbeat-interval", type=float, default=0.2)
    parser.add_argument("--auto-advance-delay", type=float, default=0.15)
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE_BYTES)
    parser.add_argument("--initial-turn", type=int, default=45)
    parser.add_argument("--first-skip-blocked", action="store_true")
    parser.add_argument("--inject-busy-ms", type=int, default=0)
    parser.add_argument("--stop-file", default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    worker = SimulatedLuaWorker(
        args.db_path,
        poll_interval=args.poll_interval,
        heartbeat_interval=args.heartbeat_interval,
        auto_advance_delay=args.auto_advance_delay,
        chunk_size=args.chunk_size,
        initial_turn=args.initial_turn,
        first_skip_blocked=args.first_skip_blocked,
        inject_busy_ms=args.inject_busy_ms,
        stop_file=args.stop_file,
    )

    def _handle_sig(_signum: int, _frame: object) -> None:
        worker.request_stop()

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    worker.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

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
        # M2V2-WPA AI 回合白名单只读放行（4 项）
        "get_game_metadata",
        "get_explored_map",
        "get_notifications",
        "get_tech_tree",
        # M2V2-WPB AI 回合白名单只读放行（3 项）
        "get_city_production_options",
        "get_city_citizens",
        "get_pending_city_capture",
        # M2V2-WPC AI 回合白名单只读放行（2 项）
        "get_religion_overview",
        "get_ideology_and_special_choices",
        # M2V2-WPD AI 回合白名单只读放行（3 项）
        "get_diplomacy_overview",
        "get_pending_diplo_prompt",
        "get_city_states_overview",
        # M2V2-WPE AI 回合白名单只读放行（5 项）
        "get_trade_routes_overview",
        "get_espionage_overview",
        "get_world_congress_overview",
        "get_culture_and_tourism_overview",
        "get_victory_and_demographics",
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
        diplo_prompt_on_ai_turn: bool = False,
        enable_oracle_channel: bool = False,
        full_v1_dto: bool = False,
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
        self.diplo_prompt_on_ai_turn = bool(diplo_prompt_on_ai_turn)
        self.enable_oracle_channel = bool(enable_oracle_channel)
        self.full_v1_dto = bool(full_v1_dto)
        self.inject_busy_ms = max(0, int(inject_busy_ms))
        self.stop_file = Path(stop_file) if stop_file is not None else None

        self.active_player = 0
        self.is_turn_active = True
        self.status = "IDLE"
        self.turn_seq = 1
        self.active_session_id = ""
        self.last_processed_req_id = 0
        self._skip_blocked_pending = self.first_skip_blocked
        self._in_leader_view = False
        self._pending_diplo_prompt: dict[str, Any] | None = None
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
                    "max_moves": 2.0,
                },
                {
                    "unit_id": 102,
                    "name": "禁卫复合弓营",
                    "unit_type": "UNIT_COMPOSITE_BOWMAN",
                    "x": 13,
                    "y": 17,
                    "hp": 100,
                    "moves_left": 2.0,
                    "max_moves": 2.0,
                },
            ],
            "visible_enemies": [
                {
                    "enemy_id": "63:501",
                    "owner_id": 63,
                    "owner_name": "蛮族",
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
                    "population": 7,
                    "pop": 7,
                    "hp": 200,
                    "max_hp": 200,
                    "defense": 18,
                    "production": {"item_name": "图书馆", "turns_left": 3},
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
        allow_ai_diplo_response = (
            method == "respond_to_diplo_prompt"
            and (self._pending_diplo_prompt is not None or self._in_leader_view)
        )
        allow_ai_oracle_channel = method == "get_oracle_eval_snapshot"
        if (
            self.status == "AI_TURN_LOCKED"
            and method not in AI_TURN_READONLY_WHITELIST
            and not allow_ai_diplo_response
            and not allow_ai_oracle_channel
        ):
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
            econ_data: dict[str, Any] = {
                "turn_number": self.current_turn,
                "gold": 265,
                "gold_per_turn": 15,
                "science_per_turn": 42,
                "culture_per_turn": 18,
                "happiness": 7,
                "strategic_resources": {"RESOURCE_IRON": 4},
                "luxury_resources": {"RESOURCE_SILK": 1},
            }
            if params.get("include_details") is True:
                econ_data["gold_breakdown"] = {
                    "gross_gold": 24,
                    "city_gold": 20,
                    "trade_route_gold": 4,
                    "deal_gold_per_turn": 0,
                    "city_state_gold": 0,
                    "unit_maintenance": 5,
                    "unit_supply_cost": 0,
                    "building_maintenance": 4,
                    "improvement_maintenance": 0,
                    "total_expense": 9,
                }
                econ_data["resource_details"] = {
                    "strategic": {
                        "RESOURCE_IRON": {
                            "total": 6,
                            "available": 4,
                            "used": 2,
                            "imported": 0,
                            "exported": 0,
                        }
                    },
                    "luxury": {
                        "RESOURCE_SILK": {
                            "total": 1,
                            "available": 1,
                            "used": 0,
                            "imported": 0,
                            "exported": 0,
                        }
                    },
                }
            self._send_rpc_response(
                req_id,
                ok=True,
                data=econ_data,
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
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "city": {
                            "city_id": city_id,
                            "name": "北京",
                            "x": 12,
                            "y": 15,
                            "pop": 7,
                            "hp": 200,
                            "max_hp": 200,
                            "strength": 16,
                            "can_range_strike": True,
                            "is_capital": True,
                        },
                        "yields": {
                            "food": 14,
                            "production": 12,
                            "gold": 9,
                            "science": 11,
                            "culture": 5,
                            "faith": 3,
                        },
                        "production_state": {
                            "current_item": "BUILDING_GRANARY",
                            "turns_left": 5,
                            "production_stored": 20,
                            "production_needed": 60,
                        },
                        "built_buildings": [
                            {
                                "building_id": 0,
                                "building_type": "BUILDING_PALACE",
                                "name": "宫殿",
                                "maintenance": 0,
                                "is_wonder": False,
                            },
                            {
                                "building_id": 1,
                                "building_type": "BUILDING_MONUMENT",
                                "name": "纪念碑",
                                "maintenance": 1,
                                "is_wonder": False,
                            },
                        ],
                        "ranged_attack_targets": [
                            {
                                "target_type": "UNIT",
                                "enemy_id": "9001",
                                "unit_type": "UNIT_BARBARIAN_WARRIOR",
                                "distance": 2,
                                "x": 14,
                                "y": 15,
                                "name": "蛮族勇士",
                                "owner_id": 63,
                                "owner_name": "蛮族",
                                "is_barbarian": True,
                                "hp": 80,
                                "max_hp": 100,
                            }
                        ],
                        "purchasable_buildings": [
                            {
                                "building_id": 12,
                                "building_type": "BUILDING_WALLS",
                                "name": "城墙",
                                "gold_cost": 300,
                                "can_afford_gold_now": True,
                            }
                        ],
                        "purchasable_units": [
                            {
                                "unit_type_id": 3,
                                "unit_id": 3,
                                "unit_type": "UNIT_ARCHER",
                                "name": "弓箭手",
                                "gold_cost": 200,
                                "can_afford_gold_now": True,
                            }
                        ],
                        "purchasable_plots": [
                            {
                                "x": 13,
                                "y": 16,
                                "gold_cost": 50,
                                "can_afford_now": True,
                                "terrain": "TERRAIN_PLAINS",
                            }
                        ],
                    },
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
                    "can_end_turn_now": self.is_turn_active,
                    "is_turn_active": self.is_turn_active,
                    "blocking_type_id": -1,
                    "blocking_type_name": "NO_ENDTURN_BLOCKING_TYPE",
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
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "unit": {
                            "unit_id": unit_id,
                            "name": "诸葛弩" if unit_id == 101 else "矛兵",
                            "unit_type": "UNIT_CHINESE_CHUKONU" if unit_id == 101 else "UNIT_SPEARMAN",
                            "x": 14,
                            "y": 18,
                            "hp": 100,
                            "max_hp": 100,
                            "moves_left": 2.0,
                            "max_moves": 2.0,
                            "combat_strength": 14,
                            "ranged_strength": 14 if unit_id == 101 else 0,
                            "attack_range": 2 if unit_id == 101 else 0,
                            "can_attack": True,
                        },
                        "surrounding_tiles": [
                            {
                                "x": 14,
                                "y": 18,
                                "distance": 0,
                                "visibility": "VISIBLE",
                                "terrain": "TERRAIN_PLAINS",
                                "feature": "NONE",
                                "hills": False,
                                "river": False,
                                "defense_bonus_pct": 0,
                                "move_cost": 1,
                                "is_visible_now": True,
                            },
                            {
                                "x": 15,
                                "y": 18,
                                "distance": 1,
                                "visibility": "VISIBLE",
                                "terrain": "TERRAIN_GRASS",
                                "feature": "NONE",
                                "hills": False,
                                "river": False,
                                "defense_bonus_pct": 0,
                                "move_cost": 1,
                                "is_visible_now": True,
                            },
                        ],
                        "candidate_actions": [
                            {
                                "action_id": "act_move_15_18",
                                "action_type": "MOVE_STEP",
                                "target_x": 15,
                                "target_y": 18,
                                "estimated_move_cost": 1.0,
                                "description": "移动到 (15,18)",
                            },
                            {
                                "action_id": "act_fortify_14_18",
                                "action_type": "FORTIFY",
                                "target_x": 14,
                                "target_y": 18,
                                "estimated_move_cost": 0.0,
                                "description": "原地驻扎",
                            },
                        ],
                    },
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
            if self.full_v1_dto:
                tx = params.get("target_x", 14)
                ty = params.get("target_y", 18)
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "executed": True,
                        "unit_id": unit_id,
                        "action_type": action_type,
                        "unit_died": False,
                        "timed_out": False,
                        "war_declared": bool(params.get("allow_declare_war", False)),
                        "unit_after": {
                            "unit_id": unit_id,
                            "name": "诸葛弩",
                            "unit_type": "UNIT_CHINESE_CHUKONU",
                            "x": tx,
                            "y": ty,
                            "hp": 100,
                            "max_hp": 100,
                            "moves_left": 0.0,
                            "max_moves": 2.0,
                            "combat_strength": 14,
                            "ranged_strength": 14,
                            "attack_range": 2,
                            "can_attack": False,
                        },
                        "delta_observation": {
                            "newly_revealed_tiles_count": 0,
                            "newly_spotted_enemies": [],
                        },
                    },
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
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "executed": True,
                        "city_id": city_id,
                        "target_x": params.get("target_x", 14),
                        "target_y": params.get("target_y", 15),
                        "timed_out": False,
                        "war_declared": bool(params.get("allow_declare_war", False)),
                        "city_after": {
                            "city_id": city_id,
                            "name": "北京",
                            "x": 12,
                            "y": 15,
                            "pop": 7,
                            "hp": 200,
                            "max_hp": 200,
                            "strength": 16,
                            "can_range_strike": False,
                            "is_capital": True,
                        },
                        "delta_observation": {
                            "newly_revealed_tiles_count": 0,
                            "newly_spotted_enemies": [],
                        },
                    },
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
            item_type = params.get("item_type") or params.get("item")
            if not _is_int_strict(city_id) or not isinstance(item_type, str) or not item_type:
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: city_id and item_type are required",
                )
                return
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "purchased": True,
                        "city_id": city_id,
                        "item_category": params.get("item_category", "BUILDING"),
                        "item_type": item_type,
                        "yield_type": params.get("yield_type", "GOLD"),
                        "expected_cost": 200,
                        "cost_paid": 200,
                        "timed_out": False,
                    },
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
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "purchased": True,
                        "city_id": city_id,
                        "x": params.get("target_x", 13),
                        "y": params.get("target_y", 16),
                        "cost_paid": 50,
                        "new_owner_id": 0,
                        "timed_out": False,
                    },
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
            item_type = params.get("item_type") or params.get("item")
            if not _is_int_strict(city_id) or not isinstance(item_type, str) or not item_type:
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: city_id and item_type are required",
                )
                return
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "executed": True,
                        "city_id": city_id,
                        "order_category": params.get("order_category", "BUILDING"),
                        "item_type": item_type,
                        "clear_queue": bool(params.get("clear_queue", False)),
                        "current_production": item_type,
                        "turns_left": 6,
                        "order_queue_length": 1,
                        "timed_out": False,
                    },
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={"status": "SETTLED", "city_id": city_id, "item_type": item_type},
            )
            return

        if method == "get_research_options":
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "current_research": {
                            "tech_id": 5,
                            "tech_type": "TECH_BRONZE_WORKING",
                            "name": "青铜器",
                            "cost": 55,
                            "progress": 20,
                            "turns_left": 3,
                        },
                        "science_per_turn": 14,
                        "free_techs": 0,
                        "available_techs": [
                            {
                                "tech_id": 6,
                                "tech_type": "TECH_WRITING",
                                "name": "文字",
                                "cost": 55,
                                "progress": 0,
                                "turns_left": 4,
                            }
                        ],
                        "researched_techs": ["TECH_AGRICULTURE", "TECH_POTTERY"],
                    },
                )
                return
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
            if self.full_v1_dto:
                tech_str = str(tech)
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "executed": True,
                        "tech_id": 6,
                        "tech_type": tech_str,
                        "current_research_id": 6,
                        "current_research_type": tech_str,
                        "is_free_tech": False,
                        "turns_left": 4,
                        "timed_out": False,
                    },
                )
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={"status": "SETTLED", "tech": tech},
            )
            return

        if method == "get_policy_options":
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "culture": 35,
                        "culture_per_turn": 6,
                        "next_policy_cost": 25,
                        "free_policies": 0,
                        "free_tenets": 0,
                        "can_adopt_now": True,
                        "policy_branches": [],
                        "unlockable_branches": [
                            {
                                "branch_id": 1,
                                "branch_type": "POLICY_BRANCH_LIBERTY",
                                "name": "自主",
                            }
                        ],
                        "adoptable_policies": [
                            {
                                "policy_id": 1,
                                "policy_type": "POLICY_LIBERTY",
                                "name": "共和",
                                "branch_type": "POLICY_BRANCH_LIBERTY",
                            }
                        ],
                        "adopted_policies": ["POLICY_TRADITION"],
                    },
                )
                return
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
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "adopted": True,
                        "target_category": params.get("target_category", "POLICY"),
                        "target_id": 1,
                        "target_type": str(target),
                        "culture_before": 35,
                        "culture_after": 10,
                        "timed_out": False,
                    },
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
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "unit_id": unit_id,
                        "unit_type": "UNIT_CHINESE_CHUKONU" if unit_id == 101 else "UNIT_SPEARMAN",
                        "name": "诸葛弩" if unit_id == 101 else "矛兵",
                        "hp": 100,
                        "max_hp": 100,
                        "level": 1,
                        "experience": 15,
                        "experience_needed": 10,
                        "can_promote": True,
                        "is_promotion_ready": True,
                        "current_promotions": [],
                        "available_promotions": [
                            {
                                "promotion_id": 1,
                                "promotion_type": "PROMOTION_SHOCK_1",
                                "name": "冲击 I",
                                "is_insta_heal": False,
                            }
                        ],
                    },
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
            if self.full_v1_dto:
                self._send_rpc_response(
                    req_id,
                    ok=True,
                    data={
                        "promoted": True,
                        "unit_id": unit_id,
                        "promotion_id": 1,
                        "promotion_type": str(promo),
                        "is_insta_heal": str(promo) == "PROMOTION_INSTA_HEAL",
                        "level_before": 1,
                        "level_after": 2,
                        "is_promotion_ready_after": False,
                        "timed_out": False,
                    },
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
                    "ended_turn_number": self.current_turn,
                    "auto_skipped_unit_ids": [101] if auto_skip else [],
                },
            )
            self.status = "AI_TURN_LOCKED"
            self.is_turn_active = False
            if self.diplo_prompt_on_ai_turn:
                self._in_leader_view = True
                self._pending_diplo_prompt = {
                    "__is_object": True,
                    "from_player": 1,
                    "from_name": "Rome",
                    "civ_type": "CIVILIZATION_ROME",
                    "diplo_ui_state": 12,
                    "diplo_ui_state_name": "DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER",
                    "message": "Would you care to exchange Open Borders?",
                    "received_turn": self.current_turn,
                    "context_tag": "DIPLO_UI_ADDIN",
                }
                self._advance_at = None
            else:
                self._advance_at = time.monotonic() + self.auto_advance_delay
            self._write_heartbeat()
            return

        # -----------------------------------------------------------------
        # M2V2-WPA 5 项全图/元数据/通知/科技树与全量单位任务模拟
        # -----------------------------------------------------------------
        if method == "get_game_metadata":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "game_speed": "GAMESPEED_STANDARD",
                    "handicap": "HANDICAP_PRINCE",
                    "current_era": "ERA_CLASSICAL",
                    "current_era_id": 1,
                    "current_turn": self.current_turn,
                    "max_turns": 500,
                    "map_width": 40,
                    "map_height": 30,
                    "is_wrap_x": True,
                    "is_wrap_y": False,
                    "enabled_victories": [
                        "VICTORY_TIME",
                        "VICTORY_SPACE",
                        "VICTORY_DOMINATION",
                        "VICTORY_CULTURAL",
                        "VICTORY_DIPLOMATIC",
                    ],
                    "civ_type": "CIVILIZATION_CHINA",
                    "civ_name": "中国",
                    "leader_type": "LEADER_WU_ZETIAN",
                    "leader_name": "武则天",
                    "civ_traits": [
                        {
                            "__is_object": True,
                            "trait_type": "TRAIT_ART_OF_WAR",
                            "short_description": "孙子兵法",
                            "description": "大将军加成 +15%，大将军产出速率 +50%。",
                        }
                    ],
                    "is_golden_age": False,
                    "golden_age_progress": 210,
                    "golden_age_threshold": 500,
                    "golden_age_turns_left": 0,
                },
            )
            return

        if method == "get_explored_map":
            page = params.get("page", 1)
            page_size = params.get("page_size", 200)
            only_visible = bool(params.get("only_visible", False))
            if not _is_int_strict(page) or page < 1:
                self._send_rpc_response(req_id, ok=False, error="Invalid 'page': expected integer >= 1")
                return
            if not _is_int_strict(page_size) or page_size < 1:
                self._send_rpc_response(req_id, ok=False, error="Invalid 'page_size': expected integer >= 1")
                return
            page_size = min(page_size, 800)

            rect_keys = ("x1", "y1", "x2", "y2")
            rect = None
            if any(params.get(k) is not None for k in rect_keys):
                if not all(_is_int_strict(params.get(k)) for k in rect_keys):
                    self._send_rpc_response(
                        req_id,
                        ok=False,
                        error="Invalid rect bounds: x1, y1, x2, y2 must all be finite integers",
                    )
                    return
                rect = {
                    "__is_object": True,
                    "x1": min(params["x1"], params["x2"]),
                    "y1": min(params["y1"], params["y2"]),
                    "x2": max(params["x1"], params["x2"]),
                    "y2": max(params["y1"], params["y2"]),
                }

            all_revealed: list[dict[str, Any]] = [
                {
                    "__is_object": True,
                    "x": 11,
                    "y": 15,
                    "visibility": "VISIBLE",
                    "terrain": "TERRAIN_GRASS",
                    "feature": None,
                    "natural_wonder": None,
                    "is_hills": False,
                    "is_mountain": False,
                    "is_water": False,
                    "is_lake": False,
                    "is_fresh_water": True,
                    "has_river": True,
                    "river_edges": ["E", "SW"],
                    "owner_id": 0,
                    "resource_type": "RESOURCE_WHEAT",
                    "resource_count": 1,
                    "yields": {"food": 3, "production": 1, "gold": 1, "science": 0, "culture": 0, "faith": 0},
                    "improvement": "IMPROVEMENT_FARM",
                    "is_pillaged": False,
                    "route_type": "ROUTE_ROAD",
                    "is_route_pillaged": False,
                    "has_goody_hut": False,
                    "city": {
                        "city_id": 1,
                        "owner_id": 0,
                        "name": "Beijing",
                        "pop": 5,
                        "hp": 200,
                        "max_hp": 200,
                        "is_capital": True,
                        "is_puppet": False,
                        "is_hostile": False,
                        "in_fog": False,
                    },
                    "friendly_unit_id": None,
                    "enemy_unit": None,
                    "friendly_units": [],
                    "enemy_units": [],
                },
                {
                    "__is_object": True,
                    "x": 14,
                    "y": 18,
                    "visibility": "VISIBLE",
                    "terrain": "TERRAIN_PLAINS",
                    "feature": "FEATURE_FOREST",
                    "natural_wonder": None,
                    "is_hills": True,
                    "is_mountain": False,
                    "is_water": False,
                    "is_lake": False,
                    "is_fresh_water": False,
                    "has_river": False,
                    "river_edges": [],
                    "owner_id": -1,
                    "resource_type": None,
                    "resource_count": None,
                    "yields": {"food": 1, "production": 2, "gold": 0, "science": 0, "culture": 0, "faith": 0},
                    "improvement": None,
                    "is_pillaged": False,
                    "route_type": None,
                    "is_route_pillaged": False,
                    "has_goody_hut": False,
                    "city": None,
                    "friendly_unit_id": 101,
                    "enemy_unit": None,
                    "friendly_units": [
                        {
                            "unit_id": 101,
                            "unit_type": "UNIT_WARRIOR",
                            "name": "Warrior",
                            "domain": "LAND",
                            "is_combat": True,
                            "hp": 100,
                        }
                    ],
                    "enemy_units": [],
                },
                {
                    "__is_object": True,
                    "x": 16,
                    "y": 20,
                    "visibility": "REVEALED_FOG",
                    "terrain": "TERRAIN_DESERT",
                    "feature": None,
                    "natural_wonder": None,
                    "is_hills": False,
                    "is_mountain": False,
                    "is_water": False,
                    "is_lake": False,
                    "is_fresh_water": False,
                    "has_river": False,
                    "river_edges": [],
                    "owner_id": -1,
                    "resource_type": None,
                    "resource_count": None,
                    "yields": {"food": 0, "production": 0, "gold": 0, "science": 0, "culture": 0, "faith": 0},
                    "improvement": "IMPROVEMENT_TRADING_POST",
                    "is_pillaged": False,
                    "route_type": "ROUTE_ROAD",
                    "is_route_pillaged": False,
                    "has_goody_hut": False,
                    "city": None,
                },
            ]

            filtered_revealed = [
                t
                for t in all_revealed
                if rect is None or (rect["x1"] <= t["x"] <= rect["x2"] and rect["y1"] <= t["y"] <= rect["y2"])
            ]
            matched = [t for t in filtered_revealed if (not only_visible or t["visibility"] == "VISIBLE")]
            start_idx = (page - 1) * page_size
            end_idx = start_idx + page_size
            total_pages = (len(matched) + page_size - 1) // page_size if matched else 0
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "map_width": 40,
                    "map_height": 30,
                    "total_plots": 1200,
                    "revealed_total": len(filtered_revealed),
                    "matched_total": len(matched),
                    "page": page,
                    "page_size": page_size,
                    "total_pages": total_pages,
                    "has_more": end_idx < len(matched),
                    "rect": rect,
                    "tiles": matched[start_idx:end_idx],
                },
            )
            return

        if method == "get_notifications":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "turn_number": self.current_turn,
                    "count": 1,
                    "notifications": [
                        {
                            "__is_object": True,
                            "slot_index": 0,
                            "notif_index": 701,
                            "type_id": 26,
                            "type_name": "NOTIFICATION_ENEMY_IN_TERRITORY",
                            "summary": "发现蛮族弓箭手",
                            "message": "在 (14, 17) 附近侦测到敌军单位。",
                            "x": 14,
                            "y": 17,
                            "turn": self.current_turn,
                            "is_dismissable": True,
                        }
                    ],
                },
            )
            return

        if method == "get_tech_tree":
            # 构造 30 个科技节点（> 3000B UTF-8），真实触发 SQLite IPC 自动分片拼装
            techs_payload: list[dict[str, Any]] = []
            for idx in range(30):
                status = (
                    "RESEARCHED"
                    if idx < 4
                    else ("RESEARCHING" if idx == 4 else ("AVAILABLE" if idx < 8 else "LOCKED"))
                )
                techs_payload.append(
                    {
                        "__is_object": True,
                        "tech_id": idx,
                        "tech_type": f"TECH_SIM_{idx:02d}",
                        "name": f"模拟科技节点-{idx:02d}-长文本测试载荷",
                        "era": "ERA_ANCIENT" if idx < 10 else "ERA_CLASSICAL",
                        "cost": 35 + idx * 25,
                        "progress": 35 + idx * 25 if status == "RESEARCHED" else (20 if status == "RESEARCHING" else 0),
                        "turns_left": 0 if status == "RESEARCHED" else max(1, idx),
                        "status": status,
                        "grid_x": idx // 5,
                        "grid_y": idx % 5,
                        "prereqs": [f"TECH_SIM_{idx - 1:02d}"] if idx > 0 else {},  # 刻意注入 Lua 空表 {} 测 DEV-05
                        "unlocks": {
                            "__is_object": True,
                            "buildings": [f"BUILDING_SIM_{idx:02d}"] if idx % 2 == 0 else {},
                            "units": {},
                            "improvements": {},
                            "resources": {},
                        },
                    }
                )
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "current_research_id": 4,
                    "current_research_type": "TECH_SIM_04",
                    "science_per_turn": 42,
                    "researched_count": 4,
                    "total_count": len(techs_payload),
                    "techs": techs_payload,
                },
            )
            return

        if method == "execute_unit_mission":
            unit_id = params.get("unit_id")
            mission_cat = params.get("mission_category")
            if not _is_int_strict(unit_id) or not isinstance(mission_cat, str) or not mission_cat:
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="INVALID_PARAMS: unit_id and mission_category are required",
                )
                return
            tx = params.get("target_x")
            ty = params.get("target_y")
            build_type = params.get("build_type")
            allow_war = bool(params.get("allow_declare_war", False))

            resp_data: dict[str, Any] = {
                "__is_object": True,
                "executed": True,
                "applied": True,
                "mission_category": mission_cat,
                "unit_id": unit_id,
                "unit_consumed": mission_cat in {"FOUND_CITY", "DELETE", "GIFT_UNIT", "NUKE"},
                "unit_after": None
                if mission_cat in {"FOUND_CITY", "DELETE", "GIFT_UNIT", "NUKE"}
                else {
                    "unit_id": unit_id,
                    "name": "第1侦察队",
                    "unit_type": "UNIT_SCOUT",
                    "x": tx if _is_int_strict(tx) else 14,
                    "y": ty if _is_int_strict(ty) else 18,
                    "hp": 100,
                    "moves_left": 0.0,
                    "max_moves": 2.0,
                },
                "target_x": tx if _is_int_strict(tx) else 14,
                "target_y": ty if _is_int_strict(ty) else 18,
                "settle_wait_ms": 120,
                "timed_out": False,
                "war_declared": allow_war,
            }
            if mission_cat == "FOUND_CITY":
                resp_data["founded_city_id"] = 2
                resp_data["founded_city"] = {
                    "city_id": 2,
                    "name": "上海",
                    "x": 14,
                    "y": 18,
                    "pop": 1,
                    "hp": 200,
                    "max_hp": 200,
                }
            elif mission_cat == "BUILD_IMPROVEMENT":
                resp_data["build_type"] = build_type
                resp_data["plot_after"] = {
                    "x": 14,
                    "y": 18,
                    "improvement": "IMPROVEMENT_FARM",
                    "is_pillaged": False,
                    "route_type": None,
                    "is_route_pillaged": False,
                }
            self._send_rpc_response(req_id, ok=True, data=resp_data)
            return

        if method == "preview_unit_path":
            unit_id = params.get("unit_id")
            if not _is_int_strict(unit_id):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="Invalid or missing 'unit_id': expected finite integer",
                )
                return
            if unit_id <= 0 or unit_id == 999999:
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error=f"Unit not found or not alive: {unit_id}",
                )
                return
            ignore_fb = params.get("ignore_friendly_blocking", True)
            if not isinstance(ignore_fb, bool):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="Invalid 'ignore_friendly_blocking': expected boolean",
                )
                return
            raw_targets = params.get("targets")
            if not isinstance(raw_targets, list) or not (1 <= len(raw_targets) <= 16):
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="Invalid 'targets': expected list of 1..16 target objects",
                )
                return

            origin_x, origin_y = 14, 18
            raw_moves_left = 0 if unit_id == 102 else 120
            raw_max_moves = 120
            known_coords = {
                (11, 15): "VISIBLE",
                (14, 18): "VISIBLE",
                (16, 20): "REVEALED_FOG",
            }
            preview_results: list[dict[str, Any]] = []
            for item in raw_targets:
                if not isinstance(item, dict):
                    self._send_rpc_response(req_id, ok=False, error="Invalid target item")
                    return
                tx = item.get("target_x")
                ty = item.get("target_y")
                label = item.get("label")
                if not _is_int_strict(tx) or not _is_int_strict(ty):
                    self._send_rpc_response(req_id, ok=False, error="Invalid target_x/target_y")
                    return
                if tx < 0 or tx >= 40 or ty < 0 or ty >= 30:
                    preview_results.append(
                        {
                            "__is_object": True,
                            "target_x": tx,
                            "target_y": ty,
                            "label": label,
                            "destination_visibility": "UNEXPLORED",
                            "reachability": "UNREACHABLE",
                            "next_step": None,
                            "turn1_end": None,
                            "estimated_turns": None,
                            "waypoints": {},
                            "blocked_reason": "TARGET_OUT_OF_BOUNDS",
                            "sources": {
                                "__is_object": True,
                                "reachability": "NATIVE",
                                "next_step": "UNKNOWN",
                                "turn1_end": "UNKNOWN",
                                "estimated_turns": "UNKNOWN",
                                "waypoints": "UNKNOWN",
                            },
                        }
                    )
                elif (tx, ty) not in known_coords:
                    preview_results.append(
                        {
                            "__is_object": True,
                            "target_x": tx,
                            "target_y": ty,
                            "label": label,
                            "destination_visibility": "UNEXPLORED",
                            "reachability": "UNKNOWN",
                            "next_step": None,
                            "turn1_end": None,
                            "estimated_turns": None,
                            "waypoints": {},
                            "blocked_reason": "TARGET_UNEXPLORED",
                            "sources": {
                                "__is_object": True,
                                "reachability": "NATIVE",
                                "next_step": "UNKNOWN",
                                "turn1_end": "UNKNOWN",
                                "estimated_turns": "UNKNOWN",
                                "waypoints": "UNKNOWN",
                            },
                        }
                    )
                elif (tx, ty) == (origin_x, origin_y):
                    preview_results.append(
                        {
                            "__is_object": True,
                            "target_x": tx,
                            "target_y": ty,
                            "label": label,
                            "destination_visibility": known_coords[(tx, ty)],
                            "reachability": "REACHABLE",
                            "next_step": None,
                            "turn1_end": {"__is_object": True, "x": origin_x, "y": origin_y},
                            "estimated_turns": 0,
                            "waypoints": {},
                            "blocked_reason": None,
                            "target_known": {"__is_object": True, "is_hills": True},
                            "sources": {
                                "__is_object": True,
                                "reachability": "NATIVE",
                                "next_step": "NATIVE",
                                "turn1_end": "NATIVE",
                                "estimated_turns": "NATIVE",
                                "waypoints": "NATIVE",
                            },
                        }
                    )
                else:
                    t1_end = (
                        {"__is_object": True, "x": origin_x, "y": origin_y}
                        if raw_moves_left <= 0
                        else None
                    )
                    t1_src = "NATIVE" if raw_moves_left <= 0 else "UNKNOWN"
                    preview_results.append(
                        {
                            "__is_object": True,
                            "target_x": tx,
                            "target_y": ty,
                            "label": label,
                            "destination_visibility": known_coords[(tx, ty)],
                            "reachability": "UNKNOWN",
                            "next_step": None,
                            "turn1_end": t1_end,
                            "estimated_turns": None,
                            "waypoints": {},
                            "blocked_reason": "NATIVE_PATHFINDER_UNAVAILABLE",
                            "target_known": {"__is_object": True, "is_hills": False},
                            "sources": {
                                "__is_object": True,
                                "reachability": "UNKNOWN",
                                "next_step": "UNKNOWN",
                                "turn1_end": t1_src,
                                "estimated_turns": "UNKNOWN",
                                "waypoints": "UNKNOWN",
                            },
                        }
                    )

            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "unit_id": unit_id,
                    "origin_x": origin_x,
                    "origin_y": origin_y,
                    "moves_left": 0.0 if raw_moves_left <= 0 else 2.0,
                    "max_moves": 2.0,
                    "ignore_friendly_blocking": ignore_fb,
                    "unit_movement_profile": {
                        "__is_object": True,
                        "unit_type": "UNIT_WARRIOR",
                        "domain": "LAND",
                        "is_combat_unit": True,
                        "move_denominator": 60,
                        "raw_moves_left": raw_moves_left,
                        "raw_max_moves": raw_max_moves,
                        "is_embarked": False,
                        "can_embark": False,
                        "can_enter_ocean": False,
                        "flat_movement_cost": False,
                        "ignore_terrain_cost": False,
                        "can_move_impassable": False,
                        "can_move_all_terrain": False,
                        "active_promotions": {},
                        "adjacent_step_legality": {},
                    },
                    "results": preview_results,
                },
            )
            return

        # -------------------------------------------------------------------
        # M2V2-WPB：完整城市治理、攻城占领弹窗与市民/专家微操（7 项）
        # -------------------------------------------------------------------

        if method == "get_city_production_options":
            city_id = params.get("city_id", 1)
            if not _is_int_strict(city_id):
                self._send_rpc_response(req_id, ok=False, error="Missing or invalid integer parameter: city_id")
                return
            inc_unavail = params.get("include_unavailable", True)
            buildings = [
                {
                    "__is_object": True,
                    "building_id": 11,
                    "building_type": "BUILDING_GRANARY",
                    "name": "粮仓",
                    "production_cost": 60,
                    "production_stored": 12,
                    "turns_left": 4,
                    "can_build_now": True,
                    "is_world_wonder": False,
                    "is_national_wonder": False,
                    "is_team_wonder": False,
                },
                {
                    "__is_object": True,
                    "building_id": 90,
                    "building_type": "BUILDING_GREAT_LIBRARY",
                    "name": "大图书馆",
                    "production_cost": 185,
                    "production_stored": 0,
                    "turns_left": 15,
                    "can_build_now": True,
                    "is_world_wonder": True,
                    "is_national_wonder": False,
                    "is_team_wonder": False,
                },
            ]
            if inc_unavail:
                buildings.append(
                    {
                        "__is_object": True,
                        "building_id": 91,
                        "building_type": "BUILDING_NATIONAL_COLLEGE",
                        "name": "国立学院",
                        "production_cost": 125,
                        "production_stored": 0,
                        "turns_left": -1,
                        "can_build_now": False,
                        "disabled_reason": "Requires Library in all cities",
                        "is_world_wonder": False,
                        "is_national_wonder": True,
                        "is_team_wonder": False,
                    }
                )
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "city_id": city_id,
                    "city_name": "北京",
                    "is_puppet": False,
                    "is_in_resistance": False,
                    "is_razing": False,
                    "production_rate": 12,
                    "production_queue": [
                        {
                            "__is_object": True,
                            "queue_index": 0,
                            "order_category": "UNIT",
                            "item_id": 11,
                            "item_type": "UNIT_COMPOSITE_BOWMAN",
                            "name": "复合弓手",
                            "production_stored": 45,
                            "production_needed": 75,
                            "progress_pct": 60.0,
                            "turns_left": 3,
                        },
                        {
                            "__is_object": True,
                            "queue_index": 1,
                            "order_category": "BUILDING",
                            "item_id": 11,
                            "item_type": "BUILDING_GRANARY",
                            "name": "粮仓",
                            "production_stored": 0,
                            "production_needed": 60,
                            "progress_pct": 0.0,
                            "turns_left": 5,
                        },
                    ],
                    "producible_buildings": buildings,
                    "producible_units": [
                        {
                            "__is_object": True,
                            "unit_type_id": 1,
                            "unit_type": "UNIT_WORKER",
                            "name": "工人",
                            "production_cost": 70,
                            "production_stored": 0,
                            "turns_left": 6,
                            "can_build_now": True,
                        }
                    ],
                    "producible_projects": {},  # 故意模拟 Lua 空表验证 DEV-05 清洗
                    "producible_processes": [
                        {
                            "__is_object": True,
                            "process_id": 1,
                            "process_type": "PROCESS_WEALTH",
                            "name": "财富转化",
                            "can_build_now": True,
                        }
                    ],
                },
            )
            return

        if method == "get_city_citizens":
            city_id = params.get("city_id", 1)
            if not _is_int_strict(city_id):
                self._send_rpc_response(req_id, ok=False, error="Missing or invalid integer parameter: city_id")
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "city_id": city_id,
                    "city_name": "北京",
                    "population": 7,
                    "focus_type": "CITY_AI_FOCUS_TYPE_PRODUCTION",
                    "avoid_growth": False,
                    "no_auto_assign_specialists": True,
                    "slacker_count": 0,
                    "is_connected_to_capital": False,
                    "we_love_the_king_turns_left": 10,
                    "demanded_resource": "RESOURCE_SILK",
                    "worked_plots": [
                        {
                            "__is_object": True,
                            "plot_index": 0,
                            "x": 11,
                            "y": 15,
                            "is_city_center": True,
                            "is_worked": True,
                            "is_forced": False,
                            "can_work": True,
                            "terrain": "TERRAIN_GRASS",
                            "is_hills": False,
                            "is_pillaged": False,
                            "yields": {
                                "food": 2,
                                "production": 2,
                                "gold": 1,
                                "science": 0,
                                "culture": 0,
                                "faith": 0,
                            },
                        },
                        {
                            "__is_object": True,
                            "plot_index": 1,
                            "x": 12,
                            "y": 15,
                            "is_city_center": False,
                            "is_worked": True,
                            "is_forced": True,
                            "can_work": True,
                            "terrain": "TERRAIN_PLAINS",
                            "is_hills": True,
                            "improvement_type": "IMPROVEMENT_MINE",
                            "is_pillaged": False,
                            "resource_type": "RESOURCE_IRON",
                            "yields": {
                                "food": 1,
                                "production": 4,
                                "gold": 0,
                                "science": 0,
                                "culture": 0,
                                "faith": 0,
                            },
                        },
                    ],
                    "specialist_buildings": [
                        {
                            "__is_object": True,
                            "building_id": 15,
                            "building_type": "BUILDING_UNIVERSITY",
                            "name": "大学",
                            "specialist_type": "SPECIALIST_SCIENTIST",
                            "specialist_id": 3,
                            "slots_total": 2,
                            "slots_assigned": 1,
                            "can_add_specialist": True,
                        }
                    ],
                    "great_person_progress": [
                        {
                            "__is_object": True,
                            "specialist_id": 3,
                            "specialist_type": "SPECIALIST_SCIENTIST",
                            "unit_class": "UNITCLASS_SCIENTIST",
                            "progress": 42,
                            "threshold": 100,
                            "assigned_specialists": 1,
                            "base_rate_per_turn": 3,
                        }
                    ],
                },
            )
            return

        if method == "get_pending_city_capture":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "has_pending_capture": True,
                    "city_id": 201,
                    "city_name": "波士顿",
                    "x": 18,
                    "y": 20,
                    "pop": 5,
                    "capture_gold": 68,
                    "capture_culture": 0,
                    "capture_great_works": 0,
                    "is_minor_civ_buyout": False,
                    "is_conquest": True,
                    "original_owner_id": 1,
                    "previous_owner_id": 1,
                    "liberated_player_id": -1,
                    "can_annex": True,
                    "can_puppet": True,
                    "can_raze": True,
                    "can_liberate": False,
                    "unhappiness_delta_annex": 10,
                    "unhappiness_delta_puppet": 8,
                    "available_decisions": ["ANNEX", "PUPPET", "RAZE"],
                },
            )
            return

        if method == "resolve_city_capture":
            decision = params.get("decision")
            city_id = params.get("city_id", 201)
            if not isinstance(decision, str) or not decision:
                self._send_rpc_response(req_id, ok=False, error="Missing or invalid string parameter: decision")
                return
            norm_dec = decision.upper()
            city_after = (
                None
                if norm_dec == "LIBERATE"
                else {
                    "city_id": city_id,
                    "name": "波士顿",
                    "x": 18,
                    "y": 20,
                    "pop": 5,
                    "hp": 100,
                    "max_hp": 200,
                }
            )
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "executed": True,
                    "applied": True,
                    "city_id": city_id,
                    "decision": norm_dec,
                    "city_after": city_after,
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "manage_city_status":
            city_id = params.get("city_id")
            action = params.get("action")
            if not _is_int_strict(city_id) or not isinstance(action, str) or not action:
                self._send_rpc_response(req_id, ok=False, error="Invalid city_id or action")
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "executed": True,
                    "applied": True,
                    "city_id": city_id,
                    "action": action.upper(),
                    "city_after": {
                        "city_id": city_id,
                        "name": "北京",
                        "x": 11,
                        "y": 15,
                        "pop": 7,
                        "hp": 100,
                        "max_hp": 200,
                    },
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "manage_city_citizens":
            city_id = params.get("city_id")
            operation = params.get("operation")
            if not _is_int_strict(city_id) or not isinstance(operation, str) or not operation:
                self._send_rpc_response(req_id, ok=False, error="Invalid city_id or operation")
                return
            norm_op = operation.upper()
            avoid_g = bool(params.get("avoid_growth", False)) if norm_op == "SET_AVOID_GROWTH" else False
            manual_sp = (
                bool(params.get("enabled", True))
                if norm_op == "SET_MANUAL_SPECIALISTS"
                else (norm_op in ("ADD_SPECIALIST", "REMOVE_SPECIALIST"))
            )
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "executed": True,
                    "applied": True,
                    "city_id": city_id,
                    "operation": norm_op,
                    "avoid_growth": avoid_g,
                    "no_auto_assign_specialists": manual_sp,
                    "city_after": {
                        "city_id": city_id,
                        "name": "北京",
                        "x": 11,
                        "y": 15,
                        "pop": 7,
                        "hp": 100,
                        "max_hp": 200,
                    },
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "manage_city_queue_and_buildings":
            city_id = params.get("city_id")
            operation = params.get("operation")
            if not _is_int_strict(city_id) or not isinstance(operation, str) or not operation:
                self._send_rpc_response(req_id, ok=False, error="Invalid city_id or operation")
                return
            norm_op = operation.upper()
            res_data: dict[str, Any] = {
                "__is_object": True,
                "executed": True,
                "applied": True,
                "city_id": city_id,
                "operation": norm_op,
                "queue_length_after": 1 if norm_op == "POP_QUEUE_ITEM" else 2,
                "city_after": {
                    "city_id": city_id,
                    "name": "北京",
                    "x": 11,
                    "y": 15,
                    "pop": 7,
                    "hp": 100,
                    "max_hp": 200,
                },
                "settle_wait_ms": 100,
                "timed_out": False,
            }
            if norm_op == "SELL_BUILDING":
                res_data["building_type"] = str(params.get("building_type") or f"BUILDING_{params.get('building_id')}")
                res_data["gold_before"] = 265
                res_data["gold_after"] = 280
                res_data["gold_refunded"] = 15
                res_data["expected_refund"] = 15
            self._send_rpc_response(req_id, ok=True, data=res_data)
            return

        # -------------------------------------------------------------------
        # M2V2-WPC：宗教全系统、意识形态与非议会类硬阻塞闭环（8 项）
        # -------------------------------------------------------------------
        if method == "get_religion_overview":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "religion_disabled": False,
                    "faith": 120,
                    "faith_per_turn": 8,
                    "faith_from_cities": 8,
                    "faith_from_minor_civs": 0,
                    "faith_from_religion": 0,
                    "min_faith_next_pantheon": 10,
                    "min_faith_next_prophet": 200,
                    "religions_still_to_found": 4,
                    "can_create_pantheon_now": True,
                    "can_create_pantheon_ever": True,
                    "has_created_pantheon": False,
                    "has_created_religion": False,
                    "has_enhanced_religion": False,
                    "is_byzantine_bonus_belief": False,
                    "player_beliefs": {},  # 模拟 Lua 空表，测试 DEV-05 清洗
                    "faith_purchase_preference": {
                        "__is_object": True,
                        "type_id": 0,
                        "type_name": "NO_AUTOMATIC_FAITH_PURCHASE",
                        "item_id": 0,
                    },
                    "available_faith_purchase_options": [
                        {
                            "__is_object": True,
                            "purchase_type": "NONE",
                            "type_id": 0,
                            "item_id": 0,
                            "name": "No automatic faith purchase",
                            "faith_cost": 0,
                        },
                        {
                            "__is_object": True,
                            "purchase_type": "SAVE_PROPHET",
                            "type_id": 1,
                            "item_id": 0,
                            "name": "Save for Great Prophet",
                            "faith_cost": 200,
                        },
                    ],
                    "world_religions": [
                        {
                            "__is_object": True,
                            "religion_id": 4,
                            "religion_type": "RELIGION_ISLAM",
                            "name": "伊斯兰教",
                            "founder_id": -1,
                            "founder_name": "Unknown",
                            "holy_city_name": "Unknown",
                            "num_cities_following": 3,
                            "beliefs": {},
                        }
                    ],
                    "available_religions": [
                        {
                            "__is_object": True,
                            "religion_id": 1,
                            "religion_type": "RELIGION_BUDDHISM",
                            "name": "佛教",
                        }
                    ],
                    "city_religions": [
                        {
                            "__is_object": True,
                            "city_id": 101,
                            "owner_id": 0,
                            "name": "北京",
                            "x": 11,
                            "y": 15,
                            "population": 7,
                            "is_holy_city": False,
                            "followers": {},
                        }
                    ],
                    "pending_belief_pools": {
                        "__is_object": True,
                        "pantheon_beliefs": [
                            {
                                "__is_object": True,
                                "belief_id": 2,
                                "belief_type": "BELIEF_DESERT_FOLKLORE",
                                "category": "PANTHEON",
                                "name": "沙漠民俗",
                                "description": "每个沙漠地块 +1 信仰",
                            }
                        ],
                        "founder_beliefs": [
                            {
                                "__is_object": True,
                                "belief_id": 10,
                                "belief_type": "BELIEF_TITHE",
                                "category": "FOUNDER",
                                "name": "什一税",
                                "description": "每 4 名信徒 +1 金币",
                            }
                        ],
                        "follower_beliefs": [
                            {
                                "__is_object": True,
                                "belief_id": 20,
                                "belief_type": "BELIEF_PAGODAS",
                                "category": "FOLLOWER",
                                "name": "佛塔",
                                "description": "可用信仰购买佛塔",
                            }
                        ],
                        "enhancer_beliefs": {},
                        "reformation_beliefs": {},
                    },
                    "current_religion_blocking": "ENDTURN_BLOCKING_FOUND_PANTHEON",
                },
            )
            return

        if method == "get_ideology_and_special_choices":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "blocking_type_name": "ENDTURN_BLOCKING_CHOOSE_IDEOLOGY",
                    "ideology": {
                        "__is_object": True,
                        "can_choose_ideology_now": True,
                        "available_ideologies": [
                            {
                                "__is_object": True,
                                "branch_id": 9,
                                "branch_type": "POLICY_BRANCH_FREEDOM",
                                "name": "自由",
                                "free_tenets_bonus": 2,
                                "adopted_count": 0,
                                "adopted_by_met_players": {},
                            },
                            {
                                "__is_object": True,
                                "branch_id": 10,
                                "branch_type": "POLICY_BRANCH_ORDER",
                                "name": "秩序",
                                "free_tenets_bonus": 2,
                                "adopted_count": 1,
                                "adopted_by_met_players": [1],
                            },
                        ],
                        "revolution": {
                            "__is_object": True,
                            "can_revolution": True,
                            "public_opinion_type": "REVOLUTIONARY_WAVE",
                            "public_opinion_unhappiness": 14,
                            "preferred_ideology_id": 10,
                            "preferred_ideology_type": "POLICY_BRANCH_ORDER",
                            "preferred_ideology_name": "秩序",
                            "anarchy_turns": 2,
                            "current_tenets_count": 4,
                            "tenets_lost": 2,
                        },
                    },
                    "great_person_choices": {
                        "__is_object": True,
                        "pending_free_count": 1,
                        "available_free_units": [
                            {
                                "__is_object": True,
                                "unit_id": 80,
                                "unit_type": "UNIT_SCIENTIST",
                                "name": "大科学家",
                                "eligible": True,
                            }
                        ],
                        "pending_faith_count": 0,
                        "available_faith_units": {},
                        "pending_maya_count": 0,
                        "is_free_maya_choice": False,
                        "available_maya_units": {},
                    },
                    "archaeology": {
                        "__is_object": True,
                        "has_pending_dig": True,
                        "plot_x": 12,
                        "plot_y": 14,
                        "unit_id": 505,
                        "is_written_artifact": False,
                        "artifact_type_id": 1,
                        "artifact_type_name": "ARTIFACT_BATTLE_MELEE",
                        "artifact_name": "远古战场遗迹",
                        "artifact_era": "ERA_ANCIENT",
                        "player1_id": 0,
                        "player2_id": 1,
                        "has_art_slot": True,
                        "has_writing_slot": True,
                        "available_choices": [
                            {
                                "__is_object": True,
                                "choice_id": 2,
                                "choice_name": "ARTIFACT_PLAYER1",
                                "target_player_id": 0,
                            },
                            {
                                "__is_object": True,
                                "choice_id": 1,
                                "choice_name": "LANDMARK",
                            },
                        ],
                    },
                },
            )
            return

        if method == "found_pantheon":
            belief = params.get("belief") or params.get("belief_id") or params.get("belief_type")
            if belief is None or belief == "":
                self._send_rpc_response(req_id, ok=False, error="Missing belief identifier")
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "applied": True,
                    "belief_id": belief if _is_int_strict(belief) else 2,
                    "belief_type": str(belief) if isinstance(belief, str) else "BELIEF_DESERT_FOLKLORE",
                    "faith_before": 120,
                    "faith_after": 120,
                    "blocking_after": "NO_BLOCKING",
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "found_or_enhance_religion":
            mode = params.get("mode")
            if not isinstance(mode, str) or mode.upper() not in {"FOUND", "ENHANCE", "REFORMATION"}:
                self._send_rpc_response(req_id, ok=False, error="Unsupported religion mode")
                return
            norm_mode = mode.upper()
            before_cnt = 0 if norm_mode == "FOUND" else (3 if norm_mode == "ENHANCE" else 5)
            after_cnt = 3 if norm_mode == "FOUND" else (5 if norm_mode == "ENHANCE" else 6)
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "applied": True,
                    "mode": norm_mode,
                    "religion_id": 1,
                    "belief_count_before": before_cnt,
                    "belief_count_after": after_cnt,
                    "blocking_after": "NO_BLOCKING",
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "set_faith_purchase_preference":
            p_type = params.get("purchase_type")
            if not isinstance(p_type, str) or not p_type:
                self._send_rpc_response(req_id, ok=False, error="Missing purchase_type")
                return
            norm_type = p_type.upper()
            type_map = {"NONE": 0, "SAVE_PROPHET": 1, "UNIT": 2, "BUILDING": 3}
            item = params.get("item")
            item_id = item if _is_int_strict(item) else (70 if norm_type == "UNIT" else (60 if norm_type == "BUILDING" else 0))
            item_type = str(item) if isinstance(item, str) else None
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "applied": True,
                    "purchase_type": norm_type,
                    "item_id": item_id,
                    "item_type": item_type,
                    "current_type_after": type_map.get(norm_type, 0),
                    "current_item_after": item_id,
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "choose_ideology":
            is_rev = bool(params.get("is_revolution", False))
            ideology = params.get("ideology")
            if (not is_rev) and (ideology is None or ideology == ""):
                self._send_rpc_response(req_id, ok=False, error="Missing ideology identifier")
                return
            branch_type = (
                str(ideology)
                if isinstance(ideology, str)
                else ("POLICY_BRANCH_ORDER" if is_rev else "POLICY_BRANCH_FREEDOM")
            )
            branch_id = ideology if _is_int_strict(ideology) else (10 if is_rev else 9)
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "applied": True,
                    "is_revolution": is_rev,
                    "ideology_branch_id": branch_id,
                    "ideology_branch_type": branch_type,
                    "free_tenets_after": 0 if is_rev else 2,
                    "blocking_after": "NO_BLOCKING",
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "choose_free_great_person":
            u_key = params.get("unit_type") or params.get("unit_id")
            if u_key is None or u_key == "":
                self._send_rpc_response(req_id, ok=False, error="Missing unit_type")
                return
            src = str(params.get("source_kind") or "FREE").upper()
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "applied": True,
                    "source_kind": src,
                    "unit_id": u_key if _is_int_strict(u_key) else 80,
                    "unit_type": str(u_key) if isinstance(u_key, str) else "UNIT_SCIENTIST",
                    "remaining_before": 1,
                    "remaining_after": 0,
                    "blocking_after": "NO_BLOCKING",
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "choose_archaeology_action":
            choice = params.get("choice")
            name_map = {
                1: "LANDMARK",
                2: "ARTIFACT_PLAYER1",
                3: "ARTIFACT_PLAYER2",
                4: "CULTURAL_RENAISSANCE",
                5: "WRITTEN_ARTIFACT",
            }
            id_map = {v: k for k, v in name_map.items()}
            if _is_int_strict(choice) and choice in name_map:
                c_id = choice
                c_name = name_map[choice]
            elif isinstance(choice, str) and choice.upper() in id_map:
                c_name = choice.upper()
                c_id = id_map[c_name]
            else:
                self._send_rpc_response(req_id, ok=False, error="Invalid archaeology choice")
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "applied": True,
                    "choice_id": c_id,
                    "choice_name": c_name,
                    "plot_x": int(params.get("plot_x") or 12),
                    "plot_y": int(params.get("plot_y") or 14),
                    "unit_id": int(params.get("unit_id") or 505),
                    "blocking_after": "NO_BLOCKING",
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        # -----------------------------------------------------------------
        # M2V2-WPD 7 项主外交、双边交易、AI 外交弹窗与城邦模拟
        # -----------------------------------------------------------------
        if method == "get_diplomacy_overview":
            inc_trade = params.get("include_tradeable", True) is not False
            inc_deals = params.get("include_current_deals", True) is not False
            civ_entry: dict[str, Any] = {
                "__is_object": True,
                "player_id": 1,
                "team_id": 1,
                "name": "Rome",
                "civ_type": "CIVILIZATION_ROME",
                "leader_type": "LEADER_AUGUSTUS",
                "score": 185,
                "era_id": 1,
                "approach_guess": 4,
                "approach_guess_name": "MAJOR_CIV_APPROACH_NEUTRAL",
                "opinion_modifiers": {},  # 故意模拟 Lua 5.1 空表 {} 测试 DEV-05 归一化
                "is_at_war": False,
                "can_declare_war": True,
                "can_make_peace": False,
                "peace_treaty_turns": 0,
                "is_dof": False,
                "can_ask_dof": True,
                "we_denounced_them": False,
                "they_denounced_us": False,
                "we_have_embassy_there": False,
                "they_have_embassy_here": False,
                "we_allow_open_borders": False,
                "they_allow_open_borders": False,
                "has_defensive_pact": False,
                "has_research_agreement": False,
            }
            if inc_trade and not self._in_leader_view:
                civ_entry["tradeable_from_us"] = {
                    "__is_object": True,
                    "max_gold": 320,
                    "max_gpt": 15,
                    "can_trade_gold": True,
                    "can_trade_gpt": True,
                    "can_allow_embassy": True,
                    "can_open_borders": True,
                    "can_defensive_pact": False,
                    "can_research_agreement": False,
                    "can_peace_treaty": False,
                    "resources": {},
                    "tradeable_cities": {},
                }
                civ_entry["tradeable_from_them"] = {
                    "__is_object": True,
                    "max_gold": 410,
                    "max_gpt": 18,
                    "can_trade_gold": True,
                    "can_trade_gpt": True,
                    "can_allow_embassy": True,
                    "can_open_borders": True,
                    "can_defensive_pact": False,
                    "can_research_agreement": False,
                    "can_peace_treaty": False,
                    "resources": [
                        {
                            "__is_object": True,
                            "resource_id": 10,
                            "resource_type": "RESOURCE_WINE",
                            "usage": "LUXURY",
                            "available_quantity": 2,
                        }
                    ],
                    "tradeable_cities": {},
                }
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "turn": self.current_turn,
                    "active_player": self.active_player,
                    "met_major_civ_count": 1,
                    "major_civs": [civ_entry],
                    "current_deals": {} if (not inc_deals or self._in_leader_view) else [],
                    "scratch_deal_skipped_in_leader_view": self._in_leader_view,
                },
            )
            return

        if method == "get_pending_diplo_prompt":
            has_prompt = self._pending_diplo_prompt is not None
            avail = (
                [
                    {"__is_object": True, "action": "ACCEPT_DEAL", "description": "接受当前交易报价"},
                    {"__is_object": True, "action": "REJECT_DEAL", "description": "拒绝交易并退出"},
                    {"__is_object": True, "action": "COUNTER_DEAL", "description": "提交修改后的还价单"},
                ]
                if has_prompt
                else {}
            )
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "turn": self.current_turn,
                    "active_player": self.active_player,
                    "in_leader_view": self._in_leader_view,
                    "has_pending_prompt": has_prompt,
                    "prompt": self._pending_diplo_prompt,
                    "scratch_deal_now": {
                        "__is_object": True,
                        "available": has_prompt,
                        "num_items": 1 if has_prompt else 0,
                        "from_player": 1 if has_prompt else -1,
                        "to_player": 0 if has_prompt else -1,
                        "items": [
                            {
                                "__is_object": True,
                                "item_type": 4,
                                "item_type_name": "TRADE_ITEM_OPEN_BORDERS",
                                "from_player": 1,
                                "duration": 30,
                                "final_turn": self.current_turn + 30,
                            }
                        ]
                        if has_prompt
                        else {},
                    },
                    "available_responses": avail,
                },
            )
            return

        if method == "get_city_states_overview":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "turn": self.current_turn,
                    "active_player": self.active_player,
                    "met_city_state_count": 1,
                    "city_states": [
                        {
                            "__is_object": True,
                            "player_id": 22,
                            "team_id": 22,
                            "name": "Geneva",
                            "minor_civ_type": "MINOR_CIV_GENEVA",
                            "trait": "MINOR_CIV_TRAIT_RELIGIOUS",
                            "personality": "MINOR_CIV_PERSONALITY_FRIENDLY",
                            "capital_x": 11,
                            "capital_y": 6,
                            "influence": 35,
                            "friendship_level": 1,
                            "influence_anchor": 0,
                            "influence_delta_per_turn": -0.75,
                            "is_at_war": False,
                            "can_make_peace": False,
                            "is_permanent_war": False,
                            "ally_player_id": -1,
                            "ally_name": "UNMET",
                            "ally_is_unmet": True,
                            "is_protected_by_us": False,
                            "can_pledge_protection": True,
                            "can_revoke_protection": False,
                            "resources": {},
                            "active_quests": {},
                            "gold_gift_tiers": [
                                {"__is_object": True, "gold": 250, "predicted_influence": 20, "can_afford": True},
                            ],
                            "can_gift_tile_improvement": False,
                            "gift_tile_improvement_cost": 200,
                            "improvable_plots": {},
                            "can_bully_gold": True,
                            "bully_gold_amount": 135,
                            "can_bully_unit": True,
                            "can_buyout": False,
                            "buyout_cost": 0,
                            "unit_spawning_disabled": False,
                        }
                    ],
                },
            )
            return

        if method == "propose_or_execute_deal":
            tid = int(params.get("target_player_id", -1))
            eval_only = bool(params.get("evaluate_only", False))
            eval_mode = str(params.get("evaluate_mode") or "EQUALIZE")
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "settlement_kind": "DIPLO_DEAL",
                    "target_player_id": tid,
                    "evaluate_only": eval_only,
                    "evaluate_mode": eval_mode,
                    "applied": True,
                    "gold_before": 320,
                    "gold_after": 320 if eval_only else 270,
                    "gold_delta": 0 if eval_only else -50,
                    "is_at_war_before": False,
                    "is_at_war_after": False,
                    "open_borders_after": not eval_only,
                    "embassy_after": False,
                    "deal_snapshot": {
                        "__is_object": True,
                        "available": True,
                        "num_items": 1,
                        "items": {},
                    },
                    "settle_wait_ms": 110,
                    "timed_out": False,
                },
            )
            return

        if method == "execute_diplomacy_action":
            tid = int(params.get("target_player_id", -1))
            act = str(params.get("action_type") or "").upper()
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "settlement_kind": "DIPLO_ACTION",
                    "target_player_id": tid,
                    "action_type": act,
                    "applied": True,
                    "is_at_war_after": act == "DECLARE_WAR",
                    "is_dof_after": act == "MAKE_DOF",
                    "is_denounced_after": act == "DENOUNCE",
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "respond_to_diplo_prompt":
            resp_act = str(params.get("response_action") or "").upper()
            leave_after = (
                bool(params["leave_after"])
                if params.get("leave_after") is not None
                else (resp_act != "EQUALIZE_DEAL")
            )
            tid = params.get("target_player_id")
            if tid is None and isinstance(self._pending_diplo_prompt, dict):
                tid = self._pending_diplo_prompt.get("from_player")
            if leave_after:
                self._pending_diplo_prompt = None
                self._in_leader_view = False
                if self.status == "AI_TURN_LOCKED" and self._advance_at is None:
                    self._advance_at = time.monotonic() + self.auto_advance_delay
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "settlement_kind": "DIPLO_RESPONSE",
                    "target_player_id": tid,
                    "response_action": resp_act,
                    "leave_after": leave_after,
                    "applied": True,
                    "scratch_deal_after": {
                        "__is_object": True,
                        "available": False,
                        "num_items": 0,
                        "items": {},
                    },
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "execute_city_state_action":
            mid = int(params.get("minor_player_id", -1))
            act = str(params.get("action_type") or "").upper()
            amt = int(params.get("gold_amount") or 0) if act == "GIFT_GOLD" else 0
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "__is_object": True,
                    "settlement_kind": "CITY_STATE_ACTION",
                    "minor_player_id": mid,
                    "action_type": act,
                    "applied": True,
                    "minor_alive_after": act != "BUYOUT",
                    "gold_before": 500,
                    "gold_after": 500 - amt,
                    "gold_delta": -amt,
                    "influence_before": 35,
                    "influence_after": 55 if act == "GIFT_GOLD" else 35,
                    "influence_delta": 20 if act == "GIFT_GOLD" else 0,
                    "ally_before": -1,
                    "ally_after": -1,
                    "is_at_war_after": False,
                    "is_protected_after": act == "PLEDGE_PROTECTION",
                    "unit_spawning_disabled_after": bool(params.get("disable", True))
                    if act == "TOGGLE_UNIT_SPAWNING"
                    else False,
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        # ------------------------------------------------------------------
        # M2V2-WPE：BNW 世界系统（5 只读 + 4 写执行）
        # ------------------------------------------------------------------
        if method == "get_trade_routes_overview":
            unit_id = params.get("unit_id")
            if unit_id is not None and unit_id != 5001:
                self._send_rpc_response(req_id, ok=False, error=f"Trade unit not found: {unit_id}")
                return
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "num_routes_used": 1,
                    "num_routes_available": 3,
                    "active_routes": [
                        {
                            "from_player_id": 0,
                            "to_player_id": 1,
                            "from_civ_name": "China",
                            "to_civ_name": "Rome",
                            "from_city_id": 8192,
                            "to_city_id": 9001,
                            "from_city_name": "Beijing",
                            "to_city_name": "Rome",
                            "from_x": 2,
                            "from_y": 2,
                            "to_x": 12,
                            "to_y": 8,
                            "domain_id": 2,
                            "domain": "LAND",
                            "turns_left": 18,
                            "from_gold_per_turn": 7.5,
                            "to_gold_per_turn": 3.0,
                            "from_science": 2.0,
                            "to_science": 1.0,
                            "from_food": 0.0,
                            "to_food": 0.0,
                            "from_production": 0.0,
                            "to_production": 0.0,
                            "from_religion_id": 1,
                            "from_religion_pressure": 6,
                            "to_religion_id": -1,
                            "to_religion_pressure": 0,
                        }
                    ],
                    "incoming_routes": {},
                    "trade_units": [
                        {
                            "unit_id": 5001,
                            "unit_type": "UNIT_CARAVAN",
                            "domain_id": 2,
                            "domain": "LAND",
                            "x": 2,
                            "y": 2,
                            "home_city_id": 8192,
                            "home_city_name": "Beijing",
                            "is_ready_to_move": True,
                            "moves_left": 2.0,
                        }
                    ],
                    "queried_unit_id": unit_id,
                    "potential_destinations": [
                        {
                            "target_x": 14,
                            "target_y": 7,
                            "target_city_id": 9101,
                            "target_city_name": "Geneva",
                            "target_owner_id": 22,
                            "target_civ_name": "Geneva",
                            "category": "CITY_STATE",
                            "trade_connection_type_id": 0,
                            "trade_connection_type": "INTERNATIONAL",
                            "domain_id": 2,
                            "domain": "LAND",
                            "my_gold": 8.4,
                            "their_gold": 2.0,
                            "my_science": 0.0,
                            "their_science": 0.0,
                            "my_food": 0.0,
                            "their_food": 0.0,
                            "my_production": 0.0,
                            "their_production": 0.0,
                            "from_religion_id": 1,
                            "from_pressure": 6,
                            "to_religion_id": -1,
                            "to_pressure": 0,
                        }
                    ]
                    if unit_id == 5001
                    else {},
                    "potential_home_cities": [
                        {"city_id": 8193, "name": "Shanghai", "x": 6, "y": 3, "is_coastal": True}
                    ]
                    if unit_id == 5001
                    else {},
                },
            )
            return

        if method == "get_espionage_overview":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "espionage_enabled": True,
                    "spies": [
                        {
                            "agent_index": 0,
                            "name": "Agent Li",
                            "rank": 1,
                            "rank_name": "Agent",
                            "state_key": "TXT_KEY_SPY_STATE_GATHERING_INTEL",
                            "state_text": "Gathering Intelligence",
                            "turns_left": 4,
                            "is_diplomat": False,
                            "city_x": 12,
                            "city_y": 8,
                            "city_id": 9001,
                            "city_name": "Rome",
                            "city_owner_id": 1,
                            "can_stage_coup": False,
                            "coup_chance": 0,
                        },
                        {
                            "agent_index": 1,
                            "name": "Agent Chen",
                            "rank": 2,
                            "rank_name": "Special Agent",
                            "state_key": "TXT_KEY_SPY_STATE_RIGGING_ELECTION",
                            "state_text": "Rigging Elections",
                            "turns_left": 2,
                            "is_diplomat": False,
                            "city_x": 14,
                            "city_y": 7,
                            "city_id": 9101,
                            "city_name": "Geneva",
                            "city_owner_id": 22,
                            "can_stage_coup": True,
                            "coup_chance": 72,
                        },
                    ],
                    "city_targets": [
                        {
                            "player_id": 1,
                            "civ_name": "Rome",
                            "city_id": 9001,
                            "city_name": "Rome",
                            "potential": 4,
                            "population": 12,
                            "is_capital": True,
                            "has_spy": True,
                            "can_be_diplomat": True,
                        }
                    ],
                    "intrigue_messages": {},
                    "shareable_intrigues": [
                        {
                            "target_player_id": 1,
                            "target_civ_name": "Rome",
                            "plotter_player_id": 2,
                            "intrigue_type": 1,
                        }
                    ],
                    "pending_steal_techs": [
                        {
                            "target_player_id": 1,
                            "target_civ_name": "Rome",
                            "num_techs_to_steal": 1,
                            "stealable_techs": [
                                {
                                    "tech_id": 28,
                                    "tech_type": "TECH_BANKING",
                                    "name": "Banking",
                                    "cost": 780,
                                }
                            ],
                        }
                    ],
                },
            )
            return

        if method == "get_world_congress_overview":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "league_founded": True,
                    "league_id": 1,
                    "league_name": "World Congress",
                    "is_united_nations": False,
                    "host_player_id": 0,
                    "turns_until_session": 0,
                    "turns_until_victory_session": -1,
                    "my_remaining_votes": 4,
                    "my_spent_votes": 0,
                    "my_remaining_proposals": 1,
                    "can_propose_now": True,
                    "members": [
                        {
                            "player_id": 0,
                            "civ_name": "China",
                            "is_host": True,
                            "total_votes": 4,
                            "remaining_votes": 4,
                            "spent_votes": 0,
                        },
                        {
                            "player_id": None,
                            "civ_name": "UNKNOWN",
                            "is_host": False,
                            "total_votes": 2,
                            "remaining_votes": 2,
                            "spent_votes": 0,
                        },
                    ],
                    "active_resolutions": [
                        {
                            "resolution_id": 100,
                            "resolution_type_id": 5,
                            "resolution_type": "RESOLUTION_STANDING_ARMY_TAX",
                            "name": "Standing Army Tax",
                            "choice_data": -1,
                            "can_propose_repeal": True,
                        }
                    ],
                    "pending_proposals": [
                        {
                            "resolution_id": 201,
                            "resolution_type_id": 10,
                            "resolution_type": "RESOLUTION_WORLD_FAIR",
                            "direction": "ENACT",
                            "on_hold": False,
                            "proposer_player_id": 0,
                            "proposer_choice": -1,
                            "voter_decision": "RESOLUTION_DECISION_YES_OR_NO",
                            "voter_choices": {},
                            "name": "World's Fair",
                        }
                    ],
                    "proposable_enact_resolutions": [
                        {
                            "resolution_type_id": 11,
                            "resolution_type": "RESOLUTION_ARTS_FUNDING",
                            "name": "Arts Funding",
                            "proposer_decision": "RESOLUTION_DECISION_NONE",
                            "valid_choices": {},
                        }
                    ],
                    "proposable_repeal_resolutions": {},
                    "world_projects": {},
                },
            )
            return

        if method == "get_culture_and_tourism_overview":
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "my_tourism": 28,
                    "public_opinion_type": "CONTENT",
                    "public_opinion_unhappiness": 0,
                    "preferred_ideology_branch_id": None,
                    "influence_matrix": [
                        {
                            "player_id": 1,
                            "civ_name": "Rome",
                            "their_tourism": 14,
                            "our_influence_on_them": 420,
                            "our_influence_percent": 35,
                            "our_influence_level": "FAMILIAR",
                            "our_tourism_modifier": 25,
                            "their_influence_on_us": 180,
                            "their_influence_percent": 15,
                            "their_influence_level": "EXOTIC",
                        }
                    ],
                    "my_great_work_slots": [
                        {
                            "city_id": 8192,
                            "city_name": "Beijing",
                            "building_id": 18,
                            "building_type": "BUILDING_GREAT_LIBRARY",
                            "building_name": "Great Library",
                            "building_class_id": 18,
                            "building_class": "BUILDINGCLASS_GREAT_LIBRARY",
                            "slot_type": "GREAT_WORK_SLOT_LITERATURE",
                            "theming_bonus": 0,
                            "slots": [
                                {
                                    "slot_index": 0,
                                    "work_index": 10,
                                    "work": {
                                        "work_index": 10,
                                        "great_work_type_id": 1,
                                        "great_work_type": "GREAT_WORK_ART_OF_WAR",
                                        "great_work_class_id": 1,
                                        "great_work_class": "GREAT_WORK_LITERATURE",
                                        "name": "The Art of War",
                                        "creator_player_id": 0,
                                        "creator_civ_name": "China",
                                        "era_id": 1,
                                        "era_type": "ERA_CLASSICAL",
                                        "era_short": "Classical",
                                    },
                                },
                                {"slot_index": 1, "work_index": -1, "work": None},
                            ],
                        }
                    ],
                    "my_swappable_works": {
                        "writing_work_index": -1,
                        "art_work_index": -1,
                        "artifact_work_index": -1,
                        "music_work_index": -1,
                    },
                    "global_swappable_works": {},
                },
            )
            return

        if method == "get_victory_and_demographics":
            metric = {
                "value": 100.0,
                "rank": 2,
                "total_civs": 3,
                "best_value": 150.0,
                "best_player_id": None,
                "best_civ_name": "UNKNOWN",
                "average_value": 115.0,
                "worst_value": 95.0,
                "worst_player_id": 1,
                "worst_civ_name": "Rome",
            }
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "current_turn": self.current_turn,
                    "max_turns": 500,
                    "demographics": {
                        "population": metric,
                        "crop_yield": metric,
                        "manufactured_goods": metric,
                        "gnp": metric,
                        "land": metric,
                        "soldiers": metric,
                        "approval": metric,
                        "literacy": metric,
                    },
                    "scores": [
                        {
                            "player_id": None,
                            "is_met": False,
                            "civ_name": "UNKNOWN",
                            "leader_name": "UNKNOWN",
                            "total_score": 495,
                        },
                        {
                            "player_id": 0,
                            "is_met": True,
                            "civ_name": "China",
                            "leader_name": "Wu Zetian",
                            "total_score": 412,
                        },
                    ],
                    "victories": {
                        "domination": {
                            "enabled": True,
                            "my_original_capitals_controlled": 1,
                            "total_original_capitals": 3,
                        },
                        "science": {
                            "enabled": True,
                            "my_apollo_completed": False,
                            "my_spaceship_parts_completed": 0,
                            "spaceship_parts_required": 6,
                            "known_civs_progress": [
                                {
                                    "player_id": 0,
                                    "civ_name": "China",
                                    "apollo_completed": False,
                                    "spaceship_parts_completed": 0,
                                }
                            ],
                        },
                        "cultural": {
                            "enabled": True,
                            "my_civs_influential_on": 0,
                            "civs_needed": 2,
                            "my_tourism": 28,
                        },
                        "diplomatic": {
                            "enabled": True,
                            "is_united_nations_active": False,
                            "votes_needed": 16,
                            "my_total_votes": 4,
                        },
                        "time": {
                            "enabled": True,
                            "current_turn": self.current_turn,
                            "max_turns": 500,
                        },
                    },
                },
            )
            return

        if method == "manage_trade_unit":
            op = str(params.get("operation", "")).upper()
            uid = int(params.get("unit_id", 0))
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "applied": True,
                    "operation": op,
                    "unit_id": uid,
                    "target_x": params.get("target_x", 14),
                    "target_y": params.get("target_y", 7),
                    "routes_used_after": 2 if op == "ESTABLISH_ROUTE" else 1,
                    "blocking_after": "NO_BLOCKING",
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "manage_espionage":
            op = str(params.get("operation", "")).upper()
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "applied": True,
                    "operation": op,
                    "agent_index": params.get("agent_index"),
                    "target_player_id": params.get("target_player_id"),
                    "target_city_id": params.get("target_city_id"),
                    "tech_id": 28 if op == "STEAL_TECH" else None,
                    "tech_type": "TECH_BANKING" if op == "STEAL_TECH" else None,
                    "minor_ally_after": 0 if op == "STAGE_COUP" else None,
                    "blocking_after": "NO_BLOCKING",
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "execute_world_congress_action":
            op = str(params.get("operation", "")).upper()
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "applied": True,
                    "operation": op,
                    "league_id": 1,
                    "remaining_votes_after": 0 if op == "VOTE" else 4,
                    "remaining_proposals_after": 0 if op in ("PROPOSE_ENACT", "PROPOSE_REPEAL") else 1,
                    "blocking_after": "NO_BLOCKING",
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "manage_great_works":
            op = str(params.get("operation", "")).upper()
            self._send_rpc_response(
                req_id,
                ok=True,
                data={
                    "applied": True,
                    "operation": op,
                    "settle_wait_ms": 100,
                    "timed_out": False,
                },
            )
            return

        if method == "get_oracle_eval_snapshot":
            if not self.enable_oracle_channel:
                self._send_rpc_response(
                    req_id,
                    ok=False,
                    error="Oracle eval channel is disabled",
                )
                return
            for bkey in (
                "include_map_summary",
                "include_cities",
                "include_units",
                "include_minor_civs",
                "include_diplomacy_matrix",
            ):
                if bkey in params and not isinstance(params[bkey], bool):
                    self._send_rpc_response(
                        req_id,
                        ok=False,
                        error=f"Invalid parameter '{bkey}': must be a boolean",
                    )
                    return
            max_units = 100
            if "max_units_per_player" in params and params["max_units_per_player"] is not None:
                raw_max = params["max_units_per_player"]
                if not _is_int_strict(raw_max) or raw_max < 1:
                    self._send_rpc_response(
                        req_id,
                        ok=False,
                        error="Invalid parameter 'max_units_per_player': must be a positive integer",
                    )
                    return
                max_units = min(raw_max, 300)

            include_map_summary = params.get("include_map_summary", True) is not False
            include_cities = params.get("include_cities", False) is True
            include_units = params.get("include_units", False) is True
            include_minor_civs = params.get("include_minor_civs", False) is True
            include_diplomacy_matrix = params.get("include_diplomacy_matrix", True) is not False

            all_p0_units = [
                {
                    "unit_id": 101,
                    "unit_type": "UNIT_CHINESE_CHUKONU",
                    "x": 12,
                    "y": 8,
                    "hp": 100,
                    "max_hp": 100,
                    "is_combat": True,
                    "strength": 13,
                    "ranged_strength": 14,
                },
                {
                    "unit_id": 102,
                    "unit_type": "UNIT_WORKER",
                    "x": 11,
                    "y": 8,
                    "hp": 100,
                    "max_hp": 100,
                    "is_combat": False,
                    "strength": 0,
                    "ranged_strength": 0,
                },
            ]
            all_p1_units = [
                {
                    "unit_id": 201,
                    "unit_type": "UNIT_JAPANESE_SAMURAI",
                    "x": 20,
                    "y": 14,
                    "hp": 90,
                    "max_hp": 100,
                    "is_combat": True,
                    "strength": 21,
                    "ranged_strength": 0,
                },
            ]

            p0_entry: dict[str, Any] = {
                "player_id": 0,
                "team_id": 0,
                "civ_name": "China",
                "leader_name": "Wu Zetian",
                "is_human": True,
                "is_active_player": True,
                "is_alive": True,
                "era_id": 2,
                "era_name": "ERA_MEDIEVAL",
                "gold": 420,
                "gold_per_turn": 24,
                "science_per_turn": 58,
                "culture_per_turn": 22,
                "faith": 180,
                "faith_per_turn": 12,
                "tourism": 4,
                "happiness": 18,
                "excess_happiness": 7,
                "golden_age_turns_left": 0,
                "num_cities": 2,
                "total_population": 15,
                "real_population": 380000,
                "num_plots": 36,
                "num_units": len(all_p0_units),
                "combat_unit_count": 1,
                "military_might": 310,
                "tech_count": 18,
                "policy_count": 7,
                "wonder_count": 2,
                "original_capitals_controlled": 1,
                "total_score": 485,
                "score_cities": 40,
                "score_population": 90,
                "score_land": 36,
                "score_wonders": 50,
                "score_techs": 72,
                "score_policies": 28,
                "score_religion": 12,
                "score_great_works": 4,
                "apollo_completed": False,
                "spaceship_parts_completed": 0,
                "civs_influential_on": 0,
                "league_votes": 2,
            }
            p1_entry: dict[str, Any] = {
                "player_id": 1,
                "team_id": 1,
                "civ_name": "Japan",
                "leader_name": "Oda Nobunaga",
                "is_human": False,
                "is_active_player": False,
                "is_alive": True,
                "era_id": 2,
                "era_name": "ERA_MEDIEVAL",
                "gold": 290,
                "gold_per_turn": 15,
                "science_per_turn": 49,
                "culture_per_turn": 18,
                "faith": 95,
                "faith_per_turn": 8,
                "tourism": 2,
                "happiness": 14,
                "excess_happiness": 4,
                "golden_age_turns_left": 0,
                "num_cities": 2,
                "total_population": 13,
                "real_population": 310000,
                "num_plots": 30,
                "num_units": len(all_p1_units),
                "combat_unit_count": 1,
                "military_might": 360,
                "tech_count": 16,
                "policy_count": 6,
                "wonder_count": 1,
                "original_capitals_controlled": 1,
                "total_score": 440,
                "score_cities": 40,
                "score_population": 78,
                "score_land": 30,
                "score_wonders": 25,
                "score_techs": 64,
                "score_policies": 24,
                "score_religion": 8,
                "score_great_works": 0,
                "apollo_completed": False,
                "spaceship_parts_completed": 0,
                "civs_influential_on": 0,
                "league_votes": 2,
            }
            if include_diplomacy_matrix:
                p1_entry["diplomacy_to_active"] = {
                    "is_met": True,
                    "is_at_war": False,
                    "has_dof": False,
                    "is_denounced_us": False,
                    "true_approach_id": 2,
                    "true_approach_name": "DECEPTIVE",
                    "approach_guess_id": 4,
                    "approach_guess_name": "FRIENDLY",
                }
            if include_cities:
                p0_entry["cities"] = [
                    {
                        "city_id": 8192,
                        "name": "Beijing",
                        "x": 10,
                        "y": 8,
                        "population": 10,
                        "is_capital": True,
                        "is_original_capital": True,
                        "is_puppet": False,
                        "hp": 250,
                        "max_hp": 250,
                        "strength": 26,
                    }
                ]
                p1_entry["cities"] = [
                    {
                        "city_id": 16384,
                        "name": "Kyoto",
                        "x": 22,
                        "y": 14,
                        "population": 9,
                        "is_capital": True,
                        "is_original_capital": True,
                        "is_puppet": False,
                        "hp": 240,
                        "max_hp": 240,
                        "strength": 24,
                    }
                ]
            if include_units:
                p0_entry["units"] = all_p0_units[:max_units]
                p0_entry["units_truncated"] = len(all_p0_units) > max_units
                p1_entry["units"] = all_p1_units[:max_units]
                p1_entry["units_truncated"] = len(all_p1_units) > max_units

            oracle_payload: dict[str, Any] = {
                "oracle_channel": True,
                "turn": self.current_turn,
                "max_turns": 500,
                "active_player_id": self.active_player,
                "game_state": {
                    "state_id": 0,
                    "state_name": "GAMEPLAY_GAMESTATE_ON",
                    "is_game_over": False,
                    "winner_team_id": -1,
                    "victory_type_id": -1,
                    "victory_type_name": None,
                    "active_player_alive": True,
                    "active_player_won": False,
                },
                "map_summary": (
                    {
                        "width": 66,
                        "height": 42,
                        "total_plots": 2772,
                        "land_plots": 1650,
                        "water_plots": 1122,
                        "active_player_revealed_plots": 693,
                        "active_player_explored_ratio": 0.25,
                        "barbarian_camp_count": 5,
                        "natural_wonder_count": 3,
                        "owner_plot_counts": [
                            {"player_id": 0, "plot_count": 36},
                            {"player_id": 1, "plot_count": 30},
                        ],
                    }
                    if include_map_summary
                    else None
                ),
                "major_civs": [p0_entry, p1_entry],
                "minor_civs": (
                    [
                        {
                            "player_id": 22,
                            "name": "Geneva",
                            "ally_id": 0,
                            "active_player_influence": 65,
                            "is_at_war_with_active": False,
                            "num_cities": 1,
                            "num_units": 3,
                        }
                    ]
                    if include_minor_civs
                    else None
                ),
                "eval_features": {
                    "alive_major_count": 2,
                    "active_score": 485,
                    "active_score_rank": 1,
                    "score_lead_over_best_rival": 45,
                    "score_ratio_to_avg": 1.05,
                    "active_military_might": 310,
                    "military_rank": 2,
                    "military_ratio_to_best_rival": 0.86,
                    "active_science_per_turn": 58,
                    "science_rank": 1,
                    "active_tech_count": 18,
                    "tech_lead_over_best_rival": 2,
                    "active_population": 15,
                    "active_cities": 2,
                    "active_excess_happiness": 7,
                    "active_gold": 420,
                    "active_at_war_major_count": 0,
                },
            }
            self._send_rpc_response(req_id, ok=True, data=oracle_payload)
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
        diplo_prompt_on_ai_turn: bool = False,
        enable_oracle_channel: bool = False,
        full_v1_dto: bool = False,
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
        self.diplo_prompt_on_ai_turn = diplo_prompt_on_ai_turn
        self.enable_oracle_channel = enable_oracle_channel
        self.full_v1_dto = full_v1_dto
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
        if self.diplo_prompt_on_ai_turn:
            cmd.append("--diplo-prompt-on-ai-turn")
        if self.enable_oracle_channel:
            cmd.append("--enable-oracle-channel")
        if self.full_v1_dto:
            cmd.append("--full-v1-dto")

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
    parser.add_argument("--diplo-prompt-on-ai-turn", action="store_true")
    parser.add_argument("--enable-oracle-channel", action="store_true")
    parser.add_argument("--full-v1-dto", action="store_true")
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
        diplo_prompt_on_ai_turn=args.diplo_prompt_on_ai_turn,
        enable_oracle_channel=args.enable_oracle_channel,
        full_v1_dto=args.full_v1_dto,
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

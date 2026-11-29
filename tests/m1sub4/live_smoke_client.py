# -*- coding: utf-8 -*-
"""
模块名称：tests/m1sub4/live_smoke_client.py
职责说明：
    M1Sub4 WP4 正式部署态原生《文明5：BNW v1.0.3.279》+ IGE 真机全链路验收驱动客户端。
    严格对齐决策 D-04 / D-05 / D-06 与红线 I-02 ~ I-06，直接对接正式部署的
    MODS/Civ5AgentBridge/（零临时垫片、零修改 mod/ 源码），通过
    ModUserData/Civ5AgentBridge-1.db 完成全链路实机实证，覆盖 WP4 全部验收项与
    模块 1 全部 20 项 SQLite IPC 方法，支撑后续 M1 总验收（M1-S6）。

核心协议特性：
    1. 短连接 + timeout=10.0 + BEGIN IMMEDIATE + 瞬态 database is locked 退避重试（风险 R-01）；
    2. 双通道分片读取（红线 I-02）：
       - 生产通道：sqlite3 text_factory = bytes 拼接 <key>#chunk_1..N 原始字节后统一 UTF-8 解码；
       - 严检通道：sqlite3 text_factory = str 逐片读取校验每片均可独立 UTF-8 解码（0 OperationalError）；
    3. 出站请求按 UTF-8 首字节边界对齐 3000B 分片，原子写入 rpc_session_id / rpc_request /
       rpc_request_req_id 屏障（并在切换会话或重置 req_id 前清理旧 rpc_response_req_id 避免读到脏响应）；
    4. 26 项全链路实机用例（L-01 ~ L-26），支持按阶段运行、自动联动外部命令点击手动同步按钮、
       输出结构化 JSON 实证报告及自动审计 Logs/Lua.log。

使用示例：
    python Civ5AgentBridge/tests/m1sub4/live_smoke_client.py --phase preflight
    python Civ5AgentBridge/tests/m1sub4/live_smoke_client.py --phase all --json-report report.json
    python Civ5AgentBridge/tests/m1sub4/live_smoke_client.py --phase manual_sync --manual-sync-cmd "python helper.py click-sync"
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from typing import Any
import uuid

# 默认路径由本文件位置动态推导：Civ5AgentBridge/tests/m1sub4/live_smoke_client.py -> Civ5 用户目录
CIV5_USER_DIR = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = CIV5_USER_DIR / "ModUserData" / "Civ5AgentBridge-1.db"
DEFAULT_LUA_LOG_PATH = CIV5_USER_DIR / "Logs" / "Lua.log"
CHUNK_SIZE_BYTES = 3000


def _configure_stdio() -> None:
    """在非 TTY 管道下将标准输出/错误切至 UTF-8，避免 Windows GBK 编码报错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            is_utf8 = (stream.encoding or "").lower().replace("-", "") == "utf8"
            if not stream.isatty() and not is_utf8:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


@dataclass
class PayloadReadResult:
    """双通道 SimpleValues 载荷读取结果。"""

    key: str
    text: str | None
    byte_len: int
    chunk_count: int
    strict_chunks_checked: int
    strict_chunk_errors: list[str] = field(default_factory=list)


@dataclass
class RpcCallResult:
    """单次 RPC 调用结果（含端到端 RTT 与双通道分片审计）。"""

    req_id: int
    method: str
    ok: bool
    data: Any
    error: str | None
    rtt_ms: float
    payload: PayloadReadResult
    raw_envelope: dict[str, Any]


@dataclass
class CaseOutcome:
    """单条实机验收用例结果。"""

    case_id: str
    title: str
    status: str  # PASS | FAIL | SKIP
    detail: str
    rtt_ms: float | None = None
    metrics: dict[str, Any] = field(default_factory=dict)


def split_utf8_bytes_aligned(raw: bytes, chunk_size: int = CHUNK_SIZE_BYTES) -> list[bytes]:
    """
    按 UTF-8 首字节边界对齐切分字节流（与 Lua CAB_ExternalIO.WritePayload 严格对称）。
    原因：若右边界落于 UTF-8 续字节（0x80..0xBF）前，最多回退 3 字节对齐至完整字符边界。
    """
    csize = max(4, int(chunk_size))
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


class LiveSqliteBridgeClient:
    """
    面向正式部署态 Civ5AgentBridge 的真机 SQLite SimpleValues 客户端。
    """

    def __init__(
        self,
        db_path: Path = DEFAULT_DB_PATH,
        default_timeout_sec: float = 12.0,
        poll_interval_sec: float = 0.025,
    ) -> None:
        self.db_path = Path(db_path)
        self.default_timeout_sec = default_timeout_sec
        self.poll_interval_sec = poll_interval_sec
        self.session_id: str = ""
        self._req_id: int = 0

    def _run_with_retry(self, fn):
        """对瞬态 SQLite 文件锁冲突执行有限退避重试（防 R-01 并发撞锁）。"""
        last_exc: Exception | None = None
        for attempt in range(20):
            try:
                return fn()
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if "locked" in msg or "busy" in msg:
                    last_exc = exc
                    time.sleep(min(0.02 * (attempt + 1), 0.25))
                    continue
                raise
        raise sqlite3.OperationalError(f"SQLite retry exhausted: {last_exc}")

    def _connect(self, text_factory=bytes) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.text_factory = text_factory
        conn.execute(
            "CREATE TABLE IF NOT EXISTS SimpleValues(Name TEXT Primary Key, Value VARIANT)"
        )
        return conn

    def get_value_str(self, key: str) -> str | None:
        """通过 text_factory=bytes 安全读取单键并 UTF-8 解码为字符串。"""

        def _op() -> str | None:
            conn = self._connect(text_factory=bytes)
            try:
                row = conn.execute(
                    "SELECT Value FROM SimpleValues WHERE Name = ?", (key,)
                ).fetchone()
                if row is None or row[0] is None:
                    return None
                val = row[0]
                if isinstance(val, (bytes, bytearray)):
                    return bytes(val).decode("utf-8", errors="replace")
                return str(val)
            finally:
                conn.close()

        return self._run_with_retry(_op)

    def read_payload_dual(self, key: str) -> PayloadReadResult:
        """
        双通道读取 SimpleValues 载荷：
          1. 生产通道（text_factory=bytes）：拼接全部 #chunk_1..N 原始字节后统一 UTF-8 解码；
          2. 严检通道（text_factory=str）：逐片验证每个分片可独立 UTF-8 解码，零 OperationalError。
        """

        def _op() -> PayloadReadResult:
            conn_b = self._connect(text_factory=bytes)
            try:
                cnt_row = conn_b.execute(
                    "SELECT Value FROM SimpleValues WHERE Name = ?",
                    (f"{key}#chunk_count",),
                ).fetchone()
                chunk_count = 0
                if cnt_row is not None and cnt_row[0] is not None:
                    cnt_raw = cnt_row[0]
                    cnt_str = (
                        bytes(cnt_raw).decode("utf-8", errors="replace")
                        if isinstance(cnt_raw, (bytes, bytearray))
                        else str(cnt_raw)
                    )
                    if cnt_str.isdigit():
                        chunk_count = int(cnt_str)

                if chunk_count > 0:
                    parts: list[bytes] = []
                    for idx in range(1, chunk_count + 1):
                        crow = conn_b.execute(
                            "SELECT Value FROM SimpleValues WHERE Name = ?",
                            (f"{key}#chunk_{idx}",),
                        ).fetchone()
                        if crow is None or crow[0] is None:
                            raise RuntimeError(
                                f"Missing chunk #{idx}/{chunk_count} for key '{key}'"
                            )
                        val = crow[0]
                        parts.append(
                            bytes(val)
                            if isinstance(val, (bytes, bytearray))
                            else str(val).encode("utf-8")
                        )
                    raw = b"".join(parts)
                else:
                    vrow = conn_b.execute(
                        "SELECT Value FROM SimpleValues WHERE Name = ?", (key,)
                    ).fetchone()
                    if vrow is None or vrow[0] is None:
                        return PayloadReadResult(key, None, 0, 0, 0, [])
                    val = vrow[0]
                    raw = (
                        bytes(val)
                        if isinstance(val, (bytes, bytearray))
                        else str(val).encode("utf-8")
                    )
            finally:
                conn_b.close()

            text = raw.decode("utf-8")

            # 严检通道：逐片按 Python 默认 text_factory=str 读取，验证红线 I-02
            strict_errors: list[str] = []
            strict_checked = 0
            conn_s = self._connect(text_factory=str)
            try:
                keys_to_check = (
                    [f"{key}#chunk_{i}" for i in range(1, chunk_count + 1)]
                    if chunk_count > 0
                    else [key]
                )
                for ck in keys_to_check:
                    strict_checked += 1
                    try:
                        conn_s.execute(
                            "SELECT Value FROM SimpleValues WHERE Name = ?", (ck,)
                        ).fetchone()
                    except Exception as exc:
                        strict_errors.append(f"{ck}: {type(exc).__name__}: {exc}")
            finally:
                conn_s.close()

            return PayloadReadResult(
                key=key,
                text=text,
                byte_len=len(raw),
                chunk_count=chunk_count,
                strict_chunks_checked=strict_checked,
                strict_chunk_errors=strict_errors,
            )

        return self._run_with_retry(_op)

    def read_heartbeat(self) -> dict[str, Any] | None:
        """读取并解析 bridge_heartbeat JSON 对象。"""
        raw = self.get_value_str("bridge_heartbeat")
        if not raw:
            return None
        return json.loads(raw)

    def read_turn_overview_auto(
        self,
    ) -> tuple[dict[str, Any] | None, int | None, PayloadReadResult]:
        """双通道读取自动推送的 turn_overview_auto 与其原子序号屏障 turn_overview_auto_seq。"""
        seq_raw = self.get_value_str("turn_overview_auto_seq")
        seq = int(seq_raw) if (seq_raw is not None and seq_raw.isdigit()) else None
        payload = self.read_payload_dual("turn_overview_auto")
        if payload.text is None:
            return None, seq, payload
        return json.loads(payload.text), seq, payload

    def start_new_session(self, session_id: str | None = None) -> str:
        """
        切换至新的非空 rpc_session_id 并将本地请求计数复位为 0（下一次发包即 req_id=1）。
        同时清零 rpc_request_req_id / rpc_response_req_id，避免与旧会话响应编号撞车。
        """
        sid = session_id or f"m1sub4-wp4-{uuid.uuid4().hex[:8]}"
        self.session_id = sid
        self._req_id = 0

        def _op() -> None:
            conn = self._connect(text_factory=bytes)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                    ("rpc_session_id", sid),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                    ("rpc_request_req_id", "0"),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                    ("rpc_response_req_id", "0"),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        self._run_with_retry(_op)
        return sid

    def _submit_raw_request_atomic(
        self,
        req_id: int,
        raw_payload_bytes: bytes,
        force_chunked: bool = False,
        clear_stale_response_barrier: bool = True,
    ) -> int:
        """
        在单个 BEGIN IMMEDIATE 事务中写入 rpc_session_id、rpc_request（必要时 UTF-8 对齐分片）
        与最后一步原子发布屏障 rpc_request_req_id。返回写入分片数（0 表示单槽位）。
        """

        def _op() -> int:
            conn = self._connect(text_factory=bytes)
            try:
                conn.execute("BEGIN IMMEDIATE")
                if self.session_id:
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        ("rpc_session_id", self.session_id),
                    )
                if clear_stale_response_barrier:
                    cur_resp = conn.execute(
                        "SELECT Value FROM SimpleValues WHERE Name = 'rpc_response_req_id'"
                    ).fetchone()
                    if cur_resp and cur_resp[0] is not None:
                        cur_str = (
                            bytes(cur_resp[0]).decode("utf-8", errors="replace")
                            if isinstance(cur_resp[0], (bytes, bytearray))
                            else str(cur_resp[0])
                        )
                        if cur_str == str(req_id):
                            conn.execute(
                                "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                                ("rpc_response_req_id", "0"),
                            )

                chunks_written = 0
                if force_chunked or len(raw_payload_bytes) > CHUNK_SIZE_BYTES:
                    parts = split_utf8_bytes_aligned(raw_payload_bytes, CHUNK_SIZE_BYTES)
                    chunks_written = len(parts)
                    for idx, part in enumerate(parts, start=1):
                        conn.execute(
                            "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, CAST(? AS TEXT))",
                            (f"rpc_request#chunk_{idx}", part),
                        )
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        ("rpc_request#chunk_count", str(chunks_written)),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        ("rpc_request", f"__CHUNKED__:{len(raw_payload_bytes)}"),
                    )
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, CAST(? AS TEXT))",
                        ("rpc_request", raw_payload_bytes),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        ("rpc_request#chunk_count", "0"),
                    )

                # 最后一步更新请求发布屏障
                conn.execute(
                    "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                    ("rpc_request_req_id", str(req_id)),
                )
                conn.execute("COMMIT")
                return chunks_written
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        return self._run_with_retry(_op)

    def _wait_response(self, req_id: int, timeout_sec: float) -> tuple[dict[str, Any], PayloadReadResult]:
        """轮询等待 rpc_response_req_id == req_id 并双通道读回响应信封。"""
        deadline = time.perf_counter() + timeout_sec
        while time.perf_counter() < deadline:
            resp_id_str = self.get_value_str("rpc_response_req_id")
            if resp_id_str is not None and resp_id_str.isdigit() and int(resp_id_str) == req_id:
                payload = self.read_payload_dual("rpc_response")
                if not payload.text:
                    raise RuntimeError(f"Empty rpc_response for req_id={req_id}")
                env = json.loads(payload.text)
                return env, payload
            time.sleep(self.poll_interval_sec)
        raise TimeoutError(
            f"Timed out waiting for rpc_response_req_id={req_id} after {timeout_sec:.1f}s "
            f"(db={self.db_path})"
        )

    def send_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout_sec: float | None = None,
        force_chunked: bool = False,
        req_id_override: int | None = None,
    ) -> RpcCallResult:
        """发送标准 JSON-RPC 请求并返回双通道读回结果（不因 ok=false 抛错，便于测试断言）。"""
        if not self.session_id:
            self.start_new_session()
        if req_id_override is not None:
            req_id = int(req_id_override)
        else:
            self._req_id += 1
            req_id = self._req_id

        req_obj = {
            "req_id": req_id,
            "session_id": self.session_id,
            "method": method,
            "params": params or {},
        }
        raw_bytes = json.dumps(req_obj, ensure_ascii=False).encode("utf-8")
        t0 = time.perf_counter()
        self._submit_raw_request_atomic(req_id, raw_bytes, force_chunked=force_chunked)
        env, payload = self._wait_response(
            req_id, timeout_sec if timeout_sec is not None else self.default_timeout_sec
        )
        rtt_ms = (time.perf_counter() - t0) * 1000.0
        return RpcCallResult(
            req_id=req_id,
            method=method,
            ok=bool(env.get("ok") is True),
            data=env.get("data"),
            error=env.get("error"),
            rtt_ms=rtt_ms,
            payload=payload,
            raw_envelope=env,
        )

    def send_raw_request(
        self,
        raw_payload: str,
        timeout_sec: float | None = None,
        req_id_override: int | None = None,
    ) -> RpcCallResult:
        """发送任意原始字符串至 rpc_request 槽位（用于注入坏 JSON / 非对象 / 空载荷验证 I-05）。"""
        if not self.session_id:
            self.start_new_session()
        if req_id_override is not None:
            req_id = int(req_id_override)
        else:
            self._req_id += 1
            req_id = self._req_id

        raw_bytes = raw_payload.encode("utf-8")
        t0 = time.perf_counter()
        self._submit_raw_request_atomic(req_id, raw_bytes, force_chunked=False)
        env, payload = self._wait_response(
            req_id, timeout_sec if timeout_sec is not None else self.default_timeout_sec
        )
        rtt_ms = (time.perf_counter() - t0) * 1000.0
        return RpcCallResult(
            req_id=req_id,
            method="<raw>",
            ok=bool(env.get("ok") is True),
            data=env.get("data"),
            error=env.get("error"),
            rtt_ms=rtt_ms,
            payload=payload,
            raw_envelope=env,
        )

    def submit_stale_req_id_without_session_change(self, stale_req_id: int) -> None:
        """在不改变 rpc_session_id 的前提下写入陈旧低 req_id（验证 I-04 不盲猜重置）。"""
        payload = json.dumps(
            {"req_id": stale_req_id, "method": "ping", "params": {"echo": "STALE_SHOULD_IGNORE"}},
            ensure_ascii=False,
        ).encode("utf-8")
        self._submit_raw_request_atomic(
            stale_req_id,
            payload,
            force_chunked=False,
            clear_stale_response_barrier=True,
        )


def audit_lua_log(lua_log_path: Path) -> dict[str, Any]:
    """扫描 Logs/Lua.log，检查正式模块加载日志与零错误洁净性。"""
    if not lua_log_path.is_file():
        return {
            "exists": False,
            "total_lines": 0,
            "ui_initialized": False,
            "cab_log_lines": 0,
            "error_lines": [f"Lua.log 不存在: {lua_log_path}"],
        }
    raw = lua_log_path.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()

    error_patterns = (
        "Syntax Error",
        "Runtime Error",
        "stack traceback",
        "Unable to load file",
        "[Civ5AgentBridge][ERROR]",
        "[CAB_ExternalIO][ERROR]",
        "[CAB_Dispatcher][ERROR]",
        "[CAB_Collector][ERROR]",
        "[CAB_Executor][ERROR]",
    )
    error_lines: list[str] = []
    cab_lines = 0
    ui_initialized = False
    for idx, line in enumerate(lines, start=1):
        if "[CAB_" in line or "[Civ5AgentBridge]" in line:
            cab_lines += 1
        if "Civ5AgentBridgeUI initialized (modular 5-layer bridge active)" in line:
            ui_initialized = True
        for pat in error_patterns:
            if pat in line:
                error_lines.append(f"L{idx}: {line}")
                break

    return {
        "exists": True,
        "total_lines": len(lines),
        "ui_initialized": ui_initialized,
        "cab_log_lines": cab_lines,
        "error_lines": error_lines,
    }


class Wp4LiveAcceptanceRunner:
    """WP4 正式部署态真机全链路验收执行器（覆盖 L-01 ~ L-26）。"""

    def __init__(
        self,
        client: LiveSqliteBridgeClient,
        lua_log_path: Path,
        manual_sync_cmd: str | None = None,
        manual_sync_wait: float = 0.0,
    ) -> None:
        self.client = client
        self.lua_log_path = lua_log_path
        self.manual_sync_cmd = manual_sync_cmd
        self.manual_sync_wait = manual_sync_wait
        self.outcomes: list[CaseOutcome] = []
        self.ctx: dict[str, Any] = {}

    def record(
        self,
        case_id: str,
        title: str,
        status: str,
        detail: str,
        rtt_ms: float | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> CaseOutcome:
        outcome = CaseOutcome(
            case_id=case_id,
            title=title,
            status=status,
            detail=detail,
            rtt_ms=round(rtt_ms, 2) if rtt_ms is not None else None,
            metrics=metrics or {},
        )
        self.outcomes.append(outcome)
        tag = {"PASS": "[PASS]", "FAIL": "[FAIL]", "SKIP": "[SKIP]"}.get(status, f"[{status}]")
        rtt_str = f" ({outcome.rtt_ms:.1f}ms)" if outcome.rtt_ms is not None else ""
        print(f"  {tag} {case_id} {title}{rtt_str} -> {detail}")
        return outcome

    def _assert_zero_strict_chunk_errors(self, payload: PayloadReadResult) -> None:
        if payload.strict_chunk_errors:
            raise AssertionError(
                f"Python 逐片严格 UTF-8 解码失败（违反 I-02）: {payload.strict_chunk_errors}"
            )

    def _run_case(self, case_id: str, title: str, fn) -> None:
        try:
            fn(case_id, title)
        except Exception as exc:
            self.record(case_id, title, "FAIL", f"{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------------
    # P1: 冷启动心跳与首帧自动推送（L-01 ~ L-02）
    # ------------------------------------------------------------------
    def phase_preflight(self) -> None:
        print("== 阶段 P1：启动态心跳与首帧自动推送核验 (L-01 ~ L-02) ==")

        def l01(cid: str, title: str) -> None:
            hb = self.client.read_heartbeat()
            if not isinstance(hb, dict):
                raise AssertionError("bridge_heartbeat 为空或非 JSON 对象，请确认游戏已进图且 Mod 已启用")
            required = [
                "turn",
                "active_player",
                "is_turn_active",
                "status",
                "turn_seq",
                "last_req_id",
                "clock_ms",
            ]
            missing = [k for k in required if k not in hb]
            if missing:
                raise AssertionError(f"bridge_heartbeat 缺少契约字段: {missing}, actual={hb}")
            if hb["is_turn_active"] is not True:
                raise AssertionError(f"当前非玩家活动回合: {hb}")
            if not isinstance(hb["turn_seq"], int) or hb["turn_seq"] < 1:
                raise AssertionError(f"turn_seq 应 >= 1，实际: {hb['turn_seq']}")
            self.ctx["initial_heartbeat"] = hb
            self.record(
                cid,
                title,
                "PASS",
                f"turn={hb['turn']}, active_player={hb['active_player']}, status={hb['status']}, "
                f"turn_seq={hb['turn_seq']}, clock_ms={hb['clock_ms']}",
                metrics=hb,
            )

        def l02(cid: str, title: str) -> None:
            overview, auto_seq, payload = self.client.read_turn_overview_auto()
            self._assert_zero_strict_chunk_errors(payload)
            if not isinstance(overview, dict):
                raise AssertionError("turn_overview_auto 为空或非对象")
            hb = self.ctx.get("initial_heartbeat") or self.client.read_heartbeat() or {}
            if auto_seq is None or auto_seq < 1:
                raise AssertionError(f"turn_overview_auto_seq 非法: {auto_seq}")
            if hb and auto_seq != hb.get("turn_seq"):
                raise AssertionError(
                    f"原子序号屏障不一致: turn_overview_auto_seq={auto_seq}, heartbeat.turn_seq={hb.get('turn_seq')}"
                )
            for req_key in ("turn_number", "active_player_id", "our_cities", "our_units"):
                if req_key not in overview:
                    raise AssertionError(f"turn_overview_auto 缺少字段 '{req_key}'")
            self.ctx["overview"] = overview
            self.record(
                cid,
                title,
                "PASS",
                f"turn={overview['turn_number']}, civ={overview.get('player_civ')}, "
                f"cities={len(overview['our_cities'])}, units={len(overview['our_units'])}, "
                f"seq={auto_seq}, bytes={payload.byte_len}, chunks={payload.chunk_count}, "
                f"strict_utf8_err=0",
                metrics={
                    "turn_number": overview["turn_number"],
                    "auto_seq": auto_seq,
                    "byte_len": payload.byte_len,
                    "chunk_count": payload.chunk_count,
                    "strict_chunks_checked": payload.strict_chunks_checked,
                    "cities_count": len(overview["our_cities"]),
                    "units_count": len(overview["our_units"]),
                },
            )

        self._run_case("L-01", "正式 Mod 心跳 7 字段与活动回合态校验", l01)
        self._run_case("L-02", "首帧自动推送 turn_overview_auto 与序号屏障严检", l02)

    # ------------------------------------------------------------------
    # P2: rpc_session_id 会话切换重置与水位线防重放（L-03 ~ L-04）
    # ------------------------------------------------------------------
    def phase_session(self) -> None:
        print("== 阶段 P2：rpc_session_id 握手切换与水位线防重放 (L-03 ~ L-04) ==")

        def l03(cid: str, title: str) -> None:
            sid_a = self.client.start_new_session(f"wp4-sessA-{uuid.uuid4().hex[:6]}")
            r1 = self.client.send_rpc("ping", {"echo": "sessionA_req1"})
            self._assert_zero_strict_chunk_errors(r1.payload)
            if not r1.ok or r1.data.get("pong") != "sessionA_req1":
                raise AssertionError(f"sessionA req1 失败: {r1}")
            r2 = self.client.send_rpc("ping", {"echo": "sessionA_req2"})
            self._assert_zero_strict_chunk_errors(r2.payload)
            if not r2.ok or r2.data.get("pong") != "sessionA_req2" or r2.req_id != 2:
                raise AssertionError(f"sessionA req2 失败: {r2}")
            self.record(
                cid,
                title,
                "PASS",
                f"session={sid_a}, req_id=1..2 全部 pong 成功",
                rtt_ms=(r1.rtt_ms + r2.rtt_ms) / 2.0,
                metrics={"session_a": sid_a, "r1_ms": round(r1.rtt_ms, 2), "r2_ms": round(r2.rtt_ms, 2)},
            )

        def l04(cid: str, title: str) -> None:
            sid_b = self.client.start_new_session(f"wp4-sessB-{uuid.uuid4().hex[:6]}")
            r1 = self.client.send_rpc("ping", {"echo": "sessionB_reset_req1"})
            self._assert_zero_strict_chunk_errors(r1.payload)
            if not r1.ok or r1.req_id != 1 or r1.data.get("pong") != "sessionB_reset_req1":
                raise AssertionError(f"切换会话重置 req_id=1 失败: {r1}")
            # 推进至 req_id=2，然后故意写回低水位 req_id=1（不切会话）验证不盲猜重置
            r2 = self.client.send_rpc("ping", {"echo": "sessionB_req2"})
            if not r2.ok or r2.req_id != 2:
                raise AssertionError(f"sessionB req2 失败: {r2}")
            self.client.submit_stale_req_id_without_session_change(1)
            time.sleep(0.55)  # 覆盖至少 2 个 0.20s 轮询周期
            resp_id_after = self.client.get_value_str("rpc_response_req_id")
            if resp_id_after == "1":
                raise AssertionError("同会话写入陈旧低 req_id=1 竟触发了响应，违反红线 I-04！")
            # 再发 req_id=3 确认链路依然畅通
            r3 = self.client.send_rpc("ping", {"echo": "sessionB_req3_after_stale"})
            if not r3.ok or r3.req_id != 3 or r3.data.get("pong") != "sessionB_req3_after_stale":
                raise AssertionError(f"忽略陈旧请求后恢复 req3 失败: {r3}")
            self.record(
                cid,
                title,
                "PASS",
                f"切换 session={sid_b} 后 req_id=1 立即生效；同会话陈旧 req_id=1 严格忽略，req_id=3 正常响应",
                rtt_ms=r1.rtt_ms,
                metrics={"session_b": sid_b, "reset_r1_ms": round(r1.rtt_ms, 2), "r3_ms": round(r3.rtt_ms, 2)},
            )

        self._run_case("L-03", "新会话握手（Session A req_id=1,2）", l03)
        self._run_case("L-04", "跨会话重置 req_id=1 与同会话陈旧低水位防重放（I-04）", l04)

    # ------------------------------------------------------------------
    # P3: 多字节中文与 36KB+ 双向大载荷分片零错误（L-05 ~ L-07）
    # ------------------------------------------------------------------
    def phase_large_payload(self) -> None:
        print("== 阶段 P3：繁/简体中文与 36KB+ 双向分片 UTF-8 无损严检 (L-05 ~ L-07) ==")

        def l05(cid: str, title: str) -> None:
            # 构造 > 3500 字节的多字节 UTF-8 入站载荷（简体 + 繁体 + 4 字节 UTF-8 表情），验证 Python->Lua ReadPayload
            unit_block = "繁體中文測試與簡體文明五橋接😀🚀🏛️⚔️"
            inbound_payload = (unit_block * 90) + "END_MARKER_42"
            inbound_bytes = len(inbound_payload.encode("utf-8"))
            assert inbound_bytes > 3500
            res = self.client.send_rpc(
                "test_large_payload",
                {
                    "target_bytes": 36864,
                    "use_chunk": True,
                    "payload": inbound_payload,
                },
                force_chunked=True,
            )
            self._assert_zero_strict_chunk_errors(res.payload)
            if not res.ok or not isinstance(res.data, dict):
                raise AssertionError(f"test_large_payload 失败: {res}")
            if res.data.get("received_len") != inbound_bytes:
                raise AssertionError(
                    f"入站分片字节长度不一致: expected={inbound_bytes}, actual={res.data.get('received_len')}"
                )
            if res.data.get("generated_len") != 36864 or len(res.data.get("payload_blob", "")) != 36864:
                raise AssertionError(f"出站大包长度不匹配: generated_len={res.data.get('generated_len')}")
            if res.payload.chunk_count < 12:
                raise AssertionError(f"预期分片数 >= 12，实际: {res.payload.chunk_count}")
            self.record(
                cid,
                title,
                "PASS",
                f"入站 {inbound_bytes}B (含繁简中文+4B表情) 精准还原，出站 {res.payload.byte_len}B / "
                f"{res.payload.chunk_count} 分片，逐片 str 严检 0 错",
                rtt_ms=res.rtt_ms,
                metrics={
                    "inbound_bytes": inbound_bytes,
                    "outbound_bytes": res.payload.byte_len,
                    "outbound_chunks": res.payload.chunk_count,
                    "strict_chunks_checked": res.payload.strict_chunks_checked,
                },
            )

        def l06(cid: str, title: str) -> None:
            res = self.client.send_rpc("get_policy_options", {})
            self._assert_zero_strict_chunk_errors(res.payload)
            if not res.ok or not isinstance(res.data, dict):
                raise AssertionError(f"get_policy_options 失败: {res}")
            if "policy_branches" not in res.data or "culture" not in res.data:
                raise AssertionError(f"PolicyOptionsDTO 缺关键键: {list(res.data.keys())}")
            self.ctx["policy_options"] = res.data
            self.record(
                cid,
                title,
                "PASS",
                f"bytes={res.payload.byte_len}, chunks={res.payload.chunk_count}, "
                f"branches={len(res.data['policy_branches'])}, culture={res.data['culture']}/{res.data['next_policy_cost']}, "
                f"can_adopt={res.data['can_adopt_now']}, 逐片 str 严检 0 错",
                rtt_ms=res.rtt_ms,
                metrics={
                    "byte_len": res.payload.byte_len,
                    "chunk_count": res.payload.chunk_count,
                    "branches": len(res.data["policy_branches"]),
                    "strict_chunks_checked": res.payload.strict_chunks_checked,
                },
            )

        def l07(cid: str, title: str) -> None:
            res = self.client.send_rpc("get_turn_overview", {})
            self._assert_zero_strict_chunk_errors(res.payload)
            if not res.ok or not isinstance(res.data, dict):
                raise AssertionError(f"get_turn_overview 失败: {res}")
            self.ctx["overview"] = res.data
            self.record(
                cid,
                title,
                "PASS",
                f"turn={res.data.get('turn_number')}, civ={res.data.get('player_civ')}, "
                f"cities={len(res.data.get('our_cities', []))}, units={len(res.data.get('our_units', []))}, "
                f"bytes={res.payload.byte_len}, chunks={res.payload.chunk_count}, 逐片 str 严检 0 错",
                rtt_ms=res.rtt_ms,
                metrics={
                    "byte_len": res.payload.byte_len,
                    "chunk_count": res.payload.chunk_count,
                    "strict_chunks_checked": res.payload.strict_chunks_checked,
                },
            )

        self._run_case("L-05", "36KB+ 双向分片（含繁/简中文与 4 字节 UTF-8 表情）", l05)
        self._run_case("L-06", "get_policy_options 多字节中文大包分片零 UTF-8 错误（I-02）", l06)
        self._run_case("L-07", "get_turn_overview 实时全局快照双通道分片严检", l07)

    # ------------------------------------------------------------------
    # P4: 全量只读 IPC 方法与参数/方法错返（L-08 ~ L-10）
    # ------------------------------------------------------------------
    def phase_readonly(self) -> None:
        print("== 阶段 P4：全量只读 IPC 覆盖与结构化错返 (L-08 ~ L-10) ==")

        def l08(cid: str, title: str) -> None:
            r_eco = self.client.send_rpc("get_empire_economy", {})
            r_vis = self.client.send_rpc("get_visibility_summary", {})
            r_end = self.client.send_rpc("get_end_turn_status", {})
            r_res = self.client.send_rpc("get_research_options", {})
            for name, r in [
                ("get_empire_economy", r_eco),
                ("get_visibility_summary", r_vis),
                ("get_end_turn_status", r_end),
                ("get_research_options", r_res),
            ]:
                self._assert_zero_strict_chunk_errors(r.payload)
                if not r.ok or not isinstance(r.data, dict):
                    raise AssertionError(f"{name} 失败: {r}")
            self.ctx["economy"] = r_eco.data
            self.ctx["end_turn_status"] = r_end.data
            self.ctx["research_options"] = r_res.data
            avg_rtt = (r_eco.rtt_ms + r_vis.rtt_ms + r_end.rtt_ms + r_res.rtt_ms) / 4.0
            self.record(
                cid,
                title,
                "PASS",
                f"gold={r_eco.data.get('gold')}, vis_enemies={len(r_vis.data.get('visible_enemies') or [])}, "
                f"vis_enemy_cities={len(r_vis.data.get('visible_enemy_cities') or [])}, "
                f"blocking={r_end.data.get('blocking_type_name')}, avail_techs={len(r_res.data.get('available_techs', []))}",
                rtt_ms=avg_rtt,
                metrics={
                    "economy_ms": round(r_eco.rtt_ms, 2),
                    "visibility_ms": round(r_vis.rtt_ms, 2),
                    "end_turn_status_ms": round(r_end.rtt_ms, 2),
                    "research_ms": round(r_res.rtt_ms, 2),
                    "gold": r_eco.data.get("gold"),
                    "visible_enemies": len(r_vis.data.get("visible_enemies") or []),
                    "blocking_type_name": r_end.data.get("blocking_type_name"),
                },
            )

        def l09(cid: str, title: str) -> None:
            ov = self.ctx.get("overview")
            if not ov:
                ov = self.client.send_rpc("get_turn_overview", {}).data
                self.ctx["overview"] = ov
            cities = ov.get("our_cities") or []
            units = ov.get("our_units") or []
            if not cities or not units:
                raise AssertionError(f"需要至少 1 座城市与 1 个单位，实际 cities={len(cities)}, units={len(units)}")
            city_id = cities[0]["city_id"]
            unit_id = units[0]["unit_id"]

            r_city = self.client.send_rpc("get_city_detail", {"city_id": city_id, "include_purchasable": True})
            r_prom = self.client.send_rpc("get_unit_promotions", {"unit_id": unit_id})
            r_uctx = self.client.send_rpc("get_unit_context", {"unit_id": unit_id, "radius": 3})
            for name, r in [
                ("get_city_detail", r_city),
                ("get_unit_promotions", r_prom),
                ("get_unit_context", r_uctx),
            ]:
                self._assert_zero_strict_chunk_errors(r.payload)
                if not r.ok or not isinstance(r.data, dict):
                    raise AssertionError(f"{name} 失败: {r}")

            self.ctx["city_detail"] = r_city.data
            self.ctx["unit_context"] = r_uctx.data
            avg_rtt = (r_city.rtt_ms + r_prom.rtt_ms + r_uctx.rtt_ms) / 3.0
            self.record(
                cid,
                title,
                "PASS",
                f"city={r_city.data['city']['name']}(id={city_id}, buy_plots={len(r_city.data.get('purchasable_plots', []))}), "
                f"unit={unit_id}(level={r_prom.data.get('level')}, tiles={len(r_uctx.data.get('surrounding_tiles', []))}, "
                f"cands={len(r_uctx.data.get('candidate_actions', []))})",
                rtt_ms=avg_rtt,
                metrics={
                    "city_detail_ms": round(r_city.rtt_ms, 2),
                    "unit_promotions_ms": round(r_prom.rtt_ms, 2),
                    "unit_context_ms": round(r_uctx.rtt_ms, 2),
                },
            )

        def l10(cid: str, title: str) -> None:
            r_unk = self.client.send_rpc("non_existent_method_xyz", {})
            r_bad = self.client.send_rpc("get_city_detail", {})
            r_oor = self.client.send_rpc("get_city_detail", {"city_id": 99999999})
            if r_unk.ok or "Unknown RPC method" not in (r_unk.error or ""):
                raise AssertionError(f"未知方法未按契约错返: {r_unk}")
            if r_bad.ok or "city_id" not in (r_bad.error or ""):
                raise AssertionError(f"缺参未按契约错返: {r_bad}")
            if r_oor.ok:
                raise AssertionError(f"越界 city_id 应返回 ok=false: {r_oor}")
            self.record(
                cid,
                title,
                "PASS",
                f"未知方法/缺参/越界均返回 ok=false 结构化错返 ({r_unk.error} | {r_bad.error} | {r_oor.error})",
                rtt_ms=(r_unk.rtt_ms + r_bad.rtt_ms + r_oor.rtt_ms) / 3.0,
            )

        self._run_case("L-08", "全局只读四联查（economy / visibility / end_turn_status / research）", l08)
        self._run_case("L-09", "实体只读三联查（city_detail / unit_promotions / unit_context）", l09)
        self._run_case("L-10", "未知方法 / 缺参 / 越界实体结构化错返验证", l10)

    # ------------------------------------------------------------------
    # P5: CAB_ExternalIO 协议异常全隔离（L-11 ~ L-13）
    # ------------------------------------------------------------------
    def phase_faults(self) -> None:
        print("== 阶段 P5：CAB_ExternalIO 损坏/非对象/空请求异常全隔离 (L-11 ~ L-13) ==")

        def l11(cid: str, title: str) -> None:
            r_bad = self.client.send_raw_request("{broken_json: [1, 2")
            if r_bad.ok or "JSON decode error" not in (r_bad.error or ""):
                raise AssertionError(f"坏 JSON 未按 I-05 拦截: {r_bad}")
            r_ok = self.client.send_rpc("ping", {"echo": "alive_after_bad_json"})
            if not r_ok.ok or r_ok.data.get("pong") != "alive_after_bad_json":
                raise AssertionError(f"坏 JSON 后桥接未自愈: {r_ok}")
            self.record(
                cid,
                title,
                "PASS",
                f"拦截返回 '{r_bad.error}'，后续 ping 正常自愈",
                rtt_ms=r_bad.rtt_ms,
            )

        def l12(cid: str, title: str) -> None:
            r_arr = self.client.send_raw_request("[1, 2, 3]")
            r_nul = self.client.send_raw_request("null")
            if r_arr.ok or "expected JSON object" not in (r_arr.error or ""):
                raise AssertionError(f"JSON 数组未被 ExternalIO 拦截: {r_arr}")
            if r_nul.ok or "expected JSON object" not in (r_nul.error or ""):
                raise AssertionError(f"JSON null 未被 ExternalIO 拦截: {r_nul}")
            self.record(
                cid,
                title,
                "PASS",
                f"数组与 null 均被直接拦截回错 ('{r_arr.error}')",
                rtt_ms=(r_arr.rtt_ms + r_nul.rtt_ms) / 2.0,
            )

        def l13(cid: str, title: str) -> None:
            r_emp = self.client.send_raw_request("")
            if r_emp.ok or "Empty RPC request payload" not in (r_emp.error or ""):
                raise AssertionError(f"空载荷未按契约回错: {r_emp}")
            r_ok = self.client.send_rpc("ping", {"echo": "alive_after_empty"})
            if not r_ok.ok or r_ok.data.get("pong") != "alive_after_empty":
                raise AssertionError(f"空载荷后桥接未自愈: {r_ok}")
            self.record(
                cid,
                title,
                "PASS",
                f"空载荷回错 '{r_emp.error}'，后续 ping 正常自愈",
                rtt_ms=r_emp.rtt_ms,
            )

        self._run_case("L-11", "损坏 JSON 语法错返隔离与后续链路自愈（I-05）", l11)
        self._run_case("L-12", "非对象 JSON（数组 / null）直接拦截回错（D-04 / I-05）", l12)
        self._run_case("L-13", "空 RPC 请求载荷隔离回错（I-05）", l13)

    # ------------------------------------------------------------------
    # P6: 右上角手动同步按钮与序号隔离（L-14）
    # ------------------------------------------------------------------
    def phase_manual_sync(self) -> None:
        print("== 阶段 P6：右上角手动同步按钮点击与 turn_seq 隔离 (L-14) ==")

        def l14(cid: str, title: str) -> None:
            hb_before = self.client.read_heartbeat()
            _, seq_before, _ = self.client.read_turn_overview_auto()
            if not hb_before or seq_before is None:
                raise AssertionError("无法读取点击前心跳或 turn_overview_auto_seq")
            clock_before = hb_before.get("clock_ms", 0)

            # 通过一次 ping 确保心跳不是刚巧是 TURN_SYNCED，随后等待至少 0.1s
            self.client.send_rpc("ping", {"echo": "before_manual_sync"})
            time.sleep(0.15)

            if self.manual_sync_cmd:
                t0 = time.perf_counter()
                proc = subprocess.run(
                    self.manual_sync_cmd,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                if proc.returncode != 0:
                    raise AssertionError(
                        f"手动同步触发命令失败 (rc={proc.returncode}): {proc.stdout} {proc.stderr}"
                    )
            elif self.manual_sync_wait > 0:
                print(f"    [提示] 请在 {self.manual_sync_wait:.0f}s 内点击游戏右上角 Agent Bridge 同步按钮...")
                t0 = time.perf_counter()
            else:
                self.record(
                    cid,
                    title,
                    "SKIP",
                    "未指定 --manual-sync-cmd 或 --manual-sync-wait，跳过 UI 按钮点击检查",
                )
                return

            deadline = time.perf_counter() + max(8.0, self.manual_sync_wait)
            observed = None
            while time.perf_counter() < deadline:
                hb_now = self.client.read_heartbeat()
                if hb_now and hb_now.get("status") == "TURN_SYNCED" and hb_now.get("clock_ms", 0) > clock_before:
                    observed = hb_now
                    break
                time.sleep(0.1)

            if observed is None:
                hb_latest = self.client.read_heartbeat()
                raise AssertionError(
                    f"未观测到手动同步触发 TURN_SYNCED 刷新: before_clock={clock_before}, latest={hb_latest}"
                )

            ov_after, seq_after, payload_after = self.client.read_turn_overview_auto()
            self._assert_zero_strict_chunk_errors(payload_after)
            if seq_after != seq_before:
                raise AssertionError(
                    f"手动同步违规递增了 turn_overview_auto_seq（违反 S-05）: {seq_before} -> {seq_after}"
                )
            if observed.get("turn_seq") != seq_before:
                raise AssertionError(
                    f"手动同步违规递增了 heartbeat.turn_seq（违反 S-05）: {seq_before} -> {observed.get('turn_seq')}"
                )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.record(
                cid,
                title,
                "PASS",
                f"点击触发 TURN_SYNCED (clock {clock_before}->{observed['clock_ms']}), "
                f"turn_seq 严格保持 {seq_before}->{seq_after} 不变, bytes={payload_after.byte_len}, 严检 0 错",
                rtt_ms=elapsed_ms,
                metrics={
                    "seq_before": seq_before,
                    "seq_after": seq_after,
                    "clock_before": clock_before,
                    "clock_after": observed["clock_ms"],
                },
            )

        self._run_case("L-14", "右上角手动同步按钮刷新快照且不递增 turn_seq（S-05）", l14)

    # ------------------------------------------------------------------
    # P7: 全量 9 项写动作异步结算实证（L-15 ~ L-22）
    # ------------------------------------------------------------------
    def phase_writes(self) -> None:
        print("== 阶段 P7：全量写动作跨帧异步结算实证 (L-15 ~ L-22) ==")

        def l15(cid: str, title: str) -> None:
            r_opt = self.client.send_rpc("get_research_options", {})
            avail = (r_opt.data or {}).get("available_techs") or []
            if not avail:
                self.record(cid, title, "SKIP", "当前无可选科研项目")
                return
            curr = (r_opt.data or {}).get("current_research") or {}
            curr_type = curr.get("tech_type")
            # 优先选一个与当前研究不同的科技验证真切换，否则选第一个可用科技
            target = next((t for t in avail if t["tech_type"] != curr_type), avail[0])
            res = self.client.send_rpc("set_research_tech", {"tech": target["tech_type"]})
            self._assert_zero_strict_chunk_errors(res.payload)
            if not res.ok or not isinstance(res.data, dict):
                raise AssertionError(f"set_research_tech RPC 失败: {res}")
            if res.data.get("executed") is not True or res.data.get("timed_out") is True:
                raise AssertionError(f"SET_RESEARCH 结算未成功或超时: {res.data}")
            self.record(
                cid,
                title,
                "PASS",
                f"tech={target['tech_type']} ({target.get('name')}), settle_wait_ms={res.data.get('settle_wait_ms')}, "
                f"turns_left={res.data.get('turns_left')}, timed_out=false",
                rtt_ms=res.rtt_ms,
                metrics=res.data,
            )

        def l16(cid: str, title: str) -> None:
            ov = self.client.send_rpc("get_turn_overview", {}).data or {}
            cities = ov.get("our_cities") or []
            if not cities:
                raise AssertionError("无己方城市可执行 set_city_production")
            city_id = cities[0]["city_id"]
            # 尝试在首都设置生产（优先建筑纪念碑或单位勇士/侦察兵）
            candidates = [
                ("BUILDING", "BUILDING_MONUMENT"),
                ("UNIT", "UNIT_SCOUT"),
                ("UNIT", "UNIT_WARRIOR"),
                ("UNIT", "UNIT_WORKER"),
                ("BUILDING", "BUILDING_SHRINE"),
                ("BUILDING", "BUILDING_GRANARY"),
            ]
            # 结合 get_city_detail 可购买列表优先选一个当前时代肯定可造的项
            cd = self.client.send_rpc("get_city_detail", {"city_id": city_id, "include_purchasable": True}).data or {}
            for u in cd.get("purchasable_units") or []:
                candidates.insert(0, ("UNIT", u["unit_type"]))
            for b in cd.get("purchasable_buildings") or []:
                candidates.insert(0, ("BUILDING", b["building_type"]))

            last_res = None
            for cat, item in candidates:
                res = self.client.send_rpc(
                    "set_city_production",
                    {"city_id": city_id, "order_category": cat, "item": item, "clear_queue": True},
                )
                last_res = res
                if res.ok and isinstance(res.data, dict) and res.data.get("executed") is True:
                    self._assert_zero_strict_chunk_errors(res.payload)
                    if res.data.get("timed_out") is True:
                        raise AssertionError(f"SET_PRODUCTION 超时: {res.data}")
                    self.record(
                        cid,
                        title,
                        "PASS",
                        f"city={city_id}, {cat}:{item}, queue_len={res.data.get('order_queue_length')}, "
                        f"settle_wait_ms={res.data.get('settle_wait_ms')}, timed_out=false",
                        rtt_ms=res.rtt_ms,
                        metrics=res.data,
                    )
                    return
            raise AssertionError(f"全部候选生产项均未成功: last={last_res}")

        def l17(cid: str, title: str) -> None:
            ov = self.client.send_rpc("get_turn_overview", {}).data or {}
            cities = ov.get("our_cities") or []
            if not cities:
                raise AssertionError("无己方城市")
            city_id = cities[0]["city_id"]
            cd = self.client.send_rpc("get_city_detail", {"city_id": city_id, "include_purchasable": True}).data or {}
            b_cand = next((b for b in (cd.get("purchasable_buildings") or []) if b.get("can_afford_gold_now")), None)
            u_cand = next((u for u in (cd.get("purchasable_units") or []) if u.get("can_afford_gold_now")), None)
            if b_cand is not None:
                params = {
                    "city_id": city_id,
                    "item_category": "BUILDING",
                    "item": b_cand["building_type"],
                    "yield_type": "GOLD",
                }
                desc = f"BUILDING:{b_cand['building_type']}({b_cand['gold_cost']}G)"
            elif u_cand is not None:
                params = {
                    "city_id": city_id,
                    "item_category": "UNIT",
                    "item": u_cand["unit_type"],
                    "yield_type": "GOLD",
                }
                desc = f"UNIT:{u_cand['unit_type']}({u_cand['gold_cost']}G)"
            else:
                self.record(cid, title, "SKIP", "当前金币不足以购买任何建筑或单位（可通过 IGE 补金币后再跑）")
                return

            res = self.client.send_rpc("purchase_city_item", params)
            self._assert_zero_strict_chunk_errors(res.payload)
            if not res.ok or not isinstance(res.data, dict):
                raise AssertionError(f"purchase_city_item RPC 失败: {res}")
            if res.data.get("purchased") is not True or res.data.get("timed_out") is True:
                raise AssertionError(f"PURCHASE_ITEM 结算未达成或超时: {res.data}")
            self.record(
                cid,
                title,
                "PASS",
                f"city={city_id}, {desc}, gold_before={res.data.get('gold_before')}->{res.data.get('gold_after')}, "
                f"settle_wait_ms={res.data.get('settle_wait_ms')}, timed_out=false",
                rtt_ms=res.rtt_ms,
                metrics=res.data,
            )

        def l18(cid: str, title: str) -> None:
            ov = self.client.send_rpc("get_turn_overview", {}).data or {}
            cities = ov.get("our_cities") or []
            if not cities:
                raise AssertionError("无己方城市")
            city_id = cities[0]["city_id"]
            cd = self.client.send_rpc("get_city_detail", {"city_id": city_id, "include_purchasable": True}).data or {}
            plots = [p for p in (cd.get("purchasable_plots") or []) if p.get("can_afford_now")]
            if not plots:
                self.record(cid, title, "SKIP", "当前无足够金币购买城市地块（可通过 IGE 补金币后再跑）")
                return
            plots.sort(key=lambda p: p.get("gold_cost", 999999))
            target = plots[0]
            res = self.client.send_rpc(
                "purchase_city_plot",
                {"city_id": city_id, "target_x": target["x"], "target_y": target["y"]},
            )
            self._assert_zero_strict_chunk_errors(res.payload)
            if not res.ok or not isinstance(res.data, dict):
                raise AssertionError(f"purchase_city_plot RPC 失败: {res}")
            if res.data.get("purchased") is not True or res.data.get("timed_out") is True:
                raise AssertionError(f"BUY_PLOT 结算未达成或超时: {res.data}")
            self.record(
                cid,
                title,
                "PASS",
                f"city={city_id}, plot=({target['x']},{target['y']}), cost={target['gold_cost']}G, "
                f"settle_wait_ms={res.data.get('settle_wait_ms')}, timed_out=false",
                rtt_ms=res.rtt_ms,
                metrics=res.data,
            )

        def l19(cid: str, title: str) -> None:
            adopted_log: list[str] = []
            first_rtt = None
            last_data = None
            # 若存在可采纳政策/分支，循环采纳直至不再阻塞回合（上限 8 次防止死循环）
            for _ in range(8):
                po = self.client.send_rpc("get_policy_options", {}).data or {}
                if not po.get("can_adopt_now"):
                    break
                unlockable = po.get("unlockable_branches") or []
                adoptable = po.get("adoptable_policies") or []
                if adoptable:
                    cat, target = "POLICY", adoptable[0]["policy_type"]
                elif unlockable:
                    cat, target = "BRANCH", unlockable[0]["branch_type"]
                else:
                    break
                res = self.client.send_rpc("adopt_policy", {"target_category": cat, "target": target})
                self._assert_zero_strict_chunk_errors(res.payload)
                if not res.ok or not isinstance(res.data, dict) or res.data.get("adopted") is not True:
                    raise AssertionError(f"adopt_policy({cat}:{target}) 失败: {res}")
                if res.data.get("timed_out") is True:
                    raise AssertionError(f"ADOPT_POLICY 超时: {res.data}")
                if first_rtt is None:
                    first_rtt = res.rtt_ms
                last_data = res.data
                adopted_log.append(f"{cat}:{target}({res.data.get('settle_wait_ms')}ms)")

            if not adopted_log:
                self.record(cid, title, "SKIP", "当前文化未达政策阈值（可通过 IGE 补文化后再跑）")
                return
            self.record(
                cid,
                title,
                "PASS",
                f"共采纳 {len(adopted_log)} 项: {', '.join(adopted_log)}; "
                f"余文化={last_data.get('culture_after')}/{last_data.get('next_policy_cost_after')}",
                rtt_ms=first_rtt,
                metrics={"adopted": adopted_log, "last": last_data},
            )

        def l20(cid: str, title: str) -> None:
            ov = self.client.send_rpc("get_turn_overview", {}).data or {}
            units = ov.get("our_units") or []
            promoted_log: list[str] = []
            first_rtt = None
            last_data = None
            for u in units:
                uid = u["unit_id"]
                for _ in range(6):
                    pr = self.client.send_rpc("get_unit_promotions", {"unit_id": uid}).data or {}
                    if not pr.get("is_promotion_ready"):
                        break
                    avail = pr.get("available_promotions") or []
                    if not avail:
                        break
                    promo_type = avail[0]["promotion_type"]
                    res = self.client.send_rpc(
                        "promote_unit", {"unit_id": uid, "promotion": promo_type}
                    )
                    self._assert_zero_strict_chunk_errors(res.payload)
                    if not res.ok or not isinstance(res.data, dict) or res.data.get("promoted") is not True:
                        raise AssertionError(f"promote_unit({uid}, {promo_type}) 失败: {res}")
                    if res.data.get("timed_out") is True:
                        raise AssertionError(f"PROMOTE_UNIT 超时: {res.data}")
                    if first_rtt is None:
                        first_rtt = res.rtt_ms
                    last_data = res.data
                    promoted_log.append(
                        f"u{uid}:{promo_type}(Lv{res.data.get('level_before')}->{res.data.get('level_after')},"
                        f"{res.data.get('settle_wait_ms')}ms)"
                    )
            if not promoted_log:
                self.record(cid, title, "SKIP", "当前无待晋升单位（可通过 IGE 注入单位经验后再跑）")
                return
            self.record(
                cid,
                title,
                "PASS",
                f"共晋升 {len(promoted_log)} 次: {', '.join(promoted_log)}",
                rtt_ms=first_rtt,
                metrics={"promoted": promoted_log, "last": last_data},
            )

        def l21(cid: str, title: str) -> None:
            ov = self.client.send_rpc("get_turn_overview", {}).data or {}
            units = ov.get("our_units") or []
            chosen = None
            for u in units:
                if (u.get("moves_left") or 0) <= 0:
                    continue
                uctx = self.client.send_rpc("get_unit_context", {"unit_id": u["unit_id"], "radius": 3}).data or {}
                cands = uctx.get("candidate_actions") or []
                move = next((c for c in cands if c.get("action_type") == "MOVE_STEP"), None)
                if move:
                    chosen = (u["unit_id"], move)
                    break
                alt = next((c for c in cands if c.get("action_type") in ("FORTIFY", "SKIP_TURN")), None)
                if alt and chosen is None:
                    chosen = (u["unit_id"], alt)
            if chosen is None:
                self.record(cid, title, "SKIP", "当前无可行动单位执行 execute_unit_action")
                return
            uid, cand = chosen
            params: dict[str, Any] = {
                "unit_id": uid,
                "action_type": cand["action_type"],
            }
            if cand.get("target_x") is not None:
                params["target_x"] = cand["target_x"]
            if cand.get("target_y") is not None:
                params["target_y"] = cand["target_y"]
            res = self.client.send_rpc("execute_unit_action", params)
            self._assert_zero_strict_chunk_errors(res.payload)
            if not res.ok or not isinstance(res.data, dict):
                raise AssertionError(f"execute_unit_action RPC 失败: {res}")
            if res.data.get("executed") is not True or res.data.get("timed_out") is True:
                raise AssertionError(f"UNIT_ACTION 两段结算未达成或超时: {res.data}")
            ua = res.data.get("unit_after") or {}
            delta = res.data.get("delta_observation") or {}
            self.record(
                cid,
                title,
                "PASS",
                f"unit={uid}, {cand['action_type']}->({ua.get('x')},{ua.get('y')}), "
                f"settle_wait_ms={res.data.get('settle_wait_ms')}, "
                f"newly_revealed={delta.get('newly_revealed_tiles_count')}, timed_out=false",
                rtt_ms=res.rtt_ms,
                metrics=res.data,
            )

        def l22(cid: str, title: str) -> None:
            ov = self.client.send_rpc("get_turn_overview", {}).data or {}
            cities = ov.get("our_cities") or []
            if not cities:
                raise AssertionError("无己方城市")
            target_city_id = None
            target_info = None
            for c in cities:
                cd = self.client.send_rpc("get_city_detail", {"city_id": c["city_id"], "include_purchasable": False}).data or {}
                targets = cd.get("ranged_attack_targets") or []
                if targets:
                    target_city_id = c["city_id"]
                    target_info = targets[0]
                    break
            if target_city_id is None or target_info is None:
                # 若无城防射程内敌军，验证结构化门控拒返而非跳过整个接口校验
                city_id = cities[0]["city_id"]
                cx, cy = cities[0]["x"], cities[0]["y"]
                res = self.client.send_rpc(
                    "execute_city_attack",
                    {"city_id": city_id, "target_x": cx, "target_y": cy},
                )
                if res.ok:
                    raise AssertionError(f"对己方城格炮击应被拒绝: {res}")
                self.record(
                    cid,
                    title,
                    "PASS",
                    f"城防射程内无敌军；已实证 execute_city_attack 安全门控拒返 ('{res.error}')",
                    rtt_ms=res.rtt_ms,
                    metrics={"mode": "gate_reject", "error": res.error},
                )
                return

            res = self.client.send_rpc(
                "execute_city_attack",
                {
                    "city_id": target_city_id,
                    "target_x": target_info["x"],
                    "target_y": target_info["y"],
                    "allow_declare_war": False,
                },
            )
            self._assert_zero_strict_chunk_errors(res.payload)
            if not res.ok or not isinstance(res.data, dict):
                raise AssertionError(f"execute_city_attack RPC 失败: {res}")
            if res.data.get("executed") is not True or res.data.get("timed_out") is True:
                raise AssertionError(f"CITY_ATTACK 结算失败或超时: {res.data}")
            self.record(
                cid,
                title,
                "PASS",
                f"city={target_city_id} 炮击 ({target_info['x']},{target_info['y']}) {target_info.get('unit_type')}, "
                f"settle_wait_ms={res.data.get('settle_wait_ms')}, timed_out=false",
                rtt_ms=res.rtt_ms,
                metrics=res.data,
            )

        self._run_case("L-15", "set_research_tech 短异步结算（SET_RESEARCH）", l15)
        self._run_case("L-16", "set_city_production 短异步结算（SET_PRODUCTION）", l16)
        self._run_case("L-17", "purchase_city_item 短异步结算（PURCHASE_ITEM）", l17)
        self._run_case("L-18", "purchase_city_plot 短异步结算（BUY_PLOT）", l18)
        self._run_case("L-19", "adopt_policy 分支/政策短异步结算（ADOPT_POLICY）", l19)
        self._run_case("L-20", "promote_unit 单位晋升短异步结算（PROMOTE_UNIT）", l20)
        self._run_case("L-21", "execute_unit_action 两段式异步结算（UNIT_ACTION）", l21)
        self._run_case("L-22", "execute_city_attack 城防远程炮击结算（CITY_ATTACK）", l22)

    # ------------------------------------------------------------------
    # P8: end_turn 阻塞保真、AI 回合门控与跨回合自动推送（L-23 ~ L-25）
    # ------------------------------------------------------------------
    def phase_end_turn(self) -> None:
        print("== 阶段 P8：end_turn、AI 回合门控与 Turn N -> N+1 自动推送 (L-23 ~ L-25) ==")

        hb_start = self.client.read_heartbeat() or {}
        start_turn = hb_start.get("turn", 0)
        start_seq = hb_start.get("turn_seq", 1)
        ov_now = self.client.send_rpc("get_turn_overview", {}).data or {}
        sample_unit_id = (ov_now.get("our_units") or [{}])[0].get("unit_id", 0)

        def l23(cid: str, title: str) -> None:
            ets = self.client.send_rpc("get_end_turn_status", {}).data or {}
            blocked_verified = False
            if not ets.get("can_end_turn_now"):
                # 先实证 auto_skip_ready_units=false 时的 BLOCKED 信封保真（D-04）
                r_blk = self.client.send_rpc("end_turn", {"auto_skip_ready_units": False})
                if not r_blk.ok or not isinstance(r_blk.data, dict):
                    raise AssertionError(f"BLOCKED end_turn 应返回 ok=true 保真: {r_blk}")
                if r_blk.data.get("turn_ended") is not False or r_blk.data.get("status") != "BLOCKED":
                    raise AssertionError(f"预期 status=BLOCKED, turn_ended=false，实际: {r_blk.data}")
                blocked_verified = True

            # 反复解除剩余阻塞（兼容 L-17 买空队列导致的生产阻塞及 MISSION_SKIP 跨帧落地 SYNC-M3-05）
            submitted = None
            auto_resolved_blockers: list[str] = []
            for attempt in range(8):
                r_end = self.client.send_rpc("end_turn", {"auto_skip_ready_units": True})
                if not r_end.ok or not isinstance(r_end.data, dict):
                    raise AssertionError(f"end_turn 提交失败: {r_end}")
                if r_end.data.get("turn_ended") is True:
                    submitted = r_end
                    break
                binfo = r_end.data.get("blocking_info") or {}
                btype = str(binfo.get("blocking_type_name") or binfo.get("blocking_type") or "")
                if "UNITS" in btype:
                    auto_resolved_blockers.append(btype)
                    time.sleep(0.35)
                    continue
                if btype == "ENDTURN_BLOCKING_PRODUCTION" and binfo.get("blocking_city_id") is not None:
                    bcid = binfo["blocking_city_id"]
                    r_prod = self.client.send_rpc(
                        "set_city_production",
                        {"city_id": bcid, "order_category": "UNIT", "item": "UNIT_WARRIOR", "clear_queue": True},
                    )
                    if not r_prod.ok or not (r_prod.data or {}).get("executed"):
                        raise AssertionError(f"自动补排城市 {bcid} 生产失败: {r_prod}")
                    auto_resolved_blockers.append(f"PRODUCTION(city={bcid}->UNIT_WARRIOR)")
                    continue
                raise AssertionError(
                    f"end_turn 被硬阻塞拦截无法推进回合 (attempt={attempt + 1}): {r_end.data}"
                )

            if submitted is None:
                raise AssertionError("多次自动清理阻塞后仍未能提交下一回合")
            self.ctx["end_turn_submitted"] = True
            self.record(
                cid,
                title,
                "PASS",
                f"BLOCKED保真={'已验' if blocked_verified else '无初始阻塞'}, "
                f"自动解阻={auto_resolved_blockers or '无'}, "
                f"status={submitted.data.get('status')}, turn_ended=true (from Turn {start_turn})",
                rtt_ms=submitted.rtt_ms,
                metrics={
                    "blocked_verified": blocked_verified,
                    "auto_resolved_blockers": auto_resolved_blockers,
                    "data": submitted.data,
                },
            )

        def l24(cid: str, title: str) -> None:
            if not self.ctx.get("end_turn_submitted"):
                raise AssertionError("前置 end_turn 未成功提交，无法检验 AI 回合门控")
            # 零延迟立刻发射门控探测，确保命中 AI_TURN_LOCKED 窗口（先写后读）
            r_block_uctx = self.client.send_rpc("get_unit_context", {"unit_id": sample_unit_id, "radius": 2})
            r_block_tech = self.client.send_rpc("set_research_tech", {"tech": "TECH_POTTERY"})
            r_allow_ping = self.client.send_rpc("ping", {"echo": "ai_turn_whitelist"})
            r_allow_eco = self.client.send_rpc("get_empire_economy", {})

            if r_block_uctx.ok or "not active" not in (r_block_uctx.error or ""):
                raise AssertionError(f"AI 回合未拦截 get_unit_context: {r_block_uctx}")
            if r_block_tech.ok or "not active" not in (r_block_tech.error or ""):
                raise AssertionError(f"AI 回合未拦截 set_research_tech: {r_block_tech}")
            if not r_allow_ping.ok or r_allow_ping.data.get("pong") != "ai_turn_whitelist":
                raise AssertionError(f"AI 回合白名单 ping 失败: {r_allow_ping}")
            if not r_allow_eco.ok:
                raise AssertionError(f"AI 回合白名单 get_empire_economy 失败: {r_allow_eco}")
            self.record(
                cid,
                title,
                "PASS",
                f"拦截 get_unit_context & set_research_tech ('{r_block_uctx.error}'); "
                f"放行 ping (status={r_allow_ping.data.get('status')}) & get_empire_economy",
                rtt_ms=(r_block_uctx.rtt_ms + r_allow_ping.rtt_ms) / 2.0,
                metrics={
                    "blocked_uctx_ms": round(r_block_uctx.rtt_ms, 2),
                    "blocked_tech_ms": round(r_block_tech.rtt_ms, 2),
                    "allowed_ping_ms": round(r_allow_ping.rtt_ms, 2),
                    "allowed_eco_ms": round(r_allow_eco.rtt_ms, 2),
                    "ping_status": r_allow_ping.data.get("status"),
                },
            )

        def l25(cid: str, title: str) -> None:
            t0 = time.perf_counter()
            deadline = t0 + 60.0
            hb_next = None
            while time.perf_counter() < deadline:
                hb = self.client.read_heartbeat()
                if (
                    hb
                    and isinstance(hb.get("turn"), int)
                    and hb["turn"] > start_turn
                    and hb.get("is_turn_active") is True
                    and isinstance(hb.get("turn_seq"), int)
                    and hb["turn_seq"] > start_seq
                ):
                    hb_next = hb
                    break
                time.sleep(0.2)
            if hb_next is None:
                raise AssertionError(
                    f"60s 内未观测到 Turn {start_turn} -> {start_turn + 1} 切换，最新心跳={self.client.read_heartbeat()}"
                )
            ov_next, seq_next, payload_next = self.client.read_turn_overview_auto()
            self._assert_zero_strict_chunk_errors(payload_next)
            if seq_next != hb_next["turn_seq"] or seq_next != start_seq + 1:
                raise AssertionError(
                    f"新回合原子序号异常: start_seq={start_seq}, hb_seq={hb_next['turn_seq']}, auto_seq={seq_next}"
                )
            if not ov_next or ov_next.get("turn_number") != hb_next["turn"]:
                raise AssertionError(
                    f"turn_overview_auto 回合号未更新: expected={hb_next['turn']}, actual={ov_next and ov_next.get('turn_number')}"
                )
            wait_ms = (time.perf_counter() - t0) * 1000.0
            self.record(
                cid,
                title,
                "PASS",
                f"Turn {start_turn} -> Turn {hb_next['turn']}, turn_seq {start_seq} -> {seq_next}, "
                f"auto_bytes={payload_next.byte_len}, chunks={payload_next.chunk_count}, 严检 0 错",
                rtt_ms=wait_ms,
                metrics={
                    "start_turn": start_turn,
                    "next_turn": hb_next["turn"],
                    "start_seq": start_seq,
                    "next_seq": seq_next,
                    "auto_bytes": payload_next.byte_len,
                    "auto_chunks": payload_next.chunk_count,
                },
            )

        self._run_case("L-23", "end_turn 阻塞保真（D-04）与跨帧自动跳过提交下一回合", l23)
        self._run_case("L-24", "AI 回合门控矩阵实证（拦截写/选区接口、放行白名单只读接口）", l24)
        self._run_case("L-25", "Turn N -> Turn N+1 自动推送、屏障递增与分片严检", l25)

    # ------------------------------------------------------------------
    # P9: Logs/Lua.log 零错误审计（L-26）
    # ------------------------------------------------------------------
    def phase_log_audit(self) -> None:
        print("== 阶段 P9：Logs/Lua.log 全程零错误审计 (L-26) ==")

        def l26(cid: str, title: str) -> None:
            res = audit_lua_log(self.lua_log_path)
            if not res["exists"]:
                raise AssertionError(f"日志文件缺失: {self.lua_log_path}")
            if not res["ui_initialized"]:
                raise AssertionError("Logs/Lua.log 中未找到正式 5 层桥接启动日志 Civ5AgentBridgeUI initialized")
            if res["error_lines"]:
                sample = "; ".join(res["error_lines"][:5])
                raise AssertionError(f"Logs/Lua.log 发现 {len(res['error_lines'])} 条错误: {sample}")
            self.record(
                cid,
                title,
                "PASS",
                f"total_lines={res['total_lines']}, cab_logs={res['cab_log_lines']}, "
                f"ui_initialized=true, error_lines=0",
                metrics=res,
            )

        self._run_case("L-26", "Logs/Lua.log 正式启动确认与零语法/运行时/堆栈错误审计", l26)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="M1Sub4 WP4 正式部署态真机全链路验收驱动客户端"
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"ModUserData SQLite 数据库路径（默认: {DEFAULT_DB_PATH}）",
    )
    parser.add_argument(
        "--lua-log",
        type=Path,
        default=DEFAULT_LUA_LOG_PATH,
        help=f"Logs/Lua.log 路径（默认: {DEFAULT_LUA_LOG_PATH}）",
    )
    parser.add_argument(
        "--phase",
        default="all",
        choices=[
            "all",
            "preflight",
            "session",
            "large_payload",
            "readonly",
            "faults",
            "manual_sync",
            "writes",
            "end_turn",
            "log_audit",
        ],
        help="要运行的验收阶段（默认 all 运行全部阶段）",
    )
    parser.add_argument(
        "--manual-sync-cmd",
        default=None,
        help="L-14 执行前自动调用的外部命令（用于自动化点击右上角 BridgeSyncButton）",
    )
    parser.add_argument(
        "--manual-sync-wait",
        type=float,
        default=0.0,
        help="L-14 等待人工点击右上角同步按钮的秒数（未提供 --manual-sync-cmd 时使用）",
    )
    parser.add_argument(
        "--json-report",
        type=Path,
        default=None,
        help="将全部用例量化结果写入指定 JSON 文件路径",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    _configure_stdio()
    args = parse_args(argv)

    client = LiveSqliteBridgeClient(db_path=args.db)
    runner = Wp4LiveAcceptanceRunner(
        client=client,
        lua_log_path=args.lua_log,
        manual_sync_cmd=args.manual_sync_cmd,
        manual_sync_wait=args.manual_sync_wait,
    )

    phase_map = {
        "preflight": runner.phase_preflight,
        "session": runner.phase_session,
        "large_payload": runner.phase_large_payload,
        "readonly": runner.phase_readonly,
        "faults": runner.phase_faults,
        "manual_sync": runner.phase_manual_sync,
        "writes": runner.phase_writes,
        "end_turn": runner.phase_end_turn,
        "log_audit": runner.phase_log_audit,
    }

    ordered_all = [
        "preflight",
        "session",
        "large_payload",
        "readonly",
        "faults",
        "manual_sync",
        "writes",
        "end_turn",
        "log_audit",
    ]
    phases_to_run = ordered_all if args.phase == "all" else [args.phase]

    print(f"Civ5AgentBridge M1Sub4 WP4 真机验收客户端")
    print(f"  DB:      {args.db}")
    print(f"  Lua.log: {args.lua_log}")
    print(f"  Phases:  {', '.join(phases_to_run)}")

    for pname in phases_to_run:
        phase_map[pname]()

    passed = sum(1 for o in runner.outcomes if o.status == "PASS")
    failed = sum(1 for o in runner.outcomes if o.status == "FAIL")
    skipped = sum(1 for o in runner.outcomes if o.status == "SKIP")

    print("== 汇总 ==")
    print(f"  PASS={passed}, FAIL={failed}, SKIP={skipped}, TOTAL={len(runner.outcomes)}")

    if args.json_report is not None:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        report_obj = {
            "db": str(args.db),
            "lua_log": str(args.lua_log),
            "phases": phases_to_run,
            "summary": {
                "passed": passed,
                "failed": failed,
                "skipped": skipped,
                "total": len(runner.outcomes),
            },
            "outcomes": [
                {
                    "case_id": o.case_id,
                    "title": o.title,
                    "status": o.status,
                    "detail": o.detail,
                    "rtt_ms": o.rtt_ms,
                    "metrics": o.metrics,
                }
                for o in runner.outcomes
            ],
        }
        args.json_report.write_text(
            json.dumps(report_obj, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"  报告已写入: {args.json_report}")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

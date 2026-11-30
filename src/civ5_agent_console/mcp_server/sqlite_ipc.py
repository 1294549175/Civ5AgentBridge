"""Civ5 MCP Server SQLite IPC 异步/同步通信层（`civ5_agent_console.mcp_server.sqlite_ipc`）。

模块职责：
    实现面向《文明5》模块 1 `CAB_ExternalIO.lua` 协议的底层 SQLite `SimpleValues` 传输层：
    - `split_utf8_bytes_aligned`：与 Lua `WritePayload` 严格对称的 UTF-8 首字节边界对齐分片函数；
    - `PayloadAuditResult`：双通道（`bytes` 生产拼接 + `str` 逐片严检）载荷审计结果数据类；
    - `SyncSqliteTransport`：短连接防呆校验（D-01）、`BEGIN IMMEDIATE` 单事务原子会话切分、
      UTF-8 安全分片读写、瞬态 `SQLITE_BUSY` 有限退避重试与响应信封完整性校验；
    - `AsyncSqliteIpcClient`：基于 `_req_lock` 与 `asyncio.to_thread` 的异步协议客户端，
      提供 RPC 请求串行化（`send_request`/`ping`/`test_large_payload`）、错误码提取与异常分流（D-02）、
      `M2-R04` 信封保真以及无锁被动通道（心跳、跨回合推送序号监听与双通道审计）。

依赖边界与关联红线（M2-R01 / M2-R03 / M2-R04 / M2-R06）：
    - 仅允许依赖 Python 标准库与同包 `.config`（`McpServerConfig`）及 `.errors`
      （`BridgeConnectionError`、`BridgeTimeoutError`、`LuaRpcError`）；
    - 严禁导入 `mcp`、`pydantic`、`httpx`、`anyio` 或尚未实现的同级子模块；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`，所有日志统一走 `logging.getLogger(__name__)`；
    - 严禁在生产路径下隐式创建空数据库文件或空 `SimpleValues` 表（决策 D-01）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, TypeVar
import uuid

from .config import McpServerConfig
from .errors import BridgeConnectionError, BridgeTimeoutError, LuaRpcError

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_SIZE_BYTES = 3000
MIN_CHUNK_SIZE_BYTES = 4
CHUNKED_PREFIX = "__CHUNKED__:"
DEFAULT_BUSY_RETRIES = 20
DEFAULT_CONNECT_TIMEOUT_SEC = 10.0
DEFAULT_RPC_TIMEOUT_SEC = 12.0
DEFAULT_RPC_POLL_INTERVAL_SEC = 0.025
DEFAULT_TURN_WAIT_TIMEOUT_SEC = 60.0
DEFAULT_TURN_WAIT_POLL_INTERVAL_SEC = 0.15

_ERROR_CODE_PREFIX_RE = re.compile(r"^([A-Z][A-Z0-9_]{2,})\s*:")

_T = TypeVar("_T")


def split_utf8_bytes_aligned(raw: bytes, chunk_size: int = DEFAULT_CHUNK_SIZE_BYTES) -> list[bytes]:
    """按 UTF-8 首字节边界对齐切分字节流（与 Lua `CAB_ExternalIO.WritePayload` 严格对称）。

    为什么要这样做：
        外部读取方在严检模式（`text_factory=str`）下会逐片执行 UTF-8 解码。若在多字节 UTF-8
        字符（如 3 字节中文或 4 字节表情）中间切断，单片将包含残缺字节序列而触发解码异常。
        当右边界下一字节处于 UTF-8 续字节区间 `0x80..0xBF` 时，最多向前回退 3 步对齐至完整
        字符首字节之前；若遇极端非法续字节流导致无推进，则硬切兜底确保循环必然终止。

    参数：
        raw: 待切分的原始 UTF-8 字节流。
        chunk_size: 单分片最大字节数（默认 `3000`，内部钳制为 `>= 4`）。

    返回：
        切分后的字节片段列表（空输入返回 `[b""]`）。
    """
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


@dataclass(frozen=True, slots=True)
class PayloadAuditResult:
    """`SimpleValues` 双通道载荷读取与 UTF-8 分片边界严检结果。

    字段说明：
        key: 目标 `SimpleValues` 主键名。
        text: 生产通道（`text_factory=bytes`）拼接解码后的完整文本；键缺失时为 `None`。
        byte_len: 完整载荷的 UTF-8 字节长度。
        chunk_count: 分片总数（`0` 表示单槽位直存）。
        strict_chunks_checked: 严检通道（`text_factory=str`）实际逐片检查的槽位数量。
        strict_chunk_errors: 严检通道逐片解码收集到的错误描述元组（全绿时为 `()`）。
    """

    key: str
    text: str | None
    byte_len: int
    chunk_count: int
    strict_chunks_checked: int
    strict_chunk_errors: tuple[str, ...]


class SyncSqliteTransport:
    """面向《文明5》`SimpleValues` 表的同步短连接 SQLite IPC 传输器。

    为什么要这样做：
        1. 严守防呆红线（D-01）：使用 `mode=ro`/`mode=rw` URI（绝不使用 `rwc`），文件或
           `SimpleValues` 表缺失时立即抛出 `BridgeConnectionError`，绝不在 `ModUserData/` 下静默建空库；
        2. 严守短连接原则：每次操作独立打开并在 `finally` 中关闭连接，绝不跨线程复用连接句柄；
        3. 严守原子屏障与提交后再更新：会话切换与分片写入在单个 `BEGIN IMMEDIATE` 事务内完成，
           仅在 `COMMIT` 成功后更新实例内 `_session_id` 与 `_req_id`。
    """

    def __init__(
        self,
        db_path: Path | str,
        *,
        chunk_size_bytes: int = DEFAULT_CHUNK_SIZE_BYTES,
        busy_retries: int = DEFAULT_BUSY_RETRIES,
        connect_timeout_sec: float = DEFAULT_CONNECT_TIMEOUT_SEC,
    ) -> None:
        """初始化同步传输器配置与私有会话状态。

        参数：
            db_path: 目标 `Civ5AgentBridge-1.db` 文件路径。
            chunk_size_bytes: 分片字节阈值（自动钳制为 `>= 4`）。
            busy_retries: 瞬态 `SQLITE_BUSY` 最大重试次数（自动钳制为 `>= 0`）。
            connect_timeout_sec: 单次 `sqlite3.connect` 超时秒数（自动钳制为 `>= 0.01`）。
        """
        self._db_path: Path = Path(db_path)
        self._chunk_size_bytes: int = max(MIN_CHUNK_SIZE_BYTES, int(chunk_size_bytes))
        self._busy_retries: int = max(0, int(busy_retries))
        self._connect_timeout_sec: float = max(0.01, float(connect_timeout_sec))

        self._session_id: str = ""
        self._req_id: int = 0
        self._session_initialized: bool = False

    @property
    def db_path(self) -> Path:
        """返回目标 SQLite 数据库路径。"""
        return self._db_path

    @property
    def session_id(self) -> str:
        """返回当前已提交生效的会话 ID（未初始化前为空字符串）。"""
        return self._session_id

    @property
    def last_req_id(self) -> int:
        """返回当前会话最近一次成功提交的请求序号（未提交前为 `0`）。"""
        return self._req_id

    @property
    def chunk_size_bytes(self) -> int:
        """返回生效的单分片字节阈值。"""
        return self._chunk_size_bytes

    @property
    def busy_retries(self) -> int:
        """返回瞬态写锁重试上限。"""
        return self._busy_retries

    def _build_sqlite_uri(self, *, read_only: bool) -> str:
        """构造兼容 Windows 空格、撇号与中文路径的安全 SQLite URI（绝不使用 `rwc`）。"""
        mode = "ro" if read_only else "rw"
        return f"{self._db_path.resolve().as_uri()}?mode={mode}"

    @staticmethod
    def _is_transient_lock_error(exc: sqlite3.OperationalError) -> bool:
        """判断 `sqlite3.OperationalError` 是否为可重试的瞬态锁冲突。"""
        msg = str(exc).lower()
        return "locked" in msg or "busy" in msg

    @staticmethod
    def _decode_cell_bytes(val: Any, *, key: str, db_path: Path) -> str:
        """将 SQLite 单元格原始值解码为 UTF-8 字符串，损坏时抛出 `BridgeConnectionError`。"""
        if isinstance(val, (bytes, bytearray)):
            try:
                return bytes(val).decode("utf-8")
            except UnicodeDecodeError as exc:
                raise BridgeConnectionError(
                    f"SQLite 键 {key!r} 包含非法 UTF-8 字节序列：{exc}",
                    details={"key": key, "db_path": str(db_path), "error": str(exc)},
                ) from exc
        return str(val)

    def _connect(
        self,
        text_factory: type[bytes] | type[str] = bytes,
        *,
        read_only: bool = False,
    ) -> sqlite3.Connection:
        """打开防呆短连接并校验 `SimpleValues` 表可访问（D-01）。

        异常：
            BridgeConnectionError: DB 文件缺失、无法打开或缺少 `SimpleValues` 表时抛出。
            sqlite3.OperationalError: 遇瞬态 `locked`/`busy` 时原样上抛供 `_run_with_retry` 重试。
        """
        if not self._db_path.is_file():
            raise BridgeConnectionError(
                f"SQLite 桥接数据库文件不存在：{self._db_path}",
                details={"db_path": str(self._db_path)},
            )

        uri = self._build_sqlite_uri(read_only=read_only)
        try:
            conn = sqlite3.connect(
                uri,
                timeout=self._connect_timeout_sec,
                isolation_level=None,
                uri=True,
            )
        except sqlite3.OperationalError as exc:
            if self._is_transient_lock_error(exc):
                raise
            raise BridgeConnectionError(
                f"无法打开 SQLite 数据库 {self._db_path}：{exc}",
                details={"db_path": str(self._db_path), "error": str(exc)},
            ) from exc
        except sqlite3.Error as exc:
            raise BridgeConnectionError(
                f"打开 SQLite 数据库失败 {self._db_path}：{exc}",
                details={"db_path": str(self._db_path), "error": str(exc)},
            ) from exc

        conn.text_factory = text_factory
        try:
            conn.execute("SELECT 1 FROM SimpleValues LIMIT 1").fetchone()
        except sqlite3.OperationalError as exc:
            conn.close()
            if self._is_transient_lock_error(exc):
                raise
            raise BridgeConnectionError(
                f"SQLite 数据库缺少 SimpleValues 表或表不可访问：{exc}",
                details={"db_path": str(self._db_path), "error": str(exc)},
            ) from exc
        except sqlite3.Error as exc:
            conn.close()
            raise BridgeConnectionError(
                f"校验 SimpleValues 表失败：{exc}",
                details={"db_path": str(self._db_path), "error": str(exc)},
            ) from exc

        return conn

    def _run_with_retry(self, op: Callable[[], _T], *, operation: str) -> _T:
        """包裹有限指数退避重试以应对与游戏进程间的瞬态 `SQLITE_BUSY` 竞争。

        参数：
            op: 待执行的无参短连接操作闭包。
            operation: 用于日志与异常上下文的可读操作名。

        返回：
            `op()` 的返回值。

        异常：
            BridgeConnectionError: 锁重试耗尽或遇到不可恢复的 SQLite 错误时抛出。
        """
        for attempt in range(self._busy_retries + 1):
            try:
                return op()
            except sqlite3.OperationalError as exc:
                if self._is_transient_lock_error(exc):
                    if attempt < self._busy_retries:
                        delay = min(0.02 * (attempt + 1), 0.25)
                        logger.debug(
                            "SQLite busy during %s (attempt %d/%d), retrying in %.3fs",
                            operation,
                            attempt + 1,
                            self._busy_retries + 1,
                            delay,
                        )
                        time.sleep(delay)
                        continue
                    raise BridgeConnectionError(
                        f"SQLite 锁冲突重试耗尽（{operation}）：{exc}",
                        details={
                            "db_path": str(self._db_path),
                            "operation": operation,
                            "attempts": self._busy_retries + 1,
                            "error": str(exc),
                        },
                    ) from exc
                raise BridgeConnectionError(
                    f"SQLite 操作失败（{operation}）：{exc}",
                    details={
                        "db_path": str(self._db_path),
                        "operation": operation,
                        "error": str(exc),
                    },
                ) from exc
            except sqlite3.Error as exc:
                raise BridgeConnectionError(
                    f"SQLite 错误（{operation}）：{exc}",
                    details={
                        "db_path": str(self._db_path),
                        "operation": operation,
                        "error": str(exc),
                    },
                ) from exc

        raise BridgeConnectionError(
            f"SQLite 操作未完成（{operation}）",
            details={"db_path": str(self._db_path), "operation": operation},
        )

    def get_value_str(self, key: str) -> str | None:
        """以只读短连接（`text_factory=bytes`）安全读取单个 `SimpleValues` 键值。

        参数：
            key: `SimpleValues.Name` 键名。

        返回：
            解码后的 UTF-8 字符串；键不存在或值为 `NULL` 时返回 `None`。

        异常：
            BridgeConnectionError: DB 不可用、锁耗尽或 UTF-8 解码失败时抛出。
        """

        def _op() -> str | None:
            conn = self._connect(text_factory=bytes, read_only=True)
            try:
                row = conn.execute(
                    "SELECT Value FROM SimpleValues WHERE Name = ?",
                    (key,),
                ).fetchone()
                if row is None or row[0] is None:
                    return None
                return self._decode_cell_bytes(row[0], key=key, db_path=self._db_path)
            finally:
                conn.close()

        return self._run_with_retry(_op, operation=f"get_value_str({key})")

    def read_payload_bytes(self, key: str) -> tuple[str | None, int]:
        """生产通道读取载荷：自动识别 `<key>#chunk_count` 并以 `bytes` 模式无损拼片解码。

        为什么要这样做：
            若 `<key>#chunk_count` 为正整数 `N`，则逐片读取 `<key>#chunk_1..N` 原始字节拼接后统一
            UTF-8 解码，确保即使历史遗留分片边界落于多字节字符中间也能安全重组；但若任意分片
            缺失，必须立即抛出 `BridgeConnectionError` 而非返回残缺字符串。

        参数：
            key: 目标载荷主键名（如 `"rpc_response"` 或 `"turn_overview_auto"`）。

        返回：
            `(text, chunk_count)` 二元组；键不存在时返回 `(None, 0)`，单槽位直存返回 `(text, 0)`。

        异常：
            BridgeConnectionError: 缺失任意分片、UTF-8 解码失败或 DB 故障时抛出。
        """

        def _op() -> tuple[str | None, int]:
            conn = self._connect(text_factory=bytes, read_only=True)
            try:
                cnt_row = conn.execute(
                    "SELECT Value FROM SimpleValues WHERE Name = ?",
                    (f"{key}#chunk_count",),
                ).fetchone()

                chunk_count = 0
                if cnt_row is not None and cnt_row[0] is not None:
                    cnt_str = self._decode_cell_bytes(
                        cnt_row[0],
                        key=f"{key}#chunk_count",
                        db_path=self._db_path,
                    ).strip()
                    if cnt_str.isdigit():
                        parsed = int(cnt_str)
                        if parsed >= 1:
                            chunk_count = parsed

                if chunk_count > 0:
                    parts: list[bytes] = []
                    for idx in range(1, chunk_count + 1):
                        chunk_key = f"{key}#chunk_{idx}"
                        crow = conn.execute(
                            "SELECT Value FROM SimpleValues WHERE Name = ?",
                            (chunk_key,),
                        ).fetchone()
                        if crow is None or crow[0] is None:
                            raise BridgeConnectionError(
                                f"载荷 {key!r} 缺失分片 #{idx}/{chunk_count}",
                                details={
                                    "key": key,
                                    "missing_chunk": idx,
                                    "chunk_count": chunk_count,
                                    "db_path": str(self._db_path),
                                },
                            )
                        val = crow[0]
                        parts.append(
                            bytes(val)
                            if isinstance(val, (bytes, bytearray))
                            else str(val).encode("utf-8")
                        )
                    raw = b"".join(parts)
                    try:
                        return raw.decode("utf-8"), chunk_count
                    except UnicodeDecodeError as exc:
                        raise BridgeConnectionError(
                            f"载荷 {key!r} 拼接后 UTF-8 解码失败：{exc}",
                            details={
                                "key": key,
                                "chunk_count": chunk_count,
                                "db_path": str(self._db_path),
                                "error": str(exc),
                            },
                        ) from exc

                vrow = conn.execute(
                    "SELECT Value FROM SimpleValues WHERE Name = ?",
                    (key,),
                ).fetchone()
                if vrow is None or vrow[0] is None:
                    return None, 0
                text = self._decode_cell_bytes(vrow[0], key=key, db_path=self._db_path)
                return text, 0
            finally:
                conn.close()

        return self._run_with_retry(_op, operation=f"read_payload_bytes({key})")

    def read_payload_strict_audit(self, key: str) -> PayloadAuditResult:
        """双通道分片审计：先用 `bytes` 通道完整还原，再用 `str` 通道逐片严检 UTF-8 独立可解码性。

        参数：
            key: 目标载荷主键名。

        返回：
            `PayloadAuditResult` 审计结果对象。

        异常：
            BridgeConnectionError: 生产通道读取失败、缺片或 DB 不可用时抛出。
        """
        text, chunk_count = self.read_payload_bytes(key)
        if text is None:
            return PayloadAuditResult(
                key=key,
                text=None,
                byte_len=0,
                chunk_count=0,
                strict_chunks_checked=0,
                strict_chunk_errors=(),
            )

        keys_to_check = (
            [f"{key}#chunk_{i}" for i in range(1, chunk_count + 1)]
            if chunk_count > 0
            else [key]
        )

        def _strict_op() -> tuple[int, tuple[str, ...]]:
            conn = self._connect(text_factory=str, read_only=True)
            strict_checked = 0
            strict_errors: list[str] = []
            try:
                for ck in keys_to_check:
                    strict_checked += 1
                    try:
                        conn.execute(
                            "SELECT Value FROM SimpleValues WHERE Name = ?",
                            (ck,),
                        ).fetchone()
                    except sqlite3.OperationalError as exc:
                        if self._is_transient_lock_error(exc):
                            raise
                        strict_errors.append(f"{ck}: {type(exc).__name__}: {exc}")
                    except Exception as exc:
                        strict_errors.append(f"{ck}: {type(exc).__name__}: {exc}")
                return strict_checked, tuple(strict_errors)
            finally:
                conn.close()

        checked_count, errors_tuple = self._run_with_retry(
            _strict_op,
            operation=f"read_payload_strict_audit({key})",
        )
        return PayloadAuditResult(
            key=key,
            text=text,
            byte_len=len(text.encode("utf-8")),
            chunk_count=chunk_count,
            strict_chunks_checked=checked_count,
            strict_chunk_errors=errors_tuple,
        )

    def submit_rpc_request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        force_chunked: bool = False,
        reset_session: bool = False,
    ) -> tuple[int, str]:
        """在单个 `BEGIN IMMEDIATE` 事务内原子写入会话切换、分片载荷与发布屏障（M2-R03）。

        为什么要这样做：
            Lua 端 `CAB_ExternalIO.PollIncomingRequest` 在空闲帧轮询 `rpc_session_id` 与
            `rpc_request_req_id`。若分多事务写入，Lua 可能在中间状态读到新 `req_id` 但旧分片或
            残留 `rpc_response_req_id`。通过单个 `BEGIN IMMEDIATE` 事务并在最后一步写入
            `rpc_request_req_id`，且仅在 `COMMIT` 成功后才更新实例内存状态，彻底杜绝半包与
            事务回滚污染本地水位线。

        参数：
            method: IPC 方法名（如 `"ping"`、`"get_turn_overview"`）。
            params: 可选请求参数映射。
            force_chunked: 为 `True` 时强制走分片通道（即使未超 `chunk_size_bytes`）。
            reset_session: 为 `True` 时强制生成新 `rpc_session_id` 并从 `req_id=1` 起步。

        返回：
            `(req_id, session_id)` 二元组。

        异常：
            BridgeConnectionError: DB 不可用、锁重试耗尽或事务写入失败时抛出。
        """
        need_new_session = (not self._session_initialized) or reset_session
        new_sid = f"m2-{uuid.uuid4().hex[:8]}" if need_new_session else self._session_id
        new_req_id = 1 if need_new_session else self._req_id + 1

        envelope = {
            "req_id": new_req_id,
            "session_id": new_sid,
            "method": method,
            "params": dict(params or {}),
        }
        raw_bytes = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        def _op() -> None:
            conn = self._connect(text_factory=bytes, read_only=False)
            try:
                conn.execute("BEGIN IMMEDIATE")

                if need_new_session:
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        ("rpc_session_id", new_sid),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        ("rpc_response_req_id", "0"),
                    )
                else:
                    cur_resp = conn.execute(
                        "SELECT Value FROM SimpleValues WHERE Name = 'rpc_response_req_id'"
                    ).fetchone()
                    if cur_resp is not None and cur_resp[0] is not None:
                        cur_str = self._decode_cell_bytes(
                            cur_resp[0],
                            key="rpc_response_req_id",
                            db_path=self._db_path,
                        ).strip()
                        if cur_str == str(new_req_id):
                            conn.execute(
                                "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                                ("rpc_response_req_id", "0"),
                            )

                if force_chunked or len(raw_bytes) > self._chunk_size_bytes:
                    parts = split_utf8_bytes_aligned(raw_bytes, self._chunk_size_bytes)
                    for idx, part in enumerate(parts, start=1):
                        conn.execute(
                            "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, CAST(? AS TEXT))",
                            (f"rpc_request#chunk_{idx}", part),
                        )
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        ("rpc_request#chunk_count", str(len(parts))),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        ("rpc_request", f"{CHUNKED_PREFIX}{len(raw_bytes)}"),
                    )
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, CAST(? AS TEXT))",
                        ("rpc_request", raw_bytes),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                        ("rpc_request#chunk_count", "0"),
                    )

                # 最后一步写入原子发布屏障
                conn.execute(
                    "INSERT OR REPLACE INTO SimpleValues (Name, Value) VALUES (?, ?)",
                    ("rpc_request_req_id", str(new_req_id)),
                )
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        self._run_with_retry(_op, operation=f"submit_rpc_request({method})")

        # 仅在 COMMIT 成功后提交本地内存状态，防止失败回滚污染水位线
        self._session_id = new_sid
        self._req_id = new_req_id
        self._session_initialized = True
        return new_req_id, new_sid

    def poll_response_envelope(self, expected_req_id: int) -> dict[str, Any] | None:
        """轻量检查响应发布屏障；就绪时读取并校验 `rpc_response` JSON 对象信封。

        参数：
            expected_req_id: 当前正在等待的请求序号。

        返回：
            响应尚未就绪时返回 `None`；就绪且合法时返回反序列化后的 `dict` 信封。

        异常：
            BridgeConnectionError: 屏障已推进但响应载荷为空、分片缺失、JSON 损坏、
                非 `dict` 信封或 `req_id` 不匹配时抛出。
        """
        resp_req_raw = self.get_value_str("rpc_response_req_id")
        if resp_req_raw != str(expected_req_id):
            return None

        payload_text, _ = self.read_payload_bytes("rpc_response")
        if payload_text is None or not payload_text.strip():
            raise BridgeConnectionError(
                f"响应屏障已就绪（req_id={expected_req_id}），但 rpc_response 载荷为空",
                details={"expected_req_id": expected_req_id, "db_path": str(self._db_path)},
            )

        try:
            env = json.loads(payload_text)
        except json.JSONDecodeError as exc:
            raise BridgeConnectionError(
                f"rpc_response JSON 解析失败（req_id={expected_req_id}）：{exc}",
                details={
                    "expected_req_id": expected_req_id,
                    "db_path": str(self._db_path),
                    "error": str(exc),
                },
            ) from exc

        if not isinstance(env, dict):
            raise BridgeConnectionError(
                f"rpc_response 必须为 JSON 对象（dict），实际收到 {type(env).__name__}",
                details={"expected_req_id": expected_req_id, "db_path": str(self._db_path)},
            )

        if "req_id" in env:
            resp_req_id = env["req_id"]
            if isinstance(resp_req_id, bool) or resp_req_id != expected_req_id:
                raise BridgeConnectionError(
                    f"rpc_response.req_id 不匹配：期望 {expected_req_id}，实际 {resp_req_id!r}",
                    details={
                        "expected_req_id": expected_req_id,
                        "actual_req_id": resp_req_id,
                        "db_path": str(self._db_path),
                    },
                )

        return env

    def reset_session(self) -> None:
        """标记下次 `submit_rpc_request` 时在单事务内原子生成新会话并复位 `req_id=1`。"""
        self._session_initialized = False


def _extract_lua_error_code(env: Mapping[str, Any], err_msg: str) -> str:
    """按 D-02 三级优先级从 Lua RPC 失败信封中提取稳定错误码。

    优先级：
        1. `env.get("error_code")` 为非空字符串时直接采用；
        2. 匹配 `err_msg` 前导全大写错误码前缀（如 `AI_TURN_LOCKED:`、`INVALID_PARAMS:`）；
        3. 回退默认错误码 `"LUA_RPC_ERROR"`。
    """
    raw_code = env.get("error_code")
    if isinstance(raw_code, str) and raw_code.strip():
        return raw_code.strip()

    match = _ERROR_CODE_PREFIX_RE.match(err_msg.strip())
    if match is not None:
        return match.group(1)

    return "LUA_RPC_ERROR"


class AsyncSqliteIpcClient:
    """面向《文明5》SQLite `SimpleValues` 的异步协议客户端。

    为什么要这样做：
        1. 事件循环零阻塞：所有阻塞式 `sqlite3` I/O 均通过 `asyncio.to_thread` 卸载至线程池，
           轮询休眠一律使用 `await asyncio.sleep(...)`；
        2. 读写锁隔离（M2-R03）：仅 `send_request`（含 `ping` 与 `test_large_payload`）获取
           `self._req_lock` 串行占用单槽 `rpc_request`/`rpc_response`；被动监听通道
           （`read_heartbeat`、`get_turn_overview_auto_seq`、`read_turn_overview_auto`、
           `wait_for_turn_seq_advance`、`audit_payload`）严禁抢占 `_req_lock`，确保 AI 回合
           等待期间并发诊断零死锁；
        3. 信封保真与异常分流（D-02 / M2-R04）：`ok is True` 原样保真返回 `data`；`ok is False`
           按优先级提取错误码抛出 `LuaRpcError`；协议损坏抛出 `BridgeConnectionError`；轮询超时
           抛出 `BridgeTimeoutError`。
    """

    def __init__(
        self,
        db_path: Path | str,
        *,
        rpc_timeout_sec: float = DEFAULT_RPC_TIMEOUT_SEC,
        rpc_poll_interval_sec: float = DEFAULT_RPC_POLL_INTERVAL_SEC,
        chunk_size_bytes: int = DEFAULT_CHUNK_SIZE_BYTES,
        busy_retries: int = DEFAULT_BUSY_RETRIES,
        connect_timeout_sec: float = DEFAULT_CONNECT_TIMEOUT_SEC,
        transport: SyncSqliteTransport | None = None,
    ) -> None:
        """初始化异步 SQLite IPC 客户端。

        参数：
            db_path: 目标 `Civ5AgentBridge-1.db` 文件路径。
            rpc_timeout_sec: 默认单次 RPC 轮询超时秒数（钳制为 `>= 0.01`）。
            rpc_poll_interval_sec: 默认 RPC 响应轮询间隔秒数（钳制为 `>= 0.001`）。
            chunk_size_bytes: 构造默认传输器时的分片字节阈值。
            busy_retries: 构造默认传输器时的 `SQLITE_BUSY` 最大重试次数。
            connect_timeout_sec: 构造默认传输器时的单次连接超时秒数。
            transport: 可选外部注入的 `SyncSqliteTransport` 实例（便于测试与自定义装配）。
        """
        self._transport: SyncSqliteTransport = (
            transport
            if transport is not None
            else SyncSqliteTransport(
                db_path,
                chunk_size_bytes=chunk_size_bytes,
                busy_retries=busy_retries,
                connect_timeout_sec=connect_timeout_sec,
            )
        )
        self._rpc_timeout_sec: float = max(0.01, float(rpc_timeout_sec))
        self._poll_interval_sec: float = max(0.001, float(rpc_poll_interval_sec))
        self._req_lock: asyncio.Lock = asyncio.Lock()

    @classmethod
    def from_config(
        cls,
        config: McpServerConfig,
        *,
        db_path: Path | str | None = None,
    ) -> AsyncSqliteIpcClient:
        """从集中配置 `McpServerConfig` 装配 `AsyncSqliteIpcClient`。

        参数：
            config: 不可变 `McpServerConfig` 实例。
            db_path: 可选自定义数据库路径（供 `switch_to_live` 热切换覆盖）。

        返回：
            配置完成的 `AsyncSqliteIpcClient` 实例。
        """
        effective_db_path = Path(db_path) if db_path is not None else config.live_db_path
        return cls(
            effective_db_path,
            rpc_timeout_sec=config.rpc_timeout_sec,
            rpc_poll_interval_sec=config.rpc_poll_interval_sec,
            chunk_size_bytes=config.chunk_size_bytes,
            busy_retries=config.sqlite_busy_retries,
        )

    @property
    def db_path(self) -> Path:
        """返回目标 SQLite 数据库路径。"""
        return self._transport.db_path

    @property
    def transport(self) -> SyncSqliteTransport:
        """返回底层同步传输器实例。"""
        return self._transport

    @property
    def session_id(self) -> str:
        """返回当前已提交生效的 RPC 会话 ID。"""
        return self._transport.session_id

    @property
    def last_req_id(self) -> int:
        """返回当前会话最近一次成功提交的请求序号。"""
        return self._transport.last_req_id

    @property
    def rpc_timeout_sec(self) -> float:
        """返回默认单次 RPC 轮询超时秒数。"""
        return self._rpc_timeout_sec

    @property
    def rpc_poll_interval_sec(self) -> float:
        """返回默认 RPC 响应轮询间隔秒数。"""
        return self._poll_interval_sec

    def reset_session(self) -> None:
        """标记下次 `send_request` 时在单事务内原子生成新会话并复位 `req_id=1`。"""
        self._transport.reset_session()

    async def send_request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_sec: float | None = None,
        force_chunked: bool = False,
        reset_session: bool = False,
    ) -> Any:
        """独占 `_req_lock` 发送一条 RPC 请求并异步轮询响应信封。

        参数：
            method: 模块 1 IPC 方法名（如 `"ping"`、`"get_turn_overview"`）。
            params: 可选请求参数字典。
            timeout_sec: 可选单次调用超时覆盖（秒）；为 `None` 时使用客户端默认超时。
            force_chunked: 为 `True` 时强制分片发送请求载荷。
            reset_session: 为 `True` 时在发布事务内原子切换新会话并复位 `req_id=1`。

        返回：
            `ok is True` 时原样保真返回信封中的 `env.get("data")`（落实 `M2-R04`）。

        异常：
            LuaRpcError: Lua 端明确返回 `ok=false` 时抛出（按 D-02 提取 `code`）。
            BridgeConnectionError: DB 不可用、协议损坏、`ok` 非布尔或响应缺失时抛出。
            BridgeTimeoutError: 在规定超时时间内未等到匹配 `req_id` 响应时抛出。
        """
        effective_timeout = (
            max(0.01, float(timeout_sec))
            if timeout_sec is not None
            else self._rpc_timeout_sec
        )

        async with self._req_lock:
            req_id, session_id = await asyncio.to_thread(
                self._transport.submit_rpc_request,
                method,
                params,
                force_chunked=force_chunked,
                reset_session=reset_session,
            )

            deadline = time.monotonic() + effective_timeout
            while True:
                env = await asyncio.to_thread(
                    self._transport.poll_response_envelope,
                    req_id,
                )
                if env is not None:
                    ok_val = env.get("ok")
                    if ok_val is True:
                        return env.get("data")
                    if ok_val is False:
                        raw_err = env.get("error")
                        err_msg = (
                            raw_err.strip()
                            if isinstance(raw_err, str) and raw_err.strip()
                            else f"Lua RPC 调用失败（method={method}）"
                        )
                        code = _extract_lua_error_code(env, err_msg)
                        raise LuaRpcError(
                            err_msg,
                            code=code,
                            details={
                                "method": method,
                                "req_id": req_id,
                                "session_id": session_id,
                            },
                        )
                    raise BridgeConnectionError(
                        f"rpc_response.ok 字段必须为布尔值，实际收到 {ok_val!r}",
                        details={
                            "method": method,
                            "req_id": req_id,
                            "session_id": session_id,
                            "db_path": str(self.db_path),
                        },
                    )

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BridgeTimeoutError(
                        f"等待 Lua RPC 响应超时（method={method}, req_id={req_id}, timeout={effective_timeout:.2f}s）",
                        details={
                            "method": method,
                            "req_id": req_id,
                            "session_id": session_id,
                            "timeout_sec": effective_timeout,
                            "db_path": str(self.db_path),
                        },
                    )

                await asyncio.sleep(min(self._poll_interval_sec, remaining))

    async def read_heartbeat(self) -> dict[str, Any] | None:
        """无锁读取并解析 `bridge_heartbeat` 心跳 JSON 对象。

        返回：
            解析后的心跳 `dict`；键缺失或纯空白时返回 `None`。

        异常：
            BridgeConnectionError: JSON 解析失败、非 `dict` 对象或 DB 故障时抛出。
        """
        raw = await asyncio.to_thread(self._transport.get_value_str, "bridge_heartbeat")
        if raw is None or not raw.strip():
            return None

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise BridgeConnectionError(
                f"bridge_heartbeat JSON 解析失败：{exc}",
                details={"key": "bridge_heartbeat", "db_path": str(self.db_path), "error": str(exc)},
            ) from exc

        if not isinstance(parsed, dict):
            raise BridgeConnectionError(
                f"bridge_heartbeat 必须为 JSON 对象（dict），实际收到 {type(parsed).__name__}",
                details={"key": "bridge_heartbeat", "db_path": str(self.db_path)},
            )
        return parsed

    async def get_turn_overview_auto_seq(self) -> int:
        """无锁读取跨回合自动推送单调序号 `turn_overview_auto_seq`。

        返回：
            非负整数序号；键缺失或纯空白时返回 `0`。

        异常：
            BridgeConnectionError: 键值非合法非负整数或 DB 故障时抛出。
        """
        raw = await asyncio.to_thread(self._transport.get_value_str, "turn_overview_auto_seq")
        if raw is None or not raw.strip():
            return 0

        stripped = raw.strip()
        try:
            seq = int(stripped, 10)
        except ValueError as exc:
            raise BridgeConnectionError(
                f"turn_overview_auto_seq 必须为非负整数，实际收到 {raw!r}",
                details={"key": "turn_overview_auto_seq", "db_path": str(self.db_path), "value": raw},
            ) from exc

        if seq < 0:
            raise BridgeConnectionError(
                f"turn_overview_auto_seq 不能为负数，实际收到 {seq}",
                details={"key": "turn_overview_auto_seq", "db_path": str(self.db_path), "value": seq},
            )
        return seq

    async def read_turn_overview_auto(self) -> dict[str, Any] | None:
        """无锁读取并解析跨回合自动推送的 `turn_overview_auto`（自动拼片）。

        返回：
            解析后的快照 `dict`；键缺失或纯空白时返回 `None`。

        异常：
            BridgeConnectionError: 分片缺失、JSON 解析失败、非 `dict` 对象或 DB 故障时抛出。
        """
        text, _ = await asyncio.to_thread(
            self._transport.read_payload_bytes,
            "turn_overview_auto",
        )
        if text is None or not text.strip():
            return None

        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BridgeConnectionError(
                f"turn_overview_auto JSON 解析失败：{exc}",
                details={"key": "turn_overview_auto", "db_path": str(self.db_path), "error": str(exc)},
            ) from exc

        if not isinstance(parsed, dict):
            raise BridgeConnectionError(
                f"turn_overview_auto 必须为 JSON 对象（dict），实际收到 {type(parsed).__name__}",
                details={"key": "turn_overview_auto", "db_path": str(self.db_path)},
            )
        return parsed

    async def wait_for_turn_seq_advance(
        self,
        after_seq: int,
        *,
        timeout_sec: float = DEFAULT_TURN_WAIT_TIMEOUT_SEC,
        poll_interval_sec: float = DEFAULT_TURN_WAIT_POLL_INTERVAL_SEC,
    ) -> tuple[int, dict[str, Any]]:
        """无锁等待 `turn_overview_auto_seq > after_seq` 并读取最新回合态势快照。

        为什么要这样做：
            在 AI 回合结算期间，上层可能同时通过 `read_heartbeat` / `get_turn_overview` 查询状态，
            因此本方法严禁获取 `self._req_lock`，避免跨回合等待与并发诊断发生死锁。

        参数：
            after_seq: 基准序号，仅当观测到严格大于该值的序号时才触发读取并返回。
            timeout_sec: 最大等待超时秒数（默认 `60.0`，钳制为 `>= 0.01`）。
            poll_interval_sec: 序号轮询间隔秒数（默认 `0.15`，钳制为 `>= 0.001`）。

        返回：
            `(new_seq, overview_dict)` 二元组。

        异常：
            BridgeConnectionError: 序号已推进但 `turn_overview_auto` 缺失/损坏时抛出。
            BridgeTimeoutError: 等待超时时抛出。
        """
        effective_timeout = max(0.01, float(timeout_sec))
        effective_poll = max(0.001, float(poll_interval_sec))
        deadline = time.monotonic() + effective_timeout

        while True:
            current_seq = await self.get_turn_overview_auto_seq()
            if current_seq > after_seq:
                overview = await self.read_turn_overview_auto()
                if overview is None:
                    raise BridgeConnectionError(
                        f"turn_overview_auto_seq 已推进至 {current_seq}，但 turn_overview_auto 载荷缺失",
                        details={
                            "after_seq": after_seq,
                            "current_seq": current_seq,
                            "db_path": str(self.db_path),
                        },
                    )
                return current_seq, overview

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BridgeTimeoutError(
                    f"等待跨回合自动推送超时（after_seq={after_seq}, current_seq={current_seq}, timeout={effective_timeout:.2f}s）",
                    details={
                        "after_seq": after_seq,
                        "current_seq": current_seq,
                        "timeout_sec": effective_timeout,
                        "db_path": str(self.db_path),
                    },
                )

            await asyncio.sleep(min(effective_poll, remaining))

    async def audit_payload(self, key: str = "rpc_response") -> PayloadAuditResult:
        """无锁执行 `SimpleValues` 载荷双通道（`bytes` + `str`）UTF-8 分片严检审计。"""
        return await asyncio.to_thread(self._transport.read_payload_strict_audit, key)

    async def ping(
        self,
        echo: str = "ping",
        *,
        timeout_sec: float | None = None,
    ) -> dict[str, Any]:
        """发送 `ping` 验活请求并校验返回 `dict` 载荷。"""
        data = await self.send_request(
            "ping",
            {"echo": echo},
            timeout_sec=timeout_sec,
        )
        if not isinstance(data, dict):
            raise BridgeConnectionError(
                f"ping 响应 data 必须为 dict，实际收到 {type(data).__name__}",
                details={"method": "ping", "db_path": str(self.db_path)},
            )
        return data

    async def test_large_payload(
        self,
        target_bytes: int = 36000,
        *,
        use_chunk: bool = True,
        payload: str | None = None,
        force_chunked: bool | None = None,
        timeout_sec: float | None = None,
    ) -> dict[str, Any]:
        """发送 `test_large_payload` 分片诊断请求（供 `diag-chunk` CLI 与集成测试使用）。"""
        params: dict[str, Any] = {
            "target_bytes": int(target_bytes),
            "use_chunk": bool(use_chunk),
        }
        if payload is not None:
            params["payload"] = payload

        data = await self.send_request(
            "test_large_payload",
            params,
            timeout_sec=timeout_sec,
            force_chunked=bool(force_chunked) if force_chunked is not None else False,
        )
        if not isinstance(data, dict):
            raise BridgeConnectionError(
                f"test_large_payload 响应 data 必须为 dict，实际收到 {type(data).__name__}",
                details={"method": "test_large_payload", "db_path": str(self.db_path)},
            )
        return data


__all__: list[str] = [
    "AsyncSqliteIpcClient",
    "PayloadAuditResult",
    "SyncSqliteTransport",
    "split_utf8_bytes_aligned",
]

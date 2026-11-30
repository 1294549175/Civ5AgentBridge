"""M2S2（SQLite IPC 异步通信层与模拟双进程验证）自动化测试套件。

模块职责：
    - WP1：校验 `split_utf8_bytes_aligned`、`PayloadAuditResult`、`SyncSqliteTransport`
      （防呆连接 D-01、Windows 特殊路径 URI、单事务原子会话切换、`bytes`/`str` 双通道读取与严检、
      `SQLITE_BUSY` 有限退避重试、响应信封完整性校验）及 `sqlite_ipc.py` 静态 AST 红线；
    - WP2：校验 `AsyncSqliteIpcClient`（`from_config` 装配、`_req_lock` 并发串行、
      无锁被动通道隔离、D-02 错误码三级提取与协议损坏分流、M2-R04 信封保真透传、
      `BridgeTimeoutError` 超时及 `ping`/`test_large_payload`/`audit_payload`）。
"""

from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from civ5_agent_console.mcp_server.config import McpServerConfig
from civ5_agent_console.mcp_server.errors import (
    BridgeConnectionError,
    BridgeTimeoutError,
    LuaRpcError,
)
from civ5_agent_console.mcp_server.sqlite_ipc import (
    AsyncSqliteIpcClient,
    PayloadAuditResult,
    SyncSqliteTransport,
    split_utf8_bytes_aligned,
)

_M2_TESTS_DIR = str(Path(__file__).resolve().parent)
if _M2_TESTS_DIR not in sys.path:
    sys.path.insert(0, _M2_TESTS_DIR)

from simulated_lua_worker import (  # noqa: E402
    AI_TURN_READONLY_WHITELIST,
    ALL_20_IPC_METHODS,
    SimulatedLuaWorkerProcess,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
MCP_SERVER_DIR = SRC_ROOT / "mcp_server"
SQLITE_IPC_FILE = MCP_SERVER_DIR / "sqlite_ipc.py"

FORBIDDEN_IMPORT_ROOTS = frozenset({"mcp", "pydantic", "httpx", "anyio"})
FORBIDDEN_MCP_SUBMODULES = frozenset(
    {
        "snapshot_store",
        "mock_sandbox",
        "normalizer",
        "safety_guard",
        "runtime",
        "server",
        "cli",
        "__main__",
    }
)
ALLOWED_ABS_MCP_IMPORTS = frozenset(
    {
        "civ5_agent_console.mcp_server.config",
        "civ5_agent_console.mcp_server.errors",
    }
)


def _create_bridge_db(db_path: Path) -> Path:
    """在指定路径创建含 `SimpleValues` 表的测试用 SQLite 数据库。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS SimpleValues(Name TEXT Primary Key, Value VARIANT)"
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _is_allowed_sqlite_ipc_import(module_name: str, *, is_relative: bool = False) -> bool:
    if is_relative:
        return module_name in {"config", "errors"}
    root = module_name.split(".")[0]
    if root in FORBIDDEN_IMPORT_ROOTS:
        return False
    parts = [part for part in module_name.split(".") if part]
    if parts and parts[0] == "civ5_agent_console" and len(parts) >= 3 and parts[1] == "mcp_server":
        if parts[2] in FORBIDDEN_MCP_SUBMODULES:
            return False
    elif parts and parts[0] in FORBIDDEN_MCP_SUBMODULES:
        return False
    if root in sys.stdlib_module_names:
        return True
    return module_name in ALLOWED_ABS_MCP_IMPORTS


# ==============================================================================
# 1. C-01：静态 AST 审计与导出隔离
# ==============================================================================


def test_sqlite_ipc_ast_no_print_no_stdout_and_import_boundary() -> None:
    """C-01：静态 AST 审计 `sqlite_ipc.py` 零 `print()`、零 `sys.stdout` 且严守单向依赖白名单。"""
    assert SQLITE_IPC_FILE.is_file()
    tree = ast.parse(SQLITE_IPC_FILE.read_text(encoding="utf-8"), filename=str(SQLITE_IPC_FILE))

    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            violations.append(f"line {node.lineno}: print()")
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
            and node.attr == "stdout"
        ):
            violations.append(f"line {node.lineno}: sys.stdout")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if not _is_allowed_sqlite_ipc_import(alias.name):
                    violations.append(f"line {node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            if node.level > 0:
                if node.level != 1 or not _is_allowed_sqlite_ipc_import(mod_name, is_relative=True):
                    violations.append(f"line {node.lineno}: relative import {mod_name!r}")
            elif not _is_allowed_sqlite_ipc_import(mod_name):
                violations.append(f"line {node.lineno}: from {mod_name} import ...")

    assert not violations, f"sqlite_ipc.py AST 违规：{violations}"


def test_mcp_server_init_does_not_preload_sqlite_ipc() -> None:
    """C-01 / D-04：导入 `civ5_agent_console.mcp_server` 绝不隐式加载 `sqlite_ipc`。"""
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, civ5_agent_console.mcp_server; "
                "assert not hasattr(civ5_agent_console.mcp_server, 'SyncSqliteTransport'); "
                "assert not hasattr(civ5_agent_console.mcp_server, 'AsyncSqliteIpcClient'); "
                "assert 'civ5_agent_console.mcp_server.sqlite_ipc' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, f"mcp_server/__init__.py 隐式加载了 sqlite_ipc: {probe.stderr}"


# ==============================================================================
# 2. C-02：UTF-8 首字节边界对齐分片函数
# ==============================================================================


def test_split_utf8_bytes_aligned_empty_and_ascii() -> None:
    """验证空输入与纯 ASCII 切分行为。"""
    assert split_utf8_bytes_aligned(b"", chunk_size=3000) == [b""]

    raw_ascii = b"abcdefghij"
    parts = split_utf8_bytes_aligned(raw_ascii, chunk_size=4)
    assert parts == [b"abcd", b"efgh", b"ij"]
    assert b"".join(parts) == raw_ascii


def test_split_utf8_bytes_aligned_multibyte_boundaries_and_36kb_roundtrip() -> None:
    """C-02：验证 3 字节繁/简中文、4 字节表情与 36KB+ 混合载荷切分后每片均可独立 UTF-8 解码。"""
    # 4B 边界测试：chunk_size=4 切 3B 中文+4B 表情，绝不切断字符
    sample_4b = ("繁體中文测试🎯🛡️⚔️" * 25).encode("utf-8")
    parts_small = split_utf8_bytes_aligned(sample_4b, chunk_size=5)
    assert all(len(p) <= 5 for p in parts_small)
    assert all(len(p) > 0 for p in parts_small)
    for part in parts_small:
        part.decode("utf-8")  # 每片必须独立合法
    assert b"".join(parts_small) == sample_4b

    # 36KB+ 混合大载荷（模拟 test_large_payload 默认 36000 字节）
    unit_text = "秦始皇嬴政-長安守軍-🛡️⚔️🔥-Turn45-"
    big_text = (unit_text * 900)  # > 36KB
    raw_big = big_text.encode("utf-8")
    assert len(raw_big) > 36000

    parts_3000 = split_utf8_bytes_aligned(raw_big, chunk_size=3000)
    assert len(parts_3000) >= 12
    for part in parts_3000:
        assert 1 <= len(part) <= 3000
        part.decode("utf-8")
    assert b"".join(parts_3000).decode("utf-8") == big_text


def test_split_utf8_bytes_aligned_clamps_min_chunk_and_malformed_guard() -> None:
    """验证 `chunk_size < 4` 自动钳制为 4，且极端全续字节流不会死循环。"""
    text_4b = "🎯🔥".encode("utf-8")  # 8 bytes (two 4-byte code points)
    parts = split_utf8_bytes_aligned(text_4b, chunk_size=1)
    assert [p.decode("utf-8") for p in parts] == ["🎯", "🔥"]

    # 极端非法全续字节流（0x80 * 10）：触发回退后仍保证每片推进且不死循环
    malformed = b"\x80" * 10
    malformed_parts = split_utf8_bytes_aligned(malformed, chunk_size=4)
    assert all(1 <= len(p) <= 4 for p in malformed_parts)
    assert b"".join(malformed_parts) == malformed


# ==============================================================================
# 3. C-03 / D-01：生产防呆连接与 Windows 特殊路径兼容性
# ==============================================================================


def test_foolproof_missing_db_and_missing_table_raise_without_creating_file(tmp_path: Path) -> None:
    """D-01：DB 文件不存在或缺 `SimpleValues` 表时立即抛 `BridgeConnectionError`，严禁隐式建库。"""
    missing_db = tmp_path / "nonexistent" / "Civ5AgentBridge-1.db"
    transport = SyncSqliteTransport(missing_db)

    with pytest.raises(BridgeConnectionError) as exc_missing:
        transport.get_value_str("bridge_heartbeat")
    assert exc_missing.value.code == "BRIDGE_UNAVAILABLE"
    assert not missing_db.exists()
    assert not missing_db.parent.exists()

    with pytest.raises(BridgeConnectionError):
        transport.submit_rpc_request("ping", {"echo": "hi"})
    assert not missing_db.exists()

    # 空 SQLite 文件（无 SimpleValues 表）同样立即报错且不自动建表
    empty_db = tmp_path / "empty.db"
    conn = sqlite3.connect(str(empty_db))
    conn.execute("CREATE TABLE OtherTable(Id INTEGER)")
    conn.commit()
    conn.close()

    transport_empty = SyncSqliteTransport(empty_db)
    with pytest.raises(BridgeConnectionError, match="SimpleValues"):
        transport_empty.read_payload_bytes("rpc_response")

    # 确认未被隐式建出 SimpleValues 表
    check_conn = sqlite3.connect(str(empty_db))
    try:
        tables = check_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        assert tables == [("OtherTable",)]
    finally:
        check_conn.close()


def test_windows_special_path_spaces_apostrophe_and_chinese(tmp_path: Path) -> None:
    """验证含空格、撇号与中文的 Windows 路径经 `as_uri()` 构造 SQLite URI 读写正常。"""
    special_dir = tmp_path / "Sid Meier's 文明5 测试 #1"
    db_path = _create_bridge_db(special_dir / "Civ5AgentBridge-1.db")

    transport = SyncSqliteTransport(db_path)
    req_id, sid = transport.submit_rpc_request("ping", {"echo": "你好"})
    assert req_id == 1
    assert sid.startswith("m2-")
    assert transport.get_value_str("rpc_request_req_id") == "1"


# ==============================================================================
# 4. 双通道读取、缺片拦截与严检审计
# ==============================================================================


def test_read_payload_bytes_and_strict_audit(tmp_path: Path) -> None:
    """验证单槽位、分片重组、缺片报错、坏 UTF-8 报错与双通道严检审计。"""
    db_path = _create_bridge_db(tmp_path / "bridge.db")
    transport = SyncSqliteTransport(db_path, chunk_size_bytes=16)

    # 键缺失
    assert transport.get_value_str("missing_key") is None
    assert transport.read_payload_bytes("missing_key") == (None, 0)
    empty_audit = transport.read_payload_strict_audit("missing_key")
    assert empty_audit == PayloadAuditResult(
        key="missing_key",
        text=None,
        byte_len=0,
        chunk_count=0,
        strict_chunks_checked=0,
        strict_chunk_errors=(),
    )

    # 单槽位直存
    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT INTO SimpleValues VALUES ('single_k', 'hello-世界')")
    conn.commit()
    conn.close()
    assert transport.read_payload_bytes("single_k") == ("hello-世界", 0)
    single_audit = transport.read_payload_strict_audit("single_k")
    assert single_audit.text == "hello-世界"
    assert single_audit.chunk_count == 0
    assert single_audit.strict_chunks_checked == 1
    assert single_audit.strict_chunk_errors == ()

    # 对齐分片写入与双通道审计
    big_str = "简体繁体🎯" * 20
    parts = split_utf8_bytes_aligned(big_str.encode("utf-8"), chunk_size=16)
    conn = sqlite3.connect(str(db_path))
    for i, part in enumerate(parts, start=1):
        conn.execute(
            "INSERT OR REPLACE INTO SimpleValues VALUES (?, CAST(? AS TEXT))",
            (f"big_k#chunk_{i}", part),
        )
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('big_k#chunk_count', ?)", (str(len(parts)),))
    conn.commit()
    conn.close()

    audit_ok = transport.read_payload_strict_audit("big_k")
    assert audit_ok.text == big_str
    assert audit_ok.chunk_count == len(parts)
    assert audit_ok.strict_chunks_checked == len(parts)
    assert audit_ok.strict_chunk_errors == ()

    # 故意切断多字节字符写入分片：bytes 通道可还原，但 strict 通道必须报告逐片解码失败
    split_char_bytes = "中".encode("utf-8")  # 3 bytes
    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('bad_split#chunk_1', CAST(? AS TEXT))", (split_char_bytes[:2],))
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('bad_split#chunk_2', CAST(? AS TEXT))", (split_char_bytes[2:],))
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('bad_split#chunk_count', '2')")
    conn.commit()
    conn.close()

    audit_bad_split = transport.read_payload_strict_audit("bad_split")
    assert audit_bad_split.text == "中"
    assert audit_bad_split.strict_chunks_checked == 2
    assert len(audit_bad_split.strict_chunk_errors) == 2

    # 缺片立即抛 BridgeConnectionError
    conn = sqlite3.connect(str(db_path))
    conn.execute("DELETE FROM SimpleValues WHERE Name = 'big_k#chunk_2'")
    conn.commit()
    conn.close()
    with pytest.raises(BridgeConnectionError, match="缺失分片"):
        transport.read_payload_bytes("big_k")

    # 整体非法 UTF-8 字节流抛 BridgeConnectionError
    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('corrupt_k', CAST(? AS TEXT))", (b"\xff\xfe",))
    conn.commit()
    conn.close()
    with pytest.raises(BridgeConnectionError, match="UTF-8"):
        transport.read_payload_bytes("corrupt_k")


# ==============================================================================
# 5. C-04：单事务原子会话切换、分片出站与回滚隔离
# ==============================================================================


def test_submit_rpc_request_atomic_session_chunking_and_reset(tmp_path: Path) -> None:
    """C-04：验证首次发包原子切会话、清理旧响应屏障、单调递增、分片写入与会话重置。"""
    db_path = _create_bridge_db(tmp_path / "bridge.db")
    # 预先写入陈旧的 rpc_response_req_id="1"，验证首包提交会将其清为 "0"
    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT INTO SimpleValues VALUES ('rpc_response_req_id', '1')")
    conn.commit()
    conn.close()

    transport = SyncSqliteTransport(db_path, chunk_size_bytes=128)

    # 第 1 次发包：自动初始化会话，req_id=1，且清旧 rpc_response_req_id="0"
    req1, sid1 = transport.submit_rpc_request("ping", {"echo": "ok"})
    assert req1 == 1
    assert sid1.startswith("m2-")
    assert transport.session_id == sid1
    assert transport.last_req_id == 1
    assert transport.get_value_str("rpc_session_id") == sid1
    assert transport.get_value_str("rpc_request_req_id") == "1"
    assert transport.get_value_str("rpc_response_req_id") == "0"
    assert transport.get_value_str("rpc_request#chunk_count") == "0"

    req_env1 = json.loads(transport.get_value_str("rpc_request") or "")
    assert req_env1 == {
        "req_id": 1,
        "session_id": sid1,
        "method": "ping",
        "params": {"echo": "ok"},
    }

    # 第 2 次发包（大载荷自动分片）：同会话 req_id=2，且若库中残留 rpc_response_req_id="2" 会被清理
    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response_req_id', '2')")
    conn.commit()
    conn.close()

    req2, sid2 = transport.submit_rpc_request(
        "test_large_payload",
        {"payload": "長安測試🎯" * 20},
    )
    assert req2 == 2
    assert sid2 == sid1
    assert transport.get_value_str("rpc_response_req_id") == "0"
    assert (transport.get_value_str("rpc_request") or "").startswith("__CHUNKED__:")

    req_audit = transport.read_payload_strict_audit("rpc_request")
    assert req_audit.chunk_count > 1
    assert req_audit.strict_chunk_errors == ()
    assert json.loads(req_audit.text or "")["req_id"] == 2

    # 第 3 次发包（force_chunked=True）：短载荷强制分片
    req3, sid3 = transport.submit_rpc_request("ping", {"echo": "x"}, force_chunked=True)
    assert req3 == 3
    assert sid3 == sid1
    assert int(transport.get_value_str("rpc_request#chunk_count") or "0") >= 1

    # reset_session() + 下次发包切换新会话并归位 req_id=1
    transport.reset_session()
    req4, sid4 = transport.submit_rpc_request("ping", {"echo": "new"})
    assert req4 == 1
    assert sid4 != sid1

    # reset_session=True 直接强制切新会话
    req5, sid5 = transport.submit_rpc_request("ping", reset_session=True)
    assert req5 == 1
    assert sid5 != sid4


def test_submit_rpc_request_rollback_does_not_mutate_memory_state(tmp_path: Path) -> None:
    """验证事务因写锁耗尽回滚时，实例内 `session_id` 与 `last_req_id` 保持提交前原状。"""
    db_path = _create_bridge_db(tmp_path / "bridge.db")
    transport = SyncSqliteTransport(db_path, busy_retries=1, connect_timeout_sec=0.03)

    req1, sid1 = transport.submit_rpc_request("ping")
    assert (req1, sid1) == (1, transport.session_id)

    locker = sqlite3.connect(str(db_path), timeout=0.05, isolation_level=None)
    locker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(BridgeConnectionError, match="锁冲突重试耗尽"):
            transport.submit_rpc_request("get_turn_overview", reset_session=True)
    finally:
        locker.execute("ROLLBACK")
        locker.close()

    # 内存水位线与会话标识绝不能被失败调用污染
    assert transport.session_id == sid1
    assert transport.last_req_id == 1
    assert transport.get_value_str("rpc_request_req_id") == "1"


# ==============================================================================
# 6. C-05 / D-02：响应信封轮询与协议损坏拦截
# ==============================================================================


def test_poll_response_envelope_ready_pending_and_corruption_cases(tmp_path: Path) -> None:
    """验证屏障未就绪返回 `None`，合法单槽/分片信封正常解析，损坏/错配均抛 `BridgeConnectionError`。"""
    db_path = _create_bridge_db(tmp_path / "bridge.db")
    transport = SyncSqliteTransport(db_path)

    # 屏障未就绪
    assert transport.poll_response_envelope(1) is None

    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response_req_id', '1')")
    conn.execute(
        "INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response', ?)",
        (json.dumps({"req_id": 1, "ok": True, "data": {"pong": True}}),),
    )
    conn.commit()
    conn.close()

    env = transport.poll_response_envelope(1)
    assert env == {"req_id": 1, "ok": True, "data": {"pong": True}}

    # 分片响应信封
    big_resp = json.dumps({"req_id": 2, "ok": True, "data": {"blob": "繁體🎯" * 40}})
    parts = split_utf8_bytes_aligned(big_resp.encode("utf-8"), chunk_size=32)
    conn = sqlite3.connect(str(db_path))
    for i, part in enumerate(parts, start=1):
        conn.execute(
            "INSERT OR REPLACE INTO SimpleValues VALUES (?, CAST(? AS TEXT))",
            (f"rpc_response#chunk_{i}", part),
        )
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response#chunk_count', ?)", (str(len(parts)),))
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response_req_id', '2')")
    conn.commit()
    conn.close()
    assert transport.poll_response_envelope(2) == json.loads(big_resp)

    # 各种协议损坏用例（先切回单槽）
    bad_cases = [
        "",
        "   ",
        "{not-json",
        "[1, 2, 3]",
        json.dumps({"req_id": 99, "ok": True, "data": {}}),
        json.dumps({"req_id": True, "ok": True, "data": {}}),
    ]
    for bad_payload in bad_cases:
        conn = sqlite3.connect(str(db_path))
        conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response#chunk_count', '0')")
        conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response_req_id', '1')")
        conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response', ?)", (bad_payload,))
        conn.commit()
        conn.close()

        with pytest.raises(BridgeConnectionError):
            transport.poll_response_envelope(1)


# ==============================================================================
# 7. C-03：真实并发写锁（SQLITE_BUSY）退避重试自愈与耗尽报错
# ==============================================================================


def test_sqlite_busy_retry_recovers_when_lock_released(tmp_path: Path) -> None:
    """C-03：后台线程短暂持有 `BEGIN IMMEDIATE` 写锁时，退避重试应在锁释放后自愈成功。"""
    db_path = _create_bridge_db(tmp_path / "busy_recover.db")
    lock_acquired = threading.Event()

    def _hold_write_lock() -> None:
        conn = sqlite3.connect(str(db_path), timeout=0.05, isolation_level=None)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT OR REPLACE INTO SimpleValues VALUES ('lock_probe', 'from_holder')"
            )
            lock_acquired.set()
            time.sleep(0.12)
            conn.execute("COMMIT")
        finally:
            conn.close()

    holder = threading.Thread(target=_hold_write_lock, daemon=True)
    holder.start()
    assert lock_acquired.wait(timeout=2.0)

    transport = SyncSqliteTransport(db_path, busy_retries=10, connect_timeout_sec=0.03)
    req_id, _ = transport.submit_rpc_request("ping", {"echo": "after_busy"})
    holder.join(timeout=2.0)

    assert req_id == 1
    assert transport.get_value_str("lock_probe") == "from_holder"
    assert transport.get_value_str("rpc_request_req_id") == "1"


# ==============================================================================
# 8. WP2：`AsyncSqliteIpcClient` 装配、D-02 异常分流、M2-R04 保真与并发锁隔离
# ==============================================================================


def _write_rpc_response(
    db_path: Path,
    req_id: int,
    envelope: dict[str, object],
    *,
    chunk_size: int = 0,
) -> None:
    """测试辅助：向 `SimpleValues` 写入单槽或分片 `rpc_response` 并推进屏障 `rpc_response_req_id`。"""
    raw = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    try:
        if chunk_size > 0 and len(raw) > chunk_size:
            parts = split_utf8_bytes_aligned(raw, chunk_size=chunk_size)
            for idx, part in enumerate(parts, start=1):
                conn.execute(
                    "INSERT OR REPLACE INTO SimpleValues VALUES (?, CAST(? AS TEXT))",
                    (f"rpc_response#chunk_{idx}", part),
                )
            conn.execute(
                "INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response#chunk_count', ?)",
                (str(len(parts)),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response', ?)",
                (f"__CHUNKED__:{len(raw)}",),
            )
        else:
            conn.execute(
                "INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response#chunk_count', '0')"
            )
            conn.execute(
                "INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response', CAST(? AS TEXT))",
                (raw,),
            )
        conn.execute(
            "INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response_req_id', ?)",
            (str(req_id),),
        )
        conn.commit()
    finally:
        conn.close()


def _start_responder_thread(
    db_path: Path,
    handler: object,
    *,
    poll_interval: float = 0.005,
) -> tuple[threading.Event, threading.Thread, list[tuple[int, str, dict[str, object]]]]:
    """测试辅助：启动后台响应线程，按 `(req_id, session_id, method, params)` 生成响应信封。"""
    stop_event = threading.Event()
    observed: list[tuple[int, str, dict[str, object]]] = []
    reader = SyncSqliteTransport(db_path)

    def _loop() -> None:
        last_seen_sid = ""
        last_seen_req = 0
        while not stop_event.is_set():
            try:
                # 单次只读连接原子读取 session_id 与 req_id，避免跨连接 TOCTOU 竞态
                conn = reader._connect(text_factory=bytes, read_only=True)
                try:
                    rows = conn.execute(
                        "SELECT Name, Value FROM SimpleValues WHERE Name IN ('rpc_session_id', 'rpc_request_req_id')"
                    ).fetchall()
                finally:
                    conn.close()
                kv = {
                    (k.decode("utf-8") if isinstance(k, (bytes, bytearray)) else str(k)): (
                        v.decode("utf-8") if isinstance(v, (bytes, bytearray)) else str(v)
                    )
                    for k, v in rows
                    if v is not None
                }
                sid = kv.get("rpc_session_id", "")
                req_raw = kv.get("rpc_request_req_id")
                if sid and req_raw and req_raw.isdigit():
                    req_id = int(req_raw)
                    if sid != last_seen_sid:
                        last_seen_sid = sid
                        last_seen_req = 0
                    if req_id > last_seen_req:
                        payload_text, _ = reader.read_payload_bytes("rpc_request")
                        if payload_text:
                            req_obj = json.loads(payload_text)
                            method = str(req_obj.get("method", ""))
                            params = dict(req_obj.get("params") or {})
                            observed.append((req_id, method, params))
                            envelope = handler(req_id, sid, method, params)  # type: ignore[operator]
                            if envelope is not None:
                                _write_rpc_response(db_path, req_id, envelope)
                            last_seen_req = req_id
            except (BridgeConnectionError, sqlite3.OperationalError):
                pass
            time.sleep(poll_interval)

    thread = threading.Thread(target=_loop, daemon=True)
    thread.start()
    return stop_event, thread, observed


def test_async_client_from_config_and_db_path_override(tmp_path: Path) -> None:
    """验证 `AsyncSqliteIpcClient.from_config` 正确继承配置参数并支持自定义 `db_path` 覆盖。"""
    default_db = tmp_path / "default_live.db"
    override_db = tmp_path / "override_live.db"
    cfg = McpServerConfig.from_env_and_args(
        cli_overrides={
            "live_db_path": default_db,
            "rpc_timeout_sec": 7.5,
            "rpc_poll_interval_sec": 0.015,
            "chunk_size_bytes": 512,
            "sqlite_busy_retries": 9,
        },
        env={},
    )

    client_default = AsyncSqliteIpcClient.from_config(cfg)
    assert client_default.db_path == default_db
    assert client_default.rpc_timeout_sec == 7.5
    assert client_default.rpc_poll_interval_sec == 0.015
    assert client_default.transport.chunk_size_bytes == 512
    assert client_default.transport.busy_retries == 9

    client_override = AsyncSqliteIpcClient.from_config(cfg, db_path=override_db)
    assert client_override.db_path == override_db
    assert client_override.rpc_timeout_sec == 7.5


async def test_send_request_envelope_fidelity_and_error_classification(tmp_path: Path) -> None:
    """D-02 / M2-R04：验证 `ok=True` 保真透传、`ok=False` 三级错误码提取与 `ok` 非布尔报错。"""
    db_path = _create_bridge_db(tmp_path / "ipc_fidelity.db")
    client = AsyncSqliteIpcClient(db_path, rpc_timeout_sec=1.5, rpc_poll_interval_sec=0.005)

    def _handler(
        req_id: int,
        _sid: str,
        method: str,
        _params: dict[str, object],
    ) -> dict[str, object]:
        if method == "end_turn_blocked":
            return {
                "req_id": req_id,
                "ok": True,
                "data": {
                    "status": "BLOCKED",
                    "timed_out": True,
                    "auto_skipped_unit_ids": [101, 102],
                },
            }
        if method == "no_data":
            return {"req_id": req_id, "ok": True}
        if method == "err_explicit_code":
            return {
                "req_id": req_id,
                "ok": False,
                "error_code": "EXPLICIT_CODE",
                "error": "IGNORED_PREFIX: 显式 error_code 优先",
            }
        if method == "err_prefix_locked":
            return {
                "req_id": req_id,
                "ok": False,
                "error": "AI_TURN_LOCKED: 非玩家活动回合禁止调用该方法",
            }
        if method == "err_prefix_invalid":
            return {
                "req_id": req_id,
                "ok": False,
                "error": "INVALID_PARAMS: unit_id 缺失",
            }
        if method == "err_fallback":
            return {
                "req_id": req_id,
                "ok": False,
                "error": "AB: 前缀过短应回退默认码",
            }
        if method == "bad_ok_type":
            return {"req_id": req_id, "ok": "true", "data": {}}
        return {"req_id": req_id, "ok": True, "data": {"ok": 1}}

    stop_event, thread, _ = _start_responder_thread(db_path, _handler)
    try:
        # 1. M2-R04：ok=True 原样保真返回业务态（BLOCKED / timed_out=True）
        blocked = await client.send_request("end_turn_blocked")
        assert blocked == {
            "status": "BLOCKED",
            "timed_out": True,
            "auto_skipped_unit_ids": [101, 102],
        }
        assert await client.send_request("no_data") is None

        # 2. D-02：error_code > 前导全大写前缀 > 默认 LUA_RPC_ERROR
        with pytest.raises(LuaRpcError) as exc1:
            await client.send_request("err_explicit_code")
        assert exc1.value.code == "EXPLICIT_CODE"
        assert exc1.value.details["method"] == "err_explicit_code"
        assert exc1.value.details["req_id"] == client.last_req_id
        assert exc1.value.details["session_id"] == client.session_id

        with pytest.raises(LuaRpcError) as exc2:
            await client.send_request("err_prefix_locked")
        assert exc2.value.code == "AI_TURN_LOCKED"

        with pytest.raises(LuaRpcError) as exc3:
            await client.send_request("err_prefix_invalid")
        assert exc3.value.code == "INVALID_PARAMS"

        with pytest.raises(LuaRpcError) as exc4:
            await client.send_request("err_fallback")
        assert exc4.value.code == "LUA_RPC_ERROR"

        # 3. ok 非严格布尔值必须抛 BridgeConnectionError（而非 LuaRpcError）
        with pytest.raises(BridgeConnectionError, match="布尔值"):
            await client.send_request("bad_ok_type")
    finally:
        stop_event.set()
        thread.join(timeout=2.0)


async def test_send_request_timeout_raises_bridge_timeout_error(tmp_path: Path) -> None:
    """验证无响应时在 `timeout_sec` 后抛出 `BridgeTimeoutError` 并携带完整上下文。"""
    db_path = _create_bridge_db(tmp_path / "timeout.db")
    client = AsyncSqliteIpcClient(db_path, rpc_timeout_sec=0.06, rpc_poll_interval_sec=0.01)

    with pytest.raises(BridgeTimeoutError) as exc_info:
        await client.send_request("ping", {"echo": "nobody_home"})

    err = exc_info.value
    assert err.code == "RPC_TIMEOUT"
    assert err.details["method"] == "ping"
    assert err.details["req_id"] == 1
    assert err.details["session_id"] == client.session_id
    assert err.details["db_path"] == str(db_path)


async def test_concurrent_send_request_serialized_by_req_lock(tmp_path: Path) -> None:
    """C-06：12 个并发 `send_request` 经 `_req_lock` 严格串行排队，零交叉踩踏。"""
    db_path = _create_bridge_db(tmp_path / "concurrent_rpc.db")
    client = AsyncSqliteIpcClient(db_path, rpc_timeout_sec=3.0, rpc_poll_interval_sec=0.005)

    def _handler(
        req_id: int,
        _sid: str,
        method: str,
        params: dict[str, object],
    ) -> dict[str, object]:
        return {
            "req_id": req_id,
            "ok": True,
            "data": {"req_id": req_id, "method": method, "idx": params["idx"]},
        }

    stop_event, thread, observed = _start_responder_thread(db_path, _handler, poll_interval=0.003)
    try:
        tasks = [
            client.send_request("echo_idx", {"idx": idx})
            for idx in range(12)
        ]
        results = await asyncio.gather(*tasks)

        assert [item["idx"] for item in results] == list(range(12))
        assert sorted(item["req_id"] for item in results) == list(range(1, 13))
        assert [row[0] for row in observed] == list(range(1, 13))
    finally:
        stop_event.set()
        thread.join(timeout=2.0)


async def test_passive_channels_never_blocked_by_in_flight_send_request(tmp_path: Path) -> None:
    """C-06：验证 `send_request` 持有 `_req_lock` 等待慢响应期间，被动读取与审计并发零死锁。"""
    db_path = _create_bridge_db(tmp_path / "lock_isolation.db")
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT OR REPLACE INTO SimpleValues VALUES ('bridge_heartbeat', ?)",
        (json.dumps({"turn": 45, "active_player": 0, "is_turn_active": False, "status": "AI_TURN_LOCKED"}),),
    )
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('turn_overview_auto_seq', '5')")
    conn.execute(
        "INSERT OR REPLACE INTO SimpleValues VALUES ('turn_overview_auto', ?)",
        (json.dumps({"turn_number": 45, "player_civ": "China"}),),
    )
    conn.commit()
    conn.close()

    client = AsyncSqliteIpcClient(db_path, rpc_timeout_sec=2.0, rpc_poll_interval_sec=0.01)

    def _slow_handler(
        req_id: int,
        _sid: str,
        method: str,
        _params: dict[str, object],
    ) -> dict[str, object]:
        time.sleep(0.28)
        return {"req_id": req_id, "ok": True, "data": {"method": method, "done": True}}

    stop_event, thread, _ = _start_responder_thread(db_path, _slow_handler, poll_interval=0.005)
    try:
        in_flight = asyncio.create_task(client.send_request("slow_op"))
        await asyncio.sleep(0.03)
        assert not in_flight.done()

        # 另一任务在稍后推进 turn_overview_auto_seq
        async def _advance_turn() -> None:
            await asyncio.sleep(0.05)
            wconn = sqlite3.connect(str(db_path), timeout=5.0)
            try:
                wconn.execute(
                    "INSERT OR REPLACE INTO SimpleValues VALUES ('turn_overview_auto', ?)",
                    (json.dumps({"turn_number": 46, "player_civ": "China"}),),
                )
                wconn.execute(
                    "INSERT OR REPLACE INTO SimpleValues VALUES ('turn_overview_auto_seq', '6')"
                )
                wconn.commit()
            finally:
                wconn.close()

        advancer = asyncio.create_task(_advance_turn())
        hb, seq, overview_cur, wait_res, audit = await asyncio.gather(
            client.read_heartbeat(),
            client.get_turn_overview_auto_seq(),
            client.read_turn_overview_auto(),
            client.wait_for_turn_seq_advance(5, timeout_sec=1.0, poll_interval_sec=0.01),
            client.audit_payload("turn_overview_auto"),
        )
        await advancer

        # 所有被动操作必须在慢 RPC 完成前即已返回
        assert not in_flight.done()
        assert hb is not None and hb["turn"] == 45
        assert seq == 5
        assert overview_cur is not None and overview_cur["turn_number"] in (45, 46)
        assert wait_res == (6, {"turn_number": 46, "player_civ": "China"})
        assert audit.strict_chunk_errors == ()

        assert await in_flight == {"method": "slow_op", "done": True}
    finally:
        stop_event.set()
        thread.join(timeout=2.0)


async def test_passive_channels_boundaries_and_corruption_errors(tmp_path: Path) -> None:
    """验证被动通道（心跳、seq、自动推送快照、跨回合等待）缺失、分片与损坏边界。"""
    db_path = _create_bridge_db(tmp_path / "passive_bounds.db")
    client = AsyncSqliteIpcClient(db_path, rpc_timeout_sec=1.0, rpc_poll_interval_sec=0.01)

    # 全部缺失时的默认返回
    assert await client.read_heartbeat() is None
    assert await client.get_turn_overview_auto_seq() == 0
    assert await client.read_turn_overview_auto() is None

    # wait_for_turn_seq_advance 超时
    with pytest.raises(BridgeTimeoutError):
        await client.wait_for_turn_seq_advance(0, timeout_sec=0.04, poll_interval_sec=0.01)

    # 非法心跳 JSON / 非 dict
    for bad_hb in ("{broken", "[1,2]"):
        conn = sqlite3.connect(str(db_path))
        conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('bridge_heartbeat', ?)", (bad_hb,))
        conn.commit()
        conn.close()
        with pytest.raises(BridgeConnectionError):
            await client.read_heartbeat()

    # 非法 seq（负数或非数字）
    for bad_seq in ("-1", "abc"):
        conn = sqlite3.connect(str(db_path))
        conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('turn_overview_auto_seq', ?)", (bad_seq,))
        conn.commit()
        conn.close()
        with pytest.raises(BridgeConnectionError):
            await client.get_turn_overview_auto_seq()

    # seq 已推进但 turn_overview_auto 缺失
    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('turn_overview_auto_seq', '2')")
    conn.commit()
    conn.close()
    with pytest.raises(BridgeConnectionError, match="载荷缺失"):
        await client.wait_for_turn_seq_advance(1, timeout_sec=0.2, poll_interval_sec=0.01)

    # 分片 turn_overview_auto 正常重组与损坏拦截
    big_overview = json.dumps({"turn_number": 47, "note": "繁體🎯" * 30}, ensure_ascii=False)
    parts = split_utf8_bytes_aligned(big_overview.encode("utf-8"), chunk_size=24)
    conn = sqlite3.connect(str(db_path))
    for idx, part in enumerate(parts, start=1):
        conn.execute(
            "INSERT OR REPLACE INTO SimpleValues VALUES (?, CAST(? AS TEXT))",
            (f"turn_overview_auto#chunk_{idx}", part),
        )
    conn.execute(
        "INSERT OR REPLACE INTO SimpleValues VALUES ('turn_overview_auto#chunk_count', ?)",
        (str(len(parts)),),
    )
    conn.commit()
    conn.close()
    assert await client.read_turn_overview_auto() == json.loads(big_overview)

    # 损坏的 turn_overview_auto（非 dict）
    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('turn_overview_auto#chunk_count', '0')")
    conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('turn_overview_auto', '[1,2,3]')")
    conn.commit()
    conn.close()
    with pytest.raises(BridgeConnectionError):
        await client.read_turn_overview_auto()


async def test_ping_test_large_payload_and_audit_payload(tmp_path: Path) -> None:
    """验证 `ping`、`test_large_payload` 与 `audit_payload` 便捷方法及非 dict 防护。"""
    db_path = _create_bridge_db(tmp_path / "convenience.db")
    client = AsyncSqliteIpcClient(
        db_path,
        rpc_timeout_sec=1.5,
        rpc_poll_interval_sec=0.005,
        chunk_size_bytes=256,
    )

    def _handler(
        req_id: int,
        _sid: str,
        method: str,
        params: dict[str, object],
    ) -> dict[str, object]:
        if method == "ping":
            if params.get("echo") == "bad_type":
                return {"req_id": req_id, "ok": True, "data": ["not-a-dict"]}
            return {"req_id": req_id, "ok": True, "data": {"pong": True, "echo": params.get("echo")}}
        if method == "test_large_payload":
            blob = "繁體中文測試🛡️🎯" * 30
            return {
                "req_id": req_id,
                "ok": True,
                "data": {
                    "target_bytes": params.get("target_bytes"),
                    "use_chunk": params.get("use_chunk"),
                    "payload_blob": blob,
                },
            }
        return {"req_id": req_id, "ok": True, "data": {}}

    # 对 test_large_payload 响应端模拟分片写回，测试 audit_payload 严检
    stop_event = threading.Event()
    reader = SyncSqliteTransport(db_path)

    def _loop() -> None:
        last_req = 0
        while not stop_event.is_set():
            try:
                req_raw = reader.get_value_str("rpc_request_req_id")
                if req_raw and req_raw.isdigit():
                    req_id = int(req_raw)
                    if req_id > last_req:
                        payload_text, _ = reader.read_payload_bytes("rpc_request")
                        if payload_text:
                            req_obj = json.loads(payload_text)
                            method = str(req_obj.get("method", ""))
                            params = dict(req_obj.get("params") or {})
                            env = _handler(req_id, "", method, params)
                            _write_rpc_response(
                                db_path,
                                req_id,
                                env,
                                chunk_size=128 if method == "test_large_payload" else 0,
                            )
                            last_req = req_id
            except BridgeConnectionError:
                pass
            time.sleep(0.005)

    thread = threading.Thread(target=_loop, daemon=True)
    thread.start()
    try:
        pong = await client.ping("hello_m2s2")
        assert pong == {"pong": True, "echo": "hello_m2s2"}

        with pytest.raises(BridgeConnectionError, match="必须为 dict"):
            await client.ping("bad_type")

        large_res = await client.test_large_payload(
            target_bytes=1024,
            use_chunk=True,
            payload="秦始皇嬴政🎯" * 20,
            force_chunked=True,
        )
        assert large_res["target_bytes"] == 1024
        assert large_res["use_chunk"] is True

        audit = await client.audit_payload("rpc_response")
        assert audit.chunk_count > 1
        assert audit.strict_chunks_checked == audit.chunk_count
        assert audit.strict_chunk_errors == ()
    finally:
        stop_event.set()
        thread.join(timeout=2.0)


# ==============================================================================
# 9. WP3：全协议模拟 Lua 子进程（`simulated_lua_worker.py`）双进程集成验真
# ==============================================================================


def _sample_params_for_method(method: str) -> dict[str, object]:
    """为 20 项 IPC 方法提供最小合法测试参数。"""
    if method == "ping":
        return {"echo": "all_20"}
    if method == "test_large_payload":
        return {"target_bytes": 128, "use_chunk": False, "payload": "ok"}
    if method == "get_city_detail":
        return {"city_id": 1}
    if method == "get_unit_context":
        return {"unit_id": 101}
    if method == "execute_unit_action":
        return {"unit_id": 101, "action_type": "MOVE", "target_x": 15, "target_y": 18}
    if method == "execute_city_attack":
        return {"city_id": 1, "target_x": 14, "target_y": 17}
    if method in ("purchase_city_item", "set_city_production"):
        return {"city_id": 1, "item_type": "UNIT_WARRIOR"}
    if method == "purchase_city_plot":
        return {"city_id": 1, "plot_x": 12, "plot_y": 15}
    if method == "set_research_tech":
        return {"tech": "TECH_WRITING"}
    if method == "adopt_policy":
        return {"target": "POLICY_LIBERTY"}
    if method == "get_unit_promotions":
        return {"unit_id": 101}
    if method == "promote_unit":
        return {"unit_id": 101, "promotion": "PROMOTION_SHOCK_1"}
    if method == "end_turn":
        return {"auto_skip_ready_units": False}
    return {}


async def test_dual_process_large_payload_36kb_multibyte_bidirectional_strict_audit(
    tmp_path: Path,
) -> None:
    """C-02：双进程 36KB+ 繁/简中文与 4B 表情双向分片，双通道严检零 UTF-8 错误。"""
    db_path = tmp_path / "dual_large.db"
    in_payload = "秦始皇嬴政-長安守軍-🛡️⚔️🔥-Turn45-" * 950
    in_bytes_len = len(in_payload.encode("utf-8"))
    assert in_bytes_len > 36000

    async with SimulatedLuaWorkerProcess(db_path, poll_interval=0.005) as worker:
        client = AsyncSqliteIpcClient(
            db_path,
            rpc_timeout_sec=6.0,
            rpc_poll_interval_sec=0.01,
            chunk_size_bytes=3000,
        )
        res = await client.test_large_payload(
            target_bytes=36500,
            use_chunk=True,
            payload=in_payload,
        )
        assert res["received_len"] == in_bytes_len
        assert res["generated_len"] == 36500
        assert len(str(res["payload_blob"]).encode("utf-8")) == 36500

        req_audit = await client.audit_payload("rpc_request")
        assert req_audit.chunk_count >= 12
        assert req_audit.strict_chunks_checked == req_audit.chunk_count
        assert req_audit.strict_chunk_errors == ()

        resp_audit = await client.audit_payload("rpc_response")
        assert resp_audit.chunk_count >= 12
        assert resp_audit.strict_chunks_checked == resp_audit.chunk_count
        assert resp_audit.strict_chunk_errors == ()

    assert worker.process is not None and worker.process.poll() is not None


async def test_dual_process_session_reset_and_stale_watermark_replay_ignored(
    tmp_path: Path,
) -> None:
    """C-04：双进程验证同会话低水位陈旧请求严格忽略不重放，跨会话重置 req_id=1 立即生效。"""
    db_path = tmp_path / "dual_watermark.db"
    async with SimulatedLuaWorkerProcess(db_path, poll_interval=0.005):
        client = AsyncSqliteIpcClient(db_path, rpc_timeout_sec=3.0, rpc_poll_interval_sec=0.01)

        r1 = await client.ping("one")
        r2 = await client.ping("two")
        assert r1["pong"] == "one"
        assert r2["pong"] == "two"
        assert client.last_req_id == 2
        old_sid = client.session_id

        # 伪造同会话陈旧低水位（req_id=1 <= last_processed_req_id=2）并清零 rpc_response_req_id
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        try:
            conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_response_req_id', '0')")
            conn.execute(
                "INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_request', ?)",
                (
                    json.dumps(
                        {
                            "req_id": 1,
                            "session_id": old_sid,
                            "method": "ping",
                            "params": {"echo": "stale_replay"},
                        }
                    ),
                ),
            )
            conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_request#chunk_count', '0')")
            conn.execute("INSERT OR REPLACE INTO SimpleValues VALUES ('rpc_request_req_id', '1')")
            conn.commit()
        finally:
            conn.close()

        await asyncio.sleep(0.15)
        assert client.transport.get_value_str("rpc_response_req_id") == "0"

        # reset_session=True 切换新会话并从 req_id=1 起步
        r_fresh = await client.send_request("ping", {"echo": "fresh"}, reset_session=True)
        assert r_fresh["pong"] == "fresh"
        assert client.session_id != old_sid
        assert client.last_req_id == 1


async def test_dual_process_concurrent_12_rpcs_zero_conflict(tmp_path: Path) -> None:
    """C-06：双进程 12 协程并发 `ping` 经 `_req_lock` 串行排队完成，零锁冲突。"""
    db_path = tmp_path / "dual_concurrent.db"
    async with SimulatedLuaWorkerProcess(db_path, poll_interval=0.005):
        client = AsyncSqliteIpcClient(db_path, rpc_timeout_sec=5.0, rpc_poll_interval_sec=0.008)
        results = await asyncio.gather(
            *[client.ping(f"coro-{idx}") for idx in range(12)]
        )
        assert [item["pong"] for item in results] == [f"coro-{idx}" for idx in range(12)]
        assert client.last_req_id == 12


async def test_dual_process_all_20_ipc_methods_and_heartbeat_7_fields(tmp_path: Path) -> None:
    """C-07：双进程跑通全部 20 项 IPC 方法、7 字段心跳及 `UNKNOWN_METHOD`/`INVALID_PARAMS` 分流。"""
    db_path = tmp_path / "dual_all20.db"
    async with SimulatedLuaWorkerProcess(db_path, poll_interval=0.005, auto_advance_delay=0.3):
        client = AsyncSqliteIpcClient(db_path, rpc_timeout_sec=3.0, rpc_poll_interval_sec=0.01)

        hb = await client.read_heartbeat()
        assert hb is not None
        assert {
            "turn",
            "active_player",
            "is_turn_active",
            "status",
            "turn_seq",
            "last_req_id",
            "clock_ms",
        }.issubset(hb.keys())

        with pytest.raises(LuaRpcError) as exc_unknown:
            await client.send_request("nonexistent_method")
        assert exc_unknown.value.code == "UNKNOWN_METHOD"

        with pytest.raises(LuaRpcError) as exc_invalid:
            await client.send_request("get_city_detail", {})
        assert exc_invalid.value.code == "INVALID_PARAMS"

        assert len(ALL_20_IPC_METHODS) == 20
        for method in ALL_20_IPC_METHODS:
            res = await client.send_request(method, _sample_params_for_method(method))
            assert isinstance(res, dict), f"{method} should return dict"


async def test_dual_process_end_turn_first_skip_blocked_ai_whitelist_and_lockless_turn_advance(
    tmp_path: Path,
) -> None:
    """C-05 / C-06 / C-07：首帧 `BLOCKED` 保真、`AI_TURN_LOCKED` 门控与无锁跨回合推送。"""
    db_path = tmp_path / "dual_end_turn.db"
    async with SimulatedLuaWorkerProcess(
        db_path,
        poll_interval=0.005,
        auto_advance_delay=1.5,
        first_skip_blocked=True,
    ):
        client = AsyncSqliteIpcClient(db_path, rpc_timeout_sec=3.0, rpc_poll_interval_sec=0.01)
        seq_before = await client.get_turn_overview_auto_seq()
        assert seq_before == 1

        # 首次 end_turn 命中 --first-skip-blocked：原样保真返回 BLOCKED（M2-R04）
        blocked = await client.send_request("end_turn", {"auto_skip_ready_units": True})
        assert blocked["status"] == "BLOCKED"
        assert blocked["turn_ended"] is False
        assert blocked["auto_skipped_unit_ids"] == [101]

        # 第二次 end_turn 正式提交并锁入 AI_TURN_LOCKED
        waiting = await client.send_request("end_turn", {"auto_skip_ready_units": True})
        assert waiting["status"] == "WAITING_NEXT_TURN"
        assert waiting["turn_ended"] is True

        wait_task = asyncio.create_task(
            client.wait_for_turn_seq_advance(seq_before, timeout_sec=5.0, poll_interval_sec=0.02)
        )

        # AI 锁定窗口内：被动心跳读取正常、10 项白名单全放行、非白名单写动作抛 AI_TURN_LOCKED
        hb_locked = await client.read_heartbeat()
        assert hb_locked is not None and hb_locked["status"] == "AI_TURN_LOCKED"

        for wl_method in sorted(AI_TURN_READONLY_WHITELIST):
            wl_res = await client.send_request(wl_method, _sample_params_for_method(wl_method))
            assert isinstance(wl_res, dict)

        for blocked_method in ("execute_unit_action", "set_research_tech"):
            with pytest.raises(LuaRpcError) as exc_locked:
                await client.send_request(blocked_method, _sample_params_for_method(blocked_method))
            assert exc_locked.value.code == "AI_TURN_LOCKED"

        new_seq, new_overview = await wait_task
        assert new_seq == seq_before + 1
        assert new_overview["turn_number"] == 46

        # 跨回合解锁后写方法恢复正常
        res_after = await client.send_request(
            "execute_unit_action",
            _sample_params_for_method("execute_unit_action"),
        )
        assert res_after["status"] == "SETTLED"


async def test_dual_process_sqlite_busy_injection_recovers_and_clean_exit(
    tmp_path: Path,
) -> None:
    """C-03：双进程 `--inject-busy-ms` 写锁竞争注入下重试自愈成功且退出无残留进程。"""
    db_path = tmp_path / "dual_busy.db"
    async with SimulatedLuaWorkerProcess(
        db_path,
        poll_interval=0.01,
        inject_busy_ms=45,
    ) as worker:
        client = AsyncSqliteIpcClient(
            db_path,
            rpc_timeout_sec=4.0,
            rpc_poll_interval_sec=0.01,
            busy_retries=25,
            connect_timeout_sec=0.02,
        )
        pong = await client.ping("busy_ok")
        assert pong["pong"] == "busy_ok"
        overview = await client.send_request("get_turn_overview")
        assert overview["turn_number"] == 45

    assert worker.process is not None and worker.process.poll() is not None

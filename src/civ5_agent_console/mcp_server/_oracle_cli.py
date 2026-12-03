"""Oracle 超人类后台评判通道独立 CLI 隔离实现（`civ5_agent_console.mcp_server._oracle_cli`）。

模块职责：
    为 `civ5-mcp oracle-snapshot` 提供与 MCP Server 完全物理隔离的后台评判通道客户端，
    落地四重防作弊隔离中的“仅限 CLI 调用”与“Fail-Closed 强制持久化审计留痕”两道核心防线：
    1. 本模块仅允许由 `cli.py` 调用，严禁被 `server.py`、`_tools_v2_*.py`、`runtime.py`、
       `_runtime_v2_*.py` 或 `mcp_server/__init__.py` 导入或引用；
    2. 每次发起 `get_oracle_eval_snapshot` SQLite RPC 前，强制校验审计日志文件可写，
       不可写则立即中止拒绝调用（Fail-Closed）；
    3. 无论本次调用结果是成功（`OK`）、被模块 1 默认闭锁拒绝（`DISABLED_BY_M1`）还是
       发生传输/校验/落盘异常（`ERROR`），均在 `finally` 块中以单行 JSON 追加写入审计日志，
       并向 `sys.stderr` 输出显式 `[ORACLE_AUDIT]` 提示行。

依赖边界与关联红线（M2-R01 / M2-R06）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas` 及同包 `.errors`、
      `.normalizer`、`.sqlite_ipc`；
    - 严禁导入 `mcp`、`sqlite3`、`httpx`、`anyio`、`.runtime`、`.server`、`.cli`、
      `.mock_sandbox`、`.safety_guard`；
    - 全文件严禁调用 `print()` 或访问 `sys.stdout`，所有显式审计输出严格写入 `sys.stderr`。
"""

from __future__ import annotations

from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

from civ5_agent_console.schemas import (
    OracleAuditOutcomeLiteral,
    OracleAuditRecordDTO,
    OracleEvalSnapshotDTO,
)

from .errors import Civ5McpError, ConfigValidationError, LuaRpcError
from .normalizer import LivePayloadNormalizer
from .sqlite_ipc import AsyncSqliteIpcClient

ORACLE_RPC_METHOD: str = "get_oracle_eval_snapshot"
ORACLE_DISABLED_ERROR_FRAGMENT: str = "oracle eval channel is disabled"
ORACLE_AUDIT_UNWRITABLE_CODE: str = "ORACLE_AUDIT_UNWRITABLE"


def _resolve_operator() -> str:
    """获取当前操作系统操作者名称，用于写入强制审计日志的 `operator` 字段。

    为什么要这样做：
        在后台评判与训练采集场景下，审计日志需可追溯触发者身份；若在受限容器或无
        passwd 环境下 `getpass.getuser()` 抛错，则安全回退环境变量或 `"unknown"`，
        避免因读取用户名失败而误伤合法评判采集。
    """
    try:
        name = getpass.getuser()
        if isinstance(name, str) and name.strip():
            return name.strip()
    except Exception:
        pass
    for env_key in ("USERNAME", "USER", "LOGNAME"):
        val = os.environ.get(env_key)
        if val and val.strip():
            return val.strip()
    return "unknown"


def _validate_oracle_query_params(
    *,
    include_map_summary: bool,
    include_cities: bool,
    include_units: bool,
    include_minor_civs: bool,
    include_diplomacy_matrix: bool,
    max_units_per_player: int | None,
) -> dict[str, Any]:
    """严格校验并构造对齐 `CAB_Dispatcher.lua:L2026-L2045` 的 6 项查询参数。

    参数：
        include_map_summary: 是否采集全图无迷雾宏观摘要。
        include_cities: 是否采集各主要文明无迷雾城市明细。
        include_units: 是否采集各主要文明无迷雾单位明细。
        include_minor_civs: 是否采集全部存活城邦真值。
        include_diplomacy_matrix: 是否采集各非参考文明对参考玩家的真实外交态度。
        max_units_per_player: 可选单文明单位上限（必须为正整数 >= 1）。

    返回：
        可直接传入 `AsyncSqliteIpcClient.send_request` 的参数字典。

    异常：
        ConfigValidationError: 任一布尔项非 `bool` 或 `max_units_per_player` 非正整数时抛出。
    """
    bool_fields: tuple[tuple[str, Any], ...] = (
        ("include_map_summary", include_map_summary),
        ("include_cities", include_cities),
        ("include_units", include_units),
        ("include_minor_civs", include_minor_civs),
        ("include_diplomacy_matrix", include_diplomacy_matrix),
    )
    params: dict[str, Any] = {}
    for key, val in bool_fields:
        if not isinstance(val, bool):
            raise ConfigValidationError(
                f"Oracle 查询参数 {key} 必须为布尔值，收到 {type(val).__name__}: {val!r}",
                details={"field": key, "value": repr(val)},
            )
        params[key] = val

    if max_units_per_player is not None:
        if (
            isinstance(max_units_per_player, bool)
            or not isinstance(max_units_per_player, int)
            or max_units_per_player < 1
        ):
            raise ConfigValidationError(
                f"Oracle 查询参数 max_units_per_player 必须为正整数（>= 1），收到 {max_units_per_player!r}",
                details={"field": "max_units_per_player", "value": repr(max_units_per_player)},
            )
        params["max_units_per_player"] = max_units_per_player

    return params


def _ensure_audit_log_writable(audit_log_path: Path) -> Path:
    """Fail-Closed 审计日志前置可写校验。

    为什么要这样做：
        强制落实“无审计则拒绝执行”铁律：在向 SQLite 写入任何 Oracle 请求之前，先确保
        审计日志路径不是已存在目录、父目录可创建且目标文件能够以 UTF-8 追加模式打开；
        任一步骤失败立即抛出 `ORACLE_AUDIT_UNWRITABLE` 异常中止，防止出现未留痕的超人类查询。
    """
    target = Path(audit_log_path)
    if not str(target).strip():
        raise Civ5McpError(
            code=ORACLE_AUDIT_UNWRITABLE_CODE,
            message="Oracle 审计日志路径不能为空，已拒绝执行超人类通道查询",
            details={"audit_log_path": str(audit_log_path)},
        )
    if target.exists() and target.is_dir():
        raise Civ5McpError(
            code=ORACLE_AUDIT_UNWRITABLE_CODE,
            message=f"Oracle 审计日志路径指向已存在目录，无法写入：{target}",
            details={"audit_log_path": str(target)},
        )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8"):
            pass
    except OSError as exc:
        raise Civ5McpError(
            code=ORACLE_AUDIT_UNWRITABLE_CODE,
            message=f"Oracle 审计日志文件不可写，已中止调用：{target} ({exc})",
            details={"audit_log_path": str(target), "error": str(exc)},
        ) from exc
    return target.resolve()


def _append_audit_record(audit_log_path: Path, record: OracleAuditRecordDTO) -> None:
    """将单条 `OracleAuditRecordDTO` 以单行 JSON 追加落盘，并向 `sys.stderr` 输出显式审计日志。"""
    line = json.dumps(record.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))
    with audit_log_path.open("a", encoding="utf-8") as fp:
        fp.write(f"{line}\n")
        fp.flush()

    stderr_summary = (
        f"[ORACLE_AUDIT] outcome={record.outcome} turn={record.turn_number} "
        f"operator={record.operator} pid={record.pid} latency_ms={record.latency_ms:.2f} "
        f"audit_log={audit_log_path}"
    )
    if record.error_summary:
        stderr_summary = f"{stderr_summary} error={record.error_summary}"
    sys.stderr.write(f"{stderr_summary}\n")
    sys.stderr.flush()


def _atomic_write_json(output_path: Path, payload: dict[str, Any]) -> Path:
    """将 Oracle 快照 JSON 原子写入目标路径（同目录临时文件 + `os.replace`）。

    为什么要这样做：
        防止后台评判脚本并发或中途异常中断时读取到半截损坏的 JSON 快照文件。
    """
    target = Path(output_path)
    if target.exists() and target.is_dir():
        raise Civ5McpError(
            code="ORACLE_OUTPUT_INVALID",
            message=f"Oracle 快照输出路径指向已存在目录，无法写入：{target}",
            details={"output_path": str(target)},
        )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise Civ5McpError(
            code="ORACLE_OUTPUT_INVALID",
            message=f"无法创建 Oracle 快照输出父目录 {target.parent}：{exc}",
            details={"output_path": str(target), "error": str(exc)},
        ) from exc

    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_fp:
            tmp_fp.write(serialized)
            tmp_fp.flush()
            tmp_path = Path(tmp_fp.name)
        os.replace(tmp_path, target)
    except OSError as exc:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise Civ5McpError(
            code="ORACLE_OUTPUT_INVALID",
            message=f"原子写入 Oracle 快照文件失败 {target}：{exc}",
            details={"output_path": str(target), "error": str(exc)},
        ) from exc
    return target.resolve()


def _classify_oracle_exception(exc: Exception) -> tuple[OracleAuditOutcomeLiteral, str]:
    """根据异常类型与 M1 错误文本准确判定审计结果（`DISABLED_BY_M1` 或 `ERROR`）。"""
    if isinstance(exc, LuaRpcError) and ORACLE_DISABLED_ERROR_FRAGMENT in exc.message.lower():
        return "DISABLED_BY_M1", f"[{exc.code}] {exc.message}"
    if isinstance(exc, Civ5McpError):
        return "ERROR", f"[{exc.code}] {exc.message}"
    return "ERROR", f"[{type(exc).__name__}] {exc}"


async def fetch_oracle_eval_snapshot_audited(
    ipc_client: AsyncSqliteIpcClient,
    normalizer: LivePayloadNormalizer | None = None,
    *,
    audit_log_path: Path,
    output_path: Path | None = None,
    include_map_summary: bool = True,
    include_cities: bool = True,
    include_units: bool = True,
    include_minor_civs: bool = True,
    include_diplomacy_matrix: bool = True,
    max_units_per_player: int | None = None,
    timeout_sec: float | None = None,
) -> tuple[OracleEvalSnapshotDTO, OracleAuditRecordDTO]:
    """经独立 SQLite IPC 拉取超人类后台评判快照，并强制执行 Fail-Closed 持久化审计留痕。

    做什么：
        1. 校验 6 项查询参数合法性并精确对齐 `CAB_Dispatcher.lua:L2026-L2045`；
        2. 发起 IPC 前先检验 `audit_log_path` 可写，不可写则立即拒绝执行；
        3. 调用 `get_oracle_eval_snapshot` 并经 `LivePayloadNormalizer.normalize_oracle_eval_snapshot`
           完成 `DEV-05` 清洗与强类型校验；
        4. 若提供 `output_path`，原子写入格式化 JSON 快照文件；
        5. 在 `finally` 块中无条件追加单行 `OracleAuditRecordDTO` 至 `audit_log_path` 并向
           `sys.stderr` 输出显式 `[ORACLE_AUDIT]` 留痕。

    为什么：
        将超人类评判通道与 MCP Server 运行时彻底解耦，同时确保每一次调用（无论成功、
        被 M1 闭锁拒绝或发生传输错误）均有不可抵赖的本地审计记录。

    输入：
        ipc_client: 已配置目标实机 DB 的 `AsyncSqliteIpcClient`。
        normalizer: 可选 `LivePayloadNormalizer`（省略时内部创建默认实例）。
        audit_log_path: 强制落盘审计日志文件路径（JSONL 格式）。
        output_path: 可选快照 JSON 输出文件路径。
        include_map_summary / include_cities / include_units / include_minor_civs /
        include_diplomacy_matrix / max_units_per_player: 对齐 M1 的裁剪查询选项。
        timeout_sec: 可选单次 RPC 超时覆盖秒数。

    返回：
        `(OracleEvalSnapshotDTO, OracleAuditRecordDTO)` 二元组。

    异常：
        ConfigValidationError: 查询参数非法。
        Civ5McpError: 审计日志不可写、M1 默认闭锁拒绝（`LuaRpcError`）、连接失败或超时。
    """
    query_params = _validate_oracle_query_params(
        include_map_summary=include_map_summary,
        include_cities=include_cities,
        include_units=include_units,
        include_minor_civs=include_minor_civs,
        include_diplomacy_matrix=include_diplomacy_matrix,
        max_units_per_player=max_units_per_player,
    )
    resolved_audit_path = _ensure_audit_log_writable(audit_log_path)
    active_normalizer = normalizer if normalizer is not None else LivePayloadNormalizer()

    started = time.perf_counter()
    outcome: OracleAuditOutcomeLiteral = "ERROR"
    turn_number: int | None = None
    resolved_output_str: str | None = None
    error_summary: str | None = None
    snapshot: OracleEvalSnapshotDTO | None = None
    audit_record: OracleAuditRecordDTO | None = None

    try:
        raw_payload = await ipc_client.send_request(
            ORACLE_RPC_METHOD,
            query_params,
            timeout_sec=timeout_sec,
        )
        snapshot = active_normalizer.normalize_oracle_eval_snapshot(raw_payload)
        turn_number = snapshot.turn
        if output_path is not None:
            saved_path = _atomic_write_json(output_path, snapshot.model_dump(mode="json"))
            resolved_output_str = str(saved_path)
        outcome = "OK"
    except Exception as exc:
        outcome, error_summary = _classify_oracle_exception(exc)
        raise
    finally:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        audit_record = OracleAuditRecordDTO(
            timestamp_utc=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            pid=os.getpid(),
            operator=_resolve_operator(),
            db_path=str(ipc_client.db_path),
            query_params=dict(query_params),
            outcome=outcome,
            turn_number=turn_number,
            output_path=resolved_output_str,
            latency_ms=latency_ms,
            error_summary=error_summary,
        )
        _append_audit_record(resolved_audit_path, audit_record)

    assert snapshot is not None and audit_record is not None
    return snapshot, audit_record


__all__: list[str] = [
    "ORACLE_AUDIT_UNWRITABLE_CODE",
    "ORACLE_DISABLED_ERROR_FRAGMENT",
    "ORACLE_RPC_METHOD",
    "fetch_oracle_eval_snapshot_audited",
]

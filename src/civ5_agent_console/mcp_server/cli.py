"""Civ5 MCP Server 运维与启动 CLI（`civ5_agent_console.mcp_server.cli`）。

模块职责：
    提供子模块 5B 统一命令行入口 `main(argv)` 与 `civ5-mcp` console script 绑定，
    支持四大子命令及无子命令默认 `serve` 兼容：
    1. `serve`：装配 `McpServerConfig` 与 `Civ5BridgeRuntime`，以 `stdio` 或
       `streamable-http` 启动 MCP 协议服务（`serve` 路径严格 `stdout` 零污染）；
    2. `status`：强制以 `LIVE` 模式直连游戏 SQLite 数据库，采集心跳、回合序号、
       `ping` RTT 与阻塞诊断，输出人类可读摘要或纯 JSON；
    3. `snapshot`：强制以 `LIVE` 模式直连运行中的游戏，采集并原子保存
       `civ5_snapshot_v2` 离线快照并输出落盘绝对路径；
    4. `diag-chunk`：构造含简体中文、繁体中文与 4 字节 UTF-8 表情的目标字节规模载荷，
       调用 `test_large_payload` 与双通道 `audit_payload` 验证分片完整性及 RTT；
    5. `oracle-snapshot`：仅限独立评判/训练 CLI 调用的超人类后台评判通道（永久禁止注册
       于 MCP Server），强制执行 Fail-Closed 审计日志落盘（`oracle_audit.jsonl`）。

依赖边界与关联红线（M2-R01 / M2-R06）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas` 及同包 `.config`、
      `.errors`、`.sqlite_ipc`、`.runtime`、`.server`、`._oracle_cli`；
    - 严禁导入 `.mock_sandbox`、`.normalizer`、`.snapshot_store`、`.safety_guard`、
      `sqlite3`、`mcp`、`httpx`、`anyio`；
    - 全文件严禁调用 `print()`；`serve` 路径下严禁向 `sys.stdout` 写入任何字节或
      修改 `sys.stdout`，所有日志严格通过 `logging.StreamHandler(sys.stderr)` 输出，
      并在启动即对 `sys.stderr` 启用 UTF-8 `errors="replace"` 防护。
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
import json
import logging
from pathlib import Path
import sys
import time
from typing import Any

from civ5_agent_console.schemas import BridgeStatusDTO, OracleAuditRecordDTO, OracleEvalSnapshotDTO

from ._oracle_cli import fetch_oracle_eval_snapshot_audited
from .config import McpServerConfig
from .errors import Civ5McpError, ConfigValidationError
from .runtime import Civ5BridgeRuntime
from .server import run_civ5_mcp_server
from .sqlite_ipc import AsyncSqliteIpcClient, PayloadAuditResult

EXIT_OK: int = 0
EXIT_RUNTIME_ERROR: int = 1
EXIT_USAGE_ERROR: int = 2

SUBCOMMANDS: frozenset[str] = frozenset({"serve", "status", "snapshot", "diag-chunk", "oracle-snapshot"})
MAX_DIAG_CHUNK_BYTES: int = 524288

_DIAG_SEED_TEXT: str = "Civ5分片壓測🛡️🏹⚔️简体繁體|"
_NOISY_LOGGERS: tuple[str, ...] = ("mcp", "httpx", "httpcore", "uvicorn", "uvicorn.error", "uvicorn.access")


def _configure_utf8_stream(stream: Any) -> None:
    """在支持 `reconfigure` 的流上启用 UTF-8 与 `errors='replace'`，防止 Windows GBK 乱码异常。"""
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _configure_logging(log_level: str) -> None:
    """统一配置日志全部定向至 `sys.stderr`，确保 `stdio` 模式 `stdout` 零污染（M2-R06）。"""
    numeric_level = getattr(logging, log_level.upper(), logging.WARNING)
    logging.basicConfig(
        level=numeric_level,
        handlers=[logging.StreamHandler(sys.stderr)],
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        force=True,
    )
    noisy_level = max(numeric_level, logging.WARNING)
    for logger_name in _NOISY_LOGGERS:
        logging.getLogger(logger_name).setLevel(noisy_level)


def _write_stdout_line(text: str) -> None:
    """仅在非 `serve` 的运维诊断子命令下向 `sys.stdout` 写入单行文本。"""
    sys.stdout.write(f"{text}\n")
    sys.stdout.flush()


def _write_stderr_line(text: str) -> None:
    """向 `sys.stderr` 写入单行诊断或错误消息。"""
    sys.stderr.write(f"{text}\n")
    sys.stderr.flush()


def _normalize_argv(argv: Sequence[str] | None) -> list[str]:
    """规范化 CLI 参数：无子命令或直接传 `-*` 选项时默认补全 `serve` 子命令。

    为什么要这样做：
        便于 `agy mcp add` 或用户直接以 `python -m civ5_agent_console.mcp_server --read-only`
        方式启动服务，同时保留 `-h` / `--help` 展示顶层总帮助。
    """
    raw = list(sys.argv[1:]) if argv is None else list(argv)
    if not raw:
        return ["serve"]
    first = raw[0]
    if first in ("-h", "--help"):
        return raw
    if first not in SUBCOMMANDS and first.startswith("-"):
        return ["serve", *raw]
    return raw


def _build_multibyte_diag_payload(target_bytes: int) -> str:
    """构造精确等于 `target_bytes` 字节的多字节 UTF-8 测试载荷（含简/繁中文与 4 字节表情）。"""
    if target_bytes <= 0:
        return ""

    seed_bytes = len(_DIAG_SEED_TEXT.encode("utf-8"))
    repeat_count = (target_bytes // seed_bytes) + 1
    repeated = _DIAG_SEED_TEXT * repeat_count

    chunks: list[str] = []
    used = 0
    for ch in repeated:
        ch_bytes = len(ch.encode("utf-8"))
        if used + ch_bytes > target_bytes:
            break
        chunks.append(ch)
        used += ch_bytes

    if used < target_bytes:
        chunks.append("A" * (target_bytes - used))

    return "".join(chunks)


def _build_parser() -> argparse.ArgumentParser:
    """构建支持 `serve` / `status` / `snapshot` / `diag-chunk` 四子命令的 CLI 解析器。"""
    parser = argparse.ArgumentParser(
        prog="civ5-mcp",
        description="Civ5 Agent Bridge MCP 服务与实机运维诊断 CLI（未指定子命令时默认运行 serve）",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="SUBCOMMAND")

    # 1. serve 子命令
    serve_parser = subparsers.add_parser(
        "serve",
        help="启动 Civ5 MCP Server（支持 stdio 与 streamable-http 双传输）",
    )
    serve_parser.add_argument("--mock-snapshot", default=None, help="离线 MOCK 快照路径（与 --live-db 互斥）")
    serve_parser.add_argument("--live-db", default=None, help="实机 LIVE SQLite 数据库路径（与 --mock-snapshot 互斥）")
    serve_parser.add_argument(
        "--read-only",
        action="store_true",
        default=None,
        help="启用只读守卫模式，拦截所有游戏状态修改工具",
    )
    serve_parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default=None,
        help="MCP 传输协议（默认按环境配置，通常为 stdio）",
    )
    serve_parser.add_argument("--host", default=None, help="streamable-http 监听地址（默认 127.0.0.1）")
    serve_parser.add_argument("--port", type=int, default=None, help="streamable-http 监听端口（默认 8765）")
    serve_parser.add_argument("--snapshots-dir", default=None, help="快照读写根目录")
    serve_parser.add_argument("--rpc-timeout", type=float, default=None, help="单次 SQLite RPC 超时秒数")
    serve_parser.add_argument("--confirm-ttl", type=float, default=None, help="高危二次确认令牌有效期秒数")
    serve_parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default=None,
        help="日志级别（全部输出至 stderr）",
    )

    # 2. status 子命令
    status_parser = subparsers.add_parser(
        "status",
        help="直连实机 LIVE 数据库诊断心跳、ping RTT、自动推送序号与回合阻塞态",
    )
    status_parser.add_argument("--live-db", default=None, help="实机 SQLite 数据库路径")
    status_parser.add_argument("--rpc-timeout", type=float, default=None, help="ping 与状态 RPC 超时秒数")
    status_parser.add_argument("--json", action="store_true", dest="as_json", help="以纯 JSON 格式输出结果")
    status_parser.add_argument(
        "--no-end-turn-status",
        action="store_true",
        help="跳过 get_end_turn_status RPC 采集，仅检查心跳、序号与 ping",
    )
    status_parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default=None,
        help="日志级别（输出至 stderr）",
    )

    # 3. snapshot 子命令
    snapshot_parser = subparsers.add_parser(
        "snapshot",
        help="直连实机 LIVE 游戏采集深度 civ5_snapshot_v2 离线快照",
    )
    snapshot_parser.add_argument("--tag", default="cli", help="快照文件名标签（默认 cli）")
    snapshot_parser.add_argument("--live-db", default=None, help="实机 SQLite 数据库路径")
    snapshot_parser.add_argument("--snapshots-dir", default=None, help="快照保存根目录")
    snapshot_parser.add_argument("--rpc-timeout", type=float, default=None, help="单次 RPC 超时秒数")
    snapshot_parser.add_argument("--json", action="store_true", dest="as_json", help="以纯 JSON 格式输出结果")
    snapshot_parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default=None,
        help="日志级别（输出至 stderr）",
    )

    # 4. diag-chunk 子命令
    diag_parser = subparsers.add_parser(
        "diag-chunk",
        help="压测并双通道审计 SQLite UTF-8 分片传输完整性（含简/繁中文与 4 字节表情）",
    )
    diag_parser.add_argument("--live-db", default=None, help="实机 SQLite 数据库路径")
    diag_parser.add_argument(
        "--bytes",
        type=int,
        default=36000,
        dest="target_bytes",
        help="测试载荷目标字节数（0~524288，默认 36000）",
    )
    diag_parser.add_argument(
        "--no-chunk",
        action="store_true",
        help="关闭分片标记，测试单槽直写直读路径",
    )
    diag_parser.add_argument("--rpc-timeout", type=float, default=None, help="单次 RPC 超时秒数")
    diag_parser.add_argument("--json", action="store_true", dest="as_json", help="以纯 JSON 格式输出结果")
    diag_parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default=None,
        help="日志级别（输出至 stderr）",
    )

    # 5. oracle-snapshot 子命令（独立隔离超人类后台评判通道，永久禁止注册为 MCP Tool）
    oracle_parser = subparsers.add_parser(
        "oracle-snapshot",
        help="直连实机 LIVE 数据库采集超人类后台评判快照（仅限 CLI，强制持久化审计留痕）",
    )
    oracle_parser.add_argument("--live-db", default=None, help="实机 SQLite 数据库路径")
    oracle_parser.add_argument("--output", default=None, help="可选快照 JSON 原子落盘输出路径")
    oracle_parser.add_argument(
        "--audit-log",
        default=None,
        help="强制持久化审计日志路径（默认 data/runtime/oracle_audit.jsonl）",
    )
    oracle_parser.add_argument(
        "--include-map-summary",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="是否包含全图无迷雾宏观摘要（默认启用，可用 --no-include-map-summary 关闭）",
    )
    oracle_parser.add_argument(
        "--include-cities",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="是否包含各主要文明无迷雾城市明细（默认启用，可用 --no-include-cities 关闭）",
    )
    oracle_parser.add_argument(
        "--include-units",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="是否包含各主要文明无迷雾单位明细（默认启用，可用 --no-include-units 关闭）",
    )
    oracle_parser.add_argument(
        "--include-minor-civs",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="是否包含全部存活城邦真值（默认启用，可用 --no-include-minor-civs 关闭）",
    )
    oracle_parser.add_argument(
        "--include-diplomacy-matrix",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="是否包含各非参考文明对参考玩家的真实外交态度（默认启用，可用 --no-include-diplomacy-matrix 关闭）",
    )
    oracle_parser.add_argument(
        "--max-units-per-player",
        type=int,
        default=None,
        help="单文明最多导出的单位数量（正整数 >= 1；M1 侧默认 100、硬上限 300）",
    )
    oracle_parser.add_argument("--rpc-timeout", type=float, default=None, help="单次 RPC 超时秒数")
    oracle_parser.add_argument("--json", action="store_true", dest="as_json", help="以纯 JSON 格式输出结果")
    oracle_parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default=None,
        help="日志级别（输出至 stderr）",
    )

    return parser


def _collect_overrides(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    """过滤值为 `None` 的 CLI 选项，保留 `Env > Default` 回退语义。"""
    return {key: val for key, val in pairs if val is not None}


def _cmd_serve(args: argparse.Namespace) -> int:
    """执行 `serve` 子命令：严禁向 `sys.stdout` 写入任何非 MCP 协议帧内容。"""
    overrides = _collect_overrides(
        (
            ("mock_snapshot_path", args.mock_snapshot),
            ("live_db_path", args.live_db),
            ("read_only", args.read_only),
            ("transport", args.transport),
            ("host", args.host),
            ("port", args.port),
            ("snapshots_dir", args.snapshots_dir),
            ("rpc_timeout_sec", args.rpc_timeout),
            ("confirm_token_ttl_sec", args.confirm_ttl),
            ("log_level", args.log_level),
        )
    )
    try:
        config = McpServerConfig.from_env_and_args(cli_overrides=overrides)
        _configure_logging(config.log_level)
        runtime = Civ5BridgeRuntime.from_config(config)
        run_civ5_mcp_server(runtime)
        return EXIT_OK
    except KeyboardInterrupt:
        return EXIT_OK
    except ConfigValidationError as exc:
        _write_stderr_line(f"[CONFIG_INVALID] {exc.message}")
        return EXIT_USAGE_ERROR
    except Civ5McpError as exc:
        _write_stderr_line(f"[{exc.code}] {exc.message}")
        return EXIT_RUNTIME_ERROR


def _format_status_summary(status_dto: BridgeStatusDTO, elapsed_ms: float) -> str:
    """将 `BridgeStatusDTO` 格式化为面向运维人员的可读中文摘要。"""
    lines = [
        f"运行模式: {status_dto.runtime_mode} (read_only={status_dto.read_only})",
        f"连通状态: {'已连接' if status_dto.connected else '未连接'} (RTT={elapsed_ms:.2f} ms)",
        f"数据库路径: {status_dto.db_path or '-'}",
        f"活动会话 ID: {status_dto.active_session_id or '-'}",
        f"自动推送序号 (turn_overview_auto_seq): {status_dto.turn_overview_auto_seq}",
    ]
    if status_dto.heartbeat is not None:
        hb = status_dto.heartbeat
        lines.append(
            f"心跳状态: turn={hb.turn}, active_player={hb.active_player}, "
            f"status={hb.status}, is_turn_active={hb.is_turn_active}"
        )
    else:
        lines.append("心跳状态: <未读取到 bridge_heartbeat>")

    if status_dto.ping is not None:
        lines.append(
            f"Ping 响应: pong={status_dto.ping.pong!r}, "
            f"turn={status_dto.ping.turn}, status={status_dto.ping.status}"
        )
    else:
        lines.append("Ping 响应: <失败或不可达>")

    if status_dto.end_turn_status is not None:
        ets = status_dto.end_turn_status
        lines.append(
            f"回合阻塞诊断: can_end_turn_now={ets.can_end_turn_now}, "
            f"blocking={ets.blocking_type_name}"
        )

    return "\n".join(lines)


def _cmd_status(args: argparse.Namespace) -> int:
    """执行 `status` 子命令：强制 `LIVE` 模式诊断桥接连通性与阻塞状态。"""
    _configure_utf8_stream(sys.stdout)
    overrides = _collect_overrides(
        (
            ("runtime_mode", "LIVE"),
            ("live_db_path", args.live_db),
            ("rpc_timeout_sec", args.rpc_timeout),
            ("log_level", args.log_level),
        )
    )
    try:
        config = McpServerConfig.from_env_and_args(cli_overrides=overrides)
        _configure_logging(config.log_level)
        runtime = Civ5BridgeRuntime.from_config(config)
        started = time.perf_counter()
        status_dto = asyncio.run(
            runtime.get_bridge_status(include_end_turn_status=not args.no_end_turn_status)
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    except ConfigValidationError as exc:
        if args.as_json:
            _write_stdout_line(
                json.dumps(
                    {"connected": False, "error": exc.to_tool_error_dto("status").model_dump(mode="json")},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            _write_stderr_line(f"[CONFIG_INVALID] {exc.message}")
        return EXIT_USAGE_ERROR
    except Civ5McpError as exc:
        if args.as_json:
            _write_stdout_line(
                json.dumps(
                    {"connected": False, "error": exc.to_tool_error_dto("status").model_dump(mode="json")},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            _write_stderr_line(f"[{exc.code}] {exc.message}")
        return EXIT_RUNTIME_ERROR

    if args.as_json:
        payload = status_dto.model_dump(mode="json")
        payload["elapsed_ms"] = elapsed_ms
        _write_stdout_line(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _write_stdout_line(_format_status_summary(status_dto, elapsed_ms))

    return EXIT_OK if status_dto.connected else EXIT_RUNTIME_ERROR


def _cmd_snapshot(args: argparse.Namespace) -> int:
    """执行 `snapshot` 子命令：强制 `LIVE` 模式采集深度 `civ5_snapshot_v2` 快照。"""
    _configure_utf8_stream(sys.stdout)
    overrides = _collect_overrides(
        (
            ("runtime_mode", "LIVE"),
            ("live_db_path", args.live_db),
            ("snapshots_dir", args.snapshots_dir),
            ("rpc_timeout_sec", args.rpc_timeout),
            ("log_level", args.log_level),
        )
    )
    try:
        config = McpServerConfig.from_env_and_args(cli_overrides=overrides)
        _configure_logging(config.log_level)
        runtime = Civ5BridgeRuntime.from_config(config)
        saved_path = asyncio.run(runtime.save_turn_snapshot(args.tag))
    except ConfigValidationError as exc:
        if args.as_json:
            _write_stdout_line(
                json.dumps(
                    {"saved": False, "error": exc.to_tool_error_dto("snapshot").model_dump(mode="json")},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            _write_stderr_line(f"[CONFIG_INVALID] {exc.message}")
        return EXIT_USAGE_ERROR
    except Civ5McpError as exc:
        if args.as_json:
            _write_stdout_line(
                json.dumps(
                    {"saved": False, "error": exc.to_tool_error_dto("snapshot").model_dump(mode="json")},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            _write_stderr_line(f"[{exc.code}] {exc.message}")
        return EXIT_RUNTIME_ERROR

    if args.as_json:
        _write_stdout_line(
            json.dumps(
                {
                    "saved": True,
                    "snapshot_path": saved_path,
                    "tag": args.tag,
                    "mode": "LIVE",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        _write_stdout_line(saved_path)
    return EXIT_OK


def _audit_to_dict(audit: PayloadAuditResult) -> dict[str, Any]:
    """将 `PayloadAuditResult` 转为精简可序列化诊断字典（不含超长原文）。"""
    return {
        "key": audit.key,
        "byte_len": audit.byte_len,
        "chunk_count": audit.chunk_count,
        "strict_chunks_checked": audit.strict_chunks_checked,
        "strict_chunk_errors": list(audit.strict_chunk_errors),
    }


def _cmd_diag_chunk(args: argparse.Namespace) -> int:
    """执行 `diag-chunk` 子命令：调用 `test_large_payload` 并完成双通道 UTF-8 分片严检。"""
    _configure_utf8_stream(sys.stdout)
    target_bytes = int(args.target_bytes)
    if target_bytes < 0 or target_bytes > MAX_DIAG_CHUNK_BYTES:
        msg = f"--bytes 必须在 [0, {MAX_DIAG_CHUNK_BYTES}] 区间内，收到 {target_bytes}"
        if args.as_json:
            _write_stdout_line(
                json.dumps(
                    {
                        "ok": False,
                        "error": {
                            "code": "CONFIG_INVALID",
                            "message": msg,
                            "tool_name": "diag-chunk",
                            "details": {"target_bytes": target_bytes},
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            _write_stderr_line(f"[CONFIG_INVALID] {msg}")
        return EXIT_USAGE_ERROR

    overrides = _collect_overrides(
        (
            ("runtime_mode", "LIVE"),
            ("live_db_path", args.live_db),
            ("rpc_timeout_sec", args.rpc_timeout),
            ("log_level", args.log_level),
        )
    )
    try:
        config = McpServerConfig.from_env_and_args(cli_overrides=overrides)
        _configure_logging(config.log_level)
        client = AsyncSqliteIpcClient.from_config(config)
        payload = _build_multibyte_diag_payload(target_bytes)
        sent_bytes = len(payload.encode("utf-8"))
        use_chunk = not args.no_chunk

        async def _run_diag() -> tuple[dict[str, Any], PayloadAuditResult, PayloadAuditResult, float]:
            started = time.perf_counter()
            data = await client.test_large_payload(
                target_bytes=target_bytes,
                use_chunk=use_chunk,
                payload=payload,
                force_chunked=use_chunk,
            )
            rtt_ms = round((time.perf_counter() - started) * 1000.0, 2)
            resp_audit = await client.audit_payload("rpc_response")
            req_audit = await client.audit_payload("rpc_request")
            return data, resp_audit, req_audit, rtt_ms

        data, resp_audit, req_audit, rtt_ms = asyncio.run(_run_diag())
    except ConfigValidationError as exc:
        if args.as_json:
            _write_stdout_line(
                json.dumps(
                    {"ok": False, "error": exc.to_tool_error_dto("diag-chunk").model_dump(mode="json")},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            _write_stderr_line(f"[CONFIG_INVALID] {exc.message}")
        return EXIT_USAGE_ERROR
    except Civ5McpError as exc:
        if args.as_json:
            _write_stdout_line(
                json.dumps(
                    {"ok": False, "error": exc.to_tool_error_dto("diag-chunk").model_dump(mode="json")},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            _write_stderr_line(f"[{exc.code}] {exc.message}")
        return EXIT_RUNTIME_ERROR

    received_len = data.get("received_len")
    generated_len = data.get("generated_len")
    payload_blob = data.get("payload_blob")
    response_blob_bytes = len(payload_blob.encode("utf-8")) if isinstance(payload_blob, str) else -1

    failures: list[str] = []
    if received_len != sent_bytes:
        failures.append(f"上行字节数不匹配：发送 {sent_bytes}，Lua 收到 {received_len!r}")
    if generated_len != target_bytes:
        failures.append(f"下行生成长度不匹配：期望 {target_bytes}，返回 {generated_len!r}")
    if not isinstance(payload_blob, str) or response_blob_bytes != generated_len:
        failures.append(
            f"payload_blob 字节数与 generated_len 不一致：blob={response_blob_bytes} vs generated={generated_len!r}"
        )
    if resp_audit.strict_chunk_errors:
        failures.append(f"rpc_response 严检存在分片解码错误: {list(resp_audit.strict_chunk_errors)}")
    if req_audit.strict_chunk_errors:
        failures.append(f"rpc_request 严检存在分片解码错误: {list(req_audit.strict_chunk_errors)}")
    if use_chunk and target_bytes > config.chunk_size_bytes and resp_audit.chunk_count < 1:
        failures.append(
            f"期望触发分片响应（target_bytes={target_bytes} > {config.chunk_size_bytes}），实际 chunk_count={resp_audit.chunk_count}"
        )

    report: dict[str, Any] = {
        "ok": not failures,
        "db_path": str(config.live_db_path),
        "target_bytes": target_bytes,
        "sent_bytes": sent_bytes,
        "received_len": received_len,
        "generated_len": generated_len,
        "response_blob_bytes": response_blob_bytes,
        "use_chunk": use_chunk,
        "rtt_ms": rtt_ms,
        "response_audit": _audit_to_dict(resp_audit),
        "request_audit": _audit_to_dict(req_audit),
        "failures": failures,
    }

    if args.as_json:
        _write_stdout_line(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        summary_lines = [
            f"分片诊断结果: {'PASS' if report['ok'] else 'FAIL'} (RTT={rtt_ms:.2f} ms)",
            f"数据库路径: {report['db_path']}",
            f"上行请求: sent={sent_bytes}B, lua_received={received_len}B, chunks={req_audit.chunk_count}, strict_errors={len(req_audit.strict_chunk_errors)}",
            f"下行响应: target={target_bytes}B, generated={generated_len}B, blob={response_blob_bytes}B, chunks={resp_audit.chunk_count}, strict_errors={len(resp_audit.strict_chunk_errors)}",
        ]
        if failures:
            summary_lines.append("失败明细: " + "; ".join(failures))
        _write_stdout_line("\n".join(summary_lines))

    return EXIT_OK if not failures else EXIT_RUNTIME_ERROR


def _format_oracle_summary(
    snapshot: OracleEvalSnapshotDTO,
    audit: OracleAuditRecordDTO,
    audit_log_path: Path,
) -> str:
    """将 Oracle 评判快照与审计记录格式化为面向运维/评测人员的中文可读摘要。"""
    gs = snapshot.game_state
    ef = snapshot.eval_features
    lines = [
        f"Oracle 评判快照采集成功 (turn={snapshot.turn}/{snapshot.max_turns}, active_player={snapshot.active_player_id})",
        f"对局终态: state={gs.state_name}, is_game_over={gs.is_game_over}, winner_team_id={gs.winner_team_id}, victory={gs.victory_type_name or '-'}",
        f"存活主要文明: {ef.alive_major_count}（参考文明得分={ef.active_score}, 排名=#{ef.active_score_rank}, 军力排名=#{ef.military_rank}, 科研排名=#{ef.science_rank}）",
        f"耗时: {audit.latency_ms:.2f} ms",
        f"审计日志: {audit_log_path}",
    ]
    if audit.output_path:
        lines.append(f"快照输出: {audit.output_path}")
    return "\n".join(lines)


def _cmd_oracle_snapshot(args: argparse.Namespace) -> int:
    """执行 `oracle-snapshot` 子命令：直连实机采集超人类评判快照并强制审计留痕。"""
    _configure_utf8_stream(sys.stdout)
    overrides = _collect_overrides(
        (
            ("runtime_mode", "LIVE"),
            ("live_db_path", args.live_db),
            ("oracle_audit_log_path", args.audit_log),
            ("rpc_timeout_sec", args.rpc_timeout),
            ("log_level", args.log_level),
        )
    )
    try:
        config = McpServerConfig.from_env_and_args(cli_overrides=overrides)
        _configure_logging(config.log_level)
        client = AsyncSqliteIpcClient.from_config(config)
        output_path = Path(args.output) if args.output is not None else None
        snapshot, audit_record = asyncio.run(
            fetch_oracle_eval_snapshot_audited(
                client,
                audit_log_path=config.oracle_audit_log_path,
                output_path=output_path,
                include_map_summary=bool(args.include_map_summary),
                include_cities=bool(args.include_cities),
                include_units=bool(args.include_units),
                include_minor_civs=bool(args.include_minor_civs),
                include_diplomacy_matrix=bool(args.include_diplomacy_matrix),
                max_units_per_player=args.max_units_per_player,
                timeout_sec=config.rpc_timeout_sec,
            )
        )
    except ConfigValidationError as exc:
        if args.as_json:
            _write_stdout_line(
                json.dumps(
                    {"ok": False, "error": exc.to_tool_error_dto("oracle-snapshot").model_dump(mode="json")},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            _write_stderr_line(f"[CONFIG_INVALID] {exc.message}")
        return EXIT_USAGE_ERROR
    except Civ5McpError as exc:
        if args.as_json:
            _write_stdout_line(
                json.dumps(
                    {"ok": False, "error": exc.to_tool_error_dto("oracle-snapshot").model_dump(mode="json")},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            _write_stderr_line(f"[{exc.code}] {exc.message}")
        return EXIT_RUNTIME_ERROR

    if args.as_json:
        _write_stdout_line(
            json.dumps(
                {
                    "ok": True,
                    "snapshot": snapshot.model_dump(mode="json"),
                    "audit": audit_record.model_dump(mode="json"),
                    "audit_log_path": str(config.oracle_audit_log_path.resolve()),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        _write_stdout_line(_format_oracle_summary(snapshot, audit_record, config.oracle_audit_log_path.resolve()))
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """Civ5 MCP Server CLI 主入口函数（返回标准退出码 0 / 1 / 2）。"""
    _configure_utf8_stream(sys.stderr)
    parser = _build_parser()
    normalized_argv = _normalize_argv(argv)

    try:
        args = parser.parse_args(normalized_argv)
    except SystemExit as exc:
        code = exc.code
        if code is None or code == 0:
            return EXIT_OK
        return int(code) if isinstance(code, int) else EXIT_USAGE_ERROR

    command = getattr(args, "command", None) or "serve"
    if command == "serve":
        return _cmd_serve(args)
    if command == "status":
        return _cmd_status(args)
    if command == "snapshot":
        return _cmd_snapshot(args)
    if command == "diag-chunk":
        return _cmd_diag_chunk(args)
    if command == "oracle-snapshot":
        return _cmd_oracle_snapshot(args)

    _write_stderr_line(f"未知子命令: {command!r}")
    return EXIT_USAGE_ERROR


__all__: list[str] = [
    "EXIT_OK",
    "EXIT_RUNTIME_ERROR",
    "EXIT_USAGE_ERROR",
    "main",
]

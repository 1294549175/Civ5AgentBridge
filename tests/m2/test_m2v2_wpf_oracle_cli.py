"""M2V2-WPF 专项自动化测试（Oracle 仅限 CLI 评判通道与强制审计留痕）。

覆盖范围：
    1. Schema 导出（12 个新增符号）与 `LivePayloadNormalizer.normalize_oracle_eval_snapshot`
       的 `DEV-05` 不可变空表 `{}` -> `[]` / 省略键清洗；
    2. 四重防作弊隔离验证：MCP Server `tools/list` 永久固定 54 个常规工具且零 Oracle 暴露；
    3. Fail-Closed 审计预检：审计路径指向目录时立即拒绝执行，绝不发起 SQLite IPC；
    4. 参数校验拦截：`--max-units-per-player 0` 返回 `EXIT_USAGE_ERROR`；
    5. 双进程 SQLite IPC 闭锁态（默认 `enable_oracle_channel=False`）：CLI 拒绝并落盘
       `outcome="DISABLED_BY_M1"` 与 `stderr` `[ORACLE_AUDIT]` 提示；
    6. 双进程 SQLite IPC 放行态（`enable_oracle_channel=True`）：常规查询、`--output` 原子
       落盘、`--no-include-cities` / `--no-include-minor-civs` / `--max-units-per-player 1`
       裁剪与 `units_truncated=True`、`--json` 输出及审计日志 `outcome="OK"`；
    7. 传输异常态（缺失 DB 路径）：CLI 报错后仍于 `finally` 落盘 `outcome="ERROR"`。
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from simulated_lua_worker import SimulatedLuaWorkerProcess  # noqa: E402

import civ5_agent_console.mcp_server as mcp_server_pkg
from civ5_agent_console.mcp_server.cli import EXIT_OK, EXIT_RUNTIME_ERROR, EXIT_USAGE_ERROR
from civ5_agent_console.mcp_server.config import McpServerConfig, resolve_default_mock_snapshot_path
from civ5_agent_console.mcp_server.normalizer import LivePayloadNormalizer
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
from civ5_agent_console.mcp_server.server import create_civ5_mcp_server
from civ5_agent_console.schemas import (
    OracleAuditOutcomeLiteral,
    OracleAuditRecordDTO,
    OracleCityDTO,
    OracleDiploToActiveDTO,
    OracleEvalFeaturesDTO,
    OracleEvalSnapshotDTO,
    OracleGameStateDTO,
    OracleMajorCivDTO,
    OracleMapSummaryDTO,
    OracleMinorCivDTO,
    OracleOwnerPlotCountDTO,
    OracleUnitDTO,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"


def _subprocess_env() -> dict[str, str]:
    """构造带 `PYTHONPATH` 与 UTF-8 IO 编码的子进程环境变量。"""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    src_str = str(SRC_ROOT)
    env["PYTHONPATH"] = f"{src_str}{os.pathsep}{existing}" if existing else src_str
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_oracle_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    """将含子命令的参数列表交给独立进程，隔离生产 CLI 对全局日志级别和输出流的修改。

    返回退出码及 UTF-8 标准输出和错误输出，供调用方核对成功与拒绝场景。
    超时或输出含日志故障、异常堆栈时直接令测试失败，保留现场诊断。
    """
    command = [sys.executable, "-m", "civ5_agent_console.mcp_server", *args]
    try:
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            env=_subprocess_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            check=False,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(
            f"Oracle CLI 超时（{exc.timeout} 秒），命令 {exc.cmd!r}\n"
            f"stdout={exc.stdout!r}\nstderr={exc.stderr!r}"
        )

    for stream in (result.stdout, result.stderr):
        for marker in ("Logging error", "I/O operation on closed file", "Traceback"):
            assert marker not in stream, result
    return result


def _read_audit_records(audit_log: Path) -> list[OracleAuditRecordDTO]:
    """读取 JSONL 审计日志并逐行反序列化为强类型 `OracleAuditRecordDTO` 列表。"""
    assert audit_log.is_file(), f"缺少审计日志文件: {audit_log}"
    lines = [line for line in audit_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [OracleAuditRecordDTO.model_validate_json(line) for line in lines]


def test_wpf_schema_exports_and_normalizer_dev05() -> None:
    """验证 WP-F 新增 12 个符号导出完整，且 `DEV-05` 不可变清洗正确处理 Lua 空表与省略键。"""
    assert OracleAuditOutcomeLiteral is not None
    for cls in (
        OracleAuditRecordDTO,
        OracleCityDTO,
        OracleDiploToActiveDTO,
        OracleEvalFeaturesDTO,
        OracleEvalSnapshotDTO,
        OracleGameStateDTO,
        OracleMajorCivDTO,
        OracleMapSummaryDTO,
        OracleMinorCivDTO,
        OracleOwnerPlotCountDTO,
        OracleUnitDTO,
    ):
        assert cls is not None

    # 模拟 Lua 5.1 空表序列化为 `{}` 且部分可选字段省略
    raw_lua_payload: dict[str, Any] = {
        "oracle_channel": True,
        "turn": 72,
        "max_turns": 500,
        "active_player_id": 0,
        "game_state": {
            "state_id": 0,
            "state_name": "GAMEPLAY_GAMESTATE_ON",
            "is_game_over": False,
            "winner_team_id": -1,
            "victory_type_id": -1,
            "active_player_alive": True,
            "active_player_won": False,
        },
        "map_summary": {
            "width": 66,
            "height": 42,
            "total_plots": 2772,
            "owner_plot_counts": {},  # Lua 空表 -> []
        },
        "major_civs": [
            {
                "player_id": 0,
                "civ_name": "China",
                "leader_name": "Wu Zetian",
                "is_human": True,
                "is_active_player": True,
                "cities": {},  # Lua 空表 -> []
                "units": {},  # Lua 空表 -> []
            }
        ],
        "minor_civs": {},  # Lua 空表 -> []
        "eval_features": {
            "alive_major_count": 1,
            "active_score": 210,
            "active_score_rank": 1,
        },
    }
    raw_snapshot_before = copy.deepcopy(raw_lua_payload)

    normalizer = LivePayloadNormalizer()
    dto = normalizer.normalize_oracle_eval_snapshot(raw_lua_payload)

    # 不可变性：原始入参未被原地篡改
    assert raw_lua_payload == raw_snapshot_before
    assert dto.oracle_channel is True
    assert dto.turn == 72
    assert dto.game_state.victory_type_name is None
    assert dto.map_summary is not None
    assert dto.map_summary.owner_plot_counts == []
    assert len(dto.major_civs) == 1
    assert dto.major_civs[0].cities == []
    assert dto.major_civs[0].units == []
    assert dto.minor_civs == []


def test_wpf_anti_cheat_mcp_zero_oracle_exposure() -> None:
    """验证 MCP Server 精确注册 55 Tools 且绝对零 Oracle 暴露，`mcp_server/__init__.py` 零泄露。"""
    cfg = McpServerConfig.from_env_and_args(
        cli_overrides={"mock_snapshot_path": str(resolve_default_mock_snapshot_path())},
        env={},
    )
    runtime = Civ5BridgeRuntime.from_config(cfg)
    server = create_civ5_mcp_server(runtime)
    tools = asyncio.run(server.list_tools())
    tool_names = {tool.name for tool in tools}

    assert len(tools) == 55
    assert "get_oracle_eval_snapshot" not in tool_names
    assert not any("oracle" in name.lower() for name in tool_names)
    assert "_oracle_cli" not in getattr(mcp_server_pkg, "__all__", [])
    assert not hasattr(runtime, "get_oracle_eval_snapshot")


def test_wpf_fail_closed_unwritable_audit_and_invalid_params(
    tmp_path: Path,
) -> None:
    """验证 Fail-Closed 审计预检（目录路径直接阻断）与非法参数校验（`EXIT_USAGE_ERROR`）。"""
    unwritable_dir = tmp_path / "audit_as_dir"
    unwritable_dir.mkdir()
    missing_db = tmp_path / "should_never_be_opened.db"

    # 1. 审计路径为目录 -> 立即中止并返回 EXIT_RUNTIME_ERROR，错误码为 ORACLE_AUDIT_UNWRITABLE
    result_dir = _run_oracle_cli(
        [
            "oracle-snapshot",
            "--live-db",
            str(missing_db),
            "--audit-log",
            str(unwritable_dir),
            "--json",
        ]
    )
    assert result_dir.returncode == EXIT_RUNTIME_ERROR
    err_payload = json.loads(result_dir.stdout)
    assert err_payload["ok"] is False
    assert err_payload["error"]["code"] == "ORACLE_AUDIT_UNWRITABLE"

    # 2. 非法 max_units_per_player=0 -> 参数校验即拦截，返回 EXIT_USAGE_ERROR 且不写审计日志
    valid_audit = tmp_path / "audit_invalid_param.jsonl"
    result_bad = _run_oracle_cli(
        [
            "oracle-snapshot",
            "--live-db",
            str(missing_db),
            "--audit-log",
            str(valid_audit),
            "--max-units-per-player",
            "0",
            "--json",
        ]
    )
    assert result_bad.returncode == EXIT_USAGE_ERROR
    bad_payload = json.loads(result_bad.stdout)
    assert bad_payload["ok"] is False
    assert bad_payload["error"]["code"] == "CONFIG_INVALID"
    assert not valid_audit.exists()


def test_wpf_cli_disabled_by_m1_records_audit(
    tmp_path: Path,
) -> None:
    """双进程闭锁态验证：默认 `enable_oracle_channel=False` 时安全拒绝并落盘 `DISABLED_BY_M1`。"""
    db_path = tmp_path / "oracle_disabled.db"
    audit_log = tmp_path / "oracle_audit.jsonl"

    with SimulatedLuaWorkerProcess(db_path, initial_turn=45, enable_oracle_channel=False):
        result = _run_oracle_cli(
            [
                "oracle-snapshot",
                "--live-db",
                str(db_path),
                "--audit-log",
                str(audit_log),
                "--json",
            ]
        )

    assert result.returncode == EXIT_RUNTIME_ERROR
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "LUA_RPC_ERROR"
    assert "disabled" in payload["error"]["message"].lower()
    assert "[ORACLE_AUDIT]" in result.stderr
    assert "outcome=DISABLED_BY_M1" in result.stderr

    records = _read_audit_records(audit_log)
    assert len(records) == 1
    rec = records[0]
    assert rec.outcome == "DISABLED_BY_M1"
    assert rec.turn_number is None
    assert rec.output_path is None
    assert rec.error_summary is not None and "disabled" in rec.error_summary.lower()
    assert rec.query_params["include_map_summary"] is True


def test_wpf_cli_enabled_full_and_trimmed_with_output_and_audit(
    tmp_path: Path,
) -> None:
    """双进程放行态验证：完整拉取 + `--output` 原子落盘 + 裁剪开关 + 单位截断 + 审计留痕。"""
    db_path = tmp_path / "oracle_enabled.db"
    audit_log = tmp_path / "oracle_audit.jsonl"
    output_file = tmp_path / "exports" / "oracle_turn48.json"

    with SimulatedLuaWorkerProcess(db_path, initial_turn=48, enable_oracle_channel=True):
        # 1. 全量采集 + 原子写文件 + JSON 输出
        result_full = _run_oracle_cli(
            [
                "oracle-snapshot",
                "--live-db",
                str(db_path),
                "--audit-log",
                str(audit_log),
                "--output",
                str(output_file),
                "--json",
            ]
        )
        assert result_full.returncode == EXIT_OK
        assert "[ORACLE_AUDIT]" in result_full.stderr
        assert "outcome=OK" in result_full.stderr

        out_obj = json.loads(result_full.stdout)
        assert out_obj["ok"] is True
        snap = OracleEvalSnapshotDTO.model_validate(out_obj["snapshot"])
        assert snap.oracle_channel is True
        assert snap.turn == 48
        assert snap.map_summary is not None
        assert snap.minor_civs is not None and len(snap.minor_civs) == 1
        assert len(snap.major_civs) == 2
        assert snap.major_civs[0].cities is not None and len(snap.major_civs[0].cities) == 1
        assert snap.major_civs[0].units is not None and len(snap.major_civs[0].units) == 2
        assert snap.major_civs[0].units_truncated is False
        assert snap.major_civs[1].diplomacy_to_active is not None
        assert snap.major_civs[1].diplomacy_to_active.true_approach_name == "DECEPTIVE"

        # 校验 --output 原子落盘文件可解析且内容一致
        assert output_file.is_file()
        disk_snap = OracleEvalSnapshotDTO.model_validate_json(output_file.read_text(encoding="utf-8"))
        assert disk_snap.turn == 48
        assert disk_snap.eval_features.active_score_rank == 1

        # 2. 裁剪开关 + max_units_per_player=1 截断 + 人类可读摘要输出
        result_trim = _run_oracle_cli(
            [
                "oracle-snapshot",
                "--live-db",
                str(db_path),
                "--audit-log",
                str(audit_log),
                "--no-include-map-summary",
                "--no-include-cities",
                "--no-include-minor-civs",
                "--no-include-diplomacy-matrix",
                "--max-units-per-player",
                "1",
                "--json",
            ]
        )
        assert result_trim.returncode == EXIT_OK
        trim_obj = json.loads(result_trim.stdout)
        trim_snap = OracleEvalSnapshotDTO.model_validate(trim_obj["snapshot"])
        assert trim_snap.map_summary is None
        assert trim_snap.minor_civs is None
        assert trim_snap.major_civs[0].cities is None
        assert trim_snap.major_civs[0].units is not None and len(trim_snap.major_civs[0].units) == 1
        assert trim_snap.major_civs[0].units_truncated is True
        assert trim_snap.major_civs[1].diplomacy_to_active is None

        # 3. 人类可读摘要模式（非 --json）
        result_human = _run_oracle_cli(
            [
                "oracle-snapshot",
                "--live-db",
                str(db_path),
                "--audit-log",
                str(audit_log),
            ]
        )
        assert result_human.returncode == EXIT_OK
        assert "Oracle 评判快照采集成功" in result_human.stdout
        assert "turn=48/500" in result_human.stdout

    records = _read_audit_records(audit_log)
    assert len(records) == 3
    assert all(r.outcome == "OK" and r.turn_number == 48 for r in records)
    assert records[0].output_path == str(output_file.resolve())
    assert records[1].query_params["include_cities"] is False
    assert records[1].query_params["max_units_per_player"] == 1


def test_wpf_cli_transport_error_still_appends_audit(
    tmp_path: Path,
) -> None:
    """传输异常态验证：目标 DB 不存在时仍须在 `finally` 落盘 `outcome="ERROR"` 审计记录。"""
    missing_db = tmp_path / "nonexistent_oracle.db"
    audit_log = tmp_path / "oracle_error_audit.jsonl"

    result = _run_oracle_cli(
        [
            "oracle-snapshot",
            "--live-db",
            str(missing_db),
            "--audit-log",
            str(audit_log),
            "--json",
        ]
    )
    assert result.returncode == EXIT_RUNTIME_ERROR
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "BRIDGE_UNAVAILABLE"
    assert "[ORACLE_AUDIT]" in result.stderr
    assert "outcome=ERROR" in result.stderr

    records = _read_audit_records(audit_log)
    assert len(records) == 1
    assert records[0].outcome == "ERROR"
    assert records[0].turn_number is None
    assert records[0].error_summary is not None
    assert "BRIDGE_UNAVAILABLE" in records[0].error_summary

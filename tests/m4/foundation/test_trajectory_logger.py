"""M4-Pkg4 S3 阶段 `TrajectoryLogger` 单元测试套件。

模块职责：
    完整覆盖冻结版 `M4-Pkg4验收要求.md` 中的 `AC-05` 全部子条款及 `AC-01` 关联安全边界：
    - `AC-05.1`：`TrajectoryLogger` 与 `TrajectoryLoggerPort` 全部 6 个异步方法逐符号签名对齐、
      `isinstance` 契约、幂等异步 `aclose()` 与根目录解析安全；
    - `AC-05.2` / `M4-SYNC-03`：崩溃防重放在途标记登记、重启不覆写、时间窗故障注入
      （`persist_tier3_run` 绝不提前清除在途标记）与显式幂等清除；
    - `AC-05.3` / `AC-05.4`：`persist_tier3_run` 外置明细落盘、`jev_samples.jsonl` 与
      `tier2_traces.jsonl` 按主键幂等去重原子重写并保留既有非空派生字段、损坏 JSONL 拦截；
    - `AC-05.5`：`backfill_turn_outcomes` 防短码跨回合漂移（稳定整数 `unit_id` 优先）、
      短码歧义脱敏告警跳过、未知/阵亡判定、`unit_hp = 10**400` 任意精度差值落盘重读精确断言与幂等性；
    - `AC-05.6`：`log_human_override` 先回写样本/轨迹标签后按确定性 `override_id` 幂等落盘 `overrides.jsonl`；
    - `AC-05.7` / `AC-01`：`aclose()` 排队排空、首条 `OSError` 失败隔离、等待者取消保护、
      外层写入取消不提前放锁、关闭后拦截、Windows 大小写变体并发/重启物理隔离及目录文件错位/重解析点拦截。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any

import pytest

from civ5_agent_console.orchestrator.foundation import TrajectoryLogger
import civ5_agent_console.orchestrator.foundation.trajectory_logger as traj_mod
from civ5_agent_console.orchestrator.foundation._storage import (
    DEFAULT_FOUNDATION_DATA_SUBDIR,
    encode_game_dir_name,
)
from civ5_agent_console.orchestrator.ports import (
    OrchestratorConfigError,
    TrajectoryLoggerPort,
)
from civ5_agent_console.schemas.jev import (
    ActionRankTierEnum,
    EscalationLevelEnum,
    JevStepTrajectoryDTO,
    Tier2TraceRecordDTO,
    Tier3InFlightMarkerDTO,
)
from civ5_agent_console.schemas.orchestrator import UnitSurvivalSnapshotDTO


def _make_marker(
    game_id: str = "game_alpha",
    turn_number: int = 5,
    batch_id: str = "batch_001",
    **overrides: Any,
) -> Tier3InFlightMarkerDTO:
    """构造测试用合法 `Tier3InFlightMarkerDTO`。"""
    data: dict[str, Any] = {
        "game_id": game_id,
        "turn_number": turn_number,
        "batch_id": batch_id,
        "pre_turn_seq": 12,
        "candidate_grant_ids": ["grant_1"],
        "started_at_iso": "2026-12-11T08:00:00Z",
    }
    data.update(overrides)
    return Tier3InFlightMarkerDTO(**data)


def _make_sample(
    record_id: str = "rec_001",
    game_id: str = "game_alpha",
    turn_number: int = 5,
    unit_ref: str | int = "U1",
    state_features: dict[str, Any] | None = None,
    **overrides: Any,
) -> JevStepTrajectoryDTO:
    """构造测试用合法 `JevStepTrajectoryDTO`。"""
    data: dict[str, Any] = {
        "record_id": record_id,
        "game_id": game_id,
        "turn_number": turn_number,
        "step_index": 0,
        "unit_ref": unit_ref,
        "task_id": "task_01",
        "state_features": state_features if state_features is not None else {"unit_hp": 80},
        "chosen_action_type": "MOVE_STEP",
        "chosen_candidate_id": "cand_1",
        "kev_rank_tier": ActionRankTierEnum.OPTIMAL,
        "kev_escalation_level": EscalationLevelEnum.LEVEL_0,
        "immediate_rule_score": 0.9,
        "recorded_at_iso": "2026-12-11T08:00:01Z",
    }
    data.update(overrides)
    return JevStepTrajectoryDTO(**data)


def _make_trace(
    trace_id: str = "trace_001",
    game_id: str = "game_alpha",
    turn_number: int = 5,
    **overrides: Any,
) -> Tier2TraceRecordDTO:
    """构造测试用合法 `Tier2TraceRecordDTO`。"""
    data: dict[str, Any] = {
        "trace_id": trace_id,
        "game_id": game_id,
        "turn_number": turn_number,
        "directive_id": "dir_001",
        "input_image_ref_ids": ["img_t0005_abcdef012345"],
        "tool_call_names": ["get_tactical_candidates"],
        "planned_tasks": [],
        "replan_attempt": 0,
        "recorded_at_iso": "2026-12-11T08:00:00Z",
    }
    data.update(overrides)
    return Tier2TraceRecordDTO(**data)


def _make_snapshot(
    unit_id: int = 101,
    short_code: str = "U1",
    hp: int = 90,
    max_hp: int = 100,
    alive: bool = True,
) -> UnitSurvivalSnapshotDTO:
    """构造测试用合法 `UnitSurvivalSnapshotDTO`（不耦合具体游戏兵种常量）。"""
    return UnitSurvivalSnapshotDTO(
        unit_id=unit_id,
        short_code=short_code,
        unit_type="GENERIC_UNIT",
        hp=hp,
        max_hp=max_hp,
        x=10,
        y=12,
        alive=alive,
    )


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    """读取并解析测试目录中的 JSONL 文件全部非空行。"""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _create_directory_junction_or_symlink(link_path: Path, target_dir: Path) -> None:
    """创建跨平台测试用目录重解析点（Windows 使用免提权 Junction，POSIX 使用符号链接）。"""
    if sys.platform == "win32":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            pytest.skip(f"当前环境不支持 mklink /J 创建目录 Junction: {proc.stderr.strip()}")
    else:
        os.symlink(target_dir, link_path, target_is_directory=True)


# =============================================================================
# 一、 端口契约对齐与根目录配置（AC-05.1 / AC-01）
# =============================================================================


class TestTrajectoryLoggerContract:
    """核验 `TrajectoryLogger` 与 `TrajectoryLoggerPort` 逐符号契约一致及根目录校验。"""

    def test_port_protocol_exact_signature_alignment(self, tmp_path: Path) -> None:
        logger = TrajectoryLogger(tmp_path)
        assert isinstance(logger, TrajectoryLoggerPort)

        port_methods = (
            "backfill_turn_outcomes",
            "log_tier2_trace",
            "enter_tier3_inflight",
            "clear_tier3_inflight",
            "persist_tier3_run",
            "log_human_override",
        )
        for method_name in port_methods:
            port_fn = getattr(TrajectoryLoggerPort, method_name)
            impl_fn = getattr(TrajectoryLogger, method_name)
            assert inspect.iscoroutinefunction(impl_fn)
            assert inspect.signature(impl_fn) == inspect.signature(port_fn)

        assert inspect.iscoroutinefunction(TrajectoryLogger.aclose)

    def test_default_and_explicit_root_dir_validation(self, tmp_path: Path) -> None:
        default_logger = TrajectoryLogger()
        expected_tail = DEFAULT_FOUNDATION_DATA_SUBDIR / "trajectories"
        assert default_logger._root_dir.is_absolute()
        assert default_logger._root_dir.parts[-len(expected_tail.parts) :] == expected_tail.parts

        explicit_str_logger = TrajectoryLogger(str(tmp_path / "custom_traj"))
        assert explicit_str_logger._root_dir == tmp_path / "custom_traj"

        with pytest.raises(OrchestratorConfigError):
            TrajectoryLogger(tmp_path / ".." / "escape")

        with pytest.raises(OrchestratorConfigError):
            TrajectoryLogger("D:relative_traj_store")

        occupied_file = tmp_path / "not_a_dir"
        occupied_file.write_text("file", encoding="utf-8")
        with pytest.raises(OrchestratorConfigError):
            TrajectoryLogger(occupied_file)

    def test_root_dir_reparse_point_rejected(self, tmp_path: Path) -> None:
        real_dir = tmp_path / "real_target"
        real_dir.mkdir()
        link_root = tmp_path / "link_root"
        _create_directory_junction_or_symlink(link_root, real_dir)

        with pytest.raises(OrchestratorConfigError):
            TrajectoryLogger(link_root)

        with pytest.raises(OrchestratorConfigError):
            TrajectoryLogger(link_root / "nested_child")


# =============================================================================
# 二、 在途崩溃标记与时间窗保护（AC-05.2 / M4-SYNC-03）
# =============================================================================


class TestTrajectoryLoggerInflightAndCrashWindow:
    """核验 Tier 3 在途标记登记、重启保留、时间窗故障注入与显式清除。"""

    @pytest.mark.asyncio
    async def test_inflight_enter_restart_and_explicit_clear(self, tmp_path: Path) -> None:
        logger = TrajectoryLogger(tmp_path)
        marker_1 = _make_marker(game_id="game_c", turn_number=3, batch_id="batch_first")
        marker_2 = _make_marker(game_id="game_c", turn_number=3, batch_id="batch_second")

        first_res = await logger.enter_tier3_inflight(marker_1)
        assert first_res is None

        # 同实例重入必须原样返回旧标记且不覆写
        second_res = await logger.enter_tier3_inflight(marker_2)
        assert second_res == marker_1

        # 全新重建实例（模拟进程崩溃重启）仍原样返回旧标记
        restarted_logger = TrajectoryLogger(tmp_path)
        third_res = await restarted_logger.enter_tier3_inflight(marker_2)
        assert third_res == marker_1

        # 显式清除后可重新登记，且重复清除幂等
        await restarted_logger.clear_tier3_inflight("game_c", 3)
        await restarted_logger.clear_tier3_inflight("game_c", 3)

        fourth_res = await restarted_logger.enter_tier3_inflight(marker_2)
        assert fourth_res is None

        await logger.aclose()
        await restarted_logger.aclose()

    @pytest.mark.asyncio
    async def test_persist_tier3_run_never_clears_inflight_marker_window(
        self, tmp_path: Path
    ) -> None:
        """时间窗故障注入必测项（AC-05.2 / M4-SYNC-03）：persist 后未 clear 前重启仍检测到未封口旧标记。"""
        logger = TrajectoryLogger(tmp_path)
        marker = _make_marker(game_id="game_win", turn_number=7, batch_id="batch_win_1")
        assert await logger.enter_tier3_inflight(marker) is None

        sample = _make_sample(record_id="rec_win_1", game_id="game_win", turn_number=7)
        step_ref = await logger.persist_tier3_run(
            "game_win",
            7,
            [{"step": 0, "action": "MOVE"}],
            [sample],
        )
        assert step_ref.startswith("t3log_t0007_")

        # 模拟 persist 后、Checkpoint 退出前进程崩溃并重建实例
        crashed_restart = TrajectoryLogger(tmp_path)
        retry_marker = _make_marker(game_id="game_win", turn_number=7, batch_id="batch_win_retry")
        detected = await crashed_restart.enter_tier3_inflight(retry_marker)
        assert detected == marker

        # 仅在显式 clear 后允许新登记
        await crashed_restart.clear_tier3_inflight("game_win", 7)
        assert await crashed_restart.enter_tier3_inflight(retry_marker) is None

        await logger.aclose()
        await crashed_restart.aclose()

    @pytest.mark.asyncio
    async def test_inflight_corrupted_file_and_invalid_args_rejected(self, tmp_path: Path) -> None:
        logger = TrajectoryLogger(tmp_path)

        with pytest.raises(OrchestratorConfigError):
            await logger.enter_tier3_inflight("not_a_marker")  # type: ignore[arg-type]
        with pytest.raises(OrchestratorConfigError):
            await logger.clear_tier3_inflight("CON", 1)
        with pytest.raises(OrchestratorConfigError):
            await logger.clear_tier3_inflight("game_ok", True)  # type: ignore[arg-type]
        with pytest.raises(OrchestratorConfigError):
            await logger.clear_tier3_inflight("game_ok", -1)

        inflight_path = (
            tmp_path / encode_game_dir_name("game_bad") / "inflight" / "turn_0002.inflight.json"
        )
        inflight_path.parent.mkdir(parents=True, exist_ok=True)
        inflight_path.write_text("{corrupt json", encoding="utf-8")

        with pytest.raises(OrchestratorConfigError):
            await logger.enter_tier3_inflight(_make_marker(game_id="game_bad", turn_number=2))

        await logger.aclose()


# =============================================================================
# 三、 persist_tier3_run 与 log_tier2_trace 幂等去重与派生字段保留（AC-05.3 / AC-05.4）
# =============================================================================


class TestTrajectoryLoggerPersistAndTier2Trace:
    """核验 Tier 3 外置落盘、JSONL 主键去重、派生字段保留及损坏文件拦截。"""

    @pytest.mark.asyncio
    async def test_persist_tier3_run_replay_preserves_derived_fields(self, tmp_path: Path) -> None:
        logger = TrajectoryLogger(tmp_path)
        s1 = _make_sample(
            record_id="rec_keep_1",
            game_id="game_dup",
            turn_number=4,
            unit_ref=101,
            state_features={"unit_hp": 80},
        )
        s2 = _make_sample(
            record_id="rec_keep_2",
            game_id="game_dup",
            turn_number=4,
            unit_ref=102,
            state_features={"unit_hp": 60},
        )

        ref1 = await logger.persist_tier3_run(
            "game_dup",
            4,
            [{"step": 0, "ok": True}, {"step": 1, "ok": True}],
            [s1, s2],
        )
        step_log_file = (
            tmp_path / encode_game_dir_name("game_dup") / "step_logs" / f"turn_0004_{ref1}.json"
        )
        assert step_log_file.is_file()
        step_log_data = json.loads(step_log_file.read_text(encoding="utf-8"))
        assert step_log_data["step_log_ref_id"] == ref1
        assert step_log_data["step_count"] == 2

        # 回填 Turn 5 结果并执行人类纠偏打标
        updated = await logger.backfill_turn_outcomes(
            "game_dup",
            5,
            [_make_snapshot(unit_id=101, short_code="U1", hp=90, max_hp=100, alive=True)],
        )
        assert updated == 2
        await logger.log_human_override(
            "game_dup",
            4,
            ["rec_keep_1"],
            "HUMAN_REJECT",
            "改为侧翼撤退",
        )

        # 重放原始提交（所有派生字段均为 None），必须零重复行且保留既有非空派生字段
        ref2 = await logger.persist_tier3_run("game_dup", 4, [{"step": 0}], [s1, s2])
        assert ref2 != ref1

        jev_path = tmp_path / encode_game_dir_name("game_dup") / "jev_samples.jsonl"
        rows = _read_jsonl(jev_path)
        assert len(rows) == 2
        by_id = {row["record_id"]: row for row in rows}
        assert by_id["rec_keep_1"]["survived_next_turn"] is True
        assert by_id["rec_keep_1"]["next_turn_hp_delta"] == 10
        assert by_id["rec_keep_1"]["outcome_score"] == 0.95
        assert by_id["rec_keep_1"]["human_override_label"] == "HUMAN_REJECT: 改为侧翼撤退"
        assert by_id["rec_keep_2"]["survived_next_turn"] is False
        assert by_id["rec_keep_2"]["outcome_score"] == -1.0

        await logger.aclose()

    @pytest.mark.asyncio
    async def test_persist_tier3_run_validation_and_empty_samples(self, tmp_path: Path) -> None:
        logger = TrajectoryLogger(tmp_path)

        # 空样本仅写步进明细，不创建空的 jev_samples.jsonl
        ref_id = await logger.persist_tier3_run("game_empty", 1, [{"step": 0}], [])
        assert ref_id.startswith("t3log_t0001_")
        assert not (tmp_path / encode_game_dir_name("game_empty") / "jev_samples.jsonl").exists()

        # game_id / turn_number 不一致与非法参数拦截
        wrong_game = _make_sample(record_id="r1", game_id="other_game", turn_number=1)
        with pytest.raises(OrchestratorConfigError):
            await logger.persist_tier3_run("game_empty", 1, [], [wrong_game])

        wrong_turn = _make_sample(record_id="r2", game_id="game_empty", turn_number=2)
        with pytest.raises(OrchestratorConfigError):
            await logger.persist_tier3_run("game_empty", 1, [], [wrong_turn])

        with pytest.raises(OrchestratorConfigError):
            await logger.persist_tier3_run("game_empty", 1, "not_seq", [])  # type: ignore[arg-type]

        with pytest.raises(OrchestratorConfigError):
            await logger.persist_tier3_run("game_empty", 1, [{"bad": object()}], [])

        await logger.aclose()

    @pytest.mark.asyncio
    async def test_log_tier2_trace_idempotent_and_preserves_override_label(
        self, tmp_path: Path
    ) -> None:
        logger = TrajectoryLogger(tmp_path)
        trace_v1 = _make_trace(trace_id="t2_001", game_id="game_t2", turn_number=6, replan_attempt=0)
        assert await logger.log_tier2_trace(trace_v1) == "t2_001"

        await logger.log_human_override(
            "game_t2",
            6,
            ["t2_001"],
            "CHIEF_REPLAN",
            "调整主力集火目标",
        )

        # 重放同 trace_id（human_override_label=None），须零重复且保留既有纠偏标签
        trace_v2 = _make_trace(trace_id="t2_001", game_id="game_t2", turn_number=6, replan_attempt=1)
        assert await logger.log_tier2_trace(trace_v2) == "t2_001"

        traces_path = tmp_path / encode_game_dir_name("game_t2") / "tier2_traces.jsonl"
        rows = _read_jsonl(traces_path)
        assert len(rows) == 1
        assert rows[0]["trace_id"] == "t2_001"
        assert rows[0]["replan_attempt"] == 1
        assert rows[0]["human_override_label"] == "CHIEF_REPLAN: 调整主力集火目标"

        await logger.aclose()

    @pytest.mark.asyncio
    async def test_corrupted_jsonl_raises_config_error(self, tmp_path: Path) -> None:
        logger = TrajectoryLogger(tmp_path)
        game_dir = tmp_path / encode_game_dir_name("game_corrupt")
        game_dir.mkdir(parents=True, exist_ok=True)

        # 1. 损坏 JSON 行
        (game_dir / "jev_samples.jsonl").write_text("{broken\n", encoding="utf-8")
        with pytest.raises(OrchestratorConfigError):
            await logger.persist_tier3_run(
                "game_corrupt",
                1,
                [],
                [_make_sample(record_id="r1", game_id="game_corrupt", turn_number=1)],
            )

        # 2. 合法 JSON 但 game_id 不匹配
        foreign_sample = _make_sample(record_id="r_foreign", game_id="other_game", turn_number=1)
        (game_dir / "jev_samples.jsonl").write_text(
            json.dumps(foreign_sample.model_dump(mode="json")) + "\n",
            encoding="utf-8",
        )
        with pytest.raises(OrchestratorConfigError):
            await logger.backfill_turn_outcomes("game_corrupt", 2, [])

        # 3. 损坏 tier2_traces.jsonl
        (game_dir / "tier2_traces.jsonl").write_text('{"invalid": true}\n', encoding="utf-8")
        with pytest.raises(OrchestratorConfigError):
            await logger.log_tier2_trace(_make_trace(trace_id="t1", game_id="game_corrupt", turn_number=1))

        await logger.aclose()


# =============================================================================
# 四、 backfill_turn_outcomes 防短码漂移与超大整数安全（AC-05.5）
# =============================================================================


class TestTrajectoryLoggerBackfillOutcomes:
    """核验 Turn N+1 幂等回填、稳定 unit_id 优先、短码歧义跳过与 10**400 精度安全。"""

    @pytest.mark.asyncio
    async def test_backfill_turn_zero_and_missing_file(self, tmp_path: Path) -> None:
        logger = TrajectoryLogger(tmp_path)
        assert await logger.backfill_turn_outcomes("game_bf0", 0, []) == 0
        assert await logger.backfill_turn_outcomes("game_bf0", 3, []) == 0

        # current_turn == 0 仍须先校验参数合法性
        with pytest.raises(OrchestratorConfigError):
            await logger.backfill_turn_outcomes("game_bf0", 0, ["bad"])  # type: ignore[list-item]
        with pytest.raises(OrchestratorConfigError):
            await logger.backfill_turn_outcomes("game_bf0", True, [])  # type: ignore[arg-type]
        with pytest.raises(OrchestratorConfigError):
            await logger.backfill_turn_outcomes("game_bf0", 1.5, [])  # type: ignore[arg-type]

        await logger.aclose()

    @pytest.mark.asyncio
    async def test_backfill_prevents_short_code_drift_and_skips_ambiguity(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        logger = TrajectoryLogger(tmp_path)
        # 1. unit_ref='U1' 但 state_features 携带稳定 unit_id=101；下回合 U1 被重分配给 unit_id=202
        s_drift = _make_sample(
            record_id="rec_drift",
            game_id="game_bf",
            turn_number=9,
            unit_ref="U1",
            state_features={"unit_id": 101, "unit_hp": 70},
        )
        # 2. 仅无整数 ID 时回退 short_code='U2'，命中唯一存活快照
        s_code_ok = _make_sample(
            record_id="rec_code_ok",
            game_id="game_bf",
            turn_number=9,
            unit_ref="U2",
            state_features={"unit_hp": 60.4},
        )
        # 3. 仅短码 'U_DUP' 且快照存在多条歧义，必须跳过并记脱敏告警
        s_ambiguous = _make_sample(
            record_id="rec_ambiguous",
            game_id="game_bf",
            turn_number=9,
            unit_ref="U_DUP",
            state_features={"unit_hp": 50},
        )
        # 4. 未知短码 'U_GONE' 视为阵亡
        s_missing = _make_sample(
            record_id="rec_missing",
            game_id="game_bf",
            turn_number=9,
            unit_ref="U_GONE",
            state_features={"unit_hp": 40},
        )
        # 5. 非目标回合（Turn 8）样本不得被 Turn 10 回填改动
        s_other_turn = _make_sample(
            record_id="rec_turn8",
            game_id="game_bf",
            turn_number=8,
            unit_ref="U2",
            state_features={"unit_hp": 50},
        )

        await logger.persist_tier3_run("game_bf", 8, [], [s_other_turn])
        await logger.persist_tier3_run(
            "game_bf",
            9,
            [],
            [s_drift, s_code_ok, s_ambiguous, s_missing],
        )

        snapshots = [
            _make_snapshot(unit_id=202, short_code="U1", hp=100, max_hp=100, alive=True),
            _make_snapshot(unit_id=303, short_code="U2", hp=85, max_hp=100, alive=True),
            _make_snapshot(unit_id=401, short_code="U_DUP", hp=90, max_hp=100, alive=True),
            _make_snapshot(unit_id=402, short_code="U_DUP", hp=70, max_hp=100, alive=True),
        ]

        with caplog.at_level(logging.WARNING, logger=traj_mod.__name__):
            updated = await logger.backfill_turn_outcomes("game_bf", 10, snapshots)

        # s_drift(阵亡) + s_code_ok(存活) + s_missing(阵亡) = 3；s_ambiguous 跳过不计数，s_other_turn 不属于 Turn 9
        assert updated == 3
        assert any("rec_ambiguous" in rec.message for rec in caplog.records)

        jev_path = tmp_path / encode_game_dir_name("game_bf") / "jev_samples.jsonl"
        by_id = {row["record_id"]: row for row in _read_jsonl(jev_path)}

        assert by_id["rec_drift"]["survived_next_turn"] is False
        assert by_id["rec_drift"]["outcome_score"] == -1.0
        assert by_id["rec_drift"]["next_turn_hp_delta"] is None

        assert by_id["rec_code_ok"]["survived_next_turn"] is True
        assert by_id["rec_code_ok"]["outcome_score"] == round(0.5 + 0.5 * (85 / 100), 4)
        assert by_id["rec_code_ok"]["next_turn_hp_delta"] == 85 - 60

        assert by_id["rec_ambiguous"]["survived_next_turn"] is None
        assert by_id["rec_ambiguous"]["outcome_score"] is None

        assert by_id["rec_missing"]["survived_next_turn"] is False
        assert by_id["rec_missing"]["outcome_score"] == -1.0

        assert by_id["rec_turn8"]["survived_next_turn"] is None

        # 重复调用（排除歧义快照仍保持歧义）幂等返回 0
        assert await logger.backfill_turn_outcomes("game_bf", 10, snapshots) == 0

        await logger.aclose()

    @pytest.mark.asyncio
    async def test_backfill_huge_int_unit_hp_no_overflow_and_exact_roundtrip(
        self, tmp_path: Path
    ) -> None:
        """AC-05.5 必测项：unit_hp = 10**400 免疫 OverflowError 且落盘重读精确断言差值。"""
        logger = TrajectoryLogger(tmp_path)
        huge_hp = 10**400
        s_huge = _make_sample(
            record_id="rec_huge",
            game_id="game_huge",
            turn_number=2,
            unit_ref=501,
            state_features={"unit_hp": huge_hp},
        )
        s_bool_hp = _make_sample(
            record_id="rec_bool_hp",
            game_id="game_huge",
            turn_number=2,
            unit_ref=502,
            state_features={"unit_hp": True},
        )
        s_dead_flag = _make_sample(
            record_id="rec_dead_flag",
            game_id="game_huge",
            turn_number=2,
            unit_ref=503,
            state_features={"unit_hp": 50},
        )
        await logger.persist_tier3_run("game_huge", 2, [], [s_huge, s_bool_hp, s_dead_flag])

        snap_huge = _make_snapshot(unit_id=501, short_code="U1", hp=73, max_hp=100, alive=True)
        snap_bool = _make_snapshot(unit_id=502, short_code="U2", hp=60, max_hp=100, alive=True)
        snap_dead = _make_snapshot(unit_id=503, short_code="U3", hp=0, max_hp=100, alive=False)

        updated = await logger.backfill_turn_outcomes(
            "game_huge",
            3,
            [snap_huge, snap_bool, snap_dead],
        )
        assert updated == 3

        jev_path = tmp_path / encode_game_dir_name("game_huge") / "jev_samples.jsonl"
        by_id = {row["record_id"]: row for row in _read_jsonl(jev_path)}

        assert by_id["rec_huge"]["survived_next_turn"] is True
        assert by_id["rec_huge"]["outcome_score"] == round(0.5 + 0.5 * (73 / 100), 4)
        assert by_id["rec_huge"]["next_turn_hp_delta"] == snap_huge.hp - huge_hp

        assert by_id["rec_bool_hp"]["survived_next_turn"] is True
        assert by_id["rec_bool_hp"]["next_turn_hp_delta"] is None

        assert by_id["rec_dead_flag"]["survived_next_turn"] is False
        assert by_id["rec_dead_flag"]["outcome_score"] == -1.0
        assert by_id["rec_dead_flag"]["next_turn_hp_delta"] is None

        await logger.aclose()


# =============================================================================
# 五、 log_human_override 幂等双写（AC-05.6）
# =============================================================================


class TestTrajectoryLoggerHumanOverride:
    """核验人类纠偏先回写样本/轨迹标签、后幂等写入 overrides.jsonl。"""

    @pytest.mark.asyncio
    async def test_log_human_override_updates_both_files_and_is_idempotent(
        self, tmp_path: Path
    ) -> None:
        logger = TrajectoryLogger(tmp_path)
        s_hit = _make_sample(record_id="rec_hit", game_id="game_ov", turn_number=3)
        s_other = _make_sample(record_id="rec_other", game_id="game_ov", turn_number=3)
        t_hit = _make_trace(trace_id="trace_hit", game_id="game_ov", turn_number=3)
        t_other = _make_trace(trace_id="trace_other", game_id="game_ov", turn_number=3)

        await logger.persist_tier3_run("game_ov", 3, [], [s_hit, s_other])
        await logger.log_tier2_trace(t_hit)
        await logger.log_tier2_trace(t_other)

        await logger.log_human_override(
            "game_ov",
            3,
            ["rec_hit", "trace_hit", "rec_hit"],
            "  URGENT_OVERRIDE ",
            " 改为优先防守主城 ",
        )
        # 调换目标 ID 顺序重复调用，必须保持同一确定性 override_id 且零重复行
        await logger.log_human_override(
            "game_ov",
            3,
            ["trace_hit", "rec_hit"],
            "URGENT_OVERRIDE",
            "改为优先防守主城",
        )

        expected_label = "URGENT_OVERRIDE: 改为优先防守主城"
        game_dir = tmp_path / encode_game_dir_name("game_ov")

        jev_by_id = {row["record_id"]: row for row in _read_jsonl(game_dir / "jev_samples.jsonl")}
        assert jev_by_id["rec_hit"]["human_override_label"] == expected_label
        assert jev_by_id["rec_other"]["human_override_label"] is None

        t2_by_id = {row["trace_id"]: row for row in _read_jsonl(game_dir / "tier2_traces.jsonl")}
        assert t2_by_id["trace_hit"]["human_override_label"] == expected_label
        assert t2_by_id["trace_other"]["human_override_label"] is None

        overrides = _read_jsonl(game_dir / "overrides.jsonl")
        assert len(overrides) == 1
        assert overrides[0]["override_id"].startswith("ovr_")
        assert len(overrides[0]["override_id"]) == 4 + 16
        assert overrides[0]["target_record_ids"] == ["rec_hit", "trace_hit"]
        assert overrides[0]["human_override_label"] == expected_label

        await logger.aclose()

    @pytest.mark.asyncio
    async def test_log_human_override_invalid_args_rejected(self, tmp_path: Path) -> None:
        logger = TrajectoryLogger(tmp_path)

        with pytest.raises(OrchestratorConfigError):
            await logger.log_human_override("game_ov", 1, [], "REASON", "summary")
        with pytest.raises(OrchestratorConfigError):
            await logger.log_human_override("game_ov", 1, ["  "], "REASON", "summary")
        with pytest.raises(OrchestratorConfigError):
            await logger.log_human_override("game_ov", 1, "rec_1", "REASON", "summary")
        with pytest.raises(OrchestratorConfigError):
            await logger.log_human_override("game_ov", 1, ["rec_1"], "   ", "summary")
        with pytest.raises(OrchestratorConfigError):
            await logger.log_human_override("game_ov", 1, ["rec_1"], "REASON", 123)  # type: ignore[arg-type]

        await logger.aclose()


# =============================================================================
# 六、 aclose() 排空、失败隔离、取消保护、大小写隔离与错位占位（AC-05.7 / AC-01）
# =============================================================================


class TestTrajectoryLoggerLifecycleAndIsolation:
    """核验关闭排空、首条失败隔离、等待者取消、外层取消锁序与物理目录安全。"""

    @pytest.mark.asyncio
    async def test_aclose_drains_queued_writes_and_blocks_subsequent_calls(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        logger = TrajectoryLogger(tmp_path)
        entered_first = threading.Event()
        release_first = threading.Event()
        real_atomic_write_text = traj_mod.atomic_write_text
        call_count = 0

        def _slow_first_write(path: Path, content: str, *, encoding: str = "utf-8") -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                entered_first.set()
                assert release_first.wait(timeout=5.0)
            real_atomic_write_text(path, content, encoding=encoding)

        monkeypatch.setattr(traj_mod, "atomic_write_text", _slow_first_write)

        t1 = asyncio.create_task(
            logger.log_tier2_trace(_make_trace(trace_id="q1", game_id="game_q", turn_number=1))
        )
        await asyncio.to_thread(entered_first.wait, 5.0)

        t2 = asyncio.create_task(
            logger.log_tier2_trace(_make_trace(trace_id="q2", game_id="game_q", turn_number=1))
        )
        await asyncio.sleep(0.02)

        close_task = asyncio.create_task(logger.aclose())
        await asyncio.sleep(0.02)

        # 关闭标记已同步生效，新请求立即被拒
        with pytest.raises(OrchestratorConfigError):
            await logger.log_tier2_trace(_make_trace(trace_id="q3", game_id="game_q", turn_number=1))

        release_first.set()
        await close_task
        assert await t1 == "q1"
        assert await t2 == "q2"

        rows = _read_jsonl(tmp_path / encode_game_dir_name("game_q") / "tier2_traces.jsonl")
        assert [row["trace_id"] for row in rows] == ["q1", "q2"]

        # 关闭后全部 6 个端口方法均抛 OrchestratorConfigError；aclose() 幂等可重复调用
        await logger.aclose()
        with pytest.raises(OrchestratorConfigError):
            await logger.enter_tier3_inflight(_make_marker(game_id="game_q", turn_number=1))
        with pytest.raises(OrchestratorConfigError):
            await logger.clear_tier3_inflight("game_q", 1)
        with pytest.raises(OrchestratorConfigError):
            await logger.persist_tier3_run("game_q", 1, [], [])
        with pytest.raises(OrchestratorConfigError):
            await logger.backfill_turn_outcomes("game_q", 2, [])
        with pytest.raises(OrchestratorConfigError):
            await logger.log_human_override("game_q", 1, ["q1"], "REASON", "summary")

    @pytest.mark.asyncio
    async def test_aclose_isolates_first_write_oserror_and_drains_remaining(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """AC-05.7 必测项：首条写入抛 OSError 失败且后续仍在排队时，aclose() 完成后后续写入已成功落盘。"""
        logger = TrajectoryLogger(tmp_path)
        entered_first = threading.Event()
        release_first = threading.Event()
        real_atomic_write_text = traj_mod.atomic_write_text
        attempt = 0

        def _fail_first_then_succeed(path: Path, content: str, *, encoding: str = "utf-8") -> None:
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                entered_first.set()
                assert release_first.wait(timeout=5.0)
                raise OSError("simulated disk write failure")
            real_atomic_write_text(path, content, encoding=encoding)

        monkeypatch.setattr(traj_mod, "atomic_write_text", _fail_first_then_succeed)

        t1 = asyncio.create_task(
            logger.log_tier2_trace(_make_trace(trace_id="fail_1", game_id="game_err", turn_number=1))
        )
        await asyncio.to_thread(entered_first.wait, 5.0)

        t2 = asyncio.create_task(
            logger.log_tier2_trace(_make_trace(trace_id="ok_2", game_id="game_err", turn_number=1))
        )
        await asyncio.sleep(0.02)

        close_task = asyncio.create_task(logger.aclose())
        await asyncio.sleep(0.02)
        release_first.set()

        # aclose() 消费隔离首条异常并正常返回
        await close_task

        with pytest.raises(OSError, match="simulated disk write failure"):
            await t1
        assert await t2 == "ok_2"

        rows = _read_jsonl(tmp_path / encode_game_dir_name("game_err") / "tier2_traces.jsonl")
        assert [row["trace_id"] for row in rows] == ["ok_2"]

    @pytest.mark.asyncio
    async def test_cancel_aclose_waiter_does_not_abort_drain_and_rejoin_succeeds(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        logger = TrajectoryLogger(tmp_path)
        entered = threading.Event()
        release = threading.Event()
        real_atomic_write_text = traj_mod.atomic_write_text

        def _blocked_write(path: Path, content: str, *, encoding: str = "utf-8") -> None:
            entered.set()
            assert release.wait(timeout=5.0)
            real_atomic_write_text(path, content, encoding=encoding)

        monkeypatch.setattr(traj_mod, "atomic_write_text", _blocked_write)

        write_task = asyncio.create_task(
            logger.log_tier2_trace(_make_trace(trace_id="shield_1", game_id="game_sh", turn_number=1))
        )
        await asyncio.to_thread(entered.wait, 5.0)

        waiter_1 = asyncio.create_task(logger.aclose())
        await asyncio.sleep(0.02)
        waiter_1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter_1

        # 后台排空任务不受取消影响，重调 aclose() 可安全汇合
        waiter_2 = asyncio.create_task(logger.aclose())
        release.set()
        await waiter_2
        assert await write_task == "shield_1"

        rows = _read_jsonl(tmp_path / encode_game_dir_name("game_sh") / "tier2_traces.jsonl")
        assert [row["trace_id"] for row in rows] == ["shield_1"]

    @pytest.mark.asyncio
    async def test_outer_write_cancellation_preserves_lock_ordering(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """AC-01.4 / AC-05.7：取消外层写入等待协程不提前放锁，后续重写不会被前序线程覆盖。"""
        logger = TrajectoryLogger(tmp_path)
        entered_first = threading.Event()
        release_first = threading.Event()
        real_atomic_write_text = traj_mod.atomic_write_text
        call_idx = 0

        def _gated_write(path: Path, content: str, *, encoding: str = "utf-8") -> None:
            nonlocal call_idx
            call_idx += 1
            if call_idx == 1:
                entered_first.set()
                assert release_first.wait(timeout=5.0)
            real_atomic_write_text(path, content, encoding=encoding)

        monkeypatch.setattr(traj_mod, "atomic_write_text", _gated_write)

        first_trace = _make_trace(trace_id="same_id", game_id="game_ord", turn_number=1, replan_attempt=1)
        second_trace = _make_trace(trace_id="same_id", game_id="game_ord", turn_number=1, replan_attempt=2)

        t1 = asyncio.create_task(logger.log_tier2_trace(first_trace))
        await asyncio.to_thread(entered_first.wait, 5.0)

        t1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t1

        # 立即发起第二次写入，必须排队等待前序工作线程持锁完成后再执行
        t2 = asyncio.create_task(logger.log_tier2_trace(second_trace))
        await asyncio.sleep(0.02)
        assert not t2.done()

        release_first.set()
        assert await t2 == "same_id"

        rows = _read_jsonl(tmp_path / encode_game_dir_name("game_ord") / "tier2_traces.jsonl")
        assert len(rows) == 1
        assert rows[0]["replan_attempt"] == 2

        await logger.aclose()

    @pytest.mark.asyncio
    async def test_windows_case_variant_game_ids_concurrent_and_restart_isolation(
        self, tmp_path: Path
    ) -> None:
        logger = TrajectoryLogger(tmp_path)
        pairs = (
            ("GameA", "gamea"),
            ("AbcdefghIJklMnOpQrStuvWX", "AbCDEFGHiJkLMNopqRStUvwx"),
        )

        for left_id, right_id in pairs:
            assert encode_game_dir_name(left_id) != encode_game_dir_name(right_id)
            await asyncio.gather(
                logger.persist_tier3_run(
                    left_id,
                    2,
                    [{"side": "left"}],
                    [_make_sample(record_id="shared_rec", game_id=left_id, turn_number=2)],
                ),
                logger.persist_tier3_run(
                    right_id,
                    2,
                    [{"side": "right"}],
                    [_make_sample(record_id="shared_rec", game_id=right_id, turn_number=2)],
                ),
            )

        await logger.aclose()

        # 重建实例后交叉验证两个变体完全隔离
        restarted = TrajectoryLogger(tmp_path)
        for left_id, right_id in pairs:
            left_rows = _read_jsonl(tmp_path / encode_game_dir_name(left_id) / "jev_samples.jsonl")
            right_rows = _read_jsonl(tmp_path / encode_game_dir_name(right_id) / "jev_samples.jsonl")
            assert len(left_rows) == 1 and left_rows[0]["game_id"] == left_id
            assert len(right_rows) == 1 and right_rows[0]["game_id"] == right_id

            # 仅对 left_id 执行回填，不影响 right_id
            assert await restarted.backfill_turn_outcomes(left_id, 3, []) == 1
            right_after = _read_jsonl(tmp_path / encode_game_dir_name(right_id) / "jev_samples.jsonl")
            assert right_after[0]["survived_next_turn"] is None

        await restarted.aclose()

    @pytest.mark.asyncio
    async def test_misplaced_file_dir_placeholders_and_game_dir_reparse_rejected(
        self, tmp_path: Path
    ) -> None:
        logger = TrajectoryLogger(tmp_path)

        # 1. game_dir 被文件占位
        g1_dir = tmp_path / encode_game_dir_name("g_file_block")
        g1_dir.write_text("occupied", encoding="utf-8")
        with pytest.raises(OrchestratorConfigError):
            await logger.log_tier2_trace(_make_trace(game_id="g_file_block"))

        # 2. step_logs / inflight 被文件占位
        g2_dir = tmp_path / encode_game_dir_name("g_sub_block")
        g2_dir.mkdir(parents=True)
        (g2_dir / "step_logs").write_text("occupied", encoding="utf-8")
        with pytest.raises(OrchestratorConfigError):
            await logger.persist_tier3_run("g_sub_block", 1, [], [])
        (g2_dir / "step_logs").unlink()

        (g2_dir / "inflight").write_text("occupied", encoding="utf-8")
        with pytest.raises(OrchestratorConfigError):
            await logger.enter_tier3_inflight(_make_marker(game_id="g_sub_block", turn_number=1))
        (g2_dir / "inflight").unlink()

        # 3. JSONL / inflight 目标文件被目录占位
        (g2_dir / "jev_samples.jsonl").mkdir()
        with pytest.raises(OrchestratorConfigError):
            await logger.backfill_turn_outcomes("g_sub_block", 2, [])
        (g2_dir / "jev_samples.jsonl").rmdir()

        (g2_dir / "tier2_traces.jsonl").mkdir()
        with pytest.raises(OrchestratorConfigError):
            await logger.log_tier2_trace(_make_trace(game_id="g_sub_block"))
        (g2_dir / "tier2_traces.jsonl").rmdir()

        (g2_dir / "overrides.jsonl").mkdir()
        with pytest.raises(OrchestratorConfigError):
            await logger.log_human_override("g_sub_block", 1, ["r1"], "REASON", "summary")
        (g2_dir / "overrides.jsonl").rmdir()

        inflight_as_dir = g2_dir / "inflight" / "turn_0001.inflight.json"
        inflight_as_dir.mkdir(parents=True)
        with pytest.raises(OrchestratorConfigError):
            await logger.enter_tier3_inflight(_make_marker(game_id="g_sub_block", turn_number=1))
        with pytest.raises(OrchestratorConfigError):
            await logger.clear_tier3_inflight("g_sub_block", 1)

        # 4. game_dir 为 Junction / Symlink
        external_dir = tmp_path / "external_real"
        external_dir.mkdir()
        g3_link = tmp_path / encode_game_dir_name("g_link_block")
        _create_directory_junction_or_symlink(g3_link, external_dir)
        with pytest.raises(OrchestratorConfigError):
            await logger.log_tier2_trace(_make_trace(game_id="g_link_block"))

        await logger.aclose()

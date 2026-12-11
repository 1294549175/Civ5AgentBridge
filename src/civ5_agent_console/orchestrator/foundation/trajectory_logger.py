"""在线蒸馏轨迹采集、Turn `N+1` 回填与 Tier 3 崩溃防重放在途标记实现（`TrajectoryLogger`）。

模块职责：
    实现 `TrajectoryLoggerPort` 全部 6 个异步端口方法及幂等异步关闭方法 `aclose()`，负责：
    1. `enter_tier3_inflight` / `clear_tier3_inflight`：在 `<trajectories_root>/<game_dir>/inflight/`
       原子管理 Tier 3 写循环在途崩溃标记，未封口前重复进入原样返回旧标记且绝不覆写；
    2. `persist_tier3_run`：将 Tier 3 步进明细原子外置至 `step_logs/`，按 `record_id` 幂等去重
       原子重写 `jev_samples.jsonl`（保留既有非空回填与纠偏派生字段），且严格遵守 `M4-SYNC-03`
       边界绝不提前删除在途标记；
    3. `log_tier2_trace`：按 `trace_id` 幂等去重原子重写 `tier2_traces.jsonl`（保留既有非空纠偏标签）；
    4. `backfill_turn_outcomes`：针对 `turn_number == current_turn - 1` 且尚未回填的样本执行
       防短码漂移（稳定整数 `unit_id` 优先）与大整数安全（免疫 `10**400` 溢出）的幂等回填；
    5. `log_human_override`：按先回写 `jev_samples.jsonl` / `tier2_traces.jsonl` 纠偏标签、
       后按确定性 `override_id` 幂等写入 `overrides.jsonl` 的顺序执行原子双写；
    6. `aclose`：通过 `ManagedLockedIoExecutor.aclose_and_drain` 同步封锁新写入并共享排空全部在途任务。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R07 / M4-R08 / P4-D1 / P4-D3 / AC-01 / AC-02 / AC-05）：
    - 仅依赖 Python 标准库（严禁 `importlib`）、`pydantic`、`civ5_agent_console.schemas.{jev,orchestrator}`、
      `civ5_agent_console.orchestrator.ports` 与同包 `._storage`；
    - 严禁导入 `llm_gateway`、`mcp`、`langgraph`、`PIL`、`textual` 或兄弟编排子包；
    - 严禁调用 `print()`、直接访问 `sys.stdout`、使用动态导入或引入《文明 5》硬编码规则耦合。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import logging
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from civ5_agent_console.orchestrator.ports import (
    OrchestratorConfigError,
    redact_orchestrator_secrets,
)
from civ5_agent_console.schemas.jev import (
    JevStepTrajectoryDTO,
    Tier2TraceRecordDTO,
    Tier3InFlightMarkerDTO,
)
from civ5_agent_console.schemas.orchestrator import UnitSurvivalSnapshotDTO

from ._storage import (
    ManagedLockedIoExecutor,
    atomic_write_json,
    atomic_write_text,
    encode_game_dir_name,
    ensure_contained_path,
    resolve_foundation_root,
    utc_now_iso,
    validate_safe_game_id,
    validate_safe_turn_number,
    validate_strict_int,
)

logger = logging.getLogger(__name__)

# 重放同 record_id 的 JevStepTrajectoryDTO 时必须保留的既有非空派生字段集合
_JEV_DERIVED_FIELDS: tuple[str, ...] = (
    "survived_next_turn",
    "next_turn_hp_delta",
    "outcome_score",
    "human_override_label",
)


@dataclass(frozen=True, slots=True)
class _GameTrajectoryPaths:
    """单对局轨迹持久化所需的全部受控物理路径集合。

    原因：
        集中封装路径解析与错位占位校验结果，避免在 6 个异步方法中散落重复的路径拼接逻辑。
    """

    game_dir: Path
    step_logs_dir: Path
    inflight_dir: Path
    jev_samples_path: Path
    tier2_traces_path: Path
    overrides_path: Path


def _is_strict_int(value: Any) -> bool:
    """判断值是否为非布尔严格整数（`isinstance(value, int) and not isinstance(value, bool)`）。

    原因：
        Python 中 `bool` 继承自 `int`，在实体 `unit_id` 解析与 `unit_hp` 差值计算中必须显式排除布尔值。
    """
    return isinstance(value, int) and not isinstance(value, bool)


def _is_non_text_sequence(value: Any) -> bool:
    """判断对象是否为非文本/非字节序列（避免将 `str`/`bytes` 误当序列逐字符遍历）。

    原因：
        `str`、`bytes` 与 `bytearray` 均属于 `collections.abc.Sequence`，
        在校验 `step_details`、`jev_samples`、`survival_snapshot` 与 `target_record_ids` 时需显式拦截。
    """
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))


def _ensure_dir_ready(target_dir: Path, label: str) -> None:
    """确保目标目录已存在，并将目录创建阶段的占位/权限错误统一转为 `OrchestratorConfigError`。

    原因：
        将目录创建期因文件占位或权限引发的 `FileExistsError`/`NotADirectoryError`/`PermissionError`
        转为明确的领域配置异常，同时保留实际文件写入阶段 `atomic_write_*` 的底层 `OSError` 原样透传语义。
    """
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, NotADirectoryError, PermissionError) as exc:
        raise OrchestratorConfigError(
            f"无法创建{label}目录: {target_dir}",
            details={"dir": str(target_dir), "error": str(exc)},
        ) from exc


def _merge_jev_sample(
    existing: JevStepTrajectoryDTO,
    incoming: JevStepTrajectoryDTO,
) -> JevStepTrajectoryDTO:
    """按 `record_id` 合并新旧 `JevStepTrajectoryDTO`，保留已落盘记录的全部非空派生字段。

    做什么：
        以 `incoming` 的深拷贝为基础，逐项检查 `existing` 的 4 个派生字段
        （`survived_next_turn`、`next_turn_hp_delta`、`outcome_score`、`human_override_label`）；
        若旧记录已有非空值则原样保留，防止重放原始提交擦除已完成的回填或人类纠偏标注。

    为什么这么做（AC-05.3）：
        Tier 3 批次重试或崩溃恢复重放同一 `record_id` 时，必须保证既不产生重复行，也不丢失后置派生标签。
    """
    preserved_updates: dict[str, Any] = {}
    for field_name in _JEV_DERIVED_FIELDS:
        existing_val = getattr(existing, field_name)
        if existing_val is not None:
            preserved_updates[field_name] = existing_val
    if preserved_updates:
        return incoming.model_copy(deep=True, update=preserved_updates)
    return incoming.model_copy(deep=True)


def _merge_tier2_trace(
    existing: Tier2TraceRecordDTO,
    incoming: Tier2TraceRecordDTO,
) -> Tier2TraceRecordDTO:
    """按 `trace_id` 合并新旧 `Tier2TraceRecordDTO`，保留已落盘记录的非空人类纠偏标签。

    为什么这么做（AC-05.4）：
        防止重放同 `trace_id` 的参谋长轨迹提交覆盖 `log_human_override` 已打上的 `human_override_label`。
    """
    if existing.human_override_label is not None:
        return incoming.model_copy(
            deep=True,
            update={"human_override_label": existing.human_override_label},
        )
    return incoming.model_copy(deep=True)


def _serialize_jsonl_payloads(payloads: Sequence[Mapping[str, Any]]) -> str:
    """将结构化字典序列序列化为紧凑单行 JSONL 文本（每条记录末尾换行）。

    原因：
        使用 Python 原生 `json.dumps` 序列化可原生支持任意精度大整数（如 `10**400` 差值）且
        保持单行紧凑格式，配合 `atomic_write_text` 实现整文件无半行原子落盘。
    """
    if not payloads:
        return ""
    lines = [
        json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        for item in payloads
    ]
    return "\n".join(lines) + "\n"


def _compute_next_turn_hp_delta(
    prev_hp: Any,
    current_hp: int,
) -> int | None:
    """按类型分支安全计算下回合血量变化差值 `current_hp - prev_hp`。

    做什么：
        1. 若 `prev_hp` 为非布尔 `int`，直接执行 Python 任意精度整数减法 `current_hp - prev_hp`
           （绝不调用 `float()` 或 `math.isfinite()`，免疫如 `10**400` 超大整数溢出）；
        2. 若 `prev_hp` 为 `float`，先校验 `math.isfinite(prev_hp)` 再计算 `current_hp - int(round(prev_hp))`；
        3. 其他类型（如 `None`、`bool`、`str` 或非有限浮点）返回 `None`。

    为什么这么做（AC-05.5）：
        `state_features` 属于开放标量字典，直接对超大整数调用 `math.isfinite` 会触发 `OverflowError`；
        按精确类型分流可兼顾任意精度整数精确落盘与浮点有限性护栏。
    """
    if _is_strict_int(prev_hp):
        return current_hp - prev_hp
    if isinstance(prev_hp, float):
        if not math.isfinite(prev_hp):
            return None
        return current_hp - int(round(prev_hp))
    return None


def _compute_deterministic_override_id(
    game_id: str,
    turn_number: int,
    sorted_target_ids: list[str],
    clean_reason: str,
    clean_summary: str,
) -> str:
    """基于规范化 JSON 载荷的 SHA-256 前 16 位生成确定性人类纠偏审计 ID。

    原因（AC-05.6）：
        相同对局、回合、目标记录集合、原因与替代摘要重复提交时生成相同 `override_id`，
        支撑 `overrides.jsonl` 幂等去重重写且零重复审计行。
    """
    canonical = json.dumps(
        {
            "game_id": game_id,
            "turn_number": turn_number,
            "target_record_ids": sorted_target_ids,
            "override_reason": clean_reason,
            "replacement_summary": clean_summary,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"ovr_{digest}"


class TrajectoryLogger:
    """在线蒸馏轨迹采集、Turn `N+1` 回填与崩溃防重放在途标记本地存储实现。

    做什么：
        实现 `TrajectoryLoggerPort` 全部 6 个异步方法与幂等异步 `aclose()`：
        - 按可逆无碰撞纯小写 Base32 目录名 `<root_dir>/<game_dir>/` 物理隔离各对局轨迹；
        - 所有读写与回填操作均按原始 `game_id` 经 `ManagedLockedIoExecutor.run_locked` 串行化，
          关闭时通过 `aclose_and_drain` 封锁新请求并排空全部在途写入；
        - 全部 JSONL 文件采用读入校验、主键幂等去重合并、整文件原子替换协议落盘。

    为什么这么做（P4-D1 / P4-D3 / M4-R07 / M4-SYNC-03 / AC-05）：
        将重型步进明细与蒸馏样本移出 LangGraph Checkpoint，消除崩溃半行、重复写入、
        短码跨回合漂移与提前清除在途标记导致的高危队列重放风险。
    """

    def __init__(self, root_dir: Path | str | None = None) -> None:
        """初始化 `TrajectoryLogger` 并校验存储根目录的路径与重解析点安全性。

        参数：
            root_dir: 可选显式存储根目录；未提供时默认使用 `<repo_root>/data/m4_foundation/trajectories`。
        """
        if root_dir is None:
            resolved_root = resolve_foundation_root(None, subdir="trajectories")
        else:
            resolved_root = resolve_foundation_root(root_dir)
        ensure_contained_path(resolved_root, resolved_root)
        if resolved_root.exists() and not resolved_root.is_dir():
            raise OrchestratorConfigError(
                f"轨迹存储根目录已被非目录文件占用: {resolved_root}",
                details={"root_dir": str(resolved_root)},
            )
        self._root_dir: Path = resolved_root
        self._io: ManagedLockedIoExecutor = ManagedLockedIoExecutor()
        self._closed: bool = False

    def _ensure_open(self) -> None:
        """同步校验实例尚未关闭；若已关闭则立即抛出 `OrchestratorConfigError`。

        原因：
            作为 `ManagedLockedIoExecutor.run_locked` 的 `check_open` 同步门禁，确保 `aclose()` 标记关闭后
            绝不接受任何新的轨迹读写或回填请求。
        """
        if self._closed:
            raise OrchestratorConfigError(
                "TrajectoryLogger 已关闭，拒绝接受新的轨迹操作",
                code="TRAJECTORY_LOGGER_CLOSED",
            )

    def _mark_closed(self) -> None:
        """同步将关闭标志置为 `True`，供 `ManagedLockedIoExecutor.aclose_and_drain` 在首个 await 前调用。"""
        self._closed = True

    def _resolve_game_paths_sync(self, validated_game_id: str) -> _GameTrajectoryPaths:
        """校验并返回指定对局全部受控轨迹存储路径，拦截符号链接、重解析点与目录/文件错位占位。

        原因（AC-01 / AC-05）：
            在每次读写前统一核验根目录、对局目录、`step_logs/`、`inflight/` 均为目录（若已存在），
            且 `jev_samples.jsonl`、`tier2_traces.jsonl`、`overrides.jsonl` 不为目录，阻断路径逃逸与占位污染。
        """
        safe_root = ensure_contained_path(self._root_dir, self._root_dir)
        if safe_root.exists() and not safe_root.is_dir():
            raise OrchestratorConfigError(
                f"轨迹存储根目录已被非目录文件占用: {safe_root}",
                details={"root_dir": str(safe_root)},
            )

        game_dir = ensure_contained_path(
            self._root_dir,
            self._root_dir / encode_game_dir_name(validated_game_id),
        )
        if game_dir.exists() and not game_dir.is_dir():
            raise OrchestratorConfigError(
                f"对局轨迹目录已被非目录文件占用: {game_dir}",
                details={"game_dir": str(game_dir)},
            )

        step_logs_dir = ensure_contained_path(self._root_dir, game_dir / "step_logs")
        if step_logs_dir.exists() and not step_logs_dir.is_dir():
            raise OrchestratorConfigError(
                f"Tier 3 步进明细目录已被非目录文件占用: {step_logs_dir}",
                details={"step_logs_dir": str(step_logs_dir)},
            )

        inflight_dir = ensure_contained_path(self._root_dir, game_dir / "inflight")
        if inflight_dir.exists() and not inflight_dir.is_dir():
            raise OrchestratorConfigError(
                f"Tier 3 在途标记目录已被非目录文件占用: {inflight_dir}",
                details={"inflight_dir": str(inflight_dir)},
            )

        jev_samples_path = ensure_contained_path(self._root_dir, game_dir / "jev_samples.jsonl")
        if jev_samples_path.is_dir():
            raise OrchestratorConfigError(
                f"Jev 样本文件路径已被目录占用: {jev_samples_path}",
                details={"jev_samples_path": str(jev_samples_path)},
            )

        tier2_traces_path = ensure_contained_path(self._root_dir, game_dir / "tier2_traces.jsonl")
        if tier2_traces_path.is_dir():
            raise OrchestratorConfigError(
                f"Tier 2 轨迹文件路径已被目录占用: {tier2_traces_path}",
                details={"tier2_traces_path": str(tier2_traces_path)},
            )

        overrides_path = ensure_contained_path(self._root_dir, game_dir / "overrides.jsonl")
        if overrides_path.is_dir():
            raise OrchestratorConfigError(
                f"人类纠偏审计文件路径已被目录占用: {overrides_path}",
                details={"overrides_path": str(overrides_path)},
            )

        return _GameTrajectoryPaths(
            game_dir=game_dir,
            step_logs_dir=step_logs_dir,
            inflight_dir=inflight_dir,
            jev_samples_path=jev_samples_path,
            tier2_traces_path=tier2_traces_path,
            overrides_path=overrides_path,
        )

    def _read_jsonl_raw_rows_sync(
        self,
        file_path: Path,
        *,
        file_label: str,
    ) -> list[tuple[int, Any]]:
        """安全读取 JSONL 文件并解析每条非空行为 `(line_no, parsed_obj)` 列表。

        原因：
            统一拦截路径错位、解码损坏与 JSON 语法错误并转为 `OrchestratorConfigError`，
            避免半残损坏文件静默污染后续原子重写。
        """
        safe_path = ensure_contained_path(self._root_dir, file_path)
        if safe_path.is_dir():
            raise OrchestratorConfigError(
                f"{file_label}路径已被目录占用: {safe_path}",
                details={"path": str(safe_path)},
            )
        if not safe_path.exists():
            return []

        try:
            content = safe_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise OrchestratorConfigError(
                f"读取{file_label}失败: {safe_path}",
                details={"path": str(safe_path), "error": str(exc)},
            ) from exc

        rows: list[tuple[int, Any]] = []
        for line_no, raw_line in enumerate(content.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
            except ValueError as exc:
                raise OrchestratorConfigError(
                    f"{file_label}第 {line_no} 行 JSON 损坏: {safe_path}",
                    details={"path": str(safe_path), "line_no": line_no, "error": str(exc)},
                ) from exc
            rows.append((line_no, parsed))
        return rows

    def _read_jev_samples_sync(
        self,
        jev_samples_path: Path,
        validated_game_id: str,
    ) -> list[JevStepTrajectoryDTO]:
        """读取并强校验 `jev_samples.jsonl` 中的全部 `JevStepTrajectoryDTO` 记录。"""
        rows = self._read_jsonl_raw_rows_sync(jev_samples_path, file_label="Jev 样本文件")
        samples: list[JevStepTrajectoryDTO] = []
        for line_no, parsed in rows:
            try:
                sample = JevStepTrajectoryDTO.model_validate(parsed)
            except ValidationError as exc:
                raise OrchestratorConfigError(
                    f"Jev 样本文件第 {line_no} 行校验失败: {jev_samples_path}",
                    details={"path": str(jev_samples_path), "line_no": line_no, "error": str(exc)},
                ) from exc
            if sample.game_id != validated_game_id:
                raise OrchestratorConfigError(
                    f"Jev 样本文件第 {line_no} 行 game_id 与目标对局不一致",
                    details={
                        "path": str(jev_samples_path),
                        "line_no": line_no,
                        "expected_game_id": validated_game_id,
                        "actual_game_id": sample.game_id,
                    },
                )
            samples.append(sample)
        return samples

    def _read_tier2_traces_sync(
        self,
        tier2_traces_path: Path,
        validated_game_id: str,
    ) -> list[Tier2TraceRecordDTO]:
        """读取并强校验 `tier2_traces.jsonl` 中的全部 `Tier2TraceRecordDTO` 记录。"""
        rows = self._read_jsonl_raw_rows_sync(tier2_traces_path, file_label="Tier 2 轨迹文件")
        traces: list[Tier2TraceRecordDTO] = []
        for line_no, parsed in rows:
            try:
                trace = Tier2TraceRecordDTO.model_validate(parsed)
            except ValidationError as exc:
                raise OrchestratorConfigError(
                    f"Tier 2 轨迹文件第 {line_no} 行校验失败: {tier2_traces_path}",
                    details={"path": str(tier2_traces_path), "line_no": line_no, "error": str(exc)},
                ) from exc
            if trace.game_id != validated_game_id:
                raise OrchestratorConfigError(
                    f"Tier 2 轨迹文件第 {line_no} 行 game_id 与目标对局不一致",
                    details={
                        "path": str(tier2_traces_path),
                        "line_no": line_no,
                        "expected_game_id": validated_game_id,
                        "actual_game_id": trace.game_id,
                    },
                )
            traces.append(trace)
        return traces

    def _read_override_records_sync(
        self,
        overrides_path: Path,
        validated_game_id: str,
    ) -> list[dict[str, Any]]:
        """读取并校验 `overrides.jsonl` 中的全部人类纠偏审计记录。"""
        rows = self._read_jsonl_raw_rows_sync(overrides_path, file_label="人类纠偏审计文件")
        records: list[dict[str, Any]] = []
        for line_no, parsed in rows:
            if not isinstance(parsed, dict):
                raise OrchestratorConfigError(
                    f"人类纠偏审计文件第 {line_no} 行必须为 JSON 对象: {overrides_path}",
                    details={"path": str(overrides_path), "line_no": line_no},
                )
            override_id = parsed.get("override_id")
            if not isinstance(override_id, str) or not override_id.strip():
                raise OrchestratorConfigError(
                    f"人类纠偏审计文件第 {line_no} 行缺少合法 override_id: {overrides_path}",
                    details={"path": str(overrides_path), "line_no": line_no},
                )
            actual_game_id = parsed.get("game_id")
            if actual_game_id != validated_game_id:
                raise OrchestratorConfigError(
                    f"人类纠偏审计文件第 {line_no} 行 game_id 与目标对局不一致",
                    details={
                        "path": str(overrides_path),
                        "line_no": line_no,
                        "expected_game_id": validated_game_id,
                        "actual_game_id": str(actual_game_id),
                    },
                )
            records.append(dict(parsed))
        return records

    def _write_jev_samples_sync(
        self,
        jev_samples_path: Path,
        samples: Sequence[JevStepTrajectoryDTO],
    ) -> None:
        """将 `JevStepTrajectoryDTO` 列表整文件原子写入 `jev_samples.jsonl`。"""
        payloads = [sample.model_dump(mode="json") for sample in samples]
        atomic_write_text(jev_samples_path, _serialize_jsonl_payloads(payloads), encoding="utf-8")

    def _write_tier2_traces_sync(
        self,
        tier2_traces_path: Path,
        traces: Sequence[Tier2TraceRecordDTO],
    ) -> None:
        """将 `Tier2TraceRecordDTO` 列表整文件原子写入 `tier2_traces.jsonl`。"""
        payloads = [trace.model_dump(mode="json") for trace in traces]
        atomic_write_text(tier2_traces_path, _serialize_jsonl_payloads(payloads), encoding="utf-8")

    async def enter_tier3_inflight(
        self,
        marker: Tier3InFlightMarkerDTO,
    ) -> Tier3InFlightMarkerDTO | None:
        """登记 Tier 3 执行在途标记；若同局同回合已存在未封口旧标记则原样返回以触发崩溃重扫。

        做什么：
            1. 校验实例未关闭及 `marker` 为合法 `Tier3InFlightMarkerDTO`；
            2. 在按 `marker.game_id` 隔离的受管锁内检查 `inflight/turn_{turn_number:04d}.inflight.json`；
            3. 若旧标记已存在，反序列化核验后原样返回且绝不覆写磁盘旧文件；
            4. 若旧标记不存在，原子落盘新标记并返回 `None`。

        为什么这么做（M4-SYNC-01 / AC-05.2）：
            确保进程在 Tier 3 写循环中途崩溃重启后能可靠检测到未封口在途标记，阻断盲目重放高危写队列。
        """
        self._ensure_open()
        if not isinstance(marker, Tier3InFlightMarkerDTO):
            raise OrchestratorConfigError(
                f"marker 必须为 Tier3InFlightMarkerDTO，实际收到: {type(marker).__name__}"
            )
        validated_game_id = validate_safe_game_id(marker.game_id)
        validated_turn = validate_safe_turn_number(marker.turn_number)
        marker_copy = marker.model_copy(deep=True)

        def _enter_sync() -> Tier3InFlightMarkerDTO | None:
            paths = self._resolve_game_paths_sync(validated_game_id)
            inflight_path = ensure_contained_path(
                self._root_dir,
                paths.inflight_dir / f"turn_{validated_turn:04d}.inflight.json",
            )
            if inflight_path.is_dir():
                raise OrchestratorConfigError(
                    f"Tier 3 在途标记文件路径已被目录占用: {inflight_path}",
                    details={"inflight_path": str(inflight_path)},
                )
            if inflight_path.is_file():
                try:
                    raw_payload = json.loads(inflight_path.read_text(encoding="utf-8"))
                    existing = Tier3InFlightMarkerDTO.model_validate(raw_payload)
                except (OSError, ValueError, ValidationError) as exc:
                    raise OrchestratorConfigError(
                        f"读取既有 Tier 3 在途标记失败: {inflight_path}",
                        details={"inflight_path": str(inflight_path), "error": str(exc)},
                    ) from exc
                if existing.game_id != validated_game_id or existing.turn_number != validated_turn:
                    raise OrchestratorConfigError(
                        "既有 Tier 3 在途标记内的 game_id 或 turn_number 与目标不一致",
                        details={
                            "inflight_path": str(inflight_path),
                            "expected_game_id": validated_game_id,
                            "actual_game_id": existing.game_id,
                            "expected_turn": validated_turn,
                            "actual_turn": existing.turn_number,
                        },
                    )
                return existing

            _ensure_dir_ready(paths.inflight_dir, "Tier 3 在途标记")
            atomic_write_json(inflight_path, marker_copy.model_dump(mode="json"))
            return None

        return await self._io.run_locked(
            validated_game_id,
            _enter_sync,
            check_open=self._ensure_open,
        )

    async def clear_tier3_inflight(self, game_id: str, turn_number: int) -> None:
        """在 Tier 3 正常退出或完成崩溃残局重扫后幂等清除指定对局回合的在途标记。

        做什么：
            校验实例未关闭、`game_id` 与 `turn_number`，在按 `game_id` 隔离的受管锁内删除
            `inflight/turn_{turn_number:04d}.inflight.json`（文件不存在时静默跳过）。

        为什么这么做（M4-SYNC-03 / AC-05.2）：
            将清除在途标记的时机严格交由掌握持久化 Checkpoint 边界的调用方显式控制，同时保证重调幂等。
        """
        self._ensure_open()
        validated_game_id = validate_safe_game_id(game_id)
        validated_turn = validate_safe_turn_number(turn_number)

        def _clear_sync() -> None:
            paths = self._resolve_game_paths_sync(validated_game_id)
            inflight_path = ensure_contained_path(
                self._root_dir,
                paths.inflight_dir / f"turn_{validated_turn:04d}.inflight.json",
            )
            if inflight_path.is_dir():
                raise OrchestratorConfigError(
                    f"Tier 3 在途标记文件路径已被目录占用: {inflight_path}",
                    details={"inflight_path": str(inflight_path)},
                )
            inflight_path.unlink(missing_ok=True)

        await self._io.run_locked(
            validated_game_id,
            _clear_sync,
            check_open=self._ensure_open,
        )

    async def persist_tier3_run(
        self,
        game_id: str,
        turn_number: int,
        step_details: Sequence[dict[str, Any]],
        jev_samples: Sequence[JevStepTrajectoryDTO],
    ) -> str:
        """将 Tier 3 步进明细外置落盘并幂等原子更新 `jev_samples.jsonl`，返回外置文件指针 ID。

        做什么：
            1. 校验实例未关闭、`game_id`、`turn_number`、`step_details` 与全部 `jev_samples` 的类型
               及 `(game_id, turn_number)` 一致性；
            2. 生成全局唯一 `step_log_ref_id`，原子写入 `step_logs/turn_{turn_number:04d}_{step_log_ref_id}.json`；
            3. 若 `jev_samples` 非空，读取既有 `jev_samples.jsonl`、按 `record_id` 幂等去重合并
               （保留旧记录非空回填与人类纠偏派生字段）后整文件原子重写；
            4. 严格保留在途标记不动，绝不提前删除 `inflight/turn_{turn_number:04d}.inflight.json`。

        为什么这么做（M4-R07 / M4-SYNC-03 / AC-05.2 / AC-05.3）：
            既实现重型步进明细外置与样本去重无损落盘，又消除持久化完成至退出 Checkpoint 落盘前的崩溃重放时间窗。
        """
        self._ensure_open()
        validated_game_id = validate_safe_game_id(game_id)
        validated_turn = validate_safe_turn_number(turn_number)

        if not _is_non_text_sequence(step_details):
            raise OrchestratorConfigError(
                f"step_details 必须为字典序列，实际收到: {type(step_details).__name__}"
            )
        normalized_details: list[dict[str, Any]] = []
        for idx, item in enumerate(step_details):
            if not isinstance(item, Mapping):
                raise OrchestratorConfigError(
                    f"step_details[{idx}] 必须为字典，实际收到: {type(item).__name__}"
                )
            normalized_details.append(dict(item))

        if not _is_non_text_sequence(jev_samples):
            raise OrchestratorConfigError(
                f"jev_samples 必须为 JevStepTrajectoryDTO 序列，实际收到: {type(jev_samples).__name__}"
            )
        sample_copies: list[JevStepTrajectoryDTO] = []
        for idx, sample in enumerate(jev_samples):
            if not isinstance(sample, JevStepTrajectoryDTO):
                raise OrchestratorConfigError(
                    f"jev_samples[{idx}] 必须为 JevStepTrajectoryDTO，实际收到: {type(sample).__name__}"
                )
            if sample.game_id != validated_game_id:
                raise OrchestratorConfigError(
                    f"jev_samples[{idx}].game_id 与目标 game_id 不一致",
                    details={
                        "index": idx,
                        "expected_game_id": validated_game_id,
                        "actual_game_id": sample.game_id,
                    },
                )
            if sample.turn_number != validated_turn:
                raise OrchestratorConfigError(
                    f"jev_samples[{idx}].turn_number 与目标 turn_number 不一致",
                    details={
                        "index": idx,
                        "expected_turn_number": validated_turn,
                        "actual_turn_number": sample.turn_number,
                    },
                )
            sample_copies.append(sample.model_copy(deep=True))

        step_log_ref_id = f"t3log_t{validated_turn:04d}_{uuid4().hex[:12]}"
        step_log_payload: dict[str, Any] = {
            "step_log_ref_id": step_log_ref_id,
            "game_id": validated_game_id,
            "turn_number": validated_turn,
            "recorded_at_iso": utc_now_iso(),
            "step_count": len(normalized_details),
            "step_details": normalized_details,
        }
        try:
            json.dumps(step_log_payload, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise OrchestratorConfigError(
                "step_details 包含无法 JSON 序列化的数据",
                details={"error": str(exc)},
            ) from exc

        def _persist_sync() -> str:
            paths = self._resolve_game_paths_sync(validated_game_id)
            step_log_path = ensure_contained_path(
                self._root_dir,
                paths.step_logs_dir / f"turn_{validated_turn:04d}_{step_log_ref_id}.json",
            )
            if step_log_path.is_dir():
                raise OrchestratorConfigError(
                    f"Tier 3 步进明细文件路径已被目录占用: {step_log_path}",
                    details={"step_log_path": str(step_log_path)},
                )

            _ensure_dir_ready(paths.step_logs_dir, "Tier 3 步进明细")
            atomic_write_json(step_log_path, step_log_payload)

            if sample_copies:
                existing_samples = self._read_jev_samples_sync(
                    paths.jev_samples_path,
                    validated_game_id,
                )
                merged_order: list[str] = []
                merged_map: dict[str, JevStepTrajectoryDTO] = {}
                for old_sample in existing_samples:
                    if old_sample.record_id not in merged_map:
                        merged_order.append(old_sample.record_id)
                    merged_map[old_sample.record_id] = old_sample

                for new_sample in sample_copies:
                    prev = merged_map.get(new_sample.record_id)
                    if prev is None:
                        merged_order.append(new_sample.record_id)
                        merged_map[new_sample.record_id] = new_sample
                    else:
                        merged_map[new_sample.record_id] = _merge_jev_sample(prev, new_sample)

                self._write_jev_samples_sync(
                    paths.jev_samples_path,
                    [merged_map[rec_id] for rec_id in merged_order],
                )

            return step_log_ref_id

        return await self._io.run_locked(
            validated_game_id,
            _persist_sync,
            check_open=self._ensure_open,
        )

    async def log_tier2_trace(self, trace: Tier2TraceRecordDTO) -> str:
        """非阻塞记录参谋长拆单上下文引用、工具轨迹与任务包输出，返回轨迹记录 ID。

        做什么：
            校验实例未关闭及 `trace` 为合法 `Tier2TraceRecordDTO`，在按 `trace.game_id` 隔离的
            受管锁内读取 `tier2_traces.jsonl`、按 `trace_id` 幂等去重合并（保留已有非空 `human_override_label`）
            后整文件原子重写，返回 `trace.trace_id`。

        为什么这么做（AC-05.4）：
            防止重试产生重复参谋长轨迹行，同时保护已通过 `log_human_override` 打上的纠偏标注不被覆盖。
        """
        self._ensure_open()
        if not isinstance(trace, Tier2TraceRecordDTO):
            raise OrchestratorConfigError(
                f"trace 必须为 Tier2TraceRecordDTO，实际收到: {type(trace).__name__}"
            )
        validated_game_id = validate_safe_game_id(trace.game_id)
        validate_safe_turn_number(trace.turn_number)
        trace_copy = trace.model_copy(deep=True)

        def _log_sync() -> str:
            paths = self._resolve_game_paths_sync(validated_game_id)
            _ensure_dir_ready(paths.game_dir, "对局轨迹")
            existing_traces = self._read_tier2_traces_sync(
                paths.tier2_traces_path,
                validated_game_id,
            )

            merged_order: list[str] = []
            merged_map: dict[str, Tier2TraceRecordDTO] = {}
            for old_trace in existing_traces:
                if old_trace.trace_id not in merged_map:
                    merged_order.append(old_trace.trace_id)
                merged_map[old_trace.trace_id] = old_trace

            prev = merged_map.get(trace_copy.trace_id)
            if prev is None:
                merged_order.append(trace_copy.trace_id)
                merged_map[trace_copy.trace_id] = trace_copy
            else:
                merged_map[trace_copy.trace_id] = _merge_tier2_trace(prev, trace_copy)

            self._write_tier2_traces_sync(
                paths.tier2_traces_path,
                [merged_map[tid] for tid in merged_order],
            )
            return trace_copy.trace_id

        return await self._io.run_locked(
            validated_game_id,
            _log_sync,
            check_open=self._ensure_open,
        )

    async def backfill_turn_outcomes(
        self,
        game_id: str,
        current_turn: int,
        survival_snapshot: Sequence[UnitSurvivalSnapshotDTO],
    ) -> int:
        """根据新回合我方单位存活快照幂等回填上一回合 `jev_traj_v1` 样本结果，返回回填条数。

        做什么：
            1. 校验实例未关闭、`game_id`、`current_turn`（非负严格整数）与 `survival_snapshot` 各项类型；
               若 `current_turn == 0` 直接返回 `0`；
            2. 构建 `by_unit_id` 与 `by_short_code` 索引；仅处理 `turn_number == current_turn - 1`
               且 `survived_next_turn is None` 的记录；
            3. 优先按非布尔整数 `unit_ref` 或 `state_features["unit_id"]` 仅查 `by_unit_id`（绝不回退短码）；
               仅当无整数 ID 且 `unit_ref` 为字符串时才回退查 `by_short_code`，若命中多条歧义快照则记脱敏警告并跳过；
            4. 存活回填 `survived_next_turn=True`、`outcome_score=round(0.5 + 0.5 * (hp / max_hp), 4)` 与
               溢出安全计算的 `next_turn_hp_delta`；未命中或 `alive=False` 回填 `survived_next_turn=False`、
               `outcome_score=-1.0`、`next_turn_hp_delta=None`；有变更时整文件原子重写并返回回填条数。

        为什么这么做（P4-D3 / M4-R08 / AC-05.5）：
            在严格零《文明 5》规则耦合的前提下实现可复现的 Turn `N+1` 存活奖励回填，
            防短码跨回合重分配误写并免疫超大整数 `unit_hp` 溢出。
        """
        self._ensure_open()
        validated_game_id = validate_safe_game_id(game_id)
        validated_current_turn = validate_strict_int(current_turn, "current_turn", min_value=0)

        if not _is_non_text_sequence(survival_snapshot):
            raise OrchestratorConfigError(
                f"survival_snapshot 必须为 UnitSurvivalSnapshotDTO 序列，实际收到: {type(survival_snapshot).__name__}"
            )
        validated_snapshots: list[UnitSurvivalSnapshotDTO] = []
        for idx, snap in enumerate(survival_snapshot):
            if not isinstance(snap, UnitSurvivalSnapshotDTO):
                raise OrchestratorConfigError(
                    f"survival_snapshot[{idx}] 必须为 UnitSurvivalSnapshotDTO，实际收到: {type(snap).__name__}"
                )
            validated_snapshots.append(snap)

        if validated_current_turn == 0:
            return 0

        by_unit_id: dict[int, UnitSurvivalSnapshotDTO] = {}
        by_short_code: dict[str, list[UnitSurvivalSnapshotDTO]] = {}
        for snap in validated_snapshots:
            by_unit_id[snap.unit_id] = snap
            clean_code = snap.short_code.strip()
            if clean_code:
                by_short_code.setdefault(clean_code, []).append(snap)

        target_turn = validated_current_turn - 1

        def _backfill_sync() -> int:
            paths = self._resolve_game_paths_sync(validated_game_id)
            if not paths.jev_samples_path.exists():
                return 0

            samples = self._read_jev_samples_sync(paths.jev_samples_path, validated_game_id)
            updated_samples: list[JevStepTrajectoryDTO] = []
            updated_count = 0

            for sample in samples:
                if sample.turn_number != target_turn or sample.survived_next_turn is not None:
                    updated_samples.append(sample)
                    continue

                resolved_unit_id: int | None = None
                if _is_strict_int(sample.unit_ref):
                    resolved_unit_id = sample.unit_ref
                else:
                    feature_unit_id = sample.state_features.get("unit_id")
                    if _is_strict_int(feature_unit_id):
                        resolved_unit_id = feature_unit_id

                matched_snap: UnitSurvivalSnapshotDTO | None = None
                if resolved_unit_id is not None:
                    matched_snap = by_unit_id.get(resolved_unit_id)
                elif isinstance(sample.unit_ref, str):
                    candidates = by_short_code.get(sample.unit_ref, [])
                    if len(candidates) > 1:
                        warning_msg = redact_orchestrator_secrets(
                            f"backfill_turn_outcomes 跳过短码歧义样本: "
                            f"game_id={validated_game_id}, turn={target_turn}, "
                            f"record_id={sample.record_id}, short_code={sample.unit_ref}, "
                            f"matches={len(candidates)}"
                        )
                        logger.warning(warning_msg)
                        updated_samples.append(sample)
                        continue
                    if len(candidates) == 1:
                        matched_snap = candidates[0]

                if matched_snap is not None and matched_snap.alive:
                    outcome_score = round(0.5 + 0.5 * (matched_snap.hp / matched_snap.max_hp), 4)
                    hp_delta = _compute_next_turn_hp_delta(
                        sample.state_features.get("unit_hp"),
                        matched_snap.hp,
                    )
                    updated_sample = sample.model_copy(
                        update={
                            "survived_next_turn": True,
                            "next_turn_hp_delta": hp_delta,
                            "outcome_score": outcome_score,
                        }
                    )
                else:
                    updated_sample = sample.model_copy(
                        update={
                            "survived_next_turn": False,
                            "next_turn_hp_delta": None,
                            "outcome_score": -1.0,
                        }
                    )

                updated_samples.append(updated_sample)
                updated_count += 1

            if updated_count > 0:
                self._write_jev_samples_sync(paths.jev_samples_path, updated_samples)
            return updated_count

        return await self._io.run_locked(
            validated_game_id,
            _backfill_sync,
            check_open=self._ensure_open,
        )

    async def log_human_override(
        self,
        game_id: str,
        turn_number: int,
        target_record_ids: Sequence[str],
        override_reason: str,
        replacement_summary: str,
    ) -> None:
        """为人类驳回、紧急插入覆写或上级纠偏关联的轨迹样本打上高权重负例/纠偏标签。

        做什么：
            1. 校验实例未关闭、`game_id`、`turn_number`、`override_reason`（非空字符串）、
               `replacement_summary`（字符串）与 `target_record_ids`（非空字符串序列并逐项非空去重）；
            2. 构造结构化标签 `f"{override_reason.strip()}: {replacement_summary.strip()}"`
               与基于规范化 JSON SHA-256 前 16 位的确定性 `override_id`；
            3. 在按 `game_id` 隔离的受管锁内按「先回写 `jev_samples.jsonl` 与 `tier2_traces.jsonl`
               命中记录的 `human_override_label`，后按 `override_id` 幂等去重原子写入 `overrides.jsonl`」顺序提交。

        为什么这么做（P4-D3 / AC-05.6）：
            先回写样本标签再写审计日志可避免出现审计已落盘但样本标签缺失的半提交状态，
            确定性 `override_id` 确保重复调用零重复审计行。
        """
        self._ensure_open()
        validated_game_id = validate_safe_game_id(game_id)
        validated_turn = validate_safe_turn_number(turn_number)

        if not isinstance(override_reason, str) or not override_reason.strip():
            raise OrchestratorConfigError("override_reason 必须为非空字符串")
        if not isinstance(replacement_summary, str):
            raise OrchestratorConfigError(
                f"replacement_summary 必须为字符串，实际收到: {type(replacement_summary).__name__}"
            )
        if not _is_non_text_sequence(target_record_ids):
            raise OrchestratorConfigError(
                f"target_record_ids 必须为非空字符串序列，实际收到: {type(target_record_ids).__name__}"
            )

        unique_target_ids: list[str] = []
        seen_ids: set[str] = set()
        for idx, raw_id in enumerate(target_record_ids):
            if not isinstance(raw_id, str) or not raw_id.strip():
                raise OrchestratorConfigError(
                    f"target_record_ids[{idx}] 必须为非空字符串"
                )
            clean_id = raw_id.strip()
            if clean_id not in seen_ids:
                seen_ids.add(clean_id)
                unique_target_ids.append(clean_id)

        if not unique_target_ids:
            raise OrchestratorConfigError("target_record_ids 不能为空序列")

        clean_reason = override_reason.strip()
        clean_summary = replacement_summary.strip()
        label = f"{clean_reason}: {clean_summary}"
        sorted_target_ids = sorted(unique_target_ids)
        override_id = _compute_deterministic_override_id(
            validated_game_id,
            validated_turn,
            sorted_target_ids,
            clean_reason,
            clean_summary,
        )
        target_id_set = set(unique_target_ids)

        def _override_sync() -> None:
            paths = self._resolve_game_paths_sync(validated_game_id)
            _ensure_dir_ready(paths.game_dir, "对局轨迹")

            if paths.jev_samples_path.exists():
                samples = self._read_jev_samples_sync(paths.jev_samples_path, validated_game_id)
                jev_changed = False
                rewritten_samples: list[JevStepTrajectoryDTO] = []
                for sample in samples:
                    if sample.record_id in target_id_set and sample.human_override_label != label:
                        rewritten_samples.append(
                            sample.model_copy(update={"human_override_label": label})
                        )
                        jev_changed = True
                    else:
                        rewritten_samples.append(sample)
                if jev_changed:
                    self._write_jev_samples_sync(paths.jev_samples_path, rewritten_samples)

            if paths.tier2_traces_path.exists():
                traces = self._read_tier2_traces_sync(paths.tier2_traces_path, validated_game_id)
                trace_changed = False
                rewritten_traces: list[Tier2TraceRecordDTO] = []
                for trace in traces:
                    if trace.trace_id in target_id_set and trace.human_override_label != label:
                        rewritten_traces.append(
                            trace.model_copy(update={"human_override_label": label})
                        )
                        trace_changed = True
                    else:
                        rewritten_traces.append(trace)
                if trace_changed:
                    self._write_tier2_traces_sync(paths.tier2_traces_path, rewritten_traces)

            existing_overrides = self._read_override_records_sync(
                paths.overrides_path,
                validated_game_id,
            )
            if any(rec.get("override_id") == override_id for rec in existing_overrides):
                return

            new_record: dict[str, Any] = {
                "override_id": override_id,
                "game_id": validated_game_id,
                "turn_number": validated_turn,
                "target_record_ids": sorted_target_ids,
                "override_reason": clean_reason,
                "replacement_summary": clean_summary,
                "human_override_label": label,
                "recorded_at_iso": utc_now_iso(),
            }
            existing_overrides.append(new_record)
            atomic_write_text(
                paths.overrides_path,
                _serialize_jsonl_payloads(existing_overrides),
                encoding="utf-8",
            )

        await self._io.run_locked(
            validated_game_id,
            _override_sync,
            check_open=self._ensure_open,
        )

    async def aclose(self) -> None:
        """幂等关闭轨迹记录器并共享排空全部在途与排队写入任务。

        做什么：
            委托 `ManagedLockedIoExecutor.aclose_and_drain` 在同步边界将实例置闭，
            阻断新写入并等待所有已登记的在途/排队磁盘写入完成（隔离单条写盘异常，不中断排空）。

        为什么这么做（AC-05.7）：
            确保会话退出或进程停机时所有已提交轨迹均安全落盘，且并发/重复调用或等待者取消均安全无泄漏。
        """
        await self._io.aclose_and_drain(self._mark_closed)


__all__: list[str] = ["TrajectoryLogger"]

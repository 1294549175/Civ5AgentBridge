"""Civ5 MCP Server 离线快照存储层（`civ5_agent_console.mcp_server.snapshot_store`）。

模块职责：
    提供 `SnapshotStore` 与标签清洗函数 `sanitize_tag`，负责离线快照的
    路径安全边界校验（D-01）、三格式（`civ5_snapshot_v2`、EXP-05 `v1`、
    精简 `TurnOverviewDTO`）纯内存无损识别与水合，以及基于同目录临时文件
    与 `os.replace` 的原子写盘落盘。

依赖边界与关联红线（M2-R01 / M2-R04 / M2-R06 / D-01）：
    - 仅允许依赖 Python 标准库、`pydantic.ValidationError`、
      `civ5_agent_console.schemas`（`EconomyDTO`、`SnapshotV2Document`）
      以及同包 `.config`、`.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio`、`sqlite_ipc`、
      `mock_sandbox`、`normalizer`、`safety_guard`、`runtime`、`server`、`cli`；
    - 严禁包含任何 `print()` 调用、访问 `sys.stdout`，严禁在加载旧格式快照时
      向磁盘写入 `.hydrated.json` 或其他副作用临时文件。
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from civ5_agent_console.schemas import EconomyDTO, SnapshotV2Document

from .config import McpServerConfig, resolve_default_snapshots_dir, resolve_repo_root
from .errors import SnapshotError

logger = logging.getLogger(__name__)

_TAG_INVALID_CHAR_RE = re.compile(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+")
_TAG_COLLAPSE_UNDERSCORE_RE = re.compile(r"_+")
_MAX_TAG_LENGTH = 48
_FALLBACK_TAG = "snapshot"


def sanitize_tag(tag: str) -> str:
    """将快照标签清洗为 Windows/POSIX 均安全的文件名片段。

    为什么要这样做：
        外部调用方传入的标签可能包含路径分隔符（`/`、`\\`）、驱动器冒号、
        通配符、空白或过长文本；统一清洗并截断可消除文件名注入与 NTFS 非法字符风险。

    参数：
        tag: 原始快照标签字符串。

    返回：
        清洗后的合法标签字符串（最长 48 字符；清洗后为空或仅含点号/下划线/短横线时
        回退为 `"snapshot"`）。

    异常：
        SnapshotError: 当 `tag` 不是 `str` 或包含 NUL 字节（`\\x00`）时抛出。
    """
    if not isinstance(tag, str):
        raise SnapshotError(
            f"快照标签必须为字符串，收到 {type(tag).__name__}",
            details={"tag": repr(tag)},
        )
    if "\x00" in tag:
        raise SnapshotError(
            "快照标签包含非法 NUL 字节",
            details={"tag": repr(tag)},
        )

    stripped = tag.strip()
    if not stripped:
        return _FALLBACK_TAG

    replaced = _TAG_INVALID_CHAR_RE.sub("_", stripped)
    collapsed = _TAG_COLLAPSE_UNDERSCORE_RE.sub("_", replaced)
    cleaned = collapsed.strip("_.")[:_MAX_TAG_LENGTH].strip("_.")

    if not cleaned or not cleaned.strip("._-"):
        return _FALLBACK_TAG
    return cleaned


def _validate_dir_arg(raw_path: Path | str, *, param_name: str) -> Path:
    """校验并规范化构造参数中的目录路径，拒绝空路径或包含 NUL 字节的输入。"""
    if isinstance(raw_path, Path):
        raw_str = str(raw_path)
    elif isinstance(raw_path, str):
        raw_str = raw_path
    else:
        raise SnapshotError(
            f"参数 {param_name} 必须为 Path 或 str，收到 {type(raw_path).__name__}",
            details={"param": param_name, "value": repr(raw_path)},
        )

    if not raw_str.strip():
        raise SnapshotError(
            f"参数 {param_name} 不能为空或纯空白字符串",
            details={"param": param_name, "value": repr(raw_path)},
        )
    if "\x00" in raw_str:
        raise SnapshotError(
            f"参数 {param_name} 包含非法 NUL 字节",
            details={"param": param_name, "value": repr(raw_path)},
        )
    return Path(raw_str.strip() if isinstance(raw_path, str) else raw_path).resolve()


class SnapshotStore:
    """离线快照存储管理器（路径边界防护、三格式纯内存水合与原子写盘）。

    为什么要这样做：
        将快照路径解析、旧格式兼容与原子落盘集中在单一存储边界内，
        确保沙盘与运行时只消费强类型 `SnapshotV2Document`，不产生 `.hydrated.json`
        等磁盘垃圾，同时防止相对路径逃逸或读取仓库/快照目录之外的任意磁盘文件。
    """

    sanitize_tag = staticmethod(sanitize_tag)

    def __init__(
        self,
        snapshots_dir: Path | str | None = None,
        *,
        allowed_roots: Sequence[Path | str] | None = None,
    ) -> None:
        """初始化快照存储实例。

        参数：
            snapshots_dir: 默认保存与相对路径解析的快照根目录；为 `None` 时取
                `resolve_default_snapshots_dir()`。
            allowed_roots: 绝对路径允许落入的根目录集合；为 `None` 时默认取
                `(snapshots_dir, resolve_repo_root())` 去重后的结果。

        异常：
            SnapshotError: 当目录参数类型非法、为空、含 NUL 字节，或显式传入空
                `allowed_roots` 时抛出。
        """
        if snapshots_dir is None:
            self._snapshots_dir: Path = resolve_default_snapshots_dir().resolve()
        else:
            self._snapshots_dir = _validate_dir_arg(snapshots_dir, param_name="snapshots_dir")

        if allowed_roots is None:
            raw_roots: tuple[Path, ...] = (self._snapshots_dir, resolve_repo_root().resolve())
        else:
            if isinstance(allowed_roots, (str, bytes)) or not isinstance(allowed_roots, Sequence):
                raise SnapshotError(
                    "参数 allowed_roots 必须为非空路径序列",
                    details={"allowed_roots": repr(allowed_roots)},
                )
            if len(allowed_roots) == 0:
                raise SnapshotError(
                    "参数 allowed_roots 不能为空序列",
                    details={"allowed_roots": []},
                )
            raw_roots = tuple(
                _validate_dir_arg(item, param_name="allowed_roots") for item in allowed_roots
            )

        deduped_roots: list[Path] = []
        for root in raw_roots:
            if root not in deduped_roots:
                deduped_roots.append(root)
        self._allowed_roots: tuple[Path, ...] = tuple(deduped_roots)

    @property
    def snapshots_dir(self) -> Path:
        """返回解析后的快照保存根目录（只读）。"""
        return self._snapshots_dir

    @property
    def allowed_roots(self) -> tuple[Path, ...]:
        """返回绝对路径允许落入的根目录只读元组。"""
        return self._allowed_roots

    @classmethod
    def from_config(cls, config: McpServerConfig) -> SnapshotStore:
        """根据集中配置 `McpServerConfig` 构建 `SnapshotStore` 实例。

        参数：
            config: 已校验的 `McpServerConfig` 实例。

        返回：
            绑定 `config.snapshots_dir` 的 `SnapshotStore` 实例。
        """
        return cls(snapshots_dir=config.snapshots_dir)

    def resolve_snapshot_path(self, snapshot_path: str | Path) -> Path:
        """按 D-01 安全边界校验并解析待读取的快照文件路径。

        为什么要这样做：
            - 相对路径必须严格限定在 `snapshots_dir` 内部，防止 `..` 或符号链接逃逸；
            - 绝对路径仅允许落入 `allowed_roots`（默认为 `snapshots_dir` 与仓库根目录），
              支持加载 `tests/exp05/snapshots/` 等仓内测试样本，同时阻止越界读取外部磁盘。

        参数：
            snapshot_path: 相对 `snapshots_dir` 的路径或仓内/允许根目录内的绝对路径。

        返回：
            规范化且确认存在为常规文件的绝对 `Path`。

        异常：
            SnapshotError: 路径为空、含 NUL 字节、相对路径含 `..`/驱动器相对路径/逃逸、
                绝对路径超出 `allowed_roots`、文件不存在或指向目录时抛出。
        """
        if isinstance(snapshot_path, Path):
            raw_str = str(snapshot_path)
        elif isinstance(snapshot_path, str):
            raw_str = snapshot_path
        else:
            raise SnapshotError(
                f"快照路径必须为 Path 或 str，收到 {type(snapshot_path).__name__}",
                details={"snapshot_path": repr(snapshot_path)},
            )

        if not raw_str.strip():
            raise SnapshotError(
                "快照路径不能为空或纯空白字符串",
                details={"snapshot_path": repr(snapshot_path)},
            )
        if "\x00" in raw_str:
            raise SnapshotError(
                "快照路径包含非法 NUL 字节",
                details={"snapshot_path": repr(snapshot_path)},
            )

        raw_path = Path(raw_str.strip() if isinstance(snapshot_path, str) else snapshot_path)

        if not raw_path.is_absolute():
            if raw_path.drive:
                raise SnapshotError(
                    f"禁止使用带盘符的相对路径：{snapshot_path!r}",
                    details={"snapshot_path": str(snapshot_path)},
                )
            if ".." in raw_path.parts:
                raise SnapshotError(
                    f"相对快照路径禁止包含 '..' 逃逸片段：{snapshot_path!r}",
                    details={"snapshot_path": str(snapshot_path)},
                )
            try:
                resolved = (self._snapshots_dir / raw_path).resolve()
            except OSError as exc:
                raise SnapshotError(
                    f"无法解析相对快照路径：{snapshot_path!r}",
                    details={"snapshot_path": str(snapshot_path), "reason": str(exc)},
                ) from exc

            if not resolved.is_relative_to(self._snapshots_dir):
                raise SnapshotError(
                    f"相对快照路径超出 snapshots_dir 允许边界：{snapshot_path!r}",
                    details={
                        "snapshot_path": str(snapshot_path),
                        "resolved_path": str(resolved),
                        "snapshots_dir": str(self._snapshots_dir),
                    },
                )
        else:
            try:
                resolved = raw_path.resolve()
            except OSError as exc:
                raise SnapshotError(
                    f"无法解析绝对快照路径：{snapshot_path!r}",
                    details={"snapshot_path": str(snapshot_path), "reason": str(exc)},
                ) from exc

            if not any(resolved.is_relative_to(root) for root in self._allowed_roots):
                raise SnapshotError(
                    f"绝对快照路径超出允许根目录边界：{snapshot_path!r}",
                    details={
                        "snapshot_path": str(snapshot_path),
                        "resolved_path": str(resolved),
                        "allowed_roots": [str(root) for root in self._allowed_roots],
                    },
                )

        if not resolved.exists():
            raise SnapshotError(
                f"快照文件不存在：{resolved}",
                details={"snapshot_path": str(snapshot_path), "resolved_path": str(resolved)},
            )
        if not resolved.is_file():
            raise SnapshotError(
                f"快照路径不是常规文件：{resolved}",
                details={"snapshot_path": str(snapshot_path), "resolved_path": str(resolved)},
            )
        return resolved

    def load_snapshot(self, snapshot_path: str | Path) -> SnapshotV2Document:
        """安全读取并纯内存无损水合离线快照为 `SnapshotV2Document`。

        为什么要这样做：
            兼容仓库既有的 EXP-05 `v1` 战场快照与精简 `TurnOverviewDTO` 导出文件，
            全部水合过程仅在内存中完成，严禁向磁盘写回 `.hydrated.json` 等临时文件。

        参数：
            snapshot_path: 合法的快照文件路径（相对 `snapshots_dir` 或位于 `allowed_roots` 内）。

        返回：
            通过 Pydantic v2 校验的 `SnapshotV2Document` 实例。

        异常：
            SnapshotError: 路径校验失败、文件读取失败、JSON 解析失败、结构无法识别
                或 Pydantic Schema 校验失败时抛出。
        """
        resolved = self.resolve_snapshot_path(snapshot_path)

        try:
            content = resolved.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise SnapshotError(
                f"读取快照文件失败：{resolved}（{exc}）",
                details={"snapshot_path": str(snapshot_path), "resolved_path": str(resolved)},
            ) from exc

        try:
            raw_obj: Any = json.loads(content)
        except json.JSONDecodeError as exc:
            raise SnapshotError(
                f"快照 JSON 解析失败：{resolved}（line {exc.lineno}, col {exc.colno}: {exc.msg}）",
                details={"snapshot_path": str(snapshot_path), "resolved_path": str(resolved)},
            ) from exc

        if not isinstance(raw_obj, dict):
            raise SnapshotError(
                f"快照 JSON 根节点必须为对象，收到 {type(raw_obj).__name__}",
                details={"snapshot_path": str(snapshot_path), "resolved_path": str(resolved)},
            )

        payload = self._hydrate_snapshot_dict(raw_obj, resolved=resolved, snapshot_path=snapshot_path)

        try:
            return SnapshotV2Document.model_validate(payload)
        except ValidationError as exc:
            raise SnapshotError(
                f"快照 Schema 校验失败：{resolved}",
                details={
                    "snapshot_path": str(snapshot_path),
                    "resolved_path": str(resolved),
                    "validation_errors": exc.errors(include_url=False),
                },
            ) from exc

    def _hydrate_snapshot_dict(
        self,
        raw_obj: dict[str, Any],
        *,
        resolved: Path,
        snapshot_path: str | Path,
    ) -> dict[str, Any]:
        """在内存中识别三类输入字典并水合为 `SnapshotV2Document` 兼容结构。"""
        schema_version = raw_obj.get("schema_version")
        if schema_version in ("civ5_snapshot_v2", "civ5_snapshot_v3"):
            return raw_obj

        if "initial_overview" in raw_obj:
            overview = raw_obj.get("initial_overview")
            if not isinstance(overview, dict):
                raise SnapshotError(
                    "快照字段 initial_overview 必须为对象",
                    details={"snapshot_path": str(snapshot_path), "resolved_path": str(resolved)},
                )
            payload = dict(raw_obj)
            payload["schema_version"] = "civ5_snapshot_v2"
            if not payload.get("scenario_id"):
                payload["scenario_id"] = resolved.stem
            if not payload.get("recorded_from_mode"):
                payload["recorded_from_mode"] = "MOCK"
            if payload.get("recorded_at") is None:
                payload["recorded_at"] = ""
            if payload.get("sight_radius") is None:
                payload["sight_radius"] = 2
            if payload.get("war_teams") is None:
                payload["war_teams"] = [63]
            if payload.get("economy") is None:
                hydrated_economy = self._hydrate_economy_from_yields(
                    overview.get("yields"),
                    snapshot_path=snapshot_path,
                    resolved=resolved,
                )
                if hydrated_economy is not None:
                    payload["economy"] = hydrated_economy
            logger.debug("已在内存中将 v1 快照 %s 水合为 civ5_snapshot_v2", resolved)
            return payload

        if "turn_number" in raw_obj and "player_civ" in raw_obj:
            payload = {
                "schema_version": "civ5_snapshot_v2",
                "scenario_id": resolved.stem,
                "description": "",
                "recorded_from_mode": "MOCK",
                "recorded_at": "",
                "sight_radius": 2,
                "initial_overview": raw_obj,
                "war_teams": [63],
            }
            hydrated_economy = self._hydrate_economy_from_yields(
                raw_obj.get("yields"),
                snapshot_path=snapshot_path,
                resolved=resolved,
            )
            if hydrated_economy is not None:
                payload["economy"] = hydrated_economy
            logger.debug("已在内存中将精简 TurnOverviewDTO %s 包装为 civ5_snapshot_v2", resolved)
            return payload

        raise SnapshotError(
            f"无法识别的快照格式：{resolved}（缺少 schema_version/initial_overview 或 turn_number/player_civ）",
            details={"snapshot_path": str(snapshot_path), "resolved_path": str(resolved)},
        )

    @staticmethod
    def _hydrate_economy_from_yields(
        raw_yields: Any,
        *,
        snapshot_path: str | Path,
        resolved: Path,
    ) -> EconomyDTO | None:
        """从 `TurnOverviewDTO.yields` 字典安全水合 `EconomyDTO`。"""
        if not isinstance(raw_yields, dict):
            return None
        try:
            return EconomyDTO.model_validate(raw_yields)
        except ValidationError as exc:
            raise SnapshotError(
                f"快照 yields 段水合 EconomyDTO 失败：{resolved}",
                details={
                    "snapshot_path": str(snapshot_path),
                    "resolved_path": str(resolved),
                    "validation_errors": exc.errors(include_url=False),
                },
            ) from exc

    def save_snapshot(self, doc: SnapshotV2Document, tag: str) -> Path:
        """将 `SnapshotV2Document` 原子写入 `snapshots_dir` 目录下的 JSON 文件。

        为什么要这样做：
            通过同目录 `.tmp` 临时文件写入、`flush()` + `os.fsync()` 与 `os.replace()`
            原子替换，避免进程异常中断留下半截损坏快照；异常时自动清理临时文件。

        参数：
            doc: 待落盘的 `SnapshotV2Document` 实例。
            tag: 快照标签（经 `sanitize_tag` 清洗）。

        返回：
            成功落盘的快照文件绝对 `Path`。

        异常：
            SnapshotError: 文档类型或校验失败、标签非法、目录创建失败、
                路径越界或写入/原子替换失败时抛出。
        """
        if not isinstance(doc, SnapshotV2Document):
            raise SnapshotError(
                f"save_snapshot 期望 SnapshotV2Document，收到 {type(doc).__name__}",
                details={"doc_type": type(doc).__name__},
            )

        try:
            validated = SnapshotV2Document.model_validate(doc.model_dump(mode="json"))
        except ValidationError as exc:
            raise SnapshotError(
                "待保存快照文档未通过 SnapshotV2Document 校验",
                details={"validation_errors": exc.errors(include_url=False)},
            ) from exc

        safe_tag = sanitize_tag(tag)

        try:
            self._snapshots_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise SnapshotError(
                f"无法创建快照保存目录 {self._snapshots_dir}：{exc}",
                details={"snapshots_dir": str(self._snapshots_dir)},
            ) from exc

        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        turn_num = validated.initial_overview.turn_number
        base_stem = f"turn{turn_num}_{safe_tag}_{timestamp}"
        final_path = self._allocate_unique_target_path(base_stem)

        if not final_path.is_relative_to(self._snapshots_dir):
            raise SnapshotError(
                f"目标落盘路径超出 snapshots_dir 边界：{final_path}",
                details={"final_path": str(final_path), "snapshots_dir": str(self._snapshots_dir)},
            )

        payload_text = json.dumps(validated.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
        tmp_path = self._snapshots_dir / f".{final_path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"

        try:
            with open(tmp_path, mode="w", encoding="utf-8", newline="\n") as fh:
                fh.write(payload_text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, final_path)
        except Exception as exc:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise SnapshotError(
                f"快照原子写入失败：{final_path}（{exc}）",
                details={"final_path": str(final_path), "tmp_path": str(tmp_path)},
            ) from exc

        logger.debug("快照已原子写入：%s", final_path)
        return final_path

    def _allocate_unique_target_path(self, base_stem: str) -> Path:
        """为目标快照分配同秒不冲突的文件路径并规范化。"""
        candidate = (self._snapshots_dir / f"{base_stem}.json").resolve()
        if not candidate.exists():
            return candidate
        seq = 1
        while True:
            numbered = (self._snapshots_dir / f"{base_stem}_{seq:02d}.json").resolve()
            if not numbered.exists():
                return numbered
            seq += 1


__all__: list[str] = [
    "SnapshotStore",
    "sanitize_tag",
]

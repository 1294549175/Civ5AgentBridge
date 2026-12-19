"""跨回合两段式交接文书与长期战略账本存储实现（`HandoffStore`，实现 `HandoffStorePort`）。

模块职责：
    负责按 `game_id` 物理隔离地持久化与检索跨回合交接档案（`HandoffDocumentDTO`）及
    长期战略账本（`StrategicLedgerDTO`），对外提供：
    1. `commit_turn_handoff`：按对局持锁原子落盘回合交接文书并按需整表原子替换长期战略账本；
    2. `load_turn_memory`：独立加载账本与严格早于 `current_turn` 的历史交接，组装 `TurnMemoryBundleDTO`
       及零 LLM 确定性近窗摘要；
    3. `query_handoff_history`：按回合闭区间与多字段大小写不敏感关键词检索早期历史交接文书。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R08 / P4-D1 / P4-D2 / AC-01 / AC-04）：
    - 仅依赖 Python 标准库（严禁 `importlib`）、`pydantic`、`civ5_agent_console.schemas.orchestrator`、
      `civ5_agent_console.orchestrator.ports` 与同包 `._storage`；
    - 严禁导入 `llm_gateway`、`mcp`、`langgraph`、`PIL`、`textual` 或兄弟编排子包；
    - 严禁调用 `print()`、直接访问 `sys.stdout`、使用动态导入或引入《文明 5》硬编码规则耦合。
"""

from __future__ import annotations

import json
from pathlib import Path
import re

from pydantic import ValidationError

from civ5_agent_console.orchestrator.ports import OrchestratorConfigError
from civ5_agent_console.schemas.orchestrator import (
    HandoffDocumentDTO,
    StrategicLedgerDTO,
    TurnMemoryBundleDTO,
)

from ._storage import (
    ManagedLockedIoExecutor,
    atomic_write_json,
    encode_game_dir_name,
    ensure_contained_path,
    resolve_foundation_root,
    utc_now_iso,
    validate_safe_game_id,
    validate_safe_turn_number,
    validate_strict_int,
)

# 确定性摘要模板单字段安全字符上限
_SUMMARY_STRATEGY_MAX_CHARS: int = 80
_SUMMARY_EXECUTION_MAX_CHARS: int = 80

# 交接文书文件名匹配正则（严格匹配 turn_XXXX.json 格式）
_TURN_FILE_PATTERN: re.Pattern[str] = re.compile(r"^turn_\d+\.json$")


def _compact_and_truncate(text: str, max_chars: int) -> str:
    """规范化空白并按安全字符上限截断文本（超长时末尾追加 `'...'`）。

    做什么：
        将任意多行或连续空白折叠为单个空格并去除首尾空白；若长度超过 `max_chars`，
        保留前缀字符并拼接 `'...'` 确保总长度严格不超过 `max_chars`。

    为什么这么做：
        确保回合级静态记忆块中的近窗摘要保持单行紧凑且长度有界，避免异常长文本撑爆上下文窗口。
    """
    normalized = " ".join(text.split())
    if len(normalized) <= max_chars:
        return normalized
    if max_chars <= 3:
        return normalized[:max_chars]
    return f"{normalized[: max_chars - 3]}..."


def _format_compact_handoff_summary(doc: HandoffDocumentDTO) -> str:
    """使用零 LLM 确定性模板将历史交接文书格式化为紧凑单行摘要文本。

    做什么：
        提取 `from_turn`、`long_term_strategy`、`tier3_execution_summary` 及行动数、
        未解威胁数、外交交涉记录数，对超长自由文本执行安全截断后拼装为确定性摘要串。

    为什么这么做（P4-D2 / AC-04.3）：
        `load_turn_memory` 必须在离线零大模型调用前提下生成字节级稳定、可复现的近窗摘要，
        保障同回合多步推理期间静态记忆块恒定命中 KV-Cache。
    """
    strategy_text = _compact_and_truncate(doc.long_term_strategy, _SUMMARY_STRATEGY_MAX_CHARS)
    exec_raw = doc.tier3_execution_summary.strip()
    exec_text = (
        _compact_and_truncate(exec_raw, _SUMMARY_EXECUTION_MAX_CHARS) if exec_raw else "无"
    )
    return (
        f"[Turn {doc.from_turn}] "
        f"战略={strategy_text} | "
        f"执行={exec_text} | "
        f"行动={len(doc.active_operations)}项 | "
        f"威胁={len(doc.unresolved_threats)}项 | "
        f"外交={len(doc.diplo_records)}条"
    )


def _matches_handoff_keyword(doc: HandoffDocumentDTO, folded_keyword: str) -> bool:
    """对交接文书的全部 8 个检索字段执行大小写不敏感子串匹配。

    做什么：
        依次检查 `long_term_strategy`、`active_operations[*]`、`unresolved_threats[*]`、
        `chief_tactical_notes`、`tier3_execution_summary` 以及每条 `diplo_records[*]` 的
        `prompt_summary`、`decision_action`、`decision_reason`，任一字段包含 `folded_keyword` 即返回 `True`。

    为什么这么做（AC-04.4）：
        使 `read_handoff_history` 只读工具能覆盖战略、行动、威胁、战术纪要、执行摘要及夜间外交交涉全貌。
    """
    scalar_fields = (
        doc.long_term_strategy,
        doc.chief_tactical_notes,
        doc.tier3_execution_summary,
    )
    if any(folded_keyword in field.casefold() for field in scalar_fields):
        return True
    if any(folded_keyword in item.casefold() for item in doc.active_operations):
        return True
    if any(folded_keyword in item.casefold() for item in doc.unresolved_threats):
        return True
    for record in doc.diplo_records:
        if (
            folded_keyword in record.prompt_summary.casefold()
            or folded_keyword in record.decision_action.casefold()
            or folded_keyword in record.decision_reason.casefold()
        ):
            return True
    return False


class HandoffStore:
    """跨回合两段式交接文书与长期战略账本本地存储实现（对齐 `HandoffStorePort` 全部 3 个方法）。

    做什么：
        1. 按纯小写 Base32 编码对局目录 `<root_dir>/<game_dir>/` 物理隔离不同对局，
           账本落盘于 `ledger.json`，每回合交接文书落盘于 `turns/turn_{from_turn:04d}.json`；
        2. 所有读写操作按原始 `game_id` 经 `ManagedLockedIoExecutor.run_locked` 串行化，
           并在读写与目录扫描前强制执行 `ensure_contained_path` 防目录穿越与重解析点攻击；
        3. 提供原子双步提交（`commit_turn_handoff`）、账本与历史独立加载（`load_turn_memory`）
           及多字段历史检索（`query_handoff_history`）。

    为什么这么做（P4-D1 / P4-D2 / AC-01 / AC-04）：
        为 `TurnInitNode` 组装静态记忆块、`read_handoff_history` 工具翻阅档案及 `TurnTailSyncNode`
        跨回合闭环落盘提供安全、可重启恢复且跨平台无碰撞的事实存储。
    """

    def __init__(self, root_dir: Path | str | None = None) -> None:
        """初始化 `HandoffStore` 并校验存储根目录的路径与重解析点安全性。

        参数：
            root_dir: 可选显式存储根目录；未提供时默认使用 `<repo_root>/data/m4_foundation/handoffs`。
        """
        if root_dir is None:
            resolved_root = resolve_foundation_root(None, subdir="handoffs")
        else:
            resolved_root = resolve_foundation_root(root_dir)
        ensure_contained_path(resolved_root, resolved_root)
        if resolved_root.exists() and not resolved_root.is_dir():
            raise OrchestratorConfigError(
                f"存储根目录已被非目录文件占用: {resolved_root}",
                details={"root_dir": str(resolved_root)},
            )
        self._root_dir: Path = resolved_root
        self._io: ManagedLockedIoExecutor = ManagedLockedIoExecutor()

    def _resolve_game_paths_sync(self, validated_game_id: str) -> tuple[Path, Path, Path]:
        """校验并返回指定对局的安全物理路径三元组 `(game_dir, turns_dir, ledger_path)`。

        原因：
            统一在每次读写与扫描前校验根目录、对局目录、`turns/` 目录与 `ledger.json` 均受限于
            `self._root_dir` 且沿途无符号链接或 Windows Junction，同时拦截目录被普通文件占用
            或账本文件路径被目录占用的异常磁盘状态。
        """
        safe_root = ensure_contained_path(self._root_dir, self._root_dir)
        if safe_root.exists() and not safe_root.is_dir():
            raise OrchestratorConfigError(
                f"存储根目录已被非目录文件占用: {safe_root}",
                details={"root_dir": str(safe_root)},
            )
        game_dir = ensure_contained_path(
            self._root_dir,
            self._root_dir / encode_game_dir_name(validated_game_id),
        )
        if game_dir.exists() and not game_dir.is_dir():
            raise OrchestratorConfigError(
                f"对局存储目录已被非目录文件占用: {game_dir}",
                details={"game_dir": str(game_dir)},
            )
        turns_dir = ensure_contained_path(self._root_dir, game_dir / "turns")
        if turns_dir.exists() and not turns_dir.is_dir():
            raise OrchestratorConfigError(
                f"交接历史目录已被非目录文件占用: {turns_dir}",
                details={"turns_dir": str(turns_dir)},
            )
        ledger_path = ensure_contained_path(self._root_dir, game_dir / "ledger.json")
        if ledger_path.is_dir():
            raise OrchestratorConfigError(
                f"长期战略账本路径已被目录占用: {ledger_path}",
                details={"ledger_path": str(ledger_path)},
            )
        return game_dir, turns_dir, ledger_path

    def _read_ledger_sync(
        self,
        ledger_path: Path,
        validated_game_id: str,
    ) -> StrategicLedgerDTO | None:
        """读取并反序列化指定对局的 `ledger.json`；文件不存在时返回 `None`。

        原因：
            账本加载独立于历史交接文件，读取前再次确认路径受控，反序列化损坏或 `game_id` 不匹配时
            显式抛出 `OrchestratorConfigError`，避免静默吞错导致战略记忆错乱。
        """
        safe_ledger_path = ensure_contained_path(self._root_dir, ledger_path)
        if not safe_ledger_path.is_file():
            return None
        try:
            raw_payload = json.loads(safe_ledger_path.read_text(encoding="utf-8"))
            ledger = StrategicLedgerDTO.model_validate(raw_payload)
        except (OSError, ValueError, ValidationError) as exc:
            raise OrchestratorConfigError(
                f"读取长期战略账本失败: {safe_ledger_path}",
                details={"ledger_path": str(safe_ledger_path), "error": str(exc)},
            ) from exc

        if ledger.game_id != validated_game_id:
            raise OrchestratorConfigError(
                "长期战略账本内的 game_id 与目标对局不一致",
                details={
                    "expected_game_id": validated_game_id,
                    "actual_game_id": ledger.game_id,
                    "ledger_path": str(safe_ledger_path),
                },
            )
        return ledger

    def _read_all_handoffs_sync(
        self,
        turns_dir: Path,
        validated_game_id: str,
    ) -> list[HandoffDocumentDTO]:
        """安全扫描指定对局 `turns/` 目录并加载全部合法历史交接文书。

        做什么：
            1. 校验 `turns/` 目录路径安全性，若目录不存在则返回空列表；
            2. 逐个扫描匹配 `turn_*.json` 的条目，对每个文件路径执行 `ensure_contained_path`
               拦截重解析点与目录穿越；
            3. 反序列化为 `HandoffDocumentDTO` 并核验 `doc.game_id == validated_game_id`。
        """
        safe_turns_dir = ensure_contained_path(self._root_dir, turns_dir)
        if not safe_turns_dir.is_dir():
            return []

        docs: list[HandoffDocumentDTO] = []
        for entry in sorted(safe_turns_dir.iterdir(), key=lambda p: p.name):
            if not _TURN_FILE_PATTERN.fullmatch(entry.name):
                continue
            safe_file = ensure_contained_path(self._root_dir, entry)
            if safe_file.is_dir():
                raise OrchestratorConfigError(
                    f"交接文书文件路径已被目录占用: {safe_file}",
                    details={"handoff_path": str(safe_file)},
                )
            if not safe_file.is_file():
                continue
            try:
                raw_payload = json.loads(safe_file.read_text(encoding="utf-8"))
                doc = HandoffDocumentDTO.model_validate(raw_payload)
            except (OSError, ValueError, ValidationError) as exc:
                raise OrchestratorConfigError(
                    f"读取历史交接文书失败: {safe_file}",
                    details={"handoff_path": str(safe_file), "error": str(exc)},
                ) from exc

            if doc.game_id != validated_game_id:
                raise OrchestratorConfigError(
                    "历史交接文书内的 game_id 与目标对局不一致",
                    details={
                        "expected_game_id": validated_game_id,
                        "actual_game_id": doc.game_id,
                        "handoff_path": str(safe_file),
                    },
                )
            docs.append(doc)
        return docs

    async def load_turn_memory(
        self,
        game_id: str,
        current_turn: int,
        recent_window: int = 4,
    ) -> TurnMemoryBundleDTO:
        """加载本回合所需的长期战略账本、上轮完整交接文书及近 `recent_window` 回合摘要。

        做什么：
            1. 校验 `game_id`、`current_turn`（非负严格整数）与 `recent_window`（非负严格整数）；
            2. 在按 `game_id` 隔离的互斥锁内独立读取 `ledger.json`（存在即原样返回，不受回合过滤影响）；
            3. 独立扫描 `turns/turn_*.json`，仅保留 `from_turn < current_turn` 的历史交接并按 `from_turn` 降序排列；
            4. 最新一条作为 `last_turn_handoff`，其余取前 `recent_window` 条按 `from_turn` 升序经
               `_format_compact_handoff_summary` 生成 `recent_turn_summaries`（绝不与 `last_turn_handoff` 重复）。

        为什么这么做（P4-D2 / AC-04.3）：
            既保证开局或复盘场景下账本不丢失，又确保当前回合不会读取到自身或未来回合交接文书，
            同时以确定性升序近窗摘要支撑 KV-Cache 稳定命中。
        """
        validated_game_id = validate_safe_game_id(game_id)
        validated_current_turn = validate_strict_int(current_turn, "current_turn", min_value=0)
        validated_recent_window = validate_strict_int(recent_window, "recent_window", min_value=0)

        def _load_sync() -> TurnMemoryBundleDTO:
            _, turns_dir, ledger_path = self._resolve_game_paths_sync(validated_game_id)
            ledger = self._read_ledger_sync(ledger_path, validated_game_id)
            all_docs = self._read_all_handoffs_sync(turns_dir, validated_game_id)

            prior_docs = [doc for doc in all_docs if doc.from_turn < validated_current_turn]
            prior_docs.sort(key=lambda doc: doc.from_turn, reverse=True)

            if not prior_docs:
                return TurnMemoryBundleDTO(
                    strategic_ledger=ledger,
                    last_turn_handoff=None,
                    recent_turn_summaries=[],
                )

            last_turn_handoff = prior_docs[0]
            if validated_recent_window == 0:
                recent_summaries: list[str] = []
            else:
                window_docs = list(reversed(prior_docs[1 : 1 + validated_recent_window]))
                recent_summaries = [_format_compact_handoff_summary(doc) for doc in window_docs]

            return TurnMemoryBundleDTO(
                strategic_ledger=ledger,
                last_turn_handoff=last_turn_handoff,
                recent_turn_summaries=recent_summaries,
            )

        return await self._io.run_locked(validated_game_id, _load_sync)

    async def query_handoff_history(
        self,
        game_id: str,
        start_turn: int | None = None,
        end_turn: int | None = None,
        keyword: str | None = None,
        limit: int = 5,
    ) -> list[HandoffDocumentDTO]:
        """按可选回合闭区间与多字段关键词检索早期历史交接文书列表。

        做什么：
            1. 严格校验 `game_id`、`start_turn`/`end_turn`（非负整数且 `start_turn <= end_turn`）、
               `keyword`（`None` 或 `str`）与 `limit`（>= 1）；
            2. 在按 `game_id` 隔离的互斥锁内加载该对局全部历史交接文档；
            3. 按 `[start_turn, end_turn]` 闭区间与去除首尾空白后的 `keyword`（8 个核心字段大小写不敏感匹配）过滤；
            4. 按 `from_turn` 降序截断前 `limit` 条返回。

        为什么这么做（AC-04.4）：
            支撑 `read_handoff_history` 只读工具按回合范围与主题词快速翻阅早期战局与外交档案。
        """
        validated_game_id = validate_safe_game_id(game_id)

        validated_start: int | None = None
        if start_turn is not None:
            validated_start = validate_strict_int(start_turn, "start_turn", min_value=0)

        validated_end: int | None = None
        if end_turn is not None:
            validated_end = validate_strict_int(end_turn, "end_turn", min_value=0)

        if (
            validated_start is not None
            and validated_end is not None
            and validated_start > validated_end
        ):
            raise OrchestratorConfigError(
                f"start_turn ({validated_start}) 不能大于 end_turn ({validated_end})",
                details={"start_turn": validated_start, "end_turn": validated_end},
            )

        validated_limit = validate_strict_int(limit, "limit", min_value=1)

        folded_keyword: str | None = None
        if keyword is not None:
            if not isinstance(keyword, str):
                raise OrchestratorConfigError(
                    f"keyword 必须为字符串或 None，实际收到: {type(keyword).__name__}"
                )
            stripped_keyword = keyword.strip()
            if stripped_keyword:
                folded_keyword = stripped_keyword.casefold()

        def _query_sync() -> list[HandoffDocumentDTO]:
            _, turns_dir, _ = self._resolve_game_paths_sync(validated_game_id)
            all_docs = self._read_all_handoffs_sync(turns_dir, validated_game_id)

            matched: list[HandoffDocumentDTO] = []
            for doc in all_docs:
                if validated_start is not None and doc.from_turn < validated_start:
                    continue
                if validated_end is not None and doc.from_turn > validated_end:
                    continue
                if folded_keyword is not None and not _matches_handoff_keyword(doc, folded_keyword):
                    continue
                matched.append(doc)

            matched.sort(key=lambda doc: doc.from_turn, reverse=True)
            return matched[:validated_limit]

        return await self._io.run_locked(validated_game_id, _query_sync)

    async def commit_turn_handoff(
        self,
        game_id: str,
        final_handoff: HandoffDocumentDTO,
        ledger_patch: StrategicLedgerDTO | None = None,
    ) -> Path:
        """原子提交本回合终版交接文书并按需整表原子更新长期战略账本，返回落盘文件路径。

        做什么：
            1. 校验 `game_id`、`final_handoff` 类型与 `game_id` 一致性、`from_turn` 合法性，
               以及可选 `ledger_patch` 的类型与 `game_id` 一致性；
            2. 当 `final_handoff.finalized_at_iso` 为空或纯空白时，通过 `model_copy` 自动补齐 UTC 时间戳
               （绝不原地修改调用方传入对象）；
            3. 在按 `game_id` 隔离的互斥锁内先原子写 `turns/turn_{from_turn:04d}.json`，再若提供
               `ledger_patch` 对 `ledger.json` 执行整表原子替换（未传时不破坏既有账本）；
            4. 返回交接文书的规范化安全绝对 `Path`。

        为什么这么做（AC-04.2）：
            两步均采用原子替换协议，若第二步写账本失败则旧账本保持完好且重调可幂等补齐，
            避免半写入损坏历史档案或破坏既有长期战略账本。
        """
        validated_game_id = validate_safe_game_id(game_id)

        if not isinstance(final_handoff, HandoffDocumentDTO):
            raise OrchestratorConfigError(
                f"final_handoff 必须为 HandoffDocumentDTO，实际收到: {type(final_handoff).__name__}"
            )
        if final_handoff.game_id != validated_game_id:
            raise OrchestratorConfigError(
                "final_handoff.game_id 与目标 game_id 不一致",
                details={
                    "expected_game_id": validated_game_id,
                    "actual_game_id": final_handoff.game_id,
                },
            )
        validated_from_turn = validate_safe_turn_number(final_handoff.from_turn)

        ledger_to_persist: StrategicLedgerDTO | None = None
        if ledger_patch is not None:
            if not isinstance(ledger_patch, StrategicLedgerDTO):
                raise OrchestratorConfigError(
                    f"ledger_patch 必须为 StrategicLedgerDTO 或 None，实际收到: {type(ledger_patch).__name__}"
                )
            if ledger_patch.game_id != validated_game_id:
                raise OrchestratorConfigError(
                    "ledger_patch.game_id 与目标 game_id 不一致",
                    details={
                        "expected_game_id": validated_game_id,
                        "actual_game_id": ledger_patch.game_id,
                    },
                )
            validate_safe_turn_number(ledger_patch.updated_turn)
            ledger_to_persist = ledger_patch.model_copy(deep=True)

        if not final_handoff.finalized_at_iso.strip():
            handoff_to_persist = final_handoff.model_copy(
                deep=True,
                update={"finalized_at_iso": utc_now_iso()},
            )
        else:
            handoff_to_persist = final_handoff.model_copy(deep=True)

        def _commit_sync() -> Path:
            _, turns_dir, ledger_path = self._resolve_game_paths_sync(validated_game_id)
            handoff_path = ensure_contained_path(
                self._root_dir,
                turns_dir / f"turn_{validated_from_turn:04d}.json",
            )
            if handoff_path.is_dir():
                raise OrchestratorConfigError(
                    f"交接文书目标路径已被目录占用: {handoff_path}",
                    details={"handoff_path": str(handoff_path)},
                )
            try:
                turns_dir.mkdir(parents=True, exist_ok=True)
            except (FileExistsError, NotADirectoryError, PermissionError) as exc:
                raise OrchestratorConfigError(
                    f"无法创建交接文书存储目录: {turns_dir}",
                    details={"turns_dir": str(turns_dir), "error": str(exc)},
                ) from exc
            atomic_write_json(handoff_path, handoff_to_persist.model_dump(mode="json"))
            if ledger_to_persist is not None:
                atomic_write_json(ledger_path, ledger_to_persist.model_dump(mode="json"))
            return handoff_path

        return await self._io.run_locked(validated_game_id, _commit_sync)


__all__: list[str] = ["HandoffStore"]

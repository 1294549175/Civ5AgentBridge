"""M4-Pkg4 S2 阶段 `HandoffStore` 单元测试套件。

模块职责：
    完整覆盖冻结版 `M4-Pkg4验收要求.md` 中的 `AC-04` 全部子条款及 `AC-01` 关联安全边界：
    - `AC-04.1`：`HandoffStore` 与 `HandoffStorePort` 逐符号签名、`inspect.iscoroutinefunction`
      及 `isinstance` 契约对齐，默认与显式根目录解析；
    - `AC-04.2`：`commit_turn_handoff` 参数与 `game_id` 一致性校验、`finalized_at_iso` 自动补齐
      （不原地修改入参）与已有值保留、账本整表原子替换、未传 `ledger_patch` 保留旧账本、
      模拟第二步写账本失败时旧账本完好且重调幂等补齐；
    - `AC-04.3` / `P4-D2`：`load_turn_memory` 开局全空、仅账本无历史、`updated_turn >= current_turn`
      与有效历史并存返回、排除 `from_turn >= current_turn`、多回合窗口切片（不重复 + 升序 + `0` + 超窗）、
      零 LLM 确定性摘要与超长截断、重启冷启动恢复；
    - `AC-04.4`：`query_handoff_history` 闭区间过滤、降序 `limit` 截断、全部 8 字段大小写不敏感匹配、
      纯空白 keyword 与非法参数拦截；
    - `AC-01`：Windows 大小写变体对并发及重启物理隔离、非法 `game_id` 与重解析点（Junction/Symlink）拦截。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

import pytest

from civ5_agent_console.orchestrator.foundation import HandoffStore
import civ5_agent_console.orchestrator.foundation.handoff_store as handoff_store_mod
from civ5_agent_console.orchestrator.foundation._storage import (
    DEFAULT_FOUNDATION_DATA_SUBDIR,
    encode_game_dir_name,
)
from civ5_agent_console.orchestrator.ports import (
    HandoffStorePort,
    OrchestratorConfigError,
)
from civ5_agent_console.schemas.orchestrator import (
    DiploExchangeRecordDTO,
    HandoffDocumentDTO,
    StrategicLedgerDTO,
)

# 标准 UTC ISO-8601 时间戳正则（如 2026-12-11T07:00:00Z）
_UTC_ISO_RE: re.Pattern[str] = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _make_handoff(
    game_id: str = "game_alpha",
    from_turn: int = 1,
    **overrides: Any,
) -> HandoffDocumentDTO:
    """构造测试用合法终版交接文书 DTO。"""
    data: dict[str, Any] = {
        "game_id": game_id,
        "from_turn": from_turn,
        "long_term_strategy": f"Turn {from_turn} 科技与扩张并行路线",
        "active_operations": [f"op_expand_t{from_turn}"],
        "unresolved_threats": [f"threat_north_t{from_turn}"],
        "chief_tactical_notes": f"notes_t{from_turn}",
        "tier3_execution_summary": f"exec_summary_t{from_turn}",
        "diplo_records": [],
        "finalized_at_iso": "",
    }
    data.update(overrides)
    return HandoffDocumentDTO(**data)


def _make_ledger(
    game_id: str = "game_alpha",
    updated_turn: int = 1,
    **overrides: Any,
) -> StrategicLedgerDTO:
    """构造测试用合法长期战略账本 DTO。"""
    data: dict[str, Any] = {
        "game_id": game_id,
        "updated_turn": updated_turn,
        "victory_route": "SCIENCE",
        "diplomatic_postures": {"civ_b": "FRIENDLY"},
        "milestones": [f"milestone_t{updated_turn}"],
        "open_long_term_goals": [f"goal_t{updated_turn}"],
    }
    data.update(overrides)
    return StrategicLedgerDTO(**data)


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
# 一、 端口契约对齐与根目录配置（AC-04.1）
# =============================================================================


class TestHandoffStoreContract:
    """核验 `HandoffStore` 与 `HandoffStorePort` 逐符号契约一致及根目录解析安全。"""

    def test_port_protocol_exact_signature_alignment(self, tmp_path: Path) -> None:
        store = HandoffStore(tmp_path)
        assert isinstance(store, HandoffStorePort)

        port_methods = ("load_turn_memory", "query_handoff_history", "commit_turn_handoff")
        for method_name in port_methods:
            port_fn = getattr(HandoffStorePort, method_name)
            impl_fn = getattr(HandoffStore, method_name)
            assert inspect.iscoroutinefunction(port_fn)
            assert inspect.iscoroutinefunction(impl_fn)
            assert inspect.signature(impl_fn) == inspect.signature(port_fn)

    def test_default_root_and_explicit_root_validation(self, tmp_path: Path) -> None:
        default_store = HandoffStore()
        assert default_store._root_dir.is_absolute()
        assert default_store._root_dir.parts[-3:] == (*DEFAULT_FOUNDATION_DATA_SUBDIR.parts, "handoffs")
        # 仅实例化不创建磁盘目录，零污染仓库默认目录
        assert not default_store._root_dir.exists()

        explicit_str_store = HandoffStore(str(tmp_path / "custom_str"))
        assert explicit_str_store._root_dir == (tmp_path / "custom_str").resolve()

        for bad_root in ("", "   ", "../escape", "D:handoffs", 12345):
            with pytest.raises(OrchestratorConfigError):
                HandoffStore(bad_root)  # type: ignore[arg-type]


# =============================================================================
# 二、 commit_turn_handoff 原子提交与故障幂等恢复（AC-04.2）
# =============================================================================


class TestHandoffStoreCommit:
    """覆盖 `commit_turn_handoff` 校验、时间戳补齐、账本整表替换与第二步故障幂等补齐。"""

    def test_commit_auto_fills_timestamp_without_mutating_input_and_preserves_existing(
        self, tmp_path: Path
    ) -> None:
        store = HandoffStore(tmp_path)

        # 空串/纯空白时自动补齐 UTC ISO 时间戳，且不原地修改入参对象
        blank_handoff = _make_handoff(game_id="g_ts", from_turn=3, finalized_at_iso="   ")
        saved_path = asyncio.run(store.commit_turn_handoff("g_ts", blank_handoff))

        assert blank_handoff.finalized_at_iso == "   "
        assert saved_path.is_absolute()
        assert saved_path.is_file()
        assert saved_path.name == "turn_0003.json"
        assert saved_path.parent.name == "turns"
        assert saved_path.parent.parent.name == encode_game_dir_name("g_ts")

        persisted_raw = json.loads(saved_path.read_text(encoding="utf-8"))
        assert _UTC_ISO_RE.fullmatch(persisted_raw["finalized_at_iso"])

        # 已有非空时间戳时原样保留
        fixed_ts = "2026-01-02T03:04:05Z"
        fixed_handoff = _make_handoff(game_id="g_ts", from_turn=4, finalized_at_iso=fixed_ts)
        saved_path_2 = asyncio.run(store.commit_turn_handoff("g_ts", fixed_handoff))
        persisted_raw_2 = json.loads(saved_path_2.read_text(encoding="utf-8"))
        assert persisted_raw_2["finalized_at_iso"] == fixed_ts

    def test_commit_replaces_ledger_atomically_and_preserves_when_patch_is_none(
        self, tmp_path: Path
    ) -> None:
        store = HandoffStore(tmp_path)

        ledger_v1 = _make_ledger(
            game_id="g_ledger",
            updated_turn=1,
            victory_route="DOMINATION",
            diplomatic_postures={"old_civ": "HOSTILE", "shared_civ": "NEUTRAL"},
            milestones=["old_milestone"],
            open_long_term_goals=["old_goal"],
        )
        asyncio.run(
            store.commit_turn_handoff(
                "g_ledger",
                _make_handoff(game_id="g_ledger", from_turn=1),
                ledger_patch=ledger_v1,
            )
        )

        # 未传 ledger_patch 时，既有账本保持完好
        asyncio.run(
            store.commit_turn_handoff(
                "g_ledger",
                _make_handoff(game_id="g_ledger", from_turn=2),
                ledger_patch=None,
            )
        )
        bundle_after_none = asyncio.run(store.load_turn_memory("g_ledger", current_turn=3))
        assert bundle_after_none.strategic_ledger == ledger_v1

        # 传入新账本时整表原子替换，旧字段零残留
        ledger_v2 = _make_ledger(
            game_id="g_ledger",
            updated_turn=3,
            victory_route="CULTURE",
            diplomatic_postures={"new_civ": "ALLY"},
            milestones=["new_milestone"],
            open_long_term_goals=[],
        )
        asyncio.run(
            store.commit_turn_handoff(
                "g_ledger",
                _make_handoff(game_id="g_ledger", from_turn=3),
                ledger_patch=ledger_v2,
            )
        )
        bundle_after_replace = asyncio.run(store.load_turn_memory("g_ledger", current_turn=4))
        assert bundle_after_replace.strategic_ledger == ledger_v2
        assert bundle_after_replace.strategic_ledger is not None
        assert "old_civ" not in bundle_after_replace.strategic_ledger.diplomatic_postures
        assert bundle_after_replace.strategic_ledger.open_long_term_goals == []

    def test_commit_step2_ledger_failure_keeps_old_ledger_and_retry_is_idempotent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = HandoffStore(tmp_path)

        old_ledger = _make_ledger(game_id="g_fault", updated_turn=1, victory_route="SCIENCE")
        asyncio.run(
            store.commit_turn_handoff(
                "g_fault",
                _make_handoff(game_id="g_fault", from_turn=1),
                ledger_patch=old_ledger,
            )
        )

        real_atomic_write_json = handoff_store_mod.atomic_write_json
        fail_once = {"armed": True}

        def _flaky_atomic_write_json(target_path: Path, payload: Any) -> None:
            if target_path.name == "ledger.json" and fail_once["armed"]:
                fail_once["armed"] = False
                raise OSError("模拟磁盘写账本瞬态故障")
            real_atomic_write_json(target_path, payload)

        monkeypatch.setattr(handoff_store_mod, "atomic_write_json", _flaky_atomic_write_json)

        new_handoff = _make_handoff(
            game_id="g_fault",
            from_turn=2,
            finalized_at_iso="2026-12-11T08:00:00Z",
        )
        new_ledger = _make_ledger(game_id="g_fault", updated_turn=2, victory_route="DIPLOMACY")

        with pytest.raises(OSError, match="模拟磁盘写账本瞬态故障"):
            asyncio.run(
                store.commit_turn_handoff("g_fault", new_handoff, ledger_patch=new_ledger)
            )

        # 第一步已落盘且旧账本完好无损
        bundle_mid = asyncio.run(store.load_turn_memory("g_fault", current_turn=3))
        assert bundle_mid.last_turn_handoff == new_handoff
        assert bundle_mid.strategic_ledger == old_ledger

        # 故障恢复后以同一参数重试，幂等补齐新账本
        retry_path = asyncio.run(
            store.commit_turn_handoff("g_fault", new_handoff, ledger_patch=new_ledger)
        )
        assert retry_path.is_file()
        bundle_final = asyncio.run(store.load_turn_memory("g_fault", current_turn=3))
        assert bundle_final.last_turn_handoff == new_handoff
        assert bundle_final.strategic_ledger == new_ledger

    def test_commit_rejects_mismatched_game_id_and_wrong_types(self, tmp_path: Path) -> None:
        store = HandoffStore(tmp_path)

        with pytest.raises(OrchestratorConfigError):
            asyncio.run(
                store.commit_turn_handoff(
                    "game_a",
                    _make_handoff(game_id="game_b", from_turn=1),
                )
            )
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(
                store.commit_turn_handoff(
                    "game_a",
                    _make_handoff(game_id="game_a", from_turn=1),
                    ledger_patch=_make_ledger(game_id="game_b", updated_turn=1),
                )
            )
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(
                store.commit_turn_handoff("game_a", {"not": "dto"})  # type: ignore[arg-type]
            )
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(
                store.commit_turn_handoff(
                    "game_a",
                    _make_handoff(game_id="game_a", from_turn=1),
                    ledger_patch={"not": "ledger"},  # type: ignore[arg-type]
                )
            )


# =============================================================================
# 三、 load_turn_memory 记忆组装、窗口切片与确定性摘要（AC-04.3 / P4-D2）
# =============================================================================


class TestHandoffStoreLoadMemory:
    """覆盖 `load_turn_memory` 账本与历史独立加载、窗口切片顺序、确定性摘要及冷启动。"""

    def test_load_empty_game_returns_empty_bundle(self, tmp_path: Path) -> None:
        store = HandoffStore(tmp_path)
        bundle = asyncio.run(store.load_turn_memory("brand_new_game", current_turn=0))
        assert bundle.strategic_ledger is None
        assert bundle.last_turn_handoff is None
        assert bundle.recent_turn_summaries == []

    def test_load_ledger_only_and_future_updated_turn_semantics(self, tmp_path: Path) -> None:
        store = HandoffStore(tmp_path)

        # 场景 1：仅存在 ledger.json（无任何历史交接）
        game_dir = tmp_path / encode_game_dir_name("g_ledger_only")
        game_dir.mkdir(parents=True, exist_ok=True)
        standalone_ledger = _make_ledger(game_id="g_ledger_only", updated_turn=5)
        (game_dir / "ledger.json").write_text(
            json.dumps(standalone_ledger.model_dump(mode="json"), ensure_ascii=False),
            encoding="utf-8",
        )
        bundle_only = asyncio.run(store.load_turn_memory("g_ledger_only", current_turn=1))
        assert bundle_only.strategic_ledger == standalone_ledger
        assert bundle_only.last_turn_handoff is None
        assert bundle_only.recent_turn_summaries == []

        # 场景 2：账本 updated_turn >= current_turn 与有效历史并存，且存在 from_turn >= current_turn 的记录
        future_ledger = _make_ledger(game_id="g_mixed", updated_turn=10, victory_route="SCIENCE")
        for turn in (1, 2, 5, 6):
            asyncio.run(
                store.commit_turn_handoff(
                    "g_mixed",
                    _make_handoff(game_id="g_mixed", from_turn=turn),
                    ledger_patch=future_ledger if turn == 6 else None,
                )
            )
        bundle_mixed = asyncio.run(store.load_turn_memory("g_mixed", current_turn=5, recent_window=4))
        assert bundle_mixed.strategic_ledger == future_ledger
        assert bundle_mixed.last_turn_handoff is not None
        assert bundle_mixed.last_turn_handoff.from_turn == 2
        assert len(bundle_mixed.recent_turn_summaries) == 1
        assert bundle_mixed.recent_turn_summaries[0].startswith("[Turn 1]")

    def test_load_window_slicing_order_zero_overflow_and_cold_restart(self, tmp_path: Path) -> None:
        store = HandoffStore(tmp_path)
        for turn in range(1, 9):
            asyncio.run(
                store.commit_turn_handoff(
                    "g_window",
                    _make_handoff(
                        game_id="g_window",
                        from_turn=turn,
                        finalized_at_iso=f"2026-12-11T0{turn}:00:00Z",
                    ),
                    ledger_patch=_make_ledger(game_id="g_window", updated_turn=turn),
                )
            )

        # 默认 recent_window=4，查询 current_turn=8（排除 Turn 8，last=Turn 7，近窗=Turn 3..6 升序）
        bundle_default = asyncio.run(store.load_turn_memory("g_window", current_turn=8, recent_window=4))
        assert bundle_default.last_turn_handoff is not None
        assert bundle_default.last_turn_handoff.from_turn == 7
        assert [s.split("]")[0] for s in bundle_default.recent_turn_summaries] == [
            "[Turn 3",
            "[Turn 4",
            "[Turn 5",
            "[Turn 6",
        ]
        assert all("[Turn 7]" not in s for s in bundle_default.recent_turn_summaries)

        # recent_window=0 返回空摘要列表
        bundle_zero = asyncio.run(store.load_turn_memory("g_window", current_turn=8, recent_window=0))
        assert bundle_zero.last_turn_handoff is not None
        assert bundle_zero.last_turn_handoff.from_turn == 7
        assert bundle_zero.recent_turn_summaries == []

        # recent_window 大于剩余历史条数时全量升序返回
        bundle_large = asyncio.run(store.load_turn_memory("g_window", current_turn=8, recent_window=20))
        assert [s.split("]")[0] for s in bundle_large.recent_turn_summaries] == [
            "[Turn 1",
            "[Turn 2",
            "[Turn 3",
            "[Turn 4",
            "[Turn 5",
            "[Turn 6",
        ]

        # 模拟进程重启新建实例冷启动读取，输出字节级一致
        restarted_store = HandoffStore(tmp_path)
        bundle_restarted = asyncio.run(
            restarted_store.load_turn_memory("g_window", current_turn=8, recent_window=4)
        )
        assert bundle_restarted == bundle_default

    def test_deterministic_summary_format_and_long_field_truncation(self, tmp_path: Path) -> None:
        store = HandoffStore(tmp_path)
        long_strategy = "S" * 150
        long_exec = "E" * 150

        asyncio.run(
            store.commit_turn_handoff(
                "g_summary",
                _make_handoff(
                    game_id="g_summary",
                    from_turn=1,
                    long_term_strategy=long_strategy,
                    tier3_execution_summary=long_exec,
                    active_operations=["op1", "op2"],
                    unresolved_threats=["th1"],
                    diplo_records=[
                        DiploExchangeRecordDTO(
                            other_player_ref=2,
                            prompt_summary="贸易提议",
                            decision_action="ACCEPT",
                            decision_reason="有利可图",
                        )
                    ],
                ),
            )
        )
        asyncio.run(
            store.commit_turn_handoff(
                "g_summary",
                _make_handoff(
                    game_id="g_summary",
                    from_turn=2,
                    tier3_execution_summary="",
                    active_operations=[],
                    unresolved_threats=[],
                ),
            )
        )
        asyncio.run(
            store.commit_turn_handoff(
                "g_summary",
                _make_handoff(game_id="g_summary", from_turn=3),
            )
        )

        bundle_a = asyncio.run(store.load_turn_memory("g_summary", current_turn=4, recent_window=4))
        bundle_b = asyncio.run(store.load_turn_memory("g_summary", current_turn=4, recent_window=4))
        assert bundle_a.recent_turn_summaries == bundle_b.recent_turn_summaries
        assert len(bundle_a.recent_turn_summaries) == 2

        summary_t1, summary_t2 = bundle_a.recent_turn_summaries
        assert summary_t1.startswith("[Turn 1]")
        assert "..." in summary_t1
        assert "S" * 150 not in summary_t1
        assert "E" * 150 not in summary_t1
        assert "行动=2项" in summary_t1
        assert "威胁=1项" in summary_t1
        assert "外交=1条" in summary_t1

        assert summary_t2.startswith("[Turn 2]")
        assert "执行=无" in summary_t2
        assert "行动=0项" in summary_t2

    @pytest.mark.parametrize("bad_val", [True, False, -1, 1.5, "1", None])
    def test_load_rejects_invalid_int_params(self, tmp_path: Path, bad_val: Any) -> None:
        store = HandoffStore(tmp_path)
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.load_turn_memory("g_bad", current_turn=bad_val))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.load_turn_memory("g_bad", current_turn=1, recent_window=bad_val))


# =============================================================================
# 四、 query_handoff_history 区间与 8 字段关键词检索（AC-04.4）
# =============================================================================


class TestHandoffStoreQueryHistory:
    """覆盖 `query_handoff_history` 闭区间、`limit` 截断、8 字段匹配与参数边界。"""

    def test_query_empty_range_and_limit_descending(self, tmp_path: Path) -> None:
        store = HandoffStore(tmp_path)
        assert asyncio.run(store.query_handoff_history("nonexistent_game")) == []

        for turn in (1, 2, 3, 4, 5, 6):
            asyncio.run(
                store.commit_turn_handoff(
                    "g_query",
                    _make_handoff(game_id="g_query", from_turn=turn),
                )
            )

        # 默认 limit=5，按 from_turn 降序
        default_res = asyncio.run(store.query_handoff_history("g_query"))
        assert [d.from_turn for d in default_res] == [6, 5, 4, 3, 2]

        # 仅 start_turn
        start_only = asyncio.run(store.query_handoff_history("g_query", start_turn=4, limit=10))
        assert [d.from_turn for d in start_only] == [6, 5, 4]

        # 仅 end_turn
        end_only = asyncio.run(store.query_handoff_history("g_query", end_turn=3, limit=10))
        assert [d.from_turn for d in end_only] == [3, 2, 1]

        # 双侧闭区间 + limit 截断
        bounded = asyncio.run(
            store.query_handoff_history("g_query", start_turn=2, end_turn=5, limit=2)
        )
        assert [d.from_turn for d in bounded] == [5, 4]

        # start_turn == end_turn 精确单回合闭区间
        exact = asyncio.run(store.query_handoff_history("g_query", start_turn=3, end_turn=3))
        assert [d.from_turn for d in exact] == [3]

    def test_query_keyword_matches_all_eight_fields_case_insensitively(
        self, tmp_path: Path
    ) -> None:
        store = HandoffStore(tmp_path)

        field_cases: list[tuple[int, str, dict[str, Any]]] = [
            (1, "kw_strategy_one", {"long_term_strategy": "Focus KW_STRATEGY_ONE route"}),
            (2, "kw_active_two", {"active_operations": ["Deploy KW_ACTIVE_TWO squad"]}),
            (3, "kw_threat_three", {"unresolved_threats": ["Watch KW_THREAT_THREE border"]}),
            (4, "kw_notes_four", {"chief_tactical_notes": "Keep KW_NOTES_FOUR line"}),
            (5, "kw_exec_five", {"tier3_execution_summary": "Done KW_EXEC_FIVE step"}),
            (
                6,
                "kw_diplo_prompt",
                {
                    "diplo_records": [
                        DiploExchangeRecordDTO(
                            other_player_ref=3,
                            prompt_summary="Offer KW_DIPLO_PROMPT deal",
                            decision_action="HOLD",
                            decision_reason="waiting",
                        )
                    ]
                },
            ),
            (
                7,
                "kw_diplo_action",
                {
                    "diplo_records": [
                        DiploExchangeRecordDTO(
                            other_player_ref=4,
                            prompt_summary="Border talk",
                            decision_action="KW_DIPLO_ACTION_ACCEPT",
                            decision_reason="ok",
                        )
                    ]
                },
            ),
            (
                8,
                "kw_diplo_reason",
                {
                    "diplo_records": [
                        DiploExchangeRecordDTO(
                            other_player_ref=5,
                            prompt_summary="Luxury swap",
                            decision_action="REJECT",
                            decision_reason="Because KW_DIPLO_REASON applies",
                        )
                    ]
                },
            ),
        ]

        for turn, _, kwargs in field_cases:
            base_kwargs: dict[str, Any] = {
                "long_term_strategy": f"neutral_strategy_{turn}",
                "active_operations": [f"neutral_op_{turn}"],
                "unresolved_threats": [f"neutral_threat_{turn}"],
                "chief_tactical_notes": f"neutral_notes_{turn}",
                "tier3_execution_summary": f"neutral_exec_{turn}",
                "diplo_records": [],
            }
            base_kwargs.update(kwargs)
            asyncio.run(
                store.commit_turn_handoff(
                    "g_kw",
                    _make_handoff(game_id="g_kw", from_turn=turn, **base_kwargs),
                )
            )

        for expected_turn, keyword, _ in field_cases:
            # 混用大小写与首尾空白验证归一化
            hits = asyncio.run(
                store.query_handoff_history("g_kw", keyword=f"  {keyword.swapcase()}  ", limit=10)
            )
            assert [d.from_turn for d in hits] == [expected_turn]

        # 纯空白 keyword 等价于无过滤
        blank_kw_hits = asyncio.run(
            store.query_handoff_history("g_kw", keyword="   \t\n ", limit=10)
        )
        assert [d.from_turn for d in blank_kw_hits] == [8, 7, 6, 5, 4, 3, 2, 1]

    def test_query_rejects_invalid_parameters(self, tmp_path: Path) -> None:
        store = HandoffStore(tmp_path)

        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.query_handoff_history("g_inv", start_turn=5, end_turn=3))
        for bad_turn in (True, False, -1, 2.5, "1"):
            with pytest.raises(OrchestratorConfigError):
                asyncio.run(store.query_handoff_history("g_inv", start_turn=bad_turn))
            with pytest.raises(OrchestratorConfigError):
                asyncio.run(store.query_handoff_history("g_inv", end_turn=bad_turn))
        for bad_limit in (0, -2, True, False, 1.0, "5", None):
            with pytest.raises(OrchestratorConfigError):
                asyncio.run(store.query_handoff_history("g_inv", limit=bad_limit))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.query_handoff_history("g_inv", keyword=123))  # type: ignore[arg-type]


# =============================================================================
# 五、 跨对局物理隔离、并发串行化与重解析点安全拦截（AC-01）
# =============================================================================


class TestHandoffStoreIsolationAndSecurity:
    """覆盖 Windows 大小写变体对局并发及重启隔离、非法 `game_id` 与重解析点拦截。"""

    @pytest.mark.parametrize(
        ("game_id_a", "game_id_b"),
        [
            ("GameA", "gamea"),
            ("AbcdefghIJklMnOpQrStuvWX", "AbCDEFGHiJkLMNopqRStUvwx"),
        ],
    )
    def test_case_variant_games_concurrent_and_restart_isolation(
        self,
        tmp_path: Path,
        game_id_a: str,
        game_id_b: str,
    ) -> None:
        assert encode_game_dir_name(game_id_a) != encode_game_dir_name(game_id_b)
        store = HandoffStore(tmp_path)

        async def _concurrent_writes() -> None:
            tasks = []
            for turn in range(1, 5):
                tasks.append(
                    store.commit_turn_handoff(
                        game_id_a,
                        _make_handoff(
                            game_id=game_id_a,
                            from_turn=turn,
                            long_term_strategy=f"ONLY_A_TURN_{turn}",
                        ),
                        ledger_patch=_make_ledger(
                            game_id=game_id_a,
                            updated_turn=turn,
                            victory_route="ROUTE_A",
                        ),
                    )
                )
                tasks.append(
                    store.commit_turn_handoff(
                        game_id_b,
                        _make_handoff(
                            game_id=game_id_b,
                            from_turn=turn,
                            long_term_strategy=f"ONLY_B_TURN_{turn}",
                        ),
                        ledger_patch=_make_ledger(
                            game_id=game_id_b,
                            updated_turn=turn,
                            victory_route="ROUTE_B",
                        ),
                    )
                )
            await asyncio.gather(*tasks)

        asyncio.run(_concurrent_writes())

        # 重启冷启动读取，两个大小写变体对局完全隔离
        restarted = HandoffStore(tmp_path)
        bundle_a = asyncio.run(restarted.load_turn_memory(game_id_a, current_turn=10))
        bundle_b = asyncio.run(restarted.load_turn_memory(game_id_b, current_turn=10))

        assert bundle_a.strategic_ledger is not None
        assert bundle_a.strategic_ledger.game_id == game_id_a
        assert bundle_a.strategic_ledger.victory_route == "ROUTE_A"
        assert bundle_a.last_turn_handoff is not None
        assert bundle_a.last_turn_handoff.game_id == game_id_a
        assert "ONLY_A_" in bundle_a.last_turn_handoff.long_term_strategy

        assert bundle_b.strategic_ledger is not None
        assert bundle_b.strategic_ledger.game_id == game_id_b
        assert bundle_b.strategic_ledger.victory_route == "ROUTE_B"
        assert bundle_b.last_turn_handoff is not None
        assert bundle_b.last_turn_handoff.game_id == game_id_b
        assert "ONLY_B_" in bundle_b.last_turn_handoff.long_term_strategy

        hist_a = asyncio.run(restarted.query_handoff_history(game_id_a, limit=10))
        hist_b = asyncio.run(restarted.query_handoff_history(game_id_b, limit=10))
        assert len(hist_a) == 4 and all(d.game_id == game_id_a for d in hist_a)
        assert len(hist_b) == 4 and all(d.game_id == game_id_b for d in hist_b)

    @pytest.mark.parametrize("bad_game_id", ["", "   ", "../evil", "a/b", "a\\b", "CON", "nul.txt"])
    def test_invalid_game_id_rejected_across_all_methods(
        self, tmp_path: Path, bad_game_id: str
    ) -> None:
        store = HandoffStore(tmp_path)
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.load_turn_memory(bad_game_id, current_turn=1))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.query_handoff_history(bad_game_id))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(
                store.commit_turn_handoff(
                    bad_game_id,
                    _make_handoff(game_id="valid_game", from_turn=1),
                )
            )

    def test_reparse_point_turns_dir_and_game_dir_blocked(self, tmp_path: Path) -> None:
        store_root = tmp_path / "handoffs_root"
        store_root.mkdir()
        outside_dir = tmp_path / "outside_target"
        outside_dir.mkdir()

        store = HandoffStore(store_root)

        # 1. turns/ 目录为 Junction/Symlink 时，读写与扫描全部拦截
        game_dir = store_root / encode_game_dir_name("g_reparse_turns")
        game_dir.mkdir(parents=True)
        turns_link = game_dir / "turns"
        _create_directory_junction_or_symlink(turns_link, outside_dir)

        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.load_turn_memory("g_reparse_turns", current_turn=5))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.query_handoff_history("g_reparse_turns"))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(
                store.commit_turn_handoff(
                    "g_reparse_turns",
                    _make_handoff(game_id="g_reparse_turns", from_turn=1),
                )
            )

        # 2. 对局根目录本身为 Junction/Symlink 时同样拦截
        game_link = store_root / encode_game_dir_name("g_reparse_game")
        _create_directory_junction_or_symlink(game_link, outside_dir)
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.load_turn_memory("g_reparse_game", current_turn=5))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.query_handoff_history("g_reparse_game"))

    def test_root_dir_occupied_by_regular_file_rejected_on_init(self, tmp_path: Path) -> None:
        file_as_root = tmp_path / "occupied_root_file"
        file_as_root.write_text("not a directory", encoding="utf-8")

        with pytest.raises(OrchestratorConfigError):
            HandoffStore(file_as_root)

    def test_game_dir_and_turns_dir_occupied_by_regular_file_rejected(
        self, tmp_path: Path
    ) -> None:
        store = HandoffStore(tmp_path)

        # 1. <root>/<game_dir> 被普通文件占用
        occupied_game_dir = tmp_path / encode_game_dir_name("g_file_game_dir")
        occupied_game_dir.write_text("occupied", encoding="utf-8")

        with pytest.raises(OrchestratorConfigError):
            asyncio.run(
                store.commit_turn_handoff(
                    "g_file_game_dir",
                    _make_handoff(game_id="g_file_game_dir", from_turn=1),
                )
            )
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.load_turn_memory("g_file_game_dir", current_turn=2))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.query_handoff_history("g_file_game_dir"))

        # 2. <root>/<game_dir>/turns 被普通文件占用
        game_dir_2 = tmp_path / encode_game_dir_name("g_file_turns_dir")
        game_dir_2.mkdir(parents=True)
        (game_dir_2 / "turns").write_text("occupied", encoding="utf-8")

        with pytest.raises(OrchestratorConfigError):
            asyncio.run(
                store.commit_turn_handoff(
                    "g_file_turns_dir",
                    _make_handoff(game_id="g_file_turns_dir", from_turn=1),
                )
            )
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.load_turn_memory("g_file_turns_dir", current_turn=2))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.query_handoff_history("g_file_turns_dir"))

    def test_ledger_or_turn_file_occupied_by_directory_rejected(self, tmp_path: Path) -> None:
        store = HandoffStore(tmp_path)

        # 1. ledger.json 路径被目录占用
        game_dir_ledger = tmp_path / encode_game_dir_name("g_dir_ledger")
        (game_dir_ledger / "ledger.json").mkdir(parents=True)

        with pytest.raises(OrchestratorConfigError):
            asyncio.run(
                store.commit_turn_handoff(
                    "g_dir_ledger",
                    _make_handoff(game_id="g_dir_ledger", from_turn=1),
                    ledger_patch=_make_ledger(game_id="g_dir_ledger", updated_turn=1),
                )
            )
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.load_turn_memory("g_dir_ledger", current_turn=2))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.query_handoff_history("g_dir_ledger"))

        # 2. turns/turn_0001.json 路径被目录占用
        game_dir_turn = tmp_path / encode_game_dir_name("g_dir_turn_file")
        (game_dir_turn / "turns" / "turn_0001.json").mkdir(parents=True)

        with pytest.raises(OrchestratorConfigError):
            asyncio.run(
                store.commit_turn_handoff(
                    "g_dir_turn_file",
                    _make_handoff(game_id="g_dir_turn_file", from_turn=1),
                )
            )
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.load_turn_memory("g_dir_turn_file", current_turn=2))
        with pytest.raises(OrchestratorConfigError):
            asyncio.run(store.query_handoff_history("g_dir_turn_file"))


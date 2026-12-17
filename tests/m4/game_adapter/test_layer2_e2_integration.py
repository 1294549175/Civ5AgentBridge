"""E2-3 真实 stdio MOCK 集成对账与 E2 离场验证。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import time
from typing import Any

from PIL import Image
import pytest

from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StdioTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_blockers import (
    ENDTURN_BLOCKING_ESCALATION_MAP,
    BlockerScanOperations,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.layer2_tactical import TacticalQueryOperations
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.bridge import BridgeStatusDTO
from civ5_agent_console.schemas.city_gov import PendingCityCaptureDTO
from civ5_agent_console.schemas.orchestrator import (
    ShortCodeEntityKindEnum as Kind,
    TurnBlockerSummaryDTO,
    TurnSyncContextDTO,
)

from ._layer2_process_guard import (
    ProcessIdentity,
    assert_process_tree_identities_exited,
    capture_process_tree_identities,
)
from .test_layer0_integration import (
    MOCK,
    ROOT,
    stdio_config,
    stdio_processes,
)
from .test_layer1_perception_unit import DiskStore

ALLOWED_BLOCKER_READ_TOOLS = frozenset(
    {"get_bridge_status", "get_turn_overview", "get_pending_city_capture"}
)
"""阻塞扫描阶段唯一允许出现的只读工具名集合。"""

ALLOWED_SYNC_READ_TOOLS = frozenset(
    {
        "get_bridge_status",
        "get_turn_overview",
        "get_empire_intel",
        "get_game_metadata",
        "get_explored_map",
        "get_city_states_overview",
        "get_notifications",
    }
)
"""同步阶段唯一允许出现的只读同步工具名集合。"""

SYNC_READ_TOOL_SEQUENCE = (
    "get_bridge_status",
    "get_turn_overview",
    "get_empire_intel",
    "get_game_metadata",
    "get_explored_map",
    "get_city_states_overview",
    "get_notifications",
)
"""真实 MOCK 同步阶段的确定性只读工具调用顺序。"""

ALLOWED_TACTICAL_READ_TOOLS = frozenset(
    {"get_unit_context_and_candidates", "preview_unit_path"}
)
"""战术查询阶段唯一允许出现的只读工具名集合。"""

FORBIDDEN_STATE_CHANGING_TOOLS = frozenset(
    {
        "adopt_policy",
        "choose_archaeology_action",
        "choose_free_great_person",
        "choose_ideology",
        "end_turn",
        "execute_city_attack",
        "execute_city_state_action",
        "execute_diplomacy_action",
        "execute_unit_mission",
        "execute_unit_step",
        "execute_world_congress_action",
        "found_or_enhance_religion",
        "found_pantheon",
        "load_turn_snapshot",
        "manage_city_citizens",
        "manage_city_queue_and_buildings",
        "manage_city_status",
        "manage_espionage",
        "manage_great_works",
        "manage_trade_unit",
        "promote_unit",
        "propose_or_execute_deal",
        "purchase_city_asset",
        "resolve_city_capture",
        "respond_to_diplo_prompt",
        "save_turn_snapshot",
        "set_city_production",
        "set_faith_purchase_preference",
        "set_research_tech",
        "switch_to_live",
        "wait_for_next_turn",
    }
)
"""全生命周期严格禁止出现的写操作或状态变更工具名集合。"""

REACHABILITY_VALUES = frozenset({"REACHABLE", "UNREACHABLE", "UNKNOWN"})
"""路径预演可达性枚举的合法取值集合。"""

DESTINATION_VISIBILITY_VALUES = frozenset({"VISIBLE", "REVEALED_FOG", "UNEXPLORED"})
"""路径预演目标格可见性枚举的合法取值集合。"""

FIELD_SOURCE_VALUES = frozenset({"NATIVE", "PYTHON_ESTIMATE", "MOCK", "UNKNOWN"})
"""路径预演字段来源标注枚举的合法取值集合。"""

PREVIEW_ITEM_FIELDS = (
    "target_x",
    "target_y",
    "label",
    "destination_visibility",
    "reachability",
    "next_step",
    "turn1_end",
    "estimated_turns",
    "waypoints",
    "blocked_reason",
    "sources",
)
"""路径预演单项返回对象的完整字段名序列。"""

EXPECTED_ESTIMATE_SOURCES = {
    "reachability": "PYTHON_ESTIMATE",
    "next_step": "PYTHON_ESTIMATE",
    "turn1_end": "PYTHON_ESTIMATE",
    "estimated_turns": "PYTHON_ESTIMATE",
    "waypoints": "PYTHON_ESTIMATE",
}
"""已规划路径字段全部由共享 Python 规划器估算时的确定性来源标注。"""

EXPECTED_UNKNOWN_SOURCES = {
    "reachability": "PYTHON_ESTIMATE",
    "next_step": "UNKNOWN",
    "turn1_end": "UNKNOWN",
    "estimated_turns": "UNKNOWN",
    "waypoints": "UNKNOWN",
}
"""未返回路径段时仅可达性有估算来源、其余字段固定为 UNKNOWN 的来源标注。"""


def _preview_expectation(
    target_x: int,
    target_y: int,
    *,
    visibility: str,
    reachability: str,
    next_step: tuple[int, int] | None,
    turn1_end: tuple[int, int] | None,
    estimated_turns: int | None,
    waypoints: tuple[tuple[int, int, int], ...],
    blocked_reason: str | None,
    sources: dict[str, str],
) -> dict[str, Any]:
    """构造单一固定坐标的完整精确路径预演期望载荷。"""
    return {
        "target_x": target_x,
        "target_y": target_y,
        "label": None,
        "destination_visibility": visibility,
        "reachability": reachability,
        "next_step": None if next_step is None else {"x": next_step[0], "y": next_step[1]},
        "turn1_end": None if turn1_end is None else {"x": turn1_end[0], "y": turn1_end[1]},
        "estimated_turns": estimated_turns,
        "waypoints": [{"x": x, "y": y, "turn": turn} for x, y, turn in waypoints],
        "blocked_reason": blocked_reason,
        "sources": dict(sources),
    }


EXPECTED_PATH_PREVIEWS_BY_COORD = {
    (15, 18): _preview_expectation(
        15,
        18,
        visibility="VISIBLE",
        reachability="REACHABLE",
        next_step=(15, 18),
        turn1_end=(15, 18),
        estimated_turns=1,
        waypoints=((15, 18, 1),),
        blocked_reason=None,
        sources=EXPECTED_ESTIMATE_SOURCES,
    ),
    (14, 18): _preview_expectation(
        14,
        18,
        visibility="VISIBLE",
        reachability="REACHABLE",
        next_step=None,
        turn1_end=(14, 18),
        estimated_turns=0,
        waypoints=(),
        blocked_reason=None,
        sources=EXPECTED_ESTIMATE_SOURCES,
    ),
    (14, 19): _preview_expectation(
        14,
        19,
        visibility="VISIBLE",
        reachability="REACHABLE",
        next_step=(14, 19),
        turn1_end=(14, 19),
        estimated_turns=1,
        waypoints=((14, 19, 1),),
        blocked_reason=None,
        sources=EXPECTED_ESTIMATE_SOURCES,
    ),
    (13, 19): _preview_expectation(
        13,
        19,
        visibility="VISIBLE",
        reachability="REACHABLE",
        next_step=(13, 19),
        turn1_end=(13, 19),
        estimated_turns=1,
        waypoints=((13, 19, 1),),
        blocked_reason=None,
        sources=EXPECTED_ESTIMATE_SOURCES,
    ),
    (12, 18): _preview_expectation(
        12,
        18,
        visibility="VISIBLE",
        reachability="REACHABLE",
        next_step=(13, 18),
        turn1_end=(12, 18),
        estimated_turns=1,
        waypoints=((13, 18, 1), (12, 18, 1)),
        blocked_reason=None,
        sources=EXPECTED_ESTIMATE_SOURCES,
    ),
    (17, 17): _preview_expectation(
        17,
        17,
        visibility="UNEXPLORED",
        reachability="UNKNOWN",
        next_step=None,
        turn1_end=None,
        estimated_turns=None,
        waypoints=(),
        blocked_reason="TARGET_UNEXPLORED",
        sources=EXPECTED_UNKNOWN_SOURCES,
    ),
    (20, 20): _preview_expectation(
        20,
        20,
        visibility="UNEXPLORED",
        reachability="UNKNOWN",
        next_step=None,
        turn1_end=None,
        estimated_turns=None,
        waypoints=(),
        blocked_reason="TARGET_UNEXPLORED",
        sources=EXPECTED_UNKNOWN_SOURCES,
    ),
    (99, 99): _preview_expectation(
        99,
        99,
        visibility="UNEXPLORED",
        reachability="UNREACHABLE",
        next_step=None,
        turn1_end=None,
        estimated_turns=None,
        waypoints=(),
        blocked_reason="TARGET_OUT_OF_BOUNDS",
        sources=EXPECTED_UNKNOWN_SOURCES,
    ),
    (30, 30): _preview_expectation(
        30,
        30,
        visibility="UNEXPLORED",
        reachability="UNREACHABLE",
        next_step=None,
        turn1_end=None,
        estimated_turns=None,
        waypoints=(),
        blocked_reason="TARGET_OUT_OF_BOUNDS",
        sources=EXPECTED_UNKNOWN_SOURCES,
    ),
    (16, 18): _preview_expectation(
        16,
        18,
        visibility="VISIBLE",
        reachability="REACHABLE",
        next_step=(15, 18),
        turn1_end=(16, 18),
        estimated_turns=1,
        waypoints=((15, 18, 1), (16, 18, 1)),
        blocked_reason=None,
        sources=EXPECTED_ESTIMATE_SOURCES,
    ),
    (16, 17): _preview_expectation(
        16,
        17,
        visibility="REVEALED_FOG",
        reachability="REACHABLE",
        next_step=(15, 18),
        turn1_end=(15, 17),
        estimated_turns=2,
        waypoints=((15, 18, 1), (15, 17, 1), (16, 17, 2)),
        blocked_reason=None,
        sources=EXPECTED_ESTIMATE_SOURCES,
    ),
    (15, 17): _preview_expectation(
        15,
        17,
        visibility="VISIBLE",
        reachability="REACHABLE",
        next_step=(15, 18),
        turn1_end=(15, 17),
        estimated_turns=1,
        waypoints=((15, 18, 1), (15, 17, 1)),
        blocked_reason=None,
        sources=EXPECTED_ESTIMATE_SOURCES,
    ),
    (14, 17): _preview_expectation(
        14,
        17,
        visibility="VISIBLE",
        reachability="UNREACHABLE",
        next_step=None,
        turn1_end=None,
        estimated_turns=None,
        waypoints=(),
        blocked_reason="BLOCKED_BY_VISIBLE_ENEMY",
        sources=EXPECTED_UNKNOWN_SOURCES,
    ),
    (18, 18): _preview_expectation(
        18,
        18,
        visibility="UNEXPLORED",
        reachability="UNKNOWN",
        next_step=None,
        turn1_end=None,
        estimated_turns=None,
        waypoints=(),
        blocked_reason="TARGET_UNEXPLORED",
        sources=EXPECTED_UNKNOWN_SOURCES,
    ),
}
"""16 目标批量路径预演中每个固定坐标的真实 MOCK 精确期望结果。"""


def _assert_preview_item(actual: dict[str, Any], expected: dict[str, Any]) -> None:
    """按固定坐标的完整期望载荷逐字段严格核对单个路径预演返回项。"""
    assert isinstance(actual, dict)
    assert set(actual) == set(PREVIEW_ITEM_FIELDS)
    assert set(expected) == set(PREVIEW_ITEM_FIELDS)
    for field in PREVIEW_ITEM_FIELDS:
        assert actual[field] == expected[field], f"路径预演字段 {field} 与固定坐标期望不符"
        assert type(actual[field]) is type(expected[field])
    assert actual["reachability"] in REACHABILITY_VALUES
    assert actual["destination_visibility"] in DESTINATION_VISIBILITY_VALUES
    assert set(actual["sources"]) == {
        "reachability",
        "next_step",
        "turn1_end",
        "estimated_turns",
        "waypoints",
    }
    assert all(source in FIELD_SOURCE_VALUES for source in actual["sources"].values())
    if expected["reachability"] != "REACHABLE":
        assert actual["estimated_turns"] is None
        assert actual["waypoints"] == []
        assert actual["next_step"] is None
        assert actual["turn1_end"] is None


def _count_preview_calls(tool_trace: list[str]) -> int:
    """统计工具名轨迹中 `preview_unit_path` 的累计调用次数。"""
    return sum(1 for name in tool_trace if name == "preview_unit_path")


def _variant_stdio_config(snapshot_path: Path, tmp_path: Path) -> GameAdapterTransportConfig:
    """直接以隔离变体快照作为 `--mock-snapshot` 启动真实 stdio MOCK 进程。"""
    return GameAdapterTransportConfig(
        stdio=StdioTransportConfig.for_civ5_mcp(
            mock_snapshot_path=snapshot_path,
            snapshots_dir=tmp_path,
            cwd=ROOT,
        )
    )


def _record_process_pids(
    processes: list[Any], seen_identities: set[ProcessIdentity]
) -> None:
    """在进程存活期间累积 PID 和创建时间，避免退出后将复用的 PID 误认作原进程。"""
    for process in list(processes):
        seen_identities.update(capture_process_tree_identities(process))


async def _close_and_verify_processes(
    state: AdapterState, processes: list[Any], seen_identities: set[ProcessIdentity]
) -> None:
    """无论前置步骤结果如何，先关闭适配器，再等待并断言全部关联进程已退出。"""
    _record_process_pids(processes, seen_identities)
    errors: list[BaseException] = []
    try:
        await asyncio.wait_for(state.aclose(), 15)
    except BaseException as exc:
        errors.append(exc)
    _record_process_pids(processes, seen_identities)
    for process in list(processes):
        if getattr(process, "returncode", None) is None:
            try:
                await asyncio.wait_for(process.wait(), 10)
            except BaseException as exc:
                errors.append(exc)
    _record_process_pids(processes, seen_identities)
    for process in list(processes):
        if process.returncode is None:
            errors.append(AssertionError("MCP 子进程关闭后缺少退出码"))
    try:
        await asyncio.to_thread(assert_process_tree_identities_exited, seen_identities)
    except BaseException as exc:
        errors.append(exc)
    if errors:
        if len(errors) == 1:
            raise errors[0]
        raise BaseExceptionGroup("MCP 进程回收与退出校验失败", errors)


def _create_blocker_variant_snapshot(tmp_path: Path) -> Path:
    """在临时目录派生关闭政策与晋升阻塞的快照副本，使 MOCK 动态状态命中单位 101 阻塞。

    默认快照动态回传的政策阻塞不含实体引用；为验证同步后短码命中与缓存失效后的原生整数回落，
    仅在测试隔离目录写入副本，作为 `--mock-snapshot` 直接启动真实 stdio MOCK 进程，
    绝不修改仓库 `data/` 下的原始快照文件，也不通过 `load_turn_snapshot` 中途换快照。
    """
    document = json.loads(MOCK.read_text(encoding="utf-8"))
    document["policy_options"]["policies_disabled"] = True
    promotion = document["unit_promotions"]["103"]
    promotion["is_promotion_ready"] = False
    promotion["can_promote"] = False
    promotion["available_promotions"] = []
    target = tmp_path / "e2_mock_unit_blocker_snapshot.json"
    target.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return target


async def test_layer2_e2_mock_sync_and_tactical_alignment(tmp_path, stdio_processes, monkeypatch):
    """真实 MOCK 下验证同步落图、短码血量对账、双轨战术查询与 0/1/16/17 路径预演边界。"""
    store = DiskStore(tmp_path)
    state = AdapterState(config=stdio_config(tmp_path), asset_store=store)
    tactical = TacticalQueryOperations(state)
    blocker_operations = BlockerScanOperations(state)
    assert isinstance(blocker_operations, BlockerScanOperations)
    tool_trace: list[str] = []
    seen_identities: set[ProcessIdentity] = set()
    original_call = state.call_tool

    async def record_call(name, args, **options):
        """仅追加工具名并原样转发真实协议请求，每次调用前后实时采样子进程树。"""
        tool_trace.append(name)
        _record_process_pids(stdio_processes, seen_identities)
        try:
            return await original_call(name, args, **options)
        finally:
            _record_process_pids(stdio_processes, seen_identities)

    monkeypatch.setattr(state, "call_tool", record_call)
    body_exc: BaseException | None = None
    pre_close_trace_len = 0
    try:
        context = await asyncio.wait_for(
            tactical.sync_turn_context(game_id_override="e2-mock-turn45"), 30
        )
        assert isinstance(context, TurnSyncContextDTO)
        assert context.game_id == "e2-mock-turn45"
        assert context.turn_number == 45
        assert context.turn_seq >= 0
        assert len(stdio_processes) == 1
        _record_process_pids(stdio_processes, seen_identities)
        assert stdio_processes[0].pid in {item.pid for item in seen_identities}

        image_ref = context.overview_image_ref
        image_path = store.resolve_local_path(image_ref.image_ref_id)
        assert image_path.is_file()
        assert image_path.resolve().is_relative_to(tmp_path.resolve())
        assert image_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(image_path) as image:
            image.load()
            assert image.size == (image_ref.viewport.width_px, image_ref.viewport.height_px)
        assert image_ref.game_id == "e2-mock-turn45"
        assert image_ref.turn_number == 45

        assert context.short_code_table_md.strip()
        assert context.scalar_digest.strip()
        assert context.short_codes
        assert context.survival_snapshot

        expected_units = {
            101: ("UNIT_SCOUT", "SCOUT", 100, "U1", (14, 18)),
            102: ("UNIT_COMPOSITE_BOWMAN", "COMPOSITE_BOWMAN", 100, "U2", (13, 17)),
            103: ("UNIT_SPEARMAN", "SPEARMAN", 95, "U3", (13, 18)),
        }
        codes_by_unit: dict[int, str] = {}
        for entry in context.short_codes:
            if entry.entity_kind is Kind.OUR_UNIT:
                owner_text, raw_text, _ = entry.entity_id.split(":", 2)
                assert owner_text == "0"
                codes_by_unit[int(raw_text)] = entry.short_code
        assert {unit_id: codes_by_unit.get(unit_id) for unit_id in expected_units} == {
            unit_id: expected[3] for unit_id, expected in expected_units.items()
        }
        table_rows: dict[str, list[str]] = {}
        for line in context.short_code_table_md.splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) == 5 and cells[0] in {expected[3] for expected in expected_units.values()}:
                table_rows[cells[0]] = cells
        assert set(table_rows) == {"U1", "U2", "U3"}
        survival = {item.unit_id: item for item in context.survival_snapshot}
        assert set(expected_units) <= set(survival)
        for unit_id, (unit_type, normalized_type, hp, code, coord) in expected_units.items():
            row = table_rows[code]
            assert f"0:{unit_id}:{normalized_type}" in row[2]
            assert row[4] == f"{coord[0]},{coord[1]}"
            item = survival[unit_id]
            assert item.short_code == code
            assert item.hp == hp
            assert item.unit_type == unit_type
            assert item.alive is True
            assert f"单位 {unit_id} {unit_type} HP{hp}/100 " in context.scalar_digest

        snapshot_101_int = await asyncio.wait_for(tactical.get_tactical_candidates(101), 20)
        snapshot_101_code = await asyncio.wait_for(tactical.get_tactical_candidates("U1"), 20)
        assert snapshot_101_int.unit_ref == 101
        assert snapshot_101_code.unit_ref == "U1"
        for snapshot in (snapshot_101_int, snapshot_101_code):
            assert snapshot.resolved_unit_id == 101
            assert snapshot.short_code == "U1"
            assert snapshot.visible_enemy_count == 1
            payload = snapshot.unit_context_payload
            assert {"unit", "surrounding_tiles", "candidate_actions"} <= payload.keys()
            assert payload["unit"]["unit_id"] == 101
            actions = payload["candidate_actions"]
            assert isinstance(actions, list) and actions
            assert [action["action_id"] for action in actions] == [
                f"ACT_{index:02d}" for index in range(1, len(actions) + 1)
            ]
            assert all(
                {"action_id", "action_type", "target_x", "target_y"} <= action.keys()
                for action in actions
            )
        assert snapshot_101_int.model_dump(exclude={"unit_ref"}) == snapshot_101_code.model_dump(
            exclude={"unit_ref"}
        )
        melee_101 = [
            action
            for action in snapshot_101_int.unit_context_payload["candidate_actions"]
            if action["action_type"] == "MELEE_ATTACK"
        ]
        assert melee_101 and melee_101[0]["combat_preview"] is not None
        assert melee_101[0]["combat_preview"]["target_enemy_type"] == "UNIT_BARBARIAN_ARCHER"
        assert melee_101[0]["combat_preview"]["target_hp_before"] == 35

        snapshot_102_int = await asyncio.wait_for(tactical.get_tactical_candidates(102), 20)
        snapshot_102_code = await asyncio.wait_for(tactical.get_tactical_candidates("U2"), 20)
        assert snapshot_102_int.unit_ref == 102
        assert snapshot_102_code.unit_ref == "U2"
        for snapshot in (snapshot_102_int, snapshot_102_code):
            assert snapshot.resolved_unit_id == 102
            assert snapshot.short_code == "U2"
            assert snapshot.visible_enemy_count == 1
            payload = snapshot.unit_context_payload
            assert {"unit", "surrounding_tiles", "candidate_actions"} <= payload.keys()
            assert payload["unit"]["unit_id"] == 102
            actions = payload["candidate_actions"]
            assert isinstance(actions, list) and actions
            assert all(
                {"action_id", "action_type", "target_x", "target_y"} <= action.keys()
                for action in actions
            )
        assert snapshot_102_int.model_dump(exclude={"unit_ref"}) == snapshot_102_code.model_dump(
            exclude={"unit_ref"}
        )
        ranged_102 = [
            action
            for action in snapshot_102_int.unit_context_payload["candidate_actions"]
            if action["action_type"] == "RANGE_ATTACK"
        ]
        assert ranged_102 and ranged_102[0]["combat_preview"] is not None
        assert ranged_102[0]["combat_preview"]["target_enemy_type"] == "UNIT_BARBARIAN_ARCHER"
        assert ranged_102[0]["combat_preview"]["target_hp_before"] == 35

        snapshot_103_int = await asyncio.wait_for(tactical.get_tactical_candidates(103), 20)
        snapshot_103_code = await asyncio.wait_for(tactical.get_tactical_candidates("U3"), 20)
        assert snapshot_103_int.resolved_unit_id == 103
        assert snapshot_103_code.resolved_unit_id == 103
        assert snapshot_103_int.short_code == "U3"
        assert snapshot_103_code.short_code == "U3"
        assert snapshot_103_int.visible_enemy_count == 1
        assert snapshot_103_int.model_dump(exclude={"unit_ref"}) == snapshot_103_code.model_dump(
            exclude={"unit_ref"}
        )
        assert snapshot_103_int.unit_context_payload["candidate_actions"]

        preview_before = _count_preview_calls(tool_trace)
        trace_before = len(tool_trace)
        zero_targets = await asyncio.wait_for(tactical.get_tactical_candidates(101), 20)
        assert zero_targets.path_previews == []
        assert _count_preview_calls(tool_trace) - preview_before == 0
        assert tool_trace[trace_before:] == ["get_unit_context_and_candidates"]

        preview_before = _count_preview_calls(tool_trace)
        trace_before = len(tool_trace)
        single_target = await asyncio.wait_for(
            tactical.get_tactical_candidates("U1", target_coords=((15, 18),)), 20
        )
        assert _count_preview_calls(tool_trace) - preview_before == 1
        assert tool_trace[trace_before:] == ["get_unit_context_and_candidates", "preview_unit_path"]
        assert len(single_target.path_previews) == 1
        single_item = single_target.path_previews[0]
        assert (single_item["target_x"], single_item["target_y"]) == (15, 18)
        _assert_preview_item(single_item, EXPECTED_PATH_PREVIEWS_BY_COORD[(15, 18)])

        targets_16 = (
            (15, 18),
            (14, 18),
            (15, 18),
            (14, 19),
            (13, 19),
            (12, 18),
            (17, 17),
            (17, 17),
            (20, 20),
            (99, 99),
            (30, 30),
            (16, 18),
            (16, 17),
            (15, 17),
            (14, 17),
            (18, 18),
        )
        assert set(targets_16) == set(EXPECTED_PATH_PREVIEWS_BY_COORD)
        preview_before = _count_preview_calls(tool_trace)
        trace_before = len(tool_trace)
        batch_16 = await asyncio.wait_for(
            tactical.get_tactical_candidates(101, target_coords=targets_16), 20
        )
        assert _count_preview_calls(tool_trace) - preview_before == 1
        assert tool_trace[trace_before:] == ["get_unit_context_and_candidates", "preview_unit_path"]
        assert len(batch_16.path_previews) == 16
        assert [
            (item["target_x"], item["target_y"]) for item in batch_16.path_previews
        ] == list(targets_16)
        for item, coord in zip(batch_16.path_previews, targets_16, strict=True):
            assert (item["target_x"], item["target_y"]) == coord
            _assert_preview_item(item, EXPECTED_PATH_PREVIEWS_BY_COORD[coord])
        for duplicate_left, duplicate_right in ((0, 2), (6, 7)):
            assert targets_16[duplicate_left] == targets_16[duplicate_right]
            left_item = batch_16.path_previews[duplicate_left]
            right_item = batch_16.path_previews[duplicate_right]
            assert left_item == right_item
            for field in PREVIEW_ITEM_FIELDS:
                assert left_item[field] == right_item[field]
                assert type(left_item[field]) is type(right_item[field])

        trace_before_invalid = list(tool_trace)
        for invalid_targets in (
            tuple((15, 18) for _ in range(17)),
            ((14,),),
            ((True, 17),),
        ):
            with pytest.raises(ValueError):
                await tactical.get_tactical_candidates(101, target_coords=invalid_targets)
        assert tool_trace == trace_before_invalid
        assert "load_turn_snapshot" not in tool_trace
        assert not any(name in FORBIDDEN_STATE_CHANGING_TOOLS for name in tool_trace)
        assert set(tool_trace) <= (ALLOWED_SYNC_READ_TOOLS | ALLOWED_TACTICAL_READ_TOOLS)
        pre_close_trace_len = len(tool_trace)
    except BaseException as exc:
        pre_close_trace_len = len(tool_trace)
        body_exc = exc
        raise
    finally:
        cleanup_exc: BaseException | None = None
        try:
            await _close_and_verify_processes(state, stdio_processes, seen_identities)
        except BaseException as exc:
            cleanup_exc = exc
        trace_exc: BaseException | None = None
        try:
            assert len(tool_trace) == pre_close_trace_len, (
                f"关闭期间出现新增工具调用: {tool_trace[pre_close_trace_len:]}"
            )
            assert set(tool_trace) <= (ALLOWED_SYNC_READ_TOOLS | ALLOWED_TACTICAL_READ_TOOLS)
            assert not any(name in FORBIDDEN_STATE_CHANGING_TOOLS for name in tool_trace)
        except BaseException as exc:
            trace_exc = exc
        post_errors = [err for err in (cleanup_exc, trace_exc) if err is not None]
        if body_exc is not None:
            if post_errors:
                raise BaseExceptionGroup(
                    "测试主体与进程回收/关闭后轨迹复核均失败", [body_exc, *post_errors]
                ) from None
        elif len(post_errors) == 1:
            raise post_errors[0]
        elif post_errors:
            raise BaseExceptionGroup("MCP 进程回收与关闭后轨迹复核均失败", post_errors)


async def test_layer2_e2_mock_blockers_and_cleanup(tmp_path, stdio_processes, monkeypatch):
    """真实 MOCK 下验证阻塞扫描只读一致、失效后整数回落、进程回收及关闭后快速拒绝。"""
    variant_snapshot = _create_blocker_variant_snapshot(tmp_path)
    store = DiskStore(tmp_path)
    state = AdapterState(
        config=_variant_stdio_config(variant_snapshot, tmp_path), asset_store=store
    )
    tactical = TacticalQueryOperations(state)
    blocker_operations = BlockerScanOperations(state)
    tool_trace: list[str] = []
    seen_identities: set[ProcessIdentity] = set()
    original_call = state.call_tool

    async def record_call(name, args, **options):
        """从进程启动前起记录全部工具名，并在每次调用前后实时采样子进程树。"""
        tool_trace.append(name)
        _record_process_pids(stdio_processes, seen_identities)
        try:
            return await original_call(name, args, **options)
        finally:
            _record_process_pids(stdio_processes, seen_identities)

    monkeypatch.setattr(state, "call_tool", record_call)
    body_exc: BaseException | None = None
    pre_close_trace_len: int | None = None
    try:
        assert tool_trace == []
        sync_start = len(tool_trace)
        context = await asyncio.wait_for(
            tactical.sync_turn_context(game_id_override="e2-mock-blockers"), 30
        )
        sync_trace = tool_trace[sync_start:]
        assert sync_trace == list(SYNC_READ_TOOL_SEQUENCE)
        assert set(sync_trace) <= ALLOWED_SYNC_READ_TOOLS
        assert "load_turn_snapshot" not in sync_trace
        assert not any(name in FORBIDDEN_STATE_CHANGING_TOOLS for name in sync_trace)
        assert isinstance(context, TurnSyncContextDTO)
        assert context.game_id == "e2-mock-blockers"
        assert context.turn_number == 45
        assert len(stdio_processes) == 1
        _record_process_pids(stdio_processes, seen_identities)
        assert stdio_processes[0].pid in {item.pid for item in seen_identities}
        resolved_unit = state.resolve_entity(101, "UNIT")
        assert resolved_unit is not None and resolved_unit.short_code == "U1"

        scan_start = len(tool_trace)
        found_blockers = await asyncio.wait_for(
            blocker_operations.scan_turn_blockers(), 20
        )
        scan_end = len(tool_trace)
        scan_trace = tool_trace[scan_start:scan_end]
        assert scan_trace == ["get_bridge_status", "get_pending_city_capture"]
        assert set(scan_trace) <= ALLOWED_BLOCKER_READ_TOOLS
        assert "load_turn_snapshot" not in scan_trace
        assert not any(name in FORBIDDEN_STATE_CHANGING_TOOLS for name in scan_trace)

        inspect_start = len(tool_trace)
        async with state.operation():
            bridge_reply = await state.call_tool(
                "get_bridge_status",
                {"include_end_turn_status": True},
                expected_model=BridgeStatusDTO,
            )
            capture_reply = await state.call_tool(
                "get_pending_city_capture",
                {},
                expected_model=PendingCityCaptureDTO,
            )
        inspect_trace = tool_trace[inspect_start:]
        assert inspect_trace == ["get_bridge_status", "get_pending_city_capture"]
        assert set(inspect_trace) <= ALLOWED_BLOCKER_READ_TOOLS
        assert bridge_reply.kind is McpOutcomeKind.OK
        assert capture_reply.kind is McpOutcomeKind.OK
        bridge_status = bridge_reply.model
        assert isinstance(bridge_status, BridgeStatusDTO)
        end_turn_status = bridge_status.end_turn_status
        assert end_turn_status is not None
        assert end_turn_status.blocking_type_name == "ENDTURN_BLOCKING_UNITS"
        assert end_turn_status.blocking_unit_id == 101
        assert end_turn_status.blocking_city_id is None
        capture = capture_reply.model
        assert isinstance(capture, PendingCityCaptureDTO)
        assert capture.has_pending_capture is False

        assert len(found_blockers) == 1
        blocker = found_blockers[0]
        assert isinstance(blocker, TurnBlockerSummaryDTO)
        assert blocker.blocker_type == end_turn_status.blocking_type_name
        assert blocker.requires_human_or_tier1 is ENDTURN_BLOCKING_ESCALATION_MAP[
            end_turn_status.blocking_type_name
        ]
        assert blocker.requires_human_or_tier1 is False
        assert blocker.entity_ref == "U1"
        assert blocker.description == end_turn_status.notification_summary.strip()
        assert set(tool_trace[scan_start:]) <= ALLOWED_BLOCKER_READ_TOOLS

        state.invalidate()
        assert state.resolve_entity("U1") is None
        assert state.resolve_entity(101, "UNIT") is None
        rescan_start = len(tool_trace)
        found_again = await asyncio.wait_for(
            blocker_operations.scan_turn_blockers(), 20
        )
        rescan_end = len(tool_trace)
        rescan_trace = tool_trace[rescan_start:rescan_end]
        assert rescan_trace == ["get_bridge_status", "get_pending_city_capture"]
        assert set(rescan_trace) <= ALLOWED_BLOCKER_READ_TOOLS
        assert "load_turn_snapshot" not in rescan_trace
        assert not any(name in FORBIDDEN_STATE_CHANGING_TOOLS for name in rescan_trace)
        assert len(found_again) == 1
        blocker_after = found_again[0]
        assert isinstance(blocker_after, TurnBlockerSummaryDTO)
        assert blocker_after.blocker_type == blocker.blocker_type
        assert blocker_after.requires_human_or_tier1 is blocker.requires_human_or_tier1
        assert blocker_after.description == blocker.description
        assert type(blocker_after.entity_ref) is int
        assert blocker_after.entity_ref == end_turn_status.blocking_unit_id == 101
        assert found_again == [blocker.model_copy(update={"entity_ref": 101})]
        assert all(name in ALLOWED_BLOCKER_READ_TOOLS for name in tool_trace[scan_start:])

        pre_close_trace_len = len(tool_trace)
        await asyncio.wait_for(state.aclose(), 15)
        assert len(tool_trace) == pre_close_trace_len, (
            f"首次 aclose 期间出现新增工具调用: {tool_trace[pre_close_trace_len:]}"
        )
        _record_process_pids(stdio_processes, seen_identities)
        await asyncio.wait_for(stdio_processes[0].wait(), 10)
        assert stdio_processes[0].returncode is not None
        await asyncio.to_thread(assert_process_tree_identities_exited, seen_identities)

        closed_operations = (
            lambda: tactical.sync_turn_context(game_id_override="e2-mock-after-close"),
            lambda: tactical.get_tactical_candidates(101),
            lambda: blocker_operations.scan_turn_blockers(),
        )
        assert len(closed_operations) == 3
        for operation in closed_operations:
            start = time.monotonic()
            with pytest.raises(GameAdapterFaultError) as error:
                await asyncio.wait_for(operation(), 1)
            assert time.monotonic() - start < 1
            assert error.value.code == "ADAPTER_UNAVAILABLE"
            assert not error.value.retryable
            assert len(tool_trace) == pre_close_trace_len, (
                f"关闭后入口调用出现新增工具调用: {tool_trace[pre_close_trace_len:]}"
            )
        assert len(tool_trace) == pre_close_trace_len
        assert set(tool_trace) <= (ALLOWED_SYNC_READ_TOOLS | ALLOWED_BLOCKER_READ_TOOLS)
        assert "load_turn_snapshot" not in tool_trace
        assert not any(name in FORBIDDEN_STATE_CHANGING_TOOLS for name in tool_trace)
        assert all(name in ALLOWED_BLOCKER_READ_TOOLS for name in tool_trace[scan_start:])
    except BaseException as exc:
        if pre_close_trace_len is None:
            pre_close_trace_len = len(tool_trace)
        body_exc = exc
        raise
    finally:
        cleanup_exc: BaseException | None = None
        try:
            await _close_and_verify_processes(state, stdio_processes, seen_identities)
        except BaseException as exc:
            cleanup_exc = exc
        trace_exc: BaseException | None = None
        try:
            assert pre_close_trace_len is not None
            assert len(tool_trace) == pre_close_trace_len, (
                f"finally 关闭期间出现新增工具调用: {tool_trace[pre_close_trace_len:]}"
            )
            assert set(tool_trace) <= (ALLOWED_SYNC_READ_TOOLS | ALLOWED_BLOCKER_READ_TOOLS)
            assert "load_turn_snapshot" not in tool_trace
            assert not any(name in FORBIDDEN_STATE_CHANGING_TOOLS for name in tool_trace)
        except BaseException as exc:
            trace_exc = exc
        post_errors = [err for err in (cleanup_exc, trace_exc) if err is not None]
        if body_exc is not None:
            if post_errors:
                raise BaseExceptionGroup(
                    "测试主体与进程回收/关闭后轨迹复核均失败", [body_exc, *post_errors]
                ) from None
        elif len(post_errors) == 1:
            raise post_errors[0]
        elif post_errors:
            raise BaseExceptionGroup("MCP 进程回收与关闭后轨迹复核均失败", post_errors)

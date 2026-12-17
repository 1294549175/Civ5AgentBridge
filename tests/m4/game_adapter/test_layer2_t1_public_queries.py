"""M4-Pkg1-S3 T1-5（S3-AC-07 A）战术查询与当前阻塞公开闭环离线矩阵。

做什么：
    1. 全程经公开 `create_game_adapter()` 装配真实 `GameAdapterBundle`，仅在离线 MCP 传输边界
       注入内存流脚本回包，不替换被测 Operation、确认内核或状态机；
    2. 通过 `bundle.game_port.sync_turn_context`、`get_tactical_candidates` 与
       `scan_turn_blockers` 覆盖战术批量预演目标数 0/1/16/17、本地前拒非法坐标与非法单位引用、
       回包缺项/串号/重排协议故障、三态可达性与 `sources` 保真及副本隔离；
    3. 独立解析 `mod/Lua/CAB_Collector_Core.lua` 的 `ENDTURN_BLOCKING_ENUM_NAMES`（24 项，
       不从生产字典反推预期），逐项单阻塞参数化核验 `blocker_type`、`requires_human_or_tier1`
       （4 False / 20 True）、实体引用、说明文本与严格只读零写下行；
    4. 覆盖单独待决占领、阻塞与占领共存、同类同实体去重、陈旧占领重查恢复与二次陈旧故障、
       清障后收敛为空、无阻塞为空、未知阻塞保留并上提，以及状态缺失/不可结束补查概览的恢复与矛盾故障。

边界说明：
    全部资产与快照只写入仓外 `--basetemp` 的独立 `tmp_path`，不启动外部子进程或网络连接。
"""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any

import pytest

from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterBundle,
    McpSessionManager,
    create_game_adapter,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_blockers import PENDING_CITY_CAPTURE_BLOCKER_TYPE
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.city_gov import PendingCityCaptureDTO
from civ5_agent_console.schemas.game_state import CitySummaryDTO, EndTurnStatusDTO
from civ5_agent_console.schemas.world_map import (
    ExploredTileCityDTO,
    PreviewUnitPathResultDTO,
)

from .test_layer0_session_unit import MemoryTransportHarness, Reply, build_config, error_text_reply, ok_reply
from .test_layer1_perception_unit import (
    MAP,
    NOTES,
    OVERVIEW,
    STATES,
    STATUS,
    DiskStore,
    ScriptSession,
    _friendly,
    _tile,
)
from .test_layer2_tactical import (
    CONTEXT_TOOL,
    PREVIEW_TOOL,
    _build_preview_item,
    _build_unit_context,
)

BRIDGE_TOOL = "get_bridge_status"
OVERVIEW_TOOL = "get_turn_overview"
CAPTURE_TOOL = "get_pending_city_capture"
INTEL_TOOL = "get_empire_intel"
META_TOOL = "get_game_metadata"
NO_BLOCKING = "NO_BLOCKING"

# 独立于生产字典的预期分级：4 类常规战术阻塞不上提，其余 20 类上提 Tier 1 / 人类。
_EXPECTED_NON_ESCALATED: frozenset[str] = frozenset(
    {
        "ENDTURN_BLOCKING_UNITS",
        "ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS",
        "ENDTURN_BLOCKING_STACKED_UNITS",
        "ENDTURN_BLOCKING_CITY_RANGE_ATTACK",
    }
)
_UNIT_ENTITY_BLOCKERS: frozenset[str] = frozenset(
    {
        "ENDTURN_BLOCKING_UNITS",
        "ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS",
        "ENDTURN_BLOCKING_UNIT_PROMOTION",
        "ENDTURN_BLOCKING_STACKED_UNITS",
    }
)
_CITY_ENTITY_BLOCKERS: frozenset[str] = frozenset(
    {
        "ENDTURN_BLOCKING_PRODUCTION",
        "ENDTURN_BLOCKING_CITY_RANGE_ATTACK",
    }
)
_WRITE_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "end_turn",
        "wait_for_next_turn",
        "execute_unit_step",
        "promote_unit",
        "execute_unit_mission",
        "set_city_production",
        "purchase_city_asset",
        "execute_city_attack",
        "manage_city_status",
        "manage_city_citizens",
        "manage_city_queue_and_buildings",
        "resolve_city_capture",
        "set_research_tech",
        "adopt_policy",
        "found_pantheon",
        "found_or_enhance_religion",
        "set_faith_purchase_preference",
        "choose_ideology",
        "choose_free_great_person",
        "choose_archaeology_action",
        "propose_or_execute_deal",
        "execute_diplomacy_action",
        "respond_to_diplo_prompt",
        "execute_city_state_action",
        "manage_trade_unit",
        "manage_espionage",
        "execute_world_congress_action",
        "manage_great_works",
    }
)


def _confirm_payload(tool_name: str) -> dict[str, Any]:
    """构造可被协议识别为 `CONFIRM_REQUIRED` 的合法二次确认挑战载荷。"""
    return {
        "requires_confirmation": True,
        "status": "CONFIRMATION_REQUIRED",
        "tool_name": tool_name,
        "risk_category": "END_TURN",
        "confirm_token": "tok_publicqueries12345678",
        "expires_at_epoch": 4_000_000_000.0,
        "ttl_sec": 120.0,
        "action_summary": f"确认执行 {tool_name}",
        "preview_details": {"domain": "END_TURN"},
    }


@lru_cache(maxsize=1)
def _lua_endturn_blocking_enums() -> tuple[str, ...]:
    """独立读取 `mod/Lua/CAB_Collector_Core.lua` 并解析 `ENDTURN_BLOCKING_ENUM_NAMES` 列表。"""
    repo_root = Path(__file__).resolve().parents[3]
    lua_path = repo_root / "mod" / "Lua" / "CAB_Collector_Core.lua"
    source = lua_path.read_text(encoding="utf-8")
    match = re.search(
        r"local\s+ENDTURN_BLOCKING_ENUM_NAMES\s*=\s*\{(?P<body>.*?)\}",
        source,
        flags=re.DOTALL,
    )
    assert match is not None, "未在 CAB_Collector_Core.lua 中找到 ENDTURN_BLOCKING_ENUM_NAMES"
    names = tuple(re.findall(r'"(ENDTURN_BLOCKING_[A-Z0-9_]+)"', match.group("body")))
    assert len(names) == 24, f"Lua 枚举数量应为 24，实际 {len(names)}"
    assert len(set(names)) == 24, "Lua 枚举存在重复项"
    return names


def _world_with_city() -> ScriptSession:
    """构造含己方单位 7（U1）与己方城市 3（C1）的可同步盘面。"""
    world = ScriptSession()
    world.models[OVERVIEW].our_cities = [
        CitySummaryDTO(city_id=3, name="罗马", x=2, y=2, pop=4, hp=180, max_hp=200),
    ]
    world.tiles = [
        _friendly(7, 3, 2, "先锋"),
        _tile(
            2,
            2,
            city=ExploredTileCityDTO(city_id=3, owner_id=1, name="罗马", pop=4, hp=180, max_hp=200),
        ),
    ]
    return world


def _no_blocking_status() -> EndTurnStatusDTO:
    """构造可正常结束回合且无阻塞的 `EndTurnStatusDTO`。"""
    return EndTurnStatusDTO(
        is_turn_active=True,
        can_end_turn_now=True,
        blocking_type_id=-1,
        blocking_type_name=NO_BLOCKING,
    )


def _blocking_status(name: str, *, summary: str | None = None) -> EndTurnStatusDTO:
    """按给定阻塞枚举名构造单阻塞状态，并按枚举类别附带单位 7 或城市 3 引用。"""
    unit_id = 7 if name in _UNIT_ENTITY_BLOCKERS else None
    city_id = 3 if name in _CITY_ENTITY_BLOCKERS else None
    return EndTurnStatusDTO(
        is_turn_active=True,
        can_end_turn_now=False,
        blocking_type_id=1,
        blocking_type_name=name,
        blocking_unit_id=unit_id,
        blocking_city_id=city_id,
        notification_summary=summary,
    )


def _build_preview_model(unit_id: int, targets: list[dict[str, int]]) -> PreviewUnitPathResultDTO:
    """按请求目标顺序构造三态可达性预演模型（索引 mod 3 决定 REACHABLE/UNREACHABLE/UNKNOWN）。"""
    results = [
        _build_preview_item(index, target["target_x"], target["target_y"])
        for index, target in enumerate(targets)
    ]
    return PreviewUnitPathResultDTO(
        unit_id=unit_id,
        origin_x=3,
        origin_y=2,
        moves_left=2.0,
        max_moves=2.0,
        ignore_friendly_blocking=True,
        results=results,
    )


class QueryWire(MemoryTransportHarness):
    """保留真实 MCP 内存流协议栈，仅在服务端回包边界提供脚本盘面与工具回包队列。"""

    def __init__(self, world: ScriptSession | None = None) -> None:
        """绑定脚本盘面、下行参数记录、回包队列与可配置的阻塞状态。"""
        super().__init__(self._reply)
        self.world = world if world is not None else _world_with_city()
        self.raw_calls: list[tuple[str, dict[str, Any]]] = []
        self.queues: dict[str, deque[Reply]] = {}
        self.context_model = _build_unit_context()
        self.end_turn_status: EndTurnStatusDTO | None = None
        self.overview_end_turn_status: EndTurnStatusDTO | None = None

    def queue(self, tool: str, reply: Reply) -> None:
        """为指定工具排队一个按序消费的脚本回包。"""
        self.queues.setdefault(tool, deque()).append(reply)

    def queue_ok(self, tool: str, payload: dict[str, Any]) -> None:
        """为指定工具排队一个结构化正常回包。"""
        self.queue(tool, ok_reply(payload))

    def queue_error_text(self, tool: str, code: str, message: str) -> None:
        """为指定工具排队一个标准 `ToolErrorDTO` 错误回包。"""
        self.queue(tool, error_text_reply(code, message=message))

    def calls_for(self, tool: str) -> list[dict[str, Any]]:
        """返回指定工具按序记录的下行参数快照列表。"""
        return [args for name, args in self.raw_calls if name == tool]

    def tool_names(self) -> list[str]:
        """返回自上次清空以来按序记录的下行工具名列表。"""
        return [name for name, _ in self.raw_calls]

    def reset_calls(self) -> None:
        """清空下行记录，便于断言单次调用的精确零写工具序列。"""
        self.raw_calls.clear()

    def _reply(self, name: str, args: dict[str, Any]) -> Reply:
        """记录每次下行参数快照，并按队列优先、默认盘面次之的顺序返回线格式回包。"""
        snapshot = json.loads(json.dumps(args, ensure_ascii=False))
        self.raw_calls.append((name, snapshot))
        pending = self.queues.get(name)
        if pending:
            return pending.popleft()
        if name == MAP:
            page = self.world.page({key: value for key, value in args.items() if value is not None})
            return ok_reply(page.model_dump(mode="json"))
        if name == STATUS:
            model = self.world.models[STATUS].model_copy(update={"end_turn_status": self.end_turn_status})
            return ok_reply(model.model_dump(mode="json"))
        if name == OVERVIEW:
            model = self.world.models[OVERVIEW].model_copy(
                update={"end_turn_status": self.overview_end_turn_status},
            )
            return ok_reply(model.model_dump(mode="json"))
        if name in self.world.models:
            return ok_reply(self.world.models[name].model_dump(mode="json"))
        if name == CAPTURE_TOOL:
            return ok_reply({"has_pending_capture": False, "stale": False})
        if name == CONTEXT_TOOL:
            return ok_reply(self.context_model.model_dump(mode="json"))
        if name == PREVIEW_TOOL:
            model = _build_preview_model(args["unit_id"], args["targets"])
            return ok_reply(model.model_dump(mode="json"))
        pytest.fail(f"未预期的下行工具: {name}")


def _make_bundle(monkeypatch, root: Path, *, wire: QueryWire | None = None) -> tuple[GameAdapterBundle, QueryWire]:
    """经公开工厂装配真实 `GameAdapterBundle`，仅替换管理器传输工厂为离线内存流。"""
    root.mkdir(parents=True, exist_ok=True)
    active_wire = wire if wire is not None else QueryWire()
    bundle = create_game_adapter(
        config=build_config(default_call_timeout_sec=10.0, close_timeout_sec=10.0),
        asset_store=DiskStore(root),
    )
    manager = bundle.game_port._state._session
    assert type(manager) is McpSessionManager
    monkeypatch.setattr(manager, "_transport_factory", active_wire.factory)
    return bundle, active_wire


def _assert_zero_write_calls(wire: QueryWire) -> None:
    """断言扫描阶段未出现任何写工具或状态变更工具下行。"""
    assert all(name not in _WRITE_TOOL_NAMES for name in wire.tool_names())


# =============================================================================
# 一、 战术查询公开闭环（S3-AC-07 A）
# =============================================================================


@pytest.mark.parametrize(
    ("target_count", "expected_preview_calls", "expect_value_error"),
    [
        pytest.param(0, 0, False, id="targets-0"),
        pytest.param(1, 1, False, id="targets-1"),
        pytest.param(16, 1, False, id="targets-16"),
        pytest.param(17, 0, True, id="targets-17"),
    ],
)
async def test_layer2_t1_public_queries_tactical_target_batch_matrix(
    monkeypatch, tmp_path, target_count, expected_preview_calls, expect_value_error,
):
    """目标数 0/1/16/17 的 `preview_unit_path` 调用次数、结果保序保重复与超限前拒。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"batch-{target_count}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        if target_count == 16:
            coords = tuple(
                (4, 2) if idx in (0, 3, 15) else (10 + idx, 20 + idx)
                for idx in range(16)
            )
        else:
            coords = tuple((4 + idx, 2 + idx) for idx in range(target_count))
        if expect_value_error:
            with pytest.raises(ValueError):
                await bundle.game_port.get_tactical_candidates("U1", target_coords=coords)
            assert len(wire.calls_for(PREVIEW_TOOL)) == 0
            assert wire.calls_for(CONTEXT_TOOL) == []
            assert wire.raw_calls == []
            return
        snapshot = await bundle.game_port.get_tactical_candidates("U1", target_coords=coords)
        assert len(wire.calls_for(PREVIEW_TOOL)) == expected_preview_calls
        assert len(wire.calls_for(CONTEXT_TOOL)) == 1
        if target_count == 0:
            assert snapshot.path_previews == []
            assert wire.tool_names() == [CONTEXT_TOOL]
            return
        assert len(snapshot.path_previews) == target_count
        actual_coords = [
            (item["target_x"], item["target_y"]) for item in snapshot.path_previews
        ]
        assert actual_coords == list(coords)
        if target_count == 16:
            assert actual_coords.count((4, 2)) == 3
            assert wire.calls_for(PREVIEW_TOOL) == [{
                "unit_id": 7,
                "targets": [{"target_x": x, "target_y": y} for x, y in coords],
            }]
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    "bad_coords",
    [
        pytest.param(((14, 17, 1),), id="wrong-dim-3"),
        pytest.param(((14,),), id="wrong-dim-1"),
        pytest.param(((True, 17),), id="bool-x"),
        pytest.param(((14, False),), id="bool-y"),
        pytest.param(((14.0, 17),), id="float-x"),
        pytest.param((("14", 17),), id="string-x"),
        pytest.param(((None, 17),), id="none-x"),
        pytest.param([[14, 17]], id="list-item"),
        pytest.param({"x": 14, "y": 17}, id="mapping"),
        pytest.param("14,17", id="string"),
        pytest.param(((x, x) for x in range(2)), id="generator"),
        pytest.param(tuple((i, i) for i in range(17)), id="over-limit-17"),
    ],
)
async def test_layer2_t1_public_queries_tactical_invalid_target_coords_local_reject(
    monkeypatch, tmp_path, bad_coords,
):
    """错维、布尔、浮点、非序列与超限目标坐标本地前拒 `ValueError` 且零下行。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "bad-coords")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        with pytest.raises(ValueError):
            await bundle.game_port.get_tactical_candidates("U1", target_coords=bad_coords)
        assert wire.raw_calls == []
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    "bad_ref",
    [
        pytest.param(True, id="bool-true"),
        pytest.param(False, id="bool-false"),
        pytest.param("", id="empty"),
        pytest.param(" ", id="space"),
        pytest.param(" U1", id="leading-space"),
        pytest.param("U1 ", id="trailing-space"),
        pytest.param("U\t1", id="inner-tab"),
        pytest.param(7.0, id="float"),
        pytest.param(None, id="none"),
    ],
)
async def test_layer2_t1_public_queries_tactical_invalid_unit_ref_local_reject(
    monkeypatch, tmp_path, bad_ref,
):
    """非法 `unit_ref`（布尔、空白串、浮点、空值）本地前拒 `ValueError` 且零下行。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "bad-ref")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        with pytest.raises(ValueError):
            await bundle.game_port.get_tactical_candidates(bad_ref)
        assert wire.raw_calls == []
    finally:
        await bundle.game_port.aclose()


def _preview_defect_reply(defect: str, coords: tuple[tuple[int, int], ...]) -> Reply:
    """按缺陷类型构造 `preview_unit_path` 的异常回包，覆盖缺项、多返、重排、串号与非 OK 三态。"""
    targets = [{"target_x": x, "target_y": y} for x, y in coords]
    base = _build_preview_model(7, targets)
    if defect == "missing-item":
        truncated = base.model_copy(update={"results": base.results[:1]})
        return ok_reply(truncated.model_dump(mode="json"))
    if defect == "extra-item":
        expanded = base.model_copy(
            update={"results": [*base.results, _build_preview_item(2, 6, 4)]},
        )
        return ok_reply(expanded.model_dump(mode="json"))
    if defect == "reordered":
        swapped = base.model_copy(update={"results": list(reversed(base.results))})
        return ok_reply(swapped.model_dump(mode="json"))
    if defect == "wrong-coord":
        wrong = base.model_copy(
            update={"results": [base.results[0], _build_preview_item(1, 9, 9)]},
        )
        return ok_reply(wrong.model_dump(mode="json"))
    if defect == "wrong-unit-id":
        wrong_unit = base.model_copy(update={"unit_id": 99})
        return ok_reply(wrong_unit.model_dump(mode="json"))
    if defect == "missing-top-results":
        raw = base.model_dump(mode="json")
        del raw["results"]
        return ok_reply(raw)
    if defect == "business-rejected":
        return error_text_reply("INVALID_PARAMS", message="路径预演业务拒绝")
    if defect == "read-only-blocked":
        return error_text_reply("READ_ONLY_MODE", message="只读模式拦截路径预演")
    if defect == "confirm-required":
        return ok_reply(_confirm_payload(PREVIEW_TOOL))
    raise AssertionError(f"未知预演缺陷: {defect}")


@pytest.mark.parametrize(
    ("defect", "expected_code"),
    [
        pytest.param("missing-item", "PATH_PREVIEW_COUNT_MISMATCH", id="missing-item"),
        pytest.param("extra-item", "PATH_PREVIEW_COUNT_MISMATCH", id="extra-item"),
        pytest.param("reordered", "PATH_PREVIEW_COORD_MISMATCH", id="reordered"),
        pytest.param("wrong-coord", "PATH_PREVIEW_COORD_MISMATCH", id="wrong-coord"),
        pytest.param("wrong-unit-id", "PATH_PREVIEW_UNIT_MISMATCH", id="wrong-unit-id"),
        pytest.param("missing-top-results", "PATH_PREVIEW_INVALID", id="missing-top-results"),
        pytest.param("business-rejected", "PATH_PREVIEW_INVALID", id="business-rejected"),
        pytest.param("read-only-blocked", "PATH_PREVIEW_INVALID", id="read-only-blocked"),
        pytest.param("confirm-required", "PATH_PREVIEW_INVALID", id="confirm-required"),
    ],
)
async def test_layer2_t1_public_queries_tactical_preview_response_defects_fault(
    monkeypatch, tmp_path, defect, expected_code,
):
    """路径预演缺项/多返/重排/串号/非 OK 抛 `GameAdapterFaultError(confirmation_sent=False)` 且零重试。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"preview-{defect}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        coords = ((4, 2), (5, 3))
        wire.queue(PREVIEW_TOOL, _preview_defect_reply(defect, coords))
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.get_tactical_candidates("U1", target_coords=coords)
        exc = caught.value
        assert exc.confirmation_sent is False
        assert exc.fault.confirmation_sent is False
        assert exc.fault.code == expected_code
        assert exc.fault.tool_name == PREVIEW_TOOL
        assert wire.tool_names() == [CONTEXT_TOOL, PREVIEW_TOOL]
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    ("defect", "expected_code"),
    [
        pytest.param("wrong-unit-id", "TACTICAL_UNIT_ID_MISMATCH", id="wrong-unit-id"),
        pytest.param("dead-unit", "TACTICAL_UNIT_DEAD", id="dead-unit"),
        pytest.param("business-rejected", "TACTICAL_CONTEXT_INVALID", id="business-rejected"),
        pytest.param("read-only-blocked", "TACTICAL_CONTEXT_INVALID", id="read-only-blocked"),
        pytest.param("confirm-required", "TACTICAL_CONTEXT_INVALID", id="confirm-required"),
    ],
)
async def test_layer2_t1_public_queries_tactical_context_response_defects_fault(
    monkeypatch, tmp_path, defect, expected_code,
):
    """上下文回包串号、阵亡或非 OK 抛 `GameAdapterFaultError(confirmation_sent=False)` 且不下发预演。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"context-{defect}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.reset_calls()
        if defect == "wrong-unit-id":
            reply = ok_reply(_build_unit_context(unit_id=99).model_dump(mode="json"))
        elif defect == "dead-unit":
            reply = ok_reply(_build_unit_context(hp=0).model_dump(mode="json"))
        elif defect == "business-rejected":
            reply = error_text_reply("INVALID_PARAMS", message="上下文业务拒绝")
        elif defect == "read-only-blocked":
            reply = error_text_reply("READ_ONLY_MODE", message="只读模式拦截上下文")
        else:
            reply = ok_reply(_confirm_payload(CONTEXT_TOOL))
        wire.queue(CONTEXT_TOOL, reply)
        with pytest.raises(GameAdapterFaultError) as caught:
            await bundle.game_port.get_tactical_candidates("U1", target_coords=((4, 2),))
        exc = caught.value
        assert exc.confirmation_sent is False
        assert exc.fault.code == expected_code
        assert exc.fault.tool_name == CONTEXT_TOOL
        assert wire.tool_names() == [CONTEXT_TOOL]
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_public_queries_tactical_fields_sources_and_copy_isolation(
    monkeypatch, tmp_path,
):
    """逐字段核对三态可达性、不估造字段、`sources` 保真、多形态引用一致与返回副本隔离。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "fields")
    try:
        await bundle.game_port.sync_turn_context()
        coords = ((4, 2), (10, 20), (11, 21), (4, 2))
        refs: tuple[str | int, ...] = ("U1", "u1", "1:7", "1:7:WARRIOR", 7)
        snapshots = [
            await bundle.game_port.get_tactical_candidates(ref, target_coords=coords)
            for ref in refs
        ]
        baseline = snapshots[0]
        assert baseline.resolved_unit_id == 7
        assert baseline.short_code == "U1"
        assert baseline.visible_enemy_count == 2
        assert baseline.unit_context_payload["unit"]["hp"] == 73
        assert (
            baseline.unit_context_payload["candidate_actions"][0]["combat_preview"]
            ["predicted_defender_damage"]
            == 42
        )
        assert len(baseline.path_previews) == 4

        # 重复坐标顺序保留，三态逐字段核对，不替 UNREACHABLE/UNKNOWN 估造字段
        previews = baseline.path_previews
        assert [(item["target_x"], item["target_y"]) for item in previews] == list(coords)

        reachable = previews[0]
        assert reachable["reachability"] == "REACHABLE"
        assert type(reachable["estimated_turns"]) is int
        assert reachable["estimated_turns"] == 1
        assert reachable["turn1_end"] == {"x": 4, "y": 2}
        assert reachable["next_step"] == {"x": 4, "y": 2}
        assert reachable["waypoints"] == [{"x": 4, "y": 2, "turn": 1}]
        assert reachable["sources"] == {
            "reachability": "NATIVE",
            "next_step": "NATIVE",
            "turn1_end": "PYTHON_ESTIMATE",
            "estimated_turns": "PYTHON_ESTIMATE",
            "waypoints": "MOCK",
        }

        unreachable = previews[1]
        assert unreachable["reachability"] == "UNREACHABLE"
        assert unreachable["estimated_turns"] is None
        assert unreachable["waypoints"] == []
        assert unreachable["next_step"] is None
        assert unreachable["turn1_end"] is None
        assert unreachable["blocked_reason"] == "IMPASSABLE_MOUNTAIN"
        assert unreachable["sources"] == {
            "reachability": "NATIVE",
            "next_step": "UNKNOWN",
            "turn1_end": "UNKNOWN",
            "estimated_turns": "UNKNOWN",
            "waypoints": "UNKNOWN",
        }

        unknown = previews[2]
        assert unknown["reachability"] == "UNKNOWN"
        assert unknown["destination_visibility"] == "UNEXPLORED"
        assert unknown["estimated_turns"] is None
        assert unknown["waypoints"] == []
        assert unknown["next_step"] is None
        assert unknown["turn1_end"] is None
        assert unknown["blocked_reason"] == "UNEXPLORED_TARGET"
        assert unknown["sources"] == {
            "reachability": "UNKNOWN",
            "next_step": "UNKNOWN",
            "turn1_end": "UNKNOWN",
            "estimated_turns": "UNKNOWN",
            "waypoints": "UNKNOWN",
        }

        # 重复请求点位于索引 3，仍按原顺序保留且与首项一致
        assert previews[3] == previews[0]

        # 同单位短码/大小写/旧语义/整数查询返回一致（仅回显的 unit_ref 不同）
        for ref, snapshot in zip(refs, snapshots, strict=True):
            assert snapshot.unit_ref == ref
            assert snapshot.resolved_unit_id == baseline.resolved_unit_id
            assert snapshot.short_code == baseline.short_code
            assert snapshot.visible_enemy_count == baseline.visible_enemy_count
            assert snapshot.unit_context_payload == baseline.unit_context_payload
            assert snapshot.path_previews == baseline.path_previews

        # 修改首次返回副本不得污染后续查询或脚本内部模型
        baseline.unit_context_payload["unit"]["hp"] = 1
        baseline.unit_context_payload["candidate_actions"].clear()
        baseline.path_previews.clear()
        baseline.path_previews.append({"tampered": True})
        fresh = await bundle.game_port.get_tactical_candidates("U1", target_coords=coords)
        assert fresh.unit_context_payload["unit"]["hp"] == 73
        assert len(fresh.unit_context_payload["candidate_actions"]) == 2
        assert len(fresh.path_previews) == 4
        assert fresh.path_previews[0]["estimated_turns"] == 1
        assert wire.context_model.unit.hp == 73
    finally:
        await bundle.game_port.aclose()


# =============================================================================
# 二、 当前阻塞公开闭环（24 类枚举 + 占领 + 补查）
# =============================================================================


def test_layer2_t1_public_queries_blockers_lua_enum_list_independent():
    """独立核验 Lua 24 项枚举清单与 4 False / 20 True 预期分级，不从生产字典反推。"""
    names = _lua_endturn_blocking_enums()
    assert len(names) == 24 and len(set(names)) == 24
    non_escalated = {name for name in names if name in _EXPECTED_NON_ESCALATED}
    escalated = set(names) - non_escalated
    assert len(non_escalated) == 4
    assert len(escalated) == 20
    assert NO_BLOCKING not in names


@pytest.mark.parametrize(
    "blocking_name",
    [pytest.param(name, id=name) for name in _lua_endturn_blocking_enums()],
)
async def test_layer2_t1_public_queries_blockers_all_24_enums_single_blocker_scan(
    monkeypatch, tmp_path, blocking_name,
):
    """24 项枚举逐个作为单独当前阻塞经公开端口扫描，核验分级、实体引用、说明与严格只读零写。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"enum-{blocking_name}")
    try:
        await bundle.game_port.sync_turn_context()
        expected_escalated = blocking_name not in _EXPECTED_NON_ESCALATED
        summary = f"  {blocking_name} 需要立即处理  "
        wire.end_turn_status = _blocking_status(blocking_name, summary=summary)
        wire.reset_calls()

        blockers = await bundle.game_port.scan_turn_blockers()
        assert len(blockers) == 1
        item = blockers[0]
        assert item.blocker_type == blocking_name
        assert item.requires_human_or_tier1 is expected_escalated
        if blocking_name in _UNIT_ENTITY_BLOCKERS:
            assert item.entity_ref == "U1"
        elif blocking_name in _CITY_ENTITY_BLOCKERS:
            assert item.entity_ref == "C1"
        else:
            assert item.entity_ref is None
        assert item.description == f"{blocking_name} 需要立即处理"
        assert wire.raw_calls == [
            (BRIDGE_TOOL, {"include_end_turn_status": True}),
            (CAPTURE_TOOL, {}),
        ]
        _assert_zero_write_calls(wire)
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_public_queries_blockers_capture_combined_dedup_cleared(
    monkeypatch, tmp_path,
):
    """单独占领、阻塞与占领共存、同类同实体去重、清障后再扫与无阻塞为空全程零写。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "composite")
    try:
        await bundle.game_port.sync_turn_context()

        # 1) 无阻塞无占领 -> []
        wire.end_turn_status = _no_blocking_status()
        wire.reset_calls()
        assert await bundle.game_port.scan_turn_blockers() == []
        assert wire.raw_calls == [
            (BRIDGE_TOOL, {"include_end_turn_status": True}),
            (CAPTURE_TOOL, {}),
        ]
        _assert_zero_write_calls(wire)

        # 2) 单独待决攻城占领
        capture = PendingCityCaptureDTO(
            has_pending_capture=True,
            stale=False,
            city_id=3,
            city_name="罗马",
            available_decisions=["ANNEX", "PUPPET", "RAZE"],
        )
        wire.queue_ok(CAPTURE_TOOL, capture.model_dump(mode="json"))
        wire.reset_calls()
        solo = await bundle.game_port.scan_turn_blockers()
        assert len(solo) == 1
        assert solo[0].blocker_type == PENDING_CITY_CAPTURE_BLOCKER_TYPE
        assert solo[0].entity_ref == "C1"
        assert solo[0].requires_human_or_tier1 is True
        assert "罗马" in solo[0].description
        assert all(option in solo[0].description for option in ("ANNEX", "PUPPET", "RAZE"))
        assert wire.raw_calls == [
            (BRIDGE_TOOL, {"include_end_turn_status": True}),
            (CAPTURE_TOOL, {}),
        ]

        # 3) 阻塞与占领并存 -> 2 条且保序
        wire.end_turn_status = _blocking_status("ENDTURN_BLOCKING_UNITS", summary="需要下达单位指令")
        wire.queue_ok(CAPTURE_TOOL, capture.model_dump(mode="json"))
        wire.reset_calls()
        both = await bundle.game_port.scan_turn_blockers()
        assert [item.blocker_type for item in both] == [
            "ENDTURN_BLOCKING_UNITS",
            PENDING_CITY_CAPTURE_BLOCKER_TYPE,
        ]
        assert [item.entity_ref for item in both] == ["U1", "C1"]
        assert [item.requires_human_or_tier1 for item in both] == [False, True]
        assert both[0].description == "需要下达单位指令"
        _assert_zero_write_calls(wire)

        # 4) 同类同实体去重 -> 1 条（保留回执/桥接先出现的说明）
        wire.end_turn_status = EndTurnStatusDTO(
            is_turn_active=True,
            can_end_turn_now=False,
            blocking_type_id=42,
            blocking_type_name=PENDING_CITY_CAPTURE_BLOCKER_TYPE,
            blocking_city_id=3,
            notification_summary="攻城占领待决",
        )
        wire.queue_ok(CAPTURE_TOOL, capture.model_dump(mode="json"))
        wire.reset_calls()
        deduped = await bundle.game_port.scan_turn_blockers()
        assert len(deduped) == 1
        assert deduped[0].blocker_type == PENDING_CITY_CAPTURE_BLOCKER_TYPE
        assert deduped[0].entity_ref == "C1"
        assert deduped[0].description == "攻城占领待决"
        _assert_zero_write_calls(wire)

        # 5) 清障后再次扫描收敛为 []
        wire.end_turn_status = _no_blocking_status()
        wire.reset_calls()
        assert await bundle.game_port.scan_turn_blockers() == []
        assert wire.raw_calls == [
            (BRIDGE_TOOL, {"include_end_turn_status": True}),
            (CAPTURE_TOOL, {}),
        ]
        _assert_zero_write_calls(wire)
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    ("case_id", "second_capture", "expect_fault", "expect_count"),
    [
        pytest.param(
            "stale-then-pending-capture",
            PendingCityCaptureDTO(
                has_pending_capture=True,
                stale=False,
                city_id=3,
                city_name="罗马",
                available_decisions=["ANNEX", "PUPPET"],
            ),
            False,
            1,
            id="stale-then-pending-capture",
        ),
        pytest.param(
            "stale-then-clear",
            PendingCityCaptureDTO(has_pending_capture=False, stale=False),
            False,
            0,
            id="stale-then-clear",
        ),
        pytest.param(
            "stale-twice-fault",
            PendingCityCaptureDTO(has_pending_capture=False, stale=True),
            True,
            0,
            id="stale-twice-fault",
        ),
    ],
)
async def test_layer2_t1_public_queries_blockers_capture_stale_recheck_matrix(
    monkeypatch, tmp_path, case_id, second_capture, expect_fault, expect_count,
):
    """`stale=True` 至多原样重查一次：恢复成功或二次仍 stale 抛不可重试故障且零写。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"stale-{case_id}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.end_turn_status = _no_blocking_status()
        first = PendingCityCaptureDTO(has_pending_capture=False, stale=True)
        wire.queue_ok(CAPTURE_TOOL, first.model_dump(mode="json"))
        wire.queue_ok(CAPTURE_TOOL, second_capture.model_dump(mode="json"))
        wire.reset_calls()

        if expect_fault:
            with pytest.raises(GameAdapterFaultError) as caught:
                await bundle.game_port.scan_turn_blockers()
            exc = caught.value
            assert exc.fault.code == "PENDING_CAPTURE_STALE"
            assert exc.fault.tool_name == CAPTURE_TOOL
            assert exc.confirmation_sent is False
            assert exc.fault.confirmation_sent is False
            assert exc.fault.retryable is False
        else:
            result = await bundle.game_port.scan_turn_blockers()
            assert len(result) == expect_count
            if expect_count == 1:
                assert result[0].blocker_type == PENDING_CITY_CAPTURE_BLOCKER_TYPE
                assert result[0].entity_ref == "C1"
                assert "罗马" in result[0].description

        assert wire.raw_calls == [
            (BRIDGE_TOOL, {"include_end_turn_status": True}),
            (CAPTURE_TOOL, {}),
            (CAPTURE_TOOL, {}),
        ]
        _assert_zero_write_calls(wire)
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    ("case_id", "bridge_status", "overview_status", "expect_fault", "expect_code", "expect_tool"),
    [
        pytest.param(
            "missing-status-recovers",
            None,
            _blocking_status("ENDTURN_BLOCKING_RESEARCH", summary="请选择研发科技"),
            False,
            None,
            None,
            id="missing-status-recovers",
        ),
        pytest.param(
            "missing-status-still-missing",
            None,
            None,
            True,
            "END_TURN_STATUS_MISSING",
            OVERVIEW_TOOL,
            id="missing-status-still-missing",
        ),
        pytest.param(
            "contradictory-status-recovers",
            EndTurnStatusDTO(
                is_turn_active=True,
                can_end_turn_now=False,
                blocking_type_id=-1,
                blocking_type_name=NO_BLOCKING,
            ),
            _blocking_status("ENDTURN_BLOCKING_PRODUCTION", summary="请选择城市生产"),
            False,
            None,
            None,
            id="contradictory-status-recovers",
        ),
        pytest.param(
            "contradictory-status-still-contradictory",
            EndTurnStatusDTO(
                is_turn_active=True,
                can_end_turn_now=False,
                blocking_type_id=-1,
                blocking_type_name=NO_BLOCKING,
            ),
            EndTurnStatusDTO(
                is_turn_active=True,
                can_end_turn_now=False,
                blocking_type_id=-1,
                blocking_type_name=NO_BLOCKING,
            ),
            True,
            "END_TURN_STATUS_UNRESOLVED",
            OVERVIEW_TOOL,
            id="contradictory-status-still-contradictory",
        ),
    ],
)
async def test_layer2_t1_public_queries_blockers_overview_fallback_matrix(
    monkeypatch, tmp_path, case_id, bridge_status, overview_status, expect_fault, expect_code, expect_tool,
):
    """状态缺失或不可结束无原因时至多补查一次 `get_turn_overview`，恢复或仍矛盾故障全程零写。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / f"fallback-{case_id}")
    try:
        await bundle.game_port.sync_turn_context()
        wire.end_turn_status = bridge_status
        wire.overview_end_turn_status = overview_status
        wire.reset_calls()

        if expect_fault:
            with pytest.raises(GameAdapterFaultError) as caught:
                await bundle.game_port.scan_turn_blockers()
            exc = caught.value
            assert exc.fault.code == expect_code
            assert exc.fault.tool_name == expect_tool
            assert exc.confirmation_sent is False
            assert wire.raw_calls == [
                (BRIDGE_TOOL, {"include_end_turn_status": True}),
                (OVERVIEW_TOOL, {}),
            ]
        else:
            result = await bundle.game_port.scan_turn_blockers()
            assert len(result) == 1
            expected_name = overview_status.blocking_type_name
            assert result[0].blocker_type == expected_name
            assert result[0].requires_human_or_tier1 is (expected_name not in _EXPECTED_NON_ESCALATED)
            if expected_name in _CITY_ENTITY_BLOCKERS:
                assert result[0].entity_ref == "C1"
            assert wire.raw_calls == [
                (BRIDGE_TOOL, {"include_end_turn_status": True}),
                (OVERVIEW_TOOL, {}),
                (CAPTURE_TOOL, {}),
            ]
        _assert_zero_write_calls(wire)
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_public_queries_blockers_unknown_preserved_and_escalated(
    monkeypatch, tmp_path,
):
    """未知非空无空白阻塞枚举原样保留并保守上提，实体为空且零写。"""
    bundle, wire = _make_bundle(monkeypatch, tmp_path / "unknown")
    try:
        await bundle.game_port.sync_turn_context()
        wire.end_turn_status = EndTurnStatusDTO(
            is_turn_active=True,
            can_end_turn_now=False,
            blocking_type_id=999,
            blocking_type_name="ENDTURN_BLOCKING_FUTURE_EVENT",
            notification_summary=None,
        )
        wire.reset_calls()

        result = await bundle.game_port.scan_turn_blockers()
        assert len(result) == 1
        assert result[0].blocker_type == "ENDTURN_BLOCKING_FUTURE_EVENT"
        assert result[0].requires_human_or_tier1 is True
        assert result[0].entity_ref is None
        assert "ENDTURN_BLOCKING_FUTURE_EVENT" in result[0].description
        assert result[0].description.strip()
        assert wire.raw_calls == [
            (BRIDGE_TOOL, {"include_end_turn_status": True}),
            (CAPTURE_TOOL, {}),
        ]
        _assert_zero_write_calls(wire)
    finally:
        await bundle.game_port.aclose()

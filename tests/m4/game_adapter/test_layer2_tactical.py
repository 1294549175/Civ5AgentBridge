"""E2-1（A 同步委托与单位战术候选 / 路径预演）离线契约测试。"""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import replace
import sys

import pytest

from civ5_agent_console.orchestrator.game_adapter import layer2_state, layer2_tactical
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.layer2_tactical import (
    MAX_TACTICAL_PREVIEW_TARGETS,
    TacticalQueryOperations,
    validate_target_coords,
)
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionStateEnum as State
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind, McpToolCallOutcome
from civ5_agent_console.orchestrator.game_adapter.short_codes import EntityKey, EntityObservation
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.game_state import (
    CandidateActionDTO,
    EnemyUnitDTO,
    TileDTO,
    UnitSummaryDTO,
    UnitTacticalContextDTO,
)
from civ5_agent_console.schemas.orchestrator import ShortCodeEntityKindEnum as Kind
from civ5_agent_console.schemas.world_map import (
    ExploredTileCityDTO,
    PathPlotCoordDTO,
    PathPreviewFieldSourcesDTO,
    PathWaypointDTO,
    PreviewUnitPathResultDTO,
    UnitPathTargetPreviewDTO,
)

from .test_layer0_session_unit import build_config
from .test_layer1_perception_unit import (
    OVERVIEW,
    DiskStore,
    _enemy,
    _friendly,
    _tile,
)
from .test_layer2_shared import Script

CONTEXT_TOOL = "get_unit_context_and_candidates"
PREVIEW_TOOL = "preview_unit_path"


class _IntSubclass(int):
    """用于验证坐标、单位引用与原始载荷严格拦截 `int` 子类的测试辅助类型。"""


class _EqualityToIntMeta(type):
    """自定义元类：仅对原生 `int` 返回相等，用于暴露类型 `==` 比较被元类劫持的风险。"""

    def __eq__(cls, other: object) -> bool:
        return other is int


class _MetaIntSubclass(int, metaclass=_EqualityToIntMeta):
    """带自定义相等元类的 `int` 子类，必须按身份比较（`is`）被拒绝而非误判为原生 `int`。"""


class _DictSubclass(dict):
    """用于验证原始载荷严格拦截 `dict` 子类的测试辅助类型。"""


class _StrSubclass(str):
    """用于验证原始载荷严格拦截 `str` 子类键或值的测试辅助类型。"""


class _ExplodingEqStr(str):
    """保留原生哈希但 `__eq__` 抛 `RuntimeError` 的 `str` 子类键，用于验证键查找前先做纯 JSON 校验。"""

    __hash__ = str.__hash__

    def __eq__(self, other: object) -> bool:
        raise RuntimeError("不应触发该 str 子类键的 __eq__")


class _ListSubclass(list):
    """用于验证原始载荷严格拦截 `list` 子类的测试辅助类型。"""


class _ExplodingNameMeta(type):
    """自定义元类：读取类型属性 `__name__` 时抛 `RuntimeError`，用于校验诊断消息不触碰受污染类型名。"""

    def __getattribute__(cls, name: str):
        if name == "__name__":
            raise RuntimeError("不应读取受污染类型的 __name__")
        return super().__getattribute__(name)


class _ExplodingNameStr(str, metaclass=_ExplodingNameMeta):
    """元类读取 `__name__` 抛 `RuntimeError` 的 `str` 子类键，用于验证诊断消息固定安全文案。"""


class _ExplodingNameValue(metaclass=_ExplodingNameMeta):
    """元类读取 `__name__` 抛 `RuntimeError` 的非 JSON 值，用于验证诊断消息固定安全文案。"""


class _ExplodingEqValue:
    """`__eq__` 抛 `RuntimeError` 的对象，用于验证模型一致性比较异常被转为协议故障。"""

    def __eq__(self, other: object) -> bool:
        raise RuntimeError("不应触发该对象的 __eq__")


class _LyingLengthCoordsSequence(Sequence[tuple[int, int]]):
    """声明 `__len__ == 1` 但实际迭代产出超过上限（17 对）合法坐标的恶意序列。"""

    def __init__(self, count: int = MAX_TACTICAL_PREVIEW_TARGETS + 1) -> None:
        self._items = tuple((idx, idx + 1) for idx in range(count))

    def __len__(self) -> int:
        return 1

    def __getitem__(self, index: int) -> tuple[int, int]:  # type: ignore[override]
        return self._items[index]

    def __iter__(self):
        return iter(self._items)


def _build_deeply_nested_list(depth: int) -> list:
    """迭代构造指定层数的原生嵌套 `list`，用于测试显式栈防 `RecursionError`。"""
    nested: list = []
    cursor = nested
    for _ in range(depth):
        child: list = []
        cursor.append(child)
        cursor = child
    return nested


def _build_unit_context(
    *,
    unit_id: int = 7,
    hp: int = 73,
    tiles: list[TileDTO] | None = None,
) -> UnitTacticalContextDTO:
    """构造带战损预测与周边地块的默认单单位战术上下文模型。"""
    unit = UnitSummaryDTO(
        unit_id=unit_id,
        name="先锋",
        unit_type="UNIT_WARRIOR",
        x=3,
        y=2,
        hp=hp,
        max_hp=100,
        moves_left=2.0,
        max_moves=2.0,
        combat_str=8,
        can_act=True,
    )
    enemy_alive = EnemyUnitDTO(
        enemy_id="2:19",
        owner_id=2,
        owner_name="敌方",
        unit_type="UNIT_ARCHER",
        x=4,
        y=2,
        hp=60,
        ranged_str=7,
    )
    enemy_dup = EnemyUnitDTO(
        enemy_id="2:19",
        owner_id=2,
        owner_name="敌方",
        unit_type="UNIT_ARCHER",
        x=4,
        y=3,
        hp=60,
        ranged_str=7,
    )
    enemy_second = EnemyUnitDTO(
        enemy_id="63:5",
        owner_id=63,
        owner_name="蛮族",
        is_barbarian=True,
        unit_type="UNIT_BRUTE",
        x=2,
        y=2,
        hp=45,
        combat_str=8,
    )
    enemy_killed = EnemyUnitDTO(
        enemy_id="2:20",
        owner_id=2,
        owner_name="敌方",
        unit_type="UNIT_WARRIOR",
        x=3,
        y=3,
        hp=30,
        enemy_killed=True,
    )
    enemy_zero_hp = EnemyUnitDTO(
        enemy_id="2:21",
        owner_id=2,
        owner_name="敌方",
        unit_type="UNIT_SCOUT",
        x=3,
        y=1,
        hp=0,
    )
    default_tiles = [
        TileDTO(x=3, y=2, distance=0, visibility="VISIBLE", terrain="TERRAIN_GRASS", friendly_unit_id=unit_id),
        TileDTO(x=4, y=2, distance=1, visibility="VISIBLE", terrain="TERRAIN_PLAINS", enemy_unit=enemy_alive),
        TileDTO(x=4, y=3, distance=1, visibility="VISIBLE", terrain="TERRAIN_PLAINS", enemy_unit=enemy_dup),
        TileDTO(x=2, y=2, distance=1, visibility="VISIBLE", terrain="TERRAIN_GRASS", enemy_unit=enemy_second),
        TileDTO(x=3, y=3, distance=1, visibility="VISIBLE", terrain="TERRAIN_GRASS", enemy_unit=enemy_killed),
        TileDTO(x=3, y=1, distance=1, visibility="VISIBLE", terrain="TERRAIN_GRASS", enemy_unit=enemy_zero_hp),
        TileDTO(x=5, y=2, distance=2, visibility="REVEALED_FOG", terrain="TERRAIN_DESERT"),
    ]
    actions = [
        CandidateActionDTO(
            action_id="melee_4_2",
            action_type="MELEE_ATTACK",
            target_x=4,
            target_y=2,
            estimated_cost_moves=1.0,
            combat_preview={
                "predicted_attacker_damage": 18,
                "predicted_defender_damage": 42,
                "attacker_strength": 8,
                "defender_strength": 5,
                "modifiers": ["HILLS"],
            },
            note="优势近战",
        ),
        CandidateActionDTO(
            action_id="move_2_3",
            action_type="MOVE_STEP",
            target_x=2,
            target_y=3,
            estimated_cost_moves=1.0,
        ),
    ]
    return UnitTacticalContextDTO(
        unit=unit,
        surrounding_tiles=default_tiles if tiles is None else tiles,
        candidate_actions=actions,
    )


def _build_preview_item(index: int, target_x: int, target_y: int) -> UnitPathTargetPreviewDTO:
    """按索引构造覆盖可达、不可达、未知及多来源标注的路径预演项。"""
    mode = index % 3
    if mode == 0:
        return UnitPathTargetPreviewDTO(
            target_x=target_x,
            target_y=target_y,
            destination_visibility="VISIBLE",
            reachability="REACHABLE",
            next_step=PathPlotCoordDTO(x=target_x, y=target_y),
            turn1_end=PathPlotCoordDTO(x=target_x, y=target_y),
            estimated_turns=1,
            waypoints=[PathWaypointDTO(x=target_x, y=target_y, turn=1)],
            sources=PathPreviewFieldSourcesDTO(
                reachability="NATIVE",
                next_step="NATIVE",
                turn1_end="PYTHON_ESTIMATE",
                estimated_turns="PYTHON_ESTIMATE",
                waypoints="MOCK",
            ),
        )
    if mode == 1:
        return UnitPathTargetPreviewDTO(
            target_x=target_x,
            target_y=target_y,
            destination_visibility="REVEALED_FOG",
            reachability="UNREACHABLE",
            next_step=None,
            turn1_end=None,
            estimated_turns=None,
            waypoints=[],
            blocked_reason="IMPASSABLE_MOUNTAIN",
            sources=PathPreviewFieldSourcesDTO(
                reachability="NATIVE",
                next_step="UNKNOWN",
                turn1_end="UNKNOWN",
                estimated_turns="UNKNOWN",
                waypoints="UNKNOWN",
            ),
        )
    return UnitPathTargetPreviewDTO(
        target_x=target_x,
        target_y=target_y,
        destination_visibility="UNEXPLORED",
        reachability="UNKNOWN",
        next_step=None,
        turn1_end=None,
        estimated_turns=None,
        waypoints=[],
        blocked_reason="UNEXPLORED_TARGET",
        sources=PathPreviewFieldSourcesDTO(),
    )


class TacticalScript(Script):
    """在 E1 脚本会话上扩展战术上下文与路径预演工具的确定性响应与故障注入。"""

    def __init__(self) -> None:
        """初始化默认战术响应与调用计数器。"""
        super().__init__()
        self.tactical_calls: list[tuple[str, dict]] = []
        self.context_model: UnitTacticalContextDTO = _build_unit_context()
        self.context_reply_override: McpToolCallOutcome | None = None
        self.preview_reply_override: McpToolCallOutcome | None = None

    async def call_tool(self, name, args, **kwargs):
        """拦截战术查询与路径预演工具，其余工具交回父类感知脚本处理。"""
        if name == CONTEXT_TOOL:
            self.tactical_calls.append((name, deepcopy(args)))
            assert kwargs == {"expected_model": UnitTacticalContextDTO}
            if self.context_reply_override is not None:
                return self.context_reply_override
            raw = self.context_model.model_dump(mode="json")
            model = UnitTacticalContextDTO.model_validate(raw)
            return McpToolCallOutcome(McpOutcomeKind.OK, name, raw, model=model)
        if name == PREVIEW_TOOL:
            self.tactical_calls.append((name, deepcopy(args)))
            assert kwargs == {"expected_model": PreviewUnitPathResultDTO}
            if self.preview_reply_override is not None:
                return self.preview_reply_override
            targets = args["targets"]
            results = [
                _build_preview_item(idx, item["target_x"], item["target_y"])
                for idx, item in enumerate(targets)
            ]
            preview = PreviewUnitPathResultDTO(
                unit_id=args["unit_id"],
                origin_x=3,
                origin_y=2,
                moves_left=2.0,
                max_moves=2.0,
                results=results,
            )
            raw = preview.model_dump(mode="json")
            model = PreviewUnitPathResultDTO.model_validate(raw)
            return McpToolCallOutcome(McpOutcomeKind.OK, name, raw, model=model)
        return await super().call_tool(name, args, **kwargs)


@pytest.fixture
def tactical_rig(monkeypatch, tmp_path):
    """装配共享 `AdapterState`、离线脚本会话与 `TacticalQueryOperations`。"""
    script = TacticalScript()
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    state = AdapterState(config=build_config(), asset_store=DiskStore(tmp_path))
    ops = TacticalQueryOperations(state)
    return state, script, ops


def test_layer2_tactical_init_requires_adapter_state():
    """构造 `TacticalQueryOperations` 时拒绝非 `AdapterState` 对象。"""
    with pytest.raises(TypeError):
        TacticalQueryOperations(object())  # type: ignore[arg-type]


async def test_layer2_tactical_sync_delegation_and_open_query(tactical_rig, monkeypatch):
    """验证 `sync_turn_context` 原样透传 `game_id_override`、返回同对象且同步后开放战术查询。"""
    state, script, ops = tactical_rig
    recorded_overrides: list[str | None] = []
    returned_contexts = []
    original_sync = state.synchronize

    async def spy_sync(game_id_override: str | None = None):
        """记录透传的 `game_id_override` 并保留原始返回对象引用。"""
        recorded_overrides.append(game_id_override)
        ctx = await original_sync(game_id_override)
        returned_contexts.append(ctx)
        return ctx

    monkeypatch.setattr(state, "synchronize", spy_sync)

    ctx_default = await ops.sync_turn_context()
    assert recorded_overrides == [None]
    assert ctx_default is returned_contexts[0]
    assert ctx_default.game_id == "game-A"

    ctx_override = await ops.sync_turn_context("custom-game-B")
    assert recorded_overrides == [None, "custom-game-B"]
    assert ctx_override is returned_contexts[1]
    assert ctx_override.game_id == "custom-game-B"

    snapshot = await ops.get_tactical_candidates("U1")
    assert snapshot.resolved_unit_id == 7
    assert snapshot.short_code == "U1"
    assert [c[0] for c in script.tactical_calls] == [CONTEXT_TOOL]


async def test_layer2_tactical_multi_ref_consistency_and_copy_isolation(tactical_rig):
    """同一存活单位以短码（含大小写）、旧/新语义串与整数查询结果一致，且修改返回副本不污染内部状态。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()

    refs: tuple[str | int, ...] = ("U1", "u1", "1:7", "1:7:WARRIOR", 7)
    snapshots = [await ops.get_tactical_candidates(ref, target_coords=((4, 2),)) for ref in refs]

    baseline = snapshots[0]
    assert baseline.resolved_unit_id == 7
    assert baseline.short_code == "U1"
    # 周边地块含 2 个重复 (2, "2:19")、1 个蛮族 (63, "63:5")、1 个 killed、1 个 hp=0 -> 去重存活为 2
    assert baseline.visible_enemy_count == 2
    assert baseline.unit_context_payload["candidate_actions"][0]["combat_preview"]["predicted_defender_damage"] == 42
    assert len(baseline.path_previews) == 1

    for ref, snap in zip(refs, snapshots, strict=True):
        assert snap.unit_ref == ref
        assert snap.resolved_unit_id == baseline.resolved_unit_id
        assert snap.short_code == baseline.short_code
        assert snap.visible_enemy_count == baseline.visible_enemy_count
        assert snap.unit_context_payload == baseline.unit_context_payload
        assert snap.path_previews == baseline.path_previews

    # 篡改第一次返回快照的载荷，验证不会污染后续查询或脚本内部模型
    baseline.unit_context_payload["unit"]["hp"] = 1
    baseline.unit_context_payload["candidate_actions"].clear()
    baseline.path_previews.clear()

    fresh = await ops.get_tactical_candidates("U1", target_coords=((4, 2),))
    assert fresh.unit_context_payload["unit"]["hp"] == 73
    assert len(fresh.unit_context_payload["candidate_actions"]) == 2
    assert len(fresh.path_previews) == 1
    assert script.context_model.unit.hp == 73


async def test_layer2_tactical_target_batches_zero_one_and_sixteen(tactical_rig):
    """覆盖 0 目标零预演调用、1 目标及 16 目标（含重复、三态可达性、空航点与多来源）保序保重复。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()

    # 0 目标：preview_unit_path 必须 0 次调用
    snap_zero = await ops.get_tactical_candidates("U1", target_coords=())
    assert snap_zero.path_previews == []
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL]

    # 1 目标
    script.tactical_calls.clear()
    snap_one = await ops.get_tactical_candidates("U1", target_coords=[(4, 2)])
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL, PREVIEW_TOOL]
    assert script.tactical_calls[1][1] == {"unit_id": 7, "targets": [{"target_x": 4, "target_y": 2}]}
    assert len(snap_one.path_previews) == 1
    assert snap_one.path_previews[0]["reachability"] == "REACHABLE"

    # 16 目标（含重复坐标，覆盖 REACHABLE / UNREACHABLE / UNKNOWN 与多来源标注）
    script.tactical_calls.clear()
    coords_16 = tuple(
        (4, 2) if idx in (0, 3, 15) else (10 + idx, 20 + idx)
        for idx in range(MAX_TACTICAL_PREVIEW_TARGETS)
    )
    snap_16 = await ops.get_tactical_candidates("U1", target_coords=coords_16)
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL, PREVIEW_TOOL]
    assert len(snap_16.path_previews) == 16
    assert [(item["target_x"], item["target_y"]) for item in snap_16.path_previews] == list(coords_16)

    # 校验三态与不估造字段（estimated_turns=None、waypoints=[]、sources 保留原值）
    assert snap_16.path_previews[0]["reachability"] == "REACHABLE"
    assert snap_16.path_previews[0]["sources"]["turn1_end"] == "PYTHON_ESTIMATE"
    assert snap_16.path_previews[0]["sources"]["waypoints"] == "MOCK"

    assert snap_16.path_previews[1]["reachability"] == "UNREACHABLE"
    assert snap_16.path_previews[1]["estimated_turns"] is None
    assert snap_16.path_previews[1]["waypoints"] == []
    assert snap_16.path_previews[1]["next_step"] is None
    assert snap_16.path_previews[1]["turn1_end"] is None

    assert snap_16.path_previews[2]["reachability"] == "UNKNOWN"
    assert snap_16.path_previews[2]["destination_visibility"] == "UNEXPLORED"
    assert snap_16.path_previews[2]["estimated_turns"] is None
    assert snap_16.path_previews[2]["waypoints"] == []
    assert snap_16.path_previews[2]["sources"]["reachability"] == "UNKNOWN"


@pytest.mark.parametrize(
    "bad_coords",
    [
        tuple((i, i) for i in range(MAX_TACTICAL_PREVIEW_TARGETS + 1)),
        {(14, 17)},
        {"x": 14, "y": 17},
        ((x, x) for x in range(2)),
        "14,17",
        b"14,17",
        bytearray(b"14,17"),
        123,
        None,
        ((14,),),
        ((14, 17, 1),),
        ((),),
        [[14, 17]],
        ((True, 17),),
        ((14, False),),
        ((14.0, 17),),
        ((14, 17.5),),
        (("14", 17),),
        ((None, 17),),
        ((_IntSubclass(14), 17),),
        _LyingLengthCoordsSequence(),
    ],
)
async def test_layer2_tactical_rejects_invalid_target_coords_zero_rpc(tactical_rig, bad_coords):
    """非法 `target_coords` 在本地前拒抛 `ValueError` 且零 MCP 下行。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    with pytest.raises(ValueError):
        validate_target_coords(bad_coords)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        await ops.get_tactical_candidates("U1", target_coords=bad_coords)  # type: ignore[arg-type]

    assert not script.tactical_calls


@pytest.mark.parametrize(
    "bad_ref",
    [True, False, "", " ", "\t\n", " U1", "U1 ", "U 1", "U\t1", 7.0, None, _IntSubclass(7)],
)
async def test_layer2_tactical_rejects_invalid_unit_ref_zero_rpc(tactical_rig, bad_ref):
    """非法 `unit_ref`（布尔、空串、含空白、非 int/str、int 子类）前拒抛 `ValueError` 且零下行。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    with pytest.raises(ValueError):
        await ops.get_tactical_candidates(bad_ref)  # type: ignore[arg-type]

    assert not script.tactical_calls


async def test_layer2_tactical_rejects_wrong_entity_dead_unsynced_invalidated(tactical_rig):
    """未同步、非己方单位（E1/C1/X1/S1）、缓存已阵亡单位及缓存失效后均前拒抛 `ValueError` 且零下行。"""
    state, script, ops = tactical_rig

    # 未同步直接调用
    with pytest.raises(ValueError):
        await ops.get_tactical_candidates("U1")
    assert not script.tactical_calls

    # 准备包含友军、敌军、己城、敌城、城邦的完整同步环境
    script.tiles = [
        _friendly(7, 3, 2),
        _tile(4, 2, enemy_unit=_enemy(4, 2)),
        _tile(1, 1, city=ExploredTileCityDTO(city_id=3, owner_id=1, name="罗马", pop=5, hp=200)),
        _tile(5, 4, city=ExploredTileCityDTO(city_id="2:4", owner_id=2, name="敌城", pop=3, hp=150, is_hostile=True)),
    ]
    await ops.sync_turn_context()
    # 额外在当前注册表补充城邦条目供验证 S1 拒绝
    state.resolver.update(
        "game-A",
        12,
        [
            *state.perception.cache.observations,  # type: ignore[union-attr]
            EntityObservation(EntityKey(Kind.CITY_STATE, 20, 20), city_state_trait="TRAIT_CULTURED"),
        ],
    )
    script.tactical_calls.clear()

    for non_our_unit_ref in ("E1", "C1", "X1", "S1", "U99", 999):
        with pytest.raises(ValueError):
            await ops.get_tactical_candidates(non_our_unit_ref)
    assert not script.tactical_calls

    # 模拟缓存概览中该单位已阵亡（hp=0），前拒且零下行
    state.perception._cache.overview.our_units[0].hp = 0  # type: ignore[union-attr]
    with pytest.raises(ValueError):
        await ops.get_tactical_candidates("U1")
    assert not script.tactical_calls

    # 恢复后验证缓存失效前拒
    state.perception._cache.overview.our_units[0].hp = 73  # type: ignore[union-attr]
    state.invalidate()
    with pytest.raises(ValueError):
        await ops.get_tactical_candidates("U1")
    assert not script.tactical_calls


@pytest.mark.parametrize(
    "defect",
    [
        "business_rejected",
        "confirm_required",
        "read_only_blocked",
        "wrong_tool",
        "wrong_unit_id",
        "dead_unit",
        "bool_unit_id",
        "bool_hp",
        "missing_unit_key",
        "missing_tiles_key",
        "missing_actions_key",
        "raw_model_mismatch",
        "fog_enemy_leak",
        "fog_friendly_leak",
        "nested_model_construct_unit",
        "non_json_tuple_nested",
        "non_finite_float",
        "deeply_nested_list",
        "cyclic_list",
        "cyclic_dict",
        "subclass_int",
        "subclass_dict",
        "subclass_str_key",
        "subclass_list",
    ],
)
async def test_layer2_tactical_context_protocol_faults(tactical_rig, defect):
    """验证 `get_unit_context_and_candidates` 各类协议异常均抛 `GameAdapterFaultError(confirmation_sent=False)`。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_model = _build_unit_context()
    base_raw = base_model.model_dump(mode="json")
    expected_code: str | None = None

    if defect == "business_rejected":
        script.context_reply_override = McpToolCallOutcome(McpOutcomeKind.BUSINESS_REJECTED, CONTEXT_TOOL, base_raw)
    elif defect == "confirm_required":
        script.context_reply_override = McpToolCallOutcome(McpOutcomeKind.CONFIRM_REQUIRED, CONTEXT_TOOL, base_raw)
    elif defect == "read_only_blocked":
        script.context_reply_override = McpToolCallOutcome(McpOutcomeKind.READ_ONLY_BLOCKED, CONTEXT_TOOL, base_raw)
    elif defect == "wrong_tool":
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, "other_tool", base_raw, model=base_model
        )
    elif defect == "wrong_unit_id":
        wrong_model = _build_unit_context(unit_id=99)
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, wrong_model.model_dump(mode="json"), model=wrong_model
        )
    elif defect == "dead_unit":
        dead_model = _build_unit_context(hp=0)
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, dead_model.model_dump(mode="json"), model=dead_model
        )
    elif defect == "bool_unit_id":
        raw = deepcopy(base_raw)
        raw["unit"]["unit_id"] = True
        model = UnitTacticalContextDTO.model_validate(raw)
        script.context_reply_override = McpToolCallOutcome(McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=model)
    elif defect == "bool_hp":
        raw = deepcopy(base_raw)
        raw["unit"]["hp"] = True
        model = UnitTacticalContextDTO.model_validate(raw)
        script.context_reply_override = McpToolCallOutcome(McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=model)
    elif defect in ("missing_unit_key", "missing_tiles_key", "missing_actions_key"):
        key_map = {
            "missing_unit_key": "unit",
            "missing_tiles_key": "surrounding_tiles",
            "missing_actions_key": "candidate_actions",
        }
        raw = deepcopy(base_raw)
        del raw[key_map[defect]]
        script.context_reply_override = McpToolCallOutcome(McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model)
    elif defect == "raw_model_mismatch":
        raw = deepcopy(base_raw)
        raw["unit"]["hp"] = 50
        script.context_reply_override = McpToolCallOutcome(McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model)
    elif defect == "fog_enemy_leak":
        leaked_tile = TileDTO(
            x=5,
            y=2,
            distance=2,
            visibility="REVEALED_FOG",
            terrain="TERRAIN_DESERT",
            enemy_unit=_enemy(5, 2),
        )
        leaked_model = _build_unit_context(tiles=[*base_model.surrounding_tiles[:-1], leaked_tile])
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, leaked_model.model_dump(mode="json"), model=leaked_model
        )
    elif defect == "fog_friendly_leak":
        leaked_tile = TileDTO(
            x=5,
            y=2,
            distance=2,
            visibility="REVEALED_FOG",
            terrain="TERRAIN_DESERT",
            friendly_unit_id=7,
            enemy_unit=None,
        )
        leaked_model = _build_unit_context(tiles=[*base_model.surrounding_tiles[:-1], leaked_tile])
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, leaked_model.model_dump(mode="json"), model=leaked_model
        )
    elif defect == "nested_model_construct_unit":
        forged_unit = UnitSummaryDTO.model_construct(
            unit_id=7,
            name="先锋",
            unit_type="UNIT_WARRIOR",
            domain="LAND",
            x=3,
            y=2,
            hp=True,
            max_hp=100,
            moves_left=2.0,
            max_moves=2.0,
            combat_str=8,
            ranged_str=0,
            range=0,
            is_fortified=False,
            can_act=True,
        )
        raw = deepcopy(base_raw)
        raw["unit"] = forged_unit
        forged_model = UnitTacticalContextDTO.model_construct(
            unit=forged_unit,
            surrounding_tiles=list(base_model.surrounding_tiles),
            candidate_actions=list(base_model.candidate_actions),
        )
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=forged_model
        )
        expected_code = "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    elif defect == "non_json_tuple_nested":
        raw = deepcopy(base_raw)
        raw["candidate_actions"][0]["combat_preview"]["modifiers"] = ("HILLS",)
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
        )
        expected_code = "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    elif defect == "non_finite_float":
        raw = deepcopy(base_raw)
        raw["unit"]["moves_left"] = float("nan")
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
        )
        expected_code = "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    elif defect == "deeply_nested_list":
        raw = deepcopy(base_raw)
        raw["candidate_actions"][0]["combat_preview"]["deep"] = _build_deeply_nested_list(
            sys.getrecursionlimit() + 10
        )
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
        )
        expected_code = "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    elif defect == "cyclic_list":
        raw = deepcopy(base_raw)
        cyclic_list: list = []
        cyclic_list.append(cyclic_list)
        raw["candidate_actions"][0]["combat_preview"]["modifiers"] = cyclic_list
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
        )
        expected_code = "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    elif defect == "cyclic_dict":
        raw = deepcopy(base_raw)
        cyclic_dict: dict = {}
        cyclic_dict["self"] = cyclic_dict
        raw["candidate_actions"][0]["combat_preview"] = cyclic_dict
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
        )
        expected_code = "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    elif defect == "subclass_int":
        raw = deepcopy(base_raw)
        raw["unit"]["hp"] = _IntSubclass(73)
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
        )
        expected_code = "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    elif defect == "subclass_dict":
        raw = deepcopy(base_raw)
        raw["unit"] = _DictSubclass(raw["unit"])
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
        )
        expected_code = "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    elif defect == "subclass_str_key":
        raw = deepcopy(base_raw)
        raw["candidate_actions"][0]["combat_preview"] = {_StrSubclass("k"): 1}
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
        )
        expected_code = "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    elif defect == "subclass_list":
        raw = deepcopy(base_raw)
        raw["candidate_actions"][0]["combat_preview"]["modifiers"] = _ListSubclass(["HILLS"])
        script.context_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
        )
        expected_code = "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2),))

    assert exc_info.value.confirmation_sent is False
    if expected_code is not None:
        assert exc_info.value.code == expected_code
    # 上下文已故障，不应继续下发 preview_unit_path
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL]


@pytest.mark.parametrize(
    "defect",
    [
        "business_rejected",
        "confirm_required",
        "read_only_blocked",
        "wrong_tool",
        "missing_item",
        "extra_item",
        "reordered",
        "wrong_coord",
        "wrong_unit_id",
        "bool_unit_id",
        "bool_target_x",
        "missing_top_results",
        "missing_item_reachability",
        "raw_model_mismatch",
        "nested_model_construct_result",
        "non_json_set_nested",
        "non_finite_float",
        "deeply_nested_list",
        "cyclic_list",
        "cyclic_dict",
        "subclass_int",
        "subclass_dict",
        "subclass_str_key",
        "subclass_list",
    ],
)
async def test_layer2_tactical_preview_protocol_faults(tactical_rig, defect):
    """验证 `preview_unit_path` 缺项、多返、重排、串号、布尔伪装与非 OK 均抛 `GameAdapterFaultError(confirmation_sent=False)`。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    coords = ((4, 2), (5, 3))
    base_preview = PreviewUnitPathResultDTO(
        unit_id=7,
        origin_x=3,
        origin_y=2,
        moves_left=2.0,
        max_moves=2.0,
        results=[_build_preview_item(0, 4, 2), _build_preview_item(1, 5, 3)],
    )
    base_raw = base_preview.model_dump(mode="json")
    expected_code: str | None = None

    if defect == "business_rejected":
        script.preview_reply_override = McpToolCallOutcome(McpOutcomeKind.BUSINESS_REJECTED, PREVIEW_TOOL, base_raw)
    elif defect == "confirm_required":
        script.preview_reply_override = McpToolCallOutcome(McpOutcomeKind.CONFIRM_REQUIRED, PREVIEW_TOOL, base_raw)
    elif defect == "read_only_blocked":
        script.preview_reply_override = McpToolCallOutcome(McpOutcomeKind.READ_ONLY_BLOCKED, PREVIEW_TOOL, base_raw)
    elif defect == "wrong_tool":
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, "other_tool", base_raw, model=base_preview
        )
    elif defect == "missing_item":
        truncated = base_preview.model_copy(update={"results": base_preview.results[:1]})
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, truncated.model_dump(mode="json"), model=truncated
        )
    elif defect == "extra_item":
        expanded = base_preview.model_copy(
            update={"results": [*base_preview.results, _build_preview_item(2, 6, 4)]}
        )
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, expanded.model_dump(mode="json"), model=expanded
        )
    elif defect == "reordered":
        swapped = base_preview.model_copy(update={"results": list(reversed(base_preview.results))})
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, swapped.model_dump(mode="json"), model=swapped
        )
    elif defect == "wrong_coord":
        wrong_coord = base_preview.model_copy(
            update={"results": [base_preview.results[0], _build_preview_item(1, 9, 9)]}
        )
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, wrong_coord.model_dump(mode="json"), model=wrong_coord
        )
    elif defect == "wrong_unit_id":
        wrong_uid = base_preview.model_copy(update={"unit_id": 99})
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, wrong_uid.model_dump(mode="json"), model=wrong_uid
        )
    elif defect == "bool_unit_id":
        raw = deepcopy(base_raw)
        raw["unit_id"] = True
        model = PreviewUnitPathResultDTO.model_validate(raw)
        script.preview_reply_override = McpToolCallOutcome(McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=model)
    elif defect == "bool_target_x":
        raw = deepcopy(base_raw)
        raw["results"][0]["target_x"] = True
        model = PreviewUnitPathResultDTO.model_validate(raw)
        script.preview_reply_override = McpToolCallOutcome(McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=model)
    elif defect == "missing_top_results":
        raw = deepcopy(base_raw)
        del raw["results"]
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
    elif defect == "missing_item_reachability":
        raw = deepcopy(base_raw)
        del raw["results"][0]["reachability"]
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
    elif defect == "raw_model_mismatch":
        raw = deepcopy(base_raw)
        raw["results"][0]["estimated_turns"] = 99
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
    elif defect == "nested_model_construct_result":
        forged_item = UnitPathTargetPreviewDTO.model_construct(
            target_x=4,
            target_y=2,
            label=None,
            destination_visibility="VISIBLE",
            reachability="REACHABLE",
            next_step=None,
            turn1_end=None,
            estimated_turns=True,
            waypoints=[],
            blocked_reason=None,
            sources=PathPreviewFieldSourcesDTO(),
        )
        raw = deepcopy(base_raw)
        raw["results"][0] = forged_item
        forged_preview = PreviewUnitPathResultDTO.model_construct(
            unit_id=7,
            origin_x=3,
            origin_y=2,
            moves_left=2.0,
            max_moves=2.0,
            ignore_friendly_blocking=True,
            results=[forged_item, base_preview.results[1]],
        )
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=forged_preview
        )
        expected_code = "PATH_PREVIEW_NON_JSON_PAYLOAD"
    elif defect == "non_json_set_nested":
        raw = deepcopy(base_raw)
        raw["results"][0]["waypoints"] = {1}
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
        expected_code = "PATH_PREVIEW_NON_JSON_PAYLOAD"
    elif defect == "non_finite_float":
        raw = deepcopy(base_raw)
        raw["moves_left"] = float("inf")
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
        expected_code = "PATH_PREVIEW_NON_JSON_PAYLOAD"
    elif defect == "deeply_nested_list":
        raw = deepcopy(base_raw)
        raw["results"][0]["waypoints"] = _build_deeply_nested_list(sys.getrecursionlimit() + 10)
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
        expected_code = "PATH_PREVIEW_NON_JSON_PAYLOAD"
    elif defect == "cyclic_list":
        raw = deepcopy(base_raw)
        cyclic_list: list = []
        cyclic_list.append(cyclic_list)
        raw["results"][0]["waypoints"] = cyclic_list
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
        expected_code = "PATH_PREVIEW_NON_JSON_PAYLOAD"
    elif defect == "cyclic_dict":
        raw = deepcopy(base_raw)
        cyclic_dict: dict = {}
        cyclic_dict["self"] = cyclic_dict
        raw["results"][0]["sources"] = cyclic_dict
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
        expected_code = "PATH_PREVIEW_NON_JSON_PAYLOAD"
    elif defect == "subclass_int":
        raw = deepcopy(base_raw)
        raw["unit_id"] = _IntSubclass(7)
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
        expected_code = "PATH_PREVIEW_NON_JSON_PAYLOAD"
    elif defect == "subclass_dict":
        raw = deepcopy(base_raw)
        raw["results"][0] = _DictSubclass(raw["results"][0])
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
        expected_code = "PATH_PREVIEW_NON_JSON_PAYLOAD"
    elif defect == "subclass_str_key":
        raw = deepcopy(base_raw)
        raw["results"][0]["sources"] = {
            _StrSubclass(k): v for k, v in raw["results"][0]["sources"].items()
        }
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
        expected_code = "PATH_PREVIEW_NON_JSON_PAYLOAD"
    elif defect == "subclass_list":
        raw = deepcopy(base_raw)
        raw["results"][0]["waypoints"] = _ListSubclass(raw["results"][0]["waypoints"])
        script.preview_reply_override = McpToolCallOutcome(
            McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
        )
        expected_code = "PATH_PREVIEW_NON_JSON_PAYLOAD"

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=coords)

    assert exc_info.value.confirmation_sent is False
    if expected_code is not None:
        assert exc_info.value.code == expected_code
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL, PREVIEW_TOOL]


async def test_layer2_tactical_context_rejects_meta_eq_int_subclass(tactical_rig):
    """回归：元类 `__eq__` 返回 `other is int` 的 `int` 子类不得通过上下文纯 JSON 校验。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_model = _build_unit_context()
    raw = base_model.model_dump(mode="json")
    raw["unit"]["unit_id"] = _MetaIntSubclass(7)
    script.context_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2),))

    assert exc_info.value.code == "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL]


async def test_layer2_tactical_preview_rejects_meta_eq_int_subclass(tactical_rig):
    """回归：元类 `__eq__` 返回 `other is int` 的 `int` 子类不得通过路径预演纯 JSON 校验。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_preview = PreviewUnitPathResultDTO(
        unit_id=7,
        origin_x=3,
        origin_y=2,
        moves_left=2.0,
        max_moves=2.0,
        results=[_build_preview_item(0, 4, 2), _build_preview_item(1, 5, 3)],
    )
    raw = base_preview.model_dump(mode="json")
    raw["results"][0]["target_x"] = _MetaIntSubclass(4)
    script.preview_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2), (5, 3)))

    assert exc_info.value.code == "PATH_PREVIEW_NON_JSON_PAYLOAD"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL, PREVIEW_TOOL]


async def test_layer2_tactical_context_rejects_exploding_eq_str_class_key(tactical_rig):
    """回归：顶层 `str` 子类键 `__eq__` 抛 `RuntimeError` 时不得泄漏，须转为协议故障。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_model = _build_unit_context()
    base_raw = base_model.model_dump(mode="json")
    raw = {
        (_ExplodingEqStr("unit") if key == "unit" else key): value
        for key, value in base_raw.items()
    }
    script.context_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2),))

    assert exc_info.value.code == "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL]


async def test_layer2_tactical_preview_rejects_exploding_eq_str_class_key(tactical_rig):
    """回归：顶层 `results` 键为 `__eq__` 抛 `RuntimeError` 的 `str` 子类时须转为协议故障。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_preview = PreviewUnitPathResultDTO(
        unit_id=7,
        origin_x=3,
        origin_y=2,
        moves_left=2.0,
        max_moves=2.0,
        results=[_build_preview_item(0, 4, 2), _build_preview_item(1, 5, 3)],
    )
    base_raw = base_preview.model_dump(mode="json")
    raw = {
        (_ExplodingEqStr("results") if key == "results" else key): value
        for key, value in base_raw.items()
    }
    script.preview_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2), (5, 3)))

    assert exc_info.value.code == "PATH_PREVIEW_NON_JSON_PAYLOAD"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL, PREVIEW_TOOL]


async def test_layer2_tactical_context_rejects_exploding_name_meta_str_key(tactical_rig):
    """回归：顶层 `unit` 键为读取 `__name__` 抛 `RuntimeError` 的 `str` 子类时须转为协议故障。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_model = _build_unit_context()
    base_raw = base_model.model_dump(mode="json")
    raw = {
        (_ExplodingNameStr("unit") if key == "unit" else key): value
        for key, value in base_raw.items()
    }
    script.context_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2),))

    assert exc_info.value.code == "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL]


async def test_layer2_tactical_context_rejects_exploding_name_meta_non_json_value(tactical_rig):
    """回归：非 JSON 值类型读取 `__name__` 抛 `RuntimeError` 时须转为协议故障而非泄漏。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_model = _build_unit_context()
    raw = base_model.model_dump(mode="json")
    raw["unit"]["name"] = _ExplodingNameValue()
    script.context_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2),))

    assert exc_info.value.code == "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL]


async def test_layer2_tactical_preview_rejects_exploding_name_meta_str_key(tactical_rig):
    """回归：顶层 `results` 键为读取 `__name__` 抛 `RuntimeError` 的 `str` 子类时须转为协议故障。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_preview = PreviewUnitPathResultDTO(
        unit_id=7,
        origin_x=3,
        origin_y=2,
        moves_left=2.0,
        max_moves=2.0,
        results=[_build_preview_item(0, 4, 2), _build_preview_item(1, 5, 3)],
    )
    base_raw = base_preview.model_dump(mode="json")
    raw = {
        (_ExplodingNameStr("results") if key == "results" else key): value
        for key, value in base_raw.items()
    }
    script.preview_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2), (5, 3)))

    assert exc_info.value.code == "PATH_PREVIEW_NON_JSON_PAYLOAD"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL, PREVIEW_TOOL]


async def test_layer2_tactical_preview_rejects_exploding_name_meta_non_json_value(tactical_rig):
    """回归：路径预演非 JSON 值类型读取 `__name__` 抛 `RuntimeError` 时须转为协议故障而非泄漏。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_preview = PreviewUnitPathResultDTO(
        unit_id=7,
        origin_x=3,
        origin_y=2,
        moves_left=2.0,
        max_moves=2.0,
        results=[_build_preview_item(0, 4, 2), _build_preview_item(1, 5, 3)],
    )
    raw = base_preview.model_dump(mode="json")
    raw["results"][0]["waypoints"] = [_ExplodingNameValue()]
    script.preview_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2), (5, 3)))

    assert exc_info.value.code == "PATH_PREVIEW_NON_JSON_PAYLOAD"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL, PREVIEW_TOOL]


@pytest.mark.parametrize("inject_at", ["top_level", "nested"])
async def test_layer2_tactical_context_rejects_plain_object_without_exit_sentinel(tactical_rig, inject_at):
    """回归：模块不存在可伪造出栈哨兵，`unit` 注入普通 `object()` 须转为协议故障且无 `KeyError`。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    assert not hasattr(layer2_tactical, "_STACK_EXIT_MARKER")

    base_model = _build_unit_context()
    raw = base_model.model_dump(mode="json")
    if inject_at == "top_level":
        raw["unit"] = object()
    else:
        raw["unit"]["name"] = object()
    script.context_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=base_model
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2),))

    assert exc_info.value.code == "TACTICAL_CONTEXT_NON_JSON_PAYLOAD"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL]


@pytest.mark.parametrize("inject_at", ["top_level", "nested"])
async def test_layer2_tactical_preview_rejects_plain_object_without_exit_sentinel(tactical_rig, inject_at):
    """回归：模块不存在可伪造出栈哨兵，`results` 注入普通 `object()` 须转为协议故障且无 `KeyError`。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    assert not hasattr(layer2_tactical, "_STACK_EXIT_MARKER")

    base_preview = PreviewUnitPathResultDTO(
        unit_id=7,
        origin_x=3,
        origin_y=2,
        moves_left=2.0,
        max_moves=2.0,
        results=[_build_preview_item(0, 4, 2), _build_preview_item(1, 5, 3)],
    )
    raw = base_preview.model_dump(mode="json")
    if inject_at == "top_level":
        raw["results"] = object()
    else:
        raw["results"][0]["waypoints"] = [object()]
    script.preview_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=base_preview
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2), (5, 3)))

    assert exc_info.value.code == "PATH_PREVIEW_NON_JSON_PAYLOAD"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL, PREVIEW_TOOL]


async def test_layer2_tactical_context_rejects_exploding_eq_model_consistency(tactical_rig):
    """回归：上下文模型 `unit` 的 `__eq__` 抛 `RuntimeError` 时须转为 `TACTICAL_CONTEXT_MISMATCH` 而非泄漏。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_model = _build_unit_context()
    raw = base_model.model_dump(mode="json")
    poisoned_model = base_model.model_copy(update={"unit": _ExplodingEqValue()})
    script.context_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, CONTEXT_TOOL, raw, model=poisoned_model
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2),))

    assert exc_info.value.code == "TACTICAL_CONTEXT_MISMATCH"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL]


async def test_layer2_tactical_preview_rejects_exploding_eq_model_consistency(tactical_rig):
    """回归：路径预演模型 `unit_id` 的 `__eq__` 抛 `RuntimeError` 时须转为 `PATH_PREVIEW_MISMATCH` 而非泄漏。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_preview = PreviewUnitPathResultDTO(
        unit_id=7,
        origin_x=3,
        origin_y=2,
        moves_left=2.0,
        max_moves=2.0,
        results=[_build_preview_item(0, 4, 2), _build_preview_item(1, 5, 3)],
    )
    raw = base_preview.model_dump(mode="json")
    poisoned_model = base_preview.model_copy(update={"unit_id": _ExplodingEqValue()})
    script.preview_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, PREVIEW_TOOL, raw, model=poisoned_model
    )

    with pytest.raises(GameAdapterFaultError) as exc_info:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2), (5, 3)))

    assert exc_info.value.code == "PATH_PREVIEW_MISMATCH"
    assert exc_info.value.confirmation_sent is False
    assert [name for name, _ in script.tactical_calls] == [CONTEXT_TOOL, PREVIEW_TOOL]


@pytest.mark.parametrize("mode", ["closed", "faulted"])
async def test_layer2_tactical_closed_or_faulted_fast_fail_zero_rpc(tactical_rig, mode):
    """会话已关闭或故障时直接快速抛 `GameAdapterFaultError(confirmation_sent=False)` 且零下行。"""
    state, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()
    script.calls.clear()

    if mode == "closed":
        await state.aclose()
    else:
        script.state = State.FAULTED

    with pytest.raises(GameAdapterFaultError) as sync_err:
        await ops.sync_turn_context()
    assert sync_err.value.confirmation_sent is False

    with pytest.raises(GameAdapterFaultError) as query_err:
        await ops.get_tactical_candidates("U1", target_coords=((4, 2),))
    assert query_err.value.confirmation_sent is False

    assert not script.tactical_calls
    assert not script.calls


async def test_layer2_tactical_allows_shared_non_cyclic_subobjects(tactical_rig):
    """验证显式栈仅拒绝真正循环引用，合法 JSON 中复用的非循环同引用子对象可正常通过校验。"""
    _, script, ops = tactical_rig
    await ops.sync_turn_context()
    script.tactical_calls.clear()

    base_model = _build_unit_context()
    raw_ctx = base_model.model_dump(mode="json")
    shared_preview = {
        "predicted_attacker_damage": 18,
        "predicted_defender_damage": 42,
        "attacker_strength": 8,
        "defender_strength": 5,
        "modifiers": ["HILLS"],
    }
    raw_ctx["candidate_actions"][0]["combat_preview"] = shared_preview
    raw_ctx["candidate_actions"][1]["combat_preview"] = shared_preview
    ctx_model = UnitTacticalContextDTO.model_validate(raw_ctx, strict=True)
    script.context_reply_override = McpToolCallOutcome(McpOutcomeKind.OK, CONTEXT_TOOL, raw_ctx, model=ctx_model)

    shared_sources = {
        "reachability": "NATIVE",
        "next_step": "NATIVE",
        "turn1_end": "PYTHON_ESTIMATE",
        "estimated_turns": "PYTHON_ESTIMATE",
        "waypoints": "MOCK",
    }
    preview_model = PreviewUnitPathResultDTO(
        unit_id=7,
        origin_x=3,
        origin_y=2,
        moves_left=2.0,
        max_moves=2.0,
        results=[_build_preview_item(0, 4, 2), _build_preview_item(0, 5, 3)],
    )
    raw_preview = preview_model.model_dump(mode="json")
    raw_preview["results"][0]["sources"] = shared_sources
    raw_preview["results"][1]["sources"] = shared_sources
    validated_preview = PreviewUnitPathResultDTO.model_validate(raw_preview, strict=True)
    script.preview_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK, PREVIEW_TOOL, raw_preview, model=validated_preview
    )

    snapshot = await ops.get_tactical_candidates("U1", target_coords=((4, 2), (5, 3)))
    assert snapshot.resolved_unit_id == 7
    assert len(snapshot.path_previews) == 2

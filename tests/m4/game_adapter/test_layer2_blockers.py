"""E2-2（24 类回合结束硬阻塞与待决攻城占领弹窗只读扫描）离线契约测试。"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import re
from typing import Any

import pytest

from civ5_agent_console.orchestrator.game_adapter import layer2_state
from civ5_agent_console.orchestrator.game_adapter.layer2_blockers import (
    ENDTURN_BLOCKING_ESCALATION_MAP,
    NO_BLOCKING_NAME,
    PENDING_CITY_CAPTURE_BLOCKER_TYPE,
    BlockerScanOperations,
    build_end_turn_blocker,
    build_pending_capture_blocker,
    deduplicate_blockers,
    resolve_blocker_entity_ref,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionStateEnum as State
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind, McpToolCallOutcome
from civ5_agent_console.orchestrator.game_adapter.short_codes import EntityKey, EntityObservation
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.bridge import BridgeStatusDTO
from civ5_agent_console.schemas.city_gov import PendingCityCaptureDTO
from civ5_agent_console.schemas.game_state import EndTurnStatusDTO, TurnOverviewDTO
from civ5_agent_console.schemas.orchestrator import (
    ShortCodeEntityKindEnum as Kind,
    TurnBlockerSummaryDTO,
)

from .test_layer0_session_unit import build_config
from .test_layer1_perception_unit import DiskStore
from .test_layer2_shared import Script

BRIDGE_TOOL = "get_bridge_status"
OVERVIEW_TOOL = "get_turn_overview"
CAPTURE_TOOL = "get_pending_city_capture"
ALLOWED_READ_ONLY_TOOLS = frozenset({BRIDGE_TOOL, OVERVIEW_TOOL, CAPTURE_TOOL})

TACTICAL_NON_ESCALATED_BLOCKERS = frozenset(
    {
        "ENDTURN_BLOCKING_UNITS",
        "ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS",
        "ENDTURN_BLOCKING_STACKED_UNITS",
        "ENDTURN_BLOCKING_CITY_RANGE_ATTACK",
    }
)


class _IntSubclass(int):
    """用于验证实体 ID 与原始载荷严格拦截 `int` 子类的测试辅助类型。"""


class _EqualityToIntMeta(type):
    """自定义元类：对原生 `int` 返回相等，用于验证类型比较采用身份比较 `is`。"""

    def __eq__(cls, other: object) -> bool:
        return other is int


class _MetaIntSubclass(int, metaclass=_EqualityToIntMeta):
    """带自定义相等元类的 `int` 子类，必须被身份比较拒绝。"""


class _DictSubclass(dict):
    """用于验证原始载荷严格拦截 `dict` 子类的测试辅助类型。"""


class _ListSubclass(list):
    """用于验证原始载荷严格拦截 `list` 子类的测试辅助类型。"""


class _StrSubclass(str):
    """用于验证原始载荷严格拦截 `str` 子类的测试辅助类型。"""


class _ExplodingEqStr(str):
    """保留原生哈希但 `__eq__` 抛 `RuntimeError` 的 `str` 子类键。"""

    __hash__ = str.__hash__

    def __eq__(self, other: object) -> bool:
        raise RuntimeError("不应触发该 str 子类键的 __eq__")


class _ExplodingNameMeta(type):
    """自定义元类：读取 `__name__` 时抛 `RuntimeError`，验证错误文案不触碰受污染类型名。"""

    def __getattribute__(cls, name: str):
        if name == "__name__":
            raise RuntimeError("不应读取受污染类型的 __name__")
        return super().__getattribute__(name)


class _ExplodingNameStr(str, metaclass=_ExplodingNameMeta):
    """元类读取 `__name__` 抛 `RuntimeError` 的 `str` 子类键。"""


class _ExplodingNameValue(metaclass=_ExplodingNameMeta):
    """元类读取 `__name__` 抛 `RuntimeError` 的非 JSON 值。"""


class _ExplodingEqValue:
    """`__eq__` 抛 `RuntimeError` 的对象，用于验证模型等值比较异常转为协议故障。"""

    def __eq__(self, other: object) -> bool:
        raise RuntimeError("不应触发该对象的 __eq__")


def _build_deeply_nested_list(depth: int) -> list[Any]:
    """迭代构造指定层数的原生嵌套 `list`，用于测试显式栈防 `RecursionError`。"""
    root: list[Any] = []
    cursor = root
    for _ in range(depth):
        child: list[Any] = []
        cursor.append(child)
        cursor = child
    return root


def _make_end_turn_status(
    *,
    is_turn_active: bool = True,
    can_end_turn_now: bool = True,
    blocking_type_id: int = -1,
    blocking_type_name: str = NO_BLOCKING_NAME,
    blocking_unit_id: int | None = None,
    blocking_city_id: int | None = None,
    notification_summary: str | None = None,
) -> EndTurnStatusDTO:
    """构造测试用 `EndTurnStatusDTO` 实例。"""
    return EndTurnStatusDTO(
        is_turn_active=is_turn_active,
        can_end_turn_now=can_end_turn_now,
        blocking_type_id=blocking_type_id,
        blocking_type_name=blocking_type_name,
        blocking_unit_id=blocking_unit_id,
        blocking_city_id=blocking_city_id,
        notification_summary=notification_summary,
    )


def _make_bridge_reply(
    end_turn_status: EndTurnStatusDTO | None,
    *,
    raw_override: dict[str, Any] | None = None,
    model_override: Any = None,
) -> McpToolCallOutcome[Any]:
    """构造 `get_bridge_status` 标准回包。"""
    model = BridgeStatusDTO(
        runtime_mode="MOCK",
        read_only=False,
        connected=True,
        active_session_id="game-A",
        turn_overview_auto_seq=1,
        end_turn_status=end_turn_status,
    )
    raw = model.model_dump(mode="json") if raw_override is None else raw_override
    final_model = model if model_override is None else model_override
    return McpToolCallOutcome(McpOutcomeKind.OK, BRIDGE_TOOL, raw, model=final_model)


def _make_overview_reply(
    end_turn_status: EndTurnStatusDTO | None,
    *,
    raw_override: dict[str, Any] | None = None,
    model_override: Any = None,
) -> McpToolCallOutcome[Any]:
    """构造 `get_turn_overview` 标准回包。"""
    model = TurnOverviewDTO(
        turn_number=12,
        active_player_id=1,
        player_civ="CIVILIZATION_ROME",
        end_turn_status=end_turn_status,
    )
    raw = model.model_dump(mode="json") if raw_override is None else raw_override
    final_model = model if model_override is None else model_override
    return McpToolCallOutcome(McpOutcomeKind.OK, OVERVIEW_TOOL, raw, model=final_model)


def _make_capture_reply(
    capture: PendingCityCaptureDTO,
    *,
    raw_override: dict[str, Any] | None = None,
    model_override: Any = None,
) -> McpToolCallOutcome[Any]:
    """构造 `get_pending_city_capture` 标准回包。"""
    raw = capture.model_dump(mode="json") if raw_override is None else raw_override
    final_model = capture if model_override is None else model_override
    return McpToolCallOutcome(McpOutcomeKind.OK, CAPTURE_TOOL, raw, model=final_model)


class BlockerScript(Script):
    """在 E1 脚本会话上扩展阻塞扫描三项只读工具的脚本响应与调用审计。"""

    def __init__(self) -> None:
        """初始化默认无阻塞、无待决占领响应及工具调用记录队列。"""
        super().__init__()
        self.scan_calls: list[tuple[str, dict[str, Any]]] = []
        self.bridge_replies: list[Any] = []
        self.overview_replies: list[Any] = []
        self.capture_replies: list[Any] = []
        self.default_bridge_status: EndTurnStatusDTO | None = _make_end_turn_status()
        self.default_overview_status: EndTurnStatusDTO | None = _make_end_turn_status()
        self.default_capture: PendingCityCaptureDTO = PendingCityCaptureDTO(
            has_pending_capture=False,
            stale=False,
        )

    def reset_scan_calls(self) -> None:
        """清空扫描阶段工具调用记录，便于断言后续单次扫描的零写与调用次数。"""
        self.scan_calls.clear()

    async def call_tool(self, name: str, args: dict[str, Any], **kwargs: Any):
        """拦截阻塞扫描调用，感知同步阶段仍透传父类脚本。"""
        if name == BRIDGE_TOOL and args.get("include_end_turn_status") is True:
            self.scan_calls.append((name, deepcopy(args)))
            assert kwargs == {"expected_model": BridgeStatusDTO}
            if self.bridge_replies:
                nxt = self.bridge_replies.pop(0)
                if isinstance(nxt, BaseException):
                    raise nxt
                return nxt
            return _make_bridge_reply(self.default_bridge_status)

        if name == OVERVIEW_TOOL and self.overview_replies:
            self.scan_calls.append((name, deepcopy(args)))
            assert args == {}
            assert kwargs == {"expected_model": TurnOverviewDTO}
            nxt = self.overview_replies.pop(0)
            if isinstance(nxt, BaseException):
                raise nxt
            return nxt

        if name == CAPTURE_TOOL:
            self.scan_calls.append((name, deepcopy(args)))
            assert args == {}
            assert kwargs == {"expected_model": PendingCityCaptureDTO}
            if self.capture_replies:
                nxt = self.capture_replies.pop(0)
                if isinstance(nxt, BaseException):
                    raise nxt
                return nxt
            return _make_capture_reply(self.default_capture)

        return await super().call_tool(name, args, **kwargs)


@pytest.fixture
def blocker_rig(monkeypatch, tmp_path):
    """装配共享 `AdapterState`、离线阻塞脚本与 `BlockerScanOperations`。"""
    script = BlockerScript()
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    state = AdapterState(config=build_config(), asset_store=DiskStore(tmp_path))
    ops = BlockerScanOperations(state)
    return state, script, ops


def _extract_lua_endturn_blocking_enums() -> list[str]:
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
    return re.findall(r'"(ENDTURN_BLOCKING_[A-Z0-9_]+)"', match.group("body"))


def _seed_synced_entities(state: AdapterState) -> None:
    """在已同步视野内写入我方单位/城市及同号敌方单位，便于校验短码命中与敌我同号隔离。"""
    observations = [
        EntityObservation(EntityKey(Kind.OUR_UNIT, 1, 7), x=3, y=2, unit_type="WARRIOR", hp=100, max_hp=100),
        EntityObservation(EntityKey(Kind.ENEMY_UNIT, 2, 7), x=4, y=2, unit_type="ARCHER", hp=80, max_hp=100),
        EntityObservation(EntityKey(Kind.OUR_CITY, 1, 3), x=2, y=2, display_name="罗马", population=5, population_measured=True),
        EntityObservation(EntityKey(Kind.ENEMY_CITY, 2, 3), x=8, y=8, display_name="雅典", population=4, population_measured=True),
    ]
    state.resolver.update("game-A", 12, observations)


def test_layer2_blockers_lua_enum_parity_and_immutability():
    """校验 `ENDTURN_BLOCKING_ESCALATION_MAP` 与 Lua 24 类枚举 100% 一致且不可变。"""
    lua_enums = _extract_lua_endturn_blocking_enums()
    assert len(lua_enums) == 24
    assert len(set(lua_enums)) == 24
    assert set(ENDTURN_BLOCKING_ESCALATION_MAP.keys()) == set(lua_enums)
    assert len(ENDTURN_BLOCKING_ESCALATION_MAP) == 24

    non_escalated = {k for k, v in ENDTURN_BLOCKING_ESCALATION_MAP.items() if v is False}
    escalated = {k for k, v in ENDTURN_BLOCKING_ESCALATION_MAP.items() if v is True}
    assert non_escalated == TACTICAL_NON_ESCALATED_BLOCKERS
    assert len(non_escalated) == 4
    assert len(escalated) == 20
    assert NO_BLOCKING_NAME not in ENDTURN_BLOCKING_ESCALATION_MAP

    with pytest.raises(TypeError):
        ENDTURN_BLOCKING_ESCALATION_MAP["ENDTURN_BLOCKING_UNITS"] = True  # type: ignore[index]


def test_layer2_blockers_init_and_helpers_type_guards(blocker_rig):
    """验证构造器与纯辅助函数对非法类型、双实体冲突与非法 ID 的严格拦截。"""
    state, _, _ = blocker_rig
    with pytest.raises(TypeError):
        BlockerScanOperations(object())  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        resolve_blocker_entity_ref(object(), unit_id=1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        build_end_turn_blocker(object(), _make_end_turn_status())  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        build_end_turn_blocker(state, object())  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        build_pending_capture_blocker(object(), PendingCityCaptureDTO(has_pending_capture=False))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        build_pending_capture_blocker(state, object())  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        deduplicate_blockers("not-a-sequence")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        deduplicate_blockers([object()])  # type: ignore[list-item]

    with pytest.raises(GameAdapterFaultError) as conflict_err:
        resolve_blocker_entity_ref(state, unit_id=7, city_id=3)
    assert conflict_err.value.confirmation_sent is False

    for bad_id in (True, False, -1, _IntSubclass(7), _MetaIntSubclass(7), 7.0, "7"):
        with pytest.raises(GameAdapterFaultError) as unit_err:
            resolve_blocker_entity_ref(state, unit_id=bad_id)  # type: ignore[arg-type]
        assert unit_err.value.confirmation_sent is False
        with pytest.raises(GameAdapterFaultError) as city_err:
            resolve_blocker_entity_ref(state, city_id=bad_id)  # type: ignore[arg-type]
        assert city_err.value.confirmation_sent is False


async def test_layer2_blockers_entity_ref_resolution_modes(blocker_rig):
    """验证同步命中短码（含敌我同号隔离）、未同步/失效回落整数及全缺失返回 None。"""
    state, _, _ = blocker_rig

    # 未同步：直接回落原生整数；全缺失返回 None
    assert resolve_blocker_entity_ref(state) is None
    assert resolve_blocker_entity_ref(state, unit_id=7) == 7
    assert resolve_blocker_entity_ref(state, city_id=3) == 3

    # 同步后：命中我方唯一短码（即使存在同号敌方单位/城市亦能精确解析我方）
    await state.synchronize()
    _seed_synced_entities(state)
    assert resolve_blocker_entity_ref(state, unit_id=7) == "U1"
    assert resolve_blocker_entity_ref(state, city_id=3) == "C1"
    assert resolve_blocker_entity_ref(state, unit_id=999) == 999
    assert resolve_blocker_entity_ref(state, city_id=888) == 888

    # 写后缓存失效：安全回落原生整数
    state.invalidate()
    assert resolve_blocker_entity_ref(state, unit_id=7) == 7
    assert resolve_blocker_entity_ref(state, city_id=3) == 3


@pytest.mark.parametrize("blocking_name", list(ENDTURN_BLOCKING_ESCALATION_MAP.keys()))
@pytest.mark.parametrize("cache_mode", ["synced", "unsynced", "invalidated"])
async def test_layer2_blockers_all_24_enums_single_blocker_scan(
    blocker_rig,
    blocking_name: str,
    cache_mode: str,
):
    """24 类官方阻塞逐样本单阻塞参数化扫描：核验分级、短码/整数回落、描述与绝对零写。"""
    state, script, ops = blocker_rig
    if cache_mode in ("synced", "invalidated"):
        await state.synchronize()
        _seed_synced_entities(state)
        if cache_mode == "invalidated":
            state.invalidate()

    is_unit_blocker = blocking_name in {
        "ENDTURN_BLOCKING_UNITS",
        "ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS",
        "ENDTURN_BLOCKING_UNIT_PROMOTION",
        "ENDTURN_BLOCKING_STACKED_UNITS",
    }
    is_city_blocker = blocking_name in {
        "ENDTURN_BLOCKING_PRODUCTION",
        "ENDTURN_BLOCKING_CITY_RANGE_ATTACK",
    }

    unit_id = 7 if is_unit_blocker else None
    city_id = 3 if is_city_blocker else None
    use_summary = cache_mode == "synced"
    summary = f"  {blocking_name} 需要立即处理  " if use_summary else None

    script.default_bridge_status = _make_end_turn_status(
        is_turn_active=True,
        can_end_turn_now=False,
        blocking_type_id=1,
        blocking_type_name=blocking_name,
        blocking_unit_id=unit_id,
        blocking_city_id=city_id,
        notification_summary=summary,
    )
    script.reset_scan_calls()

    blockers = await ops.scan_turn_blockers()
    assert len(blockers) == 1
    item = blockers[0]
    assert item.blocker_type == blocking_name
    assert item.requires_human_or_tier1 is ENDTURN_BLOCKING_ESCALATION_MAP[blocking_name]

    if is_unit_blocker:
        assert item.entity_ref == ("U1" if cache_mode == "synced" else 7)
    elif is_city_blocker:
        assert item.entity_ref == ("C1" if cache_mode == "synced" else 3)
    else:
        assert item.entity_ref is None

    if use_summary:
        assert item.description == f"{blocking_name} 需要立即处理"
    else:
        assert blocking_name in item.description
        assert item.description.strip()

    called_tools = {call[0] for call in script.scan_calls}
    assert called_tools <= ALLOWED_READ_ONLY_TOOLS
    assert [call[0] for call in script.scan_calls] == [BRIDGE_TOOL, CAPTURE_TOOL]


async def test_layer2_blockers_empty_state_zero_overview_calls(blocker_rig):
    """`NO_BLOCKING` + `can_end_turn_now=True` + 无占领返回空列表，零次补查 `get_turn_overview`。"""
    _, script, ops = blocker_rig
    script.default_bridge_status = _make_end_turn_status(
        is_turn_active=True,
        can_end_turn_now=True,
        blocking_type_name=NO_BLOCKING_NAME,
    )
    script.default_capture = PendingCityCaptureDTO(has_pending_capture=False, stale=False)
    script.reset_scan_calls()

    result = await ops.scan_turn_blockers()
    assert result == []
    assert [c[0] for c in script.scan_calls] == [BRIDGE_TOOL, CAPTURE_TOOL]


async def test_layer2_blockers_unknown_enum_preserved_and_escalated(blocker_rig):
    """未知非空无空白阻塞枚举原样保留并保守上提（`requires_human_or_tier1=True`）。"""
    _, script, ops = blocker_rig
    script.default_bridge_status = _make_end_turn_status(
        is_turn_active=True,
        can_end_turn_now=False,
        blocking_type_id=999,
        blocking_type_name="ENDTURN_BLOCKING_FUTURE_EVENT",
        notification_summary=None,
    )
    script.reset_scan_calls()

    result = await ops.scan_turn_blockers()
    assert len(result) == 1
    assert result[0].blocker_type == "ENDTURN_BLOCKING_FUTURE_EVENT"
    assert result[0].requires_human_or_tier1 is True
    assert "ENDTURN_BLOCKING_FUTURE_EVENT" in result[0].description
    assert result[0].entity_ref is None


async def test_layer2_blockers_pending_capture_composite_dedup_and_convergence(blocker_rig):
    """验证单独占领、阻塞与占领并存、同类同实体去重及清障前后两次扫描收敛。"""
    state, script, ops = blocker_rig
    await state.synchronize()
    _seed_synced_entities(state)

    # 1. 单独待决攻城占领（有城市名与可用处置选项）
    script.default_bridge_status = _make_end_turn_status(
        is_turn_active=True,
        can_end_turn_now=True,
        blocking_type_name=NO_BLOCKING_NAME,
    )
    script.default_capture = PendingCityCaptureDTO(
        has_pending_capture=True,
        stale=False,
        city_id=3,
        city_name="罗马",
        available_decisions=["ANNEX", "PUPPET", "RAZE"],
    )
    script.reset_scan_calls()
    solo = await ops.scan_turn_blockers()
    assert len(solo) == 1
    assert solo[0].blocker_type == PENDING_CITY_CAPTURE_BLOCKER_TYPE
    assert solo[0].entity_ref == "C1"
    assert solo[0].requires_human_or_tier1 is True
    assert "罗马" in solo[0].description
    assert "ANNEX" in solo[0].description and "PUPPET" in solo[0].description and "RAZE" in solo[0].description

    # 2. 阻塞与占领并存 -> 2 条
    script.default_bridge_status = _make_end_turn_status(
        is_turn_active=True,
        can_end_turn_now=False,
        blocking_type_id=1,
        blocking_type_name="ENDTURN_BLOCKING_UNITS",
        blocking_unit_id=7,
    )
    script.reset_scan_calls()
    both = await ops.scan_turn_blockers()
    assert len(both) == 2
    assert [b.blocker_type for b in both] == ["ENDTURN_BLOCKING_UNITS", PENDING_CITY_CAPTURE_BLOCKER_TYPE]
    assert [b.entity_ref for b in both] == ["U1", "C1"]
    assert [b.requires_human_or_tier1 for b in both] == [False, True]

    # 3. 同类同实体去重 -> 1 条
    script.default_bridge_status = _make_end_turn_status(
        is_turn_active=True,
        can_end_turn_now=False,
        blocking_type_id=42,
        blocking_type_name=PENDING_CITY_CAPTURE_BLOCKER_TYPE,
        blocking_city_id=3,
        notification_summary="攻城占领待决",
    )
    script.reset_scan_calls()
    deduped = await ops.scan_turn_blockers()
    assert len(deduped) == 1
    assert deduped[0].blocker_type == PENDING_CITY_CAPTURE_BLOCKER_TYPE
    assert deduped[0].entity_ref == "C1"

    # 4. 清障后再次扫描状态收敛为 []
    script.default_bridge_status = _make_end_turn_status(
        is_turn_active=True,
        can_end_turn_now=True,
        blocking_type_name=NO_BLOCKING_NAME,
    )
    script.default_capture = PendingCityCaptureDTO(has_pending_capture=False, stale=False)
    script.reset_scan_calls()
    converged = await ops.scan_turn_blockers()
    assert converged == []
    assert {c[0] for c in script.scan_calls} <= ALLOWED_READ_ONLY_TOOLS


def test_layer2_blockers_pending_capture_builder_edge_cases(blocker_rig):
    """验证 `build_pending_capture_blocker` 缺失城市 ID/选项兜底与 `deduplicate_blockers` 保序。"""
    state, _, _ = blocker_rig
    assert build_pending_capture_blocker(state, PendingCityCaptureDTO(has_pending_capture=False, stale=False)) is None
    assert build_pending_capture_blocker(state, PendingCityCaptureDTO(has_pending_capture=True, stale=True)) is None

    cap = PendingCityCaptureDTO(
        has_pending_capture=True,
        stale=None,
        city_id=None,
        city_name=None,
        can_annex=True,
        can_liberate=True,
    )
    built = build_pending_capture_blocker(state, cap)
    assert built is not None
    assert built.blocker_type == PENDING_CITY_CAPTURE_BLOCKER_TYPE
    assert built.entity_ref is None
    assert built.requires_human_or_tier1 is True
    assert "ANNEX" in built.description and "LIBERATE" in built.description

    first = TurnBlockerSummaryDTO(blocker_type="ENDTURN_BLOCKING_UNITS", entity_ref="U1", description="first")
    second = TurnBlockerSummaryDTO(blocker_type="ENDTURN_BLOCKING_UNITS", entity_ref="U1", description="dup")
    third = TurnBlockerSummaryDTO(blocker_type="ENDTURN_BLOCKING_UNITS", entity_ref=1, description="int-ref")
    deduped = deduplicate_blockers([first, second, third])
    assert deduped == [first, third]


@pytest.mark.parametrize(
    "second_capture,expect_fault,expect_count",
    [
        (PendingCityCaptureDTO(has_pending_capture=False, stale=False), False, 0),
        (
            PendingCityCaptureDTO(
                has_pending_capture=True,
                stale=False,
                city_id=55,
                city_name="斯巴达",
                available_decisions=["PUPPET"],
            ),
            False,
            1,
        ),
        (PendingCityCaptureDTO(has_pending_capture=False, stale=True), True, 0),
        (PendingCityCaptureDTO(has_pending_capture=True, stale=True, city_id=55), True, 0),
    ],
)
async def test_layer2_blockers_pending_capture_stale_retry_matrix(
    blocker_rig,
    second_capture: PendingCityCaptureDTO,
    expect_fault: bool,
    expect_count: int,
):
    """验证 `stale=True` 至多原样重查一次：恢复无占领/有效占领成功，二次仍 `stale=True` 抛故障。"""
    _, script, ops = blocker_rig
    script.default_bridge_status = _make_end_turn_status(
        is_turn_active=True,
        can_end_turn_now=True,
        blocking_type_name=NO_BLOCKING_NAME,
    )
    script.capture_replies = [
        _make_capture_reply(PendingCityCaptureDTO(has_pending_capture=False, stale=True)),
        _make_capture_reply(second_capture),
    ]
    script.reset_scan_calls()

    if expect_fault:
        with pytest.raises(GameAdapterFaultError) as err:
            await ops.scan_turn_blockers()
        assert err.value.confirmation_sent is False
    else:
        result = await ops.scan_turn_blockers()
        assert len(result) == expect_count
        if expect_count == 1:
            assert result[0].blocker_type == PENDING_CITY_CAPTURE_BLOCKER_TYPE
            assert result[0].entity_ref == 55
            assert "斯巴达" in result[0].description

    assert [c[0] for c in script.scan_calls] == [BRIDGE_TOOL, CAPTURE_TOOL, CAPTURE_TOOL]


@pytest.mark.parametrize(
    "bad_bridge_status",
    [
        None,
        _make_end_turn_status(is_turn_active=False, can_end_turn_now=False, blocking_type_name="ENDTURN_BLOCKING_UNITS"),
        _make_end_turn_status(is_turn_active=True, can_end_turn_now=False, blocking_type_name=NO_BLOCKING_NAME),
        _make_end_turn_status(is_turn_active=True, can_end_turn_now=True, blocking_type_name="ENDTURN_BLOCKING_RESEARCH"),
        _make_end_turn_status(is_turn_active=True, can_end_turn_now=True, blocking_type_name=NO_BLOCKING_NAME, blocking_unit_id=7),
        _make_end_turn_status(is_turn_active=True, can_end_turn_now=True, blocking_type_name=NO_BLOCKING_NAME, blocking_city_id=3),
        _make_end_turn_status(is_turn_active=True, can_end_turn_now=False, blocking_type_name=""),
        _make_end_turn_status(is_turn_active=True, can_end_turn_now=False, blocking_type_name="  "),
        _make_end_turn_status(is_turn_active=True, can_end_turn_now=False, blocking_type_name="ENDTURN BLOCKING"),
    ],
)
@pytest.mark.parametrize("overview_recovers", [True, False])
async def test_layer2_blockers_overview_fallback_matrix(
    blocker_rig,
    bad_bridge_status: EndTurnStatusDTO | None,
    overview_recovers: bool,
):
    """缺失/非活动/矛盾/非法阻塞名触发至多一次 `get_turn_overview` 补查，失败立即抛故障。"""
    _, script, ops = blocker_rig
    script.bridge_replies = [_make_bridge_reply(bad_bridge_status)]
    if overview_recovers:
        resolved = _make_end_turn_status(
            is_turn_active=True,
            can_end_turn_now=False,
            blocking_type_id=5,
            blocking_type_name="ENDTURN_BLOCKING_RESEARCH",
            notification_summary="请选择研发科技",
        )
        script.overview_replies = [_make_overview_reply(resolved)]
    else:
        script.overview_replies = [_make_overview_reply(bad_bridge_status)]
    script.reset_scan_calls()

    if overview_recovers:
        result = await ops.scan_turn_blockers()
        assert len(result) == 1
        assert result[0].blocker_type == "ENDTURN_BLOCKING_RESEARCH"
        assert result[0].requires_human_or_tier1 is True
        assert [c[0] for c in script.scan_calls] == [BRIDGE_TOOL, OVERVIEW_TOOL, CAPTURE_TOOL]
    else:
        with pytest.raises(GameAdapterFaultError) as err:
            await ops.scan_turn_blockers()
        assert err.value.confirmation_sent is False
        assert [c[0] for c in script.scan_calls] == [BRIDGE_TOOL, OVERVIEW_TOOL]


@pytest.mark.parametrize(
    "case_name,setup_fn",
    [
        (
            "dual_entity_conflict",
            lambda s: setattr(
                s,
                "default_bridge_status",
                _make_end_turn_status(
                    is_turn_active=True,
                    can_end_turn_now=False,
                    blocking_type_name="ENDTURN_BLOCKING_UNITS",
                    blocking_unit_id=7,
                    blocking_city_id=3,
                ),
            ),
        ),
        (
            "negative_unit_id",
            lambda s: setattr(
                s,
                "default_bridge_status",
                _make_end_turn_status(
                    is_turn_active=True,
                    can_end_turn_now=False,
                    blocking_type_name="ENDTURN_BLOCKING_UNITS",
                    blocking_unit_id=-1,
                ),
            ),
        ),
        (
            "negative_city_id",
            lambda s: setattr(
                s,
                "default_bridge_status",
                _make_end_turn_status(
                    is_turn_active=True,
                    can_end_turn_now=False,
                    blocking_type_name="ENDTURN_BLOCKING_PRODUCTION",
                    blocking_city_id=-2,
                ),
            ),
        ),
        (
            "bool_unit_id_in_raw",
            lambda s: s.bridge_replies.append(
                _make_bridge_reply(
                    _make_end_turn_status(
                        is_turn_active=True,
                        can_end_turn_now=False,
                        blocking_type_name="ENDTURN_BLOCKING_UNITS",
                        blocking_unit_id=1,
                    ),
                    raw_override={
                        **BridgeStatusDTO(
                            runtime_mode="MOCK",
                            connected=True,
                            active_session_id="game-A",
                            end_turn_status=_make_end_turn_status(
                                is_turn_active=True,
                                can_end_turn_now=False,
                                blocking_type_name="ENDTURN_BLOCKING_UNITS",
                                blocking_unit_id=1,
                            ),
                        ).model_dump(mode="json"),
                        "end_turn_status": {
                            "is_turn_active": True,
                            "can_end_turn_now": False,
                            "blocking_type_id": 1,
                            "blocking_type_name": "ENDTURN_BLOCKING_UNITS",
                            "blocking_unit_id": True,
                            "blocking_city_id": None,
                            "notification_summary": None,
                        },
                    },
                )
            ),
        ),
        (
            "missing_explicit_blocking_type_name",
            lambda s: s.bridge_replies.append(
                _make_bridge_reply(
                    _make_end_turn_status(is_turn_active=True, can_end_turn_now=True),
                    raw_override={
                        "runtime_mode": "MOCK",
                        "read_only": False,
                        "connected": True,
                        "active_session_id": "game-A",
                        "turn_overview_auto_seq": 1,
                        "end_turn_status": {
                            "is_turn_active": True,
                            "can_end_turn_now": True,
                        },
                    },
                )
            ),
        ),
        (
            "capture_missing_has_pending_capture_key",
            lambda s: s.capture_replies.append(
                _make_capture_reply(
                    PendingCityCaptureDTO(has_pending_capture=False),
                    raw_override={"stale": False},
                )
            ),
        ),
        (
            "capture_false_with_negative_city_id",
            lambda s: setattr(
                s,
                "default_capture",
                PendingCityCaptureDTO(has_pending_capture=False, stale=False, city_id=-5),
            ),
        ),
        (
            "capture_false_with_illegal_type_field",
            lambda s: s.capture_replies.append(
                _make_capture_reply(
                    PendingCityCaptureDTO(has_pending_capture=False, stale=False, capture_gold=10),
                    raw_override={
                        "has_pending_capture": False,
                        "stale": False,
                        "capture_gold": "10",
                    },
                )
            ),
        ),
        (
            "non_ok_business_rejected",
            lambda s: s.bridge_replies.append(
                McpToolCallOutcome(
                    McpOutcomeKind.BUSINESS_REJECTED,
                    BRIDGE_TOOL,
                    {"error": "rejected"},
                    model=None,
                )
            ),
        ),
        (
            "wrong_tool_name",
            lambda s: s.bridge_replies.append(
                replace(
                    _make_bridge_reply(_make_end_turn_status()),
                    tool_name="other_tool",
                )
            ),
        ),
        (
            "non_dict_raw_payload",
            lambda s: s.bridge_replies.append(
                replace(
                    _make_bridge_reply(_make_end_turn_status()),
                    raw_payload=["not-a-dict"],
                )
            ),
        ),
        (
            "non_outcome_object",
            lambda s: s.bridge_replies.append(object()),
        ),
    ],
)
async def test_layer2_blockers_protocol_and_entity_faults(
    blocker_rig,
    case_name: str,
    setup_fn: Callable[[BlockerScript], Any],
):
    """核验双实体冲突、布尔/负 ID、缺显式必填键、非 OK 回包等均抛 `GameAdapterFaultError(confirmation_sent=False)`。"""
    _, script, ops = blocker_rig
    setup_fn(script)
    script.reset_scan_calls()

    with pytest.raises(GameAdapterFaultError) as err:
        await ops.scan_turn_blockers()
    assert err.value.confirmation_sent is False, f"用例 {case_name} 必须保持 confirmation_sent=False"
    assert {c[0] for c in script.scan_calls} <= ALLOWED_READ_ONLY_TOOLS


async def test_layer2_blockers_adversarial_payload_hardening(blocker_rig):
    """覆盖嵌套 `model_construct`、超深载荷、循环引用、恶意元类/子类键值、`NaN` 与 `__eq__` 抛异常。"""
    _, script, ops = blocker_rig

    base_model = BridgeStatusDTO(
        runtime_mode="MOCK",
        connected=True,
        active_session_id="game-A",
        end_turn_status=_make_end_turn_status(),
    )
    base_raw = base_model.model_dump(mode="json")

    # 1. 嵌套 model_construct 实例绕过
    constructed_ets = EndTurnStatusDTO.model_construct(
        is_turn_active=True,
        can_end_turn_now=True,
        blocking_type_name=NO_BLOCKING_NAME,
    )
    raw_nested_model = {**base_raw, "end_turn_status": constructed_ets}

    # 2. 超深嵌套载荷（深度 150 > 128），不可泄漏 RecursionError
    raw_deep = {**base_raw, "extra_deep": _build_deeply_nested_list(150)}

    # 3. 循环引用载荷
    cyclic: list[Any] = []
    cyclic.append(cyclic)
    raw_cycle = {**base_raw, "extra_cycle": cyclic}

    # 4. 各类恶意子类/元类/非有限浮点
    raw_exploding_eq_key = {
        _ExplodingEqStr("runtime_mode"): "MOCK",
        **{k: v for k, v in base_raw.items() if k != "runtime_mode"},
    }
    raw_exploding_name_key = {_ExplodingNameStr("bad_key"): 1, **base_raw}
    raw_exploding_name_val = {**base_raw, "bad_val": _ExplodingNameValue()}
    raw_meta_int = {**base_raw, "turn_overview_auto_seq": _MetaIntSubclass(1)}
    raw_dict_sub = {**base_raw, "extra_dict": _DictSubclass({"a": 1})}
    raw_list_sub = {**base_raw, "extra_list": _ListSubclass([1, 2])}
    raw_str_sub = {**base_raw, "active_session_id": _StrSubclass("game-A")}
    raw_nan = {**base_raw, "extra_float": float("nan")}
    raw_inf = {**base_raw, "extra_float": float("inf")}

    adversarial_raws = [
        raw_nested_model,
        raw_deep,
        raw_cycle,
        raw_exploding_eq_key,
        raw_exploding_name_key,
        raw_exploding_name_val,
        raw_meta_int,
        raw_dict_sub,
        raw_list_sub,
        raw_str_sub,
        raw_nan,
        raw_inf,
    ]
    for payload in adversarial_raws:
        script.bridge_replies = [
            McpToolCallOutcome(McpOutcomeKind.OK, BRIDGE_TOOL, payload, model=base_model)
        ]
        with pytest.raises(GameAdapterFaultError) as err:
            await ops.scan_turn_blockers()
        assert err.value.confirmation_sent is False

    # 5. model_copy 注入 __eq__ 抛异常的对象，必须收敛为 GameAdapterFaultError
    poisoned_model = base_model.model_copy(update={"active_session_id": _ExplodingEqValue()})
    script.bridge_replies = [
        McpToolCallOutcome(McpOutcomeKind.OK, BRIDGE_TOOL, dict(base_raw), model=poisoned_model)
    ]
    with pytest.raises(GameAdapterFaultError) as eq_err:
        await ops.scan_turn_blockers()
    assert eq_err.value.confirmation_sent is False


class _ExplodingKindValue:
    """`__str__` / `__repr__` 均抛 `RuntimeError` 的自定义 kind 对象。"""

    def __str__(self) -> str:
        raise RuntimeError("不应触发不受信任 kind 对象的 __str__")

    def __repr__(self) -> str:
        raise RuntimeError("不应触发不受信任 kind 对象的 __repr__")


@pytest.mark.parametrize("kind_case", ["exploding_str_kind", "self_referential_list_kind"])
async def test_layer2_blockers_invalid_reply_kind_sanitized_in_fault_details(
    blocker_rig,
    kind_case: str,
):
    """非法 `reply.kind` 写入故障详情前必须净化，不得泄漏 `RuntimeError` / `RecursionError`。"""
    _, script, ops = blocker_rig
    base_model = BridgeStatusDTO(
        runtime_mode="MOCK",
        connected=True,
        active_session_id="game-A",
        end_turn_status=_make_end_turn_status(),
    )
    base_raw = base_model.model_dump(mode="json")
    if kind_case == "exploding_str_kind":
        bad_kind: Any = _ExplodingKindValue()
    else:
        bad_kind = []
        bad_kind.append(bad_kind)
    script.bridge_replies = [
        McpToolCallOutcome(bad_kind, BRIDGE_TOOL, base_raw, model=base_model)
    ]
    script.reset_scan_calls()

    with pytest.raises(GameAdapterFaultError) as err:
        await ops.scan_turn_blockers()
    assert err.value.confirmation_sent is False
    assert err.value.fault.details.get("outcome_kind") == "<invalid>"
    assert [c[0] for c in script.scan_calls] == [BRIDGE_TOOL]


async def test_layer2_blockers_shared_dag_payload_allowed(blocker_rig):
    """验证合法非循环共享子对象（DAG）不被误杀为循环引用。"""
    _, script, ops = blocker_rig
    shared_list: list[str] = ["ANNEX", "PUPPET"]
    capture = PendingCityCaptureDTO(
        has_pending_capture=True,
        stale=False,
        city_id=9,
        city_name="雅典",
        available_decisions=["ANNEX", "PUPPET"],
    )
    raw = capture.model_dump(mode="json")
    raw["available_decisions"] = shared_list
    raw["extra_dag_copy"] = shared_list
    script.capture_replies = [McpToolCallOutcome(McpOutcomeKind.OK, CAPTURE_TOOL, raw, model=capture)]

    result = await ops.scan_turn_blockers()
    assert len(result) == 1
    assert result[0].blocker_type == PENDING_CITY_CAPTURE_BLOCKER_TYPE
    assert result[0].entity_ref == 9


async def test_layer2_blockers_closed_and_faulted_state_fast_fail_zero_calls(blocker_rig):
    """关闭或故障态实例必须快速抛 `GameAdapterFaultError(confirmation_sent=False)` 且零下行调用。"""
    state, script, ops = blocker_rig
    script.reset_scan_calls()

    # 故障态
    script.state = State.FAULTED
    with pytest.raises(GameAdapterFaultError) as fault_err:
        await ops.scan_turn_blockers()
    assert fault_err.value.confirmation_sent is False
    assert script.scan_calls == []

    # 关闭态
    await state.aclose()
    with pytest.raises(GameAdapterFaultError) as closed_err:
        await ops.scan_turn_blockers()
    assert closed_err.value.confirmation_sent is False
    assert script.scan_calls == []


def test_blocker_entity_ref_unavailable_returns_raw_id(blocker_rig):
    """确认适配器故障时在途扫描仍能保留原生编号。"""
    state, script, _ = blocker_rig
    script.state = State.FAULTED
    with pytest.raises(GameAdapterFaultError) as exc_info:
        state.require_cache()
    assert exc_info.value.fault.code == "ADAPTER_UNAVAILABLE"
    assert resolve_blocker_entity_ref(state, unit_id=7) == 7


def test_blocker_entity_ref_propagates_other_cache_fault(blocker_rig, monkeypatch):
    """确认其他缓存故障原样透传，保留异常对象及其上下文。"""
    from civ5_agent_console.orchestrator.game_adapter.protocol import build_adapter_fault_error

    state, _, _ = blocker_rig
    original_exc = build_adapter_fault_error(code="STALE_BRANCH", message="分支已失效")

    def fail_cache_read(self):
        """模拟缓存读取时发生分支故障，隔离实体解析的异常处理。"""
        raise original_exc

    monkeypatch.setattr(AdapterState, "require_cache", fail_cache_read)
    with pytest.raises(GameAdapterFaultError) as exc_info:
        resolve_blocker_entity_ref(state, city_id=3)
    assert exc_info.value is original_exc

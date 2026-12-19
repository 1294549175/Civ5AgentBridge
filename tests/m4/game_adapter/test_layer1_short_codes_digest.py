"""离线核验感知层的短码、标量摘要、存活快照和运行器边界。

使用真实契约和内存观察驱动状态机。虚拟源码只交给静态审计器，
仅干净导入探针需要独立 Python 解释器，不连接游戏或启动 MCP 服务。
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import inspect
from dataclasses import replace
from pathlib import Path
from textwrap import indent
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from civ5_agent_console.orchestrator import game_adapter
from civ5_agent_console.orchestrator.game_adapter.digest import (
    DigestLimits,
    build_scalar_digest,
    build_unit_survival_snapshot,
)
from civ5_agent_console.orchestrator.game_adapter.short_codes import (
    EntityKey,
    EntityObservation,
    StickyShortCodeResolver,
    UpgradeBinding,
    parse_entity_raw_id,
)
from civ5_agent_console.orchestrator.ports import OrchestratorConfigError, ShortCodeResolverPort
from civ5_agent_console.schemas.diplomacy import CityStateInfoDTO, CityStatesOverviewDTO
from civ5_agent_console.schemas.game_state import (
    CitySummaryDTO,
    EconomyDTO,
    EmpireIntelDTO,
    TurnOverviewDTO,
    UnitSummaryDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    ImageRefDTO,
    ShortCodeEntityKindEnum as Kind,
    ShortCodeEntryDTO,
    TurnSyncContextDTO,
)
from civ5_agent_console.schemas.world_map import GameMetadataDTO, NotificationItemDTO, NotificationsDTO


def _unit(raw: int, unit_type: str = "UNIT_ARCHER", owner: int = 0, **fields: Any) -> EntityObservation:
    """固定坐标以便检验同地换号不触发隐式继承。"""
    kind = Kind.OUR_UNIT if owner == 0 else Kind.ENEMY_UNIT
    return EntityObservation(EntityKey(kind, owner, raw), x=3, y=5, unit_type=unit_type, **fields)


def _codes(resolver: StickyShortCodeResolver) -> list[tuple[str, str]]:
    """保留公开列表的原始顺序，让排序错误直接体现在差异中。"""
    return [(entry.short_code, entry.entity_id) for entry in resolver.list_active_entries()]


@pytest.mark.parametrize("method", ["resolve_entity", "format_index_markdown"])
def test_resolver_port(method: str) -> None:
    """逐个比较未绑定同步方法，连同 self、默认值和返回注解一起锁定。"""
    assert isinstance(StickyShortCodeResolver(), ShortCodeResolverPort)
    implementation = getattr(StickyShortCodeResolver, method)
    contract = getattr(ShortCodeResolverPort, method)
    assert inspect.signature(implementation) == inspect.signature(contract)
    assert not inspect.iscoroutinefunction(implementation)
    assert not inspect.iscoroutinefunction(contract)


# 每个期望值均独立给出，避免用被测反解器生成测试预期。
ENTITIES = (
    (Kind.OUR_UNIT, 0, 101, "U1", "0:101:ARCHER", "0:101:ARCHER->COMPOSITE_BOWMAN", "UNIT"),
    (Kind.ENEMY_UNIT, 63, 501, "E1", "63:501:ARCHER", "63:501:ARCHER->COMPOSITE_BOWMAN", "UNIT"),
    (Kind.OUR_CITY, 0, 21, "C1", "0:21(3)", "0:21(4)", "CITY"),
    (Kind.ENEMY_CITY, 7, 22, "X1", "7:22(3)", "7:22(4)", "CITY"),
    (Kind.CITY_STATE, 41, 41, "S1", "CUL:41(3)", "CUL:41(4)", "PLAYER"),
)


@pytest.mark.parametrize("invalid", [1, True, False, b"0:1:ARCHER", "", " \t", "0:1:AR CHER", "0:\n1", "0:\u30001"])
def test_entity_id_rejected_before_coercion(invalid: Any) -> None:
    """拒绝自动转换以及嵌在语义串内部的各种空白。"""
    with pytest.raises(ValidationError) as exc:
        ShortCodeEntryDTO(short_code="U1", entity_id=invalid, entity_kind=Kind.OUR_UNIT)
    assert [error["loc"] for error in exc.value.errors()] == [("entity_id",)]


@pytest.mark.parametrize(
    "kind,owner,semantic",
    [
        (Kind.OUR_UNIT, 0, "0:5"), (Kind.OUR_UNIT, 0, "0:5:ARCHER->"),
        (Kind.OUR_UNIT, 0, "0:5:A->B->C"), (Kind.ENEMY_UNIT, 63, "63:-1:A"),
        (Kind.ENEMY_UNIT, 63, "6:5:ARCHER"), (Kind.OUR_CITY, 0, "0:1(-1)"),
        (Kind.OUR_CITY, 0, "0:1()"), (Kind.ENEMY_CITY, 7, "7:22(4)tail"),
        (Kind.ENEMY_CITY, 7, "8:22(4)"), (Kind.CITY_STATE, 41, "BAD:41(?)"),
        (Kind.CITY_STATE, 41, "MIL:42(3)"), (Kind.CITY_STATE, 41, "CUL:４１(3)"),
    ],
)
def test_malformed_semantics(kind: Kind, owner: int, semantic: str) -> None:
    """以契约允许的无空白坏串触发反解器的格式及归属校验。"""
    entry = ShortCodeEntryDTO(short_code="K1", entity_kind=kind, owner_player_id=owner, entity_id=semantic)
    with pytest.raises(ValueError):
        parse_entity_raw_id(entry)


@pytest.mark.parametrize("kind,owner,raw,code,old,current,category", ENTITIES)
def test_reference_forms_and_filters(
    kind: Kind, owner: int, raw: int, code: str, old: str, current: str, category: str,
) -> None:
    """五类实体均须从历史及当前别名还原同一条目，所有入口应用相同类别过滤。"""
    key = EntityKey(kind, owner, raw)
    if category == "UNIT":
        before = _unit(raw, owner=owner)
        after = replace(before, unit_type="UNIT_COMPOSITE_BOWMAN")
    else:
        before = EntityObservation(key, population=3, population_measured=True, city_state_trait="CULTURED")
        after = replace(before, population=4)
    resolver = StickyShortCodeResolver()
    resolver.update("g", 1, [before])
    assert _codes(resolver) == [(code, old)]
    resolver.update("g", 2, [after])
    entry, = resolver.list_active_entries()
    assert (entry.entity_kind, entry.owner_player_id, entry.short_code, entry.entity_id) == (kind, owner, code, current)
    assert ShortCodeEntryDTO.model_validate_json(entry.model_dump_json()) == entry
    assert type(parse_entity_raw_id(entry)) is int
    assert parse_entity_raw_id(entry) == raw
    for ref in (code, code.lower(), current, old, f"{owner}:{raw}", raw):
        assert resolver.resolve_entity(ref) == entry
        for expected in ("UNIT", "CITY", "PLAYER", "ANY"):
            wanted = entry if expected in (category, "ANY") else None
            assert resolver.resolve_entity(ref, expected) == wanted, (ref, expected)


@pytest.mark.parametrize("kind,owner,prefix", [(Kind.OUR_UNIT, 0, "U1"), (Kind.ENEMY_UNIT, 63, "E1")])
def test_unit_type_strips_only_single_leading_unit_prefix(kind: Kind, owner: int, prefix: str) -> None:
    """重复前导 UNIT_ 仅剥离最外层一个前缀，常规编码与升级演化均保留内层 UNIT_。"""
    resolver = StickyShortCodeResolver()
    key = EntityKey(kind, owner, 7)
    resolver.update("g", 1, [EntityObservation(key, unit_type="UNIT_UNIT_ARCHER")])
    first, = resolver.list_active_entries()
    assert (first.short_code, first.entity_id) == (prefix, f"{owner}:7:UNIT_ARCHER")
    assert parse_entity_raw_id(first) == 7
    resolver.update("g", 2, [EntityObservation(key, unit_type="UNIT_UNIT_CROSSBOWMAN")])
    upgraded, = resolver.list_active_entries()
    assert (upgraded.short_code, upgraded.entity_id) == (prefix, f"{owner}:7:UNIT_ARCHER->UNIT_CROSSBOWMAN")
    assert resolver.resolve_entity(f"{owner}:7:UNIT_ARCHER", "UNIT") == upgraded
    resolver.update("g", 3, [EntityObservation(key, unit_type="UNIT_UNIT_CROSSBOWMAN")])
    converged, = resolver.list_active_entries()
    assert (converged.short_code, converged.entity_id) == (prefix, f"{owner}:7:UNIT_CROSSBOWMAN")
    assert resolver.resolve_entity(f"{owner}:7:UNIT_ARCHER->UNIT_CROSSBOWMAN", "UNIT") == converged


def test_mixed_sort_and_city_state_exclusion() -> None:
    """验证各前缀按归属和整数编号分配，城邦当批及历史身份均排除敌城重复占号。"""
    shadow = EntityObservation(EntityKey(Kind.ENEMY_CITY, 41, 1))
    batch = [
        EntityObservation(EntityKey(Kind.CITY_STATE, 47, 47)), _unit(5, owner=63),
        EntityObservation(EntityKey(Kind.OUR_CITY, 0, 12)), _unit(11),
        EntityObservation(EntityKey(Kind.ENEMY_CITY, 7, 2)), shadow, _unit(2, "UNIT_COMPOSITE_BOWMAN"),
        EntityObservation(EntityKey(Kind.CITY_STATE, 41, 41)), _unit(12, owner=3),
        EntityObservation(EntityKey(Kind.ENEMY_CITY, 3, 11)), EntityObservation(EntityKey(Kind.OUR_CITY, 0, 2)),
    ]
    expected = [
        ("U1", "0:2:COMPOSITE_BOWMAN"), ("U2", "0:11:ARCHER"),
        ("E1", "3:12:ARCHER"), ("E2", "63:5:ARCHER"),
        ("C1", "0:2(?)"), ("C2", "0:12(?)"), ("X1", "3:11(?)"), ("X2", "7:2(?)"),
        ("S1", "UNK:41(?)"), ("S2", "UNK:47(?)"),
    ]
    for observations in (batch, batch[::-1]):
        resolver = StickyShortCodeResolver()
        resolver.update("g", 1, observations)
        assert _codes(resolver) == expected
        resolver.update("g", 2, [shadow, EntityObservation(EntityKey(Kind.ENEMY_CITY, 9, 8))])
        assert _codes(resolver) == [("X3", "9:8(?)")]
        assert resolver.resolve_entity("41:1") is None


@pytest.mark.parametrize(
    "trait,abbreviation",
    [
        (spelling, code)
        for index, (name, code) in enumerate([
            ("CULTURED", "CUL"), ("MILITARISTIC", "MIL"), ("MARITIME", "MAR"),
            ("MERCANTILE", "MER"), ("RELIGIOUS", "REL"),
        ])
        for spelling in (f"MINOR_CIV_TRAIT_{name}", name, f"TRAIT_{index}")
    ] + [(unknown, "UNK") for unknown in ("UNKNOWN", None, "OTHER", "TRAIT_-1")],
)
def test_city_state_trait(trait: str | None, abbreviation: str) -> None:
    """覆盖城邦全名、短名、枚举编号与缺省回退。"""
    fields = {} if trait is None else {"city_state_trait": trait}
    resolver = StickyShortCodeResolver()
    resolver.update("g", 1, [EntityObservation(EntityKey(Kind.CITY_STATE, 41, 41), **fields)])
    assert _codes(resolver) == [("S1", f"{abbreviation}:41(?)")]
    assert parse_entity_raw_id(resolver.list_active_entries()[0]) == 41


@pytest.mark.parametrize(
    "key,prefix",
    [(EntityKey(Kind.OUR_CITY, 0, 2), "0:2"), (EntityKey(Kind.ENEMY_CITY, 7, 5), "7:5"),
     (EntityKey(Kind.CITY_STATE, 40, 40), "UNK:40")],
)
@pytest.mark.parametrize(
    "population,measured,visibility,text",
    [(8, True, "VISIBLE", "8"), (0, True, "VISIBLE", "0"), (0, False, "VISIBLE", "?"),
     (None, False, "REVEALED_FOG", "?"), (9, False, "REVEALED_FOG", "?")],
)
def test_population_evidence(key: EntityKey, prefix: str, population: int | None,
                             measured: bool, visibility: str, text: str) -> None:
    """仅实测人口可参与编码，允许实测为零并拒绝缺值的实测标记。"""
    observation = EntityObservation(key, population=population, population_measured=measured, visibility=visibility)
    resolver = StickyShortCodeResolver()
    resolver.update("g", 0, [observation])
    entry, = resolver.list_active_entries()
    assert entry.entity_id == f"{prefix}({text})"
    assert parse_entity_raw_id(entry) == key.raw_id
    with pytest.raises(ValueError, match="population"):
        EntityObservation(key, population_measured=True)


def test_ambiguous_and_invalid_references() -> None:
    """同号先按类别消歧，跨归属仍歧义时拒绝猜测，布尔也不能冒充零或一。"""
    resolver = StickyShortCodeResolver()
    resolver.update("g", 1, [
        _unit(0), _unit(1), _unit(5), _unit(5, owner=63), _unit(8),
        EntityObservation(EntityKey(Kind.OUR_CITY, 0, 8)),
    ])
    assert resolver.resolve_entity(5) is resolver.resolve_entity(5, "UNIT") is None
    assert resolver.resolve_entity("63:5").short_code == "E1"
    for ref in (8, "0:8"):
        assert resolver.resolve_entity(ref) is None
        assert resolver.resolve_entity(ref, "UNIT").short_code == "U4"
        assert resolver.resolve_entity(ref, "CITY").short_code == "C1"
    for invalid in (True, False, None, [], {}, -1, 1.0, "", "  "):
        assert resolver.resolve_entity(invalid) is None
    for invalid in (True, None, [], {}, "unit", "OTHER"):
        assert resolver.resolve_entity("U1", invalid) is None



def test_turn_context_json_round_trip() -> None:
    """通过完整回合同步契约往返五类短码，确保图像引用和视口也无损。"""
    entries = [
        ShortCodeEntryDTO(short_code=code, entity_kind=kind, owner_player_id=owner,
                          entity_id=current, display_name="城与军", x=1, y=7)
        for kind, owner, _, code, _, current, _ in ENTITIES
    ]
    image = ImageRefDTO(image_ref_id="view-17", game_id="g", turn_number=17,
                        viewport={"is_full_overview": True, "width_px": 900})
    context = TurnSyncContextDTO(game_id="g", turn_number=17, turn_seq=3,
                                 overview_image_ref=image, short_codes=entries)
    restored = TurnSyncContextDTO.model_validate_json(context.model_dump_json())
    assert restored == context
    assert restored.overview_image_ref == ImageRefDTO.model_validate_json(image.model_dump_json())
    assert [parse_entity_raw_id(entry) for entry in restored.short_codes] == [101, 501, 21, 22, 41]


# 跨回合观察、升级与战争迷雾。


def test_permanent_codes_across_rescans_and_games() -> None:
    """旧单位离场后较小的新 ID 仍从尾部取号，退雾重现恢复原号，换局清空历史。"""
    resolver = StickyShortCodeResolver()
    dead, survivor, enemy = _unit(4), _unit(9), _unit(501, owner=63)
    resolver.update("g", 1, [enemy, survivor, dead])
    initial = [("U1", "0:4:ARCHER"), ("U2", "0:9:ARCHER"), ("E1", "63:501:ARCHER")]
    assert _codes(resolver) == initial
    resolver.update("g", 1, [dead, survivor, enemy, survivor])
    assert _codes(resolver) == initial
    resolver.update("g", 2, [survivor, _unit(1), replace(enemy, visibility="REVEALED_FOG"), _unit(2, owner=63)])
    assert _codes(resolver) == [initial[1], ("U3", "0:1:ARCHER"), ("E2", "63:2:ARCHER")]
    for ref in ("U1", 4, "E1", 501, "63:501", "63:501:ARCHER"):
        assert resolver.resolve_entity(ref) is None
    resolver.update("g", 3, [enemy, _unit(3), survivor, _unit(7, owner=63)])
    assert _codes(resolver) == [initial[1], ("U4", "0:3:ARCHER"), initial[2], ("E3", "63:7:ARCHER")]
    resolver.update("other", 0, [survivor, _unit(7, owner=63)])
    assert (resolver.current_game_id, resolver.current_turn) == ("other", 0)
    assert _codes(resolver) == [("U1", "0:9:ARCHER"), ("E1", "63:7:ARCHER")]
    for ref in ("U2", "E3", 4, 501, "0:4:ARCHER", "63:501"):
        assert resolver.resolve_entity(ref) is None


def test_mock_upgrade_rescan_and_convergence() -> None:
    """同 ID 自动升级只在本回合展示箭头，收敛后两种历史语义仍有效。"""
    resolver = StickyShortCodeResolver()
    upgraded = _unit(9, "UNIT_COMPOSITE_BOWMAN")
    resolver.update("g", 1, [_unit(9)])
    for observation in (upgraded, replace(upgraded, x=7)):
        resolver.update("g", 2, [observation])
        assert _codes(resolver) == [("U1", "0:9:ARCHER->COMPOSITE_BOWMAN")]
    resolver.update("g", 3, [upgraded])
    assert _codes(resolver) == [("U1", "0:9:COMPOSITE_BOWMAN")]
    for ref in ("0:9:ARCHER", "0:9:ARCHER->COMPOSITE_BOWMAN"):
        assert resolver.resolve_entity(ref) == resolver.resolve_entity("U1")


def _binding(old: EntityObservation, new: EntityObservation, turn: int = 2) -> UpgradeBinding:
    """从两次显式观察构造回执，固定继承号以校验升级链。"""
    return UpgradeBinding("g", turn, old.key, new.key, old.unit_type, new.unit_type, "U1")


def test_live_chain_rejects_stale_observations_atomically() -> None:
    """两次换号折叠为首尾箭头，旧兵种不能覆盖目标或凭旧键维持活跃。"""
    resolver = StickyShortCodeResolver()
    old, middle, final = _unit(11), _unit(21, "COMPOSITE_BOWMAN"), _unit(31, "CROSSBOWMAN")
    resolver.update("g", 2, [old])
    resolver.record_unit_upgrade(_binding(old, middle))
    assert _codes(resolver) == [("U1", "0:21:ARCHER->COMPOSITE_BOWMAN")]
    resolver.record_unit_upgrade(_binding(middle, final))
    expected = [("U1", "0:31:ARCHER->CROSSBOWMAN")]
    assert _codes(resolver) == expected
    resolver.update("g", 2, [final])
    assert _codes(resolver) == expected
    for stale in (old, middle):
        # 让新实体排在冲突项之前，验证失败批次连已经分配的号也一并回滚。
        with pytest.raises(ValueError, match="已淘汰"):
            resolver.update("g", 2, [_unit(1), replace(final, unit_type=stale.unit_type)])
        assert _codes(resolver) == expected
        assert resolver.resolve_entity(1) is None
        with pytest.raises(ValueError, match="矛盾"):
            resolver.update("g", 2, [stale, final])
        assert _codes(resolver) == expected
    with pytest.raises(ValueError, match="矛盾"):
        resolver.update("g", 2, [old, middle])
    assert _codes(resolver) == expected
    for stale in (old, middle):
        resolver.update("g", 2, [stale])
        assert resolver.list_active_entries() == []
    resolver.update("g", 3, [_unit(2), final])
    assert _codes(resolver) == [("U1", "0:31:CROSSBOWMAN"), ("U2", "0:2:ARCHER")]
    for ref in (11, 21, 31, "0:11", "0:21", "0:11:ARCHER", "0:21:COMPOSITE_BOWMAN",
                "0:21:ARCHER->COMPOSITE_BOWMAN", "0:31:ARCHER->CROSSBOWMAN"):
        assert resolver.resolve_entity(ref, "UNIT") == resolver.resolve_entity("U1")
    resolver.update("g", 4, [replace(final, visibility="REVEALED_FOG")])
    for ref in (11, 21, 31, "U1", "0:11:ARCHER", "0:21:COMPOSITE_BOWMAN", "0:31:CROSSBOWMAN"):
        assert resolver.resolve_entity(ref) is None
    assert "当前无活跃实体" in resolver.format_index_markdown()


def test_future_binding_and_unbound_replacement() -> None:
    """未来绑定不提前暴露新单位，同地出现但未绑定的单位必须另取新号。"""
    resolver = StickyShortCodeResolver()
    old, new = _unit(11), _unit(12, "SWORDSMAN")
    resolver.update("g", 1, [old])
    resolver.record_unit_upgrade(_binding(old, new, 3))
    assert _codes(resolver) == [("U1", "0:11:ARCHER")]
    resolver.update("g", 2, [old, new])
    assert _codes(resolver) == [("U1", "0:11:ARCHER")]
    for ref in (12, "0:12", "0:12:SWORDSMAN", "0:12:ARCHER->SWORDSMAN"):
        assert resolver.resolve_entity(ref) is None
    assert "SWORDSMAN" not in resolver.format_index_markdown()
    resolver.update("g", 3, [new])
    assert _codes(resolver) == [("U1", "0:12:ARCHER->SWORDSMAN")]
    resolver.update("g", 4, [new])
    assert _codes(resolver) == [("U1", "0:12:SWORDSMAN")]
    resolver.update("g", 5, [_unit(13, "LONGSWORDSMAN")])
    assert _codes(resolver) == [("U2", "0:13:LONGSWORDSMAN")]
    assert resolver.resolve_entity(11) is resolver.resolve_entity(12) is None


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"game_id": "other"}, "game_id"), ({"turn_number": 1}, "早于"),
        ({"new_key": EntityKey(Kind.OUR_UNIT, 2, 8)}, "跨归属"),
        ({"new_key": EntityKey(Kind.ENEMY_UNIT, 0, 8)}, "跨类别"),
        ({"old_key": EntityKey(Kind.OUR_CITY, 0, 9)}, "单位类别"),
        ({"new_key": EntityKey(Kind.CITY_STATE, 41, 41)}, "单位类别"),
        ({"new_key": _unit(9).key}, "不同"), ({"new_key": _unit(10).key}, "永久占用"),
        ({"old_key": _unit(88).key}, "未重定向"), ({"inherited_short_code": "U2"}, "不一致"),
    ],
)
def test_invalid_binding_keeps_public_state(change: dict[str, Any], reason: str) -> None:
    """分别触发回执构造与提交校验，随后用正确回执验证原键仍可继承。"""
    resolver = StickyShortCodeResolver()
    old, new = _unit(9), _unit(11, "SWORDSMAN")
    resolver.update("g", 2, [old, _unit(10)])
    before = resolver.list_active_entries()
    valid = _binding(old, new)
    with pytest.raises(ValueError, match=reason):
        resolver.record_unit_upgrade(replace(valid, **change))
    assert resolver.list_active_entries() == before
    assert (resolver.current_game_id, resolver.current_turn) == ("g", 2)
    assert resolver.resolve_entity(11) is None
    resolver.record_unit_upgrade(valid)
    with pytest.raises(ValueError, match="未重定向"):
        resolver.record_unit_upgrade(_binding(old, _unit(12)))
    assert resolver.resolve_entity(12) is None
    assert _codes(resolver) == [("U1", "0:11:ARCHER->SWORDSMAN"), ("U2", "0:10:ARCHER")]


def test_invalid_updates_preserve_previous_commit() -> None:
    """回合倒退与矛盾观察不能修改已发布的回合、别名和计数器。"""
    resolver = StickyShortCodeResolver()
    old = _unit(9)
    resolver.update("g", 4, [old])
    with pytest.raises(ValueError, match="回退"):
        resolver.update("g", 3, [_unit(5)])
    with pytest.raises(ValueError, match="矛盾"):
        resolver.update("g", 5, [_unit(5), old, replace(old, hp=80)])
    assert resolver.current_turn == 4
    assert _codes(resolver) == [("U1", "0:9:ARCHER")]
    assert resolver.resolve_entity(5) is None
    resolver.update("g", 4, [old, _unit(8)])
    assert _codes(resolver) == [("U1", "0:9:ARCHER"), ("U2", "0:8:ARCHER")]


@pytest.mark.parametrize("owner,code", [(0, "U1"), (63, "E1")])
def test_hidden_units_never_resolve(owner: int, code: str) -> None:
    """初遇迷雾不占号，曾可见的单位退雾后当前和历史别名均不再暴露。"""
    resolver = StickyShortCodeResolver()
    fog = _unit(1, owner=owner, visibility="REVEALED_FOG", display_name="迷雾哨兵")
    visible = _unit(2, owner=owner, display_name="旧名哨兵")
    with pytest.raises(ValueError, match="visibility"):
        replace(fog, visibility="UNEXPLORED")
    resolver.update("g", 1, [fog, visible])
    assert _codes(resolver) == [(code, f"{owner}:2:ARCHER")]
    assert resolver.resolve_entity(1) is None
    upgraded = replace(visible, unit_type="SCOUT")
    resolver.update("g", 2, [upgraded])
    resolver.update("g", 2, [fog, replace(upgraded, visibility="REVEALED_FOG")])
    assert resolver.list_active_entries() == []
    for ref in (1, 2, code, f"{owner}:2", f"{owner}:2:ARCHER", f"{owner}:2:SCOUT", f"{owner}:2:ARCHER->SCOUT"):
        assert resolver.resolve_entity(ref) is None
    index = resolver.format_index_markdown()
    assert "当前无活跃实体" in index
    assert not any(token in index for token in (code, "哨兵", "SCOUT", "ARCHER", "3,5"))


def test_markdown_cell_escaping() -> None:
    """半角竖线需要反斜杠，全角竖线保持普通文本，换行不得拆出新表格行。"""
    resolver = StickyShortCodeResolver()
    resolver.update("g", 1, [_unit(1, display_name="甲|乙｜丙\r\n丁\\<城>&")])
    lines = resolver.format_index_markdown().splitlines()
    assert len(lines) == 3
    assert lines[2] == r"| U1 | OUR_UNIT | 0:1:ARCHER | 甲\|乙｜丙\r\n丁\\&lt;城&gt;&amp; | 3,5 |"



# 摘要预算、脱敏和存活事实。


def _summary(raw: int, kind: str = "ARCHER", hp: int = 67) -> UnitSummaryDTO:
    """提供与注册表坐标不同的单位事实，防止快照误用旧观察。"""
    return UnitSummaryDTO(unit_id=raw, name="本方", unit_type=kind, x=7, y=9, hp=hp,
                          max_hp=110, moves_left=1, max_moves=2, can_act=True)


def _overview(**fields: Any) -> TurnOverviewDTO:
    """只填必需字段，保留缺省集合和未报告数据的区别。"""
    return TurnOverviewDTO(turn_number=5, player_civ="测试文明", **fields)


def _digest(overview: TurnOverviewDTO, intel: EmpireIntelDTO | None = None, **options: Any) -> str:
    """使用统一元数据调用真实摘要入口，使各用例只改变被测字段。"""
    metadata = GameMetadataDTO(game_speed="标准", handicap="普通", current_era="古代", current_turn=5)
    return build_scalar_digest(overview, intel or EmpireIntelDTO(), metadata, **options)


@pytest.mark.parametrize("field", [
    "max_total_chars", "max_cities", "max_units", "max_city_states", "max_notifications", "max_item_text_chars",
])
@pytest.mark.parametrize("bad", [-1, True, 1.5, "1"])
def test_budget_validation(field: str, bad: Any) -> None:
    """所有预算字段都拒绝负数、布尔以及可转换但非整数的值。"""
    with pytest.raises(OrchestratorConfigError, match=field):
        DigestLimits(**{field: bad})


def test_total_budget_including_marker() -> None:
    """逐字符核对截断边界，短预算不输出残缺标记，恰好容纳正文时保留全文。"""
    overview = _overview()
    full = _digest(overview, limits=DigestLimits(max_total_chars=10000))
    marker = "…（摘要已截断）"
    assert len(full) > 100 and marker not in full
    for budget, expected in (
        (0, ""), (len(marker) - 1, full[:len(marker) - 1]), (len(marker), marker),
        (100, full[:100 - len(marker)] + marker), (len(full), full), (len(full) + 1, full),
    ):
        assert _digest(overview, limits=DigestLimits(max_total_chars=budget)) == expected


def _populated_digest(limits: DigestLimits, reverse: bool, hidden: str) -> str:
    """在四个分组中构造主键相同的观察，使次级排序和脱敏顺序可观测。"""
    step = -1 if reverse else 1
    cities = [
        CitySummaryDTO(city_id=3, name=name, x=1, y=2, pop=4, hp=100, current_production="粮仓")
        for name in ("B城", "A城")
    ]
    units = [_summary(8, "SCOUT"), _summary(8, "ARCHER"), _summary(8, "ARCHER", 10)]
    states = [
        CityStateInfoDTO(player_id=40, team_id=9, name="城邦甲", ally_player_id=3,
                         ally_name=ally, ally_is_unmet=unmet)
        for ally, unmet in [(hidden, True), ("M盟友", False)]
    ]
    notes = [
        NotificationItemDTO(slot_index=slot, notif_index=index, type_name=kind, summary=summary, message=msg)
        for slot, index, kind, summary, msg in [
            (2, 0, "A", "A", "A"), (1, 2, "B", "A", "A"), (1, 1, "Z", "A", "A"),
            (1, 1, "Y", "Z", "A"), (1, 1, "Y", "A", "B"), (1, 1, "Y", "A", "A"),
        ]
    ]
    return _digest(
        _overview(our_cities=cities[::step], our_units=units[::step]),
        city_states=CityStatesOverviewDTO(city_states=states[::step], met_city_state_count=len(states)),
        notifications=NotificationsDTO(notifications=notes[::step], count=len(notes)), limits=limits,
    )


SECTIONS = {
    "我方城市": ["城市 3 A城 人口4 生产粮仓 (1,2)", "城市 3 B城 人口4 生产粮仓 (1,2)"],
    "我方单位": [
        "单位 8 ARCHER HP10/110 (7,9) 可行动True", "单位 8 ARCHER HP67/110 (7,9) 可行动True",
        "单位 8 SCOUT HP67/110 (7,9) 可行动True",
    ],
    "城邦": ["城邦 40 城邦甲 影响力0 盟友M盟友", "城邦 40 城邦甲 影响力0 盟友未遇文明"],
    "通知": ["通知 Y A A", "通知 Y A B", "通知 Y Z A", "通知 Z A A", "通知 B A A", "通知 A A A"],
}


def test_digest_secondary_order_and_unmet_ally() -> None:
    """未遇真名跨过已知盟友的排序位置时，正文与行序仍须逐字一致。"""
    baseline = _populated_digest(DigestLimits(), False, "A未遇哨兵")
    assert "哨兵" not in baseline
    for reverse in (True, False):
        for name in ("A未遇哨兵", "Z未遇哨兵"):
            assert _populated_digest(DigestLimits(), reverse, name) == baseline
    lines = baseline.splitlines()
    expected = [line for title, rows in SECTIONS.items() for line in [title + "：", *rows]]
    assert lines[lines.index("我方城市："):-1] == expected


@pytest.mark.parametrize("limit", [0, 1])
@pytest.mark.parametrize("section,field", [
    ("我方城市", "max_cities"), ("我方单位", "max_units"), ("城邦", "max_city_states"), ("通知", "max_notifications"),
])
def test_independent_section_limits(section: str, field: str, limit: int) -> None:
    """逐组收紧预算，精确检查省略条数和其余分组不受影响。"""
    lines = _populated_digest(DigestLimits(**{field: limit}), True, "A未遇哨兵").splitlines()
    expected = []
    for title, rows in SECTIONS.items():
        expected.append(title + "：")
        if title == section:
            expected.extend(rows[:limit])
            expected.append(f"...（其余 {len(rows) - limit} 项已省略）")
        else:
            expected.extend(rows)
    assert lines[lines.index("我方城市："):-1] == expected


@pytest.mark.parametrize("limit,clean", [(0, ""), (3, "甲 乙"), (120, "甲 乙 丙 丁")])
def test_external_text_cleaning(limit: int, clean: str) -> None:
    """先清洗换行、两种管道符、控制及格式字符，再按单字段字符预算截断。"""
    dirty = "甲\r\n|\t乙｜丙\x00\u200b丁"
    note = NotificationItemDTO(slot_index=0, notif_index=0, type_name=dirty, summary=dirty, message=dirty)
    state = CityStateInfoDTO(player_id=41, team_id=1, name=dirty, ally_name=" UNMET ", ally_player_id=5)
    text = _digest(_overview(), limits=DigestLimits(max_item_text_chars=limit),
                   notifications=NotificationsDTO(notifications=[note]), city_states=CityStatesOverviewDTO(city_states=[state]))
    assert f"通知 {clean} {clean} {clean}" in text.splitlines()
    assert f"城邦 41 {clean} 影响力0 盟友未遇文明" in text.splitlines()
    assert not any(token in text for token in ("\r", "\t", "|", "\x00", "\u200b", "UNMET"))


def test_missing_zero_empty_and_degraded() -> None:
    """实测零覆盖旧值，缺失时仅回退白名单有限数值，增强缺失不能写成无事件。"""
    overview = _overview(yields={
        "gold": 99, "gold_per_turn": 0, "science_per_turn": 3.5, "culture_per_turn": False,
        "faith_total": float("inf"), "happiness": float("nan"),
        "payload": "data:image/png;base64,iVBORw0KGgo", "legend": "固定图例",
    })
    intel = EmpireIntelDTO(economy=EconomyDTO(gold=0, strategic_resources={}))
    degraded = _digest(overview, intel, notifications=None, city_states=None)
    assert {
        "地图 未知", "gold：0", "gold_per_turn：0", "science_per_turn：3.5", "culture_per_turn：未知",
        "faith_total：未知", "faith_per_turn：未知", "happiness：未知", "strategic_resources：无",
        "luxury_resources：未知", "我方城市：无（0）", "我方单位：无（0）",
        "城邦：未获取（增强降级）", "通知：未获取（增强降级）",
    } <= set(degraded.splitlines())
    assert not any(token in degraded.lower() for token in ("无通知", "无已遇城邦", "png", "base64", "ivbor", "图例"))
    empty = _digest(_overview(), city_states=CityStatesOverviewDTO(), notifications=NotificationsDTO())
    assert {"gold：未知", "城邦：无已遇城邦（0）", "通知：无通知（0）"} <= set(empty.splitlines())
    assert "增强降级" not in empty


def test_survival_uses_current_friendly_facts_only() -> None:
    """精确核对存活字段，排除历史占号、同号敌军与缺码误匹配，并去重一致记录。"""
    resolver = StickyShortCodeResolver()
    resolver.update("g", 4, [_unit(1), _unit(6)])
    resolver.update("g", 5, [_unit(6), _unit(6, owner=63), _unit(2, owner=63), _unit(9)])
    assert resolver.resolve_entity(6, "UNIT") is None
    unit = _summary(6)
    overview = _overview(our_units=[unit, _summary(2, "SCOUT", 0), unit])
    rows = build_unit_survival_snapshot(overview, resolver)
    assert [row.model_dump() for row in rows] == [
        dict(unit_id=2, short_code="", unit_type="SCOUT", hp=0, max_hp=110, x=7, y=9, alive=False),
        dict(unit_id=6, short_code="U2", unit_type="ARCHER", hp=67, max_hp=110, x=7, y=9, alive=True),
    ]
    assert build_unit_survival_snapshot(_overview(), resolver) == []
    with pytest.raises(ValueError, match="unit_id 6"):
        build_unit_survival_snapshot(_overview(our_units=[unit, _summary(6, hp=66)]), resolver)


def test_survival_does_not_assign_successor_code_to_old_id() -> None:
    """历史别名可以查询继承者，但快照不能把继承者短码写给原 ID。"""
    resolver = StickyShortCodeResolver()
    resolver.update("g", 5, [_unit(1)])
    resolver.record_unit_upgrade(_binding(_unit(1), _unit(2, "SCOUT"), 5))
    rows = build_unit_survival_snapshot(_overview(our_units=[_summary(1), _summary(2, "SCOUT")]), resolver)
    assert [(row.unit_id, row.short_code) for row in rows] == [(1, ""), (2, "U1")]



# 包导出和零急切加载。名单独立于生产代码，避免缺项被同步遗漏。


LAYER_ZERO = {
    "config": ("GameAdapterTransportConfig", "McpTransportModeLiteral", "StdioTransportConfig",
               "StreamableHttpTransportConfig"),
    "protocol": ("McpOutcomeKind", "McpToolCallOutcome", "build_adapter_fault_error",
                 "build_remediation_hint", "unpack_mcp_tool_result"),
    "mcp_session": ("McpSessionManager", "McpSessionStateEnum"),
}
LAYER_ONE = {
    "short_codes": ("EntityKey", "EntityObservation", "UpgradeBinding", "StickyShortCodeResolver",
                    "parse_entity_raw_id"),
    "digest": ("DigestLimits", "build_scalar_digest", "build_unit_survival_snapshot"),
    "hex_geometry": ("MapGeometry", "ViewportTransform", "normalize_coord", "hex_distance",
                     "build_viewport", "hex_center", "hex_vertices", "river_edge_segment", "split_wrap_rect"),
    "map_legend": ("VISUAL_SPEC_VERSION", "VisualSpec", "BadgeStyle", "BadgeShapeEnum", "RenderedViewMetadata",
                   "get_visual_spec", "build_static_legend_prompt", "build_dynamic_view_description"),
    "map_renderer": ("TacticalOverlayInput", "RenderedMap", "render_map"),
    "perception": ("TurnPerceptionCache", "LocalMapResult", "PerceptionServiceConfig", "PerceptionService"),
}
CORE_PACKAGES = ("civ5_agent_console", "civ5_agent_console.orchestrator", "civ5_agent_console.orchestrator.ports")


def test_public_export_contract() -> None:
    """保持星号导入名单不变，并验证显式导入、目录、缓存和定义对象完全一致。"""
    eager = [item for group in LAYER_ZERO.values() for item in group]
    lazy = tuple(item for group in LAYER_ONE.values() for item in group)
    assert game_adapter.__all__ == eager
    assert game_adapter.LAYER_1_PUBLIC_EXPORTS == lazy
    assert len(set(eager)) == 11 and len(set(lazy)) == 32
    assert set(eager).isdisjoint(lazy)
    assert dir(game_adapter) == sorted([*eager, *lazy])
    for module, names in (LAYER_ZERO | LAYER_ONE).items():
        for name in names:
            imported = {}
            # 只使用本文件中固定的模块名和公开名，逐个走真实 from 导入语义。
            exec(f"from civ5_agent_console.orchestrator.game_adapter import {name}", imported)
            source = importlib.import_module(f"{game_adapter.__name__}.{module}")
            assert imported[name] is getattr(game_adapter, name) is getattr(source, name)
            assert vars(game_adapter)[name] is imported[name]
    with pytest.raises(AttributeError, match="MissingExport"):
        getattr(game_adapter, "MissingExport")


@pytest.fixture(scope="module")
def runner() -> ModuleType:
    """按文件位置加载被测运行器，避免给全局模块搜索路径添加 tests 目录。"""
    path = Path(__file__).resolve().parents[2] / "run_m4pkg1_tests.py"
    spec = importlib.util.spec_from_file_location("short_codes_audit_runner", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _checked_probe(
    runner: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, module: str,
    banned: tuple[str, ...], *, optimize: bool = False,
) -> tuple[bool, str]:
    """由实际执行导入探针的唯一子解释器记录优化级别。"""
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    real_run = runner.subprocess.run
    marker = tmp_path / "probe-optimize.txt"

    def run_probe(cmd: list[str], **kwargs: Any) -> Any:
        """检查实际下发的源码，并在泄漏检查可能提前退出前记录优化级别。"""
        assert cmd[-2] == "-c" and kwargs["env"] is not None
        probe_source = cmd[-1]
        tree = ast.parse(probe_source)
        assert not any(isinstance(node, ast.Assert) for node in ast.walk(tree))
        wrapped_source = (
            "import sys\n"
            f"with open({str(marker)!r}, 'w', encoding='utf-8') as _f:\n"
            "    _f.write(str(sys.flags.optimize))\n"
            + probe_source
        )
        wrapped_cmd = [*cmd[:-1], wrapped_source]
        return real_run(wrapped_cmd, **kwargs)

    recorded = Mock(side_effect=run_probe)
    monkeypatch.setattr(runner.subprocess, "run", recorded)
    result = runner._run_clean_subprocess_probe(module, banned, optimize=optimize)
    recorded.assert_called_once()
    assert marker.read_text(encoding="utf-8") == str(int(optimize))
    return result


@pytest.mark.parametrize("module", CORE_PACKAGES)
@pytest.mark.parametrize("optimize", [False, True])
def test_core_clean_import(
    runner: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, module: str, optimize: bool,
) -> None:
    """在六个独立解释器中验证核心包无重依赖，且探针不依赖可移除的断言。"""
    assert runner.CORE_EAGER_PROBE_MODULES == CORE_PACKAGES
    banned = runner.CORE_EAGER_BANNED_MODULES
    assert {"PIL", "mcp", "httpx2", "langgraph", "llm_gateway", "civ5_agent_console.llm_gateway"} <= set(banned)
    ok, detail = _checked_probe(runner, monkeypatch, tmp_path, module, banned, optimize=optimize)
    assert ok, detail


@pytest.mark.parametrize("optimize", [False, True])
def test_probe_reports_intentional_leak(
    runner: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, optimize: bool,
) -> None:
    """故意禁用已导入的模块，要求两种解释器模式均精确报告泄漏。"""
    ok, detail = _checked_probe(runner, monkeypatch, tmp_path, "json", ("json",), optimize=optimize)
    assert not ok
    assert "LEAKED=json," in detail and "json.decoder" in detail


def test_adapter_clean_import(runner: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """仅导入包入口，独立验证渲染库不随包加载。"""
    ok, detail = _checked_probe(
        runner, monkeypatch, tmp_path, game_adapter.__name__, (*runner.FORBIDDEN_IMPORT_PREFIXES, "PIL"),
    )
    assert ok, detail


# 运行器反例仅在 pytest 临时目录中构造，不执行虚拟包的任何源码。


@pytest.fixture
def audit(runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """用合法基线补全依赖模块，逐例核对真实审计分桶与诊断。"""
    monkeypatch.setattr(runner, "LAYER_2_MODULES", runner.LAYER_2_MODULES | {"upper.py"})
    package = tmp_path / "game_adapter"
    package.mkdir()

    def check(files: dict[str, str], expected: str | None = None) -> None:
        """给每个虚拟文件加中文模块说明，防止无关告警掩盖目标违规。"""
        sources = {"__init__.py": "", "config.py": "Low = 1", "short_codes.py": "High = 2", "upper.py": "Top = 3"}
        for name, body in (sources | files).items():
            (package / name).write_text('"""虚拟模块。"""\n' + body + "\n", encoding="utf-8")
        passed, failed, messages = runner._audit_game_adapter_ast(package, check_runner_docstring=False)
        assert passed + failed == len(runner.AUDIT_CHECKS)
        if expected is None:
            assert (failed, messages) == (0, [])
        else:
            assert failed == 1, messages
            assert any(expected in message for message in messages), messages

    return check


def test_valid_virtual_package(audit: Any) -> None:
    """合法向下依赖、渲染器导图像库及包入口惰性导出应全部放行。"""
    audit({
        "__init__.py": "from .config import Low\nfrom .short_codes import High",
        "map_renderer.py": "from PIL import Image\nfrom .short_codes import High",
        "digest.py": "from .config import Low",
        "upper.py": "from .digest import Low",
    })


@pytest.mark.parametrize(
    "files,expected",
    [
        ({"config.py": "import PIL as images"}, "Layer 0 禁止导入图像处理依赖 PIL"),
        ({"protocol.py": "from .short_codes import High"}, "Layer 0 禁止依赖上层模块 short_codes.py"),
        ({"mcp_session.py": "from . import upper"}, "Layer 0 禁止依赖上层模块 upper.py"),
        ({"digest.py": "from PIL import Image"}, "Layer 1 禁止导入图像处理依赖 PIL"),
        ({"map_renderer.py": "from .upper import Top"}, "Layer 1 禁止依赖 Layer 2 模块 upper.py"),
        ({"__init__.py": "from PIL import Image"}, "__init__.py 禁止导入 PIL"),
        ({"digest.py": "from .short_codes import High", "short_codes.py": "from .digest import D"},
         "包内导入图检测到环路"),
        ({"other.py": "VALUE = 1"}, "未在 LAYER_0/1/2"),
    ],
)
def test_layer_rules(audit: Any, files: dict[str, str], expected: str) -> None:
    """隔离验证分层、图像库例外、模块漏登记与包内环路。"""
    audit(files, expected)


@pytest.mark.parametrize("module", ["protocol.py", "digest.py", "upper.py"])
@pytest.mark.parametrize(
    "source,expected",
    [
        ("from ..foundation import Helper", "禁止导入 civ5_agent_console.orchestrator.foundation"),
        ("import importlib\nimportlib.import_module('math')", "importlib.import_module"),
        ("import importlib as loader\nloader.import_module('math')", "importlib.import_module"),
        ("from importlib import import_module as load\nload('math')", "importlib.import_module"),
        ("__import__('math')", "builtins.__import__"),
        ("from builtins import __import__ as load\nload('math')", "builtins.__import__"),
        ("load = __import__\nload('math')", "builtins.__import__"),
        ("print('x')", "builtins.print"),
        ("import sys as system\nout = system.stdout", "sys.stdout"),
        ("flag = '--oracle-snapshot'", "禁令字面量"),
        ("flag = '--oracle' + '_snapshot'", "禁令字面量"),
        ('def public():\n    """English only."""\n    pass', "公开符号 public 缺少中文 docstring"),
    ],
)
def test_common_redlines(audit: Any, module: str, source: str, expected: str) -> None:
    """逐层核验禁导、动态加载、输出、后台令牌与公开符号中文说明。"""
    audit({module: source}, expected)


@pytest.mark.parametrize(
    "source",
    [
        "from .short_codes import High",
        "from .short_codes import High as Public",
        "from .short_codes import High as H\nPublic = H",
        "from .short_codes import High as H\nPublic: object = H",
    ],
)
def test_direct_reexport_does_not_hide_upward_import(audit: Any, source: str) -> None:
    """直接和别名重导出不能让底层绕开单向依赖审计。"""
    symbol = "High" if source.endswith("import High") else "Public"
    audit({"__init__.py": source, "protocol.py": f"from . import {symbol} as use"},
          "Layer 0 禁止依赖上层模块 short_codes.py")


LAZY_BRANCHES = [
    'if name == "Public":', 'if "Public" == name:', 'if name is "Public":', 'if "Public" is name:',
    'if name in {"Other", "Public"}:', 'if name in ("Other", "Public"):', 'if name in ["Public"]:',
    'if name == "A" or ("B" == name or name == "Public"):',
    'match name:\n    case "Public":', 'match name:\n    case "Public" as captured:',
    'match name:\n    case ("Other" | "Public") as captured:',
]


def _lazy_source(branch: str, body: str, tail: str = "raise AttributeError(name)") -> str:
    """按 if 或 match 的实际缩进构造可解析但不会执行的 PEP 562 包入口。"""
    depth = 8 if branch.startswith("match") else 4
    source = branch + "\n" + indent(body, " " * depth) + "\n" + tail
    return 'def __getattr__(name):\n    """按名称提供对象。"""\n' + indent(source, "    ")


@pytest.mark.parametrize("branch", LAZY_BRANCHES)
def test_lazy_branch_forms(audit: Any, branch: str) -> None:
    """公开名与导入别名刻意不同，只有追踪条件或模式才能识别逆向依赖。"""
    source = _lazy_source(branch, "from .short_codes import High as value\nreturn value")
    audit({"__init__.py": source, "protocol.py": "from . import Public"},
          "Layer 0 禁止依赖上层模块 short_codes.py")


@pytest.mark.parametrize(
    "body,tail,symbol",
    [
        ("result = value\nreturn result", "raise AttributeError(name)", "Public"),
        ("result: object = value\nreturn result", "raise AttributeError(name)", "Public"),
        ("globals()[name] = value\nreturn value", "raise AttributeError(name)", "Public"),
        ('globals()["Cached"] = value\nreturn value', "raise AttributeError(name)", "Cached"),
        ("return globals().setdefault(name, value)", "raise AttributeError(name)", "Public"),
        ('return globals().setdefault("Cached", value)', "raise AttributeError(name)", "Cached"),
        ("result = value", "else:\n    raise AttributeError(name)\nglobals()[name] = result\nreturn result", "Public"),
    ],
)
def test_lazy_alias_cache_and_shared_return(audit: Any, body: str, tail: str, symbol: str) -> None:
    """别名、缓存键及分支外统一返回均不能掩盖 Layer 1 对 Layer 2 的依赖。"""
    source = _lazy_source('if name == "Public":', "from .upper import Top as value\n" + body, tail)
    audit({"__init__.py": source, "digest.py": f"from . import {symbol}"},
          "Layer 1 禁止依赖 Layer 2 模块 upper.py")


def test_lazy_lower_export_is_not_confused_with_upper(audit: Any) -> None:
    """两个分支共用局部变量时，合法的下层引用不能被上层分支污染。"""
    source = _lazy_source(
        'if name == "Public":', "from .config import Low as value",
        'elif name == "Other":\n    from .upper import Top as value\nelse:\n    raise AttributeError(name)\nreturn value',
    )
    audit({"__init__.py": source, "digest.py": "from . import Public"})


# 发现、退出码与短路均在本地替身上验证，禁止递归启动 pytest 或历史回归。


def test_runner_discovery(runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """按阶段优先发现，再按文件名字典序补充，跳过缺失项和同名目录。"""
    names = [
        "test_layer0_config_protocol.py", "test_layer0_session_unit.py", "test_layer0_integration.py",
        "test_layer1_short_codes_digest.py", "test_layer1_renderer_legend.py",
        "test_layer1_perception_unit.py", "test_layer1_integration.py",
    ]
    monkeypatch.setattr(runner, "GAME_ADAPTER_TESTS_DIR", tmp_path)
    for name in [*reversed(names), "test_z.py", "test_a.py", "helpers.py"]:
        (tmp_path / name).touch()
    (tmp_path / "test_directory.py").mkdir()
    assert [path.name for path in runner._discover_game_adapter_tests()] == names + ["test_a.py", "test_z.py"]


@pytest.mark.parametrize("status,expected", [(None, 1), (5, 1), (4, 4), (0, 0)])
def test_stage_two_return_codes(
    runner: ModuleType, monkeypatch: pytest.MonkeyPatch, status: int | None, expected: int,
) -> None:
    """空目录不启动子进程，零匹配统一失败，其他状态保留，严格参数原样传递。"""
    paths = [] if status is None else [Path(__file__)]
    monkeypatch.setattr(runner, "_discover_game_adapter_tests", Mock(return_value=paths))
    run = Mock(return_value=SimpleNamespace(returncode=status))
    monkeypatch.setattr(runner, "subprocess", SimpleNamespace(run=run))
    code, _ = runner._run_stage2_pytest("no_match", ["-q"], True)
    assert code == expected
    if status is None:
        run.assert_not_called()
    else:
        run.assert_called_once()
        assert run.call_args.args[0][1:] == ["-m", "pytest", __file__, "-v", "-W", "error", "-k", "no_match", "-q"]


@pytest.mark.parametrize(
    "failures,pytest_code,regression_code,expected",
    [(1, 0, 0, 1), (0, 4, 0, 2), (0, 1, 0, 1), (0, 0, 1, 1), (0, 2, 0, 2), (0, 0, 0, 0)],
)
def test_main_short_circuit(
    runner: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    failures: int,
    pytest_code: int,
    regression_code: int,
    expected: int,
) -> None:
    """即使显式启用回归，审计失败短路后两阶段，用法错误跳过回归，其余分支按阶段结果传播退出码。"""
    monkeypatch.setattr(runner, "_configure_stdio", Mock())
    monkeypatch.setattr(runner, "_in_target_venv", Mock(return_value=True))
    monkeypatch.setattr(runner, "subprocess", SimpleNamespace(run=Mock(side_effect=AssertionError("禁止递归启动"))))
    stage_one = Mock(return_value=(10, failures))
    stage_two = Mock(return_value=(pytest_code, 0.0))
    stage_three = Mock(return_value=(regression_code, 0.0))
    monkeypatch.setattr(runner, "_run_stage1_static_and_subprocess_audit", stage_one)
    monkeypatch.setattr(runner, "_run_stage2_pytest", stage_two)
    monkeypatch.setattr(runner, "_run_stage3_regression", stage_three)
    assert runner.main(["--with-regression", "--strict-all", "-k", "selected", "-q"]) == expected
    stage_one.assert_called_once_with()
    if failures:
        stage_two.assert_not_called()
    else:
        stage_two.assert_called_once_with("selected", ["-q"], True)
    if failures or pytest_code == 4:
        stage_three.assert_not_called()
    else:
        stage_three.assert_called_once_with()


class TestShortCodeContractIncremental:
    def test_ShortCode_namespaces_stay_sticky_across_kinds_and_reset_per_game(self) -> None:
        """组合核对五类实体的独立号段、同原始 ID 消歧、退场不复用及换局重置。"""
        resolver = StickyShortCodeResolver()
        first_turn = [
            _unit(10),
            _unit(10, owner=3),
            EntityObservation(EntityKey(Kind.OUR_CITY, 0, 10), population=0, population_measured=True),
            EntityObservation(EntityKey(Kind.ENEMY_CITY, 7, 10)),
            EntityObservation(EntityKey(Kind.CITY_STATE, 10, 10), city_state_trait="UNKNOWN"),
        ]
        resolver.update("game-a", 1, first_turn)

        initial = resolver.list_active_entries()
        assert _codes(resolver) == [
            ("U1", "0:10:ARCHER"), ("E1", "3:10:ARCHER"), ("C1", "0:10(0)"),
            ("X1", "7:10(?)"), ("S1", "UNK:10(?)"),
        ]
        assert [parse_entity_raw_id(entry) for entry in initial] == [10, 10, 10, 10, 10]
        assert resolver.resolve_entity(10) is None
        assert resolver.resolve_entity(10, "UNIT") is None
        assert resolver.resolve_entity(10, "CITY") is None
        assert resolver.resolve_entity(10, "PLAYER") == initial[-1]

        fresh_batch = [
            _unit(11),
            _unit(11, owner=3),
            EntityObservation(EntityKey(Kind.OUR_CITY, 0, 11), population=5, population_measured=True),
            EntityObservation(EntityKey(Kind.ENEMY_CITY, 8, 11)),
            EntityObservation(EntityKey(Kind.CITY_STATE, 11, 11), city_state_trait="NO_TRAIT"),
        ]
        # 已登记的城邦即使本回合未出现，也继续阻止同归属敌城占号。
        resolver.update("game-a", 2, [*fresh_batch, EntityObservation(EntityKey(Kind.ENEMY_CITY, 10, 11))])
        assert _codes(resolver) == [
            ("U2", "0:11:ARCHER"), ("E2", "3:11:ARCHER"), ("C2", "0:11(5)"),
            ("X2", "8:11(?)"), ("S2", "UNK:11(?)"),
        ]
        assert resolver.resolve_entity("U1") is None
        assert resolver.resolve_entity("S1") is None
        assert resolver.resolve_entity("10:11", "CITY") is None

        resolver.update("game-b", 0, fresh_batch)
        assert (resolver.current_game_id, resolver.current_turn) == ("game-b", 0)
        assert _codes(resolver) == [
            ("U1", "0:11:ARCHER"), ("E1", "3:11:ARCHER"), ("C1", "0:11(5)"),
            ("X1", "8:11(?)"), ("S1", "UNK:11(?)"),
        ]
        for stale_ref in ("U2", "E2", "C2", "X2", "S2", "0:10:ARCHER", "UNK:10(?)"):
            assert resolver.resolve_entity(stale_ref) is None

    def test_ShortCode_fog_blocks_all_live_aliases_and_keeps_old_snapshot_independent(self) -> None:
        """雾中单位的全部当前解析入口失效，且此前发布的 DTO 不被后续快照写入修改。"""
        resolver = StickyShortCodeResolver()
        visible = _unit(44, display_name="曾可见的侦察兵")
        resolver.update("game", 1, [visible])
        published, = resolver.list_active_entries()
        published_before = published.model_dump()
        assert parse_entity_raw_id(published) == 44

        resolver.update("game", 2, [replace(visible, visibility="REVEALED_FOG")])
        assert resolver.list_active_entries() == []
        for hidden_ref in (44, "0:44", "U1", "0:44:ARCHER"):
            assert resolver.resolve_entity(hidden_ref, "UNIT") is None
        assert parse_entity_raw_id(published) == 44
        assert published.model_dump() == published_before
        index = resolver.format_index_markdown()
        assert "当前无活跃实体" in index
        assert not any(value in index for value in ("U1", "侦察兵", "ARCHER", "3,5"))

    def test_ShortCode_legacy_integer_asset_rejection_preserves_input(self) -> None:
        """拒绝旧格式整数 entity_id 时保留调用方原始资产的字段、类型和值。"""
        legacy_asset = {
            "short_code": "U1",
            "entity_id": 44,
            "entity_kind": Kind.OUR_UNIT,
            "owner_player_id": 0,
        }
        before = legacy_asset.copy()

        with pytest.raises(ValidationError) as exc:
            ShortCodeEntryDTO.model_validate(legacy_asset)

        assert [error["loc"] for error in exc.value.errors()] == [("entity_id",)]
        assert legacy_asset == before
        assert type(legacy_asset["entity_id"]) is int


class TestRunnerWithRegressionMocked:
    """通过子进程替身核验 S4A-D3③ / S4A-AC-11 约定的回归编排。"""

    _SCRIPTS = (
        ("run_m2_tests.py", ()),
        ("run_m3_tests.py", ()),
        ("run_m4p1_tests.py", ()),
        ("run_m4p2_tests.py", ()),
        ("run_m4c0_tests.py", ("--strict-all",)),
        ("run_m4pkg4_tests.py", ("--strict-all",)),
    )

    @pytest.fixture
    def regression_run(self, runner: ModuleType, monkeypatch: pytest.MonkeyPatch) -> Mock:
        """拦截被测运行器的子进程调用，使所有回归结果只来自替身。"""
        run = Mock(return_value=SimpleNamespace(returncode=0))
        monkeypatch.setattr(runner, "subprocess", SimpleNamespace(run=run))
        return run

    @staticmethod
    def _prepare_main(
        runner: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        *,
        audit_failures: int = 0,
        pytest_code: int = 0,
    ) -> tuple[Mock, Mock]:
        """隔离虚拟环境自举和前两阶段，保留主入口与阶段 3 的真实编排。"""
        stage_one = Mock(return_value=(10, audit_failures))
        stage_two = Mock(return_value=(pytest_code, 0.0))
        monkeypatch.setattr(runner, "_configure_stdio", Mock())
        monkeypatch.setattr(runner, "_in_target_venv", Mock(return_value=True))
        monkeypatch.setattr(runner, "_run_stage1_static_and_subprocess_audit", stage_one)
        monkeypatch.setattr(runner, "_run_stage2_pytest", stage_two)
        return stage_one, stage_two

    def test_stage_three_launches_six_in_order(
        self, runner: ModuleType, regression_run: Mock, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """按 S4A-D3③ / S4A-AC-11 核对六套脚本的顺序、完整命令、工作目录、环境与全绿退出码。"""
        import os
        import sys

        tests_dir = Path(__file__).resolve().parents[2]
        monkeypatch.setenv("PYTHONUTF8", "0")
        monkeypatch.setenv("PYTHONIOENCODING", "ascii")
        monkeypatch.setenv("PYTHONPATH", "inherited-test-path")
        parent_env = dict(os.environ)
        expected_env = {**parent_env, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}

        code, _ = runner._run_stage3_regression()

        assert code == 0
        assert [invocation.args for invocation in regression_run.call_args_list] == [
            ([sys.executable, str(tests_dir / name), *flags],) for name, flags in self._SCRIPTS
        ]
        for invocation in regression_run.call_args_list:
            assert invocation.kwargs == {"cwd": str(tests_dir.parent), "env": expected_env}
        assert dict(os.environ) == parent_env

    def test_main_summarizes_regression_success(
        self, runner: ModuleType, regression_run: Mock, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """按 S4A-D3③ / S4A-AC-11 验证主入口启用六套回归，全绿时汇总并返回 0。"""
        stage_one, stage_two = self._prepare_main(runner, monkeypatch)

        assert runner.main(["--with-regression"]) == 0

        stage_one.assert_called_once_with()
        stage_two.assert_called_once_with(None, [], False)
        assert regression_run.call_count == len(self._SCRIPTS)
        captured = capsys.readouterr()
        assert "阶段 3（上游全量历史回归）：exit=0 (" in captured.out
        assert captured.err == ""

    def test_failed_child_is_reported_and_later_scripts_run(
        self, runner: ModuleType, regression_run: Mock, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """按 S4A-D3③ / S4A-AC-11 验证子进程失败后继续执行，报告失败套件并将阶段 3 归为 1。"""
        self._prepare_main(runner, monkeypatch)
        regression_run.side_effect = [
            SimpleNamespace(returncode=code) for code in (0, 7, 0, 0, 0, 0)
        ]

        assert runner.main(["--with-regression"]) == 1

        assert [Path(invocation.args[0][1]).name for invocation in regression_run.call_args_list] == [
            name for name, _ in self._SCRIPTS
        ]
        captured = capsys.readouterr()
        assert [line for line in captured.out.splitlines() if "[失败]" in line] == [
            "<<< 上游回归 M3 (LLM Gateway) [失败]（exit=7）"
        ]
        assert "阶段 3（上游全量历史回归）：exit=1 (" in captured.out
        assert captured.err == ""

    def test_missing_script_is_reported_and_later_scripts_run(
        self, runner: ModuleType, regression_run: Mock, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """按 S4A-D3③ / S4A-AC-11 验证缺失脚本被跳过并报错，阶段 3 汇总为 2，主入口返回 1。"""
        self._prepare_main(runner, monkeypatch)
        missing_path = Path(__file__).resolve().parents[2] / "run_m4p2_tests.py"
        real_is_file = Path.is_file

        def is_file(path: Path) -> bool:
            """仅模拟指定回归脚本缺失，保留其他路径的真实文件检查。"""
            return path != missing_path and real_is_file(path)

        with monkeypatch.context() as path_patch:
            path_patch.setattr(Path, "is_file", is_file)
            assert runner.main(["--with-regression"]) == 1

        assert [Path(invocation.args[0][1]).name for invocation in regression_run.call_args_list] == [
            name for name, _ in self._SCRIPTS if name != missing_path.name
        ]
        captured = capsys.readouterr()
        assert captured.err.splitlines() == [f"  [错误] 回归脚本不存在: {missing_path}"]
        assert "阶段 3（上游全量历史回归）：exit=2 (" in captured.out

    @pytest.mark.parametrize(
        "audit_failures,pytest_code,expected_exit,skip_reason",
        [
            pytest.param(1, 0, 1, "阶段 1 失败即短路", id="stage_one_failure"),
            pytest.param(0, 4, 2, "阶段 2 pytest 用法错误 exit=4", id="stage_two_usage_error"),
        ],
    )
    def test_main_short_circuits_before_regression(
        self, runner: ModuleType, regression_run: Mock, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], audit_failures: int, pytest_code: int,
        expected_exit: int, skip_reason: str,
    ) -> None:
        """按 S4A-D3③ / S4A-AC-11 验证审计失败和 pytest 用法错误均在回归调用前短路。"""
        stage_one, stage_two = self._prepare_main(
            runner, monkeypatch, audit_failures=audit_failures, pytest_code=pytest_code,
        )
        stage_three = Mock(wraps=runner._run_stage3_regression)
        monkeypatch.setattr(runner, "_run_stage3_regression", stage_three)

        assert runner.main(["--with-regression"]) == expected_exit

        stage_one.assert_called_once_with()
        if audit_failures:
            stage_two.assert_not_called()
        else:
            stage_two.assert_called_once_with(None, [], False)
        stage_three.assert_not_called()
        regression_run.assert_not_called()
        assert f"阶段 3（上游全量历史回归）：已跳过（{skip_reason}）" in capsys.readouterr().out

    def test_main_runs_regression_after_stage_two_test_failure(
        self, runner: ModuleType, regression_run: Mock, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """按 S4A-D3③ / S4A-AC-11 验证阶段 2 普通测试失败后仍汇总六套回归，主入口保留失败码 1。"""
        self._prepare_main(runner, monkeypatch, pytest_code=1)

        assert runner.main(["--with-regression"]) == 1

        assert regression_run.call_count == len(self._SCRIPTS)
        output = capsys.readouterr().out
        assert "阶段 2（game_adapter pytest 套件）：exit=1 (" in output
        assert "阶段 3（上游全量历史回归）：exit=0 (" in output

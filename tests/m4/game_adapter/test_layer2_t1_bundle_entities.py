"""M4-Pkg1-S3 T1-4（S3-AC-05）公开三端口实体解析、跨回合生命周期与旧资产契约离线矩阵。

做什么：
    1. 全程经公开 `create_game_adapter()` 装配真实 `GameAdapterBundle`，仅在离线 MCP 传输边界
       注入脚本回包，绝不替换 `StickyShortCodeResolver`、`PerceptionService`、渲染器或操作内核；
    2. 参数化覆盖 U/E/C/X/S 五类实体与表示形态（短码大小写、当前/旧语义串、M2 原生复合串、
       严格整数），逐项经 `shortcode_port.resolve_entity`、`format_index_markdown`、A 端口与 B 端口验证；
    3. 覆盖回合 N、N+1、N+2、同回合重扫、换局、迷雾退入再现、死亡不复用、同 ID 升级与换 ID
       显式继承（经真实写确认内核触发 `UPGRADE` 路径），断言升级箭头仅当回合且旧语义串解析到
       当前唯一可见实体，并逐场景核对编号前后表；
    4. 捕获 `get_tactical_candidates`、`execute_command`、`readonly_tools_port.invoke_tool`
       发送到底层会话的原始实体整数参数，显式断言其等于 `parse_entity_raw_id(entry)`；
    5. 反例矩阵覆盖 bool、空白串、跨归属同号歧义、错类、隐藏/迷雾实体（含真名）、失效缓存，
       全部拒绝且零误写；
    6. 在仓外 `tmp_path` 构造真实 `MediaAssetStore` 旧整数 `entity_id` 的 `.meta.json`，
       验证读取抛 `MediaAssetNotFoundError`、`list_turn_assets` 跳过且不迁移、目录文件与旧字节
       SHA-256 前后 100% 一致，同时同一 `bundle` 可正常落盘新资产。

边界说明：
    所有临时资产、快照与内存传输均只存在于仓外 `tmp_path` / 进程内存，不启动任何子进程或网络连接。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from hashlib import sha256
import json
from pathlib import Path

from pydantic import ValidationError
import pytest

from civ5_agent_console.orchestrator.foundation import MediaAssetStore
from civ5_agent_console.orchestrator.foundation._storage import atomic_write_json
from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterBundle,
    McpSessionManager,
    create_game_adapter,
    parse_entity_raw_id,
)
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError, MediaAssetNotFoundError
from civ5_agent_console.schemas.diplomacy import (
    CityStateActionResultDTO,
    CityStateInfoDTO,
    CityStatesOverviewDTO,
)
from civ5_agent_console.schemas.game_state import (
    CityDetailDTO,
    CityDetailYieldsDTO,
    CitySummaryDTO,
    UnitSummaryDTO,
    UnitTacticalContextDTO,
)
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum as Category,
    AtomicGameCommandDTO,
    MapViewportSpecDTO,
    ShortCodeEntityKindEnum as Kind,
    ShortCodeEntryDTO,
    TacticalOverlayEnum as Layer,
)
from civ5_agent_console.schemas.world_map import (
    ExploredTileCityDTO,
    PathPlotCoordDTO,
    PathPreviewFieldSourcesDTO,
    PathWaypointDTO,
    PreviewUnitPathResultDTO,
    UnitPathTargetPreviewDTO,
)

from .test_layer0_session_unit import MemoryTransportHarness, Reply, build_config, ok_reply
from .test_layer1_perception_unit import (
    INTEL,
    MAP,
    META,
    NOTES,
    OVERVIEW,
    STATES,
    STATUS,
    ScriptSession,
    _friendly,
    _tile,
)

# -----------------------------------------------------------------------------
# 一、 离线边界替身与共用构造工具
# -----------------------------------------------------------------------------

_TOOL_CTX = "get_unit_context_and_candidates"
_TOOL_PREVIEW = "preview_unit_path"
_TOOL_MISSION = "execute_unit_mission"
_TOOL_CITY_PROMOTE = "promote_unit"
_TOOL_CITY_STATUS = "manage_city_status"
_TOOL_CITY_STATE = "execute_city_state_action"
_TIMEOUT = 10.0
_ROLES = ("TIER1_ADVISOR", "TIER2_CHIEF")


def _tactical_context_payload(unit: UnitSummaryDTO) -> dict:
    """构造满足严格协议核验与请求关联的 `UnitTacticalContextDTO` 落盘前 JSON 载荷。"""
    tile = {
        "x": unit.x, "y": unit.y, "distance": 0, "visibility": "VISIBLE",
        "terrain": "TERRAIN_GRASS", "friendly_unit_id": unit.unit_id,
    }
    action = {
        "action_id": f"a-{unit.unit_id}", "action_type": "FORTIFY",
        "target_x": unit.x, "target_y": unit.y,
    }
    model = UnitTacticalContextDTO.model_validate({
        "unit": unit.model_dump(mode="json"), "surrounding_tiles": [tile], "candidate_actions": [action],
    })
    return model.model_dump(mode="json")


def _preview_payload(unit_id: int, targets: list[dict]) -> dict:
    """构造与请求目标逐项同序的 `preview_unit_path` 回包，缺失可空字段保持 None。"""
    results = []
    for index, target in enumerate(targets):
        results.append(UnitPathTargetPreviewDTO(
            target_x=target["target_x"], target_y=target["target_y"], label=target.get("label"),
            destination_visibility="VISIBLE", reachability="REACHABLE",
            next_step=PathPlotCoordDTO(x=target["target_x"], y=target["target_y"]),
            turn1_end=PathPlotCoordDTO(x=target["target_x"], y=target["target_y"]),
            estimated_turns=index + 1,
            waypoints=[PathWaypointDTO(x=target["target_x"], y=target["target_y"], turn=index + 1)],
            sources=PathPreviewFieldSourcesDTO(
                reachability="NATIVE", next_step="NATIVE", turn1_end="NATIVE",
                estimated_turns="PYTHON_ESTIMATE", waypoints="NATIVE",
            ),
        ).model_dump(mode="json"))
    model = PreviewUnitPathResultDTO.model_validate({
        "unit_id": unit_id, "origin_x": targets[0]["target_x"], "origin_y": targets[0]["target_y"],
        "moves_left": 2.0, "max_moves": 2.0, "ignore_friendly_blocking": True, "results": results,
    })
    return model.model_dump(mode="json")


class EntityWire(MemoryTransportHarness):
    """真实 JSON-RPC 内存传输：保留客户端协议栈，仅在服务端收包边界注入脚本回包。"""

    def __init__(self, root: Path) -> None:
        """准备脚本盘面、原始下行快照与写/读工具的可覆盖响应。"""
        super().__init__(self._reply)
        self.root = root
        self.world = ScriptSession()
        self.raw_calls: list[tuple[str, dict]] = []
        self.mission_replies: list[dict] = []
        self.writes: dict[str, list[Reply | str]] = {}

    def _reply(self, name: str, args: dict) -> Reply:
        """记录每次下行的原始参数快照，并按工具名返回合法线格式载荷。"""
        self.raw_calls.append((name, json.loads(json.dumps(args, ensure_ascii=False))))
        if name == MAP:
            page = self.world.page({key: value for key, value in args.items() if value is not None})
            return ok_reply(page.model_dump(mode="json"))
        if name in self.world.models:
            return ok_reply(self.world.models[name].model_dump(mode="json"))
        if name == _TOOL_CTX:
            unit = next(u for u in self.world.models[OVERVIEW].our_units if u.unit_id == args["unit_id"])
            return ok_reply(_tactical_context_payload(unit))
        if name == _TOOL_PREVIEW:
            return ok_reply(_preview_payload(args["unit_id"], args["targets"]))
        if name == "get_city_detail":
            city = {
                "city_id": args["city_id"], "name": "罗马", "x": 3, "y": 2, "pop": 4, "hp": 180, "max_hp": 200,
            }
            detail = CityDetailDTO.model_validate({
                "city": city, "yields": CityDetailYieldsDTO().model_dump(mode="json"),
                "production_state": {"current_item": "NONE", "order_queue_length": 0, "turns_left": -1},
            })
            return ok_reply(detail.model_dump(mode="json"))
        if name == _TOOL_CITY_STATE:
            raw = {
                "applied": True, "minor_player_id": args["minor_player_id"],
                "action_type": args["action_type"], "minor_alive_after": True,
            }
            return ok_reply(CityStateActionResultDTO.model_validate(raw).model_dump(mode="json"))
        if name == _TOOL_MISSION:
            if not self.mission_replies:
                pytest.fail("升级写操作未备好脚本回包")
            return ok_reply(self.mission_replies.pop(0))
        if name in self.writes and self.writes[name]:
            pending = self.writes[name].pop(0)
            if isinstance(pending, Exception):
                raise pending
            return pending
        pytest.fail(f"未预期的下行工具: {name}")

    @asynccontextmanager
    async def factory(self, config):
        """委托父类真实内存流传输，保证握手、tools/list 与 tools/call 全部走真实协议栈。"""
        async with super().factory(config) as streams:
            yield streams


async def _make_bundle(monkeypatch, root: Path, *, store=None, perception_config=None):
    """经公开 `create_game_adapter` 构造真实 `GameAdapterBundle`，仅在传输工厂边界注入内存流。"""
    root.mkdir(parents=True, exist_ok=True)
    wire = EntityWire(root)
    if store is None:
        from .test_layer1_perception_unit import DiskStore

        store = DiskStore(root)
    bundle = create_game_adapter(
        config=build_config(default_call_timeout_sec=_TIMEOUT, close_timeout_sec=_TIMEOUT),
        asset_store=store,
        perception_config=perception_config,
    )
    manager = bundle.game_port._state._session
    assert type(manager) is McpSessionManager
    monkeypatch.setattr(manager, "_transport_factory", wire.factory)
    return bundle, wire, store


def _entry_table(bundle: GameAdapterBundle) -> list[tuple[str, str, str, int, int]]:
    """读取短码端口活跃索引的稳定投影表，用于前后逐项对照。"""
    markdown = bundle.shortcode_port.format_index_markdown()
    rows = []
    for line in markdown.splitlines()[2:]:
        if not line.startswith("| ") or "—" in line:
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        rows.append((cells[0], cells[1], cells[2], cells[3], cells[4]))
    return rows


def _set_turn(world: ScriptSession, turn: int, *, seq: int) -> None:
    """同步推进脚本盘面的回合号与序号，保持所有感知来源一致。"""
    world.models[STATUS].turn_overview_auto_seq = seq
    world.models[OVERVIEW].turn_number = turn
    world.models[META].current_turn = turn
    world.models[NOTES].turn_number = turn
    world.models[STATES].turn = turn


# -----------------------------------------------------------------------------
# 二、 五类实体与表示形态参数化（resolve_entity / index / A / B）
# -----------------------------------------------------------------------------


def _rich_world() -> ScriptSession:
    """构造包含 U/E/C/X/S 五类及六种城邦前缀的公开视图盘面（各坐标互不重复）。"""
    from civ5_agent_console.schemas.game_state import (
        EnemyCityDTO,
        VisibilitySummaryDTO,
    )

    world = ScriptSession()
    world.models[META].map_width = 12
    world.models[META].map_height = 8
    unit = world.models[OVERVIEW].our_units[0]
    assert unit.unit_id == 7
    friendly = _friendly(7, 3, 2, "先锋")
    enemy = _make_enemy(2, 19, 5, 2, "UNIT_ARCHER")
    own_city = CitySummaryDTO(city_id=3, name="罗马", x=2, y=2, pop=4, hp=180, max_hp=200)
    enemy_city = EnemyCityDTO(
        city_id="2:4", owner_id=2, owner_name="私密归属", name="敌城", x=6, y=2, hp=150, pop=5, in_fog=False,
    )
    world.models[OVERVIEW].our_cities = [own_city]
    world.models[OVERVIEW].visible_enemies = [enemy]
    world.models[OVERVIEW].visible_enemy_cities = [enemy_city]
    world.models[INTEL].visibility = VisibilitySummaryDTO(
        visible_enemies=[enemy], visible_enemy_cities=[enemy_city],
    )
    tiles = [
        friendly,
        _tile(2, 2, city=ExploredTileCityDTO(city_id=3, owner_id=1, name="罗马", pop=4, hp=180, max_hp=200)),
        _tile(5, 2, enemy_unit=enemy, enemy_units=[enemy]),
        _tile(6, 2, city=ExploredTileCityDTO(city_id=4, owner_id=2, name="敌城", pop=5, hp=150)),
    ]
    states = []
    trait_cases = (
        ("CULTURED", 1, 4),
        ("MILITARISTIC", 2, 0),
        ("MARITIME", 3, 0),
        ("MERCANTILE", 4, 0),
        ("RELIGIOUS", 5, 0),
        ("WEIRD_TRAIT", 6, 0),
    )
    for index, (trait, x, pop) in enumerate(trait_cases):
        player = 20 + index
        states.append(CityStateInfoDTO(
            player_id=player, team_id=player, name=f"城邦{index}", trait=trait,
            capital_x=x, capital_y=0,
        ))
        tiles.append(_tile(
            x, 0, city=ExploredTileCityDTO(city_id=0, owner_id=player, name=f"城邦{index}", pop=pop),
        ))
    world.models[STATES] = CityStatesOverviewDTO(
        turn=12, active_player=1, city_states=states, met_city_state_count=len(states),
    )
    world.tiles = tiles
    return world


def _make_enemy(owner: int, enemy_id: int, x: int, y: int, unit_type: str):
    """构造坐标一致的可见敌军 DTO，供所有实体矩阵复用。"""
    from civ5_agent_console.schemas.game_state import EnemyUnitDTO

    return EnemyUnitDTO(
        enemy_id=f"{owner}:{enemy_id}", owner_id=owner, owner_name="私密归属",
        unit_type=unit_type, x=x, y=y, hp=60, combat_str=5, ranged_str=7,
    )


async def test_layer2_t1_bundle_entities_five_kinds_and_forms_matrix(monkeypatch, tmp_path):
    """参数化覆盖五类实体、六种城邦前缀、未知人口、大小写、旧/当前语义串、复合串与整数。"""
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / "five")
    try:
        wire.world = _rich_world()
        context = await bundle.game_port.sync_turn_context()
        table = _entry_table(bundle)
        # 五类实体与六种城邦前缀都在当前索引中
        assert {row[0][0] for row in table} == {"U", "E", "C", "X", "S"}
        state_rows = [row for row in table if row[0].startswith("S")]
        assert len(state_rows) == 6
        assert {row[2].split(":")[0] for row in state_rows} == {"CUL", "MIL", "MAR", "MER", "REL", "UNK"}
        # 未知人口以 (?) 表示，实测人口按数值表示
        assert sum(1 for row in state_rows if row[2].endswith("(?)")) == 5
        assert any(row[2].endswith("(4)") for row in state_rows)
        kind_map = {
            "U": Kind.OUR_UNIT, "E": Kind.ENEMY_UNIT, "C": Kind.OUR_CITY,
            "X": Kind.ENEMY_CITY, "S": Kind.CITY_STATE,
        }
        cases = []
        for code, _kind_label, entity_id, _name, _coord in table:
            expected_kind = kind_map[code[0]]
            entry = bundle.shortcode_port.resolve_entity(code)
            assert entry is not None and entry.short_code == code
            assert entry.entity_id == entity_id and entry.entity_kind is expected_kind
            raw = parse_entity_raw_id(entry)
            variants = [code, code.lower(), entity_id, str(raw)]
            if code[0] in ("U", "E"):
                variants.append(entity_id.rsplit(":", 1)[0])  # M2 复合串 "owner:raw"
            expected_filter = {
                "U": "UNIT", "E": "UNIT", "C": "CITY", "X": "CITY", "S": "PLAYER",
            }[code[0]]
            for variant in variants:
                resolved = bundle.shortcode_port.resolve_entity(variant, expected_filter)
                assert resolved == entry, (code, variant)
                assert bundle.shortcode_port.resolve_entity(variant, "ANY") == entry
                if variant in (code, entity_id):
                    assert parse_entity_raw_id(resolved) == raw
            # 严格整数形态（唯一 raw_id）
            resolved_int = bundle.shortcode_port.resolve_entity(raw, expected_filter)
            assert resolved_int == entry, (code, raw)
            cases.append((code[0], code, entry, raw))
        # A 端口：单位表示形态驱动 get_tactical_candidates 与下行整数
        _, u_code, u_entry, u_raw = next(c for c in cases if c[0] == "U")
        for ref in (u_code, u_code.lower(), u_entry.entity_id, u_raw, str(u_raw)):
            snapshot = await bundle.game_port.get_tactical_candidates(ref)
            assert (snapshot.resolved_unit_id, snapshot.short_code) == (u_raw, u_code)
        wire.raw_calls.clear()
        # B 端口：单位/城市语义读参数与局部图锚点均解析同一真实实体
        unit_read = await bundle.readonly_tools_port.invoke_tool(
            _ROLES[0],
            ToolCallDTO(call_id="ctx-unit", tool_name=_TOOL_CTX, arguments={"unit_id": u_code.lower()}),
            game_id=context.game_id, turn_number=context.turn_number,
        )
        assert unit_read.ok, unit_read.content_text
        ctx_args = [a for n, a in wire.raw_calls if n == _TOOL_CTX]
        assert ctx_args and all(a["unit_id"] == u_raw and type(a["unit_id"]) is int for a in ctx_args)
        _, c_code, c_entry, c_raw = next(c for c in cases if c[0] == "C")
        detail = await bundle.readonly_tools_port.invoke_tool(
            _ROLES[1],
            ToolCallDTO(call_id="detail-city", tool_name="get_city_detail",
                        arguments={"city_id": c_entry.entity_id}),
            game_id=context.game_id, turn_number=context.turn_number,
        )
        assert detail.ok, detail.content_text
        detail_args = [a for n, a in wire.raw_calls if n == "get_city_detail"]
        assert detail_args and all(a["city_id"] == c_raw and type(a["city_id"]) is int for a in detail_args)
        # B 端口局部图：U/E/C/X 四类可见实体均可以短码锚点解析，短码表回执覆盖对应字符
        wire.raw_calls.clear()
        for code_row in (r for r in table if r[0][0] in ("U", "E", "C", "X")):
            anchor = code_row[0]
            local = await bundle.readonly_tools_port.invoke_tool(
                _ROLES[0],
                ToolCallDTO(call_id=f"map-{anchor}", tool_name="inspect_local_map",
                            arguments={"anchor_ref": anchor.lower(), "radius": 1,
                                       "overlays": ["SHORT_CODE_BADGES"]}),
                game_id=context.game_id, turn_number=context.turn_number,
            )
            assert local.ok and local.new_image_ref is not None, (anchor, local.content_text)
            assert anchor in {entry.short_code for entry in local.local_short_codes}
        assert wire.raw_calls == []
        # 人口变化前的旧语义串仍解析到当前唯一可见实体
        world = wire.world
        world.tiles[1] = _tile(
            2, 2, city=ExploredTileCityDTO(city_id=3, owner_id=1, name="罗马", pop=5, hp=180, max_hp=200),
        )
        world.tiles[4] = _tile(
            1, 0, city=ExploredTileCityDTO(city_id=0, owner_id=20, name="城邦0", pop=3),
        )
        world.models[OVERVIEW].our_cities[0].pop = 5
        _set_turn(world, 13, seq=10)
        updated = await bundle.game_port.sync_turn_context()
        assert updated.turn_number == 13
        new_city = bundle.shortcode_port.resolve_entity("C1", "CITY")
        assert new_city is not None and new_city.entity_id == "1:3(5)"
        old_city_alias = bundle.shortcode_port.resolve_entity("1:3(4)", "CITY")
        assert old_city_alias is not None and old_city_alias == new_city
        new_state = bundle.shortcode_port.resolve_entity("S1", "PLAYER")
        assert new_state is not None and new_state.entity_id == "CUL:20(3)"
        # 城市/城邦的旧整数归属复合串与短码仍指向当前唯一可见实体
        assert bundle.shortcode_port.resolve_entity("20", "PLAYER") == new_state
        assert bundle.shortcode_port.resolve_entity(20, "PLAYER") == new_state
        assert parse_entity_raw_id(new_state) == 20
        # 城邦人口由实测 4 变为 3 后，人口变化前的旧语义串仍解析到当前唯一可见实体
        assert bundle.shortcode_port.resolve_entity("CUL:20(4)", "PLAYER") == new_state
        assert updated.short_code_table_md == bundle.shortcode_port.format_index_markdown()
        assert len(updated.short_codes) == len(table)
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    ("code", "expected_kind", "expected_filter", "entity_id", "raw_id"),
    [
        ("U1", Kind.OUR_UNIT, "UNIT", "1:7:WARRIOR", 7),
        ("E1", Kind.ENEMY_UNIT, "UNIT", "2:19:ARCHER", 19),
        ("C1", Kind.OUR_CITY, "CITY", "1:3(4)", 3),
        ("X1", Kind.ENEMY_CITY, "CITY", "2:4(5)", 4),
        ("S1", Kind.CITY_STATE, "PLAYER", "CUL:20(4)", 20),
    ],
    ids=["our-unit", "enemy-unit", "our-city", "enemy-city", "city-state"],
)
async def test_layer2_t1_bundle_entities_parametrized_kind_forms(
    monkeypatch, tmp_path, code, expected_kind, expected_filter, entity_id, raw_id,
):
    """按五类实体稳定样本 ID 参数化验证多表示形态、过滤类别与 parse_entity_raw_id 一致性。"""
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / code)
    try:
        wire.world = _rich_world()
        context = await bundle.game_port.sync_turn_context()
        entry = bundle.shortcode_port.resolve_entity(code)
        assert entry is not None
        assert entry.short_code == code and entry.entity_kind is expected_kind
        assert entry.entity_id == entity_id and parse_entity_raw_id(entry) == raw_id
        variants = [code, code.lower(), entity_id, str(raw_id), raw_id]
        if code[0] in ("U", "E"):
            variants.append(entity_id.rsplit(":", 1)[0])
        for variant in variants:
            assert bundle.shortcode_port.resolve_entity(variant, expected_filter) == entry
            assert bundle.shortcode_port.resolve_entity(variant, "ANY") == entry
        wrong_filters = [f for f in ("UNIT", "CITY", "PLAYER") if f != expected_filter]
        for wrong in wrong_filters:
            assert bundle.shortcode_port.resolve_entity(code, wrong) is None
        # 索引 Markdown 与上下文条目包含同一语义串
        assert entity_id.replace(">", "&gt;") in bundle.shortcode_port.format_index_markdown()
        assert entry in context.short_codes
        # B 端口局部图以短码锚点解析该可见实体（城市可作锚点，单位同样可作锚点）
        local = await bundle.readonly_tools_port.invoke_tool(
            _ROLES[0],
            ToolCallDTO(call_id=f"anchor-{code}", tool_name="inspect_local_map",
                        arguments={"anchor_ref": code.lower(), "radius": 1,
                                   "overlays": ["SHORT_CODE_BADGES"]}),
            game_id=context.game_id, turn_number=context.turn_number,
        )
        assert local.ok and local.new_image_ref is not None, local.content_text
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_bundle_entities_prefixed_strip_and_raw_tactical_capture(monkeypatch, tmp_path):
    """捕获 `get_tactical_candidates` 下行整数参数，验证其严格等于 `parse_entity_raw_id(entry)`。"""
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / "tactical")
    try:
        world = ScriptSession()
        unit_b = world.models[OVERVIEW].our_units[0].model_copy(
            update={"unit_id": 11, "name": "二队", "x": 4, "y": 2},
        )
        world.models[OVERVIEW].our_units.append(unit_b)
        world.tiles = [_friendly(7, 3, 2, "先锋"), _friendly(11, 4, 2, "二队")]
        wire.world = world
        await bundle.game_port.sync_turn_context()
        entry_a = bundle.shortcode_port.resolve_entity("U1", "UNIT")
        entry_b = bundle.shortcode_port.resolve_entity("U2", "UNIT")
        assert entry_a is not None and entry_b is not None
        raw_a, raw_b = parse_entity_raw_id(entry_a), parse_entity_raw_id(entry_b)
        assert (raw_a, raw_b) == (7, 11)
        wire.raw_calls.clear()
        first = await bundle.game_port.get_tactical_candidates("u1", target_coords=[(4, 2)])
        second = await bundle.game_port.get_tactical_candidates(entry_b.entity_id, target_coords=[(3, 2)])
        third = await bundle.game_port.get_tactical_candidates(11, target_coords=[(3, 2)])
        assert (first.resolved_unit_id, second.resolved_unit_id, third.resolved_unit_id) == (raw_a, raw_b, raw_b)
        ctx_calls = [args for name, args in wire.raw_calls if name == _TOOL_CTX]
        prev_calls = [args for name, args in wire.raw_calls if name == _TOOL_PREVIEW]
        assert [c["unit_id"] for c in ctx_calls] == [raw_a, raw_b, raw_b]
        assert [c["unit_id"] for c in prev_calls] == [raw_a, raw_b, raw_b]
        assert all(type(c["unit_id"]) is int for c in ctx_calls)
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_bundle_entities_write_downlink_equals_parsed_raw_id(monkeypatch, tmp_path):
    """捕获 `execute_command` 与 B 端口只读下行原始实体参数，断言等于 parse_entity_raw_id。"""
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / "writes")
    try:
        world = _rich_world()
        world.models[STATES].city_states[0].name = "日内瓦"
        wire.world = world
        await bundle.game_port.sync_turn_context()
        unit_entry = bundle.shortcode_port.resolve_entity("U1", "UNIT")
        city_entry = bundle.shortcode_port.resolve_entity("C1", "CITY")
        state_entry = bundle.shortcode_port.resolve_entity("S1", "PLAYER")
        assert unit_entry is not None and city_entry is not None and state_entry is not None
        unit_raw = parse_entity_raw_id(unit_entry)
        city_raw = parse_entity_raw_id(city_entry)
        state_raw = parse_entity_raw_id(state_entry)
        wire.raw_calls.clear()
        # promote_unit：普通写直接成功，单元下行整数参数
        promote_payload = {
            "promoted": True, "unit_id": unit_raw, "promotion_id": 2,
            "promotion_type": "PROMOTION_DRILL_1", "level_before": 1, "level_after": 2,
        }
        wire.writes[_TOOL_CITY_PROMOTE] = [ok_reply(promote_payload)]
        promote = AtomicGameCommandDTO(
            command_id="t1-4-promote", category=Category.UNIT_PROMOTE,
            mcp_tool_name=_TOOL_CITY_PROMOTE,
            params={"unit_id": "u1", "promotion": "promotion_drill_1"},
        )
        receipt = await bundle.game_port.execute_command(promote)
        assert receipt.ok and receipt.side_effect_committed
        # 写后缓存失效，需重新同步
        await bundle.game_port.sync_turn_context()
        # manage_city_status：城市实体
        status_payload = {
            "executed": True, "applied": True, "city_id": city_raw, "action": "START_RAZE",
        }
        wire.writes[_TOOL_CITY_STATUS] = [ok_reply(status_payload)]
        status = AtomicGameCommandDTO(
            command_id="t1-4-status", category=Category.CITY_CITIZENS_AND_STATUS,
            mcp_tool_name=_TOOL_CITY_STATUS,
            params={"city_id": city_entry.entity_id, "action": "START_RAZE"},
        )
        status_receipt = await bundle.game_port.execute_command(status)
        assert status_receipt.ok and status_receipt.side_effect_committed
        await bundle.game_port.sync_turn_context()
        # execute_city_state_action：城邦玩家实体（短码 S1 / PLAYER 域）
        state_payload = {
            "applied": True, "minor_player_id": state_raw, "action_type": "PLEDGE_PROTECTION",
            "minor_alive_after": True,
        }
        wire.writes[_TOOL_CITY_STATE] = [ok_reply(state_payload)]
        state_cmd = AtomicGameCommandDTO(
            command_id="t1-4-state", category=Category.CITY_STATE_ACTION,
            mcp_tool_name=_TOOL_CITY_STATE,
            params={"minor_player_id": "s1", "action_type": "PLEDGE_PROTECTION"},
        )
        state_receipt = await bundle.game_port.execute_command(state_cmd)
        assert state_receipt.ok and state_receipt.side_effect_committed
        await bundle.game_port.sync_turn_context()
        # B 端口 invoke_tool：get_city_detail / get_unit_context_and_candidates
        detail = await bundle.readonly_tools_port.invoke_tool(
            _ROLES[0],
            ToolCallDTO(call_id="read-city", tool_name="get_city_detail",
                        arguments={"city_id": city_entry.entity_id.lower()}),
            game_id="game-A", turn_number=12,
        )
        assert detail.ok, detail.content_text
        tactical = await bundle.readonly_tools_port.invoke_tool(
            _ROLES[1],
            ToolCallDTO(call_id="read-unit", tool_name=_TOOL_CTX, arguments={"unit_id": "u1"}),
            game_id="game-A", turn_number=12,
        )
        assert tactical.ok, tactical.content_text
        # 逐工具核对下行原始整数
        promote_args = [a for n, a in wire.raw_calls if n == _TOOL_CITY_PROMOTE]
        status_args = [a for n, a in wire.raw_calls if n == _TOOL_CITY_STATUS]
        state_args = [a for n, a in wire.raw_calls if n == _TOOL_CITY_STATE]
        detail_args = [a for n, a in wire.raw_calls if n == "get_city_detail"]
        ctx_args = [a for n, a in wire.raw_calls if n == _TOOL_CTX]
        assert promote_args == [promote_args[0]]
        assert promote_args[0]["unit_id"] == unit_raw and type(promote_args[0]["unit_id"]) is int
        assert status_args[0]["city_id"] == city_raw and type(status_args[0]["city_id"]) is int
        assert state_args[0]["minor_player_id"] == state_raw and type(state_args[0]["minor_player_id"]) is int
        assert detail_args[0]["city_id"] == city_raw and type(detail_args[0]["city_id"]) is int
        assert ctx_args[0]["unit_id"] == unit_raw and type(ctx_args[0]["unit_id"]) is int
    finally:
        await bundle.game_port.aclose()


# -----------------------------------------------------------------------------
# 三、 跨回合、同回合重扫、换局、迷雾、死亡与升级继承
# -----------------------------------------------------------------------------


async def test_layer2_t1_bundle_entities_cross_turn_n_n1_n2_rescan_and_switch(monkeypatch, tmp_path):
    """覆盖回合 N、N+1、N+2、同回合重扫与换局，逐场景断言编号前后表一致。"""
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / "turns")
    try:
        world = _rich_world()
        wire.world = world
        base = await bundle.game_port.sync_turn_context()
        base_table = _entry_table(bundle)
        assert base.turn_number == 12
        # 同回合重扫：编号表与索引完全不变
        again = await bundle.game_port.sync_turn_context()
        assert again.turn_number == 12 and _entry_table(bundle) == base_table
        assert again.short_codes == base.short_codes
        # N+1：实体位置与血量变化，但编号与语义身份稳定
        _set_turn(world, 13, seq=10)
        world.tiles[0] = _friendly(7, 4, 2, "先锋")
        # 同回合不改代码，位置改到同列可见格以保持表结构一致对比身份/类别/语义串
        world.tiles[0] = _friendly(7, 3, 1, "先锋")
        world.models[OVERVIEW].our_units[0].y = 1
        n1 = await bundle.game_port.sync_turn_context()
        assert n1.turn_number == 13
        n1_table = _entry_table(bundle)
        # 坐标随位置变化，但短码、类别、语义串、名称保持稳定
        assert [row[:4] for row in n1_table] == [row[:4] for row in base_table]
        assert n1.short_codes[0].short_code == base.short_codes[0].short_code
        assert n1.short_codes[0].entity_id == base.short_codes[0].entity_id
        # N+2：新敌军出现分配新号，既有号不变；再同步收敛不变
        _set_turn(world, 14, seq=11)
        enemy2 = _make_enemy(2, 25, 7, 3, "UNIT_SWORDSMAN")
        world.tiles.append(_tile(7, 3, enemy_unit=enemy2, enemy_units=[enemy2]))
        world.models[OVERVIEW].visible_enemies.append(enemy2)
        from civ5_agent_console.schemas.game_state import VisibilitySummaryDTO

        world.models[INTEL].visibility = VisibilitySummaryDTO(
            visible_enemies=list(world.models[OVERVIEW].visible_enemies),
            visible_enemy_cities=list(world.models[OVERVIEW].visible_enemy_cities),
        )
        n2 = await bundle.game_port.sync_turn_context()
        n2_table = _entry_table(bundle)
        assert n2.turn_number == 14
        # 既有条目身份稳定（仅坐标可能变化），新增敌方单位分配到下一个 E 序号
        assert [row[:4] for row in n2_table if row[0] != "E2"] == [row[:4] for row in base_table]
        assert sorted(row[0] for row in n2_table) == sorted([row[0] for row in base_table] + ["E2"])
        assert len(n2_table) == len(base_table) + 1
        added = bundle.shortcode_port.resolve_entity("E2", "UNIT")
        assert added is not None and parse_entity_raw_id(added) == 25
        assert (await bundle.game_port.sync_turn_context()).short_codes == n2.short_codes
        assert _entry_table(bundle) == n2_table
        # 换局：新局编号从头分配且旧局实体不可再解析
        _set_turn(world, 12, seq=9)
        world.models[STATUS].active_session_id = "game-B"
        world.tiles = [_friendly(7, 3, 2, "新局先锋")]
        world.models[OVERVIEW].our_units = [world.models[OVERVIEW].our_units[0].model_copy(
            update={"x": 3, "y": 2},
        )]
        world.models[OVERVIEW].visible_enemies = []
        world.models[OVERVIEW].our_cities = []
        world.models[OVERVIEW].visible_enemy_cities = []
        world.models[STATES].city_states = []
        world.models[STATES].met_city_state_count = 0
        world.models[INTEL].visibility = VisibilitySummaryDTO(
            visible_enemies=[], visible_enemy_cities=[],
        )
        switched = await bundle.game_port.sync_turn_context()
        assert switched.game_id == "game-B" and switched.turn_number == 12
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT").entity_id == "1:7:WARRIOR"
        assert bundle.shortcode_port.resolve_entity("E1", "UNIT") is None
        assert bundle.shortcode_port.resolve_entity("C1", "CITY") is None
        assert bundle.shortcode_port.resolve_entity("S1", "PLAYER") is None
        # 换局后再次切回 game-A 也重新编号，不与旧局串号
        world.models[STATUS].active_session_id = "game-A"
        back = await bundle.game_port.sync_turn_context()
        assert back.game_id == "game-A"
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT").entity_id == "1:7:WARRIOR"
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_bundle_entities_fog_retreat_and_reappear(monkeypatch, tmp_path):
    """覆盖迷雾退入与再现：迷雾中单位不公开，再现沿用同号且不新增编号。"""
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / "fog")
    try:
        world = ScriptSession()
        world.models[META].map_width, world.models[META].map_height = 10, 8
        world.tiles = [_friendly(7, 3, 2, "先锋"), _tile(4, 2)]
        wire.world = world
        await bundle.game_port.sync_turn_context()
        before = _entry_table(bundle)
        assert [row[0] for row in before] == ["U1"]
        # 退入迷雾：地块仍存在但 visibility=REVEALED_FOG，隐藏真名不进入索引
        hidden = _friendly(7, 3, 2, "HIDDEN_FOG_SENTINEL")
        hidden.visibility = "REVEALED_FOG"
        world.tiles = [hidden]
        world.models[OVERVIEW].our_units.clear()
        fog_ctx = await bundle.game_port.sync_turn_context()
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
        assert bundle.shortcode_port.resolve_entity(7, "UNIT") is None
        assert "HIDDEN_FOG_SENTINEL" not in fog_ctx.scalar_digest
        assert "HIDDEN_FOG_SENTINEL" not in bundle.shortcode_port.format_index_markdown()
        # 再现：回到 VISIBLE，沿用 U1 且下一新单位不得抢占 U1
        world.tiles = [_friendly(7, 3, 1, "先锋"), _friendly(8, 4, 1, "新兵")]
        base_unit = UnitSummaryDTO(
            unit_id=7, name="先锋", unit_type="UNIT_WARRIOR", x=3, y=1, hp=73, max_hp=100,
            moves_left=2, max_moves=2, combat_str=8,
        )
        new_unit = base_unit.model_copy(update={"unit_id": 8, "name": "新兵", "x": 4})
        world.models[OVERVIEW].our_units = [base_unit, new_unit]
        reappear = await bundle.game_port.sync_turn_context()
        table = _entry_table(bundle)
        assert table[0][:3] == before[0][:3]
        assert [row[0] for row in table] == ["U1", "U2"]
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT").entity_id == "1:7:WARRIOR"
        assert bundle.shortcode_port.resolve_entity("U2", "UNIT").entity_id == "1:8:WARRIOR"
        assert reappear.short_codes[0].short_code == "U1"
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_bundle_entities_death_never_reused(monkeypatch, tmp_path):
    """覆盖死亡不复用：单位阵亡后旧号保留占位，新单位同号或异号均不抢用旧号。"""
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / "death")
    try:
        world = ScriptSession()
        world.tiles = [_friendly(7, 3, 2, "先锋")]
        wire.world = world
        await bundle.game_port.sync_turn_context()
        first = _entry_table(bundle)
        assert [row[0] for row in first] == ["U1"]
        # 死亡：概览与地块都不再出现 7 号
        world.tiles = []
        world.models[OVERVIEW].our_units = []
        _set_turn(world, 13, seq=10)
        dead_ctx = await bundle.game_port.sync_turn_context()
        assert dead_ctx.short_codes == []
        dead_table = _entry_table(bundle)
        assert dead_table == []  # 编号前后表：死亡后活跃表为空、旧号不泄露
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
        assert "U1" not in bundle.shortcode_port.format_index_markdown()
        # 新单位 99 号出现：不得复用 U1
        base_unit = UnitSummaryDTO(
            unit_id=99, name="新军", unit_type="UNIT_WARRIOR", x=4, y=2, hp=100, max_hp=100,
            moves_left=2, max_moves=2, combat_str=8,
        )
        world.models[OVERVIEW].our_units = [base_unit]
        world.tiles = [_friendly(99, 4, 2, "新军")]
        _set_turn(world, 14, seq=11)
        await bundle.game_port.sync_turn_context()
        entry = bundle.shortcode_port.resolve_entity("U2", "UNIT")
        assert entry is not None and parse_entity_raw_id(entry) == 99
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
        assert bundle.shortcode_port.resolve_entity(99, "UNIT").short_code == "U2"
        after_table = _entry_table(bundle)
        assert [row[0] for row in after_table] == ["U2"]
        assert after_table[0][2] == "1:99:WARRIOR"
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_bundle_entities_same_id_upgrade_arrow_only_current_turn(monkeypatch, tmp_path):
    """覆盖同 ID 升级：箭头仅当回合，下一回合收敛为 NewType，旧语义串仍解析到当前唯一可见实体。"""
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / "same-id")
    try:
        world = ScriptSession()
        world.tiles = [_friendly(7, 3, 2, "先锋")]
        wire.world = world
        await bundle.game_port.sync_turn_context()
        before = _entry_table(bundle)
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT").entity_id == "1:7:WARRIOR"
        # 通过真实 A 端口 execute_command 触发 UPGRADE 路径（同 ID 变为 UNIT_SWORDSMAN）
        upgraded = world.models[OVERVIEW].our_units[0].model_copy(update={"unit_type": "UNIT_SWORDSMAN"})
        mission_payload = {
            "executed": True, "applied": True, "mission_category": "UPGRADE",
            "unit_id": 7, "upgraded_unit_id": 7, "unit_after": upgraded.model_dump(mode="json"),
        }
        wire.mission_replies.append(mission_payload)
        upgrade_cmd = AtomicGameCommandDTO(
            command_id="t1-4-upgrade-same", category=Category.UNIT_MISSION,
            mcp_tool_name=_TOOL_MISSION,
            params={"unit_id": "U1", "mission_category": "UPGRADE"},
        )
        receipt = await bundle.game_port.execute_command(upgrade_cmd)
        assert receipt.ok and receipt.side_effect_committed
        assert receipt.delta_observation["upgraded_unit_id"] == 7
        # 写后缓存已失效：依赖旧缓存的战术查询被要求重新同步
        with pytest.raises(ValueError, match="同步"):
            await bundle.game_port.get_tactical_candidates("U1")
        # 同回合重扫：显示箭头 1:7:WARRIOR->SWORDSMAN
        world.models[OVERVIEW].our_units[0] = upgraded
        world.tiles[0] = _friendly(7, 3, 2, "先锋")
        world.tiles[0].friendly_units[0].unit_type = "UNIT_SWORDSMAN"
        turn_ctx = await bundle.game_port.sync_turn_context()
        arrow_entry = bundle.shortcode_port.resolve_entity("U1", "UNIT")
        assert arrow_entry is not None
        assert arrow_entry.entity_id == "1:7:WARRIOR->SWORDSMAN"
        assert arrow_entry.short_code == "U1"
        assert "1:7:WARRIOR-&gt;SWORDSMAN" in bundle.shortcode_port.format_index_markdown()
        assert arrow_entry in turn_ctx.short_codes
        # 旧语义串仍解析到当前唯一可见实体
        for legacy in ("1:7:WARRIOR", "U1", "u1", "1:7", "7"):
            resolved = bundle.shortcode_port.resolve_entity(legacy, "UNIT")
            assert resolved is not None and resolved.short_code == "U1"
            assert resolved.entity_id == "1:7:WARRIOR->SWORDSMAN"
            assert parse_entity_raw_id(resolved) == 7
        # 同回合再次重扫（仍是当前回合）：箭头保持
        repeat = await bundle.game_port.sync_turn_context()
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT").entity_id == "1:7:WARRIOR->SWORDSMAN"
        assert repeat.short_codes[0].entity_id == "1:7:WARRIOR->SWORDSMAN"
        # 下一回合：收敛为 1:7:SWORDSMAN
        _set_turn(world, 13, seq=10)
        next_ctx = await bundle.game_port.sync_turn_context()
        converged = bundle.shortcode_port.resolve_entity("U1", "UNIT")
        assert converged is not None and converged.entity_id == "1:7:SWORDSMAN"
        assert converged.short_code == "U1"
        assert next_ctx.short_codes[0].entity_id == "1:7:SWORDSMAN"
        old = bundle.shortcode_port.resolve_entity("1:7:WARRIOR", "UNIT")
        assert old is not None and old.entity_id == "1:7:SWORDSMAN"
        assert bundle.shortcode_port.resolve_entity("1:7:WARRIOR->SWORDSMAN", "UNIT").entity_id == "1:7:SWORDSMAN"
        # 编号前后表：前后均只有 U1，且语义串完成收敛
        assert [row[0] for row in before] == ["U1"]
        assert [row[0] for row in _entry_table(bundle)] == ["U1"]
        assert parse_entity_raw_id(converged) == 7
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_bundle_entities_changed_id_upgrade_inheritance(monkeypatch, tmp_path):
    """覆盖换 ID 显式继承：新号（10）继承旧短码 U1，旧号退役不复用，跨回合箭头收敛。"""
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / "new-id")
    try:
        world = ScriptSession()
        world.tiles = [_friendly(7, 3, 2, "先锋")]
        wire.world = world
        await bundle.game_port.sync_turn_context()
        before = _entry_table(bundle)
        assert [row[0] for row in before] == ["U1"]
        # 真实写确认内核触发换 ID 升级：7 → 10，兵种变为 SWORDSMAN
        unit = world.models[OVERVIEW].our_units[0].model_copy(
            update={"unit_id": 10, "unit_type": "UNIT_SWORDSMAN"},
        )
        mission_payload = {
            "executed": True, "applied": True, "mission_category": "UPGRADE",
            "unit_id": 7, "upgraded_unit_id": 10, "unit_after": unit.model_dump(mode="json"),
        }
        wire.mission_replies.append(mission_payload)
        upgrade_cmd = AtomicGameCommandDTO(
            command_id="t1-4-upgrade-new", category=Category.UNIT_MISSION,
            mcp_tool_name=_TOOL_MISSION,
            params={"unit_id": "U1", "mission_category": "UPGRADE"},
        )
        receipt = await bundle.game_port.execute_command(upgrade_cmd)
        assert receipt.ok and receipt.side_effect_committed
        assert receipt.delta_observation["upgraded_unit_id"] == 10
        # 待核升级阶段：旧索引保留且不发布新视野
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
        # 同回合重扫：10 号继承 U1，显示箭头
        world.models[OVERVIEW].our_units = [unit]
        world.tiles = [_friendly(10, 3, 2, "先锋")]
        world.tiles[0].friendly_units[0].unit_type = "UNIT_SWORDSMAN"
        turn_ctx = await bundle.game_port.sync_turn_context()
        arrow = bundle.shortcode_port.resolve_entity("U1", "UNIT")
        assert arrow is not None and arrow.short_code == "U1"
        assert arrow.entity_id == "1:10:WARRIOR->SWORDSMAN"
        assert parse_entity_raw_id(arrow) == 10
        assert bundle.shortcode_port.resolve_entity(10, "UNIT") == arrow
        assert bundle.shortcode_port.resolve_entity("1:7:WARRIOR", "UNIT") == arrow
        assert "1:10:WARRIOR-&gt;SWORDSMAN" in turn_ctx.short_code_table_md
        # 同回合重扫：箭头保持且旧号不复活、编号表仍只有 U1
        rescan = await bundle.game_port.sync_turn_context()
        assert rescan.turn_number == 12
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT").entity_id == "1:10:WARRIOR->SWORDSMAN"
        assert [row[0] for row in _entry_table(bundle)] == ["U1"]
        # 下一回合：收敛为 1:10:SWORDSMAN，旧语义串仍解析到该唯一可见实体
        _set_turn(world, 13, seq=10)
        await bundle.game_port.sync_turn_context()
        converged = bundle.shortcode_port.resolve_entity("1:7:WARRIOR", "UNIT")
        assert converged is not None and converged.entity_id == "1:10:SWORDSMAN"
        assert converged.short_code == "U1"
        assert parse_entity_raw_id(converged) == 10
        # 新单位（20 号）不得抢占已永久占用的 U1
        unit2 = world.models[OVERVIEW].our_units[0].model_copy(
            update={"unit_id": 20, "name": "二队", "x": 4, "unit_type": "UNIT_WARRIOR"},
        )
        world.models[OVERVIEW].our_units.append(unit2)
        world.tiles.append(_friendly(20, 4, 2, "二队"))
        _set_turn(world, 14, seq=11)
        await bundle.game_port.sync_turn_context()
        table = _entry_table(bundle)
        assert [row[0] for row in table] == ["U1", "U2"]
        assert table[0][2] == "1:10:SWORDSMAN"
        assert bundle.shortcode_port.resolve_entity("U2", "UNIT").entity_id == "1:20:WARRIOR"
        # 编号前后表差异仅来自新单位，原退役号未被重新分配
        assert parse_entity_raw_id(bundle.shortcode_port.resolve_entity("U1", "UNIT")) == 10
        assert bundle.shortcode_port.resolve_entity("U3", "UNIT") is None
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize(
    "conflict_kind",
    ["upgrade_reply_conflict", "retired_alive", "stale_observation"],
    ids=["conflict-evidence", "retired-unit-still-alive", "stale-after-sync"],
)
async def test_layer2_t1_bundle_entities_upgrade_conflict_never_rebinds(monkeypatch, tmp_path, conflict_kind):
    """冲突证据不误绑：升级回执冲突、旧号仍存活或过期回执均不得改写绑定表。"""
    bundle, wire, store = await _make_bundle(monkeypatch, tmp_path / f"conflict-{conflict_kind}")
    try:
        world = ScriptSession()
        world.tiles = [_friendly(7, 3, 2, "先锋")]
        wire.world = world
        await bundle.game_port.sync_turn_context()
        initial = _entry_table(bundle)
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT").entity_id == "1:7:WARRIOR"
        unit = world.models[OVERVIEW].our_units[0].model_copy(
            update={"unit_id": 7, "unit_type": "UNIT_SWORDSMAN"},
        )
        if conflict_kind == "upgrade_reply_conflict":
            # 回执 upgraded_unit_id 与 unit_after 不一致
            payload = {
                "executed": True, "applied": True, "mission_category": "UPGRADE",
                "unit_id": 7, "upgraded_unit_id": 99, "unit_after": unit.model_dump(mode="json"),
            }
            wire.mission_replies.append(payload)
            cmd = AtomicGameCommandDTO(
                command_id="t1-4-conflict", category=Category.UNIT_MISSION,
                mcp_tool_name=_TOOL_MISSION, params={"unit_id": "U1", "mission_category": "UPGRADE"},
            )
            with pytest.raises(GameAdapterFaultError) as error:
                await bundle.game_port.execute_command(cmd)
            assert error.value.fault.code == "UPGRADE_EVIDENCE_CONFLICT"
            # 冲突后索引遮蔽，重同步仍按真实盘面（仍为 WARRIOR）且无绑定
            # 冲突证据后真实盘面仍为 1:7:WARRIOR：重同步必须保持原语义串且无箭头、无换号
            world.models[OVERVIEW].our_units[0] = unit
            world.tiles[0] = _friendly(7, 3, 2, "先锋")
            await bundle.game_port.sync_turn_context()
            entry = bundle.shortcode_port.resolve_entity("U1", "UNIT")
            assert entry is not None and entry.entity_id == "1:7:WARRIOR"
            assert bundle.shortcode_port.resolve_entity("1:7:WARRIOR", "UNIT") == entry
            assert parse_entity_raw_id(entry) == 7
            assert _entry_table(bundle) == initial
        elif conflict_kind == "retired_alive":
            # 换号升级后，旧号 7 仍以存活单位出现在下一回合 → 证据冲突不得改写永久表
            mission_payload = {
                "executed": True, "applied": True, "mission_category": "UPGRADE",
                "unit_id": 7, "upgraded_unit_id": 10,
                "unit_after": unit.model_copy(update={"unit_id": 10}).model_dump(mode="json"),
            }
            wire.mission_replies.append(mission_payload)
            cmd = AtomicGameCommandDTO(
                command_id="t1-4-conflict-retired", category=Category.UNIT_MISSION,
                mcp_tool_name=_TOOL_MISSION, params={"unit_id": "U1", "mission_category": "UPGRADE"},
            )
            receipt = await bundle.game_port.execute_command(cmd)
            assert receipt.ok and receipt.side_effect_committed
            # 同回合重扫：10 号存活且 7 号也存活（冲突）
            upgraded = unit.model_copy(update={"unit_id": 10})
            world.models[OVERVIEW].our_units = [
                upgraded, world.models[OVERVIEW].our_units[0].model_copy(update={"x": 4}),
            ]
            world.tiles = [
                _friendly(10, 3, 2, "先锋"), _friendly(7, 4, 2, "旧号残影"),
            ]
            world.tiles[0].friendly_units[0].unit_type = "UNIT_SWORDSMAN"
            with pytest.raises(GameAdapterFaultError) as error:
                await bundle.game_port.sync_turn_context()
            assert error.value.fault.code == "UPGRADE_EVIDENCE_CONFLICT"
            # 绑定表未被改写：旧解析器中 U1 仍指向 1:7:WARRIOR（未迁移到 10）
            assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
            # 重同步真实盘面（移除旧号）后新号继承 U1
            world.models[OVERVIEW].our_units = [upgraded]
            world.tiles = [_friendly(10, 3, 2, "先锋")]
            world.tiles[0].friendly_units[0].unit_type = "UNIT_SWORDSMAN"
            await bundle.game_port.sync_turn_context()
            entry = bundle.shortcode_port.resolve_entity("U1", "UNIT")
            assert entry is not None and entry.entity_id == "1:10:WARRIOR->SWORDSMAN"
        else:
            # stale_observation：升级后未经同回合重扫直接推进到下一回合，
            # 首次观测已经跨回合，不补画旧箭头
            mission_payload = {
                "executed": True, "applied": True, "mission_category": "UPGRADE",
                "unit_id": 7, "upgraded_unit_id": 10,
                "unit_after": unit.model_copy(update={"unit_id": 10}).model_dump(mode="json"),
            }
            wire.mission_replies.append(mission_payload)
            cmd = AtomicGameCommandDTO(
                command_id="t1-4-stale", category=Category.UNIT_MISSION,
                mcp_tool_name=_TOOL_MISSION, params={"unit_id": "U1", "mission_category": "UPGRADE"},
            )
            receipt = await bundle.game_port.execute_command(cmd)
            assert receipt.ok and receipt.side_effect_committed
            _set_turn(world, 13, seq=10)
            world.models[OVERVIEW].our_units = [unit.model_copy(update={"unit_id": 10})]
            world.tiles = [_friendly(10, 3, 2, "先锋")]
            world.tiles[0].friendly_units[0].unit_type = "UNIT_SWORDSMAN"
            await bundle.game_port.sync_turn_context()
            entry = bundle.shortcode_port.resolve_entity("U1", "UNIT")
            assert entry is not None and entry.entity_id == "1:10:SWORDSMAN"
            assert bundle.shortcode_port.resolve_entity("1:7:WARRIOR", "UNIT") == entry
            # 编号表只保留 U1，旧号未占新短码
            assert [row[0] for row in _entry_table(bundle)] == ["U1"]
    finally:
        await bundle.game_port.aclose()


# -----------------------------------------------------------------------------
# 四、 反例矩阵：bool、空白、跨归属同号、错类、隐藏/迷雾、失效缓存（零误写）
# -----------------------------------------------------------------------------


async def test_layer2_t1_bundle_entities_counterexamples_rejected_zero_write(monkeypatch, tmp_path):
    """反例矩阵：bool、空白、跨归属同号歧义、错类、隐藏真名与失效缓存均拒绝且零下行写。"""
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / "counter")
    try:
        world = _rich_world()
        # 增加同号跨归属：我方单位 7（owner=1）与敌方单位 owner=2 raw=19（E1）；再加敌方 owner=2 raw=7 → 与 U1 同号
        enemy_same_raw = _make_enemy(2, 7, 8, 4, "UNIT_WARRIOR")
        world.tiles.append(_tile(8, 4, enemy_unit=enemy_same_raw, enemy_units=[enemy_same_raw]))
        world.models[OVERVIEW].visible_enemies.append(enemy_same_raw)
        from civ5_agent_console.schemas.game_state import VisibilitySummaryDTO

        world.models[INTEL].visibility = VisibilitySummaryDTO(
            visible_enemies=list(world.models[OVERVIEW].visible_enemies),
            visible_enemy_cities=list(world.models[OVERVIEW].visible_enemy_cities),
        )
        # 隐藏单位：雾中带真名，以及仅在概览中声明但地块不可见的单位
        fog_tile = _tile(9, 1, fog=True)
        hidden_enemy = _make_enemy(2, 77, 9, 1, "UNIT_" + "HIDDEN_SENTINEL_ENEMY")
        hidden_friendly = _friendly(77, 9, 1, "HIDDEN_OUR_REAL_NAME")
        fog_tile.enemy_unit, fog_tile.enemy_units = hidden_enemy, [hidden_enemy]
        fog_tile.friendly_unit_id, fog_tile.friendly_units = 77, hidden_friendly.friendly_units
        world.tiles.append(fog_tile)
        world.models[OVERVIEW].our_units.append(
            world.models[OVERVIEW].our_units[0].model_copy(update={"unit_id": 77, "name": "HIDDEN_OUR_REAL_NAME"}),
        )
        wire.world = world
        context = await bundle.game_port.sync_turn_context()
        assert context.turn_number == 12
        # 反向确认：隐藏实体未进入公开端口
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT").entity_id == "1:7:WARRIOR"
        assert bundle.shortcode_port.resolve_entity(77, "ANY") is None
        assert "HIDDEN_SENTINEL_ENEMY" not in bundle.shortcode_port.format_index_markdown()
        assert "HIDDEN_OUR_REAL_NAME" not in bundle.shortcode_port.format_index_markdown()
        # 推进回合以在错类/空白之外也能重放跨归属歧义（真实同步）
        wire.raw_calls.clear()
        # 1) bool / 非严格类型
        for ref in (True, False, 7.0, -1, None):
            assert bundle.shortcode_port.resolve_entity(ref) is None
        # 2) 空白串
        for ref in ("", " ", " U1", "U1 ", "U 1", "\t", "\n"):
            assert bundle.shortcode_port.resolve_entity(ref) is None
        # 3) 错类：以 CITY 过滤 U1、以 UNIT 过滤 C1/X1 等
        assert bundle.shortcode_port.resolve_entity("U1", "CITY") is None
        assert bundle.shortcode_port.resolve_entity("C1", "UNIT") is None
        assert bundle.shortcode_port.resolve_entity("U1", "PLAYER") is None
        assert bundle.shortcode_port.resolve_entity("C1", "PLAYER") is None
        assert bundle.shortcode_port.resolve_entity("S1", "UNIT") is None
        assert bundle.shortcode_port.resolve_entity("S1", "CITY") is None
        # 4) 隐藏/迷雾实体：整数 77、语义串、短码均不可解析
        assert bundle.shortcode_port.resolve_entity(77, "UNIT") is None
        assert bundle.shortcode_port.resolve_entity("1:77:WARRIOR", "UNIT") is None
        # 5) 跨归属同号歧义：敌方 owner=2 raw=7 与我方 owner=1 raw=7 原生整数 7 在 ANY 下不唯一
        assert bundle.shortcode_port.resolve_entity(7, "ANY") is None
        assert bundle.shortcode_port.resolve_entity("1:7", "ANY") is not None
        # 6) M2 复合串只按所属方匹配：2:7 是敌方而非我方单位
        assert bundle.shortcode_port.resolve_entity("2:7", "UNIT").entity_id == "2:7:WARRIOR"
        assert bundle.shortcode_port.resolve_entity("2:7", "UNIT").entity_kind is Kind.ENEMY_UNIT
        # 7) 错归属语义串：篡改前缀不命中我方单位，且只按真实归属精确解析
        owner_two = bundle.shortcode_port.resolve_entity("2:7:WARRIOR", "ANY")
        assert owner_two is not None
        assert owner_two.entity_id == "2:7:WARRIOR"
        assert owner_two.entity_kind is Kind.ENEMY_UNIT
        assert owner_two.short_code == "E1"
        assert bundle.shortcode_port.resolve_entity("2:7:WARRIOR", "UNIT") == owner_two
        assert bundle.shortcode_port.resolve_entity("2:7:WARRIOR", "CITY") is None
        assert bundle.shortcode_port.resolve_entity("2:7:WARRIOR", "PLAYER") is None
        assert bundle.shortcode_port.resolve_entity("1:7:ARCHER", "UNIT") is None
        assert bundle.shortcode_port.resolve_entity("1:19:ARCHER", "ANY") is None
        assert bundle.shortcode_port.resolve_entity("2:19:WARRIOR", "ANY") is None
        # 零下行：纯解析不触发 MCP
        assert wire.raw_calls == []
        # 8) A 端口读：bool、空白、错类、歧义、隐藏实体均本地拒绝且零下行
        for bad_ref in (True, " ", " U1", "C1", 77, "1:77:WARRIOR"):
            with pytest.raises(ValueError):
                await bundle.game_port.get_tactical_candidates(bad_ref)
        # 错类 C1、歧义裸整数 7、隐藏实体 77 均在本地前拒（ValueError），零下行
        assert wire.raw_calls == []
        # 9) A 端口写：反例矩阵零误写
        bad_commands = (
            # bool 伪装整数：AtomicGameCommandDTO 接受 params 中的 bool，须由写前检拒绝并零下行
            AtomicGameCommandDTO(
                command_id="bad-bool-unit-true", category=Category.UNIT_PROMOTE, mcp_tool_name=_TOOL_CITY_PROMOTE,
                params={"unit_id": True, "promotion": "PROMOTION_DRILL_1"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-bool-unit-false", category=Category.UNIT_PROMOTE, mcp_tool_name=_TOOL_CITY_PROMOTE,
                params={"unit_id": False, "promotion": "PROMOTION_DRILL_1"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-bool-city-false", category=Category.CITY_CITIZENS_AND_STATUS,
                mcp_tool_name=_TOOL_CITY_STATUS,
                params={"city_id": False, "action": "START_RAZE"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-bool-city-true", category=Category.CITY_CITIZENS_AND_STATUS,
                mcp_tool_name=_TOOL_CITY_STATUS,
                params={"city_id": True, "action": "START_RAZE"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-bool-state-true", category=Category.CITY_STATE_ACTION,
                mcp_tool_name=_TOOL_CITY_STATE,
                params={"minor_player_id": True, "action_type": "PLEDGE_PROTECTION"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-bool-state-false", category=Category.CITY_STATE_ACTION,
                mcp_tool_name=_TOOL_CITY_STATE,
                params={"minor_player_id": False, "action_type": "PLEDGE_PROTECTION"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-bool-mission-true", category=Category.UNIT_MISSION, mcp_tool_name=_TOOL_MISSION,
                params={"unit_id": True, "mission_category": "FORTIFY"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-blank", category=Category.UNIT_PROMOTE, mcp_tool_name=_TOOL_CITY_PROMOTE,
                params={"unit_id": " ", "promotion": "PROMOTION_DRILL_1"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-whitespace-ref", category=Category.UNIT_PROMOTE, mcp_tool_name=_TOOL_CITY_PROMOTE,
                params={"unit_id": " U1", "promotion": "PROMOTION_DRILL_1"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-wrong-kind", category=Category.UNIT_PROMOTE, mcp_tool_name=_TOOL_CITY_PROMOTE,
                params={"unit_id": "C1", "promotion": "PROMOTION_DRILL_1"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-ambiguous", category=Category.UNIT_PROMOTE, mcp_tool_name=_TOOL_CITY_PROMOTE,
                params={"unit_id": 7, "promotion": "PROMOTION_DRILL_1"},
            ),
            AtomicGameCommandDTO(
                command_id="bad-hidden", category=Category.UNIT_PROMOTE, mcp_tool_name=_TOOL_CITY_PROMOTE,
                params={"unit_id": 77, "promotion": "PROMOTION_DRILL_1"},
            ),
        )
        for cmd in bad_commands:
            receipt = await bundle.game_port.execute_command(cmd)
            assert receipt.ok is False
            assert receipt.side_effect_committed is False
            assert receipt.confirm_token_auto_consumed is False
            assert receipt.error_code == "INVALID_PARAMS"
            assert isinstance(receipt.error_message, str) and receipt.error_message.strip()
        # 城邦玩家槽：错类与 bool 等
        state_bad = AtomicGameCommandDTO(
            command_id="bad-state-kind", category=Category.CITY_STATE_ACTION,
            mcp_tool_name=_TOOL_CITY_STATE,
            params={"minor_player_id": "U1", "action_type": "PLEDGE_PROTECTION"},
        )
        state_receipt = await bundle.game_port.execute_command(state_bad)
        assert not state_receipt.ok and not state_receipt.side_effect_committed
        assert state_receipt.error_code == "INVALID_PARAMS"
        # 全矩阵零写下行
        assert all(name not in (_TOOL_CITY_PROMOTE, _TOOL_CITY_STATUS, _TOOL_CITY_STATE, _TOOL_MISSION)
                   for name, _ in wire.raw_calls)
        # 10) B 端口只读反例：bool、空白、错类、歧义、隐藏实体均为业务拒绝且零下行
        for bad_args in (
            {"unit_id": True},
            {"unit_id": " "},
            {"unit_id": "C1"},
            {"unit_id": 7},
            {"unit_id": 77},
        ):
            result = await bundle.readonly_tools_port.invoke_tool(
                _ROLES[0],
                ToolCallDTO(call_id="bad-read", tool_name=_TOOL_CTX, arguments=bad_args),
                game_id="game-A", turn_number=12,
            )
            assert not result.ok and not result.is_infra_fault
        # B 端口局部图工具：bool、空白、歧义、隐藏实体同样拒绝且零下行
        for bad_args in (
            {"anchor_ref": True},
            {"anchor_ref": " "},
            {"anchor_ref": "U1 ", "center_x": 3},
            {"center_x": 3, "center_y": 2, "focus_refs": [7]},
            {"center_x": 3, "center_y": 2, "focus_refs": [77]},
            {"center_x": 3, "center_y": 2, "focus_refs": ["2:77"]},
            {"center_x": 3, "center_y": 2, "focus_refs": ["U9"]},
            {"center_x": 3, "center_y": 2, "focus_refs": ["X9"]},
        ):
            result = await bundle.readonly_tools_port.invoke_tool(
                _ROLES[1],
                ToolCallDTO(call_id="bad-map", tool_name="inspect_local_map", arguments=bad_args),
                game_id="game-A", turn_number=12,
            )
            assert not result.ok and result.new_image_ref is None
        assert wire.raw_calls == []
        # 11) 失效缓存：越界坐标以外的写以外，失效后短码端口与其他实体解析被遮蔽
        #     （读档失败/写后失效在相邻用例；此处经由本地非法写后缓存应保持原样，
        #     再触发一次真实写成功后检查缓存失效）
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT").entity_id == "1:7:WARRIOR"
        wire.writes[_TOOL_CITY_STATUS] = [ok_reply({
            "executed": True, "applied": True, "city_id": 3, "action": "START_RAZE",
        })]
        ok_cmd = AtomicGameCommandDTO(
            command_id="valid-write-after", category=Category.CITY_CITIZENS_AND_STATUS,
            mcp_tool_name=_TOOL_CITY_STATUS,
            params={"city_id": "C1", "action": "START_RAZE"},
        )
        ok_receipt = await bundle.game_port.execute_command(ok_cmd)
        assert ok_receipt.ok and ok_receipt.side_effect_committed
        # 写成功后缓存已撤销：短码端口全部遮蔽、索引为空
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
        assert bundle.shortcode_port.resolve_entity("C1", "CITY") is None
        assert bundle.shortcode_port.resolve_entity("S1", "PLAYER") is None
        assert bundle.shortcode_port.resolve_entity(3, "ANY") is None
        assert bundle.shortcode_port.format_index_markdown() == ""
        # 失效 cache 下 A 端口战术查询被拒绝（需要重新同步）且零新增下行
        before_calls = len(wire.raw_calls)
        with pytest.raises(ValueError, match="同步"):
            await bundle.game_port.get_tactical_candidates("U1")
        assert len(wire.raw_calls) == before_calls
        # 失效 cache 下经公开 execute_command 执行需要解析实体的写操作：全部本地拒绝且零下行
        for stale_cmd in (
            AtomicGameCommandDTO(
                command_id="stale-cache-promote", category=Category.UNIT_PROMOTE,
                mcp_tool_name=_TOOL_CITY_PROMOTE,
                params={"unit_id": "U1", "promotion": "PROMOTION_DRILL_1"},
            ),
            AtomicGameCommandDTO(
                command_id="stale-cache-status", category=Category.CITY_CITIZENS_AND_STATUS,
                mcp_tool_name=_TOOL_CITY_STATUS,
                params={"city_id": "C1", "action": "START_RAZE"},
            ),
            AtomicGameCommandDTO(
                command_id="stale-cache-state", category=Category.CITY_STATE_ACTION,
                mcp_tool_name=_TOOL_CITY_STATE,
                params={"minor_player_id": "S1", "action_type": "PLEDGE_PROTECTION"},
            ),
        ):
            stale_receipt = await bundle.game_port.execute_command(stale_cmd)
            assert stale_receipt.ok is False
            assert stale_receipt.side_effect_committed is False
            assert stale_receipt.confirm_token_auto_consumed is False
            assert stale_receipt.error_code == "INVALID_PARAMS"
            assert isinstance(stale_receipt.error_message, str) and stale_receipt.error_message.strip()
        assert len(wire.raw_calls) == before_calls
        # 失效 cache 下直传原生整数引用同样被拒绝且零下行
        stale_raw = await bundle.game_port.execute_command(AtomicGameCommandDTO(
            command_id="stale-cache-raw-unit", category=Category.UNIT_PROMOTE,
            mcp_tool_name=_TOOL_CITY_PROMOTE,
            params={"unit_id": 7, "promotion": "PROMOTION_DRILL_1"},
        ))
        assert stale_raw.ok is False
        assert stale_raw.side_effect_committed is False
        assert stale_raw.confirm_token_auto_consumed is False
        assert stale_raw.error_code == "INVALID_PARAMS"
        assert isinstance(stale_raw.error_message, str) and stale_raw.error_message.strip()
        assert len(wire.raw_calls) == before_calls
    finally:
        await bundle.game_port.aclose()


# -----------------------------------------------------------------------------
# 五、 真实 MediaAssetStore 旧整数元数据反例（S2-E0）
# -----------------------------------------------------------------------------


async def test_layer2_t1_bundle_entities_legacy_integer_metadata_rejected_without_migration(monkeypatch, tmp_path):
    """构造真实旧整数 `entity_id` 的 `.meta.json`，验证读取报错、列举跳过且字节零改写。"""
    media_root = tmp_path / "media"
    store = MediaAssetStore(root_dir=media_root)
    viewport = MapViewportSpecDTO(
        center_x=3, center_y=2, radius=1, is_full_overview=False, zoom_scale=1.0,
        overlays=[Layer.SHORT_CODE_BADGES], width_px=160, height_px=120,
    )
    legacy_entry = ShortCodeEntryDTO(
        short_code="U1", entity_id="1:7:WARRIOR", entity_kind=Kind.OUR_UNIT,
        display_name="先锋", x=3, y=2, owner_player_id=1,
    )
    sample_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRlegacy_payload_t1_4"
    ref = await store.put_png("game-A", 12, sample_png, viewport, [legacy_entry])
    # 将落盘 `.meta.json` 的 entity_id 改写为旧版整数，构造真实旧资产形态
    meta_path = store.resolve_local_path(ref.image_ref_id).with_suffix(".meta.json")
    raw_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    raw_meta["short_codes"][0]["entity_id"] = 7
    atomic_write_json(meta_path, raw_meta)
    legacy_bytes = meta_path.read_bytes()
    legacy_sha = sha256(legacy_bytes).hexdigest()
    assert legacy_bytes != b"" and legacy_sha

    def snapshot_tree() -> dict[str, str]:
        """记录媒体根目录下全部文件的相对路径与 SHA-256，用于前后 100% 比对。"""
        result = {}
        for path in sorted(media_root.rglob("*")):
            if path.is_file():
                result[path.relative_to(media_root).as_posix()] = sha256(path.read_bytes()).hexdigest()
        return result

    before_tree = snapshot_tree()
    assert meta_path.relative_to(media_root).as_posix() in before_tree
    # 读取旧资产抛 MediaAssetNotFoundError（S2-E0），不迁移不改写
    with pytest.raises(MediaAssetNotFoundError) as error:
        await store.get_asset_meta(ref.image_ref_id)
    assert error.value.image_ref_id == ref.image_ref_id
    assert error.value.details["reason"] == "meta_file_corrupted"
    assert isinstance(error.value.__cause__, ValidationError)
    # list_turn_assets 跳过旧资产且不迁移
    assert await store.list_turn_assets("game-A", 12) == []
    assert snapshot_tree() == before_tree
    assert meta_path.read_bytes() == legacy_bytes
    assert sha256(meta_path.read_bytes()).hexdigest() == legacy_sha

    # 同一真实 MediaAssetStore 注入公开工厂：正常同步落盘新资产成功，旧资产字节仍 100% 不变
    bundle, wire, _ = await _make_bundle(monkeypatch, tmp_path / "run", store=store)
    try:
        world = ScriptSession()
        world.models[META].map_width, world.models[META].map_height = 10, 8
        world.tiles = [_friendly(7, 3, 2, "先锋")]
        wire.world = world
        context = await bundle.game_port.sync_turn_context()
        new_ref = context.overview_image_ref
        assert new_ref.image_ref_id != ref.image_ref_id
        assert meta_path.read_bytes() == legacy_bytes
        assert sha256(meta_path.read_bytes()).hexdigest() == legacy_sha
        # 新资产可正常读取元数据与列举，旧资产仍被跳过
        loaded_ref, loaded_codes = await store.get_asset_meta(new_ref.image_ref_id)
        assert loaded_ref == new_ref and loaded_codes == context.short_codes
        listed = await store.list_turn_assets("game-A", 12)
        assert listed == [new_ref]
        after_tree = snapshot_tree()
        # 原有全部文件（含旧 PNG 与旧 meta）字节 SHA-256 100% 一致，且仅新增新资产的 PNG/meta 与索引更新
        for rel_path, digest in before_tree.items():
            if rel_path == "_index.json":
                continue
            assert after_tree[rel_path] == digest, rel_path
        added_files = set(after_tree) - set(before_tree)
        assert len(added_files) == 2  # 新 PNG + 新 meta.json
        assert all(new_ref.image_ref_id in path for path in added_files)
        new_png_path = store.resolve_local_path(new_ref.image_ref_id)
        new_bytes = new_png_path.read_bytes()
        assert new_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        assert new_ref.sha256 == sha256(new_bytes).hexdigest()
        assert new_ref.byte_size == len(new_bytes)
        # 新资产 meta 中 entity_id 全部为字符串
        new_meta = json.loads(new_png_path.with_suffix(".meta.json").read_text(encoding="utf-8"))
        assert all(type(item["entity_id"]) is str for item in new_meta["short_codes"])
    finally:
        await bundle.game_port.aclose()

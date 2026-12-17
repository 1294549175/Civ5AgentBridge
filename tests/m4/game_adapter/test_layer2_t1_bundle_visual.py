"""M4-Pkg1-S3 T1-4（S3-AC-06）公开端口视觉与资产一致性离线矩阵。

做什么：
    1. 全程经公开 `create_game_adapter(config=..., asset_store=真实 MediaAssetStore)` 装配，
       真实 `PerceptionService` + 真实渲染器 + 真实落盘，仅在离线 MCP 传输边界注入脚本回包；
    2. 全景图与双角色局部图（短码锚点/坐标锚点）PNG 完整校验：魔数、`PIL.Image.open().load()`
       完整解码、尺寸与视口一致、磁盘 `byte_size`/`sha256` 一致、`get_asset_meta` 与返回引用
       及短码逐项对应；
    3. 多页全景分页（每页 <= 400 且探索格无遗漏）；`refresh_tiles=True` 局部刷新在多页第二页失败
       与 `wrap_x=True` 接缝第二窗口失败时立即止损、返回 `is_infra_fault=True` 回执，缓存与已落盘
       资产清单和字节原子不变；
    4. 同底图确定性像素差分：E/SE/SW 河边、8 种 `TacticalOverlayEnum`（含有序折返路径）、
       迷雾隐藏敌方单位/敌徽标与无数值 HUD；
    5. 摘要与存活快照血量同源；修改返回副本后存储元数据、磁盘 PNG 与再次局部查询不受污染；
       `TurnSyncContextDTO`/`ReadOnlyToolResultDTO` 序列化文本零 PNG 魔数或 Base64 原图字节。

边界说明：
    全部测试只写入仓外 `--basetemp` 的独立 `tmp_path`，不启动外部子进程或网络连接。
"""

from __future__ import annotations

from base64 import b64encode
from contextlib import asynccontextmanager
from hashlib import sha256
import json
from pathlib import Path
import re

from PIL import Image, ImageDraw
import pytest

from civ5_agent_console.orchestrator.foundation import MediaAssetStore
from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterBundle,
    McpSessionManager,
    create_game_adapter,
    parse_entity_raw_id,
)
from civ5_agent_console.orchestrator.game_adapter.perception import PerceptionServiceConfig
from civ5_agent_console.schemas.diplomacy import CityStateInfoDTO, CityStatesOverviewDTO
from civ5_agent_console.schemas.game_state import EnemyCityDTO, EnemyUnitDTO, VisibilitySummaryDTO
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.schemas.orchestrator import (
    MapViewportSpecDTO,
    TacticalOverlayEnum as Layer,
    TurnSyncContextDTO,
    ReadOnlyToolResultDTO,
)
from civ5_agent_console.schemas.world_map import ExploredTileCityDTO, ExploredTileYieldsDTO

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

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_ROLES = ("TIER1_ADVISOR", "TIER2_CHIEF")
_CENTER = {"center_x": 3, "center_y": 2}


# -----------------------------------------------------------------------------
# 一、 离线传输边界、配置与资产像素校验助手
# -----------------------------------------------------------------------------


class VisualWire(MemoryTransportHarness):
    """保留真实 MCP 内存流协议栈，仅在服务端回包边界提供脚本盘面与故障注入钩子。"""

    def __init__(self, world: ScriptSession | None = None) -> None:
        """绑定脚本盘面、下行参数记录与分页载荷钩子。"""
        super().__init__(self._reply)
        self.world = world if world is not None else ScriptSession()
        self.raw_calls: list[tuple[str, dict]] = []
        self.map_calls: list[dict] = []
        self.map_hook = None

    def _reply(self, name: str, args: dict) -> Reply:
        """按工具名记录原始下行并构造合法线格式响应，支持在分页前注入坏载荷。"""
        snapshot = json.loads(json.dumps(args, ensure_ascii=False))
        self.raw_calls.append((name, snapshot))
        if name == MAP:
            self.map_calls.append(snapshot)
            page = self.world.page({k: v for k, v in args.items() if v is not None})
            payload = page.model_dump(mode="json")
            if self.map_hook is not None:
                replaced = self.map_hook(payload, snapshot)
                if replaced is not None:
                    payload = replaced
            return ok_reply(payload)
        if name in self.world.models:
            return ok_reply(self.world.models[name].model_dump(mode="json"))
        pytest.fail(f"未预期的下行工具: {name}")

    @asynccontextmanager
    async def factory(self, config):
        """复用父类真实内存流传输上下文，保持握手与工具调用全部走生产协议。"""
        async with super().factory(config) as streams:
            yield streams


def _overview_viewport() -> MapViewportSpecDTO:
    """构造小尺寸全景视口，兼顾真实解码校验与批量图像差分效率。"""
    return MapViewportSpecDTO(
        is_full_overview=True, center_x=0, center_y=0, radius=0, zoom_scale=1.0,
        overlays=[Layer.BORDER_AND_FOG, Layer.SHORT_CODE_BADGES], width_px=384, height_px=256,
    )


def _perception_config(*, page_size: int = 50) -> PerceptionServiceConfig:
    """构造带显式分页与全景视口的真实感知配置。"""
    return PerceptionServiceConfig(page_size=page_size, overview_viewport=_overview_viewport())


async def _make_bundle(monkeypatch, root: Path, *, page_size: int = 50, world=None):
    """经公开工厂构造真实 bundle 与真实 MediaAssetStore，仅替换管理器传输工厂。"""
    root.mkdir(parents=True, exist_ok=True)
    media_root = root / "media"
    store = MediaAssetStore(root_dir=media_root)
    wire = VisualWire(world)
    bundle = create_game_adapter(
        config=build_config(default_call_timeout_sec=10.0, close_timeout_sec=10.0),
        asset_store=store,
        perception_config=_perception_config(page_size=page_size),
    )
    manager = bundle.game_port._state._session
    assert type(manager) is McpSessionManager
    monkeypatch.setattr(manager, "_transport_factory", wire.factory)
    return bundle, wire, store


async def _check_png(store: MediaAssetStore, ref, expected_codes, *, exact: bool = True) -> bytes:
    """校验磁盘 PNG 魔数、PIL 完整解码、尺寸/摘要/字节数及存储元数据对应，返回 RGBA 像素。"""
    path = store.resolve_local_path(ref.image_ref_id)
    raw = path.read_bytes()
    assert raw.startswith(_PNG_MAGIC)
    assert ref.byte_size == len(raw) and ref.byte_size > 8
    assert ref.sha256 == sha256(raw).hexdigest() and len(ref.sha256) == 64
    with Image.open(path) as image:
        image.load()
        assert image.format == "PNG"
        assert image.size == (ref.viewport.width_px, ref.viewport.height_px)
        pixels = image.convert("RGBA").tobytes()
    assert len(pixels) == ref.viewport.width_px * ref.viewport.height_px * 4
    meta_ref, meta_codes = await store.get_asset_meta(ref.image_ref_id)
    assert meta_ref == ref
    if exact:
        assert [code.model_dump(mode="json") for code in meta_codes] == [
            code.model_dump(mode="json") for code in expected_codes
        ]
    else:
        # 全景索引可能含未入画实体：落盘元数据短码必须是索引子集且逐项字段一致
        by_code = {entry.short_code: entry for entry in expected_codes}
        assert meta_codes, "落盘元数据必须至少包含一条实际授权短码"
        for code in meta_codes:
            assert code == by_code[code.short_code]
            assert parse_entity_raw_id(code) == parse_entity_raw_id(by_code[code.short_code])
    return pixels


def _tree_digest(media_root: Path) -> dict[str, str]:
    """记录媒体根目录下全部文件的相对路径与 SHA-256，用于原子性前后逐字节比对。"""
    return {
        path.relative_to(media_root).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in sorted(media_root.rglob("*")) if path.is_file()
    }


def _base_world(*, map_width: int = 6, map_height: int = 5) -> ScriptSession:
    """构造含五类可见实体、资源/产出、迷雾格与归属边界的标准视觉盘面。"""
    world = ScriptSession()
    world.models[META].map_width = map_width
    world.models[META].map_height = map_height
    enemy = EnemyUnitDTO(
        enemy_id="2:19", owner_id=2, owner_name="私密归属", unit_type="UNIT_ARCHER",
        x=4, y=2, hp=60, combat_str=5, ranged_str=7,
    )
    world.models[OVERVIEW].visible_enemies = [enemy]
    world.models[INTEL].visibility = VisibilitySummaryDTO(visible_enemies=[enemy])
    friendly = _tile(3, 2, owner_id=1, friendly_unit_id=7, friendly_units=_friendly(7, 3, 2, "先锋").friendly_units)
    world.tiles = [
        friendly,
        _tile(4, 2, owner_id=2, enemy_unit=enemy, enemy_units=[enemy]),
        _tile(2, 2, owner_id=1, city=ExploredTileCityDTO(
            city_id=3, owner_id=1, name="罗马", pop=4, hp=180, max_hp=200,
        )),
        _tile(
            3, 1, owner_id=1, resource_type="RESOURCE_IRON", resource_count=3,
            yields=ExploredTileYieldsDTO(food=2, production=1),
        ),
        _tile(3, 3, owner_id=1),
        _tile(2, 1, fog=True, owner_id=1),
        _tile(2, 3, owner_id=1),
    ]
    return world


def _inspect(bundle: GameAdapterBundle, arguments: dict, *, role: str, game_id: str = "game-A", turn: int = 12):
    """经公开 B 端口调用 `inspect_local_map` 并携带显式身份与回合。"""
    return bundle.readonly_tools_port.invoke_tool(
        role,
        ToolCallDTO(call_id="visual-inspect", tool_name="inspect_local_map", arguments=arguments),
        game_id=game_id, turn_number=turn,
    )


# -----------------------------------------------------------------------------
# 二、 全景图与双角色局部图 PNG 真实解码与元数据对应
# -----------------------------------------------------------------------------


async def test_layer2_t1_bundle_visual_overview_and_local_png_metadata_match(monkeypatch, tmp_path):
    """全景与双角色局部图（短码/坐标锚点）PNG 真实解码、尺寸与存储元数据逐项对应。"""
    bundle, wire, store = await _make_bundle(monkeypatch, tmp_path, world=_base_world())
    try:
        context = await bundle.game_port.sync_turn_context()
        assert isinstance(context, TurnSyncContextDTO)
        assert (context.game_id, context.turn_number) == ("game-A", 12)
        overview_ref = context.overview_image_ref
        assert overview_ref.viewport == _overview_viewport()
        overview_pixels = await _check_png(store, overview_ref, context.short_codes, exact=False)
        assert len(overview_pixels) == 384 * 256 * 4

        # 角色一：短码锚点
        wire.raw_calls.clear()
        by_code = await _inspect(
            bundle, {"anchor_ref": "U1", "radius": 1, "zoom_scale": 1.0, "overlays": ["SHORT_CODE_BADGES"]},
            role=_ROLES[0],
        )
        assert by_code.ok and not by_code.is_infra_fault and by_code.fault is None
        assert isinstance(by_code.new_image_ref.viewport, MapViewportSpecDTO)
        assert (by_code.new_image_ref.viewport.center_x, by_code.new_image_ref.viewport.center_y) == (3, 2)
        assert by_code.new_image_ref.viewport.radius == 1
        assert by_code.new_image_ref.viewport.is_full_overview is False
        assert by_code.new_image_ref.viewport.overlays == [Layer.SHORT_CODE_BADGES]
        assert (by_code.new_image_ref.game_id, by_code.new_image_ref.turn_number) == ("game-A", 12)
        by_code_pixels = await _check_png(store, by_code.new_image_ref, by_code.local_short_codes)
        code_set = {entry.short_code for entry in by_code.local_short_codes}
        assert {"U1", "E1", "C1"} <= code_set
        # 局部短码与当前上下文索引用同一语义，逐项一致
        context_by_code = {entry.short_code: entry for entry in context.short_codes}
        for entry in by_code.local_short_codes:
            assert entry == context_by_code[entry.short_code]

        # 角色二：坐标锚点（同一中心与参数应产生等价图像与等价短码）
        by_coord = await _inspect(
            bundle, {**_CENTER, "radius": 1, "zoom_scale": 1.0, "overlays": ["SHORT_CODE_BADGES"]},
            role=_ROLES[1],
        )
        assert by_coord.ok and not by_coord.is_infra_fault and by_coord.fault is None
        assert by_coord.new_image_ref.game_id == "game-A"
        assert (by_coord.new_image_ref.viewport.center_x, by_coord.new_image_ref.viewport.center_y) == (3, 2)
        by_coord_pixels = await _check_png(store, by_coord.new_image_ref, by_coord.local_short_codes)
        assert by_coord.local_short_codes == by_code.local_short_codes
        assert by_coord.content_text == by_code.content_text
        assert by_coord_pixels == by_code_pixels
        # 两角色局部图与全景图均落盘独立资产，画面不同且元数据各自可读
        assert len({overview_ref.image_ref_id, by_code.new_image_ref.image_ref_id,
                    by_coord.new_image_ref.image_ref_id}) == 3
        assert by_code_pixels != overview_pixels
        listed = await store.list_turn_assets("game-A", 12)
        assert len(listed) == 3
        # 局部查看为纯缓存重绘，不触发任何新的地图下行
        assert wire.raw_calls == []
    finally:
        await bundle.game_port.aclose()


# -----------------------------------------------------------------------------
# 三、 多页分页与局部刷新失败原子性
# -----------------------------------------------------------------------------


async def test_layer2_t1_bundle_visual_multipage_overview_covers_all_tiles(monkeypatch, tmp_path):
    """超过一页的全景分页：每页 <= 400、按页拉齐且所有探索格无遗漏。"""
    world = ScriptSession()
    world.models[META].map_width, world.models[META].map_height = 4, 3
    world.tiles = [_tile(x, y) for y in range(3) for x in range(4)]
    assert len(world.tiles) == 12
    bundle, wire, store = await _make_bundle(monkeypatch, tmp_path, page_size=2, world=world)
    try:
        context = await bundle.game_port.sync_turn_context()
        pages = wire.map_calls
        assert len(pages) == 6  # 12 格 / 每页 2 格
        assert [page["page"] for page in pages] == [1, 2, 3, 4, 5, 6]
        assert all(page["page_size"] <= 400 and page["page_size"] == 2 for page in pages)
        assert all("x1" not in page for page in pages)
        cache = bundle.game_port._state.perception.cache
        assert cache is not None
        assert set(cache.tiles) == {(x, y) for y in range(3) for x in range(4)}
        assert len(cache.tiles) == 12
        await _check_png(store, context.overview_image_ref, context.short_codes)
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_bundle_visual_local_refresh_second_page_failure_is_atomic(monkeypatch, tmp_path):
    """多页局部刷新第二页失败时立即止损，回执为基础设施故障且缓存与资产原子不变。"""
    world = ScriptSession()
    world.models[META].map_width, world.models[META].map_height = 6, 5
    world.tiles = [
        _tile(2, 1), _tile(3, 1), _tile(4, 1), _tile(2, 2), _friendly(7, 3, 2, "先锋"),
    ]
    bundle, wire, store = await _make_bundle(monkeypatch, tmp_path, page_size=2, world=world)
    try:
        await bundle.game_port.sync_turn_context()
        media_root = tmp_path / "media"
        before_tree = _tree_digest(media_root)
        before_assets = [ref.image_ref_id for ref in await store.list_turn_assets("game-A", 12)]
        before_cache = bundle.game_port._state.perception.cache
        assert before_cache is not None
        wire.map_calls.clear()
        injected_page1_tiles: list[dict] = []

        def corrupt_second_rect_page(payload, args):
            """向局部矩形窗口第 1 页注入可观察的合法地块变更，再仅破坏第 2 页页码。"""
            if "x1" in args and args["page"] == 1:
                for tile in payload["tiles"]:
                    tile.update({
                        "terrain": "TERRAIN_DESERT", "feature": "FEATURE_FOREST",
                        "improvement": "IMPROVEMENT_MINE", "owner_id": 2, "is_hills": True,
                    })
                injected_page1_tiles.extend(dict(tile) for tile in payload["tiles"])
                return payload
            if "x1" in args and args["x1"] == 2 and args["page"] == 2:
                payload["page"] = 1
                return payload
            return None

        wire.map_hook = corrupt_second_rect_page
        result = await _inspect(
            bundle, {**_CENTER, "radius": 1, "refresh_tiles": True, "overlays": ["SHORT_CODE_BADGES"]},
            role=_ROLES[0],
        )
        # 前置第 1 页确已返回合法但显著不同的地块事实（2 格），足以令误提交被检出
        assert [(t["x"], t["y"]) for t in injected_page1_tiles] == [(2, 1), (3, 1)]
        assert all(
            (t["terrain"], t["feature"], t["improvement"], t["owner_id"], t["is_hills"])
            == ("TERRAIN_DESERT", "FEATURE_FOREST", "IMPROVEMENT_MINE", 2, True)
            for t in injected_page1_tiles
        )
        # 立即止损：窗口 5 格/每页 2 格共 3 页，但在第 2 页失败后不再请求第 3 页
        rect_calls = [call for call in wire.map_calls if "x1" in call]
        assert [(c["page"], c["page_size"], (c["x1"], c["y1"], c["x2"], c["y2"])) for c in rect_calls] == [
            (1, 2, (2, 1, 4, 3)),
            (2, 2, (2, 1, 4, 3)),
        ]
        assert result.ok is False and result.is_infra_fault is True
        assert result.fault is not None and result.fault.code
        assert result.new_image_ref is None and result.local_short_codes == []
        # 缓存与已落盘资产清单/字节保持原子不变（零新增资产）
        assert bundle.game_port._state.perception.cache == before_cache
        final_cache = bundle.game_port._state.perception.cache
        assert final_cache is not None
        # 最终缓存地块内容精确等于刷新前旧缓存，不含前置页注入的任何变更值
        assert dict(final_cache.tiles) == dict(before_cache.tiles)
        for coord in ((2, 1), (3, 1)):
            old_tile = before_cache.tiles[coord]
            final_tile = final_cache.tiles[coord]
            assert final_tile == old_tile
            assert (old_tile.terrain, old_tile.feature, old_tile.improvement, old_tile.owner_id, old_tile.is_hills) == (
                "TERRAIN_GRASS", None, None, -1, False,
            )
            assert (final_tile.terrain, final_tile.feature, final_tile.improvement, final_tile.owner_id, final_tile.is_hills) == (
                "TERRAIN_GRASS", None, None, -1, False,
            )
            assert final_tile.model_dump(mode="json") == old_tile.model_dump(mode="json")
        assert all(
            tile.terrain != "TERRAIN_DESERT" and tile.improvement != "IMPROVEMENT_MINE" and tile.owner_id != 2
            for tile in final_cache.tiles.values()
        )
        assert [ref.image_ref_id for ref in await store.list_turn_assets("game-A", 12)] == before_assets
        assert _tree_digest(media_root) == before_tree
    finally:
        await bundle.game_port.aclose()


async def test_layer2_t1_bundle_visual_wrap_seam_second_window_failure_is_atomic(monkeypatch, tmp_path):
    """`wrap_x=True` 跨接缝刷新第二窗口失败时，第一窗口拉取结果也不得提交，零新增资产。"""
    world = ScriptSession()
    world.models[META].map_width, world.models[META].map_height = 6, 5
    world.models[META].is_wrap_x = True
    world.tiles = [
        _tile(5, 1), _friendly(7, 5, 2, "先锋"), _tile(5, 3),   # 第一窗口 (5,1)-(5,3) 共 3 格 → 2 页
        _tile(0, 1), _tile(1, 1), _tile(0, 2),                 # 第二窗口 (0,1)-(1,3) 共 3 格 → 2 页
    ]
    bundle, wire, store = await _make_bundle(monkeypatch, tmp_path, page_size=2, world=world)
    try:
        await bundle.game_port.sync_turn_context()
        media_root = tmp_path / "media"
        before_tree = _tree_digest(media_root)
        before_assets = [ref.image_ref_id for ref in await store.list_turn_assets("game-A", 12)]
        before_cache = bundle.game_port._state.perception.cache
        assert before_cache is not None
        wire.map_calls.clear()
        injected_window1_tiles: list[dict] = []

        def corrupt_second_window_page(payload, args):
            """向第一窗格第 1 页注入可观察的合法地块变更，仅在第二段窗口 (x1=0) 第 2 页注入坏页码。"""
            if "x1" in args and args["x1"] == 5 and args["page"] == 1:
                for tile in payload["tiles"]:
                    tile.update({
                        "terrain": "TERRAIN_DESERT", "feature": "FEATURE_FOREST",
                        "improvement": "IMPROVEMENT_MINE", "owner_id": 2, "is_hills": True,
                    })
                injected_window1_tiles.extend(dict(tile) for tile in payload["tiles"])
                return payload
            if "x1" in args and args["x1"] == 0 and args["page"] == 2:
                payload["page"] = 1
                return payload
            return None

        wire.map_hook = corrupt_second_window_page
        result = await _inspect(
            bundle, {"center_x": 0, "center_y": 2, "radius": 1, "refresh_tiles": True,
                     "overlays": ["SHORT_CODE_BADGES"]},
            role=_ROLES[1],
        )
        # 第一窗口第 1 页（(5,1),(5,2) 两格）确已返回合法但显著不同的地块事实
        assert [(t["x"], t["y"]) for t in injected_window1_tiles] == [(5, 1), (5, 2)]
        assert all(
            (t["terrain"], t["feature"], t["improvement"], t["owner_id"], t["is_hills"])
            == ("TERRAIN_DESERT", "FEATURE_FOREST", "IMPROVEMENT_MINE", 2, True)
            for t in injected_window1_tiles
        )
        rect_calls = [call for call in wire.map_calls if "x1" in call]
        assert [(c["page"], (c["x1"], c["y1"], c["x2"], c["y2"])) for c in rect_calls] == [
            (1, (5, 1, 5, 3)),
            (2, (5, 1, 5, 3)),
            (1, (0, 1, 1, 3)),
            (2, (0, 1, 1, 3)),
        ]
        assert result.ok is False and result.is_infra_fault is True
        assert result.fault is not None and result.fault.code
        assert result.new_image_ref is None
        assert bundle.game_port._state.perception.cache == before_cache
        final_cache = bundle.game_port._state.perception.cache
        assert final_cache is not None
        # 最终缓存地块内容精确等于刷新前旧缓存，不含第一窗口前置页注入的任何变更值
        assert dict(final_cache.tiles) == dict(before_cache.tiles)
        for coord in ((5, 1), (5, 2)):
            old_tile = before_cache.tiles[coord]
            final_tile = final_cache.tiles[coord]
            assert final_tile == old_tile
            assert (old_tile.terrain, old_tile.feature, old_tile.improvement, old_tile.owner_id, old_tile.is_hills) == (
                "TERRAIN_GRASS", None, None, -1, False,
            )
            assert (final_tile.terrain, final_tile.feature, final_tile.improvement, final_tile.owner_id, final_tile.is_hills) == (
                "TERRAIN_GRASS", None, None, -1, False,
            )
            assert final_tile.model_dump(mode="json") == old_tile.model_dump(mode="json")
        assert all(
            tile.terrain != "TERRAIN_DESERT" and tile.improvement != "IMPROVEMENT_MINE" and tile.owner_id != 2
            for tile in final_cache.tiles.values()
        )
        assert [ref.image_ref_id for ref in await store.list_turn_assets("game-A", 12)] == before_assets
        assert _tree_digest(media_root) == before_tree
    finally:
        await bundle.game_port.aclose()


# -----------------------------------------------------------------------------
# 四、 河边、八种战术图层、迷雾隐藏实体与无数值 HUD 像素差分
# -----------------------------------------------------------------------------


@pytest.mark.parametrize("edge", ["E", "SE", "SW"], ids=["edge-e", "edge-se", "edge-sw"])
async def test_layer2_t1_bundle_visual_river_edges_change_pixels(monkeypatch, tmp_path, edge):
    """含 E/SE/SW 规范河边与无河边同底图经公开局部图渲染存在确定性像素差异。"""
    world = ScriptSession()
    world.models[META].map_width, world.models[META].map_height = 6, 5
    world.tiles = [_tile(3, 2)]
    bundle, _, store = await _make_bundle(monkeypatch, tmp_path, world=world)
    try:
        await bundle.game_port.sync_turn_context()
        base = await _inspect(bundle, {**_CENTER, "radius": 1, "overlays": []}, role=_ROLES[0])
        assert base.ok
        base_pixels = await _check_png(store, base.new_image_ref, base.local_short_codes)
        # 仅中心格增加指定规范河边，其余底图事实完全一致
        world.tiles = [_tile(3, 2, has_river=True, river_edges=[edge])]
        await bundle.game_port.sync_turn_context()
        river = await _inspect(bundle, {**_CENTER, "radius": 1, "overlays": []}, role=_ROLES[0])
        assert river.ok
        river_pixels = await _check_png(store, river.new_image_ref, river.local_short_codes)
        assert base.new_image_ref.image_ref_id != river.new_image_ref.image_ref_id
        assert len(base_pixels) == len(river_pixels)
        assert base_pixels != river_pixels
        # 确定性复核：同一事实再次渲染得到完全一致像素
        repeat = await _inspect(bundle, {**_CENTER, "radius": 1, "overlays": []}, role=_ROLES[0])
        assert repeat.ok
        assert await _check_png(store, repeat.new_image_ref, repeat.local_short_codes) == river_pixels
    finally:
        await bundle.game_port.aclose()


@pytest.mark.parametrize("layer", list(Layer), ids=[f"layer-{layer.value.lower()}" for layer in Layer])
async def test_layer2_t1_bundle_visual_each_tactical_overlay_changes_pixels(monkeypatch, tmp_path, layer):
    """逐一叠加 8 种 TacticalOverlayEnum（含多点有序折返路径），每层与无叠加同底图存在确定性差异。"""
    world = _base_world()
    world.tiles = [
        tile.model_copy(update={"owner_id": 1}) if (tile.x, tile.y) == (3, 3) else tile
        for tile in world.tiles
    ]
    bundle, _, store = await _make_bundle(monkeypatch, tmp_path / layer.value, world=world)
    try:
        await bundle.game_port.sync_turn_context()
        rich_arguments = {
            **_CENTER,
            "radius": 1,
            "focus_refs": ["U1"],
            "threat_coords": [[3, 1]],
            "range_coords": [[4, 2]],
            "reachable_coords": [[3, 3]],
            "path_coords": [[3, 2], [4, 2], [3, 2], [3, 1]],
            "zoc_coords": [[2, 2]],
            "focus_coords": [[3, 2]],
        }
        plain = await _inspect(bundle, {**rich_arguments, "overlays": []}, role=_ROLES[0])
        assert plain.ok, plain.content_text
        plain_pixels = await _check_png(store, plain.new_image_ref, plain.local_short_codes)
        overlaid = await _inspect(bundle, {**rich_arguments, "overlays": [layer.value]}, role=_ROLES[0])
        assert overlaid.ok, overlaid.content_text
        overlaid_pixels = await _check_png(store, overlaid.new_image_ref, overlaid.local_short_codes)
        assert overlaid.new_image_ref.viewport.overlays == [layer]
        assert overlaid.new_image_ref.image_ref_id != plain.new_image_ref.image_ref_id
        assert plain_pixels != overlaid_pixels
        # 确定性复核：同一图层事实重绘像素完全一致
        repeat = await _inspect(bundle, {**rich_arguments, "overlays": [layer.value]}, role=_ROLES[1])
        assert repeat.ok
        assert await _check_png(store, repeat.new_image_ref, repeat.local_short_codes) == overlaid_pixels
    finally:
        await bundle.game_port.aclose()


_FOG_CAPITAL = (2, 1)
_FOG_TERRITORY = (3, 1)
_UNSEEN_PLOT = (5, 4)


def _fog_world(*, contaminated: bool) -> ScriptSession:
    """构造干净/污染对照盘面：已遇城邦首都与领土均位于迷雾格，污染对照组额外在迷雾格与
    未见格注入隐藏敌我单位、城邦单位、迷雾城邦城市与未见城邦摘要及未遇盟友真名。"""
    secrets = (
        "HIDDEN_OUR_SENTINEL", "HIDDEN_ENEMY_SENTINEL", "UNMET_ALLY_SENTINEL",
        "HIDDEN_CS_CITY_SENTINEL", "HIDDEN_CS_UNIT_SENTINEL", "HIDDEN_UNSEEN_CS_SENTINEL",
    )
    world = ScriptSession()
    world.models[META].map_width, world.models[META].map_height = 6, 5
    enemy = EnemyUnitDTO(
        enemy_id="2:19", owner_id=2, owner_name="私密归属", unit_type="UNIT_ARCHER",
        x=4, y=2, hp=60, combat_str=5, ranged_str=7,
    )
    world.models[OVERVIEW].visible_enemies = [enemy]
    world.models[INTEL].visibility = VisibilitySummaryDTO(visible_enemies=[enemy])
    capital_tile = _tile(*_FOG_CAPITAL, fog=True, owner_id=27)
    territory_tile = _tile(*_FOG_TERRITORY, fog=True, owner_id=27)
    if contaminated:
        hidden_enemy = EnemyUnitDTO(
            enemy_id="2:77", owner_id=2, owner_name="私密归属", unit_type="UNIT_" + secrets[1],
            x=_FOG_CAPITAL[0], y=_FOG_CAPITAL[1], hp=55, combat_str=4, ranged_str=3,
        )
        hidden_friendly = _friendly(777, *_FOG_CAPITAL, name=secrets[0])
        hidden_cs_unit = EnemyUnitDTO(
            enemy_id="27:78", owner_id=27, owner_name="私密归属", unit_type="UNIT_" + secrets[4],
            x=_FOG_CAPITAL[0], y=_FOG_CAPITAL[1], hp=55, combat_str=4, ranged_str=3,
        )
        capital_tile = _tile(
            *_FOG_CAPITAL, fog=True, owner_id=27,
            friendly_unit_id=777, friendly_units=hidden_friendly.friendly_units,
            enemy_unit=hidden_enemy, enemy_units=[hidden_enemy, hidden_cs_unit],
        )
        world.models[OVERVIEW].our_units.append(
            world.models[OVERVIEW].our_units[0].model_copy(
                update={"unit_id": 777, "name": secrets[0], "x": _FOG_CAPITAL[0], "y": _FOG_CAPITAL[1]},
            ),
        )
        world.models[OVERVIEW].visible_enemies.append(hidden_enemy)
        hidden_city = ExploredTileCityDTO(
            city_id=99, owner_id=27, name=secrets[3], pop=3, hp=100, max_hp=200,
            is_capital=True, in_fog=True,
        )
        hidden_cs_enemy = EnemyUnitDTO(
            enemy_id="27:79", owner_id=27, owner_name="私密归属", unit_type="UNIT_" + secrets[4],
            x=_FOG_TERRITORY[0], y=_FOG_TERRITORY[1], hp=50, combat_str=3, ranged_str=0,
        )
        territory_tile = _tile(
            *_FOG_TERRITORY, fog=True, owner_id=27,
            city=hidden_city, enemy_unit=hidden_cs_enemy, enemy_units=[hidden_cs_enemy],
        )
        unseen_city = EnemyCityDTO(
            city_id="28:99", owner_id=28, owner_name=secrets[5], name=secrets[5],
            is_minor_civ=True, x=_UNSEEN_PLOT[0], y=_UNSEEN_PLOT[1], hp=100, pop=3, in_fog=True,
        )
        world.models[INTEL].visibility = VisibilitySummaryDTO(
            visible_enemies=list(world.models[OVERVIEW].visible_enemies),
            visible_enemy_cities=[unseen_city],
        )
    world.models[STATES] = CityStatesOverviewDTO(
        turn=12, active_player=1, met_city_state_count=1,
        city_states=[
            CityStateInfoDTO(
                player_id=27, team_id=27, name="日内瓦",
                capital_x=_FOG_CAPITAL[0], capital_y=_FOG_CAPITAL[1], trait="CULTURED",
                ally_player_id=5, ally_is_unmet=True, ally_name=secrets[2] if contaminated else "UNMET",
            ),
        ],
    )
    world.tiles = [
        _tile(3, 2, owner_id=1, friendly_unit_id=7, friendly_units=_friendly(7, 3, 2, "先锋").friendly_units),
        _tile(4, 2, owner_id=2, enemy_unit=enemy, enemy_units=[enemy]),
        _tile(2, 2, owner_id=1, city=ExploredTileCityDTO(
            city_id=3, owner_id=1, name="罗马", pop=4, hp=180, max_hp=200,
        )),
        capital_tile,
        territory_tile,
    ]
    return world


async def test_layer2_t1_bundle_visual_fog_hidden_enemy_and_badge_never_leak(monkeypatch, tmp_path):
    """迷雾格城邦首都/领土与未见格隐藏实体对照：全景/局部解码像素 100% 一致且描述/表/存活快照零泄漏。"""
    secrets = (
        "HIDDEN_OUR_SENTINEL", "HIDDEN_ENEMY_SENTINEL", "UNMET_ALLY_SENTINEL",
        "HIDDEN_CS_CITY_SENTINEL", "HIDDEN_CS_UNIT_SENTINEL", "HIDDEN_UNSEEN_CS_SENTINEL",
    )
    clean_bundle, _, clean_store = await _make_bundle(
        monkeypatch, tmp_path / "clean", world=_fog_world(contaminated=False),
    )
    dirty_bundle, _, dirty_store = await _make_bundle(
        monkeypatch, tmp_path / "dirty", world=_fog_world(contaminated=True),
    )
    try:
        clean_ctx = await clean_bundle.game_port.sync_turn_context()
        dirty_ctx = await dirty_bundle.game_port.sync_turn_context()
        # 城邦首都与城邦领土均位于 REVEALED_FOG 迷雾格；未见格不在探索缓存内
        clean_cache = clean_bundle.game_port._state.perception.cache
        dirty_cache = dirty_bundle.game_port._state.perception.cache
        assert clean_cache is not None and dirty_cache is not None
        for cache in (clean_cache, dirty_cache):
            for coord in (_FOG_CAPITAL, _FOG_TERRITORY):
                tile = cache.tiles[coord]
                assert tile.visibility == "REVEALED_FOG"
                assert not {"friendly_unit_id", "friendly_units", "enemy_unit", "enemy_units"} & tile.model_fields_set
                assert tile.friendly_unit_id is tile.friendly_units is tile.enemy_unit is tile.enemy_units is None
            assert _UNSEEN_PLOT not in cache.tiles
        # 干净对照在迷雾格上无隐藏单位与城邦城市徽标；污染对照仅多出被净化屏蔽的隐藏城邦事实
        clean_territory = clean_cache.tiles[_FOG_TERRITORY]
        assert clean_territory.city is None
        assert dirty_cache.tiles[_FOG_CAPITAL].city is None
        dirty_territory_city = dirty_cache.tiles[_FOG_TERRITORY].city
        assert dirty_territory_city is not None and dirty_territory_city.owner_id == 27
        # 活跃短码表只含已遇城邦 S1 位于迷雾首都，绝不含隐藏城邦/隐藏单位/未见城邦
        assert clean_ctx.short_code_table_md == dirty_ctx.short_code_table_md
        assert "S1 | CITY_STATE | CUL:27(?) | 日内瓦 | 2,1" in dirty_ctx.short_code_table_md
        assert {entry.short_code for entry in dirty_ctx.short_codes} == {"U1", "E1", "C1", "S1"}
        assert dirty_ctx.short_codes == clean_ctx.short_codes
        assert dirty_ctx.survival_snapshot == clean_ctx.survival_snapshot
        assert dirty_ctx.scalar_digest == clean_ctx.scalar_digest
        assert {entry.short_code[0] for entry in dirty_ctx.short_codes} <= {"U", "E", "C", "S"}
        clean_overview = await _check_png(
            clean_store, clean_ctx.overview_image_ref, clean_ctx.short_codes, exact=False,
        )
        dirty_overview = await _check_png(
            dirty_store, dirty_ctx.overview_image_ref, dirty_ctx.short_codes, exact=False,
        )
        assert dirty_overview == clean_overview

        arguments = {**_CENTER, "radius": 1, "overlays": ["BORDER_AND_FOG", "SHORT_CODE_BADGES"]}
        clean_local = await _inspect(clean_bundle, arguments, role=_ROLES[0])
        dirty_local = await _inspect(dirty_bundle, arguments, role=_ROLES[0])
        assert clean_local.ok and dirty_local.ok
        clean_pixels = await _check_png(clean_store, clean_local.new_image_ref, clean_local.local_short_codes)
        dirty_pixels = await _check_png(dirty_store, dirty_local.new_image_ref, dirty_local.local_short_codes)
        assert dirty_pixels == clean_pixels
        assert dirty_local.content_text == clean_local.content_text
        assert dirty_local.local_short_codes == clean_local.local_short_codes
        # 局部视口覆盖迷雾首都与迷雾城邦领土，但局部短码仅含可见实体 U1/E1/C1
        assert {(e.x, e.y) for e in clean_local.local_short_codes if e.entity_kind.value == "CITY_STATE"} == set()
        assert {e.short_code for e in dirty_local.local_short_codes} == {"U1", "E1", "C1"}
        # 零泄漏扫描：视图描述(content_text)、短码索引表、标量摘要、存活快照与局部短码均无隐藏真名/隐藏编号
        view_description = dirty_local.content_text
        short_code_table_md = dirty_ctx.short_code_table_md
        survival_snapshot_json = json.dumps(
            [item.model_dump(mode="json") for item in dirty_ctx.survival_snapshot], ensure_ascii=False,
        )
        scanned = "\n".join((
            short_code_table_md, dirty_ctx.scalar_digest, view_description, survival_snapshot_json,
            json.dumps([item.model_dump(mode="json") for item in dirty_local.local_short_codes], ensure_ascii=False),
        ))
        for secret in secrets:
            assert secret not in scanned, secret
            assert secret not in short_code_table_md, secret
            assert secret not in view_description, secret
            assert secret not in survival_snapshot_json, secret
            assert secret not in dirty_ctx.scalar_digest, secret
        for token in ("777", "2:77", "27:78", "27:79", "27:99", "28:99", "UNK:28", "S2"):
            assert token not in short_code_table_md, token
            assert token not in view_description, token
            assert token not in survival_snapshot_json, token
        assert {entry.short_code for entry in dirty_local.local_short_codes} == {"U1", "E1", "C1"}
        # 隐藏敌我单位与未见城邦均未进入活跃索引
        assert dirty_bundle.shortcode_port.resolve_entity("E2", "UNIT") is None
        assert dirty_bundle.shortcode_port.resolve_entity(77, "UNIT") is None
        assert dirty_bundle.shortcode_port.resolve_entity(78, "UNIT") is None
        assert dirty_bundle.shortcode_port.resolve_entity(79, "UNIT") is None
        assert dirty_bundle.shortcode_port.resolve_entity(99, "CITY") is None
        assert dirty_bundle.shortcode_port.resolve_entity("S2", "PLAYER") is None
        assert dirty_bundle.shortcode_port.resolve_entity(28, "PLAYER") is None
        assert dirty_bundle.shortcode_port.resolve_entity("S1", "PLAYER") == dirty_ctx.short_codes[-1]
    finally:
        await clean_bundle.game_port.aclose()
        await dirty_bundle.game_port.aclose()


async def test_layer2_t1_bundle_visual_no_global_numeric_hud(monkeypatch, tmp_path):
    """仅变更经济标量时摘要随之变化，而渲染文本调用与全景像素完全一致（无数值 HUD）。"""
    world = _base_world()
    bundle, _, store = await _make_bundle(monkeypatch, tmp_path, world=world)
    texts: list[str] = []
    original_text = ImageDraw.ImageDraw.text

    def record_text(draw, xy, text, *args, **kwargs):
        """保留真实绘制，旁听并记录每次渲染的文本调用内容。"""
        texts.append(text)
        return original_text(draw, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record_text)
    try:
        world.models[INTEL].economy.gold = 1357
        first = await bundle.game_port.sync_turn_context()
        first_texts = list(texts)
        texts.clear()
        first_pixels = await _check_png(store, first.overview_image_ref, first.short_codes)

        world.models[INTEL].economy.gold = 8642
        second = await bundle.game_port.sync_turn_context()
        second_texts = list(texts)
        second_pixels = await _check_png(store, second.overview_image_ref, second.short_codes)

        assert "1357" in first.scalar_digest and "8642" in second.scalar_digest
        assert first.scalar_digest.replace("1357", "8642") == second.scalar_digest
        assert first.scalar_digest != second.scalar_digest
        assert first_pixels == second_pixels
        assert first_texts == second_texts and first_texts
        # 所有绘制文本仅为地图坐标刻度或短码徽标，绝不含全局数值 HUD
        for text in first_texts:
            assert re.fullmatch(r"\(\d+,\d+\)", text) or re.fullmatch(r"[UECXS]\d+", text), text
            assert "1357" not in text and "8642" not in text
    finally:
        await bundle.game_port.aclose()


# -----------------------------------------------------------------------------
# 五、 摘要血量同源、副本隔离与外部 DTO 零原图字节
# -----------------------------------------------------------------------------


async def test_layer2_t1_bundle_visual_digest_health_snapshot_isolation_and_no_png_bytes(monkeypatch, tmp_path):
    """摘要与存活快照血量同源；修改返回副本不污染存储与后续查询；外部 DTO 零原图字节。"""
    world = _base_world()
    friendly = world.models[OVERVIEW].our_units[0].model_copy(
        update={"hp": 73, "max_hp": 100},
    )
    second = friendly.model_copy(update={"unit_id": 11, "name": "二队", "x": 5, "y": 2, "hp": 41})
    world.models[OVERVIEW].our_units = [friendly, second]
    world.tiles = [
        tile.model_copy(update={"friendly_unit_id": 7, "friendly_units": _friendly(7, 3, 2, "先锋").friendly_units})
        if (tile.x, tile.y) == (3, 2) else tile
        for tile in world.tiles
    ]
    world.tiles.append(_tile(5, 2, owner_id=1, friendly_unit_id=11, friendly_units=_friendly(11, 5, 2, "二队").friendly_units))
    bundle, _, store = await _make_bundle(monkeypatch, tmp_path, world=world)
    try:
        context = await bundle.game_port.sync_turn_context()
        # 摘要血量与存活快照同源一致
        snapshot_by_id = {unit.unit_id: unit for unit in context.survival_snapshot}
        assert set(snapshot_by_id) == {7, 11}
        for unit_id, hp in ((7, 73), (11, 41)):
            snapshot = snapshot_by_id[unit_id]
            assert (snapshot.hp, snapshot.max_hp, snapshot.unit_type) == (hp, 100, "UNIT_WARRIOR")
            assert f"单位 {unit_id} UNIT_WARRIOR HP{hp}/100" in context.scalar_digest
            entry = bundle.shortcode_port.resolve_entity(snapshot.short_code, "UNIT")
            assert entry is not None and snapshot.short_code == entry.short_code
            assert snapshot.unit_id == (7 if snapshot.short_code == "U1" else 11)
            assert (snapshot.x, snapshot.y) == (entry.x, entry.y)
        # 局部图与外部 DTO 零原图字节（魔数/Base64/data URL）
        local = await _inspect(
            bundle, {**_CENTER, "radius": 1, "overlays": ["SHORT_CODE_BADGES"]},
            role=_ROLES[0],
        )
        assert local.ok and isinstance(local, ReadOnlyToolResultDTO)
        overview_ref = context.overview_image_ref.model_copy(deep=True)
        local_ref = local.new_image_ref.model_copy(deep=True)
        local_codes = [entry.model_copy(deep=True) for entry in local.local_short_codes]
        local_text = local.content_text
        context_json = context.model_dump_json()
        local_json = local.model_dump_json()
        for blob in (context_json, local_json, repr(context), repr(local)):
            assert "iVBORw0KGgo" not in blob
            assert "data:image/png" not in blob.lower()
            assert "\\u0089PNG" not in blob and "\x89PNG" not in blob
            for ref in (overview_ref, local_ref):
                png = store.resolve_local_path(ref.image_ref_id).read_bytes()
                assert png.startswith(_PNG_MAGIC)
                assert b64encode(png[:48]).decode("ascii") not in blob
        # 元数据与磁盘摘要基线
        overview_meta_before = await store.get_asset_meta(overview_ref.image_ref_id)
        local_meta_before = await store.get_asset_meta(local_ref.image_ref_id)
        overview_path = store.resolve_local_path(overview_ref.image_ref_id)
        local_path = store.resolve_local_path(local_ref.image_ref_id)
        overview_sha = sha256(overview_path.read_bytes()).hexdigest()
        local_sha = sha256(local_path.read_bytes()).hexdigest()

        # 修改返回副本的各个层级字段
        context.overview_image_ref.game_id = "edited"
        context.overview_image_ref.viewport.overlays.clear()
        context.scalar_digest = "污染摘要"
        context.short_code_table_md = "污染表"
        context.survival_snapshot[0].hp = 1
        context.short_codes[0].display_name = "改名"
        local.new_image_ref.turn_number = 99
        local.new_image_ref.viewport.width_px = 1
        local.new_image_ref.sha256 = "0" * 64
        local.local_short_codes[0].entity_id = "edited"
        local.local_short_codes.clear()
        local.content_text = "污染文本"

        # 存储元数据与磁盘字节保持完全不变，再次局部查询结果不受副本污染
        assert await store.get_asset_meta(overview_ref.image_ref_id) == overview_meta_before
        assert await store.get_asset_meta(local_ref.image_ref_id) == local_meta_before
        assert sha256(overview_path.read_bytes()).hexdigest() == overview_sha
        assert sha256(local_path.read_bytes()).hexdigest() == local_sha
        again = await _inspect(
            bundle, {**_CENTER, "radius": 1, "overlays": ["SHORT_CODE_BADGES"]},
            role=_ROLES[1],
        )
        assert again.ok
        assert again.local_short_codes == local_codes
        assert again.content_text == local_text
        assert await _check_png(store, again.new_image_ref, local_codes) == await _check_png(
            store, local_ref, local_codes,
        )
        # 存储中短码元数据未被污染
        _, stored_codes = await store.get_asset_meta(local_ref.image_ref_id)
        assert [entry.entity_id for entry in stored_codes] == [entry.entity_id for entry in local_codes]
        assert all(entry.entity_id != "edited" for entry in stored_codes)
    finally:
        await bundle.game_port.aclose()

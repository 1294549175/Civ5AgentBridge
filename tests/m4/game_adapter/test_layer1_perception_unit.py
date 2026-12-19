"""M4-Pkg1-S2 感知服务离线契约测试（S2-AC-02/03/05/06/07）。

只在会话与存储边界注入本文件的桩。分页、短码、摘要、真实渲染和发布均走生产路径。
所有资产只写入各用例独立的 tmp_path，异步及线程屏障均有超时。
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, fields, is_dataclass
from hashlib import sha256
import json
import logging
from pathlib import Path
import threading
from types import SimpleNamespace
from typing import Any

from PIL import Image
from pydantic import BaseModel
import pytest

from civ5_agent_console.orchestrator.game_adapter import perception
from civ5_agent_console.orchestrator.game_adapter.digest import DigestLimits, build_scalar_digest
from civ5_agent_console.orchestrator.game_adapter.map_legend import (
    build_dynamic_view_description, build_static_legend_prompt,
)
from civ5_agent_console.orchestrator.game_adapter.map_renderer import render_map
from civ5_agent_console.orchestrator.game_adapter.perception import (
    LocalMapResult, PerceptionService, PerceptionServiceConfig, TurnPerceptionCache,
)
from civ5_agent_console.orchestrator.game_adapter.protocol import (
    McpOutcomeKind, McpToolCallOutcome, build_adapter_fault_error, unpack_mcp_tool_result,
)
from civ5_agent_console.orchestrator.game_adapter.short_codes import StickyShortCodeResolver
from civ5_agent_console.orchestrator.ports import (
    GameAdapterFaultError, MediaAssetStorePort, OrchestratorConfigError,
)
from civ5_agent_console.schemas.bridge import BridgeStatusDTO, HeartbeatDTO
from civ5_agent_console.schemas.diplomacy import CityStateInfoDTO, CityStatesOverviewDTO
from civ5_agent_console.schemas.game_state import (
    EconomyDTO, EnemyCityDTO, EnemyUnitDTO, EmpireIntelDTO, TurnOverviewDTO, UnitSummaryDTO, VisibilitySummaryDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    ImageRefDTO, MapViewportSpecDTO, ShortCodeEntryDTO, TacticalOverlayEnum as Layer, TurnSyncContextDTO,
)
from civ5_agent_console.schemas.world_map import (
    ExploredMapDTO, ExploredMapRectDTO, ExploredTileCityDTO, ExploredTileDTO,
    ExploredTileUnitBriefDTO, GameMetadataDTO, NotificationsDTO,
)

STATUS, OVERVIEW, INTEL, META, MAP = (
    "get_bridge_status", "get_turn_overview", "get_empire_intel", "get_game_metadata", "get_explored_map",
)
STATES, NOTES = "get_city_states_overview", "get_notifications"
REQUIRED = (STATUS, OVERVIEW, INTEL, META, MAP)
OPTIONAL = (STATES, NOTES)
RECT_KEYS = ("x1", "y1", "x2", "y2")
TIMEOUT = 5.0
SECRET = "sk-offlineSensitive123456789 Bearer offlineSensitive987654321"


def _view(x=3, y=2, radius=1, *, full=False, border=True):
    """使用足以绘制徽标的小画布，保持批量并发回归开销可控。"""
    overlays = [Layer.SHORT_CODE_BADGES]
    if border:
        overlays.append(Layer.BORDER_AND_FOG)
    return MapViewportSpecDTO(
        center_x=x, center_y=y, radius=radius, is_full_overview=full,
        overlays=overlays, width_px=384, height_px=256,
    )


def _tile(x, y, *, fog=False, **facts):
    """只填实际披露字段，保留缺省值与明确披露之间的语义。"""
    return ExploredTileDTO(
        x=x, y=y, visibility="REVEALED_FOG" if fog else "VISIBLE", terrain="TERRAIN_GRASS", **facts,
    )


def _friendly(uid=7, x=3, y=2, name="先锋"):
    """生成有独立编号的我军地块，用于辨别新旧候选索引。"""
    unit = ExploredTileUnitBriefDTO(unit_id=uid, name=name, unit_type="UNIT_WARRIOR", hp=73, is_combat=True)
    return _tile(x, y, friendly_unit_id=uid, friendly_units=[unit])


def _enemy(x, y, *, kind="UNIT_ARCHER"):
    """保留复合编号及原始归属名，以便验证公开缓存的净化。"""
    return EnemyUnitDTO(
        enemy_id="2:19", owner_id=2, owner_name="私密归属", unit_type=kind,
        x=x, y=y, hp=60, ranged_str=7,
    )


def _map_args(page, size, rect=None):
    """独立构造闭区间请求，精确比对每次调用的键集合。"""
    args = {"page": page, "page_size": size, "only_visible": False}
    if rect is not None:
        args.update(zip(RECT_KEYS, rect, strict=True))
    return MAP, args, ExploredMapDTO


class Gate:
    """用双向握手代替定时休眠，允许测试精确选择干扰时点。"""

    def __init__(self):
        """分别记录进入等待和许可继续两个事件。"""
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def block(self):
        """通知调度者后有限等待，避免断言中断时悬挂。"""
        self.entered.set()
        await asyncio.wait_for(self.release.wait(), TIMEOUT)


class ScriptSession:
    """按工具名注入受控结果、异常或屏障，并从地块集独立构造分页响应。"""

    def __init__(self):
        """构造含一个存活单位的最小非空回合。"""
        unit = UnitSummaryDTO(
            unit_id=7, name="先锋", unit_type="UNIT_WARRIOR", x=3, y=2, hp=73, max_hp=100,
            moves_left=1, max_moves=2, combat_str=8,
        )
        self.models = {
            STATUS: BridgeStatusDTO(runtime_mode="MOCK", active_session_id="game-A", turn_overview_auto_seq=9),
            OVERVIEW: TurnOverviewDTO(turn_number=12, active_player_id=1, player_civ="罗马", our_units=[unit]),
            INTEL: EmpireIntelDTO(economy=EconomyDTO(gold=123)),
            META: GameMetadataDTO(
                game_speed="STANDARD", handicap="PRINCE", current_era="ANCIENT",
                current_turn=12, map_width=9, map_height=6,
            ),
            STATES: CityStatesOverviewDTO(turn=12, active_player=1),
            NOTES: NotificationsDTO(turn_number=12),
        }
        self.tiles = [_friendly()]
        self.calls = []
        self.script = {}
        self.gates = {}
        self.page_hook = None
        self.empty_pages = 0

    def page(self, args):
        """先按矩形筛选再切页，始终将全图已探索总数与局部匹配总数分开。"""
        meta = self.models[META]
        tiles, rect = self.tiles, None
        if "x1" in args:
            rect = ExploredMapRectDTO(**{key: args[key] for key in RECT_KEYS})
            tiles = [t for t in tiles if rect.x1 <= t.x <= rect.x2 and rect.y1 <= t.y <= rect.y2]
        page, size = args["page"], args["page_size"]
        pages = (len(tiles) + size - 1) // size if tiles else self.empty_pages
        assert 1 <= page <= max(1, pages), "请求超出脚本分页范围"
        result = ExploredMapDTO(
            map_width=meta.map_width, map_height=meta.map_height, total_plots=meta.map_width * meta.map_height,
            revealed_total=len(self.tiles), matched_total=len(tiles), page=page, page_size=size,
            total_pages=pages, has_more=page < pages, rect=rect, tiles=tiles[(page - 1) * size:page * size],
        )
        if self.page_hook:
            self.page_hook(result)
        return result

    async def call_tool(self, name, args, *, expected_model):
        """逐次快照参数，拒绝意外工具及无界重试，不根据期望类型伪造成功。"""
        self.calls.append((name, deepcopy(args), expected_model))
        assert len(self.calls) <= 100, "感知调用未在预期上限内结束"
        if name in self.gates:
            await self.gates[name].block()
        if name in self.script:
            reply = self.script[name]
            if isinstance(reply, Exception):
                raise reply
            return reply
        model = self.page(args) if name == MAP else self.models[name]
        return McpToolCallOutcome(McpOutcomeKind.OK, name, None, model=model)


class DiskStore:
    """在临时目录独占创建 PNG 与元数据文件，读回时始终从磁盘重新解析。"""

    def __init__(self, root: Path):
        """保留独立入参快照，支持在外部写入后暂停或返回异常引用。"""
        self.root = root
        self.calls = []
        self.gate = None
        self.error = None
        self.change_ref = None

    async def put_png(self, game_id, turn_number, png_bytes, viewport, short_codes):
        """按调用顺序分配不可复用的资产编号，并持久化当时的视口和实际短码。"""
        self.calls.append(deepcopy((game_id, turn_number, png_bytes, viewport, list(short_codes))))
        if self.error:
            raise self.error
        key = f"asset-{len(self.calls):04d}"
        ref = ImageRefDTO(
            image_ref_id=key, game_id=game_id, turn_number=turn_number, viewport=viewport,
            sha256=sha256(png_bytes).hexdigest(), byte_size=len(png_bytes),
        )
        with (self.root / f"{key}.png").open("xb") as fp:
            fp.write(png_bytes)
        meta = {"ref": ref.model_dump(mode="json"), "codes": [c.model_dump(mode="json") for c in short_codes]}
        with (self.root / f"{key}.meta.json").open("x", encoding="utf-8") as fp:
            json.dump(meta, fp, ensure_ascii=False)
        if self.gate:
            await self.gate.block()
        return self.change_ref(ref) if self.change_ref else ref

    def resolve_local_path(self, image_ref_id: str) -> Path:
        """仅解析本次测试中已经生成的图像。"""
        return (self.root / f"{image_ref_id}.png").resolve(strict=True)

    async def get_asset_meta(self, image_ref_id):
        """通过真实 JSON 往返验证元数据与生产 DTO 的兼容性。"""
        with (self.root / f"{image_ref_id}.meta.json").open(encoding="utf-8") as fp:
            meta = json.load(fp)
        return ImageRefDTO.model_validate(meta["ref"]), [ShortCodeEntryDTO.model_validate(c) for c in meta["codes"]]

    async def list_turn_assets(self, game_id, turn_number):
        """从已落盘的引用筛选指定回合，避免内存记录掩盖覆盖写入。"""
        refs = []
        for path in sorted(self.root.glob("*.meta.json")):
            ref, _ = await self.get_asset_meta(path.name.removesuffix(".meta.json"))
            if (ref.game_id, ref.turn_number) == (game_id, turn_number):
                refs.append(ref)
        return refs


@dataclass
class Rig:
    """每个用例独立持有真实服务及它的两个离线端口。"""

    service: PerceptionService
    session: ScriptSession
    store: DiskStore
    config: PerceptionServiceConfig


def _rig(tmp_path, size=400, *, border=True):
    """注入共享解析器，便于在服务外模拟同回合改写与切局。"""
    session, store = ScriptSession(), DiskStore(tmp_path)
    assert isinstance(store, MediaAssetStorePort)
    config = PerceptionServiceConfig(page_size=size, overview_viewport=_view(full=True, border=border))
    resolver = StickyShortCodeResolver()
    service = PerceptionService(session, store, resolver=resolver, config=config)
    assert service.resolver is resolver
    return Rig(service, session, store, config)


@pytest.fixture
def rig(tmp_path):
    """默认使用每页四百格，所有用例之间隔离会话和磁盘。"""
    return _rig(tmp_path)


def _snapshot(rig):
    """同时保留公开缓存、解析器写时复制版本及内容，捕获等值回写与原地污染。"""
    resolver = rig.service.resolver
    return rig.service.cache, resolver._state, deepcopy(resolver._state)


def _unchanged(rig, before):
    """验证失败后既未发布候选版本，也未回滚外部已经提交的版本。"""
    cache, version, contents = before
    assert rig.service.cache == cache
    assert rig.service.resolver._state is version
    assert rig.service.resolver._state == contents


@pytest.mark.parametrize("size", [0, -1, 401, True, False, 1.5])
def test_invalid_page_size(size):
    """拒绝越界大小以及能伪装成整数的布尔值。"""
    with pytest.raises(OrchestratorConfigError):
        PerceptionServiceConfig(page_size=size)


@pytest.mark.parametrize("changes", [
    {"is_full_overview": False}, {"width_px": 0}, {"height_px": -1}, {"zoom_scale": 0.0},
    {"zoom_scale": -1.0}, {"radius": -1}, {"overlays": [Layer.BORDER_AND_FOG] * 2},
])
def test_invalid_overview(changes):
    """模拟视口构造后被改坏，要求配置入口重新严格校验。"""
    bad = _view(full=True).model_copy(update=changes)
    with pytest.raises(OrchestratorConfigError):
        PerceptionServiceConfig(overview_viewport=bad)


@pytest.mark.parametrize("bad", [None, {}, "bad"])
def test_invalid_nested_config(bad):
    """禁止以未验证的普通对象替代全景配置或摘要预算。"""
    with pytest.raises(OrchestratorConfigError):
        PerceptionServiceConfig(overview_viewport=bad)
    with pytest.raises(OrchestratorConfigError):
        PerceptionServiceConfig(digest_limits=bad)


@pytest.mark.parametrize("bad", [-1, True, 1.5])
def test_revalidate_digest_limits(bad):
    """直接构造与嵌套复制均需验证摘要预算。"""
    with pytest.raises(OrchestratorConfigError):
        DigestLimits(max_units=bad)
    limits = DigestLimits()
    object.__setattr__(limits, "max_units", bad)
    with pytest.raises(OrchestratorConfigError):
        PerceptionServiceConfig(digest_limits=limits)


def test_invalid_injections(rig):
    """拒绝缺失方法、同步伪实现、错误解析器和被篡改的配置。"""
    for bad in (None, object()):
        with pytest.raises(OrchestratorConfigError):
            PerceptionService(rig.session, bad)
        with pytest.raises(OrchestratorConfigError):
            PerceptionService(bad, rig.store)
    for kwargs in ({"resolver": object()}, {"config": {}}):
        with pytest.raises(OrchestratorConfigError):
            PerceptionService(rig.session, rig.store, **kwargs)
    rig.config.overview_viewport.radius = -1
    with pytest.raises(OrchestratorConfigError):
        PerceptionService(rig.session, rig.store, config=rig.config)
    rig.store.put_png = lambda *args: None
    assert isinstance(rig.store, MediaAssetStorePort)
    with pytest.raises(OrchestratorConfigError, match="asset_store"):
        PerceptionService(rig.session, rig.store)
    rig.session.call_tool = lambda *args: None
    with pytest.raises(OrchestratorConfigError, match="session"):
        PerceptionService(rig.session, rig.store)


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["", "  ", 1, False, "a b", "a\x00b", "data:image/png"])
async def test_invalid_override_before_io(rig, value):
    """非法局标识在第一次 MCP 调用前失败。"""
    with pytest.raises(OrchestratorConfigError):
        await rig.service.sync_turn_context(value)
    assert not rig.session.calls and not rig.store.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("viewport,kwargs", [
    (None, {}), (_view(full=True), {}), (_view().model_copy(update={"width_px": 0}), {}),
    (_view(), {"refresh_tiles": 1}), (_view(), {"refresh_tiles": None}), (_view(), {"overlay_input": {}}),
    (_view(-1), {}),
])
async def test_invalid_inspection(rig, viewport, kwargs):
    """局部参数越界和类型错误不应触发刷新、渲染或发布。"""
    await rig.service.sync_turn_context()
    before = _snapshot(rig)
    rig.session.calls.clear()
    with pytest.raises(OrchestratorConfigError):
        await rig.service.inspect_local_map(viewport, **kwargs)
    assert not rig.session.calls and len(rig.store.calls) == 1
    _unchanged(rig, before)


@pytest.mark.asyncio
async def test_tool_contract(rig):
    """逐项核对五个必选和两个增强工具的顺序、完整参数及期望模型。"""
    context = await rig.service.sync_turn_context()
    assert isinstance(context, TurnSyncContextDTO)
    assert isinstance(rig.service.cache, TurnPerceptionCache)
    assert rig.session.calls == [
        (STATUS, {"include_end_turn_status": True}, BridgeStatusDTO),
        (OVERVIEW, {}, TurnOverviewDTO),
        (INTEL, {"scope": "ALL", "include_details": False}, EmpireIntelDTO),
        (META, {}, GameMetadataDTO),
        _map_args(1, 400),
        (STATES, {}, CityStatesOverviewDTO),
        (NOTES, {}, NotificationsDTO),
    ]
    assert rig.session.calls[2][1]["include_details"] is False
    assert rig.session.calls[4][1]["only_visible"] is False


def _failure(name, mode):
    """区分业务拒绝、基础设施异常、非法成功载荷与意外受控状态。"""
    if mode == "reject":
        return McpToolCallOutcome(McpOutcomeKind.BUSINESS_REJECTED, name, {"message": SECRET}, remediation_hint=SECRET)
    if mode == "payload":
        return McpToolCallOutcome(McpOutcomeKind.OK, name, {}, model=HeartbeatDTO())
    if mode == "blocked":
        return McpToolCallOutcome(McpOutcomeKind.READ_ONLY_BLOCKED, name, None)
    if mode == "unexpected":
        return RuntimeError("脚本意外错误")
    return build_adapter_fault_error(code=mode, message="离线故障", tool_name=name)


@pytest.mark.asyncio
@pytest.mark.parametrize("warm", [False, True], ids=["cold", "committed"])
@pytest.mark.parametrize("name", REQUIRED)
@pytest.mark.parametrize("mode", ["reject", "MCP_TRANSPORT_ERROR", "MCP_PROTOCOL_ERROR", "payload"])
async def test_required_failure(rig, warm, name, mode):
    """必选工具任一失败立即停在该工具，冷缓存不创建、热缓存不被候选局污染。"""
    if warm:
        await rig.service.sync_turn_context()
    before = _snapshot(rig)
    rig.session.calls.clear()
    error = rig.session.script[name] = _failure(name, mode)
    with pytest.raises(GameAdapterFaultError) as caught:
        await rig.service.sync_turn_context("game-B")
    if isinstance(error, Exception):
        assert caught.value is error
    assert [c[0] for c in rig.session.calls] == list(REQUIRED[:REQUIRED.index(name) + 1])
    assert len(rig.store.calls) == int(warm)
    _unchanged(rig, before)


@pytest.mark.asyncio
@pytest.mark.parametrize("names", [(STATES,), (NOTES,), OPTIONAL])
async def test_optional_rejection_warns_safely(rig, names, caplog):
    """仅对明确的增强业务拒绝降级，告警逐项点名且无原始凭据。"""
    for name in names:
        rig.session.script[name] = _failure(name, "reject")
    with caplog.at_level(logging.WARNING, logger=perception.__name__):
        context = await rig.service.sync_turn_context()
    records = [r for r in caplog.records if r.name == perception.__name__]
    assert len(records) == len(names)
    for name, record in zip(names, records, strict=True):
        assert record.levelno == logging.WARNING and name in record.getMessage()
    for token in ("sk-", "Bearer", "offlineSensitive"):
        assert token not in caplog.text and token not in context.model_dump_json()
    cache = rig.service.cache
    assert (cache.city_states is None) == (STATES in names)
    assert (cache.notifications is None) == (NOTES in names)
    assert [c[0] for c in rig.session.calls] == [*REQUIRED, *OPTIONAL]
    assert len(rig.store.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("name", OPTIONAL)
@pytest.mark.parametrize("mode", [
    "MCP_TRANSPORT_ERROR", "MCP_TIMEOUT", "MCP_PROTOCOL_ERROR", "payload", "blocked", "unexpected",
])
async def test_optional_non_business_fault(rig, name, mode):
    """增强工具的非业务故障沿原异常传播，非法结果统一封装为适配器故障。"""
    await rig.service.sync_turn_context()
    before = _snapshot(rig)
    error = rig.session.script[name] = _failure(name, mode)
    with pytest.raises(type(error) if isinstance(error, Exception) else GameAdapterFaultError) as caught:
        await rig.service.sync_turn_context("game-B")
    if isinstance(error, Exception):
        assert caught.value is error
    assert rig.session.calls[-1][0] == name and len(rig.store.calls) == 1
    _unchanged(rig, before)


@pytest.mark.asyncio
@pytest.mark.parametrize("session,override,expected", [
    ("", "offline", "offline"), ("", None, None), ("live", None, "live"), ("live", " offline ", "offline"),
])
async def test_game_id_precedence(rig, session, override, expected):
    """空会话只能显式指定局标识，非空时仍以显式覆盖为准。"""
    rig.session.models[STATUS].active_session_id = session
    if expected is None:
        with pytest.raises(GameAdapterFaultError):
            await rig.service.sync_turn_context()
        assert rig.service.cache is None and not rig.store.calls
        assert [c[0] for c in rig.session.calls] == [STATUS]
        return
    result = await rig.service.sync_turn_context(override)
    assert result.game_id == rig.service.cache.game_id == result.overview_image_ref.game_id == expected
    assert rig.store.calls[0][0] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("auto,hb,expected", [
    (0, None, 0), (None, {"turn": 12, "turn_seq": 0}, 0),
    (None, {"turn": 12, "turn_seq": 44, "active_player": 1}, 44),
    (8, {"turn": 12, "turn_seq": 8}, 8), (8, {"turn": 11, "turn_seq": 99}, 8),
    (8, {"turn": 12, "turn_seq": 99, "active_player": 2}, 8),
    (None, None, None), (None, {"turn": 12}, None), (None, {"turn_seq": 0}, None),
    (None, {"turn": 11, "turn_seq": 99}, None), (9, {"turn": 12, "turn_seq": 0}, None),
])
async def test_sequence_sources(rig, auto, hb, expected):
    """区分显式零值、默认零值、过期心跳和同回合双基准冲突。"""
    kwargs = {} if auto is None else {"turn_overview_auto_seq": auto}
    rig.session.models[STATUS] = BridgeStatusDTO(
        runtime_mode="MOCK", active_session_id="game-A",
        heartbeat=None if hb is None else HeartbeatDTO(**hb), **kwargs,
    )
    if expected is None:
        before = _snapshot(rig)
        with pytest.raises(GameAdapterFaultError):
            await rig.service.sync_turn_context()
        _unchanged(rig, before)
        assert not rig.store.calls
    else:
        context = await rig.service.sync_turn_context()
        assert context.turn_seq == rig.service.cache.turn_seq == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("name,field,value", [
    (META, "current_turn", 13), (STATES, "turn", 11), (STATES, "active_player", 2),
    (NOTES, "turn_number", 11), (STATUS, "turn_overview_auto_seq", True),
])
async def test_conflicting_facts(rig, name, field, value):
    """来源身份或回合不一致时拒绝本次整批事实，包括布尔伪序列。"""
    await rig.service.sync_turn_context()
    before = _snapshot(rig)
    setattr(rig.session.models[name], field, value)
    with pytest.raises(GameAdapterFaultError):
        await rig.service.sync_turn_context()
    assert len(rig.store.calls) == 1
    _unchanged(rig, before)


@pytest.mark.asyncio
@pytest.mark.parametrize("count,size,pages", [
    (0, 400, 0), (0, 400, 1), (400, 400, 1), (401, 400, 2), (801, 400, 3), (51, 25, 3),
])
async def test_complete_pagination(tmp_path, count, size, pages):
    """检验空集两种约定、恰满页和单格尾页的完整唯一坐标集。"""
    rig = _rig(tmp_path, size)
    session = rig.session
    session.models[META].map_width, session.models[META].map_height = 40, 21
    session.tiles = [_tile(i % 40, i // 40) for i in range(count)]
    session.empty_pages = pages
    await rig.service.sync_turn_context()
    assert [c for c in session.calls if c[0] == MAP] == [
        _map_args(page, size) for page in range(1, max(1, pages) + 1)
    ]
    tiles = rig.service.cache.tiles
    assert len(tiles) == count
    assert set(tiles) == {(i % 40, i // 40) for i in range(count)}


def _break_page(page, defect):
    """一次只破坏指定响应；漂移用例尽量维持单页算术合法，迫使服务核对跨页基准。"""
    if defect == "empty_more":
        page.tiles = []
    elif defect == "empty_zero_more":
        page.tiles, page.matched_total, page.total_pages = [], 0, 0
    elif defect == "repeat":
        page.page = 1
    elif defect == "skip":
        page.page = 3
    elif defect == "within":
        page.tiles[1] = page.tiles[0]
    elif defect == "between":
        page.tiles[0] = _tile(0, 0)
    elif defect == "total":
        page.matched_total = 6
    elif defect == "size":
        page.page_size, page.total_pages, page.tiles = 1, 5, page.tiles[:1]
    elif defect == "pages":
        page.total_pages += 1
    elif defect == "width":
        page.map_width += 1
    elif defect == "height":
        page.map_height -= 1
    elif defect == "rect":
        page.rect = ExploredMapRectDTO(x1=1, x2=8, y1=0, y2=5)
    elif defect == "rect_presence":
        page.rect = ExploredMapRectDTO(x1=0, x2=8, y1=0, y2=5)
    elif defect == "negative":
        page.tiles[0] = _tile(-1, 0)
    elif defect == "overflow":
        page.tiles[0] = _tile(9, 0)
    elif defect == "truncated":
        page.has_more = False
    elif defect == "short":
        page.tiles.pop()
    elif defect == "last_more":
        page.has_more = True
    elif defect == "beyond":
        page.total_pages, page.matched_total, page.has_more = 1, 2, False
    else:
        raise AssertionError(defect)


@pytest.mark.asyncio
@pytest.mark.parametrize("defect,at", [
    ("empty_more", 1), ("empty_zero_more", 1), ("repeat", 2), ("skip", 2),
    ("within", 1), ("between", 2), ("total", 2), ("size", 2), ("pages", 2),
    ("width", 2), ("height", 2), ("rect", 2), ("rect_presence", 2),
    ("negative", 1), ("overflow", 2), ("truncated", 1), ("short", 2),
    ("last_more", 3), ("beyond", 2),
])
async def test_invalid_page_stops_immediately(tmp_path, defect, at):
    """错误页立即止损，禁止多拉一页、调用增强工具或发布部分地块。"""
    rig = _rig(tmp_path, 2)
    await rig.service.sync_turn_context()
    before = _snapshot(rig)
    rig.session.calls.clear()
    rig.session.tiles = [_tile(i, 0) for i in range(5)]

    def corrupt(page):
        """严格控制错误发生的页次，前序页都为有效响应。"""
        if page.page == at:
            _break_page(page, defect)

    rig.session.page_hook = corrupt
    with pytest.raises(GameAdapterFaultError):
        await asyncio.wait_for(rig.service.sync_turn_context(), TIMEOUT)
    assert rig.session.calls[4:] == [_map_args(page, 2) for page in range(1, at + 1)]
    assert len(rig.store.calls) == 1
    _unchanged(rig, before)


@pytest.mark.asyncio
@pytest.mark.parametrize("defect", ["outside", "missing", "drift", "global_total"])
async def test_invalid_local_page(tmp_path, defect):
    """局部第二页必须属于同一闭区间且以窗口匹配数为准。"""
    rig = _rig(tmp_path, 2)
    await rig.service.sync_turn_context()
    before = _snapshot(rig)
    rig.session.calls.clear()
    rig.session.tiles = [_tile(x, 2) for x in (2, 3, 4, 7, 8)]

    def corrupt(page):
        """注入窗口外坐标、缺失边界、错误边界或全图计数。"""
        assert page.matched_total == 3 and page.revealed_total == 5
        if page.page == 2:
            if defect == "outside":
                page.tiles = [_tile(7, 2)]
            elif defect == "missing":
                page.rect = None
            elif defect == "drift":
                page.rect.x2 += 1
            else:
                page.matched_total = page.revealed_total

    rig.session.page_hook = corrupt
    with pytest.raises(GameAdapterFaultError):
        await asyncio.wait_for(rig.service.inspect_local_map(_view(), refresh_tiles=True), TIMEOUT)
    assert rig.session.calls == [_map_args(page, 2, (2, 1, 4, 3)) for page in (1, 2)]
    assert len(rig.store.calls) == 1
    _unchanged(rig, before)


@pytest.mark.asyncio
@pytest.mark.parametrize("stale", ["cold", "game", "turn"])
@pytest.mark.parametrize("refresh", [False, True])
async def test_local_requires_current_cache(rig, stale, refresh):
    """冷缓存、外部切局和外部推进回合均在读取地图前拒绝。"""
    if stale != "cold":
        await rig.service.sync_turn_context()
        rig.service.resolver.update("game-B" if stale == "game" else "game-A", 13 if stale == "turn" else 12, [])
    before = _snapshot(rig)
    rig.session.calls.clear()
    with pytest.raises(GameAdapterFaultError):
        await rig.service.inspect_local_map(_view(), refresh_tiles=refresh)
    assert not rig.session.calls and len(rig.store.calls) == int(stale != "cold")
    _unchanged(rig, before)


@pytest.mark.asyncio
async def test_local_refresh_replaces_rectangle_and_clips_hexagon(rig):
    """刷新替换外接矩形，保留窗口外事实，真实六边形以外的角格不发局部短码。"""
    session = rig.session
    city = ExploredTileCityDTO(city_id=10, owner_id=1, name="主城", pop=4, hp=180)
    enemy = _enemy(4, 2)
    session.models[OVERVIEW].visible_enemies = [enemy]
    session.models[INTEL].visibility = VisibilitySummaryDTO(visible_enemies=[enemy])
    session.tiles = [
        _friendly(), _tile(2, 2, city=city), _tile(4, 2, enemy_unit=enemy),
        _friendly(11, 7, 2), _friendly(21, 3, 1),
    ]
    await rig.service.sync_turn_context()
    old = rig.service.cache
    assert {e.short_code[0] for e in old.short_codes} == {"U", "C", "E"}
    session.calls.clear()
    # 同时放入矩形的两个上角。奇偶行偏移决定只有一个上角属于一环。
    session.tiles = [
        _friendly(), _tile(2, 2, city=city.model_copy(update={"pop": 8})),
        _tile(4, 2, fog=True, enemy_unit=enemy), _friendly(31, 2, 1), _friendly(32, 4, 1),
        _tile(7, 2, fog=True), _tile(8, 5),
    ]
    local = await rig.service.inspect_local_map(_view(), refresh_tiles=True)
    assert session.calls == [_map_args(1, 400, (2, 1, 4, 3))]
    cache = rig.service.cache
    assert set(cache.tiles) == {(3, 2), (2, 2), (4, 2), (7, 2), (2, 1), (4, 1)}
    assert cache.tiles[7, 2] == old.tiles[7, 2]
    assert cache.tiles[2, 2].city.pop == 8 and cache.tiles[4, 2].enemy_unit is None
    assert not cache.overview.visible_enemies and not cache.intel.visibility.visible_enemies
    assert not any(e.short_code.startswith("E") for e in cache.short_codes)
    assert any(e.entity_id == "1:10(8)" for e in cache.short_codes)
    assert tuple(rig.service.resolver.list_active_entries()) == cache.short_codes
    assert {(e.x, e.y) for e in cache.short_codes} == {(3, 2), (2, 2), (7, 2), (2, 1), (4, 1)}
    assert {(e.x, e.y) for e in local.short_codes} == {(3, 2), (2, 2), (2, 1)}
    assert rig.store.calls[-1][4] == local.short_codes
    session.calls.clear()
    again = await rig.service.inspect_local_map(_view())
    assert again.short_codes == local.short_codes and not session.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_second", [False, True])
async def test_wrap_x_windows_are_atomic(tmp_path, fail_second):
    """接缝两侧各自从第一页拉齐，第二段尾页失败时第一段也不得提交。"""
    rig = _rig(tmp_path, 2)
    session = rig.session
    session.models[META].is_wrap_x = True
    session.tiles = [_friendly(10, 8, 2), _friendly(11, 0, 2), _friendly(12, 5, 2)]
    await rig.service.sync_turn_context()
    before = _snapshot(rig)
    session.calls.clear()
    session.tiles = [_tile(x, y) for x in (8, 0, 1) for y in (1, 2, 3)] + [_tile(5, 2)]

    def corrupt_tail(page):
        """第二段已拉到最后一页才故障，覆盖跨窗口半成品最多的时点。"""
        if page.rect.x1 == 0 and page.page == 3:
            page.tiles[0] = _tile(8, 2)

    if fail_second:
        session.page_hook = corrupt_tail
    request = rig.service.inspect_local_map(_view(0, 2), refresh_tiles=True)
    if fail_second:
        with pytest.raises(GameAdapterFaultError):
            await asyncio.wait_for(request, TIMEOUT)
        _unchanged(rig, before)
        assert len(rig.store.calls) == 1
    else:
        local = await asyncio.wait_for(request, TIMEOUT)
        cache = rig.service.cache
        assert set(cache.tiles) == {(t.x, t.y) for t in session.tiles}
        assert cache.tiles[5, 2] == before[0].tiles[5, 2]
        assert [(e.x, e.y) for e in cache.short_codes] == [(5, 2)]
        assert not local.short_codes
    assert session.calls == [
        *[_map_args(p, 2, (8, 1, 8, 3)) for p in (1, 2)],
        *[_map_args(p, 2, (0, 1, 1, 3)) for p in (1, 2, 3)],
    ]


@pytest.mark.asyncio
async def test_invalidation_preserves_sticky_numbers_until_new_game(rig):
    """同局失效后新实体不得抢用旧号，切局后首号重新可用。"""
    first = await rig.service.sync_turn_context()
    first_code = first.short_codes[0].short_code
    rig.service.invalidate_cache()
    assert rig.service.cache is None
    rig.session.tiles = [_friendly(8)]
    second = await rig.service.sync_turn_context()
    assert second.short_codes[0].short_code != first_code
    rig.service.invalidate_cache()
    rig.session.tiles = [_friendly()]
    assert (await rig.service.sync_turn_context()).short_codes == first.short_codes
    rig.session.tiles = [_friendly(8)]
    switched = await rig.service.sync_turn_context("game-B")
    assert switched.short_codes[0].short_code == first_code
    assert switched.short_codes[0].entity_id == second.short_codes[0].entity_id


PATHS = ("sync", "cached", "refresh")


async def _request(rig, path):
    """统一驱动三条公开路径，刷新与重同步都提供不同于旧缓存的候选结果。"""
    if path == "sync":
        return await rig.service.sync_turn_context("candidate")
    return await rig.service.inspect_local_map(_view(), refresh_tiles=path == "refresh")


async def _drain(*tasks):
    """即使断言失败也取消并回收所有任务，避免泄漏到下一事件循环。"""
    for task in tasks:
        task.cancel()
    await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), TIMEOUT)


@asynccontextmanager
async def _paused(rig, monkeypatch, path, stage):
    """在线程渲染返回前或真实外部写入后暂停，退出时确认工作线程已经收尾。"""
    loop = asyncio.get_running_loop()
    entered, finished = asyncio.Event(), asyncio.Event()
    resume = threading.Event()
    gate = Gate()

    def render_then_wait(*args, **kwargs):
        """保留真实渲染结果，用线程事件延迟交付并显式通知完成。"""
        try:
            image = render_map(*args, **kwargs)
            loop.call_soon_threadsafe(entered.set)
            assert resume.wait(TIMEOUT), "渲染线程等待超时"
            return image
        finally:
            loop.call_soon_threadsafe(finished.set)

    if stage == "render":
        monkeypatch.setattr(perception, "render_map", render_then_wait)
        start, release = entered, resume
    else:
        rig.store.gate = gate
        start, release = gate.entered, gate.release
    task = asyncio.create_task(_request(rig, path))
    try:
        await asyncio.wait_for(start.wait(), TIMEOUT)
        assert not task.done()
        yield task, release
    finally:
        release.set()
        await _drain(task)
        if stage == "render" and entered.is_set():
            await asyncio.wait_for(finished.wait(), TIMEOUT)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("stage", ["render", "put"])
@pytest.mark.parametrize("interference", ["invalidate", "switch", "same_turn"])
async def test_publication_race(rig, monkeypatch, path, stage, interference):
    """三路径、两等待点、三种干扰均需拒绝过期结果，且保留干扰后的外部状态。"""
    await rig.service.sync_turn_context()
    original = rig.service.cache
    rig.session.tiles = [_friendly(81)]
    writes = len(rig.store.calls)
    async with _paused(rig, monkeypatch, path, stage) as (task, release):
        assert len(rig.store.calls) - writes == int(stage == "put")
        assert rig.service.cache == original
        if interference == "invalidate":
            rig.service.invalidate_cache()
            assert rig.service.cache is None
        else:
            game_id = "game-B" if interference == "switch" else original.game_id
            rig.service.resolver.update(game_id, original.turn_number, [])
            assert not rig.service.resolver.list_active_entries()
            assert rig.service.cache == original
        changed = _snapshot(rig)
        release.set()
        with pytest.raises(GameAdapterFaultError):
            await asyncio.wait_for(task, TIMEOUT)
    _unchanged(rig, changed)
    assert len(rig.store.calls) - writes == int(stage == "put")
    assert len(list(rig.store.root.glob("*.png"))) == writes + int(stage == "put")


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("stage", ["render", "put"])
async def test_cancel_discards_late_result(rig, monkeypatch, path, stage):
    """取消等待者时必须先传播取消，再放行后台线程，晚到结果不得发布。"""
    await rig.service.sync_turn_context()
    before = _snapshot(rig)
    rig.session.tiles = [_friendly(81)]
    async with _paused(rig, monkeypatch, path, stage) as (task, release):
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, TIMEOUT)
        assert task.cancelled() and not release.is_set()
        _unchanged(rig, before)
    _unchanged(rig, before)
    assert len(rig.store.calls) == 1 + int(stage == "put")


@pytest.mark.asyncio
@pytest.mark.parametrize("second", PATHS)
async def test_instance_lock_serializes_requests(rig, second):
    """首个同步卡在会话内时，后续操作只能看到该同步提交后的新局。"""
    await rig.service.sync_turn_context()
    rig.session.calls.clear()
    gate = rig.session.gates[STATUS] = Gate()
    started = asyncio.Event()

    async def queued():
        """在调用入口发出信号，直到真正遇到等待点才转交调度权。"""
        started.set()
        return await _request(rig, second)

    tasks = [asyncio.create_task(rig.service.sync_turn_context("published"))]
    try:
        await asyncio.wait_for(gate.entered.wait(), TIMEOUT)
        tasks.append(asyncio.create_task(queued()))
        await asyncio.wait_for(started.wait(), TIMEOUT)
        assert [c[0] for c in rig.session.calls] == [STATUS]
        assert not tasks[1].done() and len(rig.store.calls) == 1
        gate.release.set()
        first, result = await asyncio.wait_for(asyncio.gather(*tasks), TIMEOUT)
        assert first.game_id == "published"
        expected = "candidate" if second == "sync" else "published"
        ref = result.overview_image_ref if second == "sync" else result.image_ref
        assert ref.game_id == rig.service.cache.game_id == expected
        assert [c[0] for c in rig.store.calls] == ["game-A", "published", expected]
        suffix = {"sync": [*REQUIRED, *OPTIONAL], "cached": [], "refresh": [MAP]}[second]
        assert [c[0] for c in rig.session.calls] == [*REQUIRED, *OPTIONAL, *suffix]
    finally:
        gate.release.set()
        await _drain(*tasks)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("bad", ["io", "missing", "game", "turn", "viewport", "unsafe", "invalid_nested"])
async def test_asset_failure_prevents_publication(rig, path, bad):
    """磁盘故障、错误引用及绕过构造校验的畸形嵌套字段全部阻断发布。"""
    await rig.service.sync_turn_context()
    before = _snapshot(rig)
    rig.session.tiles = [_friendly(81)]

    def break_ref(ref):
        """模拟端口返回错局、错回合、错视口或被篡改的引用。"""
        if bad == "missing":
            return None
        if bad == "invalid_nested":
            return ref.model_copy(update={"viewport": ref.viewport.model_copy(update={"radius": -1})})
        changes = {
            "game": {"game_id": "alien"}, "turn": {"turn_number": 99},
            "viewport": {"viewport": _view(0, 0)}, "unsafe": {"image_ref_id": "data:image/png;base64,broken"},
        }
        return ref.model_copy(update=changes[bad])

    if bad == "io":
        rig.store.error = OSError("离线写入故障")
    else:
        rig.store.change_ref = break_ref
    with pytest.raises(OSError if bad == "io" else GameAdapterFaultError) as caught:
        await _request(rig, path)
    if bad == "io":
        assert caught.value is rig.store.error
    assert len(rig.store.calls) == 2
    _unchanged(rig, before)


def _scan_public(value: Any, *, forbidden=()):
    """递归扫描原对象和 JSON 形态，防止字节、图像数据 URI、裸 PNG Base64 及哨兵进入状态。"""
    assert not isinstance(value, (bytes, bytearray, memoryview))
    if isinstance(value, str):
        compact = "".join(value.split())
        assert "data:image/png" not in compact.lower() and "iVBORw0KGgo" not in compact
        assert all(secret not in value for secret in forbidden)
    elif isinstance(value, BaseModel):
        _scan_public(vars(value), forbidden=forbidden)
        _scan_public(value.model_dump(mode="json"), forbidden=forbidden)
    elif is_dataclass(value):
        for field in fields(value):
            _scan_public(getattr(value, field.name), forbidden=forbidden)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            _scan_public(key, forbidden=forbidden)
            _scan_public(item, forbidden=forbidden)
    elif isinstance(value, (Sequence, set, frozenset)):
        for item in value:
            _scan_public(item, forbidden=forbidden)


def _wire_states(states):
    """走实际服务端全量导出和客户端协议解包，重现缺省字段在线上丢失来源的问题。"""
    from civ5_agent_console.mcp_server.server import _serialize_dto

    payload = json.loads(json.dumps(_serialize_dto(states)))
    result = SimpleNamespace(is_error=False, content=[], structured_content=payload)
    outcome = unpack_mcp_tool_result(STATES, result, expected_model=CityStatesOverviewDTO)
    assert outcome.kind is McpOutcomeKind.OK
    return outcome.model


async def _scan_disclosure(rig, context, local, forbidden):
    """逐次检查公开缓存、索引、解析别名、图文和磁盘记录，防止只清理显示文本。"""
    resolver = rig.service.resolver
    entries = resolver.list_active_entries()
    for entry in entries:
        assert resolver.resolve_entity(entry.short_code) == entry
        assert resolver.resolve_entity(entry.entity_id) == entry
    assert all(resolver.resolve_entity(name) is None for name in forbidden)
    ref = context.overview_image_ref if local is None else local.image_ref
    meta = await rig.store.get_asset_meta(ref.image_ref_id)
    raw = json.loads((rig.store.root / f"{ref.image_ref_id}.meta.json").read_text(encoding="utf-8"))
    _scan_public((rig.service.cache, context, local, resolver.format_index_markdown(), entries, meta, raw),
                 forbidden=forbidden)


@pytest.mark.asyncio
@pytest.mark.parametrize("fog", [False, True])
@pytest.mark.parametrize("case,expected", [
    ("absent", ""), ("unmet", ""), ("implicit", ""), ("placeholder", ""),
    ("wire_implicit", ""), ("wire_explicit", ""), ("role_conflict", ""),
    ("conflict", ""), ("mixed", ""), ("degraded", ""), ("undated", ""),
    ("ally", ""), ("minor", "已遇城邦"),
])
async def test_enemy_city_owner_disclosure(rig, fog, case, expected):
    """两路归属名均须由本回合证据重建，重绘、同城刷新和切局均不得复用原名。"""
    session, service = rig.session, rig.service
    secrets = ("OVERVIEW_PRIVATE_OWNER", "INTEL_PRIVATE_OWNER", "PRIVATE_ALLY", "PRIVATE_OTHER")
    city = EnemyCityDTO(
        city_id="2:19", owner_id=2, owner_name=secrets[0], name="公开城市", x=3, y=2,
        hp=100, pop=7, in_fog=fog, is_at_war=True, is_minor_civ=case == "minor",
    )
    session.models[OVERVIEW].visible_enemy_cities = [city]
    session.models[INTEL].visibility = VisibilitySummaryDTO(
        visible_enemy_cities=[city.model_copy(update={"owner_name": secrets[1]})],
    )
    session.tiles = [_tile(3, 2, fog=fog, city=ExploredTileCityDTO(city_id=19, owner_id=2, name=city.name, pop=7))]
    ally = CityStateInfoDTO(
        player_id=27, team_id=27, name="日内瓦", ally_player_id=2,
        ally_name=" UNMET " if case == "placeholder" else (expected or secrets[2]),
    )
    if case not in ("implicit", "wire_implicit"):
        ally.ally_is_unmet = case == "unmet"
    if case not in ("implicit", "wire_implicit", "wire_explicit"):
        ally.ally_influence = 72
    states = [ally]
    if case == "minor":
        states = [CityStateInfoDTO(player_id=2, team_id=2, name="已遇城邦")]
    elif case == "absent":
        states = []
    elif case in ("conflict", "mixed"):
        states.append(CityStateInfoDTO(
            player_id=28, team_id=28, name="里加", ally_player_id=2,
            ally_name=secrets[3], ally_is_unmet=case == "mixed", ally_influence=80,
        ))
    elif case == "role_conflict":
        states.append(CityStateInfoDTO(player_id=2, team_id=2, name="已遇城邦"))
    elif case == "degraded":
        session.script[STATES] = _failure(STATES, "reject")
    session.models[STATES] = CityStatesOverviewDTO(
        active_player=1, city_states=states, met_city_state_count=len(states),
        **({} if case == "undated" else {"turn": 12}),
    )
    if case not in ("implicit", "undated"):
        # 按服务端完整导出、客户端重新校验。省略标志和显式 False 在线上不可区分。
        payload = session.models[STATES].model_dump(mode="json")
        if case in ("wire_implicit", "wire_explicit"):
            assert ("ally_is_unmet" in ally.model_fields_set) == (case == "wire_explicit")
            assert payload["city_states"][0]["ally_is_unmet"] is False
            explicit = ally.model_copy(update={"ally_is_unmet": False})
            assert payload["city_states"][0] == explicit.model_dump(mode="json")
        session.models[STATES] = _wire_states(session.models[STATES])
        if states:
            assert "ally_is_unmet" in session.models[STATES].city_states[0].model_fields_set
    before = deepcopy(session.models)
    context = await service.sync_turn_context()
    assert [call[0] for call in session.calls] == [*REQUIRED, *OPTIONAL]
    for refresh in (None, False, True):
        if refresh:
            session.tiles[0].city.pop = 8
        local = None if refresh is None else await service.inspect_local_map(_view(), refresh_tiles=refresh)
        cache = service.cache
        copies = [cache.overview.visible_enemy_cities, cache.intel.visibility.visible_enemy_cities]
        assert [[c.owner_name for c in row] for row in copies] == [[expected], [expected]]
        if cache.city_states is not None:
            assert all(cs.ally_name is None for cs in cache.city_states.city_states)
        if case == "minor":
            assert expected in context.scalar_digest
            assert expected in service.resolver.format_index_markdown()
        for row in copies:
            assert row == [city.model_copy(update={"owner_name": expected, "pop": None if refresh else 7})]
        assert any(o.x == 3 and o.y == 2 and o.population == (8 if refresh else 7) for o in cache.observations)
        assert cache.short_codes and [c.short_code for c in cache.short_codes] == [c.short_code for c in context.short_codes]
        assert len(session.calls) == (8 if refresh else 7)
        await _scan_disclosure(rig, context, local, secrets)
        assert session.models == before

    if expected:
        session.script[STATES] = _failure(STATES, "reject")
        switched = await service.sync_turn_context(game_id_override="game-B")
        assert switched.game_id == "game-B"
        await _scan_disclosure(rig, switched, None, (*secrets, expected))


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [
    "wire_missing", "wire_zero", "missing_turn", "missing_player", "missing_overview_player",
    "count", "duplicate", "role", "self_role", "placeholder", "player_zero",
])
async def test_minor_name_disclosure(rig, case):
    """对照零值碰撞与正常玩家零，核对城邦名在观察、双路归属及重建索引中的一致性。"""
    session, service = rig.session, rig.service
    turn = 0 if case in ("wire_missing", "wire_zero") else 12
    overview = session.models[OVERVIEW]
    overview.turn_number = session.models[META].current_turn = session.models[NOTES].turn_number = turn
    overview.active_player_id = 0
    if case == "missing_overview_player":
        overview.model_fields_set.discard("active_player_id")
    owner = 0 if case == "self_role" else 22
    name = "UNKNOWN" if case == "placeholder" else "MINOR_SENTINEL"
    city = EnemyCityDTO(city_id=f"{owner}:19", owner_id=owner, name="公开城市", owner_name="PRIVATE_OV",
                        x=3, y=2, hp=100, pop=7, is_minor_civ=True)
    overview.visible_enemy_cities = [city]
    session.models[INTEL].visibility = VisibilitySummaryDTO(
        visible_enemy_cities=[city.model_copy(update={"owner_name": "PRIVATE_INTEL"})],
    )
    session.tiles = [_tile(3, 2, city=ExploredTileCityDTO(city_id=19, owner_id=owner, name=city.name, pop=7))]
    minor = CityStateInfoDTO(player_id=owner, team_id=owner, name=name, capital_x=3, capital_y=2)
    rows = [minor]
    if case == "duplicate":
        rows.extend([minor.model_copy(update={"name": "PRIVATE_DUPLICATE"}), minor])
    if case == "role":
        rows.append(CityStateInfoDTO(player_id=23, team_id=23, name="里加", ally_player_id=owner,
                                     ally_name="PRIVATE_ROLE", ally_influence=70))
    states = CityStatesOverviewDTO(city_states=rows, met_city_state_count=len(rows))
    if turn == 0:
        implicit = _wire_states(states)
        explicit = _wire_states(states.model_copy(update={"turn": 0, "active_player": 0}))
        assert not {"turn", "active_player"} & states.model_fields_set
        assert {"turn", "active_player"} <= implicit.model_fields_set
        assert implicit == explicit and (implicit.turn, implicit.active_player) == (0, 0)
        states = implicit if case == "wire_missing" else explicit
    else:
        if case != "missing_turn":
            states.turn = turn
        if case != "missing_player":
            states.active_player = 0
        if case == "count":
            states.met_city_state_count = 0
    session.models[STATES] = states
    before = deepcopy(session.models)
    expected = name if case == "player_zero" else ""
    secrets = ("PRIVATE_OV", "PRIVATE_INTEL", "PRIVATE_DUPLICATE", "PRIVATE_ROLE")
    if not expected and case != "placeholder":
        secrets += (name,)
    context = await service.sync_turn_context()
    for refresh in (None, False, True):
        local = None if refresh is None else await service.inspect_local_map(_view(), refresh_tiles=refresh)
        cache = service.cache
        assert cache.city_states.city_states[0].name == expected
        assert cache.overview.visible_enemy_cities[0].owner_name == expected
        assert cache.intel.visibility.visible_enemy_cities[0].owner_name == expected
        assert service.resolver.resolve_entity(owner, "PLAYER").display_name == expected
        assert [o.display_name for o in cache.observations if o.key.owner_player_id == owner] == [expected]
        await _scan_disclosure(rig, context, local, secrets)
        assert session.models == before
    assert [c[0] for c in session.calls] == [*REQUIRED, *OPTIONAL, MAP]
    if expected:
        assert expected in context.scalar_digest and expected in context.short_code_table_md
        states.city_states[0].name = "新城邦"
        switched = await service.sync_turn_context("game-B")
        assert "新城邦" in switched.short_code_table_md
        await _scan_disclosure(rig, switched, None, (*secrets, expected))


@pytest.mark.asyncio
@pytest.mark.parametrize("met", ["false", True, False])
async def test_mock_ally_disclosure(rig, met):
    """用生产 MOCK 验证字符串与布尔真值的同形披露，保留编号、影响力和未遇标志。"""
    from civ5_agent_console.mcp_server._mock_v2_diplo import ensure_diplomacy_state, get_city_states_overview

    sandbox = SimpleNamespace(_v2_extensions={}, _turn_number=12, _war_teams=set())
    state = ensure_diplomacy_state(sandbox)
    major = state["major_civs"][3]
    major["name"] = "PRIVATE_MOCK"
    major["met"] = True
    positive = _wire_states(get_city_states_overview(sandbox))
    major["met"] = met
    states = _wire_states(get_city_states_overview(sandbox))
    source = states.city_states[0]
    assert (states == positive) is (met is not False)
    if met is False:
        assert source.ally_is_unmet and source.ally_name == "UNMET"
    else:
        assert (source.ally_player_id, source.ally_name, source.ally_influence) == (3, major["name"], 72)
    session = rig.session
    session.models[STATES] = states
    session.models[OVERVIEW].active_player_id = 0
    city = EnemyCityDTO(city_id="3:19", owner_id=3, name="公开城市", owner_name="PRIVATE_OWNER",
                        x=3, y=2, hp=100)
    session.models[OVERVIEW].visible_enemy_cities = [city]
    session.models[INTEL].visibility = VisibilitySummaryDTO(visible_enemy_cities=[city])
    session.tiles = [_tile(3, 2, city=ExploredTileCityDTO(city_id=19, owner_id=3, name=city.name))]
    context = await rig.service.sync_turn_context()
    for refresh in (None, False, True):
        local = None if refresh is None else await rig.service.inspect_local_map(_view(), refresh_tiles=refresh)
        cache = rig.service.cache
        assert cache.city_states.city_states[0] == source.model_copy(update={"ally_name": None})
        assert cache.overview.visible_enemy_cities[0].owner_name == ""
        assert cache.intel.visibility.visible_enemy_cities[0].owner_name == ""
        assert source.name in context.scalar_digest
        await _scan_disclosure(rig, context, local, ("PRIVATE_MOCK", "PRIVATE_OWNER"))


@pytest.mark.asyncio
@pytest.mark.parametrize("player", [0, 1])
@pytest.mark.parametrize("case", ["matched", "forged", "unmet", "missing", "conflict"])
async def test_self_ally_disclosure(rig, player, case):
    """己方盟友名必须与独立概览一致，禁止用同一编号替伪造名称或冲突记录背书。"""
    session = rig.session
    overview = session.models[OVERVIEW]
    overview.active_player_id = player
    name = {"forged": "PRIVATE_SELF", "missing": None}.get(case, overview.player_civ)
    rows = [CityStateInfoDTO(player_id=22, team_id=22, name="日内瓦", ally_player_id=player,
                             ally_name=name, ally_is_unmet=case == "unmet", ally_influence=80)]
    if case == "conflict":
        rows.append(CityStateInfoDTO(player_id=23, team_id=23, name="里加", ally_player_id=player,
                                     ally_name="PRIVATE_SELF", ally_influence=80))
    session.models[STATES] = _wire_states(CityStatesOverviewDTO(
        turn=12, active_player=player, city_states=rows, met_city_state_count=len(rows),
    ))
    context = await rig.service.sync_turn_context()
    expected = overview.player_civ if case == "matched" else None
    for refresh in (None, False, True):
        local = None if refresh is None else await rig.service.inspect_local_map(_view(), refresh_tiles=refresh)
        assert rig.service.cache.city_states.city_states == [cs.model_copy(update={"ally_name": expected}) for cs in rows]
        assert (f"盟友{overview.player_civ}" in context.scalar_digest) is bool(expected)
        await _scan_disclosure(rig, context, local, ("PRIVATE_SELF",))


def _pixels(store, ref):
    """逐张解码落盘 PNG 并固定 RGBA 通道次序，以便进行无容差的逐像素比较。"""
    path = store.resolve_local_path(ref.image_ref_id)
    with path.open("rb") as fp:
        assert fp.read(8) == b"\x89PNG\r\n\x1a\n"
    with Image.open(path) as image:
        assert image.format == "PNG"
        assert image.size == (ref.viewport.width_px, ref.viewport.height_px)
        with image.convert("RGBA") as rgba:
            assert len(rgba.getcolors(maxcolors=1_000_000)) > 1
            return rgba.tobytes()


async def _check_asset(rig, index, ref, viewport, codes):
    """从入参快照、磁盘字节和独立反序列化的元数据三方核对本图。"""
    assert isinstance(ref, ImageRefDTO)
    game, turn, png, actual_view, actual_codes = rig.store.calls[index]
    assert (game, turn) == (ref.game_id, ref.turn_number) == ("game-A", 12)
    assert actual_view == ref.viewport == viewport
    assert actual_codes == list(codes)
    assert isinstance(png, bytes)
    assert (ref.byte_size, ref.sha256) == (len(png), sha256(png).hexdigest())
    with rig.store.resolve_local_path(ref.image_ref_id).open("rb") as fp:
        assert fp.read() == png
    assert await rig.store.get_asset_meta(ref.image_ref_id) == (ref, actual_codes)
    return _pixels(rig.store, ref)


def _expected_view(cache, viewport):
    """用公开渲染与图例接口重建当次说明，避免仅凭固定关键词判为图文一致。"""
    rendered = render_map(list(cache.tiles.values()), cache.geometry, viewport, list(cache.short_codes))
    return build_dynamic_view_description(rendered.metadata), list(rendered.short_codes)


@pytest.mark.asyncio
async def test_assets_digest_survival_and_isolation(rig):
    """核对图文、存活、零往返、轻量状态及引用隔离，后续写入不得覆盖旧资产。"""
    service, session, store = rig.service, rig.session, rig.store
    session.tiles.append(_friendly(9, 7, 2))
    legend = service.get_static_legend_prompt()
    assert legend == build_static_legend_prompt() and legend
    context = await service.sync_turn_context()
    before = _snapshot(rig)
    cache = before[0]
    assert context.short_code_table_md == service.resolver.format_index_markdown()
    assert context.short_codes == list(cache.short_codes)
    assert len(context.short_codes) == 2
    own = next(c for c in context.short_codes if (c.x, c.y) == (3, 2))
    assert [s.model_dump(mode="json") for s in context.survival_snapshot] == [{
        "unit_id": 7, "short_code": own.short_code, "unit_type": "UNIT_WARRIOR", "hp": 73,
        "max_hp": 100, "x": 3, "y": 2, "alive": True,
    }]
    overview = rig.config.overview_viewport
    description, codes = _expected_view(cache, overview)
    assert codes == context.short_codes
    digest = build_scalar_digest(
        cache.overview, cache.intel, cache.metadata, city_states=cache.city_states,
        notifications=cache.notifications, limits=rig.config.digest_limits,
    )
    assert context.scalar_digest == digest + "\n\n" + description
    assert description.startswith("单图动态说明 全景") and legend not in context.scalar_digest
    first = context.overview_image_ref.model_copy(deep=True)
    first_pixels = await _check_asset(rig, 0, first, overview, codes)
    _scan_public(context)

    session.calls.clear()
    viewport = _view()
    local = await service.inspect_local_map(viewport)
    assert isinstance(local, LocalMapResult) and not session.calls
    local_description, local_codes = _expected_view(cache, viewport)
    assert local.view_description == local_description and local_description.startswith("单图动态说明 局部")
    assert local.short_codes == local_codes == [own]
    second = local.image_ref.model_copy(deep=True)
    second_pixels = await _check_asset(rig, 1, second, viewport, local_codes)
    _scan_public(local)
    assert first.image_ref_id != second.image_ref_id
    assert first_pixels != second_pixels

    # DTO 允许赋值，独占的已落盘资产、缓存及后续请求均不得与返回对象共享可变状态。
    context.overview_image_ref.game_id = "edited"
    context.overview_image_ref.viewport.overlays.clear()
    context.short_codes[0].display_name = "改名"
    local.image_ref.turn_number = 99
    local.image_ref.viewport.width_px = 1
    local.short_codes[0].entity_id = "edited"
    _unchanged(rig, before)
    third = await service.inspect_local_map(viewport, refresh_tiles=False)
    assert not session.calls and third.short_codes == local_codes
    assert await _check_asset(rig, 2, third.image_ref, viewport, local_codes) == second_pixels
    fourth = await service.sync_turn_context()
    assert await _check_asset(rig, 3, fourth.overview_image_ref, overview, codes) == first_pixels
    refs = await store.list_turn_assets("game-A", 12)
    assert refs == [first, second, third.image_ref, fourth.overview_image_ref]
    assert len({ref.image_ref_id for ref in refs}) == 4
    assert await _check_asset(rig, 0, first, overview, codes) == first_pixels
    assert await _check_asset(rig, 1, second, viewport, local_codes) == second_pixels
    assert service.get_static_legend_prompt() == legend


@pytest.mark.asyncio
async def test_public_cache_is_a_deep_snapshot(rig):
    """索引禁止增删，读取方篡改嵌套 DTO、列表及字典也不能影响后续重绘。"""
    rig.session.models[STATES].city_states = [CityStateInfoDTO(player_id=25, team_id=25, name="城邦")]
    await rig.service.sync_turn_context()
    before = _snapshot(rig)
    snapshot = rig.service.cache
    with pytest.raises(TypeError):
        snapshot.tiles[0, 0] = _tile(0, 0)
    snapshot.tiles[3, 2].friendly_units[0].hp = 1
    snapshot.short_codes[0].display_name = "污染"
    snapshot.overview.our_units.clear()
    snapshot.overview.yields["gold"] = 0
    snapshot.metadata.enabled_victories.append("污染")
    snapshot.intel.economy.gold = -500
    snapshot.city_states.city_states[0].name = "污染"
    snapshot.notifications.count = 999
    _unchanged(rig, before)
    local = await rig.service.inspect_local_map(_view())
    assert local.short_codes == [c for c in before[0].short_codes if c.x == 3 and c.y == 2]
    assert "污染" not in local.view_description


@pytest.mark.asyncio
@pytest.mark.parametrize("border", [False, True], ids=["no-border", "border-and-fog"])
async def test_fog_and_unmet_ally_do_not_leak(tmp_path, border):
    """同一场景仅改变未授权事实，全景、重绘和局部刷新均与无秘密对照逐像素一致。"""
    rig = _rig(tmp_path, border=border)
    session, service = rig.session, rig.service
    secrets = ("HIDDEN_OUR_SENTINEL", "HIDDEN_ENEMY_SENTINEL", "UNMET_ALLY_SENTINEL", "私密归属")
    viewport = _view(border=border)
    session.models[STATES] = CityStatesOverviewDTO(
        turn=12, active_player=1, met_city_state_count=1, city_states=[
            CityStateInfoDTO(
                player_id=27, team_id=27, name="日内瓦", capital_x=2, capital_y=2,
                ally_is_unmet=True, ally_player_id=5,
            ),
        ],
    )
    session.tiles = [_friendly(), _tile(4, 2, fog=True), _tile(2, 2)]
    clean = await service.sync_turn_context()
    clean_local = await service.inspect_local_map(viewport)
    clean_pixels = _pixels(rig.store, clean.overview_image_ref)
    local_pixels = _pixels(rig.store, clean_local.image_ref)

    # 故意向主字段、堆叠字段、概览与情报同时塞入雾中记录，避免只测单一路径。
    enemy = _enemy(4, 2, kind="UNIT_" + secrets[1])
    hidden = _friendly(777, 4, 2, name=secrets[0])
    hidden.visibility = "REVEALED_FOG"
    hidden.enemy_unit, hidden.enemy_units = enemy, [enemy]
    session.tiles[1] = hidden
    overview = session.models[OVERVIEW]
    overview.our_units.append(overview.our_units[0].model_copy(update={"x": 4, "unit_id": 777, "name": secrets[0]}))
    overview.visible_enemies = [enemy]
    session.models[INTEL].visibility = VisibilitySummaryDTO(visible_enemies=[enemy])
    session.models[STATES].city_states[0].ally_name = secrets[2]
    context = await service.sync_turn_context()
    assert context.short_codes == clean.short_codes
    assert context.short_code_table_md == clean.short_code_table_md
    assert context.survival_snapshot == clean.survival_snapshot
    assert {c.short_code[0] for c in context.short_codes} == {"U", "S"}
    assert _pixels(rig.store, context.overview_image_ref) == clean_pixels
    assert context.scalar_digest == clean.scalar_digest
    for refresh in (False, True):
        local = await service.inspect_local_map(viewport, refresh_tiles=refresh)
        cache = service.cache
        fog = cache.tiles[4, 2]
        assert fog.visibility == "REVEALED_FOG"
        assert not {"friendly_unit_id", "friendly_units", "enemy_unit", "enemy_units"} & fog.model_fields_set
        assert fog.friendly_unit_id is fog.friendly_units is fog.enemy_unit is fog.enemy_units is None
        assert cache.city_states.city_states[0].ally_name is None
        assert not cache.overview.visible_enemies and not cache.intel.visibility.visible_enemies
        assert [u.unit_id for u in cache.overview.our_units] == [7]
        assert service.resolver.list_active_entries() == clean.short_codes
        assert service.resolver.format_index_markdown() == clean.short_code_table_md
        assert local.short_codes == clean_local.short_codes
        assert local.view_description == clean_local.view_description
        assert _pixels(rig.store, local.image_ref) == local_pixels
        _scan_public((cache, context, local), forbidden=secrets)
    for ref in await rig.store.list_turn_assets("game-A", 12):
        _scan_public(await rig.store.get_asset_meta(ref.image_ref_id), forbidden=secrets)
        with (tmp_path / f"{ref.image_ref_id}.meta.json").open(encoding="utf-8") as fp:
            _scan_public(json.load(fp), forbidden=secrets)
    assert hidden.enemy_unit.owner_name == secrets[3]
    assert session.models[STATES].city_states[0].ally_name == secrets[2]


@pytest.mark.asyncio
@pytest.mark.parametrize("field", [
    "gold", "gold_per_turn", "science_per_turn", "culture_per_turn", "faith_per_turn", "faith_total", "happiness",
])
async def test_no_global_numeric_hud(rig, field):
    """每次只改变一个经济标量，摘要必须响应变化，全景 RGBA 每一个字节必须相同。"""
    economy = rig.session.models[INTEL].economy
    setattr(economy, field, 1357)
    first = await rig.service.sync_turn_context()
    old = rig.service.cache
    setattr(economy, field, 8642)
    second = await rig.service.sync_turn_context()
    new = rig.service.cache
    assert old.geometry == new.geometry and old.tiles == new.tiles
    assert old.observations == new.observations and first.short_codes == second.short_codes
    assert first.scalar_digest != second.scalar_digest
    assert "1357" in first.scalar_digest and "8642" in second.scalar_digest
    assert first.scalar_digest.replace("1357", "8642") == second.scalar_digest
    viewport = rig.config.overview_viewport
    before = await _check_asset(rig, 0, first.overview_image_ref, viewport, first.short_codes)
    after = await _check_asset(rig, 1, second.overview_image_ref, viewport, second.short_codes)
    assert len(before) == viewport.width_px * viewport.height_px * 4
    assert before == after

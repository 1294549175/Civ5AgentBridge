"""通过公开三端口验证快照读写、分支隔离及不确定结果的恢复。"""

import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
import json
from pathlib import Path

import pytest

from civ5_agent_console.orchestrator.game_adapter import (
    McpSessionManager, McpSessionStateEnum, create_game_adapter,
)
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.game_state import EndTurnStatusDTO, UnitTacticalContextDTO
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.schemas.orchestrator import ShortCodeEntryDTO, UnitSurvivalSnapshotDTO

from .test_layer0_session_unit import MemoryTransportHarness, Reply, build_config, ok_reply, scalar_reply
from .test_layer1_perception_unit import (
    MAP, META, NOTES, OVERVIEW, STATES, STATUS, DiskStore, Gate, ScriptSession, _friendly, _tile,
)
from .test_layer2_tail_reads import _status

SAVE = "save_turn_snapshot"
LOAD = "load_turn_snapshot"
CAPTURE = "get_pending_city_capture"
TACTICAL = "get_unit_context_and_candidates"
LIMIT = 8


def _world(*, game_id="game-A", new=False):
    """构造同为第 45 回合的独立盘面，令单位、位置、血量、序号和布局均可区分。"""
    world = ScriptSession()
    unit_id, x, y, hp, name = (21, 5, 3, 41, "新斥候") if new else (7, 3, 2, 73, "旧先锋")
    unit = world.models[OVERVIEW].our_units[0].model_copy(
        update={"unit_id": unit_id, "x": x, "y": y, "hp": hp, "name": name},
    )
    end_status = _status() if new else _status(
        can_end_turn_now=False, blocking_type_name="ENDTURN_BLOCKING_UNITS", blocking_unit_id=unit_id,
    )
    world.models[STATUS] = world.models[STATUS].model_copy(update={
        "active_session_id": game_id,
        "turn_overview_auto_seq": 52 if new else 51,
        "end_turn_status": EndTurnStatusDTO.model_validate(end_status),
    })
    world.models[OVERVIEW] = world.models[OVERVIEW].model_copy(
        update={"turn_number": 45, "our_units": [unit], "player_civ": "希腊" if new else "罗马"},
    )
    world.models[META] = world.models[META].model_copy(update={"current_turn": 45})
    world.models[STATES] = world.models[STATES].model_copy(update={"turn": 45})
    world.models[NOTES] = world.models[NOTES].model_copy(update={"turn_number": 45})
    tile = _friendly(unit_id, x, y, name)
    brief = tile.friendly_units[0].model_copy(update={"hp": hp})
    world.tiles = [tile.model_copy(update={"friendly_units": [brief]})]
    if new:
        world.tiles.append(_tile(6, 3))
    return world


class SnapshotWire(MemoryTransportHarness):
    """从内存流返回真实工具响应，只在临时目录读写测试快照。"""

    def __init__(self, root, world):
        """隔离快照文件、服务端盘面与故障注入时点。"""
        super().__init__(self.reply)
        self.root = root
        self.world = world
        self.trace = []
        self.outcome = "ok"
        self.load_gate = None
        self.load_processed = asyncio.Event()

    def write_snapshot(self, tag, world):
        """把盘面关键字段写到临时快照，使不同文件内容驱动不同读档结果。"""
        snapshot = self.root / f"{tag}.json"
        overview = world.models[OVERVIEW]
        snapshot.write_text(json.dumps({
            "game_id": world.models[STATUS].active_session_id,
            "unit_id": overview.our_units[0].unit_id,
        }), encoding="utf-8")
        return snapshot

    def reply(self, name, args):
        """记录每次下行，读档先切换远端状态，再模拟不同的回执结局。"""
        self.trace.append((name, args.copy()))
        if name == MAP:
            return ok_reply(self.world.page(args).model_dump(mode="json"))
        if name in self.world.models:
            model = self.world.models[name]
            return ok_reply(model.model_dump(mode="json"))
        if name == SAVE:
            return scalar_reply(str(self.write_snapshot(args["tag"], self.world)))
        if name == LOAD:
            path = Path(args["snapshot_path"])
            assert path.is_relative_to(self.root)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.world = _world(game_id=payload["game_id"], new=payload["unit_id"] == 21)
            self.load_processed.set()
            overview = self.world.models[OVERVIEW].model_dump(mode="json")
            if self.outcome == "invalid":
                overview["turn_number"] = True
            if self.outcome == "eof":
                return Reply(action="close")
            if self.outcome == "timeout":
                return Reply(action="hang")
            return ok_reply({
                "loaded": True, "runtime_mode": "MOCK", "snapshot_path": str(path), "overview": overview,
            })
        if name == CAPTURE:
            return ok_reply({"has_pending_capture": False})
        if name == TACTICAL:
            unit, = self.world.models[OVERVIEW].our_units
            assert args == {"unit_id": unit.unit_id}
            return ok_reply(UnitTacticalContextDTO(unit=unit).model_dump(mode="json"))
        pytest.fail(f"未预期的下行工具 {name}")

    @asynccontextmanager
    async def factory(self, config):
        """在服务端收到读档请求后允许测试暂停，保持真实客户端协议栈。"""
        async with super().factory(config) as streams:
            server = self.current_server
            handle = server._handle_tool_call

            async def handle_load(message, send):
                """仅在取消样本中保留已到达服务端的在途读档请求。"""
                if message.params["name"] == LOAD and self.load_gate is not None:
                    await self.load_gate.block()
                return await handle(message, send)

            server._handle_tool_call = handle_load
            yield streams


@pytest.fixture
async def snapshot_bundle(monkeypatch, tmp_path):
    """从包工厂创建真实端口，按需在不同临时目录建立恢复实例。"""
    instances = []

    def build(name="first", *, world=None, call_timeout=LIMIT):
        """注入内存传输并返回可观测的原始管理器与实际落图存储。"""
        root = tmp_path / name
        root.mkdir()
        store = DiskStore(root)
        wire = SnapshotWire(root, _world() if world is None else world)
        bundle = create_game_adapter(
            config=build_config(default_call_timeout_sec=call_timeout, close_timeout_sec=LIMIT),
            asset_store=store,
        )
        manager = bundle.game_port._state._session
        assert type(manager) is McpSessionManager
        monkeypatch.setattr(manager, "_transport_factory", wire.factory)
        instances.append((bundle, wire, store))
        return bundle, manager, wire, store

    yield build
    for bundle, wire, store in instances:
        if wire.load_gate is not None:
            wire.load_gate.release.set()
        if store.gate is not None:
            store.gate.release.set()
        await asyncio.wait_for(bundle.game_port.aclose(), LIMIT)


def _inspect(bundle, game_id, *, old=False, call_id="local-map"):
    """用本地地图工具读取缓存，传真实回合和带界限的视口。"""
    x, y = (3, 2) if old else (5, 3)
    return bundle.readonly_tools_port.invoke_tool(
        "TIER2_CHIEF",
        ToolCallDTO(call_id=call_id, tool_name="inspect_local_map", arguments={
            "center_x": x, "center_y": y, "radius": 1, "overlays": ["SHORT_CODE_BADGES"],
        }),
        game_id=game_id, turn_number=45,
    )


def _assert_hidden(bundle):
    """从短码端口和诊断用缓存视图验证旧索引没有任何可见入口。"""
    assert bundle.shortcode_port.resolve_entity(7, "UNIT") is None
    assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
    assert bundle.shortcode_port.format_index_markdown() == ""
    assert bundle.game_port._state.perception.cache is None


async def _assert_ports_after_load(bundle, wire, old, *, faulted=False):
    """在重同步前检查旧战术、收尾和只读地图，阻塞扫描只允许读取新鲜线证据。"""
    _assert_hidden(bundle)
    game = bundle.game_port
    before = list(wire.trace)
    async with asyncio.timeout(2):
        for call in (lambda: game.get_tactical_candidates("U1"), lambda: game.end_turn_and_wait_sync(old.turn_seq)):
            if faulted:
                with pytest.raises(GameAdapterFaultError) as error:
                    await call()
                assert error.value.fault.code == "ADAPTER_UNAVAILABLE"
            else:
                with pytest.raises(ValueError, match="同步"):
                    await call()
        result = await _inspect(bundle, old.game_id, old=True)
        assert not result.ok and result.new_image_ref is None and result.local_short_codes == []
        assert wire.trace == before
        if faulted:
            assert result.is_infra_fault and result.fault is not None
            assert result.fault.code == "ADAPTER_UNAVAILABLE"
            with pytest.raises(GameAdapterFaultError) as error:
                await game.scan_turn_blockers()
            assert error.value.fault.code == "ADAPTER_UNAVAILABLE"
            assert wire.trace == before
        else:
            assert not result.is_infra_fault and "TURN_SYNC_REQUIRED" in result.content_text
            assert "sync_turn_context" in result.content_text
            assert await game.scan_turn_blockers() == []
            assert wire.trace[len(before):] == [(STATUS, {"include_end_turn_status": True}), (CAPTURE, {})]


async def _assert_new_publication(bundle, wire, store, old, *, code):
    """逐字段核对同步、短码、存活快照与实际写入的全景图属于新盘面。"""
    context = await bundle.game_port.sync_turn_context()
    game_id = wire.world.models[STATUS].active_session_id
    assert (context.game_id, context.turn_number, context.turn_seq) == (game_id, 45, 52)
    cache = bundle.game_port._state.perception.cache
    assert cache.overview == wire.world.models[OVERVIEW]
    assert set(cache.tiles) == {(5, 3), (6, 3)}
    entry = ShortCodeEntryDTO(
        short_code=code, entity_id="1:21:WARRIOR", entity_kind="OUR_UNIT",
        display_name="新斥候", x=5, y=3, owner_player_id=1,
    )
    assert context.short_codes == [entry] and cache.short_codes == (entry,)
    assert bundle.shortcode_port.resolve_entity(code, "UNIT") == entry
    assert bundle.shortcode_port.resolve_entity(7, "UNIT") is None
    assert bundle.shortcode_port.format_index_markdown() == context.short_code_table_md
    assert context.short_code_table_md != old.short_code_table_md
    assert context.survival_snapshot == [UnitSurvivalSnapshotDTO(
        unit_id=21, short_code=code, unit_type="UNIT_WARRIOR", hp=41, max_hp=100, x=5, y=3, alive=True,
    )]
    image = context.overview_image_ref
    assert (image.game_id, image.turn_number) == (game_id, 45)
    assert image != old.overview_image_ref and image.sha256 != old.overview_image_ref.sha256
    saved_image, saved_codes = await store.get_asset_meta(image.image_ref_id)
    assert saved_image == image and saved_codes == [entry]
    png = store.resolve_local_path(image.image_ref_id).read_bytes()
    assert image.sha256 == sha256(png).hexdigest() and image.byte_size == len(png)
    local = await _inspect(bundle, game_id)
    assert local.ok and local.new_image_ref.game_id == game_id and local.local_short_codes == [entry]
    tactical = await bundle.game_port.get_tactical_candidates(code)
    assert (tactical.resolved_unit_id, tactical.short_code) == (21, code)
    assert tactical.unit_context_payload["unit"] == cache.overview.our_units[0].model_dump(mode="json")
    return context


@pytest.mark.parametrize(
    ("method", "argument"),
    [(SAVE, ""), (SAVE, "   \t "), (LOAD, ""), (LOAD, "  \n ")],
    ids=["empty-tag", "blank-tag", "empty-path", "blank-path"],
)
async def test_layer2_bundle_snapshot_blank_arguments_stay_local(snapshot_bundle, method, argument):
    """验证参数前拒先于传输启动，临时目录内也没有落盘。"""
    bundle, manager, wire, _ = snapshot_bundle()
    with pytest.raises(ValueError):
        await getattr(bundle.game_port, method)(argument)
    assert wire.trace == [] and wire.generation_count == 0 and manager._owner_task is None
    assert list(wire.root.iterdir()) == []


async def test_layer2_bundle_snapshot_save_keeps_published_turn(snapshot_bundle):
    """保存仅增加一次保存下行，保持原身份、短码、概览与 A/B 缓存查询。"""
    bundle, _, wire, store = snapshot_bundle()
    game = bundle.game_port
    old = await game.sync_turn_context()
    state = game._state
    turn, cache = state.require_turn(), state.perception.cache
    image_count = len(store.calls)
    before = len(wire.trace)
    path = Path(await game.save_turn_snapshot("save-only"))
    assert path == wire.root / "save-only.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {"game_id": "game-A", "unit_id": 7}
    assert wire.trace[before:] == [(SAVE, {"tag": "save-only"})]
    assert state.require_turn() is turn and state.perception.cache == cache
    assert len(store.calls) == image_count
    assert bundle.shortcode_port.resolve_entity("U1", "UNIT") == old.short_codes[0]
    assert bundle.shortcode_port.format_index_markdown() == old.short_code_table_md
    local = await _inspect(bundle, old.game_id, old=True)
    assert local.ok and local.local_short_codes == old.short_codes
    assert (await game.get_tactical_candidates("U1")).resolved_unit_id == 7


@pytest.mark.parametrize(("game_id", "code"), [("game-B", "U1"), ("game-A", "U2")], ids=["cross-game", "same-turn"])
async def test_layer2_bundle_snapshot_load_isolates_branch(snapshot_bundle, game_id, code):
    """跨局重新编号，同局同回合保留编号历史，两者均隔离旧回合身份。"""
    bundle, _, wire, store = snapshot_bundle()
    game = bundle.game_port
    old = await game.sync_turn_context()
    old_identity = game._state.require_turn()
    expected = _world(game_id=game_id, new=True)
    path = wire.write_snapshot("next", expected)
    before = len(wire.trace)

    result = await game.load_turn_snapshot(str(path))
    assert result.loaded and result.runtime_mode == "MOCK" and Path(result.snapshot_path) == path
    assert result.overview == expected.models[OVERVIEW]
    assert wire.trace[before:] == [(LOAD, {"snapshot_path": str(path)})]
    await _assert_ports_after_load(bundle, wire, old)

    await _assert_new_publication(bundle, wire, store, old, code=code)
    assert game._state.require_turn().branch is not old_identity.branch
    if game_id != old.game_id:
        before = list(wire.trace)
        rejected = await _inspect(bundle, old.game_id, old=True)
        assert not rejected.ok and not rejected.is_infra_fault and rejected.new_image_ref is None
        assert "TURN_CONTEXT_MISMATCH" in rejected.content_text and "sync_turn_context" in rejected.content_text
        assert wire.trace == before
    else:
        assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None


async def test_layer2_bundle_snapshot_load_queues_behind_old_image(snapshot_bundle):
    """旧同步已落图但未发布时排入读档，随后旧分支调用不能取得新图或旧索引。"""
    bundle, _, wire, store = snapshot_bundle()
    game = bundle.game_port
    old = await game.sync_turn_context()
    path = wire.write_snapshot("queued", _world(game_id="game-B", new=True))
    store.gate = Gate()

    async def start(group, invoke):
        """等任务执行到共享锁的首次挂起，从而固定同步、加载和旧读的顺序。"""
        entered = asyncio.Event()

        async def run():
            """发出到达信号，随后立即进入真实公开入口。"""
            entered.set()
            return await invoke()

        work = group.create_task(run())
        await entered.wait()
        return work

    async def queued_tactical():
        """捕获旧分支 A 请求的故障，以便同时收集 B 的纠偏回执。"""
        with pytest.raises(GameAdapterFaultError) as error:
            await game.get_tactical_candidates("U1")
        assert error.value.fault.code == "STALE_BRANCH"

    async with asyncio.timeout(LIMIT), asyncio.TaskGroup() as group:
        sync = group.create_task(game.sync_turn_context())
        await store.gate.entered.wait()
        assert len(store.calls) == 2 and not bundle.shortcode_port.format_index_markdown()
        trace = list(wire.trace)
        load = await start(group, lambda: game.load_turn_snapshot(str(path)))
        tactical = await start(group, queued_tactical)
        read = await start(group, lambda: _inspect(bundle, old.game_id, old=True, call_id="queued-read"))
        assert all(not task.done() for task in (sync, load, tactical, read))
        assert wire.trace == trace
        store.gate.release.set()
    assert sync.result().game_id == old.game_id
    assert load.result().overview.player_civ == "希腊"
    assert wire.trace[len(trace):] == [(LOAD, {"snapshot_path": str(path)})]
    assert len(store.calls) == 2
    rejected = read.result()
    assert rejected.call_id == "queued-read" and not rejected.ok and not rejected.is_infra_fault
    assert "STALE_BRANCH" in rejected.content_text and "sync_turn_context" in rejected.content_text
    assert rejected.new_image_ref is None and rejected.local_short_codes == []
    _assert_hidden(bundle)
    context = await _assert_new_publication(bundle, wire, store, sync.result(), code="U1")
    assert context.overview_image_ref.image_ref_id != sync.result().overview_image_ref.image_ref_id
    assert [call[0] for call in store.calls] == ["game-A", "game-A", "game-B", "game-B"]


@pytest.mark.parametrize("outcome", ["invalid", "eof", "timeout", "cancel"], ids=[
    "invalid-payload", "wire-eof", "wire-timeout", "cancelled-in-flight",
])
async def test_layer2_bundle_snapshot_unknown_load_result_hides_old_turn(snapshot_bundle, outcome):
    """真实非法回包、断连、超时或取消后封存旧视野，显式同步才发布新事实。"""
    bundle, manager, wire, store = snapshot_bundle(call_timeout=0.6 if outcome == "timeout" else LIMIT)
    game = bundle.game_port
    old = await game.sync_turn_context()
    old_branch = game._state.require_turn().branch
    old_blocker, = await game.scan_turn_blockers()
    assert (old_blocker.blocker_type, old_blocker.entity_ref) == ("ENDTURN_BLOCKING_UNITS", "U1")
    path = wire.write_snapshot("uncertain", _world(new=True))
    wire.outcome = outcome
    if outcome == "cancel":
        wire.load_gate = Gate()
        async with asyncio.timeout(LIMIT), asyncio.TaskGroup() as group:
            load = group.create_task(game.load_turn_snapshot(str(path)))
            await wire.load_gate.entered.wait()
            _assert_hidden(bundle)
            load.cancel()
            with pytest.raises(asyncio.CancelledError):
                await load
            wire.load_gate.release.set()
            await wire.load_processed.wait()
    else:
        with pytest.raises(GameAdapterFaultError) as error:
            await asyncio.wait_for(game.load_turn_snapshot(str(path)), LIMIT)
        assert error.value.fault.tool_name == LOAD
        if outcome == "invalid":
            assert error.value.fault.code in {"SNAPSHOT_LOAD_FAILED", "MCP_RESPONSE_SCHEMA_INVALID"}
        elif outcome == "timeout":
            assert error.value.fault.code == "MCP_CALL_TIMEOUT"

    faulted = manager.state is McpSessionStateEnum.FAULTED
    assert faulted is (outcome in {"eof", "timeout"})
    assert game._state._branch is not old_branch
    await _assert_ports_after_load(bundle, wire, old, faulted=faulted)
    assert [args for name, args in wire.trace if name == LOAD] == [{"snapshot_path": str(path)}]
    assert wire.generation_count == 1
    if faulted:
        await game.aclose()
        bundle, _, replacement, store = snapshot_bundle("recovery", world=wire.world)
        assert replacement.generation_count == 0
        _assert_hidden(bundle)
        wire = replacement
    await _assert_new_publication(bundle, wire, store, old, code="U1" if faulted else "U2")
    assert bundle.game_port._state.require_turn().branch is not old_branch

"""通过公开三端口验证惰性会话、操作串行和实例故障边界。"""

import asyncio
from contextlib import asynccontextmanager
import json

import pytest

from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterBundle, McpSessionManager, McpSessionStateEnum, create_game_adapter,
)
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.schemas.orchestrator import ReadOnlyToolResultDTO, TailSyncStatusEnum

from .test_layer0_session_unit import MemoryTransportHarness, Reply, build_config, ok_reply, scalar_reply
from .test_layer1_perception_unit import MAP, OVERVIEW, DiskStore, Gate, ScriptSession
from .test_layer2_tail_sync import _research, _wait
from .test_layer2_write_confirm import _make_confirm_reply
from .test_layer2_write_exec import _ROUTES, _command

SAVE = "save_turn_snapshot"
LOAD = "load_turn_snapshot"
END = "end_turn"
WAIT = "wait_for_next_turn"
STEP = next(route for route in _ROUTES if route.tool == "execute_unit_step")
RESEARCH = "set_research_tech"
TOKEN = "bundle-confirmation-fixture"
ROLES = ("TIER1_ADVISOR", "TIER2_CHIEF")
LIMIT = 8


class BundleWire(MemoryTransportHarness):
    """保留真实 MCP 双向流，在服务端收包边界控制屏障与故障。"""

    def __init__(self, root):
        """准备独立回合数据、屏障、关闭计数和临时快照路径。"""
        super().__init__(self.reply)
        self.root = root
        self.world = ScriptSession()
        self.gate = Gate()
        self.init_gate = None
        self.pause = None
        self.arrivals = []
        self.owners = []
        self.exits = []
        self.disconnect_write = False

    def reply(self, name, args):
        """用真实 JSON-RPC 回包驱动感知、写确认和回合推进。"""
        if name == MAP:
            return ok_reply(self.world.page({key: value for key, value in args.items() if value is not None}).model_dump(mode="json"))
        if name in self.world.models:
            return ok_reply(self.world.models[name].model_dump(mode="json"))
        if name == SAVE:
            return scalar_reply(str(self.root / f"{args['tag']}.json"))
        if name == LOAD:
            return ok_reply({
                "loaded": True, "runtime_mode": "MOCK", "snapshot_path": args["snapshot_path"],
                "overview": self.world.models[OVERVIEW].model_dump(mode="json"),
            })
        if name == STEP.tool:
            if "confirm_token" not in args:
                return ok_reply(_make_confirm_reply(name, risk_category=STEP.risk, token=TOKEN).raw_payload)
            assert args["confirm_token"] == TOKEN
            return ok_reply(STEP.payload)
        if name == RESEARCH:
            if self.disconnect_write:
                return Reply(action="close")
            return ok_reply({"executed": True, "tech_type": "TECH_POTTERY", "tech_id": 4, "free_techs_after": 1})
        if name == END:
            return ok_reply({
                "turn_ended": True, "ended_turn_number": 12, "status": "WAITING_NEXT_TURN",
                "auto_skipped_unit_ids": [],
            })
        if name == WAIT:
            return ok_reply(_wait(seq=10, ready=True))
        pytest.fail(f"未预期的下行工具 {name}")

    @asynccontextmanager
    async def factory(self, config):
        """观察真实 Owner，并控制握手应答或指定工具的处理时机。"""
        self.owners.append(asyncio.current_task())
        try:
            async with super().factory(config) as streams:
                server = self.current_server
                init_gate = self.init_gate
                if init_gate is not None:
                    send_response = server._send

                    async def send_with_init_gate(send, request_id, result):
                        """收到 initialize 后扣住真实握手应答，维持 STARTING。"""
                        if "protocolVersion" in result:
                            await init_gate.block()
                        await send_response(send, request_id, result)

                    server._send = send_with_init_gate

                handle = server._handle_tool_call

                async def handle_with_gate(message, send):
                    """先记录已收到的请求，再决定是否允许服务端回包。"""
                    name, args = message.params["name"], message.params["arguments"]
                    self.arrivals.append((name, args.copy()))
                    if self.pause is not None and self.pause(name, args):
                        await self.gate.block()
                    return await handle(message, send)

                server._handle_tool_call = handle_with_gate
                yield streams
        finally:
            self.exits.append(asyncio.current_task())


@pytest.fixture
async def make_bundle(monkeypatch, tmp_path):
    """保留工厂装配的管理器和 ClientSession，每个实例只替换传输工厂。"""
    instances = []

    def build(name="initial"):
        """创建独立的临时资产目录和一套真实端口。"""
        root = tmp_path / name
        root.mkdir()
        wire = BundleWire(root)
        bundle = create_game_adapter(
            config=build_config(default_call_timeout_sec=LIMIT, close_timeout_sec=LIMIT),
            asset_store=DiskStore(root),
        )
        assert isinstance(bundle, GameAdapterBundle)
        manager = bundle.game_port._state._session
        assert type(manager) is McpSessionManager
        monkeypatch.setattr(manager, "_transport_factory", wire.factory)
        instances.append((bundle, wire))
        return bundle, manager, wire

    yield build
    for bundle, wire in instances:
        wire.gate.release.set()
        await asyncio.wait_for(bundle.game_port.aclose(), LIMIT)


async def _start(group, invoke):
    """等待任务运行至首次挂起，由已占用的操作锁固定排队顺序。"""
    started = asyncio.Event()

    async def run():
        """在同一次调度内发出信号并进入公开调用。"""
        started.set()
        return await invoke()

    task = group.create_task(run())
    await started.wait()
    return task


def _read(bundle, call_id="read", *, role=ROLES[0], game_id="game-A", size=2):
    """构造带独立回执标识与可回显参数的真实 B 端调用。"""
    return bundle.readonly_tools_port.invoke_tool(
        role, ToolCallDTO(call_id=call_id, tool_name=MAP, arguments={"page_size": size}),
        game_id=game_id, turn_number=12,
    )


async def _assert_unavailable(bundle, wire):
    """逐项验证关闭或故障时七个 A 方法及 B、短码端口均快速失效。"""
    game = bundle.game_port
    trace = list(wire.arrivals)
    requests = (
        (game.sync_turn_context, ()),
        (game.get_tactical_candidates, ("U1",)),
        (game.execute_command, (_research(),)),
        (game.scan_turn_blockers, ()),
        (game.end_turn_and_wait_sync, (9,)),
        (game.save_turn_snapshot, ("after-stop",)),
        (game.load_turn_snapshot, (str(wire.root / "before-stop.json"),)),
    )
    async with asyncio.timeout(2):
        for method, args in requests:
            with pytest.raises(GameAdapterFaultError) as error:
                await method(*args)
            assert error.value.fault.code == "ADAPTER_UNAVAILABLE", method.__name__
        for role in ROLES:
            result = await _read(bundle, role, role=role)
            assert isinstance(result, ReadOnlyToolResultDTO)
            assert (result.call_id, result.tool_name, result.ok, result.is_infra_fault) == (role, MAP, False, True)
            assert result.fault is not None and result.fault.code == "ADAPTER_UNAVAILABLE"
    assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
    assert bundle.shortcode_port.format_index_markdown() == ""
    assert wire.arrivals == trace and wire.generation_count == 1


async def test_layer2_bundle_lazy_start_and_concurrent_response_matching(make_bundle):
    """本地三端口零启动，首次并发只派生一代，随后跨端口回包逐一配对。"""
    bundle, manager, wire = make_bundle()
    advisor, chief = [bundle.readonly_tools_port.list_tool_specs(role) for role in ROLES]
    assert advisor == chief and {item.name for item in advisor} >= {MAP, "inspect_local_map"}
    assert bundle.shortcode_port.resolve_entity("U1", "UNIT") is None
    assert bundle.shortcode_port.format_index_markdown() == ""
    assert wire.generation_count == 0 and manager._owner_task is None
    assert manager.state is McpSessionStateEnum.IDLE

    game = bundle.game_port
    init_gate = wire.init_gate = Gate()
    async with asyncio.timeout(LIMIT), asyncio.TaskGroup() as tasks:
        try:
            first = tasks.create_task(game.save_turn_snapshot("first-0"))
            await init_gate.entered.wait()
            owner = manager._owner_task
            assert owner is not None and not owner.done() and wire.owners == [owner]
            assert manager.state is McpSessionStateEnum.STARTING
            assert not manager.is_ready and not first.done()

            others = []
            for index in range(1, 6):
                tag = f"first-{index}"
                others.append(await _start(tasks, lambda: game.save_turn_snapshot(tag)))
            # 首个调用在握手期间持锁，其余五个调用都已进入操作锁队列。
            assert len(game._state._lock._waiters or ()) == len(others)
            assert all(not task.done() for task in others)
            assert manager.state is McpSessionStateEnum.STARTING
            assert wire.current_server.methods == ["initialize"]
            assert wire.arrivals == []
        finally:
            init_gate.release.set()
    assert wire.generation_count == 1
    assert wire.current_server.methods.count("initialize") == 1
    assert wire.owners == [owner] and manager._owner_task is owner
    assert [task.result() for task in (first, *others)] == [
        str(wire.root / f"first-{index}.json") for index in range(6)
    ]

    context = await game.sync_turn_context()
    assert (context.game_id, context.turn_number, context.turn_seq) == ("game-A", 12, 9)
    async with asyncio.timeout(LIMIT), asyncio.TaskGroup() as tasks:
        pairs = [
            (
                tasks.create_task(game.save_turn_snapshot(f"pair-{index}")),
                tasks.create_task(_read(bundle, f"call-{index}", role=ROLES[index % 2], size=index)),
            )
            for index in range(3, 9)
        ]
    for index, (save, read) in enumerate(pairs, 3):
        assert save.result() == str(wire.root / f"pair-{index}.json")
        result = read.result()
        assert (result.ok, result.call_id, result.tool_name) == (True, f"call-{index}", MAP)
        assert json.loads(result.content_text)["page_size"] == index
    assert wire.generation_count == 1 and manager._owner_task is owner
    assert wire.current_server.methods.count("initialize") == 1
    assert wire.current_server.overlap_count == 0


@pytest.mark.parametrize(
    "phase", ["sync", "load", "confirm", "tail"], ids=["sync", "load", "write-confirm", "tail-wait"],
)
async def test_layer2_bundle_shared_lock_event_interleaving(make_bundle, phase):
    """在四种在途远程操作中固定屏障，跨分支排队者应失效，其余按入锁顺序完成。"""
    bundle, _, wire = make_bundle()
    game = bundle.game_port
    old = await game.sync_turn_context()
    old_asset_count = len(list(wire.root.glob("*.png")))

    if phase == "sync":
        # 换局同步中，A/B 已经提交的旧分支请求不能进入新局。
        active = lambda: game.sync_turn_context("game-B")
        wire.pause = lambda name, args: name == OVERVIEW
    elif phase == "load":
        active = lambda: game.load_turn_snapshot(str(wire.root / "new.json"))
        wire.pause = lambda name, args: name == LOAD
    elif phase == "confirm":
        active = lambda: game.execute_command(_command(STEP))
        wire.pause = lambda name, args: name == STEP.tool and "confirm_token" in args
    else:
        active = lambda: game.end_turn_and_wait_sync(old.turn_seq)
        wire.pause = lambda name, args: name == WAIT

    async def queued_save():
        """换局或读档后，捕获 A 的旧分支错误以便同时检查 B 的纠偏回执。"""
        if phase in ("sync", "load"):
            with pytest.raises(GameAdapterFaultError) as error:
                await game.save_turn_snapshot("queued")
            assert error.value.fault.code == "STALE_BRANCH"
            return None
        return await game.save_turn_snapshot("queued")

    async with asyncio.timeout(LIMIT), asyncio.TaskGroup() as tasks:
        running = tasks.create_task(active())
        await wire.gate.entered.wait()
        before = list(wire.arrivals)
        save = await _start(tasks, queued_save)
        read = await _start(tasks, lambda: _read(bundle, "queued"))
        assert not save.done() and not read.done() and wire.arrivals == before
        wire.gate.release.set()

    result = read.result()
    assert result.call_id == "queued"
    if phase == "sync":
        context = running.result()
        assert context.game_id == "game-B" and context.overview_image_ref != old.overview_image_ref
        assert result.ok is False and result.is_infra_fault is False and "STALE_BRANCH" in result.content_text
        mismatch = await _read(bundle, "old-game")
        assert not mismatch.ok and not mismatch.is_infra_fault
        assert "TURN_CONTEXT_MISMATCH" in mismatch.content_text and "sync_turn_context" in mismatch.content_text
        assert len(list(wire.root.glob("*.png"))) == old_asset_count + 1
        assert not any(name == MAP and args["page_size"] == 2 for name, args in wire.arrivals)
        assert (await _read(bundle, "new-game", game_id="game-B")).ok
    elif phase == "load":
        assert running.result().loaded
        assert result.ok is False and result.is_infra_fault is False and "STALE_BRANCH" in result.content_text
        assert bundle.shortcode_port.format_index_markdown() == ""
        assert len(list(wire.root.glob("*.png"))) == old_asset_count
    else:
        assert save.result() == str(wire.root / "queued.json")
        if phase == "confirm":
            receipt = running.result()
            assert receipt.ok and receipt.side_effect_committed and receipt.confirm_token_auto_consumed
            attempts = [args for name, args in before if name == STEP.tool]
            assert len(attempts) == 2 and attempts[1] == attempts[0] | {"confirm_token": TOKEN}
            assert result.ok and [name for name, _ in wire.arrivals[len(before):]] == [SAVE, MAP]
        else:
            assert running.result().status is TailSyncStatusEnum.NEXT_TURN_READY
            assert not result.ok and not result.is_infra_fault and "TURN_SYNC_REQUIRED" in result.content_text
            assert [name for name, _ in wire.arrivals[len(before):]] == [SAVE]
    if phase in ("sync", "load"):
        assert save.result() is None and result.new_image_ref is None and result.local_short_codes == []
        assert (SAVE, {"tag": "queued"}) not in wire.arrivals
        assert not any(name == MAP and args["page_size"] == 2 for name, args in before)
        if phase == "load":
            assert wire.arrivals == before
        assert "sync_turn_context" in result.content_text
    assert wire.generation_count == 1 and wire.current_server.overlap_count == 0


async def test_layer2_bundle_cross_task_close_drains_once(make_bundle):
    """多个调用者共用关闭结果，持锁下行先收尾，排队请求与新调用均被拒绝。"""
    bundle, manager, wire = make_bundle()
    game = bundle.game_port
    await game.sync_turn_context()
    wire.pause = lambda name, args: name == SAVE and args["tag"] == "in-flight"

    async def queued_save():
        """确认关闭标志会在旧请求取得操作锁时拒绝它。"""
        with pytest.raises(GameAdapterFaultError) as error:
            await game.save_turn_snapshot("queued-before-close")
        assert error.value.fault.code == "ADAPTER_UNAVAILABLE"

    async with asyncio.timeout(LIMIT), asyncio.TaskGroup() as tasks:
        saving = tasks.create_task(game.save_turn_snapshot("in-flight"))
        await wire.gate.entered.wait()
        queued = await _start(tasks, queued_save)
        owner = manager._owner_task
        closers = [await _start(tasks, game.aclose) for _ in range(4)]
        assert all(not task.done() for task in (*closers, queued))
        assert wire.exits == []
        await _assert_unavailable(bundle, wire)
        wire.gate.release.set()
    assert saving.result() == str(wire.root / "in-flight.json")
    assert [task.result() for task in closers] == [None] * 4
    await game.aclose()
    assert wire.owners == wire.exits == [owner] and owner.done()
    assert manager.state is McpSessionStateEnum.CLOSED
    assert not any(args.get("tag") == "queued-before-close" for _, args in wire.arrivals)
    await _assert_unavailable(bundle, wire)


async def test_layer2_bundle_fault_latches_until_explicit_rebuild(make_bundle):
    """真实写回执丢失后锁定旧实例，外层显式重建与同步不会重放历史或未决写。"""
    bundle, manager, wire = make_bundle()
    game = bundle.game_port
    context = await game.sync_turn_context()
    completed = _research()
    pending = completed.model_copy(update={"command_id": "lost-research", "params": {"tech": 5}})
    assert (await game.execute_command(completed)).side_effect_committed
    await game.sync_turn_context()
    wire.disconnect_write = True
    with pytest.raises(GameAdapterFaultError):
        await game.execute_command(pending)
    assert manager.state is McpSessionStateEnum.FAULTED
    ledger, = game._commands._kernel.unresolved_writes
    assert ledger.command_id == pending.command_id and ledger.tool_name == RESEARCH
    write_trace = [args for name, args in wire.arrivals if name == RESEARCH]
    assert write_trace == [{"tech": 4}, {"tech": 5}]
    await _assert_unavailable(bundle, wire)
    await game.aclose()
    assert wire.generation_count == len(wire.exits) == 1

    replacement, new_manager, new_wire = make_bundle("rebuilt")
    assert new_manager is not manager
    assert replacement.game_port._commands._kernel.unresolved_writes == ()
    assert replacement.shortcode_port.resolve_entity("U1") is None
    with pytest.raises(ValueError, match="同步"):
        await replacement.game_port.get_tactical_candidates("U1")
    with pytest.raises(ValueError, match="同步"):
        await replacement.game_port.end_turn_and_wait_sync(context.turn_seq)
    rejected = await _read(replacement, "before-sync")
    assert not rejected.ok and not rejected.is_infra_fault and "TURN_SYNC_REQUIRED" in rejected.content_text
    assert new_wire.generation_count == 0 and new_wire.arrivals == []
    rebuilt = await replacement.game_port.sync_turn_context()
    assert (rebuilt.game_id, rebuilt.turn_number, rebuilt.turn_seq) == (
        context.game_id, context.turn_number, context.turn_seq,
    )
    assert replacement.shortcode_port.resolve_entity("U1", "UNIT") is not None
    assert (await _read(replacement, "after-sync")).ok
    assert new_wire.generation_count == 1
    assert all(name != RESEARCH for name, _ in new_wire.arrivals)
    assert game._commands._kernel.unresolved_writes == (ledger,)

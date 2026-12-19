"""E1 的双通道状态、读档和实体继承离线验证。"""

import asyncio
import os
import shutil
from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

from civ5_agent_console.orchestrator.game_adapter import layer2_snapshots, layer2_state
from civ5_agent_console.orchestrator.game_adapter.config import GameAdapterTransportConfig, StreamableHttpTransportConfig
from civ5_agent_console.orchestrator.game_adapter.layer2_entities import (
    native_id, player_id, prepare_upgrade, record_confirmed_upgrade, resolve_target,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_snapshots import SnapshotOperations
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionStateEnum as State
from civ5_agent_console.orchestrator.game_adapter.protocol import (
    McpOutcomeKind, McpToolCallOutcome, build_adapter_fault_error,
)
from civ5_agent_console.orchestrator.game_adapter.short_codes import EntityKey, EntityObservation
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError, OrchestratorConfigError
from civ5_agent_console.schemas.bridge import LoadSnapshotResultDTO
from civ5_agent_console.schemas.game_state import TurnOverviewDTO
from civ5_agent_console.schemas.orchestrator import ShortCodeEntityKindEnum as Kind
from civ5_agent_console.schemas.world_map import ExploredMapDTO, UnitMissionResultDTO

from .test_layer0_integration import MOCK, stdio_config, stdio_processes
from .test_layer0_session_unit import build_config, build_manager, scalar_reply, wait_for_state
from .test_layer1_perception_unit import (
    INTEL, MAP, META, NOTES, OVERVIEW, STATES, STATUS, DiskStore, Gate, ScriptSession, _enemy, _friendly, _tile,
)


def _mission_reply(result, *, compact=False):
    """按 M2 序列化并重建模型，同时覆盖省略可选默认字段的载荷。"""
    raw = result.model_dump(mode="json", exclude_unset=compact)
    return McpToolCallOutcome(
        McpOutcomeKind.OK, "execute_unit_mission", raw, model=UnitMissionResultDTO.model_validate(raw),
    )


class Script(ScriptSession):
    """沿用感知分页和响应夹具，补充测试扩展调用记录。"""

    state = State.IDLE
    saves = 0
    loads = 0
    close_count = 0
    path = "saved.json"
    loaded = True
    requested = "saved.json"
    returned = "C:/snapshot/saved.json"
    defect = None

    async def call_tool(self, name, args, **kwargs):
        """逐次核对下行参数和标量开关，记录只读补取次数。"""
        if name == "save_turn_snapshot":
            self.saves += 1
            assert args == {"tag": "test"} and kwargs == {"allow_scalar_str": True}
            return McpToolCallOutcome(McpOutcomeKind.OK, name, self.path)
        if name == "load_turn_snapshot":
            self.loads += 1
            assert args == {"snapshot_path": self.requested}
            assert kwargs == {"expected_model": LoadSnapshotResultDTO}
            if name in self.gates:
                await self.gates[name].block()
            model = LoadSnapshotResultDTO(
                loaded=self.loaded, runtime_mode="MOCK", snapshot_path=self.returned, overview=self.models[OVERVIEW],
            )
            raw = model.model_dump(mode="json")
            if self.defect == "loaded":
                raw["loaded"] = "true"
            if self.defect == "turn":
                raw["overview"]["turn_number"] = True
            if self.defect == "mode":
                del raw["runtime_mode"]
            if self.defect == "missing_owner":
                raw["overview"] = {"turn_number": 12, "player_civ": "Rome"}
            if self.defect in ("owner_zero", "owner_bool", "owner_negative"):
                raw["overview"]["active_player_id"] = {
                    "owner_zero": 0, "owner_bool": False, "owner_negative": -1,
                }[self.defect]
            if self.defect == "blank_civ":
                raw["overview"]["player_civ"] = " "
            model = LoadSnapshotResultDTO.model_validate(raw)
            return McpToolCallOutcome(McpOutcomeKind.OK, name, raw, model=model)
        if "confirmation_sent" in kwargs:
            assert name == OVERVIEW
            self.reread_sent = kwargs.pop("confirmation_sent")
        response = await super().call_tool(name, args, **kwargs)
        if name in (OVERVIEW, MAP) and name not in self.script:
            raw = response.model.model_dump(mode="json")
            return replace(response, raw_payload=raw, model=type(response.model).model_validate(raw))
        return response

    async def aclose(self):
        """计数以验证共享关闭只执行一次。"""
        self.close_count += 1
        self.state = State.CLOSED


@pytest.fixture
def rig(monkeypatch, tmp_path):
    """注入脚本传输并保持真实感知、磁盘存储与索引。"""
    script = Script()
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    state = AdapterState(config=build_config(), asset_store=DiskStore(tmp_path))
    return state, script, SnapshotOperations(state)


@pytest.mark.parametrize("name", ["put_png", "get_asset_meta", "list_turn_assets", "resolve_local_path"])
def test_layer2_dependencies(tmp_path, name):
    """逐方法检查资产端口同步与异步约束。"""
    store = DiskStore(tmp_path)
    setattr(store, name, store.put_png if name == "resolve_local_path" else store.resolve_local_path)
    with pytest.raises(OrchestratorConfigError):
        AdapterState(config=build_config(), asset_store=store)


async def test_layer2_first_calls_and_fault_rebuild(monkeypatch, tmp_path):
    """真实 Owner 经内存流首次并发，掉线后显式关闭重建，观察调用次数与响应。"""
    calls = []

    def handler(name, args):
        """回显不同标识，识别串号及静默重试。"""
        calls.append((name, args["tag"]))
        return scalar_reply(args["tag"] + ".json")

    store = DiskStore(tmp_path)
    for generation in range(2):
        manager, harness = build_manager(handler)
        monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: manager)
        state = AdapterState(config=build_config(), asset_store=store)
        snapshots = SnapshotOperations(state)
        try:
            assert not state.format_index_markdown() and not state.resolve_entity("U1")
            assert harness.generation_count == 0
            with pytest.raises(ValueError):
                state.require_turn()
            tags = [f"g{generation}-{i}" for i in range(8)]
            paths = await asyncio.wait_for(asyncio.gather(*(snapshots.save_turn_snapshot(t) for t in tags)), 5)
            assert paths == [t + ".json" for t in tags]
            assert calls[-8:] == [("save_turn_snapshot", t) for t in tags]
            await harness.drop_latest_connection()
            await wait_for_state(manager, State.FAULTED)
            with pytest.raises(GameAdapterFaultError):
                await snapshots.save_turn_snapshot("never")
            assert harness.generation_count == 1 and len(calls) == 8 * (generation + 1)
        finally:
            await asyncio.wait_for(asyncio.gather(state.aclose(), state.aclose()), 5)
        assert manager.state is State.CLOSED


async def test_layer2_close_drain(rig):
    """关闭先拒新调用再等待在途操作，取消一个关闭者不影响其余调用。"""
    state, script, snapshots = rig
    await state.synchronize()
    async with state.operation():
        tasks = [asyncio.create_task(state.aclose()) for _ in range(3)]
        await asyncio.sleep(0)
        tasks[0].cancel()
        assert not state.resolve_entity("U1") and not state.format_index_markdown()
        with pytest.raises(GameAdapterFaultError):
            await asyncio.wait_for(snapshots.save_turn_snapshot("test"), 1)
        assert script.close_count == 0
    results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 2)
    assert isinstance(results[0], asyncio.CancelledError) and results[1:] == [None, None]
    await state.aclose()
    with pytest.raises(GameAdapterFaultError):
        await state.synchronize()
    assert script.close_count == 1 and script.saves == 0


async def test_layer2_rebuild_requires_sync(rig, monkeypatch, tmp_path):
    """空闲故障立即遮蔽旧索引，重建后同步前不得恢复旧局收尾。"""
    state, script, _ = rig
    await state.synchronize()
    old = state.require_turn()
    script.state = State.FAULTED
    assert not state.resolve_entity("U1") and not state.format_index_markdown()
    with pytest.raises(GameAdapterFaultError):
        await state.synchronize()
    await state.aclose()
    replacement = Script()
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: replacement)
    directory = tmp_path / "rebuilt"
    directory.mkdir()
    rebuilt = AdapterState(config=build_config(), asset_store=DiskStore(directory))
    with pytest.raises(ValueError):
        rebuilt.require_turn()
    assert not replacement.calls
    await rebuilt.synchronize()
    assert rebuilt.require_turn() != old and rebuilt.resolve_entity("U1")
    await rebuilt.aclose()


async def test_layer2_load_waits_for_image(monkeypatch, tmp_path):
    """在真实落图与发布之间排队读档，确保旧图不在新局发布。"""
    script = Script()
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    store = DiskStore(tmp_path)
    store.gate = Gate()
    state = AdapterState(config=build_config(), asset_store=store)
    sync = asyncio.create_task(state.synchronize())
    await asyncio.wait_for(store.gate.entered.wait(), 3)
    load = asyncio.create_task(SnapshotOperations(state).load_turn_snapshot("saved.json"))
    await asyncio.sleep(0)
    assert not script.loads and not state.resolve_entity("U1")
    store.gate.release.set()
    context, result = await asyncio.wait_for(asyncio.gather(sync, load), 3)
    assert context.game_id == "game-A" and result.loaded
    assert state.perception.cache is None and not state.resolve_entity("U1")
    await state.aclose()


@pytest.mark.parametrize("outcome", ["ok", "cancel", "invalid"])
async def test_layer2_load_isolation(rig, outcome):
    """验证保存无副作用，加载成功、结果不明和取消均阻止旧局继续。"""
    state, script, snapshots = rig
    await state.synchronize()
    old = state.require_turn()
    assert await snapshots.save_turn_snapshot("test") == "saved.json"
    script.path = " "
    with pytest.raises(GameAdapterFaultError):
        await snapshots.save_turn_snapshot("test")
    assert state.require_turn() is old and state.resolve_entity("U1")
    gate = script.gates["load_turn_snapshot"] = Gate()
    script.loaded = outcome != "invalid"
    async with state.operation():
        load = asyncio.create_task(snapshots.load_turn_snapshot("saved.json"))
        await asyncio.sleep(0)
        assert not script.loads
    await asyncio.wait_for(gate.entered.wait(), 2)
    assert not state.resolve_entity("U1") and not state.format_index_markdown()
    queued = asyncio.create_task(snapshots.save_turn_snapshot("test"))
    await asyncio.sleep(0)
    if outcome == "cancel":
        load.cancel()
    gate.release.set()
    if outcome == "ok":
        assert (await load).loaded
    else:
        with pytest.raises(asyncio.CancelledError if outcome == "cancel" else GameAdapterFaultError):
            await load
    with pytest.raises(GameAdapterFaultError):
        await queued
    with pytest.raises(ValueError):
        state.require_turn()
    assert script.loads == 1 and script.saves == 2 and state.perception.cache is None
    assert not state.resolve_entity(7)
    script.tiles = [_friendly(10)]
    await state.synchronize()
    assert state.require_turn() != old and state.resolve_entity(10).short_code == "U2"
    await state.synchronize("replay-B")
    assert state.resolve_entity(10).short_code == "U1"


async def test_layer2_entities(rig):
    """覆盖五类实体及城邦前缀、未知人口、同号歧义、迷雾和错误归属。"""
    state, _, _ = rig
    await state.synchronize()
    assert state.resolver is state.perception.resolver
    for ref in ("u1", "1:7", "1:7:WARRIOR", 7):
        assert resolve_target(state, ref, "UNIT", required_kind=Kind.OUR_UNIT, owner_id=1)[1] == 7
    for ref in (True, " U1", " ", "U9", -1, 7.0):
        with pytest.raises(ValueError):
            resolve_target(state, ref, "UNIT")
    for ref in (False, -1, 3.0, "U1"):
        with pytest.raises(ValueError):
            native_id(ref)
    with pytest.raises(ValueError):
        resolve_target(state, "U1", "UNIT", owner_id=2)
    observations = [
        EntityObservation(EntityKey(Kind.OUR_UNIT, 1, 7), unit_type="WARRIOR"),
        EntityObservation(EntityKey(Kind.ENEMY_UNIT, 2, 7), unit_type="ARCHER"),
        EntityObservation(EntityKey(Kind.ENEMY_UNIT, 2, 8), unit_type="ARCHER", visibility="REVEALED_FOG"),
        EntityObservation(EntityKey(Kind.OUR_CITY, 1, 3)),
        EntityObservation(EntityKey(Kind.ENEMY_CITY, 2, 4)),
    ]
    for i in range(6):
        observations.append(EntityObservation(EntityKey(Kind.CITY_STATE, 20+i, 20+i), city_state_trait=f"TRAIT_{i}"))
    state.resolver.update("game-A", 12, observations)
    for i, trait in enumerate(("CUL", "MIL", "MAR", "MER", "REL", "UNK")):
        assert player_id(state, f"{trait}:{20+i}(?)") == 20+i
    assert player_id(state, 0) == 0
    assert resolve_target(state, "X1", "CITY")[1] == 4
    assert resolve_target(state, "1:3(?)", "CITY")[1] == 3
    assert resolve_target(state, "E1", "UNIT")[1] == 7
    for ref in (7, 8, "C1", "S1"):
        with pytest.raises(ValueError):
            resolve_target(state, ref, "UNIT")
    for ref in (True, "C1", "U1"):
        with pytest.raises(ValueError):
            player_id(state, ref)
    state.invalidate()
    assert not state.resolve_entity("E1") and not state.format_index_markdown()
    with pytest.raises(ValueError):
        state.require_cache()


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("target,missing", [(7, False), (10, False), (10, True)])
async def test_layer2_upgrade(rig, target, missing, compact):
    """同号重新观察、换号继承和缺证补读取同一条路径，下一回合收敛。"""
    state, script, _ = rig
    await state.synchronize()
    source = prepare_upgrade(state, "U1")
    unit = script.models[OVERVIEW].our_units[0]
    unit.unit_id, unit.unit_type = target, "UNIT_SWORDSMAN"
    script.tiles = [_friendly(target)]
    script.tiles[0].friendly_units[0].unit_type = unit.unit_type
    reply = UnitMissionResultDTO(
        executed=True, applied=True, mission_category="UPGRADE", unit_id=7,
        upgraded_unit_id=target, unit_after=None if missing else unit,
    )
    script.calls.clear()
    async with state.operation():
        await record_confirmed_upgrade(state, source, _mission_reply(reply, compact=compact), confirmation_sent=True)
    assert [c[0] for c in script.calls] == ([OVERVIEW] if missing else [])
    assert not state.resolve_entity("U1")
    for turn in (12, 12, 13, 14):
        script.models[OVERVIEW].turn_number = script.models[META].current_turn = turn
        script.models[NOTES].turn_number = script.models[STATES].turn = turn
        await state.synchronize()
        entry, raw = resolve_target(state, "1:7:WARRIOR", "UNIT")
        assert entry.short_code == "U1" and raw == target
        assert entry.entity_id == f"1:{target}:" + ("WARRIOR->SWORDSMAN" if turn == 12 else "SWORDSMAN")


@pytest.mark.parametrize("cause", ["mismatch", "occupied", "stale", "missing"])
@pytest.mark.parametrize("sent", [False, True])
async def test_layer2_upgrade_conflict(rig, cause, sent):
    """冲突和缺证都不得发布旧视野、猜测关联或再发一次任务。"""
    state, script, _ = rig
    script.tiles.append(_friendly(10, 4, 2))
    await state.synchronize()
    source = prepare_upgrade(state, 7)
    if cause == "stale":
        await state.synchronize("replay")
    after = script.models[OVERVIEW].our_units[0].model_copy(update={"unit_id": 10, "unit_type": "SWORDSMAN"})
    reply = UnitMissionResultDTO(
        executed=True, applied=True, mission_category="UPGRADE", unit_id=7,
        upgraded_unit_id=11 if cause == "mismatch" else 10, unit_after=None if cause == "missing" else after,
    )
    script.calls.clear()
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await record_confirmed_upgrade(state, source, _mission_reply(reply), confirmation_sent=sent)
    assert error.value.confirmation_sent is sent and not state.resolve_entity("U1")
    assert state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"
    assert [c[0] for c in script.calls] == ([OVERVIEW] if cause == "missing" else [])


async def test_layer2_queued_after_advance(rig):
    """清理收尾后仍能识别局切换，旧排队操作不得继续。"""
    state, script, snapshots = rig
    await state.synchronize()
    state.invalidate(turn_advanced=True)
    async with state.operation():
        sync = asyncio.create_task(state.synchronize("game-B"))
        await asyncio.sleep(0)
        save = asyncio.create_task(snapshots.save_turn_snapshot("test"))
        await asyncio.sleep(0)
    assert (await sync).game_id == "game-B"
    with pytest.raises(GameAdapterFaultError):
        await save
    assert script.saves == 0


async def test_layer2_close_timeout_retry(rig, monkeypatch):
    """关闭超时仍拒绝新请求，仅下一次显式关闭可接续回收。"""
    state, script, snapshots = rig
    async def close():
        """模拟第一次关闭超时，第二次结束同一会话。"""
        script.close_count += 1
        if script.close_count == 1:
            script.state = State.CLOSING
            raise build_adapter_fault_error(code="MCP_CLOSE_TIMEOUT", message="关闭超时")
        script.state = State.CLOSED
    monkeypatch.setattr(script, "aclose", close)
    with pytest.raises(GameAdapterFaultError):
        await state.aclose()
    with pytest.raises(GameAdapterFaultError):
        await snapshots.save_turn_snapshot("test")
    await asyncio.gather(state.aclose(), state.aclose())
    await state.aclose()
    assert script.state is State.CLOSED and script.close_count == 2 and not script.saves


async def test_layer2_dead_upgrade_no_reread(rig):
    """缺升级编号时仍以死亡证据为准，禁止用补读的存活单位覆盖。"""
    state, script, _ = rig
    await state.synchronize()
    source = prepare_upgrade(state, 7)
    unit = script.models[OVERVIEW].our_units[0]
    unit.unit_id, unit.unit_type = 10, "UNIT_SWORDSMAN"
    result = UnitMissionResultDTO(
        executed=True, applied=True, mission_category="UPGRADE", unit_id=7,
        unit_after=unit.model_copy(update={"hp": 0}),
    )
    script.calls.clear()
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await record_confirmed_upgrade(state, source, _mission_reply(result), confirmation_sent=True)
    assert error.value.confirmation_sent and not script.calls and not state.resolve_entity("U1")
    assert state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"


@pytest.mark.parametrize("requested,returned,defect,success", [
    ("C:/other/A.json", "C:/other/B.json", None, False),
    ("C:/other/A.json", "C:/fake/A.json", None, False),
    ("C:/other/A.json", r"c:\Other\A.json", None, True),
    ("A.json::$DATA", "C:/snap/A.json", None, True),
    ("C:/snap/A.json::$data", "C:/snap/A.json", None, True),
    (r"\snap\A.json::$DaTa.", "C:/snap/A.json", None, True),
    ("other/A.json::$DATA", "C:/snap/other/A.json", None, True),
    ("other/A.json::$DATA", "C:/snap/fake/A.json", None, False),
    ("C:/snap/A.json::$DATA", "C:/snap/B.json", None, False),
    ("A.json:other:$DATA", "C:/snap/A.json", None, False),
    ("A.json:other:$DATA", "C:/snap/A.json:other:$DATA", None, False),
    ("A.json:$DATA", "C:/snap/A.json", None, False),
    ("A.json::", "C:/snap/A.json", None, False),
    ("A.json::$DATA::$DATA", "C:/snap/A.json", None, False),
    ("A.json.::$DATA", "C:/snap/A.json", None, False),
    ("A.json ::$DATA", "C:/snap/A.json", None, False),
    ("dir::$DATA/A.json", "C:/snap/dir/A.json", None, False),
    ("../A.json::$DATA", "C:/snap/A.json", None, False),
    ("A.json::$DATA", "/snap/A.json", None, False),
    ("/snap/A.json::$DATA", "/snap/A.json::$DATA", None, True),
    (r"\\?\C:\snap\A.json::$DATA", r"\\?\C:\snap\A.json", None, False),
    ("A.json.", "C:/snap/A.json", None, True),
    ("C:/snap/A.json. . ", "C:/snap/A.json", None, True),
    ("other/A.json ..", "C:/snap/other/A.json", None, True),
    ("other./A.json.", "C:/snap/other/A.json", None, True),
    (r"\\host\share\dir\A.json.", r"\\host\share\dir\A.json", None, True),
    ("other/A.json.", "C:/snap/fake/A.json", None, False),
    ("C:/other/A.json.", "D:/other/A.json", None, False),
    ("C:/other/A.json.", "C:/other/B.json", None, False),
    ("C:/other/A.json", "C:/other/A.json.", None, False),
    ("other /A.json.", "C:/snap/other/A.json", None, False),
    ("other../A.json.", "C:/snap/other/A.json", None, False),
    (".../A.json.", "C:/snap/A.json", None, False),
    ("../A.json.", "C:/snap/A.json", None, False),
    ("A.json.", "/snap/A.json", None, False),
    ("/snap/A.json.", "/snap/A.json.", None, True),
    (r"\\?\C:\snap\A.json.", r"\\?\C:\snap\A.json", None, False),
    (r"\\?\C:\snap\A.json.", r"\\?\C:\snap\A.json.", None, True),
    (r"\\.\C:\snap\A.json.", r"\\.\C:\snap\A.json", None, False),
    ("A.json.", r"\\?\C:\snap\A.json", None, False),
    ("C:/snapshots/../snapshots/A.json", "C:/snapshots/A.json", None, True),
    ("/snapshots/../snapshots/A.json", "/snapshots/A.json", None, True),
    ("C:/snapshots/../other/A.json", "C:/snapshots/A.json", None, False),
    ("/snapshots/../other/A.json", "/snapshots/A.json", None, False),
    ("snapshots/../snapshots/A.json", "/snapshots/A.json", None, False),
    ("/snapshots/A.json", "/snapshots/../snapshots/A.json", None, False),
    ("C:other/A.json", "C:/other/A.json", None, False),
    (r"\snap\A.json", "C:/snap/A.json", None, True),
    ("/snap/A.json", "D:/snap/A.json", None, True),
    (r"\SNAP/./A.json.", "C:/snap/A.json", None, True),
    ("/snap/A.json", "C:/extra/snap/A.json", None, False),
    (r"\snap\A.json", "C:/other/A.json", None, False),
    ("/snap/A.json", "C:/snap/B.json", None, False),
    (r"\snap\..\snap\A.json", "C:/snap/A.json", None, False),
    ("///snap/A.json", "C:/snap/A.json", None, False),
    ("//snap/A.json", "C:/snap/A.json", None, False),
    ("/snap/A.json", r"\\host\share\snap\A.json", None, False),
    (r"\snap\A.json", r"\\?\C:\snap\A.json", None, False),
    ("/snap/A.json", r"\\.\C:\snap\A.json", None, False),
    (r"\snap\A.json", "/snap/A.json", None, False),
    ("/snap/A.json", "/extra/snap/A.json", None, False),
    ("/snap/A.json", "/snap/a.json", None, False),
    ("other/A.json", "/snap/other/A.json", None, True),
    ("other/A.json", "/snap/fake/A.json", None, False),
    ("A.json", "/snap/A.json", "loaded", False),
    ("A.json", "/snap/A.json", "turn", False),
    ("A.json", "/snap/A.json", "mode", False),
    ("A.json", "/snap/A.json", "missing_owner", False),
    ("A.json", "/snap/A.json", "owner_zero", True),
    ("A.json", "/snap/A.json", "owner_bool", False),
    ("A.json", "/snap/A.json", "owner_negative", False),
    ("A.json", "/snap/A.json", "blank_civ", False),
])
async def test_layer2_load_raw(rig, requested, returned, defect, success):
    """校验原始类型与响应路径，不接受宽松模型悄悄修复后的串档。"""
    state, script, snapshots = rig
    await state.synchronize()
    script.requested, script.returned, script.defect = requested, returned, defect
    if success:
        assert (await snapshots.load_turn_snapshot(requested)).snapshot_path == returned
    else:
        with pytest.raises(GameAdapterFaultError):
            await snapshots.load_turn_snapshot(requested)
    assert script.loads == 1 and not state.resolve_entity("U1")
    with pytest.raises(ValueError):
        state.require_turn()


@pytest.mark.parametrize("requested,returned,success", [
    (r"\\.\C:\snap\A.json", "C:/snap/A.json", True),
    ("//./c:/SNAP/A.json", "C:/snap/A.json", True),
    (r"\\.\C:\snap\..\snap\A.json.", "C:/snap/A.json", True),
    (r"\\.\C:\snap\A.json::$DATA", "C:/snap/A.json", True),
    (r"\\.\C:\snap\A.json", "D:/snap/A.json", False),
    (r"\\.\C:\snap\A.json", "C:/extra/snap/A.json", False),
    (r"\\.\C:\snap\A.json", "C:/snap/B.json", False),
    (r"\\.\C:\snap\..\other\A.json", "C:/snap/A.json", False),
    (r"\\.\C:\snap\A.json:other:$DATA", "C:/snap/A.json", False),
    (r"\\.\C:\snap\DEFAUL~1.JSO", "C:/snap/default_turn45_ambush.json", False),
    (r"\\.\C:snap\A.json", "C:/snap/A.json", False),
    (r"\\.\1:\snap\A.json", "1:/snap/A.json", False),
    (r"\\.\UNC\host\share\A.json", r"\\host\share\A.json", False),
    (r"\\.\PhysicalDrive0", "C:/PhysicalDrive0", False),
    (r"\\.\pipe\snap\A.json", "C:/snap/A.json", False),
    (r"\\.\C:\snap\CON.json", "C:/snap/CON.json", False),
    (r"\\.\C:\snap\A.json", r"\\host\share\snap\A.json", False),
    (r"\\.\C:\snap\A.json", r"\\?\C:\snap\A.json", False),
    (r"\\.\C:\snap\A.json", "/snap/A.json", False),
    (r"\\?\C:\snap\A.json", "C:/snap/A.json", False),
])
async def test_layer2_device_drive_no_probe(rig, monkeypatch, requested, returned, success):
    """点设备请求仅凭完整盘符路径核对，成功和失败都不得查询本机短名或重发。"""
    state, script, _ = rig
    script.config = build_config()
    script.requested, script.returned = requested, returned
    monkeypatch.setattr(layer2_snapshots, "_local_short_path", lambda *_: pytest.fail("设备路径禁止本地查询"))
    operations = SnapshotOperations(state)
    if success:
        assert (await operations.load_turn_snapshot(requested)).snapshot_path == returned
    else:
        with pytest.raises(GameAdapterFaultError) as error:
            await operations.load_turn_snapshot(requested)
        assert error.value.code == "SNAPSHOT_LOAD_FAILED"
    assert script.loads == 1


@pytest.mark.skipif(os.name != "nt", reason="仅 Windows 具有本次验证的盘符与设备路径语义")
async def test_layer2_real_mock_windows_paths(tmp_path, stdio_processes, monkeypatch):
    """经真实 M2 MOCK 加载隔离副本，核验绝对、相对、单根及点设备路径的回显和单次下行。"""
    snapshot = tmp_path / MOCK.name
    shutil.copyfile(MOCK, snapshot)
    state = AdapterState(config=stdio_config(tmp_path), asset_store=DiskStore(tmp_path))
    operations = SnapshotOperations(state)
    calls = []
    original = state.call_tool

    async def record_call(name, args, **options):
        """只记录转发的请求，响应交由真实 stdio 传输及协议解包。"""
        calls.append((name, args.copy()))
        return await original(name, args, **options)

    monkeypatch.setattr(state, "call_tool", record_call)
    try:
        rooted = str(snapshot.resolve()).removeprefix(snapshot.resolve().drive)
        assert rooted.startswith("\\") and not rooted.startswith("\\\\")
        device = "\\\\.\\" + str(snapshot.resolve())
        monkeypatch.setattr(layer2_snapshots, "_local_short_path", lambda *_: pytest.fail("无需短名查询"))
        for requested in (snapshot.name + ".", str(snapshot) + ".", snapshot.name + " .", str(snapshot) + ".. ",
                          rooted, rooted.replace("\\", "/"), snapshot.name + "::$DATA",
                          str(snapshot) + "::$data", rooted + "::$DaTa.", snapshot.name + "::$DATA.. ",
                          device, device.replace("\\", "/"), device + ".", device + "::$DATA",
                          "\\\\.\\" + str(snapshot.parent / ".." / snapshot.parent.name / snapshot.name)):
            calls.clear()
            result = await operations.load_turn_snapshot(requested)
            assert result.loaded and result.runtime_mode == "MOCK" and result.overview.turn_number == 45
            assert Path(result.snapshot_path) == snapshot.resolve()
            assert calls == [("load_turn_snapshot", {"snapshot_path": requested})]
        assert len(stdio_processes) == 1
    finally:
        await state.aclose()


@pytest.mark.parametrize("transport,returned", [
    ("streamable-http", r"C:\snap\default_turn45_ambush.json"),
    ("stdio", r"\\host\share\default_turn45_ambush.json"),
    ("stdio", r"\\?\C:\snap\default_turn45_ambush.json"),
    ("stdio", r"\\.\C:\snap\default_turn45_ambush.json"),
    ("stdio", "/snap/default_turn45_ambush.json"),
    ("stdio", r"C:\snap\CON.json"),
])
@pytest.mark.parametrize("suffix", ["", "::$DATA"])
async def test_layer2_short_name_no_probe(rig, monkeypatch, transport, returned, suffix):
    """远端、网络、设备和保留路径不得触发本地文件查询。"""
    state, script, _ = rig
    script.config = build_config() if transport == "stdio" else GameAdapterTransportConfig(
        transport="streamable-http", streamable_http=StreamableHttpTransportConfig(url="http://127.0.0.1:8080/mcp"),
    )
    script.requested, script.returned = "DEFAUL~1.JSO" + suffix, returned
    monkeypatch.setattr(layer2_snapshots, "_local_short_path", lambda *_: pytest.fail("禁止本地查询"))
    with pytest.raises(GameAdapterFaultError):
        await SnapshotOperations(state).load_turn_snapshot(script.requested)
    assert script.loads == 1


@pytest.mark.parametrize("alias", [None, "DEFAUL~2.JSO"])
async def test_layer2_short_name_no_guess(rig, monkeypatch, alias):
    """未分配短名或实际别名指向其他编号时，禁止按前缀猜测。"""
    state, script, _ = rig
    script.config = build_config()
    script.requested, script.returned = "DEFAUL~1.JSO", "C:/snap/default_turn45_ambush.json"
    monkeypatch.setattr(layer2_snapshots, "_local_short_path",
                        lambda path, indices: path.with_name(alias) if alias else None)
    with pytest.raises(GameAdapterFaultError):
        await SnapshotOperations(state).load_turn_snapshot(script.requested)
    assert script.loads == 1


@pytest.mark.skipif(os.name != "nt", reason="真实短名仅在支持 8.3 的 Windows 卷验证")
async def test_layer2_real_mock_short_paths(tmp_path, stdio_processes, monkeypatch):
    """由 Windows 独立取得真实短名，逐次向本地 MOCK 加载长短名混用的同一快照。"""
    import ctypes

    folder = tmp_path / "Snapshots with long names"
    folder.mkdir()
    snapshot = folder / MOCK.name
    shutil.copyfile(MOCK, snapshot)
    other = folder / "default_turn45_another.json"
    shutil.copyfile(MOCK, other)
    buffer = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetShortPathNameW(str(snapshot), buffer, len(buffer))
    assert 0 < size < len(buffer)
    short = PureWindowsPath(buffer.value)
    if short.name.lower() == snapshot.name.lower():
        pytest.skip("当前卷未分配文件短名")
    relative = PureWindowsPath(folder.name, short.name)
    assert not layer2_snapshots._matches_path(str(relative), str(other), local_stdio=True)
    assert not layer2_snapshots._matches_path(str(relative), str(snapshot))
    assert not layer2_snapshots._matches_path("wrong/" + short.name, str(snapshot), local_stdio=True)
    assert not layer2_snapshots._matches_path("C:/wrong/" + short.name, str(snapshot), local_stdio=True)
    state = AdapterState(config=stdio_config(tmp_path), asset_store=DiskStore(tmp_path))
    operations = SnapshotOperations(state)
    calls = []
    original = state.call_tool

    async def record_call(name, args, **options):
        """确认核对别名不会追加 MCP 请求。"""
        calls.append((name, args.copy()))
        return await original(name, args, **options)

    monkeypatch.setattr(state, "call_tool", record_call)
    try:
        for path in (relative, short, snapshot.with_name(short.name), short.with_name(snapshot.name),
                     PureWindowsPath(short.parent.name, short.name)):
            calls.clear()
            result = await operations.load_turn_snapshot(str(path))
            assert result.loaded and result.runtime_mode == "MOCK" and result.overview.turn_number == 45
            assert Path(result.snapshot_path) == snapshot.resolve()
            assert calls == [("load_turn_snapshot", {"snapshot_path": str(path)})]
        assert len(stdio_processes) == 1
    finally:
        await state.aclose()


@pytest.mark.parametrize("tag", ["", " ", "\t\n"])
async def test_layer2_blank_tag(rig, tag):
    """拒绝空标签且不向远端发起保存。"""
    _, script, snapshots = rig
    with pytest.raises(ValueError):
        await snapshots.save_turn_snapshot(tag)
    assert not script.saves


async def test_layer2_fault_latched(rig):
    """底层状态回到就绪也不能恢复故障前视野或收尾资格。"""
    state, script, snapshots = rig
    await state.synchronize()
    assert not hasattr(state, "session") and not hasattr(state, "reconnect")
    script.state = State.FAULTED
    assert not state.resolve_entity("U1")
    script.state = State.READY
    assert not state.format_index_markdown() and state.perception.cache is None
    with pytest.raises(GameAdapterFaultError):
        state.require_turn()
    with pytest.raises(GameAdapterFaultError):
        await snapshots.save_turn_snapshot("test")
    with pytest.raises(GameAdapterFaultError):
        await state.synchronize()
    assert not script.saves
    await state.aclose()


@pytest.mark.parametrize("cause", ["error", "cancel"])
async def test_layer2_failed_sync_queue(rig, cause):
    """B 局状态已返回但概览未完成时排入保存，失败与取消均须撤销该请求。"""
    state, script, snapshots = rig
    await state.synchronize()
    assert state.require_turn().game_id == "game-A"
    script.calls.clear()
    script.models[STATUS].active_session_id = "game-B"
    gate = script.gates[OVERVIEW] = Gate()
    script.script[OVERVIEW] = build_adapter_fault_error(code="BAD_OVERVIEW", message="概览读取失败")
    sync = asyncio.create_task(state.synchronize())
    await asyncio.wait_for(gate.entered.wait(), 2)
    assert [c[0] for c in script.calls] == [STATUS, OVERVIEW]
    assert not state.resolve_entity("U1") and not state.format_index_markdown()
    queued = asyncio.create_task(snapshots.save_turn_snapshot("test"))
    await asyncio.sleep(0)
    assert not queued.done()
    if cause == "cancel":
        sync.cancel()
    gate.release.set()
    with pytest.raises(asyncio.CancelledError if cause == "cancel" else GameAdapterFaultError):
        await sync
    with pytest.raises(GameAdapterFaultError) as error:
        await queued
    assert error.value.code == "STALE_BRANCH" and not script.saves
    assert state.perception.cache is None and not state.resolve_entity("U1")
    with pytest.raises(ValueError):
        state.require_turn()
    del script.script[OVERVIEW]
    assert (await state.synchronize()).game_id == "game-B"
    assert await snapshots.save_turn_snapshot("test") == "saved.json" and script.saves == 1


@pytest.mark.parametrize("sent", [True, False])
@pytest.mark.parametrize("cause", ["fault", "latched", "outside"])
async def test_layer2_early_fault_confirmation(rig, cause, sent):
    """发令前的本地拦截保留上游确认位和工具名，且无底层请求。"""
    state, script, _ = rig
    with pytest.raises(GameAdapterFaultError) as error:
        if cause == "outside":
            await state.call_tool(OVERVIEW, {}, confirmation_sent=sent)
        else:
            async with state.operation():
                script.state = State.FAULTED
                if cause == "latched":
                    assert not state.resolve_entity("U1")
                    script.state = State.READY
                await state.call_tool(OVERVIEW, {}, confirmation_sent=sent)
    assert error.value.code == ("OUTSIDE_OPERATION" if cause == "outside" else "ADAPTER_UNAVAILABLE")
    assert error.value.confirmation_sent is sent and error.value.fault.tool_name == OVERVIEW
    assert not error.value.retryable and not script.calls


@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("sent", [False, True])
async def test_layer2_upgrade_outside_operation(rig, missing, sent):
    """完整和需补读的回执都应直接报告操作归属错误，禁止在锁外绑定。"""
    state, script, _ = rig
    await state.synchronize()
    source = prepare_upgrade(state, 7)
    unit = script.models[OVERVIEW].our_units[0].model_copy(update={"unit_id": 1, "unit_type": "UNIT_SWORDSMAN"})
    result = UnitMissionResultDTO(
        executed=True, applied=True, mission_category="UPGRADE", unit_id=7,
        upgraded_unit_id=1, unit_after=None if missing else unit,
    )
    script.calls.clear()
    with pytest.raises(GameAdapterFaultError) as error:
        await record_confirmed_upgrade(state, source, _mission_reply(result), confirmation_sent=sent)
    assert error.value.code == "OUTSIDE_OPERATION" and error.value.confirmation_sent is sent
    assert error.value.fault.tool_name == "execute_unit_mission" and not script.calls
    assert state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"


@pytest.mark.parametrize("defect", [
    "both_ids", "upgraded_id", "after_id", "hp", "applied", "string_id", "float_id",
    "bad_tool", "bad_kind", "no_raw", "mismatch",
    "read_id", "read_hp", "read_owner", "read_no_owner", "read_no_raw", "read_mismatch",
])
@pytest.mark.parametrize("sent", [False, True])
async def test_layer2_upgrade_raw(rig, defect, sent):
    """拒绝宽松转换、来源错误及模型不一致，随后重新同步确认 1 号未继承 7 号的编号。"""
    state, script, _ = rig
    await state.synchronize()
    source = prepare_upgrade(state, 7)
    unit = script.models[OVERVIEW].our_units[0]
    unit.unit_id, unit.unit_type = 1, "UNIT_SWORDSMAN"
    reread = defect.startswith("read_")
    result = UnitMissionResultDTO(
        executed=True, applied=True, mission_category="UPGRADE", unit_id=7,
        upgraded_unit_id=1, unit_after=None if reread else unit,
    )
    reply = _mission_reply(result)
    if reread:
        raw = script.models[OVERVIEW].model_dump(mode="json")
        if defect == "read_id":
            raw["our_units"][0]["unit_id"] = True
        elif defect == "read_hp":
            raw["our_units"][0]["hp"] = True
        elif defect == "read_owner":
            raw["active_player_id"] = True
        elif defect == "read_no_owner":
            del raw["active_player_id"]
        model = TurnOverviewDTO.model_validate(raw)
        if defect == "read_mismatch":
            raw["our_units"][0]["unit_id"] = 2
        script.script[OVERVIEW] = McpToolCallOutcome(
            McpOutcomeKind.OK, OVERVIEW, None if defect == "read_no_raw" else raw, model=model,
        )
    elif defect == "bad_tool":
        reply = replace(reply, tool_name="other")
    elif defect == "bad_kind":
        reply = replace(reply, kind=McpOutcomeKind.BUSINESS_REJECTED)
    elif defect == "no_raw":
        reply = replace(reply, raw_payload=None)
    elif defect == "mismatch":
        reply.raw_payload["upgraded_unit_id"] = 2
    else:
        raw = reply.raw_payload
        if defect in ("both_ids", "upgraded_id", "string_id", "float_id"):
            raw["upgraded_unit_id"] = {"string_id": "1", "float_id": 1.0}.get(defect, True)
        if defect in ("both_ids", "after_id"):
            raw["unit_after"]["unit_id"] = True
        if defect == "hp":
            raw["unit_after"]["hp"] = True
        if defect == "applied":
            raw["applied"] = 1
        reply = replace(reply, model=UnitMissionResultDTO.model_validate(raw))
        assert reply.model.upgraded_unit_id == reply.model.unit_after.unit_id == 1
    script.calls.clear()
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as error:
            await record_confirmed_upgrade(state, source, reply, confirmation_sent=sent)
    assert error.value.code == "UPGRADE_EVIDENCE_CONFLICT" and error.value.confirmation_sent is sent
    assert not error.value.retryable and not state.resolve_entity("U1")
    assert [c[0] for c in script.calls] == ([OVERVIEW] if reread else [])
    if reread:
        assert script.reread_sent is sent
    assert state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"
    script.script.clear()
    script.tiles = [_friendly(1)]
    script.tiles[0].friendly_units[0].unit_type = unit.unit_type
    await state.synchronize()
    assert state.resolve_entity(1, "UNIT").short_code == "U2"
    assert not state.resolve_entity("U1")


async def _stage_swordsman(state, script, target, *, sent=True):
    """在真实共享操作中确认升级，并备好一致的首次重读事实。"""
    await state.synchronize()
    async with state.operation():
        source = prepare_upgrade(state, 7)
        unit = script.models[OVERVIEW].our_units[0]
        unit.unit_id, unit.unit_type = target, "UNIT_SWORDSMAN"
        script.tiles = [_friendly(target)]
        script.tiles[0].friendly_units[0].unit_type = unit.unit_type
        result = UnitMissionResultDTO(
            executed=True, applied=True, mission_category="UPGRADE", unit_id=7,
            upgraded_unit_id=target, unit_after=unit,
        )
        await record_confirmed_upgrade(state, source, _mission_reply(result), confirmation_sent=sent)
    assert not state.resolve_entity("U1")
    assert state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"
    script.calls.clear()


@pytest.mark.parametrize("target", [7, 10])
@pytest.mark.parametrize("defect", ["both", "tile", "overview", "absent", "cancel", "image_error"])
async def test_layer2_upgrade_first_observation(monkeypatch, tmp_path, target, defect):
    """首观测冲突不落图，落图失败或取消也不发布绑定，恢复后只读重试。"""
    script, store = Script(), DiskStore(tmp_path)
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    state = AdapterState(config=build_config(), asset_store=store)
    await _stage_swordsman(state, script, target)
    unit = script.models[OVERVIEW].our_units[0]
    tile = script.tiles[0]
    if defect in ("both", "tile"):
        tile.friendly_units[0].unit_type = "UNIT_ARCHER"
    if defect in ("both", "overview"):
        unit.unit_type = "UNIT_ARCHER"
    if defect == "absent":
        script.tiles = []
    if defect == "cancel":
        store.gate = Gate()
        sync = asyncio.create_task(state.synchronize())
        await asyncio.wait_for(store.gate.entered.wait(), 3)
        sync.cancel()
        with pytest.raises(asyncio.CancelledError):
            await sync
        store.gate = None
    elif defect == "image_error":
        store.error = OSError("模拟落图故障")
        with pytest.raises(OSError):
            await state.synchronize()
        store.error = None
    else:
        for _ in range(2):
            with pytest.raises(GameAdapterFaultError) as error:
                await state.synchronize()
            assert error.value.code == "UPGRADE_EVIDENCE_CONFLICT" and error.value.confirmation_sent
            assert not error.value.retryable and len(store.calls) == 1
    assert not state.resolve_entity("U1") and not state.format_index_markdown()
    assert state.perception.cache is None and state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"
    if target != 7:
        assert state.resolver.resolve_entity(target, "UNIT") is None
    script.tiles = [tile]
    unit.unit_type = tile.friendly_units[0].unit_type = "UNIT_SWORDSMAN"
    await state.synchronize()
    expected = f"1:{target}:WARRIOR->SWORDSMAN"
    assert state.resolve_entity("U1").entity_id == expected
    unit.unit_type = tile.friendly_units[0].unit_type = "UNIT_ARCHER"
    with pytest.raises(GameAdapterFaultError):
        await state.synchronize()
    assert state.resolver.resolve_entity("U1").entity_id == expected
    assert all(name != "execute_unit_mission" for name, _, _ in script.calls)


@pytest.mark.parametrize("target", [7, 10])
async def test_layer2_upgrade_delayed_observation(rig, target):
    """首次读取已经跨回合时仍继承原短码，不延长上回合箭头。"""
    state, script, _ = rig
    await _stage_swordsman(state, script, target)
    script.models[OVERVIEW].turn_number = script.models[META].current_turn = 13
    script.models[NOTES].turn_number = script.models[STATES].turn = 13
    await state.synchronize()
    assert state.resolve_entity("1:7:WARRIOR").entity_id == f"1:{target}:SWORDSMAN"
    assert state.resolve_entity(target, "UNIT").short_code == "U1"


@pytest.mark.parametrize("branch", ["other", "load", "invalid_load"])
async def test_layer2_upgrade_branch(rig, branch):
    """同号读档、结果不明或换局都不应沿用上一分支待核升级。"""
    state, script, snapshots = rig
    await _stage_swordsman(state, script, 10)
    script.models[OVERVIEW].our_units[0].unit_type = script.tiles[0].friendly_units[0].unit_type = "UNIT_ARCHER"
    if branch == "other":
        script.models[STATUS].active_session_id = "game-B"
    elif branch == "load":
        await snapshots.load_turn_snapshot("saved.json")
    else:
        script.defect = "missing_owner"
        with pytest.raises(GameAdapterFaultError):
            await snapshots.load_turn_snapshot("saved.json")
    await state.synchronize()
    entry = state.resolve_entity(10, "UNIT")
    assert entry.entity_id == "1:10:ARCHER" and entry.short_code == ("U1" if branch == "other" else "U2")
    assert not state.resolve_entity("1:7:WARRIOR")


async def test_layer2_upgrade_old_reappears(rig):
    """旧号仍出现在地块时不能据新号独自继承。"""
    state, script, _ = rig
    await _stage_swordsman(state, script, 10)
    script.tiles.append(_friendly(7, 4, 2))
    with pytest.raises(GameAdapterFaultError):
        await state.synchronize()
    assert not state.resolve_entity("U1") and state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"


@pytest.mark.parametrize("defect", [
    "old_alive", "other_type_off_tile", "off_tile", "missing", "duplicate", "duplicate_tile",
    "owner_bool", "id_float", "tile_string", "tile_dead", "tile_hp_bool", "overview_dead",
    "no_overview_raw", "no_map_raw", "missing_owner", "same_id", "next_turn",
])
async def test_layer2_upgrade_uncropped(monkeypatch, tmp_path, defect):
    """裁剪、去重和模型转换前核对两侧原始事实，冲突不得分号、落图或发起额外请求。"""
    script, store = Script(), DiskStore(tmp_path)
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    state = AdapterState(config=build_config(), asset_store=store)
    target = 7 if defect == "same_id" else 10
    await _stage_swordsman(state, script, target)
    if defect == "next_turn":
        script.models[OVERVIEW].turn_number = script.models[META].current_turn = 13
        script.models[NOTES].turn_number = script.models[STATES].turn = 13
    overview = script.models[OVERVIEW].model_dump(mode="json")
    page = script.page({"page": 1, "page_size": 200}).model_dump(mode="json")
    units = overview["our_units"]
    brief = page["tiles"][0]["friendly_units"][0]
    if defect == "old_alive":
        units.append(dict(units[0], unit_id=7, unit_type="UNIT_WARRIOR"))
    elif defect in ("other_type_off_tile", "same_id", "next_turn"):
        units[0].update(x=4, unit_type="UNIT_ARCHER")
    elif defect == "off_tile":
        units[0]["x"] = 4
    elif defect == "missing":
        units.clear()
    elif defect == "duplicate":
        units.append(dict(units[0], x=4))
    elif defect == "duplicate_tile":
        page["tiles"][0]["friendly_units"].append(dict(brief))
    elif defect == "owner_bool":
        overview["active_player_id"] = True
    elif defect == "missing_owner":
        del overview["active_player_id"]
    elif defect == "id_float":
        units[0]["unit_id"] = float(target)
    elif defect == "tile_string":
        brief["unit_id"] = str(target)
    elif defect == "tile_dead":
        brief["hp"] = 0
    elif defect == "tile_hp_bool":
        brief["hp"] = True
    elif defect == "overview_dead":
        units[0]["hp"] = 0
    script.script[OVERVIEW] = McpToolCallOutcome(
        McpOutcomeKind.OK, OVERVIEW, None if defect == "no_overview_raw" else overview,
        model=TurnOverviewDTO.model_validate(overview),
    )
    script.script[MAP] = McpToolCallOutcome(
        McpOutcomeKind.OK, MAP, None if defect == "no_map_raw" else page, model=ExploredMapDTO.model_validate(page),
    )
    for _ in range(2):
        script.calls.clear()
        with pytest.raises(GameAdapterFaultError) as fault:
            await state.synchronize()
        assert fault.value.code == "UPGRADE_EVIDENCE_CONFLICT" and fault.value.confirmation_sent
        assert not fault.value.retryable and len(store.calls) == 1
        assert [c[0] for c in script.calls] in ([STATUS, OVERVIEW], [STATUS, OVERVIEW, INTEL, META, MAP])
        assert state.perception.cache is None and not state.resolve_entity("U1") and not state.format_index_markdown()
        assert state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"
        if target != 7:
            assert state.resolver.resolve_entity(target, "UNIT") is None
    script.calls.clear()
    script.script.clear()
    await state.synchronize()
    assert [c[0] for c in script.calls] == [STATUS, OVERVIEW, INTEL, META, MAP, STATES, NOTES]
    assert state.resolve_entity(target, "UNIT").short_code == "U1" and len(store.calls) == 2


async def test_layer2_upgrade_page_evidence(monkeypatch, tmp_path):
    """跨页重复编号不能被字典合并，重试兼容主编号、叠栈和雾中无效记录。"""
    script, store = Script(), DiskStore(tmp_path)
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    state = AdapterState(config=build_config(), asset_store=store,
                         perception_config=layer2_state.PerceptionServiceConfig(page_size=1))
    await _stage_swordsman(state, script, 10)
    other = _friendly(10, 4, 2)
    other.friendly_units[0].unit_type = "UNIT_SWORDSMAN"
    script.tiles.insert(0, other)
    with pytest.raises(GameAdapterFaultError) as error:
        await state.synchronize()
    assert error.value.code == "UPGRADE_EVIDENCE_CONFLICT" and error.value.confirmation_sent
    assert [c[0] for c in script.calls] == [STATUS, OVERVIEW, INTEL, META, MAP, MAP]
    assert len(store.calls) == 1 and state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"
    other.visibility = "REVEALED_FOG"
    script.tiles[1].friendly_units = None
    script.calls.clear()
    await state.synchronize(" game-A ")
    assert [c[0] for c in script.calls] == [STATUS, OVERVIEW, INTEL, META, MAP, MAP, STATES, NOTES]
    assert state.resolve_entity(10, "UNIT").short_code == "U1"
    script.tiles = [_friendly(12)]
    stack = script.tiles[0].friendly_units
    stack.append(stack[0].model_copy(update={"unit_id": 10, "unit_type": "UNIT_SWORDSMAN"}))
    await state.synchronize()
    assert state.resolve_entity("U1").entity_id == "1:10:WARRIOR->SWORDSMAN"
    script.tiles.clear()
    script.models[OVERVIEW].our_units.clear()
    await state.synchronize()
    assert not state.resolve_entity("U1")


async def _stage_next_upgrade(state, script, old, new, kind, *, sent=True):
    """基于已发布视野确认下一段升级，保持其余独立单位的概览与地块不变。"""
    async with state.operation():
        source = prepare_upgrade(state, old)
        unit = next(u for u in script.models[OVERVIEW].our_units if u.unit_id == old)
        tile = next(t for t in script.tiles if t.friendly_unit_id == old)
        unit.unit_id, unit.unit_type = new, kind
        tile.friendly_unit_id = tile.friendly_units[0].unit_id = new
        tile.friendly_units[0].unit_type = kind
        result = UnitMissionResultDTO(
            executed=True, applied=True, mission_category="UPGRADE", unit_id=old,
            upgraded_unit_id=new, unit_after=unit,
        )
        await record_confirmed_upgrade(state, source, _mission_reply(result), confirmation_sent=sent)


@pytest.mark.parametrize("side", ["overview", "tile"])
@pytest.mark.parametrize("extra,retired", [
    (False, 7), (True, 7), (True, 10), (True, 11),
])
async def test_layer2_upgrade_chain(monkeypatch, tmp_path, side, extra, retired):
    """两段或更长的混合升级链中，任意退役号在任一侧复现都不能落图或改写永久表。"""
    script, store = Script(), DiskStore(tmp_path)
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    state = AdapterState(config=build_config(), asset_store=store)
    await _stage_swordsman(state, script, 10)
    await state.synchronize()
    assert len(store.calls) == 2
    await _stage_next_upgrade(state, script, 10, 11, "UNIT_LONGSWORDSMAN")
    if extra:
        await state.synchronize()
        await _stage_next_upgrade(state, script, 11, 11, "UNIT_MUSKETMAN")
        await state.synchronize()
        await _stage_next_upgrade(state, script, 11, 12, "UNIT_RIFLEMAN")
    target, count = (12, 4) if extra else (11, 2)
    previous = state.resolver.list_active_entries()
    roster = script.models[OVERVIEW].our_units
    old = roster[0].model_copy(update={"unit_id": retired, "unit_type": "UNIT_WARRIOR", "x": 4})
    records = roster if side == "overview" else script.tiles
    records.append(old if side == "overview" else _friendly(retired, 4, 2))
    for _ in range(2):
        script.calls.clear()
        with pytest.raises(GameAdapterFaultError) as fault:
            await state.synchronize()
        assert fault.value.code == "UPGRADE_EVIDENCE_CONFLICT" and fault.value.confirmation_sent
        assert not fault.value.retryable and len(store.calls) == count
        assert [c[0] for c in script.calls] == [STATUS, OVERVIEW, INTEL, META, MAP]
        assert not state.format_index_markdown() and not state.resolve_entity("U1")
        assert state.perception.cache is None and state.resolver.list_active_entries() == previous
        assert state.resolver.resolve_entity(target, "UNIT") is None
    records.pop()
    script.calls.clear()
    await state.synchronize()
    assert [c[0] for c in script.calls] == [STATUS, OVERVIEW, INTEL, META, MAP, STATES, NOTES]
    assert len(store.calls) == count + 1
    assert state.resolve_entity("1:7:WARRIOR").short_code == "U1"
    assert state.resolve_entity(target, "UNIT").short_code == "U1"
    # 待核回执已消费，下一次重扫仍须检查全部历史退役号。
    roster.append(old)
    with pytest.raises(GameAdapterFaultError) as fault:
        await state.synchronize()
    assert fault.value.code == "UPGRADE_EVIDENCE_CONFLICT" and len(store.calls) == count + 1
    assert state.resolver.resolve_entity(target, "UNIT").short_code == "U1"


async def test_layer2_upgrade_independent_chains(rig):
    """两条链交错升级，敌方同号可以存活，各条链的旧号和目标仍独立核对。"""
    state, script, _ = rig
    roster = script.models[OVERVIEW].our_units
    roster.append(roster[0].model_copy(update={"unit_id": 20, "x": 4}))
    script.tiles.append(_friendly(20, 4, 2))
    await state.synchronize()
    for old, new, kind in [(7, 10, "UNIT_SWORDSMAN"), (20, 21, "UNIT_SWORDSMAN"),
                           (10, 11, "UNIT_LONGSWORDSMAN"), (21, 21, "UNIT_LONGSWORDSMAN")]:
        await _stage_next_upgrade(state, script, old, new, kind)
        await state.synchronize()
    enemy = _enemy(5, 2).model_copy(update={"enemy_id": "2:7"})
    script.tiles.append(_tile(5, 2, enemy_unit=enemy, enemy_units=[enemy]))
    script.models[OVERVIEW].visible_enemies = [enemy]
    await state.synchronize()
    assert state.resolve_entity("2:7", "UNIT").entity_kind == Kind.ENEMY_UNIT
    for retired in (7, 10, 20):
        roster.append(roster[0].model_copy(update={"unit_id": retired, "x": 6}))
        with pytest.raises(GameAdapterFaultError) as fault:
            await state.synchronize()
        assert fault.value.code == "UPGRADE_EVIDENCE_CONFLICT"
        roster.pop()
        await state.synchronize()
        assert state.resolve_entity(11, "UNIT").short_code == "U1"
        assert state.resolve_entity(21, "UNIT").short_code == "U2"


@pytest.mark.parametrize("boundary", ["turn", "game", "load"])
async def test_layer2_upgrade_chain_boundary(rig, boundary):
    """跨回合、换局或读档后不再沿用前一回合的退役核验记录。"""
    state, script, snapshots = rig
    await _stage_swordsman(state, script, 10)
    await state.synchronize()
    await _stage_next_upgrade(state, script, 10, 11, "UNIT_LONGSWORDSMAN")
    await state.synchronize()
    if boundary == "turn":
        script.models[OVERVIEW].turn_number = script.models[META].current_turn = 13
        script.models[NOTES].turn_number = script.models[STATES].turn = 13
    elif boundary == "game":
        script.models[STATUS].active_session_id = "game-B"
    else:
        await snapshots.load_turn_snapshot("saved.json")
    roster = script.models[OVERVIEW].our_units
    roster.append(roster[0].model_copy(update={"unit_id": 7, "x": 6}))
    await state.synchronize()
    assert state.resolve_entity(11, "UNIT").short_code == "U1"


@pytest.mark.parametrize("sent", [False, True])
async def test_layer2_upgrade_reread_fault(rig, sent):
    """首发成功和实际二发均把真实确认位传入补读，补读断连不得重发任务。"""
    state, script, _ = rig
    await state.synchronize()
    source = prepare_upgrade(state, 7)
    result = UnitMissionResultDTO(
        executed=True, applied=True, mission_category="UPGRADE", unit_id=7, upgraded_unit_id=10,
    )
    script.script[OVERVIEW] = build_adapter_fault_error(code="READ_FAULT", message="补读失败")
    script.calls.clear()
    async with state.operation():
        with pytest.raises(GameAdapterFaultError) as fault:
            await record_confirmed_upgrade(state, source, _mission_reply(result), confirmation_sent=sent)
    assert script.reread_sent is sent and fault.value.confirmation_sent is sent
    assert not fault.value.retryable and [call[0] for call in script.calls] == [OVERVIEW]


async def test_layer2_upgrade_confirmation_required(rig):
    """确认位漏传或以整数冒充时不接受回执，不猜测实际发令阶段。"""
    state, script, _ = rig
    await state.synchronize()
    source = prepare_upgrade(state, 7)
    script.calls.clear()
    async with state.operation():
        for options in ({}, {"confirmation_sent": 1}, {"confirmation_sent": None}):
            with pytest.raises(TypeError):
                await record_confirmed_upgrade(state, source, None, **options)
    assert not script.calls


@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize("case", ["retired", "target", "other", "same", "raw", "transport"])
async def test_layer2_upgrade_segment_confirmation(rig, first, case):
    """按实际产生目标或淘汰旧号的操作归属故障，独立链和同步传输错误不串位。"""
    state, script, _ = rig
    roster = script.models[OVERVIEW].our_units
    roster.append(roster[0].model_copy(update={"unit_id": 20, "x": 4}))
    script.tiles.append(_friendly(20, 4, 2))
    await state.synchronize()
    await _stage_next_upgrade(state, script, 7, 10, "UNIT_SWORDSMAN", sent=first)
    await state.synchronize()
    if case == "other":
        await _stage_next_upgrade(state, script, 20, 21, "UNIT_SWORDSMAN", sent=not first)
    else:
        await _stage_next_upgrade(state, script, 10, 10 if case == "same" else 11,
                                  "UNIT_LONGSWORDSMAN", sent=not first)
    expected = first if case in ("retired", "other") else not first
    if case == "retired":
        roster.append(roster[0].model_copy(update={"unit_id": 7, "x": 5}))
    elif case == "transport":
        script.script[OVERVIEW] = build_adapter_fault_error(code="READ_FAILURE", message="同步读取失败")
        expected = False
    elif case == "raw":
        script.script[OVERVIEW] = McpToolCallOutcome(McpOutcomeKind.OK, OVERVIEW, None, model=script.models[OVERVIEW])
    else:
        roster[0].unit_type = "UNIT_ARCHER"
    script.calls.clear()
    with pytest.raises(GameAdapterFaultError) as fault:
        await state.synchronize()
    assert fault.value.confirmation_sent is expected
    if case == "transport":
        assert fault.value.code == "READ_FAILURE"
    else:
        assert fault.value.code == "UPGRADE_EVIDENCE_CONFLICT" and not fault.value.retryable
    assert all(c[0] != "execute_unit_mission" for c in script.calls)
    assert state.resolver.resolve_entity("U1").entity_id == "1:10:WARRIOR->SWORDSMAN"


@pytest.mark.parametrize("defect", [
    "type", "position", "duplicate", "stack_duplicate", "missing_unit", "missing_owner", "missing_raw",
    "overview_id", "tile_id", "hp", "dead", "legacy", "stack",
])
async def test_layer2_upgrade_source_evidence(rig, defect):
    """发令前核验原始概览与可见地块，单个单位冲突不干扰同局其他可核验单位。"""
    state, script, _ = rig
    roster = script.models[OVERVIEW].our_units
    roster.append(roster[0].model_copy(update={"unit_id": 20, "x": 4}))
    script.tiles.append(_friendly(20, 4, 2))
    overview = script.models[OVERVIEW].model_dump(mode="json")
    page = script.page({"page": 1, "page_size": 200}).model_dump(mode="json")
    units, tile = overview["our_units"], page["tiles"][0]
    if defect == "type":
        units[0]["unit_type"] = "UNIT_ARCHER"
    elif defect == "position":
        units[0]["x"] = 5
    elif defect == "duplicate":
        units.append(dict(units[0], unit_type="UNIT_ARCHER", x=5))
    elif defect == "stack_duplicate":
        tile["friendly_units"].append(dict(tile["friendly_units"][0]))
    elif defect == "missing_unit":
        units.pop(0)
    elif defect == "missing_owner":
        del overview["active_player_id"]
        script.models[STATES].active_player = 0
    elif defect == "overview_id":
        units[0]["unit_id"] = "7"
    elif defect == "tile_id":
        tile["friendly_units"][0]["unit_id"] = 7.0
    elif defect == "hp":
        units[0]["hp"] = True
    elif defect == "dead":
        units[0]["hp"] = 0
    elif defect == "legacy":
        tile["friendly_units"] = None
    elif defect == "stack":
        tile["friendly_units"].append(dict(tile["friendly_units"][0], unit_id=30))
        tile["friendly_unit_id"] = 30
    script.script[OVERVIEW] = McpToolCallOutcome(
        McpOutcomeKind.OK, OVERVIEW, None if defect == "missing_raw" else overview,
        model=TurnOverviewDTO.model_validate(overview),
    )
    script.script[MAP] = McpToolCallOutcome(
        McpOutcomeKind.OK, MAP, page, model=ExploredMapDTO.model_validate(page),
    )
    await state.synchronize()
    assert [c[0] for c in script.calls] == [STATUS, OVERVIEW, INTEL, META, MAP, STATES, NOTES]
    script.calls.clear()
    if defect in ("legacy", "stack"):
        assert prepare_upgrade(state, 7).unit_type == "WARRIOR"
    else:
        with pytest.raises(ValueError):
            prepare_upgrade(state, 7)
    if defect not in ("missing_raw", "missing_owner"):
        assert prepare_upgrade(state, 20).key.raw_id == 20
    assert not script.calls
    script.script.clear()
    script.models[STATES].active_player = script.models[OVERVIEW].active_player_id
    await state.synchronize()
    assert prepare_upgrade(state, 7).unit_type == "WARRIOR"


def _add_second_unit(script):
    """为同页互不依赖的两条升级链准备完整的原始单位事实。"""
    roster = script.models[OVERVIEW].our_units
    roster.append(roster[0].model_copy(update={"unit_id": 20, "x": 4}))
    script.tiles.append(_friendly(20, 4, 2))


@pytest.mark.parametrize("sent", [True, False])
@pytest.mark.parametrize("pending", [True, False])
@pytest.mark.parametrize("defect", ["no_raw", "missing_owner"])
async def test_layer2_upgrade_missing_chronology(rig, sent, pending, defect):
    """同号更新不会移动字典键，整份缺证仍须按实际待核操作或最后确认时间归属。"""
    state, script, _ = rig
    _add_second_unit(script)
    await state.synchronize()
    for old, new in [(7, 10), (20, 21)]:
        await _stage_next_upgrade(state, script, old, new, "UNIT_SWORDSMAN", sent=not sent)
        await state.synchronize()
    await _stage_next_upgrade(state, script, 10, 10, "UNIT_LONGSWORDSMAN", sent=sent)
    if not pending:
        await state.synchronize()
    previous = state.resolver.list_active_entries()
    model = script.models[OVERVIEW]
    raw = model.model_dump(mode="json")
    del raw["active_player_id"]
    script.script[OVERVIEW] = McpToolCallOutcome(
        McpOutcomeKind.OK, OVERVIEW, None if defect == "no_raw" else raw, model=model,
    )
    script.calls.clear()
    with pytest.raises(GameAdapterFaultError) as fault:
        await state.synchronize()
    assert fault.value.code == "UPGRADE_EVIDENCE_CONFLICT" and fault.value.confirmation_sent is sent
    assert not fault.value.retryable and [c[0] for c in script.calls] == [STATUS, OVERVIEW]
    assert state.resolver.list_active_entries() == previous and not state.resolve_entity("U1")
    script.script.clear()
    await state.synchronize()
    assert state.resolve_entity(10, "UNIT").short_code == "U1"
    assert state.resolve_entity(21, "UNIT").short_code == "U2"


def _bad_unit_packet(script, defect, index):
    """只污染指定单位的原始回包，保留可由宽松模型接受的类型偏差。"""
    if defect == "overview":
        raw = script.models[OVERVIEW].model_dump(mode="json")
        raw["our_units"][index]["hp"] = True
        script.script[OVERVIEW] = McpToolCallOutcome(
            McpOutcomeKind.OK, OVERVIEW, raw, model=TurnOverviewDTO.model_validate(raw),
        )
        return
    raw = script.page({"page": 1, "page_size": 200}).model_dump(mode="json")
    tile = raw["tiles"][index]
    if defect == "primary":
        tile["friendly_unit_id"] = str(tile["friendly_unit_id"])
    elif defect == "stack":
        tile["friendly_units"][0]["unit_id"] = str(tile["friendly_units"][0]["unit_id"])
    elif defect == "coord":
        tile["x"] = str(tile["x"])
    elif defect == "legacy":
        tile["friendly_units"] = None
        tile["friendly_unit_id"] = str(tile["friendly_unit_id"])
    elif defect == "stack_shared":
        tile["friendly_units"].append(dict(tile["friendly_units"][0], unit_id=7))
        tile["friendly_unit_id"] = str(tile["friendly_unit_id"])
    else:
        raise AssertionError("未知夹具缺陷")
    script.script[MAP] = McpToolCallOutcome(McpOutcomeKind.OK, MAP, raw, model=ExploredMapDTO.model_validate(raw))


@pytest.mark.parametrize("defect", ["primary", "overview", "stack", "coord", "legacy", "stack_shared"])
async def test_layer2_upgrade_isolate_source(rig, defect):
    """同页或同格只隔离坏单位，正常单位可准备升级，证据修复后可重新准备。"""
    state, script, _ = rig
    _add_second_unit(script)
    if defect == "stack_shared":
        script.models[OVERVIEW].our_units[0].x = 4
        script.tiles.pop(0)
    _bad_unit_packet(script, defect, 0 if defect == "stack_shared" else 1)
    await state.synchronize()
    script.calls.clear()
    assert prepare_upgrade(state, 7).unit_type == "WARRIOR"
    with pytest.raises(ValueError):
        prepare_upgrade(state, 20)
    assert not script.calls
    script.script.clear()
    await state.synchronize()
    assert prepare_upgrade(state, 20).unit_type == "WARRIOR"


@pytest.mark.parametrize("defect", ["primary", "overview", "stack", "coord"])
@pytest.mark.parametrize("role", ["unrelated", "pending", "retired", "verified"])
async def test_layer2_upgrade_isolate_segment(rig, defect, role):
    """局部坏记录按涉及的编号归属，独立正常待核链不承担另一段的确认位。"""
    state, script, _ = rig
    _add_second_unit(script)
    await state.synchronize()
    await _stage_next_upgrade(state, script, 7, 10, "UNIT_SWORDSMAN", sent=False)
    if role in ("retired", "verified"):
        await state.synchronize()
        await _stage_next_upgrade(state, script, 20, 21, "UNIT_SWORDSMAN", sent=True)
    index = 1 if role == "unrelated" else 0
    if role == "retired":
        roster = script.models[OVERVIEW].our_units
        roster.append(roster[0].model_copy(update={"unit_id": 7, "x": 5, "hp": 0}))
        dead = _friendly(7, 5, 2)
        dead.friendly_units[0].hp = 0
        script.tiles.append(dead)
        index = 2
    _bad_unit_packet(script, defect, index)
    previous = state.resolver.list_active_entries()
    script.calls.clear()
    if role == "unrelated":
        await state.synchronize()
        assert prepare_upgrade(state, 10).unit_type == "SWORDSMAN"
        with pytest.raises(ValueError):
            prepare_upgrade(state, 20)
    else:
        with pytest.raises(GameAdapterFaultError) as fault:
            await state.synchronize()
        assert fault.value.code == "UPGRADE_EVIDENCE_CONFLICT"
        assert not fault.value.confirmation_sent and not fault.value.retryable
        assert state.resolver.list_active_entries() == previous and not state.resolve_entity("U1")
    assert all(call[0] != "execute_unit_mission" for call in script.calls)
    script.script.clear()
    await state.synchronize()
    assert state.resolve_entity(10, "UNIT").short_code == "U1"


@pytest.mark.parametrize("sent", [False, True])
@pytest.mark.parametrize("case", [
    "other_bad_hp", "other_mismatch", "old_dead", "old_dead_other_bad", "same_id", "after_only",
    "old_live", "old_bool", "old_mismatch", "bad_target", "dead_target", "duplicate", "target_mismatch",
])
async def test_layer2_upgrade_reread_isolation(rig, sent, case):
    """补读只隔离受损单位，死亡旧号可退役，冲突不污染旧表，恢复全程不得重发写操作。"""
    state, script, _ = rig
    _add_second_unit(script)
    await state.synchronize()
    source = prepare_upgrade(state, "U1")
    roster = script.models[OVERVIEW].our_units
    old = roster[0].model_copy(deep=True)
    target = 7 if case == "same_id" else 10
    roster[0].unit_id, roster[0].unit_type = target, "UNIT_SWORDSMAN"
    script.tiles[0] = _friendly(target)
    script.tiles[0].friendly_units[0].unit_type = roster[0].unit_type
    result = UnitMissionResultDTO(
        executed=True, applied=True, mission_category="UPGRADE", unit_id=7,
        upgraded_unit_id=None if case in ("same_id", "after_only") else target,
        unit_after=roster[0] if case == "after_only" else None,
    )
    raw = script.models[OVERVIEW].model_dump(mode="json")
    units = raw["our_units"]
    if case.startswith("old_"):
        units.append(old.model_dump(mode="json"))
        units[-1]["hp"] = 73 if case == "old_live" else 0
    if case in ("other_bad_hp", "old_dead_other_bad", "same_id", "after_only"):
        units[1]["hp"] = True
    if case == "old_bool":
        units[-1]["hp"] = False
    if case == "bad_target":
        units[0]["hp"] = True
    if case == "dead_target":
        units[0]["hp"] = 0
    if case == "duplicate":
        units.append(dict(units[0]))
    model = TurnOverviewDTO.model_validate(raw)
    if case == "old_mismatch":
        units[-1]["unit_type"] = "UNIT_ARCHER"
    if case == "target_mismatch":
        units[0]["unit_type"] = "UNIT_ARCHER"
    if case == "other_mismatch":
        units[1]["unit_type"] = "UNIT_ARCHER"
    script.script[OVERVIEW] = McpToolCallOutcome(McpOutcomeKind.OK, OVERVIEW, raw, model=model)
    script.calls.clear()
    accepted = case in ("other_bad_hp", "other_mismatch", "old_dead", "old_dead_other_bad", "same_id", "after_only")
    async with state.operation():
        if accepted:
            await record_confirmed_upgrade(state, source, _mission_reply(result), confirmation_sent=sent)
        else:
            with pytest.raises(GameAdapterFaultError) as error:
                await record_confirmed_upgrade(state, source, _mission_reply(result), confirmation_sent=sent)
            assert error.value.code == "UPGRADE_EVIDENCE_CONFLICT" and not error.value.retryable
            assert error.value.confirmation_sent is sent
    assert script.reread_sent is sent and [c[0] for c in script.calls] == [OVERVIEW]
    assert not state.resolve_entity("U1") and state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"
    if accepted:
        # 继续用同一份补读证据做完整同步，核对两条路径对坏单位和死亡旧号的判定一致。
        await state.synchronize()
        assert state.resolve_entity(target, "UNIT").short_code == "U1"
        assert state.resolve_entity("1:7:WARRIOR").entity_id == f"1:{target}:WARRIOR->SWORDSMAN"
        if case not in ("old_dead",):
            with pytest.raises(ValueError):
                prepare_upgrade(state, 20)
    script.script.clear()
    await state.synchronize()
    assert state.resolve_entity(20, "UNIT").short_code == "U2"
    assert state.resolve_entity(target, "UNIT").short_code == ("U1" if accepted else "U3")
    assert [c[0] for c in script.calls] == [OVERVIEW] + [
        STATUS, OVERVIEW, INTEL, META, MAP, STATES, NOTES,
    ] * (2 if accepted else 1)


@pytest.mark.parametrize("sent", [False, True])
@pytest.mark.parametrize("defect", [
    "injected", "missing_page", "missing_total_pages", "missing_has_more", "missing_matched_total",
    "string_page", "int_has_more", "bool_total_pages", "string_page_size",
])
async def test_layer2_upgrade_page_header(monkeypatch, tmp_path, sent, defect):
    """单独注入末页错配，其余缺项及宽松转换由同一份原始载荷解包。"""
    script, store = Script(), DiskStore(tmp_path)
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    state = AdapterState(config=build_config(), asset_store=store)
    await state.synchronize()
    await _stage_next_upgrade(state, script, 7, 10, "UNIT_SWORDSMAN", sent=sent)
    model = script.page({"page": 1, "page_size": 200})
    raw = model.model_dump(mode="json")
    if defect == "injected":
        raw.update(has_more=True, total_pages=2)
    else:
        kind, field = defect.split("_", 1)
        if kind == "missing":
            del raw[field]
        else:
            raw[field] = {"string": str, "int": int, "bool": bool}[kind](raw[field])
        model = ExploredMapDTO.model_validate(raw)
    script.script[MAP] = McpToolCallOutcome(McpOutcomeKind.OK, MAP, raw, model=model)
    script.calls.clear()
    with pytest.raises(GameAdapterFaultError) as fault:
        await state.synchronize()
    assert fault.value.code == "UPGRADE_EVIDENCE_CONFLICT" and fault.value.confirmation_sent is sent
    assert not fault.value.retryable and [c[0] for c in script.calls] == [STATUS, OVERVIEW, INTEL, META, MAP]
    assert len(store.calls) == 1 and not state.resolve_entity("U1") and state.perception.cache is None
    assert state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"
    script.script.clear()
    await state.synchronize()
    assert len(store.calls) == 2 and state.resolve_entity(10, "UNIT").short_code == "U1"


def _mutate_wire_units(rows, case):
    """人工修改原始侧的记录集合，保留解包模型，用于覆盖真实同源解包不产生的错配。"""
    if case == "insert":
        rows.insert(0, dict(rows[0], unit_id=30))
    elif case == "delete":
        rows.pop(1)
    elif case == "reverse":
        rows.reverse()
    elif case == "other_duplicate":
        rows.insert(0, dict(rows[1]))
    elif case == "target_duplicate":
        rows.append(dict(rows[0]))
    elif case == "retired":
        rows.insert(0, dict(rows[0], unit_id=7, hp=0))
    elif case == "target_missing":
        rows.pop(0)
    elif case == "unidentified":
        rows.insert(0, {"hp": 100})
    else:
        raise ValueError("未知错配类型")


@pytest.mark.parametrize("sent", [False, True])
@pytest.mark.parametrize("channel", ["reread", "stack"])
@pytest.mark.parametrize("case", [
    "insert", "delete", "reverse", "other_duplicate", "target_duplicate", "retired", "target_missing", "unidentified",
])
async def test_layer2_upgrade_grouped_wire(rig, sent, channel, case):
    """概览和可见叠栈按编号双侧核对，人工插删、重排不能误伤健康目标或放行旧号。"""
    state, script, _ = rig
    _add_second_unit(script)
    if channel == "stack":
        script.models[OVERVIEW].our_units[1].x = 3
        script.tiles[0].friendly_units.append(script.tiles.pop().friendly_units[0])
    await state.synchronize()
    accepted = case in ("insert", "delete", "reverse", "other_duplicate")
    script.calls.clear()
    async with state.operation():
        source = prepare_upgrade(state, 7)
        unit = script.models[OVERVIEW].our_units[0]
        unit.unit_id, unit.unit_type = 10, "UNIT_SWORDSMAN"
        script.tiles[0].friendly_unit_id = 10
        script.tiles[0].friendly_units[0].unit_id = 10
        script.tiles[0].friendly_units[0].unit_type = unit.unit_type
        result = UnitMissionResultDTO(
            executed=True, applied=True, mission_category="UPGRADE", unit_id=7, upgraded_unit_id=10,
            unit_after=None if channel == "reread" else unit,
        )
        if channel == "reread":
            model = script.models[OVERVIEW]
            raw = model.model_dump(mode="json")
            _mutate_wire_units(raw["our_units"], case)
            script.script[OVERVIEW] = McpToolCallOutcome(McpOutcomeKind.OK, OVERVIEW, raw, model=model)
        else:
            model = script.page({"page": 1, "page_size": 200})
            raw = model.model_dump(mode="json")
            _mutate_wire_units(raw["tiles"][0]["friendly_units"], case)
            script.script[MAP] = McpToolCallOutcome(McpOutcomeKind.OK, MAP, raw, model=model)
        if not accepted and channel == "reread":
            with pytest.raises(GameAdapterFaultError) as fault:
                await record_confirmed_upgrade(state, source, _mission_reply(result), confirmation_sent=sent)
        else:
            await record_confirmed_upgrade(state, source, _mission_reply(result), confirmation_sent=sent)
    assert [c[0] for c in script.calls] == ([OVERVIEW] if channel == "reread" else [])
    if accepted:
        await state.synchronize()
        assert state.resolve_entity(10, "UNIT").short_code == "U1"
        assert state.resolve_entity(20, "UNIT").short_code == "U2"
        if case in ("delete", "other_duplicate"):
            with pytest.raises(ValueError):
                prepare_upgrade(state, 20)
        else:
            assert prepare_upgrade(state, 20).key.raw_id == 20
    else:
        if channel == "stack":
            with pytest.raises(GameAdapterFaultError) as fault:
                await state.synchronize()
        assert fault.value.code == "UPGRADE_EVIDENCE_CONFLICT" and fault.value.confirmation_sent is sent
        assert not fault.value.retryable and not state.resolve_entity("U1")
        assert state.resolver.resolve_entity("U1").entity_id == "1:7:WARRIOR"
    script.script.clear()
    await state.synchronize()
    expected = "U1" if accepted or channel == "stack" else "U3"
    assert state.resolve_entity(10, "UNIT").short_code == expected
    assert all(c[0] != "execute_unit_mission" for c in script.calls)


async def test_layer2_close_blocked_image(monkeypatch, tmp_path):
    """落图卡住时两个等待者都有界退出，第三个取消后也只回收一次。"""
    script, store = Script(), DiskStore(tmp_path)
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda config: script)
    state = AdapterState(config=build_config(close_timeout_sec=0.05), asset_store=store)
    store.gate = Gate()
    sync = asyncio.create_task(state.synchronize())
    await asyncio.wait_for(store.gate.entered.wait(), 3)
    closers = [asyncio.create_task(state.aclose()) for _ in range(3)]
    await asyncio.sleep(0)
    closers[0].cancel()
    try:
        results = await asyncio.wait_for(asyncio.gather(*closers, return_exceptions=True), 0.5)
        assert isinstance(results[0], asyncio.CancelledError)
        assert all(isinstance(e, GameAdapterFaultError) and e.code == "ADAPTER_CLOSE_TIMEOUT"
                   for e in results[1:])
        with pytest.raises(GameAdapterFaultError):
            await SnapshotOperations(state).save_turn_snapshot("test")
        assert not script.saves and not script.close_count and not sync.done()
    finally:
        store.gate.release.set()
        with pytest.raises(GameAdapterFaultError):
            await sync
    await wait_for_state(script, State.CLOSED)
    await asyncio.gather(state.aclose(), state.aclose())
    assert script.close_count == 1 and state._close_task.done() and state.perception.cache is None

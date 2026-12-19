"""验证公开工厂在同一真实 MOCK 快照上的双传输契约和进程生命周期。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

import mcp.client.stdio as stdio_client
from PIL import Image
import pytest

from civ5_agent_console.orchestrator.foundation.media_asset_store import MediaAssetStore
from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterBundle,
    McpSessionStateEnum,
    PerceptionServiceConfig,
    create_game_adapter,
)
from civ5_agent_console.orchestrator.game_adapter import mcp_session
from civ5_agent_console.orchestrator.ports import (
    AgentReadOnlyToolsPort,
    DeterministicGamePort,
    GameAdapterFaultError,
    ShortCodeResolverPort,
)
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.schemas.orchestrator import (
    ImageRefDTO,
    ReadOnlyToolResultDTO,
    ShortCodeEntryDTO,
    TurnSyncContextDTO,
)

from ._layer2_process_guard import (
    ProcessIdentity,
    assert_process_tree_identities_exited,
    capture_process_tree_identities,
    terminate_process_identities,
)
from .test_layer0_integration import (
    MOCK,
    _cleanup_process,
    _cleanup_step,
    free_port,
    http_config,
    launch_http,
    process_is_alive,
    stdio_config,
    stdio_processes,
    stop_http,
)

pytestmark = pytest.mark.asyncio

_GAME = "t2-dual-mock"
_TURN = 45
_ROLE = "TIER1_ADVISOR"
_PAGE_SIZE = 5
_CONTEXT = "get_unit_context_and_candidates"
_PATH = "preview_unit_path"
_MAP = "get_explored_map"
_IMAGE_NOISE = {"image_ref_id", "created_at_iso"}
_TARGETS = (
    (15, 18), (14, 18), (15, 18), (14, 19), (13, 19), (12, 18),
    (17, 17), (17, 17), (20, 20), (99, 99), (30, 30), (16, 18),
    (16, 17), (15, 17), (14, 17), (18, 18),
)


@dataclass
class _Endpoint:
    """关联一套公开端口、真实资产目录和传输观测记录。"""

    mode: str
    bundle: GameAdapterBundle
    store: MediaAssetStore
    asset_dir: Path
    owners: list[asyncio.Task] = field(default_factory=list)
    calls: list[tuple[str, dict[str, Any], Any]] = field(default_factory=list)

    def observe(self, monkeypatch) -> None:
        """透传 Owner 和工具调用，保留真实任务、下行参数及原始回包。"""
        session = self.bundle.game_port._state._session
        owner_loop = session._owner_loop
        call_tool = session.call_tool

        async def record_owner(*args, **kwargs):
            """记录实际执行握手和退栈的任务，以验证只创建一代。"""
            self.owners.append(asyncio.current_task())
            return await owner_loop(*args, **kwargs)

        async def record_call(name, arguments, **kwargs):
            """在等待真实回包前登记下行，保留异常请求的调用次数。"""
            index = len(self.calls)
            request = deepcopy(arguments)
            self.calls.append((name, request, None))
            result = await call_tool(name, arguments, **kwargs)
            self.calls[index] = (name, request, deepcopy(result.raw_payload))
            return result

        monkeypatch.setattr(session, "_owner_loop", record_owner)
        monkeypatch.setattr(session, "call_tool", record_call)

    async def sync(self) -> TurnSyncContextDTO:
        """用固定业务局号同步，排除独立服务的随机会话 ID。"""
        return await asyncio.wait_for(self.bundle.game_port.sync_turn_context(_GAME), 30)

    async def invoke(self, call_id: str, name: str, args: dict) -> ReadOnlyToolResultDTO:
        """通过 B 端口发起带标识的调用，核对回执关联及入参原样保留。"""
        call = ToolCallDTO(
            call_id=call_id, tool_name=name, arguments=args, raw_arguments_json=json.dumps(args),
        )
        original = call.model_copy(deep=True)
        result = await self.bundle.readonly_tools_port.invoke_tool(
            _ROLE, call, game_id=_GAME, turn_number=_TURN,
        )
        assert call == original
        assert (result.call_id, result.tool_name) == (call_id, name)
        return result


@dataclass
class _DualMock:
    """保留独立的 HTTP 服务启动、SDK 建连和两棵进程树的证据。"""

    port: int
    http_snapshot_dir: Path
    stdio_processes: list
    endpoints: list[_Endpoint] = field(default_factory=list)
    http_process: Any = None
    connections: dict[str, list[asyncio.Task]] = field(default_factory=lambda: {
        "stdio": [], "streamable-http": [],
    })
    transport_errors: list[BaseException] = field(default_factory=list)
    identities: dict[str, set[ProcessIdentity]] = field(default_factory=lambda: {
        "stdio": set(), "streamable-http": set(),
    })

    def capture(self, mode: str, process) -> None:
        """按模式累积根和后代的创建身份，避免退出后误认复用的 PID。"""
        identities = self.identities[mode]
        identities.update(capture_process_tree_identities(process))
        assert any(item.pid == process.pid for item in identities)

    def tree_pids(self, mode: str) -> set[int]:
        """按 PID 检查跨模式冲突，并保持退出证据的整数列表格式。"""
        return {item.pid for item in self.identities[mode]}

    async def start_http(self) -> None:
        """单独启动真实 HTTP 服务，使外部监听与客户端握手可分别计数。"""
        assert self.http_process is None
        self.http_process = await launch_http(self.port, self.http_snapshot_dir)
        self.capture("streamable-http", self.http_process)

    def assert_both_alive(self) -> None:
        """在同一观测点验证两个独立根同时存活，记录已生成的后代。"""
        assert len(self.stdio_processes) == 1 and self.http_process is not None
        stdio, = self.stdio_processes
        assert stdio.pid != self.http_process.pid
        assert all(process_is_alive(pid) for pid in (stdio.pid, self.http_process.pid))
        self.capture("stdio", stdio)
        self.capture("streamable-http", self.http_process)
        assert self.tree_pids("stdio").isdisjoint(self.tree_pids("streamable-http"))

    def observe_transports(self, monkeypatch) -> None:
        """在工厂构造前挂接真实传输，观测 Owner 建连和 SDK 退栈异常。"""
        def observe(name, mode):
            """包装该模式的上下文管理器，保持传输上下文由同一个任务持有。"""
            original = getattr(mcp_session, name)

            def build(*args, **kwargs):
                """在调用原传输构造器时记录建连，覆盖进入上下文前的急切调用。"""
                self.connections[mode].append(asyncio.current_task())
                transport = original(*args, **kwargs)

                @asynccontextmanager
                async def connect():
                    """捕获 SDK 异常后原样抛出，避免 Owner 吞掉退栈失败的证据。"""
                    try:
                        async with transport as streams:
                            yield streams
                    except BaseException as exc:
                        self.transport_errors.append(exc)
                        raise

                return connect()

            monkeypatch.setattr(mcp_session, name, build)

        observe("stdio_client", "stdio")
        observe("streamable_http_client", "streamable-http")
        spawn = stdio_client._create_platform_compatible_process

        async def record_spawn(*args, **kwargs):
            """复用 Layer 0 追踪器并在 SDK 拉起真实进程时立即采样。"""
            process = await spawn(*args, **kwargs)
            self.capture("stdio", process)
            return process

        monkeypatch.setattr(stdio_client, "_create_platform_compatible_process", record_spawn)

    async def cleanup(self, errors: list[BaseException]) -> None:
        """各阶段独立限时执行，确保适配器关闭失败后仍尝试回收两个进程树。"""
        for process in self.stdio_processes:
            await _cleanup_step(errors, lambda: self.capture("stdio", process))
        if self.http_process is not None:
            await _cleanup_step(errors, lambda: self.capture("streamable-http", self.http_process))
        for endpoint in reversed(self.endpoints):
            await _cleanup_step(errors, endpoint.bundle.game_port.aclose, timeout=15)
        if self.http_process is not None:
            await _cleanup_step(errors, lambda: stop_http(self.http_process), timeout=20)

        # 先测正常关闭。若有遗留进程，按先前采集的创建身份补救并保留原失败。
        for mode, identities in self.identities.items():
            error_count = len(errors)
            await _cleanup_step(errors, lambda: assert_process_tree_identities_exited(identities), timeout=6)
            if len(errors) != error_count:
                if mode == "stdio":
                    for process in self.stdio_processes:
                        await _cleanup_step(errors, lambda: _cleanup_process(process, errors), timeout=20)
                await _cleanup_step(errors, lambda: terminate_process_identities(identities), timeout=None)
                await _cleanup_step(errors, lambda: assert_process_tree_identities_exited(identities), timeout=6)
        errors.extend(self.transport_errors)


@asynccontextmanager
async def _dual_mock(tmp_path, monkeypatch, stdio_processes):
    """将失败主体与全部清理错误一起上报，两个模式的写入均限定在临时目录。"""
    stdio_snapshots = tmp_path / "stdio-snapshots"
    http_snapshots = tmp_path / "http-snapshots"
    dual = _DualMock(free_port(), http_snapshots, stdio_processes)
    body_error = None
    try:
        stdio_snapshots.mkdir()
        http_snapshots.mkdir()
        dual.observe_transports(monkeypatch)
        stdio = stdio_config(stdio_snapshots, read_only=False)
        assert str(MOCK) in stdio.stdio.args and "--read-only" not in stdio.stdio.args
        for mode, config in (("stdio", stdio), ("streamable-http", http_config(dual.port))):
            asset_dir = tmp_path / f"{mode}-assets"
            store = MediaAssetStore(asset_dir)
            endpoint = _Endpoint(mode, create_game_adapter(
                config=config, asset_store=store,
                perception_config=PerceptionServiceConfig(page_size=_PAGE_SIZE),
            ), store, asset_dir)
            dual.endpoints.append(endpoint)
            endpoint.observe(monkeypatch)
        yield dual
    except BaseException as exc:
        body_error = exc
        raise
    finally:
        errors: list[BaseException] = []
        await _cleanup_step(errors, lambda: dual.cleanup(errors), timeout=None)
        if errors:
            causes = [body_error, *errors] if body_error is not None else errors
            raise BaseExceptionGroup("真实 MOCK 测试或进程清理失败", causes) from None
        if body_error is None:
            assert dual.http_process is not None and len(stdio_processes) == 1
            (tmp_path / "process-evidence.json").write_text(json.dumps({
                "stdio_root": stdio_processes[0].pid, "http_root": dual.http_process.pid,
                "exited": {mode: sorted(dual.tree_pids(mode)) for mode in dual.identities},
            }), encoding="utf-8")


def _assert_writable_mock(endpoint: _Endpoint) -> None:
    """用真实桥接状态证明测试命中可写 MOCK 服务。"""
    name, _, status = endpoint.calls[0]
    assert name == "get_bridge_status"
    assert status["runtime_mode"] == "MOCK" and status["read_only"] is False


async def test_layer2_t2_dual_factory_identity(tmp_path, monkeypatch, stdio_processes):
    """核对三端口共享与跨工厂隔离，并以并发首调验证真实 Owner 单启动。"""
    async with _dual_mock(tmp_path, monkeypatch, stdio_processes) as dual:
        identities = []
        for endpoint in dual.endpoints:
            bundle = endpoint.bundle
            assert isinstance(bundle, GameAdapterBundle)
            game, tools, codes = bundle.game_port, bundle.readonly_tools_port, bundle.shortcode_port
            assert isinstance(game, DeterministicGamePort)
            assert isinstance(tools, AgentReadOnlyToolsPort)
            assert isinstance(codes, ShortCodeResolverPort)
            state = game._state
            assert tools._operations._state is codes._state is state
            assert state.perception._session is state and state.perception.resolver is state.resolver
            assert state.perception._asset_store is endpoint.store
            identities.append((game, tools, codes, state, state._session, state.resolver,
                               state.perception, endpoint.store))

            assert state._session.state is McpSessionStateEnum.IDLE
            assert state._session._owner_task is None
            assert not endpoint.owners and not endpoint.calls
            specs = tools.list_tool_specs(_ROLE)
            assert {_CONTEXT, _PATH, "inspect_local_map"} <= {spec.name for spec in specs}
            assert codes.format_index_markdown() == ""
            assert codes.resolve_entity("U1", "UNIT") is None
            assert codes.resolve_entity(101, "UNIT") is None
        assert all(left is not right for left, right in zip(*identities, strict=True))
        assert not stdio_processes and dual.http_process is None
        assert not any(dual.connections.values())
        assert all(not endpoint.owners and not endpoint.calls for endpoint in dual.endpoints)

        await dual.start_http()
        assert not any(dual.connections.values()) and not stdio_processes
        async with asyncio.TaskGroup() as tasks:
            first_calls = [
                (endpoint, tasks.create_task(endpoint.sync()), tasks.create_task(endpoint.sync()))
                for endpoint in dual.endpoints
            ]
        dual.assert_both_alive()
        for endpoint, first, second in first_calls:
            assert first.result().turn_number == second.result().turn_number == _TURN
            session = endpoint.bundle.game_port._state._session
            assert session.state is McpSessionStateEnum.READY
            assert len(endpoint.owners) == 1
            owner, = endpoint.owners
            assert owner is session._owner_task and not owner.done()
            assert dual.connections[endpoint.mode] == [owner]
            _assert_writable_mock(endpoint)


async def _picture(endpoint: _Endpoint, ref: ImageRefDTO, codes: list[ShortCodeEntryDTO]) -> list[ShortCodeEntryDTO]:
    """从新建存储实例读回磁盘索引、元数据及 PNG，校验真实持久化。"""
    assert (ref.game_id, ref.turn_number) == (_GAME, _TURN)
    assert ref.image_ref_id and ref.created_at_iso
    reopened = MediaAssetStore(endpoint.asset_dir)
    stored, rendered_codes = await reopened.get_asset_meta(ref.image_ref_id)
    assert stored == ref
    if ref.viewport.is_full_overview:
        # 全景 PNG 只记录实际绘制的实体，回合索引还包含无需上图的实体。
        assert {"U1", "U2", "U3"} <= {entry.short_code for entry in rendered_codes}
        assert all(entry in codes for entry in rendered_codes)
    else:
        assert rendered_codes == codes
    assert ref in await reopened.list_turn_assets(_GAME, _TURN)
    path = reopened.resolve_local_path(ref.image_ref_id)
    assert path == endpoint.store.resolve_local_path(ref.image_ref_id)
    assert path.resolve().is_relative_to(endpoint.asset_dir.resolve())
    png = path.read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and ref.byte_size == len(png)
    assert ref.sha256 == sha256(png).hexdigest()
    with Image.open(path) as image:
        image.load()
        assert image.format == "PNG"
        assert image.size == (ref.viewport.width_px, ref.viewport.height_px)
    return rendered_codes


def _pages(calls: list, *, windowed: bool) -> list:
    """核对实际请求和回包的页码、窗口、续页状态、唯一格与总量。"""
    pages = [(args, payload) for name, args, payload in calls if name == _MAP]
    assert len(pages) > 1
    first_args, first = pages[0]
    rect_keys = {"x1", "y1", "x2", "y2"}
    assert rect_keys.intersection(first_args) == (rect_keys if windowed else set())
    coords = []
    for number, (args, payload) in enumerate(pages, 1):
        assert args == {**first_args, "page": number}
        assert payload["page"] == number
        assert args["page_size"] == payload["page_size"] == _PAGE_SIZE
        assert payload["matched_total"] == first["matched_total"]
        assert payload["total_pages"] == len(pages)
        assert payload["has_more"] is (number < len(pages))
        coords.extend((tile["x"], tile["y"]) for tile in payload["tiles"])
    assert len(coords) == len(set(coords)) == first["matched_total"]
    return pages


async def _tactical(endpoint: _Endpoint) -> list:
    """验证同单位的引用别名、战损及完整路径批次，并保留双传输比对载荷。"""
    game = endpoint.bundle.game_port
    records = []
    for ref, coords in ((101, ()), ("U1", ()), ("U1", _TARGETS[:1]), (101, _TARGETS)):
        start = len(endpoint.calls)
        snapshot = await asyncio.wait_for(game.get_tactical_candidates(ref, target_coords=coords), 10)
        calls = endpoint.calls[start:]
        assert [name for name, _, _ in calls] == ([_CONTEXT, _PATH] if coords else [_CONTEXT])
        assert (snapshot.unit_ref, snapshot.resolved_unit_id, snapshot.short_code) == (ref, 101, "U1")
        assert snapshot.visible_enemy_count == 1
        payload = snapshot.unit_context_payload
        assert payload["unit"]["unit_id"] == 101 and payload["surrounding_tiles"]
        actions = payload["candidate_actions"]
        assert [action["action_id"] for action in actions] == [
            f"ACT_{i:02d}" for i in range(1, len(actions) + 1)
        ]
        combat = next(action["combat_preview"] for action in actions if action["action_type"] == "MELEE_ATTACK")
        assert combat["target_enemy_type"] == "UNIT_BARBARIAN_ARCHER" and combat["target_hp_before"] == 35
        # 此快照的真实 MOCK 以攻击前血量与地形修正描述战损预览。
        assert combat["terrain_modifier_note"] in {"HILL_DEFENSE", "OPEN_TERRAIN"}
        previews = snapshot.path_previews
        assert [(item["target_x"], item["target_y"]) for item in previews] == list(coords)
        if coords:
            assert calls[1][1] == {
                "unit_id": 101, "targets": [{"target_x": x, "target_y": y} for x, y in coords],
            }
            assert previews[0]["estimated_turns"] == 1
            assert previews[0]["waypoints"] == [{"x": 15, "y": 18, "turn": 1}]
        if len(coords) == 16:
            assert previews[1]["estimated_turns"] == 0 and previews[1]["waypoints"] == []
            assert previews[0] == previews[2] and previews[6] == previews[7]
            assert previews[9]["estimated_turns"] is None
            assert previews[9]["blocked_reason"] == "TARGET_OUT_OF_BOUNDS"
        records.append(snapshot.model_dump(mode="json"))
    assert records[0] == {**records[1], "unit_ref": 101}
    assert records[2]["path_previews"] == records[3]["path_previews"][:1]
    start = len(endpoint.calls)
    with pytest.raises(ValueError):
        await asyncio.wait_for(game.get_tactical_candidates(101, target_coords=(*_TARGETS, _TARGETS[0])), 1)
    assert len(endpoint.calls) == start
    return records


async def _parity_evidence(endpoint: _Endpoint, turn: TurnSyncContextDTO) -> dict:
    """核对快照事实和全景、局部渲染，保留业务字段供严格双模式比较。"""
    assert isinstance(turn, TurnSyncContextDTO)
    assert (turn.game_id, turn.turn_number, turn.turn_seq) == (
        _GAME, _TURN, endpoint.calls[0][2]["turn_overview_auto_seq"],
    )
    _assert_writable_mock(endpoint)
    codes = endpoint.bundle.shortcode_port
    assert turn.short_code_table_md == codes.format_index_markdown()
    expected = {
        101: ("U1", "UNIT_SCOUT", 100, 14, 18),
        102: ("U2", "UNIT_COMPOSITE_BOWMAN", 100, 13, 17),
        103: ("U3", "UNIT_SPEARMAN", 95, 13, 18),
    }
    assert {unit.unit_id: (unit.short_code, unit.unit_type, unit.hp, unit.x, unit.y)
            for unit in turn.survival_snapshot} == expected
    for unit in turn.survival_snapshot:
        entry = codes.resolve_entity(unit.short_code, "UNIT")
        assert entry is not None and entry == codes.resolve_entity(unit.unit_id, "UNIT")
        assert entry in turn.short_codes and entry.short_code in turn.short_code_table_md
        assert unit.alive is True and unit.max_hp == 100
        assert f"单位 {unit.unit_id} {unit.unit_type} HP{unit.hp}/{unit.max_hp} " in turn.scalar_digest

    overview = turn.overview_image_ref
    assert overview.viewport.is_full_overview
    assert (overview.viewport.width_px, overview.viewport.height_px) == (1280, 720)
    overview_codes = await _picture(endpoint, overview, turn.short_codes)
    sync_pages = _pages(endpoint.calls, windowed=False)
    tactical = await _tactical(endpoint)

    start = len(endpoint.calls)
    local = await asyncio.wait_for(endpoint.invoke("parity-local", "inspect_local_map", {
        "center_x": 14, "center_y": 18, "radius": 2, "refresh_tiles": True,
    }), 15)
    assert local.ok and not local.is_infra_fault and local.fault is None and local.content_text
    assert all(name == _MAP for name, _, _ in endpoint.calls[start:])
    local_pages = _pages(endpoint.calls[start:], windowed=True)
    ref = local.new_image_ref
    assert ref is not None and ref.image_ref_id != overview.image_ref_id
    assert (ref.viewport.center_x, ref.viewport.center_y, ref.viewport.radius) == (14, 18, 2)
    assert not ref.viewport.is_full_overview
    assert "U1" in {entry.short_code for entry in local.local_short_codes}
    await _picture(endpoint, ref, local.local_short_codes)
    comparable_local = local.model_dump(mode="json", exclude={"new_image_ref": _IMAGE_NOISE})
    # 文本内如引用本次签发的图号，仅替换该确切值。
    comparable_local["content_text"] = local.content_text.replace(ref.image_ref_id, "<image_ref_id>")
    return {
        "turn": turn.model_dump(mode="json", exclude={"overview_image_ref": _IMAGE_NOISE}),
        "overview_codes": overview_codes,
        "sync_pages": sync_pages, "tactical": tactical, "local_pages": local_pages,
        "local": comparable_local,
    }


async def test_layer2_t2_dual_factory_parity(tmp_path, monkeypatch, stdio_processes):
    """让两个独立服务同时处理同一快照，严格比对同步、查询与落盘的业务字段。"""
    async with _dual_mock(tmp_path, monkeypatch, stdio_processes) as dual:
        await dual.start_http()
        async with asyncio.TaskGroup() as tasks:
            syncs = [tasks.create_task(endpoint.sync()) for endpoint in dual.endpoints]
        dual.assert_both_alive()
        async with asyncio.TaskGroup() as tasks:
            evidence = [
                tasks.create_task(_parity_evidence(endpoint, sync.result()))
                for endpoint, sync in zip(dual.endpoints, syncs, strict=True)
            ]
        dual.assert_both_alive()
        assert evidence[0].result() == evidence[1].result()


async def test_layer2_t2_dual_factory_close(tmp_path, monkeypatch, stdio_processes):
    """验证并发回执配对、跨任务关闭、终态快速失败和两棵进程树退出。"""
    async with _dual_mock(tmp_path, monkeypatch, stdio_processes) as dual:
        await dual.start_http()
        async with asyncio.TaskGroup() as tasks:
            for endpoint in dual.endpoints:
                tasks.create_task(endpoint.sync())
        dual.assert_both_alive()

        requests = []
        async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
            for endpoint in dual.endpoints:
                for unit_id, code in ((101, "U1"), (102, "U2"), (103, "U3")):
                    call_id = f"{endpoint.mode}-{unit_id}"
                    task = tasks.create_task(endpoint.invoke(call_id, _CONTEXT, {"unit_id": code}))
                    requests.append((unit_id, task))
        for unit_id, task in requests:
            reply = task.result()
            assert reply.ok and not reply.is_infra_fault and reply.fault is None, reply.content_text
            assert json.loads(reply.content_text)["unit"]["unit_id"] == unit_id

        dual.assert_both_alive()
        async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
            for endpoint in dual.endpoints:
                assert endpoint.bundle.shortcode_port.resolve_entity("U1", "UNIT") is not None
                for _ in range(2):
                    tasks.create_task(endpoint.bundle.game_port.aclose())

        for endpoint in dual.endpoints:
            game = endpoint.bundle.game_port
            codes = endpoint.bundle.shortcode_port
            count = len(endpoint.calls)
            async with asyncio.timeout(1):
                await asyncio.create_task(game.aclose())
                with pytest.raises(GameAdapterFaultError) as closed:
                    await game.sync_turn_context(_GAME)
                readonly = await endpoint.invoke("closed", _CONTEXT, {"unit_id": "U1"})
            assert closed.value.fault.code == "ADAPTER_UNAVAILABLE" and not closed.value.fault.retryable
            assert not readonly.ok and readonly.is_infra_fault and readonly.fault is not None
            assert readonly.fault.code == "ADAPTER_UNAVAILABLE" and not readonly.fault.retryable
            assert len(endpoint.calls) == count
            assert codes.format_index_markdown() == ""
            assert codes.resolve_entity("U1", "UNIT") is None and codes.resolve_entity(101, "UNIT") is None
            assert game._state._session.state is McpSessionStateEnum.CLOSED
            assert game._state._session._owner_task is None
            owner, = endpoint.owners
            assert owner.done() and owner.exception() is None
        assert not dual.transport_errors

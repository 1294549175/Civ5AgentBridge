"""用真实双传输验证可写 MOCK 的快照往返、分支隔离与故障重建。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

import httpx2
import mcp.client.stdio as stdio_client
import pytest

from civ5_agent_console.orchestrator.foundation.media_asset_store import MediaAssetStore
from civ5_agent_console.orchestrator.game_adapter import create_game_adapter
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.game_state import TurnOverviewDTO
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.schemas.orchestrator import AtomicCommandCategoryEnum, AtomicGameCommandDTO

from ._layer2_process_guard import (
    ProcessIdentity,
    assert_process_tree_identities_exited,
    capture_process_tree_identities,
    terminate_process_identities,
)
from .test_layer0_integration import (
    MOCK,
    PYTHON_ENV,
    ROOT,
    _cleanup_process,
    _cleanup_step,
    _finish_cleanup,
    fault_injection_stdio_config,
    free_port,
    http_config,
    stdio_config,
    stdio_processes,
    stop_http,
    suspend_process,
)


pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.parametrize("mode", ("stdio", "streamable-http")),
]
_LIMIT = 40
_TURN = 45
_OLD_GAME = "t2-snapshot-A"
_NEW_GAME = "t2-snapshot-B"
_OLD_UNIT = 101
_NEW_UNIT = 901
_OLD_POS = (14, 18)
_NEW_POS = (15, 18)
_NEW_NAME = "换档侦察队"
_LOAD = "load_turn_snapshot"


def _default_snapshot_files():
    """记录默认目录的文件名、内容与修改时间，检测新增和原地改写。"""
    return {
        path.relative_to(MOCK.parent): (sha256(path.read_bytes()).digest(), path.stat().st_mtime_ns)
        for path in MOCK.parent.rglob("*")
        if path.is_file()
    }


@pytest.fixture(autouse=True)
def _protect_default_snapshots():
    """在每个节点结束时核对默认目录，即使测试主体提前失败也会检查。"""
    before = _default_snapshot_files()
    yield
    assert _default_snapshot_files() == before


async def _check_process_exit(errors: list[BaseException], identities: set[ProcessIdentity]) -> None:
    """启动失败和正常收尾都先验证退出，保留原失败后再按身份补救。"""
    error_count = len(errors)
    await _cleanup_step(errors, lambda: assert_process_tree_identities_exited(identities), timeout=6)
    if len(errors) != error_count:
        await _cleanup_step(errors, lambda: terminate_process_identities(identities), timeout=None)
        await _cleanup_step(errors, lambda: assert_process_tree_identities_exited(identities), timeout=6)


async def _launch_http(port: int, snapshots: Path, initial: Path) -> subprocess.Popen:
    """沿用封版 HTTP 夹具的启动和就绪语义，并允许传入本代临时快照。"""
    proc = subprocess.Popen(
        [
            sys._base_executable, "-m", "civ5_agent_console.mcp_server", "serve",
            "--transport", "streamable-http", "--host", "127.0.0.1", "--port", str(port),
            "--mock-snapshot", str(initial), "--snapshots-dir", str(snapshots),
        ],
        cwd=ROOT,
        env={**os.environ, **PYTHON_ENV},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    identities: set[ProcessIdentity] = set()
    try:
        identities.update(capture_process_tree_identities(proc))
        assert any(item.pid == proc.pid for item in identities)
        for _ in range(150):
            if proc.poll() is not None:
                raise RuntimeError(f"HTTP 服务提前退出 {proc.returncode}")
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                return proc
            except OSError:
                await asyncio.sleep(0.1)  # 仅轮询启动就绪，业务交错由事件驱动。
        raise TimeoutError("HTTP 服务未监听")
    except BaseException as error:
        errors: list[BaseException] = []
        await _cleanup_step(errors, lambda: identities.update(capture_process_tree_identities(proc)))
        await _cleanup_step(errors, lambda: stop_http(proc), timeout=None)
        await _check_process_exit(errors, identities)
        if errors:
            raise BaseExceptionGroup("HTTP 启动及清理失败", [error, *errors]) from None
        raise


class _LoadWire:
    """观察真实 tools/call 下行，并可在指定读档写入传输后暂停测试流程。"""

    def __init__(self):
        """为每一代保留独立的请求记录、进程树与发送屏障。"""
        self.processes = []
        self.identities: set[ProcessIdentity] = set()
        self.calls: list[tuple[str, dict]] = []
        self.fail_path: str | None = None
        self.sent = asyncio.Event()
        self.release = asyncio.Event()

    def capture(self, process):
        """保留根和已见后代的创建身份，根退出后仍可逐一核对。"""
        self.identities.update(capture_process_tree_identities(process))
        assert any(item.pid == process.pid for item in self.identities)

    def before_send(self, body: bytes) -> bool:
        """按真实报文识别目标读档，暂停服务以锁定应答尚未产生的时点。"""
        message = json.loads(body)
        if message.get("method") != "tools/call":
            return False
        name = message["params"]["name"]
        args = message["params"].get("arguments", {})
        self.calls.append((name, args))
        if name != _LOAD or self.fail_path is None or args.get("snapshot_path") != self.fail_path:
            return False
        process, = self.processes
        self.capture(process)
        suspend_process(process.pid)
        return True

    async def after_send(self):
        """底层写入已经返回，等待测试检查隔离并终止真实进程。"""
        self.sent.set()
        await self.release.wait()

    def observe_stdio(self, patch):
        """在封版进程记录器上包装真实 stdin，保留 SDK 启动与清理路径。"""
        spawn = stdio_client._create_platform_compatible_process

        async def observed_spawn(*args, **kwargs):
            """记录真实服务并包装各代独立的发送方法。"""
            process = await spawn(*args, **kwargs)
            self.processes.append(process)
            self.capture(process)
            send = process.stdin.send

            async def observed_send(body):
                """发送原始 JSON 字节后触发目标读档屏障。"""
                targeted = self.before_send(body)
                await send(body)
                if targeted:
                    await self.after_send()

            patch.setattr(process.stdin, "send", observed_send)
            return process

        patch.setattr(stdio_client, "_create_platform_compatible_process", observed_spawn)

    def observe_http(self, patch, port):
        """只包装本代 HTTP POST，请求与应答仍经真实套接字往返。"""
        handle = httpx2.AsyncHTTPTransport.handle_async_request

        async def observed_handle(transport, request):
            """保持 GET 和关闭会话流量原样，限定观察范围为本地当前服务。"""
            if request.url.host == "127.0.0.1" and request.url.port == port and request.method == "POST":
                request.stream = _ObservedBody(request.stream, self)
            return await handle(transport, request)

        patch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", observed_handle)


class _ObservedBody(httpx2.AsyncByteStream):
    """在 HTTP/1.1 请求体写入套接字后发出屏障信号。"""

    def __init__(self, inner, wire):
        """保存原字节流以透传请求体及关闭动作。"""
        self.inner = inner
        self.wire = wire

    async def __aiter__(self):
        """HTTP 发送当前数据块后才继续拉取下一块，此时可注入断连。"""
        async for body in self.inner:
            targeted = self.wire.before_send(body)
            yield body
            if targeted:
                await self.wire.after_send()

    async def aclose(self):
        """关闭原请求体，保持 HTTP 客户端原有清理语义。"""
        await self.inner.aclose()


@asynccontextmanager
async def _generation(mode, directory, monkeypatch, stdio_processes, *, initial=MOCK, killable=False):
    """给每代服务独立的输入、输出和资产位置，退出时核验整个进程树。"""
    snapshots = directory / "snapshots"
    inputs = snapshots / "inputs"
    inputs.mkdir(parents=True)
    seed = inputs / "initial.json"
    seed.write_bytes(initial.read_bytes())
    wire = _LoadWire()
    store = MediaAssetStore(directory / "assets")
    bundle = None
    http = None
    body_error = None
    start = len(stdio_processes)
    with monkeypatch.context() as patch:
        patch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
        try:
            if mode == "stdio":
                config = fault_injection_stdio_config(snapshots) if killable else stdio_config(snapshots)
                args = tuple(str(seed) if arg == str(MOCK) else arg for arg in config.stdio.args)
                config = replace(config, stdio=replace(config.stdio, args=args))
                wire.observe_stdio(patch)
            else:
                port = free_port()
                http = await _launch_http(port, snapshots, seed)
                wire.processes.append(http)
                wire.capture(http)
                wire.observe_http(patch, port)
                config = http_config(port)
                config = replace(config, streamable_http=replace(
                    config.streamable_http, http_timeout_sec=10, sse_read_timeout_sec=10,
                ))
            bundle = create_game_adapter(config=config, asset_store=store)
            async with asyncio.timeout(_LIMIT):
                yield bundle, store, snapshots, wire
        except BaseException as error:
            body_error = error
            raise
        finally:
            errors: list[BaseException] = []
            processes = [http] if http is not None else stdio_processes[start:]
            for process in processes:
                await _cleanup_step(errors, lambda: wire.capture(process))
            if bundle is not None:
                await _cleanup_step(errors, bundle.game_port.aclose, timeout=15)
            if http is not None:
                await _cleanup_step(errors, lambda: stop_http(http), timeout=None)
            else:
                for process in processes:
                    await _cleanup_step(errors, lambda: _cleanup_process(process, errors), timeout=None)
            await _check_process_exit(errors, wire.identities)
            if body_error is not None and errors:
                raise BaseExceptionGroup("快照测试及进程清理失败", [body_error, *errors]) from None
            _finish_cleanup(body_error, errors)


def _alternate_snapshot(snapshots):
    """在同一回合替换单位身份和坐标，让短码复用与旧绑定泄漏可区分。"""
    document = json.loads((snapshots / "inputs" / "initial.json").read_text(encoding="utf-8"))
    overview = document["initial_overview"]
    unit = next(item for item in overview["our_units"] if item["unit_id"] == _OLD_UNIT)
    unit.update(unit_id=_NEW_UNIT, name=_NEW_NAME, x=_NEW_POS[0], y=_NEW_POS[1])
    for status in (document["end_turn_status"], overview.get("end_turn_status")):
        if status and status["blocking_unit_id"] == _OLD_UNIT:
            status.update(blocking_unit_id=_NEW_UNIT, notification_summary=f"{_NEW_NAME}等待指令")
    promotions = document.get("unit_promotions", {})
    if str(_OLD_UNIT) in promotions:
        promotions[str(_NEW_UNIT)] = promotions.pop(str(_OLD_UNIT))
    path = snapshots / "inputs" / "alternate.json"
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return path


def _published_overview(bundle):
    """读取同步实际发布的概览，用于与独立的读档回执逐字段对账。"""
    cache = bundle.game_port._state.perception.cache
    assert cache is not None
    return cache.overview


def _assert_own_overview(actual: TurnOverviewDTO, expected: TurnOverviewDTO):
    """逐字段核对己方状态，感知层会按当前视野重新过滤敌方情报。"""
    enemy_fields = {"visible_enemies", "visible_enemy_cities"}
    assert actual.model_dump(exclude=enemy_fields) == expected.model_dump(exclude=enemy_fields)


def _assert_load(result, path, expected: TurnOverviewDTO | None = None):
    """核对真实回执中的绝对规范路径、模式、回合及可选精确概览。"""
    assert result.loaded is True and result.runtime_mode == "MOCK"
    assert Path(result.snapshot_path) == path.resolve(strict=True)
    assert (result.overview.turn_number, result.overview.active_player_id) == (_TURN, 0)
    assert result.overview.player_civ
    if expected is not None:
        _assert_own_overview(result.overview, expected)


async def _save(game, snapshots, tag):
    """核对保存回执指向临时输出目录中的实际 JSON 文件。"""
    path = Path(await game.save_turn_snapshot(tag))
    assert path == path.resolve(strict=True) and path.parent == snapshots.resolve()
    assert path.is_file() and path.suffix == ".json"
    return path


def _unit_entry(bundle, unit_id):
    """按真实单位号找当前短码，避免用短码文本推断实体身份。"""
    entry = bundle.shortcode_port.resolve_entity(unit_id, "UNIT")
    assert entry is not None
    assert bundle.shortcode_port.resolve_entity(entry.short_code, "UNIT") == entry
    return entry


def _inspect(bundle, game_id, x, y, *, call_id="t2-snapshot-map"):
    """从只读端口请求当前局部图，并要求绘制真实单位短码。"""
    return bundle.readonly_tools_port.invoke_tool(
        "TIER2_CHIEF",
        ToolCallDTO(call_id=call_id, tool_name="inspect_local_map", arguments={
            "center_x": x, "center_y": y, "radius": 1, "overlays": ["SHORT_CODE_BADGES"],
        }),
        game_id=game_id, turn_number=_TURN,
    )


def _assert_hidden(bundle, entry):
    """同步公开端口与感知缓存必须同时隐藏上一个分支。"""
    assert bundle.shortcode_port.format_index_markdown() == ""
    assert bundle.shortcode_port.resolve_entity(entry.entity_id, "UNIT") is None
    assert bundle.shortcode_port.resolve_entity(entry.short_code, "UNIT") is None
    assert bundle.shortcode_port.resolve_entity(_OLD_UNIT, "UNIT") is None
    assert bundle.game_port._state.perception.cache is None


async def _assert_requires_sync(bundle, wire, entry, *, faulted=False):
    """验证战术、短码写和缓存地图均在本地拒绝，旧请求不会再次下行。"""
    _assert_hidden(bundle, entry)
    before = list(wire.calls)
    game = bundle.game_port
    command = AtomicGameCommandDTO(
        command_id="t2-snapshot-old-unit",
        category=AtomicCommandCategoryEnum.UNIT_STEP,
        mcp_tool_name="execute_unit_step",
        actor_ref=entry.short_code,
        params={"action_type": "MOVE_STEP", "target_x": _NEW_POS[0], "target_y": _NEW_POS[1]},
    )
    if faulted:
        for invoke in (lambda: game.get_tactical_candidates(entry.short_code), lambda: game.execute_command(command)):
            with pytest.raises(GameAdapterFaultError) as caught:
                await invoke()
            assert caught.value.fault.code == "ADAPTER_UNAVAILABLE"
    else:
        with pytest.raises(ValueError, match="请先同步"):
            await game.get_tactical_candidates(entry.short_code)
        receipt = await game.execute_command(command)
        assert not receipt.ok and not receipt.side_effect_committed
        assert receipt.error_code == "INVALID_PARAMS" and "需要有效的当前回合视野" in receipt.error_message

    result = await _inspect(bundle, _OLD_GAME, *_OLD_POS)
    assert not result.ok and result.new_image_ref is None and result.local_short_codes == []
    if faulted:
        assert result.is_infra_fault and result.fault.code == "ADAPTER_UNAVAILABLE"
    else:
        assert not result.is_infra_fault and "TURN_SYNC_REQUIRED" in result.content_text
    assert wire.calls == before


async def _assert_image(store, ref, entry, stale_entry=None):
    """核对磁盘 PNG、引用和短码元数据均匹配本分支，允许旧资产继续留档。"""
    stored, codes = await store.get_asset_meta(ref.image_ref_id)
    assert stored == ref and entry in codes
    assert stale_entry is None or stale_entry not in codes
    png = store.resolve_local_path(ref.image_ref_id).read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert (ref.byte_size, ref.sha256) == (len(png), sha256(png).hexdigest())


async def _assert_new_branch(bundle, store, game_id, stale_entry, stale_refs, *, expected=None):
    """检查新概览、索引、战术和两种图均绑定替换后的单位。"""
    game = bundle.game_port
    context = await game.sync_turn_context(game_id_override=game_id)
    overview = _published_overview(bundle)
    if expected is not None:
        _assert_own_overview(overview, expected)
    assert (context.game_id, context.turn_number) == (game_id, _TURN)
    entry = _unit_entry(bundle, _NEW_UNIT)
    assert (entry.display_name, entry.x, entry.y) == (_NEW_NAME, *_NEW_POS)
    assert context.short_code_table_md == bundle.shortcode_port.format_index_markdown()
    assert _NEW_NAME in context.short_code_table_md and stale_entry.display_name not in context.short_code_table_md
    assert bundle.shortcode_port.resolve_entity(_OLD_UNIT, "UNIT") is None
    assert bundle.shortcode_port.resolve_entity(stale_entry.entity_id, "UNIT") is None
    old_binding = bundle.shortcode_port.resolve_entity(stale_entry.short_code, "UNIT")
    assert old_binding is None or old_binding.entity_id != stale_entry.entity_id
    unit = next(unit for unit in overview.our_units if unit.unit_id == _NEW_UNIT)
    assert (unit.name, unit.x, unit.y) == (_NEW_NAME, *_NEW_POS)
    assert all(unit.unit_id != _OLD_UNIT for unit in overview.our_units)
    survival = next(unit for unit in context.survival_snapshot if unit.unit_id == _NEW_UNIT)
    assert (survival.short_code, survival.x, survival.y) == (entry.short_code, *_NEW_POS)
    tactical = await game.get_tactical_candidates(entry.short_code)
    assert tactical.resolved_unit_id == _NEW_UNIT and tactical.unit_context_payload["unit"] == unit.model_dump(mode="json")
    local = await _inspect(bundle, game_id, *_NEW_POS)
    assert local.ok and entry in local.local_short_codes and stale_entry not in local.local_short_codes
    for ref in (context.overview_image_ref, local.new_image_ref):
        assert (ref.game_id, ref.turn_number) == (game_id, _TURN)
        assert ref.image_ref_id not in {old.image_ref_id for old in stale_refs}
        await _assert_image(store, ref, entry, stale_entry)
    return context


async def test_layer2_t2_snapshot_switch_roundtrip(mode, tmp_path, monkeypatch, stdio_processes):
    """购地形成金币与地块差异，验证 A、B 均可保存并从真实服务恢复。"""
    async with _generation(mode, tmp_path, monkeypatch, stdio_processes) as (bundle, _, snapshots, wire):
        game = bundle.game_port
        await game.sync_turn_context(game_id_override=_OLD_GAME)
        a = _published_overview(bundle)
        path_a = await _save(game, snapshots, "t2-state-a")

        receipt = await game.execute_command(AtomicGameCommandDTO(
            command_id="t2-snapshot-purchase",
            category=AtomicCommandCategoryEnum.CITY_PURCHASE,
            mcp_tool_name="purchase_city_asset",
            params={"city_id": 1, "asset_kind": "PLOT", "target_x": 12, "target_y": 16},
        ))
        assert receipt.ok and receipt.side_effect_committed and receipt.confirm_token_auto_consumed
        await game.sync_turn_context(game_id_override=_OLD_GAME)
        b = _published_overview(bundle)
        path_b = await _save(game, snapshots, "t2-state-b")
        assert path_a != path_b
        assert (a.yields["gold"], b.yields["gold"]) == (265, 200)
        assert tuple(json.loads(path.read_text(encoding="utf-8"))["economy"]["gold"]
                     for path in (path_a, path_b)) == (265, 200)

        # 用相对路径与含空白的绝对路径分别核对规范化返回。
        for path, request, expected in ((path_a, path_a.name, a), (path_b, f" {path_b.as_posix()} ", b)):
            result = await game.load_turn_snapshot(request)
            _assert_load(result, path, expected)
            context = await game.sync_turn_context(game_id_override=_OLD_GAME)
            assert (context.game_id, context.turn_number) == (_OLD_GAME, _TURN)
            assert _published_overview(bundle) == expected
        assert len(wire.processes) == 1


@pytest.mark.parametrize("game_id", (_OLD_GAME, _NEW_GAME), ids=("same-turn", "cross-game"))
async def test_layer2_t2_snapshot_switch_identity(mode, game_id, tmp_path, monkeypatch, stdio_processes):
    """同回合与跨局读档均屏蔽旧索引、旧图及依赖缓存的公开调用。"""
    async with _generation(mode, tmp_path, monkeypatch, stdio_processes) as (bundle, store, snapshots, wire):
        game = bundle.game_port
        old = await game.sync_turn_context(game_id_override=_OLD_GAME)
        entry = _unit_entry(bundle, _OLD_UNIT)
        old_map = await _inspect(bundle, _OLD_GAME, *_OLD_POS)
        assert old_map.ok and entry in old_map.local_short_codes
        await _assert_image(store, old.overview_image_ref, entry)
        await _assert_image(store, old_map.new_image_ref, entry)
        path = _alternate_snapshot(snapshots)

        result = await game.load_turn_snapshot(str(path))
        _assert_load(result, path)
        await _assert_requires_sync(bundle, wire, entry)
        new = await _assert_new_branch(
            bundle, store, game_id, entry, (old.overview_image_ref, old_map.new_image_ref), expected=result.overview,
        )
        assert new.overview_image_ref.sha256 != old.overview_image_ref.sha256
        if game_id != _OLD_GAME:
            stale = await _inspect(bundle, _OLD_GAME, *_OLD_POS)
            assert not stale.ok and stale.new_image_ref is None and stale.local_short_codes == []
            assert "TURN_CONTEXT_MISMATCH" in stale.content_text
        assert len(wire.processes) == 1


async def _queued(group, invoke):
    """等任务进入公开调用并运行到首次挂起，固定共享锁前的排队顺序。"""
    entered = asyncio.Event()

    async def run():
        """先发到达信号，再直接进入入口，中间无调度点。"""
        entered.set()
        return await invoke()

    task = group.create_task(run())
    await entered.wait()
    return task


async def test_layer2_t2_snapshot_switch_inflight(mode, tmp_path, monkeypatch, stdio_processes):
    """旧局部图落盘期间排入加载与旧查询，验证线性化顺序和旧请求屏蔽。"""
    async with _generation(mode, tmp_path, monkeypatch, stdio_processes) as (bundle, store, snapshots, wire):
        game = bundle.game_port
        old = await game.sync_turn_context(game_id_override=_OLD_GAME)
        entry = _unit_entry(bundle, _OLD_UNIT)
        path = _alternate_snapshot(snapshots)
        image_entered = asyncio.Event()
        release_image = asyncio.Event()
        persisted = []
        put_png = store.put_png

        async def gated_put(*args, **kwargs):
            """截住第一张局部图，放行后仍调用真实异步资产写入。"""
            if not image_entered.is_set():
                image_entered.set()
                await release_image.wait()
                ref = await put_png(*args, **kwargs)
                persisted.append((ref, list(wire.calls)))
                return ref
            return await put_png(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(store, "put_png", gated_put)
            async with asyncio.TaskGroup() as group:
                picture = group.create_task(_inspect(bundle, _OLD_GAME, *_OLD_POS))
                await image_entered.wait()
                before = list(wire.calls)
                load = await _queued(group, lambda: game.load_turn_snapshot(str(path)))
                stale = await _queued(group, lambda: _inspect(bundle, _OLD_GAME, *_OLD_POS, call_id="queued-old"))
                assert all(not task.done() for task in (picture, load, stale))
                assert wire.calls == before and not persisted
                release_image.set()

        old_map = picture.result()
        assert old_map.ok and entry in old_map.local_short_codes
        assert persisted == [(old_map.new_image_ref, before)]
        assert wire.calls[len(before):] == [(_LOAD, {"snapshot_path": str(path)})]
        result = load.result()
        _assert_load(result, path)
        rejected = stale.result()
        assert rejected.call_id == "queued-old" and not rejected.ok and not rejected.is_infra_fault
        assert "STALE_BRANCH" in rejected.content_text and rejected.new_image_ref is None
        assert rejected.local_short_codes == []
        await _assert_requires_sync(bundle, wire, entry)
        await _assert_image(store, old_map.new_image_ref, entry)
        await _assert_new_branch(
            bundle, store, _NEW_GAME, entry, (old.overview_image_ref, old_map.new_image_ref), expected=result.overview,
        )
        assert len(wire.processes) == 1


async def test_layer2_t2_snapshot_switch_inflight_unknown_load(mode, tmp_path, monkeypatch, stdio_processes):
    """在读档下行后强杀服务，核对故障后隔离并由外层显式重建对账。"""
    async with _generation(
        mode, tmp_path / "first", monkeypatch, stdio_processes, killable=True,
    ) as (bundle, _, snapshots, wire):
        game = bundle.game_port
        old = await game.sync_turn_context(game_id_override=_OLD_GAME)
        entry = _unit_entry(bundle, _OLD_UNIT)
        path = _alternate_snapshot(snapshots)
        wire.fail_path = str(path)
        before = list(wire.calls)

        async def lose_reply():
            """要求公开读档调用以故障结束，保留故障分类供外层核验。"""
            with pytest.raises(GameAdapterFaultError) as caught:
                await game.load_turn_snapshot(str(path))
            return caught.value.fault

        async with asyncio.TaskGroup() as group:
            load = group.create_task(lose_reply())
            await wire.sent.wait()
            try:
                _assert_hidden(bundle, entry)
                assert not load.done()
                process, = wire.processes
                process.kill()
            finally:
                wire.release.set()

        assert load.result().tool_name == _LOAD
        assert wire.calls[len(before):] == [(_LOAD, {"snapshot_path": str(path)})]
        await _assert_requires_sync(bundle, wire, entry, faulted=True)
        assert len(wire.processes) == 1

    # 第一代上下文已核验全部历史 PID 退出，第二代从显式选定的输入开始。
    async with _generation(
        mode, tmp_path / "second", monkeypatch, stdio_processes, initial=path,
    ) as (new, store, _, recovered_wire):
        assert new is not bundle
        _assert_hidden(new, entry)
        expected = json.loads(path.read_text(encoding="utf-8"))["initial_overview"]
        recovered = await _assert_new_branch(new, store, _NEW_GAME, entry, (old.overview_image_ref,))
        overview = _published_overview(new)
        assert (overview.turn_number, overview.player_civ, overview.yields["gold"]) == (
            expected["turn_number"], expected["player_civ"], expected["yields"]["gold"],
        )
        assert recovered.overview_image_ref.sha256 != old.overview_image_ref.sha256
        new_process, = recovered_wire.processes
        assert new_process.pid != process.pid
        assert all(name != _LOAD for name, _ in recovered_wire.calls)
        with pytest.raises(GameAdapterFaultError) as closed:
            await game.sync_turn_context(game_id_override=_OLD_GAME)
        assert closed.value.fault.code == "ADAPTER_UNAVAILABLE"

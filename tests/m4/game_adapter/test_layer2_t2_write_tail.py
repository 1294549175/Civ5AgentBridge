"""用双传输真 MOCK 验证公开写端口、自动确认和回合尾重入。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from hashlib import sha256
import logging
import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from typing import Any

import mcp.client.stdio as stdio_client
import pytest

from civ5_agent_console.orchestrator.foundation.media_asset_store import MediaAssetStore
from civ5_agent_console.orchestrator.game_adapter import create_game_adapter
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum as Category,
    AtomicGameCommandDTO,
    TailSyncStatusEnum as TailStatus,
)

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
    free_port,
    http_config,
    stdio_config,
    stdio_processes,
    stop_http,
)
from .test_layer2_e3_integration import _TOKEN_PATTERN
from .test_layer2_e5_integration import _write_snapshot


pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.parametrize("mode", ("stdio", "streamable-http")),
]
_GAME_ID = "t2-write-tail"
_MOVE = AtomicGameCommandDTO(
    command_id="t2-write-move",
    category=Category.UNIT_STEP,
    mcp_tool_name="execute_unit_step",
    actor_ref="U1",
    target_x=15,
    target_y=18,
    params={"action_type": "MOVE_STEP"},
)
_MOVE_ARGS = {
    "unit_id": 101,
    "action_type": "MOVE_STEP",
    "target_x": 15,
    "target_y": 18,
    "allow_declare_war": False,
}
_END = "end_turn"
_WAIT = "wait_for_next_turn"
_DIPLO = "get_pending_diplo_prompt"
_RESPOND = "respond_to_diplo_prompt"
_TAIL_TOOLS = {_END, _WAIT, _DIPLO, _RESPOND}


@dataclass(frozen=True)
class _Call:
    """保存下行参数副本及确认阶段，便于检查多次调用间的差集。"""

    name: str
    arguments: dict[str, Any]
    confirmation_sent: bool = False


@dataclass
class _Trace:
    """记录透传会话及真实进程，确认令牌原文仅用于泄漏检测。"""

    calls: list[_Call] = field(default_factory=list)
    tokens: list[tuple[str, str]] = field(default_factory=list, repr=False)
    identities: set[ProcessIdentity] = field(default_factory=set)

    def capture(self, process) -> None:
        """累积根与后代的创建身份，以便关闭后核对已脱离根的进程。"""
        self.identities.update(capture_process_tree_identities(process))

    def attach(self, bundle, monkeypatch) -> None:
        """旁听工厂所建会话的真实调用，原样传递参数、回包和异常。"""
        session = bundle.game_port._state._session
        original = session.call_tool

        async def record(name, arguments, **options):
            """仅在记录副本中哈希令牌，实际请求不受观测影响。"""
            captured = deepcopy(arguments)
            if "confirm_token" in captured:
                captured["confirm_token"] = sha256(captured["confirm_token"].encode()).hexdigest()
            self.calls.append(_Call(name, captured, options.get("confirmation_sent", False)))
            result = await original(name, arguments, **options)
            if result.kind is McpOutcomeKind.CONFIRM_REQUIRED:
                self.tokens.append((name, result.confirm_required.confirm_token))
            return result

        monkeypatch.setattr(session, "call_tool", record)

    def tail_names(self, start: int = 0) -> list[str]:
        """提取回合尾相关的有序下行，允许适配器做必要的状态补读。"""
        return [call.name for call in self.calls[start:] if call.name in _TAIL_TOOLS]


async def _launch_http(port: int, seed: Path, snapshots: Path, read_only: bool, trace: _Trace):
    """沿用封版的启动参数、监听探测与失败回收，允许替换快照及只读模式。"""
    command = [
        sys._base_executable, "-m", "civ5_agent_console.mcp_server", "serve",
        "--transport", "streamable-http", "--host", "127.0.0.1", "--port", str(port),
        "--mock-snapshot", str(seed), "--snapshots-dir", str(snapshots),
    ]
    if read_only:
        command.append("--read-only")
    process = subprocess.Popen(
        command, cwd=ROOT, env={**os.environ, **PYTHON_ENV},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        trace.capture(process)
        for _ in range(150):
            if process.poll() is not None:
                raise RuntimeError(f"HTTP 服务提前退出 {process.returncode}")
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                return process
            except OSError:
                await asyncio.sleep(0.1)
        raise TimeoutError("HTTP 服务未监听")
    except BaseException as error:
        await _cleanup(trace, [process], http=process, body_error=error)
        raise


async def _cleanup(trace, processes, *, http=None, bundle=None, body_error=None) -> None:
    """隔离关闭和回收步骤，主体出错时也校验所有已采 PID 并保留原异常。"""
    errors: list[BaseException] = []
    for process in processes:
        await _cleanup_step(errors, lambda: trace.capture(process))
    if bundle is not None:
        await _cleanup_step(errors, bundle.game_port.aclose, timeout=15)
    if http is not None:
        await _cleanup_step(errors, lambda: stop_http(http), timeout=None)
    elif errors or body_error is not None:
        for process in processes:
            await _cleanup_step(errors, lambda: _cleanup_process(process, errors), timeout=None)
    error_count = len(errors)
    await _cleanup_step(errors, lambda: assert_process_tree_identities_exited(trace.identities), timeout=6)
    if len(errors) != error_count:
        # 根进程退出后，封版回收器可能无法从根再次找到此前采集的后代。
        await _cleanup_step(errors, lambda: terminate_process_identities(trace.identities), timeout=None)
        await _cleanup_step(errors, lambda: assert_process_tree_identities_exited(trace.identities), timeout=6)
    if errors:
        if body_error is not None:
            raise BaseExceptionGroup("写入测试及进程清理失败", [body_error, *errors]) from None
        if len(errors) == 1:
            raise errors[0]
        raise BaseExceptionGroup("写入测试进程清理失败", errors)


@asynccontextmanager
async def _live(mode, directory, monkeypatch, stdio_processes, *, variant=None, read_only=False):
    """给每个真服务隔离输入、快照输出和资产目录，并用公开工厂完成首次同步。"""
    snapshots = directory / "snapshots"
    # 服务会校验初始快照位于配置的快照根下。
    inputs = snapshots / "inputs"
    inputs.mkdir(parents=True)
    if variant is None:
        seed = inputs / MOCK.name
        copyfile(MOCK, seed)
    else:
        seed = _write_snapshot(inputs, diplo=variant == "diplo")

    trace = _Trace()
    bundle = http = body_error = None
    first_process = len(stdio_processes)
    with monkeypatch.context() as patch:
        patch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
        try:
            if mode == "stdio":
                # 复用封版命令行，仅替换快照输入，保留 SDK 的真实进程创建行为。
                config = stdio_config(snapshots, read_only=read_only)
                args = tuple(str(seed) if arg == str(MOCK) else arg for arg in config.stdio.args)
                config = replace(config, stdio=replace(config.stdio, args=args))
                spawn = stdio_client._create_platform_compatible_process

                async def record_spawn(*args, **kwargs):
                    """在真实子进程拉起后立即采样，提前保留根及后代。"""
                    process = await spawn(*args, **kwargs)
                    trace.capture(process)
                    return process

                patch.setattr(stdio_client, "_create_platform_compatible_process", record_spawn)
            else:
                port = free_port()
                http = await _launch_http(port, seed, snapshots, read_only, trace)
                config = http_config(port)
                config = replace(config, streamable_http=replace(
                    config.streamable_http, http_timeout_sec=10, sse_read_timeout_sec=10,
                ))
            bundle = create_game_adapter(config=config, asset_store=MediaAssetStore(directory / "assets"))
            trace.attach(bundle, patch)
            async with asyncio.timeout(45):
                before = await bundle.game_port.sync_turn_context(_GAME_ID)
                processes = [http] if http is not None else stdio_processes[first_process:]
                process, = processes
                trace.capture(process)
                assert before.turn_number == 45
                assert any(item.pid == process.pid for item in trace.identities) and process.returncode is None
                yield bundle, before, trace
        except BaseException as error:
            body_error = error
            raise
        finally:
            processes = [http] if http is not None else stdio_processes[first_process:]
            await _cleanup(trace, processes, http=http, bundle=bundle, body_error=body_error)


def _assert_confirmation(calls: list[_Call], trace: _Trace, name: str, arguments: dict, *, index=0):
    """逐项对账首发和二发，只允许真实服务签发的匹配令牌进入二发参数。"""
    token = [token for tool, token in trace.tokens if tool == name][index]
    assert _TOKEN_PATTERN.fullmatch(token) is not None
    assert calls == [
        _Call(name, arguments),
        _Call(name, arguments | {"confirm_token": sha256(token.encode()).hexdigest()}, True),
    ]


def _assert_written(receipt, command, summary: str, *, auto_consumed=False) -> None:
    """核对回执与原命令的关联、提交状态和不推进回合的普通写语义。"""
    assert receipt.command_id == command.command_id
    assert receipt.ok is True, (receipt.error_code, receipt.error_message)
    assert receipt.side_effect_committed is True
    assert receipt.confirm_token_auto_consumed is auto_consumed
    assert receipt.summary == summary
    assert receipt.error_code is None and receipt.error_message is None
    assert receipt.new_turn_seq is None


def _assert_rejected(receipt, command, code: str) -> None:
    """核对前拒回执可供调用方重排，并且没有提交证据。"""
    assert receipt.command_id == command.command_id
    assert receipt.ok is False
    assert receipt.side_effect_committed is False
    assert receipt.confirm_token_auto_consumed is False
    assert receipt.error_code == code
    assert receipt.error_message and receipt.error_message.strip()
    assert receipt.delta_observation == {}
    assert receipt.derived_pending_prompts == []
    assert receipt.new_turn_seq is None


def _assert_waits(trace: _Trace, baseline: int, count: int) -> None:
    """检查每次真实等待均使用原始基线，并启用外交中断。"""
    waits = [call for call in trace.calls if call.name == _WAIT]
    assert len(waits) == count
    for call in waits:
        assert call.arguments["after_turn_seq"] == baseline
        assert call.arguments["interrupt_on_diplo_prompt"] is True
        assert call.confirmation_sent is True


async def _assert_advanced(game, ready, before) -> None:
    """用回执和下一次真实同步交叉验证回合号与序号各推进一轮。"""
    assert ready.status is TailStatus.NEXT_TURN_READY
    assert (ready.new_turn_number, ready.new_turn_seq) == (before.turn_number + 1, before.turn_seq + 1)
    after = await game.sync_turn_context(_GAME_ID)
    assert (after.turn_number, after.turn_seq) == (ready.new_turn_number, ready.new_turn_seq)


async def test_layer2_t2_write_tail_direct_confirm(mode, tmp_path, monkeypatch, stdio_processes, caplog, capfd):
    """核对直接移动和地块购买的下行次数、回执、真实状态与令牌脱敏。"""
    caplog.set_level(logging.DEBUG)
    async with _live(mode, tmp_path, monkeypatch, stdio_processes) as (bundle, before, trace):
        game = bundle.game_port
        # 同步重新从服务取数，借用已发布视野读取独立于写回执的领域值。
        cache = game._state.require_cache()
        unit = next(unit for unit in cache.overview.our_units if unit.unit_id == 101)
        assert (unit.x, unit.y) == (14, 18)
        start = len(trace.calls)
        moved = await game.execute_command(_MOVE)
        assert trace.calls[start:] == [_Call("execute_unit_step", _MOVE_ARGS)]
        assert trace.tokens == []
        _assert_written(moved, _MOVE, "单位行动已执行")
        assert moved.derived_pending_prompts == []
        unit_after = moved.delta_observation["unit_after"]
        assert (unit_after["unit_id"], unit_after["x"], unit_after["y"]) == (101, 15, 18)
        synced = await game.sync_turn_context(_GAME_ID)
        assert (synced.turn_number, synced.turn_seq) == (before.turn_number, before.turn_seq)
        cache = game._state.require_cache()
        unit = next(unit for unit in cache.overview.our_units if unit.unit_id == 101)
        assert (unit.x, unit.y) == (15, 18)

        coords = (12, 16)
        owner = cache.overview.active_player_id
        assert owner == 0
        assert cache.intel.economy.gold == 265
        assert coords not in cache.tiles or cache.tiles[coords].owner_id != owner
        purchase = AtomicGameCommandDTO(
            command_id="t2-write-plot", category=Category.CITY_PURCHASE,
            mcp_tool_name="purchase_city_asset", actor_ref="C1",
            target_x=coords[0], target_y=coords[1], params={"asset_kind": "PLOT"},
        )
        start = len(trace.calls)
        bought = await game.execute_command(purchase)
        assert [name for name, _ in trace.tokens] == ["purchase_city_asset"]
        _assert_confirmation(trace.calls[start:], trace, "purchase_city_asset", {
            "city_id": 1, "asset_kind": "PLOT", "yield_type": "GOLD", "target_x": 12, "target_y": 16,
        })
        _assert_written(bought, purchase, "城市购买已完成", auto_consumed=True)
        assert bought.derived_pending_prompts == []
        assert bought.delta_observation == {
            "gold_before": 265, "gold_after": 200, "cost_paid": 65, "new_owner_id": owner,
        }
        synced = await game.sync_turn_context(_GAME_ID)
        assert (synced.turn_number, synced.turn_seq) == (before.turn_number, before.turn_seq)
        cache = game._state.require_cache()
        assert cache.intel.economy.gold == 200
        assert cache.tiles[coords].owner_id == owner

    output = capfd.readouterr()
    blob = "\n".join((
        str(moved), moved.model_dump_json(), str(bought), bought.model_dump_json(),
        caplog.text, output.out, output.err,
    ))
    leaked = _TOKEN_PATTERN.search(blob) is not None or any(token in blob for _, token in trace.tokens)
    assert not leaked, "回执、日志或诊断输出泄漏真实确认令牌"


async def test_layer2_t2_write_tail_blocked_clear(mode, tmp_path, monkeypatch, stdio_processes):
    """同一基线先阻塞再重扫，显式清掉可动单位后只提交一次新结束回合。"""
    async with _live(mode, tmp_path, monkeypatch, stdio_processes, variant="blocker") as (bundle, before, trace):
        game = bundle.game_port
        blocked = await game.end_turn_and_wait_sync(before.turn_seq, auto_skip_ready_units=False)
        assert blocked.status is TailStatus.BLOCKED_NOT_ENDED
        assert blocked.remaining_blockers
        assert trace.tail_names() == [_END, _END]
        _assert_confirmation([call for call in trace.calls if call.name == _END], trace, _END, {
            "auto_skip_ready_units": False,
        })

        start = len(trace.calls)
        repeated = await game.end_turn_and_wait_sync(before.turn_seq, auto_skip_ready_units=False)
        assert repeated.status is TailStatus.BLOCKED_NOT_ENDED
        blocker, = repeated.remaining_blockers
        assert blocker.blocker_type == "ENDTURN_BLOCKING_UNITS"
        assert not trace.tail_names(start)
        assert "get_bridge_status" in [call.name for call in trace.calls[start:]]

        # 已确认的回合写会使视野失效，重新同步同一回合以发布清障所需的短码。
        current = await game.sync_turn_context(_GAME_ID)
        assert (current.turn_number, current.turn_seq) == (before.turn_number, before.turn_seq)
        unit = bundle.shortcode_port.resolve_entity(101, "UNIT")
        assert unit is not None
        assert blocker.entity_ref in (101, unit.short_code)
        skip = AtomicGameCommandDTO(
            command_id="t2-write-clear", category=Category.UNIT_STEP,
            mcp_tool_name="execute_unit_step", actor_ref=unit.short_code,
            target_x=2, target_y=2, params={"action_type": "SKIP_TURN"},
        )
        start = len(trace.calls)
        cleared = await game.execute_command(skip)
        _assert_written(cleared, skip, "单位行动已执行")
        assert trace.calls[start:] == [_Call("execute_unit_step", {
            "unit_id": 101, "action_type": "SKIP_TURN",
            "target_x": 2, "target_y": 2, "allow_declare_war": False,
        })]
        assert cleared.delta_observation["unit_after"]["moves_left"] == 0
        assert await game.scan_turn_blockers() == []
        assert trace.tail_names() == [_END, _END]

        start = len(trace.calls)
        ready = await game.end_turn_and_wait_sync(before.turn_seq, auto_skip_ready_units=False)
        assert trace.tail_names(start) == [_END, _END, _WAIT]
        assert [name for name, _ in trace.tokens] == [_END, _END]
        _assert_confirmation([call for call in trace.calls[start:] if call.name == _END], trace, _END, {
            "auto_skip_ready_units": False,
        }, index=1)
        _assert_waits(trace, before.turn_seq, 1)
        await _assert_advanced(game, ready, before)


async def test_layer2_t2_write_tail_guard(mode, tmp_path, monkeypatch, stdio_processes):
    """覆盖真实只读前拒、本地零下行、外交补读应答与旧基线去重。"""
    async with _live(
        mode, tmp_path / "readonly", monkeypatch, stdio_processes, read_only=True,
    ) as (bundle, before, trace):
        game = bundle.game_port
        start = len(trace.calls)
        denied = await game.execute_command(_MOVE)
        _assert_rejected(denied, _MOVE, "READ_ONLY_MODE")
        assert "只读" in denied.error_message
        assert trace.calls[start:] == [_Call("execute_unit_step", _MOVE_ARGS)]
        assert trace.tokens == []

        invalid = (
            ({"category": Category.CITY_PRODUCTION}, "INVALID_PARAMS"),
            ({"mcp_tool_name": "t2_unknown_write"}, "UNKNOWN_TOOL"),
            ({"params": _MOVE.params | {"confirm_token": "t2-external-token"}}, "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN"),
        )
        for index, (update, code) in enumerate(invalid):
            command = _MOVE.model_copy(update=update | {"command_id": f"t2-write-invalid-{index}"})
            start = len(trace.calls)
            _assert_rejected(await game.execute_command(command), command, code)
            assert trace.calls[start:] == []
        after = await game.sync_turn_context(_GAME_ID)
        assert (after.turn_number, after.turn_seq) == (before.turn_number, before.turn_seq)

    async with _live(
        mode, tmp_path / "diplomacy", monkeypatch, stdio_processes, variant="diplo",
    ) as (bundle, before, trace):
        game = bundle.game_port
        start = len(trace.calls)
        interrupted = await game.end_turn_and_wait_sync(before.turn_seq)
        assert interrupted.status is TailStatus.DIPLO_PROMPT_INTERRUPTED
        assert trace.tail_names(start) == [_END, _END, _WAIT, _DIPLO]
        prompt = interrupted.diplo_prompt
        assert prompt is not None and prompt.prompt_id
        assert prompt.available_responses == ["LEAVE"]
        assert "罗马使节请求会面。" in prompt.model_dump_json()

        command = AtomicGameCommandDTO(
            command_id="t2-write-diplo-leave", category=Category.DIPLO_PROMPT_RESPONSE,
            mcp_tool_name=_RESPOND, params={"response_action": "LEAVE"},
        )
        start = len(trace.calls)
        receipt = await game.execute_command(command)
        _assert_written(receipt, command, "外交弹窗已回应")
        assert trace.calls[start:] == [_Call(_RESPOND, {"response_action": "LEAVE"})]

        start = len(trace.calls)
        ready = await game.end_turn_and_wait_sync(before.turn_seq)
        assert trace.tail_names(start) == [_WAIT]
        start = len(trace.calls)
        assert await game.end_turn_and_wait_sync(before.turn_seq) == ready
        assert trace.calls[start:] == []
        await _assert_advanced(game, ready, before)

        start = len(trace.calls)
        with pytest.raises(GameAdapterFaultError) as error:
            await game.end_turn_and_wait_sync(before.turn_seq)
        assert error.value.code == "TAIL_BASELINE_MISMATCH"
        assert not trace.tail_names(start)
        assert [name for name, _ in trace.tokens] == [_END]
        _assert_confirmation([call for call in trace.calls if call.name == _END], trace, _END, {
            "auto_skip_ready_units": True,
        })
        _assert_waits(trace, before.turn_seq, 2)

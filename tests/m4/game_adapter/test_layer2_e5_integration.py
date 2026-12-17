"""E5-4 真实 stdio MOCK 集成实证。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import logging
from pathlib import Path
import sys
from typing import Any

import pytest

from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StdioTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.layer2_tail_sync import TailSyncOperations
from civ5_agent_console.orchestrator.game_adapter.layer2_write_confirm import WriteConfirmationKernel
from civ5_agent_console.orchestrator.game_adapter.layer2_write_exec import CommandExecutionOperations
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionStateEnum
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.bridge import NextTurnSyncResultDTO, SnapshotV2Document
from civ5_agent_console.schemas.game_state import (
    PolicyOptionsDTO,
    ResearchOptionsDTO,
    TurnOverviewDTO,
    UnitSummaryDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum,
    AtomicGameCommandDTO,
    TailSyncOutcomeDTO,
    TailSyncStatusEnum,
    TurnSyncContextDTO,
)

from ._layer2_process_guard import ProcessIdentity, capture_process_tree_identities
from .test_layer0_integration import PYTHON_ENV, ROOT, stdio_processes
from .test_layer1_perception_unit import DiskStore
from .test_layer2_e3_integration import (
    _assert_no_token_leak,
    _close_and_verify_processes,
    _record_process_pids,
)

_GAME_ID = "e5-4-stdio-mock"
_TURN = 45
_UNIT_ID = 101
_PROMPT_MESSAGE = "罗马使节请求会面。"
_LEAVE = AtomicGameCommandDTO(
    command_id="e5-4-upstream-leave",
    category=AtomicCommandCategoryEnum.DIPLO_PROMPT_RESPONSE,
    mcp_tool_name="respond_to_diplo_prompt",
    params={"response_action": "LEAVE"},
)


def _write_snapshot(tmp_path: Path, *, diplo: bool) -> Path:
    """仅保留一名可动单位，消除生产、研究、政策与战斗对回合推进的干扰。"""
    extensions: dict[str, Any] = {}
    if diplo:
        extensions["diplomacy"] = {
            "in_leader_view": True,
            "major_civs": {},
            "city_states": {},
            "pending_prompt": {
                "from_player": 1,
                "from_name": "罗马",
                "civ_type": "CIVILIZATION_ROME",
                "diplo_ui_state_name": "LEADER_MESSAGE",
                "message": _PROMPT_MESSAGE,
                "received_turn": _TURN,
                "available_responses": [{"action": "LEAVE", "description": "退出会面"}],
            },
        }
    document = SnapshotV2Document(
        scenario_id=_GAME_ID,
        initial_overview=TurnOverviewDTO(
            turn_number=_TURN,
            player_civ="CIVILIZATION_CHINA",
            our_units=[
                UnitSummaryDTO(
                    unit_id=_UNIT_ID, name="勇士", unit_type="UNIT_WARRIOR",
                    x=2, y=2, hp=100, moves_left=2, max_moves=2, can_act=True,
                )
            ],
        ),
        map_tiles=[
            {"x": x, "y": y, "terrain": "TERRAIN_GRASS"}
            for y in range(5) for x in range(5)
        ],
        research_options=ResearchOptionsDTO(science_disabled=True),
        policy_options=PolicyOptionsDTO(policies_disabled=True),
        v2_extensions=extensions,
    )
    path = tmp_path / "snapshot.json"
    path.write_text(document.model_dump_json(), encoding="utf-8")
    return path


_FAULT_WRAPPER = r'''"""透传真实 MCP 标准流，在客户端二发确认请求到达管道时强杀内层。"""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread


def _save(path, payload):
    """原子发布脱敏证据，避免关闭管道时测试读取半个文件。"""
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(payload), encoding="utf-8")
    pending.replace(path)


def _forward_stdout(child):
    """将服务端 stdout 字节原样送回客户端，保持 JSON-RPC 行协议。"""
    for line in child.stdout:
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()


def main():
    """首次请求正常转发，二发只在命中 JSON-RPC 确认条件时触发断连。"""
    pid_path, evidence_path = map(Path, sys.argv[1:3])
    child = subprocess.Popen(sys.argv[3:], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        _save(pid_path, {"wrapper_pid": os.getpid(), "child_pid": child.pid})
        pump = Thread(target=_forward_stdout, args=(child,), daemon=True)
        pump.start()
        for line in sys.stdin.buffer:
            request = json.loads(line)
            params = request.get("params", {})
            token = params.get("arguments", {}).get("confirm_token")
            if (
                request.get("jsonrpc") == "2.0"
                and request.get("method") == "tools/call"
                and type(request.get("id")) in (int, str)
                and params.get("name") == "end_turn"
                and isinstance(token, str) and token
            ):
                alive = child.poll() is None
                child.kill()
                rc = child.wait(timeout=5)
                _save(evidence_path, {
                    "wrapper_pid": os.getpid(),
                    "child_pid": child.pid,
                    "jsonrpc": request["jsonrpc"],
                    "method": request["method"],
                    "request_id": request["id"],
                    "tool_name": params["name"],
                    "confirm_token_sha256": sha256(token.encode()).hexdigest(),
                    "child_alive_before_kill": alive,
                    "child_returncode": rc,
                })
                os._exit(137)
            child.stdin.write(line)
            child.stdin.flush()
    finally:
        child.stdin.close()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


if __name__ == "__main__":
    main()
'''


@dataclass
class _ToolCall:
    """保存真实会话调用，确认凭据位置仅记录 SHA-256。"""

    name: str
    arguments: dict[str, Any]
    confirmation_sent: bool


@dataclass
class _LiveTail:
    """捆绑本次测试的真实 stdio 会话和共用确认内核的 E4/E5 入口。"""

    state: AdapterState
    kernel: WriteConfirmationKernel
    tail: TailSyncOperations
    commands: CommandExecutionOperations
    calls: list[_ToolCall] = field(default_factory=list)
    end_tokens: list[str] = field(default_factory=list, repr=False)
    identities: set[ProcessIdentity] = field(default_factory=set)

    async def synchronize(self) -> TurnSyncContextDTO:
        """用固定局标识获取服务进程的真实回合和索引。"""
        return await asyncio.wait_for(self.state.synchronize(game_id_override=_GAME_ID), 30)

    async def finish(
        self, after_turn_seq: int | None = None, *, auto_skip_ready_units: bool = True,
    ) -> TailSyncOutcomeDTO:
        """按指定基线走正式 E5 入口，为异常等待设置测试时限。"""
        return await asyncio.wait_for(
            self.tail.end_turn_and_wait_sync(
                after_turn_seq=after_turn_seq, auto_skip_ready_units=auto_skip_ready_units,
            ),
            20,
        )

    def calls_for(self, name: str) -> list[_ToolCall]:
        """提取同一工具的有序下行，供重入前后比较。"""
        return [call for call in self.calls if call.name == name]


@asynccontextmanager
async def _live_tail(
    tmp_path: Path, processes: list[Any], monkeypatch: pytest.MonkeyPatch, *,
    diplo: bool = False, read_only: bool = False, kill_on_confirm: bool = False,
) -> AsyncIterator[tuple[_LiveTail, TurnSyncContextDTO]]:
    """在真实 stdio 上采集脱敏轨迹，退出时复用 E3 的进程树回收校验。"""
    snapshot = _write_snapshot(tmp_path, diplo=diplo)
    stdio = StdioTransportConfig.for_civ5_mcp(
        mock_snapshot_path=snapshot, snapshots_dir=tmp_path, read_only=read_only, cwd=ROOT,
        # 直接使用基础解释器，让 Windows 上包装器记录的 PID 属于真正的服务进程。
        python_executable=sys._base_executable,
        env={**PYTHON_ENV, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    pid_path = tmp_path / "pids.json"
    if kill_on_confirm:
        wrapper = tmp_path / "kill_on_confirm.py"
        wrapper.write_text(_FAULT_WRAPPER, encoding="utf-8")
        stdio = replace(stdio, args=(
            str(wrapper), str(pid_path), str(tmp_path / "evidence.json"),
            stdio.command, *stdio.args,
        ))
    state = AdapterState(config=GameAdapterTransportConfig(stdio=stdio), asset_store=DiskStore(tmp_path))
    kernel = WriteConfirmationKernel(state)
    live = _LiveTail(state, kernel, TailSyncOperations(state, kernel), CommandExecutionOperations(state, kernel))
    original_call = state._session.call_tool

    async def record_call(name, arguments, **options):
        """原样透传调用，保留参数副本及首发令牌供零泄漏核验。"""
        captured = deepcopy(arguments)
        if "confirm_token" in captured:
            captured["confirm_token"] = sha256(captured["confirm_token"].encode()).hexdigest()
        live.calls.append(_ToolCall(name, captured, options.get("confirmation_sent", False)))
        reply = await original_call(name, arguments, **options)
        if name == "end_turn" and reply.kind is McpOutcomeKind.CONFIRM_REQUIRED:
            assert reply.confirm_required is not None
            live.end_tokens.append(reply.confirm_required.confirm_token)
        return reply

    try:
        monkeypatch.setattr(state._session, "call_tool", record_call)
        before = await live.synchronize()
        _record_process_pids(processes, live.identities)
        assert len(processes) == 1
        assert processes[0].returncode is None
        assert state._session.state is McpSessionStateEnum.READY
        assert before.game_id == _GAME_ID
        assert before.turn_number == _TURN
        yield live, before
    finally:
        await _close_and_verify_processes(state, processes, live.identities)
        if kill_on_confirm and pid_path.exists():
            # 只用包装器记录核对采样覆盖范围，避免按旧 PID 重新绑定进程身份。
            recorded_pids = json.loads(pid_path.read_text(encoding="utf-8")).values()
            assert set(recorded_pids) <= {item.pid for item in live.identities}


def _assert_end_turn_confirmation(live: _LiveTail, *, auto_skip: bool) -> str:
    """核对首发索令和唯一一次二发，确认二发仅附加同一令牌。"""
    first, second = live.calls_for("end_turn")
    assert first.arguments == {"auto_skip_ready_units": auto_skip}
    assert first.confirmation_sent is False
    assert second.confirmation_sent is True
    assert len(live.end_tokens) == 1
    token = live.end_tokens[0]
    assert second.arguments == {**first.arguments, "confirm_token": sha256(token.encode()).hexdigest()}
    return token


def _assert_advanced(result: TailSyncOutcomeDTO, before: TurnSyncContextDTO) -> None:
    """核对真 MOCK 回合号和单调序号均恰好推进一次。"""
    assert result.status is TailSyncStatusEnum.NEXT_TURN_READY
    assert result.new_turn_number == before.turn_number + 1
    assert before.turn_seq is not None
    assert result.new_turn_seq == before.turn_seq + 1


@pytest.mark.asyncio
async def test_layer2_e5_integration_ready(tmp_path, stdio_processes, monkeypatch, caplog):
    """核对真实确认、一次等待、令牌脱敏、旧索引失效与次回合重新同步。"""
    caplog.set_level(logging.DEBUG)
    async with _live_tail(tmp_path, stdio_processes, monkeypatch) as (live, before):
        old_unit = live.state.resolve_entity("U1", "UNIT")
        assert old_unit is not None
        start = len(live.calls)

        result = await live.finish(after_turn_seq=None, auto_skip_ready_units=True)

        _assert_advanced(result, before)
        token = _assert_end_turn_confirmation(live, auto_skip=True)
        tail_names = {"end_turn", "wait_for_next_turn"}
        assert [call.name for call in live.calls[start:] if call.name in tail_names] == [
            "end_turn", "end_turn", "wait_for_next_turn",
        ]
        wait, = live.calls_for("wait_for_next_turn")
        assert wait.arguments["after_turn_seq"] == before.turn_seq
        assert wait.confirmation_sent is True
        assert live.state.resolve_entity("U1", "UNIT") is None
        with pytest.raises(ValueError, match="先同步"):
            live.state.require_turn()

        after = await live.synchronize()
        assert (after.turn_number, after.turn_seq) == (result.new_turn_number, result.new_turn_seq)
        assert live.state.resolve_entity("U1", "UNIT") is not None
        assert live.state.require_cache().overview.turn_number == after.turn_number

    _assert_no_token_leak("\n".join((caplog.text, result.model_dump_json(), repr(result))), token)


@pytest.mark.asyncio
async def test_layer2_e5_integration_blocked(tmp_path, stdio_processes, monkeypatch):
    """保留可动单位作为确定性阻塞，确认重复重扫时既不重发结束回合也不等待。"""
    async with _live_tail(tmp_path, stdio_processes, monkeypatch) as (live, before):
        unit, = live.state.require_cache().overview.our_units
        assert unit.unit_id == _UNIT_ID and unit.hp > 0 and unit.can_act and unit.moves_left > 0
        result = await live.finish(auto_skip_ready_units=False)

        assert result.status is TailSyncStatusEnum.BLOCKED_NOT_ENDED
        assert result.remaining_blockers
        _assert_end_turn_confirmation(live, auto_skip=False)
        assert not live.calls_for("wait_for_next_turn")

        start = len(live.calls)
        repeated = await live.finish(after_turn_seq=before.turn_seq, auto_skip_ready_units=False)
        assert repeated.status is TailSyncStatusEnum.BLOCKED_NOT_ENDED
        assert repeated.remaining_blockers
        names = [call.name for call in live.calls[start:]]
        assert {"get_bridge_status", "get_pending_city_capture"} <= set(names)
        assert not ({"end_turn", "wait_for_next_turn"} & set(names))
        after = await live.synchronize()
        assert (after.turn_number, after.turn_seq) == (before.turn_number, before.turn_seq)


@pytest.mark.asyncio
async def test_layer2_e5_integration_diplo_then_upstream_leave(tmp_path, stdio_processes, monkeypatch):
    """外交中断时只补读，等待上游 E4 显式应答后沿原序号续等。"""
    async with _live_tail(tmp_path, stdio_processes, monkeypatch, diplo=True) as (live, before):
        relevant = {"end_turn", "wait_for_next_turn", "get_pending_diplo_prompt", "respond_to_diplo_prompt"}
        start = len(live.calls)
        interrupted = await live.finish()
        assert interrupted.status is TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED
        assert interrupted.diplo_prompt is not None
        assert interrupted.diplo_prompt.available_responses == ["LEAVE"]
        assert _PROMPT_MESSAGE in interrupted.diplo_prompt.model_dump_json()
        assert [call.name for call in live.calls[start:] if call.name in relevant] == [
            "end_turn", "end_turn", "wait_for_next_turn", "get_pending_diplo_prompt",
        ]

        start = len(live.calls)
        repeated = await live.finish(after_turn_seq=before.turn_seq)
        assert repeated.status is TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED
        assert repeated.diplo_prompt is not None
        assert repeated.diplo_prompt.prompt_id == interrupted.diplo_prompt.prompt_id
        assert [call.name for call in live.calls[start:] if call.name in relevant] == [
            "wait_for_next_turn", "get_pending_diplo_prompt",
        ]
        assert not live.calls_for("respond_to_diplo_prompt")

        receipt = await asyncio.wait_for(live.commands.execute_command(_LEAVE), 20)
        assert receipt.command_id == _LEAVE.command_id
        assert receipt.ok is True, receipt.error_code
        assert receipt.side_effect_committed is True
        response_calls = live.calls_for("respond_to_diplo_prompt")
        assert response_calls and response_calls[0].arguments == {"response_action": "LEAVE"}

        start = len(live.calls)
        ready = await live.finish(after_turn_seq=before.turn_seq)
        _assert_advanced(ready, before)
        assert [call.name for call in live.calls[start:] if call.name in relevant] == ["wait_for_next_turn"]
        assert [call.arguments["after_turn_seq"] for call in live.calls_for("wait_for_next_turn")] == [
            before.turn_seq, before.turn_seq, before.turn_seq,
        ]
        _assert_end_turn_confirmation(live, auto_skip=True)


@pytest.mark.asyncio
async def test_layer2_e5_integration_readonly(tmp_path, stdio_processes, monkeypatch):
    """真实只读守卫以前拒故障阻断写入，保留当前回合且不发等待请求。"""
    async with _live_tail(tmp_path, stdio_processes, monkeypatch, read_only=True) as (live, before):
        with pytest.raises(GameAdapterFaultError) as caught:
            await live.finish()

        fault = caught.value
        assert fault.code == "READ_ONLY_MODE"
        assert fault.fault.tool_name == "end_turn"
        assert fault.confirmation_sent is False
        first, = live.calls_for("end_turn")
        assert first == _ToolCall("end_turn", {"auto_skip_ready_units": True}, False)
        assert not live.end_tokens
        assert not live.calls_for("wait_for_next_turn")
        assert not live.kernel.is_isolated
        after = await live.synchronize()
        assert (after.turn_number, after.turn_seq) == (before.turn_number, before.turn_seq)


@pytest.mark.asyncio
async def test_layer2_e5_integration_disconnect_after_confirmation(
    tmp_path, stdio_processes, monkeypatch, caplog,
):
    """在真实二发请求进管道时强杀内层，核对故障、未决写和 E4/E5 零新增下行。"""
    caplog.set_level(logging.DEBUG)
    async with _live_tail(tmp_path, stdio_processes, monkeypatch, kill_on_confirm=True) as (live, _):
        pids = json.loads((tmp_path / "pids.json").read_text(encoding="utf-8"))
        wrapper, = stdio_processes
        assert pids["wrapper_pid"] == wrapper.pid
        assert pids["child_pid"] != wrapper.pid
        tree = capture_process_tree_identities(wrapper)
        live.identities.update(tree)
        assert pids["child_pid"] in {item.pid for item in tree}
        evidence_path = tmp_path / "evidence.json"
        assert not evidence_path.exists()

        with pytest.raises(GameAdapterFaultError) as caught:
            await live.finish()

        token = _assert_end_turn_confirmation(live, auto_skip=True)
        assert not live.calls_for("wait_for_next_turn")
        evidence_text = evidence_path.read_text(encoding="utf-8")
        evidence = json.loads(evidence_text)
        assert {key: evidence[key] for key in pids} == pids
        assert evidence["jsonrpc"] == "2.0"
        assert evidence["method"] == "tools/call"
        request_id = evidence["request_id"]
        assert type(request_id) is int or (type(request_id) is str and request_id)
        assert evidence["tool_name"] == "end_turn"
        assert evidence["confirm_token_sha256"] == sha256(token.encode()).hexdigest()
        assert evidence["child_alive_before_kill"] is True
        assert type(evidence["child_returncode"]) is int and evidence["child_returncode"] != 0
        assert await asyncio.wait_for(wrapper.wait(), 10) != 0

        fault = caught.value
        assert fault.confirmation_sent is True
        assert fault.fault.tool_name == "end_turn"
        assert fault.fault.details.get("phase") == "CONFIRM_CALL"
        assert fault.retryable is False
        assert live.state._session.state is McpSessionStateEnum.FAULTED
        assert live.kernel.is_isolated
        unresolved, = live.kernel.unresolved_writes
        assert unresolved.tool_name == "end_turn"
        assert unresolved.confirmation_sent is True
        assert unresolved.phase == "CONFIRM_CALL"
        assert unresolved.reason_code == fault.code

        start = len(live.calls)
        with pytest.raises(GameAdapterFaultError) as gate:
            live.kernel.assert_not_isolated(tool_name="respond_to_diplo_prompt")
        assert gate.value.code == "UNRESOLVED_WRITE_ISOLATED"
        assert gate.value.confirmation_sent is True
        # 真实断连先触发共享状态的健康门卫，两个正式入口均应零下行。
        with pytest.raises(GameAdapterFaultError) as e5:
            await live.finish()
        with pytest.raises(GameAdapterFaultError) as e4:
            await asyncio.wait_for(live.commands.execute_command(_LEAVE), 10)
        assert e5.value.code == e4.value.code == "ADAPTER_UNAVAILABLE"
        assert len(live.calls) == start

    _assert_no_token_leak("\n".join((
        evidence_text, caplog.text, str(fault), repr(fault), fault.fault.model_dump_json(), repr(unresolved),
    )), token)


@pytest.mark.asyncio
async def test_layer2_e5_integration_same_sequence_heartbeat(tmp_path, stdio_processes, monkeypatch):
    """独立核对真 MOCK 的同序号载荷，遵循冻结专项 AC-07。

    真 MOCK 成功 end_turn 会即时推进。完整 E5 WAIT_HEARTBEAT_TIMEOUT 耗尽路径
    由 E5-3 离线可控单调时钟证明，本用例只验证真实业务载荷。
    """
    async with _live_tail(tmp_path, stdio_processes, monkeypatch) as (live, before):
        assert before.turn_seq is not None
        async with live.state.operation():
            reply = await live.state.call_tool(
                "wait_for_next_turn",
                {"after_turn_seq": before.turn_seq, "interrupt_on_diplo_prompt": True, "timeout_sec": 1.0},
                expected_model=NextTurnSyncResultDTO,
                timeout_sec=10.0,
            )

        assert reply.kind is McpOutcomeKind.OK
        model = reply.model
        assert isinstance(model, NextTurnSyncResultDTO)
        assert model.runtime_mode == "MOCK"
        assert model.turn_seq == before.turn_seq
        assert model.synced is False
        assert model.interrupted_by_diplo_prompt is False
        assert model.pending_diplo_prompt is None
        assert model.overview is not None
        assert model.overview.turn_number == before.turn_number
        assert reply.raw_payload["synced"] is False
        assert reply.raw_payload["interrupted_by_diplo_prompt"] is False
        assert not live.calls_for("end_turn")
        wait, = live.calls_for("wait_for_next_turn")
        assert wait.arguments["after_turn_seq"] == before.turn_seq

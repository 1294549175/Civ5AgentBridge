"""通过真实 stdio MOCK 验证 E4 原子写入、确认结算与本地前检。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from shutil import copyfile
from typing import Any

import pytest

from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.layer2_write_confirm import WriteConfirmationKernel
from civ5_agent_console.orchestrator.game_adapter.layer2_write_exec import CommandExecutionOperations
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind
from civ5_agent_console.orchestrator.game_adapter.short_codes import parse_entity_raw_id
from civ5_agent_console.schemas.orchestrator import (
    AtomicCommandCategoryEnum as Category,
    AtomicGameCommandDTO,
    CommandExecReceiptDTO,
)

from .test_layer0_integration import MOCK, stdio_processes
from .test_layer1_perception_unit import DiskStore
from .test_layer2_e3_integration import (
    _TOKEN_PATTERN,
    _close_and_verify_processes,
    _load_beijing_purchasable_plot,
    _record_process_pids,
    _stdio_config,
)

_GAME_ID = "e4-turn45-mock"
_INITIAL_GOLD = 265
_MOVE_TARGET = (15, 18)
_PLOT = (12, 16)
_STEP = AtomicGameCommandDTO(
    command_id="e4-move",
    category=Category.UNIT_STEP,
    mcp_tool_name="execute_unit_step",
    actor_ref="U1",
    target_x=_MOVE_TARGET[0],
    target_y=_MOVE_TARGET[1],
    params={"action_type": "MOVE_STEP"},
)
_STEP_ARGS = {
    "unit_id": 101, "action_type": "MOVE_STEP", "target_x": 15, "target_y": 18,
    "allow_declare_war": False,
}


@dataclass
class _LiveAdapter:
    """聚合真实状态、命令入口与测试采样，便于按请求边界核对调用。"""

    state: AdapterState
    kernel: WriteConfirmationKernel
    operations: CommandExecutionOperations
    calls: list[tuple[str, dict[str, Any], bool]] = field(default_factory=list)
    issued_tokens: list[str] = field(default_factory=list, repr=False)

    async def execute(self, command: AtomicGameCommandDTO) -> CommandExecReceiptDTO:
        """在有限时间内走正式命令入口，并将回执绑定到本次命令。"""
        receipt = await asyncio.wait_for(self.operations.execute_command(command), 30)
        assert receipt.command_id == command.command_id
        return receipt


@pytest.fixture
async def live_adapter(tmp_path, stdio_processes, monkeypatch, request):
    """以快照副本启动真实 stdio 服务，并沿用 E3 的进程树回收断言。"""
    snapshot = tmp_path / MOCK.name
    copyfile(MOCK, snapshot)
    read_only = getattr(request, "param", False)
    config = _stdio_config(snapshot, tmp_path, read_only=read_only)
    state = AdapterState(config=config, asset_store=DiskStore(tmp_path))
    kernel = WriteConfirmationKernel(state)
    live = _LiveAdapter(state, kernel, CommandExecutionOperations(state, kernel))
    original_call = state._session.call_tool
    seen_pids: set[int] = set()

    async def record_call(name, arguments, **options):
        """记录实际会话下行并原样转发，令牌只以摘要形式出现在参数断言中。"""
        captured = arguments.copy()
        if "confirm_token" in captured:
            captured["confirm_token"] = hashlib.sha256(captured["confirm_token"].encode()).hexdigest()
        live.calls.append((name, captured, options.get("confirmation_sent", False)))
        reply = await original_call(name, arguments, **options)
        if reply.kind is McpOutcomeKind.CONFIRM_REQUIRED:
            assert reply.confirm_required is not None
            live.issued_tokens.append(reply.confirm_required.confirm_token)
        return reply

    try:
        monkeypatch.setattr(state._session, "call_tool", record_call)
        # MOCK 状态没有活动局标识，首次同步和重同步均使用同一测试局标识。
        context = await asyncio.wait_for(state.synchronize(_GAME_ID), 30)
        _record_process_pids(stdio_processes, seen_pids)
        assert len(stdio_processes) == 1
        assert seen_pids
        assert context.turn_number == 45
        yield live
    finally:
        await _close_and_verify_processes(state, stdio_processes, seen_pids)


def _assert_committed(receipt: CommandExecReceiptDTO, *, confirmed: bool = False) -> None:
    """核对成功回执及确认阶段，普通写的回合序号交由重新同步提供。"""
    assert receipt.ok is True, receipt.error_code
    assert receipt.side_effect_committed is True
    assert receipt.confirm_token_auto_consumed is confirmed
    assert receipt.new_turn_seq is None


def _assert_rejected(receipt: CommandExecReceiptDTO, code: str) -> None:
    """核对拒绝回执仅携带错误信息，没有可当作已提交的观测。"""
    assert receipt.ok is False
    assert receipt.side_effect_committed is False
    assert receipt.confirm_token_auto_consumed is False
    assert receipt.error_code == code
    assert receipt.delta_observation == {}
    assert receipt.derived_pending_prompts == []
    assert receipt.new_turn_seq is None


def _gold(state: AdapterState) -> int:
    """从同步视野读取国库金币，避免把写回执当作独立游戏态证据。"""
    economy = state.require_cache().intel.economy
    assert economy is not None
    return economy.gold


def _assert_invalidated(state: AdapterState) -> None:
    """验证提交后无法访问旧视野或在旧索引中解析短码。"""
    with pytest.raises(ValueError, match="视野已失效"):
        state.require_cache()
    assert state.resolve_entity("U1", "UNIT") is None


@pytest.mark.asyncio
async def test_layer2_e4_integration_direct_move_and_city_production(live_adapter):
    """经 U1 和 C1 发出各一次真实写入，分别重新同步坐标与排产。"""
    live = live_adapter
    state = live.state
    overview = state.require_cache().overview
    unit = next(unit for unit in overview.our_units if unit.unit_id == 101)
    city = next(city for city in overview.our_cities if city.city_id == 1)
    assert (unit.x, unit.y) == (14, 18)
    assert city.current_production == "UNIT_COMPOSITE_BOWMAN"

    start = len(live.calls)
    _assert_committed(await live.execute(_STEP))
    assert live.calls[start:] == [("execute_unit_step", _STEP_ARGS, False)]
    _assert_invalidated(state)
    assert (await asyncio.wait_for(state.synchronize(_GAME_ID), 30)).turn_number == 45
    unit = next(unit for unit in state.require_cache().overview.our_units if unit.unit_id == 101)
    assert (unit.x, unit.y) == _MOVE_TARGET

    production = AtomicGameCommandDTO(
        command_id="e4-production",
        category=Category.CITY_PRODUCTION,
        mcp_tool_name="set_city_production",
        actor_ref="C1",
        params={"order_category": "UNIT", "item": "UNIT_ARCHER"},
    )
    start = len(live.calls)
    _assert_committed(await live.execute(production))
    assert live.calls[start:] == [(
        "set_city_production",
        {"city_id": 1, "order_category": "UNIT", "item": "UNIT_ARCHER", "clear_queue": True},
        False,
    )]
    _assert_invalidated(state)
    assert (await asyncio.wait_for(state.synchronize(_GAME_ID), 30)).turn_number == 45
    city = next(city for city in state.require_cache().overview.our_cities if city.city_id == 1)
    assert city.current_production == "UNIT_ARCHER"


@pytest.mark.asyncio
async def test_layer2_e4_integration_plot_purchase_auto_confirms(live_adapter, caplog, capfd):
    """对北京报价地块自动核销真实令牌，并核对重新同步的金币和归属。"""
    live = live_adapter
    state = live.state
    caplog.set_level(logging.DEBUG)
    assert _gold(state) == _INITIAL_GOLD
    city_id, plot = await _load_beijing_purchasable_plot(state)
    assert (city_id, plot.x, plot.y, plot.gold_cost) == (1, *_PLOT, 65)
    before = state.require_cache()
    owner = before.overview.active_player_id
    assert owner == 0
    assert _PLOT not in before.tiles or before.tiles[_PLOT].owner_id != owner

    start = len(live.calls)
    receipt = await live.execute(AtomicGameCommandDTO(
        command_id="e4-plot",
        category=Category.CITY_PURCHASE,
        mcp_tool_name="purchase_city_asset",
        actor_ref="C1",
        target_x=plot.x,
        target_y=plot.y,
        params={"asset_kind": "PLOT"},
    ))
    _assert_committed(receipt, confirmed=True)
    assert len(live.issued_tokens) == 1
    token = live.issued_tokens[0]
    valid_token = _TOKEN_PATTERN.fullmatch(token) is not None
    assert valid_token
    token_digest = hashlib.sha256(token.encode()).hexdigest()
    first_args = {"city_id": 1, "asset_kind": "PLOT", "yield_type": "GOLD", "target_x": 12, "target_y": 16}
    assert live.calls[start:] == [
        ("purchase_city_asset", first_args, False),
        ("purchase_city_asset", first_args | {"confirm_token": token_digest}, True),
    ]
    _assert_invalidated(state)
    assert (await asyncio.wait_for(state.synchronize(_GAME_ID), 30)).turn_number == 45
    assert _gold(state) == _INITIAL_GOLD - plot.gold_cost
    assert state.require_cache().tiles[_PLOT].owner_id == owner

    captured = capfd.readouterr()
    surfaces = (str(receipt), repr(receipt), receipt.model_dump_json(), caplog.text, captured.out, captured.err)
    leaked = any(token in surface or _TOKEN_PATTERN.search(surface) for surface in surfaces)
    assert not leaked, "回执、日志或进程诊断输出含未脱敏的确认令牌"


@pytest.mark.asyncio
async def test_layer2_e4_integration_upgrade_preserves_unit_short_code(live_adapter):
    """通过提交后钩子暂存升级证据，并核对同步后的兵种与同号唯一绑定。"""
    live = live_adapter
    state = live.state
    original = state.resolve_entity("U1", "UNIT")
    assert original is not None
    assert original.entity_id == "0:101:SCOUT"
    assert parse_entity_raw_id(original) == 101
    assert _gold(state) == _INITIAL_GOLD

    start = len(live.calls)
    receipt = await live.execute(AtomicGameCommandDTO(
        command_id="e4-upgrade",
        category=Category.UNIT_MISSION,
        mcp_tool_name="execute_unit_mission",
        actor_ref="U1",
        params={"mission_category": "UPGRADE"},
    ))
    _assert_committed(receipt)
    assert live.calls[start:] == [(
        "execute_unit_mission",
        {"unit_id": 101, "mission_category": "UPGRADE", "allow_declare_war": False},
        False,
    )]
    _assert_invalidated(state)
    # 同 ID 兵种变化也可能由感知层识别，单独检查提交后钩子已登记证据。
    binding = state.perception._pending
    assert binding is not None
    assert (binding.inherited_short_code, binding.old_key.raw_id, binding.new_key.raw_id) == ("U1", 101, 101)
    assert (binding.old_unit_type, binding.new_unit_type) == ("SCOUT", "ARCHER")

    assert (await asyncio.wait_for(state.synchronize(_GAME_ID), 30)).turn_number == 45
    unit = next(unit for unit in state.require_cache().overview.our_units if unit.unit_id == 101)
    assert unit.unit_type == "UNIT_ARCHER"
    assert _gold(state) == _INITIAL_GOLD - 60
    upgraded = state.resolve_entity("U1", "UNIT")
    assert upgraded is not None
    assert upgraded.entity_id == "0:101:SCOUT->ARCHER"
    assert parse_entity_raw_id(upgraded) == 101
    assert state.resolve_entity(101, "UNIT") == upgraded


@pytest.mark.asyncio
@pytest.mark.parametrize("live_adapter", [True], indirect=True, ids=["read-only"])
async def test_layer2_e4_integration_readonly_and_local_rejections(live_adapter):
    """核对服务端只读拒绝的一次下行，以及本地拒绝的零下行与缓存状态。"""
    live = live_adapter
    state = live.state
    before = state.require_cache()
    unit_before = state.resolve_entity("U1", "UNIT")
    assert unit_before is not None

    start = len(live.calls)
    _assert_rejected(await live.execute(_STEP), "READ_ONLY_MODE")
    assert live.calls[start:] == [("execute_unit_step", _STEP_ARGS, False)]
    assert live.kernel.is_isolated is False
    assert live.kernel.unresolved_writes == ()
    assert state.require_cache() == before
    assert state.resolve_entity("U1", "UNIT") == unit_before

    rejected_commands = (
        ("错类", _STEP.model_copy(update={"category": Category.CITY_PRODUCTION}), "INVALID_PARAMS"),
        ("未知工具", _STEP.model_copy(update={"mcp_tool_name": "unknown_e4_tool"}), "UNKNOWN_TOOL"),
        ("仅评估交易", AtomicGameCommandDTO(
            command_id="e4-evaluate-only",
            category=Category.DIPLOMACY_DEAL_AND_ACTION,
            mcp_tool_name="propose_or_execute_deal",
            params={"target_player_id": 2, "deal_spec": {}, "evaluate_only": True},
        ), "INVALID_PARAMS"),
        ("外带令牌", _STEP.model_copy(update={
            "params": _STEP.params | {"confirm_token": "e4-untrusted-token"},
        }), "EMBEDDED_CONFIRM_TOKEN_FORBIDDEN"),
    )
    for label, command, code in rejected_commands:
        start = len(live.calls)
        receipt = await live.execute(command)
        assert len(live.calls) == start, label
        _assert_rejected(receipt, code)

    assert state.require_cache() == before
    async with state.operation():
        state.invalidate()
    assert state.resolve_entity("U1", "UNIT") is None
    start = len(live.calls)
    _assert_rejected(await live.execute(_STEP), "INVALID_PARAMS")
    assert len(live.calls) == start
    assert live.kernel.is_isolated is False
    assert live.kernel.unresolved_writes == ()

    await asyncio.wait_for(state.synchronize(_GAME_ID), 30)
    assert state.require_cache().overview == before.overview

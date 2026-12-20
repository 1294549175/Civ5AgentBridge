"""将当前可见实体转换为 M2 参数，并在升级确认后核对继承证据。

依赖红线：
    禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
    civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
    裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
    禁止动态导入、直接写入标准输出及直接依赖 PIL。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.game_state import TurnOverviewDTO, UnitSummaryDTO
from civ5_agent_console.schemas.orchestrator import ShortCodeEntityKindEnum as Kind
from civ5_agent_console.schemas.orchestrator import ShortCodeEntryDTO
from civ5_agent_console.schemas.world_map import UnitMissionResultDTO

from .layer2_state import AdapterState, TurnIdentity, UpgradeRecord, checked_upgrade_reread
from .protocol import McpOutcomeKind, McpToolCallOutcome, build_adapter_fault_error
from .short_codes import EntityKey, EntityObservation, parse_entity_raw_id


def native_id(value: int) -> int:
    """核对无短码的非负原生 ID 槽，额外领域约束由各槽的 M2 模型校验。"""
    if type(value) is not int or value < 0:
        raise ValueError("原生编号必须是非负整数")
    return value


def resolve_target(
    state: AdapterState, ref: str | int, expected_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"],
    *, required_kind: Kind | None = None, owner_id: int | None = None,
) -> tuple[ShortCodeEntryDTO, int]:
    """先要求唯一可见，再约束精确类别与归属，避免过滤后错误消除同号歧义。"""
    entry = state.resolve_entity(ref, expected_kind)
    if (entry is None or (required_kind is not None and entry.entity_kind is not required_kind)
            or (owner_id is not None and entry.owner_player_id != native_id(owner_id))):
        raise ValueError("实体不可见、存在歧义或类型与归属不符")
    return entry, parse_entity_raw_id(entry)


def player_id(state: AdapterState, ref: str | int) -> int:
    """玩家域允许原生整数，字符串只能引用登记过的城邦。"""
    if type(ref) is int:
        return native_id(ref)
    return resolve_target(state, ref, "PLAYER", required_kind=Kind.CITY_STATE)[1]


@dataclass(frozen=True)
class UpgradeSource:
    """保存发令时的回合对象和单位事实，防止跨同步或回放使用旧回执。"""

    turn: TurnIdentity
    key: EntityKey
    short_code: str
    unit_type: str


def prepare_upgrade(state: AdapterState, ref: str | int) -> UpgradeSource:
    """发令前从当前观察取原兵种，不解析语义串或推断坐标。"""
    cache = state.require_cache()
    owner = cache.overview.active_player_id
    entry, raw = resolve_target(state, ref, "UNIT", required_kind=Kind.OUR_UNIT, owner_id=owner)
    key = EntityKey(Kind.OUR_UNIT, owner, raw)
    for obs in cache.observations:
        if obs.key == key and obs.unit_type and obs.hp and obs.hp > 0:
            turn = state.require_turn()
            state.perception.check_source(turn, obs)
            return UpgradeSource(turn, key, entry.short_code, obs.unit_type)
    raise ValueError("缺少存活的原单位证据")


def _checked_upgrade(reply: McpToolCallOutcome[UnitMissionResultDTO]) -> UnitMissionResultDTO:
    """从未转换的回执核验升级证据，防止布尔编号等被宽松转换后永久继承。"""
    if (not isinstance(reply, McpToolCallOutcome) or reply.kind is not McpOutcomeKind.OK
            or reply.tool_name != "execute_unit_mission" or not isinstance(reply.model, UnitMissionResultDTO)
            or not isinstance(reply.raw_payload, dict)):
        raise ValueError("缺少升级原始回执")
    raw = reply.raw_payload
    if raw.get("unit_after") is not None and not isinstance(raw["unit_after"], dict):
        raise ValueError("升级后单位不是原始对象")
    checked = UnitMissionResultDTO.model_validate(raw, strict=True)
    if checked != reply.model:
        raise ValueError("升级原始回执与模型不符")
    return checked


async def _reread_unit(
    state: AdapterState, source: UpgradeSource, result: UnitMissionResultDTO, *, confirmation_sent: bool,
) -> UnitSummaryDTO:
    """仅补读一次同回合概览，要求明确的目标编号，绝不按同格或名称关联。"""
    name = "get_turn_overview"
    reply = await state.call_tool(name, {}, expected_model=TurnOverviewDTO, confirmation_sent=confirmation_sent)
    target = result.upgraded_unit_id
    if target is None:
        target = result.unit_after.unit_id if result.unit_after else source.key.raw_id
    unit = checked_upgrade_reread(reply, source.turn, source.key, native_id(target))
    if result.unit_after is not None and result.unit_after.unit_type != unit.unit_type:
        raise ValueError("补读兵种与回执冲突")
    return unit


async def record_confirmed_upgrade(
    state: AdapterState, source: UpgradeSource, reply: McpToolCallOutcome[UnitMissionResultDTO],
    *, confirmation_sent: bool,
) -> None:
    """在原写操作锁内、下一次感知前，以确认回执为准核对升级继承。

    仅当缺少 unit_after 或 upgraded_unit_id 时，允许单次只读补读 get_turn_overview
    概览填空。发现冲突即抛故障，不得重放写操作。
    """
    if type(confirmation_sent) is not bool:
        raise TypeError("必须明确传入本次调用是否已发出二次确认")
    state.require_operation("execute_unit_mission", confirmation_sent=confirmation_sent)
    state.invalidate()
    try:
        result = _checked_upgrade(reply)
        if (source.turn is not state.require_turn() or result.mission_category != "UPGRADE"
                or result.executed is not True or result.applied is not True or result.timed_out is not False
                or result.unit_consumed is not False or result.error_reason
                or native_id(result.unit_id) != source.key.raw_id):
            raise ValueError("升级结果未证实")
        after = result.unit_after
        if after is not None:
            # 补读只能填空，不能用后来的存活观察推翻死亡或冲突回执。
            reported_key = EntityKey(Kind.OUR_UNIT, source.key.owner_player_id, native_id(after.unit_id))
            if (type(after.hp) is not int or after.hp <= 0
                    or EntityObservation(reported_key, unit_type=after.unit_type).unit_type == source.unit_type):
                raise ValueError("回执中的升级单位无效")
        if after is None or result.upgraded_unit_id is None:
            after = await _reread_unit(state, source, result, confirmation_sent=confirmation_sent)
        raw = native_id(after.unit_id)
        if (after.hp <= 0 or (result.upgraded_unit_id is not None and native_id(result.upgraded_unit_id) != raw)
                or (result.unit_after is not None and native_id(result.unit_after.unit_id) != raw)):
            raise ValueError("升级目标冲突")
        key = EntityKey(Kind.OUR_UNIT, source.key.owner_player_id, raw)
        observed = EntityObservation(key, unit_type=after.unit_type)
        if observed.unit_type == source.unit_type:
            raise ValueError("兵种未发生变化")
        state.perception.stage_upgrade(UpgradeRecord(
            source.turn.game_id, source.turn.turn_number, source.key, key,
            f"UNIT_{source.unit_type}", after.unit_type, source.short_code, confirmation_sent=confirmation_sent,
        ))
    except (ValueError, TypeError, AttributeError, GameAdapterFaultError):
        raise build_adapter_fault_error(
            code="UPGRADE_EVIDENCE_CONFLICT", message="升级证据不足或冲突，须对账，禁止重复提交",
            tool_name="execute_unit_mission", confirmation_sent=confirmation_sent, retryable=False,
        ) from None

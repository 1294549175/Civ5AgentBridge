"""从只读态势 DTO 构造紧凑摘要与当前我方单位存活快照。

模块只做内存整理，保留未知与实测值的区别，并避免输出未授权的迷雾信息。
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from typing import Any

from civ5_agent_console.orchestrator.ports import OrchestratorConfigError
from civ5_agent_console.orchestrator.game_adapter.short_codes import (
    StickyShortCodeResolver,
    parse_entity_raw_id,
)
from civ5_agent_console.schemas.diplomacy import CityStatesOverviewDTO
from civ5_agent_console.schemas.game_state import EmpireIntelDTO, TurnOverviewDTO
from civ5_agent_console.schemas.orchestrator import (
    ShortCodeEntityKindEnum,
    UnitSurvivalSnapshotDTO,
)
from civ5_agent_console.schemas.world_map import GameMetadataDTO, NotificationsDTO

__all__ = ["DigestLimits", "build_scalar_digest", "build_unit_survival_snapshot"]

_ECONOMY_KEYS = (
    "gold", "gold_per_turn", "science_per_turn", "culture_per_turn",
    "faith_per_turn", "faith_total", "happiness",
)
_YIELD_KEYS = frozenset(_ECONOMY_KEYS)


@dataclass(frozen=True, init=False)
class DigestLimits:
    """定义标量摘要的行数与字符预算，避免摘要挤占后续决策上下文。"""

    max_total_chars: int = 3500
    max_cities: int = 12
    max_units: int = 16
    max_city_states: int = 12
    max_notifications: int = 10
    max_item_text_chars: int = 120

    def __init__(
        self,
        max_total_chars: int = 3500,
        max_cities: int = 12,
        max_units: int = 16,
        max_city_states: int = 12,
        max_notifications: int = 10,
        max_item_text_chars: int = 120,
    ) -> None:
        """初始化不可变的摘要预算，并统一校验非负整数以保证截断行为确定。"""
        object.__setattr__(self, "max_total_chars", max_total_chars)
        object.__setattr__(self, "max_cities", max_cities)
        object.__setattr__(self, "max_units", max_units)
        object.__setattr__(self, "max_city_states", max_city_states)
        object.__setattr__(self, "max_notifications", max_notifications)
        object.__setattr__(self, "max_item_text_chars", max_item_text_chars)
        self.__post_init__()

    def __post_init__(self) -> None:
        """拒绝布尔值、负数及非整数上限，保证截断行为确定。"""
        for name in ("max_total_chars", "max_cities", "max_units", "max_city_states", "max_notifications", "max_item_text_chars"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise OrchestratorConfigError(f"{name} 必须为非负整数")


def _clean_text(value: Any, limit: int) -> str:
    """清洗外部文本中的控制符和表格分隔符，再按字符上限截断。"""
    text = str(value)
    text = "".join(" " if ch in "\r\n\t|\uff5c" or unicodedata.category(ch).startswith("C") else ch for ch in text)
    return " ".join(text.split())[:limit]


def _scalar(value: Any) -> str:
    """仅格式化有限数值，缺失或非法载荷统一显示为未知。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "未知"
    if isinstance(value, float) and not math.isfinite(value):
        return "未知"
    return str(value)


def _limited_section(title: str, entries: list[str], maximum: int, empty: str) -> list[str]:
    """按确定性顺序截断分组，并显式报告空集或省略数量。"""
    if not entries:
        return [f"{title}：{empty}"]
    shown = entries[:maximum]
    result = [f"{title}：", *shown]
    omitted = len(entries) - len(shown)
    if omitted:
        result.append(f"...（其余 {omitted} 项已省略）")
    return result


def build_scalar_digest(
    overview: TurnOverviewDTO,
    intel: EmpireIntelDTO,
    metadata: GameMetadataDTO,
    *,
    city_states: CityStatesOverviewDTO | None = None,
    notifications: NotificationsDTO | None = None,
    limits: DigestLimits | None = None,
) -> str:
    """按优先级生成脱敏且有界的局势摘要，供决策时快速读取关键事实。"""
    if not isinstance(overview, TurnOverviewDTO) or not isinstance(intel, EmpireIntelDTO) or not isinstance(metadata, GameMetadataDTO):
        raise TypeError("overview、intel、metadata 必须分别为对应 DTO")
    if city_states is not None and not isinstance(city_states, CityStatesOverviewDTO):
        raise TypeError("city_states 必须为 CityStatesOverviewDTO 或 None")
    if notifications is not None and not isinstance(notifications, NotificationsDTO):
        raise TypeError("notifications 必须为 NotificationsDTO 或 None")
    if limits is not None and not isinstance(limits, DigestLimits):
        raise OrchestratorConfigError("limits 必须为 DigestLimits 或 None")
    limits = limits or DigestLimits()
    if limits.max_total_chars == 0:
        return ""

    lines = [
        f"回合 {overview.turn_number}｜玩家 {overview.active_player_id}｜文明 {_clean_text(overview.player_civ, limits.max_item_text_chars)}",
        f"速度 {_clean_text(metadata.game_speed, limits.max_item_text_chars)}｜难度 {_clean_text(metadata.handicap, limits.max_item_text_chars)}｜时代 {_clean_text(metadata.current_era, limits.max_item_text_chars)}",
        f"地图 {metadata.map_width}×{metadata.map_height}" if metadata.map_width > 0 and metadata.map_height > 0 else "地图 未知",
        f"卷绕 X={metadata.is_wrap_x} Y={metadata.is_wrap_y}",
    ]
    status = overview.end_turn_status
    if status is not None:
        lines.append(f"回合结束：{'可结束' if status.can_end_turn_now else '受阻'}（{_clean_text(status.blocking_type_name, limits.max_item_text_chars)}）")

    economy = intel.economy
    for key in _ECONOMY_KEYS:
        if economy is not None and key in economy.model_fields_set:
            value = getattr(economy, key)
        elif key in overview.yields and key in _YIELD_KEYS:
            value = overview.yields[key]
        else:
            value = None
        lines.append(f"{key}：{_scalar(value)}")
    for key in ("strategic_resources", "luxury_resources"):
        if economy is None or key not in economy.model_fields_set:
            lines.append(f"{key}：未知")
            continue
        resources = getattr(economy, key)
        if not resources:
            lines.append(f"{key}：无")
            continue
        values = []
        for name in sorted(resources):
            if not isinstance(name, str):
                continue
            values.append(f"{_clean_text(name, limits.max_item_text_chars)}={_scalar(resources[name])}")
        lines.append(f"{key}：" + (", ".join(values) if values else "无"))

    # 先格式化安全展示字段，再以主键、全部展示字段及最终行决胜，避免重复主键受输入顺序影响。
    city_rows = []
    for c in overview.our_cities:
        name = _clean_text(c.name, limits.max_item_text_chars)
        production = _clean_text(c.current_production, limits.max_item_text_chars)
        line = f"城市 {c.city_id} {name} 人口{c.pop} 生产{production} ({c.x},{c.y})"
        city_rows.append((c.city_id, name, c.pop, production, c.x, c.y, line))
    city_lines = [row[-1] for row in sorted(city_rows)]
    lines.extend(_limited_section("我方城市", city_lines, limits.max_cities, "无（0）"))
    unit_rows = []
    for u in overview.our_units:
        unit_type = _clean_text(u.unit_type, limits.max_item_text_chars)
        line = f"单位 {u.unit_id} {unit_type} HP{u.hp}/{u.max_hp} ({u.x},{u.y}) 可行动{u.can_act}"
        unit_rows.append((u.unit_id, unit_type, u.hp, u.max_hp, u.x, u.y, u.can_act, line))
    unit_lines = [row[-1] for row in sorted(unit_rows)]
    lines.extend(_limited_section("我方单位", unit_lines, limits.max_units, "无（0）"))

    if city_states is None:
        lines.append("城邦：未获取（增强降级）")
    else:
        state_rows = []
        for cs in city_states.city_states:
            # 未遇盟友必须先脱敏，排序也只使用安全展示值，防止真名通过位置泄露。
            ally = "未遇文明" if cs.ally_is_unmet or (cs.ally_name or "").strip().upper() == "UNMET" else ("无盟友" if cs.ally_player_id < 0 else _clean_text(cs.ally_name or "盟友", limits.max_item_text_chars))
            name = _clean_text(cs.name, limits.max_item_text_chars)
            line = f"城邦 {cs.player_id} {name} 影响力{cs.influence} 盟友{ally}"
            state_rows.append((cs.player_id, name, cs.influence, ally, line))
        state_lines = [row[-1] for row in sorted(state_rows)]
        lines.extend(_limited_section("城邦", state_lines, limits.max_city_states, "无已遇城邦（0）"))
    if notifications is None:
        lines.append("通知：未获取（增强降级）")
    else:
        note_rows = []
        for n in notifications.notifications:
            type_name = _clean_text(n.type_name, limits.max_item_text_chars)
            summary = _clean_text(n.summary, limits.max_item_text_chars)
            message = _clean_text(n.message, limits.max_item_text_chars)
            line = f"通知 {type_name} {summary} {message}"
            note_rows.append((n.slot_index, n.notif_index, type_name, summary, message, line))
        note_lines = [row[-1] for row in sorted(note_rows)]
        lines.extend(_limited_section("通知", note_lines, limits.max_notifications, "无通知（0）"))
    lines.append(f"可见敌军数量 {len(overview.visible_enemies)}，已探索非己方城市数量 {len(overview.visible_enemy_cities)}")

    result = "\n".join(lines)
    if len(result) <= limits.max_total_chars:
        return result
    marker = "…（摘要已截断）"
    budget = limits.max_total_chars
    if budget < len(marker):
        return result[:budget]
    return result[: budget - len(marker)] + marker


def build_unit_survival_snapshot(
    overview: TurnOverviewDTO,
    resolver: StickyShortCodeResolver,
) -> list[UnitSurvivalSnapshotDTO]:
    """基于当前我方单位事实生成存活快照，绝不以注册表历史推断存活。"""
    if not isinstance(overview, TurnOverviewDTO):
        raise TypeError("overview 必须为 TurnOverviewDTO")
    if not isinstance(resolver, StickyShortCodeResolver):
        raise TypeError("resolver 必须为 StickyShortCodeResolver")
    unique: dict[int, Any] = {}
    for unit in overview.our_units:
        previous = unique.get(unit.unit_id)
        if previous is not None and previous != unit:
            raise ValueError(f"unit_id {unit.unit_id} 存在矛盾重复项")
        unique[unit.unit_id] = unit
    snapshots = []
    for unit_id in sorted(unique):
        unit = unique[unit_id]
        entry = resolver.resolve_entity(f"{overview.active_player_id}:{unit.unit_id}", expected_kind="UNIT")
        short_code = ""
        if (entry is not None and entry.entity_kind is ShortCodeEntityKindEnum.OUR_UNIT
                and entry.owner_player_id == overview.active_player_id):
            try:
                if parse_entity_raw_id(entry) == unit.unit_id:
                    short_code = entry.short_code
            except ValueError:
                short_code = ""
        snapshots.append(UnitSurvivalSnapshotDTO(
            unit_id=unit.unit_id, short_code=short_code, unit_type=unit.unit_type,
            hp=unit.hp, max_hp=unit.max_hp, x=unit.x, y=unit.y, alive=unit.hp > 0,
        ))
    return snapshots

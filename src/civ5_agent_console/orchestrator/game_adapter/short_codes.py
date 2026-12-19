"""Civilization V 实体短码解析、语义编码与整局粘性注册表。

本模块只保存调用方已经提供的实体观察结果，负责在内存中分配永久短码、
生成可审计的语义实体标识，并隔离战争迷雾中的单位信息。这样上层可以安全地
用短码访问当前可见实体，同时保留跨回合和单位升级后的身份连续性。
"""

from __future__ import annotations

import html
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from typing import Any, Literal

from civ5_agent_console.orchestrator.ports import ShortCodeResolverPort
from civ5_agent_console.schemas.common import TileVisibilityLiteral
from civ5_agent_console.schemas.orchestrator import (
    ShortCodeEntityKindEnum,
    ShortCodeEntryDTO,
)

__all__ = [
    "EntityKey",
    "EntityObservation",
    "UpgradeBinding",
    "StickyShortCodeResolver",
    "parse_entity_raw_id",
]


_KIND_PREFIX: dict[ShortCodeEntityKindEnum, str] = {
    ShortCodeEntityKindEnum.OUR_UNIT: "U",
    ShortCodeEntityKindEnum.ENEMY_UNIT: "E",
    ShortCodeEntityKindEnum.OUR_CITY: "C",
    ShortCodeEntityKindEnum.ENEMY_CITY: "X",
    ShortCodeEntityKindEnum.CITY_STATE: "S",
}
_PREFIX_ORDER: dict[str, int] = {prefix: index for index, prefix in enumerate(("U", "E", "C", "X", "S"))}
_UNIT_KINDS = frozenset({ShortCodeEntityKindEnum.OUR_UNIT, ShortCodeEntityKindEnum.ENEMY_UNIT})
_CITY_KINDS = frozenset({ShortCodeEntityKindEnum.OUR_CITY, ShortCodeEntityKindEnum.ENEMY_CITY})
_ALLOWED_EXPECTED_KINDS = {
    "UNIT": _UNIT_KINDS,
    "CITY": _CITY_KINDS,
    "PLAYER": frozenset({ShortCodeEntityKindEnum.CITY_STATE}),
    "ANY": frozenset(_KIND_PREFIX),
}
_UNIT_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]*$", re.ASCII)
_SHORT_CODE_PATTERN = re.compile(r"^[UECXS][0-9]+$", re.ASCII)
_TRAIT_CODES = {
    "MINOR_CIV_TRAIT_CULTURED": "CUL",
    "CULTURED": "CUL",
    "TRAIT_0": "CUL",
    "MINOR_CIV_TRAIT_MILITARISTIC": "MIL",
    "MILITARISTIC": "MIL",
    "TRAIT_1": "MIL",
    "MINOR_CIV_TRAIT_MARITIME": "MAR",
    "MARITIME": "MAR",
    "TRAIT_2": "MAR",
    "MINOR_CIV_TRAIT_MERCANTILE": "MER",
    "MERCANTILE": "MER",
    "TRAIT_3": "MER",
    "MINOR_CIV_TRAIT_RELIGIOUS": "REL",
    "RELIGIOUS": "REL",
    "TRAIT_4": "REL",
}


def _strict_non_negative_int(value: Any, field_name: str) -> int:
    """校验字段为拒绝布尔值的非负整数，避免类型宽松造成身份混淆。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} 必须为非负整数且不能是 bool")
    return value


def _strict_int(value: Any, field_name: str) -> int:
    """校验字段为拒绝布尔值的整数，供血量等允许零以上约束的字段使用。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} 必须为整数且不能是 bool")
    return value


def _normalize_unit_type(value: Any, field_name: str = "unit_type") -> str:
    """规范化并校验兵种名，只删除一个前导 `UNIT_` 以保留内部下划线。"""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} 必须为字符串")
    normalized = value.strip().upper()
    if normalized.startswith("UNIT_"):
        normalized = normalized[5:]
    if not normalized or _UNIT_PATTERN.fullmatch(normalized) is None:
        raise ValueError(f"{field_name} 不是合法兵种字符串")
    return normalized


def _normalize_game_id(value: Any) -> str:
    """规范化局标识并拒绝空白局标识，避免状态跨局污染。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("game_id 必须为非空字符串")
    return value.strip()


def _trait_code(value: str | None) -> str:
    """把城邦 trait 映射为六类公开短码，未知输入统一使用 `UNK`。"""
    if value is None:
        return "UNK"
    if not isinstance(value, str):
        return "UNK"
    normalized = value.strip().upper()
    return _TRAIT_CODES.get(normalized, "UNK")


def _population_text(observation: "EntityObservation") -> str:
    """根据实测标记生成城市或城邦的人口片段，默认值永不冒充实测数据。"""
    if observation.population_measured and observation.population is not None:
        return str(observation.population)
    return "?"


def _canonical_type(kind: ShortCodeEntityKindEnum) -> str:
    """返回 DTO 中稳定使用的实体类别名称。"""
    return kind.value


@dataclass(frozen=True)
class EntityKey:
    """描述一个整局稳定的实体类别、归属玩家与原生整数 ID。"""

    kind: ShortCodeEntityKindEnum
    owner_player_id: int
    raw_id: int

    def __post_init__(self) -> None:
        """校验枚举、非负整数及城邦归属与原生 ID 的一致性。"""
        if not isinstance(self.kind, ShortCodeEntityKindEnum):
            raise ValueError("EntityKey.kind 必须为 ShortCodeEntityKindEnum")
        owner = _strict_non_negative_int(self.owner_player_id, "EntityKey.owner_player_id")
        raw = _strict_non_negative_int(self.raw_id, "EntityKey.raw_id")
        if self.kind is ShortCodeEntityKindEnum.CITY_STATE and owner != raw:
            raise ValueError("CITY_STATE 的 owner_player_id 与 raw_id 必须相等")
        object.__setattr__(self, "owner_player_id", owner)
        object.__setattr__(self, "raw_id", raw)


@dataclass(frozen=True)
class EntityObservation:
    """描述一次已获授权实体观察，供短码注册表生成当前活跃条目。"""

    key: EntityKey
    x: int | None = None
    y: int | None = None
    visibility: TileVisibilityLiteral = "VISIBLE"
    display_name: str = ""
    unit_type: str | None = None
    population: int | None = None
    population_measured: bool = False
    city_state_trait: str | None = None
    is_civilian: bool = False
    hp: int | None = None
    max_hp: int | None = None

    def __post_init__(self) -> None:
        """校验坐标、视野、兵种、人口、军民标记及生命值边界，阻断不安全观察进入状态机。"""
        if not isinstance(self.key, EntityKey):
            raise ValueError("EntityObservation.key 必须为 EntityKey")
        if (self.x is None) != (self.y is None):
            raise ValueError("EntityObservation.x 与 y 必须成对提供")
        if self.x is not None:
            _strict_int(self.x, "EntityObservation.x")
            _strict_int(self.y, "EntityObservation.y")
        if self.visibility not in ("VISIBLE", "REVEALED_FOG"):
            raise ValueError("EntityObservation.visibility 只能是 VISIBLE 或 REVEALED_FOG")
        if not isinstance(self.display_name, str):
            raise ValueError("EntityObservation.display_name 必须为字符串")
        if self.key.kind in _UNIT_KINDS:
            if self.unit_type is None:
                raise ValueError("单位观察必须提供合法 unit_type")
            normalized_unit = _normalize_unit_type(self.unit_type, "EntityObservation.unit_type")
            object.__setattr__(self, "unit_type", normalized_unit)
        elif self.unit_type is not None:
            object.__setattr__(self, "unit_type", _normalize_unit_type(self.unit_type, "EntityObservation.unit_type"))
        if self.population is not None:
            _strict_non_negative_int(self.population, "EntityObservation.population")
        if not isinstance(self.population_measured, bool):
            raise ValueError("EntityObservation.population_measured 必须为 bool")
        if self.population_measured and self.population is None:
            raise ValueError("population_measured=True 时必须提供 population")
        if self.city_state_trait is not None and not isinstance(self.city_state_trait, str):
            raise ValueError("EntityObservation.city_state_trait 必须为字符串或 None")
        if not isinstance(self.is_civilian, bool):
            raise ValueError("EntityObservation.is_civilian 必须为 bool")
        if self.hp is not None:
            _strict_non_negative_int(self.hp, "EntityObservation.hp")
        if self.max_hp is not None:
            max_hp = _strict_int(self.max_hp, "EntityObservation.max_hp")
            if max_hp < 1:
                raise ValueError("EntityObservation.max_hp 必须大于等于 1")
        if self.hp is not None and self.max_hp is not None and self.hp > self.max_hp:
            raise ValueError("EntityObservation.hp 不能大于 max_hp")


# 比较不同原始键的可见观察时，身份由升级链决定，其余字段必须一致。
_OBSERVATION_FIELDS = tuple(item.name for item in fields(EntityObservation) if item.name != "key")


@dataclass(frozen=True)
class UpgradeBinding:
    """描述显式单位换 ID 升级关系，并约束继承只能发生在同类同归属单位之间。"""

    game_id: str
    turn_number: int
    old_key: EntityKey
    new_key: EntityKey
    old_unit_type: str
    new_unit_type: str
    inherited_short_code: str | None = None

    def __post_init__(self) -> None:
        """校验局标识、回合、单位类别归属及两端合法兵种。"""
        object.__setattr__(self, "game_id", _normalize_game_id(self.game_id))
        object.__setattr__(self, "turn_number", _strict_non_negative_int(self.turn_number, "UpgradeBinding.turn_number"))
        if not isinstance(self.old_key, EntityKey) or not isinstance(self.new_key, EntityKey):
            raise ValueError("UpgradeBinding 两端必须为 EntityKey")
        if self.old_key.kind not in _UNIT_KINDS or self.new_key.kind not in _UNIT_KINDS:
            raise ValueError("升级绑定两端必须为单位类别")
        if self.old_key.kind is not self.new_key.kind or self.old_key.owner_player_id != self.new_key.owner_player_id:
            raise ValueError("升级绑定禁止跨类别或跨归属")
        object.__setattr__(self, "old_unit_type", _normalize_unit_type(self.old_unit_type, "UpgradeBinding.old_unit_type"))
        object.__setattr__(self, "new_unit_type", _normalize_unit_type(self.new_unit_type, "UpgradeBinding.new_unit_type"))
        if self.inherited_short_code is not None:
            if not isinstance(self.inherited_short_code, str):
                raise ValueError("UpgradeBinding.inherited_short_code 必须为字符串或 None")
            normalized = self.inherited_short_code.strip().upper()
            if _SHORT_CODE_PATTERN.fullmatch(normalized) is None:
                raise ValueError("UpgradeBinding.inherited_short_code 不是合法短码")
            object.__setattr__(self, "inherited_short_code", normalized)


@dataclass(frozen=True)
class _UnitUpgradeArrow:
    """记录回合内的升级链及已淘汰兵种，便于拒绝过时的重扫结果。"""

    turn: int
    origin_type: str
    bound_new_type: str | None = None
    retired_old_types: frozenset[str] = frozenset()


def _semantic_entity_id(
    observation: EntityObservation, arrow: _UnitUpgradeArrow | None, current_turn: int | None
) -> str:
    """根据观察和当回合升级状态构造五类统一语义实体标识。"""
    key = observation.key
    if key.kind in _UNIT_KINDS:
        unit_type = observation.unit_type or "UNKNOWN"
        if arrow is not None and current_turn == arrow.turn and arrow.origin_type != unit_type:
            unit_type = f"{arrow.origin_type}->{unit_type}"
        return f"{key.owner_player_id}:{key.raw_id}:{unit_type}"
    if key.kind in _CITY_KINDS:
        return f"{key.owner_player_id}:{key.raw_id}({_population_text(observation)})"
    return f"{_trait_code(observation.city_state_trait)}:{key.raw_id}({_population_text(observation)})"


def _entry_sort_key(entry: ShortCodeEntryDTO) -> tuple[int, int]:
    """把 DTO 短码转换为固定前缀与数字序号排序键。"""
    match = re.fullmatch(r"([UECXS])([0-9]+)", entry.short_code.upper(), flags=re.ASCII)
    if match is None:
        return (len(_PREFIX_ORDER), 0)
    return (_PREFIX_ORDER[match[1]], int(match[2]))


def _safe_markdown_cell(value: str) -> str:
    """转义 Markdown 表格中的反斜杠、换行、管道符及 HTML 特殊字符。"""
    escaped = value.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n").replace("|", "\\|")
    return html.escape(escaped, quote=False)


def parse_entity_raw_id(entry: ShortCodeEntryDTO) -> int:
    """严格按实体类别反解语义串中的原生整数 ID，并核对可选归属玩家。"""
    if not isinstance(entry, ShortCodeEntryDTO):
        raise ValueError("entry 必须为 ShortCodeEntryDTO")
    entity_id = entry.entity_id
    kind = entry.entity_kind
    if kind in _UNIT_KINDS:
        match = re.fullmatch(r"([0-9]+):([0-9]+):([A-Z][A-Z0-9_]*)(?:->([A-Z][A-Z0-9_]*))?", entity_id, flags=re.ASCII)
        if match is None:
            raise ValueError("单位 entity_id 格式不合法")
        owner, raw = int(match[1]), int(match[2])
        if entry.owner_player_id is not None and owner != entry.owner_player_id:
            raise ValueError("单位 entity_id 归属与 owner_player_id 不一致")
        return raw
    if kind in _CITY_KINDS:
        match = re.fullmatch(r"([0-9]+):([0-9]+)\(([0-9]+|\?)\)", entity_id, flags=re.ASCII)
        if match is None:
            raise ValueError("城市 entity_id 格式不合法")
        owner, raw = int(match[1]), int(match[2])
        if entry.owner_player_id is not None and owner != entry.owner_player_id:
            raise ValueError("城市 entity_id 归属与 owner_player_id 不一致")
        return raw
    if kind is ShortCodeEntityKindEnum.CITY_STATE:
        match = re.fullmatch(r"(CUL|MIL|MAR|MER|REL|UNK):([0-9]+)\(([0-9]+|\?)\)", entity_id, flags=re.ASCII)
        if match is None:
            raise ValueError("城邦 entity_id 格式不合法")
        raw = int(match[2])
        if entry.owner_player_id is not None and raw != entry.owner_player_id:
            raise ValueError("城邦 entity_id 归属与 owner_player_id 不一致")
        return raw
    raise ValueError("未知实体类别")


@dataclass(frozen=True)
class _ResolverState:
    """保存一次提交的整局状态，发布后的容器只读，写入方必须先复制。"""

    game_id: str | None = None
    turn: int | None = None
    permanent: dict[EntityKey, str] = field(default_factory=dict)
    redirects: dict[EntityKey, tuple[int, EntityKey]] = field(default_factory=dict)
    active: dict[EntityKey, ShortCodeEntryDTO] = field(default_factory=dict)
    last_unit_types: dict[EntityKey, str] = field(default_factory=dict)
    arrows: dict[EntityKey, _UnitUpgradeArrow] = field(default_factory=dict)
    aliases: dict[str, frozenset[EntityKey]] = field(default_factory=dict)
    next_number: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_PREFIX_ORDER, 1))

    def _copy_for_write(self, turn: int) -> _ResolverState:
        """复制全部容器供写方计算，键、别名集合和内部只读条目可安全共享。"""
        return _ResolverState(
            game_id=self.game_id,
            turn=turn,
            permanent=self.permanent.copy(),
            redirects=self.redirects.copy(),
            active=self.active.copy(),
            last_unit_types=self.last_unit_types.copy(),
            arrows=self.arrows.copy(),
            aliases=self.aliases.copy(),
            next_number=self.next_number.copy(),
        )


class StickyShortCodeResolver(ShortCodeResolverPort):
    """提供整局永久粘性、视野隔离及双轨升级继承的内存短码解析器。"""

    def __init__(self) -> None:
        """初始化当前局的空快照，并串行化所有写入。"""
        self._lock = threading.RLock()
        self._state = _ResolverState()

    @property
    def current_game_id(self) -> str | None:
        """返回当前局标识，供调用方只读判断状态是否已初始化。"""
        state = self._state
        return state.game_id

    @property
    def current_turn(self) -> int | None:
        """返回当前回合号，供调用方只读判断升级回执的时序是否合法。"""
        state = self._state
        return state.turn

    def _canonical(self, state: _ResolverState, key: EntityKey) -> EntityKey:
        """沿已生效的升级链定位当前实体，未来绑定不改变当前回合的查询。"""
        seen: set[EntityKey] = set()
        while key in state.redirects:
            effective_turn, target = state.redirects[key]
            if state.turn is None or effective_turn > state.turn:
                break
            if key in seen:
                raise ValueError("检测到单位升级重定向环")
            seen.add(key)
            key = target
        return key

    def _register_aliases(self, state: _ResolverState, key: EntityKey, *semantic_aliases: str) -> None:
        """将别名保留在原始键上，使历史查询随已生效的升级链迁移。"""
        aliases = (str(key.raw_id), f"{key.owner_player_id}:{key.raw_id}", *semantic_aliases)
        for alias in aliases:
            for spelling in (alias, alias.upper()):
                state.aliases[spelling] = state.aliases.get(spelling, frozenset()) | {key}

    def _build_entry(self, state: _ResolverState, observation: EntityObservation) -> ShortCodeEntryDTO:
        """构造带当回合箭头的 DTO，并同步索引发布格式及单位的普通语义串。"""
        key = observation.key
        code = state.permanent.get(key)
        if code is None:
            prefix = _KIND_PREFIX[key.kind]
            code = f"{prefix}{state.next_number[prefix]}"
            state.next_number[prefix] += 1
            state.permanent[key] = code
        plain_id = _semantic_entity_id(observation, None, state.turn)
        entity_id = _semantic_entity_id(observation, state.arrows.get(key), state.turn)
        entry = ShortCodeEntryDTO(
            short_code=code,
            entity_id=entity_id,
            entity_kind=key.kind,
            display_name=observation.display_name,
            x=observation.x,
            y=observation.y,
            owner_player_id=key.owner_player_id,
        )
        self._register_aliases(state, key, code, plain_id, entry.entity_id)
        return entry

    def _validate_observations(self, observations: Sequence[EntityObservation]) -> list[EntityObservation]:
        """校验批次结构，拒绝同一个原始键的冲突观察并去除完全重复项。"""
        if not isinstance(observations, Sequence) or isinstance(observations, (str, bytes, bytearray)):
            raise ValueError("observations 必须为 EntityObservation 序列")
        unique: dict[EntityKey, EntityObservation] = {}
        for observation in observations:
            if not isinstance(observation, EntityObservation):
                raise ValueError("observations 中包含非 EntityObservation 元素")
            prior = unique.get(observation.key)
            if prior is not None and prior != observation:
                raise ValueError("同一批次中同一 EntityKey 的观察相互矛盾")
            unique[observation.key] = observation
        return list(unique.values())

    def _select_observations(
        self, state: _ResolverState, observations: list[EntityObservation], turn: int
    ) -> list[EntityObservation]:
        """先检查整条升级链的可见冲突，再选取有当前键可见证据的单位。"""
        visible_by_key: dict[EntityKey, EntityObservation] = {}
        eligible: list[EntityObservation] = []
        future_keys = {target for effective_turn, target in state.redirects.values() if effective_turn > turn}
        for observation in observations:
            key = observation.key
            canonical_key = self._canonical(state, key)
            if key.kind in _UNIT_KINDS:
                if observation.visibility != "VISIBLE":
                    continue
                prior = visible_by_key.setdefault(canonical_key, observation)
                if prior is not observation and any(
                    getattr(prior, field_name) != getattr(observation, field_name)
                    for field_name in _OBSERVATION_FIELDS
                ):
                    raise ValueError("同一批次中重定向至同一实体的可见观察相互矛盾")
                if key != canonical_key or key in future_keys:
                    continue
            eligible.append(observation)

        # 已登记或本批出现的城邦不再同时占用敌城编号。
        city_states = {
            key.owner_player_id for key in state.permanent if key.kind is ShortCodeEntityKindEnum.CITY_STATE
        }
        city_states.update(
            obs.key.owner_player_id for obs in eligible if obs.key.kind is ShortCodeEntityKindEnum.CITY_STATE
        )
        eligible = [
            obs for obs in eligible
            if obs.key.kind is not ShortCodeEntityKindEnum.ENEMY_CITY or obs.key.owner_player_id not in city_states
        ]
        eligible.sort(key=lambda obs: (_PREFIX_ORDER[_KIND_PREFIX[obs.key.kind]], obs.key.owner_player_id, obs.key.raw_id))
        return eligible

    def update(self, game_id: str, turn_number: int, observations: Sequence[EntityObservation]) -> None:
        """原子提交观察，分配稳定短码、刷新活跃表并隔离迷雾单位。"""
        normalized_game_id = _normalize_game_id(game_id)
        turn = _strict_non_negative_int(turn_number, "turn_number")
        validated = self._validate_observations(observations)
        with self._lock:
            state = self._state
            if normalized_game_id != state.game_id:
                next_state = _ResolverState(game_id=normalized_game_id, turn=turn)
            else:
                if state.turn is not None and turn < state.turn:
                    raise ValueError("turn_number 不能回退")
                next_state = state._copy_for_write(turn)

            eligible = self._select_observations(next_state, validated, turn)
            next_state.active.clear()
            for observation in eligible:
                key = observation.key
                if key.kind in _UNIT_KINDS:
                    unit_type = observation.unit_type or "UNKNOWN"
                    previous_type = next_state.last_unit_types.get(key)
                    prior_arrow = next_state.arrows.get(key)
                    if prior_arrow is not None and prior_arrow.turn == turn:
                        if unit_type in prior_arrow.retired_old_types:
                            raise ValueError("绑定回合重扫到已淘汰的旧兵种")
                        if unit_type == prior_arrow.origin_type:
                            if prior_arrow.bound_new_type is not None and prior_arrow.bound_new_type != unit_type:
                                raise ValueError("绑定回合的单位观察与显式升级目标兵种矛盾")
                            if prior_arrow.bound_new_type is None:
                                del next_state.arrows[key]
                    elif previous_type is not None and previous_type != unit_type:
                        next_state.arrows[key] = _UnitUpgradeArrow(turn, previous_type)
                    next_state.last_unit_types[key] = unit_type
                next_state.active[key] = self._build_entry(next_state, observation)
            for key, arrow in tuple(next_state.arrows.items()):
                if arrow.turn < turn:
                    del next_state.arrows[key]
            self._state = next_state

    def record_unit_upgrade(self, binding: UpgradeBinding) -> None:
        """继承换 ID 单位的短码与历史别名，仅在绑定回合立即迁移活跃条目。"""
        if not isinstance(binding, UpgradeBinding):
            raise ValueError("binding 必须为 UpgradeBinding")
        with self._lock:
            state = self._state
            if state.game_id is None or state.turn is None:
                raise ValueError("必须先 update 初始化当前局")
            if binding.game_id != state.game_id:
                raise ValueError("升级绑定 game_id 与当前局不一致")
            if binding.turn_number < state.turn:
                raise ValueError("升级绑定回合不能早于当前回合")
            old_key = binding.old_key
            new_key = binding.new_key
            turn = binding.turn_number
            if old_key == new_key:
                raise ValueError("显式换 ID 升级要求 old_key 与 new_key 不同")
            old_code = state.permanent.get(old_key)
            if old_code is None or old_key in state.redirects:
                raise ValueError("old_key 必须是当前未重定向的已注册键")
            if binding.inherited_short_code is not None and binding.inherited_short_code != old_code:
                raise ValueError("inherited_short_code 与 old_key 当前短码不一致")
            if new_key in state.permanent and state.permanent[new_key] != old_code:
                raise ValueError("new_key 已被其他短码永久占用")
            if new_key in state.redirects:
                raise ValueError("new_key 已存在升级重定向")
            prior_arrow = state.arrows.get(old_key)
            if prior_arrow is not None and prior_arrow.turn > turn:
                raise ValueError("升级绑定回合不能早于 old_key 的生效回合")
            origin = (
                prior_arrow.origin_type
                if prior_arrow is not None and prior_arrow.turn == turn
                else binding.old_unit_type
            )
            retired_old_types = (
                (prior_arrow.retired_old_types if prior_arrow is not None and prior_arrow.turn == turn else frozenset())
                | {origin, binding.old_unit_type}
            ) - {binding.new_unit_type}

            next_state = state._copy_for_write(state.turn)
            next_state.permanent[new_key] = old_code
            next_state.redirects[old_key] = (turn, new_key)
            next_state.arrows[new_key] = _UnitUpgradeArrow(
                turn,
                origin,
                binding.new_unit_type,
                frozenset(retired_old_types),
            )
            next_state.last_unit_types[new_key] = binding.new_unit_type
            self._register_aliases(next_state, new_key)
            if turn == state.turn:
                old_entry = next_state.active.pop(old_key, None)
                if old_entry is not None:
                    migrated = EntityObservation(
                        key=new_key,
                        x=old_entry.x,
                        y=old_entry.y,
                        display_name=old_entry.display_name,
                        # 观察构造器会去掉一个前缀，保留绑定中已经规范化的兵种名。
                        unit_type=f"UNIT_{binding.new_unit_type}",
                    )
                    next_state.active[new_key] = self._build_entry(next_state, migrated)
            self._state = next_state

    def resolve_entity(
        self,
        ref: str | int,
        expected_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"] = "ANY",
    ) -> ShortCodeEntryDTO | None:
        """按短码、语义串、原生复合串或整数 ID 查询唯一当前活跃实体。"""
        state = self._state
        if isinstance(ref, bool) or not isinstance(ref, (str, int)):
            return None
        if type(expected_kind) is not str or expected_kind not in _ALLOWED_EXPECTED_KINDS:
            return None
        if isinstance(ref, int):
            raw_id = int.__int__(ref)
            if raw_id < 0:
                return None
            normalized = str(raw_id)
        else:
            normalized = str.__str__(ref).strip()
        if not normalized:
            return None
        kind_filter = _ALLOWED_EXPECTED_KINDS[expected_kind]
        candidates = {
            self._canonical(state, key)
            for alias in (normalized, normalized.upper())
            for key in state.aliases.get(alias, ())
        }
        active_candidates = [key for key in candidates if key in state.active and key.kind in kind_filter]
        if len(active_candidates) != 1:
            return None
        return state.active[active_candidates[0]].model_copy(deep=True)

    def list_active_entries(self) -> list[ShortCodeEntryDTO]:
        """按固定前缀和序号返回当前活跃条目的深拷贝列表，隔离外部修改。"""
        state = self._state
        return [entry.model_copy(deep=True) for entry in sorted(state.active.values(), key=_entry_sort_key)]

    def format_index_markdown(self) -> str:
        """以 Markdown 表输出当前活跃实体的短码索引，省略隐藏或退场的条目。

        粘性短码永久占号，因此编号间隙是契约预期。
        """
        state = self._state
        lines = [
            "| 短码 | 类别 | 实体标识 | 名称 | 坐标 |",
            "| --- | --- | --- | --- | --- |",
        ]
        entries = sorted(state.active.values(), key=_entry_sort_key)
        if not entries:
            lines.append("| — | — | 当前无活跃实体 | — | — |")
            return "\n".join(lines)
        for entry in entries:
            coord = "—" if entry.x is None or entry.y is None else f"{entry.x},{entry.y}"
            lines.append(
                "| "
                + " | ".join(
                    (
                        _safe_markdown_cell(entry.short_code),
                        _safe_markdown_cell(_canonical_type(entry.entity_kind)),
                        _safe_markdown_cell(entry.entity_id),
                        _safe_markdown_cell(entry.display_name),
                        _safe_markdown_cell(coord),
                    )
                )
                + " |"
            )
        return "\n".join(lines)

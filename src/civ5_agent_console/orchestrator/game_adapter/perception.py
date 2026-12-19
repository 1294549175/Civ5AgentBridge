"""聚合只读回合感知，在图像委托存储成功后一起发布地块快照和粘性短码。"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
import inspect
import logging
from types import MappingProxyType
from typing import TypeVar

from civ5_agent_console.orchestrator.ports import (
    GameAdapterFaultError, MediaAssetStorePort, OrchestratorConfigError,
)
from civ5_agent_console.schemas.bridge import BridgeStatusDTO
from civ5_agent_console.schemas.common import Civ5BaseDTO
from civ5_agent_console.schemas.diplomacy import CityStatesOverviewDTO
from civ5_agent_console.schemas.game_state import (
    CitySummaryDTO, EnemyCityDTO, EnemyUnitDTO, EmpireIntelDTO, TurnOverviewDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    ImageRefDTO, MapViewportSpecDTO, ShortCodeEntityKindEnum as Kind, ShortCodeEntryDTO,
    TacticalOverlayEnum, TurnSyncContextDTO,
)
from civ5_agent_console.schemas.world_map import (
    ExploredMapDTO, ExploredMapRectDTO, ExploredTileDTO, GameMetadataDTO, NotificationsDTO,
)

from .digest import DigestLimits, build_scalar_digest, build_unit_survival_snapshot
from .hex_geometry import Coord, MapGeometry, Rect, build_viewport, normalize_coord, split_wrap_rect
from .map_legend import build_dynamic_view_description, build_static_legend_prompt
from .map_renderer import TacticalOverlayInput, render_map
from .mcp_session import McpSessionManager
from .protocol import McpOutcomeKind, build_adapter_fault_error
from .short_codes import EntityKey, EntityObservation, StickyShortCodeResolver, _ResolverState


__all__ = ["TurnPerceptionCache", "LocalMapResult", "PerceptionServiceConfig", "PerceptionService"]

_LOG = logging.getLogger(__name__)
_MODEL = TypeVar("_MODEL", bound=Civ5BaseDTO)
_UNIT_FIELDS = frozenset({"friendly_unit_id", "friendly_units", "enemy_unit", "enemy_units"})
_RECT_FIELDS = ("x1", "y1", "x2", "y2")


def _fault(message: str, tool: str | None = None) -> GameAdapterFaultError:
    """仅使用本模块的固定诊断，避免原始响应和会话信息进入故障日志。"""
    return build_adapter_fault_error(code="PERCEPTION_INVALID", message=message, tool_name=tool)


def _natural(value: object) -> bool:
    """严格区分非负整数和布尔值，防止伪造页码或序列通过相等比较。"""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _viewport(value: MapViewportSpecDTO, *, full: bool) -> MapViewportSpecDTO:
    """重验可变视口并隔离图层列表，避免构造后的篡改绕过配置检查。"""
    if not isinstance(value, MapViewportSpecDTO):
        raise OrchestratorConfigError("视口必须为 MapViewportSpecDTO")
    try:
        if value.is_full_overview is not full or len(set(value.overlays)) != len(value.overlays):
            raise ValueError
        return MapViewportSpecDTO.model_validate(dict(value), strict=True)
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise OrchestratorConfigError("视口模式、尺寸、缩放、半径或图层不合法") from None


def _overview_viewport() -> MapViewportSpecDTO:
    """为各实例独立创建精简全景，默认显示实体和边界。"""
    return MapViewportSpecDTO(
        is_full_overview=True,
        overlays=[TacticalOverlayEnum.BORDER_AND_FOG, TacticalOverlayEnum.SHORT_CODE_BADGES],
    )


@dataclass(frozen=True)
class PerceptionServiceConfig:
    """固定分页、全景和摘要预算，在访问会话前拒绝不合法的配置。"""

    page_size: int = 200
    overview_viewport: MapViewportSpecDTO = field(default_factory=_overview_viewport)
    digest_limits: DigestLimits = field(default_factory=DigestLimits)

    def __post_init__(self) -> None:
        """复核嵌套配置，以免无效值进入异步操作。"""
        if not _natural(self.page_size) or not 1 <= self.page_size <= 400:
            raise OrchestratorConfigError("page_size 必须为 1 至 400 的非布尔整数")
        if not isinstance(self.digest_limits, DigestLimits):
            raise OrchestratorConfigError("digest_limits 必须为 DigestLimits")
        object.__setattr__(self, "digest_limits", replace(self.digest_limits))
        object.__setattr__(self, "overview_viewport", _viewport(self.overview_viewport, full=True))


@dataclass(frozen=True)
class TurnPerceptionCache:
    """保存同一回合的净化事实和索引，供局部重绘与增量刷新复用。"""

    game_id: str
    turn_number: int
    turn_seq: int
    geometry: MapGeometry
    tiles: Mapping[Coord, ExploredTileDTO]
    observations: tuple[EntityObservation, ...]
    short_codes: tuple[ShortCodeEntryDTO, ...]
    overview: TurnOverviewDTO
    intel: EmpireIntelDTO
    metadata: GameMetadataDTO
    city_states: CityStatesOverviewDTO | None
    notifications: NotificationsDTO | None

    def __post_init__(self) -> None:
        """复制并封闭坐标索引，避免源字典增删影响已发布快照。"""
        object.__setattr__(self, "tiles", MappingProxyType(dict(self.tiles)))


@dataclass(frozen=True)
class LocalMapResult:
    """只携带本图引用、实际可见短码和说明，避免图像字节进入上层状态。"""

    image_ref: ImageRefDTO
    short_codes: list[ShortCodeEntryDTO]
    view_description: str


def _game_id(value: str | None) -> str:
    """去除局标识外侧空白，阻止控制字符或内嵌空白混淆局边界。"""
    cleaned = value.strip() if isinstance(value, str) else ""
    if (not cleaned or not cleaned.isprintable() or any(c.isspace() for c in cleaned)
            or cleaned.lower().startswith("data:")):
        raise OrchestratorConfigError("局标识必须是非空且不含内部空白和控制字符的字符串")
    return cleaned


def _turn_seq(status: BridgeStatusDTO, overview: TurnOverviewDTO, metadata: GameMetadataDTO) -> int:
    """仅采信显式披露的有效序列，区分合法零值、缺失字段和过期心跳。"""
    turn, player = overview.turn_number, overview.active_player_id
    if (not _natural(turn) or not _natural(player) or not _natural(metadata.current_turn)
            or metadata.current_turn != turn):
        raise _fault("回合概览与地图元数据不一致")
    hb = status.heartbeat
    values = []
    if (hb is not None and {"turn", "turn_seq"} <= hb.model_fields_set
            and _natural(hb.turn) and hb.turn == turn
            and ("active_player" not in hb.model_fields_set
                 or (_natural(hb.active_player) and hb.active_player == player))):
        values.append(hb.turn_seq)
    if "turn_overview_auto_seq" in status.model_fields_set:
        values.append(status.turn_overview_auto_seq)
    if not values or not all(_natural(v) and v == values[0] for v in values):
        raise _fault("缺少有效回合序列或序列基准冲突", "get_bridge_status")
    return values[0]


def _inside(coord: Coord, rect: Rect) -> bool:
    """统一使用闭区间核对返回地块和清除旧窗口，防止边缘残留。"""
    return rect[0] <= coord[0] <= rect[2] and rect[1] <= coord[1] <= rect[3]


def _validate_page(
    data: ExploredMapDTO, page: int, requested: int, geometry: MapGeometry, rect: Rect | None,
) -> tuple[int, int, int]:
    """校验单页形状和总数算术，返回跨页必须保持稳定的三个分页字段。"""
    size, pages, total = data.page_size, data.total_pages, data.matched_total
    width, height = geometry.width, geometry.height
    if (not all(_natural(i) for i in (size, pages, total, data.page, data.map_width, data.map_height))
            or not 1 <= size <= requested or data.page != page
            or (data.map_width, data.map_height) != (width, height)
            or not isinstance(data.tiles, list)):
        raise _fault("地图页码、分页大小或地图尺寸异常", "get_explored_map")

    bounds = rect or (0, 0, width - 1, height - 1)
    if data.rect is not None:
        if not isinstance(data.rect, ExploredMapRectDTO):
            raise _fault("地图矩形类型异常", "get_explored_map")
        actual = tuple(getattr(data.rect, key) for key in _RECT_FIELDS)
        if not all(map(_natural, actual)) or actual != bounds:
            raise _fault("地图响应矩形与请求不符", "get_explored_map")
    elif rect is not None:
        raise _fault("局部地图响应缺少矩形", "get_explored_map")

    area = (bounds[2] - bounds[0] + 1) * (bounds[3] - bounds[1] + 1)
    if total == 0:
        valid = page == 1 and not data.tiles and pages in (0, 1) and data.has_more is False
    else:
        valid = (total <= area and pages == (total + size - 1) // size and page <= pages
                 and data.has_more is (page < pages)
                 and len(data.tiles) == min(size, total - (page - 1) * size))
    if not valid:
        raise _fault("地图分页总数、续页标志或页内数量异常", "get_explored_map")
    return size, pages, total


def _sanitize(tile: ExploredTileDTO) -> ExploredTileDTO:
    """先排除雾中单位再复制已披露字段，防止默认值和阵亡单位变成当前事实。"""
    excluded = _UNIT_FIELDS if tile.visibility != "VISIBLE" else frozenset()
    payload = {key: getattr(tile, key) for key in tile.model_fields_set - excluded}
    if payload.get("enemy_unit") is not None and payload["enemy_unit"].enemy_killed:
        payload["enemy_unit"] = None
    if payload.get("enemy_units") is not None:
        payload["enemy_units"] = [u for u in payload["enemy_units"] if not u.enemy_killed]
    clean = ExploredTileDTO.model_validate(deepcopy(payload), strict=True)
    for enemy in _tile_enemies(clean):
        # 当前接口没有遇见状态，禁止将敌军归属名称传给渲染器或公开缓存。
        enemy.owner_name = ""
    if clean.city is not None and clean.city.pop == 0:
        # 渲染器按字段是否披露决定人口，零值占位须在两条输出路径统一为未知。
        clean.city.model_fields_set.discard("pop")
    return clean


def _tile_enemies(tile: ExploredTileDTO) -> tuple[EnemyUnitDTO, ...]:
    """合并叠栈和兼容主单位字段，避免两条读取路径遗漏净化。"""
    units = tuple(tile.enemy_units or ())
    return units if tile.enemy_unit is None else (*units, tile.enemy_unit)


def _raw_id(value: int | str, owner: int, *, composite: bool = False) -> int:
    """严格核对原生标识的归属前缀，禁止跨玩家串号。"""
    if not composite and _natural(value):
        return value
    if isinstance(value, str):
        prefix = f"{owner}:"
        raw = value.removeprefix(prefix)
        if (not composite or value.startswith(prefix)) and raw.isascii() and raw.isdigit():
            if not composite or raw == str(int(raw)):
                return int(raw)
    raise _fault("实体标识与归属不符")


def _enemy_key(unit: EnemyUnitDTO) -> EntityKey:
    """从当前敌军记录提取完整键，允许不同玩家使用相同原生编号。"""
    return EntityKey(Kind.ENEMY_UNIT, unit.owner_id, _raw_id(unit.enemy_id, unit.owner_id, composite=True))


def _units(
    overview: TurnOverviewDTO, intel: EmpireIntelDTO, tiles: Mapping[Coord, ExploredTileDTO],
) -> dict[EntityKey, EntityObservation]:
    """以实时地块为单位证据，概览和情报只补充同坐标同身份的事实。"""
    result: dict[EntityKey, EntityObservation] = {}
    own = {unit.unit_id: unit for unit in overview.our_units}
    summaries = {}
    for unit in (*overview.visible_enemies, *(intel.visibility.visible_enemies if intel.visibility else ())):
        tile = tiles.get((unit.x, unit.y))
        if tile is not None and tile.visibility == "VISIBLE" and not unit.enemy_killed:
            summaries[(unit.enemy_id, unit.x, unit.y)] = unit

    for (x, y), tile in tiles.items():
        if tile.visibility != "VISIBLE":
            continue
        for brief in tile.friendly_units or ():
            unit = own.get(brief.unit_id)
            if unit is not None and (unit.x, unit.y) != (x, y):
                unit = None
            if brief.hp <= 0 or (unit is not None and unit.hp <= 0):
                continue
            key = EntityKey(Kind.OUR_UNIT, overview.active_player_id, brief.unit_id)
            combat = brief.is_combat
            if unit is not None and "is_combat" not in brief.model_fields_set:
                combat = unit.combat_str > 0 or unit.ranged_str > 0
            result[key] = EntityObservation(
                key, x, y, unit_type=brief.unit_type, display_name=brief.name or (unit.name if unit else ""),
                hp=brief.hp if unit is None or "hp" in brief.model_fields_set else unit.hp,
                max_hp=unit.max_hp if unit else None, is_civilian=not combat,
            )
        # 旧版地块只给主单位编号时，必须由同格存活概览补足兵种。
        if tile.friendly_units is None and tile.friendly_unit_id is not None:
            unit = own.get(tile.friendly_unit_id)
            if unit is not None and (unit.x, unit.y) == (x, y) and unit.hp > 0:
                key = EntityKey(Kind.OUR_UNIT, overview.active_player_id, unit.unit_id)
                result[key] = EntityObservation(
                    key, x, y, unit_type=unit.unit_type, display_name=unit.name,
                    hp=unit.hp, max_hp=unit.max_hp, is_civilian=not (unit.combat_str or unit.ranged_str),
                )
        for enemy in _tile_enemies(tile):
            if (enemy.x, enemy.y) != (x, y) or enemy.owner_id == overview.active_player_id:
                raise _fault("可见敌军坐标或归属异常")
            if enemy.hp <= 0:
                continue
            key = _enemy_key(enemy)
            summary = summaries.get((enemy.enemy_id, x, y))
            if summary is not None and _enemy_key(summary) != key:
                raise _fault("敌军归属与概览不符")
            combat = enemy.combat_str or enemy.ranged_str
            if summary is not None and not {"combat_str", "ranged_str"} & enemy.model_fields_set:
                combat = summary.combat_str or summary.ranged_str
            result[key] = EntityObservation(
                key, x, y, unit_type=enemy.unit_type, display_name=enemy.unit_type.removeprefix("UNIT_"),
                hp=enemy.hp, is_civilian=not combat,
            )
    return result


def _cities(cache: TurnPerceptionCache) -> dict[EntityKey, EntityObservation]:
    """先合并城邦身份再按归属编码城市，避免为同一城邦另编敌城号。"""
    result: dict[EntityKey, EntityObservation] = {}
    player = cache.overview.active_player_id
    visibility = cache.intel.visibility
    others = [*cache.overview.visible_enemy_cities, *(visibility.visible_enemy_cities if visibility else ())]
    states = {s.player_id: s for s in cache.city_states.city_states} if cache.city_states else {}
    minors = set(states)
    for city in others:
        if city.is_minor_civ:
            tile = cache.tiles.get((city.x, city.y))
            if _natural(city.owner_id):
                minors.add(city.owner_id)
            elif tile and tile.city and _natural(tile.city.owner_id):
                minors.add(tile.city.owner_id)
    minors.update(t.city.owner_id for t in cache.tiles.values()
                  if t.city is not None and getattr(t.city, "is_minor_civ", False))
    for owner, state in states.items():
        key = EntityKey(Kind.CITY_STATE, owner, owner)
        coord = state.capital_x, state.capital_y
        if coord not in cache.tiles:
            coord = None, None
        result[key] = EntityObservation(
            key, *coord, visibility="REVEALED_FOG", display_name=state.name, city_state_trait=state.trait,
        )

    # 先接纳已披露的概览，再由地块快照覆盖；无归属记录不得猜测玩家。
    sources = [(c.x, c.y, player, c) for c in cache.overview.our_cities]
    sources.extend((c.x, c.y, c.owner_id, c) for c in others)
    sources.extend((t.x, t.y, t.city.owner_id, t.city) for t in cache.tiles.values() if t.city)
    for x, y, owner, city in sources:
        tile = cache.tiles.get((x, y))
        if not _natural(owner) or tile is None:
            continue
        if tile.city is not None and tile.city is not city and tile.city.owner_id != owner:
            continue
        state = states.get(owner)
        if owner in minors:
            key = EntityKey(Kind.CITY_STATE, owner, owner)
            if state and (state.capital_x, state.capital_y) in cache.tiles:
                if (state.capital_x, state.capital_y) != (x, y):
                    continue
        else:
            kind = Kind.OUR_CITY if owner == player else Kind.ENEMY_CITY
            key = EntityKey(kind, owner, _raw_id(city.city_id, owner))
            if tile.city is not None and city is not tile.city and key.raw_id != _raw_id(tile.city.city_id, owner):
                continue
        pop = city.pop if "pop" in city.model_fields_set and _natural(city.pop) and city.pop > 0 else None
        prior = result.get(key)
        if pop is None and prior and (prior.x, prior.y) == (x, y):
            pop = prior.population
        result[key] = EntityObservation(
            key, x, y, visibility=tile.visibility, display_name=state.name if state else city.name,
            population=pop, population_measured=pop is not None,
            city_state_trait=state.trait if state else None,
            hp=city.hp if "hp" in city.model_fields_set else None,
            max_hp=city.max_hp if "max_hp" in city.model_fields_set else None,
        )
    return result


def _refresh_cities(cache: TurnPerceptionCache, rects: tuple[Rect, ...]) -> TurnPerceptionCache:
    """刷新窗口内只沿用同城的身份信息，防止旧人口或已消失的城市再次进入索引。"""
    def keep(city: CitySummaryDTO | EnemyCityDTO) -> bool:
        """仅在更新窗口内要求新地块继续证明城市身份。"""
        coord = city.x, city.y
        if not any(_inside(coord, rect) for rect in rects):
            return True
        tile = cache.tiles.get(coord)
        if tile is None or tile.city is None:
            return False
        owner = city.owner_id if isinstance(city, EnemyCityDTO) else cache.overview.active_player_id
        return (owner == tile.city.owner_id
                and _raw_id(city.city_id, owner) == _raw_id(tile.city.city_id, owner))

    def retained(cities: list[EnemyCityDTO]) -> list[EnemyCityDTO]:
        """保留已确认的城邦标志，窗口内人口由新地块重新披露。"""
        return [
            c.model_copy(update={"pop": None}) if any(_inside((c.x, c.y), r) for r in rects) else c
            for c in cities if keep(c)
        ]

    overview, intel = cache.overview, cache.intel
    overview = overview.model_copy(update={
        "our_cities": [c for c in overview.our_cities if keep(c)],
        "visible_enemy_cities": retained(overview.visible_enemy_cities),
    })
    if intel.visibility is not None:
        visibility = intel.visibility.model_copy(update={
            "visible_enemy_cities": retained(intel.visibility.visible_enemy_cities),
        })
        intel = intel.model_copy(update={"visibility": visibility})
    return replace(cache, overview=overview, intel=intel)


def _disclosed_name(name: str | None) -> str:
    """排除未知和未遇占位，防止把占位文本当成可验证的名称。"""
    clean = (name or "").strip()
    return "" if clean.upper() in {"UNMET", "UNKNOWN", "未遇文明", "未知文明", "未知", "?"} else clean


def _city_names(cache: TurnPerceptionCache) -> tuple[dict[int, str], str | None]:
    """只从同回合已遇列表取城邦本名，己方盟友另由概览核对，两类名称不可互用。"""
    states, overview = cache.city_states, cache.overview
    player = overview.active_player_id
    # 服务端全量导出会把缺失上下文补成 0/0。零回合保留事实但隐名，正常回合允许玩家 0。
    if (states is None or cache.turn_number == 0 or "active_player_id" not in overview.model_fields_set
            or not {"turn", "active_player"} <= states.model_fields_set
            or states.turn != cache.turn_number or states.active_player != player
            or states.met_city_state_count != len(states.city_states)):
        return {}, None

    # MOCK 的字符串 "false" 与布尔 True 可生成相同的盟友信息，影响力也无法证明已遇。
    excluded = {player, *(cs.ally_player_id for cs in states.city_states)}
    names: dict[int, str] = {}
    own = _disclosed_name(overview.player_civ)
    for cs in states.city_states:
        # 同一玩家只能出现一次。先前的冲突不能被后续同名记录覆盖。
        if cs.player_id in excluded or cs.player_id in names or not _natural(cs.player_id):
            names[cs.player_id] = ""
        else:
            names[cs.player_id] = _disclosed_name(cs.name)
        if cs.player_id == player or (cs.ally_player_id == player and (
                not _natural(cs.ally_player_id) or cs.ally_is_unmet is not False
                or _disclosed_name(cs.ally_name) != own)):
            own = ""
    return names, own or None


def _sanitize_city_names(cache: TurnPerceptionCache) -> TurnPerceptionCache:
    """在产生观察前净化三处名称，让短码、摘要及刷新都只读取同一批安全副本。"""
    names, own = _city_names(cache)
    overview, intel, states = cache.overview, cache.intel, cache.city_states

    def disclosed(cities: list[EnemyCityDTO]) -> list[EnemyCityDTO]:
        """两路归属只按已遇城邦编号重建，原名、可见性和战争状态均不证明已遇。"""
        return [city.model_copy(update={
            "owner_name": names.get(city.owner_id, "") if _natural(city.owner_id) else "",
        }) for city in cities]

    if states is not None:
        states = states.model_copy(update={"city_states": [
            cs.model_copy(update={
                "name": names.get(cs.player_id, ""),
                "ally_name": own if cs.ally_player_id == overview.active_player_id else None,
            }) for cs in states.city_states
        ]})
    overview = overview.model_copy(update={"visible_enemy_cities": disclosed(overview.visible_enemy_cities)})
    if intel.visibility is not None:
        visibility = intel.visibility.model_copy(update={
            "visible_enemy_cities": disclosed(intel.visibility.visible_enemy_cities),
        })
        intel = intel.model_copy(update={"visibility": visibility})
    return replace(cache, overview=overview, intel=intel, city_states=states)


def _index(cache: TurnPerceptionCache, candidate: StickyShortCodeResolver) -> TurnPerceptionCache:
    """按当前净化视野建立候选注册表，同时裁剪摘要源中的过期单位。"""
    try:
        cache = _sanitize_city_names(cache)
        units = _units(cache.overview, cache.intel, cache.tiles)
        observations = (*units.values(), *_cities(cache).values())
        candidate.update(cache.game_id, cache.turn_number, observations)

        def visible(enemy: EnemyUnitDTO) -> bool:
            """仅保留仍在同格且存活的敌军，杜绝旧概览恢复已退雾目标。"""
            tile = cache.tiles.get((enemy.x, enemy.y))
            if not tile or tile.visibility != "VISIBLE" or enemy.enemy_killed or enemy.hp <= 0:
                return False
            obs = units.get(_enemy_key(enemy))
            return obs is not None and (obs.x, obs.y) == (enemy.x, enemy.y)

        ours = []
        for unit in cache.overview.our_units:
            obs = units.get(EntityKey(Kind.OUR_UNIT, cache.overview.active_player_id, unit.unit_id))
            if obs is not None and (obs.x, obs.y) == (unit.x, unit.y):
                ours.append(unit)
        def disclosed(units: list[EnemyUnitDTO]) -> list[EnemyUnitDTO]:
            """概览与情报同步剔除过期单位和未经授权的归属名称。"""
            return [u.model_copy(update={"owner_name": ""}) for u in units if visible(u)]

        overview = cache.overview.model_copy(update={
            "our_units": ours, "visible_enemies": disclosed(cache.overview.visible_enemies),
        })
        intel = cache.intel
        if intel.visibility is not None:
            visibility = intel.visibility.model_copy(update={
                "visible_enemies": disclosed(intel.visibility.visible_enemies),
            })
            intel = intel.model_copy(update={"visibility": visibility})
        return replace(cache, observations=observations, short_codes=tuple(candidate.list_active_entries()),
                       overview=overview, intel=intel)
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise _fault("实体观察与短码索引不一致") from None


def _render_entries(cache: TurnPerceptionCache) -> list[ShortCodeEntryDTO]:
    """城邦与同归属敌军不能共用渲染角色，仅在图像输入中抑制冲突徽标。"""
    states = {e.owner_player_id for e in cache.short_codes if e.entity_kind is Kind.CITY_STATE}
    entries = [e for e in cache.short_codes
               if not (e.entity_kind is Kind.ENEMY_UNIT and e.owner_player_id in states)]
    if len(entries) != len(cache.short_codes):
        _LOG.warning("城邦与所属单位角色重叠，本图仅展示城邦徽标")
    return entries


class PerceptionService:
    """串行调度只读感知与内存渲染，确保取消或故障时不发布半成品缓存。

    `_picture` 通过注入的 `MediaAssetStorePort.put_png` 将 PNG 写入外部资产存储。
    后续取消或故障可能发生在外部 PNG 已写入之后。
    """

    def __init__(
        self, session: McpSessionManager, asset_store: MediaAssetStorePort, *,
        resolver: StickyShortCodeResolver | None = None, config: PerceptionServiceConfig | None = None,
    ) -> None:
        """校验注入端口与配置，确保所有请求复用同一会话和资产存储。"""
        call = getattr(session, "call_tool", None)
        if not callable(call) or not inspect.iscoroutinefunction(call):
            raise OrchestratorConfigError("session 必须提供异步 call_tool")
        if not isinstance(asset_store, MediaAssetStorePort) or not inspect.iscoroutinefunction(asset_store.put_png):
            raise OrchestratorConfigError("asset_store 必须实现 MediaAssetStorePort")
        if resolver is not None and not isinstance(resolver, StickyShortCodeResolver):
            raise OrchestratorConfigError("resolver 必须为 StickyShortCodeResolver")
        if config is not None and not isinstance(config, PerceptionServiceConfig):
            raise OrchestratorConfigError("config 必须为 PerceptionServiceConfig")
        self._session = session
        self._asset_store = asset_store
        self._config = replace(config) if config is not None else PerceptionServiceConfig()
        self._resolver = resolver if resolver is not None else StickyShortCodeResolver()
        self._op_lock = asyncio.Lock()
        self._cache: TurnPerceptionCache | None = None
        self._generation = 0

    @property
    def resolver(self) -> StickyShortCodeResolver:
        """返回稳定的解析器实例，使调用方能共享已提交短码与升级绑定。"""
        return self._resolver

    @property
    def cache(self) -> TurnPerceptionCache | None:
        """按需隔离可变 DTO，防止外部读取者通过嵌套列表改写已提交事实。"""
        cache = self._cache
        if cache is None:
            return None
        return replace(
            cache, tiles=deepcopy(dict(cache.tiles)), short_codes=deepcopy(cache.short_codes),
            overview=deepcopy(cache.overview), intel=deepcopy(cache.intel), metadata=deepcopy(cache.metadata),
            city_states=deepcopy(cache.city_states), notifications=deepcopy(cache.notifications),
        )

    def get_static_legend_prompt(self) -> str:
        """复用图例单源，使不同回合的静态前缀保持一致。"""
        return build_static_legend_prompt()

    def invalidate_cache(self) -> None:
        """同步撤销缓存和在途发布权限，同时保留同局已分配编号。"""
        with self._resolver._lock:
            self._generation += 1
            self._cache = None

    def _fork(self) -> tuple[_ResolverState, StickyShortCodeResolver]:
        """在首次等待前锁定比较基准，独立复制全部可变注册表容器。"""
        candidate = StickyShortCodeResolver()
        with self._resolver._lock:
            base = self._resolver._state
            candidate._state = deepcopy(base)
        return base, candidate

    def _check_base_locked(
        self, generation: int, base: _ResolverState, previous: TurnPerceptionCache | None,
    ) -> None:
        """调用方持有解析器锁时复核基准，防止外部切局或同回合改写后发布旧图。"""
        if self._generation != generation:
            raise _fault("感知缓存已失效，请重新执行 sync_turn_context")
        if self._resolver._state is not base or (previous is not None and self._cache is not previous):
            raise _fault("感知基准已变更，请重新执行 sync_turn_context")

    def _commit(
        self, generation: int, base: _ResolverState, candidate: StickyShortCodeResolver,
        cache: TurnPerceptionCache, previous: TurnPerceptionCache | None = None,
    ) -> None:
        """在无等待点的临界区同时发布缓存和解析器，拒绝覆盖并发更新。"""
        with self._resolver._lock:
            self._check_base_locked(generation, base, previous)
            self._resolver._state = candidate._state
            self._cache = cache

    async def _call(
        self, name: str, args: dict, model: type[_MODEL],
    ) -> _MODEL | None:
        """统一校验受控结果，仅允许两项增强在明确业务拒绝时降级。"""
        outcome = await self._session.call_tool(name, args, expected_model=model)
        kind = getattr(outcome, "kind", None)
        if (kind is McpOutcomeKind.BUSINESS_REJECTED
                and name in ("get_city_states_overview", "get_notifications")):
            _LOG.warning("增强工具 %s 暂不可用，继续使用已披露信息", name)
            return None
        data = getattr(outcome, "model", None)
        if kind is not McpOutcomeKind.OK or not isinstance(data, model):
            raise _fault("感知工具未成功返回约定模型", name)
        # 地块单独在净化后复制，避免访问雾中单位的任意载荷。
        return data if model is ExploredMapDTO else data.model_copy(deep=True)

    async def _pages(self, geometry: MapGeometry, rect: Rect | None = None) -> dict[Coord, ExploredTileDTO]:
        """逐页拉齐单个窗口，校验分页基准、规范坐标和唯一计数后才交给上层。"""
        tiles: dict[Coord, ExploredTileDTO] = {}
        page, size = 1, self._config.page_size
        baseline = None
        while True:
            args = {"page": page, "page_size": size, "only_visible": False}
            if rect is not None:
                args.update(zip(_RECT_FIELDS, rect))
            data = await self._call("get_explored_map", args, ExploredMapDTO)
            try:
                signature = _validate_page(data, page, size, geometry, rect)
                if baseline is None:
                    baseline = signature, data.rect is None
                elif baseline != (signature, data.rect is None):
                    raise _fault("地图分页基准发生漂移", "get_explored_map")
                for tile in data.tiles:
                    coord = tile.x, tile.y
                    if (not isinstance(tile, ExploredTileDTO) or not all(map(_natural, coord))
                            or tile.x >= geometry.width or tile.y >= geometry.height
                            or (rect is not None and not _inside(coord, rect)) or coord in tiles):
                        raise _fault("地图地块越界或重复", "get_explored_map")
                    tiles[coord] = _sanitize(tile)
                if not data.has_more:
                    if len(tiles) != data.matched_total:
                        raise _fault("已合并地块数与窗口匹配数不符", "get_explored_map")
                    return tiles
                page += 1
            except (ValueError, AttributeError, TypeError, OverflowError):
                raise _fault("地图分页载荷不合法", "get_explored_map") from None

    async def _picture(
        self, cache: TurnPerceptionCache, viewport: MapViewportSpecDTO, generation: int,
        base: _ResolverState, previous: TurnPerceptionCache | None = None,
        overlay: TacticalOverlayInput | None = None,
    ) -> LocalMapResult:
        """只在线程中渲染，在主协程复核有效性并委托端口写入本图关联信息。"""
        args = (list(cache.tiles.values()), cache.geometry, viewport, _render_entries(cache))
        kwargs = {} if overlay is None else {"overlay_input": overlay}
        try:
            rendered = await asyncio.to_thread(render_map, *args, **kwargs)
            description = build_dynamic_view_description(rendered.metadata)
        except (ValueError, TypeError, OverflowError):
            raise _fault("地图视口或渲染事实不合法") from None
        asset_viewport = viewport.model_copy(deep=True)
        asset_codes = deepcopy(rendered.short_codes)
        with self._resolver._lock:
            self._check_base_locked(generation, base, previous)
        ref = await self._asset_store.put_png(
            cache.game_id, cache.turn_number, rendered.png_bytes, asset_viewport, asset_codes,
        )
        try:
            if not isinstance(ref, ImageRefDTO) or not isinstance(ref.viewport, MapViewportSpecDTO):
                raise ValueError
            payload = dict(ref)
            payload["viewport"] = dict(ref.viewport)
            ref = ImageRefDTO.model_validate(payload, strict=True)
            if ref.game_id != cache.game_id or ref.turn_number != cache.turn_number or ref.viewport != viewport:
                raise ValueError
        except (ValueError, AttributeError, TypeError, OverflowError):
            raise _fault("资产引用与当前局、回合或视口不一致") from None
        return LocalMapResult(ref, list(rendered.short_codes), description)

    async def sync_turn_context(self, game_id_override: str | None = None) -> TurnSyncContextDTO:
        """拉齐同一局和回合的必选与增强事实，完整校验图文结果后原子提交。"""
        async with self._op_lock:
            generation = self._generation
            game_id = _game_id(game_id_override) if game_id_override is not None else None
            base, candidate = self._fork()
            status = await self._call("get_bridge_status", {"include_end_turn_status": True}, BridgeStatusDTO)
            if game_id is None:
                try:
                    game_id = _game_id(status.active_session_id)
                except OrchestratorConfigError:
                    raise _fault("缺少有效局标识", "get_bridge_status") from None
            overview = await self._call("get_turn_overview", {}, TurnOverviewDTO)
            intel = await self._call("get_empire_intel", {"scope": "ALL", "include_details": False}, EmpireIntelDTO)
            metadata = await self._call("get_game_metadata", {}, GameMetadataDTO)
            seq = _turn_seq(status, overview, metadata)
            turn = overview.turn_number
            try:
                geometry = MapGeometry(metadata.map_width, metadata.map_height, metadata.is_wrap_x, metadata.is_wrap_y)
                if geometry.is_wrap_y and geometry.height % 2:
                    raise ValueError
            except (ValueError, TypeError):
                raise _fault("地图几何不支持当前视口", "get_game_metadata") from None
            tiles = await self._pages(geometry)
            states = await self._call("get_city_states_overview", {}, CityStatesOverviewDTO)
            notes = await self._call("get_notifications", {}, NotificationsDTO)
            for dto, key, expected in ((states, "turn", turn), (states, "active_player", overview.active_player_id),
                                       (notes, "turn_number", turn)):
                if dto is not None and key in dto.model_fields_set:
                    value = getattr(dto, key)
                    if not _natural(value) or value != expected:
                        raise _fault("增强感知与当前回合或玩家不符")
            cache = _index(TurnPerceptionCache(
                game_id, turn, seq, geometry, tiles, (), (), overview, intel, metadata, states, notes,
            ), candidate)
            table = candidate.format_index_markdown()
            try:
                digest = build_scalar_digest(
                    cache.overview, cache.intel, metadata, city_states=cache.city_states, notifications=notes,
                    limits=self._config.digest_limits,
                )
                survival = build_unit_survival_snapshot(cache.overview, candidate)
            except (TypeError, ValueError, OverflowError):
                raise _fault("回合摘要或存活快照不合法") from None
            picture = await self._picture(cache, self._config.overview_viewport, generation, base)
            try:
                context = TurnSyncContextDTO(
                    game_id=game_id, turn_number=turn, turn_seq=seq, overview_image_ref=picture.image_ref,
                    short_code_table_md=table, short_codes=candidate.list_active_entries(),
                    scalar_digest="\n\n".join(filter(None, (digest, picture.view_description))),
                    survival_snapshot=survival,
                )
            except ValueError:
                raise _fault("同步结果校验失败") from None
            self._commit(generation, base, candidate, cache)
            return context

    async def inspect_local_map(
        self, viewport: MapViewportSpecDTO, *, refresh_tiles: bool = False,
        overlay_input: TacticalOverlayInput | None = None,
    ) -> LocalMapResult:
        """默认零 MCP 游戏会话往返，显式刷新时完整替换各窗口并在全部成功后提交。

        `refresh_tiles=False` 时复用缓存重绘，并通过资产端口落盘新的局部图。
        """
        viewport = _viewport(viewport, full=False)
        if type(refresh_tiles) is not bool:
            raise OrchestratorConfigError("refresh_tiles 必须为布尔值")
        if overlay_input is not None and not isinstance(overlay_input, TacticalOverlayInput):
            raise OrchestratorConfigError("overlay_input 必须为 TacticalOverlayInput")
        async with self._op_lock:
            with self._resolver._lock:
                generation, cache = self._generation, self._cache
                base = self._resolver._state
                if cache is None or (base.game_id, base.turn) != (cache.game_id, cache.turn_number):
                    raise _fault("没有同局同回合缓存，请先执行 sync_turn_context")
                if refresh_tiles:
                    _, candidate = self._fork()
            geometry = cache.geometry
            center = viewport.center_x, viewport.center_y
            if normalize_coord(center, geometry) is None:
                raise OrchestratorConfigError("局部视口中心越出地图")
            if not refresh_tiles:
                result = await self._picture(cache, viewport, generation, base, cache, overlay_input)
                with self._resolver._lock:
                    self._check_base_locked(generation, base, cache)
                    return result

            view = build_viewport(
                geometry, center=center, radius=viewport.radius, is_full_overview=False,
                zoom_scale=viewport.zoom_scale, width_px=viewport.width_px, height_px=viewport.height_px,
            )
            rects = split_wrap_rect(view.unwrapped_bounds, geometry)
            fresh = {}
            for rect in rects:
                fresh.update(await self._pages(geometry, rect))
            retained = {coord: tile for coord, tile in cache.tiles.items()
                        if not any(_inside(coord, rect) for rect in rects)}
            refreshed = _refresh_cities(replace(cache, tiles=retained | fresh), rects)
            updated = _index(refreshed, candidate)
            result = await self._picture(updated, viewport, generation, base, cache, overlay_input)
            self._commit(generation, base, candidate, updated, cache)
            return result

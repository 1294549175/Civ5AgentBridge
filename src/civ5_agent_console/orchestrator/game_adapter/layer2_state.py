"""双通道共享的操作边界、对局身份和短码发布权限。

依赖红线：
    禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
    civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
    裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
    禁止动态导入、直接写入标准输出及直接依赖 PIL。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import weakref
from collections.abc import AsyncIterator, Callable
from contextlib import ExitStack, asynccontextmanager
from contextvars import Context, ContextVar
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from pydantic import TypeAdapter

from civ5_agent_console.orchestrator.ports import (
    REDACTED_PLACEHOLDER, MediaAssetStorePort, OrchestratorConfigError, redact_orchestrator_secrets,
)
from civ5_agent_console.schemas.game_state import TurnOverviewDTO, UnitSummaryDTO
from civ5_agent_console.schemas.orchestrator import ShortCodeEntryDTO, TurnSyncContextDTO
from civ5_agent_console.schemas.world_map import ExploredMapDTO, ExploredTileUnitBriefDTO

from .config import GameAdapterTransportConfig
from .mcp_session import McpSessionManager, McpSessionStateEnum
from .perception import PerceptionService, PerceptionServiceConfig, TurnPerceptionCache
from .protocol import McpOutcomeKind, McpToolCallOutcome, build_adapter_fault_error
from .short_codes import EntityKey, EntityObservation, StickyShortCodeResolver, UpgradeBinding


@dataclass(frozen=True)
class TurnIdentity:
    """收尾按局、回合和序号定位，独立标记每次读档，以隔离同号回放。"""

    branch: object
    game_id: str
    turn_number: int
    turn_seq: int


def _validated_config(config: GameAdapterTransportConfig | None) -> GameAdapterTransportConfig:
    """重新验证传输子项与聚合配置，阻断被篡改的冻结对象。"""
    if not isinstance(config, GameAdapterTransportConfig):
        raise OrchestratorConfigError("必须提供 GameAdapterTransportConfig")
    checked = replace(config)
    if checked.transport == "stdio":
        return replace(checked, stdio=replace(checked.stdio))
    return replace(checked, streamable_http=replace(checked.streamable_http))


@dataclass(frozen=True, kw_only=True)
class UpgradeRecord(UpgradeBinding):
    """每段绑定单独保留实际二次确认位，后续观察冲突按对应操作归属。"""

    confirmation_sent: bool


def _upgrade_conflict(record: UpgradeRecord) -> None:
    """统一标记确认后的观察冲突，禁止把对账失败当成可重发指令。"""
    raise build_adapter_fault_error(
        code="UPGRADE_EVIDENCE_CONFLICT", message="升级回执与当前观察冲突，须对账，禁止重复提交",
        tool_name="execute_unit_mission", confirmation_sent=record.confirmation_sent, retryable=False,
    )


@dataclass
class _UpgradeEvidence:
    """采集本次同步或单次补读的原始友军证据，保留重复记录供核对。"""

    game_id: str | None
    overview: TurnOverviewDTO | None = None
    tiles: list[tuple[int, int, int, str | None, int | None]] = field(default_factory=list)
    complete: bool = False
    invalid_ids: set[int] = field(default_factory=set)

    def _isolate(self, raw_id: object, model_id: int | None) -> None:
        """只将编号用于标记不可信单位。原始值与模型指向不同单位时两者都拒绝。"""
        if type(model_id) is int:
            self.invalid_ids.add(model_id)
        if type(raw_id) is int:
            self.invalid_ids.add(raw_id)
        elif raw_id is not None:
            # 与协议宽松转换一致的编号只能用于拒绝，不能作为正向升级证据。
            try:
                rejected = TypeAdapter(int).validate_python(raw_id)
            except (ValueError, TypeError):
                if type(model_id) is not int:
                    raise ValueError("坏证据无法定位单位") from None
            else:
                self.invalid_ids.add(rejected)
        elif type(model_id) is not int:
            raise ValueError("坏证据无法定位单位")

    def _matched_units(
        self, raw_units: list, models: list, schema: type[UnitSummaryDTO] | type[ExploredTileUnitBriefDTO],
    ) -> list[UnitSummaryDTO | ExploredTileUnitBriefDTO]:
        """按可信编号分组核对两侧记录，拒绝单侧、重复或内容冲突的编号，不让错位影响后续单位。"""
        original: dict[int, list] = {}
        decoded: dict[int, list] = {}
        for item in raw_units:
            uid = item.get("unit_id") if isinstance(item, dict) else None
            if type(uid) is not int or uid < 0:
                self._isolate(uid, None)
                continue
            original.setdefault(uid, []).append(item)
        for model in models:
            uid = getattr(model, "unit_id", None)
            if type(uid) is not int or uid < 0 or not isinstance(model, schema):
                self._isolate(uid, None)
                continue
            decoded.setdefault(uid, []).append(model)
        matched = []
        for uid in original.keys() | decoded.keys():
            rows, units = original.get(uid, []), decoded.get(uid, [])
            if len(rows) != 1 or len(units) != 1:
                self.invalid_ids.add(uid)
                continue
            try:
                checked = schema.model_validate(rows[0], strict=True)
            except (TypeError, ValueError):
                self.invalid_ids.add(uid)
                continue
            if checked != units[0]:
                self.invalid_ids.add(uid)
                continue
            matched.append(checked)
        return matched

    def read_overview(self, reply: McpToolCallOutcome) -> None:
        """从原始概览检查编号、坐标、所属方和生命值，避免默认值或宽松转换掩盖冲突。"""
        raw = reply.raw_payload
        if (not isinstance(raw, dict) or "active_player_id" not in raw
                or not isinstance(raw.get("our_units"), list)):
            raise ValueError("升级原始载荷不完整或与模型不符")
        model = reply.model
        header = TurnOverviewDTO.model_validate({**raw, "our_units": []}, strict=True)
        if not isinstance(model, TurnOverviewDTO) or header != model.model_copy(update={"our_units": []}):
            raise ValueError("概览与原始回包不一致")
        units = self._matched_units(raw["our_units"], model.our_units, UnitSummaryDTO)
        self.overview = header.model_copy(update={"our_units": units})

    def read_page(self, reply: McpToolCallOutcome) -> None:
        """逐页比对原始字段与模型，不访问雾中单位。主编号兼容字段不重复计数。"""
        raw, page = reply.raw_payload, reply.model
        if (not isinstance(raw, dict) or not isinstance(raw.get("tiles"), list)
                or not isinstance(page, ExploredMapDTO) or self.complete):
            raise ValueError("升级原始载荷不完整或与模型不符")
        # S2 负责页码与总数算术。这里先排除原始字段缺失、宽松转换和不一致的末页信号。
        fields = {"map_width", "map_height", "total_plots", "revealed_total", "matched_total",
                  "page", "page_size", "total_pages", "has_more"}
        if not fields <= raw.keys():
            raise ValueError("原始分页字段缺失")
        header = ExploredMapDTO.model_validate({**raw, "tiles": []}, strict=True)
        if header != page.model_copy(update={"tiles": []}):
            raise ValueError("原始分页信息与模型不符")
        for item, tile in zip(raw["tiles"], page.tiles, strict=True):
            if not isinstance(item, dict) or item.get("visibility") != tile.visibility:
                raise ValueError("升级原始载荷不完整或与模型不符")
            if tile.visibility != "VISIBLE":
                continue
            x, y, primary = item.get("x"), item.get("y"), item.get("friendly_unit_id")
            bad_coord = type(x) is not int or type(y) is not int or (x, y) != (tile.x, tile.y)
            if ((primary is not None and type(primary) is not int) or primary != tile.friendly_unit_id
                    or (bad_coord and primary is not None)):
                self._isolate(primary, tile.friendly_unit_id)
            stack = item.get("friendly_units")
            if stack is None and tile.friendly_units is None:
                if type(primary) is int and not bad_coord:
                    self.tiles.append((primary, x, y, None, None))
                continue
            if stack is not None and not isinstance(stack, list):
                raise ValueError("友军叠栈结构不合法")
            units = self._matched_units(stack or [], tile.friendly_units or [], ExploredTileUnitBriefDTO)
            for unit in units:
                if bad_coord:
                    self.invalid_ids.add(unit.unit_id)
                    continue
                hp = unit.hp if "hp" in unit.model_fields_set else None
                self.tiles.append((unit.unit_id, x, y, unit.unit_type, hp))
            if primary is not None and not any(u.unit_id == primary for u in tile.friendly_units or ()):
                self._isolate(primary, tile.friendly_unit_id)
        self.complete = not header.has_more

    def blocked_retired_ids(self) -> set[int]:
        """补读与同步均拒绝仍存活或证据不可信的旧号，可信的死亡记录不阻止换号。"""
        if self.overview is None:
            raise ValueError("缺少原始概览")
        alive = {u.unit_id for u in self.overview.our_units if u.hp > 0}
        alive.update(uid for uid, _, _, _, hp in self.tiles if hp != 0)
        return alive | self.invalid_ids

    def check_retired(self, retired: dict[EntityKey, UpgradeRecord]) -> None:
        """旧号复现归属于淘汰它的那次写入，不借用另一段或其他单位的确认位。"""
        if self.overview is None or not self.complete:
            raise ValueError("缺少完整观察")
        blocked = self.blocked_retired_ids()
        for key, record in retired.items():
            if key.owner_player_id == self.overview.active_player_id and key.raw_id in blocked:
                _upgrade_conflict(record)

    def check_unit(
        self, key: EntityKey, unit_type: str, *, required: bool, position: tuple[int, int] | None = None,
    ) -> None:
        """发令前和结算后共用原始双侧核验，旧版主编号从同格唯一概览取兵种。"""
        if (self.overview is None or not self.complete or key.raw_id in self.invalid_ids
                or self.overview.active_player_id != key.owner_player_id):
            raise ValueError("缺少可信的本方单位证据")
        units = [u for u in self.overview.our_units if u.unit_id == key.raw_id]
        positions = [item for item in self.tiles if item[0] == key.raw_id]
        if not required and not units and not positions:
            return
        if len(units) != 1 or len(positions) != 1:
            raise ValueError("概览与地块缺少唯一单位")
        unit = units[0]
        _, x, y, kind, hp = positions[0]
        if (unit.hp <= 0 or hp == 0 or (x, y) != (unit.x, unit.y)
                or (position is not None and position != (x, y))
                or EntityObservation(key, unit_type=unit.unit_type).unit_type != unit_type
                or (kind is not None and EntityObservation(key, unit_type=kind).unit_type != unit_type)):
            raise ValueError("单位坐标、存活或兵种证据冲突")


def checked_upgrade_reread(
    reply: McpToolCallOutcome, turn: TurnIdentity, old_key: EntityKey, target: int,
) -> UnitSummaryDTO:
    """用独立证据核验一次补读，仅拒绝影响原号、目标或整份概览的错误。"""
    if reply.kind is not McpOutcomeKind.OK or reply.tool_name != "get_turn_overview":
        raise ValueError("补读工具或结果不符")
    evidence = _UpgradeEvidence(turn.game_id)
    evidence.read_overview(reply)
    overview = evidence.overview
    if (overview is None or overview.turn_number != turn.turn_number
            or overview.active_player_id != old_key.owner_player_id):
        raise ValueError("补读概览的归属或回合不符")
    if old_key.raw_id != target and old_key.raw_id in evidence.blocked_retired_ids():
        raise ValueError("原单位仍存活或退役证据不可信")
    matches = [unit for unit in overview.our_units if unit.unit_id == target]
    if target in evidence.invalid_ids or len(matches) != 1 or matches[0].hp <= 0:
        raise ValueError("补读缺少唯一可信的存活目标")
    return matches[0]


class _UpgradePerception(PerceptionService):
    """复用感知层的候选注册表与原子提交，避免升级回执提前修改永久编号。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """实体写入会先撤销缓存，下一次完整同步前至多存在一份待核回执。"""
        super().__init__(*args, **kwargs)
        self._pending: UpgradeRecord | None = None
        self._verified: list[UpgradeRecord] = []
        self._evidence: _UpgradeEvidence | None = None
        self._published: _UpgradeEvidence | None = None

    async def sync_turn_context(self, game_id_override: str | None = None) -> TurnSyncContextDTO:
        """在同步成功后发布源证据，失败、取消和缓存失效均不得复用旧观察。"""
        self._published = None
        self._evidence = _UpgradeEvidence(game_id_override)
        try:
            context = await super().sync_turn_context(game_id_override)
            self._published = self._evidence
            return context
        finally:
            self._evidence = None

    def invalidate_cache(self) -> None:
        """原始证据与感知缓存同代撤销，防止读档或写操作复用旧单位。"""
        self._published = None
        super().invalidate_cache()

    def check_source(self, turn: TurnIdentity, obs: EntityObservation) -> None:
        """在发令前核对发布代次与原始单位，缺证只拒绝本次升级，不增加下行。"""
        evidence = self._published
        if (evidence is None or evidence.game_id != turn.game_id or evidence.overview is None
                or evidence.overview.turn_number != turn.turn_number or not obs.unit_type
                or obs.x is None or obs.y is None):
            raise ValueError("缺少本次完整同步的升级源证据")
        evidence.check_unit(obs.key, obs.unit_type, required=True, position=(obs.x, obs.y))

    def collect(self, name: str, reply: McpToolCallOutcome) -> None:
        """在感知层裁剪概览和归并同号地块前校验原始载荷，不改变其他调用的错误语义。"""
        evidence = self._evidence
        if evidence is None or reply.kind is not McpOutcomeKind.OK:
            return
        if name == "get_bridge_status" and evidence.game_id is None:
            evidence.game_id = getattr(reply.model, "active_session_id", None)
        if isinstance(evidence.game_id, str):
            evidence.game_id = evidence.game_id.strip()
        if name not in ("get_turn_overview", "get_explored_map"):
            return
        overview = reply.model if name == "get_turn_overview" else evidence.overview
        if not isinstance(overview, TurnOverviewDTO) or not evidence.game_id:
            return
        checks, retired = self._checks(evidence.game_id, overview.turn_number)
        try:
            if reply.tool_name != name:
                raise ValueError("工具名与回包不符")
            if name == "get_turn_overview":
                evidence.read_overview(reply)
            else:
                evidence.read_page(reply)
                if evidence.complete:
                    evidence.check_retired(retired)
                    for binding in checks:
                        try:
                            evidence.check_unit(binding.new_key, binding.new_unit_type,
                                                required=binding is self._pending)
                        except (TypeError, ValueError, AttributeError):
                            _upgrade_conflict(binding)
        except (TypeError, ValueError, AttributeError):
            self._missing_evidence(evidence.game_id, overview.turn_number)
            self._evidence = None

    def _missing_evidence(self, game_id: str, turn: int) -> None:
        """整份缺证先归属本次待核段，否则从已提交记录逆序查找，避免同号更新串位。"""
        if self._pending is not None and self._pending.game_id == game_id:
            _upgrade_conflict(self._pending)
        for record in reversed(self._verified):
            if record.game_id == game_id and record.turn_number == turn:
                _upgrade_conflict(record)

    def clear_upgrades(self) -> None:
        """读档结果不明时也放弃旧分支待核回执，普通同步中断则保留供重读。"""
        self._pending = None
        self._verified.clear()

    @staticmethod
    def _apply(candidate: StickyShortCodeResolver, binding: UpgradeRecord) -> None:
        """在候选副本中按确认回合登记变化，跨回合首次观测时不补画旧箭头。"""
        if binding.old_key != binding.new_key:
            candidate.record_unit_upgrade(binding)
        else:
            candidate.update(binding.game_id, binding.turn_number, [
                EntityObservation(binding.new_key, unit_type=f"UNIT_{binding.new_unit_type}"),
            ])

    def stage_upgrade(self, binding: UpgradeRecord) -> None:
        """立即在独立副本验证目标编号占用，只有后续同步成功才发布升级。"""
        if self._pending is not None:
            raise ValueError("前次升级仍待核对")
        _, candidate = super()._fork()
        self._apply(candidate, binding)
        self._pending = binding

    def _fork(self):
        """在感知层为新实体分号之前，只向本次候选注册表注入待核绑定。"""
        base, candidate = super()._fork()
        if self._pending is not None:
            self._apply(candidate, self._pending)
        return base, candidate

    def _history(self, game_id: str, turn: int) -> list[UpgradeRecord]:
        """保留同局同回合的完整记录，最近一次待核回执即使跨回合首次读取也要验证。"""
        pending = self._pending
        history = [b for b in self._verified if b.game_id == game_id and b.turn_number == turn]
        if pending is not None and pending.game_id == game_id:
            history.append(pending)
        return history

    def _checks(self, game_id: str, turn: int) -> tuple[list[UpgradeRecord], dict[EntityKey, UpgradeRecord]]:
        """按确认顺序独立推进各条升级链，同号只更新兵种，换号永久保留本回合的旧号。"""
        targets: dict[EntityKey, UpgradeRecord] = {}
        retired: dict[EntityKey, UpgradeRecord] = {}
        for binding in self._history(game_id, turn):
            if binding.old_key != binding.new_key:
                retired[binding.old_key] = binding
                targets.pop(binding.old_key, None)
            targets[binding.new_key] = binding
        return list(targets.values()), retired

    @staticmethod
    def _matches(cache: TurnPerceptionCache, binding: UpgradeRecord, *, required: bool) -> bool:
        """对照地块观察和概览，拒绝旧号仍存活、归属变化和第三种兵种。"""
        key = binding.new_key
        if cache.overview.active_player_id != key.owner_player_id:
            return False
        observed = {item.key: item for item in cache.observations}
        target = observed.get(key)
        if target is None:
            return not required
        if target.unit_type != binding.new_unit_type:
            return False
        units = [unit for unit in cache.overview.our_units if unit.unit_id == key.raw_id]
        return (len(units) == 1
                and EntityObservation(key, unit_type=units[0].unit_type).unit_type == binding.new_unit_type)

    async def _picture(self, cache: TurnPerceptionCache, *args: Any, **kwargs: Any):
        """在渲染和落盘前核验候选事实，让冲突与取消走原有的未提交路径。"""
        checks, retired = self._checks(cache.game_id, cache.turn_number)
        for item in cache.observations:
            if item.key in retired:
                _upgrade_conflict(retired[item.key])
        for binding in checks:
            if self._evidence is not None and (
                self._evidence.game_id != cache.game_id or not self._evidence.complete
            ):
                self._missing_evidence(cache.game_id, cache.turn_number)
            try:
                matches = self._matches(cache, binding, required=binding is self._pending)
            except (TypeError, ValueError):
                matches = False
            if not matches:
                _upgrade_conflict(binding)
        return await super()._picture(cache, *args, **kwargs)

    def finish_sync(self, game_id: str, turn: int) -> None:
        """仅在同步提交后消费待核回执，换局或回合推进自动结束旧核对。"""
        self._verified = [b for b in self._history(game_id, turn) if b.turn_number == turn]
        self._pending = None


def _observe_close(task: asyncio.Task[None]) -> None:
    """最后一个等待者离开后也接收后台异常，显式重入仍可检查任务状态。"""
    if not task.cancelled():
        task.exception()


_SDK_LOGGER_NAMES = (
    "mcp.client.streamable_http", "mcp.client.stdio", "mcp.shared.jsonrpc_dispatcher",
    "mcp.shared.dispatcher", "client", "httpx2", "httpcore2.connection", "httpcore2.http11",
    "httpcore2.http2", "httpcore2.proxy", "httpcore2.socks",
)
_SDK_LOG_HIDDEN = f"SDK 日志内容已隐藏 {REDACTED_PLACEHOLDER}"
_SDK_LOG_REBUILT = object()
_SDK_LOG_OWNER: ContextVar[_SessionSdkLogFilter | None] = ContextVar("_SDK_LOG_OWNER", default=None)


def _attach_sdk_log_filter(log_filter: logging.Filter) -> ExitStack:
    """按身份挂载过滤器，某个日志器挂载失败时回滚已安装的全部项。"""
    with ExitStack() as stack:
        for name in _SDK_LOGGER_NAMES:
            logger = logging.getLogger(name)
            stack.callback(logger.removeFilter, log_filter)
            logger.addFilter(log_filter)
        return stack.pop_all()


def _hide_sdk_log(_record: logging.LogRecord, _message: str, _endpoint: str | None) -> str:
    """单独使用共享状态时以固定文本覆盖协议日志，防止未经筛选的载荷出站。"""
    return _SDK_LOG_HIDDEN


def _filter_sdk_log_record(
    record: logging.LogRecord,
    rebuild: Callable[[logging.LogRecord, str, str | None], str],
    redact: Callable[[str], str],
    endpoint: str | None,
) -> bool:
    """重建安全消息并清理异常与栈字段，允许多个实例逐一覆盖各自的凭据。"""
    had_exception = False
    had_stack = False
    try:
        message = record.getMessage()
        if getattr(record, "_civ5_sdk_log_rebuilt", None) is not _SDK_LOG_REBUILT:
            message = rebuild(record, message, endpoint)
        if record.exc_info:
            had_exception = bool(logging.Formatter().formatException(record.exc_info))
        had_exception = had_exception or bool(record.exc_text)
        had_stack = bool(record.stack_info)
        record.msg = redact(message)
        record.exc_text = REDACTED_PLACEHOLDER if had_exception else None
        record.stack_info = REDACTED_PLACEHOLDER if had_stack else None
    except BaseException:
        record.msg = _SDK_LOG_HIDDEN
        record.exc_text = None
        record.stack_info = None
    record.args = ()
    record.exc_info = None
    record._civ5_sdk_log_rebuilt = _SDK_LOG_REBUILT
    return True


class _SessionSdkLogFilter(logging.Filter):
    """持有单个会话的静态脱敏策略与挂载凭证，避免日志器留住适配器。"""

    def __init__(self, config: GameAdapterTransportConfig) -> None:
        """保存配置凭据并使用保守策略，直到写确认内核装配。"""
        super().__init__()
        self._secrets = config.collect_secret_values()
        self.endpoint = config.streamable_http.url if config.streamable_http else None
        self.rebuild = _hide_sdk_log
        self._attachments: ExitStack | None = None
        self._waiting_owner: weakref.ReferenceType[asyncio.Task[None]] | None = None

    def filter(self, record: logging.LogRecord) -> bool:
        """对真实 SDK 记录执行当前安全策略，保持原有日志级别。"""
        if not self.covers_current_context():
            return True
        return _filter_sdk_log_record(record, self.rebuild, self._redact, self.endpoint)

    def covers_current_context(self) -> bool:
        """识别本会话 Owner 及子任务，并为无归属的 SDK 日志保留保护。"""
        active = _SDK_LOG_OWNER.get()
        return active is None or active is self

    def _redact(self, message: str) -> str:
        """继续清理该会话静态凭据，覆盖其他实例已经重建过的记录。"""
        return redact_orchestrator_secrets(message, self._secrets)

    def install(self) -> None:
        """在会话惰性启动前挂载一次，整个会话期间复用同一过滤器。"""
        if self._attachments is None:
            self._attachments = _attach_sdk_log_filter(self)

    def release_after_owner(self, owner: asyncio.Task[None] | None) -> None:
        """等待实际 Owner 结束后卸载，关闭等待者超时或取消时保留保护。"""
        if self._attachments is None:
            return
        if owner is None or owner.done():
            self._attachments.close()
            self._attachments = None
            self._waiting_owner = None
        elif self._waiting_owner is None or self._waiting_owner() is not owner:
            self._waiting_owner = weakref.ref(owner)
            owner.add_done_callback(self.release_after_owner, context=Context())

    def finalize(self, session_ref: weakref.ReferenceType[McpSessionManager]) -> None:
        """适配器被回收时补做卸载，仍存活的会话 Owner 继续受保护。"""
        session = session_ref()
        self.release_after_owner(getattr(session, "_owner_task", None))


class AdapterState:
    """同一事件循环共用一个实例。远程复合操作只在最外层获取 operation。"""

    def __init__(
        self, *, config: GameAdapterTransportConfig | None = None,
        asset_store: MediaAssetStorePort | None = None,
        perception_config: PerceptionServiceConfig | None = None,
    ) -> None:
        """在创建惰性会话前验证依赖，确保两路读写使用同一套感知与存储。"""
        checked = _validated_config(config)
        if (not isinstance(asset_store, MediaAssetStorePort)
                or not callable(asset_store.resolve_local_path)
                or inspect.iscoroutinefunction(asset_store.resolve_local_path)
                or not all(inspect.iscoroutinefunction(getattr(asset_store, name))
                           for name in ("put_png", "get_asset_meta", "list_turn_assets"))):
            raise OrchestratorConfigError("资产端口的异步方法或同步路径解析不合法")
        if perception_config is not None:
            if not isinstance(perception_config, PerceptionServiceConfig):
                raise OrchestratorConfigError("感知配置类型不合法")
            perception_config = replace(perception_config)
        self._session = McpSessionManager(checked)
        self._sdk_logs = _SessionSdkLogFilter(checked)
        weakref.finalize(self, self._sdk_logs.finalize, weakref.ref(self._session))
        self._close_timeout = checked.close_timeout_sec
        self._faulted = False
        self.perception = _UpgradePerception(self, asset_store, config=perception_config)
        self.resolver = self.perception.resolver
        self._lock = asyncio.Lock()
        self._operator: asyncio.Task | None = None
        self._close_task: asyncio.Task[None] | None = None
        self._branch = object()
        self._last_game_id: str | None = None
        self._turn: TurnIdentity | None = None
        self._visible = False

    def _available(self) -> bool:
        """同步检查被动断连，避免空闲故障后索引仍然可见。"""
        if self._session.state is McpSessionStateEnum.FAULTED and not self._faulted:
            self._faulted = True
            self.invalidate(new_branch=True)
        return not self._faulted and self._close_task is None and self._session.state not in (
            McpSessionStateEnum.CLOSING, McpSessionStateEnum.CLOSED,
        )

    def require_operation(self, name: str, *, confirmation_sent: bool = False) -> None:
        """核对操作归属，避免其他任务在锁外发令或改写升级绑定。"""
        if self._operator is not asyncio.current_task():
            raise build_adapter_fault_error(
                code="OUTSIDE_OPERATION", message="请求必须在共享操作内发起", tool_name=name,
                confirmation_sent=confirmation_sent, retryable=False,
            )

    def _register_sdk_log_rebuilder(self, rebuild: Callable[[logging.LogRecord, str, str | None], str]) -> None:
        """接收写确认内核的无状态策略，保持共享状态到写通道的依赖方向。"""
        self._sdk_logs.rebuild = rebuild

    async def call_tool(self, name: str, arguments: dict[str, Any], **options: Any) -> McpToolCallOutcome:
        """只转发单次请求，不暴露底层重连能力。关闭期间允许已入场的复合操作收尾。"""
        sent = options.get("confirmation_sent", False)
        self.require_operation(name, confirmation_sent=sent)
        if self._faulted or self._session.state is McpSessionStateEnum.FAULTED:
            self._check_open(tool_name=name, confirmation_sent=sent)
        self._sdk_logs.install()
        context_token = _SDK_LOG_OWNER.set(self._sdk_logs)
        try:
            reply = await self._session.call_tool(name, arguments, **options)
            self.perception.collect(name, reply)
            return reply
        finally:
            _SDK_LOG_OWNER.reset(context_token)
            self._available()

    def _check_open(self, *, tool_name: str | None = None, confirmation_sent: bool = False) -> None:
        """拒绝关闭和故障实例，交由外层对账后显式重建。"""
        if not self._available():
            raise build_adapter_fault_error(
                code="ADAPTER_UNAVAILABLE", message="会话已关闭或故障，请对账后重建并同步", retryable=False,
                tool_name=tool_name, confirmation_sent=confirmation_sent,
            )

    @asynccontextmanager
    async def operation(self) -> AsyncIterator[None]:
        """串行覆盖复合调用全程，排队期间若切换分支则禁止旧请求继续。"""
        self._check_open()
        branch = self._branch
        async with self._lock:
            self._check_open()
            if branch is not self._branch:
                raise build_adapter_fault_error(
                    code="STALE_BRANCH", message="排队期间已切换对局，请重新同步", retryable=False,
                )
            self._operator = asyncio.current_task()
            try:
                yield
            finally:
                self._operator = None

    def invalidate(self, *, new_branch: bool = False, turn_advanced: bool = False) -> None:
        """普通写只撤销视野，跨回合撤销收尾资格，读档另切断所有排队的旧局请求。"""
        self._visible = False
        if new_branch or turn_advanced:
            self._turn = None
        if new_branch:
            self._branch = object()
        self.perception.invalidate_cache()

    def require_turn(self) -> TurnIdentity:
        """仅允许已同步的回合参与收尾，保留普通写后的原序号。"""
        self._check_open()
        if self._turn is None:
            raise ValueError("请先同步当前对局和回合")
        return self._turn

    def require_cache(self) -> TurnPerceptionCache:
        """取感知层当前深副本，失效后拒绝读取历史实体。"""
        self.require_turn()
        cache = self.perception.cache if self._visible else None
        if cache is None:
            raise ValueError("视野已失效，请先同步")
        return cache

    async def synchronize(self, game_id_override: str | None = None) -> TurnSyncContextDTO:
        """仅发布完整同步结果。回放分支由调用方通过独立 game_id_override 标识。"""
        async with self.operation():
            # 同步期间可能已换局，本地同步查询不经过操作锁，先屏蔽旧索引。
            self._visible = False
            try:
                context = await self.perception.sync_turn_context(game_id_override)
                self._check_open()
                if self.resolver.current_game_id != context.game_id:
                    raise build_adapter_fault_error(code="SYNC_MISMATCH", message="同步局标识与索引不符")
            except BaseException:
                # 未完成同步时无法证明仍在原局，释放锁前撤销所有旧排队请求。
                self.invalidate(new_branch=True)
                raise
            if self._last_game_id is not None and self._last_game_id != context.game_id:
                self._branch = object()
            self._last_game_id = context.game_id
            self.perception.finish_sync(context.game_id, context.turn_number)
            self._turn = TurnIdentity(self._branch, context.game_id, context.turn_number, context.turn_seq)
            self._visible = True
            return context

    def resolve_entity(
        self, ref: str | int, expected_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"] = "ANY",
    ) -> ShortCodeEntryDTO | None:
        """仅查询已发布视野，拒绝空白变体和宽松整数转换。"""
        if not self._available() or not self._visible or type(ref) not in (str, int):
            return None
        if isinstance(ref, str) and (not ref or any(ch.isspace() for ch in ref)):
            return None
        return self.resolver.resolve_entity(ref, expected_kind)

    def format_index_markdown(self) -> str:
        """遮蔽已失效的注册表，同时保留同局编号供下一次同步。"""
        return self.resolver.format_index_markdown() if self._available() and self._visible else ""

    async def _drain(self) -> None:
        """允许持锁请求结束，并将日志保护延续至原会话 Owner 完整退栈。"""
        async with self._lock:
            self.invalidate(new_branch=True)
            try:
                await self._session.aclose()
            finally:
                owner = getattr(self._session, "_owner_task", None)
                if owner is not None or self._session.state is McpSessionStateEnum.CLOSED:
                    self._sdk_logs.release_after_owner(owner)

    async def aclose(self) -> None:
        """每个调用方有界等待同一回收任务，超时和取消都不打断持锁操作。"""
        task = self._close_task
        if task is None or (task.done() and (task.cancelled() or task.exception() is not None)):
            self.perception.invalidate_cache()
            task = self._close_task = asyncio.create_task(self._drain())
            task.add_done_callback(_observe_close)
        done, _ = await asyncio.wait({task}, timeout=self._close_timeout)
        if not done:
            raise build_adapter_fault_error(
                code="ADAPTER_CLOSE_TIMEOUT", message="关闭等待超时，仍在回收，请稍后再次关闭",
                retryable=True,
            )
        task.result()

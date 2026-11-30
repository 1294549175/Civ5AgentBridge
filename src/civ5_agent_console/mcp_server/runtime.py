"""Civ5 MCP Server 内部双模运行时门面（`civ5_agent_console.mcp_server.runtime`）。

模块职责：
    提供 `Civ5BridgeRuntime`，作为全部 18 个 MCP Tools 与运维 CLI 的唯一内部执行门面：
    1. 双模路由与原子热切换：统一管理 `MOCK`（`OfflineCiv5Sandbox`）与 `LIVE`
       （`AsyncSqliteIpcClient` + `LivePayloadNormalizer`）后端路由，通过 `_mode_lock`
       保障 `load_turn_snapshot` 与 `switch_to_live` 验活成功后再原子切换；
    2. 锁隔离与并发诊断：`wait_for_next_turn` 与慢速 RPC 绝不长持 `_mode_lock`，确保
       AI 回合等待期间并发调用 `get_bridge_status` 零阻塞；
    3. 写安全双层护栏与跨模式防重放：所有写工具统一经 `WriteSafetyGuard` 执行
       `--read-only` 拦截与高危 `confirm_token` 二次确认（顶层参数非法前置抛
       `LuaRpcError(code="INVALID_PARAMS")`，只读预检采用 best-effort 降级，热切换时
       调用 `clear_pending_tokens()` 清空令牌池）；
    4. `end_turn` 1 帧 `MISSION_SKIP` 自动重试吸收与 `LIVE` 深度快照采集落盘。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04 / M2-R05 / M2-R06 / D-01 / D-03）：
    - 仅允许依赖 Python 标准库（严禁 `sqlite3`）、`civ5_agent_console.schemas` 及同包
      `.config`、`.errors`、`.sqlite_ipc`、`.snapshot_store`、`.mock_sandbox`、
      `.normalizer`、`.safety_guard`；
    - 严禁导入 `mcp`、`sqlite3`、`httpx`、`anyio`、`server`、`cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`，所有日志统一走 `logging.getLogger(__name__)`；
    - 严禁向响应或快照注入任何战争迷雾未揭盲信息。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
import logging
import math
from pathlib import Path
import time
from typing import Any

from civ5_agent_console.schemas import (
    ActionExecutionResultDTO,
    AdoptPolicyResultDTO,
    AssetKindLiteral,
    BridgeStatusDTO,
    CityAttackResultDTO,
    CityDetailDTO,
    ConfirmRequiredDTO,
    EconomyDTO,
    EmpireIntelDTO,
    EmpireIntelScopeLiteral,
    EndTurnResultDTO,
    EndTurnStatusDTO,
    HeartbeatDTO,
    LoadSnapshotResultDTO,
    NextTurnSyncResultDTO,
    OrderCategoryLiteral,
    PingResultDTO,
    PolicyOptionsDTO,
    PolicyTargetCategoryLiteral,
    ProgressionOptionsDTO,
    ProgressionScopeLiteral,
    PromoteUnitResultDTO,
    PurchaseItemResultDTO,
    PurchasePlotResultDTO,
    ReadOnlyBlockedDTO,
    ResearchOptionsDTO,
    RuntimeMode,
    SetProductionResultDTO,
    SetResearchResultDTO,
    SnapshotV2Document,
    SwitchModeResultDTO,
    TurnOverviewDTO,
    UnitPromotionsDTO,
    UnitTacticalContextDTO,
    VisibilitySummaryDTO,
    YieldTypeLiteral,
)

from .config import McpServerConfig
from .errors import BridgeConnectionError, Civ5McpError, LuaRpcError, SnapshotError
from .mock_sandbox import OfflineCiv5Sandbox
from .normalizer import LivePayloadNormalizer
from .safety_guard import WriteSafetyGuard
from .snapshot_store import SnapshotStore
from .sqlite_ipc import AsyncSqliteIpcClient

logger = logging.getLogger(__name__)

_VALID_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "MOVE_STEP",
        "MELEE_ATTACK",
        "RANGE_ATTACK",
        "AIR_STRIKE",
        "SETUP_FOR_RANGED",
        "FORTIFY",
        "HEAL",
        "SKIP_TURN",
    }
)
_VALID_EMPIRE_INTEL_SCOPES: frozenset[str] = frozenset({"ALL", "ECONOMY", "VISIBILITY"})
_VALID_PROGRESSION_SCOPES: frozenset[str] = frozenset(
    {"ALL", "RESEARCH", "POLICY", "UNIT_PROMOTIONS"}
)
_VALID_ASSET_KINDS: frozenset[str] = frozenset({"BUILDING", "UNIT", "PLOT"})
_VALID_YIELD_TYPES: frozenset[str] = frozenset({"GOLD", "FAITH"})
_VALID_ORDER_CATEGORIES: frozenset[str] = frozenset(
    {"BUILDING", "UNIT", "PROJECT", "PROCESS"}
)
_VALID_POLICY_CATEGORIES: frozenset[str] = frozenset({"BRANCH", "POLICY"})


def _require_strict_int(value: Any, name: str) -> int:
    """校验参数为非布尔整数，否则抛出 `LuaRpcError(code='INVALID_PARAMS')`。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise LuaRpcError(
            f"参数 {name} 必须为整数，收到 {type(value).__name__}: {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    return value


def _require_positive_finite_float(value: Any, name: str) -> float:
    """校验参数为大于 0 的有限浮点数，否则抛出 `LuaRpcError(code='INVALID_PARAMS')`。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LuaRpcError(
            f"参数 {name} 必须为正数，收到 {type(value).__name__}: {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    num = float(value)
    if math.isnan(num) or math.isinf(num) or num <= 0.0:
        raise LuaRpcError(
            f"参数 {name} 必须为大于 0 的有限数值，收到 {value!r}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value)},
        )
    return num


def _require_enum(value: Any, name: str, allowed: frozenset[str]) -> str:
    """校验字符串枚举参数位于允许集合中，否则抛出 `LuaRpcError(code='INVALID_PARAMS')`。"""
    if not isinstance(value, str) or value not in allowed:
        raise LuaRpcError(
            f"参数 {name} 非法：{value!r}，允许值为 {sorted(allowed)}",
            code="INVALID_PARAMS",
            details={"param": name, "value": repr(value), "allowed": sorted(allowed)},
        )
    return value


def _require_item_identifier(value: Any, name: str) -> str | int:
    """校验项目/科技/政策/晋升标识为非空字符串或非布尔整数。"""
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise LuaRpcError(
                f"参数 {name} 不能为空或纯空白字符串",
                code="INVALID_PARAMS",
                details={"param": name, "value": repr(value)},
            )
        return stripped
    if not isinstance(value, bool) and isinstance(value, int):
        return value
    raise LuaRpcError(
        f"参数 {name} 必须为非空字符串或整数，收到 {type(value).__name__}: {value!r}",
        code="INVALID_PARAMS",
        details={"param": name, "value": repr(value)},
    )


class Civ5BridgeRuntime:
    """Civ5 MCP Server 双模运行时门面（协调 18 个 MCP Tools 的分发、安全守卫与模式热切）。

    为什么要这样做：
        将 `MOCK`/`LIVE` 路由差异、`_mode_lock` 原子热切换、高危二次确认预检降级、
        跨模式令牌防重放与 `end_turn` 1 帧重试吸收统一收敛在运行时门面中，使上层
        `server.py` 与 `cli.py` 只需保持薄协议适配与错误转换。

    参数：
        config: 不可变 `McpServerConfig` 配置实例。
        ipc_client: 可选预注入的 `AsyncSqliteIpcClient`（便于测试或复用连接）。
        sandbox: 可选预注入的 `OfflineCiv5Sandbox` 实例。
        snapshot_store: 可选预注入的 `SnapshotStore` 实例。
        normalizer: 可选预注入的 `LivePayloadNormalizer` 实例。
        safety_guard: 可选预注入的 `WriteSafetyGuard` 实例。
    """

    def __init__(
        self,
        config: McpServerConfig,
        *,
        ipc_client: AsyncSqliteIpcClient | None = None,
        sandbox: OfflineCiv5Sandbox | None = None,
        snapshot_store: SnapshotStore | None = None,
        normalizer: LivePayloadNormalizer | None = None,
        safety_guard: WriteSafetyGuard | None = None,
    ) -> None:
        self._config: McpServerConfig = config
        self._snapshot_store: SnapshotStore = (
            snapshot_store if snapshot_store is not None else SnapshotStore.from_config(config)
        )
        self._normalizer: LivePayloadNormalizer = (
            normalizer if normalizer is not None else LivePayloadNormalizer()
        )
        self._safety_guard: WriteSafetyGuard = (
            safety_guard if safety_guard is not None else WriteSafetyGuard.from_config(config)
        )

        self._mode_lock: asyncio.Lock = asyncio.Lock()
        self._runtime_mode: RuntimeMode = config.runtime_mode
        self._sandbox: OfflineCiv5Sandbox | None = sandbox
        self._ipc_client: AsyncSqliteIpcClient | None = ipc_client
        self._active_snapshot_path: Path | None = None
        self._active_live_db_path: Path = (
            ipc_client.db_path if ipc_client is not None else config.live_db_path
        )

        if config.runtime_mode == "MOCK":
            if self._sandbox is None:
                resolved = self._snapshot_store.resolve_snapshot_path(config.mock_snapshot_path)
                doc = self._snapshot_store.load_snapshot(resolved)
                self._sandbox = OfflineCiv5Sandbox(doc, snapshot_path=resolved)
                self._active_snapshot_path = resolved
            else:
                self._active_snapshot_path = self._sandbox.snapshot_path
        else:
            if self._ipc_client is None:
                self._ipc_client = AsyncSqliteIpcClient.from_config(config)
            self._active_live_db_path = self._ipc_client.db_path

    @classmethod
    def from_config(cls, config: McpServerConfig) -> Civ5BridgeRuntime:
        """从集中配置 `McpServerConfig` 装配 `Civ5BridgeRuntime` 实例。"""
        return cls(config)

    @property
    def config(self) -> McpServerConfig:
        """返回关联的不可变 `McpServerConfig`。"""
        return self._config

    @property
    def runtime_mode(self) -> RuntimeMode:
        """返回当前生效的运行时模式（`"MOCK"` 或 `"LIVE"`）。"""
        return self._runtime_mode

    @property
    def read_only(self) -> bool:
        """返回是否处于只读模式（委托 `WriteSafetyGuard.read_only`）。"""
        return self._safety_guard.read_only

    @property
    def active_snapshot_path(self) -> Path | None:
        """返回当前 `MOCK` 沙盘加载的快照路径（未加载时为 `None`）。"""
        return self._active_snapshot_path

    @property
    def active_live_db_path(self) -> Path:
        """返回当前配置的或最近激活的 `LIVE` SQLite 数据库路径。"""
        return self._active_live_db_path

    @property
    def safety_guard(self) -> WriteSafetyGuard:
        """返回内部写安全守卫实例。"""
        return self._safety_guard

    @property
    def normalizer(self) -> LivePayloadNormalizer:
        """返回内部 LIVE 载荷归一化器实例。"""
        return self._normalizer

    @property
    def snapshot_store(self) -> SnapshotStore:
        """返回内部快照存储管理器实例。"""
        return self._snapshot_store

    # -----------------------------------------------------------------------
    # 内部后端快照与双模分发辅助
    # -----------------------------------------------------------------------

    async def _snapshot_backend(
        self,
    ) -> tuple[
        RuntimeMode,
        OfflineCiv5Sandbox | None,
        AsyncSqliteIpcClient | None,
        Path | None,
        Path,
    ]:
        """短暂持有 `_mode_lock` 读取当前双模后端快照并即刻释放，防止长操作阻塞诊断。"""
        async with self._mode_lock:
            return (
                self._runtime_mode,
                self._sandbox,
                self._ipc_client,
                self._active_snapshot_path,
                self._active_live_db_path,
            )

    @staticmethod
    def _require_sandbox(sandbox: OfflineCiv5Sandbox | None) -> OfflineCiv5Sandbox:
        """确认 `MOCK` 沙盘已就绪，否则抛出 `SnapshotError`。"""
        if sandbox is None:
            raise SnapshotError("当前处于 MOCK 模式，但尚未加载任何离线沙盘快照")
        return sandbox

    @staticmethod
    def _require_ipc(ipc_client: AsyncSqliteIpcClient | None) -> AsyncSqliteIpcClient:
        """确认 `LIVE` IPC 客户端已就绪，否则抛出 `BridgeConnectionError`。"""
        if ipc_client is None:
            raise BridgeConnectionError("当前处于 LIVE 模式，但尚未初始化 SQLite IPC 客户端")
        return ipc_client

    async def _dispatch_call(
        self,
        *,
        mock_fn: Callable[[OfflineCiv5Sandbox], Any],
        live_method: str,
        live_params: dict[str, Any] | None,
        normalizer_fn: Callable[[Any], Any],
    ) -> Any:
        """通用双模分发辅助：按当前模式路由至同步沙盘或异步 IPC + 归一化器。"""
        mode, sandbox, ipc_client, _, _ = await self._snapshot_backend()
        if mode == "MOCK":
            async with self._mode_lock:
                sb = self._require_sandbox(self._sandbox)
                return mock_fn(sb)

        ipc = self._require_ipc(ipc_client)
        raw = await ipc.send_request(live_method, live_params)
        return normalizer_fn(raw)

    async def _get_empire_economy(self) -> EconomyDTO:
        """内部只读查询帝国宏观经济与资源储量。"""
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.get_empire_economy(),
            live_method="get_empire_economy",
            live_params=None,
            normalizer_fn=self._normalizer.normalize_economy,
        )

    async def _get_visibility_summary(self) -> VisibilitySummaryDTO:
        """内部只读查询全图可见敌军与已探索非己方城池。"""
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.get_visibility_summary(),
            live_method="get_visibility_summary",
            live_params=None,
            normalizer_fn=self._normalizer.normalize_visibility_summary,
        )

    async def _get_end_turn_status(self) -> EndTurnStatusDTO:
        """内部只读查询当前回合阻塞诊断状态。"""
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.get_end_turn_status(),
            live_method="get_end_turn_status",
            live_params=None,
            normalizer_fn=self._normalizer.normalize_end_turn_status,
        )

    async def _get_research_options(self) -> ResearchOptionsDTO:
        """内部只读查询当前科研状态与可选科技清单。"""
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.get_research_options(),
            live_method="get_research_options",
            live_params=None,
            normalizer_fn=self._normalizer.normalize_research_options,
        )

    async def _get_policy_options(self) -> PolicyOptionsDTO:
        """内部只读查询社会政策分支与可采纳清单。"""
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.get_policy_options(),
            live_method="get_policy_options",
            live_params=None,
            normalizer_fn=self._normalizer.normalize_policy_options,
        )

    async def _get_unit_promotions(self, unit_id: int) -> UnitPromotionsDTO:
        """内部只读查询指定单位经验等级与可晋升选项。"""
        uid = _require_strict_int(unit_id, "unit_id")
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.get_unit_promotions(uid),
            live_method="get_unit_promotions",
            live_params={"unit_id": uid},
            normalizer_fn=self._normalizer.normalize_unit_promotions,
        )

    # -----------------------------------------------------------------------
    # 18 个 MCP Tools 对应内部异步方法
    # -----------------------------------------------------------------------

    # 1. 基线兼容：get_turn_overview
    async def get_turn_overview(self) -> TurnOverviewDTO:
        """获取当前回合全局可见态势快照（严守战争迷雾边界）。"""
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.get_turn_overview(),
            live_method="get_turn_overview",
            live_params=None,
            normalizer_fn=self._normalizer.normalize_turn_overview,
        )

    # 2. 基线兼容：get_unit_context_and_candidates
    async def get_unit_context_and_candidates(
        self,
        unit_id: int,
        radius: int = 3,
    ) -> UnitTacticalContextDTO:
        """获取指定己方单位周围局部地块（含迷雾格）与合法单步候选动作。"""
        uid = _require_strict_int(unit_id, "unit_id")
        rad = _require_strict_int(radius, "radius")
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.get_unit_context_and_candidates(uid, rad),
            live_method="get_unit_context",
            live_params={"unit_id": uid, "radius": rad},
            normalizer_fn=self._normalizer.normalize_unit_context,
        )

    # 3. 基线兼容：execute_unit_step
    async def execute_unit_step(
        self,
        unit_id: int,
        action_type: str,
        target_x: int,
        target_y: int,
        allow_declare_war: bool = False,
        confirm_token: str | None = None,
    ) -> ActionExecutionResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
        """执行指定单位的单步战术动作（`allow_declare_war=True` 时强制二次确认）。"""
        blocked = self._safety_guard.assert_writable("execute_unit_step")
        if blocked is not None:
            return blocked

        uid = _require_strict_int(unit_id, "unit_id")
        act = _require_enum(action_type, "action_type", _VALID_ACTION_TYPES)
        tx = _require_strict_int(target_x, "target_x")
        ty = _require_strict_int(target_y, "target_y")
        declare_war = bool(allow_declare_war)

        if declare_war:
            mode, _, _, _, _ = await self._snapshot_backend()
            preview_details: dict[str, Any] = {
                "runtime_mode": mode,
                "unit_id": uid,
                "action_type": act,
                "target_x": tx,
                "target_y": ty,
                "allow_declare_war": True,
            }
            summary = f"单位 {uid} 执行 {act} 至 ({tx},{ty})（允许触发宣战）"
            try:
                ctx = await self.get_unit_context_and_candidates(uid, radius=2)
                preview_details["unit_name"] = ctx.unit.name
                preview_details["unit_type"] = ctx.unit.unit_type
                for tile in ctx.surrounding_tiles:
                    if tile.x == tx and tile.y == ty:
                        if tile.enemy_unit is not None:
                            preview_details["target_owner"] = tile.enemy_unit.owner_name
                            preview_details["target_unit_type"] = tile.enemy_unit.unit_type
                        elif tile.city is not None:
                            preview_details["target_city"] = tile.city
                        break
                summary = f"单位 {ctx.unit.name}({uid}) 执行 {act} 攻击 ({tx},{ty})，可能触发宣战"
            except Civ5McpError as exc:
                preview_details["preview_warning"] = f"单位上下文预检失败，按基础参数签发确认: {exc}"

            confirm = await self._safety_guard.verify_or_issue_confirmation(
                tool_name="execute_unit_step",
                risk_category="DECLARE_WAR",
                canonical_params={
                    "runtime_mode": mode,
                    "unit_id": uid,
                    "action_type": act,
                    "target_x": tx,
                    "target_y": ty,
                    "allow_declare_war": True,
                },
                confirm_token=confirm_token,
                action_summary=summary,
                preview_details=preview_details,
            )
            if confirm is not None:
                return confirm

        return await self._dispatch_call(
            mock_fn=lambda sb: sb.execute_unit_step(uid, act, tx, ty, allow_declare_war=declare_war),
            live_method="execute_unit_action",
            live_params={
                "unit_id": uid,
                "action_type": act,
                "target_x": tx,
                "target_y": ty,
                "allow_declare_war": declare_war,
            },
            normalizer_fn=self._normalizer.normalize_unit_action_result,
        )

    # 4. 基线兼容：save_turn_snapshot
    async def save_turn_snapshot(self, tag: str) -> str:
        """采集并原子保存当前回合离线快照（`civ5_snapshot_v2`），返回落盘绝对路径。"""
        safe_tag = self._snapshot_store.sanitize_tag(tag)
        mode, _, ipc_client, _, _ = await self._snapshot_backend()

        if mode == "MOCK":
            async with self._mode_lock:
                sb = self._require_sandbox(self._sandbox)
                doc = sb.export_snapshot(tag)
            saved_path = await asyncio.to_thread(self._snapshot_store.save_snapshot, doc, tag)
            return str(saved_path)

        ipc = self._require_ipc(ipc_client)
        raw_overview = await ipc.send_request("get_turn_overview")
        overview = self._normalizer.normalize_turn_overview(raw_overview)

        economy: EconomyDTO | None = None
        try:
            economy = self._normalizer.normalize_economy(
                await ipc.send_request("get_empire_economy")
            )
        except Civ5McpError as exc:
            logger.warning("LIVE 录制快照采集经济信息失败，降级省略: %s", exc)

        research_options: ResearchOptionsDTO | None = None
        try:
            research_options = self._normalizer.normalize_research_options(
                await ipc.send_request("get_research_options")
            )
        except Civ5McpError as exc:
            logger.warning("LIVE 录制快照采集科研选项失败，降级省略: %s", exc)

        policy_options: PolicyOptionsDTO | None = None
        try:
            policy_options = self._normalizer.normalize_policy_options(
                await ipc.send_request("get_policy_options")
            )
        except Civ5McpError as exc:
            logger.warning("LIVE 录制快照采集社会政策失败，降级省略: %s", exc)

        end_turn_status: EndTurnStatusDTO | None = overview.end_turn_status
        try:
            end_turn_status = self._normalizer.normalize_end_turn_status(
                await ipc.send_request("get_end_turn_status")
            )
        except Civ5McpError as exc:
            logger.warning("LIVE 录制快照采集回合阻塞诊断失败，降级保留概览值: %s", exc)

        city_details: dict[int, CityDetailDTO] = {}
        for city in overview.our_cities:
            try:
                raw_city = await ipc.send_request(
                    "get_city_detail",
                    {"city_id": city.city_id, "include_purchasable": True},
                )
                city_details[city.city_id] = self._normalizer.normalize_city_detail(raw_city)
            except Civ5McpError as exc:
                logger.warning("LIVE 录制快照采集城市 %s 详情失败，已跳过: %s", city.city_id, exc)

        heartbeat: HeartbeatDTO | None = None
        try:
            raw_hb = await ipc.read_heartbeat()
            if raw_hb is not None:
                heartbeat = self._normalizer.normalize_heartbeat(raw_hb)
        except Civ5McpError as exc:
            logger.warning("LIVE 录制快照读取心跳失败，回退结合回合状态判断活动回合: %s", exc)

        if heartbeat is not None:
            is_turn_active = heartbeat.is_turn_active and heartbeat.status != "AI_TURN_LOCKED"
        elif end_turn_status is not None:
            is_turn_active = end_turn_status.is_turn_active
        else:
            is_turn_active = True

        unit_contexts: dict[int, UnitTacticalContextDTO] = {}
        unit_promotions: dict[int, UnitPromotionsDTO] = {}
        tile_map: dict[tuple[int, int], dict[str, Any]] = {}

        for unit in overview.our_units:
            if is_turn_active:
                try:
                    raw_ctx = await ipc.send_request(
                        "get_unit_context",
                        {"unit_id": unit.unit_id, "radius": 3},
                    )
                    ctx = self._normalizer.normalize_unit_context(raw_ctx)
                    unit_contexts[unit.unit_id] = ctx
                    for tile in ctx.surrounding_tiles:
                        coord = (tile.x, tile.y)
                        if coord not in tile_map or tile.visibility == "VISIBLE":
                            tile_map[coord] = {
                                "x": tile.x,
                                "y": tile.y,
                                "terrain": tile.terrain,
                                "feature": tile.feature,
                                "is_hills": tile.is_hills,
                                "has_river": tile.has_river,
                                "improvement": tile.improvement,
                                "initially_revealed": True,
                            }
                except Civ5McpError as exc:
                    logger.warning(
                        "LIVE 录制快照采集单位 %s 局部上下文失败，已优雅跳过: %s",
                        unit.unit_id,
                        exc,
                    )

            try:
                raw_promo = await ipc.send_request(
                    "get_unit_promotions",
                    {"unit_id": unit.unit_id},
                )
                unit_promotions[unit.unit_id] = self._normalizer.normalize_unit_promotions(raw_promo)
            except Civ5McpError as exc:
                logger.warning(
                    "LIVE 录制快照采集单位 %s 晋升信息失败，已跳过: %s",
                    unit.unit_id,
                    exc,
                )

        if overview.end_turn_status is None and end_turn_status is not None:
            overview = overview.model_copy(update={"end_turn_status": end_turn_status})

        doc = SnapshotV2Document(
            schema_version="civ5_snapshot_v2",
            scenario_id=f"live_turn{overview.turn_number}_{safe_tag}",
            description=f"Recorded from LIVE mode (turn {overview.turn_number}, tag={safe_tag})",
            recorded_from_mode="LIVE",
            recorded_at=datetime.now(UTC).isoformat(),
            initial_overview=overview,
            map_tiles=list(tile_map.values()),
            hidden_fog_enemies=[],
            economy=economy,
            city_details=city_details,
            research_options=research_options,
            policy_options=policy_options,
            unit_promotions=unit_promotions,
            end_turn_status=end_turn_status,
            unit_contexts=unit_contexts,
            war_teams=[63],
        )
        saved_path = await asyncio.to_thread(self._snapshot_store.save_snapshot, doc, tag)
        return str(saved_path)

    # 5. 基线兼容：load_turn_snapshot
    async def load_turn_snapshot(self, snapshot_path: str) -> LoadSnapshotResultDTO:
        """校验并加载离线快照切入 `MOCK` 模式，原子更新沙盘并清空待消费令牌池。"""
        async with self._mode_lock:
            resolved = await asyncio.to_thread(
                self._snapshot_store.resolve_snapshot_path,
                snapshot_path,
            )
            doc = await asyncio.to_thread(self._snapshot_store.load_snapshot, resolved)
            new_sandbox = OfflineCiv5Sandbox(doc, snapshot_path=resolved)
            overview = new_sandbox.get_turn_overview()

            self._runtime_mode = "MOCK"
            self._sandbox = new_sandbox
            self._active_snapshot_path = resolved
            await self._safety_guard.clear_pending_tokens()

            return LoadSnapshotResultDTO(
                loaded=True,
                runtime_mode="MOCK",
                snapshot_path=str(resolved),
                overview=overview,
            )

    # 6. 诊断与模式：get_bridge_status
    async def get_bridge_status(self, include_end_turn_status: bool = True) -> BridgeStatusDTO:
        """查询当前运行模式、连通性、心跳、回合序号与可选回合阻塞诊断（永不因连接失败中断）。"""
        mode, _, ipc_client, snapshot_path, live_db_path = await self._snapshot_backend()

        if mode == "MOCK":
            async with self._mode_lock:
                sb = self._require_sandbox(self._sandbox)
                hb = sb.get_heartbeat()
                ets = sb.get_end_turn_status() if include_end_turn_status else None
                seq = sb.turn_seq
                snap_str = str(self._active_snapshot_path) if self._active_snapshot_path else None
            return BridgeStatusDTO(
                runtime_mode="MOCK",
                read_only=self.read_only,
                connected=True,
                active_session_id="",
                turn_overview_auto_seq=seq,
                db_path=None,
                snapshot_path=snap_str,
                heartbeat=hb,
                ping=None,
                end_turn_status=ets,
            )

        ipc = self._require_ipc(ipc_client)

        heartbeat: HeartbeatDTO | None = None
        try:
            raw_hb = await ipc.read_heartbeat()
            if raw_hb is not None:
                heartbeat = self._normalizer.normalize_heartbeat(raw_hb)
        except Civ5McpError as exc:
            logger.debug("get_bridge_status 读取心跳降级: %s", exc)

        auto_seq = 0
        try:
            auto_seq = await ipc.get_turn_overview_auto_seq()
        except Civ5McpError as exc:
            logger.debug("get_bridge_status 读取 turn_overview_auto_seq 降级: %s", exc)

        ping_dto: PingResultDTO | None = None
        connected = False
        try:
            raw_ping = await ipc.ping("status_check")
            ping_dto = self._normalizer.normalize_ping_result(raw_ping)
            connected = True
        except Civ5McpError as exc:
            logger.debug("get_bridge_status ping 探针失败，标记 disconnected: %s", exc)

        end_turn_status: EndTurnStatusDTO | None = None
        if connected and include_end_turn_status:
            try:
                raw_ets = await ipc.send_request("get_end_turn_status")
                end_turn_status = self._normalizer.normalize_end_turn_status(raw_ets)
            except Civ5McpError as exc:
                logger.debug("get_bridge_status 采集 end_turn_status 降级: %s", exc)

        return BridgeStatusDTO(
            runtime_mode="LIVE",
            read_only=self.read_only,
            connected=connected,
            active_session_id=ipc.session_id,
            turn_overview_auto_seq=auto_seq,
            db_path=str(live_db_path),
            snapshot_path=None,
            heartbeat=heartbeat,
            ping=ping_dto,
            end_turn_status=end_turn_status,
        )

    # 7. 诊断与模式：switch_to_live
    async def switch_to_live(self, live_db_path: str | None = None) -> SwitchModeResultDTO:
        """热切换至 `LIVE` 实机模式；先执行 `ping` 验活，失败则完整保留原模式与状态。"""
        async with self._mode_lock:
            if live_db_path is not None:
                if not isinstance(live_db_path, str) or not live_db_path.strip():
                    raise BridgeConnectionError(
                        "live_db_path 不能为空或纯空白字符串",
                        details={"live_db_path": repr(live_db_path)},
                    )
                target_db_path = Path(live_db_path.strip())
            else:
                target_db_path = self._config.live_db_path

            candidate = AsyncSqliteIpcClient.from_config(self._config, db_path=target_db_path)
            raw_ping = await candidate.ping("switch_to_live")
            ping_dto = self._normalizer.normalize_ping_result(raw_ping)

            self._runtime_mode = "LIVE"
            self._ipc_client = candidate
            self._active_live_db_path = candidate.db_path
            await self._safety_guard.clear_pending_tokens()

            return SwitchModeResultDTO(
                switched=True,
                runtime_mode="LIVE",
                db_path=str(candidate.db_path),
                ping=ping_dto,
            )

    # 8. 诊断与模式：wait_for_next_turn
    async def wait_for_next_turn(
        self,
        timeout_sec: float = 60.0,
        after_turn_seq: int | None = None,
    ) -> NextTurnSyncResultDTO:
        """等待 AI 回合结算完成并返回最新回合态势（`LIVE` 下不占 `_mode_lock` 与 `_req_lock`）。"""
        effective_timeout = _require_positive_finite_float(timeout_sec, "timeout_sec")
        if after_turn_seq is not None:
            seq_val = _require_strict_int(after_turn_seq, "after_turn_seq")
            if seq_val < 0:
                raise LuaRpcError(
                    f"参数 after_turn_seq 不能为负数: {seq_val}",
                    code="INVALID_PARAMS",
                    details={"param": "after_turn_seq", "value": seq_val},
                )
        else:
            seq_val = None

        mode, _, ipc_client, _, _ = await self._snapshot_backend()
        if mode == "MOCK":
            async with self._mode_lock:
                sb = self._require_sandbox(self._sandbox)
                return sb.wait_for_next_turn(after_turn_seq=seq_val)

        ipc = self._require_ipc(ipc_client)
        baseline = (
            seq_val if seq_val is not None else await ipc.get_turn_overview_auto_seq()
        )
        started = time.monotonic()
        new_seq, raw_overview = await ipc.wait_for_turn_seq_advance(
            baseline,
            timeout_sec=effective_timeout,
        )
        waited_ms = max(0, int((time.monotonic() - started) * 1000))
        overview = self._normalizer.normalize_turn_overview(raw_overview)
        return NextTurnSyncResultDTO(
            synced=True,
            runtime_mode="LIVE",
            turn_seq=new_seq,
            waited_ms=waited_ms,
            overview=overview,
        )

    # 9. 信息查询扩展：get_empire_intel
    async def get_empire_intel(
        self,
        scope: EmpireIntelScopeLiteral = "ALL",
    ) -> EmpireIntelDTO:
        """按范围查询帝国宏观经济、战略/奢侈资源与全图可见敌情摘要。"""
        checked_scope = _require_enum(scope, "scope", _VALID_EMPIRE_INTEL_SCOPES)
        economy: EconomyDTO | None = None
        visibility: VisibilitySummaryDTO | None = None

        if checked_scope in ("ALL", "ECONOMY"):
            economy = await self._get_empire_economy()
        if checked_scope in ("ALL", "VISIBILITY"):
            visibility = await self._get_visibility_summary()

        return EmpireIntelDTO(
            scope=checked_scope,  # type: ignore[arg-type]
            economy=economy,
            visibility=visibility,
        )

    # 10. 信息查询扩展：get_city_detail
    async def get_city_detail(
        self,
        city_id: int,
        include_purchasable: bool = True,
    ) -> CityDetailDTO:
        """查询指定己方城市的深度内政、已建建筑、城防炮击目标与购买报价。"""
        cid = _require_strict_int(city_id, "city_id")
        inc = bool(include_purchasable)
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.get_city_detail(cid, inc),
            live_method="get_city_detail",
            live_params={"city_id": cid, "include_purchasable": inc},
            normalizer_fn=self._normalizer.normalize_city_detail,
        )

    # 11. 信息查询扩展：get_progression_options
    async def get_progression_options(
        self,
        scope: ProgressionScopeLiteral = "ALL",
        unit_id: int | None = None,
    ) -> ProgressionOptionsDTO:
        """聚合查询当前科研、社会政策与（可选）指定单位晋升选项。"""
        checked_scope = _require_enum(scope, "scope", _VALID_PROGRESSION_SCOPES)
        uid: int | None = None
        if unit_id is not None:
            uid = _require_strict_int(unit_id, "unit_id")

        if checked_scope == "UNIT_PROMOTIONS" and uid is None:
            raise LuaRpcError(
                "scope='UNIT_PROMOTIONS' 时必须传入 unit_id",
                code="INVALID_PARAMS",
                details={"scope": checked_scope, "unit_id": unit_id},
            )

        research: ResearchOptionsDTO | None = None
        policy: PolicyOptionsDTO | None = None
        unit_promotions: UnitPromotionsDTO | None = None

        if checked_scope in ("ALL", "RESEARCH"):
            research = await self._get_research_options()
        if checked_scope in ("ALL", "POLICY"):
            policy = await self._get_policy_options()
        if checked_scope == "UNIT_PROMOTIONS" or (checked_scope == "ALL" and uid is not None):
            assert uid is not None
            unit_promotions = await self._get_unit_promotions(uid)

        return ProgressionOptionsDTO(
            scope=checked_scope,  # type: ignore[arg-type]
            research=research,
            policy=policy,
            unit_promotions=unit_promotions,
        )

    # 12. 任务执行扩展：execute_city_attack
    async def execute_city_attack(
        self,
        city_id: int,
        target_x: int,
        target_y: int,
        allow_declare_war: bool = False,
        confirm_token: str | None = None,
    ) -> CityAttackResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
        """执行己方城市城防远程炮击（`allow_declare_war=True` 时强制二次确认）。"""
        blocked = self._safety_guard.assert_writable("execute_city_attack")
        if blocked is not None:
            return blocked

        cid = _require_strict_int(city_id, "city_id")
        tx = _require_strict_int(target_x, "target_x")
        ty = _require_strict_int(target_y, "target_y")
        declare_war = bool(allow_declare_war)

        if declare_war:
            mode, _, _, _, _ = await self._snapshot_backend()
            preview_details: dict[str, Any] = {
                "runtime_mode": mode,
                "city_id": cid,
                "target_x": tx,
                "target_y": ty,
                "allow_declare_war": True,
            }
            summary = f"城市 {cid} 对坐标 ({tx},{ty}) 发动城防炮击（允许触发宣战）"
            try:
                city_detail = await self.get_city_detail(cid, include_purchasable=False)
                preview_details["city_name"] = city_detail.city.name
                for target in city_detail.ranged_attack_targets:
                    if target.x == tx and target.y == ty:
                        preview_details["target_owner"] = target.owner_name
                        preview_details["target_unit_type"] = target.unit_type
                        break
                summary = (
                    f"城市 {city_detail.city.name}({cid}) 对 ({tx},{ty}) 发动城防炮击，可能触发宣战"
                )
            except Civ5McpError as exc:
                preview_details["preview_warning"] = f"城市详情预检失败，按基础参数签发确认: {exc}"

            confirm = await self._safety_guard.verify_or_issue_confirmation(
                tool_name="execute_city_attack",
                risk_category="DECLARE_WAR",
                canonical_params={
                    "runtime_mode": mode,
                    "city_id": cid,
                    "target_x": tx,
                    "target_y": ty,
                    "allow_declare_war": True,
                },
                confirm_token=confirm_token,
                action_summary=summary,
                preview_details=preview_details,
            )
            if confirm is not None:
                return confirm

        return await self._dispatch_call(
            mock_fn=lambda sb: sb.execute_city_attack(cid, tx, ty, allow_declare_war=declare_war),
            live_method="execute_city_attack",
            live_params={
                "city_id": cid,
                "target_x": tx,
                "target_y": ty,
                "allow_declare_war": declare_war,
            },
            normalizer_fn=self._normalizer.normalize_city_attack_result,
        )

    # 13. 任务执行扩展：purchase_city_asset
    async def purchase_city_asset(
        self,
        city_id: int,
        asset_kind: AssetKindLiteral,
        item: str | int | None = None,
        yield_type: YieldTypeLiteral = "GOLD",
        target_x: int | None = None,
        target_y: int | None = None,
        confirm_token: str | None = None,
    ) -> PurchaseItemResultDTO | PurchasePlotResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
        """在指定城市购买建筑、单位或领土地块（强制两步 `confirm_token` 二次确认）。"""
        blocked = self._safety_guard.assert_writable("purchase_city_asset")
        if blocked is not None:
            return blocked

        cid = _require_strict_int(city_id, "city_id")
        kind = _require_enum(asset_kind, "asset_kind", _VALID_ASSET_KINDS)
        yt = _require_enum(yield_type, "yield_type", _VALID_YIELD_TYPES)

        checked_item: str | int | None = None
        tx: int | None = None
        ty: int | None = None
        if kind == "PLOT":
            tx = _require_strict_int(target_x, "target_x")
            ty = _require_strict_int(target_y, "target_y")
        else:
            checked_item = _require_item_identifier(item, "item")

        mode, _, _, _, _ = await self._snapshot_backend()
        preview_details: dict[str, Any] = {
            "runtime_mode": mode,
            "city_id": cid,
            "asset_kind": kind,
            "item": checked_item,
            "yield_type": yt,
            "target_x": tx,
            "target_y": ty,
        }
        if kind == "PLOT":
            summary = f"为城市 {cid} 购买地块 ({tx},{ty})"
        else:
            summary = f"在城市 {cid} 使用 {yt} 购买 {kind} {checked_item}"

        warnings: list[str] = []
        city_detail: CityDetailDTO | None = None
        try:
            city_detail = await self.get_city_detail(cid, include_purchasable=True)
            preview_details["city_name"] = city_detail.city.name
        except Civ5McpError as exc:
            warnings.append(f"城市报价预检失败: {exc}")

        economy: EconomyDTO | None = None
        try:
            economy = await self._get_empire_economy()
            preview_details["current_gold"] = economy.gold
            preview_details["current_faith"] = economy.faith_total
        except Civ5McpError as exc:
            warnings.append(f"国库余额预检失败: {exc}")

        if city_detail is not None:
            if kind == "PLOT":
                for p in city_detail.purchasable_plots:
                    if p.x == tx and p.y == ty:
                        preview_details["expected_cost"] = p.gold_cost
                        preview_details["can_afford_now"] = p.can_afford_now
                        summary = f"为城市 {city_detail.city.name}({cid}) 购买地块 ({tx},{ty})（报价 {p.gold_cost} 金币）"
                        break
            elif kind == "BUILDING":
                for b in city_detail.purchasable_buildings:
                    if b.building_id == checked_item or b.building_type == checked_item:
                        cost = b.gold_cost if yt == "GOLD" else b.faith_cost
                        preview_details["item_type"] = b.building_type
                        preview_details["item_name"] = b.name
                        preview_details["expected_cost"] = cost
                        summary = f"在城市 {city_detail.city.name}({cid}) 购买建筑 {b.name}（{cost} {yt}）"
                        break
            else:
                for u in city_detail.purchasable_units:
                    if u.unit_type_id == checked_item or u.unit_type == checked_item:
                        cost = u.gold_cost if yt == "GOLD" else u.faith_cost
                        preview_details["item_type"] = u.unit_type
                        preview_details["item_name"] = u.name
                        preview_details["expected_cost"] = cost
                        summary = f"在城市 {city_detail.city.name}({cid}) 购买单位 {u.name}（{cost} {yt}）"
                        break

        if warnings:
            preview_details["preview_warning"] = "; ".join(warnings)

        confirm = await self._safety_guard.verify_or_issue_confirmation(
            tool_name="purchase_city_asset",
            risk_category="CITY_PURCHASE",
            canonical_params={
                "runtime_mode": mode,
                "city_id": cid,
                "asset_kind": kind,
                "item": checked_item,
                "yield_type": yt,
                "target_x": tx,
                "target_y": ty,
            },
            confirm_token=confirm_token,
            action_summary=summary,
            preview_details=preview_details,
        )
        if confirm is not None:
            return confirm

        if kind == "PLOT":
            assert tx is not None and ty is not None
            return await self._dispatch_call(
                mock_fn=lambda sb: sb.purchase_city_plot(cid, tx, ty),
                live_method="purchase_city_plot",
                live_params={"city_id": cid, "target_x": tx, "target_y": ty},
                normalizer_fn=self._normalizer.normalize_purchase_plot_result,
            )

        assert checked_item is not None
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.purchase_city_item(cid, kind, checked_item, yt),  # type: ignore[arg-type]
            live_method="purchase_city_item",
            live_params={
                "city_id": cid,
                "item_category": kind,
                "item": checked_item,
                "yield_type": yt,
            },
            normalizer_fn=self._normalizer.normalize_purchase_item_result,
        )

    # 14. 任务执行扩展：set_city_production
    async def set_city_production(
        self,
        city_id: int,
        order_category: OrderCategoryLiteral,
        item: str | int,
        clear_queue: bool = True,
    ) -> SetProductionResultDTO | ReadOnlyBlockedDTO:
        """设置指定城市的当前生产项目或排产队列。"""
        blocked = self._safety_guard.assert_writable("set_city_production")
        if blocked is not None:
            return blocked

        cid = _require_strict_int(city_id, "city_id")
        cat = _require_enum(order_category, "order_category", _VALID_ORDER_CATEGORIES)
        checked_item = _require_item_identifier(item, "item")
        cq = bool(clear_queue)

        return await self._dispatch_call(
            mock_fn=lambda sb: sb.set_city_production(cid, cat, checked_item, cq),  # type: ignore[arg-type]
            live_method="set_city_production",
            live_params={
                "city_id": cid,
                "order_category": cat,
                "item": checked_item,
                "clear_queue": cq,
            },
            normalizer_fn=self._normalizer.normalize_set_production_result,
        )

    # 15. 任务执行扩展：set_research_tech
    async def set_research_tech(
        self,
        tech: str | int,
    ) -> SetResearchResultDTO | ReadOnlyBlockedDTO:
        """选择常规研究科技或待领取免费科技。"""
        blocked = self._safety_guard.assert_writable("set_research_tech")
        if blocked is not None:
            return blocked

        checked_tech = _require_item_identifier(tech, "tech")
        return await self._dispatch_call(
            mock_fn=lambda sb: sb.set_research_tech(checked_tech),
            live_method="set_research_tech",
            live_params={"tech": checked_tech},
            normalizer_fn=self._normalizer.normalize_set_research_result,
        )

    # 16. 任务执行扩展：adopt_policy
    async def adopt_policy(
        self,
        target: str | int,
        target_category: PolicyTargetCategoryLiteral = "POLICY",
    ) -> AdoptPolicyResultDTO | ReadOnlyBlockedDTO:
        """开启社会政策分支或采纳具体政策/意识形态信条。"""
        blocked = self._safety_guard.assert_writable("adopt_policy")
        if blocked is not None:
            return blocked

        cat = _require_enum(target_category, "target_category", _VALID_POLICY_CATEGORIES)
        checked_target = _require_item_identifier(target, "target")

        return await self._dispatch_call(
            mock_fn=lambda sb: sb.adopt_policy(checked_target, cat),  # type: ignore[arg-type]
            live_method="adopt_policy",
            live_params={"target": checked_target, "target_category": cat},
            normalizer_fn=self._normalizer.normalize_adopt_policy_result,
        )

    # 17. 任务执行扩展：promote_unit
    async def promote_unit(
        self,
        unit_id: int,
        promotion: str | int,
    ) -> PromoteUnitResultDTO | ReadOnlyBlockedDTO:
        """为指定已准备就绪的己方单位执行晋升或立即治疗。"""
        blocked = self._safety_guard.assert_writable("promote_unit")
        if blocked is not None:
            return blocked

        uid = _require_strict_int(unit_id, "unit_id")
        checked_promo = _require_item_identifier(promotion, "promotion")

        return await self._dispatch_call(
            mock_fn=lambda sb: sb.promote_unit(uid, checked_promo),
            live_method="promote_unit",
            live_params={"unit_id": uid, "promotion": checked_promo},
            normalizer_fn=self._normalizer.normalize_promote_unit_result,
        )

    # 18. 任务执行扩展：end_turn
    async def end_turn(
        self,
        auto_skip_ready_units: bool = False,
        confirm_token: str | None = None,
    ) -> EndTurnResultDTO | ConfirmRequiredDTO | ReadOnlyBlockedDTO:
        """提交结束当前玩家回合（强制二次确认；`LIVE` 下自动吸收 1 帧 `MISSION_SKIP` 阻塞）。"""
        blocked = self._safety_guard.assert_writable("end_turn")
        if blocked is not None:
            return blocked

        auto_skip = bool(auto_skip_ready_units)
        mode, _, _, _, _ = await self._snapshot_backend()
        preview_details: dict[str, Any] = {
            "runtime_mode": mode,
            "auto_skip_ready_units": auto_skip,
        }
        summary = f"提交结束当前回合（auto_skip_ready_units={auto_skip}）"

        try:
            status_dto = await self._get_end_turn_status()
            preview_details["end_turn_status"] = status_dto.model_dump(mode="json")
            summary = (
                f"提交结束当前回合（can_end_turn_now={status_dto.can_end_turn_now}, "
                f"blocking={status_dto.blocking_type_name}, auto_skip={auto_skip}）"
            )
        except Civ5McpError as exc:
            preview_details["preview_warning"] = f"回合阻塞预检失败，按基础参数签发确认: {exc}"

        confirm = await self._safety_guard.verify_or_issue_confirmation(
            tool_name="end_turn",
            risk_category="END_TURN",
            canonical_params={
                "runtime_mode": mode,
                "auto_skip_ready_units": auto_skip,
            },
            confirm_token=confirm_token,
            action_summary=summary,
            preview_details=preview_details,
        )
        if confirm is not None:
            return confirm

        # 重新快照最新后端（确保使用当前模式实例）
        cur_mode, _, ipc_client, _, _ = await self._snapshot_backend()
        if cur_mode == "MOCK":
            async with self._mode_lock:
                sb = self._require_sandbox(self._sandbox)
                return sb.end_turn(auto_skip_ready_units=auto_skip)

        ipc = self._require_ipc(ipc_client)
        raw_first = await ipc.send_request(
            "end_turn",
            {"auto_skip_ready_units": auto_skip},
        )
        first = self._normalizer.normalize_end_turn_result(raw_first)

        # 吸收模块 1 帧间 MISSION_SKIP 1 帧延迟：仅当开启自动跳过、首调 BLOCKED 且实际跳过了单位时复调 1 次
        if auto_skip and first.status == "BLOCKED" and len(first.auto_skipped_unit_ids) > 0:
            delay = self._config.end_turn_skip_retry_delay_sec
            if delay > 0:
                await asyncio.sleep(delay)
            raw_second = await ipc.send_request(
                "end_turn",
                {"auto_skip_ready_units": False},
            )
            second = self._normalizer.normalize_end_turn_result(raw_second)
            merged_ids = list(
                dict.fromkeys([*first.auto_skipped_unit_ids, *second.auto_skipped_unit_ids])
            )
            return second.model_copy(update={"auto_skipped_unit_ids": merged_ids})

        return first


__all__: list[str] = ["Civ5BridgeRuntime"]

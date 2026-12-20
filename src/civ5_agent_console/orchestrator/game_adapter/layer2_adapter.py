"""公开游戏适配器工厂与三端口装配。

本模块将已验收的会话、同步、写确认、快照与只读工具操作装配到同一状态，
并提供符合编排端口契约的薄适配层。构造和本地目录查询保持惰性，不启动 MCP。

依赖红线：
    禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
    civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
    裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
    禁止动态导入、直接写入标准输出及直接依赖 PIL。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import inspect
from typing import Literal, Sequence

from civ5_agent_console.orchestrator.ports import (
    AgentReadOnlyToolsPort,
    DeterministicGamePort,
    MediaAssetStorePort,
    OrchestratorConfigError,
    ShortCodeResolverPort,
)
from civ5_agent_console.schemas.bridge import LoadSnapshotResultDTO
from civ5_agent_console.schemas.llm import ToolCallDTO, ToolSpecDTO
from civ5_agent_console.schemas.orchestrator import (
    AtomicGameCommandDTO,
    CommandExecReceiptDTO,
    ReadOnlyToolResultDTO,
    ShortCodeEntryDTO,
    TailSyncOutcomeDTO,
    TurnBlockerSummaryDTO,
    TurnSyncContextDTO,
    UnitTacticalSnapshotDTO,
)

from .config import GameAdapterTransportConfig
from .layer2_blockers import BlockerScanOperations
from .layer2_deal_eval import EvaluateDiplomaticDealExtension
from .layer2_local_map import InspectLocalMapExtension
from .layer2_read_tools import ReadOnlyToolOperations
from .layer2_snapshots import SnapshotOperations
from .layer2_state import AdapterState
from .layer2_tail_sync import TailSyncOperations
from .layer2_tactical import TacticalQueryOperations
from .layer2_write_confirm import WriteConfirmationKernel
from .layer2_write_exec import CommandExecutionOperations
from .perception import PerceptionServiceConfig


def _validate_factory_dependencies(
    config: GameAdapterTransportConfig | None,
    asset_store: MediaAssetStorePort | None,
    perception_config: PerceptionServiceConfig | None,
) -> tuple[GameAdapterTransportConfig, PerceptionServiceConfig]:
    """在创建会话和操作对象前完整校验工厂依赖，避免半装配资源。"""
    if not isinstance(config, GameAdapterTransportConfig):
        raise OrchestratorConfigError("必须提供有效的 GameAdapterTransportConfig")
    try:
        checked_config = replace(config)
        if checked_config.transport == "stdio":
            checked_config = replace(checked_config, stdio=replace(checked_config.stdio))
        else:
            checked_config = replace(
                checked_config, streamable_http=replace(checked_config.streamable_http)
            )
    except (AttributeError, TypeError, ValueError) as exc:
        raise OrchestratorConfigError("传输配置无效") from exc

    if not isinstance(asset_store, MediaAssetStorePort):
        raise OrchestratorConfigError("必须提供实现 MediaAssetStorePort 的资产存储")
    if (not callable(asset_store.resolve_local_path)
            or inspect.iscoroutinefunction(asset_store.resolve_local_path)
            or not all(
                callable(getattr(asset_store, name, None))
                and inspect.iscoroutinefunction(getattr(asset_store, name))
                for name in ("put_png", "get_asset_meta", "list_turn_assets")
            )):
        raise OrchestratorConfigError("资产端口的异步方法或同步路径解析不合法")

    if perception_config is None:
        checked_perception = PerceptionServiceConfig()
    elif isinstance(perception_config, PerceptionServiceConfig):
        try:
            checked_perception = replace(perception_config)
        except (AttributeError, TypeError, ValueError) as exc:
            raise OrchestratorConfigError("感知配置无效") from exc
    else:
        raise OrchestratorConfigError("感知配置类型不合法")
    return checked_config, checked_perception


@dataclass(frozen=True, slots=True)
class GameAdapterBundle:
    """保存同一适配器实例提供的三个公开端口。

    做什么：
        将确定性游戏端口、双角色只读工具端口和短码解析端口作为不可变容器交付。

    为什么这么做：
        三个端口必须共享同一回合状态与会话，避免调用方误将不相干的生命周期拼接。
    """

    game_port: DeterministicGameAdapter
    readonly_tools_port: AgentReadOnlyToolsAdapter
    shortcode_port: ShortCodeResolverPort


class _ShortCodeResolverAdapter:
    """将短码请求委托给共享状态，以便关闭或缓存失效时隐藏旧索引。"""

    def __init__(self, state: AdapterState) -> None:
        """保存唯一共享状态，不直接暴露内部解析器。"""
        self._state = state

    def resolve_entity(
        self,
        ref: str | int,
        expected_kind: Literal["UNIT", "CITY", "PLAYER", "ANY"] = "ANY",
    ) -> ShortCodeEntryDTO | None:
        """解析当前有效视野中的实体引用，原因是失效代次不得泄露旧实体。"""
        return self._state.resolve_entity(ref, expected_kind)

    def format_index_markdown(self) -> str:
        """格式化当前有效视野的索引，原因是关闭后必须停止暴露旧短码。"""
        return self._state.format_index_markdown()


class DeterministicGameAdapter:
    """把确定性游戏端口和测试快照扩展委托给共享操作对象。"""

    def __init__(
        self,
        state: AdapterState,
        tactical: TacticalQueryOperations,
        commands: CommandExecutionOperations,
        blockers: BlockerScanOperations,
        tail_sync: TailSyncOperations,
        snapshots: SnapshotOperations,
    ) -> None:
        """保存工厂装配的唯一操作对象，保证所有远程动作共用状态与写内核。"""
        self._state = state
        self._tactical = tactical
        self._commands = commands
        self._blockers = blockers
        self._tail_sync = tail_sync
        self._snapshots = snapshots

    async def sync_turn_context(self, game_id_override: str | None = None) -> TurnSyncContextDTO:
        """同步回合态势并发布短码索引，交由共享感知服务保持状态一致。"""
        return await self._tactical.sync_turn_context(game_id_override)

    async def get_tactical_candidates(
        self,
        unit_ref: str | int,
        *,
        target_coords: Sequence[tuple[int, int]] = (),
    ) -> UnitTacticalSnapshotDTO:
        """读取指定单位的合法战术候选与路径预演，复用共享视野锁。"""
        return await self._tactical.get_tactical_candidates(unit_ref, target_coords=target_coords)

    async def execute_command(self, command: AtomicGameCommandDTO) -> CommandExecReceiptDTO:
        """执行一条原子写命令，统一进入共享确认内核与未决写隔离台账。"""
        return await self._commands.execute_command(command)

    async def scan_turn_blockers(self) -> list[TurnBlockerSummaryDTO]:
        """扫描回合结束阻塞，复用同一状态中的惰性 MCP 会话。"""
        return await self._blockers.scan_turn_blockers()

    async def end_turn_and_wait_sync(
        self,
        after_turn_seq: int | None,
        *,
        auto_skip_ready_units: bool = True,
        wait_timeout_sec: float = 60.0,
    ) -> TailSyncOutcomeDTO:
        """提交结束回合并等待同步结果，保证收尾写入共享确认内核。"""
        return await self._tail_sync.end_turn_and_wait_sync(
            after_turn_seq,
            auto_skip_ready_units=auto_skip_ready_units,
            wait_timeout_sec=wait_timeout_sec,
        )

    async def aclose(self) -> None:
        """幂等关闭共享适配器状态，并撤销旧视野与底层会话。"""
        await self._state.aclose()

    async def save_turn_snapshot(self, tag: str) -> str:
        """保存测试快照并返回 MCP 给出的路径，保持快照调用受共享锁保护。"""
        return await self._snapshots.save_turn_snapshot(tag)

    async def load_turn_snapshot(self, snapshot_path: str) -> LoadSnapshotResultDTO:
        """加载测试快照并撤销旧回合索引，交由快照操作验证结果。"""
        return await self._snapshots.load_turn_snapshot(snapshot_path)


class AgentReadOnlyToolsAdapter:
    """将只读工具目录与调用委托给固定注册表和共享状态。"""

    def __init__(self, operations: ReadOnlyToolOperations) -> None:
        """保存工厂构造的只读操作，不自行连接 MCP 或扩展目录。"""
        self._operations = operations

    def list_tool_specs(
        self,
        role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"],
    ) -> list[ToolSpecDTO]:
        """返回角色白名单工具规格的独立副本，避免调用方修改注册目录。"""
        return self._operations.list_tool_specs(role)

    async def invoke_tool(
        self,
        role: Literal["TIER1_ADVISOR", "TIER2_CHIEF"],
        tool_call: ToolCallDTO,
        *,
        game_id: str,
        turn_number: int,
    ) -> ReadOnlyToolResultDTO:
        """执行白名单只读调用，确保授权、校验与传输由共享操作统一处理。"""
        return await self._operations.invoke_tool(
            role, tool_call, game_id=game_id, turn_number=turn_number,
        )


def create_game_adapter(
    *,
    config: GameAdapterTransportConfig | None = None,
    asset_store: MediaAssetStorePort | None = None,
    perception_config: PerceptionServiceConfig | None = None,
) -> GameAdapterBundle:
    """校验全部依赖后装配共享三端口，保持本地构造与目录查询完全惰性。"""
    checked_config, checked_perception = _validate_factory_dependencies(
        config, asset_store, perception_config,
    )
    state = AdapterState(
        config=checked_config,
        asset_store=asset_store,
        perception_config=checked_perception,
    )
    kernel = WriteConfirmationKernel(state)
    snapshots = SnapshotOperations(state)
    reads = ReadOnlyToolOperations(
        state,
        extensions=(InspectLocalMapExtension(), EvaluateDiplomaticDealExtension()),
    )
    game = DeterministicGameAdapter(
        state,
        TacticalQueryOperations(state),
        CommandExecutionOperations(state, kernel),
        BlockerScanOperations(state),
        TailSyncOperations(state, kernel),
        snapshots,
    )
    readonly = AgentReadOnlyToolsAdapter(reads)
    shortcode = _ShortCodeResolverAdapter(state)
    return GameAdapterBundle(game_port=game, readonly_tools_port=readonly, shortcode_port=shortcode)

